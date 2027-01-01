"""The continuity check: for each rendered box it asks the unified AI backend (`story_backend.generate_text`)
whether the box's frames keep the Cast's characters, props and place and the join from the box before, and
measures drift against its scene's first box. It never renders, and writes only the sequence folder's checks.json."""

import asyncio
import base64
import dataclasses
import io
import json
import logging
import os
import re
import secrets
import tempfile
import time
import traceback

import av
import folder_paths
import numpy as np
from PIL import Image

from . import box_checks, check_frames, cut_transitions, export_seams, llm, media, seam_checks, store, story_backend, story_bible, story_keys, story_vram, timing
from . import studio_pictures, reference_replacements
from . import h3_prompt_schema as prompt_schema
from . import nodes as continuity
from . import timeline as rules

MAX_PROBLEMS = 12
RENDERING = "ComfyUI is rendering or has prompts waiting. Check when its queue is empty."
CANCELLED = "Cancelled. Finished checks were kept."
DROPPED = "ComfyUI's queue dropped the check's turn."
ENDED = "ComfyUI's queue ended the check's turn, so the check stopped. Finished checks were kept."
FAILED = "The check failed unexpectedly; the ComfyUI console has the details."
SKIPPED = "Box {number}: the check couldn't read its video, so it skipped the box."
UNREADABLE = "The check couldn't read the Vision model's answer."
PICTURE = "The check couldn't read the picture for {slot}, so the model didn't see it."
NOTHING_RENDERED = "No box is rendered yet."
ALL_CURRENT = "Every rendered box has a current check. Use Check on a box's page to check it again."
NOT_RENDERED = "Box {number} isn't rendered yet."
UNKNOWN_BOX = "Select an existing Timeline box to check it."
JOINS = {"continue": "Join: continue from box {before}'s last frame.",
         "transition": "Join: a transition from box {before}.",
         "cut": "Join: a cut from box {before}, in the same scene.",
         "new_scene": "Join: a cut to a new scene, so box {before} needn't match."}
CHECK_INSTRUCTION = """You check one box of a generated video for continuity. First come the pictures it must keep \
to: the last frame of the box before, when the box continues from it or cuts within the same scene, and the pictures \
of the box's characters, props and place. Then come frames from the box, each labelled with its shot and its time \
in the box.

Report only differences a viewer would notice:
- a character, prop or place that doesn't match its pictures or its wording: another face, hair, build, outfit, \
colour, shape or material, or a missing or extra detail that the wording names;
- a broken join or same-scene exposure jump: a box that continues from the box before (or cuts within the same \
scene) but shifts exposure, brightness, colour temperature, or lighting, resets camera framing immediately after \
frame 0, pops an unannounced person or object into view from nowhere, or breaks place, positions, framing scale, \
or props across a continuation;
- unrequested screen FX or overlays: visible vignette or darkened corners, heavy film grain, crackle, dust, \
scratches, lens flares, light leaks, borders, letterboxing, or overlays that the style or wording did not ask for.

Don't report minor motion blur during fast movement, anything the wording doesn't settle, or how the story goes on.

Answer with one JSON object and nothing else: {"problems": [{"about": "...", "what": "...", "shot": 0}]}. "about" is \
the id of the character or prop the problem is about, "place" for the place, "fx" for unrequested screen FX or \
overlays, or "join" for a broken join or same-scene exposure/lighting jump. "what" is one short sentence that says \
what differs and names it. "shot" is the number of the shot where it shows, or 0 when it isn't in one shot. Give \
at most 12 problems, the clearest first. With none, answer {"problems": []}."""

_THINK_BLOCK = re.compile(r"<think>.*?</think>", re.IGNORECASE | re.DOTALL)
_THINK_CLOSE = re.compile(r"</think>", re.IGNORECASE)
_FENCE = re.compile(r"^\s*```(?:json|text|markdown)?\s*\n?(.*?)\n?\s*```\s*$", re.IGNORECASE | re.DOTALL)


def _is_link(value) -> bool:
    return (
        isinstance(value, (list, tuple))
        and len(value) == 2
        and isinstance(value[1], int)
        and not isinstance(value[1], bool)
    )


def _extract_json_object(reply: str) -> dict:
    cleaned = _THINK_BLOCK.sub("", str(reply or ""))
    if _THINK_CLOSE.search(cleaned):
        cleaned = _THINK_CLOSE.split(cleaned)[-1]
    cleaned = cleaned.strip()
    match = _FENCE.match(cleaned)
    if match:
        cleaned = match.group(1).strip()
    if not cleaned:
        raise ValueError("empty reply")
    try:
        parsed = json.loads(cleaned)
        if isinstance(parsed, dict):
            return parsed
    except json.JSONDecodeError:
        pass
    decoder = json.JSONDecoder()
    for index, ch in enumerate(cleaned):
        if ch != "{":
            continue
        try:
            value, _ = decoder.raw_decode(cleaned, index)
            if isinstance(value, dict):
                return value
        except json.JSONDecodeError:
            continue
    raise ValueError("reply does not contain a JSON object")


def _find_timeline_node(prompt: dict, timeline_id=None, story_id=None) -> tuple[str, dict]:
    if timeline_id is not None and str(timeline_id).strip():
        tid = str(timeline_id).strip()
        node = prompt.get(tid)
        if isinstance(node, dict) and node.get("class_type") == "H3C_Timeline":
            return tid, node
    if story_id is not None and str(story_id).strip():
        sid = str(story_id).strip()
        for nid, node in prompt.items():
            if isinstance(node, dict) and node.get("class_type") == "H3C_Timeline":
                link = (node.get("inputs") or {}).get("story")
                if _is_link(link) and str(link[0]) == sid:
                    return str(nid), node
    matches = [
        (str(nid), node)
        for nid, node in prompt.items()
        if isinstance(node, dict) and node.get("class_type") == "H3C_Timeline"
    ]
    if len(matches) == 1:
        return matches[0]
    raise ValueError("Could not locate an H3C_Timeline node in the workflow snapshot.")


def _resolve_static_text(prompt: dict, value, label: str, depth: int = 0) -> str:
    if depth > 8:
        raise ValueError(f"{label} has a cyclic link.")
    if isinstance(value, str):
        return value
    if _is_link(value):
        origin = prompt.get(str(value[0]))
        if isinstance(origin, dict):
            inputs = origin.get("inputs") or {}
            for key in ("value", "text", "string"):
                if key in inputs:
                    return _resolve_static_text(prompt, inputs[key], label, depth + 1)
    raise ValueError(f"Could not read {label} from the workflow snapshot.")


def _wired_image_path(prompt: dict, link) -> str | None:
    if not _is_link(link):
        return None
    node = prompt.get(str(link[0]))
    if not isinstance(node, dict):
        return None
    inputs = node.get("inputs") or {}
    if node.get("class_type") in ("LoadImage", "LoadImageMask"):
        return studio_pictures.resolve_annotated_image_path(inputs.get("image"))
    return None


@dataclasses.dataclass
class CheckContext:
    """What a check reads from the snapshot Check posts. `raw` are the Timeline's boxes as saved, `rendered` the
    manifest entries with a video by box id, in Timeline order, `boxes` the ids to check, and `pictures` the files of
    the image slots by slot, None for one the check can't find."""
    timeline_id: str
    name: str
    folder: str
    timeline: rules.Timeline
    raw: list
    bible: dict | None
    rendered: dict
    boxes: list
    pictures: dict
    story_id: str = ""
    vision_model: str = ""
    snapshot: dict = dataclasses.field(default_factory=dict)
    settings: dict | None = None
    notes: list = dataclasses.field(default_factory=list)
    urls: dict = dataclasses.field(default_factory=dict)


def _active_vision_model(prompt: dict | None, timeline_id: str | None, effective_settings: dict) -> str:
    backend = story_backend.resolve_backend(prompt, timeline_id, effective_settings)
    if backend == "comfy_node":
        info = story_backend.detect_text_generator(prompt, timeline_id)
        if info and info.get("supports_images"):
            return str(info.get("class_type") or "comfy_node")
        return ""
    if str(effective_settings.get("base_url") or "").strip() and str(effective_settings.get("model") or "").strip():
        return str(effective_settings["model"]).strip()
    return ""


def read(prompt, story_id=None, boxes=None, *, timeline_id=None, settings=None, sequence=None):
    """Build CheckContext directly from `H3C_Timeline` (no `H3C_Story` node required)."""
    if not isinstance(prompt, dict):
        raise ValueError("The check request has no workflow snapshot.")
    resolved_tl_id, node = _find_timeline_node(prompt, timeline_id=timeline_id, story_id=story_id)
    effective_settings = (
        {**story_backend.load_ai_settings(), **settings}
        if isinstance(settings, dict)
        else story_backend.load_ai_settings()
    )
    vision_model = _active_vision_model(prompt, resolved_tl_id, effective_settings)
    vision = bool(vision_model)

    tl_inputs = node.get("inputs") or {}
    text = tl_inputs.get("timeline")
    if not isinstance(text, str):
        raise ValueError("The check can't read the Timeline's boxes; its timeline input must not be linked.")
    parsed = rules.parse(text)
    data = json.loads(text)
    try:
        raw = story_bible.boxes(data)
        bible = data.get("bible")
        if bible is not None:
            story_bible.entities(bible)
    except ValueError as error:
        raise ValueError(f"The Timeline's bible can't be used: {error}") from None

    name = sequence if isinstance(sequence, str) and sequence.strip() else _resolve_static_text(
        prompt, tl_inputs.get("name", ""), "Timeline name"
    )
    folder = store.sequence_dir(continuity.sequences_root(), name)
    from . import stacks
    with continuity.sequence_read_lock(folder):
        manifest = store.load_manifest(folder)
        segments = manifest["segments"]
        first = {}
        for entry in segments:
            first.setdefault((entry.get("timeline") or {}).get("box"), entry)
        rendered = {}
        for idx, box in enumerate(parsed.boxes):
            if stacks.has_clip_edits(parsed, idx):
                res = stacks._resolve_base_entry(folder, parsed, manifest, idx)
                if res is not None and res[1].get("video"):
                    entry_dir, base_entry = res
                    stack_entry = stacks.current(folder, parsed, idx, base_entry, manifest=manifest, base_dir=entry_dir)
                    if stack_entry is not None:
                        rendered[box.id] = stack_entry
                    else:
                        rendered[box.id] = {**base_entry, "_entry_dir": entry_dir} if entry_dir != folder else base_entry
            elif (first.get(box.id) or {}).get("video"):
                rendered[box.id] = first[box.id]
        ids = [box.id for box in parsed.boxes]
        if boxes is None:
            if not rendered:
                raise ValueError(NOTHING_RENDERED)
            records = box_checks.load(folder)
            chosen = [box_id for box_id, entry in rendered.items() if not box_checks.current(records.get(box_id), entry)
                      or records[box_id].get("export_only")
                      or vision and not records[box_id].get("model")]
            if not chosen:
                raise ValueError(ALL_CURRENT)
        else:
            if not isinstance(boxes, list) or not boxes or not all(isinstance(item, str) for item in boxes):
                raise ValueError("The check request's boxes must be a list of box ids.")
            for box_id in boxes:
                if box_id not in ids:
                    raise ValueError(UNKNOWN_BOX)
                if box_id not in rendered:
                    raise ValueError(NOT_RENDERED.format(number=ids.index(box_id) + 1))
            chosen = [box_id for box_id in ids if box_id in boxes]

    reference_replacements.refmods(parsed)
    pictures = {}
    for key, val in tl_inputs.items():
        slot = key[len("images."):] if key.startswith("images.") else key
        if rules.is_picture_slot(slot) and _is_link(val):
            pictures[slot] = _wired_image_path(prompt, val)
    for picture in parsed.pictures:
        if picture["slot"] not in parsed.reference_replacements:
            try:
                pictures[picture["slot"]] = studio_pictures.path(picture["file"])
            except ValueError:
                pictures[picture["slot"]] = None
    for clip in [*parsed.audio_clips, *parsed.voice_clips]:
        pictures.setdefault(clip["slot"], None)
    for ref in parsed.refmods:
        pictures[ref["slot"]] = None
    pictures = reference_replacements.resolve(
        parsed, pictures, lambda target, file: reference_replacements.file_path(file, target)
    )
    pictures = {
        slot: path for slot, path in pictures.items()
        if slot.startswith("image") and slot not in parsed.disabled_refs
    }
    return CheckContext(
        timeline_id=resolved_tl_id,
        story_id=str(story_id or ""),
        name=os.path.basename(folder),
        folder=folder,
        timeline=parsed,
        raw=raw,
        bible=bible,
        rendered=rendered,
        boxes=chosen,
        pictures=pictures,
        vision_model=vision_model,
        snapshot=prompt,
        settings=effective_settings,
    )


def _picture(ctx, slot):
    """The data URL of the picture in `slot`, or None. A slot the Timeline has but the check can't read gets a note,
    once per check; a slot it doesn't have, such as a RefMod's, gets none."""
    if slot not in ctx.pictures:
        return None
    if slot not in ctx.urls:
        try:
            ctx.urls[slot] = llm.picture_url(ctx.pictures[slot]) if ctx.pictures[slot] else None
        except (OSError, ValueError):
            ctx.urls[slot] = None
        note = PICTURE.format(slot=slot)
        if ctx.urls[slot] is None and note not in ctx.notes:
            ctx.notes.append(note)
    return ctx.urls[slot]


def _frame_url(frame):
    buffer = io.BytesIO()
    Image.fromarray(frame).save(buffer, "PNG")
    buffer.seek(0)
    return llm.picture_url(buffer)


def _seconds(frame):
    return f"{frame / rules.FPS:.1f} s"


def _ending(raw_box):
    """A box's ending state in words: prefers live `ending_summary`, falling back to legacy `source.reply.terminal_state`."""
    if not isinstance(raw_box, dict):
        return ""
    summary_text = raw_box.get("ending_summary")
    if isinstance(summary_text, str) and summary_text.strip():
        return summary_text.strip()
    source = raw_box.get("source")
    reply = source.get("reply") if isinstance(source, dict) else None
    state = reply.get("terminal_state") if isinstance(reply, dict) else None
    if not isinstance(state, dict):
        return ""
    return "; ".join(state[key].strip().rstrip(".")
                     for key in ("setting", "lighting", "positions", "camera_motion", "subject_motion", "props")
                     if isinstance(state.get(key), str) and state[key].strip())


def request(ctx, index, picks, frames, previous):
    """(messages, reply_format, allowed, shots) of the Vision request for box `index`: its `frames` at `picks`,
    against the Cast's pictures and wording at the box and, unless it starts a new scene, the last frame of the box
    before at `previous` (a path, or None when that box isn't rendered) and its ending. `allowed` are the reply's
    "about" values: the ids of the box's characters and props, "place", "fx", and "join" after box 1."""
    number = index + 1
    raw = ctx.raw[index]
    ids = [box.id for box in ctx.timeline.boxes]
    scope = story_bible.track_scope(ctx.timeline)
    known = {item["id"]: item for item in (ctx.bible or {}).get("entities", [])}
    schedule = raw.get("schedule") or {"entities": [], "place": None}
    cast = [known[item] for item in dict.fromkeys(schedule["entities"]) if item in known and known[item]["kind"] != "place"]
    place = known.get(schedule.get("place"))
    lines, pictures = [f"Check box {number} of {len(ids)}."], []
    if cast or place:
        lines.append("The bible's words for what the box shows:")
        lines += [f"- {item['id']}, {item['name']} ({item['kind']}): {story_bible.wording(item, ids, index, scope=scope)}"
                  for item in cast]
        if place:
            lines.append(f"- Place {place['id']}, {place['name']}: {story_bible.wording(place, ids, index, scope=scope)}")
    prev_index = rules.previous_index(ctx.timeline, index)
    kind = story_bible.join_kind(raw) if prev_index is not None else None
    if kind:
        note = ((raw.get("join") or {}).get("note") or "").strip()
        lines.append(JOINS[kind].format(before=prev_index + 1) + (f" Note: {note}" if note else ""))
        if kind != "new_scene" and previous:
            try:
                url = llm.picture_url(previous)
            except (OSError, ValueError):
                url = None
            if url:
                pictures.append({"label": f"Box {prev_index + 1}'s last frame", "url": url, "path": previous})
            ending = _ending(ctx.raw[prev_index])
            if ending:
                lines.append(f"Box {prev_index + 1} ended: {ending}.")
    for item in [*cast, *filter(None, [place])]:
        prefix = "Place " if item is place else ""
        for slot in story_bible.pictures_at(item, ids, index, scope=scope):
            url = _picture(ctx, slot)
            if url:
                pic_item = {"label": f"{prefix}{item['id']}, {item['name']} ({slot})", "url": url}
                if ctx.pictures.get(slot):
                    pic_item["path"] = ctx.pictures[slot]
                pictures.append(pic_item)
    shots = len(check_frames.shot_starts(raw.get("source")) or [])
    for position, ((shot, frame), image) in enumerate(zip(picks, frames)):
        if shot:
            label = f"Box {number}, shot {shot} at {_seconds(frame)}"
        elif position == len(picks) - 1:
            label = f"Box {number}, last frame at {_seconds(frame)}"
        else:
            label = f"Box {number} at {_seconds(frame)}"
        pictures.append({"label": label, "url": _frame_url(image)})
    allowed = [item["id"] for item in cast] + ["place", "fx"] + (["join"] if prev_index is not None else [])
    lines.append(f"Then come {len(frames)} frames of box {number}"
                 + (f", which has {shots} shot{'s' if shots > 1 else ''}." if shots else "."))
    lines.append('"about" can be ' + ", ".join(f'"{value}"' for value in allowed)
                 + (f'; "shot" runs from 1 to {shots}, or 0.' if shots else '; "shot" is 0.'))
    problem = prompt_schema.obj({"about": prompt_schema.enum(allowed), "what": prompt_schema.TEXT,
                                 "shot": {"type": "integer", "minimum": 0, "maximum": shots}})
    reply_format = prompt_schema.reply_format(
        "h3c_check", prompt_schema.obj({"problems": prompt_schema.array(problem, 0, MAX_PROBLEMS)}))
    messages = [{"role": "system", "content": CHECK_INSTRUCTION},
                {"role": "user", "content": "\n".join(lines), "pictures": pictures}]
    return messages, reply_format, allowed, shots


def parse(reply, allowed, shots):
    """Leniently parse problems in the Vision model's reply, each {"about", "what", "shot"}.

    Strips `<think>` blocks and markdown fences, ignores extra top-level and item keys, and defaults
    omitted `shot` to 0. Raises ValueError when the reply lacks a valid problems list."""
    data = _extract_json_object(reply)
    problems = data.get("problems")
    if not isinstance(problems, list) or len(problems) > MAX_PROBLEMS:
        raise ValueError(f"the reply needs a problems list of at most {MAX_PROBLEMS}")
    found = []
    for item in problems:
        if not isinstance(item, dict) or item.get("about") not in allowed:
            raise ValueError("a problem is about something the box doesn't have")
        what = item.get("what")
        if not isinstance(what, str) or not what.strip():
            raise ValueError("a problem doesn't say what differs")
        raw_shot = item.get("shot", 0)
        if raw_shot is None:
            shot = 0
        elif isinstance(raw_shot, int) and not isinstance(raw_shot, bool):
            shot = raw_shot
        elif isinstance(raw_shot, str) and raw_shot.strip().isdigit():
            shot = int(raw_shot.strip())
        else:
            raise ValueError("a problem names a shot the box doesn't have")
        if not 0 <= shot <= shots:
            raise ValueError("a problem names a shot the box doesn't have")
        found.append({"about": item["about"], "what": what.strip(), "shot": shot})
    return found


class CheckJob:
    """One continuity check job."""
    kind = "check"

    def __init__(self, ctx, client="", graph=""):
        self.id = secrets.token_urlsafe(12)
        self.ctx, self.key = ctx, None
        self.client, self.graph = client, graph
        self.state, self.progress = "running", "Starting the check..."
        self.result = self.error = None
        self.notes = ctx.notes
        self.polled = time.monotonic()
        self.updated = lambda job: None
        self.ended = None
        self.task = None
        self.reached = self.releasing = self.taken = False
        self.vram = self.turn = self.stopped = None
        self.comfy = None

    def report(self, progress):
        self.progress = progress

    def view(self):
        view = {"id": self.id, "state": self.state, "progress": self.progress, "notes": list(self.notes), "kind": self.kind}
        if getattr(self, "agent_request_id", None):
            view["request_id"] = self.agent_request_id
        for name in ("result", "error", "vram"):
            if getattr(self, name) is not None:
                view[name] = getattr(self, name)
        return view


def summary(tally, vision):
    """The end message, such as "Checked 3 boxes: 1 with problems, 1 drifted."."""
    count = len(tally["checked"])
    parts = [f"{tally['problems']} with problems" if tally["problems"] else "",
             f"{tally['unreadable']} couldn't be read" if tally["unreadable"] else "",
             f"{tally['drifted']} drifted" if tally["drifted"] else "",
             f"{tally['held']} {'holds' if tally['held'] == 1 else 'hold'} still" if tally.get("held") else "",
             "" if vision else "drift only, because no vision AI backend is configured"]
    said = ", ".join(part for part in parts if part) or "no problems found"
    return f"Checked {'1 box' if count == 1 else f'{count} boxes'}: {said}."


def _entry_dir(ctx, entry):
    return entry.get("_entry_dir") or ctx.folder


def _visible_range(ctx, index, entry):
    """Clip-local `(trim_in, trim_end)` frame bounds for `entry` (0..played for already-sliced stacks)."""
    played = store.played_frames(entry)
    if entry.get("stack"):
        return 0, played
    from . import stacks
    trim_in, trim_end, _ = stacks._box_trim(ctx.timeline, index)
    trim_in = max(0, min(trim_in, max(0, played - 1)))
    trim_end = max(trim_in + 1, min(trim_end, played)) if played > 0 else 0
    return trim_in, trim_end


def frame_picks(ctx, index, entry):
    """The frames the check reads from box `index`'s saved render: only the frames the movie plays."""
    carried = entry.get("context_frames", 0)
    trim_in, trim_end = _visible_range(ctx, index, entry)
    if trim_in == 0 and trim_end == store.played_frames(entry):
        return check_frames.picks(ctx.raw[index].get("source"), carried + trim_end, carried)
    visible = max(1, trim_end - trim_in)
    picks = check_frames.picks(ctx.raw[index].get("source"), carried + visible, carried)
    return [(shot, frame + trim_in) for shot, frame in picks]


def _drift(ctx, index, frames, firsts):
    """Box `index`'s drift against its scene's first box, {"box", "words", "texture"}; None when it starts its scene
    or that box has no render the check can read."""
    measured = check_frames.lab_mean(frames), check_frames.texture_mean(frames)
    start = check_frames.scene_start(ctx.timeline, index)
    if start == index:
        firsts[index] = measured
        return None
    if start not in firsts:
        firsts[start] = None
        entry = ctx.rendered.get(ctx.timeline.boxes[start].id)
        if entry is not None:
            picks = frame_picks(ctx, start, entry)
            try:
                first = check_frames.read(_entry_dir(ctx, entry), entry, picks)
                firsts[start] = check_frames.lab_mean(first), check_frames.texture_mean(first)
            except ValueError:
                pass
    if firsts[start] is None:
        return None
    (lab, texture), (first_lab, first_texture) = measured, firsts[start]
    ratios = [round(float(value / base), 3) if base > 0 else None for value, base in zip(texture, first_texture)]
    return {"box": ctx.timeline.boxes[start].id, "words": check_frames.drift_words(lab, first_lab, texture, first_texture),
            "texture": ratios}


def _native_edge_frames(ctx, entry, *, tail=False, count=10, index=None):
    """Read up to `count` frames from the start or end of `entry`'s segment video at its native FPS."""
    video = entry["video"]
    total = video.get("frames") or 0
    if total <= 0:
        return []
    start_i, end_i = 0, total
    if index is not None and not entry.get("stack"):
        trim_in, trim_end = _visible_range(ctx, index, entry)
        played = store.played_frames(entry)
        if trim_in > 0 or trim_end < played:
            fps = video.get("fps") or rules.FPS
            start_i, span = media.window_at_fps(trim_in, max(1, trim_end - trim_in), fps)
            start_i = max(0, min(start_i, total - 1))
            end_i = max(start_i + 1, min(total, start_i + span))
    avail = end_i - start_i
    n = min(count, avail)
    indices = list(range(end_i - n, end_i)) if tail else list(range(start_i, start_i + n))
    found = media.read_frames(os.path.join(_entry_dir(ctx, entry), video["file"]), indices)
    return [found[idx] for idx in indices]


def _evaluate_audio_seams(ctx, prev_index, before, index, entry, *, continuous):
    """Run `seam_checks.audio_join` and `seam_checks.overlap_lag` on saved waveforms, degrading cleanly."""
    prev_sr = before.get("audio_sample_rate")
    curr_sr = entry.get("audio_sample_rate")
    if not prev_sr or not curr_sr or int(prev_sr) <= 0 or int(curr_sr) <= 0:
        reason = "Audio sample rate is absent on one or both segments."
        return seam_checks.unavailable_audio_join(reason), seam_checks.unavailable_overlap_lag(reason)
    if int(prev_sr) != int(curr_sr):
        reason = f"Audio sample rate differs across seam ({prev_sr} vs {curr_sr})."
        return seam_checks.unavailable_audio_join(reason), seam_checks.unavailable_overlap_lag(reason)
    sr = int(curr_sr)

    prev_dir = _entry_dir(ctx, before)
    curr_dir = _entry_dir(ctx, entry)
    prev_has = bool(before.get("stem")) and os.path.isfile(store._latent_path(prev_dir, before))
    curr_has = bool(entry.get("stem")) and os.path.isfile(store._latent_path(curr_dir, entry))
    if not prev_has or not curr_has:
        reason = "Saved waveform artifact is absent on one or both segments."
        return seam_checks.unavailable_audio_join(reason), seam_checks.unavailable_overlap_lag(reason)

    try:
        prev_wave = store.load_waveform(prev_dir, before)
        curr_wave = store.load_waveform(curr_dir, entry)
    except (OSError, ValueError, RuntimeError) as exc:
        reason = f"Unable to read saved waveform: {exc}"
        return seam_checks.unavailable_audio_join(reason), seam_checks.unavailable_overlap_lag(reason)

    if prev_wave is None or curr_wave is None:
        reason = "Saved waveform tensor is absent on one or both segments."
        return seam_checks.unavailable_audio_join(reason), seam_checks.unavailable_overlap_lag(reason)

    prev_np = prev_wave.detach().cpu().numpy() if hasattr(prev_wave, "detach") else np.asarray(prev_wave)
    curr_np = curr_wave.detach().cpu().numpy() if hasattr(curr_wave, "detach") else np.asarray(curr_wave)
    if prev_np.ndim == 1:
        prev_np = prev_np[None, :]
    if curr_np.ndim == 1:
        curr_np = curr_np[None, :]

    prev_ctx = int(before.get("context_frames") or 0)
    curr_ctx = int(entry.get("context_frames") or 0)
    prev_trim_in, prev_trim_end = _visible_range(ctx, prev_index, before)
    curr_trim_in, curr_trim_end = _visible_range(ctx, index, entry)
    prev_start_s = timing.sample_at_frame(prev_ctx + prev_trim_in, sr)
    prev_end_s = timing.sample_at_frame(prev_ctx + prev_trim_end, sr) if prev_trim_end > 0 else prev_np.shape[-1]
    curr_start_s = timing.sample_at_frame(curr_ctx + curr_trim_in, sr)
    curr_end_s = timing.sample_at_frame(curr_ctx + curr_trim_end, sr) if curr_trim_end > 0 else curr_np.shape[-1]

    before_played = prev_np[:, prev_start_s:min(prev_end_s, prev_np.shape[-1])] if prev_start_s < prev_np.shape[-1] else prev_np
    after_played = curr_np[:, curr_start_s:min(curr_end_s, curr_np.shape[-1])] if curr_start_s < curr_np.shape[-1] else curr_np

    aj = seam_checks.audio_join(before_played, after_played, sr)
    if not continuous or curr_ctx <= 0 or entry.get("carried_audio") is False:
        ol = seam_checks.unavailable_overlap_lag("Segment does not carry audio overlap from the previous segment.")
    else:
        overlap_samples = timing.sample_at_frame(curr_ctx, sr)
        ref = prev_np[:, max(0, prev_np.shape[-1] - overlap_samples):]
        rep = curr_np[:, :overlap_samples]
        ol = seam_checks.overlap_lag(ref, rep, sr)
    return aj, ol


def _find_current_export(ctx):
    """Return `(export_path, export_kind)` for a current stitched export on disk, or `(None, None)`."""
    folder = getattr(ctx, "folder", None)
    if not folder or not os.path.isdir(folder):
        return None, None
    try:
        manifest = store.load_manifest(folder)
    except (OSError, ValueError):
        return None, None
    for key in ("full_video", "track_full", "delivery_video"):
        rec = manifest.get(key)
        if isinstance(rec, dict) and rec.get("file"):
            candidate = os.path.join(folder, rec["file"])
            if os.path.isfile(candidate):
                return candidate, key
    return None, None


def _boundary_sec_for_box(ctx, index):
    """Compute cumulative 24 fps seconds before `index` across rendered boxes up to `index`."""
    cum_frames = 0
    for idx in range(index):
        box = ctx.timeline.boxes[idx]
        item = ctx.rendered.get(box.id)
        if item is None:
            return None
        trim_in, trim_end = _visible_range(ctx, idx, item)
        cum_frames += max(0, trim_end - trim_in)
    return float(cum_frames) / float(rules.FPS)


def _verify_current_export_seam(ctx, index, prev_index, *, same_scene, continuous):
    """If a current stitched export exists on disk, verify `index`'s seam window in it; else None."""
    export_path, export_kind = _find_current_export(ctx)
    if not export_path:
        return None
    b_sec = _boundary_sec_for_box(ctx, index)
    if b_sec is None or b_sec <= 0.0:
        return None
    box_id = ctx.timeline.boxes[index].id
    prev_id = ctx.timeline.boxes[prev_index].id
    tr = cut_transitions.by_before(getattr(ctx.timeline, "cut_transitions", None)).get(box_id)
    tr_type = (tr.get("type") or None) if cut_transitions.is_visual_active(tr) else None
    boundary = {
        "box_id": box_id,
        "box_index": index + 1,
        "previous_box": prev_id,
        "previous_index": prev_index + 1,
        "boundary_sec": b_sec,
        "same_scene": same_scene,
        "continuous": continuous,
        "transition": tr_type,
    }
    results, _meta = export_seams.verify_export_seams(export_path, [boundary], export_kind=export_kind)
    return results.get(box_id)


def _continuity_metrics(ctx, index, entry, frames):
    """Per-box screen-FX (vignette, smooth-area crackle) and adjacent-box native-FPS video, chroma, and audio seam metrics."""
    vignette = round(check_frames.vignette_mean(frames), 4)
    crackle = round(check_frames.crackle_mean(frames), 5)
    raw_issues = []

    def add_issue(category, kind, message):
        raw_issues.append({"stage": "raw", "category": category, "kind": kind, "message": message})

    if vignette >= check_frames.VIGNETTE_THRESHOLD:
        add_issue("video", "vignette", f"vignette detected ({round(vignette * 100)}% symmetric corner darkening)")
    if crackle >= check_frames.CRACKLE_THRESHOLD:
        add_issue("video", "crackle", f"smooth-area grain/crackle spike ({crackle:.4f})")

    metrics = {
        "stage": "raw",
        "vignette": vignette,
        "crackle": crackle,
        "warnings": [item["message"] for item in raw_issues],
    }
    prev_index = rules.previous_index(ctx.timeline, index)
    before = ctx.rendered.get(ctx.timeline.boxes[prev_index].id) if prev_index is not None else None
    if before is None:
        metrics["raw"] = {"stage": "raw", "warnings": list(metrics["warnings"]), "issues": raw_issues}
        return metrics

    same_scene = not (ctx.timeline.boxes[index].cut and ctx.timeline.boxes[index].new_scene)
    continuous = not rules.is_fresh(ctx.timeline, index)
    fps_b = before["video"].get("fps") or rules.FPS
    fps_a = entry["video"].get("fps") or rules.FPS
    edge_count = max(12, round(10 * max(float(fps_b), float(fps_a), float(rules.FPS)) / rules.FPS))
    prev_id = ctx.timeline.boxes[prev_index].id
    prev_label = f"box {prev_index + 1}"
    metrics["previous_box"] = prev_id

    raw_stage = {"stage": "raw", "previous_box": prev_id}

    # Live audio seam checks (run whenever saved waveforms with matching sample rates exist).
    audio_join_res, overlap_lag_res = _evaluate_audio_seams(
        ctx, prev_index, before, index, entry, continuous=continuous
    )
    metrics["audio_join"] = audio_join_res
    metrics["overlap_lag"] = overlap_lag_res
    raw_stage["audio_join"] = audio_join_res
    raw_stage["overlap_lag"] = overlap_lag_res
    raw_issues.extend(
        seam_checks.audio_seam_issues(audio_join_res, overlap_lag_res, prev_label=prev_label, stage="raw")
    )
    try:
        before_tail = _native_edge_frames(ctx, before, tail=True, count=edge_count, index=prev_index)
        after_head = _native_edge_frames(ctx, entry, tail=False, count=edge_count, index=index)
    except (ValueError, OSError, av.error.FFmpegError):
        before_tail, after_head = [], []

    seam_warns = []
    join_problems = []
    if before_tail and after_head:
        if same_scene:
            wb = max(2, min(len(before_tail), round(fps_b / 12)))
            wa = max(2, min(len(after_head), round(fps_a / 12)))
            adj_luma = round(check_frames.adjacent_luma_step(before_tail[-wb:], after_head, fps=fps_a), 2)
            adj_color = round(check_frames.adjacent_color_step(before_tail[-wb:], after_head[:wa]), 2)
            chroma = check_frames.adjacent_chroma_step(before_tail[-wb:], after_head, fps=fps_a)
            vig_step = round(check_frames.vignette_step(before_tail[-wb:], frames), 4)
            prev_crackle = check_frames.crackle_mean(before_tail[-wb:])
            metrics["adjacent_luma_step"] = adj_luma
            metrics["adjacent_color_step"] = adj_color
            metrics["chroma_step"] = chroma
            metrics["vignette_step"] = vig_step
            raw_stage["adjacent_luma_step"] = adj_luma
            raw_stage["adjacent_color_step"] = adj_color
            raw_stage["chroma_step"] = chroma
            raw_stage["vignette_step"] = vig_step
            if abs(adj_luma) >= check_frames.LIGHTNESS_STEP:
                direction = "brighter" if adj_luma > 0 else "darker"
                add_issue("video", "exposure_jump", f"exposure jumped {abs(adj_luma):.1f} L* {direction} from {prev_label}")
            if chroma["flagged"]:
                dir_word = chroma["direction"] or "shifted"
                add_issue(
                    "chroma",
                    "chroma_shift",
                    f"color/white-balance shifted {dir_word} (dE_ab {chroma['delta_ab']:.1f}) from {prev_label}",
                )
            elif adj_color >= check_frames.COLOR_STEP:
                add_issue("chroma", "color_cast", f"color cast shifted {adj_color:.1f} C* from {prev_label}")
            if abs(vig_step) >= check_frames.VIGNETTE_STEP:
                sign = "+" if vig_step > 0 else "-"
                add_issue("video", "vignette_step", f"vignette shifted {sign}{round(abs(vig_step) * 100)}% from {prev_label}")
            if prev_crackle >= check_frames.CRACKLE_FLOOR:
                ratio = round(crackle / prev_crackle, 3)
                metrics["crackle_ratio"] = ratio
                raw_stage["crackle_ratio"] = ratio
                if ratio >= check_frames.CRACKLE_RATIO:
                    add_issue("video", "crackle_ratio", f"smooth-area grain/crackle jumped {ratio:.2f}x from {prev_label}")
        if continuous:
            freeze = check_frames.seam_freeze(before_tail, after_head, before_fps=fps_b, after_fps=fps_a)
            speed = check_frames.motion_speed_ratio(
                before_tail, after_head,
                before_fps=fps_b,
                after_fps=fps_a,
            )
            v_join = seam_checks.video_join(before_tail, after_head, fps=fps_a)
            metrics["seam_freeze"] = freeze
            metrics["speed_ratio"] = speed
            raw_stage["seam_freeze"] = freeze
            raw_stage["speed_ratio"] = speed
            if v_join.get("contrast_drop_ratio") is not None:
                cdr = round(float(v_join["contrast_drop_ratio"]), 3)
                metrics["contrast_drop_ratio"] = cdr
                raw_stage["contrast_drop_ratio"] = cdr
            if freeze["frozen"]:
                add_issue("video", "seam_freeze", f"1-step native-FPS freeze at join from {prev_label}")
            if speed["flagged"]:
                add_issue("video", "speed_ratio", f"motion speed changed {speed['ratio']:.2f}x at join from {prev_label}")
            if v_join.get("seam_flash"):
                pct = round((1.0 - float(v_join["contrast_drop_ratio"])) * 100)
                add_issue("video", "contrast_flash", f"contrast flash (-{pct}% std) at join from {prev_label}")

            if v_join.get("status") == "ok":
                reset_flag = bool(v_join.get("post_guide_reset"))
                jump_ratio = v_join.get("post_seam_jump_ratio")
                reset_frame = v_join.get("post_reset_frame")
                pop_flag = bool(v_join.get("localized_pop"))
                pop_ratio = v_join.get("localized_pop_ratio")
                pop_cell = v_join.get("pop_cell")
            else:
                fallback_reset = check_frames.post_guide_reset(
                    before_tail, after_head, before_fps=fps_b, after_fps=fps_a
                )
                reset_flag = bool(fallback_reset["post_guide_reset"])
                jump_ratio = fallback_reset["post_seam_jump_ratio"]
                reset_frame = fallback_reset["post_reset_frame"]
                pop_flag = False
                pop_ratio = None
                pop_cell = None

            metrics["post_guide_reset"] = reset_flag
            raw_stage["post_guide_reset"] = reset_flag
            if jump_ratio is not None:
                metrics["post_seam_jump_ratio"] = round(float(jump_ratio), 3)
                raw_stage["post_seam_jump_ratio"] = metrics["post_seam_jump_ratio"]
            if reset_frame is not None:
                metrics["post_reset_frame"] = int(reset_frame)
                raw_stage["post_reset_frame"] = int(reset_frame)
            metrics["localized_pop"] = pop_flag
            raw_stage["localized_pop"] = pop_flag
            if pop_ratio is not None:
                metrics["localized_pop_ratio"] = round(float(pop_ratio), 3)
                raw_stage["localized_pop_ratio"] = metrics["localized_pop_ratio"]
            if pop_cell is not None:
                metrics["pop_cell"] = [int(pop_cell[0]), int(pop_cell[1])]
                raw_stage["pop_cell"] = list(metrics["pop_cell"])

            if reset_flag:
                rf = int(reset_frame or 1)
                jr = float(jump_ratio or 0.0)
                msg = f"delayed post-guide camera reset at frame +{rf} ({jr:.1f}x interior motion) from {prev_label}"
                add_issue("video", "post_guide_reset", msg)
                seam_warns.append({
                    "kind": "post_guide_reset",
                    "previous": prev_id,
                    "previous_index": prev_index + 1,
                    "post_reset_frame": rf,
                    "post_seam_jump_ratio": round(jr, 3),
                    "message": (
                        f"Box {index + 1} matches box {prev_index + 1} at frame 0 but abruptly resets camera/scene "
                        f"at frame +{rf} ({jr:.1f}x interior motion)."
                    ),
                })
                join_problems.append({
                    "about": "join",
                    "what": (
                        f"Camera or scene composition resets abruptly at frame +{rf} ({jr:.1f}x normal motion) "
                        f"immediately after the continuation guide from box {prev_index + 1}."
                    ),
                    "shot": 0,
                })

            if pop_flag and pop_cell is not None:
                cx, cy = int(pop_cell[0]), int(pop_cell[1])
                pr = float(pop_ratio or 0.0)
                msg = f"localized subject/object pop-in at cell ({cx}, {cy}) ({pr:.1f}x background residual) from {prev_label}"
                add_issue("video", "localized_pop", msg)
                seam_warns.append({
                    "kind": "localized_pop",
                    "previous": prev_id,
                    "previous_index": prev_index + 1,
                    "pop_cell": [cx, cy],
                    "localized_pop_ratio": round(pr, 3),
                    "message": (
                        f"Box {index + 1} has a localized subject or object popping in at 16x9 cell ({cx}, {cy}) "
                        f"({pr:.1f}x motion-compensated background residual) across the continuation from box {prev_index + 1}."
                    ),
                })
                join_problems.append({
                    "about": "join",
                    "what": (
                        f"A localized subject or object pops into view at 16x9 cell ({cx}, {cy}) ({pr:.1f}x background "
                        f"residual) across the continuation from box {prev_index + 1}."
                    ),
                    "shot": 0,
                })

    if seam_warns:
        metrics["seam_warnings"] = seam_warns
        raw_stage["seam_warnings"] = seam_warns
    if join_problems:
        metrics["join_problems"] = join_problems
        raw_stage["join_problems"] = join_problems

    raw_warnings = [item["message"] for item in raw_issues]
    raw_stage["warnings"] = raw_warnings
    raw_stage["issues"] = raw_issues
    metrics["raw"] = raw_stage
    metrics["warnings"] = list(raw_warnings)

    export_seam = _verify_current_export_seam(ctx, index, prev_index, same_scene=same_scene, continuous=continuous)
    if export_seam is not None:
        metrics = box_checks.reconcile_continuity(metrics, export_seam)
    return metrics


def _holds(ctx, index, entry):
    """checks.json holds of box `index`'s played frames, preceded by the box before's last played frame when this box
    continues it; None when a video can't be read."""
    def frames_of(item, wanted):
        video = item["video"]
        fps = video.get("fps") or rules.FPS
        at = {number: media.window_at_fps(number, 1, fps)[0] for number in wanted}
        found = media.read_frames(os.path.join(_entry_dir(ctx, item), video["file"]), sorted(set(at.values())))
        return [found[at[number]] for number in wanted]

    try:
        trim_in, trim_end = _visible_range(ctx, index, entry)
        frames = frames_of(entry, list(range(trim_in, trim_end)))
        prev_index = rules.previous_index(ctx.timeline, index)
        before = ctx.rendered.get(ctx.timeline.boxes[prev_index].id) if prev_index is not None else None
        joined = bool(entry.get("context_frames")) and before is not None
        prepended = False
        if joined:
            _, prev_end = _visible_range(ctx, prev_index, before)
            prev_last = frames_of(before, [max(0, prev_end - 1)])
            if prev_last and frames and prev_last[0].shape[:2] == frames[0].shape[:2]:
                frames = prev_last + frames
                prepended = True
        records = check_frames.hold_records(check_frames.holds(frames), prepended)
        if joined and not any(item.get("join") for item in records):
            before_tail = _native_edge_frames(ctx, before, tail=True, count=6, index=prev_index)
            after_head = _native_edge_frames(ctx, entry, tail=False, count=6, index=index)
            freeze = check_frames.seam_freeze(
                before_tail, after_head,
                before_fps=before["video"].get("fps") or rules.FPS,
                after_fps=entry["video"].get("fps") or rules.FPS,
            )
            if freeze["frozen"]:
                records.insert(0, {"start_ms": 0, "frames": 2, "join": True, "native_fps": True})
    except (ValueError, OSError, av.error.FFmpegError):
        return None
    return records


def _materialize_comfy_images(pictures):
    """Write base64 data-URL frame images to ComfyUI's temp directory so `TextGenerateV2` can load them."""
    temp_root = folder_paths.get_temp_directory()
    os.makedirs(temp_root, exist_ok=True)
    prepared, temp_paths = [], []
    for item in pictures or ():
        if not isinstance(item, dict):
            continue
        if item.get("path") or item.get("file") or item.get("pin") or item.get("output"):
            prepared.append(item)
            continue
        url = item.get("url")
        if isinstance(url, str) and url.startswith("data:image/") and ";base64," in url:
            header, b64 = url.split(";base64,", 1)
            ext = ".jpg" if "jpeg" in header or "jpg" in header else ".png"
            fd, tmp_path = tempfile.mkstemp(dir=temp_root, prefix="h3c_check_", suffix=ext)
            try:
                with os.fdopen(fd, "wb") as handle:
                    handle.write(base64.b64decode(b64))
            except Exception:
                if os.path.exists(tmp_path):
                    os.unlink(tmp_path)
                continue
            temp_paths.append(tmp_path)
            prepared.append({**item, "path": tmp_path})
        else:
            prepared.append(item)
    return prepared, temp_paths


async def _ask(job, messages, reply_format):
    """Invoke the unified dual AI backend (`story_backend.generate_text`); raises ValueError on provider failure."""
    ctx = job.ctx
    system = messages[0]["content"] if len(messages) > 0 else ""
    user = messages[1]["content"] if len(messages) > 1 else ""
    pictures = (messages[1].get("pictures") or []) if len(messages) > 1 else []
    settings = {**(ctx.settings or {}), "pictures": True}
    temp_paths = []
    if story_backend.resolve_backend(ctx.snapshot, ctx.timeline_id, settings) == "comfy_node":
        pictures, temp_paths = await asyncio.to_thread(_materialize_comfy_images, pictures)
    try:
        return await story_backend.generate_text(
            system,
            user,
            pictures,
            snapshot=ctx.snapshot,
            timeline_id=ctx.timeline_id,
            settings=settings,
            comfy=getattr(job, "comfy", None),
            job=job,
            response_format=reply_format,
            require_vision=True,
        )
    except llm.ChatError as error:
        raise ValueError(str(error)) from None
    finally:
        for path in temp_paths:
            try:
                if os.path.exists(path):
                    os.unlink(path)
            except OSError:
                pass


async def _check(job, tally):
    """Checks the job's boxes in Timeline order, saving each result as it finishes."""
    ctx = job.ctx
    ids = [box.id for box in ctx.timeline.boxes]
    firsts = {}
    for position, box_id in enumerate(ctx.boxes, 1):
        if story_vram.is_turn_interrupted(getattr(job, "turn", None)):
            raise story_vram.TurnInterruptedError()
        index = ids.index(box_id)
        what = "Checking" if ctx.vision_model else "Measuring drift for"
        job.report(f"{what} box {index + 1} ({position} of {len(ctx.boxes)})...")
        entry = ctx.rendered[box_id]
        picks = frame_picks(ctx, index, entry)
        try:
            frames = await asyncio.to_thread(check_frames.read, _entry_dir(ctx, entry), entry, picks)
        except ValueError:
            job.notes.append(SKIPPED.format(number=index + 1))
            if check_frames.scene_start(ctx.timeline, index) == index:
                firsts[index] = None
            continue
        drift = await asyncio.to_thread(_drift, ctx, index, frames, firsts)
        held = await asyncio.to_thread(_holds, ctx, index, entry)
        metrics = await asyncio.to_thread(_continuity_metrics, ctx, index, entry, frames)
        join_problems = metrics.pop("join_problems", None) if isinstance(metrics, dict) else None
        problems = error = None
        if ctx.vision_model:
            prev_index = rules.previous_index(ctx.timeline, index)
            before = ctx.rendered.get(ids[prev_index]) if prev_index is not None else None
            previous = os.path.join(_entry_dir(ctx, before), before["stem"] + "_last.png") if before else None
            messages, reply_format, allowed, shots = await asyncio.to_thread(request, ctx, index, picks, frames, previous)
            reply = await _ask(job, messages, reply_format)
            try:
                problems = parse(reply, allowed, shots)
            except ValueError:
                error = UNREADABLE
        if error is None and join_problems:
            if problems is None:
                problems = list(join_problems[:MAX_PROBLEMS])
            else:
                existing_whats = {item.get("what") for item in problems}
                for item in join_problems:
                    if len(problems) >= MAX_PROBLEMS:
                        break
                    if item.get("what") not in existing_whats:
                        problems.append(item)
        saved_record = box_checks.record(entry, ctx.vision_model, problems, drift, error, held)
        if metrics:
            saved_record["continuity"] = metrics
        box_checks.save(ctx.folder, box_id, saved_record)
        tally["checked"].append(box_id)
        tally["problems"] += bool(problems)
        tally["unreadable"] += error is not None
        tally["drifted"] += bool((drift and drift["words"]) or (metrics and metrics.get("warnings")))
        tally["held"] += bool(held)
        job.updated(job)


def _scrub_key(job):
    """Return the active HTTP API key for `job` (if any) so error logs and messages never leak credentials."""
    if getattr(job, "key", None):
        return job.key
    settings = getattr(getattr(job, "ctx", None), "settings", None)
    base_url = str((settings or {}).get("base_url") or "").strip()
    if not base_url:
        return None
    try:
        return story_keys._load().get(story_keys.host_of(base_url))
    except (OSError, ValueError):
        return None


async def run(jobs, job):
    """Run check `job` using the unified dual AI backend and write `checks.json`."""
    job.comfy = getattr(jobs, "comfy", None)
    watch_fn = getattr(jobs, "watch", None)
    watchdog = asyncio.get_running_loop().create_task(watch_fn(job)) if callable(watch_fn) else None
    tally = {"checked": [], "problems": 0, "unreadable": 0, "drifted": 0, "held": 0}
    outcome = {"state": "failed", "error": FAILED}
    try:
        ctx = job.ctx
        await _check(job, tally)
        vision = bool(ctx.vision_model)
        outcome = {"state": "done", "progress": summary(tally, vision), "result": dict(tally, vision=vision)}
    except story_vram.TurnInterruptedError:
        job.stopped = True
        outcome = {"state": "failed", "error": ENDED}
    except asyncio.CancelledError:
        asyncio.current_task().uncancel()
        outcome = {"state": "failed", "error": ENDED} if job.stopped else {"state": "cancelled", "progress": CANCELLED}
    except ValueError as error:
        message = llm.scrub(str(error), _scrub_key(job))
        outcome = {"state": "failed", "error": message}
        logging.warning("H3 Story check: %s", message)
    except Exception:
        logging.error("H3 Story check failed.\n%s", llm.scrub(traceback.format_exc(), _scrub_key(job)))
        outcome = {"state": "failed", "error": FAILED}
    finally:
        if watchdog is not None:
            watchdog.cancel()
        for name, value in outcome.items():
            setattr(job, name, value)
        job.ended = time.monotonic()
        job.updated(job)
