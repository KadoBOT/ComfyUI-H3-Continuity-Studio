# H3 Timeline Video Editing Studio — Milestone 2 (Audio-Only & Keyframe-First Patches) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build Milestone 2 (`M2.1` Audio-Only Range Patches and `M2.2` Keyframe-First Surgical Still Fixes) on top of Milestone 1's `clip-edits-1` architecture—delivering instant CPU `mute`/`duck` audio envelopes, Arm D AI audio-only regeneration with lazy video-skip + packet stream-copy + raw `audio_vae` decode, and `keyframe_chunk` surgical still anchoring via `H3C_MiniMaxH3ImageStill` (or uploaded stills) + `MiniMaxH3AddGuide`.

**Architecture:** Plug directly into Milestone 1's shared `box.patches[]` array (`clip-edits-1`), `H3C_Timeline.PATCH_HANDLERS`, `H3C_SaveSegment.check_lazy_status()` / `save_patch()`, `stacks.py` compositor (`_sound` + `build`), and `PatchInspector` registries (`registerAudioMode` / `registerKindSection`). `M2.1` adds instant CPU `mute`/`duck` (`20ms` cosine ramps + zero-reencode stream-copy) and Arm D (`video_mask=0`, `audio_mask=1` on `[in_tick:out_tick]`, T2VA, lazy `images`/`guide_frames` skip, raw `audio_vae` decode with lazy `VAEDecodeAudio` fallback + `15–25ms` cosine splice). `M2.2` adds `kind: "keyframe_chunk"` with clip-local `guide_frame` (`k`) + `keyframe_image`, frame extraction + `H3C_MiniMaxH3ImageStill` editing via existing `stills.prepare`/`stills.result`, and `MiniMaxH3AddGuide` at `(context_frames + k) - output_start_l` alongside Arm A's `@chunk` `<Video 1>` recipe.

**Tech Stack:** Python 3.12+, PyTorch, PyAV (`av`), NumPy, safetensors, ComfyUI V3 `comfy_api.latest.io`, aiohttp (`routes.py`), Vanilla ES Modules (`web/`, zero bundler), `unittest` (Python), `node --test` (JS).

**Spec:** `docs/superpowers/specs/2026-11-30-h3-timeline-video-editing-design.md` *(Depends on Milestone 1: `docs/superpowers/plans/2026-11-30-milestone-1-video-editing-studio.md`)*

## Global Constraints

- **Base branch (`B1`):** Built on top of Milestone 1 branched off `013ebb5` (`feat/h3-story-rewrite-magnetic-cut`). Do NOT re-introduce Magnetic Cut UI.
- **Zero FFmpeg subprocesses:** All audio enveloping/splicing, frame extraction, and video packet stream-copying MUST use PyAV (`av`) + NumPy/PyTorch/PIL/safetensors only.
- **Vanilla ES Modules & cache versioning:** Zero JS bundlers or external CDN assets. After any `web/` edit, run `node tools/module_versions.mjs --write` and verify `node --test tests/js/module_versions.test.mjs`.
- **Feature flag:** Reuse Milestone 1's single `CLIP_EDITS_FEATURE = "clip-edits-1"` flag; active (`bypass === false`) patches on a box are validated for non-overlap **independently per channel** (video writers: `ai_chunk`, `keyframe_chunk`, `take`; audio writers: `audio_patch` or normalized `audio_mode === "regenerate"`), allowing a video-only patch (`keep_original`) and an overlapping `audio_patch` to remain active together.
- **Do NOT overload `box.layers[]` (`video-layers-1`):** Leave `h3_continuity/layers.py` whitelist and existing `test_layers.py` / `test_video_layers_acceptance.py` 100% untouched.
- **Drop-in ComfyUI workflow compatibility:** Arm D and `keyframe_chunk` MUST work drop-in with existing `H3C_Timeline → [optional H3C_ContinuityProtection] → Sampler → VAEDecode / VAEDecodeAudio → [optional upscale / RIFE / HDR / grade] → H3C_SaveSegment` graphs with zero new router node.
- **ComfyUI lazy socket rules:** `H3C_SaveSegment.images`, `audio`, and `guide_frames` remain lazy (`check_lazy_status()`); Arm D MUST omit `images` and `guide_frames`, and omit `audio` whenever `H3C_Timeline.audio_vae` is wired. `H3C_Timeline.text_generator`, `still_recipe`, and `still_image` remain `raw_link=True, lazy=True`.
- **MiniMax H3 engine physics:** Never use fractional `denoise_mask < 1.0`. Keep `replacement.UNAVAILABLE = True`. `H3C_ContinuityProtection` passes through cleanly on Arm D (`video_mask = 0` everywhere) and stays active on `keyframe_chunk` (with capstone suppressed when a guide owns the pose).
- **Authoritative `manifest["patches"]` & `base_take` truth:** Never persist `active_take` on `box.patches[]`. Record `base_take` on `ai_audio_only` and `keyframe_chunk` manifest entries; auto-bypass stale AI patches on base-take change while keeping CPU `mute`/`duck` active.
- **Managed Project API boundary:** `/h3c/api/v1/projects` (`h3_continuity/timeline_api/`) stays separate and untouched.
- **Test runners (`tests/run.mjs`):** JS/Web via `node --test <file>`; Python via `$H3_PYTHON -m unittest <module> -v` (with `COMFY_ROOT` set as in `tests/run.mjs`); full suite via `node tests/run.mjs`.

## Review Focus

1. **`VAEDecodeAudio` global `std * 5.0` limiter fallback vs raw `audio_vae` decode:** When `H3C_Timeline.audio_vae` is unwired and `H3C_SaveSegment` lazily falls back to workflow `audio` (`VAEDecodeAudio`), a loud regenerated burst (e.g., thunderclap) triggers global `std * 5.0` attenuation across the whole decoded clip; splicing ONLY `[in_sample : out_sample]` with a `20ms` cosine crossfade into the base waveform MUST keep outside audio bit-identical, and when `audio_vae` IS wired, raw decode MUST skip `std * 5.0` limiting and skip evaluating the workflow `audio` socket entirely. *(Pinned in Task 4)*
2. **40 Hz audio tick rounding/clamping on continuing clips & sub-40ms CPU ramp clamping:** Mapping 24 fps clip-local `[in_frame, out_frame)` to 40 Hz ticks on a continuing clip (`context_frames > 0`) MUST add `context_frames` first, use `floor` for `in_tick` and `ceil` for `out_tick`, and clamp to `[0, total_audio_ticks]` so non-multiples-of-3 never leave an un-regenerated tick gap or index past `T_a`; CPU `mute`/`duck` envelopes on spans `< 40ms` MUST clamp ramp width to `(end_sample - start_sample) // 2` without inverting or bleeding outside `[in_frame, out_frame)`. *(Pinned in Tasks 1, 2 & 3)*
3. **Stream-copying HDR 10-bit / HEVC (`hvc1`) / 48 fps base video on Arm D & audio-only stacks + `H3C_ContinuityProtection` passthrough:** PyAV `add_stream_from_template(..., opaque=True)` must preserve HEVC `hvc1` tag, 10-bit `yuv420p10le` / BT.2020 color metadata, and exact 48/72 fps packet PTS/DTS/duration with zero video decode/re-encode; AND `H3C_ContinuityProtection` in a drop-in workflow MUST cleanly pass through on Arm D instead of failing carried-mask validation when `video_mask == 0` everywhere. *(Pinned in Tasks 2 & 3)*
4. **`MiniMaxH3AddGuide` frame index `(context_frames + k) - output_start_l` on continuing clips, near-edge clamps, and `>362f` windows:** Omitting `context_frames` or `output_start_l` lands the surgical still inside frozen prefix tokens or on the wrong frame; `frame_idx` MUST equal `(context_frames + k) - output_start_l`, reject `k` outside `[in_frame, out_frame)`, survive `drop_guides_before`, and suppress protection capstone while keeping statistical protection active. *(Pinned in Tasks 1 & 5)*
5. **Stale `base_take` auto-bypass asymmetry (`ai_audio_only` & `keyframe_chunk` vs CPU `mute`/`duck`) & Flatten gating:** Switching base take `T1 → T2` MUST auto-bypass `ai_audio_only` and `keyframe_chunk` patches whose `base_take != T2` while keeping CPU `mute`/`duck` patches active on `T2`, AND `check_flatten_eligibility` MUST require GPU Flatten (`mode="gpu"`) whenever any active CPU `mute`/`duck` envelope is present while allowing Instant Flatten (`mode="instant"`) for a single unfaded full-clip `keyframe_chunk` or `ai_audio_only` patch. *(Pinned in Tasks 1 & 2)*

---

## File Structure

### New Test Files
- `tests/python/test_m2_patches_model.py`: Schema validation (`audio_patch`, `keyframe_chunk`), 40 Hz tick window math, `compute_keyframe_guide_index`, stale `base_take` asymmetry, and Flatten eligibility.
- `tests/python/test_m2_audio_stacks.py`: `apply_gain_envelope` (`mute`/`duck` + sub-40ms clamp), `splice_audio_range` (`15–25ms` cosine crossfade), `stream_copy_video_with_audio` (HEVC `hvc1` / HDR 10-bit / 48 fps), and `stacks.py` audio-only fast path & stale bypass.
- `tests/python/test_m2_arm_d_timeline.py`: `latents.build_audio_patch`, `H3C_Timeline` Arm D T2VA dispatch, `protection.passthrough_reason` on Arm D, and `SegmentPlan.audio_vae` / lazy flags.
- `tests/python/test_m2_arm_d_save.py`: `decode_raw_audio_latent`, `H3C_SaveSegment.check_lazy_status()` Arm D matrix, raw `audio_vae` vs `VAEDecodeAudio` `std*5` fallback splice, packet stream-copy, and `manifest["patches"]` `base_take` + `context_frames`.
- `tests/python/test_m2_keyframe_chunk.py`: `shot_preview.load_patch_guide_image`, `H3C_Timeline` `keyframe_chunk` Arm A + `MiniMaxH3AddGuide` at `(context_frames + k) - output_start_l` (fresh, continuing, near-edge, `>362f` windowed), and capstone suppression.
- `tests/python/test_m2_fix_still_frame.py`: `stills.extract_clip_frame`, `POST /h3c/patches/extract-frame`, and `stills.prepare` `target.kind == "patch_frame"` via `H3C_MiniMaxH3ImageStill` (and custom `still_image` subgraphs).
- `tests/web/m2_audio_and_keyframe_patches.test.mjs`: JS model (`audio_patch` / `keyframe_chunk`), `PatchInspector` M2 controls (`Mute`/`Duck`/`AI Audio` & `Fix Still Frame`/`Upload Retouched Still`), quick-create triggers, and `stackEl` badges.

### Modified Files (Verified on `013ebb5` + Milestone 1)
- `h3_continuity/patches.py` *(M1 Task 3)*: Extend `parse_patches`, `is_stale_ai_patch`, `check_flatten_eligibility`; add `AudioPatchWindow`, `compute_audio_tick_window`, `compute_keyframe_guide_index`.
- `h3_continuity/media.py:153-165, 308-368, 567-666`: Add `apply_gain_envelope`, `splice_audio_range`, `stream_copy_video_with_audio`.
- `h3_continuity/stacks.py:43-60, 102-262`: Extend `_sound` for `"mute"`, `"duck"`, `"ai_audio_only"`; zero-reencode stream-copy path in `build` for audio-only edits; fingerprint `audio_patch` params in `sources`.
- `h3_continuity/latents.py:46-140`: Add `build_audio_patch(source_video, source_audio, in_tick, out_tick)`.
- `h3_continuity/protection.py:98-108`: Passthrough on Arm D (`audio_only` / `patch_kind == "audio_patch"`).
- `h3_continuity/nodes.py:24, 43-66, 278-360` *(+ M1 `SegmentPlan.get`, `check_lazy_status`, `save_patch`)*: Add `SegmentPlan.audio_vae`, `decode_raw_audio_latent`, Arm D branch in `save_patch()`.
- `h3_continuity/shot_preview.py:6-33`: Add `load_patch_guide_image(image)` supporting `output/h3_previews/*.png` and Studio `pictures/`.
- `h3_continuity/timeline_node.py:598-599, 825-990` *(+ M1 `PATCH_HANDLERS`)*: Register `"audio_patch"` and `"keyframe_chunk"` handlers.
- `h3_continuity/stills.py:51-73, 301-382, 738-766`: Add `extract_clip_frame(body)` and `target.kind == "patch_frame"` in `prepare()` / `_prepare_pixels()`.
- `h3_continuity/routes.py:101-137, 583-588`: Register `POST /h3c/patches/extract-frame`.
- `web/h3c_timeline_model.mjs`, `web/h3c_patch_inspector.mjs`, `web/h3c_timeline_editor.mjs:1947-1998`, `web/h3c_studio.mjs:1572-1620`: M2 patch model helpers, Patch Inspector audio & keyframe sections, `[In, Out]` quick actions, and `stackEl` badges.

---

### Task 1: M2 Patch Schema, 40 Hz Tick Window, Keyframe Guide Index, Staleness & Flatten Eligibility

**Files:**
- Modify: `h3_continuity/patches.py` *(created in M1 Task 3)*
- Test: `tests/python/test_m2_patches_model.py`

**Interfaces:**
- Consumes (from M1 Task 3): `PatchWindow`, `FlattenEligibility`, `parse_patches(raw_box)`, `compute_window(rendered_frames, context_frames, in_frame, out_frame, exit_mode, max_frames=362, carry_budget=39) -> PatchWindow`, `validate_non_overlapping(patches)`, `is_stale_ai_patch(patch, manifest_entry, active_base_created) -> bool`, `check_flatten_eligibility(timeline, box_index, folder, manifest) -> FlattenEligibility`, `timeline.preview_file`, `timeline.picture_file`, `timing.FPS` (`24`), `timing.AUDIO_TICKS_PER_SECOND` (`40`), `timing.GRID_STEP` (`17`)
- Produces:
  - `AudioPatchWindow` dataclass (`in_tick, out_tick, rel_in_tick, rel_out_tick, output_start_l, output_end_l, run_frames, is_full_clip`)
  - `compute_audio_tick_window(rendered_frames: int, context_frames: int, in_frame: int, out_frame: int, total_audio_ticks: int, max_frames: int = 362) -> AudioPatchWindow`
  - `compute_keyframe_guide_index(context_frames: int, guide_frame: int, window: PatchWindow) -> int`
  - Extended `parse_patches`, `is_stale_ai_patch`, and `check_flatten_eligibility` for `audio_patch` & `keyframe_chunk`

- [ ] **Step 1: Write failing tests for M2 schema, 40 Hz tick rounding (Review Focus #2), keyframe index (Review Focus #4), and staleness/flatten gating (Review Focus #5)**

Create `tests/python/test_m2_patches_model.py`:
```python
class M2PatchesModelTests(unittest.TestCase):
    def test_parse_audio_patch_and_keyframe_chunk_validation(self):
        parsed = patches.parse_patches({
            "frames": 124,
            "patches": [
                {"id": "p_duck", "kind": "audio_patch", "in_frame": 10, "out_frame": 30,
                 "audio_mode": "duck", "gain_db": -12.0, "bypass": False},
                {"id": "p_kf", "kind": "keyframe_chunk", "in_frame": 39, "out_frame": 85,
                 "exit_mode": "keep_ending", "audio_mode": "keep_original", "guide_frame": 60,
                 "guide_image": {"filename": "import_abc.png", "subfolder": "h3_previews", "type": "output"}},
            ],
        })
        self.assertEqual(parsed[0]["gain_db"], -12.0)
        self.assertEqual((parsed[1]["guide_frame"], parsed[1]["keyframe_image"]["filename"]), (60, "import_abc.png"))
        with self.assertRaises(ValueError):
            patches.parse_patches({"frames": 124, "patches": [
                {"id": "bad_db", "kind": "audio_patch", "in_frame": 0, "out_frame": 20, "audio_mode": "duck", "gain_db": -99.0}
            ]})
        with self.assertRaises(ValueError):
            patches.parse_patches({"frames": 124, "patches": [
                {"id": "bad_kf", "kind": "keyframe_chunk", "in_frame": 39, "out_frame": 85, "guide_frame": 85}
            ]})

    def test_audio_tick_bounds_floor_ceil_and_clamp_on_continuing_clip(self):
        # Spike baseline: 124f fresh, [39, 85), T_a=207 -> exact [65:142]
        w0 = patches.compute_audio_tick_window(124, 0, 39, 85, 207)
        self.assertEqual((w0.in_tick, w0.out_tick, w0.output_start_l, w0.is_full_clip), (65, 142, 0, True))
        # Review Focus #2: continuing clip ctx=39, rendered=119, T_a=263, [10, 25) -> floor(49*40/24)=81, ceil(64*40/24)=107
        w1 = patches.compute_audio_tick_window(119, 39, 10, 25, 263)
        self.assertEqual((w1.in_tick, w1.out_tick), (81, 107))
        # End clamp & >362f 17f-aligned window
        w_end = patches.compute_audio_tick_window(119, 39, 118, 119, 263)
        self.assertTrue(0 <= w_end.in_tick < w_end.out_tick <= 263)
        w_long = patches.compute_audio_tick_window(498, 0, 200, 240, 830, max_frames=362)
        self.assertEqual((w_long.is_full_clip, w_long.output_start_l % 17), (False, 0))
        self.assertLessEqual(w_long.run_frames, 362)

    def test_compute_keyframe_guide_index_continuing_near_edge_and_windowed(self):
        # Review Focus #4: continuing (39+5)-0=44; near-start (0+2)-0=2; windowed >362f (39+215)-output_start_l
        w_cont = patches.compute_window(119, 39, 0, 20, "keep_ending", max_frames=362)
        self.assertEqual(patches.compute_keyframe_guide_index(39, 5, w_cont), 44)
        w_near = patches.compute_window(124, 0, 0, 20, "keep_ending", max_frames=362)
        self.assertEqual(patches.compute_keyframe_guide_index(0, 2, w_near), 2)
        w_win = patches.compute_window(498, 39, 200, 240, "keep_ending", max_frames=362)
        self.assertEqual(patches.compute_keyframe_guide_index(39, 215, w_win), (39 + 215) - w_win.output_start_l)

    def test_stale_base_take_bypasses_ai_audio_and_keyframe_keeps_cpu_duck_active(self):
        # Review Focus #5
        self.assertTrue(patches.is_stale_ai_patch({"kind": "audio_patch", "audio_mode": "ai_audio_only"}, {"base_take": "T1"}, "T2"))
        self.assertTrue(patches.is_stale_ai_patch({"kind": "keyframe_chunk"}, {"base_take": "T1"}, "T2"))
        self.assertFalse(patches.is_stale_ai_patch({"kind": "audio_patch", "audio_mode": "mute"}, None, "T2"))
        self.assertFalse(patches.is_stale_ai_patch({"kind": "audio_patch", "audio_mode": "duck", "gain_db": -12.0}, None, "T2"))

    def test_flatten_eligibility_requires_gpu_for_cpu_duck_allows_instant_for_keyframe(self):
        # Active CPU mute/duck -> FlattenEligibility(mode="gpu", needs_audio_vae=True)
        # Single active full-clip unfaded keyframe_chunk or ai_audio_only -> FlattenEligibility(mode="instant", ...)
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m unittest tests.python.test_m2_patches_model -v`
Expected: FAIL (`AttributeError: module 'h3_continuity.patches' has no attribute 'compute_audio_tick_window'`).

- [ ] **Step 3: Implement M2 extensions in `h3_continuity/patches.py`**

1. Extend `parse_patches(raw_box: dict) -> list[dict]`:
   - `kind == "audio_patch"`: validate `audio_mode in ("mute", "duck", "ai_audio_only")`; for `"duck"`, validate finite `gain_db` in `[-60.0, 12.0]` (default `-12.0`); for `"mute"` / `"ai_audio_only"`, set `gain_db = None`; force `snapped_start = snapped_end = exit_mode = ref_mode = keyframe_image = guide_frame = None`.
   - `kind == "keyframe_chunk"`: inherit `ai_chunk` validations; normalize `"guide_image"` alias onto `"keyframe_image"` and validate non-null descriptors via `timeline.preview_file` or `timeline.picture_file`; validate `guide_frame` is an `int` (not `bool`) with `in_frame <= guide_frame < out_frame` (default `in_frame` if omitted on a draft).
2. Add `AudioPatchWindow` and `compute_audio_tick_window(rendered_frames, context_frames, in_frame, out_frame, total_audio_ticks, max_frames=362) -> AudioPatchWindow`:
   ```python
   total_l = context_frames + rendered_frames
   in_tick = max(0, min(math.floor((context_frames + in_frame) * 40 / 24), total_audio_ticks - 1))
   out_tick = max(in_tick + 1, min(math.ceil((context_frames + out_frame) * 40 / 24), total_audio_ticks))
   if total_l <= max_frames:
       return AudioPatchWindow(in_tick, out_tick, in_tick, out_tick, 0, total_l, total_l, True)
   in_l, out_l = context_frames + in_frame, context_frames + out_frame
   output_start_l = (in_l // 17) * 17
   output_end_l = min(total_l, max(output_start_l + 5, ((max(out_l - 5, 0) + 16) // 17) * 17 + 5))
   run_frames = output_end_l - output_start_l
   if run_frames > max_frames:
       raise ValueError(f"Audio patch span ({run_frames}f) exceeds max_frames ({max_frames})")
   base_tick = round(output_start_l * 40 / 24)
   win_ticks = timing.ticks_for_frames(run_frames)
   rel_in = max(0, min(in_tick - base_tick, win_ticks - 1))
   rel_out = max(rel_in + 1, min(out_tick - base_tick, win_ticks))
   return AudioPatchWindow(in_tick, out_tick, rel_in, rel_out, output_start_l, output_end_l, run_frames, False)
   ```
3. Add `compute_keyframe_guide_index(context_frames: int, guide_frame: int, window: PatchWindow) -> int`: return `idx = (context_frames + guide_frame) - window.output_start_l`, asserting `(window.edit_start_l - window.output_start_l) <= idx < (window.edit_end_l - window.output_start_l)` (else `ValueError`).
4. Verify `is_stale_ai_patch` returns `True` on `base_take` mismatch for `ai_chunk`, `keyframe_chunk`, and `audio_mode == "ai_audio_only"`, and `False` for CPU `mute`/`duck`.
5. Update `check_flatten_eligibility`: return `FlattenEligibility(mode="gpu", reason=..., needs_audio_vae=True)` if any active non-stale patch has `audio_mode in ("mute", "duck")`; allow `mode="instant"` for a single active non-stale full-clip unfaded `keyframe_chunk` or single full-clip `ai_audio_only` (no trims/layers/freeze/other active patches).

- [ ] **Step 4: Run tests to verify pass**

Run: `python -m unittest tests.python.test_m2_patches_model tests.python.test_patches -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add h3_continuity/patches.py tests/python/test_m2_patches_model.py
git commit -m "feat: add M2 audio_patch and keyframe_chunk schema, 40Hz tick math, and guide index"
```

---

### Task 2: CPU Audio Envelopes (`mute`/`duck`), Waveform Crossfade Splice & Packet Stream-Copy (`media.py` & `stacks.py`)

**Files:**
- Modify: `h3_continuity/media.py:153-165, 308-368, 567-666`
- Modify: `h3_continuity/stacks.py:43-60, 102-262`
- Test: `tests/python/test_m2_audio_stacks.py`

**Interfaces:**
- Consumes: `patches.is_stale_ai_patch`, `media._add_audio_stream`, `media._mux_audio`, `timing.sample_at_frame`
- Produces:
  - `media.apply_gain_envelope(waveform: torch.Tensor, sample_rate: int, start_sample: int, end_sample: int, gain: float, ramp_seconds: float = 0.020) -> torch.Tensor`
  - `media.splice_audio_range(base_waveform: torch.Tensor, patch_waveform: torch.Tensor, sample_rate: int, start_sample: int, end_sample: int, crossfade_seconds: float = 0.020, *, patch_sample_rate: int | None = None) -> torch.Tensor`
  - `media.stream_copy_video_with_audio(source_video_path: str, output_path: str, audio: tuple[torch.Tensor, int] | None = None) -> dict`
  - Extended `stacks._sound(...)` supporting `"mute"`, `"duck"` (`gain_db`), and `"ai_audio_only"` in base coordinates before `[trim_in : trim_out]`
  - Zero-reencode stream-copy path in `stacks.build(...)` when a clip has ONLY audio edits, plus `audio_patch` fingerprinting in `stacks.sources(...)`

- [ ] **Step 1: Write failing tests for envelopes (incl. Review Focus #2 sub-40ms clamp), 20ms splice, HDR/HEVC/48fps stream-copy (Review Focus #3), and `stacks.py` audio-only fast path (Review Focus #5)**

Create `tests/python/test_m2_audio_stacks.py`:
```python
class M2AudioAndStacksTests(unittest.TestCase):
    def test_mute_and_duck_envelope_20ms_cosine_and_bit_identical_outside(self):
        sr = 32000
        base = torch.full((2, sr * 2), 0.5, dtype=torch.float32)
        muted = media.apply_gain_envelope(base, sr, 16000, 48000, 0.0, ramp_seconds=0.020)
        self.assertTrue(torch.equal(muted[:, :16000], base[:, :16000]))
        self.assertTrue(torch.equal(muted[:, 48000:], base[:, 48000:]))
        self.assertEqual(float(muted[:, 16640:47360].abs().max()), 0.0)
        self.assertLess(float(muted[0, 16000:16641].diff().abs().max()), 0.01)
        ducked = media.apply_gain_envelope(base, sr, 16000, 48000, 10 ** (-12.0 / 20.0))
        self.assertAlmostEqual(float(ducked[0, 32000]), 0.5 * (10 ** (-12.0 / 20.0)), places=5)

    def test_cpu_ramp_clamps_on_sub_40ms_span_without_bleed(self):
        # Review Focus #2: 10ms span (320 samples @ 32kHz) < 2 * 20ms (1280 samples)
        base = torch.ones((2, 4000), dtype=torch.float32)
        out = media.apply_gain_envelope(base, 32000, 1000, 1320, 0.0, ramp_seconds=0.020)
        self.assertTrue(torch.equal(out[:, :1000], base[:, :1000]))
        self.assertTrue(torch.equal(out[:, 1320:], base[:, 1320:]))
        self.assertTrue(0.0 <= float(out.min()) and float(out.max()) <= 1.0)

    def test_splice_audio_range_20ms_crossfade_preserves_outside_bit_identically(self):
        sr = 32000
        base = torch.full((2, sr * 2), 0.25, dtype=torch.float32)
        patch = torch.full((2, sr * 2), -0.75, dtype=torch.float32)
        out = media.splice_audio_range(base, patch, sr, 16000, 48000, crossfade_seconds=0.020)
        self.assertTrue(torch.equal(out[:, :16000], base[:, :16000]))
        self.assertTrue(torch.equal(out[:, 48000:], base[:, 48000:]))
        self.assertTrue(torch.allclose(out[:, 16640:47360], patch[:, 16640:47360]))
        self.assertLess(float(out[0, 15999:16641].diff().abs().max()), 0.02)

    def test_stream_copy_preserves_hevc_hdr_and_48fps_timestamps(self):
        # Review Focus #3: write 48fps 10-bit HDR HEVC (hvc1) clip via write_segment_video(..., codec="HEVC", color_space="HDR"),
        # stream-copy with new audio, assert codec=="hevc", codec_tag=="hvc1", pix_fmt=="yuv420p10le",
        # average_rate==48, and exact packet PTS/DTS sequence match source.

    def test_stacks_audio_only_fast_path_and_stale_ai_audio_bypass_vs_cpu_duck(self):
        # Review Focus #5:
        # 1. Clip with only CPU duck uses media.stream_copy_video_with_audio (mock asserts zero frame re-encode)
        #    and changing gain_db invalidates stacks.sources().
        # 2. Switching base take T1 -> T2 skips stale ai_audio_only (base_take="T1") while keeping CPU duck active.
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m unittest tests.python.test_m2_audio_stacks -v`
Expected: FAIL (`AttributeError: module 'h3_continuity.media' has no attribute 'apply_gain_envelope'`).

- [ ] **Step 3: Implement audio helpers in `h3_continuity/media.py` and wire `stacks.py`**

1. In `h3_continuity/media.py`:
   - `apply_gain_envelope(waveform, sample_rate, start_sample, end_sample, gain, ramp_seconds=0.020)`: clone `waveform.float().cpu()`, clamp `[s0, s1]` to `[0, S]`, set `r = min(round(ramp_seconds * sample_rate), max(0, (s1 - s0) // 2))`, apply raised-cosine fall on `[s0 : s0 + r]` (`t = (arange(r) + 0.5) / r`, `gain + (1 - gain) * 0.5 * (1 + cos(pi * t))`), exact `gain` on `[s0 + r : s1 - r]`, raised-cosine rise on `[s1 - r : s1]` (`gain + (1 - gain) * 0.5 * (1 - cos(pi * t))`); leave `< s0` and `>= s1` untouched.
   - `splice_audio_range(base_waveform, patch_waveform, sample_rate, start_sample, end_sample, crossfade_seconds=0.020, *, patch_sample_rate=None)`: clamp `crossfade_seconds` to `[0.015, 0.025]` (when `> 0`), resample `patch_waveform` via `comfy.audio.resample` when sample rates differ, match channel count and length to `base_waveform`, and crossfade inside `[s0, s1)` with width `xf = min(round(crossfade_seconds * sample_rate), max(0, (s1 - s0) // 2))` using `0.5 * (1 - cos(pi * t))` at entry and `0.5 * (1 + cos(pi * t))` at exit, leaving `< s0` and `>= s1` bit-identical.
   - `stream_copy_video_with_audio(source_video_path, output_path, audio=None)`: open `source_video_path`, write to `output_path + ".tmp.mp4"`, call `container.add_stream_from_template(src_stream, opaque=True)`, set `video_stream.codec_tag = "hvc1"` when `src_stream.codec_context.name == "hevc"` (`media.py:568-570`), copy every packet with `packet.pts is not None and packet.size > 0` rebasing only by `-origin` when `origin != 0` and preserving `duration`/`time_base`, mux optional `audio` via `_add_audio_stream` + `_mux_audio`, atomically `os.replace(tmp, output_path)`, and return `{"codec", "width", "height", "fps", "frames", "color_space"}`.
2. In `h3_continuity/stacks.py`:
   - Extend `_sound(...)` for `"mute"` (`gain=0.0`), `"duck"` (`gain=10.0 ** (gain_db / 20.0)`), and `"ai_audio_only"` (splicing `patch@<id>` waveform offset past `context_frames` via `media.splice_audio_range`) in base clip-local coordinates BEFORE `[trim_in : trim_out]` slicing, skipping stale `ai_audio_only` via `patches.is_stale_ai_patch` while keeping CPU `mute`/`duck` active.
   - In `build(...)`: when a clip has ONLY active `audio_patch` edits (zero `layers`, zero `trim_in`/`trim_out` cropping, zero `freeze`, zero active non-stale visual patches), skip frame decoding/encoding and call `media.stream_copy_video_with_audio(base_video_path, path, sound)`.
   - In `sources(...)`: include active non-stale `audio_patch` fields (`id`, `audio_mode`, `in_frame`, `out_frame`, `gain_db`, and manifest stamp for `ai_audio_only`).

- [ ] **Step 4: Run tests to verify pass**

Run: `python -m unittest tests.python.test_m2_audio_stacks tests.python.test_stacks tests.python.test_clip_edits_compositor -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add h3_continuity/media.py h3_continuity/stacks.py tests/python/test_m2_audio_stacks.py
git commit -m "feat: add CPU mute/duck envelopes, 20ms audio splice, and zero-reencode stream-copy in stacks"
```

---

### Task 3: Arm D Audio-Only Latent Builder, `H3C_Timeline` Dispatch & `H3C_ContinuityProtection` Passthrough

**Files:**
- Modify: `h3_continuity/latents.py:46-140`
- Modify: `h3_continuity/protection.py:98-108`
- Modify: `h3_continuity/nodes.py:24, 43-66`
- Modify: `h3_continuity/timeline_node.py:598-599, 825-990` *(M1 `PATCH_HANDLERS`)*
- Test: `tests/python/test_m2_arm_d_timeline.py`

**Interfaces:**
- Consumes: `patches.compute_audio_tick_window`, `latents.window`, `conditioning._core`, `H3C_Timeline.PATCH_HANDLERS`, `SegmentPlan.get`
- Produces:
  - `latents.build_audio_patch(source_video: torch.Tensor, source_audio: torch.Tensor, in_tick: int, out_tick: int) -> dict`
  - `SegmentPlan.audio_vae: object = None` (surfaced via `segment.get("audio_vae")`)
  - `H3C_Timeline._render_audio_patch(...)` registered at `PATCH_HANDLERS["audio_patch"]`
  - `protection.passthrough_reason(segment)` returning a non-None passthrough reason for Arm D

- [ ] **Step 1: Write failing tests for `build_audio_patch`, Arm D T2VA dispatch (Review Focus #2), and `H3C_ContinuityProtection` passthrough (Review Focus #3)**

Create `tests/python/test_m2_arm_d_timeline.py`:
```python
class M2ArmDTimelineTests(unittest.TestCase):
    def test_build_audio_patch_locks_all_video_and_unmasks_exact_audio_ticks(self):
        v, a = torch.randn(1, 24, 37, 4, 6), torch.randn(1, 32, 2, 207)
        out = latents.build_audio_patch(v, a, 65, 142)
        vm, am = out["noise_mask"].tensors
        self.assertEqual(float(vm.abs().max()), 0.0)
        self.assertEqual((float(am[..., :65].abs().max()), float(am[..., 142:].abs().max())), (0.0, 0.0))
        self.assertEqual((float(am[..., 65:142].min()), float(am[..., 65:142].max())), (1.0, 1.0))

    def test_continuity_protection_passes_through_on_arm_d(self):
        # Review Focus #3
        seg = nodes.SegmentPlan(None, 0, 0, 124, (4, 6), torch.zeros(1, 24, 37, 4, 6), None,
                                timeline={"patch": "p1", "patch_kind": "audio_patch", "audio_only": True})
        self.assertIn("Audio-only", protection.passthrough_reason(seg) or "")

    def test_timeline_dispatches_arm_d_t2va_sets_lazy_flags_and_rejects_cpu_mute(self):
        # 1. Continuing clip (ctx=39, rendered=119, T_a=263), patch [10, 25) -> ticks [81:107] (Review Focus #2),
        #    uses MiniMaxH3ImageToVideo (T2VA, no ref_videos), sets skip_video_decode=True,
        #    use_raw_audio_vae=(audio_vae is not None), stashes segment.audio_vae, sets base_take.
        # 2. Queuing a CPU mute/duck patch raises ValueError.
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m unittest tests.python.test_m2_arm_d_timeline -v`
Expected: FAIL (`AttributeError: module 'h3_continuity.latents' has no attribute 'build_audio_patch'`).

- [ ] **Step 3: Implement `build_audio_patch`, `protection.passthrough_reason`, `SegmentPlan.audio_vae`, and `H3C_Timeline._render_audio_patch`**

1. In `h3_continuity/latents.py`: add `build_audio_patch(source_video, source_audio, in_tick, out_tick)` validating shapes (`video.ndim == 5`, `video.shape[1] == 24`, `audio.ndim == 4`, `0 <= in_tick < out_tick <= audio.shape[-1]`), setting `video_mask = zeros` and `audio_mask[..., in_tick:out_tick] = 1.0`.
2. In `h3_continuity/protection.py:98-108`: in `passthrough_reason(segment)`, return `"Audio-only patch: video tokens are frozen."` when `record.get("audio_only") or record.get("patch_kind") == "audio_patch"`.
3. In `h3_continuity/nodes.py:24, 43-66`: add `"skip_video_decode"`, `"use_raw_audio_vae"`, `"audio_only"` to `UNSAVED`; add `audio_vae: object = None` to `SegmentPlan`.
4. In `h3_continuity/timeline_node.py`: implement `_render_audio_patch(...)` registered at `PATCH_HANDLERS["audio_patch"]`:
   - Reject `audio_mode in ("mute", "duck")` and blank prompts with clear `ValueError`s.
   - Resolve host base entry (`manifest["segments"]` or `box.source_take`), load `(src_video, src_audio)`, compute `win = patches.compute_audio_tick_window(...)`, slice via `latents.window` if `not win.is_full_clip` (zero VAE re-encode since `win.output_start_l % 17 == 0`).
   - Encode T2VA via `conditioning._core().MiniMaxH3ImageToVideo.execute(clip, vae, prompt, width, height, win.run_frames)` (zero `<Video 1>` ref video; use `MiniMaxH3ReferenceToVideo` with `ref_videos=None` only when prompt mentions `@audioN`).
   - Build Arm D latent via `latents.build_audio_patch(run_video, run_audio, win.rel_in_tick, win.rel_out_tick)`; set `carried_video = run_video`, `carried_audio = None`, `context_frames = base_entry.get("context_frames", 0)`, `audio_vae = audio_vae`, `protection_source = {"status": "skip", "reason": "Audio-only patch"}`, and `timeline` keys (`patch`, `box`, `patch_kind="audio_patch"`, `audio_mode="ai_audio_only"`, `base_take`, `in_frame`, `out_frame`, `in_tick`, `out_tick`, `rel_in_tick`, `rel_out_tick`, `output_start_l`, `skip_video_decode=True`, `use_raw_audio_vae=(audio_vae is not None)`, `audio_only=True`, `seed`).

- [ ] **Step 4: Run tests to verify pass**

Run: `python -m unittest tests.python.test_m2_arm_d_timeline tests.python.test_protection_source tests.python.test_patch_render_and_carry -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add h3_continuity/latents.py h3_continuity/protection.py h3_continuity/nodes.py h3_continuity/timeline_node.py tests/python/test_m2_arm_d_timeline.py
git commit -m "feat: add Arm D audio-only latent builder, H3C_Timeline dispatch, and protection passthrough"
```

---

### Task 4: Lazy `H3C_SaveSegment` Arm D Save — Raw `audio_vae` Decode, `VAEDecodeAudio` Fallback & Video Stream-Copy

**Files:**
- Modify: `h3_continuity/nodes.py:278-360` *(M1 `check_lazy_status` & `save_patch`)*
- Test: `tests/python/test_m2_arm_d_save.py`

**Interfaces:**
- Consumes: `SegmentPlan.get`, `SegmentPlan.audio_vae`, `H3C_SaveSegment.check_lazy_status`, `H3C_SaveSegment.save_patch`, `media.splice_audio_range`, `media.stream_copy_video_with_audio`, `timing.sample_at_frame`
- Produces:
  - `decode_raw_audio_latent(audio_vae, audio_latent: torch.Tensor) -> tuple[torch.Tensor, int]`
  - Arm D save branch in `H3C_SaveSegment.save_patch(...)` writing stream-copied `patch@<id>.mp4` + `patch@<id>.safetensors` and persisting `base_take`, `context_frames`, and `played` in `manifest["patches"]`

- [ ] **Step 1: Write failing tests for lazy input skipping, raw `audio_vae` decode, and `VAEDecodeAudio` `std*5` fallback splice (Review Focus #1)**

Create `tests/python/test_m2_arm_d_save.py`:
```python
class M2ArmDSaveTests(unittest.TestCase):
    def test_check_lazy_status_matrix_for_arm_d_and_visual_runs(self):
        raw_seg = nodes.SegmentPlan(None, 0, 0, 124, (4, 6), None, None,
                                    timeline={"skip_video_decode": True, "use_raw_audio_vae": True})
        self.assertEqual(nodes.H3C_SaveSegment.check_lazy_status(raw_seg, None, 24.0, True, 16), [])
        fb_seg = nodes.SegmentPlan(None, 0, 0, 124, (4, 6), None, None,
                                   timeline={"skip_video_decode": True, "use_raw_audio_vae": False})
        self.assertEqual(nodes.H3C_SaveSegment.check_lazy_status(fb_seg, None, 24.0, True, 16), ["audio"])
        vis_seg = nodes.SegmentPlan(None, 0, 0, 124, (4, 6), None, None, timeline={"patch": "p1"})
        self.assertEqual(set(nodes.H3C_SaveSegment.check_lazy_status(vis_seg, None, 24.0, True, 16)),
                         {"images", "audio", "guide_frames"})

    def test_arm_d_raw_audio_vae_skips_std_limiter_and_workflow_audio(self):
        # Review Focus #1 (raw audio_vae): fake AudioVAE returns [1, S, 2] with peak=4.0 inside [39, 85).
        # Assert decode_raw_audio_latent keeps peak == 4.0 (no std*5 division), H3C_SaveSegment succeeds with
        # images=None & audio=None, stream-copies base video into patch@p1.mp4, preserves continuing clip
        # context_frames & played, and records base_take == base_entry["created"] in manifest["patches"].

    def test_arm_d_fallback_splice_preserves_outside_audio_bit_identically(self):
        # Review Focus #1 (VAEDecodeAudio fallback): pass globally std*5-attenuated waveform via `audio` with
        # segment.audio_vae=None & images=None. Assert saved patch@p1.safetensors waveform outside
        # [in_sample : out_sample] is bit-identical to original base waveform (`torch.equal`), while interior
        # [in_sample+640 : out_sample-640] holds the regenerated audio with smooth 20ms cosine crossfades.
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m unittest tests.python.test_m2_arm_d_save -v`
Expected: FAIL (`AttributeError: module 'h3_continuity.nodes' has no attribute 'decode_raw_audio_latent'`).

- [ ] **Step 3: Implement `decode_raw_audio_latent` and the Arm D save branch in `h3_continuity/nodes.py`**

1. Add `decode_raw_audio_latent(audio_vae, audio_latent: torch.Tensor) -> tuple[torch.Tensor, int]`: call `audio_vae.decode(audio_latent[:1]).movedim(-1, 1)[0, :2].detach().float().cpu()` inside `torch.no_grad()` (intentionally bypassing `VAEDecodeAudio`'s `std * 5.0` limiter) and read `sr = int(getattr(audio_vae, "audio_sample_rate_output", getattr(audio_vae, "audio_sample_rate", 32000)))`.
2. Ensure `H3C_SaveSegment.check_lazy_status(...)` omits `"images"` and `"guide_frames"` whenever `segment.get("skip_video_decode")` is True, returning `[]` when `segment.get("use_raw_audio_vae")` is True and `["audio"]` (when `audio is None`) otherwise.
3. In `H3C_SaveSegment.save_patch(...)`, handle `if record.get("audio_only"):`:
   - Resolve base clip entry (`manifest["segments"]` or `takes` by `base_take`), load `(base_video, base_audio)` and `base_wave = store.load_waveform(folder, base_entry)`.
   - Splice `audio_latent[:1, ..., rel_in_tick:rel_out_tick]` into `full_audio_latent = base_audio.clone()` at `[..., in_tick:out_tick]`.
   - Decode new audio via `decode_raw_audio_latent(segment.audio_vae, audio_latent)` when `segment.audio_vae is not None`, else use `(waveform, sample_rate)` from lazy workflow `audio` (raising `ValueError` if neither is available).
   - Map clip-local `[in_frame, out_frame)` into saved-run samples (`ctx = int(base_entry.get("context_frames") or 0)`, `in_s = sample_at_frame(ctx + in_frame, sr)`, `out_s = sample_at_frame(ctx + out_frame, sr)`), align `output_start_l` if windowed, and splice into `base_wave` via `media.splice_audio_range(..., crossfade_seconds=0.020)`.
   - Slice clip-local played audio `spliced_wave[:, sample_at_frame(ctx, sr) : sample_at_frame(ctx + played, sr)]` and stream-copy original base video packets into `patch@<id>.mp4` via `media.stream_copy_video_with_audio` (zero video frame decode/encode). Copy base `_last.png` if present.
   - Persist `patch@<id>.safetensors` (`base_video`, `full_audio_latent`, `spliced_wave`), record `context_frames=ctx`, `played=store.played_frames(base_entry)`, `base_take=base_entry["created"]`, `audio_sample_rate=sr`, and stream-copied `video` metadata in `manifest["patches"]`, archive any prior take to `takes/patch@<id>_<ts>/`, and trigger `stacks.substitute` / `rebuild_full_video` unless `defer_full_video=True`.

- [ ] **Step 4: Run tests to verify pass**

Run: `python -m unittest tests.python.test_m2_arm_d_save tests.python.test_m2_arm_d_timeline tests.python.test_clip_edits_compositor -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add h3_continuity/nodes.py tests/python/test_m2_arm_d_save.py
git commit -m "feat: add lazy Arm D H3C_SaveSegment raw audio_vae decode, fallback splice, and stream-copy"
```

---

### Task 5: Keyframe-First Surgical Still Engine (`kind: "keyframe_chunk"`) & `MiniMaxH3AddGuide` Wiring

**Files:**
- Modify: `h3_continuity/shot_preview.py:6-33`
- Modify: `h3_continuity/timeline_node.py:825-990` *(M1 `PATCH_HANDLERS` & `_render_ai_chunk_patch`)*
- Test: `tests/python/test_m2_keyframe_chunk.py`

**Interfaces:**
- Consumes: `patches.compute_window`, `patches.compute_keyframe_guide_index`, `shot_preview.load_image`, `studio_pictures.path`, `conditioning._core().MiniMaxH3AddGuide`, `H3C_Timeline._render_ai_chunk_patch`, `H3C_Timeline.PATCH_HANDLERS`
- Produces:
  - `shot_preview.load_patch_guide_image(image: dict) -> torch.Tensor`
  - `H3C_Timeline._render_keyframe_chunk_patch(...)` registered at `PATCH_HANDLERS["keyframe_chunk"]`

- [ ] **Step 1: Write failing tests for `load_patch_guide_image`, `MiniMaxH3AddGuide` frame index calculation (Review Focus #4), and protection capstone suppression**

Create `tests/python/test_m2_keyframe_chunk.py`:
```python
class M2KeyframeChunkTests(unittest.TestCase):
    def test_load_patch_guide_image_supports_h3_previews_and_studio_pictures_and_blocks_traversal(self):
        # Loads {"filename": "import_123.png", "subfolder": "h3_previews", "type": "output"} via load_image,
        # loads {"filename": "retouched.png", "subfolder": "pictures", "type": "input"} via studio_pictures.path,
        # rejects "../secret.png" with ValueError.

    def test_keyframe_guide_frame_index_continuing_near_edge_and_windowed(self):
        # Review Focus #4: mock MiniMaxH3ReferenceToVideo + MiniMaxH3AddGuide and assert exact frame_idx:
        # 1. Continuing clip (ctx=39, rendered=119, total=158): [10, 40), guide_frame=22 -> frame_idx == 61 (NOT 22),
        #    and guide survives drop_guides_before in returned positive conditioning.
        # 2. Fresh near-start clamp (ctx=0, rendered=124): [0, 20), guide_frame=2 -> frame_idx == 2.
        # 3. Windowed >362f (ctx=39, rendered=498): [200, 240), guide_frame=215 -> frame_idx == (39+215)-window.output_start_l.
        # 4. Missing keyframe_image or guide_frame outside [in_frame, out_frame) raises ValueError.

    def test_keyframe_chunk_keeps_continuity_protection_active_with_capstone_suppressed(self):
        # On prefixed keyframe_chunk: protection.passthrough_reason(segment) is None and
        # segment.protection_source["capstone_suppressed"] is non-empty; on near-start fresh clip (no prefix),
        # does not crash when protection_source status is "skip".
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m unittest tests.python.test_m2_keyframe_chunk -v`
Expected: FAIL (`AttributeError: module 'h3_continuity.shot_preview' has no attribute 'load_patch_guide_image'`).

- [ ] **Step 3: Implement `load_patch_guide_image` and `H3C_Timeline._render_keyframe_chunk_patch`**

1. In `h3_continuity/shot_preview.py`: add `load_patch_guide_image(image: dict) -> torch.Tensor`: delegate `output/h3_previews` descriptors to `load_image(image)`; otherwise validate with `rules.picture_file(image)` + `studio_pictures.path(image)` (raising `ValueError` if missing or outside ComfyUI directory) and load via `nodes.LoadImage().load_image(f"{name} [{image['type']}]")[0]`.
2. In `h3_continuity/timeline_node.py`: implement `_render_keyframe_chunk_patch(...)` registered at `PATCH_HANDLERS["keyframe_chunk"]`:
   - Require `patch.get("keyframe_image")` (else `ValueError("H3 Timeline: generate or upload a guide still image before rendering this keyframe patch.")`) and `in_frame <= guide_frame < out_frame`.
   - Reuse `_render_ai_chunk_patch(...)` (Arm A `REF2VA` + `@chunk` `<Video 1>` + exact 17f pins + single-pass `<= 362f` / windowed `> 362f` latent + `base_take` + host-rooted `protection_source`).
   - Compute `frame_idx = patches.compute_keyframe_guide_index(context_frames, patch["guide_frame"], window)`, load `pixels = shot_preview.load_patch_guide_image(patch["keyframe_image"])[:1]`, and apply `conditioning._core().MiniMaxH3AddGuide.execute(positive, latent, frame_idx, vae=vae, image=pixels).args[0]` AFTER prefix/suffix `drop_guides_before` (removing any existing keyframe at `frame_idx`).
   - When `segment.protection_source` has `status == "ready"`, set `segment.protection_source["capstone_suppressed"] = "Patch keyframe guide owns the target pose."`. Record `"patch_kind": "keyframe_chunk"` and `"guide_frame": patch["guide_frame"]` in `segment.timeline`.

- [ ] **Step 4: Run tests to verify pass**

Run: `python -m unittest tests.python.test_m2_keyframe_chunk tests.python.test_patch_render_and_carry -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add h3_continuity/shot_preview.py h3_continuity/timeline_node.py tests/python/test_m2_keyframe_chunk.py
git commit -m "feat: add keyframe_chunk patch engine wiring MiniMaxH3AddGuide with Arm A"
```

---

### Task 6: Clip Frame Extraction & `Fix Still Frame` (`H3C_MiniMaxH3ImageStill`) Server Endpoints

**Files:**
- Modify: `h3_continuity/stills.py:51-73, 301-382, 738-766`
- Modify: `h3_continuity/routes.py:101-137, 583-588`
- Test: `tests/python/test_m2_fix_still_frame.py`

**Interfaces:**
- Consumes: `stills.import_image`, `stills.pin_image`, `stills.prepare`, `stills.result`, `image_recipe.prepare`, `media.read_frames`, `media.window_at_fps`, `takes.saved_takes`, `minimax_image_nodes.H3C_MiniMaxH3ImageStill`
- Produces:
  - `stills.extract_clip_frame(body: dict) -> dict` (`{ name, timeline, box, frame }` → `{ ok: True, file: { filename, subfolder: "h3_previews", type: "output" }, frame: int, width: int, height: int }`)
  - `POST /h3c/patches/extract-frame` in `h3_continuity/routes.py`
  - `stills.prepare(body)` support for `target = { "kind": "patch_frame", "patch": str, "frame": int, "source_file": dict }` pinning `source_file` as `<Picture 1>` for `H3C_MiniMaxH3ImageStill` (or connected `still_recipe` / `still_image`)

- [ ] **Step 1: Write failing tests for frame extraction (native, `source_take`, 48fps) and `patch_frame` preparation on `H3C_MiniMaxH3ImageStill` & unsized subgraphs**

Create `tests/python/test_m2_fix_still_frame.py`:
```python
class M2FixStillFrameTests(unittest.TestCase):
    def test_extract_clip_frame_reads_native_and_source_take_and_maps_48fps(self):
        # 1. 48fps clip: extracting 24fps frame k=10 reads video frame window_at_fps(10, 1, 48)[0] == 20,
        #    saves output/h3_previews/import_<sha256>.png, returns {ok: True, file, frame: 10, width, height}.
        # 2. Split right-half (box.source_take) resolves archived take from takes/.
        # 3. Out-of-bounds frame or traversal sequence name returns {ok: False, error: ...}.

    def test_stills_prepare_patch_frame_pins_extracted_frame_as_picture_1_on_minimax_still(self):
        # target = {"kind": "patch_frame", "patch": "p1", "frame": 60, "source_file": extracted_file}
        # Assert: images.image_1 (<Picture 1>) == ['h3c_still_source_0', 0]; width & height are multiples of 32
        # in [256, 8192] matching clip aspect ratio; collector is h3c_still_output (compatible with /h3c/stills/result);
        # and an auto still_image subgraph with empty size bindings does NOT fail with missing size error.

    def test_extract_frame_route_registered(self):
        self.assertTrue(hasattr(routes, "patch_extract_frame"))
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m unittest tests.python.test_m2_fix_still_frame -v`
Expected: FAIL (`AttributeError: module 'h3_continuity.stills' has no attribute 'extract_clip_frame'`).

- [ ] **Step 3: Implement `extract_clip_frame`, `patch_frame` target in `stills.py`, and route in `routes.py`**

1. In `h3_continuity/stills.py`:
   - Add `extract_clip_frame(body: dict) -> dict`: parse `parsed, folder, name = _sequence(body)`, locate `box` (`index`), validate `0 <= frame < rules.played_frames(parsed, index)`, resolve active take entry (native `manifest["segments"]` or `box.source_take` in `manifest["segments"]` / `takes.saved_takes(folder)`), read frame `media.window_at_fps(frame, 1, entry["video"].get("fps"))[0]` via `media.read_frames`, PNG-encode into bytes and call `import_image(png_bytes)`, returning `{"ok": True, "file": file, "frame": frame, "width": w, "height": h}`.
   - In `_target_frame(parsed, index, target, context)`: when `target.get("kind") == "patch_frame"`, validate `0 <= int(target["frame"]) < rules.played_frames(parsed, index)` and return `int(target["frame"])`.
   - In `_prepare_pixels(...)`: when `target.get("kind") == "patch_frame"`, pin `target["source_file"]` via `pin_image(...)` and prepend `{"slot": "patch_source", "kind": "image", "roles": ["current action state"], "title": "Original video frame", **pinned}` so `image_recipe.prepare`'s priority sort binds it to `<Picture 1>` (`images.image_1`); when `body.get("size") is None` AND `all(body["recipe"]["bindings"].get("size", {}).get(d) for d in ("width", "height"))`, default `size` to the extracted image's `(width, height)` rounded to nearest multiple of 32 clamped to `[256, 8192]`.
2. In `h3_continuity/routes.py`: add `async def patch_extract_frame(request)` calling `asyncio.to_thread(stills.extract_clip_frame, body)` and register `routes.post("/h3c/patches/extract-frame")(patch_extract_frame)` beside `/h3c/stills/import`.

- [ ] **Step 4: Run tests to verify pass**

Run: `python -m unittest tests.python.test_m2_fix_still_frame tests.python.test_minimax_image_still tests.python.test_still_workflow -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add h3_continuity/stills.py h3_continuity/routes.py tests/python/test_m2_fix_still_frame.py
git commit -m "feat: add /h3c/patches/extract-frame and patch_frame Fix Still Frame support in stills.py"
```

---

### Task 7: Frontend Model, Patch Inspector (`M2.1` + `M2.2`), `stackEl` Badges & Milestone 2 Verification Gate

**Files:**
- Modify: `web/h3c_timeline_model.mjs` *(M1 patch operations)*
- Modify: `web/h3c_patch_inspector.mjs` *(M1 `PatchInspector`)*
- Modify: `web/h3c_timeline_editor.mjs:1947-1998` *(M1 `renderStack` & `[In, Out]` quick actions)*
- Modify: `web/h3c_studio.mjs:1572-1620` *(M1 `StageTransport` / `PatchInspector` wiring)*
- Test: `tests/web/m2_audio_and_keyframe_patches.test.mjs`

**Interfaces:**
- Consumes (from M1 Tasks 8 & 10): `CLIP_EDITS_FEATURE`, `addPatch`, `updatePatch`, `togglePatchBypass`, `removePatch`, `PatchInspector` (`registerAudioMode`, `registerKindSection`), `TimelineEditor.queueBatchTarget`, `renderStack`, `h3c_stills.mjs` (`captureRecipe`, `captureStillBody`, `StillClient`), routes `/h3c/patches/extract-frame`, `/h3c/stills/prepare`, `/h3c/stills/result`, `/h3c/stills/import`
- Produces:
  - `web/h3c_timeline_model.mjs`: `isCpuAudioPatch(patch)`, `isAiPatch(patch)`, `audioTickRange(contextFrames, inFrame, outFrame)`, round-trip support for `audio_patch` (`audio_mode`, `gain_db`) and `keyframe_chunk` (`guide_frame`, `keyframe_image` + `guide_image` alias)
  - Full M2.1 & M2.2 controls in `PatchInspector`, `[In, Out]` quick-create buttons (`Audio Patch`, `Fix Still Frame`), and `stackEl` lane badges (`Mute`, `Duck -12 dB`, `AI Audio`, `Keyframe f{k}`)

- [ ] **Step 1: Write failing web tests for M2 model round-trip, `PatchInspector` M2.1/M2.2 controls, `Fix Still Frame` / upload flow, and `stackEl` stale-badge rules**

Create `tests/web/m2_audio_and_keyframe_patches.test.mjs`:
```js
import test from 'node:test';
import assert from 'node:assert/strict';
import * as model from '../../web/h3c_timeline_model.mjs';
import { PatchInspector } from '../../web/h3c_patch_inspector.mjs';

test('model round-trips audio_patch and keyframe_chunk with guide_frame + keyframe_image', () => {
  const s = model.parseState(JSON.stringify({
    version: 1, prompt: '', boxes: [{ id: 'b1', frames: 124, prompt: 'Kitchen.', seed: 1, cut: true, first: '', last: '' }],
  }));
  const audioId = model.addPatch(s, 0, { kind: 'audio_patch', in_frame: 10, out_frame: 30, audio_mode: 'duck', gain_db: -12 });
  const kfId = model.addPatch(s, 0, {
    kind: 'keyframe_chunk', in_frame: 39, out_frame: 85, guide_frame: 60,
    keyframe_image: { filename: 'import_abc.png', subfolder: 'h3_previews', type: 'output' },
  });
  const round = model.parseState(model.serialize(s));
  const pAudio = round.boxes[0].patches.find(p => p.id === audioId);
  const pKf = round.boxes[0].patches.find(p => p.id === kfId);
  assert.ok(round.requires.includes('clip-edits-1'));
  assert.equal(pAudio.gain_db, -12);
  assert.equal(model.isCpuAudioPatch(pAudio), true);
  assert.equal(model.isAiPatch(pAudio), false);
  assert.equal(pKf.guide_frame, 60);
  assert.equal(pKf.keyframe_image.filename, 'import_abc.png');
  assert.equal(model.isAiPatch(pKf), true);
  assert.deepEqual(model.audioTickRange(39, 10, 25), { inTick: 81, outTick: 107 });
});

test('PatchInspector renders CPU mute/duck (zero GPU button), Arm D audio regen, and keyframe Fix Still Frame + Upload', () => {
  // 1. audio_patch duck: gain_db slider [-60..12], hides Render GPU button & Exit Mode, never renders stale banner.
  // 2. audio_patch ai_audio_only: audio prompt, 40Hz tick readout, Takes 1..6, "Render Audio Patch", stale banner on mismatch.
  // 3. keyframe_chunk: Guide Frame f{k}, "Use Playhead", "Download Frame", "Fix Still Frame" (/h3c/patches/extract-frame
  //    -> /h3c/stills/prepare -> /h3c/stills/result), "Upload Retouched Still" (/h3c/stills/import), disables "Render Chunk"
  //    until keyframe_image is populated.
});
```

- [ ] **Step 2: Run test to verify it fails**

Run: `node --test tests/web/m2_audio_and_keyframe_patches.test.mjs`
Expected: FAIL (`isCpuAudioPatch` / `audioTickRange` / M2 inspector controls missing).

- [ ] **Step 3: Implement M2 frontend model, `PatchInspector` sections, quick-create triggers, and `stackEl` badges**

1. In `web/h3c_timeline_model.mjs`: preserve `gain_db` (clamped `[-60, 12]`, default `-12` for `'duck'`), `guide_frame` (clamped `[in_frame, out_frame - 1]`), and `keyframe_image` (accepting `guide_image` alias on parse); strip any `active_take`; export `isCpuAudioPatch(patch)`, `isAiPatch(patch)`, and `audioTickRange(contextFrames, inFrame, outFrame)`.
2. In `web/h3c_patch_inspector.mjs`:
   - Add Patch Mode switcher (`Visual (AI) | Audio Only | Keyframe Fix`) for non-`take` patches.
   - Register M2 audio modes via `registerAudioMode`: `'mute'` (`Silenced · 20ms cosine ramp · instant`, no GPU button/stale banner); `'duck'` (gain slider/input `-60..+12 dB`, step `0.5`, instant commit, no GPU button/stale banner); `'ai_audio_only'` (`t{inTick}–t{outTick}` 40 Hz readout, audio prompt + AI Assist, Takes `1..6`, Seed, **`Render Audio Patch`** button, stale CTA, Patch Takes).
   - Register `'keyframe_chunk'` via `registerKindSection`: `Guide Frame: f{k}` + **`Use Playhead`** button; thumbnail preview + Clear + **`Download Frame k`** (`/h3c/patches/extract-frame` + `/view`); still fix prompt + **`Fix Still Frame`** (`/h3c/patches/extract-frame` → `/h3c/stills/prepare` with `target: { kind: 'patch_frame', patch: patch.id, frame: k, source_file }` → `/h3c/stills/result`, disabled with hint when no still generator is connected); **`Upload Retouched Still`** file input posting `multipart/form-data` (`image`) to `/h3c/stills/import`; disable **`Render Chunk`** (`"Generate or upload a guide still first"`) while `!patch.keyframe_image`.
3. In `web/h3c_timeline_editor.mjs` & `web/h3c_studio.mjs`: add **`Audio Patch`** and **`Fix Still Frame`** quick-create triggers alongside `Edit Chunk with AI` on `[In, Out]` selection; render `Mute`, `Duck -12 dB`, `AI Audio`, and `Keyframe f{k}` badges in `renderStack` (`stackEl`), suppressing stale warnings for CPU `mute`/`duck`.
4. Run `node tools/module_versions.mjs --write`.

- [ ] **Step 4: Run full Milestone 2 verification suite**

Run:
```bash
node --test tests/web/m2_audio_and_keyframe_patches.test.mjs tests/web/patch_inspector.test.mjs tests/js/module_versions.test.mjs
node tests/run.mjs
```
Expected: ALL JS, Web, and Python tests PASS (0 failures) and `module_versions.test.mjs` confirms every `?v=` hash is up to date.

Also run live ComfyUI + GPU & Browser Milestone 2 acceptance checks (acquiring the shared GPU lock per `gpu` skill before GPU steps):
- **M2.1 CPU:** Add `Mute` and `Duck (-12 dB)` patches on a rendered clip; verify `<1s` `stack@<clip_id>.mp4` update with zero GPU queue, stream-copied video packets, smooth 20ms ramps, `Flatten & Encode Latents (GPU)` label, and persistence across base take switch `T1 → T2`.
- **M2.1 Arm D (GPU):** Render an `ai_audio_only` patch through `H3C_Timeline → [H3C_ContinuityProtection] → Sampler → VAEDecode / VAEDecodeAudio → H3C_SaveSegment` both with `H3C_Timeline.audio_vae` wired and unwired; verify `VAEDecode` is skipped, `H3C_ContinuityProtection` passes through, video packets stream-copy bit-identically, outside audio is bit-identical with zero clicks, and `T1 → T2` auto-bypasses the stale patch.
- **M2.2 Keyframe Fix (GPU):** Extract frame `k` inside `[In, Out]` on a continuing clip (`context_frames=39`), run **Fix Still Frame** via `H3C_MiniMaxH3ImageStill` (plus verify **Upload Retouched Still**), render `keyframe_chunk`, and verify `MiniMaxH3AddGuide` anchors at `(39 + k)` alongside Arm A `@chunk` `<Video 1>` with `H3C_ContinuityProtection` active.

- [ ] **Step 5: Commit**

```bash
git add web/h3c_timeline_model.mjs web/h3c_patch_inspector.mjs web/h3c_timeline_editor.mjs web/h3c_studio.mjs tests/web/m2_audio_and_keyframe_patches.test.mjs
git commit -m "feat: add M2 audio-only and keyframe-first Patch Inspector UI and stackEl badges"
```
