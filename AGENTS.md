# H3 Continuity Studio — Contributor & Agent Rules

## Mandatory: MCP, Coverage & Docs Parity

Whenever you add, modify, rename, or remove any of the following in this repository:
- Any HTTP route in `h3_continuity/` (`routes.py`, `scene_map.py`, `timeline_api/routes.py`, `agent_api/routes.py`, or a new route module)
- Any ComfyUI node in `h3_continuity/extension.py`
- Any user-facing Studio UI feature or workflow in `web/`
- Any MCP tool, parameter, annotation, resource, or prompt in `mcp_adapter/`

You **MUST** read and follow [`.agents/skills/h3-mcp-parity/SKILL.md`](.agents/skills/h3-mcp-parity/SKILL.md) before completing your task:

1. **Maintain MCP parity**: Expose every new user-facing capability as a typed `@studio_tool` in `mcp_adapter/src/h3c_mcp/tools/` (with accurate `ToolAnnotations` and declared `routes`), **or** classify the route in `h3_continuity/agent_api/coverage.json` as `ui_only` (with a specific reason) or `internal_mcp`.
2. **Maintain node & skill coverage**: Add/remove ComfyUI nodes in `h3_continuity/agent_api/coverage.json` whenever `h3_continuity/extension.py` changes. Keep `skills/` strictly for the shipped end-user Studio skill pack served over `/h3c/agent/catalog` — put contributor/dev skills in `.agents/skills/`.
3. **Keep docs & end-user skills in sync**: Update `docs/MCP.md`, `guide/automation/mcp.md`, and any affected `skills/h3-continuity-*/SKILL.md` whenever MCP tools, actions, parameters, or Studio capabilities change.
4. **Preserve adapter isolation**: Never import ComfyUI, `torch`, `folder_paths`, or `av` inside `mcp_adapter/`. Keep `h3c-mcp` startup resilient when ComfyUI is offline.

## Required Verification Commands

Run the matching suites before finishing:

```sh
# Web/JS modules + host Python suite (includes MCP route/node coverage guardrails)
node tests/run.mjs

# Standalone MCP adapter + bidirectional tool/doc parity tests
uv run --project mcp_adapter python -m unittest discover -s mcp_adapter/tests -t mcp_adapter -v

# Strict user-guide build (required whenever guide/ or mkdocs.yml changes)
uv run --with-requirements requirements-docs.txt python -m mkdocs build --strict --site-dir .tmp/site
```

For fast local guardrail feedback without ComfyUI's Python:

```sh
python -m unittest discover -s tests -t . -p test_mcp_coverage_guardrail.py -v
uv run --project mcp_adapter python -m unittest discover -s mcp_adapter/tests -t mcp_adapter -p test_documentation.py -v
```
