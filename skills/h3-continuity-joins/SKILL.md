---
name: h3-continuity-joins
description: Use when choosing or debugging how H3 Timeline clips connect or overlap — continue vs cut vs new_scene, seam_warnings, brightness drift, visual memory (cast, scene, scene_tail, framepack, selected, off), multi-track cutaways, video layers, unified Join Bridges (insert, flf2va, zero-time edit with camera, seam_mode, audio_mode, bypass), cut transitions, Shot splitting, loop_to_start, H3C_ContinuityProtection, H3C_SceneMemoryLoRA, H3C_LearnedContinuity, and H3C_SeamLatentPolish.
---

# Joins, visual memory, cutaways and bridges

Choose each box's join and visual memory per shot; mix continuations, cuts, cutaways, and new scenes.

## The joins

| Join | Box / Timeline fields | What H3 gets |
| --- | --- | --- |
| Continue | `cut: false, new_scene: false` | Last `context_frames` frozen video latents + 40 Hz `carry_audio`. `continuation_guide: true` (default) pins previous last frame at frame 0 (`"auto"` skips moving `ref2va` exits `>= 3.5`; `false` disables). `<name>_overlap.mp4` crossfades seams, keeping interpolated midpoints. |
| Cut | `cut: true, new_scene: false` | Fresh start in same scene; keeps scene/cast/framepack visual memory. |
| New scene | `cut: true, new_scene: true` | Fresh scene root; prompt defines the new setting/look. |
| Transition | `join: {"kind": "transition", "note": "…"}` on continuing box | Writer note for in-scene transition; rendering follows `cut`/`new_scene`. |
| Bridge | Top-level `bridges[]` keyed by `before` | Unified Join Bridges on rendered cuts: `edit` (zero-time Ref2VA replace, `delta_frames = 0`), `flf2va` (FLF2VA insert), `insert` (T2VA latent-carry insert). |
| Cut transition / J-L | Top-level `cut_transitions[]` keyed by `before` (`requires: ["cut-transitions-1"]`) | CPU-only visual transition (`cross_dissolve`, `dip_to_black`, `dip_to_white`, directional `wipe`, `0..72`f) and/or J/L audio split (`audio_offset` `-72..72`, `audio_crossfade` `0..72`). Zero duration change, zero GPU re-renders. |
| Loop to start | `loop_to_start: true` on **last** clip only (omitted when `false`) | Locks closing frame to Clip 1 frame 0 (rendered > `first` guide > `first` slot). Disallowed on imported, freeze, or multi-layer last clips. |

- **Continuation rules:** Match pose, framing scale, speed, lighting; avoid scale jumps or pace flips across `cut: false` (`h3_prompt_fields` lints both; use `cut: true`).
- **Limits & `seam_warnings`:** Cannot continue after off-grid `exact: true` drops, `< context_frames`, or `layers` (use `cut: true`). Trimming `trim_out`, splitting, or tail-patching before `cut: false` emits reversible `seam_warnings` (`Keep as Cut`, `In-Place Replace (0s)`/`Insert Bridge`, `Re-render from clip N+1`; see `h3-continuity-editing`).
- **Scene resets:** Track start, `cut: true, new_scene: true`, `plate_changes` (`new_scene: true` + `cut: false` still continues).
- **Seamless loop (`loop_to_start: true`):** Final clip only (`boxes[-1]`, or top-priority clip at `max(end)` in `tracks` with no continuing follower); 1-clip loops need authored Clip 1 First frame and `played_frames >= 2`. `H3C_ContinuityProtection` skips its late capstone while stabilizing Clip 1. Editing Clip 1's opening marks loop `outdated` (`stale_loop`). Export trims 1 wrap frame (`1/24` s) unless `trim_out` cut tail (`loop_tail_trimmed`), with 35 ms cyclic audio crossfade (`status.loop`).

## Cutaways and multi-angle coverage

1. **Video `tracks` + `overlap_switches` (`requires: ["timeline-tracks-1"]`):** `tracks: [{id, name, type: "video"|"audio"|"text"}]`; clips set `track` and non-overlapping integer `start >= 0`. `Continue` needs an abutting same-track predecessor. `overlap_switches: [{id, from, to, at, fade, sound}]` crossfades (`fade: 0..12`, `sound: "screen"|from|to`) across overlapping video tracks for B-roll/cutaways.
2. **Clip `layers` + `switch` (`requires: ["video-layers-1"]`):** Up to 3 extra takes in `box.layers[]` (`{id, seed, prompt, first, last, previews, memory: "off"|"scene"|"selected", memories, dialogue}`) + `switch: {cuts: [{at, to}], fade: 0..12, sound: "screen"|id, align?: {id: {x, y, scale}}}`. Render via `render_layer`; every layer must appear in `cuts`, follower must be `cut: true`.

## Long chains, Protection, Scene LoRA & Colab `.safetensors`

- **`H3C_ContinuityProtection` (sampler protection + Anchor Bank):** Wire `MODEL`+`latent`+`segment` -> `H3C_ContinuityProtection` -> `model` to guider, `latent` to sampler, **returned `segment` to `H3C_SaveSegment`**. Defaults: `enabled: true`, `strength: 0.70`, `mode: "full"` (24-ch mean/std + `flat_mask` 3×3/5×5 HF clamp vs zero-VAE 8×8 RGB root), `feature_guard: 0.55` (mid-late `double_block` prefix HF damping), `tail_noise_aug: 0.0`. Other modes: `"wavelet_ot"` (Haar `LL2` `[p10..p85]` 3D RGB OT + vignette + `HH1` damper), `"photometric"`, `"contrast_only"`. `anchor_bank.py` re-anchors `Scene A -> B -> A` returns, bridges, layers, and visual patches. Disable `context_noise`; `on_context_windows: "auto"` coordinates with `H3C_ContextWindows`/`MiniMaxH3ContextWindows` (single-window strips handlers; multi-window continuing/ending/masked clips use windowed protection; uncarried `cut_memory` passes through; `"error"` raises `ValueError`). Caches in `H3C_DiskCache` (protection + root stamp); roots, disabled, `plate_changes`, `audio_patch`, and Flatten pass through.
- **`H3C_SceneMemoryLoRA` (online TTT scene LoRA):** Wire `MODEL` + `segment` -> `H3C_SceneMemoryLoRA` -> `model`. Adapts rank-`r` (`2..16`, default `4`, `strength: 0.85`) FP32 LoRA on `blocks` (`"24-44"`, `targets: "attn"|"attn_mlp"|"qkv_only"`) in `steps: 6` AdamW steps (`lr: 0.002`, `spatial_crop: 24`), cached in `<seq_folder>/scene_anchors/` (`lora_path` loads `.safetensors`). Auto-switches on returning scenes (`0` tokens, `O(1)` VRAM); roots pass through.
- **`H3C_LearnedContinuity` & `H3C_SeamLatentPolish`:** `H3C_LearnedContinuity` wraps `vae` in `CalibratedVAEWrapper` (`h3_vae_roundtrip_calibrator_v1.safetensors`, `calibrator_blend: 1.0`) and patches `model` with `h3_seam_continuity_lora_v1.safetensors` (`seam_lora_strength: 0.65`, `seam_scoped: true` skips Clip 1). Place `H3C_SeamLatentPolish` post-sampler (`h3_seam_transition_adapter_v1.safetensors` `0.60` + 5-token deflicker `0.35` + 40 Hz audio stabilizer `0.50`, preserving `:ctx_tok`, audio ticks, `carryErr = 0.0`).
- **Chain settings & Halo decode:** Edit via `h3_timeline_edit` (`set_chain_settings`): `continuation_guide` (`true|"auto"|false`), `context_noise`, `audio_continuation` (`"freeze"|"guide"`), `audio_feather`, `vae_calibrator_strength` (`0..1`), `video_slices`, `H3C_ContinuationModel` (`stg_scale`/`stg_mode` `"context_contrast"|"temporal_skip"|"hybrid"`, `stg_blocks="28"`, `[0.10, 0.38]` + `freenoise_window`). Use `H3C_ContextAVDecode`/`H3C_ExportContinuousLatent` for Halo AV; wire 1st-pass decode to `H3C_SaveSegment.guide_frames` on 2-pass graphs.

## Visual memory

Each remembered moment is a 5-frame native latent (`<Video N>`) on a 17-frame boundary inside played footage. Sources must render first; re-rendering/switching takes marks dependents outdated.

| `memory` | What H3 sees | Best used when |
| --- | --- | --- |
| `cast` | Scheduled entities' current looks + place (up to 3 slots via `bible`; see `h3-continuity-story`) | **Default whenever a `bible` exists** |
| `scene` | Scene root / frustum-matched angle + moment before cut (default without `bible`) | In-scene shots with stable blocking |
| `scene_tail` | 5 frames near previous clip's end (skips frame 0) | **In-scene cuts after posture/blocking shifted** |
| `framepack` | O(1) 3-tier pyramid: `1x` Phase-0 root + top-K `H/2 x W/2` landmarks + `1x` tail horizon | **10–50+ clip multi-angle scenes without token blowup** |
| `selected` | Up to 3 explicit `memories: [{box, frame, label}]` | Callbacks to an earlier prop/place |
| `off` | Nothing (raw JSON default when omitted) | Unrelated new scenes or no-recall continuations |

- **Same-scene cut replay (`scene`/`selected`/`cast`):** Silent cuts pass up to 22f (7 tokens) of trailing played frames. `scene_tail`/`framepack` skip whole replay, `new_scene: true` skips old scenes, and speaking cuts use 5f for lip-sync.

## Join Bridges & splitting

Active bridges live in `timeline.bridges[]` (keyed by `before: <after_box_id>` on a `cut: true` seam with an abutting same-track predecessor) and save into `manifest["bridges"]` (`bridge@<box_id>`).

| `mode` | Delta | Engine & anchors | Lengths (24 fps) | Best used when |
| --- | --- | --- | --- | --- |
| `edit` *(In-Place Replace 0s)* | `0`f | Ref2VA (`MiniMaxH3ReferenceToVideo`) two `5f` refs (`<Video 1>` ending `A[V_A-left-1]`, `<Video 2>` starting `B[right]`). On `17k+12` spans with `>=5f`/side: **zero-VAE `noise_mask=0` `5f` prefix/suffix carry (no `AddGuide`, `5+N+5=17k+5`, `context_frames=5`)**. Off-grid/`<5f` sides use `MiniMaxH3AddGuide` (`trim_start_frames=1`). | `left,right >= 1`, sum `10..120`; `17k+12` **`12,29,46,63,80,97,114`** (default `14/15=29f`; `46f` sweeps) | Locked audio, beat-synced cuts, mismatched scenes, `ref2va`, 0 drift |
| `flf2va` *(First-to-Last Insert)* | `+frames` | FLF2VA (`MiniMaxH3ImageToVideo`) on Pass-1 endpoints + 1f/end trim (`A[V_A-1]`->`B[0]`) | `10..120`; `17k+3` **`20,37,54,71,88`** (default `37f`) | Adding time across mismatched, imported, trimmed, patched, or layered clips (`V>=1`) |
| `insert` *(Continuation Insert)* | `+frames` | Pure `t2va` latent carry from `A` + freeze of `B` | **`12,29,46`** (default `29f`) | Matching-scene latent blends (`V>=5`, no locked audio) |

- **Flags & compatibility:** Require `"join-bridges-1"` for `flf2va`/`edit`, `camera`, `seam_mode`, `audio_mode`, or `bypass: true` (omitted on legacy `insert`). Legacy `mode: "replace"` stays disabled (`replacement.UNAVAILABLE`). `edit` `17k+12` keeps `ref2va` sharpness (`5f` carry); `flf2va` `17k+3` trims 1f/end (`G=N+2=17k+5`), preserving 24/48/72 fps sync.
- **Camera, combos, `seam_mode`, CFG=1:** Optional `camera` (`{movement_id?, variant_id?, movement, direction?, speed?: ""|"slow"|"normal"|"fast", amplitude?: ""|"small"|"normal"|"large", secondary_movement_id?, secondary_variant_id?, secondary_movement?, secondary_direction?}` — max 2 axes, 30 moves, 12 recipes; rejects clashes/orphan `secondary_direction`) or non-`"auto"` `seam_mode` (`"auto"|"motion_blur"|"rack_focus"|"foreground_pass"`, `flf2va`/`edit`) compiles headers (`<Video 1>`/`<Video 2>` or FL2VA Picture 1/2) even on `prompt: ""` and passes both moves to `h3_story_draft(kind="bridge")`. Zero `lint_screen_fx` tokens; omit `<Video 1>`/`<Video 2>` and `@mentions`.
- **Audio (`audio_mode` on `edit`):** `"keep_original"` (default) pins audio via `latents.pin_target_audio` (`pin_target_audio` > locked `in_full_video` > spliced A/B on overlapping `on_screen`/`unknown` dialogue) with 20 ms crossfade (`0` `lock_conflicts`; emits `dialogue_warnings`). `"regenerate"` uses 1f-trimmed bridge audio.
- **Bounds & `bypass`:** `edit` needs `V_A - left >= 1` and `V_B - right >= 1` (`>= 2` if `B` is last with `loop_to_start`); adjacent `edit` bridges need `V_B - right_1 - left_2 >= 1` (`>= 2` if looped). `bypass: true` reverts playback while keeping takes (`all` skips bypassed; `bridges` renders them).
- **Splitting:** **Split before Shot N** splits timed `[Shot N]` into unrendered `cut: true` boxes (see `h3-continuity-editing` for razor splits/trims/patches).
- **Cut transitions & J/L (`cut_transitions[]`, `requires: ["cut-transitions-1"]`):** Outside `Box` (no `layout_key`/GPU re-render). Keyed by `before: <after_box_id>` on abutting `cut: true` seams: `{before, type: "none"|"cross_dissolve"|"dip_to_black"|"dip_to_white"|"wipe", frames: 0..72, direction?: "left"|"right"|"up"|"down", audio_offset: -72..72, audio_crossfade: 0..72, bypass?: bool}`. Visual transitions use trim handles first or blend edge frames (`delta_frames = 0`); J/L audio shifts and crossfades bound strictly to real handles (with ±3 ms de-click fallback when no handle overlap exists). Visual transitions conflict with active Join Bridges on that cut (bypass either); audio-only J/L (`type: "none"`) works on plain cuts.
- **MCP workflow:** `h3_timeline_edit` (`upsert_bridge`, `remove_bridge`, `upsert_cut_transition`, `remove_cut_transition`), `h3_story_draft` (`kind="bridge"`), `h3_plan_video`/`h3_render_video` (`bridges`/`all`), `h3_timeline_status`, `h3_continuity_identity_matrix` (CUSUM drift + anchor recommender), `h3_takes_list`/`h3_takes_use`, `h3_timeline_build_video`, `h3_timeline_regeneration` + `rebuild_continuity`.
