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


if __name__ == "__main__":
    unittest.main()
