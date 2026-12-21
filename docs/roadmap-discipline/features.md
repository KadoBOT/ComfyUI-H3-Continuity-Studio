# v1.0.0 modular Timeline

**Status:** Phase 29 (`JB1`–`JB5`, Join Bridges: FLF2VA & Zero-Time In-Place Replace) complete on isolated worktree branch `feat/join-bridges` (`.worktrees/feat-join-bridges`, stacked on `feat/visual-camera-picker` @ `8290b98`); awaiting user validation / integration choice.
**Current Phase:** Phase 29: Join Bridges (FLF2VA & Zero-Time In-Place Replace)

## Phase Ledgers

- [Join Bridges (FLF2VA & Zero-Time In-Place Replace)](phases/2026-12-21-join-bridges.md)

- [Visual Camera Framing & Movement Picker](phases/2026-12-21-visual-camera-picker.md)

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
  "revision": 282,
  "phase": "Phase 29: Join Bridges (FLF2VA & Zero-Time In-Place Replace)",
  "active_features": [],
  "focus_feature": "None",
  "goal": "Implement unified Join Bridges (insert, flf2va, and zero-time in-place edit) on feat/join-bridges (JB1-JB5).",
  "done_when": "JB1-JB5 pass all targeted, parity, docs, and full repository verification gates.",
  "last_completed": "JB5 complete on c5b9b1f: all 11 whole-branch review findings plus finish() kwarg regression resolved via TDD and all fresh verification gates passed.",
  "in_progress": "None",
  "next": {
    "action": "Await user validation / integration choice (Draft PR, live ComfyUI Studio validation, or optional RTX 5090 edit+pin_target_audio smoke test).",
    "reason": "Phase 29 (JB1-JB5) is complete and verified on feat/join-bridges."
  },
  "files": [],
  "repository": {
    "branch": "feat/join-bridges",
    "head": "c5b9b1f",
    "dirty": [],
    "dirty_hash": "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
  },
  "verification": {
    "required": "node tools/module_versions.mjs --check && node tests/run.mjs && python -m unittest discover -s tests -t . -p test_mcp_coverage_guardrail.py -v && python -m unittest discover -s tests -t . -p test_skill_pack.py -v && uv run --project mcp_adapter python -m unittest discover -s mcp_adapter/tests -t mcp_adapter -v && uv run --with-requirements requirements-docs.txt python -m mkdocs build --strict --site-dir .tmp/site && git diff --check 8290b98..HEAD",
    "last_run": "node tools/module_versions.mjs --check && node tests/run.mjs && COMFY_ROOT=... python -m unittest discover -s tests -t . -p test_mcp_coverage_guardrail.py -v && COMFY_ROOT=... python -m unittest discover -s tests -t . -p test_skill_pack.py -v && uv run --project mcp_adapter python -m unittest discover -s mcp_adapter/tests -t mcp_adapter -v && uv run --with-requirements requirements-docs.txt python -m mkdocs build --strict --site-dir .tmp/site && git diff --check 8290b98..HEAD",
    "status": "passed",
    "detail": "c5b9b1f: 772/772 JS/Web PASS, 1250/1266 Host Python PASS (0 failures, 16 pre-existing upstream ComfyUI PromptExecutor.success errors matching main f0599a6), 5/5 test_mcp_coverage_guardrail PASS, 4/4 test_skill_pack PASS (SKILL.md 11092B), 96/96 MCP adapter PASS, strict MkDocs PASS (0.62s), module_versions clean, git diff --check exit 0."
  },
  "blockers": [],
  "reload": [
    "docs/roadmap-discipline/features.md",
    "docs/roadmap-discipline/phases/2026-12-21-join-bridges.md",
    "docs/superpowers/specs/2026-12-21-join-bridges-design.md",
    "docs/superpowers/plans/2026-12-21-join-bridges.md"
  ]
}
```
