# H3-Timeline Non-Destructive Video Editing, Sub-Clip AI Patching & Standalone Generate Text — Design Specification

**Date:** 2026-11-30
**Status:** Design Specification (Approved via Brainstorming, Grilling Rounds 1–3, Empirical GPU Feasibility Spike, and Builder Audit; ready for implementation planning)
**Base Strategy:** Branch directly off `013ebb5` on `feat/h3-story-rewrite-magnetic-cut` (*"refactor: restore classic Studio UI while keeping all non-UI backend, sync, and reliability improvements"*), which already carries the Phase A backend, post-Phase-B sync/reliability fixes, and classic 3-column Studio UI; close the small remaining gaps on `013ebb5` and build all editing UX directly inside the classic 3-column Studio shell.
**Selected Architecture:** Approach 1 — Non-Destructive `box.patches[]` + Whole-Pass `stacks.py` Compositor + Lean `013ebb5` Base on Classic Studio UI.

---

## 1. Intent & Why

Regenerating an entire MiniMax H3 video clip when only 1–3 seconds went wrong—a bad hand, a wardrobe slip, an awkward line delivery, or a broken ending—wastes hours of GPU time and risks breaking every downstream continuing clip in a sequence.

Today's classic 3-column `H3C_Timeline` Studio (restored on `013ebb5` with Phase A's unified persistence, lightweight checkpoints, and standalone `text_generator` backend) can generate sequential/tracked clips, run insertion bridges, and layer full-length alternate clips (`video-layers-1`), but it lacks core non-destructive video editing and surgical AI regeneration workflows:

1. **No sub-clip `[In, Out]` AI editing:** Users cannot mark a bad 2-second section inside a rendered clip, discuss the fix with an AI that actually sees/hears that chunk, and regenerate only that section using the original chunk as reference.
2. **Incomplete standalone `Generate Text` multimodal wiring:** While `013ebb5` adds `H3C_Timeline.text_generator` and removes most `H3C_Story` gates (leaving one straggler on `feedbackEl`), `story_backend.py` wires only still images—not `TextGenerateV2`'s native `videos` / `audios` inputs—has no model-family routing to prevent silent input drops on Qwen3-VL, and lacks a shipped standalone example workflow.
3. **Destructive clip trimming and splitting:** Edge-dragging a rendered clip mutates `box.frames` (invalidating the take), and splitting exists only for `[Shot N]` prompt timestamps (`web/h3c_shot_split.mjs`), which discards rendered status and forces full re-renders of both halves.
4. **Under-leveraged takes and blocked bridges:** Multi-take batching is dead UI (`countInput`), saved takes cannot be comped across time slices DAW-style, and insertion bridges are blocked next to trimmed, exact-length, outdated (`kept`), or stacked clips.
5. **Missing NLE transport ergonomics & playhead/alignment bugs:** Stage uses a bare HTML5 `<video controls>` element with no frame-step (`←/→`), shuttle (`J/K/L`), In/Out (`I/O`), razor (`S`), markers, or multi-select, and `013ebb5` still carries 3 `tracks`-mode playhead/offset/Play-join bugs (`playheads[1]` hidden inside `trackEl`, `playheads[2]`/`AudioLanes`/`stackEl` misaligned against `--h3ct-track-head`, and `Play join` checking `.closest('.h3cs')`).

---

## 2. Goals, Non-Goals, and Anti-Goals

### Goals
- **Surgical sub-clip AI editing (Milestone 1) + Audio-only & Keyframe-first fixes (Milestone 2):** Select any `[In, Out]` range inside a rendered clip, optionally collaborate with AI in a multi-turn chat to draft an H3 edit prompt, and render only that range non-destructively using empirically verified MiniMax H3 recipes.
- **Zero-`H3C_Story` standalone `Generate Text`:** Wiring ComfyUI's native `Generate Text` (`TextGenerateV2` or any `STRING`-output LLM/API node) directly to `H3C_Timeline.text_generator` unlocks every Studio AI tool (Chunk Edit AI, Bridge AI, Clip Prompt Rewrite, Story/Beat authoring, Still Prompt Prep, Image Descriptions, Vision Continuity Check) with automatic video/audio/keyframe routing by upstream CLIP model family.
- **Non-destructive editing primitives:** Instant zero-re-render left/right source trimming (`trim_in`/`trim_out`), arbitrary playhead razor split (`S` via shared immutable `source_take`), Branch/Continue from Frame, Freeze Frame hold, Slip/Slide trim, Ripple vs Lift delete, multi-clip select/move, and Timeline Markers.
- **Unified Clip Comping & Patching (`box.patches[]`):** Unify AI chunk patches, audio-only patches, keyframe-guided patches, and DAW-style promoted takes ("Add to Comp") into one non-overlapping active-lane architecture composited by `stacks.py` and controlled in upgraded `stackEl`, with instant A/B bypass and per-patch take archives.
- **Multi-take batching (`1..6`) & unblocked Insertion Bridges:** Batch-generate 1–6 unique-seed takes on whole clips or chunk patches, and run insertion bridges (plus "AI Draft Bridge") cleanly across trimmed, split, exact-length, and patched clips.
- **Frame-accurate Studio UX on the classic 3-column shell (`013ebb5`):** Keep the classic 3-column Studio intact while closing the remaining `013ebb5` playhead/alignment/`Play join`/`feedbackEl` gaps and adding a compact NLE transport bar and standard shortcuts.

### Non-Goals
- **Magnetic Cut UI redesign:** Explicitly excluded (already reverted in `013ebb5`, while preserving all Phase A backend, persistence, sync, and classic Studio improvements).
- **Spatial brush-mask inpainting (`MiniMaxH3FunControlNetApply`):** Requires a separate Fun ControlNet `ModelPatch` checkpoint (0 installed locally); deferred to a future opt-in extension.
- **Reopening Replacement Bridges (`mode="replace"`):** Empirically disproven by our GPU spike (`#21`); `replacement.UNAVAILABLE` stays enabled.
- **Replacing the Managed Project API (`/h3c/api/v1/projects`, `h3_continuity/timeline_api/`):** Stays separate and untouched.
- **Adding FFmpeg CLI subprocesses or JS bundlers/frameworks:** All media processing remains pure PyAV (`av`) + NumPy/PyTorch/safetensors; frontend remains vanilla ES Modules in `web/`.

### Anti-Goals (Explicit Failure Modes to Prevent)
- **No silent destruction of downstream renders:** Trimming, splitting, deleting, or editing a clip must NEVER auto-discard rendered downstream clips or irreversibly flip them to `cut: true`. Disrupted `Continue` seams show a reversible soft `seam_warnings` banner with explicit recovery actions (`Keep as Cut`, `Insert Bridge`, `Re-render from clip N+1`).
- **No auto-queuing GPU from AI Assist:** AI chat always surfaces the drafted H3 prompt and recommended exit/audio mode for human review and editing before the user explicitly clicks **Render Chunk**.
- **No dishonest dual-end seam claims:** Never hide H3's forward-causal DiT exit physics behind fractional `denoise_mask < 1.0` (which suppresses edits) or claim arbitrary 46f pose teleports blend seamlessly; expose explicit **Keep Ending** vs **Edit & Continue to End** modes.
- **No silent multimodal input drops:** Never send `videos.video1` blindly to Qwen3-VL (which silently ignores `videos=`/`audios=` via `**kwargs`).
- **No overloading `box.layers[]` (`video-layers-1`):** Never mutate `layers.py`'s strict whitelist or break `test_layers.py` / `test_video_layers_acceptance.py`.
- **No orphan `source_take` / patch deletion:** `takes.delete()` and checkpoint pruning must NEVER delete a take still referenced by any split clip (`box.source_take`), freeze frame (`box.freeze.source_take`), promoted/split patch (`patch.source_take`), active `manifest["patches"]` take, or saved checkpoint.
- **No breaking existing ComfyUI workflows:** Chunk editing (Arm A and Arm D) must work drop-in with existing `H3C_Timeline → Sampler → VAEDecode / VAEDecodeAudio → [optional upscale / RIFE / HDR / grade] → H3C_SaveSegment` graphs without requiring a new router node.

---

## 3. Hard Constraints & Empirical GPU Feasibility Spike Evidence

### 3.1 Platform & MiniMax H3 Engine Constraints
- **Frontend runtime:** Vanilla ES Modules in `web/` (zero bundler, offline/LAN-safe). Every web module change must update `?v=` cache tags via `node tools/module_versions.mjs --write` (enforced by tests).
- **Media stack:** Pure PyAV (`av`) + NumPy/PyTorch/PIL/safetensors (`h3_continuity/media.py`, `stacks.py`, `track_output.py`). Zero FFmpeg CLI subprocesses.
- **ComfyUI lazy socket rule:** `H3C_Timeline.text_generator` MUST use `force_input=True, raw_link=True, lazy=True` and be omitted from `check_lazy_status()` so video renders never trigger text generation (`timeline_node.py:614, 639`).
- **MiniMax H3 CLIP limitation:** MiniMax H3's `qwen3vl_32b_minimax_h3_*` is truncated at layer 50 with **no `lm_head`** (`comfy/text_encoders/minimax.py:1-20`) and cannot run `clip.generate()`. `TextGenerateV2` requires a generative CLIP (e.g., Qwen 3.5/3.8, Gemma 4, Qwen3-VL) loaded via `CLIPLoader`.
- **Temporal grid (`timing.py`, `nodes_minimax_h3.py:50-63`):**
  - Timeline clock: fixed **24 fps** (`FPS=24`); interpolated renders (48/72 fps) map via `media.window_at_fps`.
  - Video latent stride: `FRAME_PER_TOKEN = (1, 4, 4, 4, 4)` → **5 tokens = 17 frames**. Valid generation lengths are **`17k + 5`** (`5, 22, 39, ..., 362` native; up to `991` with `H3C_ContextWindows`). Continuing clips add `17k` frames (`min 17`). Batch size is strictly **1** (`comfy/ldm/minimax/model.py:720`).
  - Audio latent clock: **40 Hz stereo** (`25 ms`/tick, `32ch × 2`).
  - Exact zero-VAE-reencode latent slicing (`latents.py:143-176`) requires **`start % 17 == 0`**.

### 3.2 Exact Zero-VAE-Reencode Within-Clip Window Math
Unlike cross-cut replacement bridges (where no split was exact on both sides), **inside a single rendered clip** we can align BOTH boundary pins to `0 (mod 17)` simultaneously with zero VAE re-encoding. Expressing coordinates in the segment's **saved-run latent frame space** $L = \text{context\_frames} + f$ (where $f$ is the 24fps clip-local frame and the saved run's total length is always $\text{total} = \text{context\_frames} + \text{generated\_frames} = 17T + 5$ for **both** fresh and continuing clips):

$$\text{prefix\_start}_L = 17p, \qquad C' = 17a + 5, \qquad N = 17m - 5, \qquad E' = 17b + 5$$

Then:
- $\text{edit\_start}_L = \text{prefix\_start}_L + C' = 17(p + a) + 5$
- $\text{edit\_end}_L = \text{edit\_start}_L + N = 17(p + a + m) \equiv 0 \pmod{17}$
- $\text{suffix\_end}_L = \text{edit\_end}_L + E' = 17(p + a + m + b) + 5 \le \text{total}$
- Total generation window $W = C' + N + E' = 17(a + m + b) + 5 \le 362$ (or $\le 991$ with `H3C_ContextWindows`).

**Result:** Both prefix $[\text{prefix\_start}_L, \text{edit\_start}_L)$ AND suffix $[\text{edit\_end}_L, \text{suffix\_end}_L)$ start on `0 (mod 17)` in the saved `.safetensors` latent, yielding **100% exact zero-VAE-reencode latent slices** on both ends—even at clip frame `0` of a continuing clip (because its carried `context_frames` prefix occupies $[0, \text{context\_frames})$ in the saved run!). Valid dual-pinned editable durations are $N \in \{12, 29, 46, 63, 80, 97, \dots\}$ frames.

**Snapping & boundary rules:**
- The user freely marks any exact clip-local `[in_frame, out_frame]` (24fps) inside `[trim_in, trim_out]`, mapped to $\text{in}_L = \text{context\_frames} + \text{in\_frame}$ and $\text{out}_L = \text{context\_frames} + \text{out\_frame}$.
- Under the hood, snap $\text{edit\_start}_L$ down to the largest $17q + 5 \le \text{in}_L$ (with $C' = \min(\text{context\_frames\_setting}, \text{edit\_start}_L)$ and $\text{prefix\_start}_L = \text{edit\_start}_L - C' \equiv 0 \pmod{17}$), and snap $\text{edit\_end}_L$ up to the smallest $17r \ge \text{out}_L$ (capped at $\text{total}$).
- **Near-edge clamping:**
  - If $\text{in}_L < 5$ (only possible near frame 0 of a fresh clip where no 5f prefix exists): drop the prefix pin ($\text{prefix\_start}_L = \text{edit\_start}_L = 0$) and align $\text{edit\_end}_L = 17r \ge \text{out}_L$ (`r >= 1`, `0 mod 17`) with suffix $E' = 17b + 5$, giving valid $W = 17(r + b) + 5$ and zero-VAE-reencode suffix slicing.
  - If $\text{total} - \text{out}_L < 5$ or `exit_mode == "continue_to_end"`: drop the suffix pin and set $\text{edit\_end}_L = \text{total} = 17T + 5$, giving valid $W = \text{total} - \text{prefix\_start}_L = 17(T - p) + 5$ and zero-VAE-reencode prefix slicing.
- `<Video 1>` reference slice covers $[\text{edit\_start}_L, \text{edit\_end}_L)$ on the `17k + 5` grid (e.g., for `[39, 85)` `N=46f`, slice `[34, 90)` = `56f = 17*3 + 5`, passing `MiniMaxH3ReferenceToVideo` with zero truncation).
- The Timeline displays the user's exact clip-local `[in_frame, out_frame]` highlight alongside subtle bracket ticks showing the snapped H3 generation window `[snapped_start, snapped_end]` (converted back to clip-local frames $\max(0, \text{edit\_start}_L - \text{context\_frames})$ .. $\min(\text{rendered\_frames}, \text{edit\_end}_L - \text{context\_frames})$).

### 3.3 Empirical GPU Feasibility Spike Results (Verified on RTX 5090 24GB)
Before locking the rendering recipes, a controlled 6-arm GPU spike (`#21`, artifacts in `.tmp/chunk-edit-spike/`) tested all candidate chunk-edit mechanisms on `ps-s1-base/seg_0001` (`124f`, `960×544` @ 24fps, static kitchen, woman in green sweater behind counter with bowl of yellow lemons):
- **Grid:** Exact zero-VAE-reencode prefix `[0, 39)` (tokens `0:12`, audio `0:65`), editable chunk `[39, 85)` (`N=46f`, tokens `12:25`, audio `65:142`), suffix `[85, 124)` (tokens `25:37`, audio `142:207`). `<Video 1>` ref slice = `[34, 90)` (`56f = 17*3+5`).
- **Model Stack:** `minimax_h3_ref2va_pruned_int8_convrot` + `minimax_h3_ref2v_turbo_fusion_8step_v1.0_comfyui` (strength `1.0`) + `qwen3vl_32b_minimax_h3_nvfp4_awq` + `minimax_h3_video_vae_fp16` + `minimax_h3_audio_vae_fp32`. `MiniMaxH3SigmaShift(12.0, 3.0)`, `simple` 8 steps, `res_multistep`, `cfg=1.0`, `seed=202611291`.
- **Visual Stress Prompt (Arms A–C):** Keep woman/sweater/kitchen/bowl/lighting from `<Video 1>`; during `1.6s–3.5s` pick up a bright yellow lemon from the bowl, hold it up at chest height smiling, then place it back and fold both hands flat before `3.5s`.
- **Audio Prompt (Arm D):** Loud thunderclap + crowd applause during `1.6s–3.5s`.

#### Quantitative Results (`512×288` RGB, 0–255 B1.11 MAD scale)
*(**Same-Dec** = full 124f decoded in ONE Video VAE pass; **Spliced** = `arm[39:85]` hard-spliced into original `seg_0001.mp4`, which carries a `+3.12` cross-VAE/H.264 baseline offset.)*

| Arm / Recipe | Time | IN `38→39` (Same / Splice) | OUT `84→85` (Same / Splice) | Max Inner `39..84` (`at`) | Edit Δ `[39,85)` (Same / Splice) | Luma `84→85` | Visual Edit & Seam Verdict |
|---|---:|---:|---:|---:|---:|---:|---|
| **Orig (`seg_0001`)** | — | `2.16 / 2.06` | `1.75 / 2.38` | `3.11 (51→52)` | `0.00 / 3.12*` | `106.2→106.0` | Baseline (`*`cross-VAE offset) |
| **Arm A:** REF2VA + Dual-End Pins + `H3C_ContinuityProtection` (`0.70, full`) | 194s | **`2.86 / 4.40`** | `6.90 / 8.27` | `3.93 (42→43)` | **`8.23 / 8.78`** | `104.9→106.0` | **Edit clearly applied** (lemon held up, rock-solid face/lighting, `carryErr=0.0`); IN seamless; OUT snaps because lemon was still mid-chest at `f84` (ran out of frames to lower). |
| **Arm A+ (diag):** Arm A + `MiniMaxH3AddGuide(frame_idx=84, orig[85])` | 184s | `2.95 / 4.49` | `2.70 / 4.16` *(3.44 same-VAE splice)* | **`5.16 (83→84)`** | `8.09 / 8.65` | `104.2→106.0` | **Edit applied**, `84→85` fell to `2.70`, **but teleported the lemon away in 1 frame at `83→84`** — shifted snap 1 frame earlier. |
| **Arm B1:** Raw 3D Latent Inpaint on `seg_0001` (`mask=1.0`, no protection) | 171s | `2.73 / 4.72` | `7.39 / 9.12` | `3.59 (42→43)` | `8.95 / 9.54` | `104.0→105.3` | Edit applied, but worse exit jump (`+0.49` same / `+0.85` spliced vs Arm A) and darker luma drift (`104.0` vs `104.9`). |
| **Arm B2:** Fractional 3D Inpaint (`mask=0.75`, no protection) | 168s | `2.15 / 3.80` | `1.72 / 3.35` | `2.76 (51→52)` | `2.22 / 3.18` | `105.4→106.1` | **EDIT FAILED** — zero lemon, hands never move! `KSamplerX0Inpaint` (`comfy/samplers.py:639-642`) blends `0.25 * clean_orig` every step, clamping trajectory back to original. |
| **Arm C:** Prefix Pin + Protection + `stacks.py` 6f YUV Crossfade at `f85` | 170s | `— / 4.09` | `2.49` *(hard cut `9.16`)* | `3.86 (42→43)` | `— / 9.40` | `105.0→105.0` | Edit applied; crossfade hides numeric jump (`2.22–3.05`), **but visibly shows double-exposure ghosting** at `f85–f86` because prefix-only pose drifted farther (`9.16` vs `8.27`). |
| **Arm D (M2):** Audio-Only Range Patch (`video_mask=0`, `audio_mask=1` on `[65:142]`, T2VA) | **82.2s** | Video err `4.77e-7` | Video err `4.77e-7` | Zero click (`IN 0.193`, `OUT 0.102`) | Audio RMS `0.1440` (outside `-35/-44 dB`) | Identical | **UNCONDITIONAL PASS** — 2× faster, 100% pitch-black `|DIFF|×4` video diff, full audio regen isolated to `[39, 85)`, zero hard clicks. |

#### Six Architectural Mandates Derived Directly from Spike Evidence
1. **Visual Chunk Engine = Arm A (`REF2VA` + Exact Pins + `H3C_ContinuityProtection`):** Lifting `protection.py:101-102` passthrough for chunk patches gives `-0.49` to `-0.85` MAD improvement, stable luma (`104.9` vs `104.0`), and `0.0` carry error.
2. **Single-pass full-clip Video VAE decode is mandatory for visual patches:** Decoding the stitched full clip latent in ONE Video VAE pass eliminates the `+1.0` causal-VAE seam (`2.86` vs `3.86` IN; `2.70` vs `3.44` OUT) and `+3.12` cross-VAE color shift while keeping outside prefix/suffix drift at `0.12–0.18 / 255`.
3. **Never use fractional `denoise_mask < 1.0` (Arm B2):** ComfyUI's per-step `KSamplerX0Inpaint` interpolation kills visual edits.
4. **Expose two honest exit strategies matching H3's forward-causal DiT:**
   - **Keep Ending** (dual-end pins + optional `0–6f` YUV exit fade): For in-place visual fixes where start/end poses align (wardrobe, lighting/color, expression, background/prop cleanup, hand glitches, or ≥3s actions with AI-assisted return-to-pose cueing). Arm A's suffix pin aligns head/lighting so optional `4–6f` fade ghosts far less than Arm C.
   - **Edit & Continue to End** (prefix-only pin `[0..edit_start)`, regenerating `[edit_start..clip_end)`): For major blocking/action/prop rewrites — leverages H3's rock-solid forward-causal IN join (`2.86` MAD) with zero exit snap.
5. **Audio-Only Range Patch (Arm D) stream-copies video + `15–25ms` waveform crossfade splice:** Avoids video VAE decode/re-encode completely and protects outside audio from `VAEDecodeAudio`'s global `std*5` limiter.
6. **Keep `replacement.UNAVAILABLE` enabled:** Arm E was skipped per gate — even inside one intact clip with identical lighting and zero VAE re-encode on both ends, H3's forward-causal DiT snaps on diverging 46f poses (and `AddGuide` merely moves the snap 1 frame earlier).

---

## 4. Approaches Considered & Selection

| Approach | Architecture | Strengths | Fatal Drawbacks | Verdict |
|---|---|---|---|---|
| **Approach 1 (Selected): Non-Destructive `box.patches[]` + Whole-Pass `stacks.py` Compositor + `013ebb5` Classic Studio Base** | Dedicated `box.patches[]` array (`clip-edits-1` flag) unifying AI chunks, audio patches, keyframe chunks, and DAW-promoted takes; whole-clip compositing in `stacks.py` (native codec/HDR/FPS) + drop-in single-pass decode via existing ComfyUI `VAEDecode` / post-processing chain; branched directly from `013ebb5` (classic 3-column Studio + Phase A backend already integrated). | Keeps 1 logical clip/beat on timeline; zero breakage of `video-layers-1`; preserves HDR, RIFE/upscale post-processing, & packet-copy; instant A/B bypass & per-patch takes; cleanly supports non-destructive trim & `source_take` splits; skips ~100-file re-port by building on `013ebb5`. | Requires extending `stacks.py`, `project_store.referenced_takes()`, `H3C_SaveSegment` lazy inputs, and `stackEl` to handle time-ranged patches + trims. | **Selected** |
| **Approach 2: Overload `box.layers[]` (`video-layers-1`) + `track_output.py` Upper Lanes** | Reuse `box.layers[]` + `box.switch` for patches or place edited chunks as clips on an upper independent video track via `overlap_switches`. | Minimal new schema keys on `box`. | `layers.py` enforces a strict `FIELDS` whitelist (`:82-83`), requires every layer in `switch.cuts` (`:143-145`), and blocks `Continue` + bridges (`:63-66`, `timeline.py:544`). `tracks.py:144-146` forbids two `overlap_switches` on one `(A,B)` pair (cannot fade both IN and OUT), and `track_output.py:259` re-encodes the entire movie to 8-bit sRGB H.264 (dropping HDR & packet-copy). | Rejected |
| **Approach 3: Destructive 3-Way Clip Split on Every Edit + Magnetic Cut UI** | Automatically split clip `A` into `[Before | Chunk | After]` on every sub-clip edit and rebase onto the Magnetic Cut UI branch. | Reuses whole-box rendering without a patch concept. | Fragments 1 logical Story beat into 3 timeline clips; loses instant A/B compare and per-patch takes; clutters Story/Cast schedules; brings unwanted Magnetic Cut UI churn. | Rejected |

**Why Approach 1 wins:** It preserves the user's hybrid mental model—non-destructive in-clip patches by default (keeping 1 logical beat on the timeline with instant A/B bypass and DAW-style take comping), while also offering explicit razor `Split (S)`, `Promote patch to standalone clip`, and `Flatten Comp to Take` whenever the user wants independent clips.

---

## 5. Detailed Design

### 5.1 Branch Strategy & `013ebb5` Gap-Closure Baseline (B1)

Branch directly off **`013ebb5`** on `feat/h3-story-rewrite-magnetic-cut` (*"refactor: restore classic Studio UI while keeping all non-UI backend, sync, and reliability improvements"*).

#### What `013ebb5` Already Provides (No Re-Port Needed)
- **Complete Phase A backend + post-Phase-B reliability/sync fixes:** `h3_continuity/project_store.py` (unified `h3c_projects/<project_id>/current.json` + lightweight KB-sized JSON checkpoints keyed by `entry["created"]`), `story_backend.py`, `story_writer.py` (including in-place clip revision `fc107ee`), `prompt_guidance.py`, pure-registry `story_bible.py`, thin `story_node.py` shim, ported `still_prompt_preparation.py` / `image_descriptions.py` / `story_check.py`, `H3C_Timeline.text_generator` (`force_input=True`, `raw_link=True`, `lazy=True`), background partial-video builder (`bddf0d7`/`e2add50`), live-sync external project updates (`?meta=1`), and updated `agent_api/projects.py`, `mcp_adapter/`, and regression test suites.
- **Classic 3-column Studio UI already restored** (Magnetic Cut UI cleanly removed): includes `web/h3c_project_store.mjs`, `web/h3c_project_switch.mjs`, `web/h3c_story_client.mjs`, inline `Story` tab (`Brief | Outline | Continuity | Checkpoints`) + non-blocking conflict/sync banners, track-aware `boxStart` (`web/h3c_studio.mjs:23`), and `queue(count, box, bridge, receipt, layer)` (`web/h3c_timeline.js:328`).

#### Exact Remaining Gaps on `013ebb5` to Close in Milestone 1.1
1. **`web/h3c_timeline_editor.mjs:1702` (`feedbackEl` straggler gate):** Change `this.feedbackEl.hidden = !this.host.story?.() || ...` to gate on `!this.host.hasTextGenerator?.()` (or Studio AI availability) so Story feedback works with standalone `text_generator` and zero `H3C_Story` node.
2. **`web/h3c_timeline_editor.mjs:2918` (hidden `Play join` button):** Change `this.clipActions.closest?.('.h3cs')` to `this.clipActions.closest?.('.h3cx-studio, .h3cs')` so `Play join` is visible in Studio.
3. **`web/h3c_timeline.js:328` (`queue` patch target):** Extend `queue: (count, box, bridge, receipt, layer)` to accept `patch` (or unified target options including `patch`, `seedOverride`, `defer_full_video`).
4. **Remaining `tracks`-mode playhead & offset bugs (`013ebb5` verified lines):**
   - `web/h3c_timeline_editor.mjs:1902` + `web/h3c_track_editor.mjs:66`: `playheads[1]` still sits inside `trackEl` (`display:none` in `tracks` mode) → replace with one unified playhead overlay spanning `rulerEl`, `trackEditor`/`trackEl`, `stackEl`, and `audioLanes`.
   - `web/h3c_track_editor.mjs:67-71`, `web/h3c_timeline_editor.mjs:1910`, `web/h3c_audio_lanes.mjs:367, 499`: align `playheads[2]`, `AudioLanes` width/drag measurement, `stackEl`, and `stillsEl` clip positions to `--h3ct-track-head` (`68px` desktop / `96px` touch) + `tracks.startFrame` + `visibleFrames`.
   - Extend `boxStart` / `timelineFrameOf` / `seekTimeline` (`web/h3c_studio.mjs:23, 2304, 2321`) to account for `visibleFrames` and `trim_in` offset once trimming lands.

---

### 5.2 Standalone Native ComfyUI `Generate Text` & Model-Family Multimodal Routing

#### Socket Contract & Standalone Guarantee
`H3C_Timeline` exposes:
```python
io.String.Input("text_generator", optional=True, force_input=True, raw_link=True, lazy=True)
```
Wiring ComfyUI's native **Generate Text** (`TextGenerateV2`), legacy `TextGenerate`, or any API LLM node (`OpenAIChatNode`, `GeminiNode`, `AnthropicNode`, etc.) directly into `H3C_Timeline.text_generator` unlocks **all** Studio AI tools with **zero `H3C_Story` node on the canvas**. `H3C_Story` remains registered strictly as a deprecated backward-compatible shim (with one-way legacy import) alongside Studio's optional OpenAI-compatible HTTP endpoint fallback.

#### `H3C_ChunkMediaSource` Helper Node (New)
`TextGenerateV2` (`comfy_extras/nodes_textgen.py:34-46`) defines:
- `videos`: `Autogrow` of **`io.Image.Input`** (`videos.video1..video100` — standard `[T, H, W, C]` float32 tensor assumed 24 fps, **NOT** ComfyUI's `VIDEO` type).
- `audios`: `Autogrow` of **`io.Audio.Input`** (`audios.audio1..audio100` — standard `{"waveform": [B, C, L], "sample_rate": int}` dict).

Add a lightweight internal helper node **`H3C_ChunkMediaSource`** (mirroring `H3C_StillImageSource` at `still_nodes.py:150-166`):
- **Inputs:** `sequence` (`STRING`), `video_file` (`STRING`, relative to sequence folder, validated against path traversal), `start_frame` (`INT`), `end_frame` (`INT`), `audio_file` (`STRING`, optional `.safetensors` / `.mp4`), `fps` (`INT`, default `24`).
- **Outputs:** `(IMAGE, AUDIO)` — decodes frames `[start_frame, end_frame)` via PyAV (`media.read_frames` normalized to `[T, H, W, 3]` float32 at 24fps) and slices aligned audio samples `[start_frame/24, end_frame/24)` from saved waveform (or silent fallback if no audio).
- Plugs directly into `TextGenerateV2`'s `videos.video1` and `audios.audio1` (and legacy `TextGenerate`'s singular `video` / `audio`) inside `story_backend.build_comfy_prompt()` — zero `CreateVideo` node needed.

#### Upstream Model-Family Auto-Detection & Manual Override (`story_backend.py`)
Different ComfyUI generative CLIP families handle `TextGenerateV2`'s media sockets differently—most critically, **Qwen3-VL silently ignores `videos=` and `audios=` via `**kwargs`** (`comfy/text_encoders/qwen3vl.py:169-203`), which would leave the AI completely blind to the video chunk if `videos.video1` were sent indiscriminately.

`story_backend.py` therefore inspects the upstream cloned graph ancestry (`story_inputs._needed()`) to locate the `CLIPLoader` / `DualCLIPLoader` node feeding `TextGenerateV2.clip`, normalizes `clip_name` (lowercase basename), and routes chunk media automatically:

| Detected Upstream CLIP / Backend | Auto Route | Exact Wiring & Constraints |
|---|---|---|
| **`Qwen 3.5` / `Qwen 3.8`** (`qwen3.5*`, `qwen35*`, `qwen3.8*`, `qwen38*`) | **Video** | `H3C_ChunkMediaSource.IMAGE` → `videos.video1`. Native 2fps sampling (`4..768` frames, even pairs, `qwen2vl_video_smart_resize` `786,432` max pixels across `t*h*w`). Does not wire `audios` (ignored by `qwen35.py`). |
| **`Gemma 4` (non-31B)** (`gemma4*`, `gemma-4*`, excluding `*31b*`) | **Video + Audio** | `H3C_ChunkMediaSource.IMAGE` → `videos.video1` (1fps, 70 soft tokens/frame) AND `H3C_ChunkMediaSource.AUDIO` → `audios.audio1` (mono 16kHz, capped at 750 tokens ≈ 30s; chunks > 30s trim/warn). |
| **`Qwen3-VL`** (`qwen3vl*`, `qwen3-vl*`), **Gemma 4 31B** (`audio_config=None`), unknown CLIP, API LLM nodes, or **HTTP endpoint** | **Keyframes** | Extract `K` evenly spaced PNG keyframes (including exact boundary frames `in_frame` and `out_frame - 1`, scaled cleanly e.g. `4..8` frames) into a temp request cache and wire via `H3C_StillImageSource` into `images.image1..K` (or base64 data URLs for HTTP vision). |

- **Manual Override (`chunk_media_mode` in `story_settings`):** Expose a 4-option selector in Studio AI settings and the Chunk Patch AI popover: **`Auto (Recommended) | Video + Audio | Video | Keyframes`**. When `Auto` is active, display a tiny caption showing what was resolved (e.g. `Qwen 3.5 detected · sending chunk video (2fps)` or `Qwen3-VL detected · sending 6 keyframes`).

#### Shipped Standalone Example Workflow
Ship **`examples/h3c_timeline_generate_text_editing.json`** demonstrating a clean, ready-to-run workflow:
- MiniMax H3 video generation chain (`H3C_Timeline` → `H3C_ContinuityProtection` → sampler → `H3C_SaveSegment`).
- Generative CLIP (`CLIPLoader`, e.g., Qwen 3.5 9B / Qwen3-VL) → **`TextGenerateV2` (`Generate Text`)** → **`H3C_Timeline.text_generator`**.
- **Zero `H3C_Story` node** on the canvas.
- Includes a clear ComfyUI Note explaining why a generative CLIP is wired to `Generate Text` (MiniMax H3's layer-50 CLIP has no `lm_head`).

---

### 5.3 Unified Data Model (`clip-edits-1`), Non-Destructive Trim/Split, Take Comping & Checkpoint/GC Safety

#### Feature Flag (`clip-edits-1`)
Add one cohesive feature flag:
- `CLIP_EDITS_FEATURE = "clip-edits-1"` in `h3_continuity/timeline.py:40` (`REQUIRES`) and `web/h3c_timeline_model.mjs:283` (`OWN_FEATURES`, `requiredFeatures(state)`).
- Emitted in `timeline.requires[]` whenever any box has `trim_in > 0`, `trim_out != null`, `source_take != null`, `freeze != null`, or `patches?.length > 0`, or when `timeline.markers?.length > 0`.
- Older Studios already check `unknownFeatures(state)` (`h3c_timeline_model.mjs:301`) and open read-only rather than stripping fields on save.

#### Extended Timeline & Box JSON Schema
All new editing fields live in parallel lists on `Timeline` (parsed in `timeline.py:_box()`, mirroring `Timeline.exact` at `timeline.py:78-79`) and are **explicitly excluded from `layout_key()` (`timeline.py:1292`)** so trimming, comping, bypassing patches, or dropping markers NEVER invalidates rendered takes.

```json
{
  "requires": ["clip-edits-1"],
  "markers": [
    { "id": "m_1", "frame": 120, "label": "Dialogue beat", "color": "#4EA1F3" }
  ],
  "boxes": [
    {
      "id": "b_left",
      "frames": 192,
      "cut": false,
      "trim_in": 0,
      "trim_out": 96,
      "patches": [
        {
          "id": "p_1a2b",
          "kind": "ai_chunk",
          "in_frame": 39,
          "out_frame": 85,
          "snapped_start": 39,
          "snapped_end": 85,
          "exit_mode": "keep_ending",
          "prompt": "Keep woman and kitchen from @chunk; change sweater to red wool.",
          "ai_history": [
            { "role": "user", "text": "Make her sweater red instead of green" },
            { "role": "assistant", "prompt": "Keep woman and kitchen from @chunk; change sweater to red wool.", "exit_mode": "keep_ending", "audio_mode": "keep_original" }
          ],
          "audio_mode": "keep_original",
          "ref_mode": "video_ref",
          "fade_in": 0,
          "fade_out": 4,
          "bypass": false,
          "seed": 202611291,
          "seed_mode": "randomize",
          "source_take": null,
          "keyframe_image": null,
          "gain_db": null
        },
        {
          "id": "p_comp1",
          "kind": "take",
          "in_frame": 10,
          "out_frame": 38,
          "snapped_start": null,
          "snapped_end": null,
          "exit_mode": null,
          "prompt": null,
          "ai_history": [],
          "audio_mode": "regenerate",
          "ref_mode": null,
          "fade_in": 2,
          "fade_out": 2,
          "bypass": false,
          "seed": null,
          "seed_mode": null,
          "source_take": "2026-11-29T20:41:09",
          "keyframe_image": null,
          "gain_db": null
        }
      ]
    },
    {
      "id": "b_right",
      "frames": 192,
      "cut": true,
      "trim_in": 96,
      "trim_out": 192,
      "source_take": "2026-11-29T21:14:05",
      "source_box": "b_left",
      "patches": []
    }
  ]
}
```

#### Patch Field Contracts, Authoritative Take Truth & `base_take` Staleness
- **`kind`:**
  - `"ai_chunk"` (Milestone 1): H3 visual chunk edit (Arm A) stored in `manifest["patches"]` with stem `patch@<id>`, take history in `takes/patch@<id>_<ts>/`.
  - `"take"` (Milestone 1): DAW-style promoted saved take from the `Takes` tab (`source_take` points directly to an archived box take's immutable `created` timestamp — zero GPU render, zero disk copy).
  - `"audio_patch"` (Milestone 2): CPU instant `mute` / `duck` (`gain_db`) OR Arm D AI audio-only regeneration (`audio_mode = "ai_audio_only"`, saved under `patch@<id>`).
  - `"keyframe_chunk"` (Milestone 2): Arm A visual chunk edit + `keyframe_image` pinned via `MiniMaxH3AddGuide` at its frame index.
- **Authoritative active take truth (`manifest["patches"]`, no `active_take` in `timeline` JSON):**
  - Matching `manifest["segments"]`, `manifest["layers"]`, and `manifest["bridges"]`, **`manifest["patches"]` is the sole authoritative active truth** for rendered patches (`SaveSegment.save_patch()`, `Takes` swap, and `project_store.restore_checkpoint()`).
  - **`box.patches[]` does NOT store `active_take`** so patch renders never desync with `current.json` or pollute Undo history.
  - **`source_take`** is used strictly for immutable pinned take references: split right-halves (`box.source_take`), freeze holds (`box.freeze.source_take`), promoted DAW comp lanes (`kind: "take"`), and the right-side copy of a rendered AI patch straddling a split point (until re-rendered, which detaches `source_take` and binds to its own `manifest["patches"]` entry).
- **`base_take` staleness & auto-bypass on base-take change:**
  - Every rendered AI patch entry in `manifest["patches"]` (`ai_chunk`, `keyframe_chunk`, `ai_audio_only`) records **`base_take`**: the host clip's active base take `created` timestamp at render time.
  - Whenever the host clip's active base take changes (`T1 → T2`, via clip re-render or `Takes` swap), any rendered AI patch whose `base_take != T2` is automatically marked **stale & auto-bypassed** (so `T1`'s pixels in a single-pass `patch@<id>.mp4` can NEVER silently hide `T2`), surfacing a one-click **"Re-render patch on new take"** CTA in the Patch Inspector and `stackEl`.
  - Promoted `kind: "take"` comp lanes and CPU `mute`/`duck` audio patches remain active across base-take switches (because they intentionally reference an explicit take or gain envelope).
- **Coordinates:** `in_frame`, `out_frame`, `trim_in`, `trim_out` are always 24fps frame indices in the **base take's coordinate space** (`0 <= trim_in < trim_out <= rendered_frames`; `0 <= in_frame < out_frame <= rendered_frames`). `trim_in` / `trim_out` are omitted when `0` / `rendered_frames`.
- **Non-overlapping active patches invariant (per channel):** Among all patches on a box with `bypass === false`, intervals `[in_frame, out_frame)` MUST be mutually disjoint **independently on the video channel and on the audio channel** (enforced in `web/h3c_timeline_model.mjs`, `h3_continuity/patches.py`, and `mcp_adapter/`):
  - Visual patches (`ai_chunk`, `keyframe_chunk`, `take`) occupy the **video** channel.
  - Patches with `kind === "audio_patch"` or normalized `audio_mode === "regenerate"` occupy the **audio** channel.
  - Consequently, an active visual patch with `audio_mode: "keep_original"` (video-only) and an overlapping active `audio_patch` (audio-only) may remain active simultaneously, while two overlapping active video writers or two overlapping active audio writers are rejected.
  - Bypassed (`bypass === true`) patches may freely overlap active patches on either channel (allowing multiple competing A/B patch ideas or comped takes over the same frames).
  - Un-bypassing a patch **automatically sets `bypass = true`** only on overlapping currently active patches that share a modified channel (classic DAW comp-lane switching).
  - Creating a new patch whose `[in_frame, out_frame)` conflicts on a shared channel with an active patch offers a crisp 3-choice prompt: **Add new take to existing patch** | **Create new lane (bypass overlapping)** | **Cancel**.
- **`box.layers[]` (`video-layers-1`) untouched:** Existing full-clip multi-video stacks stay 100% intact. If a clip has both legacy `layers[]` and `patches[]`, `stacks.py` composites `layers/switch` first and then applies active `patches[]` on top.

#### `rendered_frames` vs `visible_frames` & `tracks`-Mode `box.start` / `layout_key()` (B3)
- Keep `rules.played_frames(timeline, index)` returning **`rendered_frames`** (the base take's full generated/exact length used by `layout_key`, `box_length`, latent sizing, and render validity).
- Introduce **`rules.visible_frames(timeline, index)`** (and JS `model.visibleFrames(state, index)`):
  $$\text{visible\_frames} = (\text{trim\_out} \text{ ?? } \text{rendered\_frames}) - (\text{trim\_in} \text{ ?? } 0)$$
- Use `visible_frames` for: Timeline clip widths, ruler/playhead coordinate mapping (`videoClock`), `stacks.py` slicing, `nodes.ordered_parts`, `media.assemble_entry_audio`, `track_output.edit_list`, and full/partial video export.
- **`tracks`-mode placement & `layout_key()` contract (B3):**
  - In `tracks` mode, standard NLE left-trim (`trim_in`) **advances `box.start` by `Δtrim_in`** (keeping the clip's right edge anchored on the timeline), and Slide Trim, Ripple Delete, Freeze Frame insertion, and multi-clip Move all update `box.start` normally.
  - **Remove raw `box.start` from `layout_key()` (`h3_continuity/timeline.py:1299-1303`)** unless timeline-locked cues (`audio_clips`, `timed_text`, or `video_slices` window offsets) actually shift relative to the clip! Thus left-trimming, sliding, rippling, inserting a freeze frame, or moving a rendered clip NEVER falsely invalidates its GPU render or blocks adjacent bridges. (Update existing `tests/python/test_tracks.py` and `tests/python/test_track_generation.py` explicitly to cover this updated contract.)
  - In sequential mode, trimming shifts export/playhead positions of later clips, so `layout_key()` likewise keeps un-trimmed render validity unless locked `audio_clips`/`timed_text`/`video_slices` actually change relative to the clip (warning clearly when they do).

#### Non-Destructive Trim, Split (`S`), Branch, Freeze & Promote/Flatten Semantics
1. **Left/Right Source Trim:**
   - Dragging the left or right edge handle of a **rendered** clip adjusts `trim_in` / `trim_out` (instant, zero re-render, recoverable up to `[0, rendered_frames]`; in `tracks` mode, left-trim advances `box.start` by `Δtrim_in`). Explicit target duration changes remain in `Settings → Frames`.
   - Dragging the right edge of an **unrendered** clip keeps existing behavior (resizing `box.frames`).
   - **Slip / Slide Trim (`Shift+Drag`):** `Shift+Drag` on the body of a trimmed clip **slips** its `[trim_in, trim_out]` window within `[0, rendered_frames]` keeping visible duration and `box.start` constant; `Shift+Drag` on a shared cut seam between two trimmed clips **slides** the cut point (adjusting `A.trim_out`, `B.trim_in`, and in `tracks` mode `B.start` in lockstep).
2. **Razor Split (`S` at playhead frame `f`):**
   - On a rendered clip `A` (active take `created = T1`, `rendered_frames = R`, visible `[t_in, t_out)` with `t_in < f < t_out`):
     - Left half retains `id = "A"`, updates `trim_out = f`, keeps its native manifest segment `T1`.
     - Right half creates new box `id = "B"`, `cut = true`, `frames = A.frames`, `trim_in = f`, `trim_out = t_out`, **`source_take = "T1"`**, `source_box = "A"` (and in `tracks` mode `start = A.start + (f - t_in)`), inheriting prompt/seed/cast/beat metadata.
     - Active/bypassed `patches[]` wholly `< f` stay on `A`; wholly `>= f` move to `B` (keeping their `manifest["patches"]` or `source_take` binding); any patch straddling `f` stays on `A` cropped to `[in, f)` and creates a copy on `B` cropped to `[f, out)` whose **`source_take`** pins the patch's current immutable `created` ID (zero re-render; re-rendering either side later detaches cleanly).
     - Zero disk duplication, zero duplicate manifest segments, zero `store.align` stem collision.
     - `Ctrl+Z` cleanly restores the original single unsplit clip `A`.
   - **Split Lifecycle Invariants:**
     - *Left half `A` re-rendered:* `SaveSegment` archives `T1` into `takes/seg_0001_<ts>/` and writes `T2` for `A`. `B` still points to `source_take = "T1"`, resolves `T1` from `takes/`, and plays/exports unaffected.
     - *Left half `A` deleted:* `store.align()` archives/moves `T1`; `B` still resolves `T1` cleanly.
     - *Right half `B` re-rendered:* `B` writes its own native segment (`timeline.box = "B"`), drops `source_take` / `source_box`, and resets `trim_in = 0, trim_out = null` (becoming a first-class independent clip sized to its visible length snapped/exact).
   - On an **unrendered** clip, `S` splits `box.frames` at `f` into two unrendered boxes (snapping/exacting per existing rules).
3. **Downstream Continuity Rule — Soft `seam_warnings` & Reversible Trims/Bypasses (B2):**
   - **`timeline.parse()` does NOT hard-reject `Continue` (`cut: false`)** after trimmed (`trim_out < rendered_frames`) or tail-patched clips.
   - If trimming `trim_out < rendered_frames`, splitting, deleting, or activating a tail-modifying patch (`Edit & Continue to End` or patch covering closing `context_frames`) changes the closing footage of clip `i` while clip `i+1` has `cut: false`:
     - **NEVER discard clip `i+1`'s rendered video and NEVER silently mutate `i+1` to `cut: true`.**
     - Keep `i+1` at `cut: false` and emit a reversible soft **`seam_warnings`** banner on the seam with one-click CTAs: **`Keep as Cut`** (explicitly flips `i+1` to `cut: true`), **`Insert Bridge`**, or **`Re-render from clip i+1`** (carries directly from clip `i`'s new trimmed/patched tail!).
     - Because `i+1` is not mutated, undoing `trim_out` or toggling `👁 Bypass` on a tail patch restores the original seam cleanly with zero friction.
4. **Branch / Continue from Frame & Tail Continuation Carry (B2):**
   - Teach `H3C_Timeline` (`timeline_node.py:878`, `latents.py:69`) to carry continuation latents AND the continuation guide frame directly from clip `i`'s **effective visible tail (`trim_out`)**:
     - **Unpatched trimmed tail:** Extract `[trim_out - C .. trim_out)` via `latents.window(..., vae=vae)` (exact zero-VAE-reencode token slice whenever `(context_frames + trim_out - C) % 17 == 0`, i.e., `trim_out` aligns on the segment's 17f grid; local chunk decode→encode via `vae` if off-grid) and decode the exact `trim_out - 1` frame for `continuation_guide` instead of hardcoding `_last.png`.
     - **Tail-patched clip:** When a single active `ai_chunk` / `keyframe_chunk` patch covers the closing `C` frames cleanly with `fade == 0`, slice directly from `patch@<id>.safetensors` (zero VAE re-encode when on-grid!); when composited with fades, promoted takes, or legacy `layers[]`, decode closing `C` frames + audio from `stack@<clip_id>.mp4` and VAE-encode via `vae` (+ optional `audio_vae` when `carry_audio=True`).
   - **Branch / Continue from Frame action** (Stage transport bar & Clip menu at playhead frame `f` inside rendered clip `A`): snaps `f` down to the nearest exact zero-VAE-reencode carry end (`17k + 5 >= 5` in saved-run space, or exact `f` when `vae` is wired), sets `A.trim_out = f` (optionally archiving the cut tail as an independent cut clip/take), and appends a fresh continuing clip `B` (`cut: false`) anchored cleanly to `A`'s kept prefix — zero re-render of `A` and zero flattening required!
5. **Freeze Frame Hold:**
   - Action at playhead frame `f` inside a rendered clip: splits at `f` (if mid-clip) and inserts a lightweight CPU hold clip (`freeze: { source_take: T1, source_frame: f, frames: N }`, default `24f` = 1.0s, editable via trim/Frames) rendered on CPU in `stacks.py` by repeating frame `f` with silent/room-tone audio — zero GPU render.
6. **Promote Patch to Standalone Clip & Hybrid `Flatten Comp to Take` (B4):**
   - **Promote to Standalone Clip:** Splits the host clip at `[patch.in_frame, patch.out_frame]` using `source_take` for before/after spans and turns the patch's rendered `patch@<id>` take into an independent middle clip.
   - **Flatten Comp to Take (Two-Tier Strategy, B4):** Materializes the current comp into a first-class segment take (with real H3 video+audio `.safetensors`, archiving the previous active take to `takes/` and clearing `box.patches[]`, 100% undoable via Takes & Checkpoints):
     - **Instant Flatten (CPU lossless, synchronous HTTP route):** Automatically used whenever every active span can be stitched directly in H3 latent space with zero VAE loss (e.g., single active full-clip `ai_chunk` / `keyframe_chunk`, or on-grid `fade_in == fade_out == 0` spans with untouched/on-grid audio latents and no waveform gain/mix changes).
     - **Flatten & Encode Latents (GPU, ~5s, queued through ComfyUI):** Automatically used whenever the comp contains fades (`fade_in > 0` or `fade_out > 0`), off-grid trims/spans, audio mixes/mute/duck, or legacy `layers[]`. Encodes `stack@<clip_id>.mp4` + waveform through Video VAE + Audio VAE to produce real H3 video+audio `.safetensors`, guaranteeing the flattened take remains a full first-class segment for `Continue`, future chunk patches, `H3C_ContinuityProtection`, and Visual Memory.
     - Studio labels the button transparently based on the active comp: **`Instant Flatten`** vs **`Flatten & Encode Latents (GPU)`**.
7. **Cross-Cut `[In, Out]` Selection Routing:**
   - If the user sets `In` inside clip `i` and `Out` inside adjacent clip `i+1`, Studio detects a cross-cut seam selection and automatically focuses the **Join & Bridge** panel for seam `(i, i+1)` (Insertion Bridge + AI Draft Bridge) rather than raising a single-clip error. (If `In` and `Out` span >2 clips, Studio offers `Play Range` / `Export Range` preview and notes chunk editing operates within one clip or across one adjacent cut.)

#### Storage, Checkpoints & GC Safety (`store.py`, `takes.py`, `project_store.py`)
- **Patch segment files:** Saved in `output/h3_sequences/<seq>/` with stem `patch@<patch_id>` (`patch@<id>.mp4`, `patch@<id>.safetensors`, `patch@<id>_last.png`) and recorded in `manifest["patches"]` (including `base_take` = host clip's active take `created` ID). Re-rendering a patch archives the previous version to `takes/patch@<id>_<ts>/` via `SaveSegment.save_patch()` (mirroring `save_layer` at `nodes.py:508-560`).
- **Takes target resolution (`takes.py:82`):** Extend `takes._target(entry)` to recognize `("patch", record["patch"])` alongside `box`, `bridge`, and `layer`.
- **Checkpoint snapshot & restore (`project_store.py:478, 553`):**
  - Extend `_manifest_entries(manifest)` to include `manifest.get("patches", [])` so `save_checkpoint` snapshots active patch take `created` IDs and `restore_checkpoint` swaps them back cleanly.
  - Because `source_take` lives on `timeline.boxes[]` / `patches[]` (not duplicated in `manifest["segments"]`), `restore_checkpoint`'s `required_stems` uniqueness check (`project_store.py:557`) has zero stem collisions.
- **Take GC & Delete Protection (`project_store.py:708-741`, `takes.py:528-560`):**
  - Extend `project_store.referenced_takes(sequence)` to return the union of:
    1. All `checkpoint.active_takes.values()` across saved checkpoints (including snapshotted `manifest["patches"]` takes).
    2. All `box.source_take` and `box.freeze.source_take` values across `current.json` AND every saved checkpoint's `timeline.boxes[]`.
    3. All `patch.source_take` values across `current.json` AND every saved checkpoint's `timeline.boxes[].patches[]`.
  - `takes.delete()` and "Prune unusable" skip any take whose immutable `created` ID is in `referenced_takes(sequence)` and report a clear count/reason (e.g., `"Kept 2 takes referenced by split clips, active comps, or checkpoints"`).

#### Whole-Clip Compositing in `stacks.py`
Expand `stacks.substitute()` (`h3_continuity/stacks.py:102`) from `if clip_id in timeline.layers` to `if clip_id in timeline.layers or has_clip_edits(timeline, index)` (true when any of `trim_in > 0`, `trim_out != null`, `source_take != null`, `freeze != null`, or active non-stale rendered `patches[]` is present).

1. **Base video resolution:** If the box has a native `manifest["segments"]` entry, use it; if it has `source_take` (split right-half) or `freeze`, resolve `source_take` across active `manifest["segments"]` first, then `takes.saved_takes(folder)` by immutable `created` ID.
2. **Stale AI patch filter:** Before compositing, skip any rendered AI patch (`ai_chunk`, `keyframe_chunk`, `ai_audio_only`) whose manifest `base_take != base_entry["created"]` (treated as auto-bypassed and surfaced as stale in status/UI).
3. **Single-pass VAE fast path (Spike Mandate #2):** When a clip has exactly ONE active non-stale `ai_chunk` / `keyframe_chunk` patch whose `patch@<id>.mp4` was decoded in a single full-clip pass (`total <= 362f` via workflow `VAEDecode` + post-processing, matching clip `[trim_in : trim_out]`), `fade_in == 0`, `fade_out == 0`, and no legacy `layers[]`, `stacks.build` takes video frames directly from `patch@<id>.mp4` (preserving full upscale/RIFE/HDR/grade fidelity with zero splice) while `stacks._sound` independently selects `keep_original` vs `regenerate` audio.
4. **General compositing path (multiple patches, `>362f` windowed patches, promoted takes, non-zero fades, trims, or legacy layers):**
   - Preserve clip's native codec (`H.264`/`HEVC`), color space (`SDR yuv420p` or `HDR yuv420p10le`), resolution, and FPS (`stacks.py:209-231`).
   - Apply legacy `layers[]`/`switch` first (if present).
   - For each active non-overlapping non-stale patch in `[in_frame, out_frame)`:
     - Resolve patch entry via `patch.source_take` (if pinned split/promoted take) or `manifest["patches"]` (by `patch.id`).
     - Decode patch frames aligned to `[in_frame, out_frame)` (for full-clip `ai_chunk`: slice `[in_frame : out_frame)`; for `>362f` windowed `ai_chunk`: slice offset from `prefix_start_L`; for `kind="take"`: slice `[in_frame : out_frame)` of `source_take`; for `audio_patch` / Arm D: zero video work—pass base pixels straight through!).
     - Blend in native YUV 4:2:0 using linear ramps over `fade_in` (`0..12f`) at `in_frame` and `fade_out` (`0..12f`) at `out_frame`.
   - Slice final frames to `[trim_in : trim_out]` (or repeat `source_frame` for `freeze`), mux audio via generalized `stacks._sound`, and write content-fingerprinted `stack@<clip_id>.mp4` + waveform.
5. **Audio compositing (`stacks._sound` generalized):**
   - Per span over `[trim_in : trim_out]`:
     - `keep_original`: keep base clip waveform samples 100% untouched.
     - `regenerate` (visual+audio patch or `kind="take"`): splice patch waveform using `media.assemble_audio` (with `15–100ms` cosine crossfade at boundaries; avoid 0ms hard cut when `local == 0` by applying a `20ms` equal-power overlap fade over neighboring samples).
     - `mute` / `duck` (M2 CPU): apply `0.0` or `10**(gain_db/20)` gain envelope with `20ms` cosine ramps directly on base waveform.
     - `ai_audio_only` (M2 Arm D): splice raw-decoded patch audio `[in_sample : out_sample]` into original base waveform with `15–25ms` cosine crossfade, preserving bit-identical original audio outside the edited range.
6. **Continue-after-trimmed/patched rule (B2):** `timeline.parse()` allows a following `Continue` (`cut: false`) after clips with `trim_out` or `patches[]` (soft `seam_warnings` when the tail changes, never hard rejection; legacy `box.layers[]` retains its existing `video-layers-1` rules unchanged).

---

### 5.4 H3 Rendering Engine Recipes & Drop-In ComfyUI Graph Wiring

All patch recipes maintain **100% drop-in compatibility** with existing `H3C_Timeline → Sampler → VAEDecode / VAEDecodeAudio → [optional upscale / 48–72fps RIFE / HDR / grade] → H3C_SaveSegment` workflows — **no new router node required**. Make `H3C_SaveSegment.images`, `audio`, and `guide_frames` **lazy** (`check_lazy_status()`) so audio-only runs skip video decode and post-processing cleanly.

#### Recipe 1 (Milestone 1) — Visual Chunk Edit (Arm A + Two Honest Exit Modes)
Triggered when `render_patch = patch_id` is passed to `H3C_Timeline` for `kind == "ai_chunk"`:

1. **Resolve base latent:** Load base clip's `.safetensors` AV latent (`seg_NNNN` or `source_take`), noting its leading `context_frames` ($0$ for fresh clips, $17c+5$ for continuing clips), total saved run length $\text{total} = 17T + 5$, and `base_take = base_entry["created"]`.
2. **Compute exact zero-VAE-reencode window (`patches.compute_window`):**
   - Map clip-local `[in_frame, out_frame]` into saved-run latent space $L = \text{context\_frames} + f$ and snap using Section 3.2 ($\text{prefix\_start}_L = 17p$, $C' = 17a+5$, $N = 17m-5$, $E' = 17b+5$).
   - If `exit_mode == "continue_to_end"` (or $\text{total} - \text{out}_L < 5$): drop suffix pin and set $\text{edit\_end}_L = \text{total} = 17T + 5$, giving exact valid window $W = \text{total} - \text{prefix\_start}_L = 17(T - p) + 5$.
   - **Full-clip single-pass vs `>362f` windowed output (Our Call — Drop-in Graph Wiring):**
     - **Clips $\le 362\text{f}$ ($\text{total} \le 362$):** `H3C_Timeline` outputs the **full $[0..\text{total})$ latent** to the Sampler (pinning $[0..\text{edit\_start}_L)$ and $[\text{edit\_end}_L..\text{total})$ with `noise_mask = 0`, matching the Arm A GPU spike). The workflow's own `VAEDecode` AND any user upscale, 48–72fps RIFE, color grade, or HDR pipeline run natively in ONE single pass—eliminating the `+1.0` causal-VAE seam and `+3.12` cross-VAE color shift while matching post-processed base clips seamlessly!
     - **Windowed clips $> 362\text{f}$ (up to $991\text{f}$ with `H3C_ContextWindows`):** `H3C_Timeline` outputs the exact window $[\text{prefix\_start}_L..\text{suffix\_end}_L)$ including full $C'$/$E'$ overlap context ($W \le 362$, or $\le 991$ with `H3C_ContextWindows`), so the workflow's `VAEDecode` + post-processing runs on the window, `SaveSegment.save_patch()` splices the updated latent tokens into the full `.safetensors`, and `stacks.py` splices the decoded post-processed frames seamlessly.
3. **Construct latent & masks (`latents.py`):**
   - Prefix pin via `build_continuation` (freezing $[0..\text{edit\_start}_L)$ on full-clip runs or $[\text{prefix\_start}_L..\text{edit\_start}_L)$ on $>362\text{f}$ windowed runs; exact zero-VAE-reencode token slice, `video_mask = 0`, `audio_mask = 0` when carrying audio).
   - If `exit_mode == "keep_ending"` and $E' \ge 5$: suffix pin via `build_ending` (freezing $[\text{edit\_end}_L..\text{total})$ on full-clip runs or $[\text{edit\_end}_L..\text{suffix\_end}_L)$ on windowed runs; exact zero-VAE-reencode token slice, `video_mask = 0`, `audio_mask = 0`).
   - Active region $[\text{edit\_start}_L, \text{edit\_end}_L)$: `video_mask = 1.0` (**NEVER fractional `< 1.0`** per Arm B2 spike proof!).
4. **Conditioning & `@chunk` Prompt Syntax (`conditioning.py`, Our Call):**
   - **Dedicated `@chunk` token:** Reserve **`@chunk`** (shown as a mention chip in the Patch Inspector and emitted by `/h3c/story/chunk-edit`) to refer to the original clip's chunk (`<Video 1>`).
   - **External ref-video shifting:** When `ref_mode == "video_ref"` (default), `@chunk` occupies `<Video 1>` (original chunk sliced on the `17k + 5` grid covering $[\text{edit\_start}_L, \text{edit\_end}_L)$, read directly from saved H3 video latent when $\text{ref\_start}_L \bmod 17 = 0$ with 2fps frames for Qwen3-VL), and any user-wired `H3C_Timeline.videos` `@video1..2` automatically shift to `<Video 2..3>` (max 2 external ref videos alongside `@chunk`, respecting H3's 3-ref-video slot cap), alongside user `@imageN`/`@audioN` refs.
   - **Silent backward-friendly alias:** Accept `@video1` as a silent alias for `@chunk` **ONLY when no external `H3C_Timeline.videos` are wired**, preventing any collision with `video_slices` workflows.
   - **Loosen / Drop Reference (`ref_mode == "no_video_ref"`):** Omit `@chunk` (`<Video 1>`) and run T2VA or REF2VA with only user `@imageN`/`@audioN`/`@videoN` when rewriting dialogue or major motion so H3 does not replay the original mouth movements or blocking.
5. **Enable `H3C_ContinuityProtection` (`protection.py:98-107`):**
   - Lift `passthrough_reason()` exclusion for `patch` runs (`'patch'` is NOT in `('bridge', 'replacement', 'layer')`, and wire `segment.protection_source` explicitly to the base clip's own `seg_NNNN` latent so mean/std/HF stabilization locks directly to the host clip's exposure and color).
   - Respect existing incompatibility guard with `H3C_ContextWindows` and `H3C_DiskCache`.
6. **Save Patch (`SaveSegment.save_patch()`):**
   - Strip leading `context_frames` from decoded `images` (matching regular continuing segments) so full-clip `patch@<id>.mp4` spans exact clip-local `[0..rendered_frames)` (or `[prefix_start..suffix_end)` for `>362f` windowed patches).
   - Save `patch@<id>.mp4` + `patch@<id>.safetensors` (recording **`base_take`** in `manifest["patches"]`), archive any prior take to `takes/patch@<id>_<ts>/`, and trigger `stacks.substitute` unless `defer_full_video=True`.
   - **Defaults:** `audio_mode = "keep_original"` (preserves original clip waveform cleanly in `stacks._sound`; user may toggle **"Regenerate Video + Audio"**), `exit_mode = "keep_ending"` with `fade_in = 0, fade_out = 4` (or `fade_out = 0` for `continue_to_end`).

#### Recipe 2 (Milestone 2) — Audio-Only Range Patch (CPU Instant + Arm D AI Regen)
- **CPU Instant (`audio_mode` in `{"mute", "duck"}`):** Zero GPU queue. Mutates `patch` metadata (`gain_db`), immediately rebuilds `stack@<clip_id>.mp4` audio stream on CPU in `<1s` with `20ms` cosine ramps.
- **Arm D AI Audio Regeneration (`audio_mode == "ai_audio_only"`):**
  - Load base clip's intact `.safetensors` AV latent (`seg_NNNN` / `source_take`), accounting for its leading `context_frames`.
  - Set `video_mask = 0` across all video tokens (100% locked); set `audio_mask = 1.0` ONLY on saved-run audio ticks `[floor((context_frames + in_frame) * 40 / 24) : ceil((context_frames + out_frame) * 40 / 24)]` (`40 Hz`).
  - Run T2VA with user/AI audio prompt (zero `<Video 1>` attention overhead → ~82s, ~2× faster than REF2VA).
  - **Drop-in lazy `H3C_SaveSegment` execution (Our Call):**
    - `H3C_SaveSegment.check_lazy_status()` **omits `images` and `guide_frames`** → ComfyUI skips `VAEDecode`, upscale, RIFE, and color grade completely (zero video GPU work!), and `save_patch()` stream-copies original video packets from the base segment `.mp4`.
    - **Raw audio decode with clean fallback:** Prefer `audio_vae` stashed on `SegmentPlan` (from `H3C_Timeline.audio_vae` when wired — skipping the workflow `audio` input too and decoding raw without `VAEDecodeAudio`'s global `std*5` limiter); when `H3C_Timeline.audio_vae` is not wired, lazily request the workflow's `audio` input (`VAEDecodeAudio`) instead. In both paths, splice `[in_sample : out_sample]` (offset past `context_frames`) into the original waveform with a **`15–25ms` cosine crossfade** and record `base_take` in `manifest["patches"]`.

#### Recipe 3 (Milestone 2) — Keyframe-First Surgical Still Fix (`kind == "keyframe_chunk"`)
- User parks playhead at clip-local frame `k` inside `[in_frame, out_frame]`, clicks **Fix Still Frame** (runs existing `H3C_MiniMaxH3ImageStill` starting from extracted frame `k`, OR lets user upload a manually retouched PNG saved to `pictures/`).
- Renders using Recipe 1 (Arm A `REF2VA` + `@chunk` + exact pins + `H3C_ContinuityProtection` + drop-in single-pass decode) **plus** `MiniMaxH3AddGuide` anchoring `keyframe_image` at relative `frame_idx = (context_frames + k) - output_start_L` (`output_start_L = 0` for full-clip $\le 362\text{f}$ runs, `prefix_start_L` for windowed $>362\text{f}$ runs; reusing existing `shot_preview.py` guide wiring).

#### Recipe 4 (Milestone 1) — Upgraded Insertion Bridges + AI Draft Bridge
- **Unblock on trimmed, split, exact-length, outdated (`kept`), and patched/stacked clips (B2):**
  - `h3_continuity/timeline.py:544-547` & `web/h3c_timeline_model.mjs:365` (`keptBridges`): allow insertion bridges adjacent to boxes with `trim_in`/`trim_out`, `source_take`, `patches[]`, or `layers[]`.
  - `h3_continuity/bridges.py:47-51` & `web/h3c_timeline_model.mjs:447-460` (`bridgeProblem`): remove the `dropped_frames > 0` block on insertion bridges; require only `visible_frames(before) >= 5` and `visible_frames(after) >= 5`.
  - `h3_continuity/bridges.py:163` (`bridges.states()`): allow Insertion Bridges on **`kept` (outdated)** clips whenever both sides have resolvable rendered edge footage (not only `done`), so users can bridge seamlessly right after converting a disrupted seam to `Cut` or adjusting trims.
- **Edge Latent Extraction (`timeline_node.py:1069-1104`, `bridge()`):**
  - Compute available edge budgets `c_frames = min(context_frames, canon_floor(visible_frames(before)))` and `e_frames = min(context_frames, canon_floor(visible_frames(after)))` where `canon_floor(n)` snaps down to `17k + 5 >= 5`.
  - **Fast path (unpatched & on-grid):** When the closing `c_frames` of `before` (at saved-run `start_L = context_frames + visible_end - c_frames`) or opening `e_frames` of `after` (at `start_L = context_frames + visible_start`) lie inside an intact segment (or single active non-faded `patch@<id>.safetensors`) with `start_L % 17 == 0`, slice video + audio tokens directly from `.safetensors` (zero VAE re-encode).
  - **Off-grid or composited `stack@` edge path:** Because `stacks.py:260` stores placeholder zero latents in `stack@<clip_id>.safetensors`, whenever a bridge edge is off the 17f grid OR touches a faded patch/`layers`/`freeze`, ensure `stack@<clip_id>.mp4` is current, read the exact `c_frames` / `e_frames` pixels + waveform slice, and encode video via optional `H3C_Timeline.vae` (matching `latents.window(..., vae=vae)` at `latents.py:158-175`). For `carry_audio=True` on composited audio edges, encode the sliced waveform with optional `H3C_Timeline.audio_vae` when wired (falling back to intact base audio ticks if audio is unedited, or surfacing a clear message asking to wire `vae` / `audio_vae` only when re-encoding is actually required).
- **Edge-Digest Staleness Tracking:** Store `before_edge_digest` and `after_edge_digest` (hashing the backing take `created` ID, edge frame span, and any edge-overlapping active patch take ID) in `bridges.record()`. Changing an adjacent `trim_out` / `trim_in` or patching an edge marks the bridge stale cleanly in `BridgePanel`.
- **AI Draft Bridge:** Add **"AI Draft Bridge"** button inside `BridgePanel` (`web/h3c_bridges.mjs`) using `story_backend` (`text_generator` / HTTP) with the closing keyframes of `before`, opening keyframes of `after`, and both clips' beats/prompts to propose a transition prompt.
- **Replacement Bridges Verdict:** Keep `replacement.UNAVAILABLE = True` (`h3_continuity/replacement.py:16-17`) per GPU spike proof.

---

### 5.5 Multi-Take Batching Contract (`1..6` Takes)

Both whole-clip rendering (`boxRenderButton`) and chunk patch rendering (`Render Chunk`) expose a compact **`Takes: [1 ▾]`** selector (`1..6`, default `1`). Implementation MUST enforce all 4 contract fixes identified in `#16`:

1. **Pre-allocated Unique Seeds (Fixes ComfyUI Prompt-Cache Deduplication):**
   - In `web/h3c_timeline_editor.mjs` (`queueBox` / `queuePatch`), when `count > 1`, pre-allocate an array of `count` distinct 64-bit seeds: `[run0_seed, ...uniqueRandomSeeds(count - 1)]`.
   - `run === 0` honors the clip/patch's saved `seed` when `seed_mode !== 'randomize'` (or rolls a fresh seed if `'randomize'`); runs `1..count-1` always receive distinct random seeds via `postRun(..., { seedOverride })` **without overwriting a fixed saved seed**. Commit timeline state ONCE before the loop.
2. **Unified Target Selector (Fixes Skipped Layer/Patch Seeds & Extends `queue`):**
   - Standardize transient per-run render keys on the submitted timeline payload: `{ render_box?, render_bridge?, render_layer?, render_patch?, render_seed?, defer_full_video? }` (all listed in `UNSAVED` / stripped from persisted `current.json` and manifest records).
   - Apply the same `1..6` unique-seed allocator across `box`, `layer`, and `patch` targets.
   - Extend `web/h3c_timeline.js:328` (`013ebb5` already passes `layer`) so `queue` accepts `(count, box, bridge, receipt, layer, patch)`.
3. **Single-Run `rebuild` Receipt (Fixes Runs `2..N` Failure on `Ctrl+Click` Rebuild):**
   - When `rebuild === true` and `count > 1`, pass `approval.receipt` **ONLY on `run === 0`** (`run === 0 ? approval?.receipt : null`). Run 0 archives downstream segments via `regeneration.commit()`; runs `1..count-1` run cleanly as in-place re-renders of the same clip without failing stale-manifest receipt checks (`nodes.py:415-417`).
4. **`SaveSegment.save_patch()` & Deferred Full-Video Rebuild:**
   - Add `SaveSegment.save_patch()` mirroring `save_layer()` (`nodes.py:508-560`): writes `patch@<id>.mp4` + `.safetensors` (recording `base_take`), archives prior take into `takes/patch@<id>_<ts>/`, updates `manifest["patches"]`.
   - Pass `defer_full_video = (run < count - 1)` on batch runs `0..count-2` so `rebuild_full_video` / `track_output` runs **once** after the final take lands (instead of re-encoding `full_video` `N` times during a batch). All `N` generated takes are immediately playable, ratable, comparable, and compable in the `Takes` tab & `stackEl`.

---

### 5.6 Classic Studio UI Layout (`013ebb5`), Chunk Edit UX, Playhead Fixes & NLE Ergonomics

#### Preserving the Classic 3-Column Studio Shell (`013ebb5`)
Keep the classic 3-column grid restored in `013ebb5` (`div.h3cx-main`: Left References sidebar, Center Stage + `Viewer | Story | Cast | References` top nav with inline Story & Checkpoints + `h3c_project_switch.mjs`, Right Contextual Inspector, Bottom Timeline Dock) intact. All new editing capabilities slot cleanly into existing extension points:

```
+---------------------------------------------------------------------------------------------------+
| [✕] project_name  [Summary]  [Saved · Checkpoints ▾]     [Undo][Redo][Hist][New][⚙][Download]    |
| [Conditional Activity / Non-blocking Conflict or External-Sync Banner / Soft Seam Warnings]       |
+------------------+--------------------------------------------+-----------------------------------+
| Left Library     | [Viewer] [Story*] [Cast] [References]      | Right Contextual Inspector        |
| (existing 256px  | (*inline Story + AI backend/media mode)    | (clip | patch* | audio | text |   |
|  References      +--------------------------------------------+  overlap)                         |
|  sidebar)        | [Full | Clip N take | Compare] [Pin] [Tab] |                                   |
|                  | +----------------------------------------+ | WHEN TARGET = CLIP:               |
|  @image1..16     | |                                        | |  Clip N · 5.88s [Play join*][◀▶]  |
|  @audio1..3      | |              VIDEO STAGE               | |  [Takes 1..6 ▾] [Render Clip N]   |
|  @video1..3      | |    (scrubs synced to unified playhead) | |  [Prompt][Shots][Takes*][Settings]|
|                  | +----------------------------------------+ |  *Takes adds "Add to Comp" btn    |
|                  | [◀◀][-1f][▶][+1f][▶▶] 00:02.12 (f52)       |                                   |
|                  | [In [][Out ]][Loop] [Split S][Branch][Frz] | WHEN TARGET = PATCH (Chunk Edit): |
|                  | [ ✦ Edit Chunk with AI ]                   |  Chunk f39–f85 (1.92s) [👁 A/B]   |
|                  +--------------------------------------------+  Snapped H3 window: f39–f85 (46f) |
|                                                               |  [Stale banner if base_take != T] |
|                                                               |  ▸ AI Assist Chat (multi-turn)    |
|                                                               |    [Ask AI what to change...]     |
|                                                               |    → drafts prompt + mode below   |
|                                                               |  H3 Edit Prompt ([@chunk] chip)   |
|                                                               |  [Keep woman from @chunk...]      |
|                                                               |  Exit: (●) Keep Ending            |
|                                                               |        ( ) Edit & Continue to End |
|                                                               |  Audio: [Keep Original Audio ▾]   |
|                                                               |  [ ] Loosen / drop @chunk ref     |
|                                                               |  Fade In [0f]  Fade Out [4f]      |
|                                                               |  Takes [1 ▾]  Seed [Rnd ▾]        |
|                                                               |  [       Render Chunk        ]    |
|                                                               |  [Promote to Clip] [Delete Patch] |
|                                                               |  Patch Takes (Play/Compare/Use)   |
+------------------+--------------------------------------------+-----------------------------------+
| Timeline  [+ Clip] [Render next] [Render N remaining] [Markers M]     Zoom [−][100%][+][Fit]      |
| [Stills strip aligned to --h3ct-track-head & visible_frames]                                      |
| 0s       ◆m1      5s               10s              15s              20s   <-- Ruler + Markers    |
|   [|  #1  5.8s  ▓▓[==In..Out==]▓▓  |][|  #2  4.0s  |][#3  5.2s]            <-- Trim handles +     |
|      ^-- unified playhead overlay spanning Ruler + Tracks + Stack + Audio      [In,Out] + 17f     |
| +-----------------------------------------------------------------------------------------------+ |
| | Clip #1 Comp & Patch Lanes (upgraded stackEl)         [+ Add Take] [Instant / GPU Flatten]    | |
| |   Base Take    [██████████████████████████████████████████████████████████████████]           | |
| |   AI Patch #1  [           👁 [██ red sweater (3 takes) ██]                       ]           | |
| |   Take #2 Comp [  👁 [██ take 20:41 ██]                                           ]           | |
| +-----------------------------------------------------------------------------------------------+ |
| [Audio Lanes & Waveforms aligned to --h3ct-track-head]                                            |
+---------------------------------------------------------------------------------------------------+
```

#### Closing Remaining Playhead / Alignment / `Play join` Gaps on `013ebb5` (Milestone 1 Gate)
`013ebb5` already fixed track-aware `boxStart` (`web/h3c_studio.mjs:23`). Close the remaining 3 verified bugs plus `visibleFrames`/`trim_in` updates before enabling frame-accurate editing:
1. **`visibleFrames` & `trim_in` in playhead mapping (`web/h3c_studio.mjs:23, 2304, 2321`):** Update `timelineFrameOf(video)` and `seekTimeline(frame)` (and sequential fallback of `tracks.startFrame`) to use `model.visibleFrames(state, index)` and `trim_in` offset when viewing a trimmed clip's take.
2. **Missing playhead in `tracks` mode (`web/h3c_timeline_editor.mjs:1902`, `web/h3c_track_editor.mjs:66`):** Replace the separate `playheads[1]` inside hidden `trackEl` with a single unified playhead overlay spanning `rulerEl`, `trackEditor`/`trackEl`, `stackEl`, and `audioLanes`, positioned relative to the active lane origin.
3. **`--h3ct-track-head` misalignment (`web/h3c_track_editor.mjs:67-71`, `h3c_timeline_editor.mjs:1910`, `h3c_audio_lanes.mjs:367, 499`):** Align `playheads[2]`, `AudioLanes` width/drag measurement, `stackEl`, and `stillsEl` clip placement to `--h3ct-track-head` (`68px` desktop / `96px` touch in `tracks` mode, `0px` in legacy mode) AND map positions via `tracks.startFrame` + `visibleFrames`.
4. **Hidden `Play join` button (`web/h3c_timeline_editor.mjs:2918`):** Change `this.clipActions.closest?.('.h3cs')` to `this.clipActions.closest?.('.h3cx-studio, .h3cs')` so `Play join` renders in Studio.

#### Contextual AI Chunk Edit UX (Direct Prompt + Optional Multi-Turn AI Assist)
1. User marks `[In, Out]` via Stage transport (`I`/`O` or buttons) or dragging on the clip/ruler, then clicks **`Edit Chunk with AI`** (or clicks an existing patch bar in `stackEl`).
2. Right Inspector switches to `Studio.inspect({ kind: 'patch', boxId, patchId })`.
3. **Two harmonious paths to the H3 edit prompt:**
   - **Direct edit:** Type or tweak the H3 prompt directly in the prompt textarea (with **`@chunk`** mention chip alongside `@imageN`/`@audioN`/`@videoN`) and click **Render Chunk**.
   - **Optional Multi-Turn AI Assist:** Type a natural request (e.g., *"Her left hand glitches at 2s; make her keep both hands resting on the table"*). Studio calls `/h3c/story/chunk-edit` backed by `story_backend` (`text_generator` or HTTP), sending:
     - The `[In, Out]` chunk media routed by model family (`videos.video1` / `videos+audios` / sampled keyframes).
     - The clip's current `beat`, `prompt`, Cast entries, and `[In, Out]` duration (`N` frames / seconds) plus `ai_history` for follow-up refinement turns.
     - System instructions teaching H3's physics: reference the original chunk as `@chunk`; for short `<3s` `Keep Ending` edits, favor in-place visual fixes or explicitly describe returning to the exit pose before `Out`; when the user asks for a major blocking/action change, recommend `Edit & Continue to End` (or `Loosen @chunk Reference` for dialogue changes).
   - AI returns structured JSON (`{ prompt, exit_mode, audio_mode, loosen_ref, note }` with lenient prose fallback) and populates the **Direct H3 Prompt** + suggested toggles with a brief explanation. **Never auto-queues GPU**—user reviews/tweaks and clicks **Render Chunk**.
4. Clicking **`👁 Bypass`** toggles `patch.bypass` instantly, rebuilding/playing Original vs Patched for fast A/B inspection (and `Compare` in Stage syncs playback timestamps cleanly). If the base clip take changes (`base_take != current`), stale AI patches appear auto-bypassed with a prominent **"Re-render patch on new take"** button.

#### Core NLE Ergonomics & Keyboard Shortcuts
All plain-key shortcuts in `Studio.key()` (`web/h3c_studio.mjs`) ignore events when `document.activeElement` is an `<input>`, `<textarea>`, `<select>`, or `[contenteditable]`:

| Shortcut / Gesture | Behavior |
|---|---|
| `Space` | Play / Pause Stage video |
| `J` / `K` / `L` | Shuttle reverse (step-back / 1× / 2×) / Pause / Forward (`1×` / `2×` playbackRate) |
| `←` / `→` | Step exact `−1` / `+1` frame (`±1/24s`, pausing if playing) |
| `Shift+←` / `Shift+→` | Step exact `−17` / `+17` frames (H3 latent-grid stride!) |
| `I` / `O` | Set `[In, Out]` marker at current playhead (`Alt+X` clears range) |
| `S` | Non-destructive Razor Split at playhead (`source_take` on rendered clips) |
| `M` | Drop / edit Timeline Marker at playhead (`markers[]` on ruler; snap target) |
| `Delete` / `Backspace` | Delete selected clip(s) or selected patch (Ripple in sequential/default; `Shift+Delete` Lift Delete leaving gap in `tracks` mode) |
| `Shift+Click` / `Ctrl/Cmd+Click` / Marquee drag | Multi-clip selection supporting grouped Move and grouped Delete |
| `Drag clip left/right edge` | Non-destructive `trim_in`/`trim_out` on rendered clips (in `tracks` mode, left-trim advances `box.start` by `Δtrim_in`; unrendered clips still drag `box.frames`) |
| `Shift+Drag` | Bypass snap; on trimmed clip body = Slip trim; on shared trimmed seam = Slide trim (`A.trim_out`, `B.trim_in`, and `tracks` `B.start` in lockstep) |
| `Ctrl/Cmd+Z` / `Ctrl/Cmd+Shift+Z` (`Ctrl+Y`) | Undo / Redo (covers trim, split, patch CRUD, bypass, comp promote, flatten, markers) |
| `Ctrl/Cmd+Click` on Render | Rebuild ending (`rebuild=true`, single-run receipt on run 0) |
| `Ctrl+Wheel` | Timeline zoom (up to 16×) |

- **Upgraded `stackEl` & `TrackEditor.clip` parity:** Render patch/layer count badges and color-coded on-screen stripes on BOTH `trackEl` AND `TrackEditor.clip`. Selecting any clip with `patches[]` or `layers[]` expands `stackEl` as **Clip Comp & Patch Lanes** (base take + promoted takes + AI patches + audio patches + legacy layers) with per-lane `👁 Bypass` toggles, stale-patch indicators, fade handles, take counts, `+ Add Take`, and transparent **`Instant Flatten`** / **`Flatten & Encode Latents (GPU)`** button.

---

## 6. Phased Delivery Roadmap & Verification Strategy

### Milestone 1 — Core Video Editing Studio
1. **M1.1 — `013ebb5` Gap Closure & Standalone `Generate Text` Multimodal Wiring:** Branch directly off `013ebb5`; fix `web/h3c_timeline_editor.mjs:1702` (`feedbackEl` gate), `web/h3c_timeline_editor.mjs:2918` (`Play join` selector), `web/h3c_timeline.js:328` (`queue(..., patch)`), and remaining `tracks`-mode playhead/offset bugs; add `H3C_ChunkMediaSource` outputting `(IMAGE, AUDIO)`, upstream `CLIPLoader` model-family auto-detection + `Auto | Video+Audio | Video | Keyframes` override in `story_backend.py`, and standalone `examples/h3c_timeline_generate_text_editing.json` with zero `H3C_Story`.
2. **M1.2 — `clip-edits-1` Data Model, `layout_key()`, Compositor, Flatten & GC Safety:** Add `trim_in`/`trim_out`/`source_take`/`freeze`/`patches[]`/`markers[]` (no `active_take` on timeline JSON; `manifest["patches"]` authoritative with `base_take` staleness & auto-bypass), `visible_frames`, `CLIP_EDITS_FEATURE = "clip-edits-1"`, remove raw `box.start` from `layout_key()` unless locked audio/text/video_slices shift (updating `test_tracks.py` & `test_track_generation.py`), non-overlapping active patches invariant, generalized `stacks.py` compositor (with single-pass fast path & generalized `_sound`), two-tier Flatten (`Instant Flatten` CPU lossless + `Flatten & Encode Latents (GPU)`), `SaveSegment` lazy inputs (`check_lazy_status()`) + `save_patch()`, `takes._target("patch")`, and extended `project_store.referenced_takes()` + `_manifest_entries()` checkpoint/GC protection.
3. **M1.3 — Visual Chunk Edit Engine (Arm A) & Tail-Continuation Carry:** Implement `patches.compute_window` (exact zero-VAE-reencode 17f saved-run grid + near-edge clamps), Arm A `REF2VA` + `@chunk` (`<Video 1>`, shifting external `@video1..2` to `<Video 2..3>`, silent `@video1` alias only when no external videos wired, plus `Loosen/Drop @chunk` toggle), full-clip $\le 362\text{f}$ drop-in single-pass latent output + $>362\text{f}$ windowed splice, `Keep Ending` vs `Edit & Continue to End`, `H3C_ContinuityProtection` patch enablement (`protection.py:98-107` + clip-rooted `protection_source`), soft `seam_warnings` + `H3C_Timeline` continuation carry from trimmed (`trim_out`) and tail-patched clips (enabling native Branch from Frame & `Re-render from i+1`), and `/h3c/story/chunk-edit` multi-turn AI Assist endpoint.
4. **M1.4 — Multi-Take Batching (`1..6`) & Insertion Bridge Upgrades:** Implement all 4 batching contract fixes (pre-allocated distinct seeds, unified target selector, run-0-only `rebuild` receipt, `defer_full_video`); unblock insertion bridges on trimmed/split/exact/`kept`/patched/stacked clips (`bridges.states()` + `latents.window` + `stack@` edge encoding with optional `vae`/`audio_vae` + `before_edge_digest`/`after_edge_digest` staleness + `AI Draft Bridge`); keep `replacement.UNAVAILABLE = True`.
5. **M1.5 — Classic Studio Editing UI & NLE Ergonomics:** Add Stage NLE transport bar + keyboard shortcuts; `[In, Out]` bracket + subtle 17f snapped ticks + cross-cut seam routing; non-destructive left/right Trim (`box.start` advance on left-trim in `tracks` mode), Slip/Slide, Razor Split (`S`), Branch from Frame, Freeze Frame, Ripple vs Lift Delete, Multi-select, Timeline Markers, Chunk Patch Inspector (Direct Prompt w/ `@chunk` chip + AI Assist + Patch Takes + stale re-render CTA), `Takes` "Add to Comp", `Promote to Clip`, `Instant Flatten` / `Flatten & Encode Latents (GPU)`, and upgraded `stackEl` + `TrackEditor.clip` badges.

### Milestone 2 — Surgical Extensions (Same `[In, Out]` + `box.patches[]` Architecture)
1. **M2.1 — Audio-Only Range Patch:** Add CPU instant `mute`/`duck` (`gain_db` + `20ms` cosine ramps in `stacks._sound`) AND Arm D AI audio-only regeneration (`video_mask=0, audio_mask=1` on `[in_tick:out_tick]`, lazy `H3C_SaveSegment` skipping `images`/post-processing, stream-copying original video packets, raw `audio_vae` decode w/ lazy `VAEDecodeAudio` fallback + `15–25ms` waveform crossfade splice).
2. **M2.2 — Keyframe-First Surgical Still Fix:** Wire `Fix Still Frame` (`H3C_MiniMaxH3ImageStill` / uploaded still) into `kind: "keyframe_chunk"` patches using Arm A + `MiniMaxH3AddGuide` at `(context_frames + k) - output_start_L`.

### Deferred / Future
- Spatial brush-mask video inpainting via `MiniMaxH3FunControlNetApply` (separate opt-in `ModelPatch` checkpoint).

### Verification Strategy
1. **Automated Unit & Integration Tests:**
   - **Python (`pytest`):** `clip-edits-1` serialization & backward-compat read-only guard; `visible_frames` vs `rendered_frames`; `layout_key()` invariance under trims, left-trim `box.start` advance, Slide, Ripple, Freeze, Move, patches, and markers (explicitly updating `tests/python/test_tracks.py` and `tests/python/test_track_generation.py`, while still invalidating when locked `audio_clips`/`timed_text`/`video_slices` shift); exact 17f zero-VAE-reencode saved-run window math (fresh & continuing clips, interior, near-start `edit_end_L = 17r`, near-end, `continue_to_end`, $\le 362\text{f}$ full-clip vs $>362\text{f}$ windowed); `@chunk` prompt parsing/ref-shifting & silent `@video1` alias guard; non-overlapping active patch enforcement; `manifest["patches"]` authority + `base_take` staleness/auto-bypass; `source_take` split lifecycle (re-render left, delete left, re-render right, straddling patch split, checkpoint restore, `referenced_takes()` GC protection); soft `seam_warnings` + `H3C_Timeline` continuation carry from `trim_out` and tail-patched clips; two-tier Flatten (CPU lossless latent stitch vs GPU VAE re-encode eligibility); `stacks.py` compositing (SDR + HDR 10-bit preservation, single-pass fast path, `fade_in`/`fade_out`, all `audio_mode` paths, `freeze`); `protection.py` enabled on `patch` and rooted at base clip; `bridge()` on trimmed/split/patched/`kept` clips (on-grid zero-VAE + off-grid/patched `stack@` VAE/AudioVAE path + edge digests); `story_backend.py` model-family detection (`Qwen 3.5/3.8`, `Gemma 4`, `Gemma 4 31B`, `Qwen3-VL`, unknown, manual overrides) + `H3C_ChunkMediaSource`; multi-take seed uniqueness, run-0-only `rebuild` receipt, `defer_full_video`, and `H3C_SaveSegment` lazy `check_lazy_status()` + `save_patch()`.
   - **JavaScript (`node --test`):** `h3c_timeline_model.mjs` (`clip-edits-1`, trim/split/patch/comp/marker ops, cross-cut routing, soft seam warnings, undo/redo); playhead coordinate mapping across legacy & `tracks` modes with trimmed clips & insertion bridges; shortcut input-focus guards; `node tools/module_versions.mjs --check`.
   - **MCP / Agent API tests:** Full existing Python, JS, and MCP adapter test suites passing in lockstep on top of `013ebb5`.
2. **Live ComfyUI + GPU Acceptance Smoke (acquiring shared GPU lock):**
   - Run `examples/h3c_timeline_generate_text_editing.json` with zero `H3C_Story` node: verify `Generate Text` drafts a `@chunk` edit prompt seeing the sliced video chunk via `H3C_ChunkMediaSource`.
   - Render an Arm A `Keep Ending` patch AND an `Edit & Continue to End` patch through a standard `H3C_Timeline → Sampler → VAEDecode → H3C_SaveSegment` graph (and once with a post-processing/upscale node in-chain): verify `H3C_ContinuityProtection` activates, single-pass decode runs natively through `VAEDecode`, IN MAD matches spike quality (`< 3.5`), original audio is preserved by default, and re-rendering the base clip auto-bypasses the stale patch (`base_take` mismatch).
   - Verify Split (`S`) → re-render left half → export full video → save & restore checkpoint preserves right half via `source_take`, plus Branch from Frame continuing cleanly from `trim_out` without flattening.
   - Verify both `Instant Flatten` (CPU lossless) and `Flatten & Encode Latents (GPU)` produce valid first-class `.safetensors` usable by `Continue` and future patches.
   - Run a `count = 3` multi-take batch on a clip and a patch: verify 3 distinct seeds, 3 archived takes, and single `full_video` build on run 3.
   - In Milestone 2: verify Arm D audio-only patch skips `VAEDecode` via lazy `H3C_SaveSegment` (0 video decode), stream-copies video packets, and splices regenerated audio cleanly with zero clicks (tested both with and without `H3C_Timeline.audio_vae` wired).
3. **Browser Smoke (Desktop `>= 1280px` & Mobile `<= 600px`):**
   - Verify classic 3-column Studio shell (`013ebb5`) loads cleanly with zero console errors; verify unified playhead aligns across Ruler, `tracks` rows, `stackEl`, and `audioLanes`; verify `Play join` and Story `feedbackEl` are visible without `H3C_Story`; verify `[In, Out]` selection, left/right trim (`box.start` advance in `tracks` mode), `S` split, `👁 Bypass` A/B toggle, `Add to Comp`, `Instant / GPU Flatten`, and `Checkpoints` save/restore.

---

## 7. Ownership & Decision Boundary

### 7.1 User-Decided Requirements (Locked)
Every item below was explicitly settled with the user across Brainstorming, Grilling Rounds 1–3, Approach Selection, and Builder Audit (`B1`–`B4`):

| ID | Locked Decision | Spec Section |
|---|---|---|
| **Q1 / B1** | Branch directly off `013ebb5` on `feat/h3-story-rewrite-magnetic-cut` (already carries Phase A backend, post-Phase-B sync/reliability fixes, and classic 3-column Studio UI with `h3c_project_switch.mjs` + inline Story/Checkpoints); drop Magnetic Cut UI; run M1.1 as a lean gap-closure on `013ebb5`. | §5.1, §5.6, §6 |
| **Q2 / Q12 / Q17** | Standalone `H3C_Timeline.text_generator` with zero `H3C_Story` required; `H3C_ChunkMediaSource` for `TextGenerateV2` `videos`/`audios`; auto-detect CLIP family (`Qwen 3.5/3.8` video, `Gemma 4` video+audio, `Qwen3-VL`/HTTP keyframes) + manual override (`Auto \| Video+Audio \| Video \| Keyframes`); ship standalone example workflow. | §5.2 |
| **Q3 / Q9 / Q14** | Hybrid non-destructive model (`[In, Out]` creates in-clip patch by default + explicit `Split (S)`, `Promote to Clip`, `Flatten Comp to Take`); unify AI patches + audio patches + DAW-style promoted takes in dedicated `box.patches[]` (leaving `box.layers[]` untouched); strictly non-overlapping active patches w/ instant `👁 Bypass` A/B & `0..12f` fades; cross-cut `[In, Out]` auto-routes to Bridge editing. | §5.3, §5.6 |
| **Q4 / Q18** | Free `[In, Out]` snapping under the hood to exact 17f zero-VAE-reencode saved-run grid w/ subtle snapped ticks; Arm A (`REF2VA` + `@chunk` `<Video 1>` + exact pins + `H3C_ContinuityProtection` + single-pass full-clip VAE decode); reject Arm B2 fractional mask; expose two honest exit modes (`Keep Ending` vs `Edit & Continue to End`); Arm D audio-only patch (`video_mask=0, audio_mask=1`); keep `replacement.UNAVAILABLE = True`. | §3.2, §3.3, §5.4 |
| **Q5** | Phased scope sharing one architecture: Milestone 1 (Core Video Editing Studio) → Milestone 2 (Audio-only range patch + Keyframe-first still fix); `MiniMaxH3FunControlNetApply` deferred. | §2, §6 |
| **Q6** | Direct H3 prompt box + optional multi-turn AI Assist chat; always surface drafted prompt + recommended modes for review before explicit **Render Chunk** (never auto-queue GPU). | §5.6 |
| **Q7** | Default to **Keep Original Audio** on visual chunk edits, with prominent **Regenerate Video + Audio** toggle and optional **Loosen / Drop `@chunk` Reference** toggle. | §5.4, §5.6 |
| **Q8 / Q15 / B2** | Non-destructive edge-drag `trim_in`/`trim_out` on rendered clips; zero-re-render `Split (S)` via immutable `source_take` + GC protection; **soft `seam_warnings` without mutating `i+1` or hard-rejecting `Continue` in `timeline.parse()`** (reversible `trim_out` & `👁 Bypass` w/ `Keep as Cut \| Insert Bridge \| Re-render from i+1` CTAs); teach `H3C_Timeline` to carry continuation latents + guide from `trim_out` and tail-patched footage (enabling Branch from Frame natively without flattening); allow Insertion Bridges on `kept` (outdated) clips in `bridges.states()`. | §5.3, §5.4 |
| **B3** | In `tracks` mode, standard NLE left-trim (`trim_in`) advances `box.start` by `Δtrim_in` (keeping right edge anchored), and Slide/Ripple/Freeze/Move update `box.start` normally; remove raw `box.start` from `layout_key()` unless timeline-locked cues (`audio_clips`, `timed_text`, `video_slices`) shift relative to the clip (updating `test_tracks.py` & `test_track_generation.py`). | §5.3, §6 |
| **B4** | Two-tier `Flatten Comp to Take`: **Instant Flatten** (CPU lossless latent stitch when all spans are on-grid & unfaded with no audio gain/mix edits) vs **Flatten & Encode Latents (GPU, ~5s)** via ComfyUI VAE + AudioVAE when fades, off-grid trims, audio mixes, or `layers[]` are present—always yielding real `.safetensors` for downstream latent consumers. | §5.3, §5.6 |
| **Q10** | Multi-take batching (`1..6`, default `1`) on whole clips and chunk patches fixing all 4 traps (unique seeds, unified target selector, run-0-only `rebuild` receipt, `defer_full_video`). | §5.5 |
| **Q11** | Unblock Insertion Bridges on trimmed, split, exact-length, `kept`, and patched/stacked clips + `AI Draft Bridge`; keep `replacement.UNAVAILABLE` enabled. | §5.4 |
| **Q13 / Q16** | Compact NLE transport/edit bar below Stage + full NLE shortcuts (`Space`, `J/K/L`, `←/→`, `Shift+←/→`, `I`/`O`, `S`, `M`, `Delete`, Ripple/Lift, multi-select, Freeze Frame, Slip/Slide, Markers); contextual Chunk Patch Inspector; upgraded `stackEl`; close all remaining `013ebb5` playhead/alignment/`Play join`/`feedbackEl` gaps. | §5.1, §5.6 |
| **Approach** | **Approach 1** selected (Non-Destructive `box.patches[]` + Whole-Pass `stacks.py` Compositor + Lean `013ebb5` Base on Classic Studio UI). | §4 |

### 7.2 Coordinator / Spec-Author Technical Calls (**Our Call** — Verify Before Implementation)
Engineering calls filled in during specification and builder-audit resolution to keep the design unambiguous:
- **Our Call — Drop-in ComfyUI Graph Wiring & Post-Processing (#26 Q1):** Keep 100% drop-in compatibility with existing `H3C_Timeline → Sampler → VAEDecode / VAEDecodeAudio → [optional upscale / 48–72fps RIFE / HDR / grade] → H3C_SaveSegment` workflows (no new router node). Arm A outputs full `[0..total)` latents for clips $\le 362\text{f}$ so `VAEDecode` + user post-processing run natively in one pass (and `[prefix_start_L..suffix_end_L)` for $>362\text{f}$ windowed clips). Make `H3C_SaveSegment.images`, `audio`, and `guide_frames` lazy (`check_lazy_status()`) so Arm D skips video decode/post-processing completely, preferring stashed `H3C_Timeline.audio_vae` for raw audio decode and falling back cleanly to lazy workflow `audio` (`VAEDecodeAudio`) + `15–25ms` waveform crossfade splice when `audio_vae` is unwired.
- **Our Call — Authoritative `manifest["patches"]` Truth & `base_take` Staleness (#26 Q6):** Drop `active_take` from `box.patches[]` in `timeline` JSON so `manifest["patches"]` is the sole active truth (matching segments/layers/bridges; zero `current.json`/Undo desync); keep `source_take` strictly for immutable pinned references (split right-halves, straddling split patch copies, freeze holds, and promoted `kind: "take"` comps). Record `base_take` on every rendered AI patch manifest entry; whenever the base take changes (`T1 → T2`), auto-bypass stale AI patches and surface a one-click *"Re-render patch on new take"* CTA while keeping `kind: "take"` comps and CPU `mute`/`duck` active.
- **Our Call — `@chunk` Prompt Syntax & Ref-Video Shifting (#26 Q7):** Reserve `@chunk` (mention chip + `/h3c/story/chunk-edit` output) for the original clip's chunk (`<Video 1>`), automatically shifting user-wired `H3C_Timeline.videos` `@video1..2` to `<Video 2..3>` (max 2 external ref videos alongside `@chunk`). Accept `@video1` as a silent alias for `@chunk` ONLY when no external `H3C_Timeline.videos` are wired, avoiding any collision with `video_slices` workflows.
- **Our Call — Single Feature Flag (`clip-edits-1`):** Group `trim_in`/`trim_out`, `source_take`, `freeze`, `patches[]`, and `markers[]` under one `REQUIRES` / `OWN_FEATURES` flag rather than fragmenting into five flags.
- **Our Call — `stacks.py` Placeholder-Latent Rule for Bridges & Tail Carry:** Because `stacks.py:260` stores placeholder zero latents in `stack@<clip_id>.safetensors`, bridges and downstream `Continue` carries touching a faded patch/`layers`/`freeze` or off-grid trim decode pixels+audio from `stack@<clip_id>.mp4` and encode via optional `H3C_Timeline.vae` / `audio_vae` (while on-grid unpatched/single-patch edges slice `.safetensors` directly with zero VAE loss).
- **Our Call — Single-Pass VAE Fast Path vs YUV Blend:** Use `patch@<id>.mp4`'s single-pass full-clip decode directly in `stacks.py` when there is a single active non-stale visual patch with `fade_in == 0 && fade_out == 0` and no legacy layers; fall back to native YUV 4:2:0 blending when fades (`1..12f`), multiple patches, `>362f` windowed patches, promoted takes, or legacy layers are active.
- **Our Call — `Keep Ending` Default Fades & Arm D Splice Window:** Default `Keep Ending` to `fade_in = 0, fade_out = 4` (`0..12f`); splice Arm D `[in_sample : out_sample]` audio with `20ms` cosine crossfade (`15–25ms` band) so outside audio stays bit-identical.
- **Our Call — `H3C_ChunkMediaSource` Output & Gemma 4 `31B` Exclusion:** `H3C_ChunkMediaSource` outputs `(IMAGE, AUDIO)` matching `TextGenerateV2` directly; auto-detection excludes Gemma 4 `*31b*` from `Video + Audio` (`audio_config=None` in `gemma4.py`).
- **Our Call — `defer_full_video` Batch Deferral & Clip-Rooted Protection:** Defer `rebuild_full_video` until the final run (`run == count - 1`) of a multi-take batch, and point `segment.protection_source` at the base clip's own `seg_NNNN` latent so `H3C_ContinuityProtection` locks directly to host clip exposure/color.

### 7.3 Intentionally Left Open to the Builder
- Exact internal Python and JS module/helper decomposition and new filenames (e.g., `h3_continuity/patches.py`, `h3_continuity/chunk_media_nodes.py`, `web/h3c_patch_inspector.mjs`, `web/h3c_transport.mjs`).
- Exact CSS class names, visual styling details, and inline SVG icon paths matching the classic Studio dark theme on `013ebb5`.
- Exact system prompt text for `/h3c/story/chunk-edit` and `AI Draft Bridge`, plus UI microcopy/tooltips.
- Exact keyframe sampling count heuristic (e.g., `clamp(4, 8, ceil(seconds * 2))` including both boundary frames) for the `Keyframes` multimodal fallback.
- Exact pointer drag hysteresis/hit-target pixel widths for trim handles, slip/slide gestures, and marquee multi-select.
