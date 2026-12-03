# v1.0.0 modular Timeline

**Status:** Phase 27 (`SV1`–`SV4`, Smart Local AI VRAM Retention & Auto-Fit Unload) planned on isolated branch `feat/smart-local-vram`; ready to implement `SV1` (`h3_continuity/vram_fit.py`).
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
  "revision": 271,
  "phase": "Phase 27: Smart Local AI VRAM Retention & Auto-Fit Unload",
  "active_features": [
    "SV1"
  ],
  "focus_feature": "SV1",
  "goal": "Implement Phase 27 Smart Local AI VRAM Retention & Auto-Fit Unload (SV1-SV4) on feat/smart-local-vram.",
  "done_when": "SV1-SV4 pass all targeted and full regression tests (node tests/run.mjs), module_versions has 0 drift, git diff --check is clean, and whole-branch review passes.",
  "last_completed": "Approved design spec (ee93f7e, b5e9ca6), implementation plan (docs/superpowers/plans/2026-12-03-smart-local-ai-vram.md), and Phase 27 roadmap ledger created.",
  "in_progress": "SV1 active (pre-implementation): ready to implement h3_continuity/vram_fit.py and tests/python/test_vram_fit.py via TDD.",
  "next": {
    "action": "Write failing unit tests in tests/python/test_vram_fit.py and implement h3_continuity/vram_fit.py (Task 1 / SV1).",
    "reason": "SV1 produces the GPU telemetry, prompt graph estimator, and fit-decision interfaces consumed by SV2 and SV3."
  },
  "files": [],
  "repository": {
    "branch": "feat/smart-local-vram",
    "head": "b5e9ca63be73",
    "dirty": [
      "docs/superpowers/plans/2026-12-03-smart-local-ai-vram.md"
    ],
    "dirty_hash": "356a14962ccdc9b4b8602ae41e61f5cafcb085722dbb046e3edf14e8643208b6"
  },
  "verification": {
    "required": "COMFY_ROOT=C:\\Users\\ricar\\ComfyUI\\ComfyUI_windows_portable\\ComfyUI C:\\Users\\ricar\\ComfyUI\\ComfyUI_windows_portable\\python_embeded\\python.exe -m unittest discover -s tests/python -t . -p \"test_vram_fit.py\" -v",
    "last_run": "none (pre-implementation)",
    "status": "not_run",
    "detail": "Plan and Phase 27 ledger authored; ready to start SV1 TDD."
  },
  "blockers": [],
  "reload": []
}
```
