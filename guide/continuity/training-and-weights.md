# Training and continuity weights

H3 Continuity ships a native PyTorch training, evaluation, and weight packaging CLI (`tools/training/`) driven by declarative YAML recipes in `configs/training/` and tracked in `h3_continuity/weights/manifest.json`. It runs on local CUDA GPUs (16 GB+ with automatic FP8 CPU→GPU prefix block streaming and activation checkpointing) and on Google Colab runtimes.

For the full contributor CLI flag reference, see [`tools/training/README.md`](https://github.com/KadoBOT/ComfyUI-H3-Continuity-Studio/blob/main/tools/training/README.md).

## Isolated installation

The runtime `requirements.txt` intentionally keeps only `jsonschema` and `PyYAML` so standard ComfyUI installs stay lightweight. Install the training dependencies in a separate Python environment using `requirements-training.txt`:

```bash
pip install -r requirements-training.txt
```

`requirements-training.txt` installs `torch`, `safetensors`, `huggingface_hub`, `hf_transfer`, `numpy`, and `PyYAML`.

## Declarative YAML recipes (`configs/training/`)

Every continuity weight artifact is defined by a recipe under `configs/training/` and registered in `h3_continuity/weights/manifest.json`:

| Recipe | Output weight | Kind | Storage | ComfyUI loader | Runtime consumers |
| --- | --- | --- | --- | --- | --- |
| `configs/training/seam_continuity_lora.yaml` | `h3_seam_continuity_lora_v1.safetensors` | `dit_lora` | Bundled (`2.53 MB`) | `LoraLoaderModelOnly` | `H3C_ContinuationModel`, `H3C_ClipLoraRouter`, `H3C_LearnedContinuity` |
| `configs/training/antiburn_universal_lora.yaml` | `h3_antiburn_universal_v1.safetensors` | `dit_lora` | External (`> 5 MB` budget, `unpublished`) | `LoraLoaderModelOnly` | `H3C_ContinuationModel`, `H3C_ClipLoraRouter` |
| `configs/training/vae_roundtrip_calibrator.yaml` | `h3_vae_roundtrip_calibrator_v1.safetensors` | `vae_calibrator` | Bundled (`0.075 MB`) | `learned_continuity` | `H3C_Timeline`, `H3C_LearnedContinuity` (encode-time only) |
| `configs/training/seam_transition_adapter.yaml` | `h3_seam_transition_adapter_v1.safetensors` | `seam_adapter` | Bundled (`0.024 MB`) | `learned_continuity` | `H3C_ContinuityProtection`, `H3C_SeamLatentPolish` |

- **`seam_continuity_lora.yaml`**: Rank-4 MiniMax H3 DiT continuation seam-continuity LoRA targeting mid-late attention blocks (`20, 24, 28, 32, 36, 40, 44, 47`, `qkv_proj` and `out_proj`).
- **`antiburn_universal_lora.yaml`**: Rank-8 universal anti-burn continuation LoRA targeting lighting and contrast blocks (`26, 29, 31, 32, 33, 36, 38, 40, 42, 44, 47`, `qkv_proj` and `out_proj`) to suppress cumulative exposure burn, saturation creep, and high-frequency ringing.
- **`vae_roundtrip_calibrator.yaml`**: Two-stage Video VAE latent calibrator (`PhasePhotometricProjector` + `H3LatentRoundtripCalibrator`) trained on multi-hop `EncoderFCN3D` + `ViT3DDecoder` rollouts. Calibration runs strictly at encode time via `H3C_Timeline` and `H3C_LearnedContinuity`; `H3C_ContextAVDecode` and `H3C_ExportContinuousLatent` remain listed in `manifest.json` only as compatibility-only non-consumers whose retained `vae_calibrator_strength` inputs are ignored with a warning.
- **`seam_transition_adapter.yaml`**: Low-rank phase-aware latent seam transition smoother (`H3SeamTransitionAdapter`) operating strictly on post-carry tokens `[ctx_tok : ctx_tok + 6]` with `carryErr == 0.0`.

## Unified training CLI (`python -m tools.training`)

`tools/training/cli.py` exposes five commands:

| Command | Purpose |
| --- | --- |
| `extract` | Extract a compact, read-only `.pt` dataset bundle from `h3c-dataset-v1` exports or raw `output/h3_sequences/` (CPU-only). |
| `train` | Train a continuity LoRA, VAE calibrator, or seam adapter from a YAML recipe (or inspect the resolved runtime plan with `--dry-run`). |
| `evaluate` | Evaluate a trained `.safetensors` artifact for CPU invariants, held-out dataset metrics, and optional rendered sequence benchmarks with threshold gates. |
| `package` | Validate a trained `.safetensors` artifact and its evaluation/training provenance, then update `h3_continuity/weights/manifest.json`. |
| `verify-manifest` | Verify SHA-256 hashes, recipe metadata, external storage status, and the 5 MB bundled git budget in `h3_continuity/weights/manifest.json`. |

### Exporting a dataset from Studio

Before running `extract`, you can curate and export an `h3c-dataset-v1` bundle directly from Studio via **Project settings → Project & Checkpoints → Advanced & maintenance → Export dataset** (see [Export dataset](../output/full-video-and-projects.md#export-dataset)):

- Enable **Continuation clips only** when you want to filter the export to continuation takes.
- Leave **Include parent clips for continuation pairs (even if filtered out)** (`include_lineage_parents`, checked by default) enabled so Studio automatically retains parent clips needed to form valid continuation training pairs even when filters such as minimum rating, tags, or **Continuation clips only** would otherwise exclude them.

### End-to-end workflow

1. **Extract a dataset bundle (CPU-only, read-only):**

    ```bash
    python -m tools.training extract \
      --sequences-root /path/to/ComfyUI/output/h3_sequences \
      --config configs/training/seam_continuity_lora.yaml \
      --output .tmp/h3_dataset.pt
    ```

    `--sequences-root` (alias `--dataset`) accepts a Studio `h3c-dataset-v1` export bundle, a parent directory of bundles, or a raw `ComfyUI/output/h3_sequences` folder.

2. **Inspect the resolved runtime plan:**

    ```bash
    python -m tools.training train \
      --config configs/training/seam_continuity_lora.yaml \
      --dry-run
    ```

    On 16 GB GPUs, `resolve_runtime_plan()` automatically selects `bf16` compute, enables FP8 CPU→GPU prefix block streaming, enables activation checkpointing, and caps spatial tiles to `12x16`.

3. **Train from a YAML recipe:**

    ```bash
    python -m tools.training train \
      --config configs/training/seam_continuity_lora.yaml \
      --dataset .tmp/h3_dataset.pt \
      --checkpoint-every 16 \
      --eval-every 16
    ```

    For `dit_lora` recipes, resume an interrupted run with `--resume latest` (or a checkpoint path under `<output_dir>/checkpoints/`). Pass `--package` to package immediately after training; post-training validation regression gating enforces built-in per-kind `GATE_PROFILES` rules (`dit_lora` checks five lower-is-better validation metrics plus `val_euler_hf_grad_ratio` bounded to `[0.85, 1.15]` around target `1.0`; `seam_adapter` checks three seam pairs plus the non-overridable `max_carry_err == 0.0` invariant; `vae_calibrator` checks dynamic `stage_a2_hop<N>_{psnr_db,ssim,delta_e76,latent_mse}_{before,after}` pairs alongside `baseline_hops`). **`--allow-regression` cannot override non-finite (`NaN`/`Inf`) metrics or `max_carry_err == 0.0`.**

4. **Evaluate the trained artifact:**

    ```bash
    # Fast CPU invariants and key-structure check
    python -m tools.training evaluate \
      --config configs/training/seam_continuity_lora.yaml \
      --artifact .tmp/training_out/seam_continuity_lora/h3_seam_continuity_lora_v1.safetensors

    # Held-out dataset evaluation
    python -m tools.training evaluate \
      --config configs/training/seam_continuity_lora.yaml \
      --artifact .tmp/training_out/seam_continuity_lora/h3_seam_continuity_lora_v1.safetensors \
      --dataset .tmp/h3_dataset.pt \
      --output .tmp/eval_report.json
    ```

    You can also benchmark a rendered multi-segment sequence against a baseline with `--sequence`, `--baseline`, and threshold or drift-slope gates: alongside core gates such as `--max-delta-e` and `--max-seam-luma-step`, both `evaluate` and `tools/smoke.py` accept all six drift-slope flags (`--max-delta-e-slope`, `--max-crackle-slope`, `--max-crush16-slope`, `--min-lightness-slope`, `--min-saturation-slope`, and `--min-texture-slope`). All nine absolute slope gate keys (also including `max_lightness_slope`, `max_saturation_slope`, and `max_texture_slope`) work via `--gate KEY=VALUE`, while `--gate` delta rules and `--regression-gate` accept `slope:<name>` or `<name>_slope` targets (formatted to 6 decimals, or 8 decimals for `crackle`). See [`tools/training/README.md`](https://github.com/KadoBOT/ComfyUI-H3-Continuity-Studio/blob/main/tools/training/README.md) for the complete flag table.

5. **Package into `h3_continuity/weights/manifest.json` and verify:**

    ```bash
    python -m tools.training package \
      --config configs/training/seam_continuity_lora.yaml \
      --artifact .tmp/training_out/seam_continuity_lora/h3_seam_continuity_lora_v1.safetensors \
      --metrics-json .tmp/eval_report.json \
      --require-metrics \
      --copy-bundled

    python -m tools.training verify-manifest
    ```

    `package` enforces fail-closed provenance and gate checks: evaluation reports and training results must pass invariants and per-kind `GATE_PROFILES` gates, contain matching `recipe`, `kind`, and `sha256` provenance fields, and have only finite metrics. Flat `--metrics-json` payloads are also gated against the target `kind` with `allow_regression=False` and `allow_after_only_pairs=True`, so finite after-only summaries pass when no `*_before` keys are present while non-finite values, `max_carry_err != 0.0`, or regressed pairs fail closed.

## Bundled 5 MB weight budget and external LoRA storage

`h3_continuity/weights/manifest.json` enforces a **5 MB (`5,242,880` bytes)** total budget (`bundled_budget_bytes`) across all `.safetensors` files tracked in git under `h3_continuity/weights/`:

- **Bundled artifacts** (`h3_seam_continuity_lora_v1.safetensors`, `h3_vae_roundtrip_calibrator_v1.safetensors`, and `h3_seam_transition_adapter_v1.safetensors`) total ~2.63 MB (`2,627,936` bytes) and ship with the repository.
- **External artifacts** (`storage: "external"`), such as Rank-8 `h3_antiburn_universal_v1.safetensors`, exceed the 5 MB bundled git budget and default to `external_status: "unpublished"` (`download_url: null`, `sha256: null`).

### Installing `h3_antiburn_universal_v1.safetensors`

1. Train locally or on Colab using `configs/training/antiburn_universal_lora.yaml`:

    ```bash
    python -m tools.training train \
      --config configs/training/antiburn_universal_lora.yaml \
      --dataset .tmp/h3_dataset.pt
    ```

2. Copy the resulting `h3_antiburn_universal_v1.safetensors` into your ComfyUI LoRAs folder:

    ```text
    ComfyUI/models/loras/h3_antiburn_universal_v1.safetensors
    ```

3. Restart or refresh Studio. `GET /h3c/loras` automatically detects external LoRAs in `ComfyUI/models/loras/` and reports `external_status: "local_installed"` (shown as **`Local · Router`** in the Clip **Continuity** tab and **Bulk Inspector → Clip LoRAs**, or **`Verified · Router`** if packaged into `manifest.json` with its SHA-256). Click any chip (`Seam LoRA`, `Anti-burn LoRA`, or `Seam adapter`) in the interactive **`Continuity weights:`** chip strip to open its detail popover—displaying storage/SHA-256 metadata, setup status, compatible nodes, **Copy source path** (for bundled weights) or **Copy path** (for external weights) and **Copy recipe** actions, and quick-add (**Add to clip** / **Add to selected clips**) for installed `dit_lora` weights. See [Continuity weight status badges in Studio](long-chains.md#continuity-weight-status-badges-in-studio).

## Verifying weights with `tools/smoke.py`

Before running smoke renders or CI checks, validate that all `.safetensors` weights referenced by a smoke spec match `h3_continuity/weights/manifest.json` and `configs/training/` (including symlink containment and streaming SHA-256 checks via `h3_continuity/weights_manifest.py`). In addition to explicit `.safetensors` strings, `--check-weights` resolves **implicit bundled continuity weights** activated by node strength or config across `graph`, `graph_patches`, `$select:` selectors, and merged `scene` and `arm` `timeline` or `settings`:

```bash
# Metadata-only check on a fresh checkout without local external LoRA files
python tools/smoke.py \
  --check-weights \
  --allow-unpublished-external \
  --spec examples/prefixstream_scenes/smoke/s1_antiburn03.json

# Filter weight validation to specific arm(s)
python tools/smoke.py \
  --check-weights \
  --allow-unpublished-external \
  --arm baseline \
  --spec examples/prefixstream_scenes/smoke/s1_phase2.json

# Strictly verify local external LoRAs in ComfyUI/models/loras/
python tools/smoke.py \
  --check-weights \
  --external-dir /path/to/ComfyUI/models/loras \
  --spec examples/prefixstream_scenes/smoke/s1_antiburn03.json
```

| Flag | Behavior |
| --- | --- |
| `--check-weights` | Validate explicit `.safetensors` references and implicit bundled continuity weights (activated via node strength or `graph`, `graph_patches`, `$select:` selectors, and merged `scene`/`arm` `timeline` or `settings`) against `h3_continuity/weights/manifest.json` and `configs/training/`, print the JSON report, and exit without rendering. |
| `--external-dir <path>` | Local directory containing external `.safetensors` weight files (for example `ComfyUI/models/loras`) to verify on disk. |
| `--allow-unpublished-external` | Allow `external_status: "unpublished"` artifacts without local files on disk (useful for metadata-only CI checks). |
| `--arm <name>` | Repeatable flag that restricts weight validation (and smoke rendering) to the named arm(s) in the spec. |

## Related pages

- [Long continuing chains](long-chains.md) — `H3C_LearnedContinuity`, `H3C_SeamLatentPolish`, and [Studio weight status badges](long-chains.md#continuity-weight-status-badges-in-studio).
- [The Studio tour](../getting-started/studio-tour.md) — where weight status badges appear across Project settings, the Clip **Continuity** tab, and Bulk Inspector.
- [Nodes reference](../reference/nodes.md#h3-learned-continuity-colab-weights) — inputs and outputs for `H3C_LearnedContinuity` and `H3C_SeamLatentPolish`.
- [`tools/training/README.md`](https://github.com/KadoBOT/ComfyUI-H3-Continuity-Studio/blob/main/tools/training/README.md) — complete CLI flag tables and fail-closed provenance gate reference.
