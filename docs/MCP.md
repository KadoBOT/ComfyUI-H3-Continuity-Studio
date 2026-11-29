# H3 Continuity MCP reference

For installation, local/remote URLs, credentials and client setup, see the [published MCP guide](../guide/automation/mcp.md). The standalone package is `mcp_adapter`; it uses stdio and the existing Studio HTTP boundary. This file is also served as `h3c://docs/MCP.md`.

## Identity and exact documents

Managed target: `{"kind":"managed","id":"<project UUID>"}`. Native target: `{"kind":"native","project_id":"<saved project id>","timeline_node":"2"}`. Legacy `story_node` and `graph` target fields are retired.

`h3_get_project` returns `document_json`, a JSON **string**, and `revision`. Managed revisions are `{"project":N}`; native revisions contain separate `project` and `snapshot` integers reflecting `h3c_projects/<project_id>/current.json` and `workflow_snapshot.json`. Pass the entire revision unchanged. Parse/edit/stringify authored documents with arbitrary-precision integers: seeds can be `18446744073709551615`. Preserve unknown creative/consumer fields and nested metadata. Inspection, plans and domain results use JSON strings too. Typed IDs/counters outside those strings are safe small metadata.

Native document shape: `{title,sequence,timeline,settings,story_settings,extra_widgets,...}`. Story premise, rules, template, per-clip `beat`, `ending_summary`, `story_outdated`, `prompt_origin`, and Cast entities live directly on `timeline` (`timeline.story`, `timeline.boxes[]`, `timeline.bible`). Other widget inputs from a captured workflow are in `extra_widgets`, using `node_id/type/widget_name` keys. Keep the exact keys returned by the read. Managed document fields are `{name,timeline,settings,assets,consumer,semantic_boxes?}`. Creation also needs an available `profile`; capabilities supplies its schema/readiness. Existing projects retain their pinned profile/digest.

An executable native snapshot is `{ui:<editor workflow>,api:<ComfyUI API prompt>}` with matching Timeline node identity. `h3_register_workflow` requires the current revision when replacing an existing snapshot. Supported literal/Primitive widget bindings are updated without detaching links; computed or changed wiring requires recapture. No editor-to-API compiler is provided. Snapshot registration and project saves are host operations; adapter receipt storage is separate.

An explicit recapture replaces the authoritative `workflow_snapshot.json` and synchronizes `current.json`. Linked Primitive numeric/text controls are updated in both the saved editor and API graph; an edit that would change an unedited shared consumer is refused. For timed text with `audio_sha256`, native planning derives a verified asset binding from the saved file-backed audio clip or a direct literal LoadAudio source. Existing preparation rechecks the bytes and transcript audio hash; computed audio needs an explicit supported source rather than bypassing verification.

## Core tools

| Tool | Inputs / result |
| --- | --- |
| `h3_capabilities` | Read host profiles, schemas, queue readiness, agent API version and capability classification. |
| `h3_read_guidance` | `uri`, default `skill://h3-continuity-video/SKILL.md`. Reads host text as ordinary context. |
| `h3_list_projects` | `kind:managed|native`, `cursor?`, `limit` 1–100. Keep cursors with their kind. Native rows read from `h3c_projects/` carry `title`, `sequence`, `boxes` and `checkpoints`. |
| `h3_get_project` | `target`; authored JSON, revision, readiness, managed inspection/status or native snapshot state. Native views list `unsupported_features`: Timeline `requires` entries this host cannot read. |
| `h3_create_project` | Managed `document_json` including profile and a durable `request_key`. |
| `h3_save_project` | `target`, `expected_revision`, full replacement `document_json`. No automatic merge. |
| `h3_register_workflow` | Native `target`, `workflow_json:{ui,api}`, `expected_revision?`. |
| `h3_export_workflow` | Managed `target`, `mode:fork|attached` (default fork); returns editor workflow JSON. Deliberate fork isolates native edits from the source project. |
| `h3_upload_asset` | Adapter-local `path`, `kind:picture|guide|audio|video|whisper`. Returns host asset identity/hash; bind returned IDs using the managed schema. |
| `h3_download_artifact` | Immutable managed `artifact_id`, allowed local `destination`. Hash/size verification precedes replacement. |
| `h3_plan_video` | `target`, `expected_revision`, `selection_json`, default `{"kind":"all"}`. Returns plan JSON and SHA-256; never queues. |
| `h3_render_video` | Same target/revision/selection plus `plan_sha256` and permanent `request_key`. Returns durable job handle. |
| `h3_job_status` | `job` handle; polls once, retains evidence/proposals, never submits native progression. |
| `h3_resume_job` | Reconciles the same job; never retries uncertain work. |
| `h3_cancel_job` | Scoped managed/Story cancellation. Native video/still hosts lack a safely scoped cancellation endpoint. |
| `h3_abandon_job` | Managed held jobs only, person's `reason` and matching `confirm_prompt_id`; no automatic abandonment. |

Managed selection follows Timeline API v1: `all`, or `boxes` with `ids`, `rerender?` and an optional reviewed continuity receipt. Native `all` picks the first missing take, retaining outdated takes until explicitly selected; `boxes` picks one requested box and `bridges` one requested insertion bridge (`ids` are before-box IDs). Only one native unit is submitted per call. Plan again after reviewing its result. A preflight requiring continuity rebuild returns affected work and a `{box,fingerprint}` receipt. Review it before placing that exact receipt in `selection_json.rebuild_continuity` and planning/submitting again. Consent modifies the submitted graph, never the saved Timeline.

## Domain tools and action payloads

Each domain tool has a finite `action` enum, `target`, `arguments_json` (default `{}`) and `expected_revision?`. Execution actions also take `request_key`. Payloads are JSON object strings; named fields below are the native route contracts. Project identity, Timeline, settings, workflow and prompt ID are resolved by the adapter and cannot be overridden. Host validation remains authoritative. Read [native references](TIMELINE-REFERENCES.md), [audio](TIMELINE-AUDIO.md) and [external Timeline](EXTERNAL-TIMELINE.md) for full nested schemas.

### h3_story

| Action | Arguments |
| --- | --- |
| `outline` | `total_seconds?`, `context_frames?`; creates or populates living per-clip `beat`s on `timeline` via the unified AI backend (wired ComfyUI `text_generator` or HTTP provider). |
| `expand` | `box_id`, `force?`; expands one clip's beat into a renderable H3 prompt using live preceding clips; skips `prompt_origin == "manual"` unless `force:true`. |
| `ripple` | `from_box_id`, `include_protected?`, `rendered_ids?`; rewrites eligible downstream `story_outdated` clips without blocking on single failures, protecting manual and rendered clips by default. |
| `check` | `boxes?`; continuity/colour review of rendered clips. |
| `still_prompts` | `instructions?`, `source?` and generator-specific conversion options from the still-prompt preparation contract. Keeps manually edited prompt state. |
| `templates` | No arguments; reads installed story templates. |
| `settings` | Empty `{}` reads unified AI backend settings, saved key hosts and detected `text_generator`; supplying any of `base_url`, `model`, `pictures`, `thinking`, `preferred_backend` or `settings` updates AI settings. |
| `bible` | `action:status|apply|assign` for the Cast Entity Registry (`assign` takes `box` and `entity` to add one Cast entity as `<Subject N>`). Returns transformed Timeline data, no save. |

`outline`, `expand`, `ripple`, `check` and `still_prompts` require a native target, current revision and `request_key` (`check` and `still_prompts` also require an executable workflow snapshot). Poll the returned `job` via `h3_job_status`. Story polls return `result_available` and `data_json` containing the retained proposal; apply chosen content explicitly using `h3_save_project`. A lost start reply reconciles via `/h3c/story/job?request_id=<id>` only with matching request attribution; an unrelated job is never adopted. Authored Timeline data on disk is unchanged until saved.

### h3_stills

| Action | Arguments |
| --- | --- |
| `sources` | `box`, `target?` (`{kind:first|last|shot,...}`) for eligible saved frame sources. |
| `import` | Adapter-local `path`; original image bytes go to the existing image importer. |
| `pin` | Host `file` descriptor; returns a pinned hash. |
| `prepare` / `generate` | `box`, `target?`, `seed?`, compiled `recipe`, `size?`, `source?`. The host always uses the selected clip prompt; a legacy `prompt` argument does not override it. Reference-generation actions still use their explicit reference prompt. |
| `reference_catalog` | Enumerate Cast/appearance preparation requirements. |
| `reference_prepare` / `reference_generate` | `asset_key`, current catalog `input_fingerprint`, `prompt`, `seed?`, compiled `recipe` and generator options. |
| `reference_approve` | `asset_key`, `candidate_id`, `approval_revision` (the approval record's revision, distinct from project revision). Returns proposed Timeline. |
| `prompt_instructions` | Reads installed generator conversion guidance. |

Prepare returns a prompt/provenance graph and does **not** generate. Generate prepares then persists a receipt before submitting one owned SaveImage closure. Compiled recipe bindings are explicit inputs from the configured native generator; arbitrary browser graphs are not compiled automatically. Use node/schema guidance to inspect available generators. P-H3's Studio 8 MP/4 MP/custom resolution and ordered LoRA stack remain graph configuration; an explicit request size overrides dimensions for that invocation.

Poll still/reference handles through `h3_job_status`. It calls the existing result verifier, preserves collector/request/provenance identity and returns candidates. Retain candidate/source/seed/target records; acceptance requires an explicit project save. `reference_approve` also returns data for deliberate save under the current project revision. A completed image or prepared graph never means an accepted guide. Preserve source clocks, text contracts, manual prompt edits and reference approval state.

### h3_takes

| Action | Arguments |
| --- | --- |
| `list` | Native `box`; managed `box?`. |
| `use` | Native `take` (listed folder), selection fields required by the route; managed `take_id`, `box`, `kind:box|bridge`. |
| `rate` | Native `created` (listed render timestamp), `rating` (0–5), optional `tag` under the existing rating contract. |
| `delete_preview` | `scope:take|other|unusable`, `take?`, `box?`, `bridge?`; forces `apply:false`, returns count/bytes (automatically skips takes referenced by saved checkpoints). |
| `delete_apply` | Same reviewed selection; explicitly applies deletion while protecting checkpoint-referenced takes. |

Managed supports list/use through its revision/lease guards. Cleanup/ratings never fall back to a native route. Native actions check the saved revision before dispatch; routes without their own compare-and-save are not cross-request transactions. Existing busy/ownership checks remain in force.

### h3_library

| Action | Arguments / behavior |
| --- | --- |
| `list` | List saved projects in `h3c_projects/` (`GET /h3c/projects`). |
| `load` | `id?` (defaults to `target.project_id`); loads `current.json`, saved checkpoints and optional `workflow_snapshot.json` (`GET /h3c/projects/{id}`). |
| `delete` | Explicit `id`; deletes the project directory under `h3c_projects/{id}` (`DELETE /h3c/projects/{id}`). |
| `checkpoint` | Display `name` under current revision; saves a lightweight KB-sized JSON checkpoint referencing active takes by immutable `created` ID with zero file moves (`POST /h3c/projects/{id}/checkpoints`). |
| `restore` | `checkpoint_id` (and optional `project_id`); auto-saves a `"Before restore"` safety checkpoint, then atomically restores takes and `current.json` (`POST /h3c/projects/{id}/checkpoints/{cid}/restore`). |
| `duplicate` | Optional `title` under current revision; copies the project and its sequence folder into an independent project and returns its new native `target` (`POST /h3c/projects/{id}/duplicate`). |
| `export_json` | `id?` (defaults to `target.project_id`); exports a lightweight `h3c-project-json` archive (metadata, `story_settings`, `timeline`, `bible`; zero media) (`GET /h3c/projects/{id}/export`). |
| `import_json` | `archive` (or top-level `h3c-project-json` object); imports into a new independent project and returns its new native `target` (`POST /h3c/projects/import`). |

These operate on the unified Studio project store (`h3c_projects/`); managed projects (`/h3c/api/v1/projects`) stay separate and need deliberate export/fork.

### h3_inspect

`status` returns native status/media descriptors (may materialize previews) or managed project status. `regeneration` takes `box` and resolves its executable snapshot for read-only overlap preflight. `audio` takes `file`. `image_description` uses `action:read|resolve|edit|clear|regenerate|clear_all`, file/source/slot/provider fields from the existing route. `refmods` lists installed entries. `nodes` takes optional `node` class name and returns ComfyUI's schema, including graph-only nodes. No model downloads or key readback are offered.

`prompt_fields` reads a prompt the way the Studio's 2-tier structured form does. Pass either `prompt` (any target, no revision) or a saved `box` with optional `layer` id (native target and revision). Optional `tags` (`[{tag:"<Picture 1>",name:"image3"}]`) resolve picture labels as the Studio's picked references do. The result has `structured` (a known section header is present), `sections[].entries[]` with `kind` (`definition`, `retention`, `summary`, `narrative`, `cue`, `dialogue` or `existing`), `shot`, `start`/`end` (Python string offsets into the prompt) and the parsed `value`, plus `summary` counts: `shots`, `cues`, `advanced_cues` (cues inside the Tier 2 **Advanced MiniMax-H3 cues** disclosure), `dialogue` and `unstructured_text` (shot text, unknown or duplicate sections and unresolved reference lines that the form can show only as Existing text). Use it to check a prompt before saving it.

## Skills/resources and boundaries

The host `/h3c/agent/catalog` lists all seven canonical `skills/*` packages, complete YAML frontmatter and each contained file's `skill://<name>/<path>`, exact byte size and `sha256:` digest. Reads use the catalog's digest and reject changes; refresh before retrying. `skills/list` and `skills/get` implement `io.modelcontextprotocol/skills` using the released Python SDK's public Extension/MethodBinding API. The SDK owns protocol negotiation/stdio; adapter code does not implement JSON-RPC. Optional directory reads are not advertised. Modern extension behavior and legacy ordinary resources/tools are separately tested.

`h3c://instructions` is the maintained host bundle. Allowlisted `h3c://docs/...` guides and `h3c://examples/...` clients supplement skills. Reading them is ordinary context, not automatic client skill activation. Filesystem installer fallback remains `skills/install.py`; it links canonical files without replacing ordinary user folders.

`h3_capabilities.coverage` classifies the current node inventory and feature groups as tools, authored data, graph guidance, browser UI, retired or unavailable. Arbitrary transport paths, global queue mutation, browser synchronization, editor graph compilation, waveform/beat analysis, playback/layout/session Undo and disabled replacement generation are outside the tool surface. Node parameters such as Disk Cache modes and Save Segment codec/colour/guide frames are configured in the captured workflow and explained by the skills/schema.

`H3C_ContinuityProtection` is graph guidance (`enabled` default on, `strength` default `0.70`, `mode` `'full'` or `'contrast_only'`, plus optional experimental native-attention `attention_balance` / `attention_blocks`), inspectable with `h3_inspect` action `nodes`; there is no separate tool or Timeline JSON control. In a captured workflow, feed it the sampling model and native Timeline latent/segment, then route its model to the guider, latent to the sampler and **returned segment to Save Segment**. On protected continuations and `cut_memory` shots, it resolves the clean scene root, stabilizes `cond_video_latents` video refs (`video`/`video_audio` only) and sampler latents with phase-aware (`t%5==0` vs `t%5!=0`) std upper-clamping and replicate-padded 3×3 HF damping (plus mean matching in `full` mode) on a tapered denoiser schedule, restores carried outputs, and requires an executed matching receipt before saving. Old pixel `context_noise` must be off; Context Windows are rejected; protected sampling bypasses disk cache while disabled and fresh pass-through paths keep cache hits. Adding/toggling it does not invalidate old takes automatically: Regenerate or start an independent generation. A graph edit requires deliberate executable-workflow recapture through the existing native registration/export boundary; do not invent an editor-to-API graph conversion. See [long chains](../guide/continuity/long-chains.md#h3-continuity-protection) for root-resolution/suppression rules, mode selection, and GPU-verified comparisons.

## Verification evidence

Observed on 2026-11-08, without model turns or live ComfyUI calls:

| Client / path | Verified | Skills activation |
| --- | --- | --- |
| Python MCP SDK 2.3.0 | Real stdio tools/resources, modern Skills list/get/cache fields; legacy guidance path | Extension conformance passes with an extension-aware SDK client. |
| Codex CLI 0.166.0 | Process-local app-server initialized the adapter and listed all 21 tools plus fixture resource | Automatic activation unverified; observed server capabilities were legacy tools/resources, without negotiated Skills. |
| Claude Code 2.1.316 | Isolated configuration registered the stdio launcher; `mcp list` reported Connected and `mcp get` resolved it | Automatic activation unverified; health does not prove resource reading or Skills loading. |
| uv + installed wheel/venv | Both `--check` launchers work from a different cwd with installation paths containing spaces; wheel imports without ComfyUI/torch | Skill source remains the configured host. |

Reproduce with `uv run --project mcp_adapter python tools/mcp_client_smoke.py --clients`.

Adapter tests use an isolated HTTP fixture and real SDK stdio. They cover Skills negotiation and exact resources, revision conflicts, uint64/opaque document preservation, nonblocking crash-released receipt locks, uncertain submission recovery, candidate/Story proposal retention and managed ownership boundaries. No live generation is implied. Installed-client versions and handshake/Skills activation evidence are recorded with the final implementation verification in the [MCP feature ledger](roadmap-discipline/phases/2026-11-08-mcp-tools-skills.md). Tool support and automatic Skills activation are separate acceptance results.
