# MiniMax H3 Colab GPU Continuity Training & Multi-Hop Evaluation Suite

Reproducible Google Colab GPU training and quantitative evaluation suite for H3 Continuity Studio's compact learned continuity weights (`h3_continuity/weights/` and `h3_continuity/learned_continuity.py`).

## What This Suite Trains & Evaluates

1. **Stage A1 — `PhasePhotometricProjector` (`h3_vae_roundtrip_calibrator_v1.safetensors`)**:
   - Calibrates per-phase (`t % 5 in {0..4}`, separating H3's `1`-frame Phase-0 token from `4`-frame Phases `1..4`) `24-ch -> [-1, +1] RGB & CIELAB` projection matrices, exact 21-D geometry/motion nullspace-preserving Tikhonov pseudoinverses, and a gated nonlinear preview residual head against ground-truth `MiniMaxH3VideoVAE` (`ViT3DDecoder`) GPU-decoded frames.
2. **Stage A2 — `H3LatentRoundtripCalibrator` (`h3_vae_roundtrip_calibrator_v1.safetensors`)**:
   - Trains a phase-conditioned 3D depthwise-separable spectral & channel-affine residual inverse network directly on `Range(EncoderFCN3D)` multi-hop `MiniMaxH3VideoVAE` (`EncoderFCN3D` + 36-layer `ViT3DDecoder`) GPU rollouts across two rounds (open-loop encoder-manifold inversion + closed-loop calibrated ViT3D damped fixed-point refinement with asymmetric high-frequency overshoot regularization and training-split contractive strength calibration).
   - Benchmarks **1, 5, 10, and 20 real `MiniMaxH3VideoVAE` encode-decode hops** on held-out sequences (`PSNR`, `SSIM`, `CIELAB ΔE76`, `p15/p50/p95` luma error, high-frequency spatial gradient retention ratio, and 24-ch encoder-manifold latent MSE).
3. **Stage B1 — Rank-4 MiniMax H3 DiT Continuation Seam-Continuity LoRA (`h3_seam_continuity_lora_v1.safetensors`)**:
   - Loads the 50-block `MiniMaxH3Model` (`Comfy-Org/MiniMax-H3`, native lossless BF16 on `H100`/`G4` >=60 GB GPUs or automatic `float8_e4m3fn` frozen-block streaming + activation checkpointing on `A100-40GB`/`L4`/`T4 High-RAM`) and trains a standard ComfyUI-format Rank-4 LoRA across mid-late continuation/motion/lighting DiT blocks (`20, 24, 28, 32, 36, 40, 44, 47`) under masked continuation Rectified-Flow Matching (`denoise_mask[:ctx_tok] = 0`) + cross-seam velocity and photometric consistency.
4. **Stage B2 — `H3SeamTransitionAdapter` (`h3_seam_transition_adapter_v1.safetensors`)**:
   - Trains a low-rank phase-aware latent kinematic & statistical transition smoother over post-guide tokens `[ctx_tok : ctx_tok + 6]` (`carryErr == 0.0` on `:ctx_tok`), evaluated end-to-end through `MiniMaxH3VideoVAE` pixel decoding.

## Reproducing on Google Colab CLI (`G4` / `H100`)

```bash
# 1. Extract compact read-only dataset bundle from rendered H3 sequences (CPU-only):
CUDA_VISIBLE_DEVICES="" python tools/colab_continuity_training/extract_real_dataset.py \
  --sequences-root /path/to/ComfyUI/output/h3_sequences \
  --sequences seq_a:10 seq_b:8 \
  --held-out seq_b \
  --output /tmp/h3_real_dataset_compact.pt

# 2. Allocate a Colab H100 or G4 GPU runtime (tight zero-wait retry loop):
while true; do
  colab new -s h3train --gpu H100 && break
  colab new -s h3train --gpu G4 && break
done

# 3. Upload scripts + dataset bundle & install lightweight HF transfer helper:
colab install -s h3train safetensors huggingface_hub hf_transfer
colab upload -s h3train /tmp/h3_real_dataset_compact.pt /content/h3_real_dataset_compact.pt
colab upload -s h3train h3_continuity/learned_continuity.py /content/h3_continuity/learned_continuity.py
colab upload -s h3train tools/training/h3_standalone_models.py /content/tools/training/h3_standalone_models.py
colab upload -s h3train tools/colab_continuity_training/train_and_eval_colab.py /content/tools/colab_continuity_training/train_and_eval_colab.py

# 4. Run full GPU training & multi-hop evaluation:
echo '!python3 /content/tools/colab_continuity_training/train_and_eval_colab.py --dataset /content/h3_real_dataset_compact.pt --output-dir /content/out' \
  | colab exec -s h3train

# 5. Download trained weights (< 4 MB total) & telemetry JSON, then release the VM:
colab download -s h3train /content/out/h3_vae_roundtrip_calibrator_v1.safetensors h3_continuity/weights/h3_vae_roundtrip_calibrator_v1.safetensors
colab download -s h3train /content/out/h3_seam_continuity_lora_v1.safetensors h3_continuity/weights/h3_seam_continuity_lora_v1.safetensors
colab download -s h3train /content/out/h3_seam_transition_adapter_v1.safetensors h3_continuity/weights/h3_seam_transition_adapter_v1.safetensors
colab download -s h3train /content/out/colab_training_results.json /tmp/colab_training_results.json
colab stop -s h3train
```
