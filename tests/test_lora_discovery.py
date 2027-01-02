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
            self.assertEqual(item["recipe"], spec["recipe"])
            if spec["storage"] == "bundled":
                self.assertTrue(item["available"], f"Bundled weight {filename} should exist on disk")
                self.assertEqual(item["size_bytes"], spec["size_bytes"])
                self.assertEqual(item["sha256"], spec["sha256"])
                self.assertTrue(item["sha256_verified"], f"Bundled weight {filename} digest should verify")
                self.assertNotIn("external_status", item)
                self.assertNotIn("download_url", item)
                self.assertNotIn("storage_note", item)
            else:
                self.assertFalse(item["available"])
                self.assertFalse(item["sha256_verified"])
                self.assertEqual(item["external_status"], spec["external_status"])
                self.assertIn("download_url", item)
                self.assertEqual(item["download_url"], spec["download_url"])
                self.assertEqual(item["storage_note"], spec["storage_note"])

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

            # If hashing raises OSError after stat(), size_bytes must stay at manifest entry value (None).
            with mock.patch.object(weights_manifest, "_file_sha256", side_effect=OSError("read failed")):
                errored = weights_manifest.list_continuity_weights(
                    weights_dir=root,
                    installed_loras=["h3_antiburn_universal_v1.safetensors"],
                    lora_path_resolver=lambda name: str(local_path) if name == "h3_antiburn_universal_v1.safetensors" else None,
                )
            errored_antiburn = {item["filename"]: item for item in errored}["h3_antiburn_universal_v1.safetensors"]
            self.assertFalse(errored_antiburn["available"])
            self.assertIsNone(errored_antiburn["size_bytes"])
            self.assertNotIn("local_sha256", errored_antiburn)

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

    def test_sha256_cache_5_tuple_invalidation_lru_eviction_and_thread_safety(self):
        import os
        from concurrent.futures import ThreadPoolExecutor

        weights_manifest.clear_caches()
        self.addCleanup(weights_manifest.clear_caches)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / "weight.safetensors"
            payload_v1 = b"0123456789abcdef"
            payload_v2 = b"fedcba9876543210"
            self.assertEqual(len(payload_v1), len(payload_v2))
            target.write_bytes(payload_v1)

            expected_v1 = hashlib.sha256(payload_v1).hexdigest()
            expected_v2 = hashlib.sha256(payload_v2).hexdigest()

            real_sha256 = hashlib.sha256
            with mock.patch.object(weights_manifest.hashlib, "sha256", wraps=real_sha256) as spy_hash:
                d1 = weights_manifest.file_sha256(target)
                d2 = weights_manifest.file_sha256(target)
                self.assertEqual(d1, expected_v1)
                self.assertEqual(d2, expected_v1)
                # Second call must hit the 5-tuple cache without re-hashing
                self.assertEqual(spy_hash.call_count, 1)

                # Atomic same-size replacement preserving st_mtime_ns must invalidate via st_ino / st_ctime_ns
                orig_st = os.stat(target)
                replacement = root / "weight.tmp"
                replacement.write_bytes(payload_v2)
                os.utime(replacement, ns=(orig_st.st_atime_ns, orig_st.st_mtime_ns))
                os.replace(replacement, target)

                d3 = weights_manifest.file_sha256(target)
                self.assertEqual(d3, expected_v2)
                self.assertEqual(spy_hash.call_count, 2)

            # Bounded LRU eviction (max 128 entries)
            weights_manifest.clear_caches()
            max_entries = weights_manifest._SHA256_CACHE_MAX_ENTRIES
            self.assertEqual(max_entries, 128)
            files = []
            for idx in range(max_entries + 10):
                fp = root / f"f_{idx:03d}.safetensors"
                fp.write_bytes(f"payload-{idx:03d}".encode())
                files.append(fp)
                weights_manifest.file_sha256(fp)
            self.assertEqual(len(weights_manifest._SHA256_CACHE), max_entries)

            # Concurrent reads across threads stay consistent
            def _hash_one(fp: Path) -> tuple[str, str]:
                return weights_manifest.file_sha256(fp), hashlib.sha256(fp.read_bytes()).hexdigest()

            with ThreadPoolExecutor(max_workers=8) as pool:
                results = list(pool.map(_hash_one, files[-32:]))
            for got, want in results:
                self.assertEqual(got, want)

    def test_resolve_bundled_weight_manifest_version_bump_fallback_and_pure_stdlib(self):
        import os

        weights_manifest.clear_caches()
        self.addCleanup(weights_manifest.clear_caches)

        # Guardrail: weights_manifest.py and continuity_resolution.py must remain pure-stdlib
        for rel in ("weights_manifest.py", "continuity_resolution.py"):
            tree = ast.parse((ROOT / "h3_continuity" / rel).read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        self.assertNotIn(alias.name.split(".")[0], {"torch", "safetensors"})
                elif isinstance(node, ast.ImportFrom):
                    mod = (node.module or "").split(".")[0]
                    self.assertNotIn(mod, {"torch", "safetensors"})

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # Missing manifest falls back to default constants
            fname, path, entry = weights_manifest.resolve_bundled_weight("seam_lora", weights_dir=root)
            self.assertEqual(fname, weights_manifest.SEAM_LORA_FILENAME)
            self.assertEqual(path, root / weights_manifest.SEAM_LORA_FILENAME)
            self.assertIsNone(entry)

            # Manifest version bump (v1 -> v2) resolves v2 for both dit_lora and seam_lora alias
            manifest_v2 = {
                "manifest_version": 1,
                "artifacts": {
                    "h3_seam_continuity_lora_v2.safetensors": {
                        "filename": "h3_seam_continuity_lora_v2.safetensors",
                        "kind": "dit_lora",
                        "version": "v2",
                        "storage": "bundled",
                        "sha256": "a" * 64,
                    },
                    "h3_seam_transition_adapter_v2.safetensors": {
                        "filename": "h3_seam_transition_adapter_v2.safetensors",
                        "kind": "seam_adapter",
                        "version": "v2",
                        "storage": "bundled",
                        "sha256": "b" * 64,
                    },
                    "h3_vae_roundtrip_calibrator_v2.safetensors": {
                        "filename": "h3_vae_roundtrip_calibrator_v2.safetensors",
                        "kind": "vae_calibrator",
                        "version": "v2",
                        "storage": "bundled",
                        "sha256": "c" * 64,
                    },
                },
            }
            manifest_path = root / "manifest.json"
            manifest_path.write_text(json.dumps(manifest_v2), encoding="utf-8")

            for kind, expected_name in (
                ("seam_lora", "h3_seam_continuity_lora_v2.safetensors"),
                ("dit_lora", "h3_seam_continuity_lora_v2.safetensors"),
                ("seam_adapter", "h3_seam_transition_adapter_v2.safetensors"),
                ("vae_calibrator", "h3_vae_roundtrip_calibrator_v2.safetensors"),
            ):
                fname, path, entry = weights_manifest.resolve_bundled_weight(kind, weights_dir=root)
                self.assertEqual(fname, expected_name)
                self.assertEqual(path, root / expected_name)
                self.assertIsNotNone(entry)

            # Same-size atomic manifest replace preserving st_mtime_ns invalidates _MANIFEST_CACHE
            orig_st = os.stat(manifest_path)
            manifest_v3_text = json.dumps(manifest_v2).replace("_v2.safetensors", "_v3.safetensors")
            self.assertEqual(len(manifest_v3_text.encode("utf-8")), orig_st.st_size)
            tmp_manifest = root / "manifest.tmp"
            tmp_manifest.write_text(manifest_v3_text, encoding="utf-8")
            os.utime(tmp_manifest, ns=(orig_st.st_atime_ns, orig_st.st_mtime_ns))
            os.replace(tmp_manifest, manifest_path)

            fname3, path3, _ = weights_manifest.resolve_bundled_weight("seam_lora", weights_dir=root)
            self.assertEqual(fname3, "h3_seam_continuity_lora_v3.safetensors")
            self.assertEqual(path3, root / "h3_seam_continuity_lora_v3.safetensors")

    def test_continuity_resolution_and_run_record_follow_manifest_and_monkeypatches(self):
        from h3_continuity import continuity_resolution, run_record

        weights_manifest.clear_caches()
        self.addCleanup(weights_manifest.clear_caches)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            v2_names = {
                "seam_lora": "h3_seam_continuity_lora_v2.safetensors",
                "seam_adapter": "h3_seam_transition_adapter_v2.safetensors",
                "vae_calibrator": "h3_vae_roundtrip_calibrator_v2.safetensors",
            }
            manifest_v2 = {
                "manifest_version": 1,
                "artifacts": {
                    v2_names["seam_lora"]: {
                        "filename": v2_names["seam_lora"],
                        "kind": "dit_lora",
                        "version": "v2",
                        "storage": "bundled",
                    },
                    v2_names["seam_adapter"]: {
                        "filename": v2_names["seam_adapter"],
                        "kind": "seam_adapter",
                        "version": "v2",
                        "storage": "bundled",
                    },
                    v2_names["vae_calibrator"]: {
                        "filename": v2_names["vae_calibrator"],
                        "kind": "vae_calibrator",
                        "version": "v2",
                        "storage": "bundled",
                    },
                },
            }
            (root / "manifest.json").write_text(json.dumps(manifest_v2), encoding="utf-8")
            for name in v2_names.values():
                (root / name).write_bytes(f"bytes-{name}".encode())

            fake_lc = types.SimpleNamespace(
                WEIGHTS_DIR=root,
                SEAM_LORA_FILENAME=weights_manifest.SEAM_LORA_FILENAME,
                SEAM_ADAPTER_FILENAME=weights_manifest.SEAM_ADAPTER_FILENAME,
                VAE_CALIBRATOR_FILENAME=weights_manifest.VAE_CALIBRATOR_FILENAME,
            )
            with mock.patch.dict(sys.modules, {"h3_continuity.learned_continuity": fake_lc}):
                self.assertEqual(continuity_resolution.seam_lora_filename(), v2_names["seam_lora"])
                self.assertEqual(continuity_resolution.seam_lora_path(), root / v2_names["seam_lora"])
                self.assertEqual(continuity_resolution.seam_adapter_filename(), v2_names["seam_adapter"])
                self.assertEqual(continuity_resolution.seam_adapter_path(), root / v2_names["seam_adapter"])
                self.assertEqual(continuity_resolution.vae_calibrator_filename(), v2_names["vae_calibrator"])
                self.assertEqual(continuity_resolution.vae_calibrator_path(), root / v2_names["vae_calibrator"])

                prompt = {
                    "m": {"class_type": "UNETLoader", "inputs": {"unet_name": "base.safetensors"}},
                    "tl": {
                        "class_type": "H3C_Timeline",
                        "inputs": {"timeline": json.dumps({"version": 1, "boxes": [], "vae_calibrator_strength": 0.8})},
                    },
                    "cont": {
                        "class_type": "H3C_ContinuationModel",
                        "inputs": {"model": ["m", 0], "seam_lora_strength": 0.6, "seam_lora_scoped": True},
                    },
                    "prot": {
                        "class_type": "H3C_ContinuityProtection",
                        "inputs": {
                            "model": ["cont", 0],
                            "segment": ["tl", 3],
                            "enabled": True,
                            "seam_adapter_strength": 0.5,
                        },
                    },
                    "dec": {
                        "class_type": "H3C_ContextAVDecode",
                        "inputs": {"samples": ["prot", 0], "vae_calibrator_strength": 0.9},
                    },
                }
                fingerprinted_paths: list[Path] = []

                def _fake_fp(path):
                    fingerprinted_paths.append(Path(path))
                    return f"fp:{Path(path).name}"

                with mock.patch.object(run_record, "_weight_fingerprint_for_path", side_effect=_fake_fp):
                    gen = run_record.generation(prompt, "dec", continues=True, protection_active=True)
                self.assertEqual(
                    gen["loras"],
                    [{"name": v2_names["seam_lora"], "strength": 0.6, "scoped": True}],
                )
                self.assertEqual(
                    gen["bundled_weights"],
                    [
                        {"kind": "vae_calibrator", "name": v2_names["vae_calibrator"], "strength": 0.8},
                        {"kind": "seam_adapter", "name": v2_names["seam_adapter"], "strength": 0.5},
                    ],
                )
                for expected_name in v2_names.values():
                    self.assertIn(expected_name, gen["fingerprints"])
                    self.assertIn(root / expected_name, fingerprinted_paths)

                # Live monkeypatch override on learned_continuity filename still takes precedence
                fake_lc.SEAM_LORA_FILENAME = "override_lora.safetensors"
                self.assertEqual(continuity_resolution.seam_lora_filename(), "override_lora.safetensors")
                self.assertEqual(continuity_resolution.seam_lora_path(), root / "override_lora.safetensors")

    def test_resolve_bundled_weight_returns_deepcopy_without_poisoning_cache(self):
        weights_manifest.clear_caches()
        self.addCleanup(weights_manifest.clear_caches)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            manifest = {
                "manifest_version": 1,
                "artifacts": {
                    "seam_v2.safetensors": {
                        "filename": "seam_v2.safetensors",
                        "kind": "dit_lora",
                        "storage": "bundled",
                        "sha256": "abc123",
                        "nested": {"tag": "orig"},
                    },
                },
            }
            (root / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")

            _, _, entry1 = weights_manifest.resolve_bundled_weight("seam_lora", weights_dir=root)
            self.assertIsNotNone(entry1)
            entry1["sha256"] = "poisoned"
            entry1["nested"]["tag"] = "mutated"

            _, _, entry2 = weights_manifest.resolve_bundled_weight("seam_lora", weights_dir=root)
            self.assertEqual(entry2["sha256"], "abc123")
            self.assertEqual(entry2["nested"]["tag"], "orig")

    def test_default_weights_dir_monkeypatch_respected_by_resolution_and_listing(self):
        from h3_continuity import continuity_resolution

        weights_manifest.clear_caches()
        self.addCleanup(weights_manifest.clear_caches)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fname = "h3_seam_continuity_lora_v9.safetensors"
            manifest = {
                "manifest_version": 1,
                "artifacts": {
                    fname: {
                        "filename": fname,
                        "kind": "dit_lora",
                        "version": "v9",
                        "storage": "bundled",
                    },
                },
            }
            (root / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
            (root / fname).write_bytes(b"v9-weights")

            fake_lc = types.SimpleNamespace(
                WEIGHTS_DIR=continuity_resolution._INITIAL_WEIGHTS_DIR,
                SEAM_LORA_FILENAME=weights_manifest.SEAM_LORA_FILENAME,
            )
            with (
                mock.patch.object(weights_manifest, "DEFAULT_WEIGHTS_DIR", root),
                mock.patch.dict(sys.modules, {"h3_continuity.learned_continuity": fake_lc}),
            ):
                self.assertEqual(continuity_resolution.seam_lora_filename(), fname)
                self.assertEqual(continuity_resolution.seam_lora_path(), root / fname)
                listed = weights_manifest.list_continuity_weights()
                self.assertEqual(len(listed), 1)
                self.assertEqual(listed[0]["filename"], fname)
                self.assertTrue(listed[0]["available"])

    def test_serializes_recipe_download_url_storage_note_and_normalizes_malformed_values(self):
        weights_manifest.clear_caches()
        self.addCleanup(weights_manifest.clear_caches)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            custom_bytes = b"custom-bundled-lora"
            (root / "h3_custom_bundled_v1.safetensors").write_bytes(custom_bytes)

            manifest = {
                "manifest_version": 1,
                "artifacts": {
                    "h3_custom_bundled_v1.safetensors": {
                        "filename": "h3_custom_bundled_v1.safetensors",
                        "kind": "dit_lora",
                        "version": "v1",
                        "storage": "bundled",
                        "recipe": "  configs/training/custom_bundled.yaml  ",
                        "storage_note": "  Custom bundled note  ",
                        "compatible_nodes": ["H3C_ClipLoraRouter"],
                        "size_bytes": len(custom_bytes),
                        "sha256": hashlib.sha256(custom_bytes).hexdigest(),
                    },
                    "h3_published_external_v1.safetensors": {
                        "filename": "h3_published_external_v1.safetensors",
                        "kind": "dit_lora",
                        "version": "v1",
                        "storage": "external",
                        "external_status": "published",
                        "recipe": " configs/training/custom_external.yaml ",
                        "download_url": "  https://huggingface.co/example/h3_published_external_v1.safetensors  ",
                        "storage_note": "  Sync from release bucket into models/loras/.  ",
                        "compatible_nodes": ["H3C_ContinuationModel", "H3C_ClipLoraRouter"],
                        "size_bytes": 12345678,
                        "sha256": "a" * 64,
                    },
                    "h3_malformed_external_v1.safetensors": {
                        "filename": "h3_malformed_external_v1.safetensors",
                        "kind": "dit_lora",
                        "version": "v1",
                        "storage": "external",
                        "external_status": "unpublished",
                        "recipe": ["not", "a", "string"],
                        "download_url": 12345,
                        "storage_note": "   ",
                        "compatible_nodes": ["H3C_ClipLoraRouter"],
                    },
                    "h3_malformed_bundled_v1.safetensors": {
                        "filename": "h3_malformed_bundled_v1.safetensors",
                        "kind": "dit_lora",
                        "version": "v1",
                        "storage": "bundled",
                        "recipe": "   ",
                        "download_url": "   ",
                        "storage_note": {"bad": True},
                        "compatible_nodes": ["H3C_ClipLoraRouter"],
                    },
                },
            }
            (root / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")

            by_name = {
                item["filename"]: item
                for item in weights_manifest.list_continuity_weights(weights_dir=root)
            }

            bundled = by_name["h3_custom_bundled_v1.safetensors"]
            self.assertEqual(bundled["recipe"], "configs/training/custom_bundled.yaml")
            self.assertEqual(bundled["storage_note"], "Custom bundled note")
            self.assertNotIn("download_url", bundled)

            published = by_name["h3_published_external_v1.safetensors"]
            self.assertEqual(published["recipe"], "configs/training/custom_external.yaml")
            self.assertEqual(
                published["download_url"],
                "https://huggingface.co/example/h3_published_external_v1.safetensors",
            )
            self.assertEqual(published["storage_note"], "Sync from release bucket into models/loras/.")

            malformed_ext = by_name["h3_malformed_external_v1.safetensors"]
            self.assertNotIn("recipe", malformed_ext)
            self.assertNotIn("storage_note", malformed_ext)
            self.assertIn("download_url", malformed_ext)
            self.assertIsNone(malformed_ext["download_url"])

            malformed_bundled = by_name["h3_malformed_bundled_v1.safetensors"]
            self.assertNotIn("recipe", malformed_bundled)
            self.assertNotIn("storage_note", malformed_bundled)
            self.assertIn("download_url", malformed_bundled)
            self.assertIsNone(malformed_bundled["download_url"])

    def test_bundled_symlink_and_path_traversal_rejected_in_list_continuity_weights(self):
        import os

        weights_manifest.clear_caches()
        self.addCleanup(weights_manifest.clear_caches)

        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            weights_dir = base / "weights"
            weights_dir.mkdir()
            outside = base / "outside.safetensors"
            outside_bytes = b"outside-weight-bytes"
            outside_sha = hashlib.sha256(outside_bytes).hexdigest()
            outside.write_bytes(outside_bytes)

            outside_dir = base / "outside_dir"
            outside_dir.mkdir()
            (outside_dir / "nested.safetensors").write_bytes(outside_bytes)

            leaf_link = weights_dir / "linked.safetensors"
            dir_link = weights_dir / "linked_dir"
            symlinks_supported = True
            try:
                os.symlink(outside, leaf_link)
                os.symlink(outside_dir, dir_link, target_is_directory=True)
            except (OSError, NotImplementedError):
                symlinks_supported = False

            manifest = {
                "manifest_version": 1,
                "artifacts": {
                    "traversal": {
                        "filename": "../outside.safetensors",
                        "kind": "dit_lora",
                        "version": "v1",
                        "storage": "bundled",
                        "size_bytes": len(outside_bytes),
                        "sha256": outside_sha,
                    },
                    "absolute_lora": {
                        "filename": str(outside),
                        "kind": "dit_lora",
                        "version": "v1",
                        "storage": "bundled",
                        "size_bytes": len(outside_bytes),
                        "sha256": outside_sha,
                    },
                    "absolute_adapter": {
                        "filename": str(outside_dir / "nested.safetensors"),
                        "kind": "seam_adapter",
                        "version": "v1",
                        "storage": "bundled",
                        "size_bytes": len(outside_bytes),
                        "sha256": outside_sha,
                    },
                },
            }
            if symlinks_supported:
                manifest["artifacts"]["linked.safetensors"] = {
                    "filename": "linked.safetensors",
                    "kind": "dit_lora",
                    "version": "v1",
                    "storage": "bundled",
                    "size_bytes": len(outside_bytes),
                    "sha256": outside_sha,
                }
                manifest["artifacts"]["linked_dir/nested.safetensors"] = {
                    "filename": "linked_dir/nested.safetensors",
                    "kind": "vae_calibrator",
                    "version": "v1",
                    "storage": "bundled",
                    "size_bytes": len(outside_bytes),
                    "sha256": outside_sha,
                }
            (weights_dir / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")

            resolver_calls: list[str] = []

            def _tracking_resolver(name: str) -> str | None:
                resolver_calls.append(name)
                return str(outside)

            items = weights_manifest.list_continuity_weights(
                weights_dir=weights_dir,
                installed_loras=["../outside.safetensors", str(outside), "linked.safetensors"],
                lora_path_resolver=_tracking_resolver,
            )
            by_name = {item["filename"]: item for item in items}

            self.assertEqual(resolver_calls, [])
            self.assertFalse(by_name["../outside.safetensors"]["available"])
            self.assertFalse(by_name["../outside.safetensors"]["sha256_verified"])
            self.assertFalse(by_name["../outside.safetensors"]["installed_in_loras"])
            self.assertFalse(by_name["../outside.safetensors"]["installed_sha256_verified"])
            self.assertFalse(by_name[str(outside)]["available"])
            self.assertFalse(by_name[str(outside)]["sha256_verified"])
            self.assertFalse(by_name[str(outside)]["installed_in_loras"])
            self.assertFalse(by_name[str(outside)]["installed_sha256_verified"])
            self.assertFalse(by_name[str(outside_dir / "nested.safetensors")]["available"])
            self.assertFalse(by_name[str(outside_dir / "nested.safetensors")]["sha256_verified"])
            if symlinks_supported:
                self.assertFalse(by_name["linked.safetensors"]["available"])
                self.assertFalse(by_name["linked.safetensors"]["sha256_verified"])
                self.assertFalse(by_name["linked.safetensors"]["installed_in_loras"])
                self.assertFalse(by_name["linked.safetensors"]["installed_sha256_verified"])
                self.assertFalse(by_name["linked_dir/nested.safetensors"]["available"])
                self.assertFalse(by_name["linked_dir/nested.safetensors"]["sha256_verified"])

    def test_bundled_junction_rejected_via_mock_on_all_platforms(self):
        import os

        weights_manifest.clear_caches()
        self.addCleanup(weights_manifest.clear_caches)

        with tempfile.TemporaryDirectory() as tmp:
            weights_dir = Path(tmp) / "weights"
            weights_dir.mkdir()
            payload = b"regular-weight-bytes"
            payload_sha = hashlib.sha256(payload).hexdigest()

            leaf_file = weights_dir / "junction_leaf.safetensors"
            leaf_file.write_bytes(payload)
            junction_dir = weights_dir / "junction_dir"
            junction_dir.mkdir()
            nested_file = junction_dir / "nested.safetensors"
            nested_file.write_bytes(payload)

            manifest = {
                "manifest_version": 1,
                "artifacts": {
                    "junction_leaf.safetensors": {
                        "filename": "junction_leaf.safetensors",
                        "kind": "dit_lora",
                        "version": "v1",
                        "storage": "bundled",
                        "size_bytes": len(payload),
                        "sha256": payload_sha,
                    },
                    "junction_dir/nested.safetensors": {
                        "filename": "junction_dir/nested.safetensors",
                        "kind": "vae_calibrator",
                        "version": "v1",
                        "storage": "bundled",
                        "size_bytes": len(payload),
                        "sha256": payload_sha,
                    },
                },
            }
            (weights_dir / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")

            blocked = {
                Path(os.path.abspath(leaf_file)),
                Path(os.path.abspath(junction_dir)),
            }
            real_is_link = weights_manifest._is_link_or_junction
            resolver_calls: list[str] = []

            def _tracking_resolver(name: str) -> str | None:
                resolver_calls.append(name)
                return str(leaf_file)

            with mock.patch.object(
                weights_manifest,
                "_is_link_or_junction",
                side_effect=lambda p: Path(os.path.abspath(p)) in blocked or real_is_link(p),
            ):
                items = weights_manifest.list_continuity_weights(
                    weights_dir=weights_dir,
                    installed_loras=["junction_leaf.safetensors"],
                    lora_path_resolver=_tracking_resolver,
                )

            by_name = {item["filename"]: item for item in items}
            self.assertEqual(resolver_calls, [])
            self.assertFalse(by_name["junction_leaf.safetensors"]["available"])
            self.assertFalse(by_name["junction_leaf.safetensors"]["sha256_verified"])
            self.assertFalse(by_name["junction_leaf.safetensors"]["installed_in_loras"])
            self.assertFalse(by_name["junction_leaf.safetensors"]["installed_sha256_verified"])
            self.assertFalse(by_name["junction_dir/nested.safetensors"]["available"])
            self.assertFalse(by_name["junction_dir/nested.safetensors"]["sha256_verified"])

    def test_bundled_dit_lora_verifies_installed_models_loras_copy(self):
        weights_manifest.clear_caches()
        self.addCleanup(weights_manifest.clear_caches)

        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            weights_dir = base / "weights"
            loras_dir = base / "models_loras"
            weights_dir.mkdir()
            loras_dir.mkdir()

            lora_name = "h3_seam_continuity_lora_v1.safetensors"
            adapter_name = "h3_seam_transition_adapter_v1.safetensors"
            valid_bytes = b"valid-seam-lora-bytes"
            corrupt_bytes = b"corrupted-seam-lora-bytes"
            adapter_bytes = b"valid-adapter-bytes"
            valid_sha = hashlib.sha256(valid_bytes).hexdigest()
            adapter_sha = hashlib.sha256(adapter_bytes).hexdigest()

            (weights_dir / lora_name).write_bytes(valid_bytes)
            (weights_dir / adapter_name).write_bytes(adapter_bytes)
            manifest = {
                "manifest_version": 1,
                "artifacts": {
                    lora_name: {
                        "filename": lora_name,
                        "kind": "dit_lora",
                        "version": "v1",
                        "storage": "bundled",
                        "compatible_nodes": ["H3C_ContinuationModel", "H3C_ClipLoraRouter"],
                        "size_bytes": len(valid_bytes),
                        "sha256": valid_sha,
                    },
                    adapter_name: {
                        "filename": adapter_name,
                        "kind": "seam_adapter",
                        "version": "v1",
                        "storage": "bundled",
                        "compatible_nodes": ["H3C_ContinuityProtection"],
                        "size_bytes": len(adapter_bytes),
                        "sha256": adapter_sha,
                    },
                },
            }
            (weights_dir / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")

            # 1. Not installed in models/loras/
            not_installed = {
                item["filename"]: item
                for item in weights_manifest.list_continuity_weights(
                    weights_dir=weights_dir,
                    installed_loras=[],
                    lora_path_resolver=lambda name: None,
                )
            }
            self.assertTrue(not_installed[lora_name]["available"])
            self.assertTrue(not_installed[lora_name]["sha256_verified"])
            self.assertFalse(not_installed[lora_name]["installed_in_loras"])
            self.assertFalse(not_installed[lora_name]["installed_sha256_verified"])
            self.assertNotIn("installed_in_loras", not_installed[adapter_name])
            self.assertNotIn("installed_sha256_verified", not_installed[adapter_name])

            # 2. Valid copy in models/loras/ (including subfolder path)
            installed_copy = loras_dir / "h3" / lora_name
            installed_copy.parent.mkdir(parents=True, exist_ok=True)
            installed_copy.write_bytes(valid_bytes)
            valid_items = {
                item["filename"]: item
                for item in weights_manifest.list_continuity_weights(
                    weights_dir=weights_dir,
                    installed_loras=[f"h3/{lora_name}"],
                    lora_path_resolver=lambda name: str(installed_copy) if lora_name in name else None,
                )
            }
            self.assertTrue(valid_items[lora_name]["available"])
            self.assertTrue(valid_items[lora_name]["sha256_verified"])
            self.assertTrue(valid_items[lora_name]["installed_in_loras"])
            self.assertTrue(valid_items[lora_name]["installed_sha256_verified"])

            # 3. Corrupted copy in models/loras/ keeps bundled available/sha256_verified True,
            #    but marks installed_sha256_verified False.
            installed_copy.write_bytes(corrupt_bytes)
            corrupt_items = {
                item["filename"]: item
                for item in weights_manifest.list_continuity_weights(
                    weights_dir=weights_dir,
                    installed_loras=[f"h3/{lora_name}"],
                    lora_path_resolver=lambda name: str(installed_copy) if lora_name in name else None,
                )
            }
            self.assertTrue(corrupt_items[lora_name]["available"])
            self.assertTrue(corrupt_items[lora_name]["sha256_verified"])
            self.assertTrue(corrupt_items[lora_name]["installed_in_loras"])
            self.assertFalse(corrupt_items[lora_name]["installed_sha256_verified"])

            # 4. Resolver returning None or raising OSError never crashes and sets installed_sha256_verified False
            none_resolved = {
                item["filename"]: item
                for item in weights_manifest.list_continuity_weights(
                    weights_dir=weights_dir,
                    installed_loras=[lora_name],
                    lora_path_resolver=lambda name: None,
                )
            }
            self.assertTrue(none_resolved[lora_name]["installed_in_loras"])
            self.assertFalse(none_resolved[lora_name]["installed_sha256_verified"])

            def _boom(_name):
                raise OSError("resolver failed")

            err_resolved = {
                item["filename"]: item
                for item in weights_manifest.list_continuity_weights(
                    weights_dir=weights_dir,
                    installed_loras=[lora_name],
                    lora_path_resolver=_boom,
                )
            }
            self.assertTrue(err_resolved[lora_name]["installed_in_loras"])
            self.assertFalse(err_resolved[lora_name]["installed_sha256_verified"])


if __name__ == "__main__":
    unittest.main()
