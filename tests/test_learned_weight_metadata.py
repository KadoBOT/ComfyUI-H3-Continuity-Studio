"""Host-only stdlib unit tests for unified learned weight metadata across
continuity_resolution, disk_cache fingerprinting, run_record provenance, and vram_fit.

Runs without ComfyUI, torch, or safetensors.
"""

from __future__ import annotations

import ast
import math
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
H3_DIR = ROOT / "h3_continuity"
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from h3_continuity import continuity_resolution, run_record, vram_fit  # noqa: E402

GIB = 1024 ** 3
MIB = 1024 ** 2

WEIGHT_INPUT_NAMES = frozenset({
    "seam_lora_strength",
    "seam_adapter_strength",
    "vae_calibrator_strength",
    "calibrator_blend",
    "calibrator_weights",
    "lora_weights",
    "adapter_weights",
    "lora_path",
})


def _discover_h3c_classes() -> dict[str, tuple[Path, ast.ClassDef, list[str]]]:
    """Walk all h3_continuity/*.py files (including nested guarded blocks) to discover H3C_* classes and schema inputs."""
    found: dict[str, tuple[Path, ast.ClassDef, list[str]]] = {}
    for py_path in sorted(H3_DIR.glob("*.py")):
        tree = ast.parse(py_path.read_text(encoding="utf-8"), filename=str(py_path))
        for stmt in ast.walk(tree):
            if not isinstance(stmt, ast.ClassDef) or not stmt.name.startswith("H3C_"):
                continue
            inputs: list[str] = []
            for item in stmt.body:
                if isinstance(item, ast.FunctionDef) and item.name == "define_schema":
                    for sub in ast.walk(item):
                        if isinstance(sub, ast.keyword) and sub.arg == "inputs" and isinstance(sub.value, ast.List):
                            for elt in sub.value.elts:
                                if isinstance(elt, ast.Call) and elt.args and isinstance(elt.args[0], ast.Constant):
                                    inputs.append(str(elt.args[0].value))
            found[stmt.name] = (py_path, stmt, inputs)
    return found


def _patch_fake_models(sizes_by_name: dict[str, int], *, lora_roots: list[str] | tuple[str, ...] | None = None):
    fake_fp = types.ModuleType("folder_paths")

    def fake_get_full_path(folder, filename):
        if (folder, filename) in sizes_by_name:
            return f"/fake/{folder}/{filename}"
        if filename in sizes_by_name:
            return f"/fake/{folder}/{filename}"
        return None

    fake_fp.get_full_path = fake_get_full_path
    if lora_roots is not None:
        roots = [str(r) for r in lora_roots]
        fake_fp.get_folder_paths = lambda folder: list(roots) if folder == "loras" else []
    real_getsize = os.path.getsize

    def fake_getsize(path):
        path_str = str(path)
        if path_str.startswith("/fake/"):
            parts = path_str.split("/")
            folder, filename = parts[-2], parts[-1]
            if (folder, filename) in sizes_by_name:
                return sizes_by_name[(folder, filename)]
            if filename in sizes_by_name:
                return sizes_by_name[filename]
            raise FileNotFoundError(path)
        return real_getsize(path)

    return (
        mock.patch.dict(sys.modules, {"folder_paths": fake_fp}),
        mock.patch("os.path.getsize", side_effect=fake_getsize),
    )


class SchemaDriftGuardrailTest(unittest.TestCase):
    def test_continuity_resolution_has_no_heavy_top_level_imports(self):
        tree = ast.parse((H3_DIR / "continuity_resolution.py").read_text(encoding="utf-8"))
        forbidden = ("torch", "safetensors", "comfy", "folder_paths")
        for stmt in tree.body:
            if isinstance(stmt, ast.Import):
                for alias in stmt.names:
                    self.assertFalse(
                        alias.name.startswith(forbidden),
                        f"Forbidden top-level import {alias.name!r} in continuity_resolution.py",
                    )
            elif isinstance(stmt, ast.ImportFrom) and stmt.module:
                self.assertFalse(
                    stmt.module.startswith(forbidden),
                    f"Forbidden top-level import from {stmt.module!r} in continuity_resolution.py",
                )

    def test_every_weight_loading_h3c_node_is_registered_and_fingerprinted(self):
        # Deprecated compatibility-only inputs ignored at runtime must stay deregistered.
        deprecated_ignored_inputs = {
            ("H3C_ContextAVDecode", "vae_calibrator_strength"),
            ("H3C_ExportContinuousLatent", "vae_calibrator_strength"),
        }
        discovered = _discover_h3c_classes()
        weight_nodes: dict[str, list[str]] = {}
        for node_id, (_path, _cls, inputs) in discovered.items():
            matched = [
                inp for inp in inputs
                if (inp in WEIGHT_INPUT_NAMES or inp.endswith("_weights") or inp.endswith("_lora_strength"))
                and (node_id, inp) not in deprecated_ignored_inputs
            ]
            if matched:
                weight_nodes[node_id] = matched

        for deregistered in ("H3C_ContextAVDecode", "H3C_ExportContinuousLatent"):
            self.assertNotIn(deregistered, continuity_resolution.NODE_WEIGHT_SPECS)
            self.assertNotIn(deregistered, continuity_resolution.BUNDLED_WEIGHT_SPECS["vae_calibrator"].nodes)

        for expected in (
            "H3C_ContinuationModel",
            "H3C_ClipLoraRouter",
            "H3C_ContinuityProtection",
            "H3C_LearnedContinuity",
            "H3C_SeamLatentPolish",
            "H3C_SceneMemoryLoRA",
        ):
            self.assertIn(expected, weight_nodes, f"Expected weight-loading node {expected} to be discovered")

        for node_id, matched_inputs in weight_nodes.items():
            self.assertIn(
                node_id,
                continuity_resolution.NODE_WEIGHT_SPECS,
                f"Weight-loading node {node_id} (inputs={matched_inputs}) is missing from continuity_resolution.NODE_WEIGHT_SPECS",
            )
            specs = continuity_resolution.NODE_WEIGHT_SPECS[node_id]
            registered_inputs = set()
            for spec in specs:
                registered_inputs.add(spec.strength_input)
                if spec.enabled_input:
                    registered_inputs.add(spec.enabled_input)
                if spec.filename_input:
                    registered_inputs.add(spec.filename_input)
                if spec.path_input:
                    registered_inputs.add(spec.path_input)
                if spec.scoped_input:
                    registered_inputs.add(spec.scoped_input)
            for inp in matched_inputs:
                self.assertIn(
                    inp,
                    registered_inputs,
                    f"Node {node_id} input {inp!r} is not modeled in NODE_WEIGHT_SPECS",
                )

        # Every registered node in NODE_WEIGHT_SPECS must match its define_schema inputs and define fingerprint_inputs.
        for node_id, specs in continuity_resolution.NODE_WEIGHT_SPECS.items():
            self.assertIn(node_id, discovered, f"Registered node {node_id} not found in h3_continuity/*.py")
            py_path, cls_node, schema_inputs = discovered[node_id]
            schema_set = set(schema_inputs)
            for spec in specs:
                if not spec.timeline_json:
                    self.assertIn(spec.strength_input, schema_set, f"{node_id} missing {spec.strength_input}")
                if spec.enabled_input:
                    self.assertIn(spec.enabled_input, schema_set, f"{node_id} missing {spec.enabled_input}")
                if spec.filename_input:
                    self.assertIn(spec.filename_input, schema_set, f"{node_id} missing {spec.filename_input}")
                if spec.path_input:
                    self.assertIn(spec.path_input, schema_set, f"{node_id} missing {spec.path_input}")
                if spec.scoped_input:
                    self.assertIn(spec.scoped_input, schema_set, f"{node_id} missing {spec.scoped_input}")
                if spec.requires_linked_input:
                    self.assertIn(spec.requires_linked_input, schema_set, f"{node_id} missing {spec.requires_linked_input}")

            methods = {
                item.name: item
                for item in cls_node.body
                if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef))
            }
            self.assertIn(
                "fingerprint_inputs",
                methods,
                f"Registered weight node {node_id} ({py_path.name}) must define fingerprint_inputs",
            )
            fp_src = ast.unparse(methods["fingerprint_inputs"])
            self.assertTrue(
                "node_weights_fingerprint" in fp_src
                or "bundled_weight_fingerprint" in fp_src
                or "_seam_lora_fingerprint" in fp_src,
                f"{node_id}.fingerprint_inputs ({py_path.name}) must use a registry weight fingerprint helper",
            )

        # Verify vram_fit recognizes the three learned weight nodes in _KNOWN_LOADERS and VIDEO_CLASS_TYPES.
        for node_id in ("H3C_LearnedContinuity", "H3C_SeamLatentPolish", "H3C_SceneMemoryLoRA"):
            self.assertIn(node_id, vram_fit._KNOWN_LOADERS)
            self.assertIn(node_id, vram_fit.VIDEO_CLASS_TYPES)

    def test_bundled_weight_specs_and_node_weight_specs_parity(self):
        for kind, bw_spec in continuity_resolution.BUNDLED_WEIGHT_SPECS.items():
            for node_id in bw_spec.nodes:
                self.assertIn(
                    node_id,
                    continuity_resolution.NODE_WEIGHT_SPECS,
                    f"Node {node_id} in BUNDLED_WEIGHT_SPECS[{kind!r}] missing from NODE_WEIGHT_SPECS",
                )
                matches = [s for s in continuity_resolution.NODE_WEIGHT_SPECS[node_id] if s.kind == kind]
                self.assertEqual(
                    len(matches),
                    1,
                    f"Expected exactly one NODE_WEIGHT_SPECS entry for ({node_id}, {kind!r})",
                )
                nspec = matches[0]
                self.assertEqual(nspec.node_id, node_id)
                self.assertEqual(nspec.strength_input, bw_spec.strength_input)
                self.assertEqual(nspec.enabled_input, bw_spec.enabled_input)
                self.assertEqual(nspec.scoped_input, bw_spec.scoped_input)
                self.assertEqual(nspec.requires_continues, bw_spec.requires_continues)
                self.assertEqual(nspec.provenance_bucket, bw_spec.provenance_bucket)
                self.assertEqual(nspec.timeline_json, node_id in bw_spec.timeline_json_nodes)


class NodeWeightsFingerprintTest(unittest.TestCase):
    def _bump_file(self, path: Path, payload: bytes) -> None:
        path.write_bytes(payload)
        st = os.stat(path)
        os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns + 2_000_000))

    def test_learned_continuity_fingerprint_invalidates_on_in_place_weight_change(self):
        with tempfile.TemporaryDirectory() as tmp:
            wdir = Path(tmp)
            cal = wdir / "custom_cal.safetensors"
            lora = wdir / "custom_lora.safetensors"
            cal.write_bytes(b"cal-v1" * 32)
            lora.write_bytes(b"lora-v1" * 32)

            inputs = {
                "enable_vae_calibrator": True,
                "calibrator_weights": "custom_cal.safetensors",
                "calibrator_blend": 1.0,
                "enable_seam_lora": True,
                "lora_weights": "custom_lora.safetensors",
                "seam_lora_strength": 0.65,
                "seam_scoped": True,
            }
            with mock.patch.object(continuity_resolution, "WEIGHTS_DIR", wdir):
                fp1 = continuity_resolution.node_weights_fingerprint("H3C_LearnedContinuity", inputs)
                fp1_repeat = continuity_resolution.node_weights_fingerprint("H3C_LearnedContinuity", inputs)
                self.assertEqual(fp1, fp1_repeat)

                self._bump_file(cal, b"cal-v2" * 32)
                fp2 = continuity_resolution.node_weights_fingerprint("H3C_LearnedContinuity", inputs)
                self.assertNotEqual(fp1, fp2)

                self._bump_file(lora, b"lora-v2" * 32)
                fp3 = continuity_resolution.node_weights_fingerprint("H3C_LearnedContinuity", inputs)
                self.assertNotEqual(fp2, fp3)

                # Disabled toggles produce deterministic "off" sentinels unaffected by file edits.
                disabled = {**inputs, "enable_vae_calibrator": False, "enable_seam_lora": False}
                fp_off_1 = continuity_resolution.node_weights_fingerprint("H3C_LearnedContinuity", disabled)
                self._bump_file(cal, b"cal-v3" * 32)
                self._bump_file(lora, b"lora-v3" * 32)
                fp_off_2 = continuity_resolution.node_weights_fingerprint("H3C_LearnedContinuity", disabled)
                self.assertEqual(fp_off_1, fp_off_2)
                self.assertEqual(fp_off_1, (("vae_calibrator", "off"), ("seam_lora", "off")))

                # Linked filename or invalid strength fails closed with NaN.
                self.assertTrue(math.isnan(continuity_resolution.node_weights_fingerprint(
                    "H3C_LearnedContinuity", {**inputs, "lora_weights": None}
                )))
                self.assertTrue(math.isnan(continuity_resolution.node_weights_fingerprint(
                    "H3C_LearnedContinuity", {**inputs, "seam_lora_strength": float("nan")}
                )))

    def test_seam_latent_polish_fingerprint_invalidates_on_in_place_weight_change(self):
        with tempfile.TemporaryDirectory() as tmp:
            wdir = Path(tmp)
            adapter = wdir / "custom_adapter.safetensors"
            adapter.write_bytes(b"adapter-v1" * 32)
            inputs = {
                "enable_seam_adapter": True,
                "adapter_weights": "custom_adapter.safetensors",
                "seam_adapter_strength": 0.60,
            }
            with mock.patch.object(continuity_resolution, "WEIGHTS_DIR", wdir):
                fp1 = continuity_resolution.node_weights_fingerprint("H3C_SeamLatentPolish", inputs)
                self._bump_file(adapter, b"adapter-v2" * 32)
                fp2 = continuity_resolution.node_weights_fingerprint("H3C_SeamLatentPolish", inputs)
                self.assertNotEqual(fp1, fp2)

                fp_zero = continuity_resolution.node_weights_fingerprint(
                    "H3C_SeamLatentPolish", {**inputs, "seam_adapter_strength": 0.0}
                )
                self.assertEqual(fp_zero, ("seam_adapter", "off"))

                self.assertTrue(math.isnan(continuity_resolution.node_weights_fingerprint(
                    "H3C_SeamLatentPolish", {**inputs, "adapter_weights": ["9", 0]}
                )))

    def test_scene_memory_lora_fingerprint_invalidates_on_external_lora_change(self):
        with tempfile.TemporaryDirectory() as tmp:
            loras_dir = Path(tmp) / "loras"
            loras_dir.mkdir()
            ext_lora = loras_dir / "scene_a.safetensors"
            ext_lora.write_bytes(b"scene-v1" * 64)
            inputs = {"enabled": True, "strength": 0.85, "lora_path": str(ext_lora)}

            fake_fp = types.ModuleType("folder_paths")
            fake_fp.get_folder_paths = lambda cat: [str(loras_dir)] if cat == "loras" else []
            fake_fp.get_full_path = (
                lambda cat, name: str(loras_dir / name)
                if cat == "loras" and (loras_dir / name).is_file()
                else None
            )
            with mock.patch.dict(sys.modules, {"folder_paths": fake_fp}):
                fp1 = continuity_resolution.node_weights_fingerprint("H3C_SceneMemoryLoRA", inputs)
                self._bump_file(ext_lora, b"scene-v2" * 64)
                fp2 = continuity_resolution.node_weights_fingerprint("H3C_SceneMemoryLoRA", inputs)
                self.assertNotEqual(fp1, fp2)

                # Online mode (blank lora_path) emits deterministic online sentinel.
                fp_online = continuity_resolution.node_weights_fingerprint(
                    "H3C_SceneMemoryLoRA", {"enabled": True, "strength": 0.85, "lora_path": ""}
                )
                self.assertEqual(fp_online, ("scene_lora", "online"))

                # Disabled / zero strength emits deterministic off sentinel.
                self.assertEqual(
                    continuity_resolution.node_weights_fingerprint(
                        "H3C_SceneMemoryLoRA", {"enabled": False, "strength": 0.85, "lora_path": str(ext_lora)}
                    ),
                    ("scene_lora", "off"),
                )
                self.assertEqual(
                    continuity_resolution.node_weights_fingerprint(
                        "H3C_SceneMemoryLoRA", {"enabled": True, "strength": 0.0, "lora_path": str(ext_lora)}
                    ),
                    ("scene_lora", "off"),
                )

                # Linked lora_path fails closed with NaN.
                self.assertTrue(math.isnan(continuity_resolution.node_weights_fingerprint(
                    "H3C_SceneMemoryLoRA", {"enabled": True, "strength": 0.85, "lora_path": None}
                )))


class RunRecordLearnedWeightsTest(unittest.TestCase):
    def test_generation_records_all_three_learned_weight_nodes_and_fingerprints(self):
        with tempfile.TemporaryDirectory() as tmp:
            wdir = Path(tmp) / "weights"
            loras_dir = Path(tmp) / "loras"
            wdir.mkdir()
            loras_dir.mkdir()
            cal_file = wdir / "my_cal.safetensors"
            lora_file = wdir / "my_seam_lora.safetensors"
            adapter_file = wdir / "my_adapter.safetensors"
            ext_lora = loras_dir / "external_scene_lora.safetensors"
            for f, payload in (
                (cal_file, b"cal-data" * 32),
                (lora_file, b"lora-data" * 32),
                (adapter_file, b"adapter-data" * 32),
                (ext_lora, b"scene-lora-data" * 64),
            ):
                f.write_bytes(payload)

            prompt = {
                "1": {"class_type": "UNETLoader", "inputs": {"unet_name": "base_h3.safetensors"}},
                "5": {"class_type": "VAELoader", "inputs": {"vae_name": "base_vae.safetensors"}},
                "2": {
                    "class_type": "H3C_LearnedContinuity",
                    "inputs": {
                        "model": ["1", 0],
                        "vae": ["5", 0],
                        "enable_vae_calibrator": True,
                        "calibrator_weights": "my_cal.safetensors",
                        "calibrator_blend": 0.9,
                        "enable_seam_lora": True,
                        "lora_weights": "my_seam_lora.safetensors",
                        "seam_lora_strength": 0.65,
                        "seam_scoped": True,
                    },
                },
                "3": {
                    "class_type": "H3C_SceneMemoryLoRA",
                    "inputs": {
                        "model": ["2", 0],
                        "enabled": True,
                        "strength": 0.85,
                        "lora_path": str(ext_lora),
                    },
                },
                "4": {
                    "class_type": "H3C_SeamLatentPolish",
                    "inputs": {
                        "latent": ["3", 0],
                        "enable_seam_adapter": True,
                        "adapter_weights": "my_adapter.safetensors",
                        "seam_adapter_strength": 0.6,
                    },
                },
            }

            fake_fp = types.ModuleType("folder_paths")
            fake_fp.get_folder_paths = lambda cat: [str(loras_dir)] if cat == "loras" else []
            fake_fp.get_full_path = (
                lambda cat, name: str(loras_dir / name)
                if cat == "loras" and (loras_dir / name).is_file()
                else None
            )
            with mock.patch.dict(sys.modules, {"folder_paths": fake_fp}), \
                    mock.patch.object(continuity_resolution, "WEIGHTS_DIR", wdir):
                gen = run_record.generation(prompt, "4", continues=False, protection_active=False)

            self.assertEqual(gen["models"], ["base_h3.safetensors"])
            self.assertIn(
                {"name": "my_seam_lora.safetensors", "strength": 0.65, "scoped": True},
                gen["loras"],
            )
            self.assertIn(
                {"name": "external_scene_lora.safetensors", "strength": 0.85},
                gen["loras"],
            )
            self.assertIn(
                {"kind": "vae_calibrator", "name": "my_cal.safetensors", "strength": 0.9},
                gen["bundled_weights"],
            )
            self.assertIn(
                {"kind": "seam_adapter", "name": "my_adapter.safetensors", "strength": 0.6},
                gen["bundled_weights"],
            )
            fps = gen.get("fingerprints", {})
            for expected_name in (
                "my_cal.safetensors",
                "my_seam_lora.safetensors",
                "my_adapter.safetensors",
                "external_scene_lora.safetensors",
            ):
                self.assertIn(expected_name, fps, f"Missing fingerprint for {expected_name}")
                self.assertIsInstance(fps[expected_name], str)
                self.assertEqual(len(fps[expected_name]), 16)

    def test_generation_omits_disabled_zero_strength_and_online_only_entries(self):
        prompt = {
            "1": {"class_type": "UNETLoader", "inputs": {"unet_name": "base_h3.safetensors"}},
            "2": {
                "class_type": "H3C_LearnedContinuity",
                "inputs": {
                    "model": ["1", 0],
                    "enable_vae_calibrator": False,
                    "calibrator_blend": 1.0,
                    "enable_seam_lora": True,
                    "seam_lora_strength": 0.0,
                },
            },
            "3": {
                "class_type": "H3C_SceneMemoryLoRA",
                "inputs": {
                    "model": ["2", 0],
                    "enabled": True,
                    "strength": 0.85,
                    "lora_path": "",
                },
            },
            "4": {
                "class_type": "H3C_SeamLatentPolish",
                "inputs": {
                    "latent": ["3", 0],
                    "enable_seam_adapter": False,
                    "seam_adapter_strength": 0.6,
                },
            },
        }
        gen = run_record.generation(prompt, "4", continues=True)
        self.assertEqual(gen["loras"], [])
        self.assertNotIn("bundled_weights", gen)
        self.assertNotIn("fingerprints", gen)

    def test_generation_omits_vae_calibrator_when_learned_continuity_vae_is_unconnected(self):
        with tempfile.TemporaryDirectory() as tmp:
            wdir = Path(tmp)
            (wdir / "my_cal.safetensors").write_bytes(b"cal-data" * 32)
            (wdir / "my_seam_lora.safetensors").write_bytes(b"lora-data" * 32)
            prompt = {
                "1": {"class_type": "UNETLoader", "inputs": {"unet_name": "base_h3.safetensors"}},
                "2": {
                    "class_type": "H3C_LearnedContinuity",
                    "inputs": {
                        "model": ["1", 0],
                        "enable_vae_calibrator": True,
                        "calibrator_weights": "my_cal.safetensors",
                        "calibrator_blend": 0.9,
                        "enable_seam_lora": True,
                        "lora_weights": "my_seam_lora.safetensors",
                        "seam_lora_strength": 0.65,
                        "seam_scoped": True,
                    },
                },
            }
            with mock.patch.object(continuity_resolution, "WEIGHTS_DIR", wdir):
                gen = run_record.generation(prompt, "2", continues=True)
            self.assertEqual(
                gen["loras"],
                [{"name": "my_seam_lora.safetensors", "strength": 0.65, "scoped": True}],
            )
            self.assertNotIn("bundled_weights", gen)
            fps = gen.get("fingerprints", {})
            self.assertIn("my_seam_lora.safetensors", fps)
            self.assertNotIn("my_cal.safetensors", fps)


class VramFitLearnedWeightsTest(unittest.TestCase):
    def test_external_50mib_scene_memory_lora_adds_exact_delta_bytes(self):
        with tempfile.TemporaryDirectory() as tmp:
            loras_dir = Path(tmp) / "loras"
            loras_dir.mkdir()
            ext_lora = loras_dir / "scene_50mb.safetensors"
            ext_size = 50 * MIB
            with open(ext_lora, "wb") as fh:
                fh.truncate(ext_size)

            sizes = {"vid_unet.safetensors": 100 * MIB}
            p_fp, p_size = _patch_fake_models(sizes, lora_roots=[str(loras_dir)])
            with p_fp, p_size:
                base_graph = {
                    "1": {"class_type": "UNETLoader", "inputs": {"unet_name": "vid_unet.safetensors"}},
                }
                base_est = vram_fit.estimate_prompt_vram(base_graph)
                self.assertFalse(base_est.unknown)
                self.assertEqual(base_est.peak_stage_bytes, 100 * MIB)

                graph_with_lora = {
                    **base_graph,
                    "2": {
                        "class_type": "H3C_SceneMemoryLoRA",
                        "inputs": {
                            "model": ["1", 0],
                            "enabled": True,
                            "strength": 0.85,
                            "lora_path": str(ext_lora),
                        },
                    },
                }
                est = vram_fit.estimate_prompt_vram(graph_with_lora)
                self.assertFalse(est.unknown)
                self.assertTrue(est.is_video)
                self.assertEqual(est.peak_stage_bytes - base_est.peak_stage_bytes, ext_size)

    def test_learned_continuity_and_seam_polish_add_active_weight_sizes(self):
        with tempfile.TemporaryDirectory() as tmp:
            wdir = Path(tmp)
            cal_size = 2 * MIB
            lora_size = 12 * MIB
            adapter_size = 4 * MIB
            for name, sz in (
                ("cal.safetensors", cal_size),
                ("lora.safetensors", lora_size),
                ("adapter.safetensors", adapter_size),
            ):
                with open(wdir / name, "wb") as fh:
                    fh.truncate(sz)

            sizes = {
                "vid_unet.safetensors": 100 * MIB,
                "vid_vae.safetensors": 200 * MIB,
            }
            p_fp, p_size = _patch_fake_models(sizes)
            with p_fp, p_size, mock.patch.object(continuity_resolution, "WEIGHTS_DIR", wdir):
                # UNET + LearnedContinuity (seam_lora) + SeamLatentPolish (seam_adapter)
                graph = {
                    "1": {"class_type": "UNETLoader", "inputs": {"unet_name": "vid_unet.safetensors"}},
                    "2": {
                        "class_type": "H3C_LearnedContinuity",
                        "inputs": {
                            "model": ["1", 0],
                            "enable_vae_calibrator": True,
                            "calibrator_weights": "cal.safetensors",
                            "calibrator_blend": 1.0,
                            "enable_seam_lora": True,
                            "lora_weights": "lora.safetensors",
                            "seam_lora_strength": 0.65,
                        },
                    },
                    "3": {
                        "class_type": "H3C_SeamLatentPolish",
                        "inputs": {
                            "latent": ["2", 0],
                            "enable_seam_adapter": True,
                            "adapter_weights": "adapter.safetensors",
                            "seam_adapter_strength": 0.6,
                        },
                    },
                }
                est = vram_fit.estimate_prompt_vram(graph)
                self.assertFalse(est.unknown)
                self.assertEqual(est.peak_stage_bytes, 100 * MIB + lora_size + adapter_size)

                # With VAELoader wired upstream and dominating peak stage, calibrator adds to vae_addon_stage.
                graph_vae = {
                    **graph,
                    "2": {
                        "class_type": "H3C_LearnedContinuity",
                        "inputs": {
                            **graph["2"]["inputs"],
                            "vae": ["4", 0],
                        },
                    },
                    "4": {"class_type": "VAELoader", "inputs": {"vae_name": "vid_vae.safetensors"}},
                }
                est_vae = vram_fit.estimate_prompt_vram(graph_vae)
                self.assertFalse(est_vae.unknown)
                self.assertEqual(est_vae.peak_stage_bytes, 200 * MIB + cal_size)

    def test_decode_and_export_deprecated_calibrator_adds_zero_vram_even_when_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            missing_cal = Path(tmp) / "missing_calibrator.safetensors"
            sizes = {"vid_vae.safetensors": 200 * MIB}
            p_fp, p_size = _patch_fake_models(sizes)
            with p_fp, p_size, mock.patch.object(continuity_resolution, "vae_calibrator_path", return_value=missing_cal):
                graph = {
                    "1": {"class_type": "VAELoader", "inputs": {"vae_name": "vid_vae.safetensors"}},
                    "2": {
                        "class_type": "H3C_ContextAVDecode",
                        "inputs": {"vae": ["1", 0], "vae_calibrator_strength": 0.8},
                    },
                    "3": {
                        "class_type": "H3C_ExportContinuousLatent",
                        "inputs": {"vae": ["1", 0], "vae_calibrator_strength": ["4", 0]},
                    },
                    "4": {"class_type": "FloatLiteral", "inputs": {"value": 0.6}},
                }
                est = vram_fit.estimate_prompt_vram(graph)
                self.assertFalse(est.unknown)
                self.assertEqual(est.peak_stage_bytes, 200 * MIB)

    def test_upstream_vae_loader_preserves_downstream_vae_addon_stage(self):
        with tempfile.TemporaryDirectory() as tmp:
            wdir = Path(tmp)
            cal_size = 3 * MIB
            with open(wdir / "cal.safetensors", "wb") as fh:
                fh.truncate(cal_size)

            sizes = {"vid_vae.safetensors": 200 * MIB}
            p_fp, p_size = _patch_fake_models(sizes)
            with p_fp, p_size, mock.patch.object(continuity_resolution, "WEIGHTS_DIR", wdir):
                # "1" (VAELoader) is upstream of "2" (H3C_LearnedContinuity), so _reachable_nodes
                # visits "2" before "1". vae_addon_stage must not be clobbered by VAELoader's max().
                graph = {
                    "1": {"class_type": "VAELoader", "inputs": {"vae_name": "vid_vae.safetensors"}},
                    "2": {
                        "class_type": "H3C_LearnedContinuity",
                        "inputs": {
                            "vae": ["1", 0],
                            "enable_vae_calibrator": True,
                            "calibrator_weights": "cal.safetensors",
                            "calibrator_blend": 1.0,
                            "enable_seam_lora": False,
                        },
                    },
                }
                est = vram_fit.estimate_prompt_vram(graph)
                self.assertFalse(est.unknown)
                self.assertEqual(est.peak_stage_bytes, 200 * MIB + cal_size)

    def test_learned_continuity_unconnected_vae_skips_calibrator_vram(self):
        with tempfile.TemporaryDirectory() as tmp:
            wdir = Path(tmp)
            lora_size = 10 * MIB
            with open(wdir / "lora.safetensors", "wb") as fh:
                fh.truncate(lora_size)

            sizes = {"vid_unet.safetensors": 100 * MIB}
            p_fp, p_size = _patch_fake_models(sizes)
            with p_fp, p_size, mock.patch.object(continuity_resolution, "WEIGHTS_DIR", wdir):
                graph = {
                    "1": {"class_type": "UNETLoader", "inputs": {"unet_name": "vid_unet.safetensors"}},
                    "2": {
                        "class_type": "H3C_LearnedContinuity",
                        "inputs": {
                            "model": ["1", 0],
                            "enable_vae_calibrator": True,
                            "calibrator_weights": "missing_cal.safetensors",
                            "calibrator_blend": 1.0,
                            "enable_seam_lora": True,
                            "lora_weights": "lora.safetensors",
                            "seam_lora_strength": 0.65,
                        },
                    },
                }
                est = vram_fit.estimate_prompt_vram(graph)
                self.assertFalse(est.unknown)
                self.assertEqual(est.peak_stage_bytes, 100 * MIB + lora_size)

    def test_dot_segment_and_directory_weight_paths_fail_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            wdir = Path(tmp)
            sizes = {"vid_unet.safetensors": 100 * MIB}
            p_fp, p_size = _patch_fake_models(sizes)
            with p_fp, p_size, mock.patch.object(continuity_resolution, "WEIGHTS_DIR", wdir):
                for bad_name in (".", "..", str(wdir)):
                    graph_sel = {
                        "1": {"class_type": "UNETLoader", "inputs": {"unet_name": "vid_unet.safetensors"}},
                        "2": {
                            "class_type": "H3C_LearnedContinuity",
                            "inputs": {
                                "model": ["1", 0],
                                "enable_vae_calibrator": False,
                                "enable_seam_lora": True,
                                "lora_weights": bad_name,
                                "seam_lora_strength": 0.65,
                            },
                        },
                    }
                    est_sel = vram_fit.estimate_prompt_vram(graph_sel)
                    self.assertTrue(est_sel.unknown, f"Expected unknown=True for lora_weights={bad_name!r}")

                graph_ext_dir = {
                    "1": {"class_type": "UNETLoader", "inputs": {"unet_name": "vid_unet.safetensors"}},
                    "2": {
                        "class_type": "H3C_SceneMemoryLoRA",
                        "inputs": {
                            "model": ["1", 0],
                            "enabled": True,
                            "strength": 0.85,
                            "lora_path": str(wdir),
                        },
                    },
                }
                est_ext = vram_fit.estimate_prompt_vram(graph_ext_dir)
                self.assertTrue(est_ext.unknown, "Expected unknown=True when external lora_path is a directory")

    def test_disabled_or_zero_strength_nodes_report_zero_delta(self):
        sizes = {"vid_unet.safetensors": 100 * MIB}
        p_fp, p_size = _patch_fake_models(sizes)
        with p_fp, p_size:
            graph = {
                "1": {"class_type": "UNETLoader", "inputs": {"unet_name": "vid_unet.safetensors"}},
                "2": {
                    "class_type": "H3C_LearnedContinuity",
                    "inputs": {
                        "model": ["1", 0],
                        "enable_vae_calibrator": False,
                        "enable_seam_lora": False,
                    },
                },
                "3": {
                    "class_type": "H3C_SeamLatentPolish",
                    "inputs": {
                        "latent": ["2", 0],
                        "enable_seam_adapter": True,
                        "seam_adapter_strength": 0.0,
                    },
                },
                "4": {
                    "class_type": "H3C_SceneMemoryLoRA",
                    "inputs": {
                        "model": ["2", 0],
                        "enabled": False,
                        "strength": 0.85,
                        "lora_path": "/nonexistent/ignored.safetensors",
                    },
                },
            }
            est = vram_fit.estimate_prompt_vram(graph)
            self.assertFalse(est.unknown)
            self.assertEqual(est.peak_stage_bytes, 100 * MIB)

    def test_online_scene_memory_lora_adds_headroom_and_linked_params_flag_unknown(self):
        sizes = {"vid_unet.safetensors": 100 * MIB}
        p_fp, p_size = _patch_fake_models(sizes)
        with p_fp, p_size:
            online_default = {
                "1": {"class_type": "UNETLoader", "inputs": {"unet_name": "vid_unet.safetensors"}},
                "2": {
                    "class_type": "H3C_SceneMemoryLoRA",
                    "inputs": {
                        "model": ["1", 0],
                        "enabled": True,
                        "strength": 0.85,
                        "lora_path": "",
                    },
                },
            }
            est_default = vram_fit.estimate_prompt_vram(online_default)
            self.assertFalse(est_default.unknown)
            self.assertGreater(est_default.peak_stage_bytes, 100 * MIB)

            online_higher = {
                "1": {"class_type": "UNETLoader", "inputs": {"unet_name": "vid_unet.safetensors"}},
                "2": {
                    "class_type": "H3C_SceneMemoryLoRA",
                    "inputs": {
                        "model": ["1", 0],
                        "enabled": True,
                        "strength": 0.85,
                        "rank": 16,
                        "spatial_crop": 0,
                        "lora_path": "",
                    },
                },
            }
            est_higher = vram_fit.estimate_prompt_vram(online_higher)
            self.assertFalse(est_higher.unknown)
            self.assertGreater(est_higher.peak_stage_bytes, est_default.peak_stage_bytes)

            # Linked online parameter flags unknown.
            linked_rank = {
                "1": {"class_type": "UNETLoader", "inputs": {"unet_name": "vid_unet.safetensors"}},
                "2": {
                    "class_type": "H3C_SceneMemoryLoRA",
                    "inputs": {
                        "model": ["1", 0],
                        "enabled": True,
                        "strength": 0.85,
                        "rank": ["9", 0],
                        "lora_path": "",
                    },
                },
            }
            est_linked_rank = vram_fit.estimate_prompt_vram(linked_rank)
            self.assertTrue(est_linked_rank.unknown)

            # Linked external lora_path flags unknown.
            linked_path = {
                "1": {"class_type": "UNETLoader", "inputs": {"unet_name": "vid_unet.safetensors"}},
                "2": {
                    "class_type": "H3C_SceneMemoryLoRA",
                    "inputs": {
                        "model": ["1", 0],
                        "enabled": True,
                        "strength": 0.85,
                        "lora_path": ["9", 0],
                    },
                },
            }
            est_linked_path = vram_fit.estimate_prompt_vram(linked_path)
            self.assertTrue(est_linked_path.unknown)

            # Unresolved external lora_path flags unknown.
            missing_path = {
                "1": {"class_type": "UNETLoader", "inputs": {"unet_name": "vid_unet.safetensors"}},
                "2": {
                    "class_type": "H3C_SceneMemoryLoRA",
                    "inputs": {
                        "model": ["1", 0],
                        "enabled": True,
                        "strength": 0.85,
                        "lora_path": "/definitely/missing/scene_lora.safetensors",
                    },
                },
            }
            est_missing = vram_fit.estimate_prompt_vram(missing_path)
            self.assertTrue(est_missing.unknown)


class ExplicitLoraPathConfinementSecurityTest(unittest.TestCase):
    """Negative security tests verifying unconfined lora_path inputs fail closed across
    fingerprint_inputs (node_weights_fingerprint), vram_fit, and run_record without
    touching the filesystem or network.
    """

    def test_unconfined_lora_path_fails_closed_across_fingerprint_vram_and_run_record(self):
        import builtins

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            loras_dir = root / "loras"
            outside_dir = root / "outside"
            loras_dir.mkdir()
            outside_dir.mkdir()

            outside_lora = outside_dir / "canary_outside.safetensors"
            outside_lora.write_bytes(b"secret-outside-bytes" * 64)
            non_safetensors = loras_dir / "notes.txt"
            non_safetensors.write_text("not a safetensors file", encoding="utf-8")

            escape_link = loras_dir / "escape_link.safetensors"
            try:
                os.symlink(str(outside_lora), str(escape_link))
                has_symlink = True
            except OSError:
                has_symlink = False

            rejected_paths = [
                str(outside_lora),
                "../outside/canary_outside.safetensors",
                r"..\outside\canary_outside.safetensors",
                str(non_safetensors),
                "notes.txt",
                "/etc/passwd.safetensors",
                r"\outside\canary_outside.safetensors",
                "scene.safetensors\x00.txt",
            ]
            if has_symlink:
                rejected_paths.extend([str(escape_link), "escape_link.safetensors"])

            unc_and_device_paths = [
                r"\\attacker\share\evil.safetensors",
                r"\\attacker\\share\evil.safetensors",
                r"\\\attacker\share\evil.safetensors",
                r"\\attacker.safetensors",
                "//attacker/share/evil.safetensors",
                r"\\.\PhysicalDrive0.safetensors",
                r"\\?\C:\evil.safetensors",
                "//./PhysicalDrive0.safetensors",
                "//?/C:/evil.safetensors",
            ]

            sizes = {"vid_unet.safetensors": 100 * MIB}
            p_fp, p_size = _patch_fake_models(sizes, lora_roots=[str(loras_dir)])

            outside_norm = os.path.normcase(os.path.realpath(str(outside_lora)))
            real_stat = os.stat
            real_getsize = os.path.getsize
            real_isfile = os.path.isfile
            real_isdir = os.path.isdir
            real_open = builtins.open
            real_realpath = os.path.realpath

            def _is_forbidden_target(target) -> bool:
                try:
                    raw = os.fspath(target)
                except TypeError:
                    return False
                if not isinstance(raw, str):
                    return False
                if "attacker" in raw.lower() or "physicaldrive0" in raw.lower() or raw.startswith(("\\\\?\\", "//?/")):
                    return True
                return os.path.normcase(real_realpath(raw)) == outside_norm or "canary_outside" in raw

            def _guard(fn, name):
                def _wrapped(path, *args, **kwargs):
                    if _is_forbidden_target(path):
                        raise AssertionError(f"Unconfined lora_path reached {name}({path!r})")
                    return fn(path, *args, **kwargs)
                return _wrapped

            with p_fp, p_size:
                for bad_path in rejected_paths:
                    with (
                        mock.patch("os.stat", side_effect=_guard(real_stat, "os.stat")),
                        mock.patch("os.path.getsize", side_effect=_guard(real_getsize, "os.path.getsize")),
                        mock.patch("os.path.isfile", side_effect=_guard(real_isfile, "os.path.isfile")),
                        mock.patch("os.path.isdir", side_effect=_guard(real_isdir, "os.path.isdir")),
                        mock.patch("builtins.open", side_effect=_guard(real_open, "open")),
                    ):
                        # 1. fingerprint_inputs -> node_weights_fingerprint returns NaN
                        fp = continuity_resolution.node_weights_fingerprint(
                            "H3C_SceneMemoryLoRA",
                            {"enabled": True, "strength": 0.85, "lora_path": bad_path},
                        )
                        self.assertTrue(
                            isinstance(fp, float) and math.isnan(fp),
                            f"Expected NaN fingerprint for rejected lora_path={bad_path!r}, got {fp!r}",
                        )

                        graph = {
                            "1": {"class_type": "UNETLoader", "inputs": {"unet_name": "vid_unet.safetensors"}},
                            "2": {
                                "class_type": "H3C_SceneMemoryLoRA",
                                "inputs": {
                                    "model": ["1", 0],
                                    "enabled": True,
                                    "strength": 0.85,
                                    "lora_path": bad_path,
                                },
                            },
                        }

                        # 2. vram_fit returns unknown=True
                        est = vram_fit.estimate_prompt_vram(graph)
                        self.assertTrue(
                            est.unknown,
                            f"Expected unknown=True in vram_fit for rejected lora_path={bad_path!r}",
                        )

                        # 3. run_record omits the rejected lora_path and records no fingerprint for it
                        gen = run_record.generation(graph, "2", continues=False)
                        self.assertEqual(
                            gen["loras"],
                            [],
                            f"Expected run_record to omit rejected lora_path={bad_path!r}",
                        )
                        self.assertNotIn("fingerprints", gen)

                for bad_unc in unc_and_device_paths:
                    def _realpath_spy(p):
                        if isinstance(p, str) and (
                            "attacker" in p.lower()
                            or "physicaldrive0" in p.lower()
                            or p.startswith(("\\\\?\\", "//?/", "\\\\.\\", "//./"))
                        ):
                            raise AssertionError(f"UNC/device lora_path reached os.path.realpath({p!r})")
                        return real_realpath(p)

                    with (
                        mock.patch("os.path.realpath", side_effect=_realpath_spy),
                        mock.patch("os.stat", side_effect=_guard(real_stat, "os.stat")),
                        mock.patch("os.path.getsize", side_effect=_guard(real_getsize, "os.path.getsize")),
                        mock.patch("os.path.isfile", side_effect=_guard(real_isfile, "os.path.isfile")),
                        mock.patch("os.path.isdir", side_effect=_guard(real_isdir, "os.path.isdir")),
                        mock.patch("builtins.open", side_effect=_guard(real_open, "open")),
                    ):
                        fp = continuity_resolution.node_weights_fingerprint(
                            "H3C_SceneMemoryLoRA",
                            {"enabled": True, "strength": 0.85, "lora_path": bad_unc},
                        )
                        self.assertTrue(
                            isinstance(fp, float) and math.isnan(fp),
                            f"Expected NaN fingerprint for UNC/device lora_path={bad_unc!r}",
                        )

                        graph = {
                            "1": {"class_type": "UNETLoader", "inputs": {"unet_name": "vid_unet.safetensors"}},
                            "2": {
                                "class_type": "H3C_SceneMemoryLoRA",
                                "inputs": {
                                    "model": ["1", 0],
                                    "enabled": True,
                                    "strength": 0.85,
                                    "lora_path": bad_unc,
                                },
                            },
                        }
                        est = vram_fit.estimate_prompt_vram(graph)
                        self.assertTrue(
                            est.unknown,
                            f"Expected unknown=True in vram_fit for UNC/device lora_path={bad_unc!r}",
                        )
                        gen = run_record.generation(graph, "2", continues=False)
                        self.assertEqual(gen["loras"], [])
                        self.assertNotIn("fingerprints", gen)


class SelectableWeightConfinementSecurityTest(unittest.TestCase):
    """Host-only security and parity tests for shared selectable weight confinement across
    continuity_resolution, node_weights_fingerprint, run_record, and vram_fit.
    """

    def test_reproduction_outside_txt_fails_closed_without_stat_or_open(self):
        import builtins

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            wdir = root / "weights"
            outside_dir = root / "outside"
            wdir.mkdir()
            outside_dir.mkdir()

            outside_txt = outside_dir / "outside.txt"
            outside_txt.write_bytes(b"A" * 510)
            outside_sf = outside_dir / "outside.safetensors"
            outside_sf.write_bytes(b"B" * 510)
            forbidden_norms = {
                os.path.normcase(os.path.realpath(str(outside_txt))),
                os.path.normcase(os.path.realpath(str(outside_sf))),
            }

            real_stat = os.stat
            real_getsize = os.path.getsize
            real_open = builtins.open
            real_realpath = os.path.realpath

            def _guard(fn, name):
                def _wrapped(path, *args, **kwargs):
                    try:
                        raw = os.fspath(path)
                    except TypeError:
                        return fn(path, *args, **kwargs)
                    if isinstance(raw, str) and (
                        "outside.txt" in raw
                        or "outside.safetensors" in raw
                        or os.path.normcase(real_realpath(raw)) in forbidden_norms
                    ):
                        raise AssertionError(f"Unconfined selectable weight reached {name}({path!r})")
                    return fn(path, *args, **kwargs)
                return _wrapped

            with (
                mock.patch.object(continuity_resolution, "WEIGHTS_DIR", wdir),
                mock.patch.dict(sys.modules, {"folder_paths": None}),
                mock.patch("os.stat", side_effect=_guard(real_stat, "os.stat")),
                mock.patch("os.path.getsize", side_effect=_guard(real_getsize, "os.path.getsize")),
                mock.patch("builtins.open", side_effect=_guard(real_open, "open")),
            ):
                for outside_target in (outside_txt, outside_sf):
                    # 1. resolve_selectable_weight_location raises ValueError
                    with self.assertRaises(ValueError):
                        continuity_resolution.resolve_selectable_weight_location("seam_lora", str(outside_target))

                    # 2. node_weights_fingerprint returns NaN on H3C_LearnedContinuity & H3C_SeamLatentPolish
                    lc_inputs = {
                        "enable_vae_calibrator": False,
                        "enable_seam_lora": True,
                        "lora_weights": str(outside_target),
                        "seam_lora_strength": 0.65,
                    }
                    fp_lc = continuity_resolution.node_weights_fingerprint("H3C_LearnedContinuity", lc_inputs)
                    self.assertTrue(isinstance(fp_lc, float) and math.isnan(fp_lc), f"Expected NaN, got {fp_lc!r}")

                    polish_inputs = {
                        "enable_seam_adapter": True,
                        "adapter_weights": str(outside_target),
                        "seam_adapter_strength": 0.60,
                    }
                    fp_pol = continuity_resolution.node_weights_fingerprint("H3C_SeamLatentPolish", polish_inputs)
                    self.assertTrue(isinstance(fp_pol, float) and math.isnan(fp_pol), f"Expected NaN, got {fp_pol!r}")

                    # 3. vram_fit._resolve_registered_node_weights_vram returns (0, 0, 0, "invalid ...")
                    lora_b, vae_b, other_b, err = vram_fit._resolve_registered_node_weights_vram(
                        lc_inputs, "H3C_LearnedContinuity"
                    )
                    self.assertEqual((lora_b, vae_b, other_b), (0, 0, 0))
                    self.assertIsInstance(err, str)
                    self.assertTrue(err.startswith("invalid "), f"Expected 'invalid ...' error, got {err!r}")

                    lora_p, vae_p, other_p, err_p = vram_fit._resolve_registered_node_weights_vram(
                        polish_inputs, "H3C_SeamLatentPolish"
                    )
                    self.assertEqual((lora_p, vae_p, other_p), (0, 0, 0))
                    self.assertIsInstance(err_p, str)
                    self.assertTrue(err_p.startswith("invalid "), f"Expected 'invalid ...' error, got {err_p!r}")

                    # 4. run_record.generation omits the invalid weight and its digest
                    graph = {
                        "1": {"class_type": "UNETLoader", "inputs": {"unet_name": "base_h3.safetensors"}},
                        "2": {"class_type": "H3C_LearnedContinuity", "inputs": {"model": ["1", 0], **lc_inputs}},
                        "3": {"class_type": "H3C_SeamLatentPolish", "inputs": {"latent": ["2", 0], **polish_inputs}},
                    }
                    gen = run_record.generation(graph, "3", continues=True)
                    self.assertEqual(gen["loras"], [])
                    self.assertNotIn("bundled_weights", gen)
                    self.assertNotIn("fingerprints", gen)

    def test_selectable_weight_confinement_rules_symlinks_junctions_and_manifest_kind(self):
        from h3_continuity import weights_manifest

        weights_manifest.clear_caches()
        self.addCleanup(weights_manifest.clear_caches)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            wdir = root / "weights"
            models_loras = root / "comfy_models" / "loras"
            custom_nodes = root / "comfy_custom_nodes"
            outside_dir = root / "outside"
            for d in (wdir, models_loras, custom_nodes, outside_dir):
                d.mkdir(parents=True)

            (wdir / continuity_resolution.VAE_CALIBRATOR_FILENAME).write_bytes(b"cal")
            (wdir / continuity_resolution.SEAM_LORA_FILENAME).write_bytes(b"lora")
            (wdir / continuity_resolution.SEAM_ADAPTER_FILENAME).write_bytes(b"adapter")
            custom_in_weights = wdir / "custom_cal.safetensors"
            custom_in_weights.write_bytes(b"custom-cal")
            custom_in_loras = models_loras / "custom_lora.safetensors"
            custom_in_loras.write_bytes(b"custom-lora-bytes" * 4)
            outside_sf = outside_dir / "escape.safetensors"
            outside_sf.write_bytes(b"escape")
            sneaky_custom_node = custom_nodes / "sneaky.safetensors"
            sneaky_custom_node.write_bytes(b"sneaky")

            fake_fp = types.ModuleType("folder_paths")
            fake_fp.get_folder_paths = (
                lambda name: [str(models_loras)]
                if name == "loras"
                else ([str(custom_nodes)] if name == "custom_nodes" else [])
            )
            fake_fp.folder_names_and_paths = {
                "loras": ([str(models_loras)], {".safetensors"}),
                "custom_nodes": ([str(custom_nodes)], set()),
            }

            with mock.patch.object(continuity_resolution, "WEIGHTS_DIR", wdir):
                with mock.patch.dict(sys.modules, {"folder_paths": None}):
                    # Traversal, separators, Windows drive/device/UNC, null byte, non-.safetensors rejected
                    for bad in (
                        "../h3_seam_continuity_lora_v1.safetensors",
                        "../outside/escape.safetensors",
                        r"..\outside\escape.safetensors",
                        "sub/custom_cal.safetensors",
                        r"sub\custom_cal.safetensors",
                        "C:custom_cal.safetensors",
                        r"C:\weights\custom_cal.safetensors",
                        r"\\.\PhysicalDrive0.safetensors",
                        r"\\?\C:\evil.safetensors",
                        "//attacker/share/evil.safetensors",
                        "custom_cal.safetensors\x00.txt",
                        "not_weights.txt",
                        str(outside_sf),
                        str(custom_in_loras),
                        f"{wdir}/sub/../custom_cal.safetensors",
                    ):
                        with self.assertRaises(ValueError, msg=f"Expected ValueError for {bad!r}"):
                            continuity_resolution.resolve_selectable_weight_location("seam_lora", bad)

                    # Manifest kind mismatches rejected
                    with self.assertRaises(ValueError):
                        continuity_resolution.resolve_selectable_weight_location(
                            "seam_lora", continuity_resolution.VAE_CALIBRATOR_FILENAME
                        )
                    with self.assertRaises(ValueError):
                        continuity_resolution.resolve_selectable_weight_location(
                            "vae_calibrator", continuity_resolution.SEAM_LORA_FILENAME
                        )
                    with self.assertRaises(ValueError):
                        continuity_resolution.resolve_selectable_weight_location(
                            "seam_adapter", continuity_resolution.SEAM_LORA_FILENAME
                        )

                    # Valid missing file in allowed directory returns (filename, path) for vram_fit unresolved reporting,
                    # whereas require_exists=True raises FileNotFoundError.
                    missing_name, missing_path = continuity_resolution.resolve_selectable_weight_location(
                        "seam_lora", "missing_custom.safetensors"
                    )
                    self.assertEqual(missing_name, "missing_custom.safetensors")
                    self.assertEqual(missing_path, Path(os.path.realpath(wdir / "missing_custom.safetensors")))
                    with self.assertRaises(FileNotFoundError):
                        continuity_resolution.confine_selectable_weight_path(
                            "missing_custom.safetensors", expected_kind="seam_lora", require_exists=True
                        )
                    _lb, _vb, _ob, missing_err = vram_fit._resolve_registered_node_weights_vram(
                        {
                            "enable_vae_calibrator": False,
                            "enable_seam_lora": True,
                            "lora_weights": "missing_custom.safetensors",
                            "seam_lora_strength": 0.65,
                        },
                        "H3C_LearnedContinuity",
                    )
                    self.assertIsInstance(missing_err, str)
                    self.assertTrue(missing_err.startswith("unresolved "), f"Expected unresolved error, got {missing_err!r}")

                    # Symlinks (escape & intra-root) rejected
                    try:
                        escape_link = wdir / "escape_link.safetensors"
                        os.symlink(outside_sf, escape_link)
                        intra_link = wdir / "intra_link.safetensors"
                        os.symlink(custom_in_weights, intra_link)
                    except OSError:
                        escape_link = None
                        intra_link = None
                    if escape_link is not None and intra_link is not None:
                        with self.assertRaises(ValueError):
                            continuity_resolution.resolve_selectable_weight_location("vae_calibrator", "escape_link.safetensors")
                        with self.assertRaises(ValueError):
                            continuity_resolution.resolve_selectable_weight_location("vae_calibrator", "intra_link.safetensors")

                # With ComfyUI folder_paths: models/loras allowed, custom_nodes & outside rejected
                with mock.patch.dict(sys.modules, {"folder_paths": fake_fp}):
                    name_ext, path_ext = continuity_resolution.resolve_selectable_weight_location(
                        "seam_lora", str(custom_in_loras)
                    )
                    self.assertEqual(name_ext, "custom_lora.safetensors")
                    self.assertEqual(path_ext, Path(os.path.realpath(custom_in_loras)))

                    with self.assertRaises(ValueError):
                        continuity_resolution.resolve_selectable_weight_location("seam_lora", str(sneaky_custom_node))
                    with self.assertRaises(ValueError):
                        continuity_resolution.resolve_selectable_weight_location("seam_lora", str(outside_sf))

                    # Intermediate NTFS junction mocked via _is_link_or_junction rejected
                    real_sub = models_loras / "real_sub"
                    real_sub.mkdir()
                    nested = real_sub / "nested.safetensors"
                    nested.write_bytes(b"nested")
                    real_is_link = weights_manifest._is_link_or_junction
                    with mock.patch.object(
                        weights_manifest,
                        "_is_link_or_junction",
                        side_effect=lambda p: Path(p) == Path(os.path.abspath(real_sub)) or real_is_link(p),
                    ):
                        with self.assertRaises(ValueError):
                            continuity_resolution.resolve_selectable_weight_location("seam_lora", str(nested))

                # Live module-level monkeypatch to SEAM_LORA_FILENAME continues to work
                patched_file = wdir / "patched_seam_lora.safetensors"
                patched_file.write_bytes(b"patched-lora")
                with (
                    mock.patch.dict(sys.modules, {"folder_paths": None}),
                    mock.patch.object(continuity_resolution, "SEAM_LORA_FILENAME", "patched_seam_lora.safetensors"),
                ):
                    p_name, p_path = continuity_resolution.resolve_selectable_weight_location(
                        "seam_lora", continuity_resolution.BUNDLED_WEIGHT_SPECS["seam_lora"].default_filename
                    )
                    self.assertEqual(p_name, "patched_seam_lora.safetensors")
                    self.assertEqual(p_path, Path(os.path.realpath(patched_file)))

    def test_empty_and_none_selection_confines_default_bundled_weight(self):
        from h3_continuity import weights_manifest

        weights_manifest.clear_caches()
        self.addCleanup(weights_manifest.clear_caches)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            wdir = root / "weights"
            outside_dir = root / "outside"
            wdir.mkdir()
            outside_dir.mkdir()

            outside_sf = outside_dir / "escape.safetensors"
            outside_sf.write_bytes(b"escape-default")
            default_name = continuity_resolution.SEAM_LORA_FILENAME
            default_file = wdir / default_name

            # 1. Valid default weight returns canonical realpath consistently for None, "", "   ", and default_name
            default_file.write_bytes(b"valid-default")
            expected_path = Path(os.path.realpath(default_file))
            with (
                mock.patch.object(continuity_resolution, "WEIGHTS_DIR", wdir),
                mock.patch.dict(sys.modules, {"folder_paths": None}),
            ):
                for sel in (None, "", "   ", default_name):
                    name, path = continuity_resolution.resolve_selectable_weight_location("seam_lora", sel)
                    self.assertEqual(name, default_name)
                    self.assertEqual(path, expected_path)

            # 2. Symlinked default weight is rejected for None, "", "   ", and explicit default_name
            default_file.unlink()
            try:
                os.symlink(outside_sf, default_file)
                has_symlink = True
            except OSError:
                has_symlink = False

            if has_symlink:
                with (
                    mock.patch.object(continuity_resolution, "WEIGHTS_DIR", wdir),
                    mock.patch.dict(sys.modules, {"folder_paths": None}),
                ):
                    for sel in (None, "", "   ", default_name):
                        with self.assertRaises(ValueError, msg=f"Expected ValueError for symlinked default with sel={sel!r}"):
                            continuity_resolution.resolve_selectable_weight_location("seam_lora", sel)

                    # Downstream fingerprint, vram_fit, and run_record also fail closed for blank/default selection
                    for sel in ("", "   ", default_name):
                        lc_inputs = {
                            "enable_vae_calibrator": False,
                            "enable_seam_lora": True,
                            "lora_weights": sel,
                            "seam_lora_strength": 0.65,
                        }
                        fp = continuity_resolution.node_weights_fingerprint("H3C_LearnedContinuity", lc_inputs)
                        self.assertTrue(isinstance(fp, float) and math.isnan(fp), f"Expected NaN for sel={sel!r}")
                        _lb, _vb, _ob, err = vram_fit._resolve_registered_node_weights_vram(
                            lc_inputs, "H3C_LearnedContinuity"
                        )
                        self.assertIsInstance(err, str)
                        self.assertTrue(err.startswith("invalid "), f"Expected invalid error for sel={sel!r}, got {err!r}")


if __name__ == "__main__":
    unittest.main()
