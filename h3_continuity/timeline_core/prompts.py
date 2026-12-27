"""H3 Timeline submodule: prompts."""

import hashlib
import json
import re
from copy import deepcopy
from .. import prompt_spec, timed_text
from ..timing import FPS
from .constants import (
    CHUNK_MENTION,
    MAX_REF_VIDEOS,
    MENTION,
    VIDEO_SLOTS,
    _digest,
    _error,
    reference_disabled,
    slot_number,
)
from .schema import (
    _cache,
    _preview_target,
    _shot_frames,
)
from .frame_grid import (
    base_start,
    box_length,
    continuation_chain,
    continuing_follower,
    is_loop_closing,
    resolved_audio,
    track_indices,
)

def effective_plates(timeline, index, frame=0):
    if not timeline.plates:
        return {}
    cache = _cache(timeline)
    key = ("effective_plates", index, frame)
    cached = cache.get(key)
    if cached is not None:
        return cached
    revisions = {p["id"]: p for p in timeline.plates}
    active = {}
    indices = track_indices(timeline, index)
    for i in indices[:indices.index(index) + 1]:
        box = timeline.boxes[i]
        for change in sorted(box.plate_changes, key=lambda c: c["frame"]):
            if change['slot'] in timeline.reference_replacements:
                continue
            if i == index and change["frame"] > frame:
                continue
            if change["revision"]:
                active[change["slot"]] = revisions[change["revision"]]
            else:
                active.pop(change["slot"], None)
    cache[key] = active
    return active


def resolved_previews(timeline, index, context):
    """Active saved records; explicit targets own positions, legacy records keep their raw local frame."""
    saved_previews = timeline.boxes[index].previews
    if not saved_previews:
        return []
    cache = _cache(timeline)
    key = ("resolved_previews", index, context)
    cached = cache.get(key)
    if cached is not None:
        return cached
    if not any('target' in item for item in saved_previews):
        result = deepcopy(saved_previews)
        cache[key] = result
        return result
    frames, carried = box_length(timeline, index, context)
    last = frames - (0 if carried else 1)
    box = timeline.boxes[index]
    shot_prompt = (
        prompt_spec.compile_prompt_spec(box.prompt_spec, carry_ms=round(carried * 1000 / FPS))
        if box.prompt_spec is not None else box.prompt
    )
    shots = _shot_frames(shot_prompt, carried, last)
    result = []
    for saved in saved_previews:
        item = deepcopy(saved)
        target = item.get('target')
        if target is not None:
            target = item['target'] = _preview_target(target, index + 1)
            frame = 0 if target['kind'] == 'first' else last if target['kind'] == 'last' else shots.get(target['shot'])
            if frame is None:
                continue
            item['frame'] = frame
        result.append(item)
    if last == 0 and any(p.get('target', {}).get('kind') == 'first' and p.get('guide') for p in result):
        result = [p for p in result if p.get('target', {}).get('kind') != 'last']
    cache[key] = result
    return result


def accepted_endpoints(timeline, index, context):
    """Accepted PNGs at delivered endpoints; continuous and looped clips ignore their own Last guide."""
    frames, carried = box_length(timeline, index, context)
    after = continuing_follower(timeline, index)
    looping = is_loop_closing(timeline, index)
    positions = {'first': 0}
    if after is None and not looping:
        positions['last'] = frames - (0 if carried else 1)
    result = {}
    for item in resolved_previews(timeline, index, context):
        if item.get('guide'):
            for key, frame in positions.items():
                if item['frame'] == frame:
                    if key in result and result[key] != item['guide']:
                        raise _error(f"box {index + 1} has conflicting guides at its {key} endpoint")
                    result[key] = item['guide']
    if after is not None:
        for item in resolved_previews(timeline, after, context):
            if item['frame'] == 0 and item.get('guide'):
                if 'last' in result and result['last'] != item['guide']:
                    raise _error(f"box {after + 1} has conflicting guides at its first endpoint")
                result['last'] = item['guide']
    return result


def frame_movie_time(timeline, index, frame, context):
    frames, carried = box_length(timeline, index, context)
    if type(frame) is not int or not 0 <= frame < frames + int(bool(carried)):
        raise _error(f"box {index + 1} preview frame is past its end")
    return base_start(timeline, index) + (frame - int(bool(carried))) / FPS


def frame_text(timeline, index, frame, context):
    if timeline.text_lanes:
        at=frame_movie_time(timeline,index,frame,context)
        parts=[timed_text.anchor_metadata(lane['attachment'],timeline.audio_clips,at,placements=resolved_audio(timeline)) for lane in timeline.text_lanes]
        visible=[text for part in parts for text in part['visible_text']]
        return dict(visible_text=visible,text_contract=hashlib.sha256(json.dumps(parts,sort_keys=True).encode()).hexdigest())
    return timed_text.anchor_metadata(timeline.timed_text, timeline.audio_clips,
                                      frame_movie_time(timeline, index, frame, context), placements=resolved_audio(timeline))


def frame_guides(timeline, index, context):
    """Generated-frame positions; local frame 0 is the shared boundary on continuing boxes."""
    frames, carried = box_length(timeline, index, context)
    end = frames + carried - 1
    after = continuing_follower(timeline, index)
    looping = is_loop_closing(timeline, index)
    guides = {}
    for item in resolved_previews(timeline, index, context):
        if not item.get("guide"):
            continue
        frame = item["frame"] + (carried - 1 if carried else 0)
        if frame >= frames + carried:
            raise _error(f"box {index + 1} has a saved guide past its end: move that guide earlier or remove it")
        # When the next connected clip continues this clip, or this last clip loops to start, this clip's own
        # last-frame guide is preserved on disk but ignored at render.
        if (after is not None or looping) and frame == end and not (carried == 0 and frame == 0):
            continue
        timed_text.check_anchor(item["guide"], frame_text(timeline, index, item["frame"], context),
                                f"box {index + 1} guide")
        if frame in guides and guides[frame] != item["guide"]:
            raise _error(f"box {index + 1} has two different preview guides at frame {item['frame']}")
        guides[frame] = item["guide"]
    if after is not None:
        for item in resolved_previews(timeline, after, context):
            if item["frame"] == 0 and item.get("guide"):
                timed_text.check_anchor(item["guide"], frame_text(timeline, after, 0, context),
                                        f"box {after + 1} guide")
                if end in guides and guides[end] != item["guide"]:
                    raise _error(f"box {after + 1} has conflicting guides at its first endpoint")
                guides[end] = item["guide"]
    return sorted(guides.items())


def guide_chain(timeline, index, context=39):
    """Guide edits invalidate dependent continuations, stopping at a cut. Empty preserves old manifests."""
    cache = _cache(timeline)
    key = ("guide_chain", index, context)
    cached = cache.get(key)
    if cached is not None:
        return cached
    values = []
    for i in continuation_chain(timeline, index):
        own = []
        after = continuing_follower(timeline, i)
        looping = is_loop_closing(timeline, i)
        if any(p.get("guide") for p in timeline.boxes[i].previews):
            frames, carried = box_length(timeline, i, context)
            last_local = frames - (0 if carried else 1)
            own = [
                [p["frame"], p["guide"]]
                for p in resolved_previews(timeline, i, context)
                if p.get("guide") and not ((after is not None or looping) and p["frame"] == last_local and not (carried == 0 and last_local == 0))
            ]
        if after is not None and any(p.get("guide") for p in timeline.boxes[after].previews):
            own += [["end", p["guide"]] for p in resolved_previews(timeline, after, context)
                    if p["frame"] == 0 and p.get("guide")]
        if own:
            values.append([timeline.boxes[i].id, own])
    result = _digest(values) if values else ""
    cache[key] = result
    return result


def join_prompts(shared, prompt):
    """Shared direction sits at clip-header scope (before [Shot 1]) inside a structured prompt, governing all shots."""
    if shared and (prompt.startswith(("integrated_multimodal_description:", "subject_definitions:",
                                      "summary:", "retention_analysis:", "detailed_description:",
                                      "For the target video,", "How the reference pictures align"))
                   and "\noverall_soundscape:" in prompt and "\nnon_diegetic_music:" in prompt):
        shot_one = re.search(r"(?m)(?:^|:)[ \t]*(\[Shot 1\])(?=\s|$)", prompt)
        if shot_one:
            return prompt[:shot_one.start(1)] + shared + "\n" + prompt[shot_one.start(1):]
    return "\n\n".join(part for part in (shared, prompt) if part)


def without_disabled_refs(text, disabled):
    return MENTION.sub(lambda match: ("the described sound" if match.group(1).lower() in ("audio", "video_audio") else "the described subject")
                       if reference_disabled(f"{match.group(1).lower()}{int(match.group(2))}", disabled) else match.group(0), text)


def mentions(text, *, include_chunk=False):
    """Distinct mentions in order of appearance, as (kind, slot) pairs such as ("image", "image3")."""
    if not include_chunk:
        found = []
        for match in MENTION.finditer(text):
            kind = match.group(1).lower()
            item = (kind, f"{kind}{int(match.group(2))}")
            if item not in found:
                found.append(item)
        return found
    events = [(match.start(), match.group(1).lower(), f"{match.group(1).lower()}{int(match.group(2))}")
              for match in MENTION.finditer(text)]
    events.extend((match.start(), "chunk", "chunk") for match in CHUNK_MENTION.finditer(text))
    events.sort(key=lambda entry: entry[0])
    found = []
    for _, kind, slot in events:
        item = (kind, slot)
        if item not in found:
            found.append(item)
    return found


def _strip_chunk_mention(text):
    stripped = CHUNK_MENTION.sub("", text)
    lines = []
    for line in stripped.splitlines():
        line = re.sub(r"[ \t]{2,}", " ", line)
        line = re.sub(r"[ \t]+([,;:.!?])", r"\1", line)
        lines.append(line.strip(" \t"))
    return "\n".join(lines)


def resolve_chunk_prompt(prompt: str, external_video_slots: list[str], loosen_ref: bool = False) -> tuple[str, dict[str, str]]:
    """Resolve `@chunk` and external `@videoN` mentions for a chunk patch prompt.

    When `loosen_ref=False` (default):
    - `@chunk` maps to `<Video 1>`, shifting external `@video1..2` to `<Video 2..3>`.
    - Using 3 external videos alongside `@chunk` raises a clear slot-cap `ValueError`.
    - When `external_video_slots` is empty, `@video1` silently aliases to `<Video 1>` (`@chunk`).

    When `loosen_ref=True`:
    - `@chunk` is omitted and no `<Video 1>` chunk reference is injected.
    - External `@video1..3` remain unshifted (`<Video 1..3>`), with no silent `@video1` alias.
    """
    text = str(prompt or "")
    connected = []
    for slot in (external_video_slots or ()):
        if not isinstance(slot, str):
            continue
        norm = slot.strip().lower()
        if not norm:
            continue
        if not re.fullmatch(r"video[1-9]\d*", norm):
            raise _error(f"invalid external video slot {slot!r}")
        if norm not in connected:
            connected.append(norm)
    connected.sort(key=slot_number)

    found = mentions(text)
    direct_videos = sorted({name for kind, name in found if kind == "video"}, key=slot_number)
    mentioned_video_audios = sorted([name for kind, name in found if kind == "video_audio"], key=slot_number)
    mentioned_videos = sorted(
        set(direct_videos + [name.replace("video_audio", "video") for name in mentioned_video_audios]),
        key=slot_number,
    )
    for name in mentioned_videos:
        if name not in VIDEO_SLOTS:
            raise _error(f"patch uses unsupported @{name}; video and video_audio slots run from 1 to {MAX_REF_VIDEOS}")

    if loosen_ref:
        rewritten = _strip_chunk_mention(text)
        used_external = [slot for slot in mentioned_videos if slot in connected]
        if len(used_external) > MAX_REF_VIDEOS:
            raise _error(
                f"chunk patch uses {len(used_external)} external videos; H3 takes at most {MAX_REF_VIDEOS}"
            )
        tags = {slot: f"<Video {num}>" for num, slot in enumerate(used_external, 1)}
        if tags:
            rewritten = MENTION.sub(
                lambda match: tags.get(f"{match.group(1).lower()}{int(match.group(2))}", match.group(0)),
                rewritten,
            )
            rewritten = re.sub(
                r"(?<![\w@])(video)(\d+)(?!\w)",
                lambda match: tags.get(f"{match.group(1).lower()}{int(match.group(2))}", match.group(0)),
                rewritten,
                flags=re.IGNORECASE,
            )
        return rewritten, tags

    tags = {"chunk": "<Video 1>"}
    can_alias_video1 = (
        not connected
        and "video1" in direct_videos
        and "video_audio1" not in mentioned_video_audios
    )
    if can_alias_video1:
        tags["video1"] = "<Video 1>"
        external_used = [slot for slot in mentioned_videos if slot != "video1"]
    else:
        external_used = list(mentioned_videos)

    max_external = MAX_REF_VIDEOS - 1
    if len(external_used) > max_external:
        listed = ", ".join(external_used)
        raise _error(
            f"chunk patch injects @chunk as <Video 1>, leaving at most {max_external} external reference "
            f"videos (H3 slot cap is {MAX_REF_VIDEOS}; got {len(external_used)}: {listed}); drop one external "
            "video or enable Loosen / drop @chunk ref"
        )

    for offset, slot in enumerate(external_used, 2):
        tags[slot] = f"<Video {offset}>"

    rewritten = CHUNK_MENTION.sub(lambda _: tags["chunk"], text)
    rewritten = MENTION.sub(
        lambda match: tags.get(f"{match.group(1).lower()}{int(match.group(2))}", match.group(0)),
        rewritten,
    )
    rewritten = re.sub(
        r"(?<![\w@])(video)(\d+)(?!\w)",
        lambda match: tags.get(f"{match.group(1).lower()}{int(match.group(2))}", match.group(0)),
        rewritten,
        flags=re.IGNORECASE,
    )
    return rewritten, tags


def rewrite(text, tags):
    """Replaces mentions and bare names of selected references with their H3 tags."""
    rewritten = CHUNK_MENTION.sub(lambda _: tags["chunk"], text) if "chunk" in tags else text
    rewritten = MENTION.sub(lambda match: tags[f"{match.group(1).lower()}{int(match.group(2))}"], rewritten)
    rewritten = re.sub(r"(?<![\w@])(image|audio|video_audio|video)(\d+)(?!\w)",
                       lambda match: tags.get(f"{match.group(1).lower()}{int(match.group(2))}", match.group(0)),
                       rewritten, flags=re.IGNORECASE)
    # MiniMax's FL2VA alignment sentence uses unbracketed Picture/Shot names.
    # The keyframe order is fixed even when both endpoints use the same image slot.
    if rewritten.startswith("How the reference pictures align with the target video — "):
        first, separator, rest = rewritten.partition("\n")
        if "(from Shot 1)" in first and "; " in first:
            pictures = re.findall(r"<Picture \d+>", first)
            ordinary_pair = pictures == ["<Picture 1>", "<Picture 2>"] and len(tags) == 2
            repeated_endpoint = pictures == ["<Picture 1>", "<Picture 1>"] and len(tags) == 1
            if ordinary_pair or repeated_endpoint:
                ordinal = iter(("Picture 1", "Picture 2"))
                first = re.sub(r"<Picture \d+>", lambda _: next(ordinal), first, count=2)
                rewritten = first + separator + rest
    return rewritten

