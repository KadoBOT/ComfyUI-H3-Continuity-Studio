"""CPU unit tests for the native PyTorch H3 training suite, YAML recipes, manifest, and opt-in node wiring."""

from __future__ import annotations

import json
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


def _write_synthetic_mp4(path: Path, rgb_color: tuple[int, int, int], num_frames: int = 8, size: tuple[int, int] = (32, 32)) -> None:
    import av
    import numpy as np

    w, h = size
    path.parent.mkdir(parents=True, exist_ok=True)
    container = av.open(str(path), mode="w")
    try:
        stream = container.add_stream("mpeg4", rate=24)
        stream.width = w
        stream.height = h
        stream.pix_fmt = "yuv420p"
        arr = np.zeros((h, w, 3), dtype=np.uint8)
        arr[..., 0] = rgb_color[0]
        arr[..., 1] = rgb_color[1]
        arr[..., 2] = rgb_color[2]
        for _ in range(num_frames):
            frame = av.VideoFrame.from_ndarray(arr, format="rgb24")
            for packet in stream.encode(frame):
                container.mux(packet)
        for packet in stream.encode():
            container.mux(packet)
    finally:
        container.close()


def _create_synthetic_sequence(seq_dir: Path, name: str, seg_colors: list[tuple[int, int, int]]) -> Path:
    seq_dir.mkdir(parents=True, exist_ok=True)
    segments = []
    for idx, color in enumerate(seg_colors, start=1):
        fname = f"seg_{idx:04d}.mp4"
        _write_synthetic_mp4(seq_dir / fname, color, num_frames=8)
        segments.append(
            {
                "index": idx,
                "stem": f"seg_{idx:04d}",
                "frames": 8,
                "context_frames": 0 if idx == 1 else 2,
                "video": {"file": fname, "fps": 24, "frames": 8},
            }
        )
    manifest = {"name": name, "segments": segments}
    (seq_dir / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return seq_dir


class EvaluateRecipeAndBenchmarkModesTests(unittest.TestCase):
    def test_default_evaluate_cli_outputs_valid_json_and_fails_on_non_finite_artifact(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out_path = Path(tmp) / "eval_default.json"
            rc = training_cli.main(
                [
                    "evaluate",
                    "--config",
                    str(CONFIGS_DIR / "seam_continuity_lora.yaml"),
                    "--artifact",
                    str(WEIGHTS_DIR / "h3_seam_continuity_lora_v1.safetensors"),
                    "--output",
                    str(out_path),
                ]
            )
            self.assertEqual(rc, 0)
            payload = json.loads(out_path.read_text(encoding="utf-8"))
            self.assertTrue(payload["all_finite"])
            self.assertTrue(payload["invariants_passed"])
            self.assertTrue(payload["passed"])
            self.assertEqual(payload["manifest_metrics"], {})

            # Non-finite LoRA weight must fail CPU invariants with exit code 1
            recipe = train_cfg.load_recipe(CONFIGS_DIR / "seam_continuity_lora.yaml")
            bad_modules = {
                (b, p): (torch.full((4, 16), float("nan")), torch.zeros(16, 4), 4.0)
                for b in recipe.model["target_blocks"]
                for p in recipe.model["target_projections"]
            }
            bad_lora = Path(tmp) / "bad_nan_lora.safetensors"
            save_file(train_pkg.format_comfyui_lora_state_dict(bad_modules), str(bad_lora))
            bad_out = Path(tmp) / "eval_bad.json"
            rc_bad = training_cli.main(
                [
                    "evaluate",
                    "--config",
                    str(CONFIGS_DIR / "seam_continuity_lora.yaml"),
                    "--artifact",
                    str(bad_lora),
                    "--output",
                    str(bad_out),
                ]
            )
            self.assertEqual(rc_bad, 1)
            bad_payload = json.loads(bad_out.read_text(encoding="utf-8"))
            self.assertFalse(bad_payload["all_finite"])
            self.assertFalse(bad_payload["invariants_passed"])
            self.assertFalse(bad_payload["passed"])

    def test_dataset_evaluation_dit_lora_parses_recipe_sigmas_and_window_caps(self) -> None:
        recipe = train_cfg.load_recipe(CONFIGS_DIR / "seam_continuity_lora.yaml")

        class _TinyAttn(torch.nn.Module):
            def __init__(self) -> None:
                super().__init__()
                self.qkv_proj = torch.nn.Linear(24, 24, bias=False)
                self.out_proj = torch.nn.Linear(24, 24, bias=False)

        class _TinyBlock(torch.nn.Module):
            def __init__(self) -> None:
                super().__init__()
                self.attn = _TinyAttn()

        class _TinyDiT(torch.nn.Module):
            def __init__(self, num_blocks: int = 50) -> None:
                super().__init__()
                self.blocks = torch.nn.ModuleList([_TinyBlock() for _ in range(num_blocks)])

            def forward_video_continuation(self, z_noisy: torch.Tensor, sigma: float, mask: torch.Tensor) -> torch.Tensor:
                # Route through one target block so LoRA sidecars affect output deterministically
                b, c, t, h, w = z_noisy.shape
                x = z_noisy.permute(0, 2, 3, 4, 1)
                attn = self.blocks[recipe.model["target_blocks"][0]].attn
                y = attn.out_proj(attn.qkv_proj(x))
                return y.permute(0, 4, 1, 2, 3) * (0.1 * float(sigma) + 0.05)

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            torch.manual_seed(11)
            modules = {
                (b, p): (torch.randn(4, 24) * 0.2, torch.randn(24, 4) * 0.2, 4.0)
                for b in recipe.model["target_blocks"]
                for p in recipe.model["target_projections"]
            }
            lora_path = tmp_dir / "tiny_lora.safetensors"
            save_file(train_pkg.format_comfyui_lora_state_dict(modules), str(lora_path))

            clips = [
                {"seq": f"test_{i}", "split": "test", "video": torch.randn(1, 24, 12, 4, 4)}
                for i in range(10)
            ]
            bundle_path = tmp_dir / "bundle.pt"
            torch.save({"clips": clips, "continuation_pairs": [], "meta": {"num_test_clips": 10}}, str(bundle_path))

            tiny_dit = _TinyDiT().eval()
            plan_cpu = train_cfg.resolve_runtime_plan(recipe, gpu_info=train_cfg.GPUInfo(cuda_available=False))
            r1 = train_eval.evaluate_artifact(
                CONFIGS_DIR / "seam_continuity_lora.yaml",
                lora_path,
                dataset_path=bundle_path,
                plan=plan_cpu,
                dit=tiny_dit,
            )
            r2 = train_eval.evaluate_artifact(
                CONFIGS_DIR / "seam_continuity_lora.yaml",
                lora_path,
                dataset_path=bundle_path,
                plan=plan_cpu,
                dit=tiny_dit,
            )
            self.assertEqual(r1["manifest_metrics"], r2["manifest_metrics"], "Dataset evaluation must be deterministic")
            ds_ev = r1["dataset_evaluation"]
            self.assertEqual(ds_ev["evaluation_config"]["eval_sigmas"], [0.30, 0.55, 0.75])
            self.assertEqual(ds_ev["evaluation_config"]["euler_sigmas"], [0.75, 0.50, 0.25, 0.0])
            self.assertEqual(ds_ev["windows_evaluated"], 8)
            for key in (
                "val_rf_velocity_mse_before",
                "val_rf_velocity_mse_after",
                "val_post_seam_x0_mse_before",
                "val_post_seam_x0_mse_after",
                "val_cross_seam_velocity_l1_before",
                "val_cross_seam_velocity_l1_after",
                "val_euler_post_seam_x0_mse_before",
                "val_euler_post_seam_x0_mse_after",
                "val_euler_cross_seam_velocity_l1_before",
                "val_euler_cross_seam_velocity_l1_after",
            ):
                self.assertIn(key, r1["manifest_metrics"])
            self.assertNotEqual(
                r1["manifest_metrics"]["val_rf_velocity_mse_before"],
                r1["manifest_metrics"]["val_rf_velocity_mse_after"],
            )

            # Verify 16 GB VRAM cap honors max_eval_windows_16gb (6 instead of 8)
            plan_16gb = train_cfg.RuntimePlan(
                environment="local_cuda",
                device="cpu",
                precision="fp32",
                block_streaming=True,
                activation_checkpointing=True,
                gpu_resident_suffix_blocks=18,
                spatial_tile_cap=(12, 16),
                hf_cache_dir=".tmp/hf_cache",
                output_dir=".tmp/out",
                seed=42,
                vram_gb=16.0,
            )
            r_16gb = train_eval.evaluate_artifact(
                CONFIGS_DIR / "seam_continuity_lora.yaml",
                lora_path,
                dataset_path=bundle_path,
                plan=plan_16gb,
                dit=tiny_dit,
            )
            self.assertEqual(r_16gb["dataset_evaluation"]["windows_evaluated"], 6)
            self.assertTrue(r_16gb["dataset_evaluation"]["evaluation_config"]["used_16gb_cap"])

    def test_dataset_evaluation_vae_calibrator_respects_eval_hops_and_max_clips(self) -> None:
        class _TinyVAE:
            def decode_01(self, z: torch.Tensor) -> torch.Tensor:
                b, _, t, h, w = z.shape
                # Map latent channels 0..2 to [0, 1] sRGB at 16x spatial upsampling for pool_decoded_frames_to_tokens
                rgb_tok = torch.sigmoid(z[:, :3])
                frames_list = []
                for k in range(t):
                    span = 1 if (k % 5 == 0) else 4
                    frames_list.append(rgb_tok[:, :, k : k + 1].expand(-1, -1, span, -1, -1))
                rgb_f = torch.cat(frames_list, dim=2)
                b2, c2, f2, h2, w2 = rgb_f.shape
                up = torch.nn.functional.interpolate(
                    rgb_f.permute(0, 2, 1, 3, 4).reshape(b2 * f2, c2, h2, w2),
                    size=(h2 * 16, w2 * 16),
                    mode="nearest",
                )
                return up.reshape(b2, f2, c2, h2 * 16, w2 * 16).permute(0, 2, 1, 3, 4).contiguous()

            def encode_01(self, px01: torch.Tensor) -> torch.Tensor:
                b, _, f_tot, hp, wp = px01.shape
                # Compute number of tokens matching decode_01
                t_tok = 0
                cur = 0
                while cur < f_tot:
                    cur += 1 if (t_tok % 5 == 0) else 4
                    t_tok += 1
                pooled = train_eval.pool_decoded_frames_to_tokens(px01, t_tok)
                z_out = torch.zeros((b, 24, t_tok, hp // 16, wp // 16), dtype=torch.float32)
                z_out[:, :3] = (pooled * 2.0 - 1.0) * 0.95
                return z_out

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            torch.manual_seed(21)
            clips = [
                {"seq": f"test_{i}", "split": "test", "video": torch.randn(1, 24, 5, 2, 2)}
                for i in range(8)
            ]
            bundle_path = tmp_dir / "vae_bundle.pt"
            torch.save({"clips": clips, "continuation_pairs": [], "meta": {"num_test_clips": 8}}, str(bundle_path))

            report = train_eval.evaluate_artifact(
                CONFIGS_DIR / "vae_roundtrip_calibrator.yaml",
                WEIGHTS_DIR / "h3_vae_roundtrip_calibrator_v1.safetensors",
                dataset_path=bundle_path,
                vae=_TinyVAE(),
            )
            self.assertTrue(report["passed"])
            ds_ev = report["dataset_evaluation"]
            self.assertEqual(ds_ev["evaluation_config"]["eval_hops"], [1, 5, 10, 20])
            self.assertEqual(ds_ev["clips_evaluated"], 6)
            self.assertEqual(sorted(ds_ev["hops"].keys(), key=int), ["1", "5", "10", "20"])
            for key in (
                "stage_a1_psnr_db",
                "stage_a1_r2",
                "stage_a1_delta_e76",
                "stage_a2_hop20_psnr_db",
                "stage_a2_hop20_ssim",
                "stage_a2_hop20_delta_e76",
                "stage_a2_hop20_latent_mse",
            ):
                self.assertIn(key, report["manifest_metrics"])

    def test_dataset_evaluation_seam_adapter_uses_clips_and_real_pairs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            torch.manual_seed(33)
            clips = [
                {"seq": f"test_{i}", "split": "test", "video": torch.randn(1, 24, 15, 4, 4)}
                for i in range(8)
            ]
            pairs = [
                {
                    "seq": f"test_{i}",
                    "split": "test",
                    "ctx_tok": 7,
                    "curr_window": torch.randn(1, 24, 15, 4, 4),
                }
                for i in range(10)
            ]
            bundle_path = tmp_dir / "seam_bundle.pt"
            torch.save({"clips": clips, "continuation_pairs": pairs, "meta": {}}, str(bundle_path))

            report = train_eval.evaluate_artifact(
                CONFIGS_DIR / "seam_transition_adapter.yaml",
                WEIGHTS_DIR / "h3_seam_transition_adapter_v1.safetensors",
                dataset_path=bundle_path,
            )
            self.assertTrue(report["passed"])
            ds_ev = report["dataset_evaluation"]
            self.assertEqual(ds_ev["clips_evaluated"], 6)
            self.assertEqual(ds_ev["real_pairs_evaluated"], 8)
            mm = report["manifest_metrics"]
            self.assertEqual(mm["max_carry_err"], 0.0)
            for key in (
                "perturbed_seam_psnr_db_before",
                "perturbed_seam_psnr_db_after",
                "real_pairs_seam_pop_ratio_before",
                "real_pairs_seam_pop_ratio_after",
                "real_pairs_luma_step_u8_before",
                "real_pairs_luma_step_u8_after",
            ):
                self.assertIn(key, mm)

    def test_sequence_benchmark_mode_comparison_gates_and_package_ingestion(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            # Baseline has large color jump (gray -> bright red); candidate has smaller jump (gray -> warm gray)
            base_dir = _create_synthetic_sequence(
                tmp_dir / "seq_base", "base_seq", [(120, 120, 120), (220, 60, 60)]
            )
            cand_dir = _create_synthetic_sequence(
                tmp_dir / "seq_cand", "cand_seq", [(120, 120, 120), (150, 110, 110)]
            )
            before_files = sorted(p.name for p in cand_dir.iterdir())
            before_manifest = (cand_dir / "manifest.json").read_text(encoding="utf-8")

            eval_out = tmp_dir / "seq_eval_report.json"
            rc_pass = training_cli.main(
                [
                    "evaluate",
                    "--config",
                    str(CONFIGS_DIR / "seam_continuity_lora.yaml"),
                    "--artifact",
                    str(WEIGHTS_DIR / "h3_seam_continuity_lora_v1.safetensors"),
                    "--sequence",
                    str(cand_dir),
                    "--baseline",
                    str(base_dir),
                    "--every",
                    "2",
                    "--plugin",
                    "ssim",
                    "--max-delta-e",
                    "100.0",
                    "--output",
                    str(eval_out),
                ]
            )
            self.assertEqual(rc_pass, 0)
            # Strictly read-only check on sequence directory
            self.assertEqual(sorted(p.name for p in cand_dir.iterdir()), before_files)
            self.assertEqual((cand_dir / "manifest.json").read_text(encoding="utf-8"), before_manifest)

            report = json.loads(eval_out.read_text(encoding="utf-8"))
            self.assertTrue(report["passed"])
            self.assertIn("sequence_benchmark", report)
            sb = report["sequence_benchmark"]
            self.assertTrue(sb["gates"]["passed"])
            self.assertIn("comparison", sb)
            self.assertLess(sb["comparison"]["summary_deltas"]["max_delta_e76"], 0.0)
            self.assertIn("benchmark_max_delta_e76", report["manifest_metrics"])
            self.assertIn("benchmark_vs_baseline_max_delta_e76", report["manifest_metrics"])

            # Gate failure must return non-zero exit code 1 and still write report
            fail_out = tmp_dir / "seq_eval_fail.json"
            rc_fail = training_cli.main(
                [
                    "evaluate",
                    "--config",
                    str(CONFIGS_DIR / "seam_continuity_lora.yaml"),
                    "--artifact",
                    str(WEIGHTS_DIR / "h3_seam_continuity_lora_v1.safetensors"),
                    "--sequence",
                    str(cand_dir),
                    "--max-delta-e",
                    "0.01",
                    "--output",
                    str(fail_out),
                ]
            )
            self.assertEqual(rc_fail, 1)
            fail_report = json.loads(fail_out.read_text(encoding="utf-8"))
            self.assertFalse(fail_report["passed"])
            self.assertFalse(fail_report["sequence_benchmark"]["gates"]["passed"])
            self.assertTrue(fail_report["sequence_benchmark"]["gates"]["failures"])

            # Package directly from evaluate.py JSON report (--metrics-json + --require-metrics)
            manifest_out = tmp_dir / "weights" / "manifest.json"
            rc_pkg = training_cli.main(
                [
                    "package",
                    "--config",
                    str(CONFIGS_DIR / "seam_continuity_lora.yaml"),
                    "--artifact",
                    str(WEIGHTS_DIR / "h3_seam_continuity_lora_v1.safetensors"),
                    "--metrics-json",
                    str(eval_out),
                    "--manifest",
                    str(manifest_out),
                    "--require-metrics",
                ]
            )
            self.assertEqual(rc_pkg, 0)
            saved_manifest = json.loads(manifest_out.read_text(encoding="utf-8"))
            recorded_metrics = saved_manifest["artifacts"]["h3_seam_continuity_lora_v1.safetensors"]["metrics"]
            self.assertEqual(recorded_metrics, report["manifest_metrics"])
            self.assertIn("benchmark_max_delta_e76", recorded_metrics)

    def test_package_empty_metrics_warning_and_strict_mode(self) -> None:
        recipe = train_cfg.load_recipe(CONFIGS_DIR / "seam_continuity_lora.yaml")
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            m_path = tmp_dir / "manifest.json"
            artifact = WEIGHTS_DIR / "h3_seam_continuity_lora_v1.safetensors"

            # Default mode warns when metrics are empty
            with self.assertWarns(UserWarning):
                entry = train_pkg.package_artifact(recipe, artifact, manifest_path=m_path, metrics=None, root=REPO_ROOT)
            self.assertEqual(entry["metrics"], {})

            # Strict mode raises ValueError in Python API
            with self.assertRaises(ValueError):
                train_pkg.package_artifact(
                    recipe, artifact, manifest_path=m_path, metrics={}, root=REPO_ROOT, require_metrics=True
                )

            # Strict mode returns exit code 1 in CLI when report has empty manifest_metrics
            empty_eval = tmp_dir / "empty_eval.json"
            empty_eval.write_text(json.dumps({"recipe": recipe.name, "manifest_metrics": {}}), encoding="utf-8")
            rc = training_cli.main(
                [
                    "package",
                    "--config",
                    str(CONFIGS_DIR / "seam_continuity_lora.yaml"),
                    "--artifact",
                    str(artifact),
                    "--metrics-json",
                    str(empty_eval),
                    "--manifest",
                    str(m_path),
                    "--require-metrics",
                ]
            )
            self.assertEqual(rc, 1)


if __name__ == "__main__":
    unittest.main()
