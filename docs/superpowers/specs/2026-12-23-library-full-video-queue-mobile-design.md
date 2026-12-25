# Design Spec: Fast Folder-First Project Library, Instant Sequential Full Video, Queue Hardening, and Mobile UI Fixes

**Date:** 2026-12-23  
**Repository:** `ComfyUI-H3-Continuity-Studio`  
**Status:** Draft (pending user approval)

---

## 1. Intent & Why

Five production pain points currently degrade the Studio experience on larger projects and mobile devices:

1. **Slow Project Library + flat list overload:** Opening the Project Library executes a full-table scan of `projects` including multi-MB `timeline_json` and `story_settings_json` blobs, parses JSON per project, reads every project's `manifest.json` from disk (`O(N)` filesystem I/O), and renders every project row at once. Mutations (`update_meta`, `trash`, `restore`, `duplicate`) also call `_load_all_items()`, making bulk edits `O(N²)`. In addition, projects can be unfoldered (`folder = ""`), so users with many projects immediately see a huge unsorted list.
2. **Slow / failing Full Video preview:** Clicking **Full video** or **Video so far** triggers a server-side `POST /h3c/timeline/video/build` join. Whenever `tracks` are enabled (`track_output.py`), or any clip has `trim_in > 0`, an in-place `edit` bridge, or mixed stream parameters (`media.py`), the server decodes every frame to uncompressed RGB in Python and software-re-encodes with `libx264`. On multi-clip projects this takes minutes, and if a queued render finishes mid-join, the fingerprint changes and the freshly written MP4 is discarded (`discarded_written = True`), leaving the user with no playable video.
3. **Full Video breaks queued renders silently:** While `QueueFeed` feeds a multi-clip render batch (`DEFAULT_AHEAD = 3` runs at a time), opening Full Video starts a heavy server-side build that grabs `sequence_lock`, runs `stacks.substitute(..., make=True)` synchronously under the lock, saturates CPU with unbounded `libx264` threads, and rewrites `manifest.json` via a fixed `.tmp` filename without Windows retry. Meanwhile, `runState()` does not check `response.ok` and queries `/queue` and `/history` in parallel (creating a queue→history handoff race), `QueueFeed.reconcile()` has no concurrency guard and permanently kills the feed on a single `'gone'` lookup, and `progressText()` hides `feed.note` whenever `watch.running` is still true—so the user sees **no error**, only that remaining held items never queue.
4. **Mobile "More" page misaligned icons:** On mobile (`max-width: 600px`), `.h3cx-mobile-more` displays three bordered text-only buttons (`Story`, `Cast`, `References`) above six icon-only borderless `projectActions` buttons (`Undo`, `Redo`, `History`, `New project`, `Project settings`, `Download video`) whose labels are screen-reader-hidden (`.h3ci-sr`) and whose desktop compact padding (`4px !important`) misaligns every icon.
5. **Mobile Timeline bridge broken:** In `@media (max-width: 600px)`, `.h3cx-studio button { min-height: 44px; padding: 8px 10px; }` has higher CSS specificity `(0,1,1)` than `.h3ct-bridge-mark` `(0,1,0)` and `.h3ct-marker` `(0,1,0)`. Both rotated 45° diamond `<button>` overlays expand into oversized crooked slabs overflowing the track/ruler. Tapping a bridge also leaves the mobile Clip inspector scrolled to the top rather than scrolling to `bridgeDetails`, and `.h3sw-body` / `.h3cb-*` indenting cramps narrow phone viewports.

---

## 2. Goals, Non-Goals, Anti-Goals & Constraints

### Goals
- **G1 (Library speed & mandatory folders):** Opening the Project Library returns in milliseconds using SQLite metadata only (zero `timeline_json` / `story_settings_json` reads, zero per-project disk `manifest.json` scans). Every project is guaranteed to belong to a folder (default `"General"`). Opening the library displays **only folders first**; selecting a folder expands and loads **only that folder's projects**.
- **G2 (Instant Full Video preview):** Opening **Full video**, **Video so far**, or **Play join** starts playback instantaneously (<100 ms) by playing rendered clip/bridge takes sequentially in the browser when no current Master MP4 exists on disk—without triggering any server-side video join. Full transport controls (play/pause, unified scrubber, playhead sync, J/K/L shuttle, frame step, In/Out range loop, loop-to-start, soundtrack audio sync, and Windows `letGo()` file-handle release) work identically across sequential and single-MP4 modes.
- **G3 (Explicit Master Export):** Exporting a single merged MP4 file (**Export master** / **Download video**) remains available on demand, never interrupts active render queues, and plays directly as a single `<video>` once built and up-to-date.
- **G4 (Resilient `QueueFeed` + visible failures):** `QueueFeed` tolerates transient HTTP/handoff glitches during renders and exports, never stops on a single false `'gone'`, retries transient `/prompt` errors when topping up, and **always** surfaces a visible status/notice if a feed stops early—even while in-flight runs are still executing.
- **G5 (Clean mobile More & Bridge UX):** Every button in Mobile "More" shows an aligned icon + visible text label in uniform touch rows; Timeline bridge diamonds and ruler markers keep crisp diamond geometry with 44×44 invisible touch targets, scroll directly to the Bridge panel when tapped, and fit cleanly down to 320px viewports.

### Non-Goals
- Multi-level nested subfolders (folders remain single-level, matching the existing Studio library model).
- Client-side WebCodecs/FFmpeg.wasm MP4 muxing or browser-side video blending (blended seam encoding stays server-side via explicit **Export master**).
- Replacing ComfyUI's `/prompt`, `/queue`, or `/history` endpoints.
- Redesigning desktop Studio navigation or desktop Timeline bridge styling.

### Anti-Goals
- Never open more than **2 `<video>` elements** concurrently in the sequential player (Chrome's HTTP/1.1 connection pool per origin is 6; saturating it would starve ComfyUI `/prompt`, `/queue`, `/history`, and `/h3c/timeline/status`).
- Never auto-trigger `POST /h3c/timeline/video/build` merely from opening Full Video, switching views, or clicking Play join when clips can be played sequentially.
- Never allow deleting the default `"General"` folder or assigning a project to an empty `""` folder.
- Never silently swallow a `QueueFeed` early stop without showing the reason to the user.

### Constraints
- Must preserve **MCP parity** (`AGENTS.md` / `.agents/skills/h3-mcp-parity/SKILL.md`): every changed/added HTTP route parameter or behavior must stay synced with `mcp_adapter/`, `h3_continuity/agent_api/coverage.json`, `docs/MCP.md`, `guide/automation/mcp.md`, and `skills/h3-continuity-*/SKILL.md`.
- Must keep `mcp_adapter/` strictly free of ComfyUI, `torch`, `folder_paths`, and `av` imports.
- Must maintain Windows file-handle safety (`letGo()` releasing `<video>` and `<audio>` `src` before takes move; unique atomic temp files + Windows `os.replace` retry).
- Must stamp `web/` module imports with `node tools/module_versions.mjs --write` and pass `--check`.
- Must follow Modern Web Guidance retrieved for this task (`accordion`, `form-factor-adaptation`, `lazy-load-video-and-audio`).

---

## 3. Approaches Considered & Selected

### Item 1 — Project Library Performance & Mandatory Folders
- **Considered A:** Virtualized flat list with pagination. *Rejected:* Doesn't solve mandatory folder organization and still fetches/parses across all projects on open.
- **Selected B (Folder-first lazy accordion + SQLite scalar queries + mandatory `"General"` folder):**
  - Migrates all unfoldered projects into `"General"`, requires a non-empty folder everywhere, computes view & folder counts via scalar SQLite queries (zero blob reads, zero disk manifest reads on open), and loads only the selected folder's projects on expansion.

### Item 2 — Full Video Preview Performance
- **Considered A:** Keep server-side fast draft concat (`stream copy`) and fix edge cases. *Rejected:* `stream copy` fails whenever clips have `trim_in > 0`, `edit` bridges, multi-track switches, or mixed codecs/imports, falling back to multi-minute Python RGB software re-encode.
- **Selected B (Client-side dual-`<video>` sequential playlist player + Master MP4 fast-path):**
  - Plays clips/bridges sequentially in the browser with at most 2 `<video>` elements (active + preloaded next) and synced soundtrack `<audio>`, giving instant playback regardless of trims, bridges, or mixed codecs. If an up-to-date Master MP4 (or split-source Partial MP4) is already on disk, plays that single MP4 directly; otherwise **Export master** builds a downloadable MP4 explicitly on demand.

### Item 3 — Queue Feed Breaking
- **Selected (Defense in depth across client + server):**
  1. Opening Full Video no longer hits `/h3c/timeline/video/build` at all.
  2. Harden `runState()` + `QueueFeed` against transient HTTP errors, `/queue`→`/history` handoff races, overlapping `reconcile()` calls, and silent stops.
  3. Harden explicit backend builds (`stacks.substitute` off `sequence_lock`, unique temp file + retry in `store._dump_manifest()`, bounded CPU threads for background `libx264`/`libx265`).

### Items 4 & 5 — Mobile More Page & Mobile Timeline Bridge
- **Selected:** Minimal, targeted CSS & DOM fixes honoring WCAG 2.5.5 (44×44 touch targets), WCAG 1.4.10 (no overflow at 320px), and Modern Web Guidance (`form-factor-adaptation`).

---

## 4. Detailed Architecture

### 4.1 Fast Project Library & Mandatory Folders

#### Data Model & SQLite Schema (`h3_continuity/studio_db.py`)
1. **Default folder constant:**
   - `DEFAULT_FOLDER = "General"` exported from `h3_continuity/studio_db.py`.
2. **Schema additions (idempotent migration in `_ensure_schema` / `_ensure_initialized`):**
   - Add column `checkpoint_name TEXT NOT NULL DEFAULT ''` to `projects` (via `PRAGMA table_info(projects)` check + `ALTER TABLE projects ADD COLUMN checkpoint_name TEXT NOT NULL DEFAULT ''` for existing DBs, and directly in `_SCHEMA_SQL` for fresh DBs).
   - Add covering index `CREATE INDEX IF NOT EXISTS idx_projects_rev_updated ON projects(revision, updated DESC, id ASC)` (and keep existing `idx_library_meta_folder` and `idx_library_meta_view`).
   - One-time idempotent migration `migrate_mandatory_folders_if_needed(target)` (tracked via `studio_meta` key `'mandatory_folders_v1'`):
     1. Ensure `"General"` exists in `library_folders`.
     2. Backfill `projects.checkpoint_name` from `story_settings_json` (`json_extract` or Python parse once during migration) for all rows where `revision > 0` and `checkpoint_name = ''`.
     3. Insert missing `library_meta` rows (with `folder = 'General'`, computed `content_hash`, `created`, `updated`) for any `projects` row (`revision > 0`) lacking a `library_meta` row.
     4. Update any `library_meta` row where `TRIM(folder) = ''` to `folder = 'General'`.
     5. Refresh `projects_fts` only for the project IDs updated in steps 3–4 (never scanning untouched rows).
   - In `_ensure_schema`: always ensure `INSERT OR IGNORE INTO library_folders (name, created) VALUES ('General', ...)` so fresh databases start with `"General"` ready.
3. **Enforcing the mandatory folder invariant:**
   - `studio_db.DEFAULT_FOLDER = "General"`.
   - `studio_db.meta_upsert(project_key, ..., folder=...)`:
     - When `folder is None`: preserve `existing["folder"]` if non-empty, else default to `DEFAULT_FOLDER`.
     - When `folder is not None`: normalize via `_normalize_folder_name(folder, allow_empty=False)` — rejects empty/whitespace strings with `ValueError("Every project must belong to a folder.")`.
     - Always `INSERT OR IGNORE INTO library_folders (name, created)` for the resolved folder.
   - `studio_db.folder_rename(old_name, new_name)`:
     - Rejects renaming `DEFAULT_FOLDER` (`ValueError("The default 'General' folder cannot be renamed.")`).
     - Returns `(new_clean, affected_project_ids)` (or helper returns affected IDs so FTS only updates those projects!).
   - `studio_db.folder_delete(name, move_to: str | None = None)`:
     - Rejects deleting `DEFAULT_FOLDER` (`ValueError("The default 'General' folder cannot be deleted.")`).
     - Resolves `target = _normalize_folder_name(move_to) if (move_to and move_to.strip()) else DEFAULT_FOLDER`.
     - Rejects `target == cleaned` (`ValueError("Choose a different destination folder.")`).
     - Ensures `target` exists in `library_folders`, moves all `library_meta` rows from `cleaned` to `target`, deletes `cleaned` from `library_folders`, and returns affected `project_key`s so FTS only updates moved rows.
   - `project_store.save_current(..., folder: str | None = None)`:
     - Accepts optional `folder` kwarg; passes through to `_upsert_meta_and_fts_in_tx`.
     - In `_upsert_meta_and_fts_in_tx`: uses explicit `folder` (validated non-empty) if provided, else existing non-empty `meta.folder`, else `studio_db.DEFAULT_FOLDER`; ensures `library_folders` contains it.
     - Persists `checkpoint_name = str(settings.get("legacy_checkpoint_name") or "")` into `projects.checkpoint_name`.
   - `project_store.import_json(payload, *, folder: str | None = None)`:
     - Accepts optional `folder` (from arg or `payload.get("folder")` / `metadata.get("folder")`), defaulting to `DEFAULT_FOLDER`.
   - `project_store.duplicate_project(project_id, new_title=None)`:
     - Inherits source project's `folder` (falling back to `DEFAULT_FOLDER`).
   - `project_store.sync_folder_fts(project_ids: list[str], folder: str)`:
     - Updates `projects_fts` ONLY for `project_ids` (selecting only their rows, not the whole table—or reading existing `title, sequence, body` from `projects_fts` and re-inserting with the new `folder` without touching `timeline_json` at all!). Reading `(project_key, title, sequence, body)` directly from `projects_fts WHERE project_key IN (...)` makes folder rename/delete `O(K)` with **zero** `timeline_json` parsing!

#### High-Performance Library Queries (`h3_continuity/library_service.py`)
1. **Rendered-count mtime cache:**
   - Process-wide cache `_RENDERED_CACHE: dict[str, tuple[int, int, int | None]]` mapping `sequence_dir -> (mtime_ns, size, count)` (guarded by a lightweight `threading.Lock`).
   - `_rendered(sequence)` stats `manifest.json` (`os.stat`); if `(st_mtime_ns, st_size)` matches the cache entry, returns immediately without reading or parsing JSON. Missing manifest caches `(-1, -1, 0)` only transiently (re-checked via `os.stat` which raises `FileNotFoundError` in microseconds).
   - **Crucial:** `_rendered()` is ONLY called for the projects actually returned in the response (`projects` list) plus (if computing `empty` view count) the small subset of non-trashed rows where `box_count = 0`—**never** for every project with `box_count > 0` during folder-only open!
2. **Scalar-only SQLite listing (zero `timeline_json`, zero `story_settings_json`):**
   - `_load_scalar_rows()` executes a single `LEFT JOIN` query:
     ```sql
     SELECT p.id, p.title, p.sequence, p.box_count, p.duration_s,
            p.checkpoint_name, p.created AS p_created, p.updated AS p_updated,
            m.folder, m.pinned, m.archived, m.trashed_at,
            m.custom_title, m.origin, m.content_hash,
            m.created AS m_created, m.updated AS m_updated
     FROM projects p
     LEFT JOIN library_meta m ON m.project_key = p.id
     WHERE p.revision > 0
     ```
   - Notice: zero `timeline_json`, zero `story_settings_json`, zero `workflow_snapshot_json`, zero per-row `json.loads()`, zero per-row `sync_project_index()`.
   - If any row still has `m.folder IS NULL` (e.g. written directly by a test bypassing `save_current`), lazily normalize `folder = studio_db.DEFAULT_FOLDER` in memory and sync once.
   - Duplicate annotation runs in memory over lightweight scalar tuples (`(id, title, box_count, content_hash)`), taking <1 ms for 1,000+ projects.
   - View counts (`active`, `pinned`, `archived`, `trash`, `duplicates`, `empty`, `all`) and per-folder counts for the **currently requested `view`** are computed from those scalar rows:
     - Note: for folder counts in `list_projects(view=...)`, each folder object is `{"name": name, "count": view_count, "total": non_trashed_count}` so the folder badge accurately shows how many projects exist in the active view (`active`, `pinned`, `archived`, `trash`, `empty`, `all`) while keeping `"count"` backwards-compatible (`count` = count in the current view; for `view='active'` this is active projects in that folder).
3. **`include_projects: bool = True` parameter on `GET /h3c/library/projects`:**
   - Default `True` preserves 100% backwards compatibility with existing callers and MCP tools.
   - When `include_projects=0` / `False`: returns `{"ok": True, "projects": [], "folders": folders, "counts": counts, "default_folder": "General"}` — **zero** `manifest.json` reads for non-empty projects and minimal JSON payload!
   - When `include_projects=1` (e.g., expanding one folder `folder=Client+A`, or searching `q=hero`, or viewing `duplicates`): filters first (`view`, `folder`, `q`), sorts, and ONLY THEN populates `rendered` via the mtime-cached `_rendered()` for the matched rows!
4. **`O(1)` `_get_item(project_id)`:**
   - Replace `_get_item` scanning `_load_all_items()` with a single-row SQLite lookup on `projects LEFT JOIN library_meta WHERE p.id = ? AND p.revision > 0`, computing `is_duplicate` / `duplicate_group` via a targeted query matching the row's `content_hash` or `(LOWER(title), box_count)` (not scanning the entire DB!).
   - Bulk operations (`bulk_action`) run `O(K)` for `K` selected IDs instead of `O(K * N)`.
5. **Routes (`h3_continuity/routes.py` & `h3_continuity/agent_api/projects.py`):**
   - `GET /h3c/library/projects`: parse `include_projects` query param (`query.get("include_projects", "1").lower() not in ("0", "false", "no")`).
   - `POST /h3c/library/folders`: pass `move_to=body.get("move_to", "")` to `library_service.manage_folder`.
   - `POST /h3c/projects/{id}/save`: pass optional `folder=body.get("folder")` to `project_store.save_current`.
   - `POST /h3c/agent/projects/save`: accept optional `folder` and pass to `project_store.save_current`.
   - `POST /h3c/projects/import`: pass optional `folder=body.get("folder")` to `project_store.import_json`.
   - *Design decision:* Managed API v1 `POST /h3c/api/v1/projects` (`timeline_api` / `records.sqlite3`) stays untouched because Managed API projects live outside the Studio Project Library and have strict versioned v1 schemas.

#### Folder-First Lazy Library UI (`web/h3c_library_manager.mjs`)
1. **Initial open state:**
   - When `open()` runs with empty search query (`!this.query.trim()`) and a folder-grouped view (`active`, `pinned`, `archived`, `trash`, `empty`, `all`), **no folder is expanded initially** (`this.expandedFolder = null`, `this.folder = ''`).
   - Calls `GET /h3c/library/projects?view=<view>&include_projects=0&sort=<sort>&dir=<dir>`.
   - Renders **only the folder list** inside `.h3cl-list`:
     - Built using native `<details class="h3cl-folder-group">` + `<summary class="h3cl-folder-summary">` per Modern Web Guidance (`accordion` guide):
       - Custom rotated chevron `::before` / inline SVG marker directly before the folder icon + folder name + count badge (`N projects`), no headings inside `<summary>`.
       - Inline folder actions (`Rename`, `Delete`) on the right side of custom folder rows (`stopPropagation()` so clicking Rename/Delete never toggles `<details>`). `"General"` shows a subtle `Default` tag and omits Rename/Delete buttons.
       - In `active` view, all folders are shown (including empty custom folders with `0` so newly created folders are immediately visible). In `pinned` / `archived` / `trash` / `empty` views, only folders with `count > 0` in that view are shown (or an empty-state message if none).
2. **Selecting / expanding a folder:**
   - Clicking a collapsed folder `<summary>` (or selecting a folder from the filter dropdown):
     - Sets `this.expandedFolder = folderName` and collapses any previously open folder (so **only that selected folder's projects** are expanded and mounted in the DOM).
     - Fetches `GET /h3c/library/projects?view=<view>&folder=<name>&sort=<sort>&dir=<dir>&include_projects=1` (showing a lightweight `Loading…` line inside `.h3cl-folder-body` while in flight).
     - Renders ONLY that folder's project rows inside its `.h3cl-folder-body`.
     - Clicking the open folder's `<summary>` again collapses it (`this.expandedFolder = null`, `this.projects = []`), returning to the compact folders-only list.
3. **Search & Duplicates views:**
   - Typing in Search (`this.query.trim() !== ''`): switches to flat cross-folder search results (`GET /h3c/library/projects?q=...&view=...&folder=<optional>&sort=...&dir=...&include_projects=1`) displaying each matching project with its folder pill badge. Clearing Search returns to the folder-first view.
   - Switching to `duplicates` view: loads duplicate groups directly (`include_projects=1`) so cross-folder duplicates can be compared side by side and cleaned up with **Select extras**.
4. **Folder deletion with target picker:**
   - Clicking `Delete` on a custom folder opens `.h3cl-banner-confirm` with:
     - `"Delete folder “<name>”? Move its projects to:"` + `<select>` listing all other folders (defaulting to `"General"`).
     - Submits `POST /h3c/library/folders` with `{action: "delete", name, move_to}`.
5. **Mandatory folder in Move & Bulk Move:**
   - Remove the `(No folder)` `<option value="">` from both per-row Move and Bulk Move `<select>` controls. List all existing folders (ensuring `"General"` is always present) plus `+ New folder…`.
6. **New Project dialog folder picker (`web/h3c_studio.mjs`, `web/h3c_timeline.js`, `web/h3c_project_switch.mjs`):**
   - `LibraryManager` passes `{defaultFolder: this.expandedFolder || 'General'}` when invoking `adapter.createProject({folder})`.
   - `Studio.openNewProject({folder} = {})`:
     - Adds a required **Folder** `<select>` (populated asynchronously from `GET /h3c/library/projects?include_projects=0`, immediately seeded with `['General']` + any cached folders so the dialog opens instantaneously) plus a `+ New folder…` option that reveals an inline folder-name `<input>`.
     - Default selection: passed `folder`, else current project's folder (if known), else `"General"`.
   - `TimelineHost.newProject({title, folder})`:
     - Resolves `cleanFolder = (folder || '').trim() || 'General'`.
     - If the user typed a brand-new folder name, creates the folder immediately via `POST /h3c/library/folders {action: 'create', name: cleanFolder}`.
     - *Design decision (preserving blank-draft semantics):* If `title` is empty, keeps the project as an unsaved blank draft (`revision: 0`, no empty `"Untitled project"` DB row created yet) and stores `this._pendingFolder = cleanFolder` so the very first `projectStore.saveNow()` sends `folder: this._pendingFolder` and clears it once saved (`revision >= 1`). If `title` is non-empty, saves immediately as today with `folder: cleanFolder`.
     - `createTimelineProject(host, title, {folder, ...})` also accepts and forwards `folder` to `projectStore.saveNow`.

#### MCP & Documentation Parity for Item 1
- `mcp_adapter/src/h3c_mcp/tools/library.py`:
  - `h3_library_search(..., include_projects: bool = True)`: passes `include_projects='1' if include_projects else '0'`.
  - `h3_library_folders(action, name, new_name='', move_to='')`: passes `move_to` when `action == 'delete'`; documents `"General"` protection.
  - `h3_library_update_meta`: document that `folder` must be non-empty if supplied.
- `mcp_adapter/src/h3c_mcp/tools/projects.py`:
  - `h3_save_project` and `h3_project_import_json`: add optional `folder: str = ''` forwarding to `POST /h3c/agent/projects/save` and `POST /h3c/projects/import`. (`h3_create_project` / Managed API v1 stays untouched.)
- Update `docs/MCP.md`, `guide/automation/mcp.md`, `guide/output/full-video-and-projects.md` (if present), and `skills/h3-continuity-api/SKILL.md`.
- `coverage.json`: verify no new uncovered routes exist (all changes extend existing `mcp_covered` routes).

---

### 4.2 Instant Sequential Full Video Player

#### New Module: `web/h3c_sequence_player.mjs`
Pure ES module (zero ComfyUI imports, fully unit-testable in Node with `fake_dom.mjs`).

##### A. Pure Playlist Builder: `buildSequencePlaylist(state, status, viewUrl)`
Given `editor.state`, `editor.status`, and `host.viewUrl`:
1. Computes timeline spans using `tracks.outputSpans(state, durationFn)` and `tracks.visibleSpans(state, durationFn)` (with `durationFn = (box, idx) => visibleFrames(state, idx)`), identical to `videoClock()`.
2. Walks the spans in playback order to emit an ordered `segments` array:
   - Each segment:
     ```js
     {
       id: string,               // stable segment key (e.g. "box:<id>", "bridge:<id>", or "gap:<start>")
       kind: 'box' | 'bridge' | 'gap',
       boxId: string | null,
       clipNumber: number | null,// 1-based display clip number
       url: string | null,       // viewUrl(file) (null for 'gap')
       sourceStartSec: number,   // trim/edit offset inside source MP4 (0 for 'gap')
       sourceEndSec: number,     // end time inside source MP4 (duration for 'gap')
       outputStartSec: number,   // start time on unified full-video clock
       outputEndSec: number,     // end time on unified full-video clock
       timelineStartFrame: number,
       timelineFrames: number,
       movesTimeline: boolean,   // false for inserted bridges, true for boxes, edit bridges, & gaps
     }
     ```
   - **Multi-track (`tracks.enabled(state)`) spans, gaps & `overlap_switches` (*design decision*):**
     - Walks `tracks.visibleSpans(state, durationFn)` in playback order (interleaving active insertion bridges at their exact seam frame).
     - Empty multi-track gaps (`id === null`) emit lightweight synthetic black/silent timer segments (`kind: 'gap'`), driven by `performance.now()` in the rAF tick while advancing the playhead and keeping soundtrack `<audio>` running across the gap.
     - `overlap_switches` are approximated as clean hard cuts at `sw.at` (`tracks.visibleSpans` already switches active clip at `sw.at`), leaving crossfades (`fade > 0`) and split `switch.sound` to **Export master** (noted in the preview badge when present). This preserves the hard `<= 2 <video>` element connection budget while keeping multi-track previews instantaneous.
     - For split spans of a single clip (e.g. a clip visible before and after an upper-track overlay), `sourceStartSec` accounts for the span's frame offset inside that clip (`span.start - box.start`).
   - **File resolution:**
     - Box: `entry = statusById.get(box.id)`; prefers `entry?.stack?.file ?? entry?.video?.file ?? (entry?.video?.filename ? entry.video : null)`.
     - If `entry?.stack?.file` is used: `stacked = true`, so base `sourceStartSec = 0` (already trimmed/composited). Otherwise `sourceStartSec = (box.trim_in ?? 0) / FPS`.
     - Bridge (`bridgeStatusOf(box.id)`): `bridgeEntry?.video?.file ?? (bridgeEntry?.video?.filename ? bridgeEntry.video : null)`.
   - **Bridges handling:**
     - **Insertion / FLF2VA bridge** (`mode !== 'replace' && mode !== 'edit' && !bypass`): emitted right before its target box with `movesTimeline: false`, `timelineStartFrame: seamFrame`, duration `bridge.frames / FPS`. If the bridge video isn't rendered yet, skip emitting the bridge segment (and note `Bridge pending` in the preview badge) so rendered clips still play immediately.
     - **In-Place Edit bridge** (`mode === 'edit' && !bypass`): when its bridge video is rendered, trim `bridge.left / FPS` off the end of the preceding box segment, insert the edit bridge segment (`0 .. (left + right) / FPS`, `movesTimeline: true`, advancing from `seam - left` to `seam + right`), and advance the following box segment's `sourceStartSec` by `bridge.right / FPS`. If the edit bridge isn't rendered yet, fall back to playing the unmodified clips across the cut.
   - **Loop-to-start 1-frame trim:** If `isLoopTrimActive(state)` and the final box is included, shorten the final box segment by `1 / FPS` (`sourceEndSec -= 1 / FPS`, `outputEndSec -= 1 / FPS`), matching `videoClock()`.
   - **Contiguous rendered prefix ("Video so far" vs "Full video"):**
     - Stop collecting segments at the first **box** along playback order (`visibleSpans` on multi-track, `state.boxes` on single-track) that has no playable video file (so frame timing from `0` stays continuous, matching `so_far` semantics).
     - `renderedBoxes`: distinct rendered prefix boxes covered; `totalBoxes`: `state.boxes.length`.
     - `mode`: `'none'` if no playable box segment exists; `'full'` if all boxes covered; `'so_far'` if a non-empty prefix is covered.
     - Also builds `clock`: `[[outputStartFrame, frameCount, timelineStartFrame, movesTimeline ? 1 : 0], ...]` matching `videoClock` format so `timelineFrame()` and `videoSeconds()` work identically!
3. **Soundtrack audio windows (`in_full_video: true`):**
   - Matches server-side `audio_tracks.marked()` semantics: when **any** `audio_clip` has `in_full_video === true` and resolves to a playable file, **mute the `<video>` slots** so the soundtrack **replaces** H3's clip audio (never double-playing clip audio underneath the soundtrack).
   - Resolve soundtrack file descriptor in order:
     1. `status?.soundtrack_files?.[clip.slot]` — additive field returned by `POST /h3c/timeline/status` (`h3_continuity/takes.py`) using `audio_tracks.marked(parsed, manifest.get("reference_audio"))`, which covers uploaded `clip.file`, `reference_replacements`, **and** wired ComfyUI audio node snapshots stored in `manifest["reference_audio"]`!
     2. Fallback client-side lookup: `state.reference_replacements?.[clip.slot]?.file ?? clip.file` (for offline/unit-test states).
   - Compute exact playback windows on the output clock using `timelineAudioParts(state)`, `resolveWindows(clip, boxSpans)`, and `outputWindows(clip, windows, parts)` from `h3c_audio_windows.mjs`, clamped to `[0, totalOutputSec]`.
   - Emit `audioTracks`: `[{ slot, url: viewUrl(file), windows: [{ outputStartSec, outputEndSec, sourceStartSec }] }]` and `replacesClipAudio: boolean`.
4. **Playlist signature (`key`):**
   - Deterministic string hash/concatenation of segment URLs + source/output bounds + audio track URLs/windows so `refreshPlayer()` can detect whether anything actually changed—and **append newly rendered clips without resetting current playback position**!

##### B. Dual-`<video>` Controller: `class SequencePlayer`
- **DOM Structure (`.h3csp-root`):**
  - `.h3csp-stage`: relative container holding **strictly 2 `<video>` elements** (`slots[0]`, `slots[1]`) stacked via absolute positioning (`inset: 0; width: 100%; height: 100%; object-fit: contain`), `playsInline = true`, `controls = false`, explicit `width`/`height` attributes (populated from clip/timeline dimensions per Modern Web Guidance `lazy-load-video-and-audio`).
    - Active slot has `.h3csp-active` (`opacity: 1; z-index: 2; visibility: visible`).
    - Standby preloader slot has `.h3csp-standby` (`opacity: 0; z-index: 1; visibility: hidden; pointer-events: none`).
  - `.h3csp-controls`: compact unified movie control bar below/overlaid at bottom of stage:
    - Play/Pause button (`aria-label`)
    - Unified scrubber (`<input type="range" min="0" max="totalDuration" step="any">`) with subtle clip-boundary tick markers (`.h3csp-ticks`)
    - Time readout (`M:SS / M:SS`) + current clip indicator (`Clip K/N`)
    - Mute/Unmute button (and volume persistence)
    - Fullscreen button (requests fullscreen on `.h3csp-root`, so unified controls stay visible in fullscreen!)
- **Strict Connection Budget (<= 2 `<video>` HTTP connections):**
  - Only `activeSlot` (current segment) and `standbySlot` (next segment `index + 1`, or `0` if `loop` is enabled and on the last segment) ever hold a `src`.
  - Preloading `standbySlot` is gated:
    - Never preload `standbySlot` until `activeSlot.readyState >= 2` (`HAVE_CURRENT_DATA`) OR `remainingInSegment <= 2.5s`.
    - When preloading, set `standbySlot.preload = 'auto'`, `standbySlot.src = nextSeg.url`, and on `loadedmetadata` seek `standbySlot.currentTime = nextSeg.sourceStartSec` (paused, muted while standby!).
    - If `playlist.segments.length === 1`, `standbySlot` stays empty (`removeAttribute('src')`, zero extra connections!).
- **Boundary Handoff:**
  - During playback, a `requestAnimationFrame` loop checks the active slot's `currentTime`:
    - Updates unified `outputTime = seg.outputStartSec + clamp(activeSlot.currentTime - seg.sourceStartSec, 0, segDur)`.
    - Emits `onTimeUpdate(outputTime)` so Studio's Timeline playhead & transport bar track smoothly at 60fps.
    - When `activeSlot.currentTime >= seg.sourceEndSec - 0.025` (or `ended` fires):
      - If inside a `region` (`{start, end, loop}`) and `outputTime >= region.end`: either loop back to `region.start` or pause and complete region playback.
      - Else if there is a next segment (`index + 1 < segments.length`):
        - Pause `activeSlot`, swap `activeIndex += 1` and swap `activeSlot <-> standbySlot`.
        - Ensure new active slot is at `nextSeg.sourceStartSec` (if already preloaded and cued, zero seek delay!), apply `muted` / `volume` / `playbackRate`, call `.play()`, and trigger standby preload for `activeIndex + 2`.
      - Else (end of final segment):
        - If `this.loop`: seek seamlessly to `0` and keep playing.
        - Else: pause at `totalDuration`, emit `onEnded()`.
- **Soundtrack `<audio>` Sync:**
  - Lazily allocates one `<audio preload="metadata">` per unique `audioTracks` entry (typically 0 or 1; capped at 2).
  - On `play()`, `pause()`, `seek()`, and every ~100ms in the rAF tick:
    - Checks whether `outputTime` falls inside any window of that track.
    - If inside a window and player is playing: calculates `expected = window.sourceStartSec + (outputTime - window.outputStartSec)`, corrects drift if `Math.abs(audio.currentTime - expected) > 0.12`, ensures `audio.playbackRate = this.playbackRate`, `audio.muted = this.muted`, and calls `audio.play()`.
    - If outside all windows or player is paused: pauses `<audio>`.
- **Live Playlist Updates (`updatePlaylist(nextPlaylist)`):**
  - When `status` refreshes (e.g. Clip 5 finishes rendering while the user is watching Clips 1–4):
    - If `nextPlaylist.key === this.playlist.key`: no-op!
    - If current segment's URL & bounds still match at the current `outputTime`: update `this.playlist`, extend scrubber max / clip count, update standby preload if the newly rendered clip is now `activeIndex + 1`, and keep playing **without glitching or restarting**!
    - If the currently playing segment itself changed (e.g. user swapped takes or trimmed the active clip): preserve `wasPlaying` and `outputTime`, clamp to new duration, and seek cleanly to the same moment.
- **Resource & Windows File-Handle Release (`release()`):**
  - Cancels rAF, pauses both `<video>` slots and all `<audio>` elements, calls `removeAttribute('src')` + `.load()` on every media element, clears references. Called automatically by `Studio.setScreen()` and `Studio.letGo()`.

##### C. Integration in `web/h3c_studio.mjs` & `web/h3c_timeline_editor.mjs`
1. **When `openFullView()` is clicked (`h3c_studio.mjs:2125`):**
   - Check if an up-to-date assembled MP4 already exists on disk (`fullUrl && exportState?.ready !== false`, covering an already-exported Master MP4, a user-exported `so_far` MP4, or a split-source `partial` MP4):
     - If YES: switch to `view = 'full'` and play that single `<video>` (existing fast path).
   - Otherwise, build the sequential playlist (`buildSequencePlaylist(editor.state, editor.status, file => this.host.viewUrl(file))`):
     - If `playlist.segments.length > 0`: switch to `view = 'full'` immediately and start `SequencePlayer` — **ZERO calls to `this.host.buildVideo()`**!
     - Only if `playlist.segments.length === 0` AND `exportState?.can_build && !attached` (e.g. a split-source partial video where clip 1 is unrendered and only the server can splice the source video): fall back to `this.host.buildVideo?.('draft')`.
2. **When `playRegion({start, end, view: 'full', loop})` is clicked (Bridges "Play join", In/Out range loop):**
   - If a current assembled MP4 (`fullUrl && exportState?.ready !== false`) exists: play region on that `<video>` (existing behavior).
   - Otherwise if `playlist.segments.length > 0`: switch to `view = 'full'`, mount/reuse `SequencePlayer`, and call `sequencePlayer.playRegion({start, end, loop})` instantaneously—**ZERO backend build**!
3. **Full Button & Explicit Export UX (`refreshPlayer()` — *design decision*):**
   - `fullButton` is enabled whenever `fullUrl` exists OR `playlist.segments.length > 0` OR `(exportState?.can_build && !attached)`.
   - Button label:
     - When single partial video applies: `Partial video · K/N`
     - When `playlist.mode === 'so_far'` (no master yet): `Video so far · K/N`
     - When `playlist.mode === 'full'` (or master exists): `Full video`
   - Badge when in `view === 'full'` using `SequencePlayer`:
     - `mode === 'full'`: `Instant preview · N clips` (with `· overlap cuts approximated` suffix only if `overlap_switches` with `fade > 0` exist)
     - `mode === 'so_far'`: `Video so far · clips 1–K of N · instant preview`
   - **Explicit Export button (`exportMasterButton`):**
     - On complete timelines (`exportState?.mode === 'full'`): labeled **Export master** (`Exporting master…` while building), visible when `!attached && exportState.can_build && !exportState.master_ready`, invokes `this.host.buildVideo?.('master')`.
     - On incomplete timelines (`exportState?.mode === 'so_far'` or `'partial'`): labeled **Export video** (`Exporting video…` while building), visible when `!attached && exportState.can_build && !exportState.ready`, invokes `this.host.buildVideo?.('draft')` (matching `timeline_node.py:2345` which only allows `'draft'` for incomplete timelines).
     - Once the explicit export completes (`exportState.ready === true` and `fullUrl` is set), **Download video** becomes enabled for that MP4, and the export button hides until the timeline changes again.
     - Clicking **Download video** in the header/More menu downloads `fullUrl` when available, and otherwise stays disabled with tooltip `"Click Export master / Export video to build a downloadable MP4 file."`
4. **Unified Player Adapter in `Studio`:**
   - Introduce a small helper `activePlayer()` in `Studio` that returns either `{ kind: 'sequence', player: this.sequencePlayer }` or `{ kind: 'video', video: this.activeVideo() }` or `null`.
   - Route `togglePlayback()`, `stepFrames()`, `shuttle()`, `seekTimeline()`, `timelineFrameOf()`, `playActiveRangeLoop()`, `syncVideoLoop()`, `syncTransport()`, `setScreen()`, and `letGo()` through `activePlayer()` so **every** keyboard shortcut (`Space`, `J`/`K`/`L`, `←`/`→`, `I`/`O`, `S`, `M`) and timeline ruler click works identically in sequential mode!
5. **`TimelineEditor.joinPreviewRegion()` (`web/h3c_timeline_editor.mjs:1353`):**
   - Also allow returning a join preview region when clips around the seam have rendered takes in `this.status` (even if `video_export` is absent or not built yet), so **Play join** is always immediately clickable once adjacent clips are rendered.

---

### 4.3 QueueFeed Reliability & Backend Export Hardening

#### Frontend Queue Hardening
1. **`runState(id)` (`web/h3c_timeline.js:2779-2788`):**
   - Check `/queue` **first**; verify `queueRes.ok` (throw `Error('Queue lookup failed: HTTP ' + queueRes.status)` if `!queueRes.ok`).
   - If `id` is in `queue_running` or `queue_pending`, return `'queued'` immediately (saves a second HTTP request too!).
   - Only if NOT in `/queue`, fetch `/history/${encodeURIComponent(id)}` **sequentially** and verify `historyRes.ok` (throw if `!historyRes.ok`).
   - Check `entry.status?.status_str`: `'error'` -> `'error'`, else if `entry` exists -> `'success'`.
   - Only if BOTH HTTP responses succeeded (2xx) AND `id` is absent from both, return `'gone'`.
   - *Why this fixes the race:* A job transitioning from running→completed leaves `/queue` right as it enters `/history`. Checking `/queue` first, then `/history` guarantees the job is visible in at least one of the two responses!
2. **`QueueFeed` (`web/h3c_queue_feed.mjs`):**
   - **Single-flight `reconcile()`:** Add `this.reconciling = false`. If `reconcile()` is called while already in flight, set `this.reconcileAgain = true` and return; run one follow-up pass in `finally` if requested and `!this.ended`.
   - **Two-strike `'gone'` confirmation:**
     - Maintain `this.goneStrikes = new Map()` (`id -> count`) and `this.goneTimer = null`.
     - When `lookup(id)` returns `'queued'`, `'success'`, or `'error'`, clear `this.goneStrikes.delete(id)`.
     - When `lookup(id)` returns `'gone'`:
       - Increment `strikes = (this.goneStrikes.get(id) ?? 0) + 1`.
       - If `strikes < 2`: save strike count and schedule one confirmation `reconcile()` after `GONE_CONFIRM_MS = 2500` (if not already scheduled), without stopping the feed!
       - Only if `strikes >= 2` (confirmed absent across two independent checks): delete `id` and `this.stop({reason: 'cleared'})`.
     - Clear `this.goneTimer` in `close()`.
   - **Transient `post()` retry when topping up:**
     - Configurable `retryDelays = [1500, 3000]` (injectable for instant unit tests).
     - During `top()` when `this.posted > 0` (i.e. topping up an already-running batch, not initial `start()` validation): if `this.post()` throws a transient error (network error or HTTP 5xx / timeout — not an explicit 4xx validation error when `error?.status >= 400 && error?.status < 500`), retry up to `retryDelays.length` times before failing out to `stop({reason: 'post', ...})`.
     - Clear any pending retry sleep timer on `close()` / `stop()`.
3. **Always-visible early stop notice (`web/h3c_render_watch.mjs` + `web/h3c_studio.mjs`):**
   - In `progressText(watch, box, titleOf, feed)` (`web/h3c_render_watch.mjs:75-89`):
     - Currently line 78 returns early when `watch.running` is true, completely suppressing `feed?.note`!
     - Fix: when `watch.running` is true AND `feed?.note` is set, include `feed.note` (`... · ${feed.note}`) so the user immediately sees why no more runs are being queued while runs 2 & 3 finish.
   - In `Studio.refresh()` (`web/h3c_studio.mjs`):
     - When `host.feedNote` is truthy, style `this.progressEl` with a warning modifier class (`.h3cx-progress-warn`) so early feed stops stand out visually rather than blending into ambient text.

#### Backend Export Concurrency Hardening
1. **`h3_continuity/timeline_node.py` (`request_video_build`):**
   - Release `sequence_lock(folder)` before any CPU-heavy work!
   - Specifically: inside `sequence_lock(folder)`, read manifest, validate inputs, compute target export plan + fingerprint, and mark the job started—do **not** call `stacks.substitute(..., make=True)` synchronously under `sequence_lock(folder)`.
   - Run `stacks.substitute(..., make=True)` inside the background worker thread (`_finish_full_video` / background export worker) without holding `sequence_lock(folder)` during encoding (only briefly acquiring `sequence_lock(folder)` when committing the final manifest update).
2. **`h3_continuity/store.py` (`_dump_manifest`):**
   - Replace fixed `path + ".tmp"` with `tempfile.mkstemp(dir=folder, prefix=".manifest_", suffix=".tmp")`, write + flush + fsync + close, then `os.replace(tmp, path)` with Windows retry loop (up to 6 attempts on `PermissionError` / `OSError` with `0.015 * 2**attempt` backoff, cleaning up `tmp` in `finally` on failure).
3. **`h3_continuity/media.py` & `h3_continuity/track_output.py` (background CPU thread cap):**
   - When encoding with `libx264` / `libx265` during video assembly, pass `"threads": str(_export_encoder_threads())` where `_export_encoder_threads()` caps background export threads to `min(4, max(1, (os.cpu_count() or 4) // 2))` (leaving CPU headroom for ComfyUI's asyncio event loop and GPU worker thread).

---

### 4.4 Mobile "More" Page Alignment (`web/h3c_studio.mjs`)

1. **Decorate Workspace buttons with icons (`web/h3c_studio.mjs:918-925`):**
   - In `.h3cx-mobile-more`, decorate `Story`, `Cast`, and `References` with their existing `h3c_icons.mjs` icons using `{text: true}`:
     - `decorateIcon(btn, 'story', 'Story', {text: true})`
     - `decorateIcon(btn, 'cast', 'Cast', {text: true})`
     - `decorateIcon(btn, 'refs', 'References', {text: true})`
   - Wrap the 3 workspace buttons in a `.h3cx-mobile-more-section` (with subtle heading `Workspace`) and visually separate `.h3cx-project-actions` below with a subtle top divider and heading `Project` (or clean border-top divider) while preserving existing button selectors and `projectActions` borrowing/restoring on desktop resize!
2. **Reveal hidden labels and unify row styling inside `.h3cx-mobile-more` (`web/h3c_studio.mjs` CSS):**
   - When `renderMobile()` moves `this.projectActions` into `.h3cx-mobile-more`, keep their DOM structure unchanged (so moving them back to `this.head` on desktop resize works seamlessly without re-decorating!).
   - Add mobile CSS rules under `.h3cx-mobile-more`:
     ```css
     .h3cx-mobile-more .h3cx-project-actions {
       display: flex;
       flex-direction: column;
       align-items: stretch;
       gap: 8px;
       padding-top: 8px;
       border-top: 1px solid var(--h3ct-border, #333946);
     }
     .h3cx-mobile-more .h3ct-button,
     .h3cx-mobile-more .h3cx-project-actions .h3ct-button {
       width: 100%;
       min-height: 44px;
       padding: 10px 12px !important;
       display: flex;
       align-items: center;
       justify-content: flex-start;
       gap: 10px;
       text-align: left;
       background: var(--h3ct-panel, #22262e);
       border: 1px solid var(--h3ct-border, #333946);
       border-radius: 8px;
       color: var(--h3ct-text, #e6e9ef);
     }
     .h3cx-mobile-more .h3ct-button svg {
       width: 18px;
       height: 18px;
       flex: 0 0 18px;
     }
     .h3cx-mobile-more .h3ci-sr {
       position: static;
       width: auto;
       height: auto;
       margin: 0;
       padding: 0;
       overflow: visible;
       clip: auto;
       clip-path: none;
       white-space: nowrap;
     }
     ```
   - Result: All 9 buttons (`Story`, `Cast`, `References`, `Undo`, `Redo`, `History`, `New project`, `Project settings`, `Download video`) have identical height, border, background, padding, 18×18 left-aligned icon, and visible text label aligned along one vertical column. When resizing back to desktop, `projectActions` returns to `this.head` and instantly reverts to compact icon-only toolbar styling.

---

### 4.5 Mobile Timeline Bridge Fix (`web/h3c_studio.mjs`, `web/h3c_timeline_editor.mjs`, `web/h3c_switch_section.mjs`, `web/h3c_bridges.mjs`)

1. **Exempt timeline geometric overlays from mobile blanket `<button>` sizing (`web/h3c_studio.mjs:414-415`):**
   - Replace:
     ```css
     .h3cx-studio button, .h3cx-studio input, .h3cx-studio select, .h3cx-studio summary { min-height: 44px; }
     .h3cx-studio button, .h3cx-studio summary { padding: 8px 10px; }
     ```
     with:
     ```css
     .h3cx-studio button:not(.h3ct-bridge-mark):not(.h3ct-marker), .h3cx-studio input, .h3cx-studio select, .h3cx-studio summary { min-height: 44px; }
     .h3cx-studio button:not(.h3ct-bridge-mark):not(.h3ct-marker), .h3cx-studio summary { padding: 8px 10px; }
     ```
   - Explicitly anchor `.h3ct-bridge-mark` and `.h3ct-marker` under `@media ${MOBILE_QUERY}` and `@media (pointer: coarse)` (following Modern Web Guidance `form-factor-adaptation` for WCAG 2.5.5):
     ```css
     @media (max-width: 600px), (pointer: coarse) {
       .h3ct-bridge-mark {
         width: 14px;
         height: 14px;
         min-width: 0;
         min-height: 0;
         padding: 0;
       }
       .h3ct-bridge-mark::after {
         content: "";
         position: absolute;
         inset: -15px;
       }
       .h3ct-marker {
         width: 11px;
         height: 11px;
         min-width: 0;
         min-height: 0;
         padding: 0;
       }
       .h3ct-marker::after {
         content: "";
         position: absolute;
         inset: -16px;
       }
     }
     ```
     (14 + 2×15 = 44px touch target; 11 + 2×16 = 43–44px touch target, completely invisible and centered on the rotated diamond without distorting its geometry!)
2. **Scroll Bridge details into view on tap (`web/h3c_timeline_editor.mjs:4063-4072`):**
   - In `openBridgeFor(index)`: after opening `this.bridgeDetails.open = true`, dispatching `h3c-show-page`, selecting the clip, and calling `this.inspect(...)`, schedule:
     ```js
     const scrollToBridge = () => this.bridgeDetails?.root?.scrollIntoView?.({ block: 'start', behavior: 'smooth' });
     if (typeof requestAnimationFrame === 'function') requestAnimationFrame(scrollToBridge);
     else scrollToBridge();
     ```
   - Ensures mobile users tapping a bridge diamond on the Timeline track land directly on the Bridge section inside the Clip inspector.
3. **Mobile Bridge panel layout & spacing (`web/h3c_switch_section.mjs` & `web/h3c_bridges.mjs`):**
   - In `web/h3c_switch_section.mjs`: add `@media (max-width:600px) { .h3sw-body { padding: 0 0 10px 12px; } }` so nested bridge/section controls keep usable width on 320–390px viewports.
   - In `web/h3c_bridges.mjs`: add `@media (max-width:600px)` rules ensuring `.h3cb-head`, `.h3cb-fields`, `.h3cb-actions`, `.h3cb-split-wrap`, and `.h3cb-cand-foot` wrap cleanly with `min-width: 0`, inputs/selects shrink cleanly without overflowing horizontally, and `.h3cb-cand-vid` stays `max-width: 100%; height: auto;`.

---

## 5. Edge Cases & Backwards Compatibility

1. **Existing databases with unfoldered projects:** Automatic idempotent migration (`mandatory_folders_v1`) moves all `folder = ''` and missing-`library_meta` projects into `"General"` on first DB open, without touching project timelines, takes, or revisions.
2. **Existing API / MCP callers of `GET /h3c/library/projects`:** `include_projects` defaults to `1` (`True`), so all existing MCP tools (`h3_library_search`) and callers receive the full `projects` array unless they opt into `include_projects=0`.
3. **Existing API / MCP callers of `POST /h3c/library/folders` (`delete`):** `move_to` is optional and defaults to `"General"`. Attempting to delete `"General"` returns HTTP 400 with a clear error message.
4. **Sequential player with single rendered clip vs 50 rendered clips:**
   - 1 rendered clip: `standbySlot` stays unloaded (1 video element active, 0 extra connections).
   - 50 rendered clips: strictly 2 `<video>` elements reused in ping-pong fashion (active + next), never exhausting Chrome's 6-connection pool.
5. **Sequential player when a clip has edits/trims/patches/layers:**
   - If `statusOf(box)?.stack?.file` exists (already composited stack), plays `stack.file` with `sourceStartSec = 0`.
   - If only raw `video.file` exists, plays `video.file` clamped to `[trim_in / FPS, trim_out / FPS]`.
6. **Sequential player while clips are actively rendering:**
   - User opens **Video so far** (Clips 1–3) while Clips 4–20 are rendering via `QueueFeed`.
   - Zero `/h3c/timeline/video/build` call, zero `sequence_lock`, zero CPU encode spike.
   - As Clip 4 finishes rendering and `status` updates, `SequencePlayer.updatePlaylist()` appends Clip 4 in place without interrupting playback of Clips 1–3!
7. **Windows file locks during take restore/delete (`letGo()`):**
   - `Studio.letGo()` calls `setScreen()`, which calls `this.sequencePlayer?.release()` to pause and clear `src` + `.load()` on both `<video>` slots and all `<audio>` elements, releasing every file handle on Windows immediately.
8. **Managed API / attached project mode (`projectAttached === true`):**
   - Sequential playback works even in read-only / attached mode whenever clip `status` has playable URLs (`download_url` / `viewUrl`), while `Export master` stays hidden when `projectAttached === true` (matching existing contract).
9. **Split-source partial video (`video_slices`):**
   - If `status.partial_video?.file` already exists, plays that single MP4. If clip 1 is unrendered and only server-side partial video can splice the source video, `openFullView()` falls back cleanly to `buildVideo('draft')`.

---

## 6. What Is Left to the Builder

- Exact CSS color/spacing fine-tuning of `.h3cl-folder-group` and `.h3csp-controls` to match Studio's existing dark palette (`#15171c`, `#1d2027`, `#252a33`, `#2c313c`, `#3d6bb8`).
- Exact helper decomposition inside `web/h3c_sequence_player.mjs` (e.g. splitting pure playlist/clock helpers vs DOM player class if cleaner for testing).
- Exact test fixture updates for existing tests whose expectations asserted old behavior (specifically: unfoldered `folder=""` tests in `tests/python/test_library_service.py` / `tests/python/test_studio_db.py` / `tests/web/library_manager.test.mjs`, and `openFullView()` triggering `buildVideo('draft')` in `tests/web/on_demand_video_ui.test.mjs`).

---

## 7. Verification Matrix

| Area | Automated Verification |
|---|---|
| **Library DB & Service (Python)** | `tests/python/test_studio_db.py`, `tests/python/test_library_service.py` — test mandatory `"General"` migration, rejection of empty folder & deleting `"General"`, `move_to` on folder delete, `include_projects=0` returning zero `manifest.json` reads / zero `timeline_json` reads, `O(1)` `_get_item`, mtime cache invalidation, and targeted FTS folder updates. |
| **Library UI (JS)** | `tests/web/library_manager.test.mjs` — test initial open fetches `include_projects=0` and renders only folders; clicking a folder fetches and expands only that folder's projects; collapsing clears expanded rows; searching searches across all folders; Move / Bulk Move omit `(No folder)`; folder delete passes `move_to`; New Project dialog passes chosen `folder`. |
| **Sequential Player & Studio (JS + Python)** | New `tests/web/sequence_player.test.mjs` + updated `tests/web/on_demand_video_ui.test.mjs` + `tests/python/test_on_demand_video_core.py` — test playlist building (trims, `stack.file`, insert/edit bridges, multi-track `visibleSpans` gaps & overlap hard-cuts, `loop_trim`, `so_far` prefix, `in_full_video` soundtrack replacement muting `<video>` + `status.soundtrack_files` for wired/uploaded audio), <=2 `<video>` elements invariant across N clips, boundary advance, seek/region/loop/live append, `letGo()` handle release, `openFullView()` making zero `buildVideo()` calls when clips exist, and explicit `Export master` / `Export video` invoking `buildVideo('master' / 'draft')`. |
| **QueueFeed & Export Hardening (JS + Python)** | `tests/web/queue_feed.test.mjs` + `tests/python/test_on_demand_video_core.py` — test sequential `/queue`->`/history` `runState()` + `!response.ok` error propagation, single-flight `reconcile()`, 2-strike `'gone'` confirmation, transient `post()` retry, `progressText()` displaying `feed.note` while `watch.running === true`, `store._dump_manifest` retry + unique temp file, `stacks.substitute` off `sequence_lock`, bounded encoder threads. |
| **Mobile More & Bridge (JS)** | New/updated tests in `tests/web/studio_navigation.test.mjs` & `tests/web/bridges_line.test.mjs` — verify Mobile More buttons all carry icons + visible `.h3ci-sr` override rules, verify `.h3cx-studio button:not(.h3ct-bridge-mark):not(.h3ct-marker)` selector and `::after` touch-target rules, verify `openBridgeFor()` calls `scrollIntoView`. |
| **MCP, Docs & Module Versions** | `node tools/module_versions.mjs --check`, `node tests/run.mjs`, `python -m unittest discover -s tests -t . -p test_mcp_coverage_guardrail.py -v`, `uv run --project mcp_adapter python -m unittest discover -s mcp_adapter/tests -t mcp_adapter -v`, and `uv run --with-requirements requirements-docs.txt python -m mkdocs build --strict --site-dir .tmp/site`. |
