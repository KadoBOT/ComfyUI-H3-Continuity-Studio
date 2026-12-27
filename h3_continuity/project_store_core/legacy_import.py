"""Project store submodule: legacy_import."""

from pathlib import Path
import folder_paths
import json
import os
import re
from .. import studio_db
import time
from .paths import (
    LOCK,
    _MAX_TITLE,
    _encode_json,
    _normalize_title,
    read_json,
)
from .index import (
    _sync_take_refs_in_tx,
)
from .crud import (
    load_current,
    save_current,
    save_workflow_snapshot,
)
from .legacy_extract import (
    _extract_legacy_project,
    _legacy_key,
)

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
                                (id, project_id, name, sequence, timeline_json, active_takes_json, created)
                            VALUES (?, ?, ?, ?, ?, ?, ?)
                            """,
                            (
                                cid,
                                parent_pid,
                                cp_name,
                                sequence,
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

