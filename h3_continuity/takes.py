"""Saved takes of a sequence's boxes and bridges: which one can be used, putting one in place, following the seeds
the Timeline names and deleting them. A take can be used only where it joins both of its neighbours as they are."""

import copy
import dataclasses
import datetime
import json
import os
import shutil
import sys
import threading
from collections import OrderedDict

from safetensors import SafetensorError, safe_open

from . import atomic_io, bridges, generation_history, layers, replacement, store, timeline as rules, timeline_node
from . import nodes as continuity
from . import timeline as rules
from .timing import tokens_for_frames

TOLERANCE = 1e-3
BUSY = "Wait until this sequence's runs finish."
REQUEST = "H3 Timeline: the takes request must be a JSON object"
SEQUENCE_NODES = ("H3C_Timeline", "H3C_Sequence")
WHY = {"files": "its files are missing", "sources": "the box changed after this take",
       "layout": "the box changed after this take", "settings": "the node's settings changed",
       "remembered": "a box it remembers has another take"}
ERRORS = (AttributeError, KeyError, OverflowError, TypeError, ValueError, OSError)


class RequestCancelled(Exception):
    """Raised when an HTTP client disconnects / cancels an in-flight worker thread."""


def _check_cancelled(cancelled):
    if cancelled is not None and cancelled.is_set():
        raise RequestCancelled()


_ENTRY_CACHE = OrderedDict()
_ENTRY_CACHE_LOCK = threading.Lock()
_ENTRY_CACHE_MAX = 4096


def clear_takes_cache():
    with _ENTRY_CACHE_LOCK:
        _ENTRY_CACHE.clear()


def _entry_cache_get(key):
    with _ENTRY_CACHE_LOCK:
        if key in _ENTRY_CACHE:
            _ENTRY_CACHE.move_to_end(key)
            return True, _ENTRY_CACHE[key]
        return False, None


def _entry_cache_put(key, value):
    with _ENTRY_CACHE_LOCK:
        _ENTRY_CACHE[key] = value
        _ENTRY_CACHE.move_to_end(key)
        if len(_ENTRY_CACHE) > _ENTRY_CACHE_MAX:
            _ENTRY_CACHE.popitem(last=False)


def _queue():
    """ComfyUI's running and waiting prompts; none outside a running ComfyUI. Its server module is looked up, not
    imported: importing it elsewhere loads all of ComfyUI."""
    instance = getattr(getattr(sys.modules.get("server"), "PromptServer", None), "instance", None)
    if instance is None:
        return [], []
    return instance.prompt_queue.get_current_queue_volatile()


def busy(folder):
    """Whether a running or waiting prompt, active studio batch, or background video build may write into `folder`."""
    running, waiting = _queue()
    for item in [*running, *waiting]:
        for node in item[2].values():
            if not isinstance(node, dict) or node.get("class_type") not in SEQUENCE_NODES:
                continue
            name = (node.get("inputs") or {}).get("name")
            if not isinstance(name, str):
                return True
            try:
                if continuity._same_folder(store.sequence_dir(continuity.sequences_root(), name), folder):
                    return True
            except ValueError:
                continue
    if continuity.has_active_video_build(folder):
        return True
    pkg = __package__ or "h3_continuity"
    routes_mod = sys.modules.get(f"{pkg}.routes")
    if routes_mod is not None:
        has_active_proxy = getattr(routes_mod, "has_active_proxy_transcode", None)
        if callable(has_active_proxy) and has_active_proxy(folder):
            return True
    from . import delivery_queue, studio_batches
    return (
        studio_batches.has_active_batch(folder)
        or studio_batches.has_active_draft_build(folder)
        or delivery_queue.has_active_job(folder)
    )


def read_entry(path, *, _stat=None):
    """The entry saved in latent file `path`'s metadata, or None when it can't be read.
    Cached by (normalized path, st_mtime_ns, st_size, st_ctime_ns, st_ino) so external edits
    and mtime-preserving os.replace() updates invalidate immediately."""
    try:
        st = _stat if _stat is not None else os.stat(path)
    except OSError:
        return None
    key = (os.path.normcase(os.path.abspath(path)), st.st_mtime_ns, st.st_size, st.st_ctime_ns, st.st_ino)
    hit, cached = _entry_cache_get(key)
    if hit:
        return cached
    try:
        with safe_open(path, framework="pt") as f:
            entry = json.loads((f.metadata() or {})["h3c"])
    except OSError:
        return None
    except (KeyError, ValueError, SafetensorError):
        entry = None
    result = entry if isinstance(entry, dict) else None
    _entry_cache_put(key, result)
    return result


def _take_sort_key(take):
    return (str((take["entry"] or {}).get("created") or ""), take["folder"])


def _scan_take_folder(folder, relative):
    """Scan one `takes/<name>` folder and return {"folder", "entry", "bytes"}; raises OSError if unreadable."""
    subdir_path = os.path.join(folder, relative)
    total_bytes = 0
    latents = []
    with os.scandir(subdir_path) as items:
        for item in items:
            try:
                if item.is_file(follow_symlinks=True):
                    st = item.stat(follow_symlinks=True)
                    total_bytes += st.st_size
                    if item.name.endswith(".safetensors"):
                        latents.append((item.path, st))
            except OSError:
                continue
    entry = read_entry(latents[0][0], _stat=latents[0][1]) if len(latents) == 1 else None
    return {"folder": relative, "entry": entry, "bytes": total_bytes}


def saved_takes(folder, *, cancelled=None):
    """The folders under takes/, newest first: {"folder": "takes/<name>", "entry": its saved entry or None,
    "bytes": the size of its files}. Takes saved in the same second come in reverse order of their folders' names,
    which end in a count when they share a second."""
    root = os.path.join(folder, "takes")
    found = []
    try:
        root_it = os.scandir(root)
    except OSError:
        return found
    with root_it:
        subdirs = [entry for entry in root_it if entry.is_dir(follow_symlinks=True)]
    subdirs.sort(key=lambda e: e.name)
    for subdir in subdirs:
        _check_cancelled(cancelled)
        try:
            found.append(_scan_take_folder(folder, f"takes/{subdir.name}"))
        except OSError:
            continue
    return sorted(found, key=_take_sort_key, reverse=True)


def _target(entry):
    """("box", id), ("bridge", id), ("layer", id) or ("patch", id): what saved `entry` was rendered for;
    (None, None) when it doesn't say."""
    record = (entry or {}).get("timeline") or {}
    if "bridge" in record:
        return "bridge", record["bridge"]
    if "layer" in record:
        return "layer", record["layer"]
    if "patch" in record:
        return "patch", record["patch"]
    if "patch" in (entry or {}):
        return "patch", entry["patch"]
    if "index" in (entry or {}) and "box" in record:
        return "box", record["box"]
    return None, None


def _seed(take):
    return ((take["entry"] or {}).get("timeline") or {}).get("seed")


def _files(directory, entry):
    return store.has_segment_media(directory, entry)


class _Sequence:
    """One request's Timeline, sequence folder, saved boxes and saved takes."""

    def __init__(self, body, *, parsed=None, folder=None, known=None, context=None, cancelled=None):
        if parsed is None:
            if not isinstance(body, dict):
                raise ValueError(REQUEST)
            self.parsed, self.folder, self.known, self.context = timeline_node.read_request(body)
        else:
            self.parsed, self.folder, self.known, self.context = parsed, folder, known, context
        self._cancelled = cancelled
        self.name = os.path.basename(self.folder)
        self.bridge_known = bridges.settings(self.known.get("width"), self.known.get("height"), self.context,
                                             self.known.get("carry_audio"), audio_context_frames=self.known.get('audio_context_frames', 0),
                                             trigger_words=self.known.get("trigger_words"))
        self.pin_target_audio = bool((self.known or {}).get("pin_target_audio"))
        self._box_indices = {item.id: number for number, item in enumerate(self.parsed.boxes)}
        self._bridges_by_before = {item["before"]: item for item in self.parsed.bridges}
        self.reload()

    def reload(self, *, removed_folder=None, added_folders=()):
        from . import stacks
        self.manifest = store.load_manifest(self.folder)
        self.aligned = store.align(self.manifest, [item.id for item in self.parsed.boxes])
        self.entries = {entry["index"]: entry for entry in self.manifest["segments"]}
        self.stale_cache = {}
        self.take_index = stacks.TakeIndex(self.folder, cancelled=self._cancelled)
        self.is_done, self.reasons = timeline_node.status_test(
            self.parsed, self.folder, self.entries, self.known, self.context,
            stale_cache=self.stale_cache, manifest=self.manifest, take_index=self.take_index)
        if (removed_folder is not None or added_folders) and self._saved is not None:
            added_list = [rel for rel in added_folders if rel]
            try:
                new_items = [_scan_take_folder(self.folder, rel) for rel in added_list]
            except OSError:
                self._saved = None
                self._by_target = None
            else:
                drop = {rel for rel in (removed_folder, *added_list) if rel}
                updated = [take for take in self._saved if take["folder"] not in drop]
                updated.extend(new_items)
                updated.sort(key=_take_sort_key, reverse=True)
                self._saved = updated
                by_target = {}
                for take in self._saved:
                    by_target.setdefault(_target(take["entry"]), []).append(take)
                self._by_target = by_target
        else:
            self._saved = None
            self._by_target = None
        self._neighbor_windows = {}

    @property
    def saved(self):
        if self._saved is None:
            self._saved = (
                self.take_index.saved_items()
                if getattr(self, "take_index", None) is not None
                else saved_takes(self.folder, cancelled=self._cancelled)
            )
            by_target = {}
            for take in self._saved:
                by_target.setdefault(_target(take["entry"]), []).append(take)
            self._by_target = by_target
        return self._saved

    def neighbor_window(self, entry_index, entry, tokens, first):
        key = (entry_index, tokens, first)
        window = self._neighbor_windows.get(key)
        if window is None:
            window = _window(self.folder, entry, tokens, first)
            self._neighbor_windows[key] = window
        return window

    def index(self, box_id):
        found = self._box_indices.get(box_id)
        if found is None:
            raise ValueError(f"H3 Timeline: there is no box {box_id!r}")
        return found

    def bridge(self, box_id):
        """The Timeline's bridge before box `box_id`, or None."""
        return self._bridges_by_before.get(box_id)

    def patch(self, patch_id):
        """`(box_index, patch)` for `patch_id`, or `(None, None)`."""
        for idx, box_patches in enumerate(getattr(self.parsed, "patches", ()) or ()):
            for item in box_patches:
                if item.get("id") == patch_id:
                    return idx, item
        return None, None

    def done(self, index):
        entry = self.entries.get(index + 1)
        return entry is not None and self.is_done(index, entry)

    def in_use(self, kind, box_id):
        """The saved entry in place for box `box_id`, bridge before it, or patch `box_id`; None when there is none."""
        if kind == "bridge":
            return bridges.saved(self.manifest, box_id)
        if kind == "patch":
            return next((item for item in self.manifest.get("patches", []) if item.get("patch") == box_id), None)
        entry = self.entries.get(self.index(box_id) + 1)
        return entry if entry and (entry.get("timeline") or {}).get("box") == box_id else None

    def takes_of(self, kind, box_id):
        _ = self.saved
        return list(self._by_target.get((kind, box_id), ()))

    def why(self, take):
        """Why `take` can't be used for the box or bridge it was rendered for, or ""."""
        kind, box_id = _target(take["entry"])
        if kind is None:
            return "its files are missing"
        if kind == "layer":
            return layer_fit(self, box_id, take)
        if kind == "patch":
            return patch_fit(self, box_id, take)
        index = self._box_indices.get(box_id)
        if index is None:
            return "its box isn't in the Timeline"
        if kind == "box":
            return box_fit(self, index, take)
        bridge = self.bridge(box_id)
        return bridge_fit(self, bridge, take) if bridge else f"box {index + 1} has no bridge before it"


def _parsed_with_box_seed(parsed, index, seed):
    new_box = dataclasses.replace(parsed.boxes[index], seed=seed)
    if hasattr(rules, "with_box"):
        return rules.with_box(parsed, index, new_box)
    new_boxes = list(parsed.boxes)
    new_boxes[index] = new_box
    variant = dataclasses.replace(parsed, boxes=new_boxes)
    if "_cache" in variant.__dict__:
        object.__setattr__(variant, "_cache", {})
    return variant


def _parsed_with_bridge_seed(parsed, before_id, seed):
    new_bridges = [dict(item, seed=seed) if item["before"] == before_id else item for item in parsed.bridges]
    variant = dataclasses.replace(parsed, bridges=new_bridges)
    if "_cache" in variant.__dict__:
        object.__setattr__(variant, "_cache", {})
    return variant


def _parsed_for_native_box_take(parsed, index, seed, entry):
    if not rules.is_imported(parsed, index):
        return _parsed_with_box_seed(parsed, index, seed)
    new_frames = store.played_frames(entry)
    new_box = dataclasses.replace(parsed.boxes[index], seed=seed, frames=new_frames)
    new_boxes = list(parsed.boxes)
    new_boxes[index] = new_box
    new_imported = list(parsed.imported)
    if index < len(new_imported):
        new_imported[index] = False
    new_exact = list(parsed.exact)
    if len(new_exact) <= index:
        new_exact.extend([False] * (index + 1 - len(new_exact)))
    new_exact[index] = new_frames != rules.snap_frames(new_frames, rules.is_fresh(parsed, index))
    variant = dataclasses.replace(parsed, boxes=new_boxes, imported=new_imported, exact=new_exact)
    if "_cache" in variant.__dict__:
        object.__setattr__(variant, "_cache", {})
    return variant


def box_fit(sequence, index, take):
    """Why `take` can't be box `index` as the Timeline and the saved boxes are now, from the first rule it fails, or ""."""
    entry, directory = take["entry"], os.path.join(sequence.folder, take["folder"])
    if not _files(directory, entry):
        return "its files are missing"
    if entry.get("imported"):
        return joins(sequence, index, directory, entry)
    seed = _seed(take)
    if seed is None:
        return "seed not recorded"
    if entry["index"] != index + 1:
        return f"it was rendered as box {entry['index']}"
    variant = _parsed_for_native_box_take(sequence.parsed, index, seed, entry)
    problem = timeline_node.box_problem(variant, index, entry, sequence.folder, sequence.entries, sequence.known,
                                        sequence.context, sequence.is_done, files=directory,
                                        manifest=sequence.manifest,
                                        take_index=getattr(sequence, "take_index", None))
    if problem:
        kind, sentence = problem
        return WHY.get(kind) or sentence[:1].lower() + sentence[1:].removesuffix(".")
    return joins(sequence, index, directory, entry)


def joins(sequence, index, directory, entry):
    """"" when box `index`'s take in `directory` joins the saved boxes beside it, else which one changed. A take that
    carried frames must start as the box before ends, and the box after, when it carried frames, must start as the
    take ends, within TOLERANCE."""
    parsed = getattr(sequence, "parsed", None)
    prev_idx = rules.previous_index(parsed, index) if parsed is not None else (index - 1 if index else None)
    next_idx = rules.following_index(parsed, index) if parsed is not None else index + 1
    neighbor_window = getattr(sequence, "neighbor_window", None)
    entry_has_latents = store.has_segment_latents(directory, entry)
    carried = entry.get("context_frames") or 0
    if carried > 0 and entry_has_latents:
        prev_entry_index = prev_idx + 1 if prev_idx is not None else None
        before = sequence.entries.get(prev_entry_index) if prev_entry_index is not None else None
        tokens = tokens_for_frames(carried)
        if before is None:
            return "the box before changed"
        if store.has_segment_latents(sequence.folder, before):
            if not (_parent(entry, before)
                    or _same(_window(directory, entry, tokens, True),
                             neighbor_window(prev_entry_index, before, tokens, False) if neighbor_window is not None
                             else _window(sequence.folder, before, tokens, False))):
                return "the box before changed"
        elif not before.get("imported") or not store.has_segment_media(sequence.folder, before):
            return "the box before changed"
    next_entry_index = next_idx + 1 if next_idx is not None else None
    after = sequence.entries.get(next_entry_index) if next_entry_index is not None else None
    following = (after or {}).get("context_frames") or 0
    if following > 0 and entry_has_latents and store.has_segment_latents(sequence.folder, after):
        tokens = tokens_for_frames(following)
        if not (_parent(after, entry)
                or _same(_window(directory, entry, tokens, False),
                         neighbor_window(next_entry_index, after, tokens, True) if neighbor_window is not None
                         else _window(sequence.folder, after, tokens, True))):
            return "the box after changed"
    return ""


def _parent(child, parent):
    """Whether `child` recorded `parent` as the render it continued from. Context noise changes the carried frames,
    so such a child's latents never match its parent's end exactly."""
    return bool(child.get("carried_from")) and store.matches_lineage(parent, child.get("carried_from"))


def _window(folder, entry, tokens, first):
    """The first or last `tokens` video latent frames of saved `entry`."""
    return store.load_video_edge(folder, entry, tokens, first)


def _same(one, other):
    return one.shape == other.shape and (one.float() - other.float()).abs().max().item() <= TOLERANCE


def bridge_fit(sequence, bridge, take):
    """Why `take` can't be the Timeline's `bridge` as the saved boxes are now, from the first rule it fails, or ""."""
    entry, directory = take["entry"], os.path.join(sequence.folder, take["folder"])
    if not _files(directory, entry):
        return "its files are missing"
    seed = _seed(take)
    if seed is None:
        return "seed not recorded"
    variant = _parsed_with_bridge_seed(sequence.parsed, bridge["before"], seed)
    chosen = next(item for item in variant.bridges if item["before"] == bridge["before"])
    trouble = bridges.problem(variant, chosen)
    if trouble:
        return trouble
    index = bridges.position(variant, chosen)
    prev_idx = rules.previous_index(variant, index)
    before_pair = bridges._resolve_side(sequence.folder, variant, sequence.manifest, prev_idx) if prev_idx is not None else None
    if before_pair is None and prev_idx is not None and sequence.done(prev_idx) and (prev_idx + 1) in sequence.entries:
        before_pair = (sequence.folder, sequence.entries[prev_idx + 1])
    after_pair = bridges._resolve_side(sequence.folder, variant, sequence.manifest, index)
    if after_pair is None and sequence.done(index) and (index + 1) in sequence.entries:
        after_pair = (sequence.folder, sequence.entries[index + 1])
    waiting = []
    if prev_idx is not None and before_pair is None:
        waiting.append(prev_idx + 1)
    if after_pair is None:
        waiting.append(index + 1)
    if waiting:
        return f"render {' and '.join(f'box {number}' for number in waiting)} first"
    before_dir, before_entry = before_pair
    after_dir, after_entry = after_pair
    wanted = bridges.key(variant, chosen, sequence.bridge_known, folder=sequence.folder, manifest=sequence.manifest,
                         pin_target_audio=getattr(sequence, "pin_target_audio", False))
    return bridges.reason(
        sequence.folder,
        entry,
        wanted,
        before_entry,
        after_entry,
        files=directory,
        before_dir=before_dir,
        after_dir=after_dir,
        timeline=variant,
        manifest=sequence.manifest,
        before_index=prev_idx,
        after_index=index,
    )


def layer_fit(sequence, layer_id, take):
    """Why `take` can't be video `layer_id` as the Timeline is now, from the first rule it fails, or ""."""
    entry, directory = take["entry"], os.path.join(sequence.folder, take["folder"])
    if not _files(directory, entry):
        return "its files are missing"
    seed = _seed(take)
    if seed is None:
        return "seed not recorded"
    clip_id = (entry.get("timeline") or {}).get("box")
    index = next((number for number, item in enumerate(sequence.parsed.boxes) if item.id == clip_id), None)
    if index is None:
        return "its clip isn't in the Timeline"
    found = layers.layer_of(sequence.parsed, layer_id)
    if found is None or found[0] != index:
        return "its video isn't in the clip"
    why = layers.reason(directory, sequence.parsed, index, {**found[1], "seed": seed}, entry, sequence.known,
                        sequence.context)
    return why[:1].lower() + why[1:].removesuffix(".")


def patch_fit(sequence, patch_id, take):
    """Why `take` can't be used for patch `patch_id` as the Timeline is now, or ''."""
    from . import patches as patch_rules, stacks
    entry, directory = take["entry"], os.path.join(sequence.folder, take["folder"])
    if not _files(directory, entry):
        return "its files are missing"
    found_box_idx, found_patch = None, None
    for idx, box_patches in enumerate(getattr(sequence.parsed, "patches", []) or []):
        for item in box_patches:
            if item.get("id") == patch_id:
                found_box_idx, found_patch = idx, item
                break
        if found_patch is not None:
            break
    if found_patch is None:
        return "its patch isn't in the Timeline"
    resolved = stacks._resolve_base_entry(sequence.folder, sequence.parsed, sequence.manifest, found_box_idx)
    if resolved is not None:
        active_base = resolved[1].get("created")
    else:
        st_list = getattr(sequence.parsed, "source_take", None) or []
        active_base = st_list[found_box_idx] if found_box_idx < len(st_list) else None
    if patch_rules.is_stale_ai_patch(found_patch, entry, active_base):
        return "its clip take changed"
    return ""


def warnings(sequence, index):
    """What putting another take in place for box `index` leaves to render again: the later boxes that remember a
    frame of it, then the rendered bridges on either side of it."""
    box_id = sequence.parsed.boxes[index].id
    numbers = [later + 1 for later in rules.render_order(sequence.parsed)
               if later != index and sequence.done(later) and any(
                   item.get("box") == box_id for item in
                   (sequence.entries[later + 1].get("timeline") or {}).get("memories", []))]
    found = []
    if len(numbers) == 1:
        found.append(f"Box {numbers[0]} remembers a frame of box {index + 1} and will need a new render.")
    elif numbers:
        listed = ", ".join(map(str, numbers[:-1])) + f" and {numbers[-1]}"
        found.append(f"Boxes {listed} remember a frame of box {index + 1} and will need a new render.")
    following = rules.following_index(sequence.parsed, index)
    adjacent = {index} if following is None else {index, following}
    done = {number for number in range(len(sequence.parsed.boxes)) if sequence.done(number)}
    for state in bridges.states(sequence.folder, sequence.parsed, sequence.manifest, done, sequence.bridge_known,
                                pin_target_audio=getattr(sequence, "pin_target_audio", False)):
        if state.status == "done" and state.index in adjacent:
            found.append(f"The bridge before box {state.index + 1} will need a new render.")
    for bridge in sequence.parsed.replacements:
        at = replacement.position(sequence.parsed, bridge)
        if at in adjacent and (bridge.get("review") or bridge.get("selected")):
            found.append(f"The replacement before box {at + 1} reads this box's footage: confirm its region "
                         "again and select a new candidate; until then the full video plays the original cut.")
    return found


MARKS = "takes_marks.json"


def marks(folder):
    """{created: {"rating", "tag"}} for the renders of the sequence in `folder`; {} when none or unreadable."""
    try:
        with open(os.path.join(folder, MARKS), encoding="utf-8") as handle:
            found = json.load(handle).get("takes")
    except (OSError, ValueError, AttributeError):
        return {}
    return found if isinstance(found, dict) else {}


def mark(folder, created, rating, tag):
    """Saves a render's rating (1-5, or 0) and short tag, keyed by when it was rendered; no rating and no tag clears
    the mark."""
    if not isinstance(created, str) or not created:
        raise ValueError("H3 Timeline: a take mark needs the render's time")
    if type(rating) is not int or not 0 <= rating <= 5:
        raise ValueError("H3 Timeline: a take rating is a whole number from 0 to 5")
    if not isinstance(tag, str) or len(tag) > 40:
        raise ValueError("H3 Timeline: a take tag is text of at most 40 characters")
    found = marks(folder)
    if rating or tag.strip():
        found[created] = {"rating": rating, "tag": tag.strip()}
    else:
        found.pop(created, None)
    path = os.path.join(folder, MARKS)
    atomic_io.atomic_write_json(path, {"version": 1, "takes": found}, indent=1, ensure_ascii=False,
                                prefix=".take_marks_", suffix=".tmp")


def _marked(created, found):
    record = found.get(created) or {}
    return {"rating": record.get("rating", 0), "tag": record.get("tag", "")}


def _generation(entry):
    """{"generation": what made a take}, for its row: the size and length of its video, then the models, LoRAs, and
    optional weight provenance its run loaded. Takes saved before those were recorded have only the video's; {} when
    there is nothing to say."""
    video, run = entry.get("video"), entry.get("generation")
    found = {key: video[key] for key in ("width", "height", "frames", "fps")
             if isinstance(video, dict) and video.get(key)}
    if isinstance(run, dict):
        found.update({key: run[key] for key in ("models", "loras") if isinstance(run.get(key), list)})
        found.update({key: run[key] for key in ("vaes", "clips", "weight_dtypes", "bundled_weights")
                      if isinstance(run.get(key), list) and run[key]})
        if isinstance(run.get("fingerprints"), dict) and run["fingerprints"]:
            found["fingerprints"] = run["fingerprints"]
    return {"generation": found} if found else {}


def _in_use(entry, found, *, sequence_name=None, folder=None):
    if entry is None:
        return None
    created = entry.get("created")
    item = {"created": created, "seed": (entry.get("timeline") or {}).get("seed"),
            "carried_from": entry.get("carried_from"), **_marked(created, found), **_generation(entry)}
    if sequence_name:
        subfolder = f"h3_sequences/{sequence_name}"
        video = entry.get("video")
        if isinstance(video, dict) and video.get("file"):
            item["video"] = {"filename": video["file"], "type": "output", "v": created, "subfolder": subfolder}
        stem = entry.get("stem")
        if folder and stem:
            thumb_file = f"{stem}_last.png"
            if os.path.isfile(os.path.join(folder, thumb_file)):
                item["thumb"] = {"filename": thumb_file, "type": "output", "v": created, "subfolder": subfolder}
    if entry.get("imported"):
        item["imported"] = True
        item["source_name"] = entry.get("source_name") or ""
    return item


def _listed(sequence, take, why, found):
    entry = take["entry"]
    created, video = entry.get("created"), entry.get("video")
    subfolder = f"h3_sequences/{sequence.name}/{take['folder']}"
    item = {"folder": take["folder"], "created": created, "seed": _seed(take), "usable": not why, "why": why,
            "bytes": take["bytes"], "carried_from": entry.get("carried_from"), **_marked(created, found),
            **_generation(entry),
            "video": None if not video else {"filename": video["file"], "type": "output", "v": created,
                                             "subfolder": subfolder}}
    stem = entry.get("stem")
    if stem:
        thumb_file = f"{stem}_last.png"
        if os.path.isfile(os.path.join(sequence.folder, take["folder"], thumb_file)):
            item["thumb"] = {"filename": thumb_file, "type": "output", "v": created, "subfolder": subfolder}
    if entry.get("imported"):
        item["imported"] = True
        item["source_name"] = entry.get("source_name") or ""
    return item


def listing_for_sequence(sequence, box_id, *, patch_id=None, cancelled=None):
    """Build the takes listing response for an already-loaded `_Sequence` (caller holds read/write lock)."""
    _check_cancelled(cancelled)
    noted = marks(sequence.folder)
    found = {"ok": True, "busy": busy(sequence.folder), "box": None, "bridge": None}
    if box_id is not None:
        index = sequence.index(box_id)
        bridge = sequence.bridge(box_id)
        prev_idx = rules.previous_index(sequence.parsed, index)
        before = sequence.in_use("box", sequence.parsed.boxes[prev_idx].id) if prev_idx is not None else None
        box_takes = []
        for take in sequence.takes_of("box", box_id):
            _check_cancelled(cancelled)
            box_takes.append(_listed(sequence, take, box_fit(sequence, index, take), noted))
        found["box"] = {
            "in_use": _in_use(sequence.in_use("box", box_id), noted,
                              sequence_name=sequence.name, folder=sequence.folder),
            "takes": box_takes,
            "warnings": warnings(sequence, index),
            "before": (
                {"created": before.get("created") if before else None, "number": prev_idx + 1}
                if prev_idx is not None else None
            ),
        }
        if bridge is not None:
            bridge_takes = []
            for take in sequence.takes_of("bridge", box_id):
                _check_cancelled(cancelled)
                bridge_takes.append(_listed(sequence, take, bridge_fit(sequence, bridge, take), noted))
            found["bridge"] = {
                "in_use": _in_use(sequence.in_use("bridge", box_id), noted,
                                  sequence_name=sequence.name, folder=sequence.folder),
                "takes": bridge_takes,
            }
    if patch_id:
        patch_takes = []
        for take in sequence.takes_of("patch", patch_id):
            _check_cancelled(cancelled)
            patch_takes.append(_listed(sequence, take, patch_fit(sequence, patch_id, take), noted))
        found["patch"] = {
            "in_use": _in_use(sequence.in_use("patch", patch_id), noted,
                              sequence_name=sequence.name, folder=sequence.folder),
            "takes": patch_takes,
        }
    elif box_id is None:
        sequence.index(box_id)
    return found


def listing(body, *, cancelled=None):
    """{"ok", "busy", "box", "bridge", "patch"?}: the take in use and the saved takes of box `body["box"]` with the
    warnings, then the same for the bridge before it, and/or patch `body["patch"]` when named."""
    try:
        _check_cancelled(cancelled)
        if not isinstance(body, dict):
            raise ValueError(REQUEST)
        parsed, folder, known, context = timeline_node.read_request(body)
        _check_cancelled(cancelled)
        with continuity.sequence_read_lock(folder):
            _check_cancelled(cancelled)
            sequence = _Sequence(body, parsed=parsed, folder=folder, known=known, context=context, cancelled=cancelled)
            return listing_for_sequence(sequence, body.get("box"), patch_id=body.get("patch"), cancelled=cancelled)
    except ERRORS as error:
        return {"ok": False, "error": str(error)}


def rate(body):
    """{"ok"} after saving body["rating"] and body["tag"] for the render made at body["created"] in the posted
    Timeline's sequence."""
    try:
        if not isinstance(body, dict):
            raise ValueError(REQUEST)
        parsed, folder, known, context = timeline_node.read_request(body)
        with continuity.sequence_lock(folder):
            mark(folder, body.get("created"), body.get("rating"), body.get("tag", ""))
            generation_history.record_take_rating(
                os.path.basename(folder),
                folder,
                body.get("created"),
                body.get("rating"),
                body.get("tag", ""),
            )
            return {"ok": True}
    except ERRORS as error:
        return {"ok": False, "error": str(error)}


def _seed_wanted(sequence, kind, box_id):
    """The seed the posted Timeline gives box `box_id`, the bridge before it, or patch `box_id`."""
    if kind == "box":
        return sequence.parsed.boxes[sequence.index(box_id)].seed
    if kind == "patch":
        _, patch = sequence.patch(box_id)
        return patch.get("seed") if patch else None
    bridge = sequence.bridge(box_id)
    return bridge["seed"] if bridge else None


def use(body, *, managed_owner=None):
    """Puts saved take `body["take"]` in place for box `body["box"]`, for patch `body["patch"]`, or for the bridge
    before it with `"bridge": true`, once the posted Timeline gives it the take's seed: {"ok": True} or {"ok": False,
    "error"}. A take already in place with the posted `created` and seed answers ok, so a request sent twice moves
    nothing."""
    try:
        from .timeline_api.service import authorize_sequence
        if not isinstance(body, dict):
            raise ValueError(REQUEST)
        parsed, folder, known, context = timeline_node.read_request(body)
        with continuity.sequence_lock(folder):
            authorize_sequence(body.get("name"), managed_owner, "take_use")
            sequence = _Sequence(body, parsed=parsed, folder=folder, known=known, context=context)
            if busy(sequence.folder):
                return {"ok": False, "error": BUSY}
            if body.get("patch"):
                kind, box_id = "patch", body.get("patch")
            elif body.get("bridge") is True:
                kind, box_id = "bridge", body.get("box")
            else:
                kind, box_id = "box", body.get("box")
            wanted = _seed_wanted(sequence, kind, box_id)
            take = next((item for item in sequence.saved if item["folder"] == body.get("take")), None)
            if take is None:
                current = _in_use(sequence.in_use(kind, box_id), {}) or {}
                if (current.get("created") is not None and current["created"] == body.get("created")
                        and (current.get("imported") or current["seed"] == wanted)):
                    return {"ok": True, "created": current.get("created")}
                return {"ok": False, "error": "This take is no longer saved."}
            if _target(take["entry"]) != (kind, box_id):
                return {"ok": False, "error": "This take belongs to another patch." if kind == "patch" else "This take belongs to another box."}
            why = sequence.why(take)
            if why:
                return {"ok": False, "error": f"This take can't be used: {why}."}
            incoming = take["entry"]
            if not incoming.get("imported") and _seed(take) != wanted:
                return {"ok": False, "error": "Send the Timeline with this take's seed."}
            replaced = sequence.in_use(kind, box_id)
            _put_back(sequence, kind, box_id, take)
            generation_history.sync_sequence(sequence.name, sequence.folder)
            result = {"ok": True, "created": incoming.get("created")}
            if kind == "box" and (incoming.get("imported") or (replaced and replaced.get("imported"))):
                is_imp = bool(incoming.get("imported"))
                result["box_patch"] = {
                    "imported": is_imp,
                    "import_name": incoming.get("source_name") if is_imp else None,
                    "frames": store.played_frames(incoming),
                    "exact": True if is_imp else None,
                }
            return result
    except ERRORS as error:
        return {"ok": False, "error": str(error)}


def _put_back(sequence, kind, box_id, take, *, incremental=False):
    """Moves `take` into place for the box, bridge, or patch, and what was in place to a new folder under takes/, then
    writes the manifest; when it can't be written, the files go back where they were."""
    entry, now = take["entry"], datetime.datetime.now()
    manifest, current = sequence.manifest, None
    if kind == "box":
        index = sequence.index(box_id) + 1
        current = sequence.in_use("box", box_id)
        if any(item["stem"] == entry["stem"] and item is not current for item in manifest["segments"]):
            raise ValueError("H3 Timeline: another box's take uses this take's file names now; regenerate the box "
                             "instead")
        entry = take["entry"] = {**entry, "index": index}
    elif kind == "patch":
        current = sequence.in_use("patch", box_id)
        if entry.get("patch") != box_id:
            entry = take["entry"] = {**entry, "patch": box_id}
    elif kind == "bridge":
        current = sequence.in_use("bridge", box_id)
    earlier = None
    if current is not None and current["stem"] != entry["stem"]:
        # The box/bridge/patch take in place has other file names: it goes to takes/ first.
        earlier = store.move_take(sequence.folder, current["stem"], now)
    try:
        archived, moves = store.put_back_take(sequence.folder, entry["stem"], take["folder"], now)
    except Exception:
        if earlier:
            store.put_back_take(sequence.folder, current["stem"], earlier, now)
        raise
    try:
        store.write_manifest(sequence.folder, _manifest_with(manifest, kind, box_id, take, archived or earlier, now))
    except Exception:
        store.undo_moves(sequence.folder, moves, archived)
        if earlier:
            store.put_back_take(sequence.folder, current["stem"], earlier, now)
        raise
    if incremental:
        added = [rel for rel in (earlier, archived) if rel]
        sequence.reload(removed_folder=take["folder"], added_folders=added)
    else:
        sequence.reload()


def _manifest_with(manifest, kind, box_id, take, archived, now):
    """A copy of `manifest` with `take` in place for the box, bridge, or patch, what was in place listed under takes as
    `archived` (when anything was), and no full video."""
    entry, manifest = take["entry"], copy.deepcopy(manifest)
    manifest["takes"] = [item for item in manifest.get("takes", []) if item.get("folder") != take["folder"]]
    if archived:
        owner_key = {"bridge": {"bridge": box_id}, "patch": {"patch": box_id}}.get(kind, {"index": entry.get("index")})
        manifest["takes"].append({**owner_key,
                                  "archived": now.isoformat(timespec="seconds"), "folder": archived})
    if kind == "patch":
        listed = manifest.setdefault("patches", [])
        spot = next((number for number, item in enumerate(listed) if item.get("patch") == box_id), None)
        if spot is None:
            listed.append(entry)
        else:
            listed[spot] = entry
    elif kind == "bridge":
        listed = manifest.setdefault("bridges", [])
        spot = next((number for number, item in enumerate(listed) if item.get("box") == box_id), None)
        if spot is None:
            listed.append(entry)
        else:
            listed[spot] = entry
    else:
        manifest["segments"] = sorted([item for item in manifest["segments"]
                                       if item["index"] != entry["index"] and store.box_of(item) != box_id]
                                      + [entry], key=lambda item: item["index"])
    manifest.pop("full_video", None)
    return manifest


def _put_back_or_skip(sequence, kind, box_id, take, *, incremental=False):
    try:
        _put_back(sequence, kind, box_id, take, incremental=incremental)
    except OSError:
        return False
    return True


def _follow_sequence(sequence, *, cancelled=None):
    """Run seed-following on an already-locked `_Sequence`. Avoids scanning takes/ when everything is already done."""
    _check_cancelled(cancelled)
    if busy(sequence.folder) or not os.path.isdir(os.path.join(sequence.folder, "takes")):
        return []
    followed = []
    vacated = set(sequence.manifest.get("vacated") or ())
    for index in rules.render_order(sequence.parsed):
        item = sequence.parsed.boxes[index]
        _check_cancelled(cancelled)
        if item.id in vacated or sequence.done(index):
            continue
        if not sequence.saved:
            return followed
        want_imported = rules.is_imported(sequence.parsed, index)
        take = next((take for take in sequence.takes_of("box", item.id)
                     if bool((take.get("entry") or {}).get("imported")) == want_imported
                     and _seed(take) == item.seed and not box_fit(sequence, index, take)), None)
        if take is not None and _put_back_or_skip(sequence, "box", item.id, take, incremental=True):
            followed.append({"box": item.id, "created": take["entry"].get("created")})
    if sequence.parsed.bridges:
        done = {number for number in range(len(sequence.parsed.boxes)) if sequence.done(number)}
        for state in bridges.states(sequence.folder, sequence.parsed, sequence.manifest, done, sequence.bridge_known,
                                    pin_target_audio=getattr(sequence, "pin_target_audio", False)):
            _check_cancelled(cancelled)
            if state.status not in ("pending", "next"):
                continue
            if not sequence.saved:
                return followed
            box_id = state.bridge["before"]
            take = next((take for take in sequence.takes_of("bridge", box_id)
                         if _seed(take) == state.bridge["seed"] and not bridge_fit(sequence, state.bridge, take)), None)
            if take is not None and _put_back_or_skip(sequence, "bridge", box_id, take, incremental=True):
                followed.append({"bridge": box_id, "created": take["entry"].get("created")})
    return followed


def follow(body, *, cancelled=None):
    """Where what is in place isn't done, puts back the newest saved take that has the seed the posted Timeline names
    and can be used: box by box in order, then bridge by bridge. Nothing while the sequence renders. Returns what it
    put back, as [{"box" or "bridge": id, "created"}]."""
    _check_cancelled(cancelled)
    if not isinstance(body, dict):
        raise ValueError(REQUEST)
    parsed, folder, known, context = timeline_node.read_request(body)
    with continuity.sequence_lock(folder):
        from .timeline_api.service import authorize_sequence
        authorize_sequence(body.get("name"), None, "take_follow")
        sequence = _Sequence(body, parsed=parsed, folder=folder, known=known, context=context, cancelled=cancelled)
        return _follow_sequence(sequence, cancelled=cancelled)


def _chosen(sequence, body):
    """The saved takes `body["scope"]` names: "take", the listed folder `body["take"]`; "other", every take of box
    `body["box"]`, or of the bridge before it with `"bridge": true`; "unusable", every take that can't be used;
    "unused", every archived take in `takes/` across clips, bridges, layers, and patches."""
    scope = body.get("scope")
    if scope == "take":
        return [take for take in sequence.saved if take["folder"] == body.get("take")]
    if scope == "other":
        if body.get("patch"):
            return sequence.takes_of("patch", body.get("patch"))
        return sequence.takes_of("bridge" if body.get("bridge") is True else "box", body.get("box"))
    if scope == "unusable":
        return [take for take in sequence.saved if sequence.why(take)]
    if scope == "unused":
        active_created = {
            entry.get("created")
            for _, _, _, entry in _active_manifest_items(sequence.manifest)
            if isinstance(entry.get("created"), str) and entry.get("created")
        }
        chosen = []
        for take in sequence.saved:
            created = (take.get("entry") or {}).get("created")
            if not (isinstance(created, str) and created):
                continue
            if created not in active_created:
                chosen.append(take)
        return chosen
    raise ValueError(f"H3 Timeline: there is no takes scope {scope!r}")


def _mark_vacated(manifest, box_id):
    vacated = list(manifest.get("vacated") or [])
    if box_id not in vacated:
        vacated.append(box_id)
    manifest["vacated"] = vacated
    for key in ("full_video", "draft_video", "preview_video", "partial_video"):
        manifest.pop(key, None)


def _parse_active_take_key(key):
    """Parse an active_takes key into `(kind, target_id)`."""
    if not isinstance(key, str) or not key:
        raise ValueError("H3 Timeline: active_takes keys must be non-empty strings")
    if key.startswith("bridge:"):
        target = key[len("bridge:"):]
        if not target:
            raise ValueError(f"H3 Timeline: invalid bridge active_takes key {key!r}")
        return "bridge", target
    if key.startswith("layer:"):
        target = key[len("layer:"):]
        if not target:
            raise ValueError(f"H3 Timeline: invalid layer active_takes key {key!r}")
        return "layer", target
    if key.startswith("patch:"):
        target = key[len("patch:"):]
        if not target:
            raise ValueError(f"H3 Timeline: invalid patch active_takes key {key!r}")
        return "patch", target
    return "box", key


def _active_manifest_items(manifest):
    """Return `(kind, key, target_id, entry)` tuples across active segments, bridges, layers, and patches."""
    found = []
    for entry in manifest.get("segments", []):
        if not isinstance(entry, dict):
            continue
        box_id = store.box_of(entry)
        if box_id:
            found.append(("box", box_id, box_id, entry))
    for entry in manifest.get("bridges", []):
        if not isinstance(entry, dict):
            continue
        box_id = entry.get("box") or (entry.get("timeline") or {}).get("bridge")
        if box_id:
            found.append(("bridge", f"bridge:{box_id}", box_id, entry))
    for entry in manifest.get("layers", []):
        if not isinstance(entry, dict):
            continue
        layer_id = entry.get("layer") or (entry.get("timeline") or {}).get("layer")
        if layer_id:
            found.append(("layer", f"layer:{layer_id}", layer_id, entry))
    for entry in manifest.get("patches", []):
        if not isinstance(entry, dict):
            continue
        patch_id = entry.get("patch") or (entry.get("timeline") or {}).get("patch")
        if patch_id:
            found.append(("patch", f"patch:{patch_id}", patch_id, entry))
    return found


def active_takes_map(manifest, parsed=None):
    """Map each box, bridge, layer, and non-take patch target to its active immutable `created` ID or None when vacated."""
    result = {}
    if parsed is not None:
        for box in getattr(parsed, "boxes", ()):
            result[box.id] = None
        for bridge in getattr(parsed, "all_bridges", ()):
            if isinstance(bridge, dict) and bridge.get("before") and bridges.bridge_mode(bridge) != "replace":
                result[f"bridge:{bridge['before']}"] = None
        raw_layers = getattr(parsed, "layers", None) or {}
        layer_groups = raw_layers.values() if isinstance(raw_layers, dict) else raw_layers
        for box_layers in layer_groups:
            for layer in box_layers or ():
                if isinstance(layer, dict) and layer.get("id"):
                    result[f"layer:{layer['id']}"] = None
        for box_patches in getattr(parsed, "patches", ()):
            for patch in box_patches or ():
                if isinstance(patch, dict) and patch.get("kind") != "take" and patch.get("id"):
                    result[f"patch:{patch['id']}"] = None
    for _kind, key, _target_id, entry in _active_manifest_items(manifest or {}):
        created = entry.get("created")
        if isinstance(created, str) and created:
            result[key] = created
    for box_id in (manifest or {}).get("vacated") or ():
        if isinstance(box_id, str) and box_id and box_id not in result:
            result[box_id] = None
    return result


def _entry_files_present(directory, entry):
    if not entry or not entry.get("stem"):
        return False
    if store.has_segment_media(directory, entry):
        return True
    video = entry.get("video")
    if isinstance(video, dict) and video.get("file"):
        return False
    return store.has_segment_latents(directory, entry)


def _archive_record(kind, entry, relative, now):
    ts = now.isoformat(timespec="seconds")
    if kind == "bridge":
        return {"bridge": entry.get("box") or (entry.get("timeline") or {}).get("bridge"),
                "archived": ts, "folder": relative}
    if kind == "layer":
        return {"layer": entry.get("layer") or (entry.get("timeline") or {}).get("layer"),
                "archived": ts, "folder": relative}
    if kind == "patch":
        return {"patch": entry.get("patch") or (entry.get("timeline") or {}).get("patch"),
                "archived": ts, "folder": relative}
    return {"index": entry.get("index"), "archived": ts, "folder": relative}


def _archive_stem_tracked(folder, stem, now, all_moves, created_archives):
    """Move all files of `stem` into a new takes/<stem>_<ts>/ folder via os.replace, tracking every move."""
    names = store._stem_files(folder, stem)
    if not names:
        return None
    relative = store._take_folder(folder, stem, now)
    created_archives.append(relative)
    for name in names:
        src = os.path.join(folder, name)
        dst = os.path.join(folder, relative, name)
        os.replace(src, dst)
        all_moves.append((src, dst))
    return relative


def reconcile(body):
    """Atomically reconcile `manifest.json` and `takes/` to match `body["active_takes"]` under `sequence_lock`.
    Pre-validates all requested takes before moving any files, rolls back all moves on I/O error, rejects when busy,
    and reports permanently deleted takes in `missing` while syncing all other valid takes."""
    try:
        from .timeline_api.service import authorize_sequence
        if not isinstance(body, dict):
            raise ValueError(REQUEST)
        wanted = body.get("active_takes")
        if not isinstance(wanted, dict):
            raise ValueError("H3 Timeline: active_takes must be a JSON object")
        for key, created_id in wanted.items():
            _parse_active_take_key(key)
            if created_id is not None and (not isinstance(created_id, str) or not created_id):
                raise ValueError(f"H3 Timeline: invalid take id for {key!r}")
        parsed, folder, known, context = timeline_node.read_request(body)
        with continuity.sequence_lock(folder):
            authorize_sequence(body.get("name"), None, "take_reconcile")
            if busy(folder):
                return {"ok": False, "busy": True, "error": BUSY}
            folder_exists = os.path.isdir(folder)
            manifest = store.load_manifest(folder) if folder_exists else store.empty_manifest(parsed.boxes and body.get("name") or "")
            archived_list = saved_takes(folder) if folder_exists else []

            active_items = _active_manifest_items(manifest)
            active_by_key = {key: (kind, target_id, entry) for kind, key, target_id, entry in active_items}
            active_by_target_created = {
                (kind, target_id, entry["created"]): (kind, key, target_id, entry)
                for kind, key, target_id, entry in active_items
                if isinstance(entry.get("created"), str) and entry["created"]
            }
            archived_by_target_created = {}
            for take in archived_list:
                entry = take.get("entry")
                if isinstance(entry, dict) and isinstance(entry.get("created"), str) and entry["created"]:
                    take_kind, take_target_id = _target(entry)
                    if take_kind is not None and take_target_id is not None:
                        archived_by_target_created.setdefault((take_kind, take_target_id, entry["created"]), take)

            # Phase 1: Pre-validate every requested take BEFORE moving any file on disk.
            box_index_by_id = {box.id: idx + 1 for idx, box in enumerate(parsed.boxes)}
            kept_entries = {}      # key -> (kind, target_id, entry)
            to_restore = []        # list of (key, kind, target_id, take)
            to_vacate = []         # list of (key, kind, target_id, current_entry_or_None)
            missing = []           # list of {"key", "kind", "id", "created"}
            touched_keys = set()

            for key, created_id in wanted.items():
                kind, target_id = _parse_active_take_key(key)
                if created_id is None:
                    touched_keys.add(key)
                    current = active_by_key.get(key)
                    to_vacate.append((key, kind, target_id, current[2] if current is not None else None))
                    continue

                if key in active_by_key and active_by_key[key][2].get("created") == created_id:
                    entry = active_by_key[key][2]
                    if not folder_exists or not _entry_files_present(folder, entry):
                        missing.append({"key": key, "kind": kind, "id": target_id, "created": created_id})
                        continue
                    touched_keys.add(key)
                    kept_entries[key] = (kind, target_id, copy.deepcopy(entry))
                    continue

                target_created_key = (kind, target_id, created_id)
                if target_created_key in active_by_target_created:
                    _, _, _, entry = active_by_target_created[target_created_key]
                    if not folder_exists or not _entry_files_present(folder, entry):
                        missing.append({"key": key, "kind": kind, "id": target_id, "created": created_id})
                        continue
                    touched_keys.add(key)
                    kept_entries[key] = (kind, target_id, copy.deepcopy(entry))
                    continue

                take = archived_by_target_created.get(target_created_key)
                if take is None:
                    missing.append({"key": key, "kind": kind, "id": target_id, "created": created_id})
                    continue
                entry = take["entry"]
                take_dir = os.path.join(folder, take["folder"])
                if not _entry_files_present(take_dir, entry):
                    missing.append({"key": key, "kind": kind, "id": target_id, "created": created_id})
                    continue
                touched_keys.add(key)
                to_restore.append((key, kind, target_id, take))

            # Build the set of active entries that remain untouched vs displaced, and verify zero stem collisions.
            kept_target_created = {
                (kind, target_id, entry["created"])
                for kind, target_id, entry in kept_entries.values()
                if entry.get("created")
            }
            untouched_entries = {}
            displaced = []
            for kind, key, target_id, entry in active_items:
                entry_id = (kind, target_id, entry.get("created"))
                if key not in touched_keys:
                    if entry_id in kept_target_created:
                        # Moved to a touched key; do not keep twice.
                        continue
                    untouched_entries[key] = (kind, target_id, entry)
                elif entry_id not in kept_target_created:
                    displaced.append((kind, key, target_id, entry))

            required_stems = {}
            for key, (_kind, _target_id, entry) in {**untouched_entries, **kept_entries}.items():
                stem = entry.get("stem")
                if stem:
                    if stem in required_stems:
                        raise ValueError(f"H3 Timeline: conflicting stem {stem!r} while reconciling takes")
                    required_stems[stem] = key
            for key, _kind, _target_id, take in to_restore:
                stem = take["entry"].get("stem")
                if stem:
                    if stem in required_stems:
                        raise ValueError(f"H3 Timeline: another clip uses take stem {stem!r}; cannot restore {key!r}")
                    required_stems[stem] = key

            restore_stems = {take["entry"]["stem"] for _, _, _, take in to_restore if take["entry"].get("stem")}
            displaced_by_stem = {
                entry["stem"]: (kind, entry)
                for kind, _key, _target_id, entry in displaced
                if entry.get("stem")
            }

            cur_vacated = list(manifest.get("vacated") or [])
            next_vacated = list(cur_vacated)
            vacated_boxes = []
            if folder_exists:
                for key, kind, target_id, _entry in to_vacate:
                    if kind == "box":
                        vacated_boxes.append(target_id)
                        if target_id not in next_vacated:
                            next_vacated.append(target_id)
                for key, (kind, target_id, _entry) in kept_entries.items():
                    if kind == "box" and target_id in next_vacated:
                        next_vacated = [item for item in next_vacated if item != target_id]
                for key, kind, target_id, _take in to_restore:
                    if kind == "box" and target_id in next_vacated:
                        next_vacated = [item for item in next_vacated if item != target_id]

            changed = bool(folder_exists and (to_restore or displaced or next_vacated != cur_vacated))
            restored_report = []

            # Phase 2: Perform swaps/archives with full rollback tracking.
            if changed:
                now = datetime.datetime.now()
                all_moves = []
                created_archives = []
                new_manifest = copy.deepcopy(manifest)
                new_takes = list(new_manifest.get("takes", []))
                restored_entries = {}
                try:
                    for kind, _key, _target_id, entry in displaced:
                        stem = entry.get("stem")
                        if not stem or stem in restore_stems:
                            continue
                        rel = _archive_stem_tracked(folder, stem, now, all_moves, created_archives)
                        if rel:
                            new_takes.append(_archive_record(kind, entry, rel, now))

                    for key, kind, target_id, take in to_restore:
                        entry = copy.deepcopy(take["entry"])
                        stem = entry["stem"]
                        if kind == "box" and target_id in box_index_by_id:
                            entry["index"] = box_index_by_id[target_id]
                        elif kind == "patch" and entry.get("patch") != target_id:
                            entry["patch"] = target_id
                        elif kind == "bridge" and entry.get("box") != target_id:
                            entry["box"] = target_id
                        elif kind == "layer" and entry.get("layer") != target_id:
                            entry["layer"] = target_id
                        archived, moves = store.put_back_take(folder, stem, take["folder"], now)
                        all_moves.extend(moves)
                        if archived:
                            created_archives.append(archived)
                            disp_kind, disp_entry = displaced_by_stem.get(stem, (kind, entry))
                            new_takes.append(_archive_record(disp_kind, disp_entry, archived, now))
                        new_takes = [item for item in new_takes if item.get("folder") != take["folder"]]
                        restored_entries[key] = (kind, target_id, entry)
                        restored_report.append({
                            "key": key,
                            "kind": kind,
                            "id": target_id,
                            "created": entry.get("created"),
                        })

                    combined = {**untouched_entries, **kept_entries, **restored_entries}
                    new_segments, new_bridges, new_layers, new_patches = [], [], [], []
                    for _key, (kind, target_id, entry) in combined.items():
                        if kind == "bridge":
                            new_bridges.append(entry)
                        elif kind == "layer":
                            new_layers.append(entry)
                        elif kind == "patch":
                            new_patches.append(entry)
                        else:
                            if target_id in box_index_by_id:
                                entry["index"] = box_index_by_id[target_id]
                            new_segments.append(entry)
                    new_segments.sort(key=lambda e: e.get("index", 0))
                    new_manifest["segments"] = new_segments
                    if new_bridges or "bridges" in new_manifest:
                        new_manifest["bridges"] = new_bridges
                    if new_layers or "layers" in new_manifest:
                        new_manifest["layers"] = new_layers
                    if new_patches or "patches" in new_manifest:
                        new_manifest["patches"] = new_patches
                    new_manifest["takes"] = new_takes
                    if next_vacated:
                        new_manifest["vacated"] = next_vacated
                    else:
                        new_manifest.pop("vacated", None)

                    if parsed.boxes:
                        store.align(new_manifest, [box.id for box in parsed.boxes])

                    for video_key in ("full_video", "draft_video", "preview_video", "partial_video", "delivery_video"):
                        new_manifest.pop(video_key, None)
                    for track_key in [k for k in new_manifest if isinstance(k, str) and k.startswith("track_")]:
                        new_manifest.pop(track_key, None)
                    store.write_manifest(folder, new_manifest)
                    manifest = new_manifest
                    generation_history.sync_sequence(
                        str(body.get("name") or manifest.get("name") or ""),
                        folder,
                    )
                except Exception:
                    store.undo_moves(folder, all_moves, None)
                    for rel in reversed(created_archives):
                        path = os.path.join(folder, rel)
                        if os.path.isdir(path) and not os.listdir(path):
                            os.rmdir(path)
                    raise

            return {
                "ok": True,
                "reconciled": changed,
                "restored": restored_report,
                "vacated": vacated_boxes,
                "missing": missing,
                "active_takes": active_takes_map(manifest, parsed),
            }
    except ERRORS as error:
        return {"ok": False, "error": str(error)}


def clear(body):
    """Archives the active take of box `body["box"]` into takes/ and vacates the clip so a new take can start."""
    try:
        from .timeline_api.service import authorize_sequence
        if not isinstance(body, dict):
            raise ValueError(REQUEST)
        parsed, folder, known, context = timeline_node.read_request(body)
        with continuity.sequence_lock(folder):
            authorize_sequence(body.get("name"), None, "take_clear")
            sequence = _Sequence(body, parsed=parsed, folder=folder, known=known, context=context)
            if busy(sequence.folder):
                return {"ok": False, "error": BUSY}
            box_id = body.get("box")
            sequence.index(box_id)
            manifest = copy.deepcopy(sequence.manifest)
            current = sequence.in_use("box", box_id)
            archived_folder = None
            if current is not None:
                now = datetime.datetime.now()
                before_takes = len(manifest.get("takes", []))
                store.archive_box(sequence.folder, manifest, box_id, now)
                if len(manifest.get("takes", [])) > before_takes:
                    archived_folder = manifest["takes"][-1].get("folder")
                _mark_vacated(manifest, box_id)
                store.write_manifest(sequence.folder, manifest)
                sequence.reload()
                generation_history.sync_sequence(sequence.name, sequence.folder)
            elif box_id not in (manifest.get("vacated") or []):
                _mark_vacated(manifest, box_id)
                store.write_manifest(sequence.folder, manifest)
                sequence.reload()
            result = {"ok": True, "archived": current is not None}
            if archived_folder:
                result["folder"] = archived_folder
            return result
    except ERRORS as error:
        return {"ok": False, "error": str(error)}


def _delete_current(sequence, box_id, protected, apply):
    """Dry-run or permanently delete the active take files of box `box_id` while keeping the clip."""
    sequence.index(box_id)
    current = sequence.in_use("box", box_id)
    if current is None:
        return {"ok": True, "count": 0, "bytes": 0, "protected_by_checkpoints": 0}
    created = current.get("created")
    if created and created in protected:
        return {
            "ok": True,
            "count": 0,
            "bytes": 0,
            "protected_by_checkpoints": 1,
            "protected_note": (
                "Kept 1 take referenced by split clips, active comps, or checkpoints."
            ),
        }
    root = os.path.normcase(os.path.realpath(sequence.folder))
    names = store._stem_files(sequence.folder, current["stem"])
    paths = [os.path.realpath(os.path.join(sequence.folder, name)) for name in names]
    if any(os.path.normcase(os.path.dirname(path)) != root for path in paths):
        raise ValueError("H3 Timeline: a take file to delete is outside the sequence folder")
    total_bytes = 0
    for path in paths:
        try:
            total_bytes += os.path.getsize(path)
        except OSError:
            continue
    if apply:
        moves, staged = [], None
        try:
            if names:
                staged = store._take_folder(sequence.folder, current["stem"], datetime.datetime.now())
                for name, path in zip(names, paths):
                    store._move(path, os.path.join(sequence.folder, staged, name), moves)
            manifest = copy.deepcopy(sequence.manifest)
            manifest["segments"] = [item for item in manifest["segments"] if store.box_of(item) != box_id]
            _mark_vacated(manifest, box_id)
            store.write_manifest(sequence.folder, manifest)
        except Exception:
            store.undo_moves(sequence.folder, moves, staged)
            raise
        if staged:
            shutil.rmtree(os.path.join(sequence.folder, staged), ignore_errors=True)
        sequence.reload()
        _invalidate_disk_bytes_cache(sequence.folder)
        if created:
            generation_history.remove_entries(sequence.name, created_ids=[created])
    return {"ok": True, "count": 1, "bytes": total_bytes, "protected_by_checkpoints": 0}


def delete(body):
    """{"ok": True, "count", "bytes", "protected_by_checkpoints"} for the takes `body["scope"]` names (see `_chosen`),
    or `"current"` for the active take of box `body["box"]`, removed only with `"apply": true`. Any take whose immutable
    `entry["created"]` ID is referenced by a saved checkpoint, active split/freeze/comp in `h3c_projects/`, or the
    posted timeline is skipped. Every folder must sit directly in takes/ before any is removed, and the manifest keeps
    the entries of folders that couldn't be removed."""
    try:
        from . import project_store
        if not isinstance(body, dict):
            raise ValueError(REQUEST)
        parsed, folder, known, context = timeline_node.read_request(body)
        with continuity.sequence_lock(folder):
            from .timeline_api.service import authorize_sequence
            authorize_sequence(body.get("name"), None, "take_delete")
            sequence = _Sequence(body, parsed=parsed, folder=folder, known=known, context=context)
            if busy(sequence.folder):
                return {"ok": False, "error": BUSY}
            protected = set(project_store.referenced_takes(sequence.name))
            raw_tl = body.get("timeline")
            if isinstance(raw_tl, str) and raw_tl.strip():
                try:
                    project_store._collect_timeline_source_takes(json.loads(raw_tl), protected)
                except ValueError:
                    pass
            elif isinstance(raw_tl, dict):
                project_store._collect_timeline_source_takes(raw_tl, protected)
            if body.get("scope") == "current":
                return _delete_current(sequence, body.get("box"), protected, body.get("apply") is True)
            chosen = _chosen(sequence, body)
            protected_count = 0
            if protected:
                eligible = []
                for take in chosen:
                    created = (take.get("entry") or {}).get("created")
                    if created and created in protected:
                        protected_count += 1
                    else:
                        eligible.append(take)
                chosen = eligible
            if body.get("apply") is True and chosen:
                _remove(sequence, chosen)
            result = {
                "ok": True,
                "count": len(chosen),
                "bytes": sum(take["bytes"] for take in chosen),
                "protected_by_checkpoints": protected_count,
            }
            if protected_count:
                result["protected_note"] = (
                    f"Kept {protected_count} take{'s' if protected_count != 1 else ''} referenced by "
                    "split clips, active comps, or checkpoints."
                )
            return result
    except ERRORS as error:
        return {"ok": False, "error": str(error)}


def _remove(sequence, chosen):
    root = os.path.normcase(os.path.realpath(os.path.join(sequence.folder, "takes")))
    paths = [os.path.realpath(os.path.join(sequence.folder, take["folder"])) for take in chosen]
    if any(os.path.normcase(os.path.dirname(path)) != root for path in paths):
        raise ValueError("H3 Timeline: a take to delete is outside takes/")
    removed = []
    try:
        for take, path in zip(chosen, paths):
            shutil.rmtree(path)
            removed.append(take["folder"])
    finally:
        if removed:
            manifest = store.load_manifest(sequence.folder)
            manifest["takes"] = [item for item in manifest.get("takes", []) if item.get("folder") not in removed]
            store.write_manifest(sequence.folder, manifest)
            sequence.reload()
            _invalidate_disk_bytes_cache(sequence.folder)
            removed_set = set(removed)
            removed_created = [
                str((t.get("entry") or {}).get("created") or "").strip()
                for t in chosen
                if t.get("folder") in removed_set and (t.get("entry") or {}).get("created")
            ]
            generation_history.remove_entries(
                sequence.name,
                created_ids=removed_created,
                take_folders=removed,
            )


def _invalidate_disk_bytes_cache(folder):
    try:
        from . import library_service
        library_service.invalidate_disk_bytes_cache(folder)
    except Exception:
        pass


def status(body, *, cancelled=None):
    """The Timeline status for the editor. With `"follow": true` in the body, it follows the Timeline's seeds first
    and lists what it put back as `followed`. Single-pass: parses the timeline and resolves refmods once."""
    _check_cancelled(cancelled)
    if not isinstance(body, dict):
        return timeline_node.request_status(body, materialize=True, materialize_video=False, cancelled=cancelled)
    if body.get("follow") is not True:
        return timeline_node.request_status(body, materialize=True, materialize_video=False, cancelled=cancelled)
    try:
        parsed, folder, known, context = timeline_node.read_request(body)
    except (AttributeError, OverflowError, TypeError, ValueError, OSError) as error:
        return {"ok": False, "error": str(error)}
    _check_cancelled(cancelled)
    followed = []
    preloaded = None
    preloaded_take_index = None
    has_takes_dir = os.path.isdir(os.path.join(folder, "takes"))
    try:
        from .timeline_api.service import authorize_sequence
        authorize_sequence(body.get("name"), None, "take_follow")
        if has_takes_dir and not busy(folder):
            # Optimistically check under shared read lock whether any box/bridge actually needs following.
            need_follow = False
            with continuity.sequence_read_lock(folder):
                _check_cancelled(cancelled)
                manifest_stamp = store.manifest_stamp(folder)
                sequence = _Sequence(body, parsed=parsed, folder=folder, known=known, context=context, cancelled=cancelled)
                vacated = set(sequence.manifest.get("vacated") or ())
                for index, item in enumerate(sequence.parsed.boxes):
                    _check_cancelled(cancelled)
                    if item.id not in vacated and not sequence.done(index):
                        need_follow = True
                        break
                if not need_follow and sequence.parsed.bridges:
                    done = {number for number in range(len(sequence.parsed.boxes)) if sequence.done(number)}
                    for state in bridges.states(sequence.folder, sequence.parsed, sequence.manifest, done, sequence.bridge_known,
                                                pin_target_audio=getattr(sequence, "pin_target_audio", False)):
                        if state.status in ("pending", "next"):
                            need_follow = True
                            break
                if not need_follow:
                    preloaded = (sequence.manifest, sequence.is_done, sequence.reasons,
                                 sequence.stale_cache, sequence.aligned, manifest_stamp)
                    preloaded_take_index = sequence.take_index
            if need_follow:
                with continuity.sequence_lock(folder):
                    _check_cancelled(cancelled)
                    sequence = _Sequence(body, parsed=parsed, folder=folder, known=known, context=context, cancelled=cancelled)
                    followed = _follow_sequence(sequence, cancelled=cancelled)
                    preloaded = (sequence.manifest, sequence.is_done, sequence.reasons,
                                 sequence.stale_cache, sequence.aligned, store.manifest_stamp(folder))
                    preloaded_take_index = sequence.take_index
    except ERRORS:
        followed = []
        preloaded = None
        preloaded_take_index = None
    try:
        found = timeline_node._request_status_prepared(
            body.get("name"), parsed, folder, known, context,
            materialize=True, materialize_video=False, cancelled=cancelled, preloaded=preloaded,
            preloaded_take_index=preloaded_take_index)
    except (AttributeError, OverflowError, TypeError, ValueError, OSError) as error:
        return {"ok": False, "error": str(error)}
    if followed and found.get("ok"):
        found["followed"] = followed
    return found
