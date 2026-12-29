---
name: h3-continuity-joins
description: Use when choosing or debugging how H3 Timeline clips connect or overlap — continue vs cut vs new_scene, seam_warnings, brightness drift, visual memory (cast, scene, scene_tail, selected, off), multi-track cutaways, video layers, unified Join Bridges (insert, flf2va, zero-time edit with camera, seam_mode, audio_mode, bypass, AI Draft Bridge), Shot splitting, loop_to_start, and H3C_ContinuityProtection.
---

# Joins, visual memory, cutaways and bridges

Choose each box's join and visual memory for what that shot needs. A film mixes continuations, cuts, cutaways, and new scenes rather than forcing one mode everywhere.

## The joins

| Join | Box / Timeline fields | What H3 gets |
| --- | --- | --- |
| Continue | `cut: false, new_scene: false` | Last `context_frames` frozen video latents + 40 Hz tick-aligned `carry_audio`. `continuation_guide: true` (default) pins previous last frame at frame 0 to stop contrast flash (`"auto"` skips moving `ref2va` exits `>= 3.5`; `false` disables). `<name>_overlap.mp4` crossfades seams and keeps interpolated midpoints. |
| Cut | `cut: true, new_scene: false` | Fresh start in the same scene; keeps scene/cast visual memory. |
| New scene | `cut: true, new_scene: true` | Fresh scene root for scene memory; prompt defines the new setting/look. |
| Transition | `join: {"kind": "transition", "note": "…"}` on continuing box | Writer guidance for an in-scene motivated transition; rendering still follows `cut`/`new_scene`. |
| Bridge | Top-level `bridges[]` keyed by `before` | Unified Join Bridges on a cut between rendered boxes: `edit` (zero-time in-place Ref2VA two-clip replace, `delta_frames = 0`), `flf2va` (FLF2VA insert), or `insert` (T2VA latent-carry insert). |
| Cut transition / J-L split | Top-level `cut_transitions[]` keyed by `before` (`requires: ["cut-transitions-1"]`) | Deterministic CPU-only visual transition (`cross_dissolve`, `dip_to_black`, `dip_to_white`, directional `wipe`, `0..72` frames) and/or J/L audio split edit (`audio_offset` `-72..72`, `audio_crossfade` `0..72`). Zero duration change, zero GPU re-renders. |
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
  - Rules: Disable pixel `context_noise`. Under `on_context_windows: "auto"` (default), coordinates with `H3C_ContextWindows` / `MiniMaxH3ContextWindows` in either wiring order: single-window clips strip unused window handlers so full `x0` protection runs, multi-window continuing/ending/spatially-masked clips run windowed protection (window-aware `feature_guard`, `tail_noise_aug`, `seam_adapter`, exact restoration; skipping full-clip `x0` stabilization and `attention_balance`), and multi-window `cut_memory` clips without carried/ending/spatial-mask regions pass through cleanly with a warning (preserving `H3C_DiskCache`); set `on_context_windows: "error"` to raise `ValueError`. Visual patches (`ai_chunk`, `keyframe_chunk`) stay protected. Protected shots bypass `H3C_DiskCache`, while fresh, disabled, bridge, `plate_changes`, layer, `audio_patch`, and GPU Flatten (`render_flatten`) runs pass through intact. Graph changes require explicit Regenerate.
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
| `edit` *(In-Place Replace 0s)* | `0` frames | Ref2VA (`MiniMaxH3ReferenceToVideo`) two `5f` surviving refs (`<Video 1>` ending at `A[V_A - left - 1]`, `<Video 2>` starting at `B[right]`). On `17k+12` spans with `>=5f` per side: **zero-VAE `noise_mask=0` `5f` prefix/suffix carry (no `AddGuide`, `5+N+5=17k+5`, `context_frames=5`)**. Off-grid or `<5f` sides use `MiniMaxH3AddGuide` (`trim_start_frames=1`). | `left,right >= 1`, sum `10..120`; `17k+12` presets **`12,29,46,63,80,97,114`** (default `14/15=29f`; `46f` for wide sweeps) | Locked audio, beat-synced cuts, mismatched scenes, `ref2va` checkpoints, 0 drift |
| `flf2va` *(FLF2VA Insert)* | `+frames` | FLF2VA (`MiniMaxH3ImageToVideo`) on Pass-1 endpoints + 1f/end trim (`A[V_A-1]` -> `B[0]`) | `10..120`; `17k+3` presets **`20,37,54,71,88`** (default `37f`) | Adding time across mismatched, imported, trimmed, patched, or layered clips (`V>=1`) |
| `insert` *(Latent Insert)* | `+frames` | Pure `t2va` latent carry from `A` + freeze of `B` | **`12,29,46`** (default `29f`) | Matching-scene latent blends (`V>=5`, no locked audio) |

- **Feature flag & compatibility:** Require `"join-bridges-1"` for `flf2va`/`edit`, `camera`, `seam_mode`, `audio_mode`, or `bypass: true` (omitted on legacy `insert`). Legacy `mode: "replace"` stays disabled (`replacement.UNAVAILABLE`); migrate to `edit` or remove. `edit` `17k+12` keeps native `ref2va` sharpness (`5f` carry, `context_frames=5`); `flf2va` `17k+3` trims 1f/end (`G=N+2=17k+5`), preserving 24/48/72 fps A/V sync.
- **Camera, 2-axis combos, `seam_mode`, CFG=1 safety:** Optional `camera` (`{movement_id?, variant_id?, movement, direction?, speed?: ""|"slow"|"normal"|"fast", amplitude?: ""|"small"|"normal"|"large", secondary_movement_id?, secondary_variant_id?, secondary_movement?, secondary_direction?}` — max 2 axes across 30 physical-axis moves & 12 recipes; rejects axis/rig/static clashes & orphan `secondary_direction`) or non-`"auto"` `seam_mode` (`"auto"|"motion_blur"|"rack_focus"|"foreground_pass"`, `flf2va`/`edit` only) auto-compiles mode headers (`<Video 1>`/`<Video 2>` for `edit`, FL2VA Picture 1/2 for `flf2va`) even with `prompt: ""` and forwards both moves to `h3_story_draft(kind="bridge")`. Zero `lint_screen_fx` tokens; author prose omits `<Video 1>`/`<Video 2>` and `@mentions`.
- **Audio & locks (`audio_mode` on `edit`):** `"keep_original"` (default) pins audio via `latents.pin_target_audio` (`pin_target_audio` lane > locked `in_full_video` > spliced A/B only when `on_screen`/`unknown` dialogue overlaps) with a 20 ms export crossfade (`0` `lock_conflicts`; overlapping dialogue cues emit `dialogue_warnings`). `"regenerate"` uses bridge audio trimmed 1f.
- **Bounds & `bypass`:** `edit` requires `V_A - left >= 1` and `V_B - right >= 1` (`>= 2` if `B` is last with `loop_to_start`); adjacent `edit` bridges on `B` require `V_B - right_1 - left_2 >= 1` (`>= 2` if looped). `bypass: true` reverts playback to the cut while keeping takes (`kind: "all"` skips bypassed; `kind: "bridges"` still renders them).
- **Splitting:** **Split before Shot N** splits timed `[Shot N]` into unrendered `cut: true` boxes (see `h3-continuity-editing` for razor splits/trims/patches).
- **Cut transitions & J/L split edits (`cut_transitions[]`, `requires: ["cut-transitions-1"]`):** Stored outside `Box` (never changes clip `layout_key` or triggers GPU re-renders). Keyed by `before: <after_box_id>` on a `cut: true` seam with an abutting same-track predecessor: `{before, type: "none"|"cross_dissolve"|"dip_to_black"|"dip_to_white"|"wipe", frames: 0..72, direction?: "left"|"right"|"up"|"down", audio_offset: -72..72, audio_crossfade: 0..72, bypass?: bool}`. Consumes trim handles first or blends surviving edge frames while preserving exact total duration (`delta_frames = 0`). Active visual cut transitions conflict with active (non-bypassed) AI Join Bridges on the same cut—bypass either to A/B compare; audio-only J/L edits (`type: "none"`) work on plain cuts. Author via `h3_timeline_edit` (`upsert_cut_transition`, `remove_cut_transition`) and rebuild via `h3_timeline_build_video`.
- **MCP workflow:** Author/bypass/remove via `h3_timeline_edit` (`upsert_bridge`, `remove_bridge`, `upsert_cut_transition`, `remove_cut_transition`); draft via `h3_story_draft` (`kind="bridge"`); plan/render via `h3_plan_video`/`h3_render_video` (`selection.kind="bridges"` or `"all"`); inspect via `h3_timeline_status`; switch takes via `h3_takes_list`/`h3_takes_use`; build via `h3_timeline_build_video`; preflight regen via `h3_timeline_regeneration` + `rebuild_continuity`.
