# Continuous Latent Decode & Halo Audio Continuation Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build chunked BigVGAN Halo audio decoding (`CL1`), `Native Audio Guide` (`cond_audio`) + adaptive 4-tick audio latent crossfade (`CL2`), streaming scene-aware continuous latent master export (`H3C_ExportContinuousLatent`, `CL3`), context-warmed single-clip AV decode (`H3C_ContextAVDecode`, `CL4`), and complete GPU verification + MCP/docs/skills/MIT attribution parity (`CL5`).

**Architecture:** Isolate audio Halo decoding and A/V rate-matching in `h3_continuity/audio_halo.py`, add `audio_continuation` (`"freeze"` | `"guide"`) and adaptive latent audio stitching across `timeline.py` / `latents.py` / `nodes.py` / `timeline_node.py` / `contracts.py` / Studio UI / MCP `h3_timeline_edit`, and implement streaming scene-aware PyAV latent export + single-clip context-warmed AV decode in `h3_continuity/continuous_decode.py` registered in `extension.py` and `coverage.json`. All new nodes stay opt-in (bundled `examples/*.json` remain untouched), sharing `"raw"` native BigVGAN gain by default so live single-clip renders match continuous master export.

**Tech Stack:** Python 3.12 (ComfyUI portable embedded Python `C:\Users\ricar\ComfyUI\ComfyUI_windows_portable\python_embeded\python.exe`), PyTorch, PyAV (`av`), ComfyUI V3 node API (`comfy_api.latest.io`), Node.js ESM (`web/*.mjs`, `node --test`), `uv` + Pydantic (`mcp_adapter/`), MkDocs (`--strict`).

**Spec:** [2026-12-21-continuous-latent-decode-audio-design.md](../specs/2026-12-21-continuous-latent-decode-audio-design.md)

## Global Constraints

- Execute in an isolated git worktree (`feat/continuous-latent-decode-audio` branched from `main` = `f94cffb`) via `using-git-worktrees`; **hold PR, merge, and release until all of Phase 29 (`CL0`–`CL5`) is complete and whole-branch reviewed**.
- Never materialize a full-film decoded `IMAGE` tensor (`[N_total, H, W, 3]`) in RAM during `H3C_ExportContinuousLatent`; stream chunks directly into PyAV.
- Default audio gain everywhere is `"raw"` (native BigVGAN `[-1, 1]`), with optional `"film_std5"` on `H3C_ExportContinuousLatent` and `"std5"` on `H3C_ContextAVDecode`; `DEFAULT_CORE_TICKS = 256` (6.4 s), `DEFAULT_HALO_TICKS = 40` (1.0 s).
- Keep `latents.build_continuation(...)` returning its existing 4-tuple `(out, carried_video, carried_audio, ticks)` and keep `audio_continuation = "freeze"` omitted from Timeline JSON (sparse defaults).
- Never modify bundled `examples/*.json`, saved segment `.safetensors`, `manifest.json`, or `{name}_full.mp4` during `H3C_ExportContinuousLatent`.
- Maintain strict MCP & docs parity per `.agents/skills/h3-mcp-parity/SKILL.md` (`extension.py` <-> `coverage.json["nodes"]`, `mcp_adapter/` free of ComfyUI/PyTorch/`av` imports, `docs/MCP.md`, `guide/`, `skills/h3-continuity-*/SKILL.md`, `THIRD_PARTY_NOTICES.md`).
- GPU runs (`CL5`) run strictly on isolated `8189` after checking `gpu.py status`, `nvidia-smi`, `http://127.0.0.1:8188/queue`, and `/system_stats`, holding a `/gpu` turn with 5-minute (`300s`) heartbeats and releasing between bounded stages.
- Python test command prefix on Windows: `$env:COMFY_ROOT='C:\Users\ricar\ComfyUI\ComfyUI_windows_portable\ComfyUI'; C:\Users\ricar\ComfyUI\ComfyUI_windows_portable\python_embeded\python.exe -m unittest ...`

## Review Focus

1. **Audio VAE edge shapes & chunk boundaries:** `T == 1`, `T < core_ticks`, `halo_ticks == 0`, `halo_ticks > prev_audio.shape[-1]`, and both `[B, L, 2]` (ComfyUI `VAE.decode`) and `[B, 2, L]` (raw model) output layouts must decode accurately without index/reshape errors (tested in Task 1).
2. **`cond_audio` survival & exclusion invariants:** Audio-only keyframes injected by `prepare_segment` must survive downstream `drop_guides_before(positive, 0, end_frame)`, respect fractional `target_start * 0.6` when `audio_context_frames > 0`, be skipped when `pin_target_audio=True`, never trigger `carried_difference` or `protection.validate_save` audio drift errors, and `stitch_audio_latents` must not duplicate trailing ticks when `tail_start + ov < prev_ticks` (`73f + 5f`) (tested in Task 2).
3. **`Sol-H3-VAE` VRAM fallback, mid-chain/resolution cuts & `audio_vae=None` double-`std5` guard:** Oversized noncausal scenes must probe 5 tokens before selecting 3-block (`15`-token) super-windows that emit exact `17K+5` frames; mid-chain `first_segment > 1` with `context_frames > 0`, resolution jumps across cuts, odd dimensions, and `audio_vae=None` with `audio_normalize="film_std5"` (skipping re-normalization) must all behave cleanly without touching `manifest.json` (tested in Task 3).
4. **Non-multiple-of-3 `context_frames` (`22f`, `5f`) in `H3C_ContextAVDecode` & drop-in `H3C_SaveSegment` contract:** `new_frames_only` must floor-align `start_tick = start_sample // hop` (never negative slice index at `22f`/`5f`), and `full_clip` must satisfy `H3C_SaveSegment._write_video`, `guide_frame`, `save_memory_frames`, and `{stem}_overlap.mp4` end-to-end (tested in Task 4).
5. **MCP offline isolation & bidirectional coverage/doc/guide parity:** `h3_timeline_edit` `set_chain_settings` must enforce sparse defaults and reject invalid types without importing ComfyUI/PyTorch; `coverage.json["nodes"]`, `docs/MCP.md`, `guide/automation/mcp.md`, `skills/`, `THIRD_PARTY_NOTICES.md`, and `mkdocs build --strict` must all pass cleanly (tested in Task 5).

---

### Task 1 (`CL1`): Chunked BigVGAN Halo Audio Decoder & A/V Rate Matcher

**Files:**
- Create: `h3_continuity/audio_halo.py`
- Modify: `h3_continuity/nodes.py:204-216` (`decode_raw_audio_latent`)
- Test: `tests/python/test_audio_halo_decode.py`

**Interfaces:**
- Consumes: `h3_continuity.media._taper_tail`, `h3_continuity.timing.AUDIO_TICKS_PER_SECOND`
- Produces:
  - `h3_continuity.audio_halo.DEFAULT_CORE_TICKS = 256`
  - `h3_continuity.audio_halo.DEFAULT_HALO_TICKS = 40`
  - `h3_continuity.audio_halo.AUDIO_NORMALIZE_MODES = ("raw", "std5")`
  - `h3_continuity.audio_halo.apply_std5_normalization(waveform: torch.Tensor) -> torch.Tensor`
  - `h3_continuity.audio_halo.decode_audio_halo(audio_vae, audio_latent: torch.Tensor, *, core_ticks: int = 256, halo_ticks: int = 40, prepend_latent: torch.Tensor | None = None, append_latent: torch.Tensor | None = None, normalize: str = "raw") -> tuple[torch.Tensor, int]`
  - `h3_continuity.audio_halo.fit_audio_samples(waveform: torch.Tensor, target_samples: int, sample_rate: int, *, tolerance_samples: int = 800) -> torch.Tensor`

- [ ] **Step 1: Write failing unit tests in `tests/python/test_audio_halo_decode.py`**
  Cover:
  1. `test_chunked_halo_matches_unchunked_31_tick_receptive_field`: deterministic finite-RF 1D conv Audio VAE with `half_rf = 31` ticks (`kernel_size = 63` along ticks before 800× deterministic upsample), testing BOTH `[B, L, 2]` (ComfyUI `VAE.decode`) and `[B, 2, L]` (raw model) output layouts -> assert `decode_audio_halo(..., core_ticks=64, halo_ticks=40)` matches single-pass unchunked decode with `max_abs_err < 1e-5` and exact length `T * 800`.
  2. `test_prepend_and_append_halo_eliminates_boundary_pop`: decode `clip2` with `prepend_latent=clip1` (`halo_ticks=40`) and verify tick 0 matches continuous `torch.cat([clip1, clip2], dim=-1)` decode at the seam to `< 1e-5` (whereas decoding `clip2` alone diverges at tick 0 due to zero padding).
  3. `test_loudness_step_raw_and_film_std5_vs_per_clip_std5`: quiet clip (`rms ~ -24 dBFS`) followed by loud clip (`rms ~ -6 dBFS`) -> per-clip `"std5"` introduces `> 2 dB` gain jump on a matching steady tone, while `"raw"` and whole-film `apply_std5_normalization` produce `0.0 dB` (`< 1e-4 dB`) step.
  4. `test_edge_shapes_single_tick_zero_halo_short_prepend_mono`: `T = 1`, `T < core_ticks`, `halo_ticks = 0`, `prepend_latent` shorter than `halo_ticks`, and 1-channel mono VAE output all decode cleanly without shape/index errors; invalid `normalize` / `core_ticks < 1` / `halo_ticks < 0` raise `ValueError`.
  5. `test_fit_audio_samples_exact_within_one_tick_and_sinc_rate_match`: exact trim/pad (+2 ms taper on pad) when `|L - target| <= 800`; pure 440 Hz + 1200 Hz stereo sine stretched `1,415,200 -> 1,412,000` (0.23% 12-clip drift) yields exact `1,412,000` length and SNR `> 85 dB` against the analytical target frequency.
  6. `test_decode_raw_audio_latent_delegates_to_halo`: verify `nodes.decode_raw_audio_latent` decodes a 320-tick latent in 2 chunks (`core_ticks=256`) matching unchunked decode `< 1e-5` with `"raw"` gain.

- [ ] **Step 2: Run test suite to verify failure**
  Run:
  ```powershell
  $env:COMFY_ROOT='C:\Users\ricar\ComfyUI\ComfyUI_windows_portable\ComfyUI'
  C:\Users\ricar\ComfyUI\ComfyUI_windows_portable\python_embeded\python.exe -m unittest discover -s tests/python -t . -p "test_audio_halo_decode.py" -v
  ```
  Expected: FAIL (`ModuleNotFoundError: No module named 'h3_continuity.audio_halo'`).

- [ ] **Step 3: Implement `h3_continuity/audio_halo.py` and delegate `nodes.decode_raw_audio_latent`**
  - Implement `_resolve_sample_rate(audio_vae)`, `_resolve_hop(audio_vae, sample_rate)`, `_normalize_decoded_chunk(out, expected_samples)`, `apply_std5_normalization(waveform)`, `decode_audio_halo(...)`, and `fit_audio_samples(...)` (chunked 16-tap `half_width=8` Hann-windowed sinc resampler in float32 over 65,536-sample output blocks when `|L - target| > tolerance_samples`, exact trim or zero-pad + `media._taper_tail` when `<= tolerance_samples`).
  - Update `h3_continuity/nodes.py:decode_raw_audio_latent` to call `audio_halo.decode_audio_halo(audio_vae, audio_latent, normalize="raw")`.

- [ ] **Step 4: Run tests to verify pass and commit**
  Run `test_audio_halo_decode.py` + existing audio patch tests (`test_audio_patch*.py` / `test_save_segment*.py`).
  Expected: All PASS.
  Commit: `feat(audio): add chunked BigVGAN Halo audio decoder and sinc A/V rate matcher (CL1)`
  Checkpoint `CL1` in `docs/roadmap-discipline/phases/2026-12-21-continuous-latent-decode-audio.md` and `docs/roadmap-discipline/features.md`.

---

### Task 2 (`CL2`): `Native Audio Guide` (`cond_audio`) + Adaptive 4-Tick Audio Latent Crossfade + Studio/MCP Controls

**Files:**
- Modify: `h3_continuity/timeline.py` (`AUDIO_CONTINUATION_MODES`, `Timeline.audio_continuation`, `parse()`, `layout_key()`)
- Modify: `h3_continuity/latents.py` (`build_continuation`, `build_ending`, `extract_audio_guide`, `inject_audio_guide`, `drop_guides_before`, `stitch_audio_latents`, `stitch_scene_latents`, `join_chain`)
- Modify: `h3_continuity/nodes.py` (`SegmentPlan.audio_continuation`, `prepare_segment`, `H3C_Continue`, `H3C_SaveSegment` entry metadata)
- Modify: `h3_continuity/timeline_node.py` (pass `parsed.audio_continuation` to `prepare_segment` and `build_ending`; skip `cond_audio` when `pin_target_audio=True`; trailing `cond_audio` on `build_ending` in `"guide"` mode)
- Modify: `h3_continuity/timeline_api/contracts.py` (add `"audio_continuation": {"enum": ["freeze", "guide"]}`)
- Modify: `web/h3c_chain_settings.mjs` & `web/h3c_timeline_model.mjs` (UI select + disable feather in guide mode + sparse serialization)
- Modify: `mcp_adapter/src/h3c_mcp/tools/timeline.py` (add `set_chain_settings` op to `TimelineOperation` / `apply_timeline_operations`)
- Test: `tests/python/test_audio_native_guide.py`, `tests/js/continuity_keys.test.mjs`, `tests/web/chain_settings.test.mjs`, `mcp_adapter/tests/test_timeline_edit.py`

**Interfaces:**
- Consumes: `h3_continuity.timing` (`FPS`, `AUDIO_TICKS_PER_SECOND`, `audio_context_window`, `audio_tail_start`, `ticks_for_frames`, `frames_for_tokens`)
- Produces:
  - `h3_continuity.timeline.AUDIO_CONTINUATION_MODES = ("freeze", "guide")`
  - `h3_continuity.latents.AUDIO_LATENT_CROSSFADE_TICKS = 4`
  - `h3_continuity.latents.AUDIO_LATENT_EXACT_TOLERANCE = 1e-5`
  - `h3_continuity.latents.extract_audio_guide(source_frames: int, source_audio: torch.Tensor, context_frames: int, audio_context_frames: int = 0) -> tuple[torch.Tensor, int, int]`
  - `h3_continuity.latents.inject_audio_guide(conditioning, audio_latent: torch.Tensor, target_start_tick: int = 0, *, max_ticks: int | None = None)`
  - `h3_continuity.latents.stitch_audio_latents(prev_audio: torch.Tensor, cur_audio: torch.Tensor, prev_frames: int, context_frames: int, *, crossfade_ticks: int = 4, tolerance: float = 1e-5) -> tuple[torch.Tensor, bool]`
  - `h3_continuity.latents.stitch_scene_latents(parts) -> tuple[torch.Tensor, torch.Tensor | None, dict]` (shared by `join_chain` and `CL3` `continuous_decode`)
  - MCP `TimelineOperation(op="set_chain_settings", chain_settings={...})`

- [ ] **Step 1: Write failing Python, JS, and MCP unit tests**
  1. `tests/python/test_audio_native_guide.py`:
     - `timeline.parse` accepts omitted / `"freeze"` / `"guide"` and rejects `"invalid"` or `True`; `layout_key` omits `"freeze"`, includes `"guide"` on continuing boxes (not fresh cuts), and omits `audio_feather` when `"guide"`.
     - `contracts.schemas()["timeline"]` accepts `"audio_continuation": "guide"` and rejects `"bogus"`.
     - `latents.build_continuation(..., audio_continuation="guide")` keeps `video_mask[:, :, :tokens] == 0`, leaves `audio_mask == 1.0` everywhere, does not overwrite `audio`, and returns `(out, carried_video, None, ticks)`.
     - `prepare_segment(..., audio_continuation="guide")` injects `{"resolved_frame_index": 0, "audio_latent": ...}` onto `positive` (and `target_start * 0.6` when `audio_context_frames=22` with `context_frames=39`), leaves `negative` unmodified, sets `plan.carried_audio = None` and `plan.audio_continuation = "guide"`, and injected `cond_audio` survives a subsequent `latents.drop_guides_before(positive, 0, end_frame)`.
     - `protection.validate_save` and `latents.carried_difference` verify video `carryErr == 0.0` while allowing free audio changes with zero warning/error.
     - `build_ending(..., audio_continuation="guide")` freezes trailing video only (`ending_audio = None`) and `inject_audio_guide` places trailing `cond_audio` at `end_audio_start * 0.6`.
     - `stitch_audio_latents` & `join_chain`: exact bit-identical slice (`crossfaded=False`) when `max_diff <= 1e-5`; 4-tick raised-cosine crossfade (`crossfaded=True`) when `max_diff > 1e-5`; `73f + 5f` (`tail_start=113, ov=8, prev_ticks=122`) trims to `121` without duplicating tick 121.
  2. Extend `tests/js/continuity_keys.test.mjs` and `tests/web/chain_settings.test.mjs`:
     - `audio_continuation: 'guide'` round-trips through `parseState`/`serialize`; `'freeze'` default is never serialized; UI `<select>` toggles `'freeze'`/`'guide'` and disables `featherInput` when `'guide'` is selected.
  3. Extend `mcp_adapter/tests/test_timeline_edit.py`:
     - `set_chain_settings` updates `audio_continuation`, `audio_feather`, `context_noise`, `continuation_guide`, `video_slices`, pops keys reset to defaults (`"freeze"`, `0`, `False`, `True`, `[]`, `None`), and raises `StudioError(code='invalid_arguments')` on unknown keys or invalid values.

- [ ] **Step 2: Run failing tests across Python, Node, and MCP**
  Run `test_audio_native_guide.py`, `node --test tests/js/continuity_keys.test.mjs tests/web/chain_settings.test.mjs`, and `uv run --project mcp_adapter python -m unittest mcp_adapter/tests/test_timeline_edit.py -v`.
  Expected: FAIL on new assertions.

- [ ] **Step 3: Implement `CL2` across Python backend, Studio web UI, and MCP adapter**
  - Update `timeline.py`, `timeline_api/contracts.py`, `latents.py`, `nodes.py`, `timeline_node.py`, `web/h3c_chain_settings.mjs`, `web/h3c_timeline_model.mjs`, and `mcp_adapter/src/h3c_mcp/tools/timeline.py` per Section 6 of the spec.
  - Ensure `cls.patch`, `cls.bridge`, and `replacement_candidates.prepare` remain `"freeze"`, and `timeline_node.py` skips `cond_audio` when `pin_target_audio=True`.
  - Keep `docs/MCP.md` updated with `set_chain_settings` if needed right away or in Task 5 (check `test_documentation.py` — `test_documentation.py` checks `Literal` enums on top-level tool parameters; confirm `mcp_adapter/tests` stays green right now!).

- [ ] **Step 4: Run tests to verify pass and commit**
  Run `test_audio_native_guide.py`, `tests/js/continuity_keys.test.mjs`, `tests/web/chain_settings.test.mjs`, `mcp_adapter/tests/test_timeline_edit.py`, and existing `test_protection_*.py` / `test_timeline*.py`.
  Expected: All PASS.
  Commit: `feat(audio): add Native Audio Guide (cond_audio), adaptive 4-tick audio latent crossfade, and Studio/MCP controls (CL2)`
  Checkpoint `CL2` in roadmap files.

---

### Task 3 (`CL3`): Streaming Scene-Aware Continuous Latent Master Export (`H3C_ExportContinuousLatent`)

**Files:**
- Create: `h3_continuity/continuous_decode.py`
- Modify: `h3_continuity/extension.py` (register `H3C_ExportContinuousLatent`)
- Modify: `h3_continuity/agent_api/coverage.json` (add `"H3C_ExportContinuousLatent"` to `nodes`)
- Test: `tests/python/test_continuous_latent_export.py`

**Interfaces:**
- Consumes: `h3_continuity.audio_halo` (`decode_audio_halo`, `apply_std5_normalization`, `fit_audio_samples`, `DEFAULT_CORE_TICKS`, `DEFAULT_HALO_TICKS`), `h3_continuity.latents.stitch_scene_latents`, `h3_continuity.media` (`CODECS`, `_add_video_stream`, `_add_audio_stream`, `_declick_cut`, `apply_loop_audio_crossfade`, `assemble_entry_audio`, `_replace`), `h3_continuity.store`, `h3_continuity.nodes.sequence_read_lock`, `h3_continuity.nodes.sequences_root`
- Produces:
  - `h3_continuity.continuous_decode.SceneRun` dataclass (`entries`, `leading_skip_frames`, `played_frames`)
  - `h3_continuity.continuous_decode.partition_scenes(entries: list[dict]) -> list[SceneRun]`
  - `h3_continuity.continuous_decode.iter_video_vae_chunks(vae, video_latent: torch.Tensor) -> tuple[str, Iterator[torch.Tensor]]` (returns `(decoder_mode, chunk_iter)` where `decoder_mode in ("temporal_stream", "noncausal_stream", "noncausal_windowed", "vae_chunked")` and each yielded chunk is float32 CPU `[F_chunk, H, W, 3]` in `[0, 1]`)
  - `h3_continuity.continuous_decode.export_continuous_latent(folder, name, vae, *, audio_vae=None, crf=16, codec="H.264", audio_normalize="raw", first_segment=1, last_segment=0, output_suffix="_continuous", audio_core_ticks=256, audio_halo_ticks=40, loop_trim=False) -> tuple[str, str]`
  - `h3_continuity.continuous_decode.H3C_ExportContinuousLatent` (`io.ComfyNode`)

- [ ] **Step 1: Write failing tests in `tests/python/test_continuous_latent_export.py`**
  Cover:
  1. `test_partition_scenes_cuts_lineage_resolution_midchain_and_tail_drop`: multi-scene split at `context_frames == 0`, lineage mismatch (`carried_from != prev.created`), resolution jump at cut, `first_segment > 1` with `leading_skip_frames == entries[0]["context_frames"]`, tail-dropped final clip (`played < frames - context`), and hard `ValueError` on imported latent-less clips or mid-scene dropped frames.
  2. `test_iter_video_vae_chunks_path_a_matches_decode_temporal_in_bounded_chunks`: mock `MiniMaxH3VideoVAE` (`noncausal=False`, `tokens_chunk_size=5`, `token_overlap=2`, `frame_pre_padding=3`, `frame_overlap=5`) -> concatenated streamed chunks match full `decode_temporal` to `< 1e-6`, and every yielded chunk has `shape[0] <= 17`.
  3. `test_iter_video_vae_chunks_path_b_noncausal_stream_and_vram_windowed_fallback`: mock `NonCausalViT3DDecoder` (`block=5, frames_to_trim=3`, `iter_decode`) under both normal VRAM (`noncausal_stream`, exact match to `decode_noncausal`) and tight VRAM (`memory_used_decode > 0.85 * free_vram` -> probes 5-token block first, switches to `noncausal_windowed` with 3-block `15`-token overlap, emits exact `17*K + 5` frames with smooth 17-frame interior blend and zero OOM).
  4. `test_iter_video_vae_chunks_path_c_generic_vae_fallback`: plain stub `VAE` with only `.decode()` -> decodes in `5k+2` 12-token sliding windows with 5-frame linear overlap blend, emitting exact frame count.
  5. `test_export_continuous_latent_multi_scene_mp4_audio_modes_and_invariants`: end-to-end export of a 2-scene sequence (Scene 1: 2 continuing clips with diverging guided audio -> 4-tick latent crossfade; Scene 2: `cut=True` with different latent resolution + odd spatial dim test) using real PyAV:
     - Verifies `{name}_continuous.mp4` exists, decodable by `av.open`, exact total video frame count, exact audio duration within `< 1` video frame, `audio_normalize="raw"` vs `"film_std5"`, `loop_trim=True` drops 1 final frame, `audio_vae=None` falls back to `assemble_entry_audio` and skips `film_std5` with explicit info note.
     - Verifies warning notes appear when segments have post-processing metadata (`fps=48` / `HDR`) or `manifest` has `bridges`/`layers`/`patches`/`reference_audio`.
     - Verifies `manifest.json` and segment `.safetensors` are 100% unmodified after export, and `output_suffix` is safely sanitized (no path traversal).

- [ ] **Step 2: Run test suite to verify failure**
  Run:
  ```powershell
  $env:COMFY_ROOT='C:\Users\ricar\ComfyUI\ComfyUI_windows_portable\ComfyUI'
  C:\Users\ricar\ComfyUI\ComfyUI_windows_portable\python_embeded\python.exe -m unittest discover -s tests/python -t . -p "test_continuous_latent_export.py" -v
  ```
  Expected: FAIL (`ModuleNotFoundError: No module named 'h3_continuity.continuous_decode'`).

- [ ] **Step 3: Implement `h3_continuity/continuous_decode.py` (`CL3` portion) and register node**
  - Implement `SceneRun`, `partition_scenes`, `iter_video_vae_chunks` (Paths A, B with 5-token VRAM probe + 3-block 15-token super-window fallback, and C), chunked 1-second PyAV AAC mux helper, `export_continuous_latent`, and `H3C_ExportContinuousLatent`.
  - Register `H3C_ExportContinuousLatent` in `h3_continuity/extension.py` and `h3_continuity/agent_api/coverage.json["nodes"]`.

- [ ] **Step 4: Run tests to verify pass and commit**
  Run `test_continuous_latent_export.py` and `test_mcp_coverage_guardrail.py`.
  Expected: All PASS.
  Commit: `feat(export): add streaming scene-aware continuous latent exporter H3C_ExportContinuousLatent (CL3)`
  Checkpoint `CL3` in roadmap files.

---

### Task 4 (`CL4`): Lightweight Context-Warmed Single-Clip AV Decode (`H3C_ContextAVDecode`)

**Files:**
- Modify: `h3_continuity/continuous_decode.py` (add `decode_context_av` and `H3C_ContextAVDecode`)
- Modify: `h3_continuity/extension.py` (register `H3C_ContextAVDecode`)
- Modify: `h3_continuity/agent_api/coverage.json` (add `"H3C_ContextAVDecode"` to `nodes`)
- Test: `tests/python/test_context_av_decode.py`

**Interfaces:**
- Consumes: `h3_continuity.audio_halo` (`decode_audio_halo`, `DEFAULT_CORE_TICKS`, `DEFAULT_HALO_TICKS`), `h3_continuity.continuous_decode.iter_video_vae_chunks`, `h3_continuity.latents.split_h3_latent`, `h3_continuity.timing`
- Produces:
  - `h3_continuity.continuous_decode.decode_context_av(samples, vae, *, audio_vae=None, segment=None, audio_normalize="raw", halo_ticks=40, core_ticks=256, video_output="full_clip") -> tuple[torch.Tensor, dict | None, str]`
  - `h3_continuity.continuous_decode.H3C_ContextAVDecode` (`io.ComfyNode`)

- [ ] **Step 1: Write failing tests in `tests/python/test_context_av_decode.py`**
  Cover:
  1. `test_full_clip_audio_halo_lookback_matches_continuous_and_raw_gain`: continuing segment (`context_frames=39`) with `segment.sequence.audio` -> `H3C_ContextAVDecode(video_output="full_clip", audio_normalize="raw")` produces `images.shape[0] == segment.frames` and audio matching continuous `[prev_audio, cur_audio]` decode at tick 0 to `< 1e-5` (and `"std5"` scales by `max(1.0, std * 5.0)`).
  2. `test_full_clip_drop_in_compatible_with_save_segment`: wire `H3C_ContextAVDecode(video_output="full_clip")` output directly into `H3C_SaveSegment.execute` (including `guide_frames=images`) and confirm `_write_video`, `guide_frame`, `save_memory_frames`, and `{stem}_overlap.mp4` all succeed with exact played frames and raw audio saved.
  3. `test_new_frames_only_skips_dead_carried_video_chunks_and_matches_full_decode`: verify with a chunk-counting `ViT3DDecoder` stub that `context_frames=39` skips 1 chunk (`start_tok=5`), `context_frames=90` skips 4 chunks (`start_tok=20`), and `context_frames=141` skips 7 chunks (`start_tok=35`), returning exact `frames - context_frames` frames bit-identical (`max_err < 1e-6`) to full-clip decode.
  4. `test_new_frames_only_context_22_and_5_floor_aligned_audio_no_negative_slice`: verify `context_frames=22` (`start_sample=29333, start_tick=36, local_offset=533`) and `context_frames=5` (`start_sample=6667, start_tick=8, local_offset=267`, plus 5-token `prev_video` warm-up!) return exact `sample_at_frame(frames, 32000) - sample_at_frame(context_frames, 32000)` samples matching continuous decode `< 1e-5` (pulling shortfall halo ticks from `prev_audio` when `start_tick < halo_ticks`).
  5. `test_noncausal_new_frames_only_and_optional_inputs`: `Sol-H3-VAE` (`noncausal=True`) crops cleanly to `images[context_frames:]` with transparent info note; `segment=None` and `audio_vae=None` (`audio=None`) both work cleanly.

- [ ] **Step 2: Run test suite to verify failure**
  Run:
  ```powershell
  $env:COMFY_ROOT='C:\Users\ricar\ComfyUI\ComfyUI_windows_portable\ComfyUI'
  C:\Users\ricar\ComfyUI\ComfyUI_windows_portable\python_embeded\python.exe -m unittest discover -s tests/python -t . -p "test_context_av_decode.py" -v
  ```
  Expected: FAIL (`ImportError` / missing `H3C_ContextAVDecode`).

- [ ] **Step 3: Implement `decode_context_av` & `H3C_ContextAVDecode` and register node**
  - Add `decode_context_av` and `H3C_ContextAVDecode` to `h3_continuity/continuous_decode.py` per Section 8 of the spec (using floor-aligned `start_tick = min(start_sample // hop, max(0, cur_audio.shape[-1] - 1))` in `new_frames_only` mode).
  - Register `H3C_ContextAVDecode` in `h3_continuity/extension.py` and `h3_continuity/agent_api/coverage.json["nodes"]`.

- [ ] **Step 4: Run tests to verify pass and commit**
  Run `test_context_av_decode.py` and `test_mcp_coverage_guardrail.py`.
  Expected: All PASS.
  Commit: `feat(decode): add context-warmed single-clip AV decoder H3C_ContextAVDecode (CL4)`
  Checkpoint `CL4` in roadmap files.

---

### Task 5 (`CL5` Part 1): MCP Documentation, User Guide, End-User Skills, and MIT Attribution Parity

**Files:**
- Modify: `docs/MCP.md` (document `set_chain_settings` op + `audio_continuation` in `h3_timeline_edit` section)
- Modify: `guide/automation/mcp.md` (sync `h3_timeline_edit` summary if needed)
- Modify: `guide/continuity/long-chains.md` (document `audio_continuation` `"freeze"` vs `"guide"`, `H3C_ContextAVDecode`, and `H3C_ExportContinuousLatent`)
- Modify: `guide/reference/nodes.md` (document `H3C_ContextAVDecode` and `H3C_ExportContinuousLatent` schemas & defaults)
- Modify: `skills/h3-continuity-joins/SKILL.md` (guidance on `H3C_ExportContinuousLatent`, `H3C_ContextAVDecode`, `audio_continuation`)
- Modify: `skills/h3-continuity-sound/SKILL.md` (guidance on `audio_continuation="guide"` with `ref_audio`/voice clips, `"raw"` vs `"film_std5"`, and Halo audio decoding)
- Modify: `THIRD_PARTY_NOTICES.md` (credit MIT `sfumato-ai/tela` for chunked BigVGAN Halo audio decoding and MIT `knoic/ComfyUI-MiniMaxH3-PrefixStream` for `Native Audio Guide` / adaptive audio latent crossfade / streaming continuous latent decode ideas)
- Verify: `h3_continuity/agent_api/coverage.json` (confirm `nodes` & `features` match 1-to-1)

- [ ] **Step 1: Update docs, user guide, shipped skills, and `THIRD_PARTY_NOTICES.md`**
  - Keep all Markdown free of trailing whitespace / double-space line breaks.
  - Keep `skills/` strictly end-user guidance naming current `h3_*` tools and valid `h3c://` URIs.
  - Preserve full MIT notice text and accurate attribution for both `knoic/ComfyUI-MiniMaxH3-PrefixStream` and `sfumato-ai/tela` in `THIRD_PARTY_NOTICES.md`.

- [ ] **Step 2: Run full CPU + MCP + Docs guardrail suites**
  Run:
  ```powershell
  node tests/run.mjs
  uv run --project mcp_adapter python -m unittest discover -s mcp_adapter/tests -t mcp_adapter -v
  uv run --with-requirements requirements-docs.txt python -m mkdocs build --strict --site-dir .tmp/site
  ```
  Expected: All JS tests pass, all host Python tests pass (excluding only the 6 known pre-existing upstream `PromptExecutor.success` errors in untouched `test_minimax_image_still.py` and `test_ph3_image_lazy.py`), all `mcp_adapter` tests pass, and `mkdocs build --strict` exits 0 with zero warnings.

- [ ] **Step 3: Commit docs/skills/notices parity**
  Commit: `docs(parity): document Phase 29 nodes, audio_continuation, MCP set_chain_settings, and MIT notices (CL5)`

---

### Task 6 (`CL5` Part 2): Isolated `8189` GPU Verification, Results Report, Whole-Branch Review & Phase 29 Completion

**Files:**
- Create: `docs/research/2026-12-21-continuous-latent-decode-audio-results.md`
- Modify: `docs/roadmap-discipline/phases/2026-12-21-continuous-latent-decode-audio.md` (mark `CL5` passing with evidence)
- Modify: `docs/roadmap-discipline/features.md` (update Recovery State after whole-branch review)

- [ ] **Step 1: Pre-flight GPU safety check & acquire `/gpu` ticket**
  Check ALL FOUR before starting isolated `8189`:
  1. `python C:\Users\ricar\.agents\skills\gpu\scripts\gpu.py status`
  2. `nvidia-smi` (verify idle VRAM/utilization)
  3. `Invoke-RestMethod http://127.0.0.1:8188/queue` (verify `queue_running` and `queue_pending` empty)
  4. `Invoke-RestMethod http://127.0.0.1:8188/system_stats`
  Acquire `/gpu` turn with owner `9b93bd8a-7eeb-4e2a-8ecf-ec74563d9928` and renew every `300s` (5 minutes) while holding; release cleanly between bounded stages.

- [ ] **Step 2: Run Fixture 1 (12-clip ~45–60s chain continuous export & Halo decode verification) on isolated `8189`**
  - Verify real `MiniMaxH3AudioVAE` chunked (`core_ticks=256, halo_ticks=40`) vs unchunked decode `max_abs_err` directly on GPU.
  - Export `_continuous.mp4` (`H3C_ExportContinuousLatent`, `"raw"` and `"film_std5"`) on a 12-clip continuing chain (reusing existing Phase 28 saved latents or generating fresh clips in `.tmp/` scratch, never mutating originals) and compare against pixel-stitched `_full.mp4`:
    - `seam_checks.video_join` MAE & luma step across all 11 continuation seams.
    - `seam_checks.audio_join` `rms_step_db` & `overlap_lag` across all 11 seams.
    - Exact video vs audio stream durations (`|dur_a - dur_v| < 0.05 s`).
    - Peak RSS memory delta during `H3C_ExportContinuousLatent` (confirming bounded O(1) RAM).
    - `H3C_ContextAVDecode(audio_normalize="raw")` single-clip RMS loudness vs `_continuous.mp4` (`< 0.5 dB`) and `video_output="new_frames_only"` vs `"full_clip"` pixel parity (`max_err < 1e-4`).

- [ ] **Step 3: Run Fixture 2 (Multi-scene `cut=True` + `audio_continuation="guide"` with external `ref_audio`) on isolated `8189`**
  - Using `Minimax-h3_Singularity_ref2va_v3_pruned_int8.safetensors` + `minimax_h3_ref2v_turbo_fusion_8step_v1.0_pruned_comfyui.safetensors` (8 steps) (or Veda for sparse check), render a 3-clip sequence: Clip 1 fresh -> Clip 2 continuing with `audio_continuation="guide"` + external `ref_audio` -> Clip 3 `cut=True` new scene.
  - Verify Clip 2 `carryErr == 0.0` on video, free audio generation following `ref_audio` without frozen-prefix collision, adaptive 4-tick audio latent crossfade at Clip 1->2, and 0-frame video cut + de-clicked audio cut at Clip 2->3 in `_continuous.mp4`.
  - Release `/gpu` ticket, stop isolated `8189`, and clean `.tmp/` junctions safely (`cmd /c rmdir` before `Remove-Item`).

- [ ] **Step 4: Record GPU results report, fix any GPU findings, and run final verification**
  - Write `docs/research/2026-12-21-continuous-latent-decode-audio-results.md` with exact measurements.
  - Re-run full verification:
    - `node tests/run.mjs`
    - `uv run --project mcp_adapter python -m unittest discover -s mcp_adapter/tests -t mcp_adapter -v`
    - `uv run --with-requirements requirements-docs.txt python -m mkdocs build --strict --site-dir .tmp/site`
    - `git diff --check main..HEAD`
    - `node C:\Users\ricar\.agents\skills\roadmap-discipline\scripts\roadmap.mjs check --strict`

- [ ] **Step 5: Dispatch fresh Whole-Branch Code Reviewer (`research`, `Model: "pro"`)**
  - Address every valid finding, re-run affected tests + `git diff --check main..HEAD`, checkpoint `CL5` passing in roadmap ledgers, and present final Phase 29 completion + branch finish options to user.
