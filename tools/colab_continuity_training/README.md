# MiniMax H3 Google Colab GPU Continuity Training Workflow

Reproducible Google Colab GPU training, evaluation, and weight packaging workflow for H3 Continuity Studio's learned continuity weights (`h3_continuity/weights/` and `h3_continuity/learned_continuity.py`), powered by the canonical `python -m tools.training` CLI and declarative YAML recipes in `configs/training/`.

> **Consolidation notice:** The legacy standalone scripts `train_and_eval_colab.py` and `extract_real_dataset.py` in this directory are deprecated and now act as thin shims delegating to `python -m tools.training`. Do **not** upload partial files to Colab; always check out the full repository so package imports (`h3_continuity.learned_continuity`, `continuity_resolution`, `weights_manifest`) and YAML recipes stay in sync.

## Security & Split Integrity Guarantees

Running the canonical `tools.training` CLI on Colab guarantees:
- **Safe `.pt` deserialization:** All dataset bundles are loaded with `torch.load(..., weights_only=True)` in `tools/training/dataset.py`.
- **No multi-sequence split leakage:** `tools/training/train.py` refuses `clip_fallback` splits whenever multiple sequences exist with zero held-out test clips.
- **Valid weight manifests & 5 MB git budget:** Downloaded weights are installed via `python -m tools.training package --copy-bundled` and verified with `python -m tools.training verify-manifest` so SHA-256 hashes in `h3_continuity/weights/manifest.json` never go stale.

## Bundled YAML Recipes (`configs/training/`)

| Recipe | Output Weight | Storage |
|---|---|---|
| `configs/training/vae_roundtrip_calibrator.yaml` | `h3_vae_roundtrip_calibrator_v1.safetensors` | Bundled |
| `configs/training/seam_transition_adapter.yaml` | `h3_seam_transition_adapter_v1.safetensors` | Bundled |
| `configs/training/seam_continuity_lora.yaml` | `h3_seam_continuity_lora_v1.safetensors` | Bundled |
| `configs/training/antiburn_universal_lora.yaml` | `h3_antiburn_universal_v1.safetensors` | External (`> 5 MB` budget) |

## End-to-End Google Colab Workflow

### 1. Extract Dataset Bundle Locally (CPU-Only, Read-Only)

```bash
python -m tools.training extract \
  --sequences-root /path/to/ComfyUI/output/h3_sequences \
  --config configs/training/seam_continuity_lora.yaml \
  --output /tmp/h3_dataset.pt
```

### 2. Clone Repository & Install Training Dependencies on Colab

Keep runtime `requirements.txt` untouched and install the isolated training dependencies from `requirements-training.txt` inside your Colab runtime:

```bash
git clone https://github.com/KadoBOT/ComfyUI-H3-Continuity-Studio.git /content/ComfyUI-H3-Continuity-Studio
cd /content/ComfyUI-H3-Continuity-Studio
pip install -r requirements-training.txt
```

Upload `/tmp/h3_dataset.pt` to `/content/h3_dataset.pt` (via Colab file upload, Google Drive mount, or `colab upload`).

### 3. Verify Runtime Plan on Colab (Dry-Run)

```bash
cd /content/ComfyUI-H3-Continuity-Studio
python -m tools.training train \
  --config configs/training/seam_continuity_lora.yaml \
  --dry-run
```

`tools.training` automatically detects the Colab GPU (`H100`, `A100`, `G4`, `L4`, or `16 GB T4`), selects `bf16` compute, enables FP8 CPU→GPU prefix block streaming and activation checkpointing when needed, and writes Hugging Face cache files under `/content/hf_cache`.

### 4. Train All Three Bundled Continuity Recipes on Colab

```bash
cd /content/ComfyUI-H3-Continuity-Studio

# 1. Stage A: PhasePhotometricProjector + H3LatentRoundtripCalibrator
python -m tools.training train \
  --config configs/training/vae_roundtrip_calibrator.yaml \
  --dataset /content/h3_dataset.pt \
  --output-dir /content/out

# 2. Stage B2: H3SeamTransitionAdapter (using the freshly trained calibrator)
python -m tools.training train \
  --config configs/training/seam_transition_adapter.yaml \
  --dataset /content/h3_dataset.pt \
  --calibrator-path /content/out/h3_vae_roundtrip_calibrator_v1.safetensors \
  --output-dir /content/out

# 3. Stage B1: Rank-4 MiniMax H3 DiT Seam-Continuity LoRA
python -m tools.training train \
  --config configs/training/seam_continuity_lora.yaml \
  --dataset /content/h3_dataset.pt \
  --calibrator-path /content/out/h3_vae_roundtrip_calibrator_v1.safetensors \
  --checkpoint-every 16 \
  --eval-every 16 \
  --output-dir /content/out
```

#### Optional: Train External Anti-Burn LoRA & Resume Interrupted Colab Sessions

```bash
# Initial run with periodic checkpoints and validation snapshots
python -m tools.training train \
  --config configs/training/antiburn_universal_lora.yaml \
  --dataset /content/h3_dataset.pt \
  --checkpoint-every 16 \
  --eval-every 16 \
  --output-dir /content/out/antiburn_universal_lora

# Resume after a Colab runtime disconnect
python -m tools.training train \
  --config configs/training/antiburn_universal_lora.yaml \
  --dataset /content/h3_dataset.pt \
  --resume latest \
  --output-dir /content/out/antiburn_universal_lora
```

### 5. Download Artifacts Locally, Package into `manifest.json`, and Verify

Download `/content/out/*.safetensors` and `/content/out/*_results.json` to a local staging directory (for example `.tmp/colab_out/`). Do **not** overwrite `h3_continuity/weights/*.safetensors` directly — install them with `tools.training package --copy-bundled` and verify the manifest:

```bash
python -m tools.training package \
  --config configs/training/vae_roundtrip_calibrator.yaml \
  --artifact .tmp/colab_out/h3_vae_roundtrip_calibrator_v1.safetensors \
  --metrics-json .tmp/colab_out/vae_roundtrip_calibrator_results.json \
  --copy-bundled

python -m tools.training package \
  --config configs/training/seam_transition_adapter.yaml \
  --artifact .tmp/colab_out/h3_seam_transition_adapter_v1.safetensors \
  --metrics-json .tmp/colab_out/seam_transition_adapter_results.json \
  --copy-bundled

python -m tools.training package \
  --config configs/training/seam_continuity_lora.yaml \
  --artifact .tmp/colab_out/h3_seam_continuity_lora_v1.safetensors \
  --metrics-json .tmp/colab_out/seam_continuity_lora_results.json \
  --copy-bundled

# Verify SHA-256 hashes, recipe references, and the 5 MB bundled git budget
python -m tools.training verify-manifest
```

For external weights such as `h3_antiburn_universal_v1.safetensors`, copy the `.safetensors` file into `ComfyUI/models/loras/` and see `tools/training/README.md` for full evaluation and external packaging options.
