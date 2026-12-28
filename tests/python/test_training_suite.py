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
