"""Pure-stdlib 1:1 structural diff and selective cherry-pick restore engine for H3 Timelines and checkpoints.

Mirrored 1-to-1 by `web/h3c_checkpoint_diff.mjs`. Validates restored timelines through `h3_continuity.timeline.parse`
so invalid states can never be committed.
"""

from __future__ import annotations

import copy
import json
import math
import re
import zlib

from . import prompt_spec

FPS = 24
GRID = 17
GRID_BASE = 5
MIN_FRESH_FRAMES = 22
DEFAULT_CONTEXT_FRAMES = 39
SNIPPET_MAX_LEN = 140

KNOWN_REQUIRES = frozenset((
    "dialogue-cues-1",
    "replacement-bridges-1",
    "box-audio-windows-1",
    "audio-through-bridges-1",
    "video-layers-1",
    "timeline-tracks-1",
    "scene-maps-1",
    "clip-edits-1",
    "imported-videos-1",
    "join-bridges-1",
    prompt_spec.FEATURE,
))

_LAYER_ALLOWED_KEYS = frozenset((
    "id",
    "seed",
    "prompt",
    "prompt_spec",
    "first",
    "last",
    "previews",
    "memory",
    "memories",
    "dialogue",
))
_MAX_LAYERS = 3
_MAX_LAYER_FADE = 12

_PICTURE_SLOT_RE = re.compile(r"^image[1-9]\d*$")
_VOICE_SLOT_RE = re.compile(r"^audio(?:[4-9]|[1-9]\d+)$")


def _is_picture_slot(name) -> bool:
    return isinstance(name, str) and _PICTURE_SLOT_RE.fullmatch(name) is not None


def _is_voice_slot(name) -> bool:
    return isinstance(name, str) and _VOICE_SLOT_RE.fullmatch(name) is not None


def _default_story_meta() -> dict:
    return {
        "title": "",
        "premise": "",
        "rules": "",
        "format": "",
        "template": "",
        "idea_images": [],
        "continuity_notes": "",
        "total_seconds": 0,
        "pacing": "auto",
        "clip_count": 0,
        "dialogue_mode": "auto",
        "dialogue_language": "",
        "audio_mood": "",
        "prompt_detail": "standard",
    }

STORY_DIFF_FIELDS = (
    ("title", "Title"),
    ("premise", "Premise"),
    ("rules", "Rules & style guide"),
    ("continuity_notes", "Continuity notes"),
    ("format", "Format"),
    ("audio_mood", "Audio mood"),
)

PROMPT_SPEC_TOP_ORDER = (
    "mode",
    "advanced",
    "task_types",
    "summary",
    "subject_definitions",
    "retention_analysis",
    "alignment",
    "style",
    "overall_soundscape",
    "non_diegetic_music",
)

PROMPT_SPEC_SHOT_ORDER = (
    "transition",
    "style",
    "composition",
    "subject_state",
    "action_chain",
    "camera_chain",
    "environment_feedback",
    "lighting",
    "continuity",
    "dialogue",
    "scene_sound",
)

_DIALOGUE_TAG_RE = re.compile(r"<d>([\s\S]*?)</d>", re.IGNORECASE)
_ENTITY_ID_RE = re.compile(r"^e([1-9]\d*)$")
_MENTION_RE = re.compile(r"(?<![\w@])@(image|audio|video_audio|video)(\d+)(?!\w)", re.IGNORECASE)

_PROMPT_ONLY_KEYS = (
    "prompt",
    "prompt_spec",
    "beat",
    "ending_summary",
    "prompt_origin",
)

_SETTINGS_ONLY_KEYS = (
    "cut",
    "new_scene",
    "join",
    "memory",
    "memories",
    "first",
    "last",
    "flf_refmods",
    "seed",
    "seed_mode",
    "dialogue",
)


def _is_record(value) -> bool:
    return isinstance(value, dict)


def _round_half_up(value: float) -> int:
    sign = -1 if value < 0 else 1
    return sign * int(math.floor(abs(value) + 0.5 + 1e-12))


def _round2(value: float) -> float:
    sign = -1.0 if value < 0 else 1.0
    scaled = math.floor(abs(value) * 100.0 + 0.5 + 1e-12)
    res = sign * (scaled / 100.0)
    return 0.0 if res == 0 else res


def _canon(value) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _canon_eq(left, right) -> bool:
    return _canon(left) == _canon(right)


def _snippet(text, max_len: int = SNIPPET_MAX_LEN) -> str:
    if not isinstance(text, str):
        return ""
    collapsed = re.sub(r"\s+", " ", text).strip()
    if len(collapsed) <= max_len:
        return collapsed
    return collapsed[: max(1, max_len - 1)].rstrip() + "\u2026"


def extract_timeline_payload(raw) -> dict:
    """Unwrap a raw timeline dict/JSON string, checkpoint envelope, or `.h3c-project.json` export."""
    if raw is None:
        return {"timeline": {}, "active_takes": None, "label": "Snapshot"}
    data = json.loads(raw) if isinstance(raw, str) else raw
    if not _is_record(data):
        raise ValueError("Snapshot payload must be a JSON object.")

    if _is_record(data.get("checkpoint")) and _is_record(data["checkpoint"].get("timeline")):
        cp = data["checkpoint"]
        tl = copy.deepcopy(cp["timeline"])
        takes = copy.deepcopy(cp["active_takes"]) if _is_record(cp.get("active_takes")) else None
        label = str(cp.get("name") or "Checkpoint").strip() or "Checkpoint"
        return {"timeline": tl, "active_takes": takes, "label": label}

    if _is_record(data.get("project")) and _is_record(data["project"].get("timeline")):
        proj = data["project"]
        tl = copy.deepcopy(proj["timeline"])
        label = str(proj.get("title") or "Project").strip() or "Project"
        return {"timeline": tl, "active_takes": None, "label": label}

    if "timeline" in data and isinstance(data.get("timeline"), (dict, str)):
        raw_tl = json.loads(data["timeline"] or "{}") if isinstance(data["timeline"], str) else data["timeline"]
        if not _is_record(raw_tl):
            raise ValueError("Snapshot timeline must be a JSON object.")
        tl = copy.deepcopy(raw_tl)
        if _is_record(data.get("bible")) and data["bible"] and not _is_record(tl.get("bible")):
            tl["bible"] = copy.deepcopy(data["bible"])
        meta = data["metadata"] if _is_record(data.get("metadata")) else {}
        label = (
            str(meta.get("title") or data.get("name") or data.get("title") or "Snapshot").strip()
            or "Snapshot"
        )
        takes = copy.deepcopy(data["active_takes"]) if _is_record(data.get("active_takes")) else None
        return {"timeline": tl, "active_takes": takes, "label": label}

    tl = copy.deepcopy(data)
    story = tl.get("story") if _is_record(tl.get("story")) else {}
    label = str(story.get("title") or "Snapshot").strip() or "Snapshot"
    return {"timeline": tl, "active_takes": None, "label": label}


def _coerce_timeline_dict(raw) -> dict:
    if raw is None:
        return {}
    if isinstance(raw, str):
        parsed = json.loads(raw or "{}")
        if not _is_record(parsed):
            raise ValueError("Timeline must be a JSON object.")
        return copy.deepcopy(parsed)
    if not _is_record(raw):
        raise ValueError("Timeline must be a JSON object.")
    if "boxes" not in raw and ("timeline" in raw or "checkpoint" in raw or "project" in raw):
        return extract_timeline_payload(raw)["timeline"]
    return copy.deepcopy(raw)


def _played_frames_value(raw_frames: int, exact: bool, fresh: bool) -> int:
    if exact:
        return max(1, raw_frames)
    offset = GRID_BASE if fresh else 0
    steps = max(1, _round_half_up((raw_frames - offset) / GRID))
    return GRID * steps + offset


def _snap_fresh_frames(raw_frames: int, max_frames: int = 362) -> int:
    val = raw_frames if raw_frames > 0 else 192
    steps = max(1, _round_half_up((val - GRID_BASE) / GRID))
    most = max(1, (max_frames - GRID_BASE) // GRID)
    return max(MIN_FRESH_FRAMES, GRID * min(steps, most) + GRID_BASE)


def _compute_box_metrics(tl: dict) -> list[dict]:
    """Compute `{fresh, rendered, visible, trim_in, norm_trim_out, start, end}` per box index."""
    raw_boxes = tl.get("boxes")
    boxes = [b if _is_record(b) else {} for b in (raw_boxes if isinstance(raw_boxes, list) else [])]
    tracks_enabled = isinstance(tl.get("tracks"), list)
    n = len(boxes)
    metrics: list[dict | None] = [None] * n

    def _raw_len(box: dict) -> int:
        if isinstance(box.get("frames"), (int, float)) and not isinstance(box.get("frames"), bool) and math.isfinite(box["frames"]):
            return _round_half_up(float(box["frames"]))
        if isinstance(box.get("seconds"), (int, float)) and not isinstance(box.get("seconds"), bool) and math.isfinite(box["seconds"]):
            return _round_half_up(float(box["seconds"]) * FPS)
        return 0

    def _build_one(idx: int, fresh: bool, start_pos: int) -> dict:
        box = boxes[idx]
        freeze = box.get("freeze")
        if _is_record(freeze) and type(freeze.get("frames")) is int and freeze["frames"] > 0:
            rendered = freeze["frames"]
        else:
            rf = _raw_len(box)
            if rf <= 0:
                rendered = 0
            else:
                exact = box.get("exact") is True or box.get("imported") is True
                rendered = _played_frames_value(rf, exact, fresh)
        t_in = box["trim_in"] if type(box.get("trim_in")) is int and box["trim_in"] > 0 else 0
        raw_out = box["trim_out"] if type(box.get("trim_out")) is int and box["trim_out"] > 0 else None
        eff_out = min(rendered, raw_out) if raw_out is not None else rendered
        norm_out = raw_out if (raw_out is not None and raw_out < rendered) else None
        visible = max(0, eff_out - t_in)
        return {
            "fresh": fresh,
            "rendered": rendered,
            "visible": visible,
            "trim_in": t_in,
            "norm_trim_out": norm_out,
            "start": start_pos,
            "end": start_pos + visible,
            "prev_index": None,
        }

    if not tracks_enabled:
        cursor = 0
        for idx, box in enumerate(boxes):
            fresh = bool(box.get("cut")) or idx == 0
            m = _build_one(idx, fresh, cursor)
            m["prev_index"] = idx - 1 if idx > 0 else None
            metrics[idx] = m
            cursor = m["end"]
    else:
        by_track: dict[str, list[int]] = {}
        for idx, box in enumerate(boxes):
            tid = str(box.get("track") or "legacy")
            by_track.setdefault(tid, []).append(idx)
        for indices in by_track.values():
            ordered = sorted(
                indices,
                key=lambda i: (
                    int(boxes[i]["start"]) if type(boxes[i].get("start")) is int else 0,
                    i,
                ),
            )
            placed: list[tuple[int, int]] = []  # (idx, end_frame)
            for i in ordered:
                box = boxes[i]
                st = int(box["start"]) if type(box.get("start")) is int else 0
                prev_idx = next((p_idx for p_idx, p_end in placed if p_end == st), None)
                fresh = bool(box.get("cut")) or prev_idx is None
                m = _build_one(i, fresh, st)
                m["prev_index"] = prev_idx
                metrics[i] = m
                placed.append((i, m["end"]))

    return [m for m in metrics if m is not None]


def _kept_bridges_for_metrics(tl: dict, boxes: list[dict], metrics: list[dict]) -> list[dict]:
    raw_bridges = tl.get("bridges")
    if not isinstance(raw_bridges, list):
        return []
    idx_by_id = {}
    for i, b in enumerate(boxes):
        bid = str(b.get("id") or "")
        if bid and bid not in idx_by_id:
            idx_by_id[bid] = i
    seen: set[str] = set()
    kept: list[dict] = []
    for br in raw_bridges:
        if not _is_record(br):
            continue
        before = br.get("before")
        if not isinstance(before, str) or not before or before in seen:
            continue
        idx = idx_by_id.get(before)
        if idx is None:
            continue
        prev_idx = metrics[idx]["prev_index"]
        if prev_idx is None or not bool(boxes[idx].get("cut")):
            continue
        mode = br.get("mode") or "insert"
        if mode == "replace":
            cur_layers = boxes[idx].get("layers")
            prev_layers = boxes[prev_idx].get("layers")
            if (isinstance(cur_layers, list) and len(cur_layers) > 0) or (
                isinstance(prev_layers, list) and len(prev_layers) > 0
            ):
                continue
        seen.add(before)
        kept.append(br)
    return kept


def _sequence_total_frames(tl: dict, boxes: list[dict], metrics: list[dict]) -> int:
    if not metrics:
        return 0
    if isinstance(tl.get("tracks"), list):
        base = max((m["end"] for m in metrics), default=0)
    else:
        base = sum(m["visible"] for m in metrics)
    inserted = 0
    for br in _kept_bridges_for_metrics(tl, boxes, metrics):
        mode = br.get("mode") or "insert"
        if mode not in ("edit", "replace") and br.get("bypass") is not True:
            frames = br.get("frames")
            if isinstance(frames, (int, float)) and not isinstance(frames, bool):
                inserted += int(frames)
    return base + inserted


def _effective_join(box: dict, fresh: bool) -> str:
    if bool(box.get("cut")) and bool(box.get("new_scene")):
        return "new_scene"
    if bool(box.get("cut")) or fresh:
        return "cut"
    return "continue"


def _effective_prompt(box: dict) -> str:
    spec = box.get("prompt_spec")
    if _is_record(spec):
        try:
            validated = prompt_spec.validate_prompt_spec(spec)
            return prompt_spec.compile_prompt_spec(validated)
        except ValueError:
            pass
    return str(box.get("prompt") or "")


def _changed_prompt_spec_fields(snap_spec: dict | None, cur_spec: dict | None) -> list[str]:
    if snap_spec is None and cur_spec is None:
        return []
    changed: list[str] = []
    if (snap_spec is None) != (cur_spec is None):
        changed.append("structured_mode")
    s_obj = snap_spec if _is_record(snap_spec) else {}
    c_obj = cur_spec if _is_record(cur_spec) else {}
    for key in PROMPT_SPEC_TOP_ORDER:
        s_val = s_obj.get(key)
        c_val = c_obj.get(key)
        if not _canon_eq(s_val, c_val):
            changed.append(key)
    s_shots = [sh for sh in (s_obj.get("shots") or []) if _is_record(sh)] if isinstance(s_obj.get("shots"), list) else []
    c_shots = [sh for sh in (c_obj.get("shots") or []) if _is_record(sh)] if isinstance(c_obj.get("shots"), list) else []
    if len(s_shots) != len(c_shots):
        changed.append("shots.count")
    max_shots = max(len(s_shots), len(c_shots))
    for skey in PROMPT_SPEC_SHOT_ORDER:
        differs = False
        for idx in range(max_shots):
            sv = s_shots[idx].get(skey) if idx < len(s_shots) else None
            cv = c_shots[idx].get(skey) if idx < len(c_shots) else None
            if not _canon_eq(sv, cv):
                differs = True
                break
        if differs:
            changed.append(f"shots.{skey}")
    return changed


def _extract_dialogue_tags(prompt_text: str) -> list[str]:
    return [re.sub(r"\s+", " ", m.group(1)).strip() for m in _DIALOGUE_TAG_RE.finditer(prompt_text or "")]


def _box_cues_for(tl: dict, box_id: str, start_f: int, end_f: int) -> list[dict]:
    dlg = tl.get("dialogue")
    if not _is_record(dlg) or not isinstance(dlg.get("cues"), list):
        return []
    start_s = start_f / FPS
    end_s = end_f / FPS
    matched = []
    for cue in dlg["cues"]:
        if not _is_record(cue):
            continue
        if cue.get("box") == box_id:
            matched.append(cue)
            continue
        c_start = cue.get("start")
        c_end = cue.get("end")
        if (
            isinstance(c_start, (int, float))
            and not isinstance(c_start, bool)
            and isinstance(c_end, (int, float))
            and not isinstance(c_end, bool)
            and c_start < end_s
            and c_end > start_s
        ):
            matched.append(cue)
    return matched


def _strip_patch_transient(patches_list) -> list[dict]:
    if not isinstance(patches_list, list):
        return []
    cleaned = []
    for item in patches_list:
        if not _is_record(item):
            continue
        cp = copy.deepcopy(item)
        cp.pop("active_take", None)
        cleaned.append(cp)
    return cleaned


def _strip_preview_transient(previews_list) -> list[dict]:
    if not isinstance(previews_list, list):
        return []
    cleaned = []
    for item in previews_list:
        if not _is_record(item):
            continue
        cp = copy.deepcopy(item)
        cp.pop("pending", None)
        cp.pop("job", None)
        if cp.get("still_continuity") != "off":
            cp.pop("still_continuity", None)
        cleaned.append(cp)
    return cleaned


def _other_box_changes(snap_box: dict, cur_box: dict) -> list[str]:
    changes: list[str] = []
    if (snap_box.get("seed") or 0) != (cur_box.get("seed") or 0):
        changes.append("seed")
    if (snap_box.get("seed_mode") or "fixed") != (cur_box.get("seed_mode") or "fixed"):
        changes.append("seed_mode")
    if str(snap_box.get("first") or "").strip() != str(cur_box.get("first") or "").strip():
        changes.append("first")
    if str(snap_box.get("last") or "").strip() != str(cur_box.get("last") or "").strip():
        changes.append("last")
    if bool(snap_box.get("exact")) != bool(cur_box.get("exact")):
        changes.append("exact")
    if bool(snap_box.get("imported")) != bool(cur_box.get("imported")):
        changes.append("imported")
    if str(snap_box.get("import_name") or "") != str(cur_box.get("import_name") or ""):
        changes.append("import_name")
    if bool(snap_box.get("flf_refmods")) != bool(cur_box.get("flf_refmods")):
        changes.append("flf_refmods")
    if bool(snap_box.get("loop_to_start")) != bool(cur_box.get("loop_to_start")):
        changes.append("loop_to_start")
    if str(snap_box.get("beat") or "") != str(cur_box.get("beat") or ""):
        changes.append("beat")
    if str(snap_box.get("ending_summary") or "") != str(cur_box.get("ending_summary") or ""):
        changes.append("ending_summary")
    if not _canon_eq(snap_box.get("cast") or {}, cur_box.get("cast") or {}):
        changes.append("cast")
    if not _canon_eq(snap_box.get("schedule") or None, cur_box.get("schedule") or None):
        changes.append("schedule")
    if not _canon_eq(snap_box.get("plate_changes") or [], cur_box.get("plate_changes") or []):
        changes.append("plate_changes")
    if not _canon_eq(
        _strip_preview_transient(snap_box.get("previews")),
        _strip_preview_transient(cur_box.get("previews")),
    ):
        changes.append("previews")
    if not _canon_eq(snap_box.get("scene_map") or None, cur_box.get("scene_map") or None):
        changes.append("scene_map")
    s_join = snap_box.get("join") if _is_record(snap_box.get("join")) else None
    c_join = cur_box.get("join") if _is_record(cur_box.get("join")) else None
    if not _canon_eq(s_join, c_join):
        changes.append("join_note")
    return changes


def _anchored_lis_indices(ranks: list[int]) -> set[int]:
    """Deterministic LIS indices over `ranks` (tie-breaking toward smaller snapshot ranks)."""
    n = len(ranks)
    if n == 0:
        return set()
    dp = [1] * n
    nxt = [-1] * n
    for i in range(n - 1, -1, -1):
        for j in range(i + 1, n):
            if ranks[j] > ranks[i]:
                cand = 1 + dp[j]
                if cand > dp[i] or (
                    cand == dp[i] and nxt[i] != -1 and ranks[j] < ranks[nxt[i]]
                ):
                    dp[i] = cand
                    nxt[i] = j
    best_start = min(range(n), key=lambda i: (-dp[i], ranks[i]))
    anchored: set[int] = set()
    cur = best_start
    while cur != -1:
        anchored.add(cur)
        cur = nxt[cur]
    return anchored


def _match_boxes(cur_boxes: list[dict], snap_boxes: list[dict]) -> tuple[str, dict[int, int], dict[int, int]]:
    """Return `(match_mode, cur_to_snap, snap_to_cur)`."""
    cur_by_id: dict[str, int] = {}
    for idx, box in enumerate(cur_boxes):
        bid = str(box.get("id") or "").strip()
        if bid and bid not in cur_by_id:
            cur_by_id[bid] = idx
    snap_by_id: dict[str, int] = {}
    for idx, box in enumerate(snap_boxes):
        bid = str(box.get("id") or "").strip()
        if bid and bid not in snap_by_id:
            snap_by_id[bid] = idx

    overlap = [bid for bid in cur_by_id if bid in snap_by_id]
    if overlap or not cur_boxes or not snap_boxes:
        cur_to_snap = {cur_by_id[bid]: snap_by_id[bid] for bid in overlap}
        snap_to_cur = {snap_by_id[bid]: cur_by_id[bid] for bid in overlap}
        return "id", cur_to_snap, snap_to_cur

    common = min(len(cur_boxes), len(snap_boxes))
    cur_to_snap = {i: i for i in range(common)}
    snap_to_cur = {i: i for i in range(common)}
    return "index", cur_to_snap, snap_to_cur


def _match_cast_entities(cur_ents: list[dict], snap_ents: list[dict]) -> tuple[str, dict[int, int], dict[int, int]]:
    """Match Cast entities primarily by `id`, falling back to `(kind, lower_name)` when IDs have zero overlap."""
    cur_by_id: dict[str, int] = {}
    for idx, ent in enumerate(cur_ents):
        eid = str(ent.get("id") or "").strip()
        if eid and eid not in cur_by_id:
            cur_by_id[eid] = idx
    snap_by_id: dict[str, int] = {}
    for idx, ent in enumerate(snap_ents):
        eid = str(ent.get("id") or "").strip()
        if eid and eid not in snap_by_id:
            snap_by_id[eid] = idx

    overlap_ids = [eid for eid in cur_by_id if eid in snap_by_id]
    cur_to_snap: dict[int, int] = {}
    snap_to_cur: dict[int, int] = {}
    if overlap_ids or not cur_ents or not snap_ents:
        for eid in overlap_ids:
            ci, si = cur_by_id[eid], snap_by_id[eid]
            cur_to_snap[ci] = si
            snap_to_cur[si] = ci
        return "id", cur_to_snap, snap_to_cur

    snap_by_tag: dict[str, int] = {}
    for si, ent in enumerate(snap_ents):
        tag = f"{str(ent.get('kind') or 'character').lower()}:{str(ent.get('name') or '').strip().lower()}"
        if tag not in snap_by_tag:
            snap_by_tag[tag] = si
    for ci, ent in enumerate(cur_ents):
        tag = f"{str(ent.get('kind') or 'character').lower()}:{str(ent.get('name') or '').strip().lower()}"
        if tag in snap_by_tag and snap_by_tag[tag] not in snap_to_cur:
            si = snap_by_tag[tag]
            cur_to_snap[ci] = si
            snap_to_cur[si] = ci
    return "tag", cur_to_snap, snap_to_cur


def _diff_cast(cur_tl: dict, snap_tl: dict) -> dict:
    cur_bible = cur_tl.get("bible") if _is_record(cur_tl.get("bible")) else {}
    snap_bible = snap_tl.get("bible") if _is_record(snap_tl.get("bible")) else {}
    cur_ents = [e for e in (cur_bible.get("entities") or []) if _is_record(e)] if isinstance(cur_bible.get("entities"), list) else []
    snap_ents = [e for e in (snap_bible.get("entities") or []) if _is_record(e)] if isinstance(snap_bible.get("entities"), list) else []

    _, cur_to_snap, snap_to_cur = _match_cast_entities(cur_ents, snap_ents)

    entities_out: list[dict] = []
    changed_count = 0

    for ci, c_ent in enumerate(cur_ents):
        eid = str(c_ent.get("id") or f"e{ci + 1}")
        name = str(c_ent.get("name") or eid)
        kind = str(c_ent.get("kind") or "character")
        if ci not in cur_to_snap:
            changed_count += 1
            entities_out.append({
                "entity_id": eid,
                "snapshot_entity_id": None,
                "name": name,
                "kind": kind,
                "status": "added",
                "changed_fields": [],
                "before_summary": "",
                "after_summary": _snippet(str(c_ent.get("description") or "")),
            })
            continue
        si = cur_to_snap[ci]
        s_ent = snap_ents[si]
        s_eid = str(s_ent.get("id") or eid)
        changed_fields: list[str] = []
        for field in ("name", "kind", "description", "pictures", "looks", "pins", "voice", "voice_clip", "aliases"):
            if not _canon_eq(s_ent.get(field), c_ent.get(field)):
                changed_fields.append(field)
        status = "modified" if changed_fields else "unchanged"
        if status == "modified":
            changed_count += 1
        entities_out.append({
            "entity_id": eid,
            "snapshot_entity_id": s_eid,
            "name": name,
            "kind": kind,
            "status": status,
            "changed_fields": changed_fields,
            "before_summary": _snippet(str(s_ent.get("description") or "")),
            "after_summary": _snippet(str(c_ent.get("description") or "")),
        })

    for si, s_ent in enumerate(snap_ents):
        if si in snap_to_cur:
            continue
        s_eid = str(s_ent.get("id") or f"e{si + 1}")
        changed_count += 1
        entities_out.append({
            "entity_id": s_eid,
            "snapshot_entity_id": s_eid,
            "name": str(s_ent.get("name") or s_eid),
            "kind": str(s_ent.get("kind") or "character"),
            "status": "removed",
            "changed_fields": [],
            "before_summary": _snippet(str(s_ent.get("description") or "")),
            "after_summary": "",
        })

    cur_style = str((cur_bible.get("style") or {}).get("look") or "") if _is_record(cur_bible.get("style")) else ""
    snap_style = str((snap_bible.get("style") or {}).get("look") or "") if _is_record(snap_bible.get("style")) else ""
    style_changed = cur_style != snap_style
    if style_changed:
        changed_count += 1

    return {
        "entities": entities_out,
        "style_changed": style_changed,
        "before_style": _snippet(snap_style),
        "after_style": _snippet(cur_style),
        "total_changes": changed_count,
    }


def _diff_story(cur_tl: dict, snap_tl: dict) -> dict:
    cur_story = cur_tl.get("story") if _is_record(cur_tl.get("story")) else {}
    snap_story = snap_tl.get("story") if _is_record(snap_tl.get("story")) else {}
    fields_out: list[dict] = []
    changed_count = 0

    cur_shared = str(cur_tl.get("prompt") or "")
    snap_shared = str(snap_tl.get("prompt") or "")
    shared_changed = cur_shared != snap_shared
    if shared_changed:
        changed_count += 1
    fields_out.append({
        "field": "shared_prompt",
        "label": "Shared prompt",
        "changed": shared_changed,
        "before": _snippet(snap_shared),
        "after": _snippet(cur_shared),
    })

    for key, label in STORY_DIFF_FIELDS:
        c_val = str(cur_story.get(key) or "")
        s_val = str(snap_story.get(key) or "")
        differs = c_val != s_val
        if differs:
            changed_count += 1
        fields_out.append({
            "field": key,
            "label": label,
            "changed": differs,
            "before": _snippet(s_val),
            "after": _snippet(c_val),
        })

    return {
        "fields": fields_out,
        "total_changes": changed_count,
    }


def _diff_bridges(cur_bridges: list[dict], snap_bridges: list[dict]) -> dict:
    cur_by_before = {str(b["before"]): b for b in cur_bridges if _is_record(b) and isinstance(b.get("before"), str)}
    snap_by_before = {str(b["before"]): b for b in snap_bridges if _is_record(b) and isinstance(b.get("before"), str)}
    ordered_keys = list(dict.fromkeys([*cur_by_before.keys(), *snap_by_before.keys()]))
    items: list[dict] = []
    changed_count = 0
    for key in ordered_keys:
        cb = cur_by_before.get(key)
        sb = snap_by_before.get(key)
        if cb is not None and sb is None:
            changed_count += 1
            items.append({"before": key, "status": "added", "changed_fields": []})
        elif sb is not None and cb is None:
            changed_count += 1
            items.append({"before": key, "status": "removed", "changed_fields": []})
        else:
            assert cb is not None and sb is not None
            fields = [
                f
                for f in ("mode", "frames", "left", "right", "prompt", "camera", "seam_mode", "audio_mode", "bypass", "seed")
                if not _canon_eq(sb.get(f), cb.get(f))
            ]
            status = "modified" if fields else "unchanged"
            if status == "modified":
                changed_count += 1
            items.append({"before": key, "status": status, "changed_fields": fields})
    return {"items": items, "total_changes": changed_count}


def _diff_audio_tracks(cur_tl: dict, snap_tl: dict) -> dict:
    cur_list = [a for a in (cur_tl.get("audio_clips") or []) if _is_record(a) and isinstance(a.get("slot"), str)]
    snap_list = [a for a in (snap_tl.get("audio_clips") or []) if _is_record(a) and isinstance(a.get("slot"), str)]
    cur_by_slot = {str(a["slot"]): a for a in cur_list}
    snap_by_slot = {str(a["slot"]): a for a in snap_list}
    slots = list(dict.fromkeys([*cur_by_slot.keys(), *snap_by_slot.keys()]))
    items: list[dict] = []
    changed_count = 0
    for slot in slots:
        ca = cur_by_slot.get(slot)
        sa = snap_by_slot.get(slot)
        if ca is not None and sa is None:
            changed_count += 1
            items.append({"slot": slot, "status": "added", "changed_fields": []})
        elif sa is not None and ca is None:
            changed_count += 1
            items.append({"slot": slot, "status": "removed", "changed_fields": []})
        else:
            assert ca is not None and sa is not None
            fields = [
                f
                for f in ("file", "start", "source_start", "duration", "layer", "in_full_video", "locked", "box_windows", "description")
                if not _canon_eq(sa.get(f), ca.get(f))
            ]
            status = "modified" if fields else "unchanged"
            if status == "modified":
                changed_count += 1
            items.append({"slot": slot, "status": status, "changed_fields": fields})
    return {"items": items, "total_changes": changed_count}


def diff_timelines(
    current_timeline,
    snapshot_timeline,
    *,
    current_active_takes: dict | None = None,
    snapshot_active_takes: dict | None = None,
) -> dict:
    """Compute a complete, JSON-serializable structural diff between `current_timeline` and `snapshot_timeline`."""
    cur_tl = _coerce_timeline_dict(current_timeline)
    snap_tl = _coerce_timeline_dict(snapshot_timeline)

    cur_boxes = [b if _is_record(b) else {} for b in (cur_tl.get("boxes") if isinstance(cur_tl.get("boxes"), list) else [])]
    snap_boxes = [b if _is_record(b) else {} for b in (snap_tl.get("boxes") if isinstance(snap_tl.get("boxes"), list) else [])]

    cur_metrics = _compute_box_metrics(cur_tl)
    snap_metrics = _compute_box_metrics(snap_tl)

    cur_total_frames = _sequence_total_frames(cur_tl, cur_boxes, cur_metrics)
    snap_total_frames = _sequence_total_frames(snap_tl, snap_boxes, snap_metrics)
    frames_delta_total = cur_total_frames - snap_total_frames

    match_mode, cur_to_snap, snap_to_cur = _match_boxes(cur_boxes, snap_boxes)

    # Reorder detection via deterministic LIS over matched snapshot indices in current order
    matched_cur_indices = [ci for ci in range(len(cur_boxes)) if ci in cur_to_snap]
    matched_snap_ranks = [cur_to_snap[ci] for ci in matched_cur_indices]
    anchored_positions = _anchored_lis_indices(matched_snap_ranks)
    reordered_cur_set = {
        matched_cur_indices[pos]
        for pos in range(len(matched_cur_indices))
        if pos not in anchored_positions
    }

    cur_takes = current_active_takes if _is_record(current_active_takes) else None
    snap_takes = snapshot_active_takes if _is_record(snapshot_active_takes) else None

    def _build_added_clip(ci: int) -> dict:
        c_box = cur_boxes[ci]
        cm = cur_metrics[ci]
        cid = str(c_box.get("id") or f"box{ci + 1}")
        c_prompt = _effective_prompt(c_box)
        c_join = _effective_join(c_box, cm["fresh"])
        return {
            "status": "added",
            "box_id": cid,
            "snapshot_box_id": None,
            "current_index": ci,
            "snapshot_index": None,
            "reordered": False,
            "current_frames": cm["visible"],
            "snapshot_frames": None,
            "frames_delta": cm["visible"],
            "trim_delta": {
                "changed": False,
                "before": {"trim_in": 0, "trim_out": None},
                "after": {"trim_in": cm["trim_in"], "trim_out": cm["norm_trim_out"]},
            },
            "current_join": c_join,
            "snapshot_join": None,
            "join_change": None,
            "memory_change": None,
            "prompt_changed": False,
            "prompt_diff": {
                "before_snippet": "",
                "after_snippet": _snippet(c_prompt),
                "changed_spec_fields": [],
            },
            "dialogue_changed": False,
            "layers_changed": False,
            "patches_changed": False,
            "active_take_changed": False,
            "other_changes": [],
        }

    def _build_removed_clip(si: int) -> dict:
        s_box = snap_boxes[si]
        sm = snap_metrics[si]
        sid = str(s_box.get("id") or f"box{si + 1}")
        s_prompt = _effective_prompt(s_box)
        s_join = _effective_join(s_box, sm["fresh"])
        return {
            "status": "removed",
            "box_id": sid,
            "snapshot_box_id": sid,
            "current_index": None,
            "snapshot_index": si,
            "reordered": False,
            "current_frames": None,
            "snapshot_frames": sm["visible"],
            "frames_delta": -sm["visible"],
            "trim_delta": {
                "changed": False,
                "before": {"trim_in": sm["trim_in"], "trim_out": sm["norm_trim_out"]},
                "after": {"trim_in": 0, "trim_out": None},
            },
            "current_join": None,
            "snapshot_join": s_join,
            "join_change": None,
            "memory_change": None,
            "prompt_changed": False,
            "prompt_diff": {
                "before_snippet": _snippet(s_prompt),
                "after_snippet": "",
                "changed_spec_fields": [],
            },
            "dialogue_changed": False,
            "layers_changed": False,
            "patches_changed": False,
            "active_take_changed": False,
            "other_changes": [],
        }

    def _build_matched_clip(ci: int, si: int) -> dict:
        c_box = cur_boxes[ci]
        s_box = snap_boxes[si]
        cm = cur_metrics[ci]
        sm = snap_metrics[si]
        cid = str(c_box.get("id") or f"box{ci + 1}")
        sid = str(s_box.get("id") or f"box{si + 1}")

        f_delta = cm["visible"] - sm["visible"]
        trim_changed = (cm["trim_in"] != sm["trim_in"]) or (cm["norm_trim_out"] != sm["norm_trim_out"])
        trim_delta = {
            "changed": trim_changed,
            "before": {"trim_in": sm["trim_in"], "trim_out": sm["norm_trim_out"]},
            "after": {"trim_in": cm["trim_in"], "trim_out": cm["norm_trim_out"]},
        }

        c_join = _effective_join(c_box, cm["fresh"])
        s_join = _effective_join(s_box, sm["fresh"])
        join_change = {"before": s_join, "after": c_join} if c_join != s_join else None

        c_mem_mode = str(c_box.get("memory") or "off")
        s_mem_mode = str(s_box.get("memory") or "off")
        c_mems = c_box.get("memories") if isinstance(c_box.get("memories"), list) else []
        s_mems = s_box.get("memories") if isinstance(s_box.get("memories"), list) else []
        pins_changed = not _canon_eq(s_mems, c_mems)
        memory_change = (
            {"before": s_mem_mode, "after": c_mem_mode, "pins_changed": pins_changed}
            if (c_mem_mode != s_mem_mode or pins_changed)
            else None
        )

        c_prompt = _effective_prompt(c_box)
        s_prompt = _effective_prompt(s_box)
        c_spec = c_box.get("prompt_spec") if _is_record(c_box.get("prompt_spec")) else None
        s_spec = s_box.get("prompt_spec") if _is_record(s_box.get("prompt_spec")) else None
        spec_fields = _changed_prompt_spec_fields(s_spec, c_spec)
        prompt_changed = (c_prompt.strip() != s_prompt.strip()) or len(spec_fields) > 0

        c_dlg_mode = str(c_box.get("dialogue") or "cues")
        s_dlg_mode = str(s_box.get("dialogue") or "cues")
        dlg_tags_changed = _extract_dialogue_tags(c_prompt) != _extract_dialogue_tags(s_prompt)
        cues_changed = not _canon_eq(
            _box_cues_for(snap_tl, sid, sm["start"], sm["end"]),
            _box_cues_for(cur_tl, cid, cm["start"], cm["end"]),
        )
        dialogue_changed = (
            (c_dlg_mode != s_dlg_mode)
            or dlg_tags_changed
            or ("shots.dialogue" in spec_fields)
            or cues_changed
        )

        c_layers = [l for l in (c_box.get("layers") or []) if _is_record(l)] if isinstance(c_box.get("layers"), list) else []
        s_layers = [l for l in (s_box.get("layers") or []) if _is_record(l)] if isinstance(s_box.get("layers"), list) else []
        c_switch = c_box.get("switch") if (_is_record(c_box.get("switch")) and c_layers) else None
        s_switch = s_box.get("switch") if (_is_record(s_box.get("switch")) and s_layers) else None
        layers_changed = (not _canon_eq(s_layers, c_layers)) or (not _canon_eq(s_switch, c_switch))

        patches_changed = not _canon_eq(
            _strip_patch_transient(s_box.get("patches")),
            _strip_patch_transient(c_box.get("patches")),
        )

        takes_map_diff = (
            cur_takes is not None
            and snap_takes is not None
            and (cur_takes.get(cid) or None) != (snap_takes.get(sid) or None)
        )
        source_take_diff = (c_box.get("source_take") or None) != (s_box.get("source_take") or None)
        freeze_diff = not _canon_eq(s_box.get("freeze") or None, c_box.get("freeze") or None)
        active_take_changed = bool(takes_map_diff or source_take_diff or freeze_diff)

        other_changes = _other_box_changes(s_box, c_box)
        is_reordered = ci in reordered_cur_set

        is_modified = bool(
            f_delta != 0
            or trim_changed
            or join_change is not None
            or memory_change is not None
            or prompt_changed
            or dialogue_changed
            or layers_changed
            or patches_changed
            or active_take_changed
            or len(other_changes) > 0
        )
        status = "modified" if is_modified else ("reordered" if is_reordered else "unchanged")

        return {
            "status": status,
            "box_id": cid,
            "snapshot_box_id": sid,
            "current_index": ci,
            "snapshot_index": si,
            "reordered": is_reordered,
            "current_frames": cm["visible"],
            "snapshot_frames": sm["visible"],
            "frames_delta": f_delta,
            "trim_delta": trim_delta,
            "current_join": c_join,
            "snapshot_join": s_join,
            "join_change": join_change,
            "memory_change": memory_change,
            "prompt_changed": prompt_changed,
            "prompt_diff": {
                "before_snippet": _snippet(s_prompt),
                "after_snippet": _snippet(c_prompt),
                "changed_spec_fields": spec_fields,
            },
            "dialogue_changed": dialogue_changed,
            "layers_changed": layers_changed,
            "patches_changed": patches_changed,
            "active_take_changed": active_take_changed,
            "other_changes": other_changes,
        }

    # Interleave removed clips immediately after their nearest preceding matched snapshot neighbor
    removed_by_anchor: dict[int, list[int]] = {}
    last_matched_snap = -1
    for si in range(len(snap_boxes)):
        if si in snap_to_cur:
            last_matched_snap = si
        else:
            removed_by_anchor.setdefault(last_matched_snap, []).append(si)

    clips_out: list[dict] = []
    for rem_si in removed_by_anchor.get(-1, []):
        clips_out.append(_build_removed_clip(rem_si))
    for ci in range(len(cur_boxes)):
        if ci in cur_to_snap:
            si = cur_to_snap[ci]
            clips_out.append(_build_matched_clip(ci, si))
            for rem_si in removed_by_anchor.get(si, []):
                clips_out.append(_build_removed_clip(rem_si))
        else:
            clips_out.append(_build_added_clip(ci))

    added_clips = sum(1 for c in clips_out if c["status"] == "added")
    removed_clips = sum(1 for c in clips_out if c["status"] == "removed")
    modified_clips = sum(1 for c in clips_out if c["status"] == "modified")
    reordered_clips = sum(1 for c in clips_out if c["status"] == "reordered")
    unchanged_clips = sum(1 for c in clips_out if c["status"] == "unchanged")

    cast_diff = _diff_cast(cur_tl, snap_tl)
    story_diff = _diff_story(cur_tl, snap_tl)
    bridges_diff = _diff_bridges(
        _kept_bridges_for_metrics(cur_tl, cur_boxes, cur_metrics),
        _kept_bridges_for_metrics(snap_tl, snap_boxes, snap_metrics),
    )
    audio_diff = _diff_audio_tracks(cur_tl, snap_tl)

    if cur_takes is not None and snap_takes is not None:
        all_take_keys = set(cur_takes.keys()) | set(snap_takes.keys())
        active_take_changes = sum(
            1 for k in all_take_keys if (cur_takes.get(k) or None) != (snap_takes.get(k) or None)
        )
    else:
        active_take_changes = sum(1 for c in clips_out if c["active_take_changed"])

    has_changes = bool(
        added_clips
        or removed_clips
        or modified_clips
        or reordered_clips
        or cast_diff["total_changes"]
        or story_diff["total_changes"]
        or bridges_diff["total_changes"]
        or audio_diff["total_changes"]
        or active_take_changes
    )

    return {
        "match_mode": match_mode,
        "summary": {
            "current_clip_count": len(cur_boxes),
            "snapshot_clip_count": len(snap_boxes),
            "clip_count_delta": len(cur_boxes) - len(snap_boxes),
            "current_total_frames": cur_total_frames,
            "snapshot_total_frames": snap_total_frames,
            "total_frames_delta": frames_delta_total,
            "total_seconds_delta": _round2(frames_delta_total / FPS),
            "added_clips": added_clips,
            "removed_clips": removed_clips,
            "modified_clips": modified_clips,
            "reordered_clips": reordered_clips,
            "unchanged_clips": unchanged_clips,
            "cast_changes": cast_diff["total_changes"],
            "story_changes": story_diff["total_changes"],
            "bridge_changes": bridges_diff["total_changes"],
            "audio_track_changes": audio_diff["total_changes"],
            "active_take_changes": active_take_changes,
            "has_changes": has_changes,
        },
        "clips": clips_out,
        "cast": cast_diff,
        "story": story_diff,
        "bridges": bridges_diff,
        "audio_tracks": audio_diff,
    }


def _collect_all_used_ids(tl: dict) -> set[str]:
    used: set[str] = set()
    for b in tl.get("boxes") or []:
        if not _is_record(b):
            continue
        if isinstance(b.get("id"), str) and b["id"]:
            used.add(b["id"])
        for lyr in b.get("layers") or []:
            if _is_record(lyr) and isinstance(lyr.get("id"), str) and lyr["id"]:
                used.add(lyr["id"])
        for p in b.get("patches") or []:
            if _is_record(p) and isinstance(p.get("id"), str) and p["id"]:
                used.add(p["id"])
    for tr in tl.get("tracks") or []:
        if _is_record(tr) and isinstance(tr.get("id"), str) and tr["id"]:
            used.add(tr["id"])
    for sw in tl.get("overlap_switches") or []:
        if _is_record(sw) and isinstance(sw.get("id"), str) and sw["id"]:
            used.add(sw["id"])
    for mk in tl.get("markers") or []:
        if _is_record(mk) and isinstance(mk.get("id"), str) and mk["id"]:
            used.add(mk["id"])
    return used


def _mint_deterministic_id(prefix: str, base: str, used: set[str]) -> str:
    candidate = base if base and base not in used else ""
    counter = 2
    while not candidate or candidate in used:
        candidate = f"{prefix}{base}_{counter}" if base else f"{prefix}{counter}"
        counter += 1
    used.add(candidate)
    return candidate


def _normalize_selection(selection: dict | None) -> dict:
    sel = selection if _is_record(selection) else {}
    clip_modes: dict[str, str] = {}
    raw_clips = sel.get("clips")
    raw_modes = sel.get("clip_modes") if _is_record(sel.get("clip_modes")) else {}
    if isinstance(raw_clips, list):
        for item in raw_clips:
            if isinstance(item, str) and item.strip():
                bid = item.strip()
                mode = str(raw_modes.get(bid) or "full")
                clip_modes[bid] = mode if mode in ("full", "prompt_only", "settings_only") else "full"
            elif _is_record(item):
                raw_bid = item.get("box_id") if isinstance(item.get("box_id"), str) else item.get("id")
                if isinstance(raw_bid, str) and raw_bid.strip():
                    bid = raw_bid.strip()
                    mode = str(item.get("mode") or raw_modes.get(bid) or "full")
                    clip_modes[bid] = mode if mode in ("full", "prompt_only", "settings_only") else "full"
    elif _is_record(raw_clips):
        for bid, val in raw_clips.items():
            if not val:
                continue
            mode = val if isinstance(val, str) and val in ("full", "prompt_only", "settings_only") else "full"
            clip_modes[str(bid)] = mode

    raw_cast = sel.get("cast")
    cast_all = raw_cast is True
    cast_ids: set[str] = set()
    if isinstance(raw_cast, list):
        cast_ids = {str(x).strip() for x in raw_cast if isinstance(x, str) and str(x).strip()}

    cast_style = bool(sel.get("cast_style")) or cast_all

    raw_story = sel.get("story")
    story_all = raw_story is True
    story_fields: set[str] = set()
    if isinstance(raw_story, list):
        story_fields = {str(x).strip() for x in raw_story if isinstance(x, str) and str(x).strip()}

    raw_bridges = sel.get("bridges")
    bridges_all = raw_bridges is True
    bridge_befores: set[str] = set()
    if isinstance(raw_bridges, list):
        bridge_befores = {str(x).strip() for x in raw_bridges if isinstance(x, str) and str(x).strip()}

    return {
        "clip_modes": clip_modes,
        "cast_all": cast_all,
        "cast_ids": cast_ids,
        "cast_style": cast_style,
        "story_all": story_all,
        "story_fields": story_fields,
        "bridges_all": bridges_all,
        "bridge_befores": bridge_befores,
    }


def _can_continue_from(prev_box: dict, prev_metric: dict, next_box: dict, context_frames: int, max_frames: int) -> bool:
    """Check whether `next_box` (`cut=False`) can legally continue from `prev_box` without breaking H3 invariants."""
    if next_box.get("imported") is True or _is_record(next_box.get("freeze")):
        return False
    prev_layers = prev_box.get("layers")
    if isinstance(prev_layers, list) and len(prev_layers) > 0:
        return False
    # Check dropConflict on prev_box
    if prev_box.get("exact") is True and prev_box.get("imported") is not True:
        offset = GRID_BASE if prev_metric["fresh"] else 0
        raw_f = prev_metric["rendered"]
        gen = GRID * max(1, math.ceil((raw_f - offset) / GRID)) + offset
        dropped = gen - raw_f
        has_trim_out = prev_metric["norm_trim_out"] is not None
        has_patches = isinstance(prev_box.get("patches"), list) and len(prev_box["patches"]) > 0
        if dropped > 0 and not (has_trim_out or has_patches):
            return False
    # Check carryConflict on prev_box
    has_left_trim = prev_metric["trim_in"] > 0
    if (prev_metric["fresh"] or _is_record(prev_box.get("freeze")) or has_left_trim) and prev_metric["visible"] < context_frames:
        return False
    # Check continuing max frames limit
    next_f = int(next_box.get("frames") or 0)
    if next_box.get("imported") is not True and next_f > (max_frames - context_frames):
        return False
    return True


def _force_box_cut(box: dict, max_frames: int) -> None:
    box["cut"] = True
    if box.get("exact") is not True and box.get("imported") is not True and not _is_record(box.get("freeze")):
        raw_f = int(box.get("frames") or 192)
        box["frames"] = _snap_fresh_frames(raw_f, max_frames)
    if _is_record(box.get("join")) and box["join"].get("kind") in ("continue", "transition"):
        note = str(box["join"].get("note") or "").strip()
        if note:
            box["join"] = {"kind": "cut", "note": note}
        else:
            box.pop("join", None)


def _copy_referenced_studio_assets(result: dict, snap_tl: dict) -> None:
    """Copy referenced Studio `pictures` (`image17+`), `voice_clips` (`audio4+`), and `plates` from `snap_tl` when missing."""
    snap_pics = {
        str(p["slot"]): p
        for p in (snap_tl.get("pictures") or [])
        if _is_record(p) and isinstance(p.get("slot"), str)
    }
    snap_voices = {
        str(v["slot"]): v
        for v in (snap_tl.get("voice_clips") or [])
        if _is_record(v) and isinstance(v.get("slot"), str)
    }
    snap_plates = {
        str(p["id"]): p
        for p in (snap_tl.get("plates") or [])
        if _is_record(p) and isinstance(p.get("id"), str)
    }

    cur_pics_list = [p for p in (result.get("pictures") or []) if _is_record(p)] if isinstance(result.get("pictures"), list) else []
    cur_pic_slots = {str(p.get("slot")) for p in cur_pics_list}
    refmod_slots = {str(r.get("slot")) for r in (result.get("refmods") or []) if _is_record(r)}
    audio_clip_slots = {str(a.get("slot")) for a in (result.get("audio_clips") or []) if _is_record(a)}

    cur_voices_list = [v for v in (result.get("voice_clips") or []) if _is_record(v)] if isinstance(result.get("voice_clips"), list) else []
    cur_voice_slots = {str(v.get("slot")) for v in cur_voices_list}

    cur_plates_list = [p for p in (result.get("plates") or []) if _is_record(p)] if isinstance(result.get("plates"), list) else []
    cur_plate_ids = {str(p.get("id")) for p in cur_plates_list}

    needed_images: set[str] = set()
    needed_audios: set[str] = set()
    needed_plates: set[str] = set()

    def _scan_text(txt) -> None:
        if not isinstance(txt, str):
            return
        for m in _MENTION_RE.finditer(txt):
            kind = m.group(1).lower()
            slot = f"{kind}{int(m.group(2))}"
            if kind == "image":
                needed_images.add(slot)
            elif kind == "audio":
                needed_audios.add(slot)

    _scan_text(result.get("prompt"))
    for box in result.get("boxes") or []:
        if not _is_record(box):
            continue
        _scan_text(_effective_prompt(box))
        for key in ("first", "last"):
            val = str(box.get(key) or "").strip()
            if val:
                needed_images.add(val)
        for ch in box.get("plate_changes") or []:
            if _is_record(ch) and isinstance(ch.get("revision"), str) and ch["revision"]:
                needed_plates.add(ch["revision"])
        for lyr in box.get("layers") or []:
            if _is_record(lyr):
                _scan_text(_effective_prompt(lyr))
                for key in ("first", "last"):
                    val = str(lyr.get(key) or "").strip()
                    if val:
                        needed_images.add(val)

    if _is_record(result.get("bible")) and isinstance(result["bible"].get("entities"), list):
        for ent in result["bible"]["entities"]:
            if not _is_record(ent):
                continue
            for pic in ent.get("pictures") or []:
                if isinstance(pic, str):
                    needed_images.add(pic)
            for lk in ent.get("looks") or []:
                if _is_record(lk):
                    for pic in lk.get("pictures") or []:
                        if isinstance(pic, str):
                            needed_images.add(pic)
            vc = ent.get("voice_clip")
            if isinstance(vc, str) and vc:
                needed_audios.add(vc)

    added_pic = False
    for slot in sorted(needed_images):
        if slot in snap_pics and slot not in cur_pic_slots and slot not in refmod_slots:
            cur_pics_list.append(copy.deepcopy(snap_pics[slot]))
            cur_pic_slots.add(slot)
            added_pic = True
    if added_pic or "pictures" in result:
        if cur_pics_list:
            result["pictures"] = cur_pics_list
        else:
            result.pop("pictures", None)

    added_voice = False
    for slot in sorted(needed_audios):
        if slot in snap_voices and slot not in cur_voice_slots and slot not in audio_clip_slots and slot not in refmod_slots:
            cur_voices_list.append(copy.deepcopy(snap_voices[slot]))
            cur_voice_slots.add(slot)
            added_voice = True
    if added_voice or "voice_clips" in result:
        if cur_voices_list:
            result["voice_clips"] = cur_voices_list
        else:
            result.pop("voice_clips", None)

    added_plate = False
    for pid in sorted(needed_plates):
        if pid in snap_plates and pid not in cur_plate_ids:
            cur_plates_list.append(copy.deepcopy(snap_plates[pid]))
            cur_plate_ids.add(pid)
            added_plate = True
    if added_plate or "plates" in result:
        if cur_plates_list:
            result["plates"] = cur_plates_list


def _recompute_requires(tl: dict, boxes: list[dict], metrics: list[dict]) -> list[str]:
    own: set[str] = set()
    if isinstance(tl.get("tracks"), list):
        own.add("timeline-tracks-1")
    audio_clips = [a for a in (tl.get("audio_clips") or []) if _is_record(a)]
    if any("box_windows" in a for a in audio_clips):
        own.add("box-audio-windows-1")
    if any(a.get("through_bridges") is True for a in audio_clips):
        own.add("audio-through-bridges-1")
    dlg = tl.get("dialogue") if _is_record(tl.get("dialogue")) else {}
    if (
        (isinstance(dlg.get("cues"), list) and len(dlg["cues"]) > 0)
        or (isinstance(dlg.get("observed"), list) and len(dlg["observed"]) > 0)
        or any(a.get("locked") is True for a in audio_clips)
    ):
        own.add("dialogue-cues-1")

    kept_br = _kept_bridges_for_metrics(tl, boxes, metrics)
    if any((b.get("mode") or "insert") == "replace" for b in kept_br):
        own.add("replacement-bridges-1")
    if any(
        (b.get("mode") or "insert") != "replace"
        and (
            (b.get("mode") or "insert") in ("flf2va", "edit")
            or bool(b.get("camera"))
            or b.get("seam_mode") is not None
            or b.get("audio_mode") is not None
            or b.get("bypass") is True
        )
        for b in kept_br
    ):
        own.add("join-bridges-1")
    if any(isinstance(b.get("layers"), list) and len(b["layers"]) > 0 for b in boxes):
        own.add("video-layers-1")
    if any(_is_record(b.get("scene_map")) and b["scene_map"].get("on") for b in boxes):
        own.add("scene-maps-1")
    has_markers = isinstance(tl.get("markers"), list) and len(tl["markers"]) > 0
    has_clip_edits = has_markers or any(
        (type(b.get("trim_in")) is int and b["trim_in"] > 0)
        or b.get("trim_out") is not None
        or (isinstance(b.get("source_take"), str) and bool(b["source_take"].strip()))
        or b.get("freeze") is not None
        or (isinstance(b.get("patches"), list) and len(b["patches"]) > 0)
        or (
            isinstance(b.get("crop_x"), (int, float))
            and not isinstance(b.get("crop_x"), bool)
            and math.isfinite(float(b["crop_x"]))
            and abs(float(b["crop_x"])) > 1e-6
        )
        for b in boxes
    )
    if has_clip_edits:
        own.add("clip-edits-1")
    if any(b.get("imported") is True for b in boxes):
        own.add("imported-videos-1")
    if any(
        _is_record(b.get("prompt_spec"))
        or any(_is_record(l.get("prompt_spec")) for l in (b.get("layers") or []) if _is_record(l))
        for b in boxes
    ):
        own.add("structured-prompts-1")

    existing_unknown = [
        r for r in (tl.get("requires") or []) if isinstance(r, str) and r not in KNOWN_REQUIRES
    ]
    return sorted(set(existing_unknown) | own)


def _remap_switch_video_ids(sw: dict | None, id_map: dict[str, str]) -> None:
    if not _is_record(sw) or not id_map:
        return
    if isinstance(sw.get("cuts"), list):
        for cut in sw["cuts"]:
            if _is_record(cut) and isinstance(cut.get("to"), str) and cut["to"] in id_map:
                cut["to"] = id_map[cut["to"]]
    if isinstance(sw.get("sound"), str) and sw["sound"] in id_map:
        sw["sound"] = id_map[sw["sound"]]
    if _is_record(sw.get("align")):
        sw["align"] = {id_map.get(k, k): v for k, v in sw["align"].items()}


def _sanitize_memories_list(
    raw_memories,
    *,
    owner_idx: int,
    owner_start: int,
    tracks_enabled: bool,
    box_index_by_id: dict[str, int],
    metrics: list[dict],
) -> list[dict]:
    if not isinstance(raw_memories, list):
        return []
    valid_mems: list[dict] = []
    for mem in raw_memories:
        if not _is_record(mem) or not isinstance(mem.get("box"), str) or type(mem.get("frame")) is not int or mem["frame"] < 0:
            continue
        if "label" in mem and mem["label"] is not None and not isinstance(mem["label"], str):
            continue
        src_i = box_index_by_id.get(mem["box"])
        if src_i is None:
            continue
        if tracks_enabled:
            if metrics[src_i]["start"] + mem["frame"] >= owner_start:
                continue
        elif src_i >= owner_idx:
            continue
        src_played = metrics[src_i]["rendered"]
        if mem["frame"] >= src_played:
            if src_played <= 0:
                continue
            mem = {**mem, "frame": max(0, src_played - 1)}
        valid_mems.append(mem)
    return valid_mems[:3]


def _sanitize_box_layers_and_switch(
    box: dict,
    *,
    base_f: int,
    idx: int,
    start_f: int,
    tracks_enabled: bool,
    box_index_by_id: dict[str, int],
    metrics: list[dict],
) -> None:
    raw_layers = box.get("layers")
    if not isinstance(raw_layers, list) or len(raw_layers) == 0 or base_f < 2:
        box.pop("layers", None)
        box.pop("switch", None)
        return

    for lyr in raw_layers:
        if "memory" in lyr and lyr["memory"] not in ("off", "scene", "scene_tail", "selected"):
            lyr["memory"] = "scene"
        if "dialogue" in lyr and lyr["dialogue"] not in ("cues", "manual"):
            lyr["dialogue"] = "cues"
        if "memories" in lyr:
            lyr["memories"] = _sanitize_memories_list(
                lyr.get("memories"),
                owner_idx=idx,
                owner_start=start_f,
                tracks_enabled=tracks_enabled,
                box_index_by_id=box_index_by_id,
                metrics=metrics,
            )

    videos = [box["id"], *(lyr["id"] for lyr in raw_layers)]
    valid_set = set(videos)
    sw = box["switch"] if _is_record(box.get("switch")) else {}
    raw_fade = sw.get("fade")
    fade = min(_MAX_LAYER_FADE, max(0, raw_fade)) if type(raw_fade) is int else 6

    raw_cuts: list[dict] = []
    for c in sw.get("cuts") if isinstance(sw.get("cuts"), list) else []:
        if not _is_record(c) or not isinstance(c.get("to"), str) or c["to"] not in valid_set:
            continue
        at_val = c.get("at")
        if isinstance(at_val, bool) or not isinstance(at_val, (int, float)) or not math.isfinite(at_val):
            continue
        raw_cuts.append({"at": _round_half_up(float(at_val)), "to": c["to"]})
    if not raw_cuts:
        step = max(1, base_f // len(videos))
        raw_cuts = [
            {"at": min(base_f - 1, max(1, step * (k + 1))), "to": vid}
            for k, vid in enumerate(videos[1:])
        ]

    def _try_clamp_cuts(cuts_in: list[dict], cand_fade: int) -> list[dict] | None:
        deduped: list[dict] = []
        screen = videos[0]
        for item in cuts_in:
            if item["to"] == screen:
                continue
            deduped.append({"at": item["at"], "to": item["to"]})
            screen = item["to"]
        if not deduped:
            return None
        before = cand_fade // 2
        after = (cand_fade + 1) // 2
        lo = 1 + before
        hi = min(base_f - after, base_f - 1)
        gap = max(cand_fade, 1)
        if lo > hi:
            return None
        for i in range(len(deduped)):
            min_at = (deduped[i - 1]["at"] + gap) if i > 0 else lo
            if deduped[i]["at"] < min_at:
                deduped[i]["at"] = min_at
        for i in range(len(deduped) - 1, -1, -1):
            max_at = (deduped[i + 1]["at"] - gap) if i < len(deduped) - 1 else hi
            if deduped[i]["at"] > max_at:
                deduped[i]["at"] = max_at
        ok = all(
            lo <= c["at"] <= hi and (i == 0 or c["at"] - deduped[i - 1]["at"] >= gap)
            for i, c in enumerate(deduped)
        )
        return deduped if ok else None

    final_cuts: list[dict] | None = None
    final_fade = fade
    for cand_fade in range(fade, -1, -1):
        attempt = _try_clamp_cuts(raw_cuts, cand_fade)
        if attempt is not None:
            final_cuts = attempt
            final_fade = cand_fade
            break
    if final_cuts is None:
        trimmed = list(raw_cuts)
        while len(trimmed) > 1 and final_cuts is None:
            trimmed.pop()
            attempt = _try_clamp_cuts(trimmed, 0)
            if attempt is not None:
                final_cuts = attempt
                final_fade = 0
                break

    if not final_cuts:
        box.pop("layers", None)
        box.pop("switch", None)
        return

    shown = {videos[0], *(c["to"] for c in final_cuts)}
    kept_layers = [lyr for lyr in raw_layers if lyr["id"] in shown]
    if not kept_layers:
        box.pop("layers", None)
        box.pop("switch", None)
        return
    box["layers"] = kept_layers
    valid_set = {box["id"], *(lyr["id"] for lyr in kept_layers)}

    sound = sw.get("sound", "screen")
    if not isinstance(sound, str) or (sound != "screen" and sound not in valid_set):
        sound = "screen"
    clean_sw: dict = {"cuts": final_cuts, "fade": final_fade, "sound": sound}

    if _is_record(sw.get("align")):
        clean_align: dict[str, dict] = {}
        for vid, shift in sw["align"].items():
            if vid not in valid_set or not _is_record(shift):
                continue
            if all(
                not isinstance(shift.get(k), bool)
                and isinstance(shift.get(k), (int, float))
                and math.isfinite(shift[k])
                for k in ("x", "y", "scale")
            ) and shift["scale"] > 0:
                clean_align[vid] = {"x": shift["x"], "y": shift["y"], "scale": shift["scale"]}
        if clean_align:
            clean_sw["align"] = clean_align
    box["switch"] = clean_sw


def _sanitize_timeline_invariants(result: dict, *, context_frames: int = DEFAULT_CONTEXT_FRAMES) -> None:
    """Enforce all H3 Timeline invariants after cherry-picking so `rules.parse` is guaranteed to succeed."""
    result["version"] = 1
    if not isinstance(result.get("prompt"), str):
        result["prompt"] = ""

    max_frames = result["max_frames"] if type(result.get("max_frames")) is int else 362
    tracks_enabled = isinstance(result.get("tracks"), list)
    video_tracks = [
        tr["id"]
        for tr in (result.get("tracks") or [])
        if _is_record(tr) and tr.get("type") == "video" and isinstance(tr.get("id"), str)
    ]
    primary_video_track = video_tracks[0] if video_tracks else None
    valid_video_tracks = set(video_tracks)

    boxes = [b for b in (result.get("boxes") or []) if _is_record(b)]
    result["boxes"] = boxes

    # 1. Ensure unique IDs across boxes, layers, patches, tracks, switches, markers
    #    Reserve all box IDs first (matching layers.validate) so a cherry-picked layer/patch ID
    #    never steals a later box's stable ID.
    seen_ids: set[str] = set()
    for group_key in ("tracks", "overlap_switches", "markers"):
        for item in result.get(group_key) or []:
            if _is_record(item) and isinstance(item.get("id"), str) and item["id"]:
                seen_ids.add(item["id"])

    box_video_id_maps: list[dict[str, str]] = []
    for idx, box in enumerate(boxes):
        video_id_map: dict[str, str] = {}
        raw_bid = str(box.get("id") or f"box{idx + 1}").strip() or f"box{idx + 1}"
        if raw_bid in seen_ids:
            bid = _mint_deterministic_id("", raw_bid, seen_ids)
            video_id_map[raw_bid] = bid
        else:
            bid = raw_bid
            seen_ids.add(bid)
        box["id"] = bid
        box_video_id_maps.append(video_id_map)
        if box.get("seed") is None or isinstance(box.get("seed"), bool) or not isinstance(box.get("seed"), int):
            box["seed"] = zlib.crc32(bid.encode("utf-8"))
        if _is_record(box.get("prompt_spec")):
            validated_spec = prompt_spec.validate_prompt_spec(box["prompt_spec"])
            box["prompt_spec"] = validated_spec
            box["prompt"] = prompt_spec.compile_prompt_spec(validated_spec)
        elif not isinstance(box.get("prompt"), str):
            box["prompt"] = ""

        # Track placement hygiene
        if tracks_enabled and primary_video_track is not None:
            if box.get("track") not in valid_video_tracks:
                box["track"] = primary_video_track
            if type(box.get("start")) is not int or box["start"] < 0:
                box["start"] = 0
        else:
            box.pop("track", None)
            box.pop("start", None)

    for idx, box in enumerate(boxes):
        bid = box["id"]
        video_id_map = box_video_id_maps[idx]
        # Layer & patch ID uniqueness
        if isinstance(box.get("layers"), list):
            clean_layers = []
            for raw_lyr in box["layers"][:_MAX_LAYERS]:
                if not _is_record(raw_lyr):
                    continue
                lyr = {k: copy.deepcopy(v) for k, v in raw_lyr.items() if k in _LAYER_ALLOWED_KEYS}
                raw_lid = str(lyr.get("id") or f"{bid}_v2").strip() or f"{bid}_v2"
                if raw_lid in seen_ids:
                    lid = _mint_deterministic_id("", raw_lid, seen_ids)
                    video_id_map[raw_lid] = lid
                else:
                    lid = raw_lid
                    seen_ids.add(lid)
                lyr["id"] = lid
                if lyr.get("seed") is None or isinstance(lyr.get("seed"), bool) or not isinstance(lyr.get("seed"), int):
                    lyr["seed"] = zlib.crc32(lid.encode("utf-8"))
                if _is_record(lyr.get("prompt_spec")):
                    lspec = prompt_spec.validate_prompt_spec(lyr["prompt_spec"])
                    lyr["prompt_spec"] = lspec
                    lyr["prompt"] = prompt_spec.compile_prompt_spec(lspec)
                elif "prompt" in lyr and not isinstance(lyr["prompt"], str):
                    lyr["prompt"] = ""
                clean_layers.append(lyr)
            if clean_layers:
                box["layers"] = clean_layers
                if _is_record(box.get("switch")) and video_id_map:
                    _remap_switch_video_ids(box["switch"], video_id_map)
            else:
                box.pop("layers", None)
                box.pop("switch", None)
        else:
            box.pop("layers", None)
            box.pop("switch", None)

        if isinstance(box.get("patches"), list):
            clean_patches = []
            for p in box["patches"]:
                if not _is_record(p):
                    continue
                p.pop("active_take", None)
                pid = str(p.get("id") or f"p_{bid}").strip() or f"p_{bid}"
                if pid in seen_ids:
                    pid = _mint_deterministic_id("", pid, seen_ids)
                else:
                    seen_ids.add(pid)
                p["id"] = pid
                clean_patches.append(p)
            if clean_patches:
                box["patches"] = clean_patches
            else:
                box.pop("patches", None)

    # 2. Resolve Track Mode overlaps if tracks are enabled
    if tracks_enabled:
        metrics = _compute_box_metrics(result)
        for tid in video_tracks:
            t_indices = [i for i, b in enumerate(boxes) if b.get("track") == tid]
            t_indices.sort(key=lambda i: (int(boxes[i].get("start") or 0), i))
            cursor = 0
            for i in t_indices:
                st = int(boxes[i].get("start") or 0)
                if st < cursor:
                    boxes[i]["start"] = cursor
                    st = cursor
                cursor = st + metrics[i]["visible"]

    # 3. Validate continuation / cut / frame grid / trim invariants across the sequence
    metrics = _compute_box_metrics(result)
    for idx, box in enumerate(boxes):
        m = metrics[idx]
        prev_idx = m["prev_index"]
        if not bool(box.get("cut")):
            if prev_idx is None:
                if tracks_enabled:
                    _force_box_cut(box, max_frames)
                else:
                    # Linear clip 0 is inherently fresh: snap its frames onto the fresh grid if non-exact
                    if box.get("exact") is not True and box.get("imported") is not True and not _is_record(box.get("freeze")):
                        box["frames"] = _played_frames_value(max(MIN_FRESH_FRAMES, int(box.get("frames") or 192)), False, True)
            elif not _can_continue_from(boxes[prev_idx], metrics[prev_idx], box, context_frames, max_frames):
                _force_box_cut(box, max_frames)
            else:
                # Continuing clip: ensure non-exact frames snap to 17k continuing grid
                if box.get("exact") is not True and box.get("imported") is not True and not _is_record(box.get("freeze")):
                    box["frames"] = _played_frames_value(max(GRID, int(box.get("frames") or 153)), False, False)
        else:
            if box.get("exact") is not True and box.get("imported") is not True and not _is_record(box.get("freeze")):
                box["frames"] = _played_frames_value(max(MIN_FRESH_FRAMES, int(box.get("frames") or 192)), False, True)

        if not bool(box.get("cut")) and box.get("new_scene"):
            box.pop("new_scene", None)

    # Recompute metrics after any cut/frame adjustments and re-resolve track overlaps if any clip grew
    metrics = _compute_box_metrics(result)
    if tracks_enabled:
        for tid in video_tracks:
            t_indices = [i for i, b in enumerate(boxes) if b.get("track") == tid]
            t_indices.sort(key=lambda i: (int(boxes[i].get("start") or 0), i))
            cursor = 0
            for i in t_indices:
                st = int(boxes[i].get("start") or 0)
                if st < cursor:
                    boxes[i]["start"] = cursor
                    st = cursor
                cursor = st + metrics[i]["visible"]
        metrics = _compute_box_metrics(result)

    # Trim, patch, memory, plate_change, and loop_to_start bounds hygiene
    box_index_by_id = {b["id"]: i for i, b in enumerate(boxes)}
    plates_by_id = {
        str(p["id"]): p
        for p in (result.get("plates") or [])
        if _is_record(p) and isinstance(p.get("id"), str) and p.get("image")
    }
    last_idx = len(boxes) - 1
    if tracks_enabled and boxes:
        max_end = max(m["end"] for m in metrics)
        at_end = [i for i, m in enumerate(metrics) if m["end"] == max_end]
        last_idx = at_end[-1] if at_end else len(boxes) - 1

    for idx, box in enumerate(boxes):
        m = metrics[idx]
        base_f = max(1, m["rendered"])
        if type(box.get("trim_in")) is int:
            if box["trim_in"] <= 0 or box["trim_in"] >= base_f:
                box.pop("trim_in", None)
        t_in = box.get("trim_in", 0)
        if type(box.get("trim_out")) is int:
            if box["trim_out"] <= t_in or box["trim_out"] >= base_f:
                box.pop("trim_out", None)

        if isinstance(box.get("patches"), list):
            kept_p = [
                p
                for p in box["patches"]
                if type(p.get("in_frame")) is int
                and type(p.get("out_frame")) is int
                and 0 <= p["in_frame"] < p["out_frame"] <= base_f
            ]
            if kept_p:
                box["patches"] = kept_p
            else:
                box.pop("patches", None)

        if isinstance(box.get("memories"), list):
            box["memories"] = _sanitize_memories_list(
                box["memories"],
                owner_idx=idx,
                owner_start=m["start"],
                tracks_enabled=tracks_enabled,
                box_index_by_id=box_index_by_id,
                metrics=metrics,
            )

        _sanitize_box_layers_and_switch(
            box,
            base_f=base_f,
            idx=idx,
            start_f=m["start"],
            tracks_enabled=tracks_enabled,
            box_index_by_id=box_index_by_id,
            metrics=metrics,
        )

        if isinstance(box.get("plate_changes"), list):
            max_local = max(0, base_f - (1 if m["fresh"] else 0))
            valid_pc = []
            seen_pc: set[tuple[str, int]] = set()
            for ch in box["plate_changes"]:
                if not _is_record(ch) or type(ch.get("frame")) is not int or not (0 <= ch["frame"] <= max_local):
                    continue
                slot = str(ch.get("slot") or "").strip()
                rev = str(ch.get("revision") or "")
                if not slot or (slot, ch["frame"]) in seen_pc:
                    continue
                if rev and (rev not in plates_by_id or plates_by_id[rev].get("slot") != slot):
                    continue
                seen_pc.add((slot, ch["frame"]))
                valid_pc.append(ch)
            if valid_pc:
                box["plate_changes"] = valid_pc
            else:
                box.pop("plate_changes", None)

        if box.get("loop_to_start") is True:
            has_layers = isinstance(box.get("layers"), list) and len(box["layers"]) > 0
            if idx != last_idx or box.get("imported") is True or _is_record(box.get("freeze")) or has_layers:
                box.pop("loop_to_start", None)
        elif "loop_to_start" in box:
            box.pop("loop_to_start", None)

    # 4. Bible / Cast & Box schedule/cast reference hygiene
    held_voice_slots = {
        str(v.get("slot"))
        for v in (result.get("voice_clips") or [])
        if _is_record(v) and isinstance(v.get("slot"), str)
    }
    valid_entity_ids: set[str] = set()
    if _is_record(result.get("bible")):
        bible = result["bible"]
        raw_ents = bible.get("entities") if isinstance(bible.get("entities"), list) else []
        clean_ents: list[dict] = []
        used_voice_slots: set[str] = set()
        max_ent_num = 0
        for ent in raw_ents:
            if not _is_record(ent):
                continue
            eid = str(ent.get("id") or "").strip()
            m_id = _ENTITY_ID_RE.match(eid)
            if not m_id or eid in valid_entity_ids:
                continue
            num = int(m_id.group(1))
            max_ent_num = max(max_ent_num, num)
            kind = ent.get("kind") if ent.get("kind") in ("character", "place", "prop") else "character"
            name = str(ent.get("name") or "").strip() or f"Entity {num}"
            pics = [p for p in (ent.get("pictures") or []) if _is_picture_slot(p)]
            desc = str(ent.get("description") or "")

            # Deduplicate looks by `from` and ensure valid shapes
            seen_from: set[str] = set()
            clean_looks: list[dict] = []
            for lk in ent.get("looks") if isinstance(ent.get("looks"), list) else []:
                if not _is_record(lk) or not isinstance(lk.get("from"), str) or not lk["from"]:
                    continue
                if lk["from"] in seen_from or lk["from"] not in box_index_by_id:
                    continue
                seen_from.add(lk["from"])
                lk_copy = {
                    "from": lk["from"],
                    "description": str(lk.get("description") or ""),
                }
                if isinstance(lk.get("pictures"), list):
                    lk_copy["pictures"] = [p for p in lk["pictures"] if _is_picture_slot(p)]
                clean_looks.append(lk_copy)

            clean_pins: list[dict] = []
            for pin in ent.get("pins") if isinstance(ent.get("pins"), list) else []:
                if not _is_record(pin) or not isinstance(pin.get("box"), str) or pin["box"] not in box_index_by_id:
                    continue
                if type(pin.get("frame")) is not int or pin["frame"] < 0:
                    continue
                src_played = metrics[box_index_by_id[pin["box"]]]["rendered"]
                if src_played > 0 and pin["frame"] < src_played:
                    clean_pins.append({"box": pin["box"], "frame": pin["frame"]})

            ent_out = copy.deepcopy(ent)
            ent_out["id"] = eid
            ent_out["kind"] = kind
            ent_out["name"] = name
            ent_out["pictures"] = pics
            ent_out["description"] = desc
            ent_out["looks"] = clean_looks
            if clean_pins or "pins" in ent_out:
                ent_out["pins"] = clean_pins
            if "voice" in ent_out and not isinstance(ent_out["voice"], str):
                ent_out.pop("voice", None)
            vc = ent_out.get("voice_clip")
            if vc is not None:
                if (
                    kind != "character"
                    or not _is_voice_slot(vc)
                    or vc in used_voice_slots
                    or vc not in held_voice_slots
                ):
                    ent_out.pop("voice_clip", None)
                else:
                    used_voice_slots.add(vc)

            valid_entity_ids.add(eid)
            clean_ents.append(ent_out)

        bible["entities"] = clean_ents
        prev_next = bible["next"] if type(bible.get("next")) is int and bible["next"] >= 1 else 1
        bible["next"] = max(prev_next, max_ent_num + 1)
        if "style" in bible and not (_is_record(bible["style"]) and isinstance(bible["style"].get("look"), str)):
            bible.pop("style", None)

    for box in boxes:
        if _is_record(box.get("schedule")):
            ents = [
                eid
                for eid in (box["schedule"].get("entities") or [])
                if isinstance(eid, str) and _ENTITY_ID_RE.match(eid) and (not valid_entity_ids or eid in valid_entity_ids)
            ]
            place = box["schedule"].get("place")
            if not (isinstance(place, str) and _ENTITY_ID_RE.match(place) and (not valid_entity_ids or place in valid_entity_ids)):
                place = None
            box["schedule"] = {"entities": ents, "place": place}
        elif "schedule" in box and box["schedule"] is not None:
            box.pop("schedule", None)

        if _is_record(box.get("cast")):
            box["cast"] = {
                str(k): str(v)
                for k, v in box["cast"].items()
                if isinstance(k, str) and isinstance(v, str) and (not valid_entity_ids or v in valid_entity_ids)
            }
        elif "cast" in box and box["cast"] is not None:
            box.pop("cast", None)

    # 5. Filter bridges and prune audio box_windows for any non-existent boxes
    metrics = _compute_box_metrics(result)
    if "bridges" in result:
        kept_br = _kept_bridges_for_metrics(result, boxes, metrics)
        if kept_br:
            result["bridges"] = kept_br
        else:
            result.pop("bridges", None)

    if isinstance(result.get("audio_clips"), list):
        known_box_ids = set(box_index_by_id.keys())
        for clip in result["audio_clips"]:
            if _is_record(clip) and _is_record(clip.get("box_windows")):
                bw = clip["box_windows"]
                if _is_record(bw.get("by_box")):
                    bw["by_box"] = {
                        bid: win
                        for bid, win in bw["by_box"].items()
                        if bid in known_box_ids and _is_record(win)
                    }

    # 6. Clear invalid render_box / render_bridge / render_layer targets
    if result.get("render_box") is not None:
        rb = result["render_box"]
        if type(rb) is not int or not (1 <= rb <= len(boxes)):
            result.pop("render_box", None)
    if result.get("render_bridge") is not None:
        valid_befores = {b["before"] for b in (result.get("bridges") or []) if _is_record(b)}
        if result["render_bridge"] not in valid_befores:
            result.pop("render_bridge", None)
    if result.get("render_layer") is not None:
        valid_lids = {
            lyr["id"]
            for b in boxes
            for lyr in (b.get("layers") or [])
            if _is_record(lyr) and isinstance(lyr.get("id"), str)
        }
        if result["render_layer"] not in valid_lids:
            result.pop("render_layer", None)

    # 7. Recompute `requires` feature tokens
    req = _recompute_requires(result, boxes, metrics)
    if req:
        result["requires"] = req
    else:
        result.pop("requires", None)


def apply_selective_restore(
    current_timeline,
    snapshot_timeline,
    selection: dict | None,
    *,
    context_frames: int = DEFAULT_CONTEXT_FRAMES,
) -> dict:
    """Non-destructively cherry-pick selected clips, prompts/settings, Cast, Story, or bridges from `snapshot_timeline`
    into a deep-cloned `current_timeline`, validating the result through `h3_continuity.timeline.parse`.
    """
    cur_tl = _coerce_timeline_dict(current_timeline)
    snap_tl = _coerce_timeline_dict(snapshot_timeline)
    sel = _normalize_selection(selection)

    result = copy.deepcopy(cur_tl)
    cur_boxes = [b if _is_record(b) else {} for b in (result.get("boxes") if isinstance(result.get("boxes"), list) else [])]
    snap_boxes = [b if _is_record(b) else {} for b in (snap_tl.get("boxes") if isinstance(snap_tl.get("boxes"), list) else [])]
    result["boxes"] = cur_boxes

    _, cur_to_snap, snap_to_cur = _match_boxes(cur_boxes, snap_boxes)

    # Map box_id (current or snapshot) -> (cur_idx | None, snap_idx | None)
    clip_lookup: dict[str, tuple[int | None, int | None]] = {}
    for ci, si in cur_to_snap.items():
        cid = str(cur_boxes[ci].get("id") or f"box{ci + 1}")
        sid = str(snap_boxes[si].get("id") or f"box{si + 1}")
        clip_lookup[cid] = (ci, si)
        clip_lookup.setdefault(sid, (ci, si))
    for si, s_box in enumerate(snap_boxes):
        if si not in snap_to_cur:
            sid = str(s_box.get("id") or f"box{si + 1}")
            clip_lookup.setdefault(sid, (None, si))

    # 1. Apply restorations on matched clips in-place
    restored_cur_indices: set[int] = set()
    for req_id, mode in sel["clip_modes"].items():
        pair = clip_lookup.get(req_id)
        if pair is None or pair[0] is None or pair[1] is None:
            continue
        ci, si = pair
        c_box = cur_boxes[ci]
        s_box = copy.deepcopy(snap_boxes[si])
        keep_id = c_box.get("id") or s_box.get("id") or f"box{ci + 1}"
        keep_track = c_box.get("track")
        keep_start = c_box.get("start")

        if mode == "prompt_only":
            for key in _PROMPT_ONLY_KEYS:
                if key in s_box:
                    c_box[key] = copy.deepcopy(s_box[key])
                else:
                    c_box.pop(key, None)
            if not _is_record(c_box.get("prompt_spec")) and not isinstance(c_box.get("prompt"), str):
                c_box["prompt"] = ""
        elif mode == "settings_only":
            for key in _SETTINGS_ONLY_KEYS:
                if key in s_box:
                    c_box[key] = copy.deepcopy(s_box[key])
                else:
                    c_box.pop(key, None)
        else:
            orig_s_id = str(s_box.get("id") or "").strip()
            s_box["id"] = keep_id
            if orig_s_id and orig_s_id != keep_id and _is_record(s_box.get("switch")):
                _remap_switch_video_ids(s_box["switch"], {orig_s_id: keep_id})
            if "tracks" in result and keep_track is not None:
                s_box["track"] = keep_track
                if type(keep_start) is int:
                    s_box["start"] = keep_start
            cur_boxes[ci] = s_box
        restored_cur_indices.add(ci)

    # 2. Re-insert selected `removed` clips at their original snapshot neighbor position
    removed_to_insert: list[int] = []
    for req_id in sel["clip_modes"]:
        pair = clip_lookup.get(req_id)
        if pair is not None and pair[0] is None and pair[1] is not None:
            removed_to_insert.append(pair[1])
    removed_to_insert = sorted(set(removed_to_insert))

    max_frames = result["max_frames"] if type(result.get("max_frames")) is int else 362
    tracks_enabled = isinstance(result.get("tracks"), list)
    # Track which snapshot indices currently live at which box object in `cur_boxes`
    snap_to_obj: dict[int, dict] = {si: cur_boxes[ci] for ci, si in cur_to_snap.items()}
    inserted_objs: set[int] = set()  # id(obj) in Python

    used_ids = _collect_all_used_ids(result)
    for si in removed_to_insert:
        new_box = copy.deepcopy(snap_boxes[si])
        orig_id = str(new_box.get("id") or f"box{si + 1}").strip() or f"box{si + 1}"
        if orig_id in used_ids:
            minted_id = _mint_deterministic_id("", orig_id, used_ids)
            new_box["id"] = minted_id
            if _is_record(new_box.get("switch")):
                _remap_switch_video_ids(new_box["switch"], {orig_id: minted_id})
        else:
            used_ids.add(orig_id)
            new_box["id"] = orig_id

        # Find nearest preceding snapshot box currently present in cur_boxes
        insert_at: int | None = None
        prev_present_si: int | None = None
        for prev_si in range(si - 1, -1, -1):
            if prev_si in snap_to_obj:
                anchor_obj = snap_to_obj[prev_si]
                insert_at = cur_boxes.index(anchor_obj) + 1
                prev_present_si = prev_si
                break
        if insert_at is None:
            for next_si in range(si + 1, len(snap_boxes)):
                if next_si in snap_to_obj:
                    anchor_obj = snap_to_obj[next_si]
                    insert_at = cur_boxes.index(anchor_obj)
                    break
        if insert_at is None:
            insert_at = len(cur_boxes)

        # If inserting into a continuation run where predecessor is not the original immediate snapshot predecessor,
        # default `new_box` to `cut: True` so frame/carry invariants stay safe.
        if not bool(new_box.get("cut")) and (insert_at == 0 or prev_present_si != si - 1):
            _force_box_cut(new_box, max_frames)

        if tracks_enabled:
            if insert_at > 0 and isinstance(cur_boxes[insert_at - 1].get("track"), str):
                prev_b = cur_boxes[insert_at - 1]
                new_box["track"] = prev_b["track"]
                tmp_metrics = _compute_box_metrics(result)
                new_box["start"] = tmp_metrics[insert_at - 1]["end"]
            elif insert_at < len(cur_boxes) and isinstance(cur_boxes[insert_at].get("track"), str):
                new_box["track"] = cur_boxes[insert_at]["track"]
                new_box["start"] = int(cur_boxes[insert_at].get("start") or 0)

        cur_boxes.insert(insert_at, new_box)
        snap_to_obj[si] = new_box
        inserted_objs.add(id(new_box))

        # Protect the clip immediately after `new_box` if it had `cut: False` (`continue`), unless it originally
        # continued directly from `si` in snapshot AND remains safe to continue.
        after_idx = insert_at + 1
        if after_idx < len(cur_boxes):
            after_box = cur_boxes[after_idx]
            if not bool(after_box.get("cut")):
                originally_continued_si = (
                    (si + 1) in snap_to_obj and snap_to_obj[si + 1] is after_box
                )
                if not originally_continued_si:
                    _force_box_cut(after_box, max_frames)

    # 3. Apply selected Story brief / shared_prompt restorations
    if sel["story_all"] or sel["story_fields"]:
        want_all = sel["story_all"]
        fields = sel["story_fields"]
        if (want_all or "shared_prompt" in fields) and "prompt" in snap_tl:
            result["prompt"] = str(snap_tl.get("prompt") or "")
        snap_story = snap_tl.get("story") if _is_record(snap_tl.get("story")) else None
        if snap_story is not None:
            if want_all and not fields:
                result["story"] = copy.deepcopy(snap_story)
            else:
                cur_story = copy.deepcopy(result["story"]) if _is_record(result.get("story")) else _default_story_meta()
                target_keys = (
                    list(snap_story.keys())
                    if want_all
                    else [k for k in fields if k != "shared_prompt"]
                )
                for k in target_keys:
                    if k in snap_story:
                        cur_story[k] = copy.deepcopy(snap_story[k])
                result["story"] = cur_story
        elif want_all and "story" in result:
            result.pop("story", None)

    # 4. Apply selected Cast (`bible.entities` & `bible.style`) restorations
    if sel["cast_all"] or sel["cast_ids"] or sel["cast_style"]:
        snap_bible = snap_tl.get("bible") if _is_record(snap_tl.get("bible")) else None
        if snap_bible is not None:
            cur_bible = copy.deepcopy(result["bible"]) if _is_record(result.get("bible")) else {"entities": [], "next": 1}
            cur_ents = [e for e in (cur_bible.get("entities") or []) if _is_record(e)]
            snap_ents = [e for e in (snap_bible.get("entities") or []) if _is_record(e)]
            cast_mode, _, cast_snap_to_cur = _match_cast_entities(cur_ents, snap_ents)

            if sel["cast_all"] and not sel["cast_ids"] and cast_mode == "id":
                result["bible"] = copy.deepcopy(snap_bible)
            else:
                used_eids = {str(e.get("id")) for e in cur_ents if isinstance(e.get("id"), str)}
                for si, s_ent in enumerate(snap_ents):
                    s_eid = str(s_ent.get("id") or "").strip()
                    matched_ci = cast_snap_to_cur.get(si)
                    c_eid = str(cur_ents[matched_ci].get("id") or "").strip() if matched_ci is not None else ""
                    if not (sel["cast_all"] or s_eid in sel["cast_ids"] or (c_eid and c_eid in sel["cast_ids"])):
                        continue
                    clone_ent = copy.deepcopy(s_ent)
                    if matched_ci is not None:
                        keep_eid = c_eid if _ENTITY_ID_RE.match(c_eid) else s_eid
                        if not _ENTITY_ID_RE.match(keep_eid):
                            n_num = 1
                            while f"e{n_num}" in used_eids:
                                n_num += 1
                            keep_eid = f"e{n_num}"
                        used_eids.add(keep_eid)
                        clone_ent["id"] = keep_eid
                        cur_ents[matched_ci] = clone_ent
                    else:
                        target_eid = s_eid
                        if not _ENTITY_ID_RE.match(target_eid) or target_eid in used_eids:
                            n_num = 1
                            while f"e{n_num}" in used_eids:
                                n_num += 1
                            target_eid = f"e{n_num}"
                        used_eids.add(target_eid)
                        clone_ent["id"] = target_eid
                        cur_ents.append(clone_ent)
                cur_bible["entities"] = cur_ents
                if sel["cast_style"]:
                    if _is_record(snap_bible.get("style")):
                        cur_bible["style"] = copy.deepcopy(snap_bible["style"])
                    else:
                        cur_bible.pop("style", None)
                result["bible"] = cur_bible

    # 5. Apply selected Bridge restorations
    if sel["bridges_all"] or sel["bridge_befores"]:
        snap_bridges = [b for b in (snap_tl.get("bridges") or []) if _is_record(b) and isinstance(b.get("before"), str)]
        if sel["bridges_all"] and not sel["bridge_befores"]:
            result["bridges"] = copy.deepcopy(snap_bridges)
        else:
            cur_bridges = [b for b in (result.get("bridges") or []) if _is_record(b) and isinstance(b.get("before"), str)]
            by_before = {str(b["before"]): b for b in cur_bridges}
            snap_by_before = {str(b["before"]): b for b in snap_bridges}
            for target_before in sel["bridge_befores"]:
                if target_before in snap_by_before:
                    by_before[target_before] = copy.deepcopy(snap_by_before[target_before])
            box_order = {b.get("id"): idx for idx, b in enumerate(cur_boxes)}
            result["bridges"] = sorted(
                by_before.values(),
                key=lambda b: box_order.get(b.get("before"), 10**9),
            )

    # 6. Copy any missing Studio pictures / voice_clips / plates referenced by restored items, then sanitize & validate
    _copy_referenced_studio_assets(result, snap_tl)
    _sanitize_timeline_invariants(result, context_frames=context_frames)

    # Hard validation gate: run full `h3_continuity.timeline.parse` when host runtime deps (numpy) are present,
    # and always enforce stdlib structural/feature validation in pure-stdlib environments (e.g. Node CI parity tests).
    if not _is_record(result) or result.get("version") != 1 or not isinstance(result.get("boxes"), list):
        raise ValueError("H3 Timeline: invalid restored timeline structure.")
    unknown_req = [r for r in (result.get("requires") or []) if r not in KNOWN_REQUIRES]
    if unknown_req:
        raise ValueError(f"H3 Timeline: unsupported required features ({', '.join(unknown_req)}).")
    try:
        from . import timeline as rules
        rules.parse(json.dumps(result, ensure_ascii=False))
    except ModuleNotFoundError as exc:
        missing_root = (exc.name or "").split(".", 1)[0]
        if missing_root not in ("numpy", "torch", "av", "PIL", "safetensors", "folder_paths", "comfy", "comfy_api"):
            raise
    return result
