"""Unified Studio project store under user/__system/h3c_projects/ and lightweight JSON checkpoints."""

import copy
import datetime
import hashlib
import json
import os
import re
import shutil
import tempfile
import threading
import time
import uuid
from pathlib import Path

import folder_paths

from . import nodes, store, takes

LOCK = threading.RLock()
_ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}")
_CURRENT_FILE = "current.json"
_SNAPSHOT_FILE = "workflow_snapshot.json"
_CHECKPOINTS_DIR = "checkpoints"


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


def _project_dir(project_id: str) -> str:
    pid = _validate_id(project_id, "project_id")
    root = os.path.realpath(projects_root())
    target = os.path.realpath(os.path.join(root, pid))
    if os.path.normcase(os.path.dirname(target)) != os.path.normcase(root):
        raise ValueError(f"Invalid project_id path: {project_id!r}")
    return target


def _current_path(project_id: str) -> str:
    return os.path.join(_project_dir(project_id), _CURRENT_FILE)


def _snapshot_path(project_id: str) -> str:
    return os.path.join(_project_dir(project_id), _SNAPSHOT_FILE)


def _checkpoints_dir(project_id: str) -> str:
    return os.path.join(_project_dir(project_id), _CHECKPOINTS_DIR)


def _checkpoint_path(project_id: str, checkpoint_id: str) -> str:
    cid = _validate_id(checkpoint_id, "checkpoint_id")
    return os.path.join(_checkpoints_dir(project_id), f"{cid}.json")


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
    if len(cleaned) > 120:
        raise ValueError("Project title must be at most 120 characters.")
    return cleaned or default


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
    if not store.has_segment_latents(directory, entry):
        return False
    video = entry.get("video")
    if isinstance(video, dict) and video.get("file"):
        if not os.path.isfile(os.path.join(directory, video["file"])):
            return False
    return True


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


def _unique_sequence_name(base: str, suffix_word: str = "copy") -> str:
    try:
        clean_base = _validate_sequence(base)
    except ValueError:
        clean_base = "timeline"
    used = {os.path.normcase(row.get("sequence", "")) for row in list_projects() if row.get("sequence")}
    seq_root = nodes.sequences_root()
    if os.path.isdir(seq_root):
        for name in os.listdir(seq_root):
            used.add(os.path.normcase(name))
    prefix = clean_base[: max(1, 56 - len(suffix_word))].rstrip(" .") or "timeline"
    candidate = f"{prefix}_{suffix_word}"
    number = 1
    while os.path.normcase(candidate) in used:
        number += 1
        tail = f"_{suffix_word}_{number}"
        candidate = (clean_base[: max(1, 64 - len(tail))].rstrip(" .") or "timeline") + tail
    return store.validate_name(candidate)


def _disk_sig(path: str) -> str:
    """Return a short content fingerprint for `path`, or '' if absent."""
    try:
        with open(path, "rb") as handle:
            return hashlib.sha256(handle.read()).hexdigest()[:16]
    except FileNotFoundError:
        return ""


def _read_current_with_sig(path: str) -> tuple[dict | None, str]:
    """Read a JSON object and compute its short content fingerprint in one pass."""
    try:
        with open(path, "rb") as handle:
            raw = handle.read()
    except FileNotFoundError:
        return None, ""
    data = json.loads(raw.decode("utf-8-sig"))
    if not isinstance(data, dict):
        return None, ""
    return data, hashlib.sha256(raw).hexdigest()[:16]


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


def save_current(
    project_id,
    *,
    title,
    sequence,
    timeline,
    story_settings=None,
    expected_revision=None,
    client_id: str = "",
    _notify: bool = True,
) -> dict:
    """Atomically overwrite h3c_projects/<project_id>/current.json; returns {id, revision, updated, disk_sig, conflict?}."""
    pid = _validate_id(project_id, "project_id")
    seq = _validate_sequence(sequence)
    provided_title = _normalize_title(title) if title is not None else None
    provided_tl = _normalize_timeline(timeline) if timeline is not None else None
    if story_settings is not None and not isinstance(story_settings, dict):
        raise ValueError("story_settings must be a JSON object.")
    if expected_revision is not None and (type(expected_revision) is not int or expected_revision < 0):
        raise ValueError("expected_revision must be a non-negative integer.")
    clean_client_id = str(client_id or "")

    with LOCK:
        target = _current_path(pid)
        existing, existing_sig = _read_current_with_sig(target)
        current_rev = existing.get("revision", 0) if isinstance(existing, dict) else 0
        if expected_revision is not None and current_rev != expected_revision:
            if isinstance(existing, dict) and existing_sig:
                existing["disk_sig"] = existing_sig
            return {
                "id": pid,
                "revision": current_rev,
                "updated": existing.get("updated", 0) if isinstance(existing, dict) else 0,
                "disk_sig": existing_sig,
                "conflict": True,
                "project": existing,
            }
        clean_title = provided_title if provided_title is not None else ((existing or {}).get("title") or "Untitled project")
        tl = provided_tl if provided_tl is not None else copy.deepcopy((existing or {}).get("timeline") or {})
        settings = (
            copy.deepcopy(story_settings)
            if story_settings is not None
            else copy.deepcopy((existing or {}).get("story_settings") or {})
        )
        revision = current_rev + 1
        updated = time.time()
        record = {
            "version": 1,
            "id": pid,
            "title": clean_title,
            "sequence": seq,
            "updated": updated,
            "revision": revision,
            "timeline": tl,
            "story_settings": settings,
        }
        write_json(target, record)
        disk_sig = _disk_sig(target)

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
    """Load h3c_projects/<project_id>/current.json with disk_sig, or None if not found."""
    pid = _validate_id(project_id, "project_id")
    with LOCK:
        data, sig = _read_current_with_sig(_current_path(pid))
        if data is None:
            return None
        data["disk_sig"] = sig
        return data


def load_current_meta(project_id) -> dict | None:
    """Load lightweight metadata + disk_sig for h3c_projects/<project_id>/current.json, or None."""
    pid = _validate_id(project_id, "project_id")
    with LOCK:
        data, sig = _read_current_with_sig(_current_path(pid))
        if data is None:
            return None
        return {
            "ok": True,
            "project_id": data.get("id") or pid,
            "revision": data.get("revision", 0),
            "sequence": data.get("sequence") or "",
            "updated": data.get("updated", 0),
            "disk_sig": sig,
        }


def load_workflow_snapshot(project_id) -> dict | None:
    """Load h3c_projects/<project_id>/workflow_snapshot.json, or None if absent."""
    pid = _validate_id(project_id, "project_id")
    with LOCK:
        data = read_json(_snapshot_path(pid))
        return data if isinstance(data, dict) else None


def save_workflow_snapshot(project_id, workflow_ui, workflow_api, *, extra=None) -> dict:
    """Persist workflow_snapshot.json ONLY on explicit Render/Save."""
    pid = _validate_id(project_id, "project_id")
    if workflow_ui is not None and not isinstance(workflow_ui, dict):
        raise ValueError("workflow_ui must be a JSON object.")
    if workflow_api is not None and not isinstance(workflow_api, dict):
        raise ValueError("workflow_api must be a JSON object.")
    if workflow_ui is None and workflow_api is None:
        raise ValueError("workflow_snapshot requires workflow_ui or workflow_api.")
    if extra is not None and not isinstance(extra, dict):
        raise ValueError("workflow_snapshot extra must be a JSON object.")

    with LOCK:
        existing = read_json(_snapshot_path(pid))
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
        write_json(_snapshot_path(pid), record)
        return {"ok": True, "id": pid, "revision": revision, "updated": updated}


def _checkpoint_files(project_dir: str) -> list[str]:
    cp_dir = os.path.join(project_dir, _CHECKPOINTS_DIR)
    if not os.path.isdir(cp_dir):
        return []
    return [
        os.path.join(cp_dir, name)
        for name in os.listdir(cp_dir)
        if name.endswith(".json") and os.path.isfile(os.path.join(cp_dir, name))
    ]


def list_projects() -> list[dict]:
    """List saved projects in h3c_projects/, sorted newest-first by updated timestamp."""
    with LOCK:
        root = projects_root()
        if not os.path.isdir(root):
            return []
        rows = []
        for entry in os.scandir(root):
            if not entry.is_dir() or entry.name.startswith(("_", ".")):
                continue
            current_file = os.path.join(entry.path, _CURRENT_FILE)
            try:
                data = read_json(current_file)
            except (OSError, ValueError):
                continue
            if not isinstance(data, dict):
                continue
            timeline = data.get("timeline") if isinstance(data.get("timeline"), dict) else {}
            boxes = timeline.get("boxes") if isinstance(timeline.get("boxes"), list) else []
            rows.append({
                "id": data.get("id") or entry.name,
                "title": data.get("title") or "Untitled project",
                "sequence": data.get("sequence") or "",
                "updated": data.get("updated", 0),
                "revision": data.get("revision", 0),
                "boxes": len(boxes),
                "checkpoints": len(_checkpoint_files(entry.path)),
            })
        return sorted(rows, key=lambda row: row.get("updated", 0), reverse=True)


def save_checkpoint(project_id, name, *, timeline, sequence) -> dict:
    """Save a lightweight KB-sized JSON checkpoint with ZERO file moves on active takes."""
    pid = _validate_id(project_id, "project_id")
    if not isinstance(name, str) or not 1 <= len(name.strip()) <= 120:
        raise ValueError("Checkpoint name must be 1-120 characters.")
    clean_name = name.strip()
    seq = _validate_sequence(sequence)
    tl = _normalize_timeline(timeline)

    with nodes.SEQUENCE_LOCK, LOCK:
        folder = store.sequence_dir(nodes.sequences_root(), seq)
        manifest = store.load_manifest(folder) if os.path.isdir(folder) else store.empty_manifest(seq)
        active_takes = {}
        for _, key, entry in _manifest_entries(manifest):
            created = entry.get("created")
            if isinstance(created, str) and created:
                active_takes[key] = created
        checkpoint_id = f"cp_{int(time.time() * 1000)}_{uuid.uuid4().hex[:8]}"
        record = {
            "version": 1,
            "id": checkpoint_id,
            "project_id": pid,
            "name": clean_name,
            "created": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="microseconds"),
            "sequence": seq,
            "timeline": tl,
            "active_takes": active_takes,
        }
        write_json(_checkpoint_path(pid, checkpoint_id), record)
        return record


def list_checkpoints(project_id) -> list[dict]:
    """List saved checkpoints for `project_id`, newest first."""
    pid = _validate_id(project_id, "project_id")
    with LOCK:
        items = []
        for path in _checkpoint_files(_project_dir(pid)):
            try:
                data = read_json(path)
            except (OSError, ValueError):
                continue
            if not isinstance(data, dict) or not data.get("id"):
                continue
            tl = data.get("timeline") if isinstance(data.get("timeline"), dict) else {}
            boxes = tl.get("boxes") if isinstance(tl.get("boxes"), list) else []
            items.append({
                "id": data["id"],
                "project_id": data.get("project_id") or pid,
                "name": data.get("name") or "Checkpoint",
                "created": data.get("created") or "",
                "sequence": data.get("sequence") or "",
                "active_takes": copy.deepcopy(data.get("active_takes") or {}),
                "boxes": len(boxes),
            })
        return sorted(items, key=lambda item: (item.get("created", ""), item.get("id", "")), reverse=True)


def restore_checkpoint(project_id, checkpoint_id, *, client_id: str = "") -> dict:
    """Restore a lightweight checkpoint atomically after auto-saving a 'Before restore' safety checkpoint."""
    pid = _validate_id(project_id, "project_id")
    cid = _validate_id(checkpoint_id, "checkpoint_id")

    with nodes.SEQUENCE_LOCK, LOCK:
        cp = read_json(_checkpoint_path(pid, cid))
        if not isinstance(cp, dict):
            raise ValueError(f"Checkpoint {cid!r} not found.")
        seq = _validate_sequence(cp.get("sequence"))
        folder = store.sequence_dir(nodes.sequences_root(), seq)
        if takes.busy(folder):
            raise ValueError(takes.BUSY)

        current = load_current(pid)
        safety_seq = (current.get("sequence") if current and current.get("sequence") else seq)
        safety_timeline = (current.get("timeline") if current else {})
        safety_checkpoint = save_checkpoint(pid, "Before restore", timeline=safety_timeline, sequence=safety_seq)

        wanted = cp.get("active_takes") or {}
        if not isinstance(wanted, dict):
            raise ValueError("Checkpoint active_takes must be a JSON object.")

        folder_exists = os.path.isdir(folder)
        manifest = store.load_manifest(folder) if folder_exists else store.empty_manifest(seq)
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

        # Phase 1: Pre-validate every required take BEFORE moving any file on disk.
        kept_entries = {}      # key -> (kind, entry)
        to_restore = []        # list of (key, kind, take)
        required_stems = {}    # stem -> key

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

        # Identify displaced / extra active entries that are NOT kept by this checkpoint.
        kept_created = {entry["created"] for _, entry in kept_entries.values() if entry.get("created")}
        displaced = [
            (kind, key, entry)
            for kind, key, entry in active_items
            if entry.get("created") not in kept_created
        ]
        restore_stems = {take["entry"]["stem"] for _, _, take in to_restore}
        displaced_by_stem = {entry["stem"]: (kind, entry) for kind, _, entry in displaced if entry.get("stem")}

        # Phase 2: Perform swaps/archives with full rollback tracking.
        now = datetime.datetime.now()
        all_moves = []
        created_archives = []
        changed = bool(to_restore or displaced)

        if changed:
            new_manifest = copy.deepcopy(manifest)
            new_takes = list(new_manifest.get("takes", []))
            restored_entries = {}
            try:
                # 2a. Archive displaced active entries whose stem won't be handled by put_back_take.
                for kind, _, entry in displaced:
                    stem = entry.get("stem")
                    if not stem or stem in restore_stems:
                        continue
                    rel = _archive_stem_tracked(folder, stem, now, all_moves, created_archives)
                    if rel:
                        new_takes.append(_archive_record(kind, entry, rel, now))

                # 2b. Put back each required archived take via store.put_back_take.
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

                # 2c. Rebuild manifest sections from kept + restored entries.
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

                boxes = (cp.get("timeline") or {}).get("boxes")
                if isinstance(boxes, list):
                    box_ids = [b["id"] for b in boxes if isinstance(b, dict) and b.get("id")]
                    if box_ids:
                        store.align(new_manifest, box_ids)

                new_manifest.pop("full_video", None)
                new_manifest.pop("preview_video", None)
                new_manifest.pop("partial_video", None)
                store.write_manifest(folder, new_manifest)
            except Exception:
                store.undo_moves(folder, all_moves, None)
                for rel in reversed(created_archives):
                    path = os.path.join(folder, rel)
                    if os.path.isdir(path) and not os.listdir(path):
                        os.rmdir(path)
                raise

        # Phase 3: Update current.json to the restored checkpoint's timeline & sequence.
        title = (current.get("title") if current else None) or cp.get("name") or "Untitled project"
        story_settings = (current.get("story_settings") if current else {}) or {}
        save_current(
            pid,
            title=title,
            sequence=seq,
            timeline=cp.get("timeline") or {},
            story_settings=story_settings,
            client_id=client_id,
            _notify=False,
        )
        updated_project = load_current(pid)
        result = {
            "project": updated_project,
            "safety_checkpoint": safety_checkpoint,
            "checkpoints": list_checkpoints(pid),
        }

    _notify_project_updated(
        pid,
        revision=updated_project["revision"],
        sequence=seq,
        title=updated_project.get("title") or title,
        client_id=client_id,
    )
    return result


def delete_checkpoint(project_id, checkpoint_id) -> dict:
    """Delete a saved checkpoint JSON file."""
    pid = _validate_id(project_id, "project_id")
    cid = _validate_id(checkpoint_id, "checkpoint_id")
    with LOCK:
        path = _checkpoint_path(pid, cid)
        if not os.path.isfile(path):
            raise ValueError(f"Checkpoint {cid!r} not found.")
        os.unlink(path)
        return {"ok": True, "id": cid}


def _collect_timeline_source_takes(timeline, out: set[str]) -> None:
    """Collect immutable `created` IDs referenced via box.source_take, box.freeze.source_take, and patch.source_take."""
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
    """Return immutable entry['created'] IDs referenced by any project's current.json or saved checkpoints for
    `sequence` (active checkpoint takes including patches, plus box.source_take, box.freeze.source_take, and
    patch.source_take)."""
    if not isinstance(sequence, str) or not sequence.strip():
        return set()
    try:
        target = os.path.normcase(store.validate_name(sequence))
    except ValueError:
        return set()

    with LOCK:
        root = projects_root()
        if not os.path.isdir(root):
            return set()
        protected = set()
        for entry in os.scandir(root):
            if not entry.is_dir() or entry.name.startswith(("_", ".")):
                continue
            cur_path = os.path.join(entry.path, _CURRENT_FILE)
            try:
                cur_data = read_json(cur_path)
            except (OSError, ValueError):
                cur_data = None
            if isinstance(cur_data, dict):
                cur_seq = cur_data.get("sequence")
                if isinstance(cur_seq, str) and os.path.normcase(cur_seq) == target:
                    _collect_timeline_source_takes(cur_data.get("timeline"), protected)
            for cp_path in _checkpoint_files(entry.path):
                try:
                    data = read_json(cp_path)
                except (OSError, ValueError):
                    continue
                if not isinstance(data, dict):
                    continue
                cp_seq = data.get("sequence")
                if not isinstance(cp_seq, str) or os.path.normcase(cp_seq) != target:
                    continue
                active = data.get("active_takes")
                if isinstance(active, dict):
                    for created_id in active.values():
                        if isinstance(created_id, str) and created_id:
                            protected.add(created_id)
                _collect_timeline_source_takes(data.get("timeline"), protected)
        return protected


def delete_project(project_id) -> dict:
    """Delete a project directory under h3c_projects/<project_id>/ (does not touch other projects or Managed API)."""
    pid = _validate_id(project_id, "project_id")
    with nodes.SEQUENCE_LOCK, LOCK:
        target_dir = _project_dir(pid)
        if not os.path.isdir(target_dir):
            raise ValueError(f"Project {pid!r} not found.")
        current = load_current(pid)
        if current and current.get("sequence"):
            try:
                folder = store.sequence_dir(nodes.sequences_root(), current["sequence"])
            except ValueError:
                folder = None
            if folder and takes.busy(folder):
                raise ValueError(takes.BUSY)
        shutil.rmtree(target_dir)
        return {"ok": True, "id": pid}


def duplicate_project(project_id, new_title=None) -> dict:
    """Explicitly duplicate a project into a new project_id and independent sequence folder."""
    pid = _validate_id(project_id, "project_id")
    with nodes.SEQUENCE_LOCK, LOCK:
        source = load_current(pid)
        if source is None:
            raise ValueError(f"Project {pid!r} not found.")
        default_title = f"{source.get('title') or 'Untitled project'} (copy)"[:120]
        title = _normalize_title(new_title, default=default_title)
        old_seq = source.get("sequence") or "timeline"
        new_seq = _unique_sequence_name(old_seq, "copy")
        new_id = uuid.uuid4().hex[:16]

        src_folder = store.sequence_dir(nodes.sequences_root(), old_seq)
        dst_folder = store.sequence_dir(nodes.sequences_root(), new_seq)
        copied_dir = False
        if os.path.isdir(src_folder):
            if takes.busy(src_folder):
                raise ValueError(takes.BUSY)
            os.makedirs(os.path.dirname(dst_folder), exist_ok=True)
            shutil.copytree(src_folder, dst_folder)
            copied_dir = True
            manifest_path = os.path.join(dst_folder, store.MANIFEST)
            if os.path.isfile(manifest_path):
                manifest = store.load_manifest(dst_folder)
                manifest["name"] = new_seq
                store.write_manifest(dst_folder, manifest)

        try:
            save_current(
                new_id,
                title=title,
                sequence=new_seq,
                timeline=copy.deepcopy(source.get("timeline") or {}),
                story_settings=copy.deepcopy(source.get("story_settings") or {}),
            )
        except Exception:
            if copied_dir and os.path.isdir(dst_folder):
                shutil.rmtree(dst_folder, ignore_errors=True)
            raise
        return load_current(new_id)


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


def import_json(payload) -> dict:
    """Import lightweight JSON archive into a new independent project_id."""
    if isinstance(payload, str):
        payload = json.loads(payload)
    if not isinstance(payload, dict):
        raise ValueError("Project import payload must be a JSON object.")
    if "timeline" not in payload and payload.get("format") != "h3c-project-json":
        raise ValueError("Project import payload is missing 'timeline'.")

    meta = payload.get("metadata") if isinstance(payload.get("metadata"), dict) else {}
    title = _normalize_title(meta.get("title") or payload.get("title"), default="Imported project")
    raw_seq = meta.get("sequence") or payload.get("sequence") or "timeline"
    tl = _normalize_timeline(payload.get("timeline") or {})
    bible = payload.get("bible")
    if isinstance(bible, dict) and bible and "bible" not in tl:
        tl["bible"] = copy.deepcopy(bible)
    story_settings = payload.get("story_settings")
    if story_settings is None:
        story_settings = {}
    if not isinstance(story_settings, dict):
        raise ValueError("Imported story_settings must be a JSON object.")

    with LOCK:
        used_sequences = {os.path.normcase(row.get("sequence", "")) for row in list_projects() if row.get("sequence")}
        seq_root = nodes.sequences_root()
        if os.path.isdir(seq_root):
            for name in os.listdir(seq_root):
                used_sequences.add(os.path.normcase(name))
        try:
            validated_seq = _validate_sequence(str(raw_seq))
        except ValueError:
            validated_seq = "timeline"
        if os.path.normcase(validated_seq) in used_sequences:
            seq = _unique_sequence_name(validated_seq, "import")
        else:
            seq = validated_seq
        new_id = uuid.uuid4().hex[:16]
        save_current(new_id, title=title, sequence=seq, timeline=tl, story_settings=story_settings)
        return load_current(new_id)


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


def _extract_legacy_project(value: dict, legacy_dir: str) -> tuple[str, str, dict, dict, dict | None]:
    """Extract (title, sequence, timeline, story_settings, workflow) from a legacy h3-library record (read-only)."""
    workflow = value.get("workflow") if isinstance(value.get("workflow"), dict) else None
    graph = value.get("graph")
    if workflow and graph and not value.get("checkpoint_name"):
        overlay_path = os.path.join(legacy_dir, _legacy_key("workflow", str(graph), "workflow") + ".json")
        overlay_doc = read_json(overlay_path)
        if isinstance(overlay_doc, dict) and isinstance(overlay_doc.get("value"), dict):
            workflow = _legacy_overlay(workflow, overlay_doc["value"])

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

        tl_id = str(story_state.get("timeline") or "")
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
    title = _normalize_title(
        story_state.get("title")
        or (job_result.get("title") if isinstance(job_result, dict) else None)
        or value.get("title")
        or sequence,
        default="Untitled project",
    )

    story_settings = {}
    for field in ("idea", "guide", "idea_images", "template", "base_url", "model", "descriptions"):
        if field in story_widgets and story_widgets[field] not in (None, ""):
            story_settings[field] = story_widgets[field]
    if graph:
        story_settings["legacy_graph"] = str(graph)

    return title, sequence, timeline, story_settings, workflow


def import_legacy_h3c_state() -> list[dict]:
    """Read-only best-effort migration of legacy h3-library entries from user/__system/h3c_state/."""
    with LOCK:
        legacy_dir = folder_paths.get_system_user_directory("h3c_state")
        if not os.path.isdir(legacy_dir):
            return []

        entries = []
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
            entries.append((path.stem, value))

        imported = []
        for stem, value in entries:
            pid = f"legacy_{re.sub(r'[^A-Za-z0-9_.-]', '_', stem)[:48]}"
            if load_current(pid) is not None:
                continue
            try:
                title, sequence, timeline, story_settings, workflow = _extract_legacy_project(value, legacy_dir)
                if value.get("checkpoint_name"):
                    title = _normalize_title(f"{title} ({value['checkpoint_name']})"[:120], default=title)
                    story_settings["legacy_checkpoint_name"] = value["checkpoint_name"]
                story_settings["legacy_source_id"] = stem
                save_current(pid, title=title, sequence=sequence, timeline=timeline, story_settings=story_settings)
                if workflow is not None:
                    save_workflow_snapshot(pid, workflow, None)
                project = load_current(pid)
                if project is not None:
                    imported.append(project)
            except (OSError, ValueError, KeyError, TypeError):
                continue
        return imported
