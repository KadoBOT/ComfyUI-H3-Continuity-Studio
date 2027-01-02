# Long continuing chains

Each continuing clip copies the end of the clip before it and adds its own small errors on top. Over many clips this compounds: skin, fabric, and backgrounds get crisper and more etched ("burn"), the way a photocopy of a photocopy gains contrast. The [continuity check](check.md) measures it as texture drift (for example, *Drift: 104% grainier than box 1*).

These controls are experimental and off by default. On our six-clip benchmark chain (FastH3 omniref 8-step int8 at 960 × 544), the choice of base model changed burn more than any single knob: see [The model matters most](#the-model-matters-most).

## H3 Continuity Protection

Add this optional graph node to stop progressive darkening, warm/green colour burn, saturation creep, shadow crush, and edge-halo ringing across both continuing clips and same-scene visual-memory cuts. It works natively with both **Veda Sparse Attention** and ComfyUI's dense attention with no external pack or extra model.

### Clean-anchor protection flow

```mermaid
flowchart LR
    A["H3 Timeline<br/>segment + latent"] --> B["Resolve Clean Scene Root<br/>(same-scene anchor, never crosses<br/>plate change or fresh flashback)"]
    B --> C{"Clip Type?"}
    C -->|"Continue / Visual-Memory Cut<br/>/ Visual Chunk Patch / Generative Extend<br/>/ Anchored Bridge & Video Layer"| D["Protected Sampling Loop<br/>• Phase-aware x0 & memory stats<br/>• Dual-scale flat_mask HF damping<br/>• DiT Feature Guard (Veda-safe)<br/>• Optional tail_noise_aug"]
    C -->|"Fresh Clip / Flashback /<br/>Audio Patch / GPU Flatten /<br/>Replacement / Unanchored Bridge or Layer"| E["Bit-Exact Pass-Through<br/>(keeps existing Disk Cache hits)"]
    D --> F["Restore Carried Prefix &<br/>Frozen Ends (carryErr = 0.0)"]
    F --> G["H3 Save Segment<br/>(verifies protection receipt)"]
    E --> G
```

### Wire it once

```text
Chosen sampling model ──> H3 Continuity Protection model ──> guider model
H3 Timeline latent ────> H3 Continuity Protection latent ──> sampler latent
H3 Timeline segment ───> H3 Continuity Protection segment ─> Save Segment segment
Sampler output (normal or denoised) ──────────────────────> Save Segment latent
```

Use the node's **returned segment** for Save Segment. Carried video/audio and any frozen ending frames stay bit-identical before decode and save (`carryErr = 0.0`). Save rejects any output that did not complete the matching protected sampling pass before moving takes or writing files.

### Protection mechanisms

- **Phase-aware H3 channel matching:** MiniMax H3 packs 1-frame tokens (`t % 5 == 0`) and 4-frame tokens (`t % 5 != 0`) with distinct distributions. Protection measures `(mean, std, 3×3 & 5×5 high-pass RMS, 3D linear RGB p95 & y_p15)` per phase on the clean scene root and pulls generated tokens (`u <= 0.75` at `strength`, tapering to `0.5 * strength` at the final step) plus `video` / `video_audio` memory references toward those stats. Still `@image*` references and keyframes stay untouched.
- **Edge-preserving dual-scale soft-knee HF & contrast clamping:** Per-channel std is upper-clamped (`min(cur_std, anc_std)`), while high-frequency overshoot is damped across both **3×3 fine grain** and **5×5 mid-scale blotch** bands using a C1 `tanh` soft-knee weighted by a gradient-based **`flat_mask`** (`0.25` on crisp edges → `1.0` on flat regions) with exact per-frame spatial mean cancellation.
- **Zero-VAE 8×8 RGB framing matcher:** Same-shot continuations match the carried seam frame's 8×8 low-frequency linear RGB signature against 12-token windows of the clean scene root (with an exit-tail tie-break so stationary scenes stay deterministic while camera orbits pick framing-matched anchor stats). Visual-memory cuts and post-cut continuations anchor to the root's full played tokens.
- **Veda-compatible DiT Feature Guard (`feature_guard`, default `0.55`):** Attaches via ComfyUI's `double_block` hook on mid-late DiT blocks (`26, 29, 32, 35, 38, 41, 44, 47`) before attention, so it works identically on **Veda Sparse Attention** and native dense attention with zero extra SDPA passes or NFE. Applies tapered 3×3 spatial HF damping strictly to carried prefix hidden tokens (`1.0×` oldest → `0.35×` seam-adjacent), leaving generated, text, and audio tokens untouched (`0` disables).
- **Opt-in zero-VAE `tail_noise_aug` (default `0.0`, range `0.0–0.30`):** Injects tapered in-loop Flow-Matching noise (`1.8×` oldest → `0.2×` seam-adjacent) into carried prefix tokens inside `WrappersMP.DIFFUSION_MODEL` with an honest per-token timestep mask (`1 - eff_sigma_t`) while keeping outer carried frames bit-exact (`carryErr = 0.0`). Try `0.04–0.10` if long chains develop sluggish motion.

### Protection modes (`strength` default `0.70`, `0` disables)

| `mode` | What it anchors | Best used for |
| --- | --- | --- |
| **`full`** *(default)* | Aligns 24-channel mean, upper std, and dual-scale HF. | General continuing chains and same-scene visual-memory cuts. |
| **`photometric`** | Anchors only **3D linear RGB** highlight (`p95`) and dark-shadow floor (`y_p15`, `< 25%` luminance) via Tikhonov pseudoinverse, leaving 21 geometry/motion channels untouched and auto-gating off across large scene shifts (`[0.22, 0.42]`). | Gentler seam luminance steps or pure highlight/shadow anchoring on cuts. |
| **`contrast_only`** | Keeps free mean exposure unpulled while capping contrast and dual-scale HF overshoot. | Dark-into-bright camera pans where overall exposure should shift naturally. |
| **`wavelet_ot`** | 2-level 2D Haar wavelet pyramid (`LL2`, `L2`, `L1`): aligns `LL2` midtones (`[p10..p85]`) via 16-direction 3D linear RGB Sliced-Wasserstein OT (with per-token 1D Wasserstein barycenter interpolation toward ending anchors whenever `segment.ending_video` is present, such as bridges, dual-end patches, and loop-to-start clips), equalizes radial corner vignette creep (`r > 0.75` vs `r < 0.45`), and damps `HH1` diagonal checkerboard crackle while keeping `LH1`/`HL1` edges crisp. | Stubborn corner vignette creep or diagonal checkerboard texture burn. |

### Compatibility, Context Windows, and Disk Cache

- **Turn off old Context noise first:** Context noise is a separate pixel-noise treatment and cannot be combined with this node.
- **What stays protected vs passes through:**
  - *Protected:* Continuing clips, `ctx = 0` visual-memory cuts (`scene`, `selected`, `cast`), visual chunk patches (`ai_chunk` / `keyframe_chunk`, anchored directly to the host clip's own base segment latent), bidirectional **Generative Extend** runs (`head` and `tail` via `generative_extend_source_info`: reuses a ready upstream scene root when available or falls back to the saved `prior_entry` as a `same_shot=True` anchor; head extends run in `mode="generative_extend_head"` with `has_prefix_pin=False`, `context_noise=False`, and late capstone suppression; tail extends normalize `cut_memory` to `continuation`), and bridges (`insert`, `flf2va`, `edit`) or video layers with a resolved clean native anchor (cross-scene bridges auto-switch `mode = "full"` → `"photometric"`, while explicit `"wavelet_ot"` stays `"wavelet_ot"`).
  - *Pass-through unchanged:* Arm D audio-only patches (`audio_patch`), GPU Flatten passes (**Flatten clip**), fresh clips (`box 1` or `new_scene` + `memory='off'` flashbacks), imported clips (or takes without native H3 latents, which skip protection on Generative Extend), authored `plate_changes`, `replacement` clips, and unanchored or imported bridges and layers.
- **Context Windows (`on_context_windows = "auto"` default):** Coordinates with **H3 Context Windows** (and ComfyUI's native `MiniMaxH3ContextWindows`) in either wiring order. Single-window clips run full protection; multi-window continuing, spatially masked, and `cut_memory` (`strength > 0`) clips run **windowed protection** (full-tensor `post_cfg` `x0` and `h3c_memory` stabilization, window-aware `feature_guard`, `tail_noise_aug`, `seam_adapter`, and exact restoration; skips only `attention_balance`). Set `on_context_windows = "error"` to reject Context Windows with `ValueError`.
- **H3 Disk Cache:** Active protection settings and the clean scene-root anchor stamp/digest are hashed into the cache key, and Save validates the serialized protection receipt against live settings and disk anchor. Pass-through runs keep existing cache hits regardless of protection parameter edits. Adding or toggling this node does not mark old takes outdated automatically—use **Regenerate** on affected clips. See [the node reference](../reference/nodes.md#h3-continuity-protection) and [first-pass cache](../output/first-pass-cache.md#continuity-protection).

### Verified results

Single-variable ablations on isolated ComfyUI (`8189`, RTX 5090 Laptop) confirmed that v2 `mode = "full"` + `feature_guard = 0.55` flattened the 12-clip Veda lightness slope **31×** (`-0.562` → **`-0.018 L*/clip`**), cut Clip 12 `ΔE76` from `5.85` → **`2.29`**, halved late-chain shadow crush (`12.89%` → **`6.53%`**), kept `carryErr = 0.0`, and added **`~0%` latency overhead**.

??? note "Full 2026-12-21 v2 ablation log (4 fixtures)"
    See the [full 2026-12-21 ablation report](https://github.com/KadoBOT/ComfyUI-H3-Continuity-Studio/blob/main/docs/research/2026-12-21-long-chain-protection-v2-results.md):

    - **12-clip continuous `same_shot` Veda stress chain (`orbit_01`–`orbit_12`, 11 sequential 39f-carry hops, Veda + Ref2VA INT8 + 8-step Turbo):** Adding `feature_guard = 0.55` on top of v2 `mode = "full"` flattened the lightness slope **31×** (`-0.562` → **`-0.018 L*/clip`**), cut Clip 12 `ΔE76` from `5.85` → **`2.29`** (`L* = 31.41` → **`38.85`**), halved late-chain shadow crush (`12.89%` → **`6.53%`**), lowered crackle on **11/11** hops, eliminated Clip 12 mid-band texture burn (`1.115x` → **`0.964x`**), preserved optical flow (`0.695` vs `0.642`), kept `carryErr = 0.0`, and measured **`~0%` latency overhead** (`135.1s` vs `137.1s`/clip). The 8×8 RGB framing matcher dynamically tracked the orbit between `anchor_offset = 15` (bright window) and `0` (opening wall).
    - **5-clip Stellar Jett Veda chain (`b002`–`b005`):** v2 `mode = "full", feature_guard = 0.55` improved `ΔE76` to **`0.38 / 0.25 / 0.48 / 0.60`** (mean `0.43` vs v1 DP5 `0.96`), cut `b004` `8–32px` overshoot nearly in half (`1.164x` → **`1.088x`**), and kept `carryErr = 0.0`. `mode = "photometric"` (matched `fg = 0.55`) reduced `b003`/`b004` seam `bMAE` (`1.47 / 1.46` vs `2.42 / 2.62`) but drifted further in midtone `L*` (`dE76` mean `3.20`; `2.92` at `fg = 0.0`), keeping `"full"` as default. Opt-in `tail_noise_aug = 0.06` boosted continuation motion (`flow 0.69 → 1.01`) with a mild `b004` texture rise (`1.202x`), keeping `0.0` as default.
    - **`b011` `ctx = 0` cut & `b009` flashback pass-through:** Both `"full"` (`ΔE76 = 0.88`) and `"photometric"` (`ΔE76 = 0.66, flow = 1.53`) cleared the `<= 1.5` cut-rescue gate with zero edge halos; `b009` passed through untouched (`prot = no`) and preserved `H3C_DiskCache` hits (`115.4s → 7.5s`) even after changing `mode`, `feature_guard`, and `tail_noise_aug`.
    - **Observatory Clip 2 pan (`Singularity V3 + Turbo Fusion 8-step`, native dense, 31 common wall frames):** `mode = "full"` matched `mode = "contrast_only"` tracked wall luminance (`70.22` vs ref `78.0`; `wall_dE = 4.90` vs `4.11`), while `feature_guard = 0.55` again lowered crackle and shadow crush with zero latency penalty.

??? note "2026-11-25 v1 baseline benchmark log"
    Tested on isolated ComfyUI (`8189`) matching production **Veda Sparse Attention + Ref2VA INT8 + 8-step Turbo Fusion LoRA** on *"Stellar Jett - Heavy Things Fall Up"* (`generation_64933481474b4b2abef0f94d0afaff08`), and native dense **10Eros beta7** on the [DP2 wall-onset fixture](https://github.com/KadoBOT/ComfyUI-H3-Continuity-Studio/blob/main/docs/research/2026-11-17-wall-darkening-onset.md):

    - **Sequential 5-clip Veda chain (`Clips 2 → 3 → 4 → 5`, `mode="full", strength=0.70`):** Unprotected baseline drifted from `Clip 1` (`L* = 35.80`) down to `L* = 31.07 → 28.65 → 29.19 → 24.92` (`ΔE76 = 4.73 → 7.23 → 6.71 → 10.98`, shadow crush up to `25.8%`). Protection held `L* = 34.74 / 34.84 / 35.62 / 34.34` (**`ΔE76 = 1.09 / 0.98 / 0.28 / 1.47`**), preserved motion (`flow = 0.80 / 0.61 / 0.55` vs baseline `0.66 / 0.46 / 0.41` on Clips 2–4), and kept carried overlap error at `0.0`.
    - **Degraded `ctx=0` cut-memory rescue (`Clip 11`, anchored via `b010 → b007 → b001`):** Reduced `ΔE76` from **`8.31` → `1.35`** (`L* = 27.89 → 34.49`, `sat = 0.277 → 0.181` vs Clip 1 `0.191`, `crush = 15.7% → 10.2%` vs Clip 1 `10.5%`, `flow = 0.71` vs Clip 1 `0.72`) and removed baked edge halos (`s065_ref1`).
    - **Fresh scene flashback pass-through (`Clip 9`, hospital, `new_scene=true, memory='off'`):** Passed through untouched (`L* = 20.18` vs original `19.97`, `b* = -4.02` vs `-4.03`, `ΔE76 vs orig = 0.21`).
    - **DP2 10Eros wall-onset pan (`Clip 2`, `mode="contrast_only", strength=0.70`):** Improved tracked common-frame wall luminance to **`75.71`** (vs `73.82` baseline and `74.68` original PR #94; reference `78.10`) with preserved motion (`flow = 0.461` vs `0.453` baseline) and `0.0` overlap error. Visual details and earlier negative results for `attention_balance=20` are in the [2026-11-25 fix report](https://github.com/KadoBOT/ComfyUI-H3-Continuity-Studio/blob/main/docs/research/2026-11-25-overtime-degradation-fix.md).

!!! info "Protection vs Visual Memory"
    Visual memory serves a different purpose: if a prop leaves the camera view, choose **Selected** memory from a moment that clearly shows it and label the details to retain. Automatic Same-scene memory may not clearly cover every object, and Continuity Protection is not an object-permanence guarantee.

### Prompt hygiene for long chains (CFG=1 turbo)

Distilled/turbo H3 workflows run under `BasicGuider` (`CFG=1`) with **no negative prompt**, so every aesthetic keyword in the shared prompt or `bible.style` acts purely as a positive prior on every clip:

- **Avoid unsolicited analog/film triggers:** Words like `35mm`, `16mm`, `anamorphic`, `film grain`, `vignette`, `vintage`, `crackle`, or `lens flare` invite spontaneous per-clip corner darkening and smooth-area grain that second-pass upscalers amplify. Describe a clean full-frame image with even edge-to-edge illumination unless you deliberately want analog FX.
- **Lock exposure and lighting across same-scene clips:** Repeat the exact light sources, direction, colour temperature, and exposure level across continuing clips rather than varying lighting adjectives per clip.
- **Carry motion through continuing exits:** Do not instruct a continuing clip to stop or hold its final pose unless a pause is desired; match framing scale, camera speed, and subject cadence across `cut=false` joins.

### Attention balance

Experimental. Clean anchors alone can still leave a chain slowly darkening because each new clip attends far more to held carried frames than to a single clean anchor.

- **How it works:** `attention_balance` shifts the split between clean anchors and held carried frames without touching prompt, reference, audio, or new-frame attention. **`1` leaves attention unchanged** while the node's other protection stays active (Geiru's own default is `20`).
- **Blocks:** `attention_blocks` (default `31-33, 36-44, 47`) chooses transformer blocks as numbers and ranges; invalid indices fail before sampling.
- **Requirements & trade-offs:** Requires **native attention** (Veda sparse attention can bypass the hook) and a PyTorch SDPA backend supporting unequal Q/K and V dimensions (memory-efficient attention works; CUDA Flash attention does not). Each balanced block runs three attention passes instead of one, and strong values can dampen motion or pull pose/framing—raise in small steps and compare motion as well as colour.

??? info "Credits and upstream developments"
    The clean keystone/capstone and late-locking ideas are credited to **roycho87's [Geiru Context Suite](https://github.com/roycho87/geiru_context_suite)**. Sampler-synchronized context noise is credited to **ethanfel / Lumifel** and [H3 Context Loop](https://github.com/ethanfel/ComfyUI-MiniMaxH3-Context-Loop), whom Geiru also credits. The v2 DiT Feature Guard, edge-preserving `flat_mask` + dual-scale `3×3 & 5×5` soft-knee HF damping, zero-VAE `8×8` RGB framing matcher, 3D linear RGB photometric subspace anchoring, and in-loop tapered Flow-Matching `tail_noise_aug` are adapted from **knoic's [ComfyUI-MiniMaxH3-PrefixStream](https://github.com/knoic/ComfyUI-MiniMaxH3-PrefixStream)** (v2.5.0, MIT). This is an independent native implementation using ComfyUI APIs; Geiru's GPL-3.0 code is not vendored here.

    The attention balance follows Geiru's **Keystone Attention** (reviewed at commit [099da1b](https://github.com/roycho87/geiru_context_suite/commit/099da1be92f2da22a775076a0d533d29b4d97268)), based on **ckinpdx's [Carry Attention](https://github.com/ckinpdx/ComfyUI-MMH3Tools)** in ComfyUI-MMH3Tools. Our version is written independently on ComfyUI's attention override; Geiru's own node expects Geiru-specific latent metadata and is not a drop-in after ours. Multi-window clips under `on_context_windows = "auto"` run full-tensor `post_cfg` `x0` and `h3c_memory` stabilization alongside window-aware prefix hooks (`feature_guard`, `tail_noise_aug`), `seam_adapter`, and exact restoration (skipping only `attention_balance`).

## What was measured

The historical measurements below concern the older settings named in each row, not H3 Continuity Protection. Texture is finest-detail energy against clip 1 (`1.00` = no change); a "jump" is the largest frame-to-frame change at a join.

??? note "Legacy settings comparison table (FastH3 omniref 8-step int8)"
    | Setting | Clip 6 texture | Joins | Result |
    | --- | --- | --- | --- |
    | None (default) | 2.04 | 2.5–4.2 | Burn builds steadily. |
    | `context_noise` | **1.75** | 2.6–3.2 | Much less burn; same framing; about 10% slower per continuing clip. |
    | H3 Sigmas Tail, 3 steps, 0.5 | 1.93 | 2.4–3.2 | A little less burn. |
    | `context_noise` and Sigmas Tail together | **1.67** | 2.7–3.3 | The least burn of all; same framing. |
    | `continuation_guide: false` | 2.19 | 4.1–5.8 | Removes a hitch in moving shots. |
    | Anti-burn LoRA 0.5 via H3 Continuation Model | (1.77) | **59 at clip 2** | Cut to a close-up at the first join; rejected. |
    | Anti-burn LoRA 0.3 | 1.99 | 2.5–3.2 | No measurable effect on FastH3 int8. |

## The model matters most

MiniMax's REF2VA model (`minimax_h3_ref2va_pruned_int8_convrot` and `bf16`) with the ref2v turbo LoRA burned far less than `fasth3_omniref_8step_pruned_int8_convrot` in both precisions—the difference comes from the model, not from int8.

FastH3 v2 (`fastvideo_fasth3_8step_v2_pruned_int8_convrot`) did not burn (clip 6 texture `0.97`), but in every tested render clip 2 cut to a closer framing one frame after the first join whenever clip 1 opened wider than the prompt's framing. On FastH3 v2, inspect the first join of a long chain.

??? note "Model and anti-burn LoRA comparison table (11 runs)"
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

    Each row is one render of this chain (differences of ~0.1 can come from seed alone). Every row used `euler` at 8 steps except the two `res_multistep` rows. On a 24 GB GPU a continuing clip took ~1 min 40 s on int8 and ~2 min 40 s on the 40 GB bf16 file (streaming from system memory).

## Legacy & optional graph controls

### Context noise

Tick **Context noise** in Studio ([below](#in-the-studio)) or set `"context_noise": true`. Carried frames are decoded, given seeded noise fading to zero at the final frame, and re-encoded; only the noise delta is added to the original carried latent so VAE round-trip error does not accumulate. Audio is unchanged; costs one decode and two encodes of the overlap per continuing clip.

### Guide at the first new frame

Continuing clips normally use the previous clip's last frame as a guide at the first new frame so the pose does not reset. In moving shots this can cause a ~3-frame hitch (*Holds still: 3 frames at the join*). Unticking **Guide from the last frame** (`"continuation_guide": false`) removes the guide and the hitch.

### H3 Sigmas Tail

Wire `BasicScheduler → H3 Sigmas Tail → sampler sigmas` (with the Timeline's `segment` connected so clip 1 stays unchanged). Raises the last noise levels before zero so the final step of a distilled model settles less fine detail. See [Nodes](../reference/nodes.md#h3-sigmas-tail).

### H3 Continuation Model

Routes continuing clips (and bridges) to a separate model or continuation LoRA. Also offers opt-in Veda-compatible **Context-Contrastive Spatio-Temporal Guidance (STG)** (`stg_scale > 0`, default `0.0` off) for CFG=1 distilled H3: during early structural steps (`stg_start = 0.10` to `stg_end = 0.38` on DiT `double_block` `stg_blocks = "28"`), `stg_mode = "context_contrast"` contrasts the clean prediction against a sub-pass with pooled prefix tokens (`"temporal_skip"` and `"hybrid"` also available), leaving frozen carried prefix tokens untouched (`carryErr = 0.0`). **H3 Clip LoRA Router** (`H3C_ClipLoraRouter`) exposes the same STG inputs (`stg_scale`, `stg_mode`, `stg_blocks`, `stg_start`, `stg_end`). See [H3 Continuation Model](../reference/nodes.md#h3-continuation-model) and [H3 Clip LoRA Router](../reference/nodes.md#h3-clip-lora-router).

## In the Studio

**Project settings → Long continuing chains** holds these Timeline settings:

| Control | Timeline key | Default | Notes |
| --- | --- | --- | --- |
| **Context noise** | `context_noise` | off | Turn off when using **H3 Continuity Protection**. |
| **Guide from the last frame** | `continuation_guide` | on | Untick to remove brief join hitches in moving shots. |
| **Audio continuation** | `audio_continuation` | `freeze` | Switch to **`guide`** when continuing clips introduce external `@audio*` references, voice clips, or uploaded audio lanes so video stays frozen (`carryErr = 0.0`) while audio regenerates via `cond_audio` (`audio_feather` is ignored in `guide` mode). |
| **Audio feather**, in 25 ms ticks | `audio_feather` | `0` | Lets the last `0–16` carried audio ticks regenerate smoothly in `freeze` mode. |
| **VAE round-trip calibrator** | `vae_calibrator_strength` | `0` | Range `0.0–1.0`. Applies `H3LatentRoundtripCalibrator` strictly once at encode time on pixel re-encodes (composited tail carries, bridges, GPU flatten, multi-chunk imports, off-grid windows) while leaving clean native DiT clips and decode/export paths raw. |
| **Split @video1 across clips** | `video_slices` | off | One slice per reference video; see [References](../build/references.md). |

Changing **Context noise**, **Guide from the last frame**, **Audio continuation**, **Audio feather**, or **VAE round-trip calibrator** marks affected clips as outdated until they render again.

### Continuity weight status badges in Studio

When Studio loads the LoRA library via `GET /h3c/loras`, the server attaches a `continuity_weights` array from `h3_continuity/weights/manifest.json` reporting on-disk availability, SHA-256 verification (`sha256_verified`), `compatible_nodes`, `recipe`, `download_url`, `storage_note`, and `external_status` (including `"local_installed"` when an external LoRA without a manifest SHA-256 is detected locally in `ComfyUI/models/loras/`). Studio displays these status indicators in three places:

- **Project settings → Long continuing chains:** Shows a status badge beside **VAE round-trip calibrator** for `h3_vae_roundtrip_calibrator_v1.safetensors`: **`Verified`** (installed in `h3_continuity/weights/` and SHA-256 matched), **`Unverified`** (present on disk, SHA-256 mismatch), or **`Missing`**.
- **Clip Continuity → LoRA overrides:** Each matching continuity LoRA row displays an inline badge, and a shared interactive **`Continuity weights:`** chip strip below the list shows clickable chips for `Seam LoRA`, `Anti-burn LoRA`, and `Seam adapter` (`h3_seam_transition_adapter_v1.safetensors`).
- **Bulk Inspector → Clip LoRAs:** Displays the same inline continuity LoRA verification badges on uniform shared LoRA rows **and** mounts the same interactive **`Continuity weights:`** chip strip for both uniform and mixed multi-clip selections.

Clicking or activating any chip toggles an inline detail popover (dismissible with `Escape` or an outside click) displaying:

- **Metadata and setup status:** Storage (`Bundled` or `External`), file size, SHA-256 / `local_sha256` prefix, filename, a tone-styled setup notice (explaining whether a bundled LoRA is only in `h3_continuity/weights/` or installed in `ComfyUI/models/loras/`, and surfacing published `download_url` and `storage_note` guidance for uninstalled external weights), and `Compatible nodes`.
- **Copy actions:** **Copy source path** / **Copy path**, **Copy download URL** (when an HTTP(S) `download_url` is published), and **Copy recipe** (when a training recipe is configured) with polite clipboard feedback.
- **Quick-add (`Add to clip` / `Add to selected clips`):** Shown only for `dit_lora` entries (hidden for `seam_adapter`, which is loaded by `H3C_ContinuityProtection` / `H3C_SeamLatentPolish` rather than `lora_overrides`) and enabled only when the LoRA is installed in `ComfyUI/models/loras/` and the current selection is editable and includes at least one eligible clip (not read-only, imported, or freeze-frame). Quick-add preserves each eligible clip's existing `lora_overrides` stack (including custom strengths on mixed multi-clip selections) and skips clips that already contain that LoRA instead of adding duplicates; in Bulk Inspector, **Add shared LoRA** on mixed selections remains a separate explicit replace action.

| Badge | Meaning |
| --- | --- |
| **`Verified · Router`** / **`Verified · Continuation only`** | Installed in `ComfyUI/models/loras/` and SHA-256 verified against `h3_continuity/weights/manifest.json`. `Router` indicates `H3C_ClipLoraRouter` compatibility. |
| **`Local · Router`** / **`Local · Continuation only`** | External weight found locally in `ComfyUI/models/loras/` with `external_status: "local_installed"` (no manifest SHA-256 recorded yet; the detail popover shows the computed `local_sha256` prefix). |
| **`Unverified · Router`** / **`Unverified · Continuation only`** | Present on disk, but SHA-256 did not match `manifest.json`. |
| **`Bundled · Not in models/loras`** / **`Not in models/loras`** | Available on disk (for example bundled in `h3_continuity/weights/`), but not installed in `ComfyUI/models/loras/` for per-clip `lora_overrides` (quick-add stays disabled until copied into `ComfyUI/models/loras/`). Bundled Seam LoRA is driven by `H3C_LearnedContinuity`'s `seam_lora_strength` unless copied to `ComfyUI/models/loras/`. |
| **`External · Not installed`** | External weight (`unpublished` or missing from `ComfyUI/models/loras/`). Train with its YAML recipe (such as `configs/training/antiburn_universal_lora.yaml`) and copy the `.safetensors` file into `ComfyUI/models/loras/`. |
| **`Verified`** / **`Unverified`** / **`Missing`** *(Calibrator & Seam adapter)* | Status for bundled non-LoRA continuity weights (`h3_vae_roundtrip_calibrator_v1.safetensors` and `h3_seam_transition_adapter_v1.safetensors`) in `h3_continuity/weights/`. |
| **`Missing`** | Bundled weight is missing from `h3_continuity/weights/`. |

To train custom weights, install external LoRAs into `ComfyUI/models/loras/`, or verify `manifest.json`, see [Training and continuity weights](training-and-weights.md).

## H3 Scene Memory LoRA

For multi-scene timelines (`Scene A → Scene B → Scene A`) that return to earlier locations without spending extra reference tokens, wire **`H3C_SceneMemoryLoRA`** between your model chain and `H3C_ContinuityProtection` / the guider (`model` + `segment` → `model`):

- Runs fast online Rectified-Flow test-time low-rank adaptation (`rank = 4`, `steps = 6`, `blocks = "24-44"`, `targets = "attn"`, `spatial_crop = 24`) on each newly rendered scene root with all base DiT weights frozen (`O(1)` VRAM, FP8/INT8/BF16-safe FP32 hooks).
- Caches adapters atomically under `<sequence>/scene_anchors/*.safetensors` and hot-swaps matching scene anchors on continuations, same-scene cuts, and Story Bible `schedule.place` returns.
- Passes Clip 1 and fresh unrendered roots through untouched. Set `lora_path` to load an exported `.safetensors` Scene LoRA from ComfyUI's `loras` folder or a sequence `scene_anchors/` directory (paths outside those roots, `..` traversal, and escaping symlinks raise `ValueError`). See [Nodes](../reference/nodes.md#h3-scene-memory-lora) and [Scene Memory LoRA paths](../reference/security-and-limits.md#scene-memory-lora-paths).

## H3 Learned Continuity and Seam Latent Polish

Two first-class ComfyUI V3 nodes expose the bundled Colab-trained `.safetensors` continuity suite (`h3_continuity/weights/`, also wired in `examples/default_workflow_v3.1.0_rc1_continuity.json`):

- **H3 Learned Continuity (`H3C_LearnedContinuity`):** Wraps the Video `VAE` in `CalibratedVAEWrapper` (`h3_vae_roundtrip_calibrator_v1.safetensors`, `calibrator_blend = 1.0`, bypassing `T < 2` still encodes) to compensate cumulative multi-hop 24-channel encode blur and CIELAB drift, and patches `model` with the Rank-4 H3 DiT seam-continuity LoRA (`h3_seam_continuity_lora_v1.safetensors`, `seam_lora_strength = 0.65`, `seam_scoped = true` keeping Clip 1 bit-identical).
- **H3 Seam Latent Polish (`H3C_SeamLatentPolish`):** Placed post-sampler ahead of `H3C_DiskCache` / `H3C_SaveSegment`, runs three carry-safe polishers while keeping frozen carried video tokens (`:ctx_tok`), ending pins, spatial-lock pixels, and carried 40 Hz audio ticks bit-identical (`carryErr = 0.0`): the bundled `H3SeamTransitionAdapter` (`seam_adapter_strength = 0.60`), the 5-token Phase-0 pulse notch & zero-phase RTS photometric deflicker (`deflicker_strength = 0.35`, 3D linear-RGB subspace), and the 40 Hz BigVGAN audio latent drift stabilizer (`audio_stabilizer_strength = 0.50`).

Weight selectors are confined to `h3_continuity/weights/` and allowed ComfyUI model directories, reject symlinks/NTFS junctions and mismatched manifest kinds, and verify SHA-256 digests for bundled and external manifested weights. See [Nodes](../reference/nodes.md#h3-learned-continuity-colab-weights), [H3 Seam Latent Polish](../reference/nodes.md#h3-seam-latent-polish), [Training and continuity weights](training-and-weights.md), and [Learned continuity weight paths](../reference/security-and-limits.md#learned-continuity-weight-paths).

## Long-horizon sampling controls (RIFLEx, FreeNoise, and Soft-Prefix)

Three opt-in sampling controls target ultra-long windows and multi-hop chains (all off by default for exact v3.0.x pass-through):

- **`riflex_extrapolation` (`H3C_ContextWindows`):** Set `"auto"` (or `"on"`) when sampling clips or windows longer than H3's 362-frame training horizon to apply RIFLEx intrinsic temporal RoPE frequency extrapolation without periodic looping; RIFLEx still patches the model when `segment.frames > 362`, even when windowing is skipped.
- **`freenoise_window` (`H3C_Sequence` / `H3C_ContinuationModel` / `H3C_ClipLoraRouter` / `H3C_ContextWindows.freenoise`):** Phase-stratified (`t % 5`) local noise window rescheduling that preserves H3's `(1, 4, 4, 4, 4)` temporal phase structure across 30–60+ second continuations (`H3C_ContinuationModel` and `H3C_ClipLoraRouter` both consume `segment.freenoise_window` automatically).
- **`soft_prefix_sigma` & `soft_prefix_tail_tokens` (`H3C_Continue` + optional `model` / `H3C_ContinuityProtection`):** Setting `soft_prefix_sigma` in `(0.0, 0.08]` (typically `0.02–0.05` over the last `3` carried tokens) applies CausVid-style monotone tail-ramped prefix micro-uncertainty (paired with the 21-D orthogonal nullspace drift damper when `H3C_ContinuityProtection` is wired).
  - **Wire `H3 Continue`'s `model` output to the sampler/guider for nonzero `soft_prefix_sigma`:** Connecting `model → H3 Continue → sampler/guider` (or into downstream `H3C_ContinuityProtection`, which cleanly replaces the wrapper) attaches a lightweight `OUTER_SAMPLE` restorer that snaps carried prefix tokens back to exact anchors immediately at sampler exit so `VAEDecode`, `H3C_SeamLatentPolish`, and `H3C_SaveSegment` all see `carryErr = 0.0` and decoded MP4 frames stay synchronized with saved latents.
  - **Unchanged pass-through:** When `soft_prefix_sigma == 0.0` or on the first segment, `H3 Continue` passes `model` through untouched with zero wrapper overhead.
  - **Sampler-exit restoration vs. save-only fallback:** Sampler-exit restoration (via `H3 Continue`'s `model` socket or downstream `H3C_ContinuityProtection`)—and pre-decode restoration via `H3C_SeamLatentPolish` when given `segment`—restores carried prefix tokens *before* `VAEDecode`. Leaving those unwired falls back to save-only restoration in `H3C_SaveSegment`, which still writes an exact restored latent (`carryErr = 0.0`) to disk but audits incoming drift first and logs a warning in `notes` whenever `drift > 1e-3` because the decoded MP4 frames were rendered from drifted prefix tokens.

## Continuous latent export & Halo AV decode

ComfyUI's stock `VAEDecodeAudio` normalizes every clip independently by `max(1.0, std * 5.0)`, causing clip-to-clip loudness shifts and BigVGAN tick-0 boundary pops, while separate video decodes force pixel-space seam blending. Two opt-in graph nodes solve both without altering saved segment takes:

- **H3 Context AV Decode (`H3C_ContextAVDecode`):** Drop-in single-clip decoder for `H3 Save Segment` (`video_output = "full_clip"`, default) using chunked overlap-discard BigVGAN Halo (`core_ticks = 256`, `halo_ticks = 40` = 1.0 s lookback) and native **`raw`** BigVGAN gain for zero boundary pops and master-matched loudness. Switch `video_output = "new_frames_only"` for lightweight previews that skip carried `ViT3DDecoder` chunks.
- **H3 Export Continuous Latent (`H3C_ExportContinuousLatent`):** Partitions saved native segments into contiguous same-scene runs at `cut` / lineage / resolution boundaries, stitches video (`5k+2`) and audio (`40 Hz` with adaptive 4-tick raised-cosine crossfade whenever overlaps diverge), streams Video VAE chunks in **O(1) RAM** (supporting both standard `ViT3DDecoder` and `Sol-H3-VAE` `NonCausalViT3DDecoder` with automatic VRAM-bounded super-window fallback), decodes audio via chunked BigVGAN Halo with A/V clock rate-matching (`raw` default or single film-wide `film_std5`), and joins scene cuts with 0-frame video cuts and default-on scene-scoped [Room-Tone Matching](../output/delivery-and-nle-export.md#room-tone-matching) and equal-power boundary cross-bedding across same-scene cuts (isolating `new_scene` boundaries with micro-declick, and falling back to raw zero-latency audio de-click only when `room_tone_matching=False` is set in the delivery/API spec; no ComfyUI node widget toggle is exposed). Supports delivery profiles (`H.264 MP4`, `HEVC MP4`, `ProRes 422 MOV`, `ProRes 422 HQ MOV`, `DNxHR MOV`, `FFV1 MKV`), ITU-R BS.1770-4 loudness mastering (`-14`/`-16`/`-24 LUFS` or custom), lossless `WAV`/`FLAC` stems, `SRT`/`WebVTT` subtitles and caption burn-in, and `[in_frame, out_frame)` range exports—writing `<name>_continuous.*` without touching `manifest.json` or `<name>_full.mp4`. In Studio, **Continuous Export** runs a pre-flight check that warns about skipped edits (such as speed/reverse retiming) and requires confirmation before sending `allow_ignored_edits: true`. See [Delivery and NLE export](../output/delivery-and-nle-export.md#continuous-export). Use Studio's standard pixel export (**Export master** or **Delivery & Audio Stems…**) when you need upscaling, 48/72 fps interpolation, HDR 10-bit, multi-track compositing, or unflattened layers/bridges/patches/retiming.

H3 Sigmas Tail, H3 Context AV Decode, and H3 Export Continuous Latent are graph nodes, so they have no toggle in Studio's Project Settings.
