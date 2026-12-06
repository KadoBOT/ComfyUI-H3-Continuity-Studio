---
name: h3-mcp-parity
description: >-
  Use when adding, modifying, renaming, or removing any ComfyUI-H3-Continuity-Studio
  HTTP route in h3_continuity/, ComfyUI node in h3_continuity/extension.py,
  user-facing UI capability in web/, or MCP tool/resource/prompt in mcp_adapter/.
  Enforces MCP parity, coverage.json classification, docs/skills sync, and parity tests.
---

# H3 Continuity Studio — MCP & Docs Parity Runbook

Follow this runbook whenever a change touches backend HTTP routes, ComfyUI nodes, Studio UI capabilities, or `mcp_adapter/`.

## 1. Classify Every Route & Node in `h3_continuity/agent_api/coverage.json`

1. **HTTP Routes (`routes` map)**: Every route registered by `h3_continuity/routes.py`, `h3_continuity/scene_map.py`, `h3_continuity/timeline_api/routes.py`, or `h3_continuity/agent_api/routes.py` MUST have an entry keyed by `"METHOD /path"` (for example, `"POST /h3c/timeline/flatten"`):
   - `"status": "mcp_covered"` — requires non-empty `"tools": ["h3_..."]` matching tools registered in `mcp_adapter`.
   - `"status": "internal_mcp"` — host support endpoint consumed internally by the MCP adapter (e.g. `/h3c/agent/*`, `/h3c/timeline/prepare`, `/h3c/story/job`); list `"tools"` if directly surfaced or `[]` if infrastructure-only, plus a brief `"reason"`.
   - `"status": "ui_only"` — intentionally NOT exposed via MCP; requires `"tools": []` and a concrete `"reason"` (>= 15 chars) explaining why (e.g. secret API-key storage, legacy one-shot migration).
2. **ComfyUI Nodes (`nodes` list)**: Keep `coverage.json["nodes"]` in exact 1-to-1 match with `H3ContinuityExtension.get_node_list()` in `h3_continuity/extension.py`.
3. **Features & Skills (`features`, `skills`)**: Keep `skills` aligned with `skills/*/SKILL.md` and update `features` when introducing a major capability group.

## 2. Expose Capabilities Cleanly in `mcp_adapter/`

When adding or changing a capability (unless genuinely `ui_only`):

1. Add or update a typed tool in the matching module under `mcp_adapter/src/h3c_mcp/tools/` using the `@studio_tool(name=..., annotations=..., routes=[...])` registry decorator.
2. **Typing & ergonomics**:
   - Use explicit typed Pydantic/Python parameters and `Literal[...]` enums — avoid opaque `arguments_json` blobs.
   - Never require a dummy `target` on host-global operations.
   - Set accurate `ToolAnnotations` (`read_only_hint`, `destructive_hint`, `idempotent_hint`, `open_world_hint`).
   - Return structured JSON objects directly (keep `document_json` / `workflow_json` strings only for whole-document round-trips where `uint64` seeds must stay lossless).
   - Declare every `"METHOD /path"` the tool invokes in its `@studio_tool(..., routes=[...])` metadata so automated parity tests can cross-check it against `coverage.json`.
   - Keep `mcp_adapter/` free of ComfyUI/PyTorch imports and keep `create_server()` resilient when ComfyUI is offline.
3. Add unit/integration tests under `mcp_adapter/tests/` (and host tests under `tests/` if backend routes changed).

## 3. Sync Documentation & Shipped End-User Skills

Whenever any `h3_*` tool name, `Literal[...]` action/mode, parameter, or Studio capability changes:

1. **`docs/MCP.md`** (host reference served as `h3c://docs/MCP.md`):
   - Every registered `h3_*` tool MUST be documented in `docs/MCP.md`, and no removed/renamed tool names may remain.
   - Every `Literal[...]` action/mode enum value on a tool MUST be documented in that tool's section/table.
2. **`guide/automation/mcp.md`** (published MkDocs user guide):
   - Update the tool catalog summary so every registered `h3_*` tool is listed and no stale tool names remain.
   - Update installation/client snippets if CLI flags, env vars, or supported clients changed.
3. **`skills/h3-continuity-*/SKILL.md`** (shipped end-user skill pack):
   - Update any skill that guides agents on the affected feature so it names current `h3_*` tools and valid `h3c://` URIs.
   - Never add contributor/dev skills to `skills/` (they belong in `.agents/skills/`).

## 4. Verify Before Finishing

Run all applicable checks and confirm zero failures:

```sh
# 1. Host route/node/web parity guardrail (runs fast even without ComfyUI)
python -m unittest discover -s tests -t . -p test_mcp_coverage_guardrail.py -v

# 2. Full web JS + host Python suite (requires Node + ComfyUI Python or $H3_PYTHON)
node tests/run.mjs

# 3. MCP adapter suite + bidirectional tool/coverage/docs parity
uv run --project mcp_adapter python -m unittest discover -s mcp_adapter/tests -t mcp_adapter -v

# 4. Strict MkDocs build (whenever guide/ or mkdocs.yml changed)
uv run --with-requirements requirements-docs.txt python -m mkdocs build --strict --site-dir .tmp/site
```
