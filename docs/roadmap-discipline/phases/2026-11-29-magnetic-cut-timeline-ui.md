### Phase 25: Magnetic Cut Timeline UI & ComboField Presets

Approved spec: `docs/superpowers/specs/2026-11-29-h3-story-rewrite-and-magnetic-cut-design.md` (Section 6).
Implementation plan: `docs/superpowers/plans/2026-11-29-phase-b-magnetic-cut-timeline-ui.md`.

Note: Feature IDs use `MU1`..`MU4` (avoiding collision with existing `MC1`..`MC6` in `2026-11-15-mcp-story-tools.md`). Starts after Phase 24 (`HS1`–`HS6`) passes.

- [x] **MU1** (State: `passing` | Verification: `node --test tests/web/combo_field.test.mjs tests/js/presets.test.mjs`)
  - *Behavior:* Build the reusable vanilla-DOM `ComboField` combobox (~90 LOC, zero deps, full keyboard nav, searchable plain-English labels + 3–6 word visual explanations, always allowing custom typing) and curated 10-field preset catalog + 4 advanced-cue preset bindings (`Effect`, `Camera speed`, `Camera amplitude`, `Retention scope`).
  - *Evidence:* Commits `4bae8a8`, `fda9306`; `combo_field.test.mjs` + `presets.test.mjs` + `module_versions.mjs` + full JS/Web (448/448) passing; fresh task review + scoped re-review approved clean.
- [x] **MU2** (State: `passing` | Verification: `node --test tests/js/*.test.mjs tests/web/*.test.mjs`)
  - *Behavior:* Implement the `Magnetic Cut` Studio shell: clean header + single `Download` + `Saved · Checkpoints` popover, conditional Activity/Read-only strips, collapsed 56px Left Icon Rail (`Media` w/ reference descriptions, `Story` w/ `idea_images` & AI source toggle, `Cast`, `Audio`, `Text`, `Stills`), dominant Stage, flat 4-tab Right Inspector (`Write`, `Guides`, `Takes`, `Continuity`) with 2-tier passive disclosure (`▸ Structured cues & dialogue` → `▸ Advanced MiniMax-H3 cues` in 5 groups preserving all 37 `SHOT_FIELDS` plus 5 structured sections and `prompt_fields.py` fidelity), and `Project Settings` sheet.
  - *Evidence:* Commits `8d104b3`, `e5ab881`, `1d16733`; `magnetic_shell.test.mjs`, `prompt_form.test.mjs`, `combo_field.test.mjs`, `studio_tabs.test.mjs`, `switch_sections.test.mjs`, `viewer_selection.test.mjs` + full `node tests/run.mjs` (442 JS + 749 Py) passing; fresh task review + 2 scoped re-reviews approved clean.
- [x] **MU3** (State: `passing` | Verification: `node --test tests/js/*.test.mjs tests/web/*.test.mjs`)
  - *Behavior:* Implement the magnetic bottom Timeline with zero-width overlaid Seam pills (frame-exact against ruler, audio waveforms, beat ticks, and Whisper timed-text cues), 4px clip-top guide markers, CapCut keyboard shortcuts (`Space`, `J/K/L`, `←/→`, `S`, `Delete`), inline `Story changed` / `+ Next clip` incremental authoring loop, and mobile (`<=600px`) 5-tab preservation.
  - *Evidence:* Commits `22b80de`, `eef9834`; `magnetic_timeline.test.mjs`, `magnetic_mobile.test.mjs`, `module_versions.test.mjs` + full `node tests/run.mjs` (448 JS + 749 Py) passing; fresh task review + scoped re-review approved clean.
- [x] **MU4** (State: `passing` | Verification: `node tools/module_versions.mjs --write; node tests/run.mjs; uv run --with playwright python tests/browser/prompt_forms.py; uv run --with playwright python tests/browser/magnetic_cut_smoke.py; uv run --with-requirements requirements-docs.txt python -m mkdocs build --strict --site-dir .tmp/phase-b-docs; git diff --check`)
  - *Behavior:* Verify desktop and mobile (`<=600px`) browser smoke coverage, WCAG contrast (`--ink-dim #8C8C9E`), content-hash module versioning, strict MkDocs build, and complete JS + Python + MCP regression suites.
  - *Evidence:* Commit `7a4e0be`; all 6 gates passing (`module_versions.mjs` 0 drift, JS 448 + Py 749, MCP 91, Playwright `magnetic_cut_smoke.py` 4 viewports + 4 legacy browser suites, `mkdocs build --strict` 0 errors, `git diff --check` clean); fresh task review approved clean.
