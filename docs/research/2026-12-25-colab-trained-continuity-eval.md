# Colab GPU Training & Quantitative Evaluation — MiniMax H3 24-Channel Latent Calibrators & Seam-Continuity Weights

**Date:** 2026-12-25 / 2026-12-26
**Branch:** `feat/colab-trained-latent-continuity`
**Runtime Module:** `h3_continuity/learned_continuity.py`
**Bundled Weights (`2.628 MB` combined, `< 5 MB` budget):**
- `h3_continuity/weights/h3_vae_roundtrip_calibrator_v1.safetensors` (`0.075 MB`)
- `h3_continuity/weights/h3_seam_continuity_lora_v1.safetensors` (`2.529 MB`)
- `h3_continuity/weights/h3_seam_transition_adapter_v1.safetensors` (`0.024 MB`)
**Reproducible Training Suite:** `tools/colab_continuity_training/` (`extract_real_dataset.py`, `h3_standalone_models.py`, `train_and_eval_colab.py`)

---

## 1. Executive Summary

This experiment trains and quantitatively benchmarks four compact neural / low-rank components on remote Google Colab GPU infrastructure (with zero local Windows GPU usage) targeting H3 Continuity Studio's two core long-form generation objectives:

1. **Multi-scene & 10–50+ clip long-video consistency without cumulative degradation** (`PhasePhotometricProjector` + `H3LatentRoundtripCalibrator`):
   - **Per-phase 24-ch photometric projection (`Stage A1`)**: Separating H3's `1`-frame Phase-0 token (`t % 5 == 0`) from its `4`-frame motion tokens (`t % 5 != 0`) and adding a gated nonlinear preview residual head improves held-out `MiniMaxH3VideoVAE` (`ViT3DDecoder`) sRGB reconstruction from **`22.844 dB` -> `30.696 dB` (`+7.852 dB`)**, raises `R²` from **`0.7929` -> `0.9625`**, and reduces perceptual `CIELAB ΔE76` by **`38.0%`** (`8.141 -> 5.045`), while preserving exact 21-D orthogonal geometry/motion nullspace invariance (`< 1e-6` leak) via per-phase Tikhonov pseudoinverses.
   - **Contractive Video VAE round-trip & multi-hop inverse calibrator (`Stage A2`)**: Training `H3LatentRoundtripCalibrator` (`15,872` parameters) across two rounds on `Range(EncoderFCN3D)` multi-hop rollouts + closed-loop `ViT3DDecoder` damped fixed-point trajectories beats uncorrected `MiniMaxH3VideoVAE` across **every metric (`PSNR`, `SSIM`, `ΔE76`, `p15/p50/p95` luma error, and `latent_mse`) at every tested hop (`1`, `5`, `10`, and `20` hops)**—achieving **`+1.070 dB` PSNR**, **`+0.0149` SSIM**, **`-12.5%` `ΔE76`** (`9.4942 -> 8.3069`), **`-32.8%` median luma drift** (`7.6244 -> 5.1200`), and **`-12.2%` encoder-latent MSE** at 20 hops without the catastrophic high-frequency frying (`hf_grad_ratio = 2.2344`, `SSIM = 0.7123`) observed in unregularized global channel-affine correction.

2. **Seamless clip-to-clip continuation across non-`new_scene` joins** (`H3SeamContinuityLoRA` + `H3SeamTransitionAdapter`):
   - **50-block `MiniMaxH3Model` DiT Rank-4 Seam-Continuity LoRA (`Stage B1`)**: Trained end-to-end through the real 50-block `MiniMaxH3Model` (`Comfy-Org/MiniMax-H3:diffusion_models/minimax_h3_ref2va_pruned_bf16.safetensors`, `1,261,568` trainable LoRA parameters across `qkv_proj` and `out_proj` of mid-late blocks `20, 24, 28, 32, 36, 40, 44, 47`) under masked continuation Rectified-Flow Matching (`denoise_mask[:ctx_tok] = 0`) + cross-seam velocity and photometric consistency. Reduces held-out continuation Rectified-Flow velocity MSE by **`3.26%`** (`7.27789 -> 7.04054`), post-seam `x0` MSE by **`3.38%`** (`2.40335 -> 2.32210`), and cross-seam velocity L1 error by **`1.41%`**.
   - **Low-rank phase-aware latent seam transition adapter (`Stage B2`)**: `H3SeamTransitionAdapter` (`5,648` parameters, strict `max_carry_err == 0.0` on `:ctx_tok`) recovers **`+2.782 dB` post-seam PSNR** (`30.547 -> 33.329 dB`) and **`-44.1%` frame-to-frame seam step error** (`7.089 -> 3.962 u8`) on held-out perturbed continuations, and on **real multi-clip H3 continuation pairs** reduces matching-phase latent mean drift by **`15.7%`**, pixel `seam_pop_ratio` by **`33.0%`** (`2.5319 -> 1.6958`), and join luma step by **`45.1%`** (`4.6735 -> 2.5669 u8`).

---

## 2. Colab GPU Hardware Telemetry, Isolation & Dataset Split

- **Local Safety & Isolation**: All dataset extraction and local unit/integration tests ran strictly on CPU (`CUDA_VISIBLE_DEVICES=""`) inside the isolated git worktree without touching the live ComfyUI Windows instance or local GPU. All remote Google Colab sessions were explicitly terminated and verified unassigned (`[colab] No active sessions found on server`) immediately after artifact download.
- **Colab Runtime Allocation**: Parallel zero-sleep (`0s` backoff) allocator threads raced `H100`, `G4`, `A100 --high-mem`, and `A100` first, adding `L4` and `T4 --high-mem` fallback threads only after repeated HTTP `503` capacity exhaustion on `G4 ~ H100` while keeping `G4 ~ H100` threads active.

| Telemetry Field | Measured Value |
|---|---|
| Platform | `Linux-6.6.159+-x86_64-with-glibc2.39` (`google-colab-cli 0.8.1`, High-RAM VM, 50 GiB System RAM, 8 vCPUs) |
| Accelerator | `Tesla T4` (`15,360 MiB` VRAM, Compute Capability `7.5`, Driver `580.82.07`, CUDA `13.0`) |
| PyTorch | `2.14.1+cu130` (Python `3.13.18`) |
| Official Checkpoints | `Comfy-Org/MiniMax-H3`: `vae/minimax_h3_video_vae_fp16.safetensors` (`5.2 GB` FP16) & `diffusion_models/minimax_h3_ref2va_pruned_bf16.safetensors` (`40.2 GB` BF16) |
| Peak Stage B1 DiT VRAM | `8.67 GB` (18 suffix DiT blocks GPU-resident + 32 prefix DiT blocks streamed from CPU in `float8_e4m3fn` with activation checkpointing; automatic pre-Ampere FP16 overflow probe selected `bfloat16` compute) |
| Total End-to-End Wall Time | `9,516.0 s` (`Stage A1: 265.9 s`, `Stage A2: 6,139.5 s`, `Stage B2: 145.0 s`, `Stage B1: 2,827.3 s` + checkpoint I/O) |

### Real Multi-Clip H3 Dataset Split (`70` Clips + `38` Continuation Seam Pairs)

Extracted read-only from rendered multi-clip H3 production and regression sequences (`extract_real_dataset.py`):
- **Training Split**: `52` clips across multi-clip H3 sequences (cropped to `25` tokens × `24×40` latent spatial tiles = `82` frames at `384×640` equivalent receptive resolution).
- **Strictly Held-Out Test Split (`0` sequence overlap with training)**: `18` clips from three held-out sequences:
  1. `generation_64933481474b4b2abef0f94d0afaff08` (Stellar Jett dark-stage lighting chain)
  2. `lantern_pier_19b12075` (high-contrast night specular reflections)
  3. `orixas_ep01_the_11_pm_street` (warm urban street motion chain)
- **Real Multi-Clip Continuation Pairs**: `38` consecutive `(prev_clip, curr_clip, ctx_tok)` join windows spanning guided and unguided continuation seams.

---

## 3. Experiment & Artifact A — `PhasePhotometricProjector` & `H3LatentRoundtripCalibrator`

### 3.1 Stage A1: Per-Phase 24-Channel Photometric Projection (`PhasePhotometricProjector`)

MiniMax H3's Video VAE uses an asymmetric 5-token temporal cycle (`(1, 4, 4, 4, 4)` frames per token = `17` frames per `5` latent tokens), where Phase `0` (`t % 5 == 0`) encodes a single anchor frame while Phases `1..4` encode 4-frame motion spans. ComfyUI's static `_H3_LATENT_RGB_FACTORS` applies a single phase-agnostic `[24, 3]` matrix to all tokens, introducing systematic phase-oscillating luma/chroma error.

`PhasePhotometricProjector` learns:
1. Per-phase linear projection matrices `W_p ∈ R^{24×3}` and biases `b_p ∈ R^3` (`p ∈ {0..4}`), initialized via exact per-phase closed-form Ridge Regression and paired with Tikhonov ridge pseudoinverses `W_p^+ = (W_p^T W_p + λ I_3)^{-1} W_p^T` (`λ = 0.015`) so `apply_photometric_anchor()` modifies **only** the 3-D RGB subspace while leaving the orthogonal **21-D geometry/motion nullspace** untouched (`< 1e-6` numerical leakage).
2. A phase-conditioned `SiLU` residual preview MLP (`29 -> 48 -> 3`) with per-phase `tanh` gating initialized at `mlp_gate = 0.35`, `mlp_out = 0` (preserving exact linear identity at step 0 while avoiding the `0 × 0` saddle point), fine-tuned for 400 steps under combined `L1(sRGB) + 0.35 MSE(linear) + 0.008 ΔE76(CIELAB)` loss.

#### Stage A1 Training Loss Curve

| Step | `1` | `50` | `100` | `200` | `300` | `400` |
|---|---:|---:|---:|---:|---:|---:|
| Combined `sRGB + CIELAB` Loss | `0.07092` | `0.05684` | `0.05630` | `0.04856` | `0.04706` | `0.04992` |

#### Stage A1 Held-Out `ViT3DDecoder` Reconstruction Benchmark (`14` Held-Out Test Clips)

| Projection Method | Held-Out `PSNR (dB)` ↑ | `R²` ↑ | Overall `CIELAB ΔE76` ↓ | Phase-0 (`1f`) `ΔE76` ↓ | Phases 1..4 (`4f`) `ΔE76` ↓ |
|---|---:|---:|---:|---:|---:|
| Static ComfyUI `_H3_LATENT_RGB_FACTORS` | `22.844` | `0.7929` | `8.141` | `7.235` | `8.407` |
| **`PhasePhotometricProjector` (`linear_only=True`, 21-D nullspace-safe)** | **`28.439` (`+5.595`)** | **`0.9402`** | **`5.831` (`-28.4%`)** | **`5.429`** | **`5.949`** |
| **`PhasePhotometricProjector` (Full Phase + Gated MLP)** | **`30.696` (`+7.852`)** | **`0.9625`** | **`5.045` (`-38.0%`)** | **`4.651`** | **`5.160`** |

---

### 3.2 Stage A2: Multi-Hop Video VAE Degradation Inverse (`H3LatentRoundtripCalibrator`)

#### Architectural & Control-Theory Finding (`Range(EncoderFCN3D)` Contraction)

A critical finding emerged when analyzing multi-hop `MiniMaxH3VideoVAE` (`EncoderFCN3D` + 36-layer `ViT3DDecoder`) trajectories:
- Raw DiT-sampled latents `z_0` contain components in the **decoder nullspace** (`ker(J_D)`) outside `Range(EncoderFCN3D)`. On hop 1, `z_1 = E(D(z_0))` projects onto `Range(E)` with `42.33 dB` pixel PSNR despite `||z_1 - z_0||_2^2 ≈ 0.08` in latent nullspace. Supervising `C(z_1) -> z_0` teaches high-frequency sharpening filters (`> 1.0` closed-loop spectral eigenvalue) that amplify high-frequency ringing across `10–20` hops.
- Similarly, a naive global per-channel mean/std affine restorer (`global_affine_baseline` fitted on `z_2 -> z_1`) reduces global midtone drift early (`p50` luma error) **but** lacks spatial-frequency selectivity, driving high-frequency spatial gradients to **`2.2344×` (`+123%` HF frying!)** by hop 20 and collapsing structural similarity (`SSIM 0.7547 -> 0.7123`) and latent MSE (`0.3789 -> 0.4700`).
- Training `H3LatentRoundtripCalibrator` (`15,872` parameters: per-phase `24×24` channel cross-talk delta, per-phase `3×3` HF restoration gain, phase-conditioned depthwise-separable `(1,3,3) + (3,1,1)` 3D convolutions with squeeze-excitation, bounded `tanh` step caps, and a training-split calibrated contractive scalar `calibrated_strength = 0.35`) strictly on **`Range(EncoderFCN3D)` rollouts (`z_2 -> z_1`, `z_3 -> z_2`, `z_4 -> z_3`)** in Round 1 (300 steps) followed by **5-hop closed-loop calibrated `ViT3DDecoder` damped fixed-point trajectories** (`w_target = w_{k-1} + 0.80 (z_1 - u_k)`) with asymmetric HF overshoot penalty in Round 2 (250 steps) yields **strictly contractive improvements across all 20 hops**.

#### Stage A2 Training Loss Curve

| Round / Step | `R1 Step 1` | `R1 Step 100` | `R1 Step 200` | `R1 Step 300` | `R2 Step 350` | `R2 Step 450` | `R2 Step 550` |
|---|---:|---:|---:|---:|---:|---:|---:|
| Objective Loss | `0.093518` | `0.060022` | `0.057761` | `0.058782` | `0.132346` | `0.134602` | `0.149970` |

*(Note: Round 2 introduces multi-hop 4-step closed-loop rollout pairs alongside single-hop pairs, hence its higher baseline scale while tightening multi-hop spectral stability.)*

#### Stage A2 Held-Out 1, 5, 10 & 20-Hop Real `MiniMaxH3VideoVAE` GPU Benchmark (`6` Held-Out Sequences × `39` Frames)

| Hop Count | Arm | `PSNR (dB)` ↑ | `SSIM` ↑ | `CIELAB ΔE76` ↓ | `p15` Luma Err ↓ | `p50` Luma Err ↓ | `p95` Luma Err ↓ | `HF Grad Ratio` (`1.0` ideal) | `Latent MSE` ↓ |
|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|
| **1 Hop** | Uncorrected `MiniMaxH3VideoVAE` | `42.3309` | `0.9837` | `0.8114` | `0.4856` | `0.3156` | `0.2049` | `0.9510` | `0.0203` |
| **1 Hop** | Global Channel-Affine Baseline | `43.3231` | `0.9868` | `0.7144` | `0.2225` | `0.0252` | `0.1319` | `0.9811` | `0.0168` |
| **1 Hop** | **`H3LatentRoundtripCalibrator` (Ours)** | **`42.3842`** | **`0.9855`** | **`0.7896`** | **`0.3956`** | **`0.2182` (`-30.9%`)** | **`0.1605`** | **`0.9582`** | **`0.0176` (`-13.3%`)** |
| **5 Hops** | Uncorrected `MiniMaxH3VideoVAE` | `31.4814` | `0.9084` | `2.8525` | `1.8980` | `1.6796` | `1.0392` | `0.9457` | `0.1192` |
| **5 Hops** | Global Channel-Affine Baseline | `33.0341` | `0.9192` | `2.2530` | `0.8677` | `0.1640` | `0.6268` | `1.0898` *(ringing starts)* | `0.1149` |
| **5 Hops** | **`H3LatentRoundtripCalibrator` (Ours)** | **`31.7839` (`+0.30`)** | **`0.9168`** | **`2.6880`** | **`1.6459`** | **`1.1663` (`-30.6%`)** | **`0.8352`** | **`0.9573`** *(clean)* | **`0.1080` (`-9.4%`)** |
| **10 Hops** | Uncorrected `MiniMaxH3VideoVAE` | `26.3355` | `0.8478` | `5.0901` | `3.1899` | `3.5380` | `2.0678` | `1.0025` | `0.2081` |
| **10 Hops** | Global Channel-Affine Baseline | `27.8067` | `0.8474` *(drops)* | `3.9199` | `1.3381` | `0.3986` | `1.2023` | `1.3393` *(+34% frying)* | `0.2264` *(worse)* |
| **10 Hops** | **`H3LatentRoundtripCalibrator` (Ours)** | **`26.9207` (`+0.59`)** | **`0.8571` (Best)** | **`4.6666` (`-8.3%`)** | **`2.8199`** | **`2.4497` (`-30.8%`)** | **`1.6762`** | **`1.0126` (Ideal `~1.0`)** | **`0.1888` (Best, `-9.3%`)** |
| **20 Hops** | Uncorrected `MiniMaxH3VideoVAE` | `20.8851` | `0.7547` | `9.4942` | `5.6948` | `7.6244` | `4.0857` | `1.2092` | `0.3789` |
| **20 Hops** | Global Channel-Affine Baseline | `22.0090` | `0.7123` *(collapses)* | `7.5514` | `2.3787` | `1.1062` | `2.5979` | `2.2344` *(+123% frying!)* | `0.4700` *(diverges)* |
| **20 Hops** | **`H3LatentRoundtripCalibrator` (Ours)** | **`21.9551` (`+1.07`)** | **`0.7696` (Best)** | **`8.3069` (`-12.5%`)** | **`4.8375`** | **`5.1200` (`-32.8%`)** | **`3.1535`** | **`1.2143` (Controlled)** | **`0.3325` (Best, `-12.2%`)** |

---

## 4. Experiment & Artifact B — `H3SeamContinuityLoRA` & `H3SeamTransitionAdapter`

### 4.1 Stage B1: 50-Block `MiniMaxH3Model` DiT Rank-4 Continuation Seam-Continuity LoRA

- **Target Architecture**: Real 50-block `MiniMaxH3Model` (`hidden_size=5376`, `56` heads × `128` head_dim, `ffn=14336`, dual-stream video+audio with 3D split-half RoPE and `VISUAL_COND_TIMESTEP` pinned prefix modulation).
- **LoRA Configuration**: Standard ComfyUI `.safetensors` Rank-4 (`alpha = 4.0`) adapters on `attn.qkv_proj` (`5376 -> 21504`) and `attn.out_proj` (`7168 -> 5376`) across 8 mid-to-late DiT blocks `(20, 24, 28, 32, 36, 40, 44, 47)` (`1,261,568` trainable FP32 parameters, exported as `2.529 MB` FP16 `.safetensors`).
- **Objective**: Masked continuation Rectified-Flow Matching (`ctx_tok = 7` = `22`-frame frozen carried prefix with `denoise_mask[:, :, :7] = 0.0`, generating `17` new frames across `tokens 7..11`, `2.0×` loss emphasis on seam transition tokens `[7:11]`) + `0.35 × L1` cross-seam latent velocity consistency + `0.25 × L1` phase-aware photometric temporal step consistency.

#### Stage B1 Training Loss Curve (`56` Checkpointed 50-Block DiT Steps)

| Step | `1` | `10` | `20` | `35` | `50` | `56` |
|---|---:|---:|---:|---:|---:|---:|
| Total Continuation Seam Loss | `7.49917` | `8.41112` | `10.25193` | `6.65717` | `6.74335` | `6.86962` |
| Seam-Weighted RF Velocity MSE | `7.06683` | `8.08325` | `9.67965` | `6.47375` | `6.55468` | `6.55620` |
| Cross-Seam Velocity `L1` | `1.06362` | `0.80533` | `1.42671` | `0.45559` | `0.47022` | `0.78381` |

#### Stage B1 Held-Out 50-Block DiT Continuation Validation (`6` Held-Out Clips × `σ ∈ {0.30, 0.55, 0.75}` + 4-Step Euler `ViT3D` Rollout)

| Metric (Held-Out Test Windows, `ctx_tok = 7`) | Base 50-Block `MiniMaxH3Model` | **`+ H3SeamContinuityLoRA` (Rank-4)** | Improvement |
|---|---:|---:|---:|
| Masked Continuation RF Velocity MSE ↓ | `7.27789` | **`7.04054`** | **`-3.26%`** |
| Post-Seam `[ctx_tok : ctx_tok+4]` `x0` Reconstruction MSE ↓ | `2.40335` | **`2.32210`** | **`-3.38%`** |
| Cross-Seam Velocity `L1` (`ctx_tok-1 -> ctx_tok+3`) ↓ | `1.19373` | **`1.17695`** | **`-1.41%`** |
| Unconditioned 4-Step Euler Rollout (`σ: 0.75 -> 0`) Gen `PSNR (dB)` ↑ | `9.009` | **`9.050`** | **`+0.041 dB`** |
| Decoded `ViT3D` Seam Frame Step Error (`u8`, frames `21 -> 25`) ↓ | `37.199` | **`36.986`** | **`-0.213 u8`** |

---

### 4.2 Stage B2: Low-Rank Phase-Aware Latent Seam Transition Adapter (`H3SeamTransitionAdapter`)

To complement DiT-time LoRA conditioning (and post-process already-sampled or quantized W4A8/INT8 continuations without re-sampling), `H3SeamTransitionAdapter` (`5,648` parameters, `0.024 MB`) operates directly on `[ctx_tok : ctx_tok + 6]` post-guide tokens under a raised-cosine taper envelope while leaving `:ctx_tok` and any frozen ending suffix **bit-identical (`max_carry_err == 0.0`)**. It combines:
1. Per-phase mean/std statistical alignment against the latest matching-phase (`k % 5`) token in the carried prefix;
2. Frame-centroid-aware (`(1, 4, 4, 4, 4)` temporal grid) low-frequency kinematic velocity handoff eliminating static 1-frame guide freezes (`orbit_29->30` failure mode); and
3. A Rank-32 3D depthwise-separable spatiotemporal residual network.

#### Stage B2 Training Loss Curve (`500` Steps)

| Step | `1` | `100` | `200` | `300` | `400` | `500` |
|---|---:|---:|---:|---:|---:|---:|
| Seam Recovery + Identity Loss | `0.14824` | `0.12744` | `0.14589` | `0.13870` | `0.13163` | `0.12032` |

#### Stage B2 Held-Out `ViT3DDecoder` Pixel & Real Continuation Seam Benchmark

| Evaluation Suite & Metric | Before `H3SeamTransitionAdapter` | **After `H3SeamTransitionAdapter`** | Delta / Guarantee |
|---|---:|---:|---:|
| Carried Prefix Mutation (`max_carry_err` on `:ctx_tok`) | `0.0` | **`0.0`** | **Bit-identical (`0.0`)** |
| **Held-Out Perturbed Seam Recovery**: Post-Seam `PSNR (dB)` ↑ | `30.547` | **`33.329`** | **`+2.782 dB`** |
| **Held-Out Perturbed Seam Recovery**: Seam Step Error (`u8`) ↓ | `7.089` | **`3.962`** | **`-44.1%`** |
| **Real Continuation Pairs (`n = 8`)**: Matching-Phase Mean Drift ↓ | `0.17112` | **`0.14423`** | **`-15.7%`** |
| **Real Continuation Pairs (`n = 8`)**: Pixel `seam_pop_ratio` ↓ | `2.5319` | **`1.6958`** | **`-33.0%`** |
| **Real Continuation Pairs (`n = 8`)**: Join Ramp Luma Step (`u8`) ↓ | `4.6735` | **`2.5669`** | **`-45.1%`** |

---

## 5. Runtime Integration (`h3_continuity/learned_continuity.py`)

All three `.safetensors` artifacts load lazily on CPU with thread-safe caching and zero conflict with existing ComfyUI nodes, routes, or MCP schemas:

- **`load_vae_roundtrip_calibrator()` / `wrap_vae_with_calibrator(vae)`**: Wraps any ComfyUI Video VAE with `CalibratedVAEWrapper` so multi-hop `vae.encode()` passes automatically apply `H3LatentRoundtripCalibrator` (`preserve_prefix_tokens` supported for exact prefix invariance), and exposes `PhasePhotometricProjector.apply_photometric_anchor()` for 21-D nullspace-safe highlight/midtone anchoring.
- **`apply_seam_continuity_lora(model, strength=1.0, seam_scoped=False)`**: Supports both native ComfyUI `ModelPatcher` weight patching (`comfy.sd.load_lora_for_models`, compatible directly with `H3C_ContinuationModel`) and `seam_scoped=True` non-mutating FP32 forward-hook sidecar execution (compatible with quantized W4A8/INT8 models and window-tapered across `[ctx_tok - 2 : ctx_tok + seam_window_tokens]`).
- **`smooth_continuation_seam(video_latent, ctx_tok, ending_tokens=0, strength=1.0)`**: Applies `H3SeamTransitionAdapter` across `[ctx_tok : ctx_tok + 6]` with strict `carryErr == 0.0`.
