"""MCP route, ComfyUI node, skill, and web-endpoint parity guardrails.

Runs in two tiers:
- Pure-stdlib AST & static verification (runs anywhere, including CI and Stop hooks without ComfyUI/torch).
- Live runtime route-registration cross-check (runs automatically under ComfyUI's Python / `node tests/run.mjs`
  when `aiohttp` and `h3_continuity.routes` dependencies are installed; skipped when `H3_GUARDRAIL_AST_ONLY=1`).
"""

from __future__ import annotations

import ast
import json
import os
import re
import sys
import types
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
COVERAGE_PATH = ROOT / "h3_continuity" / "agent_api" / "coverage.json"
EXTENSION_PATH = ROOT / "h3_continuity" / "extension.py"
TIMELINE_ASSETS_PATH = ROOT / "h3_continuity" / "timeline_api" / "assets.py"
TIMELINE_API_DOC_PATH = ROOT / "docs" / "TIMELINE-API.md"
TIMELINE_API_GUIDE_PATH = ROOT / "guide" / "automation" / "api.md"
SKILLS_DIR = ROOT / "skills"
WEB_DIR = ROOT / "web"

TIMELINE_API_V1_PREFIX = "/h3c/api/v1"
DOC_ROUTE_RE = re.compile(r"\b(GET|POST|PUT|DELETE|PATCH)`?\s+`?(/[A-Za-z0-9_{}/-]+)")

VALID_ROUTE_STATUSES = {"mcp_covered", "internal_mcp", "ui_only"}
HTTP_METHODS = {"get", "post", "put", "delete", "patch"}
MIN_REASON_LEN = 15


def _eval_str(node: ast.AST, env: dict[str, str]) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.Name) and node.id in env:
        return env[node.id]
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left = _eval_str(node.left, env)
        right = _eval_str(node.right, env)
        if left is not None and right is not None:
            return left + right
    return None


def _top_level_str_consts(tree: ast.Module) -> dict[str, str]:
    consts: dict[str, str] = {}
    for stmt in tree.body:
        if isinstance(stmt, ast.Assign) and len(stmt.targets) == 1 and isinstance(stmt.targets[0], ast.Name):
            value = _eval_str(stmt.value, consts)
            if value is not None:
                consts[stmt.targets[0].id] = value
    return consts


def _extract_routes_from_file(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    consts = _top_level_str_consts(tree)
    prefix = consts.get("PREFIX", "")
    discovered: set[str] = set()

    def walk(node: ast.AST, env: dict[str, str]) -> None:
        # Handle simple `for var in ('a', 'b', ...):` route loops (e.g. agent_api/routes.py)
        if isinstance(node, ast.For) and isinstance(node.target, ast.Name) and isinstance(node.iter, (ast.Tuple, ast.List)):
            values = [_eval_str(elt, env) for elt in node.iter.elts]
            if values and all(v is not None for v in values):
                for val in values:
                    loop_env = {**env, node.target.id: val}
                    for stmt in node.body:
                        walk(stmt, loop_env)
                return

        # Decorator pattern: @route("get", "/capabilities") or @instance.routes.get("/h3c/...")
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for dec in node.decorator_list:
                if not isinstance(dec, ast.Call):
                    continue
                if isinstance(dec.func, ast.Name) and dec.func.id == "route" and len(dec.args) >= 2:
                    method = _eval_str(dec.args[0], env)
                    route_path = _eval_str(dec.args[1], env)
                    if method and route_path:
                        discovered.add(f"{method.upper()} {prefix + route_path}")
                elif isinstance(dec.func, ast.Attribute) and dec.func.attr in HTTP_METHODS and dec.args:
                    route_path = _eval_str(dec.args[0], env)
                    if route_path and route_path.startswith("/h3c/"):
                        discovered.add(f"{dec.func.attr.upper()} {route_path}")

        # Direct call pattern: routes.post(STATUS_ROUTE)(handler) or instance.routes.post('/h3c/...' + action)(...)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in HTTP_METHODS:
            owner = node.func.value
            owner_name = owner.id if isinstance(owner, ast.Name) else owner.attr if isinstance(owner, ast.Attribute) else ""
            if owner_name == "routes" and node.args:
                route_path = _eval_str(node.args[0], env)
                if route_path and route_path.startswith("/h3c/"):
                    discovered.add(f"{node.func.attr.upper()} {route_path}")

        for child in ast.iter_child_nodes(node):
            walk(child, env)

    walk(tree, consts)
    return discovered


def discover_ast_routes() -> set[str]:
    routes: set[str] = set()
    for rel in (
        "h3_continuity/routes.py",
        "h3_continuity/scene_map.py",
        "h3_continuity/timeline_api/routes.py",
        "h3_continuity/agent_api/routes.py",
    ):
        routes |= _extract_routes_from_file(ROOT / rel)
    return routes


def discover_runtime_routes() -> set[str] | None:
    """Register routes against a fake aiohttp RouteTableDef when ComfyUI deps are present."""
    if os.environ.get("H3_GUARDRAIL_AST_ONLY") == "1":
        return None
    try:
        from aiohttp import web
    except ImportError:
        return None

    fake_server = types.ModuleType("server")

    class _FakePromptServer:
        instance = SimpleNamespace(
            routes=web.RouteTableDef(),
            send_sync=lambda *a, **kw: None,
            add_on_prompt_handler=lambda *a, **kw: None,
        )

    fake_server.PromptServer = _FakePromptServer
    prior_server = sys.modules.get("server")
    sys.modules["server"] = fake_server
    try:
        try:
            import h3_continuity.routes as host_routes
            import h3_continuity.timeline_api.routes as timeline_routes
        except ImportError:
            return None
        with mock.patch.object(timeline_routes, "runtime", return_value=lambda: None):
            ok = host_routes.register()
        if not ok:
            raise AssertionError("h3_continuity.routes.register() returned False with stubbed PromptServer")
        return {
            f"{item.method.upper()} {item.path}"
            for item in _FakePromptServer.instance.routes
            if hasattr(item, "method") and hasattr(item, "path")
        }
    finally:
        if prior_server is None:
            sys.modules.pop("server", None)
        else:
            sys.modules["server"] = prior_server


def discover_ast_nodes() -> set[str]:
    tree = ast.parse(EXTENSION_PATH.read_text(encoding="utf-8"), filename=str(EXTENSION_PATH))
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == "get_node_list":
            for stmt in node.body:
                if isinstance(stmt, ast.Return) and isinstance(stmt.value, ast.List):
                    return {elt.id for elt in stmt.value.elts if isinstance(elt, ast.Name)}
    raise AssertionError("Could not locate get_node_list() return list in h3_continuity/extension.py")


def _normalize_v1_route_path(path: str) -> str:
    clean = path.split("?", 1)[0].rstrip("/")
    if clean.startswith(TIMELINE_API_V1_PREFIX + "/"):
        clean = clean[len(TIMELINE_API_V1_PREFIX):]
    return re.sub(r"\{[^}]+\}", "{}", clean)


def _extract_documented_v1_routes(markdown: str) -> set[tuple[str, str]]:
    found: set[tuple[str, str]] = set()
    for method, raw_path in DOC_ROUTE_RE.findall(markdown):
        clean_path = raw_path.split("?", 1)[0].rstrip("/")
        if clean_path.startswith("/h3c/") and not clean_path.startswith(TIMELINE_API_V1_PREFIX + "/"):
            continue
        found.add((method.upper(), _normalize_v1_route_path(clean_path)))
    return found


def _extract_asset_kinds_from_source(path: Path) -> tuple[str, ...]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name == "ingest":
            for child in ast.walk(node):
                if (
                    isinstance(child, ast.Compare)
                    and isinstance(child.left, ast.Name)
                    and child.left.id == "kind"
                    and len(child.ops) == 1
                    and isinstance(child.ops[0], ast.NotIn)
                    and len(child.comparators) == 1
                    and isinstance(child.comparators[0], (ast.Tuple, ast.List, ast.Set))
                ):
                    kinds = tuple(
                        elt.value
                        for elt in child.comparators[0].elts
                        if isinstance(elt, ast.Constant) and isinstance(elt.value, str)
                    )
                    if kinds:
                        return kinds
    raise AssertionError(f"Could not locate accepted asset kinds in {path}")


def _extract_asset_upload_block(markdown: str) -> str:
    for block in re.split(r"\n\s*\n", markdown):
        if re.search(r"\bPOST`?\s+`?(?:/h3c/api/v1)?/assets\b", block):
            return block
    return ""


def _route_path_matches(web_path: str, registered_paths: set[str]) -> bool:
    clean = web_path.split("?", 1)[0].rstrip("/")
    if not clean:
        return False
    # Exact match or known base-prefix constant (e.g. "/h3c/api/v1", "/h3c/story", "/h3c/prompt")
    if clean in registered_paths or any(p.startswith(clean + "/") for p in registered_paths):
        return True
    # Template literal match: normalize `${...}` segments to a regex matching `{param}` route placeholders
    pattern_parts = [re.escape(part) for part in re.split(r"\$\{[^}]+\}", clean)]
    web_re = re.compile("^" + "[^/]+".join(pattern_parts) + "$")
    for registered in registered_paths:
        # Replace `{param}` placeholders in registered route with a concrete token for regex test
        sample = re.sub(r"\{[^}]+\}", "PLACEHOLDER", registered)
        if web_re.match(sample):
            return True
    return False


class MCPCoverageGuardrailTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.coverage = json.loads(COVERAGE_PATH.read_text(encoding="utf-8"))
        cls.ast_routes = discover_ast_routes()

    def test_every_registered_route_is_classified_in_coverage(self):
        covered_routes = self.coverage.get("routes")
        self.assertIsInstance(
            covered_routes,
            dict,
            "h3_continuity/agent_api/coverage.json must contain a 'routes' classification map",
        )

        missing = sorted(self.ast_routes - set(covered_routes.keys()))
        stale = sorted(set(covered_routes.keys()) - self.ast_routes)
        self.assertEqual(
            missing,
            [],
            "New HTTP route(s) missing from h3_continuity/agent_api/coverage.json "
            "(add MCP coverage or an explicit ui_only exemption with reason): "
            + ", ".join(missing),
        )
        self.assertEqual(
            stale,
            [],
            "Stale HTTP route(s) remain in h3_continuity/agent_api/coverage.json: " + ", ".join(stale),
        )

        for route_key, entry in sorted(covered_routes.items()):
            with self.subTest(route=route_key):
                self.assertIsInstance(entry, dict)
                status = entry.get("status")
                self.assertIn(status, VALID_ROUTE_STATUSES, f"{route_key} has invalid status {status!r}")
                tools = entry.get("tools", [])
                self.assertIsInstance(tools, list)
                for tool in tools:
                    self.assertIsInstance(tool, str)
                    self.assertTrue(tool.startswith("h3_"), f"{route_key} lists non-h3_ tool {tool!r}")

                if status == "mcp_covered":
                    self.assertTrue(
                        len(tools) >= 1,
                        f"{route_key} is marked mcp_covered but lists no h3_* tools",
                    )
                elif status == "ui_only":
                    self.assertEqual(
                        tools,
                        [],
                        f"{route_key} is marked ui_only and must not list MCP tools",
                    )
                    reason = entry.get("reason", "")
                    self.assertIsInstance(reason, str)
                    self.assertGreaterEqual(
                        len(reason.strip()),
                        MIN_REASON_LEN,
                        f"{route_key} is ui_only and requires a concrete reason (>={MIN_REASON_LEN} chars)",
                    )
                elif status == "internal_mcp":
                    reason = entry.get("reason", "")
                    self.assertIsInstance(reason, str)
                    self.assertTrue(reason.strip(), f"{route_key} is internal_mcp and needs a brief reason")

    def test_runtime_route_registration_matches_ast_extractor(self):
        runtime_routes = discover_runtime_routes()
        if runtime_routes is None:
            self.skipTest("ComfyUI runtime route dependencies not installed or H3_GUARDRAIL_AST_ONLY=1")
        self.assertEqual(
            runtime_routes,
            self.ast_routes,
            "AST route extractor drifted from h3_continuity.routes.register(); update discover_ast_routes()",
        )

    def test_every_comfyui_node_is_listed_in_coverage(self):
        actual_nodes = discover_ast_nodes()
        coverage_nodes = set(self.coverage.get("nodes", []))
        self.assertEqual(
            len(self.coverage.get("nodes", [])),
            len(coverage_nodes),
            "Duplicate node names in coverage.json['nodes']",
        )
        missing = sorted(actual_nodes - coverage_nodes)
        stale = sorted(coverage_nodes - actual_nodes)
        self.assertEqual(
            missing,
            [],
            "ComfyUI node(s) in h3_continuity/extension.py missing from coverage.json['nodes']: " + ", ".join(missing),
        )
        self.assertEqual(
            stale,
            [],
            "Stale ComfyUI node(s) in coverage.json['nodes']: " + ", ".join(stale),
        )

    def test_every_shipped_skill_is_listed_in_coverage(self):
        actual_skills = {path.parent.name for path in SKILLS_DIR.glob("*/SKILL.md")}
        coverage_skills = set(self.coverage.get("skills", []))
        self.assertEqual(
            coverage_skills,
            actual_skills,
            "coverage.json['skills'] must exactly match skills/*/SKILL.md",
        )

    def test_web_h3c_endpoint_literals_resolve_to_registered_routes(self):
        registered_paths = {route.split(" ", 1)[1] for route in self.ast_routes}
        pat = re.compile(r'(["\'`])(/h3c/[A-Za-z0-9_/${}().,?=&%-]+?)\1')
        unresolved: list[str] = []
        for path in sorted(WEB_DIR.rglob("*")):
            if path.suffix not in (".mjs", ".js") or not path.is_file():
                continue
            text = path.read_text(encoding="utf-8", errors="replace")
            for match in pat.finditer(text):
                literal = match.group(2)
                if not _route_path_matches(literal, registered_paths):
                    unresolved.append(f"{path.relative_to(ROOT).as_posix()}: {literal}")
        self.assertEqual(
            unresolved,
            [],
            "Web UI references /h3c/ endpoint(s) not registered by backend: " + "; ".join(unresolved),
        )

    def test_timeline_api_v1_routes_and_asset_kinds_documented_in_docs_and_guide(self):
        covered_routes = self.coverage.get("routes", {})
        v1_routes = sorted(
            route
            for route in covered_routes
            if route.split(" ", 1)[1].startswith(TIMELINE_API_V1_PREFIX + "/")
        )
        self.assertGreater(
            len(v1_routes),
            0,
            "coverage.json['routes'] must include /h3c/api/v1/* endpoints",
        )

        expected_asset_kinds = _extract_asset_kinds_from_source(TIMELINE_ASSETS_PATH)
        self.assertGreater(
            len(expected_asset_kinds),
            0,
            "h3_continuity/timeline_api/assets.py must define accepted asset kinds",
        )

        for doc_path in (TIMELINE_API_DOC_PATH, TIMELINE_API_GUIDE_PATH):
            rel = doc_path.relative_to(ROOT).as_posix()
            with self.subTest(doc=rel):
                self.assertTrue(doc_path.is_file(), f"Missing Timeline API documentation file: {rel}")
                text = doc_path.read_text(encoding="utf-8")
                documented = _extract_documented_v1_routes(text)

                missing_routes = []
                for route in v1_routes:
                    method, route_path = route.split(" ", 1)
                    normalized = (method.upper(), _normalize_v1_route_path(route_path))
                    if normalized not in documented:
                        missing_routes.append(route)

                self.assertEqual(
                    missing_routes,
                    [],
                    f"Timeline API v1 route(s) missing from {rel}: " + ", ".join(missing_routes),
                )

                asset_block = _extract_asset_upload_block(text)
                self.assertTrue(
                    asset_block,
                    f"Could not locate POST /h3c/api/v1/assets upload documentation in {rel}",
                )
                missing_kinds = [
                    kind for kind in expected_asset_kinds if f"`{kind}`" not in asset_block
                ]
                self.assertEqual(
                    missing_kinds,
                    [],
                    f"Asset kind(s) from h3_continuity/timeline_api/assets.py missing from {rel}: "
                    + ", ".join(missing_kinds),
                )


if __name__ == "__main__":
    unittest.main()
