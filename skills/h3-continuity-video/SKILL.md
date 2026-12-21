---
name: h3-continuity-video
description: Use when authoring, planning, editing, rendering, reviewing or debugging MiniMax H3 video in ComfyUI H3 Continuity Studio, H3 Timeline, H3 Story, .h3c projects, Timeline API v1 or MCP — including non-destructive clip editing and surgical chunk patches (clip-edits-1), standalone Generate Text (H3C_Timeline.text_generator), long seamless sequences, music videos, multi-track cutaways, multi-angle clip layers, joins, visual memory, references, soundtracks and continuity checks.
---

# H3 Continuity Studio

H3 Continuity Studio arranges a film as **boxes** (called clips in the Studio) on an **H3 Timeline**. Each box is one MiniMax H3 generation, with non-destructive clip edits (`clip-edits-1`) and standalone native ComfyUI **Generate Text** (`H3C_Timeline.text_generator`) supported without an `H3C_Story` node. This entry skill routes to seven scoped skills — read the host guidance first, then open only the skills your task touches.

## Read the host first

- **MCP:** call `h3_capabilities`, then `h3_read_guidance` (`skill://h3-continuity-video/SKILL.md` and `h3c://docs/MCP.md`). Load scoped skills via `skill://<name>/SKILL.md`.
- **HTTP:** read `GET /h3c/timeline/instructions` before authoring. Prefer its `skills` and `guides[]` (`base`, `ref`, `prompt-writing`, `transitions`, `native-transitions`, `external-timeline`, `timeline-text`, `timeline-audio`, `timeline-references`, `timeline-api`, `limits`, `clients`) over local copies so guidance matches the running host.

## Skill pack

| Skill | Load it when the work involves |
| --- | --- |
| `h3-continuity-editing` | non-destructive editing (`clip-edits-1`), `[In, Out]` AI chunk patches (`ai_chunk`), CPU `mute`/`duck` & Arm D `ai_audio_only`, keyframe still fixes (`keyframe_chunk`), `trim_in`/`trim_out`, slip/slide, razor split (`S`), Branch/Freeze, take comping (`Add to Comp`), `1..6` multi-take batching, Instant/GPU Flatten, standalone `Generate Text` chunk AI Assist |
| `h3-continuity-joins` | continue vs cut vs new_scene, seam freezes or brightness drift, `H3C_ContinuityProtection`, `continuation_guide`, visual memory (`cast`/`scene`/`selected`/`off`), multi-track `tracks` + `overlap_switches`, multi-video `layers` + `switch`, insertion bridges, soft `seam_warnings`, splitting at `[Shot N]` |
| `h3-continuity-timing` | `17k+5` / `17k` frame grid, beat/lip-sync/music-video phrasing without over-cutting, `exact` lengths, `carry_conflict`, `max_frames` > 362 (`H3C_ContextWindows`), `long_merge`, `H3C_JoinChain`, `H3C_DiskCache` |
| `h3-continuity-references` | `t2va`/`flf2va`/`ref2va` modes, `flf_refmods`, prompt sections, `<Subject N>` rules, CFG=1 clean-frame lints, `@` mentions, pictures (`image17+`), guides, `h3_stills_generate` (`P-H3-Image Still`, `MiniMax H3 Image Still`), `h3_scene_map_preview`, RefMods, plates, `video_slices` |
| `h3-continuity-sound` | `audio_clips` (`@audio4+` uploaded, `@audio1..3` wired), master soundtrack (`in_full_video`), `box_windows`, `disabled_refs`, `dialogue` cues vs `<d>`, `carry_audio`, `audio_feather`, `voice_clips` (`audio4+`), `timed_text` and `text_lanes` |
| `h3-continuity-story` | Studio-native Story drawer (`outline`/`expand`/`ripple`/`check`), `H3C_Timeline.text_generator` & HTTP AI backends, `user/h3c_templates`, idea images, Story `bible`, Cast entity registry (`looks`, `schedules`, `pins`, `assign`), `memory: "cast"`, Vision QC (`checks.json`), CIELAB exposure/colour drift |
| `h3-continuity-api` | `h3c-mcp` tools, `h3_timeline_edit` / `h3_timeline_status` / `h3_plan_video` / `h3_render_video` / `h3_library_search` / `h3_view_image`, Timeline API v1 (`/h3c/api/v1`), `/h3c/timeline/prepare`, `requires` flags, revisions, held jobs, takes, workflow export |

## Seamless continuity decision table

Pick the right Timeline tool before chopping a sequence into hard cuts:

| Creative need | Best Continuity tool | Avoid |
| --- | --- | --- |
| Continuous action, singing or dialogue in one setting | Grid-aligned **`cut: false` continue** (`17k+5` fresh, `+17k` continuing) or **timed `[Shot N] At MM:SS.mmm,` stages** in one box | Making 1 lyric/dialogue line = 1 off-grid `exact: true` cut |
| B-roll or cutaways over an unbroken performance (music video, interview) | **Independent video `tracks`** (`timeline-tracks-1`) + `overlap_switches`: continuous performance on Track 1, cutaways on Track 2 | Breaking Track 1 performance continuity with cuts |
| Multi-angle coverage of the exact same clip window | **Multi-video `layers` + `switch`** (`video-layers-1`): up to 4 parallel H3 takes switched on-beat inside one box | Duplicating the clock with off-grid cuts |
| New camera angle in the same scene | **`cut: true, new_scene: false`** with `memory: "cast"` (if `bible` exists) or `"scene"`, plus `H3C_ContinuityProtection` | `memory: "off"` or guessing `selected` frame numbers on unrendered boxes |
| New location, time of day, or wardrobe change | **`cut: true, new_scene: true`** (or `plate_changes` for an in-scene look/prop change) | Keeping `new_scene: false` across locations |
| Soften an existing cut between rendered boxes | Unified **Join Bridges** (`h3-continuity-joins`: `edit` zero-time in-place FLF2VA keeps locked audio in sync; `flf2va` / `insert` add frames) | Adding time-inserting bridges inside a locked `in_full_video` soundtrack |
| Fix only 1–3 s of a rendered clip (glitch, prop, line, or sound) | Non-destructive **`[In, Out]` patch** (`h3-continuity-editing`: `ai_chunk`, `audio_patch`, `keyframe_chunk`, or comped `take`) | Regenerating the full clip and risking downstream continuity |
| Infinite seamless looping video (last clip wraps smoothly to Clip 1) | **`loop_to_start: true` on the last clip** (`h3_timeline_edit` `set_loop`): locks last clip's end to Clip 1 frame 0, trims duplicate wrap frame (`1/24` s) + 35 ms cyclic audio crossfade on export | Manually copying a still into `box.last` (stutters on duplicate wrap frame and drifts when Clip 1 re-renders) |

## Timeline in brief & authoring invariants

- **Frame grid (24 fps):** Fresh boxes (`cut: true` or track start) generate `17k + 5` (`>= 22`, max `362`); continuing boxes add `17k` new frames (`>= 17`, max `362 - context_frames`) and carry `context_frames` (`22`, `39`, `90`, `141`) + tick-aligned `carry_audio`. Raising `max_frames` (up to `991`) enables `H3C_ContextWindows`.
- **Owned fields:** Box keys: `id`, `frames`, `seconds`, `exact`, `prompt`, `prompt_spec` (`structured-prompts-1` v1 JSON, authoritative when present — never emit `Key: Value` cue lines or redundant `shot.description`; compiles deterministically to clean natural MiniMax-H3 prose with persisted `advanced` toggle, read-only compiled `Raw text` preview, `Detach to raw text`, and `h3_prompt_convert` for legacy clips), `seed`, `cut`, `new_scene`, `first`, `last`, `loop_to_start`, `previews`, `memory`, `memories`, `dialogue`, `flf_refmods`, `plate_changes`, `plate_edits`, `cast`, `schedule`, `join`, `source`, `track`, `start`, `layers` (layers also support `prompt_spec`), `switch`, `scene_map`, `trim_in`, `trim_out`, `source_take`, `source_box`, `freeze`, `patches` (never persist `active_take` on `patches[]`). Timeline keys: `prompt` (shared header), `requires`, `tracks`, `overlap_switches`, `text_lanes`, `markers`, `pictures`, `audio_clips`, `voice_clips`, `timed_text`, `dialogue`, `bible`, `refmods`, `plates`, `disabled_refs`, `reference_replacements`, `bridges`, `max_frames`, `continuation_guide`, `context_noise`, `audio_feather`, `video_slices`. Store extra custom metadata under another key (e.g. `edit`); never hand-author `source`.
- **Box lengths belong to the author:** Never alter `frames`, `seconds`, `exact`, or flip `cut` on an un-exact box just to make a dependent frame, bridge, or prompt stage fit — move the dependent item instead, or ask the user before shifting downstream boxes.
- **JSON vs Studio defaults:** Studio/Story clips default to `memory: "scene"`; raw JSON clips without `memory` default to `"off"`. Always set `memory` deliberately (`"cast"` with a `bible`, `"scene"` in-scene, `"selected"` for callbacks, `"off"` on continuations needing no earlier recall). Un-`exact` boxes snap to the grid unless `exact: true`.
- **Self-contained `<Subject N>` & CFG=1 hygiene:** Every `<Subject N>` used in a box's `summary` or `shots[]` MUST be defined in `subject_definitions` (or shared `prompt`), with exact matching numbers. Never put unsolicited `35mm`, `vignette`, `grain`, `crackle`, `vintage`, `lens flare`, or `overlay` words in prompts unless explicitly requested, and keep `summary` camera-free (`h3_prompt_fields` lints contradiction clashes, unbound subjects, and screen-FX tokens).
- **Current vs Outdated, Takes & Full Video:** A box is current while its saved MP4 + latent `.safetensors` + last-frame PNG in `output/h3_sequences/<name>/` match its inputs and predecessor. Outdated takes stay playable until explicitly regenerated (`render_box` / Studio Regenerate). Earlier takes stay in `takes/` with ratings (`0..5`) and tags; restore good takes (`h3_takes_use`) or vacate for a fresh render (`h3_takes_clear`) rather than deleting blindly. Build on-demand draft or seam-blended master `<name>_full.mp4` via `h3_timeline_build_video`; mixed resolutions resize to the smallest pixel-count clip (preserve matching aspect ratios). `<name>_partial.mp4` and `<name>_overlap.mp4` aid review but do not prove all boxes are current.
- **Revisions, Browser & Human Boundaries:** `h3_checkpoints` and `h3_library_search` track lightweight JSON checkpoints and server revisions; browser Undo/Redo, autosave, layout, playback, and waveform/beat snap stay browser-side (unsaved browser edits are invisible to MCP). Read before writing on revision conflicts. Never abandon a held job, delete takes, or spend extra GPU time without explicit human approval.
- **Pre-render check:** Run `h3_prompt_fields`, `h3_timeline_status`, and `h3_plan_video` before queueing GPU renders; verify technical completion (files, frames, duration) separately from creative acceptance (watching the joins and inspecting frames with `h3_extract_frame` + `h3_view_image`).
- **Install pack:** Run `python skills/install.py` from the ComfyUI node checkout so `~/.agents/skills`, `~/.claude/skills`, and `~/.codex/skills` link every skill to the running code.
