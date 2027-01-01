# Native PyTorch MiniMax H3 Continuity Training Suite

Reproducible, config-driven training, evaluation, and weight packaging suite for MiniMax H3 continuation LoRAs and latent calibrators. Works on both **local CUDA GPUs** (16 GB+ with automatic FP8 prefix block streaming and activation checkpointing) and **Google Colab runtimes** through one declarative YAML schema in `configs/training/`.

## Installation (Isolated Training Environment)

Runtime `requirements.txt` intentionally keeps only `jsonschema` and `PyYAML` so standard ComfyUI installs stay lightweight. Install training dependencies in an isolated environment:

```bash
pip install -r requirements-training.txt
```

## Declarative YAML Recipes (`configs/training/`)

| Recipe | Output Weight | Storage | Loader / Node |
|---|---|---|---|
| `configs/training/seam_continuity_lora.yaml` | `h3_seam_continuity_lora_v1.safetensors` | Bundled (`2.53 MB`) | `LoraLoaderModelOnly` / `H3C_ContinuationModel` / `H3C_ClipLoraRouter` |
| `configs/training/antiburn_universal_lora.yaml` | `h3_antiburn_universal_v1.safetensors` | External (`> 5 MB` budget) | `LoraLoaderModelOnly` / `H3C_ContinuationModel` / `H3C_ClipLoraRouter` |
| `configs/training/vae_roundtrip_calibrator.yaml` | `h3_vae_roundtrip_calibrator_v1.safetensors` | Bundled (`0.075 MB`) | `learned_continuity` / `H3C_ContextAVDecode` |
| `configs/training/seam_transition_adapter.yaml` | `h3_seam_transition_adapter_v1.safetensors` | Bundled (`0.024 MB`) | `learned_continuity` / `H3C_ContinuityProtection` |

## CLI Workflow

### 1. Extract Dataset Bundle (CPU-Only, Read-Only)

```bash
python -m tools.training extract \
  --sequences-root /path/to/ComfyUI/output/h3_sequences \
  --config configs/training/seam_continuity_lora.yaml \
  --output .tmp/h3_dataset.pt
```

### 2. Inspect Resolved Runtime Plan (Local CUDA or Colab)

```bash
python -m tools.training train \
  --config configs/training/seam_continuity_lora.yaml \
  --dry-run
```

On 16 GB GPUs (e.g., Tesla T4 or RTX 4060 Ti / 4080), `resolve_runtime_plan()` automatically selects `bf16` compute, enables FP8 CPU→GPU prefix block streaming (`18` GPU-resident suffix blocks), enables activation checkpointing, and caps spatial tiles to `12x16`.

### 3. Train, Evaluate, and Package

```bash
# Train from YAML recipe (with periodic checkpoints and validation snapshots)
python -m tools.training train \
  --config configs/training/seam_continuity_lora.yaml \
  --dataset .tmp/h3_dataset.pt \
  --checkpoint-every 16 \
  --eval-every 16

# Resume an interrupted DiT LoRA run from the latest saved checkpoint
python -m tools.training train \
  --config configs/training/antiburn_universal_lora.yaml \
  --dataset .tmp/h3_dataset.pt \
  --resume latest

# Train and package with automatic validation regression gating (pass --allow-regression to override)
python -m tools.training train \
  --config configs/training/seam_continuity_lora.yaml \
  --dataset .tmp/h3_dataset.pt \
  --package

# Evaluate CPU invariants & key structure (default fast mode)
python -m tools.training evaluate \
  --config configs/training/seam_continuity_lora.yaml \
  --artifact .tmp/training_out/seam_continuity_lora/h3_seam_continuity_lora_v1.safetensors

# Evaluate held-out recipe metrics on a .pt bundle, h3c-dataset-v1 directory, or raw sequences dir (local GPU or Colab)
python -m tools.training evaluate \
  --config configs/training/seam_continuity_lora.yaml \
  --artifact .tmp/training_out/seam_continuity_lora/h3_seam_continuity_lora_v1.safetensors \
  --dataset .tmp/h3_dataset.pt \
  --output .tmp/eval_report.json

# Benchmark a rendered multi-segment sequence against a baseline with threshold gates (read-only)
python -m tools.training evaluate \
  --config configs/training/antiburn_universal_lora.yaml \
  --artifact /path/to/ComfyUI/models/loras/h3_antiburn_universal_v1.safetensors \
  --sequence /path/to/ComfyUI/output/h3_sequences/cand_seq \
  --baseline /path/to/ComfyUI/output/h3_sequences/base_seq \
  --max-delta-e 8.0 \
  --max-seam-luma-step 6.0 \
  --output .tmp/antiburn_eval.json

# Package into h3_continuity/weights/manifest.json directly from an evaluation report
python -m tools.training package \
  --config configs/training/seam_continuity_lora.yaml \
  --artifact .tmp/training_out/seam_continuity_lora/h3_seam_continuity_lora_v1.safetensors \
  --metrics-json .tmp/eval_report.json \
  --require-metrics \
  --copy-bundled

# Verify manifest & smoke spec weight mappings (metadata-only on fresh checkouts without external LoRA files)
python -m tools.training verify-manifest
python tools/smoke.py --check-weights --allow-unpublished-external --spec examples/prefixstream_scenes/smoke/s1_antiburn03.json
python tools/smoke.py --check-weights --allow-unpublished-external --spec examples/prefixstream_scenes/smoke/s1_phase2.json

# Or strictly verify local external weights against manifest metadata
python tools/smoke.py --check-weights --external-dir /path/to/ComfyUI/models/loras --spec examples/prefixstream_scenes/smoke/s1_antiburn03.json
```

## Storage Policy for Bundled vs. External Weights

- All bundled `.safetensors` files tracked in git under `h3_continuity/weights/` MUST stay under **5 MB total** (`5,242,880` bytes), enforced by `tools/training/package.py` and CPU unit tests.
- The three bundled `v1` weights (`2.63 MB` total) and `manifest.json` are also mirrored publicly on Hugging Face at **[`rambrogi/ComfyUI-H3-Continuity-Studio`](https://huggingface.co/rambrogi/ComfyUI-H3-Continuity-Studio)** so standalone ComfyUI users and automated pipelines can download and SHA-256 verify them directly (for example, placing `h3_seam_continuity_lora_v1.safetensors` in `ComfyUI/models/loras/` for `LoraLoaderModelOnly`).
- Larger custom LoRAs (such as Rank-8+ `h3_antiburn_universal_v1.safetensors`) use `artifact.storage: external` in their YAML recipe and `manifest.json`. Publish them via GitHub Releases or Hugging Face Hub (`rambrogi/ComfyUI-H3-Continuity-Studio`) and copy the `.safetensors` file into `ComfyUI/models/loras/` for `LoraLoaderModelOnly`.
