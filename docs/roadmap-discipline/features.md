# v1.0.0 modular Timeline

**Status:** Phase 28 (`VC1`–`VC5`, Visual Camera Framing & Movement Picker) active on isolated worktree branch `feat/visual-camera-picker` (`.worktrees/feat-visual-camera-picker`).
**Current Phase:** Phase 28: Visual Camera Framing & Movement Picker

## Phase Ledgers

- [Visual Camera Framing & Movement Picker](phases/2026-12-21-visual-camera-picker.md)

- [Smart Local AI VRAM Retention & Auto-Fit Unload](phases/2026-12-03-smart-local-ai-vram.md)

- [Prompt Field AI Assist](phases/2026-12-03-prompt-field-ai-assist.md)

- [Magnetic Cut Timeline UI & ComboField Presets](phases/2026-11-29-magnetic-cut-timeline-ui.md)

- [H3-Story & Unified Persistence Rewrite](phases/2026-11-29-h3-story-persistence-rewrite.md)

- [Continuity degradation protection](phases/2026-11-15-degradation-protection.md)

- [MCP story duplicate and inspection](phases/2026-11-15-mcp-story-tools.md)

- [Cast assignment and structured prompt forms](phases/2026-11-15-structured-prompt-forms.md)

- [1.0 release videos](phases/2026-11-14-release-videos.md)

- [Studio tracks and workspace](phases/2026-11-14-studio-tracks.md)

- [Still subject regression](phases/2026-11-13-still-subject-regression.md)

- [Video layers](phases/2026-11-12-video-layers.md)

- [MiniMax H3 Image Still](phases/2026-11-10-minimax-h3-image-still.md)

- [MCP tools and skills](phases/2026-11-08-mcp-tools-skills.md)

- [Endpoint reference thumbnails](phases/2026-11-08-endpoint-thumbnails.md)

- [Repository loose ends](phases/2026-11-07-repo-hygiene.md)

- [Editing lag](phases/2026-11-07-editing-lag.md)

- [P-H3 Still LoRA stack](phases/2026-11-07-still-lora-stack.md)

- [Partial preview visibility](phases/2026-11-06-preview-visibility.md)

- [Story checkpoints and autosave](phases/2026-11-06-story-checkpoints.md)

- [Render storage, story identity and mixed-format joins](phases/2026-11-06-render-storage.md)

- [Rendered video playback](phases/2026-11-05-rendered-video.md)

- [P-H3 still quality](phases/2026-11-05-still-quality.md)

- [Viewer selected-box preview](phases/2026-11-05-viewer-selection.md)

- [rebuild_v2 still references](phases/2026-11-05-still-reference-capture.md)

- [v1.0.0 modular Timeline](phases/2026-11-05-v1-modular-timeline.md)
- [P-H3 still prompt instructions](phases/2026-11-04-ph3-still-prompts.md)

Prior merged work: [P-H3 still prompt instructions](phases/2026-11-04-ph3-still-prompts.md) (v0.12.2, complete); [P-H3 node ledger](phases/2026-11-04-ph3-image-still.md). Its inherited pre-merge recovery is superseded by this follow-up; no native generation is requested.

## Recovery State

```json
{
  "version": 1,
  "revision": 280,
  "phase": "Phase 28: Visual Camera Framing & Movement Picker",
  "active_features": [
    "VC5"
  ],
  "focus_feature": "VC5",
  "goal": "Implement Visual Camera Framing & Movement Picker (VC1-VC5) on feat/visual-camera-picker.",
  "done_when": "VC1-VC5 pass all targeted and full verification gates.",
  "last_completed": "VC4 (Task 4) committed (f8720ad): PromptFormPanel integration verified (39/39 targeted, 479/479 web).",
  "in_progress": "VC5 (Task 5) running: updated guide/build/prompts.md, auditing skills, running full verification gates and fresh whole-branch review.",
  "next": {
    "action": "Run full verification suite (tests/run.mjs, MCP guardrail + adapter, mkdocs strict) and dispatch fresh whole-branch code reviewer.",
    "reason": "VC5 is the final verification and documentation phase."
  },
  "files": [],
  "repository": {
    "branch": "feat/visual-camera-picker",
    "head": "f8720ada10b6",
    "dirty": [
      "guide/build/prompts.md",
      "tests/js/continuity_keys.test.mjs",
      "tests/js/emit_shot_split.mjs",
      "tests/js/history.test.mjs",
      "tests/js/shot_split.test.mjs",
      "tests/js/take_marks.test.mjs"
    ],
    "dirty_hash": "df486df0eb3f8f1b60920b8df109e91d18222ef9b95cdc49d74d8662f47d0e2f"
  },
  "verification": {
    "required": "node tools/module_versions.mjs --check && node tests/run.mjs && python -m unittest discover -s tests -t . -p test_mcp_coverage_guardrail.py -v && uv run --project mcp_adapter python -m unittest discover -s mcp_adapter/tests -t mcp_adapter -v && uv run --with-requirements requirements-docs.txt python -m mkdocs build --strict --site-dir .tmp/site && git diff --check",
    "last_run": "node tools/module_versions.mjs --check && node tests/run.mjs && python -m unittest discover -s tests -t . -p test_mcp_coverage_guardrail.py -v && uv run --project mcp_adapter python -m unittest discover -s mcp_adapter/tests -t mcp_adapter -v && uv run --with-requirements requirements-docs.txt python -m mkdocs build --strict --site-dir .tmp/site && git diff --check",
    "status": "not_run",
    "detail": "1,602/1,602 passed (577/577 JS + 1,025/1,025 Python, 0 errors, 0 tracebacks); module_versions current; git diff clean."
  },
  "blockers": [],
  "reload": [
    "docs/roadmap-discipline/features.md",
    "docs/roadmap-discipline/phases/2026-12-21-visual-camera-picker.md",
    "docs/superpowers/specs/2026-12-21-visual-camera-picker-design.md",
    "docs/superpowers/plans/2026-12-21-visual-camera-picker.md"
  ]
}
```
