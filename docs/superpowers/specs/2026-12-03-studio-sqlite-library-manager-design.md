# Studio SQLite Persistence & Minimal Project Library Manager — Design Spec

**Date:** 2026-12-03  
**Target:** `main` first (v1.7.x), then synced cleanly into `feat/h3-story-rewrite-magnetic-cut` (v2.0.0-rc)  
**Scope:** Projects-only Library Manager + Hybrid SQLite Studio Store (`studio.sqlite3`)

---

## 1. Intent & Why

Managing projects in Studio has become unmanageable as real usage grows:

- **Flat, noisy project lists:** On `v2.0.0-rc.3` (`feat/h3-story-rewrite-magnetic-cut`), the header shows the active title twice (`nameEl` beside a 220px native `<select class="h3cx-story-switcher">`) listing only `title (boxes)` with no timestamps, folder, render status, or duplicate disambiguation. On `main` (`v1.7.2`), saved stories are buried inside `<details class="h3cs-library">` in `StoryPanel` behind two nested `<select>` menus, inaccessible unless an `H3C_Story` node is wired.
- **Clutter accumulation:** Legacy imports bring in every historical checkpoint/restore as a top-level duplicate (e.g. five identical `Stellar Jett ... (51)` rows); creating a new project immediately persists 0-clip `Project-<8hex>` entries; unbound workflows mint fresh IDs on open/edit; raw sequence slugs (`generation_*`, `orrery_story_*`) surface as titles.
- **Missing organization & cleanup:** There is no search, sort, pin, folder, archive/trash, inline rename, or multi-select bulk cleanup.
- **Brittle O(N) JSON persistence:** Listing stories/projects scans and parses every JSON file on disk (including 50+ clip timelines) and lacks atomic cross-project queries, FTS search, or safe sequence refcounting.

We want two tightly paired improvements that keep Studio **clean and minimal**:
1. Move Studio structured data (sessions/saved state, projects, checkpoints, metadata, agent project snapshots, Studio AI/image caches) into a single local SQLite database (`studio.sqlite3`) via Python's stdlib `sqlite3`.
2. Build a fast, uncluttered **Projects-only Library Manager** (`<dialog>`) that makes finding, organizing, and cleaning up projects effortless — landing first on `main` without breaking v1 workflows, then syncing cleanly into the RC branch.

---

## 2. Goals, Non-Goals & Anti-Goals

### Goals
- **Real SQLite persistence for Studio data on `main` and RC:** One shared, zero-dependency `h3_continuity/studio_db.py` backing `user/__system/h3c_projects/studio.sqlite3` (WAL mode, FTS5 search, `PRAGMA user_version` schema migrations).
- **Non-destructive automatic migration:** Existing `user/__system/h3c_state/*.json`, `user/__system/h3c_agent/projects/*.json`, and (on RC) `user/__system/h3c_projects/<id>/*.json` import cleanly into SQLite on first open without deleting or corrupting original files.
- **Zero regressions on `main`:** All existing `/h3c/state`, `/h3c/stories*`, `/h3c/agent/*` routes, `H3C_Story` / `H3C_Timeline` nodes, saved workflows, and MCP adapter endpoints keep working identically.
- **Clean, minimal Projects-only Library Manager (`web/h3c_library_manager.mjs`):**
  - Single compact header trigger (`<title> ▾`), replacing duplicate title + bare `<select>`.
  - Instant search, sort (`Updated`, `Name`, `Clips`), **Pin**, **single-level Folders** (optional, flat), **Archive**, **Trash** (soft-delete with restore & permanent delete), inline **Rename**, **Duplicate**, and **multi-select bulk cleanup**.
  - Conditional smart cleanup filters (**Duplicates**, **Empty**) shown only when clutter exists, so users can clear 5 duplicate copies or empty drafts in seconds.
- **Stop creating future clutter:** Avoid auto-persisting untouched 0-clip `Project-<hex>` entries; prevent duplicate project rows on legacy import / unbound workflow re-open; unify `New project` / `+ New story` on RC.
- **Clean `main` → RC sync:** Both `studio_db.py` and `h3c_library_manager.mjs` are additive, decoupled modules that merge into `feat/h3-story-rewrite-magnetic-cut` cleanly so RC's `project_store.py` and `h3c_studio.mjs` adopt them directly.

### Non-Goals
- Managing server-wide **Templates**, **RefMods**, **Cast**, or **Per-Project References** inside the Library Manager (strictly **Projects only**).
- Moving rendered sequence media/tensors (`output/h3_sequences/<seq>/` + `manifest.json` + `.safetensors` + `.mp4`), preview PNGs (`output/h3_previews/`), API keys (`user/__system/h3c_story/keys.json`), or the Managed API database (`user/__system/h3c_api/records.sqlite3`) into `studio.sqlite3`.
- Normalizing clip/box/track/layer internals into relational SQL columns (keep `timeline` as a JSON column alongside extracted indexed summary columns and FTS5).
- Changing any video/audio/still render behavior or `H3C_Timeline` frame-grid semantics.

### Anti-Goals (Failure even if it works)
- **Feature bloat:** No nested folder trees, no tag taxonomies + color pickers + custom covers + dashboard analytics widgets.
- **Card-grid bloat:** No giant thumbnail cards that only fit 4 projects on screen when a user has 60 projects to scan and clean up.
- **Silent data loss:** Never auto-delete user JSON files during migration, never permanently delete a shared sequence folder if another project or native workflow still references it, and never delete projects when deleting a folder.

---

## 3. Constraints

- **Zero new dependencies:** Python stdlib `sqlite3` (WAL, JSON1, FTS5 — proven in `h3_continuity/timeline_api/records.py`); vanilla ES Modules in `web/` (no bundler, no npm runtime deps).
- **Module cache-busting:** Any edited/added `web/*.mjs` must have `?v=<hash>` imports updated via `node tools/module_versions.mjs --write` (enforced by tests).
- **Dynamic paths for tests & Windows safety:** Tests monkeypatch `folder_paths.get_system_user_directory` per test case (sometimes returning the same temp folder for multiple names). `studio_db.py` must resolve DB paths dynamically from `folder_paths.get_system_user_directory`, never cache a global path at import time, key per-DB locks/migration state by `os.path.realpath(db_path)`, and use short-lived connections closed immediately after each operation (preventing Windows `-wal`/`-shm` file-lock errors during `TemporaryDirectory` cleanup).
- **ComfyUI concurrency:** Single ComfyUI Python process serves aiohttp handlers (`asyncio.to_thread()`) + node worker threads. Use `PRAGMA journal_mode=WAL`, `PRAGMA synchronous=FULL`, `PRAGMA foreign_keys=ON`, `PRAGMA busy_timeout=5000`, and `BEGIN IMMEDIATE` for writes.
- **DOM performance & keyboard isolation:** Follow `web/h3c_dom.mjs` patterns to minimize root DOM churn; guard NLE shortcuts in `Studio.key()` when the Library Manager `<dialog>` is open so `Space`, `J/K/L`, `S`, `Delete`, `Esc` do not leak to the timeline.
- **Responsive layout:** Desktop-first (`>= 900px`), must not break `< 900px` drawers or `MOBILE_QUERY` (`<= 600px` / short landscape: 44px touch targets, 16px search inputs, 5-tab bottom nav).
- **Managed API isolation:** When a Timeline node is attached to a Managed API project (`mode === 'attached'`), keep local project switching disabled/hidden as today.

---

## 4. Approaches Considered

| Approach | Summary | Tradeoff | Decision |
|---|---|---|---|
| **1. Shared SQLite Engine (`studio_db.py`) + Standalone Library Manager (`h3c_library_manager.mjs`)** | Add `studio_db.py` (`studio.sqlite3`) on `main` backing `saved_state`/`story_library`/`agent_api` via `kv_state` + `agent_projects` + `library_meta` + `projects_fts`, while also providing the v2-ready `projects`/`project_checkpoints`/`project_take_refs`/`studio_settings` tables. Add adapter-driven `h3c_library_manager.mjs` wired to `/h3c/library/*`. On RC sync, drop `main`'s legacy shims and point `project_store.py` & RC `h3c_studio.mjs` straight at the same DB and modal. | Keeps a small `kv_state` compatibility layer on `main` until v2 lands, in exchange for zero breaking changes on `main` and a clean, conflict-free sync into RC sharing one `studio.sqlite3` file. | **Picked** |
| **2. Backport RC's `project_store.py` onto `main`** | Replace `saved_state.py`, `story_library.py`, `story_checkpoints.py`, and `generations.py` on `main` with SQLite-backed `project_store.py`. | Pulls v2's breaking persistence rewrite into stable `main` (v1.7.x), breaking/rewriting `StoryPanel`, `h3c_saved_state.mjs`, and `main` tests prematurely. | Rejected |
| **3. Sidecar SQLite Index Only** | Keep `h3c_state/*.json` files as source of truth and add a separate index DB for Library Manager metadata. | Does not migrate Studio data into SQLite, adds JSON↔index drift risk, and still requires rewriting `project_store.py` later on RC. | Rejected |

---

## 5. Backend Architecture (`h3_continuity/studio_db.py`)

### 5.1 Database Location & Connection Lifecycle
- **Path:** `<folder_paths.get_system_user_directory("h3c_projects")>/studio.sqlite3`
- **Fallback / Test Isolation:** Resolved per call; per-`realpath` `threading.RLock()` coordinates schema init & one-time auto-migration. Each DB call opens a short-lived `sqlite3.Connection`, sets pragmas (`journal_mode=WAL`, `synchronous=FULL`, `foreign_keys=ON`, `busy_timeout=5000`), runs inside a context manager (`BEGIN IMMEDIATE` for writes), and explicitly closes before returning.
- **Schema Versioning:** `PRAGMA user_version = 1`. Future upgrades run as idempotent transactional migrations.

### 5.2 Schema (`user_version = 1`)

```sql
CREATE TABLE studio_meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

-- Backs main's saved_state.py (workflow overlays, story library entries, jobs, deleted tombstones, story_names)
CREATE TABLE kv_state (
    key_hash TEXT PRIMARY KEY,          -- sha256(json.dumps([kind, graph, node]))
    kind TEXT NOT NULL,                 -- 'workflow' | 'job' | 'library' | 'deleted' | 'names'
    graph TEXT NOT NULL,
    node TEXT NOT NULL,
    revision INTEGER NOT NULL DEFAULT 1,
    value_json TEXT NOT NULL,
    updated REAL NOT NULL,
    UNIQUE(kind, graph, node)
);
CREATE INDEX idx_kv_state_kind_updated ON kv_state(kind, updated DESC);

-- Backs main's agent_api/projects.py captured execution snapshots
CREATE TABLE agent_projects (
    graph_hash TEXT PRIMARY KEY,        -- sha256(graph)
    graph TEXT NOT NULL,
    value_json TEXT NOT NULL,
    updated REAL NOT NULL
);

-- Shared project organization metadata (keyed by library_id on main, project_id on RC)
CREATE TABLE library_meta (
    project_key TEXT PRIMARY KEY,
    folder TEXT NOT NULL DEFAULT '',
    pinned INTEGER NOT NULL DEFAULT 0,
    archived INTEGER NOT NULL DEFAULT 0,
    trashed_at REAL,                    -- NULL = not trashed; unix timestamp = in Trash
    custom_title TEXT NOT NULL DEFAULT '',
    origin TEXT NOT NULL DEFAULT 'studio',  -- 'studio' | 'legacy' | 'checkpoint' | 'import'
    content_hash TEXT NOT NULL DEFAULT '',  -- normalized timeline+title hash for duplicate detection
    created REAL NOT NULL,
    updated REAL NOT NULL
);
CREATE INDEX idx_library_meta_view ON library_meta(trashed_at, archived, pinned DESC, updated DESC);
CREATE INDEX idx_library_meta_folder ON library_meta(folder);
CREATE INDEX idx_library_meta_hash ON library_meta(content_hash);

-- Named empty/populated single-level folders so empty user-created folders persist
CREATE TABLE library_folders (
    name TEXT PRIMARY KEY,
    created REAL NOT NULL
);

-- Unified Studio projects table (authoritative store for RC's project_store.py; also ready for future main upgrades)
CREATE TABLE projects (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    sequence TEXT NOT NULL,
    revision INTEGER NOT NULL DEFAULT 1,
    disk_sig TEXT NOT NULL DEFAULT '',
    box_count INTEGER NOT NULL DEFAULT 0,
    duration_s REAL NOT NULL DEFAULT 0.0,
    timeline_json TEXT NOT NULL DEFAULT '{}',
    story_settings_json TEXT NOT NULL DEFAULT '{}',
    workflow_snapshot_json TEXT,
    created REAL NOT NULL,
    updated REAL NOT NULL
);
CREATE INDEX idx_projects_sequence ON projects(sequence);
CREATE INDEX idx_projects_updated ON projects(updated DESC);

CREATE TABLE project_checkpoints (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    sequence TEXT NOT NULL,
    timeline_json TEXT NOT NULL,
    active_takes_json TEXT NOT NULL DEFAULT '{}',
    created REAL NOT NULL
);
CREATE INDEX idx_checkpoints_project ON project_checkpoints(project_id, created DESC);

-- O(log N) take reference index (replaces O(N) full-disk scan in project_store.referenced_takes)
CREATE TABLE project_take_refs (
    sequence TEXT NOT NULL,
    owner_kind TEXT NOT NULL,           -- 'project' | 'checkpoint'
    owner_id TEXT NOT NULL,
    take_key TEXT NOT NULL,
    entry_created TEXT NOT NULL,
    PRIMARY KEY (sequence, owner_kind, owner_id, take_key, entry_created)
);
CREATE INDEX idx_take_refs_sequence ON project_take_refs(sequence);

-- Global Studio key-value settings (AI endpoint settings, image description cache — never API secrets)
CREATE TABLE studio_settings (
    key TEXT PRIMARY KEY,
    value_json TEXT NOT NULL,
    updated REAL NOT NULL
);

-- Full-text search index across project titles, folders, sequences, beats/prompts, and cast
CREATE VIRTUAL TABLE projects_fts USING fts5(
    project_key UNINDEXED,
    title,
    sequence,
    folder,
    body,
    tokenize='unicode61 remove_diacritics 2'
);
```

### 5.3 Non-Destructive Auto-Migration
On first DB open for a given `studio.sqlite3` path (guarded by `studio_meta` flags):
1. **`h3c_state_migrated_v1` (on `main`):** Scans `folder_paths.get_system_user_directory("h3c_state")/*.json`. Valid records with `{revision, value}` are inserted (`INSERT OR IGNORE`) into `kv_state`. Because legacy hashed filenames only contain `sha256([kind, graph, node])`:
   - `h3-library` records carry `graph` explicitly → stored with `kind='library', graph=value['graph'], node='library'` (preserving the exact 64-hex `key_hash`!).
   - Legacy `workflow` / `job` / `deleted` / `names` files that lack explicit `graph`/`node` fields are stored by matching `key_hash` (filename stem) so `saved_state.read(kind, graph, node)` looks up by `key_hash` seamlessly and recovers 100% of existing state!
   - Original JSON files remain untouched on disk (read-only backup).
2. **`h3c_agent_migrated_v1` (on `main`):** Imports `user/__system/h3c_agent/projects/*.json` into `agent_projects` (`INSERT OR IGNORE`), leaving original files untouched.
3. **`h3c_projects_migrated_v1` (on RC sync — builder-review call):** Runs automatically and idempotently on first RC DB open inside one transaction, importing **both**:
   - Existing disk folders `user/__system/h3c_projects/<pid>/{current.json,workflow_snapshot.json,checkpoints/*.json}` plus `_ai_settings.json` and `_image_descriptions.json` into `projects`, `project_checkpoints`, `project_take_refs`, `library_meta`, `projects_fts`, and `studio_settings` (`INSERT OR IGNORE`; disk files untouched).
   - Any Phase-1 (`main`) stories stored in `kv_state` (`kind='library'` overlaid with matching `kind='workflow'`, skipping any graph with a `kind='deleted'` tombstone) into `projects` using their existing 64-hex `key_hash` as `projects.id` so every Phase-1 `library_meta` row (pins, folders, custom titles, archive, trash) carries over automatically with zero orphaning. Legacy checkpoints in `kv_state` are imported as `project_checkpoints` on their parent project when resolvable (or tagged `origin='legacy', archived=1` otherwise) so they never pollute the active list. Manual `Import legacy stories` remains available for any on-disk `h3c_state/*.json` not yet present in `kv_state`.

### 5.4 Compatibility Wiring on `main`
- **`saved_state.py`:** Delegates `read`, `write`, `deleted`, and a new `delete_entry` / `list_kind` to `studio_db.kv_state` while keeping `LOCK`, `path()` (for identity hashing), optimistic `revision` conflicts (`conflict: True`), and corrupt-input behavior intact.
- **`story_library.py` & `story_names.py` & `story_checkpoints.py`:** Read/write through `saved_state` (now SQLite) and update `library_meta` + `projects_fts` whenever a story is saved, checkpointed, duplicated, renamed, or deleted. `story_library.listing()` queries SQLite `kv_state` (`kind='library'`) instead of globbing `h3c_state/*.json`.
- **`agent_api/projects.py`:** Replaces `_stored(graph)` / `_write(graph, value)` file I/O with `studio_db.agent_projects`, preserving all revision/capture/register/save contracts.

### 5.5 Duplicate Detection, Rename, Trash, Active Session & Clutter Prevention
- **Duplicate detection:** Compute `content_hash` from normalized `(title.strip().lower(), sequence, box_count, prompts/box_ids digest)`. A project is flagged in the `Duplicates` view when either (a) another non-trashed project shares the exact same `content_hash`, or (b) multiple non-trashed projects share the exact same normalized `(title, box_count)` with `box_count > 0` (catching identical legacy copies like the 5 `Stellar Jett ... (51)` rows even if minor metadata differs).
- **Empty detection:** `box_count == 0` and `(rendered_count or 0) == 0`.
- **Rename semantics (builder-review call):**
  - `POST /h3c/library/projects/{id}/meta { title }` stores the user-given title in `library_meta.custom_title` (`display_title = custom_title || title`). This works uniformly for both active projects and immutable checkpoints on `main` (bridging `story_names.py` as a fallback when `custom_title` is empty) and cannot be clobbered by debounced autosaves.
  - On RC, renaming a project also syncs `projects.title` and `timeline.story.title` (incrementing `revision` and broadcasting `h3c-project-updated`) so `Story → Brief` and the Library Manager stay consistent; editing `Story → Brief` Title updates `projects.title` and clears/syncs `custom_title` so the header reflects the edit immediately.
- **Trash vs Archive vs Permanent Delete:**
  - **Archive** (`archived = 1`, `trashed_at = NULL`): hides a project from the default `Active` view without touching media or workflows. Restorable in one click.
  - **Trash** (`trashed_at = now`): soft-deletes a project into the `Trash` view without touching sequence media yet. Restorable in one click.
  - **Permanent delete** (from `Trash` or explicit permanent delete with confirmation):
    - On `main`: invokes `story_library.delete(id)` (which already guards shared sequences and native workflows).
    - On RC: keeps rendered sequence media safe by default (`delete_media=False`), with an opt-in checkbox (unchecked by default) in the permanent-delete confirmation (*"Also delete unreferenced rendered videos & takes from disk"*). When `delete_media=True`, deletes `output/h3_sequences/<seq>/` only if zero other projects and zero saved native workflows reference that sequence.
- **Trashing or deleting the `[Current]` open project (builder-review call):**
  - Cancels any pending debounced autosave timer for the open project first (so background autosave never resurrects a trashed/deleted project).
  - On RC: automatically switches to the next active project (or resets Studio to an unsaved blank draft if none remain).
  - On `main`: clears/detaches the current story library binding (or resets to an unsaved blank draft) so subsequent edits do not write back to the trashed/deleted graph.
- **Preventing future clutter & unified `+ New project` (builder-review call):**
  - `+ New project` uses one consistent flow on both branches (removing RC's redundant `+ New story` `window.prompt()` button): preserves workflow-level sources (`pictures`, `refmods`, `qwen`) via the existing `New project` confirmation dialog (with an optional title field), and resets the timeline to an **unsaved in-memory blank draft** — never persisting a 0-clip `Project-<hex>` row to SQLite until the user adds a clip, writes a story, or explicitly saves/names it.
  - On RC sync: `import_legacy_h3c_state()` deduplicates by `content_hash`, attaches legacy checkpoints to their parent project (or tags them `archived=1, origin='legacy'`), and `TimelineHost.ensureProjectId()` checks whether an existing non-trashed project already owns that `sequence` before minting a new duplicate ID.

---

## 10. Approved Decisions (Locked 2026-12-03)

1. **RC permanent delete & sequence media (`output/h3_sequences/<seq>/`):** Approved — opt-in checkbox (unchecked by default) *"Also delete unreferenced rendered videos & takes from disk"*, gated by cross-project + native-workflow sequence refcount (`delete_media: bool = False`).
2. **`main` Timeline-only workflow (no `H3C_Story` node wired):** Approved — Library Manager opens from `.h3cx-bar` for browsing, searching, organizing, renaming, archiving, and cleanup; **Open** is disabled with inline hint *"Open from a workflow with an H3C_Story node"*.
3. **Phase 1 → Phase 2 continuity, rename semantics, active-project trash/delete handling, and unified `+ New project`:** Approved as specified in §5.3 and §5.5.

---

## 6. Shared HTTP API (`/h3c/library/*`)

Implemented in `h3_continuity/library_routes.py` (or `routes.py` delegating to a clean `library_service.py`) so both `main` and RC expose the exact same JSON contract to `web/h3c_library_manager.mjs`:

| Endpoint | Purpose |
|---|---|
| `GET /h3c/library/projects?q=&view=active&folder=&sort=updated&dir=desc` | Returns `{ ok, projects, folders, counts }` where `view` ∈ `active \| pinned \| archived \| trash \| duplicates \| empty \| all`, `sort` ∈ `updated \| created \| title \| clips`. Each project item includes `{ id, title, display_title, sequence, boxes, rendered, duration_s, updated, created, folder, pinned, archived, trashed_at, is_checkpoint, checkpoint_name, is_duplicate, duplicate_group, origin, status }`. |
| `POST /h3c/library/projects/{id}/meta` | Patches `{ title?, folder?, pinned?, archived? }` atomically; updates `projects_fts`. |
| `POST /h3c/library/projects/{id}/trash` | Moves project to Trash (`trashed_at = now`). |
| `POST /h3c/library/projects/{id}/restore` | Restores project from Trash and/or unarchives it. |
| `POST /h3c/library/projects/{id}/delete` | Permanently deletes project (`{ delete_media?: boolean }`, default `false` on RC; calls branch's safe delete). |
| `POST /h3c/library/projects/{id}/duplicate` | Duplicates project (calls branch's duplicate handler) and returns new project item. |
| `POST /h3c/library/bulk` | `{ ids: string[], action: 'archive' \| 'unarchive' \| 'trash' \| 'restore' \| 'delete' \| 'move', folder?: string, delete_media?: boolean }` → returns `{ ok, succeeded: [...], failed: [{ id, error }] }`. |
| `POST /h3c/library/folders` | `{ action: 'create' \| 'rename' \| 'delete', name, new_name? }` — deleting a folder clears `folder=''` on member projects and never deletes projects. |

*(On `main`, opening a project still loads through the branch's host adapter (`story.openSavedStory(id)`); on RC, opening loads through `host.switchProject(id)`.)*

---

## 7. Frontend Design (`web/h3c_library_manager.mjs`)

### 7.1 Visual Direction & Token System
Grounded in Studio's existing dark editing-room palette — quiet, high-density, keyboard-first, zero SaaS card-kit clutter:

- **Palette:**
  - `#1d2027` — dialog shell & sticky header/footer
  - `#15171c` — recessed search field & project list surface
  - `#1a1c22` — compact filter strip
  - `#252a33` — secondary buttons & active hover row
  - `#2c313c` — 1px structural hairline dividers
  - `#3d6bb8` — active selection, current-project accent, primary CTA
  - `#dfe3ea` / `#aab1bd` — primary / secondary text
  - `#c95454` — destructive action accent (Trash empty / Permanent delete)
- **Typography:** `system-ui, sans-serif`. Row titles at `14px` medium (`500`, single-line ellipsis), counts and relative timestamps at `12px` with `font-variant-numeric: tabular-nums`. No all-caps tracked eyebrows, no decorative badges, plain sentence-case active-voice labels.
- **Restraint:** One memorable, effortless control — the unified header project trigger + fast keyboard-navigable list — with everything else quiet. Actions stay hidden/muted until hover, focus, or selection.

### 7.2 Header Entry Point
- **Single compact trigger button** in `.h3cx-bar`: `<active title> ▾` (`max-width: 240px`, ellipsis, tooltip `Open project library (Ctrl/Cmd+K)`).
  - On **RC**: replaces BOTH the duplicate `this.nameEl` and `<select class="h3cx-story-switcher">`, and merges `New project` + `+ New story` into one consistent `+ New project` action (in both the bar and the Library Manager).
  - On **`main`**: turns `this.nameEl` into the clickable `<title> ▾` trigger button opening the Library Manager (hidden when attached to a Managed API project), and adds a compact **Manage library…** button inside `StoryPanel` alongside existing controls so Story users find it from either place. In a Timeline-only workflow (no `H3C_Story` node wired), users can still browse, search, rename, pin, folder, archive, and clean up saved projects; clicking **Open** is disabled with an inline hint (*"Open from a workflow with an H3C_Story node"*) rather than silently replacing the active ComfyUI graph.

### 7.3 Library Manager Dialog Wireframe (`<dialog class="h3cl-dialog">`)

```text
+----------------------------------------------------------------------------+
| [ Search projects...                                 ]  [+ New project] [x]|
+----------------------------------------------------------------------------+
| Active (14)  Pinned (3)  Archived (2)  Trash (1)   | Duplicates (5) Empty (2)
| Folder: [All v] [+ Folder]                         | Sort: [Updated v]     |
+----------------------------------------------------------------------------+
| [ ] [*]  audio-horizon-two-seconds-behind-v2  [Current]      56 clips · 2m |
|          Folder: Album · 56 rendered                 [Rename] [Move] [...] |
|----------------------------------------------------------------------------|
| [ ] [ ]  Stellar Jett - Heavy Things Fall Up (v3)            51 clips · 3d |
|          Duplicate · 51 rendered                     [Rename] [Move] [...] |
|----------------------------------------------------------------------------|
| [ ] [ ]  The Red Cup Stays Here                               5 clips · 1w |
|          Folder: Shorts · 5 rendered                 [Rename] [Move] [...] |
+----------------------------------------------------------------------------+
| (Only when 1+ rows checked)                                                |
| 4 selected    [Move to folder v]  [Archive]  [Move to Trash]       [Clear] |
+----------------------------------------------------------------------------+
```

- **Row interaction:**
  - Click row (outside checkbox/buttons) or press `Enter` → opens project and closes modal.
  - Click star → instant optimistic pin/unpin.
  - Click **Rename** (or `F2` on focused row) → inline `<input>` inside the row (`Enter` saves, `Esc` cancels — never `window.prompt()`).
  - Click **Move** → compact inline folder selector (existing folders or `+ New folder`).
  - Overflow `...` → **Duplicate**, **Archive / Unarchive**, **Move to Trash** (or in Trash: **Restore**, **Delete permanently**).
  - **Duplicates** filter groups matching duplicates together with a subtle `Keep newest / Select extras` helper button so the user can check the 4 redundant copies of `Stellar Jett` in one click and move them to Trash.
- **Keyboard & Accessibility:**
  - `Ctrl/Cmd+K` opens the manager from Studio (when not inside a text field, or always from header button).
  - `ArrowDown` / `ArrowUp` moves row highlight; `Enter` opens; `Escape` closes the dialog only (never closes Studio underneath).
  - `Studio.key()` ignores timeline shortcuts whenever `dialog.open` is true.
- **Mobile (`<= 600px`):**
  - Full-viewport dialog (`width: 100vw; height: 100dvh; max-width: none; max-height: none; border-radius: 0`), `16px` search input, `44px` minimum button/row tap targets, horizontal scroll for filter pills.

---

## 8. Delivery Sequence (`main` First, Then RC Sync)

1. **Phase 1 — Target `main` (in an isolated worktree branched off `main`, merged to `main`):**
   - Implement `h3_continuity/studio_db.py` + non-destructive `h3c_state` / `h3c_agent` migration + unit tests.
   - Re-back `saved_state.py`, `story_library.py`, `story_checkpoints.py`, `story_names.py`, and `agent_api/projects.py` onto `studio_db.py`; verify 100% of existing Python & MCP tests pass.
   - Implement `h3_continuity/library_service.py` + `/h3c/library/*` routes + tests.
   - Implement `web/h3c_library_manager.mjs` + wire into `main`'s `h3c_studio.mjs` & `h3c_story_panel.mjs` + prevent eager 0-clip empty saves + update `?v=<hash>` via `node tools/module_versions.mjs --write` + JS tests & browser smoke verification.
2. **Phase 2 — Sync `feat/h3-story-rewrite-magnetic-cut` (RC) with `main`:**
   - Merge `main` into `feat/h3-story-rewrite-magnetic-cut` (keeping RC's deletions of `saved_state.py`/`story_library.py` while keeping `studio_db.py`, `library_service.py`, and `web/h3c_library_manager.mjs`).
   - Switch RC's `project_store.py` internals onto `studio_db.py`'s `projects`, `project_checkpoints`, `project_take_refs`, `studio_settings`, `library_meta`, and `projects_fts` tables (with non-destructive auto-migration from existing `h3c_projects/<pid>/*.json`), plus deduping legacy imports and unbound workflows.
   - Wire RC's `h3c_studio.mjs` to `h3c_library_manager.mjs` (removing duplicate `nameEl` + `<select class="h3cx-story-switcher">`, unifying `New project` / `+ New story`).
   - Verify full RC Python + JS + `module_versions.mjs` + desktop/mobile visual verification.

---

## 9. Left to the Builder

- Internal helper decomposition and SQL query builder details inside `studio_db.py` and `library_service.py`.
- Exact CSS spacing, transitions, and icon SVG choices in `web/h3c_icons.mjs` / `web/h3c_library_manager.mjs` within the token system above.
- Exact test file naming and fixture helpers, provided unit tests cover SQLite WAL concurrency, Windows cleanup, non-destructive migration, duplicate/empty filtering, bulk actions, folder lifecycle, keyboard navigation, and mobile layout.
