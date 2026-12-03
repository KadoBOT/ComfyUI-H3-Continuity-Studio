# H3 Timeline Video Editing Studio — Milestone 1 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build Milestone 1 of the non-destructive H3-Timeline Video Editing Studio on top of `013ebb5`—delivering standalone `Generate Text` multimodal chunk routing, `clip-edits-1` non-destructive trims/splits/comping/patches, Arm A visual chunk editing, unblocked insertion bridges, multi-take batching (`1..6`), and NLE transport/editing ergonomics inside the classic 3-column Studio UI.

**Architecture:** Branch directly off `013ebb5` (`feat/h3-story-rewrite-magnetic-cut`), which already carries Phase A's backend, persistence, sync, and classic 3-column Studio UI. Unify AI chunk patches and DAW-promoted takes under a dedicated non-overlapping `box.patches[]` array (`clip-edits-1`, leaving `box.layers[]` untouched), store authoritative active patch takes with `base_take` staleness in `manifest["patches"]`, run Arm A through existing ComfyUI `VAEDecode`/post-processing graphs in one pass for clips ≤362f (with lazy `H3C_SaveSegment` hooks ready for Milestone 2), and composite trimmed/split/patched clips in `stacks.py` at native codec/HDR/FPS.

**Tech Stack:** Python 3.12+, PyTorch, PyAV (`av`), NumPy, safetensors, ComfyUI V3 `comfy_api.latest.io`, aiohttp (`routes.py`), Vanilla ES Modules (`web/`, zero bundler), `unittest` (Python), `node --test` (JS).

**Spec:** `docs/superpowers/specs/2026-11-30-h3-timeline-video-editing-design.md`

## Global Constraints

- **Base branch (`B1`):** Branch directly off `013ebb5` on `feat/h3-story-rewrite-magnetic-cut`. Do NOT re-introduce Magnetic Cut UI or re-port Phase A from `03d574f`.
- **Zero FFmpeg subprocesses:** All video/audio slicing, frame reading, and compositing MUST use PyAV (`av`) + NumPy/PyTorch/safetensors only.
- **Vanilla ES Modules & cache versioning:** Zero JS bundlers or external CDN assets. After any `web/` edit, run `node tools/module_versions.mjs --write` and verify `node --test tests/js/module_versions.test.mjs`.
- **Feature flag:** Emit `CLIP_EDITS_FEATURE = "clip-edits-1"` in `timeline.requires[]` whenever any box has `trim_in > 0`, `trim_out != null`, `source_take != null`, `freeze != null`, or `patches?.length > 0`, or when `timeline.markers?.length > 0`.
- **Do NOT overload `box.layers[]` (`video-layers-1`):** Leave `h3_continuity/layers.py` whitelist and existing `test_layers.py` / `test_video_layers_acceptance.py` 100% untouched.
- **Drop-in ComfyUI workflow compatibility:** No new required router node between Sampler and `VAEDecode`/`VAEDecodeAudio`/`H3C_SaveSegment`.
- **ComfyUI lazy socket rules:** `H3C_Timeline.text_generator` stays `force_input=True, raw_link=True, lazy=True` and omitted from `check_lazy_status()`. `H3C_SaveSegment.images`, `audio`, and `guide_frames` become lazy (`check_lazy_status()`).
- **MiniMax H3 engine physics:** Never use fractional `denoise_mask < 1.0` (Arm B2 suppresses edits). Keep `replacement.UNAVAILABLE = True` (`h3_continuity/replacement.py:16-17`). Enable `H3C_ContinuityProtection` on chunk patches (`protection.py:98-107`).
- **No silent destruction or auto-GPU:** Never auto-discard downstream rendered clips or auto-flip `i+1` to `cut: true` on trim/split/patch; emit reversible soft `seam_warnings`. AI Assist NEVER auto-queues GPU.
- **Managed Project API boundary:** `/h3c/api/v1/projects` (`h3_continuity/timeline_api/`) stays separate and untouched.
- **Test runners (`tests/run.mjs`):** JS via `node --test <file>`; Python via `$H3_PYTHON -m unittest <module> -v` (with `COMFY_ROOT` set as in `tests/run.mjs`); full suite via `node tests/run.mjs`.

## Review Focus

1. **Continuing-clip frame-0 chunk edit (`context_frames > 0`):** Selecting `[0, 29)` on a continuing clip (`context_frames=39`) maps into saved-run coordinates `L = 39 + f`, yielding `prefix_start_L = 0, edit_start_L = 39` (100% zero-VAE-reencode prefix pin) instead of falsely dropping the prefix pin because `in_frame < 5`. *(Pinned in Task 3)*
2. **Base-take switch silently hidden by single-pass `patch@<id>.mp4`:** Changing a clip's active base take `T1 → T2` must flag AI patches whose `manifest["patches"]` `base_take != T2` as stale and auto-bypass them in `stacks.py` and UI so `T1`'s outside pixels never hide `T2`, while keeping promoted `kind="take"` comp lanes active. *(Pinned in Task 4)*
3. **Straddling patch across Razor Split (`S`) + take pruning/checkpoint restore:** Splitting clip `A` at `f` inside an active rendered patch `[in < f < out)`, re-rendering `A`, running `takes.delete()` / `Prune unusable`, and restoring a checkpoint must preserve both halves via `source_take` in `project_store.referenced_takes()` without stem collisions. *(Pinned in Task 4 & Task 8)*
4. **Qwen3-VL / Gemma 4 31B silent multimodal drop:** Wiring `qwen3vl_8b` or `gemma4_31b` to `TextGenerateV2` in `Auto` mode must fall back to sampled keyframe PNGs in `images.image1..K` (never wiring `videos.video1` to Qwen3-VL or `audios.audio1` to Gemma 4 31B where ComfyUI silently drops them via `**kwargs`). *(Pinned in Task 2)*
5. **`@video1` collision in `video_slices` workflows:** When external `H3C_Timeline.videos.video1` is wired, `@chunk` maps to `<Video 1>` and external `@video1` shifts to `<Video 2>` (max 2 external ref videos alongside `@chunk`); `@video1` acts as a silent alias for `@chunk` ONLY when zero external `H3C_Timeline.videos` are wired. *(Pinned in Task 5)*

---

## File Structure

### New Files
- `h3_continuity/chunk_media_nodes.py`: `H3C_ChunkMediaSource` ComfyUI node slicing `[start_frame, end_frame)` from a sequence video/waveform into `(IMAGE [T,H,W,3], AUDIO)`.
- `h3_continuity/patches.py`: `PatchWindow`, `FlattenEligibility`, `parse_patches`, `compute_window` (saved-run 17f zero-VAE math), `validate_non_overlapping`, `is_stale_ai_patch`, `check_flatten_eligibility`.
- `h3_continuity/flatten.py`: Two-tier Flatten Comp to Take — `flatten_instant_cpu()` (lossless latent stitch) and `build_gpu_flatten_plan()` (VAE + AudioVAE ComfyUI queue payload).
- `examples/h3c_timeline_generate_text_editing.json`: Ready-to-run standalone workflow wiring `CLIPLoader → TextGenerateV2 → H3C_Timeline.text_generator` with zero `H3C_Story` node.
- `web/h3c_transport.mjs`: Compact Stage NLE transport & edit toolbar (`J/K/L` shuttle, `±1f`, `In`/`Out`, `Loop`, `Split`, `Branch`, `Freeze`, `Edit Chunk with AI`).
- `web/h3c_patch_inspector.mjs`: Contextual `PatchInspector` mounted via `Studio.inspect({ kind: 'patch', boxId, patchId })` (Direct Prompt w/ `@chunk` chip, multi-turn AI Assist chat, Exit/Audio/Loosen/Fade/Takes/Seed controls, `👁 Bypass` A/B, stale re-render CTA, embedded Patch `TakesPanel`).
- Tests: `tests/python/test_chunk_media_routing.py`, `tests/python/test_patches.py`, `tests/python/test_clip_edits_compositor.py`, `tests/python/test_patch_render_and_carry.py`, `tests/python/test_chunk_ai_routes.py`, `tests/python/test_bridges_and_batching.py`, `tests/js/clip_edits_model.test.mjs`, `tests/js/playhead_and_shortcuts.test.mjs`, `tests/web/patch_inspector.test.mjs`.

### Modified Files (All Line Ranges Verified on `013ebb5`)
- `h3_continuity/extension.py:18-23`: Register `H3C_ChunkMediaSource`.
- `h3_continuity/story_backend.py:392-503`: Upstream `CLIPLoader` model-family detection + `Auto | Video+Audio | Video | Keyframes` routing in `build_comfy_prompt()` and `generate_text()`.
- `h3_continuity/story_writer.py`: Add `draft_chunk_edit()` and `draft_bridge_prompt()` returning structured JSON with lenient prose fallback.
- `h3_continuity/routes.py:34-43, 574-615`: Register `/h3c/story/chunk-edit`, `/h3c/story/bridge-draft`, and `/h3c/timeline/flatten`.
- `h3_continuity/timeline.py:35-100, 544-547, 1008-1033, 1095-1190, 1326-1405`: Add `CLIP_EDITS_FEATURE`, parallel box-edit fields + `markers`, `visible_frames()`, `@chunk` slot shifting, remove raw `box.start` from `layout_key()` unless locked cues shift, allow `Continue` after trimmed/patched clips, allow bridges next to trimmed/patched/layered clips.
- `h3_continuity/stacks.py:102-262`: `has_clip_edits()`, `source_take` & `freeze` resolution, stale AI patch skip, single-pass fast path, native YUV patch fades, generalized `_sound()` (`keep_original | regenerate`, extensible for M2), `[trim_in : trim_out]` slicing.
- `h3_continuity/nodes.py:24, 44-68, 278-370, 511-560, 700-756`: Add `SegmentPlan.get()`, lazy `H3C_SaveSegment.check_lazy_status()`, `save_patch()` (with `base_take` & `defer_full_video`), `UNSAVED` transient keys, trimmed `ordered_parts`/`audio_parts`.
- `h3_continuity/track_output.py:21-67, 150-220`: Thread `trim_in` and `visible_frames` into `edit_list()` and stack substitution.
- `h3_continuity/takes.py:82-93, 528-560`: Recognize `("patch", id)` in `_target()` and protect `referenced_takes()` in `delete()`.
- `h3_continuity/project_store.py:125-160, 708-741`: Snapshot/restore `manifest["patches"]` in `_manifest_entries()`/`_key_kind()` and protect `box.source_take`, `box.freeze.source_take`, and `patch.source_take` in `referenced_takes()`.
- `h3_continuity/protection.py:98-120`: Allow `patch` runs in `passthrough_reason()` with clip-rooted `protection_source`.
- `h3_continuity/conditioning.py`: Inject `@chunk` `<Video 1>` latent/pixel slice alongside shifted external `@video1..2` → `<Video 2..3>`.
- `h3_continuity/timeline_node.py:582-966, 1085-1120`: Dispatch `render_patch` by `patch["kind"]`, Arm A full-clip ≤362f / windowed >362f latent build, tail-continuation carry from `trim_out` & tail-patched footage, soft `seam_warnings` in `_status()`, and upgraded `bridge()` edge extraction.
- `h3_continuity/bridges.py:44-55, 135-185`: Remove `dropped_frames` block on insertion bridges, allow `kept` clips in `states()`, track `before_edge_digest`/`after_edge_digest`.
- `tests/python/test_tracks.py:59-61` & `tests/python/test_track_generation.py:27-30`: Update `layout_key()` assertions for B3.
- `web/h3c_timeline_model.mjs:322-375, 447-460`: Add `CLIP_EDITS_FEATURE`, `visibleFrames`, trim/slip/slide/split/branch/freeze/patch/marker/range helpers, unblocked bridge checks.
- `web/h3c_tracks.mjs` & `web/h3c_partial_video.mjs`: Use `visibleFrames` for clip spans and `videoClock`.
- `web/h3c_story_client.mjs`: Add `chunkEdit()` and `draftBridge()` client helpers.
- `web/h3c_timeline.js:328, 1979-2060`: Extend `queue` & `postRun` for `patch`, `seedOverride`, `defer_full_video`.
- `web/h3c_timeline_editor.mjs:510, 1354-1435, 1702, 1902-1993, 2918`: Fix `feedbackEl`, `Play join`, unified playhead, multi-take batching (`1..6` unique seeds, run-0-only receipt, `defer_full_video`), trim/split/range/marker/multi-select UI, upgraded `stackEl` Comp/Patch Lanes + Flatten button.
- `web/h3c_track_editor.mjs:66-71, 221-247`: Unified playhead alignment, `--h3ct-track-head` parity, patch/layer stripes, trim handles, multi-select, `[In, Out]` bracket.
- `web/h3c_audio_lanes.mjs:367, 499`: Fix `--h3ct-track-head` width/drag measurement & playhead alignment.
- `web/h3c_studio.mjs:23, 1572-1620, 2049-2130, 2304-2335`: Mount `StageTransport` + `PatchInspector` (`kind: 'patch'`), guarded NLE keyboard shortcuts, `visibleFrames`/`trim_in` playhead sync.
- `web/h3c_takes.mjs`: Add `"Add to Comp"` button on saved takes and support `("patch", id)` take lists.
- `web/h3c_bridges.mjs`: Add `"AI Draft Bridge"` button and edge-stale badge.

---

### Task 1: Close Remaining `013ebb5` Studio Gaps (`feedbackEl`, `Play join`, Unified Playhead & Track-Head Alignment)

**Files:**
- Modify: `web/h3c_timeline_editor.mjs:1702, 1902-1915, 2918`
- Modify: `web/h3c_track_editor.mjs:66-72`
- Modify: `web/h3c_audio_lanes.mjs:367, 499`
- Test: `tests/js/playhead_and_shortcuts.test.mjs`

**Interfaces:**
- Consumes: `013ebb5` `TimelineEditor`, `TrackEditor`, `AudioLanes`, `host.hasTextGenerator()`
- Produces: Single unified playhead positioning helper `placePlayhead(span)` aligned to `--h3ct-track-head` (`68px` desktop / `96px` touch in `tracks` mode, `0px` legacy), Studio-visible `Play join`, and standalone `feedbackEl` gated by `host.hasTextGenerator?.()`

- [ ] **Step 1: Write failing tests for the 4 `013ebb5` UI gaps**

Create `tests/js/playhead_and_shortcuts.test.mjs`:
```js
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

test('013ebb5 gaps: feedbackEl uses hasTextGenerator, Play join supports .h3cx-studio, playhead is not trapped in hidden trackEl', () => {
  const editorSrc = readFileSync('web/h3c_timeline_editor.mjs', 'utf8');
  assert.doesNotMatch(editorSrc, /feedbackEl\.hidden\s*=\s*!this\.host\.story\?\.\(\)/);
  assert.match(editorSrc, /hasTextGenerator/);
  assert.match(editorSrc, /closest\?\.\(['"]\.h3cx-studio,\s*\.h3cs['"]\)/);
  assert.doesNotMatch(editorSrc, /replaceChanged\(this\.trackEl,\s*\[\.\.\.nodes,\s*this\.playheads\[1\]\]/);
});

test('013ebb5 gaps: AudioLanes measures track-head-adjusted lane width in independent tracks mode', () => {
  const audioSrc = readFileSync('web/h3c_audio_lanes.mjs', 'utf8');
  assert.match(audioSrc, /laneTrackWidth|h3ct-track-head/);
});
```

- [ ] **Step 2: Run test to verify it fails**

Run: `node --test tests/js/playhead_and_shortcuts.test.mjs`
Expected: FAIL on all assertions against `013ebb5`.

- [ ] **Step 3: Implement the 4 gap fixes**

1. In `web/h3c_timeline_editor.mjs:1702`, gate `this.feedbackEl.hidden` on `!(this.host.hasTextGenerator?.() || this.host.story?.()) || !this.state.boxes.some(box => box.prompt.trim())`.
2. In `web/h3c_timeline_editor.mjs:2918`, change `this.clipActions.closest?.('.h3cs')` to `this.clipActions.closest?.('.h3cx-studio, .h3cs')`.
3. In `web/h3c_timeline_editor.mjs` (`this.playheads`, `render()`, `placePlayhead(span)`), replace `playheads[1]` inside `trackEl` and `playheads[2]` inside `.h3ct-audio-lanes` with one unified `.h3ct-playhead-overlay` attached to `this.laneEl` (with `left: calc(var(--h3ct-playhead-offset, 0px) + <pct> * (100% - var(--h3ct-playhead-offset, 0px)))` spanning Ruler + `trackEditor`/`trackEl` + `stackEl` + `audioLanes`, where `--h3ct-playhead-offset` equals `var(--h3ct-track-head)` when `.h3ct-independent` is active and `0px` otherwise). Apply `margin-left: var(--h3ct-track-head)` to `stackEl` in `.h3ct-independent` inside `web/h3c_track_editor.mjs:67`.
4. In `web/h3c_audio_lanes.mjs:367, 499`, add `laneTrackWidth()` subtracting the active `--h3ct-track-head` offset (measured from `.h3ct-audio-lane` or computed style) when `.h3ct-independent` is active so audio scrubbing/trimming aligns 1:1 with the ruler and tracks.
5. Run `node tools/module_versions.mjs --write`.

- [ ] **Step 4: Run tests to verify pass**

Run: `node --test tests/js/playhead_and_shortcuts.test.mjs tests/js/module_versions.test.mjs tests/js/regression_ui.test.mjs`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add web/h3c_timeline_editor.mjs web/h3c_track_editor.mjs web/h3c_audio_lanes.mjs tests/js/playhead_and_shortcuts.test.mjs
git commit -m "fix: close 013ebb5 studio feedbackEl, Play join, and tracks playhead gaps"
```

---

### Task 2: `H3C_ChunkMediaSource`, Model-Family Routing in `story_backend.py` & Standalone Example Workflow

**Files:**
- Create: `h3_continuity/chunk_media_nodes.py`
- Create: `examples/h3c_timeline_generate_text_editing.json`
- Modify: `h3_continuity/extension.py:18-23`
- Modify: `h3_continuity/story_backend.py:392-503`
- Test: `tests/python/test_chunk_media_routing.py`

**Interfaces:**
- Consumes: `h3_continuity/media.py` (`read_frames`), `h3_continuity/store.py` (`sequence_dir`, `load_waveform`), `h3_continuity/story_inputs.py` (`_needed`)
- Produces:
  - `H3C_ChunkMediaSource` ComfyUI node (`sequence, video_file, start_frame, end_frame, audio_file="", fps=24` → `(IMAGE [T,H,W,3] float32, AUDIO {"waveform": [1,C,L], "sample_rate": int})`)
  - `story_backend.detect_clip_family(snapshot, node_id) -> dict` (`{"family": "qwen35" | "gemma4" | "gemma4_31b" | "qwen3vl" | "unknown", "clip_name": str, "auto_mode": "video" | "video_audio" | "keyframes"}`)
  - `story_backend.resolve_chunk_media_mode(snapshot, timeline_id, requested_mode="auto") -> dict` (`{"mode": "video" | "video_audio" | "keyframes", "reason": str, "clip_name": str}`)
  - `story_backend.build_comfy_prompt(..., chunk_media=None, chunk_media_mode="auto")` wiring `H3C_ChunkMediaSource` → `videos.video1` / `audios.audio1` (or legacy `TextGenerate` `video`/`audio`) or sampled keyframe PNGs → `images.image1..K`

- [ ] **Step 1: Write failing tests for model-family detection, Review Focus #4, `H3C_ChunkMediaSource`, and example workflow**

Create `tests/python/test_chunk_media_routing.py` covering:
```python
class ChunkMediaRoutingTests(unittest.TestCase):
    def test_detect_clip_family_and_auto_routes(self):
        # Qwen 3.5 / 3.8 -> video (no audio)
        self.assertEqual(resolve_mode("qwen3.5_9b_int8_convrot.safetensors", "auto")["mode"], "video")
        self.assertEqual(resolve_mode("qwen3.8_27b_minimax_h3_image_pe_w4a8_gptq.safetensors", "auto")["mode"], "video")
        # Gemma 4 non-31B -> video_audio
        self.assertEqual(resolve_mode("gemma4_12b_it.safetensors", "auto")["mode"], "video_audio")
        # Review Focus #4: Qwen3-VL and Gemma 4 31B NEVER get raw videos/audios in Auto
        self.assertEqual(resolve_mode("qwen3vl_8b_bf16.safetensors", "auto")["mode"], "keyframes")
        self.assertEqual(resolve_mode("gemma-4-31b-it.safetensors", "auto")["mode"], "keyframes")
        self.assertEqual(resolve_mode("unknown_clip.safetensors", "auto")["mode"], "keyframes")
        # Manual override wins
        self.assertEqual(resolve_mode("qwen3vl_8b_bf16.safetensors", "video_audio")["mode"], "video_audio")

    def test_build_comfy_prompt_wires_chunk_media_by_route(self):
        # Video route injects H3C_ChunkMediaSource -> videos.video1 only
        # Video+Audio route wires both videos.video1 and audios.audio1
        # Keyframes route wires sampled PNGs via H3C_StillImageSource -> images.image1..K and sets NO videos/audios keys
        ...

    def test_chunk_media_source_rejects_path_traversal_and_slices_exact_frames(self):
        ...

    def test_standalone_example_workflow_has_generate_text_and_zero_h3c_story(self):
        wf = json.loads(Path("examples/h3c_timeline_generate_text_editing.json").read_text("utf-8"))
        types = [n["type"] for n in wf["nodes"]]
        self.assertIn("TextGenerateV2", types)
        self.assertIn("H3C_Timeline", types)
        self.assertNotIn("H3C_Story", types)
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m unittest tests.python.test_chunk_media_routing -v`
Expected: FAIL (`ModuleNotFoundError: h3_continuity.chunk_media_nodes` / missing `resolve_chunk_media_mode`).

- [ ] **Step 3: Implement `H3C_ChunkMediaSource`, `story_backend.py` routing, and standalone example workflow**

1. Create `h3_continuity/chunk_media_nodes.py` defining `H3C_ChunkMediaSource(io.ComfyNode)`: validate `sequence` via `store.validate_name()`, reject `..` / absolute paths on `video_file` & `audio_file`, decode `[start_frame, end_frame)` via `media.read_frames()` into float32 `[T, H, W, 3]` in `[0, 1]`, slice aligned audio `[start_frame/24, end_frame/24)` from `.safetensors` waveform (or silent stereo fallback `[1, 2, samples]` @ 32000Hz), return `io.NodeOutput(images_tensor, audio_dict)`. Register in `h3_continuity/extension.py`.
2. In `h3_continuity/story_backend.py`: add `detect_clip_family(snapshot, node_id)` walking upstream links from `clip` input to `CLIPLoader`/`DualCLIPLoader` (`clip_name`/`clip_name1`/`clip_name2`), `resolve_chunk_media_mode(snapshot, timeline_id, requested_mode="auto")`, and extend `build_comfy_prompt(..., chunk_media=None, chunk_media_mode="auto")` to wire `H3C_ChunkMediaSource` into `videos.video1` (`video`), `videos.video1` + `audios.audio1` (`video_audio`, clamping audio to 30s max for Gemma 4's 750-token cap), or sampled keyframes via `H3C_StillImageSource` into `images.image1..K` (`keyframes`, always including boundary frames `start_frame` and `end_frame - 1`). Mirror singular `video`/`audio` for legacy `TextGenerate`. Persist `chunk_media_mode` (`"auto"|"video_audio"|"video"|"keyframes"`) in `story_settings`.
3. Create `examples/h3c_timeline_generate_text_editing.json` based on `examples/h3_story_studio.json` removing `H3C_Story` and wiring `CLIPLoader` (generative CLIP) → `TextGenerateV2` → `H3C_Timeline.text_generator` + a Note explaining MiniMax H3's layer-50 CLIP limitation.

- [ ] **Step 4: Run tests to verify pass**

Run: `python -m unittest tests.python.test_chunk_media_routing tests.python.test_story_backend -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add h3_continuity/chunk_media_nodes.py h3_continuity/extension.py h3_continuity/story_backend.py examples/h3c_timeline_generate_text_editing.json tests/python/test_chunk_media_routing.py
git commit -m "feat: add H3C_ChunkMediaSource, model-family routing, and standalone Generate Text example"
```

---

### Task 3: `clip-edits-1` Data Model, Exact 17f Window Math (`patches.py`), `visible_frames`, & `layout_key()` Update (B3)

**Files:**
- Create: `h3_continuity/patches.py`
- Modify: `h3_continuity/timeline.py:35-100, 544-547, 1008-1033, 1326-1405`
- Modify: `tests/python/test_tracks.py:59-61`
- Modify: `tests/python/test_track_generation.py:27-30`
- Test: `tests/python/test_patches.py`

**Interfaces:**
- Consumes: `h3_continuity/timing.py` (`GRID_STEP=17`, `GRID_BASE=5`, `MAX_FRAMES=362`)
- Produces (**shared with Plan 2**):
  - `h3_continuity/patches.py`:
    - `PatchWindow` dataclass (`prefix_start_l, edit_start_l, edit_end_l, suffix_end_l, total_l, context_frames, output_start_l, output_end_l, ref_start_l, ref_frames, snapped_start, snapped_end, has_prefix_pin, has_suffix_pin, is_full_clip`)
    - `FlattenEligibility` dataclass (`mode: "instant" | "gpu"`, `reason: str`, `needs_audio_vae: bool`)
    - `parse_patches(raw_box: dict) -> list[dict]` (drops any unknown `active_take`, normalizes `"preserve_source"` → `"keep_original"`, validates bounds)
    - `compute_window(rendered_frames: int, context_frames: int, in_frame: int, out_frame: int, exit_mode: str, max_frames: int = 362, carry_budget: int = 39) -> PatchWindow`
    - `validate_non_overlapping(patches: list[dict]) -> None` (raises `ValueError` on overlapping active `!bypass` patches; allows overlapping bypassed patches)
    - `is_stale_ai_patch(patch: dict, manifest_entry: dict | None, active_base_created: str | None) -> bool`
    - `check_flatten_eligibility(timeline, box_index: int, folder: str, manifest: dict) -> FlattenEligibility`
  - `h3_continuity/timeline.py`:
    - `CLIP_EDITS_FEATURE = "clip-edits-1"` added to `REQUIRES`
    - `Timeline` parallel fields: `trim_in`, `trim_out`, `source_take`, `source_box`, `freeze`, `patches`, `markers`
    - `visible_frames(timeline, index) -> int`
    - `layout_key(timeline, index, context=39)` excludes raw `box.start`, `trim_in`/`trim_out`, `source_take`, `patches`, and `markers` unless timeline-locked `audio_clips`, `timed_text`, or `video_slices` shift relative to the clip

- [ ] **Step 1: Write failing tests for 17f window math (incl. Review Focus #1), `clip-edits-1` parsing, `visible_frames`, and B3 `layout_key()`**

Create `tests/python/test_patches.py`:
```python
class PatchesAndWindowTests(unittest.TestCase):
    def test_fresh_clip_interior_exact_zero_vae_reencode(self):
        # 124f fresh clip (context=0), mark [42, 82) -> snaps to edit [39, 85), prefix [0, 39), suffix [85, 124)
        w = patches.compute_window(124, 0, 42, 82, "keep_ending", max_frames=362, carry_budget=39)
        self.assertEqual((w.prefix_start_l, w.edit_start_l, w.edit_end_l, w.suffix_end_l), (0, 39, 85, 124))
        self.assertEqual(w.prefix_start_l % 17, 0)
        self.assertEqual(w.edit_end_l % 17, 0)
        self.assertTrue(w.is_full_clip)
        self.assertEqual((w.output_start_l, w.output_end_l), (0, 124))
        self.assertEqual((w.ref_frames - 5) % 17, 0)

    def test_review_focus_1_continuing_clip_frame_zero_keeps_zero_vae_prefix(self):
        # Continuing clip: 119f generated + 39f carried = 158f saved run; mark clip-local [0, 20)
        w = patches.compute_window(119, 39, 0, 20, "keep_ending", max_frames=362, carry_budget=39)
        self.assertTrue(w.has_prefix_pin)
        self.assertEqual((w.prefix_start_l, w.edit_start_l, w.edit_end_l), (0, 39, 68))
        self.assertEqual(w.edit_end_l % 17, 0)
        self.assertEqual((w.snapped_start, w.snapped_end), (0, 29))

    def test_fresh_clip_near_start_drops_prefix_and_aligns_suffix_mod_17(self):
        w = patches.compute_window(124, 0, 0, 20, "keep_ending", max_frames=362, carry_budget=39)
        self.assertFalse(w.has_prefix_pin)
        self.assertEqual((w.edit_start_l, w.edit_end_l), (0, 34))
        self.assertEqual(w.edit_end_l % 17, 0)
        self.assertEqual((w.suffix_end_l - w.prefix_start_l - 5) % 17, 0)

    def test_continue_to_end_and_windowed_over_362f(self):
        w = patches.compute_window(124, 0, 42, 82, "continue_to_end")
        self.assertFalse(w.has_suffix_pin)
        self.assertEqual(w.edit_end_l, 124)
        w_long = patches.compute_window(498, 0, 200, 240, "keep_ending", max_frames=362, carry_budget=39)
        self.assertFalse(w_long.is_full_clip)
        self.assertLessEqual(w_long.output_end_l - w_long.output_start_l, 362)

    def test_non_overlapping_invariant_and_stale_ai_patch(self):
        patches.validate_non_overlapping([
            {"id": "p1", "in_frame": 10, "out_frame": 40, "bypass": False},
            {"id": "p2", "in_frame": 20, "out_frame": 50, "bypass": True},
        ])
        with self.assertRaises(ValueError):
            patches.validate_non_overlapping([
                {"id": "p1", "in_frame": 10, "out_frame": 40, "bypass": False},
                {"id": "p2", "in_frame": 39, "out_frame": 60, "bypass": False},
            ])
        self.assertTrue(patches.is_stale_ai_patch({"kind": "ai_chunk"}, {"base_take": "T1"}, "T2"))
        self.assertFalse(patches.is_stale_ai_patch({"kind": "take"}, None, "T2"))
        self.assertFalse(patches.is_stale_ai_patch({"kind": "audio_patch", "audio_mode": "mute"}, None, "T2"))

    def test_layout_key_ignores_trims_patches_and_raw_track_start_unless_locked_cues_shift(self):
        ...
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m unittest tests.python.test_patches -v`
Expected: FAIL (`ModuleNotFoundError: h3_continuity.patches`).

- [ ] **Step 3: Implement `h3_continuity/patches.py` and `h3_continuity/timeline.py` updates**

1. Create `h3_continuity/patches.py` implementing exact saved-run 17f math in `compute_window(...)` (where `rendered_frames` is the saved latent's generated frame count so `total_l = context_frames + rendered_frames` is always `17T + 5`, even on `exact=True` clips):
   ```python
   total_l = context_frames + rendered_frames
   in_l, out_l = context_frames + in_frame, context_frames + out_frame
   carry = max(5, ((carry_budget - 5) // 17) * 17 + 5)
   if in_l < 5:
       prefix_start_l = edit_start_l = 0
       has_prefix = False
   else:
       edit_start_l = ((in_l - 5) // 17) * 17 + 5
       c_len = min(carry, edit_start_l)
       prefix_start_l = edit_start_l - c_len  # guaranteed 0 mod 17
       has_prefix = True
   if exit_mode == "continue_to_end" or (total_l - out_l) < 5:
       edit_end_l = suffix_end_l = total_l
       has_suffix = False
   else:
       edit_end_l = max(edit_start_l + (12 if has_prefix else 17), ((out_l + 16) // 17) * 17)
       if total_l - edit_end_l < 5:
           edit_end_l = suffix_end_l = total_l
           has_suffix = False
       else:
           e_len = min(carry, ((total_l - edit_end_l - 5) // 17) * 17 + 5)
           suffix_end_l = edit_end_l + e_len
           has_suffix = True
   is_full_clip = total_l <= max_frames
   output_start_l, output_end_l = (0, total_l) if is_full_clip else (prefix_start_l, suffix_end_l)
   ```
   Compute `<Video 1>` ref window `[ref_start_l, ref_start_l + ref_frames)` snapped to `17k + 5` covering `[edit_start_l, edit_end_l)` within `[0, total_l]` (preferring `ref_start_l % 17 == 0`). Implement `parse_patches`, `validate_non_overlapping`, `is_stale_ai_patch` (True iff `kind in ("ai_chunk", "keyframe_chunk")` or `audio_mode == "ai_audio_only"`, AND `manifest_entry` exists with `base_take != active_base_created`), and `check_flatten_eligibility` (`"instant"` iff zero legacy `layers`, zero `freeze`, all active spans on-grid `start_l % 17 == 0`, `fade_in == fade_out == 0`, and no audio gain/mix changes; else `"gpu"`).
2. In `h3_continuity/timeline.py`:
   - Add `CLIP_EDITS_FEATURE = "clip-edits-1"` to `REQUIRES`.
   - Parse optional per-box `trim_in`, `trim_out`, `source_take`, `source_box`, `freeze`, `patches` (via `patches.parse_patches` + `validate_non_overlapping`), and top-level `markers` onto `Timeline` (excluded from `Box` dataclass fields hashed by `layout_key`).
   - Add `visible_frames(timeline, index)`.
   - In `layout_key()` (`:1333-1337`), **remove** raw `value["start"] = box_start(timeline, index)`; keep `audio_clips`/`audio_windows`, `timed_text`, and add `video_slices` start offset ONLY when those timeline-locked cues are active on box `index`.
   - In `parse()` / `_drop_conflict()`: allow `Continue` (`cut: false`) after clips with `trim_out` or `patches[]` (B2).
3. Update `tests/python/test_tracks.py:59-61` and `tests/python/test_track_generation.py:27-30` to assert moving a clip with no locked audio/text/video_slices keeps `layout_key` unchanged, while moving a clip overlapping a locked `audio_clip` invalidates `layout_key`.

- [ ] **Step 4: Run tests to verify pass**

Run: `python -m unittest tests.python.test_patches tests.python.test_tracks tests.python.test_track_generation tests.python.test_layers -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add h3_continuity/patches.py h3_continuity/timeline.py tests/python/test_patches.py tests/python/test_tracks.py tests/python/test_track_generation.py
git commit -m "feat: add clip-edits-1 schema, 17f zero-VAE patch math, visible_frames, and B3 layout_key"
```

---

### Task 4: Whole-Clip Compositor (`stacks.py`), Lazy `H3C_SaveSegment` + `save_patch()`, Two-Tier Flatten & Checkpoint/GC Safety

**Files:**
- Create: `h3_continuity/flatten.py`
- Modify: `h3_continuity/stacks.py:102-262`
- Modify: `h3_continuity/nodes.py:24, 44-68, 278-370, 511-560, 700-756`
- Modify: `h3_continuity/track_output.py:21-67, 150-220`
- Modify: `h3_continuity/takes.py:82-93, 528-560`
- Modify: `h3_continuity/project_store.py:125-160, 708-741`
- Modify: `h3_continuity/routes.py:574-615`
- Test: `tests/python/test_clip_edits_compositor.py`

**Interfaces:**
- Consumes: `patches.is_stale_ai_patch`, `patches.check_flatten_eligibility`, `timeline.visible_frames`
- Produces (**shared with Plan 2**):
  - `h3_continuity/stacks.py`:
    - `has_clip_edits(timeline, index: int) -> bool`
    - `substitute(folder, timeline, manifest, count, crf=16, partial=False, make=True)` (backward-compatible signature) + `ensure_clip_stack(folder, timeline, manifest, index, crf=16)`
    - `_sound(folder, clip_id, switch, entries, played, *, patch_spans=None, trim=(0, None))` dispatching `audio_mode` (`"keep_original" | "regenerate"`, normalizing `"preserve_source"` → `"keep_original"`, extensible dispatch table for Plan 2's `"mute" | "duck" | "ai_audio_only"` + `gain_db`)
  - `h3_continuity/nodes.py`:
    - `SegmentPlan.get(self, key: str, default=None)` reading optional patch flags (`skip_video_decode`, `use_raw_audio_vae`, `audio_vae`, `patch_meta`)
    - `H3C_SaveSegment.check_lazy_status(cls, segment, latent, fps, write_full_video, crf, images=None, audio=None, description="", color_space="sRGB", codec="H.264", guide_frames=None)` returning only needed lazy inputs (omitting `images`/`guide_frames` when `segment.get("skip_video_decode")`, omitting `audio` when `segment.get("use_raw_audio_vae")`)
    - `H3C_SaveSegment.save_patch(cls, folder, manifest, segment, latent, images, audio, fps, crf=16, description="", color_space="sRGB", codec="H.264", notes=None)` saving `patch@<id>.mp4` + `.safetensors`, archiving previous take, recording `base_take` in `manifest["patches"]`, respecting `defer_full_video`
  - `h3_continuity/flatten.py`: `flatten_instant_cpu(folder, timeline, manifest, index)` & `build_gpu_flatten_plan(folder, timeline, manifest, index)` + `POST /h3c/timeline/flatten`
  - `h3_continuity/takes.py`: `_target(entry)` recognizes `("patch", id)`
  - `h3_continuity/project_store.py`: `_manifest_entries` includes `manifest["patches"]`; `referenced_takes(sequence)` protects `box.source_take`, `box.freeze.source_take`, `patch.source_take`, and checkpoint patch takes

- [ ] **Step 1: Write failing tests covering compositing, Review Focus #2 (stale `base_take` auto-bypass), Review Focus #3 (split/patch GC safety & checkpoint restore), lazy `H3C_SaveSegment`, and two-tier Flatten**

Create `tests/python/test_clip_edits_compositor.py` asserting:
1. `stacks.substitute` resolves a split right-half via `box.source_take` from `takes/` after left-half `A` is re-rendered (`T1 → T2`) or deleted, slicing exact `[trim_in : trim_out]` frames with zero disk duplication.
2. **Review Focus #2:** When base clip swaps from `T1` to `T2`, `stacks.substitute` skips an active `ai_chunk` patch whose `manifest["patches"]` record has `base_take == "T1"` (single-pass fast path does NOT hide `T2`), while keeping an active `kind: "take"` comp lane applied.
3. Single-pass fast path (`fade_in == fade_out == 0`, single non-stale full-clip `ai_chunk`) copies video from `patch@<id>.mp4` while `_sound` preserves base clip audio under `audio_mode == "keep_original"`.
4. `H3C_SaveSegment.check_lazy_status()` skips `"images"` and `"guide_frames"` when `segment.get("skip_video_decode") is True`, and skips `"audio"` when `segment.get("use_raw_audio_vae") is True`; `save_patch()` writes `manifest["patches"]` with `base_take` and skips `rebuild_full_video` when `defer_full_video=True`.
5. **Review Focus #3:** `project_store.referenced_takes(sequence)` includes `box.source_take`, `box.freeze.source_take`, and `patch.source_take` (from both `current.json` and checkpoints), `takes.delete()` refuses to delete them, and `restore_checkpoint()` restores `manifest["patches"]` cleanly with zero stem collision.
6. `flatten.flatten_instant_cpu()` stitches an on-grid unfaded `ai_chunk` take into a native segment with real `.safetensors` and clears `patches[]`; comps with `fade_out > 0` return `FlattenEligibility(mode="gpu", ...)`.

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m unittest tests.python.test_clip_edits_compositor -v`
Expected: FAIL.

- [ ] **Step 3: Implement compositor, lazy `H3C_SaveSegment` + `save_patch()`, Flatten, and GC/checkpoint protection**

1. Update `h3_continuity/stacks.py`: add `has_clip_edits(timeline, index)`, resolve base take via native manifest entry or `source_take` (searching active `manifest["segments"]` then `takes.saved_takes(folder)`), handle `freeze` hold frames (repeating `source_frame` + silence), filter stale AI patches via `patches.is_stale_ai_patch`, implement single-pass fast path (`patch@<id>.mp4` direct video pass when single non-stale full-clip patch + `fade_in == fade_out == 0` + no `layers`), generalize YUV 4:2:0 fade blending (`0..12f`) across non-overlapping patches, slice `[trim_in : trim_out]`, and generalize `_sound()` by `audio_mode` (applying `20ms` cosine overlap fade when splicing regenerated/comped audio).
2. Update `h3_continuity/nodes.py` (`SegmentPlan.get`, `UNSAVED` adding `"defer_full_video"`, `"render_patch"`, `"render_seed"`, lazy `images`/`audio`/`guide_frames` in `H3C_SaveSegment.define_schema()` + `check_lazy_status()`, `save_patch()` mirroring `save_layer()` with `base_take` + `defer_full_video`, trimmed `ordered_parts`/`audio_parts`) and `h3_continuity/track_output.py` (`first = trim_in + frame - p['start']` and `visible_frames`).
3. Create `h3_continuity/flatten.py` and wire `POST /h3c/timeline/flatten` in `h3_continuity/routes.py` (executes `flatten_instant_cpu()` synchronously when eligible, or returns `{mode: "gpu", plan: ...}` for ComfyUI VAE+AudioVAE re-encode when fades/off-grid/audio-mix/layers exist; add `"flatten"` dispatch inside `H3C_Timeline` / `H3C_SaveSegment` to encode `stack@<clip_id>.mp4` + audio into a native `.safetensors` segment).
4. Update `h3_continuity/takes.py:82` (`("patch", record["patch"])`) and `h3_continuity/project_store.py:125-160, 708-741` (`"patch:"` entries in `_manifest_entries`/`_key_kind`, scanning `current.json` + checkpoints for `box.source_take`, `box.freeze.source_take`, `patch.source_take` in `referenced_takes()`).

- [ ] **Step 4: Run tests to verify pass**

Run: `python -m unittest tests.python.test_clip_edits_compositor tests.python.test_project_store tests.python.test_takes -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add h3_continuity/stacks.py h3_continuity/nodes.py h3_continuity/track_output.py h3_continuity/flatten.py h3_continuity/takes.py h3_continuity/project_store.py h3_continuity/routes.py tests/python/test_clip_edits_compositor.py
git commit -m "feat: add stacks.py patch compositor, lazy H3C_SaveSegment, two-tier flatten, and GC protection"
```

---

### Task 5: Visual Chunk Edit Engine (Arm A), `@chunk` Prompt Shifting, `H3C_ContinuityProtection` & Tail-Continuation Carry (B2)

**Files:**
- Modify: `h3_continuity/timeline.py:1095-1190` (`mentions`, `rewrite`, `box_slots` `@chunk` handling)
- Modify: `h3_continuity/conditioning.py` (`@chunk` `<Video 1>` ref slice + shifted external ref videos)
- Modify: `h3_continuity/protection.py:98-120` (enable protection on `patch` runs rooted at base clip)
- Modify: `h3_continuity/timeline_node.py:582-966` (`render_patch` dispatch by `patch.kind`, Arm A latent/mask builder, tail-continuation carry from `trim_out` & tail-patched clips, soft `seam_warnings` in `_status`)
- Test: `tests/python/test_patch_render_and_carry.py`

**Interfaces:**
- Consumes: `patches.compute_window`, `latents.window`, `latents.build_continuation`, `latents.build_ending`, `stacks.ensure_clip_stack`, `SegmentPlan.get`
- Produces (**shared with Plan 2**):
  - `timeline.resolve_chunk_prompt(prompt: str, external_video_slots: list[str], loosen_ref: bool = False) -> tuple[str, dict[str, str]]` (maps `@chunk` → `<Video 1>` and shifts external `@video1..2` → `<Video 2..3>`; silent `@video1` alias ONLY when `external_video_slots` is empty)
  - `H3C_Timeline.patch(cls, parsed, patch_id, ...)` dispatching by `patch["kind"]` (`PATCH_HANDLERS = {"ai_chunk": cls._render_ai_chunk_patch}`, extensible for Plan 2's `"audio_patch"` & `"keyframe_chunk"`)
  - `timeline_node._resolve_tail_carry(folder, parsed, previous_index, previous_entry, context, carry_audio, vae, audio_vae)` returning `(video_latent, audio_latent, guide_image)` from `trim_out` or tail-patched footage

- [ ] **Step 1: Write failing tests for Arm A latent pins, Review Focus #5 (`@chunk` vs `@video1`), `H3C_ContinuityProtection`, and B2 tail-continuation carry**

Create `tests/python/test_patch_render_and_carry.py` asserting:
1. **Review Focus #5:** With external `video1` connected, `resolve_chunk_prompt("Match @chunk lighting with @video1 camera", ["video1"])` rewrites `@chunk` → `<Video 1>` and `@video1` → `<Video 2>` (and raises a clear slot-cap error if 3 external videos are used alongside `@chunk`). With zero external videos connected, `resolve_chunk_prompt("Keep @video1 sweater", [])` silently aliases `@video1` → `<Video 1>`. With `loosen_ref=True`, `@chunk` is omitted and no `<Video 1>` ref is injected.
2. Arm A `Keep Ending` on a 124f clip (`<= 362f`) outputs a 124f full-clip latent with `video_mask == 0` on `[0:12]` and `[25:37]` and `video_mask == 1.0` strictly on `[12:25]` (asserting NO fractional mask values `0 < m < 1` anywhere!). `Edit & Continue to End` leaves `[12:37]` unmasked (`1.0`).
3. `protection.passthrough_reason(patch_segment)` returns `None` (active!) and `protection_source` points to the base clip's own `seg_NNNN` latent.
4. **B2 Tail Carry & Soft `seam_warnings`:** Trimming `A.trim_out` on-grid (`17k+5`) lets clip `B` (`cut=False`) carry exact zero-VAE-reencode latents from `trim_out` and extracts frame `trim_out - 1` as `continuation_guide` (not `_last.png`), while `_status()` emits a `seam_warnings` entry on `B` without flipping `B.cut` to `True`.

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m unittest tests.python.test_patch_render_and_carry -v`
Expected: FAIL.

- [ ] **Step 3: Implement Arm A patch engine, `@chunk` shifting, protection enablement, and B2 tail-continuation carry**

1. Add `resolve_chunk_prompt()` in `h3_continuity/timeline.py` and wire `@chunk` `<Video 1>` injection (reading direct H3 video latent via `store.load_video_window` when `ref_start_l % 17 == 0`, else `latents.window`) + shifted external `@video1..2` → `<Video 2..3>` inside `h3_continuity/conditioning.py`.
2. In `h3_continuity/protection.py:98-120`: ensure `passthrough_reason()` does NOT reject `"patch" in record`, and resolve `protection_source` to the base clip's own `seg_NNNN` latent for chunk patches.
3. In `h3_continuity/timeline_node.py`:
   - Parse transient `render_patch`, `render_seed`, and `defer_full_video` from timeline JSON; dispatch `render_patch` before `render_layer`/`render_bridge` to `cls.patch(...)` using extensible `PATCH_HANDLERS` keyed by `patch["kind"]`.
   - In `_render_ai_chunk_patch`: compute `PatchWindow`, build full-clip `[0..total)` latent (for `total <= 362f`) or windowed `[prefix_start_l..suffix_end_l)` latent (for `>362f`), freeze prefix/suffix tokens with `video_mask = 0` (`audio_mask = 0`), set active region strictly `1.0`, attach `base_take`, `patch_window`, `defer_full_video`, and `protection_source` on `SegmentPlan`.
   - In regular clip continuation (`timeline_node.py:878-910`): call `_resolve_tail_carry(...)` so trimmed clips (`trim_out < rendered_frames`) slice `[trim_out - C .. trim_out)` via `latents.window(..., vae=vae)` and read frame `trim_out - 1` for `continuation_guide`, and tail-patched clips read from `patch@<id>.safetensors` (when single unfaded tail patch) or VAE-encoded `stack@<clip_id>.mp4` + audio (via optional `vae`/`audio_vae`). Emit reversible soft `seam_warnings` in `_status()` whenever clip `i`'s closing `C` frames differ from clip `i+1`'s `carried_from` digest.

- [ ] **Step 4: Run tests to verify pass**

Run: `python -m unittest tests.python.test_patch_render_and_carry tests.python.test_protection -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add h3_continuity/timeline.py h3_continuity/conditioning.py h3_continuity/protection.py h3_continuity/timeline_node.py tests/python/test_patch_render_and_carry.py
git commit -m "feat: add Arm A visual chunk edit engine, @chunk shifting, protection, and B2 tail carry"
```

---

### Task 6: Multi-Turn AI Assist (`/h3c/story/chunk-edit`) & AI Draft Bridge (`/h3c/story/bridge-draft`)

**Files:**
- Modify: `h3_continuity/story_writer.py`
- Modify: `h3_continuity/routes.py:34-43, 574-615`
- Modify: `web/h3c_story_client.mjs`
- Test: `tests/python/test_chunk_ai_routes.py`

**Interfaces:**
- Consumes: `story_backend.generate_text(..., chunk_media=..., chunk_media_mode=...)`, `story_backend.resolve_chunk_media_mode`, `patches.compute_window`
- Produces:
  - `POST /h3c/story/chunk-edit` (`{ timeline, sequence, box_id, patch_id, instruction, history, snapshot, timeline_id, chunk_media_mode }` → `{ ok, prompt, exit_mode, audio_mode, loosen_ref, note, media_route }`) — NEVER queues GPU
  - `POST /h3c/story/bridge-draft` (`{ timeline, sequence, before_box_id, after_box_id, snapshot, timeline_id }` → `{ ok, prompt, note }`)
  - `StoryClient.chunkEdit(payload)` and `StoryClient.draftBridge(payload)` in `web/h3c_story_client.mjs`

- [ ] **Step 1: Write failing tests for `/h3c/story/chunk-edit` and `/h3c/story/bridge-draft`**

Create `tests/python/test_chunk_ai_routes.py` testing:
1. `draft_chunk_edit()` builds chunk media from `[in_frame, out_frame)`, includes clip beat/prompt/Cast/duration + `history`, instructs the LLM to reference `@chunk` and recommend `continue_to_end` for major blocking changes or `loosen_ref=True` for dialogue changes, parses JSON leniently (stripping `<think>`/fences), and falls back cleanly to plain prose as `prompt` if JSON parsing fails after 1 retry.
2. `draft_chunk_edit()` NEVER enqueues a video render prompt.
3. `draft_bridge_prompt()` extracts closing keyframes of `before` and opening keyframes of `after` + both clips' beats/prompts and returns `{prompt, note}`.

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m unittest tests.python.test_chunk_ai_routes -v`
Expected: FAIL (`AttributeError: module 'h3_continuity.story_writer' has no attribute 'draft_chunk_edit'`).

- [ ] **Step 3: Implement `draft_chunk_edit`, `draft_bridge_prompt`, HTTP routes, and JS client methods**

1. Add `draft_chunk_edit(...)` and `draft_bridge_prompt(...)` in `h3_continuity/story_writer.py` reusing `story_backend.generate_text(...)` and the existing lenient JSON + 1-retry + plain-prose fallback parser.
2. Register `CHUNK_EDIT_ROUTE = "/h3c/story/chunk-edit"` and `BRIDGE_DRAFT_ROUTE = "/h3c/story/bridge-draft"` in `h3_continuity/routes.py`, resolving `chunk_media_mode` and returning `media_route` so Studio can show e.g. `Qwen 3.5 detected · sending chunk video (2fps)`.
3. Add `chunkEdit(payload)` and `draftBridge(payload)` to `StoryClient` in `web/h3c_story_client.mjs`, and run `node tools/module_versions.mjs --write`.

- [ ] **Step 4: Run tests to verify pass**

Run: `python -m unittest tests.python.test_chunk_ai_routes -v` and `node --test tests/js/story_client.test.mjs tests/js/module_versions.test.mjs`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add h3_continuity/story_writer.py h3_continuity/routes.py web/h3c_story_client.mjs tests/python/test_chunk_ai_routes.py
git commit -m "feat: add /h3c/story/chunk-edit and /h3c/story/bridge-draft AI endpoints"
```

---

### Task 7: Multi-Take Batching (`1..6`) Fixes & Unblocked Insertion Bridges

**Files:**
- Modify: `h3_continuity/bridges.py:44-55, 135-185`
- Modify: `h3_continuity/timeline.py:544-547`
- Modify: `h3_continuity/timeline_node.py:1085-1120`
- Modify: `web/h3c_timeline_model.mjs:365, 447-460`
- Modify: `web/h3c_timeline_editor.mjs:510, 1354-1435`
- Modify: `web/h3c_timeline.js:328, 1979-2060`
- Modify: `web/h3c_bridges.mjs`
- Test: `tests/python/test_bridges_and_batching.py`

**Interfaces:**
- Consumes: `timeline.visible_frames`, `stacks.ensure_clip_stack`, `latents.window`, `StoryClient.draftBridge`
- Produces:
  - `bridges.edge_digest(folder, timeline, index, entry, side: "before" | "after", manifest) -> str`
  - `TimelineEditor.queueBatchTarget({ count, boxIndex, layerId, patchId, rebuild })` allocating `count` (`1..6`) distinct seeds, passing `receipt` only on `run === 0`, setting `defer_full_video: run < count - 1`
  - `host.queue(count, box, bridge, receipt, layer, patch, options)` / `postRun(..., { patch, seedOverride, deferFullVideo })`

- [ ] **Step 1: Write failing tests for all 4 batching traps and unblocked insertion bridges**

Create `tests/python/test_bridges_and_batching.py` asserting:
1. `bridges.problem()` allows insertion bridges when `before` has `dropped_frames > 0` or `trim_out` or `patches[]` or `layers[]`, requiring only `visible_frames(before) >= 5` and `visible_frames(after) >= 5`.
2. `bridges.states()` allows insertion bridges when an adjacent clip is `kept` (outdated) with resolvable footage (not only `done`), and `bridges.reason()` marks a saved bridge stale whenever `before_edge_digest` or `after_edge_digest` changes (e.g., `trim_out` moved or an edge-touching patch rendered).
3. `H3C_Timeline.bridge()` extracts on-grid unpatched edges with zero VAE re-encode, and decodes+VAE-encodes from `stack@<clip_id>.mp4` when an edge is off-grid or patched/stacked (raising a clear message only if `vae is None`).
4. `replacement.UNAVAILABLE` remains `True`.
5. Add JS unit test in `tests/js/playhead_and_shortcuts.test.mjs` verifying `allocateBatchSeeds(count, savedSeed, seedMode)` yields `count` (`1..6`) unique seeds preserving a fixed seed on `run === 0` without mutating it, passes `approval.receipt` ONLY on `run === 0`, sets `defer_full_video = (run < count - 1)`, and works for `box`, `layer`, and `patch`.

- [ ] **Step 2: Run tests to verify failure**

Run: `python -m unittest tests.python.test_bridges_and_batching -v`
Expected: FAIL.

- [ ] **Step 3: Implement insertion bridge upgrades and 4-trap batching fixes**

1. In `h3_continuity/timeline.py:544-547`, `h3_continuity/bridges.py:44-55, 135-185`, and `web/h3c_timeline_model.mjs:365, 447-460`: remove the `layers` and `dropped_frames` blocks on insertion bridges; check `visible_frames >= 5` on both sides; accept `kept` (resolvable) segments in `bridges.states()`; add `before_edge_digest`/`after_edge_digest` to `bridges.record()` and `bridges.reason()`.
2. In `h3_continuity/timeline_node.py:1085-1120` (`bridge()`): compute `c_frames = min(context, canon_floor(visible_frames(before)))` and `e_frames = min(context, canon_floor(visible_frames(after)))`, fast-path exact on-grid `.safetensors` slicing, and use `ensure_clip_stack` + `vae` (and optional `audio_vae` when `carry_audio=True` on composited audio) for off-grid or patched/stacked edges.
3. In `web/h3c_bridges.mjs`: add `"AI Draft Bridge"` button wired to `StoryClient.draftBridge()` and show a clear badge when a bridge uses trimmed/patched footage or is edge-stale.
4. In `web/h3c_timeline_editor.mjs:510, 1354-1435` and `web/h3c_timeline.js:328, 1979-2060`: clamp `MAX_TAKES = 6`, mount the compact `Takes: [1..6]` selector beside `boxRenderButton`, implement `allocateBatchSeeds(...)`, pass `approval.receipt` ONLY on `run === 0`, pass `deferFullVideo: run < count - 1`, and unify `queue`/`postRun` for `box`, `layer`, and `patch` targets. Run `node tools/module_versions.mjs --write`.

- [ ] **Step 4: Run tests to verify pass**

Run: `python -m unittest tests.python.test_bridges_and_batching tests.python.test_bridges -v` and `node --test tests/js/playhead_and_shortcuts.test.mjs tests/js/module_versions.test.mjs`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add h3_continuity/bridges.py h3_continuity/timeline.py h3_continuity/timeline_node.py web/h3c_timeline_model.mjs web/h3c_timeline_editor.mjs web/h3c_timeline.js web/h3c_bridges.mjs tests/python/test_bridges_and_batching.py tests/js/playhead_and_shortcuts.test.mjs
git commit -m "feat: fix multi-take batching (1..6) and unblock insertion bridges on edited clips"
```

---

### Task 8: Frontend `clip-edits-1` Timeline Model, Track/Clock Integration & Split/Comp State Operations

**Files:**
- Modify: `web/h3c_timeline_model.mjs`
- Modify: `web/h3c_tracks.mjs`
- Modify: `web/h3c_partial_video.mjs`
- Modify: `web/h3c_studio.mjs:23, 2304-2335`
- Test: `tests/js/clip_edits_model.test.mjs`

**Interfaces:**
- Consumes: `CLIP_EDITS_FEATURE = 'clip-edits-1'`
- Produces (**shared with Plan 2**):
  - `web/h3c_timeline_model.mjs`:
    - `CLIP_EDITS_FEATURE = 'clip-edits-1'` in `OWN_FEATURES` & `requiredFeatures(state)`
    - `visibleFrames(state, index) -> number`
    - `trimClip(state, index, { trim_in, trim_out })` (in `tracks` mode, left-trim advances `box.start` by `Δtrim_in` per B3; never mutates `i+1.cut`)
    - `slipClip(state, index, deltaFrames)` & `slideSeam(state, leftIndex, rightIndex, deltaFrames)`
    - `splitClipAt(state, index, clipLocalFrame, activeTakeCreated, patchCreatedById)` (creates right half w/ `source_take`, splits straddling patches pinning `source_take`, zero `active_take` written!)
    - `branchFromFrame(state, index, clipLocalFrame, contextFrames, { archiveTail })`
    - `insertFreezeFrame(state, index, clipLocalFrame, activeTakeCreated, frames = 24)`
    - `addPatch(state, boxIndex, patch)` (checks overlap, supports `bypassOverlapping: true`)
    - `updatePatch(state, boxIndex, patchId, updates)`
    - `togglePatchBypass(state, boxIndex, patchId)` (auto-bypasses overlapping active patches!)
    - `removePatch(state, boxIndex, patchId)`
    - `promotePatchToClip(state, boxIndex, patchId, baseCreated, patchCreated)`
    - `addMarker(state, frame, label, color)`, `updateMarker(state, id, patch)`, `removeMarker(state, id)`
    - `classifyRangeSelection(state, inGlobalFrame, outGlobalFrame) -> { kind: 'clip' | 'seam' | 'multi', ... }`
    - `computeSnappedPatchWindow(renderedFrames, contextFrames, inFrame, outFrame, exitMode, carryBudget)` (JS mirror of `patches.compute_window` for subtle 17f bracket ticks)

- [ ] **Step 1: Write failing JS tests for every model operation (incl. Review Focus #3 straddling split & B3 left-trim `box.start`)**

Create `tests/js/clip_edits_model.test.mjs` asserting:
1. `requiredFeatures()` emits `'clip-edits-1'` when trims, `source_take`, `freeze`, `patches`, or `markers` are present.
2. `trimClip` in `tracks` mode advancing `trim_in` from `0 → 24` shifts `box.start` by `+24` keeping `end` constant, and leaves following `cut: false` clip's `cut` untouched (B2/B3).
3. **Review Focus #3:** `splitClipAt` on a rendered clip with active patch `[20, 80)` at `f = 50` keeps `[20, 50)` on left clip `A`, creates `[50, 80)` on right clip `B` with `source_take = patchCreated` (and NO `active_take` field on either!), and sets `B.source_take = activeTakeCreated`.
4. `togglePatchBypass` un-bypassing patch `p2` automatically sets `bypass: true` on overlapping active patch `p1`.
5. `classifyRangeSelection` returns `{ kind: 'seam', beforeIndex, afterIndex }` when `In` is in clip `i` and `Out` is in adjacent clip `i+1`.
6. `timelineFrameOf` / `seekTimeline` in `h3c_studio.mjs` map `visibleFrames` and `trim_in` accurately.

- [ ] **Step 2: Run test to verify it fails**

Run: `node --test tests/js/clip_edits_model.test.mjs`
Expected: FAIL.

- [ ] **Step 3: Implement model helpers and track/playhead `visibleFrames` updates**

1. Add all exported helpers to `web/h3c_timeline_model.mjs`.
2. Update `web/h3c_tracks.mjs` (`endFrame`, `startFrame` sequential fallback, `visibleSpans`) and `web/h3c_partial_video.mjs` (`videoClock` mapping) to use `model.visibleFrames(state, index)`.
3. Update `web/h3c_studio.mjs:23, 2304-2335` (`timelineFrameOf`, `seekTimeline`) to honor `visibleFrames` and `trim_in` offset when viewing a trimmed clip's take.
4. Run `node tools/module_versions.mjs --write`.

- [ ] **Step 4: Run tests to verify pass**

Run: `node --test tests/js/clip_edits_model.test.mjs tests/js/history.test.mjs tests/js/module_versions.test.mjs`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add web/h3c_timeline_model.mjs web/h3c_tracks.mjs web/h3c_partial_video.mjs web/h3c_studio.mjs tests/js/clip_edits_model.test.mjs
git commit -m "feat: add clip-edits-1 frontend model operations and visibleFrames track/playhead sync"
```

---

### Task 9: Stage NLE Transport Bar, Shortcuts, Non-Destructive Timeline Gestures, Markers & Multi-Select

**Files:**
- Create: `web/h3c_transport.mjs`
- Modify: `web/h3c_studio.mjs:2049-2130`
- Modify: `web/h3c_timeline_editor.mjs`
- Modify: `web/h3c_track_editor.mjs:221-247`
- Test: `tests/js/playhead_and_shortcuts.test.mjs`

**Interfaces:**
- Consumes: Task 8 `h3c_timeline_model.mjs` helpers, `Studio.playRegion`, `Studio.seekTimeline`
- Produces:
  - `StageTransport` (`web/h3c_transport.mjs`): compact bar below Stage `<video>` emitting `h3c-range-set`, `h3c-split`, `h3c-branch`, `h3c-freeze`, `h3c-edit-chunk`, `h3c-toggle-loop`
  - `Studio.key(event)` guarded NLE shortcuts (`Space`, `J/K/L`, `←/→`, `Shift+←/→` 17f stride, `I/O`, `Alt+X`, `S`, `M`, `Delete`/`Shift+Delete`)
  - Timeline UI gestures: left/right rendered trim handles, `Shift+Drag` Slip/Slide trim, `[In, Out]` highlight + subtle 17f snapped ticks, cross-cut seam auto-routing to Bridge panel, Ruler Markers (`M`), multi-clip selection (`Shift+Click`, `Ctrl/Cmd+Click`, marquee) + grouped Move & Ripple/Lift Delete, soft `seam_warnings` banner CTAs (`Keep as Cut | Insert Bridge | Re-render from clip i+1`)

- [ ] **Step 1: Write failing tests for shortcut focus guards, J/K/L & ±17f stepping, and multi-select/Ripple vs Lift Delete**

Extend `tests/js/playhead_and_shortcuts.test.mjs`:
```js
test('NLE shortcuts ignore events when focus is inside text inputs/textareas/selects/contenteditable', () => { ... });
test('Step shortcuts step exact ±1/24s for arrows and ±17/24s for Shift+arrows', () => { ... });
test('Cross-cut [In, Out] selection routes Edit Chunk action to Bridge inspector for seam (i, i+1)', () => { ... });
```

- [ ] **Step 2: Run test to verify it fails**

Run: `node --test tests/js/playhead_and_shortcuts.test.mjs`
Expected: FAIL.

- [ ] **Step 3: Implement `web/h3c_transport.mjs`, shortcuts, and Timeline gestures**

1. Create `web/h3c_transport.mjs` mounting cleanly beneath `this.stage` in `web/h3c_studio.mjs` with `◀◀ J`, `−1f`, `▶/❚❚`, `+1f`, `▶▶ L`, tabular timecode + frame (`00:02.12 · f52`), `In [`, `Out ]`, `Loop` (extending `Studio.playRegion({ start, end, view, loop })`), `Split (S)`, `Branch`, `Freeze`, and `✦ Edit Chunk with AI`.
2. Extend `Studio.key(event)` (`web/h3c_studio.mjs:2049`) with input-focus guard (`INPUT|TEXTAREA|SELECT` or `isContentEditable`) and bind `Space`, `J/K/L`, `←/→`, `Shift+←/→`, `I`/`O`/`Alt+X`, `S`, `M`, `Delete`/`Backspace`/`Shift+Delete`.
3. In `web/h3c_timeline_editor.mjs` and `web/h3c_track_editor.mjs`:
   - Render left & right draggable trim handles on rendered clips (mutating `trim_in`/`trim_out`, not `box.frames`; unrendered clips still drag `box.frames`).
   - Support `Shift+Drag` Slip on trimmed clip body and Slide on shared cut seam.
   - Render active `[In, Out]` bracket + subtle `17m-5` snapped ticks (`computeSnappedPatchWindow`) on the clip; route cross-cut `[In, Out]` to Bridge settings for that seam.
   - Render Ruler markers (`markers[]`, click to seek, drag/snap target, `M` to add/rename/delete).
   - Add multi-clip selection (`selectedIds` set via `Shift+Click`, `Ctrl/Cmd+Click`, marquee drag on empty lane) supporting grouped Move and Ripple vs Lift (`Shift+Delete`) Delete.
   - Render reversible soft `seam_warnings` banner on disrupted `Continue` seams with one-click `Keep as Cut | Insert Bridge | Re-render from clip N+1` CTAs.
4. Run `node tools/module_versions.mjs --write`.

- [ ] **Step 4: Run tests to verify pass**

Run: `node --test tests/js/playhead_and_shortcuts.test.mjs tests/js/module_versions.test.mjs tests/web/studio_tabs.test.mjs`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add web/h3c_transport.mjs web/h3c_studio.mjs web/h3c_timeline_editor.mjs web/h3c_track_editor.mjs tests/js/playhead_and_shortcuts.test.mjs
git commit -m "feat: add Stage NLE transport bar, keyboard shortcuts, trim/split/markers, and multi-select"
```

---

### Task 10: Contextual `PatchInspector`, Upgraded `stackEl` Comp/Patch Lanes, `Takes` "Add to Comp" & Final Milestone 1 Verification Gate

**Files:**
- Create: `web/h3c_patch_inspector.mjs`
- Modify: `web/h3c_studio.mjs:1572-1620`
- Modify: `web/h3c_timeline_editor.mjs:1946-1993`
- Modify: `web/h3c_track_editor.mjs:221-247`
- Modify: `web/h3c_takes.mjs`
- Test: `tests/web/patch_inspector.test.mjs`

**Interfaces:**
- Consumes: `h3c_timeline_model.mjs` patch ops, `StoryClient.chunkEdit`, `TimelineEditor.queueBatchTarget`, `POST /h3c/timeline/flatten`, `TakesPanel`
- Produces (**shared with Plan 2**):
  - `PatchInspector` (`web/h3c_patch_inspector.mjs`) mounted in `Studio.inspect({ kind: 'patch', boxId, patchId })` with an extensible `audioModeOptions` & `kindControls` registry so Milestone 2 cleanly plugs in `Mute`/`Duck`/`AI Audio Only` and `Fix Still Frame` without rewriting the inspector shell.

- [ ] **Step 1: Write failing web tests for `PatchInspector`, `stackEl` comp lanes, `Takes` "Add to Comp", and stale `base_take` UI**

Create `tests/web/patch_inspector.test.mjs` asserting:
1. `Studio.inspect({ kind: 'patch', boxId, patchId })` renders `PatchInspector` showing exact range + snapped 17f window, `@chunk` mention chip, Direct H3 Prompt textarea, multi-turn AI Assist chat (populating prompt + toggles without ever calling `queueBatchTarget`), Exit Mode (`Keep Ending` / `Edit & Continue to End`), Audio Mode (default `Keep Original Audio` + `Regenerate Video + Audio`), `Loosen / drop @chunk ref`, `Fade In`/`Fade Out` (`0..12f`, defaults `0`/`4`), `Takes` (`1..6`), `👁 Bypass` A/B toggle, `Promote to Clip`, `Delete Patch`, and Patch `TakesPanel`.
2. When `status` reports a patch as stale (`base_take` mismatch), `PatchInspector` renders the stale banner + one-click `"Re-render patch on new take"` CTA.
3. Clicking `"Add to Comp"` on a saved take in `web/h3c_takes.mjs` creates a `kind: 'take'` patch in `box.patches[]` with zero GPU render, and `stackEl` renders Base Take + AI Patches + Promoted Takes + Legacy Layers with transparent `"Instant Flatten"` vs `"Flatten & Encode Latents (GPU)"` button label.

- [ ] **Step 2: Run test to verify it fails**

Run: `node --test tests/web/patch_inspector.test.mjs`
Expected: FAIL (`ERR_MODULE_NOT_FOUND: web/h3c_patch_inspector.mjs`).

- [ ] **Step 3: Implement `PatchInspector`, upgraded `stackEl` + `TrackEditor.clip` badges, and `Takes` "Add to Comp"**

1. Create `web/h3c_patch_inspector.mjs` exporting `PatchInspector` with clean extension points (`registerAudioMode`, `registerKindSection`) for Milestone 2; wire into `Studio.inspect()` (`web/h3c_studio.mjs:1572`) for `target.kind === 'patch'`, plus the `chunk_media_mode` (`Auto | Video+Audio | Video | Keyframes`) selector + resolved-route caption in AI settings and AI Assist popover.
2. In `web/h3c_takes.mjs`: add `"Add to Comp"` button on each saved clip take (uses active `[In, Out]` or full clip, calling `model.addPatch` with `kind: 'take'` and `source_take: take.created`), and add support for inspecting/swapping/rating/deleting `"patch"` target takes inside `PatchInspector`.
3. In `web/h3c_timeline_editor.mjs:1946` (`renderStack`) and `web/h3c_track_editor.mjs:221-247` (`TrackEditor.clip`): render patch/layer count badges and colored stripes on BOTH `trackEl` and `TrackEditor.clip`; expand `stackEl` whenever `box.patches?.length > 0 || box.layers?.length > 0` showing Base Take + Promoted Takes + AI Patches + Legacy Layers with inline `👁 Bypass`, stale badges, fade handles, `+ Add Take`, and `Instant Flatten` / `Flatten & Encode Latents (GPU)` wired to `POST /h3c/timeline/flatten`.
4. Run `node tools/module_versions.mjs --write`.

- [ ] **Step 4: Run full Milestone 1 verification suite**

Run:
```bash
node tests/run.mjs
node --test tests/js/module_versions.test.mjs
```
Expected: ALL JS, Web, and Python unit/integration tests PASS (0 failures), and `module_versions.test.mjs` confirms every `?v=` hash is up to date.

Also run the live ComfyUI + GPU & Browser acceptance checks (acquiring the shared GPU lock per `gpu` skill before GPU steps):
- Load `examples/h3c_timeline_generate_text_editing.json` with zero `H3C_Story` node; confirm `Generate Text` drafts a `@chunk` prompt via `H3C_ChunkMediaSource`.
- Render one Arm A `Keep Ending` patch and one `Edit & Continue to End` patch through standard `VAEDecode → H3C_SaveSegment`; confirm `H3C_ContinuityProtection` activates, single-pass decode runs, and re-rendering the base clip auto-bypasses the stale patch.
- Verify Razor Split (`S`) → re-render left half → Branch from Frame → save & restore checkpoint → `Instant Flatten` & `Flatten & Encode Latents (GPU)` → `count=3` multi-take batch.
- Run desktop (`>= 1280px`) and mobile (`<= 600px`) Studio smoke verifying playhead alignment, `Play join`, `feedbackEl`, and `👁 Bypass` A/B compare.

- [ ] **Step 5: Commit**

```bash
git add web/h3c_patch_inspector.mjs web/h3c_studio.mjs web/h3c_timeline_editor.mjs web/h3c_track_editor.mjs web/h3c_takes.mjs tests/web/patch_inspector.test.mjs
git commit -m "feat: add PatchInspector, upgraded stackEl comp lanes, and Takes Add to Comp"
```
