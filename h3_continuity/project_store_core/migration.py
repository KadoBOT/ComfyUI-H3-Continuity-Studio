"""Project store submodule: migration."""

import copy
import json
import os
from .. import store
from .. import studio_db
import time
from .paths import (
    _AI_SETTINGS_FILE,
    _CHECKPOINTS_DIR,
    _CURRENT_FILE,
    _IMAGE_DESCRIPTIONS_FILE,
    _MAX_TITLE,
    _SNAPSHOT_FILE,
    _encode_json,
    _normalize_timeline,
    _normalize_title,
    _parse_checkpoint_ts,
    _validate_id,
    read_json,
)
from .index import (
    _sync_take_refs_in_tx,
)
from .legacy_extract import (
    _extract_legacy_project_fields,
    _insert_migrated_project_in_tx,
    _legacy_story_group_keys,
)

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
            if os.path.isdir(root):
                try:
                    entries = sorted(os.scandir(root), key=lambda e: e.name)
                except OSError:
                    entries = []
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
                                    (id, project_id, name, sequence, timeline_json, active_takes_json, created)
                                VALUES (?, ?, ?, ?, ?, ?, ?)
                                """,
                                (
                                    cid,
                                    pid,
                                    cp_label,
                                    cp_seq,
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


studio_db.register_project_migrator(migrate_h3c_projects_if_needed)
