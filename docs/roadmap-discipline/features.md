# v1.0.0 modular Timeline

**Status:** Phase 36 (`UX1`–`UX4`, Studio Chrome Consolidation, Sidebar & Timeline Controls, and Timeline Mobile/Text-Lane Fixes) complete and verified on branch `fix_timeline_overlap_mobile`.
**Current Phase:** Phase 36: Studio Chrome Consolidation, Sidebar & Timeline Controls, and Timeline Mobile/Text-Lane Fixes

## Phase Ledgers

- [Studio Chrome Consolidation, Sidebar & Timeline Controls, and Timeline Mobile/Text-Lane Fixes](phases/2026-12-27-studio-chrome-timeline-mobile.md)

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
  "revision": 312,
  "phase": "Phase 36: Studio Chrome Consolidation, Sidebar & Timeline Controls, and Timeline Mobile/Text-Lane Fixes",
  "active_features": [],
  "focus_feature": "None",
  "goal": "Fix Expanded Timeline overlapping text lanes and mobile retracted timeline left-gutter bleed; add retracted-only Minimize Timeline and closable/toggleable Inspector & References sidebars; consolidate top Studio chrome via Option A (header-integrated workspace tabs, bottom non-occluding floating toasts, single-row mobile timeline bars).",
  "done_when": "UX1-UX4 pass unit/web tests, module_versions check, MCP guardrail & adapter suites, Playwright desktop/tablet/mobile E2E, and whole-branch review + TDD fixes on fix_timeline_overlap_mobile.",
  "last_completed": "UX1-UX4 + whole-branch code review TDD fix pass (ca13f5f4).",
  "in_progress": "None",
  "next": {
    "action": "Await user choice on branch integration (merge locally to main, push PR, or keep branch).",
    "reason": "All UX1-UX4 tasks, whole-branch review fixes, and fresh verification suites passed."
  },
  "files": [
    "web/h3c_expanded_timeline.mjs",
    "web/h3c_timeline_editor.mjs",
    "web/h3c_track_editor.mjs",
    "web/h3c_icons.mjs",
    "web/h3c_studio.mjs",
    "web/h3c_transport.mjs",
    "tests/browser/expanded_timeline.py"
  ],
  "repository": {
    "branch": "fix_timeline_overlap_mobile",
    "head": "ca13f5f4",
    "dirty": [],
    "dirty_hash": ""
  },
  "verification": {
    "required": "node tools/module_versions.mjs && node --test tests/js/*.test.mjs tests/web/*.test.mjs && python -m unittest discover -s tests -t . -p test_mcp_coverage_guardrail.py -v && uv run --project mcp_adapter python -m unittest discover -s mcp_adapter/tests -t mcp_adapter -v && uv run --with playwright python tests/browser/expanded_timeline.py && uv run --with playwright python tests/browser/studio_tracks.py",
    "last_run": "ca13f5f4: module_versions PASS, JS/web 988/988 PASS, MCP guardrail 5/5 OK (1 skipped), mcp_adapter 136/136 OK, Playwright expanded_timeline.py PASS (all 6 sections) + studio_tracks.py PASS.",
    "status": "passed",
    "detail": "Pure frontend web/ changes (zero backend/node/schema/MCP drift); whole-branch review 4 Important findings fixed via RED->GREEN TDD."
  },
  "blockers": [],
  "reload": [
    "docs/roadmap-discipline/features.md",
    "docs/roadmap-discipline/phases/2026-12-27-studio-chrome-timeline-mobile.md",
    "docs/superpowers/specs/2026-12-27-studio-chrome-timeline-mobile-design.md",
    "docs/superpowers/plans/2026-12-27-studio-chrome-timeline-mobile.md"
  ]
}
```
