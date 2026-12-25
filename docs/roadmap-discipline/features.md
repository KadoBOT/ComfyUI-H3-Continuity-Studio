# v1.0.0 modular Timeline

**Status:** Phase 35 (`EX1`–`EX6`, Expanded Timeline View, Floating Composer & Performance Overhaul) complete and verified alongside Phases 34–35 (`#165`–`#169`).
**Current Phase:** Phase 35: Expanded Timeline View & Unified Prompt Lane

## Phase Ledgers

- [Expanded Timeline View & Unified Prompt Lane](phases/2026-12-23-expanded-timeline-view.md)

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
  "revision": 311,
  "phase": "Phase 35: Expanded Timeline View & Unified Prompt Lane",
  "active_features": [],
  "focus_feature": "None",
  "goal": "Ship full-view Expanded Timeline (single Expand/Minimize icon), organized backward Visual Memory buses with plain-language legend, Ref spotlight, and Unified Floating Composer synced 2-way with Right Sidebar (zero new schema fields).",
  "done_when": "EX1-EX6 pass unit, UI, Playwright E2E, module_versions, host/MCP parity, and mkdocs --strict on main.",
  "last_completed": "EX6 Unified Floating Composer + structured addable empty timeline lanes + sticky Add lane footer replayed onto main (after #165/#166/#167/#182/#183/#184).",
  "in_progress": "None",
  "next": {
    "action": "Continue non-Canvas PR replay on main.",
    "reason": "Phase 35 EX1-EX6 merged cleanly onto TimelineEditor without Canvas/FilmCore."
  },
  "files": [
    "web/h3c_expanded_timeline.mjs",
    "web/h3c_visual_memory_diagrams.mjs",
    "web/h3c_studio.mjs",
    "web/h3c_timeline_editor.mjs",
    "web/h3c_icons.mjs"
  ],
  "repository": {
    "branch": "feat/expanded-timeline-view-v3",
    "head": "main",
    "dirty": [],
    "dirty_hash": ""
  },
  "verification": {
    "required": "node tools/module_versions.mjs --check && node tests/run.mjs && test_mcp_coverage_guardrail.py && uv run --project mcp_adapter python -m unittest discover -s mcp_adapter/tests -t mcp_adapter -v && mkdocs build --strict && roadmap.mjs check --strict",
    "last_run": "2ae027b: module_versions --check PASS, JS 851/851 PASS, Python 1366/1372 PASS (6 pre-existing test_ph3_image_lazy.py errors), MCP guardrail 5/5 PASS, mcp_adapter 115/115 PASS, mkdocs --strict PASS.",
    "status": "passed",
    "detail": "Phase 34 (LF1-VG1) complete, whole-branch review + final fix wave re-review approved."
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
