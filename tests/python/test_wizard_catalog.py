"""Parity and link-integrity tests for the GitHub Pages Feature Wizard catalog."""

from __future__ import annotations

import ast
import json
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
GUIDE_DIR = ROOT / "guide"
WIZARD_DIR = GUIDE_DIR / "assets" / "wizard"
CATALOG_PATH = WIZARD_DIR / "catalog.json"
EXTENSION_PATH = ROOT / "h3_continuity" / "extension.py"
COVERAGE_PATH = ROOT / "h3_continuity" / "agent_api" / "coverage.json"
MCP_TOOLS_DIR = ROOT / "mcp_adapter" / "src" / "h3c_mcp" / "tools"


def _extract_extension_nodes() -> list[str]:
    tree = ast.parse(EXTENSION_PATH.read_text(encoding="utf-8"), filename=str(EXTENSION_PATH))
    for node in tree.body:
        if isinstance(node, ast.ClassDef) and node.name == "H3ContinuityExtension":
            for item in node.body:
                if isinstance(item, ast.AsyncFunctionDef) and item.name == "get_node_list":
                    for stmt in item.body:
                        if isinstance(stmt, ast.Return) and isinstance(stmt.value, ast.List):
                            return [elt.id for elt in stmt.value.elts if isinstance(elt, ast.Name)]
    raise AssertionError("Could not parse H3ContinuityExtension.get_node_list()")


def _extract_mcp_tools() -> dict[str, dict]:
    tools: dict[str, dict] = {}
    for py_path in sorted(MCP_TOOLS_DIR.glob("*.py")):
        if py_path.name in ("__init__.py", "registry.py"):
            continue
        tree = ast.parse(py_path.read_text(encoding="utf-8"), filename=str(py_path))
        for cls in tree.body:
            if not isinstance(cls, ast.ClassDef):
                continue
            for fn in cls.body:
                if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    continue
                for dec in fn.decorator_list:
                    if not isinstance(dec, ast.Call):
                        continue
                    if isinstance(dec.func, ast.Name) and dec.func.id == "studio_tool":
                        tool_name = None
                        if dec.args and isinstance(dec.args[0], ast.Constant) and isinstance(dec.args[0].value, str):
                            tool_name = dec.args[0].value
                        for kw in dec.keywords:
                            if kw.arg == "name" and isinstance(kw.value, ast.Constant) and isinstance(kw.value.value, str):
                                tool_name = kw.value.value
                        if tool_name:
                            tools[tool_name] = {"file": py_path.name}
    return tools


def _collect_relative_guide_urls(obj: object) -> list[str]:
    urls: list[str] = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k in ("guide_url", "url", "docs_url") and isinstance(v, str) and not v.startswith(("http://", "https://")):
                urls.append(v)
            else:
                urls.extend(_collect_relative_guide_urls(v))
    elif isinstance(obj, list):
        for item in obj:
            urls.extend(_collect_relative_guide_urls(item))
    return urls


def _resolve_guide_markdown(rel_url: str) -> tuple[Path, str]:
    """Resolve a URL relative to `guide/wizard/` (e.g. `../build/timeline/#foo`) to its `.md` source."""
    path_part, _, fragment = rel_url.partition("#")
    # wizard.md renders at /wizard/index.html, so ../foo/bar/ -> guide/foo/bar.md or guide/foo/bar/index.md
    clean = path_part.lstrip("./")
    if path_part.startswith("../"):
        clean = path_part[3:]
    clean = clean.rstrip("/")
    if not clean:
        return GUIDE_DIR / "index.md", fragment
    direct_md = GUIDE_DIR / f"{clean}.md"
    if direct_md.is_file():
        return direct_md, fragment
    index_md = GUIDE_DIR / clean / "index.md"
    return index_md, fragment


def _slugify_heading(text: str) -> str:
    # Strip explicit `{ #id }` attr_list suffix if present
    explicit = re.search(r"\{\s*#([A-Za-z0-9_-]+)\s*\}", text)
    if explicit:
        return explicit.group(1)
    cleaned = re.sub(r"`([^`]*)`", r"\1", text)
    cleaned = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", cleaned)
    cleaned = cleaned.strip().lower()
    cleaned = re.sub(r"[^\w\s-]", "", cleaned)
    cleaned = re.sub(r"[\s_]+", "-", cleaned).strip("-")
    return cleaned


class WizardCatalogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.catalog = json.loads(CATALOG_PATH.read_text(encoding="utf-8"))
        cls.coverage = json.loads(COVERAGE_PATH.read_text(encoding="utf-8"))
        cls.extension_nodes = _extract_extension_nodes()
        cls.mcp_tools = _extract_mcp_tools()

    def test_29_nodes_exact_parity(self) -> None:
        self.assertEqual(len(self.extension_nodes), 29)
        catalog_nodes = self.catalog["nodes"]
        self.assertEqual(len(catalog_nodes), 29)
        self.assertEqual(
            {n["id"] for n in catalog_nodes},
            set(self.extension_nodes),
            "Wizard catalog nodes must match H3ContinuityExtension.get_node_list() 1:1",
        )
        valid_stages = {s["id"] for s in self.catalog["stages"] if s["id"] != "all"}
        for node in catalog_nodes:
            self.assertTrue(node["display_name"], node["id"])
            self.assertIn(node["stage"], valid_stages, node["id"])
            self.assertTrue(node["role"], node["id"])
            self.assertTrue(node["description"], node["id"])
            self.assertTrue(node["when_to_use"], node["id"])
            self.assertTrue(node["when_to_skip"], node["id"])
            self.assertTrue(node["guide_url"].startswith("../"), node["id"])

    def test_82_mcp_tools_exact_parity(self) -> None:
        self.assertEqual(len(self.mcp_tools), 82)
        catalog_tools = self.catalog["tools"]
        self.assertEqual(len(catalog_tools), 82)
        self.assertEqual(
            {t["name"] for t in catalog_tools},
            set(self.mcp_tools.keys()),
            "Wizard catalog tools must match all @studio_tool definitions in mcp_adapter 1:1",
        )
        valid_cats = {c["id"] for c in self.catalog["tool_categories"]}
        for tool in catalog_tools:
            self.assertIn(tool["category"], valid_cats, tool["name"])
            self.assertTrue(tool["description"], tool["name"])
            self.assertGreater(len(tool["routes"]), 0, tool["name"])

    def test_coverage_and_reference_workflow_metadata(self) -> None:
        self.assertEqual(self.catalog["coverage"]["skills"], self.coverage["skills"])
        self.assertEqual(self.catalog["coverage"]["route_count"], len(self.coverage["routes"]))
        self.assertEqual(self.catalog["coverage"]["features"], self.coverage["features"])
        self.assertIn("clip_retiming", self.catalog["coverage"]["features"])
        self.assertIn("identity_consistency", self.catalog["coverage"]["features"])
        self.assertEqual(
            self.catalog["reference_workflow"]["path"],
            "examples/h3c_reference_all_nodes_studio.json",
        )

    def test_guided_cross_references_are_valid(self) -> None:
        node_ids = {n["id"] for n in self.catalog["nodes"]}
        tool_names = {t["name"] for t in self.catalog["tools"]}
        for goal in self.catalog["guided"]["goals"]:
            for nid in goal["nodes"]:
                self.assertIn(nid, node_ids, f"Goal {goal['id']} references unknown node {nid}")
            for tname in goal["tools"]:
                self.assertIn(tname, tool_names, f"Goal {goal['id']} references unknown tool {tname}")
        for addon in self.catalog["guided"]["addons"]:
            for nid in addon["nodes"]:
                self.assertIn(nid, node_ids, f"Addon {addon['id']} references unknown node {nid}")
            for tname in addon["tools"]:
                self.assertIn(tname, tool_names, f"Addon {addon['id']} references unknown tool {tname}")

    def test_all_referenced_guide_links_exist_with_valid_anchors(self) -> None:
        urls = _collect_relative_guide_urls(self.catalog)
        self.assertGreater(len(urls), 30)
        for url in urls:
            md_path, fragment = _resolve_guide_markdown(url)
            self.assertTrue(md_path.is_file(), f"Missing guide markdown for link {url!r} -> {md_path}")
            if fragment:
                text = md_path.read_text(encoding="utf-8")
                headings = [
                    _slugify_heading(line.lstrip("#").strip())
                    for line in text.splitlines()
                    if re.match(r"^#{1,6}\s+", line)
                ]
                self.assertIn(
                    fragment,
                    headings,
                    f"Missing heading anchor #{fragment} in {md_path} for {url!r}",
                )

    def test_no_canvas_references(self) -> None:
        iface_ids = {i["id"] for i in self.catalog["guided"]["interfaces"]}
        self.assertNotIn("canvas", iface_ids)
        view_ids = {v["id"] for v in self.catalog["matrix"]["views"]}
        self.assertNotIn("canvas", view_ids)
        for goal in self.catalog["guided"]["goals"]:
            self.assertNotEqual(goal["recommended_view"], "canvas", goal["id"])
            self.assertIn(goal["recommended_view"], iface_ids, goal["id"])
        for scen in self.catalog["matrix"]["scenarios"]:
            self.assertNotEqual(scen["view"], "canvas", scen["id"])
            self.assertIn(scen["view"], view_ids, scen["id"])
        for url in _collect_relative_guide_urls(self.catalog):
            self.assertNotIn("canvas", url.lower(), f"Canvas guide URL must not exist: {url}")
        for wizard_file in (
            CATALOG_PATH,
            WIZARD_DIR / "wizard.js",
            WIZARD_DIR / "wizard.css",
            GUIDE_DIR / "wizard.md",
        ):
            self.assertNotIn(
                "canvas",
                wizard_file.read_text(encoding="utf-8").lower(),
                f"Unexpected Canvas reference in {wizard_file}",
            )

    def test_wizard_integration_files_present(self) -> None:
        wizard_md = (GUIDE_DIR / "wizard.md").read_text(encoding="utf-8")
        self.assertIn('id="h3-wizard-root"', wizard_md)
        self.assertIn("../assets/wizard/wizard.css", wizard_md)
        self.assertIn("../assets/wizard/wizard.js", wizard_md)
        self.assertTrue((WIZARD_DIR / "wizard.css").is_file())
        self.assertTrue((WIZARD_DIR / "wizard.js").is_file())
        self.assertIn("Feature Wizard: wizard.md", (ROOT / "mkdocs.yml").read_text(encoding="utf-8"))
        self.assertIn("(wizard.md)", (GUIDE_DIR / "index.md").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
