# Nodes

All **29 registered nodes** appear under the **H3 Continuity** category.

## H3 Timeline

The heart of the pack (`H3C_Timeline`). Draw and edit clips in the Studio; each queued run renders the next clip, bidirectional Generative Extend, bridge, surgical chunk patch, or GPU flatten pass that needs it.

**Generative Extend execution:** When a clip carries a pending `box.generative_extend` spec whose `spec_fingerprint` does not match `generative_extend_done` on the saved take, `H3C_Timeline` builds an extension latent instead of re-rendering the entire clip:

- **Head (`head_precursor`):** Calls `build_head_precursor_latent` with trailing `anchor_context_frames` and builds a prefixless `SegmentPlan` (`context_frames = 0`) with frozen suffix `ending_video` / `ending_audio` anchors from the prior take so H3 synthesizes lead-in frames landing into frame `0`.
- **Tail (`tail_continuation`):** Calls `build_tail_extension_latent` carrying trailing `anchor_context_frames` and 40 Hz audio (`audio_continuation`, `audio_feather`, `halo_ticks`) from the prior take.
- **Full-clip fallback:** If no compatible prior latent exists on disk (missing `.safetensors` latents, mismatched `latent_width` / `latent_height`, missing audio latent, fewer prior frames than `anchor_context_frames`, or mismatched `played_frames`), `H3C_Timeline` falls back to rendering the full clip while preserving any shifted clip coordinates and logs a fallback note. See [Bidirectional Generative Extend](../build/video-editing.md#bidirectional-generative-extend).

| Input | Type | Notes |
| --- | --- | --- |
| `name` | string | Folder under `output/h3_sequences`. |
| `width`, `height` | int | Output size. |
| `context_frames` | 22, 39, 90, 141 | Frames each clip carries from the clip before (0.9 s, 1.6 s, 3.75 s, 5.9 s). |
| `carry_audio` | boolean | Also carry and freeze the matching audio. |
| `ref_image_size` | `match` or `max` *(advanced)* | How connected reference images are sized for H3 (`match` fits the clip resolution; `max` preserves higher source detail). |
| `audio_context_frames` | int *(advanced)* | How many 24 fps frames of audio to carry from the previous clip; `0` matches `context_frames`. |
| `pin_target_audio` | boolean *(advanced)* | Locks the active audio track directly as each clip's soundtrack so H3 preserves your source audio intact and synchronizes video motion to it. |
| `timeline` | string *(hidden behind Studio face)* | Timeline clip sequence data managed automatically by the Studio editor. |
| `clip`, `vae`, `audio_vae` | optional | H3 CLIP, video VAE and audio VAE. `vae` also encodes off-grid/composited bridge edges and GPU Flatten passes; `audio_vae` enables `@audio` references, raw audio decode on Arm D audio-only range patches (avoiding `VAEDecodeAudio`'s global loudness limiter), and composited bridge/flatten audio encoding. |
| `images.imageN`, `videos.videoN`, `video_audios.…`, `audios.audioN` | optional | [Connected references](../build/references.md) (lazy: only references mentioned by the active clip or patch evaluate). |
| `negative` | optional | Negative conditioning. |
| `still_recipe` | optional | A [Still Recipe](../build/frame-guides.md); video rendering never evaluates it. |
| `still_image` | optional | The IMAGE output of [your own image workflow](../build/own-image-workflow-stills.md); video rendering never evaluates it. `still_recipe` is used when both are connected. |
| `text_generator` | optional (`raw_link`, `lazy`) | Native ComfyUI **Generate Text** (`TextGenerateV2`, legacy `TextGenerate`, or any `STRING`-output LLM node) for Studio Story writing, chunk **AI Assist**, **AI Draft Bridge**, and continuity checks — zero `H3C_Story` node required. Video rendering never evaluates it. |
| `story` | optional | Legacy input from deprecated **H3 Story** (kept so old workflows load). Renders never wait for it. |
| `project_id` | optional (`advanced`) | Unified Studio project identifier under `user/__system/h3c_projects`. |
| `trigger_words` | optional (`force_input`) | Comma-separated LoRA trigger words from any loader or text node (e.g. `Lora Loader (LoraManager)`, `TriggerWord Toggle`, or `PrimitiveString`). Injected onto the style line before `[Shot 1]` (or right after `[Shot 1] ` when no separate style line exists) across clips, video layers, bridges, replacements, and visual chunk patches without modifying saved Timeline JSON. |

| Output | Type |
| --- | --- |
| `positive`, `negative` | CONDITIONING |
| `latent` | LATENT (empty or partially pinned audio+video latent to sample) |
| `segment` | H3C_SEGMENT (to H3 Save Segment) |
| `seed` | INT |
| `prompt` | STRING |
| `info` | STRING |

## H3 Save Segment

Saves the run (`H3C_SaveSegment`) as a clip segment, stitched Generative Extend take, insertion bridge, surgical chunk/audio patch, or GPU-flattened take (keeping latents for downstream continuity) and rebuilds the full video.

`images`, `audio`, and `guide_frames` are **lazy** (`check_lazy_status()`):

- On **Arm D audio-only range patches**, `H3C_SaveSegment` omits `images` and `guide_frames` so ComfyUI skips `VAEDecode`, upscaling, frame interpolation, and colour grading completely and stream-copies the original clip's video packets.
- When `H3C_Timeline.audio_vae` is wired on an Arm D audio-only run, `H3C_SaveSegment` also omits the workflow's `audio` input and decodes the patched audio latent directly before applying the 20 ms cosine splice.

**Generative Extend stitching & guards:** When `segment.timeline["generative_extend_stitch"]` is set, `H3C_SaveSegment` stitches the new extension video and 40 Hz audio latents with the prior take's latents losslessly (`carryErr = 0.0`), stitches decoded PCM waveforms, stitches prior take MP4 frames with the decoded extension `images`, preserves the prior `_overlap.mp4` sidecar, and updates `_guide.png`, `_first_guide.png`, `exit_motion`, and `_mem.zip` across the full stitched frame range. It raises `ValueError` if any of three guards fail:

1. Prior take video metadata (`base_video_file`) is missing or the prior take `.mp4` file is missing on disk.
2. The decoded prior take frame count at `fps` differs by more than `1` frame from the expected `base_frames - context` count.
3. Connected `guide_frames` length disagrees with `ext_run_frames` (the extension run's decoded latent frame count before any interpolation).

| Input | Notes |
| --- | --- |
| `segment`, `latent` | From the Timeline (or H3 Continuity Protection) and the sampler. |
| `images`, `audio` | Optional lazy inputs for decoded frames and audio. Requested only when needed by the run. |
| `fps` | 24 unless you interpolate. |
| `crf` | Video quality (H.264 or HEVC CRF); lower is better and larger. |
| `color_space` | HDR videos use 10-bit BT.2020. |
| `codec` | `H.264` (default) plays everywhere. `HEVC` is 10-bit Main10 for HDR and tagged `hvc1`, which phones decode in hardware and Apple players need to show HLG. A browser without HEVC support can't play these videos in the Studio. The full video keeps its segments' codec. |
| `description` | Text stored with the segment, such as the prompt. |
| `guide_frames` | Optional lazy input. The sampler's latent decoded as is, before any second pass. The next continuing clip is guided from its last played frame instead of the finished one, so a second-pass change does not change the next clip's first pass. See [Keep the first pass](../output/first-pass-cache.md). |
| `write_full_video` | Only affects the deprecated H3 Sequence chain; the Timeline always exports when every clip is done (and defers rebuild until the final take of a multi-take batch). |

## H3 Disk Cache

Saves the first-pass sampler's result on disk (`H3C_DiskCache`) and loads it, without running the sampler, when a later run has the same keys and the same settings above the sampler. See [Keep the first pass](../output/first-pass-cache.md).

| Input | Notes |
| --- | --- |
| `result` | The sampler's output. Asked for only when no saved result matches. |
| `keys` | The Timeline's `positive`, `latent` and `seed`. |
| `mode` | `use`, `refresh` or `off`. |
| `namespace` | Folder under `output/h3c_cache/`. |

## H3 Continuation Model

Picks the model the sampler uses for this run (`H3C_ContinuationModel`): `continuation_model` when the Timeline's `segment` carries frames from the clip before (a continuing clip or a bridge), `model` otherwise. Put it between your model chain and `H3C_ContinuityProtection` / the guider, for example with a LoRA meant only for continuations on `continuation_model`. Also applies FreeNoise rescheduling when `segment.freenoise_window > 0` and optional Veda-compatible Context-Contrastive Spatio-Temporal Guidance (STG) on CFG=1 distilled H3 when `stg_scale > 0`. See [Long continuing chains](../continuity/long-chains.md).

| Input | Notes |
| --- | --- |
| `model` | For clips that start fresh or cut. |
| `segment` | From H3 Timeline. |
| `continuation_model` | Optional. Unconnected, every clip uses `model`. |
| `stg_scale` | Optional float, default `0.0` (exact pass-through). Try `0.5`–`1.2` for contrastive guidance at `CFG = 1`. |
| `stg_mode` | Optional combo: `context_contrast` (default; contrasts against spatiotemporal mean-pooled prefix tokens to repel unanchored pop-ins), `temporal_skip` (skips generated-token residual on selected blocks), or `hybrid`. |
| `stg_blocks` | Optional string, default `"28"`. DiT `double_block` indices or ranges perturbed during the STG sub-pass. |
| `stg_start`, `stg_end` | Optional floats in `[0.0, 1.0]`, defaults `0.10` and `0.38` (~2 of 8 steps), gating active STG steps with per-phase/per-channel variance-clamped velocity rescaling and zero delta on frozen carried prefix tokens (`carryErr = 0.0`). |
| `seam_lora_strength`, `seam_lora_scoped` | Optional advanced inputs for the bundled H3 seam-continuity LoRA on continuing clips (`0.0` = off). |

## H3 Clip LoRA Router

Routes fresh vs. continuing models like **H3 Continuation Model** (`H3C_ClipLoraRouter`)—including FreeNoise rescheduling when `segment.freenoise_window > 0` and optional Veda-compatible Context-Contrastive STG when `stg_scale > 0`—and applies an optional base `LORA_STACK` followed by the active clip's per-box LoRA overrides (`boxes[].lora_overrides`) without mutating the shared base model or CLIP.

| Input | Type | Notes |
| --- | --- | --- |
| `model` | MODEL | The model for boxes that start fresh or cut. |
| `segment` | H3C_SEGMENT | From H3 Timeline or H3 Continue. |
| `clip` | CLIP, optional | Optional CLIP model for LoRAs that specify `strength_clip`. |
| `continuation_model` | MODEL, optional | The model for continuing boxes. Unconnected: every box uses `model`. |
| `lora_stack` | LORA_STACK, optional | Optional base LoRA stack applied before per-clip overrides. |
| `seam_lora_strength` | float, advanced | Opt-in bundled H3 seam-continuity LoRA strength on continuing boxes (`0`–`2`, default `0.0`). |
| `seam_lora_scoped` | bool, advanced | When `seam_lora_strength > 0`, apply via quantized-safe seam-window-scoped FP32 sidecar hooks instead of global `ModelPatcher` weight patching. |
| `stg_scale` | float, advanced | Veda-compatible Context-Contrastive STG strength for CFG=1 distilled H3 (`0.0` = off, exact pass-through; try `0.5`–`1.2`). |
| `stg_mode` | combo, advanced | `context_contrast` (default; prefix-continuity contrast), `temporal_skip` (classic video STG residual skip), or `hybrid`. |
| `stg_blocks` | string, advanced | DiT `double_block` indices or ranges perturbed during STG (default `"28"`). |
| `stg_start`, `stg_end` | float, advanced | Normalized step/sigma progress in `[0.0, 1.0]` gating active STG steps (defaults `0.10` and `0.38`). |

Outputs: `model` (`MODEL`), `clip` (`CLIP`).

## H3 Continuity Protection

Optional sampling protection (`H3C_ContinuityProtection`) against progressive darkening, warm/green color burn, contrast/saturation creep, shadow crush, and edge halos across continuing chains, same-scene visual-memory cuts, visual chunk patches, and bidirectional Generative Extend runs (`Veda Sparse Attention` and native dense attention). Feed the chosen sampling `model`, Timeline `latent` and Timeline `segment`; outputs, in order, are `model` (0), `latent` (1), `segment` (2), and explanatory `info` (3). Send the model to the guider, latent to the sampler and **returned segment to Save Segment**. `enabled` defaults on; disabling it returns the original inputs. Existing workflows keep their current behavior until this node is added.

Protection resolves each clip back to its clean scene root—matching continuing clips via a zero-VAE 8×8 RGB framing window, anchoring visual chunk patches (`ai_chunk` and `keyframe_chunk`) directly to the host clip's base segment, and resolving Generative Extend runs via `generative_extend_source_info` (reusing a ready upstream scene root when available or falling back to `prior_entry` as a `same_shot=True` anchor, running head extends in `mode="generative_extend_head"` with `has_prefix_pin=False`, `context_noise=False`, and late capstone suppression, normalizing `cut_memory` to `continuation` on tail extends, and skipping imported clips or takes without native H3 latents)—stabilizing generated `x0` latents plus carried `video` / `video_audio` references (leaving keyframes and still `@image*` plates unchanged) separately on H3's 1-frame and 4-frame latent phases using upper-clamped channel std and gradient-masked (`flat_mask`) dual-scale 3×3 + 5×5 soft-knee high-frequency damping. `strength` (default `0.70`, `0` disables latent stabilization) scales the correction tapering cleanly over the final quarter of sampling; `mode` selects `"full"` (default: 24-channel mean + std + dual-scale HF), `"photometric"` (3D linear RGB `p95`/`y_p15` subspace only, auto-gating on scene shifts and leaving 21 orthogonal geometry/motion channels untouched), `"contrast_only"` (free exposure for dark-into-bright pans), or `"wavelet_ot"` (2-level orthonormal Haar `LL2` trimmed `[p10..p85]` 3D RGB Sliced-Wasserstein OT with per-token ending-anchor SWD barycenter interpolation on ending-pinned runs when `segment.ending_video` is present + radial corner vignette equalizer + anisotropic `HH1` crackle damping). `feature_guard` (default `0.55`, `0` disables) adds Veda-compatible mid-late DiT `double_block` spatial HF damping strictly on carried prefix hidden tokens (`~0%` latency overhead); opt-in `tail_noise_aug` (default `0.0`, `0.0–0.30`) injects tapered in-loop Flow-Matching prefix noise with an honest timestep mask when long chains need extra motion vitality; opt-in `seam_adapter_strength` (default `0.0`, `0.0–1.0`) applies the bundled `H3SeamTransitionAdapter` post-sampling seam transition smoother across post-carry seam tokens while keeping carried tokens frozen (`carryErr = 0.0`). Both normal and denoised outputs restore original carried video and held audio/ending regions bit-identically (`carryErr = 0.0`). Turn off old **Context noise**. `on_context_windows` defaults to `"auto"`, coordinating with **H3 Context Windows** (or ComfyUI's native `MiniMaxH3ContextWindows`) in either node wiring order: single-window clips strip the unused window handler on a local copy so full protection runs, while multi-window continuing, spatially masked, and `cut_memory` (`strength > 0`) clips switch to **windowed protection** (keeping full-tensor `post_cfg` `x0` stabilization, `h3c_memory` reference stabilization, window-aware `feature_guard`, `tail_noise_aug`, `seam_adapter`, and exact carried-prefix/spatial-mask restoration active while skipping only `attention_balance`). Set `on_context_windows = "error"` to fail fast with `ValueError` in either wiring order. Protected continuations, visual chunk patches, Generative Extend runs, `cut_memory` clips, and bridges (`insert`, `flf2va`, `edit`) or video layers with a resolved clean native anchor (cross-scene bridges auto-switch `full` → `photometric`, while explicit `wavelet_ot` stays `wavelet_ot`) cache and lazy-load through **H3 Disk Cache** (keyed on active protection parameters and the clean scene-root anchor stamp/digest, with verified cached receipt validation on Save); **Arm D audio-only patches** (`audio_patch`), **GPU Flatten** passes, fresh `new_scene` + `memory='off'` clips, imported clips without native H3 latents, appearance changes, `strength = 0` multi-window `cut_memory` pass-throughs, replacements, and unanchored or imported bridges and layers pass through cleanly (ignoring `strength`, `mode`, `attention_balance`, `attention_blocks`, `feature_guard`, `tail_noise_aug`, and `seam_adapter_strength` for disk-cache keys). See [wiring, verified results, and limits](../continuity/long-chains.md#h3-continuity-protection).

Optional `attention_balance` (default 1 = unchanged) and `attention_blocks` (default `31-33, 36-44, 47`) remain available only as an experimental native-attention path (incompatible with Veda sparse attention). See [attention balance](../continuity/long-chains.md#attention-balance).

| Input | Type | Notes |
| --- | --- | --- |
| `model` | MODEL | MiniMax H3 diffusion model (`ModelPatcher`). |
| `latent` | LATENT | Timeline audio+video latent to protect. |
| `segment` | H3C_SEGMENT | From H3 Timeline or H3 Continue. |
| `enabled` | boolean | Default `true`; `false` returns original inputs unchanged. |
| `strength` | float, optional | Stabilization strength toward the clean scene anchor (`0.0`–`1.0`, default `0.70`; `0` disables latent stabilization). |
| `mode` | combo, optional | `full` (default), `photometric`, `contrast_only`, or `wavelet_ot`. |
| `attention_balance` | float, optional, advanced | Experimental native-attention multiplier (`0.0`–`1000.0`, default `1.0` = unchanged). |
| `attention_blocks` | string, optional, advanced | Transformer blocks (`0`–`49`) for `attention_balance` (default `"31-33, 36-44, 47"`). |
| `feature_guard` | float, optional, advanced | Mid-late DiT `double_block` spatial HF damping on carried prefix tokens (`0.0`–`1.0`, default `0.55`; `0` = off). |
| `tail_noise_aug` | float, optional, advanced | Opt-in tapered Flow-Matching noise augmentation on carried prefix tokens (`0.0`–`0.30`, default `0.0`). |
| `seam_adapter_strength` | float, optional, advanced | Opt-in bundled `H3SeamTransitionAdapter` post-sampling seam smoother (`0.0`–`1.0`, default `0.0`). |
| `on_context_windows` | combo, optional, advanced | Context Windows coordination policy: `auto` (default) or `error`. |

Outputs: `model` (`MODEL`), `latent` (`LATENT`), `segment` (`H3C_SEGMENT`), `info` (`STRING`).

## H3 Scene Memory LoRA

Opt-in test-time low-rank scene memory adapter (`H3C_SceneMemoryLoRA`). Compresses each scene root's clean rendered H3 video latent into a tiny rank-`r` (`2`–`16`, default `4`) zero-initialized LoRA sidecar on mid-deep H3 DiT transformer blocks (`blocks` default `"24-44"`) in `K` (`4`–`8`, default `6`) fast online Rectified-Flow AdamW steps (`sigma in [0.25, 0.75]` with stratified spatial token cropping), while keeping every base DiT parameter frozen (`requires_grad = False`, compatible with FP8, INT8, BF16, and PDD-distilled base weights via scoped FP32 forward hooks on an isolated `ModelPatcher` clone).

Adapters are cached atomically under `<seq_folder>/scene_anchors/scene_<root_id>_<stamp>_r<rank>.safetensors` as standard ComfyUI-compatible LoRA files (`diffusion_model.blocks.<idx>.*.lora_{down,up}.weight` + `alpha`) keyed by the root segment's `latent_stamp`. Across multi-scene timelines (`Scene A -> Scene B -> Scene A`), `H3C_SceneMemoryLoRA` automatically resolves the active scene root—supporting continuations, same-scene cuts (even with `memory = "off"`, adding zero reference context tokens and `O(1)` VRAM), Story Bible `schedule.place` returns across `new_scene: true` cuts, and explicit `memory = "selected"` callbacks—passing through cleanly (`strength = 0` / unpatched clone) on Clip 1 and brand-new unrendered scene roots with zero cross-scene bleed. Set `lora_path` to load an exported `.safetensors` Scene LoRA directly across projects.

| Input | Type | Notes |
| --- | --- | --- |
| `model` | MODEL | MiniMax H3 diffusion model (`ModelPatcher`). |
| `segment` | H3C_SEGMENT, optional | From H3 Timeline or H3 Continue; drives automatic scene-root resolution and bank switching. |
| `enabled` | boolean | Default `true`; `false` returns an unpatched model clone. |
| `strength` | float, optional | Inference LoRA multiplier (`0.0`–`2.0`, default `0.85`; `0.0` is exact identity). |
| `rank` | int, optional | Low-rank dimension `r` (`2`–`16`, default `4`). |
| `steps` | int, optional | Online Rectified-Flow AdamW steps `K` on a newly rendered scene root (`1`–`16`, default `6`). |
| `lr` | float, optional | Online AdamW step size (default `0.002`). |
| `blocks` | string, optional | Mid-deep DiT block indices/ranges to adapt (default `"24-44"`). |
| `targets` | combo, optional | `"attn"` (`qkv_proj` + `out_proj`, default), `"attn_mlp"` (`+ mlp.fc1/fc2`), or `"qkv_only"`. |
| `spatial_crop` | int, optional | Latent spatial crop window (in latent cells, multiple of `2`, default `24`; `0` = full frame). |
| `lora_path` | string, optional | Optional `.safetensors` path inside ComfyUI's `loras` folder or a sequence `scene_anchors/` directory to load a saved Scene LoRA directly (skips online TTT). See [Scene Memory LoRA paths](security-and-limits.md#scene-memory-lora-paths). |

Outputs: `model` (`MODEL`), `lora_file` (`STRING`, saved `.safetensors` path or `""` on passthrough), `info` (`STRING`).

## H3 Learned Continuity (Colab Weights)

Applies Colab-trained MiniMax H3 `.safetensors` continuity weights (`H3C_LearnedContinuity`) shipped under `h3_continuity/weights/`:

1. **`h3_vae_roundtrip_calibrator_v1.safetensors`** (`CalibratedVAEWrapper` + `H3LatentRoundtripCalibrator` + `PhasePhotometricProjector`): wraps the connected Video `VAE` so `encode()` compensates cumulative 5/10/20-hop 24-channel round-trip blur, contrast loss, and CIELAB drift while leaving `decode()` untouched.
2. **`h3_seam_continuity_lora_v1.safetensors`** (Rank-4 H3 DiT continuation LoRA across mid-late attention blocks `20, 24, 28, 32, 36, 40, 44, 47`): patches `model` either via quantized-safe `seam_scoped = true` FP32 sidecar hooks concentrated across continuing clips' post-carry seam tokens (keeping unmasked Clip 1 bit-identical) or via standard global `ModelPatcher` weight patches (`seam_scoped = false`).

| Input | Type | Notes |
| --- | --- | --- |
| `model` | MODEL | MiniMax H3 diffusion model (`ModelPatcher`). |
| `vae` | VAE, optional | Video VAE wrapped in `CalibratedVAEWrapper` when `enable_vae_calibrator` is on. |
| `segment` | H3C_SEGMENT, optional | Optional Timeline / Continue segment for context reporting and `H3C_DiskCache` coordination. |
| `enable_vae_calibrator` | boolean | Default `true`. |
| `calibrator_weights` | combo | Bundled `.safetensors` in `h3_continuity/weights/` (default `h3_vae_roundtrip_calibrator_v1.safetensors`). |
| `calibrator_blend` | float | `0.0`–`1.0`, default `1.0`. |
| `enable_seam_lora` | boolean | Default `true`. |
| `lora_weights` | combo | Bundled `.safetensors` in `h3_continuity/weights/` (default `h3_seam_continuity_lora_v1.safetensors`). |
| `seam_lora_strength` | float | `0.0`–`2.0`, default `0.65`. |
| `seam_scoped` | boolean | Default `true` (active only on masked continuation seams; `false` patches full-clip weights). |

Outputs: `model` (`MODEL`), `vae` (`VAE`), `info` (`STRING`).

To train custom weights, verify `h3_continuity/weights/manifest.json`, or install external LoRAs, see [Training and continuity weights](../continuity/training-and-weights.md) and [`tools/training/README.md`](https://github.com/KadoBOT/ComfyUI-H3-Continuity-Studio/blob/main/tools/training/README.md). Weight selections are confined to allowed model directories, reject symlinks/junctions and mismatched manifest kinds, and verify SHA-256 digests for bundled and external manifested weights — see [Learned continuity weight paths](security-and-limits.md#learned-continuity-weight-paths).

## H3 Seam Latent Polish

Post-sampler latent continuity polisher (`H3C_SeamLatentPolish`) placed between `SamplerCustomAdvanced` and `H3C_DiskCache` / `H3C_SaveSegment`. Operates on H3 nested `(video, audio)` latents (passing non-nested latents through untouched) while keeping all frozen carried video tokens (`:ctx_tok`), frozen ending pins, and carried 40 Hz audio ticks bit-identical (`carryErr == 0.0`) and preserving `H3C_ContinuityProtection` receipts. When `segment` has active `soft_prefix`, it restores exact carried prefix tokens before running Stages A–C and reports measured `carryErr` (plus `preRestoreDrift` when restoration modified the prefix):

1. **Colab Seam Transition Adapter (`h3_seam_transition_adapter_v1.safetensors`):** Low-rank phase-aware kinematic velocity & statistical transition smoother across post-carry `[ctx_tok : ctx_tok + 6]` tokens when `ctx_tok > 0`.
2. **Phase-0 Pulse Notch & Zero-Phase RTS Photometric Deflicker:** Removes H3's 5-token `(1, 4, 4, 4, 4)` Phase-0 breathing and exposure jitter strictly inside the 3D linear-RGB subspace (`0.0` spatial blur, 21-D geometry/motion nullspace preserved).
3. **40 Hz BigVGAN Audio Latent Drift Stabilizer:** Anchors `[p10..p45]` background noise-floor quantiles and upper HF tick overshoot to the clean scene-root audio latent while leaving speech/transient peaks (`> p60`) uncompressed.

| Input | Type | Notes |
| --- | --- | --- |
| `latent` | LATENT | Sampler output H3 nested `(video, audio)` latent. |
| `segment` | H3C_SEGMENT, optional | Supplies `context_frames`, frozen ending pins, and scene-root audio anchor (falls back to `noise_mask` leading zeros when omitted). |
| `enable_seam_adapter` | boolean | Default `true`. |
| `adapter_weights` | combo | Default `h3_seam_transition_adapter_v1.safetensors`. |
| `seam_adapter_strength` | float | `0.0`–`1.0`, default `0.60`. |
| `enable_phase_deflicker` | boolean | Default `true`. |
| `deflicker_strength` | float | `0.0`–`1.0`, default `0.35`. |
| `enable_audio_stabilizer` | boolean | Default `true`. |
| `audio_stabilizer_strength` | float | `0.0`–`1.0`, default `0.50`. |

Outputs: `latent` (`LATENT`), `info` (`STRING`). See [Training and continuity weights](../continuity/training-and-weights.md), [`tools/training/README.md`](https://github.com/KadoBOT/ComfyUI-H3-Continuity-Studio/blob/main/tools/training/README.md), and [Learned continuity weight paths](security-and-limits.md#learned-continuity-weight-paths) for adapter training, allowed weight roots, and manifest verification.

## H3 Sigmas Tail

Experimental (`H3C_SigmasTail`). Raises the last few noise levels before zero (`BasicScheduler → H3 Sigmas Tail → sampler sigmas`), so a distilled 8-step model settles less fine detail in its final step. Each moved level keeps its ratio to the level above the tail, raised to the power 1 / (1 + `strength`); the first level, the levels above the tail and the final zero stay. With `segment` connected, clips that start fresh or cut keep their schedule. Defaults: `tail_steps` 3, `strength` 0.5; 0 changes nothing.

| Input | Type | Notes |
| --- | --- | --- |
| `sigmas` | SIGMAS | Input sigma schedule from a scheduler node. |
| `tail_steps` | int | Number of levels before the final zero to raise (`1`–`20`, default `3`). |
| `strength` | float | Tail-lift strength (`-0.9`–`3.0`, default `0.5`; `0` changes nothing). |
| `segment` | H3C_SEGMENT, optional | From H3 Timeline: fresh and cut boxes keep their schedule unchanged. |

Outputs: `sigmas` (`SIGMAS`).

## H3 Context Windows, H3 Join Chain

For [long clips](../build/long-clips.md).

**H3 Context Windows** (`H3C_ContextWindows`) wraps ComfyUI's MiniMax H3 Context Windows (`model` → `model`, `info`), snapping length and overlap to H3's `17k+5` grid and skipping windowing automatically when `segment` is connected and fits inside one window or `<= min_frames` (while still applying `riflex_extrapolation` when enabled and `segment.frames > 362`, even when windowing is skipped).

| Input | Type | Notes |
| --- | --- | --- |
| `model` | MODEL | MiniMax H3 diffusion model. |
| `context_length`, `context_overlap` | int | Window length (default `124`) and overlap (default `39`), snapped to `17k+5`. |
| `fuse_method` | combo, advanced | `pyramid` (default), `relative`, `flat`, or `overlap-linear`. |
| `freenoise`, `split_conds_to_windows` | bool, advanced | Per-window phase-stratified FreeNoise shuffling (default `true`) and per-window conditioning split (`false`). |
| `segment` | H3C_SEGMENT, optional | Skips context windows on clips that fit inside one window or `<= min_frames`; `riflex_extrapolation` (`"auto"` or `"on"`) still patches the model when `segment.frames > 362`, even when windowing is skipped. |
| `min_frames` | int, advanced | Minimum frames to enable windowing when `segment` is connected (`0` = auto); `riflex_extrapolation` still runs if enabled and `segment.frames > 362`. |
| `riflex_extrapolation` | combo, advanced | Opt-in RIFLEx temporal RoPE intrinsic-frequency extrapolation (`off` default, `auto`, `on`) for clips or windows exceeding H3's 362-frame native training horizon; still patches the model when `segment.frames > 362`, even when windowing is skipped. |

**H3 Join Chain** (`H3C_JoinChain`) joins saved continuing segments into one latent for refinement (applying an adaptive 4-tick raised-cosine audio crossfade automatically whenever overlaps diverge, and bit-exact slicing otherwise).

| Input | Type | Notes |
| --- | --- | --- |
| `name` | string | Sequence folder under `output/h3_sequences`. |
| `first_segment`, `last_segment` | int | Inclusive segment range (`last_segment = 0` joins through the last saved segment). |
| `refine_mode` | combo, optional | `full_chain` (default: unmasked joined latent) or `seams_only` (surgical raised-cosine partial `noise_mask` across segment boundaries only, freezing outer `>= 5`-token anchors). |
| `seam_denoise` | float, advanced | Peak partial denoise strength at seams in `seams_only` mode (`0.05`–`1.0`, default `0.35`). |
| `seam_window_frames` | combo, advanced | H3-phase-aligned seam window span in frames (`39` = 12 tokens, `56` = 17 tokens default). |
| `refine_audio` | bool, advanced | Include matching 40 Hz raised-cosine audio seam mask in `seams_only` mode (default `true`). |

Outputs: `latent` (`LATENT`), `info` (`STRING`).

## H3 Context AV Decode

Opt-in context-warmed single-clip audio+video decoder (`H3C_ContextAVDecode`). Decodes MiniMax H3 audio with chunked overlap-discard BigVGAN Halo (`core_ticks = 256`, `halo_ticks = 40` = 1.0 s lookback from the previous saved clip when `segment` is connected) and native **`raw`** BigVGAN gain by default so clips avoid `VAEDecodeAudio`'s per-clip `std * 5.0` loudness shifts and match **H3 Export Continuous Latent**.

| Input | Type | Notes |
| --- | --- | --- |
| `samples` | LATENT | Sampler output MiniMax H3 nested AV latent. |
| `vae` | VAE | MiniMax H3 Video VAE (`ViT3DDecoder` or `Sol-H3-VAE`). |
| `audio_vae` | VAE, optional | MiniMax H3 Audio VAE (BigVGAN). Unconnected returns `audio = None`. |
| `segment` | H3C_SEGMENT, optional | From H3 Timeline or H3 Continue; supplies `context_frames` and previous audio/video halo. |
| `audio_normalize` | combo, optional | `raw` (default, native BigVGAN gain) or `std5` (per-clip `max(1, std * 5)`). |
| `halo_ticks` | int, advanced | `0`–`128` step `8`, default `40` (1.0 s; `>= 32` covers BigVGAN's ~30.5-tick half-RF). |
| `core_ticks` | int, advanced | `32`–`1024` step `32`, default `256` (6.4 s core per BigVGAN chunk). |
| `video_output` | combo, advanced | `full_clip` (default; drop-in for `H3 Save Segment`, `guide_frames`, `save_memory_frames`, RIFE/upscalers) or `new_frames_only` (1-chunk-warmed lightweight preview skipping dead carried `ViT3DDecoder` chunks). |
| `vae_calibrator_strength` | float, advanced | `0.0`–`1.0` step `0.05`, default `0.0` (deprecated, ignored: VAE calibration now runs strictly at encode time via `H3C_Timeline` chain settings; kept for saved workflow compatibility). |
| `vae_streaming` | combo, advanced | `auto` (default: native ViT3D/Sol-H3 streaming or Phase-0 Warm-Halo + Hann Overlap-Add on generic/causal VAEs), `overlap_add`, or `off`. |
| `vae_chunk_frames`, `vae_halo_frames`, `vae_overlap_frames` | int, advanced | Phase-0-aligned overlap-add decode window (`73` = 22 tokens default), discarded warm-up halo (`17` = 5 tokens), and Hann pixel crossfade overlap (`17` = 5 tokens). |

Outputs: `images` (`IMAGE`), `audio` (`AUDIO`), `info` (`STRING`).

## H3 Export Continuous Latent

Streaming scene-aware continuous latent master exporter (`H3C_ExportContinuousLatent`, output node). Partitions saved native segments into contiguous same-scene runs at `cut` / lineage / resolution boundaries, stitches latents per scene, streams Video VAE chunks directly into PyAV in O(1) RAM (standard `ViT3DDecoder`, `Sol-H3-VAE` `NonCausalViT3DDecoder` with automatic VRAM-bounded super-window fallback, or generic `VAE.decode`), decodes scene audio via chunked BigVGAN Halo with bandlimited sinc A/V clock rate-matching, and joins scene cuts with 0-frame video cuts and default-on scene-scoped room-tone matching and equal-power boundary cross-bedding across same-scene cuts (isolating `new_scene` boundaries with micro-declick, and falling back to raw zero-latency audio de-click only when `room_tone_matching=False`). Writes `<name><output_suffix>.<ext>` without modifying `manifest.json` or saved takes.

| Input | Type | Notes |
| --- | --- | --- |
| `name` | string | Sequence folder under `output/h3_sequences` (default `"timeline"`). |
| `vae` | VAE | MiniMax H3 Video VAE. |
| `audio_vae` | VAE, optional | MiniMax H3 Audio VAE. Unconnected reuses saved segment waveforms (skipping `film_std5` to avoid double normalization). |
| `crf`, `codec` | int, combo | Quality (`0`–`51`, default `16`) and codec (`auto` default — follows `profile`, or `H.264` when `profile` is `auto`; or explicit `H.264`, `HEVC`, `ProRes 422`, `ProRes 422 HQ`, `DNxHR`, or `FFV1`). |
| `audio_normalize` | combo | `raw` (default, matches `H3C_ContextAVDecode`) or `film_std5` (single film-wide `max(1, std * 5)`). |
| `first_segment`, `last_segment` | int, optional | Inclusive segment range (`last_segment = 0` exports through the last saved segment). |
| `output_suffix` | string, optional | Sanitized filename suffix inside the sequence folder (default `"_continuous"`). |
| `audio_core_ticks`, `audio_halo_ticks` | int, advanced | BigVGAN Halo chunking (`256` core / `40` halo default). |
| `loop_trim` | bool, advanced | Trim 1 wrap frame on the final scene and apply cyclic loop audio crossfade. |
| `container`, `audio_format` | combo, advanced | Output container and audio codec (`auto` chooses defaults for the selected video codec). |
| `vae_calibrator_strength` | float, advanced | `0.0`–`1.0` step `0.05`, default `0.0` (deprecated, ignored: VAE calibration now runs strictly at encode time via `H3C_Timeline` chain settings; kept for saved workflow compatibility). |
| `vae_streaming`, `vae_chunk_frames`, `vae_halo_frames`, `vae_overlap_frames` | combo, int, advanced | Phase-0 causal 3D-VAE overlap-add streaming mode (`auto` default, `overlap_add`, `off`), window (`73`), warm-up halo (`17`), and Hann overlap (`17`). |
| `seam_continuity` | float, advanced | `0.0` = raw stitched latents; `0.05`–`1.0` = phase-matched seam micro-feather and low-frequency chromatic continuity across stitched scene boundaries. |
| `profile` | combo, advanced | Delivery profile preset (`auto`, `h264_mp4`, `hevc_mp4`, `prores_422_mov`, `prores_422_hq_mov`, `dnxhr_mov`, `ffv1_mkv`). |
| `video_bitrate`, `audio_bitrate` | int, advanced | Target video / audio bitrates in bits/sec (`0` = auto / codec default). |
| `loudness_preset`, `loudness_target_lufs` | combo, float, advanced | ITU-R BS.1770-4 loudness mastering (`off`, `streaming_14`, `podcast_16`, `broadcast_24`, or `custom` with `-36` to `-5` LUFS; `0.0` = unused). |
| `audio_routing`, `generated_gain_db`, `soundtrack_gain_db`, `audio_clip_protection` | combo, float, bool, advanced | Audio bus routing (`replace`, `mix`, `generated_only`), per-bus dB gains (`-60` to `+24`), and soft-knee peak limiting. |
| `export_stems`, `stem_format` | bool, combo, advanced | Export aligned lossless audio stems (`wav` or `flac`) alongside the continuous movie. |
| `export_subtitles`, `subtitle_format`, `subtitle_source`, `subtitle_include_speakers`, `burn_in_captions` | bool, combo, advanced | Paired `.srt`/`.vtt` sidecar export and streaming per-frame Pillow caption burn-in when a timeline is supplied. |
| `in_frame`, `out_frame` | int, advanced | Frame-accurate `[in_frame, out_frame)` range export (`-1` = full sequence). |
| `timeline` | string, optional, advanced | Optional Timeline JSON for paired `.srt`/`.vtt` subtitle sidecars and burned-in captions (default `""`; required when `export_subtitles` or `burn_in_captions` is enabled on an unlinked standalone node). |

`H3C_ExportContinuousLatent` exposes no ComfyUI node widget input for `room_tone_matching`—room-tone cross-bedding runs by default and falls back to raw de-click only when `room_tone_matching=False` is supplied through the delivery/API spec (see [Room-Tone Matching](../output/delivery-and-nle-export.md#room-tone-matching)).

When triggered from Studio with a timeline containing clip `speed` or `reverse` edits, preflight warns that retiming is ignored by raw latent decoding and continuous export fails closed unless `allow_ignored_edits=True` is explicitly confirmed.

Outputs: `video_path` (`STRING`), `info` (`STRING`). See [Long continuing chains](../continuity/long-chains.md#continuous-latent-export-halo-av-decode).

## H3 Scene Map

Draws a top-down blocking map with markers, legend, and camera arrow (`H3C_SceneMap`) for still generators or wide-shot blocking. See [Scene maps](../build/scene-maps.md).

| Input | Type | Notes |
| --- | --- | --- |
| `image` | string | Map picture filename in `input/` (set by the editor, default `""`). |
| `layout` | string | Markers, camera, and legend JSON (set by the editor). |
| `megapixels` | float | Output and reference size in megapixels (`0.0`–`16.0`, default `1.0`; `0` keeps native size). |
| `background` | IMAGE, optional | Optional map image from another node, used instead of `image`. |

Outputs: `image` (`IMAGE`), `description` (`STRING`).

## H3 Chunk Media Source

Internal media loader (`H3C_ChunkMediaSource`) that supplies exact sub-clip frames and aligned audio slices from a saved sequence folder to native ComfyUI **Generate Text** (`TextGenerateV2` / `TextGenerate`) during multimodal **AI Assist** and **AI Draft Bridge** requests. Studio injects it automatically when routing chunk video/audio by upstream CLIP model family (`Qwen 3.5/3.8` video, `Gemma 4` video+audio); see [Standalone `Generate Text` and multimodal AI Assist](../build/video-editing.md#standalone-generate-text-and-multimodal-ai-assist).

| Input | Type | Notes |
| --- | --- | --- |
| `sequence` | string | Sequence folder name under `output/h3_sequences`. |
| `video_file` | string | Relative path inside the sequence folder (validated against path traversal). |
| `start_frame` | int (min 0) | Start frame on the 24 fps clip clock. |
| `end_frame` | int (min 1) | Exclusive end frame on the 24 fps clip clock (`end_frame > start_frame`). |
| `audio_file` | string, optional | Optional relative `.safetensors` or container `.mp4` path for aligned audio slicing. |
| `fps` | int, optional | Source video frame rate (`1`–`240`, default `24`). |
| `max_audio_seconds` | float, optional | Optional cap in seconds on sliced audio duration (`0.0` = uncapped; e.g., `30.0` for Gemma 4). |
| `annotations_json` | string, optional | Optional JSON payload of Stage `visual_boxes` burned onto returned `images` frames for multimodal Vision AI review (never written to H3 renders). |

| Output | Type | Notes |
| --- | --- | --- |
| `images` | IMAGE | `[T, H, W, 3]` float32 frame batch decoded via pure PyAV (plugs into `TextGenerateV2.videos.video1`). |
| `audio` | AUDIO | Aligned `{"waveform": [1, C, L], "sample_rate": int}` slice, or silence when no audio source is supplied (plugs into `TextGenerateV2.audios.audio1`). |

## Still and reference nodes

| Node | ID | Purpose |
| --- | --- | --- |
| **Still Recipe** | `H3C_StillRecipe` | Wraps a native image generator's `IMAGE` output with `bindings` that say where its prompt, seed, size and references are. Connect it to the Timeline's `still_recipe`. |
| **MiniMax H3 Image Still** | `H3C_MiniMaxH3ImageStill` | Generates images with the official MiniMax H3 Image model in six steps. Connects directly to Timeline `still_recipe`; see [installation and connections](../build/minimax-h3-image-stills.md). |
| **MiniMax H3 Prompt Caption** | `H3C_MiniMaxPromptCaption` | Optional prompt enhancer companion for MiniMax H3 Image Still. |
| **P-H3-Image Still** | `H3C_PH3ImageStill` | Generates stills with P-H3-Image; see [Stills with P-H3-Image](../build/p-h3-image-stills.md). |
| **P-H3 Still Size** | `H3C_PH3StillSize` | Picks standard P-H3-Image still dimensions and aspect ratios. |
| **H3 Still Conditioning** | `H3C_StillConditioning` | Adapts a still generator invocation for pinned-source and reference presentation. Used inside the supplied H3 still examples. |
| **Still Image Source** | `H3C_StillImageSource` | Supplies source pixels to a still request (and keyframe PNGs to multimodal `Generate Text` requests). |
| **H3 Timeline Image** | `H3C_TimelineImage` | Resolved pixels for `<Picture N>` in the selected clip. |

### Still Recipe (`H3C_StillRecipe`)

| Input | Type | Notes |
| --- | --- | --- |
| `image` | IMAGE (`raw_link`, `lazy`) | Raw link to a native image generator's `IMAGE` output. |
| `bindings` | string | JSON object describing input locators relative to the connected generator (default `"{}"`). |

| Output | Type | Notes |
| --- | --- | --- |
| `still_recipe` | H3C_STILL_RECIPE | Connect to `H3C_Timeline.still_recipe`. |

### MiniMax H3 Image Still (`H3C_MiniMaxH3ImageStill`)

| Input | Type | Notes |
| --- | --- | --- |
| `diffusion_model` | combo | Installed MiniMax H3 Image diffusion model in `ComfyUI/models/diffusion_models`. |
| `text_encoder` | combo | Installed Qwen3-VL text encoder in `ComfyUI/models/text_encoders`. |
| `vae` | combo | Installed MiniMax H3 Image VAE in `ComfyUI/models/vae`. |
| `prompt` | string | Still prompt (default `""`). |
| `instruction` | string | Text appended after every still prompt (default `""`). |
| `seed` | int | Sampling seed (default `0`). |
| `width`, `height` | int | Output dimensions in pixels (`256`–`8192`, step `32`, default `2048`). |
| `images` | IMAGE[], optional | Autogrow reference pictures (`image_1`–`image_8`) referenced as `<Picture N>` in the prompt. |
| `lora_stack` | LORA_STACK, optional | Optional LoRA stack applied to direct images and Studio stills. |
| `megapixels` | float, optional | Target megapixel area (`0.0`–`64.0`, default `0.0` = use `width` and `height` directly). |
| `prompt_enhancer` | combo, optional | `off` (default), `auto`, or an installed Qwen3.5 text encoder for prompt rewriting. |

| Output | Type | Notes |
| --- | --- | --- |
| `image` | IMAGE | Generated still image. |
| `still_recipe` | H3C_STILL_RECIPE | Self-describing recipe for `H3C_Timeline.still_recipe`. |

### MiniMax H3 Prompt Caption (`H3C_MiniMaxPromptCaption`)

| Input | Type | Notes |
| --- | --- | --- |
| `text` | string (`force_input`) | Raw enhancer output text to strip down to the final image caption. |

| Output | Type | Notes |
| --- | --- | --- |
| `caption` | STRING | Extracted prompt caption. |

### P-H3-Image Still (`H3C_PH3ImageStill`)

| Input | Type | Notes |
| --- | --- | --- |
| `diffusion_model` | combo | Installed `p-h3-image` diffusion model in `ComfyUI/models/diffusion_models`. |
| `text_encoder` | combo | Installed `p-h3-image` text encoder in `ComfyUI/models/text_encoders`. |
| `vae` | combo | Installed `p-h3-image` VAE in `ComfyUI/models/vae`. |
| `prompt` | string | Still prompt (default `""`). |
| `instruction` | string | Text appended after every prompt, such as a house style (default `""`). |
| `seed` | int | Sampling seed (default `0`). |
| `width`, `height` | int | Direct image dimensions (`256`–`8192`, step `32`, defaults `3872` and `2176`). |
| `prompt_upsampler` | combo | `off` (default) or an installed `p-h3-image` prompt upsampler model. |
| `studio_resolution` | combo, optional | Studio still resolution preset: `8 MP` (default), `4 MP`, or `custom`. |
| `images` | IMAGE[], optional | Autogrow reference pictures (`image_1`–`image_8`) referenced as `<Picture N>`. |
| `lora_stack` | LORA_STACK, optional | Optional LoRA stack applied to direct images and Studio stills. |

| Output | Type | Notes |
| --- | --- | --- |
| `image` | IMAGE | Generated still image. |
| `still_recipe` | H3C_STILL_RECIPE | Self-describing recipe for `H3C_Timeline.still_recipe`. |

### P-H3 Still Size (`H3C_PH3StillSize`)

| Input | Type | Notes |
| --- | --- | --- |
| `width` | int (`force_input`) | Source width in pixels (`256`–`8192`, multiple of `32`). |
| `height` | int (`force_input`) | Source height in pixels (`256`–`8192`, multiple of `32`). |
| `resolution` | combo, optional | Target still area preset: `8 MP` (default), `4 MP`, or `custom`. |

| Output | Type | Notes |
| --- | --- | --- |
| `width` | INT | Scaled width (multiple of `32`). |
| `height` | INT | Scaled height (multiple of `32`). |

### H3 Still Conditioning (`H3C_StillConditioning`)

| Input | Type | Notes |
| --- | --- | --- |
| `clip` | CLIP | MiniMax H3 text encoder. |
| `prompt` | string | Still prompt (default `""`). |
| `width`, `height` | int | Still dimensions (`32`–`16384`, step `32`, defaults `1024` and `576`). |
| `length` | int | Frame length on the `17k+5` grid (default `124`). |
| `ref_image_size` | combo, optional | Reference image sizing: `match` (default) or `max`. |
| `vae` | VAE, optional | MiniMax H3 video VAE for pinned source and RefMod references. |
| `audio_vae` | VAE, optional | Optional MiniMax H3 audio VAE. |
| `ref_images` | IMAGE[], optional | Autogrow reference image slots (`ref_image_*`). |
| `ref_videos` | IMAGE[], optional | Autogrow reference video slots (`ref_video_*`). |
| `ref_video_audios` | AUDIO[], optional | Autogrow paired video-audio slots (`ref_video_audio_*`). |
| `ref_audios` | AUDIO[], optional | Autogrow reference audio slots (`ref_audio_*`). |
| `source_pin` | string | JSON envelope describing the pinned source frame, guide, and reference replacements. |

| Output | Type | Notes |
| --- | --- | --- |
| `conditioning` | CONDITIONING | Encoded conditioning with ordered reference and source blocks. |

### Still Image Source (`H3C_StillImageSource`)

| Input | Type | Notes |
| --- | --- | --- |
| `source` | string | JSON descriptor for the pinned frame or reference image file (default `"{}"`). |
| `width`, `height` | int, optional (`force_input`) | Optional target dimensions (minimum `1`). |

| Output | Type | Notes |
| --- | --- | --- |
| `image` | IMAGE | Loaded RGB image tensor. |

### H3 Timeline Image (`H3C_TimelineImage`)

| Input | Type | Notes |
| --- | --- | --- |
| `picture` | int | 1-based `<Picture N>` index in the selected clip (default `1`). |
| `timeline` | string | Timeline JSON payload (default `'{"version":1,"boxes":[]}'`). |
| `box` | int | 1-based clip index (default `1`). |
| `frame` | int | 0-based frame index within the clip (default `0`). |
| `context_frames` | combo | Context length (`22`, `39`, `90`, `141`; default `39`). |
| `vae` | VAE, optional (`lazy`) | Video VAE used only when decoding an image RefMod. |
| `images` | IMAGE[], optional | Autogrow connected reference image slots (`lazy`). |

| Output | Type | Notes |
| --- | --- | --- |
| `image` | IMAGE | Resolved RGB pixels for `<Picture N>`. |

## Internal and deprecated nodes

### H3 Story turn (`H3C_StoryTurn`, dev-only)

Internal queue-holder node used while local Story writes wait for GPU turn-taking.

| Input | Type | Notes |
| --- | --- | --- |
| `write` | string | Internal turn-taking token supplied by Studio. |

| Output | Type | Notes |
| --- | --- | --- |
| *(none)* | — | Output/sink node (`is_output_node = true`, `is_dev_only = true`). |

### H3 Release local AI (`H3C_ReleaseLocalAI`, dev-only)

Internal gate node scheduled ahead of GPU jobs to free VRAM held by a local AI server when headroom is tight.

| Input | Type | Notes |
| --- | --- | --- |
| `release_id` | string | Internal VRAM-release request identifier supplied by Studio. |

| Output | Type | Notes |
| --- | --- | --- |
| *(none)* | — | Output/sink node (`is_output_node = true`, `is_dev_only = true`). |

- **H3 Story (Deprecated)** (`H3C_Story`): no-op compatibility shim so legacy workflows load and migrate their Story settings into Studio automatically once. Story authoring now lives directly in Studio, driven by `H3C_Timeline.text_generator` or an HTTP endpoint; see [The H3 Story writer](../story/writer.md).
- **H3 Sequence** (`H3C_Sequence`) and **H3 Continue** (`H3C_Continue`): earlier chain-based way of continuing a sequence. Use **H3 Timeline** instead; they remain so old workflows load. `H3C_Sequence` supports optional `freenoise_window` (`0`–`2000`, step `17`, default `0`, phase-stratified FreeNoise rescheduling). `H3C_Continue` supports optional `audio_context_frames`, `audio_continuation` (`freeze` | `guide`), `soft_prefix_sigma` (`0.0`–`0.08`, default `0.0`, CausVid tail-ramped prefix micro-uncertainty), `soft_prefix_tail_tokens` (`1`–`16`, default `3`), and an optional `model` (`MODEL`) pass-through input/output (output slot `5`). When `soft_prefix_sigma > 0` on a continuing segment, wire `H3 Continue`'s `model` output to the sampler (or guider / downstream `H3C_ContinuityProtection`): `H3 Continue` attaches a lightweight `OUTER_SAMPLE` wrapper that restores exact carried prefix tokens immediately at sampler exit so `VAEDecode`, `H3C_SeamLatentPolish`, and `H3C_SaveSegment` all see zero prefix drift (`carryErr = 0.0`) and decoded MP4 frames match saved latents (downstream `H3C_ContinuityProtection` cleanly replaces the wrapper without stacking duplicates). When `soft_prefix_sigma == 0.0` or on the first segment, `model` passes through untouched with zero wrapper overhead (and leaving `model` unwired outputs `None`). If `model` is left unwired with `soft_prefix_sigma > 0` and neither `H3C_ContinuityProtection` nor `H3C_SeamLatentPolish` restores the latent before `VAEDecode`, `H3C_SaveSegment` still restores the saved latent on disk (`carryErr = 0.0`) as a save-only fallback, but measures incoming drift first and logs a warning in `notes` when `drift > 1e-3` because the decoded MP4 frames came from drifted prefix tokens.
