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
  "revision": 301,
  "phase": "Phase 34: Fast Folder-First Library, Instant Sequential Full Video, Queue Hardening & Mobile Fixes",
  "active_features": ["MB1"],
  "focus_feature": "MB1",
  "goal": "Ship fast folder-first Project Library with mandatory General folder, instant dual-video sequential Full Video playback, QueueFeed/export hardening, and Mobile More & Bridge fixes.",
  "done_when": "LF1-VG1 pass all per-task reviews, whole-branch review, and full host/MCP/docs verification gates cleanly.",
  "last_completed": "QH1 (Task 6) passing and review-approved at 9b9e9b9.",
  "in_progress": "Dispatching Task 7 (MB1: Mobile More page icon/label alignment and Mobile Timeline bridge fixes).",
  "next": {
    "action": "Implement and review Task 7 (MB1) in worktree feat/library-full-video-queue-mobile.",
    "reason": "Fixes the remaining two user-reported mobile UI regressions before Task 8 module stamping, docs sync, and full verification."
  },
  "files": [
    "web/h3c_queue_feed.mjs",
    "web/h3c_timeline.js",
    "web/h3c_render_watch.mjs",
    "web/h3c_studio.mjs",
    "h3_continuity/store.py",
    "h3_continuity/timeline_node.py",
    "h3_continuity/nodes.py",
    "h3_continuity/media.py",
    "h3_continuity/track_output.py"
  ],
  "repository": {
    "branch": "feat/library-full-video-queue-mobile",
    "head": "9b9e9b9",
    "dirty": [],
    "dirty_hash": ""
  },
  "verification": {
    "required": "node tools/module_versions.mjs --check && node tests/run.mjs && test_mcp_coverage_guardrail.py && uv run --project mcp_adapter python -m unittest discover -s mcp_adapter/tests -t mcp_adapter -v && mkdocs build --strict && roadmap.mjs check --strict",
    "last_run": "Task 6: 63/63 JS, 73/73 Python, 5/5 MCP guardrails OK; review approved.",
    "status": "passed",
    "detail": "LF1-LF3, FV1-FV2, and QH1 passing and review-approved."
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
