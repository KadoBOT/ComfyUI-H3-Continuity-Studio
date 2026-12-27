---
name: h3-continuity-joins
description: Use when choosing or debugging how H3 Timeline clips connect or overlap — continue vs cut vs new_scene, seam_warnings, brightness drift, visual memory (cast, scene, scene_tail, framepack, selected, off), multi-track cutaways, video layers, unified Join Bridges (insert, flf2va, zero-time edit with camera, seam_mode, audio_mode, bypass, AI Draft Bridge), Shot splitting, loop_to_start, H3C_ContinuityProtection, H3C_SceneMemoryLoRA, H3C_LearnedContinuity, and H3C_SeamLatentPolish.
---

# Joins, visual memory, cutaways and bridges

Choose each box's join and visual memory for what that shot needs. A film mixes continuations, cuts, cutaways, and new scenes rather than forcing one mode everywhere.

## The joins

| Join | Box / Timeline fields | What H3 gets |
| --- | --- | --- |
| Continue | `cut: false, new_scene: false` | Last `context_frames` frozen video latents + 40 Hz tick-aligned `carry_audio`. `continuation_guide: true` (default) pins previous last frame at frame 0 to stop contrast flash (`"auto"` skips moving `ref2va` exits `>= 3.5`; `false` disables). `<name>_overlap.mp4` crossfades seams and keeps interpolated midpoints. |
| Cut | `cut: true, new_scene: false` | Fresh start in the same scene; keeps scene/cast/framepack visual memory. |
| New scene | `cut: true, new_scene: true` | Fresh scene root for scene memory; prompt defines the new setting/look. |
| Transition | `join: {"kind": "transition", "note": "…"}` on continuing box | Writer guidance for an in-scene motivated transition; rendering still follows `cut`/`new_scene`. |
| Bridge | Top-level `bridges[]` keyed by `before` | Unified Join Bridges on a cut between rendered boxes: `edit` (zero-time in-place Ref2VA two-clip replace, `delta_frames = 0`), `flf2va` (FLF2VA insert), or `insert` (T2VA latent-carry insert). |
| Cut transition / J-L split | Top-level `cut_transitions[]` keyed by `before` (`requires: ["cut-transitions-1"]`) | Deterministic CPU-only visual transition (`cross_dissolve`, `dip_to_black`, `dip_to_white`, directional `wipe`, `0..72` frames) and/or J/L audio split edit (`audio_offset` `-72..72`, `audio_crossfade` `0..72`). Zero duration change, zero GPU re-renders. |
| Loop to start | `loop_to_start: true` on **last** clip only (omitted when `false`) | Locks closing frame to Clip 1's opening frame (rendered frame 0 > `first` guide > `first` slot). Disallowed on imported, freeze, or multi-layer last clips. |

- **Continuation rules:** Match the rendered ending's pose, framing scale, speed, and lighting. Keep motion moving instead of braking to a hold, and never jump framing scale or flip pace across `cut: false` (`h3_prompt_fields` lints both; use `cut: true`).
- **Limits & soft `seam_warnings`:** Cannot continue after a clip that drops frames (`exact: true` off-grid), plays `< context_frames`, or uses `layers` (set `cut: true`). Trimming `trim_out`, splitting, or tail-patching before `cut: false` preserves the follower and emits reversible `seam_warnings` (`Keep as Cut`, `In-Place Replace (0s)` / `Insert Bridge`, or `Re-render from clip N+1`; see `h3-continuity-editing`).
- **Scene resets:** Track start, `cut: true, new_scene: true`, and `plate_changes` boxes (`new_scene: true` with `cut: false` still continues).
- **Seamless loop (`loop_to_start: true`):** Final clip only (`boxes[-1]`, or in `tracks` mode highest-priority clip at `max(end)` with no continuing follower); 1-clip loops need an authored Clip 1 First frame and `played_frames >= 2`. `H3C_ContinuityProtection` suppresses its late capstone while keeping Clip 1 stabilization. Editing Clip 1's opening marks the loop `outdated` (`stale_loop`). Complete export trims 1 duplicate wrap frame (`1/24` s) unless `trim_out` cut the tail (`loop_tail_trimmed`), with a 35 ms cyclic audio crossfade (`status.loop`).

## Cutaways and multi-angle coverage

1. **Video `tracks` + `overlap_switches` (`requires: ["timeline-tracks-1"]`):**
   - `tracks: [{id, name, type: "video"|"audio"|"text"}]`; clips set `track` and non-overlapping integer `start >= 0`. `Continue` requires an abutting same-track predecessor.
   - `overlap_switches: [{id, from, to, at, fade, sound}]` crossfades (`fade: 0..12`, `sound: "screen"|from|to`) across overlapping video tracks for B-roll/cutaways over an unbroken performance.
2. **Clip `layers` + `switch` (`requires: ["video-layers-1"]`):**
   - Up to 3 extra takes in `box.layers[]` (`{id, seed, prompt, first, last, previews, memory: "off"|"scene"|"selected", memories, dialogue}`) plus `switch: {cuts: [{at, to}], fade: 0..12, sound: "screen"|id, align?: {id: {x, y, scale}}}`. Render via `render_layer`. Every layer must appear in `cuts`, and the following box must be `cut: true`.

## Long chains, Protection, Scene LoRA & Colab `.safetensors`

- **`H3C_ContinuityProtection` (sampler protection + Location Anchor Bank):** Wire `MODEL` + `latent` + `segment` -> `H3C_ContinuityProtection` -> `model` to guider, `latent` to sampler, **returned `segment` to `H3C_SaveSegment`**.
  - Defaults: `enabled: true`, `strength: 0.70`, `mode: "full"` (24-ch mean/std + `flat_mask` 3×3/5×5 HF clamp vs zero-VAE 8×8 RGB framing-matched root), `feature_guard: 0.55` (Veda-safe mid-late `double_block` prefix HF damping), `tail_noise_aug: 0.0`. Switch `mode` to `"wavelet_ot"` (2-level Haar `LL2` `[p10..p85]` 3D RGB Sliced-Wasserstein OT + corner vignette equalizer + `HH1` crackle damper), `"photometric"` (3D RGB highlight/shadow subspace), or `"contrast_only"`. Multi-scene Location Anchor Bank (`anchor_bank.py`) automatically re-anchors `Scene A -> Scene B -> Scene A` returns, bridges, layers, and visual patches; fresh roots, `audio_patch`, and Flatten pass through. Disable old `context_noise`; incompatible with `H3C_ContextWindows`.
- **`H3C_SceneMemoryLoRA` (online TTT scene LoRA bank):** Wire `MODEL` + `segment` -> `H3C_SceneMemoryLoRA` -> `model`. Adapts a rank-`r` (`2..16`, default `4`, `strength: 0.85`) FP32 sidecar LoRA on `blocks` (`"24-44"`, `targets: "attn"|"attn_mlp"|"qkv_only"`) in `steps: 6` Rectified-Flow AdamW steps (`lr: 0.002`, `spatial_crop: 24`), cached at `<seq_folder>/scene_anchors/scene_<root>_<stamp>_r<rank>.safetensors` (`lora_path` loads external `.safetensors`). Auto-switches across `Scene A -> Scene B -> Scene A` (`0` extra tokens, `O(1)` VRAM); passes through on Clip 1/unrendered roots.
- **`H3C_LearnedContinuity` & `H3C_SeamLatentPolish` (Colab-trained `.safetensors`):** `H3C_LearnedContinuity` wraps Video `vae` in `CalibratedVAEWrapper` (`h3_vae_roundtrip_calibrator_v1.safetensors`, `calibrator_blend: 1.0`) and patches `model` with `h3_seam_continuity_lora_v1.safetensors` (`seam_lora_strength: 0.65`, `seam_scoped: true` so Clip 1 stays untouched). Place `H3C_SeamLatentPolish` after the sampler (`h3_seam_transition_adapter_v1.safetensors` at `0.60` + 5-token phase/RTS deflicker at `0.35` + 40 Hz BigVGAN audio drift stabilizer at `0.50`, preserving `:ctx_tok`, carried audio ticks, and protection receipts with `carryErr = 0.0`).
- **Chain settings & Halo decoding:** Edit via `h3_timeline_edit` (`set_chain_settings`): `"continuation_guide": true|"auto"|false`, `"context_noise"`, `"audio_continuation": "freeze"|"guide"` (`cond_audio` for `@audio*`/voices), `"audio_feather"`, `"video_slices"`, `H3C_ContinuationModel` (`stg_scale`/`stg_mode` `"context_contrast"|"temporal_skip"|"hybrid"` on `stg_blocks="28"`, `[0.10, 0.38]` + `freenoise_window`). Use `H3C_ContextAVDecode` and `H3C_ExportContinuousLatent` for Halo AV decode/export; wire 24 fps 1st-pass decode to `H3C_SaveSegment.guide_frames` on 2-pass graphs.

## Visual memory

Each remembered moment is a 5-frame native latent (`<Video N>`) on a 17-frame boundary inside played footage. Sources must be rendered first; re-rendering/switching takes marks dependents outdated.

| `memory` | What H3 sees | Best used when |
| --- | --- | --- |
| `cast` | Scheduled entities' current looks + place (up to 3 slots via `bible`; see `h3-continuity-story`) | **Default whenever a `bible` exists** |
| `scene` | Scene root / frustum-matched angle + moment before cut (default without `bible`) | In-scene shots with stable blocking |
| `scene_tail` | 5 frames near previous clip's end (skips frame 0) | **In-scene cuts after posture/blocking shifted** |
| `framepack` | O(1) 3-tier pyramid: `1x` Phase-0 root + top-K `H/2 x W/2` landmarks + `1x` tail horizon | **10–50+ clip multi-angle scenes without token blowup** |
| `selected` | Up to 3 explicit `memories: [{box, frame, label}]` | Callbacks to an earlier prop/place |
| `off` | Nothing (raw JSON default when omitted) | Unrelated new scenes or no-recall continuations |

- **Same-scene cut replay (`scene`/`selected`/`cast`):** When neither side speaks, H3 supplies up to 22f (7 tokens) of the predecessor's trailing played frames. `scene_tail` and `framepack` skip whole replay, `new_scene: true` skips old scenes, and speaking cuts fall back to 5f to protect lip-sync.

## Join Bridges & splitting

Active modes live in `timeline.bridges[]` (keyed by `before: <after_box_id>` on a `cut: true` seam with an abutting same-track predecessor) and save into `manifest["bridges"]` (`bridge@<box_id>`).

| `mode` | Delta | Engine & anchors | Lengths (24 fps) | Best used when |
| --- | --- | --- | --- | --- |
| `edit` *(In-Place Replace 0s)* | `0` frames | Ref2VA two `5f` surviving refs (`<Video 1>`, `<Video 2>`). On `17k+12` with `>=5f`/side: **zero-VAE `5f` prefix/suffix carry (`context_frames=5`)**; off-grid/`<5f` uses `MiniMaxH3AddGuide`. | `left,right >= 1`, sum `10..120`; `17k+12` presets **`12,29,46,63,80,97,114`** (default `29f`) | Locked audio, beat-synced cuts, mismatched scenes, 0 drift |
| `flf2va` *(FLF2VA Insert)* | `+frames` | FLF2VA on Pass-1 endpoints + 1f/end trim (`A[V_A-1]` -> `B[0]`) | `10..120`; `17k+3` presets **`20,37,54,71,88`** (default `37f`) | Adding time across mismatched, imported, trimmed, patched, or layered clips (`V>=1`) |
| `insert` *(Latent Insert)* | `+frames` | Pure `t2va` latent carry from `A` + freeze of `B` | **`12,29,46`** (default `29f`) | Matching-scene latent blends (`V>=5`, no locked audio) |

- **Feature flag & compatibility:** Require `"join-bridges-1"` for `flf2va`/`edit`, `camera`, `seam_mode`, `audio_mode`, or `bypass: true` (omitted on legacy `insert`). Legacy `mode: "replace"` stays disabled (`replacement.UNAVAILABLE`); migrate to `edit` or remove. `edit` `17k+12` keeps native `ref2va` sharpness (`5f` carry, `context_frames=5`); `flf2va` `17k+3` trims 1f/end (`G=N+2=17k+5`), preserving 24/48/72 fps A/V sync.
- **Camera, 2-axis combos, `seam_mode`, CFG=1 safety:** Optional `camera` (`{movement_id?, variant_id?, movement, direction?, speed?: ""|"slow"|"normal"|"fast", amplitude?: ""|"small"|"normal"|"large", secondary_movement_id?, secondary_variant_id?, secondary_movement?, secondary_direction?}` — max 2 axes across 30 physical-axis moves & 12 recipes; rejects axis/rig/static clashes & orphan `secondary_direction`) or non-`"auto"` `seam_mode` (`"auto"|"motion_blur"|"rack_focus"|"foreground_pass"`, `flf2va`/`edit` only) auto-compiles mode headers (`<Video 1>`/`<Video 2>` for `edit`, FL2VA Picture 1/2 for `flf2va`) even with `prompt: ""` and forwards both moves to `h3_story_draft(kind="bridge")`. Zero `lint_screen_fx` tokens; author prose omits `<Video 1>`/`<Video 2>` and `@mentions`.
- **Audio & locks (`audio_mode` on `edit`):** `"keep_original"` (default) pins audio via `latents.pin_target_audio` (`pin_target_audio` lane > locked `in_full_video` > spliced A/B only when `on_screen`/`unknown` dialogue overlaps) with a 20 ms export crossfade (`0` `lock_conflicts`; overlapping dialogue cues emit `dialogue_warnings`). `"regenerate"` uses bridge audio trimmed 1f.
- **Bounds & `bypass`:** `edit` requires `V_A - left >= 1` and `V_B - right >= 1` (`>= 2` if `B` is last with `loop_to_start`); adjacent `edit` bridges on `B` require `V_B - right_1 - left_2 >= 1` (`>= 2` if looped). `bypass: true` reverts playback to the cut while keeping takes (`kind: "all"` skips bypassed; `kind: "bridges"` still renders them).
- **Splitting:** **Split before Shot N** splits timed `[Shot N]` into unrendered `cut: true` boxes (see `h3-continuity-editing` for razor splits/trims/patches).
- **Cut transitions & J/L split edits (`cut_transitions[]`, `requires: ["cut-transitions-1"]`):** Stored outside `Box` (never changes clip `layout_key` or triggers GPU re-renders). Keyed by `before: <after_box_id>` on a `cut: true` seam with an abutting same-track predecessor: `{before, type: "none"|"cross_dissolve"|"dip_to_black"|"dip_to_white"|"wipe", frames: 0..72, direction?: "left"|"right"|"up"|"down", audio_offset: -72..72, audio_crossfade: 0..72, bypass?: bool}`. Consumes trim handles first or blends surviving edge frames while preserving exact total duration (`delta_frames = 0`). Active visual cut transitions conflict with active (non-bypassed) AI Join Bridges on the same cut—bypass either to A/B compare; audio-only J/L edits (`type: "none"`) work on plain cuts. Author via `h3_timeline_edit` (`upsert_cut_transition`, `remove_cut_transition`) and rebuild via `h3_timeline_build_video`.
- **MCP workflow:** Author/bypass/remove via `h3_timeline_edit` (`upsert_bridge`, `remove_bridge`, `upsert_cut_transition`, `remove_cut_transition`); draft via `h3_story_draft` (`kind="bridge"`); plan/render via `h3_plan_video`/`h3_render_video` (`selection.kind="bridges"` or `"all"`); inspect via `h3_timeline_status`; switch takes via `h3_takes_list`/`h3_takes_use`; build via `h3_timeline_build_video`; preflight regen via `h3_timeline_regeneration` + `rebuild_continuity`.
