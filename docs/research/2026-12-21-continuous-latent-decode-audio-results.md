# Phase 29 (`CL5`) — Continuous Latent Decode & Halo Audio GPU Verification

**Date:** 2026-12-21
**Branch:** `feat/continuous-latent-decode-audio` (worktree `.worktrees/feat-continuous-latent-decode-audio`)
**Spec:** [`docs/superpowers/specs/2026-12-21-continuous-latent-decode-audio-design.md`](../superpowers/specs/2026-12-21-continuous-latent-decode-audio-design.md)
**Test Host:** NVIDIA GeForce RTX 5090 Laptop GPU (24,463 MiB VRAM); isolated ComfyUI instance on `127.0.0.1:8189` (`--base-directory .tmp/phase29_gpu_stage_b/comfy_base`, `--output-directory .tmp/phase29_gpu_stage_b/output`; shared `8188` and installed `custom_nodes/` untouched)

---

## 1. Fixture Isolation & GPU Coordination

All benchmarks ran strictly on independent copies under `.tmp/phase29_gpu_stage_a/` and `.tmp/phase29_gpu_stage_b/` using `/gpu` ticket `1cc41957-3e90-4e6a-92f7-f3a41635be61`. Read-only source sequences remained untouched:

| Source Sequence | Manifest SHA-256 (Verified After Run) | Status |
|---|---|---|
| `ps-pf11-int8base` | `4AD48C39B40ADD8651995D3982D1CCB32D7427C698AB60C5A6DE5CE9965012B3` | Unchanged (read-only copy) |
| `generation_2701108ee2f34004be88fe6fbf18f6e9` | `2E955386A7E27C7121634BC36C92FE5A7B95F7BE686AA9D3E91DEFFFAD9AF43B` | Unchanged (exact match to Phase 28 hash) |

After completion, isolated ComfyUI `:8189` was stopped (`0` listeners on `:8189`), `nvidia-smi` confirmed VRAM returned to desktop baseline (`1,199 MiB / 24,463 MiB`, `1%` util), shared `:8188` remained alive and idle (`running=0, pending=0`), and the `/gpu` ticket was finished and released cleanly.

---

## 2. Real CUDA BigVGAN Halo Parity (`CL1`)

**Audio VAE:** `minimax_h3_audio_vae_fp32.safetensors` (`MiniMaxH3AudioVAE`, 32 kHz stereo, 40 Hz latent grid, `hop=800`).
**Input:** Stitched 6-clip audio latent from `ps-pf11-int8base` (`[1, 32, 2, 1197]` = `29.93 s`, `5 exact, 0 crossfaded` seams), compared against a single unchunked BigVGAN pass (`core_ticks=4096, halo_ticks=0`).

| Mode (`core_ticks=256`) | `max_chunk_boundary_err` | `max_abs_err` | `rms_err` (dB) | Elapsed (s) | Peak VRAM (MiB) |
|---|---:|---:|---:|---:|---:|
| Unchunked baseline (`1,197` ticks) | `0.0` (ref) | `0.0` (ref) | `0.0` (ref) | `1.398 s` | `1,187.9 MiB` |
| Chunked `halo_ticks = 0` | `0.471927` | `0.471927` | `6.92e-3` (`-43.2 dB`) | `0.500 s` | `713.3 MiB` |
| Chunked `halo_ticks = 32` | `0.000384` | `0.001263` | `4.45e-5` (`-87.0 dB`) | `0.573 s` | `745.5 MiB` |
| **Chunked `halo_ticks = 40` (default)** | **`0.000384`** | **`0.001263`** | **`4.45e-5` (`-87.0 dB`)** | **`0.593 s`** | **`753.6 MiB`** |

**Findings:**
- Decoding without halo (`halo_ticks = 0`) leaves a massive **`0.472` amplitude boundary pop** at every 256-tick chunk edge.
- `DEFAULT_HALO_TICKS = 40` (1.0 s, ~10 ticks past BigVGAN's ~30.5-tick half-receptive-field) cuts chunk-boundary error **1,230×** (`0.4719 -> 0.000384`, `-87.0 dB` RMS error), cuts peak VRAM **-36.6%** on 30 s (and holds VRAM constant regardless of total film length), and decodes **2.36× faster** than an unchunked pass (`0.593 s` vs `1.398 s`).

---

## 3. Fixture 1A — 6-Clip Frozen-Audio Chain & `H3C_ContextAVDecode` (`CL3` + `CL4`)

**Sequence:** `ps-pf11-int8base` (6 continuing clips, `719` frames = `29.96 s`, `960×544`, `context_frames=39`, `carry_audio=True`, 5 continuing seams at frames `124, 243, 362, 481, 600`).

### 3.1 Pixel-Stitched vs. Continuous Latent Export

| Export Variant | Decoder Path | Mean Video Seam MAE (5 seams) | Mean Video `pop_ratio` | Max Seam Audio `sample_jump` | A/V Sync (`audio - video`) | Elapsed (s) | Peak VRAM (MiB) |
|---|---|---:|---:|---:|---:|---:|---:|
| Pixel-stitched `_full.mp4` | Per-clip MP4 + 4f blend | `1.855` | `2.865` (max `6.566`) | `0.01145` (seam 600) | `+0.01 ms` | — | — |
| **Continuous `ViT3DDecoder` (`raw`)** | `temporal_stream` | **`1.608` (-13.3%)** | **`2.436` (-15.0%)** | **`0.00314` (3.65× lower)** | **`+0.01 ms`** | `43.07 s` | **`3,883.6 MiB`** |
| **Continuous `ViT3DDecoder` (`film_std5`)** | `temporal_stream` | **`1.608` (-13.3%)** | **`2.436` (-15.0%)** | **`0.00314` (3.65× lower)** | **`+0.01 ms`** | — | — |
| **Continuous `Sol-H3-VAE` (`raw`)** | `noncausal_stream` | **`1.439` (-22.4%)** | **`2.148` (-25.0%)** | **`0.00314` (3.65× lower)** | **`+0.01 ms`** | **`21.44 s`** | — |

Both continuous VAEs improved video `pop_ratio` on **5 / 5 seams** (`ViT3DDecoder`: `5.744, 3.955, 0.676, 1.039, 0.765`; `Sol-H3-VAE`: `5.484, 3.043, 0.568, 0.887, 0.760` vs pixel-stitched `6.566, 4.726, 0.859, 1.200, 0.975`), and `Sol-H3-VAE` ran **2.01× faster** than `ViT3DDecoder` (`21.44 s` for 29.96 s of video).

### 3.2 `H3C_ContextAVDecode` Single-Clip Parity (`CL4`, Clip 2, `158` frames, `ctx=39`)

| Mode | Elapsed (s) | Max Pixel Error vs `full_clip[39:]` | Clip 2 Body RMS (dB) | Delta vs Continuous Master (`-15.847 dB`) |
|---|---:|---:|---:|---:|
| `full_clip` (`audio_normalize="raw"`, `prev_lookback=40`) | `7.754 s` | `0.0` (ref) | `-15.842 dB` | **`0.005 dB`** |
| `new_frames_only` (`audio_normalize="raw"`, skipped 1 chunk) | **`6.833 s` (-11.9%)** | **`0.0` (bit-identical)** | `-15.842 dB` | **`0.005 dB`** |

---

## 4. Fixture 1B — 16-Clip 2-Scene 57.08 s Long Chain (`CL3` Streaming RAM/VRAM & A/V Drift)

**Sequence:** Segments `1..15` (`1152×640`, `new=85f` non-multiple-of-3 cadence, `carry_audio=False`) + Segment `35` (`864×480` cross-resolution cut) from `generation_2701108ee2f34004be88fe6fbf18f6e9` = **`1,370` frames (`57.08 s`)**, `2 scenes (1-15, 16)`, 14 continuing seams + 1 cross-resolution hard cut at frame `1280`.

| Metric | Pixel-Stitched `_full.mp4` | Continuous `ViT3DDecoder` (`temporal_stream`) | Continuous `Sol-H3-VAE` (`noncausal_stream`) |
|---|---:|---:|---:|
| **Mean continuing video seam MAE (14 seams)** | `3.472` | **`2.724` (-21.5%, lower on 14/14 seams)** | **`2.996` (-13.7%)** |
| **Mean continuing video `pop_ratio` (14 seams)** | `0.556` | **`0.416` (-25.2%)** | **`0.449` (-19.2%)** |
| **Mean continuing audio `sample_jump` (14 seams)** | `0.000174` (max `0.00044`) | **`0.000109` (-37.4%, max `0.00023`)** | **`0.000109` (-37.4%, max `0.00023`)** |
| **Adaptive audio latent seams** | — | `0 exact, 14 crossfaded` | `0 exact, 14 crossfaded` |
| **Hard cross-res cut seam (frame `1280`, `1152×640 -> 864×480`)** | `MAE 64.57`, audio jump `0.0` | `MAE 64.52`, audio jump **`0.00001`** (2 ms de-click) | `MAE 64.10`, audio jump **`0.00001`** (2 ms de-click) |
| **A/V duration & sync (`new=85f` cadence, `+125 ms` raw tick drift)** | `57.0833 s` (`+0.01 ms`) | **`57.0833 s` (`+0.01 ms`, 24-tap Kaiser sinc)** | **`57.0833 s` (`+0.01 ms`, 24-tap Kaiser sinc)** |
| **Export elapsed time** | — | `101.82 s` | **`51.03–53.85 s` (faster than real time)** |
| **Peak CUDA VRAM** | — | **`3,953.6 MiB`** (`+70 MiB` vs 30 s `960×544` -> O(1)) | `11,163.8 MiB` (full 53.3 s noncausal scene) |

### Bounded CPU Memory Profile (57.08 s, 1,370 frames, `1152×640`)

- **Naive materialized float32 `IMAGE` tensor (`1370 × 1152 × 640 × 3 × 4 B`):** `11,559.4 MiB` (`11.3 GiB`) before PyAV/VAE overhead.
- **Measured `H3C_ExportContinuousLatent` (`Sol-H3-VAE` + `BigVGAN`):**
  - Process RSS before loading VAEs: `969.6 MiB`
  - Process RSS after loading `Sol-H3-VAE` + `BigVGAN`: `2,301.6 MiB`
  - Peak RSS during entire 57.08 s continuous decode + PyAV H.264 encode: **`3,788.4 MiB`** (`+1,486.8 MiB` peak transient delta — **7.8× smaller** than the naive float32 tensor alone, covering CUDA transfer buffers, x264 lookahead, and 57 s decoded float32 stereo audio)
  - Process RSS immediately after export: **`1,992.6 MiB`** (zero memory leak)
- **Transparency note verified:** Automatically detected post-processed segment 16 and surfaced `"Note: continuous latent export decodes native 24 fps sRGB H3 latents (bypassing post-processing on segment(s) 16). Use Studio's standard full-video export to preserve upscaling, interpolation, or HDR."`

---

## 5. Fixture 2 (Stage B) — Live ComfyUI `:8189` `Singularity V3` + `Native Audio Guide` (`CL2` + `CL3` + `CL4`)

**Stack:** `Minimax-h3_Singularity_ref2va_v3_pruned_int8.safetensors` + `minimax_h3_ref2v_turbo_fusion_8step_v1.0_pruned_comfyui.safetensors` (`1.0`, `BetaSamplingScheduler(8, 0.5, 0.7)`, `euler`, `MiniMaxH3SigmaShift(12.0, 3.0)`), `qwen3vl_32b_minimax_h3_int8_convrot.safetensors`, `minimax_h3_mt_video_vae_int8_convrot.safetensors`, `minimax_h3_audio_vae_fp32.safetensors`.
**Graph:** `LoadAudio(L01.wav)` -> `H3C_Timeline(width=768, height=448, context_frames="22", carry_audio=True, audio_continuation="guide")` -> `H3C_ContinuityProtection(strength=0.70, mode="full", feature_guard=0.55)` -> `SamplerCustomAdvanced` -> **`H3C_ContextAVDecode(video_output="full_clip", audio_normalize="raw")`** -> `H3C_SaveSegment`, followed by **`H3C_ExportContinuousLatent`** (`raw` and `film_std5`) executed directly inside ComfyUI `:8189`.

### 5.1 Live Registration, Timings & Invariants

- Both `H3C_ContextAVDecode` and `H3C_ExportContinuousLatent` registered cleanly in `/object_info` on isolated ComfyUI `:8189`.
- **Clip renders (`214` played frames = `8.92 s` across 2 scenes):**
  - `b1` (fresh, `73` frames): **`40.18 s`**
  - `b2` (continuing, `90` frames = `22` ctx + `68` new, `audio_continuation="guide"`, `@audio1 L01.wav`): **`48.19 s`**
  - `b3` (hard cut `cut=True, new_scene=True`, `73` frames): **`30.06 s`**
- **Continuous master exports inside ComfyUI `:8189`:** `raw` in **`10.06 s`**, `film_std5` in **`8.01 s`** (`2 scenes (1-2, 3), 214 frames (8.92 s), video=temporal_stream, seams=(0 exact, 1 crossfaded)`).
- **`CL2` latent & manifest invariants on `b1 -> b2`:**
  - `manifest.segments[1]["audio_continuation"] == "guide"`, `carried_audio == True`
  - **Frozen video carry error (`v1[:, :, -7:]` vs `v2[:, :, :7]`):** **`0.0`** (exact invariance under `H3C_ContinuityProtection`)
  - **Guided audio overlap max diff (`a1` tail vs `a2` prefix):** **`0.6554`** (audio genuinely free/guided by `cond_audio` + `@audio1`, triggering adaptive 4-tick cosine crossfade during continuous export)

### 5.2 Seam & Loudness Comparison (`b1 -> b2` Guided Seam at Frame `73`, `b2 -> b3` Cut at Frame `141`)

| Metric | Pixel-Stitched `_full.mp4` (`H3C_ContextAVDecode raw`) | Continuous `_continuous.mp4` (`raw`) | Continuous `_continuous_std5.mp4` (`film_std5`) |
|---|---:|---:|---:|
| **Seam 1 (`b1 -> b2`, f=73) Video MAE** | `3.060` | **`2.299` (-24.9%)** | **`2.299` (-24.9%)** |
| **Seam 1 (`b1 -> b2`, f=73) Video `luma_step`** | `+0.985` | **`-0.258` (3.8× smaller)** | **`-0.258` (3.8× smaller)** |
| **Seam 1 (`b1 -> b2`, f=73) Video `pop_ratio`** | `1.398` | **`1.067` (near-ideal 1.0)** | **`1.067` (near-ideal 1.0)** |
| **Seam 2 (`b2 -> b3`, f=141) Cut MAE / audio `sample_jump`** | `76.114` / `0.00045` | `76.108` / `0.00045` | `76.108` / `0.00045` |
| **Per-clip RMS (`b1 / b2 / b3`, dB)** | `-13.127 / -16.059 / -27.314` | **`-13.124 / -16.062 / -27.314`** | **`-13.124 / -16.062 / -27.314`** |
| **Overall RMS / A/V sync** | `-16.001 dB` / `-0.01 ms` | **`-16.000 dB` / `-0.01 ms`** | **`-16.000 dB` / `-0.01 ms`** |

- Every clip decoded through `H3C_ContextAVDecode(audio_normalize="raw")` matched `H3C_ExportContinuousLatent(audio_normalize="raw")` within **`0.003 dB`** (`0.001 dB` film-wide). Notice that `b1` reached `-13.124 dB` RMS (`std ≈ 0.221`, so `std * 5.0 ≈ 1.105 > 1.0`): stock per-clip `VAEDecodeAudio` would have compressed `b1` independently while leaving `b2` (`-16.06 dB`) and `b3` (`-27.31 dB`) unattenuated, introducing an artificial loudness step that `"raw"` and `"film_std5"` completely avoid.

---

## 6. Verdict

All Phase 29 acceptance criteria (`CL1`–`CL4`) passed on real CUDA hardware:
1. **`CL1` BigVGAN Halo (`256 core + 40 halo`):** 1,230× lower boundary error (`-87.0 dB` RMS), -36.6% VRAM, 2.36× faster than unchunked decode.
2. **`CL2` Native Audio Guide (`cond_audio`) + Adaptive 4-Tick Cosine Stitch:** Verified live on `Singularity V3 + 8-step Turbo Fusion LoRA` with `@audio1` (`carryErr = 0.0` on video, free guided audio `max_diff = 0.6554`, automatic adaptive crossfade, -37.4% mean audio `sample_jump` across 14 non-frozen seams on Fixture 1B).
3. **`CL3` Streaming Continuous Latent Master (`H3C_ExportContinuousLatent`):** Verified on both `ViT3DDecoder` (`3.95 GiB` O(1) peak VRAM) and `Sol-H3-VAE` (faster-than-real-time `51 s` for `57.08 s` at `1152×640`), reducing continuing video seam MAE by **13.3%–24.9%** across all 3 fixtures, cutting CPU RAM **7.8×** below a naive float32 tensor, holding **`±0.01 ms` A/V sync** on non-multiple-of-3 chains via 24-tap Kaiser sinc, and handling cross-resolution scene cuts cleanly.
4. **`CL4` Context-Warmed Single-Clip Decode (`H3C_ContextAVDecode`):** Verified drop-in compatibility with `H3C_SaveSegment`, **`0.003–0.005 dB`** loudness parity with continuous export, and **`0.0` max pixel error** (`11.9%` speedup) in `new_frames_only` mode.
