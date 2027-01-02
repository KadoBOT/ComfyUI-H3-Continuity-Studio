"""Bidirectional parity tests between the live MCP server registry, coverage.json, docs, and shipped skills."""

from __future__ import annotations

import json
import re
import types
import typing
import unittest
from pathlib import Path

import anyio

from h3c_mcp.server import create_server
from h3c_mcp.tools import StudioTools, TimelineOperation, get_all_mapped_routes, get_tool_definitions
from h3c_mcp.transport import StudioError

ROOT = Path(__file__).resolve().parents[2]
COVERAGE_PATH = ROOT / "h3_continuity" / "agent_api" / "coverage.json"
GUIDE_PATH = ROOT / "guide" / "automation" / "mcp.md"
REFERENCE_PATH = ROOT / "docs" / "MCP.md"
README_PATH = ROOT / "README.md"
SKILLS_DIR = ROOT / "skills"

TOOL_RE = re.compile(r"`(h3_[a-z][a-z0-9_]*)`")
URI_RE = re.compile(r"h3c://(docs|examples)/([A-Za-z0-9_][A-Za-z0-9_.-]*)")


class _OfflineClient:
    """Stub client simulating an offline ComfyUI host for pure registry introspection."""

    def json(self, path, **kwargs):
        raise StudioError("Offline test client", code="connection_error", path=path)

    def bytes(self, path, **kwargs):
        raise StudioError("Offline test client", code="connection_error", path=path)

    def close(self):
        return None


def _extract_literals(annotation) -> list[str]:
    origin = typing.get_origin(annotation)
    if origin is typing.Literal:
        return [str(v) for v in typing.get_args(annotation)]
    if origin in (typing.Union, types.UnionType):
        values: list[str] = []
        for arm in typing.get_args(annotation):
            values.extend(_extract_literals(arm))
        return values
    return []


def _tool_literal_enums(func) -> dict[str, list[str]]:
    hints = typing.get_type_hints(func)
    result: dict[str, list[str]] = {}
    for param, ann in hints.items():
        if param in ("self", "ctx", "return"):
            continue
        vals = _extract_literals(ann)
        if vals:
            result[param] = vals
    return result


def _extract_tool_section(markdown: str, tool_name: str) -> str:
    """Extract the dedicated heading section for `tool_name`, falling back to lines mentioning it."""
    heading_re = re.compile(rf"^(#{{2,4}})\s+`?{re.escape(tool_name)}`?(?:\s|$)", re.MULTILINE)
    match = heading_re.search(markdown)
    if match:
        level = len(match.group(1))
        start = match.start()
        next_heading = re.search(rf"^#{{1,{level}}}\s+", markdown[match.end():], re.MULTILINE)
        end = match.end() + next_heading.start() if next_heading else len(markdown)
        return markdown[start:end]
    # Fallback: table row or paragraph lines mentioning `tool_name`
    lines = [line for line in markdown.splitlines() if f"`{tool_name}`" in line]
    return "\n".join(lines)


class DocumentationTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.coverage = json.loads(COVERAGE_PATH.read_text(encoding="utf-8"))
        cls.definitions = get_tool_definitions()
        cls.mapped_routes = get_all_mapped_routes()
        cls.server = create_server(_OfflineClient())
        cls.server_tools = {tool.name for tool in anyio.run(cls.server.list_tools)}
        cls.server_prompts = {prompt.name for prompt in anyio.run(cls.server.list_prompts)}

    def test_server_and_registry_tool_parity(self):
        registry_tools = set(self.definitions.keys())
        bound_tools = set(StudioTools(_OfflineClient(), None).tool_specs().keys())
        self.assertEqual(
            self.server_tools,
            registry_tools,
            "Tools registered on create_server() must exactly match get_tool_definitions()",
        )
        self.assertEqual(
            bound_tools,
            registry_tools,
            "StudioTools.tool_specs() must exactly match get_tool_definitions()",
        )
        self.assertGreater(len(self.server_tools), 0)
        for name, defn in sorted(self.definitions.items()):
            self.assertTrue(name.startswith("h3_"), name)
            self.assertTrue(
                len(defn.routes) > 0,
                f"@studio_tool {name} must declare its mapped HTTP route(s) via routes=[...]",
            )
        self.assertGreater(len(self.server_prompts), 0, "MCP server must expose starter MCP prompts")

    def test_coverage_json_bidirectional_tool_and_route_parity(self):
        registry_tools = set(self.definitions.keys())

        # 1. Features bidirectional tool coverage
        feature_tools: set[str] = set()
        for feat_name, feature in self.coverage.get("features", {}).items():
            tools = set(feature.get("tools", []))
            unknown = sorted(tools - registry_tools)
            self.assertEqual(
                unknown,
                [],
                f"coverage.json features[{feat_name!r}] references unknown tool(s): {', '.join(unknown)}",
            )
            feature_tools |= tools

        missing_from_features = sorted(registry_tools - feature_tools)
        self.assertEqual(
            missing_from_features,
            [],
            "Registered MCP tool(s) missing from coverage.json['features']: " + ", ".join(missing_from_features),
        )

        # 2. Routes bidirectional parity with @studio_tool(..., routes=[...])
        routes_map = self.coverage.get("routes")
        self.assertIsInstance(routes_map, dict, "coverage.json must contain a 'routes' map")

        adapter_by_route: dict[str, set[str]] = {}
        for tool_name, defn in self.definitions.items():
            for route in defn.routes:
                if " /h3c/" in route:
                    adapter_by_route.setdefault(route, set()).add(tool_name)

        # Every /h3c/* route declared by any @studio_tool must be mcp_covered in coverage.json
        for route, tools in sorted(adapter_by_route.items()):
            self.assertIn(
                route,
                routes_map,
                f"Adapter @studio_tool declares route {route!r} missing from coverage.json['routes']",
            )
            entry = routes_map[route]
            self.assertEqual(
                entry.get("status"),
                "mcp_covered",
                f"Route {route!r} is declared by adapter tools {sorted(tools)} but marked {entry.get('status')!r} in coverage.json",
            )
            self.assertEqual(
                set(entry.get("tools", [])),
                tools,
                f"coverage.json['routes'][{route!r}]['tools'] drifted from @studio_tool declarations",
            )

        # Every mcp_covered route in coverage.json must actually be declared by those adapter tools
        for route, entry in sorted(routes_map.items()):
            status = entry.get("status")
            listed_tools = set(entry.get("tools", []))
            unknown = sorted(listed_tools - registry_tools)
            self.assertEqual(
                unknown,
                [],
                f"coverage.json['routes'][{route!r}] lists unknown tool(s): {', '.join(unknown)}",
            )
            if status == "mcp_covered":
                self.assertIn(
                    route,
                    adapter_by_route,
                    f"coverage.json marks {route!r} as mcp_covered, but no @studio_tool declares it",
                )
                self.assertEqual(
                    listed_tools,
                    adapter_by_route[route],
                    f"coverage.json['routes'][{route!r}]['tools'] does not match @studio_tool declarations",
                )
            elif status == "ui_only":
                self.assertNotIn(
                    route,
                    adapter_by_route,
                    f"Route {route!r} is marked ui_only in coverage.json yet declared by adapter tools",
                )

    def test_mcp_reference_doc_bidirectional_tool_prompt_and_enum_parity(self):
        self.assertTrue(REFERENCE_PATH.is_file(), "Host must serve docs/MCP.md")
        text = REFERENCE_PATH.read_text(encoding="utf-8")
        documented_tools = set(TOOL_RE.findall(text))

        missing_docs = sorted(self.server_tools - documented_tools)
        stale_docs = sorted(documented_tools - self.server_tools)
        self.assertEqual(
            missing_docs,
            [],
            "Registered MCP tool(s) missing from docs/MCP.md: " + ", ".join(missing_docs),
        )
        self.assertEqual(
            stale_docs,
            [],
            "Stale/unknown MCP tool name(s) in docs/MCP.md: " + ", ".join(stale_docs),
        )

        # Every MCP Prompt must be documented in docs/MCP.md
        for prompt_name in sorted(self.server_prompts):
            self.assertIn(
                f"`{prompt_name}`",
                text,
                f"Registered MCP prompt `{prompt_name}` must be documented in docs/MCP.md",
            )

        # Every Literal[...] enum value on every tool must be documented in that tool's section
        for tool_name, defn in sorted(self.definitions.items()):
            enums = _tool_literal_enums(defn.func)
            if not enums:
                continue
            section = _extract_tool_section(text, tool_name)
            self.assertTrue(
                section.strip(),
                f"Could not locate documentation section or row for `{tool_name}` in docs/MCP.md",
            )
            for param, values in sorted(enums.items()):
                for val in values:
                    self.assertRegex(
                        section,
                        rf"(?<![A-Za-z0-9_]){re.escape(val)}(?![A-Za-z0-9_])",
                        f"docs/MCP.md section for `{tool_name}` is missing Literal value {val!r} for parameter `{param}`",
                    )

        # Every TimelineOperation.op Literal value must be documented in docs/MCP.md's h3_timeline_edit section
        edit_section = _extract_tool_section(text, "h3_timeline_edit")
        op_literals = _extract_literals(typing.get_type_hints(TimelineOperation)["op"])
        for op_name in op_literals:
            self.assertRegex(
                edit_section,
                rf"(?<![A-Za-z0-9_]){re.escape(op_name)}(?![A-Za-z0-9_])",
                f"docs/MCP.md section for `h3_timeline_edit` is missing TimelineOperation.op {op_name!r}",
            )

    def test_published_guide_bidirectional_tool_parity(self):
        self.assertTrue(GUIDE_PATH.is_file(), "Installation and tool catalog must be published in guide/automation/mcp.md")
        text = GUIDE_PATH.read_text(encoding="utf-8")
        documented_tools = set(TOOL_RE.findall(text))

        missing_docs = sorted(self.server_tools - documented_tools)
        stale_docs = sorted(documented_tools - self.server_tools)
        self.assertEqual(
            missing_docs,
            [],
            "Registered MCP tool(s) missing from guide/automation/mcp.md: " + ", ".join(missing_docs),
        )
        self.assertEqual(
            stale_docs,
            [],
            "Stale/unknown MCP tool name(s) in guide/automation/mcp.md: " + ", ".join(stale_docs),
        )

    def test_shipped_skills_and_all_guidance_uris_resolve(self):
        skill_paths = sorted(SKILLS_DIR.glob("h3-continuity-*/SKILL.md"))
        self.assertGreater(len(skill_paths), 0, "Expected shipped h3-continuity-* skills")
        skill_tools_covered: set[str] = set()
        paths = sorted(SKILLS_DIR.glob("*/SKILL.md")) + [GUIDE_PATH, REFERENCE_PATH]
        for path in paths:
            text = path.read_text(encoding="utf-8")
            rel = path.relative_to(ROOT).as_posix()
            found_tools = set(TOOL_RE.findall(text))
            if path in skill_paths:
                skill_tools_covered |= found_tools
            unknown_tools = sorted(found_tools - self.server_tools)
            self.assertEqual(
                unknown_tools,
                [],
                f"{rel} references unknown/retired MCP tool(s): {', '.join(unknown_tools)}",
            )
            for directory, filename in URI_RE.findall(text):
                self.assertTrue(
                    (ROOT / directory / filename).is_file(),
                    f"{rel} references missing resource h3c://{directory}/{filename}",
                )

        missing_from_skills = sorted(self.server_tools - skill_tools_covered)
        self.assertEqual(
            missing_from_skills,
            [],
            "Registered MCP tool(s) missing from all skills/h3-continuity-*/SKILL.md files: "
            + ", ".join(missing_from_skills),
        )

    def test_readme_and_mcp_doc_headline_counts_match_live_registry(self):
        expected_tools = len(self.server_tools)
        expected_routes = len(self.coverage.get("routes", {}))

        readme_text = README_PATH.read_text(encoding="utf-8")
        readme_tool_matches = [
            int(m.group(1))
            for m in re.finditer(r"\*\*(\d+)\s+`h3_\*`\s+MCP tools\*\*", readme_text)
        ]
        self.assertTrue(
            readme_tool_matches,
            "README.md must state the headline `h3_*` MCP tool count",
        )
        for count in readme_tool_matches:
            self.assertEqual(
                count,
                expected_tools,
                f"README.md cites {count} `h3_*` MCP tools, but live registry has {expected_tools}",
            )

        mcp_text = REFERENCE_PATH.read_text(encoding="utf-8")
        catalog_match = re.search(r"^##\s+Tool catalog\s+\((\d+)\s+tools\)\s*$", mcp_text, re.MULTILINE)
        self.assertIsNotNone(catalog_match, "docs/MCP.md must include '## Tool catalog (<N> tools)'")
        assert catalog_match is not None
        self.assertEqual(
            int(catalog_match.group(1)),
            expected_tools,
            f"docs/MCP.md Tool catalog heading cites {catalog_match.group(1)} tools, expected {expected_tools}",
        )

        guide_text = GUIDE_PATH.read_text(encoding="utf-8")
        guide_ref_match = re.search(r"^##\s+Tool reference\s+\((\d+)\s+tools\)\s*$", guide_text, re.MULTILINE)
        self.assertIsNotNone(
            guide_ref_match,
            "guide/automation/mcp.md must include '## Tool reference (<N> tools)'",
        )
        assert guide_ref_match is not None
        self.assertEqual(
            int(guide_ref_match.group(1)),
            expected_tools,
            f"guide/automation/mcp.md Tool reference heading cites {guide_ref_match.group(1)} tools, expected {expected_tools}",
        )

        route_match = re.search(r"all\s+(\d+)\s+HTTP routes", mcp_text)
        self.assertIsNotNone(route_match, "docs/MCP.md must cite the total HTTP route count")
        assert route_match is not None
        self.assertEqual(
            int(route_match.group(1)),
            expected_routes,
            f"docs/MCP.md cites {route_match.group(1)} HTTP routes, but coverage.json classifies {expected_routes}",
        )

        for label, pattern in (
            ("Verification evidence stdio tools", r"Real stdio tools \((\d+)\)"),
            ("Verification evidence Antigravity tools", r"serves all (\d+) tools"),
        ):
            match = re.search(pattern, mcp_text)
            self.assertIsNotNone(match, f"docs/MCP.md missing {label!r} count")
            assert match is not None
            self.assertEqual(
                int(match.group(1)),
                expected_tools,
                f"docs/MCP.md {label} cites {match.group(1)} tools, expected {expected_tools}",
            )

    def test_author_story_prompt_enforces_prompt_spec_and_camera_isolation(self):
        result = anyio.run(
            self.server.get_prompt,
            "author_story",
            {"premise": "Neon rain chase", "target_seconds": 24},
        )
        text = "\n".join(
            getattr(msg.content, "text", str(msg.content))
            for msg in result.messages
        )
        for required in (
            'prompt_detail',
            'advanced',
            'set_prompt_spec',
            'patch_prompt_spec',
            'composition',
            'camera_chain',
            'prompt_warnings',
            'summary_camera_leak',
            'non_camera_field_camera_leak',
            'h3_prompt_fields',
        ):
            self.assertIn(required, text, f"author_story prompt missing {required!r}")


if __name__ == "__main__":
    unittest.main()
