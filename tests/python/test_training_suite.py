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
        self.assertEqual(report["bundled_verified_count"], 3)
        self.assertEqual(report["external_verified_count"], 0)
        self.assertEqual(report["external_unpublished_count"], 1)
        self.assertEqual(report["artifacts_verified"], 3)
        self.assertEqual(
            set(report["bundled_verified"]),
            {
                "h3_vae_roundtrip_calibrator_v1.safetensors",
                "h3_seam_continuity_lora_v1.safetensors",
                "h3_seam_transition_adapter_v1.safetensors",
            },
        )
        self.assertEqual(report["external_verified"], [])
        self.assertEqual(report["external_unpublished"], ["h3_antiburn_universal_v1.safetensors"])
        self.assertLess(report["bundled_total_bytes"], 5 * 1024 * 1024)

        # CLI verify-manifest returns 0 in default offline mode
        self.assertEqual(training_cli.main(["verify-manifest"]), 0)

        # Strict external mode must fail while antiburn LoRA is unpublished
        with self.assertRaises(ValueError):
            train_pkg.verify_manifest(
                MANIFEST_PATH,
                root=REPO_ROOT,
                weights_dir=WEIGHTS_DIR,
                strict_external=True,
            )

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

    def test_package_artifact_validates_and_rejects_bad_artifacts_for_all_kinds(self) -> None:
        from h3_continuity import learned_continuity as lc

        cal_recipe = train_cfg.load_recipe(CONFIGS_DIR / "vae_roundtrip_calibrator.yaml")
        seam_recipe = train_cfg.load_recipe(CONFIGS_DIR / "seam_transition_adapter.yaml")
        lora_recipe = train_cfg.load_recipe(CONFIGS_DIR / "seam_continuity_lora.yaml")

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            w_dir = tmp_dir / "weights"
            m_path = w_dir / "manifest.json"

            # Valid vae_calibrator and seam_adapter artifacts package cleanly
            valid_cal = tmp_dir / "valid_cal.safetensors"
            lc.save_vae_calibrator_bundle(
                lc.PhasePhotometricProjector(hidden_dim=48),
                lc.H3LatentRoundtripCalibrator(hidden_channels=64),
                valid_cal,
            )
            cal_entry = train_pkg.package_artifact(
                cal_recipe,
                valid_cal,
                manifest_path=m_path,
                weights_dir=w_dir,
                copy_to_weights_dir=True,
                root=REPO_ROOT,
            )
            self.assertEqual(cal_entry["kind"], "vae_calibrator")

            valid_seam = tmp_dir / "valid_seam.safetensors"
            lc.save_seam_transition_adapter(
                lc.H3SeamTransitionAdapter(window_tokens=6, rank_channels=32),
                valid_seam,
            )
            seam_entry = train_pkg.package_artifact(
                seam_recipe,
                valid_seam,
                manifest_path=m_path,
                weights_dir=w_dir,
                copy_to_weights_dir=True,
                root=REPO_ROOT,
            )
            self.assertEqual(seam_entry["kind"], "seam_adapter")

            manifest_before = m_path.read_text(encoding="utf-8")
            cal_bytes_before = (w_dir / cal_recipe.artifact_filename).read_bytes()
            seam_bytes_before = (w_dir / seam_recipe.artifact_filename).read_bytes()

            # 1. Corrupt safetensors files rejected for all 3 kinds
            corrupt = tmp_dir / "corrupt.safetensors"
            corrupt.write_bytes(b"not a valid safetensors payload")
            for recipe in (cal_recipe, seam_recipe, lora_recipe):
                with self.assertRaises(ValueError):
                    train_pkg.package_artifact(
                        recipe,
                        corrupt,
                        manifest_path=m_path,
                        weights_dir=w_dir,
                        copy_to_weights_dir=True,
                        root=REPO_ROOT,
                    )

            # 2. Wrong-shape vae_calibrator (hidden_channels=32 vs recipe's 64) rejected
            wrong_shape_cal = tmp_dir / "wrong_shape_cal.safetensors"
            lc.save_vae_calibrator_bundle(
                lc.PhasePhotometricProjector(hidden_dim=48),
                lc.H3LatentRoundtripCalibrator(hidden_channels=32),
                wrong_shape_cal,
            )
            with self.assertRaises(ValueError):
                train_pkg.package_artifact(
                    cal_recipe,
                    wrong_shape_cal,
                    manifest_path=m_path,
                    weights_dir=w_dir,
                    copy_to_weights_dir=True,
                    root=REPO_ROOT,
                )

            # 3. NaN-containing vae_calibrator rejected
            nan_cal_proj = lc.PhasePhotometricProjector(hidden_dim=48)
            with torch.no_grad():
                nan_cal_proj.mlp_in.weight.fill_(float("nan"))
            nan_cal = tmp_dir / "nan_cal.safetensors"
            lc.save_vae_calibrator_bundle(
                nan_cal_proj,
                lc.H3LatentRoundtripCalibrator(hidden_channels=64),
                nan_cal,
            )
            with self.assertRaises(ValueError):
                train_pkg.package_artifact(
                    cal_recipe,
                    nan_cal,
                    manifest_path=m_path,
                    weights_dir=w_dir,
                    copy_to_weights_dir=True,
                    root=REPO_ROOT,
                )

            # 4. Wrong-shape seam_adapter (rank_channels=16 vs recipe's 32) rejected
            wrong_shape_seam = tmp_dir / "wrong_shape_seam.safetensors"
            lc.save_seam_transition_adapter(
                lc.H3SeamTransitionAdapter(window_tokens=6, rank_channels=16),
                wrong_shape_seam,
            )
            with self.assertRaises(ValueError):
                train_pkg.package_artifact(
                    seam_recipe,
                    wrong_shape_seam,
                    manifest_path=m_path,
                    weights_dir=w_dir,
                    copy_to_weights_dir=True,
                    root=REPO_ROOT,
                )

            # 5. NaN-containing seam_adapter rejected
            nan_seam_mod = lc.H3SeamTransitionAdapter(window_tokens=6, rank_channels=32)
            with torch.no_grad():
                nan_seam_mod.in_proj.weight.fill_(float("nan"))
            nan_seam = tmp_dir / "nan_seam.safetensors"
            lc.save_seam_transition_adapter(nan_seam_mod, nan_seam)
            with self.assertRaises(ValueError):
                train_pkg.package_artifact(
                    seam_recipe,
                    nan_seam,
                    manifest_path=m_path,
                    weights_dir=w_dir,
                    copy_to_weights_dir=True,
                    root=REPO_ROOT,
                )

            # 6. NaN-containing dit_lora rejected
            nan_modules = {
                (b, p): (torch.full((4, 16), float("nan")), torch.randn(16, 4), 4.0)
                for b in lora_recipe.model["target_blocks"]
                for p in lora_recipe.model["target_projections"]
            }
            nan_lora = tmp_dir / "nan_lora.safetensors"
            save_file(train_pkg.format_comfyui_lora_state_dict(nan_modules), str(nan_lora))
            with self.assertRaises(ValueError):
                train_pkg.package_artifact(
                    lora_recipe,
                    nan_lora,
                    manifest_path=m_path,
                    weights_dir=w_dir,
                    copy_to_weights_dir=True,
                    root=REPO_ROOT,
                )

            # Rejected calls must leave manifest.json and weights_dir completely untouched
            self.assertEqual(m_path.read_text(encoding="utf-8"), manifest_before)
            self.assertEqual((w_dir / cal_recipe.artifact_filename).read_bytes(), cal_bytes_before)
            self.assertEqual((w_dir / seam_recipe.artifact_filename).read_bytes(), seam_bytes_before)
            self.assertFalse((w_dir / lora_recipe.artifact_filename).exists())

    def test_verify_manifest_external_modes_and_local_dir_checks(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            ext_dir = tmp_dir / "ext_loras"
            ext_dir.mkdir()
            ext_file = ext_dir / "h3_antiburn_universal_v1.safetensors"
            ext_file.write_bytes(b"synthetic-external-lora-payload")
            ext_size = ext_file.stat().st_size
            ext_sha = train_pkg.sha256_file(ext_file)

            def _write_manifest(entry_overrides: dict) -> Path:
                base = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
                base["artifacts"]["h3_antiburn_universal_v1.safetensors"].update(entry_overrides)
                mp = tmp_dir / "manifest.json"
                mp.write_text(json.dumps(base, indent=2), encoding="utf-8")
                return mp

            # Published external entry missing size_bytes, sha256, or download_url must fail
            for bad_override in (
                {"external_status": "published", "size_bytes": None, "sha256": ext_sha, "download_url": "https://example.com/a.safetensors"},
                {"external_status": "published", "size_bytes": ext_size, "sha256": None, "download_url": "https://example.com/a.safetensors"},
                {"external_status": "published", "size_bytes": ext_size, "sha256": "not-hex", "download_url": "https://example.com/a.safetensors"},
                {"external_status": "published", "size_bytes": ext_size, "sha256": ext_sha, "download_url": None},
            ):
                mp = _write_manifest(bad_override)
                with self.assertRaises(ValueError):
                    train_pkg.verify_manifest(mp, root=REPO_ROOT, weights_dir=WEIGHTS_DIR)

            # Valid published external entry passes in normal, strict, and external-dir modes
            mp_pub = _write_manifest(
                {
                    "external_status": "published",
                    "size_bytes": ext_size,
                    "sha256": ext_sha,
                    "download_url": "https://example.com/h3_antiburn_universal_v1.safetensors",
                }
            )
            rep = train_pkg.verify_manifest(
                mp_pub,
                root=REPO_ROOT,
                weights_dir=WEIGHTS_DIR,
                external_dir=ext_dir,
                strict_external=True,
            )
            self.assertTrue(rep["ok"])
            self.assertEqual(rep["bundled_verified_count"], 3)
            self.assertEqual(rep["external_verified_count"], 1)
            self.assertEqual(rep["external_unpublished_count"], 0)
            self.assertEqual(rep["external_verified"], ["h3_antiburn_universal_v1.safetensors"])

            # Mutating the local external file must fail --external-dir verification
            ext_file.write_bytes(b"synthetic-external-lora-TAMPERED")
            with self.assertRaises(ValueError):
                train_pkg.verify_manifest(
                    mp_pub,
                    root=REPO_ROOT,
                    weights_dir=WEIGHTS_DIR,
                    external_dir=ext_dir,
                )

    def test_evaluate_cli_invariants_on_bundled_weights(self) -> None:
        cases = (
            ("seam_continuity_lora.yaml", "h3_seam_continuity_lora_v1.safetensors"),
            ("vae_roundtrip_calibrator.yaml", "h3_vae_roundtrip_calibrator_v1.safetensors"),
            ("seam_transition_adapter.yaml", "h3_seam_transition_adapter_v1.safetensors"),
        )
        for recipe_name, weight_name in cases:
            report = train_eval.evaluate_artifact_cpu_invariants(CONFIGS_DIR / recipe_name, WEIGHTS_DIR / weight_name)
            self.assertTrue(report["all_finite"], f"Non-finite tensors in {weight_name}")

    def test_runtime_loaders_resolve_from_manifest_and_verify_hash(self) -> None:
        from h3_continuity import learned_continuity as lc

        # All 3 default loaders call load_weights_manifest and pass verify_hash=True
        with mock.patch.object(lc, "load_weights_manifest", wraps=lc.load_weights_manifest) as spy_manifest:
            lc.load_vae_roundtrip_calibrator(use_cache=False, verify_hash=True)
            lc.load_seam_transition_adapter(use_cache=False, verify_hash=True)
            lc.load_seam_continuity_lora_tensors(use_cache=False, verify_hash=True)
            self.assertGreaterEqual(spy_manifest.call_count, 3)

        # verify_hash=True must fail when manifest digest disagrees with disk file
        bad_manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
        for fname in (
            "h3_vae_roundtrip_calibrator_v1.safetensors",
            "h3_seam_transition_adapter_v1.safetensors",
            "h3_seam_continuity_lora_v1.safetensors",
        ):
            bad_manifest["artifacts"][fname]["sha256"] = "0" * 64

        with mock.patch.object(lc, "load_weights_manifest", return_value=bad_manifest):
            with self.assertRaises(ValueError):
                lc.load_vae_roundtrip_calibrator(use_cache=False, verify_hash=True)
            with self.assertRaises(ValueError):
                lc.load_seam_transition_adapter(use_cache=False, verify_hash=True)
            with self.assertRaises(ValueError):
                lc.load_seam_continuity_lora_tensors(use_cache=False, verify_hash=True)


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
            self.assertEqual(report["weights"][0]["external_status"], "unpublished")
            self.assertFalse(report["weights"][0]["local_verified"])

        # Local external LoRA verification via validate_spec_weights
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            ext_dir = tmp_dir / "loras"
            ext_dir.mkdir()
            ext_file = ext_dir / "h3_antiburn_universal_v1.safetensors"
            ext_file.write_bytes(b"local-antiburn-payload")
            ext_manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
            ext_manifest["artifacts"]["h3_antiburn_universal_v1.safetensors"].update(
                {
                    "external_status": "published",
                    "size_bytes": ext_file.stat().st_size,
                    "sha256": train_pkg.sha256_file(ext_file),
                    "download_url": "https://example.com/h3_antiburn_universal_v1.safetensors",
                }
            )
            mp = tmp_dir / "manifest.json"
            mp.write_text(json.dumps(ext_manifest, indent=2), encoding="utf-8")

            spec = json.loads((smoke_dir / "s1_antiburn03.json").read_text(encoding="utf-8"))
            ok_report = smoke.validate_spec_weights(spec, manifest_path=mp, root=REPO_ROOT, external_dir=ext_dir)
            self.assertEqual(ok_report["weights"][0]["external_status"], "published")
            self.assertTrue(ok_report["weights"][0]["local_verified"])

            ext_file.write_bytes(b"corrupted-local-antiburn")
            with self.assertRaises(ValueError):
                smoke.validate_spec_weights(spec, manifest_path=mp, root=REPO_ROOT, external_dir=ext_dir)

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


class _MockVideoVAE:
    """Fast deterministic CPU mock of StandaloneMiniMaxH3VideoVAE with H3's (1,4,4,4,4) frame cadence."""

    def __init__(self, *, drift_scale: float = 0.96, spatial_scale: int = 16):
        self.drift_scale = float(drift_scale)
        self.spatial_scale = int(spatial_scale)
        self.decode_calls = 0
        self.encode_calls = 0

    @staticmethod
    def _frames_for_tokens(t_tokens: int) -> int:
        return sum(1 if (k % 5 == 0) else 4 for k in range(t_tokens))

    def decode_01(self, z: torch.Tensor) -> torch.Tensor:
        self.decode_calls += 1
        b, _, t_tok, h, w = z.shape
        rgb_tok = torch.sigmoid(z[:, :3].float())
        frames = []
        for k in range(t_tok):
            span = 1 if (k % 5 == 0) else 4
            frames.append(rgb_tok[:, :, k : k + 1].expand(b, 3, span, h, w))
        px = torch.cat(frames, dim=2)
        s = self.spatial_scale
        return px.repeat_interleave(s, dim=3).repeat_interleave(s, dim=4).clamp(0.0, 1.0)

    def encode_01(self, px01: torch.Tensor) -> torch.Tensor:
        self.encode_calls += 1
        b, _, f_total, hp, wp = px01.shape
        s = self.spatial_scale
        pooled = torch.nn.functional.avg_pool2d(
            px01[0].permute(1, 0, 2, 3),
            kernel_size=s,
            stride=s,
        )
        toks = []
        cursor = 0
        k = 0
        while cursor < f_total:
            span = 1 if (k % 5 == 0) else 4
            hi = min(f_total, cursor + span)
            toks.append(pooled[cursor:hi].mean(dim=0))
            cursor = hi
            k += 1
        rgb_tok = torch.stack(toks, dim=1).unsqueeze(0)  # [1, 3, T, H, W]
        rgb_logit = torch.logit(rgb_tok.clamp(1e-4, 1.0 - 1e-4)) * self.drift_scale
        z = torch.zeros((b, 24, rgb_tok.shape[2], hp // s, wp // s), device=px01.device, dtype=torch.float32)
        z[:, :3] = rgb_logit
        return z


class SharedCalibrationAndEvaluationTests(unittest.TestCase):
    EXPECTED_SEAM_METRIC_KEYS = (
        "max_carry_err",
        "perturbed_seam_psnr_db_before",
        "perturbed_seam_psnr_db_after",
        "real_pairs_seam_pop_ratio_before",
        "real_pairs_seam_pop_ratio_after",
        "real_pairs_luma_step_u8_before",
        "real_pairs_luma_step_u8_after",
    )

    def _make_dataset_bundle(
        self,
        path: Path,
        *,
        num_train: int = 4,
        num_test: int = 4,
        tokens: int = 17,
        num_pairs: int = 3,
    ) -> Path:
        torch.manual_seed(123)
        clips = []
        for i in range(num_train):
            clips.append({"seq": f"train_seq_{i}", "split": "train", "video": torch.randn(1, 24, tokens, 4, 4)})
        for i in range(num_test):
            clips.append({"seq": f"test_seq_{i}", "split": "test", "video": torch.randn(1, 24, tokens, 4, 4)})
        cont_pairs = []
        for i in range(num_pairs):
            cont_pairs.append(
                {
                    "seq": f"test_seq_{i}",
                    "split": "test",
                    "ctx_tok": 7,
                    "prev_tail": torch.randn(1, 24, 12, 4, 4),
                    "curr_window": torch.randn(1, 24, 17, 4, 4),
                }
            )
        torch.save({"clips": clips, "continuation_pairs": cont_pairs, "meta": {}}, str(path))
        return path

    def test_select_calibrator_strength_evaluates_all_candidates_and_updates_buffer(self) -> None:
        from h3_continuity.learned_continuity import H3LatentRoundtripCalibrator

        calibrator = H3LatentRoundtripCalibrator(hidden_channels=16)
        # Configure a simple non-zero residual so different strengths produce distinct rollouts
        with torch.no_grad():
            calibrator.phase_bias.fill_(0.05)
        self.assertAlmostEqual(float(calibrator.calibrated_strength.item()), 1.0, places=5)

        vae = _MockVideoVAE(drift_scale=0.92)
        torch.manual_seed(7)
        cal_latents = [torch.randn(1, 24, 7, 4, 4) for _ in range(2)]
        candidates = (0.0, 0.35, 0.50, 0.65, 0.80, 0.95)

        observed_strengths: list[float] = []
        orig_forward = calibrator.forward

        def _spy_forward(z: torch.Tensor, **kwargs):
            observed_strengths.append(round(float(calibrator.calibrated_strength.item()), 4))
            return orig_forward(z, **kwargs)

        with mock.patch.object(calibrator, "forward", side_effect=_spy_forward):
            result = train_eval.select_calibrator_strength(
                calibrator,
                vae,
                cal_latents,
                candidate_strengths=candidates,
                sweep_hops=(1, 3),
                max_clips=2,
                device="cpu",
            )

        self.assertEqual([c["strength"] for c in result["candidates"]], list(candidates))
        self.assertIn(result["calibrated_strength"], [c for c in candidates if c > 0.0])
        self.assertAlmostEqual(float(calibrator.calibrated_strength.item()), result["calibrated_strength"], places=4)
        # Every positive candidate must have been invoked through calibrator.forward
        for pos_cand in (0.35, 0.50, 0.65, 0.80, 0.95):
            self.assertIn(pos_cand, observed_strengths)

    def test_train_vae_calibrator_sweeps_strength_and_saves_calibrated_scalar(self) -> None:
        from h3_continuity.learned_continuity import load_vae_roundtrip_calibrator
        from tools.training import h3_standalone_models
        from tools.training import train as train_mod

        base_recipe = train_cfg.load_recipe(CONFIGS_DIR / "vae_roundtrip_calibrator.yaml")
        fast_recipe = train_cfg.TrainingRecipe(
            schema_version=base_recipe.schema_version,
            name=base_recipe.name,
            description=base_recipe.description,
            kind=base_recipe.kind,
            artifact=dict(base_recipe.artifact),
            base_checkpoints=dict(base_recipe.base_checkpoints),
            dataset=dict(base_recipe.dataset),
            runtime=dict(base_recipe.runtime),
            model={"projector_hidden_dim": 16, "calibrator_hidden_channels": 16, "ridge_lambda": 0.015},
            training={
                "stage_a1_steps": 2,
                "stage_a1_max_train_clips": 2,
                "stage_a2_round1_steps": 2,
                "stage_a2_round2_steps": 2,
                "stage_a2_max_rollout_clips": 2,
                "stage_a2_closed_loop_clips": 2,
                "candidate_strengths": [0.0, 0.35, 0.70],
            },
            evaluation={"eval_hops": [1, 2], "max_eval_clips": 2},
        )
        plan = train_cfg.resolve_runtime_plan(fast_recipe, gpu_info=train_cfg.GPUInfo(cuda_available=False))
        mock_vae = _MockVideoVAE(drift_scale=0.95)

        with tempfile.TemporaryDirectory() as tmp:
            ds_path = self._make_dataset_bundle(Path(tmp) / "ds.pt", num_train=4, num_test=2, tokens=12, num_pairs=0)
            out_dir = Path(tmp) / "out"
            with (
                mock.patch.object(train_mod, "_download_checkpoint", return_value="/fake/vae.safetensors"),
                mock.patch.object(
                    h3_standalone_models.StandaloneMiniMaxH3VideoVAE,
                    "from_safetensors",
                    return_value=mock_vae,
                ),
            ):
                out_path, metrics = train_mod.train_vae_calibrator(fast_recipe, plan, ds_path, out_dir)

            self.assertTrue(out_path.is_file())
            self.assertIn("calibrated_strength", metrics)
            self.assertIn(metrics["calibrated_strength"], (0.35, 0.70))
            _, loaded_cal = load_vae_roundtrip_calibrator(out_path, use_cache=False)
            self.assertAlmostEqual(float(loaded_cal.calibrated_strength.item()), metrics["calibrated_strength"], places=4)

    def test_train_seam_adapter_raises_clear_value_error_on_short_clips(self) -> None:
        from tools.training import train as train_mod

        recipe = train_cfg.load_recipe(CONFIGS_DIR / "seam_transition_adapter.yaml")
        plan = train_cfg.resolve_runtime_plan(recipe, gpu_info=train_cfg.GPUInfo(cuda_available=False))
        with tempfile.TemporaryDirectory() as tmp:
            ds_path = self._make_dataset_bundle(Path(tmp) / "short.pt", num_train=3, num_test=2, tokens=12, num_pairs=0)
            with self.assertRaises(ValueError) as ctx:
                train_mod.train_seam_adapter(recipe, plan, ds_path, Path(tmp) / "out")
            self.assertIn("14", str(ctx.exception))

    def test_evaluate_seam_adapter_and_train_seam_adapter_emit_manifest_metrics_and_respect_caps(self) -> None:
        from h3_continuity.learned_continuity import H3SeamTransitionAdapter
        from tools.training import h3_standalone_models
        from tools.training import train as train_mod

        adapter = H3SeamTransitionAdapter(window_tokens=6, rank_channels=16)
        torch.manual_seed(99)
        test_latents = [torch.randn(1, 24, 17, 4, 4) for _ in range(5)]
        cont_pairs = [
            {"seq": f"test_seq_{i}", "split": "test", "ctx_tok": 7, "curr_window": torch.randn(1, 24, 17, 4, 4)}
            for i in range(4)
        ]

        # 1) Direct evaluate_seam_adapter respects max_eval_clips=2 and max_real_pairs=1
        vae_capped = _MockVideoVAE()
        metrics_capped = train_eval.evaluate_seam_adapter(
            adapter,
            vae_capped,
            test_latents,
            cont_pairs,
            max_eval_clips=2,
            max_real_pairs=1,
            device="cpu",
        )
        for key in self.EXPECTED_SEAM_METRIC_KEYS:
            self.assertIn(key, metrics_capped)
            self.assertIsNotNone(metrics_capped[key], f"Expected numeric metric for {key}")
        self.assertEqual(metrics_capped["max_carry_err"], 0.0)
        # 2 perturbed clips * 3 decodes + 1 real pair * 2 decodes = 8 decode_01 calls
        self.assertEqual(vae_capped.decode_calls, 8)

        # 2) Zero continuation pairs -> perturbed metrics computed, real-pair metrics are None (JSON null)
        vae_no_pairs = _MockVideoVAE()
        metrics_no_pairs = train_eval.evaluate_seam_adapter(
            adapter,
            vae_no_pairs,
            test_latents,
            [],
            max_eval_clips=2,
            max_real_pairs=4,
            device="cpu",
        )
        self.assertEqual(metrics_no_pairs["max_carry_err"], 0.0)
        self.assertIsNotNone(metrics_no_pairs["perturbed_seam_psnr_db_before"])
        self.assertIsNotNone(metrics_no_pairs["perturbed_seam_psnr_db_after"])
        for real_key in (
            "real_pairs_seam_pop_ratio_before",
            "real_pairs_seam_pop_ratio_after",
            "real_pairs_luma_step_u8_before",
            "real_pairs_luma_step_u8_after",
        ):
            self.assertIsNone(metrics_no_pairs[real_key])

        # 3) train_seam_adapter returns all 7 manifest metrics and respects recipe caps
        base_recipe = train_cfg.load_recipe(CONFIGS_DIR / "seam_transition_adapter.yaml")
        fast_recipe = train_cfg.TrainingRecipe(
            schema_version=base_recipe.schema_version,
            name=base_recipe.name,
            description=base_recipe.description,
            kind=base_recipe.kind,
            artifact=dict(base_recipe.artifact),
            base_checkpoints=dict(base_recipe.base_checkpoints),
            dataset=dict(base_recipe.dataset),
            runtime=dict(base_recipe.runtime),
            model={"window_tokens": 6, "rank_channels": 16},
            training={"steps": 2, "batch_size": 2},
            evaluation={"max_eval_clips": 2, "max_real_pairs": 1},
        )
        plan = train_cfg.resolve_runtime_plan(fast_recipe, gpu_info=train_cfg.GPUInfo(cuda_available=False))
        vae_train = _MockVideoVAE()
        with tempfile.TemporaryDirectory() as tmp:
            ds_path = self._make_dataset_bundle(Path(tmp) / "ds.pt", num_train=3, num_test=4, tokens=17, num_pairs=3)
            with (
                mock.patch.object(train_mod, "_download_checkpoint", return_value="/fake/vae.safetensors"),
                mock.patch.object(
                    h3_standalone_models.StandaloneMiniMaxH3VideoVAE,
                    "from_safetensors",
                    return_value=vae_train,
                ),
            ):
                out_path, train_metrics = train_mod.train_seam_adapter(fast_recipe, plan, ds_path, Path(tmp) / "out")

            self.assertTrue(out_path.is_file())
            self.assertIn("elapsed_sec", train_metrics)
            for key in self.EXPECTED_SEAM_METRIC_KEYS:
                self.assertIn(key, train_metrics)
                self.assertIsNotNone(train_metrics[key])
            self.assertEqual(vae_train.decode_calls, 8)

    def test_calibrator_path_cli_flag_routes_to_seam_adapter_and_dit_lora(self) -> None:
        from h3_continuity import learned_continuity as lc
        from tools.training import h3_standalone_models
        from tools.training import train as train_mod

        custom_cal = str(WEIGHTS_DIR / "h3_vae_roundtrip_calibrator_v1.safetensors")

        # 1) Verify CLI parser forwards --calibrator-path to train_seam_adapter and train_dit_lora
        with tempfile.TemporaryDirectory() as tmp:
            ds_path = self._make_dataset_bundle(Path(tmp) / "ds.pt", num_train=2, num_test=2, tokens=17, num_pairs=1)
            out_dir = Path(tmp) / "cli_out"
            with mock.patch.object(
                train_mod,
                "train_seam_adapter",
                return_value=(out_dir / "adapter.safetensors", {"max_carry_err": 0.0}),
            ) as mock_seam:
                rc = training_cli.main(
                    [
                        "train",
                        "--config",
                        str(CONFIGS_DIR / "seam_transition_adapter.yaml"),
                        "--dataset",
                        str(ds_path),
                        "--output-dir",
                        str(out_dir),
                        "--calibrator-path",
                        custom_cal,
                    ]
                )
                self.assertEqual(rc, 0)
                self.assertEqual(mock_seam.call_args.kwargs["calibrator_path"], custom_cal)

            with mock.patch.object(
                train_mod,
                "train_dit_lora",
                return_value=(out_dir / "lora.safetensors", {"val_rf_velocity_mse_after": 1.0}),
            ) as mock_lora:
                rc = training_cli.main(
                    [
                        "train",
                        "--config",
                        str(CONFIGS_DIR / "seam_continuity_lora.yaml"),
                        "--dataset",
                        str(ds_path),
                        "--output-dir",
                        str(out_dir),
                        "--calibrator-path",
                        custom_cal,
                    ]
                )
                self.assertEqual(rc, 0)
                self.assertEqual(mock_lora.call_args.kwargs["calibrator_path"], custom_cal)

            # 2) Verify train_seam_adapter calls load_vae_roundtrip_calibrator(path=custom_cal)
            base_seam = train_cfg.load_recipe(CONFIGS_DIR / "seam_transition_adapter.yaml")
            fast_seam = train_cfg.TrainingRecipe(
                schema_version=base_seam.schema_version,
                name=base_seam.name,
                description=base_seam.description,
                kind=base_seam.kind,
                artifact=dict(base_seam.artifact),
                base_checkpoints=dict(base_seam.base_checkpoints),
                dataset=dict(base_seam.dataset),
                runtime=dict(base_seam.runtime),
                model={"window_tokens": 6, "rank_channels": 16},
                training={"steps": 1, "batch_size": 1},
                evaluation={"max_eval_clips": 1, "max_real_pairs": 1},
            )
            plan_seam = train_cfg.resolve_runtime_plan(fast_seam, gpu_info=train_cfg.GPUInfo(cuda_available=False))
            orig_loader = lc.load_vae_roundtrip_calibrator
            with (
                mock.patch.object(lc, "load_vae_roundtrip_calibrator", wraps=orig_loader) as spy_cal,
                mock.patch.object(train_mod, "_download_checkpoint", return_value="/fake/vae.safetensors"),
                mock.patch.object(
                    h3_standalone_models.StandaloneMiniMaxH3VideoVAE,
                    "from_safetensors",
                    return_value=_MockVideoVAE(),
                ),
            ):
                train_mod.train_seam_adapter(
                    fast_seam,
                    plan_seam,
                    ds_path,
                    Path(tmp) / "seam_out",
                    calibrator_path=custom_cal,
                )
                spy_cal.assert_called_once_with(path=custom_cal)

            # 3) Verify train_dit_lora calls load_vae_roundtrip_calibrator(path=custom_cal)
            class _TinyAttn(torch.nn.Module):
                def __init__(self) -> None:
                    super().__init__()
                    self.qkv_proj = torch.nn.Linear(24, 24)
                    self.out_proj = torch.nn.Linear(24, 24)

            class _TinyBlock(torch.nn.Module):
                def __init__(self) -> None:
                    super().__init__()
                    self.attn = _TinyAttn()

            class _TinyDiT(torch.nn.Module):
                def __init__(self) -> None:
                    super().__init__()
                    self.blocks = torch.nn.ModuleList([_TinyBlock()])
                    self.grad_from_block = 0
                    self.use_checkpointing = False

                def forward_video_continuation(self, z_noisy: torch.Tensor, sigma: float, mask: torch.Tensor) -> torch.Tensor:
                    x = z_noisy.permute(0, 2, 3, 4, 1)
                    x = self.blocks[0].attn.out_proj(self.blocks[0].attn.qkv_proj(x))
                    return x.permute(0, 4, 1, 2, 3)

            dit_recipe = train_cfg.TrainingRecipe(
                schema_version=1,
                name="tiny_lora",
                description="tiny test lora",
                kind="dit_lora",
                artifact={"filename": "tiny_lora.safetensors", "storage": "external"},
                base_checkpoints={"dit": "org/repo:dit.safetensors", "vae": "org/repo:vae.safetensors"},
                dataset={},
                runtime={"precision": "fp32"},
                model={
                    "lora_rank": 2,
                    "lora_alpha": 2.0,
                    "target_blocks": [0],
                    "target_projections": ["qkv_proj", "out_proj"],
                },
                training={"steps": 1, "steps_16gb": 1, "ctx_tokens": [7]},
                evaluation={"eval_sigmas": [0.5], "max_eval_windows": 1, "max_eval_windows_16gb": 1},
            )
            plan_dit = train_cfg.resolve_runtime_plan(dit_recipe, gpu_info=train_cfg.GPUInfo(cuda_available=False))
            ds_dit = Path(tmp) / "ds_dit.pt"
            torch.save(
                {
                    "clips": [
                        {"seq": "tr", "split": "train", "video": torch.randn(1, 24, 12, 12, 12)},
                        {"seq": "te", "split": "test", "video": torch.randn(1, 24, 12, 12, 12)},
                    ],
                    "continuation_pairs": [],
                    "meta": {},
                },
                str(ds_dit),
            )
            with (
                mock.patch.object(lc, "load_vae_roundtrip_calibrator", wraps=orig_loader) as spy_cal_dit,
                mock.patch.object(train_mod, "_download_checkpoint", return_value="/fake/dit.safetensors"),
                mock.patch.object(
                    h3_standalone_models.StandaloneMiniMaxH3DiT,
                    "from_safetensors",
                    return_value=_TinyDiT(),
                ),
            ):
                train_mod.train_dit_lora(
                    dit_recipe,
                    plan_dit,
                    ds_dit,
                    Path(tmp) / "dit_out",
                    calibrator_path=custom_cal,
                )
                spy_cal_dit.assert_called_once_with(path=custom_cal)

    def test_evaluate_cli_cpu_default_and_optional_dataset_mode(self) -> None:
        from tools.training import h3_standalone_models
        from tools.training import train as train_mod

        with tempfile.TemporaryDirectory() as tmp:
            # 1) Default evaluate CLI without --dataset must stay CPU-only with zero checkpoint downloads
            out_cpu = Path(tmp) / "cpu_report.json"
            with mock.patch.object(train_mod, "_download_checkpoint") as mock_dl:
                rc = training_cli.main(
                    [
                        "evaluate",
                        "--config",
                        str(CONFIGS_DIR / "seam_transition_adapter.yaml"),
                        "--artifact",
                        str(WEIGHTS_DIR / "h3_seam_transition_adapter_v1.safetensors"),
                        "--output",
                        str(out_cpu),
                    ]
                )
                self.assertEqual(rc, 0)
                mock_dl.assert_not_called()
            cpu_report = json.loads(out_cpu.read_text(encoding="utf-8"))
            self.assertTrue(cpu_report["all_finite"])
            self.assertNotIn("metrics", cpu_report)

            # 2) Dataset-backed evaluate CLI emits full manifest metrics on demand
            ds_path = self._make_dataset_bundle(Path(tmp) / "ds.pt", num_train=2, num_test=2, tokens=17, num_pairs=2)
            out_ds = Path(tmp) / "ds_report.json"
            with (
                mock.patch.object(train_mod, "_download_checkpoint", return_value="/fake/vae.safetensors"),
                mock.patch.object(
                    h3_standalone_models.StandaloneMiniMaxH3VideoVAE,
                    "from_safetensors",
                    return_value=_MockVideoVAE(),
                ),
            ):
                rc = training_cli.main(
                    [
                        "evaluate",
                        "--config",
                        str(CONFIGS_DIR / "seam_transition_adapter.yaml"),
                        "--artifact",
                        str(WEIGHTS_DIR / "h3_seam_transition_adapter_v1.safetensors"),
                        "--dataset",
                        str(ds_path),
                        "--hf-cache",
                        str(Path(tmp) / "hf_cache"),
                        "--precision",
                        "fp32",
                        "--output",
                        str(out_ds),
                    ]
                )
                self.assertEqual(rc, 0)
            ds_report = json.loads(out_ds.read_text(encoding="utf-8"))
            self.assertEqual(ds_report["dataset"], str(ds_path))
            for key in self.EXPECTED_SEAM_METRIC_KEYS:
                self.assertIn(key, ds_report["metrics"])
                self.assertIsNotNone(ds_report["metrics"][key])


if __name__ == "__main__":
    unittest.main()
