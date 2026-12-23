# v1.0.0 modular Timeline

**Status:** Phase 34 (`LF1`–`VG1`, Fast Folder-First Library, Instant Sequential Full Video, Queue Hardening & Mobile Fixes) in progress on `feat/library-full-video-queue-mobile`.
**Current Phase:** Phase 34: Fast Folder-First Library, Instant Sequential Full Video, Queue Hardening & Mobile Fixes

## Phase Ledgers

- [Fast Folder-First Library, Instant Sequential Full Video, Queue Hardening & Mobile Fixes](phases/2026-12-23-library-full-video-queue-mobile.md)

- [Physical Axis Camera Categorization & 2-Axis Combiner](phases/2026-12-22-camera-axis-combos.md)

- [Structured Prompt JSON Schema (prompt_spec v1)](phases/2026-12-21-structured-prompt-json.md)

- [Join Bridges (FLF2VA & Zero-Time In-Place Replace)](phases/2026-12-21-join-bridges.md)

- [Visual Camera Framing & Movement Picker](phases/2026-12-21-visual-camera-picker.md)

- [Continuous Latent Decode & Halo Audio Continuation](phases/2026-12-21-continuous-latent-decode-audio.md)

- [Long-Chain Anti-Degradation v2](phases/2026-12-21-long-chain-protection-v2.md)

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
  "revision": 297,
  "phase": "Phase 34: Fast Folder-First Library, Instant Sequential Full Video, Queue Hardening & Mobile Fixes",
  "active_features": ["LF3"],
  "focus_feature": "LF3",
  "goal": "Ship fast folder-first Project Library with mandatory General folder, instant dual-video sequential Full Video playback, QueueFeed/export hardening, and Mobile More & Bridge fixes.",
  "done_when": "LF1-VG1 pass all per-task reviews, whole-branch review, and full host/MCP/docs verification gates cleanly.",
  "last_completed": "LF2 (Task 2) passing and review-approved at e193b29.",
  "in_progress": "Dispatching Task 3 (LF3: folder-first lazy Library UI and mandatory folder picker on New project).",
  "next": {
    "action": "Implement and review Task 3 (LF3) in worktree feat/library-full-video-queue-mobile.",
    "reason": "Completes the folder-first Project Library workstream before moving to SequencePlayer (Task 4)."
  },
  "files": [
    "h3_continuity/library_service.py",
    "h3_continuity/routes.py",
    "h3_continuity/agent_api/projects.py",
    "mcp_adapter/src/h3c_mcp/tools/library.py",
    "mcp_adapter/src/h3c_mcp/tools/projects.py"
  ],
  "repository": {
    "branch": "feat/library-full-video-queue-mobile",
    "head": "e193b29",
    "dirty": [],
    "dirty_hash": ""
  },
  "verification": {
    "required": "node tools/module_versions.mjs --check && node tests/run.mjs && test_mcp_coverage_guardrail.py && uv run --project mcp_adapter python -m unittest discover -s mcp_adapter/tests -t mcp_adapter -v && mkdocs build --strict && roadmap.mjs check --strict",
    "last_run": "Task 2: test_library_service.py 13/13, test_mcp_coverage_guardrail.py 5/5, mcp_adapter/tests 115/115, mkdocs --strict OK.",
    "status": "passed",
    "detail": "LF1-LF2 passing and review-approved."
  },
  "blockers": [],
  "reload": [
    "docs/roadmap-discipline/features.md",
    "docs/roadmap-discipline/phases/2026-12-23-library-full-video-queue-mobile.md",
    "docs/superpowers/specs/2026-12-23-library-full-video-queue-mobile-design.md",
    "docs/superpowers/plans/2026-12-23-library-full-video-queue-mobile.md"
  ]
}
```
