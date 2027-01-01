---
name: h3-continuity-joins
description: Use when choosing or debugging how H3 Timeline clips connect or overlap — continue/cut/new_scene, seam_warnings, visual memory (cast, scene, scene_tail, framepack, selected, off), cutaways, video layers, Join Bridges, cut transitions, loop_to_start, H3C_ContinuityProtection, H3C_SceneMemoryLoRA, H3C_LearnedContinuity, and H3C_SeamLatentPolish.
---

# Joins, visual memory, cutaways and bridges

Choose each box's join and visual memory per shot; mix continuations, cuts, cutaways, and new scenes.

## The joins

| Join | Box / Timeline fields | What H3 gets |
| --- | --- | --- |
| Continue | `cut: false, new_scene: false` | Last `context_frames` frozen latents + 40 Hz `carry_audio`. `continuation_guide: true` (default) pins last frame (`"auto"` skips moving `ref2va` `>= 3.5`; `false` disables). `<name>_overlap.mp4` crossfades seams. |
| Cut | `cut: true, new_scene: false` | Fresh start in same scene; keeps scene/cast/framepack memory. |
| New scene | `cut: true, new_scene: true` | Fresh scene root; prompt sets new setting/look. |
| Transition | `join: {"kind": "transition", "note": "…"}` | Writer note on continuing box; rendering follows `cut`/`new_scene`. |
| Bridge | `bridges[]` (`before`) | Rendered-cut bridges: `edit` (0s Ref2VA, `delta_frames = 0`), `flf2va` (FLF2VA insert), `insert` (T2VA carry insert). |
| Cut transition / J-L | `cut_transitions[]` (`before`, `cut-transitions-1`) | CPU dissolve/dip/wipe (`0..72`f) & J/L audio (`audio_offset` `-72..72`, `audio_crossfade` `0..72`). 0 duration change, 0 GPU. |
| Loop to start | `loop_to_start: true` on **last** clip | Locks closing frame to Clip 1 frame 0 (rendered > `first` guide > `first` slot). Not for imported/freeze/layered clips. |

- **Continuation rules:** Match pose, scale, speed, lighting; avoid scale jumps or pace flips across `cut: false` (`h3_prompt_fields` lints both; use `cut: true`).
- **Limits & `seam_warnings`:** No continue after off-grid `exact: true` drops, `< context_frames`, or `layers` (use `cut: true`). `trim_out`, split, or tail-patch before `cut: false` emits reversible `seam_warnings` (`Keep as Cut`, `In-Place Replace (0s)`/`Insert Bridge`, `Re-render from clip N+1`; `h3-continuity-editing`).
- **Scene resets:** Track start, `cut: true, new_scene: true`, `plate_changes` (`new_scene: true` + `cut: false` still continues).
- **Seamless loop (`loop_to_start: true`):** Last clip only (`boxes[-1]` or top clip at `max(end)` in `tracks`, no continuing follower); 1-clip loops need Clip 1 First frame + `played_frames >= 2`. `H3C_ContinuityProtection` skips late capstone while stabilizing Clip 1. Editing Clip 1's opening marks loop `outdated` (`stale_loop`). Export trims 1 wrap frame (`1/24` s) unless `trim_out` cut tail (`loop_tail_trimmed`), + 35 ms cyclic audio crossfade (`status.loop`).

## Cutaways and multi-angle coverage

1. **Video `tracks` + `overlap_switches` (`requires: ["timeline-tracks-1"]`):** `tracks: [{id, name, type: "video"|"audio"|"text"}]`; clips set `track` + non-overlapping `start >= 0`. `Continue` needs abutting same-track predecessor. `overlap_switches: [{id, from, to, at, fade, sound}]` crossfades (`fade: 0..12`, `sound: "screen"|from|to`).
2. **Clip `layers` + `switch` (`requires: ["video-layers-1"]`):** <=3 extra takes in `box.layers[]` (`{id, seed, prompt, first, last, previews, memory: "off"|"scene"|"selected", memories, dialogue}`) + `switch: {cuts: [{at, to}], fade: 0..12, sound: "screen"|id, align?: {id: {x, y, scale}}}`. Render via `render_layer`; all layers in `cuts`, follower `cut: true`.

## Long chains, Protection, Scene LoRA & Colab `.safetensors`

- **`H3C_ContinuityProtection`:** Wire `MODEL`+`latent`+`segment` -> `model` (guider), `latent` (sampler), **`segment` (`H3C_SaveSegment`)**. Defaults: `enabled: true`, `strength: 0.70`, `mode: "full"` (24-ch mean/std + `flat_mask` 3×3/5×5 HF clamp vs 8×8 RGB root), `feature_guard: 0.55` (`double_block` HF damping), `tail_noise_aug: 0.0`. Modes: `"wavelet_ot"` (Haar `LL2` `[p10..p85]` RGB OT + vignette + `HH1` damper), `"photometric"`, `"contrast_only"`. `anchor_bank.py` re-anchors `A->B->A`, bridges, layers, patches. Disable `context_noise`; `on_context_windows: "auto"` handles `H3C_ContextWindows`/`MiniMaxH3ContextWindows` (1-window strips handler; multi-window runs windowed `x0`+ref+hooks; `strength: 0` uncarried `cut_memory` passes through; `"error"` raises `ValueError`). Cached in `H3C_DiskCache`; roots, disabled, `plate_changes`, `audio_patch`, Flatten pass through.
- **`H3C_SceneMemoryLoRA`:** Wire `MODEL`+`segment` -> `model`. Online TTT FP32 LoRA: `r` (`2..16`, default `4`, `strength: 0.85`), `blocks: "24-44"`, `targets: "attn"|"attn_mlp"|"qkv_only"`, `steps: 6` AdamW (`lr: 0.002`, `spatial_crop: 24`), cached in `<seq_folder>/scene_anchors/` (`lora_path` loads `.safetensors`). Auto-switches on returns (`0` tokens, `O(1)` VRAM); roots pass through.
- **`H3C_LearnedContinuity` & `H3C_SeamLatentPolish`:** `H3C_LearnedContinuity` wraps `vae` (`CalibratedVAEWrapper`, `h3_vae_roundtrip_calibrator_v1.safetensors`, `calibrator_blend: 1.0`) and patches `model` (`h3_seam_continuity_lora_v1.safetensors`, `seam_lora_strength: 0.65`, `seam_scoped: true` skips Clip 1). Post-sampler `H3C_SeamLatentPolish` restores active `soft_prefix` anchors pre-stage (logging measured `carryErr`/`preRestoreDrift`), then runs `h3_seam_transition_adapter_v1.safetensors` (`0.60`) + 5-token deflicker (`0.35`) + 40 Hz audio stabilizer (`0.50`), keeping `:ctx_tok`, audio ticks, `carryErr = 0.0`.
- **Legacy `H3C_Continue` soft-prefix (`soft_prefix_sigma > 0`):** Wire `H3C_Continue.model` -> sampler/guider (or downstream `H3C_ContinuityProtection`, which replaces the wrapper) for lightweight `OUTER_SAMPLE` sampler-exit restoration so `VAEDecode` and saved latents match (`carryErr = 0.0`); `soft_prefix_sigma == 0.0` or segment 1 passes `model` through untouched. Without sampler-exit or `H3C_SeamLatentPolish` restoration before `VAEDecode`, `H3C_SaveSegment` falls back to save-only restoration and warns in `notes` if `drift > 1e-3`.
- **Chain settings & Halo decode:** `h3_timeline_edit` (`set_chain_settings`): `engine` (`"h3"|"magi2"`; Magi-2 clips continue from frames, and take no references, memory, bridges, layers or patches yet), `continuation_guide` (`true|"auto"|false`), `context_noise`, `audio_continuation` (`"freeze"|"guide"`), `audio_feather`, `vae_calibrator_strength` (`0..1`, encode-only on `H3C_Timeline`), `video_slices`, `H3C_ContinuationModel` (`stg_scale`/`stg_mode` `"context_contrast"|"temporal_skip"|"hybrid"`, `stg_blocks="28"`, `[0.10, 0.38]`, `freenoise_window`). `H3C_ContextAVDecode`/`H3C_ExportContinuousLatent` handle Halo AV (decode ignores `vae_calibrator_strength`); wire 1st-pass decode to `H3C_SaveSegment.guide_frames` on 2-pass graphs.

## Visual memory

Each remembered moment is a 5f native latent (`<Video N>`) on a 17f boundary. Sources render first; re-rendering/switching takes marks dependents outdated.

| `memory` | What H3 sees | Best used when |
| --- | --- | --- |
| `cast` | Scheduled entities' looks + place (<=3 slots via `bible`; `h3-continuity-story`) | **Default with `bible`** |
| `scene` | Scene root / frustum-matched angle + pre-cut moment (default w/o `bible`) | In-scene, stable blocking |
| `scene_tail` | 5f near previous clip's end (skips frame 0) | **Posture/blocking shift** |
| `framepack` | O(1) 3-tier pyramid: `1x` Phase-0 root + top-K `H/2 x W/2` landmarks + `1x` tail | **10–50+ clip scenes** |
| `selected` | Up to 3 explicit `memories: [{box, frame, label}]` | Callbacks to earlier prop/place |
| `off` | Nothing (raw JSON default when omitted) | New scenes / no-recall continues |

- **Same-scene cut replay (`scene`/`selected`/`cast`):** Silent cuts pass up to 22f (7 tokens) trailing frames. `scene_tail`/`framepack` skip replay, `new_scene: true` skips old scenes, speaking cuts use 5f for lip-sync.

## Join Bridges & splitting

Bridges live in `timeline.bridges[]` (`before: <after_box_id>` on abutting `cut: true` seam) -> `manifest["bridges"]` (`bridge@<box_id>`).

| `mode` | Delta | Engine & anchors | Lengths (24 fps) | Best used when |
| --- | --- | --- | --- | --- |
| `edit` *(0s Replace)* | `0`f | Ref2VA (`MiniMaxH3ReferenceToVideo`) two `5f` refs (`<Video 1>` `A[V_A-left-1]`, `<Video 2>` `B[right]`). `17k+12` + `>=5f`/side: **zero-VAE `noise_mask=0` `5f` carry (no `AddGuide`, `5+N+5=17k+5`, `context_frames=5`)**. Else `MiniMaxH3AddGuide` (`trim_start_frames=1`). | `left,right >= 1`, sum `10..120`; `17k+12` **`12,29,46,63,80,97,114`** (default `14/15=29f`; `46f` sweeps) | Locked audio, beat cuts, mismatched scenes, `ref2va`, 0 drift |
| `flf2va` *(FLF2VA)* | `+frames` | FLF2VA (`MiniMaxH3ImageToVideo`) on Pass-1 endpoints + 1f/end trim (`A[V_A-1]`->`B[0]`) | `10..120`; `17k+3` **`20,37,54,71,88`** (default `37f`) | Adding time across mismatched, imported, trimmed, patched, or layered clips (`V>=1`) |
| `insert` *(Carry)* | `+frames` | Pure `t2va` latent carry from `A` + freeze of `B` | **`12,29,46`** (default `29f`) | Matching-scene latent blends (`V>=5`, no locked audio) |

- **Flags & sync:** Require `"join-bridges-1"` for `flf2va`/`edit`, `camera`, `seam_mode`, `audio_mode`, or `bypass: true` (omitted on legacy `insert`). Legacy `mode: "replace"` stays disabled (`replacement.UNAVAILABLE`). `edit` `17k+12` keeps `ref2va` sharpness (`5f` carry); `flf2va` `17k+3` trims 1f/end (`G=N+2=17k+5`), preserving 24/48/72 fps sync.
- **Camera, `seam_mode`, CFG=1:** Optional `camera` (`movement`/`direction`/`movement_id`/`variant_id`, `speed?`, `amplitude?`, `secondary_*` — max 2 axes, 30 moves, 12 recipes; rejects clashes/orphan `secondary_direction`) or non-`"auto"` `seam_mode` (`"auto"|"motion_blur"|"rack_focus"|"foreground_pass"`, `flf2va`/`edit`) compiles headers (`<Video 1>`/`<Video 2>` or FL2VA Picture 1/2) even on `prompt: ""`, passing both moves to `h3_story_draft(kind="bridge")`. Zero `lint_screen_fx`; omit `<Video 1>`/`<Video 2>` and `@mentions`.
- **Audio (`audio_mode` on `edit`):** `"keep_original"` (default) pins via `latents.pin_target_audio` (`pin_target_audio` > locked `in_full_video` > spliced A/B on overlapping `on_screen`/`unknown` dialogue), 20 ms crossfade (`0` `lock_conflicts`, `dialogue_warnings`). `"regenerate"` uses 1f-trimmed bridge audio.
- **Bounds & `bypass`:** `edit` needs `V_A - left >= 1`, `V_B - right >= 1` (`>= 2` if `B` loops); adjacent `edit` bridges need `V_B - right_1 - left_2 >= 1` (`>= 2` if looped). `bypass: true` reverts playback while keeping takes (`all` skips; `bridges` renders).
- **Splitting:** **Split before Shot N** splits `[Shot N]` into unrendered `cut: true` boxes (`h3-continuity-editing`).
- **Cut transitions & J/L (`cut_transitions[]`, `requires: ["cut-transitions-1"]`):** Outside `Box` (no `layout_key`/GPU re-render). Keyed by `before` on abutting `cut: true` seams: `{before, type: "none"|"cross_dissolve"|"dip_to_black"|"dip_to_white"|"wipe", frames: 0..72, direction?: "left"|"right"|"up"|"down", audio_offset: -72..72, audio_crossfade: 0..72, bypass?: bool}`. Visual transitions use trim handles or blend edges (`delta_frames = 0`); J/L audio binds to real handles (±3 ms de-click fallback). Conflicts with active Join Bridges (bypass either); audio-only (`type: "none"`) works on plain cuts.
- **MCP:** `h3_timeline_edit` (`upsert_bridge`, `remove_bridge`, `upsert_cut_transition`, `remove_cut_transition`), `h3_story_draft` (`kind="bridge"`), `h3_plan_video`/`h3_render_video` (`bridges`/`all`), `h3_timeline_status`, `h3_continuity_identity_matrix`, `h3_takes_list`/`h3_takes_use`, `h3_timeline_build_video`, `h3_timeline_regeneration` + `rebuild_continuity`.
