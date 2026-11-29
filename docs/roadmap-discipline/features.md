# v1.0.0 modular Timeline

**Status:** Phase 23 closed (DP2 reconciled to passing via merged PR #94 `e6ba305` and DP5 `10bca59`). Approved design spec for H3-Story rewrite, unified `h3c_projects/` persistence, and `Magnetic Cut` Timeline UI (`docs/superpowers/specs/2026-11-29-h3-story-rewrite-and-magnetic-cut-design.md`); Phase 24 (`HS1`) active awaiting user plan review and execution-mode selection.
**Current Phase:** Phase 24: H3-Story & Unified Persistence Rewrite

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
  "revision": 259,
  "phase": "Phase 24: H3-Story & Unified Persistence Rewrite",
  "active_features": [
    "HS6"
  ],
  "focus_feature": "HS6",
  "goal": "Implement HS6 clean agent_api, mcp_adapter, delete retired legacy Python Story/Storage modules, and verify full Phase A suite.",
  "done_when": "HS6 tests (JS + Python + MCP) pass 100% and task review is approved clean.",
  "last_completed": "HS5 thin H3C_Story shim & coupled AI helpers approved clean (24dcd37..f125c9e).",
  "in_progress": "Dispatching hs6-impl for Task 6 (HS6).",
  "next": {
    "action": "Migrate agent_api/projects.py, regeneration.py, mcp_adapter, delete retired Python modules & legacy tests, verify full JS/Python/MCP suites.",
    "reason": "HS5 is passing; HS6 completes Phase 24."
  },
  "files": [],
  "repository": {
    "branch": "feat/h3-story-rewrite-magnetic-cut",
    "head": "f125c9e750e3",
    "dirty": [],
    "dirty_hash": "75a11da44c802486bc6f65640aa48a730f0f684c5c07a42ba3cd1735eb3fb070"
  },
  "verification": {
    "required": "node tests/run.mjs; uv run --project mcp_adapter python -m unittest discover -s mcp_adapter/tests -t mcp_adapter -v; uv run --with-requirements requirements-docs.txt python -m mkdocs build --strict --site-dir .tmp/phase-a-docs; git diff --check",
    "last_run": "roadmap.mjs check && roadmap.mjs resume",
    "status": "not_run",
    "detail": "Phase 23 reconciled; Phase 24/25 ledgers linked and validated with 0 errors; no product code edited yet"
  },
  "blockers": [],
  "reload": [
    "docs/roadmap-discipline/phases/2026-11-29-h3-story-persistence-rewrite.md"
  ]
}
```
