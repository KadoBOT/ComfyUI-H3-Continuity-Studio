# H3-Story Rewrite, Unified Persistence & Magnetic Cut Timeline UI — Design Specification

**Date:** 2026-11-29
**Status:** Design Specification (Pending final user review before planning/implementation)
**Methodology:** `roadmap-discipline` + `brainstorming` / `grilling` + `ponytail` (smallest complete solution; deletion beats addition)

---

## 1. Intent & Why

H3 Continuity Studio's video continuation engine (`17k+5`/`17k` frame grid, latent carry, visual memory, joins, bridges, degradation protection) works, but the authoring layers built on top of it accumulated severe structural complexity (~12,700 LOC across 40 Story/Cast/persistence files plus a DaVinci-style multi-pane Timeline shell):

1. **H3-Story is unclear to use:** Split across a 19-input `H3C_Story` node (3 separate API URL/model/thinking triples, API keys stranded on the canvas) and DOM-borrowed Studio tabs (`web/h3c_studio.mjs:614, 1330-1379`), alongside 5 overlapping save/export/fork flows.
2. **H3-Story is rigid ("once you write your story, that's it"):** Auto-planning only runs on an empty Timeline (`h3_continuity/story_prompts.py:297-299`). Adding, deleting, or reordering a single box breaks `saved_plan()`'s exact box-ID-array match (`:875-882`); `Story feedback` forbids changing dialogue, timestamps, shots, or subjects (`h3_continuity/story_edits.py:71-121, 159-160`). Users cannot author a story clip-by-clip as they go or revise earlier clips cleanly.
3. **Persistence, checkpoints, and autosave desync and cause runaway growth:** Four overlapping persistence layers (`saved_state.py` 1s poll, `story_library.py` 5s full-workflow dump, ComfyUI native workflow JSON, and `story_checkpoints.py`) fight with 409 conflicts. Saving a checkpoint deep-copies the entire `output/h3_sequences/<seq>/` folder (GBs of `.mp4`/`.safetensors`, no hardlinks, `story_checkpoints.py:156-162`), and restoring a checkpoint deep-copies it a second time (`:228-234`), with zero retention cap or GC.
4. **AI writes frequently fail schema checks and cascade-kill boxes:** `story_job.Chat.ask()` sends strict `json_schema` + `reasoning_effort` + `stream=True` once with zero fallback (`story_job.py:96, 105-133`), even though `llm.py:240-247` detects provider refusals. Over-engineered pre-frozen stage clocks (`story_stages.py:108-153`), 8 rigid audio enums (`story_audio.py`), regex traps (`PROSE_TIME`, `SYNTAX`), and 3-round `story_guide.py` rejections cause single boxes to fail — which then cascade-block every subsequent continuing box (`story_job.py:331-332, 351`).
5. **Users shouldn't need an external API server or key just to write a story:** ComfyUI ships a native **Generate Text** node (`TextGenerateV2` in `comfy_extras/nodes_textgen.py:6-100`) and built-in API LLM nodes (`OpenAIChatNode`, `GeminiNode`, etc.). H3-Story should accept a wired ComfyUI text-generation node directly alongside the OpenAI-compatible HTTP endpoint.
6. **H3-Timeline grew DaVinci-Resolve chrome when the workflow feels like CapCut:** Permanent left/right sidebars, 13 nested prompt sub-tabs (`web/h3c_prompt_form.mjs`), 9 stacked `SwitchSection` pills, and a permanent 74–146px Stills strip crowd the video stage. Meanwhile, most of the 37 `SHOT_FIELDS` (plus 5 structured sections) are blank boxes (and the rest use invisible native `<datalist>` jargon), leaving non-cineast users staring at empty inputs for camera angles, lighting, soundscape, and style.

---

## 2. Goals, Non-Goals, and Anti-Goals

### Goals
- **One coherent, Studio-native Story workflow** supporting both incremental clip-by-clip authoring ("write next beat -> render -> repeat") and upfront multi-clip outlining, writing to the exact same per-clip `beat` data model.
- **Non-destructive revision:** Editing an earlier clip flags downstream continuing clips (`story_outdated`) and offers explicit opt-in ripple updates without ever clobbering manual edits or rendered takes.
- **Reliable AI writing on any LLM (local or cloud):** Dual backend supporting a wired ComfyUI **Generate Text** node (zero API keys) OR a single Studio OpenAI-compatible HTTP endpoint, backed by a tiny flat schema, lenient JSON/prose extraction, 1 targeted retry/fallback, and zero cascade-blocking.
- **Calm, bounded persistence:** One overwriting live autosave per project + lightweight KB-sized JSON checkpoints referencing immutable take entries on disk (zero media duplication), plus clean `Duplicate project` and lightweight JSON `Export / Import`.
- **Approachable CapCut-inspired Studio (`Magnetic Cut`) + guided presets (`ComboField`):** Collapsed 56px icon rail, dominant Stage, flat 4-tab Inspector, zero-width overlaid Seam pills, 2-tier passive disclosure preserving all 37 `SHOT_FIELDS` plus 5 structured sections without default clutter, and one reusable searchable combobox across curated creative fields so beginners get plain-English choices while experts type freely.

### Non-Goals
- Changing MiniMax H3's render engine, latent carry math, frame grid (`17k+5`/`17k`), continuity protection (`h3_continuity/protection.py`), or video output bytes (`PRODUCT.md:22, 39`).
- Rebuilding ComfyUI's graph/node system or adding a JS bundler / frontend framework.
- Adding a multi-user cloud backend or real-time collaborative editing.

### Anti-Goals (Explicit Failure Modes to Prevent)
- **No silent clobbering:** AI writes, downstream ripples, and Cast edits must NEVER overwrite hand-edited clip prompts or rendered takes without explicit user action.
- **No strict-schema cascade failures:** Never reject a usable box over prose wording/timestamps/extra JSON keys, and never block clip `N+1` solely because clip `N` failed to write.
- **No GB-scale checkpoint duplication:** Saving or restoring a checkpoint must NEVER deep-copy `.mp4` or `.safetensors` files.
- **No DaVinci chrome creep:** Never bring back permanent left sidebars, `SwitchSection` toggle-pill styling on passive disclosures, 13 nested prompt sub-tabs, or the permanent Stills strip.
- **No external API wall:** Never require configuring an HTTP URL or API key when a ComfyUI `Generate Text` (or other `STRING`-output LLM) node is wired to `H3C_Timeline`.

---

## 3. Constraints

- **Frontend runtime:** Vanilla ES Modules in `web/` (zero bundler, zero npm runtime deps). Offline/LAN-safe (native OS font stacks; zero external CDN requests). After editing any web module, update content-hash `?v=` tags via `node tools/module_versions.mjs --write` (enforced by test suite).
- **H3 domain & prompt syntax truth (`h3_continuity/timeline.py:35, 760-787, 1031-1164`, `dialogue.py:248-320`):**
  - Frame grid (`17k+5` fresh / `17k` continuing, up to 362 frames or 991 windowed) and join semantics are domain truth, never simplified away.
  - The renderer ONLY requires `@imageN`/`@audioN`/`@videoN`/`@video_audioN` (rewritten to `<Picture N>`/`<Audio N>`/`<Video N>`, max 9 images / 3 audios / 3 videos per box) and native `<d>[Lang] ...</d>` dialogue tags. Plain prose renders 100% natively with no prompt length cap. `[Shot N]` and MiniMax headers (`subject_definitions:`, `retention_analysis:`, `detailed_description:`, `overall_soundscape:`, `non_diegetic_music:`) are opportunistic/recommended (especially for Ref2VA `<Subject N>` binding, shot thumbnails, and `scene_maps.py`), never hard parser requirements.
- **ComfyUI execution & CLIP truth:**
  - Any LLM node wired to `H3C_Timeline` MUST use `raw_link=True, lazy=True` (omitted from `check_lazy_status`) so video renders never evaluate text generation (`timeline_node.py:614`).
  - MiniMax H3's own text encoder is Qwen3-VL-32B **truncated at layer 50 with no `lm_head`** (`comfy/sd.py:1854`, `comfy/text_encoders/minimax.py:1-20`) — it cannot run `clip.generate()`. `TextGenerateV2` requires a generative CLIP (e.g., Qwen3-VL-4B/8B or Gemma 3/4) loaded via ComfyUI's `Load CLIP`.
- **Responsive layout (`PRODUCT.md:26`):** Desktop-first (`>= 900px`), while preserving mobile (`<= 600px` and short landscape) 44px touch targets and 5-tab bottom navigation (`Viewer | Clip | Media | Timeline | More`).
- **Secondary consumers & Managed API boundary:** `h3_continuity/agent_api/projects.py` and `mcp_adapter/src/h3c_mcp/{tools.py, jobs.py}` directly couple to `/h3c/story/*`, `/h3c/stories/*`, `story_library`, and `saved_state` — both are updated cleanly in lockstep (no legacy MCP shims required) along with Python, JS, and MCP test suites. The Managed Project API (`/h3c/api/v1/projects`, `h3_continuity/timeline_api/`) stays separate and untouched.
- **Full MiniMax-H3 cue fidelity:** `prompt_fields.py` and `h3c_prompt_fields.mjs` must preserve full round-trip parsing and emission for all 37 `SHOT_FIELDS` plus 5 structured sections (including separate `Shot size:` / `Camera position:` lines for MCP `h3_inspect:prompt_fields`).
- **Roadmap discipline:** Reconcile and close stale Phase 23 (`DP2`) bookkeeping before opening the new rewrite phases.

---

## 4. Approaches Considered & User Decisions

### 4.1 ComfyUI Native Text Generation Backend
| Option | Mechanism | Verdict |
|---|---|---|
| **A. Lazy `text_generator` (`STRING`, `raw_link=True, lazy=True`) on `H3C_Timeline`** | Clones upstream ancestry (`story_inputs._needed`), injects `prompt` (+ `system_prompt` / `images` / `seed`), attaches `PreviewAny`, queues to ComfyUI `/prompt` (`front=True`). Zero extra adapter node; ComfyUI manages VRAM. | **Selected** |
| B. Non-lazy `STRING` input | Evaluates on every video render; cannot inject dynamic per-beat context or retries. | Rejected |
| C. In-process `TextGenerateV2.execute()` bypass | Races with ComfyUI queue & `model_management` VRAM; breaks upstream `Load CLIP` and cancellation. | Rejected |

### 4.2 H3-Timeline UI Direction
| Proposal | Spatial Model & Tradeoff | Verdict |
|---|---|---|
| **1. `Magnetic Cut`** (CapCut-inspired contextual editor) | Collapsed 56px Left Icon Rail, dominant central Stage, flat 4-tab Right Inspector, magnetic bottom Timeline with zero-width overlaid Seam pills. Lowest learning curve; scales cleanly to audio/text/layers. | **Selected** |
| 2. `Beat & Reel` (2-column Story-Strip hybrid) | Left living beat stream + right screening stage + slide-over sheets. Great for pure prose writers, but squeezes Stage on 1280px and pushes Audio/Text/Overlap into slide-overs. | Runner-up |
| 3. `Aperture` (Minimal stage-first studio) | Zero permanent sidebars; hero Stage + filmstrip + dismissible bottom/right sheet. Maximum visual calm, but extra click/key friction for rapid prompt editing. | Rejected |

### 4.3 Execution Sequencing (User Approved)
- **Pre-step:** Close stale Phase 23 (`DP2`) ledger bookkeeping on disk (code already merged on `main`).
- **Phase A:** H3-Story & Unified Persistence Rewrite (clean data model, dual AI backend, unified persistence/checkpoints, Cast cleanup, `agent_api`/`mcp_adapter` updates).
- **Phase B:** H3-Timeline UI Redesign (`Magnetic Cut`) & Guided `ComboField` Presets (built cleanly on top of Phase A's simplified data & persistence model).

---

## 5. Phase A — H3-Story & Unified Persistence Rewrite

### 5.1 Studio-Native Story + Minimal `H3C_Story` Compatibility Shim
- Story authoring, provider settings, persistence, checkpoints, and export move to **`H3C_Timeline` / Studio** ownership (no more DOM borrowing between canvas nodes and Studio).
- **`H3C_Story` (`story_node.py`)** stays registered strictly as a **thin deprecated backward-compat shim** so saved workflows still load without missing-node errors: its `execute()` remains a no-op, and loading an old workflow offers/performs a one-way best-effort import of its `idea`, `guide`, `idea_images`, `descriptions` (`@audioN`/`@videoN`/`@video_audioN` text descriptions → unified `Media` drawer), `base_url`, `model`, `template`, and `state.outline` into Studio once.

### 5.2 Unified Dual AI Backend (`generate_text(system, user, images) -> str`)
Both backends expose one minimal internal contract returning raw generated text (feeding the exact same parser + 1-retry loop):

1. **ComfyUI Node Backend (`H3C_Timeline.text_generator`):**
   - Add one optional input on `H3C_Timeline`: `io.String.Input("text_generator", optional=True, raw_link=True, lazy=True)` (omitted from `check_lazy_status()` so video rendering never triggers it).
   - Accepts native **`TextGenerateV2`** (`display_name="Generate Text"`), legacy **`TextGenerate`**, ComfyUI API nodes (**`OpenAIChatNode`**, **`GeminiNode`**, **`Anthropic`**, **`Grok`**, etc.), or any custom node/subgraph outputting `STRING` with a `prompt` (or fallback `text`/`user_prompt`) input.
   - **Execution (reusing `story_inputs.py`):**
     - Clone upstream ancestry via `story_inputs._needed()` (`story_inputs.py:17-38`).
     - Inject `system` into `system_prompt` if the target node defines that input (e.g., `TextGenerateV2` with `use_default_template=True`, or API nodes); otherwise prepend `system` to `prompt`.
     - Inject `user` into `prompt` (fallback: `text` / `user_prompt`).
     - If `images` are supplied and the target is `TextGenerateV2` (autogrow `images.image1..50`) or `TextGenerate` (`image`), wire reference images using existing `H3C_StillImageSource` (`still_nodes.py:150-166`).
     - On retry, bump `seed` if `sampling_mode == "on"` (or node has a `seed` input).
     - **Guardrail on `max_length`:** `TextGenerateV2` defaults `max_length=512` (`nodes_textgen.py:40`). For multi-clip outline calls, if `max_length == 512`, auto-raise to `>= 2048` on the cloned prompt so outlines aren't silently truncated; respect explicit user values > 512 and surface a clear warning if truncated.
     - Attach `PreviewAny` (`h3c_text_1`) on output slot `0`, submit via `story_inputs.resolve()` (`front=True`), read `outputs["h3c_text_1"]["text"][0]`. ComfyUI's own model manager handles VRAM automatically.
   - **UI tooltip / inline hint:** Clearly note that MiniMax H3's CLIP is truncated at layer 50 and cannot generate text — wire a generative CLIP (such as Qwen3-VL or Gemma 3/4) into `Generate Text`.
2. **OpenAI-Compatible HTTP Backend:**
   - Single Studio configuration (persisted server-side): **API URL**, **Model**, **API Key** (saved by host via existing `story_keys.py`), optional **Send pictures** toggle, optional **Thinking** toggle. Replaces the 3 separate Story/Box/Vision URL+model+key triples.
   - Retain `h3_continuity/story_vram.py` (local GPU turn-taking via `H3C_StoryTurn`) ONLY when the HTTP endpoint points to localhost/this PC.
3. **Backend Selection Rule *(Design Call)*:**
   - When `text_generator` is wired on `H3C_Timeline`, Studio auto-selects **ComfyUI node** by default (zero setup). If an HTTP endpoint is also configured, Studio's `Brief & AI` popover shows a simple 2-option toggle: **`ComfyUI node | API endpoint`**.

### 5.3 Living Per-Clip Beats & Non-Destructive Downstream Ripple
- **Data ownership on `H3C_Timeline` (`timeline` JSON):**
  - Top-level `story` object: `{ title, premise, rules, template, idea_images, continuity_notes }` (optional; empty/absent on non-story timelines). Reference text descriptions for `@audioN`/`@videoN`/`@video_audioN` live alongside `reference_descriptions` in the Timeline and are edited in the unified `Media` drawer.
  - Per-box fields on each `box`:
    - `beat`: short user- or AI-written summary of what happens in this clip.
    - `ending_summary`: brief plain-text exit state (used as continuity context for the next clip; optional, computed or edited).
    - `story_outdated`: boolean (set when an earlier clip's `beat` or `prompt` changes).
    - `prompt_origin`: `"ai"` | `"manual"` (tracks whether the user hand-edited the prompt so AI never silently clobbers manual work).
    - Keep existing `schedule` (`{entities, place}`), `join` (`{kind, note}`), `cast` (`{<Subject N>: eM}`), `cut`, `new_scene`, `memory`.
- **Two unified authoring flows writing the exact same model:**
  1. **Incremental (Timeline-first):** Add `+ Clip`, type a 1-line `beat` (or leave blank to ask AI "what happens next?"), click **Expand beat to prompt** (or write manually), render, repeat. Context for clip `N` is assembled live from actual preceding track clips (`rules.previous_index` / `following_index` in `timeline.py`) — their real current `beat`, `prompt`, `ending_summary`, Cast entries, and rendered last-frame thumbnail (when vision/images enabled). Zero monolithic `saved_plan` or `source_key` invalidation!
  2. **Upfront outline:** In the `Story` drawer, enter premise + optional target duration + optional Story Rules/Template -> **Generate outline** creates/populates clip `beat`s (and optional empty clips on an empty Timeline, fitted to `17k+5`/`17k` via `story_lengths.py`). Users can edit, reorder, insert, or delete any beat at any time before or after expanding prompts.
- **Non-destructive downstream revision:**
  - Editing clip `K`'s `beat` (or regenerating clip `K`) marks downstream continuing clips (`K+1..` until the next `new_scene`, or all later clips if Cast/premise changed) with `story_outdated = true` (rendered as an amber `Story changed` badge).
  - User chooses: leave them as-is, click **Update downstream** to rewrite unrendered/AI-owned downstream clips (showing an explicit confirmation before touching hand-edited or already-rendered clips), or rewrite a single clip on demand.

### 5.4 Simplified AI Writer Contract (~60–70% LOC Reduction)
- **Delete outright:**
  - `story_stages.py` (pre-frozen stage frame-clock math & dynamic `stage_1`/`line_1` keys)
  - `story_audio.py` (8 rigid audio enum tables)
  - `story_guide.py` (3-round courtroom check/patcher that discards whole writes)
  - `story_edits.py` (fragile exact-substring `before`/`after` prompt/JSON patcher)
  - Dead legacy validation & schema code in `h3_prompt_validate.py` (~700 LOC of retired `validate_analysis`/`validate_prompt`/`_settle`/`_settle_analysis`) and `h3_prompt_schema.py` (`analysis_schema`/`prompt_schema`)
  - Dual bible vs non-bible writer forks (`story_fast.py` vs `story_bible_write.py`; `story_prompts.py` vs `story_instructions.py`)
  - Cascade blocking (`story_job.py:331-332, 351`) — if box `N` fails, log a clear note and continue writing box `N+1` using box `N`'s `beat` / existing prompt as fallback context.
- **Tiny flat JSON schema + lenient extraction + 1 retry:**
  - **Outline call** returns a flat array of `{ beat, seconds?, join?, cast?, place? }` (plus optional `title`, `new_cast[]`).
  - **Single-clip expand/rewrite call** returns a tiny 4–5 field flat JSON object:
    ```json
    {
      "prompt": "Clean natural prose with @image1, optional [Shot N], and <d>[English] ...</d>",
      "ending_summary": "Brief physical state at clip end for the next clip",
      "cast": ["Elena"],
      "place": "Porch",
      "sound_note": "Optional ambience/music note if not already in prompt"
    }
    ```
  - **Prompt formatting policy:** Natural prose + deterministic `@imageN`/`@audioN`/`@videoN` + `<d>[Lang] ...</d>`. Code injects compact `subject_definitions:` + `[Shot N]` structure ONLY when Ref2VA (`@image` Cast bindings) or multi-shot benefits from it, and **never rejects a clip** if the model returns clean plain prose. Unknown `@slot` mentions are stripped/warned rather than throwing away the clip; slot limits (9 images / 3 audios / 3 videos) are trimmed with a note rather than aborting.
  - **Provider fallback & 1 retry (`llm.py` + unified writer):**
    - On HTTP backend, actually consume `llm.ChatError`'s existing `refuses_format`, `refuses_thinking`, `refuses_stream`, `refuses_pictures` flags (`llm.py:240-247`): if the provider rejects strict `json_schema`, `reasoning_effort`, or streaming, immediately fall back without that parameter (instead of failing).
    - On BOTH backends (HTTP and ComfyUI `TextGenerateV2`), parse JSON leniently (strip `<think>` tags, strip markdown fences, extract first `{...}`, ignore unknown extra keys, fill missing optional fields). If JSON parsing still fails on a single-clip call: retry **once** with a short correction nudge (bumping seed on ComfyUI node); if the retry is still plain prose without JSON, **accept the clean prose directly as `prompt`** rather than failing the box!

### 5.5 Cast as Pure Entity Registry & Coupled AI Helpers
- **Cast (`h3_continuity/story_bible.py`, `web/h3c_cast.mjs`):**
  - **Keep:** `entities` (`id`, `kind`: character/place/prop, `name`, `description`, `pictures`: `[@imageN]`, `voice`, `voice_clip`: `@audio4+`, `looks`: per-clip overrides, `pins`: pinned frame references), `bible.style`, `box.schedule`, `cast_memory.py` (`memory="cast"`), `reference_assets.py` (reference sheet prep & approval), `stills.py` & `scene_maps.py` entity lookups.
  - **Cut:** `box.source` (raw LLM JSON blob), `story_bible.recompile`, `status()["sources"]` (`compiled` vs `edited`), `Build bible` / `Link` / `differs` / `reworded` prose-patch roundtrips. Cast becomes a clean Entity Registry that feeds Timeline, Cast Memory, Reference Sheets, Stills, Scene Maps, and AI Story without ever fighting hand-edited prompts.
- **Coupled AI helpers ported onto the unified `generate_text` dual backend (both `TextGenerateV2` and HTTP endpoints):**
  - **`still_prompt_preparation.py` (`/h3c/still-prompts/prepare`):** Port onto `generate_text` without `H3C_Story` or `box.source` dependencies (reads live `box.prompt`, `beat`, and Cast entities directly).
  - **`image_descriptions.py` (`/h3c/images/description`):** Port onto `generate_text` (multimodal `TextGenerateV2` or HTTP vision) without `H3C_Story`, storing its description cache in a small cache file inside `user/__system/h3c_projects/` (replacing `saved_state.py`).
  - **`story_check.py` (Vision Continuity Check):** As the final step of Phase A, detach from `H3C_Story` and port onto `generate_text` using lenient JSON parsing.
  - **`idea_images` & reference descriptions:** Keep `idea_images` in Studio's Story Brief (`story.idea_images`) and edit text descriptions for `@audioN`/`@videoN`/`@video_audioN` in the unified `Media` drawer (migrated from `H3C_Story.descriptions` on legacy load).
- **Other supporting modules:**
  - **`story_vram.py`:** Keep as-is for localhost HTTP LLM turn-taking.
  - **`story_templates.py`:** Keep thin — load `user/h3c_templates/*.md` and `examples/templates/` and inject template text directly into the single writer system prompt (drop bible/non-bible branching).
  - **`story_guide.py`:** Delete; replace with a plain `story.rules` (**Story Direction / Rules**) field injected into the writer prompt (never discards writes).

### 5.6 Unified Project & Persistence Store (Replacing 4 Overlapping Layers)
- **Boundary *(Design Call)*:** `user/__system/h3c_projects/` replaces **only** `user/__system/h3c_state/` (`saved_state.py` + `story_library.py`). The Managed Project store (`/h3c/api/v1/projects`, `h3_continuity/timeline_api/`) stays separate and untouched.
- **Node binding & canvas-vs-disk precedence *(Design Call)*:**
  - Each `H3C_Timeline` node binds to `<project_id>` via its `project_id` field.
  - `h3c_projects/<project_id>/current.json` is the live source of truth (single overwriting atomic temp+fsync+replace write on debounced edit/blur — never creates new files on autosave; zero unbounded growth). Holds `{ version, id, title, sequence, updated, revision, timeline, story_settings }`.
  - An optional `workflow_snapshot.json` sidecar in the project folder — written **only on explicit Render or Save** (never on a 5s timer) — preserves `agent_api/projects.py` (`kind="native"`) headless execution without bloating `current.json`.
  - On workflow load, if the ComfyUI `.json`'s embedded timeline disagrees with `current.json` (`revision` mismatch from MCP or another tab), Studio shows a **non-blocking banner (`Keep saved draft` vs `Load from workflow`)** instead of 409-locking the UI.
- **Lightweight checkpoints & `store.py` take layout *(Design Call)*:**
  - Keep `store.py`'s existing `seg_NNNN` + `takes/<timestamp>/` on-disk layout inside `output/h3_sequences/<sequence>/` (100% compatible with existing rendered folders and `timeline_api` consumers; zero media migration needed).
  - `checkpoints/<checkpoint_id>.json`: **Lightweight KB-sized JSON snapshots** (`{ id, name, created, timeline, active_takes: { box_id: entry_created_id } }`) keyed by each take's immutable `entry["created"]` metadata ID (covering active clips, bridges, and layers — the same ID already used by `takes_marks.json` and `carried_from`).
  - **Zero file moves on save & zero media duplication:** `save_checkpoint` performs **zero file moves** — it records `{ box_id: entry["created"] }` directly from `manifest.json`, leaving active `seg_NNNN.*` renders intact for playback. `takes.delete()` skips any take whose `entry["created"]` is in `project_store.referenced_takes(sequence)` so saved checkpoints remain intact without duplicating media.
  - **100% undoable, repeatable, shared-checkpoint-safe restore:** `restore_checkpoint` automatically saves a lightweight `"Before restore"` JSON safety checkpoint first; skips any target already active with matching `entry["created"]`; locates remaining required takes across `manifest.json` + `takes.saved_takes(folder)` by `entry["created"]` and swaps them in via `store.put_back_take` (archiving displaced/extra active takes into `takes/<ts>/` via instant `os.replace`, where they stay findable by their own immutable `created` ID — so restoring the same checkpoint twice or restoring across checkpoints that share a take always succeeds); and rolls back via `store.undo_moves` if a take is missing or a swap fails.
- **Eliminated complexity & retired `generations.py`:**
  - Retire `saved_state.py` 1s cross-node polling, `story_library.py` 5s full-workflow dumps, `_legacy()` full-directory scanner, union-find `h3c_story_groups.mjs`, double-cloning `story_checkpoints._clone()`, AND **`generations.py` media-packing** (`/h3c/generations/*` + MCP `generation_*` actions).
  - Collapse the 5 overlapping save/export/fork flows into 4 crisp actions in Studio:
    1. **Auto-saved live draft** (single overwriting `current.json`, status `Saved` / `Saving…`).
    2. **Checkpoints** (`Save checkpoint…`, instant undoable `Restore`, `Delete` — lightweight JSON).
    3. **Duplicate project** (explicit action when the user wants an independent copy with its own sequence folder).
    4. **Export / Import JSON** (single lightweight JSON file containing project metadata + story settings + timeline + cast/bible — tiny file, zero media bundle duplication).
- **One-way legacy migration & clean MCP/Agent API updates:**
  - On first load of a legacy workflow (`H3C_Story` / `h3c_state/`), provide best-effort read-only import of existing `h3c_state` library entries & checkpoints without deleting legacy files on disk.
  - Update `h3_continuity/agent_api/projects.py` (`/h3c/agent/projects*`) and `mcp_adapter/src/h3c_mcp/{tools.py, jobs.py}` cleanly to match the new Story/Project model — **no legacy MCP shims required**: remove `story_node` from `Target`, replace `h3_story` `feedback` and `bible:build,link,recompile` with `outline`, `expand`, `ripple`, remove retired `generation_*` actions from `h3_library`, and update all Python, JS, and 81 MCP adapter tests in lockstep.

---

## 6. Phase B — H3-Timeline UI Redesign (`Magnetic Cut`) & Guided `ComboField` Presets

### 6.1 `Magnetic Cut` Spatial Architecture
CapCut-inspired contextual workspace: zero permanent left sidebar, dominant central Stage, flat 4-tab Right Inspector (max 2 levels deep), and full-bleed magnetic bottom Timeline.

```
+-----------------------------------------------------------------------------------------------+
| [X]  project_name  [Saved · Checkpoints ▾]     [Undo][Redo][Hist]        [Download]   [⚙]     |
| [Conditional Activity strip: render/story progress + Stop/Cancel, or Read-only notice]        |
+------+---------------------------------------------------------+------------------------------+
| Rail |  [Full video | Clip 1 take | Compare]   [Pin] [Tab]     | Clip 1  5.88s (141f)  [•••]  |
| 56px | +-----------------------------------------------------+ | [← Continue ▾]               |
|      | |                                                     | | [Write][Guides][Takes][Cont.]|
| Media| |                   VIDEO STAGE                       | +------------------------------+
| Story| |               (live preview / video)                | | Beat (Story)                 |
| Cast | |                                                     | | [Woman answers door...] [AI] |
| Audio| |  ▶  00:02.4 / 00:30.8  ━━━━━━━━━━●━━━━━━━━  🔊 ⛶    | | Cast: [Elena] [Living room]  |
| Text | +-----------------------------------------------------+ |                              |
| Still|                                                         | | Prompt (@ to mention refs)   |
|      |  *Clicking any Rail icon opens a 300px drawer;          | | [Wide shot, warm afternoon...|
| (all |   clicking again collapses back to 56px so Stage        | |  __________________________] |
| shut |   reclaims full width. Expand-to-full toggle available  | | ▸ Structured cues & dialogue |
|  by  |   for Cast sheets and full Story outlining.*            | |                              |
| def.)|                                                         | | Length [141f (5.88s)] [Exact]|
|      |                                                         | | Seed   [73101] [Rnd][Fixed▾] |
|      |                                                         | | Runs as T2VA                 |
|      |                                                         | | [     Render clip 1      ]   |
+------+---------------------------------------------------------+------------------------------+
| [+ Clip] [+ Track ▾]       [Render next] [Render 3 remaining]         Zoom [-] [100%] [+][Fit]|
| 0s         5s         10s        15s        20s        25s        30s                         |
| [• #1 5.9s ■][#2 5.2s ■][#3 4.5s ■][#4 5.9s ■]                                    [+ Clip]    |
|             ✂          ◈          ●   <-- zero-width seam pills overlaid on clip boundaries   |
| (Opt-in Audio / Timed Text / Video layer lanes expand below ONLY when added)                  |
+-----------------------------------------------------------------------------------------------+
```

- **Left Icon Rail (56px, collapsed by default):** `Media` (unified wired refs + Studio Pictures `@image17+` + RefMods + Reference Preparation sheets + `@audioN`/`@videoN`/`@video_audioN` text descriptions + Replace/Restore/Describe modal), `Story` (Premise, Rules, Idea images, Format/Templates, Outline, AI source `[ComfyUI node | API endpoint]`), `Cast` (Entity Registry, looks, voice clips, pins, sheet prep), `Audio`, `Text`, `Stills`. Clicking opens a 300px drawer (with expand toggle for Cast sheets / full Story outline); clicking again collapses back to 56px.
- **Right Contextual Inspector (320px, flat 4 tabs for Clip):**
  1. `Write`: Beat + `[AI ▾]` (`Expand beat`, `Rewrite clip`, `Update downstream`), Cast/Place chips, Prompt (`@ref` highlight/insert), **2-tier passive disclosure** (both closed by default):
     - `▸ Structured cues & dialogue` (guided core: Shots w/ `ComboField` presets, Dialogue `Cues vs Typed`, Subjects, Soundscape, Music, `Effective H3 prompt`).
     - Inside it: `▸ Advanced MiniMax-H3 cues` (5 compact collapsible groups: `Action & Timing`, `Camera Optics`, `Effects & Lighting`, `Acting & Performance`, `Continuity & Analysis`) preserving **all 37 `SHOT_FIELDS` plus 5 structured sections** and full `prompt_fields.py` round-trip fidelity (including `Shot size:`/`Camera position:` lines), with `ComboField` presets applied where helpful (`Effect`, `Camera speed`, `Camera amplitude`, `Retention scope`).
     Followed by Length/Exact, Seed/Mode, **H3 Mode & Validation line** (`Runs as T2VA / I2V / REF2VA / FLF2VA + RefMods`, inline `Convert to FLF2VA` when eligible, drop/carry/missing-`@ref` errors), and primary `Render clip N` (`Ctrl/Cmd+Click` or `[•••]` for `Rebuild ending`).
  2. `Guides`: First/Shot/Last filmstrip, candidates, scene anchor, predecessor ending, split-before-shot, plates, generator settings.
  3. `Takes`: Clip & Bridge takes (`Play`/`Use`/`Rate`/`Tag`/`Delete`/`Prune`, protecting checkpoint-referenced takes) + Vision Continuity Check & Retake.
  4. `Continuity`: Visual memory (**"Pick frame from Stage"** replacing embedded mini `<video>`), FLF2VA + RefMods, Bridge settings, opt-in Scene map, Multi-video layers.
- **Context switching:** Clicking a **zero-width overlaid Seam pill** (or `[← Continue ▾]` chip) opens **Join & Bridge** (Continue / Cut / New scene / Transition, Join cue `ComboField`, `Play join`, Bridge insert/replace/candidates) without inserting horizontal width between clips so ruler, waveforms, beat ticks, and Whisper timed-text cues remain frame-exact. Clicking Audio/Text/Overlap switches Inspector to Audio+Dialogue / Timed Text / Overlap.
- **Project Settings (`⚙`):** Shared prompt (with Visual Style `ComboField`), Chain settings (`context noise`, `guide from last frame`, `audio feather`, `split @videoN`), Duplicate project, Export/Import JSON (lightweight, zero media bundle), Still prompt instructions, New project, Back to graph.
- **Keyboard shortcuts:** `Space` (play/pause), `J/K/L` (shuttle), `←/→` (frame step), `S` (split at playhead), `Delete` (clip), `Esc` (dismiss/blur), `Ctrl+Z/Shift+Z` (undo/redo), `Ctrl+Scroll` (zoom), `Shift+Drag` (snap-bypass/slip), `Ctrl+Click` (rebuild ending).
- **Mobile (`<= 600px` / short landscape):** Preserve 44px touch targets and 5-tab bottom nav (`Viewer | Clip | Media | Timeline | More`).

### 6.2 `Magnetic Cut` Design Tokens & Craft Rules
- **Colors (tonal elevation over border soup):**
  - `VideoWell #0E0E10`, `Canvas #151518`, `Surface #1E1E22`, `Elevated #28282E`
  - `Ink #EAEAEF`, `InkMuted #9595A3`, `InkDim #8C8C9E` (WCAG >= 5.0:1 on both Surface and Canvas)
  - `Signal #2AA9A1` (primary CTA, active selection, playhead)
  - Semantics: `Done #3B8F6A`, `Warn #D49A3A` (`Story changed` / outdated), `Error #D95B57`
- **Typography & Icons:** Native OS UI sans (`system-ui, -apple-system, 'Segoe UI', Roboto, sans-serif`) + `font-variant-numeric: tabular-nums` on timecodes/frames/seeds. Scale: `0.75rem / 0.8125rem / 0.875rem / 1rem`. Sentence case everywhere (zero ALL-CAPS eyebrow spam, zero middle-dot metadata soup, zero emoji icons — 1.5px stroke inline SVGs only, `prefers-reduced-motion` respected).
- **Density:** 4px grid; 32px desktop controls (44px mobile); 56px Rail, 320px Inspector, 160px default Timeline dock.

### 6.3 Complexity Cut List (Before → After)
- Permanent 256px Left References sidebar + 4 fragmented reference surfaces → 56px collapsed Rail + 1 unified `Media` drawer.
- Center 4-tab bar that hid the video player → Stage stays always visible; Rail drawers open beside it.
- 13 nested horizontal Prompt sub-tabs + 9 stacked DaVinci `SwitchSection` pills → Flat 4-tab Inspector + 2-tier passive disclosure (`▸ Structured cues & dialogue` → `▸ Advanced MiniMax-H3 cues` in 5 compact groups preserving all 37 `SHOT_FIELDS` + 5 structured sections) + real switches only for real toggles.
- Permanent 74–146px Stills strip & `Prepare all still prompts` above ruler → 4px clip-top guide markers + `Stills` drawer / `Guides` tab.
- Duplicate header Render, duplicate Download buttons, duplicate First/Last walls in Settings, embedded mini `<video>` in Visual Memory, dead `countInput` → 1 Render bar in Timeline, 1 Download button in header, Guides tab owns First/Last, main Stage frame-picker for Visual Memory, dead controls deleted.

### 6.4 Guided Creative Presets (`ComboField`)
Build **one** reusable vanilla-DOM `ComboField` component (~90 LOC, zero deps) replacing invisible native `<datalist>` inputs and blank creative text fields:
- Always lets users **type any custom text freely**; clicking or typing filters a clean dark-themed dropdown of curated presets.
- Each preset displays **`Plain label` + 3–6 word visual explanation** (e.g., `Over the shoulder — looking past one person at another`, `Golden hour — warm low sunset light`).
- Full keyboard navigation (`↓`/`↑`/`Enter`/`Esc`), search across both label and explanation, optional multi-pick append for ambience/music.
- **Curated 10-field catalog** (8–12 approachable options each, distilled from existing vocabularies in `web/h3c_prompt_fields.mjs:17-27`, `h3_continuity/story_audio.py:5-27`, `web/h3c_prompt_form.mjs:257-297`):
  1. **Camera framing & angle** *(guided picker in core Shots; `prompt_fields.py` continues parsing/emitting separate `Shot size:` and `Camera position:` lines for full round-trip compatibility)*: Wide establishing, Medium shot, Close-up, Extreme close-up, Over the shoulder, Eye-level, Low angle (heroic), High angle, First-person POV, Two-shot.
  2. **Camera movement** *(distills 26 jargon terms)*: Static / locked, Slow push in, Slow pull out, Pan left/right, Follow / tracking, Orbit around subject, Gentle handheld, Rise / crane up, Whip pan, Subtle zoom.
  3. **Lighting & atmosphere**: Natural daylight, Golden hour, Blue hour / dusk, Warm indoor lamp, Soft overcast, Moonlit night, Neon urban night, Dramatic side light, Backlit silhouette, Misty / rainy mood.
  4. **Visual style** *(Shared prompt / Cast style + clip override)*: Live-action 35mm film, Modern digital cinema, Documentary handheld, 2D anime / hand-drawn, 3D CG animation, Claymation / stop-motion, Watercolor / painterly, Vintage retro film.
  5. **Soundscape / ambience**: Quiet room tone, Rain on window/street, Wind & leaves, Distant city traffic, Cafe / crowd murmur, Crackling fire, Footsteps & cloth, Flowing water / ocean, Morning birds, Silence.
  6. **Background music**: No music (scene sound only), Soft sparse piano, Warm acoustic guitar, Tense low strings, Driving synth, Upbeat drums & bass, Orchestral swell, Ambient pad.
  7. **Dialogue delivery**: Natural conversational, Quiet & intimate, Whispering, Warm & gentle, Hesitant / nervous, Urgent / breathless, Firm / commanding, Shouting / angry, Weary / sad, Amused.
  8. **Join / Bridge cue** *(`box.join.note` & `bridge.prompt`)*: Seamless continuation, Match cut on action, Pan across to reveal, Threshold / doorway walk-through, Time jump (later), Quick whip-pan transition, Quiet breathing hold.
  9. **Character voice (Cast)**: Warm calm alto, Deep steady baritone, Soft raspy voice, Bright energetic tenor, Crisp narrator, Weathered gravelly, Youthful expressive.
  10. **Story format presets & Timed text look**: 6 concise Story format presets (Short dramatic scene, Dialogue two-hander, Music video, Trailer / montage, Product showcase, Silent visual vignette) + 4 Timed text styles (Clean bottom subtitles, Minimal centered title, Bold kinetic captions, Lower-third).
- **Advanced MiniMax-H3 cues:** Inside the secondary `▸ Advanced MiniMax-H3 cues` disclosure (5 collapsible groups), all remaining MiniMax-H3 `SHOT_FIELDS` (37 total) and structured sections stay editable with full `prompt_fields.py` round-trip fidelity, reusing `ComboField` where presets already help (`Effect`, `Camera speed`, `Camera amplitude`, `Retention scope`).
- **Explicitly kept pure free-text (no preset bloat):** Story `Beat`, `Clip prompt`, `Action`, `Dialogue words`, `Entity description`.

---

## 7. Execution Sequence & Roadmap Pre-step

1. **Roadmap Pre-step (Bookkeeping Closure):** Reconcile stale Phase 23 (`DP2`) in `docs/roadmap-discipline/features.md` and `phases/2026-11-15-degradation-protection.md` (`e6ba305` PR #94 + `10bca59` DP5 are already merged and verified on `main`) so `roadmap.mjs resume` passes cleanly with 0 errors.
2. **Phase A (H3-Story & Unified Persistence Rewrite):**
   - A1: Unified Project & Persistence Store (`h3c_projects/` replacing `h3c_state/`, `H3C_Timeline.project_id`, `current.json` + explicit `workflow_snapshot.json` sidecar + non-blocking conflict banner, lightweight JSON checkpoints keyed by immutable `entry["created"]` metadata IDs with zero file moves on save, repeatable/shared-take restore with automatic `"Before restore"` safety checkpoint & `store.undo_moves` rollback, take-pruning protection by `entry["created"]`, lightweight JSON Export/Import retiring `generations.py`, one-way legacy `h3c_state` import; `timeline_api/` untouched).
   - A2: Dual AI Backend (`H3C_Timeline.text_generator` lazy `STRING` node runner via `story_inputs.py` + single Studio HTTP endpoint with `llm.py` refusal fallbacks + `story_vram.py` localhost turn-taking).
   - A3: Rewritten Story Writer & Living Beats model (per-clip `beat`/`ending_summary`/`story_outdated`/`prompt_origin`, `story.idea_images`, incremental expand + upfront outline, non-destructive downstream ripple, tiny flat schema + lenient prose fallback + 1 retry, delete `story_stages`/`story_audio`/`story_guide`/`story_edits`/dead `h3_prompt_validate`).
   - A4: Cast Registry cleanup (drop `box.source` compilation & `differs`/`Build bible`/`Recompile`; keep entities, refs, sheets, voice clips, pins, looks, `cast_memory.py`).
   - A5: Thin `H3C_Story` backward-compat shim (including `idea_images` & `descriptions` legacy migration) + `story_templates.py` simplification + port coupled AI helpers (`still_prompt_preparation.py`, `image_descriptions.py` w/ `h3c_projects/` cache, and `story_check.py`) onto the unified `generate_text` dual backend.
   - A6: Clean lockstep updates to `agent_api/projects.py` and `mcp_adapter` (`h3_story` -> `outline`/`expand`/`ripple`, remove `story_node` from `Target`, retire `generation_*` & `bible:build,link,recompile` — no legacy MCP shims) plus full Python, JS, and MCP test suites.
3. **Phase B (`Magnetic Cut` UI & `ComboField` Presets):**
   - B1: Reusable `ComboField` component + 10-field curated preset catalog + advanced-cue preset bindings.
   - B2: `Magnetic Cut` shell (header, conditional Activity/Read-only strip, collapsed 56px Left Icon Rail + drawers including unified `Media` w/ reference descriptions, dominant Stage, flat 4-tab Right Inspector with 2-tier `▸ Structured cues & dialogue` → `▸ Advanced MiniMax-H3 cues` preserving all 37 `SHOT_FIELDS` + 5 structured sections, `Project Settings` sheet).
   - B3: Magnetic bottom Timeline with zero-width overlaid Seam pills, 4px clip-top guide markers, CapCut shortcuts, `Story changed` / `+ Next clip` incremental authoring loop, and mobile 5-tab verification.
   - B4: Full browser smoke (desktop + mobile), `node tools/module_versions.mjs --write`, strict docs build, and regression suite.

---

## 8. Design Calls Made & What's Left to the Builder

### Design Calls Filled In (Verify Before Implementation)
- **Dual-backend precedence:** When both `H3C_Timeline.text_generator` is wired and an HTTP API endpoint is configured, default to the wired ComfyUI node with a 2-option toggle (`ComfyUI node | API endpoint`) in `Brief & AI`.
- **`TextGenerateV2` `max_length` safeguard:** Auto-raise `max_length` from default `512` to `>= 2048` on cloned multi-clip outline prompts while honoring user-configured values `> 512`.
- **Single-clip retry fallback:** If the 1 retry still fails JSON parsing on a single-clip expand/rewrite, accept the cleaned prose directly as `prompt` rather than failing the clip.
- **Persistence boundary, node binding & workflow snapshot:** `h3c_projects/` replaces ONLY `user/__system/h3c_state/` (leaving Managed Projects `/h3c/api/v1/projects` / `timeline_api/` separate and untouched). `H3C_Timeline` binds via `project_id`; `current.json` is the live source of truth; an optional `workflow_snapshot.json` sidecar written only on explicit Render/Save preserves `agent_api` (`kind="native"`) headless execution without 5s timer bloat; timeline revision mismatches on workflow load show a non-blocking banner (`Keep saved draft` vs `Load from workflow`) rather than 409-locking the UI.
- **Checkpoint take layout & undoable restore:** Keep `store.py`'s existing `seg_NNNN` + `takes/<timestamp>/` on-disk layout (100% compatible with existing `output/h3_sequences/` folders and `timeline_api`). Checkpoints key `active_takes` by each take's immutable `entry["created"]` metadata ID (covering clips, bridges, and layers): `save_checkpoint` performs **zero file moves** so active renders stay playable; `restore_checkpoint` writes a lightweight `"Before restore"` JSON safety checkpoint first, skips already-matching active takes, locates other needed takes across `manifest.json` + `takes.saved_takes(folder)` by `entry["created"]`, swaps via `store.put_back_take` (archiving displaced/extra active takes into `takes/<ts>/` via instant `os.replace` where they remain findable by their own `created` ID), and rolls back via `store.undo_moves` on error.
- **Checkpoint take protection:** `takes.delete()` skips any take whose `entry["created"]` is in `project_store.referenced_takes(sequence)` (with a clear count/note) so checkpoints remain intact without duplicating media.
- **`--ink-dim` contrast token:** Raised `Magnetic Cut` dim text token to `#8C8C9E` (WCAG >= 5.0:1 on both Surface and Canvas) to fix placeholder/secondary contrast.

### Intentionally Left Open to the Builder
- Exact internal Python/JS module decomposition, filenames, and helper factoring under `h3_continuity/` and `web/`.
- Exact CSS class naming and DOM structuring inside `Magnetic Cut` and `ComboField`.
- Exact internal JSON field names for non-public persistence metadata (only external `H3C_Timeline` / `agent_api` / `mcp_adapter` contracts are constrained).
- Exact wording of the 3–6 word plain-English preset descriptions and `TextGenerateV2` prompt template strings.
