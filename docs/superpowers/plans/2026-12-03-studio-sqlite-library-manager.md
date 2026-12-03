# Studio SQLite Persistence & Minimal Project Library Manager Implementation Plan

> **For agentic workers:** Execute via `/swarm` workers (backend + frontend in parallel per phase with zero overlapping files, verified by a dedicated verifier worker before merging). Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Move Studio structured persistence (sessions/saved state, projects, checkpoints, organization metadata, agent snapshots, AI/image settings) into a shared local SQLite database (`studio.sqlite3`) and replace flat project dropdowns with a clean, minimal Projects-only Library Manager (`<dialog>`), landing first on `main` and then syncing cleanly into `feat/h3-story-rewrite-magnetic-cut` (RC).

**Architecture:** Build two decoupled, additive modules on `main`: `h3_continuity/studio_db.py` (stdlib `sqlite3`, WAL mode, FTS5, `PRAGMA user_version=1`) and `web/h3c_library_manager.mjs` (adapter-driven `<dialog>` modal talking to `/h3c/library/*` via `h3_continuity/library_service.py`). On `main`, `saved_state.py`, `story_library.py`, `story_names.py`, `story_checkpoints.py`, and `agent_api/projects.py` delegate transparently to `studio_db.py` with non-destructive auto-migration from `h3c_state/*.json` and `h3c_agent/projects/*.json`. On RC sync, merge `main` into `feat/h3-story-rewrite-magnetic-cut`, re-back RC's `project_store.py` onto the same `studio_db.py` tables (auto-migrating both `h3c_projects/*.json` and Phase-1 `kv_state` rows), and wire RC's `h3c_studio.mjs` to `h3c_library_manager.mjs`.

**Tech Stack:** Python 3.13/3.14 stdlib `sqlite3` (WAL + FTS5 + JSON1), aiohttp (`server.PromptServer`), Vanilla ES Modules (`web/*.mjs`), `unittest` + `node --test`, `tools/module_versions.mjs`.

**Spec:** `docs/superpowers/specs/2026-12-03-studio-sqlite-library-manager-design.md`

## Global Constraints

- Zero new Python or JS runtime dependencies (stdlib `sqlite3` only; vanilla ES modules in `web/`).
- Keep `output/h3_sequences/<seq>/` media + `manifest.json`, `output/h3_previews/`, `user/__system/h3c_story/keys.json`, and `user/__system/h3c_api/records.sqlite3` outside `studio.sqlite3`.
- Resolve `studio.sqlite3` dynamically from `folder_paths.get_system_user_directory("h3c_projects")` on every call (never cache a global path at import time); key locks/migration guards by `os.path.realpath(db_path)` and close short-lived connections before returning so Windows `TemporaryDirectory` cleanup never hits file locks.
- Use `PRAGMA journal_mode=WAL`, `PRAGMA synchronous=FULL`, `PRAGMA foreign_keys=ON`, `PRAGMA busy_timeout=5000`, `BEGIN IMMEDIATE` for writes, `PRAGMA user_version=1`.
- Never delete original legacy JSON files during auto-migration.
- Any edited/added `web/*.mjs` must update `?v=<hash>` imports via `node tools/module_versions.mjs --write`.
- Preserve `main` backward compatibility for `/h3c/state`, `/h3c/stories*`, `/h3c/agent/*`, `H3C_Story`/`H3C_Timeline` nodes, and 64-hex `library_id` keys.
- Guard Studio NLE keyboard shortcuts (`Space`, `J/K/L`, `S`, `Delete`, `Esc`) while the Library Manager `<dialog>` is open; preserve desktop (`>= 900px`) and mobile (`<= 600px`, 44px tap targets, 16px search input) layouts.
- When attached to a Managed API project (`mode === 'attached'`), keep local project switching hidden/disabled.

## Review Focus

1. **Corrupt or non-JSON legacy files in `h3c_state/` / `h3c_projects/` during auto-migration:** Migration must skip unreadable/corrupt JSON files gracefully without crashing startup or aborting migration of healthy files (pinned in Task 1 & Task 6).
2. **FTS5 special characters in user search queries (`"`, `*`, `-`, `:`, `(`, `)`, `OR`, `NOT`, empty/whitespace):** `search` must sanitize or safely tokenize user input so typing `"Stellar Jett - v3 (51)"` or `audio-horizon` never raises `sqlite3.OperationalError: fts5: syntax error` (pinned in Task 1 & Task 3).
3. **Windows `TemporaryDirectory` cleanup + concurrent multi-thread WAL reads/writes:** Closing connections cleanly and avoiding lingering `-wal`/`-shm` handles when tests tear down temp folders on Windows (pinned in Task 1).
4. **Deleting/trashing the `[Current]` active project while debounced autosave is pending:** Must cancel pending autosave timers so background flush never resurrects a trashed/deleted project (pinned in Task 4 & Task 7).
5. **Partial failure during bulk permanent delete (e.g. one sequence busy or locked while others succeed):** Bulk endpoint must never abort mid-batch silently; it must return `{ ok: true, succeeded: [...], failed: [{ id, error }] }` and reflect partial success cleanly in the UI (pinned in Task 3 & Task 4).

---

## Phase 1 — Target `main` (Worktree `.worktrees/feat-sqlite-library-manager`)

### Task 1: Shared SQLite Engine (`h3_continuity/studio_db.py`)

**Files:**
- Create: `h3_continuity/studio_db.py`
- Test: `tests/python/test_studio_db.py`

**Interfaces:**
- Produces in `h3_continuity/studio_db.py`:
  - `db_path() -> str`
  - `connect(path: str | None = None) -> contextmanager[sqlite3.Connection]` (short-lived, closed on exit, WAL + pragmas + schema init + idempotent migration)
  - `transaction(path: str | None = None) -> contextmanager[sqlite3.Connection]` (`BEGIN IMMEDIATE`, commit/rollback, close)
  - `key_hash(kind: str, graph: str, node: str) -> str`
  - `kv_read(kind: str, graph: str, node: str) -> dict` (`{"revision": int, "value": Any}`)
  - `kv_read_by_hash(digest: str) -> dict | None` (`{"key_hash", "kind", "graph", "node", "revision", "value", "updated"}`)
  - `kv_write(kind: str, graph: str, node: str, value: Any, revision: int | None = None, *, check_deleted: bool = True) -> dict`
  - `kv_delete(kind: str, graph: str, node: str) -> bool`
  - `kv_deleted(graph: str) -> bool`
  - `kv_list_kind(kind: str) -> list[dict]`
  - `agent_read(graph: str) -> dict`
  - `agent_write(graph: str, value: dict) -> None`
  - `meta_get(project_key: str) -> dict | None`
  - `meta_get_many(project_keys: list[str] | None = None) -> dict[str, dict]`
  - `meta_upsert(project_key: str, *, folder: str | None = None, pinned: bool | None = None, archived: bool | None = None, trashed_at: float | None = ..., custom_title: str | None = None, origin: str | None = None, content_hash: str | None = None, created: float | None = None, updated: float | None = None) -> dict`
  - `meta_delete(project_key: str) -> None`
  - `folders_list() -> list[str]`
  - `folder_create(name: str) -> str`
  - `folder_rename(old_name: str, new_name: str) -> str`
  - `folder_delete(name: str) -> None` (clears `library_meta.folder = ''`, never deletes projects)
  - `fts_upsert(project_key: str, *, title: str, sequence: str = "", folder: str = "", body: str = "") -> None`
  - `fts_delete(project_key: str) -> None`
  - `fts_search(query: str) -> list[str]` (returns matching `project_key`s; sanitizes FTS5 punctuation/operators safely)
  - `setting_get(key: str, default=None) -> Any` / `setting_set(key: str, value: Any) -> None`
  - `migrate_h3c_state_if_needed() -> int` / `migrate_h3c_agent_if_needed() -> int`
  - Schema also creates `projects`, `project_checkpoints`, `project_take_refs` tables (`PRAGMA user_version = 1`) ready for Phase 2 RC.

- [ ] **Step 1: Write failing tests in `tests/python/test_studio_db.py`** covering:
  - Dynamic `folder_paths.get_system_user_directory` isolation across separate temp dirs + clean `TemporaryDirectory` cleanup on Windows.
  - `kv_write` / `kv_read` optimistic revision conflict (`conflict: True`), `kv_deleted` guard, `kv_list_kind`.
  - Non-destructive auto-migration from legacy `h3c_state/*.json` (including `h3-library` + `workflow` + `names` + a corrupt `.json` file skipped gracefully; original files kept intact) and `h3c_agent/projects/*.json`.
  - `library_meta` CRUD (pin, folder, archive, trash/restore, custom_title), `library_folders` create/rename/delete (preserving projects on folder delete).
  - `fts_search` with normal terms AND special characters (`"Stellar Jett - (v3): OR *"`).
  - Concurrent multi-thread WAL reads and writes without `database is locked` errors.
- [ ] **Step 2: Run `python -m unittest tests.python.test_studio_db -v` and verify it fails.**
- [ ] **Step 3: Implement `h3_continuity/studio_db.py`** matching the exact schema in Spec §5.2 and interfaces above.
- [ ] **Step 4: Run `python -m unittest tests.python.test_studio_db -v` and verify PASS.**
- [ ] **Step 5: Commit `feat(db): add shared studio_db SQLite engine with WAL, FTS5, and legacy migration`.**

---

### Task 2: Re-back `main` Persistence Modules onto `studio_db.py`

**Files:**
- Modify: `h3_continuity/saved_state.py`
- Modify: `h3_continuity/story_library.py`
- Modify: `h3_continuity/story_names.py`
- Modify: `h3_continuity/story_checkpoints.py`
- Modify: `h3_continuity/agent_api/projects.py`
- Test: `tests/test_story_checkpoints.py`, `tests/test_story_names.py`, `tests/test_agent_projects.py`, `tests/python/test_studio_db.py`

**Interfaces:**
- Consumes: `studio_db.kv_read`, `kv_write`, `kv_delete`, `kv_deleted`, `kv_list_kind`, `kv_read_by_hash`, `agent_read`, `agent_write`, `meta_upsert`, `meta_delete`, `fts_upsert`, `fts_delete`.
- Produces: Identical public APIs on `saved_state`, `story_library`, `story_names`, `story_checkpoints`, and `agent_api.projects`, now backed by SQLite, with `story_library.save` / `delete` keeping `library_meta` and `projects_fts` synchronized.

- [ ] **Step 1: Add regression tests in `tests/python/test_studio_db.py`** proving:
  - `saved_state.write` / `read` / `deleted` store in `studio.sqlite3` (not writing new `h3c_state/*.json` files) while still reading migrated legacy files and returning `conflict: True` on stale revision.
  - `story_library.save` / `listing` / `load` / `delete` populate/remove `library_meta` and `projects_fts` and preserve 64-hex `id`.
  - `agent_api.projects.register` / `read` / `save` persist into `studio.sqlite3` `agent_projects`.
- [ ] **Step 2: Run those new tests and verify they fail.**
- [ ] **Step 3: Update `saved_state.py`, `story_library.py`, `story_names.py`, `story_checkpoints.py`, and `agent_api/projects.py`** to delegate storage to `studio_db.py` (keeping `saved_state.LOCK` and `saved_state.path()` intact for callers/identity hashes, and handling corrupt pre-existing JSON files on `h3c_state/` cleanly).
- [ ] **Step 4: Run `python -m unittest tests.python.test_studio_db tests.test_story_checkpoints tests.test_story_names tests.test_agent_projects -v` and verify ALL PASS.**
- [ ] **Step 5: Commit `feat(db): back saved_state, story_library, and agent_projects with studio_db SQLite`.**

---

### Task 3: Library Service & `/h3c/library/*` HTTP Routes (`main`)

**Files:**
- Create: `h3_continuity/library_service.py`
- Modify: `h3_continuity/routes.py`
- Test: `tests/python/test_library_service.py`

**Interfaces:**
- Consumes: `studio_db`, `story_library`, `story_names`.
- Produces in `h3_continuity/library_service.py`:
  - `list_projects(*, q: str = "", view: str = "active", folder: str = "", sort: str = "updated", direction: str = "desc") -> dict` returning:
    `{"ok": True, "projects": [...], "folders": [{"name": str, "count": int}], "counts": {"active": int, "pinned": int, "archived": int, "trash": int, "duplicates": int, "empty": int, "all": int}}`
    Each project dict contains: `id`, `title`, `display_title`, `sequence`, `boxes`, `rendered`, `duration_s`, `updated`, `created`, `folder`, `pinned`, `archived`, `trashed_at`, `is_checkpoint`, `checkpoint_name`, `is_duplicate`, `duplicate_group`, `origin`, `status`.
  - `update_meta(project_id: str, *, title: str | None = None, folder: str | None = None, pinned: bool | None = None, archived: bool | None = None) -> dict`
  - `trash_project(project_id: str) -> dict`
  - `restore_project(project_id: str) -> dict`
  - `delete_project(project_id: str, *, delete_media: bool = False) -> dict`
  - `duplicate_project(project_id: str) -> dict`
  - `bulk_action(ids: list[str], action: str, *, folder: str = "", delete_media: bool = False) -> dict` returning `{"ok": True, "succeeded": [...], "failed": [{"id": str, "error": str}]}`
  - `manage_folder(action: str, name: str, new_name: str = "") -> dict`
- Routes registered in `h3_continuity/routes.py`:
  - `GET /h3c/library/projects`
  - `POST /h3c/library/projects/{id}/meta`
  - `POST /h3c/library/projects/{id}/trash`
  - `POST /h3c/library/projects/{id}/restore`
  - `POST /h3c/library/projects/{id}/delete`
  - `POST /h3c/library/projects/{id}/duplicate`
  - `POST /h3c/library/bulk`
  - `POST /h3c/library/folders`

- [ ] **Step 1: Write failing tests in `tests/python/test_library_service.py`** covering:
  - Listing + counts across `active`, `pinned`, `archived`, `trash`, `duplicates`, `empty`, `all`.
  - Duplicate detection (matching `content_hash` AND matching normalized `(title, boxes)` with `boxes > 0`), `duplicate_group` grouping.
  - FTS5 + substring search with punctuation (`"Stellar Jett - v3 (51)"`), folder filtering, sorting (`updated`, `created`, `title`, `clips`, `asc`/`desc`), pinned-first ordering in `active`.
  - Rename (`custom_title` taking precedence over `title` and `story_names`, working on immutable checkpoints too), pin, folder create/rename/delete (projects preserved on folder delete).
  - Trash → excluded from `active`/`duplicates`/`empty`, visible in `trash`, Restore → returns to `active`.
  - Bulk actions (`archive`, `unarchive`, `trash`, `restore`, `move`, `delete`) including partial-failure reporting when one ID is invalid/missing.
- [ ] **Step 2: Run `python -m unittest tests.python.test_library_service -v` and verify FAIL.**
- [ ] **Step 3: Implement `h3_continuity/library_service.py` and register `/h3c/library/*` routes in `h3_continuity/routes.py`.**
- [ ] **Step 4: Run `python -m unittest tests.python.test_library_service -v` and verify PASS.**
- [ ] **Step 5: Commit `feat(library): add library_service and /h3c/library/* HTTP routes`.**

---

### Task 4: Minimal Projects-Only Library Manager UI (`web/h3c_library_manager.mjs`) & `main` Studio Wiring

**Files:**
- Create: `web/h3c_library_manager.mjs`
- Modify: `web/h3c_icons.mjs` (add `pin`, `folder`, `archive`, `search`, `chevron` icons if missing)
- Modify: `web/h3c_studio.mjs` (header `<title> ▾` trigger button, `Ctrl/Cmd+K` shortcut, open-dialog guard in `Studio.key()`, Library Manager wiring, active-project trash/delete handling)
- Modify: `web/h3c_story_panel.mjs` (add compact **Manage library…** button)
- Modify: `web/h3c_timeline.js` / `web/h3c_story.js` (wire `main` Library Manager adapter — open via `story.openSavedStory(id)` when `H3C_Story` exists, disabled Open with inline hint `"Open from a workflow with an H3C_Story node"` in Timeline-only workflows; cancel pending autosaves on current-project trash/delete; avoid eager 0-clip auto-save on blank `New project`)
- Test: `tests/web/library_manager.test.mjs`

**Interfaces:**
- Produces in `web/h3c_library_manager.mjs`:
  - `export class LibraryManager` constructed with `adapter`:
    - `request(path, body?) -> Promise<object>` (GET when `body === undefined`, POST JSON otherwise)
    - `currentId() -> string | null`
    - `canOpen() -> boolean` (returns `true` on RC and when `H3C_Story` is wired on `main`; `false` on Timeline-only `main`)
    - `openDisabledReason() -> string` (e.g. `"Open from a workflow with an H3C_Story node"`)
    - `supportsDeleteMediaOption() -> boolean` (`false` on `main`, `true` on RC — renders opt-in unchecked checkbox in permanent-delete confirm)
    - `openProject(project) -> Promise<void>`
    - `createProject() -> Promise<void>`
    - `onCurrentRemoved(ids, action) -> Promise<void>` (cancels pending autosave & switches/resets)
    - `onMutated() -> void` (refreshes Studio header title / StoryPanel)
  - Public methods: `open()`, `close()`, `get isOpen()`, `refresh()`, `destroy()`.
  - Pure helper exports for unit testing: `formatRelativeTime(ts, now)`, `selectDuplicateExtras(projects)`.

- [ ] **Step 1: Write failing JS tests in `tests/web/library_manager.test.mjs`** (using `tests/web/fake_dom.mjs`) covering:
  - Opens `<dialog>`, fetches `GET /h3c/library/projects`, renders rows with title/clips/rendered/time/folder/pin, highlights `[Current]`.
  - Search input queries backend with `q=...`; filter pills (`Active`, `Pinned`, `Archived`, `Trash`, conditional `Duplicates`/`Empty`) and folder/sort selectors update queries.
  - Conditional `Duplicates` pill shows `Select extras` helper which checks all non-newest copies in each duplicate group cleanly.
  - Inline Rename (`Rename` button or `F2`, `Enter` submits `POST /h3c/library/projects/{id}/meta`, `Esc` cancels without closing dialog).
  - Pin toggle, Move to folder, Archive, Trash, Restore, Permanent delete (and opt-in `delete_media` checkbox when `supportsDeleteMediaOption() === true`, unchecked by default).
  - Multi-select selection bar appears only when 1+ rows checked; bulk actions call `POST /h3c/library/bulk` and report partial `failed` items clearly.
  - Timeline-only `main` mode (`canOpen() === false`): allows search/rename/pin/folder/archive/trash/delete while disabling row Open and showing `"Open from a workflow with an H3C_Story node"`.
  - Trashing/deleting `[Current]` invokes `onCurrentRemoved`.
  - Keyboard navigation (`ArrowDown`/`ArrowUp`/`Enter`/`Escape`) does not leak events to Studio.
- [ ] **Step 2: Run `node --test tests/web/library_manager.test.mjs` and verify FAIL.**
- [ ] **Step 3: Implement `web/h3c_library_manager.mjs`** (dark slate palette matching Spec §7.1, responsive mobile `<= 600px` sheet, accessible roles/labels) and wire into `web/h3c_icons.mjs`, `web/h3c_studio.mjs`, `web/h3c_story_panel.mjs`, `web/h3c_timeline.js`, `web/h3c_story.js`.
- [ ] **Step 4: Run `node tools/module_versions.mjs --write` and `node --test tests/web/library_manager.test.mjs`.** Verify PASS.
- [ ] **Step 5: Commit `feat(ui): add minimal Projects Library Manager modal and wire into Studio`.**

---

### Task 5: Phase 1 Full Verification & Merge to `main`

- [ ] **Step 1:** Run `node tools/module_versions.mjs --check`, `node tests/run.mjs`, and `git diff --check` in `.worktrees/feat-sqlite-library-manager`.
- [ ] **Step 2:** Verify zero failures across all Python and JS suites (and inspect `git status` / `git diff main --stat`).
- [ ] **Step 3:** Merge `feat/sqlite-library-manager` cleanly into `main` (fast-forward if clean) and re-run `node tests/run.mjs` on `main`.

---

## Phase 2 — Sync `feat/h3-story-rewrite-magnetic-cut` (RC Worktree `.worktrees/feat-h3-story-magnetic-cut`)

### Task 6: Merge `main` into RC & Re-back RC `project_store.py` + `library_service.py` onto `studio_db.py`

**Files (in `.worktrees/feat-h3-story-magnetic-cut`):**
- Modify: `h3_continuity/project_store.py`
- Modify: `h3_continuity/library_service.py` (connect to `project_store` + `studio_db` `projects` tables)
- Modify: `h3_continuity/routes.py` (ensure `/h3c/library/*` routes registered alongside `/h3c/projects/*`)
- Modify: `h3_continuity/story_backend.py`, `h3_continuity/image_descriptions.py` (back `_ai_settings` and `_image_descriptions` via `studio_db.setting_get`/`setting_set` with auto-migration)
- Test: `tests/python/test_project_store.py`, `tests/python/test_studio_db.py`, `tests/python/test_library_service.py`

**Interfaces:**
- `project_store.py` preserves all existing function signatures (`save_current`, `load_current`, `list_projects`, `delete_project`, `duplicate_project`, `create_checkpoint`, `list_checkpoints`, `restore_checkpoint`, `delete_checkpoint`, `referenced_takes`, `export_json`, `import_json`, `import_legacy_h3c_state`, `save_workflow_snapshot`, `load_workflow_snapshot`), now backed by `studio_db.py` tables (`projects`, `project_checkpoints`, `project_take_refs`, `studio_settings`, `library_meta`, `projects_fts`):
  - `delete_project(project_id, *, delete_media=False)`: deletes DB row; when `delete_media=True`, removes `output/h3_sequences/<seq>/` ONLY if zero other projects in `projects` AND zero saved native workflows under `user/*/workflows/**/*.json` reference that sequence (and sequence is safely contained under `output/h3_sequences/` with no symlinks).
  - `h3c_projects_migrated_v1` auto-migrates BOTH disk `h3c_projects/<pid>/*.json` AND Phase-1 `kv_state` (`kind='library'` + `'workflow'` overlay, skipping `'deleted'`), preserving 64-hex IDs so Phase-1 `library_meta` (pins/folders/custom_title/archive/trash) carries over seamlessly.
  - `import_legacy_h3c_state()` deduplicates by `content_hash` and imports legacy checkpoints as checkpoints or `origin='legacy', archived=1`.
  - `find_project_by_sequence(sequence: str) -> str | None` exposed for unbound-workflow deduplication.

- [ ] **Step 1:** Merge `main` into `.worktrees/feat-h3-story-magnetic-cut` cleanly (keeping RC's deletions of `saved_state.py`, `story_library.py`, `story_checkpoints.py`, `story_names.py`, `generations.py`, `web/h3c_saved_state.mjs`, `web/h3c_story_library.mjs`, `web/h3c_story_groups.mjs`, `web/h3c_story_panel.mjs`, while taking `studio_db.py`, `library_service.py`, `web/h3c_library_manager.mjs`, and tests).
- [ ] **Step 2:** Write failing tests in `tests/python/test_project_store.py` & `tests/python/test_library_service.py` covering:
  - Auto-migration from disk `h3c_projects/<pid>/*.json` + `_ai_settings.json` + `_image_descriptions.json` AND Phase-1 `kv_state` rows with preserved `library_meta` pins/folders/custom titles.
  - `referenced_takes()` powered by indexed `project_take_refs` table.
  - `delete_project(..., delete_media=False)` keeps sequence folder; `delete_project(..., delete_media=True)` deletes sequence folder only when unreferenced by other projects and native workflows.
  - Legacy import deduplication (no 5× identical active duplicates).
  - Bidirectional title sync (`update_meta(title=...)` updates `custom_title`, `projects.title`, and `timeline.story.title`; `save_current` reflects Story → Brief title updates).
- [ ] **Step 3:** Run tests and verify FAIL.
- [ ] **Step 4:** Implement SQLite-backed `project_store.py`, RC `library_service.py`, and settings migration in `story_backend.py` / `image_descriptions.py`.
- [ ] **Step 5:** Run `python -m unittest tests.python.test_project_store tests.python.test_studio_db tests.python.test_library_service -v` and verify PASS.
- [ ] **Step 6:** Commit `feat(rc): back project_store and library_service with shared studio_db SQLite`.

---

### Task 7: Wire `web/h3c_library_manager.mjs` into RC Studio & Clean Up Header / Clutter

**Files (in `.worktrees/feat-h3-story-magnetic-cut`):**
- Modify: `web/h3c_studio.mjs` (replace duplicate `this.nameEl` + `<select class="h3cx-story-switcher">` with single compact `<title> ▾` trigger opening `LibraryManager`; remove redundant `+ New story` button in Project settings; keep `Ctrl/Cmd+K` shortcut & open-dialog key guard; pass `supportsDeleteMediaOption: () => true`)
- Modify: `web/h3c_timeline.js` (cancel pending autosaves on current-project trash/delete + auto-switch to next active project or unsaved blank draft; stop eager saving of untouched 0-clip `Project-<hex>` on `New project`; match existing `sequence` before minting duplicate `project_id` on unbound workflow open)
- Modify: `web/h3c_project_switch.mjs` (clean helper for unsaved blank draft + project switching)
- Test: `tests/web/library_manager.test.mjs`, `tests/js/project_store.test.mjs`

- [ ] **Step 1:** Add/update JS tests covering:
  - RC Studio header renders ONE project trigger button (no duplicate `nameEl` + `<select class="h3cx-story-switcher">`).
  - RC permanent-delete confirmation shows unchecked *"Also delete unreferenced rendered videos & takes from disk"* checkbox and sends `delete_media: true/false` accurately.
  - `New project` does NOT immediately POST an empty 0-clip `Project-<hex>` row before user edit.
  - Trashing/deleting `[Current]` cancels pending save timers and switches to next active project or unsaved blank draft.
- [ ] **Step 2:** Run `node --test tests/web/library_manager.test.mjs tests/js/project_store.test.mjs` and verify FAIL.
- [ ] **Step 3:** Implement RC frontend updates in `web/h3c_studio.mjs`, `web/h3c_timeline.js`, `web/h3c_project_switch.mjs`.
- [ ] **Step 4:** Run `node tools/module_versions.mjs --write` and `node --test tests/web/library_manager.test.mjs tests/js/project_store.test.mjs`. Verify PASS.
- [ ] **Step 5:** Commit `feat(rc): replace project dropdown with Library Manager and stop draft clutter`.

---

### Task 8: Phase 2 Full RC Verification

- [ ] **Step 1:** Run `node tools/module_versions.mjs --check`, `node tests/run.mjs`, and `git diff --check` in `.worktrees/feat-h3-story-magnetic-cut`.
- [ ] **Step 2:** Verify all Python, JS, and web tests pass with 0 regressions; summarize exact commits, test counts, and migration safety for the user.
