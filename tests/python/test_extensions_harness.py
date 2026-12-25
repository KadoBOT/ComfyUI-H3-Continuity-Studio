from __future__ import annotations

import asyncio
import json
import logging
import sys
import tempfile
import unittest
from pathlib import Path

from h3_continuity.extensions import (
    ExtensionContext,
    ExtensionHookError,
    call_tool,
    call_tool_async,
    discover_extensions,
    load_extension,
    load_manifest,
    resolve_active_stack,
    run_hook,
    run_hook_async,
    sanitize_package_id,
)

REPO_ROOT = Path(__file__).resolve().parents[2]


def _make_ext(
    root: Path,
    ext_id: str,
    *,
    hooks: list[str] | None = None,
    tools: list[dict] | None = None,
    entry_code: str = "HOOKS = {}\nTOOLS = {}\n",
    extra_files: dict[str, str] | None = None,
    manifest_extra: dict | None = None,
) -> Path:
    ext_dir = root / ext_id
    ext_dir.mkdir(parents=True, exist_ok=True)
    manifest = {
        "schema_version": 1,
        "id": ext_id,
        "name": ext_id,
        "version": "1.0.0",
        "description": f"Test {ext_id}",
        "entry": "harness.py",
        "hooks": hooks or [],
        "tools": tools or [],
        "ui": {},
        "requirements": {},
        "default_config": {"alpha": 1},
    }
    if manifest_extra:
        manifest.update(manifest_extra)
    (ext_dir / "extension.json").write_text(json.dumps(manifest), encoding="utf-8")
    (ext_dir / "harness.py").write_text(entry_code, encoding="utf-8")
    for rel, content in (extra_files or {}).items():
        target = ext_dir / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    return ext_dir


class ExtensionsHarnessTest(unittest.TestCase):
    def test_discovery_ignores_dotfiles_and_invalid_manifests(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _make_ext(root, "valid-ext")
            (root / ".h3c_stage_tmp").mkdir()
            (root / "broken-ext").mkdir()
            (root / "broken-ext" / "extension.json").write_text("{bad json", encoding="utf-8")

            discovered = discover_extensions(root)
            self.assertEqual(list(discovered.keys()), ["valid-ext"])

    def test_path_traversal_guards_entry_and_ui_slots(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ext_entry = _make_ext(
                root,
                "escape-entry",
                manifest_extra={"entry": "../outside.py"},
            )
            with self.assertRaisesRegex(ValueError, "Path traversal rejected"):
                load_manifest(ext_entry)

            ext_ui = _make_ext(
                root,
                "escape-ui",
                manifest_extra={"ui": {"drawer": {"entry": "../../evil.js"}}},
            )
            with self.assertRaisesRegex(ValueError, "Path traversal rejected"):
                load_manifest(ext_ui)

    def test_synthetic_package_isolation_for_identical_sibling_modules(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dir_a = _make_ext(
                root,
                "ext-alpha",
                hooks=["transform_prompt"],
                extra_files={"helpers.py": "TAG = 'alpha'\n"},
                entry_code=(
                    "from .helpers import TAG\n"
                    "def run(payload, ctx): return {'tag': TAG}\n"
                    "HOOKS = {'transform_prompt': run}\n"
                    "TOOLS = {}\n"
                ),
            )
            dir_b = _make_ext(
                root,
                "ext-beta",
                hooks=["transform_prompt"],
                extra_files={"helpers.py": "TAG = 'beta'\n"},
                entry_code=(
                    "from .helpers import TAG\n"
                    "def run(payload, ctx): return {'tag': TAG}\n"
                    "HOOKS = {'transform_prompt': run}\n"
                    "TOOLS = {}\n"
                ),
            )
            loaded_a = load_extension(load_manifest(dir_a), reload=True)
            loaded_b = load_extension(load_manifest(dir_b), reload=True)
            self.assertEqual(loaded_a.package_name, f"h3c_ext.{sanitize_package_id('ext-alpha')}")
            self.assertEqual(loaded_b.package_name, f"h3c_ext.{sanitize_package_id('ext-beta')}")
            self.assertIn("h3c_ext.ext_alpha.helpers", sys.modules)
            self.assertIn("h3c_ext.ext_beta.helpers", sys.modules)

            ctx = ExtensionContext(
                project_id="p1",
                project_dir=root,
                output_dir=None,
                timeline={},
                config={},
                generate_text=None,
                queue_render=None,
                logger=logging.getLogger("test_ext"),
            )
            out_a = run_hook("transform_prompt", {}, [(loaded_a, {})], ctx)
            out_b = run_hook("transform_prompt", {}, [(loaded_b, {})], ctx)
            self.assertEqual(out_a["tag"], "alpha")
            self.assertEqual(out_b["tag"], "beta")

    def test_sync_and_async_hook_contract_and_error_attribution(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dir_sync = _make_ext(
                root,
                "sync-ext",
                hooks=["before_plan", "post_assemble"],
                tools=[{"name": "echo_cfg", "description": "Echo"}],
                entry_code=(
                    "def bp(payload, ctx): return {'count': payload.get('count', 0) + ctx.config.get('inc', 1)}\n"
                    "def pa(payload, ctx): return {'handled': True, 'winner': 'sync-ext'}\n"
                    "def echo_cfg(payload, ctx): return {'cfg': dict(ctx.config)}\n"
                    "HOOKS = {'before_plan': bp, 'post_assemble': pa}\n"
                    "TOOLS = {'echo_cfg': echo_cfg}\n"
                ),
            )
            dir_async = _make_ext(
                root,
                "async-ext",
                hooks=["before_plan", "post_assemble"],
                tools=[{"name": "async_tool", "description": "Async"}],
                entry_code=(
                    "async def bp(payload, ctx): return {'count': payload.get('count', 0) + 10}\n"
                    "def pa(payload, ctx): raise RuntimeError('should be short-circuited')\n"
                    "async def async_tool(payload, ctx): return {'ok': True, 'arg': payload.get('x')}\n"
                    "HOOKS = {'before_plan': bp, 'post_assemble': pa}\n"
                    "TOOLS = {'async_tool': async_tool}\n"
                ),
            )
            dir_fail = _make_ext(
                root,
                "fail-ext",
                hooks=["before_plan"],
                entry_code=(
                    "def bp(payload, ctx): raise ValueError('bad input')\n"
                    "HOOKS = {'before_plan': bp}\n"
                    "TOOLS = {}\n"
                ),
            )

            discovered = discover_extensions(root)
            stack_recs = resolve_active_stack(
                discovered,
                [{"id": "sync-ext", "enabled": True, "config": {"inc": 4}}],
            )
            self.assertEqual([r.id for r, _ in stack_recs], ["sync-ext"])

            loaded_sync = load_extension(discovered["sync-ext"], reload=True)
            loaded_async = load_extension(discovered["async-ext"], reload=True)
            loaded_fail = load_extension(discovered["fail-ext"], reload=True)
            ctx = ExtensionContext(
                project_id="p1",
                project_dir=root,
                output_dir=None,
                timeline={},
                config={"outer": 1},
                generate_text=None,
                queue_render=None,
                logger=logging.getLogger("test_ext"),
            )

            with self.assertRaises(ExtensionHookError) as err_ctx:
                run_hook("before_plan", {}, [(loaded_async, {})], ctx)
            self.assertEqual(err_ctx.exception.ext_id, "async-ext")

            async_out = asyncio.run(
                run_hook_async("before_plan", {"count": 1}, [(loaded_sync, {"inc": 2}), (loaded_async, {})], ctx)
            )
            self.assertEqual(async_out["count"], 13)
            self.assertEqual(ctx.config, {"outer": 1})

            assembled = asyncio.run(
                run_hook_async("post_assemble", {}, [(loaded_sync, {}), (loaded_async, {})], ctx)
            )
            self.assertEqual(assembled["winner"], "sync-ext")

            with self.assertRaises(ExtensionHookError) as fail_ctx:
                run_hook("before_plan", {}, [(loaded_fail, {})], ctx)
            self.assertEqual(fail_ctx.exception.ext_id, "fail-ext")
            self.assertIsInstance(fail_ctx.exception.cause, ValueError)

            self.assertEqual(call_tool(loaded_sync, "echo_cfg", {}, ctx, config={"k": "v"}), {"cfg": {"k": "v"}})
            self.assertEqual(
                asyncio.run(call_tool_async(loaded_async, "async_tool", {"x": 42}, ctx)),
                {"ok": True, "arg": 42},
            )

    def test_extensions_harness_adds_zero_http_routes_or_comfy_nodes(self):
        coverage = json.loads((REPO_ROOT / "h3_continuity" / "agent_api" / "coverage.json").read_text(encoding="utf-8"))
        ext_files = list((REPO_ROOT / "h3_continuity" / "extensions").glob("*.py"))
        self.assertGreaterEqual(len(ext_files), 6)
        combined = "\n".join(p.read_text(encoding="utf-8") for p in ext_files)
        self.assertNotIn("@routes.", combined)
        self.assertNotIn("def NODE_CLASS_MAPPINGS", combined)
        self.assertIn("nodes", coverage)
        self.assertIn("routes", coverage)


if __name__ == "__main__":
    unittest.main()
