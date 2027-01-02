"""Cross-project generation history indexing, lazy backfill, and query helpers.

Pure stdlib + studio_db (no torch/safetensors/av imports) so it can run both inside
ComfyUI and in standalone host unit tests.
"""

from __future__ import annotations

import json
import logging
import os
import struct
import threading
from typing import Any

from . import studio_db

logger = logging.getLogger("h3_continuity.generation_history")

BACKFILL_META_KEY = "generation_history_backfill_v1"
MANIFEST_FILE = "manifest.json"
MARKS_FILE = "takes_marks.json"
_MAX_SAFETENSORS_HEADER = 32 * 1024 * 1024  # 32 MiB safety cap
_BACKFILL_LOCK = threading.Lock()


def _default_sequences_root() -> str:
    try:
        import folder_paths

        return os.path.join(folder_paths.get_output_directory(), "h3_sequences")
    except Exception:
        return ""


def read_safetensors_h3c_entry(filepath: str) -> dict[str, Any] | None:
    """Read the embedded `h3c` JSON entry from a `.safetensors` file header using stdlib only."""
    try:
        with open(filepath, "rb") as fh:
            prefix = fh.read(8)
            if len(prefix) != 8:
                return None
            (header_len,) = struct.unpack("<Q", prefix)
            if header_len <= 0 or header_len > _MAX_SAFETENSORS_HEADER:
                return None
            header_bytes = fh.read(header_len)
            if len(header_bytes) != header_len:
                return None
        header = json.loads(header_bytes.decode("utf-8"))
        meta = header.get("__metadata__") if isinstance(header, dict) else None
        raw = meta.get("h3c") if isinstance(meta, dict) else None
        if not isinstance(raw, str) or not raw:
            return None
        entry = json.loads(raw)
        return entry if isinstance(entry, dict) else None
    except (OSError, ValueError, TypeError, UnicodeDecodeError):
        return None


def _read_marks_file(folder: str) -> dict[str, dict[str, Any]]:
    path = os.path.join(folder, MARKS_FILE)
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError, TypeError):
        return {}
    raw = data.get("takes") if isinstance(data, dict) else None
    if not isinstance(raw, dict):
        return {}
    result: dict[str, dict[str, Any]] = {}
    for created, record in raw.items():
        if not isinstance(created, str) or not isinstance(record, dict):
            continue
        try:
            rating = max(0, min(5, int(record.get("rating") or 0)))
        except (TypeError, ValueError):
            rating = 0
        tag = str(record.get("tag") or "").strip()
        if rating or tag:
            result[created] = {"rating": rating, "tag": tag}
    return result


def _project_lookup_map(*, path: str | None = None) -> dict[str, tuple[str, str]]:
    """Map lowercased trimmed sequence name -> (project_id, project_title)."""
    mapping: dict[str, tuple[str, str]] = {}
    try:
        with studio_db.connect(path) as db:
            rows = db.execute(
                "SELECT id, title, sequence FROM projects ORDER BY updated DESC"
            ).fetchall()
        for row in rows:
            seq = str(row["sequence"] or "").strip().lower()
            if seq and seq not in mapping:
                mapping[seq] = (str(row["id"] or ""), str(row["title"] or ""))
    except Exception:
        pass
    return mapping


def _project_for_sequence(sequence_name: str, *, path: str | None = None) -> tuple[str, str]:
    key = str(sequence_name or "").strip().lower()
    if not key:
        return "", ""
    try:
        with studio_db.connect(path) as db:
            row = db.execute(
                """
                SELECT id, title FROM projects
                WHERE LOWER(TRIM(sequence)) = ?
                ORDER BY updated DESC LIMIT 1
                """,
                (key,),
            ).fetchone()
        if row is not None:
            return str(row["id"] or ""), str(row["title"] or "")
    except Exception:
        pass
    return "", ""


def _is_safe_filename_component(name: str) -> bool:
    if not name or name in (".", ".."):
        return False
    if "/" in name or "\\" in name or "\x00" in name or ".." in name:
        return False
    return True


def _infer_kind_and_box(entry: dict[str, Any], default_kind: str = "box") -> tuple[str, str]:
    timeline = entry.get("timeline") if isinstance(entry.get("timeline"), dict) else {}
    if entry.get("patch") or timeline.get("patch"):
        return "patch", str(entry.get("box") or timeline.get("box") or entry.get("patch") or timeline.get("patch") or "")
    if entry.get("bridge") or timeline.get("bridge"):
        return "bridge", str(entry.get("box") or timeline.get("bridge") or "")
    if entry.get("layer") or timeline.get("layer"):
        return "layer", str(entry.get("box") or timeline.get("box") or entry.get("layer") or timeline.get("layer") or "")
    box_id = str(timeline.get("box") or entry.get("box") or "")
    return default_kind or "box", box_id


def build_history_record(
    sequence_name: str,
    folder: str,
    entry: dict[str, Any],
    *,
    kind: str = "box",
    take_folder: str = "",
    marks: dict[str, dict[str, Any]] | None = None,
    project_info: tuple[str, str] | None = None,
) -> dict[str, Any] | None:
    """Build a normalized `generation_history` row dict from a segment/take entry."""
    if not isinstance(entry, dict):
        return None
    seq = str(sequence_name or "").strip()
    created = str(entry.get("created") or "").strip()
    if not seq or not created:
        return None

    inferred_kind, box_id = _infer_kind_and_box(entry, default_kind=kind)
    timeline = entry.get("timeline") if isinstance(entry.get("timeline"), dict) else {}
    seed = timeline.get("seed")
    if seed is None:
        seed = entry.get("seed")
    description = str(entry.get("description") or "").strip()

    rel_take_folder = str(take_folder or "").replace("\\", "/").strip("/")
    media_dir = os.path.join(folder, rel_take_folder) if rel_take_folder else folder
    subfolder = f"h3_sequences/{seq}/{rel_take_folder}" if rel_take_folder else f"h3_sequences/{seq}"

    stem = str(entry.get("stem") or "").strip()
    thumb_path = ""
    if _is_safe_filename_component(stem):
        thumb_file = f"{stem}_last.png"
        if os.path.isfile(os.path.join(media_dir, thumb_file)):
            thumb_path = f"{subfolder}/{thumb_file}"

    video = entry.get("video") if isinstance(entry.get("video"), dict) else {}
    video_file = str(video.get("file") or "").strip()
    video_path = f"{subfolder}/{video_file}" if _is_safe_filename_component(video_file) else ""

    run = entry.get("generation") if isinstance(entry.get("generation"), dict) else {}
    models = run.get("models") if isinstance(run.get("models"), list) else []
    loras = run.get("loras") if isinstance(run.get("loras"), list) else []

    width = int(video.get("width") or entry.get("latent_width") or 0)
    height = int(video.get("height") or entry.get("latent_height") or 0)
    frames = int(video.get("frames") or entry.get("frames") or 0)
    try:
        fps = float(video.get("fps") or 0.0)
    except (TypeError, ValueError):
        fps = 0.0

    mark_rec = (marks or {}).get(created) or {}
    rating = int(mark_rec.get("rating") or 0)
    tag = str(mark_rec.get("tag") or "").strip()

    project_id, project_title = project_info if project_info is not None else ("", "")

    return {
        "id": studio_db.generation_history_id(seq, created),
        "sequence": seq,
        "project_id": project_id,
        "project_title": project_title,
        "box_id": box_id,
        "kind": inferred_kind,
        "created": created,
        "description": description,
        "seed": "" if seed is None else str(seed),
        "thumb_path": thumb_path,
        "video_path": video_path,
        "take_folder": rel_take_folder,
        "models": models,
        "loras": loras,
        "width": width,
        "height": height,
        "frames": frames,
        "fps": fps,
        "rating": rating,
        "tag": tag,
    }


def collect_sequence_records(
    sequence_name: str,
    folder: str,
    *,
    project_info: tuple[str, str] | None = None,
) -> list[dict[str, Any]]:
    """Scan a sequence directory's manifest.json, takes_marks.json, and archived takes/."""
    records: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    marks = _read_marks_file(folder)

    manifest_path = os.path.join(folder, MANIFEST_FILE)
    manifest: dict[str, Any] = {}
    if os.path.isfile(manifest_path):
        try:
            with open(manifest_path, "r", encoding="utf-8") as fh:
                loaded = json.load(fh)
            if isinstance(loaded, dict):
                manifest = loaded
        except (OSError, ValueError, TypeError):
            manifest = {}

    for list_key, default_kind in (
        ("segments", "box"),
        ("bridges", "bridge"),
        ("patches", "patch"),
        ("layers", "layer"),
    ):
        for entry in manifest.get(list_key) or ():
            rec = build_history_record(
                sequence_name,
                folder,
                entry,
                kind=default_kind,
                take_folder="",
                marks=marks,
                project_info=project_info,
            )
            if rec and rec["id"] not in seen_ids:
                seen_ids.add(rec["id"])
                records.append(rec)

    takes_root = os.path.join(folder, "takes")
    if os.path.isdir(takes_root):
        try:
            subfolders = sorted(os.listdir(takes_root))
        except OSError:
            subfolders = []
        for sub in subfolders:
            sub_dir = os.path.join(takes_root, sub)
            if not os.path.isdir(sub_dir):
                continue
            rel_take_folder = f"takes/{sub}"
            try:
                filenames = sorted(os.listdir(sub_dir))
            except OSError:
                continue
            for fname in filenames:
                if not fname.endswith(".safetensors"):
                    continue
                entry = read_safetensors_h3c_entry(os.path.join(sub_dir, fname))
                if not entry:
                    continue
                rec = build_history_record(
                    sequence_name,
                    folder,
                    entry,
                    kind="box",
                    take_folder=rel_take_folder,
                    marks=marks,
                    project_info=project_info,
                )
                if rec and rec["id"] not in seen_ids:
                    seen_ids.add(rec["id"])
                    records.append(rec)

    return records


def backfill_sequences(
    sequences_root_dir: str | None = None,
    *,
    force: bool = False,
    path: str | None = None,
) -> int:
    """Backfill generation_history from existing sequence manifests and takes_marks.json."""
    if not force and studio_db.meta_get(BACKFILL_META_KEY, path=path) == "1":
        return 0
    with _BACKFILL_LOCK:
        if not force and studio_db.meta_get(BACKFILL_META_KEY, path=path) == "1":
            return 0
        root = sequences_root_dir if sequences_root_dir is not None else _default_sequences_root()
        project_map = _project_lookup_map(path=path)
        all_records: list[dict[str, Any]] = []
        if root and os.path.isdir(root):
            try:
                names = sorted(os.listdir(root))
            except OSError:
                names = []
            for seq_name in names:
                seq_dir = os.path.join(root, seq_name)
                if not os.path.isdir(seq_dir):
                    continue
                proj_info = project_map.get(seq_name.strip().lower(), ("", ""))
                all_records.extend(
                    collect_sequence_records(seq_name, seq_dir, project_info=proj_info)
                )
        inserted = studio_db.generation_history_upsert_many(all_records, path=path)
        studio_db.meta_set(BACKFILL_META_KEY, "1", path=path)
        return inserted


def record_saved_entry(
    sequence_name: str,
    folder: str,
    entry: dict[str, Any],
    *,
    kind: str = "box",
    take_folder: str = "",
    archived_folders: list[str] | tuple[str, ...] | None = None,
    path: str | None = None,
) -> None:
    """Best-effort upsert of a newly saved segment/take (and any freshly archived takes)."""
    try:
        proj_info = _project_for_sequence(sequence_name, path=path)
        marks = _read_marks_file(folder)
        records: list[dict[str, Any]] = []
        rec = build_history_record(
            sequence_name,
            folder,
            entry,
            kind=kind,
            take_folder=take_folder,
            marks=marks,
            project_info=proj_info,
        )
        if rec:
            records.append(rec)
        for rel_folder in archived_folders or ():
            if not isinstance(rel_folder, str) or not rel_folder.strip():
                continue
            rel = rel_folder.replace("\\", "/").strip("/")
            abs_dir = os.path.join(folder, rel)
            if not os.path.isdir(abs_dir):
                continue
            try:
                fnames = sorted(os.listdir(abs_dir))
            except OSError:
                continue
            for fname in fnames:
                if not fname.endswith(".safetensors"):
                    continue
                arch_entry = read_safetensors_h3c_entry(os.path.join(abs_dir, fname))
                if not arch_entry:
                    continue
                arch_rec = build_history_record(
                    sequence_name,
                    folder,
                    arch_entry,
                    kind=kind,
                    take_folder=rel,
                    marks=marks,
                    project_info=proj_info,
                )
                if arch_rec:
                    records.append(arch_rec)
        if records:
            studio_db.generation_history_upsert_many(records, path=path)
    except Exception:
        logger.debug("generation_history.record_saved_entry failed", exc_info=True)


def record_take_rating(
    sequence_name: str,
    folder: str,
    created: str,
    rating: int,
    tag: str,
    *,
    path: str | None = None,
) -> None:
    """Best-effort update of a take's rating and tag in generation_history."""
    try:
        updated = studio_db.generation_history_update_mark(
            sequence_name, created, rating, tag, path=path
        )
        if not updated:
            proj_info = _project_for_sequence(sequence_name, path=path)
            records = collect_sequence_records(sequence_name, folder, project_info=proj_info)
            if records:
                studio_db.generation_history_upsert_many(records, path=path)
                studio_db.generation_history_update_mark(
                    sequence_name, created, rating, tag, path=path
                )
    except Exception:
        logger.debug("generation_history.record_take_rating failed", exc_info=True)


def sync_sequence(
    sequence_name: str,
    folder: str,
    *,
    path: str | None = None,
) -> None:
    """Best-effort refresh of all active and archived takes for a sequence (e.g. after use/reconcile/clear)."""
    try:
        seq = str(sequence_name or "").strip()
        if not seq or not folder or not os.path.isdir(folder):
            return
        proj_info = _project_for_sequence(seq, path=path)
        records = collect_sequence_records(seq, folder, project_info=proj_info)
        if records:
            studio_db.generation_history_upsert_many(records, path=path)
    except Exception:
        logger.debug("generation_history.sync_sequence failed", exc_info=True)


def remove_entries(
    sequence_name: str,
    *,
    created_ids: list[str] | tuple[str, ...] = (),
    take_folders: list[str] | tuple[str, ...] = (),
    path: str | None = None,
) -> None:
    """Best-effort removal of permanently deleted takes from generation_history."""
    try:
        seq = str(sequence_name or "").strip()
        if not seq:
            return
        studio_db.generation_history_delete_entries(
            seq,
            created_ids=created_ids,
            take_folders=take_folders,
            path=path,
        )
    except Exception:
        logger.debug("generation_history.remove_entries failed", exc_info=True)


def _parse_int_param(raw: Any, name: str, default: int, *, minimum: int, maximum: int) -> int:
    if raw is None or raw == "":
        return default
    if isinstance(raw, bool):
        raise ValueError(f"{name} must be an integer.")
    try:
        val = int(str(raw).strip())
    except (ValueError, TypeError) as exc:
        raise ValueError(f"{name} must be an integer.") from exc
    if val < minimum or val > maximum:
        raise ValueError(f"{name} must be between {minimum} and {maximum}.")
    return val


def query_history(
    params: dict[str, Any] | None = None,
    *,
    sequences_root_dir: str | None = None,
    path: str | None = None,
) -> dict[str, Any]:
    """Query paginated cross-project generation history with lazy backfill."""
    backfill_sequences(sequences_root_dir=sequences_root_dir, path=path)
    p = params or {}
    q = str(p.get("q") or "").strip()
    project_id = str(p.get("project_id") or "").strip()
    sequence = str(p.get("sequence") or "").strip()
    box_id = str(p.get("box_id") or "").strip()
    min_rating = _parse_int_param(p.get("min_rating"), "min_rating", 0, minimum=0, maximum=5)
    model = str(p.get("model") or "").strip()
    limit = _parse_int_param(p.get("limit"), "limit", 50, minimum=1, maximum=200)
    cursor = str(p.get("cursor") or "").strip()
    return studio_db.generation_history_query(
        q=q,
        project_id=project_id,
        sequence=sequence,
        box_id=box_id,
        min_rating=min_rating,
        model=model,
        limit=limit,
        cursor=cursor,
        path=path,
    )
