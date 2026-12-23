### Phase 34: Fast Folder-First Library, Instant Sequential Full Video, Queue Hardening & Mobile Fixes

- [x] **LF1** (State: `passing` | Verification: `python -m unittest tests/python/test_studio_db.py -v`)
  - *Behavior:* Mandatory `"General"` folder migration, `checkpoint_name` column, non-empty folder enforcement, protected `"General"`, `move_to` on folder delete, and targeted in-tx FTS folder updates.
  - *Evidence:* Commit `0af3b38`; `test_studio_db.py` 16/16 OK, `test_project_store.py` 26/26 OK, `test_mcp_coverage_guardrail.py` 5/5 OK; Task 1 review Spec ✅ + Quality Approved.

- [x] **LF2** (State: `passing` | Verification: `python -m unittest tests/python/test_library_service.py tests/test_mcp_coverage_guardrail.py -v && uv run --project mcp_adapter python -m unittest discover -s mcp_adapter/tests -t mcp_adapter -v`)
  - *Behavior:* Scalar-only SQLite library listing, mtime `_RENDERED_CACHE`, `include_projects=0|1`, `O(1)` `_get_item()`, route updates, and MCP tool/doc/skill parity.
  - *Evidence:* Commit `e193b29`; `test_library_service.py` 13/13 OK, `test_mcp_coverage_guardrail.py` 5/5 OK, `mcp_adapter/tests` 115/115 OK, `mkdocs build --strict` OK; Task 2 review Spec ✅ + Quality Approved.

- [x] **LF3** (State: `passing` | Verification: `node --test tests/web/library_manager.test.mjs`)
  - *Behavior:* Folder-first `<details>` lazy accordion Library UI, single-folder expansion, destination folder picker on folder delete, mandatory folder picker on New Project preserving blank drafts.
  - *Evidence:* Commits `5f0b833`, `096bbd0`; 27/27 `library_manager` + `project_store`, 804/804 JS tests OK; Fix Round 1 re-review confirmed all 4 findings addressed with zero breakage.

- [x] **FV1** (State: `passing` | Verification: `node --test tests/web/sequence_player.test.mjs && python -m unittest tests/python/test_on_demand_video_core.py -v`)
  - *Behavior:* `status.soundtrack_files` additive status field, pure `buildSequencePlaylist()`, and dual-`<video>` `SequencePlayer` (`<=2` videos, gap timer, soundtrack replacement, live append, `release()`).
  - *Evidence:* Commits `8f3ec72`, `69d81d9`; 18/18 Node (`sequence_player.test.mjs` + `web_syntax.test.mjs`), 10/10 `test_on_demand_video_core.py`, 8/8 `test_on_demand_status_and_route.py` OK; Fix Round 1 re-review confirmed all 4 findings resolved.

- [x] **FV2** (State: `passing` | Verification: `node --test tests/web/on_demand_video_ui.test.mjs tests/web/partial_video.test.mjs`)
  - *Behavior:* Instant sequential Full Video / Video so far / Play join in `Studio`, unified `activePlayer()` transport, and explicit `Export master` / `Export video`.
  - *Evidence:* Commits `e700d73`, `04667e2`; 45/45 targeted + 540/540 `tests/web/*.test.mjs` OK; Fix Round 1 re-review confirmed all 3 findings addressed cleanly.

- [x] **QH1** (State: `passing` | Verification: `node --test tests/web/queue_feed.test.mjs && python -m unittest tests/python/test_on_demand_video_core.py -v`)
  - *Behavior:* Sequential `/queue`→`/history` `lookupRunState()`, single-flight `reconcile()`, 2-strike `'gone'`, transient `post()` retry, always-visible `feedNote`, `stacks.substitute` off `sequence_lock`, atomic `store._dump_manifest()` retry, bounded encoder threads.
  - *Evidence:* Commit `9b9e9b9`; 63/63 JS + 73/73 Python + 5/5 MCP guardrail OK; Task 6 review Spec ✅ + Quality Approved.

- [x] **MB1** (State: `passing` | Verification: `node --test tests/web/studio_navigation.test.mjs tests/web/bridges_line.test.mjs`)
  - *Behavior:* Mobile "More" page aligned icons/labels with desktop round-trip; Mobile Timeline bridge diamond/marker exemption + 44×44 `::after` touch targets + scrollIntoView + narrow-screen Bridge spacing.
  - *Evidence:* Commit `04d38fc`; 20/20 targeted + 550/550 `tests/web/*.test.mjs` OK; Task 7 review Spec ✅ + Quality Approved.

- [x] **VG1** (State: `passing` | Verification: `node tools/module_versions.mjs --check && node tests/run.mjs && python -m unittest discover -s tests -t . -p test_mcp_coverage_guardrail.py -v && uv run --project mcp_adapter python -m unittest discover -s mcp_adapter/tests -t mcp_adapter -v && uv run --with-requirements requirements-docs.txt python -m mkdocs build --strict --site-dir .tmp/site`)
  - *Behavior:* Module version stamping, user docs sync (`docs/TIMELINE-FULL-VIDEO.md`, `guide/output/full-video-and-projects.md`), whole-branch final review, and full verification gate.
  - *Evidence:* Commits `93bc36f`, `2ae027b`; whole-branch review + final fix wave re-review clean (7/7 findings addressed, 0 breakage); `module_versions --check` PASS, JS 851/851 PASS, host Python 1366/1372 PASS (6 pre-existing `PromptExecutor.success` errors in `test_ph3_image_lazy.py:112` matching baseline `79bbcd1`), MCP guardrail 5/5 PASS, `mcp_adapter` 115/115 PASS, `mkdocs build --strict` PASS.
