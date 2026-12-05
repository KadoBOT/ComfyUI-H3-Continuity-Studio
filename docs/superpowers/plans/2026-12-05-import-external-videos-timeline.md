# Import External & Real-Footage Videos onto the H3 Timeline — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Allow users to import one or multiple external/real-footage videos directly onto the H3 Continuity Timeline as first-class clips and edit them identically to natively generated H3 clips (trim, split, freeze, tracks, Takes, AI chunk/keyframe/audio patches, Continue, Bridges, Visual Memory, and full-video export).

**Architecture:** Imported videos are ingested CPU-only via PyAV through a streaming multipart endpoint (`POST /h3c/timeline/import-video`) into first-class `manifest["segments"]` entries tagged `imported: true` with an immutable `<stem>.safetensors` (holding `"h3c"` metadata + PCM waveform or empty sentinel) and clean CFR MP4 (`max_b_frames=0`). Timeline feature flag `imported-videos-1` lifts H3's 362-frame box cap for imported clips while keeping native clips strict. AI operations lazily encode via H3's `vae` + `audio_vae` on demand—caching full-clip latents for `<= 362f` clips in a disposable `<folder>/.latent_cache/` sidecar and encoding only the bounded `[output_start_l, output_end_l)` window in memory for `> 362f` clips.

**Tech Stack:** Python 3.12+ (`av`/PyAV, NumPy, PyTorch, PIL, safetensors, aiohttp), Vanilla ES Modules (`web/*.mjs`, `web/h3c_timeline.js`), `unittest` (ComfyUI embedded Python) and `node --test` (`node tests/run.mjs`), `node tools/module_versions.mjs`.

**Spec:** [2026-12-05-import-external-videos-timeline-design.md](../specs/2026-12-05-import-external-videos-timeline-design.md)

## Global Constraints

- Pure PyAV (`av`) + NumPy/PyTorch/PIL/safetensors; zero FFmpeg CLI subprocesses.
- Vanilla ES Modules in `web/` (zero bundlers/frameworks); every modified `web/` module requires `node tools/module_versions.mjs --write` (verified by `--check`).
- Fixed Timeline clock `FPS = 24`, H3 video latent grid `17k + 5` (`GRID = 17`, `GRID_BASE = 5`, native `MAX_FRAMES = 362`, `LONG_MAX_FRAMES = 991`), audio latent clock 40 Hz stereo (`32ch × 2`), pixel dimensions multiples of 32 in `[32, 16384]`.
- Strictly ONE `.safetensors` file per segment inside `<folder>/` and inside each `takes/<subdir>/` (never write a second `.safetensors` next to `<stem>.safetensors`); immutable `<stem>.safetensors` after import.
- Multipart video upload streams in 1 MB chunks (`read_chunk`) to a temp file (2 GB max ceiling, cleaned up on error); never buffer whole videos in RAM.
- Imported clips NEVER flip to `outdated` or get queued by `Render next` / `Render remaining` on prompt/seed/resolution edits; missing imported media gets `status: "missing"` and is skipped by `Render remaining`.
- Verification command: `node tools/module_versions.mjs --check`, targeted Python/JS tests, full suite `node tests/run.mjs`, and `git diff --check`.

## Review Focus

1. **Rotated VFR phone footage with B-frames (90°/270° portrait):** Must rotate pixels upright (swapping width/height & `recommended_size`), resample VFR PTS timestamps cleanly to 24fps CFR with `max_b_frames=0`, and stay frame-accurate — pinned in Task 2 (`test_ingest_rotated_vfr_bframe_video`).
2. **Silent imported video (no audio stream) + Arm D `ai_audio_only` patch:** Must ingest cleanly using `"_imported"` sentinel without crashing on missing audio, export alongside audio clips, and allow generating new audio via `ai_audio_only` patch — pinned in Task 2 (`test_ingest_silent_video`) and Task 4 (`test_ai_audio_patch_on_silent_imported_clip`).
3. **Long real footage (`> 362f`, e.g., 600f / 25s) with inline AI visual/audio patches & razor split:** Must bypass 362f cap on import/status/split and run AI visual & audio patches via windowed lazy VAE encoding (`is_full_clip = False`) without full-clip encode or failing `SaveSegment` — pinned in Task 1 (`test_imported_box_lifts_max_frames_cap`) and Task 4 (`test_long_imported_clip_windowed_visual_and_audio_patch`).
4. **Regenerate with H3 → switch back to archived imported take in `Takes` tab (with following continuing clip):** Must clear `box.imported` on H3 regeneration, archive imported footage, skip latent-edge check in `joins()` when latentless, and restore `box.imported`, `import_name`, `frames`, `exact` via `box_patch` — pinned in Task 5 (`test_takes_switch_between_native_and_imported_returns_box_patch`) and Task 6 (`test_takes_ui_applies_box_patch_on_use`).
5. **JSON-only project export → import into empty sequence (`status: "missing"` + Relink):** Must report `status: "missing"`, skip in `Render remaining`, refuse direct H3 render, and recover via `POST /h3c/timeline/import-video` with the same `box_id` — pinned in Task 3 (`test_missing_imported_media_status_and_relink`) and Task 6 (`test_ui_missing_imported_clip_relink`).

---

## File Map

| File | Responsibility |
|---|---|
| `h3_continuity/imported_videos.py` *(Create)* | CPU video probing, rotation/VFR/B-frame normalization to CFR MP4, PCM waveform extraction, `_last.png`, `recommended_timeline_size`, `.latent_cache/` I/O, and lazy on-demand windowed/full-clip VAE encoding. |
| `h3_continuity/timeline.py` *(Modify)* | `IMPORTED_VIDEOS_FEATURE = "imported-videos-1"`, `Timeline.imported` & `Timeline.import_name`, `is_imported()`, lifted length cap (`IMPORTED_MAX_FRAMES = 144000`), `dropped_frames == 0`, `status_payload(..., missing_indices=())`. |
| `h3_continuity/timeline_api/planning.py` *(Modify)* | Reject `imported-videos-1` timelines with explicit `unsupported_timeline` error. |
| `h3_continuity/store.py` *(Modify)* | `has_segment_latents()` returns `False` for `imported` entries; add `has_segment_media()` and `save_imported_segment()`. |
| `h3_continuity/routes.py` *(Modify)* | Streaming multipart `POST /h3c/timeline/import-video` route. |
| `h3_continuity/timeline_node.py` *(Modify)* | `box_problem()` & `_status()` for imported & `"missing"` clips; lazy VAE encoding integration in `_render_ai_chunk_patch`, `_render_keyframe_chunk_patch`, `_render_audio_patch`, `_resolve_continuation_tail`, `_resolve_bridge_edge`, and `Continue` guard. |
| `h3_continuity/nodes.py` *(Modify)* | Windowed patch save in `SaveSegment` (`_save_audio_patch` / `_save_patch`) when base clip is an imported segment without full `.safetensors` latents, plus trimming padded full-clip visual patches to `base_played`. |
| `h3_continuity/visual_memory.py` *(Modify)* | Accept `has_segment_media` imported sources and lazily encode 5-frame / capped-whole windows via `vae` in `load()`. |
| `h3_continuity/protection.py` *(Modify)* | Gracefully skip (`status='skip'`) when root source has no native `.safetensors` latents. |
| `h3_continuity/stacks.py` *(Modify)* | Bypass `_single_pass_patch` stream-copy fast path when patch dimensions differ from base clip dimensions. |
| `h3_continuity/track_output.py` *(Modify)* | Choose target `(width, height)` by smallest-area clip tuple instead of independent `min(width)`/`min(height)`. |
| `h3_continuity/takes.py` *(Modify)* | Use `has_segment_media` in `_files()`, accept imported takes in `box_fit()` / `_listed()`, guard latentless sides in `joins()`, return `box_patch` in `use()`. |
| `h3_continuity/flatten.py` & `h3_continuity/patches.py` *(Modify)* | Clear `imported`/`import_name` on flatten; route imported clips to Tier 2 GPU Flatten (`<= max_frames`) or blocked (`> max_frames`). |
| `h3_continuity/project_store.py` *(Modify)* | Use `has_segment_media()` in `_entry_files_present()`; omit `.latent_cache/` in `duplicate_project()`. |
| `web/h3c_timeline_model.mjs` *(Modify)* | `IMPORTED_VIDEOS_FEATURE`, `parseState`/`serializeState`, `addImportedBox`, lifted max frames for imported boxes, `splitBox` inheritance, `commitClipEditsForRender` clearing `imported`. |
| `web/h3c_timeline.js` *(Modify)* | `importVideo(file, opts)` multipart upload & `setSize(width, height)` node widget updater. |
| `web/h3c_timeline_editor.mjs`, `web/h3c_track_editor.mjs`, `web/h3c_studio.mjs`, `web/h3c_takes.mjs` *(Modify)* | `+ Import` multi-file button, drag-and-drop (sequential & tracks), batch progress + undo, `Imported` badge, `Match Timeline size` button/banner, `"missing"` state + **Relink video**, `Regenerate with H3`, `box_patch` handling in Takes. |

---

### Task 1: Timeline Schema, Feature Flag & Lifted Length Rules (`imported-videos-1`)

**Files:**
- Modify: `h3_continuity/timeline.py:20-165, 565-750, 1280-1365, 1920-1958`
- Modify: `h3_continuity/timeline_api/planning.py:125-140`
- Modify: `web/h3c_timeline_model.mjs:11-235, 350-770`
- Test: `tests/python/test_imported_timeline_rules.py`
- Test: `tests/js/imported_videos_model.test.mjs`

**Interfaces:**
- Produces (Python `h3_continuity.timeline`):
  - `IMPORTED_VIDEOS_FEATURE = "imported-videos-1"` (included in `REQUIRES`)
  - `IMPORTED_MAX_FRAMES = 144000`
  - `Timeline.imported: list[bool]`, `Timeline.import_name: list[str]`
  - `is_imported(timeline: Timeline, index: int) -> bool`
  - `status_payload(..., missing_indices=())` emitting `status: "missing"` and `missing: len(missing_indices)`
- Produces (JS `web/h3c_timeline_model.mjs`):
  - `IMPORTED_VIDEOS_FEATURE = 'imported-videos-1'` (included in `OWN_FEATURES` & `requiredFeatures(state)`)
  - `IMPORTED_MAX_FRAMES = 144000`
  - `isImported(state, index) -> boolean`
  - `addImportedBox(state, { id, frames, importName, start, track }) -> number`

- [ ] **Step 1: Write failing Python tests in `tests/python/test_imported_timeline_rules.py`**

```python
import json, unittest
from h3_continuity import timeline as rules
from h3_continuity.timeline_api import planning
from h3_continuity.timeline_api.contracts import APIError


class ImportedTimelineRulesTests(unittest.TestCase):
    def test_imported_box_lifts_max_frames_cap_and_drops_zero(self):
        raw = json.dumps({
            "version": 1,
            "requires": ["imported-videos-1"],
            "boxes": [
                {"id": "imp1", "frames": 600, "exact": True, "cut": True, "imported": True, "import_name": "clip.mov", "prompt": ""},
                {"id": "cont2", "frames": 96, "cut": False, "prompt": "Continue cleanly."},
            ],
        })
        parsed = rules.parse(raw)
        self.assertTrue(rules.is_imported(parsed, 0))
        self.assertFalse(rules.is_imported(parsed, 1))
        self.assertEqual(parsed.import_name[0], "clip.mov")
        self.assertEqual(rules.played_frames(parsed, 0), 600)
        self.assertEqual(rules.dropped_frames(parsed, 0), 0)
        self.assertEqual(rules.box_length(parsed, 0, 39), (600, 0))
        # Continuing clip after imported 600f clip must not trigger _drop_conflict
        self.assertEqual(rules.box_length(parsed, 1, 39), (102, 39))

    def test_imported_box_rejects_excessive_length(self):
        raw = json.dumps({
            "version": 1,
            "boxes": [{"id": "imp1", "frames": rules.IMPORTED_MAX_FRAMES + 1, "exact": True, "cut": True, "imported": True}],
        })
        parsed = rules.parse(raw)
        with self.assertRaises(ValueError):
            rules.box_length(parsed, 0, 39)

    def test_status_payload_reports_missing_imported_boxes(self):
        parsed = rules.parse(json.dumps({
            "version": 1,
            "boxes": [{"id": "imp1", "frames": 120, "exact": True, "cut": True, "imported": True}],
        }))
        payload = rules.status_payload("seq", parsed, [], None, lambda e: None, None, 0.0, done_indices=set(), missing_indices={0})
        self.assertEqual(payload["boxes"][0]["status"], "missing")
        self.assertEqual(payload["missing"], 1)

    def test_timeline_api_rejects_imported_videos_feature(self):
        parsed = rules.parse(json.dumps({
            "version": 1,
            "requires": ["imported-videos-1"],
            "boxes": [{"id": "imp1", "frames": 120, "exact": True, "cut": True, "imported": True}],
        }))
        with self.assertRaises(APIError) as ctx:
            planning.validate_managed_timeline(parsed)
        self.assertEqual(ctx.exception.code, "unsupported_timeline")
        self.assertIn("imported videos", str(ctx.exception))
```

- [ ] **Step 2: Write failing JS tests in `tests/js/imported_videos_model.test.mjs`**

```javascript
import test from 'node:test';
import assert from 'node:assert/strict';
import * as model from '../../web/h3c_timeline_model.mjs';

test('imported-videos-1 feature flag round-trip and lifted max frames', () => {
  const state = model.emptyState();
  const idx = model.addImportedBox(state, { id: 'imp1', frames: 600, importName: 'real.mov' });
  assert.equal(idx, 0);
  assert.equal(model.isImported(state, 0), true);
  assert.equal(model.droppedFrames(state, 0), 0);
  assert.equal(model.boxProblem(state, 0, 39), '');
  assert.ok(model.requiredFeatures(state).includes('imported-videos-1'));
  const round = model.parseState(model.serializeState(state));
  assert.equal(round.boxes[0].imported, true);
  assert.equal(round.boxes[0].import_name, 'real.mov');
  assert.equal(round.boxes[0].frames, 600);
});

test('splitBox preserves imported metadata and commitClipEditsForRender clears imported on H3 regen', () => {
  const state = model.emptyState();
  model.addImportedBox(state, { id: 'imp1', frames: 200, importName: 'scene.mp4' });
  const rightIdx = model.splitBox(state, 0, 100, { sourceTake: '2026-12-05T09:00:00.000001' });
  assert.equal(state.boxes[rightIdx].imported, true);
  assert.equal(state.boxes[rightIdx].import_name, 'scene.mp4');
  model.commitClipEditsForRender(state, 0, 39);
  assert.equal(state.boxes[0].imported, undefined);
  assert.equal(state.boxes[0].import_name, undefined);
});
```

- [ ] **Step 3: Run both tests to verify they fail**

Run:
`node --test tests/js/imported_videos_model.test.mjs`
`C:\Users\ricar\ComfyUI\ComfyUI_windows_portable\python_embeded\python.exe -m unittest tests/python/test_imported_timeline_rules.py -v`
Expected: FAIL (`IMPORTED_VIDEOS_FEATURE` / `is_imported` / `addImportedBox` not defined).

- [ ] **Step 4: Implement `imported-videos-1` in `h3_continuity/timeline.py`, `h3_continuity/timeline_api/planning.py`, and `web/h3c_timeline_model.mjs`**

- In `h3_continuity/timeline.py`:
  - Add `IMPORTED_VIDEOS_FEATURE = "imported-videos-1"` to `REQUIRES` and `IMPORTED_MAX_FRAMES = 144000`.
  - Add `imported: list = field(default_factory=list)` and `import_name: list = field(default_factory=list)` to `Timeline`; parse boolean `imported` and string `import_name` per box in `parse()` (never on `Box` so native `layout_key()` is unchanged).
  - Add `is_imported(timeline, index) -> bool`.
  - Update `dropped_frames(timeline, index)` to return `0` when `is_imported(timeline, index)`.
  - Update `box_length(timeline, index, context)`: when `is_imported(timeline, index)`, allow `1 <= frames <= IMPORTED_MAX_FRAMES` (raising `_error(...)` if `> IMPORTED_MAX_FRAMES`) and return `(frames, 0)` (or `(frames, 0 if fresh else context)`).
  - Update `status_payload(..., missing_indices=())`: boxes in `missing_indices` get `{"id": box.id, "status": "missing"}`; add `"missing": len(missing_indices)` when non-zero (or always `int`); update summary message when `missing_indices` is non-empty (`"{n} imported clip(s) missing media"`).
- In `h3_continuity/timeline_api/planning.py`:
  - Extract/add check (matching `video-layers-1` at line 129) raising `APIError("unsupported_timeline", "H3 Timeline API: this Timeline has imported videos, which managed jobs can't render yet. Render it from the Studio.")` whenever `any(timeline.imported)`. Expose `validate_managed_timeline(parsed)` helper called by `plan()`.
- In `web/h3c_timeline_model.mjs`:
  - Export `IMPORTED_VIDEOS_FEATURE = 'imported-videos-1'`, `IMPORTED_MAX_FRAMES = 144000`, `isImported(state, index)`, and `addImportedBox(state, { id, frames, importName = '', start = null, track = null })`.
  - Add `IMPORTED_VIDEOS_FEATURE` to `OWN_FEATURES` and emit in `requiredFeatures(state)` when any box has `box.imported === true`.
  - Preserve `imported` and `import_name` in `parseState` / `serializeState`, and copy them to the right half in `splitBox`.
  - Update `droppedFrames`, `boxProblem`, and `validate` to allow `1..IMPORTED_MAX_FRAMES` for imported boxes with `droppedFrames === 0`.
  - Update `commitClipEditsForRender(state, index, context)` so even an untrimmed imported box (`box.imported === true`) clears `delete box.imported; delete box.import_name;` when committing for H3 regeneration (and checks `visible <= maxFrames(state)`).

- [ ] **Step 5: Run tests to verify they pass**

Run:
`node --test tests/js/imported_videos_model.test.mjs`
`C:\Users\ricar\ComfyUI\ComfyUI_windows_portable\python_embeded\python.exe -m unittest tests/python/test_imported_timeline_rules.py -v`
Expected: PASS.

- [ ] **Step 6: Commit**

```bash
git add h3_continuity/timeline.py h3_continuity/timeline_api/planning.py web/h3c_timeline_model.mjs tests/python/test_imported_timeline_rules.py tests/js/imported_videos_model.test.mjs
git commit -m "feat(timeline): add imported-videos-1 schema, lifted length cap, and JS model support"
```

---

### Task 2: Store Helpers & PyAV CPU Video Ingestion (`store.py` & `imported_videos.py`)

**Files:**
- Modify: `h3_continuity/store.py:160-235, 420-426`
- Create: `h3_continuity/imported_videos.py`
- Test: `tests/python/test_imported_videos_ingest.py`

**Interfaces:**
- Consumes: `store.free_stem`, `store.load_manifest`, `store.write_manifest`, `store.save_last_frame`, `media._add_video_stream`, `media._add_audio_stream`, `media._mux_audio`, `media.video_stream_color_space`, `timing.FPS`, `timing.sample_at_frame`
- Produces (`h3_continuity.store`):
  - `has_segment_latents(folder: str, entry: dict) -> bool` (`False` for imported entries)
  - `has_segment_media(folder: str, entry: dict) -> bool`
  - `save_imported_segment(folder: str, entry: dict, waveform: torch.Tensor | None) -> str`
- Produces (`h3_continuity.imported_videos`):
  - `IMPORT_MAX_BYTES = 2 * 1024 * 1024 * 1024`
  - `recommended_timeline_size(width: int, height: int, max_long_edge: int = 1344) -> tuple[int, int]`
  - `probe_video(path: str) -> dict`
  - `ingest_video(folder: str, source_path: str, box_id: str, source_name: str, *, seed: int = 0, crf: int = 18, preset: str = "veryfast") -> dict`
  - `latent_cache_path(seq_folder: str, created: str, width: int, height: int) -> str`
  - `load_cached_latents(seq_folder: str, entry: dict, width: int, height: int) -> tuple[torch.Tensor, torch.Tensor, int] | None`
  - `save_cached_latents(seq_folder: str, entry: dict, width: int, height: int, video: torch.Tensor, audio: torch.Tensor, padded_frames: int) -> str`

- [ ] **Step 1: Write failing tests in `tests/python/test_imported_videos_ingest.py`**

Include synthetic PyAV helpers that create real temporary videos (zero external fixtures):
1. `test_recommended_timeline_size_aspect_ratios`: asserts `(1920, 1080) -> (1344, 768)`, `(1080, 1920) -> (768, 1344)`, `(1024, 1024) -> (1024, 1024)`, `(720, 1280) -> (736, 1280)` (all multiples of 32).
2. `test_ingest_clean_24fps_mp4_fast_copy_with_audio`: generates a clean 48-frame 24fps H.264 MP4 (`max_b_frames=0`) with 48kHz stereo sine audio, ingests it, asserts `normalized == False`, `frames == 48`, `store.has_segment_latents == False`, `store.has_segment_media == True`, `_last.png` exists, `store.load_waveform` returns `[2, ~96000]` float32 tensor, `entry["timeline"]["seed"] == seed`, and `manifest["segments"]` has 1 entry.
3. `test_ingest_rotated_vfr_bframe_video`: generates a 30fps MP4 with display rotation metadata (`90` degrees) and uneven PTS spacing + B-frames (or non-24fps rate + odd dims `321×241`), ingests it, asserts `normalized == True`, upright swapped dimensions (even width/height), `video["fps"] == 24`, `max_b_frames == 0`, exact 24fps frame count matching duration.
4. `test_ingest_silent_video`: generates a silent 24fps MP4 (no audio stream), ingests it, asserts `has_audio == False`, `audio_sample_rate` is `None`, `<stem>.safetensors` exists and `store.load_waveform(...) is None`, `takes.read_entry(...)` reads `"h3c"` metadata cleanly.
5. `test_ingest_rejects_corrupt_or_non_video_file`: passes plain text bytes, asserts `ValueError` and zero leftover temp files in sequence folder.
6. `test_ingest_unique_created_timestamps_and_relink_replaces_box_id`: ingests two files back-to-back for different `box_id`s (asserts distinct `created` strings), then ingests a replacement with an existing `box_id` (asserts prior segment archived into `takes/` and manifest holds new entry for `box_id`).
7. `test_latent_cache_roundtrip_keeps_segment_safetensors_immutable`: saves & loads cached `(video, audio, padded_frames)` in `.latent_cache/`, asserts `<stem>.safetensors` mtime & size are completely unchanged.

- [ ] **Step 2: Run tests to verify they fail**

Run: `C:\Users\ricar\ComfyUI\ComfyUI_windows_portable\python_embeded\python.exe -m unittest tests/python/test_imported_videos_ingest.py -v`
Expected: FAIL (`ImportError: cannot import name 'imported_videos'`).

- [ ] **Step 3: Implement `store.py` helpers and `h3_continuity/imported_videos.py`**

- In `h3_continuity/store.py`:
  - Update `has_segment_latents(folder, entry)`: if `isinstance(entry, dict) and entry.get("imported")`: return `False`; else `os.path.exists(_latent_path(folder, entry))`.
  - Add `has_segment_media(folder, entry)`: returns `False` if not dict or missing `video.file` on disk; returns `True` if `has_segment_latents(folder, entry)` OR (`entry.get("imported")` and `os.path.exists(_latent_path(folder, entry))`).
  - Add `save_imported_segment(folder, entry, waveform)`: writes `{"waveform": waveform.float().contiguous().cpu()}` when `waveform is not None` else `{"_imported": torch.empty(0, dtype=torch.uint8)}` atomically via temp file + `_replace_with_retry` with `metadata={"h3c": json.dumps(entry)}`.
- Create `h3_continuity/imported_videos.py`:
  - Implement `recommended_timeline_size(width, height, max_long_edge=1344)`: scale down preserving aspect ratio if `max(width, height) > max_long_edge`, snap both dimensions to nearest multiple of 32 clamped to `[32, 16384]`.
  - Implement `probe_video(path)`: inspect stream dimensions, rotation (`side_data` display matrix + `metadata.get("rotate")`), codec, color space, average/guessed fps, packet scan for B-frames (`pts != dts`), VFR check (PTS delta variance > 2%), audio stream presence, and `fast_copy_eligible` (MP4/MOV container, `h264`/`hevc`, rotation == 0, CFR at 24/48/72fps, 0 B-frames, even dimensions).
  - Implement `ingest_video(...)`:
    - Fast-copy path copies the video into `<stem>.mp4` cleanly (via atomic temp replace) and decodes audio waveform (if present) + last frame thumbnail via PyAV.
    - Normalize path decodes video frames via PyAV, applies rotation (`np.rot90`), maps PTS timestamps onto exact 24fps CFR frame indices (`round(pts_sec * 24)` / nearest PTS per 24fps tick so VFR stays synced), pads odd dims by 1 edge pixel, writes CFR 24fps MP4 (`max_b_frames=0`, `crf=crf`, `preset=preset`, HEVC Main10 for HDR else H.264), and muxes extracted PCM audio (if present).
    - Generates monotonic microsecond `created` timestamp (`datetime.now().isoformat(timespec="microseconds")`, nudged if colliding with any existing entry).
    - Under `continuity.sequence_lock(folder)`: if `box_id` already has a segment in `manifest["segments"]`, archives it via `store.archive_box(...)` (supports **Relink video** cleanly!); picks `store.free_stem(...)`, writes `<stem>.mp4`, `<stem>_last.png`, and immutable `<stem>.safetensors`, appends entry with `imported: True`, `has_latents: False`, `timeline: {"box": box_id, "seed": seed, "imported": True, "source_name": source_name}`, writes `manifest.json`.
  - Implement `.latent_cache/` helpers (`latent_cache_path`, `load_cached_latents`, `save_cached_latents`) using `hashlib.sha1(created.encode()).hexdigest()[:16]` and atomic temp write + `_replace_with_retry`.

- [ ] **Step 4: Run tests to verify they pass**

Run: `C:\Users\ricar\ComfyUI\ComfyUI_windows_portable\python_embeded\python.exe -m unittest tests/python/test_imported_videos_ingest.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add h3_continuity/store.py h3_continuity/imported_videos.py tests/python/test_imported_videos_ingest.py
git commit -m "feat(ingest): add PyAV CPU video import, normalization, and immutable segment storage"
```

---

### Task 3: Streaming HTTP Endpoint (`POST /h3c/timeline/import-video`) & Status / Missing-Media Lifecycle

**Files:**
- Modify: `h3_continuity/routes.py:155-265, 1110-1140`
- Modify: `h3_continuity/timeline_node.py:210-360, 755-795, 1349-1380, 2050-2075`
- Test: `tests/python/test_imported_videos_route_status.py`

**Interfaces:**
- Consumes: `imported_videos.ingest_video`, `imported_videos.recommended_timeline_size`, `store.has_segment_media`, `rules.is_imported`, `rules.status_payload(..., missing_indices=...)`
- Produces:
  - HTTP route `POST /h3c/timeline/import-video` (`IMPORT_VIDEO_ROUTE`)
  - Status payload box fields: `status` in `{"done", "outdated", "next", "pending", "missing"}`, plus `"imported": True`, `"source_name": str`, `"recommended_size": [w, h]` on imported boxes.

- [ ] **Step 1: Write failing tests in `tests/python/test_imported_videos_route_status.py`**

1. `test_import_video_route_streams_multipart_and_returns_metadata`: builds an aiohttp mock/test request with multipart fields (`sequence`, `box_id`, `seed`, `video` streamed in chunks), calls `routes.timeline_import_video(request)`, asserts HTTP 200 JSON with `ok: True`, `box_id`, `frames`, `width`, `height`, `fps`, `thumb`, `recommended_size`.
2. `test_imported_clip_stays_done_across_prompt_and_resolution_changes`: ingests a clip, queries `timeline_node.request_status` with changed prompt, changed seed, and changed `(width, height)` / `context_frames`; asserts `boxes[0]["status"] == "done"`, `boxes[0]["imported"] == True`, `next is None` (never outdated, never queued).
3. `test_missing_imported_media_status_and_relink`: creates Timeline JSON with `imported: true` box `imp1` and a native unrendered box `gen2` in an empty sequence folder (simulating JSON-only project import):
   - Asserts `boxes[0]["status"] == "missing"`, `boxes[1]["status"] == "next"`, `next == 2` (`Render remaining` skips `imp1` and targets `gen2`!).
   - Asserts direct `render_box = 1` execution raises clear error mentioning relinking video.
   - Calls `ingest_video` with `box_id="imp1"` (Relink), re-queries status, asserts `boxes[0]["status"] == "done"`.
4. `test_continue_after_imported_clip_does_not_fail_missing_latents_guard`: asserts status & plan allow box 2 (`cut: False`) to continue from imported box 1 (`frames >= context_frames`).

- [ ] **Step 2: Run tests to verify they fail**

Run: `C:\Users\ricar\ComfyUI\ComfyUI_windows_portable\python_embeded\python.exe -m unittest tests/python/test_imported_videos_route_status.py -v`
Expected: FAIL (`timeline_import_video` not defined / status reports `next` instead of `missing` or `outdated`).

- [ ] **Step 3: Implement streaming upload route and status lifecycle**

- In `h3_continuity/routes.py`:
  - Add `IMPORT_VIDEO_ROUTE = "/h3c/timeline/import-video"` and register it in `register()`.
  - Implement `async def timeline_import_video(request)`:
    - Verify `multipart/form-data`, iterate `await request.multipart()`, read small text fields (`sequence`, `box_id`, `filename`, `seed`), stream `video` field in `1024 * 1024` byte chunks via `await field.read_chunk(1024 * 1024)` into a temp file (enforcing `imported_videos.IMPORT_MAX_BYTES`, deleting temp file in `finally`).
    - Validate `sequence` via `store.validate_name` and `box_id` non-empty safe id.
    - Run `imported_videos.ingest_video` on `_SEQUENCE_EXECUTOR`, attach `_view(name, ...)` thumbnail URL, return HTTP 200 JSON (or HTTP 400 `{ok: False, error}` on `ValueError`/`OSError`).
- In `h3_continuity/timeline_node.py`:
  - In `box_problem()`: if `entry.get("imported") or (entry.get("timeline") or {}).get("imported")`: return `None` if `store.has_segment_media(files or folder, entry)` else `("files", "Imported video file is missing — relink or re-import video.")`.
  - In `_status()` and `_needs_materialize_write()`:
    - Compute `missing = {i for i in range(count) if rules.is_imported(parsed, i) and i not in done and i not in kept}` (also catch `source_take` imported clips whose take file is gone).
    - Exclude `missing` from `next_index` (`i not in done and i not in kept and i not in missing`).
    - Pass `missing_indices=missing` to `rules.status_payload(...)`; populate `reason = "Imported video file is missing — relink or re-import video."` on missing items, and `imported: True`, `source_name`, `recommended_size` on imported items.
    - Block `complete` when `missing` is non-empty and set clear `export_error` naming missing imported clip(s).
  - In `H3C_Timeline.execute()`:
    - If target `next_index` is an imported box with missing media, raise `ValueError("H3 Timeline: clip N is an imported video whose file is missing; relink the video or clear/regenerate it.")`.
    - At line 2059 (continuation check for `previous`): allow `previous` when `store.has_segment_media(folder, previous)` and `previous.get("imported")` (no longer require `has_segment_latents` on imported predecessors).

- [ ] **Step 4: Run tests to verify they pass**

Run: `C:\Users\ricar\ComfyUI\ComfyUI_windows_portable\python_embeded\python.exe -m unittest tests/python/test_imported_videos_route_status.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add h3_continuity/routes.py h3_continuity/timeline_node.py tests/python/test_imported_videos_route_status.py
git commit -m "feat(routes,status): add streaming video import endpoint and missing-media lifecycle"
```

---

### Task 4: Lazy On-Demand VAE Encoding for AI Patches, Continue, Bridges, Visual Memory & Protection

**Files:**
- Modify: `h3_continuity/imported_videos.py`
- Modify: `h3_continuity/timeline_node.py:920-1330, 2268-2350, 2566-2720`
- Modify: `h3_continuity/nodes.py:840-1120`
- Modify: `h3_continuity/visual_memory.py:19-115`
- Modify: `h3_continuity/protection.py:155-245`
- Test: `tests/python/test_imported_videos_ai_ops.py`

**Interfaces:**
- Consumes: `imported_videos.load_cached_latents`, `imported_videos.save_cached_latents`, `media._picks`, `media._frame_to_rgb`, `media.fit_frame_count`, `patches.compute_window`, `patches.compute_audio_tick_window`
- Produces (`h3_continuity.imported_videos`):
  - `encode_clip_window(folder: str, entry: dict, start_frame: int, frame_count: int, width: int, height: int, vae, audio_vae=None, *, carry_audio: bool = True) -> tuple[torch.Tensor, torch.Tensor, int]`
  - `resolve_visual_patch_latents(seq_folder: str, base_dir: str, base_entry: dict, width: int, height: int, vae, audio_vae, *, in_frame: int, out_frame: int, exit_mode: str, carry_budget: int, max_frames: int, carry_audio: bool = True) -> tuple[torch.Tensor, torch.Tensor, patches.PatchWindow, bool]`
  - `resolve_audio_patch_latents(seq_folder: str, base_dir: str, base_entry: dict, width: int, height: int, vae, audio_vae, *, in_frame: int, out_frame: int, max_frames: int) -> tuple[torch.Tensor, torch.Tensor, patches.AudioPatchWindow, bool]`

- [ ] **Step 1: Write failing tests in `tests/python/test_imported_videos_ai_ops.py`**

Create lightweight deterministic CPU `FakeVideoVAE` (encodes `[T, H, W, 3]` -> `[1, 24, tokens_for_frames(T), H//16, W//16]`, counts encode calls) and `FakeAudioVAE` (`audio_sample_rate = 32000`, encodes `[1, L, 2]` -> `[1, 32, 2, ticks]`, decodes back to waveform):
1. `test_short_imported_clip_visual_patch_caches_latents_by_resolution`: ingests 96f imported clip (`<= 362f`), calls `resolve_visual_patch_latents` at `640×384` twice (asserts `vae.encode` called ONCE and second call hits `.latent_cache/`, `window.is_full_clip == True`), then calls at `512×288` (asserts cache miss + new cache file, original cache untouched, `<stem>.safetensors` untouched).
2. `test_long_imported_clip_windowed_visual_and_audio_patch`: ingests 600f imported clip (`> 362f`) with audio, calls `resolve_visual_patch_latents` on `[250, 296)` and `resolve_audio_patch_latents` on `[250, 296)`:
   - Asserts `window.is_full_clip == False`, `vae.encode` received ONLY `<= 160` frames (never 600!), zero `.latent_cache` written.
   - Calls `SaveSegment._save_audio_patch` with the windowed audio latent on the 600f imported clip (no base `.safetensors` video/audio latents), asserts `patch@<id>.safetensors` and spliced waveform saved cleanly without error.
3. `test_ai_audio_patch_on_silent_imported_clip`: ingests silent 96f imported clip, runs `resolve_audio_patch_latents` + `SaveSegment._save_audio_patch`, asserts brand-new audio waveform is saved cleanly onto the silent clip.
4. `test_continue_and_bridge_edge_encode_only_tail_or_head_of_imported_clip`: ingests two 120f imported clips, invokes `_resolve_continuation_tail` (`context=39`) and `_resolve_bridge_edge` (`edge_frames=39`, `side="before"` and `"after"`), asserts `vae.encode` receives exactly 39 frames (not full 120f and no `stack@*.mp4` built).
5. `test_visual_memory_loads_5f_window_lazily_from_imported_clip`: ingests 120f imported clip, calls `visual_memory.records(...)` and `visual_memory.load(..., vae=fake_vae, width=640, height=384)`, asserts returned tensor shape `(1, 24, 2, 24, 40)` (2 tokens = 5 frames).
6. `test_protection_skips_gracefully_for_latentless_imported_root`: asserts `protection.source_info(...)` returns `status == "skip"` instead of raising when root is an imported clip without native `.safetensors` latents.

- [ ] **Step 2: Run tests to verify they fail**

Run: `C:\Users\ricar\ComfyUI\ComfyUI_windows_portable\python_embeded\python.exe -m unittest tests/python/test_imported_videos_ai_ops.py -v`
Expected: FAIL (`encode_clip_window` not defined / `missing saved latents`).

- [ ] **Step 3: Implement lazy VAE encoding and wire into `timeline_node.py`, `nodes.py`, `visual_memory.py`, and `protection.py`**

- In `h3_continuity/imported_videos.py`:
  - Implement `encode_clip_window(...)`: computes `grid_frames` (`5` if `frame_count <= 5` else `rules.generated_frames(frame_count, fresh=True)`), decodes `[start_frame, start_frame + frame_count)` at 24fps via PyAV + `media._picks` + `media._frame_to_rgb` at `(width, height)`, pads via `media.fit_frame_count`, runs `vae.encode(padded)`, and encodes aligned PCM waveform via `audio_vae.encode(...)` (resampling to `audio_vae.audio_sample_rate`, stereo 2ch) when `carry_audio=True` and waveform exists (or returns zero stereo audio latent for silent clips / `carry_audio=False`). Raise clear error if `vae is None` or (when audio exists & `carry_audio=True`) `audio_vae is None`.
  - Implement `resolve_visual_patch_latents(...)`:
    - For `played <= patches.MAX_FRAMES`: check `load_cached_latents(seq_folder, base_entry, width, height)`, else encode `[0, played)` and `save_cached_latents(...)`; compute `PatchWindow` with `rendered_frames = grid_frames, context_frames = 0`.
    - For `played > patches.MAX_FRAMES`: compute `PatchWindow` with `rendered_frames = played, context_frames = 0` (`is_full_clip = False`), encode ONLY `[window.output_start_l, window.output_end_l)` via `encode_clip_window(...)`.
  - Implement `resolve_audio_patch_latents(...)`:
    - For `played <= patches.MAX_FRAMES`: reuse `.latent_cache/` (encoding `[0, played)` on miss); compute `AudioPatchWindow` on `grid_frames`.
    - For `played > patches.MAX_FRAMES`: compute `AudioPatchWindow` using `total_audio_ticks = timing.ticks_for_frames(played)` (`is_full_clip = False`), encode ONLY `[win.output_start_l, win.output_end_l)` via `encode_clip_window(...)`.
- In `h3_continuity/timeline_node.py`:
  - Update `_render_ai_chunk_patch` & `_render_audio_patch` (and `_render_keyframe_chunk_patch` which delegates to `_render_ai_chunk_patch`): when `base_entry.get("imported")` or `not store.has_segment_latents(base_dir, base_entry)`, call `imported_videos.resolve_visual_patch_latents` / `resolve_audio_patch_latents` instead of failing on missing latents or resolution mismatch. Record `base_played = store.played_frames(base_entry)` in `segment.patch_meta` so `SaveSegment` trims any padded full-clip visual decode back to `base_played`.
  - Update `_resolve_continuation_tail` and `_resolve_bridge_edge`: when `base_entry.get("imported")` and unedited (no freeze/layers/tail-or-edge patches), call `imported_videos.encode_clip_window(...)` directly on `[trim_end - context, trim_end)` or `[trim_in, trim_in + edge_frames)` (with `guide = frames_t[-1:]` for continuation) without building `stack@<id>.mp4`.
  - Pass `vae=vae, width=width, height=height` into `visual_memory.load(...)` call sites in `timeline_node.py`.
- In `h3_continuity/nodes.py`:
  - In `SaveSegment._save_patch` (visual/keyframe): when `patch_meta.get("base_played")` is set and `is_full_clip` is True, trim decoded frames to `base_played` frames before saving `patch@<id>.mp4` so padded grid frames (`124` vs `120`) never leak into playback.
  - In `SaveSegment._save_audio_patch`: when `not store.has_segment_latents(base_dir, base_entry)` (windowed audio patch on `> 362f` imported clip, or imported clip with cached latents in `.latent_cache/`), skip `store.load_segment_latents(base_dir, base_entry)`, validate tick bounds against `audio_window`, splice decoded `new_wave` into `base_wave` (loaded via `store.load_waveform(base_dir, base_entry)` or synthesized zeros for silent clip), save `patch@<id>.safetensors` with the windowed `(video_latent, audio_latent)` + full spliced `waveform`, and stream-copy base MP4 with spliced audio!
- In `h3_continuity/visual_memory.py`:
  - In `records()`: accept `store.has_segment_media(entry_dir, entry)` for imported entries; skip `latent_width`/`latent_height` mismatch error when `entry.get("imported")` (since lazy encode matches `(width, height)`).
  - In `load(folder, entries, records, layer_entries=None, *, vae=None, width=None, height=None)`: if `entry.get("imported")` or `not store.has_segment_latents(entry_dir, entry)`, lazily encode `[record["frame"], record["frame"] + want_frames)` via `imported_videos.encode_clip_window(..., carry_audio=False)` (capping `whole` at `rules.MAX_FRAMES` and raising clear error if `vae is None`).
- In `h3_continuity/protection.py`:
  - In `source_info()`: if `source.get("imported") or not store.has_segment_latents(folder, source)` (or pass `folder` / check `source.get("imported")`), return `dict(status='skip', reason='Imported clip root has no native H3 latents; protection skipped.')` instead of crashing later in `load_video_window`.

- [ ] **Step 4: Run tests to verify they pass**

Run: `C:\Users\ricar\ComfyUI\ComfyUI_windows_portable\python_embeded\python.exe -m unittest tests/python/test_imported_videos_ai_ops.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add h3_continuity/imported_videos.py h3_continuity/timeline_node.py h3_continuity/nodes.py h3_continuity/visual_memory.py h3_continuity/protection.py tests/python/test_imported_videos_ai_ops.py
git commit -m "feat(ai): add lazy windowed and cached VAE encoding for imported clips"
```

---

### Task 5: Stacks, Track Export, Takes, Flatten & Project Store Integration

**Files:**
- Modify: `h3_continuity/stacks.py:880-920`
- Modify: `h3_continuity/track_output.py:190-200`
- Modify: `h3_continuity/takes.py:170-180, 298-345, 500-545, 615-720`
- Modify: `h3_continuity/flatten.py:29-55`
- Modify: `h3_continuity/patches.py:695-755`
- Modify: `h3_continuity/project_store.py:510-525, 1180-1260` (duplicate sequence copy)
- Test: `tests/python/test_imported_videos_integration.py`

**Interfaces:**
- Consumes: `store.has_segment_media`, `imported_videos.ingest_video`, `rules.is_imported`
- Produces:
  - `takes.use(body)` returns `{"ok": True, "box_patch": {"imported": bool, "import_name": str | None, "frames": int, "exact": bool}}` when switching to/from an imported take.
  - `takes._listed(...)` includes `"imported": True, "source_name": str` for imported takes.

- [ ] **Step 1: Write failing tests in `tests/python/test_imported_videos_integration.py`**

1. `test_stacks_scales_mismatched_resolution_patch_back_to_imported_base_size`: creates a `640×360` imported clip and a `320×192` single-pass unfaded full-clip AI patch, builds stack via `stacks.ensure_clip_stack`, asserts stack video dimensions are `(640, 360)` (did NOT stream-copy `320×192`).
2. `test_track_output_mixed_orientation_uses_smallest_area_tuple`: builds a tracks-mode export with one `640×360` (16:9) clip and one `360×640` (9:16) clip, asserts output video is `640×360` or `360×640` (smallest area tuple, NOT `360×360` stretched square).
3. `test_takes_switch_between_native_and_imported_returns_box_patch`: ingests an imported 120f clip, archives it into `takes/` (simulating H3 regeneration of a 90f native clip), calls `takes.listing` (asserts imported take listed with `fit == ""` and `imported == True`, and `joins()` does not crash even if box 2 continues from box 1), then calls `takes.use` to restore the imported take, asserts `ok == True` and `box_patch == {"imported": True, "import_name": ..., "frames": 120, "exact": True}`.
4. `test_flatten_eligibility_and_state_clearing_for_imported_clips`: asserts a 120f patched imported clip is eligible for `"gpu"` flatten (`blocked == False`) and `_apply_flattened_box_state` clears `imported[0] = False, import_name[0] = ""`; asserts a 600f imported clip returns `blocked == True` with message mentioning splitting/trimming to `<= 362` frames.
5. `test_project_store_checkpoint_restore_and_duplicate_skip_latent_cache`: creates a project with an imported clip + a `.latent_cache/` file, saves a checkpoint, verifies `_entry_files_present` returns `True`, restores checkpoint cleanly, and runs `duplicate_project` verifying imported media is copied while `.latent_cache/` is omitted.

- [ ] **Step 2: Run tests to verify they fail**

Run: `C:\Users\ricar\ComfyUI\ComfyUI_windows_portable\python_embeded\python.exe -m unittest tests/python/test_imported_videos_integration.py -v`
Expected: FAIL.

- [ ] **Step 3: Implement fixes across `stacks.py`, `track_output.py`, `takes.py`, `flatten.py`, `patches.py`, and `project_store.py`**

- In `h3_continuity/stacks.py`:
  - Around line 901: check `patch_size == main_size` (`(patch_video.get("width"), patch_video.get("height")) == (main_video.get("width"), main_video.get("height"))`) before taking the `fast` stream-copy branch; if sizes differ, fall through to the YUV compositor which resizes the patch to `main`'s `(width, height)`.
- In `h3_continuity/track_output.py`:
  - Replace lines 194-195 (`width = min(...)`, `height = min(...)`) with `width, height = min((s[2:4] for s in sig_by_id.values()), key=lambda p: p[0] * p[1], default=(256, 144))`.
- In `h3_continuity/takes.py`:
  - Update `_files(directory, entry)` to return `store.has_segment_media(directory, entry)`.
  - Update `box_fit(sequence, index, take)`: for `entry.get("imported")`: skip `seed`/`index`/`layout`/`settings` rejection (check `_files` + `joins` only).
  - Update `joins(sequence, index, directory, entry)`: guard `store.has_segment_latents(directory, entry)` and `store.has_segment_latents(sequence.folder, before/after)` so latentless imported takes never call `store.load_video_edge` (skip latent cosine comparison when either side is imported/latentless).
  - Update `_listed(...)` and `_in_use(...)`: include `"imported": True, "source_name": entry.get("source_name") or ""` when `entry.get("imported")`.
  - Update `use(body)`: allow switching to an imported take without requiring seed match when `target_entry.get("imported")`, and when either the incoming take OR the replaced take is imported, include `"box_patch": {"imported": bool(incoming.get("imported")), "import_name": incoming.get("source_name") if incoming.get("imported") else None, "frames": store.played_frames(incoming), "exact": True if incoming.get("imported") else None}` in the returned JSON!
- In `h3_continuity/flatten.py` & `h3_continuity/patches.py`:
  - In `flatten._apply_flattened_box_state(timeline, index, out_played)`: if `index < len(timeline.imported)`: `timeline.imported[index] = False`; if `index < len(timeline.import_name)`: `timeline.import_name[index] = ""`.
  - In `patches.flatten_eligibility(...)`: if `base_entry.get("imported")` (no native `.safetensors` latents): return `FlattenEligibility(mode="gpu", reason="...", needs_audio_vae=bool(base_entry.get("audio_sample_rate")), blocked=visible > max_frames)` with clear blocked message when `visible > max_frames`.
- In `h3_continuity/project_store.py`:
  - Update `_entry_files_present(directory, entry)` to check `store.has_segment_media(directory, entry)`.
  - In sequence directory copy helper used by `duplicate_project`, pass `ignore=shutil.ignore_patterns(".latent_cache")` (or skip `.latent_cache` directory).

- [ ] **Step 4: Run tests to verify they pass**

Run: `C:\Users\ricar\ComfyUI\ComfyUI_windows_portable\python_embeded\python.exe -m unittest tests/python/test_imported_videos_integration.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add h3_continuity/stacks.py h3_continuity/track_output.py h3_continuity/takes.py h3_continuity/flatten.py h3_continuity/patches.py h3_continuity/project_store.py tests/python/test_imported_videos_integration.py
git commit -m "feat(integration): support imported clips in stacks, tracks export, takes, flatten, and checkpoints"
```

---

### Task 6: Studio Frontend Multi-Video Import, Drag-and-Drop, Badges, Relink & Match Timeline Size

**Files:**
- Modify: `web/h3c_timeline.js:295-345, 1850-1910`
- Modify: `web/h3c_timeline_editor.mjs`
- Modify: `web/h3c_track_editor.mjs`
- Modify: `web/h3c_studio.mjs`
- Modify: `web/h3c_takes.mjs:555-600`
- Test: `tests/js/imported_videos_ui.test.mjs`

**Interfaces:**
- Consumes: `POST /h3c/timeline/import-video`, `model.addImportedBox`, `model.isImported`, `model.commitClipEditsForRender`, `status.boxes[].{status, imported, source_name, recommended_size, video}`, `takes.use` response `box_patch`
- Produces:
  - `host.importVideo(file, { boxId, seed }) -> Promise<ImportResult>`
  - `host.setSize(width, height) -> boolean`
  - Pure testable helpers exported from `web/h3c_timeline_editor.mjs` (or a small helper module `web/h3c_video_import.mjs` to keep `h3c_timeline_editor.mjs` clean!):
    - `isVideoFile(file) -> boolean`
    - `sortImportFiles(files) -> File[]` (natural filename order)
    - `aspectMismatch(clipW, clipH, tlW, tlH) -> { mismatched: boolean, orientationDiffers: boolean, label: string }`
    - `importVideoBatch(files, { state, host, trackId, relinkIndex, onProgress }) -> Promise<{ imported: number[], failed: { name: string, error: string }[], firstMismatch: object | null }>`

- [ ] **Step 1: Write failing JS tests in `tests/js/imported_videos_ui.test.mjs`**

1. `test_sort_and_filter_video_files`: verifies `isVideoFile` accepts `.mp4`, `.mov`, `.webm`, `.mkv`, `.m4v`, `.avi` and `video/*` MIME, rejects `.png`, `.wav`, `.json`; `sortImportFiles` orders `clip2.mp4` before `clip10.mp4`.
2. `test_import_video_batch_sequential_and_partial_failure`: mocks `host.importVideo` where file 2 of 3 fails; asserts files 1 & 3 are added as `imported: true, exact: true, cut: true` boxes in order, `failed` reports file 2's name & error, and tracks-mode batch places clips consecutively without overlap on `trackId`.
3. `test_ui_missing_imported_clip_relink`: runs `importVideoBatch` with `relinkIndex: 0` on an existing `imported: true` box `imp1`, asserts it reuses `boxId: 'imp1'`, updates `frames` and `import_name` in place without creating a duplicate box.
4. `test_aspect_mismatch_detection_and_match_timeline_size`: verifies `aspectMismatch(1080, 1920, 1344, 768)` flags `mismatched: true, orientationDiffers: true`, while `(1344, 768)` vs `(1344, 768)` returns `mismatched: false`.
5. `test_takes_ui_applies_box_patch_on_use`: verifies helper applying `box_patch` (`{imported: true, import_name: 'a.mov', frames: 120, exact: true}` and `{imported: false, import_name: null, frames: 90, exact: null}`) updates the box state cleanly and recomputes `requires`.

- [ ] **Step 2: Run test to verify it fails**

Run: `node --test tests/js/imported_videos_ui.test.mjs`
Expected: FAIL (`h3c_video_import.mjs` does not exist).

- [ ] **Step 3: Create `web/h3c_video_import.mjs` and integrate into `h3c_timeline.js`, `h3c_timeline_editor.mjs`, `h3c_track_editor.mjs`, `h3c_studio.mjs`, and `h3c_takes.mjs`**

- Create `web/h3c_video_import.mjs` with `isVideoFile`, `sortImportFiles`, `aspectMismatch`, `importVideoBatch`, and `applyTakeBoxPatch` (focused, pure ES module imported by editor/studio/takes).
- In `web/h3c_timeline.js`:
  - Add `importVideo(file, { boxId, seed })`: builds `FormData` (`sequence: this.sequenceName()`, `box_id: boxId`, `filename: file.name`, `seed: String(seed ?? 0)`, `video: file`), `POST /h3c/timeline/import-video`, parses JSON, throws descriptive error on failure.
  - Add `setSize(width, height)`: updates the Timeline node's `width` and `height` widgets cleanly and triggers status refresh.
  - Wire both onto `this.host` object.
- In `web/h3c_timeline_editor.mjs` & `web/h3c_track_editor.mjs`:
  - Add **Import videos** button (`+ Import`) next to **+ Clip** (using `decorateIcon(..., 'upload', 'Import videos')`) + hidden `<input type="file" multiple accept="video/*,.mp4,.mov,.webm,.mkv,.m4v,.avi">`.
  - Update empty-timeline / empty-track hints to mention importing or dropping videos.
  - Add dragover/dragleave/drop handlers on the sequential track and individual video track rows for video files (`isVideoFile`), highlighting the drop target and calling `importVideoBatch` (recording one undoable history snapshot for the whole batch and showing inline progress text `"Importing 2 of 5: ..."`).
  - Render `Imported` badge on imported clip tiles; handle `status === 'missing'` visual styling (dashed/amber state + `"Missing video"` label + one-click **Relink video** button in Clip panel & tile).
  - In Clip panel:
    - Show `Imported · <import_name> · <W>×<H>` badge and read-only `Frames` display while imported.
    - Label the whole-clip render button `"Regenerate with H3"` for imported clips (tooltip `"Generates a new H3 clip and archives the imported video in Takes"`; disabled with clear reason if `visibleFrames > maxFrames`).
    - Enable inline `[In, Out]` editing, Split (`S`), Trim, Freeze, Bridges, and Continue identically to rendered clips (`isRenderedStatus` treats `status === 'done'` as rendered, which imported clips already have!).
- In `web/h3c_studio.mjs`:
  - Show compact non-blocking **Match Timeline size (`W×H`)** notice & button in Clip header / Patch Inspector when `aspectMismatch(...)` is true, and a prominent non-blocking banner right above the Timeline when the user drops mismatched-orientation footage onto a previously empty Timeline.
- In `web/h3c_takes.mjs`:
  - Render imported takes with `"Imported · <source_name>"` badge instead of seed-only text.
  - In `use()`: apply `applyTakeBoxPatch(box, result.box_patch)` when the server returns `box_patch`, commit Timeline edit, and refresh status.
- Run `node tools/module_versions.mjs --write` so all `?v=` import cache tags stay in sync!

- [ ] **Step 4: Run JS tests & module version check**

Run:
`node --test tests/js/imported_videos_ui.test.mjs`
`node tools/module_versions.mjs --check`
Expected: PASS (0 drift).

- [ ] **Step 5: Commit**

```bash
git add web/h3c_video_import.mjs web/h3c_timeline.js web/h3c_timeline_editor.mjs web/h3c_track_editor.mjs web/h3c_studio.mjs web/h3c_takes.mjs tests/js/imported_videos_ui.test.mjs
git commit -m "feat(web): add multi-video import UI, drag-and-drop, relink, and Match Timeline size"
```

---

### Task 7: End-to-End Verification & Final Regression Gate

**Files:**
- Check all touched files (`git status`, `git diff --check`)
- Run full JS + Python test suites

- [ ] **Step 1: Verify module versions have zero drift**

Run: `node tools/module_versions.mjs --check`
Expected: Exit code 0, zero drift.

- [ ] **Step 2: Run full test suite (all JS + all Python tests)**

Run: `node tests/run.mjs`
Expected: All JS and Python tests pass with 0 failures and 0 errors.

- [ ] **Step 3: Check git hygiene**

Run: `git diff --check` and `git status -sb`
Expected: Zero whitespace errors, clean working tree.
