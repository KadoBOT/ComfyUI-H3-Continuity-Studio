# v1.0.0 modular Timeline

**Status:** Phase 27 (`SV1`–`SV4`, Smart Local AI VRAM Retention & Auto-Fit Unload) complete and independently verified (1,602/1,602 tests passing) on isolated branch `feat/smart-local-vram`; awaiting user decision on PR into `feat/h3-story-rewrite-magnetic-cut` and `v2.0.0-rc.5` pre-release.
**Current Phase:** Phase 27: Smart Local AI VRAM Retention & Auto-Fit Unload

## Phase Ledgers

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
  "revision": 275,
  "phase": "Phase 27: Smart Local AI VRAM Retention & Auto-Fit Unload",
  "active_features": [],
  "focus_feature": "None",
  "goal": "Implement Phase 27 Smart Local AI VRAM Retention & Auto-Fit Unload (SV1-SV4) on feat/smart-local-vram.",
  "done_when": "SV1-SV4 pass all targeted and full regression tests (node tests/run.mjs), module_versions has 0 drift, git diff --check is clean, and whole-branch review passes.",
  "last_completed": "Phase 27 (SV1-SV4, Smart Local AI VRAM Retention & Auto-Fit Unload) implemented and independently verified on feat/smart-local-vram (3df17f5, 6ccf774, 222dc0f, 5df08b4).",
  "in_progress": "None — Phase 27 complete and clean.",
  "next": {
    "action": "Await user choice: open PR into feat/h3-story-rewrite-magnetic-cut and publish v2.0.0-rc.5 pre-release, or keep on feat/smart-local-vram.",
    "reason": "All Phase 27 features (SV1-SV4) passed 1,602/1,602 full-suite tests with 0 regressions."
  },
  "files": [],
  "repository": {
    "branch": "feat/smart-local-vram",
    "head": "5df08b488412",
    "dirty": [],
    "dirty_hash": "75a11da44c802486bc6f65640aa48a730f0f684c5c07a42ba3cd1735eb3fb070"
  },
  "verification": {
    "required": "node tools/module_versions.mjs --check; node tests/run.mjs; git diff --check",
    "last_run": "none (pre-implementation)",
    "status": "passed",
    "detail": "1,602/1,602 passed (577/577 JS + 1,025/1,025 Python, 0 errors, 0 tracebacks); module_versions current; git diff clean."
  },
  "blockers": [],
  "reload": [
    "docs/roadmap-discipline/phases/2026-12-03-smart-local-ai-vram.md"
  ]
}
```
