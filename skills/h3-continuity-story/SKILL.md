---
name: h3-continuity-story
description: Use when authoring or checking stories in Studio's Story drawer, a Story bible, Cast entities, standalone Generate Text (H3C_Timeline.text_generator, H3C_ChunkMediaSource), chunk-edit or bridge-draft AI Assist, unified h3c_projects checkpoints or continuity diagnostics — including living per-clip beats (outline/expand/ripple), HTTP API backend, user/h3c_templates, idea images, looks, cast schedules, Add from Cast (assign), memory "cast" and pins, CFG=1 vignette/grain prompt lints, Vision QC (checks.json) and CIELAB drift.
---

# Studio Story, the bible, Cast and continuity checks

Everything here is optional: timelines render from native box prompts directly, while Studio's built-in Story drawer, standalone **Generate Text** (`H3C_Timeline.text_generator`), the `bible`, and checks help plan living per-clip beats, draft chunk/bridge edits, keep casts consistent, and verify continuity across cuts.

## Studio Story drawer, standalone `Generate Text` & templates

- **Studio-native (`timeline.story` + per-box `beat` / `ending_summary` / `story_outdated` / `prompt_origin`):** Story authoring lives inside Studio's Left Rail **Story** drawer — **zero `H3C_Story` node is needed** (legacy `H3C_Story` loads only as a deprecated read-only migration shim).
- **Dual AI backend (`GET|POST /h3c/story/settings`):**
  - **Standalone ComfyUI `Generate Text` (`comfy_node`, default when wired):** Wire ComfyUI's native `TextGenerateV2` (or compatible LLM node) directly to `H3C_Timeline.text_generator` (`examples/h3c_timeline_generate_text_editing.json`). MiniMax H3's CLIP is truncated at layer 50 (`no lm_head`) and cannot generate text — wire a generative CLIP (e.g. Qwen 3.5/3.8, Gemma 4, Qwen3-VL) into `Generate Text`.
  - **Multimodal chunk routing (`H3C_ChunkMediaSource` + `chunk_media_mode`):** For sub-clip editing, `H3C_ChunkMediaSource` extracts exact `(IMAGE, AUDIO)` tensors and `story_backend` inspects upstream `CLIPLoader` family so media is never silently dropped: `auto` routes **Gemma 4** (non-31B) to `video_audio`, **Qwen 3.5/3.8** to `video` (2 fps), and **Qwen3-VL**, **Gemma 4 31B**, unknown CLIPs, API nodes, or **HTTP** to sampled `keyframes` (override via `auto` | `video_audio` | `video` | `keyframes`).
  - **API endpoint (`http`):** Calls any OpenAI-compatible endpoint (keys live server-side via `/h3c/story/key`, never in workflows; `thinking` toggles reasoning effort; `send_pictures` includes reference/idea images).
- **Living-beats & editing AI routes (`/h3c/story/outline`, `/expand`, `/ripple`, `/chunk-edit`, `/bridge-draft`, `/check`, `/job`, `/cancel`):**
  - **`outline` / `expand` / `ripple`**: Draft living per-clip beats (`boxes[].beat`), expand one beat into a MiniMax-H3 prompt (`prompt_origin: "ai"`, `ending_summary`), or ripple changed beats across eligible unrendered AI clips while preserving manual/rendered clips.
  - **`chunk-edit` & `bridge-draft`**: Multi-turn sub-clip AI Assist (`/h3c/story/chunk-edit` -> `{prompt, exit_mode, audio_mode, loosen_ref, note}`) and **AI Draft Bridge** (`/h3c/story/bridge-draft`) draft prompts for human review and **never** auto-queue GPU renders (`h3-continuity-editing`).
- **Idea images & templates:** Idea images guide palette/lighting/composition without consuming the 9-pic limit unless `@imageN` mentioned. Story **Templates** live in `user/h3c_templates` (`*.md` or folder with `SKILL.md`, `<= 100,000` chars; bundled **Music video** and **Trailer** examples; `docs/STORY-TEMPLATES.md`), and **Story format** offers curated presets alongside free text.

## Pre-render hygiene (CFG=1 & `prompt_fields` lints)

- Turbo H3 graphs use `BasicGuider` at `CFG=1` with **no negative prompt**: unsolicited `35mm`, `16mm`, `anamorphic`, `film grain`, `vignette`, `crackle`, `vintage`, `lens flare`, or `overlay` words in `bible.style` or box prompts trigger dark corner vignettes and grain/crackle spikes (`crackling` ambience can also induce visual crackle). Keep clean modern positive wording unless film FX is requested.
- Always inspect `h3_prompt_fields` before queueing GPU renders — it catches unbound `<Subject N>`, `unsolicited_screen_fx`, `continuation_framing_jump`, `continuation_speed_flip`, and `lighting_drift`. Use `h3_prompt_assist` (`field` or `block`, styles `short`/`detailed`/`elaborate`) for AI-assisted prompt drafting.

## Story bible, Cast & `memory: "cast"`

- **`timeline.bible` + per-box `cast` / `schedule` / `join`:** Tracks characters, places, and props with descriptions, pictures, voices, and `looks` (outfit/state changes starting at a box, optional new picture). Cast edits update Story-linked prompts cleanly via `/h3c/timeline/bible` (`status`, `apply`, `assign`). Appearance belongs to Cast, not per-box invention.
- **Prefer `Add from Cast` (`assign`):** Given `box` and `entity`, picks the next unused `<Subject N>` (avoiding `<Subject N>` numbering collisions), adds `subject_definitions:` + `cast` + `schedule`, and keeps atomic changes undoable — never adds shots/actions.
- **Always use `memory: "cast"` when a `bible` exists:**
  - Automatically sends up to 3 five-frame latent references (capped lower if RefMods videos exist): (1) scheduled characters without a current-look picture in the box (from their latest `pin` since that look began, else mid-shot/exit of the look's first box), then (2) the scheduled `place` (unless continuing in the same place). At a cut, the preceding shot still leads (unless the cut speaks/sings; see `h3-continuity-joins`).
  - **Pin moment for…** in Studio lets you pin an ideal frame of a character or place once rendered; Story expansion promotes `scene` boxes using a bible to `cast` (while respecting explicit `off`/`selected`).

## Post-render continuity check (`checks.json`) & MCP tools

- **Metrics + Vision QC:** Checks up to 5 shot midpoints + last frame + Cast pics + predecessor last frame (`new_scene` skips prior join). Vision reports `character`, `prop`, `place`, `join`, and `fx` defects; quantitative checks run even without a vision model: CIELAB drift from scene start (`a*b* >= 8`, `L* >= 4.5`, texture `>= +25%`), adjacent `Box N-1` -> `Box N` `L*` exposure steps, corner-vs-edge vignette + HF grain/crackle spikes, and **native-FPS** 1-step duplicate/freeze hitches + `v_after / v_before` speed ratio.
- **Results & Retakes:** Cached in `checks.json` (re-render invalidates; never auto-renders; `Retake` tries a new seed while saving the old take). Always watch rendered joins directly too.
- **Unified `h3c_projects` & MCP:** Projects persist in SQLite + `h3c_projects/<project_id>/current.json` with lightweight KB-sized JSON checkpoints (zero media copied; `referenced_takes()` protects `source_take`, freeze, patch, and checkpoint takes from GC). Use `h3_story_run` (`outline`, `expand`, `ripple`, `check`, `still_prompts`), `h3_story_draft` (`chunk_edit`, `bridge`), `h3_prompt_assist` (`field`, `block`), `h3_story_templates`, `h3_story_settings_get`/`h3_story_settings_update`, and `h3_story_bible_status`/`h3_story_bible_update` (`apply`/`assign`) against a saved revision (keep request keys; poll `h3_job_status`; save explicit proposals; late results never overwrite newer saves). Use `h3_library_search`, `h3_library_update_meta`, `h3_library_lifecycle`, `h3_library_folders`, `h3_checkpoints`, `h3_project_manage`, and `h3_project_export_json`/`h3_project_import_json` for project organization and checkpoints.
