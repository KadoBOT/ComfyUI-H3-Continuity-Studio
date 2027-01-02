# Native PyTorch MiniMax H3 Continuity Training Suite

Reproducible, config-driven training, evaluation, and weight packaging suite for MiniMax H3 continuation LoRAs and latent calibrators. Works on both **local CUDA GPUs** (16 GB+ with automatic FP8 prefix block streaming and activation checkpointing) and **Google Colab runtimes** through one declarative YAML schema in `configs/training/`.

For user-facing walkthroughs and Studio weight status badges, see [Training and continuity weights](../../guide/continuity/training-and-weights.md) and [Long continuing chains](../../guide/continuity/long-chains.md#continuity-weight-status-badges-in-studio).

## Installation (Isolated Training Environment)

Runtime `requirements.txt` intentionally keeps only `jsonschema` and `PyYAML` so standard ComfyUI installs stay lightweight. Install training dependencies in an isolated environment:

```bash
pip install -r requirements-training.txt
```

## Declarative YAML Recipes (`configs/training/`)

Every recipe, artifact, and loader below matches `h3_continuity/weights/manifest.json`:

| Recipe | Output Weight | Kind | Storage | ComfyUI Loader | Runtime Consumers |
|---|---|---|---|---|---|
| `configs/training/seam_continuity_lora.yaml` | `h3_seam_continuity_lora_v1.safetensors` | `dit_lora` | Bundled (`2.53 MB`) | `LoraLoaderModelOnly` | `H3C_ContinuationModel`, `H3C_ClipLoraRouter`, `H3C_LearnedContinuity` |
| `configs/training/antiburn_universal_lora.yaml` | `h3_antiburn_universal_v1.safetensors` | `dit_lora` | External (`> 5 MB` budget, `unpublished`) | `LoraLoaderModelOnly` | `H3C_ContinuationModel`, `H3C_ClipLoraRouter` |
| `configs/training/vae_roundtrip_calibrator.yaml` | `h3_vae_roundtrip_calibrator_v1.safetensors` | `vae_calibrator` | Bundled (`0.075 MB`) | `learned_continuity` | `H3C_Timeline`, `H3C_LearnedContinuity` (encode-time only) |
| `configs/training/seam_transition_adapter.yaml` | `h3_seam_transition_adapter_v1.safetensors` | `seam_adapter` | Bundled (`0.024 MB`) | `learned_continuity` | `H3C_ContinuityProtection`, `H3C_SeamLatentPolish` |

> **Note:** VAE round-trip calibration runs strictly at encode time via `H3C_Timeline` and `H3C_LearnedContinuity` (the only nodes listed under `compatible_nodes` in `configs/training/vae_roundtrip_calibrator.yaml` and `h3_continuity/weights/manifest.json`). `H3C_ContextAVDecode` and `H3C_ExportContinuousLatent` retain their `vae_calibrator_strength` inputs solely for legacy workflow compatibility and ignore them with a deprecation warning.

## CLI Workflow (`python -m tools.training <command>`)

`tools/training/cli.py` dispatches five commands: `extract`, `train`, `evaluate`, `package`, and `verify-manifest`.

### 1. Extract Dataset Bundle (CPU-Only, Read-Only)

```bash
python -m tools.training extract \
  --sequences-root /path/to/ComfyUI/output/h3_sequences \
  --config configs/training/seam_continuity_lora.yaml \
  --output .tmp/h3_dataset.pt
```

Live `extract` flags (`tools/training/dataset.py`):

| Flag | Description |
|---|---|
| `--sequences-root`, `--dataset` (required) | Read-only path to an `h3c-dataset-v1` bundle, parent directory of bundles, or raw `output/h3_sequences`. |
| `--output` (required) | Destination `.pt` dataset bundle path (saved with primitive/tensor types for `weights_only=True` loading). |
| `--config` | Optional YAML recipe in `configs/training/` supplying default crop and split settings. |
| `--crop-h`, `--crop-w` | Override spatial crop height/width in latent cells (defaults `16`, `24` when unset in recipe). |
| `--max-tokens` | Override maximum temporal latent tokens per sample (default `22`). |
| `--test-fraction` | Override held-out test split fraction (default `0.25`). |
| `--split-seed` | Override deterministic train/test split seed (default `42`). |
| `--max-per-sequence` | Cap extracted samples per sequence (default `16`). |

> **Studio dataset export:** To curate and export an `h3c-dataset-v1` bundle directly from Studio (**Project settings → Advanced & maintenance → Export dataset**), including **Continuation clips only** and the checked-by-default **Include parent clips for continuation pairs (even if filtered out)** (`include_lineage_parents`) toggle, see [Exporting a dataset from Studio](../../guide/continuity/training-and-weights.md#exporting-a-dataset-from-studio) and [Export dataset](../../guide/output/full-video-and-projects.md#export-dataset).

> **`h3c-dataset-v1` manifest containment:** When loading an `h3c-dataset-v1` bundle, `manifest_file` in `dataset.json` (default `manifest.jsonl`) must be a relative path resolving strictly inside the bundle root directory. Absolute paths, drive or anchor prefixes, `..` traversal, and escaping symlinks are rejected with `ValueError`. See [File paths, security, and limits](../../guide/reference/security-and-limits.md#dataset-bundle-manifest-containment).

### 2. Inspect Resolved Runtime Plan & Train (Local CUDA or Colab)

```bash
# Inspect resolved runtime plan without training
python -m tools.training train \
  --config configs/training/seam_continuity_lora.yaml \
  --dry-run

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

# Train and package with automatic validation regression gating
python -m tools.training train \
  --config configs/training/seam_continuity_lora.yaml \
  --dataset .tmp/h3_dataset.pt \
  --package
```

On 16 GB GPUs (e.g., Tesla T4 or RTX 4060 Ti / 4080), `resolve_runtime_plan()` automatically selects `bf16` compute, enables FP8 CPU→GPU prefix block streaming (`18` GPU-resident suffix blocks), enables activation checkpointing, and caps spatial tiles to `12x16`.

Live `train` flags (`tools/training/train.py`):

| Flag | Description |
|---|---|
| `--config` (required) | Path to YAML recipe in `configs/training/`. |
| `--dataset` | Path to an `h3c-dataset-v1` bundle, parent directory of bundles, `.pt` bundle, or raw sequences (required unless `--dry-run`). |
| `--output-dir` | Override `runtime.output_dir`. |
| `--hf-cache` | Override `runtime.hf_cache_dir`. |
| `--target` | Override `runtime.target` (`auto`, `local`, `colab`). |
| `--precision` | Override `runtime.precision` (`auto`, `bf16`, `fp16`, `fp32`). |
| `--calibrator-path` | Optional path to a custom VAE calibrator `.safetensors` bundle. |
| `--vram-budget-gb` | Override `runtime.vram_budget_gb`. |
| `--block-streaming` / `--no-block-streaming` | Override `runtime.block_streaming`. |
| `--checkpoint-every` | Save resumable `dit_lora` checkpoint every `N` steps (`0` disables; overrides `training.checkpoint_every`). |
| `--eval-every` | Run `dit_lora` validation snapshot every `N` steps (`0` disables mid-loop eval; overrides `evaluation.eval_every`). |
| `--resume` | Resume `dit_lora` training from `'latest'` or an explicit checkpoint path under `<output_dir>/checkpoints/`. |
| `--allow-regression` | Allow packaging when post-training validation metrics regress relative to baseline. **Cannot override non-finite (`NaN`/`Inf`) metrics or non-overridable invariants (`max_carry_err == 0.0`).** |
| `--dry-run` | Resolve config and runtime plan as JSON without training. |
| `--package` | Package output artifact into `h3_continuity/weights/manifest.json` after training. |

Training writes `<output_dir>/<recipe>_results.json` containing `recipe`, `artifact`, `sha256`, `dataset`, `runtime_plan`, `hardware`, `metrics`, `checkpoints`, `selected_best_step`, and `regression_gate`. `evaluate_regression_gate()` applies the per-kind `GATE_PROFILES` rules (`tools/training/gates.py`) described under [Per-Kind Regression Gate Profiles](#per-kind-regression-gate-profiles-toolstraininggatespy) and blocks packaging if any tracked metric regresses, if no metric improves, if any value is non-finite (`NaN`/`Inf`), or if a non-overridable invariant (`max_carry_err == 0.0`) fails; `--allow-regression` only overrides finite metric regressions.

### 3. Evaluate Trained Artifacts

```bash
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
```

Live `evaluate` flags (`tools/training/evaluate.py` and `h3_continuity/benchmark_gates.py`):

| Group | Flags |
|---|---|
| Core | `--config` (required), `--artifact` (required), `--output` (optional JSON report path). |
| Held-out dataset evaluation | `--dataset`, `--hf-cache`, `--target` (`auto\|local\|colab`), `--precision` (`auto\|bf16\|fp16\|fp32`), `--vram-budget-gb`, `--block-streaming` / `--no-block-streaming`, `--dit-checkpoint`, `--vae-checkpoint`, `--allow-regression` / `--no-allow-regression` (non-finite metrics cannot be overridden). |
| Sequence temporal benchmark | `--sequence` (saved sequence folder with `manifest.json`), `--baseline` (baseline sequence folder, requires `--sequence`), `--every` (frame stride, default `8`), `--plugin` (repeatable: `ssim`, `lpips`, `face_similarity`, `all`). |
| Threshold & regression gates | `--max-delta-e`, `--max-mean-delta-e`, `--max-crackle`, `--max-crush16`, `--max-seam-luma-step`, `--max-overlap-mad`, `--max-boundary-frame-mae`, `--max-chroma-step`, `--max-wb-shift`, `--max-audio-rms-step-db`, `--max-audio-sample-jump`, `--max-audio-overlap-lag-ms`, `--min-audio-overlap-correlation`, `--max-phase-mean-delta`, `--max-phase-spread-delta`, `--max-motion-speed-ratio`, `--min-motion-speed-ratio`, `--max-post-guide-resets`, `--max-post-seam-jump-ratio`, `--max-localized-pops`, `--max-localized-pop-ratio`, `--min-ssim`, `--max-lpips`, `--min-face-similarity`, `--max-delta-e-slope`, `--max-crackle-slope`, `--max-crush16-slope`, `--min-lightness-slope`, `--min-saturation-slope`, `--min-texture-slope`, `--gate KEY=VALUE` (repeatable), `--regression-gate KEY=VALUE` (repeatable), `--allow-missing-metrics`. |

**Drift-slope gates (`h3_continuity/benchmark_gates.py` & `h3_continuity/benchmark.py`):**

- The same shared gate CLI flags (including all six `--*-slope` flags above) are registered on both `tools/training/evaluate.py` and `tools/smoke.py`.
- All nine absolute slope gate keys can be passed via `--gate KEY=VALUE` (in addition to the six dedicated CLI flags): `max_delta_e_slope`, `max_crackle_slope`, `max_crush16_slope`, `min_lightness_slope`, `min_saturation_slope`, `min_texture_slope`, `max_lightness_slope`, `max_saturation_slope`, and `max_texture_slope`.
- For `--gate` delta rules (`max_delta:<target>=VALUE`, `min_delta:<target>=VALUE`) and `--regression-gate <target>=VALUE`, reference drift slopes as `slope:<name>` or `<name>_slope`, where `<name>` is `delta_e76`, `lightness`, `texture`, `crackle`, `saturation`, or `crush16` (for example `--regression-gate slope:delta_e76=0.05` or `--regression-gate lightness_slope=0.02`).
- Gate failure messages and Markdown tables format drift slopes to **6 decimals** (**8 decimals** for `crackle`), compared to 4 decimals for standard summary metrics.

### 4. Package and Verify Manifest

```bash
# Package into h3_continuity/weights/manifest.json directly from an evaluation report
python -m tools.training package \
  --config configs/training/seam_continuity_lora.yaml \
  --artifact .tmp/training_out/seam_continuity_lora/h3_seam_continuity_lora_v1.safetensors \
  --metrics-json .tmp/eval_report.json \
  --require-metrics \
  --copy-bundled

# Verify manifest hashes, recipes, and 5 MB bundled budget
python -m tools.training verify-manifest

# Strictly verify manifest including external weights in ComfyUI/models/loras/
python -m tools.training verify-manifest \
  --external-dir /path/to/ComfyUI/models/loras \
  --strict-external
```

Live `package` / `verify-manifest` flags (`tools/training/package.py`):

| Flag | Description |
|---|---|
| `--verify` | Verify manifest hashes, recipes, and size budget (automatically prepended by `python -m tools.training verify-manifest`). |
| `--config` | YAML recipe path in `configs/training/` for packaging an artifact. |
| `--artifact` | Path to trained `.safetensors` file to package. |
| `--metrics-json` | Optional JSON file containing flat metrics, a `train` results JSON, a dataset evaluation summary, or a full `evaluate` report with `manifest_metrics`. |
| `--manifest` | Path to `manifest.json` (defaults to `h3_continuity/weights/manifest.json`). |
| `--weights-dir` | Optional directory for bundled weight files (defaults to the directory containing `--manifest`). |
| `--copy-bundled` | Copy bundled artifacts into the `--manifest` directory (or `--weights-dir` when specified). |
| `--require-metrics`, `--strict-metrics` | Fail with a non-zero exit code if the resolved metrics object is empty. |
| `--external-dir` | Optional local directory containing external weight files to verify during `--verify` / `verify-manifest`. |
| `--strict-external` | Fail manifest verification if any external artifact is still `unpublished`. |
| `--download-url` | Optional download URL for external artifacts. |
| `--external-status` | Publication status for external artifacts (`published` requires `--download-url`; `unpublished` for local/unreleased). |

#### Per-Kind Regression Gate Profiles (`tools/training/gates.py`)

`GATE_PROFILES` enforces built-in fail-closed regression rules by artifact `kind` across `train.py`, `evaluate.py`, and `package.py`:

| Profile `kind` | Tracked `*_before` / `*_after` Pair Rules | Invariants & Dynamic Rules |
|---|---|---|
| `dit_lora` | Lower-is-better: `val_post_seam_x0_mse`, `val_cross_seam_velocity_l1`, `val_rf_velocity_mse`, `val_euler_x0_mse`, `val_euler_cross_seam_velocity_l1`. Bounded ratio: `val_euler_hf_grad_ratio` (`direction="bounded_ratio"`, target `1.0`, allowed band `[0.85, 1.15]`; regresses when outside `[0.85, 1.15]` and farther from `1.0` than baseline). | All present pairs must be finite, non-regressing, and have at least one strict improvement. |
| `seam_adapter` | `perturbed_seam_psnr_db` (higher-is-better), `real_pairs_seam_pop_ratio` (lower-is-better), `real_pairs_luma_step_u8` (lower-is-better). Each allows both `_before` and `_after` to be `null` (`allow_both_none=True`). | **Non-overridable** `InvariantRule`: `max_carry_err == 0.0` (`min_value=0.0`, `max_value=0.0`, `non_overridable=True`). Violating `max_carry_err == 0.0` cannot be bypassed with `--allow-regression`. |
| `vae_calibrator` | Dynamic per-hop pairs matching `stage_a2_hop<N>_{psnr_db,ssim,delta_e76,latent_mse}_{before,after}` (`psnr_db` and `ssim` higher-is-better; `delta_e76` and `latent_mse` lower-is-better). | Emitted by `tools/training/evaluate.py` alongside `details_out["baseline_hops"]` (and `details_out["hops"]`) for multi-hop round-trip rollouts. |

#### Fail-Closed Provenance Checks (`tools/training/package.py`)

When packaging with `--metrics-json` (or `train --package`), `package.py` fails closed on invalid or mismatched provenance:

- **Evaluation reports** must have `passed: true`, `invariants_passed: true`, and (when `sequence_benchmark` is present) `sequence_benchmark.gates.passed: true`. Ambiguous payloads that mix evaluation keys with `metrics` without `manifest_metrics` are rejected.
- **Provenance matching:** Evaluation reports, training results, and dataset evaluation summaries must include `recipe` and `sha256` (plus `kind` when required or present) matching the target YAML recipe and the `.safetensors` artifact SHA-256 on disk. Missing or mismatched provenance raises `ValueError`.
- **Regression & non-finite metric gates:** `package.py` passes `kind` into `evaluate_regression_gate()` (`tools/training/gates.py`). Any `regression_gate` object must have passed (or recorded a valid override for finite regressions only); non-finite (`NaN`/`Inf`) metric values and non-overridable invariants (`max_carry_err == 0.0`) are unconditionally rejected across `manifest_metrics`, training `metrics`, and `dataset_evaluation.summary`.
- **Flat `--metrics-json` payloads:** Raw flat metric dicts are rejected if they include stray envelope/provenance keys (`recipe`, `sha256`, `kind`, `dataset`, `summary`, `metrics`, `regression_gate`, `evaluation_config`), and are still gated with `evaluate_regression_gate(..., kind=expected_kind, allow_regression=False, allow_after_only_pairs=True)`—meaning finite `*_after`-only summaries are accepted when no `*_before` keys are present, while any non-finite value, violated invariant (`max_carry_err != 0.0`), incomplete mixed pair, or regressed before/after pair fails closed.

### 5. Smoke Spec Weight Verification (`tools/smoke.py`)

```bash
# Metadata-only check on fresh checkouts without local external LoRA files
python tools/smoke.py \
  --check-weights \
  --allow-unpublished-external \
  --spec examples/prefixstream_scenes/smoke/s1_antiburn03.json

# Filter verification to specific arm(s)
python tools/smoke.py \
  --check-weights \
  --allow-unpublished-external \
  --arm baseline \
  --spec examples/prefixstream_scenes/smoke/s1_phase2.json

# Strictly verify local external weights against manifest metadata
python tools/smoke.py \
  --check-weights \
  --external-dir /path/to/ComfyUI/models/loras \
  --spec examples/prefixstream_scenes/smoke/s1_antiburn03.json
```

Weight-verification flags in `tools/smoke.py` (delegating to `h3_continuity/weights_manifest.py` with symlink containment and streaming SHA-256 verification):

- `--spec <path>` (required): Smoke spec JSON file.
- `--check-weights`: Validate both explicit `.safetensors` references and **implicit bundled continuity weights** against `h3_continuity/weights/manifest.json` and `configs/training/`, print JSON output, and exit. `extract_typed_weight_references()` calls `h3_continuity.continuity_resolution.resolve_node_bundled_weights()` across `graph` nodes, `graph_patches`, `$select:` selectors, and merged `scene` and `arm` `timeline` / `settings` so bundled continuity weights activated implicitly by node strength or config (without an explicit `.safetensors` filename in the spec) are resolved and verified before rendering.
- `--external-dir <path>`: Optional local directory containing external `.safetensors` weights to verify.
- `--allow-unpublished-external`: Allow `unpublished` external weights without local files (for metadata-only CI checks).
- `--arm <name>` (repeatable): Restrict weight validation and rendering to the specified arm(s).

## Storage Policy for Bundled vs. External Weights

- All bundled `.safetensors` files tracked in git under `h3_continuity/weights/` MUST stay under **5 MB total** (`5,242,880` bytes), enforced by `tools/training/package.py` and CPU unit tests.
- Larger custom LoRAs (such as Rank-8+ `h3_antiburn_universal_v1.safetensors`) use `artifact.storage: external` in their YAML recipe and `manifest.json` (`external_status: unpublished` by default). Place trained or downloaded `.safetensors` files into `ComfyUI/models/loras/` for `LoraLoaderModelOnly`, `H3C_ContinuationModel`, and `H3C_ClipLoraRouter`. Studio's `GET /h3c/loras` endpoint detects them automatically and surfaces `local_installed` (`Local · Router`) or `Verified · Router` badges.
