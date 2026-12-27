"""Durable project store: current state, workflow snapshots, checkpoints, lifecycle, and migration.

Facade re-exporting the layered submodules under ``h3_continuity.project_store_core``.
"""

from .project_store_core.paths import (  # noqa: F401
    LOCK,
    _AI_SETTINGS_FILE,
    _CHECKPOINTS_DIR,
    _CURRENT_FILE,
    _ID_RE,
    _IMAGE_DESCRIPTIONS_FILE,
    _MAX_TITLE,
    _SNAPSHOT_FILE,
    _canonical_json,
    _collect_timeline_source_takes,
    _compute_disk_sig,
    _encode_json,
    _extract_fts_body,
    _format_checkpoint_ts,
    _legacy_widget_values,
    _normalize_timeline,
    _normalize_title,
    _parse_checkpoint_ts,
    _project_metrics,
    _row_to_current_dict,
    _validate_id,
    _validate_sequence,
    projects_root,
    read_json,
    referenced_takes,
    write_json,
)
from .project_store_core.index import (  # noqa: F401
    _all_used_sequences,
    _archive_record,
    _archive_stem_tracked,
    _entry_files_present,
    _key_kind,
    _manifest_entries,
    _notify_project_updated,
    _sync_take_refs_in_tx,
    _unique_sequence_name,
    _upsert_meta_and_fts_in_tx,
    sync_all_fts,
    sync_project_index,
)
from .project_store_core.crud import (  # noqa: F401
    _validate_save_current_payload,
    find_project_by_sequence,
    list_projects,
    list_projects_by_sequence,
    load_current,
    load_current_meta,
    load_workflow_snapshot,
    save_current,
    save_workflow_snapshot,
)
from .project_store_core.checkpoints import (  # noqa: F401
    _load_checkpoint_row,
    create_checkpoint,
    delete_checkpoint,
    list_checkpoints,
    restore_checkpoint,
    save_checkpoint,
)
from .project_store_core.lifecycle import (  # noqa: F401
    _evaluate_media_deletion,
    _native_workflow_sequences,
    delete_project,
    duplicate_project,
    export_json,
    import_json,
)
from .project_store_core.legacy_extract import (  # noqa: F401
    _LEGACY_REVISION_TAG_RE,
    _extract_legacy_project,
    _extract_legacy_project_fields,
    _insert_migrated_project_in_tx,
    _legacy_key,
    _legacy_overlay,
    _legacy_story_group_keys,
)
from .project_store_core.migration import (  # noqa: F401
    migrate_h3c_projects_if_needed,
)
from .project_store_core.legacy_import import (  # noqa: F401
    import_legacy_h3c_state,
)
