"""Project store submodule: lifecycle."""

from pathlib import Path
import contextlib
import copy
import datetime
import folder_paths
import json
from ..nodes_core import locks as nodes
import os
import shutil
from .. import store
from .. import studio_db
from .. import takes_index as takes
import uuid
from .paths import (
    LOCK,
    _MAX_TITLE,
    _legacy_widget_values,
    _normalize_timeline,
    _normalize_title,
    _validate_id,
    _validate_sequence,
)
from .index import (
    _all_used_sequences,
    _notify_project_updated,
    _unique_sequence_name,
)
from .crud import (
    load_current,
    save_current,
)

def _native_workflow_sequences() -> tuple[set[str], str | None]:
    """Scan saved ComfyUI workflows under user/*/workflows/**/*.json for referenced H3C_Timeline sequences.

    Returns (set_of_normcase_sequences, unreadable_filename_or_None).
    """
    sequences: set[str] = set()
    try:
        user_dir = folder_paths.get_user_directory()
    except Exception:
        return sequences, None
    if not user_dir or not os.path.isdir(user_dir):
        return sequences, None
    for path in Path(user_dir).glob("*/workflows/**/*.json"):
        if not path.is_file():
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

    # 3. Verify strict containment inside output/h3_sequences/ with ZERO symlinks.
    seq_root_raw = nodes.sequences_root()
    seq_root = os.path.realpath(seq_root_raw)
    raw_seq = os.path.join(seq_root, validated)
    if os.path.islink(raw_seq):
        return None, "symlink_detected"
    real_seq = os.path.realpath(raw_seq)
    if (
        os.path.normcase(os.path.dirname(real_seq)) != os.path.normcase(seq_root)
        or os.path.normcase(os.path.abspath(raw_seq)) != os.path.normcase(real_seq)
    ):
        return None, "not_contained"
    if not os.path.isdir(real_seq):
        return None, "not_found"
    for child in Path(real_seq).rglob("*"):
        if child.is_symlink() or os.path.normcase(os.path.abspath(str(child))) != os.path.normcase(
            os.path.realpath(str(child))
        ):
            return None, "symlink_detected"

    # 4. Double-check busy state.
    if takes.busy(real_seq):
        raise ValueError(takes.BUSY)

    return real_seq, None


def delete_project(project_id, *, delete_media: bool = False) -> dict:
    """Delete a project from studio.sqlite3 (cascading checkpoints/refs/meta/FTS).

    When `delete_media=False` (default), never touches `output/h3_sequences/<seq>/`.
    When `delete_media=True`, removes `output/h3_sequences/<seq>/` ONLY if zero other projects and
    zero saved native workflows reference that sequence, the path is strictly contained with zero
    symlinks, and the sequence is not busy.
    """
    pid = _validate_id(project_id, "project_id")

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

            media_target: str | None = None
            media_kept_reason: str | None = None
            if delete_media:
                media_target, media_kept_reason = _evaluate_media_deletion(pid, seq)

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
                db.execute("DELETE FROM projects_fts WHERE project_key = ?", (pid,))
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
                from ..studio_batches_core import store as studio_batches

                studio_batches.cancel_paused_for_sequence(seq)

            media_deleted = False
            if delete_media and media_target and os.path.isdir(media_target):
                shutil.rmtree(media_target)
                media_deleted = True

            result = {"ok": True, "id": pid, "media_deleted": media_deleted}
            if delete_media and not media_deleted and media_kept_reason:
                result["media_kept_reason"] = media_kept_reason
            return result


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
                shutil.copytree(src_folder, dst_folder, ignore=shutil.ignore_patterns(".latent_cache"))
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

