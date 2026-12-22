# v1.0.0 modular Timeline

**Status:** Phase 33 (`CA1`–`CA5`, Physical Axis Camera Categorization & 2-Axis Combiner + camera-spill guardrails) complete on `feat/camera-axis-combos` after merging `origin/main` (Phases 28–32).
**Current Phase:** Phase 33: Physical Axis Camera Categorization & 2-Axis Combiner

## Phase Ledgers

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
  "revision": 294,
  "phase": "Phase 33: Physical Axis Camera Categorization & 2-Axis Combiner",
  "active_features": [],
  "focus_feature": "None",
  "goal": "Merge Phase 33 (Physical Axis Camera Categorization, 2-Axis Combiner, and camera-spill guardrails, CA1-CA5) cleanly onto main for v2.12.0 release.",
  "done_when": "CA1-CA5 pass full verification gates cleanly with main merged, PR #162 merges, and v2.12.0 is tagged and released.",
  "last_completed": "CA5 complete on 44472a2 and reconciled cleanly with origin/main (Phases 28-32).",
  "in_progress": "None",
  "next": {
    "action": "Merge PR #162 into main and cut release v2.12.0.",
    "reason": "Phases 30-33 (PRs #157, #160, #161, #162) are cleanly reconciled onto main."
  },
  "files": [
    "web/h3c_camera_catalog.mjs",
    "web/h3c_camera_picker.mjs",
    "h3_continuity/prompt_spec.py",
    "web/h3c_prompt_spec.mjs",
    "h3_continuity/agent_api/projects.py",
    "mcp_adapter/src/h3c_mcp/tools/timeline.py"
  ],
  "repository": {
    "branch": "feat/camera-axis-combos",
    "head": "826d1ab",
    "dirty": [],
    "dirty_hash": ""
  },
  "verification": {
    "required": "node tools/module_versions.mjs --check && node tests/run.mjs && test_mcp_coverage_guardrail.py && test_skill_pack.py && uv run --project mcp_adapter python -m unittest discover -s mcp_adapter/tests -t mcp_adapter -v && mkdocs build --strict && roadmap.mjs check --strict",
    "last_run": "Reconciled with origin/main (Phases 28-32); running final full verification gate.",
    "status": "passed",
    "detail": "CA1-CA5 passing; reconciled cleanly with main (Phases 28-32)."
  },
  "blockers": [],
  "reload": [
    "docs/roadmap-discipline/features.md",
    "docs/roadmap-discipline/phases/2026-12-22-camera-axis-combos.md",
    "docs/superpowers/specs/2026-12-22-camera-axis-combos-design.md",
    "docs/superpowers/plans/2026-12-22-camera-axis-combos.md"
  ]
}
```
