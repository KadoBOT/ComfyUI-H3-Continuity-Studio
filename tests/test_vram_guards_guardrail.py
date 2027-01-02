"""Pure-stdlib offline guardrail verifying DynamicVRAM malloc-graph guards across DiT hooks.

Runs anywhere using only Python stdlib (`ast`, `contextlib`, `pathlib`, `sys`, `types`, `unittest`)
without importing ComfyUI, `torch`, `folder_paths`, or `av`.
"""

from __future__ import annotations

import ast
import contextlib
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

from h3_continuity import vram_guards

ROOT = Path(__file__).resolve().parent.parent
PKG_DIR = ROOT / "h3_continuity"
VRAM_GUARDS_PATH = PKG_DIR / "vram_guards.py"


def _detect_dit_hook_kinds(tree: ast.AST) -> set[str]:
    """Return hook registration kinds present in ``tree``.

    Detects:
    - ``patches_replace["dit"]`` (via ``set_model_patch_replace(..., "dit", ...)`` or
      ``patches_replace`` subscript/get with ``"dit"``)
    - ``WrappersMP.DIFFUSION_MODEL``
    - ``optimized_attention_override``
    """
    kinds: set[str] = set()
    for node in ast.walk(tree):
        # 1. WrappersMP.DIFFUSION_MODEL
        if isinstance(node, ast.Attribute) and node.attr == "DIFFUSION_MODEL":
            if isinstance(node.value, ast.Attribute) and node.value.attr == "WrappersMP":
                kinds.add("WrappersMP.DIFFUSION_MODEL")
            elif isinstance(node.value, ast.Name) and node.value.id == "WrappersMP":
                kinds.add("WrappersMP.DIFFUSION_MODEL")

        # 2. optimized_attention_override string key (e.g. t_opts["optimized_attention_override"] = ...)
        if isinstance(node, ast.Subscript):
            key = node.slice
            if isinstance(key, ast.Constant) and key.value == "optimized_attention_override":
                kinds.add("optimized_attention_override")
            elif isinstance(key, ast.Constant) and key.value == "dit":
                # Check if container references patches_replace
                src_seg = ast.dump(node.value)
                if "patches_replace" in src_seg:
                    kinds.add('patches_replace["dit"]')

        # 3. set_model_patch_replace(..., "dit", ...)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            if node.func.attr == "set_model_patch_replace":
                for arg in node.args:
                    if isinstance(arg, ast.Constant) and arg.value == "dit":
                        kinds.add('patches_replace["dit"]')
                for kw in node.keywords:
                    if isinstance(kw.value, ast.Constant) and kw.value.value == "dit":
                        kinds.add('patches_replace["dit"]')

    return kinds


def _vram_guard_imported_names(tree: ast.AST) -> tuple[set[str], set[str]]:
    """Return ``(direct_fn_names, module_aliases)`` imported from ``vram_guards``."""
    fn_names: set[str] = set()
    mod_aliases: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            mod = node.module or ""
            if mod == "vram_guards" or mod.endswith(".vram_guards"):
                for alias in node.names:
                    if alias.name == "pause_malloc_graph":
                        fn_names.add(alias.asname or alias.name)
            elif node.level >= 1 and mod == "":
                for alias in node.names:
                    if alias.name == "vram_guards":
                        mod_aliases.add(alias.asname or alias.name)
        elif isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name == "h3_continuity.vram_guards":
                    mod_aliases.add(alias.asname or alias.name)
    return fn_names, mod_aliases


def _calls_vram_guard(tree: ast.AST, fn_names: set[str], mod_aliases: set[str]) -> bool:
    """Return True if ``tree`` invokes one of the imported ``pause_malloc_graph`` bindings."""
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name) and node.func.id in fn_names:
                return True
            if (
                isinstance(node.func, ast.Attribute)
                and node.func.attr == "pause_malloc_graph"
                and isinstance(node.func.value, ast.Name)
                and node.func.value.id in mod_aliases
            ):
                return True
    return False


def _local_pause_malloc_graph_defs(tree: ast.AST) -> list[str]:
    """Return function names locally defining ``pause_malloc_graph`` or ``_pause_malloc_graph``."""
    found: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if node.name in ("pause_malloc_graph", "_pause_malloc_graph"):
                found.append(node.name)
    return found


def check_module_source(source: str, filename: str = "<string>") -> list[str]:
    """Check one module's AST for DynamicVRAM guard compliance; returns violation messages."""
    tree = ast.parse(source, filename=filename)
    violations: list[str] = []

    local_defs = _local_pause_malloc_graph_defs(tree)
    if local_defs:
        violations.append(
            f"{filename}: defines duplicate local {', '.join(local_defs)}; "
            "import pause_malloc_graph from h3_continuity.vram_guards instead."
        )

    hook_kinds = _detect_dit_hook_kinds(tree)
    if hook_kinds:
        fn_names, mod_aliases = _vram_guard_imported_names(tree)
        if not fn_names and not mod_aliases:
            violations.append(
                f"{filename}: registers DiT hook(s) {sorted(hook_kinds)} without importing "
                "pause_malloc_graph from h3_continuity.vram_guards."
            )
        elif not _calls_vram_guard(tree, fn_names, mod_aliases):
            violations.append(
                f"{filename}: imports vram_guards for DiT hook(s) {sorted(hook_kinds)} "
                "but never calls pause_malloc_graph()."
            )
    return violations


class VramGuardsGuardrailTest(unittest.TestCase):
    def test_vram_guards_module_has_no_heavy_top_level_imports(self):
        tree = ast.parse(VRAM_GUARDS_PATH.read_text(encoding="utf-8"), filename=str(VRAM_GUARDS_PATH))
        forbidden_roots = {"torch", "comfy", "comfy_api", "comfy_extras", "folder_paths", "av"}
        for stmt in tree.body:
            if isinstance(stmt, ast.Import):
                for alias in stmt.names:
                    root = alias.name.split(".")[0]
                    self.assertNotIn(root, forbidden_roots, f"Unexpected top-level import {alias.name!r}")
            elif isinstance(stmt, ast.ImportFrom) and stmt.module:
                root = stmt.module.split(".")[0]
                self.assertNotIn(root, forbidden_roots, f"Unexpected top-level import from {stmt.module!r}")

    def test_pause_malloc_graph_delegates_and_falls_back_to_nullcontext(self):
        events: list[str] = []

        class _Spy:
            def __enter__(self):
                events.append("enter")
                return self

            def __exit__(self, exc_type, exc, tb):
                events.append("exit")
                return False

        fake_prefetch = types.SimpleNamespace(pause_malloc_graph=lambda: _Spy())
        fake_comfy = types.SimpleNamespace(model_prefetch=fake_prefetch)
        with mock.patch.dict(sys.modules, {"comfy": fake_comfy, "comfy.model_prefetch": fake_prefetch}):
            with vram_guards.pause_malloc_graph():
                events.append("body")
        self.assertEqual(events, ["enter", "body", "exit"])

        # Missing comfy.model_prefetch -> nullcontext fallback
        with mock.patch.dict(sys.modules, {"comfy.model_prefetch": None}):
            ctx = vram_guards.pause_malloc_graph()
            self.assertIsInstance(ctx, contextlib.nullcontext)
            with ctx:
                pass

        # Raising pause_malloc_graph -> nullcontext fallback
        def _boom():
            raise RuntimeError("prefetch unavailable")

        broken_prefetch = types.SimpleNamespace(pause_malloc_graph=_boom)
        broken_comfy = types.SimpleNamespace(model_prefetch=broken_prefetch)
        with mock.patch.dict(sys.modules, {"comfy": broken_comfy, "comfy.model_prefetch": broken_prefetch}):
            ctx = vram_guards.pause_malloc_graph()
            self.assertIsInstance(ctx, contextlib.nullcontext)

    def test_all_dit_hook_modules_use_shared_vram_guard_and_no_duplicates(self):
        violations: list[str] = []
        detected_hook_modules: set[str] = set()

        for path in sorted(PKG_DIR.rglob("*.py")):
            if path == VRAM_GUARDS_PATH:
                continue
            rel = path.relative_to(ROOT).as_posix()
            src = path.read_text(encoding="utf-8")
            tree = ast.parse(src, filename=rel)
            if _detect_dit_hook_kinds(tree):
                detected_hook_modules.add(rel)
            violations.extend(check_module_source(src, filename=rel))

        self.assertEqual(violations, [], "\n".join(violations))
        expected_core_hook_modules = {
            "h3_continuity/protection.py",
            "h3_continuity/soft_prefix_subspace.py",
            "h3_continuity/scene_lora.py",
            "h3_continuity/continuity_stg.py",
            "h3_continuity/learned_continuity.py",
            "h3_continuity/riflex.py",
        }
        self.assertTrue(
            expected_core_hook_modules.issubset(detected_hook_modules),
            f"Missing expected hook modules: {sorted(expected_core_hook_modules - detected_hook_modules)}",
        )

    def test_guardrail_flags_unguarded_hook_modules_and_duplicates(self):
        cases = [
            (
                "unguarded_patches_replace_dit.py",
                "def install(m, fn):\n    m.set_model_patch_replace(fn, 'dit', 'double_block', 1)\n",
                'patches_replace["dit"]',
            ),
            (
                "unguarded_patches_replace_subscript.py",
                "def install(opts, fn):\n    opts['patches_replace']['dit'][('double_block', 1)] = fn\n",
                'patches_replace["dit"]',
            ),
            (
                "unguarded_diffusion_model_wrapper.py",
                "def install(pe, m, fn):\n    pe.add_wrapper_with_key(pe.WrappersMP.DIFFUSION_MODEL, 'k', fn, m)\n",
                "WrappersMP.DIFFUSION_MODEL",
            ),
            (
                "unguarded_attention_override.py",
                "def install(t_opts, fn):\n    t_opts['optimized_attention_override'] = fn\n",
                "optimized_attention_override",
            ),
            (
                "duplicate_helper.py",
                "def _pause_malloc_graph():\n    return None\n",
                "duplicate local _pause_malloc_graph",
            ),
        ]
        for filename, src, expected_substr in cases:
            with self.subTest(filename=filename):
                errs = check_module_source(src, filename=filename)
                self.assertTrue(errs, f"Expected guardrail violation for {filename}")
                self.assertTrue(
                    any(expected_substr in err for err in errs),
                    f"Expected {expected_substr!r} in {errs!r}",
                )


if __name__ == "__main__":
    unittest.main()
