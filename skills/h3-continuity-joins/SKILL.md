---
name: h3-continuity-joins
description: Use when choosing or debugging how H3 Timeline clips connect or overlap — continue vs cut vs new_scene, seam_warnings, brightness drift, visual memory (cast, scene, scene_tail, selected, off), multi-track cutaways, video layers, unified Join Bridges (insert, flf2va, zero-time edit with camera, seam_mode, audio_mode, bypass, AI Draft Bridge), Shot splitting, loop_to_start, and H3C_ContinuityProtection.
---

# Joins, visual memory, cutaways and bridges

Choose each box's join and visual memory for what that shot needs. A film mixes continuations, cuts, cutaways, and new scenes rather than forcing one mode everywhere.

## The joins

The Studio has two views of the same Timeline. **Canvas** labels the `continue` join **Extend**; **Classic** labels it **Continue**. Cut, New scene and Transition read the same in both, and the box fields below are identical. Canvas's join label also adds, edits and removes a bridge that adds time (`frames`); a replacement bridge (`mode: "replace"`) is made in Classic.

| Join | Box / Timeline fields | What H3 gets |
| --- | --- | --- |
| Continue | `cut: false, new_scene: false` | Last `context_frames` frozen video latents + 40 Hz tick-aligned `carry_audio`. `continuation_guide: true` (default) pins previous last frame at frame 0 to stop contrast flash (`"auto"` skips moving `ref2va` exits `>= 3.5`; `false` disables). `<name>_overlap.mp4` crossfades seams and keeps interpolated midpoints. |
| Cut | `cut: true, new_scene: false` | Fresh start in the same scene; keeps scene/cast visual memory. |
| New scene | `cut: true, new_scene: true` | Fresh scene root for scene memory; prompt defines the new setting/look. |
| Transition | `join: {"kind": "transition", "note": "…"}` on continuing box | Writer guidance for an in-scene motivated transition; rendering still follows `cut`/`new_scene`. |
| Bridge | Top-level `bridges[]` keyed by `before` | Unified Join Bridges on a cut between rendered boxes: `edit` (zero-time in-place FLF2VA replace, `delta_frames = 0`), `flf2va` (FLF2VA insert), or `insert` (T2VA latent-carry insert). |
| Loop to start | `loop_to_start: true` on **last** clip only (omitted when `false`) | Locks closing frame to Clip 1's opening frame (rendered frame 0 > `first` guide > `first` slot). Disallowed on imported, freeze, or multi-layer last clips. |

- **Continuation rules:** Match the rendered ending's pose, framing scale, speed, and lighting. Keep motion moving instead of braking to a hold, and never jump framing scale or flip pace across `cut: false` (`h3_prompt_fields` lints both; use `cut: true`).
- **Limits & soft `seam_warnings`:** A box cannot continue after a predecessor that drops frames (`exact: true` off-grid), plays `< context_frames`, or uses `layers` (set `cut: true`). Trimming `trim_out`, splitting, or tail-patching before `cut: false` preserves the follower and emits reversible `seam_warnings` (`Keep as Cut`, `In-Place Replace (0s)` / `Insert Bridge`, or `Re-render from clip N+1`; see `h3-continuity-editing`).
- **Scene resets:** Start at track start, every `cut: true, new_scene: true`, and any `plate_changes` box (`new_scene: true` with `cut: false` still continues).
- **Seamless loop (`loop_to_start: true`):** Final clip only (`boxes[-1]`, or in `tracks` mode highest-priority clip at `max(end)` with no continuing follower); 1-clip loops need an authored Clip 1 First frame and `played_frames >= 2`. `H3C_ContinuityProtection` suppresses its late capstone while keeping Clip 1 stabilization. Editing Clip 1's opening marks the loop `outdated` (`stale_loop`). Complete full/draft export trims 1 duplicate wrap frame (`1/24` s, preserving 48/72 fps midpoints) unless `trim_out` cut the tail (`loop_tail_trimmed`), with a 35 ms cyclic audio crossfade (`status.loop`).

## Cutaways and multi-angle coverage

1. **Video `tracks` + `overlap_switches` (`requires: ["timeline-tracks-1"]`):**
   - `tracks: [{id, name, type: "video"|"audio"|"text"}]`; clips set `track` and non-overlapping integer `start >= 0`. `Continue` requires an abutting same-track predecessor.
   - `overlap_switches: [{id, from, to, at, fade, sound}]` crossfades (`fade: 0..12`, `sound: "screen"|from|to`) across overlapping video tracks for B-roll/cutaways over an unbroken performance.
2. **Clip `layers` + `switch` (`requires: ["video-layers-1"]`):**
   - Up to 3 extra takes in `box.layers[]` (`{id, seed, prompt, first, last, previews, memory: "off"|"scene"|"selected", memories, dialogue}`) plus `switch: {cuts: [{at, to}], fade: 0..12, sound: "screen"|id, align?: {id: {x, y, scale}}}`. Render via `render_layer`. Every layer must appear in `cuts`, and the following box must be `cut: true`.

## Long chains & `H3C_ContinuityProtection`

- **`H3C_ContinuityProtection` (opt-in graph guidance):** Wire sampling `MODEL` + native Timeline `latent`/`segment` -> `H3C_ContinuityProtection` -> `model` to guider, `latent` to sampler, **returned `segment` to `H3C_SaveSegment`**.
  - Defaults: `enabled: true`, `strength: 0.70`, `mode: "full"` (clamps latent std, edge-preserving `flat_mask` 3×3/5×5 HF overshoot, and mean vs zero-VAE 8×8 RGB framing-matched scene root), `feature_guard: 0.55` (Veda-compatible mid-late DiT `double_block` spatial HF damping, `~0%` overhead), `tail_noise_aug: 0.0` (opt-in `0.04–0.10` tapered prefix noise). Switch `mode` to `"photometric"` (3D RGB highlight/shadow-only anchoring) or `"contrast_only"` (dark-to-bright pans). `attention_balance`/`attention_blocks` require dense attention (not Veda).
  - Rules: Disable pixel `context_noise`; incompatible with `H3C_ContextWindows`. Visual patches (`ai_chunk`, `keyframe_chunk`) stay protected. Protected shots bypass `H3C_DiskCache`, while fresh, disabled, bridge, `plate_changes`, layer, `audio_patch`, and GPU Flatten (`render_flatten`) runs pass through intact. Graph changes require explicit Regenerate.
- **Chain settings & Halo decoding:** Edit long-chain keys via `h3_timeline_edit` (`set_chain_settings`): `"continuation_guide": true|"auto"|false`, `"context_noise": true`, `"audio_continuation": "freeze"|"guide"` (`"guide"` uses native `cond_audio` for `@audio*`/voices while keeping video `carryErr = 0.0`), `"audio_feather": N`, `"video_slices"`, `H3C_ContinuationModel`. Use opt-in `H3C_ContextAVDecode` (`"full_clip"` / `"new_frames_only"`) and `H3C_ExportContinuousLatent` (O(1)-RAM streaming PyAV scene export with 4-tick audio crossfade) for raw-gain Halo decoding. On 2-pass/interpolated graphs, wire 24 fps first-pass decode to `H3C_SaveSegment.guide_frames`. Watch `seam_warnings` for `mixed_protection` / `stale_continuation`.

## Visual memory

Each remembered moment is a 5-frame native latent (`<Video N>`) on a 17-frame boundary inside played footage (never carried overlap). Sources must be rendered first; re-rendering/switching takes marks dependents outdated.

| `memory` | What H3 sees | Best used when |
| --- | --- | --- |
| `cast` | Scheduled entities' current looks + place (up to 3 slots via `bible`; see `h3-continuity-story`) | **Default whenever a `bible` exists** |
| `scene` | Scene root frame 0 + mid/end of previous clip (default without `bible`) | In-scene shots with stable blocking |
| `scene_tail` | 5 frames near previous clip's end (skips frame 0) | **In-scene cuts after posture/blocking shifted** |
| `selected` | Up to 3 explicit `memories: [{box, frame, label}]` | Callbacks to an earlier prop/place |
| `off` | Nothing (raw JSON default when omitted) | Unrelated new scenes or no-recall continuations |

- **Same-scene cut replay (`scene`/`selected`/`cast`):** When neither side speaks, H3 supplies a capped trailing replay (up to 22f / 7 tokens of the predecessor's played frames) to hold layout/motion. `scene_tail` stays at 5f, `new_scene: true` skips old-scene replay, and speaking cuts (`dialogue` cues / `<d>`) fall back to 5f so lips aren't mimicked.

## Join Bridges & splitting

All three active modes live in `timeline.bridges[]` (keyed by `before: <after_box_id>` on a `cut: true` seam with an abutting same-track predecessor) and save into `manifest["bridges"]` (`bridge@<box_id>`), sharing takes, checkpoints, undo, and multi-track support.

| `mode` | Delta | Engine & anchors | Lengths (24 fps) | Best used when |
| --- | --- | --- | --- | --- |
| `edit` *(In-Place Replace 0s)* | **`0` frames** | Shared FLF2VA (`MiniMaxH3ImageToVideo`) + 1f/end trim (`trim_start_frames = 1`) from `A[V_A - left - 1]` to `B[right]` | `left >= 1`, `right >= 1`, `left + right` in `10..120`; `17k + 3` presets **`20, 37, 54, 71, 88, 105`** (default `18/19 = 37f`) | **Locked audio tracks, beat-synced edits, mismatched scenes, zero duration drift.** |
| `flf2va` *(FLF2VA Insert)* | `+frames` (full video only) | Same FLF2VA + 1f/end trim from `A[V_A - 1]` to `B[0]` | `10..120`; `17k + 3` presets **`20, 37, 54, 71, 88`** (default `37f`) | Adding transition time across mismatched, imported, trimmed, patched, or layered clips (`V >= 1`). |
| `insert` *(Latent Insert)* | `+frames` (full video only) | Pure `t2va` latent carry from `A` + freeze of `B` | **`12, 29, 46`** (default `29f`) | Smooth latent blends on matching scenes (`V >= 5`, no locked audio). |

- **Feature flag & compatibility:** Add `"join-bridges-1"` to `timeline.requires` for `flf2va`/`edit` or when setting `camera`, `seam_mode`, `audio_mode`, or `bypass: true` (omitted on pure legacy `insert`). Legacy `mode: "replace"` stays disabled (`replacement.UNAVAILABLE`) — migrate to `mode: "edit"` or remove. `17k + 3` presets generate `G = N + 2 = 17k + 5` natively with zero wasted frames; `trim_start_frames = 1` keeps 24/48/72 fps video and audio sample-locked with zero duplicate endpoints.
- **Camera, 2-axis combos, `seam_mode`, CFG=1 safety:** Optional `camera` (`{movement_id?, variant_id?, movement, direction?, speed?: ""|"slow"|"normal"|"fast", amplitude?: ""|"small"|"normal"|"large", secondary_movement_id?, secondary_variant_id?, secondary_movement?, secondary_direction?}` — hard 2-axis cap across 30 physical-axis moves & 12 combo recipes like *Rising Spiral*, *Pull-Pan Reveal*, *Gritty Chase*; host & MCP reject conflicting axes, static+motion, dual rigs, rig+translation, and orphan `secondary_direction`) or non-`"auto"` `seam_mode` (`"auto"` | `"motion_blur"` | `"rack_focus"` | `"foreground_pass"`, `flf2va`/`edit` only) auto-compiles the FL2VA prompt header even with `prompt: ""` and forwards both moves to `h3_story_draft(kind="bridge")`. All cues are CFG=1-safe (zero `lint_screen_fx` tokens); never emit `<Video 1>` or raw `@mentions`.
- **Audio & locks (`audio_mode` on `edit`):** `"keep_original"` (default) pins audio during sampling via 3-tier `latents.pin_target_audio` (active `pin_target_audio` lane > overlapping locked `in_full_video` track > spliced A/B waveforms) and plays lossless original audio with a 20 ms crossfade on export (`0` `lock_conflicts`; overlapping `on_screen`/`unknown` dialogue cues emit non-blocking `dialogue_warnings`). `"regenerate"` (always used on `insert`/`flf2va`, optional on `edit`) uses bridge-generated audio trimmed by `trim_start_frames = 1`.
- **Bounds & `bypass`:** `edit` requires `V_A - left >= 1` and `V_B - right >= 1` (**`>= 2`** when clip `B` is the final clip with `loop_to_start: true`); adjacent active `edit` bridges sharing clip `B` require `V_B - right_1 - left_2 >= 1` (`>= 2` if looped). `bypass: true` reverts full/draft playback to the hard cut without deleting the take (`kind: "all"` skips bypassed bridges; explicit `kind: "bridges"` still renders them).
- **Splitting:** **Split before Shot N** splits timed `[Shot N]` into unrendered `cut: true` boxes. For razor splits (`S`), trims, and patches on rendered clips, see `h3-continuity-editing`. Split-at-guide and Guide Recheck are retired.
- **MCP workflow:** Author/update/bypass/remove bridges via `h3_timeline_edit` (`upsert_bridge`, `remove_bridge`); draft mode-aware prompts via `h3_story_draft` (`kind: "bridge"`, `bridge_mode`, `bridge_frames` or `left_frames`/`right_frames`, `camera`, `seam_mode`, `audio_mode`); plan/render via `h3_plan_video` / `h3_render_video` (`selection: {"kind": "bridges", "ids": ["<box_id>"]}` or `{"kind": "all"}`); inspect status/warnings via `h3_timeline_status`; switch takes via `h3_takes_list` / `h3_takes_use`; rebuild preview/master via `h3_timeline_build_video`. For clip regeneration preflight use `h3_timeline_regeneration` and pass `selection.rebuild_continuity` explicitly.
