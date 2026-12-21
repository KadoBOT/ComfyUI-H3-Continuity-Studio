# v1.0.0 modular Timeline

**Status:** Phase 28 (`VC1`–`VC5`, Visual Camera Framing & Movement Picker) complete on isolated worktree branch `feat/visual-camera-picker` (`.worktrees/feat-visual-camera-picker`); awaiting user branch integration choice.
**Current Phase:** Phase 28: Visual Camera Framing & Movement Picker

## Phase Ledgers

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
  "revision": 281,
  "phase": "Phase 28: Visual Camera Framing & Movement Picker",
  "active_features": [],
  "focus_feature": "None",
  "goal": "Implement Visual Camera Framing & Movement Picker (VC1-VC5) on feat/visual-camera-picker.",
  "done_when": "VC1-VC5 pass all targeted and full verification gates.",
  "last_completed": "VC5 complete: fresh whole-branch review fixes committed (all 9 Critical/Important findings RED->GREEN) and full verification gates passed.",
  "in_progress": "None",
  "next": {
    "action": "Await user branch integration choice (merge locally, push/PR, or keep branch).",
    "reason": "Phase 28 (VC1-VC5) is complete and verified on feat/visual-camera-picker."
  },
  "files": [],
  "repository": {
    "branch": "feat/visual-camera-picker",
    "head": "3bef4f232ba4",
    "dirty": [],
    "dirty_hash": "75a11da44c802486bc6f65640aa48a730f0f684c5c07a42ba3cd1735eb3fb070"
  },
  "verification": {
    "required": "node tools/module_versions.mjs --check && node tests/run.mjs && python -m unittest discover -s tests -t . -p test_mcp_coverage_guardrail.py -v && uv run --project mcp_adapter python -m unittest discover -s mcp_adapter/tests -t mcp_adapter -v && uv run --with-requirements requirements-docs.txt python -m mkdocs build --strict --site-dir .tmp/site && git diff --check",
    "last_run": "node tools/module_versions.mjs --check && node --test tests/js/*.test.mjs tests/web/*.test.mjs && python -m unittest discover -s tests -t . -p test_mcp_coverage_guardrail.py -v && uv run --project mcp_adapter python -m unittest discover -s mcp_adapter/tests -t mcp_adapter -v && uv run --with-requirements requirements-docs.txt python -m mkdocs build --strict --site-dir .tmp/site && git diff --check f0599a6..HEAD",
    "status": "passed",
    "detail": "756/756 JS/Web, 71/71 targeted Python, 92/92 MCP adapter, strict MkDocs PASS, module_versions clean, git diff --check exit 0; node tests/run.mjs 1229/1245 (16 pre-existing upstream ComfyUI PromptExecutor.success errors identical to main f0599a6)."
  },
  "blockers": [],
  "reload": [
    "docs/roadmap-discipline/features.md",
    "docs/roadmap-discipline/phases/2026-12-21-visual-camera-picker.md",
    "docs/superpowers/specs/2026-12-21-visual-camera-picker-design.md",
    "docs/superpowers/plans/2026-12-21-visual-camera-picker.md"
  ]
}
```
