---
name: h3-continuity-api
description: Use when driving H3 Continuity Studio programmatically over MCP (h3c-mcp) or HTTP — including h3_capabilities, h3_get_project, h3_save_project, h3_inspect, h3_plan_video, h3_render_video, h3_story, h3_stills, h3_takes, h3_library, unified Studio projects (/h3c/projects/*), Studio editing routes (/h3c/story/chunk-edit, /h3c/timeline/flatten), Timeline API v1 (/h3c/api/v1), /h3c/timeline/prepare, clip-edits-1 and requires flags, revision conflicts and held jobs.
---

# Driving H3 Continuity Studio from code

## MCP workflow (`h3c-mcp`)

Run `h3c-mcp` (from `mcp_adapter`) over stdio (or one-off `python -m h3c_mcp --call TOOL --arguments JSON`). Start with `h3_capabilities`, `h3_read_guidance` (`h3c://docs/MCP.md`), and `skill://<name>/SKILL.md` resources.

1. **Load & inspect:** `h3_list_projects` -> `h3_get_project` returns `document_json` + `revision`. Preserve exact uint64 seeds and opaque metadata. Non-empty `unsupported_features` opens read-only: fork a clean copy via `h3_library` `duplicate` rather than editing in place.
2. **Author & set `requires` flags:** Include the matching `"requires"` feature flag(s) in `timeline` whenever using modern features:
   - `"dialogue-cues-1"` (`timeline.dialogue`), `"box-audio-windows-1"` (`audio_clips[].box_windows`), `"video-layers-1"` (`boxes[].layers` + `switch`), `"timeline-tracks-1"` (`tracks`, `boxes[].track`/`start`, `overlap_switches`, `text_lanes`), `"scene-map-1"` (`boxes[].scene_map` when `on: true`), `"clip-edits-1"` (`trim_in`, `trim_out`, `source_take`, `freeze`, `patches[]`, `markers[]`; see `h3-continuity-editing`).
3. **Save cleanly:** Call `h3_save_project` with `expected_revision`. Reread on `409` revision/busy/ownership conflicts; never auto-merge (browser debounced autosave and Undo are separate). Register/capture graphs via Studio or `h3_register_workflow` `{ui, api}` (graph edits require deliberate recapture; never invent editor-to-API conversions; manage `H3C_ContinuityProtection` in the captured graph per `h3_inspect` `nodes` + `h3-continuity-joins`).
4. **Mandatory pre-render gate (`h3_inspect` + `h3_plan_video`):** Before queueing any GPU render, run `h3_inspect` (`prompt_fields`, `status`) and `h3_plan_video` (read-only) and verify:
   - Resolved `mode` (`t2va`/`flf2va`/`ref2va`), `tags`, `delivered_range`, and exact `guides`.
   - Zero unbound `<Subject N>` (`prompt_fields`), zero FX/framing/speed/lighting lint warnings, zero `seam_warnings` / `timing_conflicts`.
5. **Render & reconcile:** Keep saved `Idempotency-Key` + returned handle. `h3_render_video` submits **one** unit per call on native profiles (`h3_job_status` / `h3_resume_job` never auto-queue the next); managed profiles progress server-side. Never mask held/ambiguous receipts with a new key/sequence; retain the adapter state directory across restarts. Only explicit human attestation may call managed `h3_abandon_job`. Native global Stop and replacement bridges are unavailable.
6. **Story, checkpoints, takes & media:**
   - `h3_story` exposes `outline`, `expand`, `ripple`, `check`, `still_prompts`, `templates`, `settings`, and `bible` (`status`/`apply`/`assign`); `h3_stills` prepares still guides. Async actions return jobs (`h3_job_status`) whose proposals must be explicitly applied/saved.
   - `h3_library` manages unified `/h3c/projects/*` entries (`list`, `load`, `delete`, lightweight JSON `checkpoint` / `restore`, `duplicate`, `export_json` / `import_json`).
   - `h3_takes` lists/switches/rates takes and previews scoped deletion before deleting. `h3_upload_asset` uploads bytes from allowed local roots; `h3_download_artifact` verifies hash/size. Browser layout, playback, history, and beat/waveform snap remain browser-only.

## HTTP Timeline API v1 (`/h3c/api/v1`) & Studio Projects (`/h3c/projects`)

For new productions without a custom graph (server holds graph, revisions, durable jobs; see `timeline-api` guide + `examples/timeline_api.py`):

1. `GET /h3c/api/v1/capabilities` — schemas, `limits`, profile readiness/digests (e.g. `native-turbo4`), `jobs: {held, waiting, blocked_by}`. Read task library choices first; pin project profile digest.
2. `POST /h3c/api/v1/assets` — multipart `{kind: picture|guide|audio|video|whisper, file, expected_sha256?}`. Same bytes keep one `asset_id` and accrue `permitted_uses` (`guide`/`plate`/`candidate` bindings require a `guide` PNG upload). Bind in `project.assets` (`picture` `image17+`, `audio_clip` `audio1..3`, `voice_clip` `audio4+`, `guide`, `plate`, `reference_replacement`, `candidate`, `whisper`).
3. `POST /h3c/api/v1/projects` (saved `Idempotency-Key`) — `{name, profile, settings, timeline, assets, consumer?, semantic_boxes?}`. Only `settings.width` & `height` (multiples of 32 within ±5% pixel count of profile) can differ (`409 immutable_profile` / `invalid_production_size` otherwise). `PUT /projects/{id}` updates with `expected_revision` (omit `profile`).
4. `POST /projects/{id}/plan` — `{"expected_revision": N, "selection": {"kind": "all"} | {"kind": "boxes", "ids": [...], "rerender": true}}` -> unit actions (`render`/`reuse`/`blocked`), dependencies, `plan_sha256`.
5. `POST /projects/{id}/jobs` (`Idempotency-Key` + `plan_sha256`) -> poll `GET /jobs/{id}` (`accepted` -> `queued` -> `running` -> `succeeded` | `failed` | `needs_reconciliation`). Verify downloads via `GET /artifacts/{id}` + `.../download` (size, SHA-256, decoded media).
6. **Recovery, takes, Studio projects & editing routes:** Re-poll or `POST /jobs/{id}/resume` after disconnects; never reuse keys with modified bodies (`409 idempotency_conflict`). Held `needs_reconciliation` jobs block later jobs until reconciled or abandoned by a human (`POST /jobs/{id}/abandon` with `confirm_prompt_id`). `GET /projects/{id}/takes?box=ID` + `POST .../takes/use`; `GET /projects/{id}/workflow?mode=fork|attached` (Studio export). Note: the Managed Project API (`/h3c/api/v1/projects`, `h3_continuity/timeline_api/`) stays frozen for patches and flatten — use Studio routes / native `H3C_Timeline` for `clip-edits-1` (`h3-continuity-editing`). Studio projects & checkpoints live under `/h3c/projects` (`GET`, `GET|DELETE /{id}`, `POST /{id}/save`, `POST /{id}/checkpoints`, `POST .../checkpoints/{cid}/restore`, `POST .../duplicate`, `GET .../export`, `POST /h3c/projects/import`). Studio editing HTTP routes: `POST /h3c/story/chunk-edit` (multi-turn chunk AI Assist), `POST /h3c/story/bridge-draft` (AI Draft Bridge), `POST /h3c/patches/extract-frame` (pure-PyAV frame extraction for `keyframe_chunk` / `Fix Still Frame`), and `POST /h3c/timeline/flatten` (two-tier Instant CPU vs GPU Flatten). Always access via authenticated proxy.

## Graph preparation (`/h3c/timeline/prepare`) & Studio transfers

- **`POST /h3c/timeline/prepare`** (see `external-timeline` guide + `examples/external_timeline.py`): validates asset hashes against an owned ComfyUI API graph (`{version, name, timeline, settings, workflow: {api, timeline_node, ui?}, assets, semantic_boxes}`), returns per-box inspection + `fingerprint` without uploading/loading models. Render box-by-box with one `external_timeline.py` owner per unique sequence name (resume with identical command; stop and inspect manually on ambiguous `submitting` receipts). Done = all boxes fresh, `next: null`, expected duration, retrievable `_full.mp4`.
- **Studio UI:** **Saved · Checkpoints ▾** in the header saves and restores lightweight JSON checkpoints; **Project settings** handles shared prompt & visual style (`ComboField`), chain settings, **Duplicate**, **Export/Import project JSON**, and **New project** (keeps uploaded assets).
