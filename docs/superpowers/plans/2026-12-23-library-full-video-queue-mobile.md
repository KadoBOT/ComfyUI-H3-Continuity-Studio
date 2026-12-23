# Fast Folder-First Library, Instant Sequential Full Video, Queue Hardening & Mobile Fixes Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make opening the Project Library instantaneous with mandatory folder-first lazy expansion (`"General"` default), replace slow server-side Full Video previews with an instant dual-`<video>` sequential browser player, eliminate silent `QueueFeed` stalls, and fix the broken Mobile "More" page and Mobile Timeline bridge.

**Architecture:** The work splits into four clean vertical tracks across 8 tasks: (1) SQLite scalar library queries + mandatory `"General"` folder migration + folder-first accordion UI + MCP/docs parity; (2) pure playlist builder & `SequencePlayer` (strictly `<= 2 <video>` elements + synced soundtrack `<audio>` via additive `status.soundtrack_files`) integrated into `Studio` alongside explicit `Export master`/`Export video`; (3) `QueueFeed` / `runState()` / `progressText()` resilience + backend export concurrency hardening (`sequence_lock`, atomic manifest write retry, bounded encoder threads); and (4) targeted mobile CSS/DOM fixes for the More page and Timeline bridge.

**Tech Stack:** Python 3 (stdlib `sqlite3`, `aiohttp`, `av`/PyAV), Vanilla ES Modules (`web/*.mjs`, `web/h3c_timeline.js`), Node built-in test runner (`node:test` + `tests/web/fake_dom.mjs`), Python `unittest`, FastMCP (`mcp_adapter/`), MkDocs strict build.

**Spec:** [docs/superpowers/specs/2026-12-23-library-full-video-queue-mobile-design.md](../specs/2026-12-23-library-full-video-queue-mobile-design.md)

---

## Global Constraints

- **Default protected folder:** `DEFAULT_FOLDER = "General"` cannot be renamed or deleted; every project must belong to a non-empty folder (reject `folder=""` on explicit move/update).
- **Blank-draft preservation:** Leaving Title blank in New Project keeps the project unsaved (`revision: 0`) with `_pendingFolder`, creating the folder immediately only if it is new, and persisting the project row only on first edit.
- **Managed API isolation:** Never modify `POST /h3c/api/v1/projects`, `timeline_api/contracts.py`, `records.sqlite3`, or `h3_create_project`.
- **Browser connection budget:** `SequencePlayer` must mount **at most 2 `<video>` elements** concurrently (active + standby preloader) and never auto-call `POST /h3c/timeline/video/build` when clips can play sequentially.
- **Soundtrack replacement rule:** Whenever any `in_full_video: true` soundtrack resolves to a playable file, mute `<video>` playback so the soundtrack replaces H3 clip audio (matching `audio_tracks.py`).
- **Windows file-handle safety:** `Studio.letGo()` / `setScreen()` must pause, strip `src`, and `.load()` every `<video>` and `<audio>` element; `store._dump_manifest()` must use a unique temp file + Windows `os.replace` retry loop.
- **MCP & Adapter parity (`AGENTS.md`):** Keep `mcp_adapter/` strictly free of ComfyUI, `torch`, `folder_paths`, and `av` imports; keep `coverage.json`, `docs/MCP.md`, `guide/automation/mcp.md`, and `skills/h3-continuity-api/SKILL.md` in sync; never put dev skills under `skills/`.
- **Web cache busting:** After editing any file under `web/`, run `node tools/module_versions.mjs --write` and verify with `node tools/module_versions.mjs --check`.
- **Python test interpreter:** Targeted host Python tests use `$env:COMFY_ROOT="C:/Users/ricar/ComfyUI/ComfyUI_windows_portable/ComfyUI"` and `C:/Users/ricar/ComfyUI/ComfyUI_windows_portable/python_embeded/python.exe` (or full `node tests/run.mjs`).

## Review Focus

1. **Legacy unfoldered DBs & rows missing `library_meta`:** Upgrading a pre-existing DB containing `folder = ""` or rows with no `library_meta` record must migrate cleanly into `"General"` and return accurate folder counts on `include_projects=0`. *(Pinned in Tasks 1 & 2)*
2. **Stale `_RENDERED_CACHE` after external render or deletion:** Adding, modifying, or removing `manifest.json` on disk after a library query must immediately invalidate the mtime/size cache and report the updated `rendered` count. *(Pinned in Task 2)*
3. **Live append during playback & Windows `letGo()` handle release:** When a new clip finishes rendering while `SequencePlayer` is playing `Video so far`, `updatePlaylist()` must extend the playlist without restarting or losing `currentTime`; calling `letGo()` must strip `src` on both `<video>` slots and every `<audio>` element. *(Pinned in Tasks 4 & 5)*
4. **False-positive `'gone'` during `/queue`→`/history` handoff & hidden stop notices while running:** A single transient HTTP 503 or single `'gone'` lookup must NOT terminate `QueueFeed`, while two consecutive `'gone'` lookups MUST stop it and immediately render `feedNote` even when `watch.running === true`. *(Pinned in Task 6)*
5. **Mobile↔Desktop round-trip & bridge diamond geometry:** Resizing mobile→desktop must restore compact icon-only `projectActions` in the header without broken labels, and mobile bridge diamonds must stay 14×14px (exempt from 44px button padding) with 44×44 `::after` hit targets and scroll `bridgeDetails` into view on tap. *(Pinned in Task 7)*

---

## File Map

| File | Role |
|---|---|
| `h3_continuity/studio_db.py` | `DEFAULT_FOLDER`, `checkpoint_name` schema migration, mandatory-folder migration, non-empty folder enforcement, protected `"General"`, `folder_delete(..., move_to=...)` returning affected project IDs |
| `h3_continuity/project_store.py` | `save_current(..., folder=...)`, `import_json(..., folder=...)`, `duplicate_project` inheriting folder, `checkpoint_name` write, `sync_folder_fts(project_ids, folder)` |
| `h3_continuity/library_service.py` | Scalar-only `LEFT JOIN` listing (zero JSON blobs), `_RENDERED_CACHE`, `include_projects` flag, `O(1)` `_get_item()`, `manage_folder(..., move_to=...)` using `sync_folder_fts()` |
| `h3_continuity/routes.py` & `h3_continuity/agent_api/projects.py` | Wire `include_projects`, `move_to`, and optional `folder` on project save/agent-save/import routes |
| `mcp_adapter/src/h3c_mcp/tools/library.py`, `projects.py`, `docs/MCP.md`, `guide/automation/mcp.md`, `skills/h3-continuity-api/SKILL.md` | MCP tool parity (`include_projects`, `move_to`, optional `folder`) + docs/skills sync |
| `web/h3c_library_manager.mjs` | Folder-first `<details>` lazy accordion UI, single-folder expansion fetch, cross-folder search, flat duplicates view, folder delete destination picker, removal of `(No folder)` |
| `web/h3c_studio.mjs`, `web/h3c_timeline.js`, `web/h3c_project_switch.mjs` | New Project folder picker + `_pendingFolder`; `SequencePlayer` integration + `activePlayer()` + explicit `Export master`/`Export video`; `runState()` sequential `/queue`→`/history`; `.h3cx-progress-warn`; Mobile More & Mobile Bridge CSS |
| `web/h3c_sequence_player.mjs` *(new)* | Pure `buildSequencePlaylist()` + dual-`<video>` `SequencePlayer` with gap timer, soundtrack sync, unified controls, region/loop, live append, and `release()` |
| `web/h3c_timeline_editor.mjs`, `web/h3c_partial_video.mjs` | `joinPreviewRegion()` for rendered adjacent takes; `openBridgeFor()` scrollIntoView; sequential preview label helpers |
| `web/h3c_queue_feed.mjs`, `web/h3c_render_watch.mjs` | Single-flight `reconcile()`, 2-strike `'gone'`, transient `post()` retry; `progressText()` showing `feed.note` while `watch.running` |
| `h3_continuity/timeline_node.py`, `h3_continuity/store.py`, `h3_continuity/media.py`, `h3_continuity/track_output.py`, `h3_continuity/nodes.py` | Additive `status.soundtrack_files`; move `stacks.substitute` off `sequence_lock`; `store._dump_manifest()` unique temp + retry; bounded background encoder threads |
| `web/h3c_switch_section.mjs`, `web/h3c_bridges.mjs` | Mobile spacing/wrapping rules for Bridge panel |

---

### Task 1: SQLite Mandatory Folders Schema, Migration & Fast Targeted FTS

**Files:**
- Modify: `h3_continuity/studio_db.py:20-137,173-220,610-865`
- Modify: `h3_continuity/project_store.py:290-465,601-765,1569-1706`
- Test: `tests/python/test_studio_db.py`

**Interfaces:**
- Produces in `h3_continuity/studio_db.py`:
  - `DEFAULT_FOLDER = "General"`
  - `migrate_mandatory_folders_if_needed(path: str | None = None) -> int`
  - `meta_upsert(project_key, *, folder=None, ...)` — rejects empty/whitespace `folder`, defaults new/missing rows to `DEFAULT_FOLDER`
  - `folder_rename(old_name: str, new_name: str) -> tuple[str, list[str]]` (or `folder_rename(...) -> str` + `folder_rename_with_ids(...) -> tuple[str, list[str]]` — keep `folder_rename` returning `str` if existing callers expect `str`, and add `folder_rename_affected` / `folder_delete(..., move_to: str | None = None) -> list[str]` — specifically: let `folder_rename` keep returning `str` and add `folder_project_keys(name: str)` or have `studio_db.folder_rename` / `studio_db.folder_delete` update `projects_fts` atomically inside the same SQLite transaction! Updating `projects_fts` directly inside the `studio_db` transaction guarantees atomicity AND preserves the existing `folder_rename() -> str` return signature!)
  - Let's lock that clean contract:
    - `folder_rename(old_name: str, new_name: str) -> str`: rejects `old_name == DEFAULT_FOLDER`, updates `library_meta`, `library_folders`, and updates `projects_fts` for ONLY the moved `project_key`s in the same transaction (zero `timeline_json` reads).
    - `folder_delete(name: str, *, move_to: str | None = None) -> str`: rejects `name == DEFAULT_FOLDER`, resolves `target = move_to or DEFAULT_FOLDER`, rejects `target == name`, ensures `target` exists in `library_folders`, moves `library_meta` rows to `target`, removes `name` from `library_folders`, updates `projects_fts` for ONLY the moved `project_key`s in the same transaction, and returns `target`.
- Produces in `h3_continuity/project_store.py`:
  - `save_current(project_id, *, title, sequence, timeline, story_settings=None, expected_revision=None, client_id="", folder=None, _notify=True) -> dict` — stores `projects.checkpoint_name` and assigns non-empty folder (explicit `folder`, else existing non-empty `meta.folder`, else `studio_db.DEFAULT_FOLDER`).
  - `import_json(payload, *, folder: str | None = None) -> dict` — assigns explicit `folder` or `payload.get("folder")` / `metadata.get("folder")` or `studio_db.DEFAULT_FOLDER`.
  - `duplicate_project(project_id, new_title=None) -> dict` — inherits source project's folder (or `studio_db.DEFAULT_FOLDER`).

- [ ] **Step 1: Write failing tests in `tests/python/test_studio_db.py`**

Add tests covering:
- `test_mandatory_folders_migration_assigns_general_and_backfills_checkpoint_name`: Seed a raw DB with projects having `library_meta.folder = ''`, a project with NO `library_meta` row, and `story_settings_json = '{"legacy_checkpoint_name": "Pass 1"}'`; reset `_MIGRATED_PATHS`, open via `studio_db.connect()`, and assert `"General"` exists in `folders_list()`, both projects have `meta["folder"] == "General"`, `projects.checkpoint_name == "Pass 1"`, and `fts_search("General")` finds both. *(Review Focus #1)*
- `test_meta_upsert_rejects_empty_folder_and_defaults_to_general`: Assert `meta_upsert("p1")` sets `folder == "General"`; assert `meta_upsert("p1", folder="")` and `meta_upsert("p1", folder="   ")` raise `ValueError`.
- `test_general_folder_protected_from_rename_and_delete`: Assert `folder_rename("General", "Other")` and `folder_delete("General")` raise `ValueError`.
- `test_folder_delete_moves_projects_to_target_or_general_and_updates_fts`: Create `"Client A"` and `"Archive Box"`, assign `"p1"` to `"Client A"`, delete `"Client A"` with `move_to="Archive Box"` -> assert `meta_get("p1")["folder"] == "Archive Box"` and `fts_search("Archive Box")` matches `"p1"`; delete `"Archive Box"` with default `move_to=None` -> assert `meta_get("p1")["folder"] == "General"`; assert `folder_delete("Client B", move_to="Client B")` raises `ValueError`.
- `test_save_current_import_and_duplicate_preserve_mandatory_folder`: Assert `save_current(..., folder="Shorts")` saves in `"Shorts"`, `duplicate_project()` keeps `"Shorts"`, `import_json(archive, folder="Imported")` saves in `"Imported"`, and `import_json(archive)` defaults to `"General"`.

- [ ] **Step 2: Run targeted tests to verify they fail**

Run:
```powershell
$env:COMFY_ROOT="C:/Users/ricar/ComfyUI/ComfyUI_windows_portable/ComfyUI"
C:/Users/ricar/ComfyUI/ComfyUI_windows_portable/python_embeded/python.exe -m unittest tests/python/test_studio_db.py -v
```
Expected: FAIL on the new mandatory-folder tests (AttributeError/AssertionError).

- [ ] **Step 3: Implement schema migration, mandatory folder rules & targeted FTS updates in `h3_continuity/studio_db.py` and `h3_continuity/project_store.py`**

- In `h3_continuity/studio_db.py`:
  - Define `DEFAULT_FOLDER = "General"`.
  - Add `checkpoint_name TEXT NOT NULL DEFAULT ''` to `projects` in `_SCHEMA_SQL` and `CREATE INDEX IF NOT EXISTS idx_projects_rev_updated ON projects(revision, updated DESC, id ASC);`.
  - In `_ensure_schema()`: check `PRAGMA table_info(projects)` and run `ALTER TABLE projects ADD COLUMN checkpoint_name TEXT NOT NULL DEFAULT ''` if absent; also run `INSERT OR IGNORE INTO library_folders (name, created) VALUES (?, ?)` for `DEFAULT_FOLDER`.
  - Add `migrate_mandatory_folders_if_needed(target)` called from `_ensure_initialized()` right after `project_store.migrate_h3c_projects_if_needed(target)` (guarded by `studio_meta` key `'mandatory_folders_v1'`):
    - Ensure `DEFAULT_FOLDER` in `library_folders`.
    - Backfill `checkpoint_name` for any `projects` rows where `revision > 0 AND checkpoint_name = ''` whose `story_settings_json` contains `legacy_checkpoint_name`.
    - Insert missing `library_meta` rows (folder `DEFAULT_FOLDER`) for `projects WHERE revision > 0` without a `library_meta` row, and `UPDATE library_meta SET folder = 'General' WHERE TRIM(folder) = ''`.
    - Update `projects_fts` for ONLY the project IDs updated above (never reading `timeline_json` for rows already indexed cleanly).
  - Add internal helper `_update_fts_folder_in_tx(db, project_keys: list[str], folder: str)` that reads `(project_key, title, sequence, body)` from `projects_fts WHERE project_key IN (...)` in chunks of 400 and re-inserts with the new `folder` (zero `timeline_json` reads).
  - Update `meta_upsert()`: reject empty/whitespace `folder` when explicitly passed (`_normalize_folder_name(folder, allow_empty=False)` -> raise `ValueError("Every project must belong to a folder.")` on empty); default new rows or existing empty `folder` to `DEFAULT_FOLDER`.
  - Update `folder_rename(old_name, new_name)` and `folder_delete(name, *, move_to=None)`: protect `DEFAULT_FOLDER`, collect affected `project_key`s before updating `library_meta`, update `library_meta` + `library_folders`, and call `_update_fts_folder_in_tx()` inside the same transaction.
- In `h3_continuity/project_store.py`:
  - Update `_upsert_meta_and_fts_in_tx(..., folder: str | None = None)` to enforce non-empty `folder` defaulting to `studio_db.DEFAULT_FOLDER` and insert into `library_folders`.
  - Update `save_current(..., folder: str | None = None)` to write `checkpoint_name = str(settings.get("legacy_checkpoint_name") or "")` into `projects` and pass `folder` to `_upsert_meta_and_fts_in_tx`.
  - Update `duplicate_project()` to read source `library_meta.folder` and pass it to `save_current(..., folder=...)`.
  - Update `import_json(payload, *, folder: str | None = None)` to resolve `folder` (`folder` arg -> `payload.get("folder")` -> `meta.get("folder")` -> `studio_db.DEFAULT_FOLDER`) and pass it to `save_current(..., folder=...)`.
  - Update any existing `test_studio_db.py` assertions that explicitly asserted `folder == ""` after `folder_delete` or `meta_upsert(folder="")` to match the new mandatory `"General"` folder contract.

- [ ] **Step 4: Run `test_studio_db.py` to verify all pass**

Run:
```powershell
$env:COMFY_ROOT="C:/Users/ricar/ComfyUI/ComfyUI_windows_portable/ComfyUI"
C:/Users/ricar/ComfyUI/ComfyUI_windows_portable/python_embeded/python.exe -m unittest tests/python/test_studio_db.py -v
```
Expected: PASS (0 failures).

- [ ] **Step 5: Commit**

```powershell
git add h3_continuity/studio_db.py h3_continuity/project_store.py tests/python/test_studio_db.py
git commit -m "feat(library): enforce mandatory folders with General migration and targeted FTS updates"
```

---

### Task 2: Fast Scalar Library Service, Routes & MCP Parity

**Files:**
- Modify: `h3_continuity/library_service.py:1-504`
- Modify: `h3_continuity/routes.py:1345-1610`
- Modify: `h3_continuity/agent_api/projects.py:450-520`
- Modify: `mcp_adapter/src/h3c_mcp/tools/library.py:1-125`
- Modify: `mcp_adapter/src/h3c_mcp/tools/projects.py:90-195`
- Modify: `docs/MCP.md`
- Modify: `guide/automation/mcp.md`
- Modify: `skills/h3-continuity-api/SKILL.md`
- Test: `tests/python/test_library_service.py`, `tests/test_mcp_coverage_guardrail.py`, `mcp_adapter/tests/test_library_tools.py` (or existing library/documentation tests in `mcp_adapter/tests/`)

**Interfaces:**
- Consumes: Task 1's `studio_db.DEFAULT_FOLDER`, `folder_delete(..., move_to=...)`, `folder_rename()`, `project_store.save_current(..., folder=...)`, `import_json(..., folder=...)`.
- Produces:
  - `library_service.list_projects(*, q="", view="active", folder="", sort="updated", direction="desc", include_projects: bool = True) -> dict[str, Any]` returning `{ok, projects, folders, counts, default_folder: "General"}` where each folder item is `{name, count}` (count for the active `view`) and `projects == []` when `include_projects=False`.
  - `library_service.manage_folder(action: str, name: str, new_name: str = "", move_to: str = "") -> dict[str, Any]`
  - `GET /h3c/library/projects?include_projects=0|1&...`
  - `POST /h3c/library/folders` accepting `{action, name, new_name?, move_to?}`
  - `POST /h3c/projects/{id}/save`, `POST /h3c/agent/projects/save`, `POST /h3c/projects/import` accepting optional `folder`
  - MCP tools: `h3_library_search(..., include_projects: bool = True)`, `h3_library_folders(action, name, new_name='', move_to='')`, `h3_save_project(..., folder: str | None = None)`, `h3_project_import_json(..., folder: str | None = None)`.

- [ ] **Step 1: Write failing tests in `tests/python/test_library_service.py` and `mcp_adapter/tests/`**

Add tests in `tests/python/test_library_service.py`:
- `test_include_projects_false_returns_folders_and_counts_without_manifest_reads`: Create 5 projects across `"General"` and `"Shorts"`, monkeypatch `store.load_manifest` to increment a call counter, call `list_projects(view="active", include_projects=False)` -> assert `projects == []`, `default_folder == "General"`, `counts["active"] == 5`, `folders` contains accurate per-folder counts, and `store.load_manifest` call count is **0** (for projects with `boxes > 0`). *(Review Focus #1)*
- `test_list_projects_folder_reads_only_that_folder_manifests_and_invalidates_cache`: Expand only `"Shorts"` (`list_projects(folder="Shorts", include_projects=True)`) -> assert `store.load_manifest` is called ONLY for sequences in `"Shorts"`. Repeat call -> assert cache hit (`0` additional `load_manifest` reads). Modify `manifest.json` on disk (adding a rendered segment) -> assert next call detects mtime/size change and returns the updated `rendered` count. Remove `manifest.json` -> assert `rendered == 0`. *(Review Focus #2)*
- `test_get_item_and_bulk_action_are_single_row_not_full_scan`: Monkeypatch `_load_scalar_rows` to raise if called during `update_meta`, `trash_project`, `restore_project`, or `bulk_action` -> assert all succeed via single-row `_get_item()` without scanning all projects.
- `test_update_meta_and_bulk_move_reject_empty_folder`: Assert `update_meta(pid, folder="")` raises `ValueError`, and `bulk_action([pid], "move", folder="")` records failure in `failed`.
- `test_manage_folder_delete_moves_to_destination_without_sync_all_fts`: Monkeypatch `project_store.sync_all_fts` to raise -> assert `manage_folder("rename", ...)` and `manage_folder("delete", "Shorts", move_to="Client A")` succeed and return updated folder counts.
- Add MCP unit tests in `mcp_adapter/tests/` verifying `h3_library_search(include_projects=False)` encodes `include_projects=0`, `h3_library_folders(action='delete', name='Old', move_to='Target')` sends `move_to`, `h3_save_project(..., folder='Client A')` forwards `folder` on native targets, and `h3_project_import_json(..., folder='Client A')` forwards `folder`.

- [ ] **Step 2: Run tests to verify they fail**

Run:
```powershell
$env:COMFY_ROOT="C:/Users/ricar/ComfyUI/ComfyUI_windows_portable/ComfyUI"
C:/Users/ricar/ComfyUI/ComfyUI_windows_portable/python_embeded/python.exe -m unittest tests/python/test_library_service.py -v
uv run --project mcp_adapter python -m unittest discover -s mcp_adapter/tests -t mcp_adapter -v
```
Expected: FAIL on the newly added tests.

- [ ] **Step 3: Implement fast scalar `library_service.py`, route params, MCP tool updates & docs/skills sync**

- In `h3_continuity/library_service.py`:
  - Add thread-safe `_RENDERED_CACHE` keyed by `sequence_dir` storing `(st_mtime_ns, st_size, count)`. In `_rendered(sequence, cache)`: stat `manifest.json`; on cache match return cached count; on `FileNotFoundError` return `0` (evicting stale cache entry); otherwise parse `manifest.json` and update cache.
  - Replace `_load_all_items()` with `_load_scalar_rows()` executing the single `LEFT JOIN` query selecting ONLY scalar columns (`id, title, sequence, box_count, duration_s, checkpoint_name, created, updated` + `library_meta` columns — zero `timeline_json`, zero `story_settings_json`, zero `_rendered()` calls).
  - Run `_annotate_duplicates()` over scalar rows; compute `counts` (checking `_rendered()` ONLY for the rare non-trashed rows where `boxes == 0` so `empty` count remains exact) and per-view `folders` counts (all folders from `studio_db.folders_list()` with counts for `view_norm`).
  - In `list_projects(..., include_projects: bool = True)`: if `not include_projects`, return immediately with `"projects": [], "folders": folders, "counts": counts, "default_folder": studio_db.DEFAULT_FOLDER`. Otherwise filter (`view`, `folder`, `q`), sort, and populate `"rendered"` ONLY for the returned `ordered` items.
  - Replace `_get_item(project_id)` with an `O(1)` single-row SQLite query + targeted duplicate check (`WHERE content_hash = ? OR (box_count > 0 AND box_count = ? AND LOWER(TRIM(title)) = ?)`), never calling `_load_scalar_rows()`.
  - Update `manage_folder(action, name, new_name="", move_to="")`: remove `project_store.sync_all_fts()` (Task 1 updates FTS inside the transaction) and compute `_folders_summary()` directly via fast SQL `GROUP BY folder` (zero `_load_all_items()`!).
  - Update `bulk_action`: reject empty `folder` on `action == "move"` cleanly; pass through `update_meta`.
- In `h3_continuity/routes.py`:
  - `library_projects_list`: pass `include_projects=query.get("include_projects", "1").lower() not in ("0", "false", "no")`.
  - `library_folders_manage`: pass `move_to=body.get("move_to", "")`.
  - `project_save`: pass `folder=body.get("folder")`.
  - `project_import`: pass `folder=body.get("folder")`.
- In `h3_continuity/agent_api/projects.py`:
  - Accept optional `folder` in `save_project` body (`POST /h3c/agent/projects/save`) and forward to `project_store.save_current(..., folder=folder)`.
- In `mcp_adapter/src/h3c_mcp/tools/library.py` & `projects.py`:
  - Add `include_projects: bool = True` to `h3_library_search`.
  - Add `move_to: str = ''` to `h3_library_folders`.
  - Add `folder: str | None = None` to `h3_save_project` (native target only; reject with `unsupported_target_operation` if supplied for managed target) and `h3_project_import_json`.
- Update `docs/MCP.md`, `guide/automation/mcp.md`, and `skills/h3-continuity-api/SKILL.md` to document `include_projects`, `move_to`, mandatory `"General"` folder, and optional `folder` on save/import.
- Update any legacy assertions in `tests/python/test_library_service.py` that expected unfoldered `folder == ""`.

- [ ] **Step 4: Run library, guardrail & MCP adapter tests to verify all pass**

Run:
```powershell
$env:COMFY_ROOT="C:/Users/ricar/ComfyUI/ComfyUI_windows_portable/ComfyUI"
C:/Users/ricar/ComfyUI/ComfyUI_windows_portable/python_embeded/python.exe -m unittest tests/python/test_library_service.py tests/test_mcp_coverage_guardrail.py -v
uv run --project mcp_adapter python -m unittest discover -s mcp_adapter/tests -t mcp_adapter -v
```
Expected: PASS (0 failures across all three suites).

- [ ] **Step 5: Commit**

```powershell
git add h3_continuity/library_service.py h3_continuity/routes.py h3_continuity/agent_api/projects.py mcp_adapter/ docs/MCP.md guide/automation/mcp.md skills/h3-continuity-api/SKILL.md tests/python/test_library_service.py
git commit -m "perf(library): scalar SQLite queries, rendered cache, O(1) mutations, and MCP parity"
```

---

### Task 3: Folder-First Lazy Library UI & New Project Folder Picker

**Files:**
- Modify: `web/h3c_library_manager.mjs:1-1351`
- Modify: `web/h3c_studio.mjs:1097-1142,1268-1290`
- Modify: `web/h3c_timeline.js:1356-1420` (and where `projectStore.saveNow` is invoked on autosave)
- Modify: `web/h3c_project_switch.mjs:127-288`
- Test: `tests/web/library_manager.test.mjs`

**Interfaces:**
- Consumes: Task 2's `GET /h3c/library/projects?include_projects=0|1`, `POST /h3c/library/folders` (`move_to`), `POST /h3c/projects/{id}/save` (`folder`).
- Produces:
  - `LibraryManager`: folder-first `<details class="h3cl-folder-group">` accordion on open (`this.expandedFolder`), lazy fetch of expanded folder only, flat search results across all folders when `this.query.trim()` is non-empty, flat `duplicates` view, folder delete confirm banner with destination `<select>`, Move / Bulk Move without `(No folder)`, `adapter.createProject({folder})` callback payload.
  - `Studio.openNewProject({folder} = {})`: modal with Title (optional) + Folder `<select>` (+ `+ New folder…` inline input) passing `{title, folder}` to `host.newProject(...)`.
  - `TimelineHost.newProject({title, folder})` & `createTimelineProject(host, title, {folder, ...})`: creates new folder if typed, preserves blank-draft semantics via `host._pendingFolder`, passes `folder` on first `saveNow()`.

- [ ] **Step 1: Write failing tests in `tests/web/library_manager.test.mjs`**

Add/update tests verifying:
- Opening `LibraryManager` calls `GET /h3c/library/projects?...&include_projects=0`, renders ONLY `<details class="h3cl-folder-group">` folder summaries (zero `.h3cl-row` project rows mounted yet).
- Clicking a folder `<summary>` calls `GET /h3c/library/projects?...&folder=Album&include_projects=1` and mounts ONLY `"Album"`'s project rows inside its `.h3cl-folder-body`; clicking `"Shorts"` collapses `"Album"`, clears `"Album"`'s rows, and loads ONLY `"Shorts"`; clicking `"Shorts"` again collapses back to folders-only.
- Typing in Search queries `include_projects=1` with `q=...` across all folders and shows flat matching project rows with folder pills; clearing Search returns to folder-first mode.
- `"General"` folder shows `Default` badge and has NO Rename/Delete buttons; custom folder Delete shows destination `<select>` defaulting to `"General"` and posts `{action: 'delete', name, move_to}`.
- Row Move and Bulk Move `<select>` contain NO `value=""` (`(No folder)`) option.
- Clicking `+ New project` passes `{folder: expandedFolder || 'General'}` to `adapter.createProject`.
- Add test (in `library_manager.test.mjs` or `tests/web/project_switch.test.mjs`) verifying `createTimelineProject` forwards `folder` on titled projects and preserves blank draft + `_pendingFolder` on untitled projects.

- [ ] **Step 2: Run JS tests to verify they fail**

Run: `node --test tests/web/library_manager.test.mjs`
Expected: FAIL on the new folder-first and mandatory-folder assertions.

- [ ] **Step 3: Implement folder-first accordion in `web/h3c_library_manager.mjs` and New Project folder picker in `web/h3c_studio.mjs`, `web/h3c_timeline.js`, `web/h3c_project_switch.mjs`**

- In `web/h3c_library_manager.mjs`:
  - Add `this.expandedFolder = null`, `this.defaultFolder = 'General'`, `this.folderLoading = null`.
  - Mode helper `isFolderFirstMode()`: returns `!this.query.trim() && this.view !== 'duplicates'`.
  - On `open()`: reset `this.expandedFolder = null`, `this.folder = ''`, call `this.refresh()`.
  - In `refresh()`:
    - In folder-first mode when `!this.expandedFolder`: fetch `include_projects=0` (`folder=''`), clear `this.projects = []`, render folder accordion (`renderFolderGroups()`).
    - In folder-first mode when `this.expandedFolder`: fetch `include_projects=1` with `folder=this.expandedFolder` (still receiving fresh `folders` + `counts` in the same response!), populate `this.projects`, render folder accordion with ONLY `this.expandedFolder` `<details open>` populated via `renderProjectRow()`.
    - In search or `duplicates` mode: fetch `include_projects=1` with `q` and optional `folder`, render flat list via `renderList()`.
  - Render each folder with semantic `<details class="h3cl-folder-group">` + `<summary class="h3cl-folder-summary">` (no heading tags inside `<summary>`, rotated chevron marker next to folder icon + name + count badge, inline Rename/Delete buttons on non-default folders using `stopPropagation()`, subtle `Default` tag on `"General"`).
  - Update `renderConfirmBar()` for `delete-folder`: add destination `<select class="h3cl-select">` containing all folders except `state.folder` (defaulting to `this.defaultFolder`), send `move_to` in `POST /h3c/library/folders`.
  - Remove `(No folder)` `<option value="">` from row Move and Bulk Move `<select>` controls.
  - Pass `{folder: this.expandedFolder || this.defaultFolder}` in `newProjectButton` -> `this.adapter.createProject?.({folder})`.
  - Keep keyboard navigation (`ArrowDown`/`ArrowUp`/`Enter`/`F2`/`Escape`) working on visible project rows when a folder is expanded or searching.
- In `web/h3c_studio.mjs`:
  - Update `createProject: async (opts) => { this.libraryManager?.close(); this.openNewProject(opts); }`.
  - Update `openNewProject({folder} = {})`: add a required Folder `<select>` (immediately seeded with `['General']` and asynchronously updated via `GET /h3c/library/projects?include_projects=0`) + `+ New folder…` option revealing a folder-name text input; pass `{title, folder}` to `host.newProject(...)`.
- In `web/h3c_timeline.js` & `web/h3c_project_switch.mjs`:
  - In `TimelineHost.newProject({title, folder})`: normalize `cleanFolder = (folder || '').trim() || 'General'`; if new folder typed, call `POST /h3c/library/folders {action: 'create', name: cleanFolder}` first; store `this._pendingFolder = cleanFolder`; if `cleanTitle` is non-empty, flush save with `folder: cleanFolder` and clear `_pendingFolder`; if `cleanTitle` is empty, keep blank draft (`revision: 0`) and include `folder: this._pendingFolder` in the next `projectStore.saveNow(...)` payload (clearing `_pendingFolder` once `revision >= 1`).
  - Update `createTimelineProject(host, title, opts)` to forward `opts.folder` to `saveNow` when provided.

- [ ] **Step 4: Run library & project-switch JS tests to verify all pass**

Run: `node --test tests/web/library_manager.test.mjs tests/web/project_switch*.test.mjs` (or exact matching test paths under `tests/web/`).
Expected: PASS (0 failures).

- [ ] **Step 5: Commit**

```powershell
git add web/h3c_library_manager.mjs web/h3c_studio.mjs web/h3c_timeline.js web/h3c_project_switch.mjs tests/web/library_manager.test.mjs
git commit -m "feat(library-ui): folder-first lazy accordion and mandatory folder picker on New project"
```

---

### Task 4: Instant Sequential Full Video Player & `status.soundtrack_files`

**Files:**
- Modify: `h3_continuity/timeline_node.py:520-530`
- Create: `web/h3c_sequence_player.mjs`
- Test: `tests/web/sequence_player.test.mjs`, `tests/python/test_on_demand_video_core.py`

**Interfaces:**
- Produces in `h3_continuity/timeline_node.py`:
  - Additive field `status["soundtrack_files"] = {slot: file_dict, ...}` on `POST /h3c/timeline/status` whenever `soundtrack` (`audio_tracks.marked(parsed, manifest.get('reference_audio'))`) resolves playable files (covering uploaded `clip.file`, `reference_replacements`, and wired ComfyUI audio snapshots in `manifest["reference_audio"]`).
- Produces in `web/h3c_sequence_player.mjs`:
  - `buildSequencePlaylist(state, status, viewUrl) -> { mode: 'none'|'so_far'|'full', segments: Segment[], audioTracks: AudioTrack[], replacesClipAudio: boolean, totalDuration: number, totalFrames: number, renderedBoxes: number, totalBoxes: number, hasOverlapApprox: boolean, hasPendingBridge: boolean, clock: Array<[number, number, number, number]>, key: string }`
  - `class SequencePlayer`:
    - `root` (DOM `.h3csp-root`), `dataset` (`{view: 'full'}`), `playlist`
    - Properties: `currentTime` (get/set), `duration` (get), `paused` (get), `playbackRate` (get/set), `loop` (get/set), `muted` (get/set)
    - Methods: `play()`, `pause()`, `seek(outputSec)`, `playRegion({start, end, loop})`, `clearRegion()`, `updatePlaylist(nextPlaylist)`, `release()`, `destroy()`
    - Callbacks: `onTimeUpdate(outputSec)`, `onPlayStateChange(playing)`, `onEnded()`

- [ ] **Step 1: Write failing tests in `tests/web/sequence_player.test.mjs` and `tests/python/test_on_demand_video_core.py`**

In `tests/python/test_on_demand_video_core.py`:
- `test_status_exposes_soundtrack_files_for_uploaded_and_wired_audio`: Build a timeline with an `in_full_video: true` audio clip backed by `manifest["reference_audio"]` -> assert `timeline_node.request_status(...)` returns `status["soundtrack_files"][slot]` pointing to the saved audio file descriptor.

In `tests/web/sequence_player.test.mjs`:
- `buildSequencePlaylist` builds segments honoring `trim_in`/`trim_out`, preferring `entry.stack.file` (`sourceStartSec === 0`), inserting FLF2VA/insert bridges (`movesTimeline: false`), trimming & splicing `edit` bridges (`left`/`right`), applying `loop_trim` (-1 frame on final clip), stopping at contiguous rendered prefix (`mode: 'so_far'`), emitting synthetic `kind: 'gap'` segments on multi-track `visibleSpans` gaps, and flagging `hasOverlapApprox` on `overlap_switches` with `fade > 0`.
- `buildSequencePlaylist` resolves `in_full_video: true` soundtracks from `status.soundtrack_files` (with `clip.file` fallback) and sets `replacesClipAudio: true`.
- `SequencePlayer` mounts **at most 2 `<video>` elements** even for a 25-clip playlist (`root.querySelectorAll('video').length === 2`), preloads only `activeIndex + 1` once active slot is ready, advances seamlessly across segment boundaries and gap timers, mutes `<video>` elements when `replacesClipAudio === true`, syncs `<audio>` windows, handles `playRegion({start, end, loop})` across a clip boundary, appends newly rendered clips via `updatePlaylist()` without resetting `currentTime`, and `release()` pauses + strips `src` + calls `.load()` on BOTH `<video>` slots and all `<audio>` elements. *(Review Focus #3)*

- [ ] **Step 2: Run tests to verify they fail**

Run:
```powershell
node --test tests/web/sequence_player.test.mjs
$env:COMFY_ROOT="C:/Users/ricar/ComfyUI/ComfyUI_windows_portable/ComfyUI"
C:/Users/ricar/ComfyUI/ComfyUI_windows_portable/python_embeded/python.exe -m unittest tests/python/test_on_demand_video_core.py -v
```
Expected: FAIL (`h3c_sequence_player.mjs` missing; `soundtrack_files` missing).

- [ ] **Step 3: Add `status["soundtrack_files"]` in `h3_continuity/timeline_node.py` and implement `web/h3c_sequence_player.mjs`**

- In `h3_continuity/timeline_node.py` (`_request_status_prepared`, near line 522):
  - When `soundtrack` is a non-empty list, set `status["soundtrack_files"] = {clip["slot"]: clip["file"] for clip in soundtrack if isinstance(clip, dict) and clip.get("slot") and clip.get("file")}`.
- Create `web/h3c_sequence_player.mjs`:
  - Import `FPS`, `visibleFrames`, `isLoopTrimActive` from `./h3c_timeline_model.mjs`, `* as tracks` from `./h3c_tracks.mjs`, `timelineAudioParts`, `resolveWindows`, `outputWindows` from `./h3c_audio_windows.mjs`, `icon` from `./h3c_icons.mjs`, and `setText` from `./h3c_dom.mjs`.
  - Implement `buildSequencePlaylist(state, status, viewUrl)` following Section 4.2.A of the spec (using `tracks.visibleSpans` when `tracks.enabled(state)` is true, interleaving bridges, emitting `'gap'` segments for `id === null`, trimming `edit` bridges, trimming 1 frame for `isLoopTrimActive`, computing `clock` & `audioTracks` & `replacesClipAudio` & deterministic `key`).
  - Implement `SequencePlayer` with self-injected CSS (`h3csp-style`), strictly 2 `<video>` slots (`width`/`height` attributes set per Modern Web Guidance, `playsInline = true`, `controls = false`), gated standby preload, rAF playback + gap timer driver, `<audio>` soundtrack sync (muting `<video>` when `replacesClipAudio`), unified scrubber with clip-boundary tick marks, play/pause, time readout, clip counter, mute, fullscreen, `playRegion`, `updatePlaylist`, and `release()`.

- [ ] **Step 4: Run tests to verify all pass**

Run:
```powershell
node --test tests/web/sequence_player.test.mjs
$env:COMFY_ROOT="C:/Users/ricar/ComfyUI/ComfyUI_windows_portable/ComfyUI"
C:/Users/ricar/ComfyUI/ComfyUI_windows_portable/python_embeded/python.exe -m unittest tests/python/test_on_demand_video_core.py -v
```
Expected: PASS (0 failures).

- [ ] **Step 5: Commit**

```powershell
git add h3_continuity/timeline_node.py web/h3c_sequence_player.mjs tests/web/sequence_player.test.mjs tests/python/test_on_demand_video_core.py
git commit -m "feat(player): add instant dual-video SequencePlayer and status soundtrack_files"
```

---

### Task 5: Studio Sequential Full Video Integration & Explicit Export UX

**Files:**
- Modify: `web/h3c_studio.mjs:2115-2180,3433-3695,3778-4276`
- Modify: `web/h3c_timeline_editor.mjs:1353-1382`
- Modify: `web/h3c_partial_video.mjs:64-130`
- Test: `tests/web/on_demand_video_ui.test.mjs`

**Interfaces:**
- Consumes: Task 4's `buildSequencePlaylist()` and `SequencePlayer` from `web/h3c_sequence_player.mjs`.
- Produces:
  - `Studio.openFullView()` plays current assembled MP4 if ready, else mounts `SequencePlayer` immediately with ZERO `buildVideo()` calls (falling back to `buildVideo('draft')` only when `playlist.segments.length === 0 && exportState?.can_build && !attached`).
  - `Studio.requestExportMaster()` invokes `buildVideo('master')` on complete timelines (`mode === 'full'`) and `buildVideo('draft')` on incomplete timelines (`mode === 'so_far'` or `'partial'`), with button label `Export master` vs `Export video`.
  - `Studio.activePlayer()` unifies single `<video>` and `SequencePlayer` for `togglePlayback()`, `stepFrames()`, `shuttle()`, `seekTimeline()`, `timelineFrameOf()`, `playRegion()`, `playActiveRangeLoop()`, `syncVideoLoop()`, `syncTransport()`, `setScreen()`, and `letGo()`.
  - `TimelineEditor.joinPreviewRegion(index)` returns a join preview region whenever adjacent clips around the seam have rendered videos (even before any server export exists).

- [ ] **Step 1: Write/update failing tests in `tests/web/on_demand_video_ui.test.mjs`**

Update and add tests verifying:
- Clicking `openFullView()` when clips are rendered and no MP4 exists on disk mounts `SequencePlayer` immediately with `buildCalls.length === 0`, displays `Instant preview · 2 clips` badge, and shows `Export master` button.
- Clicking `openFullView()` on an incomplete timeline (Clip 1 done, Clip 2 pending) mounts `SequencePlayer` with `Video so far · 1/2` button label, `buildCalls.length === 0`, and shows `Export video` button that invokes `buildVideo('draft')`.
- Clicking `Export master` on a full timeline invokes `buildVideo('master')`; once `status.full_video` + `ready: true` arrives, `fullView` switches cleanly to the single `<video>` MP4 and `Export master` hides.
- Calling `playRegion({start, end, view: 'full'})` when no MP4 exists plays the region directly via `SequencePlayer` with `buildCalls.length === 0`.
- Calling `letGo()` while `SequencePlayer` is mounted calls `sequencePlayer.release()` and clears `src` on all media elements. *(Review Focus #3)*
- `togglePlayback()`, `stepFrames()`, `seekTimeline()`, and `syncTransport()` work seamlessly while `SequencePlayer` is active.

- [ ] **Step 2: Run tests to verify they fail**

Run: `node --test tests/web/on_demand_video_ui.test.mjs tests/web/partial_video.test.mjs`
Expected: FAIL on the new instant sequential preview & `Export video` assertions.

- [ ] **Step 3: Integrate `SequencePlayer` into `web/h3c_studio.mjs`, `web/h3c_timeline_editor.mjs`, and `web/h3c_partial_video.mjs`**

- In `web/h3c_partial_video.mjs`:
  - Add helper `instantPreviewBadge(playlist)` returning `Instant preview · N clip(s)` (with `· overlap cuts approximated` when `playlist.hasOverlapApprox`, `· bridge pending` when `playlist.hasPendingBridge`) for `'full'` and `Video so far · clips 1–K of N · instant preview` for `'so_far'`.
- In `web/h3c_studio.mjs`:
  - Import `{ buildSequencePlaylist, SequencePlayer }` from `./h3c_sequence_player.mjs`.
  - Add `this.sequencePlayer = null` and `activePlayer()` helper returning `{ kind: 'sequence', player: this.sequencePlayer }` when `this.sequencePlayer?.root?.isConnected` (inside `this.screen`), else `{ kind: 'video', video: this.activeVideo() }` if present, else `null`.
  - Add `currentSequencePlaylist()` helper building playlist from `editor.state`, `editor.status`, and `file => this.host.viewUrl(file)`.
  - Update `openFullView()`: if `fullUrl && exportState?.ready !== false`, `this.setView('full')`; else if `playlist.segments.length > 0`, set `this.pendingFullPlay = true; this.setView('full')` (ZERO `buildVideo()`!); else if `exportState?.can_build && !attached`, fall back to `this.host.buildVideo?.('draft')`.
  - Update `requestExportMaster()`: if `exportState?.mode === 'full'`, call `this.host.buildVideo?.('master')`; else if `exportState?.can_build`, call `this.host.buildVideo?.('draft')`.
  - Update `refreshPlayer()`:
    - Enable `fullButton` when `fullUrl || playlist.segments.length > 0 || (exportState?.can_build && !attached)`.
    - Show `exportMasterButton` when `!attached && exportState?.can_build && (exportState.mode === 'full' ? !exportState.master_ready : !exportState.ready)`, labeled `Export master` / `Exporting master…` for full and `Export video` / `Exporting video…` for `so_far`/`partial`.
    - When `view === 'full'`: if `fullUrl && exportState?.ready !== false`, show single `<video>`; else if `playlist.segments.length > 0`, mount or `updatePlaylist()` on `SequencePlayer` (auto-playing if `this.pendingFullPlay` or running `this.pendingRegion`).
  - Update `playRegion({start, end, view, loop})`: for `view === 'full'`, if no current MP4 exists and `playlist.segments.length > 0`, mount/reuse `SequencePlayer` and call `player.playRegion({start, end, loop})` directly.
  - Update `setScreen()`: call `this.sequencePlayer?.release()` and `this.sequencePlayer = null` whenever replacing screen content (unless keeping the same `SequencePlayer` root), guaranteeing `letGo()` releases all `<video>` and `<audio>` handles on Windows.
  - Route `togglePlayback()`, `stepFrames()`, `shuttle()`, `seekTimeline()`, `timelineFrameOf()`, `playActiveRangeLoop()`, `syncVideoLoop()`, and `syncTransport()` cleanly through `activePlayer()`.
- In `web/h3c_timeline_editor.mjs`:
  - In `joinPreviewRegion(index)`: also treat a seam as previewable when `this.statusOf(box)?.video` (or `stack`) AND the previous clip's status video exist, using `videoClock` fallback (`seamFrame / FPS`), so Play join works immediately via `SequencePlayer`.

- [ ] **Step 4: Run full player/UI test files to verify all pass**

Run: `node --test tests/web/on_demand_video_ui.test.mjs tests/web/sequence_player.test.mjs tests/web/partial_video.test.mjs`
Expected: PASS (0 failures).

- [ ] **Step 5: Commit**

```powershell
git add web/h3c_studio.mjs web/h3c_timeline_editor.mjs web/h3c_partial_video.mjs tests/web/on_demand_video_ui.test.mjs
git commit -m "feat(studio): play Full video and Play join instantaneously via SequencePlayer"
```

---

### Task 6: QueueFeed Reliability & Backend Export Hardening

**Files:**
- Modify: `web/h3c_timeline.js:2775-2795`
- Modify: `web/h3c_queue_feed.mjs:1-160`
- Modify: `web/h3c_render_watch.mjs:70-92`
- Modify: `web/h3c_studio.mjs` (highlight `progressEl` with `.h3cx-progress-warn` when `feedNote` active)
- Modify: `h3_continuity/store.py:76-83`
- Modify: `h3_continuity/timeline_node.py:2335-2398`
- Modify: `h3_continuity/media.py:130-158`
- Modify: `h3_continuity/track_output.py` (pass bounded threads for background export)
- Test: `tests/web/queue_feed.test.mjs`, `tests/python/test_on_demand_video_core.py`

**Interfaces:**
- Produces in `web/h3c_queue_feed.mjs`:
  - `QueueFeed` constructor accepts optional `goneConfirmMs = 2500`, `retryDelays = [1500, 3000]` (injectable for deterministic unit tests).
  - `reconcile()` is single-flight (`reconciling` / `reconcileAgain`) and requires **2 consecutive `'gone'` strikes** before stopping with `{reason: 'cleared'}`.
  - `top()` retries transient `post()` errors (non-4xx) when `this.posted > 0` across `retryDelays` before stopping with `{reason: 'post', ...}`.
- Produces in `web/h3c_render_watch.mjs`:
  - `progressText(watch, box, titleOf, feed)` appends ` · ${feed.note}` even when `watch.running === true`.
- Produces in `h3_continuity/store.py` & `h3_continuity/media.py`:
  - `store._dump_manifest(folder, manifest)` writes via `tempfile.mkstemp(dir=folder, prefix=".manifest_", suffix=".tmp")` + fsync + Windows `os.replace` retry loop (up to 6 attempts).
  - `media._export_encoder_threads() -> int` returning `min(4, max(1, (os.cpu_count() or 4) // 2))`; `_add_video_stream(..., threads: int | None = None)` passes `threads` option when set (and `pools` for x265).
  - `timeline_node.request_video_build()` performs `stacks.substitute(..., make=False)` inside `sequence_lock(folder)` for eligibility/plan validation, and defers `make=True` to the background worker thread outside `sequence_lock(folder)`.

- [ ] **Step 1: Write failing tests in `tests/web/queue_feed.test.mjs` and `tests/python/test_on_demand_video_core.py`**

In `tests/web/queue_feed.test.mjs`:
- `reconcile` does not stop on a single `'gone'` lookup if the follow-up confirmation returns `'queued'` or `'success'`; stops with `reason: 'cleared'` ONLY after 2 consecutive `'gone'` confirmations. *(Review Focus #4)*
- Overlapping `reconcile()` calls run single-flight (never invoking parallel `lookup` loops).
- Transient `post()` error during top-up (`posted > 0`) retries and succeeds without stopping the feed; non-transient 4xx error (`Object.assign(new Error('bad'), {status: 400})`) stops immediately; initial `start()` error still rejects immediately.
- `progressText({running: true, remaining: 2, step: 5, total: 20}, 1, () => '', {held: 0, note: "Render stopped: ComfyUI's queue was cleared. 4 runs left; press Render to carry on."})` includes the `feed.note` text while `watch.running === true`. *(Review Focus #4)*
- Test `runState` helper (extracted or exported from `h3c_queue_feed.mjs` as `lookupRunState(id, fetchFn)` and called by `h3c_timeline.js` so Node can test it directly!): verifies `/queue` is fetched BEFORE `/history`, throws on non-2xx (`!ok`) instead of returning `'gone'`, and returns `'queued'` without fetching `/history` when present in `/queue`. *(Review Focus #4)*

In `tests/python/test_on_demand_video_core.py`:
- `test_dump_manifest_uses_unique_tmp_and_retries_windows_permission_error`: Monkeypatch `os.replace` to fail twice with `PermissionError` then succeed -> assert `store.write_manifest` succeeds, leaves zero `.tmp` files behind, and writes valid JSON.
- `test_export_encoder_threads_bounded`: Assert `1 <= media._export_encoder_threads() <= 4`.
- `test_request_video_build_does_not_call_stacks_make_under_sequence_lock`: With a clip edit/layer present, assert `stacks.substitute` is NOT called with `make=True` while `sequence_lock` is held synchronously inside `request_video_build`.

- [ ] **Step 2: Run tests to verify they fail**

Run:
```powershell
node --test tests/web/queue_feed.test.mjs
$env:COMFY_ROOT="C:/Users/ricar/ComfyUI/ComfyUI_windows_portable/ComfyUI"
C:/Users/ricar/ComfyUI/ComfyUI_windows_portable/python_embeded/python.exe -m unittest tests/python/test_on_demand_video_core.py -v
```
Expected: FAIL on all new queue-hardening and backend concurrency tests.

- [ ] **Step 3: Implement frontend `QueueFeed` + `lookupRunState` + `progressText` hardening and backend export concurrency fixes**

- In `web/h3c_queue_feed.mjs`:
  - Export `async function lookupRunState(id, fetchFn = globalThis.fetch)`:
    - Fetch `/queue`; if `!queueRes.ok` throw `new Error(\`Queue lookup HTTP ${queueRes.status}\`)`.
    - Check `queue_running` & `queue_pending`; return `'queued'` immediately if found.
    - Fetch `/history/${encodeURIComponent(id)}`; if `!histRes.ok` throw `new Error(\`History lookup HTTP ${histRes.status}\`)`.
    - Inspect `entry?.status?.status_str`: return `'error'` if `'error'`, `'success'` if `entry` exists, else `'gone'`.
  - Update `QueueFeed`: add single-flight `reconcile()`, `goneStrikes` Map + `goneConfirmMs = 2500` 2-strike check, `retryDelays = [1500, 3000]` transient top-up retry in `top()`, and timer cleanup in `close()`.
- In `web/h3c_timeline.js`:
  - Import `lookupRunState` from `./h3c_queue_feed.mjs` and have `runState(id)` delegate to `lookupRunState(id, (...a) => api.fetchApi(...a))`.
- In `web/h3c_render_watch.mjs`:
  - In `progressText()`: append `feed?.note ? \` · ${feed.note}\` : ''` when `watch.running` is true.
- In `web/h3c_studio.mjs`:
  - Toggle `.h3cx-progress-warn` on `this.progressEl` when `host.feedNote` is set (add subtle amber warning color CSS).
- In `h3_continuity/store.py`:
  - Rewrite `_dump_manifest(folder, manifest)` with `tempfile.mkstemp(dir=folder, prefix=".manifest_", suffix=".tmp")`, `flush()` + `os.fsync()`, retry loop on `PermissionError`/`OSError` (6 attempts, `0.015 * 2**attempt`), and cleanup in `finally`.
- In `h3_continuity/timeline_node.py`:
  - In `request_video_build()`: narrow `with continuity.sequence_lock(folder):` to ONLY loading/aligning `manifest` and checking `stacks.substitute(..., make=False)` eligibility/waiting. Release `sequence_lock(folder)` BEFORE invoking any `stacks.substitute(..., make=True)` or spawning the background export (`rebuild_full_video`, `partial_video.start_build`, `video_so_far`, `track_output.ensure`), so `sequence_lock(folder)` is NEVER held during CPU video compositing or encoding (each background worker acquires `sequence_lock(folder)` briefly only to commit the finished manifest).
- In `h3_continuity/media.py` & `h3_continuity/track_output.py`:
  - Add `_export_encoder_threads()` returning `min(4, max(1, (os.cpu_count() or 4) // 2))`.
  - Add optional `threads: int | None = None` to `_add_video_stream()` and pass `threads=_export_encoder_threads()` from `build_full_video()` and `track_output.py` background encodes.

- [ ] **Step 4: Run queue & backend concurrency tests to verify all pass**

Run:
```powershell
node --test tests/web/queue_feed.test.mjs
$env:COMFY_ROOT="C:/Users/ricar/ComfyUI/ComfyUI_windows_portable/ComfyUI"
C:/Users/ricar/ComfyUI/ComfyUI_windows_portable/python_embeded/python.exe -m unittest tests/python/test_on_demand_video_core.py -v
```
Expected: PASS (0 failures).

- [ ] **Step 5: Commit**

```powershell
git add web/h3c_queue_feed.mjs web/h3c_timeline.js web/h3c_render_watch.mjs web/h3c_studio.mjs h3_continuity/store.py h3_continuity/timeline_node.py h3_continuity/media.py h3_continuity/track_output.py tests/web/queue_feed.test.mjs tests/python/test_on_demand_video_core.py
git commit -m "fix(queue): harden QueueFeed reconciliation/retries, surface stop notices, and isolate export I/O"
```

---

### Task 7: Mobile "More" Page Alignment & Mobile Timeline Bridge Fixes

**Files:**
- Modify: `web/h3c_studio.mjs:135-165,410-445,915-930`
- Modify: `web/h3c_timeline_editor.mjs:4063-4075`
- Modify: `web/h3c_switch_section.mjs:15-35`
- Modify: `web/h3c_bridges.mjs:1-120` (CSS block)
- Test: `tests/web/studio_navigation.test.mjs`, `tests/web/bridges_line.test.mjs`

**Interfaces:**
- Produces:
  - `.h3cx-mobile-more`: `Story`, `Cast`, `References` decorated with `decorateIcon(..., 'story'|'cast'|'refs', label, {text: true})`; CSS reveals `.h3ci-sr` labels inside `.h3cx-mobile-more` and gives all 9 buttons identical full-width aligned rows (desktop resize returns `projectActions` to `this.head` unchanged).
  - Mobile CSS exempts `.h3ct-bridge-mark` and `.h3ct-marker` from `.h3cx-studio button` min-height/padding, adds 44×44 transparent `::after` touch hit targets, and tightens `.h3sw-body` and `.h3cb-*` mobile spacing/wrapping.
  - `TimelineEditor.openBridgeFor(index)` scrolls `this.bridgeDetails.root` into view.

- [ ] **Step 1: Write failing tests in `tests/web/studio_navigation.test.mjs` and `tests/web/bridges_line.test.mjs`**

In `tests/web/studio_navigation.test.mjs`:
- `test_mobile_more_page_buttons_have_icons_labels_and_round_trip_to_desktop`: Mount `Studio`, inspect `.h3cx-mobile-more` buttons (`Story`, `Cast`, `References`) -> assert every button has an `<svg>` icon + `.h3ci-caption` text; switch to mobile (`mobileMedia.matches = true; studio.renderMobile()`) -> assert `projectActions` is inside `.h3cx-mobile-more`, injected Studio CSS contains `.h3cx-mobile-more .h3ci-sr` reveal rule and `.h3cx-mobile-more .h3cx-project-actions .h3ct-button` alignment rule; switch back to desktop (`mobileMedia.matches = false; studio.renderMobile()`) -> assert `projectActions` returns to `studio.head` with original `.h3ci-sr` spans intact. *(Review Focus #5)*
- `test_mobile_css_exempts_bridge_mark_and_marker_with_touch_hit_targets`: Assert injected Studio CSS uses `.h3cx-studio button:not(.h3ct-bridge-mark):not(.h3ct-marker)` and includes `.h3ct-bridge-mark::after` and `.h3ct-marker::after` expanded hit-target rules. *(Review Focus #5)*

In `tests/web/bridges_line.test.mjs`:
- `test_openBridgeFor_scrolls_bridge_details_into_view`: Spy on `editor.bridgeDetails.root.scrollIntoView`, call `editor.openBridgeFor(1)` -> assert `bridgeDetails.open === true` and `scrollIntoView` was called with `{ block: 'start', behavior: 'smooth' }`. *(Review Focus #5)*

- [ ] **Step 2: Run tests to verify they fail**

Run: `node --test tests/web/studio_navigation.test.mjs tests/web/bridges_line.test.mjs`
Expected: FAIL on the new mobile More and Bridge assertions.

- [ ] **Step 3: Implement Mobile More and Mobile Bridge fixes**

- In `web/h3c_studio.mjs`:
  - Decorate the 3 buttons in `this.mobileMore` (`story`, `cast`, `refs`) with `decorateIcon(btn, iconName, label, {text: true})`.
  - Add `.h3cx-mobile-more` CSS rules revealing `.h3ci-sr`, unifying button dimensions/padding/borders/gaps/icon box (`18px`), and adding a clean divider above `.h3cx-project-actions`.
  - Update `@media ${MOBILE_QUERY}` blanket button rule to `.h3cx-studio button:not(.h3ct-bridge-mark):not(.h3ct-marker)` and add `@media ${MOBILE_QUERY}, (pointer: coarse)` rules keeping `.h3ct-bridge-mark` (14×14, padding 0) and `.h3ct-marker` (11×11, padding 0) crisp with `::after { content: ""; position: absolute; inset: -15px; }` (and `-16px` on `.h3ct-marker`).
- In `web/h3c_timeline_editor.mjs`:
  - In `openBridgeFor(index)`: schedule `this.bridgeDetails?.root?.scrollIntoView?.({ block: 'start', behavior: 'smooth' })` via `requestAnimationFrame` (falling back synchronously when `requestAnimationFrame` is unavailable in Node).
- In `web/h3c_switch_section.mjs`:
  - Add `@media (max-width:600px) { .h3sw-body { padding: 0 0 10px 12px; } }`.
- In `web/h3c_bridges.mjs`:
  - Add `@media (max-width:600px)` rules so `.h3cb-head`, `.h3cb-fields`, `.h3cb-actions`, `.h3cb-split-wrap`, and `.h3cb-cand-foot` wrap cleanly with `min-width: 0` and `.h3cb-cand-vid` stays `max-width: 100%; height: auto;`.

- [ ] **Step 4: Run tests to verify all pass**

Run: `node --test tests/web/studio_navigation.test.mjs tests/web/bridges_line.test.mjs`
Expected: PASS (0 failures).

- [ ] **Step 5: Commit**

```powershell
git add web/h3c_studio.mjs web/h3c_timeline_editor.mjs web/h3c_switch_section.mjs web/h3c_bridges.mjs tests/web/studio_navigation.test.mjs tests/web/bridges_line.test.mjs
git commit -m "fix(mobile): align More page icons/labels and fix Timeline bridge diamonds and layout"
```

---

### Task 8: Module Cache Busting, User Docs Sync & Full Verification Gate

**Files:**
- Modify: `web/*.mjs` & `web/h3c_timeline.js` (automated import query hashes via `node tools/module_versions.mjs --write`)
- Modify: `docs/TIMELINE-FULL-VIDEO.md` & `guide/output/full-video-and-projects.md` (document instant sequential preview, explicit Export master/Export video, and mandatory folder-first Library)

- [ ] **Step 1: Stamp web module versions**

Run:
```powershell
node tools/module_versions.mjs --write
node tools/module_versions.mjs --check
```
Expected: `module_versions.mjs --check` exits 0 with zero mismatches.

- [ ] **Step 2: Update user-facing docs (`docs/TIMELINE-FULL-VIDEO.md`, `guide/output/full-video-and-projects.md`)**

Update sections describing Full video preview (instant sequential playback in browser, explicit Export master / Export video for downloadable MP4) and Project Library (mandatory folders with `"General"` default, folder-first lazy expansion).

- [ ] **Step 3: Run the complete repository verification gate**

Run ALL required verification commands from `AGENTS.md`:
```powershell
node tools/module_versions.mjs --check
node tests/run.mjs
$env:COMFY_ROOT="C:/Users/ricar/ComfyUI/ComfyUI_windows_portable/ComfyUI"
C:/Users/ricar/ComfyUI/ComfyUI_windows_portable/python_embeded/python.exe -m unittest discover -s tests -t . -p test_mcp_coverage_guardrail.py -v
uv run --project mcp_adapter python -m unittest discover -s mcp_adapter/tests -t mcp_adapter -v
uv run --with-requirements requirements-docs.txt python -m mkdocs build --strict --site-dir .tmp/site
```
Expected: Every single suite and build exits 0 with zero failures or warnings.

- [ ] **Step 4: Commit docs & module version stamps**

```powershell
git add web/ docs/TIMELINE-FULL-VIDEO.md guide/output/full-video-and-projects.md
git commit -m "docs: update full video preview and folder-first library docs with stamped module versions"
```
