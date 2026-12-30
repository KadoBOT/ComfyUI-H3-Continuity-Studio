"""Tests for continuity weight manifest discovery and GET /h3c/loras payload."""

from __future__ import annotations

import ast
import hashlib
import json
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from h3_continuity import weights_manifest  # noqa: E402


class ContinuityWeightsDiscoveryTest(unittest.TestCase):
    def test_bundled_manifest_reports_accurate_on_disk_status(self):
        manifest = json.loads((ROOT / "h3_continuity" / "weights" / "manifest.json").read_text(encoding="utf-8"))
        items = weights_manifest.list_continuity_weights()
        by_name = {item["filename"]: item for item in items}
        self.assertEqual(set(by_name), set(manifest["artifacts"]))

        for filename, spec in manifest["artifacts"].items():
            item = by_name[filename]
            self.assertEqual(item["kind"], spec["kind"])
            self.assertEqual(item["version"], spec["version"])
            self.assertEqual(item["storage"], spec["storage"])
            self.assertEqual(item["compatible_nodes"], spec["compatible_nodes"])
            if spec["storage"] == "bundled":
                self.assertTrue(item["available"], f"Bundled weight {filename} should exist on disk")
                self.assertEqual(item["size_bytes"], spec["size_bytes"])
                self.assertEqual(item["sha256"], spec["sha256"])
                self.assertTrue(item["sha256_verified"], f"Bundled weight {filename} digest should verify")
                self.assertNotIn("external_status", item)
            else:
                self.assertFalse(item["available"])
                self.assertFalse(item["sha256_verified"])
                self.assertEqual(item["external_status"], spec["external_status"])

    def test_temp_manifest_handles_missing_corrupted_and_external_installed(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ok_bytes = b"valid-weight-bytes"
            bad_bytes = b"corrupted-weight-bytes"
            ext_bytes = b"external-lora-bytes"
            (root / "ok.safetensors").write_bytes(ok_bytes)
            (root / "bad.safetensors").write_bytes(bad_bytes)
            ext_path = root / "ext_lora.safetensors"
            ext_path.write_bytes(ext_bytes)

            manifest = {
                "manifest_version": 1,
                "artifacts": {
                    "ok.safetensors": {
                        "filename": "ok.safetensors",
                        "kind": "dit_lora",
                        "version": "v1",
                        "storage": "bundled",
                        "compatible_nodes": ["H3C_ContinuationModel"],
                        "size_bytes": len(ok_bytes),
                        "sha256": hashlib.sha256(ok_bytes).hexdigest(),
                    },
                    "bad.safetensors": {
                        "filename": "bad.safetensors",
                        "kind": "seam_adapter",
                        "version": "v1",
                        "storage": "bundled",
                        "compatible_nodes": ["H3C_ContinuityProtection"],
                        "size_bytes": len(bad_bytes),
                        "sha256": "0" * 64,
                    },
                    "missing.safetensors": {
                        "filename": "missing.safetensors",
                        "kind": "vae_calibrator",
                        "version": "v1",
                        "storage": "bundled",
                        "compatible_nodes": ["H3C_Timeline"],
                        "size_bytes": 123,
                        "sha256": "1" * 64,
                    },
                    "ext_lora.safetensors": {
                        "filename": "ext_lora.safetensors",
                        "kind": "dit_lora",
                        "version": "v1",
                        "storage": "external",
                        "external_status": "unpublished",
                        "compatible_nodes": ["H3C_ContinuationModel"],
                        "size_bytes": None,
                        "sha256": hashlib.sha256(ext_bytes).hexdigest(),
                    },
                },
            }
            (root / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")

            items = weights_manifest.list_continuity_weights(
                weights_dir=root,
                installed_loras=["sub/ext_lora.safetensors"],
                lora_path_resolver=lambda name: str(ext_path) if "ext_lora.safetensors" in name else None,
            )
            by_name = {item["filename"]: item for item in items}
            self.assertTrue(by_name["ok.safetensors"]["available"])
            self.assertTrue(by_name["ok.safetensors"]["sha256_verified"])

            self.assertTrue(by_name["bad.safetensors"]["available"])
            self.assertFalse(by_name["bad.safetensors"]["sha256_verified"])

            self.assertFalse(by_name["missing.safetensors"]["available"])
            self.assertFalse(by_name["missing.safetensors"]["sha256_verified"])

            self.assertTrue(by_name["ext_lora.safetensors"]["available"])
            self.assertTrue(by_name["ext_lora.safetensors"]["sha256_verified"])
            self.assertEqual(by_name["ext_lora.safetensors"]["size_bytes"], len(ext_bytes))
            self.assertEqual(by_name["ext_lora.safetensors"]["external_status"], "unpublished")

    def test_routes_installed_loras_returns_loras_entries_and_continuity_weights(self):
        fake_fp = types.ModuleType("folder_paths")
        fake_fp.get_filename_list = lambda kind: ["zeta.safetensors", "alpha.safetensors"] if kind == "loras" else []
        fake_fp.get_full_path = lambda kind, name: None

        routes_source = (ROOT / "h3_continuity" / "routes.py").read_text(encoding="utf-8")
        tree = ast.parse(routes_source)
        # Guardrail: routes.py must not import torch, safetensors, or learned_continuity.
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    self.assertNotIn(alias.name.split(".")[0], {"torch", "safetensors", "learned_continuity"})
            elif isinstance(node, ast.ImportFrom):
                mod = (node.module or "").split(".")[0]
                self.assertNotIn(mod, {"torch", "safetensors", "learned_continuity"})
                for alias in node.names:
                    self.assertNotEqual(alias.name, "learned_continuity")

        # Execute _installed_loras directly in an isolated namespace mirroring routes.py.
        func_node = next(
            node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == "_installed_loras"
        )
        ns = {"weights_manifest": weights_manifest}
        exec(compile(ast.Module(body=[func_node], type_ignores=[]), "routes.py", "exec"), ns)

        with mock.patch.dict(sys.modules, {"folder_paths": fake_fp}):
            payload = ns["_installed_loras"]()

        self.assertEqual(payload["loras"], ["alpha.safetensors", "zeta.safetensors"])
        self.assertEqual(payload["entries"], [{"name": "alpha.safetensors"}, {"name": "zeta.safetensors"}])
        self.assertIsInstance(payload["continuity_weights"], list)
        self.assertEqual(len(payload["continuity_weights"]), 4)
        bundled = [item for item in payload["continuity_weights"] if item["storage"] == "bundled"]
        self.assertEqual(len(bundled), 3)
        self.assertTrue(all(item["available"] and item["sha256_verified"] for item in bundled))

    def test_malformed_manifest_and_bad_paths_never_crash(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # Non-dict JSON root (list / null)
            for raw in ("[]", "null", "123", "{invalid"):
                (root / "manifest.json").write_text(raw, encoding="utf-8")
                self.assertEqual(weights_manifest.list_continuity_weights(weights_dir=root), [])

            # Non-list/string compatible_nodes, whitespace sha256, and NUL-byte filename/path
            ok_bytes = b"good-bytes"
            (root / "ok.safetensors").write_bytes(ok_bytes)
            manifest = {
                "manifest_version": 1,
                "artifacts": {
                    "ok.safetensors": {
                        "filename": "ok.safetensors",
                        "kind": "dit_lora",
                        "version": "v1",
                        "storage": "bundled",
                        "compatible_nodes": "H3C_Timeline",
                        "sha256": f"  {hashlib.sha256(ok_bytes).hexdigest()}  ",
                    },
                    "mixed_nodes.safetensors": {
                        "filename": "mixed_nodes.safetensors",
                        "kind": "dit_lora",
                        "version": "v1",
                        "storage": "bundled",
                        "compatible_nodes": ["H3C_Timeline", 42, None],
                        "sha256": "   ",
                    },
                    "bad_path": {
                        "filename": "bad\x00name.safetensors",
                        "kind": "dit_lora",
                        "version": "v1",
                        "storage": "bundled",
                        "compatible_nodes": 123,
                    },
                    "ext_bad": {
                        "filename": "ext_bad.safetensors",
                        "kind": "dit_lora",
                        "version": "v1",
                        "storage": "external",
                        "external_status": "unpublished",
                    },
                },
            }
            (root / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
            items = weights_manifest.list_continuity_weights(
                weights_dir=root,
                installed_loras=["ext_bad.safetensors"],
                lora_path_resolver=lambda name: "bad\x00path.safetensors",
            )
            by_name = {item["filename"]: item for item in items}
            self.assertEqual(by_name["ok.safetensors"]["compatible_nodes"], [])
            self.assertEqual(by_name["ok.safetensors"]["sha256"], hashlib.sha256(ok_bytes).hexdigest())
            self.assertTrue(by_name["ok.safetensors"]["sha256_verified"])
            self.assertEqual(by_name["mixed_nodes.safetensors"]["compatible_nodes"], ["H3C_Timeline"])
            self.assertIsNone(by_name["mixed_nodes.safetensors"]["sha256"])
            self.assertFalse(by_name["bad\x00name.safetensors"]["available"])
            self.assertEqual(by_name["bad\x00name.safetensors"]["compatible_nodes"], [])
            self.assertEqual(by_name["ext_bad.safetensors"]["available"], True)
            self.assertFalse(by_name["ext_bad.safetensors"]["sha256_verified"])
            self.assertEqual(by_name["ext_bad.safetensors"]["external_status"], "local_installed")

    def test_antiburn_manifest_and_recipe_declare_clip_lora_router_compatibility(self):
        manifest = json.loads((ROOT / "h3_continuity" / "weights" / "manifest.json").read_text(encoding="utf-8"))
        antiburn = manifest["artifacts"]["h3_antiburn_universal_v1.safetensors"]
        self.assertEqual(antiburn["storage"], "external")
        self.assertIn("H3C_ContinuationModel", antiburn["compatible_nodes"])
        self.assertIn("H3C_ClipLoraRouter", antiburn["compatible_nodes"])

        recipe_text = (ROOT / "configs" / "training" / "antiburn_universal_lora.yaml").read_text(encoding="utf-8")
        self.assertIn("- H3C_ContinuationModel", recipe_text)
        self.assertIn("- H3C_ClipLoraRouter", recipe_text)

    def test_locally_installed_external_weight_without_manifest_sha256_reports_local_installed_and_local_sha256(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            local_bytes = b"locally-trained-antiburn-weights-v1"
            expected_local_sha = hashlib.sha256(local_bytes).hexdigest()
            local_path = root / "models_loras" / "h3_antiburn_universal_v1.safetensors"
            local_path.parent.mkdir(parents=True, exist_ok=True)
            local_path.write_bytes(local_bytes)

            manifest = json.loads((ROOT / "h3_continuity" / "weights" / "manifest.json").read_text(encoding="utf-8"))
            (root / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")

            items = weights_manifest.list_continuity_weights(
                weights_dir=root,
                installed_loras=["h3_antiburn_universal_v1.safetensors"],
                lora_path_resolver=lambda name: str(local_path) if name == "h3_antiburn_universal_v1.safetensors" else None,
            )
            by_name = {item["filename"]: item for item in items}
            antiburn = by_name["h3_antiburn_universal_v1.safetensors"]
            self.assertTrue(antiburn["available"])
            self.assertEqual(antiburn["external_status"], "local_installed")
            self.assertEqual(antiburn["size_bytes"], len(local_bytes))
            self.assertIsNone(antiburn["sha256"])
            self.assertFalse(antiburn["sha256_verified"])
            self.assertEqual(antiburn["local_sha256"], expected_local_sha)
            self.assertIn("H3C_ClipLoraRouter", antiburn["compatible_nodes"])
            self.assertIn("H3C_ContinuationModel", antiburn["compatible_nodes"])

            # When not installed, remains unpublished without local_sha256.
            uninstalled = {
                item["filename"]: item
                for item in weights_manifest.list_continuity_weights(weights_dir=root, installed_loras=[])
            }["h3_antiburn_universal_v1.safetensors"]
            self.assertFalse(uninstalled["available"])
            self.assertEqual(uninstalled["external_status"], "unpublished")
            self.assertIsNone(uninstalled["size_bytes"])
            self.assertFalse(uninstalled["sha256_verified"])
            self.assertNotIn("local_sha256", uninstalled)

    def test_routes_installed_loras_preserves_loras_when_manifest_reader_raises(self):
        fake_fp = types.ModuleType("folder_paths")
        fake_fp.get_filename_list = lambda kind: ["style.safetensors"] if kind == "loras" else []
        fake_fp.get_full_path = lambda kind, name: None

        routes_source = (ROOT / "h3_continuity" / "routes.py").read_text(encoding="utf-8")
        tree = ast.parse(routes_source)
        func_node = next(
            node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == "_installed_loras"
        )
        broken_manifest = types.SimpleNamespace(
            list_continuity_weights=lambda **kwargs: (_ for _ in ()).throw(RuntimeError("boom"))
        )
        ns = {"weights_manifest": broken_manifest}
        exec(compile(ast.Module(body=[func_node], type_ignores=[]), "routes.py", "exec"), ns)

        with mock.patch.dict(sys.modules, {"folder_paths": fake_fp}):
            payload = ns["_installed_loras"]()
        self.assertEqual(payload["loras"], ["style.safetensors"])
        self.assertEqual(payload["entries"], [{"name": "style.safetensors"}])
        self.assertEqual(payload["continuity_weights"], [])


if __name__ == "__main__":
    unittest.main()
