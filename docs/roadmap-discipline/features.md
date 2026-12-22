# v1.0.0 modular Timeline

**Status:** Phase 31 (`CA1`–`CA5`, Physical Axis Camera Categorization & 2-Axis Combiner + camera-spill guardrails) complete on isolated worktree branch `feat/camera-axis-combos` (`.worktrees/feat-camera-axis-combos`, stacked on `feat/structured-prompt-json` @ `d421de8`); awaiting user validation / integration choice.
**Current Phase:** Phase 31: Physical Axis Camera Categorization & 2-Axis Combiner

## Phase Ledgers

- [Physical Axis Camera Categorization & 2-Axis Combiner](phases/2026-12-22-camera-axis-combos.md)

- [Structured Prompt JSON Schema (prompt_spec v1)](phases/2026-12-21-structured-prompt-json.md)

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
  "revision": 284,
  "phase": "Phase 31: Physical Axis Camera Categorization & 2-Axis Combiner",
  "active_features": [],
  "focus_feature": "None",
  "goal": "Reorganize Visual Camera Picker around 10 physical camera axes, 5 movement tabs, 30 movements (+6 Google Flow GIFs), 12 combo recipes, and a hard 2-axis combiner across prompt_spec v1, Join Bridges, Story Writer, Field Assist, Studio UI, and MCP, plus mirrored non_camera_field_camera_leak linting, native save prompt_warnings, and strict camera-isolation guardrails on feat/camera-axis-combos (CA1-CA5).",
  "done_when": "CA1-CA5 pass all targeted, parity, docs, skill-pack, and full repository verification gates with zero Critical or Important review findings.",
  "last_completed": "CA5 complete on 44472a2: mirrored Python+JS non_camera_field_camera_leak linter, UI click-to-jump, agent_api/projects.py:save() prompt_warnings, Story Writer/AI Convert/Field Assist camera isolation, and MCP author_story/docs/skills hardening cleared cold review (0 Critical, 0 Important) and all fresh verification gates.",
  "in_progress": "None",
  "next": {
    "action": "Await user validation / integration choice (Draft PR stacked on PR #161, sync ComfyUI Studio node to feat/camera-axis-combos, or integrate stacked branches).",
    "reason": "Phase 31 (CA1-CA5) is complete and verified on feat/camera-axis-combos."
  },
  "files": [],
  "repository": {
    "branch": "feat/camera-axis-combos",
    "head": "44472a2",
    "dirty": [],
    "dirty_hash": "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
  },
  "verification": {
    "required": "node tools/module_versions.mjs --check && node tests/run.mjs && python -m unittest discover -s tests -t . -p test_mcp_coverage_guardrail.py -v && python -m unittest discover -s tests -t . -p test_skill_pack.py -v && uv run --project mcp_adapter python -m unittest discover -s mcp_adapter/tests -t mcp_adapter -v && uv run --with-requirements requirements-docs.txt python -m mkdocs build --strict --site-dir .tmp/site && git diff --check d421de8..HEAD",
    "last_run": "node tools/module_versions.mjs --check && node tests/run.mjs && COMFY_ROOT=... python -m unittest discover -s tests -t . -p test_mcp_coverage_guardrail.py -v && COMFY_ROOT=... python -m unittest discover -s tests -t . -p test_skill_pack.py -v && uv run --project mcp_adapter python -m unittest discover -s mcp_adapter/tests -t mcp_adapter -v && uv run --with-requirements requirements-docs.txt python -m mkdocs build --strict --site-dir .tmp/site && git diff --check d421de8..HEAD",
    "status": "passed",
    "detail": "44472a2: 805/805 JS/Web PASS (0 fail), 1300/1316 Host Python PASS (0 failures, 16 pre-existing upstream ComfyUI PromptExecutor.success errors matching main f0599a6), 5/5 test_mcp_coverage_guardrail PASS, 4/4 test_skill_pack PASS (all 8 SKILL.md <= 11667B), 109/109 MCP adapter PASS (0 forbidden imports), strict MkDocs PASS (0 warnings, 0.68s), module_versions clean, git diff --check d421de8..HEAD exit 0."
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
