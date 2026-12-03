# On-Demand Full Video Joining & Fast Draft Preview Design

**Date:** 2026-12-03  
**Status:** Proposed (pending user approval)

## Intent & Problem

Every clip render and Timeline edit currently triggers automatic full-movie re-encoding in the background (or synchronously on the HTTP thread):

1. **Eager rebuilds after every clip and edit:** `takes.status()` and `/h3c/timeline/status` call `request_status(..., materialize=True)`, which automatically starts `video_so_far()` (`_sofar.mp4`), `partial_video.build()` (`_partial.mp4`), `track_output.ensure()`, or `rebuild_full_video()` (`_full.mp4`) after every clip renders and after every edit — even while the user is only viewing individual clip takes. `H3SaveSegment` and `H3Timeline.finish()` also auto-trigger full-video builds on completion.
2. **$O(N^2)$ software re-encoding:** `media.build_full_video()` gates fast stream-copy on `copy = formats_match and not has_seams`. Because `_write_video()` writes an `_overlap.mp4` sidecar for every continuing clip, `has_seams` is almost always `True`. Every intermediate `_sofar.mp4` and `_full.mp4` build therefore decodes every frame of clips `1..k`, runs NumPy float32 seam blending, and software re-encodes the entire movie with `libx264`/`libx265` (`preset=medium`), competing with ComfyUI for CPU, RAM, GIL, and disk I/O. `track_output.py` similarly re-encodes every frame on CPU on every edit.
3. **Synchronous lock-holding partial builds:** `partial_video.build()` runs synchronously inside `_status()` while holding `sequence_lock(folder)`, blocking status polling during video encoding.

**Why this change:** Decouple clip rendering and Timeline editing from movie assembly so the Studio stays fast and responsive during iteration, while making on-demand full-sequence playback near-instant and keeping full seam-blended master exports available on explicit user request.

---

## Goals, Non-Goals, and Anti-Goals

### Goals
- **Zero automatic joining during renders or edits:** Status polling (`/h3c/timeline/status`), Timeline clip saves (`H3SaveSegment` when `segment.timeline` is present), and `H3Timeline.finish()` never start full, draft, so-far, partial, or track-output video builds.
- **Near-instant on-demand preview ("Full video" / "Video so far" / "Partial video"):** Clicking **Full video** triggers an on-demand **draft** build that skips continuation seam blending (`blend_seams=False`), allowing PyAV packet-copy muxing (`copy=True`) in well under a second whenever clip formats match.
- **Explicit Master Export:** A dedicated **Export master** action builds the full seam-blended, exposure-smoothed `.mp4` (`{name}_full.mp4`) only when requested. When a complete standard timeline has no active continuation seams to blend (and formats match), a fast packet-copy build produces the exact same output as master and is promoted directly to master so no redundant second click is required.
- **Non-blocking partial & track builds:** Move `partial_video.build()` off the synchronous status lock onto the same background on-demand build pipeline used by full/preview/track outputs.
- **Backward compatibility for non-UI callers:** Preserve external `timeline_api` artifact delivery (synchronously materializing master `{name}_full.mp4` when an API job collects deliverables) and legacy non-Timeline `H3 Sequence` / `H3 Continue` chains controlled by `write_full_video`.

### Non-Goals
- No custom HTML5 playlist player, dual-`<video>` handoff engine, or MSE player bar; the Studio keeps native `<video controls>`, scrubbing, fullscreen, and playhead sync.
- No seam-only smart-rendering (partial-clip re-encoding around seam keyframes) or cached seam chunks in this change.
- No hardware encoder selection (NVENC/QSV/AMF) in this change.
- No changes to per-clip `_write_video()` encoding or `_overlap.mp4` sidecar generation (sidecars remain on disk so Master Export blends continuation seams cleanly).
- No changes to single-clip video layer stack compositing (`stacks.substitute`).

### Anti-Goals
- Never write a non-seam-blended draft over `{name}_full.mp4` or mislabel a draft as a seam-blended master when active continuation seams exist.
- Never block `/h3c/timeline/status` on video decoding or encoding, and never hold `sequence_lock(folder)` during encoding.
- Never downgrade or overwrite an already-current master `{name}_full.mp4` with a draft when the user clicks **Full video**.
- Never auto-switch the Studio viewer from `take` view to `full` view on clip render completion.

---

## Constraints

- **Native `<video>` player & clock:** `web/h3c_studio.mjs` and `web/h3c_partial_video.mjs` rely on a single `<video controls>` element plus `full_video_clock` / `preview_video.clock` for Timeline ruler playhead sync and seeking.
- **Windows file locking:** `media._replace()` handles open-file `PermissionError` by writing a timestamped fallback filename; `Studio.letGo()` releases `<video>` sources before takes move. Any new draft/partial output filenames must obey the same atomic temp-file + `_replace()` and stale-file cleanup conventions.
- **Content-addressed freshness:** `store.full_video_fingerprint()`, `partial_video.py`, and `track_output.py` determine whether a saved movie matches current segments, bridges, replacements, and soundtrack. Existing master `{name}_full.mp4` records using the `"smallest-clip-size-1"` fingerprint should remain valid without forcing unnecessary re-encodes.
- **Authorization & locking:** On-demand build routes must enforce `authorize_sequence(name, managed_owner, "full_video")` and perform manifest reads/writes under `sequence_lock(folder)` while executing PyAV encoding outside the lock.
- **Real-time notification:** Background builds emit `PromptServer.instance.send_sync("h3c-full-video", {"name": name})` so open Studios refresh immediately without aggressive polling.
- **Web module cache tags:** Changing any file in `web/` requires running `node tools/module_versions.mjs --write` so the JS test suite and browser cache-busting tags stay consistent.

---

## Approaches Considered

### Approach A: On-Demand Join + Fast Packet-Copy Preview + Explicit Master Export *(Selected)*
- Remove all automatic video joins from status polling, Timeline saves, and `H3Timeline.finish()`.
- Clicking **Full video** builds a fast packet-copy draft on demand (skipping seam blending); clicking **Export master** builds the seam-blended master MP4.
- **Trade-offs:** Still writes a muxed `.mp4` on click (and mismatched-format or multi-track timelines still re-encode on click, though with a faster preset for drafts). Keeps native `<video controls>`, whole-movie scrubbing, soundtracks, bridges, replacements, and downloads working with minimal UI complexity.
- **Why selected:** Eliminates 100% of join overhead during rendering and editing, makes full-timeline preview near-instant, and avoids maintaining a custom video player + synced audio engine.

### Approach B: Gapless Playlist Player + Explicit Export *(Rejected)*
- Play individual clip `.mp4` files sequentially in the browser via dual-`<video>` preloading, with an explicit Export button for the final `.mp4`.
- **Trade-offs:** Zero backend muxing even on click, but native `<video controls>` cannot scrub across multiple files, requiring a bespoke video control bar, mobile/fullscreen handling, custom `<audio>` soundtrack synchronization, replacement-bridge sub-range trimming, and a backend fallback for multi-track compositing anyway.

---

## Detailed Design

### 1. Quality Tiers & Output Files

Two build qualities exist across the joining pipeline:

| Quality | Purpose | Seam blending | Re-encode preset (when re-encode needed) | Standard Timeline file & manifest key |
| --- | --- | --- | --- | --- |
| `draft` | Fast on-demand preview (`Full video`, `Video so far`, `Partial video`) | Disabled (`seams=None`) | `veryfast` | Complete: `{name}_draft.mp4` (`draft_video`)<br>So far: `{name}_sofar.mp4` (`preview_video`)<br>Partial: `{name}_partial.mp4` (`partial_video`) |
| `master` | Final polished full-movie export | Enabled (`_video_seams`) | `medium` (current default) | Complete: `{name}_full.mp4` (`full_video`) |

Key rules:
- **Packet-copy by default for `draft`:** Passing `seams=None` to `media.build_full_video()` makes `has_seams = False`, so whenever clip codecs, extradata, dimensions, frame rate, and color space match (and every window starts at frame 0), PyAV copies compressed video packets directly without decoding or re-encoding any video frames.
- **Faster fallback preset for `draft`:** Add an optional `preset="medium"` parameter to `media.build_full_video()` (forwarded to `_add_video_stream()`). Draft builds pass `preset="veryfast"` so even mixed-format timelines, replacement bridges (non-zero window starts), partial videos, and track-mode drafts encode dramatically faster. Master builds keep `preset="medium"`.
- **Zero-seam promotion on complete timelines:** When a `draft` build is requested on a complete standard timeline and `media.build_full_video()` takes the exact packet-copy path (`copy=True`, meaning no active continuation seams exist AND clip encodings/extradata/sizes/fps/color match AND all windows start at frame 0), the draft bytes are identical to master. In that case, write `{name}_full.mp4` directly and record it under manifest key `"full_video"` (removing any stale `"draft_video"`). Status reports `quality: "master"`, `master_ready: true`, and `needs_master: false`, eliminating any redundant "Export master" step. When `copy=False` (active seams exist, replacement bridges start at `start > 0`, or clip formats differ), the draft encodes at `preset="veryfast"` into `{name}_draft.mp4` (`draft_video`), leaving `master_ready: false` and `needs_master: true` so the user can export the `preset="medium"` seam-blended master on request.
- **Never downgrade a current master:** If `"full_video"` is already current for the active Timeline, status always serves `"full_video"` (`quality: "master"`), and a `draft` build request is a no-op returning the current master.
- **Fingerprinting (`store.py`):**
  - Extend `full_video_fingerprint(folder, manifest, bridges=(), soundtrack_sources=(), *, blend_seams=True)`:
    - When `blend_seams=True`, keep the exact existing `"smallest-clip-size-1"` payload (including overlap sidecar stamps) so existing cached `{name}_full.mp4` masters remain valid.
    - When `blend_seams=False`, use prefix `"fast-draft-1"` and omit overlap sidecar stamps (since draft mode does not read `_overlap.mp4`).
  - `current_full_video(..., key="full_video", blend_seams=None)` defaults `blend_seams` to `key == "full_video"`.
- **Track mode (`track_output.py`):**
  - Add `quality="master"` parameter to `fingerprint()`, `build()`, and `ensure()`.
  - Include `quality` in the content hash (omitting `"master"` or keeping existing hash shape for master so cached master track outputs remain valid; distinct hash for `"draft"`).
  - Manifest keys: `track_full` (master full), `track_draft` (draft full), `track_so_far` (draft), `track_partial` (draft).
  - In `build(..., quality="draft")`: skip `_blend_continuation_seam` and pass `preset="veryfast"` to `media._add_video_stream()`. In `quality="master"`, keep current seam blending and `preset="medium"`.
  - If a track timeline has no continuing pairs that use overlap blending and no blend differences, track draft still uses `veryfast` while master uses `medium`, so `needs_master` remains `true` for complete track timelines until `track_full` is built.
- **Cleanup of superseded files:** When a new `{name}_draft.mp4`, `{name}_full.mp4`, `{name}_sofar.mp4`, or `{name}_partial.mp4` is written (or when `"full_video"` supersedes `"draft_video"`), remove superseded timestamped/old files using the existing safe cleanup pattern (ignoring `OSError` if Windows holds a file open).

### 2. Eliminating All Automatic Joins & Making Status Read-Only

1. **`H3SaveSegment` (`h3_continuity/nodes.py`):**
   - In `execute()`, change `if (write_full_video and not segment.timeline) or segment.timeline_complete:` to `if write_full_video and not segment.timeline:`.
   - In `save_bridge()` and `save_layer()`, remove the `if segment.timeline_complete: rebuild_full_video(...)` blocks.
   - Keep `manifest.pop("full_video", None)` (and also pop `"draft_video"`, `"preview_video"`, `"partial_video"` or let fingerprint mismatch invalidate them — popping or letting fingerprints miss ensures stale exports are never served as current).
2. **`H3Timeline.finish()` (`h3_continuity/timeline_node.py`):**
   - Change `_status(..., materialize=True, ...)` to `_status(..., materialize=False, ...)` (so reaching the last rendered clip does not start a background video encode).
   - Update its docstring/message accordingly.
3. **`takes.status()` and `/h3c/timeline/status`:**
   - Pass `materialize=False` for video assembly (keeping manifest box-order alignment and single-clip `stacks.substitute` behavior intact — see below).
   - **Important distinction (`align` / `stacks` vs. movie joining):** Separate `materialize_video` (default `False` for UI status) from manifest alignment / clip stacks, OR keep `materialize=False` for movie joining while still allowing lightweight `store.align` persistence when boxes were reordered and single-clip `stacks.substitute` only when `parsed.layers` is non-empty. Specifically:
     - Standard timelines with no layers: `/h3c/timeline/status` runs purely under `sequence_read_lock` whenever no alignment write is needed, and NEVER starts any full/draft/so-far/partial/track movie build.
4. **Read-only cache lookup & `video_export` status payload (`timeline_node.py`):**
   - Even when `materialize_video=False`, `_status()` checks (read-only) whether a **current** cached video file already exists on disk AND checks whether a background build is currently running (`full_video_state(...)`, `partial_video.state(...)`, `track_output.state(...)`):
     - If timeline is complete (and no missing layer stacks / unchecked replacements):
       - Prefer current `"full_video"` (master) → populates `status["full_video"]` + `status["full_video_clock"]`, `video_export.quality = "master"`, `master_ready = True`.
       - Else if current `"draft_video"` exists → populates `status["full_video"]` + `status["full_video_clock"]`, `video_export.quality = "draft"`, `master_ready = False`.
       - Else `status["full_video"] = None`, `video_export.ready = False`.
     - If timeline is incomplete and `video_slices` + `source` exist:
       - If current `"partial_video"` exists → populates `status["partial_video"]`.
     - Else if incomplete and at least clip 1..k have playable takes (`so_far_count >= 1`):
       - If current `"preview_video"` exists → populates `status["preview_video"]`.
     - In `track_mode`:
       - Calls `track_output.ensure(..., make=False)` for the active mode (checking `master` first when `mode == "full"`, falling back to `draft`), returning cached record or in-flight `building` flag without starting a build.
   - Always attach `status["video_export"]`:
     ```json
     {
       "mode": "full" | "so_far" | "partial" | "none",
       "can_build": true,
       "boxes": 3,
       "total": 5,
       "ready": false,
       "quality": "master" | "draft" | null,
       "master_ready": false,
       "needs_master": true,
       "building": false,
       "building_quality": "draft" | "master" | null,
       "error": ""
     }
     ```
     - `needs_master` is computed **strictly from manifest metadata + `os.stat` (never calling `av.open()` during `/status`)** *(design call)*:
       - `False` whenever `mode != "full"`, `can_build` is `False`, or `master_ready` is `True`.
       - `True` whenever `mode == "full"` and `master_ready` is `False` AND any of:
         1. a current `draft_video` is already present (if it had been packet-copy identical to master, the build would have promoted it to `full_video`), OR
         2. `track_mode` is active, OR
         3. any selected replacement bridge is active (window `start > 0` prevents packet-copy), OR
         4. any continuing segment has an `_overlap.mp4` sidecar on disk across a contiguous seam, OR
         5. saved manifest segment metadata differs in `width`, `height`, `fps`, `color_space`, or `codec`.
       - Otherwise `False` (manifest indicates zero seams and matching formats, so clicking **Full video** will attempt packet-copy and promote directly to master; in the rare case PyAV detects differing `codec_context.extradata` at build time, the build falls back to `draft_video`, after which subsequent status responses naturally report `needs_master: True`).
   - Keep legacy top-level flags (`full_video_building`, `preview_video_building`, `export_error`, `preview_error`) populated from active/failed background builds for backward compatibility with existing frontend/test readers.

### 3. Background Partial Video & On-Demand Build Endpoint

1. **Background `partial_video` (`partial_video.py`):**
   - Add background execution (`start_build` / `state` / `wait`) following the exact same single-flight per-folder daemon-thread pattern as `nodes._start_full_video`, releasing `sequence_lock` before calling `media.build_full_video(..., seams=None, preset="veryfast")`, and emitting `nodes._notify(name)` on completion.
   - Include `wait` inside `nodes.wait_full_video(folder, timeout)` so tests and shutdown wait cleanly for partial builds too.
   - Keep `partial_video.build(...)` callable directly (synchronously) for existing unit tests, with optional `blend_seams=True, preset="medium"` defaults so direct callers are unbroken, while on-demand draft builds pass `blend_seams=False, preset="veryfast"`.
2. **New HTTP route: `POST /h3c/timeline/video/build` (`routes.py` + `timeline_node.py`):**
   - Accepts `{name, timeline, settings, quality?: "draft" | "master"}` (default `"draft"`).
   - Authorizes via `authorize_sequence(name, managed_owner, "full_video")`.
   - Validates `quality in ("draft", "master")`. If `quality == "master"` and timeline is not complete (or blocked by missing layers / unchecked replacements / soundtrack error), returns `{ok: false, error: "..."}` with HTTP 400 (or `ok: false` matching `/h3c/timeline/status` error style).
   - Resolves the active mode (`full`, `so_far`, `partial`, or track mode):
     - If already current at the requested (or higher) quality, starts nothing and returns the current status (`ok: true`).
     - Otherwise starts the appropriate background build (`draft` or `master`, or promoted `master` when zero seams exist on complete standard timeline), and immediately returns the status payload with `video_export.building = true` (and `full_video_building` / `preview_video_building`).
   - Background worker records the result in `manifest.json` under `sequence_lock` (only if the current sources still match the build fingerprint) and calls `_notify(name)`.
3. **External Timeline API & In-Repo CLI Callers *(design calls)*:**
   - **Managed Timeline API (`h3_continuity/timeline_api/service.py`, `artifacts.py`, `planning.py`):**
     - `GET /h3c/api/v1/projects/{id}` MUST preserve its existing contract of exposing only verified immutable API artifacts in `status["full_video"]` — never leaking raw native `/view` descriptors (`draft_video`, `preview_video`, `partial_video`) into API v1 project payloads. `planning.native_status()` calls `request_status(..., materialize=False, include_cached_videos=False)` (or `service.get_project()` strips native video descriptors before attaching the verified job artifact `full_video`). Attached Studio nodes (`projectAttached === true`) continue displaying only verified job artifacts and do not call the unmanaged `/h3c/timeline/video/build` route.
     - `artifacts.py` continues to materialize **master** `{name}_full.mp4` reliably: `request_status(..., materialize=True)` builds `master` quality, and `artifacts.py` waits via `nodes.wait_full_video(folder)` (or runs synchronously via `background=False`) so completed API jobs always snapshot the verified seam-blended master without racing a background thread.
   - **In-repo CLI callers (`examples/external_timeline.py`, `docs/EXTERNAL-TIMELINE.md`, `tools/smoke.py`):**
     - Keep `/h3c/timeline/status` strictly read-only (no hidden auto-join flag). Update `examples/external_timeline.py` (and `docs/EXTERNAL-TIMELINE.md`) and `tools/smoke.py` to explicitly invoke `POST /h3c/timeline/video/build` (`quality: "master"`) and poll `/h3c/timeline/status` until `full_video` is ready.

### 4. Studio & Editor UI Behavior

1. **Player view switching & "Full video" button (`web/h3c_studio.mjs`, `web/h3c_timeline_editor.mjs`, `web/h3c_timeline.js`):**
   - **Button enablement:** `fullButton` is enabled whenever `status?.video_export?.can_build` is `true` (not gated on `fullUrl` already existing!).
   - **Button label:**
     - Complete timeline: `Full video` (or `Full video · building…` while building).
     - Incomplete timeline (so far): `Video so far · N/M` (using `video_export.boxes` / `video_export.total`, even before built!).
     - Incomplete timeline (`video_slices` partial): `Partial video · N/M`.
   - **On click (`Full video`):**
     - If `video_export.ready` is `true` and `fullUrl` exists: switch immediately to `full` view and play.
     - If `video_export.ready` is `false` (not built yet, or stale after a new render/edit):
       - Switch view to `'full'`, set a `pendingAutoPlay` state, show the progress indicator (`Building fast preview…` / `Building video so far…` / `Building partial video…`), and call `host.buildVideo('draft')` (`POST /h3c/timeline/video/build`).
       - When `h3c-full-video` triggers status refresh and `fullUrl` arrives, load and display the video automatically (respecting any pending seek target, e.g., from Bridges).
   - **Stale video after edit/render while already in `full` view:**
     - If the user is currently viewing `full` and renders a new clip or edits the timeline, do NOT auto-rebuild in the background. Show a clear non-blocking indicator/banner (`Timeline changed — click Full video to refresh preview`) or keep the button clickable to refresh on demand.
   - **Default view stays `'take'`:**
     - In `refreshPlayer()`, change the default view fallback (`const view = this.view ?? 'take'`) so finishing a render never hijacks the viewer away from the active clip take unless the user clicked **Full video**.
2. **"Export master" button (`web/h3c_studio.mjs`):**
   - Add an `exportMasterButton` in the player views bar alongside `fullButton` / `fullLinks`:
     - Visible when `status?.video_export?.mode === 'full'` and `status.video_export.needs_master` is `true` (complete timeline with unblended seams or track master not yet built).
     - Label: `Export master` (or `Exporting master…` with `aria-busy="true"` while `building && building_quality === 'master'`).
     - Tooltip: explains that it blends continuation seams and writes the final `{name}_full.mp4` for download.
     - On click: calls `host.buildVideo('master')`, shows progress in `exportStatus` (`Exporting master full video…`). When `h3c-full-video` finishes, `video_export.quality` becomes `'master'`, `master_ready` becomes `true`, the button hides (or shows a subtle `Master ready` state), and `Open` / `Download` links point to `{name}_full.mp4`.
   - **Badge & download clarity:**
     - When viewing a complete timeline in `full` view with `video_export.quality === 'draft'` and `needs_master === true`, show badge `Draft preview · seams not blended` so the user always knows whether they are watching the fast draft or the final master.
     - `Open in new tab` and `Download` links (and top-bar `downloadVideo`) remain tied to the currently built file (labeled/titled clearly as `draft` vs `master` / `video so far` / `partial video`), and disabled with a helpful tooltip (`Click Full video or Export master to build the video first`) when no joined file is built yet.
3. **Bridges `"Play region in the full video"` (`web/h3c_bridges.mjs`) & Clip `"Play join"` (`web/h3c_timeline_editor.mjs`) *(design call)*:**
   - **Bridges `previewButton`:** Enable when `item?.region` and `editor.status?.video_export?.mode === 'full'` (even if no joined file exists yet). Clicking it when unbuilt stores the requested `{start, end}` region, calls `host.buildVideo('draft')`, switches to `full` view, and seeks/plays the region once ready.
   - **Clip inspector `Play join` (`joinPreviewRegion`):** Keep visible whenever the clips on both sides of the join are rendered and within the buildable full / so-far / partial range — computing the 24 fps seam region directly from the Timeline when `videoClock` is not yet built. Clicking `Play join` reuses the exact same `Studio` build-and-seek flow (playing the current master if already built, or triggering a fast `draft` build if unbuilt/stale).
4. **Polling (`web/h3c_timeline.js`):**
   - Keep the existing 15-second fallback safety poll ONLY while `status?.video_export?.building || status?.full_video_building || status?.preview_video_building`. Because nothing builds automatically, idle and rendering states incur zero extra polls.

---

## What Is Left to the Builder

- Exact CSS styling/iconography of the `Export master` button and `Draft preview` badge (matching existing Studio toolbar/badge tokens in `web/h3c_studio.mjs`).
- Exact helper function names and module factoring between `nodes.py`, `timeline_node.py`, `partial_video.py`, and `track_output.py`.
- Exact error/status wording refinements consistent with existing Studio copy.
- Updating existing tests (`tests/python/test_video_so_far.py`, `tests/python/test_partial_video.py`, `tests/python/test_track_output.py`, `tests/web/partial_video.test.mjs`, and any full-video browser/UI tests) and adding new tests covering:
  - `/h3c/timeline/status` performs zero joins (read-only cache hit & unbuilt reporting).
  - `H3SaveSegment` and `H3Timeline.finish()` perform zero joins for Timeline runs, while legacy non-timeline `write_full_video` still works.
  - `draft` build skips seam blending and takes the fast `copy=True` path when formats match.
  - Zero-seam complete timeline promotes `draft` directly to `master` (`{name}_full.mp4`).
  - `master` build blends seams, writes `{name}_full.mp4`, and is never downgraded by a subsequent `draft` request.
  - `partial_video` builds asynchronously off `sequence_lock`.
  - `timeline_api/artifacts.py` still receives a verified master `full_video`, and `GET /h3c/api/v1/projects/{id}` never leaks unverified native `/view` descriptors.
  - `examples/external_timeline.py` and `tools/smoke.py` explicitly request `POST /h3c/timeline/video/build` (`quality: "master"`).
  - Studio UI enables **Full video** when unbuilt, triggers `/h3c/timeline/video/build` on click, shows **Export master** when `needs_master`, and handles both Bridges `playRegion` and Clip `Play join` when unbuilt.
- Updating [docs/TIMELINE-FULL-VIDEO.md](file:///d:/development/rambrogi/work/ComfyUI-H3-Continuity-Studio/docs/TIMELINE-FULL-VIDEO.md), [docs/EXTERNAL-TIMELINE.md](file:///d:/development/rambrogi/work/ComfyUI-H3-Continuity-Studio/docs/EXTERNAL-TIMELINE.md), and running `node tools/module_versions.mjs --write`.
