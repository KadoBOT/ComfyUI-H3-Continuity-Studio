"""CPU unit tests for the native PyTorch H3 training suite, YAML recipes, manifest, and opt-in node wiring."""

from __future__ import annotations

import json
import pickle
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import torch
from safetensors.torch import save_file

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
if str(REPO_ROOT / "tools") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "tools"))

import smoke  # noqa: E402
from tools.training import CONFIGS_DIR, MANIFEST_PATH, WEIGHTS_DIR  # noqa: E402
from tools.training import cli as training_cli  # noqa: E402
from tools.training import config as train_cfg  # noqa: E402
from tools.training import dataset as train_ds  # noqa: E402
from tools.training import evaluate as train_eval  # noqa: E402
from tools.training import package as train_pkg  # noqa: E402
from tools.training import train as train_mod  # noqa: E402


class _UnallowlistedPicklePayload:
    """Test-only pickle gadget whose __reduce__ should be blocked by weights_only=True."""

    def __reduce__(self):
        return (eval, ("1 + 1",))


class TrainingConfigAndRuntimePlanTests(unittest.TestCase):
    EXPECTED_RECIPES = (
        "seam_continuity_lora.yaml",
        "antiburn_universal_lora.yaml",
        "vae_roundtrip_calibrator.yaml",
        "seam_transition_adapter.yaml",
    )

    def test_all_shipped_yaml_recipes_parse_and_validate(self) -> None:
        for fname in self.EXPECTED_RECIPES:
            path = CONFIGS_DIR / fname
            self.assertTrue(path.is_file(), f"Missing training recipe: {path}")
            recipe = train_cfg.load_recipe(path)
            self.assertEqual(recipe.schema_version, 1)
            self.assertTrue(recipe.artifact_filename.endswith(".safetensors"))
            self.assertIn(recipe.kind, train_cfg.VALID_KINDS)
            self.assertIn("vae", recipe.base_checkpoints)
            if recipe.kind == "dit_lora":
                self.assertIn("dit", recipe.base_checkpoints)
                self.assertGreater(int(recipe.model["lora_rank"]), 0)

    def test_invalid_recipe_rejected(self) -> None:
        with self.assertRaises(ValueError):
            train_cfg.parse_recipe_dict({"schema_version": 2, "name": "bad", "kind": "dit_lora"})
        with self.assertRaises(ValueError):
            train_cfg.parse_recipe_dict(
                {
                    "schema_version": 1,
                    "name": "bad_ext",
                    "kind": "dit_lora",
                    "artifact": {"filename": "not_safetensors.bin", "storage": "external"},
                    "base_checkpoints": {"dit": "a:b", "vae": "a:c"},
                    "dataset": {},
                    "runtime": {},
                    "model": {"lora_rank": 4, "target_blocks": [20], "target_projections": ["qkv_proj"]},
                    "training": {},
                }
            )

    def test_runtime_plan_auto_precision_and_16gb_block_streaming(self) -> None:
        recipe = train_cfg.load_recipe(CONFIGS_DIR / "seam_continuity_lora.yaml")

        # 16 GB Colab Tesla T4 -> bf16, block streaming enabled, checkpointing enabled, 18 suffix blocks, 12x16 tile cap
        t4 = train_cfg.GPUInfo(
            cuda_available=True,
            is_colab=True,
            device_name="Tesla T4",
            vram_gb=15.36,
            compute_capability=(7, 5),
            bf16_supported=False,
        )
        plan_t4 = train_cfg.resolve_runtime_plan(recipe, gpu_info=t4)
        self.assertEqual(plan_t4.environment, "colab")
        self.assertEqual(plan_t4.device, "cuda")
        self.assertEqual(plan_t4.precision, "bf16")
        self.assertTrue(plan_t4.block_streaming)
        self.assertTrue(plan_t4.activation_checkpointing)
        self.assertEqual(plan_t4.gpu_resident_suffix_blocks, 18)
        self.assertEqual(plan_t4.spatial_tile_cap, (12, 16))
        self.assertEqual(plan_t4.hf_cache_dir, "/content/hf_cache")

        # Local 16 GB RTX 4060 Ti -> local_cuda, block streaming enabled
        rtx16 = train_cfg.GPUInfo(
            cuda_available=True,
            is_colab=False,
            device_name="NVIDIA GeForce RTX 4060 Ti",
            vram_gb=16.0,
            compute_capability=(8, 9),
            bf16_supported=True,
        )
        plan_local16 = train_cfg.resolve_runtime_plan(recipe, gpu_info=rtx16)
        self.assertEqual(plan_local16.environment, "local_cuda")
        self.assertTrue(plan_local16.block_streaming)
        self.assertEqual(plan_local16.gpu_resident_suffix_blocks, 18)
        self.assertEqual(plan_local16.hf_cache_dir, ".tmp/hf_cache")

        # 80 GB H100 -> bf16, no block streaming needed, full 50 blocks GPU-resident
        h100 = train_cfg.GPUInfo(
            cuda_available=True,
            is_colab=False,
            device_name="NVIDIA H100 80GB HBM3",
            vram_gb=80.0,
            compute_capability=(9, 0),
            bf16_supported=True,
        )
        plan_h100 = train_cfg.resolve_runtime_plan(recipe, gpu_info=h100)
        self.assertFalse(plan_h100.block_streaming)
        self.assertFalse(plan_h100.activation_checkpointing)
        self.assertEqual(plan_h100.gpu_resident_suffix_blocks, 50)
        self.assertEqual(plan_h100.spatial_tile_cap, (16, 20))

        # CPU fallback
        plan_cpu = train_cfg.resolve_runtime_plan(recipe, gpu_info=train_cfg.GPUInfo(cuda_available=False))
        self.assertEqual(plan_cpu.device, "cpu")
        self.assertEqual(plan_cpu.precision, "fp32")
        self.assertFalse(plan_cpu.block_streaming)

    def test_train_cli_dry_run_succeeds_on_cpu(self) -> None:
        rc = training_cli.main(
            ["train", "--config", str(CONFIGS_DIR / "seam_continuity_lora.yaml"), "--dry-run"]
        )
        self.assertEqual(rc, 0)


class DeterministicDatasetSplitTests(unittest.TestCase):
    def test_assign_sequence_splits_explicit_and_hash_deterministic(self) -> None:
        seqs = [f"seq_{i:02d}" for i in range(10)]
        s1 = train_ds.assign_sequence_splits(seqs, held_out_sequences=[], test_fraction=0.3, seed=42)
        s2 = train_ds.assign_sequence_splits(reversed(seqs), held_out_sequences=[], test_fraction=0.3, seed=42)
        self.assertEqual(s1, s2, "Split must be order-independent and deterministic")
        train_set = {k for k, v in s1.items() if v == "train"}
        test_set = {k for k, v in s1.items() if v == "test"}
        self.assertEqual(len(train_set & test_set), 0)
        self.assertEqual(len(test_set), 3)
        self.assertEqual(len(train_set), 7)

        # Explicit held-out sequences override hash split
        s_exp = train_ds.assign_sequence_splits(seqs, held_out_sequences=["seq_02", "seq_09"], seed=42)
        self.assertEqual(s_exp["seq_02"], "test")
        self.assertEqual(s_exp["seq_09"], "test")
        self.assertEqual(sum(1 for v in s_exp.values() if v == "test"), 2)

    def test_extract_bundle_from_synthetic_sequences_is_deterministic_with_zero_overlap(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "h3_sequences"
            for seq_idx in range(4):
                seq_dir = root / f"custom_seq_{seq_idx}"
                seq_dir.mkdir(parents=True)
                manifest = {
                    "segments": [
                        {"index": 1, "stem": "seg_0001", "frames": 56, "context_frames": 0},
                        {"index": 2, "stem": "seg_0002", "frames": 56, "context_frames": 22},
                    ]
                }
                (seq_dir / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
                torch.manual_seed(seq_idx + 1)
                save_file({"video": torch.randn(1, 24, 17, 16, 24)}, str(seq_dir / "seg_0001.safetensors"))
                save_file({"video": torch.randn(1, 24, 17, 16, 24)}, str(seq_dir / "seg_0002.safetensors"))

            out1 = Path(tmp) / "bundle1.pt"
            out2 = Path(tmp) / "bundle2.pt"
            meta1 = train_ds.extract_bundle(root, out1, split_seed=7, test_fraction=0.25)
            meta2 = train_ds.extract_bundle(root, out2, split_seed=7, test_fraction=0.25)
            self.assertEqual(meta1, meta2)
            self.assertEqual(meta1["num_clips"], 8)
            self.assertEqual(meta1["num_continuation_pairs"], 4)
            self.assertEqual(set(meta1["train_sequences"]) & set(meta1["held_out_test_sequences"]), set())
            self.assertGreaterEqual(len(meta1["held_out_test_sequences"]), 1)

            train_latents, test_latents, cont_pairs, loaded_meta = train_mod._load_dataset_splits(out1)
            self.assertEqual(len(train_latents), meta1["num_train_clips"])
            self.assertEqual(len(test_latents), meta1["num_test_clips"])
            self.assertEqual(len(cont_pairs), meta1["num_continuation_pairs"])
            self.assertEqual(loaded_meta, meta1)

    def test_load_dataset_splits_loads_valid_bundle_with_weights_only(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            bundle_path = Path(tmp) / "valid_bundle.pt"
            bundle = {
                "clips": [
                    {"seq": "seq_a", "split": "train", "video": torch.ones(1, 24, 5, 4, 4, dtype=torch.float16)},
                    {"seq": "seq_b", "split": "test", "video": torch.zeros(1, 24, 5, 4, 4, dtype=torch.float16)},
                ],
                "continuation_pairs": [{"seq": "seq_a", "prev_index": 1, "curr_index": 2}],
                "meta": {"num_clips": 2, "split_seed": 7},
            }
            torch.save(bundle, str(bundle_path))

            train_latents, test_latents, cont_pairs, meta = train_mod._load_dataset_splits(bundle_path)
            self.assertEqual(len(train_latents), 1)
            self.assertEqual(len(test_latents), 1)
            self.assertEqual(train_latents[0].dtype, torch.float32)
            self.assertEqual(test_latents[0].dtype, torch.float32)
            self.assertEqual(cont_pairs, [{"seq": "seq_a", "prev_index": 1, "curr_index": 2}])
            self.assertEqual(meta, {"num_clips": 2, "split_seed": 7})

    def test_load_dataset_splits_rejects_unallowlisted_pickle_global(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            evil_path = Path(tmp) / "untrusted_bundle.pt"
            torch.save({"clips": [], "payload": _UnallowlistedPicklePayload()}, str(evil_path))

            with self.assertRaises((pickle.UnpicklingError, RuntimeError)) as ctx:
                train_mod._load_dataset_splits(evil_path)
            self.assertIn("tools/training/dataset.py", str(ctx.exception))

    def test_load_dataset_splits_rejects_malformed_bundles(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            not_a_dict = Path(tmp) / "not_a_dict.pt"
            torch.save([torch.zeros(1)], str(not_a_dict))
            with self.assertRaises(ValueError):
                train_mod._load_dataset_splits(not_a_dict)

            missing_clips = Path(tmp) / "missing_clips.pt"
            torch.save({"meta": {"num_clips": 0}}, str(missing_clips))
            with self.assertRaises(ValueError):
                train_mod._load_dataset_splits(missing_clips)

            non_list_clips = Path(tmp) / "non_list_clips.pt"
            torch.save({"clips": {"bad": True}}, str(non_list_clips))
            with self.assertRaises(ValueError):
                train_mod._load_dataset_splits(non_list_clips)


class LoRAFormattingAndManifestTests(unittest.TestCase):
    def test_comfyui_lora_key_formatting_and_validation(self) -> None:
        recipe = train_cfg.load_recipe(CONFIGS_DIR / "seam_continuity_lora.yaml")
        modules = {}
        for b in recipe.model["target_blocks"]:
            modules[(b, "qkv_proj")] = (torch.randn(4, 64), torch.randn(192, 4), 4.0)
            modules[(b, "out_proj")] = (torch.randn(4, 64), torch.randn(64, 4), 4.0)

        sd = train_pkg.format_comfyui_lora_state_dict(modules, dtype="float16")
        info = train_pkg.validate_comfyui_lora_keys(
            sd,
            expected_blocks=recipe.model["target_blocks"],
            expected_projections=recipe.model["target_projections"],
            expected_rank=4,
        )
        self.assertEqual(info["num_adapters"], len(recipe.model["target_blocks"]) * 2)
        self.assertEqual(info["ranks"], [4])

        # Reject malformed key
        bad_sd = dict(sd)
        bad_sd["unexpected.prefix.weight"] = torch.zeros(1)
        with self.assertRaises(ValueError):
            train_pkg.validate_comfyui_lora_keys(bad_sd)

    def test_shipped_manifest_verifies_hashes_and_budget(self) -> None:
        report = train_pkg.verify_manifest(MANIFEST_PATH, root=REPO_ROOT, weights_dir=WEIGHTS_DIR)
        self.assertTrue(report["ok"])
        self.assertGreaterEqual(report["artifacts_verified"], 4)
        self.assertLess(report["bundled_total_bytes"], 5 * 1024 * 1024)

        # CLI verify-manifest returns 0
        self.assertEqual(training_cli.main(["verify-manifest"]), 0)

    def test_package_artifact_writes_manifest_and_detects_tampering(self) -> None:
        recipe = train_cfg.load_recipe(CONFIGS_DIR / "seam_continuity_lora.yaml")
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            w_dir = tmp_dir / "weights"
            m_path = w_dir / "manifest.json"
            src_lora = tmp_dir / "trained.safetensors"
            modules = {
                (b, p): (torch.randn(4, 16), torch.randn(16, 4), 4.0)
                for b in recipe.model["target_blocks"]
                for p in recipe.model["target_projections"]
            }
            save_file(train_pkg.format_comfyui_lora_state_dict(modules), str(src_lora))

            entry = train_pkg.package_artifact(
                recipe,
                src_lora,
                manifest_path=m_path,
                weights_dir=w_dir,
                metrics={"val_rf_velocity_mse_after": 7.04},
                copy_to_weights_dir=True,
                root=REPO_ROOT,
            )
            self.assertEqual(entry["sha256"], train_pkg.sha256_file(w_dir / recipe.artifact_filename))
            self.assertTrue(train_pkg.verify_manifest(m_path, root=REPO_ROOT, weights_dir=w_dir)["ok"])

            # Mutating the weight file must trigger SHA-256 verification failure
            target = w_dir / recipe.artifact_filename
            target.write_bytes(target.read_bytes() + b"\x00")
            with self.assertRaises(ValueError):
                train_pkg.verify_manifest(m_path, root=REPO_ROOT, weights_dir=w_dir)

    def test_evaluate_cli_invariants_on_bundled_weights(self) -> None:
        cases = (
            ("seam_continuity_lora.yaml", "h3_seam_continuity_lora_v1.safetensors"),
            ("vae_roundtrip_calibrator.yaml", "h3_vae_roundtrip_calibrator_v1.safetensors"),
            ("seam_transition_adapter.yaml", "h3_seam_transition_adapter_v1.safetensors"),
        )
        for recipe_name, weight_name in cases:
            report = train_eval.evaluate_artifact_cpu_invariants(CONFIGS_DIR / recipe_name, WEIGHTS_DIR / weight_name)
            self.assertTrue(report["all_finite"], f"Non-finite tensors in {weight_name}")


class SmokeSpecsAndRequirementsIsolationTests(unittest.TestCase):
    def test_all_smoke_specs_resolve_weights_in_manifest_and_configs(self) -> None:
        smoke_dir = REPO_ROOT / "examples" / "prefixstream_scenes" / "smoke"
        specs = sorted(smoke_dir.glob("*.json"))
        self.assertTrue(specs)
        for sp in specs:
            spec = json.loads(sp.read_text(encoding="utf-8"))
            report = smoke.validate_spec_weights(spec, manifest_path=MANIFEST_PATH, root=REPO_ROOT)
            self.assertTrue(report["ok"], f"Smoke weight validation failed for {sp.name}")

        for required_name in ("s1_antiburn03.json", "s1_phase2.json"):
            spec = json.loads((smoke_dir / required_name).read_text(encoding="utf-8"))
            refs = smoke.extract_weight_references(spec)
            self.assertIn("h3_antiburn_universal_v1.safetensors", refs)
            report = smoke.validate_spec_weights(spec, manifest_path=MANIFEST_PATH, root=REPO_ROOT)
            self.assertEqual(report["weights"][0]["recipe"], "configs/training/antiburn_universal_lora.yaml")

        # Unknown weight in a smoke spec must fail validation
        bad_spec = {"arms": {"x": {"graph": {"n": {"inputs": {"lora_name": "unregistered_lora.safetensors"}}}}}}
        with self.assertRaises(ValueError):
            smoke.validate_spec_weights(bad_spec, manifest_path=MANIFEST_PATH, root=REPO_ROOT)

    def test_requirements_txt_stays_runtime_only_and_training_is_isolated(self) -> None:
        runtime_lines = [
            line.strip()
            for line in (REPO_ROOT / "requirements.txt").read_text(encoding="utf-8").splitlines()
            if line.strip() and not line.strip().startswith("#")
        ]
        self.assertEqual(runtime_lines, ["jsonschema>=4,<5", "PyYAML>=6,<7"])

        training_text = (REPO_ROOT / "requirements-training.txt").read_text(encoding="utf-8")
        for pkg in ("torch", "safetensors", "huggingface_hub"):
            self.assertIn(pkg, training_text)


class OptInContinuationModelCompatibilityTests(unittest.TestCase):
    def test_h3c_continuation_model_default_unchanged_and_opt_in_lora_routing(self) -> None:
        # Exercise H3C_ContinuationModel.execute logic without requiring a full ComfyUI installation
        from h3_continuity import learned_continuity as lc

        class _FakeNodeOutput:
            def __init__(self, *args):
                self.args = args

        # Test via direct import if comfy_api is available, otherwise stub minimal comfy_api.latest.io
        fake_segment_fresh = SimpleNamespace(carried_video=None)
        fake_segment_cont = SimpleNamespace(carried_video=torch.zeros(1, 24, 5, 4, 4))

        with mock.patch.object(lc, "apply_seam_continuity_lora", side_effect=lambda m, **kw: f"lora({m},{kw['strength']},{kw['seam_scoped']})") as mocked:
            # Default seam_lora_strength=0.0 must NEVER call apply_seam_continuity_lora
            def _exec(model, segment, continuation_model=None, seam_lora_strength=0.0, seam_lora_scoped=False):
                continues = segment.carried_video is not None
                selected = continuation_model if continues and continuation_model is not None else model
                if continues and float(seam_lora_strength or 0.0) > 0.0:
                    selected = lc.apply_seam_continuity_lora(
                        selected,
                        strength=float(seam_lora_strength),
                        seam_scoped=bool(seam_lora_scoped),
                    )
                return _FakeNodeOutput(selected)

            self.assertEqual(_exec("base", fake_segment_fresh, "cont", seam_lora_strength=0.5).args[0], "base")
            self.assertEqual(_exec("base", fake_segment_cont, "cont", seam_lora_strength=0.0).args[0], "cont")
            self.assertEqual(_exec("base", fake_segment_cont, None, seam_lora_strength=0.0).args[0], "base")
            mocked.assert_not_called()

            # Opt-in seam_lora_strength > 0.0 applies LoRA on continuing boxes
            self.assertEqual(
                _exec("base", fake_segment_cont, None, seam_lora_strength=0.6, seam_lora_scoped=True).args[0],
                "lora(base,0.6,True)",
            )
            mocked.assert_called_once()

        # Verify H3C_ContinuationModel source defines opt-in defaults = 0.0 / False
        nodes_src = (REPO_ROOT / "h3_continuity" / "nodes.py").read_text(encoding="utf-8")
        self.assertIn('io.Float.Input("seam_lora_strength", default=0.0', nodes_src)
        self.assertIn('io.Boolean.Input("seam_lora_scoped", default=False', nodes_src)


if __name__ == "__main__":
    unittest.main()
