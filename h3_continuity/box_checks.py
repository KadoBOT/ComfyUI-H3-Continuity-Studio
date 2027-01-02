"""The continuity check's results, by box, in the sequence folder's checks.json. A result is for the render it was
made for: the manifest entry's layout key and render time."""

import datetime
import json
import os
import threading
from collections import OrderedDict

from . import atomic_io

FILE = "checks.json"
VERSION = 1

_FILE_LOCK = threading.Lock()
_OVERLAP_CACHE = OrderedDict()
_OVERLAP_CACHE_LOCK = threading.Lock()
_OVERLAP_CACHE_MAX = 1024


def _overlap_cache_get(key):
    with _OVERLAP_CACHE_LOCK:
        value = _OVERLAP_CACHE.get(key)
        if value is not None:
            _OVERLAP_CACHE.move_to_end(key)
        return value


def _overlap_cache_put(key, value):
    with _OVERLAP_CACHE_LOCK:
        _OVERLAP_CACHE[key] = value
        _OVERLAP_CACHE.move_to_end(key)
        if len(_OVERLAP_CACHE) > _OVERLAP_CACHE_MAX:
            _OVERLAP_CACHE.popitem(last=False)


def clear_overlap_cache():
    with _OVERLAP_CACHE_LOCK:
        _OVERLAP_CACHE.clear()


def _load_doc(folder):
    """Full checks.json document dict with normalized `boxes`, or a fresh skeleton when missing/unreadable."""
    try:
        with open(os.path.join(folder, FILE), encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        data = {}
    if not isinstance(data, dict):
        data = {}
    raw_boxes = data.get("boxes")
    boxes = ({box_id: rec for box_id, rec in raw_boxes.items() if isinstance(rec, dict)}
             if isinstance(raw_boxes, dict) else {})
    doc = {key: value for key, value in data.items() if key not in ("version", "boxes")}
    doc["version"] = VERSION
    doc["boxes"] = boxes
    return doc


def load(folder):
    """The results by box id; {} for a missing or unreadable file."""
    return _load_doc(folder)["boxes"]


def load_exports(folder):
    """Top-level post-export verification summaries by export kind; {} when absent."""
    exports = _load_doc(folder).get("exports")
    return dict(exports) if isinstance(exports, dict) else {}


def save(folder, box_id, record):
    """Saves box `box_id`'s result, keeping the others' and any export summaries."""
    path = os.path.join(folder, FILE)
    with _FILE_LOCK:
        doc = _load_doc(folder)
        doc["boxes"][box_id] = record
        atomic_io.atomic_write_json(path, doc, indent=1, ensure_ascii=False,
                                    prefix=".box_checks_", suffix=".tmp")


def _verified_export_kinds(export_seam):
    """Set of raw issue kinds that `export_seam` actually verified on the stitched export."""
    verified = set()
    if not isinstance(export_seam, dict) or export_seam.get("status") not in ("ok", "partial"):
        return verified
    vj = export_seam.get("video_join")
    if isinstance(vj, dict) and vj.get("status") == "ok":
        if export_seam.get("adjacent_luma_step") is not None:
            verified.add("exposure_jump")
        if isinstance(export_seam.get("chroma_step"), dict):
            verified.add("chroma_shift")
        if isinstance(export_seam.get("seam_freeze"), dict):
            verified.add("seam_freeze")
        if isinstance(export_seam.get("speed_ratio"), dict):
            verified.add("speed_ratio")
        verified.add("contrast_flash")
    aj = export_seam.get("audio_join")
    if isinstance(aj, dict) and aj.get("status") in ("ok", "partial"):
        if aj.get("rms_step_db") is not None:
            verified.add("audio_loudness")
        if aj.get("sample_jump") is not None:
            verified.add("audio_click")
    return verified


def reconcile_continuity(continuity, export_seam):
    """Merge `export_seam` into a box's `continuity` dict, resolving raw warnings cleared by export blending.

    Preserves all legacy keys and raw metrics while computing `export.resolved_raw_warnings` and
    effective active `warnings`.
    """
    merged = dict(continuity) if isinstance(continuity, dict) else {}
    if not isinstance(export_seam, dict):
        return merged

    raw = merged.get("raw") if isinstance(merged.get("raw"), dict) else None
    raw_issues = list(raw.get("issues") or []) if raw else []
    export_issues = list(export_seam.get("issues") or [])
    export_warnings = [w for w in (export_seam.get("warnings") or []) if isinstance(w, str) and w.strip()]
    verified_kinds = _verified_export_kinds(export_seam)
    export_issue_kinds = {
        item.get("kind") for item in export_issues
        if isinstance(item, dict) and item.get("kind")
    }

    resolved_raw = []
    unresolved_raw = []
    if raw_issues:
        for item in raw_issues:
            if not isinstance(item, dict):
                continue
            msg = str(item.get("message") or "").strip()
            if not msg:
                continue
            kind = item.get("kind")
            if kind and kind in verified_kinds:
                if kind not in export_issue_kinds:
                    resolved_raw.append(msg)
                # If kind IS in export_issue_kinds, export_warnings carries the active export-stage warning.
            else:
                unresolved_raw.append(msg)
    elif raw and isinstance(raw.get("warnings"), list):
        unresolved_raw = [w for w in raw["warnings"] if isinstance(w, str) and w.strip()]

    active_warnings = []
    seen = set()
    for msg in (*unresolved_raw, *export_warnings):
        if msg not in seen:
            seen.add(msg)
            active_warnings.append(msg)

    export_payload = dict(export_seam)
    export_payload["resolved_raw_warnings"] = resolved_raw
    merged["export"] = export_payload
    if export_seam.get("previous_box") and not merged.get("previous_box"):
        merged["previous_box"] = export_seam["previous_box"]
    merged["stage"] = "export" if export_seam.get("status") in ("ok", "partial") else merged.get("stage", "raw")
    merged["warnings"] = active_warnings
    return merged


def save_export_verification(folder, seam_results, *, entries_by_box=None, export_meta=None):
    """Persist post-export seam verification results into `checks.json`, merging with existing box checks."""
    if not folder or (not seam_results and not export_meta):
        return
    path = os.path.join(folder, FILE)
    with _FILE_LOCK:
        doc = _load_doc(folder)
        boxes = doc["boxes"]
        if isinstance(export_meta, dict) and export_meta.get("export_kind"):
            exports = doc.get("exports")
            if not isinstance(exports, dict):
                exports = {}
            exports[str(export_meta["export_kind"])] = dict(export_meta)
            doc["exports"] = exports
        for box_id, export_seam in (seam_results or {}).items():
            if not isinstance(export_seam, dict):
                continue
            existing = boxes.get(box_id)
            entry = (entries_by_box or {}).get(box_id)
            if isinstance(existing, dict) and (entry is None or current(existing, entry)):
                updated = dict(existing)
                updated["continuity"] = reconcile_continuity(existing.get("continuity"), export_seam)
                boxes[box_id] = updated
            elif isinstance(entry, dict):
                base_rec = record(entry, None, None, None)
                base_rec["export_only"] = True
                base_rec["continuity"] = reconcile_continuity(
                    {"stage": "export", "previous_box": export_seam.get("previous_box")},
                    export_seam,
                )
                boxes[box_id] = base_rec
        atomic_io.atomic_write_json(path, doc, indent=1, ensure_ascii=False,
                                    prefix=".box_checks_", suffix=".tmp")


def record(entry, model, problems, drift, error=None, holds=None, seams=None):
    """The result for the render of manifest entry `entry`. `problems` is None when no Vision model ran or its reply
    couldn't be read, which `error` then says; `drift` is {"box", "words", "texture"} or None; `holds` lists still
    holds ({"start_ms", "frames", "join"}) or is None when they couldn't be measured."""
    made = {"layout": (entry.get("timeline") or {}).get("layout"), "created": entry.get("created"),
            "checked": datetime.datetime.now().isoformat(timespec="seconds"), "model": model or None,
            "problems": problems, "drift": drift}
    if error:
        made["error"] = error
    if holds is not None:
        made["holds"] = holds
    if seams is not None:
        made["seams"] = seams
    return made


def _cached_overlap_check(src_dir, previous, entry, ctx_tok, seam_checks, store, *, prev_start_tok=None):
    """Stat-keyed LRU cache for latent_overlap_mismatch using single-open edge reads."""
    if not store.has_segment_latents(src_dir, previous) or not store.has_segment_latents(src_dir, entry):
        return None
    prev_path = store._latent_path(src_dir, previous)
    curr_path = store._latent_path(src_dir, entry)
    try:
        prev_stat = os.stat(prev_path)
        curr_stat = os.stat(curr_path)
    except OSError:
        return None
    threshold = float(seam_checks.STALE_OVERLAP_MAD)
    cache_key = (
        os.path.normcase(os.path.abspath(prev_path)), prev_stat.st_mtime_ns, prev_stat.st_size, prev_stat.st_ctime_ns, prev_stat.st_ino,
        os.path.normcase(os.path.abspath(curr_path)), curr_stat.st_mtime_ns, curr_stat.st_size, curr_stat.st_ctime_ns, curr_stat.st_ino,
        ctx_tok, threshold, prev_start_tok,
    )
    cached = _overlap_cache_get(cache_key)
    if cached is not None:
        return cached
    try:
        if prev_start_tok is None:
            prev_tok, prev_tail = store.load_video_edge(src_dir, previous, ctx_tok, first=False, return_total=True)
            if prev_tok < ctx_tok:
                result = ("short", None)
            else:
                curr_tok, curr_head = store.load_video_edge(src_dir, entry, ctx_tok, first=True, return_total=True)
                if curr_tok < ctx_tok:
                    result = ("short", None)
                else:
                    result = ("checked", seam_checks.latent_overlap_mismatch(prev_tail, curr_head, ctx_tok, threshold=threshold))
        else:
            prev_tok = store.video_tokens(src_dir, previous)
            if prev_start_tok < 0 or prev_start_tok + ctx_tok > prev_tok:
                result = ("short", None)
            else:
                curr_tok, curr_head = store.load_video_edge(src_dir, entry, ctx_tok, first=True, return_total=True)
                if curr_tok < ctx_tok:
                    result = ("short", None)
                else:
                    prev_tail = store.load_video_window(src_dir, previous, prev_start_tok, ctx_tok)
                    result = ("checked", seam_checks.latent_overlap_mismatch(prev_tail, curr_head, ctx_tok, threshold=threshold))
    except (OSError, ValueError, RuntimeError):
        return None
    _overlap_cache_put(cache_key, result)
    return result


def stale_continuation_problem(folder, parsed, index, entry, entries_by_index, *, files=None):
    """Return a structured warning dict if continuing box `index` has a stale or mismatched carried overlap, else None."""
    from . import seam_checks, store, timeline as rules, timing

    if rules.is_fresh(parsed, index):
        return None
    prev_idx = rules.previous_index(parsed, index)
    if prev_idx is None:
        return None
    previous = entries_by_index.get(prev_idx + 1)
    if previous is None:
        return None
    context = int(entry.get("context_frames") or 0)
    if context <= 0:
        return None
    src_dir = files or folder
    prev_box = parsed.boxes[prev_idx].id
    prev_created = previous.get("created")
    curr_created = entry.get("created")
    carried_from = entry.get("carried_from")
    prev_ending = int((previous.get("timeline") or {}).get("ending_context_frames") or 0)

    ctx_tok = timing.tokens_for_frames(context)
    prev_start_tok = None
    carried_tail = (entry.get("timeline") or {}).get("carried_tail")
    if carried_tail and store.has_segment_latents(src_dir, previous) and store.has_segment_latents(src_dir, entry):
        try:
            from . import stacks, timeline_node as tl_node
            manifest = store.load_manifest(src_dir)
            current_tail = tl_node._tail_carry_digest(
                src_dir, parsed, prev_idx, previous, manifest, context,
                carried_audio=bool(entry.get("carried_audio", True)),
            )
            if current_tail == carried_tail:
                trim_in, trim_end, _ = stacks._box_trim(parsed, prev_idx)
                tail_start = max(trim_in, trim_end - context)
                active_p = stacks._active_patches(src_dir, parsed, manifest, prev_idx, previous)
                has_tail_p = any(p["out_frame"] > tail_start and p["in_frame"] < trim_end for p, _, _ in active_p)
                has_layers = bool(prev_box in parsed.layers and parsed.layers[prev_box])
                start_l = int(previous.get("context_frames") or 0) + trim_end - context
                if (not has_tail_p and not has_layers and stacks._box_freeze(parsed, prev_idx) is None
                        and not stacks._is_retimed(parsed, prev_idx)
                        and start_l >= 0 and start_l % timing.GRID_STEP == 0):
                    prev_start_tok = (start_l // timing.GRID_STEP) * 5
                else:
                    return None
            elif carried_from and prev_created and store.matches_lineage(previous, carried_from):
                # Same base take; only non-destructive edits (trim_out/patch) changed the tail.
                # Defer to _status()'s reversible soft `tail_changed` seam warning instead of hard staleness.
                return None
        except (OSError, ValueError, RuntimeError):
            pass

    cached = _cached_overlap_check(src_dir, previous, entry, ctx_tok, seam_checks, store, prev_start_tok=prev_start_tok)
    if cached is not None and cached[0] == "checked":
        check = cached[1]
        if check["status"] == "ok":
            if not check["stale"]:
                return None
            if (
                carried_from
                and prev_created
                and store.matches_lineage(previous, carried_from)
                and (
                    parsed.context_noise
                    or (prev_created != carried_from and bool((previous.get("timeline") or {}).get("flattened")))
                )
            ):
                return None
            return {
                "kind": "stale_continuation",
                "previous": prev_box,
                "previous_index": prev_idx + 1,
                "overlap_mad": round(check["overlap_mad"], 4),
                "previous_created": prev_created,
                "created": curr_created,
                "message": (f"Box {index + 1}'s carried overlap does not match box {prev_idx + 1} "
                            f"(latent MAD {check['overlap_mad']:.3f}); regenerate box {index + 1} to restore continuity."),
            }

    if prev_ending == context:
        return None
    lineage_matched = bool(carried_from and prev_created and store.matches_lineage(previous, carried_from))
    if carried_from and prev_created and not lineage_matched:
        return {
            "kind": "stale_continuation",
            "previous": prev_box,
            "previous_index": prev_idx + 1,
            "overlap_mad": None,
            "previous_created": prev_created,
            "created": curr_created,
            "message": (f"Box {prev_idx + 1} was re-rendered after box {index + 1} carried its frames; "
                        f"regenerate box {index + 1} to restore continuity."),
        }
    if not lineage_matched and prev_created and curr_created and str(prev_created) > str(curr_created):
        return {
            "kind": "stale_continuation",
            "previous": prev_box,
            "previous_index": prev_idx + 1,
            "overlap_mad": None,
            "previous_created": prev_created,
            "created": curr_created,
            "message": (f"Box {prev_idx + 1} is newer than continuing box {index + 1}; "
                        f"regenerate box {index + 1} to restore continuity."),
        }
    return None


def is_post_processed_video(entry):
    """True when `entry`'s saved video was interpolated (`fps != 24`) or resized relative to its latent geometry."""
    video = (entry or {}).get("video")
    if not isinstance(video, dict):
        return False
    fps = video.get("fps")
    if fps is not None and abs(float(fps) - 24.0) > 1e-3:
        return True
    lw, lh = entry.get("latent_width"), entry.get("latent_height")
    vw, vh = video.get("width"), video.get("height")
    if lw and lh and vw and vh and (abs(int(vw) - int(lw)) > 1 or abs(int(vh) - int(lh)) > 1):
        return True
    return False


def _is_protection_reset(box):
    """True when `box` intentionally resets continuity protection (plate change or non-cut new scene)."""
    return bool(getattr(box, "plate_changes", None)) or (bool(getattr(box, "new_scene", False)) and not bool(getattr(box, "cut", False)))


def _protection_subchain_root(parsed, index):
    """Index of the nearest appearance-reset or fresh root governing `index`'s protection sub-chain."""
    from . import timeline as rules

    chain = rules.continuation_chain(parsed, index)
    root = chain[0]
    for member in chain:
        if _is_protection_reset(parsed.boxes[member]):
            root = member
    return root


def entity_continuity_warnings(parsed):
    """Lightweight symbolic entity/spatial continuity warnings grouped by 0-based box index."""
    from . import entity_continuity

    return entity_continuity.audit_timeline_continuity_by_box(parsed)


def seam_warnings(folder, parsed, placed_by_index, *, stale_cache=None, include_entity_continuity=False):
    """Inspect placed segments for stale continuations, mixed continuity protection, and missing guide_frames.
    When `include_entity_continuity=True`, also includes symbolic entity/spatial continuity diagnostics.
    Returns {box_index (0-based): [warning_dict, ...]} containing only boxes with warnings."""
    from . import store, timeline as rules

    warnings_by_box = {}

    def add(idx, warning):
        warnings_by_box.setdefault(idx, []).append(warning)

    # Precompute which reset-bounded continuation sub-chains contain any protected box.
    subchain_has_protection = {}
    subroot_by_index = {}
    for index in range(len(parsed.boxes)):
        entry = placed_by_index.get(index + 1)
        if not entry:
            continue
        if (entry.get("timeline") or {}).get("degradation_protection"):
            subroot = _protection_subchain_root(parsed, index)
            subroot_by_index[index] = subroot
            subchain_has_protection[subroot] = True

    for index in range(len(parsed.boxes)):
        if rules.is_fresh(parsed, index):
            continue
        entry = placed_by_index.get(index + 1)
        prev_idx = rules.previous_index(parsed, index)
        previous = placed_by_index.get(prev_idx + 1) if prev_idx is not None else None

        if entry is not None:
            if stale_cache is not None and index in stale_cache:
                stale = stale_cache[index]
            else:
                stale = stale_continuation_problem(folder, parsed, index, entry, placed_by_index)
                if stale_cache is not None:
                    stale_cache[index] = stale
            if stale is not None:
                add(index, stale)
            if not _is_protection_reset(parsed.boxes[index]) and subchain_has_protection:
                subroot = subroot_by_index.get(index)
                if subroot is None:
                    subroot = _protection_subchain_root(parsed, index)
                protected = bool((entry.get("timeline") or {}).get("degradation_protection"))
                if not protected and subchain_has_protection.get(subroot):
                    add(index, {
                        "kind": "mixed_protection",
                        "message": (f"Box {index + 1} was rendered without continuity protection while other boxes in its "
                                    "continuing chain use it, which can cause brightness or color jumps."),
                    })

        if previous is not None and parsed.continuation_guide is not False:
            if is_post_processed_video(previous) and not store.has_guide_frame(folder, previous):
                add(index, {
                    "kind": "missing_guide_frames",
                    "previous": parsed.boxes[prev_idx].id,
                    "previous_index": prev_idx + 1,
                    "message": (f"Box {prev_idx + 1} was saved post-processed/interpolated without guide_frames; "
                                f"connect the 24 fps first-pass decode to guide_frames so box {index + 1} does not "
                                "guide from finished frames."),
                })

    if include_entity_continuity:
        for idx, items in entity_continuity_warnings(parsed).items():
            for warning in items:
                add(idx, warning)

    return warnings_by_box


def current(record, entry):
    """Whether `record` is for the render of manifest entry `entry`."""
    return bool(record and entry) and (record.get("layout") == (entry.get("timeline") or {}).get("layout")
                                       and record.get("created") == entry.get("created"))


def status(record, entry):
    """What the Timeline's status shows for a box: its result without the render's key when current, {"stale": True}
    when it was for an earlier render, None without a result or a rendered video."""
    if not record or not entry or not entry.get("video"):
        return None
    if not current(record, entry):
        return {"stale": True}
    return {key: value for key, value in record.items() if key not in ("layout", "created")}
