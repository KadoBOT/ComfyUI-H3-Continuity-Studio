"""Leaf timeline node helpers: media hashes, clocks, manifest and request readers."""

from .. import audio_tracks
from .. import bridges
from ..nodes_core import assembly as continuity
import hashlib
import json
from .. import layers
import os
from .. import reference_replacements
from .. import refmods
from .. import replacement_candidates
from .. import timeline as rules
from .. import shot_preview
from .. import stacks
from .. import store
from .. import studio_pictures
from .. import timing
from .. import voice_clips

IMAGE_SLOTS = rules.IMAGE_SLOTS


AUDIO_SLOTS = [f"audio{i}" for i in range(1, rules.MAX_REF_AUDIOS + 1)]


EMPTY_TIMELINE = '{"version": 1, "prompt": "", "boxes": []}'


FULL_VIDEO_CRF = 16


MAX_RESOLUTION = 16384


class MediaHashes:
    """SHA-1 of the references and keyframes a box uses; each input is hashed once per run."""

    def __init__(self, images, audios):
        self.images, self.audios, self.digests = images, audios, {}

    def digest(self, name):
        if name not in self.digests:
            digest = hashlib.sha1(name.encode("utf-8"))
            if name in self.images:
                data = self.images[name] if name.startswith('video') else self.images[name][:1]
            else:
                audio = self.audios[name]
                digest.update(str(int(audio["sample_rate"])).encode("utf-8"))
                data = audio["waveform"]
            digest.update(str(tuple(data.shape)).encode("utf-8"))
            # Avoid a second full-video copy while hashing every frame in presentation order.
            for chunk in data if name.startswith('video') else (data,):
                chunk = chunk.detach().float().contiguous().cpu()
                digest.update(chunk.numpy().tobytes())
            self.digests[name] = digest.hexdigest()
        return self.digests[name]

    def of(self, slots, keyframes=True):
        def pick(names):
            return [[name, self.digest(name)] for name in names if name]

        value = {"references": pick(slots.image_inputs), "audios": pick(slots.audio_inputs)}
        if slots.video_inputs:
            value.update(videos=pick(slots.video_inputs), video_audios=pick(slots.video_audio_inputs))
        if keyframes:
            value.update(first=pick([slots.first]), last=pick([slots.last]))
        if slots.refmods:
            value["refmods"] = [{key: ref.get(key) for key in ("slot", "name", "member", "kind", "strength", "stamp")}
                                for ref in slots.refmods]
        return hashlib.sha1(json.dumps(value, sort_keys=True).encode("utf-8")).hexdigest()


def _is_imported_entry(entry):
    return isinstance(entry, dict) and bool(entry.get("imported") or (entry.get("timeline") or {}).get("imported"))


def _layer_entries(manifest):
    return {entry["layer"]: entry for entry in (manifest or {}).get("layers", []) if entry.get("layer")}


def _missing_media_error(parsed, missing):
    labels = []
    for i in sorted(missing):
        src = parsed.import_name[i] if i < len(getattr(parsed, "import_name", ())) else ""
        labels.append(f"clip {i + 1} ({src})" if src else f"clip {i + 1}")
    noun = "clip" if len(labels) == 1 else "clips"
    return f"Cannot export full video: missing imported {noun} {', '.join(labels)} — relink or re-import video."


_MISSING_IMPORTED_REASON = "Imported video file is missing — relink or re-import video."


def _view(name, filename, version):
    return {"filename": filename, "subfolder": f"h3_sequences/{name}", "type": "output", "v": version}


def replacement_states(folder, parsed, manifest, done, known, *, current_takes=None):
    """(each replacement's State, or None while context_frames is unknown; the candidates the full video plays;
    why the full video can't be checked, or "")."""
    if not parsed.replacements:
        return [], [], ""
    context = known.get("context_frames")
    if context is None:
        note = ("Full video not rebuilt: the node's context_frames is unknown, so the selected replacements can't be "
                "checked." if any(item.get("selected") for item in parsed.replacements) else "")
        return None, [], note
    found = replacement_candidates.states(folder, parsed, manifest, done, known, context, current_takes=current_takes)
    return found, list(replacement_candidates.active(found).values()), ""


def selections(folder, parsed, manifest, by_index, is_done, known):
    """{box id, candidate} of each selected candidate the full video plays now, for H3 Save Segment to check again."""
    done = {i for i in range(len(parsed.boxes)) if i + 1 in by_index and is_done(i, by_index[i + 1])}
    _, replaced, _ = replacement_states(folder, parsed, manifest, done, known)
    return [{"box": entry["box"], "candidate": entry["candidate"]} for entry in replaced]


def video_clock(parsed, ordered):
    """Where the full video's (or the video so far's) frames sit on the Timeline, for the Studio's playhead:
    [[first video frame, frames, first Timeline frame, 1 when the Timeline advances with it or 0 while a bridge
    inserts time]] for each of `ordered`'s parts (nodes.ordered_parts), on the 24 fps clock."""
    starts, position = {}, 0
    trim_by_box = {}
    ti_list = getattr(parsed, "trim_in", None) or []
    for index, box in enumerate(parsed.boxes):
        starts[box.id] = position
        if index < len(ti_list) and ti_list[index]:
            trim_by_box[box.id] = int(ti_list[index])
        position += rules.visible_frames(parsed, index)
    clock, video = [], 0
    for entry, first, count, inserted in ordered:
        if "box" not in entry:  # a saved segment names its box in its record; bridges and candidates at the top
            box_id = (entry.get("timeline") or {}).get("box")
            trim_off = 0 if "stack" in entry else trim_by_box.get(box_id, 0)
            at, moves = starts.get(box_id, 0) + max(0, first - trim_off), 1
        elif inserted:
            at, moves = starts.get(entry.get("box"), 0), 0
        else:
            at, moves = starts.get(entry.get("box"), 0) - (entry.get("timeline") or {}).get("left", 0), 1
        clock.append([video, count, at, moves])
        video += count
    return clock


def _clock(parsed, joined, bridges_played, replaced, *, loop_trim=False):
    try:
        return video_clock(parsed, continuity.ordered_parts(joined, bridges_played, replaced, timeline=parsed, loop_trim=loop_trim))
    except (ValueError, KeyError):
        return None


def _manifest_needs_master(folder, parsed, joined, spliced, replaced, track_mode, has_draft, *, loop_trim=False):
    """Manifest-only check (never opens videos with PyAV) for whether a complete timeline needs a master export."""
    if has_draft or track_mode or replaced:
        return True
    try:
        ordered = continuity.ordered_parts(joined, spliced, replaced, timeline=parsed, loop_trim=loop_trim)
    except ValueError:
        return True
    if any(item is not None for item in continuity._video_seams(folder, ordered)):
        return True
    specs = set()
    for entry in [*joined["segments"], *spliced]:
        video = entry.get("video") or {}
        specs.add((
            video.get("width"),
            video.get("height"),
            float(video.get("fps") or 24.0),
            video.get("color_space") or "sRGB",
            video.get("codec") or "H.264",
        ))
    return len(specs) > 1


def video_so_far(name, folder, parsed, manifest, playable, spliced, replaced, soundtrack, managed_owner=None,
                 restack=None, *, make=True):
    """The video so far: the boxes from the first up to the first one without a take, with their bridges and selected
    replacements, and the marked soundtrack (or their own audio), so timing can be checked before every box renders.
    A stacked clip plays the stack of the videos with takes; with every box rendered, it plays until the other
    videos are too. `manifest` holds the stacks in place (stacks.substitute) and `restack` rechecks them.
    With `make=False`, only reads cached preview or active build state without starting an encode.
    Returns ({"record", "boxes", "clock"} or None, building, why it could not be built or "")."""
    count = next((i for i in range(len(parsed.boxes)) if i not in playable), len(parsed.boxes))
    waiting = " ".join(stacks.waiting(folder, parsed, manifest, count)) if parsed.layers else ""
    if count < 1 or (count == len(parsed.boxes) and not waiting) or soundtrack is None:
        return None, False, ""
    indices = {box.id: index for index, box in enumerate(parsed.boxes)}
    joined = {**manifest, "segments": [entry for entry in store.placed(manifest, count)]}
    if len(joined["segments"]) != count or not all(entry.get("video") for entry in joined["segments"]):
        return None, False, ""
    inside = [entry for entry in spliced if indices.get(entry.get("box"), count) < count]
    kept = [entry for entry in replaced if indices.get(entry.get("box"), count) < count]
    try:
        sources = audio_tracks.soundtrack_sources(soundtrack)
    except ValueError:
        return None, False, ""
    record = store.current_full_video(folder, joined, [*inside, *kept], sources, key="preview_video", blend_seams=False)
    state = continuity.full_video_state(folder, "preview")
    note, building = "", bool(state["building"])
    if record is None and make:
        try:
            note = continuity.rebuild_full_video(folder, name, joined, FULL_VIDEO_CRF, inside, soundtrack,
                                                 managed_owner=managed_owner, replaced=kept, background=True,
                                                 kind="preview", restack=restack, timeline=parsed)
        except (OSError, ValueError) as error:
            note = f"Video so far could not be saved: {error}"
        building = continuity.full_video_state(folder, "preview")["building"]
        record = store.current_full_video(folder, joined, [*inside, *kept], sources, key="preview_video", blend_seams=False)
        if building or note == continuity.BUILDING:
            note = ""
        else:
            note = note.replace("Full video", "Video so far", 1)
    elif record is None and not make:
        fp = store.full_video_fingerprint(folder, joined, [*inside, *kept], sources, blend_seams=False)
        if not building and state.get("error") and state.get("fingerprint") == fp:
            note = state["error"].replace("Full video", "Video so far", 1)
    if record is None and (building or (make and note == "")):
        # While the next one builds, the last one keeps playing, so the Studio can swap it in at the same moment.
        earlier = manifest.get("preview_video") or {}
        file, shown = earlier.get("file"), min(int(earlier.get("boxes") or 0), count)
        if shown and file == os.path.basename(file) and os.path.isfile(os.path.join(folder, file)):
            older = {**manifest, "segments": store.placed(manifest, shown)}
            within = [entry for entry in inside if indices.get(entry.get("box"), shown) < shown]
            replacing = [entry for entry in kept if indices.get(entry.get("box"), shown) < shown]
            return {"record": earlier, "boxes": shown, "clock": _clock(parsed, older, within, replacing)}, True, waiting
    if record is None:
        return None, building, note
    return {"record": record, "boxes": count, "clock": _clock(parsed, joined, inside, kept)}, building, waiting


def _check_cancelled(cancelled):
    if cancelled is not None and cancelled.is_set():
        from ..node_contracts import RequestCancelled
        raise RequestCancelled()


def _bridge_item(name, state, folder=None):
    mode = bridges.bridge_mode(state.bridge)
    item = {"box": state.bridge["before"], "mode": mode, "status": state.status}
    if state.bridge.get("bypass") is True:
        item["bypass"] = True
    if mode == "edit":
        item["left"] = int(state.bridge["left"])
        item["right"] = int(state.bridge["right"])
        item["audio_mode"] = state.bridge.get("audio_mode", "keep_original")
    if state.dialogue_warnings:
        item["dialogue_warnings"] = list(state.dialogue_warnings)
    if state.note:
        item["note"] = state.note
    if state.edited_edges:
        item["edited_edges"] = True
    if state.edge_stale:
        item["edge_stale"] = True
    entry = state.entry
    if entry and folder:
        stem = entry.get("stem")
        if stem:
            created = entry.get("created", "")
            last_png = stem + "_last.png"
            if os.path.exists(os.path.join(folder, last_png)):
                item["thumb"] = _view(name, last_png, created)
            first_png = stem + "_first.png"
            if os.path.exists(os.path.join(folder, first_png)):
                item["first_thumb"] = _view(name, first_png, created)
    video = (entry or {}).get("video")
    if video:
        item["video"] = {"file": _view(name, video["file"], entry.get("created", "")),
                         "frames": video["frames"], "fps": video["fps"]}
    return item


def slice_videos(images, audios, slots, start, count, label):
    """`images` and `audios` with each slot in `slots` (and its same-numbered soundtrack) cut to frames
    start..start + count at 24 fps."""
    start = max(0, int(start))
    images, audios = dict(images), dict(audios)
    for slot in slots:
        if slot not in images:
            continue
        frames = images[slot]
        if frames.shape[0] < start + count:
            raise ValueError(f"H3 Timeline: {slot} has {frames.shape[0]} frames, but {label} needs frames {start} to "
                             f"{start + count - 1} of it; connect a longer video or remove {slot} from video_slices")
        images[slot] = frames[start:start + count]
        sound = audios.get(slot.replace("video", "video_audio"))
        if sound is not None:
            rate = sound["sample_rate"]
            first, last = timing.sample_at_frame(start, rate), timing.sample_at_frame(start + count, rate)
            audios[slot.replace("video", "video_audio")] = {**sound, "waveform": sound["waveform"][..., first:last]}
    return images, audios


def box_media(parsed, index, context, images, audios, loaded, voices):
    """(images, audios) box `index` of `parsed` receives: the connected ones with its Timeline audio, voices, Studio
    pictures, sliced videos and appearance plates."""
    box_audios = audio_tracks.for_box(parsed, index, context, audios)
    if parsed.voice_clips:
        box_audios.update(voice_clips.load(parsed, index, voices))
    box_images = {**images, **studio_pictures.load(parsed, index, loaded)} if parsed.pictures else images
    if parsed.video_slices:
        box_images, box_audios = slice_videos(box_images, box_audios, parsed.video_slices,
                                              *rules.video_window(parsed, index, context), f"box {index + 1}")
    return shot_preview.plate_images(parsed, index, box_images, context=context), box_audios


def layers_taken(folder, parsed, manifest, but=None):
    """Whether every layer of `parsed` other than `but` has a saved take."""
    return all(layer_id == but or ((entry := layers.saved(manifest, layer_id)) is not None
                                   and store.has_segment_latents(folder, entry)) for layer_id in layers.ids(parsed))


def read_request(body):
    """(parsed Timeline, sequence folder, known settings, context frames or None) from a status-style request."""
    parsed = rules.parse(body.get("timeline") or EMPTY_TIMELINE)
    reference_replacements.refmods(parsed)
    refmods.resolve(parsed)
    folder = store.sequence_dir(continuity.sequences_root(), body.get("name") or "")
    known = body.get("settings") or {}
    context = known.get("context_frames")
    return parsed, folder, known, None if context in (None, "") else int(context)


def saved_manifest(folder, parsed, persist=False):
    """The sequence's manifest with every saved segment numbered by its box's place in `parsed` (store.align), so a
    box that moved keeps its take. With `persist`, a changed numbering is written back."""
    lock = continuity.sequence_lock(folder) if persist else continuity.sequence_read_lock(folder)
    with lock:
        manifest = store.load_manifest(folder)
        if store.align(manifest, [box.id for box in parsed.boxes]) and persist and os.path.isdir(folder):
            store.write_manifest(folder, manifest)
        return manifest


def attach_soundtrack(record, parsed, manifest):
    if rules.is_loop_trim_active(parsed):
        record["loop_trim"] = True
    try:
        soundtrack = audio_tracks.marked(parsed, manifest.get('reference_audio'))
    except ValueError as error:
        record['export_error'] = str(error)
    else:
        if soundtrack:
            record['soundtrack'] = soundtrack

