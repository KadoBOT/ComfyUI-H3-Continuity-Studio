"""Industry NLE timeline interchange export for H3 Continuity Studio.

Exports non-destructive Studio timelines with zero external pip dependencies (pure Python stdlib):
- ``fcpxml``: Apple Final Cut Pro / DaVinci Resolve / Premiere Pro FCPXML 1.10 (exact ``1/24s`` rational times)
- ``otio``:   OpenTimelineIO ``Timeline.1`` JSON schema (``RationalTime.1`` at ``24.0`` fps)
- ``edl``:    CMX 3600 24fps Non-Drop-Frame Edit Decision List (``HH:MM:SS:FF``)
- ``zip``:    Self-contained portable NLE package (``.fcpxml`` + ``.otio`` + ``.edl`` + ``.srt`` + ``media/manifest.json``,
              optionally bundling active rendered clip/bridge/audio files under ``media/``).
"""

from __future__ import annotations

import base64
import copy
import hashlib
import io
import json
import math
import os
import posixpath
import re
import struct
import tempfile
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from typing import Any
from urllib.parse import quote

from . import audio_windows, timed_text, timeline as rules, tracks
from .timing import FPS

FORMATS = ("fcpxml", "otio", "edl", "zip")
DEFAULT_RECORD_START_FRAMES = 3600 * FPS  # 01:00:00:00 standard CMX3600 record start

MIME_TYPES = {
    "fcpxml": "application/xml",
    "otio": "application/json",
    "edl": "text/plain",
    "zip": "application/zip",
}

EXTENSIONS = {
    "fcpxml": ".fcpxml",
    "otio": ".otio",
    "edl": ".edl",
    "zip": ".zip",
}

_OTIO_PALETTE: tuple[tuple[str, tuple[int, int, int]], ...] = (
    ("RED", (239, 68, 68)),
    ("ORANGE", (249, 115, 22)),
    ("YELLOW", (234, 179, 8)),
    ("GREEN", (34, 197, 94)),
    ("CYAN", (6, 182, 212)),
    ("BLUE", (78, 161, 243)),
    ("PURPLE", (168, 85, 247)),
    ("MAGENTA", (217, 70, 239)),
    ("PINK", (236, 72, 153)),
    ("WHITE", (255, 255, 255)),
    ("BLACK", (17, 24, 39)),
)

_COMPRESSED_EXTS = frozenset((".mp4", ".mov", ".mkv", ".webm", ".flac", ".m4a", ".aac", ".mp3", ".ogg", ".opus"))


def sanitize_slug(value: str | None, fallback: str = "timeline") -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_.\-]+", "_", (value or "").strip()).strip("._-")
    return cleaned[:80] if cleaned else fallback


def fcpxml_time(frames: int, fps: int = FPS) -> str:
    """Format an exact frame count on the sequence rational grid (``0s`` or ``<frames>/24s``)."""
    n = int(frames)
    if n == 0:
        return "0s"
    return f"{n}/{int(fps)}s"


def otio_time(frames: int | float, rate: float = float(FPS)) -> dict[str, Any]:
    return {
        "OTIO_SCHEMA": "RationalTime.1",
        "rate": float(rate),
        "value": float(frames),
    }


def otio_range(start_frames: int | float, duration_frames: int | float, rate: float = float(FPS)) -> dict[str, Any]:
    return {
        "OTIO_SCHEMA": "TimeRange.1",
        "duration": otio_time(duration_frames, rate),
        "start_time": otio_time(start_frames, rate),
    }


def frames_to_tc(frames: int, fps: int = FPS) -> str:
    """Convert non-negative 24fps integer frames into non-drop SMPTE ``HH:MM:SS:FF``."""
    total = max(0, int(frames))
    ff = total % fps
    sec = total // fps
    ss = sec % 60
    mm = (sec // 60) % 60
    hh = sec // 3600
    return f"{hh:02d}:{mm:02d}:{ss:02d}:{ff:02d}"


def seconds_to_srt_tc(seconds_val: float) -> str:
    """Convert floating-point seconds into SubRip ``HH:MM:SS,mmm``."""
    ms_total = max(0, int(round(float(seconds_val) * 1000.0)))
    ms = ms_total % 1000
    sec = ms_total // 1000
    ss = sec % 60
    mm = (sec // 60) % 60
    hh = sec // 3600
    return f"{hh:02d}:{mm:02d}:{ss:02d},{ms:03d}"


def marker_color_to_otio(color: str | None) -> str:
    """Map CSS hex or named color strings to canonical OpenTimelineIO / Avid marker color names."""
    raw = (color or "").strip()
    if not raw:
        return "BLUE"
    upper = raw.upper()
    for name, _ in _OTIO_PALETTE:
        if upper == name:
            return name
    m = re.fullmatch(r"#?([0-9a-fA-F]{6}|[0-9a-fA-F]{3})", raw)
    if not m:
        return "BLUE"
    hex_str = m.group(1)
    if len(hex_str) == 3:
        hex_str = "".join(ch * 2 for ch in hex_str)
    rgb = (int(hex_str[0:2], 16), int(hex_str[2:4], 16), int(hex_str[4:6], 16))
    best_name = "BLUE"
    best_dist = 10**9
    for name, ref in _OTIO_PALETTE:
        dist = (rgb[0] - ref[0]) ** 2 + (rgb[1] - ref[1]) ** 2 + (rgb[2] - ref[2]) ** 2
        if dist < best_dist:
            best_dist = dist
            best_name = name
    return best_name


def _edl_reel(raw_id: str, prefix: str = "CLIP", index: int = 1) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9]", "", (raw_id or "").upper())
    if cleaned and len(cleaned) <= 8:
        return cleaned
    return f"{prefix[:4]}{index:04d}"[:8]


def _played_frames_of_entry(entry: dict[str, Any] | None, fallback: int = 0) -> int:
    if not isinstance(entry, dict):
        return max(0, int(fallback))
    video = entry.get("video")
    if isinstance(video, dict) and isinstance(video.get("played_frames"), int) and video["played_frames"] > 0:
        return int(video["played_frames"])
    frames = entry.get("frames")
    context = entry.get("context_frames", 0) or 0
    if isinstance(frames, int) and frames > 0:
        played = frames - int(context)
        if played > 0:
            return played
    if isinstance(video, dict) and isinstance(video.get("frames"), int) and video["frames"] > 0:
        v_fps = float(video.get("fps") or FPS)
        mult = max(1, int(round(v_fps / FPS))) if v_fps > FPS else 1
        return max(1, int(round(video["frames"] / mult)))
    return max(0, int(fallback))


def _read_safetensors_h3c_entry(path: str) -> dict[str, Any] | None:
    """Pure-stdlib safetensors header reader extracting ``__metadata__.h3c`` without torch or safetensors."""
    try:
        with open(path, "rb") as stream:
            head = stream.read(8)
            if len(head) != 8:
                return None
            header_len = struct.unpack("<Q", head)[0]
            if header_len <= 0 or header_len > 16 * 1024 * 1024:
                return None
            header = json.loads(stream.read(header_len).decode("utf-8"))
        meta = header.get("__metadata__") if isinstance(header, dict) else None
        raw = meta.get("h3c") if isinstance(meta, dict) else None
        parsed = json.loads(raw) if isinstance(raw, str) else None
        return parsed if isinstance(parsed, dict) else None
    except (OSError, ValueError, TypeError, UnicodeDecodeError, struct.error):
        return None


def _load_manifest_pure(folder: str | None, box_ids: list[str]) -> dict[str, Any]:
    if not folder:
        return {"version": 1, "name": "timeline", "segments": [], "bridges": [], "patches": [], "layers": []}
    manifest_path = os.path.join(folder, "manifest.json")
    if not os.path.isfile(manifest_path):
        return {"version": 1, "name": os.path.basename(folder), "segments": [], "bridges": [], "patches": [], "layers": []}
    try:
        with open(manifest_path, encoding="utf-8") as f:
            manifest = json.load(f)
    except (OSError, ValueError):
        return {"version": 1, "name": os.path.basename(folder), "segments": [], "bridges": [], "patches": [], "layers": []}
    if not isinstance(manifest, dict):
        return {"version": 1, "name": os.path.basename(folder), "segments": [], "bridges": [], "patches": [], "layers": []}
    manifest = copy.deepcopy(manifest)
    segments = [s for s in (manifest.get("segments") or []) if isinstance(s, dict)]
    by_box = {}
    for seg in segments:
        bid = (seg.get("timeline") or {}).get("box")
        if isinstance(bid, str) and bid:
            by_box[bid] = seg
    aligned = []
    for idx, bid in enumerate(box_ids, 1):
        seg = by_box.get(bid)
        if seg is None:
            seg = next(
                (s for s in segments if s.get("index") == idx and not (s.get("timeline") or {}).get("box")),
                None,
            )
        if seg is not None:
            seg_copy = dict(seg)
            seg_copy["index"] = idx
            aligned.append(seg_copy)
    manifest["segments"] = aligned
    return manifest


def _find_take_by_created_pure(
    folder: str | None,
    manifest: dict[str, Any] | None,
    created_id: str | None,
) -> tuple[str | None, dict[str, Any]] | None:
    if not created_id:
        return None
    if isinstance(manifest, dict):
        for section in ("segments", "patches", "layers", "bridges"):
            for entry in manifest.get(section) or ():
                if isinstance(entry, dict) and entry.get("created") == created_id:
                    return folder, entry
    if folder:
        takes_root = os.path.join(folder, "takes")
        if os.path.isdir(takes_root):
            try:
                subdirs = sorted(os.scandir(takes_root), key=lambda e: e.name, reverse=True)
            except OSError:
                subdirs = []
            for sub in subdirs:
                if not sub.is_dir():
                    continue
                try:
                    st_files = [it.path for it in os.scandir(sub.path) if it.is_file() and it.name.endswith(".safetensors")]
                except OSError:
                    continue
                if len(st_files) == 1:
                    entry = _read_safetensors_h3c_entry(st_files[0])
                    if entry and entry.get("created") == created_id:
                        return sub.path, entry
    return None


def _stack_stem(clip_id: str) -> str:
    if re.fullmatch(r"[a-z0-9]{1,40}", clip_id):
        return f"stack@{clip_id}"
    return "stack@_" + hashlib.sha1(clip_id.encode("utf-8")).hexdigest()[:12]


def _box_needs_composited_stack(parsed: rules.Timeline, index: int) -> bool:
    """True when clip ``index`` has pixel/audio compositing (active patches, layers, or freeze) beyond pure trim/split."""
    freeze_list = getattr(parsed, "freeze", None) or []
    if index < len(freeze_list) and freeze_list[index] is not None:
        return True
    box = parsed.boxes[index]
    if parsed.layers and parsed.layers.get(box.id):
        return True
    patches_list = getattr(parsed, "patches", None) or []
    box_patches = patches_list[index] if index < len(patches_list) else ()
    return any(isinstance(p, dict) and not p.get("bypass", False) for p in box_patches)


def _resolve_audio_descriptor_file(
    file_desc: dict[str, Any] | None,
    folder: str | None,
    extra_roots: dict[str, str] | None = None,
) -> str | None:
    if not isinstance(file_desc, dict) or not isinstance(file_desc.get("filename"), str) or not file_desc["filename"]:
        return None
    filename = os.path.basename(file_desc["filename"])
    subfolder = str(file_desc.get("subfolder") or "").strip("/\\")
    ftype = str(file_desc.get("type") or "input")

    roots: list[str] = []
    if isinstance(extra_roots, dict) and ftype in extra_roots and extra_roots[ftype]:
        roots.append(extra_roots[ftype])
    try:
        import folder_paths  # type: ignore[import-not-found]
        root = folder_paths.get_directory_by_type(ftype)
        if root:
            roots.append(root)
    except Exception:
        pass
    if folder:
        # Fallback relative to h3_sequences/<seq> -> output root -> ComfyUI root
        seq_parent = os.path.dirname(os.path.abspath(folder))
        out_root = os.path.dirname(seq_parent)
        comfy_root = os.path.dirname(out_root)
        if ftype == "output":
            roots.append(out_root)
        elif ftype in ("input", "temp"):
            roots.append(os.path.join(comfy_root, ftype))
        roots.append(folder)

    for base in roots:
        base_real = os.path.realpath(base)
        candidate = os.path.realpath(os.path.join(base_real, subfolder, filename)) if subfolder else os.path.realpath(os.path.join(base_real, filename))
        try:
            if os.path.commonpath([base_real, candidate]) == base_real and os.path.isfile(candidate):
                return candidate
        except ValueError:
            continue
    return None


def _resolve_audio_clip_descriptor(
    parsed: rules.Timeline,
    clip: dict[str, Any],
    manifest: dict[str, Any] | None,
) -> dict[str, Any] | None:
    slot = clip.get("slot")
    repls = dict(getattr(parsed, "reference_replacements", None) or {})
    visited = set()
    cur = slot
    while isinstance(cur, str) and cur in repls and cur not in visited:
        visited.add(cur)
        rep = repls[cur]
        if isinstance(rep, dict):
            if isinstance(rep.get("file"), dict):
                return rep["file"]
            if isinstance(rep.get("source"), str):
                cur = rep["source"]
                continue
        break
    for item in parsed.audio_clips:
        if item.get("slot") == cur and isinstance(item.get("file"), dict):
            return item["file"]
    if isinstance(clip.get("file"), dict):
        return clip["file"]
    ref_audio = (manifest or {}).get("reference_audio")
    if isinstance(ref_audio, dict) and isinstance(slot, str) and isinstance(ref_audio.get(slot), dict):
        rec_file = ref_audio[slot].get("file")
        if isinstance(rec_file, dict):
            return rec_file
    return None


def _parse_input_timeline(timeline: dict[str, Any] | str | rules.Timeline) -> tuple[rules.Timeline, dict[str, Any]]:
    if isinstance(timeline, rules.Timeline):
        # Reconstruct minimal raw dict if needed, though callers usually pass dict or JSON string
        return timeline, {}
    if isinstance(timeline, dict):
        raw_dict = timeline
        raw_str = json.dumps(timeline, ensure_ascii=False)
    elif isinstance(timeline, str):
        raw_str = timeline.strip() or '{"version": 1, "prompt": "", "boxes": []}'
        raw_dict = json.loads(raw_str)
        if not isinstance(raw_dict, dict):
            raise ValueError("timeline must be a JSON object.")
    else:
        raise ValueError("timeline must be a JSON object or JSON string.")
    return rules.parse(raw_str), raw_dict


def _asset_file_uri(abs_path: str | None, archive_rel: str, *, relative_media: bool) -> str:
    if relative_media or not abs_path:
        rel_clean = archive_rel.lstrip("./")
        parts = "/".join(quote(seg, safe="") for seg in rel_clean.split("/") if seg)
        return f"./{parts}"
    return Path(abs_path).resolve().as_uri()


def _otio_target_url(abs_path: str | None, archive_rel: str, *, relative_media: bool) -> str:
    if relative_media or not abs_path:
        return archive_rel.lstrip("./")
    return Path(abs_path).resolve().as_uri()


def build_nle_sequence(
    timeline: dict[str, Any] | str | rules.Timeline,
    *,
    folder: str | None = None,
    manifest: dict[str, Any] | None = None,
    settings: dict[str, Any] | None = None,
    title: str | None = None,
    materialize_stacks: bool = False,
    audio_roots: dict[str, str] | None = None,
    record_start_frames: int = DEFAULT_RECORD_START_FRAMES,
) -> dict[str, Any]:
    """Compile a non-destructive Studio timeline + optional sequence folder into a canonical NLE interchange model."""
    parsed, raw_dict = _parse_input_timeline(timeline)
    known = dict(settings or {})
    box_ids = [b.id for b in parsed.boxes]

    base_manifest = copy.deepcopy(manifest) if isinstance(manifest, dict) else _load_manifest_pure(folder, box_ids)
    view_manifest = base_manifest

    # Optionally resolve/materialize stacks via h3_continuity.stacks when running inside Studio host with PyAV
    if folder and os.path.isdir(folder) and (
        parsed.layers or any(_box_needs_composited_stack(parsed, i) for i in range(len(parsed.boxes)))
    ):
        try:
            from . import stacks as host_stacks
            substituted, _ = host_stacks.substitute(
                folder,
                parsed,
                base_manifest,
                len(parsed.boxes),
                16,
                partial=True,
                make=bool(materialize_stacks),
            )
            if isinstance(substituted, dict):
                view_manifest = substituted
        except Exception:
            view_manifest = base_manifest

    # Determine sequence dimensions
    width = int(known.get("width") or 0)
    height = int(known.get("height") or 0)
    if width <= 0 or height <= 0:
        for seg in base_manifest.get("segments") or ():
            vid = seg.get("video") if isinstance(seg, dict) else None
            if isinstance(vid, dict) and int(vid.get("width") or 0) > 0 and int(vid.get("height") or 0) > 0:
                width = int(vid["width"])
                height = int(vid["height"])
                break
    if width <= 0:
        width = 1280
    if height <= 0:
        height = 720

    seq_title = (
        (title.strip() if isinstance(title, str) and title.strip() else None)
        or ((parsed.story_data or {}).get("title") if isinstance(parsed.story_data, dict) else None)
        or (os.path.basename(folder) if folder else None)
        or "H3 Continuity Timeline"
    )

    assets: dict[str, dict[str, Any]] = {}
    used_archive_names: dict[str, str] = {}

    def register_asset(
        *,
        asset_key: str,
        name: str,
        kind: str,
        abs_path: str | None,
        preferred_filename: str,
        media_frames: int,
        has_video: bool,
        has_audio: bool,
        metadata: dict[str, Any] | None = None,
    ) -> str:
        if asset_key in assets:
            if media_frames > assets[asset_key]["media_frames"]:
                assets[asset_key]["media_frames"] = int(media_frames)
            return asset_key
        norm_abs = os.path.normcase(os.path.abspath(abs_path)) if (abs_path and os.path.isfile(abs_path)) else None
        if norm_abs and norm_abs in used_archive_names:
            archive_name = used_archive_names[norm_abs]
        else:
            base_fn = sanitize_slug(os.path.splitext(os.path.basename(preferred_filename))[0], "clip")
            ext = os.path.splitext(preferred_filename)[1].lower() or (".mp4" if has_video else ".wav")
            candidate = f"{base_fn}{ext}"
            existing_names = {a["archive_filename"].lower() for a in assets.values()}
            suffix_n = 2
            while candidate.lower() in existing_names:
                candidate = f"{base_fn}_{suffix_n}{ext}"
                suffix_n += 1
            archive_name = candidate
            if norm_abs:
                used_archive_names[norm_abs] = archive_name

        exists = bool(abs_path and os.path.isfile(abs_path))
        assets[asset_key] = {
            "id": asset_key,
            "res_id": f"r{len(assets) + 2}",
            "name": name,
            "kind": kind,
            "abs_path": os.path.abspath(abs_path) if exists and abs_path else None,
            "exists": exists,
            "filename": os.path.basename(abs_path) if (exists and abs_path) else os.path.basename(preferred_filename),
            "archive_filename": archive_name,
            "archive_path": f"media/{archive_name}",
            "media_frames": max(1, int(media_frames)),
            "fps": FPS,
            "width": width if has_video else 0,
            "height": height if has_video else 0,
            "has_video": bool(has_video),
            "has_audio": bool(has_audio),
            "metadata": dict(metadata or {}),
        }
        return asset_key

    # Index segments and bridges
    base_seg_by_box = {
        (e.get("timeline") or {}).get("box"): e
        for e in (base_manifest.get("segments") or ())
        if isinstance(e, dict) and (e.get("timeline") or {}).get("box")
    }
    view_seg_by_box = {
        (e.get("timeline") or {}).get("box"): e
        for e in (view_manifest.get("segments") or ())
        if isinstance(e, dict) and (e.get("timeline") or {}).get("box")
    }
    bridge_entry_by_before = {
        e.get("box"): e
        for e in (base_manifest.get("bridges") or ())
        if isinstance(e, dict) and isinstance(e.get("box"), str)
    }

    # Resolve each box's media & non-destructive trim bounds
    ti_list = getattr(parsed, "trim_in", None) or []
    to_list = getattr(parsed, "trim_out", None) or []
    st_list = getattr(parsed, "source_take", None) or []
    freeze_list = getattr(parsed, "freeze", None) or []
    patches_list = getattr(parsed, "patches", None) or []
    imp_list = getattr(parsed, "imported", None) or []
    imp_names = getattr(parsed, "import_name", None) or []

    resolved_boxes: dict[str, dict[str, Any]] = {}
    for idx, box in enumerate(parsed.boxes):
        needs_comp = _box_needs_composited_stack(parsed, idx)
        authored_trim_in = int(ti_list[idx] or 0) if idx < len(ti_list) else 0
        raw_trim_out = to_list[idx] if idx < len(to_list) else None
        freeze_cfg = freeze_list[idx] if idx < len(freeze_list) else None
        pinned_take = st_list[idx] if idx < len(st_list) else None
        active_patches = [
            p for p in (patches_list[idx] if idx < len(patches_list) else ())
            if isinstance(p, dict) and not p.get("bypass", False)
        ]
        is_imported = bool(imp_list[idx]) if idx < len(imp_list) else False
        import_label = str(imp_names[idx] or "") if idx < len(imp_names) else ""

        entry_dir: str | None = folder
        chosen_entry: dict[str, Any] | None = None
        using_stack = False

        if needs_comp:
            v_entry = view_seg_by_box.get(box.id)
            if isinstance(v_entry, dict) and "stack" in v_entry and isinstance(v_entry.get("video"), dict):
                cand = os.path.join(folder, v_entry["video"]["file"]) if folder else None
                if cand and os.path.isfile(cand):
                    chosen_entry = v_entry
                    using_stack = True
            if chosen_entry is None and folder:
                st_file = f"{_stack_stem(box.id)}.mp4"
                cand = os.path.join(folder, st_file)
                if os.path.isfile(cand):
                    vis_f = rules.visible_frames(parsed, idx)
                    chosen_entry = {
                        "stack": True,
                        "trim_in": authored_trim_in,
                        "frames": vis_f,
                        "context_frames": 0,
                        "video": {"file": st_file, "played_frames": vis_f, "fps": FPS},
                        "audio_sample_rate": 48000,
                    }
                    using_stack = True

        if chosen_entry is None:
            if isinstance(freeze_cfg, dict) and freeze_cfg.get("source_take"):
                found = _find_take_by_created_pure(folder, base_manifest, freeze_cfg.get("source_take"))
                if found is not None:
                    entry_dir, chosen_entry = found
            elif pinned_take:
                found = _find_take_by_created_pure(folder, base_manifest, pinned_take)
                if found is not None:
                    entry_dir, chosen_entry = found
            if chosen_entry is None:
                chosen_entry = base_seg_by_box.get(box.id)
                if chosen_entry is None:
                    chosen_entry = next(
                        (
                            e for e in (base_manifest.get("segments") or ())
                            if isinstance(e, dict) and e.get("index") == idx + 1
                        ),
                        None,
                    )

        authored_base_frames = (
            int(freeze_cfg["frames"])
            if isinstance(freeze_cfg, dict) and isinstance(freeze_cfg.get("frames"), int)
            else rules.played_frames(parsed, idx)
        )
        media_frames = _played_frames_of_entry(chosen_entry, authored_base_frames)
        if media_frames <= 0:
            media_frames = max(1, authored_base_frames)

        vid_info = (chosen_entry or {}).get("video") if isinstance(chosen_entry, dict) else None
        rel_video_file = vid_info.get("file") if isinstance(vid_info, dict) else None
        abs_video_path = (
            os.path.join(entry_dir, rel_video_file)
            if (entry_dir and isinstance(rel_video_file, str) and rel_video_file)
            else None
        )
        has_audio = True
        if isinstance(chosen_entry, dict) and "audio_sample_rate" in chosen_entry and chosen_entry.get("audio_sample_rate") is None and not using_stack:
            # Keep has_audio=True only when audio stream exists or unrendered default
            has_audio = False

        if using_stack:
            source_in = 0
            visible = media_frames
            authored_trim_end = (
                min(authored_base_frames, int(raw_trim_out))
                if raw_trim_out is not None
                else authored_base_frames
            )
        else:
            trim_in = max(0, min(authored_trim_in, max(0, media_frames - 1)))
            trim_end = min(media_frames, int(raw_trim_out)) if raw_trim_out is not None else media_frames
            if trim_end <= trim_in:
                trim_end = media_frames
            source_in = trim_in
            visible = max(1, trim_end - trim_in)
            authored_trim_end = trim_end

        preferred_fn = (
            rel_video_file
            if isinstance(rel_video_file, str) and rel_video_file
            else (import_label if is_imported and import_label else f"clip_{idx + 1:03d}_{sanitize_slug(box.id, 'box')}.mp4")
        )
        clip_label = f"Clip {idx + 1} ({box.id})" if not import_label else f"Clip {idx + 1} ({import_label})"

        # Share asset identity across razor-split siblings referencing the same physical file
        if abs_video_path and os.path.isfile(abs_video_path):
            asset_key = "media:" + hashlib.sha1(os.path.normcase(os.path.abspath(abs_video_path)).encode("utf-8")).hexdigest()[:16]
        elif pinned_take:
            asset_key = f"take:{sanitize_slug(str(pinned_take), box.id)}"
        else:
            asset_key = f"box:{box.id}"

        register_asset(
            asset_key=asset_key,
            name=os.path.basename(preferred_fn),
            kind="comp_stack" if using_stack else ("imported_video" if is_imported else "clip"),
            abs_path=abs_video_path,
            preferred_filename=preferred_fn,
            media_frames=media_frames,
            has_video=True,
            has_audio=has_audio,
            metadata={
                "box_id": box.id,
                "box_index": idx + 1,
                "is_comp_stack": using_stack,
                "patches_count": len(active_patches),
                "imported": is_imported,
            },
        )

        resolved_boxes[box.id] = {
            "id": box.id,
            "index": idx,
            "number": idx + 1,
            "name": clip_label,
            "reel": _edl_reel(box.id, "CLIP", idx + 1),
            "asset_id": asset_key,
            "source_in": int(source_in),
            "visible_frames": int(visible),
            "media_frames": int(media_frames),
            "authored_trim_in": int(authored_trim_in),
            "authored_trim_out": int(authored_trim_end),
            "using_stack": bool(using_stack),
            "has_comp": bool(needs_comp),
            "patches_count": len(active_patches),
            "has_audio": bool(has_audio),
            "prompt": box.prompt,
            "beat": box.beat,
            "cut": bool(box.cut),
            "new_scene": bool(box.new_scene),
        }

    # Resolve active bridges (`insert`, `flf2va`, `edit`)
    inserting_bridges: dict[str, dict[str, Any]] = {}
    editing_bridges: dict[str, dict[str, Any]] = {}
    for br_idx, br in enumerate(parsed.bridges):
        if br.get("bypass"):
            continue
        before_id = br.get("before")
        if not isinstance(before_id, str) or before_id not in resolved_boxes:
            continue
        mode = br.get("mode", "insert")
        b_entry = bridge_entry_by_before.get(before_id)
        b_rec = (b_entry or {}).get("timeline") or {}
        b_vid = (b_entry or {}).get("video") if isinstance(b_entry, dict) else None
        b_rel = b_vid.get("file") if isinstance(b_vid, dict) else None
        b_abs = os.path.join(folder, b_rel) if (folder and isinstance(b_rel, str) and b_rel) else None

        if mode == "edit":
            left_n = int(br.get("left") or 0)
            right_n = int(br.get("right") or 0)
            if left_n <= 0 or right_n <= 0:
                continue
            br_frames = left_n + right_n
            if isinstance(b_entry, dict) and b_rec.get("mode") == "edit":
                played_b = _played_frames_of_entry(b_entry, br_frames)
                if played_b != br_frames:
                    b_abs = None
            else:
                b_abs = None
        elif mode in ("insert", "flf2va"):
            authored_br = int(br.get("frames") or 0)
            if authored_br <= 0:
                continue
            if isinstance(b_entry, dict) and b_rec.get("mode", "insert") in ("insert", "flf2va"):
                br_frames = _played_frames_of_entry(b_entry, authored_br)
            else:
                br_frames = authored_br
                b_abs = None
        else:
            continue

        pref_fn = b_rel if (b_abs and isinstance(b_rel, str)) else f"bridge_{sanitize_slug(before_id, 'b')}.mp4"
        asset_key = f"bridge:{before_id}"
        audio_mode = str(br.get("audio_mode") or ("keep_original" if mode == "edit" else "regenerate"))
        has_br_audio = True
        if isinstance(b_entry, dict) and "audio_sample_rate" in b_entry and b_entry.get("audio_sample_rate") is None:
            has_br_audio = False

        register_asset(
            asset_key=asset_key,
            name=os.path.basename(pref_fn),
            kind=f"bridge_{mode}",
            abs_path=b_abs,
            preferred_filename=pref_fn,
            media_frames=br_frames,
            has_video=True,
            has_audio=has_br_audio,
            metadata={
                "before_box_id": before_id,
                "bridge_mode": mode,
                "seam_mode": br.get("seam_mode", "auto"),
                "audio_mode": audio_mode,
            },
        )
        br_info = {
            "before": before_id,
            "mode": mode,
            "frames": int(br_frames),
            "left": int(br.get("left") or 0) if mode == "edit" else 0,
            "right": int(br.get("right") or 0) if mode == "edit" else 0,
            "audio_mode": audio_mode,
            "seam_mode": str(br.get("seam_mode") or "auto"),
            "name": f"Bridge before {before_id} ({mode})",
            "reel": _edl_reel(f"BR{before_id}", "BRDG", br_idx + 1),
            "asset_id": asset_key,
            "has_audio": has_br_audio and (mode != "edit" or audio_mode == "regenerate"),
        }
        if mode == "edit":
            editing_bridges[before_id] = br_info
        else:
            inserting_bridges[before_id] = br_info

    soundtrack_active = any(
        isinstance(c, dict) and c.get("in_full_video") is True and c.get("slot") not in parsed.disabled_refs
        for c in parsed.audio_clips
    )
    loop_trim = rules.is_loop_trim_active(parsed)

    video_tracks: list[dict[str, Any]] = []
    sync_audio_items: list[dict[str, Any]] = []
    has_split_sync_audio = False
    program_events: list[dict[str, Any]] = []
    audio_coverage_parts: list[dict[str, Any]] = []

    def map_tl_to_out_linear() -> list[tuple[int, int]]:
        """Return list of ``(timeline_cut_frame, inserted_frames)`` for linear timelines."""
        events: list[tuple[int, int]] = []
        tl_pos = 0
        for box in parsed.boxes:
            if box.id in inserting_bridges:
                events.append((tl_pos, inserting_bridges[box.id]["frames"]))
            tl_pos += resolved_boxes[box.id]["visible_frames"]
        return events

    if parsed.tracks is None:
        # Linear single-track V1 assembly (with inserting bridges, zero-time edit bridges, and loop_trim)
        insert_events = map_tl_to_out_linear()

        def timeline_to_output_frame(tl_frame: int) -> int:
            return int(tl_frame) + sum(ins_f for at_f, ins_f in insert_events if at_f <= tl_frame)

        # Pre-check zero-time edit bridges between adjacent boxes
        head_cuts: dict[str, int] = {}
        tail_cuts: dict[str, int] = {}
        active_edit_by_before: dict[str, dict[str, Any]] = {}
        for idx in range(1, len(parsed.boxes)):
            prev_box = parsed.boxes[idx - 1]
            curr_box = parsed.boxes[idx]
            eb = editing_bridges.get(curr_box.id)
            if eb is None or curr_box.id in inserting_bridges:
                continue
            prev_avail = resolved_boxes[prev_box.id]["visible_frames"] - head_cuts.get(prev_box.id, 0)
            curr_avail = resolved_boxes[curr_box.id]["visible_frames"]
            if eb["left"] < prev_avail and eb["right"] < curr_avail:
                tail_cuts[prev_box.id] = eb["left"]
                head_cuts[curr_box.id] = eb["right"]
                active_edit_by_before[curr_box.id] = eb

        v1_items: list[dict[str, Any]] = []
        cursor = 0
        sync_cursor = 0
        for idx, box in enumerate(parsed.boxes):
            rb = resolved_boxes[box.id]
            ins_br = inserting_bridges.get(box.id)
            if ins_br is not None:
                dur = ins_br["frames"]
                item = {
                    "kind": "clip",
                    "item_kind": "bridge",
                    "bridge_mode": ins_br["mode"],
                    "id": f"bridge:{box.id}",
                    "box_id": box.id,
                    "name": ins_br["name"],
                    "reel": ins_br["reel"],
                    "asset_id": ins_br["asset_id"],
                    "source_in": 0,
                    "duration": dur,
                    "record_in": cursor,
                    "record_out": cursor + dur,
                    "audio_enabled": bool(ins_br["has_audio"]) and not soundtrack_active,
                    "fade_in": 0,
                    "fade_out": 0,
                }
                v1_items.append(item)
                if ins_br["has_audio"] and not soundtrack_active:
                    sync_audio_items.append(dict(item))
                audio_coverage_parts.append({"frames": dur, "coverage": [], "inserted": True})
                cursor += dur
                sync_cursor += dur

            eb = active_edit_by_before.get(box.id)
            if eb is not None:
                dur = eb["frames"]
                keep_orig_audio = eb["audio_mode"] == "keep_original"
                if keep_orig_audio and not soundtrack_active:
                    has_split_sync_audio = True
                eb_item = {
                    "kind": "clip",
                    "item_kind": "bridge",
                    "bridge_mode": "edit",
                    "audio_mode": eb["audio_mode"],
                    "seam_mode": eb["seam_mode"],
                    "id": f"bridge:{box.id}",
                    "box_id": box.id,
                    "name": eb["name"],
                    "reel": eb["reel"],
                    "asset_id": eb["asset_id"],
                    "source_in": 0,
                    "duration": dur,
                    "record_in": cursor,
                    "record_out": cursor + dur,
                    "audio_enabled": (not keep_orig_audio) and bool(eb["has_audio"]) and not soundtrack_active,
                    "fade_in": 0,
                    "fade_out": 0,
                }
                v1_items.append(eb_item)
                if not keep_orig_audio and eb["has_audio"] and not soundtrack_active:
                    sync_audio_items.append(dict(eb_item))
                prev_id = parsed.boxes[idx - 1].id
                prev_rb = resolved_boxes[prev_id]
                prev_base = prev_rb["authored_trim_in"] if prev_rb["using_stack"] else prev_rb["source_in"]
                curr_base = rb["authored_trim_in"] if rb["using_stack"] else rb["source_in"]
                audio_coverage_parts.append({
                    "frames": dur,
                    "coverage": [
                        {"box": prev_id, "first": prev_base + prev_rb["visible_frames"] - eb["left"], "frames": eb["left"]},
                        {"box": box.id, "first": curr_base, "frames": eb["right"]},
                    ],
                    "inserted": False,
                })
                cursor += dur

            h_cut = head_cuts.get(box.id, 0)
            t_cut = tail_cuts.get(box.id, 0)
            clip_dur = rb["visible_frames"] - h_cut - t_cut
            clip_src_in = rb["source_in"] + h_cut
            clip_item = {
                "kind": "clip",
                "item_kind": "box",
                "id": box.id,
                "box_id": box.id,
                "name": rb["name"],
                "reel": rb["reel"],
                "asset_id": rb["asset_id"],
                "source_in": clip_src_in,
                "duration": clip_dur,
                "record_in": cursor,
                "record_out": cursor + clip_dur,
                "audio_enabled": bool(rb["has_audio"]) and not soundtrack_active and not has_split_sync_audio,
                "authored_trim_in": rb["authored_trim_in"],
                "authored_trim_out": rb["authored_trim_out"],
                "using_stack": rb["using_stack"],
                "patches_count": rb["patches_count"],
                "fade_in": 0,
                "fade_out": 0,
            }
            v1_items.append(clip_item)
            cov_base = (rb["authored_trim_in"] if rb["using_stack"] else rb["source_in"]) + h_cut
            audio_coverage_parts.append({
                "frames": clip_dur,
                "coverage": [{"box": box.id, "first": cov_base, "frames": clip_dur}],
                "inserted": False,
            })
            cursor += clip_dur

            # Sync audio item: keeps untouched full visible audio across keep_original edit bridges!
            sync_h = 0 if (eb is not None and eb["audio_mode"] == "keep_original") else h_cut
            next_eb = active_edit_by_before.get(parsed.boxes[idx + 1].id) if idx + 1 < len(parsed.boxes) else None
            sync_t = 0 if (next_eb is not None and next_eb["audio_mode"] == "keep_original") else t_cut
            sync_dur = rb["visible_frames"] - sync_h - sync_t
            if rb["has_audio"] and not soundtrack_active and sync_dur > 0:
                sync_audio_items.append({
                    "kind": "clip",
                    "item_kind": "sync_audio",
                    "id": f"sync:{box.id}",
                    "box_id": box.id,
                    "name": rb["name"],
                    "reel": rb["reel"],
                    "asset_id": rb["asset_id"],
                    "source_in": rb["source_in"] + sync_h,
                    "duration": sync_dur,
                    "record_in": sync_cursor,
                    "record_out": sync_cursor + sync_dur,
                })
            sync_cursor += sync_dur

        if loop_trim and v1_items:
            total_v1 = sum(it["duration"] for it in v1_items)
            if total_v1 > 1:
                for lst in (v1_items, sync_audio_items):
                    if not lst:
                        continue
                    if lst[-1]["duration"] > 1:
                        lst[-1]["duration"] -= 1
                        lst[-1]["record_out"] -= 1
                    elif len(lst) > 1:
                        lst.pop()
                if audio_coverage_parts:
                    if audio_coverage_parts[-1]["frames"] > 1:
                        audio_coverage_parts[-1]["frames"] -= 1
                        if audio_coverage_parts[-1]["coverage"]:
                            audio_coverage_parts[-1]["coverage"][-1]["frames"] -= 1
                    elif len(audio_coverage_parts) > 1:
                        audio_coverage_parts.pop()

        if has_split_sync_audio:
            for it in v1_items:
                it["audio_enabled"] = False

        video_tracks.append({
            "id": "v1",
            "name": "V1",
            "lane": 0,
            "items": v1_items,
        })
        program_events = [
            {
                "kind": "cut",
                "clip": dict(it),
                "fade": 0,
                "from_clip": None,
            }
            for it in v1_items
        ]
        total_output_frames = v1_items[-1]["record_out"] if v1_items else 0
    else:
        # Multi-track mode (`timeline-tracks-1`)
        track_doc = {
            "tracks": copy.deepcopy(parsed.tracks),
            "boxes": [
                {
                    "id": b.id,
                    "track": parsed.placements[b.id]["track"],
                    "start": parsed.placements[b.id]["start"],
                    "frames": resolved_boxes[b.id]["visible_frames"],
                }
                for b in parsed.boxes
            ],
            "bridges": [
                {"before": bid, "mode": br["mode"], "frames": br["frames"]}
                for bid, br in inserting_bridges.items()
            ],
            "overlap_switches": copy.deepcopy(parsed.overlap_switches),
        }
        spans = tracks.output_spans(track_doc)

        def timeline_to_output_frame(tl_frame: int) -> int:
            return int(tl_frame) + sum(
                sp["outputEnd"] - sp["outputStart"]
                for sp in spans
                if sp["bridgeId"] and sp["start"] <= tl_frame
            )

        v_track_defs = [t for t in (parsed.tracks or ()) if isinstance(t, dict) and t.get("type") == "video"]
        priority_by_track = {t["id"]: idx for idx, t in enumerate(v_track_defs)}
        placements_by_id = {p["id"]: dict(p) for p in tracks.placements(track_doc)}

        # Apply overlap_switches trimming & dissolve metadata on upper-track cutaways
        fade_in_by_box: dict[str, int] = {}
        fade_out_by_box: dict[str, int] = {}
        effective_tl_bounds: dict[str, list[int]] = {
            bid: [pl["start"], pl["end"], 0]  # [tl_start, tl_end, extra_src_offset]
            for bid, pl in placements_by_id.items()
        }
        for sw in parsed.overlap_switches:
            from_id = sw.get("from")
            to_id = sw.get("to")
            if from_id not in placements_by_id or to_id not in placements_by_id:
                continue
            p_from = placements_by_id[from_id]
            p_to = placements_by_id[to_id]
            pri_from = priority_by_track.get(p_from["track"], 0)
            pri_to = priority_by_track.get(p_to["track"], 0)
            at_f = int(sw["at"])
            fade_f = int(sw.get("fade") or 0)
            fade_start = at_f - (fade_f // 2)
            fade_end = at_f + ((fade_f + 1) // 2)

            if pri_to > pri_from:
                # Switching from lower track -> upper track cutaway (`to_id`)
                cur_s, cur_e, cur_off = effective_tl_bounds[to_id]
                if fade_start > cur_s and fade_start < cur_e:
                    delta = fade_start - cur_s
                    effective_tl_bounds[to_id] = [fade_start, cur_e, cur_off + delta]
                if fade_f > 0:
                    fade_in_by_box[to_id] = fade_f
            elif pri_from > pri_to:
                # Switching from upper track cutaway (`from_id`) -> lower track
                cur_s, cur_e, cur_off = effective_tl_bounds[from_id]
                if cur_s < fade_end < cur_e:
                    effective_tl_bounds[from_id] = [cur_s, fade_end, cur_off]
                if fade_f > 0:
                    fade_out_by_box[from_id] = fade_f

        # Zero-time edit bridges on same-track adjacent clips
        track_head_cuts: dict[str, int] = {}
        track_tail_cuts: dict[str, int] = {}
        track_edit_bridges: list[tuple[str, int, dict[str, Any]]] = []
        for after_id, eb in editing_bridges.items():
            if after_id in inserting_bridges or after_id not in placements_by_id:
                continue
            p_after = placements_by_id[after_id]
            before_id = tracks.predecessor(track_doc, after_id)
            if not before_id or before_id not in placements_by_id:
                continue
            b_bounds = effective_tl_bounds[before_id]
            a_bounds = effective_tl_bounds[after_id]
            if (b_bounds[1] - b_bounds[0]) > eb["left"] and (a_bounds[1] - a_bounds[0]) > eb["right"]:
                track_tail_cuts[before_id] = eb["left"]
                track_head_cuts[after_id] = eb["right"]
                track_edit_bridges.append((p_after["track"], p_after["start"] - eb["left"], eb))

        # Build per-lane items (Clips + Gaps) for each video track V1, V2, ...
        max_out_frame = max((sp["outputEnd"] for sp in spans), default=0)
        for lane_idx, tdef in enumerate(v_track_defs):
            tid = tdef["id"]
            raw_clips: list[dict[str, Any]] = []

            # Inserting bridges belonging to boxes on this track
            for bid, ins_br in inserting_bridges.items():
                if placements_by_id.get(bid, {}).get("track") != tid:
                    continue
                sp = next((s for s in spans if s["bridgeId"] == bid), None)
                if sp is None:
                    continue
                dur = sp["outputEnd"] - sp["outputStart"]
                raw_clips.append({
                    "kind": "clip",
                    "item_kind": "bridge",
                    "bridge_mode": ins_br["mode"],
                    "id": f"bridge:{bid}",
                    "box_id": bid,
                    "name": ins_br["name"],
                    "reel": ins_br["reel"],
                    "asset_id": ins_br["asset_id"],
                    "source_in": 0,
                    "duration": dur,
                    "record_in": sp["outputStart"],
                    "record_out": sp["outputEnd"],
                    "audio_enabled": bool(ins_br["has_audio"]) and not soundtrack_active,
                    "fade_in": 0,
                    "fade_out": 0,
                })

            # Zero-time edit bridges on this track
            for eb_tid, eb_tl_start, eb in track_edit_bridges:
                if eb_tid != tid:
                    continue
                out_s = timeline_to_output_frame(eb_tl_start)
                dur = eb["frames"]
                raw_clips.append({
                    "kind": "clip",
                    "item_kind": "bridge",
                    "bridge_mode": "edit",
                    "audio_mode": eb["audio_mode"],
                    "seam_mode": eb["seam_mode"],
                    "id": f"bridge:{eb['before']}",
                    "box_id": eb["before"],
                    "name": eb["name"],
                    "reel": eb["reel"],
                    "asset_id": eb["asset_id"],
                    "source_in": 0,
                    "duration": dur,
                    "record_in": out_s,
                    "record_out": out_s + dur,
                    "audio_enabled": (eb["audio_mode"] == "regenerate") and bool(eb["has_audio"]) and not soundtrack_active,
                    "fade_in": 0,
                    "fade_out": 0,
                })

            # Box clips on this track (split cleanly if an inserting bridge on another track punches time inside them)
            for box in parsed.boxes:
                if placements_by_id[box.id]["track"] != tid:
                    continue
                rb = resolved_boxes[box.id]
                tl_s, tl_e, sw_off = effective_tl_bounds[box.id]
                h_cut = track_head_cuts.get(box.id, 0)
                t_cut = track_tail_cuts.get(box.id, 0)
                tl_s += h_cut
                tl_e -= t_cut
                if tl_e <= tl_s:
                    continue
                base_src_in = rb["source_in"] + sw_off + h_cut
                consumed = 0
                piece_spans = [
                    sp for sp in spans
                    if sp["bridgeId"] is None and sp["end"] > tl_s and sp["start"] < tl_e
                ]
                for p_idx, sp in enumerate(piece_spans):
                    seg_tl_s = max(tl_s, sp["start"])
                    seg_tl_e = min(tl_e, sp["end"])
                    dur = seg_tl_e - seg_tl_s
                    if dur <= 0:
                        continue
                    out_s = sp["outputStart"] + (seg_tl_s - sp["start"])
                    raw_clips.append({
                        "kind": "clip",
                        "item_kind": "box",
                        "id": box.id if len(piece_spans) == 1 else f"{box.id}_part{p_idx + 1}",
                        "box_id": box.id,
                        "name": rb["name"],
                        "reel": rb["reel"],
                        "asset_id": rb["asset_id"],
                        "source_in": base_src_in + consumed,
                        "duration": dur,
                        "record_in": out_s,
                        "record_out": out_s + dur,
                        "audio_enabled": bool(rb["has_audio"]) and not soundtrack_active,
                        "authored_trim_in": rb["authored_trim_in"],
                        "authored_trim_out": rb["authored_trim_out"],
                        "using_stack": rb["using_stack"],
                        "patches_count": rb["patches_count"],
                        "fade_in": fade_in_by_box.get(box.id, 0) if p_idx == 0 else 0,
                        "fade_out": fade_out_by_box.get(box.id, 0) if p_idx == len(piece_spans) - 1 else 0,
                    })
                    consumed += dur

            raw_clips.sort(key=lambda c: c["record_in"])
            lane_items: list[dict[str, Any]] = []
            cur = 0
            for clip_it in raw_clips:
                if clip_it["record_in"] > cur:
                    gap_dur = clip_it["record_in"] - cur
                    lane_items.append({
                        "kind": "gap",
                        "name": "Gap",
                        "source_in": 0,
                        "duration": gap_dur,
                        "record_in": cur,
                        "record_out": clip_it["record_in"],
                    })
                lane_items.append(clip_it)
                cur = clip_it["record_out"]
                if cur > max_out_frame:
                    max_out_frame = cur

            video_tracks.append({
                "id": tid,
                "name": tdef.get("name") or f"V{lane_idx + 1}",
                "lane": lane_idx,
                "items": lane_items,
            })

        total_output_frames = max_out_frame
        if loop_trim and total_output_frames > 1:
            total_output_frames -= 1
            for vt in video_tracks:
                trimmed_items = []
                for it in vt["items"]:
                    if it["record_in"] >= total_output_frames:
                        continue
                    if it["record_out"] > total_output_frames:
                        it = dict(it)
                        it["duration"] = total_output_frames - it["record_in"]
                        it["record_out"] = total_output_frames
                    trimmed_items.append(it)
                vt["items"] = trimmed_items

        # Build flattened program edit list for single-track CMX3600 EDL (including overlap_switches cross-dissolves!)
        # and audio_coverage_parts for audio_windows.on_output
        program_events = _build_multitrack_program_events(
            video_tracks=video_tracks,
            total_output_frames=total_output_frames,
            resolved_boxes=resolved_boxes,
            audio_coverage_parts=audio_coverage_parts,
        )

    # Resolve timeline `audio_clips` (soundtrack & dialogue windows)
    audio_tracks_list: list[dict[str, Any]] = []
    if has_split_sync_audio and sync_audio_items and not soundtrack_active:
        audio_tracks_list.append({
            "id": "sync_audio",
            "name": "A1 (Sync Dialogue)",
            "slot": "sync",
            "role": "dialogue",
            "in_full_video": False,
            "items": sync_audio_items,
        })

    box_spans = rules.audio_box_spans(parsed) if parsed.boxes else []
    for a_idx, a_clip in enumerate(parsed.audio_clips):
        slot = a_clip.get("slot")
        if not isinstance(slot, str) or slot in parsed.disabled_refs:
            continue
        windows = audio_windows.resolve(a_clip, box_spans)
        if audio_coverage_parts:
            out_windows = audio_windows.on_output(a_clip, windows, audio_coverage_parts)
        else:
            out_windows = [
                {
                    "start": float(a_clip.get("start", 0.0)),
                    "source_start": float(a_clip.get("source_start", 0.0)),
                    "duration": float(a_clip.get("duration", 0.0)),
                }
            ]
        if not out_windows:
            continue

        file_desc = _resolve_audio_clip_descriptor(parsed, a_clip, base_manifest)
        abs_audio = _resolve_audio_descriptor_file(file_desc, folder, audio_roots)
        pref_audio_fn = (
            file_desc.get("filename")
            if isinstance(file_desc, dict) and isinstance(file_desc.get("filename"), str) and file_desc["filename"]
            else f"{slot}.wav"
        )
        max_src_end_frames = max(
            int(math.ceil((float(w["source_start"]) + float(w["duration"])) * FPS))
            for w in out_windows
        )
        asset_key = f"audio:{slot}"
        register_asset(
            asset_key=asset_key,
            name=os.path.basename(pref_audio_fn),
            kind="soundtrack" if a_clip.get("in_full_video") else "audio_clip",
            abs_path=abs_audio,
            preferred_filename=pref_audio_fn,
            media_frames=max(1, max_src_end_frames),
            has_video=False,
            has_audio=True,
            metadata={
                "slot": slot,
                "in_full_video": bool(a_clip.get("in_full_video")),
                "through_bridges": bool(a_clip.get("through_bridges")),
            },
        )

        a_items: list[dict[str, Any]] = []
        a_cur = 0
        reel_code = _edl_reel(slot, "AUD", a_idx + 1)
        for w_idx, win in enumerate(sorted(out_windows, key=lambda w: float(w["start"]))):
            rec_in = max(a_cur, int(round(float(win["start"]) * FPS)))
            dur_f = max(1, int(round(float(win["duration"]) * FPS)))
            src_in_f = max(0, int(round(float(win["source_start"]) * FPS)))
            if rec_in > a_cur:
                a_items.append({
                    "kind": "gap",
                    "name": "Gap",
                    "source_in": 0,
                    "duration": rec_in - a_cur,
                    "record_in": a_cur,
                    "record_out": rec_in,
                })
            a_items.append({
                "kind": "clip",
                "item_kind": "audio_clip",
                "id": f"{slot}_w{w_idx + 1}",
                "slot": slot,
                "name": f"{os.path.basename(pref_audio_fn)} ({slot})",
                "reel": reel_code,
                "asset_id": asset_key,
                "source_in": src_in_f,
                "duration": dur_f,
                "record_in": rec_in,
                "record_out": rec_in + dur_f,
                "source_start_sec": float(win["source_start"]),
                "duration_sec": float(win["duration"]),
            })
            a_cur = rec_in + dur_f

        audio_tracks_list.append({
            "id": a_clip.get("track") or f"audio_{slot}",
            "name": f"Audio ({slot})",
            "slot": slot,
            "role": "music" if a_clip.get("in_full_video") else "dialogue",
            "in_full_video": bool(a_clip.get("in_full_video")),
            "items": a_items,
        })

    # Resolve timeline `markers` onto output frame coordinates
    resolved_markers: list[dict[str, Any]] = []
    for m in parsed.markers:
        tl_f = int(m["frame"])
        out_f = timeline_to_output_frame(tl_f)
        label = str(m.get("label") or m["id"])
        color_hex = str(m.get("color") or "#4EA1F3")
        resolved_markers.append({
            "id": str(m["id"]),
            "timeline_frame": tl_f,
            "frame": out_f,
            "label": label,
            "color": color_hex,
            "otio_color": marker_color_to_otio(color_hex),
            "is_chapter": label.strip().lower().startswith("chapter"),
        })
    resolved_markers.sort(key=lambda m: (m["frame"], m["id"]))

    # Resolve `timed_text` and `text_lanes` captions onto output timeline seconds
    captions = _resolve_output_captions(
        parsed=parsed,
        box_spans=box_spans,
        audio_coverage_parts=audio_coverage_parts,
        timeline_to_output_frame=timeline_to_output_frame,
    )

    return {
        "title": seq_title,
        "slug": sanitize_slug(seq_title, "timeline"),
        "fps": FPS,
        "width": width,
        "height": height,
        "total_frames": int(total_output_frames),
        "record_start_frames": int(record_start_frames),
        "loop_trim": bool(loop_trim),
        "soundtrack_active": bool(soundtrack_active),
        "track_mode": parsed.tracks is not None,
        "overlap_switches": copy.deepcopy(parsed.overlap_switches),
        "assets": assets,
        "video_tracks": video_tracks,
        "program_events": program_events,
        "audio_tracks": audio_tracks_list,
        "markers": resolved_markers,
        "captions": captions,
        "raw_requires": list(raw_dict.get("requires") or ()) if isinstance(raw_dict, dict) else [],
    }


def _build_multitrack_program_events(
    *,
    video_tracks: list[dict[str, Any]],
    total_output_frames: int,
    resolved_boxes: dict[str, dict[str, Any]],
    audio_coverage_parts: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Flatten multi-track video lanes + fade_in/fade_out dissolves into a 1-track program list for CMX3600 EDL & audio coverage."""
    if total_output_frames <= 0 or not video_tracks:
        return []

    # Collect active clips across lanes sorted by lane index
    lane_clips: list[tuple[int, dict[str, Any]]] = []
    for vt in video_tracks:
        lane_no = int(vt["lane"])
        for it in vt["items"]:
            if it["kind"] == "clip" and it["duration"] > 0:
                lane_clips.append((lane_no, it))

    # Build frame-by-frame visible top clip (ignoring dissolve blend internals so dissolve transitions attach cleanly)
    boundaries = {0, total_output_frames}
    for _, cl in lane_clips:
        boundaries.add(max(0, min(total_output_frames, cl["record_in"])))
        boundaries.add(max(0, min(total_output_frames, cl["record_out"])))
    pts = sorted(boundaries)

    raw_spans: list[dict[str, Any]] = []
    for a, b in zip(pts, pts[1:]):
        if b <= a:
            continue
        covering = [
            (lane_no, cl)
            for lane_no, cl in lane_clips
            if cl["record_in"] <= a and cl["record_out"] >= b
        ]
        if not covering:
            audio_coverage_parts.append({"frames": b - a, "coverage": [], "inserted": False})
            continue
        covering.sort(key=lambda pair: pair[0])
        top_lane, top_clip = covering[-1]
        under_clip = covering[-2][1] if len(covering) >= 2 else None
        offset = a - top_clip["record_in"]
        dur = b - a
        is_ins = top_clip.get("item_kind") == "bridge" and top_clip.get("bridge_mode") in ("insert", "flf2va")
        box_id = top_clip.get("box_id")
        if is_ins:
            audio_coverage_parts.append({"frames": dur, "coverage": [], "inserted": True})
        elif box_id in resolved_boxes:
            rb = resolved_boxes[box_id]
            base_off = rb["authored_trim_in"] if rb["using_stack"] else 0
            audio_coverage_parts.append({
                "frames": dur,
                "coverage": [{"box": box_id, "first": base_off + top_clip["source_in"] + offset, "frames": dur}],
                "inserted": False,
            })
        else:
            audio_coverage_parts.append({"frames": dur, "coverage": [], "inserted": False})

        fade = 0
        from_under = None
        if offset == 0 and top_clip.get("fade_in", 0) > 0 and under_clip is not None:
            fade = int(top_clip["fade_in"])
            u_off = a - under_clip["record_in"]
            from_under = {**under_clip, "source_in": under_clip["source_in"] + u_off}
        elif raw_spans and raw_spans[-1]["orig_clip"] is not top_clip:
            prev_orig = raw_spans[-1]["orig_clip"]
            if prev_orig.get("record_out") == a and prev_orig.get("fade_out", 0) > 0:
                fade = int(prev_orig["fade_out"])

        clip_slice = {
            **top_clip,
            "source_in": top_clip["source_in"] + offset,
            "duration": dur,
            "record_in": a,
            "record_out": b,
        }
        if (
            raw_spans
            and fade == 0
            and raw_spans[-1]["orig_clip"] is top_clip
            and raw_spans[-1]["clip"]["record_out"] == a
        ):
            raw_spans[-1]["clip"]["duration"] += dur
            raw_spans[-1]["clip"]["record_out"] = b
        else:
            raw_spans.append({
                "orig_clip": top_clip,
                "clip": clip_slice,
                "fade": fade,
                "from_clip": from_under,
            })

    events: list[dict[str, Any]] = []
    for idx, sp in enumerate(raw_spans):
        fade = sp["fade"]
        if fade > 0 and (sp["from_clip"] is not None or idx > 0):
            from_cl = sp["from_clip"]
            if from_cl is None and idx > 0:
                prev_c = raw_spans[idx - 1]["clip"]
                from_cl = {**prev_c, "source_in": prev_c["source_in"] + prev_c["duration"]}
            events.append({
                "kind": "dissolve",
                "clip": sp["clip"],
                "fade": min(fade, sp["clip"]["duration"]),
                "from_clip": from_cl,
            })
        else:
            events.append({
                "kind": "cut",
                "clip": sp["clip"],
                "fade": 0,
                "from_clip": None,
            })
    return events


def _resolve_output_captions(
    *,
    parsed: rules.Timeline,
    box_spans: list[dict[str, Any]],
    audio_coverage_parts: list[dict[str, Any]],
    timeline_to_output_frame,
) -> list[dict[str, Any]]:
    """Project `timed_text` and `text_lanes` cues onto output timeline coordinates."""
    attachments: list[tuple[str, dict[str, Any]]] = []
    seen_hashes: set[str] = set()
    candidates: list[tuple[str, dict[str, Any]]] = []
    if isinstance(parsed.timed_text, dict) and parsed.timed_text.get("enabled", True):
        candidates.append(("Captions", parsed.timed_text))
    for l_idx, lane in enumerate(parsed.text_lanes or ()):
        if isinstance(lane, dict) and lane.get("enabled", True):
            candidates.append((str(lane.get("track") or f"Text {l_idx + 1}"), lane))

    for lane_name, att in candidates:
        sig = hashlib.sha1(
            json.dumps(
                [att.get("audio_slot"), att.get("start"), att.get("source_start"), att.get("duration"), att.get("cues")],
                sort_keys=True,
            ).encode("utf-8")
        ).hexdigest()
        if sig not in seen_hashes:
            seen_hashes.add(sig)
            attachments.append((lane_name, att))

    cues_out: list[dict[str, Any]] = []
    for lane_name, att in attachments:
        raw_cues = att.get("cues") or ()
        if not raw_cues:
            continue
        windows: list[dict[str, Any]] = []
        if att.get("sync_audio"):
            src_clip = next((c for c in parsed.audio_clips if c.get("slot") == att.get("audio_slot")), None)
            if src_clip is not None:
                resolved_w = audio_windows.resolve(src_clip, box_spans)
                if audio_coverage_parts:
                    windows = audio_windows.on_output(src_clip, resolved_w, audio_coverage_parts)
                else:
                    windows = [
                        {
                            "start": float(src_clip["start"]),
                            "source_start": float(src_clip["source_start"]),
                            "duration": float(src_clip["duration"]),
                        }
                    ]
        if not windows:
            eff = timed_text.clock(att, parsed.audio_clips)
            tl_start_f = int(round(float(eff["start"]) * FPS))
            out_start_sec = timeline_to_output_frame(tl_start_f) / float(FPS) + (float(eff["start"]) - tl_start_f / float(FPS))
            windows = [
                {
                    "start": max(0.0, out_start_sec),
                    "source_start": float(eff["source_start"]),
                    "duration": float(eff["duration"]),
                }
            ]

        for win in windows:
            w_src_s = float(win["source_start"])
            w_src_e = w_src_s + float(win["duration"])
            w_out_s = float(win["start"])
            for item in raw_cues:
                c_s = max(float(item["start"]), w_src_s)
                c_e = min(float(item["end"]), w_src_e)
                text_val = str(item.get("text") or "").strip()
                if c_e > c_s + 1e-6 and text_val:
                    out_s = max(0.0, w_out_s + (c_s - w_src_s))
                    out_e = max(out_s + 1.0 / FPS, w_out_s + (c_e - w_src_s))
                    start_f = max(0, int(round(out_s * FPS)))
                    end_f = max(start_f + 1, int(round(out_e * FPS)))
                    cues_out.append({
                        "id": str(item.get("id") or f"cue{len(cues_out) + 1}"),
                        "lane": lane_name,
                        "text": text_val,
                        "start_sec": round(out_s, 4),
                        "end_sec": round(out_e, 4),
                        "start_frame": start_f,
                        "end_frame": end_f,
                    })

    cues_out.sort(key=lambda c: (c["start_sec"], c["end_sec"], c["id"]))
    for idx, cue in enumerate(cues_out, 1):
        cue["index"] = idx
    return cues_out


def export_srt(model: dict[str, Any]) -> str:
    """Format timeline ``timed_text`` / ``text_lanes`` cues as standard UTF-8 SubRip (``.srt``)."""
    blocks: list[str] = []
    for idx, cue in enumerate(model.get("captions") or (), 1):
        t0 = seconds_to_srt_tc(cue["start_sec"])
        t1 = seconds_to_srt_tc(cue["end_sec"])
        blocks.append(f"{idx}\n{t0} --> {t1}\n{cue['text']}")
    return ("\n\n".join(blocks) + "\n") if blocks else ""


def export_fcpxml(model: dict[str, Any], *, relative_media: bool = False) -> str:
    """Serialize a canonical Studio NLE sequence model as FCPXML 1.10 (``.fcpxml``)."""
    fps = int(model["fps"])
    total_frames = int(model["total_frames"])
    assets = model["assets"]
    video_tracks = model["video_tracks"]
    audio_tracks_list = model["audio_tracks"]
    markers = model["markers"]
    captions = model["captions"]

    has_any_dissolve = any(
        it.get("kind") == "clip" and (it.get("fade_in", 0) > 0 or it.get("fade_out", 0) > 0)
        for vt in video_tracks
        for it in vt["items"]
    )

    root = ET.Element("fcpxml", {"version": "1.10"})
    resources = ET.SubElement(root, "resources")
    ET.SubElement(
        resources,
        "format",
        {
            "id": "r1",
            "name": f"FFVideoFormat{model['height']}p{fps}",
            "frameDuration": f"1/{fps}s",
            "width": str(model["width"]),
            "height": str(model["height"]),
            "colorSpace": "1-1-1 (Rec. 709)",
        },
    )
    dissolve_res_id = "r_dissolve"
    if has_any_dissolve:
        ET.SubElement(
            resources,
            "effect",
            {
                "id": dissolve_res_id,
                "name": "Cross Dissolve",
                "uid": ".../Effects.localized/Dissolves.localized/Cross Dissolve.localized/Cross Dissolve.motn",
            },
        )

    for asset in assets.values():
        uid_seed = f"h3c:{model['slug']}:{asset['id']}:{asset['archive_filename']}"
        uid = hashlib.md5(uid_seed.encode("utf-8")).hexdigest().upper()
        attrs = {
            "id": asset["res_id"],
            "name": asset["name"],
            "uid": uid,
            "start": "0s",
            "duration": fcpxml_time(asset["media_frames"], fps),
            "hasVideo": "1" if asset["has_video"] else "0",
            "hasAudio": "1" if asset["has_audio"] else "0",
            "audioSources": "1" if asset["has_audio"] else "0",
            "audioChannels": "2" if asset["has_audio"] else "0",
            "audioRate": "48000" if asset["has_audio"] else "0",
        }
        if asset["has_video"]:
            attrs["format"] = "r1"
        asset_el = ET.SubElement(resources, "asset", attrs)
        ET.SubElement(
            asset_el,
            "media-rep",
            {
                "kind": "original-media",
                "src": _asset_file_uri(asset["abs_path"], asset["archive_path"], relative_media=relative_media),
            },
        )

    library = ET.SubElement(root, "library")
    event = ET.SubElement(library, "event", {"name": "H3 Continuity Studio"})
    project = ET.SubElement(event, "project", {"name": model["title"]})
    sequence = ET.SubElement(
        project,
        "sequence",
        {
            "format": "r1",
            "duration": fcpxml_time(total_frames, fps),
            "tcStart": "0s",
            "tcFormat": "NDF",
            "audioLayout": "stereo",
            "audioRate": "48k",
        },
    )
    spine = ET.SubElement(sequence, "spine")

    primary_items = list(video_tracks[0]["items"]) if video_tracks else []
    # Ensure primary spine spans full `total_frames` so trailing cutaways/audio/markers always have a valid anchor
    p_end = primary_items[-1]["record_out"] if primary_items else 0
    if total_frames > p_end:
        primary_items.append({
            "kind": "gap",
            "name": "Gap",
            "source_in": 0,
            "duration": total_frames - p_end,
            "record_in": p_end,
            "record_out": total_frames,
        })

    primary_anchors: list[tuple[int, int, int, ET.Element]] = []
    for it in primary_items:
        dur = it["duration"]
        if dur <= 0:
            continue
        rec_in = it["record_in"]
        src_in = it.get("source_in", 0)
        if it["kind"] == "gap":
            el = ET.SubElement(
                spine,
                "gap",
                {
                    "name": "Gap",
                    "offset": fcpxml_time(rec_in, fps),
                    "start": "0s",
                    "duration": fcpxml_time(dur, fps),
                },
            )
            primary_anchors.append((rec_in, it["record_out"], 0, el))
        else:
            asset = assets[it["asset_id"]]
            clip_attrs = {
                "ref": asset["res_id"],
                "offset": fcpxml_time(rec_in, fps),
                "name": it["name"],
                "start": fcpxml_time(src_in, fps),
                "duration": fcpxml_time(dur, fps),
                "tcFormat": "NDF",
            }
            if asset["has_audio"]:
                clip_attrs["audioRole"] = "dialogue"
                if not it.get("audio_enabled", True):
                    # Mute embedded clip audio cleanly when master soundtrack or split sync audio replaces it
                    clip_attrs["enabled"] = "1"
            el = ET.SubElement(spine, "asset-clip", clip_attrs)
            if asset["has_audio"] and not it.get("audio_enabled", True):
                ET.SubElement(el, "adjust-volume", {"amount": "-96dB"})
            primary_anchors.append((rec_in, it["record_out"], src_in, el))

    def find_anchor(out_frame: int) -> tuple[ET.Element, int]:
        """Locate the primary spine element covering ``out_frame`` and return ``(element, parent_local_frames)``."""
        if not primary_anchors:
            gap_el = ET.SubElement(spine, "gap", {"name": "Gap", "offset": "0s", "start": "0s", "duration": fcpxml_time(max(1, total_frames), fps)})
            primary_anchors.append((0, max(1, total_frames), 0, gap_el))
        for a_start, a_end, a_src_in, a_el in primary_anchors:
            if a_start <= out_frame < a_end:
                return a_el, a_src_in + (out_frame - a_start)
        a_start, _, a_src_in, a_el = primary_anchors[-1]
        return a_el, a_src_in + max(0, out_frame - a_start)

    # Attach secondary video lanes (`V2` -> lane="1", `V3` -> lane="2", ...) with optional secondary storyline dissolves
    for vt in video_tracks[1:]:
        lane_num = int(vt["lane"])
        for it in vt["items"]:
            if it["kind"] != "clip" or it["duration"] <= 0:
                continue
            parent_el, parent_local_f = find_anchor(it["record_in"])
            asset = assets[it["asset_id"]]
            fi = int(it.get("fade_in") or 0)
            fo = int(it.get("fade_out") or 0)
            if fi > 0 or fo > 0:
                sec_spine = ET.SubElement(
                    parent_el,
                    "spine",
                    {
                        "lane": str(lane_num),
                        "offset": fcpxml_time(parent_local_f, fps),
                    },
                )
                if fi > 0:
                    tr_in = ET.SubElement(
                        sec_spine,
                        "transition",
                        {
                            "name": "Cross Dissolve",
                            "offset": "0s",
                            "duration": fcpxml_time(min(fi, it["duration"]), fps),
                        },
                    )
                    ET.SubElement(tr_in, "filter-video", {"ref": dissolve_res_id, "name": "Cross Dissolve"})
                c_el = ET.SubElement(
                    sec_spine,
                    "asset-clip",
                    {
                        "ref": asset["res_id"],
                        "offset": "0s",
                        "name": it["name"],
                        "start": fcpxml_time(it["source_in"], fps),
                        "duration": fcpxml_time(it["duration"], fps),
                        "tcFormat": "NDF",
                    },
                )
                if asset["has_audio"] and not it.get("audio_enabled", True):
                    ET.SubElement(c_el, "adjust-volume", {"amount": "-96dB"})
                if fo > 0:
                    fo_clamped = min(fo, it["duration"])
                    tr_out = ET.SubElement(
                        sec_spine,
                        "transition",
                        {
                            "name": "Cross Dissolve",
                            "offset": fcpxml_time(it["duration"] - fo_clamped, fps),
                            "duration": fcpxml_time(fo_clamped, fps),
                        },
                    )
                    ET.SubElement(tr_out, "filter-video", {"ref": dissolve_res_id, "name": "Cross Dissolve"})
            else:
                c_el = ET.SubElement(
                    parent_el,
                    "asset-clip",
                    {
                        "ref": asset["res_id"],
                        "lane": str(lane_num),
                        "offset": fcpxml_time(parent_local_f, fps),
                        "name": it["name"],
                        "start": fcpxml_time(it["source_in"], fps),
                        "duration": fcpxml_time(it["duration"], fps),
                        "tcFormat": "NDF",
                    },
                )
                if asset["has_audio"] and not it.get("audio_enabled", True):
                    ET.SubElement(c_el, "adjust-volume", {"amount": "-96dB"})

    # Attach dedicated audio tracks (`lane="-1"`, `lane="-2"`, ...)
    for a_idx, atrack in enumerate(audio_tracks_list, 1):
        neg_lane = -a_idx
        role = atrack.get("role") or "music"
        for it in atrack["items"]:
            if it["kind"] != "clip" or it["duration"] <= 0:
                continue
            parent_el, parent_local_f = find_anchor(it["record_in"])
            asset = assets[it["asset_id"]]
            ET.SubElement(
                parent_el,
                "asset-clip",
                {
                    "ref": asset["res_id"],
                    "lane": str(neg_lane),
                    "offset": fcpxml_time(parent_local_f, fps),
                    "name": it["name"],
                    "start": fcpxml_time(it["source_in"], fps),
                    "duration": fcpxml_time(it["duration"], fps),
                    "audioRole": role,
                },
            )

    # Attach captions (`<caption>` connected elements on caption lane 1)
    for cue in captions:
        dur_f = max(1, cue["end_frame"] - cue["start_frame"])
        parent_el, parent_local_f = find_anchor(cue["start_frame"])
        cap_el = ET.SubElement(
            parent_el,
            "caption",
            {
                "lane": "1",
                "offset": fcpxml_time(parent_local_f, fps),
                "name": cue["text"][:48],
                "start": "0s",
                "duration": fcpxml_time(dur_f, fps),
                "role": "iTT?captionFormat=ITT.en",
            },
        )
        txt_el = ET.SubElement(cap_el, "text")
        ts_el = ET.SubElement(txt_el, "text-style", {"ref": f"ts{cue['index']}"})
        ts_el.text = cue["text"]

    # Attach timeline markers (in FCPXML 1.10 DTD order: markers follow connected clips inside parent spine element)
    for m in markers:
        parent_el, parent_local_f = find_anchor(m["frame"])
        if m["is_chapter"]:
            ET.SubElement(
                parent_el,
                "chapter-marker",
                {
                    "start": fcpxml_time(parent_local_f, fps),
                    "duration": f"1/{fps}s",
                    "value": m["label"],
                    "posterOffset": "0s",
                },
            )
        else:
            ET.SubElement(
                parent_el,
                "marker",
                {
                    "start": fcpxml_time(parent_local_f, fps),
                    "duration": f"1/{fps}s",
                    "value": m["label"],
                },
            )

    ET.indent(root, space="  ")
    xml_body = ET.tostring(root, encoding="unicode")
    return f'<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE fcpxml>\n{xml_body}\n'


def export_otio(model: dict[str, Any], *, relative_media: bool = False) -> str:
    """Serialize a canonical Studio NLE sequence model as OpenTimelineIO ``Timeline.1`` JSON (``.otio``)."""
    rate = float(model["fps"])
    assets = model["assets"]

    def make_media_ref(asset_id: str) -> dict[str, Any]:
        asset = assets[asset_id]
        return {
            "OTIO_SCHEMA": "ExternalReference.1",
            "available_range": otio_range(0, asset["media_frames"], rate),
            "metadata": {
                "h3c": {
                    "asset_id": asset["id"],
                    "kind": asset["kind"],
                    "exists": asset["exists"],
                }
            },
            "name": asset["name"],
            "target_url": _otio_target_url(asset["abs_path"], asset["archive_path"], relative_media=relative_media),
        }

    def make_gap(duration_frames: int, name: str = "") -> dict[str, Any]:
        return {
            "OTIO_SCHEMA": "Gap.1",
            "effects": [],
            "markers": [],
            "metadata": {},
            "name": name,
            "source_range": otio_range(0, duration_frames, rate),
        }

    def make_transition(name: str, in_frames: int, out_frames: int) -> dict[str, Any]:
        return {
            "OTIO_SCHEMA": "Transition.1",
            "in_offset": otio_time(in_frames, rate),
            "metadata": {},
            "name": name,
            "out_offset": otio_time(out_frames, rate),
            "transition_type": "SMPTE_Dissolve",
        }

    otio_tracks: list[dict[str, Any]] = []

    for vt in model["video_tracks"]:
        children: list[dict[str, Any]] = []
        items = [dict(x) for x in vt["items"]]
        for idx in range(len(items)):
            it = items[idx]
            if it["duration"] <= 0:
                continue
            if it["kind"] == "gap":
                children.append(make_gap(it["duration"]))
                continue

            fi = int(it.get("fade_in") or 0)
            fo = int(it.get("fade_out") or 0)
            src_in = int(it["source_in"])
            dur = int(it["duration"])

            # In OTIO, a Transition.1 has 0 track duration and overlaps adjacent items around their cut point.
            # If leading Gap precedes a faded-in cutaway clip, extend Gap to the dissolve midpoint (`in_f`) and
            # advance Clip start by `in_f` so total Track duration and blend window `[rec_in, rec_in + fi)` stay exact!
            emit_leading_tr = None
            if fi > 0 and fi < dur:
                in_f = fi // 2
                out_f = fi - in_f
                if children and children[-1]["OTIO_SCHEMA"] == "Gap.1" and (src_in + in_f) >= in_f:
                    prev_gap_dur = int(round(children[-1]["source_range"]["duration"]["value"]))
                    children[-1]["source_range"] = otio_range(0, prev_gap_dur + in_f, rate)
                    src_in += in_f
                    dur -= in_f
                    emit_leading_tr = make_transition("Cross Dissolve", in_f, out_f)
                elif not children:
                    emit_leading_tr = make_transition("Cross Dissolve", 0, fi)

            emit_trailing_tr = None
            trailing_gap_add = 0
            if fo > 0 and fo < dur:
                in_f = fo // 2
                out_f = fo - in_f
                next_is_gap = (idx + 1 < len(items) and items[idx + 1]["kind"] == "gap")
                if next_is_gap or idx + 1 == len(items):
                    dur -= out_f
                    trailing_gap_add = out_f
                    emit_trailing_tr = make_transition("Cross Dissolve", in_f, out_f)

            if emit_leading_tr is not None:
                children.append(emit_leading_tr)

            clip_meta: dict[str, Any] = {
                "item_kind": it.get("item_kind", "box"),
                "box_id": it.get("box_id"),
                "audio_enabled": bool(it.get("audio_enabled", True)),
            }
            if "bridge_mode" in it:
                clip_meta["bridge_mode"] = it["bridge_mode"]
            if "authored_trim_in" in it:
                clip_meta["authored_trim_in"] = it["authored_trim_in"]
                clip_meta["authored_trim_out"] = it["authored_trim_out"]
            if it.get("using_stack"):
                clip_meta["using_stack"] = True
                clip_meta["patches_count"] = it.get("patches_count", 0)

            children.append({
                "OTIO_SCHEMA": "Clip.1",
                "effects": [],
                "markers": [],
                "media_reference": make_media_ref(it["asset_id"]),
                "metadata": {"h3c": clip_meta},
                "name": it["name"],
                "source_range": otio_range(src_in, dur, rate),
            })

            if emit_trailing_tr is not None:
                children.append(emit_trailing_tr)
                if trailing_gap_add > 0:
                    if idx + 1 < len(items) and items[idx + 1]["kind"] == "gap":
                        items[idx + 1]["duration"] += trailing_gap_add
                    else:
                        children.append(make_gap(trailing_gap_add))

        otio_tracks.append({
            "OTIO_SCHEMA": "Track.1",
            "children": children,
            "effects": [],
            "kind": "Video",
            "markers": [],
            "metadata": {"h3c": {"track_id": vt["id"], "lane": vt["lane"]}},
            "name": vt["name"],
            "source_range": None,
        })

    for atrack in model["audio_tracks"]:
        a_children: list[dict[str, Any]] = []
        for it in atrack["items"]:
            if it["duration"] <= 0:
                continue
            if it["kind"] == "gap":
                a_children.append(make_gap(it["duration"]))
            else:
                a_children.append({
                    "OTIO_SCHEMA": "Clip.1",
                    "effects": [],
                    "markers": [],
                    "media_reference": make_media_ref(it["asset_id"]),
                    "metadata": {
                        "h3c": {
                            "slot": atrack["slot"],
                            "role": atrack["role"],
                            "in_full_video": atrack["in_full_video"],
                        }
                    },
                    "name": it["name"],
                    "source_range": otio_range(it["source_in"], it["duration"], rate),
                })
        otio_tracks.append({
            "OTIO_SCHEMA": "Track.1",
            "children": a_children,
            "effects": [],
            "kind": "Audio",
            "markers": [],
            "metadata": {
                "h3c": {
                    "track_id": atrack["id"],
                    "slot": atrack["slot"],
                    "role": atrack["role"],
                    "in_full_video": atrack["in_full_video"],
                }
            },
            "name": atrack["name"],
            "source_range": None,
        })

    otio_markers = [
        {
            "OTIO_SCHEMA": "Marker.2",
            "color": m["otio_color"],
            "marked_range": otio_range(m["frame"], 1, rate),
            "metadata": {
                "h3c": {
                    "id": m["id"],
                    "color": m["color"],
                    "timeline_frame": m["timeline_frame"],
                    "is_chapter": m["is_chapter"],
                }
            },
            "name": m["label"],
        }
        for m in model["markers"]
    ]

    doc = {
        "OTIO_SCHEMA": "Timeline.1",
        "global_start_time": otio_time(0, rate),
        "metadata": {
            "h3c": {
                "generator": "H3 Continuity Studio",
                "fps": model["fps"],
                "width": model["width"],
                "height": model["height"],
                "total_frames": model["total_frames"],
                "track_mode": model["track_mode"],
                "overlap_switches": model["overlap_switches"],
                "captions": model["captions"],
            }
        },
        "name": model["title"],
        "tracks": {
            "OTIO_SCHEMA": "Stack.1",
            "children": otio_tracks,
            "effects": [],
            "markers": otio_markers,
            "metadata": {},
            "name": "tracks",
            "source_range": None,
        },
    }
    return json.dumps(doc, indent=2, ensure_ascii=False) + "\n"


def export_edl(model: dict[str, Any], *, relative_media: bool = False) -> str:
    """Serialize a canonical Studio NLE sequence model as CMX 3600 24fps Non-Drop-Frame EDL (``.edl``)."""
    fps = int(model["fps"])
    rec_origin = int(model["record_start_frames"])
    assets = model["assets"]
    markers = list(model["markers"])
    captions = list(model["captions"])

    title_clean = re.sub(r"[\r\n]+", " ", model["title"]).strip()[:70] or "H3 Continuity Timeline"
    lines = [
        f"TITLE: {title_clean}",
        "FCM: NON-DROP FRAME",
        "",
    ]

    used_marker_ids: set[str] = set()
    used_caption_ids: set[int] = set()
    event_num = 0

    for ev in model["program_events"]:
        clip = ev["clip"]
        if clip["duration"] <= 0:
            continue
        event_num += 1
        ev_str = f"{event_num:03d}"
        asset = assets[clip["asset_id"]]
        chan = "AA/V" if clip.get("audio_enabled", True) and asset["has_audio"] else "V"
        rec_in = rec_origin + int(clip["record_in"])
        rec_out = rec_origin + int(clip["record_out"])
        src_in = int(clip["source_in"])
        src_out = src_in + int(clip["duration"])
        src_file = asset["archive_path"] if (relative_media or not asset["abs_path"]) else asset["filename"]

        if ev["kind"] == "dissolve" and ev.get("from_clip") is not None and int(ev["fade"]) > 0:
            from_cl = ev["from_clip"]
            from_asset = assets[from_cl["asset_id"]]
            from_src = int(from_cl["source_in"])
            fade_f = int(ev["fade"])
            lines.append(
                f"{ev_str}  {from_cl['reel']:<8} {chan:<5} C        "
                f"{frames_to_tc(from_src, fps)} {frames_to_tc(from_src, fps)} "
                f"{frames_to_tc(rec_in, fps)} {frames_to_tc(rec_in, fps)}"
            )
            lines.append(
                f"{ev_str}  {clip['reel']:<8} {chan:<5} D    {fade_f:03d} "
                f"{frames_to_tc(src_in, fps)} {frames_to_tc(src_out, fps)} "
                f"{frames_to_tc(rec_in, fps)} {frames_to_tc(rec_out, fps)}"
            )
            lines.append(f"* FROM CLIP NAME: {from_asset['filename']}")
            lines.append(f"* TO CLIP NAME: {asset['filename']}")
            lines.append(f"* SOURCE FILE: {src_file}")
        else:
            lines.append(
                f"{ev_str}  {clip['reel']:<8} {chan:<5} C        "
                f"{frames_to_tc(src_in, fps)} {frames_to_tc(src_out, fps)} "
                f"{frames_to_tc(rec_in, fps)} {frames_to_tc(rec_out, fps)}"
            )
            lines.append(f"* FROM CLIP NAME: {asset['filename']}")
            lines.append(f"* SOURCE FILE: {src_file}")

        for m in markers:
            if m["id"] not in used_marker_ids and clip["record_in"] <= m["frame"] < clip["record_out"]:
                used_marker_ids.add(m["id"])
                loc_tc = frames_to_tc(rec_origin + m["frame"], fps)
                lines.append(f"* LOC: {loc_tc} {m['otio_color']:<7} {m['label']}")

        for cue in captions:
            if cue["index"] not in used_caption_ids and clip["record_in"] <= cue["start_frame"] < clip["record_out"]:
                used_caption_ids.add(cue["index"])
                c0 = frames_to_tc(rec_origin + cue["start_frame"], fps)
                c1 = frames_to_tc(rec_origin + cue["end_frame"], fps)
                one_line = re.sub(r"\s+", " ", cue["text"]).strip()
                lines.append(f"* SUBTITLE: {c0} - {c1} {one_line}")

        lines.append("")

    # Emit remaining markers if past end of video events
    for m in markers:
        if m["id"] not in used_marker_ids:
            loc_tc = frames_to_tc(rec_origin + m["frame"], fps)
            lines.append(f"* LOC: {loc_tc} {m['otio_color']:<7} {m['label']}")

    # Emit separate audio track events (`A`, `A2`, `A3`, `A4`)
    audio_chan_codes = ("AA", "A2", "A3", "A4")
    for a_idx, atrack in enumerate(model["audio_tracks"]):
        chan_code = audio_chan_codes[min(a_idx, len(audio_chan_codes) - 1)]
        for it in atrack["items"]:
            if it["kind"] != "clip" or it["duration"] <= 0:
                continue
            event_num += 1
            ev_str = f"{event_num:03d}"
            asset = assets[it["asset_id"]]
            src_in = int(it["source_in"])
            src_out = src_in + int(it["duration"])
            rec_in = rec_origin + int(it["record_in"])
            rec_out = rec_origin + int(it["record_out"])
            src_file = asset["archive_path"] if (relative_media or not asset["abs_path"]) else asset["filename"]
            lines.append(
                f"{ev_str}  {it['reel']:<8} {chan_code:<5} C        "
                f"{frames_to_tc(src_in, fps)} {frames_to_tc(src_out, fps)} "
                f"{frames_to_tc(rec_in, fps)} {frames_to_tc(rec_out, fps)}"
            )
            lines.append(f"* FROM CLIP NAME: {asset['filename']}")
            lines.append(f"* SOURCE FILE: {src_file}")
            lines.append(f"* AUDIO TRACK: {atrack['name']} ({atrack['role']})")
            lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def _write_zip_archive(
    zf: zipfile.ZipFile,
    model: dict[str, Any],
    *,
    include_media: bool,
    slug: str,
) -> tuple[list[str], dict[str, Any]]:
    fcpxml_str = export_fcpxml(model, relative_media=True)
    otio_str = export_otio(model, relative_media=True)
    edl_str = export_edl(model, relative_media=True)
    srt_str = export_srt(model)

    zf.writestr(f"{slug}.fcpxml", fcpxml_str.encode("utf-8"), compress_type=zipfile.ZIP_DEFLATED)
    zf.writestr(f"{slug}.otio", otio_str.encode("utf-8"), compress_type=zipfile.ZIP_DEFLATED)
    zf.writestr(f"{slug}.edl", edl_str.encode("utf-8"), compress_type=zipfile.ZIP_DEFLATED)
    zf.writestr(f"{slug}.srt", srt_str.encode("utf-8"), compress_type=zipfile.ZIP_DEFLATED)

    media_entries: list[dict[str, Any]] = []
    written_archive_paths: set[str] = set()
    bundled_count = 0

    for asset in model["assets"].values():
        arc_path = asset["archive_path"]
        abs_path = asset["abs_path"]
        bundled = False
        size_bytes = None
        sha256_hex = None
        if abs_path and os.path.isfile(abs_path):
            try:
                st = os.stat(abs_path)
                size_bytes = int(st.st_size)
            except OSError:
                size_bytes = None
            if include_media:
                if arc_path not in written_archive_paths:
                    ext = os.path.splitext(arc_path)[1].lower()
                    ctype = zipfile.ZIP_STORED if ext in _COMPRESSED_EXTS else zipfile.ZIP_DEFLATED
                    hasher = hashlib.sha256()
                    with zf.open(arc_path, "w") as dest_stream, open(abs_path, "rb") as src_stream:
                        while True:
                            chunk = src_stream.read(1024 * 1024)
                            if not chunk:
                                break
                            hasher.update(chunk)
                            dest_stream.write(chunk)
                    sha256_hex = hasher.hexdigest()
                    written_archive_paths.add(arc_path)
                    bundled_count += 1
                bundled = True

        media_entries.append({
            "id": asset["id"],
            "name": asset["name"],
            "kind": asset["kind"],
            "archive_path": arc_path,
            "original_filename": asset["filename"],
            "exists_on_host": bool(asset["exists"]),
            "bundled": bundled,
            "size": size_bytes,
            "sha256": sha256_hex,
            "media_frames": asset["media_frames"],
            "fps": asset["fps"],
            "has_video": asset["has_video"],
            "has_audio": asset["has_audio"],
            "metadata": asset["metadata"],
        })

    relocation_manifest = {
        "version": 1,
        "generator": "H3 Continuity Studio",
        "title": model["title"],
        "slug": slug,
        "fps": model["fps"],
        "width": model["width"],
        "height": model["height"],
        "total_frames": model["total_frames"],
        "include_media": bool(include_media),
        "bundled_media_files": bundled_count,
        "interchange_files": {
            "fcpxml": f"{slug}.fcpxml",
            "otio": f"{slug}.otio",
            "edl": f"{slug}.edl",
            "srt": f"{slug}.srt",
        },
        "media": media_entries,
    }
    zf.writestr(
        "media/manifest.json",
        (json.dumps(relocation_manifest, indent=2, ensure_ascii=False) + "\n").encode("utf-8"),
        compress_type=zipfile.ZIP_DEFLATED,
    )
    return list(zf.namelist()), relocation_manifest


def model_summary(model: dict[str, Any]) -> dict[str, Any]:
    v_clip_count = sum(
        1 for vt in model["video_tracks"] for it in vt["items"] if it["kind"] == "clip" and it.get("item_kind") == "box"
    )
    bridge_count = sum(
        1 for vt in model["video_tracks"] for it in vt["items"] if it["kind"] == "clip" and it.get("item_kind") == "bridge"
    )
    return {
        "title": model["title"],
        "fps": model["fps"],
        "width": model["width"],
        "height": model["height"],
        "total_frames": model["total_frames"],
        "duration_seconds": round(model["total_frames"] / float(model["fps"]), 4),
        "video_tracks": len(model["video_tracks"]),
        "audio_tracks": len(model["audio_tracks"]),
        "clips": v_clip_count,
        "bridges": bridge_count,
        "overlap_switches": len(model["overlap_switches"]),
        "markers": len(model["markers"]),
        "captions": len(model["captions"]),
        "assets": len(model["assets"]),
        "online_assets": sum(1 for a in model["assets"].values() if a["exists"]),
    }


def export_timeline(
    timeline: dict[str, Any] | str | rules.Timeline,
    *,
    format: str = "fcpxml",
    include_media: bool = False,
    folder: str | None = None,
    manifest: dict[str, Any] | None = None,
    settings: dict[str, Any] | None = None,
    title: str | None = None,
    slug: str | None = None,
    materialize_stacks: bool = False,
    audio_roots: dict[str, str] | None = None,
    output_path: str | Path | None = None,
    return_bytes: bool = False,
) -> dict[str, Any]:
    """Export a Studio timeline into ``fcpxml``, ``otio``, ``edl``, or ``zip`` and optionally write ``output_path``."""
    fmt = (format or "").strip().lower() if isinstance(format, str) else ""
    if fmt not in FORMATS:
        raise ValueError(f"Unsupported NLE export format {format!r}; choose one of {', '.join(FORMATS)}.")
    if not isinstance(include_media, bool):
        raise ValueError("include_media must be a boolean.")

    model = build_nle_sequence(
        timeline,
        folder=folder,
        manifest=manifest,
        settings=settings,
        title=title,
        materialize_stacks=materialize_stacks,
        audio_roots=audio_roots,
    )
    file_slug = sanitize_slug(slug or model["slug"], "timeline")
    ext = EXTENSIONS[fmt]
    filename = f"{file_slug}_nle_bundle{ext}" if fmt == "zip" else f"{file_slug}{ext}"
    mime_type = MIME_TYPES[fmt]
    summary = model_summary(model)

    dest_path = Path(output_path) if output_path is not None else None

    if fmt in ("fcpxml", "otio", "edl"):
        text = (
            export_fcpxml(model, relative_media=False)
            if fmt == "fcpxml"
            else export_otio(model, relative_media=False)
            if fmt == "otio"
            else export_edl(model, relative_media=False)
        )
        raw_bytes = text.encode("utf-8")
        sha256_hex = hashlib.sha256(raw_bytes).hexdigest()
        saved_str = None
        if dest_path is not None:
            dest_path.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp_name = tempfile.mkstemp(dir=str(dest_path.parent), prefix=".nle_export_", suffix=".tmp")
            try:
                with os.fdopen(fd, "wb") as out_f:
                    out_f.write(raw_bytes)
                    out_f.flush()
                    os.fsync(out_f.fileno())
                os.replace(tmp_name, dest_path)
                saved_str = str(dest_path)
            finally:
                if os.path.exists(tmp_name):
                    try:
                        os.remove(tmp_name)
                    except OSError:
                        pass
        res: dict[str, Any] = {
            "ok": True,
            "format": fmt,
            "filename": filename,
            "mime_type": mime_type,
            "size": len(raw_bytes),
            "sha256": sha256_hex,
            "summary": summary,
            "content": text,
        }
        if saved_str is not None:
            res["saved_path"] = saved_str
        if return_bytes:
            res["raw_bytes"] = raw_bytes
        return res

    # ZIP bundle export (streams directly to disk if output_path is provided and return_bytes is False)
    if dest_path is not None and not return_bytes:
        dest_path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(dir=str(dest_path.parent), prefix=".nle_bundle_", suffix=".tmp")
        try:
            with os.fdopen(fd, "wb") as out_f:
                with zipfile.ZipFile(out_f, mode="w") as zf:
                    archive_files, reloc = _write_zip_archive(zf, model, include_media=include_media, slug=file_slug)
                out_f.flush()
                os.fsync(out_f.fileno())
            hasher = hashlib.sha256()
            total_size = 0
            with open(tmp_name, "rb") as verify_f:
                while True:
                    chunk = verify_f.read(1024 * 1024)
                    if not chunk:
                        break
                    total_size += len(chunk)
                    hasher.update(chunk)
            os.replace(tmp_name, dest_path)
        finally:
            if os.path.exists(tmp_name):
                try:
                    os.remove(tmp_name)
                except OSError:
                    pass
        return {
            "ok": True,
            "format": "zip",
            "filename": filename,
            "mime_type": mime_type,
            "size": total_size,
            "sha256": hasher.hexdigest(),
            "summary": {**summary, "bundled_media_files": reloc["bundled_media_files"]},
            "archive_files": archive_files,
            "saved_path": str(dest_path),
        }

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, mode="w") as zf:
        archive_files, reloc = _write_zip_archive(zf, model, include_media=include_media, slug=file_slug)
    raw_bytes = buf.getvalue()
    sha256_hex = hashlib.sha256(raw_bytes).hexdigest()
    saved_str = None
    if dest_path is not None:
        dest_path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(dir=str(dest_path.parent), prefix=".nle_bundle_", suffix=".tmp")
        try:
            with os.fdopen(fd, "wb") as out_f:
                out_f.write(raw_bytes)
                out_f.flush()
                os.fsync(out_f.fileno())
            os.replace(tmp_name, dest_path)
            saved_str = str(dest_path)
        finally:
            if os.path.exists(tmp_name):
                try:
                    os.remove(tmp_name)
                except OSError:
                    pass

    zip_res: dict[str, Any] = {
        "ok": True,
        "format": "zip",
        "filename": filename,
        "mime_type": mime_type,
        "size": len(raw_bytes),
        "sha256": sha256_hex,
        "summary": {**summary, "bundled_media_files": reloc["bundled_media_files"]},
        "archive_files": archive_files,
    }
    # Attach inline base64 payload for compact bundles (<= 16 MiB) when returning JSON without download=True
    if not return_bytes and len(raw_bytes) <= 16 * 1024 * 1024:
        zip_res["content_base64"] = base64.b64encode(raw_bytes).decode("ascii")
    if saved_str is not None:
        zip_res["saved_path"] = saved_str
    if return_bytes:
        zip_res["raw_bytes"] = raw_bytes
    return zip_res


def _resolve_contained_output_path(raw_output_path: Any, fallback_root: str) -> Path:
    if not isinstance(raw_output_path, str) or not raw_output_path.strip() or "\x00" in raw_output_path:
        raise ValueError("output_path must be a non-empty file path string.")
    out_root = fallback_root
    try:
        import folder_paths  # type: ignore[import-not-found]
        cand = folder_paths.get_output_directory()
        if cand:
            out_root = cand
    except Exception:
        pass
    root_path = Path(out_root).resolve()
    raw_p = Path(raw_output_path.strip())
    resolved = (root_path / raw_p).resolve() if not raw_p.is_absolute() else raw_p.resolve()
    if not resolved.is_relative_to(root_path):
        raise ValueError("output_path on the Studio host must remain inside the ComfyUI output directory.")
    return resolved


def _resolve_managed_api(server_instance: Any = None) -> Any:
    if server_instance is not None and getattr(server_instance, "h3c_timeline_api", None) is not None:
        return server_instance.h3c_timeline_api
    try:
        import sys
        srv = getattr(getattr(sys.modules.get("server"), "PromptServer", None), "instance", None)
        if srv is not None and getattr(srv, "h3c_timeline_api", None) is not None:
            return srv.h3c_timeline_api
    except Exception:
        srv = None
    from .timeline_api import routes as timeline_api_routes
    return timeline_api_routes.runtime(srv)


def handle_export_request(
    body: Any,
    *,
    download: bool = False,
    server_instance: Any = None,
) -> dict[str, Any]:
    """Resolve native/managed ``target`` or direct Studio request body and run ``export_timeline``."""
    from .timeline_api.contracts import APIError

    if not isinstance(body, dict):
        raise ValueError("H3 Timeline: NLE export request must be a JSON object.")

    fmt = body.get("format", "fcpxml")
    include_media = body.get("include_media", False)
    if not isinstance(include_media, bool):
        raise ValueError("include_media must be a boolean.")
    want_download = bool(download or body.get("download", False))
    raw_output_path = body.get("output_path")

    target_out: dict[str, Any] | None = None
    revision_out: dict[str, int] | None = None
    seq_name = ""
    tl_obj: Any = None
    settings: dict[str, Any] = {}
    title: str | None = body.get("title") if isinstance(body.get("title"), str) else None
    slug: str | None = body.get("slug") if isinstance(body.get("slug"), str) else None

    if body.get("target") is not None:
        target = body["target"]
        if not isinstance(target, dict) or target.get("kind") not in ("native", "managed"):
            raise APIError("invalid_target", "target.kind must be 'native' or 'managed'.", status=400)
        expected_rev = body.get("expected_revision")

        if target["kind"] == "managed":
            pid = target.get("id")
            if not isinstance(pid, str) or not pid.strip():
                raise APIError("invalid_target", "Managed target requires a non-empty project id.", status=400)
            api = _resolve_managed_api(server_instance)
            project = api.records.get_project(pid)
            actual_rev = int(project["revision"])
            if expected_rev is not None:
                if isinstance(expected_rev, dict):
                    if set(expected_rev.keys()) != {"project"} or type(expected_rev["project"]) is not int:
                        raise APIError("revision_conflict", "Use the current managed project revision {'project': N}.", status=409)
                    exp_num = expected_rev["project"]
                elif type(expected_rev) is int:
                    exp_num = expected_rev
                else:
                    raise APIError("revision_conflict", "Invalid expected_revision for managed project.", status=409)
                if exp_num != actual_rev:
                    raise APIError(
                        "revision_conflict",
                        "Managed project revision changed; reread before retrying.",
                        status=409,
                        details={"current_revision": {"project": actual_rev}},
                    )
            target_out = {"kind": "managed", "id": pid}
            revision_out = {"project": actual_rev}
            seq_name = str(project.get("sequence") or "")
            tl_obj = project["prepared"]["timeline"]
            settings = dict(project["prepared"].get("settings") or {})
            if not title:
                title = project.get("name") or seq_name or pid
            if not slug:
                slug = project.get("name") or pid
        else:
            from . import project_store
            from .agent_api import projects as agent_projects

            if expected_rev is not None:
                ctx = agent_projects.context(target, expected_rev, "saved")
                target_out = ctx["target"]
                revision_out = ctx["revision"]
                seq_name = str(ctx.get("name") or "")
                tl_obj = ctx["timeline"]
                settings = dict(ctx.get("settings") or {})
                cur = project_store.load_current(target_out["project_id"])
                if not title:
                    title = (
                        (cur.get("title") if isinstance(cur, dict) and cur.get("title") else None)
                        or ((tl_obj.get("story") or {}).get("title") if isinstance(tl_obj, dict) else None)
                        or seq_name
                        or target_out["project_id"]
                    )
            else:
                view = agent_projects.read(target)
                doc = json.loads(view["document_json"])
                target_out = view["target"]
                revision_out = view["revision"]
                seq_name = str(doc.get("sequence") or "")
                tl_obj = doc.get("timeline") or {}
                settings = dict(doc.get("settings") or {})
                if not title:
                    title = doc.get("title") or seq_name or target_out["project_id"]
            if not slug:
                slug = title or seq_name or target_out["project_id"]
    else:
        if "timeline" not in body and "name" not in body:
            raise ValueError("Provide target ({kind: 'native'|'managed', ...}) or timeline + sequence name.")
        seq_name = str(body.get("name") or "").strip()
        tl_obj = body.get("timeline") if body.get("timeline") is not None else '{"version": 1, "prompt": "", "boxes": []}'
        settings = dict(body["settings"]) if isinstance(body.get("settings"), dict) else {}

    from . import nodes as continuity, store

    seq_root = continuity.sequences_root()
    folder = store.sequence_dir(seq_root, seq_name) if seq_name else None
    out_dest: Path | None = None
    if raw_output_path is not None:
        out_dest = _resolve_contained_output_path(raw_output_path, os.path.dirname(os.path.abspath(seq_root)))

    result = export_timeline(
        tl_obj,
        format=fmt,
        include_media=include_media,
        folder=folder,
        settings=settings,
        title=title,
        slug=slug,
        materialize_stacks=True,
        output_path=out_dest,
        return_bytes=want_download,
    )
    if target_out is not None:
        result["target"] = target_out
    if revision_out is not None:
        result["revision"] = revision_out
    return result

