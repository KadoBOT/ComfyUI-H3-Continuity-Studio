"""Offline AST regression tests for unbound symbols in h3_continuity/continuous_decode.py.

Runs without PyTorch, PyAV, or ComfyUI so unbound module-level names (such as
passing `out_fps=FPS` instead of `out_fps=timing.FPS` in `export_continuous_latent`)
fail fast in offline CI environments.
"""

from __future__ import annotations

import ast
import builtins
import unittest
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[1]
_CONTINUOUS_DECODE_PATH = _REPO_ROOT / "h3_continuity" / "continuous_decode.py"

_MODULE_DUNDERS = frozenset({
    "__annotations__",
    "__builtins__",
    "__doc__",
    "__file__",
    "__loader__",
    "__name__",
    "__package__",
    "__spec__",
})


def _has_future_annotations(tree: ast.Module) -> bool:
    for node in tree.body:
        if isinstance(node, ast.ImportFrom) and node.module == "__future__":
            if any(alias.name == "annotations" for alias in node.names):
                return True
    return False


def _collect_target_names(node: ast.AST | None, names: set[str]) -> None:
    if node is None:
        return
    for child in ast.walk(node):
        if isinstance(child, ast.Name) and isinstance(child.ctx, (ast.Store, ast.Del)):
            names.add(child.id)


def _collect_scope_bindings(body: list[ast.stmt]) -> set[str]:
    """Collect names bound directly in the current scope (without descending into nested scopes)."""
    bound: set[str] = set()
    stack: list[ast.AST] = list(body)
    while stack:
        node = stack.pop()
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            bound.add(node.name)
            continue
        if isinstance(node, (ast.Lambda, ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)):
            continue
        if isinstance(node, ast.Import):
            for alias in node.names:
                bound.add((alias.asname or alias.name).split(".")[0])
            continue
        if isinstance(node, ast.ImportFrom):
            for alias in node.names:
                if alias.name != "*":
                    bound.add(alias.asname or alias.name)
            continue
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
            bound.add(node.id)
            continue
        if isinstance(node, ast.ExceptHandler) and node.name:
            bound.add(node.name)
        if isinstance(node, (ast.Global, ast.Nonlocal)):
            continue
        stack.extend(ast.iter_child_nodes(node))
    return bound


def _arg_names(args: ast.arguments) -> set[str]:
    names = {
        a.arg for a in (*args.posonlyargs, *args.args, *args.kwonlyargs)
    }
    if args.vararg:
        names.add(args.vararg.arg)
    if args.kwarg:
        names.add(args.kwarg.arg)
    return names


class _UnboundNameFinder(ast.NodeVisitor):
    """Scope-aware AST visitor that reports ast.Name loads not bound in any enclosing scope."""

    def __init__(self, module_bindings: set[str], *, future_annotations: bool) -> None:
        self._scopes: list[set[str]] = [set(module_bindings)]
        self._future_annotations = future_annotations
        self.unbound: list[tuple[int, str]] = []

    def _is_bound(self, name: str) -> bool:
        return any(name in scope for scope in reversed(self._scopes))

    def visit_Name(self, node: ast.Name) -> None:
        if isinstance(node.ctx, ast.Load) and not self._is_bound(node.id):
            self.unbound.append((node.lineno, node.id))

    def _visit_function(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
        for dec in node.decorator_list:
            self.visit(dec)
        for default in (*node.args.defaults, *(d for d in node.args.kw_defaults if d is not None)):
            self.visit(default)
        if not self._future_annotations:
            for arg in (*node.args.posonlyargs, *node.args.args, *node.args.kwonlyargs):
                if arg.annotation:
                    self.visit(arg.annotation)
            if node.args.vararg and node.args.vararg.annotation:
                self.visit(node.args.vararg.annotation)
            if node.args.kwarg and node.args.kwarg.annotation:
                self.visit(node.args.kwarg.annotation)
            if node.returns:
                self.visit(node.returns)

        local_bindings = _arg_names(node.args) | _collect_scope_bindings(node.body)
        self._scopes.append(local_bindings)
        try:
            for stmt in node.body:
                self.visit(stmt)
        finally:
            self._scopes.pop()

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self._visit_function(node)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        self._visit_function(node)

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        for dec in node.decorator_list:
            self.visit(dec)
        for base in node.bases:
            self.visit(base)
        for kw in node.keywords:
            self.visit(kw.value)
        class_bindings = _collect_scope_bindings(node.body)
        self._scopes.append(class_bindings)
        try:
            for stmt in node.body:
                self.visit(stmt)
        finally:
            self._scopes.pop()

    def visit_Lambda(self, node: ast.Lambda) -> None:
        for default in (*node.args.defaults, *(d for d in node.args.kw_defaults if d is not None)):
            self.visit(default)
        self._scopes.append(_arg_names(node.args))
        try:
            self.visit(node.body)
        finally:
            self._scopes.pop()

    def _visit_comprehension(self, generators: list[ast.comprehension], exprs: list[ast.AST]) -> None:
        comp_bindings: set[str] = set()
        for idx, gen in enumerate(generators):
            if idx == 0:
                self.visit(gen.iter)
                self._scopes.append(comp_bindings)
            else:
                self.visit(gen.iter)
            _collect_target_names(gen.target, comp_bindings)
            for cond in gen.ifs:
                self.visit(cond)
        try:
            for expr in exprs:
                self.visit(expr)
        finally:
            if generators:
                self._scopes.pop()

    def visit_ListComp(self, node: ast.ListComp) -> None:
        self._visit_comprehension(node.generators, [node.elt])

    def visit_SetComp(self, node: ast.SetComp) -> None:
        self._visit_comprehension(node.generators, [node.elt])

    def visit_GeneratorExp(self, node: ast.GeneratorExp) -> None:
        self._visit_comprehension(node.generators, [node.elt])

    def visit_DictComp(self, node: ast.DictComp) -> None:
        self._visit_comprehension(node.generators, [node.key, node.value])

    def visit_AnnAssign(self, node: ast.AnnAssign) -> None:
        if not self._future_annotations and node.annotation is not None:
            self.visit(node.annotation)
        if node.value is not None:
            self.visit(node.value)


def _find_unbound_names_in_function(source: str, func_name: str, filename: str = "<string>") -> list[tuple[int, str]]:
    tree = ast.parse(source, filename=filename)
    module_bindings = set(dir(builtins)) | set(_MODULE_DUNDERS) | _collect_scope_bindings(tree.body)
    target_fn = next(
        (
            node
            for node in tree.body
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == func_name
        ),
        None,
    )
    if target_fn is None:
        raise AssertionError(f"Function {func_name!r} not found in {filename}")

    finder = _UnboundNameFinder(
        module_bindings,
        future_annotations=_has_future_annotations(tree),
    )
    finder.visit(target_fn)
    return finder.unbound


class ContinuousDecodeSymbolsTest(unittest.TestCase):
    def test_unbound_name_detector_catches_unbound_fps(self):
        sample = (
            "from . import timing\n"
            "def export_continuous_latent(entries):\n"
            "    if len(entries) >= 2:\n"
            "        from . import export_seams\n"
            "        export_seams.verify_and_save(out_fps=FPS)\n"
        )
        unbound = _find_unbound_names_in_function(sample, "export_continuous_latent")
        self.assertEqual(unbound, [(5, "FPS")])

    def test_export_continuous_latent_has_no_unbound_names(self):
        source = _CONTINUOUS_DECODE_PATH.read_text(encoding="utf-8")
        unbound = _find_unbound_names_in_function(
            source,
            "export_continuous_latent",
            filename=str(_CONTINUOUS_DECODE_PATH),
        )
        self.assertEqual(
            unbound,
            [],
            f"Unbound module-level name loads in export_continuous_latent: {unbound}",
        )

    def test_export_continuous_latent_passes_timing_fps_to_seam_verification(self):
        source = _CONTINUOUS_DECODE_PATH.read_text(encoding="utf-8")
        tree = ast.parse(source, filename=str(_CONTINUOUS_DECODE_PATH))
        target_fn = next(
            node
            for node in tree.body
            if isinstance(node, ast.FunctionDef) and node.name == "export_continuous_latent"
        )
        verify_calls = [
            node
            for node in ast.walk(target_fn)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and isinstance(node.func.value, ast.Name)
            and node.func.value.id == "export_seams"
            and node.func.attr == "verify_and_save"
        ]
        self.assertEqual(len(verify_calls), 1, "Expected one export_seams.verify_and_save call")
        out_fps_kw = next((kw for kw in verify_calls[0].keywords if kw.arg == "out_fps"), None)
        self.assertIsNotNone(out_fps_kw, "Expected out_fps keyword argument on export_seams.verify_and_save")
        self.assertIsInstance(out_fps_kw.value, ast.Attribute)
        self.assertIsInstance(out_fps_kw.value.value, ast.Name)
        self.assertEqual(out_fps_kw.value.value.id, "timing")
        self.assertEqual(out_fps_kw.value.attr, "FPS")


if __name__ == "__main__":
    unittest.main()
