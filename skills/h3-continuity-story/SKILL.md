---
name: h3-continuity-story
description: Use when authoring or checking stories in Studio's Story drawer, a Story bible, Cast entities or continuity diagnostics — including living per-clip beats (outline/expand/ripple), ComfyUI Generate Text node vs HTTP API backend, story templates (user/h3c_templates), idea images, characters/places/props, looks, cast schedules, Add from Cast (assign), memory "cast" and pins, CFG=1 vignette/grain prompt lints, Vision QC (checks.json) and CIELAB exposure/colour drift.
---

# Studio Story, the bible, Cast and continuity checks

Everything here is optional: timelines render from native box prompts directly, while Studio's built-in Story drawer, the `bible`, and checks help plan living per-clip beats, consistent casts, and continuity across cuts.

## Studio Story drawer, AI source & templates

- **Studio-native (`timeline.story` + per-box `beat` / `ending_summary` / `story_outdated` / `prompt_origin`):** Story authoring lives inside Studio's Left Rail **Story** drawer — no separate `H3C_Story` node is required (legacy `H3C_Story` nodes load as deprecated read-only migration shims that move inputs into Studio once).
- **Dual AI backend (`GET|POST /h3c/story/settings`):**
  - **ComfyUI node (`comfy_node`, default when wired):** Uses a generative text node wired into `H3C_Timeline.text_generator` (MiniMax H3's CLIP is truncated at layer 50 and cannot generate text — wire a generative CLIP such as Qwen3-VL or Gemma 3/4 into ComfyUI's **Generate Text** node).
  - **API endpoint (`http`):** Calls any configured OpenAI-compatible endpoint (API keys live on the ComfyUI server via `/h3c/story/key`, never in workflows; `thinking` toggles reasoning effort; `send_pictures` includes reference/idea images).
- **Living-beats workflow (`/h3c/story/outline`, `/expand`, `/ripple`, `/check`, `/job`, `/cancel`):**
  - **`outline`**: Generates or updates per-clip living beats (`boxes[].beat`) and `story` brief metadata from `premise`, `rules`, `template`, and `idea_images`.
  - **`expand`**: Expands a single clip's beat into a structured MiniMax-H3 clip prompt (`prompt_origin: "ai"`, `ending_summary` captured for downstream continuity) without rewriting unrelated clips.
  - **`ripple`**: Rewrites eligible downstream AI-owned unrendered clips after a changed beat (`story_outdated: true`) while preserving manual and rendered clips unless explicitly forced.
- **Idea images & templates:** Idea images guide palette/lighting/composition without consuming the 9-pic limit unless `@imageN` mentioned. Story **Templates** live in `user/h3c_templates` (`*.md` or folder with `SKILL.md`, `<= 100,000` chars; bundled read-only **Music video** and **Trailer** examples; `docs/STORY-TEMPLATES.md`), and the **Story format** `ComboField` offers curated presets alongside free text.

## Pre-render hygiene (CFG=1 & `prompt_fields` lints)

- Turbo H3 graphs use `BasicGuider` at `CFG=1` with **no negative prompt**: unsolicited `35mm`, `16mm`, `anamorphic`, `film grain`, `vignette`, `crackle`, `vintage`, `lens flare`, or `overlay` words in `bible.style` or box prompts trigger dark corner vignettes and grain/crackle spikes (`crackling` ambience can also induce visual crackle). Keep clean modern positive wording unless film FX is requested.
- Always inspect `h3_inspect` `prompt_fields` before queueing GPU renders — it catches unbound `<Subject N>`, `unsolicited_screen_fx`, `continuation_framing_jump`, `continuation_speed_flip`, and `lighting_drift`.

## Story bible, Cast & `memory: "cast"`

- **`timeline.bible` + per-box `cast` / `schedule` / `join`:** Tracks characters, places, and props with descriptions, pictures, voices, and `looks` (outfit/state changes starting at a box, optional new picture). Cast edits update Story-linked prompts cleanly via `/h3c/timeline/bible` (`status`, `apply`, `assign`). Appearance belongs to Cast, not per-box invention.
- **Prefer `Add from Cast` (`assign`):** Given `box` and `entity`, picks the next unused `<Subject N>` (avoiding `<Subject N>` numbering collisions), adds `subject_definitions:` + `cast` + `schedule`, and keeps atomic changes undoable — never adds shots/actions.
- **Always use `memory: "cast"` when a `bible` exists:**
  - Automatically sends up to 3 five-frame latent references (capped lower if RefMods videos exist): (1) scheduled characters without a current-look picture in the box (from their latest `pin` since that look began, else mid-shot/exit of the look's first box), then (2) the scheduled `place` (unless continuing in the same place). At a cut, the preceding shot still leads (unless the cut speaks/sings; see `h3-continuity-joins`).
  - **Pin moment for…** in Studio lets you pin an ideal frame of a character or place once rendered; Story expansion promotes `scene` boxes using a bible to `cast` (while respecting explicit `off`/`selected`).

## Post-render continuity check (`checks.json`) & MCP tools

- **Metrics + Vision QC:** Checks up to 5 shot midpoints + last frame + Cast pics + predecessor last frame (`new_scene` skips prior join). Vision reports `character`, `prop`, `place`, `join`, and `fx` defects; quantitative checks run even without a vision model: CIELAB drift from scene start (`a*b* >= 8`, `L* >= 4.5`, texture `>= +25%`), adjacent `Box N-1` -> `Box N` `L*` exposure steps, corner-vs-edge vignette + HF grain/crackle spikes, and **native-FPS** 1-step duplicate/freeze hitches + `v_after / v_before` speed ratio.
- **Results & Retakes:** Cached in `checks.json` (re-render invalidates; never auto-renders; `Retake` tries a new seed while saving the old take). Always watch rendered joins directly too.
- **MCP (`h3_story`, `h3_library`):** `h3_story` exposes `outline`, `expand`, `ripple`, `check`, `still_prompts`, `templates`, `settings`, and `bible` (`status`/`apply`/`assign`) against a saved project revision (keep request keys; poll `h3_job_status`; save explicit proposals; late results never overwrite newer saves). `h3_library` manages unified `/h3c/projects/*` entries: `list`, `load`, `delete`, lightweight JSON `checkpoint` / `restore`, `duplicate`, and `export_json` / `import_json` (zero media copied).
