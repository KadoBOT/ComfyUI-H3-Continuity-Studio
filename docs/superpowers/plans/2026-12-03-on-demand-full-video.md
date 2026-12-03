# On-Demand Full Video Joining & Fast Draft Preview Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Eliminate automatic full/preview/partial/track video re-encoding during rendering and Timeline editing by making movie joining strictly on-demand, with instant packet-copy `draft` previews on **Full video** click and explicit seam-blended `master` exports.

**Architecture:** Split movie joining into two qualities (`draft`: `blend_seams=False`, `preset="veryfast"`, packet-copy when formats match; `master`: `blend_seams=True`, `preset="medium"`). Keep `/h3c/timeline/status`, `H3SaveSegment` (Timeline runs), and `H3Timeline.finish()` free of automatic video joins, returning read-only cached video state plus a manifest-only `video_export` capability object; add `POST /h3c/timeline/video/build` to trigger background draft/master/partial/track builds on demand and wire Studio's **Full video**, **Export master**, **Play join**, and Bridges **Play region** buttons to it.

**Tech Stack:** Python 3 (PyAV, PyTorch, aiohttp, ComfyUI custom nodes, `unittest`), Vanilla ES Modules (`web/*.mjs`, `node:test`), MkDocs (`mkdocs build --strict`).

**Spec:** [docs/superpowers/specs/2026-12-03-on-demand-full-video-design.md](../specs/2026-12-03-on-demand-full-video-design.md)

## Global Constraints

- Zero automatic full, draft, so-far, partial, or track-output video joins during `/h3c/timeline/status`, Timeline `H3SaveSegment` saves, or `H3Timeline.finish()`.
- Legacy non-Timeline `H3 Sequence` / `H3 Continue` chains keep `write_full_video` behavior unchanged.
- Never write a non-seam-blended draft over `{name}_full.mp4` or downgrade an already-current master `{name}_full.mp4` to a draft.
- Never block `/h3c/timeline/status` on video decoding/encoding (`av.open()` is forbidden inside status) and never hold `sequence_lock(folder)` during PyAV encoding.
- Preserve existing master fingerprint prefix `"smallest-clip-size-1"` so already-cached `{name}_full.mp4` files stay valid; use `"fast-draft-1"` (omitting overlap sidecars) for draft builds.
- `GET /h3c/api/v1/projects/{id}` must never expose raw native `/view` descriptors; `timeline_api/artifacts.py` must continue delivering a verified seam-blended master `full_video`.
- Any edit to `web/` requires running `node tools/module_versions.mjs --write` before final verification.
- Python test runner: `$H3_PYTHON` (or Windows portable `~/ComfyUI/ComfyUI_windows_portable/python_embeded/python.exe`) with `python -m unittest discover -s <dir> -t . -p <pattern> -v`; full suite: `node tests/run.mjs`.

## Review Focus

1. **Concurrent `draft` + `master` build isolation:** Requesting `master` while a `draft` build is in flight (or clicking `Full video` twice rapidly) must run under independent single-flight keys, and a finishing `draft` must never overwrite or demote an already-recorded current `master`. → Pinned in Task 1.
2. **In-flight invalidation on concurrent edit/render:** Editing the Timeline or saving a new segment while an on-demand build is running must cause the finishing worker to discard its stale result under `sequence_lock` without writing a mismatched manifest record. → Pinned in Task 1 & Task 2.
3. **Manifest-matched formats whose PyAV `codec_context.extradata` differs:** Status optimistically reports `needs_master: False` without `av.open()`; if PyAV detects `copy=False` during a `draft` build, it must write `draft_video` (not promote to `full_video`), and subsequent status must flip cleanly to `needs_master: True`. → Pinned in Task 1 & Task 3.
4. **Windows `PermissionError` file lock during replacement:** Replacing `{name}_draft.mp4` or `{name}_full.mp4` while open in another process must fall back to a dated filename via `media._replace()`, record that filename in the manifest, and prune superseded files once unlocked. → Pinned in Task 1.
5. **User leaves `'full'` view while an on-demand build is in flight:** Clicking `Full video`, `Play join`, or Bridges `Play region` and switching back to `Clip take` before the build finishes must cancel pending auto-play / region seek so the finishing build never hijacks the viewer back to `'full'`. → Pinned in Task 6.

---

## File Structure

| File | Responsibility |
| --- | --- |
| `h3_continuity/media.py` | Add `preset="medium"` and optional `report=None` dict (`copy`, `blended_seams`) to `build_full_video()` and `_add_video_stream()`. |
| `h3_continuity/store.py` | Add `blend_seams=True` to `full_video_fingerprint()` and `current_full_video()`; support `"fast-draft-1"` draft fingerprints. |
| `h3_continuity/nodes.py` | Add `"draft"` to `VIDEO_KINDS`, quality/promotion handling in `rebuild_full_video()` / `_finish_full_video()`, remove auto-joins from Timeline saves, include `partial_video.wait()` in `wait_full_video()`. |
| `h3_continuity/partial_video.py` | Add `blend_seams` + `preset` to `build()`, plus non-blocking `start_build()`, `current()`, `state()`, `wait()`. |
| `h3_continuity/track_output.py` | Add `quality="master" | "draft"` to `fingerprint()`, `build()`, `ensure()`, plus read-only `state()`. |
| `h3_continuity/timeline_node.py` | Make status read-only for video joins with `include_cached_videos=True`, compute manifest-only `video_export`, stop auto-joining in `H3Timeline.finish()`, add `request_video_build()`. |
| `h3_continuity/takes.py` | Keep `takes.status()` read-only for movie joining (`materialize_video=False`) while preserving `store.align` and single-clip stacks. |
| `h3_continuity/routes.py` | Register `POST /h3c/timeline/video/build`. |
| `h3_continuity/timeline_api/{planning,service,artifacts}.py` | Keep v1 project status free of raw native `/view` descriptors; guarantee synchronous master materialization in `artifacts.py`. |
| `examples/external_timeline.py`, `tools/smoke.py`, `docs/EXTERNAL-TIMELINE.md` | Explicitly request `POST /h3c/timeline/video/build` (`quality: "master"`) and poll until ready. |
| `web/h3c_partial_video.mjs` | Extend `exportedVideo()` with `quality`, `masterReady`, `needsMaster`; add draft/unbuilt label & badge helpers. |
| `web/h3c_timeline.js` | Add `TimelineHost.buildVideo(quality)` and build-aware 15s safety polling. |
| `web/h3c_timeline_editor.mjs` | Wire `buildVideo()`, draft/master link titles, and unbuilt `joinPreviewRegion()` support for `Play join`. |
| `web/h3c_studio.mjs`, `web/h3c_bridges.mjs` | Enable **Full video** when `can_build`, add **Export master** button + draft/stale badges, keep default view `'take'`, support pending build+play/seek for **Full video**, **Play join**, and Bridges **Play region**. |
| `docs/TIMELINE-FULL-VIDEO.md` | Document on-demand draft previews, zero-seam promotion, and explicit master export. |

---

### Task 1: Media, Store & Nodes Quality Tiers (`draft` vs `master`, Promotion, No Save Auto-Joins)

**Files:**
- Modify: `h3_continuity/media.py:137-151,532-694`
- Modify: `h3_continuity/store.py:76-115`
- Modify: `h3_continuity/nodes.py:538-674,946-1139`
- Create: `tests/python/test_on_demand_video_core.py`

**Interfaces:**
- Consumes: existing `media.build_full_video`, `store.full_video_fingerprint`, `nodes.rebuild_full_video`, `nodes.H3SaveSegment`
- Produces:
  - `media.build_full_video(path, videos, audio, crf, size=None, temporary=None, *, seams=None, preset="medium", report=None) -> tuple[str | None, str]` (if `report` is a dict, sets `report["copy"] = bool` and `report["blended_seams"] = int`)
  - `store.full_video_fingerprint(folder, manifest, bridges=(), soundtrack_sources=(), *, blend_seams=True) -> str | None`
  - `store.current_full_video(folder, manifest, bridges=(), soundtrack_sources=(), key="full_video", *, blend_seams=None) -> dict | None`
  - `nodes.VIDEO_KINDS = {"full": ("full_video", "_full.mp4"), "draft": ("draft_video", "_draft.mp4"), "preview": ("preview_video", "_sofar.mp4")}`
  - `nodes.rebuild_full_video(..., kind="full", blend_seams=None, preset=None) -> str` (defaults: `kind == "full"` uses `blend_seams=True, preset="medium"`; `kind in ("draft", "preview")` uses `blend_seams=False, preset="veryfast"`)
  - `nodes.full_video_state(folder, kind="full") -> dict`

- [ ] **Step 1: Write failing tests in `tests/python/test_on_demand_video_core.py`**

Cover these exact behaviors:
1. `test_draft_fingerprint_distinct_from_master_and_ignores_overlap`: `store.full_video_fingerprint(..., blend_seams=True)` matches existing `"smallest-clip-size-1"` behavior and changes when `_overlap.mp4` changes; `blend_seams=False` produces a different hash that stays unchanged when `_overlap.mp4` is touched.
2. `test_draft_build_uses_packet_copy_even_with_overlap_sidecar`: with 2 continuing clips that have `_overlap.mp4` and matching formats, `rebuild_full_video(..., kind="draft")` skips seam blending, sets `report["copy"] == True` via `media.build_full_video`, writes `{name}_draft.mp4` under `manifest["draft_video"]`, and leaves `manifest.get("full_video")` unset because an active seam exists.
3. `test_zero_seam_draft_promotes_directly_to_master`: with 2 cut clips (`context_frames == 0`, no overlap sidecars, matching formats), `rebuild_full_video(..., kind="draft")` detects `copy == True` with zero active seams, writes `{name}_full.mp4`, records `manifest["full_video"]` with the master fingerprint, and removes any stale `draft_video`.
4. `test_extradata_mismatch_does_not_promote_zero_seam_draft`: mock `media.build_full_video` to set `report["copy"] = False` on a zero-seam timeline; verify `rebuild_full_video(..., kind="draft")` records `manifest["draft_video"]` (NOT `manifest["full_video"]`).
5. `test_master_build_supersedes_draft_and_is_never_downgraded`: after a `draft` build writes `_draft.mp4`, `rebuild_full_video(..., kind="full")` writes `{name}_full.mp4`, blends seams, deletes `_draft.mp4`, and clears `draft_video`; a subsequent `rebuild_full_video(..., kind="draft")` sees current `full_video` and does not overwrite or re-create `draft_video`.
6. `test_concurrent_draft_cannot_overwrite_newer_master_and_stale_edit_discarded`: (Review Focus #1 & #2) verify `_finish_full_video` for `draft` skips recording if `full_video` is already current for the same segments, and discards output without updating manifest if a segment changes mid-build.
7. `test_windows_permission_error_writes_dated_draft_and_prunes_later`: (Review Focus #4) mock `os.replace` raising `PermissionError` on first call when writing `_draft.mp4`; verify dated `{name}_draft_<ts>.mp4` is recorded in `manifest["draft_video"]`, and a later build removes the old dated file.
8. `test_timeline_save_segment_bridge_layer_never_auto_join_while_legacy_chain_still_does`: verify `H3SaveSegment.execute()` with `segment.timeline` and `timeline_complete=True` (and `save_bridge`, `save_layer`) does NOT call `rebuild_full_video`, while `segment.timeline=None` with `write_full_video=True` still calls `rebuild_full_video`.

- [ ] **Step 2: Run the new tests to verify they fail**

Run: `python -m unittest discover -s tests/python -t . -p test_on_demand_video_core.py -v`
Expected: FAIL (`TypeError` on unexpected keyword `blend_seams` / `preset` / missing `"draft"` kind).

- [ ] **Step 3: Implement `preset` and `report` in `h3_continuity/media.py`**

- Update `_add_video_stream(container, fps, width, height, crf, color_space="sRGB", codec="H.264", preset="medium")` to pass `"preset": preset` in `stream.options`.
- Update `build_full_video(path, videos, audio, crf, size=None, temporary=None, *, seams=None, preset="medium", report=None)` to forward `preset` to `_add_video_stream` when `not copy`, and if `isinstance(report, dict)` assign `report["copy"] = bool(copy)` and `report["blended_seams"] = int(blended_seams)`.

- [ ] **Step 4: Implement `blend_seams` fingerprinting in `h3_continuity/store.py`**

- Update `full_video_fingerprint(folder, manifest, bridges=(), soundtrack_sources=(), *, blend_seams=True)`:
  - Include `overlap` file stamp only when `blend_seams` is `True`.
  - Hash prefix `"smallest-clip-size-1"` when `blend_seams` is `True`, `"fast-draft-1"` when `False`.
- Update `current_full_video(folder, manifest, bridges=(), soundtrack_sources=(), key="full_video", *, blend_seams=None)`:
  - Default `blend_seams = (key == "full_video")` when `None`.

- [ ] **Step 5: Implement `"draft"` kind, promotion, cleanup, and remove Timeline auto-joins in `h3_continuity/nodes.py`**

- Add `"draft": ("draft_video", "_draft.mp4")` to `VIDEO_KINDS`.
- Update `_plan_full_video(..., blend_seams=True, preset="medium")`:
  - Compute `fingerprint = store.full_video_fingerprint(..., blend_seams=blend_seams)`.
  - Always compute `raw_seams = _video_seams(folder, ordered)` and record `"has_active_seams": any(s is not None for s in raw_seams)`; pass `"seams": raw_seams if blend_seams else None`, `"blend_seams": blend_seams`, `"preset": preset`, and `"master_fingerprint": store.full_video_fingerprint(..., blend_seams=True)` when `not blend_seams`.
- Update `rebuild_full_video(..., kind="full", blend_seams=None, preset=None)`:
  - Default `blend_seams = (kind == "full")` and `preset = "medium" if kind == "full" else "veryfast"`.
  - If `kind == "draft"` and `store.current_full_video(folder, manifest, [*spliced, *replaced], sources, key="full_video", blend_seams=True)` already exists, return its `"Full video: ..."` string immediately without starting a build.
- Update `_finish_full_video(plan)`:
  - Pass `preset=plan.get("preset", "medium")` and `report=report` to `media.build_full_video(...)`.
  - Promotion check: if `plan.get("kind") == "draft"` and `report.get("copy") is True` and `not plan.get("has_active_seams")` and `plan.get("master_fingerprint")`:
    - Move/replace the written output to `{name}_full.mp4` via `media._replace()`, switch target `key = "full_video"` and `fingerprint = plan["master_fingerprint"]`.
  - Under `sequence_lock(folder)`:
    - Re-verify `store.full_video_fingerprint(..., blend_seams=verify_blend) == expected_fingerprint`.
    - If `key == "draft_video"` and `store.current_full_video(..., key="full_video", blend_seams=True)` is already current, discard the draft file and return without overwriting.
    - When writing `"full_video"`, pop `"draft_video"` and prune stale `_draft*.mp4` files; prune superseded dated files for `"preview_video"`, `"draft_video"`, and `"full_video"` safely (ignoring `OSError`).
- In `H3SaveSegment.execute()`, `save_bridge()`, `save_layer()`:
  - Pop `"full_video"`, `"draft_video"`, `"preview_video"`, `"partial_video"` on segment/bridge/layer save.
  - Only call `rebuild_full_video` in `execute()` when `write_full_video and not segment.timeline`. Remove the `if segment.timeline_complete:` auto-join calls in `execute()`, `save_bridge()`, and `save_layer()`.

- [ ] **Step 6: Run tests and verify pass**

Run:
`python -m unittest discover -s tests/python -t . -p test_on_demand_video_core.py -v`
`python -m unittest discover -s tests/python -t . -p test_seam_transitions.py -v`
Expected: PASS.

- [ ] **Step 7: Commit**

```bash
git add h3_continuity/media.py h3_continuity/store.py h3_continuity/nodes.py tests/python/test_on_demand_video_core.py
git commit -m "feat: add draft/master video tiers and stop auto-joining on Timeline saves"
```

---

### Task 2: Async Background Partial Video & Track Output Draft/Master Support

**Files:**
- Modify: `h3_continuity/partial_video.py:86-169`
- Modify: `h3_continuity/track_output.py:76-102,160-367`
- Modify: `h3_continuity/nodes.py:1001-1011` (`wait_full_video`)
- Modify: `tests/python/test_partial_video.py`
- Modify: `tests/python/test_track_output.py`

**Interfaces:**
- Consumes: `media.build_full_video(..., preset=...)`, `media._add_video_stream(..., preset=...)`, `nodes._notify(name)`, `nodes.sequence_lock(folder)`
- Produces:
  - `partial_video.current(folder, parsed, manifest, done, soundtrack, *, blend_seams=False) -> dict | None`
  - `partial_video.state(folder) -> dict` (`{"building": bool, "fingerprint": str | None, "error": str | None}`)
  - `partial_video.start_build(folder, name, parsed, manifest, done, soundtrack, crf, *, blend_seams=False, preset="veryfast") -> tuple[dict | None, bool, str]`
  - `partial_video.wait(folder, timeout=None) -> None`
  - `track_output.fingerprint(folder, parsed, manifest, mode, crf=16, quality="master") -> str`
  - `track_output.build(folder, name, parsed, manifest, crf=16, mode="full", quality="master") -> tuple[dict | None, str]`
  - `track_output.ensure(folder, name, parsed, manifest, crf, mode="full", make=True, quality="master") -> tuple[dict | None, bool, str]`
  - `track_output.state(folder, mode, quality="master") -> dict` (`{"building": bool, "key": str | None, "error": str | None}`)

- [ ] **Step 1: Add failing tests to `tests/python/test_partial_video.py` and `tests/python/test_track_output.py`**

In `tests/python/test_partial_video.py`:
- `test_start_build_runs_asynchronously_without_holding_sequence_lock`: starts `partial_video.start_build(...)`, verifies `partial_video.state(folder)["building"]` or completion after `nodes.wait_full_video(folder, 30)`, verifies `media.build_full_video` received `preset="veryfast"` and no `seams`, and verifies `partial_video.current(...)` returns the saved record.
- `test_start_build_discards_result_when_manifest_changes_mid_build`: (Review Focus #2) mutates `manifest` while `build_full_video` runs; verifies `manifest["partial_video"]` is NOT updated with stale record.

In `tests/python/test_track_output.py`:
- `test_draft_quality_skips_seam_blending_and_uses_veryfast_preset`: calls `track_output.ensure(..., mode="full", make=True, quality="draft")` and waits; verifies `media._blend_continuation_seam` is NOT called, `media._add_video_stream` receives `preset="veryfast"`, and record is stored under `manifest["track_draft"]` separately from `manifest["track_full"]`.
- `test_master_quality_preserves_seam_blending_and_medium_preset`: verifies `quality="master"` writes `manifest["track_full"]` with `preset="medium"` and does not collide with `track_draft`.

- [ ] **Step 2: Run tests to verify they fail**

Run:
`python -m unittest discover -s tests/python -t . -p test_partial_video.py -v`
`python -m unittest discover -s tests/python -t . -p test_track_output.py -v`
Expected: FAIL (`AttributeError: module 'h3_continuity.partial_video' has no attribute 'start_build'` / `TypeError` on `quality`).

- [ ] **Step 3: Implement background `partial_video` helpers in `h3_continuity/partial_video.py` and hook `wait_full_video` in `h3_continuity/nodes.py`**

- Extract `_prepare(folder, parsed, manifest, done, soundtrack, *, blend_seams)` returning `(found, source, fingerprint, error_note)` using `"smallest-clip-size-1"` when `blend_seams=True` and `"fast-draft-1"` (omitting overlap sidecar stamps) when `blend_seams=False`.
- Update `build(..., blend_seams=True, preset="medium")` to pass `preset=preset` and omit `seams` when `not blend_seams` (preserving existing synchronous behavior for existing direct callers).
- Implement `current()`, `state()`, `wait()`, and `start_build()` using a module-level `_LOCK` and `_JOBS` keyed by `os.path.normcase(folder)`, executing audio assembly + `media.build_full_video()` outside `sequence_lock`, re-verifying the fingerprint under `sequence_lock` before writing `manifest["partial_video"]`, and calling `nodes._notify(name)`.
- Call `partial_video.wait(folder, timeout)` inside `nodes.wait_full_video()`.

- [ ] **Step 4: Implement `quality` tiers in `h3_continuity/track_output.py`**

- Update `fingerprint(..., quality="master")`: omit `"quality"` from the digest dict when `quality == "master"` (preserving existing cached master hashes), include `"quality": quality` when `quality != "master"` (and omit overlap file stamps when `quality == "draft"`).
- Update `build(..., quality="master")`: when `quality == "draft"`, skip `_blend_continuation_seam` and pass `preset="veryfast"` to `media._add_video_stream`; when `quality == "master"`, keep existing seam blending and `preset="medium"`.
- Update `ensure(..., make=True, quality="master")`:
  - Map `record_key`: `"track_draft"` when `mode == "full" and quality == "draft"`, else `f"track_{mode}"`.
  - Key `_JOBS` by `(os.path.normcase(folder), mode, quality)` so `draft` and `master` jobs stay independent.
  - Keep `discard_superseded()` preserving all active `track_*` manifest records.
- Add `state(folder, mode, quality="master")` returning `{"building": bool, "key": ..., "error": ...}`.

- [ ] **Step 5: Run tests and verify pass**

Run:
`python -m unittest discover -s tests/python -t . -p test_partial_video.py -v`
`python -m unittest discover -s tests/python -t . -p test_track_output.py -v`
Expected: PASS.

- [ ] **Step 6: Commit**

```bash
git add h3_continuity/partial_video.py h3_continuity/track_output.py h3_continuity/nodes.py tests/python/test_partial_video.py tests/python/test_track_output.py
git commit -m "feat: run partial video asynchronously and add draft/master track output"
```

---

### Task 3: Read-Only Status, `video_export` Payload & `POST /h3c/timeline/video/build`

**Files:**
- Modify: `h3_continuity/timeline_node.py:117-335,540-676,1264-1295`
- Modify: `h3_continuity/takes.py:726-784`
- Modify: `h3_continuity/routes.py:107-126,248-262,575-596`
- Modify: `tests/python/test_video_so_far.py`
- Create: `tests/python/test_on_demand_status_and_route.py`

**Interfaces:**
- Consumes: `nodes.rebuild_full_video`, `nodes.full_video_state`, `partial_video.{current,state,start_build}`, `track_output.{ensure,state}`, `store.current_full_video`
- Produces:
  - `timeline_node._status(..., materialize=False, materialize_video=None, include_cached_videos=True) -> dict` (when `materialize_video` is `None`, defaults to `materialize`; always includes `status["video_export"]` when `include_cached_videos=True`)
  - `timeline_node.request_status(body, *, materialize=False, materialize_video=None, include_cached_videos=True, managed_owner=None, cancelled=None) -> dict`
  - `timeline_node.request_video_build(body, *, managed_owner=None, cancelled=None) -> dict`
  - `routes.VIDEO_BUILD_ROUTE = "/h3c/timeline/video/build"` -> `routes.timeline_video_build(request)`

- [ ] **Step 1: Write failing tests in `tests/python/test_on_demand_status_and_route.py` and update `tests/python/test_video_so_far.py`**

In `tests/python/test_on_demand_status_and_route.py`:
1. `test_takes_status_never_starts_full_sofar_partial_or_track_builds`: call `takes.status(body)` on (a) complete timeline with seams, (b) incomplete timeline with clip 1 done, (c) `video_slices` partial timeline, and (d) `tracks` timeline. Verify `media.build_full_video`, `partial_video.start_build`, and `track_output.build` are NEVER called, `av.open` is NEVER called during status, and `status["video_export"]` reports `can_build=True, ready=False` with accurate `mode`, `boxes`, `total`, `needs_master`.
2. `test_finish_does_not_auto_join`: call `H3Timeline.finish(...)` on a complete timeline; verify no background build starts and `ui["h3c_timeline"][0]["video_export"]["can_build"]` is `True` with `ready=False`.
3. `test_request_video_build_draft_then_master_flow`:
   - `request_video_build({..., "quality": "draft"})` starts draft build, returns `video_export.building == True, building_quality == "draft"`.
   - Wait via `nodes.wait_full_video(folder, 30)`.
   - Subsequent read-only `takes.status()` returns cached `full_video` pointing to `{name}_draft.mp4`, `video_export == {mode: "full", can_build: True, ready: True, quality: "draft", master_ready: False, needs_master: True, building: False, ...}`.
   - `request_video_build({..., "quality": "master"})` starts master build; after wait, read-only `takes.status()` returns `{name}_full.mp4`, `quality: "master"`, `master_ready: True`, `needs_master: False`.
   - Calling `request_video_build({..., "quality": "draft"})` again starts NO build and returns the current master.
4. `test_needs_master_false_for_zero_seam_matching_manifest_and_flips_on_extradata_fallback`: (Review Focus #3)
   - Zero-seam complete timeline with matching manifest `width/height/fps/color_space/codec`: status reports `needs_master: False` without calling `av.open()`.
   - When `media.build_full_video` reports `copy=False` (simulated extradata mismatch), draft build saves `draft_video`; next status reports `quality: "draft", master_ready: False, needs_master: True`.
5. `test_master_rejected_on_incomplete_timeline`: `request_video_build({..., "quality": "master"})` when boxes remain returns `{"ok": False, "error": ...}`.
6. `test_include_cached_videos_false_omits_native_video_descriptors`: `request_status(body, materialize=False, include_cached_videos=False)` returns `full_video=None`, no `preview_video`, no `partial_video`, even after `{name}_draft.mp4` and `{name}_full.mp4` exist on disk.
7. `test_route_registered_and_dispatches`: verify `VIDEO_BUILD_ROUTE == "/h3c/timeline/video/build"` is registered in `routes.register()` and `timeline_video_build` handles valid JSON and invalid JSON cleanly.

Update `tests/python/test_video_so_far.py`:
- Keep tests covering `materialize=True` (explicit build) AND update `test_only_a_materializing_status_builds_it` to also verify read-only status returns an already-built `preview_video` once built without rebuilding it.

- [ ] **Step 2: Run tests to verify they fail**

Run:
`python -m unittest discover -s tests/python -t . -p test_on_demand_status_and_route.py -v`
`python -m unittest discover -s tests/python -t . -p test_video_so_far.py -v`
Expected: FAIL (`AttributeError: request_video_build`, auto-builds still firing).

- [ ] **Step 3: Implement read-only status, `video_export`, and `request_video_build()` in `h3_continuity/timeline_node.py`**

- Add manifest-only helper `_manifest_needs_master(folder, parsed, joined, spliced, replaced, track_mode, has_draft)`:
  - Returns `True` if `has_draft`, `track_mode`, `bool(replaced)`, any active contiguous overlap sidecar (`_video_seams(folder, ordered_parts(joined, spliced, replaced))` has a non-None entry — purely manifest + `os.path.isfile`, no `av.open()`!), or segments differ in `(width, height, fps, color_space, codec)`.
- Update `_status(..., materialize=False, materialize_video=None, include_cached_videos=True)`:
  - `do_video = materialize if materialize_video is None else materialize_video`.
  - When `include_cached_videos` is `True`:
    - Check read-only cached records (`full_video` master first, else `draft_video` for complete; `partial_video.current(...)` for `video_slices`; `preview_video` for `so_far`; `track_output.ensure(..., make=False)` checking master then draft for `track_mode`) AND active background build states (`full_video_state(folder, "full"|"draft"|"preview")`, `partial_video.state(folder)`, `track_output.state(...)`).
    - Start builds ONLY when `do_video` is `True` (preserving `materialize=True` behavior for programmatic callers like `timeline_api/artifacts.py` and tests; when `do_video` is `True` on `video_slices`, trigger `partial_video.start_build(...)` instead of synchronous `partial_video.build(...)`).
    - Populate `status["video_export"]` with the exact schema from the spec: `{mode, can_build, boxes, total, ready, quality, master_ready, needs_master, building, building_quality, error}`.
  - When `include_cached_videos` is `False`, leave `full_video=None` and omit `preview_video`, `partial_video`, `video_export`.
- Update `_needs_materialize_write(...)` to accept `materialize_video=True` so when `materialize_video=False` (normal UI status), it only upgrades to exclusive write lock if `aligned` or `parsed.layers` needs stack writes — NEVER for movie joining.
- Update `H3Timeline.finish()` to call `_status(..., materialize=False, ...)`.
- Implement `request_video_build(body, *, managed_owner=None, cancelled=None)`:
  - Parse `quality = body.get("quality", "draft")`; reject unknown values with `{"ok": False, "error": "H3 Timeline: quality must be 'draft' or 'master'"}`.
  - Enforce `authorize_sequence(body.get("name"), managed_owner, "full_video")`.
  - Under `sequence_lock(folder)`, align manifest if needed, compute current readiness (`complete`, `waiting`, `unchecked`, `soundtrack`, `track_mode`, `video_slices`, `so_far_count`), reject `quality == "master"` if not complete or blocked, and start the matching background build (`rebuild_full_video(..., kind="full" if quality == "master" else "draft", background=True)` / `kind="preview"` / `partial_video.start_build(...)` / `track_output.ensure(..., make=True, quality=quality)`).
  - Return the fresh `_status(..., materialize=False, materialize_video=False)` payload (with `video_export.building = True` when started, or already `ready = True` when cached).

- [ ] **Step 4: Wire `takes.status()` and `routes.py`**

- In `h3_continuity/takes.py`: pass `materialize=True, materialize_video=False` to `timeline_node.request_status` / `_request_status_prepared` so manifest alignment and single-clip stacks still work while movie joining is strictly off.
- In `h3_continuity/routes.py`: add `VIDEO_BUILD_ROUTE = "/h3c/timeline/video/build"`, handler `timeline_video_build(request)` calling `_single_flight("video_build", body, _SEQUENCE_EXECUTOR, timeline_node.request_video_build)`, and register `routes.post(VIDEO_BUILD_ROUTE)(timeline_video_build)`.

- [ ] **Step 5: Run tests and verify pass**

Run:
`python -m unittest discover -s tests/python -t . -p test_on_demand_status_and_route.py -v`
`python -m unittest discover -s tests/python -t . -p test_video_so_far.py -v`
Expected: PASS.

- [ ] **Step 6: Commit**

```bash
git add h3_continuity/timeline_node.py h3_continuity/takes.py h3_continuity/routes.py tests/python/test_video_so_far.py tests/python/test_on_demand_status_and_route.py
git commit -m "feat: make Timeline status read-only for video joins and add /h3c/timeline/video/build"
```

---

### Task 4: Managed Timeline API Isolation & In-Repo CLI Callers

**Files:**
- Modify: `h3_continuity/timeline_api/planning.py:35-48`
- Modify: `h3_continuity/timeline_api/service.py:162-172`
- Modify: `h3_continuity/timeline_api/artifacts.py:155-180`
- Modify: `examples/external_timeline.py:365-380`
- Modify: `tools/smoke.py:58-112`
- Modify: `docs/EXTERNAL-TIMELINE.md`
- Create: `tests/python/test_timeline_api_on_demand.py`
- Modify: `tests/test_smoke_harness.py`

**Interfaces:**
- Consumes: `timeline_node.request_status(..., include_cached_videos=False)`, `nodes.wait_full_video(folder, timeout)`, `POST /h3c/timeline/video/build`
- Produces:
  - Verified v1 API `get_project()` status free of raw native `/view` descriptors
  - Reliable synchronous master materialization in `artifacts.py`
  - Updated `examples/external_timeline.py` and `tools/smoke.py` requesting master full video explicitly

- [ ] **Step 1: Write failing tests in `tests/python/test_timeline_api_on_demand.py` and check `tests/test_smoke_harness.py`**

In `tests/python/test_timeline_api_on_demand.py`:
1. `test_get_project_never_leaks_native_draft_or_preview_videos`: create a managed project whose sequence folder contains a cached `{name}_draft.mp4` and `{name}_sofar.mp4` (but no completed job for current revision); call `service.get_project(project_id)` and assert `result["status"]["full_video"] is None`, `"preview_video" not in result["status"]`, `"partial_video" not in result["status"]`, `"video_export" not in result["status"]`.
2. `test_artifacts_collect_waits_for_master_full_video`: simulate `native.status(project, materialize=True)` returning `full_video_building=True` on first call while background build finishes; assert `artifacts.py` calls `nodes.wait_full_video(...)`, re-reads `native.status(..., materialize=False)` (or `materialize=True`), and snapshots the verified master `full_video` artifact.
3. `test_external_timeline_requests_master_video_build`: unit-test `examples/external_timeline.py`'s final export helper against a mock HTTP server verifying it calls `POST /h3c/timeline/video/build` with `{"quality": "master", ...}` and polls `/h3c/timeline/status` until `full_video` is returned.

Update `tests/test_smoke_harness.py` to test `tools/smoke.py`'s explicit master build fallback when `records` do not include `full_video` from `H3Timeline.finish()`.

- [ ] **Step 2: Run tests to verify they fail**

Run:
`python -m unittest discover -s tests/python -t . -p test_timeline_api_on_demand.py -v`
`python -m unittest discover -s tests -t . -p test_smoke_harness.py -v`
Expected: FAIL.

- [ ] **Step 3: Implement Timeline API isolation and synchronous master wait**

- In `h3_continuity/timeline_api/planning.py`: update `native_status` to call `timeline_node.request_status(body, materialize=False, include_cached_videos=False)`.
- In `h3_continuity/timeline_api/service.py`: in `get_project()`, ensure any native `preview_video`, `partial_video`, `video_export`, and unverified `full_video` are never leaked before attaching `completed`'s verified `full_video` artifact.
- In `h3_continuity/timeline_api/artifacts.py`: after `current = native.status(project, materialize=True, managed_owner=owner)`, if `current.get("full_video") is None and current.get("full_video_building")`, call `nodes.wait_full_video(nodes.sequence_folder(project["sequence"]))` (releasing `SEQUENCE_LOCK` if held around the wait, or calling outside the write lock) and re-query `native.status(project, materialize=True, managed_owner=owner)` so `descriptor` is guaranteed to be the finished master MP4.

- [ ] **Step 4: Update `examples/external_timeline.py`, `docs/EXTERNAL-TIMELINE.md`, and `tools/smoke.py`**

- In `examples/external_timeline.py`: after verifying all boxes are `done`, if `current.get("full_video")` is missing or `current.get("video_export", {}).get("quality") != "master"`, call `POST /h3c/timeline/video/build` with `{**status_body, "quality": "master"}` and poll `/h3c/timeline/status` until `full_video` is present (and `video_export.master_ready` is True) or deadline expires.
- In `docs/EXTERNAL-TIMELINE.md`: update the final export section to document calling `POST /h3c/timeline/video/build` (`quality: "master"`) after the final clip completes.
- In `tools/smoke.py`: after `render(...)` finishes an arm, if `full_video(output_root, records)` is `None`, trigger `POST /h3c/timeline/video/build` (`quality: "master"`) against `server` for that arm's sequence/timeline and poll `/h3c/timeline/status` until `full_video` is ready, then copy & probe it.

- [ ] **Step 5: Run tests and verify pass**

Run:
`python -m unittest discover -s tests/python -t . -p test_timeline_api_on_demand.py -v`
`python -m unittest discover -s tests -t . -p test_smoke_harness.py -v`
Expected: PASS.

- [ ] **Step 6: Commit**

```bash
git add h3_continuity/timeline_api/planning.py h3_continuity/timeline_api/service.py h3_continuity/timeline_api/artifacts.py examples/external_timeline.py tools/smoke.py docs/EXTERNAL-TIMELINE.md tests/python/test_timeline_api_on_demand.py tests/test_smoke_harness.py
git commit -m "fix: isolate Timeline API v1 status and update CLI callers for explicit master build"
```

---

### Task 5: Frontend Video Export Helpers, Host Build API & Unbuilt `Play join`

**Files:**
- Modify: `web/h3c_partial_video.mjs:1-48`
- Modify: `web/h3c_timeline.js:1-60,1300-1374`
- Modify: `web/h3c_timeline_editor.mjs:920-943,1640-1683`
- Modify: `tests/web/partial_video.test.mjs`
- Create: `tests/web/on_demand_video_ui.test.mjs`

**Interfaces:**
- Consumes: `status.video_export`, `POST /h3c/timeline/video/build`
- Produces:
  - `h3c_partial_video.mjs`:
    - `exportedVideo(status) -> {file, partial, preview, clock, quality, masterReady, needsMaster} | null`
    - `videoExport(status) -> object | null` (normalized `status.video_export`, with backward-compatible fallback when a mock status omits `video_export`)
    - `videoButtonLabel(status) -> string` (`"Full video"`, `"Video so far · N/M"`, `"Partial video · N/M"`, with building suffix when building)
    - `draftBadge() -> string` (`"Draft preview · seams not blended"`)
  - `TimelineHost.buildVideo(quality = 'draft') -> Promise<object | null>`
  - `editor.joinPreviewRegion(index)` working both with built `videoClock` and unbuilt buildable `video_export`

- [ ] **Step 1: Write failing JS tests in `tests/web/partial_video.test.mjs` and `tests/web/on_demand_video_ui.test.mjs`**

In `tests/web/partial_video.test.mjs`:
- Verify existing `exportedVideo` tests still pass (or assert the added `quality`/`masterReady`/`needsMaster` fields cleanly) and add tests for:
  - `videoExport()` reading `status.video_export` and synthesizing a safe fallback when legacy status fixtures omit it.
  - `videoButtonLabel()` returning `"Full video"`, `"Video so far · 2/5"`, `"Partial video · 2/5"`, and `"Full video · building…"` / `"Video so far · building…"` when `building` is true.
  - `draftBadge()` returning `"Draft preview · seams not blended"`.

In `tests/web/on_demand_video_ui.test.mjs`:
- Verify `joinPreviewRegion()` returns `{start, end}` around the seam into clip 2 when clip 1 and clip 2 are rendered and `status.video_export` reports `{mode: 'so_far', can_build: true, boxes: 2, total: 4, ready: false}` even though `status.full_video` and `status.preview_video` are `null`.
- Verify `joinPreviewRegion()` returns `null` when clip 2 is beyond the rendered `video_export.boxes` range.

- [ ] **Step 2: Run JS tests to verify they fail**

Run: `node --test tests/web/partial_video.test.mjs tests/web/on_demand_video_ui.test.mjs`
Expected: FAIL (`SyntaxError` / missing exports / `joinPreviewRegion` returning `null`).

- [ ] **Step 3: Update `web/h3c_partial_video.mjs`**

- Extend `exportedVideo(status)` to include `quality: status?.video_export?.quality ?? (status?.full_video ? 'master' : 'draft')`, `masterReady: status?.video_export?.master_ready ?? !!status?.full_video`, `needsMaster: status?.video_export?.needs_master ?? false`.
- Export `videoExport(status)`, `videoButtonLabel(status)`, and `draftBadge()`.

- [ ] **Step 4: Add `buildVideo(quality)` to `web/h3c_timeline.js`**

- Add `const VIDEO_BUILD_URL = '/h3c/timeline/video/build';`.
- Add `async buildVideo(quality = 'draft')` on `TimelineHost`:
  - Returns `null` if `this.projectAttached` or no sequence name.
  - POSTs `{...this.requestBody(), quality}` to `VIDEO_BUILD_URL`.
  - Applies the returned status via `this.editor.setStatus(status)` if unchanged, and schedules the 15s fallback safety poll ONLY if `status?.video_export?.building || status?.full_video_building || status?.preview_video_building`.
- Update `refreshStatus()`'s 15s poll guard to also check `status?.video_export?.building`.

- [ ] **Step 5: Update `web/h3c_timeline_editor.mjs`**

- Update `joinPreviewRegion(index)`:
  - Allow computing the 3.5s seam window when `exportedVideo(this.status)?.file` exists OR when `this.status?.ok === true && !this.queuing && this.status?.video_export?.can_build` covers both sides of `seamFrame` (using `boxStart` / `tracks.startFrame` and checking `index < video_export.boxes` for `so_far`, or `box` + previous box rendered for `partial` / `full`).
- Update `renderHead()` link titles (`fullLink` / `fullDownloadLink`) to distinguish `draft full video` vs `full video` vs `video so far` vs `partial video`.

- [ ] **Step 6: Run JS tests and verify pass**

Run: `node --test tests/web/partial_video.test.mjs tests/web/on_demand_video_ui.test.mjs`
Expected: PASS.

- [ ] **Step 7: Commit**

```bash
git add web/h3c_partial_video.mjs web/h3c_timeline.js web/h3c_timeline_editor.mjs tests/web/partial_video.test.mjs tests/web/on_demand_video_ui.test.mjs
git commit -m "feat: add frontend buildVideo API, export metadata helpers, and unbuilt Play join"
```

---

### Task 6: Studio Player On-Demand Full Video, Export Master & Pending Region Seek

**Files:**
- Modify: `web/h3c_studio.mjs:468-510,1211-1245,1563-1695,1749-1832`
- Modify: `web/h3c_bridges.mjs:410-420`
- Modify: `tests/web/on_demand_video_ui.test.mjs`

**Interfaces:**
- Consumes: `h3c_partial_video.{videoExport,videoButtonLabel,draftBadge}`, `host.buildVideo(quality)`
- Produces:
  - `Studio.openFullView()` and `Studio.requestExportMaster()`
  - `Studio.exportMasterButton` (visible when `video_export.mode === 'full' && video_export.needs_master && !projectAttached`)
  - Cancellation of `pendingFullPlay` / `pendingRegion` whenever the user switches away from `'full'` view

- [ ] **Step 1: Add failing UI behavior tests to `tests/web/on_demand_video_ui.test.mjs`**

Test the pure/controller state logic (mocking minimal DOM or extracting pure helper functions if needed) for:
1. Default view stays `'take'` even when `fullUrl` is available until the user explicitly chooses `'full'`.
2. Clicking **Full video** when `video_export.can_build === true` and `ready === false` calls `host.buildVideo('draft')`, enters `'full'` view, and shows progress message (`Building fast preview…` / `Building video so far…`).
3. Clicking **Full video** when `ready === true` switches to `'full'` view WITHOUT calling `host.buildVideo()`.
4. **Export master** button is visible when `video_export.mode === 'full' && video_export.needs_master === true`, hidden when `master_ready === true` or `mode !== 'full'`; clicking it calls `host.buildVideo('master')`.
5. Viewing a complete `draft` full video with `needs_master === true` shows `"Draft preview · seams not blended"` badge; viewing `master` clears that badge.
6. Clicking Bridges `previewButton` (`playRegion`) or Clip `Play join` when unbuilt stores `pendingRegion`, calls `host.buildVideo('draft')`, and seeks/plays `[start, end]` once the video URL arrives.
7. (Review Focus #5) Switching back to `'take'` view while a build is in flight clears `pendingFullPlay` and `pendingRegion` so the arriving video does NOT switch the viewer back to `'full'`.

- [ ] **Step 2: Run JS tests to verify they fail**

Run: `node --test tests/web/on_demand_video_ui.test.mjs`
Expected: FAIL.

- [ ] **Step 3: Implement Studio player controls & pending build/seek flow in `web/h3c_studio.mjs`**

- Add `this.exportMasterButton = button('Export master', 'Blend continuation seams and write the final full MP4 for download', () => this.requestExportMaster())` in the `views` bar right after `this.fullButton`.
- Update `this.fullButton` click handler from `() => this.setView('full')` to `() => this.openFullView()`:
  - If `exportState.ready && fullUrl`: `this.setView('full')`.
  - Else if `exportState.can_build && !projectAttached`: set `this.pendingFullPlay = true`, `this.setView('full')`, call `this.host.buildVideo('draft')`.
- Implement `requestExportMaster()`: if `!projectAttached`, call `this.host.buildVideo('master')` and refresh status message (`Exporting master full video…`).
- In `setView(view)`: whenever `view !== 'full'`, clear `this.pendingFullPlay = false` and `this.pendingRegion = null`.
- In `playRegion({start, end})`:
  - If `fullUrl && exportState?.ready !== false`: keep existing seek+play logic.
  - Else if `exportState?.can_build && !projectAttached`: store `this.pendingRegion = {start, end}`, set `this.pendingFullPlay = true`, `this.setView('full')`, and call `this.host.buildVideo('draft')`.
- In `refreshPlayer(watch)`:
  - Default view: `const view = this.view ?? 'take';`.
  - Enable `this.fullButton` whenever `fullUrl || (exportState?.can_build && !projectAttached)`.
  - Set `this.fullButton` label via `videoButtonLabel(editor.status)` and `exportMasterButton.hidden = projectAttached || !(exportState?.mode === 'full' && exportState?.needs_master)`.
  - Disable `exportMasterButton` and set `aria-busy="true"` while `exportState?.building && exportState?.building_quality === 'master'`.
  - Show `Draft preview · seams not blended` badge when `view === 'full' && !partial && !soFar && exportState?.quality === 'draft' && exportState?.needs_master`.
  - When `view === 'full'` and a new `fullUrl` arrives while `this.pendingRegion` is set, clear `this.pendingRegion` and call `this.playRegion(region)`; if `this.pendingFullPlay` is set, set `this.resumeAt = {time: 0, playing: true}` and clear `this.pendingFullPlay`.
  - When `view === 'full'`, `!building`, `!fullUrl`, and `exportState?.can_build`: show message `'Timeline changed — click Full video to build a fast preview.'` (or `'Click Full video to build a fast preview.'`).
  - Update top-bar `this.downloadVideo` tooltip in `refresh()` to say `'Click Full video or Export master to build a downloadable video first.'` when disabled, and distinguish draft vs master when enabled.

- [ ] **Step 4: Update Bridges `previewButton` in `web/h3c_bridges.mjs`**

- Enable `this.previewButton` when `item?.region && (editor.status?.full_video || editor.status?.video_export?.mode === 'full')`.
- Update its tooltip accordingly (`'Play the region, with a second either side, in the full video (builds a fast preview on first click)'` when not yet built).

- [ ] **Step 5: Run JS tests and verify pass**

Run: `node --test tests/web/on_demand_video_ui.test.mjs tests/web/partial_video.test.mjs`
Expected: PASS.

- [ ] **Step 6: Commit**

```bash
git add web/h3c_studio.mjs web/h3c_bridges.mjs tests/web/on_demand_video_ui.test.mjs
git commit -m "feat: add on-demand Full video, Export master, and pending region playback in Studio"
```

---

### Task 7: Documentation, Web Module Version Stamps & Full Verification

**Files:**
- Modify: `docs/TIMELINE-FULL-VIDEO.md`
- Modify: `web/*.mjs` (via `node tools/module_versions.mjs --write`)

**Interfaces:**
- Consumes: all changes from Tasks 1–6
- Produces: updated docs, consistent `?v=` module stamps, full green test & strict docs build verification

- [ ] **Step 1: Update `docs/TIMELINE-FULL-VIDEO.md`**

Update to document:
- Joining is strictly on-demand (zero auto-joins during clip rendering, Timeline edits, or status checks; legacy non-Timeline `H3 Sequence` chains still honor `write_full_video`).
- Clicking **Full video** builds a fast packet-copy draft (`{name}_draft.mp4`, or `{name}_sofar.mp4` / `{name}_partial.mp4` while incomplete), promoting directly to master `{name}_full.mp4` when there are no continuation seams and formats match.
- Clicking **Export master** builds the final seam-blended `{name}_full.mp4` (`preset=medium`).
- `POST /h3c/timeline/video/build` (`quality: "draft" | "master"`) for external scripts.

- [ ] **Step 2: Regenerate web module cache tags**

Run: `node tools/module_versions.mjs --write`
Expected: exits 0 and stamps all updated `web/` module imports.

- [ ] **Step 3: Run full repository test suite**

Run: `node tests/run.mjs`
Expected: ALL JS and Python tests PASS (zero unexpected failures).

- [ ] **Step 4: Run strict MkDocs build**

Run: `uv run --with-requirements requirements-docs.txt python -m mkdocs build --strict --site-dir .tmp/on-demand-docs`
Expected: exits 0 with zero warnings/errors.

- [ ] **Step 5: Commit docs and module version stamps**

```bash
git add docs/TIMELINE-FULL-VIDEO.md web/
git commit -m "docs: document on-demand full video joining and stamp web modules"
```
