"""Project store submodule: checkpoints."""

import contextlib
import copy
import datetime
import json
import logging
from ..nodes_core import locks as nodes
import os
from .. import store
from .. import studio_db
from .. import takes_index as takes
import time
import uuid

logger = logging.getLogger(__name__)
from .paths import (
    LOCK,
    _MAX_TITLE,
    _encode_json,
    _format_checkpoint_ts,
    _normalize_timeline,
    _validate_id,
    _validate_sequence,
)
from .index import (
    _archive_record,
    _archive_stem_tracked,
    _entry_files_present,
    _key_kind,
    _manifest_entries,
    _notify_project_updated,
    _sync_take_refs_in_tx,
)
from .crud import (
    _validate_save_current_payload,
    load_current,
    save_current,
)

def save_checkpoint(project_id, name, *, timeline, sequence) -> dict:
    """Save a lightweight checkpoint in SQLite with ZERO file moves on active takes."""
    pid = _validate_id(project_id, "project_id")
    if not isinstance(name, str) or not 1 <= len(name.strip()) <= _MAX_TITLE:
        raise ValueError("Checkpoint name must be 1-120 characters.")
    clean_name = name.strip()
    seq = _validate_sequence(sequence)
    tl = _normalize_timeline(timeline)
    folder = store.sequence_dir(nodes.sequences_root(), seq)

    with nodes.sequence_lock(folder), LOCK:
        manifest = store.load_manifest(folder) if os.path.isdir(folder) else store.empty_manifest(seq)
        active_takes = {}
        for _, key, entry in _manifest_entries(manifest):
            created = entry.get("created")
            if isinstance(created, str) and created:
                active_takes[key] = created
        checkpoint_id = f"cp_{int(time.time() * 1000)}_{uuid.uuid4().hex[:8]}"
        created_ts = time.time()
        created_iso = _format_checkpoint_ts(created_ts)

        with studio_db.transaction() as db:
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
                    (id, project_id, name, sequence, timeline_json, active_takes_json, created)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    checkpoint_id,
                    pid,
                    clean_name,
                    seq,
                    _encode_json(tl),
                    _encode_json(active_takes),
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

        return {
            "version": 1,
            "id": checkpoint_id,
            "project_id": pid,
            "name": clean_name,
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
            SELECT id, project_id, name, sequence, timeline_json, active_takes_json, created
            FROM project_checkpoints
            WHERE project_id = ?
            ORDER BY created DESC, id DESC
            """,
            (pid,),
        ).fetchall()
        items = []
        for row in rows:
            try:
                tl = json.loads(row["timeline_json"] or "{}")
                if not isinstance(tl, dict):
                    tl = {}
            except ValueError:
                tl = {}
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
            boxes = tl.get("boxes") if isinstance(tl.get("boxes"), list) else []
            items.append({
                "id": row["id"],
                "project_id": row["project_id"],
                "name": row["name"] or "Checkpoint",
                "created": _format_checkpoint_ts(row["created"]),
                "sequence": row["sequence"] or "",
                "active_takes": copy.deepcopy(active),
                "boxes": len(boxes),
            })
        return items


def _load_checkpoint_row(project_id: str, checkpoint_id: str) -> dict | None:
    with studio_db.connect() as db:
        row = db.execute(
            """
            SELECT id, project_id, name, sequence, timeline_json, active_takes_json, created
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
            "sequence": row["sequence"],
            "timeline": json.loads(row["timeline_json"] or "{}"),
            "active_takes": active_takes,
            "created": _format_checkpoint_ts(row["created"]),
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
                active_by_created = {
                    entry["created"]: (kind, key, entry)
                    for kind, key, entry in active_items
                    if isinstance(entry.get("created"), str) and entry["created"]
                }
                archived_by_created = {}
                for take in archived_list:
                    entry = take.get("entry")
                    if isinstance(entry, dict) and isinstance(entry.get("created"), str) and entry["created"]:
                        archived_by_created.setdefault(entry["created"], take)

                required_stems = {}

                for key, created_id in wanted.items():
                    kind, _ = _key_kind(key)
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

                    if created_id in active_by_created:
                        _, _, entry = active_by_created[created_id]
                        if not folder_exists or not _entry_files_present(folder, entry):
                            raise ValueError(f"Active take {created_id!r} for {key!r} is missing its files on disk.")
                        stem = entry["stem"]
                        if stem in required_stems:
                            raise ValueError(f"Checkpoint {cid!r} has conflicting stem {stem!r}.")
                        required_stems[stem] = key
                        kept_entries[key] = (kind, copy.deepcopy(entry))
                        continue

                    take = archived_by_created.get(created_id)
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

                kept_created = {entry["created"] for _, entry in kept_entries.values() if entry.get("created")}
                displaced = [
                    (kind, key, entry)
                    for kind, key, entry in active_items
                    if entry.get("created") not in kept_created
                ]
                restore_stems = {take["entry"]["stem"] for _, _, take in to_restore}
                displaced_by_stem = {entry["stem"]: (kind, entry) for kind, _, entry in displaced if entry.get("stem")}

            # Phase 1 succeeded: capture safety checkpoint right before Phase 2/3 mutations.
            safety_checkpoint = save_checkpoint(pid, "Before restore", timeline=safety_timeline, sequence=safety_seq)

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

                        new_manifest.pop("full_video", None)
                        new_manifest.pop("preview_video", None)
                        new_manifest.pop("partial_video", None)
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

