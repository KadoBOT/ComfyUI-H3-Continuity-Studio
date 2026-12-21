# Long-Chain Anti-Degradation v2 (`H3 Continuity Protection` v2)

**Date:** 2026-12-21  
**Roadmap Phase:** Phase 28 (`LP0`–`LP6`) — [Phase 28 Ledger](../../roadmap-discipline/phases/2026-12-21-long-chain-protection-v2.md)  
**Research Audit:** [2026-12-21-prefixstream-audit.md](../../research/2026-12-21-prefixstream-audit.md)  
**Prior Verified Baseline:** [2026-11-25-overtime-degradation-fix.md](../../research/2026-11-25-overtime-degradation-fix.md) (`DP5`, PR #94)  
**Status:** Approved by user on 2026-12-21 ("LGTM") — implementing under `docs/superpowers/plans/2026-12-21-long-chain-protection-v2.md`

---

## 1. Intent and Observed Gaps

H3 Continuity Protection (`h3_continuity/protection.py`, DP5) already prevents severe darkening, color cast, and edge-halo burn across 5-clip Veda chains (`ΔE76 = 0.28–1.47`) and `ctx=0` visual-memory cuts (`Clip 11`, `ΔE76 = 8.31 -> 1.35`). However, extending single-scene chains to **10–12+ clips (~60s+)** and handling dynamic camera moves exposes four remaining structural weaknesses identified during our audit of `knoic/ComfyUI-MiniMaxH3-PrefixStream` v2.5.0 (MIT):

1. **Unfiltered stale prefix hidden tokens inside the DiT:** `protection.py` stabilizes denoised `x0` outputs and `cond_video_latents` visual-memory refs, but never damps accumulated spatial micro-burn carried inside the frozen prefix's DiT hidden activations across hops.
2. **Uniform 3×3 HF damping + blind exit-tail slicing:** `_stabilize_video` applies uniform 3×3 HF damping to both crisp edges (eyes, hair, text) and flat surfaces (skin, walls, sky), lacks a 5×5 mid-scale (`32–80px`) blotch clamp, and `load_anchor_clip` blindly slices the root clip's last 12 tokens even if a long shot orbits back to an earlier framing.
3. **24-channel mean coupling vs. bright camera pans:** `mode='full'` pulls all 24 latent channel means (including 21 non-RGB geometry/texture/motion channels), which fights legitimate dark-to-bright camera pans (DP2 observatory pan: `wall_luma = 70.50` in `'full'` vs `75.71` in `'contrast_only'`).
4. **No zero-VAE history noise augmentation:** The legacy pixel-space `context_noise` control costs 1 VAE decode + 2 encodes per clip, mislabels noisy prefix tokens at `t = 0.999`, and cannot be combined with `H3C_ContinuityProtection`.

**Success looks like:** Sustained visual consistency across 10–12+ clip (~60s+) Veda chains (stable `L*`/`ΔE76`, low `crackle_score` and `2–8px` / `8–32px` / `32–128px` texture ratios, crisp edges, preserved motion `flow`, and clean dark-to-bright pans) with zero extra SDPA/NFE overhead, bit-exact `carryErr = 0.0`, full backward compatibility with every existing workflow, and defaults locked strictly by controlled GPU A/B measurements (`LP5`).

---

## 2. Goals, Non-Goals, and Anti-Goals

### Goals
- **`LP1`:** Add Veda-compatible **DiT Feature Guard** via `patches_replace["dit"][("double_block", i)]` on mid-late H3 blocks (`26, 29, 32, 35, 38, 41, 44, 47`) with tapered 3×3 spatial HF damping and exact zero-mean-shift cancellation on inherited prefix hidden tokens only.
- **`LP2`:** Upgrade `_stabilize_video` with gradient-based edge-preserving `flat_mask` (`0.25` edges → `1.0` flats), dual-scale `3×3 + 5×5` C1 soft-knee HF overshoot damping (preserving exact spatial mean cancellation and `cond_video_latents` cut-memory stabilization), and upgrade `load_anchor_clip` with zero-VAE `8×8` low-frequency 3D-RGB framing-similarity window matching.
- **`LP3`:** Add **`mode = 'photometric'`** implementing **3D Linear RGB Photometric Subspace Anchoring** (`p95` highlight + one-sided `y_p15` shadow floor + automatic `[0.22, 0.42]` scene-cut gate via Tikhonov pseudoinverse, $\lambda = 0.015$) that leaves all 21 orthogonal geometry/texture/motion channels untouched.
- **`LP4`:** Add opt-in zero-VAE **In-Loop Tapered Flow-Matching `tail_noise_aug`** (default `0.0`) inside `WrappersMP.DIFFUSION_MODEL` using the real sampler `seed`, honest per-row `denoise_mask` timestep (`1 - eff_sigma_t`), and verified bit-exact outer carried prefix (`carryErr = 0.0`).
- **`LP5`:** Run single-variable isolated-host (`8189`) GPU A/B ablations on all four canonical fixtures (5-clip Veda chain, Clip 11 cut + Box 9 pass-through, DP2 wall-onset pan, and 10–12 clip ~60s Veda chain) and promote/prune defaults strictly on evidence.
- **`LP6`:** Lock `LP5`-proven defaults, maintain `disk_cache.py` pass-through compatibility, complete MCP/coverage/docs/skills/MIT attribution parity, and hand off roadmap focus to **Phase 29 (`CL0`)**.

### Non-Goals (Explicitly Out of Scope for Phase 28)
- **Phase 29 scope** (already planned in [2026-12-21-continuous-latent-decode-audio.md](../../roadmap-discipline/phases/2026-12-21-continuous-latent-decode-audio.md)): Chunked BigVGAN Halo audio decoding (`CL1`), `Native Audio Guide` (`CL2`), Streaming Scene-Aware Continuous Latent Master Export (`CL3`), Lightweight Context-Warmed Single-Clip AV Decode (`CL4`).
- **Deferred Phase 30 backlog:** Dense-only `attention_override` upgrade (`q_range`, `seam_guard=1`, clean `ref_img` target, LSE) and `Deep Sink (51f)` relative-RoPE external `cond` anchoring.
- **No Timeline JSON schema or Studio UI controls:** Protection stays a graph-level node (`H3C_ContinuityProtection`), avoiding graph cycles with `H3C_ContinuationModel` and keeping Studio settings uncluttered.
- **No PrefixStream Fixed-Shot Keystone / `_adain_lock_generated_tokens` port:** `LP1` strictly performs prefix hidden-token HF damping; cross-framing global AdaIN is intentionally excluded.

### Anti-Goals (Failure Conditions Even If Code Runs)
- Any Veda Sparse Attention incompatibility or extra SDPA/NFE cost.
- Any shift in positional `widgets_values` of existing saved workflows or bundled `examples/*.json`.
- Any mutation of the caller's base `ModelPatcher`, its `model_options`, `wrappers`, `patches_replace`, or input `latent`/`segment`.
- Any nonzero carried overlap error (`carryErr > 0.0`) in normal output, `denoised_output`, or callback previews.
- Promoting unverified defaults (`mode='photometric'`, `feature_guard > 0`, or `tail_noise_aug > 0`) without `LP5` GPU A/B proof.
- Regressing any existing protection/cache invariant (`test_protection_*.py`, `test_disk_cache.py`), especially severe checkerboard HF clamping (`< 0.5x`), `cut_memory` rescue, `new_scene` pass-through, `ProtectionReceipt` validation, or Context Windows rejection.

---

## 3. Approaches Considered

1. **Approach 1 — Minimal 2-Knob In-Place Upgrade to `H3C_ContinuityProtection` *(Selected & Approved by User)*:**
   - Keep all sampling-side upgrades inside `h3_continuity/protection.py` (no new ComfyUI nodes, no Timeline JSON/UI churn).
   - Extend `mode` to `('full', 'photometric', 'contrast_only')`.
   - Append **only 2 optional floats** after `attention_blocks`: `feature_guard` (`0.0..1.0`, step `0.05`) and `tail_noise_aug` (`0.0..0.30`, step `0.01`, default `0.0`).
   - Make `flat_mask`, dual-scale `3×3 & 5×5` soft-knee HF, and `8×8` RGB framing matching automatic under existing `strength`.
   - Hold conservative defaults (`mode='full'`, `feature_guard=0.0`, `tail_noise_aug=0.0`) during `LP1`–`LP4`; lock final defaults in `LP6` solely from `LP5` GPU evidence.
   - *Why chosen:* 100% backward-compatible with all 5 bundled `examples/*.json` and user graphs, enables clean single-variable GPU ablations in `LP5`, and keeps the node uncluttered (7 widgets total).
2. **Approach 2 — Zero New Node Widgets:**
   - Only add `'photometric'` to `mode`, derive `feature_guard` from `strength`, and move `tail_noise_aug` into Timeline JSON or omit it.
   - *Rejected:* Couples `feature_guard` to `strength` (cannot disable independently per model/checkpoint) and splits protection controls awkwardly between the ComfyUI graph and Timeline JSON/Studio UI.
3. **Approach 3 — Fork `H3C_ContinuityProtectionV2` or Expose All ~10 Low-Level Constants:**
   - *Rejected:* Violates YAGNI/ponytail, bloats node UX, and creates workflow migration churn.

---

## 4. Node Schema, Metadata, Receipt, and Disk Cache Contract

### 4.1 `H3C_ContinuityProtection` Input Order (Positional Compatibility Lock)

All 5 bundled `examples/*.json` workflows serialize `H3C_ContinuityProtection` positionally as `[enabled, strength, mode, attention_balance, attention_blocks]`. The first 8 inputs remain in their **exact existing order and defaults**; the two new optional inputs are strictly **appended at indices 8 and 9**:

| # | Input ID | Type | Default (`LP1`–`LP5`) | Range / Options | Notes |
|---:|---|---|---|---|---|
| 1 | `model` | `MODEL` | *(required)* | — | Unchanged |
| 2 | `latent` | `LATENT` | *(required)* | — | Unchanged |
| 3 | `segment` | `H3C_SEGMENT` | *(required)* | — | Unchanged |
| 4 | `enabled` | `BOOLEAN` | `True` | — | Unchanged |
| 5 | `strength` | `FLOAT` (opt) | `0.70` | `0.0..1.0`, step `0.05` | Unchanged |
| 6 | `mode` | `COMBO` (opt) | `'full'` | `['full', 'photometric', 'contrast_only']` | Adds `'photometric'` (`LP3`); `LP6` may promote default on `LP5` proof |
| 7 | `attention_balance` | `FLOAT` (opt) | `1.0` | `0.0..1000.0`, step `0.1` | Unchanged |
| 8 | `attention_blocks` | `STRING` (opt) | `'31-33, 36-44, 47'` | — | Unchanged |
| 9 | `feature_guard` | `FLOAT` (opt) | `0.0` | `0.0..1.0`, step `0.05` | `LP1` DiT prefix hidden-token HF damping (`0.0` = off; `LP6` promotes only on `LP5` proof) |
| 10 | `tail_noise_aug` | `FLOAT` (opt) | `0.0` | `0.0..0.30`, step `0.01` | `LP4` opt-in in-loop tapered Flow-Matching prefix noise aug (`0.0` = off) |

Outputs remain unchanged: `('MODEL', 'LATENT', 'H3C_SEGMENT', 'STRING')` (`model`, `latent`, `segment`, `info`).

### 4.2 Validation, Receipt, Descriptor, and Info String

- **Validation in `patch_model(...)`:**
  - `mode` not in `MODES = ('full', 'photometric', 'contrast_only')` → `ValueError`.
  - `strength` not finite or not `0.0 <= strength <= 1.0` → `ValueError`.
  - `feature_guard` not finite or not `0.0 <= feature_guard <= 1.0` → `ValueError`.
  - `tail_noise_aug` not finite or not `0.0 <= tail_noise_aug <= MAX_TAIL_NOISE_AUG` (`0.30`) → `ValueError`.
  - Existing guards unchanged: non-native H3 AV model, `context_handler` present, `h3c_protection` already set, old `context_noise=True`, bad shapes/masks/schedules, or changed source take all fail explicitly before sampling.
- **Method constant:** Keep `METHOD = 'h3c-continuity-protection-v1'` unchanged for `mixed_protection` and existing manifest tooling compatibility.
- **Runtime `ProtectionReceipt` additions** (never persisted to manifest):
  - `self.feature_guard_calls = 0`
  - `self.tail_noise_calls = 0`
  - Both reset to `0` at the start of every `sample()` invocation (reroll-safe).
- **Persisted `receipt.descriptor` additions** (recorded in `segment.timeline['degradation_protection']` only after verified completion):
  - `anchor_offset`: `int` (starting token index chosen by `load_anchor_clip`)
  - `feature_guard`: `float` (`float(feature_guard)` **only when `receipt.feature_guard_calls > 0`**, else `0.0`)
  - `feature_guard_blocks`: `list[int] | None` (sorted patched block indices **only when `receipt.feature_guard_calls > 0`**, else `None`)
  - `tail_noise_aug`: `float` (`float(tail_noise_aug)` **only when `receipt.tail_noise_calls > 0`**, else `0.0`)
- **Receipt enforcement call (truthful manifest recording, non-fatal fallback):** Unlike opt-in experimental `attention_balance` (which hard-fails on bypass because Veda ignores it), `feature_guard` may be promoted to default in `LP6` and should not crash third-party compiled DiTs or lightweight `CpuGuider` harnesses that do not dispatch `patches_replace["dit"]` / `WrappersMP.DIFFUSION_MODEL`. Therefore `sample()` does **not** raise when `feature_guard_calls == 0` or `tail_noise_calls == 0`; instead `receipt.descriptor` strictly records only what actually executed (`> 0` calls), keeping `manifest.json` truthful while real `MiniMaxH3Model` CPU/GPU tests assert `feature_guard_calls > 0` and `tail_noise_calls > 0`. *(Builder-check call; confirmable by user.)*
- **`info` output string:** Keeps existing format; appends ` Feature guard {fg:.2f} on {n} blocks.` when active and ` Tail noise aug {tna:.2f}.` when active.

### 4.3 `h3_continuity/disk_cache.py` Pass-Through Parity

- Update `GraphHasher.node` (`h3_continuity/disk_cache.py:219-220`) pass-through exclusion tuple to:
  ```python
  ('segment', 'strength', 'mode', 'attention_balance', 'attention_blocks',
   'feature_guard', 'tail_noise_aug')
  ```
- Active protected runs remain `Uncacheable('continuity protection requires a live sampling receipt')`.
- Disabled (`enabled=False`) and pass-through (`fresh`, `new_scene` + `memory='off'`, `plate_changes`, `audio_patch`, `flatten`, `bridge`, `replacement`, `layer`) runs preserve exact existing cache keys regardless of `feature_guard` or `tail_noise_aug` widget values.

---

## 5. Detailed Design by Increment

### 5.1 `LP1` — Veda-Compatible DiT Feature Guard

**Core Hook Verification:** `comfy/ldm/minimax/model.py:661–675` executes `patches_replace["dit"][("double_block", i)]` around each `DiTBlock` with:
- `args = {"img": h, "t_emb": t_emb, "mod_segments": mod_segments, "rope_freqs": rope_freqs, "layout": layout, "transformer_options": transformer_options}`
- `extra_args = {"original_block": block_wrap}`
- `Veda-on-ComfyUI/comfy_patch.py` leaves `patches_replace["dit"]` completely untouched.

**Constants:**
- `FEATURE_GUARD_BLOCKS = (26, 29, 32, 35, 38, 41, 44, 47)`
- `FEATURE_GUARD_RATE = 0.045`
- `FEATURE_GUARD_MIN_RETAIN = 0.85`
- `FEATURE_GUARD_SEAM_TAPER = 0.65` (tapers from `1.0` at oldest prefix token `0` to `0.35` at seam-adjacent prefix token `ctx_tok - 1`; `span == 1` uses `0.5`).

**Eligibility & Patch Registration (`patch_model`):**
- Only activates when `feature_guard > 0.0` AND `originals is not None` (`ctx_tok = originals.shape[2] > 0`). On `cut_memory` clips (`originals is None`), no block patches are installed (`feature_guard_blocks = None`).
- Target block list: `patch_model` accepts optional keyword `feature_guard_blocks=FEATURE_GUARD_BLOCKS` (internal/testing hook, not a ComfyUI widget). If `blocks = getattr(core.diffusion_model, 'blocks', None)` supports `len(blocks)`, filter to `tuple(sorted(b for b in feature_guard_blocks if 0 <= b < len(blocks)))`; if `blocks is None` (synthetic mock without `.blocks`), install none unless caller passed explicit non-default blocks? *(Design call: if `blocks` has `__len__`, filter `0 <= b < len(blocks)`; if `blocks is None`, treat available block count as `0` so mock `patcher()` without `.blocks` doesn't attach orphaned patches, while real `MiniMaxH3Model` and mock patchers with `.blocks` attach cleanly.)*
- For each `b_idx` in active blocks:
  1. Read existing `prev = m.model_options.get('transformer_options', {}).get('patches_replace', {}).get('dit', {}).get(('double_block', b_idx))`.
  2. Unwrap any prior `_FeatureGuardBlockPatch` (`while getattr(prev, '_h3c_feature_guard', False): prev = prev.previous`), preserving any third-party `double_block` replace patch as `prev`.
  3. Install `_FeatureGuardBlockPatch(b_idx, ctx_tok, feature_guard, receipt, previous=prev)` via `m.set_model_patch_replace(patch, 'dit', 'double_block', b_idx)`.
- Because `m = model.clone()` deep-copies `model_options` and `set_model_patch_replace` clones nested dicts, `model` (the caller's base `ModelPatcher`) is never mutated.

**Runtime Execution (`_damp_context_tokens_hf` + `_FeatureGuardBlockPatch.__call__`):**
1. Gate: skip damping (and still call `previous` / `original_block`) if `receipt.schedule is None`, `strength <= 0.0`, `topts.get('context_window') is not None`, `layout is None`, or `h` is not a 2D tensor.
2. Locate video span `(va, vb, 'video')` in `layout.segments`; read `latent_t, lat_h, lat_w = int(layout.signature[1]), int(layout.signature[2]), int(layout.signature[3])`; compute `hp = lat_h // 2`, `wp = lat_w // 2`, `frame_tokens = hp * wp`. Bail safely (no-op) if `hp < 2`, `wp < 2`, `vb - va != latent_t * frame_tokens`, `span = min(prefix_steps, latent_t) <= 0`, or `va + span * frame_tokens > h.shape[0]`.
3. Slice prefix hidden rows `s0 = va`, `s1 = va + span * frame_tokens`. Strictly never touches generated video tokens (`[s1:vb]`), frozen ending tokens, text, audio, `cond`, or `ref_img` tokens.
4. In `torch.no_grad()` and float32:
   - `ctx = h[s0:s1].float().reshape(span, hp, wp, d).permute(0, 3, 1, 2).contiguous()` (`[span, D, hp, wp]`).
   - `smooth = F.avg_pool2d(F.pad(ctx, (1, 1, 1, 1), mode='replicate'), kernel_size=3, stride=1)`.
   - `fine = ctx - smooth`.
   - `taper`: `tensor([0.5])` if `span == 1` else `1.0 - FEATURE_GUARD_SEAM_TAPER * linspace(0.0, 1.0, steps=span)`.
   - `hf_retain = (1.0 - (FEATURE_GUARD_RATE * strength) * taper).clamp(FEATURE_GUARD_MIN_RETAIN, 1.0).view(span, 1, 1, 1)`.
   - **Exact spatial mean preservation:**
     `delta = fine * (hf_retain - 1.0)`
     `updated = (ctx + delta - delta.mean(dim=(2, 3), keepdim=True)).permute(0, 2, 3, 1).reshape(span * frame_tokens, d)`
   - Write back: if `not h.requires_grad`, copy in-place `h[s0:s1].copy_(updated.to(h.dtype))`; if `h.requires_grad`, write to `h = h.clone()` and forward `dict(args, img=h)`.
   - Increment `receipt.feature_guard_calls += 1`.
5. Call `self.previous(args, extra_args)` if `self.previous is not None` else `extra_args['original_block'](args)`.

---

### 5.2 `LP2` — Edge-Preserving `flat_mask`, Dual-Scale `3×3 & 5×5` Soft-Knee HF, and `8×8` RGB Framing Matcher

#### A. Shared 24ch → 3D Linear RGB Projection Constants
Embed `_H3_LATENT_RGB_FACTORS` (`[24, 3]` float32), `_H3_LATENT_RGB_BIAS` (`[3]` float32), and Tikhonov pseudoinverse `_H3_RGB_RIDGE_PINV = torch.linalg.solve(A.T @ A + 0.015 * I_3, A.T)` (`[3, 24]` float32) in `h3_continuity/protection.py`. Exact values come from `comfy/latent_formats.py:685–711` (`MiniMaxH3Video`, `scale_factor = 1.0`), pinned by a CPU unit test verifying `allclose(..., atol=1e-6)` against `comfy.latent_formats.MiniMaxH3Video`.

#### B. `PhaseStats`, `_split_hf`, and `_flat_mask_from_smooth`
- Generalize `_split_hf(z, kernel_size=3)` with replicate padding `p = kernel_size // 2` (`default=3` preserves all existing call sites/tests).
- `_flat_mask_from_smooth(smooth)`:
  - `gx = F.pad(smooth[:, :, :, :, 1:] - smooth[:, :, :, :, :-1], (0, 1))`
  - `gy = F.pad(smooth[:, :, :, 1:, :] - smooth[:, :, :, :-1, :], (0, 0, 0, 1))`
  - `grad = torch.sqrt((gx * gx + gy * gy).mean(dim=1, keepdim=True) + 1e-8)` (`[B, 1, T, H, W]`)
  - `g_med = grad.flatten(3).median(dim=-1).values.view(b, 1, t, 1, 1).clamp_min(1e-4)`
  - `flat_mask = 0.25 + 0.75 * torch.exp(-1.0 * (grad / g_med - 1.25).clamp_min(0.0))` (`[B, 1, T, H, W]`, range `[0.25, 1.0]`).
  - *Why shifted by `1.25` (builder-check call):* PrefixStream's unshifted `exp(-0.7 * grad/g_med)` drops flat smooth lighting gradients (`grad ≈ g_med`) to `0.622`, weakening flat-wall burn suppression and breaking `test_protection_sampling.py:345`. Shifting the decay onset to `1.25 * g_med` holds exact `1.0` across flat regions and smooth lighting gradients while dropping cleanly to `0.25` on crisp structural edges (`grad >> 1.25 * g_med`).
- Replace raw 3-tuple in `_tensor_stats` / `compute_phase_stats` / `compute_carried_tail_stats` with a `NamedTuple`:
  ```python
  class PhaseStats(NamedTuple):
      mean: torch.Tensor
      std: torch.Tensor
      hf3_rms: torch.Tensor
      hf5_rms: torch.Tensor | None
      rgb_p95: torch.Tensor | None
      y_p15: torch.Tensor | None
  ```
  - Because `PhaseStats` is a `NamedTuple`, existing positional indexing (`stats[phase][0]`, `tail_stats[phase][0]`) remains 100% backward-compatible while new code uses `.hf3_rms`, `.hf5_rms`, `.rgb_p95`, `.y_p15`.
  - `_stats_on_device` converts non-`None` fields to `(device, torch.float32)` and preserves `None` fields inside `PhaseStats`.
  - Flat-weighted HF RMS:
    - `hf3_rms = sqrt(((high3 * high3) * flat_mask).sum(dim=(2, 3, 4), keepdim=True) / flat_mask.sum(dim=(2, 3, 4), keepdim=True).clamp_min(1e-6)).clamp_min(1e-5)`
    - `hf5_rms`: computed identically from `_split_hf(z, kernel_size=5)` weighted by the same `flat_mask` when `min(H, W) >= 5`; otherwise `None`.
  - Photometric fields (`rgb_p95`, `y_p15`): computed via `_compute_rgb_photometric_stats(z)` when `z.shape[1] == 24` and `z.numel() > 0`; otherwise `(None, None)`.

#### C. Dual-Scale C1 Soft-Knee HF Damping in `_stabilize_video`
Constants:
- `HF3_OVERSHOOT_RATIO = 1.00`, `HF3_SOFT_KNEE_HEADROOM = 0.06`
- `HF5_OVERSHOOT_RATIO = 1.02`, `HF5_SOFT_KNEE_HEADROOM = 0.08`

Helper `_soft_knee_hf_damp(x, anc_hf, flat_mask, *, kernel_size, overshoot_ratio, knee_headroom)`:
1. `low, high = _split_hf(x, kernel_size=kernel_size)`.
2. `w_den = flat_mask.sum(dim=(2, 3, 4), keepdim=True).clamp_min(1e-6)`.
3. `cur_hf = torch.sqrt(((high * high) * flat_mask).sum(dim=(2, 3, 4), keepdim=True) / w_den).clamp_min(1e-5)`.
4. `cap = anc_hf * overshoot_ratio`.
5. `excess = (cur_hf - cap).clamp_min(0.0)`.
6. `hcap = (cap * knee_headroom).clamp_min(1e-5)`
7. `target_hf = cap + hcap * torch.tanh(excess / hcap)` — C1 continuous at `excess = 0` (`derivative = 1.0`, gentle onset on mild `5%` overshoot -> `raw_scale ≈ 0.991`) with tight asymptotic ceiling `cap * (1 + knee_headroom)` so severe checkerboard/halo spikes (`test_protection_sampling.py:345`, `2.41x` spike) damp cleanly to **`0.445 < 0.50`** without an artificial `0.75` floor. *(Builder-check call; verified numerically on CPU.)*
8. `raw_scale = (target_hf / cur_hf).clamp(0.0, 1.0)`.
9. `spatial_scale = 1.0 - (1.0 - raw_scale) * flat_mask` (crisp edges receive `25%` of the damping applied to flat areas).
10. **Exact per-frame spatial mean cancellation:**
   `delta = high * (spatial_scale - 1.0)`
   `return x + delta - delta.mean(dim=(3, 4), keepdim=True)`

In `_stabilize_video`:
- After upper-clamped channel std (`std_aligned`), compute `low3, _ = _split_hf(std_aligned, 3)` and `flat_mask = _flat_mask_from_smooth(low3)` once.
- Apply `_soft_knee_hf_damp(..., kernel_size=3, overshoot_ratio=HF3_OVERSHOOT_RATIO, knee_headroom=HF3_SOFT_KNEE_HEADROOM)`.
- If `anc_hf5 is not None` and `min(h, w) >= 5`, apply `_soft_knee_hf_damp(..., kernel_size=5, overshoot_ratio=HF5_OVERSHOOT_RATIO, knee_headroom=HF5_SOFT_KNEE_HEADROOM)` on the result using the same `flat_mask`.
- Keep existing `detail_ramp` (`seam_ramp=2`, `end_ramp=2`), `local_mean=True`, `phase1_std_headroom=1.15`, and `cond_video_latents` visual-memory ref stabilization intact (visual-memory refs automatically gain `flat_mask` + dual-scale soft-knee clamping too).

#### D. Zero-VAE `8×8` Low-Frequency 3D-RGB Framing Matcher in `load_anchor_clip`
- `_framing_signature_rgb8(video_lat)`: projects `[1, 24, T, H, W]` (float32, CPU) to `[T, 3, H, W]` linear RGB via `_H3_LATENT_RGB_FACTORS` and `_H3_LATENT_RGB_BIAS`, applies `F.adaptive_avg_pool2d(rgb, (8, 8))` -> `[T, 192]`.
- In `load_anchor_clip(segment, descriptor=None)`:
  - When `same_shot` is `False` (`cut_memory` or post-cut continuation): load full played root `[anc_start : end_tok]` (unchanged).
  - When `same_shot` is `True`:
    - Default window is the exit tail: `tail_tokens = min(end_tok - anc_start, TAIL_ANCHOR_TOKENS)`, `tail_start = end_tok - tail_tokens`.
    - If `end_tok - anc_start <= TAIL_ANCHOR_TOKENS` or `segment.carried_video is None` or `segment.carried_video.shape[1] != 24`: load `[tail_start : end_tok]` directly (unchanged).
    - Otherwise, compute `seam_sig = _framing_signature_rgb8(segment.carried_video[:1, :, -1:])[0]` (`[192]`).
    - **Degeneracy fallback:** If `float(seam_sig.std().item()) < 1e-3` (e.g. constant/zero tensor in synthetic fixtures), load `[tail_start : end_tok]` directly.
    - Otherwise, load full played root `[anc_start : end_tok]` (one safetensors slice read) and compute per-token `8×8` RGB signatures `root_sigs` (`[L, 192]`).
    - Score every root token against `seam_sig`: `cos_i - 0.35 * mean(|seam_sig - root_sigs[i]|)`.
    - Candidate 12-token windows: all 5-token-aligned starts `rel` in `range(0, L - TAIL_ANCHOR_TOKENS + 1, 5)` plus the exit-tail start `tail_rel = L - TAIL_ANCHOR_TOKENS` (deduplicated).
    - Each window's score is the **maximum token similarity** inside `[rel : rel + TAIL_ANCHOR_TOKENS]`, with a `+0.02` tie-break bonus on `tail_rel` so stationary scenes deterministically keep the exit tail without jitter.
    - Return `(full_anc[:, :, best_rel : best_rel + TAIL_ANCHOR_TOKENS], anc_start + best_rel)`.

*Behavior check:* On DP2 Clip 2 (pan from dark opening to bright exit), `carried_video[:, :, -1:]` equals the root clip's last token (`score = 1.00 + 0.02`), so the exit tail wins automatically. On Clip 6+ when the camera returns to Clip 1's opening framing, the opening window beats the exit tail by well over `0.02` and supplies framing-matched stats!

---

### 5.3 `LP3` — 3D Linear RGB Photometric Subspace Anchoring (`mode = 'photometric'`)

**RGB Coordinate Space (verified in `comfy/latent_formats.py:685–711` and `latent_preview.py:19,80–83`):**
`rgb = flat @ _H3_LATENT_RGB_FACTORS + _H3_LATENT_RGB_BIAS` projects 24-channel H3 latents into **`[-1.0, +1.0]`** (`-1.0` = black, `0.0` = 50% mid-gray, `+1.0` = white; `latent_preview.py` maps to `[0, 1]` via `(rgb + 1.0) / 2.0`). All delta/std thresholds below are in native `[-1, +1]` span-2.0 units (e.g. `0.22` = `11%` full-scale shift, `0.42` = `21%` full-scale shift). Accordingly, the absolute 25% dark-shadow boundary is **`PHOTO_SHADOW_Y_MID = -0.50`** (`(-0.50 + 1.0) / 2.0 = 0.25`, correcting PrefixStream's upstream `0.25` bug that treated `[-1, +1]` luminance as `[0, 1]` and lifted upper midtones up to `62.5%` brightness). *(Builder-check call; upstream bug fix.)*

**Constants:**
- `PHOTO_RIDGE_LAMBDA = 0.015`
- `PHOTO_MAX_RGB_STEP = 0.12` (6% full-scale per step)
- `PHOTO_GATE_FULL = 0.22` (11% full-scale)
- `PHOTO_GATE_ZERO = 0.42` (21% full-scale)
- `PHOTO_MIN_RGB_STD = 0.10` (5% full-scale)
- `PHOTO_SHADOW_ALPHA = 0.35`
- `PHOTO_SHADOW_MARGIN = 0.04` (2% full-scale deadband)
- `PHOTO_SHADOW_MAX_DY = 0.06` (3% full-scale per step)
- `PHOTO_SHADOW_Y_MID = -0.50` (25% luminance ceiling in `[-1, +1]` space)
- `PHOTO_SHADOW_MIN_GATE = 0.25`

**`_compute_rgb_photometric_stats(z)`:**
- Requires `z.ndim == 5`, `z.shape[1] == 24`, `z.numel() > 0`; else returns `(None, None, 0.0)`.
- `flat = z.float().permute(0, 2, 3, 4, 1).reshape(-1, 24)`
- `rgb = flat @ A + bias` (`[N, 3]`, in `[-1, +1]`)
- `rgb_p95 = torch.quantile(rgb, 0.95, dim=0)` (`[3]`)
- `y = 0.299 * rgb[:, 0] + 0.587 * rgb[:, 1] + 0.114 * rgb[:, 2]`
- `y_p15 = torch.quantile(y, 0.15).view(1)` (`[1]`)
- `rgb_std = float(rgb.std(dim=0, unbiased=False).mean().item())`
- Returns `(rgb_p95, y_p15, rgb_std)`.

**`_apply_rgb_photometric_anchor(x_sub, root_p95, root_y_p15, alpha, *, ramp_sub=None, shadow_alpha=PHOTO_SHADOW_ALPHA)`:**
1. Return `x_sub` unchanged if `root_p95 is None`, `alpha <= 1e-5`, `x_sub.ndim != 5`, `x_sub.shape[1] != 24`, or `x_sub.shape[2] == 0`.
2. Compute `(curr_p95, _, rgb_std) = _compute_rgb_photometric_stats(x_sub)`. If `curr_p95 is None` or `rgb_std < PHOTO_MIN_RGB_STD`: return `x_sub`.
3. `d_rgb = target_p95 - curr_p95`, `norm_d = float(d_rgb.norm().item())`.
4. **Automatic scene-change gate:**
   - If `norm_d >= PHOTO_GATE_ZERO` (`0.42`): return `x_sub` unchanged.
   - `gate = 1.0 if norm_d <= PHOTO_GATE_FULL else max(0.0, 1.0 - (norm_d - PHOTO_GATE_FULL) / (PHOTO_GATE_ZERO - PHOTO_GATE_FULL))`.
5. **Highlight / white-point anchor (`p95`):**
   - `eff_alpha = float(alpha) * gate`
   - If `norm_d >= 1e-4` and `eff_alpha > 1e-5`:
     - `d_clamped = d_rgb.clamp(-PHOTO_MAX_RGB_STEP, PHOTO_MAX_RGB_STEP) * eff_alpha`
     - `dz = (d_clamped @ pinv).view(1, 24, 1, 1, 1)`
     - `out = out + (dz * ramp_sub if ramp_sub is not None else dz)`
6. **One-sided shadow-crush floor (`y_p15`, recomputed post-Step-5):**
   - Only when `root_y_p15 is not None`, `shadow_alpha > 1e-4`, and `gate > PHOTO_SHADOW_MIN_GATE` (`0.25`):
     - Project post-Step-5 `out` once to `rgb_map` and `y_map = 0.299 * R + 0.587 * G + 0.114 * B` (`[B, 1, T, H, W]`), and compute **`post_y_p15 = float(torch.quantile(y_map.flatten(), 0.15).item())`**. *(Builder-check call: prevents double-lifting shadows already rescued by Step 5's uniform `p95` highlight lift.)*
     - `crush = float(root_y_p15.flatten()[0].item()) - post_y_p15 - PHOTO_SHADOW_MARGIN`
     - If `crush > 0.0`:
       - `dy = min(PHOTO_SHADOW_MAX_DY, crush * float(shadow_alpha) * gate)`
       - `w_dark = ((PHOTO_SHADOW_Y_MID - y_map) / max(0.50, PHOTO_SHADOW_Y_MID - post_y_p15)).clamp(0.0, 1.0)` (strictly `0.0` for `y >= -0.50` — never touches midtones or highlights!).
       - `dz_gray = (torch.tensor([dy, dy, dy], device=out.device, dtype=torch.float32) @ pinv).view(1, 24, 1, 1, 1)`
       - `delta_dark = dz_gray * w_dark`
       - `out = out + (delta_dark * ramp_sub if ramp_sub is not None else delta_dark)`
7. Return `out`.

**Subspace Orthogonality Guarantee:** Every update `dz` and `dz_gray` is of the form `v @ pinv` with `pinv = (A^T A + 0.015 I)^{-1} A^T`, so every delta lies strictly inside $\operatorname{col}(A) \subset \mathbb{R}^{24}$. Any component in the 21-dimensional orthogonal complement $\ker(A^T)$ changes by exactly `0.0`.

**Mode Dispatch in `_stabilize_video` & `patch_model`:**
- Add keyword `photometric: bool = False` to `_stabilize_video` (backward-compatible with existing `match_mean=True/False` callers):
  - `mode == 'full'` → `match_mean=True, photometric=False` (24ch feathered mean + `LP2` std/HF).
  - `mode == 'photometric'` → `match_mean=False, photometric=True` (no 24ch mean shift; `LP2` std/HF on `centered`, then `_apply_rgb_photometric_anchor` per phase on `centered_out + cur_mean` using `alpha = mean_w`, `ramp_sub = detail_ramp`, and `shadow_alpha = PHOTO_SHADOW_ALPHA * (mean_w / max(strength, 1e-5))` or `PHOTO_SHADOW_ALPHA * min(1.0, mean_w)`).
    - *Design call:* Scale `shadow_alpha = PHOTO_SHADOW_ALPHA * min(1.0, mean_w)` so shadow lifting scales proportionally with `strength` and turns off cleanly at `strength = 0.0`.
  - `mode == 'contrast_only'` → `match_mean=False, photometric=False` (`LP2` std/HF only).
- **Photometric target selection per shot kind:**
  - `same_shot=True` continuation (`tail_stats` present) or `cut_memory` (`tail_stats is None`): target = framing-matched clean root `(stats[phase].rgb_p95, stats[phase].y_p15)`.
  - `same_shot=False` post-cut continuation (`tail_stats` present): target = carried tail `(tail_stats[phase].rgb_p95, tail_stats[phase].y_p15)` (keeps post-cut shot lighting consistent with the cut box while still preventing downstream drift).
  - `cond_video_latents` visual-memory refs: pass `photometric=(mode == 'photometric')`, `match_mean=(mode == 'full')`, with `mean_strength = ref_mean_w` (`short_mean_w` cap preserved on `<= SHORT_REF_TOKENS`).

---

### 5.4 `LP4` — Opt-In Zero-VAE In-Loop Tapered Flow-Matching `tail_noise_aug`

**Constants:**
- `MAX_TAIL_NOISE_AUG = 0.30`
- `TAIL_NOISE_STEP_CAP = 0.45`
- `TAIL_NOISE_OLDEST_MULT = 1.80`
- `TAIL_NOISE_SEAM_MULT = 0.20`

**Registration (`patch_model`):**
- Only attaches when `tail_noise_aug > 0.0` AND `originals is not None` (`ctx_tok = originals.shape[2] > 0`).
- Precompute `clean_prefix = core.latent_format.process_in(originals[:1].float()).detach().cpu().contiguous()` once at patch time (respects non-unit `scale_factor` if a model ever uses one).
- Register via `pe.add_wrapper_with_key(pe.WrappersMP.DIFFUSION_MODEL, METHOD, diffusion_wrapper, m.model_options, is_model_options=True)` (verified in `comfy/patcher_extension.py:69–91` and `comfy/ldm/minimax/model.py:700` — writes into `m.model_options['transformer_options']['wrappers'][DIFFUSION_MODEL][METHOD]`, leaving `model.wrappers` and `model.model_options` untouched).
- Real sampler seed handoff: `patch_model` closure holds `active_seed = [None]` and `noise_cache = {}`. Inside `sample(..., seed=None, ...)`, set `active_seed[0] = int(seed) if seed is not None else 0` and `noise_cache.clear()` before calling `executor(...)`, and reset both in `finally:`.

**Taper Schedule (`tail_noise_aug_schedule(p_steps, tail_noise_aug, *, device, dtype)`):**
- If `p_steps <= 1`: `weights = ones(1)`
- Else: `u = linspace(0.0, 1.0, steps=p_steps)` → `weights = 0.20 + 1.60 * 0.5 * (1.0 + cos(pi * u))` (strictly monotonic `1.80` oldest → `0.20` seam-adjacent, mean = `1.0`).
- Return `(weights * tail_noise_aug).clamp(max=TAIL_NOISE_STEP_CAP)`.

**Per-Call Execution (`_apply_tail_noise_aug` inside `diffusion_wrapper`):**
1. Guard: defer straight to `executor(...)` if `receipt.schedule is None`, `denoise_mask is None`, `not isinstance(x, (list, tuple))`, `len(x) < 2`, or `sigma_v <= 1e-5` (where `sigma_v = float(timestep.detach().float().flatten()[0].item()) / 1000.0`).
2. `span = min(ctx_tok, int(x[0].shape[2]), int(clean_prefix.shape[2]))`.
3. `eff_sigma_t = tail_noise_aug_schedule(span, tail_noise_aug, device=x[0].device, dtype=torch.float32).clamp(max=sigma_v).view(1, 1, span, 1, 1)`. If `eff_sigma_t.max() <= 1e-4`, defer unchanged.
4. Eligible mask selection:
   - `prefix_mask = denoise_mask[:, :, :span]`
   - `eff_m_t = (eff_sigma_t / sigma_v).clamp(max=1.0).to(device=prefix_mask.device, dtype=prefix_mask.dtype)`
   - `needs_aug = (prefix_mask < 0.5) & (prefix_mask < (eff_m_t - 1e-4))`
   - If `not bool(needs_aug.any())`, defer unchanged.
5. Deterministic per-step noise (shared across cond/uncond CFG calls at the same `sigma_v`, independent across distinct steps):
   - `step_salt = int(round(sigma_v * 10000.0))`
   - `seed_val = int(active_seed[0] or 0)`
   - `cache_key = (seed_val, step_salt, tuple(clean_slice.shape))`
   - Generate on CPU with `torch.Generator('cpu').manual_seed((seed_val * 1000003 + 1337 + step_salt * 9973) & 0x7FFFFFFF)`; bound `noise_cache` to 32 entries.
6. Flow-Matching blend & honest timestep mask:
   - `aug_prefix = ((1.0 - eff_sigma_t) * clean_slice + eff_sigma_t * eps).to(x[0].dtype)`
   - `video_mod = x[0].clone()`, replacing `[:, :, :span]` where `needs_aug` is True (expanding batch if needed).
   - `eff_mask = denoise_mask.clone()`, setting `[:, :, :span]` to `torch.maximum(prefix_mask, eff_m_t.expand_as(prefix_mask))` where `needs_aug` is True.
   - Increment `receipt.tail_noise_calls += 1`.
   - Invoke `executor([video_mod, *x[1:]], timestep, context, transformer_options, minimax_payload=minimax_payload, denoise_mask=eff_mask, audio_denoise_mask=audio_denoise_mask, **kwargs)`.
7. **Exact carry safety (`carryErr = 0.0`):**
   - `MiniMaxH3Model.forward:712–713` multiplies returned `out[0]` by the outer unmodified `denoise_mask` (`0` on `:ctx_tok`), zeroing prefix velocity before the sampler step.
   - `OUTER_SAMPLE` also runs `_restored()` on every callback `x0` and on the final return value.
   - Generated frames (`span:`), frozen ending frames, and `audio_denoise_mask` are untouched.

---

## 6. Verification & Rollout Strategy

### 6.1 CPU Regression Tests (`LP1`–`LP4`)
All CPU tests run under `tests/python/test_protection_*.py` and `tests/python/test_disk_cache.py` (with `COMFY_ROOT` pointing to the installed ComfyUI):
1. **`LP1` (`test_protection_feature_guard.py` or `test_protection_attention.py`):**
   - Real tiny `MiniMaxH3Model` (`num_layers=3`, `feature_guard_blocks=(1, 2)`): verifies `("double_block", i)` runs on selected blocks only, damps spatial HF strictly on prefix tokens `[va : va + ctx_tok * frame_tokens]` with exact spatial mean preservation (`atol=1e-5`), tapers oldest (`1.0x`) > seam-adjacent (`0.35x`), leaves generated tokens / ending tokens / text / audio untouched, chains cleanly with an existing third-party `double_block` patch, unwraps duplicate feature-guard patches without stacking, never mutates base `model.model_options`, skips `cut_memory` (`originals is None`), and keeps `carryErr = 0.0` across normal & denoised outputs.
2. **`LP2` (`test_protection_sampling.py` & `test_protection_source.py`):**
   - Exact RGB matrix parity check against `comfy.latent_formats.MiniMaxH3Video().latent_rgb_factors` & `.latent_rgb_factors_bias` (`atol=1e-6`).
   - `flat_mask` edge-preservation test: synthetic image with a sharp step edge + flat mottled region verifies flat HF damps significantly more than edge HF (`ratio > 2x`), `5×5` blotch overshoot damps on `H, W >= 8` while `4×4` tiny tensors skip `5×5` cleanly, spatial mean is preserved to `atol=1e-5`, severe checkerboard HF spikes still damp `< 0.5x`, and quiet latents remain identical.
   - `8×8` RGB framing matcher test: multi-section root clip (section A dark-left/bright-right, section B bright-left/dark-right) confirms `load_anchor_clip` selects section A when `carried_video[:, :, -1:]` matches section A, selects exit tail when `carried_video[:, :, -1:]` matches exit tail or is constant/degenerate zeros, and keeps full root on `cut_memory`.
3. **`LP3` (`test_protection_sampling.py`):**
   - **Subspace orthogonality test:** construct orthonormal basis $U_\perp \in \mathbb{R}^{24 \times 21}$ for $\ker(A^T)$; apply `_apply_rgb_photometric_anchor` (both `p95` highlight shift AND `y_p15` shadow-crush lift) and verify `max(|(out - inp) @ U_perp|) < 1e-5` across all spatial/temporal locations!
   - Highlight `p95` pulls darkened latents back toward root `p95` (clamped at `0.12`).
   - One-sided `y_p15` lifts dark pixels (`y < -0.50` in `[-1, +1]` RGB) when crushed below root `y_p15 - 0.04` **after** Step 5's highlight lift, leaves midtones/bright pixels (`y >= -0.50`) untouched, does not double-lift uniform darkening already corrected by `p95`, and never pulls shadows *down* when current clip is brighter than root.
   - Automatic scene-cut gate: full effect at `||d_rgb|| <= 0.22`, partial at `0.32`, strict no-op (`out == inp`) at `||d_rgb|| >= 0.42` and on flat frames (`rgb_std < 0.10`).
   - Full `patch_model(..., mode='photometric')` end-to-end sampling test (continuation, post-cut continuation, `cut_memory`, and `cond_video_latents` visual-memory refs).
4. **`LP4` (`test_protection_sampling.py` & `test_protection_save.py` & `test_disk_cache.py`):**
   - `tail_noise_aug_schedule` monotonicity (`1.80 -> 0.20`), mean `1.0`, cap `0.45`, and `span == 1` behavior.
   - Real `MiniMaxH3Model.forward` + `WrappersMP.DIFFUSION_MODEL` integration test: verifies `video_x[:, :, :ctx_tok]` receives Flow-Matching blend `(1 - eff_sigma_t) * clean + eff_sigma_t * eps`, `denoise_mask` passed to `_forward` equals `eff_sigma_t / sigma_v` (honest `1 - eff_sigma_t` timestep), outer `MiniMaxH3Model.forward` zeroes prefix velocity via outer mask, real sampler `seed` changes noise deterministically (different seeds -> different prefix noise; same seed + same `sigma_v` -> identical noise for cond/uncond; different `sigma_v` -> independent noise), `cut_memory` skips wrapper, base `model` is unmutated, and final normal + denoised outputs have `carryErr = 0.0`.
   - Schema test (`test_protection_save.py`): verifies exact 10-input order, options, defaults, `descriptor` fields, and `info` string.
   - Disk cache test (`test_disk_cache.py`): verifies disabled/fresh pass-through hashes ignore `feature_guard` and `tail_noise_aug`, while active protected runs remain `Uncacheable`.

### 6.2 Controlled GPU A/B Verification (`LP5`)
Acquire a `/gpu` turn and run on an isolated ComfyUI instance (`8189`, never touching shared `8188` or original story manifests):

| Fixture | Arms Compared (Single-Variable) | Required Measurements |
|---|---|---|
| **A. Stellar Jett 5-clip Veda chain** (`Veda + Ref2VA INT8 + 8-step Turbo`) | DP5 baseline (`full, fg=0, tna=0`) vs `LP2` (`full, fg=0`) vs `+LP1` (`fg=0.55`) vs `LP3` (`photometric, fg=0.55`) vs `+LP4` (`tna=0.06`) | `L*, a*, b*, ΔE76, sat, crush, crackle_score, texture(2-8/8-32/32-128px), flow, boundary_frame_mae, boundary_luma_step, carryErr` |
| **B. Clip 11 `ctx=0` cut + Box 9 flashback** | Best `full` vs `photometric` on Clip 11; Box 9 pass-through | Clip 11 `ΔE76 <= 1.5`, halos absent; Box 9 `prot=no`, cache hit preserved |
| **C. DP2 10Eros dark-to-bright pan** (`Clip 2`) | `full` vs `photometric` vs `contrast_only` | Tracked common `wall_luma`, `ΔE76`, `flow`, `carryErr = 0.0` |
| **D. 12-clip continuous `same_shot=True` Veda stress chain** (independent copy of `generation_2701108ee2f34004be88fe6fbf18f6e9` `orbit_01`–`orbit_12`: 11 sequential 39f-carry hops, `1152×640`, `memory='scene'`, spanning dark-to-bright pan and camera orbit, run under Fixture A's **Veda + Ref2VA INT8 + 8-step Turbo** stack; original folder untouched) | Best DP5 baseline vs best Phase 28 candidate(s) | Per-clip drift slope across clips 1..12, `crackle_score`, `texture` bands, `flow`, `seam_checks.video_join`, step latency overhead (`< 2%`), `carryErr = 0.0` |

**Promotion / Pruning Rules (applied in `LP6` and recorded in `docs/research/2026-12-21-long-chain-protection-v2-results.md`):**
- Promote `feature_guard` default (`> 0.0`) ONLY if `LP5` demonstrates reduced long-chain burn/crackle without regressing `ΔE76`, `flow`, or seam jumps.
- Promote `mode='photometric'` to default ONLY if it matches/beats `'full'` on Fixtures A, B, and D AND beats `'full'` (approaching `'contrast_only'`) on Fixture C; otherwise keep `'full'` default and `'photometric'` selectable.
- Keep `tail_noise_aug=0.0` default unless `LP5` proves universal gain with zero motion/sharpness penalty.

### 6.3 Parity, Docs, Bundled Workflows, and Final Suite (`LP6`)
- No new routes or nodes (stays `H3C_ContinuityProtection` in `h3_continuity/extension.py` and `h3_continuity/agent_api/coverage.json`, inspectable via `h3_inspect_nodes`).
- **Bundled `examples/*.json` workflows (builder-check call):** If `LP6` promotes `mode='photometric'` and/or `feature_guard > 0` to Python defaults, update all 5 bundled workflows (`examples/h3_story_studio.json`, `examples/h3_story_studio_qwen_references.json`, `examples/h3_timeline_fizgig_still.json`, `examples/h3_timeline_flf2va_cached_refmods.json`, `examples/h3c_timeline_generate_text_editing.json`) by preserving indices `0..4`, updating `mode` (index `2`) and `widgets_values_named` if promoted, and appending indices `5–6` (`feature_guard`, `tail_noise_aug`), and extend `BundledWorkflowProtectionTest` (`tests/python/test_visual_memory_fixes.py`) to verify defaults parity (preventing a hybrid state where `feature_guard` defaults on while `mode` stays pinned to `'full'`). Existing user-saved 5-widget workflows remain 100% positionally compatible.
- Update `docs/MCP.md`, `guide/continuity/long-chains.md`, `guide/reference/nodes.md`, `guide/output/first-pass-cache.md`, `skills/h3-continuity-joins/SKILL.md`, and `THIRD_PARTY_NOTICES.md` (MIT attribution for `knoic/ComfyUI-MiniMaxH3-PrefixStream` v2.5.0).
- Pass all mandatory gates:
  - `node tests/run.mjs`
  - `uv run --project mcp_adapter python -m unittest discover -s mcp_adapter/tests -t mcp_adapter -v`
  - `uv run --with-requirements requirements-docs.txt python -m mkdocs build --strict --site-dir .tmp/site`
  - `git diff --check`

---

## 7. Builder Discretion

- Internal helper decomposition and naming within `h3_continuity/protection.py` (keeping all existing public/tested symbols backward-compatible: `METHOD`, `WHO`, `RECEIPT_KEY`, `LIGHTING_BLOCKS`, `DEFAULT_STRENGTH`, `MODES`, `parse_blocks`, `balanced_attention`, `attention_override`, `passthrough_reason`, `source_info`, `patch_source_info`, `load_anchors`, `load_anchor_clip`, `prepare_latent`, `compute_phase_stats`, `compute_carried_tail_stats`, `_split_hf`, `_stabilize_video`, `_schedule_weight`, `_mean_schedule_weight`, `_schedule_weights`, `ProtectionReceipt`, `patch_model`, `validate_save`, `H3C_ContinuityProtection`).
- Test file organization across existing `tests/python/test_protection_*.py` or an additional focused `tests/python/test_protection_v2.py` (picked up automatically by `test_protection_*.py` discovery).
- Exact GPU ablation runner script location under `.tmp/lp5/` (ignored Scratch artifacts; canonical results persisted to `docs/research/2026-12-21-long-chain-protection-v2-results.md`).

---

## 8. Sources & Attribution

- [knoic/ComfyUI-MiniMaxH3-PrefixStream](https://github.com/knoic/ComfyUI-MiniMaxH3-PrefixStream) v2.5.0 (MIT License, Copyright (c) 2026 knoic): audited locally in [2026-12-21-prefixstream-audit.md](../../research/2026-12-21-prefixstream-audit.md).
- Native ComfyUI core verified read-only: `comfy/ldm/minimax/model.py`, `comfy/latent_formats.py`, `comfy/model_base.py`, `comfy/model_patcher.py`, `comfy/patcher_extension.py`, and `Veda-on-ComfyUI/comfy_patch.py`.
- Prior Continuity Studio protection design & verified GPU baseline: [2026-11-15-degradation-protection-design.md](2026-11-15-degradation-protection-design.md), [2026-11-25-overtime-degradation-fix.md](../../research/2026-11-25-overtime-degradation-fix.md).

---

## 9. Design Verification (Builder Check)

A fresh read-only builder reviewer inspected the initial draft against `h3_continuity/protection.py`, `h3_continuity/disk_cache.py`, `comfy/latent_formats.py`, `latent_preview.py`, and `tests/python/test_protection_*.py`, raising 5 concrete issues — all resolved directly in this spec before handoff:

1. **`LP2` `flat_mask` & soft-knee vs. `test_protection_sampling.py:345`:** Shifted `flat_mask` onset to `1.25 * g_med` (keeping exact `1.0` across smooth linear lighting gradients while still holding `0.25` on crisp edges) and switched to C1 `tanh` soft-knee (`ov=1.00, head=0.06` for 3×3; `ov=1.02, head=0.08` for 5×5). Verified on CPU: `0.445 < 0.50` on the existing checkerboard test, `1.00` on flats, `0.25` on sharp edges, `mean_err < 1e-7`.
2. **`LP3` `[-1, +1]` RGB range & double-lift fix (upstream bug caught):** Verified ComfyUI `MiniMaxH3Video.latent_rgb_factors` projects to `[-1, +1]` (`latent_preview.py:19,80–83`). Fixed `PHOTO_SHADOW_Y_MID` from `0.25` (62.5% upper midtones) to **`-0.50`** (true 25% dark-shadow boundary) with denominator `max(0.50, y_mid - post_y_p15)`, and recomputed `post_y_p15` *after* Step 5's `p95` highlight shift so uniform darkening is never double-lifted.
3. **`ProtectionReceipt` enforcement for `feature_guard` / `tail_noise_aug`:** Settled on truthful manifest recording (non-fatal if bypassed by a compiled DiT or synthetic `CpuGuider`, recording `feature_guard` / `tail_noise_aug` in `receipt.descriptor` strictly when `*_calls > 0`, and asserting `*_calls > 0` in real `MiniMaxH3Model` tests).
4. **`LP5` Fixture D pinned to disk:** Verified `generation_2701108ee2f34004be88fe6fbf18f6e9` (`orbit_01`–`orbit_12`, 34-clip continuous orbit) on disk and pinned Fixture D to an independent copy of `orbit_01`–`orbit_12` under the production Veda + Ref2VA INT8 + 8-step Turbo stack.
5. **`LP6` bundled `examples/*.json` parity:** Specified updating all 5 bundled workflows (appending indices 5–6 and syncing promoted `mode` if changed) plus extending `BundledWorkflowProtectionTest` whenever `LP6` promotes defaults.
