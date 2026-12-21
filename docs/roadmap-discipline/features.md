# v1.0.0 modular Timeline

**Status:** Phase 28 (`LP0`–`LP6`, Long-Chain Anti-Degradation v2) active at `LP0` (design gate), with Phase 29 (`CL0`–`CL5`, Continuous Latent Decode & Halo Audio Continuation) queued immediately next; prior Phase 27 (`SV1`–`SV4`) complete.
**Current Phase:** Phase 28: Long-Chain Anti-Degradation v2

## Phase Ledgers

- [Long-Chain Anti-Degradation v2](phases/2026-12-21-long-chain-protection-v2.md)

- [Continuous Latent Decode & Halo Audio Continuation](phases/2026-12-21-continuous-latent-decode-audio.md)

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
  "revision": 279,
  "phase": "Phase 28: Long-Chain Anti-Degradation v2",
  "active_features": [
    "LP1"
  ],
  "focus_feature": "LP1",
  "goal": "Execute Phase 28 (Long-Chain Anti-Degradation v2, LP1-LP6) via Native inline execution on isolated worktree branch feat/long-chain-protection-v2, followed by Phase 29 (CL0-CL5).",
  "done_when": "LP1 DiT Feature Guard implemented with TDD tests passing on real tiny MiniMaxH3Model, base model unmutated, cut_memory skipped, truthful bypass receipt, and carryErr=0.0.",
  "last_completed": "LP0 passed: Phase 28 design spec and 6-task implementation plan approved by user with Native execution selected.",
  "in_progress": "Setting up isolated worktree .worktrees/feat-long-chain-protection-v2 and starting Task 1 (LP1).",
  "next": {
    "action": "Run baseline protection tests in .worktrees/feat-long-chain-protection-v2, write failing FeatureGuardTest (RED), implement LP1 in h3_continuity/protection.py (GREEN), verify all test_protection_*.py pass, and commit.",
    "reason": "LP0 design & plan gate is approved; LP1 is the first locked implementation increment of Phase 28."
  },
  "files": [
    {
      "path": "docs/superpowers/specs/2026-12-21-long-chain-protection-v2-design.md",
      "state": "approved Phase 28 design spec"
    },
    {
      "path": "docs/superpowers/plans/2026-12-21-long-chain-protection-v2.md",
      "state": "Phase 28 implementation plan (self-reviewed, awaiting user review)"
    }
  ],
  "repository": {
    "branch": "main",
    "head": "f0599a61bb70",
    "dirty": [
      ".agents/skills/frontend-design/",
      ".claude/",
      ".gemini/",
      ".impeccable/",
      "PRODUCT.md",
      "docs/release-video/",
      "docs/research/2026-12-21-prefixstream-audit.md",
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
      "docs/superpowers/plans/2026-12-21-long-chain-protection-v2.md",
      "docs/superpowers/specs/2026-11-05-v1-modular-timeline-design.md",
      "docs/superpowers/specs/2026-11-12-video-layers-design.md",
      "docs/superpowers/specs/2026-11-12-video-layers/",
      "docs/superpowers/specs/2026-11-13-v1-studio-redesign/",
      "docs/superpowers/specs/2026-11-29-h3-extensions-harness-design.md",
      "docs/superpowers/specs/2026-12-19-canvas-studio-design.md",
      "docs/superpowers/specs/2026-12-19-canvas-studio/",
      "docs/superpowers/specs/2026-12-21-long-chain-protection-v2-design.md",
      "docs/tutorial-video/",
      "extensions/",
      "h3_continuity/extensions/",
      "skills-lock.json"
    ],
    "dirty_hash": "68027027a71b3a7a8d79f3b4a1b5b3a6b15a97f625e9c6f9b91577fe94d18651"
  },
  "verification": {
    "required": "COMFY_ROOT=C:\\Users\\ricar\\ComfyUI\\ComfyUI_windows_portable\\ComfyUI C:\\Users\\ricar\\ComfyUI\\ComfyUI_windows_portable\\python_embeded\\python.exe -m unittest discover -s tests/python -t . -p \"test_protection_*.py\" -v",
    "last_run": "User approved spec + plan (LP0); roadmap.mjs check --strict",
    "status": "not_run",
    "detail": "LP1 implementation starting in isolated worktree."
  },
  "blockers": [],
  "reload": [
    "docs/superpowers/plans/2026-12-21-long-chain-protection-v2.md",
    "docs/roadmap-discipline/phases/2026-12-21-long-chain-protection-v2.md"
  ]
}
```
