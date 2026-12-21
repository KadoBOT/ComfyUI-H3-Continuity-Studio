# Continuous Latent Decode & Halo Audio Continuation

**Date:** 2026-12-21
**Roadmap Phase:** Phase 29 (`CL0`–`CL5`) — [Phase 29 Ledger](../../roadmap-discipline/phases/2026-12-21-continuous-latent-decode-audio.md)
**Research Audit:** [2026-12-21-prefixstream-audit.md](../../research/2026-12-21-prefixstream-audit.md)
**Prerequisite Completed:** Phase 28 (`LP0`–`LP6`, `v2.10.0`) — [Phase 28 Design](2026-12-21-long-chain-protection-v2-design.md)
**Status:** Approved by user on 2026-12-21 ("LGTM") — planning under `docs/superpowers/plans/2026-12-21-continuous-latent-decode-audio.md`

---

## 1. Intent and Observed Gaps

Phase 28 (`v2.10.0`) stabilized long-chain MiniMax H3 video generation inside the DiT and `x0` trajectory across 12-clip (~45–60s) continuing chains. However, decoding and assembling long continuing chains still exhibits four structural defects rooted in per-clip VAE decoding and rigid frozen-prefix audio carry:

1. **Per-clip `VAEDecodeAudio` loudness jumps, BigVGAN boundary pops, and multi-minute VRAM spikes (`CL1`):** ComfyUI's stock `VAEDecodeAudio` (`comfy_extras/nodes_audio.py`) independently normalizes every clip by `max(1.0, std * 5.0)`, causing audible clip-to-clip volume shifts when quiet and loud segments meet. Decoding each clip in isolation also feeds zero-padded BigVGAN state at tick 0 (boundary pops) and decodes multi-minute audio latents in one pass (unbounded VRAM).
2. **Frozen-prefix audio conflicts with external `ref_audio` / voice clips (`CL2`):** Continuing clips currently hard-freeze carried audio (`audio_mask = 0`) even when the next box introduces external `ref_audio`, voice clips, or uploaded audio lanes, causing timbre/speech collisions at the seam. Meanwhile, `latents.join_chain` performs a hard slice (`audio[..., ticks:]`) that leaves latent discontinuities whenever overlaps diverge (`audio_feather > 0`, `carry_audio=False`, or guided audio).
3. **Per-clip pixel re-encoding vs. naive full-film tensor OOM (`CL3`):** Studio's standard full-video export decodes each clip separately and blends pixels across 4-frame overlap videos, which cannot match a single continuous Video VAE pass across a scene. Conversely, naively decoding a stitched 60s–300s H3 video latent into one ComfyUI `IMAGE` tensor allocates 15–85 GB of CPU RAM (`7200 × 768 × 1280 × 3 × 4 bytes ≈ 85 GB`). Furthermore, naive per-clip audio tick concatenation drifts by `±8.33 ms/clip` (`+100 ms` over 12 clips, `+250 ms` over 30 clips) whenever `(frames - context_frames) % 3 != 0` (`124f` with `39f` context -> `85` new frames = `141.67` ideal ticks vs `142` integer ticks).
4. **No context-warmed, raw-gain single-clip AV decoder (`CL4`):** Users running live single-clip Timeline renders must still wire `SeparateAVLatent -> VAEDecode + VAEDecodeAudio`, inheriting `std * 5.0` loudness jumps, cold audio tick-0 starts, and wasted decoding of dead carried video chunks on long contexts (`90f`/`141f`).

**Success looks like:**
- Multi-minute (60s–300s) single- or multi-scene continuous latent exports run in bounded O(1) RAM (< 1 GB peak), stream directly into PyAV H.264/HEVC MP4, eliminate per-clip loudness jumps (`0.0 dB` raw/film-wide gain step), eliminate video/audio continuation seams inside every scene, and stay `< 1 ms` A/V lip-synced across 12+ clips regardless of frame cadence.
- Continuing clips with external `ref_audio` or voice clips can opt into `audio_continuation = "guide"` (native H3 `cond_audio` keyframe, `audio_mask = 1.0`) from Studio UI, Timeline JSON, and MCP without losing frozen video continuity (`carryErr = 0.0`).
- Live single-clip renders can drop in `H3C_ContextAVDecode` for halo-warmed, raw-gain audio matching continuous master export (with optional 1-chunk-warmed `new_frames_only` lightweight preview).
- Existing pixel-stitched workflows (HDR 10-bit, 48/72 fps interpolation, upscaling, multi-track, layers, bridges, replacements, patches) remain 100% intact and untouched.

---

## 2. Goals, Non-Goals, and Anti-Goals

### Goals
- **`CL1`:** Implement `h3_continuity/audio_halo.py` providing chunked overlap-discard BigVGAN audio decoding (`core_ticks=256`, `halo_ticks=40`, optional `prepend_latent` / `append_latent`, `normalize="raw" | "std5"`) and delegate `nodes.decode_raw_audio_latent` to it.
- **`CL2`:** Add sparse Timeline setting `audio_continuation: "freeze" | "guide"` (default `"freeze"`) across `timeline.py`, `latents.py`, `nodes.py`, `timeline_node.py`, `timeline_api/contracts.py`, Studio UI (`web/h3c_chain_settings.mjs`, `web/h3c_timeline_model.mjs`), and MCP (`h3_timeline_edit` `set_chain_settings` op); implement native `cond_audio` keyframe injection (`audio_mask = 1.0`, video frozen) and adaptive 4-tick raised-cosine audio latent crossfade in `latents.stitch_audio_latents` / `latents.join_chain`.
- **`CL3`:** Implement `H3C_ExportContinuousLatent` (`h3_continuity/continuous_decode.py`, registered in `extension.py` and `coverage.json`): scene-aware partitioning at `cut` / lineage / resolution boundaries, streaming Video VAE decoding directly to PyAV on both standard `ViT3DDecoder` and distilled `Sol-H3-VAE` (`NonCausalViT3DDecoder`) plus generic `VAE.decode` fallback, `CL1` Halo audio decoding with A/V drift rate-matching and `"raw"` (default) / `"film_std5"` normalization, 0-frame video cuts + zero-latency audio de-click, and optional `loop_trim`.
- **`CL4`:** Implement `H3C_ContextAVDecode` (`h3_continuity/continuous_decode.py`, registered in `extension.py` and `coverage.json`): drop-in single-clip AV decoder supporting `"full_clip"` (exact `H3C_SaveSegment` / `guide_frames` / `save_memory_frames` compatibility with `prev_audio` halo lookback and `"raw"` default gain) and `"new_frames_only"` (lightweight 1-chunk 7-token `ViT3DDecoder` warm-up + halo-warmed new-body audio).
- **`CL5`:** Run comprehensive CPU + isolated `8189` GPU verification (12-clip ~45–60s chain comparing pixel-stitched `_full.mp4` vs `_continuous.mp4` seam metrics, `rms_step_db`, `overlap_lag`, A/V sync, peak RAM; multi-scene `cut` + `audio_continuation="guide"` with `ref_audio`), complete full MCP/coverage/docs/skills/MIT attribution parity (`knoic/ComfyUI-MiniMaxH3-PrefixStream` and `sfumato-ai/tela`), and hold merge/release until ALL of Phase 29 (`CL0`–`CL5`) passes whole-branch review.

### Non-Goals (Explicitly Out of Scope for Phase 29)
- **Modifying bundled `examples/*.json` workflows:** Keep all 5 bundled workflows unchanged for now (user decision). Both new nodes are opt-in drop-in nodes like `H3C_JoinChain` and `H3C_ContextWindows`; bundled adoption can be evaluated after `CL5` GPU results.
- **Deferred Phase 30 backlog:** Dense-only `attention_override` upgrade (`q_range`, `seam_guard=1`, clean `ref_img` target, LSE) and `Deep Sink (51f)`.
- **New HTTP routes or background Studio continuous-export server jobs:** Continuous latent export requires ComfyUI's loaded `VAE` and `audio_vae` graph objects, so it lives as a ComfyUI node (`H3C_ExportContinuousLatent`) rather than an HTTP background thread.
- **Post-processing inside latent export:** Upscaling, RIFE 48/72 fps interpolation, HDR 10-bit grading, multi-track compositing, pixel-only layers, bridges, replacements, and unflattened patches remain owned by Studio's pixel assembly (`rebuild_full_video`).

### Anti-Goals (Failure Conditions Even If Code Runs)
- Materializing a full-film decoded `IMAGE` tensor (`[N_total, H, W, 3]`) in RAM during `H3C_ExportContinuousLatent`.
- Introducing any loudness step (`|rms_step_db| > 0.5 dB` on continuous steady audio) caused by per-clip or per-chunk audio normalization.
- Breaking `H3C_SaveSegment` contracts (`_write_video`, `guide_frame`, `save_memory_frames`, `{stem}_overlap.mp4`) when wired to `H3C_ContextAVDecode(video_output="full_clip")`.
- Breaking video frozen-prefix invariance (`carryErr > 0.0`) or `H3C_ContinuityProtection` when `audio_continuation == "guide"`.
- Mutating saved segment `.safetensors`, `manifest.json`, or `{name}_full.mp4` during `H3C_ExportContinuousLatent`.
- Leaving `audio_continuation` default (`"freeze"`) serialized into Timeline JSON or invalidating cached renders on existing timelines.
- Importing ComfyUI, `torch`, `folder_paths`, or `av` inside `mcp_adapter/`.

---

## 3. Approaches Considered

1. **Approach 1 — Dedicated ComfyUI Nodes (`H3C_ContextAVDecode` + `H3C_ExportContinuousLatent`) + Timeline/Studio/MCP `audio_continuation` Setting *(Selected & Approved by User)*:**
   - Expose continuous master export and single-clip context-warmed AV decode as two clean, opt-in ComfyUI nodes (mirroring `H3C_JoinChain` and `H3C_ContextWindows`), with `'raw'` audio gain as the shared default and optional `'film_std5'` on master export (`'std5'` on single-clip).
   - Expose `audio_continuation` (`'freeze'` default | `'guide'`) as a sparse Timeline key in `timeline.py`, Studio **Project settings -> Long continuing chains**, and MCP `h3_timeline_edit` (`set_chain_settings`), alongside `audio_feather` and `context_noise`.
   - Keep bundled `examples/*.json` untouched until `CL5` GPU verification completes.
   - *Why chosen:* Matches Continuity Studio's existing graph/Timeline boundary cleanly (GPU VAE work stays in ComfyUI nodes; per-timeline generation choices stay in Timeline JSON + Studio + MCP), requires zero HTTP route churn, avoids workflow migration breakage, and guarantees loudness parity between live clips and whole-film master export.
2. **Approach 2 — Studio Background HTTP Continuous Export (`POST /h3c/export_continuous`):**
   - Trigger latent decode from Studio's Play button over HTTP.
   - *Rejected:* Studio's HTTP server does not hold references to user-selected ComfyUI `VAE` / `audio_vae` checkpoints (a workflow might use standard `ViT3DDecoder` or `Sol-H3-VAE`, fp16/bf16/int8 variants, or custom patched VAEs). Loading VAEs outside the ComfyUI graph bypasses ComfyUI's `model_management` VRAM lifecycle and risks double-loading models into VRAM.
3. **Approach 3 — Swap All 5 Bundled Workflows to `H3C_ContextAVDecode` Immediately:**
   - Replace `SeparateAVLatent + VAEDecode + VAEDecodeAudio` in `examples/*.json` during Phase 29.
   - *Rejected by user:* Opt-in first, validate on GPU in `CL5`, then decide on bundled defaults separately.

---

## 4. Module Architecture & File Map

| Module / File | Responsibility | Phase Item |
|---|---|---|
| `h3_continuity/audio_halo.py` *(new)* | Chunked overlap-discard BigVGAN audio decoder (`decode_audio_halo`), gain normalization (`raw` / `std5` / `film_std5`), and chunked 24-tap Kaiser-windowed sinc A/V rate matcher (`fit_audio_samples`) | `CL1`, `CL3`, `CL4` |
| `h3_continuity/latents.py` | `audio_continuation="guide"` path in `build_continuation` & `build_ending`, `inject_audio_guide`, `drop_guides_before` audio-guide preservation, `stitch_audio_latents` (adaptive 4-tick cosine crossfade), `stitch_scene_latents`, upgraded `join_chain` | `CL2`, `CL3` |
| `h3_continuity/timeline.py` | `AUDIO_CONTINUATION_MODES`, `Timeline.audio_continuation`, `parse()` validation, `layout_key()` sparse hash inclusion | `CL2` |
| `h3_continuity/nodes.py` | Delegate `decode_raw_audio_latent` to `audio_halo.decode_audio_halo`; wire `audio_continuation` through `prepare_segment` & `SegmentPlan` & `H3C_SaveSegment` metadata (`entry["audio_continuation"]`) | `CL1`, `CL2` |
| `h3_continuity/timeline_node.py` | Pass `parsed.audio_continuation` into `prepare_segment` and `build_ending` (skipping `cond_audio` when `pin_target_audio=True`) | `CL2` |
| `h3_continuity/timeline_api/contracts.py` | Add `"audio_continuation": {"enum": ["freeze", "guide"]}` to `line` JSON Schema | `CL2` |
| `web/h3c_chain_settings.mjs` & `web/h3c_timeline_model.mjs` | Add `Audio continuation` select control (`freeze` / `guide`) in Studio **Long continuing chains** panel, disabling `audio_feather` input when `guide` is selected; sparse JSON serialization | `CL2` |
| `mcp_adapter/src/h3c_mcp/tools/timeline.py` | Add `set_chain_settings` op to `TimelineOperation` / `h3_timeline_edit` for typed sparse edits of `context_noise`, `continuation_guide`, `audio_feather`, `audio_continuation`, `video_slices` | `CL2`, `CL5` |
| `h3_continuity/continuous_decode.py` *(new)* | Scene partitioning (`partition_scenes`), 3-path streaming Video VAE generator (`iter_video_vae_chunks`), streaming PyAV master exporter (`export_continuous_latent`, `H3C_ExportContinuousLatent`), and context-warmed single-clip AV decoder (`decode_context_av`, `H3C_ContextAVDecode`) | `CL3`, `CL4` |
| `h3_continuity/extension.py` & `h3_continuity/agent_api/coverage.json` | Register `H3C_ExportContinuousLatent` and `H3C_ContextAVDecode` in exact 1-to-1 sync | `CL3`, `CL4`, `CL5` |
| `docs/MCP.md`, `guide/`, `skills/h3-continuity-*/SKILL.md`, `THIRD_PARTY_NOTICES.md` | Full MCP tool/op docs, user guide docs, shipped end-user skills, and MIT attribution (`knoic/ComfyUI-MiniMaxH3-PrefixStream`, `sfumato-ai/tela`) | `CL5` |

---

## 5. `CL1`: Chunked BigVGAN Halo Audio Decoder (`h3_continuity/audio_halo.py`)

### 5.1 Audio VAE Geometry & Output Layout Handling

MiniMax H3's audio VAE (`comfy/ldm/minimax/audio_vae.py:374-425`) operates on normalized stereo latents `z` of shape `[B, 32, 2, T]` at `40` ticks/second (`hop_length = 800` samples/tick, `sample_rate = 32000` Hz), and BigVGAN clamps decoded output natively to `[-1.0, 1.0]`.

- ComfyUI's `VAE.decode(z)` (`comfy/sd.py:1139-1159, 1462`) returns channel-last `[B, L, 2]` (via `.movedim(1, -1)`).
- Raw `MiniMaxH3AudioVAE.decode(z)` or lightweight unit-test stubs may return channel-first `[B, 2, L]`.
- `_normalize_decoded_chunk(out, expected_samples)` converts any `[B, L, C]` or `[B, C, L]` output unambiguously to float32 CPU `[C, L]` (sliced to `[:2]` stereo channels): if `out.ndim == 3` and `out.shape[-1] in (1, 2)` and (`out.shape[1] == expected_samples` or `out.shape[1] > out.shape[-1]`), apply `out.movedim(-1, 1)[0, :2]`; else `out[0, :2]`.
- Sample rate `sr` is read via `getattr(audio_vae, "audio_sample_rate_output", None) or getattr(audio_vae, "audio_sample_rate", None) or getattr(getattr(audio_vae, "first_stage_model", None), "sample_rate", None) or 32000`.
- `hop` (samples per tick) is resolved via `getattr(audio_vae, "upscale_ratio", None)` (if `int` and `> 0`) or `getattr(getattr(audio_vae, "first_stage_model", None), "hop_length", None)` or `round(sr / 40)` (`800` at 32 kHz).

### 5.2 Overlap-Discard Halo Chunking Algorithm

```python
DEFAULT_CORE_TICKS = 256   # 6.4 s core per BigVGAN decode pass
DEFAULT_HALO_TICKS = 40    # 1.0 s context halo per side (~10-tick margin past BigVGAN's ~30.5-tick half-RF)

def decode_audio_halo(
    audio_vae,
    audio_latent: torch.Tensor,
    *,
    core_ticks: int = DEFAULT_CORE_TICKS,
    halo_ticks: int = DEFAULT_HALO_TICKS,
    prepend_latent: torch.Tensor | None = None,
    append_latent: torch.Tensor | None = None,
    normalize: str = "raw",
) -> tuple[torch.Tensor, int]:
```

> **Receptive-field note:** Tracing `MiniMaxH3AudioVAE.decoder` (`comfy/ldm/minimax/audio_vae.py:86-150, 273-369`, 7 upsample stages `u=(5,5,2,2,2,2,2)` with dilated `AMPBlock1` `k=11, d=(1,3,5)` + Kaiser `Activation1d` filters) gives a worst-case half-receptive-field of `30.45` ticks left and `29.45` ticks right (`60.9` ticks full width). `DEFAULT_HALO_TICKS = 40` (1.0 s) provides ~10 ticks (~250 ms) of safety margin beyond the full theoretical receptive field while keeping peak chunk length at `336` ticks (`8.4 s`, constant VRAM). Values below `32` remain selectable for speed/testing but may diverge near chunk edges.

1. Validate `audio_vae` has `.decode`, `audio_latent` is 4D `[B, C, S, T]` (`B >= 1, T >= 1`), `core_ticks >= 1`, `halo_ticks >= 0`, and `normalize in ("raw", "std5")`.
2. Slice `core = audio_latent[:1]` of length `T = core.shape[-1]`.
3. Build optional padded working latent `full`:
   - If `prepend_latent is not None` and `halo_ticks > 0` and `prepend_latent.shape[-1] > 0`: take `p = min(halo_ticks, prepend_latent.shape[-1])`, slice `pre = prepend_latent[:1, ..., -p:].to(device=core.device, dtype=core.dtype)`.
   - If `append_latent is not None` and `halo_ticks > 0` and `append_latent.shape[-1] > 0`: take `a = min(halo_ticks, append_latent.shape[-1])`, slice `app = append_latent[:1, ..., :a:].to(device=core.device, dtype=core.dtype)`.
   - Concatenate `[pre?, core, app?]` along dim `-1`. Core region sits at `[p, p + T)` inside `full` (total length `L_full = p + T + a`).
4. Iterate `c0 = p, p + core_ticks, ... < p + T`:
   - `c1 = min(p + T, c0 + core_ticks)`
   - `s0 = max(0, c0 - halo_ticks)`
   - `s1 = min(L_full, c1 + halo_ticks)`
   - Decode `chunk_z = full[..., s0:s1]` under `torch.no_grad()` -> `chunk_wave` of shape `[C_out, (s1 - s0) * hop]`.
   - Slice exact core samples `chunk_wave[:, (c0 - s0) * hop : (c1 - s0) * hop]` and copy into preallocated CPU float32 buffer `out[:, (c0 - p) * hop : (c1 - p) * hop]`.
   - Delete `chunk_z` and `chunk_wave` immediately.
5. Apply gain normalization:
   - `"raw"` *(default)*: return `out, sr` unmodified (preserves BigVGAN's native `[-1.0, 1.0]` loudness).
   - `"std5"`: call `apply_std5_normalization(out)` — computes `scale = max(1.0, float(out.std()) * 5.0)` (exact formula of ComfyUI `VAEDecodeAudio`: `torch.std(audio, dim=[1, 2], keepdim=True) * 5.0; std[std < 1.0] = 1.0; audio /= std`) and returns `out / scale, sr`.
6. Upgrade `h3_continuity/nodes.py:decode_raw_audio_latent(audio_vae, audio_latent)` to delegate directly to `decode_audio_halo(audio_vae, audio_latent, normalize="raw")`, giving Arm D audio patches chunked constant-VRAM decoding automatically.

### 5.3 Bandlimited A/V Rate Matcher (`fit_audio_samples`)

To prevent cumulative `±8.33 ms/clip` drift on long single-scene chains whose `new_frames % 3 != 0` (e.g., 12 clips of `124f` with `39f` context -> `1059` video frames = `44.125 s` vs `1769` stitched audio ticks = `44.225 s`, `+100 ms`):

```python
def fit_audio_samples(
    waveform: torch.Tensor,
    target_samples: int,
    sample_rate: int,
    *,
    tolerance_samples: int = 800,
) -> torch.Tensor:
```

- When `L_actual == target_samples`: return `waveform`.
- When `abs(L_actual - target_samples) <= tolerance_samples` (<= 1 tick = 25 ms, which covers all 1–3 clip chains and ALL chains of any length where `new_frames % 3 == 0` such as `90f`/`141f` with `39f` context or `73f`/`124f` with `22f` context): exact trim (if longer) or zero-pad with `media._taper_tail` 2 ms raised-cosine tail fade-out (if shorter) — zero resampling.
- When `abs(L_actual - target_samples) > tolerance_samples` (long non-multiple-of-3 single-scene chains, typically `0.1%–0.5%` duration mismatch): apply chunked 24-tap (`half_width = 12`, `beta = 9.0`) Kaiser-windowed sinc resampling in pure PyTorch float32 over 65,536-sample output blocks (`O(1)` RAM, > 90 dB stopband attenuation, zero extra dependencies, < 4 cents pitch shift — inaudible while keeping every word across 60s–300s scenes `< 1 ms` aligned to 24 fps video).

---

## 6. `CL2`: `Native Audio Guide` (`cond_audio`) + Adaptive 4-Tick Audio Latent Crossfade

### 6.1 Sparse Timeline Setting & Schema

- **Key:** `audio_continuation` on the Timeline JSON root (exact sibling of `context_noise`, `continuation_guide`, `audio_feather`, `video_slices`).
- **Allowed values:** `"freeze"` *(default, omitted from JSON)* or `"guide"`.
- **`h3_continuity/timeline.py`:**
  - `AUDIO_CONTINUATION_MODES = ("freeze", "guide")`
  - `Timeline.audio_continuation: str = "freeze"`
  - `parse()`: validate string in `AUDIO_CONTINUATION_MODES`, raising `_error("audio_continuation must be 'freeze' or 'guide'")` on invalid values.
  - `layout_key()`: `if not fresh and timeline.audio_continuation != "freeze": value["audio_continuation"] = timeline.audio_continuation`. When `audio_continuation == "guide"`, omit `audio_feather` from `layout_key` as well (since feather has no effect without frozen audio).
- **`h3_continuity/timeline_api/contracts.py`:** Add `"audio_continuation": {"enum": ["freeze", "guide"]}` to the `line` schema right beside `"audio_feather"`.
- **Studio UI (`web/h3c_chain_settings.mjs` & `web/h3c_timeline_model.mjs`):**
  - Add an `Audio continuation` `<select>` inside **Long continuing chains**:
    - `freeze`: `Freeze carried audio (default)`
    - `guide`: `Guide via cond_audio (free audio with refs/voice)`
  - Disable `this.featherInput` when `audio_continuation === 'guide'` (and explain in tooltip that audio feather only applies in freeze mode).
  - Sparse persistence in `h3c_timeline_model.mjs`: only serialize `audio_continuation: 'guide'` when active; never write `'freeze'`.
- **MCP parity (`mcp_adapter/src/h3c_mcp/tools/timeline.py`):**
  - Add `'set_chain_settings'` to `TimelineOperation.op` with field `chain_settings: dict[str, Any] | None = None`, accepting typed sparse updates to any subset of `{"context_noise", "continuation_guide", "audio_feather", "audio_continuation", "video_slices"}`. Setting a field to its default (`False`, `True`, `0`, `"freeze"`, `[]`, or `None`) cleanly pops the key from `timeline` (matching Studio's sparse-default invariant).

### 6.2 `cond_audio` Conditioning & Mask Semantics

Verified directly against ComfyUI core (`comfy/ldm/minimax/model.py:412-434, 589-600`, `comfy/model_base.py:2303-2337`, `comfy_extras/nodes_minimax_h3.py:242-256`):

1. **`latents.build_continuation(..., audio_continuation="freeze")`:**
   - When `carry_audio=True` and `audio_continuation == "freeze"` *(default)*: unchanged — copies `carried_audio`, freezes `audio_mask[..., target_start:end] = 0`, applies `audio_feather`, returns `(out, carried_video, carried_audio, ticks)` (plus `guide_audio=None` via a clean helper or optional metadata without breaking existing 4-tuple callers!).
   - **Backward-compatibility call contract *(builder call)*:** Keep `build_continuation(...)` returning the exact 4-tuple `(out, carried_video, carried_audio, ticks)` so no existing caller or test breaks! When `audio_continuation == "guide"` and `carry_audio=True`:
     - Video carry is identical (`video[:, :, :tokens] = carried_video`, `video_mask[:, :, :tokens] = 0`).
     - `audio` and `audio_mask` stay **untouched / free (`1.0`)**.
     - `carried_audio` returned by `build_continuation` is `None` (nothing frozen in the target latent!), while `ticks` returns the guided tick count (`> 0`).
     - A dedicated helper `latents.extract_audio_guide(source_frames, source_audio, context_frames, audio_context_frames=0) -> tuple[torch.Tensor, int, int]` extracts `(guide_audio [1, 32, 2, ticks], target_start, ticks)` for `prepare_segment` to inject into `positive`.
2. **`latents.inject_audio_guide(conditioning, audio_latent, target_start_tick=0)`:**
   - Computes `resolved_frame_index`: `0` when `target_start_tick == 0`, else `target_start_tick * (timing.FPS / timing.AUDIO_TICKS_PER_SECOND)` (`target_start_tick * 0.6`), so `MiniMaxH3Model` `PackedLayout` computes `cond_t = cursor + (5/3) * resolved_frame_index == cursor + target_start_tick` identically to the target audio grid.
   - Clamps `audio_latent` length to `max_rt` if needed, clones `[1, 32, 2, ticks]` unscaled (matching `MiniMaxH3AddGuide` and `MiniMaxH3Model._cond_audio_rows`), and appends `{"resolved_frame_index": resolved_frame_index, "audio_latent": audio_latent}` to each entry's `minimax_keyframes` list on `positive` (never mutating input conditioning dicts in place).
   - `negative` conditioning is left unmodified (matching ComfyUI `MiniMaxH3AddGuide` CFG semantics).
3. **`latents.drop_guides_before(conditioning, frame, end_frame=None)`:**
   - Preserve audio-only keyframes (`kf.get("latent") is None and kf.get("audio_latent") is not None`) when trimming video keyframes inside frozen start/end video spans, so downstream `drop_guides_before(positive, 0, end_frame)` calls (such as `timeline_node.py:2708`) never strip an active `cond_audio` guide!
4. **Interaction with `protection.py`, `H3C_SaveSegment`, `pin_target_audio`, and `build_ending`:**
   - Because `SegmentPlan.carried_audio` is `None` in `"guide"` mode:
     - `protection.py` (`_restored` and `validate_save`) leaves generated audio untouched while enforcing `carryErr = 0.0` on frozen video!
     - `H3C_SaveSegment` `carried_difference` checks video carry only (no false drift warning on free audio!).
     - `SegmentPlan.carried_ticks = ticks` and `SegmentPlan.carried_audio_start = target_start`, so `entry["carried_audio"] = True` and `media.carried_local_sample` still align pixel-stitched audio on the exact 40 Hz grid, and `entry["audio_continuation"] = "guide"` records the mode cleanly.
   - When `pin_target_audio=True`: target audio is completely pinned (`audio_mask = 0`), so `timeline_node.py` skips `cond_audio` guide injection (no redundant/conflicting audio conditioning).
   - When `build_ending` runs on a middle box with a saved following continuation and `audio_continuation == "guide"`: `build_ending` freezes only the following video overlap (`ending_audio = None`) and `timeline_node.py` injects a trailing `cond_audio` keyframe at `end_audio_start * 0.6` instead of hard-freezing the tail audio.
   - **Scope across Studio render paths *(builder call)*:** Consistent with `audio_feather` and `context_noise`, `audio_continuation = "guide"` applies to continuing Timeline boxes (`timeline_node.py` main box path) and `prepare_segment` / `H3C_Continue`. `cls.patch` (strictly binary `0.0/1.0` masks), `cls.layer` (always fresh), `cls.bridge`, and `replacement_candidates.prepare` remain `"freeze"` so bridge/replacement neighbor joins and their fingerprints stay untouched.

### 6.3 Adaptive 4-Tick Raised-Cosine Audio Latent Crossfade (`latents.stitch_audio_latents`)

```python
AUDIO_LATENT_CROSSFADE_TICKS = 4      # 100 ms (4 ticks at 40 Hz)
AUDIO_LATENT_EXACT_TOLERANCE = 1e-5   # below this, slices are bit-identical -> exact concat

def stitch_audio_latents(
    prev_audio: torch.Tensor,
    cur_audio: torch.Tensor,
    prev_frames: int,
    context_frames: int,
    *,
    crossfade_ticks: int = AUDIO_LATENT_CROSSFADE_TICKS,
    tolerance: float = AUDIO_LATENT_EXACT_TOLERANCE,
) -> tuple[torch.Tensor, bool]:
```

1. Compute `ov = timing.ticks_for_frames(context_frames)` and `tail_start = timing.audio_tail_start(prev_frames, prev_audio.shape[-1], context_frames)`.
2. Check overlap slices:
   - `prev_head_end = min(prev_audio.shape[-1], tail_start + ov)` (prevents duplicating a stray trailing tick in rare grid cases like `73f` with `5f` context where `tail_start + ov < prev_ticks`).
   - `eff_ov = min(ov, prev_head_end - tail_start, cur_audio.shape[-1])`.
   - `prev_ov = prev_audio[:1, ..., prev_head_end - eff_ov : prev_head_end]`
   - `cur_ov = cur_audio[:1, ..., :eff_ov]`
3. Compute `max_diff = float((prev_ov.float() - cur_ov.float()).abs().max())` if `eff_ov > 0` else `0.0`.
4. **If `max_diff <= tolerance` (standard frozen carry):**
   - Return `torch.cat([prev_audio[:1, ..., :prev_head_end], cur_audio[:1, ..., eff_ov:]], dim=-1), False`.
   - **Zero modification** to frozen audio latents (bit-exact match to existing `join_chain`).
5. **If `max_diff > tolerance` (`audio_continuation="guide"`, `audio_feather > 0`, or `carry_audio=False`):**
   - Let `b = min(int(crossfade_ticks), eff_ov)`.
   - Compute symmetric raised-cosine ramp `t = (torch.arange(b, dtype=torch.float32) + 0.5) / b`, `w = (0.5 * (1.0 - torch.cos(math.pi * t))).view(1, 1, 1, b)`.
   - Blend the final `b` overlap ticks right before the seam:
     `blended = ((1.0 - w) * prev_audio[:1, ..., prev_head_end - b : prev_head_end].float() + w * cur_audio[:1, ..., eff_ov - b : eff_ov].float()).to(prev_audio.dtype)`
   - Concatenate `[prev_audio[:1, ..., :prev_head_end - b], blended, cur_audio[:1, ..., eff_ov:]]` and return `(stitched, True)`.
6. Update `latents.join_chain(parts)` to call `stitch_audio_latents` across consecutive segments (passing `prev_frames = timing.frames_for_tokens(prev_video.shape[2])`) so both `H3C_JoinChain` and `H3C_ExportContinuousLatent` share the exact same stitcher!

---

## 7. `CL3`: Streaming Scene-Aware Continuous Latent Master Export (`H3C_ExportContinuousLatent`)

### 7.1 Node Schema

- **`node_id`:** `"H3C_ExportContinuousLatent"`
- **`display_name`:** `"H3 Export Continuous Latent"`
- **`category`:** `"H3 Continuity"`
- **`is_output_node`:** `True`
- **Inputs:**

| Input ID | Type | Default | Range / Options | Notes |
|---|---|---|---|---|
| `name` | `STRING` | `"timeline"` | — | Sequence folder under `output/h3_sequences` |
| `vae` | `VAE` | *(required)* | — | MiniMax H3 Video VAE (`ViT3DDecoder` or `Sol-H3-VAE`) |
| `audio_vae` | `VAE` *(opt)* | `None` | — | MiniMax H3 Audio VAE (BigVGAN); optional fallback to saved waveforms if omitted |
| `crf` | `INT` | `16` | `0..51` | H.264 / HEVC encoding quality |
| `codec` | `COMBO` | `"H.264"` | `["H.264", "HEVC"]` | Delivery video codec (`media.CODECS`) |
| `audio_normalize` | `COMBO` | `"raw"` | `["raw", "film_std5"]` | `"raw"` native BigVGAN gain (matches `H3C_ContextAVDecode`); `"film_std5"` single film-wide `max(1.0, std * 5.0)` |
| `first_segment` | `INT` *(opt)* | `1` | `min=1` | First segment index to export |
| `last_segment` | `INT` *(opt)* | `0` | `min=0` | Last segment index (`0` = through last saved segment) |
| `output_suffix` | `STRING` *(opt)* | `"_continuous"` | sanitized `[A-Za-z0-9_-]` | Output filename `{name}{suffix}.mp4` inside sequence folder |
| `audio_core_ticks` | `INT` *(opt, adv)* | `256` | `32..1024`, step `32` | Core ticks per BigVGAN chunk (6.4 s) |
| `audio_halo_ticks` | `INT` *(opt, adv)* | `40` | `0..128`, step `8` | Overlap-discard halo ticks per side (1.0 s; `>= 32` covers BigVGAN's ~30.5-tick half-RF) |
| `loop_trim` | `BOOLEAN` *(opt, adv)* | `False` | — | Trim 1 wrap frame on final scene + cyclic loop audio crossfade |

- **Outputs:** `video_path` (`STRING`), `info` (`STRING`), plus `ui=ui.PreviewText(info)`.

### 7.2 Scene Partitioning & Eligibility Rules (`partition_scenes`)

Under `sequence_read_lock(folder)`, snapshot the requested contiguous entries `first_segment..last_segment` (releasing the lock before heavy VAE/PyAV work so Studio UI polling stays responsive):

1. **Hard eligibility errors (fail fast with actionable message):**
   - Missing segment index in `first..last` or empty sequence.
   - Any segment lacking native H3 latents (`entry.get("has_latents") is False` or `not store.has_segment_latents(folder, entry)`): raise `ValueError` naming the imported/latent-less segment and directing the user to standard Studio pixel export or an explicit `first_segment..last_segment` native range.
   - A mid-scene continuing segment immediately following a segment that dropped trailing frames (`prev["frames"] - prev_ctx != store.played_frames(prev)` while `cur["context_frames"] > 0`): raise `ValueError` (consistent with `windows.chain_latent`).
2. **Non-blocking transparency notes (surfaced in `info`):**
   - If any exported segment's saved `.mp4` metadata indicates post-processing (`abs(fps - 24.0) > 1e-3`, `width != latent_width`, `height != latent_height`, or `color_space != "sRGB"`), record a clear note that continuous latent export decodes native 24 fps sRGB H3 latents (use standard Studio export to preserve upscaling/interpolation/HDR).
   - If `manifest` has active `bridges`, `replacements`, `layers`, `patches`, or `reference_audio`, record a clear note that raw saved segment latents are exported directly (flatten clips first or use standard Studio export to include pixel layers/bridges/patches/reference audio). Because `H3C_ExportContinuousLatent` reads the sequence folder directly (like `H3C_JoinChain`, without Timeline JSON), also note in tooltip/info that Timeline-only non-destructive trims, multi-track compositing, and `in_full_video` external audio lanes require Studio's pixel export or flattening.
3. **Contiguous same-scene run partitioning (`SceneRun`):**
   Walk `entries` in order, starting a new `SceneRun` whenever:
   - `i == 0`, OR
   - `int(entry.get("context_frames") or 0) == 0` (fresh cut), OR
   - `entry.get("carried_from")` and `prev.get("created")` are both present and `entry["carried_from"] != prev["created"]` (lineage break), OR
   - `(entry.get("latent_width"), entry.get("latent_height")) != (prev.get("latent_width"), prev.get("latent_height"))` (resolution change at cut).

   For each `SceneRun`:
   - `leading_skip_frames = int(scene_entries[0].get("context_frames") or 0)` (handles both `first_segment > 1` mid-chain exports and stale-lineage cut entries so carried lead frames warm up the VAE without being written to the MP4!).
   - `played_frames = sum(store.played_frames(e) for e in scene_entries)` (supports tail-dropped final clips cleanly by stopping frame emission at `leading_skip_frames + played_frames`!).

### 7.3 Three-Path Streaming Video VAE Decoder (`iter_video_vae_chunks`)

Yields float32 CPU chunks `[F_chunk, H, W, 3]` in `[0, 1]` directly into PyAV without ever allocating a full-scene `IMAGE` tensor:

- **Path A — Standard `ViT3DDecoder` (`MiniMaxH3VideoVAE` with `not fsm.noncausal`):**
  - Calls `vae.prepare_decode(chunk_shape)` inside `comfy.model_management.cuda_device_context(vae.device)` to load weights once under ComfyUI's VRAM manager.
  - Mirrors `comfy/ldm/minimax/vae.py:902-962` (`decode_temporal`) chunk-by-chunk (`i = 0..num_chunks-1`, `t_start = i * tokens_chunk_size`, `t_end = t_start + tokens_chunk_size + token_overlap`, right-padding the tail chunk in-flight without copying full `z`):
    - Denormalizes each 7-token chunk (`clip_z * latents_std + latents_mean`), decodes via `fsm._adaptive_decode(clip_z)`, strips `frame_pre_padding`, runs `fsm.blend(dec_overlap, clip_dec_chunk, fsm.frame_overlap, dim=-3)`, finalizes via `fsm._finalize_pixels(...)`, clamps remaining frames to `total_frames`, converts to `[F_chunk, H, W, 3]` CPU, and **yields** immediately (`F_chunk <= 17` frames, ~50 MB peak RAM!).
- **Path B — Distilled `Sol-H3-VAE` (`MiniMaxH3VideoVAE` with `fsm.noncausal`):**
  - First probe available VRAM without requesting full-scene memory: call `vae.prepare_decode((1, 24, 5, z.shape[3], z.shape[4]))` to load weights and read `free_vram = vae.patcher.get_free_memory(vae.device)`. Compare `est = vae.memory_used_decode(z.shape, vae.vae_dtype)` against `0.85 * free_vram`.
  - When `est < 0.85 * free_vram` (covers normal ~10–60s scenes on 16–24 GB GPUs): call `vae.prepare_decode(z.shape, memory_required=est)` and stream directly via `fsm.decoder.iter_decode(fsm.post_quant_conv(z_denorm))`, yielding `fsm._finalize_pixels(part)` block-by-block into PyAV with zero full-film RAM buffer!
  - When a single giant noncausal scene exceeds `0.85 * free_vram`: choose the largest block-aligned super-window `W_blocks >= 4` (`W_tokens = 5 * W_blocks`, `block = fsm.decoder.block = 5`) whose `memory_used_decode((1, 24, W_tokens, H, W), dtype) < 0.70 * free_vram` and slide with a **3-block (`15`-token) overlap** (`step = W_tokens - 15`, keeping every window start on a 5-token block boundary):
    - In `NonCausalViT3DDecoder` (`block = 5, frames_to_trim = 3`), every full 5-token block emits `17` frames and the final trailing 2-token partial block (`5k + 2`) emits `5` frames.
    - Non-final window `i` discards its noisy outer trailing 5-token block (`17` frames) and retains its interior penultimate 5-token block (`17` frames) as `overlap_tail` (streaming all earlier blocks immediately).
    - Window `i + 1` (starting 15 tokens earlier) discards its noisy outer leading 5-token block (`17` frames), linearly blends its interior second 5-token block (`17` frames) against `overlap_tail` and streams it, then streams interior blocks through its own penultimate block (or through the trailing 2-token `5`-frame block on the final window).
    - Total emitted frames match `17 * K + 5` exactly, noisy outer 5-token edges are discarded on both sides, and memory stays bounded inside `0.70 * free_vram` with O(1) RAM.
- **Path C — Generic / Fallback `VAE` (unit-test mocks & third-party wrapped VAEs):**
  - Slides `5k+2`-aligned windows (`window_tokens = 12` = 39 frames, `step_tokens = 10` = 34 frames, `overlap_tokens = 2` = 5 frames) through public `vae.decode(chunk_z)` and linearly blends the 5-frame overlap (identical math to `MiniMaxH3VideoVAE.blend`), yielding finalized chunks to PyAV.

### 7.4 Streaming PyAV Muxing, Scene Cuts, Loop Wrap, and Audio Gain

1. Open staged temporary MP4 (`os.path.join(folder, f".{name}{suffix}.{tid}.tmp.mp4")`) with `media._add_video_stream(container, 24, out_width, out_height, crf, color_space="sRGB", codec=codec)` (`out_width, out_height` even-padded from Scene 1).
2. Add `audio_stream` upfront when audio is available (`audio_vae is not None` with audio latents, or fallback saved segment waveforms when `audio_vae is None`).
3. For each `SceneRun` (last scene subtracts 1 video frame when `loop_trim=True`):
   - Stitch `(scene_video, scene_audio)` via `latents.stitch_scene_latents` (video exact `5k+2` concat, audio `CL2` adaptive 4-tick cosine crossfade).
   - Stream video chunks from `iter_video_vae_chunks(vae, scene_video)` -> slice `[leading_skip_frames : leading_skip_frames + keep_frames]` on the fly -> scale with PyAV `frame.reformat(width=out_width, height=out_height, ...)` if a later cut changed resolution -> encode & mux immediately, freeing each chunk before decoding the next!
   - When `audio_vae is not None`: decode `scene_audio` via `audio_halo.decode_audio_halo(audio_vae, scene_audio, core_ticks=audio_core_ticks, halo_ticks=audio_halo_ticks, normalize="raw")`:
     - Slice off leading skip samples (`sample_at_frame(leading_skip_frames, sr)`).
     - On the final scene with `loop_trim=True`, preserve up to `0.035 s` extra tail samples past `keep_frames` for `media.apply_loop_audio_crossfade`.
     - Fit exact duration via `audio_halo.fit_audio_samples(scene_wave, want_samples, sr)` (exact trim/pad within 1 tick, bandlimited sinc rate-match if `> 1 tick`).
   - Free `scene_video`, `scene_audio` immediately.
4. Assemble full-film audio:
   - **When `audio_vae is not None`:** concatenate per-scene waveforms (`~15 MB/min` float32), applying `media._declick_cut` (zero-latency ±3 ms raised-cosine step smoothing) at every hard scene cut boundary so scene transitions have 0-frame crisp visual cuts and click-free audio; apply `media.apply_loop_audio_crossfade` if `loop_trim=True`; if `audio_normalize == "film_std5"`, call `audio_halo.apply_std5_normalization(full_wave)` ONCE over the full movie.
   - **When `audio_vae is None` (saved-waveform fallback):** reuse `media.assemble_entry_audio` over the exported segments' saved waveforms (honoring `played` spans, `carried_local_sample`, and `loop_wrap=loop_trim`, matching `nodes._generated_audio`). Skip `apply_std5_normalization` even if `audio_normalize == "film_std5"` (with an explicit note in `info` explaining `film_std5` was skipped to avoid double-normalizing waveforms previously decoded by stock `VAEDecodeAudio`).
5. Flush `video_stream.encode(None)`, mux `full_wave` (when present) in 1-second `av.AudioFrame` chunks (`pts` incremented by chunk samples) + flush `audio_stream.encode(None)`, close container, and atomically move into `{folder}/{name}{suffix}.mp4` via `media._replace` (safe on Windows when an older file is open in a player; never touches `manifest.json`, `{name}_full.mp4`, or any segment take).

---

## 8. `CL4`: Lightweight Context-Warmed Single-Clip AV Decode (`H3C_ContextAVDecode`)

### 8.1 Node Schema

- **`node_id`:** `"H3C_ContextAVDecode"`
- **`display_name`:** `"H3 Context AV Decode"`
- **`category`:** `"H3 Continuity"`
- **Inputs:**

| Input ID | Type | Default | Range / Options | Notes |
|---|---|---|---|---|
| `samples` | `LATENT` | *(required)* | — | Sampler output MiniMax H3 nested AV latent |
| `vae` | `VAE` | *(required)* | — | MiniMax H3 Video VAE |
| `audio_vae` | `VAE` *(opt)* | `None` | — | MiniMax H3 Audio VAE; when omitted, returns `audio=None` |
| `segment` | `H3C_SEGMENT` *(opt)* | `None` | — | From `H3C_Timeline` / `H3C_Continue`; supplies `context_frames` and previous segment latents for halo warm-up |
| `audio_normalize` | `COMBO` *(opt)* | `"raw"` | `["raw", "std5"]` | `"raw"` *(default)* matches `H3C_ExportContinuousLatent` and eliminates per-clip loudness jumps |
| `halo_ticks` | `INT` *(opt, adv)* | `40` | `0..128`, step `8` | BigVGAN halo lookback / overlap-discard ticks (1.0 s; `>= 32` covers BigVGAN's ~30.5-tick half-RF) |
| `core_ticks` | `INT` *(opt, adv)* | `256` | `32..1024`, step `32` | Core ticks per BigVGAN chunk (6.4 s) |
| `video_output` | `COMBO` *(opt, adv)* | `"full_clip"` | `["full_clip", "new_frames_only"]` | `"full_clip"` is 100% drop-in for `H3C_SaveSegment`; `"new_frames_only"` skips dead carried chunks for lightweight preview |

- **Outputs:** `images` (`IMAGE`), `audio` (`AUDIO`), `info` (`STRING`).

### 8.2 Exact Behavior & Contracts

1. **Audio decoding (both modes):**
   - Resolve `context_frames = int(segment.context_frames)` if `segment is not None` else `0`.
   - Resolve previous audio halo `prepend_audio` when `context_frames > 0` and `segment.sequence.audio is not None` and `halo_ticks > 0`:
     - `prev_frames = timing.frames_for_tokens(segment.sequence.video.shape[2])` (if `segment.sequence.video is not None`, else `int((segment.sequence.base or {}).get("frames") or 0)`).
     - `tail_start = timing.audio_tail_start(prev_frames, segment.sequence.audio.shape[-1], context_frames)`.
     - In **`"full_clip"`** mode: `prepend_audio = segment.sequence.audio[:1, ..., max(0, tail_start - halo_ticks) : tail_start]`. Decode full `cur_audio` via `decode_audio_halo(..., prepend_latent=prepend_audio, normalize=audio_normalize)` -> returns `{"waveform": wave.unsqueeze(0), "sample_rate": sr}` of exact length `cur_audio.shape[-1] * hop` (exact drop-in match for `H3C_SaveSegment._write_video` and `store.save_segment`).
     - In **`"new_frames_only"`** mode: compute exact sample boundaries `start_sample = timing.sample_at_frame(context_frames, sr)` and `want_samples = timing.sample_at_frame(frames, sr) - start_sample`, then floor-align `start_tick = min(start_sample // hop, max(0, cur_audio.shape[-1] - 1))` so `local_offset = start_sample - start_tick * hop` is **always non-negative** (`0 <= local_offset < hop`, e.g., at `context_frames = 22`, `start_sample = 29333`, `start_tick = 36`, `local_offset = 533`, avoiding any negative slice index!). Decode ONLY `cur_audio[..., start_tick:]` with `prepend_latent` formed from up to `halo_ticks` immediately preceding `start_tick` (sourcing `cur_audio[..., max(0, start_tick - halo_ticks) : start_tick]` and, whenever `start_tick < halo_ticks`, prepending the remaining `halo_ticks - start_tick` ticks from `prev_audio[..., :tail_start]`), slice `wave[:, local_offset : local_offset + want_samples]`, and zero-pad (+2 ms taper) if slightly short at the tail so the returned audio matches `frames - context_frames` to the exact sample!
2. **Video decoding:**
   - **`video_output == "full_clip"` *(default — 100% drop-in for `H3C_SaveSegment`, `guide_frames`, `save_memory_frames`, RIFE, upscalers)*:**
     - Decodes all `frames = timing.frames_for_tokens(cur_video.shape[2])` frames so every frame `0..frames-1` has real pixels (`_write_video` slices `images[trim:]` and `images[trim-4:trim]`, `guide_frame` indexes `context + played - 1`, and `save_memory_frames` samples `0, 12, 17, ...`).
     - Special warm-up for very short `context_frames == 5` (`ctx_tokens == 2`): if `segment.sequence.video is not None` and `prev_video.shape[2] >= 7` and `prev_video.shape[3:] == cur_video.shape[3:]` and `not noncausal`, prepend 5 tokens (`prev_video[:1, :, -7:-2]`) before `cur_video`, decode, and crop the leading 17 prepended frames (`frames_for_tokens(T + 5) - frames_for_tokens(T) == 17`) so chunk 0 at the seam is context-warmed!
   - **`video_output == "new_frames_only"` *(lightweight 1-chunk-warmed preview)*:**
     - If `context_frames <= 0`: decode full clip identically to `"full_clip"`.
     - If `context_frames > 0` and standard `ViT3DDecoder` (or generic fallback VAE with `5k+2` chunking):
       - `ctx_tokens = timing.tokens_for_frames(context_frames)` (`5m + 2`).
       - If `ctx_tokens >= 7` (`context_frames >= 22`): set `start_tok = ctx_tokens - 7` (`5(m - 1)`, exact 5-token chunk boundary!), decode ONLY `cur_video[:1, :, start_tok:]` (skipping `m - 1` full dead carried chunks — saving 1 chunk on `39f`, 4 chunks on `90f`, 7 chunks on `141f`!), and slice off the first `22` warm-up frames (`frames_for_tokens(7) = 22`). Every returned new frame is **bit-identical** to decoding the entire clip or continuous chain!
       - If `ctx_tokens < 7` (`context_frames == 5`) and `prev_video` has `>= 7` tokens of matching resolution: prepend `prev_video[:1, :, -7:-2]` (`5` tokens) so the warm-up chunk is `[0:7]`, decode, and slice off the first `22` warm-up frames!
     - If `Sol-H3-VAE` (`noncausal == True`): decode the clip cleanly and crop `images[context_frames:]` (since `NonCausalViT3DDecoder` attends globally across its clip; reported transparently in `info`).

---

## 9. `CL5`: Verification Plan, GPU Benchmarks, MCP Parity, and Attribution

### 9.1 CPU Automated Test Suites (TDD per Increment)

1. **`tests/python/test_audio_halo_decode.py` (`CL1`):**
   - Synthetic finite-receptive-field 1D conv Audio VAE (`half_receptive_field = 31` ticks matching real BigVGAN's worst-case `30.45`-tick RF, `< DEFAULT_HALO_TICKS = 40`, `hop = 800`): verify chunked `decode_audio_halo(..., core_ticks=64, halo_ticks=40)` matches unchunked single-pass decode to **`max_abs_err < 1e-5`** across both `[B, L, 2]` (ComfyUI `VAE.decode`) and `[B, 2, L]` layouts.
   - Multi-clip loudness-step test: decode a quiet clip (`RMS = -24 dBFS`) followed by a loud clip (`RMS = -6 dBFS`) -> verify stock `std5` per-clip normalization produces a large artificial loudness jump while `"raw"` and film-wide `"film_std5"` produce **`0.0 dB`** gain step on matching signal regions.
   - `prepend_latent` test: verify decoding clip 2 with `prepend_latent = clip1_tail` matches continuous `[clip1, clip2]` decode at tick 0 to `< 1e-5` (eliminating zero-pad boundary pop).
   - `fit_audio_samples` test: exact trim/pad within `<= 1` tick; pure-tone SNR `> 85 dB` and exact output length for `0.23%` rate-match (`1,415,200 -> 1,412,000` samples).
   - `nodes.decode_raw_audio_latent` delegates to `decode_audio_halo`.
2. **`tests/python/test_audio_native_guide.py` (`CL2`):**
   - `timeline.py` parse/validate/sparse `layout_key` tests for `audio_continuation` (`"freeze"` default omitted, `"guide"` included, invalid rejected, `audio_feather` ignored in `"guide"` layout key).
   - `latents.build_continuation(..., audio_continuation="guide")`: frozen `video_mask[:, :, :tokens] = 0`, free `audio_mask = 1.0`, `carried_audio = None`.
   - `prepare_segment` injects `{"resolved_frame_index": ..., "audio_latent": ...}` onto `positive` (including non-zero `audio_context_frames` fractional `target_start * 0.6` alignment!), leaves `negative` clean, and survives subsequent `drop_guides_before(positive, 0, end_frame)`.
   - `protection.validate_save` and `H3C_SaveSegment` `carried_difference`: video `carryErr == 0.0`, no audio drift false positive in `"guide"` mode; `pin_target_audio=True` skips `cond_audio`.
   - `latents.stitch_audio_latents` & `latents.join_chain`: exact bit-identical concat when `max_diff <= 1e-5`; smooth 4-tick raised-cosine crossfade when `max_diff > 1e-5`; rare `73f + 5f` `tail_start + ov < prev_ticks` non-duplication check.
   - JS unit tests for `web/h3c_chain_settings.mjs` and `web/h3c_timeline_model.mjs` (sparse serialization, UI select + disabling feather in guide mode).
   - `mcp_adapter/tests/` unit tests for `h3_timeline_edit` `set_chain_settings` op (all 5 fields, sparse default cleanup, invalid value errors).
3. **`tests/python/test_continuous_latent_export.py` (`CL3`):**
   - `partition_scenes`: multi-scene cuts (`context_frames == 0`), lineage mismatch (`carried_from != prev.created`), resolution change at cut, `first_segment > 1` mid-chain range (`leading_skip_frames > 0`), tail-dropped final clip (`played < frames - context`), and hard errors on imported latent-less clips or mid-scene dropped frames.
   - Streaming `iter_video_vae_chunks` tests covering Path A (mock `MiniMaxH3VideoVAE` with `decode_temporal` internals -> bit-identical to `decode_temporal`, peak chunk size `<= 17` frames), Path B (mock `NonCausalViT3DDecoder` `iter_decode` + VRAM-exceeded super-window fallback), and Path C (generic `vae.decode` 5-frame linear overlap blend).
   - End-to-end `H3C_ExportContinuousLatent.execute` writing a real multi-scene PyAV MP4 (checking exact frame count, exact audio duration within `< 1` video frame, 0-frame scene cut + audio de-click, `"raw"` vs `"film_std5"` loudness, `loop_trim=True`, warning notes on post-processed/layered manifests, and zero mutation of `manifest.json` or saved takes).
4. **`tests/python/test_context_av_decode.py` (`CL4`):**
   - `"full_clip"` mode: exact `images.shape[0] == segment.frames`, audio halo lookback from `segment.sequence.audio` matches continuous decode `< 1e-5`, `"raw"` vs `"std5"`, and end-to-end compatibility with `H3C_SaveSegment` (`_write_video`, `guide_frame`, `save_memory_frames`, `{stem}_overlap.mp4`).
   - `"new_frames_only"` mode: skips `m - 1` carried chunks (`39f` skips 1 chunk, `90f` skips 4 chunks, `141f` skips 7 chunks — asserted via decode call token count!), returns exact `frames - context_frames` frames **bit-identical** to full-clip decode, handles `context_frames == 5` with `prev_video` 5-token warm-up, and decodes only new-body audio with halo lookback.

### 9.2 Isolated `8189` GPU Verification (`CL5`)

Run strictly on an isolated ComfyUI `8189` server after checking `gpu.py status`, `nvidia-smi`, and `http://127.0.0.1:8188/queue` + `/system_stats`, holding a `/gpu` turn with 5-minute (`300s`) heartbeats and releasing between bounded stages:

1. **Fixture 1 — 12-clip (~45–60s) Veda chain (`_full.mp4` vs `_continuous.mp4` + `H3C_ContextAVDecode`):**
   - Compare pixel-stitched `{name}_full.mp4` vs `H3C_ExportContinuousLatent` `{name}_continuous.mp4` using `h3_continuity/check_frames.py` / `seam_checks`:
     - `seam_checks.video_join` (MAE, luma step across all 11 continuation seams).
     - `seam_checks.audio_join` (`rms_step_db`, `overlap_lag`, click/transient score across all 11 seams).
     - Exact video vs audio stream duration (`|dur_a - dur_v| < 0.05 s`) and mid-chain / tail A/V alignment.
     - Peak process RSS delta during `H3C_ExportContinuousLatent` (confirming bounded O(1) RAM).
     - Compare `H3C_ContextAVDecode(audio_normalize="raw")` single-clip loudness vs `_continuous.mp4` (`< 0.5 dB` difference), verify real BigVGAN `MiniMaxH3AudioVAE` chunked (`halo_ticks=40`) vs unchunked decode error (`max_abs_err`), and verify `video_output="new_frames_only"` matches full-clip new frames (`max_err < 1e-4` in bf16/fp32).
2. **Fixture 2 — Multi-Scene Cut + `audio_continuation="guide"` with External `ref_audio`:**
   - Render a 3-clip sequence (Clip 1 fresh -> Clip 2 continuing with `audio_continuation="guide"` + external `ref_audio` -> Clip 3 `cut=True` new scene) on `Singularity V3 + turbo fusion 8-step LoRA` (per user model preference; or Veda when testing sparse path):
     - Confirm Clip 2 `carryErr == 0.0` on video, free audio generation following `ref_audio` without frozen-prefix collision, clean adaptive 4-tick audio latent crossfade at Clip 1->2 seam, and crisp 0-frame video cut + de-clicked audio cut at Clip 2->3 in `_continuous.mp4`.
   - Record all real measurements in `docs/research/2026-12-21-continuous-latent-decode-audio-results.md`.

### 9.3 MCP, Coverage, Docs, Skills, and Attribution Parity (`CL5`)

Per `.agents/skills/h3-mcp-parity/SKILL.md`:
- `h3_continuity/extension.py` & `h3_continuity/agent_api/coverage.json`: add `H3C_ExportContinuousLatent` and `H3C_ContextAVDecode` to `nodes`.
- `docs/MCP.md` & `guide/automation/mcp.md`: document `set_chain_settings` op in `h3_timeline_edit` (including `audio_continuation`).
- `guide/continuity/long-chains.md`, `guide/reference/nodes.md`, `guide/output/...`: document `audio_continuation` (`freeze` vs `guide`), `H3C_ExportContinuousLatent`, and `H3C_ContextAVDecode`.
- `skills/h3-continuity-joins/SKILL.md` & `skills/h3-continuity-sound/SKILL.md`: document when to use `audio_continuation="guide"`, `H3C_ContextAVDecode`, and `H3C_ExportContinuousLatent`.
- `THIRD_PARTY_NOTICES.md`: add MIT attribution for chunked BigVGAN Halo audio decoding (`sfumato-ai/tela`, MIT) and `Native Audio Guide` / adaptive audio latent crossfade / streaming latent decode ideas (`knoic/ComfyUI-MiniMaxH3-PrefixStream`, MIT, Copyright (c) 2026 knoic).
- Verification suites before finishing Phase 29:
  - `node tests/run.mjs`
  - `uv run --project mcp_adapter python -m unittest discover -s mcp_adapter/tests -t mcp_adapter -v`
  - `uv run --with-requirements requirements-docs.txt python -m mkdocs build --strict --site-dir .tmp/site`
  - `git diff --check <base>..HEAD`
  - `node ~/.agents/skills/roadmap-discipline/scripts/roadmap.mjs check --strict`
  - Fresh whole-branch code review (`research` subagent) before proposing PR/merge/release.

---

## 10. Open Decisions / Builder Calls

The following calls are made in this spec for user confirmation:
1. **`DEFAULT_HALO_TICKS = 40` (1.0 s per side):** Tracing ComfyUI's `MiniMaxH3AudioVAE` BigVGAN decoder (`audio_vae.py:86-369`) shows a true worst-case half-receptive-field of `30.45` ticks left / `29.45` ticks right, so `32` ticks only leaves ~1.5 ticks of margin. Setting default `halo_ticks = 40` gives a ~10-tick safety buffer at negligible extra chunk cost (`336` ticks = `8.4 s` per chunk) while still allowing manual override down to `0` (`step = 8`).
2. **`build_continuation` 4-tuple stability & `audio_continuation` scope:** Keep `latents.build_continuation(...)` returning its existing 4-tuple `(out, carried_video, carried_audio, ticks)` and extract `cond_audio` via a dedicated `latents.extract_audio_guide(...)` helper so zero existing callers/tests break. Keep `audio_continuation = "guide"` scoped to continuing Timeline boxes + `H3C_Continue` (matching `audio_feather` and `context_noise`), leaving `patch`, `bridge`, and `replacement_candidates` on `"freeze"`.
3. **A/V drift rate-matching threshold (`1 tick = 800 samples`):** Exact trim/pad within `<= 1` tick (`<= 25 ms`), switching to chunked 24-tap Kaiser-windowed sinc resampling only on longer single-scene chains where `(frames - context) % 3 != 0` drifts past 1 tick.
4. **MCP `h3_timeline_edit` `set_chain_settings` op:** Expose all 5 Studio "Long continuing chains" settings (`context_noise`, `continuation_guide`, `audio_feather`, `audio_continuation`, `video_slices`) under one clean typed operation with sparse-default cleanup rather than a single-field op for `audio_continuation` alone.
5. **`H3C_ContextAVDecode` `video_output` default (`"full_clip"`):** Default to `"full_clip"` so wiring `H3C_ContextAVDecode` straight into `H3C_SaveSegment` works out of the box (preserving `save_memory_frames`, `guide_frames`, and `{stem}_overlap.mp4`), with `"new_frames_only"` as an explicit lightweight preview option using floor-aligned `start_tick = start_sample // hop` so `context_frames = 22` / `5` never underflow.
6. **`H3C_ExportContinuousLatent` `audio_vae=None` fallback & `Sol-H3-VAE` VRAM-bounded fallback:** Reuse `media.assemble_entry_audio` when `audio_vae` is omitted (skipping `film_std5` to prevent double normalization), and for oversized `NonCausalViT3DDecoder` scenes probe VRAM with a 5-token block first before falling back to 3-block (`15`-token) overlapping super-windows (discarding outer 5-token edges and blending the interior 17-frame block).
