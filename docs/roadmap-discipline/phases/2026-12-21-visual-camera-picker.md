### Phase 28: Visual Camera Framing & Movement Picker

Approved spec: `docs/superpowers/specs/2026-12-21-visual-camera-picker-design.md`.
Implementation plan: `docs/superpowers/plans/2026-12-21-visual-camera-picker.md`.
Branch/Worktree: `feat/visual-camera-picker` (`.worktrees/feat-visual-camera-picker`).

- [ ] **VC1** (State: `active` | Verification: `node tools/module_versions.mjs --check && node --test tests/js/camera_catalog.test.mjs tests/js/prompt_fields.test.mjs && python -m unittest tests/python/test_camera_catalog.py -v`)
  - *Behavior:* Copy 55 framing `.webp` assets from `shows` and 24 audited/optimized movement `.gif` assets into `web/assets/`, create single-source `web/h3c_camera_catalog.mjs` and stdlib `h3_continuity/camera_catalog.py`, and derive `web/h3c_prompt_fields.mjs` suggestions from the catalog with 0 `lint_screen_fx` triggers and exact JS↔Python parity.
  - *Evidence:* None
- [ ] **VC2** (State: `not_started` | Verification: `node tools/module_versions.mjs --check && node --test tests/js/*.test.mjs && python -m unittest tests/python/test_field_assist.py tests/python/test_prompt_fx_continuity.py tests/python/test_camera_catalog.py tests/python/test_story_writer.py -v`)
  - *Behavior:* Sync `h3_continuity/field_assist.py`, `h3_continuity/story_writer.py`, and lockstep `FRAMING_OPEN_TIERS` (`h3_prompt_validate.py` + `web/h3c_timeline_model.mjs`) with the shared camera catalog.
  - *Evidence:* None
- [ ] **VC3** (State: `not_started` | Verification: `node tools/module_versions.mjs --check && node --test tests/web/camera_picker.test.mjs`)
  - *Behavior:* Implement zero-dependency vanilla-DOM `web/h3c_camera_picker.mjs` (`CameraPickerModal`, `computeCameraCuePatch`, `summarizeShotCamera`) with 55 framing cards, 24 animated GIF movement cards, search, category pills, direction chips, rig-position overlap checkbox, collapsible cue preview, Static direction clearing, and GIF `onerror` fallback.
  - *Evidence:* None
- [ ] **VC4** (State: `not_started` | Verification: `node tools/module_versions.mjs --check && node --test tests/web/camera_picker.test.mjs tests/web/prompt_form.test.mjs`)
  - *Behavior:* Integrate `CameraPickerModal` into `web/h3c_prompt_form.mjs` (Shot-card camera summary bar + `Advanced → Camera` triggers) with single-undo atomic `applyBlockFields`, `pinAdvanced`, and read-only/draft/stale-source guards.
  - *Evidence:* None
- [ ] **VC5** (State: `not_started` | Verification: `node tools/module_versions.mjs --check && node tests/run.mjs && python -m unittest discover -s tests -t . -p test_mcp_coverage_guardrail.py -v && uv run --project mcp_adapter python -m unittest discover -s mcp_adapter/tests -t mcp_adapter -v && uv run --with-requirements requirements-docs.txt python -m mkdocs build --strict --site-dir .tmp/site && git diff --check`)
  - *Behavior:* Update `guide/build/prompts.md`, verify skills/MCP parity, run fresh whole-branch code review and fix pass, and pass all repository verification gates cleanly.
  - *Evidence:* None
