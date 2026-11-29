# v1.0.0 modular Timeline

**Status:** Phase 23 closed (DP2 reconciled to passing via merged PR #94 `e6ba305` and DP5 `10bca59`). Approved design spec for H3-Story rewrite, unified `h3c_projects/` persistence, and `Magnetic Cut` Timeline UI (`docs/superpowers/specs/2026-11-29-h3-story-rewrite-and-magnetic-cut-design.md`); Phase 24 (`HS1`) active awaiting user plan review and execution-mode selection.
**Current Phase:** Phase 25: Magnetic Cut Timeline UI & ComboField Presets

## Phase Ledgers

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
  "revision": 263,
  "phase": "Phase 25: Magnetic Cut Timeline UI & ComboField Presets",
  "active_features": [
    "MU4"
  ],
  "focus_feature": "MU4",
  "goal": "Implement MU4 offline Playwright desktop+mobile smoke, update browser tests/docs/skills, and run full verification gate.",
  "done_when": "Playwright smoke, module_versions, JS+Python+MCP suites, mkdocs --strict, and task review all pass.",
  "last_completed": "MU3 magnetic timeline, zero-width seam pills, CapCut shortcuts & mobile 5-tab nav approved clean (22b80de..eef9834).",
  "in_progress": "Dispatching mu4-impl for Phase 25 Task 4 (MU4).",
  "next": {
    "action": "Add magnetic_cut_smoke.py, update browser tests/docs/skills, verify Playwright + JS + Python + MCP + mkdocs --strict.",
    "reason": "MU3 is passing; MU4 is the final task of Phase 25."
  },
  "files": [],
  "repository": {
    "branch": "feat/h3-story-rewrite-magnetic-cut",
    "head": "eef983447b79",
    "dirty": [],
    "dirty_hash": "75a11da44c802486bc6f65640aa48a730f0f684c5c07a42ba3cd1735eb3fb070"
  },
  "verification": {
    "required": "node tools/module_versions.mjs --write; node tests/run.mjs; uv run --with playwright python tests/browser/prompt_forms.py; uv run --with playwright python tests/browser/magnetic_cut_smoke.py; uv run --with-requirements requirements-docs.txt python -m mkdocs build --strict --site-dir .tmp/phase-b-docs; git diff --check",
    "last_run": "roadmap.mjs check && roadmap.mjs resume",
    "status": "not_run",
    "detail": "Phase 23 reconciled; Phase 24/25 ledgers linked and validated with 0 errors; no product code edited yet"
  },
  "blockers": [],
  "reload": [
    "docs/roadmap-discipline/features.md",
    "docs/roadmap-discipline/phases/2026-11-29-magnetic-cut-timeline-ui.md"
  ]
}
```
