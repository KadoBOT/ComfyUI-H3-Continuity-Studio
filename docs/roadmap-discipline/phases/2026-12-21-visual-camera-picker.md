### Phase 28: Visual Camera Framing & Movement Picker

Approved spec: `docs/superpowers/specs/2026-12-21-visual-camera-picker-design.md`.
Implementation plan: `docs/superpowers/plans/2026-12-21-visual-camera-picker.md`.
Branch/Worktree: `feat/visual-camera-picker` (`.worktrees/feat-visual-camera-picker`).

- [x] **VC1** (State: `passing` | Verification: `node tools/module_versions.mjs --check && node --test tests/js/camera_catalog.test.mjs tests/js/prompt_fields.test.mjs && python -m unittest discover -s tests/python -t . -p test_camera_catalog.py -v`)
  - *Behavior:* Copy 55 framing `.webp` assets from `shows` and 24 audited/optimized movement `.gif` assets into `web/assets/`, create single-source `web/h3c_camera_catalog.mjs` and stdlib `h3_continuity/camera_catalog.py`, and derive `web/h3c_prompt_fields.mjs` suggestions from the catalog with 0 `lint_screen_fx` triggers and exact JS↔Python parity.
  - *Evidence:* 16/16 JS tests + 3/3 Python tests passing (55 `.webp` + 24 `.gif` on disk, 0 `lint_screen_fx` warnings, exact JS↔Python parity, `module_versions` clean).
- [x] **VC2** (State: `passing` | Verification: `node tools/module_versions.mjs --check && node --test tests/js/*.test.mjs && python -m unittest discover -s tests/python -t . -p test_field_assist.py -v && python -m unittest discover -s tests/python -t . -p test_prompt_fx_continuity.py -v`)
  - *Behavior:* Sync `h3_continuity/field_assist.py`, `h3_continuity/story_writer.py`, and lockstep `FRAMING_OPEN_TIERS` (`h3_prompt_validate.py` + `web/h3c_timeline_model.mjs`) with the shared camera catalog.
  - *Evidence:* 272/272 JS tests + 4/4 `test_camera_catalog` + 9/9 `test_prompt_fx_continuity` + 22/22 `test_field_assist` + 14/14 `test_story_writer` passing; `module_versions` clean.
- [x] **VC3** (State: `passing` | Verification: `node tools/module_versions.mjs --check && node --test tests/web/camera_picker.test.mjs`)
  - *Behavior:* Implement zero-dependency vanilla-DOM `web/h3c_camera_picker.mjs` (`CameraPickerModal`, `computeCameraCuePatch`, `summarizeShotCamera`) with 55 framing cards, 24 animated GIF movement cards, search, category pills, direction chips, rig-position overlap checkbox, collapsible cue preview, Static direction clearing, and GIF `onerror` fallback.
  - *Evidence:* 7/7 tests in `tests/web/camera_picker.test.mjs` passing (`module_versions` clean).
- [x] **VC4** (State: `passing` | Verification: `node tools/module_versions.mjs --check && node --test tests/web/camera_picker.test.mjs tests/web/prompt_form.test.mjs`)
  - *Behavior:* Integrate `CameraPickerModal` into `web/h3c_prompt_form.mjs` (Shot-card camera summary bar + `Advanced → Camera` triggers) with single-undo atomic `applyBlockFields`, `pinAdvanced`, and read-only/draft/stale-source guards.
  - *Evidence:* 39/39 targeted web tests (479/479 full `tests/web/*.test.mjs`) passing; `module_versions` clean.
- [x] **VC5** (State: `passing` | Verification: `node tools/module_versions.mjs --check && node --test tests/js/*.test.mjs tests/web/*.test.mjs && python -m unittest discover -s tests -t . -p test_mcp_coverage_guardrail.py -v && uv run --project mcp_adapter python -m unittest discover -s mcp_adapter/tests -t mcp_adapter -v && uv run --with-requirements requirements-docs.txt python -m mkdocs build --strict --site-dir .tmp/site && git diff --check f0599a6..HEAD`)
  - *Behavior:* Update `guide/build/prompts.md`, verify skills/MCP parity, run fresh whole-branch code review and fix pass, and pass all repository verification gates cleanly.
  - *Evidence:* `module_versions --check` clean; 756/756 JS/Web tests PASS; 71/71 targeted Python (`test_camera_catalog` 4/4, `test_field_assist` 22/22, `test_prompt_fx_continuity` 9/9, `test_story_writer` 14/14, `test_mcp_coverage_guardrail` 5/5, `test_perf_backend_io` 17/17) PASS; `node tests/run.mjs` 1,229/1,245 PASS with only 16 pre-existing upstream ComfyUI `PromptExecutor.success` errors identical to `main` (`f0599a6`); 92/92 MCP adapter tests PASS; strict MkDocs build PASS (0.81s); `git diff --check` exit 0; fresh whole-branch review completed and all 9 Critical/Important findings fixed RED→GREEN.
