"""Zero-GPU AI Rough-Cut Pacing Analyzer, Dead-Air / Frozen-Seam Trim Advisor & Tighten Engine.

Pure-stdlib Python implementation aligned 1:1 with `web/h3c_rough_cut_advisor.mjs`.
Inspects clip durations (`visible_frames`, `trim_in`, `trim_out`), `status.boxes[i].check`
(`seam_freeze`, `speed_ratio`, `holds`), `timed_text` / dialogue word boundaries (preserving
configurable `speech_pad_frames = 4` so spoken words are never clipped), active bridges/patches,
and downstream `continue` constraints (respecting H3 17f zero-VAE carry and avoiding
`carry_conflict` / `drop_conflict` or breaking rendered continuing chains).
"""

from __future__ import annotations

import copy
import json
import math
import re
from typing import Any

DEFAULT_FPS = 24
H3_CARRY_GRID = 17
H3_FRESH_OFFSET = 5
MIN_CLIP_SPEED = 0.25
MAX_CLIP_SPEED = 4.0
DEFAULT_CLIP_SPEED = 1.0
DEFAULT_CONTEXT_FRAMES = 22
DEFAULT_SPEECH_PAD_FRAMES = 4
DEFAULT_MIN_VISIBLE_FRAMES = 17
DEFAULT_MIN_TRIM_FRAMES = 3
DEFAULT_OUTLIER_RATIO_THRESHOLD = 2.2
DEFAULT_SEAM_FREEZE_FRAMES = 4
HOLD_HEAD_SETTLE_FRAMES = 2
HOLD_TAIL_SETTLE_FRAMES = 3
PRE_SPEECH_DEAD_AIR_MIN_FRAMES = 10
POST_SPEECH_DEAD_AIR_MIN_FRAMES = 12
SPEED_RATIO_LOW = 0.5
SPEED_RATIO_HIGH = 2.0
EPSILON = 1e-6

_PROMPT_CLOCK_RE = re.compile(
    r"From\s+(\d{2}):(\d{2})\.(\d{3})\s+to\s+(\d{2}):(\d{2})\.(\d{3}):"
)
_BRIDGE_MODES = ("insert", "flf2va", "edit", "replace")


def _half_up_round(value: float) -> int:
    num = float(value)
    if not math.isfinite(num):
        return 0
    return int(math.floor(num + 0.5)) if num >= 0.0 else -int(math.floor(-num + 0.5))


def _round_dec(value: float, digits: int = 3) -> float:
    scale = float(10 ** digits)
    return _half_up_round(float(value) * scale) / scale


def _is_record(value: Any) -> bool:
    return isinstance(value, dict)


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_num(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(float(value))


def _played_frames(frames: Any, exact: bool, fresh: bool) -> int:
    num = float(frames) if _is_num(frames) else 0.0
    if exact:
        return max(1, _half_up_round(num))
    offset = H3_FRESH_OFFSET if fresh else 0
    steps = max(1, _half_up_round((num - offset) / float(H3_CARRY_GRID)))
    return H3_CARRY_GRID * steps + offset


def _rendered_frames_of_box(box: dict[str, Any], fresh: bool) -> int:
    freeze = box.get("freeze")
    if _is_record(freeze) and _is_int(freeze.get("frames")) and freeze["frames"] > 0:
        return int(freeze["frames"])
    raw_frames = box.get("frames")
    if raw_frames is None or not _is_num(raw_frames):
        return 0
    exact = bool(box.get("exact")) or (box.get("imported") is True)
    return _played_frames(raw_frames, exact, fresh)


def _clip_speed(box: dict[str, Any]) -> float:
    if _is_record(box.get("freeze")):
        return DEFAULT_CLIP_SPEED
    raw = box.get("speed")
    if not _is_num(raw):
        return DEFAULT_CLIP_SPEED
    rate = float(raw)
    if rate < MIN_CLIP_SPEED or rate > MAX_CLIP_SPEED:
        return DEFAULT_CLIP_SPEED
    return rate


def _clip_reverse(box: dict[str, Any]) -> bool:
    if _is_record(box.get("freeze")):
        return False
    return box.get("reverse") is True


def _clip_disabled(box: dict[str, Any]) -> bool:
    return box.get("disabled") is True


def _retimed_frames(trimmed_frames: int, speed: float) -> int:
    if trimmed_frames <= 0:
        return 0
    rate = float(speed)
    if rate == DEFAULT_CLIP_SPEED:
        return int(trimmed_frames)
    return max(1, int(math.floor(trimmed_frames / rate + 0.5)))


def _vis_for_trimmed(trimmed_frames: int, speed: float, is_freeze: bool) -> int:
    if trimmed_frames <= 0:
        return 0
    if is_freeze:
        return int(trimmed_frames)
    return _retimed_frames(trimmed_frames, speed)


def _min_source_frames_for_visible(target_vis: int, max_trimmed: int, speed: float, is_freeze: bool) -> int:
    if target_vis <= 0 or max_trimmed <= 0:
        return 0
    if is_freeze or speed == DEFAULT_CLIP_SPEED:
        return min(max_trimmed, int(target_vis))
    guess = max(1, min(max_trimmed, int(math.ceil((target_vis - 0.5) * speed))))
    while guess > 1 and _retimed_frames(guess - 1, speed) >= target_vis:
        guess -= 1
    while guess < max_trimmed and _retimed_frames(guess, speed) < target_vis:
        guess += 1
    return guess


def _box_trim_bounds(box: dict[str, Any], rendered: int) -> tuple[int, int, int]:
    if rendered <= 0:
        return 0, 0, 0
    raw_in = box.get("trim_in")
    raw_out = box.get("trim_out")
    t_in = raw_in if (_is_int(raw_in) and raw_in > 0) else 0
    t_in = max(0, min(t_in, rendered - 1))
    t_out = min(rendered, raw_out) if (_is_int(raw_out) and raw_out > 0) else rendered
    t_out = max(t_in + 1, t_out)
    trimmed = max(0, t_out - t_in)
    is_freeze = _is_record(box.get("freeze"))
    vis = _vis_for_trimmed(trimmed, _clip_speed(box), is_freeze)
    return t_in, t_out, vis


def _normalize_timeline_dict(timeline_or_state: Any) -> dict[str, Any]:
    if isinstance(timeline_or_state, str):
        try:
            parsed = json.loads(timeline_or_state or "{}")
        except json.JSONDecodeError:
            parsed = {}
        return parsed if _is_record(parsed) else {}
    if _is_record(timeline_or_state):
        return timeline_or_state
    # Support parsed h3_continuity.timeline.Timeline dataclass instances without importing ComfyUI/torch.
    raw_boxes = getattr(timeline_or_state, "boxes", None)
    if isinstance(raw_boxes, list):
        trim_in_list = getattr(timeline_or_state, "trim_in", ()) or ()
        trim_out_list = getattr(timeline_or_state, "trim_out", ()) or ()
        freeze_list = getattr(timeline_or_state, "freeze", ()) or ()
        patches_list = getattr(timeline_or_state, "patches", ()) or ()
        imported_list = getattr(timeline_or_state, "imported", ()) or ()
        disabled_list = getattr(timeline_or_state, "disabled", ()) or ()
        speed_list = getattr(timeline_or_state, "speed", ()) or ()
        reverse_list = getattr(timeline_or_state, "reverse", ()) or ()
        exact_list = getattr(timeline_or_state, "exact", ()) or ()
        placements_map = getattr(timeline_or_state, "placements", None) or {}
        layers_map = getattr(timeline_or_state, "layers", None) or {}
        norm_boxes: list[dict[str, Any]] = []
        for idx, item in enumerate(raw_boxes):
            if _is_record(item):
                b = dict(item)
            else:
                b = {
                    "id": getattr(item, "id", f"box_{idx + 1}"),
                    "frames": getattr(item, "frames", 0),
                    "prompt": getattr(item, "prompt", ""),
                    "prompt_spec": getattr(item, "prompt_spec", None),
                    "cut": bool(getattr(item, "cut", False)),
                    "new_scene": bool(getattr(item, "new_scene", False)),
                    "exact": bool(getattr(item, "exact", False)),
                    "loop_to_start": bool(getattr(item, "loop_to_start", False)),
                }
            box_id = b.get("id")
            if idx < len(exact_list) and exact_list[idx] is True:
                b["exact"] = True
            if idx < len(trim_in_list) and _is_int(trim_in_list[idx]) and trim_in_list[idx] > 0:
                b["trim_in"] = trim_in_list[idx]
            if idx < len(trim_out_list) and _is_int(trim_out_list[idx]) and trim_out_list[idx] > 0:
                b["trim_out"] = trim_out_list[idx]
            if idx < len(freeze_list) and _is_record(freeze_list[idx]):
                b["freeze"] = copy.deepcopy(freeze_list[idx])
            if idx < len(patches_list) and isinstance(patches_list[idx], list) and patches_list[idx]:
                b["patches"] = copy.deepcopy(patches_list[idx])
            if idx < len(imported_list) and imported_list[idx] is True:
                b["imported"] = True
            if idx < len(disabled_list) and disabled_list[idx] is True:
                b["disabled"] = True
            if idx < len(speed_list) and _is_num(speed_list[idx]):
                b["speed"] = float(speed_list[idx])
            if idx < len(reverse_list) and reverse_list[idx] is True:
                b["reverse"] = True
            if box_id and _is_record(placements_map.get(box_id)):
                pl = placements_map[box_id]
                if "track" in pl:
                    b["track"] = pl["track"]
                if "start" in pl:
                    b["start"] = pl["start"]
            if box_id and isinstance(layers_map.get(box_id), list) and layers_map[box_id]:
                b["layers"] = copy.deepcopy(layers_map[box_id])
            norm_boxes.append(b)
        out: dict[str, Any] = {
            "prompt": getattr(timeline_or_state, "prompt", "") or "",
            "boxes": norm_boxes,
        }
        for attr in (
            "tracks",
            "text_lanes",
            "overlap_switches",
            "timed_text",
            "audio_clips",
            "disabled_refs",
            "bridges",
            "dialogue",
            "max_frames",
        ):
            val = getattr(timeline_or_state, attr, None)
            if val is not None:
                out[attr] = copy.deepcopy(val)
        return out
    return {}


def _bridge_mode(bridge: dict[str, Any]) -> str:
    mode = bridge.get("mode")
    if mode in _BRIDGE_MODES:
        return str(mode)
    if "options" in bridge or "region" in bridge:
        return "replace"
    return "insert"


def _is_zero_time_bridge(bridge: dict[str, Any]) -> bool:
    return _bridge_mode(bridge) in ("edit", "replace")


def _compute_clip_topology(state: dict[str, Any]) -> dict[str, Any]:
    raw_boxes = state.get("boxes")
    boxes = [b for b in raw_boxes if _is_record(b)] if isinstance(raw_boxes, list) else []
    n = len(boxes)
    is_tracks = isinstance(state.get("tracks"), list)

    prev_adj: list[int | None] = [None] * n
    next_adj: list[int | None] = [None] * n
    fresh_flags: list[bool] = [False] * n
    disabled_flags: list[bool] = [_clip_disabled(b) for b in boxes]
    speed_list: list[float] = [_clip_speed(b) for b in boxes]
    reverse_list: list[bool] = [_clip_reverse(b) for b in boxes]
    rendered_list: list[int] = [0] * n
    trim_in_list: list[int] = [0] * n
    trim_out_list: list[int] = [0] * n
    visible_list: list[int] = [0] * n
    struct_ends: list[int] = [0] * n
    placements: list[dict[str, Any]] = [{"id": "", "track": "legacy", "start": 0, "end": 0} for _ in range(n)]
    index_by_id: dict[str, int] = {}

    for i, box in enumerate(boxes):
        box_id = str(box.get("id") or f"box_{i + 1}")
        index_by_id[box_id] = i

    if not is_tracks:
        cursor = 0
        for i, box in enumerate(boxes):
            prev_adj[i] = i - 1 if i > 0 else None
            next_adj[i] = i + 1 if i + 1 < n else None
            fresh = bool(box.get("cut")) or (i == 0)
            fresh_flags[i] = fresh
            rendered = _rendered_frames_of_box(box, fresh)
            t_in, t_out, raw_vis = _box_trim_bounds(box, rendered)
            vis = 0 if disabled_flags[i] else raw_vis
            rendered_list[i] = rendered
            trim_in_list[i] = t_in
            trim_out_list[i] = t_out
            visible_list[i] = vis
            start = cursor
            end = start + vis
            cursor = start + raw_vis
            placements[i] = {
                "id": str(box.get("id") or f"box_{i + 1}"),
                "track": box.get("track") or "legacy",
                "start": start,
                "end": end,
            }
    else:
        by_track: dict[str, list[int]] = {}
        for i, box in enumerate(boxes):
            key = str(box.get("track") or "legacy")
            by_track.setdefault(key, []).append(i)
        for group in by_track.values():
            group.sort(key=lambda idx: (int(boxes[idx].get("start") or 0) if _is_num(boxes[idx].get("start")) else 0, idx))
            for pos, i in enumerate(group):
                box = boxes[i]
                start = int(box.get("start") or 0) if _is_num(box.get("start")) else 0
                before = group[pos - 1] if pos > 0 else None
                adj_before = before if (before is not None and struct_ends[before] == start) else None
                prev_adj[i] = adj_before
                if adj_before is not None:
                    next_adj[adj_before] = i
                fresh = bool(box.get("cut")) or (adj_before is None)
                fresh_flags[i] = fresh
                rendered = _rendered_frames_of_box(box, fresh)
                t_in, t_out, raw_vis = _box_trim_bounds(box, rendered)
                vis = 0 if disabled_flags[i] else raw_vis
                struct_ends[i] = start + raw_vis
                rendered_list[i] = rendered
                trim_in_list[i] = t_in
                trim_out_list[i] = t_out
                visible_list[i] = vis
                placements[i] = {
                    "id": str(box.get("id") or f"box_{i + 1}"),
                    "track": box.get("track") or "legacy",
                    "start": start,
                    "end": start + vis,
                }

    # Kept bridges (first valid bridge per cut clip with an adjacent predecessor).
    raw_bridges = state.get("bridges")
    kept_bridges: list[dict[str, Any]] = []
    bridge_by_before: dict[str, dict[str, Any]] = {}
    if isinstance(raw_bridges, list):
        for item in raw_bridges:
            if not _is_record(item):
                continue
            before_id = item.get("before")
            if not isinstance(before_id, str) or not before_id or before_id in bridge_by_before:
                continue
            bi = index_by_id.get(before_id)
            if bi is None or not boxes[bi].get("cut") or prev_adj[bi] is None:
                continue
            if disabled_flags[bi] or disabled_flags[prev_adj[bi]]:
                continue
            bridge_by_before[before_id] = item
            kept_bridges.append(item)

    inserting: list[dict[str, Any]] = []
    for br in kept_bridges:
        if _is_zero_time_bridge(br) or br.get("bypass") is True:
            continue
        br_frames = int(br["frames"]) if _is_num(br.get("frames")) else 0
        if br_frames <= 0:
            continue
        bi = index_by_id[str(br["before"])]
        at = placements[bi]["start"]
        inserting.append({"bridge": br, "box_index": bi, "at": at, "frames": br_frames})
    inserting.sort(key=lambda entry: (entry["at"], entry["box_index"]))

    def shift_for_clip(base_start: int, frames: int, clip_index: int) -> int:
        total = 0
        for item in inserting:
            if item["at"] < base_start or (item["at"] == base_start and (frames > 0 or clip_index >= item["box_index"])):
                total += item["frames"]
        return total

    movie_starts: list[int] = [0] * n
    movie_ends: list[int] = [0] * n
    base_max = 0
    for i in range(n):
        if disabled_flags[i]:
            continue
        base_start = placements[i]["start"]
        vis = visible_list[i]
        if base_start + vis > base_max:
            base_max = base_start + vis
        m_start = base_start + shift_for_clip(base_start, vis, i)
        movie_starts[i] = m_start
        movie_ends[i] = m_start + vis

    inserted_total = sum(item["frames"] for item in inserting)
    active_movie_ends = [movie_ends[i] for i in range(n) if not disabled_flags[i]]
    total_frames = max([base_max + inserted_total, *active_movie_ends, 0]) if active_movie_ends else 0

    # Last clip index for loop_to_start check (canonical timeline.py:last_clip_index)
    last_clip_idx: int | None = None
    if n > 0:
        if not is_tracks:
            last_clip_idx = n - 1
        else:
            max_end = max(struct_ends)
            track_prio = {str(t.get("id")): idx for idx, t in enumerate(state.get("tracks") or []) if _is_record(t)}
            at_end = [
                i for i in range(n)
                if struct_ends[i] == max_end
                and not (next_adj[i] is not None and not fresh_flags[next_adj[i]])
            ]
            if at_end:
                last_clip_idx = max(at_end, key=lambda i: (track_prio.get(str(placements[i]["track"]), -1), i))

    return {
        "boxes": boxes,
        "is_tracks": is_tracks,
        "prev_adj": prev_adj,
        "next_adj": next_adj,
        "fresh": fresh_flags,
        "disabled": disabled_flags,
        "speed": speed_list,
        "reverse": reverse_list,
        "rendered": rendered_list,
        "trim_in": trim_in_list,
        "trim_out": trim_out_list,
        "visible": visible_list,
        "placements": placements,
        "index_by_id": index_by_id,
        "bridge_by_before": bridge_by_before,
        "inserting": inserting,
        "inserted_total": inserted_total,
        "movie_starts": movie_starts,
        "movie_ends": movie_ends,
        "total_frames": total_frames,
        "last_clip_idx": last_clip_idx,
    }


def _resolve_status_maps(
    boxes: list[dict[str, Any]],
    status: Any,
) -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]]]:
    box_status_by_id: dict[str, dict[str, Any]] = {}
    bridge_status_by_before: dict[str, dict[str, Any]] = {}
    if not _is_record(status):
        return box_status_by_id, bridge_status_by_before

    raw_boxes = status.get("boxes")
    if isinstance(raw_boxes, list):
        for item in raw_boxes:
            if _is_record(item) and isinstance(item.get("id"), str) and item["id"]:
                box_status_by_id[item["id"]] = item
        for idx, box in enumerate(boxes):
            box_id = str(box.get("id") or f"box_{idx + 1}")
            if box_id not in box_status_by_id and idx < len(raw_boxes) and _is_record(raw_boxes[idx]):
                cand = raw_boxes[idx]
                if not cand.get("id") or cand.get("id") == box_id:
                    box_status_by_id[box_id] = cand
    elif _is_record(raw_boxes):
        for key, item in raw_boxes.items():
            if _is_record(item):
                box_status_by_id[str(key)] = item
        for idx, box in enumerate(boxes):
            box_id = str(box.get("id") or f"box_{idx + 1}")
            if box_id not in box_status_by_id and str(idx) in raw_boxes and _is_record(raw_boxes[str(idx)]):
                box_status_by_id[box_id] = raw_boxes[str(idx)]

    raw_bridges = status.get("bridges")
    if isinstance(raw_bridges, list):
        for item in raw_bridges:
            if _is_record(item):
                key = item.get("box") or item.get("before") or item.get("id")
                if isinstance(key, str) and key:
                    bridge_status_by_before[key] = item
    elif _is_record(raw_bridges):
        for key, item in raw_bridges.items():
            if _is_record(item):
                bridge_status_by_before[str(key)] = item

    return box_status_by_id, bridge_status_by_before


def _project_items_with_clock(
    items: list[Any],
    clock_holder: dict[str, Any],
    audio_by_slot: dict[str, dict[str, Any]],
    disabled_refs: set[str],
    topo: dict[str, Any],
    fps: int,
) -> list[dict[str, Any]]:
    spans: list[dict[str, Any]] = []
    sync_audio = clock_holder.get("sync_audio") is True
    slot = clock_holder.get("audio_slot") if isinstance(clock_holder.get("audio_slot"), str) else ""
    audio_clip = None
    if sync_audio and slot:
        if slot in disabled_refs:
            return spans
        audio_clip = audio_by_slot.get(slot)

    def add_projected(
        raw_items: list[Any],
        mov_anchor: float,
        src_start: float,
        dur: float | None,
        reverse: bool = False,
    ) -> None:
        src_lo = src_start
        src_hi = src_start + dur if (dur is not None and dur > 0) else float("inf")
        for entry in raw_items:
            if not _is_record(entry):
                continue
            text = str(entry.get("text") if entry.get("text") is not None else entry.get("word") or "").strip()
            raw_s = entry.get("start")
            raw_e = entry.get("end")
            if not text or not _is_num(raw_s) or not _is_num(raw_e):
                continue
            s = max(float(raw_s), src_lo)
            e = min(float(raw_e), src_hi)
            if e - s <= EPSILON:
                continue
            if reverse:
                m_s = mov_anchor - (e - src_start)
                m_e = mov_anchor - (s - src_start)
            else:
                m_s = mov_anchor + (s - src_start)
                m_e = mov_anchor + (e - src_start)
            if m_e <= EPSILON:
                continue
            spans.append({
                "start": max(0.0, m_s),
                "end": m_e,
                "text": text,
            })

    if audio_clip is not None and _is_record(audio_clip.get("box_windows")):
        bw_raw = audio_clip["box_windows"]
        bw_map = bw_raw["by_box"] if _is_record(bw_raw.get("by_box")) else bw_raw
        for bi, box in enumerate(topo["boxes"]):
            if topo["disabled"][bi]:
                continue
            box_id = str(box.get("id") or "")
            win = bw_map.get(box_id)
            if not _is_record(win):
                continue
            spd = topo["speed"][bi]
            rev = topo["reverse"][bi]
            is_retimed = (spd != DEFAULT_CLIP_SPEED) or rev
            w_off = float(win["offset"]) if _is_num(win.get("offset")) else 0.0
            w_src = float(win["source_start"]) if _is_num(win.get("source_start")) else 0.0
            pl_start_sec = topo["placements"][bi]["start"] / float(fps)
            if is_retimed:
                vis_sec = topo["visible"][bi] / float(fps)
                w_dur = (
                    float(win["duration"])
                    if _is_num(win.get("duration"))
                    else max(0.0, vis_sec - w_off)
                )
                left = max(0.0, w_off)
                right = min(vis_sec, w_off + max(0.0, w_dur))
                if right - left <= EPSILON:
                    continue
                mov_anchor = pl_start_sec + (vis_sec - left) if rev else pl_start_sec + left
                add_projected(items, mov_anchor, w_src + (left - w_off), right - left, reverse=rev)
            else:
                first = topo["trim_in"][bi] / float(fps)
                last = topo["trim_out"][bi] / float(fps)
                w_dur = (
                    float(win["duration"])
                    if _is_num(win.get("duration"))
                    else max(0.0, topo["rendered"][bi] / float(fps) - w_off)
                )
                left = max(first, w_off)
                right = min(last, w_off + max(0.0, w_dur))
                if right - left <= EPSILON:
                    continue
                add_projected(items, pl_start_sec + (left - first), w_src + (left - w_off), right - left)
        return spans

    source = audio_clip if audio_clip is not None else clock_holder
    mov_start = float(source["start"]) if _is_num(source.get("start")) else 0.0
    src_start = float(source["source_start"]) if _is_num(source.get("source_start")) else 0.0
    dur = float(source["duration"]) if (_is_num(source.get("duration")) and float(source["duration"]) > 0) else None
    add_projected(items, mov_start, src_start, dur)
    return spans


def _collect_speech_spans(state: dict[str, Any], topo: dict[str, Any], fps: int) -> list[dict[str, Any]]:
    spans: list[dict[str, Any]] = []
    disabled_refs = {
        str(r) for r in (state.get("disabled_refs") or [])
        if isinstance(r, str)
    }
    audio_by_slot: dict[str, dict[str, Any]] = {}
    for clip in (state.get("audio_clips") or []):
        if _is_record(clip) and isinstance(clip.get("slot"), str) and clip["slot"]:
            audio_by_slot[clip["slot"]] = clip

    tt = state.get("timed_text")
    if isinstance(tt, list):
        for entry in tt:
            if not _is_record(entry):
                continue
            text = str(entry.get("text") if entry.get("text") is not None else entry.get("word") or "").strip()
            if text and _is_num(entry.get("start")) and _is_num(entry.get("end")):
                s, e = float(entry["start"]), float(entry["end"])
                if e > s + EPSILON and e > EPSILON:
                    spans.append({"start": max(0.0, s), "end": e, "text": text})
    elif _is_record(tt) and tt.get("enabled") is not False:
        words = tt.get("words")
        cues = tt.get("cues")
        chosen = words if (isinstance(words, list) and len(words) > 0) else (cues if isinstance(cues, list) else [])
        if chosen:
            spans.extend(_project_items_with_clock(chosen, tt, audio_by_slot, disabled_refs, topo, fps))

    text_lanes = state.get("text_lanes")
    if isinstance(text_lanes, list):
        for lane in text_lanes:
            if not _is_record(lane):
                continue
            att = lane["attachment"] if _is_record(lane.get("attachment")) else lane
            if att.get("enabled") is False:
                continue
            words = lane.get("words") if isinstance(lane.get("words"), list) else att.get("words")
            cues = lane.get("cues") if isinstance(lane.get("cues"), list) else att.get("cues")
            chosen = words if (isinstance(words, list) and len(words) > 0) else (cues if isinstance(cues, list) else [])
            if chosen:
                spans.extend(_project_items_with_clock(chosen, att, audio_by_slot, disabled_refs, topo, fps))

    dialogue = state.get("dialogue")
    if _is_record(dialogue) and isinstance(dialogue.get("cues"), list):
        for cue in dialogue["cues"]:
            if not _is_record(cue):
                continue
            text = str(cue.get("text") or "").strip()
            if not text or not _is_num(cue.get("start")) or not _is_num(cue.get("end")):
                continue
            rec = cue.get("recording")
            slot = rec.get("slot") if _is_record(rec) else cue.get("slot")
            if isinstance(slot, str) and slot:
                if slot in disabled_refs:
                    continue
                ac = audio_by_slot.get(slot)
                if ac is not None:
                    holder = {"sync_audio": True, "audio_slot": slot}
                    spans.extend(_project_items_with_clock([cue], holder, audio_by_slot, disabled_refs, topo, fps))
                elif not _is_record(rec):
                    s, e = float(cue["start"]), float(cue["end"])
                    if e > s + EPSILON and e > EPSILON:
                        spans.append({"start": max(0.0, s), "end": e, "text": text})
            else:
                s, e = float(cue["start"]), float(cue["end"])
                if e > s + EPSILON and e > EPSILON:
                    spans.append({"start": max(0.0, s), "end": e, "text": text})

    return spans


def _extract_prompt_clock_speech_frames(
    box: dict[str, Any],
    fresh: bool,
    context_frames: int,
    cur_in: int,
    cur_out: int,
    fps: int,
) -> list[tuple[int, int, str]]:
    prompt = box.get("prompt")
    if not isinstance(prompt, str) or "From " not in prompt:
        return []
    carry_sec = 0.0 if fresh else (float(context_frames) / float(fps))
    found: list[tuple[int, int, str]] = []
    for match in _PROMPT_CLOCK_RE.finditer(prompt):
        m1, s1, ms1, m2, s2, ms2 = (int(g) for g in match.groups())
        t1 = m1 * 60.0 + s1 + ms1 / 1000.0 - carry_sec
        t2 = m2 * 60.0 + s2 + ms2 / 1000.0 - carry_sec
        if t2 <= t1 + EPSILON or t2 <= EPSILON:
            continue
        f_start = max(cur_in, int(math.floor(max(0.0, t1) * fps + EPSILON)))
        f_end = min(cur_out, int(math.ceil(t2 * fps - EPSILON)))
        if f_end > f_start:
            found.append((f_start, f_end, "prompt_dialogue"))
    return found


def _parse_box_check(check: Any, cur_visible: int, fps: int) -> dict[str, Any]:
    empty = {
        "seam_freeze": False,
        "seam_freeze_frames": 0,
        "speed_ratio": None,
        "sluggish_entry": False,
        "abrupt_entry": False,
        "holds": [],
        "opening_hold": None,
        "trailing_hold": None,
    }
    if not _is_record(check) or check.get("stale") is True:
        return empty

    continuity = check.get("continuity") if _is_record(check.get("continuity")) else {}
    raw_sf = check.get("seam_freeze") if "seam_freeze" in check else continuity.get("seam_freeze")
    is_frozen = False
    sf_frames = 0
    if isinstance(raw_sf, bool):
        is_frozen = raw_sf
        sf_frames = DEFAULT_SEAM_FREEZE_FRAMES if raw_sf else 0
    elif _is_num(raw_sf):
        val = _half_up_round(float(raw_sf))
        is_frozen = val > 0
        sf_frames = max(0, val)
    elif _is_record(raw_sf):
        is_frozen = bool(
            raw_sf.get("frozen")
            or raw_sf.get("head_duplicate")
            or raw_sf.get("seam_duplicate")
            or raw_sf.get("tail_duplicate")
        )
        if _is_int(raw_sf.get("frames")) and raw_sf["frames"] > 0:
            sf_frames = int(raw_sf["frames"])
        elif is_frozen:
            sf_frames = DEFAULT_SEAM_FREEZE_FRAMES

    raw_sr = check.get("speed_ratio") if "speed_ratio" in check else continuity.get("speed_ratio")
    speed_ratio: float | None = None
    if _is_num(raw_sr):
        speed_ratio = _round_dec(float(raw_sr), 3)
    elif _is_record(raw_sr) and _is_num(raw_sr.get("ratio")):
        speed_ratio = _round_dec(float(raw_sr["ratio"]), 3)

    sluggish_entry = speed_ratio is not None and speed_ratio <= SPEED_RATIO_LOW
    abrupt_entry = speed_ratio is not None and speed_ratio >= SPEED_RATIO_HIGH

    holds_norm: list[dict[str, Any]] = []
    raw_holds = check.get("holds")
    if isinstance(raw_holds, list) and cur_visible > 0:
        for item in raw_holds:
            if not _is_record(item):
                continue
            if _is_int(item.get("start_frame")):
                rel_start = max(0, int(item["start_frame"]))
            elif _is_num(item.get("start_ms")):
                rel_start = max(0, _half_up_round(float(item["start_ms"]) * float(fps) / 1000.0))
            else:
                rel_start = 0
            count = max(0, _half_up_round(float(item["frames"]))) if _is_num(item.get("frames")) else 0
            if count <= 0 or rel_start >= cur_visible:
                continue
            rel_end = min(cur_visible, rel_start + count)
            if rel_end <= rel_start:
                continue
            holds_norm.append({
                "start_frame": rel_start,
                "end_frame": rel_end,
                "frames": rel_end - rel_start,
                "join": bool(item.get("join")),
            })

    opening_hold = None
    trailing_hold = None
    for h in holds_norm:
        if h["start_frame"] <= 2:
            if opening_hold is None or h["end_frame"] > opening_hold["end_frame"]:
                opening_hold = h
        if h["end_frame"] >= cur_visible - 2:
            if trailing_hold is None or h["start_frame"] < trailing_hold["start_frame"]:
                trailing_hold = h

    if is_frozen and opening_hold is not None and opening_hold["frames"] > sf_frames:
        sf_frames = opening_hold["frames"]

    return {
        "seam_freeze": is_frozen,
        "seam_freeze_frames": sf_frames,
        "speed_ratio": speed_ratio,
        "sluggish_entry": sluggish_entry,
        "abrupt_entry": abrupt_entry,
        "holds": holds_norm,
        "opening_hold": opening_hold,
        "trailing_hold": trailing_hold,
    }


def _median_of(values: list[int | float]) -> float:
    if not values:
        return 0.0
    ordered = sorted(float(v) for v in values)
    mid = len(ordered) // 2
    if len(ordered) % 2 == 1:
        return ordered[mid]
    return (ordered[mid - 1] + ordered[mid]) / 2.0


def _late_reaction_shot_play_floor(
    box: dict[str, Any],
    cur_in: int,
    cur_out: int,
    last_speech_play: int,
    min_vis: int,
    fps: int,
    speed: float,
    reverse: bool,
) -> int:
    spec = box.get("prompt_spec")
    if not _is_record(spec) or not isinstance(spec.get("shots"), list) or len(spec["shots"]) < 2:
        return 0
    floor_play = 0
    rate = float(speed) if speed > 0 else DEFAULT_CLIP_SPEED
    for sh in spec["shots"][1:]:
        if not _is_record(sh) or not _is_num(sh.get("start_ms")):
            continue
        shot_src = _half_up_round(float(sh["start_ms"]) * float(fps) / 1000.0)
        shot_play = _half_up_round((cur_out - shot_src) / rate) if reverse else _half_up_round((shot_src - cur_in) / rate)
        if shot_play >= last_speech_play:
            floor_play = max(floor_play, shot_play + min(12, min_vis))
    return floor_play


def analyze_sequence_pacing(
    timeline_or_state: Any,
    status: Any = None,
    *,
    context_frames: int = DEFAULT_CONTEXT_FRAMES,
    speech_pad_frames: int = DEFAULT_SPEECH_PAD_FRAMES,
    min_visible_frames: int = DEFAULT_MIN_VISIBLE_FRAMES,
    min_trim_frames: int = DEFAULT_MIN_TRIM_FRAMES,
    outlier_ratio_threshold: float = DEFAULT_OUTLIER_RATIO_THRESHOLD,
    fps: int = DEFAULT_FPS,
    allow_rendered_continue_tail_trim: bool = False,
) -> dict[str, Any]:
    """Analyze sequence pacing and rank safe, non-destructive `trim_in` / `trim_out` opportunities."""
    fps_val = max(1, int(fps or DEFAULT_FPS))
    ctx_frames = max(0, int(context_frames if context_frames is not None else DEFAULT_CONTEXT_FRAMES))
    pad_frames = max(0, int(speech_pad_frames if speech_pad_frames is not None else DEFAULT_SPEECH_PAD_FRAMES))
    min_vis = max(1, int(min_visible_frames if min_visible_frames is not None else DEFAULT_MIN_VISIBLE_FRAMES))
    min_trim = max(1, int(min_trim_frames if min_trim_frames is not None else DEFAULT_MIN_TRIM_FRAMES))
    outlier_thresh = float(outlier_ratio_threshold if outlier_ratio_threshold is not None else DEFAULT_OUTLIER_RATIO_THRESHOLD)

    state = _normalize_timeline_dict(timeline_or_state)
    topo = _compute_clip_topology(state)
    boxes = topo["boxes"]
    n = len(boxes)

    if n == 0:
        return {
            "fps": fps_val,
            "is_tracks": bool(topo["is_tracks"]),
            "inserted_bridge_frames": 0,
            "speech_pad_frames": pad_frames,
            "context_frames": ctx_frames,
            "min_visible_frames": min_vis,
            "min_trim_frames": min_trim,
            "outlier_ratio_threshold": _round_dec(outlier_thresh, 2),
            "total_frames": 0,
            "total_seconds": 0.0,
            "tightened_total_frames": 0,
            "tightened_total_seconds": 0.0,
            "total_frames_saved": 0,
            "total_seconds_saved": 0.0,
            "pacing_metrics": {
                "clip_count": 0,
                "shot_count": 0,
                "cut_count": 0,
                "scene_count": 0,
                "asl_frames": 0.0,
                "asl_seconds": 0.0,
                "tightened_asl_frames": 0.0,
                "tightened_asl_seconds": 0.0,
                "cuts_per_minute": 0.0,
                "tightened_cuts_per_minute": 0.0,
                "shots_per_minute": 0.0,
                "tightened_shots_per_minute": 0.0,
                "sequence_median_frames": 0.0,
                "sequence_median_seconds": 0.0,
                "outlier_count": 0,
                "opportunity_count": 0,
            },
            "scenes": [],
            "clips": [],
            "opportunities": [],
            "pacing_outliers": [],
        }

    box_status_by_id, _ = _resolve_status_maps(boxes, status)
    speech_spans = _collect_speech_spans(state, topo, fps_val)

    # Group active (non-disabled) clips into scenes (new scene starts at first active clip or whenever fresh & box.new_scene).
    active_indices = [i for i in range(n) if not topo["disabled"][i]]
    active_count = len(active_indices)
    scene_groups: list[list[int]] = []
    clip_scene_idx: list[int] = [0] * n
    pending_new_scene = False
    for i, box in enumerate(boxes):
        is_new_scene_flag = topo["fresh"][i] and bool(box.get("new_scene"))
        if topo["disabled"][i]:
            if is_new_scene_flag:
                pending_new_scene = True
            clip_scene_idx[i] = max(0, len(scene_groups) - 1)
            continue
        is_new_scene = (not scene_groups) or is_new_scene_flag or pending_new_scene
        pending_new_scene = False
        if is_new_scene:
            scene_groups.append([i])
        else:
            scene_groups[-1].append(i)
        clip_scene_idx[i] = len(scene_groups) - 1

    all_vis = [topo["visible"][i] for i in active_indices]
    seq_median_frames = _median_of(all_vis)
    scene_medians: list[float] = [
        _median_of([topo["visible"][idx] for idx in grp]) for grp in scene_groups
    ]

    clips_out: list[dict[str, Any]] = []
    opportunities: list[dict[str, Any]] = []
    pacing_outliers: list[dict[str, Any]] = []

    for i, box in enumerate(boxes):
        box_id = str(box.get("id") or f"box_{i + 1}")
        fresh = topo["fresh"][i]
        is_disabled = topo["disabled"][i]
        speed = topo["speed"][i]
        reverse = topo["reverse"][i]
        is_freeze = _is_record(box.get("freeze"))
        rendered = topo["rendered"][i]
        cur_in = topo["trim_in"][i]
        cur_out = topo["trim_out"][i]
        cur_vis = topo["visible"][i]
        m_start = topo["movie_starts"][i]
        m_end = topo["movie_ends"][i]
        tl_start_sec = topo["placements"][i]["start"] / float(fps_val)
        tl_end_sec = topo["placements"][i]["end"] / float(fps_val)

        join_kind = "new_scene" if (fresh and (i == 0 or box.get("new_scene"))) else ("cut" if fresh else "continue")
        s_idx = clip_scene_idx[i]
        s_group = scene_groups[s_idx] if s_idx < len(scene_groups) else []
        s_med = scene_medians[s_idx] if s_idx < len(scene_medians) else 0.0

        if is_disabled:
            m_sec = _round_dec(m_start / float(fps_val), 3)
            clips_out.append({
                "clip_index": i,
                "clip_number": i + 1,
                "box_id": box_id,
                "scene_index": s_idx,
                "scene_number": s_idx + 1,
                "is_fresh": fresh,
                "join_kind": join_kind,
                "disabled": True,
                "track_start_frame": topo["placements"][i]["start"],
                "rendered_frames": rendered,
                "current_trim_in": cur_in,
                "current_trim_out": cur_out,
                "current_visible_frames": 0,
                "current_duration_seconds": 0.0,
                "suggested_trim_in": cur_in,
                "suggested_trim_out": cur_out,
                "suggested_visible_frames": 0,
                "suggested_duration_seconds": 0.0,
                "head_trim_frames": 0,
                "tail_trim_frames": 0,
                "frames_saved": 0,
                "seconds_saved": 0.0,
                "movie_start_frame": m_start,
                "movie_end_frame": m_start,
                "before_region": {"start": m_sec, "end": m_sec},
                "tightened_region": {"start": m_sec, "end": m_sec},
                "scene_median_frames": _round_dec(s_med, 2),
                "pacing_ratio": 0.0,
                "outlier_reference": "scene_median",
                "is_pacing_outlier": False,
                "has_speech": False,
                "first_speech_frame": None,
                "last_speech_frame": None,
                "speech_protected": False,
                "head_blocked_reason": "disabled_clip",
                "tail_blocked_reason": "disabled_clip",
                "active_patch_count": 0,
                "seam_freeze": False,
                "speed_ratio": None,
                "reasons": [],
                "safety_notes": ["Clip is disabled (excluded from sequence pacing)"],
                "summary": "Disabled clip — excluded from pacing analysis.",
            })
            continue

        use_seq_ref = len(s_group) < 2 and active_count >= 3 and seq_median_frames > 0
        ref_median = seq_median_frames if use_seq_ref else s_med
        outlier_ref_name = "sequence_median" if use_seq_ref else "scene_median"
        can_measure_outlier = (len(s_group) >= 2 or (use_seq_ref and active_count >= 3)) and ref_median > 0
        pacing_ratio = _round_dec(cur_vis / ref_median, 2) if ref_median > 0 else 1.0
        is_outlier = bool(can_measure_outlier and (cur_vis > outlier_thresh * ref_median + EPSILON))

        b_status = box_status_by_id.get(box_id) or {}
        chk = _parse_box_check(b_status.get("check"), cur_vis, fps_val)

        # Speech word boundaries mapped bidirectionally between playback frames [0, cur_vis] and source frames [cur_in, cur_out].
        # Each tuple is (src_start, src_end, play_start, play_end, text).
        local_words: list[tuple[int, int, int, int, str]] = []
        if cur_vis > 0:
            for sp in speech_spans:
                if sp["end"] > tl_start_sec + EPSILON and sp["start"] < tl_end_sec - EPSILON:
                    dt_s = max(0.0, sp["start"] - tl_start_sec)
                    dt_e = min(cur_vis / float(fps_val), sp["end"] - tl_start_sec)
                    rel_s = int(math.floor(dt_s * fps_val + EPSILON))
                    rel_e = int(math.ceil(dt_e * fps_val - EPSILON))
                    p_start = max(0, min(cur_vis, rel_s))
                    p_end = max(p_start, min(cur_vis, max(rel_s + 1, rel_e)))
                    if reverse:
                        src_lo = cur_out - dt_e * fps_val * speed
                        src_hi = cur_out - dt_s * fps_val * speed
                    else:
                        src_lo = cur_in + dt_s * fps_val * speed
                        src_hi = cur_in + dt_e * fps_val * speed
                    w_start = max(cur_in, min(cur_out, int(math.floor(src_lo + EPSILON))))
                    w_end = max(w_start, min(cur_out, max(w_start + 1, int(math.ceil(src_hi - EPSILON)))))
                    if w_end > w_start and p_end > p_start:
                        local_words.append((w_start, w_end, p_start, p_end, sp["text"]))
            if not local_words:
                for src_s, src_e, txt in _extract_prompt_clock_speech_frames(box, fresh, ctx_frames, cur_in, cur_out, fps_val):
                    if reverse:
                        p_lo = (cur_out - src_e) / speed
                        p_hi = (cur_out - src_s) / speed
                    else:
                        p_lo = (src_s - cur_in) / speed
                        p_hi = (src_e - cur_in) / speed
                    p_start = max(0, min(cur_vis, int(math.floor(p_lo + EPSILON))))
                    p_end = max(p_start, min(cur_vis, max(p_start + 1, int(math.ceil(p_hi - EPSILON)))))
                    if p_end > p_start:
                        local_words.append((src_s, src_e, p_start, p_end, txt))

        has_speech = len(local_words) > 0
        first_speech_frame = min(w[0] for w in local_words) if has_speech else None
        last_speech_frame = max(w[1] for w in local_words) if has_speech else None
        first_speech_play = min(w[2] for w in local_words) if has_speech else None
        last_speech_play = max(w[3] for w in local_words) if has_speech else None
        last_speech_word = ""
        if has_speech:
            latest_tuple = max(local_words, key=lambda w: w[3])
            last_speech_word = latest_tuple[4]

        # Active non-bypassed patches on this clip (in source frames).
        raw_patches = box.get("patches")
        active_patches: list[dict[str, Any]] = []
        if isinstance(raw_patches, list):
            for p in raw_patches:
                if not _is_record(p) or p.get("bypass") is True:
                    continue
                p_in = p.get("in_frame")
                p_out = p.get("out_frame")
                if _is_int(p_in) and _is_int(p_out) and p_out > p_in and p_in < cur_out and p_out > cur_in:
                    active_patches.append(p)

        patch_max_in = min((max(cur_in, int(p["in_frame"])) for p in active_patches), default=cur_out)
        patch_min_out = max((min(cur_out, int(p["out_frame"])) for p in active_patches), default=cur_in)

        # Active incoming / outgoing bridges & freeze / loop / downstream continuation constraints.
        incoming_br = topo["bridge_by_before"].get(box_id)
        has_active_in_bridge = _is_record(incoming_br) and incoming_br.get("bypass") is not True

        next_idx = topo["next_adj"][i]
        next_box = boxes[next_idx] if next_idx is not None else None
        next_id = str(next_box.get("id") or "") if next_box is not None else ""
        outgoing_br = topo["bridge_by_before"].get(next_id) if (next_box is not None and next_box.get("cut")) else None
        has_active_out_bridge = _is_record(outgoing_br) and outgoing_br.get("bypass") is not True

        continuing_follower = next_idx if (next_idx is not None and not topo["fresh"][next_idx]) else None
        follower_rendered = False
        if continuing_follower is not None:
            f_id = str(boxes[continuing_follower].get("id") or f"box_{continuing_follower + 1}")
            f_st = box_status_by_id.get(f_id) or {}
            follower_rendered = bool(
                f_st.get("status") in ("done", "outdated")
                or _is_record(f_st.get("video"))
            )

        is_loop_closing = bool(
            box.get("loop_to_start") is True
            and topo["last_clip_idx"] == i
            and box.get("imported") is not True
            and not is_freeze
            and not (isinstance(box.get("layers"), list) and len(box["layers"]) > 0)
            and cur_out >= rendered
        )

        head_blocked_reason: str | None = None
        if is_freeze:
            head_blocked_reason = "freeze_clip"
        elif not fresh:
            head_blocked_reason = "continuing_clip_head"
        elif has_active_in_bridge:
            head_blocked_reason = "active_incoming_bridge"

        tail_blocked_reason: str | None = None
        if is_freeze:
            tail_blocked_reason = "freeze_clip"
        elif has_active_out_bridge:
            tail_blocked_reason = "active_outgoing_bridge"
        elif continuing_follower is not None and follower_rendered and not allow_rendered_continue_tail_trim:
            tail_blocked_reason = "rendered_downstream_continuation"
        elif topo["is_tracks"] and continuing_follower is not None:
            tail_blocked_reason = "tracks_downstream_continuation"
        elif is_loop_closing:
            tail_blocked_reason = "loop_to_start_anchor"

        # Minimum visible duration respecting H3 17f zero-VAE carry & context_frames on continuing chains.
        carry_floor = max(H3_CARRY_GRID, ctx_frames, min_vis) if continuing_follower is not None else min_vis
        effective_min_vis = min(cur_vis, carry_floor)

        safety_notes: list[str] = []
        if has_speech:
            safety_notes.append(f"Dialogue word boundaries protected ({pad_frames}f speech pad)")
        if active_patches:
            safety_notes.append(
                f"Active patch range [{patch_max_in}..{patch_min_out}) preserved"
            )
        if continuing_follower is not None:
            if follower_rendered and not allow_rendered_continue_tail_trim:
                safety_notes.append(
                    f"Downstream Clip {continuing_follower + 1} continues from rendered tail (17f/{ctx_frames}f carry locked)"
                )
            elif topo["is_tracks"]:
                safety_notes.append(
                    f"Downstream Clip {continuing_follower + 1} continues on track (non-ripple tail locked; {carry_floor}f carry floor enforced)"
                )
            else:
                safety_notes.append(
                    f"Downstream Clip {continuing_follower + 1} continue carry floor ({carry_floor}f) enforced"
                )
        if has_active_in_bridge:
            safety_notes.append("Opening edge protected by active Join Bridge")
        if has_active_out_bridge:
            safety_notes.append("Closing edge protected by active Join Bridge")
        if is_loop_closing:
            safety_notes.append("Closing loop_to_start anchor preserved")

        cur_trimmed = max(0, cur_out - cur_in)

        # 1. Compute candidate Opening Trim in playback frames, scaled to source frames (trim_in on forward, trim_out on reversed).
        raw_head_play = 0
        has_opening_hold_trigger = False
        has_pre_speech_trigger = False

        if head_blocked_reason is None and cur_vis > effective_min_vis:
            visual_head = 0
            if chk["opening_hold"] is not None:
                oh = chk["opening_hold"]
                hold_trim = (
                    oh["frames"]
                    if (oh["start_frame"] == 0 and chk["seam_freeze"])
                    else max(0, oh["end_frame"] - HOLD_HEAD_SETTLE_FRAMES)
                )
                if hold_trim > 0:
                    visual_head = max(visual_head, hold_trim)
                    has_opening_hold_trigger = True
            if chk["seam_freeze"]:
                freeze_trim = max(chk["seam_freeze_frames"], 6 if chk["sluggish_entry"] else DEFAULT_SEAM_FREEZE_FRAMES)
                visual_head = max(visual_head, freeze_trim)

            speech_head = 0
            if has_speech and first_speech_play is not None:
                lead_silence = first_speech_play
                dead_air_min = max(
                    8 if (chk["seam_freeze"] or chk["sluggish_entry"]) else PRE_SPEECH_DEAD_AIR_MIN_FRAMES,
                    pad_frames + min_trim,
                )
                if lead_silence >= dead_air_min:
                    speech_head = max(0, lead_silence - pad_frames)
                    if speech_head > 0:
                        has_pre_speech_trigger = True

            raw_head_play = max(visual_head, speech_head)

        raw_head_src = _half_up_round(raw_head_play * speed) if raw_head_play > 0 else 0
        if head_blocked_reason is not None or cur_trimmed <= 1:
            max_head_src = 0
        else:
            speech_head_src_limit = (
                int(math.floor(max(0, first_speech_play - pad_frames) * speed + EPSILON))
                if (has_speech and first_speech_play is not None)
                else cur_trimmed - 1
            )
            patch_head_src_limit = max(0, cur_out - patch_min_out) if reverse else max(0, patch_max_in - cur_in)
            max_head_src = max(0, min(cur_trimmed - 1, speech_head_src_limit, patch_head_src_limit))
        cand_head_src = min(raw_head_src, max_head_src)

        # 2. Compute candidate Trailing Trim in playback frames, scaled to source frames (trim_out on forward, trim_in on reversed).
        raw_tail_play = 0
        has_trailing_hold_trigger = False
        has_post_speech_trigger = False
        has_outlier_trim_trigger = False

        if tail_blocked_reason is None and cur_vis > effective_min_vis:
            visual_tail = 0
            if chk["trailing_hold"] is not None:
                th = chk["trailing_hold"]
                hold_tail = max(0, cur_vis - (th["start_frame"] + HOLD_TAIL_SETTLE_FRAMES))
                if hold_tail > 0:
                    visual_tail = max(visual_tail, hold_tail)
                    has_trailing_hold_trigger = True

            speech_tail = 0
            if has_speech and last_speech_play is not None:
                tail_silence = cur_vis - last_speech_play
                post_dead_min = max(POST_SPEECH_DEAD_AIR_MIN_FRAMES, pad_frames + min_trim)
                if tail_silence >= post_dead_min:
                    late_shot_floor = _late_reaction_shot_play_floor(
                        box, cur_in, cur_out, last_speech_play, min_vis, fps_val, speed, reverse
                    )
                    target_end_play = max(last_speech_play + pad_frames, late_shot_floor)
                    if chk["trailing_hold"] is not None:
                        target_end_play = max(
                            last_speech_play + pad_frames,
                            min(cur_vis, chk["trailing_hold"]["start_frame"] + HOLD_TAIL_SETTLE_FRAMES),
                        )
                    speech_tail = max(0, cur_vis - target_end_play)
                    if speech_tail > 0:
                        has_post_speech_trigger = True

            raw_tail_play = max(visual_tail, speech_tail)

            # 3. Silent dragging outlier shot (> 2.2x scene median) gentle tighten when no hold/speech already trimmed it.
            if is_outlier and raw_tail_play == 0 and not has_speech:
                target_vis = max(effective_min_vis, _half_up_round(1.6 * ref_median))
                already_head_play = cur_vis - _vis_for_trimmed(cur_trimmed - cand_head_src, speed, is_freeze)
                if cur_vis - already_head_play > target_vis:
                    raw_tail_play = (cur_vis - already_head_play) - target_vis
                    has_outlier_trim_trigger = raw_tail_play > 0

        raw_tail_src = _half_up_round(raw_tail_play * speed) if raw_tail_play > 0 else 0
        if tail_blocked_reason is not None or cur_trimmed <= 1:
            max_tail_src = 0
        else:
            speech_tail_src_limit = (
                int(math.floor(max(0, (cur_vis - last_speech_play) - pad_frames) * speed + EPSILON))
                if (has_speech and last_speech_play is not None)
                else cur_trimmed - 1
            )
            patch_tail_src_limit = max(0, patch_max_in - cur_in) if reverse else max(0, cur_out - patch_min_out)
            max_tail_src = max(0, min(cur_trimmed - 1, speech_tail_src_limit, patch_tail_src_limit))
        cand_tail_src = min(raw_tail_src, max_tail_src)

        # Jointly enforce effective_min_vis in retimed visible frames so carry_conflict is strictly impossible.
        min_src_needed = _min_source_frames_for_visible(effective_min_vis, cur_trimmed, speed, is_freeze)
        src_budget = max(0, cur_trimmed - min_src_needed)
        if cand_head_src + cand_tail_src > src_budget:
            if chk["seam_freeze"] and cand_head_src > 0:
                cand_head_src = min(cand_head_src, src_budget)
                cand_tail_src = min(cand_tail_src, max(0, src_budget - cand_head_src))
            else:
                cand_tail_src = min(cand_tail_src, src_budget)
                cand_head_src = min(cand_head_src, max(0, src_budget - cand_tail_src))

        # Enforce minimum trim threshold in retimed playback frames (allow >= 2f specifically for seam_freeze shaves).
        head_min_req = min(2, min_trim) if chk["seam_freeze"] else min_trim
        head_play_est = cur_vis - _vis_for_trimmed(cur_trimmed - cand_head_src, speed, is_freeze) if cand_head_src > 0 else 0
        tail_play_est = cur_vis - _vis_for_trimmed(cur_trimmed - cand_tail_src, speed, is_freeze) if cand_tail_src > 0 else 0
        if head_play_est < head_min_req:
            cand_head_src = 0
        if tail_play_est < min_trim:
            cand_tail_src = 0

        if reverse:
            cand_in = cur_in + cand_tail_src
            cand_out = cur_out - cand_head_src
        else:
            cand_in = cur_in + cand_head_src
            cand_out = cur_out - cand_tail_src

        next_vis = _vis_for_trimmed(cand_out - cand_in, speed, is_freeze)
        saved = max(0, cur_vis - next_vis)
        if cand_head_src > 0 and cand_tail_src == 0:
            head_trim = saved
            tail_trim = 0
        elif cand_tail_src > 0 and cand_head_src == 0:
            head_trim = 0
            tail_trim = saved
        elif cand_head_src > 0 and cand_tail_src > 0:
            head_trim = max(0, min(saved, cur_vis - _vis_for_trimmed(cur_trimmed - cand_head_src, speed, is_freeze)))
            tail_trim = max(0, saved - head_trim)
        else:
            head_trim = 0
            tail_trim = 0

        reasons: list[str] = []
        if head_trim > 0:
            if chk["seam_freeze"]:
                reasons.append("seam_freeze")
            elif chk["sluggish_entry"]:
                reasons.append("sluggish_cut_entry")
            if has_opening_hold_trigger:
                reasons.append("opening_hold")
            if has_pre_speech_trigger:
                reasons.append("pre_speech_dead_air")
            if not reasons:
                reasons.append("opening_dead_start")
        if tail_trim > 0:
            if has_trailing_hold_trigger:
                reasons.append("trailing_hold")
            if has_post_speech_trigger:
                reasons.append("post_dialogue_dead_air")
            if has_outlier_trim_trigger and "pacing_outlier" not in reasons:
                reasons.append("pacing_outlier")
        if is_outlier and "pacing_outlier" not in reasons:
            reasons.append("pacing_outlier")

        # Build clear human-readable editorial summary.
        summary_parts: list[str] = []
        head_edge_label = f"-{head_trim}f trim_out" if reverse else f"+{head_trim}f trim_in"
        if head_trim > 0:
            if "seam_freeze" in reasons:
                summary_parts.append(f"Opening seam freeze on cut ({head_edge_label})")
            elif "pre_speech_dead_air" in reasons:
                summary_parts.append(
                    f"Leading pre-speech dead air ({head_edge_label}, keeping {pad_frames}f speech pad)"
                )
            else:
                summary_parts.append(f"Static opening hold on cut ({head_edge_label})")
        if tail_trim > 0:
            if "post_dialogue_dead_air" in reasons:
                word_hint = f" '{last_speech_word}'" if last_speech_word and len(last_speech_word) <= 24 else ""
                summary_parts.append(
                    f"Post-dialogue dead air past final word{word_hint} (-{tail_trim}f tail, keeping {pad_frames}f speech pad)"
                )
            elif "trailing_hold" in reasons:
                summary_parts.append(f"Trailing static hold (-{tail_trim}f tail)")
            elif "pacing_outlier" in reasons:
                summary_parts.append(
                    f"Dragging shot ({pacing_ratio:.1f}x {outlier_ref_name.replace('_', ' ')}) tightened (-{tail_trim}f tail)"
                )
        if is_outlier and saved == 0:
            speech_spans_clip = (
                has_speech
                and first_speech_play is not None
                and last_speech_play is not None
                and (first_speech_play - pad_frames) <= min_trim
                and (cur_vis - last_speech_play - pad_frames) <= min_trim
            )
            if speech_spans_clip:
                summary_parts.append(
                    f"Dragging shot ({pacing_ratio:.1f}x {outlier_ref_name.replace('_', ' ')}) — active dialogue spans clip"
                )
            elif tail_blocked_reason == "rendered_downstream_continuation":
                summary_parts.append(
                    f"Dragging shot ({pacing_ratio:.1f}x {outlier_ref_name.replace('_', ' ')}) — tail locked by rendered continuation"
                )
            elif tail_blocked_reason == "tracks_downstream_continuation":
                summary_parts.append(
                    f"Dragging shot ({pacing_ratio:.1f}x {outlier_ref_name.replace('_', ' ')}) — tail locked by track continuation"
                )
            else:
                summary_parts.append(
                    f"Dragging shot ({pacing_ratio:.1f}x {outlier_ref_name.replace('_', ' ')})"
                )

        summary_text = "; ".join(summary_parts) if summary_parts else "Balanced shot pacing."

        before_start_sec = _round_dec(m_start / float(fps_val), 3)
        before_end_sec = _round_dec(max(m_start + 1, m_end) / float(fps_val), 3)
        tight_start_frame = m_start + head_trim
        tight_end_frame = max(tight_start_frame + 1, m_end - tail_trim)
        tight_start_sec = _round_dec(tight_start_frame / float(fps_val), 3)
        tight_end_sec = _round_dec(tight_end_frame / float(fps_val), 3)

        clip_record: dict[str, Any] = {
            "clip_index": i,
            "clip_number": i + 1,
            "box_id": box_id,
            "scene_index": s_idx,
            "scene_number": s_idx + 1,
            "is_fresh": fresh,
            "join_kind": join_kind,
            "track_start_frame": topo["placements"][i]["start"],
            "rendered_frames": rendered,
            "current_trim_in": cur_in,
            "current_trim_out": cur_out,
            "current_visible_frames": cur_vis,
            "current_duration_seconds": _round_dec(cur_vis / float(fps_val), 3),
            "suggested_trim_in": cand_in,
            "suggested_trim_out": cand_out,
            "suggested_visible_frames": next_vis,
            "suggested_duration_seconds": _round_dec(next_vis / float(fps_val), 3),
            "head_trim_frames": head_trim,
            "tail_trim_frames": tail_trim,
            "frames_saved": saved,
            "seconds_saved": _round_dec(saved / float(fps_val), 3),
            "movie_start_frame": m_start,
            "movie_end_frame": m_end,
            "before_region": {"start": before_start_sec, "end": before_end_sec},
            "tightened_region": {"start": tight_start_sec, "end": tight_end_sec},
            "scene_median_frames": _round_dec(s_med, 2),
            "pacing_ratio": pacing_ratio,
            "outlier_reference": outlier_ref_name,
            "is_pacing_outlier": is_outlier,
            "has_speech": has_speech,
            "first_speech_frame": first_speech_frame,
            "last_speech_frame": last_speech_frame,
            "speech_protected": has_speech,
            "head_blocked_reason": head_blocked_reason,
            "tail_blocked_reason": tail_blocked_reason,
            "active_patch_count": len(active_patches),
            "seam_freeze": chk["seam_freeze"],
            "speed_ratio": chk["speed_ratio"],
            "reasons": reasons,
            "safety_notes": safety_notes,
            "summary": summary_text,
        }
        clips_out.append(clip_record)

        if is_outlier:
            pacing_outliers.append({
                "clip_index": i,
                "clip_number": i + 1,
                "box_id": box_id,
                "scene_number": s_idx + 1,
                "visible_frames": cur_vis,
                "duration_seconds": clip_record["current_duration_seconds"],
                "reference_median_frames": _round_dec(ref_median, 2),
                "outlier_reference": outlier_ref_name,
                "pacing_ratio": pacing_ratio,
                "trimmable": saved > 0,
                "frames_saved": saved,
                "summary": summary_text,
            })

        if saved > 0:
            if head_trim > 0 and tail_trim > 0:
                opp_kind = "both_trim"
            elif head_trim > 0:
                opp_kind = "opening_trim"
            elif "trailing_hold" in reasons or "post_dialogue_dead_air" in reasons:
                opp_kind = "trailing_trim"
            else:
                opp_kind = "pacing_outlier_trim"

            if "seam_freeze" in reasons:
                base_weight = 40
            elif "opening_hold" in reasons or "trailing_hold" in reasons:
                base_weight = 28
            elif "pre_speech_dead_air" in reasons or "post_dialogue_dead_air" in reasons:
                base_weight = 24
            else:
                base_weight = 12

            bonus = min(60, saved)
            if "pacing_outlier" in reasons and base_weight > 12:
                bonus += 8
            if chk["sluggish_entry"]:
                bonus += 5
            score = base_weight + bonus

            if "seam_freeze" in reasons or saved >= 24:
                severity = "high"
            elif (
                saved >= 10
                or "opening_hold" in reasons
                or "trailing_hold" in reasons
                or "pre_speech_dead_air" in reasons
                or "post_dialogue_dead_air" in reasons
            ):
                severity = "medium"
            else:
                severity = "low"

            opportunities.append({
                "id": f"trim:{box_id}",
                "kind": opp_kind,
                "score": score,
                "severity": severity,
                "recommended": True,
                "clip_index": i,
                "clip_number": i + 1,
                "box_id": box_id,
                "scene_index": s_idx,
                "scene_number": s_idx + 1,
                "rendered_frames": rendered,
                "current_trim_in": cur_in,
                "current_trim_out": cur_out,
                "current_visible_frames": cur_vis,
                "suggested_trim_in": cand_in,
                "suggested_trim_out": cand_out,
                "suggested_visible_frames": next_vis,
                "head_trim_frames": head_trim,
                "tail_trim_frames": tail_trim,
                "frames_saved": saved,
                "seconds_saved": clip_record["seconds_saved"],
                "before_region": clip_record["before_region"],
                "tightened_region": clip_record["tightened_region"],
                "is_pacing_outlier": is_outlier,
                "pacing_ratio": pacing_ratio,
                "reasons": list(reasons),
                "safety_notes": list(safety_notes),
                "summary": summary_text,
            })

    opportunities.sort(key=lambda item: (-int(item["score"]), int(item["clip_index"])))

    # Scene summaries
    scenes_out: list[dict[str, Any]] = []
    for s_idx, grp in enumerate(scene_groups):
        s_frames = sum(topo["visible"][idx] for idx in grp)
        s_med = scene_medians[s_idx]
        s_cuts = sum(1 for pos, idx in enumerate(grp) if pos > 0 and topo["fresh"][idx])
        s_shots = 1 + s_cuts if grp else 0
        s_sec = s_frames / float(fps_val)
        s_cpm = _round_dec((s_cuts / s_sec) * 60.0, 2) if s_sec > EPSILON else 0.0
        scenes_out.append({
            "scene_index": s_idx,
            "scene_number": s_idx + 1,
            "clip_indices": list(grp),
            "box_ids": [clips_out[idx]["box_id"] for idx in grp],
            "total_frames": s_frames,
            "total_seconds": _round_dec(s_sec, 3),
            "median_frames": _round_dec(s_med, 2),
            "median_seconds": _round_dec(s_med / float(fps_val), 3),
            "asl_frames": _round_dec(s_frames / float(max(1, s_shots)), 2),
            "asl_seconds": _round_dec((s_frames / float(max(1, s_shots))) / float(fps_val), 3),
            "cuts_per_minute": s_cpm,
            "outlier_box_ids": [
                clips_out[idx]["box_id"] for idx in grp if clips_out[idx]["is_pacing_outlier"]
            ],
        })

    cut_count = sum(1 for pos, i in enumerate(active_indices) if pos > 0 and topo["fresh"][i])
    shot_count = (1 + cut_count) if active_count > 0 else 0
    total_frames = topo["total_frames"]
    total_clip_frames = sum(all_vis)
    total_frames_saved = sum(int(opp["frames_saved"]) for opp in opportunities)
    tightened_clip_frames = max(0, total_clip_frames - total_frames_saved)

    if not topo["is_tracks"]:
        tightened_total_frames = max(0, total_frames - total_frames_saved)
    else:
        max_tight_end = 0
        for idx in active_indices:
            pl_start = topo["placements"][idx]["start"]
            c_rec = clips_out[idx]
            end_after = pl_start + c_rec["head_trim_frames"] + c_rec["suggested_visible_frames"]
            if end_after > max_tight_end:
                max_tight_end = end_after
        tightened_total_frames = (max_tight_end + topo["inserted_total"]) if active_indices else 0

    total_sec = total_frames / float(fps_val)
    tight_sec = tightened_total_frames / float(fps_val)
    asl_frames = _round_dec(total_clip_frames / float(shot_count), 2) if shot_count > 0 else 0.0
    tight_asl_frames = _round_dec(tightened_clip_frames / float(shot_count), 2) if shot_count > 0 else 0.0

    return {
        "fps": fps_val,
        "is_tracks": bool(topo["is_tracks"]),
        "inserted_bridge_frames": topo["inserted_total"],
        "speech_pad_frames": pad_frames,
        "context_frames": ctx_frames,
        "min_visible_frames": min_vis,
        "min_trim_frames": min_trim,
        "outlier_ratio_threshold": _round_dec(outlier_thresh, 2),
        "total_frames": total_frames,
        "total_seconds": _round_dec(total_sec, 3),
        "tightened_total_frames": tightened_total_frames,
        "tightened_total_seconds": _round_dec(tight_sec, 3),
        "total_frames_saved": total_frames_saved,
        "total_seconds_saved": _round_dec(total_frames_saved / float(fps_val), 3),
        "pacing_metrics": {
            "clip_count": active_count,
            "shot_count": shot_count,
            "cut_count": cut_count,
            "scene_count": len(scenes_out),
            "asl_frames": asl_frames,
            "asl_seconds": _round_dec((total_clip_frames / float(shot_count)) / float(fps_val), 3) if shot_count > 0 else 0.0,
            "tightened_asl_frames": tight_asl_frames,
            "tightened_asl_seconds": _round_dec((tightened_clip_frames / float(shot_count)) / float(fps_val), 3) if shot_count > 0 else 0.0,
            "cuts_per_minute": _round_dec((cut_count / total_sec) * 60.0, 2) if total_sec > EPSILON else 0.0,
            "tightened_cuts_per_minute": _round_dec((cut_count / tight_sec) * 60.0, 2) if tight_sec > EPSILON else 0.0,
            "shots_per_minute": _round_dec((shot_count / total_sec) * 60.0, 2) if total_sec > EPSILON else 0.0,
            "tightened_shots_per_minute": _round_dec((shot_count / tight_sec) * 60.0, 2) if tight_sec > EPSILON else 0.0,
            "sequence_median_frames": _round_dec(seq_median_frames, 2),
            "sequence_median_seconds": _round_dec(seq_median_frames / float(fps_val), 3),
            "outlier_count": len(pacing_outliers),
            "opportunity_count": len(opportunities),
        },
        "scenes": scenes_out,
        "clips": clips_out,
        "opportunities": opportunities,
        "pacing_outliers": pacing_outliers,
    }


def summarize_selected_trims(
    analysis: dict[str, Any],
    selected_box_ids: set[str] | list[str] | tuple[str, ...] | None = None,
) -> dict[str, Any]:
    """Recompute live savings, ASL, and cuts/minute for a subset of toggled opportunity cards."""
    fps_val = max(1, int(analysis.get("fps") or DEFAULT_FPS))
    opps = analysis.get("opportunities") or []
    clips = analysis.get("clips") or []
    metrics = analysis.get("pacing_metrics") or {}

    if selected_box_ids is None:
        selected = {str(o["box_id"]) for o in opps if o.get("recommended", True)}
    else:
        selected = {str(x) for x in selected_box_ids}

    selected_opps = [o for o in opps if str(o.get("box_id")) in selected]
    frames_saved = sum(int(o.get("frames_saved") or 0) for o in selected_opps)
    total_frames = int(analysis.get("total_frames") or 0)
    active_clips = [c for c in clips if not c.get("disabled")]
    if analysis.get("is_tracks"):
        max_end = 0
        for c in active_clips:
            c_id = str(c.get("box_id") or "")
            t_start = int(c.get("track_start_frame") or 0)
            if c_id in selected and int(c.get("frames_saved") or 0) > 0:
                end_f = t_start + int(c.get("head_trim_frames") or 0) + int(c.get("suggested_visible_frames") or 0)
            else:
                end_f = t_start + int(c.get("current_visible_frames") or 0)
            if end_f > max_end:
                max_end = end_f
        tightened_total = (max_end + int(analysis.get("inserted_bridge_frames") or 0)) if active_clips else 0
    else:
        tightened_total = max(0, total_frames - frames_saved)
    raw_shot_count = int(metrics.get("shot_count") if "shot_count" in metrics else len(active_clips))
    shot_count = max(1, raw_shot_count) if active_clips else 0
    cut_count = int(metrics.get("cut_count") or 0)
    total_clip_frames = sum(int(c.get("current_visible_frames") or 0) for c in active_clips)
    tight_clip_frames = max(0, total_clip_frames - frames_saved)
    tight_sec = tightened_total / float(fps_val)

    return {
        "selected_count": len(selected_opps),
        "selected_box_ids": [str(o["box_id"]) for o in selected_opps],
        "frames_saved": frames_saved,
        "seconds_saved": _round_dec(frames_saved / float(fps_val), 3),
        "total_frames": total_frames,
        "total_seconds": _round_dec(total_frames / float(fps_val), 3),
        "tightened_total_frames": tightened_total,
        "tightened_total_seconds": _round_dec(tight_sec, 3),
        "tightened_asl_frames": _round_dec(tight_clip_frames / float(shot_count), 2) if shot_count > 0 else 0.0,
        "tightened_asl_seconds": _round_dec((tight_clip_frames / float(shot_count)) / float(fps_val), 3) if shot_count > 0 else 0.0,
        "tightened_cuts_per_minute": _round_dec((cut_count / tight_sec) * 60.0, 2) if tight_sec > EPSILON else 0.0,
    }


def apply_rough_cut_trims(
    timeline_or_state: dict[str, Any],
    trims: list[dict[str, Any]],
    *,
    in_place: bool = False,
) -> dict[str, Any]:
    """Apply non-destructive `trim_in` / `trim_out` tighten operations (mirrors JS `applyRoughCutTrims` / `model.trimClip`)."""
    if not _is_record(timeline_or_state):
        raise ValueError("timeline_or_state must be a Timeline dict")
    target = timeline_or_state if in_place else copy.deepcopy(timeline_or_state)
    applied: list[dict[str, Any]] = []

    for item in trims or ():
        if not _is_record(item):
            continue
        topo = _compute_clip_topology(target)
        boxes = topo["boxes"]
        is_tracks = topo["is_tracks"]
        idx: int | None = None
        if isinstance(item.get("box_id"), str) and item["box_id"] in topo["index_by_id"]:
            idx = topo["index_by_id"][item["box_id"]]
        elif _is_int(item.get("clip_index")) and 0 <= item["clip_index"] < len(boxes):
            idx = int(item["clip_index"])
        if idx is None:
            continue

        box = boxes[idx]
        rendered = topo["rendered"][idx]
        if rendered < 1:
            continue
        prev_in, prev_out, prev_vis = _box_trim_bounds(box, rendered)
        is_freeze = _is_record(box.get("freeze"))
        spd = _clip_speed(box)
        rev = _clip_reverse(box)

        has_in = ("suggested_trim_in" in item) or ("trim_in" in item)
        has_out = ("suggested_trim_out" in item) or ("trim_out" in item)
        raw_in = item.get("suggested_trim_in") if "suggested_trim_in" in item else item.get("trim_in")
        raw_out = item.get("suggested_trim_out") if "suggested_trim_out" in item else item.get("trim_out")

        next_in = (
            prev_in
            if not has_in
            else (0 if raw_in is None else (_half_up_round(float(raw_in)) if _is_num(raw_in) else prev_in))
        )
        next_out = (
            prev_out
            if not has_out
            else (rendered if raw_out is None else (_half_up_round(float(raw_out)) if _is_num(raw_out) else prev_out))
        )

        if has_in and not has_out:
            next_in = max(0, min(prev_out - 1, next_in))
        elif has_out and not has_in:
            next_out = max(prev_in + 1, min(rendered, next_out))
        else:
            next_in = max(0, min(rendered - 1, next_in))
            next_out = max(next_in + 1, min(rendered, next_out))

        if is_tracks:
            cur_start = int(box.get("start") or 0) if _is_num(box.get("start")) else 0
            cur_end = cur_start + prev_vis
            min_start = 0
            max_end: float = float("inf")
            for k, other in enumerate(boxes):
                if k == idx or other.get("track") != box.get("track"):
                    continue
                _, _, o_vis = _box_trim_bounds(other, topo["rendered"][k])
                o_start = int(other.get("start") or 0) if _is_num(other.get("start")) else 0
                o_end = o_start + o_vis
                if o_end <= cur_start and o_end > min_start:
                    min_start = o_end
                if o_start >= cur_end and o_start < max_end:
                    max_end = float(o_start)
            if spd == DEFAULT_CLIP_SPEED and not rev:
                origin = cur_start - prev_in
                min_in = max(0, min_start - origin)
                max_out = min(rendered, int(max_end) - origin) if math.isfinite(max_end) else rendered
                next_in = max(min_in, min(max_out - 1, next_in))
                next_out = max(next_in + 1, min(max_out, next_out))
                box["start"] = origin + next_in
            else:
                in_changed = has_in and next_in != prev_in
                out_changed = has_out and next_out != prev_out
                left_edge_moved = (out_changed and not in_changed) if rev else (in_changed and not out_changed)
                right_edge_moved = (in_changed and not out_changed) if rev else (out_changed and not in_changed)
                both_edges_moved = in_changed and out_changed
                if left_edge_moved:
                    max_vis = max(1, cur_end - min_start)
                    while _vis_for_trimmed(next_out - next_in, spd, is_freeze) > max_vis and next_out - next_in > 1:
                        if rev:
                            next_out -= 1
                        else:
                            next_in += 1
                    box["start"] = max(min_start, cur_end - _vis_for_trimmed(next_out - next_in, spd, is_freeze))
                elif right_edge_moved:
                    max_vis_f = float(max(1, int(max_end) - cur_start)) if math.isfinite(max_end) else float("inf")
                    while _vis_for_trimmed(next_out - next_in, spd, is_freeze) > max_vis_f and next_out - next_in > 1:
                        if rev:
                            next_in += 1
                        else:
                            next_out -= 1
                    box["start"] = cur_start
                elif both_edges_moved and ((next_out > prev_in) if rev else (next_in < prev_out)):
                    mid_in = prev_in if rev else next_in
                    mid_out = next_out if rev else prev_out
                    max_vis = max(1, cur_end - min_start)
                    while _vis_for_trimmed(mid_out - mid_in, spd, is_freeze) > max_vis and mid_out - mid_in > 1:
                        if rev:
                            mid_out -= 1
                        else:
                            mid_in += 1
                    if rev:
                        next_out = mid_out
                    else:
                        next_in = mid_in
                    mid_start = max(min_start, cur_end - _vis_for_trimmed(mid_out - mid_in, spd, is_freeze))
                    max_vis_f = float(max(1, int(max_end) - mid_start)) if math.isfinite(max_end) else float("inf")
                    while _vis_for_trimmed(next_out - next_in, spd, is_freeze) > max_vis_f and next_out - next_in > 1:
                        if rev:
                            next_in += 1
                        else:
                            next_out -= 1
                    box["start"] = mid_start
                else:
                    max_vis_f = float(max(1, int(max_end) - min_start)) if math.isfinite(max_end) else float("inf")
                    while _vis_for_trimmed(next_out - next_in, spd, is_freeze) > max_vis_f and next_out - next_in > 1:
                        next_out -= 1
                    next_vis_calc = _vis_for_trimmed(next_out - next_in, spd, is_freeze)
                    box["start"] = max(
                        min_start,
                        min(cur_start, int(max_end) - next_vis_calc) if math.isfinite(max_end) else cur_start,
                    )

        if next_in > 0:
            box["trim_in"] = next_in
        else:
            box.pop("trim_in", None)

        if next_out < rendered:
            box["trim_out"] = next_out
        else:
            box.pop("trim_out", None)

        applied.append({
            "clip_index": idx,
            "box_id": str(box.get("id") or f"box_{idx + 1}"),
            "trim_in": next_in,
            "trim_out": next_out,
            "visible_frames": _vis_for_trimmed(next_out - next_in, spd, is_freeze),
            **({"start": box["start"]} if is_tracks else {}),
        })

    return {
        "timeline": target,
        "applied": applied,
        "applied_count": len(applied),
    }
