"""Automated AST architecture guardrails for ``h3_continuity/``.

Enforces:
1. Zero top-level circular imports across ``h3_continuity/``.
2. Zero function-local / deferred circular imports across ``h3_continuity/``.
3. ``h3_continuity/node_contracts.py`` is a true leaf module (zero upward imports).
4. Single declaration of ``H3C_STILL_RECIPE`` (``StillRecipeType``) in ``node_contracts.py``.
5. Zero dynamic writes of ``h3c_reference_megapixels`` (or ``REFERENCE_ATTRIBUTE``) on tensors.
6. Shared still-generator helpers are imported by both ``ph3_image_nodes.py`` and
   ``minimax_image_nodes.py``.
7. Every newly created leaf module and every submodule/facade of the 7 refactored
   monoliths stays <= 800 lines of code.
"""

from __future__ import annotations

import ast
import pathlib
import unittest
from collections import defaultdict

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
PKG_ROOT = REPO_ROOT / "h3_continuity"

MAX_REFACTORED_LOC = 800

REFACTORED_SUBPACKAGES = (
    "prompt_spec_core",
    "timeline_core",
    "nodes_core",
    "project_store_core",
    "studio_batches_core",
    "timeline_node_core",
    "story_writer_core",
)

REFACTORED_FACADES_AND_LEAFS = (
    "node_contracts.py",
    "still_generator_helpers.py",
    "sequence_auth.py",
    "cache_digest.py",
    "media_io.py",
    "takes_index.py",
    "stacks_helpers.py",
    "bridge_prompt.py",
    "story_bible_schema.py",
    "reference_assets_schema.py",
    "still_prompt_schema.py",
    "scene_maps_schema.py",
    "still_files.py",
    "prompt_spec.py",
    "timeline.py",
    "nodes.py",
    "project_store.py",
    "studio_batches.py",
    "timeline_node.py",
    "story_writer.py",
)


def _discover_modules() -> dict[str, pathlib.Path]:
    modules: dict[str, pathlib.Path] = {}
    for path in sorted(PKG_ROOT.rglob("*.py")):
        rel = path.relative_to(PKG_ROOT.parent)
        parts = list(rel.with_suffix("").parts)
        if parts[-1] == "__init__":
            parts = parts[:-1]
        modules[".".join(parts)] = path
    return modules


def _resolve_import(mod: str, node: ast.AST, modules: dict[str, pathlib.Path]) -> list[str]:
    if isinstance(node, ast.Import):
        return [
            alias.name
            for alias in node.names
            if alias.name in modules or alias.name.startswith("h3_continuity")
        ]
    if isinstance(node, ast.ImportFrom):
        if node.level == 0:
            base = node.module or ""
        else:
            is_pkg = modules[mod].name == "__init__.py"
            pkg_parts = mod.split(".") if is_pkg else mod.split(".")[:-1]
            up = node.level - 1
            if up > 0:
                pkg_parts = pkg_parts[:-up]
            base = ".".join(pkg_parts + ([node.module] if node.module else []))
        targets: list[str] = []
        if base in modules:
            targets.append(base)
        for alias in node.names:
            candidate = f"{base}.{alias.name}" if base else alias.name
            if candidate in modules:
                targets.append(candidate)
        return targets
    return []


def _build_import_graphs(modules: dict[str, pathlib.Path]):
    top_edges: dict[str, set[str]] = defaultdict(set)
    all_edges: dict[str, set[str]] = defaultdict(set)

    for mod, path in modules.items():
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))

        def walk_top(stmts: list[ast.stmt]) -> None:
            for stmt in stmts:
                if isinstance(stmt, (ast.Import, ast.ImportFrom)):
                    for target in _resolve_import(mod, stmt, modules):
                        if target in modules and target != mod:
                            top_edges[mod].add(target)
                elif isinstance(stmt, (ast.If, ast.Try, ast.With, ast.For, ast.While)):
                    for attr in ("body", "orelse", "finalbody"):
                        sub = getattr(stmt, attr, None)
                        if isinstance(sub, list):
                            walk_top(sub)
                    for handler in getattr(stmt, "handlers", []):
                        walk_top(handler.body)

        walk_top(tree.body)
        for node in ast.walk(tree):
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                for target in _resolve_import(mod, node, modules):
                    if target in modules and target != mod:
                        all_edges[mod].add(target)

    return top_edges, all_edges


def _tarjan_sccs(nodes: list[str], edges: dict[str, set[str]]) -> list[list[str]]:
    index = 0
    indices: dict[str, int] = {}
    lowlink: dict[str, int] = {}
    stack: list[str] = []
    on_stack: set[str] = set()
    sccs: list[list[str]] = []

    def strongconnect(v: str) -> None:
        nonlocal index
        indices[v] = lowlink[v] = index
        index += 1
        stack.append(v)
        on_stack.add(v)
        for w in sorted(edges.get(v, ())):
            if w not in indices:
                strongconnect(w)
                lowlink[v] = min(lowlink[v], lowlink[w])
            elif w in on_stack:
                lowlink[v] = min(lowlink[v], indices[w])
        if lowlink[v] == indices[v]:
            comp: list[str] = []
            while True:
                w = stack.pop()
                on_stack.remove(w)
                comp.append(w)
                if w == v:
                    break
            if len(comp) > 1:
                sccs.append(sorted(comp))

    for v in sorted(nodes):
        if v not in indices:
            strongconnect(v)
    return sccs


class TestImportGraphGuardrail(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.modules = _discover_modules()
        cls.top_edges, cls.all_edges = _build_import_graphs(cls.modules)

    def test_zero_top_level_import_cycles(self) -> None:
        sccs = _tarjan_sccs(list(self.modules), self.top_edges)
        self.assertEqual(
            sccs,
            [],
            f"Found {len(sccs)} top-level circular import SCC(s): {sccs}",
        )

    def test_zero_deferred_or_function_local_import_cycles(self) -> None:
        sccs = _tarjan_sccs(list(self.modules), self.all_edges)
        self.assertEqual(
            sccs,
            [],
            f"Found {len(sccs)} circular import SCC(s) including function-local imports: {sccs}",
        )

    def test_node_contracts_is_leaf_module(self) -> None:
        self.assertIn("h3_continuity.node_contracts", self.modules)
        self.assertEqual(
            sorted(self.all_edges.get("h3_continuity.node_contracts", ())),
            [],
            "h3_continuity/node_contracts.py must have zero imports from h3_continuity",
        )

    def test_single_still_recipe_type_declaration(self) -> None:
        declarations: list[str] = []
        for mod, path in self.modules.items():
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            for node in ast.walk(tree):
                if isinstance(node, ast.Call):
                    args = [
                        arg.value
                        for arg in node.args
                        if isinstance(arg, ast.Constant) and isinstance(arg.value, str)
                    ]
                    if "H3C_STILL_RECIPE" in args:
                        declarations.append(f"{mod}:{node.lineno}")
                elif isinstance(node, ast.Assign):
                    for target in node.targets:
                        if isinstance(target, ast.Name) and target.id == "StillRecipeType":
                            declarations.append(f"{mod}:{node.lineno}")
        owners = {item.split(":")[0] for item in declarations}
        self.assertEqual(
            owners,
            {"h3_continuity.node_contracts"},
            f"StillRecipeType / H3C_STILL_RECIPE must be declared only in node_contracts.py, found: {declarations}",
        )

    def test_no_dynamic_tensor_reference_megapixels_writes(self) -> None:
        violations: list[str] = []
        for mod, path in self.modules.items():
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            for node in ast.walk(tree):
                if (
                    isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Name)
                    and node.func.id == "setattr"
                    and len(node.args) >= 2
                ):
                    attr_arg = node.args[1]
                    if (
                        isinstance(attr_arg, ast.Constant)
                        and attr_arg.value == "h3c_reference_megapixels"
                    ) or (
                        isinstance(attr_arg, ast.Name)
                        and attr_arg.id in ("REFERENCE_ATTRIBUTE", "LEGACY_REFERENCE_MEGAPIXELS_ATTR")
                    ):
                        violations.append(f"{mod}:{node.lineno} setattr")
                elif isinstance(node, ast.Assign):
                    for target in node.targets:
                        if isinstance(target, ast.Attribute) and target.attr == "h3c_reference_megapixels":
                            violations.append(f"{mod}:{node.lineno} attr-assign")
        self.assertEqual(
            violations,
            [],
            f"Dynamic writes to h3c_reference_megapixels are forbidden; use H3C_REFERENCE_SIZING instead: {violations}",
        )

    def test_shared_still_generator_helpers_used(self) -> None:
        for mod in ("h3_continuity.ph3_image_nodes", "h3_continuity.minimax_image_nodes"):
            self.assertIn(
                "h3_continuity.still_generator_helpers",
                self.all_edges.get(mod, set()),
                f"{mod} must import shared helpers from h3_continuity.still_generator_helpers",
            )

    def test_refactored_and_new_modules_under_800_loc(self) -> None:
        checked: list[pathlib.Path] = [PKG_ROOT / name for name in REFACTORED_FACADES_AND_LEAFS]
        for subpkg in REFACTORED_SUBPACKAGES:
            checked.extend(sorted((PKG_ROOT / subpkg).glob("*.py")))
        oversized: list[tuple[str, int]] = []
        for path in checked:
            self.assertTrue(path.is_file(), f"Expected module missing: {path}")
            loc = len(path.read_text(encoding="utf-8").splitlines())
            if loc > MAX_REFACTORED_LOC:
                oversized.append((str(path.relative_to(REPO_ROOT)), loc))
        self.assertEqual(
            oversized,
            [],
            f"Refactored/new modules exceeded {MAX_REFACTORED_LOC} LOC: {oversized}",
        )


if __name__ == "__main__":
    unittest.main()
