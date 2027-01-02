# H3 Continuity MCP reference

For installation, local/remote URLs, credentials and client setup (Codex, Claude Code, and Antigravity), see the [published MCP guide](../guide/automation/mcp.md). The standalone package is `mcp_adapter` (`h3c-mcp` v0.2.0); it uses stdio and the existing Studio HTTP boundary without importing ComfyUI or PyTorch. This file is also served as `h3c://docs/MCP.md`.

## Startup, CLI flags and transport

- **Offline-resilient startup**: `h3c-mcp` starts cleanly over stdio even when ComfyUI is offline, registering all tools, resource templates (`skill://{skill}/{+path}`, `h3c://{section}/{+path}`), and MCP Prompts immediately. Host catalog resources are synced lazily when ComfyUI becomes reachable.
- **CLI flags & environment variables**:
  - `--studio-url` (default `H3C_STUDIO_URL` or `http://127.0.0.1:8188`)
  - `--token-env` (default `H3C_STUDIO_TOKEN`, sent as `Authorization: Bearer`)
  - `--workspace-root` (repeatable local path containment root; defaults to current working directory)
  - `--state-dir` (adapter receipt store; default `%LOCALAPPDATA%/h3c-mcp` on Windows, `$XDG_STATE_HOME/h3c-mcp` or `~/.local/state/h3c-mcp` elsewhere)
  - `--timeout` (default `H3C_STUDIO_TIMEOUT` or `30` seconds; long synchronous operations such as video build, video import, flatten, project duplicate, and LLM drafting use `max(timeout * 4, 180)` seconds)
  - `--check` (prints one JSON readiness diagnostic and exits; queues no work)
  - `--call TOOL [--arguments JSON|@file|-]` (runs one validated tool from CLI)

## Identity and exact documents

- **Target (`Target`)**: Managed target: `{"kind":"managed","id":"<project UUID>"}`. Native target: `{"kind":"native","project_id":"<saved project id>","timeline_node":"2"}`. Legacy `story_node` and `graph` target fields are retired.
- **Job handle (`JobHandle`)**: `{"kind":"managed"|"video"|"story"|"still"|"reference"|"batch","id":"...","target":...,"request_key":...}`.
- **Exact documents & `uint64` seeds**: `h3_get_project` returns `document_json` (a JSON **string**), `revision`, and for native targets a lightweight `checkpoints` summary list. Managed revisions are `{"project":N}`; native revisions are `{"project":N,"snapshot":M}`. Pass revisions unchanged. Parse/edit/stringify `document_json` with arbitrary-precision integers (seeds can reach `18446744073709551615`) and preserve unknown creative/consumer fields. For structured NLE or settings mutations without manual full-document editing, use `h3_timeline_edit`.
- **Direct structured outputs**: All metadata, list, plan, status, take, job, and inspection tools return direct structured JSON objects (no opaque `arguments_json` or `data_json` wrappers). `document_json` and `workflow_json` remain JSON strings specifically for lossless `uint64` and opaque-field round-trips.
- **Native document shape**: `{title,sequence,timeline,settings,story_settings,extra_widgets,...}`. Story brief (`title`, `premise`, `rules`, `format`, `template`, `total_seconds`, `pacing`, `clip_count`, `dialogue_mode`, `dialogue_language`, `audio_mood`, `prompt_detail`, `continuity_notes`, `idea_images`), per-clip `beat`, `ending_summary`, `story_outdated`, `prompt_origin`, `cast`, `schedule`, and Cast entities/style live directly on `timeline` (`timeline.story`, `timeline.boxes[]`, `timeline.bible`). `settings` includes `width`, `height`, `context_frames`, `carry_audio`, `ref_image_size`, `audio_context_frames`, and `pin_target_audio`. Other captured workflow widget inputs live in `extra_widgets` (`node_id/type/widget_name`).
- **Managed document shape**: `{name,timeline,settings,assets,consumer,semantic_boxes?}`. Creation also needs an available `profile`; existing projects keep their pinned profile/digest.
- **Executable snapshots**: A native workflow snapshot is `{ui:<editor workflow>,api:<ComfyUI API prompt>}` with matching Timeline node identity. `h3_register_workflow` requires the current revision when replacing an existing snapshot. Supported literal/Primitive widget bindings update without detaching links; computed or changed wiring requires recapture. For timed text with `audio_sha256`, native planning derives a verified asset binding from the saved file-backed audio clip or direct literal `LoadAudio` source.

## Tool catalog (92 tools)

Safety annotations: `RO` (read-only), `WRITE` (mutating, non-destructive), `DESTRUCTIVE` (destructive or irreversible), `IDEM` (idempotent), `OPEN` (calls external/open-world LLM or vision backend).

### Host tools

#### `h3_capabilities`
- **Safety**: `RO`, `IDEM`
- **Parameters**: none
- **Routes**: `GET /h3c/api/v1/capabilities`, `GET /h3c/agent/catalog`, `GET /h3c/story/keys`
- **Behavior**: Returns host readiness, managed profiles, schemas, limits, capability coverage map, agent API version, and configured LLM key hosts (never returns secret key values).

#### `h3_read_guidance`
- **Safety**: `RO`, `IDEM`
- **Parameters**: `uri` (default `skill://h3-continuity-video/SKILL.md`)
- **Routes**: `GET /h3c/agent/resource`
- **Behavior**: Reads current host skill or documentation guidance by URI (`skill://<name>/SKILL.md`, `h3c://docs/<file>.md`, `h3c://examples/<file>.py`, `h3c://instructions`) as ordinary context.

#### `h3_inspect_nodes`
- **Safety**: `RO`, `IDEM`
- **Parameters**: `node?`, `prefix` (default `"H3C_"`), `search?`, `names_only` (default `true`), `limit` (1–200, default `50`), `cursor?`
- **Routes**: `GET /object_info`
- **Behavior**: Inspects ComfyUI node schemas with prefix/substring filtering and cursor pagination. Pass `node` to retrieve one node's full schema, including graph-only nodes such as `H3C_ContinuityProtection`, `H3C_SceneMemoryLoRA`, `H3C_ContextWindows`, `H3C_DiskCache`, and `H3C_SceneMap`.

#### `h3_list_refmods`
- **Safety**: `RO`, `IDEM`
- **Parameters**: none
- **Routes**: `GET /h3c/refmods`
- **Behavior**: Lists installed H3 RefMod entries available on the Studio host.

#### `h3_list_loras`
- **Safety**: `RO`, `IDEM`
- **Parameters**: none
- **Routes**: `GET /h3c/loras`
- **Behavior**: Lists installed LoRA filenames (`loras`, `entries`) available under `models/loras` on the Studio host for per-clip `lora_overrides` and profile `settings.lora_overrides`, plus `continuity_weights` describing bundled and external H3 continuity artifacts from `h3_continuity/weights/manifest.json` (`filename`, `kind`, `version`, `storage`, `compatible_nodes`, `available`, `size_bytes`, `sha256`, `sha256_verified`, optional `recipe` and `storage_note`, plus `installed_in_loras` and `installed_sha256_verified` for bundled `dit_lora` entries, `external_status`—including `"local_installed"` when an external weight is present locally without a published manifest digest—`download_url` for external or URL-annotated entries, and `local_sha256` when computed for a locally installed external weight).

#### `h3_inspect_audio`
- **Safety**: `RO`, `IDEM`
- **Parameters**: `file` (host file descriptor `{filename, subfolder?, type?}`)
- **Routes**: `POST /h3c/audio/info`
- **Behavior**: Returns sample rate, duration, and channel count for a host audio file descriptor.

### Project & checkpoint tools

#### `h3_list_projects`
- **Safety**: `RO`, `IDEM`
- **Parameters**: `kind` (`managed` | `native`, default `native`), `sequence?`, `cursor?`, `limit` (1–100, default `50`)
- **Routes**: `GET /h3c/api/v1/projects`, `GET /h3c/agent/projects`, `GET /h3c/projects`, `GET /h3c/projects/by-sequence/{sequence}`
- **Behavior**: Lists saved native or managed projects with pagination, or resolves a native project by sequence folder name. Keep cursors paired with their `kind`.

#### `h3_get_project`
- **Safety**: `RO`, `IDEM`
- **Parameters**: `target`, `include_checkpoints` (default `true`)
- **Routes**: `GET /h3c/api/v1/projects/{project_id}`, `POST /h3c/agent/projects/read`, `GET /h3c/projects/{id}`
- **Behavior**: Reads authored `document_json` (preserving `uint64` seeds), `revision`, `execution_ready`, managed inspection/status or native snapshot state, `unsupported_features` (unknown Timeline `requires` flags), and native lightweight `checkpoints` summaries.

#### `h3_create_project`
- **Safety**: `WRITE`, `IDEM`
- **Parameters**: `document_json`, `request_key`
- **Routes**: `POST /h3c/api/v1/projects`
- **Behavior**: Creates a managed project with a ready profile and durable idempotency `request_key`.

#### `h3_save_project`
- **Safety**: `WRITE`, `IDEM`
- **Parameters**: `target`, `expected_revision`, `document_json`, `folder?` (native targets only; non-empty Library folder name)
- **Routes**: `PUT /h3c/api/v1/projects/{project_id}`, `POST /h3c/agent/projects/save`
- **Behavior**: Replaces saved authored data under its current revision. Native saves accept an optional non-empty `folder` (defaults to the project's existing folder or `"General"` on new projects; passing `folder` on a managed target fails with `unsupported_target_operation`), authoritatively compile structured `prompt_spec` clips, and attach `prompt_warnings` whenever structured boxes/layers have lint warnings (including `non_camera_field_camera_leak` and `summary_camera_leak`). Reread on `409` revision or busy conflicts; no automatic merge.

#### `h3_register_workflow`
- **Safety**: `WRITE`, `IDEM`
- **Parameters**: `target` (native), `workflow_json` (`{ui, api}`), `expected_revision?`
- **Routes**: `POST /h3c/agent/projects/register`
- **Behavior**: Registers an explicit native `{ui, api}` workflow snapshot; existing saved targets require their current revision.

#### `h3_export_workflow`
- **Safety**: `RO`, `IDEM`
- **Parameters**: `target` (managed), `mode` (`fork` | `attached`, default `fork`)
- **Routes**: `GET /h3c/api/v1/projects/{project_id}/workflow`
- **Behavior**: Exports an editable ComfyUI workflow JSON string from a managed project (`fork` isolates native edits; `attached` shares managed state).

#### `h3_project_export_json`
- **Safety**: `RO`, `IDEM`
- **Parameters**: `project_id`
- **Routes**: `GET /h3c/projects/{id}/export`
- **Behavior**: Exports a lightweight `h3c-project-json` archive (metadata, `timeline`, `bible`, `story_settings`; zero media bytes).

#### `h3_project_export_archive`
- **Safety**: `WRITE`, `IDEM`
- **Parameters**: `project_id`, `destination` (workspace-contained `.h3c-archive.zip` path), `include_archived_takes` (default `false`)
- **Routes**: `GET /h3c/projects/{id}/export-archive`
- **Behavior**: Streams a self-contained `.h3c-archive.zip` project backup containing `archive_manifest.json`, `project.json`, sequence media/manifests (excluding `.latent_cache`; automatically bundling `takes/` folders referenced by active timeline `source_take`, `audio_source_take`, `freeze.source_take`, and `patch.source_take` pointers even when `include_archived_takes=false`, while excluding unreferenced historical takes unless `include_archived_takes=true`, and recording any unresolved take references in `archive_manifest.json` under `missing_takes` and `missing_assets`), and referenced external audio tracks, reference images, stills, and scene maps directly to `destination` and returns `{project_id, include_archived_takes, path, sha256, size, content_type}`.

#### `h3_export_dataset`
- **Safety**: `DESTRUCTIVE`
- **Parameters**: `project_id?` (single project), `project_ids?` (list of project IDs for multi-project corpus), `folder?` (Library folder name for multi-project corpus; supply exactly one of `project_id`, `project_ids`, or `folder`), `output_dir?` (relative or contained path under host `output/h3_datasets`), `min_rating` (`0`–`5`, default `0`), `required_tags?` (list of strings), `excluded_tags?` (list of strings), `active_only` (default `false`), `continuation_only` (default `false`), `include_lineage_parents` (default `true`; automatically pulls missing immediate `carried_from` parents as context-only `sample_role: "lineage_parent"` records without video/overlap sidecars), `include_kinds?` (list of `box` | `bridge` | `layer` | `patch`; default `["box", "layer"]`), `include_partial_patches` (default `false`), `include_video` (default `true`), `include_overlap` (default `true`), `link_mode` (`hardlink` | `copy`, default `hardlink`), `overwrite` (default `false`), `dry_run` (default `false`; preview counts, lineage pair counts, splits, and skip reasons without writing files), `test_fraction` (`0.0`–`0.5`, default `0.25`, used for corpus exports), `split_seed` (int, default `42`, used for corpus exports)
- **Routes**: `POST /h3c/projects/{id}/export-dataset`, `POST /h3c/datasets/export`
- **Behavior**: Exports a curated training dataset bundle (`.safetensors` video/audio latents, optional played `.mp4` and `_overlap.mp4` sidecars, deterministic `manifest.jsonl`, and `dataset.json` metadata) from rated active segments and archived takes under sorted sequence read locks without decoding latents or re-encoding video. Validates `.safetensors` headers, tensor offsets, and `"video"` tensor presence, prefers each take's recorded render-time prompt over edited timeline text, excludes bridge and partial-window patch takes (`latent_is_full_clip=false`) by default, preserves `sample_role` (`"primary"` or context-only `"lineage_parent"`), `kind`, `latent_is_full_clip`, `trim_in`/`trim_out`/`trim_start_frames` when present, validated `prompt_spec` JSON when matching, `carried_from` lineage, `context_frames`, `played`, `rating`, `tag`, and `generation` provenance, and reports `lineage_parent_count`, `verified_pair_count`, and `orphaned_continuation_count` in `dataset.json` counts and export/dry-run response payloads. For multi-project (`project_ids`) or Library folder (`folder`) corpus exports, packages all target projects into one atomic `h3c-dataset-v1` bundle with safe sequence-prefixed `sample_id` values, per-record `project_id`/`sequence`/`split` fields, and deterministic sequence-level `train`/`test` splits assigned across populated sequences (keeping pulled-in parents in their child's sequence split); folder mode skips unrendered projects without a sequence directory (reporting them in `skipped_projects`), refuses path traversal and non-empty directory overwrites unless `overwrite=true`, and supports `dry_run=true` for zero-write previews.

#### `h3_project_import_json`
- **Safety**: `WRITE`
- **Parameters**: `archive_json`, `timeline_node` (default `"1"`), `folder?` (optional non-empty Library folder name; defaults to archive `folder` or `"General"`)
- **Routes**: `POST /h3c/projects/import`
- **Behavior**: Imports a lightweight `h3c-project-json` archive into a new independent native project (placed in `folder` when given, otherwise the archive's `folder` or `"General"`) and returns its new native target.

#### `h3_project_import_archive`
- **Safety**: `WRITE`
- **Parameters**: `archive_path` (workspace-contained `.h3c-archive.zip` path), `timeline_node` (default `"1"`), `folder?` (optional non-empty Library folder name; defaults to archive `folder` or `"General"`)
- **Routes**: `POST /h3c/projects/import-archive`
- **Behavior**: Streams a `.h3c-archive.zip` upload via multipart form data, validates archive entries against path traversal and symlinks, restores sequence files and external assets with rewritten paths into a non-colliding sequence folder, saves the new independent native project (rolling back all files and SQLite rows on failure), and returns `{project, summary, target}`.

#### `h3_project_manage`
- **Safety**: `DESTRUCTIVE`
- **Parameters**: `action` (`duplicate` | `delete`), `project_id`, `title?`, `delete_media` (default `false`), `timeline_node` (default `"1"`), `expected_revision?`
- **Routes**: `POST /h3c/projects/{id}/duplicate`, `DELETE /h3c/projects/{id}`
- **Behavior**: Duplicates a native project (and its sequence folder) into an independent project, or permanently deletes a native project (optionally removing sequence media when `delete_media=true`).

#### `h3_checkpoints`
- **Safety**: `DESTRUCTIVE`
- **Parameters**: `action` (`save` | `restore` | `diff` | `cherry_pick` | `delete`), `project_id`, `name?`, `kind` (`manual` | `auto` | `pre_destructive`, default `"manual"`, for `save`), `checkpoint_id?`, `target?`, `expected_revision?` (native `{project, snapshot}` dict for `save`; integer project revision or native `{project, snapshot}` dict for `cherry_pick`), `selection?` (dict required for `cherry_pick` with keys `clips`, `clip_modes`, `story`, `cast`, `cast_style`, `bridges`), `current_timeline?` (dict or JSON string override for `diff` / `cherry_pick`), `current_active_takes?` (dict for `diff`), `snapshot_active_takes?` (dict for `diff`), `context_frames?` (int >= 5, default `39`, for `cherry_pick`), `save` (bool, default `true`, for `cherry_pick`; pass `false` to preview the merged timeline without saving), `client_id?` (optional client ID forwarded on `cherry_pick` save)
- **Routes**: `POST /h3c/projects/{id}/checkpoints`, `POST /h3c/projects/{id}/checkpoints/{cid}/restore`, `POST /h3c/projects/{id}/checkpoints/{cid}/diff`, `POST /h3c/projects/{id}/checkpoints/{cid}/cherry-pick`, `DELETE /h3c/projects/{id}/checkpoints/{cid}`
- **Behavior**: Saves a lightweight JSON checkpoint (`manual`, `auto`, or `pre_destructive`; referencing active takes by immutable `created` ID, zero file copies; deduplicates identical timed `auto` saves and prunes oldest `auto`/`pre_destructive` rows per project while keeping all `manual` checkpoints), atomically restores a checkpoint in-place (auto-saving a `"Before restore"` `pre_destructive` safety checkpoint first), computes a structured clip/story/cast/bridge diff (`action="diff"`), selectively cherry-pick restores chosen clips, story, cast, or bridges (`action="cherry_pick"`, saving under optional `expected_revision` or previewing with `save=false`), or deletes a saved checkpoint.

#### `h3_backup_settings`
- **Safety**: `WRITE`, `IDEM`
- **Parameters**: `action` (`get` | `update`, default `"get"`), `enabled?` (bool), `interval_minutes?` (int 1..120), `max_auto_backups?` (int 1..100), `pre_destructive_enabled?` (bool)
- **Routes**: `GET /h3c/projects/backup-settings`, `POST /h3c/projects/backup-settings`
- **Behavior**: Reads or updates global automatic project backup preferences stored in `studio_settings` (`enabled`, `interval_minutes`, `max_auto_backups`, `pre_destructive_enabled`).

### Library Manager tools

#### `h3_library_search`
- **Safety**: `RO`, `IDEM`
- **Parameters**: `q` (default `""`), `view` (`active` | `pinned` | `archived` | `trash` | `duplicates` | `empty` | `all`, default `active`), `folder` (default `""`), `sort` (`updated` | `created` | `title` | `clips` | `size`, default `updated`), `direction` (`asc` | `desc`, default `desc`), `include_projects` (default `true`), `compute_total` (default `false`)
- **Routes**: `GET /h3c/library/projects`
- **Behavior**: Searches and filters saved Studio projects using SQLite FTS, views, folders, duplicate/empty detection, per-project sequence `disk_bytes`, deduplicated workspace `total_disk_bytes` (`null` while any workspace sequence is uncached), and sort order (including `sort="size"`). Pass `include_projects=false` for a fast folder-first summary (`projects: []`, `default_folder: "General"`, `total_disk_bytes`, view `counts`, and per-view `folders` counts without reading per-project manifests), pass `compute_total=true` (optionally with `include_projects=false`) to warm the workspace disk-usage cache across all sequences and return a populated `total_disk_bytes`, then expand one folder with `folder="<name>"` and `include_projects=true`.

#### `h3_library_update_meta`
- **Safety**: `WRITE`, `IDEM`
- **Parameters**: `project_id`, `title?`, `folder?` (must be non-empty when supplied), `pinned?`, `archived?`
- **Routes**: `POST /h3c/library/projects/{id}/meta`
- **Behavior**: Updates Library Manager metadata (`title` performs bidirectional rename syncing `timeline.story.title` and project revision, non-empty `folder` since every project belongs to a folder defaulting to `"General"`, `pinned`, `archived`).

#### `h3_library_lifecycle`
- **Safety**: `DESTRUCTIVE`
- **Parameters**: `action` (`archive` | `unarchive` | `trash` | `restore` | `duplicate` | `delete` | `move`), `project_ids` (list of IDs), `folder` (default `""`; must be non-empty when `action="move"`), `delete_media` (default `false`)
- **Routes**: `POST /h3c/library/projects/{id}/trash`, `POST /h3c/library/projects/{id}/restore`, `POST /h3c/library/projects/{id}/duplicate`, `POST /h3c/library/projects/{id}/delete`, `POST /h3c/library/bulk`
- **Behavior**: Performs single-project or bulk Library lifecycle actions (archive/unarchive, soft trash/restore, duplicate, move to a non-empty folder, or permanent delete with optional `delete_media`).

#### `h3_library_folders`
- **Safety**: `DESTRUCTIVE`
- **Parameters**: `action` (`create` | `rename` | `delete`), `name`, `new_name` (default `""`), `move_to` (default `""`; destination folder when `action="delete"`, defaults to `"General"`)
- **Routes**: `POST /h3c/library/folders`
- **Behavior**: Creates, renames, or deletes a Library Manager folder. The default `"General"` folder is protected and cannot be renamed or deleted; deleting a custom folder moves its projects to `move_to` (or `"General"` when omitted) and returns updated folder counts.

#### `h3_media_pool_list`
- **Safety**: `RO`, `IDEM`
- **Parameters**: `project_id`, `q` (default `""`), `kind` (`all` | `video` | `audio` | `still` | `cast` | `unused`, default `all`), `bin_id` (default `""`), `unused_only` (default `false`), `sync` (default `true`)
- **Routes**: `GET /h3c/projects/{id}/media-pool`
- **Behavior**: Lists a project's dockable Media Pool bins (auto-migrating existing projects into the default `"Master"` bin on first load) and unified assets (imported video, audio clips, stills/plates/guides/candidates, and linked workspace Cast assets) with search, type/bin filters, and live timeline usage counts.

#### `h3_media_pool_bins`
- **Safety**: `DESTRUCTIVE`
- **Parameters**: `project_id`, `action` (`create` | `rename` | `nest` | `delete`), `bin_id` (default `""`), `name` (default `""`), `new_name` (default `""`), `parent_id?`
- **Routes**: `POST /h3c/projects/{id}/media-pool/bins`
- **Behavior**: Creates, renames, nests (with cycle rejection), or deletes custom project Media Pool bins. The `"Master"` bin is protected; deleting a custom bin moves its child assets to `"Master"` without deleting media files on disk.

#### `h3_media_pool_assets`
- **Safety**: `DESTRUCTIVE`
- **Parameters**: `project_id`, `action` (`index` | `sync` | `move` | `remove`), `bin_id` (default `""`), `asset_ids?`, `asset_id` (default `""`), `assets?`
- **Routes**: `POST /h3c/projects/{id}/media-pool/assets`, `POST /h3c/projects/{id}/media-pool/assets/move`, `DELETE /h3c/projects/{id}/media-pool/assets/{asset_id}`
- **Behavior**: Indexes staged uploads into a target bin (`index`), refreshes the pool from timeline and linked Cast media (`sync`), moves one or more assets between bins (`move`), or removes an index entry (`remove`) without deleting files on disk.

### Timeline & render tools

#### `h3_timeline_status`
- **Safety**: `RO`, `IDEM`
- **Parameters**: `target`, `expected_revision?`
- **Routes**: `POST /h3c/timeline/status`, `GET /h3c/api/v1/projects/{project_id}`
- **Behavior**: Inspects box, bridge, layer, patch, seam-warning (including `stale_loop` and `loop_tail_trimmed`), flatten-eligibility, seamless loop summary (`status.loop`: `{enabled, box_index, box_id, source_box_index, source_box_id, source_kind, ready, stale, trim_active, reason, preview}` plus per-box `loop_to_start` on the last clip), disabled-clip status (`status: "disabled"`, with `rendered: true` when a fresh take exists, on standalone disabled clips, their layers, and disabled-adjacent bridges; transitive disabled prerequisites keep their render status with `disabled_prerequisite: true` and `prerequisite_reason`), and media export status in a consistent shape across managed and native projects.

#### `h3_timeline_regeneration`
- **Safety**: `RO`, `IDEM`
- **Parameters**: `target` (native), `expected_revision`, `box`
- **Routes**: `POST /h3c/timeline/regeneration`
- **Behavior**: Runs read-only continuity/overlap preflight for regenerating one native box and returns affected downstream work plus a `{box, fingerprint}` rebuild receipt when confirmation is required.

#### `h3_timeline_edit`
- **Safety**: `WRITE`
- **Parameters**: `target`, `expected_revision`, `operations` (non-empty list of typed `TimelineOperation` objects), `ripple_markers` (bool, default `true` — automatically ripples/re-anchors `timeline.markers[]` across `upsert_box`, `delete_box`, `trim_box`, `split_box`, and `freeze_frame` edits, drops markers on deleted clips when no underlying multi-track clip survives, and clamps markers to `[0, max(0, total_frames - 1)]`; pass `false` to keep absolute frames while still enforcing end-of-sequence bounds clamping)
- **Routes**: `POST /h3c/agent/projects/read`, `POST /h3c/agent/projects/save`, `POST /h3c/patches/mask-from-boxes`, `GET /h3c/api/v1/projects/{project_id}`, `PUT /h3c/api/v1/projects/{project_id}`, `POST /h3c/api/v1/projects/{project_id}/clips/{clip_id}/extend`
- **Behavior**: Revision-checked, `uint64`-seed-safe NLE, Structured Prompt JSON (`prompt_spec`), Join Bridges, Cut Transitions / J-L Audio Split Edits, Cast/Bible, Story, and settings editor that preserves unknown metadata, automatically manages required `timeline.requires` feature flags (`clip-edits-1`, `video-layers-1`, `scene-map-1`, `join-bridges-1`, `cut-transitions-1`, `structured-prompts-1`, `clip-loras-1`, `audio-mix-1`, `box-audio-windows-1`), runs a unified post-mutation reconciliation pass after every structural clip operation (`upsert_box`, `delete_box`, `trim_box`, `extend_clip`, `retime_box`, `split_box`, `freeze_frame`) to resolve same-track overlaps, clamp or drop invalid `overlap_switches`, prune orphaned or non-fresh `bridges` and `cut_transitions`, prune stale `audio_clips[].box_windows.by_box`, reconcile Cast Memory `bible.entities[].pins[]` and `looks[].from` on `delete_box`, clean `loop_to_start`, and sync `requires` (attaching an optional `reconciliation` response field with `overlap_switches.{clamped,dropped}`, `bridges.dropped`, `cut_transitions.dropped`, `audio_windows.{pruned_boxes,unlocked}`, and `cast_memory.{pins_removed,looks_rebased,looks_dropped}` whenever entries are reconciled, and omitting it otherwise), and surfaces `prompt_warnings` on native saves whenever structured boxes/layers trigger lint warnings. Author new or advanced-mode clips as `prompt_spec` v1 via `set_prompt_spec`/`patch_prompt_spec` (keeping ALL camera/framing/lens/focus/bokeh wording strictly inside `shots[].composition` and `shots[].camera_chain`). Supported `operations[].op` values:
  - `set_settings` (`settings`, including `pin_target_audio` and Timeline node settings)
  - `set_chain_settings` (`chain_settings`, sparse Timeline-level long-chain keys: `context_noise`, `continuation_guide` [`true | false | "auto"`], `audio_feather` [`0..16`], `audio_continuation` [`"freeze" | "guide"`], `vae_calibrator_strength` [`0.0..1.0`, default `0.0`], `video_slices` [`["video1", ...]`]; setting a default or `null` omits the key)
  - `set_loop` (`loop` boolean, optional `box_id` or `box_index` defaulting to the last clip — sets/clears `loop_to_start` on the last clip only, rejecting non-last, imported, freeze-frame, or multi-layer last clips, and omitting `loop_to_start` when `false`)
  - `upsert_box` (`box_id`, `box` including optional last-clip `loop_to_start`, visual memory mode `memory` in `off` | `scene` | `scene_tail` | `cast` | `framepack` | `selected`, optional `prompt_spec`, optional non-destructive `disabled` bool under `clip-edits-1` omitted when `false`, and optional visual-only `color` label as a `#RRGGBB` hex string normalized to uppercase — pass `""` or `null` to clear and omit `color` without invalidating `layout_key()` or adding `requires`, `seed?`, `index?`), `delete_box` (`box_id`) — automatically strips `loop_to_start` from any box that ceases to be the last clip; rejects a conflicting raw `prompt` write onto an existing `prompt_spec`-backed box with `400 invalid_arguments` unless `prompt_spec` is updated or detached (exact-match compiled `prompt` passes idempotently)
  - `trim_box` (`box_id`, `trim_in?`, `trim_out?`, `clear_trim_out?`)
  - `extend_clip` (`box_id?` or `box_index?`, `direction`: `head` | `tail`, `delta_frames` `>= 1`, `snap_mode?`: `grid` | `exact` [default `grid`], `context_frames?` on `17k + 5` [e.g. `22` | `39` | `90` | `141`], `ripple?` boolean [default `true`], `carry_audio?` boolean, `audio_continuation?`: `freeze` | `guide`, `audio_feather?` `0..16`, `halo_ticks?` `0..128` [default `40`], `extend_prompt?`, `seed?`) — Premiere-Pro-style bidirectional NLE Generative Extend (also exposed directly for managed REST clients at `POST /h3c/api/v1/projects/{project_id}/clips/{clip_id}/extend`): uncovers existing non-destructive `trim_in` / `trim_out` handles first (`handle_reveal`), and when extending beyond rendered frames (`tail`) or before raw frame 0 on a fresh clip (`head`) prepares a phase-grid-aligned `box.generative_extend` continuation (`tail_continuation`) or reverse-anchored precursor (`head_precursor` suffix-pinned via `build_ending` + lossless token stitch) plan while rippling downstream same-track clips and markers (or validating track gaps when `ripple=false`) and shifting clip-local patches/plate changes/memories by `head_frame_shift` (`17 * j`) on head pre-extend
  - `retime_box` (`box_id`, `speed?` float `0.25..4.0` default `1.0`, `reverse?` bool default `false`, `audio_pitch_preserve?` bool default `true`, `reset_retime?` bool) — non-destructively sets constant clip speed, reverse playback, and pitch-preserved FFmpeg `atempo` vs varispeed audio retiming under `clip-edits-1` without altering `layout_key()` or re-running H3 diffusion (rejected on `freeze` clips; defaults are omitted on save)
  - `reframe_box` (`box_id`, `crop_x?` float `-1.0..1.0` default `0.0`) — non-destructively sets or clears per-clip horizontal pan anchor `crop_x` under `clip-edits-1` for social aspect reframing (`center_crop`, `fit_letterbox`, `fit_blur_bg`) without altering `layout_key()` or triggering clip regeneration (passing `0.0` or omitting `crop_x` clears and omits it on save)
  - `split_box` (`box_id`, `frame`, `new_box_id?`, `source_take?`, `seed?`) — transfers `loop_to_start` from `left` to `right` when splitting a looped last clip
  - `freeze_frame` (`box_id`, `freeze` or `frame` + `source_take`, `new_box_id?`, `index?`)
  - `add_patch` (`box_id`, `patch` including optional `spatial_mask` `{file, feather_px?, invert?, bbox?, keyframes?}`, `visual_boxes` [1..8 normalized keyframed Stage boxes `{id: 1..8, intent: "change"|"keep", note?, keyframes: [{frame, bbox, visible}]}`], and `lock_to_boxes` boolean on `ai_chunk`/`keyframe_chunk`; when `lock_to_boxes=true` without an explicit `spatial_mask`, auto-compiles `spatial_mask` from `"change"` boxes via `POST /h3c/patches/mask-from-boxes` using project `settings.width`/`height`, rejecting `"keep"`-only boxes or `audio_patch`; active video patches with non-null `spatial_mask` may overlap temporally and composite bottom-to-top in `box.patches` order while full-frame video patches and all audio-channel patches remain strictly non-overlapping, returning `400 invalid_arguments` on conflict), `update_patch` (`box_id`, `patch_id`, `patch` — setting `lock_to_boxes=false` without a new `spatial_mask` on a box-locked patch clears `spatial_mask` to `null` while preserving `visual_boxes`, and rejects with `400 invalid_arguments` if clearing `spatial_mask` creates a video-channel conflict with another overlapping active patch), `remove_patch` (`box_id`, `patch_id`)
  - `add_marker` (`marker`), `remove_marker` (`marker_id`)
  - `upsert_layer` (`box_id`, `layer_id`, `layer`, `switch?`), `remove_layer` (`box_id`, `layer_id`) — enforces the same `400 invalid_arguments` write-conflict guard if a differing raw `prompt` is sent onto an existing `prompt_spec`-backed layer without updating or detaching `prompt_spec`
  - `upsert_audio_clip` (`audio_clip` — uploaded clips with `file` auto-allocate `@audio4+` when `slot` is omitted and reject new uploads on wired `@audio1..3`; `"through_bridges": true` keeps the recording running while inserted bridges play and adds `audio-through-bridges-1` to `requires`; changing placement/source [`start`, `source_start`, `duration`, `file`, `slot`] on a locked clip auto-unlocks `box_windows` unless a valid replacement `box_windows` is supplied [invalid payloads fail with `invalid_arguments`], passing `box_windows: null` unlocks explicitly, non-placement edits preserve `box_windows`, and `box-audio-windows-1` in `requires` is synced automatically — absent `box_windows` plays across the full placed span while a locked clip with empty `by_box: {}` plays silent until unlocked or rebound; optional per-clip mixing fields `gain_db` [`-60..+24`, default `0`], `fade_in_sec` [`>= 0`], `fade_out_sec` [`>= 0`, with `fade_in_sec + fade_out_sec <= duration`], `volume_keyframes` [sorted list of up to 256 `{"t_sec": 0..duration, "gain_db": -60..+24}` clip-elapsed source-time automation points evaluated per window across inserted bridges and reversed `box_windows`; updating `source_start` or `duration` without explicit `volume_keyframes`/`fade_*` overrides auto-rebases/prunes keyframes and clamps fades proportionally; pass `[]` or `null` to clear], `muted` [bool], and `solo` [bool] automatically manage `audio-mix-1` in `requires`), `remove_audio_clip` (`audio_clip_id?` or `audio_slot?`)
  - `set_scene_map` (`box_id`, `scene_map`)
  - `upsert_cast_entity` (`entity_id?`, `name?`, `kind?`: `character` | `place` | `prop`, `description?`, `voice?`, `pictures?`, `looks?`) — creates or updates an entity in `timeline.bible.entities`, auto-allocating `e{next}` and incrementing `bible.next` on insert while preserving unspecified fields on update
  - `remove_cast_entity` (`entity_id?` or `name?`) — removes an entity from `timeline.bible.entities` and cleans stale references from every box's `cast` and `schedule`
  - `set_bible_style` (`style_look`) — sets canonical visual style at `timeline.bible.style.look`
  - `set_box_cast` (`box_id`, `cast` mapping subject labels to bible entity IDs, `merge` default `false`, `promote_memory` default `true` auto-promoting `"scene"`/unset `memory` to `"cast"` when non-empty)
  - `set_box_schedule` (`box_id`, `schedule`: `{entities: [entity_ids], place?: entity_id | null}` or `null` to clear, `promote_memory` default `true`)
  - `set_story` (`story_patch` merging validated fields into `timeline.story`: `title`, `premise`, `rules`, `format`, `template`, `total_seconds` `0..600`, `pacing`: `auto` | `fast` | `balanced` | `slow`, `clip_count` `0..100`, `dialogue_mode`: `auto` | `none` | `minimal` | `dialogue`, `dialogue_language`, `audio_mood`, `prompt_detail`: `standard` | `advanced`, `continuity_notes`, `idea_images`)
  - `upsert_bridge` (`box_id?` or `box_index?`, optional shorthand `bridge` dict merged with explicit overrides: `bridge_mode?`: `insert` | `flf2va` | `edit`, `bridge_frames?` (`12` | `29` | `46` for `insert`, `10..120` with `17k + 3` presets `20` | `37` | `54` | `71` | `88` for `flf2va`), `left_frames?` and `right_frames?` (`>= 1` each, `left_frames + right_frames` in `10..120` with `17k + 12` presets `12` | `29` | `46` | `63` | `80` | `97` | `114` for `edit`, defaulting to `14` / `15`), `seed?`, `bridge_prompt?`, `bridge_camera?` (`{movement_id?, variant_id?, movement?, direction?, speed?: "" | slow | normal | fast, amplitude?: "" | small | normal | large, secondary_movement_id?, secondary_variant_id?, secondary_movement?, secondary_direction?}` — hard 2-axis cap across the 30-archetype physical-axis catalog; rejects orphan `secondary_direction`, `secondary_variant_id` without `secondary_movement_id`, `secondary_*` without primary, static+motion, dual body rigs, rig+translation, or shared physical axis clashes with `400 invalid_arguments`), `seam_mode?`: `auto` | `motion_blur` | `rack_focus` | `foreground_pass` (`flf2va` and `edit` only), `bridge_audio_mode?`: `keep_original` | `regenerate` (`edit` only, default `keep_original`), `bypass?` boolean) — enforces the cut-seam precondition (`cut: true` with an abutting same-track predecessor) and frame/loop bounds, preserves `uint64` seeds, and automatically adds `"join-bridges-1"` to `timeline.requires` when needed (omitted on pure legacy `insert` bridges)
  - `remove_bridge` (`box_id?` or `box_index?`) — removes the bridge targeting that cut while leaving `cut: true` intact and pruning `"join-bridges-1"` from `timeline.requires` when no remaining bridge needs it
  - `upsert_cut_transition` (`box_id?` or `box_index?`, optional shorthand `cut_transition` dict merged with explicit overrides: `transition_type?`: `none` | `cross_dissolve` | `dip_to_black` | `dip_to_white` | `wipe`, `transition_frames?` `0..72`, `wipe_direction?`: `left` | `right` | `up` | `down` (`wipe` only), `audio_offset?` `-72..72` (negative = J-cut, positive = L-cut), `audio_crossfade?` `0..72`, `bypass?` boolean) — creates or updates a deterministic CPU-only visual cut transition and/or independent J/L audio split edit on a `cut: true` seam with an abutting same-track predecessor without changing `Box` fields or triggering GPU re-renders; enforces the conflict rule against active (non-bypassed) AI Join Bridges on the same cut (bypassing either resolves the conflict) and automatically manages `"cut-transitions-1"` in `timeline.requires`
  - `remove_cut_transition` (`box_id?` or `box_index?`) — removes the cut transition targeting that cut while leaving `cut: true` intact and pruning `"cut-transitions-1"` from `timeline.requires` when no remaining cut transitions exist
  - `set_prompt_spec` (`box_id`, `layer_id?`, `prompt_spec`: v1 structured prompt JSON object with `version: 1` and non-empty `shots[]`, where each `shots[].camera_chain` optionally accepts 2-axis secondary camera fields `secondary_movement_id`, `secondary_variant_id`, `secondary_movement`, `secondary_direction`) — sets `prompt_spec` on the target box or layer and adds `"structured-prompts-1"` to `timeline.requires`; the host save endpoint authoritatively validates and compiles `prompt` into clean label-free MiniMax-H3 prose (including compound 2-axis camera clauses)
  - `patch_prompt_spec` (`box_id`, `layer_id?`, `prompt_spec_patch`) — deep-merges partial updates into top-level fields (`advanced`, `mode`, `task_types`, `subject_definitions`, `summary`, `retention_analysis`, `alignment`, `style`, `overall_soundscape`, `non_diegetic_music`) and per-shot `shots[]` keyed by `number` (`composition`, `subject_state`, `action_chain`, `camera_chain` including optional `secondary_movement_id`/`secondary_variant_id`/`secondary_movement`/`secondary_direction`, `environment_feedback`, `lighting`, `continuity`, `dialogue`, `scene_sound`, `style`, `start_ms`, `transition`) without clobbering untouched sibling fields; rejects raw-only boxes/layers with `400 invalid_arguments` (use `h3_prompt_convert` + `set_prompt_spec` first)
  - `detach_prompt_spec` (`box_id`, `layer_id?`, `carry_ms?` `>= 0`) — removes `prompt_spec` while keeping the compiled `prompt` text intact for freehand editing (when `carry_ms > 0` on a continuing multi-shot clip, shifts `[Shot 2+]` `At MM:SS.mmm,` timestamps forward by `carry_ms` into raw generation-clock time, matching Studio UI detach), pruning `"structured-prompts-1"` from `timeline.requires` when no remaining box or layer carries `prompt_spec`
  - `set_box_loras` (`box_id`, `lora_overrides`: list of `{name, strength_model, strength_clip?, enabled?}` or `[]` to clear) — sets or clears per-clip LoRA overrides without affecting other clips (`H3C_ClipLoraRouter` applies `strength_model` to the video model, while `H3C_Timeline` patches a cloned `clip` with `strength_clip` for positive prompt encoding; upstream negative conditioning encoded outside `H3C_Timeline` is unaffected), automatically adding or pruning `"clip-loras-1"` in `timeline.requires` (also accepted on `upsert_box` inside `box.lora_overrides`)
  - `set_track_lock` (`track_id`, `locked` boolean) — locks or unlocks a video, audio, or text track (`locked: true` persisted on the track object, omitted when `false`); mutating a locked track's clips (`boxes`), `bridges`, `cut_transitions`, `overlap_switches`, `audio_clips`, `reference_replacements`, `text_lanes`, removing a Cast entity referenced by a locked clip (`remove_cast_entity`), or deleting/reordering/renaming a locked track is rejected with `409 track_locked` until unlocked (while `muted`/`solo` audio auditioning remains permitted)

#### `h3_plan_video`
- **Safety**: `RO`, `IDEM`
- **Parameters**: `target`, `expected_revision`, `selection` (`VideoSelection`: `kind`: `all` | `boxes` | `bridges` | `layers` | `patches` | `flatten`, `ids?`, `rerender?`, `rebuild_continuity?`, `defer_full_video?`, `include_outdated?`, `unfreeze_ending?`, `keep_seeds?`), `server_batch` (default `false`)
- **Routes**: `POST /h3c/api/v1/projects/{project_id}/plan`, `POST /h3c/timeline/prepare`, `POST /h3c/timeline/regeneration`, `POST /h3c/timeline/batch-plan`
- **Behavior**: Inspects render dependencies, reuse, continuity preflight, and `plan_sha256` without queueing GPU work. Managed projects support `all`, `boxes`, and `bridges` (layers, patches, GPU flatten, `unfreeze_ending`, and `keep_seeds` are native-only; managed `all` already includes outdated units and ignores `include_outdated`). `kind="all"` includes active `insert`, `flf2va`, and `edit` bridges while skipping legacy `replace` bridges, `bypass: true` bridges, standalone `disabled: true` clips, their video layers, and disabled-adjacent bridges; any disabled clip transitively required by an enabled clip (via `cut: false` continuation, visual memory, `loop_to_start`, or `source_take`/`audio_source_take`/`freeze`) is preserved as a render prerequisite (`disabled_prerequisite: true` in native status/batch-plan, `prerequisite_only: true` with `prerequisite_reason` in managed plans, excluded from playback `total_frames`/`splice_ranges`), while explicit `kind="boxes"` / `kind="bridges"` can still target disabled clips, disabled-adjacent bridges, or bypassed bridges on demand. On native targets, `kind="all"` with `include_outdated=true`, `rerender=true`, or `server_batch=true` calls `POST /h3c/timeline/batch-plan` (passing `include_all=true` when `rerender=true`) to compute canonical batch order, attaches a `batch_plan` summary (`total_steps`, `outdated_count`, `rendered_count?`, `steps`, `affected_replacements`, `skip_outdated_blocked`, plus `preflight_warnings` and `preflight_summary` whenever returned by `POST /h3c/timeline/batch-plan`) included in `plan_sha256`, and skips blocking regeneration preflight when the first step sets `unfreeze_ending=true` (or when `server_batch=true`). Passing `rerender=true` on native `kind="all"` selects all eligible rendered clips, video layers, and active non-replacement bridges in canonical order (with `unfreeze_ending=true` on consecutive continuations), and `keep_seeds=true` stamps `keep_seed=true` on box/layer steps so clips in `randomize` seed mode keep their current seeds (preserving `H3C_DiskCache` hits on second-pass re-renders). When `server_batch=true`, `include_outdated=false`, and `rerender=false`, `batch-plan` is called with `selected_outdated=[]` so `batch_plan.steps` lists unrendered items only (excluding `forced_outdated` and legacy `replace` bridges) and `plan.blocked` reflects `skip_outdated_blocked.blocked`. `server_batch=true` requires `target.kind="native"` and `selection.kind="all"`. On native `kind="boxes"`, `unfreeze_ending=true` generates a fresh ending without freezing to the continuing follower (cannot be combined with `rebuild_continuity`).

#### `h3_vram_estimate`
- **Safety**: `RO`, `IDEM`
- **Parameters**: `prompt?` (ComfyUI API prompt graph object), `partial_execution_targets?` (list of output node IDs), `workload?` (`{step_count?, total_frames?, max_clip_frames?, fps?, is_video?, vae_chunking?}`), `timing?` (`{ms_per_step?, steps_per_clip?, total_steps?, ms_per_frame?}`)
- **Routes**: `POST /h3c/timeline/vram/estimate`
- **Behavior**: Advisory read-only pre-render VRAM and duration check. Reports live GPU free/total VRAM (`telemetry_available`, `free_vram_bytes`, `raw_free_vram_bytes`, `total_vram_bytes`), estimated peak VRAM and safety margin, OOM risk tier (`safe` | `tight` | `high_risk` | `unknown`), resident local story LLM status (`local_llm_resident`, `local_llm_model`), estimated duration (`estimated_duration_ms`, or `null` without timing history), and recommended mitigations without blocking or queueing GPU work. Degrades gracefully to HTTP 200 with `telemetry_available: false` and `risk: "unknown"` when GPU telemetry is unavailable.

#### `h3_render_video`
- **Safety**: `WRITE`, `IDEM`
- **Parameters**: `target`, `expected_revision`, `request_key`, `plan_sha256`, `selection` (`VideoSelection`: `kind`: `all` | `boxes` | `bridges` | `layers` | `patches` | `flatten`, `ids?`, `rerender?`, `rebuild_continuity?`, `defer_full_video?`, `include_outdated?`, `unfreeze_ending?`, `keep_seeds?`), `takes_count` (1–10, default `1`), `server_batch` (default `false`)
- **Routes**: `POST /h3c/api/v1/projects/{project_id}/jobs`, `GET /h3c/projects/{id}`, `GET /h3c/timeline/batches`, `POST /h3c/timeline/batches`, `POST /prompt`
- **Behavior**: Submits approved video render work under a permanent `request_key` and reviewed `plan_sha256`. Native renders with `server_batch=false` submit one unit (or `takes_count` unique-seed runs with idempotent child keys) and return durable job handle(s); continuity rebuild receipts and transient `unfreeze_ending` flags (from `include_outdated=true` or `rerender=true` on `kind="all"`, or `unfreeze_ending=true` on `kind="boxes"`) modify only the submitted run, never the saved Timeline. With `server_batch=true` (strictly `target.kind="native"`, `selection.kind="all"`, `takes_count=1`), claims the trimmed `request_key` in the local `ReceiptStore` and reconciles existing server batches via `GET /h3c/timeline/batches?include_finished=1` plus revision-free `GET /h3c/projects/{id}?meta=1` before re-running `batch-plan` (so retries after Step 0 write-back revision/seed mutations, step progress, completion, or dropped `201` acknowledgements replay cleanly while mismatched `mode`/`project_id`/`timeline_node`/`sequence` or warm-store `plan_sha256` still raise `idempotency_conflict`), submits new batches via `POST /h3c/timeline/batches` (mode `"steps"` when `include_outdated=true` or `rerender=true`, forwarding `keep_seeds=true` when set; mode `"unrendered"` with `"next"` slots when both are false, even for 1-step plans), rejects when `include_outdated=false`, `rerender=false`, and `skip_outdated_blocked.blocked` is true, forwards `request_key` in both body and `Idempotency-Key` header (handling both `201` creation and `200` idempotent replay), and returns `JobHandle(kind="batch")`.

#### `h3_timeline_build_video`
- **Safety**: `WRITE`, `IDEM`
- **Parameters**: `target` (native or managed), `expected_revision`, `quality` (`draft` | `master`, default `draft`), `color_match` (`off` | `scene_lock` | `seam_grade`, default `off`), `loudness_preset` (`off` | `streaming_14` | `podcast_16` | `broadcast_24` | `streaming_-14lufs` | `broadcast_-23lufs` | `cinema_-27lufs`, default `off`), `declick_seams` (default `false`), `balance_clips` (default `false`), `profile?` (`h264_mp4` | `hevc_mp4` | `prores_422_mov` | `prores_422_hq_mov` | `dnxhr_mov` | `dnxhr_hq_mov` | `ffv1_mkv`), `container?` (`mp4` | `mov` | `mkv`), `video_codec?` (`h264` | `hevc` | `prores_422` | `prores_422_hq` | `dnxhr_hq` | `dnxhr_hqx` | `ffv1`), `crf?`, `video_bitrate?`, `audio_format?` (`aac` | `pcm_s24le` | `pcm_s16le` | `flac`), `audio_bitrate?`, `audio_routing?` (`replace` | `mix` | `generated_only`), `generated_gain_db?`, `soundtrack_gain_db?`, `audio_clip_protection?` (bool, default `true`), `room_tone_matching?` (bool, default `true`), `loudness_target_lufs?` (float `-36` to `-5`), `export_stems` (default `false`), `stem_format` (`wav` | `flac`, default `wav`), `export_subtitles` (default `false`), `subtitle_format` (`srt` | `vtt` | `both`, default `srt`), `subtitle_source` (`dialogue` | `timed_text` | `both`, default `both`), `subtitle_include_speakers` (default `false`), `burn_in_captions` (default `false`), `in_frame?` (int >= 0), `out_frame?` (int > `in_frame`), `aspect_preset?` (`native` | `vertical_9_16` | `square_1_1` | `portrait_4_5` | `landscape_16_9`), `framing_mode?` (`center_crop` | `fit_letterbox` | `fit_blur_bg`)
- **Routes**: `POST /h3c/timeline/video/build`, `POST /h3c/api/v1/projects/{project_id}/export`
- **Behavior**: Triggers on-demand build of a timeline's fast `draft` preview / video-so-far / partial video, final seam-blended `master` MP4, or custom PyAV mezzanine delivery video (H.264/HEVC MP4, ProRes 422 / ProRes 422 HQ / DNxHR HQ / DNxHR HQX MOV, FFV1 lossless MKV) with optional post-render CIELAB color matching (`color_match`: `off` | `scene_lock` | `seam_grade`), configurable audio bus routing (`replace`, `mix`, `generated_only`), per-bus dB gains with clipping protection, scene-scoped room-tone matching and boundary equal-power cross-bedding across same-scene cuts (isolated at `new_scene` boundaries; enabled by default with `room_tone_matching=true` across draft/master/delivery video, stem, interchange-with-stems, and continuous-latent exports — pass `room_tone_matching=false` to opt out for raw diagnostic exports), optional ITU-R BS.1770-4 / EBU R128 LUFS loudness mastering/normalization (delivery presets `streaming_14` `-14`, `podcast_16` `-16`, `broadcast_24` `-24` shared with stems/interchange, sequence-mastering presets `streaming_-14lufs`, `broadcast_-23lufs`, `cinema_-27lufs`, or custom `loudness_target_lufs` with `-1.0` dBTP ceiling, `declick_seams`, `balance_clips`, and measured `loudness`/`mastering` metadata — supported on both native and managed targets), optional lossless 24-bit WAV/FLAC stems, optional paired `.srt`/`.vtt` sidecar subtitles (`export_subtitles`), and optional Pillow-rendered burned-in open captions (`burn_in_captions`). When optional `in_frame` and `out_frame` bounds are provided together (`0 <= in_frame < out_frame <= total_frames`), exports only the `[in_frame, out_frame)` slice (validating readiness, missing media, and pending stacks only for clips overlapping that range so unrendered clips outside the range do not block export, storing the result under `delivery_video`/`track_delivery` without overwriting cached full-timeline `full_video`). When seamless looping (`loop_to_start: true` on the last clip, without trimming off the closing frame) is active on a complete sequence with > 1 total frame (and no In/Out range is active), full/draft/delivery assembly automatically trims the final duplicate wrap frame (1 timeline frame = `1/24` s, preserving interpolated 48/72 fps midpoints) and applies a 35 ms raised-cosine cyclic audio crossfade so playback wraps cleanly into Clip 1 frame 0 without a 1-frame freeze or audio click. On managed targets, snapshots verified `.mp4`/`.mov`/`.mkv`, optional `.wav`/`.flac` stem artifacts, and optional `.srt`/`.vtt` subtitle artifacts via `/h3c/api/v1/projects/{project_id}/export`.

#### `h3_delivery_queue`
- **Safety**: `WRITE`
- **Parameters**: `action` (`enqueue` | `list` | `start` | `cancel` | `retry`), `target?` (native target required for `enqueue`), `expected_revision?` (required for `enqueue`), `job_id?` (required for `cancel` and `retry`), `sequence?` (optional filter for `list` and `start`), `state?` (`queued` | `running` | `succeeded` | `failed` | `cancelled`, optional filter for `list`), `auto_start` (default `false`; starts sequential processing immediately on `enqueue` or `retry`), `jobs?` (optional list of per-job delivery override dicts for multi-job `enqueue`), plus single-job delivery options for `enqueue`: `quality` (`master` | `draft`, default `master`), `color_match` (`off` | `scene_lock` | `seam_grade`, default `off`), `loudness_preset` (`off` | `streaming_14` | `podcast_16` | `broadcast_24` | `streaming_-14lufs` | `broadcast_-23lufs` | `cinema_-27lufs`, default `off`), `declick_seams` (default `false`), `balance_clips` (default `false`), `profile?` (`h264_mp4` | `hevc_mp4` | `prores_422_mov` | `prores_422_hq_mov` | `dnxhr_mov` | `dnxhr_hq_mov` | `ffv1_mkv`), `container?` (`mp4` | `mov` | `mkv`), `video_codec?` (`h264` | `hevc` | `prores_422` | `prores_422_hq` | `dnxhr_hq` | `dnxhr_hqx` | `ffv1`), `crf?`, `video_bitrate?`, `audio_format?` (`aac` | `pcm_s24le` | `pcm_s16le` | `flac`), `audio_bitrate?`, `audio_routing?` (`replace` | `mix` | `generated_only`), `generated_gain_db?`, `soundtrack_gain_db?`, `audio_clip_protection?` (bool), `loudness_target_lufs?` (float `-36` to `-5`), `export_stems` (default `false`), `stem_format` (`wav` | `flac`, default `wav`), `export_subtitles` (default `false`), `subtitle_format` (`srt` | `vtt` | `both`, default `srt`), `subtitle_source` (`dialogue` | `timed_text` | `both`, default `both`), `subtitle_include_speakers` (default `false`), `burn_in_captions` (default `false`), `in_frame?` (int >= 0), `out_frame?` (int > `in_frame`), `aspect_preset?` (`native` | `vertical_9_16` | `square_1_1` | `portrait_4_5` | `landscape_16_9`), `framing_mode?` (`center_crop` | `fit_letterbox` | `fit_blur_bg`)
- **Routes**: `POST /h3c/timeline/delivery-queue/jobs`, `GET /h3c/timeline/delivery-queue/jobs`, `POST /h3c/timeline/delivery-queue/start`, `POST /h3c/timeline/delivery-queue/jobs/{id}/cancel`, `POST /h3c/timeline/delivery-queue/jobs/{id}/retry`
- **Behavior**: Manages the persistent SQLite-backed server-side delivery render queue (`delivery_queue_jobs`). `enqueue` validates every delivery profile, loudness target, and In/Out frame range atomically before persisting one or more jobs (invalid options fail with HTTP 400 without persisting). `start` launches the single sequential background worker that encodes queued jobs one at a time via `request_video_build` (protecting CPU/disk I/O and blocking overlapping single-flight `/h3c/timeline/video/build` calls with HTTP 409 while active). `list` inspects queued, running, and completed jobs with per-job output file metadata (surviving browser refreshes; interrupted `running` jobs recover as `failed` on server restart). `cancel` removes a queued job immediately or signals cancellation to an active encode; `retry` re-enqueues a `failed` or `cancelled` job (and optionally starts the queue when `auto_start=true`).

#### `h3_export_subtitles`
- **Safety**: `WRITE`, `IDEM`
- **Parameters**: `target` (native or managed), `expected_revision`, `format` (`srt` | `vtt`, default `srt`), `source` (`dialogue` | `timed_text` | `both`, default `both`), `include_speakers` (default `false`), `in_frame?` (int >= 0), `out_frame?` (int > `in_frame`)
- **Routes**: `POST /h3c/timeline/export/subtitles`, `POST /h3c/api/v1/projects/{project_id}/export`
- **Behavior**: Exports sequence-aligned UTF-8 SubRip (`.srt`) or WebVTT (`.vtt`) sidecar subtitle files from bound dialogue cues (`dialogue`) and/or enabled timed text (`timed_text`) without re-encoding video. Supports optional speaker prefixes (`include_speakers=true`) and optional `[in_frame, out_frame)` clipping that shifts surviving timestamps to zero relative to `in_frame / 24`. On managed targets, snapshots verified `.srt`/`.vtt` artifacts via `/h3c/api/v1/projects/{project_id}/export` (`kind: "subtitles"`).

#### `h3_import_subtitles`
- **Safety**: `WRITE`
- **Parameters**: `target` (native or managed), `expected_revision`, `content?` (UTF-8 subtitle text), `path?` (local UTF-8 `.srt`, `.vtt`, or `.json` file path; provide either `content` or `path`), `filename?`, `format` (`auto` | `srt` | `vtt` | `json`, default `auto`), `target_type` (`timed_text` | `dialogue`, default `timed_text`), `audio_slot` (default `audio1`), `recording_file?` (required for `dialogue` when not resolved from a native timeline audio clip on `audio_slot`), `existing_ids?` (list of existing dialogue cue IDs), `upload_asset` (bool, default `false`; on managed targets with `path`, also uploads the original subtitle bytes via `POST /h3c/api/v1/assets` with `kind: "whisper"`)
- **Routes**: `POST /h3c/timeline/import/subtitles`, `POST /h3c/api/v1/assets`
- **Behavior**: Parses and validates UTF-8 SubRip (`.srt`), WebVTT (`.vtt`), or Whisper JSON subtitle files into either a schema v1 `timed_text` attachment (`target_type="timed_text"`) or validated `dialogue` cues (`target_type="dialogue"`). Supports UTF-8 BOM, CRLF/LF endings, `HH:MM:SS,mmm` and `MM:SS.mmm` timestamps, multi-line cues, WebVTT headers/`NOTE`/`STYLE`/`REGION` blocks/cue settings, inline tag stripping (`<v Speaker>`, `<i>`, etc.), speaker prefix extraction (`Speaker: text` or `<v Speaker>text`) for dialogue cues, and strict rejection of reversed/negative timestamps, empty cues, or H3 control tokens (`<d>`, `<|...|>`, `<scenetrans>`, `<cutoff>`).

#### `h3_export_stems`
- **Safety**: `WRITE`, `IDEM`
- **Parameters**: `target` (native or managed), `expected_revision`, `stem_format` (`wav` | `flac`, default `wav`), `audio_routing` (`replace` | `mix` | `generated_only`, default `mix`), `generated_gain_db` (default `0.0`), `soundtrack_gain_db` (default `0.0`), `audio_clip_protection?` (bool, default `true`), `room_tone_matching?` (bool, default `true`), `loudness_preset?` (`off` | `streaming_14` | `podcast_16` | `broadcast_24`), `loudness_target_lufs?` (float `-36` to `-5`), `in_frame?` (int >= 0), `out_frame?` (int > `in_frame`)
- **Routes**: `POST /h3c/timeline/export/stems`, `POST /h3c/api/v1/projects/{project_id}/export`
- **Behavior**: Exports standalone lossless 24-bit WAV (`pcm_s24le`) or FLAC (`flac`) audio stems for the generated clip bus, each soundtrack slot, and the combined mix with per-bus dB gain controls, soft-knee clipping protection, scene-scoped room-tone matching across same-scene cuts on the generated bus (default `room_tone_matching=true`; pass `room_tone_matching=false` to opt out for raw diagnostic stems), optional `[in_frame, out_frame)` frame-range slicing (aligning soundtrack slots via `movie_offset` on both single-track and multi-track timelines), and optional ITU-R BS.1770-4 LUFS loudness normalization (`streaming_14`, `podcast_16`, `broadcast_24`, or custom `loudness_target_lufs`, `-1.0` dBTP 4x true-peak ceiling) applied to the combined `mix` stem (leaving `generated` and `soundtrack` stems un-normalized for DAW mixing) and returning measured `loudness` metadata. On managed targets, snapshots verified `.wav`/`.flac` artifacts.

#### `h3_export_interchange`
- **Safety**: `WRITE`, `IDEM`
- **Parameters**: `target` (native or managed), `expected_revision`, `format` (`fcpxml` | `edl` | `otio` | `zip`, default `fcpxml`), `output_fps?`, `include_stems` (default `false`), `include_media` (default `false`; embeds active clip/bridge/soundtrack files inside `zip` bundles), `start_tc_frames` (default `0`), `media_path_mode` (`absolute` | `relative`, default `absolute`), `in_frame?` (int >= 0), `out_frame?` (int > `in_frame`), `stem_format?` (`wav` | `flac`), `audio_routing?` (`replace` | `mix` | `generated_only`), `generated_gain_db?` (float), `soundtrack_gain_db?` (float), `audio_clip_protection?` (bool), `room_tone_matching?` (bool, default `true`), `loudness_preset?` (`off` | `streaming_14` | `podcast_16` | `broadcast_24`), `loudness_target_lufs?` (float `-36` to `-5`) — stem options are forwarded when `include_stems=true`
- **Routes**: `POST /h3c/timeline/export/interchange`, `POST /h3c/api/v1/projects/{project_id}/export`
- **Behavior**: Canonical NLE timeline interchange exporter supporting FCPXML 1.11 (`.fcpxml`), CMX 3600 EDL (`.edl`), OpenTimelineIO `Timeline.1` (`.otio`), and portable `.zip` packages (`include_media=true` bundles active media) referencing rendered source clip media, trims, retiming, disabled clips, active bridges, multi-track lanes, visual cut transitions, J/L audio splits, volume keyframes, overlap switches, captions, and optional soundtrack/audio stems without re-encoding video. When optional `in_frame` and `out_frame` bounds are provided together (`0 <= in_frame < out_frame <= total_frames`), scopes media/stack validation to clips and bridges intersecting `[in_frame, out_frame)`, projects spine clips, gaps, connected video clips, and soundtrack clips onto `[in_frame, out_frame)`, advances `source_start` on trimmed leading edges, rebases timeline offsets to zero, filters and clamps transitions/J-L audio splits/overlap switches/markers to the active span, and slices bundled stems (`include_stems=true`, forwarding `stem_format`, `audio_routing`, gains, `audio_clip_protection`, `room_tone_matching` [default `true`, pass `false` to opt out], `loudness_preset`, and `loudness_target_lufs`) to the same range after validating range media readiness. On managed targets, snapshots verified `.fcpxml`/`.edl`/`.otio`/`.zip` artifacts via `/h3c/api/v1/projects/{project_id}/export` (`kind: "interchange"`). **Relationship with `h3_timeline_export_nle`**: both tools share the same canonical FCPXML 1.11 / EDL / OTIO / ZIP projection engine; choose `h3_export_interchange` when you need `[in_frame, out_frame)` range slicing, bundled stems/loudness, custom `output_fps`/`start_tc_frames`/`media_path_mode`, or managed artifact snapshots, and choose `h3_timeline_export_nle` when you want inline text content or SHA-256-verified streaming directly to an allowed local `output_path` without an extra download step.

#### `h3_continuity_identity_matrix`
- **Safety**: `RO`, `IDEM`
- **Parameters**: `project_id?` (native project ID), `target?` (native `Target`), `expected_revision?` (optional native `{project, snapshot}` revision used with `target`), `name?` (sequence folder name), `timeline?` (inline timeline dict or JSON string), `settings?` (optional settings dict), `context_frames?` (int >= 5; defaults to `settings.context_frames` or `39`), `cusum_allowance` (float >= 0, default `0.075`), `cusum_threshold` (float > 0, default `0.18`), `include_recommendations` (bool, default `true`), `apply_anchors` (bool, default `false`), `only_drifted` (bool, default `true`)
- **Routes**: `POST /h3c/timeline/identity-matrix`
- **Behavior**: Analyzes rendered clips in a sequence to compute a cross-clip cast & location identity consistency matrix (`scene_matrix`, `location_clusters`, `cast_clusters`), pinpoints gradual-drift onset clips via Cumulative Sum (CUSUM) change-point detection (`drifted`, `drift_onset_index`, `drift_onset_box_id`, `flagged_box_ids`, `alerts`), and returns optimal `selected` or `framepack` memory anchor recommendations (`recommendations[]`). When `apply_anchors=true`, returns an in-memory `patched_timeline` with recommended anchors applied without mutating saved project state (persist explicitly with `h3_save_project` or `h3_timeline_edit` after review).

#### `h3_timeline_flatten`
- **Safety**: `WRITE`
- **Parameters**: `target` (native), `expected_revision`, `box`, `dry_run` (default `false`), `submit_gpu` (default `false`), `request_key?`, `defer_full_video` (default `false`)
- **Routes**: `POST /h3c/timeline/flatten`, `POST /prompt`
- **Behavior**: Flattens a clip's non-destructive comp/layers into a first-class take: Tier 1 runs instant lossless CPU latent stitching when all active spans are on-grid, unfaded, and unmasked; Tier 2 returns a GPU flatten plan and optionally submits `render_flatten` when `submit_gpu=true` with a `request_key` (required for active `spatial_mask` patches).

#### `h3_timeline_export_nle`
- **Safety**: `WRITE`, `IDEM`
- **Parameters**: `target` (`native` | `managed`), `expected_revision?`, `format` (`fcpxml` | `otio` | `edl` | `zip`, default `fcpxml`), `include_media` (default `false`), `output_path?` (allowed local path)
- **Routes**: `POST /h3c/timeline/export-nle`
- **Behavior**: Convenience wrapper over the shared canonical NLE interchange engine for inline text export or direct local saving: exports DaVinci Resolve / Final Cut Pro FCPXML 1.11 (`fcpxml` with exact `1/24s` rational source trims), OpenTimelineIO `Timeline.1` JSON (`otio` with `RationalTime.1` at `24.0` fps), Premiere Pro / Avid CMX 3600 24fps NDF EDL (`edl` with `HH:MM:SS:FF` timecodes and dissolves), or a self-contained portable NLE package (`zip` bundling `.fcpxml`, `.otio`, `.edl`, `.srt` subtitles, and `media/manifest.json`, plus active rendered clip/bridge/soundtrack files inside `media/` when `include_media=true`). Models `trim_in`/`trim_out` source handles, retiming, disabled clips, active comp stacks and flattened takes, inserted `insert`/`flf2va` and zero-time `edit` bridges, multi-track video lanes (`V1`, `V2`, ...) with `overlap_switches` cross-dissolves, `audio_clips` windows and `volume_keyframes`, timeline `markers`, and `timed_text` captions. When `output_path` is supplied, validates `--workspace-root` containment, writes atomically (streaming binary archives for `zip`), verifies SHA-256 integrity, and returns `saved_path`. For `[in_frame, out_frame)` range slicing, bundled stems/loudness, or managed artifact snapshots, use `h3_export_interchange`.

### Media tools

#### `h3_upload_media`
- **Safety**: `WRITE`
- **Parameters**: `path` (allowed local file), `kind` (`picture` | `guide` | `audio` | `video` | `whisper` | `still` | `mask` | `lut`), `scope` (`managed` | `native`, default `native`), `subfolder` (default `""`), `overwrite` (default `true`)
- **Routes**: `POST /h3c/api/v1/assets`, `POST /h3c/api/v1/luts`, `POST /h3c/stills/import`, `POST /h3c/patches/mask-upload`, `POST /upload/image`
- **Behavior**: Uploads original local media bytes from allowed `--workspace-root` directories to managed Timeline API assets (`scope="managed"`), the Studio `.cube` LUT library (`kind="lut"` -> `POST /h3c/api/v1/luts`, validated against `parse_cube_lut`, 16 MiB cap, and atomic writes), the native still importer (`scope="native", kind="still"`, preserving real filename/extension), the native grayscale spatial mask uploader (`scope="native", kind="mask"` -> `POST /h3c/patches/mask-upload`, returning an immutable `output/h3_previews/mask_<sha256>.png` descriptor for `patch.spatial_mask.file`), or ComfyUI `/upload/image` (`scope="native"` for `picture`, `guide`, `audio`, `video`, `whisper`). Native `still` (`POST /h3c/stills/import`) and `mask` (`POST /h3c/patches/mask-upload`) uploads are capped at **32 MiB** (`32 * 1024 * 1024` bytes) and return HTTP `413` when exceeded (see `guide/reference/security-and-limits.md`).

#### `h3_import_video`
- **Safety**: `WRITE`
- **Parameters**: `path`, `target` (native), `expected_revision`, `box_id`, `seed` (default `0`), `filename?`, `add_to_timeline` (default `false`), `relink` (default `false`)
- **Routes**: `POST /h3c/timeline/import-video`
- **Behavior**: Streams an external local video to the host CPU-only PyAV ingester (`imported-videos-1`), normalizing it into immutable sequence storage and optionally adding or relinking the box on the saved Timeline.

#### `h3_extract_frame`
- **Safety**: `WRITE`, `IDEM`
- **Parameters**: `target` (native), `expected_revision`, `box`, `frame` (`>= 0`, clip-local 24 fps)
- **Routes**: `POST /h3c/patches/extract-frame`
- **Behavior**: Extracts a clip-local frame from a native clip's active take via pure PyAV and returns a reusable PNG file descriptor (for `keyframe_chunk` / still fixes or `h3_view_image`).

#### `h3_download_media`
- **Safety**: `WRITE`, `IDEM`
- **Parameters**: `destination` (allowed local path), `artifact_id?`, `asset_id?`, `filename?`, `subfolder` (default `""`), `file_type` (`output` | `input` | `temp`, default `output`)
- **Routes**: `GET /h3c/api/v1/artifacts/{artifact_id}`, `GET /h3c/api/v1/artifacts/{artifact_id}/download`, `GET /h3c/api/v1/assets/{asset_id}`, `GET /view`
- **Behavior**: Downloads a managed artifact (with SHA-256 and byte-size verification before replacing local files), a managed asset, or a native ComfyUI `/view` file into an allowed local destination.

#### `h3_view_image`
- **Safety**: `RO`, `IDEM`
- **Parameters**: `filename?`, `subfolder` (default `""`), `file_type` (`output` | `input` | `temp`, default `output`), `refmod_name?`, `artifact_id?`, `asset_id?`
- **Routes**: `GET /view`, `GET /h3c/refmods/thumbnail`, `GET /h3c/api/v1/artifacts/{artifact_id}`, `GET /h3c/api/v1/artifacts/{artifact_id}/download`, `GET /h3c/api/v1/assets/{asset_id}`
- **Behavior**: Fetches an image from ComfyUI `/view`, a RefMod thumbnail, or a managed asset/artifact and returns native MCP `ImageContent` plus structured metadata so multimodal agents can visually inspect frames, stills, guides, and scene maps directly.

#### `h3_list_luts`
- **Safety**: `RO`, `IDEM`
- **Parameters**: none
- **Routes**: `GET /h3c/api/v1/luts`
- **Behavior**: Lists validated `.cube` 1D/3D LUTs available in the configured Studio LUT directory with parsed title, dimensionality (`1D` or `3D`), grid size, byte size, and SHA-256 fingerprint.

#### `h3_set_color_grade`
- **Safety**: `WRITE`, `IDEM`
- **Parameters**: `target`, `expected_revision`, `scope` (`clip` | `sequence`, default `clip`), `clip_id?`, `exposure?` (`-4.0..4.0`), `contrast?` (`0.0..3.0`), `saturation?` (`0.0..3.0`), `temperature?` (`-1.0..1.0`), `tint?` (`-1.0..1.0`), `lift?` (`[r,g,b]`), `gamma?` (`[r,g,b]`), `gain?` (`[r,g,b]`), `lut_name?`, `lut_intensity?` (`0.0..1.0`), `enabled?`, `reset` (default `false`)
- **Routes**: `PUT /h3c/api/v1/projects/{project_id}/clips/{clip_id}/color-grade`, `PUT /h3c/api/v1/projects/{project_id}/look-lut`, `POST /h3c/agent/projects/read`, `POST /h3c/agent/projects/save`
- **Behavior**: Sets, updates, or resets non-destructive `clip-edits-1` per-clip primary color grading (`scope="clip"`) or sequence-level `.cube` `look_lut` (`scope="sequence"`) without altering `layout_key()` or invalidating base renders.

### Takes tools

#### `h3_takes_list`
- **Safety**: `RO`, `IDEM`
- **Parameters**: `target`, `box?`, `patch?`, `expected_revision?`
- **Routes**: `GET /h3c/api/v1/projects/{project_id}/takes`, `POST /h3c/timeline/takes`
- **Behavior**: Lists saved takes, compatibility reasons, and active take metadata for a box, bridge, or patch. On native targets each take and the take in use carry `generation`: the video's `width`, `height`, `frames` and `fps`, plus the `models` and active `loras` (`name`, `strength`) its run loaded when they were recorded. The key is absent when nothing is known.

#### `h3_takes_use`
- **Safety**: `WRITE`, `IDEM`
- **Parameters**: `target`, `expected_revision`, `box?`, `take?`, `take_id?`, `kind` (`box` | `bridge`, default `box`), `bridge` (default `false`), `patch?`
- **Routes**: `POST /h3c/api/v1/projects/{project_id}/takes/use`, `POST /h3c/timeline/takes/use`
- **Behavior**: Switches the active take for a box, bridge, or patch under the current project revision (managed uses `take_id` + `kind`; native uses `take` folder + `box`/`bridge`/`patch`).

#### `h3_takes_clear`
- **Safety**: `WRITE`, `IDEM`
- **Parameters**: `target` (native), `expected_revision`, `box`
- **Routes**: `POST /h3c/timeline/takes/clear`
- **Behavior**: Archives the active take of a native box into `takes/` and vacates the clip slot so a fresh take can render.

#### `h3_takes_rate`
- **Safety**: `WRITE`, `IDEM`
- **Parameters**: `target` (native), `expected_revision`, `created`, `rating` (0–5), `tag` (default `""`)
- **Routes**: `POST /h3c/timeline/takes/rate`
- **Behavior**: Rates (`0`–`5`) and optionally tags a listed native take by its immutable `created` timestamp.

#### `h3_takes_delete`
- **Safety**: `DESTRUCTIVE`
- **Parameters**: `target` (native), `expected_revision`, `scope` (`take` | `other` | `unusable` | `unused` | `current`), `dry_run` (default `true`), `take?`, `box?`, `bridge?`, `patch?`
- **Routes**: `POST /h3c/timeline/takes/delete`
- **Behavior**: Previews (`dry_run=true` default) or applies scoped deletion of saved takes (including `scope="unused"` for sequence-wide pruning of archived takes across clips, bridges, layers, and patches, and `scope="current"` for atomic active-take deletion), automatically skipping active takes and any take referenced by saved checkpoints, split clips, freezes, or active comps.

#### `h3_generations_history`
- **Safety**: `RO`, `IDEM`
- **Parameters**: `q?`, `project_id?`, `sequence?`, `box_id?`, `min_rating` (`0`–`5`, default `0`), `model?`, `limit` (`1`–`200`, default `50`), `cursor?`
- **Routes**: `GET /h3c/timeline/generations/history`
- **Behavior**: Searches and paginates saved generation history across clips and projects from SQLite FTS5 (`studio.sqlite3`), returning thumbnail/video refs, prompt `description`, `seed`, `models`, `loras`, `rating`, `tag`, and keyset `next_cursor`.

### Story & Prompt AI tools

#### `h3_story_templates`
- **Safety**: `RO`, `IDEM`
- **Parameters**: none
- **Routes**: `GET /h3c/story/templates`
- **Behavior**: Lists installed Story Writer templates on the Studio host (`user/h3c_templates` and bundled examples).

#### `h3_story_settings_get`
- **Safety**: `RO`, `IDEM`
- **Parameters**: `target?`
- **Routes**: `GET /h3c/story/settings`
- **Behavior**: Reads unified AI backend settings, saved key hosts, active backend, chunk media route, and detected `text_generator`.

#### `h3_story_settings_update`
- **Safety**: `WRITE`, `IDEM`
- **Parameters**: `base_url?`, `model?`, `pictures?`, `thinking?` (`off` | `on` | `minimal` | `low` | `medium` | `high` | `xhigh` | `max`, or boolean), `preferred_backend?` (`auto` | `comfy_node` | `http`), `chunk_media_mode?` (`auto` | `video_audio` | `video` | `keyframes`), `target?`
- **Routes**: `POST /h3c/story/settings`
- **Behavior**: Updates unified AI writer backend settings including granular reasoning `thinking` effort and multimodal `chunk_media_mode` routing (rejects unknown keys; API secrets stay server-side via Studio UI).

#### `h3_story_run`
- **Safety**: `WRITE`, `IDEM`, `OPEN`
- **Parameters**: `action` (`outline` | `expand` | `ripple` | `write` | `cast` | `check` | `still_prompts`), `target` (native), `expected_revision`, `request_key`, `total_seconds?`, `context_frames?`, `pacing?` (`auto` | `fast` | `balanced` | `slow`), `clip_count?`, `scope?` (`full` | `empty_prompts` | `unrendered`), `replace_existing?`, `box_id?`, `force` (default `false`), `instruction?`, `update_premise?`, `update_cast?`, `advanced?`, `mode?` (`sync` | `generate` | `extract`), `bind_clips?`, `from_box_id?`, `all_unexpanded?`, `include_protected` (default `false`), `all_later` (default `false`), `rendered_ids?`, `boxes?`, `instructions?`, `source?`, `visual_boxes?`, `chunk_media_mode?` (`auto` | `video_audio` | `video` | `keyframes`), `options?`
- **Routes**: `POST /h3c/story/outline`, `POST /h3c/story/expand`, `POST /h3c/story/ripple`, `POST /h3c/story/write`, `POST /h3c/story/cast`, `POST /h3c/story/check`, `POST /h3c/still-prompts/prepare`
- **Behavior**: Starts an async native Story/Cast/continuity/still-prompt job:
  - `write`: one-shot full-story writer (`scope`: `full` | `empty_prompts` | `unrendered`, `total_seconds`, `pacing`, `clip_count`, `replace_existing`, `advanced`, `update_cast`) planning timed clips, creating/updating Cast, and expanding clip prompts sequentially into structured `prompt_spec` v1 JSON (with camera/lens/focus/bokeh isolated in `composition` + `camera_chain`) with live progress (`{timeline, notes, suggestions, cast_changes, expanded_box_ids}`).
  - `cast`: AI Cast Director (`mode`: `sync` | `generate` | `extract`, `instruction`, `bind_clips`) creating/updating `timeline.bible` entities & style and binding `box.cast`/`box.schedule` (`{timeline, notes, cast_changes, bound_box_ids}`).
  - `outline`, `expand`, `ripple`: stage-by-stage outline planning (`total_seconds`, `pacing`, `clip_count`, `replace_existing`, `update_cast`), single-clip prompt expansion/revision (`box_id`, `instruction`, `update_premise`, `update_cast`, `advanced`, plus optional Stage `visual_boxes` and `chunk_media_mode`: `auto` | `video_audio` | `video` | `keyframes` — when `visual_boxes` is non-empty on a rendered clip, attaches annotated clip media with `#N` red `change` / green `keep` boxes to the Vision AI, enforces anti-leak prompt hygiene and foreground-clone Cast unbinding, and returns `media_route`), and downstream ripple (`from_box_id` or `all_unexpanded=true`, `update_cast`, `advanced`).
  - `replace_existing` (tri-state on `outline` and `write`): omit / `null` (`auto`) to adapt unrendered clip structure to `total_seconds`/`clip_count` (or replace an empty/blank starter timeline) while keeping already-rendered clips untouched and planning only the remaining duration/clips to continue from them; `true` to replace all unrendered clips while preserving rendered clips; `false` to keep existing clip count and durations unchanged (protecting rendered clips and reporting a note if `total_seconds`/`clip_count` was not applied).
  - `check` and `still_prompts` require an executable workflow snapshot.
  - Poll all jobs with `h3_job_status`; results remain proposals until explicitly saved with `h3_save_project` or `h3_timeline_edit`.

#### `h3_story_draft`
- **Safety**: `WRITE`, `OPEN`
- **Parameters**: `kind` (`chunk_edit` | `bridge`), `target` (native), `expected_revision`, `instruction` (default `""`), `box_id?`, `patch_id?`, `patch_kind?`, `history?`, `in_frame?`, `out_frame?`, `exit_mode?`, `audio_mode?` (`keep_original` | `regenerate` for `bridge`), `loosen_ref?`, `current_prompt?`, `context_frames?`, `chunk_media_mode?`, `visual_boxes?`, `before_box_id?`, `after_box_id?`, `bridge_frames?`, `bridge_mode?` (`insert` | `flf2va` | `edit`), `left_frames?`, `right_frames?`, `camera?`, `seam_mode?` (`auto` | `motion_blur` | `rack_focus` | `foreground_pass`)
- **Routes**: `POST /h3c/story/chunk-edit`, `POST /h3c/story/bridge-draft`
- **Behavior**: Drafts a synchronous AI sub-clip chunk-edit prompt (`chunk_edit`, with optional Stage `visual_boxes` feedback validated client-side and burned onto keyframes/video for the Vision AI without leaking box labels into H3 prompts) or Join Bridge prompt (`bridge`, supporting `insert`, `flf2va`, and zero-time `edit` modes with mode-aware boundary keyframes, 1- or 2-axis `camera` including `secondary_*` fields, CFG=1-safe `seam_mode`, and `audio_mode`) for review without queueing GPU renders.

#### `h3_story_bible_status`
- **Safety**: `RO`, `IDEM`
- **Parameters**: `target` (native), `expected_revision`
- **Routes**: `POST /h3c/timeline/bible`
- **Behavior**: Inspects the Cast Entity Registry (`timeline.bible`) status, active looks (`in_force`), pins, voice clips, and linked/unlinked `<Subject N>` lines across boxes for a saved native timeline.

#### `h3_story_bible_update`
- **Safety**: `WRITE`, `IDEM`
- **Parameters**: `action` (`apply` | `assign`), `target` (native), `expected_revision`, `bible?`, `links?` (`{box_id: {label: entity_id | null | "new"}}`), `box?`, `entity?`
- **Routes**: `POST /h3c/timeline/bible`
- **Behavior**: Validates and computes Cast Entity Registry deltas without mutating saved state directly: `apply` validates `bible` plus optional explicit `links` and returns `{ok, bible, casts}` without rewriting clip prompts; `assign` inserts one Cast entity into one clip as the next `<Subject N>` and returns `{ok, prompts, prompt_specs, casts, schedules, subject, changed}` (updating `prompt_spec` directly on structured clips so save-time compilation preserves Cast edits). Splice returned deltas into `document_json` and save via `h3_save_project`, or use `h3_timeline_edit` (`upsert_cast_entity`, `remove_cast_entity`, `set_bible_style`, `set_box_cast`, `set_box_schedule`) for direct revision-checked persisted Cast edits.

#### `h3_prompt_fields`
- **Safety**: `RO`, `IDEM`
- **Parameters**: `prompt?`, `prompt_spec?`, `target?`, `expected_revision?`, `box?`, `layer?`, `tags?`
- **Routes**: `POST /h3c/prompts/fields`
- **Behavior**: Inspects and lints a raw H3 prompt, structured `prompt_spec` v1 JSON object, or saved native `target` + `box` (optional `layer`). Returns `{mode ("structured" | "raw"), prompt_spec, compiled_prompt, structured, sections, summary, warnings}` including live contradiction and camera-isolation warnings (`camera_height_clash`, `camera_axis_clash`, `dof_focus_clash`, `summary_camera_leak`, `non_camera_field_camera_leak`, `static_camera_motion_clash`, `unsolicited_screen_fx`, `unbound_subject_ref`) and cross-clip continuation lints.

#### `h3_prompt_convert`
- **Safety**: `RO`, `IDEM`, `OPEN`
- **Parameters**: `mode` (`deterministic` | `ai`, default `deterministic`), `prompt?`, `target?`, `expected_revision?`, `box_id?`, `layer_id?`, `advanced?`, `tags?`, `carry_ms?`
- **Routes**: `POST /h3c/prompts/convert`
- **Behavior**: Stateless read-only converter transforming a raw H3 prompt or saved native `box_id` (optional `layer_id`) into structured `prompt_spec` v1 JSON (`{ok, mode, prompt_spec, compiled_prompt, warnings, notes, dropped_narratives, unparsed_prose_shots}`). `deterministic` runs instant zero-LLM parsing of legacy `Key: Value` cues and sections (applying `carry_ms` clock subtraction when supplied); `ai` invokes the configured text AI backend to decompose pure-prose `[Shot N]` paragraphs into full causal Action/Camera/Lighting/Acting chains while preserving `@imageN`/`@videoN`/`@audioN`/`<Subject N>`/`<d>` tokens. Persist accepted output via `h3_timeline_edit` (`set_prompt_spec`).

#### `h3_prompt_assist`
- **Safety**: `WRITE`, `OPEN`
- **Parameters**: `kind` (`field` | `block`), `mode` (`generate` | `enhance`), `style` (`short` | `detailed` | `elaborate`, default `short`), `field_key?`, `field_path?`, `current_value` (default `""`), `block_key?`, `scope?` (`shot` | `tab`), `shot_number?`, `current_fields?`, `prompt_spec?`, `feedback` (default `""`), `context?`, `target?`, `expected_revision?`, `box_id?`
- **Routes**: `POST /h3c/prompt/field-assist`, `POST /h3c/prompt/block-assist`
- **Behavior**: AI-generates or enhances a single prompt or Cast field (`field`, supporting `prompt_spec` + `field_path` e.g. `shots[0].action_chain.displacement`, new Action chain fields `subject_state_summary`/`displacement`/`contact_or_reaction`/`final_state`, legacy aliases, and Cast keys `cast_description`/`cast_voice`/`cast_style`/`cast_look`) or an entire structured block (`block`, up to 80 fields) using `short`, `detailed`, or `elaborate` writing styles. Auto-hydrates `prompt_spec` from the saved target `box_id` when omitted.

### Stills, references, descriptions & scene maps tools

#### `h3_stills_sources`
- **Safety**: `RO`, `IDEM`
- **Parameters**: `target` (native), `expected_revision`, `box`, `frame_target?`
- **Routes**: `POST /h3c/stills/sources`
- **Behavior**: Lists eligible saved frame sources and continuity pins for generating a still guide on a native box. When `frame_target` is `last` on a clip followed by a continuing clip, reports `disabled_by_continuous_next: true` and `delegated_to` (pointing to the next clip's `first` target); when `frame_target` is `last` on a looped last clip (`loop_to_start: true`), reports `disabled_by_loop_to_start: true` and `delegated_to` (pointing to Clip 1's `first` target).

#### `h3_stills_pin`
- **Safety**: `WRITE`, `IDEM`
- **Parameters**: `file` (host file descriptor)
- **Routes**: `POST /h3c/stills/pin`
- **Behavior**: Pins a host image file descriptor and returns its verified content hash.

#### `h3_stills_prepare`
- **Safety**: `RO`, `IDEM`
- **Parameters**: `target` (native), `expected_revision`, `box`, `recipe`, `frame_target?`, `seed?`, `size?`, `source?`, `continuity?`, `vl_summary?`, `options?`
- **Routes**: `POST /h3c/stills/prepare`
- **Behavior**: Prepares a native still generation graph and provenance without queueing. Resolves saved `still_prompt` > `still_prompt_preparation` > clip prompt fallback (automatically projecting closing end-state framing for blank/fallback cut or final `last` frames, and using hybrid reference/VL continuity). Rejects disabled continuous `last` targets (target the following clip's `first` frame instead) and looped last-clip `last` targets (`loop_to_start: true` locks the last frame to Clip 1's frame 0).

#### `h3_stills_generate`
- **Safety**: `WRITE`, `IDEM`
- **Parameters**: `target` (native), `expected_revision`, `request_key`, `box`, `recipe`, `frame_target?`, `seed?`, `size?`, `source?`, `continuity?`, `vl_summary?`, `options?`
- **Routes**: `POST /h3c/stills/prepare`, `POST /prompt`
- **Behavior**: Prepares, persists an owned receipt, and submits one still candidate job under a durable `request_key` (with the same cut-`last` end-state resolution and disabled continuous/looped `last` rejection as `h3_stills_prepare`). Poll via `h3_job_status`; accept explicitly via `h3_save_project` or `h3_timeline_edit`.

#### `h3_stills_generate_batch`
- **Safety**: `WRITE`, `IDEM`
- **Parameters**: `target` (native), `expected_revision`, `request_key`, `recipe`, `scope` (`missing` | `unaccepted` | `all` | `selected`, default `missing`), `targets?` (list of `{box, frame_target?, seed?, continuity?: auto | off}` for `scope="selected"`), `box_ids?`, `kinds?` (list of `first` | `last` | `shot`, default all three), `size?`, `continuity?` (`auto` | `off`), `dry_run` (default `false`)
- **Routes**: `POST /h3c/stills/prepare-batch`, `POST /h3c/stills/prepare`, `POST /prompt`
- **Behavior**: Plans (`dry_run=true`) or batch-submits owned still candidate jobs chronologically across eligible clips under deterministic idempotent child keys (`{request_key}#{box}:{target}`). Automatically skips disabled continuous `last` frames (`disabled_continuous_last`, resolved from the following clip's `first`), looped last-clip `last` frames (`disabled_loop_last`, resolved from Clip 1's opening frame), imported clips, empty prompts, and in-flight requests; in `missing`/`unaccepted` scopes also skips continuous `first` frames whose predecessor clip already has rendered video. Prepares all unsubmitted items in chunked `POST /h3c/stills/prepare-batch` requests (smaller chunks when continuity vision is active; falling back automatically to per-still `POST /h3c/stills/prepare` on older hosts returning HTTP 404/405) and validates every prepared graph before queueing any `/prompt` runs so validation failures leak zero jobs, while claiming and durably persisting per-key receipts before and after each `/prompt` submission; poll each returned handle via `h3_job_status`.

#### `h3_references_catalog`
- **Safety**: `RO`, `IDEM`
- **Parameters**: `target` (native), `expected_revision`
- **Routes**: `POST /h3c/reference-assets/catalog`
- **Behavior**: Enumerates Cast, location, and prop reference preparation requirements, fingerprints, and candidate states.

#### `h3_references_prepare`
- **Safety**: `RO`, `IDEM`
- **Parameters**: `target` (native), `expected_revision`, `asset_key`, `input_fingerprint`, `prompt`, `recipe`, `seed?`, `size?`, `options?`
- **Routes**: `POST /h3c/reference-assets/prepare`
- **Behavior**: Prepares a Cast/appearance/sheet reference generation graph without queueing.

#### `h3_references_generate`
- **Safety**: `WRITE`, `IDEM`
- **Parameters**: `target` (native), `expected_revision`, `request_key`, `asset_key`, `input_fingerprint`, `prompt`, `recipe`, `seed?`, `size?`, `options?`
- **Routes**: `POST /h3c/reference-assets/prepare`, `POST /prompt`
- **Behavior**: Prepares and submits one Cast/appearance reference candidate job under a durable `request_key`. Poll via `h3_job_status`.

#### `h3_references_approve`
- **Safety**: `WRITE`, `IDEM`
- **Parameters**: `target` (native), `expected_revision`, and either single (`asset_key`, `candidate_id`, `approval_revision`) or batch (`approvals`: list of `{asset_key, candidate_id, approval_revision}` items)
- **Routes**: `POST /h3c/reference-assets/approve`
- **Behavior**: Approves one or an atomic batch of generated Cast/reference candidates under their `approval_revision` (distinct from project revision), allocating unique picture slots and returning the proposed Timeline for explicit save.

#### `h3_still_prompt_instructions`
- **Safety**: `RO`, `IDEM`
- **Parameters**: `target` (native), `expected_revision`
- **Routes**: `POST /h3c/still-prompts/instructions`
- **Behavior**: Reads installed generator-specific still prompt conversion instructions.

#### `h3_image_description_read`
- **Safety**: `RO`, `IDEM`
- **Parameters**: `action` (`read` | `resolve`, default `read`), `file?`, `source?`, `slot?`, `provider?`
- **Routes**: `POST /h3c/images/description`
- **Behavior**: Reads or resolves cached image descriptions without mutating cache or running vision regeneration.

#### `h3_image_description_update`
- **Safety**: `WRITE`, `OPEN`
- **Parameters**: `action` (`generate` | `regenerate` | `edit` | `clear` | `clear_all`), `file?`, `source?`, `slot?`, `description?`, `provider?`
- **Routes**: `POST /h3c/images/description`
- **Behavior**: Generates, regenerates, manually edits, clears, or clears all cached image descriptions.

#### `h3_scene_map_images`
- **Safety**: `RO`, `IDEM`
- **Parameters**: none
- **Routes**: `GET /h3c/scene-map/images`
- **Behavior**: Lists available ComfyUI input images usable as Scene Map backdrops or sprites.

#### `h3_scene_map_preview`
- **Safety**: `RO`, `IDEM`
- **Parameters**: `target` (native), `expected_revision`, `box`
- **Routes**: `POST /h3c/scene-map/preview`
- **Behavior**: Previews resolved video and still Scene Map layout parts, baked PNG descriptors, and generated blocking prompt cues for one native box.

### Job tools

#### `h3_job_status`
- **Safety**: `RO`, `IDEM`
- **Parameters**: `job` (`JobHandle`), `wait_seconds` (0–60, default `0`), `include_history` (default `false`)
- **Routes**: `GET /h3c/api/v1/jobs/{job_id}`, `GET /h3c/story/job`, `GET /h3c/timeline/batches/{id}`, `POST /h3c/stills/result`, `POST /h3c/reference-assets/result`, `GET /history/{id}`, `GET /queue`
- **Behavior**: Polls job status once (or waits up to 60 seconds while emitting MCP progress notifications). Server batch handles (`kind="batch"`) query `GET /h3c/timeline/batches/{id}` directly without requiring a local receipt and treat `paused`, `succeeded`, `failed`, and `cancelled` as settled (stopping `wait_seconds` immediately). Retains evidence/proposals and returns a concise `history_summary` unless `include_history=true`. Never submits new native work.

#### `h3_cancel_job`
- **Safety**: `WRITE`, `IDEM`
- **Parameters**: `job` (`JobHandle`)
- **Routes**: `POST /h3c/api/v1/jobs/{job_id}/cancel`, `POST /h3c/story/cancel`, `POST /h3c/timeline/batches/{id}/cancel`
- **Behavior**: Requests scoped cancellation of a managed, Story, or server batch job (no local receipt required for `kind="batch"`). Never clears the global ComfyUI queue.

#### `h3_resume_job`
- **Safety**: `WRITE`, `IDEM`
- **Parameters**: `job` (`JobHandle`), `skip_failed` (default `false`; for `kind="batch"` handles, mark a `step_failed`/`step_interrupted` step as `skipped` and advance to the next step instead of retrying it)
- **Routes**: `POST /h3c/api/v1/jobs/{job_id}/resume`, `POST /h3c/timeline/batches/{id}/resume`
- **Behavior**: Resumes a `paused` server batch job (directly against `/h3c/timeline/batches/{id}/resume`, forwarding `{"skip_failed": true}` when `skip_failed=true`, no local receipt required) or reconciles retained evidence for a held job without rerunning uncertain or failed work.

#### `h3_batch_jobs`
- **Safety**: `WRITE`, `IDEM`
- **Parameters**: `action` (`list` | `get` | `pause` | `resume` | `cancel`), `batch_id?` (required for `get`/`pause`/`resume`/`cancel`), `sequence?` (optional filter for `list`), `immediate` (default `false`; for `pause`, interrupt active clip instead of waiting for it to finish), `include_finished` (default `false`; for `list`), `skip_failed` (default `false`; for `resume`, mark a `step_failed`/`step_interrupted` step as `skipped` and advance to the next step instead of retrying it)
- **Routes**: `GET /h3c/timeline/batches`, `GET /h3c/timeline/batches/{id}`, `POST /h3c/timeline/batches/{id}/pause`, `POST /h3c/timeline/batches/{id}/resume`, `POST /h3c/timeline/batches/{id}/cancel`
- **Behavior**: Host-global management tool for server-side Studio batch renders (no dummy `target` or local receipt required). Lists active/paused (or finished) batches and sequence-matched direct prompts (`sequence_prompts` when `sequence` is supplied), inspects full per-step batch state, pauses gracefully after the current clip (or immediately when `immediate=true`), resumes a `paused` batch (refreshing saved project timeline edits, retrying a `step_failed`/`step_interrupted` step by default or skipping it with `skip_failed=true`), or performs a scoped cancel affecting only that batch's queued/running prompt. Pausing on failure/interruption or cancelling after at least one completed step also triggers a non-blocking background draft video build.

#### `h3_abandon_job`
- **Safety**: `DESTRUCTIVE`, `IDEM`
- **Parameters**: `job` (`JobHandle`), `reason`, `confirm_prompt_id?`
- **Routes**: `POST /h3c/api/v1/jobs/{job_id}/abandon`
- **Behavior**: Human-attested abandonment of a held managed job. Requires an explicit human `reason` and matching `confirm_prompt_id`; never call automatically.

### Prompt preset tools

#### `h3_list_prompt_presets`
- **Safety**: `RO`, `IDEM`
- **Parameters**: `q?`, `category?`, `scope` (`all` | `workspace` | `builtin`, default `all`)
- **Routes**: `GET /h3c/prompt-presets`
- **Behavior**: Lists workspace-persisted and read-only built-in prompt presets / visual style moodboards containing partial canonical `prompt_spec` shot fields (`style`, `composition`, `camera_chain`, `lighting`), optional workspace-stored `style_images`, and optional `clip_loras`, with optional substring search, category filter, and scope filter.

#### `h3_save_prompt_preset`
- **Safety**: `WRITE`
- **Parameters**: `title`, `fields?` (object of partial `prompt_spec` shot fields: `style`, `composition`, `camera_chain`, `lighting`), `style_images?` (up to 16 ComfyUI image descriptors copied into persistent workspace storage), `clip_loras?` (list of per-clip LoRA override objects `{name, strength_model, strength_clip?, enabled?}`), `category?` (default `"look"` on create; omit on `PUT` updates to preserve existing), `description?` (default `""` on create; omit on `PUT` updates to preserve existing), `preset_id?` (omit to create a new preset; pass an existing workspace id to update)
- **Routes**: `POST /h3c/prompt-presets`, `PUT /h3c/prompt-presets/{id}`
- **Behavior**: Creates or updates a workspace-persisted prompt preset / visual style moodboard in `studio.sqlite3` (copying style reference images into workspace storage so they survive source project deletion). Rejects empty titles, unsupported field groups, and edits to read-only `builtin:` presets.

#### `h3_delete_prompt_preset`
- **Safety**: `DESTRUCTIVE`
- **Parameters**: `preset_id`
- **Routes**: `DELETE /h3c/prompt-presets/{id}`
- **Behavior**: Permanently deletes a user-created workspace prompt preset / moodboard and its stored workspace media folder by id without affecting projects that previously applied it. Rejects attempts to delete read-only `builtin:` presets.

#### `h3_apply_prompt_preset`
- **Safety**: `WRITE`
- **Parameters**: `preset_id`, `target`, `expected_revision`, `box_ids?` (list of clip IDs to update; omits to apply to all clips in the project)
- **Routes**: `POST /h3c/prompt-presets/apply`
- **Behavior**: Applies a workspace or built-in prompt preset / visual style moodboard to one or more clips in a saved project. Copies stored style reference images into ComfyUI's `input/h3c_preset_imports/` folder, assigns unused Studio picture slots (`image17+`), merges look text fields and `clip_loras` without overwriting `subject_state`, `action_chain`, or `dialogue`, and returns `assigned_slots`, `applied_box_ids`, and any `missing_loras` warnings.

### Workspace Cast library tools

#### `h3_list_cast_assets`
- **Safety**: `RO`, `IDEM`
- **Parameters**: `q?`, `kind` (`""` | `character` | `place` | `prop`, default `""`), `tag?`
- **Routes**: `GET /h3c/cast-assets`
- **Behavior**: Lists workspace-persisted Cast assets (characters, places, and props with descriptions, voice notes, tags, reference pictures, and voice clips) stored in `studio.sqlite3` with optional substring search, kind filter, and tag filter.

#### `h3_save_cast_asset`
- **Safety**: `WRITE`
- **Parameters**: `name?`, `kind` (`character` | `place` | `prop`, optional), `description?`, `voice?`, `tags?` (list of strings), `asset_id?` (pass to update an existing workspace asset's metadata via `PUT`), `target?` + `entity_id?` (with optional `expected_revision`; copies an existing Cast entity and its reference pictures and voice clip from a saved project into persistent workspace media storage), `pictures?`, `voice_clip?`
- **Routes**: `POST /h3c/cast-assets`, `PUT /h3c/cast-assets/{id}`
- **Behavior**: Creates a workspace Cast asset (from a project entity or directly) or updates an existing workspace asset's metadata. Copied media lives under the workspace `cast_assets/` folder so it survives source project deletion; updates never mutate projects that previously imported the asset.

#### `h3_delete_cast_asset`
- **Safety**: `DESTRUCTIVE`
- **Parameters**: `asset_id`
- **Routes**: `DELETE /h3c/cast-assets/{id}`
- **Behavior**: Permanently deletes a workspace Cast asset and its stored workspace media without affecting or mutating projects that previously imported it.

#### `h3_import_cast_assets`
- **Safety**: `WRITE`
- **Parameters**: `asset_ids` (non-empty list of workspace Cast asset IDs), `target`, `expected_revision`
- **Routes**: `POST /h3c/cast-assets/import`
- **Behavior**: Imports one or more workspace Cast assets into a saved project as independent snapshot copies with fresh entity IDs (`eN`), copied media files in ComfyUI's `input/h3c_cast_imports/` folder, unused Studio picture slots (`image17+`), and unused voice clip slots (`audio4+`), while keeping all existing clip prompts and occupied slots unchanged.

## MCP Prompts (3)

The server registers three workflow prompts discoverable via `prompts/list` and `prompts/get`:

| Prompt | Arguments | Purpose |
| --- | --- | --- |
| `author_story` | `premise`, `target_seconds=30`, `project_id=""` | Guides reading H3 authoring skills, setting Story brief (`prompt_detail: "advanced"` in advanced mode) & Cast (`h3_timeline_edit`), authoring clips as structured `prompt_spec` v1 JSON (`h3_story_run` `write`/`cast`/`outline`/`expand`/`ripple` with `advanced=True` or `h3_timeline_edit` `set_prompt_spec`/`patch_prompt_spec`) with strict camera isolation (`composition` + `camera_chain` only), syncing Cast links (`h3_story_bible_update`), checking `prompt_warnings` on save, and validating prompts (`h3_prompt_fields` incl. `non_camera_field_camera_leak`). |
| `render_and_review` | `project_id`, `timeline_node="1"`, `selection_kind="all"` | Guides checking `execution_ready`, running `h3_plan_video`, submitting with `h3_render_video`, polling `h3_job_status(wait_seconds=30)`, and inspecting frames with `h3_extract_frame` + `h3_view_image` + `h3_timeline_build_video`. |
| `continuity_audit` | `project_id`, `timeline_node="1"` | Guides auditing takes (`h3_timeline_status`), Cast/bible readiness (`h3_story_bible_status`, `h3_references_catalog`), prompt lints (`h3_prompt_fields`), visual QC (`h3_story_run` `check`), and frame inspection (`h3_view_image`). |

## Skills, resources and boundaries

The host `/h3c/agent/catalog` lists all eight canonical `skills/*` packages, complete YAML frontmatter, and each contained file's `skill://<name>/<path>`, exact byte size, and `sha256:` digest. Reads use the catalog's digest and reject changes; refresh before retrying. `skills/list` and `skills/get` implement `io.modelcontextprotocol/skills` using the Python SDK's public `Extension`/`MethodBinding` API.

`h3c://instructions` is the maintained host bundle. Allowlisted `h3c://docs/...` guides (17 reference docs) and `h3c://examples/...` clients supplement skills. Reading them is ordinary context, not automatic client skill activation. Filesystem installer fallback remains `skills/install.py`.

`h3_capabilities` returns `coverage` classifying all 29 ComfyUI nodes, all 158 HTTP routes (`mcp_covered`, `internal_mcp`, `ui_only`), 8 skills, and feature groups. Arbitrary transport paths, secret API key writes (`/h3c/story/key`), global ComfyUI queue clearing, browser synchronization, editor graph compilation, WebAudio waveform/beat analysis, playback/layout/session Undo, and disabled legacy `mode: "replace"` bridge generation remain outside the MCP tool surface (while unified Join Bridges `insert`, `flf2va`, and zero-time `edit` are fully covered).

`H3C_ContinuityProtection` is graph guidance (`enabled` default on, `strength` default `0.70`, `mode` `'full'` [default], `'photometric'`, `'contrast_only'`, or `'wavelet_ot'`, Veda-compatible DiT `feature_guard` default `0.55`, opt-in zero-VAE `tail_noise_aug` default `0.0`, opt-in `seam_adapter_strength` default `0.0`, `on_context_windows` default `'auto'` [`'auto'`/`'error'`], plus optional experimental native-attention `attention_balance` / `attention_blocks`), inspectable with `h3_inspect_nodes(node="H3C_ContinuityProtection")`; there is no separate tool or Timeline JSON control. In a captured workflow, feed it the sampling model and native Timeline latent/segment, then route its model to the guider, latent to the sampler and **returned segment to Save Segment**. Old pixel `context_noise` must be off. Under `on_context_windows="auto"` (default), it coordinates with `H3C_ContextWindows` (and ComfyUI's native `MiniMaxH3ContextWindows`) in either node wiring order: single-window clips strip the unused window handler on a local copy so full protection runs, while multi-window continuing, spatially masked, and `cut_memory` (when `strength > 0`) clips run **windowed protection** (full-tensor `post_cfg` `x0` stabilization after window fusion, cached `h3c_memory` reference stabilization, window-aware `feature_guard`, `tail_noise_aug`, `seam_adapter`, and exact restoration while skipping `attention_balance`); only pure multi-window `cut_memory` clips with `strength=0.0` and no carried/ending/spatial-mask regions pass through with a warning (preserving disk cache). Set `on_context_windows="error"` to reject Context Windows with `ValueError` in either order. Active protected continuations, visual chunk patches, and `cut_memory` clips cache and lazy-load through `H3C_DiskCache` (keyed on active protection parameters and the clean scene-root anchor stamp/digest, with verified cached receipt validation on Save), while disabled and fresh pass-through paths keep cache hits (ignoring `strength`, `mode`, `attention_balance`, `attention_blocks`, `feature_guard`, `tail_noise_aug`, and `seam_adapter_strength`). Adding/toggling it does not invalidate old takes automatically: Regenerate or start an independent generation. See [long chains](../guide/continuity/long-chains.md#h3-continuity-protection) for details.

## Verification evidence

| Client / path | Verified | Skills activation |
| --- | --- | --- |
| Python MCP SDK 2.3.0 (`h3c-mcp` v0.2.0) | Real stdio tools (92), resources, 3 MCP Prompts, offline startup resilience, `ImageContent` frame/still viewing, and SEP-2640 Skills `skills/list` + `skills/get`. | Extension conformance passes with an extension-aware SDK client. |
| Antigravity (`mcp_config.json` stdio) | Registered `h3-continuity` launcher verified both online (`--check` + stdio `initialize`/`list_tools`/`list_prompts` against live ComfyUI) and offline (starts cleanly and serves all 92 tools + 3 prompts when ComfyUI is unreachable). | Reads `skill://` resources via `h3_read_guidance` or installed filesystem pack. |
| Codex CLI 0.166.0 | Process-local app-server initialized the adapter and discovered tools plus fixture resource. | Automatic activation unverified; use `h3_read_guidance` or `skills/install.py`. |
| Claude Code 2.1.316 | Isolated configuration registered the stdio launcher; `mcp list` reported Connected and `mcp get` resolved it. | Automatic activation unverified; use `h3_read_guidance` or `skills/install.py`. |
| `uv` + isolated wheel/venv | Both `--check` launchers work from another cwd with spaces in paths; wheel imports without ComfyUI/torch. | Skill source remains the configured host. |

Reproduce smoke checks with `uv run --project mcp_adapter python tools/mcp_client_smoke.py --clients`, and run the adapter test suite with `uv run --project mcp_adapter python -m unittest discover -s mcp_adapter/tests -t mcp_adapter -v`.
