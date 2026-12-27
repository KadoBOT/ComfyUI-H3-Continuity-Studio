"""Project store submodule: index."""

import json
from ..nodes_core import locks as nodes
import os
from .. import store
from .. import studio_db
from .paths import (
    LOCK,
    _collect_timeline_source_takes,
    _extract_fts_body,
    _validate_id,
    _validate_sequence,
)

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
    db.execute("DELETE FROM projects_fts WHERE project_key = ?", (project_id,))
    db.execute(
        """
        INSERT INTO projects_fts (project_key, title, sequence, folder, body)
        VALUES (?, ?, ?, ?, ?)
        """,
        (project_id, fts_title or "", sequence or "", resolved_folder, fts_body or ""),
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
            db.execute("DELETE FROM projects_fts WHERE project_key = ?", (row["id"],))
            db.execute(
                """
                INSERT INTO projects_fts (project_key, title, sequence, folder, body)
                VALUES (?, ?, ?, ?, ?)
                """,
                (row["id"], fts_title, row["sequence"] or "", row["folder"] or "", fts_body),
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

