# MCP for Codex, Claude Code, and Antigravity

The standalone **h3c-mcp** adapter (`v0.2.0`) lets an AI agent use saved Studio projects, Library Manager organization, non-destructive timeline editing, Story & prompt AI assist, stills, scene maps, render tools, multimodal frame inspection, MCP Prompts, and the eight H3 skills. Your agent launches it over stdio. The adapter calls the configured ComfyUI HTTP URL, on this computer or another host. Studio does not need an open browser, and the adapter starts cleanly even when ComfyUI is offline (syncing host resources once ComfyUI starts).

## Install and check

Update the H3 Continuity node on the **Studio host**, install its `requirements.txt` with ComfyUI's Python and restart it when convenient. The host must provide `/h3c/agent/catalog` (agent API v1). Updating only the adapter cannot add routes to an older host.

Install [uv](https://docs.astral.sh/uv/getting-started/installation/) or use Python **3.11 or newer** in a separate virtual environment. MCP dependencies belong in the adapter environment, separate from ComfyUI. Models and writer providers still need their usual Studio configuration.

With a checkout at `C:\AI Tools\Continuity Studio`, run in PowerShell:

```powershell
uv run --project "C:\AI Tools\Continuity Studio\mcp_adapter" h3c-mcp --studio-url http://127.0.0.1:8188 --workspace-root "C:\My Projects" --check
```

On macOS/Linux, use your checkout's absolute path:

```sh
uv run --project "/opt/Continuity Studio/mcp_adapter" h3c-mcp --studio-url http://127.0.0.1:8188 --workspace-root "$PWD" --check
```

`--check` prints one JSON diagnostic with the host version, skill/profile counts and render readiness. It queues no work. Ordinary server mode reserves stdout for MCP and sends diagnostics to stderr. Pass `--timeout` (or `H3C_STUDIO_TIMEOUT`, default `30` seconds) to tune HTTP timeouts; long synchronous routes (video build, video import, flatten, duplicate, LLM drafting) automatically use `max(timeout * 4, 180)` seconds.

To run a single tool without registering the server, for scripts or to try a request, pass `--call` with the tool name and `--arguments` with its arguments. Arguments can be a JSON object, `@file` or `-` for standard input:

```powershell
'{"kind":"native"}' | uv run --project "C:\AI Tools\Continuity Studio\mcp_adapter" h3c-mcp --studio-url http://127.0.0.1:8188 --call h3_list_projects --arguments -
uv run --project "C:\AI Tools\Continuity Studio\mcp_adapter" h3c-mcp --call h3_get_project --arguments "@C:\My Projects\target.json"
```

Piping or a file avoids shell quoting differences; Windows PowerShell 5.1 strips the inner quotes from inline JSON.

The tool's result is printed as one JSON line. Arguments are validated as an MCP client's would be. On failure, an `{"ok":false,"error":...}` diagnostic goes to stderr with exit code 1. Each call is independent: keep revisions, request keys and job handles yourself, and use the same `--state-dir` for job tools.

An isolated venv is an alternative, including for machines without uv:

```powershell
py -3.13 -m venv "C:\AI Tools\h3c-mcp-env"
& "C:\AI Tools\h3c-mcp-env\Scripts\python.exe" -m pip install "C:\AI Tools\Continuity Studio\mcp_adapter"
& "C:\AI Tools\h3c-mcp-env\Scripts\h3c-mcp.exe" --studio-url http://127.0.0.1:8188 --check
```

Use `python3 -m venv /path/to/h3c-mcp-env`, then its `bin/python -m pip install /path/to/checkout/mcp_adapter` and `bin/h3c-mcp` on macOS/Linux. An installed wheel contains the adapter; skill bodies always come from the configured Studio host. Reinstall after adapter changes.

## Register the launcher

These configurations register the stdio launcher with your agent. Keep each path absolute and do not add `--check` to a server launcher.

### Codex

```powershell
codex mcp add h3-continuity -- uv run --project "C:\AI Tools\Continuity Studio\mcp_adapter" h3c-mcp --studio-url http://127.0.0.1:8188 --workspace-root "C:\My Projects"
codex mcp list
codex mcp get h3-continuity
```

For the venv install, replace `uv run ... h3c-mcp` with the absolute `h3c-mcp.exe` (or `bin/h3c-mcp`) path. In Codex, `/mcp` shows the active server and tools. See the [official Codex MCP documentation](https://learn.chatgpt.com/docs/extend/mcp?surface=cli).

### Claude Code

```powershell
claude mcp add --transport stdio h3-continuity -- uv run --project "C:\AI Tools\Continuity Studio\mcp_adapter" h3c-mcp --studio-url http://127.0.0.1:8188 --workspace-root "C:\My Projects"
claude mcp list
claude mcp get h3-continuity
```

The default Claude scope is local to the project. Add `--scope user` before the server name if you want the launcher available across projects. Use `/mcp` inside Claude Code for connection status. A direct executable or uv needs no `cmd /c` wrapper. See [Claude Code's MCP documentation](https://code.claude.com/docs/en/mcp).

### Antigravity

Add an `h3-continuity` entry under `mcpServers` in your Antigravity MCP config (`~/.gemini/config/mcp_config.json`, or `C:\Users\<you>\.gemini\config\mcp_config.json` on Windows). Because Antigravity stdio entries take `command`, `args`, and `env` without a separate `cwd` field, use absolute paths:

```json
{
  "mcpServers": {
    "h3-continuity": {
      "command": "C:\\AI Tools\\Continuity Studio\\mcp_adapter\\.venv\\Scripts\\h3c-mcp.exe",
      "args": [
        "--studio-url",
        "http://127.0.0.1:8188",
        "--workspace-root",
        "C:\\My Projects"
      ],
      "env": {
        "H3C_STUDIO_URL": "http://127.0.0.1:8188"
      }
    }
  }
}
```

You can also use `"command": "uv"` with `["run", "--no-progress", "--quiet", "--project", "<checkout>/mcp_adapter", "h3c-mcp", ...]`. Because `h3c-mcp` starts cleanly even when ComfyUI is offline, Antigravity can load the server at session start without errors and query Studio once ComfyUI is running.

## Remote Studio and authentication

The client-to-adapter connection stays stdio. Point **the adapter** at the remote Studio, including a reverse-proxy prefix:

```powershell
uv run --project "C:\AI Tools\Continuity Studio\mcp_adapter" h3c-mcp --studio-url https://studio.example.com/comfy --workspace-root "C:\My Projects" --token-env H3C_STUDIO_TOKEN --check
```

`H3C_STUDIO_URL` supplies the default URL when no flag is given. A token in `H3C_STUDIO_TOKEN` becomes the HTTP `Authorization: Bearer` header; `--token-env` selects another variable. An unset variable means no authentication header. Keep credentials out of URL arguments and shared config. Use your existing authenticated Studio proxy; this adapter does not add an HTTP listener or authentication to ComfyUI. Redirects are refused: configure the final URL.

Start the agent with the token available in its environment. Codex stdio configuration can explicitly forward it:

```toml
[mcp_servers.h3-continuity]
command = "uv"
args = ["run", "--project", "C:\\AI Tools\\Continuity Studio\\mcp_adapter", "h3c-mcp", "--studio-url", "https://studio.example.com/comfy", "--workspace-root", "C:\\My Projects"]
env_vars = ["H3C_STUDIO_TOKEN"]
startup_timeout_sec = 30
```

Claude project `.mcp.json` can use environment expansion, without storing a token value:

```json
{"mcpServers":{"h3-continuity":{"type":"stdio","command":"uv","args":["run","--project","C:\\AI Tools\\Continuity Studio\\mcp_adapter","h3c-mcp","--studio-url","https://studio.example.com/comfy","--workspace-root","C:\\My Projects"],"env":{"H3C_STUDIO_TOKEN":"${H3C_STUDIO_TOKEN}"}}}}
```

Local upload/download paths refer to the **adapter computer**. Repeat `--workspace-root` to allow more directories; the default is the launcher's working directory. Original bytes are uploaded; managed artifact downloads verify size and SHA-256 before replacing a local file. Native media descriptors refer to files on the Studio host and have the native route's weaker integrity contract.

## First requests, prompts and skills

Ask your agent:

> Call h3_capabilities, read skill://h3-continuity-video/SKILL.md with h3_read_guidance, then list saved native projects. Report readiness and missing snapshots before changing anything.

The server also exposes three built-in MCP Prompts (`author_story`, `render_and_review`, `continuity_audit`) plus `io.modelcontextprotocol/skills` (`skills/list` and `skills/get`) and ordinary MCP resource reads (`skill://<name>/SKILL.md`, `h3c://docs/*.md`, `h3c://examples/*.py`, `h3c://instructions`). Every manifest includes complete frontmatter and exact file-byte hashes/sizes from the host.

Extension discovery, reading a resource, and activating a client skill are different things. A client that discovers tools can always use `h3_read_guidance` even if it does not activate extension skills. For filesystem skills, run the installer from a checkout matching the host:

```powershell
python "C:\AI Tools\Continuity Studio\skills\install.py" --target "$env:USERPROFILE\.agents\skills" --target "$env:USERPROFILE\.claude\skills"
```

It links all eight skills (Windows junctions), preserving ordinary existing folders. Remote host guidance takes precedence over an older local copy. Detailed per-tool parameter contracts and verification evidence are in [docs/MCP.md](https://github.com/KadoBOT/ComfyUI-H3-Continuity-Studio/blob/main/docs/MCP.md).

## Tool reference (92 tools)

| Category | Tools |
| --- | --- |
| **Host & discovery** | `h3_capabilities`, `h3_read_guidance`, `h3_inspect_nodes`, `h3_list_refmods`, `h3_list_loras`, `h3_inspect_audio` |
| **Projects & checkpoints** | `h3_list_projects`, `h3_get_project`, `h3_create_project`, `h3_save_project`, `h3_register_workflow`, `h3_export_workflow`, `h3_project_export_json`, `h3_project_export_archive` (`.h3c-archive.zip` media backups; default `include_archived_takes=false` automatically bundles archived `takes/` folders pinned by active timeline `source_take`, `audio_source_take`, `freeze.source_take`, and `patch.source_take` pointers while omitting unreferenced historical takes, pass `include_archived_takes=true` for full take history, and inspect `archive_manifest.json` `missing_takes`/`missing_assets` for unresolved take references), `h3_export_dataset` (`include_lineage_parents=True` by default, `dry_run` preview mode, and `lineage_parent_count`/`verified_pair_count`/`orphaned_continuation_count`), `h3_project_import_json`, `h3_project_import_archive`, `h3_project_manage`, `h3_checkpoints` (`save` with `kind`, `restore`, `diff`, `cherry_pick`, `delete`), `h3_backup_settings` (`get`, `update`) |
| **Library Manager** | `h3_library_search`, `h3_library_update_meta`, `h3_library_lifecycle`, `h3_library_folders`, `h3_media_pool_list`, `h3_media_pool_bins`, `h3_media_pool_assets` |
| **Timeline & render** | `h3_timeline_status`, `h3_timeline_regeneration`, `h3_timeline_edit` (including `visual_boxes` & `lock_to_boxes` auto-compiled via `/h3c/patches/mask-from-boxes`, `extend_clip`, `retime_box`, `reframe_box` (`crop_x` `-1..1`), `memory="framepack"`, `ripple_markers` default `true` for automatic marker rippling/clamping, and unified post-mutation reconciliation across structural clip ops with an optional `reconciliation` summary for clamped/dropped `overlap_switches`, `bridges`, `cut_transitions`, `audio_windows`, and `cast_memory`), `h3_plan_video` (with `preflight_warnings` & `preflight_summary` on batch plans), `h3_vram_estimate` (advisory pre-render GPU VRAM headroom, OOM risk tier, local LLM residency, and duration estimate), `h3_render_video`, `h3_timeline_build_video` (with social `aspect_preset` and `framing_mode` reframing), `h3_delivery_queue` (persistent sequential multi-format/multi-aspect delivery render queue: `enqueue`, `list`, `start`, `cancel`, `retry`), `h3_export_stems`, `h3_export_interchange` (canonical FCPXML 1.11 / EDL / OTIO / ZIP with `[in_frame, out_frame)` range slicing, stems, loudness, `include_media`, and managed snapshots), `h3_export_subtitles`, `h3_import_subtitles`, `h3_timeline_flatten`, `h3_timeline_export_nle` (direct inline text or SHA-256-verified local `output_path` streaming over the same FCPXML 1.11 / OTIO / EDL / ZIP engine), `h3_continuity_identity_matrix` (cross-clip identity consistency matrix, CUSUM drift onset & `selected`/`framepack` anchor recommendations) |
| **Media & visual review** | `h3_upload_media` (including `kind="mask"` for spatial patch masks and `kind="lut"` for `.cube` LUTs), `h3_import_video`, `h3_extract_frame`, `h3_download_media`, `h3_view_image`, `h3_list_luts`, `h3_set_color_grade` |
| **Takes** | `h3_takes_list`, `h3_takes_use`, `h3_takes_clear`, `h3_takes_rate`, `h3_takes_delete`, `h3_generations_history` |
| **Story & Prompt AI** | `h3_story_templates`, `h3_story_settings_get`, `h3_story_settings_update`, `h3_story_run` (including `visual_boxes` & `chunk_media_mode` on `expand`), `h3_story_draft` (including `visual_boxes` on `chunk_edit`), `h3_story_bible_status`, `h3_story_bible_update`, `h3_prompt_fields`, `h3_prompt_convert`, `h3_prompt_assist` |
| **Prompt presets** | `h3_list_prompt_presets`, `h3_save_prompt_preset`, `h3_delete_prompt_preset`, `h3_apply_prompt_preset` |
| **Workspace Cast library** | `h3_list_cast_assets`, `h3_save_cast_asset`, `h3_delete_cast_asset`, `h3_import_cast_assets` |
| **Stills, references & scene maps** | `h3_stills_sources`, `h3_stills_pin`, `h3_stills_prepare`, `h3_stills_generate`, `h3_stills_generate_batch` (prepares batches in chunked `POST /h3c/stills/prepare-batch` requests with automatic 404/405 fallback), `h3_references_catalog`, `h3_references_prepare`, `h3_references_generate`, `h3_references_approve`, `h3_still_prompt_instructions`, `h3_image_description_read`, `h3_image_description_update`, `h3_scene_map_images`, `h3_scene_map_preview` |
| **Jobs** | `h3_batch_jobs`, `h3_job_status`, `h3_cancel_job`, `h3_resume_job`, `h3_abandon_job` |

## Saved editing and recovery

Choose an explicit managed target `{"kind":"managed","id":"<uuid>"}` or native target `{"kind":"native","project_id":"<id>","timeline_node":"<node>"}`. Either use `h3_timeline_edit` for typed revision-checked NLE, Structured Prompt JSON (`prompt_spec`), Join Bridges, Cut Transitions / J-L split edits, Story, Cast, and settings edits (boxes via `upsert_box` including optional visual-only `color` labels as `#RRGGBB` hex strings or `""`/`null` to clear without invalidating renders, non-destructive `disabled` under `clip-edits-1`, and `memory="framepack"` O(1) hierarchical memory pyramids for long multi-scene timelines, seamless last-clip `set_loop`, long-chain settings via `set_chain_settings` including `audio_continuation` and `vae_calibrator_strength`, trims, retiming via `retime_box` (`speed` `0.25..4.0`, `reverse`, `audio_pitch_preserve`), splits, freezes, patches, markers, layers, Join Bridges via `upsert_bridge`/`remove_bridge` across `insert`, `flf2va`, and zero-time `edit` modes, deterministic CPU cut transitions and J/L audio split edits via `upsert_cut_transition`/`remove_cut_transition`, structured clip/layer prompts via `set_prompt_spec`/`patch_prompt_spec`/`detach_prompt_spec`, per-clip LoRA overrides via `set_box_loras` (discover installed LoRA files and bundled/external H3 `continuity_weights` status with `h3_list_loras`), persistent track locking via `set_track_lock` (`track_id`, `locked`, blocking edits on locked tracks with `409 track_locked` until unlocked), audio clips including `through_bridges` and per-clip mixing (`gain_db`, `fade_in_sec`, `fade_out_sec`, `volume_keyframes`, `muted`, `solo` via `audio-mix-1`), scene maps, Cast entities/style/box cast/schedule via `upsert_cast_entity`/`remove_cast_entity`/`set_bible_style`/`set_box_cast`/`set_box_schedule`, Story brief via `set_story`, and `pin_target_audio`), or read the whole `document_json` with `h3_get_project`, edit it with an exact-integer JSON parser, and save with `h3_save_project` under the returned revision (native `h3_save_project` and `h3_project_import_json` also accept an optional non-empty Library `folder`; every native project belongs to a folder defaulting to the protected `"General"` folder, and `h3_library_search(include_projects=False)` returns fast folder-and-count summaries with nullable deduplicated `total_disk_bytes` (`null` while any workspace sequence is uncached; pass `compute_total=True` to warm the cache and populate `total_disk_bytes`, or pass `sort="size"` to inspect per-project `disk_bytes`) while `h3_library_folders(action="delete", ..., move_to=...)` relocates projects before removing a custom folder; use `h3_takes_delete(scope="unused", dry_run=True)` to preview sequence-wide archived take cleanup before applying). For AI story and Cast authoring, run `h3_story_run` (`write` for full timed story + Cast + prompts, `cast` to generate/extract/sync Cast, `outline`/`expand`/`ripple` for stage-by-stage editing) and poll via `h3_job_status`. Keep unknown metadata, `uint64` seeds, source audio clocks, manual prompts and acceptance records intact.

### Structured Prompt JSON (`prompt_spec` v1) workflow (MCP)

Clips and video layers store typed `prompt_spec` v1 JSON (`requires: ["structured-prompts-1"]`) that the Studio host deterministically compiles into clean, label-free MiniMax-H3 shot prose on save and render. **Default to `prompt_spec` v1 (not raw `prompt` strings)** whenever creating new stories or authoring in advanced mode:

1. **Author directly or via AI Story Writer:** Set `prompt_detail: "advanced"` on `timeline.story` and pass `advanced=True` to `h3_story_run` (`write`/`expand`/`ripple`), OR author/patch clips directly with `h3_timeline_edit` (`set_prompt_spec` / `patch_prompt_spec` with `advanced: true`). Keep ALL camera framing, shot size, angle, lens, 1- or 2-axis camera movement, focus, bokeh, and depth-of-field wording strictly inside `shots[].composition` and `shots[].camera_chain`—never in `summary`, `style`, `subject_definitions`, `retention_analysis`, `shots[].style`, `subject_state`, `action_chain`, `environment_feedback`, `lighting`, `continuity`, or `overall_soundscape`.
2. **Convert legacy raw prompts & guard against overwrites:** Convert any legacy raw prompt with `h3_prompt_convert(mode="deterministic", target=..., expected_revision=..., box_id="b1")` (or `mode="ai"` for pure-prose decomposition). Use `patch_prompt_spec` to deep-merge top-level or per-shot subfields without clobbering sibling keys, or `detach_prompt_spec` (with optional `carry_ms`) to return a clip to raw text. Sending a conflicting raw `prompt` via `upsert_box`/`upsert_layer` onto a `prompt_spec`-backed clip fails with `400 invalid_arguments` so structured data is never silently lost.
3. **Check save `prompt_warnings`, inspect & AI-assist:** Native `h3_save_project` and `h3_timeline_edit` responses automatically attach `prompt_warnings` whenever structured clips trigger lint warnings; inspect before rendering with `h3_prompt_fields` (catching `non_camera_field_camera_leak`, `summary_camera_leak`, `camera_axis_clash`, `camera_height_clash`, `dof_focus_clash`, `static_camera_motion_clash`, `unbound_subject_ref`, and `unsolicited_screen_fx`) and refine fields via `h3_prompt_assist` (forwarding `prompt_spec` + `field_path`).

### Join Bridges workflow (MCP)

To smooth a cut seam between two rendered clips (`b1` -> `b2` where `b2` has `cut: true`) without altering total video duration or locked audio tracks:

1. **Author the bridge** with `h3_timeline_edit` (`upsert_bridge`): set `bridge_mode="edit"`, `left_frames=18`, `right_frames=19` (default `37f` grid-native preset), optional `bridge_camera` (e.g. `{"movement_id": "move-whip-pan", "variant_id": "whip-right", "movement": "Whip-pan", "direction": "right", "speed": "fast", "amplitude": "large"}`), `seam_mode="motion_blur"`, and `bridge_audio_mode="keep_original"`. For inserting new time between clips instead, use `bridge_mode="flf2va"` (`bridge_frames=37`) or `bridge_mode="insert"` (`bridge_frames=29`).
2. **Optionally draft the prompt** with `h3_story_draft(kind="bridge", before_box_id="b1", after_box_id="b2", bridge_mode="edit", left_frames=18, right_frames=19, camera=..., seam_mode="motion_blur", audio_mode="keep_original")` and save the reviewed prompt via `h3_timeline_edit` (`upsert_bridge`).
3. **Plan and render** with `h3_plan_video(selection={"kind": "bridges", "ids": ["b2"]})` followed by `h3_render_video` under a durable `request_key`, then poll `h3_job_status`.
4. **A/B compare or switch takes** without re-rendering by toggling `bypass=true`/`false` via `upsert_bridge` and rebuilding via `h3_timeline_build_video`, or switching earlier bridge takes with `h3_takes_list` / `h3_takes_use`. Remove any bridge with `remove_bridge` (keeping `cut: true` intact).

Native projects saved before execution snapshots existed remain editable. To run them, save or render a configured workflow in Studio (capturing its API prompt), or call `h3_register_workflow` with matching editor and executable API exports (use `h3_inspect_nodes` to inspect ComfyUI graph nodes such as `H3C_ContinuityProtection`, `H3C_SceneMemoryLoRA`, and `H3C_DiskCache`). The adapter cannot compile an arbitrary editor graph or read unsaved browser edits. Changed wiring or computed bindings require a fresh snapshot. Managed projects stay on their configured profile; use `h3_export_workflow` (`fork` or `attached`) when needed.

There is no browser synchronization or automatic merge. An older browser save may overwrite newer work where existing guards allow it. A revision conflict requires rereading and a deliberate edit. Busy sequences, managed leases and checkpoints retain their guards. Restoring a named checkpoint via `h3_checkpoints` restores takes and `current.json` in-place after automatically saving a `"Before restore"` safety checkpoint; browser Undo is session history, not a remote revision rollback.

Plan before rendering (`h3_plan_video`; pass `selection={"kind": "all", "include_outdated": true}` on native targets to walk outdated clips/layers, required rebuilds, and affected bridges in canonical batch order via `POST /h3c/timeline/batch-plan`, and `unfreeze_ending: true` on native `kind="boxes"` when a continuing follower is scheduled to rebuild next). A native `h3_render_video` submit with default `server_batch=false` queues **one eligible box, bridge, layer, patch, or flatten unit** (or `takes_count` unique-seed runs); `h3_job_status` (read-only, with optional `wait_seconds` up to 60s and MCP progress notifications) never queues the next unit. Pass `server_batch=true` on native `kind="all"` with `takes_count=1` to run a persistent multi-step batch on the ComfyUI server (`POST /h3c/timeline/batches`, returning `JobHandle(kind="batch")`); monitor, pause (graceful or `immediate=true`), resume (retrying a `step_failed`/`step_interrupted` step by default or skipping it with `skip_failed=true`), or cancel server batches with `h3_batch_jobs` (`list`, `get`, `pause`, `resume`, `cancel`) or pass `JobHandle(kind="batch")` directly to `h3_job_status` (stops waiting on `paused`), `h3_resume_job` (supports `skip_failed=true`), and `h3_cancel_job` without a local receipt. Managed jobs continue on the server. Retain each request key, job handle, plan and adapter state directory. Default receipts live under `%LOCALAPPDATA%\h3c-mcp` on Windows, `$XDG_STATE_HOME/h3c-mcp` or `~/.local/state/h3c-mcp` elsewhere; `--state-dir` overrides it. Reuse the same directory across restarts.

A lost acknowledgement stays `needs_reconciliation` until queue/history or Story request attribution proves ownership. Poll (`h3_job_status`) or reconcile (`h3_resume_job`) the retained handle; do not create another key to hide uncertainty. No receipt expiry or automatic retry submits duplicate native work. Non-batch native global cancellation is unavailable through MCP; use Studio to stop the identified prompt. Scoped server batch, Story, and managed cancellation (`h3_cancel_job`) are available.

| Symptom | Action |
| --- | --- |
| Connection refused / host offline | Start Studio and rerun the same launcher with `--check` (the MCP server itself stays up offline). |
| Missing catalog / version mismatch | Update the node on the serving host as well as the adapter. |
| No ready profile/model | Configure the existing graph/models in Studio; the adapter does not install weights. |
| Execution snapshot required | Save/capture matching UI + API workflow data via Studio or `h3_register_workflow`; old projects remain editable. |
| `revision_conflict` / `plan_conflict` | Reread with `h3_get_project` and inspect changes, then deliberately save/replan. |
| Held/unknown job | Retain receipts and poll/resume existing evidence; do not resubmit or clear the global queue. |
| Resource changed | Refresh the manifest and reread the host file. |
| No client skill activation | Read guidance via `h3_read_guidance` or install the filesystem pack. |

Generated Story/still results remain retrievable proposals until saved (`h3_save_project` or `h3_timeline_edit`); late results never replace newer authored data. Inspect resulting frames (`h3_extract_frame` + `h3_view_image`), audit multi-scene identity drift with `h3_continuity_identity_matrix`, and build full/draft video, bounded In/Out range slices, LUFS-normalized deliverables and stems, NLE interchange timelines (FCPXML 1.11 / CMX 3600 EDL / OTIO / ZIP via `h3_export_interchange` for range/stems/managed artifacts or `h3_timeline_export_nle` for direct local `output_path` streaming), or sidecar subtitles (`h3_timeline_build_video` / `h3_export_stems` / `h3_export_interchange` / `h3_timeline_export_nle` / `h3_export_subtitles` with optional `profile` including `dnxhr_mov`, `color_match`, `declick_seams`, `balance_clips`, `audio_clip_protection`, `room_tone_matching`, `in_frame`/`out_frame`, `loudness_preset`, or `loudness_target_lufs`) before creative acceptance. Scene-scoped room-tone matching and boundary cross-bedding across same-scene cuts (isolated at `new_scene` boundaries) is enabled by default (`room_tone_matching=true`) on video (`h3_timeline_build_video`), stem (`h3_export_stems`), interchange-with-stems (`h3_export_interchange` when `include_stems=true`), and continuous-latent exports; pass `room_tone_matching=false` to opt out for raw diagnostic exports. Legacy `mode: "replace"` replacement bridge generation, retired guide splitting/recheck, secret API key writes, browser playback/layout/Undo and browser beat/waveform analysis remain outside MCP.
