"""Post-export seam verification over bounded video and audio windows around stitched export boundaries.

Reads only short windows around known seam timestamps so verification stays fast on long 3K/4K exports,
and degrades cleanly to `status: "unavailable"` without ever failing or blocking an export save.
"""

import datetime
import os

import av
import numpy as np

from . import box_checks, check_frames, cut_transitions, scene_join, seam_checks, timing
from . import timeline as rules

VIDEO_WINDOW_BEFORE = 8
VIDEO_WINDOW_AFTER = 8
AUDIO_WINDOW_SECONDS = 0.5
_SEEK_GAP_FRAMES = 48


def _now_iso():
    return datetime.datetime.now().isoformat(timespec="seconds")


def _unavailable_export(reason, *, export_file="", export_kind="full_video", boundary=None):
    b = boundary or {}
    return {
        "stage": "export",
        "status": "unavailable",
        "reason": str(reason),
        "export_file": export_file,
        "export_kind": export_kind,
        "boundary_sec": round(float(b["boundary_sec"]), 4) if b.get("boundary_sec") is not None else None,
        "boundary_frame": int(b["boundary_frame"]) if b.get("boundary_frame") is not None else None,
        "previous_box": b.get("previous_box"),
        "warnings": [],
        "issues": [],
        "checked": _now_iso(),
    }


def _video_fps(stream, fallback=None):
    for attr in ("average_rate", "guessed_rate", "base_rate"):
        val = getattr(stream, attr, None)
        if val is not None:
            try:
                f = float(val)
                if f > 0:
                    return f
            except (TypeError, ValueError, ZeroDivisionError):
                pass
    return float(fallback or rules.FPS)


def _decode_video_window_seq(container, stream, lo, hi):
    frames = {}
    for idx, frame in enumerate(container.decode(stream)):
        if idx >= hi:
            break
        if idx >= lo:
            frames[idx] = frame.to_ndarray(format="rgb24")
    return frames


def read_video_windows(path, boundaries, *, before_count=VIDEO_WINDOW_BEFORE, after_count=VIDEO_WINDOW_AFTER, fps=None):
    """Read bounded RGB uint8 frame windows around each boundary in `path`.

    Returns `(windows_by_box, stream_fps)` where each value is `(before_frames, after_frames, boundary_frame)`.
    Uses keyframe seeking when boundaries are far ahead so long 3K/4K exports decode only a few frames per seam.
    """
    windows = {}
    with av.open(path) as container:
        if not container.streams.video:
            raise ValueError("Export file has no video stream.")
        vstream = container.streams.video[0]
        stream_fps = _video_fps(vstream, fallback=fps)
        tb = float(vstream.time_base) if vstream.time_base else None
        sorted_bounds = sorted(
            boundaries,
            key=lambda b: (
                int(b["boundary_frame"]) if b.get("boundary_frame") is not None
                else round(float(b.get("boundary_sec") or 0.0) * stream_fps)
            ),
        )
        for b in sorted_bounds:
            box_id = b["box_id"]
            b_frame = (
                int(b["boundary_frame"]) if b.get("boundary_frame") is not None
                else round(float(b.get("boundary_sec") or 0.0) * stream_fps)
            )
            lo = max(0, b_frame - int(before_count))
            hi = b_frame + int(after_count)
            found = {}
            used_seek = False
            if lo > _SEEK_GAP_FRAMES and tb:
                try:
                    seek_sec = max(0.0, (lo - 2) / stream_fps)
                    seek_pts = max(0, int(seek_sec / tb))
                    container.seek(seek_pts, stream=vstream, backward=True, any_frame=False)
                    used_seek = True
                    for frame in container.decode(vstream):
                        if frame.pts is None:
                            used_seek = False
                            found.clear()
                            break
                        idx = int(round(float(frame.pts) * tb * stream_fps))
                        if idx >= hi:
                            break
                        if idx >= lo:
                            found[idx] = frame.to_ndarray(format="rgb24")
                except (av.error.FFmpegError, OSError, ValueError):
                    used_seek = False
                    found.clear()
            if not used_seek:
                try:
                    container.seek(0)
                except (av.error.FFmpegError, OSError):
                    pass
                found = _decode_video_window_seq(container, vstream, lo, hi)
            before_frames = [found[i] for i in sorted(found) if i < b_frame]
            after_frames = [found[i] for i in sorted(found) if i >= b_frame]
            windows[box_id] = (before_frames, after_frames, b_frame)
    return windows, stream_fps


def _audio_frame_to_float32(frame):
    """Convert an `av.AudioFrame` to float32 `[C, S]` in approximately `[-1, 1]`."""
    arr = frame.to_ndarray()
    if arr.ndim == 1:
        ch = max(1, int(frame.layout.nb_channels))
        if ch > 1 and arr.size % ch == 0:
            arr = arr.reshape(-1, ch).T
        else:
            arr = arr[None, :]
    elif arr.shape[0] != int(frame.layout.nb_channels) and arr.shape[1] == int(frame.layout.nb_channels):
        arr = arr.T
    if np.issubdtype(arr.dtype, np.integer):
        info = np.iinfo(arr.dtype)
        scale = float(max(abs(info.min), abs(info.max))) or 1.0
        arr = arr.astype(np.float32) / scale
    else:
        arr = arr.astype(np.float32, copy=False)
    return arr


def read_audio_window(path, boundary_sec, *, window_sec=AUDIO_WINDOW_SECONDS):
    """Read bounded float32 `[C, S]` audio slices before and after `boundary_sec` from `path`.

    Returns `(before_audio, after_audio, sample_rate, error_reason)`.
    """
    try:
        with av.open(path) as container:
            if not container.streams.audio:
                return None, None, None, "Export file has no audio stream."
            astream = container.streams.audio[0]
            sr = int(getattr(astream.codec_context, "sample_rate", None) or getattr(astream, "rate", None) or 0)
            if sr <= 0:
                return None, None, None, "Export audio stream has no valid sample rate."
            tb = float(astream.time_base) if astream.time_base else (1.0 / sr)
            b_sample = max(0, int(round(float(boundary_sec) * sr)))
            half = max(1, int(round(float(window_sec) * sr)))
            win_lo = max(0, b_sample - half)
            win_hi = b_sample + half

            seek_sec = max(0.0, float(boundary_sec) - float(window_sec) - 0.35)
            if seek_sec > 0.5:
                try:
                    container.seek(int(seek_sec * av.time_base), backward=True)
                except (av.error.FFmpegError, OSError):
                    pass

            before_parts = []
            after_parts = []
            cursor = 0
            for frame in container.decode(astream):
                chunk = _audio_frame_to_float32(frame)
                n = chunk.shape[-1]
                if n <= 0:
                    continue
                if frame.pts is not None:
                    start = int(round(float(frame.pts) * tb * sr))
                else:
                    start = cursor
                end = start + n
                cursor = end
                if end <= win_lo:
                    continue
                if start >= win_hi:
                    break
                # Slice intersection with [win_lo, b_sample) -> before
                b_lo = max(start, win_lo)
                b_hi = min(end, b_sample)
                if b_hi > b_lo:
                    before_parts.append(chunk[:, b_lo - start:b_hi - start])
                # Slice intersection with [b_sample, win_hi) -> after
                a_lo = max(start, b_sample)
                a_hi = min(end, win_hi)
                if a_hi > a_lo:
                    after_parts.append(chunk[:, a_lo - start:a_hi - start])
    except (OSError, ValueError, RuntimeError, av.error.FFmpegError) as exc:
        return None, None, None, f"Unable to read export audio stream: {exc}"

    if not before_parts or not after_parts:
        return None, None, sr, "Insufficient audio samples around seam boundary."
    before_audio = np.concatenate(before_parts, axis=-1)
    after_audio = np.concatenate(after_parts, axis=-1)
    return before_audio, after_audio, sr, None


def _compact_video_join(v_join):
    if not isinstance(v_join, dict):
        return None
    keys = (
        "status", "reason", "boundary_frame_mae", "boundary_luma_step", "ramp_luma_step",
        "duplicate_tail", "seam_freeze", "join_pop_ratio", "speed_ratio",
        "contrast_drop_ratio", "seam_flash", "vignette_delta",
    )
    out = {}
    for k in keys:
        if k in v_join:
            val = v_join[k]
            if isinstance(val, float):
                out[k] = round(val, 4)
            else:
                out[k] = val
    return out


def verify_export_seams(path, boundaries, *, export_kind="full_video", out_fps=None):
    """Verify video, chroma/white-balance, and audio seams on a stitched export file.

    Returns `(seam_results_by_box, export_meta)`. Never raises on unreadable/corrupt streams.
    """
    export_file = os.path.basename(path) if path else ""
    checked = _now_iso()
    if not boundaries:
        return {}, {
            "export_kind": export_kind,
            "file": export_file,
            "status": "ok",
            "seam_count": 0,
            "warning_count": 0,
            "checked": checked,
        }
    if not path or not os.path.isfile(path):
        reason = "Stitched export file is not available on disk."
        results = {
            b["box_id"]: _unavailable_export(reason, export_file=export_file, export_kind=export_kind, boundary=b)
            for b in boundaries
        }
        return results, {
            "export_kind": export_kind,
            "file": export_file,
            "status": "unavailable",
            "reason": reason,
            "seam_count": len(boundaries),
            "warning_count": 0,
            "checked": checked,
        }

    try:
        video_windows, stream_fps = read_video_windows(path, boundaries, fps=out_fps)
    except Exception as exc:
        reason = f"Unable to read export video stream: {exc}"
        results = {
            b["box_id"]: _unavailable_export(reason, export_file=export_file, export_kind=export_kind, boundary=b)
            for b in boundaries
        }
        return results, {
            "export_kind": export_kind,
            "file": export_file,
            "status": "unavailable",
            "reason": reason,
            "seam_count": len(boundaries),
            "warning_count": 0,
            "checked": checked,
        }

    results = {}
    total_warnings = 0
    for b in boundaries:
        box_id = b["box_id"]
        prev_box = b.get("previous_box")
        prev_index = b.get("previous_index")
        prev_label = f"box {prev_index}" if prev_index is not None else (prev_box or "previous clip")
        same_scene = bool(b.get("same_scene", True))
        continuous = bool(b.get("continuous", True))
        has_transition = bool(b.get("transition"))

        before_frames, after_frames, b_frame = video_windows.get(box_id, ([], [], int(b.get("boundary_frame") or 0)))
        b_sec = (
            float(b["boundary_sec"]) if b.get("boundary_sec") is not None
            else (b_frame / stream_fps if stream_fps > 0 else 0.0)
        )

        v_join = seam_checks.video_join(before_frames, after_frames, fps=stream_fps)
        issues = []
        adj_luma = None
        chroma = None
        freeze = None
        speed = None

        if v_join.get("status") == "ok":
            wb = max(2, min(len(before_frames), round(stream_fps / 12.0)))
            if same_scene and not has_transition:
                adj_luma = round(check_frames.adjacent_luma_step(before_frames[-wb:], after_frames, fps=stream_fps), 2)
                chroma = check_frames.adjacent_chroma_step(before_frames[-wb:], after_frames, fps=stream_fps)
                if abs(adj_luma) >= check_frames.LIGHTNESS_STEP:
                    direction = "brighter" if adj_luma > 0 else "darker"
                    issues.append({
                        "stage": "export",
                        "category": "video",
                        "kind": "exposure_jump",
                        "message": f"exposure jumped {abs(adj_luma):.1f} L* {direction} from {prev_label}",
                    })
                if chroma["flagged"]:
                    dir_word = chroma["direction"] or "shifted"
                    issues.append({
                        "stage": "export",
                        "category": "chroma",
                        "kind": "chroma_shift",
                        "message": (
                            f"color/white-balance shifted {dir_word} "
                            f"(dE_ab {chroma['delta_ab']:.1f}) from {prev_label}"
                        ),
                    })
            if continuous and not has_transition:
                freeze = check_frames.seam_freeze(before_frames, after_frames, fps=stream_fps)
                speed = check_frames.motion_speed_ratio(
                    before_frames, after_frames, before_fps=stream_fps, after_fps=stream_fps
                )
                if freeze["frozen"]:
                    issues.append({
                        "stage": "export",
                        "category": "video",
                        "kind": "seam_freeze",
                        "message": f"1-step native-FPS freeze at join from {prev_label}",
                    })
                if speed["flagged"]:
                    issues.append({
                        "stage": "export",
                        "category": "video",
                        "kind": "speed_ratio",
                        "message": f"motion speed changed {speed['ratio']:.2f}x at join from {prev_label}",
                    })
                if v_join.get("seam_flash") and v_join.get("contrast_drop_ratio") is not None:
                    pct = round((1.0 - float(v_join["contrast_drop_ratio"])) * 100)
                    issues.append({
                        "stage": "export",
                        "category": "video",
                        "kind": "contrast_flash",
                        "message": f"contrast flash (-{pct}% std) at join from {prev_label}",
                    })

        before_audio, after_audio, sr, audio_err = read_audio_window(path, b_sec)
        if audio_err is not None or before_audio is None or after_audio is None:
            audio_res = seam_checks.unavailable_audio_join(audio_err or "Export audio unavailable.")
        else:
            audio_res = seam_checks.audio_join(before_audio, after_audio, sr)
            issues.extend(seam_checks.audio_seam_issues(audio_res, prev_label=prev_label, stage="export"))

        warnings = [item["message"] for item in issues]
        total_warnings += len(warnings)
        v_ok = v_join.get("status") == "ok"
        a_ok = audio_res.get("status") in ("ok", "partial")
        if v_ok and a_ok:
            status = "ok"
        elif v_ok or a_ok:
            status = "partial"
        else:
            status = "unavailable"

        entry_res = {
            "stage": "export",
            "status": status,
            "export_file": export_file,
            "export_kind": export_kind,
            "boundary_sec": round(b_sec, 4),
            "boundary_frame": int(b_frame),
            "fps": round(float(stream_fps), 3),
            "previous_box": prev_box,
            "same_scene": same_scene,
            "continuous": continuous,
            "video_join": _compact_video_join(v_join),
            "audio_join": audio_res,
            "warnings": warnings,
            "issues": issues,
            "checked": checked,
        }
        if adj_luma is not None:
            entry_res["adjacent_luma_step"] = adj_luma
        if chroma is not None:
            entry_res["chroma_step"] = chroma
        if freeze is not None:
            entry_res["seam_freeze"] = freeze
        if speed is not None:
            entry_res["speed_ratio"] = speed
        if has_transition:
            entry_res["transition"] = b.get("transition")
        results[box_id] = entry_res

    overall_status = "ok" if any(r["status"] in ("ok", "partial") for r in results.values()) else "unavailable"
    export_meta = {
        "export_kind": export_kind,
        "file": export_file,
        "status": overall_status,
        "fps": round(float(stream_fps), 3),
        "seam_count": len(results),
        "warning_count": total_warnings,
        "checked": checked,
    }
    return results, export_meta


def boundaries_from_ordered_parts(ordered, *, timeline=None, transitions=None):
    """Build export seam boundaries from `nodes.ordered_parts()` tuples `(entry, first, count, played)`."""
    boundaries = []
    box_by_id = {b.id: (idx, b) for idx, b in enumerate(timeline.boxes)} if timeline is not None else {}
    cum_frames_24 = 0
    prev_box_id = None
    prev_index = None
    for idx, (entry, _first, count, _played) in enumerate(ordered):
        tl_meta = entry.get("timeline") or {}
        box_id = tl_meta.get("box") or (f"segment_{entry['index']}" if "index" in entry else None)
        is_bridge = bool(entry.get("bridge"))
        if idx > 0 and box_id and prev_box_id and box_id != prev_box_id and not is_bridge:
            curr_idx = None
            box_obj = None
            if box_id in box_by_id:
                curr_idx, box_obj = box_by_id[box_id]
            join = scene_join.resolve_entry_join(entry, box=box_obj)
            same_scene = join != "new_scene"
            if box_obj is not None:
                continuous = not rules.is_fresh(timeline, curr_idx)
            elif join == "new_scene" or (join == "cut" and scene_join.has_explicit_join_metadata(entry)):
                continuous = False
            else:
                continuous = bool(entry.get("context_frames"))
            tr = transitions[idx] if transitions and idx < len(transitions) else None
            tr_type = (tr.get("type") or None) if cut_transitions.is_visual_active(tr) else None
            boundaries.append({
                "box_id": box_id,
                "box_index": (curr_idx + 1) if curr_idx is not None else entry.get("index"),
                "previous_box": prev_box_id,
                "previous_index": prev_index,
                "boundary_sec": float(cum_frames_24) / float(rules.FPS),
                "same_scene": same_scene,
                "continuous": continuous,
                "transition": tr_type,
            })
        cum_frames_24 += int(count or 0)
        if not is_bridge and box_id:
            prev_box_id = box_id
            prev_index = (box_by_id[box_id][0] + 1) if box_id in box_by_id else entry.get("index")
    return boundaries


def boundaries_from_track_rows(rows, row_out_counts, parsed, *, out_fps=None, tr_by_box=None):
    """Build export seam boundaries from `track_output.build()` `rows` and `row_out_counts`."""
    boundaries = []
    box_index = {box.id: idx for idx, box in enumerate(parsed.boxes)}
    fps_val = float(out_fps or rules.FPS)
    cum_out = 0
    prev_id = None
    for row, out_count in zip(rows, row_out_counts):
        single = (
            not row.get("bridgeId")
            and len(row.get("sources") or ()) == 1
            and row["sources"][0].get("weight") == 1
        )
        curr_id = row["sources"][0]["id"] if single else None
        if curr_id and prev_id and curr_id != prev_id and curr_id in box_index and prev_id in box_index:
            cidx = box_index[curr_id]
            pidx = box_index[prev_id]
            box_obj = parsed.boxes[cidx]
            same_scene = scene_join.resolve_box_join(box_obj) != "new_scene"
            continuous = (rules.previous_index(parsed, cidx) == pidx) and not rules.is_fresh(parsed, cidx)
            tr = (tr_by_box or {}).get(curr_id)
            tr_type = (tr.get("type") or None) if cut_transitions.is_visual_active(tr) else None
            boundaries.append({
                "box_id": curr_id,
                "box_index": cidx + 1,
                "previous_box": prev_id,
                "previous_index": pidx + 1,
                "boundary_frame": int(cum_out),
                "boundary_sec": float(cum_out) / fps_val,
                "same_scene": same_scene,
                "continuous": continuous,
                "transition": tr_type,
            })
        cum_out += int(out_count or 0)
        if curr_id:
            prev_id = curr_id
        elif not single:
            prev_id = None
    return boundaries


def boundaries_from_continuous_entries(entries, *, timeline=None, scene_start_indices=None):
    """Build export seam boundaries from `continuous_decode.export_continuous_latent()` entries."""
    del scene_start_indices  # Kept for backward compatibility; decoder run splits are not semantic scene cuts.
    boundaries = []
    box_by_id = {b.id: (idx, b) for idx, b in enumerate(timeline.boxes)} if timeline is not None else {}
    cum_frames = 0
    prev_id = None
    prev_idx = None
    prev_timeline_idx = None
    for idx, entry in enumerate(entries):
        tl_meta = entry.get("timeline") or {}
        seg_idx = entry.get("index", idx + 1)
        box_id = tl_meta.get("box") or f"segment_{seg_idx}"
        curr_idx = box_by_id[box_id][0] if box_id in box_by_id else None
        box_obj = box_by_id[box_id][1] if curr_idx is not None else None
        if idx > 0 and prev_id:
            join = scene_join.resolve_entry_join(entry, box=box_obj)
            same_scene = join != "new_scene"
            if box_obj is not None:
                continuous = (
                    prev_timeline_idx == rules.previous_index(timeline, curr_idx)
                    and not rules.is_fresh(timeline, curr_idx)
                    and bool(entry.get("context_frames"))
                )
            elif join == "new_scene" or (join == "cut" and scene_join.has_explicit_join_metadata(entry)):
                continuous = False
            else:
                continuous = bool(entry.get("context_frames"))
            boundaries.append({
                "box_id": box_id,
                "box_index": (curr_idx + 1) if curr_idx is not None else seg_idx,
                "previous_box": prev_id,
                "previous_index": prev_idx,
                "boundary_frame": int(cum_frames),
                "boundary_sec": float(cum_frames) / float(rules.FPS),
                "same_scene": same_scene,
                "continuous": continuous,
                "transition": None,
            })
        played = int(entry.get("played") or max(0, int(entry.get("frames") or 0) - int(entry.get("context_frames") or 0)))
        cum_frames += played
        prev_id = box_id
        prev_idx = (curr_idx + 1) if curr_idx is not None else seg_idx
        prev_timeline_idx = curr_idx
    return boundaries


def verify_and_save(folder, path, boundaries, *, export_kind="full_video", entries_by_box=None, out_fps=None):
    """Verify stitched export seams and persist into `checks.json`. Never raises."""
    try:
        results, meta = verify_export_seams(path, boundaries, export_kind=export_kind, out_fps=out_fps)
        box_checks.save_export_verification(
            folder,
            results,
            entries_by_box=entries_by_box,
            export_meta=meta,
        )
        return results, meta
    except Exception as exc:
        return {}, {
            "export_kind": export_kind,
            "file": os.path.basename(path) if path else "",
            "status": "unavailable",
            "reason": str(exc),
            "seam_count": len(boundaries or ()),
            "warning_count": 0,
            "checked": _now_iso(),
        }
