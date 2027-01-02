"""Unified Studio project store backed by studio_db (studio.sqlite3) and lightweight checkpoints."""

import contextlib
import copy
import datetime
import hashlib
import json
import logging
import os
import re
import shutil
import stat
import tempfile
import threading
import time
import unicodedata
import uuid
from pathlib import Path
from typing import Any

import folder_paths

from . import atomic_io, nodes, project_archive, prompt_spec, store, studio_db, takes, timing, tracks

LOCK = threading.RLock()
logger = logging.getLogger(__name__)
_ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}")
_CURRENT_FILE = "current.json"
_SNAPSHOT_FILE = "workflow_snapshot.json"
_CHECKPOINTS_DIR = "checkpoints"
_AI_SETTINGS_FILE = "_ai_settings.json"
_IMAGE_DESCRIPTIONS_FILE = "_image_descriptions.json"
_DELETING_PREFIX = ".deleting_"
_STAGED_DELETE_NAME_RE = re.compile(r"^\.deleting_(.+)_[0-9a-f]{12}$")
_ACTIVE_STAGED_DELETES: set[str] = set()
_MAX_TITLE = 120


def projects_root() -> str:
    """Root directory for unified Studio projects (user/__system/h3c_projects)."""
    return folder_paths.get_system_user_directory("h3c_projects")


def read_json(path: str, default=None):
    """Read a UTF-8 JSON file, returning `default` if the file does not exist."""
    try:
        with open(path, encoding="utf-8-sig") as handle:
            return json.load(handle)
    except FileNotFoundError:
        return default


def write_json(path: str, data) -> None:
    """Atomically write `data` as UTF-8 JSON via mkstemp + fsync + os.replace."""
    parent = os.path.dirname(os.path.abspath(path))
    os.makedirs(parent, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(dir=parent, suffix=".tmp")
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            json.dump(data, handle, ensure_ascii=False, allow_nan=False, indent=2)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def _validate_id(value: str, label: str = "project_id") -> str:
    if (
        not isinstance(value, str)
        or not _ID_RE.fullmatch(value)
        or value in (".", "..")
        or value.endswith(".")
    ):
        raise ValueError(f"Invalid {label}: {value!r}")
    return value


def _validate_sequence(sequence) -> str:
    if not isinstance(sequence, str):
        raise ValueError("Sequence name must be a non-empty string.")
    return store.validate_name(sequence)


def _normalize_timeline(timeline) -> dict:
    if timeline is None:
        return {}
    if isinstance(timeline, str):
        parsed = json.loads(timeline or "{}")
    elif isinstance(timeline, dict):
        parsed = timeline
    else:
        raise ValueError("Project timeline must be a JSON object or JSON string.")
    if not isinstance(parsed, dict):
        raise ValueError("Project timeline must be a JSON object.")
    return copy.deepcopy(parsed)


def _normalize_title(title, default: str = "Untitled project") -> str:
    if title is None:
        return default
    if not isinstance(title, str):
        raise ValueError("Project title must be a string.")
    cleaned = title.strip()
    if len(cleaned) > _MAX_TITLE:
        raise ValueError("Project title must be at most 120 characters.")
    return cleaned or default


def _encode_json(value) -> str:
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def _canonical_json(value) -> str:
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"), sort_keys=True)


def _compute_disk_sig(
    project_id: str,
    title: str,
    sequence: str,
    revision: int,
    timeline_json: str,
    story_settings_json: str,
) -> str:
    payload = json.dumps(
        [project_id, title, sequence, int(revision), timeline_json, story_settings_json],
        ensure_ascii=False,
        separators=(",", ":"),
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def _timeline_box_count(timeline) -> int:
    boxes = timeline.get("boxes") if isinstance(timeline, dict) else None
    return len(boxes) if isinstance(boxes, list) else 0


def _project_metrics(timeline: dict) -> tuple[int, float]:
    boxes = timeline.get("boxes") if isinstance(timeline, dict) and isinstance(timeline.get("boxes"), list) else []
    total_frames = sum(
        int(b.get("frames") or 0)
        for b in boxes
        if isinstance(b, dict) and isinstance(b.get("frames"), (int, float))
    )
    duration_s = round(total_frames / timing.FPS, 2) if total_frames > 0 else 0.0
    return len(boxes), duration_s


def _extract_fts_body(timeline: dict, story_settings: dict | None = None) -> str:
    parts: list[str] = []

    def add_text(val) -> None:
        if isinstance(val, str):
            text = val.strip()
            if text:
                parts.append(text)

    if isinstance(story_settings, dict):
        for key in ("idea", "premise", "summary", "guide", "style", "logline", "legacy_checkpoint_name"):
            add_text(story_settings.get(key))

    if isinstance(timeline, dict):
        story = timeline.get("story")
        if isinstance(story, dict):
            for key in ("title", "premise", "logline", "summary", "style", "notes", "idea"):
                add_text(story.get(key))
            for list_key in ("cast", "characters", "beats"):
                items = story.get(list_key)
                if isinstance(items, list):
                    for item in items:
                        if isinstance(item, str):
                            add_text(item)
                        elif isinstance(item, dict):
                            for sub_key in ("name", "role", "description", "summary", "prompt", "title", "beat"):
                                add_text(item.get(sub_key))

        bible = timeline.get("bible")
        if isinstance(bible, dict):
            for key in ("style", "premise", "summary", "notes"):
                add_text(bible.get(key))
            entities = bible.get("entities")
            if isinstance(entities, list):
                for ent in entities:
                    if isinstance(ent, dict):
                        for sub_key in ("name", "kind", "description", "traits", "prompt"):
                            add_text(ent.get(sub_key))

        boxes = timeline.get("boxes")
        if isinstance(boxes, list):
            for box in boxes:
                if isinstance(box, dict):
                    for key in ("prompt", "label", "note", "title", "beat", "dialogue", "audio_prompt"):
                        add_text(box.get(key))

    return "\n".join(parts)


def _format_checkpoint_ts(value) -> str:
    if isinstance(value, (int, float)):
        return datetime.datetime.fromtimestamp(float(value), tz=datetime.timezone.utc).isoformat(
            timespec="microseconds"
        )
    if isinstance(value, str):
        return value
    return ""


def _parse_checkpoint_ts(value, fallback: float) -> float:
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str) and value.strip():
        try:
            dt = datetime.datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=datetime.timezone.utc)
            return dt.timestamp()
        except ValueError:
            pass
    return float(fallback)


def _row_to_current_dict(row) -> dict:
    tl_raw = row["timeline_json"] or "{}"
    ss_raw = row["story_settings_json"] or "{}"
    try:
        timeline = json.loads(tl_raw)
        if not isinstance(timeline, dict):
            timeline = {}
    except ValueError:
        timeline = {}
    try:
        story_settings = json.loads(ss_raw)
        if not isinstance(story_settings, dict):
            story_settings = {}
    except ValueError:
        story_settings = {}
    sig = _compute_disk_sig(
        row["id"],
        row["title"],
        row["sequence"],
        int(row["revision"]),
        tl_raw,
        ss_raw,
    )
    return {
        "version": 1,
        "id": row["id"],
        "title": row["title"],
        "sequence": row["sequence"],
        "updated": float(row["updated"]),
        "revision": int(row["revision"]),
        "timeline": timeline,
        "story_settings": story_settings,
        "disk_sig": sig,
    }


def _sync_take_refs_in_tx(
    db,
    *,
    owner_kind: str,
    owner_id: str,
    sequence: str,
    timeline: dict | None,
    active_takes: dict | None = None,
) -> None:
    db.execute(
        "DELETE FROM project_take_refs WHERE owner_kind = ? AND owner_id = ?",
        (owner_kind, owner_id),
    )
    if not isinstance(sequence, str) or not sequence.strip():
        return
    try:
        norm_seq = os.path.normcase(store.validate_name(sequence))
    except ValueError:
        return

    rows_to_insert: set[tuple[str, str, str, str, str]] = set()
    if isinstance(active_takes, dict):
        for key, created_id in active_takes.items():
            if isinstance(created_id, str) and created_id.strip():
                rows_to_insert.add((norm_seq, owner_kind, owner_id, str(key), created_id.strip()))

    source_takes: set[str] = set()
    _collect_timeline_source_takes(timeline, source_takes)
    for created_id in source_takes:
        rows_to_insert.add((norm_seq, owner_kind, owner_id, "source_take", created_id))

    if rows_to_insert:
        db.executemany(
            """
            INSERT OR IGNORE INTO project_take_refs
                (sequence, owner_kind, owner_id, take_key, entry_created)
            VALUES (?, ?, ?, ?, ?)
            """,
            list(rows_to_insert),
        )


def _upsert_meta_and_fts_in_tx(
    db,
    *,
    project_id: str,
    title: str,
    sequence: str,
    timeline: dict,
    story_settings: dict,
    updated: float,
    created: float | None = None,
    clear_custom_title: bool = False,
    default_origin: str = "studio",
    force_archived: bool | None = None,
    default_custom_title: str = "",
    folder: str | None = None,
) -> dict:
    norm_folder = studio_db._validate_mandatory_folder(folder) if folder is not None else None
    boxes = timeline.get("boxes") if isinstance(timeline, dict) and isinstance(timeline.get("boxes"), list) else []
    content_hash = studio_db.compute_content_hash(title, sequence, boxes)
    existing_meta = db.execute(
        "SELECT * FROM library_meta WHERE project_key = ?", (project_id,)
    ).fetchone()
    if existing_meta is not None:
        existing_folder = (existing_meta["folder"] or "").strip()
        resolved_folder = (
            norm_folder
            if norm_folder is not None
            else (existing_folder or studio_db.DEFAULT_FOLDER)
        )
        pinned = int(existing_meta["pinned"])
        archived = int(bool(force_archived)) if force_archived is not None else int(existing_meta["archived"])
        trashed_at = existing_meta["trashed_at"]
        custom_title = "" if clear_custom_title else (existing_meta["custom_title"] or default_custom_title)
        origin = existing_meta["origin"] or default_origin
        final_created = float(existing_meta["created"])
    else:
        resolved_folder = norm_folder if norm_folder is not None else studio_db.DEFAULT_FOLDER
        pinned = 0
        archived = int(bool(force_archived)) if force_archived is not None else 0
        trashed_at = None
        custom_title = default_custom_title
        origin = default_origin
        final_created = float(created if created is not None else updated)

    db.execute(
        "INSERT OR IGNORE INTO library_folders (name, created) VALUES (?, ?)",
        (resolved_folder, float(updated)),
    )
    db.execute(
        """
        INSERT INTO library_meta
            (project_key, folder, pinned, archived, trashed_at, custom_title,
             origin, content_hash, created, updated)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(project_key) DO UPDATE SET
            folder = excluded.folder,
            pinned = excluded.pinned,
            archived = excluded.archived,
            trashed_at = excluded.trashed_at,
            custom_title = excluded.custom_title,
            origin = excluded.origin,
            content_hash = excluded.content_hash,
            created = excluded.created,
            updated = excluded.updated
        """,
        (
            project_id,
            resolved_folder,
            pinned,
            archived,
            trashed_at,
            custom_title,
            origin,
            content_hash,
            final_created,
            float(updated),
        ),
    )

    fts_title = f"{custom_title} {title}".strip() if custom_title and custom_title != title else title
    fts_body = _extract_fts_body(timeline, story_settings)
    studio_db.fts_upsert_in_tx(
        db,
        project_id,
        title=fts_title or "",
        sequence=sequence or "",
        folder=resolved_folder,
        body=fts_body or "",
    )
    return {
        "project_key": project_id,
        "folder": resolved_folder,
        "pinned": bool(pinned),
        "archived": bool(archived),
        "trashed_at": float(trashed_at) if trashed_at is not None else None,
        "custom_title": custom_title,
        "origin": origin,
        "content_hash": content_hash,
        "created": final_created,
        "updated": float(updated),
    }


def sync_project_index(project_id: str, *, db=None) -> None:
    """Keep library_meta and projects_fts synchronized for one project."""
    pid = _validate_id(project_id, "project_id")

    def _run(conn) -> None:
        row = conn.execute(
            """
            SELECT id, title, sequence, timeline_json, story_settings_json, created, updated
            FROM projects WHERE id = ? AND revision > 0
            """,
            (pid,),
        ).fetchone()
        if row is None:
            return
        try:
            tl = json.loads(row["timeline_json"] or "{}")
            if not isinstance(tl, dict):
                tl = {}
        except ValueError:
            tl = {}
        try:
            ss = json.loads(row["story_settings_json"] or "{}")
            if not isinstance(ss, dict):
                ss = {}
        except ValueError:
            ss = {}
        _upsert_meta_and_fts_in_tx(
            conn,
            project_id=pid,
            title=row["title"] or "Untitled project",
            sequence=row["sequence"] or "",
            timeline=tl,
            story_settings=ss,
            updated=float(row["updated"]),
            created=float(row["created"]),
        )

    if db is not None:
        _run(db)
        return
    with LOCK, studio_db.transaction() as conn:
        _run(conn)


def sync_all_fts() -> None:
    """Refresh FTS rows for all projects (e.g. after folder rename or delete)."""
    with LOCK, studio_db.transaction() as db:
        rows = db.execute(
            """
            SELECT p.id, p.title, p.sequence, p.timeline_json, p.story_settings_json,
                   COALESCE(NULLIF(TRIM(m.folder), ''), ?) AS folder,
                   COALESCE(m.custom_title, '') AS custom_title
            FROM projects p
            LEFT JOIN library_meta m ON m.project_key = p.id
            WHERE p.revision > 0
            """,
            (studio_db.DEFAULT_FOLDER,),
        ).fetchall()
        for row in rows:
            try:
                tl = json.loads(row["timeline_json"] or "{}")
                if not isinstance(tl, dict):
                    tl = {}
            except ValueError:
                tl = {}
            try:
                ss = json.loads(row["story_settings_json"] or "{}")
                if not isinstance(ss, dict):
                    ss = {}
            except ValueError:
                ss = {}
            custom_title = row["custom_title"] or ""
            title = row["title"] or ""
            fts_title = f"{custom_title} {title}".strip() if custom_title and custom_title != title else title
            fts_body = _extract_fts_body(tl, ss)
            studio_db.fts_upsert_in_tx(
                db,
                row["id"],
                title=fts_title,
                sequence=row["sequence"] or "",
                folder=row["folder"] or "",
                body=fts_body,
            )


def _manifest_entries(manifest: dict) -> list[tuple[str, str, dict]]:
    """Yield (kind, active_key, entry) across active segments, bridges, layers, and patches."""
    found = []
    for entry in manifest.get("segments", []):
        if not isinstance(entry, dict):
            continue
        box_id = store.box_of(entry)
        if box_id:
            found.append(("box", box_id, entry))
        else:
            key = f"segment:{entry.get('index', entry.get('stem', ''))}"
            found.append(("segment", key, entry))
    for entry in manifest.get("bridges", []):
        if not isinstance(entry, dict):
            continue
        box_id = entry.get("box") or (entry.get("timeline") or {}).get("bridge")
        if box_id:
            found.append(("bridge", f"bridge:{box_id}", entry))
    for entry in manifest.get("layers", []):
        if not isinstance(entry, dict):
            continue
        layer_id = entry.get("layer") or (entry.get("timeline") or {}).get("layer")
        if layer_id:
            found.append(("layer", f"layer:{layer_id}", entry))
    for entry in manifest.get("patches", []):
        if not isinstance(entry, dict):
            continue
        patch_id = entry.get("patch") or (entry.get("timeline") or {}).get("patch")
        if patch_id:
            found.append(("patch", f"patch:{patch_id}", entry))
    return found


def _key_kind(key: str) -> tuple[str, str]:
    if key.startswith("bridge:"):
        return "bridge", key[len("bridge:"):]
    if key.startswith("layer:"):
        return "layer", key[len("layer:"):]
    if key.startswith("patch:"):
        return "patch", key[len("patch:"):]
    if key.startswith("segment:"):
        return "segment", key[len("segment:"):]
    return "box", key


def _entry_target(entry: dict) -> tuple[str | None, str | None]:
    """Derive `(kind, target_id)` for an active or archived manifest entry across
    bridge, layer, patch, box, and segment entries."""
    if not isinstance(entry, dict):
        return None, None
    record = entry.get("timeline") if isinstance(entry.get("timeline"), dict) else {}
    bridge_id = record.get("bridge")
    if bridge_id:
        return "bridge", str(bridge_id)
    if entry.get("box") and "index" not in entry and "layer" not in entry and "patch" not in entry:
        return "bridge", str(entry["box"])
    layer_id = entry.get("layer") or record.get("layer")
    if layer_id:
        return "layer", str(layer_id)
    patch_id = entry.get("patch") or record.get("patch")
    if patch_id:
        return "patch", str(patch_id)
    box_id = store.box_of(entry)
    if box_id:
        return "box", str(box_id)
    seg_id = entry.get("index", entry.get("stem", ""))
    if seg_id != "" and seg_id is not None:
        return "segment", str(seg_id)
    return None, None


def _clear_manifest_video_caches(manifest: dict) -> bool:
    """Remove all cached sequence/track video build keys from `manifest`."""
    removed = False
    for video_key in ("full_video", "draft_video", "preview_video", "partial_video", "delivery_video"):
        if manifest.pop(video_key, None) is not None:
            removed = True
    for track_key in [k for k in manifest if isinstance(k, str) and k.startswith("track_")]:
        manifest.pop(track_key, None)
        removed = True
    return removed


def _entry_files_present(directory: str, entry: dict) -> bool:
    if not entry or not entry.get("stem"):
        return False
    if store.has_segment_media(directory, entry):
        return True
    video = entry.get("video")
    if isinstance(video, dict) and video.get("file"):
        return False
    return store.has_segment_latents(directory, entry)


def _archive_record(kind: str, entry: dict, relative: str, now: datetime.datetime) -> dict:
    ts = now.isoformat(timespec="seconds")
    if kind == "bridge":
        return {"bridge": entry.get("box") or (entry.get("timeline") or {}).get("bridge"), "archived": ts, "folder": relative}
    if kind == "layer":
        return {"layer": entry.get("layer") or (entry.get("timeline") or {}).get("layer"), "archived": ts, "folder": relative}
    if kind == "patch":
        return {"patch": entry.get("patch") or (entry.get("timeline") or {}).get("patch"), "archived": ts, "folder": relative}
    return {"index": entry.get("index"), "archived": ts, "folder": relative}


def _archive_stem_tracked(folder: str, stem: str, now: datetime.datetime, all_moves: list, created_archives: list):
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


def _all_used_sequences() -> set[str]:
    used: set[str] = set()
    with studio_db.connect() as db:
        for row in db.execute("SELECT DISTINCT sequence FROM projects WHERE sequence != ''").fetchall():
            if row["sequence"]:
                used.add(os.path.normcase(row["sequence"]))
    seq_root = nodes.sequences_root()
    if os.path.isdir(seq_root):
        for name in os.listdir(seq_root):
            if name.startswith(_DELETING_PREFIX):
                continue
            used.add(os.path.normcase(name))
    return used


def _unique_sequence_name(base: str, suffix_word: str = "copy") -> str:
    try:
        clean_base = _validate_sequence(base)
    except ValueError:
        clean_base = "timeline"
    used = _all_used_sequences()
    prefix = clean_base[: max(1, 56 - len(suffix_word))].rstrip(" .") or "timeline"
    candidate = f"{prefix}_{suffix_word}"
    number = 1
    while os.path.normcase(candidate) in used:
        number += 1
        tail = f"_{suffix_word}_{number}"
        candidate = (clean_base[: max(1, 64 - len(tail))].rstrip(" .") or "timeline") + tail
    return store.validate_name(candidate)


def _notify_project_updated(
    project_id: str,
    *,
    revision: int,
    sequence: str,
    title: str = "",
    client_id: str = "",
) -> None:
    """Broadcast project updates over ComfyUI's WebSocket so open tabs can live-sync."""
    import sys

    instance = getattr(getattr(sys.modules.get("server"), "PromptServer", None), "instance", None)
    if instance is not None:
        try:
            instance.send_sync("h3c-project-updated", {
                "project_id": project_id,
                "revision": revision,
                "sequence": sequence,
                "title": str(title or ""),
                "client_id": str(client_id or ""),
            })
        except Exception:
            pass


def _validate_save_current_payload(
    project_id,
    *,
    title,
    sequence,
    timeline,
    story_settings=None,
    expected_revision=None,
    folder: str | None = None,
) -> tuple[str, str, str | None, dict | None, str | None]:
    """Validate and normalize save_current inputs without touching SQLite or disk."""
    pid = _validate_id(project_id, "project_id")
    seq = _validate_sequence(sequence)
    provided_title = _normalize_title(title) if title is not None else None
    provided_tl = _normalize_timeline(timeline) if timeline is not None else None
    if isinstance(provided_tl, dict):
        prompt_spec.sync_timeline_prompts(provided_tl)
    if story_settings is not None and not isinstance(story_settings, dict):
        raise ValueError("story_settings must be a JSON object.")
    if expected_revision is not None and (type(expected_revision) is not int or expected_revision < 0):
        raise ValueError("expected_revision must be a non-negative integer.")
    norm_folder = studio_db._validate_mandatory_folder(folder) if folder is not None else None
    return pid, seq, provided_title, provided_tl, norm_folder


def save_current(
    project_id,
    *,
    title,
    sequence,
    timeline,
    story_settings=None,
    expected_revision=None,
    client_id: str = "",
    folder: str | None = None,
    enforce_track_locks: bool = False,
    _notify: bool = True,
) -> dict:
    """Atomically upsert a project in studio.sqlite3; returns {id, revision, updated, disk_sig, conflict?}."""
    pid, seq, provided_title, provided_tl, norm_folder = _validate_save_current_payload(
        project_id,
        title=title,
        sequence=sequence,
        timeline=timeline,
        story_settings=story_settings,
        expected_revision=expected_revision,
        folder=folder,
    )
    clean_client_id = str(client_id or "")

    with LOCK:
        with studio_db.transaction() as db:
            row = db.execute("SELECT * FROM projects WHERE id = ?", (pid,)).fetchone()
            existing = _row_to_current_dict(row) if (row is not None and int(row["revision"]) > 0) else None
            current_rev = existing["revision"] if existing is not None else 0
            existing_sig = existing["disk_sig"] if existing is not None else ""

            if expected_revision is not None and current_rev != expected_revision:
                existing_folder_matches = True
                if existing is not None and norm_folder is not None:
                    meta_row = db.execute(
                        "SELECT folder FROM library_meta WHERE project_key = ?", (pid,)
                    ).fetchone()
                    existing_folder = (
                        (meta_row["folder"] or "").strip() if meta_row is not None else ""
                    ) or studio_db.DEFAULT_FOLDER
                    existing_folder_matches = existing_folder == norm_folder
                if (
                    existing is not None
                    and existing_folder_matches
                    and seq == existing["sequence"]
                    and (provided_title is None or provided_title == existing["title"])
                    and (provided_tl is None or _canonical_json(provided_tl) == _canonical_json(existing["timeline"]))
                    and (
                        story_settings is None
                        or _canonical_json(story_settings) == _canonical_json(existing.get("story_settings") or {})
                    )
                ):
                    return {
                        "id": pid,
                        "revision": current_rev,
                        "updated": existing["updated"],
                        "disk_sig": existing_sig,
                        "deduped": True,
                    }
                return {
                    "id": pid,
                    "revision": current_rev,
                    "updated": existing["updated"] if existing is not None else 0,
                    "disk_sig": existing_sig,
                    "conflict": True,
                    "project": existing,
                }

            if enforce_track_locks and isinstance(existing, dict) and isinstance(provided_tl, dict):
                violation = tracks.find_locked_track_violation(existing.get("timeline"), provided_tl)
                if violation is not None:
                    return {
                        "id": pid,
                        "revision": current_rev,
                        "updated": existing["updated"],
                        "disk_sig": existing_sig,
                        "error": violation["message"],
                        "error_code": violation["code"],
                        "code": violation["code"],
                        "conflict": True,
                        "path": violation["path"],
                        "track_id": violation["track_id"],
                        "track_name": violation["track_name"],
                        "details": violation["details"],
                    }

            if isinstance(provided_tl, dict):
                tracks.normalize_track_locks(provided_tl)

            old_title = existing["title"] if existing is not None else None
            old_story_title = (
                ((existing.get("timeline") or {}).get("story") or {}).get("title")
                if existing is not None and isinstance(existing.get("timeline"), dict)
                else None
            )
            tl = provided_tl if provided_tl is not None else copy.deepcopy((existing or {}).get("timeline") or {})
            new_story_title = (
                (tl.get("story") or {}).get("title")
                if isinstance(tl, dict) and isinstance(tl.get("story"), dict)
                else None
            )

            clear_custom_title = False
            if provided_title is not None:
                clean_title = provided_title
                if old_title is not None and clean_title != old_title:
                    clear_custom_title = True
            else:
                if (
                    isinstance(new_story_title, str)
                    and new_story_title.strip()
                    and new_story_title.strip() != (str(old_story_title or "").strip())
                ):
                    clean_title = _normalize_title(new_story_title)
                    clear_custom_title = True
                else:
                    clean_title = old_title or "Untitled project"

            settings = (
                copy.deepcopy(story_settings)
                if story_settings is not None
                else copy.deepcopy((existing or {}).get("story_settings") or {})
            )
            checkpoint_name = str(settings.get("legacy_checkpoint_name") or "")
            revision = current_rev + 1
            updated = time.time()
            created = float(row["created"]) if (row is not None and row["created"]) else updated
            workflow_snapshot_json = row["workflow_snapshot_json"] if row is not None else None

            tl_json = _encode_json(tl)
            ss_json = _encode_json(settings)
            box_count, duration_s = _project_metrics(tl)
            disk_sig = _compute_disk_sig(pid, clean_title, seq, revision, tl_json, ss_json)

            db.execute(
                """
                INSERT INTO projects
                    (id, title, sequence, revision, disk_sig, box_count, duration_s, checkpoint_name,
                     timeline_json, story_settings_json, workflow_snapshot_json, created, updated)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    title = excluded.title,
                    sequence = excluded.sequence,
                    revision = excluded.revision,
                    disk_sig = excluded.disk_sig,
                    box_count = excluded.box_count,
                    duration_s = excluded.duration_s,
                    checkpoint_name = excluded.checkpoint_name,
                    timeline_json = excluded.timeline_json,
                    story_settings_json = excluded.story_settings_json,
                    workflow_snapshot_json = excluded.workflow_snapshot_json,
                    updated = excluded.updated
                """,
                (
                    pid,
                    clean_title,
                    seq,
                    revision,
                    disk_sig,
                    box_count,
                    duration_s,
                    checkpoint_name,
                    tl_json,
                    ss_json,
                    workflow_snapshot_json,
                    created,
                    updated,
                ),
            )
            _sync_take_refs_in_tx(
                db,
                owner_kind="project",
                owner_id=pid,
                sequence=seq,
                timeline=tl,
            )
            _upsert_meta_and_fts_in_tx(
                db,
                project_id=pid,
                title=clean_title,
                sequence=seq,
                timeline=tl,
                story_settings=settings,
                updated=updated,
                created=created,
                clear_custom_title=clear_custom_title,
                folder=norm_folder,
            )

    if _notify:
        _notify_project_updated(
            pid,
            revision=revision,
            sequence=seq,
            title=clean_title,
            client_id=clean_client_id,
        )
    return {"id": pid, "revision": revision, "updated": updated, "disk_sig": disk_sig}


def load_current(project_id) -> dict | None:
    """Load saved project from studio.sqlite3 with disk_sig, or None if not found."""
    pid = _validate_id(project_id, "project_id")
    with LOCK, studio_db.connect() as db:
        row = db.execute(
            "SELECT * FROM projects WHERE id = ? AND revision > 0", (pid,)
        ).fetchone()
        if row is None:
            return None
        return _row_to_current_dict(row)


def load_corpus_projects(
    *,
    folder: str | None = None,
    project_ids: list[str] | tuple[str, ...] | None = None,
) -> list[dict]:
    """Load a batched snapshot of saved projects for corpus export in one SQLite read.

    Exactly one of `folder` or `project_ids` must be provided:
    - `folder`: returns active (non-trashed, non-archived) projects whose normalized folder
      (falling back to `studio_db.DEFAULT_FOLDER`) matches `folder`, ordered by
      `updated DESC, id ASC`. Any legacy projects missing a `library_meta` row are synced
      first so they are never silently dropped.
    - `project_ids`: validates and deduplicates IDs preserving input order, loading all
      matching `revision > 0` rows in one connection and returning them in input order.
    """
    has_folder = folder is not None
    has_ids = project_ids is not None
    if has_folder and has_ids:
        raise ValueError("Specify either folder or project_ids, not both.")
    if not has_folder and not has_ids:
        raise ValueError("Specify folder or project_ids.")

    if has_folder:
        if not isinstance(folder, str) or not folder.strip():
            raise ValueError("folder must be a non-empty string.")
        folder_norm = " ".join(folder.split())
        folder_sql = """
            SELECT p.id, p.title, p.sequence, p.revision,
                   p.timeline_json, p.story_settings_json, p.updated
            FROM projects p
            LEFT JOIN library_meta m ON m.project_key = p.id
            WHERE p.revision > 0
              AND m.trashed_at IS NULL
              AND COALESCE(m.archived, 0) = 0
              AND COALESCE(NULLIF(TRIM(m.folder, ' ' || char(9) || char(10) || char(13)), ''), ?) = ?
            ORDER BY p.updated DESC, p.id ASC
        """
        with LOCK:
            missing_ids: list[str] = []
            with studio_db.connect() as db:
                missing_rows = db.execute(
                    """
                    SELECT p.id
                    FROM projects p
                    LEFT JOIN library_meta m ON m.project_key = p.id
                    WHERE p.revision > 0 AND m.project_key IS NULL
                    """
                ).fetchall()
                if missing_rows:
                    missing_ids = [row["id"] for row in missing_rows]
                else:
                    rows = db.execute(
                        folder_sql, (studio_db.DEFAULT_FOLDER, folder_norm)
                    ).fetchall()
            if missing_ids:
                with studio_db.transaction() as tx:
                    for pid in missing_ids:
                        sync_project_index(pid, db=tx)
                    rows = tx.execute(
                        folder_sql, (studio_db.DEFAULT_FOLDER, folder_norm)
                    ).fetchall()
        return [_row_to_current_dict(row) for row in rows]

    if not isinstance(project_ids, (list, tuple)):
        raise ValueError("project_ids must be a list or tuple of project IDs.")
    unique_ids: list[str] = []
    seen: set[str] = set()
    for raw_pid in project_ids:
        pid = _validate_id(raw_pid, "project_id")
        if pid not in seen:
            seen.add(pid)
            unique_ids.append(pid)
    if not unique_ids:
        return []

    rows_by_id: dict[str, object] = {}
    with LOCK, studio_db.connect() as db:
        chunk_size = 400
        for idx in range(0, len(unique_ids), chunk_size):
            chunk = unique_ids[idx : idx + chunk_size]
            placeholders = ",".join("?" for _ in chunk)
            fetched = db.execute(
                f"""
                SELECT id, title, sequence, revision,
                       timeline_json, story_settings_json, updated
                FROM projects
                WHERE id IN ({placeholders}) AND revision > 0
                """,
                chunk,
            ).fetchall()
            for row in fetched:
                rows_by_id[row["id"]] = row

    return [_row_to_current_dict(rows_by_id[pid]) for pid in unique_ids if pid in rows_by_id]


def load_current_meta(project_id) -> dict | None:
    """Load lightweight metadata + disk_sig for a project, or None."""
    pid = _validate_id(project_id, "project_id")
    with LOCK, studio_db.connect() as db:
        row = db.execute(
            """
            SELECT id, title, sequence, revision, timeline_json, story_settings_json, updated
            FROM projects WHERE id = ? AND revision > 0
            """,
            (pid,),
        ).fetchone()
        if row is None:
            return None
        sig = _compute_disk_sig(
            row["id"],
            row["title"],
            row["sequence"],
            int(row["revision"]),
            row["timeline_json"] or "{}",
            row["story_settings_json"] or "{}",
        )
        return {
            "ok": True,
            "project_id": row["id"],
            "revision": int(row["revision"]),
            "sequence": row["sequence"] or "",
            "updated": float(row["updated"]),
            "disk_sig": sig,
        }


def load_workflow_snapshot(project_id) -> dict | None:
    """Load persisted workflow snapshot for `project_id`, or None if absent."""
    pid = _validate_id(project_id, "project_id")
    with LOCK, studio_db.connect() as db:
        row = db.execute(
            "SELECT workflow_snapshot_json FROM projects WHERE id = ?", (pid,)
        ).fetchone()
        if row is None or not row["workflow_snapshot_json"]:
            return None
        try:
            data = json.loads(row["workflow_snapshot_json"])
        except ValueError:
            return None
        return data if isinstance(data, dict) else None


def save_workflow_snapshot(project_id, workflow_ui, workflow_api, *, extra=None) -> dict:
    """Persist workflow snapshot ONLY on explicit Render/Save."""
    pid = _validate_id(project_id, "project_id")
    if workflow_ui is not None and not isinstance(workflow_ui, dict):
        raise ValueError("workflow_ui must be a JSON object.")
    if workflow_api is not None and not isinstance(workflow_api, dict):
        raise ValueError("workflow_api must be a JSON object.")
    if workflow_ui is None and workflow_api is None:
        raise ValueError("workflow_snapshot requires workflow_ui or workflow_api.")
    if extra is not None and not isinstance(extra, dict):
        raise ValueError("workflow_snapshot extra must be a JSON object.")

    with LOCK, studio_db.transaction() as db:
        row = db.execute(
            "SELECT workflow_snapshot_json FROM projects WHERE id = ?", (pid,)
        ).fetchone()
        existing = None
        if row is not None and row["workflow_snapshot_json"]:
            try:
                parsed = json.loads(row["workflow_snapshot_json"])
                if isinstance(parsed, dict):
                    existing = parsed
            except ValueError:
                existing = None
        revision = (existing.get("revision", 0) if isinstance(existing, dict) else 0) + 1
        updated = time.time()
        record = {
            "version": 1,
            "id": pid,
            "revision": revision,
            "updated": updated,
            "workflow_ui": copy.deepcopy(workflow_ui),
            "workflow_api": copy.deepcopy(workflow_api),
        }
        if extra:
            for key, val in extra.items():
                if key not in ("version", "id", "revision", "updated", "workflow_ui", "workflow_api"):
                    record[key] = copy.deepcopy(val)
        encoded = _encode_json(record)
        db.execute(
            """
            INSERT INTO projects
                (id, title, sequence, revision, disk_sig, box_count, duration_s,
                 timeline_json, story_settings_json, workflow_snapshot_json, created, updated)
            VALUES (?, '', '', 0, '', 0, 0.0, '{}', '{}', ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                workflow_snapshot_json = excluded.workflow_snapshot_json
            """,
            (pid, encoded, updated, updated),
        )
        return {"ok": True, "id": pid, "revision": revision, "updated": updated}


def list_projects() -> list[dict]:
    """List saved projects in studio.sqlite3, sorted newest-first by updated timestamp."""
    with LOCK, studio_db.connect() as db:
        rows = db.execute(
            """
            SELECT p.id, p.title, p.sequence, p.updated, p.revision, p.box_count,
                   (SELECT COUNT(*) FROM project_checkpoints c WHERE c.project_id = p.id) AS checkpoints
            FROM projects p
            WHERE p.revision > 0
            ORDER BY p.updated DESC, p.id ASC
            """
        ).fetchall()
        return [
            {
                "id": row["id"],
                "title": row["title"] or "Untitled project",
                "sequence": row["sequence"] or "",
                "updated": float(row["updated"]),
                "revision": int(row["revision"]),
                "boxes": int(row["box_count"]),
                "checkpoints": int(row["checkpoints"]),
            }
            for row in rows
        ]


def list_projects_by_sequence(sequence: str) -> list[dict]:
    """List non-trashed saved projects matching `sequence` case-insensitively, newest-first."""
    if not isinstance(sequence, str) or not sequence.strip():
        return []
    target_lower = sequence.strip().lower()
    with LOCK, studio_db.connect() as db:
        rows = db.execute(
            """
            SELECT p.id, p.title, p.sequence, p.updated, p.revision, p.box_count,
                   (SELECT COUNT(*) FROM project_checkpoints c WHERE c.project_id = p.id) AS checkpoints
            FROM projects p
            LEFT JOIN library_meta m ON m.project_key = p.id
            WHERE LOWER(TRIM(p.sequence)) = ?
              AND p.revision > 0
              AND m.trashed_at IS NULL
            ORDER BY p.updated DESC, p.id ASC
            """,
            (target_lower,),
        ).fetchall()
        return [
            {
                "id": row["id"],
                "title": row["title"] or "Untitled project",
                "sequence": row["sequence"] or "",
                "updated": float(row["updated"]),
                "revision": int(row["revision"]),
                "boxes": int(row["box_count"]),
                "checkpoints": int(row["checkpoints"]),
            }
            for row in rows
        ]


def find_project_by_sequence(sequence: str) -> str | None:
    """Return an existing non-trashed project_id owning `sequence`, or None."""
    if not isinstance(sequence, str) or not sequence.strip():
        return None
    try:
        validated = store.validate_name(sequence)
    except ValueError:
        return None
    target = os.path.normcase(validated)
    target_lower = validated.strip().lower()
    with LOCK, studio_db.connect() as db:
        rows = db.execute(
            """
            SELECT p.id, p.sequence, COALESCE(m.archived, 0) AS archived, p.updated
            FROM projects p
            LEFT JOIN library_meta m ON m.project_key = p.id
            WHERE LOWER(TRIM(p.sequence)) = ?
              AND p.revision > 0
              AND m.trashed_at IS NULL
            ORDER BY COALESCE(m.archived, 0) ASC, p.updated DESC, p.id ASC
            """,
            (target_lower,),
        ).fetchall()
        for row in rows:
            seq = row["sequence"]
            if isinstance(seq, str) and seq.strip():
                try:
                    if os.path.normcase(store.validate_name(seq)) == target:
                        return row["id"]
                except ValueError:
                    if os.path.normcase(seq.strip()) == target:
                        return row["id"]
        return None


CHECKPOINT_KINDS = ("manual", "auto", "pre_destructive")
BACKUP_SETTINGS_KEY = "backup_settings"
DEFAULT_MAX_PRE_DESTRUCTIVE_BACKUPS = 10
DEFAULT_BACKUP_SETTINGS = {
    "enabled": True,
    "interval_minutes": 5,
    "max_auto_backups": 10,
    "pre_destructive_enabled": True,
}
_MIN_BACKUP_INTERVAL_MINUTES = 1
_MAX_BACKUP_INTERVAL_MINUTES = 120
_MIN_MAX_AUTO_BACKUPS = 1
_MAX_MAX_AUTO_BACKUPS = 100


def _normalize_checkpoint_kind(kind) -> str:
    if kind is None or kind == "":
        return "manual"
    if not isinstance(kind, str):
        raise ValueError("Checkpoint kind must be 'manual', 'auto', or 'pre_destructive'.")
    cleaned = kind.strip().lower()
    if cleaned not in CHECKPOINT_KINDS:
        raise ValueError("Checkpoint kind must be 'manual', 'auto', or 'pre_destructive'.")
    return cleaned


def normalize_backup_settings(raw=None, *, base: dict | None = None, strict: bool = False) -> dict:
    current = dict(DEFAULT_BACKUP_SETTINGS)
    if isinstance(base, dict):
        for key in DEFAULT_BACKUP_SETTINGS:
            if key in base:
                current[key] = base[key]
    if raw is None:
        return current
    if not isinstance(raw, dict):
        if strict:
            raise ValueError("Backup settings must be a JSON object.")
        return current

    if "enabled" in raw and raw["enabled"] is not None:
        val = raw["enabled"]
        if isinstance(val, bool):
            current["enabled"] = val
        elif strict:
            raise ValueError("enabled must be a boolean.")
        else:
            current["enabled"] = bool(val)

    if "pre_destructive_enabled" in raw and raw["pre_destructive_enabled"] is not None:
        val = raw["pre_destructive_enabled"]
        if isinstance(val, bool):
            current["pre_destructive_enabled"] = val
        elif strict:
            raise ValueError("pre_destructive_enabled must be a boolean.")
        else:
            current["pre_destructive_enabled"] = bool(val)

    if "interval_minutes" in raw and raw["interval_minutes"] is not None:
        val = raw["interval_minutes"]
        if isinstance(val, bool) or not isinstance(val, int):
            if strict:
                raise ValueError(
                    f"interval_minutes must be an integer between {_MIN_BACKUP_INTERVAL_MINUTES} and {_MAX_BACKUP_INTERVAL_MINUTES}."
                )
        elif _MIN_BACKUP_INTERVAL_MINUTES <= val <= _MAX_BACKUP_INTERVAL_MINUTES:
            current["interval_minutes"] = val
        elif strict:
            raise ValueError(
                f"interval_minutes must be between {_MIN_BACKUP_INTERVAL_MINUTES} and {_MAX_BACKUP_INTERVAL_MINUTES}."
            )
        else:
            current["interval_minutes"] = max(
                _MIN_BACKUP_INTERVAL_MINUTES, min(_MAX_BACKUP_INTERVAL_MINUTES, val)
            )

    if "max_auto_backups" in raw and raw["max_auto_backups"] is not None:
        val = raw["max_auto_backups"]
        if isinstance(val, bool) or not isinstance(val, int):
            if strict:
                raise ValueError(
                    f"max_auto_backups must be an integer between {_MIN_MAX_AUTO_BACKUPS} and {_MAX_MAX_AUTO_BACKUPS}."
                )
        elif _MIN_MAX_AUTO_BACKUPS <= val <= _MAX_MAX_AUTO_BACKUPS:
            current["max_auto_backups"] = val
        elif strict:
            raise ValueError(
                f"max_auto_backups must be between {_MIN_MAX_AUTO_BACKUPS} and {_MAX_MAX_AUTO_BACKUPS}."
            )
        else:
            current["max_auto_backups"] = max(
                _MIN_MAX_AUTO_BACKUPS, min(_MAX_MAX_AUTO_BACKUPS, val)
            )

    return current


def load_backup_settings() -> dict:
    """Load persisted global backup preferences from SQLite studio_settings."""
    with LOCK:
        stored = studio_db.setting_get(BACKUP_SETTINGS_KEY)
        return normalize_backup_settings(stored, strict=False)


def save_backup_settings(updates: dict) -> dict:
    """Validate and persist global backup preferences to SQLite studio_settings."""
    if not isinstance(updates, dict):
        raise ValueError("Backup settings must be a JSON object.")
    with LOCK:
        current = normalize_backup_settings(studio_db.setting_get(BACKUP_SETTINGS_KEY), strict=False)
        updated = normalize_backup_settings(updates, base=current, strict=True)
        studio_db.setting_set(BACKUP_SETTINGS_KEY, updated)
        return updated


def _prune_checkpoints_in_tx(db, project_id: str, kind: str, keep_limit: int) -> list[str]:
    """Delete oldest checkpoints of `kind` beyond `keep_limit` and clean their take refs. Never prunes manual."""
    if kind not in ("auto", "pre_destructive") or keep_limit < 0:
        return []
    stale_rows = db.execute(
        """
        SELECT id FROM project_checkpoints
        WHERE project_id = ? AND kind = ?
        ORDER BY created DESC, id DESC
        LIMIT -1 OFFSET ?
        """,
        (project_id, kind, int(keep_limit)),
    ).fetchall()
    pruned_ids = [row["id"] for row in stale_rows]
    for stale_id in pruned_ids:
        db.execute(
            "DELETE FROM project_checkpoints WHERE id = ? AND project_id = ?",
            (stale_id, project_id),
        )
        db.execute(
            "DELETE FROM project_take_refs WHERE owner_kind = 'checkpoint' AND owner_id = ?",
            (stale_id,),
        )
    return pruned_ids


def save_checkpoint(project_id, name, *, timeline, sequence, kind: str = "manual") -> dict:
    """Save a lightweight checkpoint in SQLite with ZERO file moves on active takes."""
    pid = _validate_id(project_id, "project_id")
    clean_kind = _normalize_checkpoint_kind(kind)
    if name is None and clean_kind == "auto":
        name = "Auto backup"
    if not isinstance(name, str) or not 1 <= len(name.strip()) <= _MAX_TITLE:
        raise ValueError("Checkpoint name must be 1-120 characters.")
    clean_name = name.strip()
    seq = _validate_sequence(sequence)
    tl = _normalize_timeline(timeline)
    folder = store.sequence_dir(nodes.sequences_root(), seq)

    with nodes.sequence_lock(folder), LOCK:
        backup_settings = normalize_backup_settings(
            studio_db.setting_get(BACKUP_SETTINGS_KEY), strict=False
        )
        manifest = store.load_manifest(folder) if os.path.isdir(folder) else store.empty_manifest(seq)
        active_takes = {}
        for _, key, entry in _manifest_entries(manifest):
            created = entry.get("created")
            if isinstance(created, str) and created:
                active_takes[key] = created
        tl_json = _encode_json(tl)
        active_takes_json = _encode_json(active_takes)
        checkpoint_id = f"cp_{int(time.time() * 1000)}_{uuid.uuid4().hex[:8]}"
        created_ts = time.time()
        created_iso = _format_checkpoint_ts(created_ts)

        with studio_db.transaction() as db:
            if clean_kind == "auto":
                latest = db.execute(
                    """
                    SELECT id, project_id, name, kind, sequence, timeline_json, active_takes_json, created
                    FROM project_checkpoints
                    WHERE project_id = ?
                    ORDER BY created DESC, id DESC
                    LIMIT 1
                    """,
                    (pid,),
                ).fetchone()
                if latest is not None and (latest["sequence"] or "") == seq:
                    try:
                        latest_tl = json.loads(latest["timeline_json"] or "{}")
                    except ValueError:
                        latest_tl = None
                    try:
                        raw_latest_active = latest["active_takes_json"]
                        latest_active = json.loads(raw_latest_active) if raw_latest_active else {}
                    except ValueError:
                        latest_active = None
                    if (
                        isinstance(latest_tl, dict)
                        and isinstance(latest_active, dict)
                        and _canonical_json(latest_tl) == _canonical_json(tl)
                        and _canonical_json(latest_active) == _canonical_json(active_takes)
                    ):
                        return {
                            "version": 1,
                            "id": latest["id"],
                            "project_id": latest["project_id"],
                            "name": latest["name"] or "Checkpoint",
                            "kind": latest["kind"] or "manual",
                            "created": _format_checkpoint_ts(latest["created"]),
                            "sequence": latest["sequence"] or "",
                            "timeline": latest_tl,
                            "active_takes": latest_active,
                            "skipped": True,
                        }

            db.execute(
                """
                INSERT OR IGNORE INTO projects
                    (id, title, sequence, revision, disk_sig, box_count, duration_s,
                     timeline_json, story_settings_json, workflow_snapshot_json, created, updated)
                VALUES (?, '', ?, 0, '', 0, 0.0, '{}', '{}', NULL, ?, ?)
                """,
                (pid, seq, created_ts, created_ts),
            )
            db.execute(
                """
                INSERT INTO project_checkpoints
                    (id, project_id, name, kind, sequence, box_count, timeline_json, active_takes_json, created)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    checkpoint_id,
                    pid,
                    clean_name,
                    clean_kind,
                    seq,
                    _timeline_box_count(tl),
                    tl_json,
                    active_takes_json,
                    created_ts,
                ),
            )
            _sync_take_refs_in_tx(
                db,
                owner_kind="checkpoint",
                owner_id=checkpoint_id,
                sequence=seq,
                timeline=tl,
                active_takes=active_takes,
            )
            if clean_kind == "auto":
                _prune_checkpoints_in_tx(db, pid, "auto", backup_settings["max_auto_backups"])
            elif clean_kind == "pre_destructive":
                _prune_checkpoints_in_tx(db, pid, "pre_destructive", DEFAULT_MAX_PRE_DESTRUCTIVE_BACKUPS)

        return {
            "version": 1,
            "id": checkpoint_id,
            "project_id": pid,
            "name": clean_name,
            "kind": clean_kind,
            "created": created_iso,
            "sequence": seq,
            "timeline": tl,
            "active_takes": active_takes,
        }


create_checkpoint = save_checkpoint


def list_checkpoints(project_id) -> list[dict]:
    """List saved checkpoints for `project_id`, newest first."""
    pid = _validate_id(project_id, "project_id")
    with LOCK, studio_db.connect() as db:
        rows = db.execute(
            """
            SELECT id, project_id, name, kind, sequence, box_count, active_takes_json, created
            FROM project_checkpoints
            WHERE project_id = ?
            ORDER BY created DESC, id DESC
            """,
            (pid,),
        ).fetchall()
        items = []
        for row in rows:
            try:
                raw_active = row["active_takes_json"]
                if raw_active is None or raw_active == "":
                    active = {}
                else:
                    active = json.loads(raw_active)
                if active is not None and not isinstance(active, dict):
                    active = {}
            except ValueError:
                active = {}
            items.append({
                "id": row["id"],
                "project_id": row["project_id"],
                "name": row["name"] or "Checkpoint",
                "kind": row["kind"] or "manual",
                "created": _format_checkpoint_ts(row["created"]),
                "sequence": row["sequence"] or "",
                "active_takes": active,
                "boxes": int(row["box_count"] or 0),
            })
        return items


def _load_checkpoint_row(project_id: str, checkpoint_id: str) -> dict | None:
    with studio_db.connect() as db:
        row = db.execute(
            """
            SELECT id, project_id, name, kind, sequence, timeline_json, active_takes_json, created
            FROM project_checkpoints
            WHERE id = ? AND project_id = ?
            """,
            (checkpoint_id, project_id),
        ).fetchone()
        if row is None:
            return None
        raw_active = row["active_takes_json"]
        if raw_active is None or raw_active == "":
            active_takes = {}
        else:
            active_takes = json.loads(raw_active)
        return {
            "id": row["id"],
            "project_id": row["project_id"],
            "name": row["name"],
            "kind": row["kind"] or "manual",
            "sequence": row["sequence"],
            "timeline": json.loads(row["timeline_json"] or "{}"),
            "active_takes": active_takes,
            "created": _format_checkpoint_ts(row["created"]),
        }


def get_checkpoint(project_id, checkpoint_id) -> dict:
    """Load a single saved checkpoint for `project_id` with its full timeline and active_takes."""
    pid = _validate_id(project_id, "project_id")
    cid = _validate_id(checkpoint_id, "checkpoint_id")
    with LOCK:
        cp = _load_checkpoint_row(pid, cid)
    if not isinstance(cp, dict):
        raise KeyError(f"Checkpoint {cid!r} not found.")
    raw_tl = cp.get("timeline")
    timeline = copy.deepcopy(raw_tl) if isinstance(raw_tl, dict) else {}
    return {
        "id": cp["id"],
        "project_id": cp["project_id"],
        "name": cp.get("name") or "Checkpoint",
        "kind": cp.get("kind") or "manual",
        "sequence": cp.get("sequence") or "",
        "timeline": timeline,
        "active_takes": copy.deepcopy(cp.get("active_takes")),
        "created": cp.get("created") or "",
    }


def restore_checkpoint(project_id, checkpoint_id, *, client_id: str = "") -> dict:
    """Restore a lightweight checkpoint atomically after auto-saving a 'Before restore' safety checkpoint."""
    pid = _validate_id(project_id, "project_id")
    cid = _validate_id(checkpoint_id, "checkpoint_id")

    while True:
        with LOCK:
            cp_peek = _load_checkpoint_row(pid, cid)
            if not isinstance(cp_peek, dict):
                raise ValueError(f"Checkpoint {cid!r} not found.")
            peek_seq = _validate_sequence(cp_peek.get("sequence"))
            cur_peek = load_current(pid)
            peek_safety_seq = (
                cur_peek.get("sequence")
                if cur_peek and cur_peek.get("sequence")
                else peek_seq
            )
            try:
                peek_safety_seq = _validate_sequence(peek_safety_seq)
            except ValueError:
                peek_safety_seq = peek_seq

        folder = store.sequence_dir(nodes.sequences_root(), peek_seq)
        safety_folder = store.sequence_dir(nodes.sequences_root(), peek_safety_seq)
        lock_folders = sorted(
            {os.path.normcase(os.path.abspath(f)): f for f in (folder, safety_folder)}.items(),
            key=lambda item: item[0],
        )

        with contextlib.ExitStack() as stack:
            for _, lock_folder in lock_folders:
                stack.enter_context(nodes.sequence_lock(lock_folder))
            stack.enter_context(LOCK)

            cp = _load_checkpoint_row(pid, cid)
            if not isinstance(cp, dict):
                raise ValueError(f"Checkpoint {cid!r} not found.")
            seq = _validate_sequence(cp.get("sequence"))
            current = load_current(pid)
            safety_seq = (
                current.get("sequence")
                if current and current.get("sequence")
                else seq
            )
            try:
                safety_seq = _validate_sequence(safety_seq)
            except ValueError:
                safety_seq = seq

            if seq != peek_seq or safety_seq != peek_safety_seq:
                continue

            if takes.busy(folder):
                raise ValueError(takes.BUSY)

            safety_timeline = current.get("timeline") if current else {}
            raw_wanted = cp.get("active_takes")
            if raw_wanted is not None and not isinstance(raw_wanted, dict):
                raise ValueError("Checkpoint active_takes must be a JSON object.")

            # Phase 1: Pre-validate checkpoint payload (title, sequence, timeline/prompt_spec, story_settings)
            # and every required take BEFORE saving "Before restore" or moving any file on disk.
            title = (current.get("title") if current else None) or cp.get("name") or "Untitled project"
            raw_story_settings = current.get("story_settings") if current else None
            story_settings = raw_story_settings if raw_story_settings is not None else {}
            cp_timeline = cp.get("timeline") if cp.get("timeline") is not None else {}
            _, seq, validated_title, validated_tl, _ = _validate_save_current_payload(
                pid,
                title=title,
                sequence=seq,
                timeline=cp_timeline,
                story_settings=story_settings,
            )

            manifest = None
            pre_restore_manifest = None
            manifest_path = os.path.join(folder, store.MANIFEST)
            manifest_existed = False
            wanted = None
            kept_entries = {}
            to_restore = []
            displaced = []
            restore_stems = set()
            displaced_by_stem = {}

            if raw_wanted is not None:
                wanted = raw_wanted
                folder_exists = os.path.isdir(folder)
                manifest_existed = folder_exists and os.path.isfile(manifest_path)
                manifest = store.load_manifest(folder) if folder_exists else store.empty_manifest(seq)
                pre_restore_manifest = copy.deepcopy(manifest)
                archived_list = takes.saved_takes(folder) if folder_exists else []

                active_items = _manifest_entries(manifest)
                active_by_key = {key: (kind, entry) for kind, key, entry in active_items}
                active_by_created = {}
                for kind, key, entry in active_items:
                    if isinstance(entry.get("created"), str) and entry["created"]:
                        _, target_id = _key_kind(key)
                        active_by_created[(kind, target_id, entry["created"])] = (kind, key, entry)
                archived_by_created = {}
                for take in archived_list:
                    entry = take.get("entry")
                    if isinstance(entry, dict) and isinstance(entry.get("created"), str) and entry["created"]:
                        take_kind, take_target_id = _entry_target(entry)
                        if take_kind is not None and take_target_id is not None:
                            archived_by_created.setdefault((take_kind, take_target_id, entry["created"]), take)

                required_stems = {}

                for key, created_id in wanted.items():
                    kind, target_id = _key_kind(key)
                    if not isinstance(created_id, str) or not created_id:
                        raise ValueError(f"Checkpoint {cid!r} has an invalid take id for {key!r}.")

                    if key in active_by_key and active_by_key[key][1].get("created") == created_id:
                        entry = active_by_key[key][1]
                        if not folder_exists or not _entry_files_present(folder, entry):
                            raise ValueError(f"Active take {created_id!r} for {key!r} is missing its files on disk.")
                        stem = entry["stem"]
                        if stem in required_stems:
                            raise ValueError(f"Checkpoint {cid!r} has conflicting stem {stem!r}.")
                        required_stems[stem] = key
                        kept_entries[key] = (kind, copy.deepcopy(entry))
                        continue

                    target_created_key = (kind, target_id, created_id)
                    if target_created_key in active_by_created:
                        _, _, entry = active_by_created[target_created_key]
                        if not folder_exists or not _entry_files_present(folder, entry):
                            raise ValueError(f"Active take {created_id!r} for {key!r} is missing its files on disk.")
                        stem = entry["stem"]
                        if stem in required_stems:
                            raise ValueError(f"Checkpoint {cid!r} has conflicting stem {stem!r}.")
                        required_stems[stem] = key
                        kept_entries[key] = (kind, copy.deepcopy(entry))
                        continue

                    take = archived_by_created.get(target_created_key)
                    if take is None:
                        raise ValueError(f"Checkpoint {cid!r} references missing take {created_id!r} for {key!r}.")
                    entry = take["entry"]
                    take_dir = os.path.join(folder, take["folder"])
                    if not _entry_files_present(take_dir, entry):
                        raise ValueError(f"Archived take {created_id!r} for {key!r} is missing its files on disk.")
                    stem = entry["stem"]
                    if stem in required_stems:
                        raise ValueError(f"Checkpoint {cid!r} has conflicting stem {stem!r}.")
                    required_stems[stem] = key
                    to_restore.append((key, kind, take))

                kept_created = {
                    (kind, _key_kind(key)[1], entry["created"])
                    for key, (kind, entry) in kept_entries.items()
                    if entry.get("created")
                }
                displaced = [
                    (kind, key, entry)
                    for kind, key, entry in active_items
                    if (kind, _key_kind(key)[1], entry.get("created")) not in kept_created
                ]
                restore_stems = {take["entry"]["stem"] for _, _, take in to_restore}
                displaced_by_stem = {entry["stem"]: (kind, entry) for kind, _, entry in displaced if entry.get("stem")}

            # Phase 1 succeeded: capture safety checkpoint right before Phase 2/3 mutations.
            safety_checkpoint = save_checkpoint(
                pid,
                "Before restore",
                timeline=safety_timeline,
                sequence=safety_seq,
                kind="pre_destructive",
            )

            # Unified Phase 2 + Phase 3 rollback block under sequence_lock and LOCK.
            all_moves = []
            created_archives = []
            manifest_written = False
            new_manifest = None

            try:
                if raw_wanted is not None:
                    # Phase 2: Perform swaps/archives with full rollback tracking.
                    now = datetime.datetime.now()
                    changed = bool(to_restore or displaced)

                    if changed:
                        new_manifest = copy.deepcopy(manifest)
                        new_takes = list(new_manifest.get("takes", []))
                        restored_entries = {}

                        for kind, _, entry in displaced:
                            stem = entry.get("stem")
                            if not stem or stem in restore_stems:
                                continue
                            rel = _archive_stem_tracked(folder, stem, now, all_moves, created_archives)
                            if rel:
                                new_takes.append(_archive_record(kind, entry, rel, now))

                        for key, kind, take in to_restore:
                            entry = copy.deepcopy(take["entry"])
                            stem = entry["stem"]
                            archived, moves = store.put_back_take(folder, stem, take["folder"], now)
                            all_moves.extend(moves)
                            if archived:
                                created_archives.append(archived)
                                disp_kind, disp_entry = displaced_by_stem.get(stem, (kind, entry))
                                new_takes.append(_archive_record(disp_kind, disp_entry, archived, now))
                            new_takes = [item for item in new_takes if item.get("folder") != take["folder"]]
                            restored_entries[key] = (kind, entry)

                        combined = {**kept_entries, **restored_entries}
                        new_segments, new_bridges, new_layers, new_patches = [], [], [], []
                        for key in wanted:
                            kind, entry = combined[key]
                            if kind == "bridge":
                                new_bridges.append(entry)
                            elif kind == "layer":
                                new_layers.append(entry)
                            elif kind == "patch":
                                new_patches.append(entry)
                            else:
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

                        boxes = validated_tl.get("boxes") if isinstance(validated_tl, dict) else None
                        if isinstance(boxes, list):
                            box_ids = [b["id"] for b in boxes if isinstance(b, dict) and b.get("id")]
                            if box_ids:
                                store.align(new_manifest, box_ids)

                        _clear_manifest_video_caches(new_manifest)
                        store.write_manifest(folder, new_manifest, release_held_files=False)
                        manifest_written = True
                    elif manifest_existed:
                        candidate_manifest = copy.deepcopy(manifest)
                        if _clear_manifest_video_caches(candidate_manifest):
                            new_manifest = candidate_manifest
                            store.write_manifest(folder, new_manifest, release_held_files=False)
                            manifest_written = True

                # Phase 3: Update current project to the restored checkpoint's timeline & sequence.
                save_current(
                    pid,
                    title=validated_title,
                    sequence=seq,
                    timeline=validated_tl,
                    story_settings=story_settings,
                    client_id=client_id,
                    _notify=False,
                )
            except Exception:
                if manifest_written:
                    try:
                        if manifest_existed:
                            store.write_manifest(
                                folder,
                                copy.deepcopy(pre_restore_manifest),
                                release_held_files=False,
                            )
                        elif os.path.exists(manifest_path):
                            os.remove(manifest_path)
                    except Exception:
                        logger.exception(
                            "Failed to restore pre-restore manifest during checkpoint rollback for %s/%s",
                            pid,
                            cid,
                        )
                if all_moves:
                    try:
                        store.undo_moves(folder, all_moves, None)
                    except Exception:
                        logger.exception(
                            "Failed to undo take file moves during checkpoint rollback for %s/%s",
                            pid,
                            cid,
                        )
                for rel in reversed(created_archives):
                    try:
                        path = os.path.join(folder, rel)
                        if os.path.isdir(path) and not os.listdir(path):
                            os.rmdir(path)
                    except Exception:
                        logger.exception(
                            "Failed to remove empty archive dir %s during checkpoint rollback for %s/%s",
                            rel,
                            pid,
                            cid,
                        )
                try:
                    delete_checkpoint(pid, safety_checkpoint["id"])
                except Exception:
                    logger.exception(
                        "Failed to remove safety checkpoint %s during checkpoint rollback for %s/%s",
                        safety_checkpoint["id"],
                        pid,
                        cid,
                    )
                raise

            if manifest_written and new_manifest is not None:
                store.flush_held(folder, new_manifest)

            updated_project = load_current(pid)
            result = {
                "project": updated_project,
                "safety_checkpoint": safety_checkpoint,
                "checkpoints": list_checkpoints(pid),
            }
            break

    _notify_project_updated(
        pid,
        revision=updated_project["revision"],
        sequence=seq,
        title=updated_project.get("title") or title,
        client_id=client_id,
    )
    return result


def delete_checkpoint(project_id, checkpoint_id) -> dict:
    """Delete a saved checkpoint and its take references from SQLite."""
    pid = _validate_id(project_id, "project_id")
    cid = _validate_id(checkpoint_id, "checkpoint_id")
    with LOCK, studio_db.transaction() as db:
        cur = db.execute(
            "DELETE FROM project_checkpoints WHERE id = ? AND project_id = ?",
            (cid, pid),
        )
        if cur.rowcount == 0:
            raise ValueError(f"Checkpoint {cid!r} not found.")
        db.execute(
            "DELETE FROM project_take_refs WHERE owner_kind = 'checkpoint' AND owner_id = ?",
            (cid,),
        )
        return {"ok": True, "id": cid}


def _collect_timeline_source_takes(timeline, out: set[str]) -> None:
    """Collect immutable `created` IDs referenced via box.source_take, box.audio_source_take, box.freeze.source_take, and patch.source_take."""
    if not isinstance(timeline, dict):
        return
    boxes = timeline.get("boxes")
    if not isinstance(boxes, list):
        return
    for box in boxes:
        if not isinstance(box, dict):
            continue
        source_take = box.get("source_take")
        if isinstance(source_take, str) and source_take.strip():
            out.add(source_take.strip())
        audio_source_take = box.get("audio_source_take")
        if isinstance(audio_source_take, str) and audio_source_take.strip():
            out.add(audio_source_take.strip())
        freeze = box.get("freeze")
        if isinstance(freeze, dict):
            f_take = freeze.get("source_take")
            if isinstance(f_take, str) and f_take.strip():
                out.add(f_take.strip())
        box_patches = box.get("patches")
        if isinstance(box_patches, list):
            for patch in box_patches:
                if not isinstance(patch, dict):
                    continue
                p_take = patch.get("source_take")
                if isinstance(p_take, str) and p_take.strip():
                    out.add(p_take.strip())


def referenced_takes(sequence) -> set[str]:
    """Return immutable entry['created'] IDs referenced by any project or checkpoint for `sequence` via O(log N) index."""
    if not isinstance(sequence, str) or not sequence.strip():
        return set()
    try:
        target = os.path.normcase(store.validate_name(sequence))
    except ValueError:
        return set()
    with LOCK, studio_db.connect() as db:
        rows = db.execute(
            "SELECT DISTINCT entry_created FROM project_take_refs WHERE sequence = ?",
            (target,),
        ).fetchall()
        return {row["entry_created"] for row in rows if row["entry_created"]}


def _native_workflow_sequences() -> tuple[set[str], str | None]:
    """Scan saved ComfyUI workflows under user/*/workflows/**/*.json for referenced H3C_Timeline sequences.

    Returns (set_of_normcase_sequences, unreadable_filename_or_error_reason_or_None).
    """
    sequences: set[str] = set()
    try:
        user_dir = folder_paths.get_user_directory()
    except Exception:
        return sequences, "user_directory_unavailable"
    if not user_dir or (isinstance(user_dir, str) and not user_dir.strip()):
        return sequences, "user_directory_unavailable"
    try:
        if not os.path.isdir(user_dir):
            return sequences, "user_directory_missing"
    except OSError:
        return sequences, "user_directory_unreadable"
    try:
        candidates = list(Path(user_dir).glob("*/workflows/**/*.json"))
    except OSError:
        return sequences, "workflow_scan_error"
    for path in candidates:
        try:
            is_file = path.is_file()
        except OSError:
            return sequences, path.name or "workflow_scan_error"
        if not is_file:
            continue
        try:
            with open(path, encoding="utf-8-sig") as stream:
                workflow = json.load(stream)
        except (OSError, ValueError):
            return sequences, path.name
        if not isinstance(workflow, dict) or not isinstance(workflow.get("nodes"), list):
            continue
        for node in workflow["nodes"]:
            if not isinstance(node, dict) or node.get("type") != "H3C_Timeline":
                continue
            widgets = _legacy_widget_values(node)
            name = widgets.get("name")
            if isinstance(name, str) and name.strip():
                try:
                    sequences.add(os.path.normcase(store.validate_name(name)))
                except ValueError:
                    sequences.add(os.path.normcase(name.strip()))
    return sequences, None


def _evaluate_media_deletion(pid: str, seq: str) -> tuple[str | None, str | None]:
    """Check whether `output/h3_sequences/<seq>/` can be safely deleted.

    Returns `(real_seq_dir_to_delete, None)` when safe, or `(None, reason)` when media must be kept.
    """
    if not seq or not seq.strip():
        return None, "no_sequence"
    try:
        validated = store.validate_name(seq)
    except ValueError:
        return None, "invalid_sequence"

    from .timeline_api.service import authorize_sequence

    authorize_sequence(validated, None, "take_delete")

    target_norm = os.path.normcase(validated)

    # 1. Check all other projects (and their checkpoints) in studio.sqlite3.
    with studio_db.connect() as db:
        other_rows = db.execute(
            """
            SELECT sequence FROM projects WHERE id != ? AND revision > 0 AND sequence != ''
            UNION
            SELECT sequence FROM project_checkpoints WHERE project_id != ? AND sequence != ''
            """,
            (pid, pid),
        ).fetchall()
    for row in other_rows:
        other_seq = row["sequence"]
        if isinstance(other_seq, str) and other_seq.strip():
            try:
                other_norm = os.path.normcase(store.validate_name(other_seq))
            except ValueError:
                other_norm = os.path.normcase(other_seq.strip())
            if other_norm == target_norm:
                return None, "referenced_by_other_project"

    # 2. Check all saved native workflows under user/*/workflows/**/*.json.
    native_seqs, unreadable = _native_workflow_sequences()
    if unreadable is not None:
        return None, f"unreadable_native_workflow:{unreadable}"
    if target_norm in native_seqs:
        return None, "referenced_by_native_workflow"

    # 3. Verify strict containment inside output/h3_sequences/ with ZERO symlinks or junctions.
    seq_root_raw = nodes.sequences_root()
    seq_root = os.path.realpath(seq_root_raw)
    raw_seq = os.path.join(seq_root, validated)
    if os.path.islink(raw_seq) or _is_junction(raw_seq):
        return None, "symlink_detected"
    real_seq = os.path.realpath(raw_seq)
    if (
        os.path.normcase(os.path.dirname(real_seq)) != os.path.normcase(seq_root)
        or os.path.normcase(os.path.abspath(raw_seq)) != os.path.normcase(real_seq)
    ):
        return None, "not_contained"
    if not os.path.isdir(real_seq):
        return None, "not_found"
    if _has_unsafe_descendant(real_seq):
        return None, "symlink_detected"

    # 4. Double-check busy state.
    if takes.busy(real_seq):
        raise ValueError(takes.BUSY)

    return real_seq, None


def _is_junction(path: str) -> bool:
    """Return True if `path` is a Windows NTFS junction."""
    isjunction = getattr(os.path, "isjunction", None)
    if callable(isjunction):
        try:
            return bool(isjunction(path))
        except OSError:
            return True
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        return False
    except OSError:
        return True
    reparse_tag = getattr(st, "st_reparse_tag", 0)
    mount_point_tag = getattr(stat, "IO_REPARSE_TAG_MOUNT_POINT", 0xA0000003)
    return bool(reparse_tag and reparse_tag == mount_point_tag)


def _has_unsafe_descendant(root_dir: str) -> bool:
    """Iteratively check descendants without traversing symlinks or Windows NTFS junctions."""
    stack = [root_dir]
    while stack:
        current = stack.pop()
        try:
            with os.scandir(current) as it:
                for child in it:
                    child_path = child.path
                    if child.is_symlink() or _is_junction(child_path):
                        return True
                    if os.path.normcase(os.path.abspath(child_path)) != os.path.normcase(
                        os.path.realpath(child_path)
                    ):
                        return True
                    if child.is_dir(follow_symlinks=False):
                        stack.append(child_path)
        except OSError:
            return True
    return False


def _is_contained_non_link_dir(entry_path: str, seq_root: str) -> str | None:
    """Return `realpath(entry_path)` iff it is a real directory directly inside `seq_root` (no symlink/junction)."""
    if os.path.islink(entry_path) or _is_junction(entry_path):
        return None
    try:
        real_entry = os.path.realpath(entry_path)
        abs_entry = os.path.abspath(entry_path)
    except OSError:
        return None
    if (
        os.path.normcase(os.path.dirname(real_entry)) != os.path.normcase(seq_root)
        or os.path.normcase(abs_entry) != os.path.normcase(real_entry)
    ):
        return None
    if not os.path.isdir(real_entry):
        return None
    return real_entry


def _normalize_staged_path(path: str) -> str:
    return os.path.normcase(os.path.realpath(path))


def _track_staged_deletion(staged_path: str) -> None:
    with LOCK:
        _ACTIVE_STAGED_DELETES.add(_normalize_staged_path(staged_path))


def _untrack_staged_deletion(staged_path: str) -> None:
    with LOCK:
        _ACTIVE_STAGED_DELETES.discard(_normalize_staged_path(staged_path))


def _rename_with_retry(src: str, dst: str, *, attempts: int = 6, base_delay: float = 0.015) -> None:
    """Rename `src` -> `dst`, retrying transient Windows locking errors (`WinError 5, 32, 33`)."""
    for attempt in range(attempts):
        try:
            os.rename(src, dst)
            return
        except OSError as exc:
            if not atomic_io._is_retryable_replace_error(exc) or attempt + 1 >= attempts:
                raise
            time.sleep(base_delay * (2 ** attempt))


def _stage_media_deletion(media_target: str) -> str:
    """Rename `media_target` to a sibling `.deleting_<seq>_<uuid>` folder inside `sequences_root()`."""
    parent = os.path.dirname(media_target)
    base = os.path.basename(media_target)
    staged_path = os.path.join(parent, f"{_DELETING_PREFIX}{base}_{uuid.uuid4().hex[:12]}")
    _track_staged_deletion(staged_path)
    try:
        os.rename(media_target, staged_path)
    except BaseException:
        _untrack_staged_deletion(staged_path)
        raise
    return staged_path


def _clear_pending_media_deletes(staged_names: list[str] | set[str], *, chunk_size: int = 400) -> None:
    if not staged_names:
        return
    names = list(staged_names)
    try:
        with studio_db.transaction() as db:
            for idx in range(0, len(names), chunk_size):
                chunk = names[idx : idx + chunk_size]
                placeholders = ",".join("?" for _ in chunk)
                db.execute(
                    f"DELETE FROM pending_media_deletes WHERE staged_name IN ({placeholders})",
                    chunk,
                )
    except Exception:
        logger.debug(
            "project_store: failed to clear pending_media_deletes rows %r",
            names,
            exc_info=True,
        )


def _fetch_live_sequences_norm(db) -> set[str]:
    live_rows = db.execute(
        """
        SELECT sequence FROM projects WHERE revision > 0 AND sequence != ''
        UNION
        SELECT sequence FROM project_checkpoints WHERE sequence != ''
        """
    ).fetchall()
    live_seqs_norm: set[str] = set()
    for row in live_rows:
        seq_val = row["sequence"]
        if isinstance(seq_val, str) and seq_val.strip():
            try:
                live_seqs_norm.add(os.path.normcase(store.validate_name(seq_val)))
            except ValueError:
                live_seqs_norm.add(os.path.normcase(seq_val.strip()))
    return live_seqs_norm


def _restore_unconfirmed_staged_dir(
    entry_path: str, entry_name: str, seq_root: str, live_seqs_norm: set[str]
) -> bool:
    """Restore an unconfirmed `.deleting_<seq>_<uuid>` folder if `<seq>` is still referenced and missing."""
    match = _STAGED_DELETE_NAME_RE.match(entry_name)
    if match is None:
        return False
    try:
        orig_seq = store.validate_name(match.group(1))
    except ValueError:
        return False
    orig_seq_norm = os.path.normcase(orig_seq)
    if orig_seq_norm not in live_seqs_norm:
        return False
    restore_path = os.path.join(seq_root, orig_seq)
    if os.path.normcase(os.path.dirname(os.path.abspath(restore_path))) != os.path.normcase(seq_root):
        return False
    lock_folder = store.sequence_dir(nodes.sequences_root(), orig_seq)
    entry_norm = _normalize_staged_path(entry_path)
    try:
        with nodes.sequence_lock(lock_folder), LOCK:
            if entry_norm in _ACTIVE_STAGED_DELETES:
                return False
            try:
                with studio_db.connect() as db:
                    pending = db.execute(
                        "SELECT 1 FROM pending_media_deletes WHERE staged_name = ? LIMIT 1",
                        (entry_name,),
                    ).fetchone()
                    if pending is not None:
                        return False
                    if orig_seq_norm not in _fetch_live_sequences_norm(db):
                        return False
            except Exception:
                logger.debug(
                    "project_store: could not re-verify SQLite state before restoring %r",
                    entry_path,
                    exc_info=True,
                )
                return False
            if os.path.exists(restore_path) or os.path.islink(restore_path) or not os.path.exists(entry_path):
                return False
            _rename_with_retry(entry_path, restore_path)
        logger.warning(
            "project_store: restored unconfirmed staged media folder %r -> %r",
            entry_path,
            restore_path,
        )
        return True
    except OSError:
        logger.debug(
            "project_store: could not restore unconfirmed staged media folder %r -> %r",
            entry_path,
            restore_path,
            exc_info=True,
        )
        return False


def cleanup_stale_deleting_media(*, exclude: str | list[str] | set[str] | None = None) -> int:
    """Best-effort cleanup of confirmed `.deleting_*` folders recorded in `pending_media_deletes`.

    Unconfirmed `.deleting_*` folders (e.g. from a pre-commit crash or failed rollback) are NEVER
    deleted: if their original sequence is still referenced in SQLite and missing on disk, they are
    restored back to `<seq>`; otherwise they are preserved on disk.
    """
    try:
        seq_root = os.path.realpath(nodes.sequences_root())
    except OSError:
        return 0
    if not os.path.isdir(seq_root):
        return 0

    try:
        with studio_db.connect() as db:
            pending_rows = db.execute("SELECT staged_name FROM pending_media_deletes").fetchall()
            live_seqs_norm = _fetch_live_sequences_norm(db)
    except Exception:
        logger.debug("project_store: could not query pending_media_deletes for cleanup", exc_info=True)
        return 0

    pending_names = {row["staged_name"] for row in pending_rows if isinstance(row["staged_name"], str)}

    exclude_norms: set[str] = set()
    if isinstance(exclude, str):
        if exclude:
            exclude_norms.add(_normalize_staged_path(exclude))
    elif exclude:
        for item in exclude:
            if isinstance(item, str) and item:
                exclude_norms.add(_normalize_staged_path(item))
    removed = 0
    seen_names: set[str] = set()
    cleared_pending: set[str] = set()

    try:
        entries = list(os.scandir(seq_root))
    except OSError:
        return 0

    for entry in entries:
        if not entry.name.startswith(_DELETING_PREFIX):
            continue
        seen_names.add(entry.name)
        try:
            if entry.is_symlink() or _is_junction(entry.path) or not entry.is_dir(follow_symlinks=False):
                continue
        except OSError:
            continue
        real_entry = _is_contained_non_link_dir(entry.path, seq_root)
        if real_entry is None:
            continue
        entry_norm = os.path.normcase(real_entry)
        if entry_norm in exclude_norms:
            continue
        with LOCK:
            if entry_norm in _ACTIVE_STAGED_DELETES:
                continue

        if entry.name in pending_names:
            if _has_unsafe_descendant(real_entry):
                logger.warning(
                    "project_store: skipping confirmed staging folder %r due to nested symlink or junction",
                    real_entry,
                )
                continue
            try:
                shutil.rmtree(real_entry)
                removed += 1
                cleared_pending.add(entry.name)
            except OSError:
                logger.debug(
                    "project_store: could not remove leftover staging folder %r",
                    real_entry,
                    exc_info=True,
                )
        else:
            _restore_unconfirmed_staged_dir(real_entry, entry.name, seq_root, live_seqs_norm)

    # Prune stale pending_media_deletes rows whose folders are already gone from disk.
    for pending_name in pending_names:
        if pending_name in seen_names:
            continue
        candidate_norm = _normalize_staged_path(os.path.join(seq_root, pending_name))
        if candidate_norm in exclude_norms:
            continue
        with LOCK:
            if candidate_norm in _ACTIVE_STAGED_DELETES:
                continue
        cleared_pending.add(pending_name)

    _clear_pending_media_deletes(cleared_pending)
    return removed


def delete_project(project_id, *, delete_media: bool = False) -> dict:
    """Delete a project from studio.sqlite3 (cascading checkpoints/refs/meta/FTS).

    When `delete_media=False` (default), never touches `output/h3_sequences/<seq>/`.
    When `delete_media=True`, removes `output/h3_sequences/<seq>/` ONLY if zero other projects and
    zero saved native workflows reference that sequence, the path is strictly contained with zero
    symlinks, and the sequence is not busy.
    """
    pid = _validate_id(project_id, "project_id")
    media_target: str | None = None
    media_kept_reason: str | None = None
    staged_media_target: str | None = None
    cancelled_batch_summaries: list[dict] = []
    cancelled_delivery_summaries: list[dict] = []

    while True:
        with LOCK, studio_db.connect() as db:
            row = db.execute(
                "SELECT id, sequence, revision, workflow_snapshot_json FROM projects WHERE id = ?",
                (pid,),
            ).fetchone()
        if row is None or (int(row["revision"]) == 0 and not row["workflow_snapshot_json"]):
            raise ValueError(f"Project {pid!r} not found.")

        peek_seq = row["sequence"] or ""
        folder = None
        if peek_seq:
            try:
                folder = store.sequence_dir(nodes.sequences_root(), peek_seq)
            except ValueError:
                folder = None

        with contextlib.ExitStack() as stack:
            if folder:
                stack.enter_context(nodes.sequence_lock(folder))
            stack.enter_context(LOCK)

            with studio_db.connect() as db:
                row = db.execute(
                    "SELECT id, sequence, revision, workflow_snapshot_json FROM projects WHERE id = ?",
                    (pid,),
                ).fetchone()
            if row is None or (int(row["revision"]) == 0 and not row["workflow_snapshot_json"]):
                raise ValueError(f"Project {pid!r} not found.")

            seq = row["sequence"] or ""
            if seq != peek_seq:
                continue

            if folder and takes.busy(folder):
                raise ValueError(takes.BUSY)

            media_target = None
            media_kept_reason = None
            if delete_media:
                media_target, media_kept_reason = _evaluate_media_deletion(pid, seq)

            staged_media_target = None
            if delete_media and media_target and os.path.isdir(media_target):
                staged_media_target = _stage_media_deletion(media_target)

            cancelled_batch_summaries = []
            cancelled_delivery_summaries = []
            try:
                with studio_db.transaction() as db:
                    cp_rows = db.execute(
                        "SELECT id FROM project_checkpoints WHERE project_id = ?", (pid,)
                    ).fetchall()
                    cp_ids = [r["id"] for r in cp_rows]
                    db.execute(
                        "DELETE FROM project_take_refs WHERE owner_kind = 'project' AND owner_id = ?",
                        (pid,),
                    )
                    if cp_ids:
                        placeholders = ",".join("?" for _ in cp_ids)
                        db.execute(
                            f"DELETE FROM project_take_refs WHERE owner_kind = 'checkpoint' AND owner_id IN ({placeholders})",
                            cp_ids,
                        )
                    db.execute("DELETE FROM projects WHERE id = ?", (pid,))
                    db.execute("DELETE FROM library_meta WHERE project_key = ?", (pid,))
                    studio_db.fts_delete_in_tx(db, pid)
                    if staged_media_target is not None:
                        db.execute(
                            "INSERT OR REPLACE INTO pending_media_deletes (staged_name, sequence, created) VALUES (?, ?, ?)",
                            (os.path.basename(staged_media_target), seq, time.time()),
                        )
                    other_shared = (
                        db.execute(
                            "SELECT 1 FROM projects WHERE sequence = ? AND revision > 0 LIMIT 1",
                            (seq,),
                        ).fetchone()
                        is not None
                        if seq
                        else False
                    )
                    if seq and not other_shared:
                        from . import delivery_queue, studio_batches

                        _, cancelled_batch_summaries = studio_batches.cancel_paused_for_sequence_in_tx(db, seq)
                        _, cancelled_delivery_summaries = delivery_queue.cancel_queued_for_sequence_in_tx(db, seq)
            except BaseException:
                if staged_media_target is not None:
                    restored = False
                    try:
                        if media_target and os.path.exists(staged_media_target):
                            _rename_with_retry(staged_media_target, media_target)
                        restored = True
                    except OSError:
                        logger.exception(
                            "project_store: failed to restore staged media folder %r -> %r after SQLite error; preserving staged folder",
                            staged_media_target,
                            media_target,
                        )
                    if restored:
                        _untrack_staged_deletion(staged_media_target)
                raise

            if staged_media_target is not None:
                try:
                    from . import library_service

                    library_service.invalidate_disk_bytes_cache(media_target)
                except Exception:
                    pass
            break

    # Both sequence_lock(folder) and project_store.LOCK are now released before rmtree / WS / stale cleanup.
    media_deleted = False
    if staged_media_target is not None:
        rmtree_failed = False
        try:
            if cancelled_batch_summaries:
                try:
                    from . import studio_batches

                    studio_batches.emit_batch_updates(cancelled_batch_summaries, step_completed=False)
                except Exception:
                    logger.debug("project_store: failed to emit cancelled batch updates", exc_info=True)
            if cancelled_delivery_summaries:
                try:
                    from . import delivery_queue

                    delivery_queue.emit_job_updates(cancelled_delivery_summaries)
                except Exception:
                    logger.debug("project_store: failed to emit cancelled delivery queue updates", exc_info=True)
            try:
                shutil.rmtree(staged_media_target)
            except OSError:
                rmtree_failed = True
                logger.warning(
                    "project_store: failed to remove staged media folder %r after SQLite delete; will retry cleanup later",
                    staged_media_target,
                    exc_info=True,
                )
        finally:
            _untrack_staged_deletion(staged_media_target)
        if not rmtree_failed:
            _clear_pending_media_deletes([os.path.basename(staged_media_target)])
        media_deleted = True
        cleanup_stale_deleting_media(exclude=staged_media_target if rmtree_failed else None)
    elif cancelled_batch_summaries or cancelled_delivery_summaries:
        if cancelled_batch_summaries:
            try:
                from . import studio_batches

                studio_batches.emit_batch_updates(cancelled_batch_summaries, step_completed=False)
            except Exception:
                logger.debug("project_store: failed to emit cancelled batch updates", exc_info=True)
        if cancelled_delivery_summaries:
            try:
                from . import delivery_queue

                delivery_queue.emit_job_updates(cancelled_delivery_summaries)
            except Exception:
                logger.debug("project_store: failed to emit cancelled delivery queue updates", exc_info=True)

    result = {"ok": True, "id": pid, "media_deleted": media_deleted}
    if delete_media and not media_deleted and media_kept_reason:
        result["media_kept_reason"] = media_kept_reason
    return result


def _fetch_project_delete_rows(db, project_ids: list[str], *, chunk_size: int = 400) -> dict[str, Any]:
    rows_by_id: dict[str, Any] = {}
    if not project_ids:
        return rows_by_id
    for idx in range(0, len(project_ids), chunk_size):
        chunk = project_ids[idx : idx + chunk_size]
        placeholders = ",".join("?" for _ in chunk)
        rows = db.execute(
            f"SELECT id, sequence, revision, workflow_snapshot_json FROM projects WHERE id IN ({placeholders})",
            chunk,
        ).fetchall()
        for row in rows:
            if int(row["revision"]) == 0 and not row["workflow_snapshot_json"]:
                continue
            rows_by_id[row["id"]] = row
    return rows_by_id


def _restore_staged_deletions(staged_entries: list[tuple[str, str, str]]) -> None:
    for staged_path, media_target, _seq in staged_entries:
        restored = False
        try:
            if media_target and os.path.exists(staged_path):
                _rename_with_retry(staged_path, media_target)
            restored = True
        except OSError:
            logger.exception(
                "project_store: failed to restore staged media folder %r -> %r after SQLite error; preserving staged folder",
                staged_path,
                media_target,
            )
        if restored:
            _untrack_staged_deletion(staged_path)


def _evaluate_media_deletions_batch(
    db,
    deletable_ids: list[str],
    seq_by_pid: dict[str, str],
    error_by_id: dict[str, str],
    seq_root_raw: str,
) -> tuple[list[str], list[tuple[str, str, str, list[str]]], dict[str, set[str]]]:
    """Evaluate which sequence folders in a bulk delete batch can be safely staged for deletion.

    Returns `(surviving_deletable_ids, media_candidates, seqs_by_owner)` where each candidate is
    `(real_seq, raw_seq_name, target_norm, referencing_pids)`.
    """
    from .timeline_api.contracts import APIError
    from .timeline_api.service import authorize_sequence

    pids_by_norm: dict[str, list[str]] = {}
    validated_by_norm: dict[str, str] = {}
    raw_seq_by_norm: dict[str, str] = {}
    for pid in deletable_ids:
        seq = seq_by_pid.get(pid, "")
        if not seq or not seq.strip():
            continue
        try:
            validated = store.validate_name(seq)
        except ValueError:
            continue
        target_norm = os.path.normcase(validated)
        if target_norm not in pids_by_norm:
            pids_by_norm[target_norm] = []
            validated_by_norm[target_norm] = validated
            raw_seq_by_norm[target_norm] = seq
        pids_by_norm[target_norm].append(pid)

    if not pids_by_norm:
        return deletable_ids, [], {}

    excluded_pids: set[str] = set()
    seq_root = os.path.realpath(seq_root_raw)
    contained_by_norm: dict[str, str] = {}

    # 1. Authorize and validate containment + busy state per unique sequence.
    for target_norm, validated in validated_by_norm.items():
        ref_pids = pids_by_norm[target_norm]
        try:
            authorize_sequence(validated, None, "take_delete")
        except (ValueError, OSError, KeyError, TypeError, APIError) as error:
            for pid in ref_pids:
                error_by_id[pid] = str(error)
                excluded_pids.add(pid)
            continue

        raw_seq = os.path.join(seq_root, validated)
        if os.path.islink(raw_seq) or _is_junction(raw_seq):
            continue
        real_seq = os.path.realpath(raw_seq)
        if (
            os.path.normcase(os.path.dirname(real_seq)) != os.path.normcase(seq_root)
            or os.path.normcase(os.path.abspath(raw_seq)) != os.path.normcase(real_seq)
        ):
            continue
        if not os.path.isdir(real_seq):
            continue
        if _has_unsafe_descendant(real_seq):
            continue
        if takes.busy(real_seq):
            for pid in ref_pids:
                error_by_id[pid] = takes.BUSY
                excluded_pids.add(pid)
            continue
        contained_by_norm[target_norm] = real_seq

    if excluded_pids:
        deletable_ids = [pid for pid in deletable_ids if pid not in excluded_pids]
    if not deletable_ids or not contained_by_norm:
        return deletable_ids, [], {}

    deletable_id_set = set(deletable_ids)

    # 2. Query remaining live sequences outside the deletable batch ONCE.
    live_rows = db.execute(
        """
        SELECT id AS owner_id, sequence FROM projects WHERE revision > 0 AND sequence != ''
        UNION ALL
        SELECT project_id AS owner_id, sequence FROM project_checkpoints WHERE sequence != ''
        """
    ).fetchall()
    other_live_seqs_norm: set[str] = set()
    seqs_by_owner: dict[str, set[str]] = {}
    for row in live_rows:
        owner_id = row["owner_id"]
        other_seq = row["sequence"]
        if not isinstance(other_seq, str) or not other_seq.strip():
            continue
        try:
            other_norm = os.path.normcase(store.validate_name(other_seq))
        except ValueError:
            other_norm = os.path.normcase(other_seq.strip())
        if owner_id in deletable_id_set:
            seqs_by_owner.setdefault(owner_id, set()).add(other_norm)
        else:
            other_live_seqs_norm.add(other_norm)

    # 3. Scan saved native workflows ONCE.
    native_seqs, unreadable = _native_workflow_sequences()
    if unreadable is not None:
        return deletable_ids, [], seqs_by_owner

    media_candidates: list[tuple[str, str, str, list[str]]] = []
    for target_norm, real_seq in contained_by_norm.items():
        if target_norm in other_live_seqs_norm or target_norm in native_seqs:
            continue
        ref_pids = [pid for pid in pids_by_norm[target_norm] if pid in deletable_id_set]
        if not ref_pids:
            continue
        media_candidates.append((real_seq, raw_seq_by_norm[target_norm], target_norm, ref_pids))

    return deletable_ids, media_candidates, seqs_by_owner


def delete_projects(project_ids, *, delete_media: bool = False) -> dict:
    """Delete multiple projects in a single SQLite write transaction.

    Preserves the `{"ok": True, "succeeded": [...], "failed": [...]}` response contract,
    deduplicated ID order, partial-failure semantics, sequence-lock ordering, and media
    safety guarantees of `delete_project`.
    """
    seen: set[str] = set()
    ordered_ids: list[str] = []
    for raw_id in project_ids:
        pid = str(raw_id)
        if pid not in seen:
            seen.add(pid)
            ordered_ids.append(pid)

    if not ordered_ids:
        return {"ok": True, "succeeded": [], "failed": []}

    error_by_id: dict[str, str] = {}
    valid_ids: list[str] = []
    for pid in ordered_ids:
        try:
            _validate_id(pid, "project_id")
        except ValueError as error:
            error_by_id[pid] = str(error)
        else:
            valid_ids.append(pid)

    if not valid_ids:
        failed = [{"id": pid, "error": error_by_id[pid]} for pid in ordered_ids]
        return {"ok": True, "succeeded": [], "failed": failed}

    staged_entries: list[tuple[str, str, str]] = []
    cancelled_batch_summaries: list[dict] = []
    cancelled_delivery_summaries: list[dict] = []
    remaining_ids = list(valid_ids)
    chunk_size = 400

    while remaining_ids:
        with LOCK, studio_db.connect() as db:
            peek_rows = _fetch_project_delete_rows(db, remaining_ids, chunk_size=chunk_size)

        candidate_ids: list[str] = []
        peek_seq_by_pid: dict[str, str] = {}
        for pid in remaining_ids:
            row = peek_rows.get(pid)
            if row is None:
                error_by_id[pid] = f"Project {pid!r} not found."
            else:
                candidate_ids.append(pid)
                peek_seq_by_pid[pid] = row["sequence"] or ""

        if not candidate_ids:
            break

        seq_root_raw = nodes.sequences_root()
        folder_by_pid: dict[str, str | None] = {}
        unique_lock_folders: dict[str, str] = {}
        for pid in candidate_ids:
            peek_seq = peek_seq_by_pid[pid]
            folder = None
            if peek_seq:
                try:
                    folder = store.sequence_dir(seq_root_raw, peek_seq)
                except ValueError:
                    folder = None
            folder_by_pid[pid] = folder
            if folder:
                norm_key = os.path.normcase(os.path.abspath(folder))
                unique_lock_folders.setdefault(norm_key, folder)

        sorted_lock_folders = [unique_lock_folders[key] for key in sorted(unique_lock_folders)]

        with contextlib.ExitStack() as stack:
            for folder in sorted_lock_folders:
                stack.enter_context(nodes.sequence_lock(folder))
            stack.enter_context(LOCK)

            with studio_db.connect() as db:
                verified_rows = _fetch_project_delete_rows(db, candidate_ids, chunk_size=chunk_size)

                surviving_ids: list[str] = []
                seq_by_pid: dict[str, str] = {}
                sequence_changed = False
                for pid in candidate_ids:
                    row = verified_rows.get(pid)
                    if row is None:
                        error_by_id[pid] = f"Project {pid!r} not found."
                        continue
                    seq = row["sequence"] or ""
                    surviving_ids.append(pid)
                    seq_by_pid[pid] = seq
                    if seq != peek_seq_by_pid[pid]:
                        sequence_changed = True

                if sequence_changed:
                    remaining_ids = surviving_ids
                    continue

                if not surviving_ids:
                    break

                busy_cache: dict[str, bool] = {}
                deletable_ids: list[str] = []
                for pid in surviving_ids:
                    folder = folder_by_pid.get(pid)
                    if folder:
                        is_busy = busy_cache.get(folder)
                        if is_busy is None:
                            is_busy = bool(takes.busy(folder))
                            busy_cache[folder] = is_busy
                        if is_busy:
                            error_by_id[pid] = takes.BUSY
                            continue
                    deletable_ids.append(pid)

                if not deletable_ids:
                    break

                media_candidates: list[tuple[str, str, str, list[str]]] = []
                seqs_by_owner: dict[str, set[str]] = {}
                if delete_media:
                    deletable_ids, media_candidates, seqs_by_owner = _evaluate_media_deletions_batch(
                        db,
                        deletable_ids,
                        seq_by_pid,
                        error_by_id,
                        seq_root_raw,
                    )

            if not deletable_ids:
                break

            staged_entries = []
            staged_with_norm: list[tuple[str, str, str, str]] = []
            staging_failed_pids: set[str] = set()
            if delete_media and media_candidates:
                try:
                    for media_target, seq_name, target_norm, ref_pids in media_candidates:
                        if not os.path.isdir(media_target):
                            continue
                        try:
                            staged_path = _stage_media_deletion(media_target)
                        except OSError as exc:
                            for pid in ref_pids:
                                error_by_id[pid] = str(exc)
                                staging_failed_pids.add(pid)
                            continue
                        staged_entries.append((staged_path, media_target, seq_name))
                        staged_with_norm.append((staged_path, media_target, seq_name, target_norm))
                except BaseException:
                    _restore_staged_deletions(staged_entries)
                    raise

                if staging_failed_pids:
                    deletable_ids = [pid for pid in deletable_ids if pid not in staging_failed_pids]
                    # If a project that failed media staging also references another staged sequence
                    # (e.g. via a checkpoint), restore that sequence so we never delete referenced media.
                    retained_norms: set[str] = set()
                    for pid in staging_failed_pids:
                        retained_norms.update(seqs_by_owner.get(pid, ()))
                    if retained_norms and staged_with_norm:
                        keep_entries: list[tuple[str, str, str]] = []
                        restore_entries: list[tuple[str, str, str]] = []
                        for staged_path, media_target, seq_name, target_norm in staged_with_norm:
                            if target_norm in retained_norms:
                                restore_entries.append((staged_path, media_target, seq_name))
                            else:
                                keep_entries.append((staged_path, media_target, seq_name))
                        if restore_entries:
                            _restore_staged_deletions(restore_entries)
                        staged_entries = keep_entries

            if not deletable_ids:
                if staged_entries:
                    _restore_staged_deletions(staged_entries)
                    staged_entries = []
                break

            cancelled_batch_summaries = []
            cancelled_delivery_summaries = []
            try:
                with studio_db.transaction() as db:
                    for idx in range(0, len(deletable_ids), chunk_size):
                        chunk = deletable_ids[idx : idx + chunk_size]
                        placeholders = ",".join("?" for _ in chunk)
                        cp_rows = db.execute(
                            f"SELECT id FROM project_checkpoints WHERE project_id IN ({placeholders})",
                            chunk,
                        ).fetchall()
                        cp_ids = [r["id"] for r in cp_rows]
                        db.execute(
                            f"DELETE FROM project_take_refs WHERE owner_kind = 'project' AND owner_id IN ({placeholders})",
                            chunk,
                        )
                        for cp_idx in range(0, len(cp_ids), chunk_size):
                            cp_chunk = cp_ids[cp_idx : cp_idx + chunk_size]
                            cp_placeholders = ",".join("?" for _ in cp_chunk)
                            db.execute(
                                f"DELETE FROM project_take_refs WHERE owner_kind = 'checkpoint' AND owner_id IN ({cp_placeholders})",
                                cp_chunk,
                            )
                        db.execute(
                            f"DELETE FROM projects WHERE id IN ({placeholders})",
                            chunk,
                        )
                        db.execute(
                            f"DELETE FROM library_meta WHERE project_key IN ({placeholders})",
                            chunk,
                        )
                        studio_db.fts_delete_many_in_tx(db, chunk, chunk_size=chunk_size)

                    if staged_entries:
                        now = time.time()
                        db.executemany(
                            "INSERT OR REPLACE INTO pending_media_deletes (staged_name, sequence, created) VALUES (?, ?, ?)",
                            [
                                (os.path.basename(staged_path), seq_name, now)
                                for staged_path, _media_target, seq_name in staged_entries
                            ],
                        )

                    deleted_seqs: list[str] = []
                    seen_seqs: set[str] = set()
                    for pid in deletable_ids:
                        seq = seq_by_pid.get(pid, "")
                        if seq and seq not in seen_seqs:
                            seen_seqs.add(seq)
                            deleted_seqs.append(seq)

                    still_shared_seqs: set[str] = set()
                    for idx in range(0, len(deleted_seqs), chunk_size):
                        seq_chunk = deleted_seqs[idx : idx + chunk_size]
                        seq_placeholders = ",".join("?" for _ in seq_chunk)
                        shared_rows = db.execute(
                            f"SELECT DISTINCT sequence FROM projects WHERE revision > 0 AND sequence IN ({seq_placeholders})",
                            seq_chunk,
                        ).fetchall()
                        for row in shared_rows:
                            still_shared_seqs.add(row["sequence"])

                    unshared_seqs = [seq for seq in deleted_seqs if seq not in still_shared_seqs]
                    if unshared_seqs:
                        from . import delivery_queue, studio_batches

                        for seq in unshared_seqs:
                            _, batch_summaries = studio_batches.cancel_paused_for_sequence_in_tx(db, seq)
                            if batch_summaries:
                                cancelled_batch_summaries.extend(batch_summaries)
                            _, delivery_summaries = delivery_queue.cancel_queued_for_sequence_in_tx(db, seq)
                            if delivery_summaries:
                                cancelled_delivery_summaries.extend(delivery_summaries)
            except BaseException:
                if staged_entries:
                    _restore_staged_deletions(staged_entries)
                raise

            break

    # All sequence_lock(folder) and project_store.LOCK locks are now released before cache
    # invalidation, rmtree, WS updates, pending_media_deletes cleanup, and stale folder cleanup.
    if staged_entries:
        try:
            from . import library_service

            for _staged_path, media_target, _seq_name in staged_entries:
                library_service.invalidate_disk_bytes_cache(media_target)
        except Exception:
            pass

    if cancelled_batch_summaries:
        try:
            from . import studio_batches

            studio_batches.emit_batch_updates(cancelled_batch_summaries, step_completed=False)
        except Exception:
            logger.debug("project_store: failed to emit cancelled batch updates", exc_info=True)

    if cancelled_delivery_summaries:
        try:
            from . import delivery_queue

            delivery_queue.emit_job_updates(cancelled_delivery_summaries)
        except Exception:
            logger.debug("project_store: failed to emit cancelled delivery queue updates", exc_info=True)

    if staged_entries:
        cleared_pending_names: list[str] = []
        failed_staged_paths: list[str] = []
        untracked_paths: set[str] = set()
        try:
            for staged_path, _media_target, _seq_name in staged_entries:
                rmtree_failed = False
                try:
                    shutil.rmtree(staged_path)
                except OSError:
                    rmtree_failed = True
                    logger.warning(
                        "project_store: failed to remove staged media folder %r after SQLite delete; will retry cleanup later",
                        staged_path,
                        exc_info=True,
                    )
                finally:
                    _untrack_staged_deletion(staged_path)
                    untracked_paths.add(staged_path)
                if rmtree_failed:
                    failed_staged_paths.append(staged_path)
                else:
                    cleared_pending_names.append(os.path.basename(staged_path))
        finally:
            for staged_path, _media_target, _seq_name in staged_entries:
                if staged_path not in untracked_paths:
                    _untrack_staged_deletion(staged_path)

        if cleared_pending_names:
            _clear_pending_media_deletes(cleared_pending_names)
        cleanup_stale_deleting_media(exclude=failed_staged_paths or None)

    succeeded = [pid for pid in ordered_ids if pid not in error_by_id]
    failed = [{"id": pid, "error": error_by_id[pid]} for pid in ordered_ids if pid in error_by_id]
    return {"ok": True, "succeeded": succeeded, "failed": failed}


def duplicate_project(project_id, new_title=None) -> dict:
    """Explicitly duplicate a project into a new project_id and independent sequence folder."""
    pid = _validate_id(project_id, "project_id")

    while True:
        with LOCK:
            source = load_current(pid)
        if source is None:
            raise ValueError(f"Project {pid!r} not found.")
        peek_seq = source.get("sequence") or "timeline"
        src_folder = store.sequence_dir(nodes.sequences_root(), peek_seq)

        with nodes.sequence_lock(src_folder), LOCK:
            source = load_current(pid)
            if source is None:
                raise ValueError(f"Project {pid!r} not found.")
            old_seq = source.get("sequence") or "timeline"
            if old_seq != peek_seq:
                continue

            default_title = f"{source.get('title') or 'Untitled project'} (copy)"[:_MAX_TITLE]
            title = _normalize_title(new_title, default=default_title)
            new_seq = _unique_sequence_name(old_seq, "copy")
            new_id = uuid.uuid4().hex[:16]

            dst_folder = store.sequence_dir(nodes.sequences_root(), new_seq)
            copied_dir = False
            if os.path.isdir(src_folder):
                if takes.busy(src_folder):
                    raise ValueError(takes.BUSY)
                os.makedirs(os.path.dirname(dst_folder), exist_ok=True)
                shutil.copytree(src_folder, dst_folder, ignore=shutil.ignore_patterns(".latent_cache", ".proxies"))
                copied_dir = True
                manifest_path = os.path.join(dst_folder, store.MANIFEST)
                if os.path.isfile(manifest_path):
                    manifest = store.load_manifest(dst_folder)
                    manifest["name"] = new_seq
                    store.write_manifest(dst_folder, manifest)

            copied_tl = copy.deepcopy(source.get("timeline") or {})
            if isinstance(copied_tl.get("story"), dict):
                copied_tl["story"]["title"] = title
            elif "story" in copied_tl and title:
                copied_tl["story"] = {"title": title}

            source_meta = studio_db.meta_get(pid) or {}
            source_folder = (source_meta.get("folder") or "").strip() or studio_db.DEFAULT_FOLDER

            try:
                save_current(
                    new_id,
                    title=title,
                    sequence=new_seq,
                    timeline=copied_tl,
                    story_settings=copy.deepcopy(source.get("story_settings") or {}),
                    folder=source_folder,
                    _notify=False,
                )
            except Exception:
                if copied_dir and os.path.isdir(dst_folder):
                    shutil.rmtree(dst_folder, ignore_errors=True)
                raise
            created = load_current(new_id)
            break

    _notify_project_updated(
        new_id,
        revision=created["revision"],
        sequence=new_seq,
        title=created.get("title") or title,
    )
    return created


def export_json(project_id) -> dict:
    """Export lightweight JSON archive (metadata + story_settings + timeline + bible; zero media)."""
    pid = _validate_id(project_id, "project_id")
    with LOCK:
        current = load_current(pid)
        if current is None:
            raise ValueError(f"Project {pid!r} not found.")
        tl = copy.deepcopy(current.get("timeline") or {})
        bible = copy.deepcopy(tl.get("bible") or {})
        return {
            "format": "h3c-project-json",
            "version": 1,
            "exported": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
            "metadata": {
                "source_id": current["id"],
                "title": current.get("title") or "Untitled project",
                "sequence": current.get("sequence") or "timeline",
                "revision": current.get("revision", 0),
                "updated": current.get("updated", 0),
            },
            "story_settings": copy.deepcopy(current.get("story_settings") or {}),
            "timeline": tl,
            "bible": bible,
        }


def import_json(payload, *, folder: str | None = None) -> dict:
    """Import lightweight JSON archive into a new independent project_id."""
    if isinstance(payload, str):
        payload = json.loads(payload)
    if not isinstance(payload, dict):
        raise ValueError("Project import payload must be a JSON object.")
    if "timeline" not in payload and payload.get("format") != "h3c-project-json":
        raise ValueError("Project import payload is missing 'timeline'.")
    if folder is not None and not isinstance(folder, str):
        raise ValueError("Folder name must be text.")

    meta = payload.get("metadata") if isinstance(payload.get("metadata"), dict) else {}
    resolved_folder = studio_db.DEFAULT_FOLDER
    for candidate in (folder, payload.get("folder"), meta.get("folder")):
        if isinstance(candidate, str) and candidate.strip():
            resolved_folder = studio_db._normalize_folder_name(candidate, allow_empty=False)
            break

    title = _normalize_title(meta.get("title") or payload.get("title"), default="Imported project")
    raw_seq = meta.get("sequence") or payload.get("sequence") or "timeline"
    tl = _normalize_timeline(payload.get("timeline") or {})
    if isinstance(tl.get("story"), dict):
        tl["story"]["title"] = title
    elif "story" in tl and title:
        tl["story"] = {"title": title}
    bible = payload.get("bible")
    if isinstance(bible, dict) and bible and "bible" not in tl:
        tl["bible"] = copy.deepcopy(bible)
    story_settings = payload.get("story_settings")
    if story_settings is None:
        story_settings = {}
    if not isinstance(story_settings, dict):
        raise ValueError("Imported story_settings must be a JSON object.")

    with LOCK:
        used_sequences = _all_used_sequences()
        try:
            validated_seq = _validate_sequence(str(raw_seq))
        except ValueError:
            validated_seq = "timeline"
        if os.path.normcase(validated_seq) in used_sequences:
            seq = _unique_sequence_name(validated_seq, "import")
        else:
            seq = validated_seq
        new_id = uuid.uuid4().hex[:16]
        save_current(
            new_id,
            title=title,
            sequence=seq,
            timeline=tl,
            story_settings=story_settings,
            folder=resolved_folder,
        )
        studio_db.meta_upsert(new_id, origin="import")
        return load_current(new_id)


def check_export_archive(project_id) -> dict:
    """Fast preflight check verifying the project exists and its sequence is not busy rendering."""
    pid = _validate_id(project_id, "project_id")
    with LOCK:
        source = load_current(pid)
    if source is None:
        raise ValueError(f"Project {pid!r} not found.")
    seq = source.get("sequence") or "timeline"
    src_folder = store.sequence_dir(nodes.sequences_root(), seq)
    with nodes.sequence_read_lock(src_folder):
        if os.path.isdir(src_folder) and takes.busy(src_folder):
            raise ValueError(takes.BUSY)
    return {"ok": True, "project_id": pid, "sequence": seq}


def export_archive(
    project_id,
    output_path: str,
    *,
    include_archived_takes: bool = False,
    cancel_event=None,
) -> dict:
    """Export a self-contained `.h3c-archive.zip` with project state, sequence media, and external assets."""
    pid = _validate_id(project_id, "project_id")

    while True:
        with LOCK:
            source = load_current(pid)
        if source is None:
            raise ValueError(f"Project {pid!r} not found.")
        peek_seq = source.get("sequence") or "timeline"
        src_folder = store.sequence_dir(nodes.sequences_root(), peek_seq)

        with nodes.sequence_read_lock(src_folder):
            with LOCK:
                source = load_current(pid)
                if source is None:
                    raise ValueError(f"Project {pid!r} not found.")
                old_seq = source.get("sequence") or "timeline"
                if old_seq != peek_seq:
                    continue

                source_meta = studio_db.meta_get(pid) or {}
                source_folder = (source_meta.get("folder") or "").strip() or studio_db.DEFAULT_FOLDER
                payload = export_json(pid)
                payload.setdefault("metadata", {})["folder"] = source_folder

            if os.path.isdir(src_folder) and takes.busy(src_folder):
                raise ValueError(takes.BUSY)

            return project_archive.export_archive_to_path(
                payload,
                src_folder if os.path.isdir(src_folder) else None,
                output_path,
                folder_paths_mod=folder_paths,
                include_archived_takes=bool(include_archived_takes),
                project_folder=source_folder,
                cancel_event=cancel_event,
            )


def import_archive(archive_path: str, *, folder: str | None = None, cancel_event=None) -> dict:
    """Restore a self-contained `.h3c-archive.zip` into a new independent project_id and sequence folder."""
    seq_root = nodes.sequences_root()

    def _allocate_sequence(raw_seq: str) -> str:
        with LOCK:
            used_sequences = _all_used_sequences()
            try:
                validated_seq = _validate_sequence(str(raw_seq))
            except ValueError:
                validated_seq = "timeline"
            candidate = validated_seq
            if (
                os.path.normcase(candidate) in used_sequences
                or os.path.lexists(store.sequence_dir(seq_root, candidate))
            ):
                candidate = _unique_sequence_name(validated_seq, "import")
                while os.path.lexists(store.sequence_dir(seq_root, candidate)):
                    candidate = _unique_sequence_name(candidate, "import")
            os.makedirs(store.sequence_dir(seq_root, candidate), exist_ok=False)
            return candidate

    def _save_restored(
        new_id: str,
        *,
        title: str,
        sequence: str,
        timeline: dict,
        story_settings: dict,
        folder: str,
    ) -> dict:
        with LOCK:
            save_current(
                new_id,
                title=title,
                sequence=sequence,
                timeline=timeline,
                story_settings=story_settings,
                folder=folder,
                _notify=False,
            )
            studio_db.meta_upsert(new_id, origin="import")
            return load_current(new_id)

    def _rollback_restored(pid: str) -> None:
        with LOCK:
            with studio_db.transaction() as db:
                db.execute("DELETE FROM projects WHERE id = ?", (pid,))
                db.execute("DELETE FROM library_meta WHERE project_key = ?", (pid,))
                db.execute(
                    "DELETE FROM project_take_refs WHERE owner_kind = 'project' AND owner_id = ?",
                    (pid,),
                )
                studio_db.fts_delete_in_tx(db, pid)

    result = project_archive.import_archive_from_path(
        archive_path,
        sequences_root=seq_root,
        folder_paths_mod=folder_paths,
        allocate_sequence=_allocate_sequence,
        save_project=_save_restored,
        rollback_project=_rollback_restored,
        folder=folder,
        default_folder=studio_db.DEFAULT_FOLDER,
        normalize_folder=lambda v: studio_db._normalize_folder_name(v, allow_empty=False),
        normalize_title=lambda v, default: _normalize_title(v, default=default),
        normalize_timeline=_normalize_timeline,
        cancel_event=cancel_event,
    )

    created = result["project"]
    _notify_project_updated(
        created["id"],
        revision=created["revision"],
        sequence=created["sequence"],
        title=created.get("title") or "Imported project",
    )
    return result


# ---------------------------------------------------------------------------
# Legacy h3c_state & Phase-1 kv_state extraction + auto-migration
# ---------------------------------------------------------------------------

def _legacy_key(kind: str, graph: str, node: str) -> str:
    return hashlib.sha256(json.dumps([kind, graph, node]).encode()).hexdigest()


def _legacy_widget_values(node: dict) -> dict:
    found = {}
    named = node.get("widgets_values_named")
    if isinstance(named, dict):
        found.update(named)
    ports = [port for port in node.get("inputs", []) if isinstance(port, dict) and port.get("widget")]
    values = node.get("widgets_values") if isinstance(node.get("widgets_values"), list) else []
    for index, port in enumerate(ports):
        wname = port.get("widget", {}).get("name")
        if wname and index < len(values) and wname not in found:
            found[wname] = values[index]
    return found


def _legacy_overlay(workflow: dict, fields: dict) -> dict:
    if not fields:
        return workflow
    wf = copy.deepcopy(workflow)
    for node in wf.get("nodes", []):
        if not isinstance(node, dict) or node.get("type") not in ("H3C_Story", "H3C_Timeline"):
            continue
        ports = [port for port in node.get("inputs", []) if isinstance(port, dict) and port.get("widget")]
        values = node.get("widgets_values") if isinstance(node.get("widgets_values"), list) else []
        for index, port in enumerate(ports):
            wname = port.get("widget", {}).get("name")
            key = f"{node.get('id')}/{node.get('type')}/{wname}"
            if key in fields and index < len(values):
                values[index] = fields[key]
                if isinstance(node.get("widgets_values_named"), dict):
                    node["widgets_values_named"][wname] = fields[key]
    return wf


_LEGACY_REVISION_TAG_RE = re.compile(r"(?:\s*[·•]\s*r\d+)+$", re.IGNORECASE)


def _legacy_story_group_keys(title: str) -> list[str]:
    raw = str(title or "").strip()
    if not raw:
        return []
    basic = re.sub(r"\s+", " ", raw).lower()
    keys = [basic]
    norm = " ".join(unicodedata.normalize("NFKC", raw).split())
    stripped = (_LEGACY_REVISION_TAG_RE.sub("", norm).strip() or norm).lower()
    if stripped not in keys:
        keys.append(stripped)
    return keys


def _extract_legacy_project_fields(
    value: dict,
    *,
    overlay_fields: dict | None = None,
    timeline_node_id: str = "",
) -> tuple[str, str, dict, dict, dict | None]:
    """Extract (title, sequence, timeline, story_settings, workflow) from an h3-library value dict."""
    workflow = value.get("workflow") if isinstance(value.get("workflow"), dict) else None
    graph = value.get("graph")
    if workflow and overlay_fields and not value.get("checkpoint_name"):
        workflow = _legacy_overlay(workflow, overlay_fields)

    story_id = str(value.get("story") or "")
    story_widgets, tl_widgets = {}, {}
    if workflow and isinstance(workflow.get("nodes"), list):
        story_node = next(
            (n for n in workflow["nodes"] if isinstance(n, dict) and n.get("type") == "H3C_Story" and str(n.get("id")) == story_id),
            None,
        ) or next((n for n in workflow["nodes"] if isinstance(n, dict) and n.get("type") == "H3C_Story"), None)
        if story_node:
            story_widgets = _legacy_widget_values(story_node)

        story_state_raw = story_widgets.get("state")
        try:
            story_state = json.loads(story_state_raw) if isinstance(story_state_raw, str) else (story_state_raw or {})
        except ValueError:
            story_state = {}
        if not isinstance(story_state, dict):
            story_state = {}

        tl_id = str(story_state.get("timeline") or timeline_node_id or "")
        tl_node = next(
            (n for n in workflow["nodes"] if isinstance(n, dict) and n.get("type") == "H3C_Timeline" and str(n.get("id")) == tl_id),
            None,
        ) or next((n for n in workflow["nodes"] if isinstance(n, dict) and n.get("type") == "H3C_Timeline"), None)
        if tl_node:
            tl_widgets = _legacy_widget_values(tl_node)
    else:
        story_state = {}

    raw_tl = tl_widgets.get("timeline") or value.get("timeline") or {}
    try:
        timeline = _normalize_timeline(raw_tl)
    except ValueError:
        timeline = {}

    raw_seq = value.get("sequence") or tl_widgets.get("name") or "timeline"
    try:
        sequence = store.validate_name(str(raw_seq))
    except ValueError:
        sequence = "timeline"

    job_result = ((value.get("job") or {}).get("view") or {}).get("result") or {}
    tl_story_title = (
        (timeline.get("story") or {}).get("title")
        if isinstance(timeline.get("story"), dict)
        else None
    )
    title = _normalize_title(
        story_state.get("title")
        or (job_result.get("title") if isinstance(job_result, dict) else None)
        or value.get("title")
        or tl_story_title
        or sequence,
        default="Untitled project",
    )

    # Preserve Story metadata inside timeline["story"] without clobbering existing keys.
    story_block = dict(timeline["story"]) if isinstance(timeline.get("story"), dict) else {}
    if title and not story_block.get("title"):
        story_block["title"] = title
    idea = story_widgets.get("idea")
    if isinstance(idea, str) and idea.strip() and not story_block.get("premise"):
        story_block["premise"] = idea
    guide = story_widgets.get("guide")
    if isinstance(guide, str) and guide.strip() and not story_block.get("rules"):
        story_block["rules"] = guide
    template = story_widgets.get("template")
    if isinstance(template, str) and template.strip() and not story_block.get("template"):
        story_block["template"] = template
    raw_idea_images = story_widgets.get("idea_images")
    parsed_idea_images = None
    if isinstance(raw_idea_images, list):
        parsed_idea_images = raw_idea_images
    elif isinstance(raw_idea_images, str) and raw_idea_images.strip():
        try:
            decoded_images = json.loads(raw_idea_images)
            if isinstance(decoded_images, list):
                parsed_idea_images = decoded_images
        except ValueError:
            parsed_idea_images = None
    if parsed_idea_images and not story_block.get("idea_images"):
        story_block["idea_images"] = copy.deepcopy(parsed_idea_images)
    sheet = story_state.get("sheet")
    if isinstance(sheet, str) and sheet.strip() and not story_block.get("continuity_notes"):
        story_block["continuity_notes"] = sheet
    if story_block:
        timeline["story"] = story_block

    # Carry per-box beat from story_state["outline"] into matching timeline["boxes"] when box lacks beat.
    outline = story_state.get("outline")
    boxes = timeline.get("boxes")
    if isinstance(outline, list) and isinstance(boxes, list):
        beats_by_id: dict[str, str] = {}
        for item in outline:
            if not isinstance(item, dict):
                continue
            bid = item.get("box") or item.get("id")
            beat = item.get("beat")
            if isinstance(bid, str) and bid and isinstance(beat, str) and beat.strip():
                beats_by_id[bid] = beat
        if beats_by_id:
            for box_item in boxes:
                if not isinstance(box_item, dict):
                    continue
                bid = box_item.get("id")
                if isinstance(bid, str) and bid in beats_by_id and not box_item.get("beat"):
                    box_item["beat"] = beats_by_id[bid]

    story_settings = {}
    for field in ("idea", "guide", "idea_images", "template", "base_url", "model", "descriptions"):
        if field in story_widgets and story_widgets[field] not in (None, ""):
            story_settings[field] = story_widgets[field]
    if graph:
        story_settings["legacy_graph"] = str(graph)

    return title, sequence, timeline, story_settings, workflow


def _extract_legacy_project(value: dict, legacy_dir: str) -> tuple[str, str, dict, dict, dict | None]:
    """Extract (title, sequence, timeline, story_settings, workflow) from an on-disk h3c_state record."""
    overlay_fields = None
    graph = value.get("graph")
    if graph and not value.get("checkpoint_name"):
        overlay_path = os.path.join(legacy_dir, _legacy_key("workflow", str(graph), "workflow") + ".json")
        overlay_doc = read_json(overlay_path)
        if isinstance(overlay_doc, dict) and isinstance(overlay_doc.get("value"), dict):
            overlay_fields = overlay_doc["value"]
    return _extract_legacy_project_fields(value, overlay_fields=overlay_fields)


def _insert_migrated_project_in_tx(
    db,
    *,
    pid: str,
    title: str,
    sequence: str,
    revision: int,
    timeline: dict,
    story_settings: dict,
    workflow_snapshot: dict | None,
    created: float,
    updated: float,
    default_origin: str = "studio",
    force_archived: bool | None = None,
    default_custom_title: str = "",
) -> bool:
    tl_json = _encode_json(timeline)
    ss_json = _encode_json(story_settings)
    box_count, duration_s = _project_metrics(timeline)
    checkpoint_name = (
        str(story_settings.get("legacy_checkpoint_name") or "")
        if isinstance(story_settings, dict)
        else ""
    )
    disk_sig = _compute_disk_sig(pid, title, sequence, revision, tl_json, ss_json)
    snap_json = _encode_json(workflow_snapshot) if isinstance(workflow_snapshot, dict) else None
    cur = db.execute(
        """
        INSERT OR IGNORE INTO projects
            (id, title, sequence, revision, disk_sig, box_count, duration_s, checkpoint_name,
             timeline_json, story_settings_json, workflow_snapshot_json, created, updated)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            pid,
            title,
            sequence,
            revision,
            disk_sig,
            box_count,
            duration_s,
            checkpoint_name,
            tl_json,
            ss_json,
            snap_json,
            created,
            updated,
        ),
    )
    if cur.rowcount == 0:
        return False
    _sync_take_refs_in_tx(
        db,
        owner_kind="project",
        owner_id=pid,
        sequence=sequence,
        timeline=timeline,
    )
    _upsert_meta_and_fts_in_tx(
        db,
        project_id=pid,
        title=title,
        sequence=sequence,
        timeline=timeline,
        story_settings=story_settings,
        updated=updated,
        created=created,
        default_origin=default_origin,
        force_archived=force_archived,
        default_custom_title=default_custom_title,
    )
    return True


def migrate_h3c_projects_if_needed(path: str | None = None) -> int:
    """One-time, non-destructive, atomic migration into RC SQLite tables (`h3c_projects_migrated_v1`).

    Imports inside ONE transaction:
      1. Existing disk `_ai_settings.json` and `_image_descriptions.json` -> `studio_settings`.
      2. Existing disk `h3c_projects/<pid>/{current.json,workflow_snapshot.json,checkpoints/*.json}`
         -> `projects`, `project_checkpoints`, `project_take_refs`, `library_meta`, `projects_fts`.
      3. Phase-1 (`main`) stories stored in `kv_state` (`kind='library'` overlaid with matching
         `kind='workflow'`, skipping graphs with a `deleted` tombstone) -> `projects` using their
         exact 64-hex `key_hash` as `projects.id` so all Phase-1 `library_meta` rows carry over
         seamlessly. Legacy checkpoints in `kv_state` import as `project_checkpoints` on their
         parent project when resolvable (or tagged `origin='legacy', archived=1` otherwise).
    """
    target = path or studio_db.db_path()
    real_path = studio_db._canonical_path(target)
    root = os.path.dirname(os.path.abspath(target))

    with studio_db._lock_for(real_path):
        with studio_db._schema_transaction(target, real_path) as db:
            flag = db.execute(
                "SELECT value FROM studio_meta WHERE key = 'h3c_projects_migrated_v1'"
            ).fetchone()
            if flag is not None and flag["value"] == "1":
                return 0

            imported = 0

            # 1) Migrate _ai_settings.json & _image_descriptions.json from projects_root()
            for filename, setting_key in (
                (_AI_SETTINGS_FILE, "ai_settings"),
                (_IMAGE_DESCRIPTIONS_FILE, "image_descriptions"),
            ):
                fpath = os.path.join(root, filename)
                if os.path.isfile(fpath):
                    try:
                        raw = read_json(fpath)
                        if isinstance(raw, dict):
                            encoded = _encode_json(raw)
                            mtime = os.path.getmtime(fpath)
                            db.execute(
                                """
                                INSERT OR IGNORE INTO studio_settings (key, value_json, updated)
                                VALUES (?, ?, ?)
                                """,
                                (setting_key, encoded, mtime),
                            )
                    except (OSError, ValueError, TypeError):
                        pass

            # 2) Migrate disk h3c_projects/<pid>/{current.json,workflow_snapshot.json,checkpoints/*.json}
            try:
                root_is_dir = os.path.isdir(root)
            except OSError:
                return 0
            if root_is_dir:
                try:
                    entries = sorted(os.scandir(root), key=lambda e: e.name)
                except OSError:
                    return 0
                for entry in entries:
                    if not entry.is_dir() or entry.name.startswith(("_", ".")):
                        continue
                    try:
                        dir_pid = _validate_id(entry.name, "project_id")
                    except ValueError:
                        continue

                    current_path = os.path.join(entry.path, _CURRENT_FILE)
                    snap_path = os.path.join(entry.path, _SNAPSHOT_FILE)

                    current_data = None
                    if os.path.isfile(current_path):
                        try:
                            parsed = read_json(current_path)
                            if isinstance(parsed, dict):
                                current_data = parsed
                        except (OSError, ValueError, TypeError):
                            current_data = None

                    snap_data = None
                    if os.path.isfile(snap_path):
                        try:
                            parsed = read_json(snap_path)
                            if isinstance(parsed, dict):
                                snap_data = parsed
                        except (OSError, ValueError, TypeError):
                            snap_data = None

                    pid = dir_pid
                    if current_data is not None:
                        try:
                            pid = _validate_id(current_data.get("id") or dir_pid, "project_id")
                        except ValueError:
                            pid = dir_pid
                        try:
                            title = _normalize_title(current_data.get("title"), default="Untitled project")
                        except ValueError:
                            title = "Untitled project"
                        try:
                            seq = store.validate_name(str(current_data.get("sequence") or "timeline"))
                        except ValueError:
                            seq = "timeline"
                        try:
                            tl = _normalize_timeline(current_data.get("timeline"))
                        except ValueError:
                            tl = {}
                        ss = (
                            copy.deepcopy(current_data.get("story_settings"))
                            if isinstance(current_data.get("story_settings"), dict)
                            else {}
                        )
                        raw_rev = current_data.get("revision")
                        rev = raw_rev if (type(raw_rev) is int and raw_rev > 0) else 1
                        try:
                            mtime = os.path.getmtime(current_path)
                        except OSError:
                            mtime = time.time()
                        updated = (
                            float(current_data["updated"])
                            if isinstance(current_data.get("updated"), (int, float))
                            else mtime
                        )
                        created = (
                            float(current_data["created"])
                            if isinstance(current_data.get("created"), (int, float))
                            else updated
                        )
                        if _insert_migrated_project_in_tx(
                            db,
                            pid=pid,
                            title=title,
                            sequence=seq,
                            revision=rev,
                            timeline=tl,
                            story_settings=ss,
                            workflow_snapshot=snap_data,
                            created=created,
                            updated=updated,
                        ):
                            imported += 1
                    elif snap_data is not None:
                        try:
                            mtime = os.path.getmtime(snap_path)
                        except OSError:
                            mtime = time.time()
                        db.execute(
                            """
                            INSERT OR IGNORE INTO projects
                                (id, title, sequence, revision, disk_sig, box_count, duration_s,
                                 timeline_json, story_settings_json, workflow_snapshot_json, created, updated)
                            VALUES (?, '', '', 0, '', 0, 0.0, '{}', '{}', ?, ?, ?)
                            """,
                            (pid, _encode_json(snap_data), mtime, mtime),
                        )

                    # Migrate checkpoints/*.json under this project directory
                    cp_dir = os.path.join(entry.path, _CHECKPOINTS_DIR)
                    if os.path.isdir(cp_dir):
                        for cp_name in sorted(os.listdir(cp_dir)):
                            if not cp_name.endswith(".json"):
                                continue
                            cp_path = os.path.join(cp_dir, cp_name)
                            if not os.path.isfile(cp_path):
                                continue
                            try:
                                cp = read_json(cp_path)
                            except (OSError, ValueError, TypeError):
                                continue
                            if not isinstance(cp, dict) or not cp.get("id"):
                                continue
                            try:
                                cid = _validate_id(str(cp["id"]), "checkpoint_id")
                            except ValueError:
                                continue
                            try:
                                cp_seq = store.validate_name(str(cp.get("sequence") or "timeline"))
                            except ValueError:
                                cp_seq = "timeline"
                            try:
                                cp_tl = _normalize_timeline(cp.get("timeline"))
                            except ValueError:
                                cp_tl = {}
                            if "active_takes" in cp and cp["active_takes"] is None:
                                active_takes = None
                            elif isinstance(cp.get("active_takes"), dict):
                                active_takes = cp["active_takes"]
                            else:
                                active_takes = {}
                            try:
                                cp_mtime = os.path.getmtime(cp_path)
                            except OSError:
                                cp_mtime = time.time()
                            cp_created = _parse_checkpoint_ts(cp.get("created"), cp_mtime)
                            cp_label = str(cp.get("name") or "Checkpoint").strip()[:_MAX_TITLE] or "Checkpoint"
                            db.execute(
                                """
                                INSERT OR IGNORE INTO projects
                                    (id, title, sequence, revision, disk_sig, box_count, duration_s,
                                     timeline_json, story_settings_json, workflow_snapshot_json, created, updated)
                                VALUES (?, '', ?, 0, '', 0, 0.0, '{}', '{}', NULL, ?, ?)
                                """,
                                (pid, cp_seq, cp_created, cp_created),
                            )
                            cur = db.execute(
                                """
                                INSERT OR IGNORE INTO project_checkpoints
                                    (id, project_id, name, sequence, box_count, timeline_json, active_takes_json, created)
                                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                                """,
                                (
                                    cid,
                                    pid,
                                    cp_label,
                                    cp_seq,
                                    _timeline_box_count(cp_tl),
                                    _encode_json(cp_tl),
                                    _encode_json(active_takes),
                                    cp_created,
                                ),
                            )
                            if cur.rowcount > 0:
                                _sync_take_refs_in_tx(
                                    db,
                                    owner_kind="checkpoint",
                                    owner_id=cid,
                                    sequence=cp_seq,
                                    timeline=cp_tl,
                                    active_takes=active_takes,
                                )

            # 3b) Migrate legacy image-descriptions cache from kv_state if studio_settings has none yet
            if (
                db.execute(
                    "SELECT 1 FROM studio_settings WHERE key = 'image_descriptions'"
                ).fetchone()
                is None
            ):
                img_desc_hash = studio_db.key_hash("workflow", "image-descriptions", "cache")
                img_row = db.execute(
                    "SELECT revision, value_json, updated FROM kv_state WHERE key_hash = ?",
                    (img_desc_hash,),
                ).fetchone()
                if img_row is not None:
                    try:
                        parsed_desc = json.loads(img_row["value_json"])
                        if isinstance(parsed_desc, dict):
                            desc_payload = {
                                "version": 1,
                                "revision": int(img_row["revision"]) if int(img_row["revision"]) > 0 else 1,
                                "items": parsed_desc,
                            }
                            db.execute(
                                """
                                INSERT OR IGNORE INTO studio_settings (key, value_json, updated)
                                VALUES ('image_descriptions', ?, ?)
                                """,
                                (_encode_json(desc_payload), float(img_row["updated"] or time.time())),
                            )
                    except (ValueError, TypeError):
                        pass

            # 3c) Collect existing projects & legacy_source_id values (e.g. imported in Step 2) to avoid duplicates
            existing_legacy_sources: set[str] = set()
            parent_by_sequence: dict[str, str] = {}
            parent_by_graph: dict[str, str] = {}
            parent_sequence_by_pid: dict[str, str] = {}
            for existing_p in db.execute(
                "SELECT id, sequence, story_settings_json FROM projects WHERE revision > 0"
            ).fetchall():
                existing_legacy_sources.add(existing_p["id"])
                if existing_p["sequence"]:
                    seq_norm = os.path.normcase(existing_p["sequence"])
                    parent_by_sequence.setdefault(seq_norm, existing_p["id"])
                    parent_sequence_by_pid[existing_p["id"]] = seq_norm
                try:
                    ess = json.loads(existing_p["story_settings_json"] or "{}")
                    if isinstance(ess, dict):
                        if ess.get("legacy_source_id"):
                            existing_legacy_sources.add(str(ess["legacy_source_id"]))
                        if ess.get("legacy_graph"):
                            parent_by_graph.setdefault(str(ess["legacy_graph"]), existing_p["id"])
                except ValueError:
                    pass

            # 3a) Read legacy story_names aliases from kv_state (kind='names')
            story_names_map: dict[str, str] = {}
            for name_row in db.execute(
                "SELECT value_json FROM kv_state WHERE kind = 'names'"
            ).fetchall():
                try:
                    nval = json.loads(name_row["value_json"])
                except ValueError:
                    continue
                if (
                    isinstance(nval, dict)
                    and nval.get("format") == "h3-names"
                    and isinstance(nval.get("names"), dict)
                ):
                    for gkey, alias_val in nval["names"].items():
                        if isinstance(gkey, str) and isinstance(alias_val, str) and alias_val.strip():
                            story_names_map[gkey] = " ".join(alias_val.split())[:_MAX_TITLE]

            # 3) Migrate Phase-1 (main) stories from kv_state (kind='library')
            kv_rows = db.execute(
                """
                SELECT key_hash, graph, revision, value_json, updated
                FROM kv_state
                WHERE kind = 'library'
                ORDER BY updated DESC, key_hash ASC
                """
            ).fetchall()

            if kv_rows:
                regular_entries: list[tuple[str, dict, float, int]] = []
                checkpoint_entries: list[tuple[str, dict, float, int]] = []

                for row in kv_rows:
                    if row["key_hash"] in existing_legacy_sources:
                        continue
                    try:
                        val = json.loads(row["value_json"])
                    except ValueError:
                        continue
                    if not isinstance(val, dict) or val.get("format") != "h3-library":
                        continue
                    graph = val.get("graph") or row["graph"]
                    if isinstance(graph, str) and graph:
                        del_hash = studio_db.key_hash("deleted", graph, "library")
                        if (
                            db.execute("SELECT 1 FROM kv_state WHERE key_hash = ?", (del_hash,)).fetchone()
                            is not None
                        ):
                            continue
                    ts = (
                        float(val["updated"])
                        if isinstance(val.get("updated"), (int, float))
                        else float(row["updated"])
                    )
                    rev = int(row["revision"]) if int(row["revision"]) > 0 else 1
                    if val.get("checkpoint_name"):
                        checkpoint_entries.append((row["key_hash"], val, ts, rev))
                    else:
                        regular_entries.append((row["key_hash"], val, ts, rev))

                for key_hash, val, ts, rev in regular_entries:
                    graph = str(val.get("graph") or "")
                    overlay_fields = None
                    if graph:
                        wf_hash = studio_db.key_hash("workflow", graph, "workflow")
                        wf_row = db.execute(
                            "SELECT value_json FROM kv_state WHERE key_hash = ?", (wf_hash,)
                        ).fetchone()
                        if wf_row is not None:
                            try:
                                parsed_ov = json.loads(wf_row["value_json"])
                                if isinstance(parsed_ov, dict):
                                    overlay_fields = parsed_ov
                            except ValueError:
                                overlay_fields = None
                    try:
                        title, sequence, timeline, story_settings, workflow = _extract_legacy_project_fields(
                            val, overlay_fields=overlay_fields
                        )
                    except (ValueError, TypeError, KeyError):
                        continue

                    # Apply story_names alias when library_meta has no custom_title yet.
                    default_custom_title = ""
                    if story_names_map:
                        alias = ""
                        for gkey in _legacy_story_group_keys(title):
                            if gkey in story_names_map:
                                alias = story_names_map[gkey]
                                break
                        if alias:
                            existing_meta_row = db.execute(
                                "SELECT custom_title FROM library_meta WHERE project_key = ?",
                                (key_hash,),
                            ).fetchone()
                            existing_custom = (
                                (existing_meta_row["custom_title"] or "").strip()
                                if existing_meta_row is not None
                                else ""
                            )
                            if not existing_custom:
                                default_custom_title = alias
                                title = _normalize_title(alias, default=title)
                                story_block = (
                                    dict(timeline["story"])
                                    if isinstance(timeline.get("story"), dict)
                                    else {}
                                )
                                story_block["title"] = title
                                timeline["story"] = story_block

                    story_settings["legacy_source_id"] = key_hash
                    snap = (
                        {
                            "version": 1,
                            "id": key_hash,
                            "revision": 1,
                            "updated": ts,
                            "workflow_ui": workflow,
                            "workflow_api": None,
                        }
                        if isinstance(workflow, dict)
                        else None
                    )
                    if _insert_migrated_project_in_tx(
                        db,
                        pid=key_hash,
                        title=title,
                        sequence=sequence,
                        revision=rev,
                        timeline=timeline,
                        story_settings=story_settings,
                        workflow_snapshot=snap,
                        created=ts,
                        updated=ts,
                        default_origin="studio",
                        default_custom_title=default_custom_title,
                    ):
                        imported += 1
                        existing_legacy_sources.add(key_hash)
                    seq_norm = os.path.normcase(sequence)
                    parent_by_sequence.setdefault(seq_norm, key_hash)
                    parent_sequence_by_pid[key_hash] = seq_norm
                    if graph:
                        parent_by_graph[graph] = key_hash

                # 3d) Migrate legacy checkpoints (preserving v1.8 standalone checkpoints & existing library_meta)
                for key_hash, val, ts, rev in checkpoint_entries:
                    try:
                        title, sequence, timeline, story_settings, workflow = _extract_legacy_project_fields(val)
                    except (ValueError, TypeError, KeyError):
                        continue
                    cp_name = str(val.get("checkpoint_name") or title).strip()[:_MAX_TITLE] or "Checkpoint"
                    parent_graph = str(val.get("source_graph") or val.get("parent_graph") or "")
                    parent_pid = (
                        parent_by_graph.get(parent_graph)
                        or parent_by_sequence.get(os.path.normcase(sequence))
                    )
                    has_existing_meta = (
                        db.execute(
                            "SELECT 1 FROM library_meta WHERE project_key = ?", (key_hash,)
                        ).fetchone()
                        is not None
                    )
                    parent_seq_norm = parent_sequence_by_pid.get(parent_pid, "") if parent_pid is not None else ""
                    shares_parent_sequence = bool(
                        parent_pid is not None
                        and parent_seq_norm
                        and parent_seq_norm == os.path.normcase(sequence)
                    )
                    if shares_parent_sequence and not has_existing_meta:
                        cid = f"cp_legacy_{key_hash[:24]}"
                        cur = db.execute(
                            """
                            INSERT OR IGNORE INTO project_checkpoints
                                (id, project_id, name, sequence, box_count, timeline_json, active_takes_json, created)
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            (
                                cid,
                                parent_pid,
                                cp_name,
                                sequence,
                                _timeline_box_count(timeline),
                                _encode_json(timeline),
                                "null",
                                ts,
                            ),
                        )
                        if cur.rowcount > 0:
                            _sync_take_refs_in_tx(
                                db,
                                owner_kind="checkpoint",
                                owner_id=cid,
                                sequence=sequence,
                                timeline=timeline,
                            )
                    else:
                        story_settings["legacy_checkpoint_name"] = cp_name
                        story_settings["legacy_source_id"] = key_hash
                        snap = (
                            {
                                "version": 1,
                                "id": key_hash,
                                "revision": 1,
                                "updated": ts,
                                "workflow_ui": workflow,
                                "workflow_api": None,
                            }
                            if isinstance(workflow, dict)
                            else None
                        )
                        cp_title = (
                            _normalize_title(f"{title} ({cp_name})"[:_MAX_TITLE], default=title)
                            if cp_name != title
                            else title
                        )
                        force_archived = True if (not has_existing_meta and parent_pid is None) else None
                        if _insert_migrated_project_in_tx(
                            db,
                            pid=key_hash,
                            title=cp_title,
                            sequence=sequence,
                            revision=rev,
                            timeline=timeline,
                            story_settings=story_settings,
                            workflow_snapshot=snap,
                            created=ts,
                            updated=ts,
                            default_origin="legacy",
                            force_archived=force_archived,
                        ):
                            imported += 1
                            existing_legacy_sources.add(key_hash)

            # 3e) Migrate agent_projects (merge workflow_api into matching library project or insert standalone)
            agent_rows = db.execute(
                """
                SELECT graph_hash, graph, value_json, updated
                FROM agent_projects
                ORDER BY updated DESC, graph_hash ASC
                """
            ).fetchall()

            for arow in agent_rows:
                try:
                    agent_val = json.loads(arow["value_json"])
                except ValueError:
                    continue
                if not isinstance(agent_val, dict):
                    continue
                target_info = agent_val.get("target") if isinstance(agent_val.get("target"), dict) else {}
                graph = str(target_info.get("graph") or arow["graph"] or "")
                timeline_node_id = str(target_info.get("timeline_node") or "")
                story_node_id = str(target_info.get("story_node") or "")
                agent_ui = agent_val.get("workflow_ui") if isinstance(agent_val.get("workflow_ui"), dict) else None
                agent_api = agent_val.get("workflow_api") if isinstance(agent_val.get("workflow_api"), dict) else None
                agent_ts = float(arow["updated"] or time.time())
                agent_rev = (
                    int(agent_val["revision"])
                    if isinstance(agent_val.get("revision"), int) and agent_val["revision"] > 0
                    else 1
                )

                matched_row = None
                if graph and len(graph) <= 256:
                    try:
                        lib_hash = studio_db.key_hash("library", graph, "library")
                        matched_row = db.execute(
                            "SELECT id, workflow_snapshot_json FROM projects WHERE id = ? AND revision > 0",
                            (lib_hash,),
                        ).fetchone()
                    except ValueError:
                        matched_row = None
                if matched_row is None and graph and graph in parent_by_graph:
                    matched_row = db.execute(
                        "SELECT id, workflow_snapshot_json FROM projects WHERE id = ? AND revision > 0",
                        (parent_by_graph[graph],),
                    ).fetchone()
                if matched_row is None:
                    matched_row = db.execute(
                        "SELECT id, workflow_snapshot_json FROM projects WHERE id = ? AND revision > 0",
                        (arow["graph_hash"],),
                    ).fetchone()

                if matched_row is not None:
                    matched_pid = matched_row["id"]
                    existing_snap = None
                    if matched_row["workflow_snapshot_json"]:
                        try:
                            parsed_snap = json.loads(matched_row["workflow_snapshot_json"])
                            if isinstance(parsed_snap, dict):
                                existing_snap = parsed_snap
                        except ValueError:
                            existing_snap = None

                    if existing_snap is None:
                        if agent_ui is None and agent_api is None:
                            continue
                        merged_snap = {
                            "version": 1,
                            "id": matched_pid,
                            "revision": agent_rev,
                            "updated": agent_ts,
                            "workflow_ui": agent_ui,
                            "workflow_api": agent_api,
                        }
                        if timeline_node_id:
                            merged_snap["timeline_node"] = timeline_node_id
                        if isinstance(agent_val.get("document_extra"), dict):
                            merged_snap["document_extra"] = agent_val["document_extra"]
                        if isinstance(agent_val.get("execution_error"), str) and agent_val["execution_error"]:
                            merged_snap["execution_error"] = agent_val["execution_error"]
                        db.execute(
                            "UPDATE projects SET workflow_snapshot_json = ? WHERE id = ?",
                            (_encode_json(merged_snap), matched_pid),
                        )
                    else:
                        changed = False
                        if not isinstance(existing_snap.get("workflow_api"), dict) and agent_api is not None:
                            existing_snap["workflow_api"] = agent_api
                            if agent_ui is not None:
                                existing_snap["workflow_ui"] = agent_ui
                            changed = True
                        elif not isinstance(existing_snap.get("workflow_ui"), dict) and agent_ui is not None:
                            existing_snap["workflow_ui"] = agent_ui
                            changed = True
                        if timeline_node_id and not existing_snap.get("timeline_node"):
                            existing_snap["timeline_node"] = timeline_node_id
                            changed = True
                        if (
                            isinstance(agent_val.get("document_extra"), dict)
                            and not existing_snap.get("document_extra")
                        ):
                            existing_snap["document_extra"] = agent_val["document_extra"]
                            changed = True
                        if (
                            isinstance(agent_val.get("execution_error"), str)
                            and agent_val["execution_error"]
                            and not existing_snap.get("execution_error")
                        ):
                            existing_snap["execution_error"] = agent_val["execution_error"]
                            changed = True
                        if changed:
                            db.execute(
                                "UPDATE projects SET workflow_snapshot_json = ? WHERE id = ?",
                                (_encode_json(existing_snap), matched_pid),
                            )
                else:
                    if graph and len(graph) <= 256:
                        try:
                            del_hash = studio_db.key_hash("deleted", graph, "library")
                            if (
                                db.execute(
                                    "SELECT 1 FROM kv_state WHERE key_hash = ?", (del_hash,)
                                ).fetchone()
                                is not None
                            ):
                                continue
                        except ValueError:
                            pass
                    try:
                        pid = _validate_id(str(arow["graph_hash"]), "project_id")
                    except ValueError:
                        continue
                    if pid in existing_legacy_sources:
                        continue
                    seed_val: dict = {
                        "graph": graph,
                        "story": story_node_id,
                        "workflow": agent_ui,
                    }
                    if agent_ui is None and isinstance(agent_api, dict):
                        api_node = (
                            agent_api.get(timeline_node_id)
                            if timeline_node_id
                            else next(
                                (
                                    n
                                    for n in agent_api.values()
                                    if isinstance(n, dict) and n.get("class_type") == "H3C_Timeline"
                                ),
                                None,
                            )
                        )
                        if isinstance(api_node, dict) and isinstance(api_node.get("inputs"), dict):
                            api_inputs = api_node["inputs"]
                            if isinstance(api_inputs.get("name"), str) and api_inputs["name"]:
                                seed_val["sequence"] = api_inputs["name"]
                            if "timeline" in api_inputs:
                                seed_val["timeline"] = api_inputs["timeline"]
                    try:
                        title, sequence, timeline, story_settings, _ = _extract_legacy_project_fields(
                            seed_val, timeline_node_id=timeline_node_id
                        )
                    except (ValueError, TypeError, KeyError):
                        continue
                    story_settings["legacy_source_id"] = pid
                    snap = (
                        {
                            "version": 1,
                            "id": pid,
                            "revision": agent_rev,
                            "updated": agent_ts,
                            "workflow_ui": agent_ui,
                            "workflow_api": agent_api,
                        }
                        if (agent_ui is not None or agent_api is not None)
                        else None
                    )
                    if snap is not None:
                        if timeline_node_id:
                            snap["timeline_node"] = timeline_node_id
                        if isinstance(agent_val.get("document_extra"), dict):
                            snap["document_extra"] = agent_val["document_extra"]
                        if isinstance(agent_val.get("execution_error"), str) and agent_val["execution_error"]:
                            snap["execution_error"] = agent_val["execution_error"]
                    if _insert_migrated_project_in_tx(
                        db,
                        pid=pid,
                        title=title,
                        sequence=sequence,
                        revision=1,
                        timeline=timeline,
                        story_settings=story_settings,
                        workflow_snapshot=snap,
                        created=agent_ts,
                        updated=agent_ts,
                        default_origin="agent",
                    ):
                        imported += 1
                        existing_legacy_sources.add(pid)

            db.execute(
                "INSERT OR REPLACE INTO studio_meta (key, value) VALUES ('h3c_projects_migrated_v1', '1')"
            )
            return imported


def import_legacy_h3c_state() -> list[dict]:
    """Read-only best-effort migration of legacy h3-library entries from user/__system/h3c_state/.

    Deduplicates by `content_hash` and imports legacy checkpoints as `project_checkpoints` on their
    parent project when resolvable (or tagged `origin='legacy', archived=1` otherwise).
    """
    with LOCK:
        legacy_dir = folder_paths.get_system_user_directory("h3c_state")
        if not os.path.isdir(legacy_dir):
            return []

        regular_entries: list[tuple[str, dict, float]] = []
        checkpoint_entries: list[tuple[str, dict, float]] = []
        for path in sorted(Path(legacy_dir).glob("*.json")):
            try:
                raw = read_json(str(path))
            except (OSError, ValueError):
                continue
            if not isinstance(raw, dict):
                continue
            value = raw.get("value") if isinstance(raw.get("value"), dict) else raw
            if not isinstance(value, dict) or value.get("format") != "h3-library":
                continue
            graph = value.get("graph")
            if graph and os.path.isfile(os.path.join(legacy_dir, _legacy_key("deleted", str(graph), "library") + ".json")):
                continue
            try:
                updated = (
                    float(value["updated"])
                    if isinstance(value.get("updated"), (int, float))
                    else path.stat().st_mtime
                )
            except OSError:
                updated = 0.0
            if value.get("checkpoint_name"):
                checkpoint_entries.append((path.stem, value, updated))
            else:
                regular_entries.append((path.stem, value, updated))

        # Newest first so deduplication keeps the freshest copy.
        regular_entries.sort(key=lambda item: (item[2], item[0]), reverse=True)
        checkpoint_entries.sort(key=lambda item: (item[2], item[0]), reverse=True)

        seen_hashes: set[str] = set()
        existing_ids: set[str] = set()
        existing_sources: set[str] = set()
        parent_by_sequence: dict[str, str] = {}

        with studio_db.connect() as db:
            for row in db.execute(
                """
                SELECT p.id, p.sequence, p.story_settings_json, COALESCE(m.content_hash, '') AS content_hash
                FROM projects p
                LEFT JOIN library_meta m ON m.project_key = p.id
                WHERE p.revision > 0
                """
            ).fetchall():
                existing_ids.add(row["id"])
                existing_sources.add(row["id"])
                if row["content_hash"]:
                    seen_hashes.add(row["content_hash"])
                if row["sequence"]:
                    parent_by_sequence.setdefault(os.path.normcase(row["sequence"]), row["id"])
                try:
                    ss = json.loads(row["story_settings_json"] or "{}")
                    if isinstance(ss, dict) and ss.get("legacy_source_id"):
                        existing_sources.add(str(ss["legacy_source_id"]))
                except ValueError:
                    pass

        imported = []
        for stem, value, _ts in regular_entries:
            pid = f"legacy_{re.sub(r'[^A-Za-z0-9_.-]', '_', stem)[:48]}"
            if pid in existing_ids or stem in existing_sources:
                continue
            try:
                title, sequence, timeline, story_settings, workflow = _extract_legacy_project(value, legacy_dir)
                chash = studio_db.compute_content_hash(title, sequence, timeline.get("boxes"))
                if chash in seen_hashes:
                    continue
                story_settings["legacy_source_id"] = stem
                save_current(
                    pid,
                    title=title,
                    sequence=sequence,
                    timeline=timeline,
                    story_settings=story_settings,
                    _notify=False,
                )
                studio_db.meta_upsert(pid, origin="legacy")
                if workflow is not None:
                    save_workflow_snapshot(pid, workflow, None)
                seen_hashes.add(chash)
                existing_ids.add(pid)
                existing_sources.add(stem)
                parent_by_sequence.setdefault(os.path.normcase(sequence), pid)
                project = load_current(pid)
                if project is not None:
                    imported.append(project)
            except (OSError, ValueError, KeyError, TypeError):
                continue

        for stem, value, ts in checkpoint_entries:
            pid = f"legacy_{re.sub(r'[^A-Za-z0-9_.-]', '_', stem)[:48]}"
            if pid in existing_ids or stem in existing_sources:
                continue
            try:
                title, sequence, timeline, story_settings, workflow = _extract_legacy_project(value, legacy_dir)
                cp_name = str(value.get("checkpoint_name") or title).strip()[:_MAX_TITLE] or "Checkpoint"
                parent_pid = parent_by_sequence.get(os.path.normcase(sequence))
                if parent_pid is not None:
                    cid = f"cp_legacy_{re.sub(r'[^A-Za-z0-9_.-]', '_', stem)[:32]}"
                    with studio_db.transaction() as db:
                        cur = db.execute(
                            """
                            INSERT OR IGNORE INTO project_checkpoints
                                (id, project_id, name, sequence, box_count, timeline_json, active_takes_json, created)
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            (
                                cid,
                                parent_pid,
                                cp_name,
                                sequence,
                                _timeline_box_count(timeline),
                                _encode_json(timeline),
                                "null",
                                ts or time.time(),
                            ),
                        )
                        if cur.rowcount > 0:
                            _sync_take_refs_in_tx(
                                db,
                                owner_kind="checkpoint",
                                owner_id=cid,
                                sequence=sequence,
                                timeline=timeline,
                            )
                    existing_sources.add(stem)
                    continue

                cp_title = _normalize_title(f"{title} ({cp_name})"[:_MAX_TITLE], default=title)
                chash = studio_db.compute_content_hash(cp_title, sequence, timeline.get("boxes"))
                if chash in seen_hashes:
                    continue
                story_settings["legacy_checkpoint_name"] = cp_name
                story_settings["legacy_source_id"] = stem
                save_current(
                    pid,
                    title=cp_title,
                    sequence=sequence,
                    timeline=timeline,
                    story_settings=story_settings,
                    _notify=False,
                )
                studio_db.meta_upsert(pid, origin="legacy", archived=True)
                if workflow is not None:
                    save_workflow_snapshot(pid, workflow, None)
                seen_hashes.add(chash)
                existing_ids.add(pid)
                existing_sources.add(stem)
                project = load_current(pid)
                if project is not None:
                    imported.append(project)
            except (OSError, ValueError, KeyError, TypeError):
                continue

        return imported
