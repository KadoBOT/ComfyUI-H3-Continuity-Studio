# Nodes

All **22 registered nodes** appear under the **H3 Continuity** category.

## H3 Timeline

The heart of the pack (`H3C_Timeline`). Draw and edit clips in the Studio; each queued run renders the next clip, bridge, surgical chunk patch, or GPU flatten pass that needs it.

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

Saves the run (`H3C_SaveSegment`) as a clip segment, insertion bridge, surgical chunk/audio patch, or GPU-flattened take (keeping latents for downstream continuity) and rebuilds the full video.

`images`, `audio`, and `guide_frames` are **lazy** (`check_lazy_status()`):

- On **Arm D audio-only range patches**, `H3C_SaveSegment` omits `images` and `guide_frames` so ComfyUI skips `VAEDecode`, upscaling, frame interpolation, and colour grading completely and stream-copies the original clip's video packets.
- When `H3C_Timeline.audio_vae` is wired on an Arm D audio-only run, `H3C_SaveSegment` also omits the workflow's `audio` input and decodes the patched audio latent directly before applying the 20 ms cosine splice.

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

Picks the model the sampler uses for this run (`H3C_ContinuationModel`): `continuation_model` when the Timeline's `segment` carries frames from the clip before (a continuing clip or a bridge), `model` otherwise. Put it between your model chain and the guider, for example with a LoRA meant only for continuations on `continuation_model`. See [Long continuing chains](../continuity/long-chains.md).

| Input | Notes |
| --- | --- |
| `model` | For clips that start fresh or cut. |
| `segment` | From H3 Timeline. |
| `continuation_model` | Optional. Unconnected, every clip uses `model`. |

## H3 Clip LoRA Router

Routes fresh vs. continuing models like **H3 Continuation Model** (`H3C_ClipLoraRouter`) and applies an optional base `LORA_STACK` followed by the active clip's per-box LoRA overrides without mutating the shared base model.

| Input | Type | Notes |
| --- | --- | --- |
| `model` | MODEL | The model for boxes that start fresh or cut. |
| `segment` | H3C_SEGMENT | From H3 Timeline or H3 Continue. |
| `clip` | CLIP, optional | Optional CLIP model for LoRAs that specify `strength_clip`. |
| `continuation_model` | MODEL, optional | The model for continuing boxes. Unconnected: every box uses `model`. |
| `lora_stack` | LORA_STACK, optional | Optional base LoRA stack applied before per-clip overrides. |
| `seam_lora_strength` | float, advanced | Opt-in bundled H3 seam-continuity LoRA strength on continuing boxes (`0`–`2`, default `0.0`). |
| `seam_lora_scoped` | bool, advanced | When `seam_lora_strength > 0`, apply via quantized-safe seam-window-scoped FP32 sidecar hooks instead of global `ModelPatcher` weight patching. |

Outputs: `model` (`MODEL`), `clip` (`CLIP`).

## H3 Continuity Protection

Optional sampling protection (`H3C_ContinuityProtection`) against progressive darkening, warm/green color burn, contrast/saturation creep, shadow crush, and edge halos across continuing chains, same-scene visual-memory cuts, and visual chunk patches (`Veda Sparse Attention` and native dense attention). Feed the chosen sampling `model`, Timeline `latent` and Timeline `segment`; outputs, in order, are `model` (0), `latent` (1), `segment` (2), and explanatory `info` (3). Send the model to the guider, latent to the sampler and **returned segment to Save Segment**. `enabled` defaults on; disabling it returns the original inputs. Existing workflows keep their current behavior until this node is added.

Protection resolves each clip back to its clean scene root—matching continuing clips via a zero-VAE 8×8 RGB framing window and anchoring visual chunk patches (`ai_chunk` and `keyframe_chunk`) directly to the host clip's base segment—stabilizing generated `x0` latents plus carried `video` / `video_audio` references (leaving keyframes and still `@image*` plates unchanged) separately on H3's 1-frame and 4-frame latent phases using upper-clamped channel std and gradient-masked (`flat_mask`) dual-scale 3×3 + 5×5 soft-knee high-frequency damping. `strength` (default `0.70`, `0` disables latent stabilization) scales the correction tapering cleanly over the final quarter of sampling; `mode` selects `"full"` (default: 24-channel mean + std + dual-scale HF), `"photometric"` (3D linear RGB `p95`/`y_p15` subspace only, auto-gating on scene shifts and leaving 21 orthogonal geometry/motion channels untouched), or `"contrast_only"` (free exposure for dark-into-bright pans). `feature_guard` (default `0.55`, `0` disables) adds Veda-compatible mid-late DiT `double_block` spatial HF damping strictly on carried prefix hidden tokens (`~0%` latency overhead); opt-in `tail_noise_aug` (default `0.0`, `0.0–0.30`) injects tapered in-loop Flow-Matching prefix noise with an honest timestep mask when long chains need extra motion vitality. Both normal and denoised outputs restore original carried video and held audio/ending regions bit-identically (`carryErr = 0.0`). Turn off old **Context noise**. `on_context_windows` defaults to `"auto"`, coordinating with **H3 Context Windows** (or ComfyUI's native `MiniMaxH3ContextWindows`) in either node wiring order: single-window clips strip the unused window handler on a local copy so full `x0` stabilization runs, while multi-window clips switch to **windowed protection** (keeping window-aware `feature_guard`, `tail_noise_aug`, `seam_adapter`, and exact carried-prefix restoration active while skipping full-clip `x0` stabilization and `attention_balance`). Set `on_context_windows = "error"` to fail fast with `ValueError` in either wiring order. Protected continuations, visual chunk patches, and `cut_memory` clips cache and lazy-load through **H3 Disk Cache** (keyed on active protection parameters and the clean scene-root anchor stamp/digest, with verified cached receipt validation on Save); **Arm D audio-only patches** (`audio_patch`), **GPU Flatten** passes, fresh `new_scene` + `memory='off'` clips, appearance changes, multi-window `cut_memory` pass-throughs, bridges, replacements, and layers pass through cleanly (ignoring `strength`, `mode`, `attention_balance`, `attention_blocks`, `feature_guard`, `tail_noise_aug`, and `seam_adapter_strength` for disk-cache keys). See [wiring, verified results, and limits](../continuity/long-chains.md#h3-continuity-protection).

Optional `attention_balance` (default 1 = unchanged) and `attention_blocks` (default `31-33, 36-44, 47`) remain available only as an experimental native-attention path (incompatible with Veda sparse attention). See [attention balance](../continuity/long-chains.md#attention-balance).

## H3 Sigmas Tail

Experimental (`H3C_SigmasTail`). Raises the last few noise levels before zero (`BasicScheduler → H3 Sigmas Tail → sampler sigmas`), so a distilled 8-step model settles less fine detail in its final step. Each moved level keeps its ratio to the level above the tail, raised to the power 1 / (1 + `strength`); the first level, the levels above the tail and the final zero stay. With `segment` connected, clips that start fresh or cut keep their schedule. Defaults: `tail_steps` 3, `strength` 0.5; 0 changes nothing.

## H3 Context Windows, H3 Join Chain

For [long clips](../build/long-clips.md). **H3 Context Windows** (`H3C_ContextWindows`) wraps ComfyUI's MiniMax H3 Context Windows (model → model); **H3 Join Chain** (`H3C_JoinChain`) joins saved continuing segments into one latent for refinement (applying an adaptive 4-tick raised-cosine audio crossfade automatically whenever overlaps diverge, and bit-exact slicing otherwise).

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
| `vae_calibrator_strength` | float, advanced | `0.0`–`1.0` step `0.05`, default `0.0` (opt-in bundled `H3LatentRoundtripCalibrator` pre-decode video latent calibration). |

Outputs: `images` (`IMAGE`), `audio` (`AUDIO`), `info` (`STRING`).

## H3 Export Continuous Latent

Streaming scene-aware continuous latent master exporter (`H3C_ExportContinuousLatent`, output node). Partitions saved native segments into contiguous same-scene runs at `cut` / lineage / resolution boundaries, stitches latents per scene, streams Video VAE chunks directly into PyAV in O(1) RAM (standard `ViT3DDecoder`, `Sol-H3-VAE` `NonCausalViT3DDecoder` with automatic VRAM-bounded super-window fallback, or generic `VAE.decode`), decodes scene audio via chunked BigVGAN Halo with bandlimited sinc A/V clock rate-matching, and joins scene cuts with 0-frame video cuts and zero-latency audio de-click. Writes `<name><output_suffix>.mp4` without modifying `manifest.json` or saved takes.

| Input | Type | Notes |
| --- | --- | --- |
| `name` | string | Sequence folder under `output/h3_sequences` (default `"timeline"`). |
| `vae` | VAE | MiniMax H3 Video VAE. |
| `audio_vae` | VAE, optional | MiniMax H3 Audio VAE. Unconnected reuses saved segment waveforms (skipping `film_std5` to avoid double normalization). |
| `crf`, `codec` | int, combo | Quality (`0`–`51`, default `16`) and codec (`auto`, `H.264`, `HEVC`, `ProRes 422`, `ProRes 422 HQ`, `DNxHR`, or `FFV1`). |
| `audio_normalize` | combo | `raw` (default, matches `H3C_ContextAVDecode`) or `film_std5` (single film-wide `max(1, std * 5)`). |
| `first_segment`, `last_segment` | int, optional | Inclusive segment range (`last_segment = 0` exports through the last saved segment). |
| `output_suffix` | string, optional | Sanitized filename suffix inside the sequence folder (default `"_continuous"`). |
| `audio_core_ticks`, `audio_halo_ticks` | int, advanced | BigVGAN Halo chunking (`256` core / `40` halo default). |
| `loop_trim` | bool, advanced | Trim 1 wrap frame on the final scene and apply cyclic loop audio crossfade. |
| `container`, `audio_format` | combo, advanced | Output container and audio codec (`auto` chooses defaults for the selected video codec). |
| `vae_calibrator_strength` | float, advanced | `0.0`–`1.0` step `0.05`, default `0.0` (opt-in bundled `H3LatentRoundtripCalibrator` pre-decode calibration per stitched scene latent; Studio Continuous Export inherits timeline `vae_calibrator_strength` unless overridden). |
| `profile` | combo, advanced | Delivery profile preset (`auto`, `h264_mp4`, `hevc_mp4`, `prores_422_mov`, `prores_422_hq_mov`, `dnxhr_mov`, `ffv1_mkv`). |
| `video_bitrate`, `audio_bitrate` | int, advanced | Target video / audio bitrates in bits/sec (`0` = auto / codec default). |
| `loudness_preset`, `loudness_target_lufs` | combo, float, advanced | ITU-R BS.1770-4 loudness mastering (`off`, `streaming_14`, `podcast_16`, `broadcast_24`, or `custom` with `-36` to `-5` LUFS; `0.0` = unused). |
| `audio_routing`, `generated_gain_db`, `soundtrack_gain_db`, `audio_clip_protection` | combo, float, bool, advanced | Audio bus routing (`replace`, `mix`, `generated_only`), per-bus dB gains (`-60` to `+24`), and soft-knee peak limiting. |
| `export_stems`, `stem_format` | bool, combo, advanced | Export aligned lossless audio stems (`wav` or `flac`) alongside the continuous movie. |
| `export_subtitles`, `subtitle_format`, `subtitle_source`, `subtitle_include_speakers`, `burn_in_captions` | bool, combo, advanced | Paired `.srt`/`.vtt` sidecar export and streaming per-frame Pillow caption burn-in when a timeline is supplied. |
| `in_frame`, `out_frame` | int, advanced | Frame-accurate `[in_frame, out_frame)` range export (`-1` = full sequence). |

When triggered from Studio with a timeline containing clip `speed` or `reverse` edits, preflight warns that retiming is ignored by raw latent decoding and continuous export fails closed unless `allow_ignored_edits=True` is explicitly confirmed.

Outputs: `video_path` (`STRING`), `info` (`STRING`). See [Long continuing chains](../continuity/long-chains.md#continuous-latent-export-halo-av-decode).

## H3 Scene Map

Draws a top-down blocking map with markers, legend, and camera arrow (`H3C_SceneMap`) for still generators or wide-shot blocking. Inputs: `image` (map background in `input/`), `layout` (JSON set by the editor), `megapixels` (default `1.0`, `0` keeps native size), optional `background` (`IMAGE`). Outputs: `image` (`IMAGE`) and `description` (`STRING`). See [Scene maps](../build/scene-maps.md).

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

## Internal and deprecated nodes

- **H3 Story turn** (`H3C_StoryTurn`, dev-only): internal queue-holder node used while local Story writes wait for GPU turn-taking.
- **H3 Story (Deprecated)** (`H3C_Story`): no-op compatibility shim so legacy workflows load and migrate their Story settings into Studio automatically once. Story authoring now lives directly in Studio, driven by `H3C_Timeline.text_generator` or an HTTP endpoint; see [The H3 Story writer](../story/writer.md).
- **H3 Sequence** (`H3C_Sequence`) and **H3 Continue** (`H3C_Continue`): earlier chain-based way of continuing a sequence. Use **H3 Timeline** instead; they remain so old workflows load.
