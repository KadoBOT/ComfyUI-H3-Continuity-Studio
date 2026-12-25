# v1.0.0 modular Timeline

**Status:** Phase 35 (`EX1`–`EX6`, Expanded Timeline View, Floating Composer & Performance Overhaul) complete and verified on `feat/expanded-timeline-view` (EX6 in working tree ready for live ComfyUI test & commit).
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
  "goal": "Ship full-view Expanded Timeline (single Expand/Minimize icon), organized backward Visual Memory buses with plain-language legend, Ref spotlight, and Canvas/Dreamina/Higgsfield Unified Prompt Lane synced 2-way with Right Sidebar (zero new schema fields).",
  "done_when": "EX1-EX5 pass unit, UI, Playwright E2E, module_versions, host/MCP parity, mkdocs --strict, and Ponytail code review on feat/expanded-timeline-view.",
  "last_completed": "EX6 Canvas PR #156 unified floating composer + structured addable empty timeline lanes + sticky Add lane footer verified (924/924 JS/Web, Playwright E2E 1440x900 & 1280x800, 5 visual screenshots, MCP guardrail, mcp_adapter 126/126, mkdocs --strict).",
  "in_progress": "None (live in working tree on feat/expanded-timeline-view for ComfyUI hard-reload test alongside concurrent user edits).",
  "next": {
    "action": "User hard-reloads ComfyUI (Ctrl+Shift+R) to test the Canvas-style Floating Composer and addable empty timeline lanes live, then confirms commit/merge.",
    "reason": "Both follow-up refinements (Canvas PR #156 composer design and real addable empty lanes) passed all tests and visual verification."
  },
  "files": [],
  "repository": {
    "branch": "feat/expanded-timeline-view",
    "head": "e1508b2324e4",
    "dirty": [
      ".agents/skills/frontend-design/",
      ".claude/",
      ".gemini/",
      ".impeccable/",
      "PRODUCT.md",
      "docs/release-video/",
      "docs/superpowers/plans/2026-11-05-v1-modular-timeline.md",
      "docs/superpowers/plans/2026-11-06-story-checkpoints.md",
      "docs/superpowers/plans/2026-11-10-minimax-h3-image-still.md",
      "docs/superpowers/plans/2026-11-12-read-only-unknown-features.md",
      "docs/superpowers/plans/2026-11-12-video-layers-slice-1.md",
      "docs/superpowers/plans/2026-11-13-clip-still-prompt-fix.md",
      "docs/superpowers/plans/2026-11-29-h3-extensions-harness.md",
      "docs/superpowers/plans/2026-12-19-canvas-parity.md",
      "docs/superpowers/plans/2026-12-19-canvas.md",
      "docs/superpowers/plans/2026-12-19-film-core.md",
      "docs/superpowers/plans/2026-12-20-canvas-on-the-board.md",
      "docs/superpowers/specs/2026-11-05-v1-modular-timeline-design.md",
      "docs/superpowers/specs/2026-11-12-video-layers-design.md",
      "docs/superpowers/specs/2026-11-12-video-layers/",
      "docs/superpowers/specs/2026-11-13-v1-studio-redesign/",
      "docs/superpowers/specs/2026-11-29-h3-extensions-harness-design.md",
      "docs/superpowers/specs/2026-12-19-canvas-studio-design.md",
      "docs/superpowers/specs/2026-12-19-canvas-studio/",
      "docs/tutorial-video/",
      "extensions/",
      "guide/build/timeline.md",
      "guide/getting-started/studio-tour.md",
      "h3_continuity/bridges.py",
      "h3_continuity/color.py",
      "h3_continuity/extensions/",
      "h3_continuity/layers.py",
      "h3_continuity/story_writer.py",
      "h3_continuity/timeline.py",
      "h3_continuity/timeline_node.py",
      "skills-lock.json",
      "skills/h3-continuity-joins/SKILL.md",
      "tests/browser/expanded_timeline.py",
      "tests/js/expanded_timeline.test.mjs",
      "tests/js/history.test.mjs",
      "tests/python/test_audio_window_conditioning.py",
      "tests/python/test_durable_renders.py",
      "tests/python/test_join_bridges_engine.py",
      "tests/python/test_join_bridges_schema.py",
      "tests/web/expanded_timeline_ui.test.mjs",
      "tests/web/sequence_player.test.mjs",
      "web/h3c_expanded_timeline.mjs",
      "web/h3c_sequence_player.mjs",
      "web/h3c_studio.mjs",
      "web/h3c_timeline.js",
      "web/h3c_timeline_editor.mjs"
    ],
    "dirty_hash": "6d187da97388c6b08096296319bd98a970defef6ebc80a0d75cf8e901a0b176a"
  },
  "verification": {
    "required": "node tools/module_versions.mjs --check && uv run --with playwright python tests/browser/expanded_timeline.py && node tests/run.mjs && python -m unittest discover -s tests -t . -p test_mcp_coverage_guardrail.py -v && uv run --project mcp_adapter python -m unittest discover -s mcp_adapter/tests -t mcp_adapter -v && uv run --with-requirements requirements-docs.txt python -m mkdocs build --strict --site-dir .tmp/site",
    "last_run": "node tools/module_versions.mjs --check && node --test tests/js/*.test.mjs tests/web/*.test.mjs && uv run --with playwright python tests/browser/expanded_timeline.py && uv run --with playwright python tests/browser/video_layers.py && uv run --with playwright python tests/browser/studio_tracks.py && python -m unittest discover -s tests -t . -p test_mcp_coverage_guardrail.py -v && uv run --project mcp_adapter python -m unittest discover -s mcp_adapter/tests -t mcp_adapter -v && uv run --with-requirements requirements-docs.txt python -m mkdocs build --strict --site-dir .tmp/site",
    "status": "passed",
    "detail": "EX6 updated: module_versions --check PASS, node --check PASS, JS/Web 924/924 PASS, expanded_timeline.py PASS (1440x900 & 1280x800, 0 click/zoom childList mutations), video_layers.py & studio_tracks.py PASS, MCP guardrail 5/5 OK, mcp_adapter 126/126 OK, mkdocs --strict OK."
  },
  "blockers": [],
  "reload": [
    "docs/roadmap-discipline/phases/2026-12-23-expanded-timeline-view.md"
  ]
}
```
