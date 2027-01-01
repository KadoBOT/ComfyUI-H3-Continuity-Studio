# Changelog

All notable changes to H3 Continuity Studio are recorded here. Versions follow [Semantic Versioning](https://semver.org/).

## [Unreleased]

### Added

- **Magi-2 as a second video model (experimental).** A Timeline can render with Magi-2 through the separate node pack ComfyUI-MAGI2-Mamad: new and continuing clips with sound, takes, trims and the full video, at 24 frames per second. MiniMax H3 stays the default, and its projects and renders don't change. References, visual memory, last frames, Join Bridges, clip layers and edits inside a clip still need H3. Example: `examples/default_workflow_magi2_continuity.json`.

## [3.1.1] - 2026-12-30

### Changed

- **Wave 2 Stitch Hardening (`#543`–`#600`, 56 merged, 2 superseded).**
  - **Continuity, Protection & Latent Physics (`#545`, `#573`–`#575`, `#578`, `#579`, `#581`, `#582`, `#586`)**: Enabled full-tensor `x0` and `h3c_memory` reference stabilization in `H3C_ContinuityProtection` windowed mode (`on_context_windows="auto"`, `#575`), enforced encode-only VAE round-trip calibration on assembled pixel re-encodes (`#582`), anchored freeze-frame and reversed root clips accurately (`#545`, `#574`), enabled prefixless spatial-mask patch protection and overlapping z-order mask compositing (`#579`, `#586`), propagated pre-augmentation denoise masks (`#573`), added a hybrid latent fast path for patched visual memory and still continuity (`#578`), and enforced shared Cast place guards across cut replay (`#581`).
  - **Retiming, Audio Continuity, Bridges, Export & MCP Parity (`#556`, `#563`, `#567`–`#570`, `#572`, `#576`, `#577`, `#580`, `#583`–`#585`, `#587`, `#588`)**: Unified retimed visible spans, frame projection, and time-mapped audio (`#556`, `#568`), tracked rational 40 Hz audio tick phase across continuing chains and routed composited tail/pinned audio through `encode_audio_chunked` (`#576`, `#580`), split video and audio continuity lineage across stack assembly (`#577`), routed edit-bridge audio via stacks and filtered inserting bridges in output spans (`#567`, `#587`), bounded crossfades/J-L cuts to real handles with padded range audio and boundary FCPXML/EDL alignment (`#572`, `#583`, `#588`), aligned GPU Flatten and continuous export delivery/retiming preflight (`#563`, `#570`), ported `splitClipAt` parity and unified post-mutation reconciliation into `h3_timeline_edit` (`#584`, `#585`), and extracted shared Python/JS clip-annotation rebasing (`#569`).
  - **Studio UI, Accessibility, LoRAs & Performance (`#543`, `#544`, `#546`–`#554`, `#557`–`#562`, `#566`, `#571`, `#594`, `#597`, `#600`)**: Extracted shared LoRA loading/validation and `H3C_ClipLoraRouter` ranking across single-clip and bulk inspectors (`#571`, `#597`), exposed the verified continuity weight catalog and VRAM estimation in Studio (`#594`, `#600`), shipped WCAG 2.2 upgrades (centralized `forced-colors` tokens & audit `#554`, SC 2.5.3 Label-in-Name guardrail `#553`, keyboard-accessible Stage annotations `#557`, `LibraryManager` focus & live-region status `#560`, prompt presets popover focus trap `#546`, Feature Wizard slate link contrast `#548`), and hardened performance/lifecycle across `H3C_DiskCache`, `SequencePlayer`, track indexing, bulk edits, spatial masks, `TakeIndex`, batch cancellation, and quarantined media deletes (`#543`, `#544`, `#547`, `#549`–`#552`, `#558`, `#559`, `#561`, `#562`, `#566`).
  - **Training, Dataset & Packaging Pipelines (`#564`, `#589`–`#593`, `#595`, `#596`, `#598`, `#599`)**: Added direct safetensors slicing, isolated frozen photometric projector loading, noguide pair leakage removal, full active manifest collection, `latent_is_full_clip` persistence, shared regression/smoke gates, fail-closed artifact provenance packaging, preemption-safe DiT LoRA checkpoint resume, and Pass 2 lineage recovery.

### Fixed

- **Expanded Timeline Visual Camera Picker (`644cc158`).** Keeps the Visual Camera Picker modal open when triggered from the Expanded Timeline view.
- **Post-Wave-2 Python, UI & Browser Audit Fixes.** Resolved host ComfyUI Python regressions surfaced after Wave 2 (guarded `carried_audio_source_start` access, `_SEQUENCE_EXECUTOR` stale-media cleanup routing, and chunked encode, retiming, delivery, join-bridge, and RAM-isolated test alignment); kept `PromptFormPanel`'s `Discard draft` button mounted so inline draft validation errors surface it immediately; widened the shared LoRA `CLIP` strength input so the `"Optional"` placeholder renders without clipping; refreshed stale `README.md` Context Windows and `web/h3c_chain_settings.mjs` encode-only VAE calibrator copy; updated `compact_perf_regression.py`, `prompt_forms.py`, `studio_tracks.py`, and `studio_workspace_capture.py` to honor `PLAYWRIGHT_CHROMIUM_EXECUTABLE` and match current Studio tabs, Undo Toast, and structured prompt controls; and switched `tests/browser/library_manager_focus_and_live_region.py` to `ThreadingHTTPServer` (`e8cafbff`).

## [3.1.0] - 2026-12-30

> **H3 Continuity Studio 3.1.0 — Unified Continuity, Colab-Trained `.safetensors` Weights, Wave 1 Stitch Polish (`#517`–`#542`) & Full NLE AI Video Editor (`#197`–`#231`)**: unifies all 35 v3.1 continuity, latent-physics, audio-stability, and NLE editing workstreams plus all 26 Wave 1 Stitch PRs into a single stable release (`29` `H3C_*` ComfyUI V3 nodes, `82` `h3_*` MCP tools, `134` classified HTTP routes, `8` shipped skills, `3` bundled Colab-trained `.safetensors` weights, and a ready-to-run `examples/default_workflow_v3.1.0_rc1_continuity.json`).

### Executive Summary & What to Expect

- **Non-`new_scene` Continuity (`continue`, `cut`, `edit`/`flf2va`/`insert` bridges, layers & patches) vs `v3.0.0`**:
  - Eliminates `CFG = 1` same-scene subject pop-ins, off-screen cast teleportation, camera-axis flips, exit-velocity freezes, and seam lighting/audio clicks through a persistent **Scene Entity Spatial Ledger** (`#201`), **Live On-Set Presence Pillbar** (`#199`), **Cast Recency & Same-Scene Cut Reference Caps** (`#202`), **180° Line-of-Action & Eyeline Director** (`#215`), **Phase-Aware Kinematic Velocity & FreeInit Seam Prior** (`#204`), **Veda-Compatible Context-Contrastive STG (`hybrid`)** (`#213`), **Pre-Render Continuity Preflight** (`#223`), **Seam A/B Split-Wipe Inspector** (`#198`), **1-Click Fix Disconnected Join** (`#197`), and **Motivated Cutaway / B-Roll Seam Cover** (`#228`).
- **20–50+ Clip Multi-Scene Stability (`Scene A -> Scene B -> Scene A`) vs `v3.0.0`**:
  - Prevents progressive multi-hop 24-channel Video VAE blur, contrast collapse, CIELAB color drift, corner vignette build-up, `HH1` high-frequency crackle, 5-token Phase-0 pulsing, and 40 Hz BigVGAN audio hiss across long multi-scene timelines using **`memory="framepack"`** (`O(1)` 6-token hierarchical memory pyramid, `#211`), **Multi-Scene Location Root Anchor Bank** (`#210`), **2-Level Haar Wavelet Sliced-Wasserstein OT & Vignette/Crackle Stabilizer (`mode="wavelet_ot"`)** (`#217`), **Online Test-Time `H3C_SceneMemoryLoRA`** (`#206`), **CausVid Soft-Prefix & 21-D Nullspace Drift Damper** (`#220`), **5-Token Phase-0 Notch & Zero-Phase RTS Deflicker** (`#224`), **40 Hz BigVGAN Audio Latent Stabilizer & Scene Room-Tone** (`#227`), **Multi-Clip Identity Consistency Matrix & CUSUM Drift Detector** (`#230`), and **Scene-Locked CIELAB Color Match + ITU-R BS.1770-4 `-14 LUFS` Mastering** (`#222`).
- **Colab-Trained `.safetensors` Weights & First-Class ComfyUI V3 Nodes (`#231`)**:
  - Ships three compact Colab-trained `.safetensors` bundles under `h3_continuity/weights/` exposed via **`H3C_LearnedContinuity`** (*H3 Learned Continuity (Colab Weights)*: `CalibratedVAEWrapper` inverse round-trip calibrator + seam-scoped Rank-4 DiT attention LoRA) and **`H3C_SeamLatentPolish`** (*H3 Seam Latent Polish*: post-sampler 6-token kinematic/appearance transition adapter + RTS phase deflicker + 40 Hz audio drift stabilizer).
- **Full NLE AI Video Editor UX**:
  - Upgrades Classic Studio and Expanded Timeline with **`J`/`K`/`L` shuttle, `[`/`]` cut-jump, `P` seam-loop & `?` Command Palette** (`#207`), **Multi-Take A/B Sync Compare** (`#200`), **Interactive Transcript Paper-Edit & SRT/VTT Export** (`#209`), **Bidirectional AI Generative Extend (Head & Tail)** (`#212`), **Musical Beat-Grid & J/L-Cut Split-Edits** (`#214`), **`Shift+F` Match-Frame & 1-Click Playhead Continuity Capture** (`#218`), **Continuity Contact Sheet & Storyboard HTML Report** (`#221`), **Zero-GPU Rough-Cut Pacing Advisor** (`#226`), **Checkpoint Visual Diff & Selective Cherry-Pick Restore** (`#229`), **Continuity Health Sparklines** (`#205`), and **Non-Destructive `.fcpxml` / `.otio` / `.edl` / `.zip` NLE Interchange Export** (`#216`).
- **Backward Compatibility & Zero-VAE `carryErr == 0.0` Guarantee**:
  - **Default-safe**: Existing `.h3c` projects, saved sequence manifests, and `v3.0.3` workflows load with **zero forced migrations** (preserving positional `widgets_values` prefixes across existing nodes) and keep `v3.0.x` defaults unless new modes (`wavelet_ot`, `framepack`, `stg_mode`, `soft_prefix_sigma`, `freenoise_window`, sequence mastering, or the new Colab `.safetensors` nodes) are enabled or `examples/default_workflow_v3.1.0_rc1_continuity.json` is loaded.
  - **Bit-exact carry invariant (`carryErr == 0.0`)**: Every continuation adapter, wavelet OT step, phase/RTS deflicker, seam transition smoother, and 40 Hz audio stabilizer strictly freezes carried prefix tokens (`:ctx_tok`), pinned ending tokens (`gen_end:`), and carried audio ticks (`audio_pin`), maintaining exact zero-VAE splice continuity and `H3C_ContinuityProtection` receipt verification end-to-end.

---

### Added

#### 1. Colab-Trained `.safetensors` Weights & New ComfyUI V3 Nodes (`29` Nodes Total)
- **Colab-Trained MiniMax H3 Continuity `.safetensors` Suite (`h3_continuity/learned_continuity.py`, `h3_continuity/weights/*.safetensors`) (#231).** Bundles three trained weight artifacts trained on multi-hop MiniMax H3 24-ch Video VAE (`EncoderFCN3D` + 36-layer `ViT3DDecoder`) rollouts and 50-block `MiniMaxH3Model` DiT continuation windows:
  - `h3_vae_roundtrip_calibrator_v1.safetensors`: `PhasePhotometricProjector` (per-phase `t % 5` 24-ch -> RGB/CIELAB projector with 21-D geometry/motion nullspace-preserving Tikhonov pseudoinverse) + `H3LatentRoundtripCalibrator` (`CalibratedVAEWrapper` compensating multi-hop Video VAE encode blur, contrast decay, and CIELAB drift while leaving `decode()` untouched).
  - `h3_seam_continuity_lora_v1.safetensors`: Standard ComfyUI-format Rank-4 H3 DiT continuation LoRA across attention blocks `(20, 24, 28, 32, 36, 40, 44, 47)`, supporting both global `comfy.sd.load_lora_for_models` patching and quantized-safe `seam_scoped=True` FP32 sidecar hooks active strictly across continuing clips' post-carry seam window (leaving Clip 1 bit-identical).
  - `h3_seam_transition_adapter_v1.safetensors`: `H3SeamTransitionAdapter` low-rank phase-aware kinematic and appearance transition smoother across post-guide `[ctx_tok : ctx_tok + 6]` tokens with strict `carryErr == 0.0`.
- **`H3C_LearnedContinuity` & `H3C_SeamLatentPolish` ComfyUI V3 Nodes (`h3_continuity/learned_continuity.py`, `h3_continuity/disk_cache.py`, `h3_continuity/extension.py`, `examples/h3c_reference_all_nodes_studio.json`, `examples/default_workflow_v3.1.0_rc1_continuity.json`).** Exposes the Colab-trained `.safetensors` weights as first-class ComfyUI V3 (`io.ComfyNode`) nodes with deterministic `H3C_DiskCache` graph-hash descriptors (`learned_continuity_cache_descriptor`, `seam_polish_cache_descriptor`), automatic `ProtectionReceipt` chain continuity and spatial-lock preservation into `H3C_SaveSegment`, and full 29-node reference workflow & wizard catalog parity.
- **Online Test-Time Low-Rank Scene Memory LoRA Bank — `H3C_SceneMemoryLoRA` (`h3_continuity/scene_lora.py`, `h3_continuity/extension.py`) (#206).** Adds `H3C_SceneMemoryLoRA` (*H3 Scene Memory LoRA*): performs fast online Rectified-Flow test-time low-rank adaptation (`rank=4`, `steps=6`, `blocks="24-44"`) on each scene/location root segment, caches `.safetensors` scene anchors under `<sequence>/scene_anchors/`, and hot-swaps matching scene weights across `Scene A -> Scene B -> Scene A` with `0` extra context tokens and `O(1)` VRAM.

#### 2. Latent Physics, Long-Chain Anti-Degradation & Multi-Scene Protection
- **Warm-Halo Paired Bias-Cancelled Latent Handover & Seam Reset/Pop Detectors (`h3_continuity/latent_handover.py`, `h3_continuity/latents.py`, `h3_continuity/seam_checks.py`, `h3_continuity/story_check.py`) (#203).** Cancels systematic 3D-VAE boundary encode bias across warm-halo handover frames and adds automated seam background-reset and sudden-object-pop vision/latent detectors.
- **Phase-Aware Kinematic Velocity Handover & FreeInit Seam Prior (`h3_continuity/trajectory_carry.py`, `h3_continuity/conditioning.py`, `h3_continuity/timeline_node.py`) (#204).** Extrapolates H3 `(1, 4, 4, 4, 4)` phase-aware optical/latent velocity across continuation boundaries and seeds post-carry low-frequency priors so fast camera pans and moving subjects never stall at clip seams.
- **RIFLEx Temporal RoPE Extrapolation & Surgical Overlap Seam Refiner (`h3_continuity/riflex.py`, `h3_continuity/seam_refiner.py`, `h3_continuity/windows.py`, `h3_continuity/long_merge.py`) (#208).** Adds optional RIFLEx intrinsic frequency extrapolation (`riflex_extrapolation`: `"off"` | `"auto"` | `"on"`) on `H3C_ContextWindows` for ultra-long single clips (>362 frames) without temporal repetition, plus phase-aligned overlap seam refinement on `H3C_JoinChain`.
- **Multi-Scene Location Root Anchor Bank & Bridge/Layer Continuity Protection (`h3_continuity/anchor_bank.py`, `h3_continuity/protection.py`) (#210).** Indexes canonical root latents per normalized scene/location key so returning to `Scene A` after `Scene B` anchors directly against `Scene A`'s pristine root rather than `Scene B` or a degraded intermediate hop, and extends `H3C_ContinuityProtection` coverage to bridges and multi-angle layers.
- **FramePack `O(1)` Hierarchical Memory Pyramid & Milestone Planner (`h3_continuity/framepack_memory.py`, `h3_continuity/visual_memory.py`, `h3_continuity/timeline_node.py`) (#211).** Adds `memory="framepack"`, packing geometric milestone anchors (`1 + 2 + 3 = 6` latent tokens max regardless of whether a sequence has 5 or 50 clips) so Qwen3-VL + H3 DiT retain long-horizon identity and set memory at constant `O(1)` token and VRAM cost.
- **Veda-Compatible Context-Contrastive Spatio-Temporal Guidance (STG) (`h3_continuity/continuity_stg.py`, `h3_continuity/nodes.py`) (#213).** Upgrades `H3C_ContinuationModel` with `stg_scale`, `stg_mode` (`"context_contrast"` | `"temporal_skip"` | `"hybrid"`), `stg_blocks` (default `"28"`), `stg_start`, and `stg_end`, providing `CFG = 1` positive-vs-perturbed guidance that repels unanchored hallucinations and sharpens motion continuity without doubling full-step cost.
- **2-Level Orthonormal Haar Wavelet Sliced-Wasserstein OT & Vignette/Crackle Stabilizer (`h3_continuity/wavelet_ot.py`, `h3_continuity/protection.py`) (#217).** Adds `mode="wavelet_ot"` to `H3C_ContinuityProtection`, separating 2-level Haar low-frequency illumination (`LL2`) from mid-band detail and `HH1` high-frequency noise to perform distribution-exact Sliced-Wasserstein Optimal Transport, radial corner vignette equalization, and `HH1` crackle damping.
- **Phase-0 Causal 3D-VAE Overlap-Add Streaming Fusion & Seam Chromatic Continuity (`h3_continuity/vae_streaming_fusion.py`, `h3_continuity/continuous_decode.py`) (#219).** Aligns `H3C_ContextAVDecode` and `H3C_ExportContinuousLatent` chunk boundaries to H3 5-token Phase-0 cycles with raised-cosine causal warm-halo overlap-add pixel fusion and seam chromatic matching.
- **CausVid Soft-Prefix Uncertainty Conditioning & 21-D Nullspace Subspace Drift Damper (`h3_continuity/soft_prefix_subspace.py`, `h3_continuity/nodes.py`, `h3_continuity/protection.py`, `h3_continuity/timeline_node.py`) (#220).** Adds optional `soft_prefix_sigma` / `soft_prefix_tail_tokens` tail noise conditioning during denoising (Teaching-Forcing gap mitigation) with exact bit-accurate prefix restoration before save (`carryErr == 0.0`), paired with a 21-D orthogonal nullspace drift damper integrated with `H3C_ContinuityProtection`.
- **5-Token Phase-0 Pulse Notch & Zero-Phase RTS Photometric Deflicker (`h3_continuity/latent_deflicker.py`, `h3_continuity/long_merge.py`) (#224).** Eliminates 17-frame / 5-token Phase-0 keyframe exposure pulsing and slow luminance drift inside the 3D linear-RGB latent subspace via a forward-backward Rauch-Tung-Striebel (RTS) Kalman smoother while leaving all 21 orthogonal geometry/motion dimensions and frozen carry tokens untouched.
- **Phase-Stratified H3 FreeNoise Long-Video Noise Rescheduler (`h3_continuity/freenoise.py`, `h3_continuity/nodes.py`, `h3_continuity/windows.py`) (#225).** Adds phase-preserving (`t % 5`) local window shuffle rescheduling (`freenoise_window`) across long multi-window and multi-clip continuations to keep background texture noise coherent over 30–60+ second shots.
- **40 Hz BigVGAN Audio Latent Drift Stabilizer & Scene Room-Tone Continuity (`h3_continuity/audio_continuity.py`, `h3_continuity/latents.py`, `h3_continuity/media.py`) (#227).** Stabilizes 40 Hz audio latent spectral tilt, DC offset, and high-frequency hiss accumulation across multi-hop continuations while synthesizing phase-continuous scene room-tone floors across cuts and gaps.

#### 3. Non-`new_scene` Anti-Pop-In Guards, Spatial Directing & Mastering
- **1-Click Fix Disconnected Join Diagnostic & Repair Assistant (`web/h3c_join_repair.mjs`, `web/h3c_check.mjs`) (#197).** Diagnoses broken or jarring joins (missing visual memory, mismatched exposure/framing, abrupt motion cuts, unbridged jump cuts) and offers ranked 1-click repairs (switch join/memory mode, insert/edit FLF2VA bridge, inject continuity anchor, or queue surgical seam patch).
- **Live On-Set Continuity Presence Pillbar & Same-Scene Teleport Linter (`web/h3c_continuity_presence.mjs`, `web/h3c_expanded_timeline.mjs`) (#199).** Displays real-time on-set cast, prop, and location presence pills above the active clip composer and warns before rendering whenever a same-scene clip silently drops an established character, teleports wardrobe/props, or introduces an unreferenced `<Subject N>`.
- **Persistent Scene Entity Spatial Continuity Ledger & `CFG=1` Occupancy Guard (`h3_continuity/entity_continuity.py`, `h3_continuity/story_writer.py`, `h3_continuity/h3_prompt_compile.py`) (#201).** Tracks per-scene character screen-side (`left`/`center`/`right`), facing direction, posture, held props, and exit state across beats and structured `prompt_spec` compilations so `CFG = 1` prompts maintain consistent stage geography without negative-prompt leakage.
- **180° Line-of-Action, Eyeline Match & Shot/Reverse-Shot Director (`h3_continuity/cinematography_continuity.py`, `h3_continuity/scene_maps.py`, `web/h3c_eyeline_axis.mjs`) (#215).** Adds interactive 180° camera-axis visualization, automatic line-of-action crossing warnings, eyeline-match left/right screen validation, and 1-click Shot / Reverse-Shot / Over-the-Shoulder camera rig pairing in Scene Map.
- **Scene-Aware CIELAB Color Matching & ITU-R BS.1770-4 LUFS Mastering (`h3_continuity/sequence_mastering.py`, `h3_continuity/timeline_api/service.py`, `h3_continuity/nodes.py`, `web/h3c_sequence_player.mjs`) (#222).** Adds optional master export & preview mastering across both native and managed targets with scene-grouped Reinhard/quantile CIELAB color matching, seam micro-declicking, per-clip dialogue/ambience balancing, and true-peak-limited ITU-R BS.1770-4 integrated loudness normalization (`-14 LUFS` streaming / `-23 LUFS` broadcast / `-27 LUFS` cinema).
- **Pre-Render Batch Continuity Preflight Guard & 1-Click Auto-Fix (`h3_continuity/continuity_preflight.py`, `h3_continuity/batch_plan.py`, `web/h3c_continuity_preflight.mjs`, `web/h3c_batch_render.mjs`, `mcp_adapter/src/h3c_mcp/jobs.py`) (#223).** Runs an instant zero-GPU continuity preflight before `Render all` / batch runs—catching unanchored same-scene continuations, missing cast `@image` bindings, 180° axis flips, `CFG = 1` negative-phrasing traps, and duration/carry conflicts—with 1-click batch auto-fix and `preflight_warnings`/`preflight_summary` forwarded on MCP `h3_plan_video`.
- **Multi-Scene Identity Consistency Matrix, CUSUM Drift Change-Point Detector & Memory Anchor Recommender (`h3_continuity/identity_consistency.py`, `h3_continuity/routes.py`, `web/h3c_continuity_sheet.mjs`, `mcp_adapter/`) (#230).** Computes a cross-clip cast & location similarity matrix across 20–50+ clips via `POST /h3c/timeline/identity-matrix`, pinpoints exact gradual-drift onset clips via Cumulative Sum (CUSUM) change-point detection, surfaces interactive diagnostics and 1-click undo-safe **Pin Anchors** in Studio's **Continuity sheet -> Identity Consistency Matrix** tab, and exposes read-only MCP tool `h3_continuity_identity_matrix`.

#### 4. Full NLE AI Video Editor UX & Timeline Interchange
- **Seam A/B Split-Wipe, Onion-Skin & ΔLuma Frame Inspector (`web/h3c_seam_inspector.mjs`, `web/h3c_overlap_inspector.mjs`, `web/h3c_timeline_editor.mjs`) (#198).** Inspects exact outgoing-tail vs incoming-head boundary frames across any clip join or bridge with draggable A/B split-wipe, 50/50 onion-skin blend, pixel-difference ΔLuma heatmap, and frame-accurate trim nudging.
- **Multi-Take A/B Sync Compare & Split-Wipe Player (`web/h3c_take_compare.mjs`, `web/h3c_takes.mjs`) (#200).** Launches frame-locked side-by-side or draggable split-wipe video playback between any two archived takes (or active take vs candidate patch) with instant audio soloing and 1-click **Promote take**.
- **Timeline Continuity Health Badges & Exposure/Drift Sparklines (`web/h3c_continuity_badges.mjs`, `web/h3c_timeline_editor.mjs`) (#205).** Renders compact per-clip luminance/CIELAB drift sparklines and color-coded seam health badges directly on timeline clip cards.
- **NLE Shuttle, Cut-Jump, Seam-Loop (`P`) & Command Palette (`?`) (`web/h3c_shortcuts_modal.mjs`, `web/h3c_transport.mjs`, `web/h3c_sequence_player.mjs`, `web/h3c_studio.mjs`) (#207).** Adds industry-standard `J`/`K`/`L` multi-speed shuttle (`-4x..+4x`), `[`/`]` previous/next cut jumping, **`P` Seam-Loop** (2-second pre/post roll loop around the nearest join), and a searchable **`?` / `Ctrl+K` Command Palette & Keyboard Shortcuts modal**.
- **Interactive Transcript Paper-Edit, Word-Seek & SRT/VTT Export (`web/h3c_transcript_panel.mjs`, `web/h3c_audio_lanes.mjs`) (#209).** Turns timed-text/Whisper dialogue lanes into an interactive word-level transcript editor: click any word to seek the playhead, select text spans to set clip `[In, Out]` trims or surgical audio/video patches ("paper-edit"), and export broadcast `.srt` / `.vtt` captions.
- **Bidirectional AI Generative Extend — Head & Tail (`h3_continuity/generative_extend.py`, `h3_continuity/timeline_api/routes.py`, `h3_continuity/timeline_api/operations.py`, `h3_continuity/timeline_node.py`, `h3_continuity/batch_plan.py`) (#212).** Non-destructively extends any rendered clip's tail (forward continuation) or head (reverse-anchored lead-in) by H3-grid frame increments via `POST /h3c/api/v1/projects/{project_id}/clips/{clip_id}/extend`, native `H3C_Timeline` execution, and MCP `h3_timeline_edit` (`extend_clip`) without losing existing takes or downstream sync (`carryErr == 0.0`).
- **Musical Beat-Grid Ruler Markers, Beat Conform & Non-Destructive J/L-Cut Split-Edits (`h3_continuity/audio_tracks.py`, `web/h3c_beat_edit.mjs`, `web/h3c_audio_lanes.mjs`, `web/h3c_overlap_inspector.mjs`) (#214).** Renders soundtrack beat/downbeat markers on the timeline ruler with 1-click **Snap cuts to beats** conform, and supports independent audio/video split-edit offsets (**J-cuts** where incoming audio leads picture, and **L-cuts** where outgoing audio trails under incoming picture).
- **Consolidated Non-Destructive NLE Timeline Interchange Export (`h3_continuity/nle_interchange.py`, `h3_continuity/nle_export.py`, `h3_continuity/routes.py`, `web/h3c_export_modal.mjs`, `mcp_adapter/`) (#216).** Unifies NLE export on the canonical FCPXML 1.11 projection engine—including trims, retiming, disabled clips (`#533`), volume keyframes (`#531`), bridges, video layers, J/L-cut audio offsets, soundtrack lanes, captions, and continuity markers—to Final Cut Pro **`.fcpxml`**, OpenTimelineIO **`.otio`**, CMX 3600 **`.edl`**, or a self-contained **`.zip` media + project bundle**, exposed in **Export -> NLE Interchange**, `POST /h3c/timeline/export/interchange` (`h3_export_interchange`), and `POST /h3c/timeline/export-nle` (`h3_timeline_export_nle`).
- **NLE `Shift+F` Match-Frame & 1-Click Playhead Continuity Frame Capture (`web/h3c_frame_capture.mjs`, `web/h3c_sequence_player.mjs`, `web/h3c_studio.mjs`) (#218).** Pressing **`Shift+F`** jumps from any sequence playhead frame to the exact source clip, take, and local frame offset, with 1-click capture to **Cast reference**, **Picture (`@image17+`)**, **First/Last endpoint frame**, or **Fix Still Frame patch**.
- **Continuity Contact Sheet, Pinned Scene-Root Drift Rail & Storyboard HTML Report (`web/h3c_continuity_sheet.mjs`, `web/h3c_check.mjs`) (#221).** Adds a full-sequence First/Mid/Last thumbnail contact sheet with a pinned Scene-Root comparison rail (`ΔE` CIELAB badges per hop), integrated **Identity Consistency Matrix** tab, and 1-click self-contained printable HTML storyboard export.
- **Zero-GPU AI Rough-Cut Pacing & Trim Advisor (`h3_continuity/pacing_rough_cut.py`, `web/h3c_rough_cut_advisor.mjs`, `web/h3c_expanded_timeline.mjs`) (#226).** Analyzes shot durations, exit/entry motion energy, dialogue pauses, and soundtrack beat alignment on CPU to flag dead-air heads/tails and rhythm stalls with non-destructive 1-click **Apply recommended trims**.
- **Motivated Cutaway, Reaction & B-Roll Seam-Cover Layer Assistant (`h3_continuity/cutaway_broll.py`, `h3_continuity/timeline_node.py`, `web/h3c_cutaway_assistant.mjs`, `web/h3c_timeline_editor.mjs`) (#228).** Generates context-aware reaction shots, insert details, or B-roll video layers straddling tough dialogue edits or seam repairs while keeping the base clip's underlying lip-sync and soundtrack timing locked.
- **Checkpoint Visual Diff & Selective Cherry-Pick Restore Inspector (`h3_continuity/checkpoint_diff.py`, `h3_continuity/routes.py`, `web/h3c_checkpoint_diff.mjs`, `web/h3c_studio.mjs`, `mcp_adapter/`) (#229).** Compares any saved project checkpoint against current Studio state (`POST /h3c/projects/{id}/checkpoints/{cid}/diff`) and selectively cherry-pick restores individual clips, cast members, story bible sections, or bridges (`POST /h3c/projects/{id}/checkpoints/{cid}/cherry-pick`) in Studio UI and MCP `h3_checkpoints` (`action="diff"` / `"cherry_pick"`).

#### 5. Wave 1 Stitch Polish (`#517`–`#542`)
- **Workspace Cast Library, Portable `.h3c-archive.zip` Backups & SRT/WebVTT Subtitle Import (`#532`, `#535`, `#537`).** Adds persistent workspace Cast asset management (`h3_list_cast_assets`, `h3_save_cast_asset`, `h3_delete_cast_asset`, `h3_import_cast_assets`), self-contained `.h3c-archive.zip` project backup/restore (`h3_project_export_archive`, `h3_project_import_archive`), and UTF-8 `.srt`/`.vtt`/Whisper JSON import (`h3_import_subtitles`).
- **Non-Destructive Clip Disable (`D`), Per-Clip Audio Volume Keyframes, Support Diagnostics & Studio UX Polish (`#517`–`#542`).** Adds unified `D` clip/audio/bridge/patch disable toggles (`#533`), clip-local audio `volume_keyframes` (`#531`), redacted diagnostics bundle export (`#529`), List|Grid Takes toggle (`#528`), Slots sidebar auto-reveal (`#520`), VRAM-fit continuous decode guarding (`#539`), and `H3C_DiskCache` LoRA/skip-is-changed hardening (`#538`).

### Fixed

- **Cast Recency, Continuation Scoping, Cut Reference Caps & Scene-Map Persistence (`h3_continuity/visual_memory.py`, `h3_continuity/scene_maps.py`) (#202).** Prioritizes most-recent same-scene appearances in `cast` visual memory, prevents cross-scene reference bleed across `new_scene` boundaries, caps redundant reference slots on `cut` joins so Qwen3-VL prompt budgets stay crisp, and persists Scene Map camera/subject placements reliably across reloads.
- **RC.1 Phase 3 Backend, Continuity, Cache & WCAG 2.2 UI Audit Fixes (`h3_continuity/`, `web/`, `mcp_adapter/`).** Restored exact v3.0.3 positional `widgets_values` prefixes across existing nodes with automated schema guardrails; fixed `H3C_SeamLatentPolish` spatial-lock pixel preservation (`max_abs_diff == 0.0`); fixed `H3C_DiskCache` stale cache descriptors on `H3C_LearnedContinuity` and `H3C_SceneMemoryLoRA`; wired `soft_prefix_sigma > 0` + `SubspaceDriftDamper` into `H3C_ContinuityProtection` and `H3C_SaveSegment`; updated `h3_continuity/weights/manifest.json` `compatible_nodes` for RC.1 nodes; added SQLite `503` error handling across NLE export, identity-matrix, and checkpoint diff/cherry-pick routes; unified all 16 RC.1 Studio panels onto `web/h3c_theme.mjs` design tokens and native `<dialog>` focus traps with zero live `axe-core` WCAG 2.2 violations (eliminating Clip Inspector overflow, Take Compare `Tab` hijack, single-char shortcut SC 2.1.4 conflicts, and duplicate top-bar/shortcuts controls).
- **RC1 Visual Continuity Audit Seam & Mastering Fixes (`h3_continuity/wavelet_ot.py`, `h3_continuity/learned_continuity.py`, `h3_continuity/latent_deflicker.py`, `h3_continuity/sequence_mastering.py`, `h3_continuity/media.py`).** Eliminated every visual join regression isolated during live A/B GPU seam forensics across `continue` and same-scene `cut(framepack)` joins:
  - **`H3C_ContinuityProtection` (`mode="wavelet_ot"`)**: Scoped radial corner vignette equalization strictly to `same_shot=True` continuations (stopping corner brightening on close-up cuts), added a one-sided 21-D orthogonal nullspace (`ker(A^T)`) variance/mean drift guard that preserves exact `< 1e-5` invariance on undrifted latents while preventing ViT3D exposure/hue swings, fixed seam feather ramp (`frac = 0.0` at `idx = 0`), and tempered `cut_memory` single-frame pooling (`0.55x`).
  - **`H3C_LearnedContinuity` (`CalibratedVAEWrapper`) & `H3C_SeamLatentPolish` (`H3SeamTransitionAdapter` + `phase_deflicker`)**: Bypassed single-frame `T < 2` encodes in `CalibratedVAEWrapper` so `MiniMaxH3AddGuide` continuation guides, first/last stills, and `minimaxH3Seamless_v10_fp16` Anime Seamless VAE frames are never dark-shifted; fixed cross-phase (`Phase-1 - Phase-0`) velocity subtraction and added a cosine composition-continuity spatial gate in `H3SeamTransitionAdapter` to eliminate double-exposure seam ghosting; added `phase0_baseline="auto"` in `latent_deflicker.py` so native H3 Phase-0 encoding offset (`~-0.048`) is preserved instead of biasing carried prefixes.
  - **`sequence_mastering.py` (`scene_lock`) & `media.py` (BT.709 seam-blend roundtrip)**: Preserved low-key shadow quantile knots (`q = 0.10..0.25`) in `fit_monotone_pchip_lut`, and replaced `libswscale` `yuv420p <-> rgb24` floor-truncation in `_frame_to_rgb` / `_rgb_to_frame` with exact float32 BT.709 limited-range `yuv420p <-> sRGB` conversion, eliminating the `-1.2` luma dip on the 3 seam-blended tail frames before every continuation join and across `scene_lock`-graded clips.
- **Library Folder Managed Disclosures & Project Settings Toggle Preservation (`web/h3c_library_manager.mjs`, `web/h3c_studio.mjs`).** Preserves user-expanded/collapsed folder `<details>` disclosure states across Library refreshes and keeps the Studio **Project settings** drawer toggle state synchronized across tab switches and modal dismissals.
- **Overlay Modal Capture Keyboard Isolation (`web/h3c_shortcuts_modal.mjs`, `web/h3c_studio.mjs`).** Scopes `ShortcutsModal` window capture `keydown` listeners strictly to open state and preserves Studio undo/redo shortcut trapping while `NleExportModal` is active.

---

### Step-by-Step Testing & Validation Guide

#### 1. Load & Verify `examples/default_workflow_v3.1.0_rc1_continuity.json` in ComfyUI
1. Confirm your existing `user/default/workflows/default_workflow.json` is completely untouched; open **`examples/default_workflow_v3.1.0_rc1_continuity.json`** in ComfyUI.
2. Pan to the emerald group **`"v3.1.0-rc.1 — Colab Safetensors & SOTA Continuity Stack"`** and read node `[10300]` (*MarkdownNote*).
3. Queue Clip 1 (fresh clip) and Clip 2 (`continue` clip) in H3 Studio, then inspect the four `PreviewAny` monitor nodes at the bottom of the group:
   - **`[10306] Learned Continuity info`** (`[10301] H3C_LearnedContinuity`): verify `vae=CalibratedVAEWrapper(h3_vae_roundtrip_calibrator_v1.safetensors, blend=1.00); model=patched(h3_seam_continuity_lora_v1.safetensors, strength=0.65, mode=seam_scoped)`. (Note: node `[10305] LoadLoraModel` in the LoRA stack also lists `minimax-h3\h3_seam_continuity_lora_v1.safetensors` with `enabled=False` for manual override inspection without double-patching.)
   - **`[10307] Scene Memory LoRA info`** (`[10303] H3C_SceneMemoryLoRA`): verify online TTT scene anchor `.safetensors` training/cache hit under `<sequence>/scene_anchors/` (`rank=4`, `steps=6`, `blocks=24-44`).
   - **`[10308] Continuity Protection info`** (`[9858] H3C_ContinuityProtection`): verify `mode=wavelet_ot` active on Clip 2+ with Location Root Anchor Bank resolution and zero save-guard drift warnings.
   - **`[10309] Seam Latent Polish info`** (`[10304] H3C_SeamLatentPolish`): on Clip 2+, verify `seam_adapter(h3_seam_transition_adapter_v1.safetensors, strength=0.60, ctx_tok=...)`, `phase_deflicker(strength=0.35, ...)`, `audio_stabilizer(strength=0.50, ...)`, and `(carryErr=0.0)`.

#### 2. Test Non-`new_scene` Anti-Pop-In & Seam Repair
1. **Live On-Set Presence Pillbar (`#199`)**: Select Clip 2 (`continue` or `cut` in the same scene). Check the Presence Pillbar above the prompt composer—remove a present cast member's mention or add an unanchored character and confirm the live same-scene teleport/drop warning pill appears with a 1-click fix.
2. **180° Axis & Eyeline Director (`#215`)**: Open **Scene Map** on a two-character dialogue scene, toggle the **180° Line of Action** overlay, try placing Clip 2's camera across the axis (confirm the axis-crossing warning), and click **Pair Reverse-Shot** to auto-align eyelines.
3. **Batch Continuity Preflight (`#223`)**: Click **Render all** on a multi-clip timeline with an intentional issue (e.g., missing cast reference on a `cut` clip) and verify the **Continuity Preflight** guard flags the issue and repairs it via **Auto-fix**.
4. **Seam A/B Frame Inspector (`#198`) & 1-Click Fix Disconnected Join (`#197`)**: Click any rendered join or overlap -> **Inspect A/B seam** to scrub the split-wipe, onion-skin, and ΔLuma heatmap across outgoing/incoming frames; open **Continuity check -> Fix join…** to apply a 1-click bridge or surgical seam repair.
5. **Motivated Cutaway / B-Roll Assistant (`#228`)**: Open a clip's **Videos** panel and click **`+ Cutaway / B-Roll…`** to generate a reaction or insert cover layer over a dialogue edit or seam while keeping base dialogue sync intact.

#### 3. Test 20+ Clip `Scene A -> Scene B -> Scene A` Anti-Degradation
1. Create or open a 20+ clip timeline that alternates locations (e.g., Clips 1–6 in *Scene A: Neon Diner*, Clips 7–12 in *Scene B: Rainy Alley*, Clips 13–20 returning to *Scene A: Neon Diner*).
2. Set clip Visual Memory to **`framepack`** (`#211`) and render with `examples/default_workflow_v3.1.0_rc1_continuity.json` (`wavelet_ot` `#217` + Location Anchor Bank `#210` + `H3C_SceneMemoryLoRA` `#206` + `H3C_LearnedContinuity` / `H3C_SeamLatentPolish` `#231`).
3. Open **Continuity check -> Continuity sheet** (`#221`) and **Identity Consistency Matrix** (`#230`):
   - Pin Clip 1 (*Scene A* root) on the **Scene-Root Drift Rail** and confirm Clips 13–20 maintain stable CIELAB `ΔE`, crisp micro-contrast, zero corner vignette darkening, and flat CUSUM drift curves.
   - Click **Export Storyboard HTML** to verify the standalone visual report.
4. Open **Full Video -> Mastering** (`#222`), enable **Scene-Locked CIELAB Color Match** + **`-14 LUFS` Streaming Mastering** + **Seam De-click**, build master MP4, and verify uniform scene color and seamless room-tone/dialogue loudness across all 20+ clips.

#### 4. Test AI Video Editor & NLE Interchange Tools
1. **Shuttle, Seam-Loop & Command Palette (`#207`)**: In the viewer, press `J` / `K` / `L` (tap `L` repeatedly for `2x`/`4x`), `[` and `]` to jump cuts, **`P`** to loop 2s around the active seam, and **`?`** (or `Ctrl+K`) to search and trigger Studio commands.
2. **Take A/B Compare (`#200`) & Match-Frame (`#218`)**: Open **Takes** on a multi-take clip and click **Compare A/B** to wipe between takes in sync; during sequence playback press **`Shift+F`** to match-frame into the active clip and capture the playhead frame as a reference or endpoint still.
3. **Transcript Paper-Edit (`#209`)**: Open a dialogue/Whisper timed-text lane -> **Transcript Paper-Edit**, click words to seek, highlight a phrase to trim or patch, and export `.srt` / `.vtt`.
4. **Beat-Grid & J/L-Cuts (`#214`) + Rough-Cut Pacing Advisor (`#226`)**: Enable beat markers on an audio soundtrack lane, test **J/L-cut** audio lead/trail handles across a join, and run **Pacing Advisor** in Expanded Timeline to preview and apply zero-GPU trim suggestions.
5. **Bidirectional Generative Extend (`#212`)**: Select a rendered clip and run **Generative Extend** (`+Head` or `+Tail`) to add frames non-destructively.
6. **Checkpoint Visual Diff (`#229`) & NLE Export (`#216`)**: Save a checkpoint, modify two clips, open **Saved checkpoints -> Compare…** (or **Compare `.h3c` file…**) to cherry-pick restore just one clip, then open **Export -> NLE Interchange** to export `.fcpxml` (FCPXML 1.11), `.otio`, `.edl`, or a `.zip` bundle (`include_media`) for DaVinci Resolve / Premiere / Final Cut Pro.

#### 5. Automated Verification Suite
```powershell
# 1. Verify transitive ES-module ?v= cache-busting stamps
node tools/module_versions.mjs

# 2. Run all Web/JS tests + host ComfyUI Python test suites (including 29-node, 134-route & 82-tool guardrails)
$env:PYTHONDONTWRITEBYTECODE="1"
$env:H3_PYTHON="D:\Projects\ComfyUI_windows_portable\python_embeded\python.exe"
$env:COMFY_ROOT="D:\Projects\ComfyUI_windows_portable\ComfyUI"
node tests/run.mjs

# 3. Run standalone MCP adapter & bidirectional docs/coverage parity tests
uv run --frozen --project mcp_adapter python -B -m unittest discover -s mcp_adapter/tests -t mcp_adapter -v

# 4. Build user guide in strict mode
uv run --with-requirements requirements-docs.txt python -B -m mkdocs build --strict --site-dir "$env:TEMP\h3c-mkdocs-rc1"
```

## [3.0.3] - 2026-12-29

> Non-Destructive Clip Retiming & Bulk Editing (`#489`, `#491`, `#498`, `#499`), Range Stems & NLE Interchange Exports (`#492`, `#494`, `#496`), Grab Frame & Live Stage Mask Keyframes (`#447`, `#497`), Studio UI/Dialog Unification, Capability Gating & SQLite Recovery (`#503`–`#506`, `#508`–`#515`), Dataset Export & Continuity Training Pipeline Hardening (`#476`–`#488`, `#490`, `#493`, `#495`), and Ending-Freeze Revert (`#516`). *Released from `main` without `release/v3.1.0-rc.1` pre-release changes.*

### Added

- **Non-Destructive Speed & Reverse Clip Retiming (`clip-edits-1`) (#499).** Adds constant speed (`0.25×`–`4×`), reverse playback, and pitch-preservation controls across the Timeline model, inspector, sequence player, Python assembly/audio pipeline, and MCP `h3_timeline_edit` (`set_clip_retime`).
- **Non-Destructive Bulk Edit Engine & Marker Ripple Reconciler (#491, #498).** Adds atomic multi-clip bulk editing with track-aware joins (`web/h3c_bulk_inspector.mjs`) and automatic marker ripple/bounds reconciliation across splits, trims, retiming, freeze holds, and bulk bakes.
- **Range-Scoped Stems, Bridge-Projected NLE Interchange & HDR Caption Luminance (#488, #492, #496).** Adds `in_frame`/`out_frame` range export and `loudness_preset` forwarding for stems and NLE interchange (`fcpxml`, `edl`), unified bridge-projected interchange with live stack resolution, and HDR PQ/HLG luminance mapping for burned-in subtitles.
- **Viewer Grab Frame (`Shift+G`) & Live Stage Keyframe Mask Preview (#447, #497).** Adds one-click Grab Frame capture (`Shift+G`) to Viewer transport saving into project pictures, exact contain-box projection, live Stage keyframe mask previews, and keyframe file overrides.
- **Dataset Export Dry-Run, Lineage Closure & Training Pipeline Checkpoints (#485, #486, #487).** Adds dry-run corpus dataset export with post-filter splits and folder skip reporting, automatic lineage parent closure with context-only role, and in-loop DiT LoRA safetensors checkpointing, resume flags, and fail-closed regression gates.
- **Starter Onboarding Templates & Shared Prompt Presets Bar (#505, #509).** Consolidates empty-state onboarding in the Stage with concrete continuing templates and mounts one shared prompt presets bar above both Sections and Raw prompt modes.

### Changed

- **Unified `.h3c-dialog` Shell, Live Capability Gating & Slots Sidebar (#503, #508, #511, #512, #513).** Migrates Studio modals and feature panels onto shared `--h3c-*`/`--h3b-*` tokens and `h3c_focus_trap.mjs` with automated lint guardrails, gates unwired panels/controls behind live capabilities with a portaled `+ Tools` menu, unifies reference workflows under the References tab with the renamed Slots sidebar, floats the compact Edit Index above the timeline dock, and pins the shortcuts modal header.
- **Centralized SQLite Error Classification, Normalized UI Errors & Shared Async Helpers (#504, #506, #510, #514, #515).** Classifies SQLite lock/storage errors in `studio_db` with HTTP `503` + `Retry-After` client recovery, adds modal-wide async locks and retry actions across Library Manager and secondary editors, normalizes UI error boundaries (keeping New Project errors inline), and centralizes copy with terminology guardrails.
- **Training, Calibration & MCP Contract Parity (#476–#484, #495).** Preserves `ridge_lambda` and dynamic `encode_01` token drop on calibrator save/load, enforces fail-closed packaging and CLI/finite-float gates, unifies DiT loader/eval kernels and dual-branch seam loss with dynamic `window_tokens`, centralizes bundled weight resolution and LoRA consumer discovery, preserves per-record corpus splits/metadata, and closes MCP contract parity gaps with offline parity tests.

### Fixed

- **Audio Clip Protection, Split Metadata, GPU Flatten Cap & Batch Serialization (#489, #490, #493, #494, #516).** Defers clip limiting to bus mastering with unsliced fade spans, preserves split metadata and fixes start-of-clip freeze seams, unifies GPU flatten cap on 991 frames and fixes fallback spatial mask origin, forwards batch chain settings and serializes draft builds in `StudioBatchRunner`, and reverts `#507` (`#516`).
- **Windows File-Lock Save Fallback, HDR `libx265` Guard, Take Index Reuse & ComfyUI Host Test Fixture Parity (`h3_continuity/nodes.py`, `h3_continuity/media.py`, `h3_continuity/takes.py`, `h3_continuity/timeline_api/artifacts.py`, `h3_continuity/export_seams.py`, `tests/`).** Adds staged-video `PermissionError` in-place fallback when a viewer holds a read handle on Windows, disables AVX2 CTU-64 assembly in `libx265` on sub-64px 10-bit HDR buffers to prevent Windows heap corruption, reuses `TakeIndex.saved_items()` in `takes._Sequence.saved`, falls back to path basename when artifact descriptors omit `filename`, guards missing `cut`/`new_scene` attributes in `export_seams`, and aligns host test fixtures/module isolation for full ComfyUI Python and Windows runs.

## [3.0.2] - 2026-12-29

> Inline Expanded Timeline Playback Rate & `J`/`K`/`L` Shuttle (`#421`), Ending-Freeze Skip for Already-Outdated Continuing Followers (`#507`), and ComfyUI Host Test Fixture Parity. *Released from `main` without `release/v3.1.0-rc.1` pre-release changes.*

### Added

- **Inline Expanded Timeline Playback Rate & `J`/`K`/`L` Shuttle (`web/h3c_expanded_timeline.mjs`, `web/h3c_studio.mjs`) (#421).** Propagates Studio's active transport playback rate (`0.25×`–`4×`) to inline Expanded Timeline clips, bridges, and Bridge Composer preview videos, handles `J`/`K`/`L` shuttle directly inside Expanded Timeline without collapsing back to the compact Viewer, pauses `#417` `ComparePlayer` and restores compact playback rate on expand, syncs Bridge Composer preview lifecycle events (`play`/`pause`/`ended`/`closeComposer`), and prevents simultaneous Bridge Composer preview and inline card playback.

### Fixed

- **Skip Ending Freeze on Already-Outdated Continuing Followers (`h3_continuity/timeline_node.py`, `tests/python/test_batch_render_outdated.py`) (#507).** Avoids adding an unnecessary ending freeze when a continuing follower clip is already outdated and queued for regeneration.
- **ComfyUI Host Test Fixture Parity (`tests/`).** Updates route-registration test doubles (`_FakeRoutes` / `_FakeRouteTable`) for `PUT /h3c/prompt-presets/{id}` (`#455`), adds `_invalidate_disk_bytes_cache` and `sys.modules` isolation in `test_range_export.py` (`#450`), updates `test_delivery.py` and `test_join_bridges_engine.py` for `#456` loudness parameters and `#500` `disk_cache`, and adds `is_link` to the `comfy_execution.graph_utils` stub in `test_keyframed_spatial_mask_latent.py`.

## [3.0.1] - 2026-12-29

> Stage Bounding-Box Visual Feedback & Lock-to-Boxes Spatial Masking (`#501`), Tabbed Export Modal with Subtitle/Stems/Dataset/NLE Interchange Exports & ITU-R BS.1770-4 Loudness (`#236`, `#275`, `#433`, `#444`, `#451`, `#456`), Clip LoRA Router (`H3C_ClipLoraRouter`) & `trigger_words` Prompt Injection (`#307`, `#455`, `#461`), Compare Scrubber & Edit Index Drawer (`#413`, `#417`, `#425`, `#452`, `#475`), `H3C_DiskCache` on `H3C_ContinuityProtection` & Windowed Protection Hooks (`#270`, `#438`, `#439`, `#467`, `#471`, `#474`, `#500`), and Studio Accessibility & Performance Hardening (`#253`, `#271`, `#284`, `#285`, `#297`, `#429`, `#432`, `#435`, `#450`, `#463`, `#469`, `#470`, `#472`). *Released from `main` without `release/v3.1.0-rc.1` pre-release changes.*

### Added

- **Stage Bounding-Box Visual Feedback & Lock-to-Boxes Spatial Masking (`h3_continuity/visual_boxes.py`, `web/h3c_stage_annotations.mjs`, `mcp_adapter/src/h3c_mcp/visual_boxes.py`) (#501).** Adds a letterbox-accurate, keyframable Stage bounding-box overlay (`#1` red `change` and `#2` green `keep` boxes) inside **Revise clip with AI** and **Edit range**, with live drag/resize/scrub interpolation and pointer-capture safety. Delivers annotated PNG keyframes or video frames to Vision AI (`H3C_ChunkMediaSource` RGB tensor burn-in for native ComfyUI `Generate Text`, with automatic 4xx HTTP video-to-keyframe fallback), enforces anti-leak prompt guardrails (`has_leaked_box_reference` / `strip_leaked_box_references` + 1-shot retry) and foreground-clone `@imageN` unbind guidance, adds `POST /h3c/patches/mask-from-boxes` for 1-click **"Lock pixels outside Change boxes"** spatial masking, rebases boxes cleanly on split/trim, and exposes full MCP parity across `h3_story_run`, `h3_story_draft`, and `h3_timeline_edit` (plus `coverage.json`, docs, and shipped skills).
- **Tabbed Export Modal, Stems, Subtitles, Dataset & NLE Interchange Exports (#236, #275, #433, #444, #451, #456).** Adds the tabbed Export modal with pinned footer and pre-export range checks, SRT/WebVTT subtitle export and optional Pillow caption burn-in (`h3_export_subtitles`), streaming HDR/HEVC export with audio stems (`h3_export_stems`) and ITU-R BS.1770-4 LUFS loudness normalization + live stereo meter, inline marker editor popover and NLE interchange export (`h3_export_interchange`), and built-in Studio dataset exporter service (`h3_export_dataset`).
- **Clip LoRA Router (`H3C_ClipLoraRouter`), `trigger_words` Injection & Prompt Presets (#307, #455, #461).** Adds `H3C_ClipLoraRouter` (bringing the extension node count to 26) and `h3_list_loras` for per-clip LoRA overrides without mutating the shared base model, loader-agnostic `trigger_words` prompt injection on `H3C_Timeline`, and workspace prompt presets (`h3_list_prompt_presets`, `h3_save_prompt_preset`, `h3_delete_prompt_preset`) plus offline starter sequence templates.
- **Compare Scrubber, Edit Index Drawer, Split-Wipe & Single-Row Overflow Transport (#413, #417, #425, #452, #475).** Adds shared timeline search with a collapsible Edit Index drawer, stage click/toolbar split-wipe positioning, compare scrubber with lazy take promotion and shuttle rate preservation, single-row transport with overflow menu, and shared shortcut mode toggle (`Alt+Shift` remap and native `Space` pass-through).
- **Windowed Protection, Streaming Chunked VAE Encode & VAE Calibration (#270, #438, #439, #467, #471, #474, #500).** Adds `H3C_DiskCache` support on `H3C_ContinuityProtection` clips, atomic writes and bounded LRU eviction for disk cache, sampling-time coordination for context windows with windowed protection hooks, segment-aware node hashing, reclaimable-aware VRAM budgeting, a shared streaming chunked VAE encoder with overlap-discard and flatten cap, and `VAE` round-trip calibrator wiring.

### Changed

- **Studio Accessibility & Performance Hardening (#253, #271, #284, #285, #297, #429, #432, #435, #450, #463, #469, #470, #472).** Adds shared WCAG AA contrast and 24px target-size tokens, shared modal focus management (`openAccessibleModalDialog`), accessible Library Manager overflow menus (`bindMenuPopover`), memoized sequence playlists (`hasSequencePlayable`), lock-free read-only WAL transactions and keyset pagination in `studio_db`, split finalization locks, library disk-usage reporting with unused take pruning, and keyed in-place DOM patching with `rAF` scrubbing.
- **Feature Wizard & Node Docs Parity.** Syncs `guide/assets/wizard/catalog.json` to `3.0.1` (26 `H3C_*` nodes, 73 `h3_*` MCP tools, 119 classified routes) and documents `H3C_ClipLoraRouter` in `guide/reference/nodes.md`.

### Fixed

- **Editor, Export & Recovery Reliability (#241, #414, #419, #422, #423, #460, #464, #466, #468, #473).** Fixes mask keyframe rebasing on server batch trim commits, in-place mask keyframe chip updates with focus restoration, prompt banner decoupling, Studio toast/dialog attribute feedback, render recovery and still batch cancellation error paths, cooperative local LLM HTTP abort on turn interruption, write-ahead submitting intent in `StudioBatchRunner`, optional node lifecycle signatures, and ruff `F821/F822/F823` CI guardrails.

## [3.0.0] - 2026-12-25

> H3 Continuity Studio 3.0: full-screen Expanded Timeline View & Visual Memory Diagrams (`#185`), Ref2VA Zero-Time Edit Bridges, HDR Tonemapping, Overlap Repair & Live PiP (`#183`), Batch Re-Render All with `keep_seeds` & Server Batch `current_step` (`#184`), Audio Plays Through Inserted Bridges (`through_bridges`) (`#182`), Extensions Harness Core (`#186`), Shareable 25-Node Studio Reference Workflow (`#188`, `#192`), Interactive Feature Wizard (`#190`), Studio-First v3 Tutorial Video (`#191`), ComfyUI 0.48+ test compatibility (`#189`), and `pin_target_audio` staleness tracking (`#165`).

### Added

- **Expanded Timeline View & Visual Memory Diagrams (Phase 35 EX1–EX6) (`web/h3c_expanded_timeline.mjs`, `web/h3c_visual_memory_diagrams.mjs`, `web/h3c_studio.mjs`) (#185).** Adds the full-screen NLE-style Expanded Timeline workspace alongside Classic Studio, featuring multi-lane video/audio/timed-text tracks, inline playhead scrubbing, a unified Floating Composer (`One box` and `Sections` modes), SVG Visual Memory relationship rails across `continue`/`cut`/`new_scene` and `scene`/`scene_tail`/`cast`/`selected` modes, and clean toggle/restore coordination with Studio.
- **Ref2VA Zero-Time Edit Bridges, Overlap Repair & Live PiP (`h3_continuity/bridges.py`, `h3_continuity/tracks.py`, `web/h3c_bridges.mjs`, `web/h3c_sequence_player.mjs`, `web/h3c_studio.mjs`) (#183).** Adds 5-frame zero-VAE latent carry (`17k+12`) and `EDIT_SEAM_MODE_CUES` for `edit` Ref2VA bridges, multi-track overlap span repair, bridge and video-layer thumbnail metadata (`thumb` / `first_thumb`), Live PiP overlap badge tracking in Studio and the sequential viewer, and aligned MCP `h3_timeline_edit` bridge defaults.
- **Batch Re-Render All with `keep_seeds` & Live `current_step` Progress (`h3_continuity/batch_plan.py`, `h3_continuity/studio_batches.py`, `web/h3c_batch_render.mjs`, `web/h3c_timeline_editor.mjs`, `mcp_adapter/`) (#184).** Enables batch re-rendering of already-rendered clips and bridges (`rerenderAll` / `rerenderableCount`) with a `keep_seeds` option to preserve existing seeds for 2nd-pass `H3FaceAtlas*` FaceRefiner / `H3C_DiskCache` reuse, and surfaces live `current_step` progress metadata on server-side batch summaries and MCP `h3_batch_jobs`.
- **Audio Plays Through Inserted Bridges (`through_bridges`) (`h3_continuity/audio_tracks.py`, `h3_continuity/audio_windows.py`, `h3_continuity/track_output.py`, `web/h3c_audio_lanes.mjs`, `mcp_adapter/`) (#182).** Adds a per-lane **Plays through bridges** checkbox (`"through_bridges": true`, reader feature `audio-through-bridges-1`) so a soundtrack lane can keep playing uninterrupted across inserted bridges—advancing downstream clips, dialogue cues, detected beats, and audio-synced timed text by the bridge duration—while marking shifted downstream clips outdated until re-rendered; supported across Studio UI, Timeline API, and MCP `h3_timeline_edit`.
- **Extensions Harness Core (`h3_continuity/extensions/`, `tests/python/test_extensions_harness.py`) (#186).** Adds the Phase 1 extension loader, installer, registry, and pipeline hook harness with synthetic package isolation and path-traversal guards.
- **Shareable 25-Node Studio Reference Workflow (`examples/h3c_reference_all_nodes_studio.json`, `tests/python/test_reference_workflow.py`) (#188, #192).** Adds a clean, 6-group LiteGraph reference workflow connecting all 25 `H3C_*` custom nodes with `ModelPreviewOverrideKJ` TinyVAE (`taeh3_full.safetensors`) live preview, `H3FaceAtlas*` FaceRefiner pass (routed through an unwrapped `MiniMaxH3SigmaShift` off `ModelPreviewOverrideKJ` so continuing clips never hit `H3C_ContinuityProtection` latent mismatches), and lazy `H3C_DiskCache` wiring.
- **Interactive Feature Wizard for GitHub Pages (`guide/wizard.md`, `guide/assets/wizard/`, `tests/browser/feature_wizard.py`, `tests/python/test_wizard_catalog.py`) (#190).** Adds a client-side interactive wizard covering guided workflow recipes, all 25 `H3C_*` custom nodes, Studio views (`Classic Studio`, `Expanded Timeline`, `Headless MCP / HTTP API`), joins, visual memory comparisons, and all 65 `h3_*` MCP tools.
- **Studio-First Tutorial Video Pipeline & Product Documentation (`docs/tutorial-video/`, `PRODUCT.md`, `docs/superpowers/`) (#187, #191).** Adds the rebuilt Studio-first tutorial narration script (`SCRIPT.md`), Playwright live recording harness (starting from an empty ComfyUI node graph into a brand-new Studio project with live GPU generation), Google Gemini TTS voiceover generator (`voiceover.py`), FFmpeg chaptered assembly (`H3-Continuity-Studio-v3-Tutorial.mp4`), and product/design specifications.

### Fixed

- **Inserted Bridge Soundtrack Alignment (`h3_continuity/audio_tracks.py`, `h3_continuity/track_output.py`, `h3_continuity/timeline.py`) (#182).** When `through_bridges` is off, `in_full_video` soundtracks pause cleanly during inserted bridges with a 3 ms audio crossfade and resume at the exact offset afterward so downstream clips stay synced with the music; non-picture gaps in multi-track timelines no longer hold soundtracks back.
- **HDR Linear Tonemapping & `pin_target_audio` Staleness (`h3_continuity/color.py`, `h3_continuity/timeline.py`, `h3_continuity/timeline_node.py`) (#165, #183).** Adds soft-shoulder HDR-to-sRGB rolloff (`_tonemap_hdr_linear`) and tracks `pin_target_audio` in box settings and staleness checks.
- **ComfyUI 0.48+ Test Compatibility (`tests/python/test_ph3_image_lazy.py`) (#189).** Updates `test_ph3_image_lazy.py` for ComfyUI 0.48+ `PromptRun.success` semantics and removes orphaned `tests/test_story_vram.py`.

## [2.15.0] - 2026-12-23

> Server-Side Studio Batch Runner & Cross-Workflow Isolation (`h3_continuity/studio_batches.py`, `studio.sqlite3`, `web/h3c_batch_client.mjs`): persistent multi-step Studio batch execution decoupled from browser tabs and WebSockets, safe ComfyUI restart recovery (`paused` with zero auto-GPU on boot), FIFO multi-workflow scheduling with ad-hoc prompt interleaving, scoped Stop / Pause / Resume controls, per-sequence render attribution, and full MCP / docs parity (`h3_batch_jobs`, `JobHandle(kind='batch')`, `server_batch=True`).

### Added

- **Server-Side Studio Batch Runner & SQLite Persistence (`h3_continuity/studio_db.py`, `h3_continuity/studio_batches.py`, `h3_continuity/story_vram.py`, `h3_continuity/routes.py`, `h3_continuity/takes.py`, `h3_continuity/project_store.py`) (#167).** Moves multi-step Studio video batches (`Render all` unrendered runs and ordered outdated-clip batches from the review dialog) onto a persistent `asyncio` coordinator backed by `studio_batches` in `studio.sqlite3` with 6 HTTP endpoints (`GET/POST /h3c/timeline/batches`, `GET /h3c/timeline/batches/{id}`, `POST /h3c/timeline/batches/{id}/pause|resume|cancel`) and `h3c-batch-updated` WebSocket broadcasts. Freezes the isolated workflow graph once at submission (resolving linked `context_frames` widgets like `OrreryRenderConfig` / `PrimitiveInt` live on the server), enforces max 1 non-terminal batch per sequence with atomic `request_key` / `Idempotency-Key` replay (`200` / `409 idempotency_conflict`) and terminal payload pruning, executes batches FIFO across sequences with at most 1 server-batch prompt in `prompt_queue` so ad-hoc prompts from other workflows cut in cleanly, suppresses validation-only `story_vram` hooks without bypassing Managed API `admission()`, performs unified lazy per-step trim baking & random seed rolling with pre-enqueue rollback and concurrent-edit-safe targeted write-back to `project_store`, recovers unfinished `running`/`queued` batches safely as `paused` (`pause_reason="server_restarted"`) on ComfyUI restart without auto-starting GPU work, guards `takes.busy()` during active batches while allowing single-clip edits when paused, and auto-cancels paused batches on project deletion.
- **Cross-Workflow Isolation, Scoped Stop, & Pause/Resume UI (`web/h3c_batch_client.mjs`, `web/h3c_render_watch.mjs`, `web/h3c_timeline.js`, `web/h3c_timeline_editor.mjs`, `web/h3c_studio.mjs`, `web/h3c_timeline_face.mjs`, `web/h3c_bridges.mjs`) (#167).** Replaces global queue clear (`api.clearItems('queue')`) and untargeted `api.interrupt()` with strictly scoped cancellation (cancelling only the sequence's server batch or owned `prompt_id`s), scopes sampler progress, live viewer previews, and failure/stopped outcomes per sequence via `watchForPrompt` (dual `promptId` + `outcomePromptId` tracking plus `sequence_prompts` hydration) while keeping `H3C_StoryTurn` holds visible, allows switching stories while a server batch runs on another story, removes upfront browser trim/seed mutation for multi-step `Render all`, supports `directOnly` Stop for single-clip renders while a batch is paused alongside distinct **Pause** / **Resume** / **Cancel batch** controls in Studio and on the canvas node face, and surfaces batch/stop errors non-destructively.

### Changed

- **MCP, coverage, docs & shipped skill parity (`mcp_adapter/`, `h3_continuity/agent_api/coverage.json`, `docs/MCP.md`, `guide/automation/mcp.md`, `guide/build/timeline.md`, `skills/h3-continuity-api/SKILL.md`) (#167).** Added typed `h3_batch_jobs` (`list`, `get`, `pause`, `resume`, `cancel`), extended `JobHandle.kind` with `'batch'` for direct `h3_job_status` / `h3_cancel_job` / `h3_resume_job` control without requiring local receipts, added opt-in `server_batch: bool = False` on `h3_plan_video` and `h3_render_video` (with warm and cold-store idempotent replay surviving Step 0 write-back mutations), classified all 6 `/h3c/timeline/batches*` routes in `coverage.json`, and synced reference docs, user guides, and the shipped API skill.

## [2.14.0] - 2026-12-23

> Batch Render Outdated Clips with a pre-render review dialog (`web/h3c_batch_render.mjs`), read-only `POST /h3c/timeline/batch-plan` preflight, transient `unfreeze_ending` continuity bypass, sequential `QueueFeed(ahead: 1)` execution with lazy per-step trim/seed prep, MCP `include_outdated`/`unfreeze_ending` parity, and Surgical Studio UI/UX Polish across Cast tiles, shared image lightbox, iconized Prompt mode toggle, inline `@audioN` auditioning, Takes cards, Viewer controls, Scene Map, and Multi-Track clips.

### Added

- **Batch Render Outdated Clips & Pre-Render Review Dialog (`h3_continuity/batch_plan.py`, `h3_continuity/routes.py`, `h3_continuity/timeline_node.py`, `web/h3c_batch_render.mjs`, `web/h3c_queue_feed.mjs`, `web/h3c_timeline_editor.mjs`, `web/h3c_timeline_face.mjs`, `web/h3c_timeline.js`) (#166).** Keeps the Studio and node-face batch render button enabled even when only outdated clips or video layers remain (`Render N remaining (+M outdated)` / `Re-render M outdated`) while keeping **Render next** strictly for unrendered items and keeping zero dialog friction when nothing is outdated. Clicking batch render with outdated items runs read-only `POST /h3c/timeline/batch-plan` and opens a native `<dialog class="h3cb-batch-dialog">` listing outdated items with reasons, per-item checkboxes (`Select all` / `Select none`), live canonical `rules.render_order` preview, `Skip outdated` (automatically disabled with explanation when unrendered clips cannot legally run without outdated predecessors), and `Render N in order` / `Re-render N in order`. Preserves overlap-compatible continuing neighbors (Option 1), hard-locks immediate incompatible continuing followers and upstream runtime prerequisites (resolution, guides, plates, timed text, visual memory, context length), handles mutual hard-dependency cycles (`by_unrendered` + `mutual_group`, including externally forced `C -> A <-> B` cycles) without deadlocking checkboxes, excludes `imported`, `source_take`, and `freeze` clips, evaluates post-commit trimmed lengths during preflight, and executes mixed batches sequentially via `QueueFeed(ahead: 1)` with a transient per-run `unfreeze_ending` key and lazy per-step `prepareBatchStep` trim/seed preparation + rollback so failures or cancellations leave untouched takes and edits intact.
- **Surgical Studio UI/UX Polish & Shared Image Lightbox (`web/h3c_cast.mjs`, `web/h3c_reference_pictures.mjs`, `web/h3c_icons.mjs`, `web/h3c_takes.mjs`, `web/h3c_studio.mjs`, `web/h3c_track_editor.mjs`, `web/h3c_prompt_form.mjs`, `web/h3c_timeline_editor.mjs`, `web/h3c_scene_map_panel.mjs`, `web/h3c_scene_map_editor.mjs`) (#166, #164).** Upgrades "In this clip" cast/reference chips to 56×56 squared thumbnails with hover/focus-within corner remove, Place pin badge, click-to-lightbox preview, inline dashed `+` thumbnail popover picker, and compact Place chip; adds a reusable dark-studio `<dialog class="h3cr-lightbox">` across Cast, Frame Images, Reference Preparation, Pictures, Idea Images, and image reference chips; upgrades audio reference chips with inline Play/Pause auditioning; replaces verbose `Sections` / `Raw text` prompt toggle text with compact icon-only segmented buttons; and polishes 2-row Takes cards with borderless gold stars, split-CTA Generate pill, recessed Viewer and Scene Map segmented tracks, iconized viewer links, interactive camera summary pills, ghost trash actions, and timeline thumbnail readability scrims + trim handles.

### Changed

- **MCP, docs & shipped skill parity (#166).** Classified `POST /h3c/timeline/batch-plan` in `h3_continuity/agent_api/coverage.json` under `h3_plan_video`, added typed `include_outdated` and `unfreeze_ending` fields to `VideoSelection` in `mcp_adapter` (filtering out legacy `replace` bridge steps in `include_outdated` batch plans and rejecting `unfreeze_ending` on managed targets or combined with `rebuild_continuity`), and synced `docs/MCP.md`, `guide/automation/mcp.md`, `guide/build/timeline.md`, `guide/getting-started/first-sequence.md`, and `skills/h3-continuity-api/SKILL.md`.

## [2.13.0] - 2026-12-23

> Fast Folder-First Project Library with mandatory protected `General` folder and lazy single-folder expansion, Instant Sequential Full Video browser preview (`web/h3c_sequence_player.mjs`, `<= 2 <video>` elements, synced `in_full_video` soundtrack replacement, and explicit **Export master** / **Export video**), QueueFeed reconciliation/retry & backend export concurrency hardening, and Mobile **More** & Timeline Bridge fixes.

### Added

- **Fast Folder-First Project Library & Mandatory Folders (`h3_continuity/studio_db.py`, `h3_continuity/library_service.py`, `web/h3c_library_manager.mjs`) (#163).** Automatically migrates existing unfoldered projects into the protected default `General` folder (`mandatory_folders_v1`), rejects empty folders across SQLite/service/routes/UI/MCP, adds a required **Folder** selector (with `+ New folder…` and blank-draft `_pendingFolder` preservation) to **New project**, and adds a destination folder picker (`move_to`, defaulting to `General`) when deleting custom folders. Opening the library now returns folder summaries and view counts instantaneously via scalar SQLite queries (`include_projects=0`, zero `timeline_json`/`story_settings_json` deserialization and zero per-project disk `manifest.json` reads), expands and loads only the clicked folder inside a semantic `<details>` accordion (while **Search** searches across all folders via FTS5 and **Duplicates** stays flat), caches rendered counts by `(mtime_ns, size)`, turns single-item and bulk mutations into `O(1)` lookups, and updates `projects_fts` atomically in-transaction for moved rows only.
- **Instant Sequential Full Video Preview (`web/h3c_sequence_player.mjs`, `web/h3c_studio.mjs`, `h3_continuity/timeline_node.py`) (#163).** Opening **Full video**, **Video so far**, or **Play join** now starts playback instantaneously in the browser by sequencing rendered clip and bridge takes with at most **2 `<video>` elements** (active + gated preloader, preserving Chrome's HTTP/1.1 connection pool for ComfyUI). Supports unified timeline scrubbing with clip ticks, playhead sync, `Space`/`J`/`K`/`L`/frame-step shortcuts, In/Out range loops, trims, `stack.file`, insertion & in-place `edit` bridges, multi-track `visibleSpans` gaps & overlap hard cuts, `loop_to_start` 1-frame wrap trim, live clip appending as renders finish, Windows `letGo()` handle release, and `in_full_video` soundtrack replacement (mutes `<video>` and syncs `<audio>` via additive `status.soundtrack_files`). Up-to-date exported MP4s play directly as a single file; **Export master** (complete Timelines) and **Export video** (incomplete Timelines) build downloadable MP4s explicitly on demand.

### Changed

- **MCP, docs & shipped skill parity (#163).** Extended `h3_library_search` (`include_projects`), `h3_library_folders` (`move_to`, `General` protection), `h3_save_project` and `h3_project_import_json` (optional `folder` on native projects), and synced `docs/MCP.md`, `docs/TIMELINE-FULL-VIDEO.md`, `guide/automation/mcp.md`, `guide/output/full-video-and-projects.md`, and `skills/h3-continuity-api/SKILL.md`.

### Fixed

- **QueueFeed stalls & backend export concurrency (`web/h3c_queue_feed.mjs`, `web/h3c_render_watch.mjs`, `web/h3c_timeline.js`, `h3_continuity/store.py`, `h3_continuity/timeline_node.py`, `h3_continuity/nodes.py`, `h3_continuity/media.py`, `h3_continuity/stacks.py`, `h3_continuity/track_output.py`) (#163).** Opening Full Video preview no longer triggers server-side video joins. Hardened `lookupRunState()` with sequential `/queue` -> `/history` lookups and `response.ok` checks, added single-flight `reconcile()`, 2-strike `'gone'` confirmation, and transient `/prompt` retries during top-up, and surfaced `feedNote` warnings (`.h3cx-progress-warn`) even while in-flight runs are still executing. Narrowed `sequence_lock` in `request_video_build()` / `rebuild_full_video()` so `stacks.substitute(..., make=True)` runs off-lock, hardened `store._dump_manifest()` with unique `mkstemp` + fsync + Windows `os.replace` retries, and capped background `libx264`/`libx265` encoder threads.
- **Mobile "More" page icons & Mobile Timeline bridge layout (`web/h3c_studio.mjs`, `web/h3c_timeline_editor.mjs`, `web/h3c_switch_section.mjs`, `web/h3c_bridges.mjs`) (#163).** Added matching icons to `Story`, `Cast`, and `References`, revealed `.h3ci-sr` labels and unified full-width row alignment inside `.h3cx-mobile-more` (cleanly restoring compact desktop icon buttons on resize), exempted `.h3ct-bridge-mark` and `.h3ct-marker` via zero-specificity `:where(...)` with 44×44 `::after` touch hit targets, scrolled `bridgeDetails` into view on bridge tap, and reflowed Bridge, Library, and `SequencePlayer` controls down to 320px viewports.

## [2.12.0] - 2026-12-22

> Visual Camera Framing & 2-Axis Movement Combiner (55 framing presets, 30 animated movement presets across 10 physical axes & 12 combo recipes), Unified Join Bridges (FLF2VA Insert & Zero-Time In-Place Replace with `pin_target_audio`), Structured Prompt JSON (`prompt_spec` v1) with deterministic label-free MiniMax-H3 prose compilation, and Camera-Spill Guardrails (`non_camera_field_camera_leak` + native save `prompt_warnings` + MCP advanced-story authoring parity).

### Added

- **Visual Camera Framing & Movement Picker (`web/h3c_camera_picker.mjs`, `web/h3c_camera_catalog.mjs`, `h3_continuity/camera_catalog.py`) (#157, #162).** Replaces shallow text-only camera pickers with a visual modal offering **55 framing presets** (`.webp`) and **30 animated movement presets** (`.gif`, including 6 newly audited Google Flow moves: `Ground Skim`, `Push Past`, `Lateral Reveal`, `S-Curve Glide`, `Bullet Time`, and `Counter-Motion`), organized into **10 physical axes** and **5 movement tabs** with 3 extra variants (`Snap Zoom`, `Reverse Orbit`, `Wide Selfie 0.5x`) and **12 curated combo recipes**. Supports a hard **2-axis combiner** (`Slot 1 + Slot 2` with live incompatible-axis dimming, Framing-only rig-position/secondary preservation, speed/amplitude controls, multi-subject recommendations, and sticky re-open state), mirrored byte-for-byte across Python and JS (`can_combine_movements` / `canCombineMovements`), plus horizontal scrollable Advanced field tabs in `PromptFormPanel`.
- **Unified Join Bridges — FLF2VA Insert & Zero-Time In-Place Replace (`h3_continuity/bridges.py`, `web/h3c_bridges.mjs`) (#160, #162).** Unifies cut bridges across three modes: `edit` (**Zero-Time In-Place FLF2VA Replace**, keeping total timeline duration and locked soundtracks untouched by replacing `[left, right]` seam frames around a cut via FLF2VA with 1-frame endpoint trims), `flf2va` (**FLF2VA Insert**), and `insert` (**Latent-Carry Insert**). Adds per-bridge 1- or 2-axis `camera` selection (`CameraPickerModal` movement-only mode), `seam_mode` (`auto` | `motion_blur` | `rack_focus` | `foreground_pass`), `audio_mode` (`keep_original` | `regenerate`), non-destructive `bypass` A/B toggling, multi-track `TrackEditor` + `track_output` splicing, `pin_target_audio` setting, AI Bridge Drafting (`/h3c/story/bridge-draft`), and `join-bridges-1` feature gating.
- **Structured Prompt JSON Schema (`prompt_spec` v1) & Deterministic Compiler (`h3_continuity/prompt_spec.py`, `web/h3c_prompt_spec.mjs`) (#161, #162).** Persists typed `prompt_spec` v1 JSON on clips (`boxes[].prompt_spec`) and layers (`layers[].prompt_spec`, `requires: ["structured-prompts-1"]`) as the single source of truth, compiling deterministically in Python and JS into clean, label-free MiniMax-H3 natural prose (`Shot ≈ composition + subject_state + action_chain + camera_chain + environment_feedback + lighting + continuity + dialogue + scene_sound`) including compound 2-axis camera clauses and live continuation `carry_ms` clock shifts. Adds Model 1 read-only compiled `Raw text` preview, `Detach to raw text`, one-click deterministic/AI conversion (`POST /h3c/prompts/convert` + `h3_prompt_convert`), persisted `Advanced` toggle (compact 3-field Shot card when OFF; blank-clip auto-init), and full alignment across Story Writer, Field Assist, Cast `assign`, Shot Split, and Still Continuity.
- **Camera-Spill Guardrails & Live Contradiction Linting (#161, #162).** Adds mirrored Python and JS `lint_prompt_spec` / `lintPromptSpec` checks catching `summary_camera_leak`, **`non_camera_field_camera_leak`** across all non-camera fields (`style`, `subject_definitions`, `retention_analysis`, `shots[].style`, `subject_state`, `action_chain`, `environment_feedback`, `lighting`, `continuity`, `scene_sound`, `overall_soundscape`, `non_diegetic_music`) with click-to-jump pills in Studio UI, `camera_height_clash`, `camera_axis_clash`, `dof_focus_clash`, `static_camera_motion_clash`, `unsolicited_screen_fx`, and `unbound_subject_ref`. Native `/h3c/agent/projects/save` now surfaces `prompt_warnings` immediately whenever structured clips/layers carry warnings.

### Changed

- **MCP, Story Writer, docs & shipped skills parity (#157, #160, #161, #162).** Added `h3_prompt_convert`, typed `h3_timeline_edit` operations (`upsert_bridge`, `remove_bridge`, `set_prompt_spec`, `patch_prompt_spec`, `detach_prompt_spec` with isolated 2-axis movement validation and `prompt_warnings` passthrough), `h3_story_draft` bridge camera/seam/audio options, hardened `story_writer.py`, `field_assist.py`, `convert_prompt_with_ai`, and the MCP `author_story` prompt so AI agents default to `prompt_spec` v1 in advanced mode with camera/lens/focus/bokeh strictly isolated to `composition` + `camera_chain`. Synced `h3_continuity/agent_api/coverage.json`, `docs/MCP.md`, `guide/*`, and shipped `skills/h3-continuity-{video,story,api,joins,editing}/SKILL.md` (`<= 11,667 B`).

## [2.11.0] - 2026-12-21

> Continuous Latent Decode & Halo Audio Continuation: streaming scene-aware continuous latent master export (`H3C_ExportContinuousLatent`) in O(1) RAM/VRAM, chunked BigVGAN Halo audio decoding (`256 core + 40 halo` ticks) with native `"raw"` gain and 24-tap Kaiser-windowed sinc A/V drift correction, opt-in context-warmed single-clip AV decode (`H3C_ContextAVDecode`), and sparse `audio_continuation = "guide"` (`cond_audio`) + adaptive 4-tick raised-cosine audio latent crossfade across Timeline, Studio UI, and MCP (`set_chain_settings`).

### Added

- **Chunked BigVGAN Halo audio decoder & bandlimited A/V rate matcher (`h3_continuity/audio_halo.py`) (#159).** Decodes 40 Hz stereo audio latents in bounded `256`-tick (`6.4 s`) chunks with `40`-tick (`1.0 s`) overlap-discard halos per side (~10 ticks past BigVGAN's ~30.5-tick half-receptive-field), `"raw"` (default, native BigVGAN `[-1, 1]` gain) and `"std5"` normalization, and chunked 24-tap Kaiser-windowed sinc resampling (`fit_audio_samples`) to keep long non-multiple-of-3 chains (`(frames - context) % 3 != 0`) sub-millisecond synced. On real CUDA BigVGAN (`29.93 s`, `1,197` ticks), `halo = 40` cuts chunk-boundary error **1,230×** (`0.4719` to `0.000384`, `-87.0 dB` RMS), cuts peak VRAM **-36.6%** (`1,187.9` to `753.6 MiB`), and runs **2.36× faster** than unchunked decoding. `nodes.decode_raw_audio_latent` now delegates directly to `decode_audio_halo(..., normalize="raw")`.
- **Native Audio Guide (`audio_continuation = "guide"`) & adaptive 4-tick audio latent crossfade (#159).** Adds sparse `audio_continuation` (`"freeze"` default | `"guide"`) across `h3_continuity/timeline.py`, `latents.py`, `nodes.py`, `timeline_node.py`, `timeline_api/contracts.py`, Studio **Project settings -> Long continuing chains** (`web/h3c_chain_settings.mjs`, `web/h3c_timeline_model.mjs`), and MCP `h3_timeline_edit` (`set_chain_settings` op covering `context_noise`, `continuation_guide`, `audio_feather`, `audio_continuation`, and `video_slices`). In `"guide"` mode, continuing clips keep target audio free (`audio_mask = 1.0`) and inject native H3 `cond_audio` keyframes so external `@audio` references and voice clips never collide with a frozen audio prefix while keeping video carry bit-exact (`carryErr = 0.0`). `stitch_audio_latents`, `stitch_scene_latents`, and `join_chain` stay bit-exact on frozen overlaps (`max_diff <= 1e-5`) and apply a 4-tick (`100 ms`) raised-cosine crossfade across diverged overlaps (`-37.4%` mean audio `sample_jump` across 14 seams on GPU).
- **Streaming scene-aware continuous latent master export (`H3C_ExportContinuousLatent`) (#159).** Opt-in ComfyUI output node (`h3_continuity/continuous_decode.py`, registered in `extension.py` and `coverage.json`) that partitions saved sequences at cuts, lineage breaks, and resolution changes, stitches same-scene latents on H3's `5k+2` video phase and 40 Hz audio grid, and streams Video VAE pixel chunks directly into PyAV H.264/HEVC MP4 in O(1) RAM across `ViT3DDecoder` (`temporal_stream`), `Sol-H3-VAE` (`noncausal_stream` + O(1) 2-block sliding `noncausal_windowed` fallback), and generic VAEs (`vae_chunked`). Decodes scene audio with BigVGAN Halo (`"raw"` default or `"film_std5"`), applies 2 ms audio de-click across cuts, supports `loop_trim` with resampled wrap-tail alignment, guards Studio's reserved output suffixes (`_full`, `_draft`, `_preview`, `_partial`), and leaves saved manifests, latents, and standard Studio pixel exports untouched. Across 30 s, 57 s (16-clip, 2-scene), and live `Singularity V3 + 8-step Turbo Fusion LoRA` GPU benchmarks, continuous export reduced continuing video seam MAE **-13.3% to -24.9%**, held **`±0.01 ms` A/V sync**, ran `Sol-H3-VAE` faster than real time (`51 s` for `57.08 s` at `1152×640`), and kept peak CPU RSS delta **7.8× smaller** than a naive float32 `IMAGE` tensor (`+1.45 GiB` vs `11.3 GiB`).
- **Context-warmed single-clip AV decoder (`H3C_ContextAVDecode`) (#159).** Opt-in ComfyUI node (`h3_continuity/continuous_decode.py`) providing `video_output = "full_clip"` (drop-in replacement for `SeparateAVLatent + VAEDecode + VAEDecodeAudio` wired into `H3C_SaveSegment`, with gated `prev_audio` halo lookback and `"raw"` default gain matching continuous master export within `0.003–0.005 dB`) and `"new_frames_only"` (lightweight 1-chunk-warmed preview with `0.0` max pixel error and `11.9%` faster decode on `ctx=39`).

### Changed

- **MCP, docs, shipped skills & third-party attribution parity (#159).** Synced `h3_continuity/agent_api/coverage.json`, `docs/MCP.md`, `guide/automation/mcp.md`, `guide/continuity/long-chains.md`, `guide/reference/nodes.md`, `skills/h3-continuity-joins/SKILL.md`, and `skills/h3-continuity-sound/SKILL.md`, added MIT attribution for `sfumato-ai/tela` and updated `knoic/ComfyUI-MiniMaxH3-PrefixStream` attribution in `THIRD_PARTY_NOTICES.md`, recorded full GPU verification evidence in `docs/research/2026-12-21-continuous-latent-decode-audio-results.md`, and kept all five bundled `examples/*.json` workflows unchanged.

## [2.10.0] - 2026-12-21

> Long-Chain Anti-Degradation v2 for `H3C_ContinuityProtection`: Veda-compatible DiT Feature Guard (default `0.55`, flattening 12-clip lightness drift 31× with ~0% latency overhead), edge-preserving `flat_mask` + dual-scale `3×3 & 5×5` soft-knee HF clamping, zero-VAE `8×8` RGB framing-similarity anchor matching, selectable 3D linear RGB `photometric` mode, and opt-in tapered Flow-Matching `tail_noise_aug` with full bundled-workflow, disk-cache, MCP, and docs parity.

### Added

- **Veda-compatible DiT Feature Guard (`feature_guard`, default `0.55`) (#158).** Attaches via ComfyUI's `double_block` replace hook on mid-late DiT blocks (`26, 29, 32, 35, 38, 41, 44, 47`) so it works identically on both **Veda Sparse Attention** and native dense attention with zero extra SDPA passes or NFE (`~0%` latency overhead). Applies tapered 3×3 spatial high-frequency damping strictly to carried prefix hidden tokens (`1.0×` oldest to `0.35×` seam-adjacent, exact spatial mean preserved), leaving generated, ending, text, and audio tokens untouched, chaining cleanly with third-party `double_block` patches, and skipping `cut_memory` and `context_window` runs. On isolated GPU A/B verification across a 12-clip continuous Veda orbit chain (`orbit_01`–`orbit_12`), `feature_guard = 0.55` flattened the 12-clip `L*` drift slope **31×** (`-0.562` to `-0.018 L*/clip`), cut Clip 12 `ΔE76` from `5.85` to `2.29` (`L*` `31.41` to `38.85`), halved late shadow crush (`12.89%` to `6.53%`), lowered crackle on all 11 hops, and eliminated Clip 12 mid-band texture burn (`1.115×` to `0.964×`) while keeping `carryErr = 0.0`.
- **Edge-preserving `flat_mask`, dual-scale `3×3 & 5×5` soft-knee HF clamping & zero-VAE `8×8` RGB framing matcher (#158).** Upgraded `_stabilize_video` and `load_anchor_clip` automatically under `strength` (default `0.70`). Gradient-based `flat_mask` (`0.25` on crisp edges to `1.0` on flat areas) combined with C1 `tanh` soft-knee clamping across both `3×3` fine-grain and `5×5` mid-scale blotch bands and exact per-frame spatial mean cancellation stops flat-region burn without softening sharp edges. Same-shot continuations now match the carried seam frame's `8×8` linear RGB signature against 12-token windows of the clean scene root (with a `+0.02` exit-tail tie-break and safe empty/flat fallbacks) so camera orbits automatically pick framing-matched anchor statistics (`anchor_offset` recorded in the segment descriptor).
- **Selectable 3D Linear RGB Photometric Subspace mode (`mode = "photometric"`) (#158).** Uses the Tikhonov-regularized pseudoinverse of `MiniMaxH3Video`'s 24-channel to 3D linear RGB projection to anchor `p95` highlights and a one-sided dark-shadow floor (`y_p15` strictly below `PHOTO_SHADOW_Y_MID = -0.50` in `[-1, +1]` RGB, recomputed post-highlight lift) with an automatic `[0.22, 0.42]` scene-cut gate, leaving all 21 orthogonal geometry/motion channels untouched. `mode = "full"` remains the default based on GPU A/B results across Fixtures A and C, while `"photometric"` is selectable for smoother seam brightness steps and cut-memory anchoring.
- **Opt-in zero-VAE tapered Flow-Matching `tail_noise_aug` (default `0.0`) (#158).** Injects cosine-tapered prefix noise (`1.8×` oldest to `0.2×` seam-adjacent, capped at `0.45`) inside `WrappersMP.DIFFUSION_MODEL` with an honest per-token `denoise_mask` (`1 - eff_sigma_t`), real sampler seed propagation, bounded CFG noise caching, and bit-exact outer carried frames (`carryErr = 0.0`). Appended as inputs 9–10 on `H3C_ContinuityProtection` for full positional backward compatibility with existing 5-widget graphs, and excluded alongside `feature_guard` on pass-through `H3C_DiskCache` keys.

### Changed

- **Bundled workflows, docs, shipped skill & attribution parity (#158).** Updated all five bundled `examples/*.json` workflows (`widgets_values` and `widgets_values_named`) to the locked `LP6` defaults (`feature_guard = 0.55`, `tail_noise_aug = 0.0`), extended `BundledWorkflowProtectionTest` to enforce defaults parity, synced `docs/MCP.md`, `guide/continuity/long-chains.md`, `guide/reference/nodes.md`, `guide/output/first-pass-cache.md`, and `skills/h3-continuity-joins/SKILL.md`, added MIT attribution for `knoic/ComfyUI-MiniMaxH3-PrefixStream` (v2.5.0) in `THIRD_PARTY_NOTICES.md`, and recorded full GPU ablation evidence in `docs/research/2026-12-21-long-chain-protection-v2-results.md`.

## [2.9.0] - 2026-12-19

> Take details (size, length, model and LoRAs) in the Takes list and `h3_takes_list`, the ComfyUI workflow embedded in every take's MP4, a viewer that follows the clip's new take, take questions shown where they were pressed, and finished renders that save on Windows while the earlier take's files are open.

### Added

- **Take details in the Takes list & `h3_takes_list` (#152, #150).** The take in use and each saved take show how they were made, such as `1280×720 · 97 frames at 24 fps · Model: h3_video · LoRAs: detail (0.8)`, with the full file names as the tip. Size, length and frame rate come from the take's video record, so older takes show them too. `H3C_SaveSegment` reads the models and active LoRAs from the prompt ComfyUI ran (new `h3_continuity/run_record.py`), following the links back from the node: `unet_name` / `ckpt_name`, `lora_name`, numbered stack inputs and row-style loaders, skipping LoRAs that are off or at strength 0 and following `H3C_ContinuationModel` only through the model it passed on. They are saved in the take's record as `generation`, and `POST /h3c/timeline/takes` and MCP `h3_takes_list` return `generation` (`width`, `height`, `frames`, `fps`, `models`, `loras`) per take. Synced `docs/MCP.md`, `docs/TIMELINE-TAKES.md`, the user guide and `skills/h3-continuity-api/SKILL.md`.
- **ComfyUI workflow embedded in take videos (#152, #150).** `H3C_SaveSegment` writes the run's `workflow` and `prompt` into the MP4 of every take it saves (clips, bridges, other videos, patches, flattens and replacements), with the same tags and muxer flag as ComfyUI's Save Video, so a take dropped on the canvas loads its workflow. `--disable-metadata` is honoured; the full, so-far, partial and overlap videos carry no workflow.

### Fixed

- **Windows file lock during Save Segment lost a finished render (#151, #149).** An earlier take that another program had open (the Studio player, Explorer's preview, a media player) could not be archived, so `H3C_SaveSegment` raised `PermissionError: [WinError 32]` before saving the new render. A Timeline clip's new take is now written under a free stem before the earlier take moves to `takes/`, and a failed save removes only its own files. `store.move_take` is lock-tolerant and all-or-nothing across every archive path (clips, bridges, other videos, patches, H3 Sequence, regeneration recovery): a file that cannot be renamed is copied, an original that is still open is recorded in `held.json` and removed on a later manifest write, and a take is never split between two folders.
- **New take not shown in the viewer after Generate clip N (#152, #150).** The Studio reopened on the take or full video it last played, and the take in use has no Play in the Takes list, so a take rendered from the node looked missing. The player now follows the selected clip's take in use (`Studio.followNewTake`): a take played from the Takes list gives way to the new take, and a Studio reopened after a render from the node opens on it, while a full video playing in an open Studio keeps playing.
- **Take questions hidden below a long Takes list (#152, #150).** The delete question and the warnings of **Use** now show directly under the take's row, the take in use, or the section's buttons, whichever was pressed, and scroll into view without redrawing the rows.

## [2.8.0] - 2026-12-18

> AI Cast creation and editing, expanded Classic Studio full-story authoring, auto-mode target duration adaptation with rendered-clip protection, classic Studio button-style alignment, and full MCP, coverage, docs, user-guide, and shipped-skill parity.

### Added

- **AI Cast authoring & expanded Studio full-story workspace (#148).** Added end-to-end story and cast generation across backend, Studio UI, MCP, and documentation:
  - **Story & Cast backend workflows:** Added `POST /h3c/story/write` (`write_story`, supporting `full` / `empty_prompts` / `unrendered` scopes with live stage progress, non-cascade per-clip error capture, cancellation safety, tracks-mode placement, and `overlap_switches` pruning) and `POST /h3c/story/cast` (`generate_cast`, supporting `sync` / `generate` / `extract` modes with optional clip binding). Unified `_apply_cast_mutations()` (`upsert`, `remove`, `style`) across `outline()`, `expand_clip()`, `write_story()`, `generate_cast()`, and `ripple_downstream()` (`update_cast=True` by default), persisted optional `timeline.story` planning fields (`total_seconds`, `pacing`, `clip_count`, `dialogue_mode`, `dialogue_language`, `audio_mood`, `prompt_detail`), and added Cast field-assist keys (`cast_description`, `cast_voice`, `cast_style`, `cast_look`).
  - **Classic Studio Story workspace & AI Cast Director:** Added the `AI Story` toolbar button, `"Write full story with AI"` starter CTAs on blank Viewer/Inspector states, and `Story` quick-open on `TimelineFace`. Expanded the Story workspace with a top command bar (`Write full story`, `Generate outline & cast`, `Expand all clips`, `Update downstream`, `Cancel`), live `<progress>`, `cast_changes` badge, `Notes` / `Suggested references` panel, upgraded Brief planning controls (duration presets up to 600s + clip estimate, pacing, target clips, scope, prompt detail, auto-create/update Cast toggle, two-way synced Visual Style, dialogue/audio controls, granular `Thinking effort`), and editable Outline beat cards synced live with Clip Inspector (`Story beat`, `Expand beat`, `Allow AI to create/update Cast`). Added the `AI Cast Director` bar and inline field-assist triggers in `web/h3c_cast.mjs`.
  - **MCP parity, docs & shipped skills:** Registered `POST /h3c/story/write` and `POST /h3c/story/cast` in `h3_continuity/agent_api/coverage.json`, expanded `h3_story_run` (`write`, `cast`, updated `outline`/`expand`/`ripple` params), `h3_story_bible_update` (`links`), and `h3_story_settings_update` (`thinking`, `chunk_media_mode`), added 6 typed revision-checked `h3_timeline_edit` operations (`upsert_cast_entity`, `remove_cast_entity`, `set_bible_style`, `set_box_cast`, `set_box_schedule`, `set_story`), and synced the `author_story` prompt, `docs/MCP.md`, `guide/*`, and `skills/h3-continuity-{story,api}/SKILL.md`.

### Changed

- **Story & Cast UI button styling alignment (#148).** Aligned Story workspace and Cast action buttons with Classic Studio conventions (`web/h3c_studio.mjs`, `web/h3c_cast.mjs`, `web/h3c_timeline.js`, `web/h3c_timeline_editor.mjs`).

### Fixed

- **Auto-mode target duration adaptation & rendered-clip protection (#148).** Preserved tri-state `replace_existing` (omitted/`None` = auto, `true`, `false`) across Studio UI, timeline bridge, HTTP routes, `WriterJobs`, and MCP `h3_story_run`. In auto mode, timelines now adapt to the requested target duration and clip count (e.g. expanding shorter starter timelines to 15s+) while locking already-rendered clips, planning only remaining duration/clips with continuation context and safe cut checks (stacked layers / short context frames), and exiting cleanly when rendered clips already meet the target. Protected rendered-clip metadata during in-place updates (`replace_existing=false`) and reported empty full-story writes accurately in Studio UI.
- **Cast binding & retention-line deduplication (#148).** Fixed `_apply_cast_bindings()` to bind `<Subject N> -> entity_id` even when `subject_definitions:` is already compiled and entities are text-only, populate `box.schedule`, promote `box.memory` to `"cast"` (preserving `"off"`/`"selected"`), and strip hallucinated `@imageN` / dangling appearance-reference clauses. Normalized bare `Subject N` references to `<Subject N>` to prevent duplicate retention lines across revisions, and surfaced unlinked `<Subject N>` lines in `story_bible.status()` when `box.cast` is `None`.

## [2.7.0] - 2026-12-16

> Seamless looped video support (`loop_to_start`) on the final clip across backend generation, zero-stutter full-video & cyclic audio export, Studio UI, MCP (`h3_timeline_edit` `op: "set_loop"`), docs, user guide, and shipped skills.

### Added

- **Seamless looped video support (`loop_to_start`, #147).** Added an optional **Loop to start** mode on the timeline's final clip (supporting both multi-clip and 1-clip timelines across linear and `tracks` modes, while disallowing imported, freeze-frame, and multi-layer stacked last clips):
  - **First-frame targeting & staleness tracking:** Automatically resolves Clip 1's opening frame (rendered visible frame 0 -> accepted `first` guide -> `first` slot), matches Clip 1's aspect/crop framing for unrendered sources, persists `loop_source` on saved segments to detect staleness (`stale_loop` / `loop_tail_trimmed` seam warnings and top-level `status.loop`), suppresses the late continuity-protection capstone on the closing clip, and non-destructively overrides/preserves the last clip's own `last` frame and stills.
  - **Zero-stutter wrap & cyclic audio crossfade:** Keeps the final clip's saved segment intact while trimming the duplicate closing timeline frame (`1/24` s, preserving 48/72fps midpoints) during complete full-video exports (`full` and `draft`, linear and `tracks`) and applying cyclic raised-cosine audio crossfade (`apply_loop_audio_crossfade`) to prevent wrap hitches and audio clicks.
  - **Studio UI & MCP parity:** Added the last-clip **Loop to start** switch in clip Settings and Frame Images with a live linked Clip 1 preview, stale/missing/trimmed banners, timeline cues, auto-looping full-video playback preview, structural-edit cleanup invariants (add, delete, reorder, split, freeze), typed MCP `h3_timeline_edit` `op: "set_loop"`, `disabled_loop_last` handling in `h3_stills_generate_batch`, and synced `coverage.json`, docs, user guide, and skills.

## [2.6.0] - 2026-12-16

> Chronological batch still generation (Studio UI + MCP `h3_stills_generate_batch`), cut/continuous Last-frame continuity & delegation, reference auto/batch approval, deduplicated FLF2VA Settings switch, and timeline status/undo/cut visual-memory hardening.

### Added

- **Batch still generation & reference auto/batch approval (#145).** Added chronological multi-clip still generation (`web/h3c_still_batch.mjs`, Studio toolbar **Generate stills (N)** dialog, and activity bar progress/stop controls) with full MCP parity via `h3_stills_generate_batch` (`missing` / `unaccepted` / `all` / `selected` scopes, `dry_run`, deterministic idempotent child keys, and atomic pre-validation). Upgraded **Cast → Reference images** with per-category Prepare switches, **Auto-approve** for newly generated/uploaded unapproved references, inline row **Approve**, and atomic **Approve ready (N)** (`POST /h3c/references/approve` `approvals[]` and `h3_references_approve`).

### Changed

- **Unified FLF2VA + cached RefMods switch in clip Settings (#146).** Merged the duplicate **Convert to FLF2VA** button row and **FLF2VA + cached RefMods** switch into one switch directly under **First & last frame**, sharing `setFlfRefmods()` with the native node toggle (`h3c_clip_refmods`) so turning it on consistently adopts endpoint guides, shows inline status (`Convert from REF2VA`, `Active`, `Unavailable`, `Still REF2VA`) and blocking reasons, hides on alternate video layers, and documents FLF2VA-compatible LoRA requirements.

### Fixed

- **Cut Last-frame end-state projection & continuous-join Last delegation (#145).** When clip B continues clip A (`cut: false`), clip A's own Last frame is disabled non-destructively (preserving saved prompts/candidates/guides) and resolves from clip B's First frame across Timeline markers, Shots, Settings, video renders, protection, still preparation, and batch generation. Cut/final Last prompts automatically project the closing shot's elapsed end state (`End state:` / `ending_summary`), prioritize approved Cast/Location sheets over pinning the clip's opening frame, and cache target-kind/duration-aware VL continuity summaries.
- **Timeline status resilience, Studio undo isolation & cut visual-memory reuse (#143).** Guarded `box_slots`, `box_length`, and `layout_key` so length/drop conflicts mark only affected clips outdated without hiding rendered clips; isolated Studio undo/redo (`Ctrl/Cmd+Z`, `Ctrl/Cmd+Y`) from ComfyUI's canvas undo and reset history on clean project load; capped same-scene silent-cut replay to a phase-aligned 22-frame window, cached Qwen frames without Stage-1 VideoVAE decode, wired `H3C_ContinuityProtection` in bundled examples, and allowed cuts to reuse outdated saved takes on disk.

## [2.5.0] - 2026-12-09

> Full-parity MCP v0.2.0 refactor with route/node/docs drift guardrails, ComfyUI lifecycle error isolation for malformed AI-authored timelines, sparse subgraph still-input binding fix, and `@audio4+` MCP/docs guards.

### Added

- **MCP v0.2.0 full-parity refactor & drift guardrails (#138).** Refactored the standalone MCP adapter (`mcp_adapter/`) to full typed Studio parity with accurate `ToolAnnotations`, declared route coverage (`h3_continuity/agent_api/coverage.json`), bidirectional tool/doc/skill parity tests, and CI coverage guardrails.

### Fixed

- **ComfyUI lifecycle error isolation & malformed timeline hardening (#142).** Isolated all ComfyUI extension lifecycle hooks in `web/h3c_timeline.js`, `web/h3c_scene_map.js`, and `web/h3c_story.js` (`onNodeCreated`, `onConfigure`, `onConnectionsChange`, `onExecuted`, `onRemoved`, widget callbacks, `app.graphToPrompt`, and API event listeners) so Timeline errors never abort ComfyUI workflow loading (`Loading aborted due to error reloading workflow data`), instead logging cleanly and displaying a non-fatal error state on the node face while preserving raw timeline text. Hardened `parseState()` and Studio UI consumers (`CastPage`, `AudioLanes`, `DialoguePanel`, `PicturesPanel`, `FrameImages`, `ReferenceSwitches`, `compileImageOutputs`) against contract-breaking AI-authored timelines (missing `bible.entities`, `schedule.entities`, `entity.pictures`, non-array `tracks`/`text_lanes`/`overlap_switches`/`dialogue.cues`, or `null`/incomplete array items).
- **Sparse subgraph still-input binding mismatch (#141).** Restricted the positional `instanceInputs[slot]` fallback in `web/h3c_stills.mjs` (`inspectCandidate`) to dense input lists (`instanceInputs.length === (definition.inputs?.length ?? 0)`), preventing unconnected widget-only inputs on sparse subgraph instances (e.g. Ming Image 0.2 Design Layer, Qwen Image 2.1) from inheriting unrelated slot labels and corrupting `size.width`/`cfg`.
- **Audio conflict wording & `@audio4+` MCP/docs guards (#140).** Clarified audio slot conflict wording and enforced `@audio4+` uploaded audio lane guards in MCP tools and documentation.

## [2.4.0] - 2026-12-05

> Start a new take or delete the current take directly from the clip's Takes tab while keeping the clip, plus a companion Rebuild-ending button beside Generate clip matching `Ctrl+Click` on mobile and desktop.

### Added

- **Start new take (`POST /h3c/timeline/takes/clear`, #137).** Adds a **New take** button on the clip's `In use:` row in the Takes tab that archives the active segment into `takes/`, empties the clip without mutating its seed, and records `manifest["vacated"]` so `_follow_sequence` / `takes.status` do not silently put the archived take back (pruned automatically in `store.write_manifest` on the next render or **Use**).
- **Delete current take (`POST /h3c/timeline/takes/delete` with `scope: "current"`, #137).** Adds a **Delete** button on the clip's `In use:` row with dry-run byte sizing and inline confirmation that stages and atomically removes the active take's files (rolling back on Windows file locks) while respecting existing checkpoint, split-clip, and comp-patch protection.
- **Rebuild ending button beside Generate clip (#137).** Adds a companion **Rebuild ending** (`rewrite` icon) button right next to `Generate clip` calling the exact same `queueBox(takeCount, {rebuild: true})` flow as `Ctrl+Click` (`⌘+Click` on Mac) whenever a following rendered clip continues from the selected clip—making ending rebuilds accessible on mobile and touch devices without a `Ctrl` key.

## [2.3.0] - 2026-12-05

> Import external and real-footage videos directly onto the Timeline with inline lane drop slots and lazy VAE editing, plus `pin_target_audio` for audio-reactive LoRAs and `@audio4+` uploaded audio lane slots.

### Added

- **External and real-footage video import onto the H3 Timeline (`imported-videos-1`, #136).** Import one or multiple existing videos (external AI clips or real camera/phone footage) directly onto any video lane via the inline dotted drop/click box (on blank lanes and right after the last clip on populated lanes) or drag-and-drop:
  - Instant CPU-only PyAV ingestion via streaming multipart `POST /h3c/timeline/import-video` (1 MB chunks, 2 GB limit, zero FFmpeg CLI subprocesses): clean 24/48/72 fps H.264/HEVC MP4s fast-copy while VFR, B-frame, rotated portrait (90°/180°/270°), odd-dimension, or `.mov`/`.webm`/`.mkv`/`.avi` files normalize automatically to CFR 24 fps MP4 (`max_b_frames=0`) with extracted PCM audio (or clean silent handling) and `_last.png` thumbnails.
  - Arbitrary clip durations lift H3's 362-frame single-clip cap (`IMPORTED_MAX_FRAMES = 144000`, `dropped_frames == 0`) with full non-destructive NLE parity (trim, slip/slide, razor split, freeze frame, tracks, mute/duck, Takes archive/restore with `box_patch`, checkpoints, and full/partial export).
  - Lazy on-demand H3 VAE encoding unlocks inline Visual AI (`ai_chunk`), Fix Frame (`keyframe_chunk`), AI audio-only (`ai_audio_only`), **Continue**, **Insertion Bridges**, and **Visual Memory** on imported clips—caching `<= 362f` clips under disposable `.latent_cache/` (keeping `<stem>.safetensors` immutable) and encoding only the bounded `[output_start_l, output_end_l)` window in memory for `> 362f` footage.
  - Non-blocking **Match Timeline size** helper, `"missing"` media status (skipped by **Render remaining**) with one-click **Relink video**, and full user guide with before/after inline edit walkthrough (`guide/build/import-videos.md`).
- **Audio pinning (`pin_target_audio`) for audio-reactive LoRAs (#135).** Adds `pin_target_audio` on `H3C_Timeline` (`audio_noise_mask = 0.0`) so audio-reactive workflows can lock target audio latents directly while generating video without duplicating the pinned reference slot in conditioning.
- **`@audio4+` uploaded audio lane slots & timing-preserving Replace/Restore (#134).** Allocates uploaded audio lanes from `@audio4+` sharing the voice pool (avoiding collisions with wired `@audio1..3` sockets), preserves audio lane timing and `box_windows` across Replace and Restore, and sorts soundtracks numerically.

### Fixed

- **Revise Clip canonical H3 formatting & structured retry (#133).** Enforces canonical MiniMax H3 section order, Singularity advanced guidance, and structured JSON retry when revising clips with AI.
- **Mixed-resolution patch compositing & mixed-orientation track export (#136).** `stacks.py` scales mismatched-resolution single-pass patches back to base clip dimensions instead of stream-copying at Timeline size, and `track_output.py` selects the smallest-area `(width, height)` tuple instead of independent minimums.

## [2.2.0] - 2026-12-04

> Prompt Block AI Assist across all structured prompt tabs (per-shot & whole-tab) with cohesive multi-field preview, one-click undo-clear, and single-step atomic Undo.

### Added

- **Prompt Block AI Assist (per-shot & whole-tab, #132).** Adds block-level AI generate, enhance, and refine assistance to the Clip Prompt Form (**Sections** tab) as a middle layer between whole-clip **Revise clip with AI** and single-field **Field Assist**:
  - Covers all 10 multi-field prompt blocks: clip-wide **Subjects & references**, **Reference retention**, and **Soundscape** (combining clip-wide soundscape + per-shot `Scene sound`), plus both per-`Shot N` and whole-tab **All shots** triggers on **Shots**, **Action**, **Camera**, **Effects**, **Lighting**, **Acting**, and **Continuity**.
  - New `POST /h3c/prompt/block-assist` endpoint (`h3_continuity/field_assist.py`, `h3_continuity/routes.py`) supporting both wired ComfyUI `Generate Text` nodes and OpenAI-compatible HTTP endpoints, with strict JSON Schema output + tolerant `<think>`/flat-JSON parsing, `Short`/`Detailed`/`Elaborate` writing styles, per-field sanitization, server-side non-clearable protection (`subject_description`, `shot_description`, `dialogue_words`), and shared concurrency/cancel guards.
  - Inline multi-field Preview (`web/h3c_field_assist.mjs`, `web/h3c_prompt_form.mjs`) showing editable changed rows with `New` / `Updated` / `Cleared` badges, one-click **Keep** to undo clearing, **Refine** / **Try again** / **Discard**, and one-step atomic `Ctrl+Z` Undo via `PromptFormPanel.applyBlockFields` while preserving Cast links, `@slot` bindings, `[Shot N]` timestamps, and dialogue speaker metadata.

## [2.1.0] - 2026-12-04

> Structured MiniMax H3 AI clip output, Prompt Field AI Assist writing styles, deduplicated shot detail tabs, trimmed/split clip-length accuracy, and multi-browser reference/still sync fixes.

### Added

- **Prompt Field AI Assist writing styles & 3-tier field length boundaries (#129).** Added a session-persistent **Short** (default) / **Detailed** / **Elaborate** writing-style selector to Prompt Field AI Assist in both Compose and Preview (**Try again** & **Refine**), backed by 3-tier per-field length boundaries (`token` / `cue` / `narrative`) across all 44 eligible fields and compact core H3 rules for **Short** mode (`POST /h3c/prompt/field-assist` remains backwards-compatible).
- **Advanced-mode AI clip revision & structured MiniMax H3 JSON output (#128, #131).** **Revise clip with AI** and **Apply feedback** now forward the clip's **Advanced** mode state (`advanced: true` when toggled on or when advanced cues exist) and raise the token budget so local models never truncate mid-JSON. `expand_clip` now requests strict structured JSON schemas (`CLIP_STRUCTURED_*` / `CLIP_ADVANCED_*`) compiled deterministically into canonical MiniMax H3 section order (`subject_definitions` → `summary` → `retention_analysis` → `detailed_description` / `integrated_multimodal_description` → `overall_soundscape` → `non_diegetic_music`) with column-0 `SHOT_FIELDS` cues and native dialogue/timestamp formatting.
- **Deduplicated Shot Detail tabs (#126).** Moved per-shot camera, action, and scene-sound cues out of the **Shots** tab into dedicated **Action**, **Camera**, and **Soundscape** tabs (alongside **Effects**, **Lighting**, **Acting**, and **Continuity** under **Advanced**), preserving duplicate `Action` hints and avoiding `Action 1` numbering collisions.

### Fixed

- **Structured prompt form authoring, `[Add shot]`, and Cast binding integrity (#131).**
  - Fixed `_apply_cast_bindings` and added canonical H3 structure repair so shots, style text, and `Sound:` lines can never leak into `subject_definitions:` / `<Subject N>` definitions (always emitting `detailed_description:` and `overall_soundscape:`).
  - Fixed `[Add shot]` doing nothing (and appending `[Shot 1]` inside the last `<Subject N>`) when other H3 sections existed without a visual section; it now inserts `detailed_description:` or `integrated_multimodal_description:` at the canonical section position.
  - Enabled filling any **Advanced** tab or **Scene sound** field without creating a shot first; Shot 1 fields render immediately and scaffold `[Shot 1]` in canonical section order on first edit (upgrading `integrated_multimodal_description:` → `detailed_description:` if subjects are added later).
  - Polished Prompt Form UI: moved the AI sparkle/wand button inside the input box (top-right, scrollbar-aware), converted subject row actions (`Add source`, `Unlink from Cast`, `Remove entry`) into compact icon buttons in the description label row, visually separated section-level add controls in `.h3pf-section-footer`, and renamed `Add definition` → **Add subject / reference**.
- **Honor visible trimmed/split clip length across inspector, generation, and downstream tools (#130).** Inspector length labels, Settings (`Exact length` / `Frames`), node face, whole-clip generation (`commitClipEditsForRender`), carry-conflict checks, `shotTiming`, dialogue/audio windows, `visual_memory`, `story_check`, and `story_writer` now consistently use visible trimmed/split/freeze frame lengths instead of raw untrimmed `box.frames`.
- **Reference preparation & multi-browser sync conflicts (#125, #127).** Prevented `writeTimeline` cache poisoning, recovered orphaned reference preparation candidates, and stopped false external sync conflicts across multiple browser tabs during reference and still generation.

## [2.0.0] - 2026-12-03

> Major release bringing non-destructive video editing, unified SQLite Studio persistence & Story authoring, Prompt Field AI Assist, and full parity with `v1.7.0`–`v1.9.0`.

### Added

- **Non-destructive video editing, range patches, and NLE timeline controls (#113).** Mark any `[In, Out]` span on a rendered clip for Arm A visual chunk regeneration, instant CPU `Mute`/`Duck` or Arm D AI audio regeneration, and keyframe-first `Fix Still Frame` (`keyframe_chunk`), alongside non-destructive trim/slip/slide, razor split (`S`), Branch-from-Frame, Freeze Frame, ruler markers (`M`), multi-take batching (`1..6` seeds), DAW-style take comping, two-tier Instant CPU vs GPU Flatten, unblocked Insertion Bridges with **AI Draft Bridge**, and a persistent Stage transport bar (`<Space>`, `J`/`K`/`L`, `I`/`O`, `←`/`→`).
- **Prompt Field AI Assist (Generate, Enhance & Refine, #122).** Per-field wand/sparkles buttons across all 44 eligible fields in the Clip Prompt Form **Sections** tab (`POST /h3c/prompt/field-assist`), backed by wired ComfyUI `Generate Text` or OpenAI-compatible HTTP endpoints, with inline steering, **Refine**, **Try again**, atomic `Ctrl+Z` undo, and full clip/shot/Cast context.
- **Smart Local AI VRAM retention & conservative auto-fit unload.** Local OpenAI-compatible HTTP AI servers (Strata, Unsloth Studio, LM Studio, Ollama) stay hot across consecutive Studio AI calls without per-call reload/unload churn; right before any ComfyUI image, video, or GPU job executes, `H3C_ReleaseLocalAI` measures live CUDA + Aimdo VRAM headroom to skip unloading on large GPUs with verified headroom or unload safely before allocation whenever headroom is tight or unknown.
- **Standalone native ComfyUI `Generate Text` multimodal routing & unified Studio Story (#112, #113).** Wire ComfyUI's native `TextGenerateV2` / LLM node directly to `H3C_Timeline.text_generator` (`examples/h3c_timeline_generate_text_editing.json`) with zero `H3C_Story` node required; includes `H3C_ChunkMediaSource` automatic model-family media routing (`Qwen 3.5/3.8`, `Gemma 4`, keyframe fallback), unified `studio.sqlite3` project & checkpoint persistence, Projects Library Manager (`Ctrl/Cmd+K`), live external update sync, and a pure Entity Registry Cast panel.
- **Synced `v1.9.0` on-demand full video joining and `#120` still workflow detection.** Full video, Video so far, Partial video, and Track output build on demand via `POST /h3c/timeline/video/build` (`draft` packet-copy preview + explicit `Export master` seam-blended encode), with full support for edited, split, frozen, and multi-layer clips and switch/combo/renamed-subgraph still-workflow discovery.

### Fixed

- **Upgrade migration safety across `v1.7.x -> 2.0`, `v1.8.0 -> 2.0`, and `2.0.0-rc.x -> 2.0`.** Restored automatic one-time `h3c_state/*.json` and `h3c_agent/projects/*.json` import on direct `v1.7.x` upgrades; preserved `timeline.story` fields (`premise`, `rules`, `template`, `idea_images`, `continuity_notes`, box `beat`), `story_names` aliases, cached `image-descriptions`, `agent_projects` (`workflow_api` + standalone MCP registrations), and `v1.8.0` independent-sequence checkpoint organization; deduplicated `2.0.0-rc.x` legacy imports; and marked migrated legacy checkpoints timeline-only (`active_takes = null`) so restoring them never displaces active rendered clips.
- **Persistence, sync, locking, and rendering hardening.** Guarded `shouldSyncProjectEvent` against cross-tab sequence hijacking on shared/default sequence names; awaited `saved.ready` before `migrateLegacyStoryOnce`; preserved loaded project titles on first edit and duplicate/import; passed `client_id` through Library Manager metadata updates; moved `"Before restore"` checkpoint creation after Phase 1 validation; checked cross-project checkpoints before deleting sequence media; switched `flatten`, `project_store`, and `partial_video` to per-sequence `sequence_lock(folder)` with unique `mkstemp` staging files; skipped `source_take` / `freeze` clips in `H3C_Timeline.execute()` next-box selection; fixed `partial_video.start_build` `restack` commit on edited/layered `video_slices` projects; restored `v1.7.2` Vue `Proxy` `cloneJSON` in `h3c_timeline.js` and `v1.7.3` perf paths (`flush({ifDirty: true})`, $O(N \log N)$ `visibleSpans`, `TakesPanel.askPatch` dedupe/abort, `_FAST_EXECUTOR` route offloading); hardened "+ New project" conflict/typing flushes; restricted `<Space>` playback to non-Focus pages; and enabled 64-bit `BigInt` patch seeds and canonical-JSON mismatch checks.

### Breaking Changes

- **Legacy HTTP routes removed:** `/h3c/state`, `/h3c/stories/*`, `/h3c/story/{write,current,taken}`, and `/h3c/generations/*` are replaced by `/h3c/projects/*`, `/h3c/library/*`, and `/h3c/story/{outline,expand,ripple,chunk-edit,bridge-draft,settings}`.
- **MCP adapter lockstep upgrade:** Native agent targets now require `project_id` instead of legacy `graph` / `story_node`. Update `mcp_adapter` alongside the ComfyUI node pack.
- **`H3C_Story` deprecated:** Existing workflows with `H3C_Story` load cleanly as a one-way migration shim into Studio (`timeline.story`), after which the node can be removed.
- **Existing `tracks` (non-sequential) and `video_slices` takes:** Due to `layout_key` updates (`video_slices` hashing and `tracks` start decoupling), previously rendered takes in those two modes may display as outdated after upgrade while remaining playable as kept takes.

## [2.0.0-rc.4] - 2026-12-03

> Pre-release candidate built from `feat/h3-story-rewrite-magnetic-cut` (synced with `main` / `v1.8.0` and `v1.7.3`; not yet merged to `main`).

### Added

- **Prompt Field AI Assist (Generate, Enhance & Refine).** Adds per-field wand/sparkles buttons across all 44 eligible fields in the Clip Prompt Form **Sections** tab (`web/h3c_field_assist.mjs`, `web/h3c_prompt_form.mjs`), backed by unified ComfyUI `Generate Text` + OpenAI-compatible HTTP readiness (`POST /h3c/prompt/field-assist`, `h3_continuity/field_assist.py`). Includes an inline steering direction bar with editable preview, **Refine**-before-Accept, **Try again** (`seed_offset` variation), atomic `Ctrl+Z` undo, stale-edit/leave-guard protection, and full clip/shot/Cast context.
- **Synced `v1.7.3` performance fixes and `v1.8.0` SQLite Studio store + Projects Library Manager.** Brings the upstream `v1.7.3` backend/frontend latency fixes and `v1.8.0` SQLite persistence (`studio.sqlite3`) + Projects Library Manager (`web/h3c_library_manager.mjs`, `/h3c/library/*`) from `origin/feat/h3-story-rewrite-magnetic-cut` into the `2.0.0` release candidate.

## [2.0.0-rc.3] - 2026-12-03

> Pre-release candidate built from `feat/timeline-video-editing` (synced with `main` / `v1.7.1`; stacked on #112 / #113, not yet merged to `main`).

### Fixed

- **Synced `v1.7.1` 64-bit `BigInt` serialization fix and stripped execution-only still provenance (#116).** Brings `v1.7.1` `stringifyJSON` fixes across `h3c_image_jobs.mjs`, `h3c_timeline.js`, `h3c_takes.mjs`, and `h3c_reference_replacements.mjs`, plus `image_recipe.prepare` stripping of `body`/`pin` from `provenance['references']`, into the `2.0.0` release candidate.
- **Hardened RC persistence and sync clients for 64-bit `BigInt` values.** Switched `ProjectStoreClient` (`h3c_project_store.mjs`), `StoryClient` (`h3c_story_client.mjs`), `canonicalJson`/`bindProjectState` (`h3c_project_switch.mjs`), Studio JSON export (`h3c_studio.mjs`), and RC `h3c_timeline.js` flatten/status-key paths to `stringifyJSON`/`parseJSON` so 64-bit seeds and nanosecond file stamps never crash project saves, reloads, exports, or external sync diffs.

## [2.0.0-rc.2] - 2026-12-03

> Pre-release candidate built from `feat/timeline-video-editing` (synced with `main` / `v1.7.0`; stacked on #112 / #113, not yet merged to `main`).

### Added

- **Synced `v1.7.0` video-to-still continuity inheritance and VL grounding (#115).** Brings full `v1.7.0` frame-still continuity inheritance (`continue`, `scene`, `scene_tail`, `selected`, `cast`), VL continuity notes with prompt conflict scrubbing (adapted to the unified `project_store` / `story_writer` backend), and the per-target **Video continuity** switch (`still_continuity: "off"`) into the `2.0.0` release candidate while preserving `patch_frame` (`Fix Still Frame`) `<Picture 1>` anchoring.
- **Editing skill and documentation updates.** Adds the `h3-continuity-editing` agent skill (8 skills total) and updates the README and user guide for non-destructive video editing, range patches, and standalone `Generate Text` workflows.

## [2.0.0-rc.1] - 2026-11-30

> Pre-release candidate built from `feat/timeline-video-editing` (stacked on #112 / #113; not yet merged to `main`).

### Added

- **Non-destructive video editing and surgical chunk regeneration (`clip-edits-1`, #113).** Select any `[In, Out]` sub-clip span on a rendered clip and regenerate only that section via Arm A (`REF2VA` + exact zero-VAE 17f dual-end pins + `H3C_ContinuityProtection` + single-pass Video VAE decode) with honest **Keep original ending** vs **Continue to end** exit modes, multi-take batching (`1..6` seeds), DAW-style take comping (**Add to Comp**), two-tier **Instant Flatten** vs **GPU Flatten**, and take GC protection across active edits and checkpoints.
- **Standalone native ComfyUI `Generate Text` multimodal chunk routing (#112, #113).** Connect a native ComfyUI `TextGenerateV2` / LLM node directly to `H3C_Timeline.text_generator` with zero `H3C_Story` node required (`examples/h3c_timeline_generate_text_editing.json`). Adds `H3C_ChunkMediaSource`, automatic model-family media routing (`Qwen 3.5/3.8` video, `Gemma 4` video+audio, keyframe fallback), and `/h3c/story/chunk-edit` + `/h3c/story/bridge-draft` multi-turn AI endpoints.
- **Audio-only range patches: instant CPU `Mute`/`Duck` and Arm D AI audio regeneration (#113).** Apply instant CPU `Mute` or `Duck` (`-60..+12 dB`, 20 ms cosine ramps, zero-reencode video stream-copy) or Arm D AI audio regeneration (40 Hz audio-tick masking with frozen video latents, `H3C_ContinuityProtection` passthrough, raw `audio_vae` decode + lazy fallback + 20 ms cosine splice).
- **Keyframe-first surgical still fix (`keyframe_chunk`, #113).** Pure-PyAV `/h3c/patches/extract-frame` (24/48/72 fps and archived `source_take`), `Fix Still Frame` pinning the extracted frame as `<Picture 1>` in `H3C_MiniMaxH3ImageStill` / custom still workflows, retouched still upload (`/h3c/stills/import`), and `MiniMaxH3AddGuide` anchoring combined with Arm A.
- **NLE timeline controls, unblocked insertion bridges, and redesigned Studio editing UX (#113).** Persistent SVG transport & editing bar inside the Timeline panel (`<Space>` play/pause across tabs, `J`/`K`/`L`, `I`/`O`, `←`/`→`), `24px` ruler with draggable playhead scrubber handle, non-destructive trim/slip/slide, razor split (`S`), Branch-from-Frame, Freeze Frame, ruler markers (`M`), multi-select, unblocked Insertion Bridges with **AI Draft Bridge**, full-width collapsible `Edits on Clip N` tray, and compact tabbed `PatchInspector` (`Edit | Settings | Takes`).
- **Unified `h3c_projects` persistence, lightweight checkpoints, and live external sync (#112).** Rewrote Story persistence around unified `h3c_projects` storage with lightweight checkpoints, simplified Cast/Bible into a pure Entity Registry, added dual AI backend support, live external update sync without page refresh, and background partial-video builds while preserving the classic 3-column Studio UI.

### Changed

- **Unified PyAV clip compositor (`h3_continuity/stacks.py`) and lazy `H3C_SaveSegment` (#113).** Single-pass PyAV video/audio composition with packet stream-copy fast paths, lazy VAE decode skipping on audio-only/flatten runs, unified `timeline.base_start` across dialogue and audio lanes, and reversible soft `seam_warnings` when trimming or editing a continuing clip's tail.
- **Pure-PyAV, zero-bundler architecture preserved.** Zero FFmpeg CLI subprocesses; `h3_continuity/layers.py`, `h3_continuity/timeline_api/`, and `h3_continuity/replacement.py` (`UNAVAILABLE = True`) remain untouched.

## [1.9.0] - 2026-12-03

### Added

- **On-demand full video joining, fast packet-copy draft previews, and explicit Master export.**
  - **Zero automatic joins during renders & edits:** `/h3c/timeline/status`, Timeline `H3C_SaveSegment` saves, and `H3C_Timeline.finish()` no longer automatically re-encode `_full.mp4`, `_sofar.mp4`, `_partial.mp4`, or `track_output` videos after every clip render or Timeline edit. Legacy non-Timeline `H3 Sequence` / `H3 Continue` chains still honor `write_full_video`.
  - **Two-tier movie joining (`POST /h3c/timeline/video/build`):**
    - **`draft` preview (`quality: "draft"`):** Clicking **Full video** (or **Video so far** / **Partial video**) builds on demand without continuation seam blending, allowing compatible H.264/HEVC clips to mux via fast PyAV packet copy (`_draft.mp4`, `_sofar.mp4`, `_partial.mp4`) with a `veryfast` fallback when formats differ. Complete zero-seam timelines that packet-copy cleanly promote directly to master `{name}_full.mp4` under `sequence_lock(folder)`.
    - **`master` export (`quality: "master"`):** Dedicated **Export master** button runs full continuation seam blending, exposure smoothing, and `medium` encoding into `{name}_full.mp4`, supersedes any draft, and is never downgraded by subsequent draft requests.
  - **Non-blocking partial & track builds:** Moved `partial_video` off the synchronous status lock onto background threads (`partial_video.start_build`), added `draft` / `master` tiers to `track_output.py` under per-sequence `sequence_lock(folder)`, kept `/status` strictly manifest-only (`video_export` capability metadata with zero `av.open()` calls), isolated Managed Timeline API v1 project status from native drafts while keeping synchronous master artifact finalization, and updated `examples/external_timeline.py`, `tools/smoke.py`, and docs (`TIMELINE-FULL-VIDEO.md`, `EXTERNAL-TIMELINE.md`).
  - **Studio player UX:** Enables **Full video** whenever rendered clips are buildable, keeps default view on the active clip take, shows **Export master** and a `Draft preview · seams not blended` badge when seams await master export, and wires both Bridges **Play region** and Clip **Play join** to build and seek on demand while cancelling pending play/seek if the user leaves `'full'` view or closes Studio.

### Fixed

- **Still workflow detection with renamed subgraph labels, switches, combos, and reroutes (#120).** Improved still-workflow discovery across renamed subgraph nodes and routed/switched widget graphs.

## [1.8.0] - 2026-12-03

### Added

- **SQLite Studio store (`h3_continuity/studio_db.py`, `user/__system/h3c_projects/studio.sqlite3`).** Moves Studio structured persistence (`saved_state`, `story_library`, `story_names`, `story_checkpoints`, `agent_api/projects`, project organization metadata, single-level folders, and FTS5 full-text search) onto Python stdlib `sqlite3` in WAL mode with non-destructive automatic migration from existing `h3c_state/*.json` and `h3c_agent/projects/*.json` files. Sequence media folders (`output/h3_sequences/`), previews, API keys (`keys.json`), and Managed API records (`h3c_api/records.sqlite3`) remain separate.
- **Minimal Projects Library Manager (`web/h3c_library_manager.mjs` + `/h3c/library/*`).** Replaces buried/flat project dropdowns with a compact header project trigger (`<title> ▾`, `Ctrl/Cmd+K`) and a keyboard-first `<dialog>` manager featuring instant search, sort (`Updated`, `Name`, `Clips`), pinning, flat single-level folders, Archive and Trash (soft-delete + restore), inline rename, duplicate, conditional **Duplicates** (with one-click **Select extras**) and **Empty** cleanup filters, multi-select bulk actions with partial-failure reporting, Timeline-only workflow guidance, and mobile `<= 600px` sheet support. Also prevents eager persistence of untouched 0-clip `Project-<hex>` drafts and cancels pending autosaves when trashing or deleting the active project.

## [1.7.3] - 2026-12-03

### Fixed

- **Slow Studio requests, multi-second stalls, and cascading 60 s timeouts on large timelines.**
  - **Backend reference/prompt & timeline derivations:** Added a pure-JSON fast path and per-`Timeline` memoization for `reference_assets.native_prompt()`, `timeline.assemble_prompt()`, `box_slots()`, `layout_key()`, `effective_plates()`, `guide_chain()`, `plate_chain()`, `text_chain()`, `memory_sources()`, `box_start()`, and `resolved_audio()` (with automatic invalidation on `Timeline`/`Box` mutation), plus stat-keyed caching in `stills.pin_image()`, `refmods.resolve()`, `image_descriptions.local_vision_models()`, and O(1) position maps in `story_bible.status()`.
  - **Backend locking, latent/take I/O, and thread-pool isolation:** Replaced global `SEQUENCE_LOCK` contention with per-sequence reentrant reader-writer locks (`nodes.sequence_lock` / `sequence_read_lock`), unified `takes.status(follow=True)` into a single-pass flow with manifest-stamp validation, added single-open `store.load_video_edge()` + stat-keyed LRU caching for `stale_continuation_problem()` and `takes.saved_takes()`, short-circuited `takes.joins()` on `_parent()` with neighbor memoization, eliminated per-take `os.path.realpath()` overhead in `stills.sources()` while preserving symlink/reparse containment guards, deferred heavy full-video soundtrack audio work onto the background thread, and isolated heavy sequence routes (`_SEQUENCE_EXECUTOR`) from fast routes (`_FAST_EXECUTOR`) with event-loop offloading, cancellation propagation, and in-flight read-only coalescing (`_single_flight`) in `routes.py`.
  - **Frontend request storms & UI algorithms:** Added single-flight coalescing and `AbortController` cancellation for `/h3c/timeline/status` and `/h3c/timeline/takes`, tab-gated `FrameImages.showEnding()` and `loadSources()` to the Still tab with lazy activation and fresh-status reuse in `readBoundary()`, fixed the `setStatus({ok:false})` -> `TakesPanel` failure cascade, deduplicated `CastPanel` bible refreshes and `StoryHost` idle saves, replaced `structuredClone(state)` in `flfConversion()` with a shallow copy, replaced `JSON.stringify` polling diffs in `h3c_saved_state.mjs` with shallow key checks, hoisted shared `tracks`/`audio` render indices across `TimelineEditor` and `TrackEditor` with sweep-line overlap/visibility passes, and refreshed content-hash `?v=` module tags.

## [1.7.2] - 2026-12-03

### Fixed

- **Vue `Proxy` `DataCloneError` when queueing clips on ComfyUI 0.47+ (#114).** Replaced `structuredClone()` calls on ComfyUI-owned objects (`app.graphToPrompt()` snapshots, `graph.serialize()`, and `node.properties`) with the `BigInt`-safe JSON cloner `cloneJSON` across `h3c_stills.mjs` (`isolateVideoPrompt`, `captureStillBody`), `h3c_story_library.mjs`, `h3c_story_archive.mjs`, `h3c_story.js`, and `h3c_timeline.js`. Workflows using object-valued reactive widgets (such as `rgthree-comfy`'s Power Lora Loader) or reactive subgraph/extra state now queue and capture without throwing `#<Object> could not be cloned` / `Proxy object could not be cloned`.

## [1.7.1] - 2026-12-03

### Fixed

- **64-bit `BigInt` serialization crash in still generation and continuity receipts.** Switched raw `JSON.stringify` calls across `h3c_image_jobs.mjs`, `h3c_timeline.js`, `h3c_takes.mjs`, and `h3c_reference_replacements.mjs` to `stringifyJSON` so 64-bit seeds and nanosecond file stamps (`> 2^53`) serialize cleanly during still recovery, status polling, regeneration checks, and reference description updates without throwing `TypeError: Do not know how to serialize a BigInt`.
- **Stripped execution-only continuity payloads from still provenance.** `image_recipe.prepare` now strips `body` and `pin` from `provenance['references']` (keeping them only in `H3C_StillImageSource` inputs), preventing still receipts from embedding recursive timelines or nanosecond `st_mtime_ns` stamps.

## [1.7.0] - 2026-12-02

### Added

- **Video-to-still continuity inheritance.** Frame still generation (First, Last, and Shot targets) now automatically inherits the clip's active video continuity and visual memory settings (`continue`, `scene`, `scene_tail`, `selected`, and `cast`, with fallback to within-box and same-scene accepted guides when clips are not yet rendered). Resolved video frames—including closing/last frames, mid-action frames, scene-start anchors, selected moments, cast appearances, and layer renders—are injected as `video continuity` reference pictures across pixel still workflows (**P-H3-Image Still**, **MiniMax H3 Image Still**, **Qwen**, and custom `still_image` subgraphs), prioritizing same-scene rendered video frames as the primary environment reference.
- **Vision-language (VL) continuity notes and prompt conflict scrubbing.** When a vision provider or local ComfyUI VL model is available, `still_prepare` analyzes resolved continuity frames against the previous and target prompts (cached per source/prompt) to append concise visual continuity facts, strip video-only sections, and remove conflicting preamble phrases.
- **Per-target Video continuity switch and provenance in Studio.** The Frame Images panel now shows the active continuity mode, resolved clip/frame sources, unrendered-source hints, and a **Video continuity** switch (`still_continuity: "off"` opt-out persisted in Timeline state and API contracts), while each candidate's **Render details** records the applied continuity mode, reference frames, skipped sources, and VL summary.

## [1.6.0] - 2026-11-28

### Added

- **Scene maps per clip and `H3C_SceneMap` node (#87).** A clip's **Scene map** switch adds a top-down plan with the camera and characters, edited on its own page with **Opening** and **End** tabs. Fresh T2VA and Ref2VA clips get the map in words on their first shot, Ref2VA clips can send the map picture as a storyboard reference, pixel still recipes get it as a 1 MP reference (using the end layout for Last stills), continuing clips start where the previous map ended, markers link to Cast entries, and **H3 Scene Map** (`H3C_SceneMap`, `21` nodes total) draws a map for still generators. Projects with a map enabled require `scene-map-1`.
- **`scene_tail` ("Scene tail (latest)") visual memory mode and posture warning (#103).** Anchors cut clips after posture or blocking continuations to the previous clip's tail frame without pulling `scene_start@0`. Studio's Visual memory panel now shows resolved `box@frame` anchor IDs and surfaces a posture-change warning with a one-click **Use Scene tail** button whenever `Scene (auto)` follows a continuation.
- **Multi-track & partial-video continuation seam parity (#110).** Preserves max segment FPS (e.g. 48 fps interpolated outputs) on multi-track builds while keeping the timeline clock in 24 fps units, stamps `_overlap.mp4` sidecars, and applies pairwise continuation overlap blending with 1 s decaying exposure matching across multi-track and partial-video exports.
- **Studio & TrackEditor continuity diagnostics (#110).** Abutting `TrackEditor` **+ Clip** additions default to `cut: false`; lane clips show status, cut, and warning badges; the Check panel surfaces `continuity.warnings`, `Screen FX` (`about: 'fx'`), `seam_flash` / `contrast_drop_ratio`, backend `seam_warnings`, pre-render `lintScreenFx` / `lintContinuationPair`, one-click **Play join**, `setCut(false)` stale-transition cleanup, Ctrl/Cmd+click `{rebuild}`, and outdated-take `entry.reason`.
- **Agent skill pack overhaul and global installer (#110).** Rewrote all 7 `skills/h3-continuity-*/SKILL.md` skills with explicit trigger keywords, tight size bounds, and full schema coverage, and expanded `skills/install.py` to link all global agent skill folders (`~/.agents`, `~/.claude`, `~/.claude-work`, `~/.codex`, `~/.cursor`, `~/.dsh`, `~/.gemini`, `~/.gemini/config`).

### Fixed

- **Continuation contrast flash on `t2va` joins (#111).** Restored `continuation_guide: true` (**On**) as the default so mild exit motion no longer drops the frame-0 continuation anchor, kept `t2va` continuations guided even when `"auto"` is selected, raised `EXIT_MOTION_THRESHOLD` from `1.5` to `3.5`, and added `contrast_drop_ratio` / `seam_flash` checks.
- **Audio seam phase flanging, `frames % 3 == 2` tail dips, and hard-cut clicks (#110).** Aligned carried audio crossfades to H3's 40 Hz latent tick boundary (`carried_local_sample` / `assemble_entry_audio`), guarded `frames % 3 == 2` tick-deficit tails with a 2 ms taper, and added a 3 ms step-bridge declick across hard cuts.

## [1.5.0] - 2026-11-28

### Added

- **Seamless continuation overlap blending and interpolated-FPS midpoint restoration.** `H3C_SaveSegment` now saves the trailing decoded overlap frames into a versioned `_overlap.mp4` sidecar alongside `exit_motion` telemetry. When assembling full video across continuations, `media.build_full_video` replaces Box A's trailing `k - 1` frozen interpolator duplicate frame(s) (48 fps+ RTX / RIFE) with Box B's true cross-seam interpolated midpoint(s), crossfades the preceding identical carried frames to eliminate VAE 5-token chunk-split pops, and applies a clamped (`[0.88, 1.12]`) raised-cosine decaying exposure match across the join while keeping fast packet-copy on cuts and clips without active seams.
- **Motion-adaptive `continuation_guide` (`"auto"` default).** `continuation_guide` now supports `"auto"`, `true`, and `false` across the Timeline schema, API contracts, and Chain Settings UI (**Auto / On / Off**). Under `"auto"`, moving clip exits (`exit_motion >= 1.5`) automatically skip pinning the last frame onto the first generated 4-frame token—preventing boundary dead-stop braking—while near-static exits retain the pose pin.
- **Screen-FX and cross-box continuation linting.** Added negation-aware `lint_screen_fx`, `lint_continuation_pair`, and `lint_timeline` checks in `h3_prompt_validate.py` / `prompt_fields.py` (respecting user-requested FX via `allowed_context`), flagging unsolicited analog/post-FX triggers (`35mm`, `film grain`, `vignette`, `crackle`, `lens flare`, etc.), abrupt framing jumps, speed polarity flips, and same-scene lighting drift across continuing boxes.
- **Upgraded Continuity Check, seam telemetry, and Vision QC.** Lowered `check_frames.LIGHTNESS_STEP` from `10.0` to `4.5 L*`; added FPS-scaled adjacent-box luma ramp checks, symmetric H+V radial vignette detection, 1024px-normalized smooth-region crackle detection, native-FPS 1-step `seam_freeze`, zero-mean `motion_speed_ratio`, `seam_checks.latent_overlap_mismatch`, and `stale_continuation` / reset-aware `mixed_protection` / `missing_guide_frames` status warnings. Updated Vision QC instructions to actively report unrequested screen FX and same-scene exposure jumps.
- **Rebuild continuity from a new clip ending (#108).** Ctrl/Cmd+click **Generate clip** on a clip whose following clip continues it to give that clip a new ending and rebuild downstream continuity, including timelines with linked render settings.

### Fixed

- **Inter-box brightness jumps and cross-scene anchor poisoning in H3 Continuity Protection.** Replaced the flat step-function clip-wide mean pull in `protection.py` with carried-tail seam anchoring (`compute_carried_tail_stats`), an 8-token cosine feather toward a soft-clamped scene-root target (`same_shot=True`) or strict carried-tail mean anchoring (`same_shot=False`), per-token local mean smoothing, opening/ending seam strength ramps, a split final-step schedule (holding mean alignment `>= 0.85x` while tapering `std`/`hf` to `0.5x`), `PHASE1_STD_HEADROOM = 1.15`, and `post_cfg` sampling stabilization for CFG>1 safety. Fixed `_resolve_root` so `new_scene=true` cuts always start a fresh exposure root instead of inheriting earlier scene or character-only anchors, reset roots cleanly on `plate_changes`, tightened `load_anchor_clip` token counting, and scoped memory-reference stabilization to tagged `h3c_memory` blocks.
- **Multi-track BT.709 color matrix and `sRGB <-> HDR` round-trip accuracy.** `track_output.py` now decodes with explicit `itu709`/`bt2020` colorspace handling and encodes with `reformat(..., dst_colorspace=BT709)` and `set_video_color_properties`, and `color.py` unifies `sRGB -> HDR` onto the exact BT.2408 inverse OOTF.
- **Motion-velocity braking and unsolicited screen-FX triggers in Story generation.** Continuing boxes now compile a carry-through exit instead of instructing H3 to stop and hold; `terminal_state` carries `lighting`, `camera_motion`, and `subject_motion` into the next box during normal Story writes; `CONTINUATION` locks pace, framing, exposure/lighting, and clean frame surface; structured camera moves are no longer dropped when `"camera"` appears in prose; `story_stages.freeze` guards against severe under-fill slow-motion stretching; `timeline.join_prompts` inserts shared prompts at clip-header scope before `[Shot 1]`; default prompt/template examples now favor clean modern optics under CFG=1 turbo; and `story_audio.py` restricts `"crackling"` to fire, electronic, and machinery sounds.

## [1.4.1] - 2026-11-26

### Fixed

- **The prompt form's Advanced switch shows its fields again (#107).** Turning Advanced on only added choices to each shot's **add detail** list, so nothing visible changed. It now adds the tabs Action, Camera, Effects, Lighting, Acting and Continuity after Shots, each listing every shot with all of that category's fields ready to fill; empty fields add no prompt text. Shots keeps the basic details.
- Typing a space at the end of a shot detail field no longer leaves stray spaces in the prompt.

## [1.4.0] - 2026-11-26

### Added

- **Overtime degradation protection on H3 Continuity Protection (#94)** (`strength` default `0.70`, `mode` `'full'` | `'contrast_only'`, plus optional experimental native `attention_balance` / `attention_blocks`):
  - Traces continuations (`same_shot` exit-tail anchor, last 12 played tokens) and `ctx=0` visual-memory cuts (`scene`, `selected`, `cast`, following explicit scene memories across `new_scene=true` flashbacks while leaving fresh `new_scene=true` + `memory='off'` scenes untouched) back to the clean scene root.
  - Applies H3 phase-aware (`t % 5 == 0` 1-frame vs `t % 5 != 0` 4-frame) per-channel mean alignment, upper-clamped channel std, and replicate-padded 3x3 high-frequency overshoot damping in `x0` sampling steps (tapering linearly from `1.0x` through `75%` progress to `0.5x` at the final step) and on `cond_video_latents` `video` / `video_audio` references (leaving keyframes and `image` refs untouched). Compatible with Veda Sparse Attention as well as native dense attention.
  - Restores exact carried video/audio and frozen ending regions in both normal and denoised sampler outputs, bypasses H3 Disk Cache for protected continuations and `cut_memory` clips while keeping cache hits on disabled/fresh/bridge/replacement/layer pass-throughs, and validates executed sampling receipts pre-save.
  - Verified on the 5-clip sequential Veda Ref2VA chain (`ΔE76 = 4.73–10.98 -> 0.28–1.47`, `carryErr = 0.0`, flow preserved), Clip 11 cut-memory rescue (`ΔE76 = 8.31 -> 1.35`, `crush = 15.7% -> 10.2%`, halos eliminated), Box 9 fresh flashback pass-through (`ΔE76 vs orig = 0.21`), and `mode='contrast_only'` on the 10Eros DP2 wall-onset fixture (`common wall_luma 75.71` vs `73.82` baseline, `flow = 0.461` vs `0.453`).
- Explicit README, long-chain guide and third-party credits for roycho87's Geiru Context Suite, ethanfel/Lumifel's H3 Context Loop, and ckinpdx's Carry Attention (ComfyUI-MMH3Tools).

### Fixed

- **Keep the connected image generator in the Cast reference panel (#105).** Reads the image generator independently from the reference catalog, retries stale catalog reads instead of discarding the generator state, and distinguishes loading, read failures, and genuinely missing pixel image recipes.
- **Renumber named Cast ids so a Timeline's renders stay visible (#106).** Converts non-`e<N>` Cast entity ids in the bible, clip schedules, and clip casts when opening a Timeline in the editor and saves the updated ids immediately, while rejecting invalid bible entity ids on load/write with an error naming the offending id.

## [1.3.1] - 2026-11-25

### Changed

- **Selected moments are picked from the playing video.** Choose an earlier clip and its rendered video plays in the panel; **At** follows the playhead (type a time to jump there). Type what to remember next to **Remember** and press it, or Enter, to keep that exact moment. Remembered moments are listed with their clip and time, an editable description, **Show** to play from there and **Remove**. Moments a cut remembers on its own are listed apart, under **Also remembered at the cut**, and the mode's explanation is shorter.

## [1.3.0] - 2026-11-19

### Added

- **See, edit and switch off the text added to a reference's image prompt.** Each reference now has an **Also sent with this prompt** section listing what the Studio puts around your description (the sheet layout, the Visual style, and the empty-place lines for locations and scenes). Edit any part, or untick it to leave it out, for that reference only; the Story style and every other reference stay as they are. A reference with edited or switched-off parts is marked, and changing a part makes that reference's approved image out of date.
- **Pick a character sheet layout from pictures.** A cast reference chooses between two layouts, shown as small diagrams: two head studies with four whole figures (a person), or one head study with a two-by-two of headless body views (a creature). A third choice lets you write your own layout; put `{description}` in it where the character description should go. Both built-in layouts place the description inside the template, say nothing about clothes or limbs that the description does not give, and are 16:9. A location picks the same way between the two-by-two of views from different angles and a layout of your own.

### Fixed

- **A generated reference image no longer vanishes when you edit the reference while it renders.** The image was made, but the Studio dropped it because the reference's design had changed in the meantime, leaving the reference "Missing". It is now kept and shown as out of date (it cannot be approved until you regenerate), and images dropped this way earlier are recovered when the references are next checked.
- **Character and location sheets are 16:9 again.** A cast or location reference with no size set under **Advanced: seed and dimensions** now asks the image workflow connected to **still_image** for exactly 16:9, instead of inheriting that workflow's own shape (a vertical Story gave a vertical sheet). Only the aspect ratio is chosen: a workflow that renders from a megapixel setting keeps rendering at that size. Because sizes are multiples of 32, the width and height sent are the 16:9 pair (a multiple of 512 × 288) nearest the size the workflow is set to, or 2048 × 1152 when that cannot be read. Setting a width and height there still wins; typing just one fills the other at 16:9. Objects and composed scenes still follow the workflow's size.
- **Non-human characters no longer come out as people in someone else's clothes.** The Story style sentence "only the curator wears a cobalt coat" reached every character sheet, because only sentences that *name* another character were removed. Sentences that share two or more distinctive words with another character's description are now left out too. The sheet template also no longer assumes collarbones, arms and five fingers, and says that the character description decides species and anatomy.

### Frame image generation

- Edit the image prompt for each First, Last, or Shot target independently. A blank frame prompt uses the clip's current video prompt.
- Attach only the pictures used by the frame or selected shot. Unused generator inputs are detached from each queued still.

## [1.2.3] - 2026-11-18

### Fixed

- **Generate candidates works when only `still_image` is connected.** The button stayed disabled with "Configure a local still recipe" for a Timeline fed by your own image workflow, because the Studio looked for the legacy `still_recipe` link only. A connected `still_image` now counts.
- **The empty-lane add button takes a real click.** Clicking **Add clip** on an empty video lane did nothing with a mouse.
- **The overlap inspector no longer re-renders itself while a focused field blurs.**
- **Reference batches show the reference name** while they run, and references that await approval are labelled **Needs approval**.

## [1.2.2] - 2026-11-17

### Fixed

- **Video RefMods render with ComfyUI-MiniMaxH3Mod 0.2.x.** Reference preparation failed with `module ... has no attribute 'prepare_references'` because that package keeps the logic inside its RefMod text encoder. The Studio now prepares the references itself when the helper is missing (same strength, VAE decode and 2 fps video sampling as the encoder) and still uses the package's helper when it has one. Reported and diagnosed by @toto025fr-cloud in #97.

## [1.2.1] - 2026-11-16

### Fixed

- **MCP renders no longer stay in `needs_reconciliation` after ComfyUI finishes them.** ComfyUI rewrites whole numbers in the prompt it keeps (an integer given for a FLOAT input comes back as `24.0`), so the graph in its history never hashed to the one the receipt recorded and `h3_job_status` and `h3_resume_job` refused to call the finished prompt ours. The prompt id and `h3c_agent` provenance are still required, and the history graph is now compared with the retained submission with whole-number floats treated as the same integer; a changed value still holds the job. Receipts already stuck on this recover on the next status call.

## [1.2.0] - 2026-11-15

### Added

- **Stills from your own image workflow.** The Timeline has a **still_image** input. Connect the IMAGE output of any image workflow wrapped in a native subgraph whose inputs are named `prompt` and `seed` (optionally `width`, `height`, `negative`, and one IMAGE input per reference picture); the Studio generates stills and reference pictures through it and leaves every other setting alone. No Still Recipe node or written bindings are needed. A still that has fewer references than the workflow requires is reported before it is queued. **Still Recipe**, **P-H3-Image Still** and **MiniMax H3 Image Still** keep working. See [Stills with your own image workflow](guide/build/own-image-workflow-stills.md).

### Changed

- `examples/qwen_image_21_still.json` no longer contains a Still Recipe node: connect its IMAGE output to **still_image**.

## [1.1.1] - 2026-11-15

### Fixed

- **Studio edits are quick again, and Autosave off stays off.** A still or reference request the server could not report on was asked about, rewritten into the Timeline and force-saved after every edit, which reloaded the whole editor and flashed "Saved on this ComfyUI server" even with Autosave off. A request with nothing new is now left alone, a result read back from the server is saved by Autosave like any other edit, and requests the server could not read are checked every 30 s instead of every edit. The still panel no longer serializes the workflow (about 100 ms) after each edit: it waits until edits pause, reads the Timeline's own widgets instead when it can, and a clip click through the Timeline waits too. With Autosave off the label no longer flips to "Changes pending…" on each edit. With Autosave on, edits are saved after a 1.5 s pause or when focus leaves the field, not between keys, and the Story library's five-second save waits for typing to stop. The Render buttons' video-output check is reused until the workflow's wiring changes. The redraw when the server's status comes back, and when the still panel's answer arrives, no longer replaces nodes (icon-button captions, audio lane headers, still-panel notes), which restyled the whole page about 70 ms each time even when nothing had changed.
- **Prompt form Advanced switch, tabs and retention markers.** Advanced is on whenever a clip has advanced details; turning it off asks, removes them and keeps them until it is on again (read-only Timelines only show or hide them). Prompt section tabs use the Studio's icon and text tabs again. Reference retention **Relationship** is a choice of the H3 markers, with **Custom…** for other wording.

## [1.1.0] - 2026-11-15

### Added

- **Cast assignment and structured prompt forms.** Add from Cast creates the next Subject from the bible as one undo step. Sections offers optional reference, retention, shot, camera and dialogue fields, playback-second shot starts, and an Advanced switch for extra creative details (hidden while off, readable on read-only Timelines). Custom wording and existing prompt text remain authoritative, with draft and accepted-guide guards.
- **MCP story duplicates and prompt checks.** `h3_library` `duplicate` copies a saved story and its renders into a new editable story, with an optional title and corrected Timeline. A story whose Timeline needs features this Studio cannot read can be copied without them. `h3_get_project` lists those `unsupported_features`, and native `h3_list_projects` rows show story titles. `h3_inspect` `prompt_fields` reads a prompt as the Sections form does and counts text the form cannot edit as fields. `h3c-mcp --call TOOL --arguments JSON` runs one tool without an MCP client.

## [1.0.1] - 2026-11-15

### Changed

- **Cast, location and prop reference sheets.** A character sheet is a six-column landscape sheet with one head-only close-up and four neck-down body views, so the face is drawn once. A location grid swaps its high view for an interior view when the place has an inside. Props get a 2x2 ivory sheet of the object alone from four angles.

### Fixed

- **Choosing a finished still candidate in Shots.** Candidates now sit directly under the image instead of below the prompt summary and seed controls, the image carries a **Use as guide** button when it previews a candidate, and a finished generation announces its new candidates and scrolls them into view.

## [1.0.0] - 2026-11-14

The first stable release. Projects saved with 0.x open as one video track with their original timing and video stacks, without rerendering. Older versions open projects that use several tracks read-only.

### Added

- **Independent video tracks.** Clips can sit on separate video lanes with their own placement, continuity and render dependencies, sharing one clock with audio and text lanes. Clips snap across lanes, upper lanes show through gaps, and a compact output row shows the combined result. Lanes expand for editing; deleting a lane that has clips asks first, and Undo restores it.
- **A contextual inspector.** Selecting a clip, audio, text or overlap opens its own properties. Overlaps reuse the switch, fade and sound controls. The selected clip's actions, including **Rewrite selected clip**, sit at the top of its inspector.
- **Prompt sections as tabs.** A clip's structured prompt shows one section at a time, with counts and an **Include in prompt** switch per section; empty sections are dimmed.
- **Shots filmstrip.** First, shots and Last are one strip in frame order above a large image with one **Generate candidates** action, a short prompt summary that opens the clip prompt, and a **Fixed image seed** switch.

### Changed

- **One Studio button system.** Icon buttons for frequent, obvious actions, icon and label for the rest, and one style for primary, pressed and plain buttons. Navigation uses icons and labels; mobile keeps 44 px touch targets.
- **Story page tabs.** Brief, Outline, Continuity and Saved stories are separate tabs. The outline lists one line per clip; clicking a line selects that clip.
- **Cast reference preparation focuses on one asset.** A searchable thumbnail list opens one editor with explicit candidate approval and a phone list/detail flow. Category tabs show counts, and each category tab has its own **Prepare references** switch in place of batch options; **Generate missing** counts the current tab.
- **Settings and Project settings are aligned forms.** Fields sit on one row with short labels; Project settings are grouped into Shared prompt, Chain, Project files, Generations, Still instructions and Graph settings. Pictures and RefMods are grouped under References.
- Generate requests one take. Takes show an empty state until the first render.

## [0.25.3] - 2026-11-13

### Fixed

- **Candidate generation uses only the selected clip prompt.** Shared prompts, separate still overrides, automatic reference descriptions and generator instructions no longer add hidden text. The server enforces the same rule for older clients, and the panel shows the actual clip text.
- **Optional official prompt enhancer for MiniMax H3 Image Still.** The new **prompt_enhancer** setting is `off` by default, so the prompt is sent exactly as written. `auto` or a model file rewrites it first with an installed Qwen3.5 model and the official templates' instructions, as ComfyUI's MiniMax H3 Image workflows can. A missing caption fails the candidate instead of generating from an empty prompt.
- **Location sheets reach MiniMax clip stills as separate views.** With reference pictures the model edits `<Picture 1>`, so a 2 × 2 location sheet sent whole stayed the canvas and stills kept its grid. A location or scene-layout sheet is now cut at its divider lines and sent as one picture per view, ahead of the Cast pictures. Single pictures, character sheets and Cast-entry stills are unchanged. See [Location sheets](guide/build/minimax-h3-image-stills.md#location-sheets).
- **MiniMax H3 Image references follow the official edit workflow.** Each reference is resized to 4 MP and aligned to a multiple of 32 before native conditioning. Requested output size remains native, including 20 MP; output images are not downscaled and upscaled as a workaround.

## [0.25.2] - 2026-11-13

### Fixed

- **Generate candidates works directly from the current video prompt again.** A blank still prompt uses the clip's assembled video prompt, including its shared prompt. Prepared or entered still text remains an optional override. This corrects v0.25.1, which disabled the requested video-prompt workflow.

## [0.25.1] - 2026-11-13

### Fixed

- **Empty still prompts no longer fall back to video prompts.** Generate candidates now requires prepared or entered still text. The fallback bypassed still preparation and could introduce an absent character through shared video style instructions, even when the clip's Cast was empty.

## [0.25.0] - 2026-11-13

### Added

- **Several videos in one clip.** **+ Video** adds up to three more H3 generations of a clip's time, each with its own prompt, seed, First and Last frames, memory and dialogue setting. Pick a video with its button above the clip's tabs, or its row on the Timeline, to edit and generate it. The clip's switch says which video is on screen: drag a swap's handle on the Timeline (it snaps to beats) or type its frame, set a fade of 0 to 12 frames, and choose whether the sound follows the screen or stays with one video. The full video plays the clip as a stack of its videos, blended without encoding the rest of the video again; the video so far plays the main video until the others render, and the Viewer plays the stack or the picked video. The clip after a stack starts with a Cut. Managed jobs refuse these Timelines for now, and Shot images and takes lists for the other videos come later. See [Videos in one clip](docs/TIMELINE-VIDEO-LAYERS.md).

## [0.24.0] - 2026-11-13

### Added

- **MiniMax H3 Image Still has a megapixels setting.** Above 0, width and height only set the aspect ratio and the still is generated at that area, each side a multiple of 32. Connect the video size and set 20 to get a 20 MP still at the video's aspect ratio without size math in the workflow. At 0, width and height are used exactly, as before.

### Fixed

- **Generate candidates no longer repeats the same image.** With the Image seed field empty, every candidate request now gets a new random seed. Before, it used the generator node's own seed, often 0, so each click returned the same picture. Enter a seed to repeat one exactly; each candidate still records the seed it used.
- **Stills use Cast sheets and location grids as references instead of editing them.** The still prompt now describes a new image composed for the requested camera, and asks that no reference's framing, panel grid, color grading or rendering carry over. MiniMax H3 Image and Qwen prompts no longer start with `Edit <Picture 1>.` or call the location the canvas. P-H3-Image keeps that opening because its core node adds it to every prompt.

## [0.23.0] - 2026-11-13

### Changed

- **Cast references are character sheets; location references are four-angle grids.** **Prepare references** now asks the connected still generator for a character sheet on a plain ivory background, with the face on the left and the full body on the right, for each character and look. Each location is one image split into 2 rows and 2 columns, showing the same empty place from four camera positions with no people or animals. Before, both came out as an ordinary scene picture.
- **The Story style no longer paints other characters into references.** Style sentences that name another character are left out of a reference prompt. Location sheets also leave out style sentences about characters or people. A line such as "orange belongs only to her jacket" used to put that character into location and creature pictures.
- **Stills no longer add scene anchors or previous guides on their own.** First, Last and Shot requests receive relevant Cast images, images mentioned in the still prompt and images connected to the Still Recipe. The saved continuity source picker is gone; the image details keep only the seed.

## [0.22.2] - 2026-11-13

### Fixed

- **Generate candidates with the video prompt.** Leave the image prompt blank to use the clip’s assembled video prompt. Explicit image prompts still take precedence.

- **Imported audio without source duration opens safely.** The Studio reads the recording's metadata without changing its placed window, and keeps trimming disabled with a clear message if the source cannot be read. The API schema and native parser now explicitly validate optional `source_duration`; older stories remain supported.

## [0.22.1] - 2026-11-12

### Fixed

- **A Timeline from a newer version opens read-only.** When its `requires` list names a feature this version doesn't know, the Studio says so at the top: "This Timeline needs a newer H3 Continuity (…). It is open read-only so nothing in it is lost; update the node pack to edit or render it." Edits are undone at once; **+ Clip**, Render and Generate are off. Story Write's apply and Undo, still and reference updates, and undo and redo of the Studio's history leave the Timeline's text exactly as it was. Before, this version dropped every field it didn't know as soon as it wrote the Timeline, even without an edit: opening a converted clip or changing the context length was enough.

## [0.22.0] - 2026-11-12

### Changed

- **A saved story runs in the workflow you load it into.** Loading a story that belongs to a managed Timeline API project into a different workflow now makes an independent copy there: it keeps the clips, prompts and pictures, gets its own sequence, and renders with the open workflow's models and settings. The managed project is left unchanged. The story stays attached only in the project's own workflow (one wired the same, or one whose Timeline is already attached to that project). Before, any workflow became attached, so edits and renders went through the project's saved workflow whatever was open.

### Fixed

- **An attached Timeline whose size comes from other nodes can save.** Settings fed by a link are no longer sent as empty values, a dropdown number such as the context length is sent as a number, and only settings changed in the Timeline go back to the project. Such a workflow failed every save with "Value does not satisfy type constraint", which also blocked loading any other story.
- **A refused project save names the field.** The message now includes the path the server reports, for example `(/settings/width)`.
- **The Cast page opens for entries saved without looks.** A character, place or prop whose saved entry has no `looks` list no longer stops the Cast page from drawing.

## [0.21.1] - 2026-11-11

### Fixed

- **MiniMax H3 Image Still accepts LoRA stacks.** Connect an optional `LORA_STACK`, as with P-H3 Still, to apply ordered model and CLIP strengths to direct images and Studio candidates. Empty and disabled stacks leave generation unchanged.

## [0.21.0] - 2026-11-10

### Added

- **MiniMax H3 Image Still.** A ready-made node connects the official MiniMax H3 Image model directly to the Timeline's `still_recipe` input. It uses the native six-step image workflow, preserves scene and character reference roles, and supports Studio candidates and standalone images. A wired example and installation guide cover the model, shared Qwen3-VL text encoder and separate image VAE. ComfyUI must include `MiniMaxH3ImageConditioning` (native support added November 10, 2026); an older core reports how to update before loading weights.

## [0.20.0] - 2026-11-08

### Added

- **MCP tools and the existing H3 skills for AI agents.** A standalone stdio adapter connects Codex or Claude Code to a local or remote Studio. It supports saved native and managed projects, explicit render plans, retained submission receipts, Story/still proposals, takes and library workflows. The host serves its seven canonical skills through the MCP Skills extension and ordinary resources. README and the Automation guide include separate uv/venv installation, both clients, authentication and recovery instructions; client skill activation is reported separately from tool connectivity.

## [0.19.7] - 2026-11-08

### Fixed

- **Saved stories recover managed attachments already lost by older versions.** Opening a story whose attachment was previously stripped now verifies its reserved sequence through the project API and restores missing bindings. Local content and settings are preserved; a failed lookup leaves the destination untouched. Refresh the browser and reopen the Saved story to reconnect an already-detached workflow.

## [0.19.6] - 2026-11-08

### Fixed

- **Manual checkpoints accept redundant identical preview records.** Repeated copies of the same First, Last or Shot preview no longer fail with “previews need unique targets.” Checkpoint copies keep one record; differing records for the same target still fail validation, and the source workflow stays unchanged.

- **Saved stories reconnect to their managed API project.** Opening an attached story keeps its project identity and asset bindings, so status and rendering use the project API instead of failing the native Timeline ownership check. If the saved content or current settings differ from the API project, the existing conflict choices preserve local edits until you choose which to keep. Native imports and forks keep their existing behavior and generator wiring.

## [0.19.5] - 2026-11-08

### Fixed

- **Assigned first and last frames appear in Timeline and Shots.** Images chosen in a clip's Settings now fill its frame markers and the Shots image preview, including the enlarged view. Accepted still guides keep priority over reference images, and unaccepted candidates no longer hide an assigned frame.

### Removed

- **`SHA256SUMS.json`.** It listed file checksums from the first published version and was never updated afterwards, so 101 of its 232 entries no longer matched the files they named, and 191 of the pack's 423 files were not listed. Nothing in the node pack read it. Each release's Git tag already identifies its exact files.

## [0.19.4] - 2026-11-07

### Fixed

- **A normal browser refresh now loads every updated Studio file.** ComfyUI lets the browser keep the Studio's helper files (`.mjs`) cached, so after an update a normal refresh, or a new tab, could keep running an older copy of a file that had changed, mixed with newer ones. Each file's import now carries a tag computed from its contents and everything it imports, so any change gives every file that depends on it a new address and the browser fetches it again, while unchanged files still come from the cache. `node tools/module_versions.mjs --write` stamps the tags and the test suite fails while any tag is out of date.

## [0.19.3] - 2026-11-07

### Fixed

- **Loading a workflow no longer floods ComfyUI with still-source requests.** While a workflow with a Timeline loaded, its still panel redrew once per connection, and each redraw sent the whole Timeline to the server to list the saved continuity sources again: 44 requests of about 360 KB on an 88-clip workflow, keeping the server busy for over two seconds. A request now stops as soon as a newer redraw replaces it, so loading a workflow asks once and picking a still target asks once instead of twice. The listed sources are unchanged.

## [0.19.2] - 2026-11-07

### Fixed

- **No more second-long freezes after a run of edits.** On a long Timeline, a few length edits or clip selections in a row could freeze the Studio for one to two seconds while the browser cleaned up. Each redraw started loading a fresh copy of every clip thumbnail and still, even the copies it then threw away; now only the images that are shown load. Over 20 length edits on an 88-clip Timeline the longest freeze drops from about 1.6 seconds to about 0.1 second, and each edit builds about half as much temporary data.

## [0.19.1] - 2026-11-07

### Fixed

- **Typing keeps up on long Timelines.** Each key in a clip prompt, its sections, the shared prompt, a bridge prompt or an audio direction shows at once instead of waiting for the whole Timeline to redraw (about a second per key on an 88-clip Timeline, now about 35 milliseconds). The saved Timeline still follows every key; the Timeline redraws and Undo records the edit once typing pauses, and Undo or Redo during typing first keeps what was typed.
- **Other edits respond faster.** Changing a clip's length, selecting or dragging redraws the Timeline once instead of twice and updates the clips and stills already shown rather than rebuilding them. The ComfyUI graph under the Studio stops redrawing while the Studio is open and resumes when it closes. The current video stays in the player while an edit's status refreshes.

## [0.19.0] - 2026-11-07

### Added

- **LoRA stacks for P-H3 stills.** Connect a `LORA_STACK` output (such as Easy Use's stack) to the P-H3-Image Still node's optional `lora_stack` input. LoRAs apply in stack order with separate model and CLIP strengths to both direct images and Studio candidates. Empty or unconnected stacks keep the existing behavior.

## [0.18.0] - 2026-11-06

### Added

- **Lock audio to boxes.** The opt-in switch in Audio settings keeps each box's assigned part of a recording through length, order and insertion edits. Extending a box adds silence after its assignment; shortening hides the tail so extending again restores it. New and duplicated boxes start without assigned audio. Moving a box carries its audio, and splitting partitions its assignment without copying a neighbor's sound. Audio lanes show the assigned segments and silence gaps while retaining one source recording.
- **Source timing stays aligned.** Linked dialogue cues, synced text, detected beats, audio references and the selected original soundtrack follow the same box-bound ranges. Unlocking restores the original continuous placement with confirmation when playback changes; Undo restores the bindings. Locking is off by default, and existing projects keep their behavior.

## [0.17.0] - 2026-11-06

### Added

- **Start a new generation** in **Project settings** keeps the Timeline, prompts, seeds, render settings and references while every clip and bridge starts unrendered in a separate render folder. The previous generation's clips, full video and Takes remain untouched. **Previous generations** links to earlier joined videos and individual clips, including unfinished generations. Nothing renders until you ask.

### Fixed

- **Regenerating a clip with incompatible saved continuity now offers recovery before queueing.** The confirmation names the affected clips and explains that their videos will be kept in Takes. Once the replacement saves successfully, only dependent clips and bridges are archived; independent clips stay rendered. **Render remaining** rebuilds the missing clips. Cancelling, stale confirmation or a failed save leaves existing renders in place. Recovery starts with one take; compatible regeneration still supports batches.

## [0.16.1] - 2026-11-06

### Fixed

- **Visible preview assembly.** The viewer shows a loading indicator and build status above the player, including while watching an individual clip. Failed builds show their reason beside the video controls. An existing preview stays playable while the next version builds.
- **Mixed-size previews and exports.** Joined clips resize to the smallest clip's dimensions, including when their aspect ratios differ. Re-rendering the smaller clip at higher resolution automatically rebuilds the preview at the new common size; original clip files are preserved.
- **Beats for the selected lane.** Select an audio lane to find **Detect beats · @audioN** and **Snap to beats** in its right-hand audio settings. Detection reads only that lane's file, with results labelled by lane.

## [0.16.0] - 2026-11-06

### Added

- **Keep the first pass, re-render the second.** The new **H3 Disk Cache** node goes after the first-pass sampler and saves its result on disk, keyed by the Timeline's `positive`, `latent` and `seed` and by the settings above the sampler. Render the whole Timeline without a second pass, turn the second pass on, and render again: every clip loads its first pass from disk and goes straight to the second pass. Its `info` output says why a result was sampled again or could not be cached. See [Keep the first pass](guide/output/first-pass-cache.md).
- **H3 Save Segment `guide_frames`.** Connect the first-pass decode, and a continuing clip is guided from the last frame of the clip before as it was sampled, not as finished, so a second-pass change no longer changes every later clip's first pass.

## [0.15.0] - 2026-11-06

### Added

- **Named checkpoints with videos.** In **Saved stories**, **Save checkpoint…** preserves the current workflow, Timeline, rendered videos and takes as a named snapshot, separate from automatic versions. Later edits and renders cannot overwrite it. Loading a checkpoint opens an independent editable copy with its own media. Checkpoints and restored copies use additional disk space; existing versions are kept.
- **Optional autosave.** The **Autosave** checkbox in **Saved stories**, also available in **H3 Continuity → Story → Autosave** settings, persistently disables background Story and Timeline saving across workflows, including attached projects. Explicit actions that require saving still save their state. Checkpoint saving captures local edits directly, without first restoring another workflow's autosave.

## [0.14.0] - 2026-11-06

### Added

- **Video so far.** Before every clip has rendered, the Viewer's switch reads **Video so far · 5/90** and plays the clips rendered from the first one on, joined with their bridges and the ticked audio clips (or H3's audio), so a timing problem against the soundtrack shows after a few clips instead of after the whole render. It is built in the background, grows as clips render, keeps playing from the same moment when it grows, and is saved as `<name>_sofar.mp4`.
- **Playhead.** A playhead follows the playing video along the ruler, the clips and the audio lanes, holding at a cut while an inserted bridge plays. Click or drag the ruler to play from that moment.
- **Detailed waveforms.** Audio clips draw their file's waveform at any zoom, decoded once per file in the browser, instead of a 256-point outline.
- **Snap to beats.** **Detect beats** finds the beats of the audio lanes and draws them under the waveforms; with **Snap to beats** ticked, dragging a clip's edge lands it on the nearest beat (Shift drags freely).

## [0.13.1] - 2026-11-06

### Fixed

- **The Studio no longer changes clip lengths behind your back.** Every edit (a prompt, a remembered moment, a setting) re-checked all clip lengths and quietly cut any clip over 362 frames, or over the continuing limit after `context_frames` changed, down to the limit, which moved every later clip off its recording or beat map. Lengths now stay as saved, a clip over the limit shows the problem instead, and the Studio keeps a Timeline's `max_frames` (it used to drop it on save) and lets clips reach it.
- **Errors no longer suggest changing a clip's length to fit something that depends on it.** A remembered moment past its source clip now says which frames that clip plays, and a plate change or guide past a clip's end says to move it earlier rather than lengthen the clip. Where a length change is one of two fixes (dropped frames before a continuation or a bridge, too few frames to carry), the message says it moves every later clip, and offers a cut or a replacement bridge first. The agent skills now say that lengths belong to the author: an agent moves the dependent memory, guide or prompt timing, or asks before changing a length.

## [0.13.0] - 2026-11-06

### Changed

- **Rendered clips no longer disappear from the Timeline.** A clip whose prompt, settings or remembered clip changed after it rendered is now *outdated*: it keeps its thumbnail and video, plays in the full video, and shows what changed in its tooltip. **Render N remaining** renders only clips with no take; regenerate an outdated clip from its own button.
- **Saved takes follow their clip, not its position.** Inserting, removing or moving a clip no longer marks every later clip unrendered, rendering a clip moves only that clip's earlier take to `takes/` (never the clips after it), and takes of removed clips stay in place.
- **The full video builds in the background.** Status checks no longer wait for the encode (about 10 minutes for 88 boxes), which made every clip look unrendered until it finished. A failed or timed-out status check keeps the last known clips on screen.
- **Clips of different formats join.** The full video takes the best of its clips: the highest frame rate (24 fps clips repeat frames beside interpolated ones, keeping their duration), HDR when any clip is HDR (SDR clips converted), and the largest size. Only a different aspect ratio is refused. The continuity check reads interpolated clips too.
- **One saved story, not many copies.** Loading a saved story continues that story, with its own sequence folder and renders, even when this workflow's wiring differs; clips whose render settings changed show as outdated. The story picker groups entries that share a sequence folder or a title as versions of one story, and each version shows its folder and how many clips it has rendered.

### Added

- H3 Save Segment has a `codec` choice: H.264 (default, unchanged) or HEVC. HEVC saves 10-bit Main10 for HDR, tagged `hvc1` so Apple players show HLG, still without B-frames so segments join by packet copy. A re-encoded full video keeps the segments' codec.

### Fixed

- **Full video of frame-interpolated boxes.** A box saved at a higher frame rate (for example 48 fps after interpolation) played only the first half of its clip in the full video, the partial video and replacement previews, so each scene changed before it ended and the audio drifted. Box windows are now converted to each clip's own frame rate. Rebuild the full video of an interpolated story to fix it.
- **Render N remaining** no longer puts every run in ComfyUI's queue at once. Each queued run renders the next box that needs it, so when one run failed (a 70-box story ran the machine out of memory), every run behind it retried the same box and failed the same way. Render now keeps 3 runs in ComfyUI's queue, adds one as each succeeds, and stops at the first failed or interrupted run, taking its own waiting runs out of the queue. The setting **Runs kept in ComfyUI's queue while Render all works** changes the number; 0 restores the old behavior. Keep the page open while a long Render works.

[Changes since v0.12.10](https://github.com/KadoBOT/ComfyUI-H3-Continuity-Studio/compare/v0.12.10...v0.13.0).

## [0.12.5] - 2026-11-05

### Fixed

- P-H3 Studio stills default to 8 MP at the workflow's aspect ratio instead of inheriting a small video canvas. The generator offers 4 MP and custom dimensions; explicit still-size requests remain authoritative.
- P-H3 reference pictures retain their original pixels and aspect before native conditioning, including the first character sheet. Cast roles, picture titles and saved descriptions reach the image prompt.
- P-H3 native video prompts without authored snapshots require still-prompt preparation or manual still text. Snapshot prompts retain subject designs and scene style instead of dropping them while keeping a whole video action.

[Changes since v0.12.4](https://github.com/KadoBOT/ComfyUI-H3-Continuity-Studio/compare/v0.12.4...v0.12.5).

## [0.12.4] - 2026-11-05

### Fixed

- The Viewer shows a live render preview only when its rendering box is selected. Selecting another box shows that box's video or empty state.
- First and Last frame guides are recognized as endpoints after converting to FLF2VA, including clips already converted. Accepting an endpoint guide replaces a free guide on the same frame.
- Removing, moving or uploading Frame guides now records an Undo step.
- P-H3-Image Still recipes now accept empty autogrow image sockets, so the Timeline can supply still references without manual image connections.

[Changes since v0.12.3](https://github.com/KadoBOT/ComfyUI-H3-Continuity-Studio/compare/v0.12.3...v0.12.4).

## [0.12.3] - 2026-11-05

### Fixed

- **Shot thumbnails on the Timeline now start where their Shot starts.** A Shot at 00:01.500 no longer paints over the first 1.5 s of its box: each Shot thumbnail spans from its own start to the next Shot (or the end of the box). Boxes whose Shots sit too close together keep the earlier packed layout.

[Changes since v0.12.2](https://github.com/KadoBOT/ComfyUI-H3-Continuity-Studio/compare/v0.12.2...v0.12.3).

## [0.12.2] - 2026-11-04

### Fixed

- Story's image planner, snapshot writer and still-prompt preparation now use Pruna P-H3-Image prompting guidance when that still generator is selected: concrete medium and composition, directional lighting, exact requested text and explicit reference edits, without video prompt markup or quality-word padding.

[Changes since v0.12.1](https://github.com/KadoBOT/ComfyUI-H3-Continuity-Studio/compare/v0.12.1...v0.12.2).

## [0.12.1] - 2026-11-04

### Fixed

- **Revision tags no longer split a saved story.** A trailing revision tag such as ` · r2` or ` · r3 · r3` is ignored when saved stories are grouped, so "Heavy Things Fall Up v07 (one story) · r1" and "· r2" are versions of one story. Before, each tag made a group of its own.

[Changes since v0.12.0](https://github.com/KadoBOT/ComfyUI-H3-Continuity-Studio/compare/v0.12.0...v0.12.1).

## [0.12.0] - 2026-11-04

### Changed

- **Saved stories are grouped.** The Saved stories list now has two selectors: the story, then its version. Saved entries with the same title (ignoring case and spacing) are versions of one story, so a story saved many times no longer fills the list. Versions are numbered from v1, newest first, and the one open in this workflow is marked *open now*. **Delete permanently** is now **Delete version** and removes only the selected version. Nothing is renamed or moved on disk.

### Added

- **Rename story and Delete story.** **Rename story** shows a name you choose in place of the title; the story is still found by its title, so new saves with that title join it, and an empty name goes back to the title. Names are kept on the server in `user/__h3c_state`. **Delete story** removes every version and its generated media after one confirmation; if a version cannot be deleted (for example a render is running) it stops there and says how many were removed.

[Changes since v0.11.0](https://github.com/KadoBOT/ComfyUI-H3-Continuity-Studio/compare/v0.11.0...v0.12.0).

## [0.11.0] - 2026-11-04

### Added

- **P-H3-Image Still node.** One node generates Timeline stills with Pruna AI's P-H3-Image (derived from MiniMax H3). Select the installed `p-h3-image` model, text encoder and VAE, connect its `still_recipe` output to the Timeline, and generate First, Last and Shot candidates in the Studio; no sampler graph or bindings to write. It expands into the official ComfyUI workflow (8 steps, euler, no CFG), takes up to 8 reference pictures as `<Picture N>` with the scene placed first, and has an optional prompt upsampler (off by default, not with references yet). A video render never runs it. Missing files, an old ComfyUI, bad sizes and too many references give messages that say what to fix. New: `examples/ph3_image_story_studio.json` and the guide page *Stills with P-H3-Image*, which also covers the license (the weights exclude the EU, UK, South Korea and the US without a separate MiniMax license). Existing Still Recipe setups are unchanged.

[Changes since v0.10.1](https://github.com/KadoBOT/ComfyUI-H3-Continuity-Studio/compare/v0.10.1...v0.11.0).

## [0.10.1] - 2026-11-04

### Changed

- **Long continuing chains guide: the model matters most.** The burn table is now labelled as FastH3 omniref int8's. A new table shows the same chain on MiniMax REF2VA (int8 ConvRot and bf16, with the ref2v turbo LoRA v1.1): it barely burns (clip 6 texture 1.19 against 2.04), and the anti-burn LoRA through **H3 Continuation Model** is safe there at 0.5 (no cut, clip 6 at 1.04). FastH3 v2 with turbo LoRA v1.0, which the Story Studio examples use, did not burn either (clip 6 at 0.97), but clip 2 cut to a closer framing at the first join, with or without the anti-burn LoRA, with the examples' res_multistep sampler as well as euler, and on a second seed.

[Changes since v0.10.0](https://github.com/KadoBOT/ComfyUI-H3-Continuity-Studio/compare/v0.10.0...v0.10.1).

## [0.10.0] - 2026-11-04

### Added

- **Undo, redo and history.** Studio controls and keyboard shortcuts step through Timeline edits. History lists named states and jumps directly backward or forward. Typing in one field and dragging a clip form one edit; making a new edit after a jump replaces the redo branch. The latest 100 edits stay available until the project/workflow changes or the page reloads. On phones, the controls are under More.
- History restores clips, prompts, guides, Cast, pictures, references, audio, timed text and Timeline settings through the existing save path. Writer results applied to the Timeline are included; live job receipts keep following the server. Independent Story inputs, graph wiring, job cancellation and permanent file deletion remain outside this history.

- **Partial video while repainting.** Until every clip of a Timeline that splits a video is rendered, the Studio's **Full video** and **Download video** use `<name>_partial.mp4`: the rendered clips, and the split video's own frames and sound for the others, at the Timeline's full length. The Timeline node saves the split video at render size (`<name>_source.mp4`) for it.

[Changes since v0.9.0](https://github.com/KadoBOT/ComfyUI-H3-Continuity-Studio/compare/v0.9.0...v0.10.0).

## [0.9.0] - 2026-11-04

### Added

- **Audio in FLF2VA + cached RefMods.** A clip with this switch on no longer falls back to REF2VA because it mentions audio or has an audio-lane clip under it. The raw audio is encoded by the H3 audio VAE into the same reference REF2VA uses and numbered before any audio RefMods, so **Convert to FLF2VA** now works on clips with a soundtrack. Raw video still needs REF2VA. The Timeline needs its audio VAE connected for this.

[Changes since v0.8.1](https://github.com/KadoBOT/ComfyUI-H3-Continuity-Studio/compare/v0.8.1...v0.9.0).

## [0.8.1] - 2026-11-04

### Fixed

- **Frame guide list layout.** Each guide in the Shots tab is a card with its thumbnail, name, **Frame** field and **Remove**. **Guide another frame** is its own drop box. A guide from an older project that still renders at its saved frame after its shot was removed reads **Frame guide** instead of **Removed Shot N**.

[Changes since v0.8.0](https://github.com/KadoBOT/ComfyUI-H3-Continuity-Studio/compare/v0.8.0...v0.8.1).

## [0.8.0] - 2026-11-04

### Added

- **Guides at any frame.** In a clip's **Shots** tab, **Guide another frame** uploads a guide for a chosen frame without adding a `[Shot N]` line, and every listed guide has a **Frame** field that moves it. A guide whose Shot marker was removed now reads **unused** instead of claiming a frame, and can be given a frame again.
- **Convert to FLF2VA.** A REF2VA clip's **Settings** tab has a button that turns on **FLF2VA + cached RefMods**: its First and Last frames become the start and end frames, and its images become cached RefMods. When the clip mentions a raw video or raw audio, which the Studio cannot convert to RefMods, or a fresh clip has no First frame, the button is disabled and says why.
- **Drop images on guide targets.** Dropping an image file on a First, Last or Shot marker, on the frame panel's image area, on **First frame** or **Last frame** in **Settings**, or on **Guide another frame** uses it as that guide.
- **Texture drift and holds in the continuity check.** Drift also compares fine-detail energy with the scene's first clip and names a rise of 25% or more ("Drift: 104% grainier than box 1."); a drop is stored but not named, since motion blur lowers it too. The check reports still holds of two or more near-still frames, including the step into a continuing clip ("Holds still: 3 frames at the join."). Holds enable Retake.
- **Settings for long continuing chains** (off by default; in the Studio under **Project settings → Long continuing chains**, or as Timeline JSON): `context_noise` (paired context noise on the carried frames; on a six-clip chain, clip 6's texture rose to 1.75x instead of 2.04x, about 10% slower), `continuation_guide: false` (no last-frame guide at the first new frame; removes the 3-frame join hold in moving shots) and `audio_feather` (the last carried audio ticks regenerate). See *Long continuing chains* in the guide.
- **H3 Sigmas Tail** node: raises the last noise levels before zero, optionally on continuing clips only (texture 1.93x alone, 1.67x with context noise).
- **H3 Continuation Model** node: samples continuing clips and bridges with another model, for a continuation LoRA.
- **Take ratings, tags and lineage.** Each take has five stars and a short tag (`takes_marks.json`), and a continuing take says which take of the clip before it came from.
- **Fork as a copy** in the Studio's **Project settings**: downloads the generation (the way back), then continues on a copy with every render and take.
- **`video_slices`** (**Split @video1 across clips** in the same Studio section): each clip receives only its own window of a long reference video and its soundtrack, for repainting a long video clip by clip.
- **Measurement tool.** `tools/measure.py` prints texture, colour drift and holds per saved segment; scenario S5 (one long reference video split across clips) joins the others in `examples/prefixstream_scenes/`.
- External Timeline preparation is `external-instructions-v10` and lists the new fields; the Timeline API schema declares them.

### Changed

- The Studio's **Feedback** button is now **Revise story**: it asks the Story writer to change the written story and doesn't send feedback to the node's author.

### Fixed

- **Project settings in narrow windows.** Below 900 px the Inspector and References panels float over the page that **Project settings** (and Story, Cast, Pictures and RefMods) opens, which made the button look like it did nothing. Opening one of those pages now closes them.

[Changes since v0.7.0](https://github.com/KadoBOT/ComfyUI-H3-Continuity-Studio/compare/v0.7.0...v0.8.0).

## [0.7.0] - 2026-11-04

### Added

- **Smoke comparisons.** `tools/smoke.py` runs a scene with named variations of Timeline settings, prompts or graph nodes, records each run's timing and status, and copies the full videos with duration, frame-count and audio-presence metadata into a JSON summary. When every variation produces a video, it also creates a side-by-side comparison. Use `--arm` to select variations and `--cap` to bound each render request.
- **Four comparison scenarios.** `examples/prefixstream_scenes/` includes a talking continuation chain, a walking phone conversation, a rooftop landing and two alternative story branches, with smoke specifications under `smoke/`.

### Removed

- **Split at guide.** Splitting inside a shot repeated its opening action in both prompts, which could restart a camera move. Use **Split before Shot N** at a timed shot boundary; the second clip starts with a **Cut**. First, Last and interior frame guides remain available, and saved projects keep their existing boxes, prompts, guides and joins.

### Fixed

- **Portable smoke output paths.** The smoke tool defaults to `$COMFY_ROOT/output` when `COMFY_ROOT` is set; otherwise it requires `--output`, instead of assuming one machine's folder.
- **Portable ComfyUI test setup.** The test runner supplies `COMFY_ROOT` from a detected Windows portable ComfyUI installation when the variable is unset, so CPU tests can load ComfyUI without manual environment setup.

[Changes since v0.6.0](https://github.com/KadoBOT/ComfyUI-H3-Continuity-Studio/compare/v0.6.0...v0.7.0).

## [0.6.0] - 2026-11-04

### Added

- **Replacement bridges (unavailable).** A Timeline can describe a bridge that *replaces around the cut*: H3 regenerates a reviewed region of the two clips with exactly as many frames, so the full video keeps its length and recordings stay in sync. In tests with real generations every candidate still jumped at its joins, so this version ships them switched off: nothing renders or plays a replacement, the original cut plays, and the Studio only offers to remove one. See [Joins and bridges](guide/continuity/joins-and-bridges.md#replacement-bridges).
- **Dialogue cues.** A recording's exact words at its own times, with speaker, on-screen or voiceover portrayal and a check against the recording. Import them from a timed transcript, take them from the Story or type them. Clips speak the cues in their window as `<d>` lines, and replacements keep on-screen speech and footage you mark. See [Dialogue cues](guide/sound/dialogue.md).
- **Locked recordings.** An uploaded audio clip can be locked to the sequence clock: no bridge may add time inside it, so its cuts stay cuts, and the Timeline names any inserted bridge or setting that would move the picture off it.

### Fixed

- **A dialogue cue span with a non-numeric start** is now refused with an *H3 Timeline: dialogue …* message instead of an internal `TypeError`.
- **Visual memory is judged with the audio lanes and cues already read.** `parse` checked each box's memory before the Timeline's audio lanes and dialogue were loaded, so every cue looked missing.
- **Checking a dialogue cue works on plain http.** The check key needed `crypto.subtle`, which only exists on HTTPS or localhost; ComfyUI opened on a LAN address could not tick **Checked**.

### Changed

- **Visual memory at a cut with speech.** When someone speaks on either side of a cut, the clip after it remembers the five frames before the cut instead of the full preceding video. H3 copied that video's lip movement onto the new shot, so the new clip's lines went out of sync. Such clips need a render. See [Visual memory](guide/continuity/visual-memory.md#how-it-works).
- Timelines that use replacements, cues or locks list them in `requires`. From this version on, a reader that doesn't know a listed feature stops with *this Timeline needs a newer H3 Continuity* instead of misreading the file. Existing bridges keep their meaning: a bridge without `mode` still inserts time.

### Known limits

- Replacement bridges are shipped switched off: every real candidate still jumped at its joins, so the original cut plays.
- An inserted bridge does not move dialogue cues. A recording that plays in the full video and is not locked drifts from the picture after the bridge by the bridge's length; a locked recording only gets a warning. Lock the recording and keep the cut.

## [0.5.0] - 2026-11-04

### Added

- **Agent skill pack.** `skills/` now holds seven skills that work together. `h3-continuity-video` is the entry, and six scoped skills cover joins and visual memory, timing, references and guides, sound and text, Story and Cast, and the API. Together they describe every feature, including visual memory, plates, RefMods, takes, the continuity check, long clips and voice clips, which the earlier single skill did not mention. `GET /h3c/timeline/instructions` serves the whole pack as `skills` (`instructions_revision` `external-instructions-v8`), and `python skills/install.py` links it into the agent skill folders on this computer.
- **22-frame context.** `context_frames` now offers 22 (0.9 s) next to 39, 90 and 141, in the node combos, the Timeline API schema and limits, and external Timeline preparation (`instructions_revision` `external-instructions-v9`). A continuing box adds the same new frames at 22 as at 39 and generates 17 fewer, so sampling is slightly cheaper; 39 stays the default because 0.9 s carries less motion into fast action.
- **Comparison tools.** `tools/side_by_side.py` lays clips out in a row on one clock with labels and one audio track per clip, and `tools/render_scene.py` renders a scene file box by box on a ComfyUI server with a time cap. `examples/prefixstream_scenes/` holds the memory and continuation test scenes they were used with.

## [0.4.0] - 2026-11-03

### Added

- **Resizable Studio panes.** Drag the handles between References, the center and the Inspector, and above the Timeline (arrow keys work on a focused handle; double-click resets a pane). The original fixed sizes are the minimums. A taller Timeline pane shows more lanes without scrolling; rows keep their height.
- **Timeline zoom.** `−`, `+` and `Fit` in the Timeline toolbar, or Ctrl+scroll over the lane to zoom around the pointer, from 100% (fit) to 1600%.
- **Layout memory.** Pane sizes and zoom are saved in the browser and restored on refresh.

## [0.3.0] - 2026-11-03

### Added

- **Split at guide.** A Shot marker with an accepted guide can split its clip there. The guide becomes the first clip's Last and the second clip's First, joined by Continue, so one clip ends exactly on the image and the next starts from it. Both halves round up to the frame grid. Later timestamps, guides, plate changes, pinned cast moments and chosen memories move to the second clip. A half that still mentions references gets FLF2VA + cached RefMods.
- **Tests.** `node tests/run.mjs` runs the browser-module tests and the package tests. A server-agreement test checks that the render code reads a browser split the way the browser intends.

### Fixed

- **Split before Shot N keeps Shot guides.** A guide accepted on a Shot marker now moves to its shot's new number in the second half. Before, it pointed at a shot that no longer existed and was dropped from the render.

## [0.2.1] - 2026-11-03

### Added

- **Free aspect ratio for configured Timeline workflows.** A configured workflow can render at another aspect ratio while keeping its saved pixel count, for example 3:4 instead of only its saved 1920x1088. Sizes snap to multiples of 32 and stay within 5% of the saved pixel count. Delivered videos are checked against the production size.
- **Box reuse on project updates.** An asset that only one box reads (a guide, plate, timed audio clip, voice clip, Studio picture or reference replacement) now counts only toward that box's identity. Replacing one box's guide re-renders that box instead of the whole film.

## [0.2.0] - 2026-11-03

### Fixed

- **Saved stories keep their frame guides.** Loading a saved story into a workflow whose generator settings differ (for example a seed set to randomize after each run) no longer discards accepted frame guides. The scene anchors pinned to those guides are kept too. Still candidates, in-flight still jobs and links to saved takes are still skipped, because they belong to the old generator and sequence.
- **Uploading a guide no longer marks a saved story as rewired.** The Timeline's uploaded-guide and uploaded-asset lists are no longer compared as generator wiring, so a guide upload alone doesn't make a later load skip the saved renders.

## [0.1.0] - 2026-11-02

Initial public release, with the memory demo.

- **H3 Timeline:** frame, token and audio timing, segment encoding, full-movie assembly, exact-length boxes and windowed long boxes.
- **H3 Story:** an OpenAI-compatible writer (local or cloud) that plans and writes boxes from an idea, with revisions and Undo.
- **Story bible and continuity:** entities, looks, cast linking, pinned cast moments and scene anchors keep characters and places consistent across scenes and camera angles.
- **Studio:** one editing surface for Story, Timeline, pictures, references, takes and audio.
- **Frame images:** still prompts, candidate generation, guide acceptance and uploaded guides.
- **References, timed text and audio:** reference replacement and preparation, RefMods, Whisper timing, timed text and voice references.
- **Saved Story library** and the headless **Timeline API**.

[0.3.0]: https://github.com/KadoBOT/ComfyUI-H3-Continuity-Studio/releases/tag/v0.3.0
[0.2.1]: https://github.com/KadoBOT/ComfyUI-H3-Continuity-Studio/releases/tag/v0.2.1
[0.2.0]: https://github.com/KadoBOT/ComfyUI-H3-Continuity-Studio/releases/tag/v0.2.0
[0.1.0]: https://github.com/KadoBOT/ComfyUI-H3-Continuity-Studio/releases/tag/v0.1.0
