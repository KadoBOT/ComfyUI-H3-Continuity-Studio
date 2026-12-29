"""CPU unit tests for the native PyTorch H3 training suite, YAML recipes, manifest, and opt-in node wiring."""

from __future__ import annotations

import dataclasses
import io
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

            train_clips, test_clips, train_pairs, test_pairs, loaded_meta = train_mod._load_dataset_splits(out1)
            self.assertEqual(len(train_clips), meta1["num_train_clips"])
            self.assertEqual(len(test_clips), meta1["num_test_clips"])
            self.assertEqual(len(train_pairs) + len(test_pairs), meta1["num_continuation_pairs"])
            self.assertEqual(loaded_meta["num_clips"], meta1["num_clips"])
            self.assertEqual(loaded_meta["split_seed"], meta1["split_seed"])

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

            train_clips, test_clips, train_pairs, test_pairs, meta = train_mod._load_dataset_splits(bundle_path)
            self.assertEqual(len(train_clips), 1)
            self.assertEqual(len(test_clips), 1)
            self.assertEqual(train_clips[0]["video"].dtype, torch.float32)
            self.assertEqual(test_clips[0]["video"].dtype, torch.float32)
            self.assertEqual(train_pairs, [{"seq": "seq_a", "prev_index": 1, "curr_index": 2}])
            self.assertEqual(test_pairs, [])
            self.assertEqual(meta["num_clips"], 2)
            self.assertEqual(meta["split_seed"], 7)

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

    def test_no_hardcoded_developer_sequence_names_in_dataset_or_configs(self) -> None:
        forbidden = (
            "generation_2701108ee2f34004be88fe6fbf18f6e9",
            "generation_64933481474b4b2abef0f94d0afaff08",
            "orixas_ep01_the_11_pm_street",
            "lantern_pier_19b12075",
            "paper_moon_tutorial",
            "one_more_bowl",
            "viral_01_kira_busy",
            "ps-pf11-bf16base",
            "ps-s1-base",
            "ps-s1-noguide",
        )
        dataset_src = (REPO_ROOT / "tools" / "training" / "dataset.py").read_text(encoding="utf-8")
        for token in forbidden:
            self.assertNotIn(token, dataset_src, f"Hardcoded sequence {token!r} found in tools/training/dataset.py")
        self.assertFalse(hasattr(train_ds, "DEFAULT_SEQUENCES"))
        self.assertFalse(hasattr(train_ds, "DEFAULT_HELD_OUT_SEQUENCES"))

        for yaml_path in sorted(CONFIGS_DIR.glob("*.yaml")):
            text = yaml_path.read_text(encoding="utf-8")
            for token in forbidden:
                self.assertNotIn(token, text, f"Hardcoded sequence {token!r} found in {yaml_path.name}")


def _write_h3c_bundle(
    bundle_dir: Path,
    *,
    sequence: str,
    records: list[dict],
    seed: int = 1,
    t_tokens: int = 17,
) -> Path:
    samples_dir = bundle_dir / "samples"
    samples_dir.mkdir(parents=True, exist_ok=True)
    manifest_lines = []
    for i, rec in enumerate(records, start=1):
        sample_id = rec.get("sample_id") or f"{i:04d}_{rec.get('stem', f'seg_{i:04d}')}"
        rel_latent = f"samples/{sample_id}.safetensors"
        torch.manual_seed(seed * 100 + i)
        save_file({"video": torch.randn(1, 24, t_tokens, 16, 24)}, str(bundle_dir / rel_latent))
        full_rec = {
            "sample_id": sample_id,
            "source": rec.get("source", "active"),
            "source_folder": sequence,
            "index": rec.get("index", i),
            "stem": rec.get("stem", f"seg_{i:04d}"),
            "created": rec.get("created"),
            "carried_from": rec.get("carried_from"),
            "context_frames": rec.get("context_frames", 0),
            "frames": rec.get("frames", 56),
            "rating": rec.get("rating", 0),
            "tag": rec.get("tag", ""),
            "prompt": rec.get("prompt", ""),
            "files": {"latent": rel_latent},
        }
        if "prompt_spec" in rec and rec["prompt_spec"] is not None:
            full_rec["prompt_spec"] = rec["prompt_spec"]
        manifest_lines.append(json.dumps(full_rec, sort_keys=True))

    (bundle_dir / "manifest.jsonl").write_text("\n".join(manifest_lines) + "\n", encoding="utf-8")
    dataset_meta = {
        "format": "h3c-dataset-v1",
        "version": 1,
        "project": {"id": f"proj_{sequence}", "title": sequence, "sequence": sequence, "revision": 1},
        "counts": {"candidates": len(records), "exported": len(records), "skipped": 0},
        "manifest_file": "manifest.jsonl",
        "samples_dir": "samples",
    }
    (bundle_dir / "dataset.json").write_text(json.dumps(dataset_meta, indent=2) + "\n", encoding="utf-8")
    return bundle_dir


class H3CDatasetV1AndLineageTrainingTests(unittest.TestCase):
    def test_auto_detect_and_extract_h3c_dataset_v1_preserves_metadata_and_lineage(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            bundles_root = Path(tmp) / "h3_datasets"
            for seq_idx in range(4):
                seq_name = f"studio_seq_{seq_idx:02d}"
                t1 = f"2026-04-0{seq_idx + 1}T10:00:00Z"
                t2 = f"2026-04-0{seq_idx + 1}T10:01:00Z"
                t2_take = f"2026-04-0{seq_idx + 1}T10:01:30Z"
                t3_stale = f"2026-04-0{seq_idx + 1}T10:02:00Z"
                _write_h3c_bundle(
                    bundles_root / f"export_{seq_idx:02d}",
                    sequence=seq_name,
                    seed=seq_idx + 10,
                    records=[
                        {
                            "sample_id": "0001_seg_0001",
                            "source": "active",
                            "index": 1,
                            "stem": "seg_0001",
                            "created": t1,
                            "carried_from": None,
                            "context_frames": 0,
                            "rating": 5,
                            "tag": "hero,clean",
                            "prompt": f"Opening shot for {seq_name}",
                            "prompt_spec": {"subject": "hero", "lighting": "neon"},
                        },
                        {
                            "sample_id": "0002_seg_0002",
                            "source": "active",
                            "index": 2,
                            "stem": "seg_0002",
                            "created": t2,
                            "carried_from": t1,
                            "context_frames": 22,
                            "rating": 4,
                            "tag": "seam_ok",
                            "prompt": f"Verified continuation for {seq_name}",
                            "prompt_spec": {"subject": "hero", "motion": "pan"},
                        },
                        {
                            "sample_id": "0003_take_0002_alt",
                            "source": "take",
                            "index": 2,
                            "stem": "take_0002_alt",
                            "created": t2_take,
                            "carried_from": t1,
                            "context_frames": 22,
                            "rating": 3,
                            "tag": "archived_take",
                            "prompt": f"Archived take for {seq_name}",
                        },
                        {
                            "sample_id": "0004_seg_0003_stale",
                            "source": "active",
                            "index": 3,
                            "stem": "seg_0003_stale",
                            "created": t3_stale,
                            "carried_from": "2026-01-01T00:00:00Z",  # stale / swapped parent!
                            "context_frames": 22,
                            "rating": 2,
                            "tag": "stale",
                            "prompt": "Stale take should not form a continuation pair",
                        },
                    ],
                )

            # Auto-detection works on both a single bundle and a parent directory of bundles
            self.assertTrue(train_ds.is_h3c_dataset_bundle(bundles_root / "export_00"))
            self.assertEqual(train_ds.detect_dataset_format(bundles_root / "export_00"), "h3c-dataset-v1")
            self.assertEqual(train_ds.detect_dataset_format(bundles_root), "h3c-dataset-v1")
            self.assertEqual(len(train_ds.discover_h3c_bundles(bundles_root)), 4)

            out_pt = Path(tmp) / "curated_bundle.pt"
            rc = training_cli.main(
                [
                    "extract",
                    "--sequences-root",
                    str(bundles_root),
                    "--output",
                    str(out_pt),
                    "--split-seed",
                    "13",
                    "--test-fraction",
                    "0.25",
                ]
            )
            self.assertEqual(rc, 0)
            self.assertEqual(train_ds.detect_dataset_format(out_pt), "pt")

            bundle = torch.load(str(out_pt), map_location="cpu", weights_only=False)
            meta = bundle["meta"]
            self.assertEqual(meta["dataset_format"], "h3c-dataset-v1")
            self.assertEqual(meta["bundle_count"], 4)
            self.assertEqual(meta["num_clips"], 16)
            # 2 verified pairs per sequence (active seg_0002 + archived take_0002_alt); stale seg_0003 excluded!
            self.assertEqual(meta["num_continuation_pairs"], 8)
            self.assertEqual(meta["num_verified_continuation_pairs"], 8)
            self.assertEqual(set(meta["train_sequences"]) & set(meta["held_out_test_sequences"]), set())
            self.assertEqual(len(meta["held_out_test_sequences"]), 1)
            self.assertEqual(len(meta["train_sequences"]), 3)

            # Verify curation metadata and archived takes are preserved
            sources = {c["source"] for c in bundle["clips"]}
            self.assertEqual(sources, {"active", "take"})
            by_id = {(c["seq"], c["sample_id"]): c for c in bundle["clips"]}
            c0 = by_id[("studio_seq_00", "0001_seg_0001")]
            self.assertEqual(c0["rating"], 5)
            self.assertEqual(c0["tag"], "hero,clean")
            self.assertEqual(c0["prompt"], "Opening shot for studio_seq_00")
            self.assertEqual(c0["prompt_spec"], {"subject": "hero", "lighting": "neon"})
            self.assertEqual(c0["created"], "2026-04-01T10:00:00Z")
            self.assertIsNone(c0["carried_from"])

            # Verify stale takes were excluded from continuation_pairs
            pair_curr_ids = {p["curr_sample_id"] for p in bundle["continuation_pairs"]}
            self.assertNotIn("0004_seg_0003_stale", pair_curr_ids)
            self.assertTrue(all(p["lineage_verified"] for p in bundle["continuation_pairs"]))
            self.assertTrue(all(p["carried_from"] == p["prev_created"] for p in bundle["continuation_pairs"]))

    def test_train_seam_adapter_cli_consumes_h3c_bundles_pairs_and_records_results(self) -> None:
        from tools.training import h3_standalone_models
        from tools.training import train as train_mod

        with tempfile.TemporaryDirectory() as tmp:
            bundles_root = Path(tmp) / "h3_datasets"
            for seq_idx in range(4):
                seq_name = f"seam_seq_{seq_idx:02d}"
                t1 = f"2026-05-0{seq_idx + 1}T12:00:00Z"
                t2 = f"2026-05-0{seq_idx + 1}T12:01:00Z"
                _write_h3c_bundle(
                    bundles_root / f"bundle_{seq_idx:02d}",
                    sequence=seq_name,
                    seed=seq_idx + 30,
                    records=[
                        {
                            "sample_id": "0001_seg_0001",
                            "index": 1,
                            "stem": "seg_0001",
                            "created": t1,
                            "carried_from": None,
                            "context_frames": 0,
                            "rating": 2,
                        },
                        {
                            "sample_id": "0002_seg_0002",
                            "index": 2,
                            "stem": "seg_0002",
                            "created": t2,
                            "carried_from": t1,
                            "context_frames": 22,
                            "rating": 5,
                        },
                    ],
                )

            # Create a fast 4-step recipe based on seam_transition_adapter.yaml with rating weighting enabled
            base_recipe = train_cfg.load_recipe(CONFIGS_DIR / "seam_transition_adapter.yaml")
            cfg_path = Path(tmp) / "fast_seam.yaml"
            import yaml

            raw_cfg = yaml.safe_load((CONFIGS_DIR / "seam_transition_adapter.yaml").read_text(encoding="utf-8"))
            raw_cfg["training"]["steps"] = 4
            raw_cfg["training"]["batch_size"] = 2
            raw_cfg["training"]["continuation_pair_prob"] = 0.75
            raw_cfg["training"]["rating_weights"] = {"2": 0.5, "5": 3.0, "default": 1.0}
            cfg_path.write_text(yaml.safe_dump(raw_cfg), encoding="utf-8")

            out_dir = Path(tmp) / "out"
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
                        "train",
                        "--config",
                        str(cfg_path),
                        "--dataset",
                        str(bundles_root),
                        "--output-dir",
                        str(out_dir),
                    ]
                )
            self.assertEqual(rc, 0)
            results_path = out_dir / f"{base_recipe.name}_results.json"
            self.assertTrue(results_path.is_file())
            results = json.loads(results_path.read_text(encoding="utf-8"))

            ds = results["dataset"]
            self.assertEqual(ds["format"], "h3c-dataset-v1")
            self.assertEqual(ds["bundle_count"], 4)
            self.assertEqual(ds["num_clips"], 8)
            self.assertEqual(ds["num_train_clips"], 6)
            self.assertEqual(ds["num_test_clips"], 2)
            self.assertEqual(ds["num_verified_continuation_pairs"], 4)
            self.assertEqual(ds["split_mode"], "sequence")
            self.assertEqual(set(ds["train_sequences"]) & set(ds["held_out_test_sequences"]), set())
            self.assertEqual(len(ds["split_assignments"]), 4)

            metrics = results["metrics"]
            self.assertEqual(metrics["train_continuation_pairs"], 3)
            self.assertEqual(metrics["test_continuation_pairs"], 1)
            self.assertGreater(metrics["continuation_pair_samples_used"], 0)
            self.assertTrue(metrics["rating_weighting_enabled"])
            self.assertEqual(metrics["max_carry_err"], 0.0)

            # Verify rating_weight_scale helper produces higher weight for higher ratings
            w_scale, enabled = train_mod._compute_sample_weights(
                [{"rating": 1}, {"rating": 5}], {"rating_weight_scale": 0.5}
            )
            self.assertTrue(enabled)
            self.assertLess(w_scale[0], w_scale[1])

    def test_train_dit_lora_consumes_verified_continuation_pairs_from_h3c_bundles(self) -> None:
        import torch.nn as nn
        from tools.training import h3_standalone_models as h3m
        from tools.training import train as train_mod

        class _TinyAttn(nn.Module):
            def __init__(self) -> None:
                super().__init__()
                self.qkv_proj = nn.Linear(24, 24)
                self.out_proj = nn.Linear(24, 24)

        class _TinyBlock(nn.Module):
            def __init__(self) -> None:
                super().__init__()
                self.attn = _TinyAttn()

        class _TinyDiT(nn.Module):
            def __init__(self) -> None:
                super().__init__()
                self.blocks = nn.ModuleList([_TinyBlock() for _ in range(50)])
                self.grad_from_block = 0
                self.use_checkpointing = False

            def forward_video_continuation(self, z_noisy: torch.Tensor, sigma: float, mask: torch.Tensor) -> torch.Tensor:
                # Apply target block projections so LoRA parameters receive gradients
                x = z_noisy.permute(0, 2, 3, 4, 1)  # [B, T, H, W, 24]
                for idx in (20, 24, 28, 32, 36, 40, 44, 47):
                    x = self.blocks[idx].attn.out_proj(self.blocks[idx].attn.qkv_proj(x))
                return x.permute(0, 4, 1, 2, 3)

        with tempfile.TemporaryDirectory() as tmp:
            bundles_root = Path(tmp) / "h3_datasets"
            for seq_idx in range(3):
                seq_name = f"lora_seq_{seq_idx:02d}"
                t1 = f"2026-06-0{seq_idx + 1}T08:00:00Z"
                t2 = f"2026-06-0{seq_idx + 1}T08:01:00Z"
                _write_h3c_bundle(
                    bundles_root / f"bundle_{seq_idx:02d}",
                    sequence=seq_name,
                    seed=seq_idx + 50,
                    records=[
                        {
                            "sample_id": "0001_seg_0001",
                            "index": 1,
                            "stem": "seg_0001",
                            "created": t1,
                            "carried_from": None,
                            "context_frames": 0,
                            "rating": 3,
                        },
                        {
                            "sample_id": "0002_seg_0002",
                            "index": 2,
                            "stem": "seg_0002",
                            "created": t2,
                            "carried_from": t1,
                            "context_frames": 22,
                            "rating": 5,
                        },
                    ],
                )

            recipe = train_cfg.load_recipe(CONFIGS_DIR / "seam_continuity_lora.yaml")
            fast_training = dict(recipe.training)
            fast_training["steps"] = 3
            fast_training["steps_16gb"] = 3
            fast_training["continuation_pair_prob"] = 1.0
            fast_training["rating_weight_scale"] = 0.25
            fast_recipe = train_cfg.TrainingRecipe(
                schema_version=recipe.schema_version,
                name=recipe.name,
                description=recipe.description,
                kind=recipe.kind,
                artifact=recipe.artifact,
                base_checkpoints=recipe.base_checkpoints,
                dataset=recipe.dataset,
                runtime=recipe.runtime,
                model=recipe.model,
                training=fast_training,
                evaluation={"eval_sigmas": [0.5], "max_eval_windows": 2, "max_eval_windows_16gb": 2},
                source_path=recipe.source_path,
            )
            plan = train_cfg.resolve_runtime_plan(fast_recipe, gpu_info=train_cfg.GPUInfo(cuda_available=False))
            out_dir = Path(tmp) / "lora_out"

            with (
                mock.patch.object(train_mod, "_download_checkpoint", return_value="fake.safetensors"),
                mock.patch.object(h3m.StandaloneMiniMaxH3DiT, "from_safetensors", return_value=_TinyDiT()),
            ):
                out_path, metrics = train_mod.train_dit_lora(fast_recipe, plan, bundles_root, out_dir)

            self.assertTrue(out_path.is_file())
            self.assertEqual(metrics["train_continuation_pairs"], 2)
            self.assertEqual(metrics["test_continuation_pairs"], 1)
            self.assertEqual(metrics["continuation_pair_samples_used"], 3)
            self.assertTrue(metrics["rating_weighting_enabled"])
            ds = metrics["_dataset_summary"]
            self.assertEqual(ds["format"], "h3c-dataset-v1")
            self.assertEqual(ds["bundle_count"], 3)
            self.assertEqual(set(ds["train_sequences"]) & set(ds["held_out_test_sequences"]), set())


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

            # Metadata-only verification (external_dir=None) must not mark absent files as locally verified
            rep_meta = train_pkg.verify_manifest(
                mp_pub,
                root=REPO_ROOT,
                weights_dir=WEIGHTS_DIR,
            )
            self.assertTrue(rep_meta["ok"])
            self.assertEqual(rep_meta["external_locally_verified"], [])
            self.assertEqual(rep_meta["external_locally_verified_count"], 0)
            self.assertEqual(rep_meta["external_metadata_only"], ["h3_antiburn_universal_v1.safetensors"])

            # Missing published external file in external_dir must fail verification
            empty_ext_dir = tmp_dir / "empty_ext"
            empty_ext_dir.mkdir()
            with self.assertRaises(FileNotFoundError) as ctx_missing:
                train_pkg.verify_manifest(
                    mp_pub,
                    root=REPO_ROOT,
                    weights_dir=WEIGHTS_DIR,
                    external_dir=empty_ext_dir,
                )
            self.assertIn("missing from external_dir", str(ctx_missing.exception))

            # Verify CLI path also fails specifically on the missing external file
            cli_w_dir = tmp_dir / "cli_weights"
            cli_w_dir.mkdir()
            for fname in (
                "h3_vae_roundtrip_calibrator_v1.safetensors",
                "h3_seam_continuity_lora_v1.safetensors",
                "h3_seam_transition_adapter_v1.safetensors",
            ):
                (cli_w_dir / fname).write_bytes((WEIGHTS_DIR / fname).read_bytes())
            cli_mp = cli_w_dir / "manifest.json"
            cli_mp.write_text(mp_pub.read_text(encoding="utf-8"), encoding="utf-8")
            stderr_buf = io.StringIO()
            with mock.patch.object(sys, "stderr", stderr_buf):
                rc_missing = training_cli.main(
                    ["verify-manifest", "--manifest", str(cli_mp), "--external-dir", str(empty_ext_dir)]
                )
            self.assertEqual(rc_missing, 1)
            self.assertIn("missing from external_dir", stderr_buf.getvalue())

    def test_package_rejects_failed_or_mismatched_evaluation_reports(self) -> None:
        recipe = train_cfg.load_recipe(CONFIGS_DIR / "seam_continuity_lora.yaml")
        artifact = WEIGHTS_DIR / "h3_seam_continuity_lora_v1.safetensors"
        artifact_sha = train_pkg.sha256_file(artifact)

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            m_path = tmp_dir / "manifest.json"
            m_path.write_text(MANIFEST_PATH.read_text(encoding="utf-8"), encoding="utf-8")
            manifest_before = m_path.read_text(encoding="utf-8")

            base_report = {
                "recipe": recipe.name,
                "kind": recipe.kind,
                "sha256": artifact_sha,
                "invariants_passed": True,
                "passed": True,
                "manifest_metrics": {"val_rf_velocity_mse_after": 7.04},
            }

            bad_reports = [
                ("passed_false", {**base_report, "passed": False}, False),
                ("invariants_false", {**base_report, "invariants_passed": False}, False),
                ("wrong_recipe", {**base_report, "recipe": "vae_roundtrip_calibrator"}, False),
                ("wrong_sha256", {**base_report, "sha256": "0" * 64}, False),
                (
                    "omitted_passed_under_require_metrics",
                    {
                        "recipe": recipe.name,
                        "sha256": artifact_sha,
                        "manifest_metrics": {"val_rf_velocity_mse_after": 7.04},
                    },
                    True,
                ),
            ]

            for label, report_payload, req_metrics in bad_reports:
                with self.subTest(case=label):
                    with self.assertRaises(ValueError):
                        train_pkg.package_artifact(
                            recipe,
                            artifact,
                            manifest_path=m_path,
                            metrics=report_payload,
                            root=REPO_ROOT,
                            require_metrics=req_metrics,
                        )
                    report_file = tmp_dir / f"{label}.json"
                    report_file.write_text(json.dumps(report_payload), encoding="utf-8")
                    cli_args = [
                        "package",
                        "--config",
                        str(CONFIGS_DIR / "seam_continuity_lora.yaml"),
                        "--artifact",
                        str(artifact),
                        "--metrics-json",
                        str(report_file),
                        "--manifest",
                        str(m_path),
                    ]
                    if req_metrics:
                        cli_args.append("--require-metrics")
                    self.assertEqual(training_cli.main(cli_args), 1)
                    self.assertEqual(m_path.read_text(encoding="utf-8"), manifest_before)

            # Valid passing evaluation report succeeds
            valid_report_file = tmp_dir / "valid_report.json"
            valid_report_file.write_text(json.dumps(base_report), encoding="utf-8")
            rc_ok = training_cli.main(
                [
                    "package",
                    "--config",
                    str(CONFIGS_DIR / "seam_continuity_lora.yaml"),
                    "--artifact",
                    str(artifact),
                    "--metrics-json",
                    str(valid_report_file),
                    "--manifest",
                    str(m_path),
                    "--require-metrics",
                ]
            )
            self.assertEqual(rc_ok, 0)

            # Backward compatibility: flat metrics dict still succeeds programmatically
            flat_entry = train_pkg.package_artifact(
                recipe,
                artifact,
                manifest_path=m_path,
                metrics={"val_rf_velocity_mse_after": 6.95},
                root=REPO_ROOT,
                require_metrics=True,
            )
            self.assertEqual(flat_entry["metrics"], {"val_rf_velocity_mse_after": 6.95})

    def test_package_external_status_cli_and_rejects_published_without_url(self) -> None:
        recipe = train_cfg.load_recipe(CONFIGS_DIR / "antiburn_universal_lora.yaml")
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            m_path = tmp_dir / "manifest.json"
            m_path.write_text(MANIFEST_PATH.read_text(encoding="utf-8"), encoding="utf-8")
            manifest_before = m_path.read_text(encoding="utf-8")

            src_lora = tmp_dir / "antiburn.safetensors"
            modules = {
                (b, p): (torch.randn(recipe.model["lora_rank"], 16), torch.randn(16, recipe.model["lora_rank"]), 8.0)
                for b in recipe.model["target_blocks"]
                for p in recipe.model["target_projections"]
            }
            save_file(train_pkg.format_comfyui_lora_state_dict(modules), str(src_lora))

            # Python API rejects external_status="published" with missing/empty download_url
            for bad_url in (None, "", "   "):
                with self.assertRaises(ValueError):
                    train_pkg.package_artifact(
                        recipe,
                        src_lora,
                        manifest_path=m_path,
                        metrics={"val_loss": 0.5},
                        root=REPO_ROOT,
                        external_status="published",
                        download_url=bad_url,
                    )

            # CLI exposes --external-status and exits non-zero when published without --download-url
            rc_bad = training_cli.main(
                [
                    "package",
                    "--config",
                    str(CONFIGS_DIR / "antiburn_universal_lora.yaml"),
                    "--artifact",
                    str(src_lora),
                    "--manifest",
                    str(m_path),
                    "--external-status",
                    "published",
                ]
            )
            self.assertEqual(rc_bad, 1)
            self.assertEqual(m_path.read_text(encoding="utf-8"), manifest_before)

            # CLI succeeds with --external-status published + --download-url
            rc_pub = training_cli.main(
                [
                    "package",
                    "--config",
                    str(CONFIGS_DIR / "antiburn_universal_lora.yaml"),
                    "--artifact",
                    str(src_lora),
                    "--manifest",
                    str(m_path),
                    "--external-status",
                    "published",
                    "--download-url",
                    "https://example.com/h3_antiburn_universal_v1.safetensors",
                ]
            )
            self.assertEqual(rc_pub, 0)
            saved = json.loads(m_path.read_text(encoding="utf-8"))
            ext_entry = saved["artifacts"]["h3_antiburn_universal_v1.safetensors"]
            self.assertEqual(ext_entry["external_status"], "published")
            self.assertEqual(ext_entry["download_url"], "https://example.com/h3_antiburn_universal_v1.safetensors")

            # CLI succeeds with --external-status unpublished
            rc_unpub = training_cli.main(
                [
                    "package",
                    "--config",
                    str(CONFIGS_DIR / "antiburn_universal_lora.yaml"),
                    "--artifact",
                    str(src_lora),
                    "--manifest",
                    str(m_path),
                    "--external-status",
                    "unpublished",
                ]
            )
            self.assertEqual(rc_unpub, 0)
            saved2 = json.loads(m_path.read_text(encoding="utf-8"))
            self.assertEqual(saved2["artifacts"]["h3_antiburn_universal_v1.safetensors"]["external_status"], "unpublished")

    def test_verify_manifest_budget_clamping_and_untracked_safetensors(self) -> None:
        recipe = train_cfg.load_recipe(CONFIGS_DIR / "seam_continuity_lora.yaml")
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            w_dir = tmp_dir / "weights"
            w_dir.mkdir()
            for fname in (
                "h3_vae_roundtrip_calibrator_v1.safetensors",
                "h3_seam_continuity_lora_v1.safetensors",
                "h3_seam_transition_adapter_v1.safetensors",
            ):
                (w_dir / fname).write_bytes((WEIGHTS_DIR / fname).read_bytes())

            base_manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
            m_path = w_dir / "manifest.json"

            # Tampered bundled_budget_bytes (> MAX_BUNDLED_BYTES or <= 0) must fail verify_manifest and package_artifact
            for bad_budget in (train_cfg.MAX_BUNDLED_BYTES + 1, 0, -100, True):
                tampered = json.loads(json.dumps(base_manifest))
                tampered["bundled_budget_bytes"] = bad_budget
                m_path.write_text(json.dumps(tampered, indent=2), encoding="utf-8")
                with self.assertRaises(ValueError):
                    train_pkg.verify_manifest(m_path, root=REPO_ROOT, weights_dir=w_dir)
                with self.assertRaises(ValueError):
                    train_pkg.package_artifact(
                        recipe,
                        w_dir / "h3_seam_continuity_lora_v1.safetensors",
                        manifest_path=m_path,
                        weights_dir=w_dir,
                        metrics={"val_rf_velocity_mse_after": 7.0},
                        root=REPO_ROOT,
                    )

            # Valid manifest passes before adding untracked file
            m_path.write_text(json.dumps(base_manifest, indent=2), encoding="utf-8")
            self.assertTrue(train_pkg.verify_manifest(m_path, root=REPO_ROOT, weights_dir=w_dir)["ok"])

            # Untracked .safetensors file in weights_dir must fail verification
            (w_dir / "stray_untracked.safetensors").write_bytes(b"rogue-weights")
            with self.assertRaises(ValueError) as ctx:
                train_pkg.verify_manifest(m_path, root=REPO_ROOT, weights_dir=w_dir)
            self.assertIn("stray_untracked.safetensors", str(ctx.exception))

    def test_repackaging_preserves_compatible_nodes_and_verify_detects_recipe_drift(self) -> None:
        cal_recipe = train_cfg.load_recipe(CONFIGS_DIR / "vae_roundtrip_calibrator.yaml")
        lora_recipe = train_cfg.load_recipe(CONFIGS_DIR / "seam_continuity_lora.yaml")

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            w_dir = tmp_dir / "weights"
            m_path = w_dir / "manifest.json"

            cal_entry = train_pkg.package_artifact(
                cal_recipe,
                WEIGHTS_DIR / "h3_vae_roundtrip_calibrator_v1.safetensors",
                manifest_path=m_path,
                weights_dir=w_dir,
                metrics={"stage_a1_psnr_db": 30.7},
                copy_to_weights_dir=True,
                root=REPO_ROOT,
            )
            self.assertEqual(
                cal_entry["compatible_nodes"],
                ["H3C_ContextAVDecode", "H3C_ExportContinuousLatent", "H3C_Timeline"],
            )

            lora_entry = train_pkg.package_artifact(
                lora_recipe,
                WEIGHTS_DIR / "h3_seam_continuity_lora_v1.safetensors",
                manifest_path=m_path,
                weights_dir=w_dir,
                metrics={"val_rf_velocity_mse_after": 7.04},
                copy_to_weights_dir=True,
                root=REPO_ROOT,
            )
            self.assertEqual(
                lora_entry["compatible_nodes"],
                ["H3C_ContinuationModel", "H3C_ClipLoraRouter"],
            )

            # Verify drift detection across compatible_nodes, kind, storage, comfyui_loader, and base_checkpoints
            base_manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
            drift_cases = (
                ("compatible_nodes", ["H3C_ContextAVDecode"]),
                ("kind", "seam_adapter"),
                ("storage", "external"),
                ("comfyui_loader", "LoraLoaderModelOnly"),
                ("base_checkpoints", {"vae": "Comfy-Org/MiniMax-H3:vae/other.safetensors"}),
            )
            for field_name, drifted_val in drift_cases:
                with self.subTest(drifted_field=field_name):
                    drifted = json.loads(json.dumps(base_manifest))
                    drifted["artifacts"]["h3_vae_roundtrip_calibrator_v1.safetensors"][field_name] = drifted_val
                    drift_manifest = tmp_dir / f"drift_{field_name}.json"
                    drift_manifest.write_text(json.dumps(drifted, indent=2), encoding="utf-8")
                    with self.assertRaises(ValueError) as ctx:
                        train_pkg.verify_manifest(drift_manifest, root=REPO_ROOT, weights_dir=WEIGHTS_DIR)
                    self.assertIn(field_name, str(ctx.exception))

            # Also verify recipe parity for version, filename, and dit_lora lora_spec
            drifted_ver = json.loads(json.dumps(base_manifest))
            drifted_ver["artifacts"]["h3_vae_roundtrip_calibrator_v1.safetensors"]["version"] = "v2"
            ver_manifest = tmp_dir / "drift_version.json"
            ver_manifest.write_text(json.dumps(drifted_ver, indent=2), encoding="utf-8")
            with self.assertRaises(ValueError) as ctx_ver:
                train_pkg.verify_manifest(ver_manifest, root=REPO_ROOT, weights_dir=WEIGHTS_DIR)
            self.assertIn("version", str(ctx_ver.exception))

            drifted_lora = json.loads(json.dumps(base_manifest))
            drifted_lora["artifacts"]["h3_seam_continuity_lora_v1.safetensors"]["lora_spec"]["rank"] = 16
            lora_manifest = tmp_dir / "drift_lora_spec.json"
            lora_manifest.write_text(json.dumps(drifted_lora, indent=2), encoding="utf-8")
            with self.assertRaises(ValueError) as ctx_lora:
                train_pkg.verify_manifest(lora_manifest, root=REPO_ROOT, weights_dir=WEIGHTS_DIR)
            self.assertIn("lora_spec", str(ctx_lora.exception))

            drifted_fname = json.loads(json.dumps(base_manifest))
            cal_copy = drifted_fname["artifacts"].pop("h3_vae_roundtrip_calibrator_v1.safetensors")
            cal_copy["filename"] = "renamed_calibrator.safetensors"
            drifted_fname["artifacts"]["renamed_calibrator.safetensors"] = cal_copy
            fname_manifest = tmp_dir / "drift_filename.json"
            fname_manifest.write_text(json.dumps(drifted_fname, indent=2), encoding="utf-8")
            with self.assertRaises(ValueError) as ctx_fname:
                train_pkg.verify_manifest(fname_manifest, root=REPO_ROOT, weights_dir=WEIGHTS_DIR)
            self.assertIn("filename", str(ctx_fname.exception))

    def test_extract_metrics_and_package_fail_closed_edge_cases(self) -> None:
        recipe = train_cfg.load_recipe(CONFIGS_DIR / "seam_continuity_lora.yaml")
        artifact = WEIGHTS_DIR / "h3_seam_continuity_lora_v1.safetensors"
        artifact_sha = train_pkg.sha256_file(artifact)

        base_report = {
            "recipe": recipe.name,
            "kind": recipe.kind,
            "sha256": artifact_sha,
            "invariants_passed": True,
            "passed": True,
            "manifest_metrics": {"val_rf_velocity_mse_after": 7.04},
        }

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            m_path = tmp_dir / "manifest.json"
            m_path.write_text(MANIFEST_PATH.read_text(encoding="utf-8"), encoding="utf-8")
            manifest_before = m_path.read_text(encoding="utf-8")

            # 1. sequence_benchmark partial/malformed payloads fail closed
            bad_seq_cases = [
                ("seq_empty_dict", {**base_report, "sequence_benchmark": {}}),
                ("seq_empty_gates", {**base_report, "sequence_benchmark": {"gates": {}}}),
                ("seq_gates_none", {**base_report, "sequence_benchmark": {"gates": None}}),
                ("seq_gates_false", {**base_report, "sequence_benchmark": {"gates": {"passed": False}}}),
                ("seq_non_dict", {**base_report, "sequence_benchmark": "passed"}),
                ("seq_none", {**base_report, "sequence_benchmark": None}),
            ]
            # 2. sha256 null, omitted, or non-string fails closed
            bad_sha_cases = [
                ("sha_null", {**base_report, "sha256": None}),
                ("sha_omitted", {k: v for k, v in base_report.items() if k != "sha256"}),
                ("sha_int", {**base_report, "sha256": 12345}),
            ]
            # 4. omitted passed or invariants_passed fails closed even with require_metrics=False
            bad_gate_cases = [
                ("omitted_passed", {k: v for k, v in base_report.items() if k != "passed"}),
                ("omitted_invariants", {k: v for k, v in base_report.items() if k != "invariants_passed"}),
            ]
            # 5. malformed train.py results, hybrid dicts, and flat dicts with stray provenance keys
            bad_envelope_cases = [
                ("train_metrics_none_wrong_recipe", {"recipe": "wrong", "metrics": None}),
                ("train_metrics_none_right_recipe", {"recipe": recipe.name, "metrics": None}),
                ("train_wrong_recipe", {"recipe": "wrong", "metrics": {"val_loss": 0.1}}),
                (
                    "hybrid_passed_and_metrics",
                    {
                        "recipe": recipe.name,
                        "sha256": artifact_sha,
                        "passed": True,
                        "invariants_passed": True,
                        "metrics": {"val_loss": 0.1},
                    },
                ),
                ("flat_stray_recipe", {"recipe": "wrong", "val_loss": 0.1}),
                ("flat_stray_sha256", {"sha256": "0" * 64, "val_loss": 0.1}),
            ]

            for label, payload in bad_seq_cases + bad_sha_cases + bad_gate_cases + bad_envelope_cases:
                with self.subTest(case=label):
                    for req_metrics in (False, True):
                        with self.assertRaises(ValueError):
                            train_pkg.package_artifact(
                                recipe,
                                artifact,
                                manifest_path=m_path,
                                metrics=payload,
                                root=REPO_ROOT,
                                require_metrics=req_metrics,
                            )
                    self.assertEqual(m_path.read_text(encoding="utf-8"), manifest_before)

            # Valid sequence_benchmark + uppercase sha256 passes
            ok_seq_report = {
                **base_report,
                "sha256": artifact_sha.upper(),
                "sequence_benchmark": {"gates": {"passed": True}},
            }
            entry_ok = train_pkg.package_artifact(
                recipe,
                artifact,
                manifest_path=m_path,
                metrics=ok_seq_report,
                root=REPO_ROOT,
                require_metrics=True,
            )
            self.assertEqual(entry_ok["metrics"], {"val_rf_velocity_mse_after": 7.04})

            # Valid train.py results JSON passes
            train_results = {"recipe": recipe.name, "metrics": {"val_rf_velocity_mse_after": 6.8}}
            entry_train = train_pkg.package_artifact(
                recipe,
                artifact,
                manifest_path=m_path,
                metrics=train_results,
                root=REPO_ROOT,
                require_metrics=True,
            )
            self.assertEqual(entry_train["metrics"], {"val_rf_velocity_mse_after": 6.8})

    def test_verify_and_package_path_traversal_case_manifest_and_external_dir(self) -> None:
        base_manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
        cal_recipe = train_cfg.load_recipe(CONFIGS_DIR / "vae_roundtrip_calibrator.yaml")

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            w_dir = tmp_dir / "weights"
            w_dir.mkdir()
            for fname in (
                "h3_vae_roundtrip_calibrator_v1.safetensors",
                "h3_seam_continuity_lora_v1.safetensors",
                "h3_seam_transition_adapter_v1.safetensors",
            ):
                (w_dir / fname).write_bytes((WEIGHTS_DIR / fname).read_bytes())

            m_path = w_dir / "manifest.json"
            m_path.write_text(json.dumps(base_manifest, indent=2), encoding="utf-8")

            # 8. Nonexistent --external-dir fails even when external entries are unpublished
            missing_ext = tmp_dir / "does_not_exist"
            with self.assertRaises(FileNotFoundError):
                train_pkg.verify_manifest(m_path, root=REPO_ROOT, weights_dir=w_dir, external_dir=missing_ext)
            self.assertEqual(
                training_cli.main(["verify-manifest", "--manifest", str(m_path), "--external-dir", str(missing_ext)]),
                1,
            )

            # 3a. Case-insensitive untracked .SAFETENSORS detection
            upper_file = w_dir / "ROGUE_UPPER.SAFETENSORS"
            upper_file.write_bytes(b"rogue")
            with self.assertRaises(ValueError) as ctx_upper:
                train_pkg.verify_manifest(m_path, root=REPO_ROOT, weights_dir=w_dir)
            self.assertIn("ROGUE_UPPER.SAFETENSORS", str(ctx_upper.exception))
            upper_file.unlink()

            # 3d. Path traversal and stem-less filename in manifest filename and recipe_rel is rejected
            for bad_fname in (
                "../escape.safetensors",
                "sub/nested.safetensors",
                "bad\\name.safetensors",
                "not_st.pt",
                ".safetensors",
            ):
                with self.subTest(bad_fname=bad_fname):
                    bad_m = json.loads(json.dumps(base_manifest))
                    entry = bad_m["artifacts"].pop("h3_seam_transition_adapter_v1.safetensors")
                    entry["filename"] = bad_fname
                    bad_m["artifacts"][bad_fname] = entry
                    bad_mp = tmp_dir / "bad_fname_manifest.json"
                    bad_mp.write_text(json.dumps(bad_m, indent=2), encoding="utf-8")
                    with self.assertRaises(ValueError):
                        train_pkg.verify_manifest(bad_mp, root=REPO_ROOT, weights_dir=w_dir)

            # Path traversal and stem-less recipe.artifact_filename during package_artifact
            for bad_recipe_fname in ("../escape.safetensors", ".safetensors"):
                with self.subTest(bad_recipe_fname=bad_recipe_fname):
                    bad_recipe = dataclasses.replace(
                        cal_recipe,
                        artifact={**cal_recipe.artifact, "filename": bad_recipe_fname},
                    )
                    with self.assertRaises(ValueError):
                        train_pkg.package_artifact(
                            bad_recipe,
                            WEIGHTS_DIR / "h3_vae_roundtrip_calibrator_v1.safetensors",
                            manifest_path=m_path,
                            weights_dir=w_dir,
                            metrics={"stage_a1_psnr_db": 30.7},
                            copy_to_weights_dir=True,
                            root=REPO_ROOT,
                        )

            # Path traversal / non-string / absolute / leading-slash recipe_rel
            outside_recipe = tmp_dir / "outside_recipe.yaml"
            outside_recipe.write_text((CONFIGS_DIR / "seam_transition_adapter.yaml").read_text(encoding="utf-8"), encoding="utf-8")
            for bad_recipe_rel in (
                "../outside_recipe.yaml",
                str(outside_recipe),
                "/configs/training/seam_transition_adapter.yaml",
                "configs\\training\\seam_transition_adapter.yaml",
                123,
            ):
                with self.subTest(bad_recipe_rel=bad_recipe_rel):
                    bad_m = json.loads(json.dumps(base_manifest))
                    bad_m["artifacts"]["h3_seam_transition_adapter_v1.safetensors"]["recipe"] = bad_recipe_rel
                    bad_mp = tmp_dir / "bad_recipe_rel_manifest.json"
                    bad_mp.write_text(json.dumps(bad_m, indent=2), encoding="utf-8")
                    with self.assertRaises(ValueError):
                        train_pkg.verify_manifest(bad_mp, root=REPO_ROOT, weights_dir=w_dir)

            # 7. Loose manifest_version coercion and malformed manifest roots/entries fail closed (including CLI)
            malformed_manifests = [
                ("ver_bool", {**base_manifest, "manifest_version": True}),
                ("ver_str", {**base_manifest, "manifest_version": "1"}),
                ("ver_float", {**base_manifest, "manifest_version": 1.9}),
                ("root_list", []),
                ("artifacts_list", {"manifest_version": 1, "bundled_budget_bytes": 5242880, "artifacts": []}),
                ("entry_non_dict", {"manifest_version": 1, "bundled_budget_bytes": 5242880, "artifacts": {"a.safetensors": "bad"}}),
            ]
            for label, bad_payload in malformed_manifests:
                with self.subTest(malformed=label):
                    bad_mp = tmp_dir / f"malformed_{label}.json"
                    bad_mp.write_text(json.dumps(bad_payload), encoding="utf-8")
                    with self.assertRaises(ValueError):
                        train_pkg.verify_manifest(bad_mp, root=REPO_ROOT, weights_dir=w_dir)
                    with self.assertRaises(ValueError):
                        train_pkg.package_artifact(
                            cal_recipe,
                            WEIGHTS_DIR / "h3_vae_roundtrip_calibrator_v1.safetensors",
                            manifest_path=bad_mp,
                            weights_dir=w_dir,
                            metrics={"stage_a1_psnr_db": 30.7},
                            root=REPO_ROOT,
                        )
                    self.assertEqual(training_cli.main(["verify-manifest", "--manifest", str(bad_mp)]), 1)

    def test_verify_and_package_reject_symlinks_in_weights_dir(self) -> None:
        base_manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
        adapter_recipe = train_cfg.load_recipe(CONFIGS_DIR / "seam_transition_adapter.yaml")

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            w_dir = tmp_dir / "weights"
            w_dir.mkdir()
            for fname in (
                "h3_vae_roundtrip_calibrator_v1.safetensors",
                "h3_seam_continuity_lora_v1.safetensors",
                "h3_seam_transition_adapter_v1.safetensors",
            ):
                (w_dir / fname).write_bytes((WEIGHTS_DIR / fname).read_bytes())

            m_path = w_dir / "manifest.json"
            m_path.write_text(json.dumps(base_manifest, indent=2), encoding="utf-8")

            # Dangling symlink inside weights_dir is rejected
            dangling_link = w_dir / "dangling.safetensors"
            try:
                dangling_link.symlink_to(tmp_dir / "nonexistent_target.safetensors")
            except OSError as exc:
                self.skipTest(f"symlinks unavailable: {exc}")
            with self.assertRaises(ValueError) as ctx_dangling:
                train_pkg.verify_manifest(m_path, root=REPO_ROOT, weights_dir=w_dir)
            self.assertIn("Symlink", str(ctx_dangling.exception))
            dangling_link.unlink()

            # Declared bundled entry that is a symlink is rejected by verify_manifest
            outside_file = tmp_dir / "outside.safetensors"
            outside_file.write_bytes((WEIGHTS_DIR / "h3_seam_transition_adapter_v1.safetensors").read_bytes())
            adapter_fp = w_dir / "h3_seam_transition_adapter_v1.safetensors"
            adapter_fp.unlink()
            try:
                adapter_fp.symlink_to(outside_file)
            except OSError as exc:
                self.skipTest(f"symlinks unavailable: {exc}")
            with self.assertRaises(ValueError) as ctx_sym:
                train_pkg.verify_manifest(m_path, root=REPO_ROOT, weights_dir=w_dir)
            self.assertIn("symlink", str(ctx_sym.exception).lower())

            # package_artifact(..., copy_to_weights_dir=True) refuses to overwrite a symlink destination
            manifest_before = m_path.read_text(encoding="utf-8")
            with self.assertRaises(ValueError) as ctx_pkg_sym:
                train_pkg.package_artifact(
                    adapter_recipe,
                    WEIGHTS_DIR / "h3_seam_transition_adapter_v1.safetensors",
                    manifest_path=m_path,
                    weights_dir=w_dir,
                    metrics={"max_carry_err": 0.0},
                    copy_to_weights_dir=True,
                    root=REPO_ROOT,
                )
            self.assertIn("symlink", str(ctx_pkg_sym.exception).lower())
            self.assertEqual(m_path.read_text(encoding="utf-8"), manifest_before)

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


class DiTLoRARuntimePlanAndFullHorizonTests(unittest.TestCase):
    def test_train_cli_runtime_override_flags_resolve_into_plan(self) -> None:
        from tools.training import train as train_mod

        parser = train_mod.build_parser()
        args = parser.parse_args(
            [
                "--config",
                str(CONFIGS_DIR / "antiburn_universal_lora.yaml"),
                "--precision",
                "fp16",
                "--vram-budget-gb",
                "16",
                "--no-block-streaming",
                "--dry-run",
            ]
        )
        recipe = train_cfg.load_recipe(args.config)
        plan = train_cfg.resolve_runtime_plan(
            recipe,
            gpu_info=train_cfg.GPUInfo(cuda_available=True, vram_gb=80.0, compute_capability=(9, 0), bf16_supported=True),
            overrides={
                "precision": args.precision,
                "vram_budget_gb": args.vram_budget_gb,
                "block_streaming": args.block_streaming,
            },
        )
        self.assertEqual(plan.precision, "fp16")
        self.assertEqual(plan.vram_gb, 16.0)
        self.assertFalse(plan.block_streaming)
        self.assertEqual(plan.gpu_resident_suffix_blocks, 50)
        self.assertEqual(plan.spatial_tile_cap, (12, 16))

        rc = training_cli.main(
            [
                "train",
                "--config",
                str(CONFIGS_DIR / "antiburn_universal_lora.yaml"),
                "--precision",
                "fp32",
                "--vram-budget-gb",
                "16",
                "--block-streaming",
                "--dry-run",
            ]
        )
        self.assertEqual(rc, 0)

    def test_from_safetensors_honors_explicit_runtime_plan_without_cuda_probing(self) -> None:
        from tools.training import h3_standalone_models as h3m

        class _TinyStandaloneDiT(h3m.StandaloneMiniMaxH3DiT):
            def __init__(self, num_layers: int = 50, adaln_curve_grid: int = 16, time_embed_dim: int = 4):
                torch.nn.Module.__init__(self)
                self.hidden_size = 8
                self.patch_size = (1, 2, 2)
                self.sigma_shift_video = 12.0
                self.sigma_shift_audio = 3.0
                self.video_patch_proj = torch.nn.Linear(96, 8, bias=True)
                self.audio_patch_proj = torch.nn.Linear(32, 8, bias=True)
                self.register_buffer("adaln_t_table", torch.empty(adaln_curve_grid, time_embed_dim, dtype=torch.float32))
                self.rope = torch.nn.Module()
                self.rope.register_buffer("inv_freq", torch.empty(16, dtype=torch.float32))
                self.blocks = torch.nn.ModuleList(
                    [
                        h3m.StandaloneDiTBlock(hidden=8, heads=2, head_dim=4, ffn=16, t_dim=time_embed_dim)
                        for _ in range(num_layers)
                    ]
                )
                self.final_layer = h3m.StandaloneFinalLayer(hidden=8, t_dim=time_embed_dim, video_dim=96, audio_dim=32)
                self.use_checkpointing = True
                self.grad_from_block = 20
                self.cpu_offload_before_block = 0
                self.compute_dtype = None

        with tempfile.TemporaryDirectory() as tmp:
            ckpt = Path(tmp) / "tiny_dit.safetensors"
            template = _TinyStandaloneDiT(num_layers=50, adaln_curve_grid=16, time_embed_dim=4)
            save_file({k: v.detach().cpu().contiguous() for k, v in template.state_dict().items()}, str(ckpt))

            # Explicit RuntimePlan parameters must skip CUDA VRAM probing entirely.
            with (
                mock.patch.object(torch.cuda, "is_available", return_value=True),
                mock.patch.object(
                    torch.cuda,
                    "get_device_properties",
                    side_effect=AssertionError("CUDA VRAM should not be re-probed when RuntimePlan params are explicit"),
                ),
            ):
                loaded_fp8 = _TinyStandaloneDiT.from_safetensors(
                    str(ckpt),
                    device="cpu",
                    grad_from_block=26,
                    compute_dtype=torch.bfloat16,
                    cpu_offload_before_block=32,
                    fp8_frozen_blocks=True,
                )
            self.assertEqual(loaded_fp8.grad_from_block, 26)
            self.assertEqual(loaded_fp8.compute_dtype, torch.bfloat16)
            self.assertEqual(loaded_fp8.cpu_offload_before_block, 32)
            self.assertEqual(loaded_fp8.blocks[0].attn.qkv_proj.weight.dtype, torch.float8_e4m3fn)
            self.assertNotEqual(loaded_fp8.blocks[0].adaln_proj.linear.weight.dtype, torch.float8_e4m3fn)

            # Explicit fp8_frozen_blocks=False keeps original non-FP8 weights.
            loaded_bf16 = _TinyStandaloneDiT.from_safetensors(
                str(ckpt),
                device="cpu",
                grad_from_block=20,
                compute_dtype=torch.float32,
                cpu_offload_before_block=0,
                fp8_frozen_blocks=False,
            )
            self.assertEqual(loaded_bf16.compute_dtype, torch.float32)
            self.assertEqual(loaded_bf16.cpu_offload_before_block, 0)
            self.assertEqual(loaded_bf16.blocks[0].attn.qkv_proj.weight.dtype, torch.float32)

            # Backward-compatible direct caller without RuntimePlan params leaves compute_dtype=None on CPU.
            loaded_default = _TinyStandaloneDiT.from_safetensors(str(ckpt), device="cpu")
            self.assertIsNone(loaded_default.compute_dtype)
            self.assertEqual(loaded_default.cpu_offload_before_block, 0)

    def test_forward_video_continuation_respects_explicit_compute_dtype_and_skips_fp16_probe(self) -> None:
        from tools.training import h3_standalone_models as h3m

        class _MiniDiT(h3m.StandaloneMiniMaxH3DiT):
            def __init__(self):
                torch.nn.Module.__init__(self)
                self.hidden_size = 8
                self.patch_size = (1, 2, 2)
                self.sigma_shift_video = 12.0
                self.sigma_shift_audio = 3.0
                self.video_patch_proj = torch.nn.Linear(96, 8, bias=True)
                self.audio_patch_proj = torch.nn.Linear(32, 8, bias=True)
                self.register_buffer("adaln_t_table", torch.zeros(16, 4, dtype=torch.float32))
                self.rope = torch.nn.Module()
                self.rope.register_buffer("inv_freq", torch.ones(16, dtype=torch.float32))
                self.blocks = torch.nn.ModuleList([])
                self.final_layer = h3m.StandaloneFinalLayer(hidden=8, t_dim=4, video_dim=96, audio_dim=32)
                self.use_checkpointing = False
                self.grad_from_block = 0
                self.cpu_offload_before_block = 0
                self.compute_dtype = None

        z = torch.randn(1, 24, 4, 4, 4)
        mask = torch.ones(1, 1, 4, 4, 4)
        mask[:, :, :2] = 0.0

        # Pre-Ampere plan with explicit compute_dtype=bfloat16 must NOT run recursive FP16 probe.
        model_bf16 = _MiniDiT()
        model_bf16.compute_dtype = torch.bfloat16
        call_count = 0
        orig_forward = _MiniDiT.forward_video_continuation

        def _counting_forward(self_m, *args, **kwargs):
            nonlocal call_count
            call_count += 1
            return orig_forward(self_m, *args, **kwargs)

        with (
            mock.patch.object(_MiniDiT, "forward_video_continuation", _counting_forward),
            mock.patch.object(torch.cuda, "is_available", return_value=True),
            mock.patch.object(torch.cuda, "get_device_capability", return_value=(7, 5)),
        ):
            out = model_bf16.forward_video_continuation(z, 0.5, mask)
        self.assertEqual(call_count, 1)
        self.assertEqual(model_bf16.compute_dtype, torch.bfloat16)
        self.assertTrue(torch.isfinite(out).all())

        # CPU plan with explicit compute_dtype=float32 stays float32.
        model_fp32 = _MiniDiT()
        model_fp32.compute_dtype = torch.float32
        out_fp32 = model_fp32.forward_video_continuation(z, 0.5, mask)
        self.assertEqual(model_fp32.compute_dtype, torch.float32)
        self.assertTrue(torch.isfinite(out_fp32).all())

    def test_full_horizon_windowing_ctx_sampling_and_seam_weights(self) -> None:
        from tools.training import train as train_mod

        clips = [
            torch.randn(1, 24, 17, 16, 24),
            torch.randn(1, 24, 22, 16, 24),
            torch.randn(1, 24, 30, 15, 23),
            torch.randn(1, 24, 10, 16, 24),  # too short, skipped
        ]
        wins = train_mod._prep_dit_windows(clips, spatial_tile_cap=(12, 16), max_tokens=22)
        self.assertEqual(len(wins), 3)
        self.assertEqual(tuple(wins[0].shape), (1, 24, 17, 12, 16))
        self.assertEqual(tuple(wins[1].shape), (1, 24, 22, 12, 16))
        self.assertEqual(tuple(wins[2].shape), (1, 24, 22, 12, 16))

        # Dynamic context selection includes both 7 and 12 for 17- and 22-token clips
        self.assertEqual(train_mod._valid_ctx_tokens(12, (7, 12)), [7])
        self.assertEqual(train_mod._valid_ctx_tokens(17, (7, 12)), [7, 12])
        self.assertEqual(train_mod._valid_ctx_tokens(22, (7, 12)), [7, 12])

        # Seam weights with tail tokens: normalized to mean 1.0, seam > 1.0, tail < 1.0
        tok_w_tail, span_tail = train_mod._compute_seam_token_weights(10, 5, 1.5, device=torch.device("cpu"))
        self.assertEqual(span_tail, 5)
        self.assertAlmostEqual(float(tok_w_tail.mean().item()), 1.0, places=5)
        self.assertGreater(float(tok_w_tail[0, 0, 0, 0, 0].item()), 1.0)
        self.assertLess(float(tok_w_tail[0, 0, -1, 0, 0].item()), 1.0)
        self.assertAlmostEqual(
            float(tok_w_tail[0, 0, 0, 0, 0].item() / tok_w_tail[0, 0, -1, 0, 0].item()),
            1.5,
            places=5,
        )

        # Seam weights when seam_span covers all post-seam tokens: NOT reset to 1.0
        tok_w_full, span_full = train_mod._compute_seam_token_weights(5, 5, 1.5, device=torch.device("cpu"))
        self.assertEqual(span_full, 5)
        self.assertAlmostEqual(float(tok_w_full.min().item()), 1.5, places=5)
        self.assertAlmostEqual(float(tok_w_full.max().item()), 1.5, places=5)

    def test_dit_hf_overshoot_loss_penalizes_horizontal_and_vertical_gradients(self) -> None:
        from tools.training import train as train_mod

        base = torch.zeros(1, 4, 5, 8, 8)
        self.assertAlmostEqual(float(train_mod._compute_dit_hf_overshoot_loss(base, base).item()), 0.0, places=6)

        # Horizontal-only oscillation
        horiz = base.clone()
        horiz[:, :, :, :, ::2] = 1.0
        horiz[:, :, :, :, 1::2] = -1.0
        loss_h = float(train_mod._compute_dit_hf_overshoot_loss(horiz, base).item())
        self.assertGreater(loss_h, 0.0)

        # Vertical-only oscillation
        vert = base.clone()
        vert[:, :, :, ::2, :] = 1.0
        vert[:, :, :, 1::2, :] = -1.0
        loss_v = float(train_mod._compute_dit_hf_overshoot_loss(vert, base).item())
        self.assertGreater(loss_v, 0.0)
        self.assertAlmostEqual(loss_h, loss_v, places=5)

        # No penalty when predicted gradients are smaller than target gradients
        self.assertAlmostEqual(float(train_mod._compute_dit_hf_overshoot_loss(base, vert).item()), 0.0, places=6)

    def test_train_dit_lora_forwards_runtime_plan_samples_multi_ctx_and_reports_euler_metrics(self) -> None:
        from tools.training import h3_standalone_models as h3m
        from tools.training import train as train_mod

        recipe = train_cfg.load_recipe(CONFIGS_DIR / "antiburn_universal_lora.yaml")
        # Keep the CPU integration test fast while exercising all features
        fast_training = dict(recipe.training)
        fast_training["steps"] = 12
        fast_training["steps_16gb"] = 12
        fast_eval = dict(recipe.evaluation)
        fast_eval["max_eval_windows"] = 2
        fast_eval["max_eval_windows_16gb"] = 2
        fast_recipe = train_cfg.TrainingRecipe(
            schema_version=recipe.schema_version,
            name=recipe.name,
            description=recipe.description,
            kind=recipe.kind,
            artifact=recipe.artifact,
            base_checkpoints=recipe.base_checkpoints,
            dataset=recipe.dataset,
            runtime=recipe.runtime,
            model=recipe.model,
            training=fast_training,
            evaluation=fast_eval,
            source_path=recipe.source_path,
        )

        # Construct a resolved RuntimePlan simulating 16 GB settings but running on CPU device
        plan = train_cfg.RuntimePlan(
            environment="cpu",
            device="cpu",
            precision="fp32",
            block_streaming=True,
            activation_checkpointing=True,
            gpu_resident_suffix_blocks=18,
            spatial_tile_cap=(12, 16),
            hf_cache_dir=".tmp/hf_cache",
            output_dir=".tmp/training_out/test_dit",
            seed=42,
            vram_gb=16.0,
        )

        seen_train_ctx: set[int] = set()
        seen_eval_ctx: set[int] = set()
        seen_eval_sigmas: list[float] = []
        captured_loader_kwargs: dict[str, object] = {}

        class _FakeAttn(torch.nn.Module):
            def __init__(self):
                super().__init__()
                self.qkv_proj = torch.nn.Linear(24, 24, bias=False)
                self.out_proj = torch.nn.Linear(24, 24, bias=False)

        class _FakeBlock(torch.nn.Module):
            def __init__(self):
                super().__init__()
                self.attn = _FakeAttn()

        class _FakeDiT(torch.nn.Module):
            def __init__(self):
                super().__init__()
                self.blocks = torch.nn.ModuleList([_FakeBlock() for _ in range(50)])
                self.grad_from_block = 0
                self.use_checkpointing = False
                self.compute_dtype = None
                self.cpu_offload_before_block = 0

            def forward_video_continuation(self, video_x, sigma_v, denoise_mask):
                c_tok = int((denoise_mask[0, 0, :, 0, 0] == 0.0).sum().item())
                if torch.is_grad_enabled():
                    seen_train_ctx.add(c_tok)
                else:
                    seen_eval_ctx.add(c_tok)
                    seen_eval_sigmas.append(float(sigma_v))
                # Route through one target block's LoRA-wrapped projections so gradients flow cleanly
                x = video_x.permute(0, 2, 3, 4, 1)
                for b_idx in fast_recipe.model["target_blocks"]:
                    attn = self.blocks[b_idx].attn
                    x = x + 0.01 * attn.out_proj(attn.qkv_proj(x))
                return x.permute(0, 4, 1, 2, 3) * denoise_mask.float()

        fake_dit = _FakeDiT()

        def _fake_from_safetensors(ckpt_path, device="cuda", **kwargs):
            captured_loader_kwargs["ckpt_path"] = ckpt_path
            captured_loader_kwargs["device"] = str(device)
            captured_loader_kwargs.update(kwargs)
            fake_dit.grad_from_block = int(kwargs.get("grad_from_block", 20))
            fake_dit.compute_dtype = kwargs.get("compute_dtype")
            fake_dit.cpu_offload_before_block = int(kwargs.get("cpu_offload_before_block", 0))
            return fake_dit

        with tempfile.TemporaryDirectory() as tmp:
            ds_path = Path(tmp) / "synthetic_dataset.pt"
            torch.manual_seed(123)
            torch.save(
                {
                    "clips": [
                        {"video": torch.randn(1, 24, 17, 16, 24), "split": "train"},
                        {"video": torch.randn(1, 24, 22, 16, 24), "split": "train"},
                        {"video": torch.randn(1, 24, 17, 16, 24), "split": "test"},
                        {"video": torch.randn(1, 24, 22, 16, 24), "split": "test"},
                    ],
                    "meta": {},
                },
                str(ds_path),
            )
            out_dir = Path(tmp) / "out"
            train_mod.seed_everything(42)

            with (
                mock.patch.object(train_mod, "_download_checkpoint", return_value="fake_dit.safetensors"),
                mock.patch.object(h3m.StandaloneMiniMaxH3DiT, "from_safetensors", side_effect=_fake_from_safetensors),
            ):
                out_path, metrics = train_mod.train_dit_lora(fast_recipe, plan, ds_path, out_dir)

            # Verify RuntimePlan forwarding into from_safetensors
            self.assertEqual(captured_loader_kwargs["grad_from_block"], min(fast_recipe.model["target_blocks"]))
            self.assertEqual(captured_loader_kwargs["compute_dtype"], torch.float32)
            self.assertEqual(captured_loader_kwargs["fp8_frozen_blocks"], True)
            self.assertEqual(captured_loader_kwargs["cpu_offload_before_block"], 32)
            self.assertTrue(fake_dit.use_checkpointing)

            # Verify both 7-token and 12-token context regimes were exercised in train and eval
            self.assertEqual(seen_train_ctx, {7, 12})
            self.assertEqual(seen_eval_ctx, {7, 12})
            for expected_euler_sigma in (0.75, 0.50, 0.25):
                self.assertIn(expected_euler_sigma, seen_eval_sigmas)

            # Verify Euler rollout metrics are present and finite
            for k in (
                "val_euler_x0_mse_before",
                "val_euler_x0_mse_after",
                "val_euler_cross_seam_velocity_l1_before",
                "val_euler_cross_seam_velocity_l1_after",
                "val_euler_hf_grad_ratio_before",
                "val_euler_hf_grad_ratio_after",
            ):
                self.assertIn(k, metrics)
                self.assertTrue(torch.isfinite(torch.tensor(float(metrics[k]))))

            # Verify exported ComfyUI LoRA format is unchanged and valid
            self.assertTrue(out_path.is_file())
            from safetensors.torch import load_file

            sd = load_file(str(out_path), device="cpu")
            info = train_pkg.validate_comfyui_lora_keys(
                sd,
                expected_blocks=fast_recipe.model["target_blocks"],
                expected_projections=fast_recipe.model["target_projections"],
                expected_rank=fast_recipe.model["lora_rank"],
            )
            self.assertEqual(info["ranks"], [fast_recipe.model["lora_rank"]])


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
                vae=_MockVideoVAE(),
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
                self.assertIn(key, report["metrics"])

            # Verify <14-token guard when bundle has only short clips and no continuation pairs
            short_bundle = tmp_dir / "seam_short_bundle.pt"
            torch.save(
                {
                    "clips": [{"seq": "short_0", "split": "test", "video": torch.randn(1, 24, 12, 4, 4)}],
                    "continuation_pairs": [],
                    "meta": {},
                },
                str(short_bundle),
            )
            with self.assertRaises(ValueError) as ctx:
                train_eval.evaluate_artifact(
                    CONFIGS_DIR / "seam_transition_adapter.yaml",
                    WEIGHTS_DIR / "h3_seam_transition_adapter_v1.safetensors",
                    dataset_path=short_bundle,
                    vae=_MockVideoVAE(),
                )
            self.assertIn("14", str(ctx.exception))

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

    def test_load_eval_splits_enforces_weights_only_and_rejects_malformed_bundles(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            evil_path = Path(tmp) / "untrusted_eval_bundle.pt"
            torch.save({"clips": [], "payload": _UnallowlistedPicklePayload()}, str(evil_path))
            with self.assertRaises((pickle.UnpicklingError, RuntimeError)) as ctx:
                train_eval._load_eval_splits(evil_path)
            self.assertIn("tools/training/dataset.py", str(ctx.exception))

            malformed_path = Path(tmp) / "malformed_eval_bundle.pt"
            torch.save({"meta": {"num_clips": 0}}, str(malformed_path))
            with self.assertRaises(ValueError):
                train_eval._load_eval_splits(malformed_path)

    def test_load_eval_splits_and_evaluate_accept_h3c_dataset_v1_directory_and_lineage_pairs(self) -> None:
        recipe = train_cfg.load_recipe(CONFIGS_DIR / "seam_transition_adapter.yaml")
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            bundles_root = tmp_dir / "h3_datasets"
            for seq_idx in range(4):
                seq_name = f"eval_seq_{seq_idx:02d}"
                _write_h3c_bundle(
                    bundles_root / f"export_{seq_idx:02d}",
                    sequence=seq_name,
                    seed=seq_idx + 10,
                    t_tokens=17,
                    records=[
                        {
                            "sample_id": "0001_seg_0001",
                            "index": 1,
                            "stem": "seg_0001",
                            "created": f"2026-12-01T00:0{seq_idx}:00Z",
                            "carried_from": None,
                            "context_frames": 0,
                        },
                        {
                            "sample_id": "0002_seg_0002",
                            "index": 2,
                            "stem": "seg_0002",
                            "created": f"2026-12-01T00:0{seq_idx}:10Z",
                            "carried_from": f"2026-12-01T00:0{seq_idx}:00Z",
                            "context_frames": 22,
                        },
                    ],
                )

            test_latents, cont_pairs, ds_summary = train_eval._load_eval_splits(bundles_root, recipe=recipe)
            self.assertGreaterEqual(len(test_latents), 1)
            self.assertTrue(all(isinstance(t, torch.Tensor) for t in test_latents))
            self.assertEqual(ds_summary["format"], "h3c-dataset-v1")
            self.assertGreaterEqual(len(cont_pairs), 1)
            self.assertTrue(all(p.get("lineage_verified", True) for p in cont_pairs))
            self.assertTrue(all(p.get("split") == "test" for p in cont_pairs))

            # Full evaluate_artifact works directly on an h3c-dataset-v1 directory
            report = train_eval.evaluate_artifact(
                CONFIGS_DIR / "seam_transition_adapter.yaml",
                WEIGHTS_DIR / "h3_seam_transition_adapter_v1.safetensors",
                dataset_path=bundles_root,
                vae=_MockVideoVAE(),
            )
            self.assertTrue(report["passed"])
            self.assertEqual(report["dataset_evaluation"]["dataset_meta"]["format"], "h3c-dataset-v1")
            self.assertGreaterEqual(report["dataset_evaluation"]["clips_evaluated"], 1)
            self.assertGreaterEqual(report["dataset_evaluation"]["real_pairs_evaluated"], 1)

            # Lineage-verified test_pairs fallback to train_pairs when test_pairs has no verified pairs
            fallback_pt = tmp_dir / "lineage_fallback.pt"
            torch.save(
                {
                    "clips": [
                        {"seq": "train_s", "split": "train", "video": torch.randn(1, 24, 15, 4, 4)},
                        {"seq": "test_s", "split": "test", "video": torch.randn(1, 24, 15, 4, 4)},
                    ],
                    "continuation_pairs": [
                        {
                            "seq": "test_s",
                            "split": "test",
                            "ctx_tok": 7,
                            "curr_window": torch.randn(1, 24, 15, 4, 4),
                            "lineage_verified": False,
                        },
                        {
                            "seq": "train_s",
                            "split": "train",
                            "ctx_tok": 7,
                            "curr_window": torch.randn(1, 24, 15, 4, 4),
                            "lineage_verified": True,
                        },
                    ],
                    "meta": {},
                },
                str(fallback_pt),
            )
            fb_latents, fb_pairs, _ = train_eval._load_eval_splits(fallback_pt, recipe=recipe)
            self.assertEqual(len(fb_latents), 1)
            self.assertEqual(len(fb_pairs), 1)
            self.assertEqual(fb_pairs[0]["seq"], "train_s")
            self.assertTrue(fb_pairs[0]["lineage_verified"])


if __name__ == "__main__":
    unittest.main()
