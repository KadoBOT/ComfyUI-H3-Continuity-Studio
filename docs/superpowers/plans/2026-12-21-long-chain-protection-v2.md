# Long-Chain Anti-Degradation v2 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Upgrade `H3C_ContinuityProtection` in-place with Veda-compatible DiT Feature Guard (`LP1`), edge-preserving `flat_mask` + dual-scale `3×3 & 5×5` soft-knee HF clamping + zero-VAE `8×8` RGB framing matcher (`LP2`), 3D linear RGB photometric subspace mode (`LP3`), opt-in zero-VAE in-loop tapered Flow-Matching `tail_noise_aug` (`LP4`), controlled GPU A/B validation on 4 fixtures (`LP5`), and locked defaults + MCP/docs/bundled-workflow parity (`LP6`).

**Architecture:** All sampling-side mechanics live inside `h3_continuity/protection.py` (with pass-through key exclusions in `h3_continuity/disk_cache.py`), keeping zero new ComfyUI nodes, zero Timeline JSON churn, and exact positional `widgets_values` backward compatibility by appending `feature_guard` and `tail_noise_aug` after `attention_blocks`. Every hook uses ComfyUI's native `patches_replace["dit"][("double_block", i)]`, `sampler_post_cfg_function`, `WrappersMP.DIFFUSION_MODEL`, and `WrappersMP.OUTER_SAMPLE` on cloned `ModelPatcher`s so Veda Sparse Attention stays 100% compatible and `carryErr = 0.0` is strictly preserved.

**Tech Stack:** Python 3.12 (ComfyUI embedded Python), PyTorch (`torch`, `torch.nn.functional`), ComfyUI core (`comfy.ldm.minimax.model`, `comfy.latent_formats`, `comfy.patcher_extension`), Node test runner (`node tests/run.mjs`), `uv` (`mcp_adapter` tests & MkDocs `--strict`).

**Spec:** `docs/superpowers/specs/2026-12-21-long-chain-protection-v2-design.md`

---

## Global Constraints

- **Positional widget lock:** `H3C_ContinuityProtection.define_schema()` MUST keep the first 8 inputs in exact order `['model', 'latent', 'segment', 'enabled', 'strength', 'mode', 'attention_balance', 'attention_blocks']`, appending `'feature_guard'` (#9) and `'tail_noise_aug'` (#10) after `'attention_blocks'`.
- **Conservative initial defaults (`LP1`–`LP5`):** `enabled=True`, `strength=0.70`, `mode='full'`, `attention_balance=1.0`, `attention_blocks='31-33, 36-44, 47'`, `feature_guard=0.0`, `tail_noise_aug=0.0`. Defaults change ONLY in Task 6 (`LP6`) based on Task 5 (`LP5`) GPU evidence.
- **Veda & carry safety:** Zero extra SDPA calls, zero Veda `attn.forward` / `optimized_attention_override` collisions, bit-exact `carryErr = 0.0` on normal output, `denoised_output`, and callback previews, and zero mutation of base `ModelPatcher` (`model_options`, `wrappers`, `patches_replace`), input `latent`, or input `segment`.
- **Manifest honesty:** Keep `METHOD = 'h3c-continuity-protection-v1'`. Record `feature_guard` / `feature_guard_blocks` in `receipt.descriptor` ONLY when `receipt.feature_guard_calls > 0` (else `0.0` / `None`), and `tail_noise_aug` ONLY when `receipt.tail_noise_calls > 0` (else `0.0`); never raise if a compiled DiT or synthetic guider bypasses those hooks.
- **Adapter & test isolation:** Never import ComfyUI, `torch`, `folder_paths`, or `av` inside `mcp_adapter/`. Never run GPU inference without acquiring a `/gpu` turn on isolated ComfyUI (`8189`), leaving shared `8188` and original sequence manifests untouched.
- **Test runner environment (Windows):**
  `COMFY_ROOT=C:\Users\ricar\ComfyUI\ComfyUI_windows_portable\ComfyUI`
  `PYTHON=C:\Users\ricar\ComfyUI\ComfyUI_windows_portable\python_embeded\python.exe`

---

## Review Focus

1. **CFG batch=2 (`cfg_batch=True`) & `bfloat16` parity across `LP3` and `LP4`:** Cond and uncond calls at the same `sigma_v` must receive the identical cached prefix noise realization in `x[0].dtype`, and `mode='photometric'` on `bfloat16` latents must preserve dtype and keep the 21 orthogonal channels unchanged (`< 1e-3` in bf16, `< 1e-5` in fp32). *(Pinned in Task 3 & Task 4.)*
2. **Tiny/edge tensor geometries (`4×4` spatial, `span=1` single-token prefix, odd/padded `lat_h`/`lat_w`):** `5×5` HF pass skips cleanly when `min(H, W) < 5`; DiT Feature Guard uses `layout.signature` padded dims and handles `span == 1` (`taper = [0.5]`) and `hp < 2` safely; `tail_noise_aug_schedule(1, ...)` returns `[min(tail_noise_aug, 0.45)]`. *(Pinned in Task 1, Task 2, Task 4.)*
3. **Dual-pinned chunk patches (`ending_video` present):** DiT Feature Guard (`LP1`) and `tail_noise_aug` (`LP4`) strictly touch `[:ctx_tok]` and leave `ending_video` (`[-end_tok:]`) untouched; `mode='photometric'` fades via `end_ramp` near frozen endings; `_restored` preserves both prefix and ending bit-identically. *(Pinned in Task 1, Task 3, Task 4.)*
4. **Reroll / mid-sampling failure / base-model immutability:** Repeated `sample()` calls reset `feature_guard_calls`, `tail_noise_calls`, `active_seed`, and `noise_cache`; a raised exception resets them in `finally` and leaves `receipt.complete == False`; `patch_model` leaves `base.model_options` completely untouched. *(Pinned in Task 1 & Task 4.)*
5. **Hook-bypassed synthetic guiders & pass-through disk cache:** Synthetic `CpuGuider` runs that do not dispatch `patches_replace["dit"]` or `WrappersMP.DIFFUSION_MODEL` succeed and truthfully record `feature_guard=0.0, feature_guard_blocks=None, tail_noise_aug=0.0`; disabled/fresh/cut/bridge/replacement/layer pass-throughs keep cache hits when `feature_guard` or `tail_noise_aug` vary. *(Pinned in Task 1 & Task 4.)*

---

## File Structure

| File | Action | Responsibility |
|---|---|---|
| `h3_continuity/protection.py` | Modify | Core `LP1`–`LP4` implementation: `_FeatureGuardBlockPatch` + `_damp_context_tokens_hf`, `PhaseStats`, `_H3_LATENT_RGB_FACTORS`/`_BIAS`/`_PINV`, `_flat_mask_from_smooth`, dual-scale `_soft_knee_hf_damp`, `8×8` RGB framing matcher in `load_anchor_clip`, `_compute_rgb_photometric_stats` + `_apply_rgb_photometric_anchor`, `tail_noise_aug_schedule` + `_apply_tail_noise_aug` + `WrappersMP.DIFFUSION_MODEL`, updated `ProtectionReceipt` / `patch_model` / `H3C_ContinuityProtection` schema. |
| `h3_continuity/disk_cache.py` | Modify | Extend `H3C_ContinuityProtection` pass-through exclusion tuple (`lines 219-220`) with `'feature_guard'` and `'tail_noise_aug'`. |
| `tests/python/test_protection_v2.py` | Create | Dedicated CPU test suite for `LP1` (real tiny `MiniMaxH3Model` DiT Feature Guard), `LP2` (RGB parity, `flat_mask`, `5×5`, `8×8` framing matcher), `LP3` (21-dim subspace orthogonality, `p95`, post-Step-5 `y_p15` at `-0.50`, `[0.22, 0.42]` scene gate), and `LP4` (real `MiniMaxH3Model.forward` `DIFFUSION_MODEL` wrapper, real seed, CFG batch, `carryErr=0.0`). Discovered automatically by `test_protection_*.py`. |
| `tests/python/test_protection_save.py` | Modify | Update `test_node_schema_and_inventory_are_complete` (`lines 106-120`) for exact 10-input schema + `MODES` + descriptor fields. |
| `tests/python/test_disk_cache.py` | Modify | Extend `ProtectionCacheTest` (`lines 289-340`) to assert pass-through cache hits ignore `feature_guard` and `tail_noise_aug` while protected runs stay uncacheable. |
| `docs/research/2026-12-21-long-chain-protection-v2-results.md` | Create | Recorded `LP5` GPU A/B ablation tables, per-clip metrics, and promotion/pruning verdicts across Fixtures A–D. |
| `examples/*.json` & `tests/python/test_visual_memory_fixes.py` | Modify (conditional in `LP6`) | Sync bundled workflows' `widgets_values` / `widgets_values_named` and `BundledWorkflowProtectionTest` if `LP6` promotes `mode` or `feature_guard` defaults. |
| `docs/MCP.md`, `guide/continuity/long-chains.md`, `guide/reference/nodes.md`, `guide/output/first-pass-cache.md`, `skills/h3-continuity-joins/SKILL.md`, `THIRD_PARTY_NOTICES.md` | Modify (`LP6`) | Full documentation, end-user skill, and MIT attribution parity. |

---

### Task 1 (`LP1`): Veda-Compatible DiT Feature Guard

**Files:**
- Modify: `h3_continuity/protection.py:13-30, 526-659, 767-907`
- Create: `tests/python/test_protection_v2.py`

**Interfaces:**
- Consumes: `comfy.ldm.minimax.model.MiniMaxH3Model` (`patches_replace["dit"][("double_block", i)]`), `ProtectionReceipt`, `patch_model`.
- Produces:
  - Constants: `FEATURE_GUARD_BLOCKS = (26, 29, 32, 35, 38, 41, 44, 47)`, `FEATURE_GUARD_RATE = 0.045`, `FEATURE_GUARD_MIN_RETAIN = 0.85`, `FEATURE_GUARD_SEAM_TAPER = 0.65`, `DEFAULT_FEATURE_GUARD = 0.0`.
  - `_damp_context_tokens_hf(h: torch.Tensor, layout, prefix_steps: int, strength: float) -> tuple[torch.Tensor, bool]` (returns `(h_out, applied)`).
  - `_FeatureGuardBlockPatch` (marker `_h3c_feature_guard = True`, stores `block_index`, `prefix_steps`, `strength`, `receipt`, `previous`).
  - `ProtectionReceipt.feature_guard_calls: int` (reset to `0` per `sample()`).
  - `patch_model(..., feature_guard=DEFAULT_FEATURE_GUARD, feature_guard_blocks=FEATURE_GUARD_BLOCKS)` + validation (`finite`, `0.0 <= feature_guard <= 1.0`).
  - `receipt.descriptor` keys: `'feature_guard'` (`float` if `feature_guard_calls > 0` else `0.0`), `'feature_guard_blocks'` (`list[int] | None` if `feature_guard_calls > 0` else `None`).

- [ ] **Step 1: Write failing `LP1` tests in `tests/python/test_protection_v2.py`**

Add `FeatureGuardTest(unittest.TestCase)` covering:
1. `test_damp_context_tokens_hf_damps_prefix_only_with_exact_mean_and_taper`:
   - Build synthetic 2D `h` matching a `PackedLayout` (`text=4, latent_t=6, lat_h=8, lat_w=8, audio_t=4`, `prefix_steps=3`, `hp=wp=4`, `frame_tokens=16`).
   - Inject checkerboard spatial HF across all 6 video frames; run `_damp_context_tokens_hf(h, layout, prefix_steps=3, strength=0.8)`.
   - Assert `applied is True`; prefix HF RMS drops strictly more on slot `0` than slot `2` (`taper 1.0 -> 0.35`); spatial mean per `(slot, hidden_dim)` on slots `0..2` is preserved (`atol=1e-5`); text, audio, and generated video slots `3..5` (including any ending slot `5`) are bit-identical (`torch.equal`).
   - Also test `prefix_steps=1` (`span == 1` uses `0.5` taper) and degenerate `lat_h=2` (`hp=1 < 2` -> `(h, False)` no-op).
2. `test_real_tiny_model_double_block_chains_unwraps_and_isolates_base`:
   - Build `tiny_model()` (`num_layers=3`) from `tests.python.test_protection_attention`, wrap into `ModelPatcher` with `MiniMaxH3`, attach a third-party `double_block` spy on block `1` AND a stale `_FeatureGuardBlockPatch` on block `1`.
   - Call `patch_model(..., feature_guard=0.60, feature_guard_blocks=(1, 2, 47))` (block `47` out-of-range filtered out).
   - Assert base `model.model_options` has zero feature-guard patches; cloned `m` patches only blocks `(1, 2)` and unwraps the stale duplicate while keeping the third-party spy as `.previous`.
   - Run real `tiny_model().forward(...)` with `receipt.schedule = [1.0, 0.0]` and `transformer_options` copied from `m.model_options['transformer_options']`; assert `receipt.feature_guard_calls == 2`, third-party spy fired once on block `1`, output differs from unpatched forward, and when `receipt.schedule = None` feature guard is a strict no-op (`feature_guard_calls == 0`).
3. `test_feature_guard_validation_cut_memory_skip_and_truthful_bypass_receipt`:
   - Reject `feature_guard = -0.1`, `1.5`, `float('nan')` with `ValueError`.
   - On `cut_memory` (`originals is None`), assert `patch_model(..., feature_guard=0.55)` attaches zero `double_block` patches and records `feature_guard=0.0, feature_guard_blocks=None`.
   - On synthetic `CpuGuider` (where `_run_blocks` never executes), assert `run(model, prepared)` succeeds with `carryErr = 0.0` AND truthfully records `receipt.descriptor['feature_guard'] == 0.0`, `receipt.descriptor['feature_guard_blocks'] is None`; on reroll after a failure, `feature_guard_calls` resets cleanly.

- [ ] **Step 2: Run test to verify it fails**

Run:
```powershell
$env:COMFY_ROOT="C:\Users\ricar\ComfyUI\ComfyUI_windows_portable\ComfyUI"
& "C:\Users\ricar\ComfyUI\ComfyUI_windows_portable\python_embeded\python.exe" -m unittest tests.python.test_protection_v2.FeatureGuardTest -v
```
Expected: FAIL (`AttributeError: module 'h3_continuity.protection' has no attribute '_damp_context_tokens_hf'`).

- [ ] **Step 3: Implement `LP1` DiT Feature Guard in `h3_continuity/protection.py`**

Implement constants (`FEATURE_GUARD_BLOCKS`, `FEATURE_GUARD_RATE`, `FEATURE_GUARD_MIN_RETAIN`, `FEATURE_GUARD_SEAM_TAPER`, `DEFAULT_FEATURE_GUARD`), `_damp_context_tokens_hf`, `_FeatureGuardBlockPatch`, `ProtectionReceipt.feature_guard_calls`, and `patch_model` registration/filtering/chaining/unwrapping/validation/descriptor recording per Spec §4.2 & §5.1.
- Copy `h` only if `h.requires_grad`; otherwise update `h[s0:s1].copy_(...)` in-place under `torch.no_grad()`.
- Keep exact spatial mean via `delta = fine * (hf_retain - 1.0); updated = ctx + delta - delta.mean(dim=(2, 3), keepdim=True)`.
- Do not change `H3C_ContinuityProtection.define_schema()` yet (added atomically in Task 4 after all 4 mechanisms exist, OR wire `feature_guard` into `patch_model` now so Task 4 appends both schema inputs cleanly together). *Decision: keep `H3C_ContinuityProtection.define_schema()` untouched until Task 4 so `test_protection_save.py` stays green through Tasks 1–3, then update schema + `disk_cache.py` + `test_protection_save.py` together in Task 4.*

- [ ] **Step 4: Run `LP1` and all existing protection tests to verify PASS**

Run:
```powershell
$env:COMFY_ROOT="C:\Users\ricar\ComfyUI\ComfyUI_windows_portable\ComfyUI"
& "C:\Users\ricar\ComfyUI\ComfyUI_windows_portable\python_embeded\python.exe" -m unittest discover -s tests/python -t . -p "test_protection_*.py" -v
```
Expected: All `FeatureGuardTest` and all pre-existing `test_protection_*.py` tests PASS.

- [ ] **Step 5: Commit `LP1`**

```bash
git add h3_continuity/protection.py tests/python/test_protection_v2.py
git commit -m "feat(protection): add Veda-compatible DiT Feature Guard (LP1)"
```

---

### Task 2 (`LP2`): Edge-Preserving `flat_mask`, Dual-Scale `3×3 & 5×5` Soft-Knee HF, and `8×8` RGB Framing Matcher

**Files:**
- Modify: `h3_continuity/protection.py:13-30, 265-286, 344-499, 814-818`
- Modify: `tests/python/test_protection_v2.py`

**Interfaces:**
- Consumes: `comfy.latent_formats.MiniMaxH3Video` (verified in test), `store.load_video_window`, `timing`.
- Produces:
  - Constants: `_H3_LATENT_RGB_FACTORS` (`[24, 3]`), `_H3_LATENT_RGB_BIAS` (`[3]`), `_H3_RGB_RIDGE_PINV` (`[3, 24]`, $\lambda = 0.015$), `HF3_OVERSHOOT_RATIO = 1.00`, `HF3_SOFT_KNEE_HEADROOM = 0.06`, `HF5_OVERSHOOT_RATIO = 1.02`, `HF5_SOFT_KNEE_HEADROOM = 0.08`, `FRAMING_TAIL_TIEBREAK = 0.02`.
  - `PhaseStats(NamedTuple)`: `(mean, std, hf3_rms, hf5_rms, rgb_p95, y_p15)` — preserves positional indexing `stats[phase][0]` and adds named fields consumed by Task 3 (`LP3`).
  - `_split_hf(z, kernel_size=3)` (backward-compatible default `3`).
  - `_flat_mask_from_smooth(smooth)` (`0.25 + 0.75 * exp(-1.0 * (grad / g_med - 1.25).clamp_min(0.0))`).
  - `_soft_knee_hf_damp(x, anc_hf, flat_mask, *, kernel_size, overshoot_ratio, knee_headroom)`.
  - `_framing_signature_rgb8(video_lat) -> torch.Tensor` (`[T, 192]`).
  - Upgraded `load_anchor_clip(segment, descriptor=None) -> tuple[torch.Tensor, int]` with `8×8` RGB framing-matched 12-token window selection (and `anchor_offset` recorded in `receipt.descriptor`).

- [ ] **Step 1: Write failing `LP2` tests in `tests/python/test_protection_v2.py`**

Add `DualScaleFlatMaskAndFramingMatcherTest(unittest.TestCase)` covering:
1. `test_rgb_projection_constants_match_comfy_minimax_h3_video`:
   - Compare `protection._H3_LATENT_RGB_FACTORS` and `protection._H3_LATENT_RGB_BIAS` against `comfy.latent_formats.MiniMaxH3Video().latent_rgb_factors` / `.latent_rgb_factors_bias` (`atol=1e-6`), and verify `protection._H3_RGB_RIDGE_PINV` shape is `(3, 24)`.
2. `test_flat_mask_protects_sharp_edges_and_preserves_exact_spatial_mean`:
   - Build a `16×16` scene (`[1, 24, 6, 16, 16]`) with a crisp vertical step edge at col `8` and flat surfaces on cols `0..5` and `11..15`.
   - Add checkerboard HF burn to both flat and edge regions on `gen`; run `_stabilize_video(gen, stats, abs_offset=0, strength=1.0, match_mean=False)`.
   - Assert flat-region HF reduction is `> 2.0×` stronger than edge-region HF reduction; per-frame spatial mean error `< 1e-5`; quiet input stays identical (`atol=1e-5`).
3. `test_dual_scale_5x5_damps_midscale_blotches_and_skips_tiny_4x4`:
   - Build a `16×16` anchor (smooth) and `gen` with `4×4` block-checkerboard mid-scale blotches (high `5×5` energy, lower `3×3` ratio); verify `stats[0].hf5_rms is not None` and `_stabilize_video` reduces `5×5` HF RMS significantly with exact mean preservation (`atol=1e-5`).
   - Verify on `4×4` tiny tensors (`[1, 24, 6, 4, 4]`), `stats[0].hf5_rms is None` and `_stabilize_video` completes cleanly without error.
4. `test_framing_matcher_selects_matching_root_window_and_falls_back_cleanly`:
   - Save a 27-token root video (`[1, 24, 27, 8, 8]`) where tokens `0..11` have a bright-left/dark-right RGB pattern and tokens `15..26` have a dark-left/bright-right RGB pattern.
   - Case A (`same_shot=True`, `carried_video[:, :, -1:]` matches tokens `0..11`): `load_anchor_clip` selects `off == 0` (`anc.shape[2] == 12`).
   - Case B (`same_shot=True`, `carried_video[:, :, -1:]` matches tokens `15..26`): `load_anchor_clip` selects exit tail `off == 15`.
   - Case C (`same_shot=True`, degenerate all-zero `carried_video` or stationary uniform root): falls back deterministically to exit tail `off == 15`.
   - Case D (`same_shot=False`, `cut_memory`): loads full played root `off == 0`, `anc.shape[2] == 27`.

- [ ] **Step 2: Run test to verify it fails**

Run:
```powershell
$env:COMFY_ROOT="C:\Users\ricar\ComfyUI\ComfyUI_windows_portable\ComfyUI"
& "C:\Users\ricar\ComfyUI\ComfyUI_windows_portable\python_embeded\python.exe" -m unittest tests.python.test_protection_v2.DualScaleFlatMaskAndFramingMatcherTest -v
```
Expected: FAIL (`AttributeError: module 'h3_continuity.protection' has no attribute '_H3_LATENT_RGB_FACTORS'`).

- [ ] **Step 3: Implement `LP2` in `h3_continuity/protection.py`**

Implement per Spec §5.2:
- Add `_H3_LATENT_RGB_FACTORS`, `_H3_LATENT_RGB_BIAS`, `_H3_RGB_RIDGE_PINV`, `PhaseStats(NamedTuple)`, `_compute_rgb_photometric_stats` (stubbed/complete for `PhaseStats` fields `rgb_p95`, `y_p15`), `_split_hf(z, kernel_size=3)`, `_flat_mask_from_smooth`, `_soft_knee_hf_damp`, and `_framing_signature_rgb8`.
- Update `_tensor_stats` / `_stats_on_device` to return `PhaseStats`, `_stabilize_video` to use `flat_mask` + dual-scale `3×3` & `5×5` soft-knee damping, `load_anchor_clip` to select the best 5-token-aligned/exit-tail 12-token window via `8×8` RGB similarity (`+0.02` exit-tail tie-break, degeneracy fallback `< 1e-3` std), and record `anchor_offset=int(anchor_offset)` in `receipt.descriptor`.

- [ ] **Step 4: Run `LP2` and all `test_protection_*.py` tests (specifically confirming `test_protection_sampling.py:345` passes unchanged!)**

Run:
```powershell
$env:COMFY_ROOT="C:\Users\ricar\ComfyUI\ComfyUI_windows_portable\ComfyUI"
& "C:\Users\ricar\ComfyUI\ComfyUI_windows_portable\python_embeded\python.exe" -m unittest discover -s tests/python -t . -p "test_protection_*.py" -v
```
Expected: ALL tests PASS including `test_split_final_step_schedule_and_phase1_motion_headroom` (`< 0.5x` checkerboard unchanged) and `test_load_anchor_clip_uses_exit_tail_only_for_same_shot_continuations`.

- [ ] **Step 5: Commit `LP2`**

```bash
git add h3_continuity/protection.py tests/python/test_protection_v2.py
git commit -m "feat(protection): add flat_mask dual-scale soft-knee HF and 8x8 RGB framing matcher (LP2)"
```

---

### Task 3 (`LP3`): 3D Linear RGB Photometric Subspace Mode (`mode='photometric'`)

**Files:**
- Modify: `h3_continuity/protection.py:29, 422-499, 581-765`
- Modify: `tests/python/test_protection_v2.py`
- Modify: `tests/python/test_protection_save.py:114-116`

**Interfaces:**
- Consumes: `_H3_LATENT_RGB_FACTORS`, `_H3_LATENT_RGB_BIAS`, `_H3_RGB_RIDGE_PINV`, `PhaseStats` (`.rgb_p95`, `.y_p15`) from Task 2.
- Produces:
  - `MODES = ('full', 'photometric', 'contrast_only')`.
  - Constants: `PHOTO_RIDGE_LAMBDA = 0.015`, `PHOTO_MAX_RGB_STEP = 0.12`, `PHOTO_GATE_FULL = 0.22`, `PHOTO_GATE_ZERO = 0.42`, `PHOTO_MIN_RGB_STD = 0.10`, `PHOTO_SHADOW_ALPHA = 0.35`, `PHOTO_SHADOW_MARGIN = 0.04`, `PHOTO_SHADOW_MAX_DY = 0.06`, `PHOTO_SHADOW_Y_MID = -0.50`, `PHOTO_SHADOW_MIN_GATE = 0.25`.
  - `_compute_rgb_photometric_stats(z) -> tuple[torch.Tensor | None, torch.Tensor | None, float]`.
  - `_apply_rgb_photometric_anchor(x_sub, root_p95, root_y_p15, alpha, *, ramp_sub=None, shadow_alpha=PHOTO_SHADOW_ALPHA) -> torch.Tensor`.
  - `_stabilize_video(..., photometric: bool = False)` and `patch_model(..., mode='photometric')` wiring (including `same_shot`, post-cut `tail_stats`, `cut_memory`, `end_ramp`, and `cond_video_latents` visual-memory refs).

- [ ] **Step 1: Write failing `LP3` tests in `tests/python/test_protection_v2.py`**

Add `PhotometricSubspaceTest(unittest.TestCase)` covering:
1. `test_photometric_anchor_leaves_21_orthogonal_channels_strictly_untouched`:
   - Compute orthonormal basis `U_perp` (`[24, 21]`) for $\ker(A^T)$ via `torch.linalg.svd(_H3_LATENT_RGB_FACTORS, full_matrices=True)`.
   - Construct darkened + shadow-crushed `[1, 24, 4, 8, 8]` latent (triggering BOTH Step 5 `p95` lift AND Step 6 `y_p15` shadow floor).
   - Run `_apply_rgb_photometric_anchor(...)` in float32 AND verify `((out - x).permute(0,2,3,4,1) @ U_perp).abs().max() < 1e-5`! Also verify `bfloat16` through `_stabilize_video(..., photometric=True)` preserves `bfloat16` dtype and keeps orthogonal delta `< 1e-2`.
2. `test_p95_highlight_lift_post_step5_shadow_floor_and_no_double_lift`:
   - Case A (uniform darkening by `-0.12` in RGB): Step 5 lifts `p95` toward root, AND because `post_y_p15` is recomputed *after* Step 5, Step 6 does NOT double-lift shadows (verify identical result with `root_y_p15=None` vs `root_y_p15=root_y15`).
   - Case B (true shadow crush — highlights match root `p95`, but dark pixels `y < -0.50` sink by `0.20` below root `y_p15`): Step 6 lifts dark pixels (`y < -0.50`) while leaving midtones/highlights (`y >= -0.50`) strictly untouched (`atol=1e-6`).
   - Case C (brighter clip than root, e.g. dark-to-bright pan): one-sided shadow floor never pulls shadows downward.
3. `test_scene_cut_gate_and_flat_frame_bypass`:
   - `||d_rgb|| = 0.15` (`<= 0.22`) -> full effect (`gate = 1.0`).
   - `||d_rgb|| = 0.32` (midpoint of `[0.22, 0.42]`) -> half-strength shift (`gate = 0.5`).
   - `||d_rgb|| = 0.50` (`>= 0.42`) -> strict no-op (`torch.equal(out, x)`).
   - Flat degenerate tensor (`rgb_std < 0.10`) -> strict no-op (`torch.equal(out, x)`).
4. `test_photometric_mode_end_to_end_continuation_post_cut_cut_memory_and_ending_fade`:
   - Verify `patch_model(..., mode='photometric')` completes on: (a) `same_shot=True` continuation with `ending_video` (fades via `end_ramp`, `carryErr=0.0`, ending bit-exact), (b) `same_shot=False` post-cut continuation (anchors photometric target to `tail_stats`, not distant root), (c) `cut_memory` (`originals is None`), and (d) `cond_video_latents` visual-memory refs while leaving keyframes/images/user refs untouched.

- [ ] **Step 2: Run test to verify it fails**

Run:
```powershell
$env:COMFY_ROOT="C:\Users\ricar\ComfyUI\ComfyUI_windows_portable\ComfyUI"
& "C:\Users\ricar\ComfyUI\ComfyUI_windows_portable\python_embeded\python.exe" -m unittest tests.python.test_protection_v2.PhotometricSubspaceTest -v
```
Expected: FAIL (`AttributeError: module 'h3_continuity.protection' has no attribute '_apply_rgb_photometric_anchor'`).

- [ ] **Step 3: Implement `LP3` in `h3_continuity/protection.py`**

Implement per Spec §5.3:
- Add `PHOTO_*` constants (`PHOTO_SHADOW_Y_MID = -0.50`) and update `MODES = ('full', 'photometric', 'contrast_only')`.
- Implement `_apply_rgb_photometric_anchor` with Step 5 `p95` ridge-pinv shift + post-Step-5 `y_map`/`post_y_p15` recomputation + Step 6 one-sided `y < -0.50` shadow floor (`denom = max(0.50, PHOTO_SHADOW_Y_MID - post_y_p15)`).
- Wire `photometric: bool = False` in `_stabilize_video` (skipping 24ch mean shift when `photometric=True`, applying `_apply_rgb_photometric_anchor` per phase with `alpha = mean_w`, `ramp_sub = detail_ramp`, `shadow_alpha = PHOTO_SHADOW_ALPHA * min(1.0, mean_w)`, using `tail_stats` target when `tail_stats is not None and not same_shot`, else `stats`).
- Wire `mode == 'photometric'` in `patch_model` (`_stabilize_packed` and `cond_video_latents` visual-memory ref stabilization).

- [ ] **Step 4: Run `LP3` and all `test_protection_*.py` tests**

Run:
```powershell
$env:COMFY_ROOT="C:\Users\ricar\ComfyUI\ComfyUI_windows_portable\ComfyUI"
& "C:\Users\ricar\ComfyUI\ComfyUI_windows_portable\python_embeded\python.exe" -m unittest discover -s tests/python -t . -p "test_protection_*.py" -v
```
Expected: ALL tests PASS (Note: update `test_protection_save.py:116` `MODES` assertion in this task if it checks `list(mode_in.options) == ['full', 'contrast_only']` — yes! Update `test_protection_save.py:116` to `['full', 'photometric', 'contrast_only']` right here so the full suite stays green!).

- [ ] **Step 5: Commit `LP3`**

```bash
git add h3_continuity/protection.py tests/python/test_protection_v2.py tests/python/test_protection_save.py
git commit -m "feat(protection): add 3D linear RGB photometric subspace mode (LP3)"
```

---

### Task 4 (`LP4` + Schema & Cache Wiring): In-Loop Tapered Flow-Matching `tail_noise_aug`, Node Schema, and `disk_cache` Parity

**Files:**
- Modify: `h3_continuity/protection.py:13-30, 526-907`
- Modify: `h3_continuity/disk_cache.py:218-221`
- Modify: `tests/python/test_protection_v2.py`
- Modify: `tests/python/test_protection_save.py:106-120`
- Modify: `tests/python/test_disk_cache.py:289-344`

**Interfaces:**
- Consumes: `pe.WrappersMP.DIFFUSION_MODEL`, `comfy.ldm.minimax.model.MiniMaxH3Model.forward`, `ProtectionReceipt`, `patch_model` from Tasks 1–3.
- Produces:
  - Constants: `MAX_TAIL_NOISE_AUG = 0.30`, `TAIL_NOISE_STEP_CAP = 0.45`, `TAIL_NOISE_OLDEST_MULT = 1.80`, `TAIL_NOISE_SEAM_MULT = 0.20`, `DEFAULT_TAIL_NOISE_AUG = 0.0`.
  - `tail_noise_aug_schedule(p_steps: int, tail_noise_aug: float, *, device=None, dtype=torch.float32) -> torch.Tensor`.
  - `_apply_tail_noise_aug(video_x, denoise_mask, clean_prefix, prefix_steps, sigma_v, tail_noise_aug, seed, noise_cache) -> tuple[torch.Tensor, torch.Tensor, bool]`.
  - `ProtectionReceipt.tail_noise_calls: int` (reset per `sample()`).
  - Final 10-input `H3C_ContinuityProtection.define_schema()` & `execute(..., feature_guard=DEFAULT_FEATURE_GUARD, tail_noise_aug=DEFAULT_TAIL_NOISE_AUG)` + `info` summary notes.
  - `disk_cache.py` exclusion tuple: `('segment', 'strength', 'mode', 'attention_balance', 'attention_blocks', 'feature_guard', 'tail_noise_aug')`.

- [ ] **Step 1: Write failing `LP4`, schema, and disk-cache tests**

1. In `tests/python/test_protection_v2.py`, add `TailNoiseAugTest(unittest.TestCase)`:
   - `test_tail_noise_aug_schedule_taper_mean_cap_and_single_step`:
     - Verify `p_steps=12, tail_noise_aug=0.08` monotonically decreases from `0.08 * 1.80` to `0.08 * 0.20` with mean `0.08` (`atol=1e-5`); verify `tail_noise_aug=0.30` caps oldest step at `0.45`; verify `p_steps=1` returns `[0.08]`.
   - `test_diffusion_model_wrapper_honest_mask_real_seed_cfg_reuse_and_zero_carry_err`:
     - Drive `patch_model(..., tail_noise_aug=0.10)` through `sample()` (via `CpuGuider` whose `custom_predict` invokes real `tiny_model().forward(...)` with `m.model_options['transformer_options']` and a spy around `tiny_model._forward` capturing `(video_x, denoise_mask)`), testing real `seed=42` vs `seed=99` end-to-end without poking closures.
     - Verify inside `_forward`: prefix `video_x[:, :, :ctx_tok]` equals `(1 - eff_sigma_t) * clean + eff_sigma_t * eps` in `video_x.dtype`, `denoise_mask[:, :, :ctx_tok]` equals `eff_sigma_t / sigma_v` (honest `1 - eff_sigma_t` timestep), generated & frozen ending slots and `audio_denoise_mask` are untouched.
     - Verify outer `tiny_model().forward` returns **exact zero velocity** on `:ctx_tok` (because outer `denoise_mask[:, :, :ctx_tok] == 0`), and `receipt.tail_noise_calls > 0`.
     - Verify real sampler seed determinism: two CFG calls (`cond`/`uncond`) at the same `(seed=42, sigma_v)` receive **identical** prefix noise; consecutive steps (`sigma_v` changes) receive **independent** noise; a second run with `seed=99` receives **different** prefix noise; and `bfloat16` inputs preserve `bfloat16` dtype.
   - `test_tail_noise_validation_cut_memory_skip_ending_and_failure_cleanup`:
     - Reject `tail_noise_aug = -0.01`, `0.35`, `float('nan')` with `ValueError`.
     - On `cut_memory` (`originals is None`), assert zero `DIFFUSION_MODEL` wrappers attached and `tail_noise_aug == 0.0` in descriptor.
     - Verify `base.model_options` / `base.wrappers` remain completely unmutated; mid-sampling exception leaves `receipt.complete == False`, resets `tail_noise_calls == 0` on reroll, and normal + denoised outputs preserve `originals` and `ending_video` bit-identically (`carryErr = 0.0`).
2. In `tests/python/test_protection_save.py:106-120`:
   - Assert exact 10 input IDs `['model', 'latent', 'segment', 'enabled', 'strength', 'mode', 'attention_balance', 'attention_blocks', 'feature_guard', 'tail_noise_aug']`, defaults (`0.0`, `0.0`), and `H3C_ContinuityProtection.execute(..., feature_guard=0.55, tail_noise_aug=0.06)` appends `Feature guard` and `Tail noise aug` notes to `info`.
3. In `tests/python/test_disk_cache.py:289-344`:
   - Pass `feature_guard` and `tail_noise_aug` in `ProtectionCacheTest.graph(...)` and assert changing them on disabled / fresh / bridge / replacement / layer runs still produces **1 save + 1 load cache hit**, while protected runs remain uncacheable.

- [ ] **Step 2: Run tests to verify they fail**

Run:
```powershell
$env:COMFY_ROOT="C:\Users\ricar\ComfyUI\ComfyUI_windows_portable\ComfyUI"
& "C:\Users\ricar\ComfyUI\ComfyUI_windows_portable\python_embeded\python.exe" -m unittest tests.python.test_protection_v2.TailNoiseAugTest tests.python.test_protection_save.ProtectionSaveTest.test_node_schema_and_inventory_are_complete tests.python.test_disk_cache.ProtectionCacheTest.test_disabled_or_fresh_keeps_the_existing_sampling_cache -v
```
Expected: FAIL (missing `tail_noise_aug_schedule`, 8 inputs instead of 10, cache miss on `feature_guard`/`tail_noise_aug`).

- [ ] **Step 3: Implement `LP4`, 10-input schema, and `disk_cache.py` pass-through exclusion**

1. In `h3_continuity/protection.py`:
   - Implement `tail_noise_aug_schedule`, `_apply_tail_noise_aug`, `ProtectionReceipt.tail_noise_calls`, `active_seed` + `noise_cache` handoff in `sample()`, `WrappersMP.DIFFUSION_MODEL` registration via `pe.add_wrapper_with_key(pe.WrappersMP.DIFFUSION_MODEL, METHOD, diffusion_wrapper, m.model_options, is_model_options=True)`, validation (`0.0 <= tail_noise_aug <= MAX_TAIL_NOISE_AUG`), truthful `receipt.descriptor['tail_noise_aug']` (recorded only if `receipt.tail_noise_calls > 0`), and append `feature_guard` + `tail_noise_aug` inputs to `H3C_ContinuityProtection.define_schema()` and `execute()` + `info` string.
2. In `h3_continuity/disk_cache.py:219-220`:
   - Update pass-through exclusion tuple to `('segment', 'strength', 'mode', 'attention_balance', 'attention_blocks', 'feature_guard', 'tail_noise_aug')`.

- [ ] **Step 4: Run all protection, disk cache, and full JS+Python tests**

Run:
```powershell
$env:COMFY_ROOT="C:\Users\ricar\ComfyUI\ComfyUI_windows_portable\ComfyUI"
& "C:\Users\ricar\ComfyUI\ComfyUI_windows_portable\python_embeded\python.exe" -m unittest discover -s tests/python -t . -p "test_protection_*.py" -v
& "C:\Users\ricar\ComfyUI\ComfyUI_windows_portable\python_embeded\python.exe" -m unittest tests.python.test_disk_cache -v
```
Expected: ALL protection and disk-cache tests PASS.

- [ ] **Step 5: Commit `LP4`**

```bash
git add h3_continuity/protection.py h3_continuity/disk_cache.py tests/python/test_protection_v2.py tests/python/test_protection_save.py tests/python/test_disk_cache.py
git commit -m "feat(protection): add in-loop tapered tail_noise_aug, 10-input schema, and disk_cache parity (LP4)"
```

---

### Task 5 (`LP5`): Controlled Isolated-Host (`8189`) GPU A/B Verification

**Files:**
- Create: `.tmp/lp5/` *(ignored scratch scripts, manifests, rendered clips, and contact sheets — never committed)*
- Create: `docs/research/2026-12-21-long-chain-protection-v2-results.md`

**Interfaces:**
- Consumes: Implemented `LP1`–`LP4` code in `h3_continuity/protection.py`, existing measurement functions in `h3_continuity/check_frames.py` (`lab_mean`, `texture`, `crackle_score`) and `h3_continuity/seam_checks.py` (`video_join`), existing read-only fixture copies from `generation_64933481474b4b2abef0f94d0afaff08` and `generation_2701108ee2f34004be88fe6fbf18f6e9`, and the `/gpu` turn skill (`C:\Users\ricar\.agents\skills\gpu\SKILL.md`).
- Produces: Canonical evidence report `docs/research/2026-12-21-long-chain-protection-v2-results.md` containing exact measured tables across Fixtures A–D and explicit promotion/pruning verdicts for Task 6 (`LP6`).

- [ ] **Step 1: Acquire `/gpu` turn and launch isolated ComfyUI test host (`8189`)**

- Read `C:\Users\ricar\.agents\skills\gpu\SKILL.md`, check that shared ComfyUI (`8188`) is idle (never restart or mutate `8188`), acquire a GPU queue ticket, and launch an isolated ComfyUI instance on port `8189` serving this branch's workspace.
- Verify original sequence manifests (`generation_64933481474b4b2abef0f94d0afaff08`, `generation_2701108ee2f34004be88fe6fbf18f6e9`) SHA-256 hashes before starting, and run every arm in an independent `.tmp/lp5/<arm>` output copy.

- [ ] **Step 2: Run single-variable GPU ablations on Fixtures A, B, C, and D**

Keep prompts, seeds, visual memory, resolution, checkpoint, LoRA, sampler, and Veda settings bit-identical across arms within each fixture:
1. **Fixture A** (`generation_64933481474b4b2abef0f94d0afaff08`, Clips 1–5, Veda + Ref2VA INT8 + 8-step Turbo):
   - Arm A0: `mode='full', strength=0.70, feature_guard=0.0, tail_noise_aug=0.0` (`LP2` baseline vs DP5 published table)
   - Arm A1: `mode='full', strength=0.70, feature_guard=0.55, tail_noise_aug=0.0` (`+LP1`)
   - Arm A2: `mode='photometric', strength=0.70, feature_guard=0.55, tail_noise_aug=0.0` (`LP3 + LP1`)
   - Arm A3: best of (A1, A2) + `tail_noise_aug=0.06` (`+LP4`)
2. **Fixture B** (`generation_64933481474b4b2abef0f94d0afaff08`, Clip 11 `ctx=0` cut rescue & Box 9 `new_scene=True, memory='off'` pass-through):
   - Compare `mode='full'` vs `mode='photometric'` on Clip 11; verify Box 9 passes through untouched (`prot=no`, cache hit preserved).
3. **Fixture C** (`generation_2701108ee2f34004be88fe6fbf18f6e9`, Clip 2, native dense `10Eros` dark-to-bright wall pan):
   - Compare `mode='full'` vs `mode='photometric'` vs `mode='contrast_only'` (`strength=0.70`).
4. **Fixture D** (independent copy of `generation_2701108ee2f34004be88fe6fbf18f6e9` `orbit_01`–`orbit_12`, 11 sequential `same_shot=True` 39f-carry hops at `1152×640`, `memory='scene'`, under Fixture A's Veda + Ref2VA INT8 + 8-step Turbo stack):
   - Compare DP5-equivalent (`full, fg=0, tna=0`) vs top Phase 28 candidate(s) across all 12 clips.

- [ ] **Step 3: Measure all required metrics and inspect contact sheets**

For every arm, compute and record: `L*, a*, b*, ΔE76`, `sat`, `crush`, `check_frames.crackle_score`, `check_frames.texture` (`2–8px`, `8–32px`, `32–128px`), optical `flow`, `seam_checks.video_join` (`boundary_frame_mae`, `boundary_luma_step`, `join_pop_ratio`), `carryErr` (must be `0.0e+00`), and step wall-clock overhead (`< 2%`). Visually inspect generated contact sheets (`read_file` on `.tmp/lp5/*.png`) — never rely on numeric metrics alone.

- [ ] **Step 4: Tear down isolated `8189` server, release GPU ticket, and write `docs/research/2026-12-21-long-chain-protection-v2-results.md`**

- Stop isolated `8189` PID, confirm `0` listeners on `8189`, confirm original manifest SHA-256 hashes unchanged, confirm `shared 8188` untouched, and finish/release the `/gpu` ticket.
- Record all tables, visual observations, and explicit promotion/pruning verdicts in `docs/research/2026-12-21-long-chain-protection-v2-results.md` following Spec §6.2 rules.

- [ ] **Step 5: Commit `LP5` results report**

```bash
git add docs/research/2026-12-21-long-chain-protection-v2-results.md
git commit -m "docs(research): record Phase 28 GPU A/B ablation results (LP5)"
```

---

### Task 6 (`LP6`): Lock Proven Defaults, MCP/Docs/Bundled-Workflow Parity, and Phase 29 Handoff

**Files:**
- Modify: `h3_continuity/protection.py` (lock `LP5`-proven defaults only if promoted)
- Modify (if defaults promoted): `examples/h3_story_studio.json`, `examples/h3_story_studio_qwen_references.json`, `examples/h3_timeline_fizgig_still.json`, `examples/h3_timeline_flf2va_cached_refmods.json`, `examples/h3c_timeline_generate_text_editing.json`, `tests/python/test_visual_memory_fixes.py`, `tests/python/test_protection_save.py`
- Modify: `docs/MCP.md`, `guide/continuity/long-chains.md`, `guide/reference/nodes.md`, `guide/output/first-pass-cache.md`, `skills/h3-continuity-joins/SKILL.md`, `THIRD_PARTY_NOTICES.md`
- Modify: `docs/roadmap-discipline/phases/2026-12-21-long-chain-protection-v2.md`, `docs/roadmap-discipline/phases/2026-12-21-continuous-latent-decode-audio.md`, `docs/roadmap-discipline/features.md`

**Interfaces:**
- Consumes: Promotion/pruning verdicts from `docs/research/2026-12-21-long-chain-protection-v2-results.md` and `.agents/skills/h3-mcp-parity/SKILL.md`.
- Produces: Locked production defaults, synchronized bundled workflows, complete MCP/docs/skills/MIT attribution parity, green full verification suites, and roadmap handoff to **Phase 29 (`CL0`)**.

- [ ] **Step 1: Apply `LP5`-proven defaults (and bundled workflow sync if promoted)**

- Update `DEFAULT_FEATURE_GUARD`, default `mode`, and/or `DEFAULT_TAIL_NOISE_AUG` in `h3_continuity/protection.py` strictly per `docs/research/2026-12-21-long-chain-protection-v2-results.md` verdicts.
- If `mode` or `feature_guard` default changed:
  - Update all 5 bundled `examples/*.json` workflows (preserving indices `0..4`, syncing `mode` at index `2` if promoted, appending indices `5–6` `[feature_guard, tail_noise_aug]` and updating `widgets_values_named`).
  - Extend `BundledWorkflowProtectionTest` (`tests/python/test_visual_memory_fixes.py`) to assert all 5 workflows match the locked `H3C_ContinuityProtection` defaults.
  - Sync expected defaults in `tests/python/test_protection_save.py`.

- [ ] **Step 2: Sync docs, MCP reference, shipped end-user skill, and MIT attribution**

Follow `.agents/skills/h3-mcp-parity/SKILL.md`:
- `docs/MCP.md`: update `H3C_ContinuityProtection` paragraph (`mode` options including `'photometric'`, `feature_guard`, `tail_noise_aug`, locked defaults).
- `guide/continuity/long-chains.md`: document DiT Feature Guard, `flat_mask` + dual-scale `3×3 & 5×5` soft-knee HF, `8×8` RGB framing matcher, `mode='photometric'`, `tail_noise_aug`, and summarized `LP5` verified results (linking via repo URL if outside `guide/` so strict MkDocs passes!).
- `guide/reference/nodes.md`: update `H3 Continuity Protection` inputs/modes/defaults.
- `guide/output/first-pass-cache.md`: note `feature_guard` and `tail_noise_aug` ignored on pass-through cache keys.
- `skills/h3-continuity-joins/SKILL.md`: update `H3C_ContinuityProtection` guidance concisely.
- `THIRD_PARTY_NOTICES.md`: credit `knoic/ComfyUI-MiniMaxH3-PrefixStream` v2.5.0 (MIT) for DiT Feature Guard, `flat_mask` + dual-scale HF + `8×8` RGB framing matcher, 3D linear RGB photometric subspace, and tapered Flow-Matching `tail_noise_aug`.
- Confirm `h3_continuity/agent_api/coverage.json` still maps `H3C_ContinuityProtection` 1-to-1 with `h3_continuity/extension.py` (no new nodes/routes added).

- [ ] **Step 3: Run all mandatory verification suites**

Run and confirm 0 failures, 0 warnings:
```powershell
node tests/run.mjs
uv run --project mcp_adapter python -m unittest discover -s mcp_adapter/tests -t mcp_adapter -v
uv run --with-requirements requirements-docs.txt python -m mkdocs build --strict --site-dir .tmp/site
git diff --check
```
Expected: All JS + Python host tests pass; all `mcp_adapter` bidirectional parity/doc tests pass; strict MkDocs exits 0; `git diff --check` is empty.

- [ ] **Step 4: Commit `LP6` and hand off roadmap focus to Phase 29 (`CL0`)**

- Commit code/docs/workflow changes:
  ```bash
  git add h3_continuity/ examples/ tests/ docs/MCP.md guide/ skills/ THIRD_PARTY_NOTICES.md
  git commit -m "feat(protection): lock Phase 28 defaults and complete MCP/docs/workflow parity (LP6)"
  ```
- Mark `LP6` `passing` in `docs/roadmap-discipline/phases/2026-12-21-long-chain-protection-v2.md`, mark `CL0` `active` in `docs/roadmap-discipline/phases/2026-12-21-continuous-latent-decode-audio.md`, update `docs/roadmap-discipline/features.md` via `roadmap.mjs checkpoint` to `Phase 29: Continuous Latent Decode & Halo Audio Continuation` (`focus: CL0`), and verify `roadmap.mjs check --strict` exits 0 with `0 error(s), 0 warning(s)`.
