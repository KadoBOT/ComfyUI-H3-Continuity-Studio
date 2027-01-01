# Long continuing chains

Each continuing clip copies the end of the clip before it and adds its own small errors on top. Over many clips this compounds: skin, fabric and backgrounds get crisper and more etched ("burn"), the way a photocopy of a photocopy gains contrast. The [continuity check](check.md) measures it as texture drift, for example *Drift: 104% grainier than box 1.*

These settings are experimental and off by default. They were compared on one six-clip chain (a woman talking to camera in a kitchen, FastH3 omniref 8-step int8 at 960 × 544); results on other models and scenes may differ, so compare a few clips before relying on them. On this chain, the model changed the burn more than any setting did: see [The model matters most](#the-model-matters-most).

## H3 Continuity Protection

Add this optional graph node to stop progressive darkening, warm/green color burn, saturation creep, shadow crush, and edge-halo ringing across both continuing clips and same-scene visual-memory cuts. It resolves each clip back to the clean scene root (without crossing appearance changes or fresh `new_scene` + `memory='off'` flashbacks) and stabilizes generated `x0` predictions and carried video-memory references (`cond_video_latents` `video` / `video_audio` entries) inside the sampling loop. It works natively with both **Veda Sparse Attention** and ComfyUI's dense attention, and requires no external pack or extra model. Existing graphs keep their current behavior.

Wire it once:

```text
Chosen sampling model ──> H3 Continuity Protection model ──> guider model
H3 Timeline latent ────> H3 Continuity Protection latent ──> sampler latent
H3 Timeline segment ───> H3 Continuity Protection segment ─> Save Segment segment
Sampler output (normal or denoised) ──────────────────────> Save Segment latent
```

Use the node's **returned segment** for Save Segment. For continuing clips, carried video/audio and any frozen ending frames stay bit-identical before decode and save (`carryErr = 0.0`). For `ctx = 0` visual-memory cuts (`scene`, `selected`, or `cast`), protection runs without requiring a carried overlap or noise mask. Save rejects an output that did not complete the matching protected sampling pass before moving takes or writing files. Audio generation, held audio, and clip lengths remain unchanged.

How stabilization works:

- **Phase-aware H3 channel matching:** MiniMax H3 packs 1-frame tokens (`t % 5 == 0`) and 4-frame tokens (`t % 5 != 0`) with distinct latent distributions. Protection measures `(mean, std, 3×3 & 5×5 high-pass RMS, 3D linear RGB p95 & y_p15)` per phase on the clean scene root and pulls generated tokens (`u <= 0.75` at `strength`, tapering to `0.5 * strength` at the final step) plus `video` / `video_audio` references toward those stats. Still `@image*` references and keyframes are left untouched.
- **Edge-preserving dual-scale soft-knee HF & contrast clamping:** Per-channel std is upper-clamped (`min(cur_std, anc_std)`), while high-frequency overshoot is damped across both **3×3 fine grain** and **5×5 mid-scale blotch** bands using a C1 `tanh` soft-knee weighted by a gradient-based **`flat_mask`** (`0.25` on crisp edges -> `1.0` on flat regions) with exact per-frame spatial mean cancellation—stopping smooth-area burn and glowing outlines without softening sharp eyes, edges, or hair.
- **Zero-VAE 8×8 RGB framing matcher & modes:** Same-shot continuations match the carried seam frame's 8×8 low-frequency linear RGB signature against 12-token windows of the clean scene root (with an exit-tail tie-break so stationary scenes stay deterministic, while camera orbits automatically pick framing-matched anchor stats); visual-memory cuts and post-cut continuations anchor to the root's full played tokens.
  - `mode = "full"` (**default**): aligns 24-channel mean, upper std, and dual-scale HF.
  - `mode = "photometric"`: anchors only the **3D linear RGB** highlight (`p95`) and one-sided dark-shadow floor (`y_p15`, strictly below 25% luminance) through the Tikhonov pseudoinverse of H3's RGB matrix—leaving all 21 orthogonal geometry/motion channels untouched and auto-gating smoothly off across large scene shifts (`[0.22, 0.42]`). Useful when you want gentler seam luminance steps or pure highlight/shadow anchoring on cuts.
  - `mode = "contrast_only"`: keeps free mean exposure unpulled while capping contrast and dual-scale HF overshoot (best for dark-into-bright camera pans).
  - `mode = "wavelet_ot"`: decomposes each H3 temporal phase into a 2-level 2D orthonormal Haar wavelet pyramid (`LL2`, `L2`, `L1`), aligns `LL2` midtones (`[p10..p85]`, smoothly gating out `> p88` newly entering bright windows/highlights) via 16-direction 3D linear RGB Sliced-Wasserstein Optimal Transport, equalizes radial corner vignette creep (`r > 0.75` vs `r < 0.45`) without touching the 21 orthogonal geometry/motion channels, and applies stronger anisotropic soft-knee damping to `HH1` diagonal checkerboard crackle while preserving sharp `LH1`/`HL1` structural edges.
  - `strength` defaults to `0.70` (`0` disables latent stabilization).
- **Veda-compatible DiT Feature Guard (`feature_guard`, default `0.55`):** Attaches via ComfyUI's `double_block` replace hook on mid-late DiT blocks (`26, 29, 32, 35, 38, 41, 44, 47`)—running cleanly before attention so it works identically on **Veda Sparse Attention** and native dense attention with zero extra SDPA passes or NFE. Applies tapered 3×3 spatial high-frequency damping strictly to carried prefix hidden tokens (`1.0×` oldest -> `0.35×` seam-adjacent, exact spatial mean preserved), leaving generated, text, and audio tokens untouched and chaining cleanly with other `double_block` patches (`0` disables).
- **Opt-in zero-VAE `tail_noise_aug` (default `0.0`, range `0.0–0.30`):** Injects tapered in-loop Flow-Matching noise (`1.8×` oldest -> `0.2×` seam-adjacent) into carried prefix tokens inside `WrappersMP.DIFFUSION_MODEL` with an honest per-token timestep mask (`1 - eff_sigma_t`) and real sampler seed propagation, while keeping outer carried frames bit-exact (`carryErr = 0.0`). Leave at `0.0` by default; try `0.04–0.10` if long chains develop sluggish motion.

Turn off the Studio's old **Context noise** control first: it is a separate pixel-noise treatment and cannot be combined with this node. Visual chunk patches (`ai_chunk` and `keyframe_chunk` in [Editing clips, patches, and audio](../build/video-editing.md#surgical-visual-chunk-edits)) stay **protected**, anchoring directly to the host clip's own base segment latent (`carryErr = 0.0`). Arm D audio-only range patches (`audio_patch`, where video tokens are frozen) and GPU Flatten passes (`Bake edits`, where latents are already encoded) pass through unchanged, alongside fresh clips (`box 1`, or `new_scene` + `memory='off'` flashbacks), authored `plate_changes` (until the next clean clip), bridges, replacements, and legacy layers. Protection needs a native MiniMax H3 AV model with partial masks and a finite descending sigma schedule ending at zero. Under `on_context_windows = "auto"` (default), it coordinates with **H3 Context Windows** (and ComfyUI's native `MiniMaxH3ContextWindows`) in either node wiring order: single-window clips strip the unused window handler on a local copy so full protection runs, while multi-window continuing, spatially masked, and `cut_memory` (when `strength > 0`) clips run **windowed protection** (full-tensor `post_cfg` `x0` stabilization after window fusion, cached `h3c_memory` reference stabilization, window-aware `feature_guard`, `tail_noise_aug`, `seam_adapter`, and exact carried-prefix/spatial-mask restoration, skipping only `attention_balance`); set `on_context_windows = "error"` to reject Context Windows with `ValueError` in either order. Missing or changed source takes and resolution mismatches fail explicitly instead of silently substituting or resizing.

**Protected continuations, visual chunk patches, and `cut_memory` clips cache and lazy-load through H3 Disk Cache** using the standard Timeline `positive`/`latent`/`seed` keys: active protection settings and the clean scene-root anchor stamp/digest are hashed into the cache key, and Save validates the serialized protection receipt against the live protection settings and anchor on disk. Disabled and fresh/audio-patch/flatten/bridge/replacement/layer/zero-strength multi-window `cut_memory` pass-throughs keep existing cache hits and ignore `strength`, `mode`, `attention_balance`, `attention_blocks`, `feature_guard`, `tail_noise_aug`, and `seam_adapter_strength`. Adding or toggling this node does not mark old takes outdated automatically: use **Regenerate** on affected clips or start a new generation. See [the node reference](../reference/nodes.md#h3-continuity-protection) and [first-pass cache](../output/first-pass-cache.md#continuity-protection).

### Verified results (2026-12-21, v2)

Single-variable ablations on isolated ComfyUI (`8189`, RTX 5090 Laptop) across four fixtures (see [full 2026-12-21 ablation report](https://github.com/KadoBOT/ComfyUI-H3-Continuity-Studio/blob/main/docs/research/2026-12-21-long-chain-protection-v2-results.md)):

- **12-clip continuous `same_shot` Veda stress chain (`orbit_01`–`orbit_12`, 11 sequential 39f-carry hops, Veda + Ref2VA INT8 + 8-step Turbo):** Adding `feature_guard = 0.55` on top of v2 `mode = "full"` flattened the 12-clip lightness slope **31×** (`-0.562` -> **`-0.018 L*/clip`**), cut Clip 12 `ΔE76` from `5.85` -> **`2.29`** (`L* = 31.41` -> **`38.85`**), halved late-chain shadow crush (`12.89%` -> **`6.53%`**), lowered crackle on **11/11** hops, eliminated Clip 12 mid-band texture burn (`1.115x` -> **`0.964x`**), preserved optical flow (`0.695` vs `0.642`), kept `carryErr = 0.0`, and measured **`~0%` latency overhead** (`135.1s` vs `137.1s`/clip). The 8×8 RGB framing matcher dynamically tracked the orbit between `anchor_offset = 15` (bright window) and `0` (opening wall).
- **5-clip Stellar Jett Veda chain (`b002`–`b005`):** v2 `mode = "full", feature_guard = 0.55` improved `ΔE76` to **`0.38 / 0.25 / 0.48 / 0.60`** (mean `0.43` vs v1 DP5 `0.96`), cut `b004` `8–32px` overshoot nearly in half (`1.164x` -> **`1.088x`**), and kept `carryErr = 0.0`. `mode = "photometric"` (matched `fg = 0.55`) reduced `b003`/`b004` seam `bMAE` (`1.47 / 1.46` vs `2.42 / 2.62`) but drifted further in midtone `L*` (`dE76` mean `3.20`; `2.92` at `fg = 0.0`), keeping `"full"` as default. Opt-in `tail_noise_aug = 0.06` boosted continuation motion (`flow 0.69 -> 1.01`) with a mild `b004` texture rise (`1.202x`), keeping `0.0` as default.
- **`b011` `ctx = 0` cut & `b009` flashback pass-through:** Both `"full"` (`ΔE76 = 0.88`) and `"photometric"` (`ΔE76 = 0.66, flow = 1.53`) cleared the `<= 1.5` cut-rescue gate with zero edge halos; `b009` passed through untouched (`prot = no`) and preserved `H3C_DiskCache` hits (`115.4s -> 7.5s`) even after changing `mode`, `feature_guard`, and `tail_noise_aug`.
- **Observatory Clip 2 pan (`Singularity V3 + Turbo Fusion 8-step`, native dense, 31 common wall frames):** `mode = "full"` matched `mode = "contrast_only"` tracked wall luminance (`70.22` vs ref `78.0`; `wall_dE = 4.90` vs `4.11`), while `feature_guard = 0.55` again lowered crackle and shadow crush with zero latency penalty.

### Verified results (2026-11-25, v1 baseline)

Tested on isolated ComfyUI (`8189`) matching production **Veda Sparse Attention + Ref2VA INT8 + 8-step Turbo Fusion LoRA** on *"Stellar Jett - Heavy Things Fall Up"* (`generation_64933481474b4b2abef0f94d0afaff08`), and native dense **10Eros beta7** on the [DP2 wall-onset fixture](https://github.com/KadoBOT/ComfyUI-H3-Continuity-Studio/blob/feat/continuity-protection/docs/research/2026-11-17-wall-darkening-onset.md):

- **Sequential 5-clip Veda chain (`Clips 2 -> 3 -> 4 -> 5`, `mode="full", strength=0.70`):** Unprotected baseline drifted from `Clip 1` (`L* = 35.80`) down to `L* = 31.07 -> 28.65 -> 29.19 -> 24.92` (`ΔE76 = 4.73 -> 7.23 -> 6.71 -> 10.98`, shadow crush up to `25.8%`). Protection held `L* = 34.74 / 34.84 / 35.62 / 34.34` (**`ΔE76 = 1.09 / 0.98 / 0.28 / 1.47`**), preserved motion (`flow = 0.80 / 0.61 / 0.55` vs baseline `0.66 / 0.46 / 0.41` on Clips 2–4), and kept carried overlap error at `0.0`.
- **Degraded `ctx=0` cut-memory rescue (`Clip 11`, anchored via `b010 -> b007 -> b001`):** Reduced `ΔE76` from **`8.31` -> `1.35`** (`L* = 27.89 -> 34.49`, `sat = 0.277 -> 0.181` vs Clip 1 `0.191`, `crush = 15.7% -> 10.2%` vs Clip 1 `10.5%`, `flow = 0.71` vs Clip 1 `0.72`) and removed baked edge halos (`s065_ref1`).
- **Fresh scene flashback pass-through (`Clip 9`, hospital, `new_scene=true, memory='off'`):** Passed through untouched (`L* = 20.18` vs original `19.97`, `b* = -4.02` vs `-4.03`, `ΔE76 vs orig = 0.21`).
- **DP2 10Eros wall-onset pan (`Clip 2`, `mode="contrast_only", strength=0.70`):** Improved tracked common-frame wall luminance to **`75.71`** (vs `73.82` baseline and `74.68` original PR #94; reference `78.10`) with preserved motion (`flow = 0.461` vs `0.453` baseline) and `0.0` overlap error. Visual details and earlier negative results for `attention_balance=20` are in the [2026-11-25 fix report](https://github.com/KadoBOT/ComfyUI-H3-Continuity-Studio/blob/feat/continuity-protection/docs/research/2026-11-25-overtime-degradation-fix.md).

Visual memory serves a different purpose. If a prop leaves the camera view, choose **Selected** memory from a moment that clearly shows it and label the details to retain. Automatic Same scene memory already includes an establishing view and recent view; those views may not clearly cover every object. Protection is not an object-permanence guarantee.

### Prompt hygiene for long chains (CFG=1 turbo)

Distilled/turbo H3 workflows run under `BasicGuider` (`CFG=1`) with **no negative prompt**, so every aesthetic keyword in the shared prompt or `bible.style` acts purely as a positive prior on every clip:

- **Avoid unsolicited analog/film triggers:** Words like `35mm`, `16mm`, `anamorphic`, `film grain`, `vignette`, `vintage`, `crackle`, or `lens flare` invite spontaneous per-clip corner darkening and smooth-area grain/crackle that second-pass upscalers amplify. Describe a clean full-frame image with even edge-to-edge illumination unless you deliberately want analog FX.
- **Lock exposure and lighting across same-scene clips:** Repeat the exact light sources, direction, color temperature, and exposure level in each continuing or same-scene clip rather than varying lighting adjectives per box.
- **Carry motion through continuing exits:** Do not instruct a continuing clip to stop or hold its final pose unless an explicit pause is desired; match framing scale, camera speed, and subject cadence across `cut=false` joins so speed does not jump between adjacent clips.

### Attention balance

Experimental. Clean anchors alone can still leave a chain slowly darkening, because each new clip reads its held carried frames far more than the single clean anchor. `attention_balance` changes that split and nothing else: of the attention a token gives to the anchors and the held carried frames together, the anchors take `balance` times their normal weight and the carried frames give up exactly that much. Attention to the prompt, references, audio and new frames is unchanged. **1 leaves attention unchanged** while the node's other protection remains active; Geiru's own default for the equivalent control is 20.

`attention_blocks` chooses existing transformer blocks as numbers and ranges. Invalid indices fail before sampling. The default, `31-33, 36-44, 47`, is the set Geiru reports as carrying brightness on H3. That is Geiru's finding, not our measurement.

Use native attention for this experiment. Veda's sparse attention can bypass the balance hook, regardless of node order. Every selected block must run the balance on every model evaluation; a bypass fails that evaluation instead of saving a partly balanced result. This path uses PyTorch SDPA with extra value channels; it needs a backend that supports unequal query/key and value dimensions. Memory-efficient attention works on the tested Windows host; CUDA Flash attention is not available for this shape.

Geiru reports less motion as the cost, and a strong pull toward an old frame can also pull pose and framing. Raise it in steps and compare motion and joins, not only color. Each balanced block runs three attention passes instead of one, so those blocks are slower. If another node replaces H3's attention on those blocks, so the balance cannot run, sampling stops with an error instead of saving a clip that only claims to be balanced; set the balance to 1 or remove that patch.

### Credits and upstream developments

The clean keystone/capstone and late-locking ideas are credited to **roycho87's [Geiru Context Suite](https://github.com/roycho87/geiru_context_suite)**. Sampler-synchronized context noise is credited to **ethanfel / Lumifel** and [H3 Context Loop](https://github.com/ethanfel/ComfyUI-MiniMaxH3-Context-Loop), whom Geiru also credits. The v2 DiT Feature Guard, edge-preserving `flat_mask` + dual-scale `3×3 & 5×5` soft-knee HF damping, zero-VAE `8×8` RGB framing matcher, 3D linear RGB photometric subspace anchoring, and in-loop tapered Flow-Matching `tail_noise_aug` are adapted from **knoic's [ComfyUI-MiniMaxH3-PrefixStream](https://github.com/knoic/ComfyUI-MiniMaxH3-PrefixStream)** (v2.5.0, MIT). This is an independent native implementation using ComfyUI APIs; Geiru's GPL-3.0 code is not vendored here.

The attention balance follows Geiru's **Keystone Attention** (reviewed at commit [099da1b](https://github.com/roycho87/geiru_context_suite/commit/099da1be92f2da22a775076a0d533d29b4d97268)), including its lighting blocks. Keystone Attention is based on an idea by **ckinpdx**: biasing H3's attention by part of its sequence, published as **[ckinpdx's Carry Attention](https://github.com/ckinpdx/ComfyUI-MMH3Tools)** in ComfyUI-MMH3Tools. Our version is written independently on ComfyUI's attention override; Geiru's own node expects Geiru-specific latent metadata and is not a drop-in after ours.

The same update moves whole-video Hybrid Windows state to system RAM and samples cropped windows. Our continuing-clip path already renders one clip at a time and does not own that whole-video state, so it has no corresponding Hybrid Windows memory fix to import. Multi-window clips under `on_context_windows = "auto"` run full-tensor `post_cfg` `x0` and `h3c_memory` reference stabilization alongside window-aware prefix hooks (`feature_guard`, `tail_noise_aug`), `seam_adapter`, and exact restoration (skipping only `attention_balance`). Neither Geiru's visual-quality nor its memory results are measurements of this implementation.

## What was measured

The historical measurements below concern the older settings named in each row, not H3 Continuity Protection.

Texture is the finest-detail energy of each clip against clip 1 (1.00 = no change). A "jump" is the largest frame-to-frame change at a join; the unchanged chain's joins measured 2.5 to 4.2.

| Setting | Clip 6 texture | Joins | Result |
| --- | --- | --- | --- |
| None (default) | 2.04 | 2.5–4.2 | Burn builds steadily. |
| `context_noise` | **1.75** | 2.6–3.2 | Much less burn; same framing; about 10% slower per continuing clip. |
| H3 Sigmas Tail, 3 steps, 0.5 | 1.93 | 2.4–3.2 | A little less burn. |
| `context_noise` and Sigmas Tail together | **1.67** | 2.7–3.3 | The least burn of all; same framing. |
| `continuation_guide: false` | 2.19 | 4.1–5.8 | See below: removes a hitch in moving shots. |
| Anti-burn LoRA 0.5 via H3 Continuation Model | (1.77) | **59 at clip 2** | Cut to a close-up at the first join; rejected. |
| Anti-burn LoRA 0.3 | 1.99 | 2.5–3.2 | No measurable effect on FastH3 int8. |

## The model matters most

The table above is `fasth3_omniref_8step_pruned_int8_convrot`. The same chain on MiniMax's REF2VA model (`minimax_h3_ref2va_pruned_int8_convrot` and `minimax_h3_ref2va_pruned_bf16`) with the ref2v turbo LoRA (`minimax_h3_ref2v_turbo_8step_v1.1`) burned far less in both files, so the difference comes from the model, not from int8.

FastH3 v2 (`fastvideo_fasth3_8step_v2_pruned_int8_convrot` with turbo LoRA `minimax_h3_ref2v_turbo_8step_v1.0` at 1), which the Story Studio examples render video with, did not burn (clip 6 texture 0.97), but in every render clip 2 cut to a closer framing one frame after the join. That held with the examples' own sampler (res_multistep) and with a second seed. Each time, clip 1 had come out wider than the "medium close-up" every prompt names, and clip 2 moved to the prompt's framing instead of keeping clip 1's; the later joins were smooth. The anti-burn LoRA did not change the cut. On this model, check the first join of a long chain. Whether a clip 1 that already matches the prompt's framing avoids the cut was not measured, and other models were not measured.

| Model and anti-burn LoRA | Clip 6 texture | Joins | Result |
| --- | --- | --- | --- |
| REF2VA int8 | 1.19 | 1.1–1.8 | Little burn with no setting. |
| REF2VA int8, anti-burn LoRA 0.3 | 1.16 | 1.0–1.7 | No clear effect. |
| REF2VA int8, anti-burn LoRA 0.5 | **1.04** | 1.1–1.3 | No cut. Clip 2 rises to 1.17, then later clips settle instead of climbing. |
| REF2VA bf16 | 1.25 | 1.0–1.8 | Like int8. |
| REF2VA bf16, anti-burn LoRA 0.3 | 1.16 | 1.0–1.7 | Slightly lower, within what the seed can move. |
| REF2VA bf16, anti-burn LoRA 0.5 | 1.23 | 1.1–1.5 | No cut; clip 2 rises to 1.36. |
| FastH3 v2 int8 | 0.97 | **36 at clip 2**, then 1.4–1.6 | No burn, but clip 2 cut to a closer framing. |
| FastH3 v2 int8, anti-burn LoRA 0.3 | 0.92 | **36 at clip 2**, then 1.3–1.5 | The same cut. |
| FastH3 v2 int8, anti-burn LoRA 0.5 | 0.86 | **37 at clip 2**, then 1.3–2.1 | The same cut. |
| FastH3 v2 int8, res_multistep | 0.95 | **39 at clip 2**, then 1.5–1.8 | The same cut with the examples' sampler. |
| FastH3 v2 int8, res_multistep, another seed | 0.90 | **45 at clip 2**, then 1.4–2.8 | The same cut; the 2.8 is a hand gesture. |

Each row is one render of this chain; differences of about 0.1 can come from the seed alone. The first three FastH3 v2 renders share clip 1 and the seed (the LoRA only reaches continuing clips), so their cuts count as one; the two res_multistep renders each made their own clip 1, so the cut was seen after three different clip 1s. Every row used euler at 8 steps except the two res_multistep rows, the sampler the Story Studio examples use for FastH3 v2 (same 8 steps and scheduler). On a 24 GB GPU a continuing clip took about 1 min 40 s on the int8 files and 2 min 40 s on the 40 GB bf16 file, which does not fit and streams from system memory.

## Context noise

Tick **Context noise** in the Studio ([below](#in-the-studio)), or add `"context_noise": true` to the Timeline JSON (or send it through the [API](../automation/api.md)). For each continuing clip, the carried frames are decoded, given seeded noise that fades from strong at the start of the overlap to none at its last frame, and encoded again; only the difference the noise makes is added to the original carried latent, so the VAE's own round-trip error is not carried forward. The carried frames stay frozen while H3 samples; audio is unchanged. It costs one decode and two encodes of the overlap per continuing clip.

## Guide at the first new frame

A continuing clip normally uses the previous clip's last frame as a guide at its first new frame, so the pose does not reset. In moving shots this produces a short hitch: about three nearly identical frames at the join, which the check reports as *Holds still: 3 frames at the join.* Unticking **Guide from the last frame** in the Studio (`"continuation_guide": false`) removes the guide and the hitch; in calm shots the join then moves a little more. It is a per-Timeline setting; the default keeps the guide.

## H3 Sigmas Tail

A node for your graph (`BasicScheduler → H3 Sigmas Tail → the sampler's sigmas`, with the Timeline's `segment` connected so clip 1 is unchanged). It raises the last noise levels before zero, so the final step of a distilled model settles less fine detail. See [Nodes](../reference/nodes.md#h3-sigmas-tail).

## H3 Continuation Model

Routes continuing clips (and bridges) to a different model, for a LoRA trained for continuations. The public H3 Anti-Burn LoRA did not help on FastH3 int8 and cut to a close-up at 0.5 ([first table](#what-was-measured)). On MiniMax's REF2VA model with the turbo LoRA, the base its authors tested it on, 0.5 caused no cut and kept later clips from climbing ([The model matters most](#the-model-matters-most)), though that model burns little without it. On FastH3 v2 it did not change that model's cut at the first join.

It also offers opt-in Veda-compatible **Context-Contrastive Spatio-Temporal Guidance (STG)** (`stg_scale > 0`, default `0.0` off) for CFG=1 distilled H3: during early structural steps (`stg_start = 0.10` to `stg_end = 0.38`, ~2 of 8 steps on DiT `double_block` `stg_blocks = "28"`), `stg_mode = "context_contrast"` contrasts the clean prediction against a sub-pass whose inherited prefix hidden tokens are pooled to their spatiotemporal mean (plus `"temporal_skip"` and `"hybrid"` modes), rescaling velocity variance per phase/channel and leaving frozen carried prefix tokens untouched (`carryErr = 0.0`). See [Nodes](../reference/nodes.md#h3-continuation-model).

## In the Studio

**Project settings → Long continuing chains** holds these Timeline settings.

| Control | Timeline key | Default |
| --- | --- | --- |
| **Context noise** | `context_noise` | off |
| **Guide from the last frame** | `continuation_guide` | on |
| **Audio continuation** | `audio_continuation` | `freeze` |
| **Audio feather**, in ticks of 25 ms | `audio_feather` | 0 |
| **VAE round-trip calibrator** | `vae_calibrator_strength` | 0 |
| **Split @video1 across clips**, one per reference video | `video_slices` | off; see [References](../build/references.md) |

They apply to every continuing clip; a split video applies to every clip that mentions it. Changing **Context noise**, **Guide from the last frame**, **Audio continuation**, **Audio feather**, or **VAE round-trip calibrator** marks affected clips as changed until they render again. A split changes only the video frames and sound those clips receive, which the Studio cannot see before a run: clips already rendered still show as rendered, and **Run** in the graph renders them again, one clip per run.

**VAE round-trip calibrator** (`vae_calibrator_strength`, `0.0–1.0`, default `0.0`) applies the bundled `H3LatentRoundtripCalibrator` strictly once at encode time on `H3C_Timeline` pixel re-encodes (composited tail carries, bridges, GPU flatten with prefix preservation, multi-chunk imported clips on assembled latents, and off-grid windows) while leaving clean native DiT clips, first-generation external `@image*`/`@video*`/guide encodes, paired differential `context_noise`, and decode/export paths raw. The legacy `vae_calibrator_strength` inputs on `H3C_ExportContinuousLatent` and `H3C_ContextAVDecode` are kept for workflow compatibility and ignored with a warning.

**Audio continuation** defaults to **`freeze`** (the carried audio stays frozen in the target latent; **Audio feather** lets its last 0–16 ticks regenerate smoothly). Switch to **`guide`** (`"audio_continuation": "guide"`) when continuing clips introduce external `@audio*` references, voice clips, or uploaded audio lanes: video carry stays frozen (`carryErr = 0.0`), while target audio stays free (`audio_mask = 1.0`) and is conditioned via H3's native `cond_audio` keyframe so new voices/music do not collide with a frozen audio prefix. **Audio feather** is ignored in `guide` mode.

### Continuity weight status badges in Studio

When Studio loads the LoRA library via `GET /h3c/loras`, the server attaches a `continuity_weights` array from `h3_continuity/weights/manifest.json` reporting on-disk availability, SHA-256 verification (`sha256_verified`), `compatible_nodes`, and `external_status` (including `"local_installed"` when an external LoRA without a manifest SHA-256 is detected locally in `ComfyUI/models/loras/`). Studio displays these status badges in three places:

- **Project settings → Long continuing chains:** Shows a status badge beside **VAE round-trip calibrator** for `h3_vae_roundtrip_calibrator_v1.safetensors`: **`Verified`** (installed in `h3_continuity/weights/` and SHA-256 matched), **`Unverified`** (present on disk, SHA-256 mismatch), or **`Missing`**.
- **Clip Continuity → LoRA overrides:** Each matching continuity LoRA row displays an inline badge, and a **`Continuity weights:`** chip strip below the list summarizes the `dit_lora` catalog (`Seam LoRA` and `Anti-burn LoRA`) with hover tooltips showing file size, SHA-256 / `local_sha256`, and `compatible_nodes`.
- **Bulk Inspector → Shared LoRAs:** Displays the same inline continuity LoRA verification badges on shared LoRA rows across multi-selected clips.

| Badge | Meaning |
| --- | --- |
| **`Verified · Router`** / **`Verified · Continuation only`** | Installed and SHA-256 verified against `h3_continuity/weights/manifest.json`. `Router` indicates `H3C_ClipLoraRouter` compatibility. |
| **`Local · Router`** / **`Local · Continuation only`** | External weight found locally in `ComfyUI/models/loras/` with `external_status: "local_installed"` (no manifest SHA-256 recorded yet; hover tooltip shows the computed `local_sha256` prefix). |
| **`Unverified · Router`** / **`Unverified · Continuation only`** | Present on disk, but SHA-256 did not match `manifest.json`. |
| **`Bundled · Not in models/loras`** / **`Not in models/loras`** | Available on disk (for example bundled in `h3_continuity/weights/`), but not installed in `ComfyUI/models/loras/` for per-clip `lora_overrides`. Bundled Seam LoRA is driven by `H3C_LearnedContinuity`'s `seam_lora_strength` unless copied to `ComfyUI/models/loras/`. |
| **`External · Not installed`** | External weight (`unpublished` or missing from `ComfyUI/models/loras/`). Train with its YAML recipe (such as `configs/training/antiburn_universal_lora.yaml`) and copy the `.safetensors` file into `ComfyUI/models/loras/`. |
| **`Missing`** | Bundled weight is missing from `h3_continuity/weights/`. |

To train custom weights, install external LoRAs into `ComfyUI/models/loras/`, or verify `manifest.json`, see [Training and continuity weights](training-and-weights.md).

## H3 Scene Memory LoRA

For multi-scene timelines (`Scene A -> Scene B -> Scene A`) that return to earlier locations or setups without spending extra reference tokens, wire **`H3C_SceneMemoryLoRA`** between your model chain and `H3C_ContinuityProtection` / the guider (`model` + `segment` -> `model`). On each newly rendered scene root, it performs fast online Rectified-Flow test-time low-rank adaptation (`rank = 4`, `steps = 6`, `blocks = "24-44"`, `targets = "attn"`, `spatial_crop = 24`) with all base DiT weights frozen (`O(1)` VRAM, FP8/INT8/BF16-safe FP32 hooks), caches the adapter atomically under `<sequence>/scene_anchors/*.safetensors`, and automatically hot-swaps matching scene anchors on continuations, same-scene cuts, and Story Bible `schedule.place` returns while passing Clip 1 and fresh unrendered roots through untouched. Set `lora_path` to load an exported Scene LoRA directly across projects. See [Nodes](../reference/nodes.md#h3-scene-memory-lora).

## H3 Learned Continuity and Seam Latent Polish

Two first-class ComfyUI V3 nodes expose the bundled Colab-trained `.safetensors` continuity suite (`h3_continuity/weights/`, also wired in `examples/default_workflow_v3.1.0_rc1_continuity.json`):

- **H3 Learned Continuity (`H3C_LearnedContinuity`):** Wraps the connected Video `VAE` in `CalibratedVAEWrapper` (`h3_vae_roundtrip_calibrator_v1.safetensors`, `calibrator_blend = 1.0`, bypassing single-frame `T < 2` encodes so still guides stay untouched) to compensate cumulative multi-hop 24-channel encode blur and CIELAB drift, and patches `model` with the Rank-4 H3 DiT seam-continuity LoRA (`h3_seam_continuity_lora_v1.safetensors`, `seam_lora_strength = 0.65`, `seam_scoped = true` keeping Clip 1 bit-identical).
- **H3 Seam Latent Polish (`H3C_SeamLatentPolish`):** Placed post-sampler ahead of `H3C_DiskCache` / `H3C_SaveSegment`, runs three carry-safe polishers while keeping all frozen carried video tokens (`:ctx_tok`), ending pins, spatial-lock pixels, and carried 40 Hz audio ticks bit-identical (`carryErr = 0.0`): the bundled `H3SeamTransitionAdapter` (`seam_adapter_strength = 0.60`), the 5-token Phase-0 pulse notch & zero-phase RTS photometric deflicker (`deflicker_strength = 0.35`, operating strictly in the 3D linear-RGB subspace), and the 40 Hz BigVGAN audio latent drift stabilizer (`audio_stabilizer_strength = 0.50`).

See [Nodes](../reference/nodes.md#h3-learned-continuity-colab-weights), [H3 Seam Latent Polish](../reference/nodes.md#h3-seam-latent-polish), and [Training and continuity weights](training-and-weights.md).

## Long-horizon sampling controls (RIFLEx, FreeNoise, and Soft-Prefix)

Three opt-in sampling controls target ultra-long windows and multi-hop chains (all off by default for exact v3.0.x pass-through):

- **`riflex_extrapolation` (`H3C_ContextWindows`):** Set `riflex_extrapolation = "auto"` (or `"on"`) when sampling single windows longer than H3's 362-frame native training horizon to apply RIFLEx intrinsic temporal RoPE frequency extrapolation without periodic motion looping.
- **`freenoise_window` (`H3C_Sequence` / `H3C_ContextWindows.freenoise`):** Phase-stratified (`t % 5`) local noise window rescheduling that preserves H3's `(1, 4, 4, 4, 4)` temporal phase structure while keeping background texture coherent across 30–60+ second continuations.
- **`soft_prefix_sigma` & `soft_prefix_tail_tokens` (`H3C_Continue` + `H3C_ContinuityProtection`):** Setting `soft_prefix_sigma` in `(0.0, 0.08]` (typically `0.02–0.05` over the last `soft_prefix_tail_tokens = 3` carried tokens) applies CausVid-style monotone tail-ramped prefix micro-uncertainty during denoising paired with the 21-D orthogonal nullspace drift damper inside `H3C_ContinuityProtection`, while `H3C_SaveSegment` unconditionally restores the exact original carried prefix before save (`carryErr = 0.0`).

## Continuous latent export & Halo AV decode

ComfyUI's stock `VAEDecodeAudio` normalizes every clip independently by `max(1.0, std * 5.0)`, causing clip-to-clip loudness shifts and BigVGAN tick-0 boundary pops, while decoding each clip's video separately forces pixel-space seam blending. Two opt-in graph nodes solve both without modifying your saved segment takes or bundled workflows:

- **H3 Context AV Decode (`H3C_ContextAVDecode`):** Drop-in single-clip decoder for `H3 Save Segment` (`video_output = "full_clip"`, default) that decodes audio with chunked overlap-discard BigVGAN Halo (`core_ticks = 256`, `halo_ticks = 40` = 1.0 s lookback from the previous saved clip) and native **`raw`** BigVGAN gain so live single-clip renders have zero boundary pops and match continuous master export loudness. Switch `video_output = "new_frames_only"` for lightweight previews that skip dead carried `ViT3DDecoder` chunks (`1` chunk on `39f`, `4` on `90f`, `7` on `141f`).
- **H3 Export Continuous Latent (`H3C_ExportContinuousLatent`):** Partitions saved native segments into contiguous same-scene runs at `cut` / lineage / resolution boundaries, stitches video (`5k+2`) and audio (`40 Hz` with adaptive 4-tick raised-cosine crossfade whenever overlaps diverge), streams Video VAE chunks directly into PyAV H.264/HEVC MP4 in **O(1) RAM** (supporting both standard `ViT3DDecoder` and `Sol-H3-VAE` `NonCausalViT3DDecoder` with automatic VRAM-bounded super-window fallback), decodes audio via chunked BigVGAN Halo with A/V clock rate-matching (`raw` default or single film-wide `film_std5`), and joins scene cuts with 0-frame video cuts and zero-latency audio de-click. Writes `<name>_continuous.mp4` without touching `manifest.json` or `<name>_full.mp4`. Use Studio's standard pixel export when you need upscaling, 48/72 fps interpolation, HDR 10-bit, multi-track compositing, or unflattened layers/bridges/patches.

H3 Sigmas Tail, H3 Context AV Decode, and H3 Export Continuous Latent are graph nodes, so they have no toggle here.
