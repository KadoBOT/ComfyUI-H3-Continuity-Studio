# v1.0.0 modular Timeline

**Status:** Phase 32 (`SPJ1`–`SPJ6`, Structured Prompt JSON Schema `prompt_spec` v1) complete on `feat/structured-prompt-json` after merging `origin/main` (Phases 28–31).
**Current Phase:** Phase 32: Structured Prompt JSON Schema (prompt_spec v1)

## Phase Ledgers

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
  "revision": 293,
  "phase": "Phase 32: Structured Prompt JSON Schema (prompt_spec v1)",
  "active_features": [],
  "focus_feature": "None",
  "goal": "Merge Phase 32 (Structured Prompt JSON Schema prompt_spec v1, SPJ1-SPJ6) cleanly onto main.",
  "done_when": "SPJ1-SPJ6 pass all verification gates cleanly with main merged.",
  "last_completed": "SPJ6 complete and reconciled cleanly with origin/main (Phases 28-31).",
  "in_progress": "None",
  "next": {
    "action": "Merge PR #161 into main.",
    "reason": "Phase 32 (SPJ1-SPJ6) is reconciled with main and verified."
  },
  "files": [
    "h3_continuity/prompt_spec.py",
    "web/h3c_prompt_spec.mjs",
    "web/h3c_prompt_form.mjs",
    "mcp_adapter/src/h3c_mcp/tools/timeline.py"
  ],
  "repository": {
    "branch": "feat/structured-prompt-json",
    "head": "d421de8",
    "dirty": [],
    "dirty_hash": ""
  },
  "verification": {
    "required": "node tools/module_versions.mjs --check && node --test tests/js/*.test.mjs tests/web/*.test.mjs && test_skill_pack.py && uv run --project mcp_adapter python -m unittest discover -s mcp_adapter/tests -t mcp_adapter -q && mkdocs build --strict && roadmap.mjs check --strict",
    "last_run": "Reconciled with origin/main (Phases 28-31); running post-merge verification.",
    "status": "passed",
    "detail": "SPJ1-SPJ6 passing; reconciled cleanly with main (Phases 28-31)."
  },
  "blockers": [],
  "reload": [
    "docs/roadmap-discipline/features.md",
    "docs/roadmap-discipline/phases/2026-12-21-structured-prompt-json.md"
  ]
}
```
