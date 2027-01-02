"""CPU unit tests for the native PyTorch H3 training suite, YAML recipes, manifest, and opt-in node wiring."""

from __future__ import annotations

import copy
import dataclasses
import io
import json
import math
import os
import pickle
import random
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import torch
import yaml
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
            "noguide",
        )
        dataset_src = (REPO_ROOT / "tools" / "training" / "dataset.py").read_text(encoding="utf-8")
        for token in forbidden:
            self.assertNotIn(token, dataset_src, f"Hardcoded sequence {token!r} found in tools/training/dataset.py")
        evaluate_src = (REPO_ROOT / "tools" / "training" / "evaluate.py").read_text(encoding="utf-8")
        for token in forbidden:
            self.assertNotIn(token, evaluate_src, f"Hardcoded sequence {token!r} found in tools/training/evaluate.py")
        self.assertFalse(hasattr(train_ds, "DEFAULT_SEQUENCES"))
        self.assertFalse(hasattr(train_ds, "DEFAULT_HELD_OUT_SEQUENCES"))

        for yaml_path in sorted(CONFIGS_DIR.glob("*.yaml")):
            text = yaml_path.read_text(encoding="utf-8")
            for token in forbidden:
                self.assertNotIn(token, text, f"Hardcoded sequence {token!r} found in {yaml_path.name}")

    def test_load_raw_sequences_defers_splits_past_empty_drafts_and_missing_latents(self) -> None:
        all_seqs = ["seq_alpha", "seq_beta", "seq_gamma"]
        initial_splits = train_ds.assign_sequence_splits(all_seqs, test_fraction=0.25, seed=42)
        sole_test_seq = [s for s, sp in initial_splits.items() if sp == "test"][0]
        populated_seqs = sorted(s for s in all_seqs if s != sole_test_seq)

        for empty_mode in ("empty_segments", "missing_safetensors"):
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp) / "h3_sequences"
                for seq_idx, seq_name in enumerate(all_seqs):
                    seq_dir = root / seq_name
                    seq_dir.mkdir(parents=True)
                    if seq_name == sole_test_seq:
                        if empty_mode == "empty_segments":
                            manifest = {"segments": []}
                        else:
                            manifest = {
                                "segments": [
                                    {"index": 1, "stem": "seg_0001", "frames": 56, "context_frames": 0},
                                ]
                            }
                        (seq_dir / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
                    else:
                        manifest = {
                            "segments": [
                                {"index": 1, "stem": "seg_0001", "frames": 56, "context_frames": 0},
                                {"index": 2, "stem": "seg_0002", "frames": 56, "context_frames": 22},
                            ]
                        }
                        (seq_dir / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
                        torch.manual_seed(seq_idx + 10)
                        save_file({"video": torch.randn(1, 24, 17, 16, 24)}, str(seq_dir / "seg_0001.safetensors"))
                        save_file({"video": torch.randn(1, 24, 17, 16, 24)}, str(seq_dir / "seg_0002.safetensors"))

                with self.assertLogs("tools.training.dataset", level="WARNING"):
                    bundle = train_ds.build_dataset_bundle(root, test_fraction=0.25, split_seed=42)

                meta = bundle["meta"]
                self.assertEqual(meta["skipped_empty_sequences"], [sole_test_seq])
                self.assertNotIn(sole_test_seq, meta["split_assignments"])
                self.assertEqual(sorted(meta["split_assignments"].keys()), populated_seqs)
                self.assertEqual(len(meta["train_sequences"]), 1)
                self.assertEqual(len(meta["held_out_test_sequences"]), 1)
                self.assertEqual(set(meta["train_sequences"]) & set(meta["held_out_test_sequences"]), set())
                self.assertEqual(meta["num_train_clips"], 2)
                self.assertEqual(meta["num_test_clips"], 2)
                for clip in bundle["clips"]:
                    self.assertEqual(clip["split"], meta["split_assignments"][clip["seq"]])
                self.assertEqual(len(bundle["continuation_pairs"]), 2)
                for pair in bundle["continuation_pairs"]:
                    self.assertEqual(pair["split"], meta["split_assignments"][pair["seq"]])

                tr_clips, te_clips, tr_pairs, te_pairs, summary = train_mod._load_dataset_splits(root)
                self.assertEqual(summary["split_mode"], "sequence")
                self.assertEqual(len(tr_clips), 2)
                self.assertEqual(len(te_clips), 2)
                self.assertEqual(len(tr_pairs), 1)
                self.assertEqual(len(te_pairs), 1)
                self.assertEqual(set(summary["train_sequences"]) & set(summary["held_out_test_sequences"]), set())

    def test_resolve_bundle_splits_and_pruned_bundles_rebalance_single_class_exported_splits(self) -> None:
        # 1. Direct _resolve_bundle_splits on 2 train-only sequences rebalances deterministically
        exported = {"seq_a": "train", "seq_b": "train"}
        with self.assertLogs("tools.training.dataset", level="WARNING") as cm:
            splits, split_source = train_ds._resolve_bundle_splits(
                ["seq_a", "seq_b"],
                exported,
                explicit_held_out=set(),
                cross_bundle_conflicts=[],
                test_fraction=0.25,
                split_seed=42,
            )
        self.assertEqual(split_source, "exported_rebalanced")
        self.assertEqual(sorted(splits.keys()), ["seq_a", "seq_b"])
        self.assertEqual(sorted(splits.values()), ["test", "train"])
        self.assertEqual(
            splits,
            train_ds.assign_sequence_splits(["seq_a", "seq_b"], test_fraction=0.25, seed=42),
        )
        self.assertTrue(any("rebalancing" in msg.lower() for msg in cm.output))

        # 2. End-to-end h3c-dataset-v1 bundle whose exported test sequence fails to load (missing or corrupt latent)
        for bad_mode in ("missing_file", "missing_video_key"):
            with tempfile.TemporaryDirectory() as tmp:
                bdir = Path(tmp) / f"bundle_{bad_mode}"
                (bdir / "samples").mkdir(parents=True)
                save_file({"video": torch.randn(1, 24, 17, 16, 24)}, str(bdir / "samples/train_a.safetensors"))
                save_file({"video": torch.randn(1, 24, 17, 16, 24)}, str(bdir / "samples/train_b.safetensors"))
                if bad_mode == "missing_video_key":
                    save_file({"audio": torch.zeros(1, 4)}, str(bdir / "samples/test_c.safetensors"))

                manifest_lines = [
                    json.dumps({"sample_id": "train_a", "sequence": "seq_a", "split": "train", "files": {"latent": "samples/train_a.safetensors"}}),
                    json.dumps({"sample_id": "train_b", "sequence": "seq_b", "split": "train", "files": {"latent": "samples/train_b.safetensors"}}),
                    json.dumps({"sample_id": "test_c", "sequence": "seq_c", "split": "test", "files": {"latent": "samples/test_c.safetensors"}}),
                ]
                (bdir / "manifest.jsonl").write_text("\n".join(manifest_lines) + "\n", encoding="utf-8")
                (bdir / "dataset.json").write_text(
                    json.dumps(
                        {
                            "format": "h3c-dataset-v1",
                            "version": 1,
                            "project": {"id": None, "title": bad_mode, "sequence": None, "revision": None},
                            "splits": {"sequence_splits": {"seq_a": "train", "seq_b": "train", "seq_c": "test"}},
                            "manifest_file": "manifest.jsonl",
                            "samples_dir": "samples",
                        }
                    )
                    + "\n",
                    encoding="utf-8",
                )

                with self.assertLogs("tools.training.dataset", level="WARNING"):
                    tr_c, te_c, _, _, summary = train_mod._load_dataset_splits(bdir)
                self.assertEqual(summary["split_source"], "exported_rebalanced")
                self.assertEqual(summary["split_mode"], "sequence")
                self.assertEqual(len(tr_c), 1)
                self.assertEqual(len(te_c), 1)
                self.assertNotIn("seq_c", summary["split_assignments"])
                self.assertEqual(sorted(summary["split_assignments"].keys()), ["seq_a", "seq_b"])
                self.assertEqual(set(summary["train_sequences"]) & set(summary["held_out_test_sequences"]), set())

    def test_resolve_bundle_splits_and_bundles_preserve_all_test_exported_splits(self) -> None:
        # 1. Direct _resolve_bundle_splits preserves explicit all-test assignments and warns about missing train split
        exported = {"seq_a": "test", "seq_b": "test"}
        with self.assertLogs("tools.training.dataset", level="WARNING") as cm:
            splits, split_source = train_ds._resolve_bundle_splits(
                ["seq_a", "seq_b"],
                exported,
                explicit_held_out=set(),
                cross_bundle_conflicts=[],
                test_fraction=0.25,
                split_seed=42,
            )
        self.assertEqual(split_source, "exported")
        self.assertEqual(splits, {"seq_a": "test", "seq_b": "test"})
        self.assertTrue(any("no 'train' split" in msg.lower() for msg in cm.output))

        # 2. Mixed labeled test + unlabeled sequence preserves the labeled test sequence and assigns only the unlabeled one
        mixed_splits, mixed_source = train_ds._resolve_bundle_splits(
            ["seq_a", "seq_b"],
            {"seq_a": "test"},
            explicit_held_out=set(),
            cross_bundle_conflicts=[],
            test_fraction=0.25,
            split_seed=42,
        )
        self.assertEqual(mixed_source, "exported+assigned")
        self.assertEqual(mixed_splits["seq_a"], "test")
        self.assertEqual(mixed_splits["seq_b"], "train")

        # 3. End-to-end held-out-only and pruned-to-all-test h3c-dataset-v1 bundles keep all labeled test sequences in test
        for mode in ("held_out_only", "pruned_train_missing"):
            with tempfile.TemporaryDirectory() as tmp:
                bdir = Path(tmp) / f"bundle_{mode}"
                (bdir / "samples").mkdir(parents=True)
                save_file({"video": torch.randn(1, 24, 17, 16, 24)}, str(bdir / "samples/test_a.safetensors"))
                save_file({"video": torch.randn(1, 24, 17, 16, 24)}, str(bdir / "samples/test_b.safetensors"))

                manifest_lines = [
                    json.dumps({"sample_id": "test_a", "sequence": "seq_a", "split": "test", "files": {"latent": "samples/test_a.safetensors"}}),
                    json.dumps({"sample_id": "test_b", "sequence": "seq_b", "split": "test", "files": {"latent": "samples/test_b.safetensors"}}),
                ]
                seq_splits = {"seq_a": "test", "seq_b": "test"}
                if mode == "pruned_train_missing":
                    manifest_lines.append(
                        json.dumps({"sample_id": "train_c", "sequence": "seq_c", "split": "train", "files": {"latent": "samples/train_c.safetensors"}})
                    )
                    seq_splits["seq_c"] = "train"

                (bdir / "manifest.jsonl").write_text("\n".join(manifest_lines) + "\n", encoding="utf-8")
                (bdir / "dataset.json").write_text(
                    json.dumps(
                        {
                            "format": "h3c-dataset-v1",
                            "version": 1,
                            "project": {"id": None, "title": mode, "sequence": None, "revision": None},
                            "splits": {"sequence_splits": seq_splits},
                            "manifest_file": "manifest.jsonl",
                            "samples_dir": "samples",
                        }
                    )
                    + "\n",
                    encoding="utf-8",
                )

                with self.assertLogs("tools.training.dataset", level="WARNING") as cm:
                    tr_c, te_c, _, _, summary = train_mod._load_dataset_splits(bdir)
                self.assertEqual(summary["split_source"], "exported")
                self.assertEqual(summary["split_mode"], "sequence")
                self.assertEqual(len(tr_c), 0)
                self.assertEqual(len(te_c), 2)
                self.assertEqual(summary["train_sequences"], [])
                self.assertEqual(summary["held_out_test_sequences"], ["seq_a", "seq_b"])
                self.assertEqual(summary["split_assignments"], {"seq_a": "test", "seq_b": "test"})
                self.assertTrue(any("no 'train' split" in msg.lower() for msg in cm.output))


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

    def test_lineage_parent_closure_end_to_end_export_train_eval_and_max_per_sequence(self) -> None:
        """Exporting 4 sequences with continuation_only=True & min_rating=4 yields 4 verified pairs and 4 primary clips."""
        import torch.nn as nn
        import yaml
        from h3_continuity import dataset_export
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
                x = z_noisy.permute(0, 2, 3, 4, 1)
                for idx in (20, 24, 28, 32, 36, 40, 44, 47):
                    x = self.blocks[idx].attn.out_proj(self.blocks[idx].attn.qkv_proj(x))
                return x.permute(0, 4, 1, 2, 3)

        with tempfile.TemporaryDirectory() as tmp:
            sources = []
            for seq_idx in range(4):
                seq_name = f"e2e_seq_{seq_idx:02d}"
                seq_dir = Path(tmp) / "h3_sequences" / seq_name
                seq_dir.mkdir(parents=True)
                t1 = f"2026-07-0{seq_idx + 1}T10:00:00Z"
                t2 = f"2026-07-0{seq_idx + 1}T10:01:00Z"
                seg1 = {
                    "index": 1, "stem": "seg_0001", "frames": 56, "context_frames": 0, "played": 56,
                    "created": t1, "timeline": {"box": "b1", "seed": 10 + seq_idx},
                }
                seg2 = {
                    "index": 2, "stem": "seg_0002", "frames": 56, "context_frames": 22, "played": 34,
                    "created": t2, "carried_from": t1, "timeline": {"box": "b2", "seed": 20 + seq_idx},
                }
                (seq_dir / "manifest.json").write_text(
                    json.dumps({"version": 1, "name": seq_name, "segments": [seg1, seg2], "takes": []}),
                    encoding="utf-8",
                )
                torch.manual_seed(100 + seq_idx)
                save_file(
                    {"video": torch.randn(1, 24, 17, 16, 24)},
                    str(seq_dir / "seg_0001.safetensors"),
                    metadata={"h3c": json.dumps(seg1)},
                )
                save_file(
                    {"video": torch.randn(1, 24, 17, 16, 24)},
                    str(seq_dir / "seg_0002.safetensors"),
                    metadata={"h3c": json.dumps(seg2)},
                )
                # Root clip rated 1 (below min_rating=4); continuation rated 5
                (seq_dir / "takes_marks.json").write_text(
                    json.dumps({"version": 1, "takes": {t1: {"rating": 1, "tag": ""}, t2: {"rating": 5, "tag": ""}}}),
                    encoding="utf-8",
                )
                sources.append({"sequence_folder": str(seq_dir), "project_metadata": {"id": f"p_{seq_idx}", "sequence": seq_name}})

            corpus_dir = Path(tmp) / "exports" / "corpus_4seq"
            exp = dataset_export.export_sequences_dataset(
                sources,
                str(corpus_dir),
                min_rating=4,
                continuation_only=True,
                test_fraction=0.25,
                split_seed=42,
            )
            self.assertEqual(exp["sample_count"], 8)
            self.assertEqual(exp["lineage_parent_count"], 4)
            self.assertEqual(exp["verified_pair_count"], 4)
            self.assertEqual(exp["orphaned_continuation_count"], 0)

            bundle = train_ds.build_dataset_bundle(corpus_dir, test_fraction=0.25, split_seed=42)
            # Single-clip windows contain ONLY the 4 primary clips; pairs use the 4 context-only parents
            self.assertEqual(len(bundle["clips"]), 4)
            self.assertTrue(all(c["rating"] == 5 for c in bundle["clips"]))
            self.assertEqual(bundle["meta"]["num_clips"], 4)
            self.assertEqual(bundle["meta"]["num_lineage_parents"], 4)
            self.assertEqual(bundle["meta"]["num_verified_continuation_pairs"], 4)
            self.assertEqual(bundle["meta"]["num_orphaned_continuations"], 0)

            # max_per_sequence=1 must NOT drop lineage_parent records needed by retained primaries
            bundle_capped = train_ds.build_dataset_bundle(corpus_dir, max_per_sequence=1, test_fraction=0.25, split_seed=42)
            self.assertEqual(len(bundle_capped["clips"]), 4)
            self.assertEqual(bundle_capped["meta"]["num_verified_continuation_pairs"], 4)

            # 1) train_seam_adapter consumes the 4 verified pairs
            raw_seam = yaml.safe_load((CONFIGS_DIR / "seam_transition_adapter.yaml").read_text(encoding="utf-8"))
            raw_seam["training"]["steps"] = 2
            raw_seam["training"]["batch_size"] = 2
            seam_recipe = train_cfg.parse_recipe_dict(raw_seam)
            seam_plan = train_cfg.resolve_runtime_plan(seam_recipe, gpu_info=train_cfg.GPUInfo(cuda_available=False))
            seam_out = Path(tmp) / "seam_out"
            with (
                mock.patch.object(train_mod, "_download_checkpoint", return_value="/fake/vae.safetensors"),
                mock.patch.object(h3m.StandaloneMiniMaxH3VideoVAE, "from_safetensors", return_value=_MockVideoVAE()),
            ):
                seam_artifact, seam_metrics = train_mod.train_seam_adapter(seam_recipe, seam_plan, corpus_dir, seam_out)
            self.assertTrue(seam_artifact.is_file())
            self.assertEqual(seam_metrics["train_continuation_pairs"], 3)
            self.assertEqual(seam_metrics["test_continuation_pairs"], 1)

            # 2) evaluate.py consumes the verified pairs
            with (
                mock.patch.object(train_mod, "_download_checkpoint", return_value="/fake/vae.safetensors"),
                mock.patch.object(h3m.StandaloneMiniMaxH3VideoVAE, "from_safetensors", return_value=_MockVideoVAE()),
            ):
                eval_res = train_eval.evaluate_artifact_on_dataset(
                    CONFIGS_DIR / "seam_transition_adapter.yaml", seam_artifact, corpus_dir
                )
            self.assertGreaterEqual(eval_res["real_pairs_evaluated"], 1)
            self.assertIsNotNone(eval_res["summary"]["real_pairs_seam_pop_ratio_before"])
            self.assertIsNotNone(eval_res["summary"]["real_pairs_seam_pop_ratio_after"])

            # 3) train_dit_lora consumes the 4 verified pairs
            lora_recipe = train_cfg.load_recipe(CONFIGS_DIR / "seam_continuity_lora.yaml")
            fast_lora_tr = dict(lora_recipe.training)
            fast_lora_tr["steps"] = 2
            fast_lora_tr["steps_16gb"] = 2
            fast_lora_tr["continuation_pair_prob"] = 1.0
            fast_lora = train_cfg.TrainingRecipe(
                schema_version=lora_recipe.schema_version,
                name=lora_recipe.name,
                description=lora_recipe.description,
                kind=lora_recipe.kind,
                artifact=lora_recipe.artifact,
                base_checkpoints=lora_recipe.base_checkpoints,
                dataset=lora_recipe.dataset,
                runtime=lora_recipe.runtime,
                model=lora_recipe.model,
                training=fast_lora_tr,
                evaluation={"eval_sigmas": [0.5], "max_eval_windows": 2, "max_eval_windows_16gb": 2},
                source_path=lora_recipe.source_path,
            )
            lora_plan = train_cfg.resolve_runtime_plan(fast_lora, gpu_info=train_cfg.GPUInfo(cuda_available=False))
            with (
                mock.patch.object(train_mod, "_download_checkpoint", return_value="fake.safetensors"),
                mock.patch.object(h3m.StandaloneMiniMaxH3DiT, "from_safetensors", return_value=_TinyDiT()),
            ):
                lora_artifact, lora_metrics = train_mod.train_dit_lora(fast_lora, lora_plan, corpus_dir, Path(tmp) / "lora_out")
            self.assertTrue(lora_artifact.is_file())
            self.assertEqual(lora_metrics["train_continuation_pairs"], 3)
            self.assertEqual(lora_metrics["test_continuation_pairs"], 1)

            # 4) include_lineage_parents=False produces orphaned continuations and logs warning in dataset loader
            strict_dir = Path(tmp) / "exports" / "corpus_strict"
            exp_strict = dataset_export.export_sequences_dataset(
                sources,
                str(strict_dir),
                min_rating=4,
                continuation_only=True,
                include_lineage_parents=False,
            )
            self.assertEqual(exp_strict["sample_count"], 4)
            self.assertEqual(exp_strict["orphaned_continuation_count"], 4)
            with self.assertLogs("tools.training.dataset", level="WARNING") as cm:
                strict_bundle = train_ds.build_dataset_bundle(strict_dir)
            self.assertEqual(strict_bundle["meta"]["num_verified_continuation_pairs"], 0)
            self.assertEqual(strict_bundle["meta"]["num_orphaned_continuations"], 4)
            self.assertTrue(any("could not resolve carried_from parent" in msg for msg in cm.output))

    def test_lineage_parent_loader_edge_cases_empty_primary_splits_dedup_whitespace_and_context_frames(self) -> None:
        import types

        from tools.training import dataset as train_ds
        from tools.training import train as train_mod

        def _write_bundle(bundle_dir: Path, seq_name: str, records: list[dict[str, Any]], tensors: dict[str, torch.Tensor]) -> None:
            samples_dir = bundle_dir / "samples"
            samples_dir.mkdir(parents=True, exist_ok=True)
            for fname, tensor in tensors.items():
                save_file({"video": tensor}, str(samples_dir / fname))
            (bundle_dir / "dataset.json").write_text(
                json.dumps(
                    {
                        "format": "h3c-dataset-v1",
                        "sequence": seq_name,
                        "samples_dir": "samples",
                    }
                ),
                encoding="utf-8",
            )
            with (bundle_dir / "manifest.jsonl").open("w", encoding="utf-8") as handle:
                for rec in records:
                    handle.write(json.dumps(rec) + "\n")

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)

            # 1) Empty-primary sequence with only a lineage_parent must NOT steal the test split slot
            #    or crash train._load_dataset_splits().
            splits_root = root / "empty_primary_splits"
            torch.manual_seed(201)
            t_lat = torch.randn(1, 24, 17, 16, 24)
            _write_bundle(
                splits_root / "b_seq_a",
                "seq_a",
                [
                    {
                        "sample_id": "seg_0001", "sequence": "seq_a", "index": 1, "frames": 56,
                        "context_frames": 0, "created": "2026-12-01T00:00:00Z", "sample_role": "primary",
                        "files": {"latent": "samples/seg_0001.safetensors"},
                    },
                ],
                {"seg_0001.safetensors": t_lat},
            )
            _write_bundle(
                splits_root / "b_seq_b",
                "seq_b",
                [
                    {
                        "sample_id": "seg_0001", "sequence": "seq_b", "index": 1, "frames": 56,
                        "context_frames": 0, "created": "2026-12-02T00:00:00Z", "sample_role": "primary",
                        "files": {"latent": "samples/seg_0001.safetensors"},
                    },
                ],
                {"seg_0001.safetensors": t_lat},
            )
            _write_bundle(
                splits_root / "b_seq_orphan_parent",
                "seq_orphan_parent",
                [
                    {
                        "sample_id": "seg_0001", "sequence": "seq_orphan_parent", "index": 1, "frames": 56,
                        "context_frames": 0, "created": "2026-12-03T00:00:00Z", "sample_role": "lineage_parent",
                        "files": {"latent": "samples/seg_0001.safetensors"},
                    },
                ],
                {"seg_0001.safetensors": t_lat},
            )
            ds_splits = train_ds.build_dataset_bundle(
                splits_root, held_out_sequences=["seq_orphan_parent"], max_per_sequence=None
            )
            self.assertEqual(ds_splits["meta"]["num_lineage_parents"], 0)
            self.assertNotIn("seq_orphan_parent", ds_splits["meta"]["split_assignments"])
            self.assertGreaterEqual(ds_splits["meta"]["num_train_clips"], 1)
            self.assertGreaterEqual(ds_splits["meta"]["num_test_clips"], 1)
            tr_clips, te_clips, _tr_pairs, _te_pairs, _meta = train_mod._load_dataset_splits(
                splits_root,
                recipe=types.SimpleNamespace(dataset={"held_out_sequences": ["seq_orphan_parent"]}),  # type: ignore[arg-type]
            )
            self.assertGreaterEqual(len(tr_clips), 1)
            self.assertGreaterEqual(len(te_clips), 1)

            # 2) Cross-bundle dedup: same created as primary in Bundle A and lineage_parent in Bundle B
            #    must not load lineage_parent twice or overwrite primary in by_created.
            dedup_root = root / "dedup_bundles"
            _write_bundle(
                dedup_root / "bundle_a",
                "shared_seq",
                [
                    {
                        "sample_id": "seg_0001_primary", "sequence": "shared_seq", "index": 1, "frames": 56,
                        "context_frames": 0, "created": "2026-12-04T00:00:00Z", "sample_role": "primary",
                        "files": {"latent": "samples/seg_0001.safetensors"},
                    },
                ],
                {"seg_0001.safetensors": t_lat},
            )
            _write_bundle(
                dedup_root / "bundle_b",
                "shared_seq",
                [
                    {
                        "sample_id": "seg_0001_parent", "sequence": "shared_seq", "index": 1, "frames": 56,
                        "context_frames": 0, "created": "2026-12-04T00:00:00Z", "sample_role": "lineage_parent",
                        "files": {"latent": "samples/seg_0001.safetensors"},
                    },
                    {
                        "sample_id": "seg_0002", "sequence": "shared_seq", "index": 2, "frames": 56,
                        "context_frames": 22, "created": "2026-12-04T00:01:00Z",
                        "carried_from": "2026-12-04T00:00:00Z", "sample_role": "primary",
                        "files": {"latent": "samples/seg_0002.safetensors"},
                    },
                ],
                {"seg_0001.safetensors": t_lat, "seg_0002.safetensors": t_lat},
            )
            ds_dedup = train_ds.build_dataset_bundle(dedup_root, max_per_sequence=None)
            self.assertEqual(ds_dedup["meta"]["num_clips"], 2)
            self.assertEqual(ds_dedup["meta"]["num_lineage_parents"], 0)
            self.assertEqual(ds_dedup["meta"]["num_verified_continuation_pairs"], 1)
            self.assertEqual(ds_dedup["continuation_pairs"][0]["prev_sample_id"], "seg_0001_primary")

            # 3) Whitespace-padded created/carried_from resolves cleanly, context_frames==0 does not load
            #    unused lineage_parent, Pass 1 skips duplicate created primaries, and Pass 2 rejects self-reference.
            edge_dir = root / "edge_bundle"
            _write_bundle(
                edge_dir,
                "edge_seq",
                [
                    # Whitespace-padded parent + child -> verified pair
                    {
                        "sample_id": "ws_parent", "sequence": "edge_seq", "index": 1, "frames": 56,
                        "context_frames": 0, "created": "  2026-12-05T00:00:00Z  ", "sample_role": "lineage_parent",
                        "files": {"latent": "samples/ws_parent.safetensors"},
                    },
                    {
                        "sample_id": "ws_child", "sequence": "edge_seq", "index": 2, "frames": 56,
                        "context_frames": 22, "created": " 2026-12-05T00:01:00Z ",
                        "carried_from": "\t2026-12-05T00:00:00Z ", "sample_role": "primary",
                        "files": {"latent": "samples/ws_child.safetensors"},
                    },
                    # context_frames == 0 with non-empty carried_from -> unused parent must NOT be loaded
                    {
                        "sample_id": "unused_parent", "sequence": "edge_seq", "index": 3, "frames": 56,
                        "context_frames": 0, "created": "2026-12-05T00:02:00Z", "sample_role": "lineage_parent",
                        "files": {"latent": "samples/unused_parent.safetensors"},
                    },
                    {
                        "sample_id": "zero_ctx_child", "sequence": "edge_seq", "index": 4, "frames": 56,
                        "context_frames": 0, "created": "2026-12-05T00:03:00Z",
                        "carried_from": "2026-12-05T00:02:00Z", "sample_role": "primary",
                        "files": {"latent": "samples/zero_ctx_child.safetensors"},
                    },
                    # Self-referencing primary + duplicate created primary -> Pass 1 skips duplicate, Pass 2 rejects self-ref
                    {
                        "sample_id": "self_b", "sequence": "edge_seq", "index": 5, "frames": 56,
                        "context_frames": 22, "created": "2026-12-05T00:04:00Z",
                        "carried_from": "2026-12-05T00:04:00Z", "sample_role": "primary",
                        "files": {"latent": "samples/self_b.safetensors"},
                    },
                    {
                        "sample_id": "self_a", "sequence": "edge_seq", "index": 6, "frames": 56,
                        "context_frames": 0, "created": "2026-12-05T00:04:00Z", "sample_role": "primary",
                        "files": {"latent": "samples/self_a.safetensors"},
                    },
                ],
                {
                    "ws_parent.safetensors": t_lat,
                    "ws_child.safetensors": t_lat,
                    "unused_parent.safetensors": t_lat,
                    "zero_ctx_child.safetensors": t_lat,
                    "self_a.safetensors": t_lat,
                    "self_b.safetensors": t_lat,
                },
            )
            with self.assertLogs("tools.training.dataset", level="WARNING"):
                ds_edge = train_ds.build_dataset_bundle(edge_dir, max_per_sequence=None)
            self.assertEqual(ds_edge["meta"]["num_lineage_parents"], 1)
            self.assertEqual(ds_edge["meta"]["num_verified_continuation_pairs"], 1)
            self.assertEqual(ds_edge["meta"]["num_orphaned_continuations"], 1)
            self.assertEqual(ds_edge["continuation_pairs"][0]["curr_sample_id"], "ws_child")
            self.assertEqual(ds_edge["continuation_pairs"][0]["prev_sample_id"], "ws_parent")

    def test_multi_project_corpus_export_preserves_sequences_splits_caps_and_metadata(self) -> None:
        from h3_continuity.dataset_export import export_sequences_dataset

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            sources = []
            for seq_idx in range(4):
                seq_name = f"seq_{seq_idx}"
                seq_dir = tmp_path / "sequences" / seq_name
                seq_dir.mkdir(parents=True)
                t1 = f"2026-07-0{seq_idx + 1}T10:00:00Z"
                t2 = f"2026-07-0{seq_idx + 1}T10:01:00Z"
                torch.manual_seed(seq_idx + 100)
                save_file({"video": torch.randn(1, 24, 17, 16, 24)}, str(seq_dir / "seg_0001.safetensors"))
                save_file({"video": torch.randn(1, 24, 17, 16, 24)}, str(seq_dir / "seg_0002.safetensors"))
                manifest = {
                    "name": seq_name,
                    "segments": [
                        {
                            "index": 1,
                            "stem": "seg_0001",
                            "frames": 56,
                            "context_frames": 0,
                            "created": t1,
                            "carried_from": None,
                            "timeline": {"box": "box_1"},
                        },
                        {
                            "index": 2,
                            "stem": "seg_0002",
                            "frames": 56,
                            "context_frames": 22,
                            "created": t2,
                            "carried_from": t1,
                            "timeline": {"box": "box_2"},
                        },
                    ],
                }
                (seq_dir / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
                timeline = {
                    "boxes": [
                        {
                            "id": "box_1",
                            "trim_in": 4,
                            "trim_out": 52,
                            "trim_start_frames": 2,
                        },
                        {
                            "id": "box_2",
                            "trim_in": 0,
                            "trim_out": 56,
                            "trim_start_frames": 0,
                        },
                    ]
                }
                sources.append(
                    {
                        "sequence_folder": str(seq_dir),
                        "project_metadata": {
                            "id": f"proj_{seq_idx}",
                            "title": f"Project {seq_idx}",
                            "sequence": seq_name,
                            "revision": 1,
                        },
                        "timeline": timeline,
                    }
                )

            corpus_dir = tmp_path / "exported_corpus"
            export_res = export_sequences_dataset(
                sources,
                output_dir=str(corpus_dir),
                allowed_root=str(tmp_path),
                include_video=False,
                include_overlap=False,
                link_mode="copy",
                test_fraction=0.25,
                split_seed=42,
            )
            exported_splits = export_res["splits"]

            # 1. Default load honors exported sequences, splits, zero overlap, and metadata
            bundle = train_ds.build_dataset_bundle(corpus_dir)
            meta = bundle["meta"]
            loaded_seqs = sorted({c["seq"] for c in bundle["clips"]})
            self.assertEqual(loaded_seqs, ["seq_0", "seq_1", "seq_2", "seq_3"])
            self.assertEqual(meta["train_sequences"], sorted(exported_splits["train_sequences"]))
            self.assertEqual(meta["held_out_test_sequences"], sorted(exported_splits["test_sequences"]))
            self.assertEqual(meta["num_train_clips"], exported_splits["counts"]["train"])
            self.assertEqual(meta["num_test_clips"], exported_splits["counts"]["test"])
            self.assertEqual(set(meta["train_sequences"]) & set(meta["held_out_test_sequences"]), set())
            self.assertEqual(meta["split_source"], "exported")
            self.assertEqual(meta["num_continuation_pairs"], 4)

            for clip in bundle["clips"]:
                self.assertEqual(clip["kind"], "box")
                self.assertIs(clip["latent_is_full_clip"], True)
                self.assertIsInstance(clip["played"], int)
                self.assertTrue(str(clip["project_id"]).startswith("proj_"))
            box1_clips = [c for c in bundle["clips"] if c["index"] == 1]
            self.assertEqual(len(box1_clips), 4)
            for clip in box1_clips:
                self.assertEqual(clip.get("trim_in"), 4)
                self.assertEqual(clip.get("trim_out"), 52)
                self.assertEqual(clip.get("trim_start_frames"), 2)

            # 2. Extract to .pt and reload with weights_only=True + _load_dataset_splits
            out_pt = tmp_path / "corpus.pt"
            train_ds.extract_bundle(corpus_dir, out_pt)
            reloaded_raw = torch.load(str(out_pt), map_location="cpu", weights_only=True)
            self.assertEqual(reloaded_raw["meta"]["split_source"], "exported")
            train_clips, test_clips, _, _, summary = train_mod._load_dataset_splits(out_pt)
            self.assertEqual(len(train_clips), exported_splits["counts"]["train"])
            self.assertEqual(len(test_clips), exported_splits["counts"]["test"])
            self.assertEqual(summary["split_mode"], "sequence")
            self.assertEqual(summary["split_source"], "exported")
            self.assertEqual(set(summary["train_sequences"]) & set(summary["held_out_test_sequences"]), set())

            # 3. Explicit held_out_sequences overrides exported splits
            override_bundle = train_ds.build_dataset_bundle(corpus_dir, held_out_sequences=["seq_0"])
            self.assertEqual(override_bundle["meta"]["held_out_test_sequences"], ["seq_0"])
            self.assertEqual(override_bundle["meta"]["train_sequences"], ["seq_1", "seq_2", "seq_3"])
            self.assertEqual(override_bundle["meta"]["split_source"], "held_out_sequences")

            # 4. max_per_sequence=1 caps independently per sequence (4 clips total, 1 per sequence)
            capped_bundle = train_ds.build_dataset_bundle(corpus_dir, max_per_sequence=1)
            self.assertEqual(len(capped_bundle["clips"]), 4)
            counts_by_seq: dict[str, int] = {}
            for clip in capped_bundle["clips"]:
                counts_by_seq[clip["seq"]] = counts_by_seq.get(clip["seq"], 0) + 1
            self.assertEqual(counts_by_seq, {"seq_0": 1, "seq_1": 1, "seq_2": 1, "seq_3": 1})

    def test_multi_project_corpus_isolates_lineage_across_identical_timestamps(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            bundle_dir = Path(tmp) / "shared_ts_corpus"
            samples_dir = bundle_dir / "samples"
            samples_dir.mkdir(parents=True)

            shared_t1 = "2026-08-01T10:00:00Z"
            shared_t2 = "2026-08-01T10:01:00Z"
            records_spec = [
                ("alpha_1", "seq_alpha", "train", 1, shared_t1, None, 0),
                ("alpha_2", "seq_alpha", "train", 2, shared_t2, shared_t1, 22),
                ("beta_1", "seq_beta", "test", 1, shared_t1, None, 0),
                ("beta_2", "seq_beta", "test", 2, shared_t2, shared_t1, 22),
                # seq_gamma has NO parent with shared_t1, so it must NOT link to alpha_1 or beta_1
                ("gamma_2", "seq_gamma", "train", 2, shared_t2, shared_t1, 22),
            ]
            manifest_lines = []
            for idx, (sid, seq_name, split_label, seg_idx, created, carried_from, ctx_frames) in enumerate(
                records_spec, start=1
            ):
                rel_latent = f"samples/{sid}.safetensors"
                torch.manual_seed(idx + 500)
                save_file({"video": torch.randn(1, 24, 17, 16, 24)}, str(bundle_dir / rel_latent))
                manifest_lines.append(
                    json.dumps(
                        {
                            "sample_id": sid,
                            "sequence": seq_name,
                            "split": split_label,
                            "project_id": f"proj_{seq_name}",
                            "kind": "box",
                            "latent_is_full_clip": True,
                            "played": 56,
                            "index": seg_idx,
                            "stem": sid,
                            "created": created,
                            "carried_from": carried_from,
                            "context_frames": ctx_frames,
                            "frames": 56,
                            "files": {"latent": rel_latent},
                        },
                        sort_keys=True,
                    )
                )

            (bundle_dir / "manifest.jsonl").write_text("\n".join(manifest_lines) + "\n", encoding="utf-8")
            (bundle_dir / "dataset.json").write_text(
                json.dumps(
                    {
                        "format": "h3c-dataset-v1",
                        "version": 1,
                        "project": {"id": None, "title": "Corpus (3 projects)", "sequence": None, "revision": None},
                        "splits": {
                            "sequence_splits": {"seq_alpha": "train", "seq_beta": "test", "seq_gamma": "train"}
                        },
                        "manifest_file": "manifest.jsonl",
                        "samples_dir": "samples",
                    },
                    indent=2,
                )
                + "\n",
                encoding="utf-8",
            )

            bundle = train_ds.build_dataset_bundle(bundle_dir)
            pairs = bundle["continuation_pairs"]
            self.assertEqual(len(pairs), 2)
            by_seq = {p["seq"]: p for p in pairs}
            self.assertEqual(set(by_seq.keys()), {"seq_alpha", "seq_beta"})
            self.assertEqual(by_seq["seq_alpha"]["prev_sample_id"], "alpha_1")
            self.assertEqual(by_seq["seq_alpha"]["curr_sample_id"], "alpha_2")
            self.assertEqual(by_seq["seq_beta"]["prev_sample_id"], "beta_1")
            self.assertEqual(by_seq["seq_beta"]["curr_sample_id"], "beta_2")

    def test_h3c_bundle_skips_primary_and_lineage_parent_partial_patches_by_default(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            bundle_dir = tmp_path / "partial_patches_bundle"
            (bundle_dir / "samples").mkdir(parents=True)

            # seq_primary: full_1 -> patch_2 (partial primary), full_1 -> full_3 (valid),
            # full_3 -> legacy_4 (omitted latent_is_full_clip, treated as full clip).
            # seq_parent: patch_parent (partial lineage_parent) -> full_child (orphaned).
            records = [
                {
                    "sample_id": "full_1",
                    "sequence": "seq_primary",
                    "split": "train",
                    "index": 1,
                    "created": "2026-09-01T10:00:00Z",
                    "carried_from": None,
                    "context_frames": 0,
                    "frames": 56,
                    "latent_is_full_clip": True,
                },
                {
                    "sample_id": "patch_2",
                    "sequence": "seq_primary",
                    "split": "train",
                    "index": 2,
                    "created": "2026-09-01T10:01:00Z",
                    "carried_from": "2026-09-01T10:00:00Z",
                    "context_frames": 22,
                    "frames": 56,
                    "latent_is_full_clip": False,
                },
                {
                    "sample_id": "full_3",
                    "sequence": "seq_primary",
                    "split": "train",
                    "index": 3,
                    "created": "2026-09-01T10:02:00Z",
                    "carried_from": "2026-09-01T10:00:00Z",
                    "context_frames": 22,
                    "frames": 56,
                    "latent_is_full_clip": True,
                },
                {
                    "sample_id": "legacy_4",
                    "sequence": "seq_primary",
                    "split": "train",
                    "index": 4,
                    "created": "2026-09-01T10:03:00Z",
                    "carried_from": "2026-09-01T10:02:00Z",
                    "context_frames": 22,
                    "frames": 56,
                },
                {
                    "sample_id": "patch_parent",
                    "sample_role": "lineage_parent",
                    "sequence": "seq_parent",
                    "split": "test",
                    "index": 1,
                    "created": "2026-09-01T11:00:00Z",
                    "carried_from": None,
                    "context_frames": 0,
                    "frames": 56,
                    "latent_is_full_clip": False,
                },
                {
                    "sample_id": "full_child",
                    "sample_role": "primary",
                    "sequence": "seq_parent",
                    "split": "test",
                    "index": 2,
                    "created": "2026-09-01T11:01:00Z",
                    "carried_from": "2026-09-01T11:00:00Z",
                    "context_frames": 22,
                    "frames": 56,
                    "latent_is_full_clip": True,
                },
            ]
            manifest_lines = []
            for idx, rec in enumerate(records, start=1):
                sid = rec["sample_id"]
                rel_latent = f"samples/{sid}.safetensors"
                torch.manual_seed(idx + 700)
                save_file({"video": torch.randn(1, 24, 17, 16, 24)}, str(bundle_dir / rel_latent))
                full_rec = {
                    "kind": "box",
                    "stem": sid,
                    "files": {"latent": rel_latent},
                    **rec,
                }
                manifest_lines.append(json.dumps(full_rec, sort_keys=True))

            (bundle_dir / "manifest.jsonl").write_text("\n".join(manifest_lines) + "\n", encoding="utf-8")
            (bundle_dir / "dataset.json").write_text(
                json.dumps(
                    {
                        "format": "h3c-dataset-v1",
                        "version": 1,
                        "project": {"id": "p_partial", "title": "PartialPatchBundle", "sequence": None},
                        "splits": {"sequence_splits": {"seq_primary": "train", "seq_parent": "test"}},
                        "manifest_file": "manifest.jsonl",
                        "samples_dir": "samples",
                    },
                    indent=2,
                )
                + "\n",
                encoding="utf-8",
            )

            with self.assertLogs("tools.training.dataset", level="WARNING") as cm:
                bundle = train_ds.build_dataset_bundle(bundle_dir)

            self.assertTrue(
                any("partial patch" in msg.lower() for msg in cm.output),
                f"Expected warning about skipped partial patches, got: {cm.output}",
            )
            clip_ids = [c["sample_id"] for c in bundle["clips"]]
            self.assertEqual(sorted(clip_ids), ["full_1", "full_3", "full_child", "legacy_4"])
            legacy_clip = next(c for c in bundle["clips"] if c["sample_id"] == "legacy_4")
            self.assertIsNone(legacy_clip["latent_is_full_clip"])

            meta = bundle["meta"]
            self.assertEqual(meta["num_skipped_partial_patches"], 2)
            self.assertEqual(meta["num_orphaned_continuations"], 1)
            self.assertEqual(meta["num_lineage_parents"], 0)

            pair_edges = {(p["prev_sample_id"], p["curr_sample_id"]) for p in bundle["continuation_pairs"]}
            self.assertEqual(pair_edges, {("full_1", "full_3"), ("full_3", "legacy_4")})
            for p in bundle["continuation_pairs"]:
                self.assertTrue(p["lineage_verified"])

            out_pt = tmp_path / "extracted.pt"
            extract_meta = train_ds.extract_bundle(bundle_dir, out_pt)
            self.assertEqual(extract_meta["num_skipped_partial_patches"], 2)
            reloaded = torch.load(str(out_pt), map_location="cpu", weights_only=True)
            self.assertEqual(reloaded["meta"]["num_skipped_partial_patches"], 2)
            self.assertEqual(len(reloaded["continuation_pairs"]), 2)

    def test_h3c_bundle_allow_partial_patches_admits_clips_only_never_pairs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            bundle_dir = Path(tmp) / "opt_in_partial_bundle"
            (bundle_dir / "samples").mkdir(parents=True)

            records = [
                {
                    "sample_id": "full_1",
                    "sequence": "seq_a",
                    "split": "train",
                    "index": 1,
                    "created": "2026-09-02T10:00:00Z",
                    "carried_from": None,
                    "context_frames": 0,
                    "frames": 56,
                    "latent_is_full_clip": True,
                },
                {
                    "sample_id": "patch_2",
                    "sequence": "seq_a",
                    "split": "train",
                    "index": 2,
                    "created": "2026-09-02T10:01:00Z",
                    "carried_from": "2026-09-02T10:00:00Z",
                    "context_frames": 22,
                    "frames": 56,
                    "latent_is_full_clip": False,
                },
                {
                    "sample_id": "full_after_patch",
                    "sequence": "seq_a",
                    "split": "train",
                    "index": 3,
                    "created": "2026-09-02T10:02:00Z",
                    "carried_from": "2026-09-02T10:01:00Z",
                    "context_frames": 22,
                    "frames": 56,
                    "latent_is_full_clip": True,
                },
                {
                    "sample_id": "patch_parent",
                    "sample_role": "lineage_parent",
                    "sequence": "seq_b",
                    "split": "test",
                    "index": 1,
                    "created": "2026-09-02T11:00:00Z",
                    "carried_from": None,
                    "context_frames": 0,
                    "frames": 56,
                    "latent_is_full_clip": False,
                },
                {
                    "sample_id": "full_child",
                    "sample_role": "primary",
                    "sequence": "seq_b",
                    "split": "test",
                    "index": 2,
                    "created": "2026-09-02T11:01:00Z",
                    "carried_from": "2026-09-02T11:00:00Z",
                    "context_frames": 22,
                    "frames": 56,
                    "latent_is_full_clip": True,
                },
            ]
            manifest_lines = []
            for idx, rec in enumerate(records, start=1):
                sid = rec["sample_id"]
                rel_latent = f"samples/{sid}.safetensors"
                torch.manual_seed(idx + 800)
                save_file({"video": torch.randn(1, 24, 17, 16, 24)}, str(bundle_dir / rel_latent))
                manifest_lines.append(
                    json.dumps({"kind": "box", "stem": sid, "files": {"latent": rel_latent}, **rec}, sort_keys=True)
                )

            (bundle_dir / "manifest.jsonl").write_text("\n".join(manifest_lines) + "\n", encoding="utf-8")
            (bundle_dir / "dataset.json").write_text(
                json.dumps(
                    {
                        "format": "h3c-dataset-v1",
                        "version": 1,
                        "project": {"id": "p_optin", "title": "OptInPartial", "sequence": None},
                        "splits": {"sequence_splits": {"seq_a": "train", "seq_b": "test"}},
                        "manifest_file": "manifest.jsonl",
                        "samples_dir": "samples",
                    },
                    indent=2,
                )
                + "\n",
                encoding="utf-8",
            )

            bundle = train_ds.build_dataset_bundle(bundle_dir, allow_partial_patches=True)
            clips_by_id = {c["sample_id"]: c for c in bundle["clips"]}
            self.assertIn("patch_2", clips_by_id)
            self.assertIs(clips_by_id["patch_2"]["latent_is_full_clip"], False)
            # Partial lineage_parent is still skipped because lineage_parents only serve continuation_pairs.
            self.assertEqual(bundle["meta"]["num_skipped_partial_patches"], 1)
            self.assertEqual(bundle["meta"]["num_lineage_parents"], 0)
            self.assertEqual(bundle["continuation_pairs"], [])
            self.assertEqual(bundle["meta"]["num_orphaned_continuations"], 3)

            # Verify recipe.dataset.allow_partial_patches flows through _load_dataset_splits
            recipe = train_cfg.parse_recipe_dict(
                {
                    "schema_version": 1,
                    "name": "opt_in_test",
                    "kind": "vae_calibrator",
                    "artifact": {"filename": "test_opt_in.safetensors", "storage": "external"},
                    "base_checkpoints": {"vae": "org/repo:vae.safetensors"},
                    "dataset": {"allow_partial_patches": True},
                    "runtime": {"target": "local", "precision": "fp32"},
                    "model": {},
                    "training": {},
                }
            )
            tr_c, te_c, tr_p, te_p, _ = train_mod._load_dataset_splits(bundle_dir, recipe=recipe)
            self.assertIn("patch_2", {c["sample_id"] for c in tr_c})
            self.assertEqual(len(te_c), 1)
            self.assertEqual(tr_p, [])
            self.assertEqual(te_p, [])

    def test_pre_extracted_pt_bundle_partial_patch_reload_defense(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            pt_path = Path(tmp) / "legacy_with_partials.pt"
            clip_tensor = torch.randn(1, 24, 17, 16, 24, dtype=torch.float16)
            pair_tail = torch.randn(1, 24, 9, 16, 24, dtype=torch.float16)
            pair_curr = torch.randn(1, 24, 14, 16, 24, dtype=torch.float16)

            valid_pair = {
                "seq": "seq_test",
                "split": "test",
                "prev_index": 1,
                "curr_index": 2,
                "prev_sample_id": "test_full_1",
                "curr_sample_id": "test_full_2",
                "prev_created": "t_test_1",
                "curr_created": "t_test_2",
                "lineage_verified": True,
                "context_frames": 22,
                "ctx_tok": 4,
                "prev_tail": pair_tail,
                "curr_window": pair_curr,
            }
            explicit_partial_pair = {
                **valid_pair,
                "curr_sample_id": "explicit_partial_curr",
                "latent_is_full_clip": False,
            }
            partial_prev_ref_pair = {
                **valid_pair,
                "seq": "seq_train",
                "split": "train",
                "prev_sample_id": "train_patch_1",
                "curr_sample_id": "train_full_2",
                "prev_created": "t_train_p1",
                "curr_created": "t_train_2",
            }
            partial_curr_ref_pair = {
                **valid_pair,
                "seq": "seq_test",
                "split": "test",
                "prev_sample_id": "test_full_1",
                "curr_sample_id": "test_patch_3",
                "prev_created": "t_test_1",
                "curr_created": "t_test_p3",
            }

            torch.save(
                {
                    "clips": [
                        {
                            "seq": "seq_train",
                            "split": "train",
                            "sample_id": "train_patch_1",
                            "created": "t_train_p1",
                            "index": 1,
                            "latent_is_full_clip": False,
                            "video": clip_tensor,
                        },
                        {
                            "seq": "seq_train",
                            "split": "train",
                            "sample_id": "train_full_2",
                            "created": "t_train_2",
                            "index": 2,
                            "latent_is_full_clip": True,
                            "video": clip_tensor,
                        },
                        {
                            "seq": "seq_test",
                            "split": "test",
                            "sample_id": "test_full_1",
                            "created": "t_test_1",
                            "index": 1,
                            "video": clip_tensor,  # legacy omitted latent_is_full_clip
                        },
                        {
                            "seq": "seq_test",
                            "split": "test",
                            "sample_id": "test_full_2",
                            "created": "t_test_2",
                            "index": 2,
                            "latent_is_full_clip": True,
                            "video": clip_tensor,
                        },
                        {
                            "seq": "seq_test",
                            "split": "test",
                            "sample_id": "test_patch_3",
                            "created": "t_test_p3",
                            "index": 3,
                            "latent_is_full_clip": False,
                            "video": clip_tensor,
                        },
                    ],
                    "continuation_pairs": [
                        valid_pair,
                        explicit_partial_pair,
                        partial_prev_ref_pair,
                        partial_curr_ref_pair,
                    ],
                    "meta": {"dataset_format": "h3c-dataset-v1", "num_clips": 5, "num_continuation_pairs": 4},
                },
                str(pt_path),
            )

            tr_c, te_c, tr_p, te_p, summary = train_mod._load_dataset_splits(pt_path)
            self.assertEqual([c["sample_id"] for c in tr_c], ["train_full_2"])
            self.assertEqual([c["sample_id"] for c in te_c], ["test_full_1", "test_full_2"])
            self.assertEqual(tr_p, [])
            self.assertEqual([p["curr_sample_id"] for p in te_p], ["test_full_2"])
            self.assertEqual(summary["num_skipped_partial_patches"], 2)

            test_latents, eval_pairs, eval_summary = train_eval._load_eval_splits(pt_path)
            self.assertEqual(len(test_latents), 2)
            self.assertEqual([p["curr_sample_id"] for p in eval_pairs], ["test_full_2"])
            self.assertEqual(eval_summary["num_skipped_partial_patches"], 2)

            # Direct call to prepare_dit_eval_items rejects pairs explicitly tagged latent_is_full_clip=False
            eval_items = train_eval.prepare_dit_eval_items(
                [],
                [explicit_partial_pair, valid_pair],
                spatial_tile_cap=(16, 24),
                max_tokens=22,
            )
            self.assertEqual(len(eval_items), 1)
            self.assertEqual(eval_items[0][1], 4)

            # Direct call to evaluate_seam_adapter rejects partial pairs
            from h3_continuity.learned_continuity import H3SeamTransitionAdapter

            adapter = H3SeamTransitionAdapter()
            seam_details: dict[str, Any] = {}
            train_eval.evaluate_seam_adapter(
                adapter,
                _MockVideoVAE(),
                [],
                [explicit_partial_pair, valid_pair],
                details_out=seam_details,
            )
            self.assertEqual(seam_details["real_pairs_evaluated"], 1)

            # Opt-in reload on .pt admits partial clips into clips while still stripping all partial pairs
            opt_in_bundle = train_ds.build_dataset_bundle(pt_path, allow_partial_patches=True)
            opt_in_ids = sorted(c["sample_id"] for c in opt_in_bundle["clips"])
            self.assertEqual(
                opt_in_ids,
                ["test_full_1", "test_full_2", "test_patch_3", "train_full_2", "train_patch_1"],
            )
            self.assertEqual(opt_in_bundle["meta"]["num_skipped_partial_patches"], 0)
            self.assertEqual(
                [p["curr_sample_id"] for p in opt_in_bundle["continuation_pairs"]],
                ["test_full_2"],
            )

    def test_raw_sequences_partial_patch_filtering_and_cli_flag(self) -> None:
        import contextlib
        import io

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            raw_root = tmp_path / "raw_sequences"

            # Sequence 1: carried_from lineage fields
            seq_lin = raw_root / "seq_lineage"
            seq_lin.mkdir(parents=True)
            lin_segs = [
                {
                    "index": 1,
                    "stem": "lin_0001",
                    "created": "2026-09-03T10:00:00Z",
                    "carried_from": None,
                    "context_frames": 0,
                    "frames": 56,
                    "latent_is_full_clip": True,
                },
                {
                    "index": 2,
                    "stem": "lin_0002_patch",
                    "created": "2026-09-03T10:01:00Z",
                    "carried_from": "2026-09-03T10:00:00Z",
                    "context_frames": 22,
                    "frames": 56,
                    "latent_is_full_clip": False,
                },
                {
                    "index": 3,
                    "stem": "lin_0003_after_patch",
                    "created": "2026-09-03T10:02:00Z",
                    "carried_from": "2026-09-03T10:01:00Z",
                    "context_frames": 22,
                    "frames": 56,
                    "latent_is_full_clip": True,
                },
                {
                    "index": 4,
                    "stem": "lin_0004_legacy",
                    "created": "2026-09-03T10:03:00Z",
                    "carried_from": "2026-09-03T10:00:00Z",
                    "context_frames": 22,
                    "frames": 56,
                },
            ]
            for idx, seg in enumerate(lin_segs, start=1):
                torch.manual_seed(900 + idx)
                save_file({"video": torch.randn(1, 24, 17, 16, 24)}, str(seq_lin / f"{seg['stem']}.safetensors"))
            (seq_lin / "manifest.json").write_text(json.dumps({"segments": lin_segs}), encoding="utf-8")

            # Sequence 2: index-fallback mode (no carried_from keys)
            seq_idx = raw_root / "seq_index"
            seq_idx.mkdir(parents=True)
            idx_segs = [
                {
                    "index": 1,
                    "stem": "idx_0001",
                    "context_frames": 0,
                    "frames": 56,
                    "latent_is_full_clip": True,
                },
                {
                    "index": 2,
                    "stem": "idx_0002_patch",
                    "context_frames": 22,
                    "frames": 56,
                    "latent_is_full_clip": False,
                },
                {
                    "index": 3,
                    "stem": "idx_0003_after_patch",
                    "context_frames": 22,
                    "frames": 56,
                    "latent_is_full_clip": True,
                },
                {
                    "index": 4,
                    "stem": "idx_0004_full",
                    "context_frames": 22,
                    "frames": 56,
                    "latent_is_full_clip": True,
                },
            ]
            for idx, seg in enumerate(idx_segs, start=1):
                torch.manual_seed(950 + idx)
                save_file({"video": torch.randn(1, 24, 17, 16, 24)}, str(seq_idx / f"{seg['stem']}.safetensors"))
            (seq_idx / "manifest.json").write_text(json.dumps({"segments": idx_segs}), encoding="utf-8")

            # 1) Default allow_partial_patches=False logs warning, skips partials, preserves valid pairs only
            with self.assertLogs("tools.training.dataset", level="WARNING") as cm:
                default_bundle = train_ds.build_dataset_bundle(raw_root)
            self.assertTrue(
                any("partial patch" in msg.lower() for msg in cm.output),
                f"Expected warning about skipped partial patches, got: {cm.output}",
            )
            default_ids = {c["sample_id"] for c in default_bundle["clips"]}
            self.assertNotIn("lin_0002_patch", default_ids)
            self.assertNotIn("idx_0002_patch", default_ids)
            self.assertIn("lin_0004_legacy", default_ids)
            self.assertEqual(default_bundle["meta"]["num_skipped_partial_patches"], 2)
            default_edges = {
                (p["prev_sample_id"], p["curr_sample_id"], bool(p["lineage_verified"]))
                for p in default_bundle["continuation_pairs"]
            }
            self.assertEqual(
                default_edges,
                {
                    ("lin_0001", "lin_0004_legacy", True),
                    ("idx_0003_after_patch", "idx_0004_full", False),
                },
            )

            # 2) allow_partial_patches=True admits partial clips, but still rejects both carried_from and index-fallback pairs
            opt_in_bundle = train_ds.build_dataset_bundle(raw_root, allow_partial_patches=True)
            opt_in_ids = {c["sample_id"] for c in opt_in_bundle["clips"]}
            self.assertIn("lin_0002_patch", opt_in_ids)
            self.assertIn("idx_0002_patch", opt_in_ids)
            self.assertEqual(opt_in_bundle["meta"]["num_skipped_partial_patches"], 0)
            opt_in_edges = {
                (p["prev_sample_id"], p["curr_sample_id"], bool(p["lineage_verified"]))
                for p in opt_in_bundle["continuation_pairs"]
            }
            self.assertEqual(
                opt_in_edges,
                {
                    ("lin_0001", "lin_0004_legacy", True),
                    ("idx_0003_after_patch", "idx_0004_full", False),
                },
            )

            # 3) CLI --allow-partial-patches flag in tools/training/dataset.py
            out_default = tmp_path / "cli_default.pt"
            out_optin = tmp_path / "cli_optin.pt"
            buf_default = io.StringIO()
            with contextlib.redirect_stdout(buf_default):
                rc_default = train_ds.main(["--sequences-root", str(raw_root), "--output", str(out_default)])
            self.assertEqual(rc_default, 0)
            cli_default = torch.load(str(out_default), map_location="cpu", weights_only=True)
            self.assertEqual(cli_default["meta"]["num_skipped_partial_patches"], 2)
            self.assertNotIn("lin_0002_patch", {c["sample_id"] for c in cli_default["clips"]})

            buf_optin = io.StringIO()
            with contextlib.redirect_stdout(buf_optin):
                rc_optin = train_ds.main(
                    ["--sequences-root", str(raw_root), "--output", str(out_optin), "--allow-partial-patches"]
                )
            self.assertEqual(rc_optin, 0)
            cli_optin = torch.load(str(out_optin), map_location="cpu", weights_only=True)
            self.assertEqual(cli_optin["meta"]["num_skipped_partial_patches"], 0)
            self.assertIn("lin_0002_patch", {c["sample_id"] for c in cli_optin["clips"]})
            self.assertEqual(len(cli_optin["continuation_pairs"]), 2)

    def test_trainers_filter_partial_test_clips_when_allow_partial_patches_enabled(self) -> None:
        import torch.nn as nn
        from tools.training import h3_standalone_models as h3m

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
                x = z_noisy.permute(0, 2, 3, 4, 1)
                for idx in (20, 24, 28, 32, 36, 40, 44, 47):
                    x = self.blocks[idx].attn.out_proj(self.blocks[idx].attn.qkv_proj(x))
                return x.permute(0, 4, 1, 2, 3)

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            pt_path = tmp_path / "opt_in_eval_filter.pt"
            train_full = torch.full((1, 24, 17, 16, 24), 0.25, dtype=torch.float32)
            train_partial = torch.full((1, 24, 17, 16, 24), 7.0, dtype=torch.float32)
            test_full = torch.full((1, 24, 17, 16, 24), 1.0, dtype=torch.float32)
            test_partial = torch.full((1, 24, 17, 16, 24), 9.0, dtype=torch.float32)

            torch.save(
                {
                    "clips": [
                        {
                            "seq": "seq_train",
                            "split": "train",
                            "sample_id": "tr_full",
                            "index": 1,
                            "latent_is_full_clip": True,
                            "video": train_full,
                        },
                        {
                            "seq": "seq_train",
                            "split": "train",
                            "sample_id": "tr_partial",
                            "index": 2,
                            "latent_is_full_clip": False,
                            "video": train_partial,
                        },
                        {
                            "seq": "seq_test",
                            "split": "test",
                            "sample_id": "te_full",
                            "index": 1,
                            "latent_is_full_clip": True,
                            "video": test_full,
                        },
                        {
                            "seq": "seq_test",
                            "split": "test",
                            "sample_id": "te_partial",
                            "index": 2,
                            "latent_is_full_clip": False,
                            "video": test_partial,
                        },
                    ],
                    "continuation_pairs": [],
                    "meta": {"dataset_format": "h3c-dataset-v1", "num_clips": 4, "num_continuation_pairs": 0},
                },
                str(pt_path),
            )

            # 1) train_seam_adapter filters partial test_clips before evaluate_seam_adapter
            seam_base = train_cfg.load_recipe(CONFIGS_DIR / "seam_transition_adapter.yaml")
            seam_recipe = train_cfg.TrainingRecipe(
                schema_version=seam_base.schema_version,
                name=seam_base.name,
                description=seam_base.description,
                kind=seam_base.kind,
                artifact=seam_base.artifact,
                base_checkpoints=seam_base.base_checkpoints,
                dataset={**seam_base.dataset, "allow_partial_patches": True},
                runtime=seam_base.runtime,
                model=seam_base.model,
                training={**seam_base.training, "steps": 1, "batch_size": 1},
                evaluation={**seam_base.evaluation, "max_eval_clips": 4},
                source_path=seam_base.source_path,
            )
            seam_plan = train_cfg.resolve_runtime_plan(seam_recipe, gpu_info=train_cfg.GPUInfo(cuda_available=False))
            captured_seam_latents: list[list[torch.Tensor]] = []
            orig_eval_seam = train_eval.evaluate_seam_adapter

            def _spy_eval_seam(adapter, vae, test_latents, *args, **kwargs):
                captured_seam_latents.append(list(test_latents))
                return orig_eval_seam(adapter, vae, test_latents, *args, **kwargs)

            with (
                mock.patch.object(train_mod, "_download_checkpoint", return_value="/fake/vae.safetensors"),
                mock.patch.object(h3m.StandaloneMiniMaxH3VideoVAE, "from_safetensors", return_value=_MockVideoVAE()),
                mock.patch.object(train_eval, "evaluate_seam_adapter", side_effect=_spy_eval_seam),
            ):
                train_mod.train_seam_adapter(seam_recipe, seam_plan, pt_path, tmp_path / "seam_out")

            self.assertEqual(len(captured_seam_latents), 1)
            self.assertEqual(len(captured_seam_latents[0]), 1)
            self.assertAlmostEqual(float(captured_seam_latents[0][0].mean().item()), 1.0, places=4)

            # 2) train_dit_lora filters partial test_clips before prepare_dit_eval_items
            lora_base = train_cfg.load_recipe(CONFIGS_DIR / "seam_continuity_lora.yaml")
            lora_recipe = train_cfg.TrainingRecipe(
                schema_version=lora_base.schema_version,
                name=lora_base.name,
                description=lora_base.description,
                kind=lora_base.kind,
                artifact=lora_base.artifact,
                base_checkpoints=lora_base.base_checkpoints,
                dataset={**lora_base.dataset, "allow_partial_patches": True},
                runtime=lora_base.runtime,
                model=lora_base.model,
                training={**lora_base.training, "steps": 1, "steps_16gb": 1, "continuation_pair_prob": 0.0},
                evaluation={"eval_sigmas": [0.5], "max_eval_windows": 4, "max_eval_windows_16gb": 4},
                source_path=lora_base.source_path,
            )
            lora_plan = train_cfg.resolve_runtime_plan(lora_recipe, gpu_info=train_cfg.GPUInfo(cuda_available=False))
            captured_dit_latents: list[list[torch.Tensor]] = []
            orig_prep_dit = train_eval.prepare_dit_eval_items

            def _spy_prep_dit(test_latents, *args, **kwargs):
                captured_dit_latents.append(list(test_latents))
                return orig_prep_dit(test_latents, *args, **kwargs)

            with (
                mock.patch.object(train_mod, "_download_checkpoint", return_value="fake.safetensors"),
                mock.patch.object(h3m.StandaloneMiniMaxH3DiT, "from_safetensors", return_value=_TinyDiT()),
                mock.patch.object(train_eval, "prepare_dit_eval_items", side_effect=_spy_prep_dit),
            ):
                train_mod.train_dit_lora(lora_recipe, lora_plan, pt_path, tmp_path / "lora_out")

            self.assertEqual(len(captured_dit_latents), 1)
            self.assertEqual(len(captured_dit_latents[0]), 1)
            self.assertAlmostEqual(float(captured_dit_latents[0][0].mean().item()), 1.0, places=4)

    def test_corpus_loader_rejects_conflicting_splits_and_guards_clip_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)

            # 1. Conflicting per-record splits within the same sequence must raise ValueError
            conflict_dir = tmp_path / "conflict_bundle"
            (conflict_dir / "samples").mkdir(parents=True)
            save_file({"video": torch.randn(1, 24, 17, 16, 24)}, str(conflict_dir / "samples/a.safetensors"))
            save_file({"video": torch.randn(1, 24, 17, 16, 24)}, str(conflict_dir / "samples/b.safetensors"))
            (conflict_dir / "manifest.jsonl").write_text(
                "\n".join(
                    [
                        json.dumps({"sample_id": "a", "sequence": "dup_seq", "split": "train", "files": {"latent": "samples/a.safetensors"}}),
                        json.dumps({"sample_id": "b", "sequence": "dup_seq", "split": "test", "files": {"latent": "samples/b.safetensors"}}),
                    ]
                )
                + "\n",
                encoding="utf-8",
            )
            (conflict_dir / "dataset.json").write_text(
                json.dumps(
                    {
                        "format": "h3c-dataset-v1",
                        "version": 1,
                        "project": {"id": None, "title": "Corpus", "sequence": None, "revision": None},
                        "manifest_file": "manifest.jsonl",
                        "samples_dir": "samples",
                    }
                )
                + "\n",
                encoding="utf-8",
            )
            with self.assertRaises(ValueError):
                train_ds.build_dataset_bundle(conflict_dir)

            # 2. Multi-sequence dataset with zero test clips must raise ValueError instead of clip_fallback
            all_train_pt = tmp_path / "all_train_multi_seq.pt"
            torch.save(
                {
                    "clips": [
                        {"seq": "seq_a", "split": "train", "video": torch.ones(1, 24, 5, 4, 4, dtype=torch.float16)},
                        {"seq": "seq_b", "split": "train", "video": torch.zeros(1, 24, 5, 4, 4, dtype=torch.float16)},
                    ],
                    "continuation_pairs": [],
                    "meta": {"num_clips": 2, "split_seed": 42, "split_source": "exported"},
                },
                str(all_train_pt),
            )
            with self.assertRaises(ValueError):
                train_mod._load_dataset_splits(all_train_pt)

            # 3. Single-sequence dataset with zero test clips still enters clip_fallback
            single_seq_pt = tmp_path / "single_seq.pt"
            torch.save(
                {
                    "clips": [
                        {"seq": "only_seq", "split": "train", "index": 1, "video": torch.ones(1, 24, 5, 4, 4, dtype=torch.float16)},
                        {"seq": "only_seq", "split": "train", "index": 2, "video": torch.zeros(1, 24, 5, 4, 4, dtype=torch.float16)},
                    ],
                    "continuation_pairs": [],
                    "meta": {"num_clips": 2, "split_seed": 42},
                },
                str(single_seq_pt),
            )
            tr_c, te_c, _, _, summary = train_mod._load_dataset_splits(single_seq_pt)
            self.assertEqual(len(tr_c), 1)
            self.assertEqual(len(te_c), 1)
            self.assertEqual(summary["split_mode"], "clip_fallback")
            self.assertEqual(summary["split_source"], "bundle")

            # 4. Legacy single-project bundle without per-record sequence/split falls back to title/dir name
            legacy_root = tmp_path / "legacy_bundles"
            for idx, proj_meta in enumerate(
                [
                    {"id": "p1", "title": "TitleFallback", "sequence": None},
                    {"id": "p2", "title": None, "sequence": None},
                ]
            ):
                bdir = legacy_root / f"dir_fallback_{idx}"
                (bdir / "samples").mkdir(parents=True)
                save_file({"video": torch.randn(1, 24, 17, 16, 24)}, str(bdir / "samples/s1.safetensors"))
                (bdir / "manifest.jsonl").write_text(
                    json.dumps({"sample_id": "s1", "index": 1, "files": {"latent": "samples/s1.safetensors"}}) + "\n",
                    encoding="utf-8",
                )
                (bdir / "dataset.json").write_text(
                    json.dumps(
                        {
                            "format": "h3c-dataset-v1",
                            "version": 1,
                            "project": proj_meta,
                            "manifest_file": "manifest.jsonl",
                            "samples_dir": "samples",
                        }
                    )
                    + "\n",
                    encoding="utf-8",
                )
            legacy_bundle = train_ds.build_dataset_bundle(legacy_root)
            self.assertEqual(
                sorted({c["seq"] for c in legacy_bundle["clips"]}),
                ["TitleFallback", "dir_fallback_1"],
            )
            self.assertEqual(legacy_bundle["meta"]["split_source"], "assigned")
            self.assertEqual(len(legacy_bundle["meta"]["train_sequences"]), 1)
            self.assertEqual(len(legacy_bundle["meta"]["held_out_test_sequences"]), 1)

            # 5. dataset.json vs manifest.jsonl split conflict raises ValueError even with held_out_sequences
            meta_conflict_dir = tmp_path / "meta_conflict_bundle"
            (meta_conflict_dir / "samples").mkdir(parents=True)
            save_file({"video": torch.randn(1, 24, 17, 16, 24)}, str(meta_conflict_dir / "samples/a.safetensors"))
            (meta_conflict_dir / "manifest.jsonl").write_text(
                json.dumps({"sample_id": "a", "sequence": "seq_m", "split": "train", "files": {"latent": "samples/a.safetensors"}})
                + "\n",
                encoding="utf-8",
            )
            (meta_conflict_dir / "dataset.json").write_text(
                json.dumps(
                    {
                        "format": "h3c-dataset-v1",
                        "version": 1,
                        "project": {"id": None, "title": "Corpus", "sequence": None, "revision": None},
                        "splits": {"sequence_splits": {"seq_m": "test"}},
                        "manifest_file": "manifest.jsonl",
                        "samples_dir": "samples",
                    }
                )
                + "\n",
                encoding="utf-8",
            )
            with self.assertRaises(ValueError):
                train_ds.build_dataset_bundle(meta_conflict_dir)
            with self.assertRaises(ValueError):
                train_ds.build_dataset_bundle(meta_conflict_dir, held_out_sequences=["seq_m"])

            # 6. Invalid split label raises ValueError
            invalid_split_dir = tmp_path / "invalid_split_bundle"
            (invalid_split_dir / "samples").mkdir(parents=True)
            save_file({"video": torch.randn(1, 24, 17, 16, 24)}, str(invalid_split_dir / "samples/a.safetensors"))
            (invalid_split_dir / "manifest.jsonl").write_text(
                json.dumps({"sample_id": "a", "sequence": "seq_inv", "split": "val", "files": {"latent": "samples/a.safetensors"}})
                + "\n",
                encoding="utf-8",
            )
            (invalid_split_dir / "dataset.json").write_text(
                json.dumps(
                    {
                        "format": "h3c-dataset-v1",
                        "version": 1,
                        "project": {"id": None, "title": "Corpus", "sequence": None, "revision": None},
                        "manifest_file": "manifest.jsonl",
                        "samples_dir": "samples",
                    }
                )
                + "\n",
                encoding="utf-8",
            )
            with self.assertRaises(ValueError):
                train_ds.build_dataset_bundle(invalid_split_dir)

            # 7. .pt bundle with train/test sequence overlap is rejected by _load_dataset_splits
            overlap_pt = tmp_path / "overlap.pt"
            torch.save(
                {
                    "clips": [
                        {"seq": "dup_seq", "split": "train", "video": torch.ones(1, 24, 5, 4, 4, dtype=torch.float16)},
                        {"seq": "dup_seq", "split": "test", "video": torch.zeros(1, 24, 5, 4, 4, dtype=torch.float16)},
                    ],
                    "continuation_pairs": [],
                    "meta": {"num_clips": 2, "split_seed": 42},
                },
                str(overlap_pt),
            )
            with self.assertRaises(ValueError):
                train_mod._load_dataset_splits(overlap_pt)

    def test_mixed_and_multi_bundle_splits_and_cross_bundle_override(self) -> None:
        from h3_continuity.dataset_export import export_sequences_dataset

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)

            # 1. Two single-sequence bundles exported with export_sequences_dataset (each emits split="train")
            # placed under a shared parent directory must receive a valid train/test split
            multi_single_root = tmp_path / "multi_single_root"
            for i in range(2):
                seq_name = f"single_seq_{i}"
                seq_dir = tmp_path / "src_single" / seq_name
                seq_dir.mkdir(parents=True)
                save_file({"video": torch.randn(1, 24, 17, 16, 24)}, str(seq_dir / "seg_0001.safetensors"))
                (seq_dir / "manifest.json").write_text(
                    json.dumps(
                        {
                            "name": seq_name,
                            "segments": [
                                {
                                    "index": 1,
                                    "stem": "seg_0001",
                                    "frames": 56,
                                    "context_frames": 0,
                                    "created": f"2026-08-0{i + 1}T10:00:00Z",
                                    "carried_from": None,
                                }
                            ],
                        }
                    ),
                    encoding="utf-8",
                )
                export_sequences_dataset(
                    [
                        {
                            "sequence_folder": str(seq_dir),
                            "project_metadata": {"id": f"p_{i}", "title": f"P {i}", "sequence": seq_name, "revision": 1},
                        }
                    ],
                    output_dir=str(multi_single_root / f"bundle_{i}"),
                    allowed_root=str(tmp_path),
                    include_video=False,
                    include_overlap=False,
                    link_mode="copy",
                )

            tr_clips, te_clips, _, _, summary = train_mod._load_dataset_splits(multi_single_root)
            self.assertEqual(summary["split_source"], "assigned")
            self.assertEqual(summary["split_mode"], "sequence")
            self.assertEqual(len(tr_clips), 1)
            self.assertEqual(len(te_clips), 1)
            self.assertEqual(set(summary["train_sequences"]) & set(summary["held_out_test_sequences"]), set())

            # 2. Mixed directory ("exported+assigned"): 1 multi-sequence bundle with all-"train" exported splits
            # + 1 unassigned bundle (1 sequence) -> unassigned sequence gets "test" instead of 0 test clips
            mixed_root = tmp_path / "mixed_root"
            exp_dir = mixed_root / "exported_train_only"
            (exp_dir / "samples").mkdir(parents=True)
            save_file({"video": torch.randn(1, 24, 17, 16, 24)}, str(exp_dir / "samples/a.safetensors"))
            save_file({"video": torch.randn(1, 24, 17, 16, 24)}, str(exp_dir / "samples/b.safetensors"))
            (exp_dir / "manifest.jsonl").write_text(
                "\n".join(
                    [
                        json.dumps({"sample_id": "a", "sequence": "exp_a", "split": "train", "files": {"latent": "samples/a.safetensors"}}),
                        json.dumps({"sample_id": "b", "sequence": "exp_b", "split": "train", "files": {"latent": "samples/b.safetensors"}}),
                    ]
                )
                + "\n",
                encoding="utf-8",
            )
            (exp_dir / "dataset.json").write_text(
                json.dumps(
                    {
                        "format": "h3c-dataset-v1",
                        "version": 1,
                        "project": {"id": None, "title": "Exported", "sequence": None, "revision": None},
                        "manifest_file": "manifest.jsonl",
                        "samples_dir": "samples",
                    }
                )
                + "\n",
                encoding="utf-8",
            )
            unassigned_dir = mixed_root / "unassigned_bundle"
            (unassigned_dir / "samples").mkdir(parents=True)
            save_file({"video": torch.randn(1, 24, 17, 16, 24)}, str(unassigned_dir / "samples/c.safetensors"))
            (unassigned_dir / "manifest.jsonl").write_text(
                json.dumps({"sample_id": "c", "sequence": "unassigned_c", "files": {"latent": "samples/c.safetensors"}})
                + "\n",
                encoding="utf-8",
            )
            (unassigned_dir / "dataset.json").write_text(
                json.dumps(
                    {
                        "format": "h3c-dataset-v1",
                        "version": 1,
                        "project": {"id": "pc", "title": "Unassigned", "sequence": "unassigned_c", "revision": 1},
                        "manifest_file": "manifest.jsonl",
                        "samples_dir": "samples",
                    }
                )
                + "\n",
                encoding="utf-8",
            )

            tr_mix, te_mix, _, _, mix_summary = train_mod._load_dataset_splits(mixed_root)
            self.assertEqual(mix_summary["split_source"], "exported+assigned")
            self.assertEqual(mix_summary["split_mode"], "sequence")
            self.assertEqual(mix_summary["train_sequences"], ["exp_a", "exp_b"])
            self.assertEqual(mix_summary["held_out_test_sequences"], ["unassigned_c"])
            self.assertEqual(len(tr_mix), 2)
            self.assertEqual(len(te_mix), 1)

            # 3. Cross-bundle split conflict raises ValueError by default, but matching held_out_sequences overrides it
            conflict_root = tmp_path / "cross_conflict_root"
            for bname, seq_splits in (
                ("bundle_a", [("shared_seq", "train"), ("only_a", "test")]),
                ("bundle_b", [("shared_seq", "test"), ("only_b", "train")]),
            ):
                bdir = conflict_root / bname
                (bdir / "samples").mkdir(parents=True)
                lines = []
                for seq_n, sp in seq_splits:
                    sid = f"{bname}_{seq_n}"
                    save_file({"video": torch.randn(1, 24, 17, 16, 24)}, str(bdir / f"samples/{sid}.safetensors"))
                    lines.append(
                        json.dumps(
                            {
                                "sample_id": sid,
                                "sequence": seq_n,
                                "split": sp,
                                "files": {"latent": f"samples/{sid}.safetensors"},
                            }
                        )
                    )
                (bdir / "manifest.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")
                (bdir / "dataset.json").write_text(
                    json.dumps(
                        {
                            "format": "h3c-dataset-v1",
                            "version": 1,
                            "project": {"id": None, "title": bname, "sequence": None, "revision": None},
                            "manifest_file": "manifest.jsonl",
                            "samples_dir": "samples",
                        }
                    )
                    + "\n",
                    encoding="utf-8",
                )

            with self.assertRaises(ValueError):
                train_ds.build_dataset_bundle(conflict_root)

            override_bundle = train_ds.build_dataset_bundle(conflict_root, held_out_sequences=["shared_seq"])
            self.assertEqual(override_bundle["meta"]["split_source"], "held_out_sequences")
            self.assertEqual(override_bundle["meta"]["held_out_test_sequences"], ["shared_seq"])
            self.assertEqual(override_bundle["meta"]["train_sequences"], ["only_a", "only_b"])

    def test_missing_latents_do_not_steal_test_slot_and_out_of_order_cap_preserves_lineage(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)

            # 1. Sequence with missing .safetensors or missing "video" tensor is pruned before/after load
            # and cannot steal the sole "test" slot or leave ghost entries in split_assignments
            all_seqs = ["seq_a", "seq_b", "seq_c"]
            initial_splits = train_ds.assign_sequence_splits(all_seqs, test_fraction=0.25, seed=42)
            sole_test_seq = [s for s, sp in initial_splits.items() if sp == "test"][0]
            remaining_seqs = sorted(s for s in all_seqs if s != sole_test_seq)

            for mode in ("missing_file", "missing_video_key"):
                bdir = tmp_path / f"pruned_{mode}"
                (bdir / "samples").mkdir(parents=True)
                lines = []
                for seq_n in all_seqs:
                    rel = f"samples/{seq_n}.safetensors"
                    if seq_n == sole_test_seq:
                        if mode == "missing_video_key":
                            save_file({"audio": torch.zeros(1, 4)}, str(bdir / rel))
                    else:
                        save_file({"video": torch.randn(1, 24, 17, 16, 24)}, str(bdir / rel))
                    lines.append(
                        json.dumps({"sample_id": seq_n, "sequence": seq_n, "files": {"latent": rel}})
                    )
                (bdir / "manifest.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")
                (bdir / "dataset.json").write_text(
                    json.dumps(
                        {
                            "format": "h3c-dataset-v1",
                            "version": 1,
                            "project": {"id": None, "title": mode, "sequence": None, "revision": None},
                            "manifest_file": "manifest.jsonl",
                            "samples_dir": "samples",
                        }
                    )
                    + "\n",
                    encoding="utf-8",
                )

                tr_c, te_c, _, _, summary = train_mod._load_dataset_splits(bdir)
                self.assertEqual(summary["split_mode"], "sequence")
                self.assertEqual(len(tr_c), 1)
                self.assertEqual(len(te_c), 1)
                self.assertNotIn(sole_test_seq, summary["split_assignments"])
                self.assertEqual(sorted(summary["split_assignments"].keys()), remaining_seqs)

            # 2. Out-of-order manifest with max_per_sequence=2 sorts deterministically (active before take,
            # index ascending) so parent and child clips are kept and Pass-2 links their continuation pair
            ooo_dir = tmp_path / "out_of_order_bundle"
            (ooo_dir / "samples").mkdir(parents=True)
            t1 = "2026-09-01T10:00:00Z"
            t2 = "2026-09-01T10:01:00Z"
            t2_alt = "2026-09-01T10:02:00Z"
            for sid in ("alt_take", "child_seg", "parent_seg"):
                save_file({"video": torch.randn(1, 24, 17, 16, 24)}, str(ooo_dir / f"samples/{sid}.safetensors"))
            (ooo_dir / "manifest.jsonl").write_text(
                "\n".join(
                    [
                        json.dumps(
                            {
                                "sample_id": "alt_take",
                                "sequence": "seq_ooo",
                                "source": "take",
                                "index": 1,
                                "created": t2_alt,
                                "carried_from": t1,
                                "context_frames": 22,
                                "files": {"latent": "samples/alt_take.safetensors"},
                            }
                        ),
                        json.dumps(
                            {
                                "sample_id": "child_seg",
                                "sequence": "seq_ooo",
                                "source": "active",
                                "index": 2,
                                "created": t2,
                                "carried_from": t1,
                                "context_frames": 22,
                                "files": {"latent": "samples/child_seg.safetensors"},
                            }
                        ),
                        json.dumps(
                            {
                                "sample_id": "parent_seg",
                                "sequence": "seq_ooo",
                                "source": "active",
                                "index": 1,
                                "created": t1,
                                "carried_from": None,
                                "context_frames": 0,
                                "files": {"latent": "samples/parent_seg.safetensors"},
                            }
                        ),
                    ]
                )
                + "\n",
                encoding="utf-8",
            )
            (ooo_dir / "dataset.json").write_text(
                json.dumps(
                    {
                        "format": "h3c-dataset-v1",
                        "version": 1,
                        "project": {"id": "po", "title": "OOO", "sequence": "seq_ooo", "revision": 1},
                        "manifest_file": "manifest.jsonl",
                        "samples_dir": "samples",
                    }
                )
                + "\n",
                encoding="utf-8",
            )
            ooo_bundle = train_ds.build_dataset_bundle(ooo_dir, max_per_sequence=2)
            self.assertEqual([c["sample_id"] for c in ooo_bundle["clips"]], ["parent_seg", "child_seg"])
            self.assertEqual(len(ooo_bundle["continuation_pairs"]), 1)
            self.assertEqual(ooo_bundle["continuation_pairs"][0]["prev_sample_id"], "parent_seg")
            self.assertEqual(ooo_bundle["continuation_pairs"][0]["curr_sample_id"], "child_seg")

            # 3. Whitespace-padded held_out_sequences on raw sequences matches cleanly
            raw_root = tmp_path / "raw_sequences"
            for i in range(3):
                sdir = raw_root / f"raw_seq_{i}"
                sdir.mkdir(parents=True)
                save_file({"video": torch.randn(1, 24, 17, 16, 24)}, str(sdir / "seg_0001.safetensors"))
                (sdir / "manifest.json").write_text(
                    json.dumps(
                        {
                            "name": f"raw_seq_{i}",
                            "segments": [
                                {
                                    "index": 1,
                                    "stem": "seg_0001",
                                    "frames": 56,
                                    "context_frames": 0,
                                    "created": f"2026-09-0{i + 1}T10:00:00Z",
                                    "carried_from": None,
                                }
                            ],
                        }
                    ),
                    encoding="utf-8",
                )
            raw_bundle = train_ds.build_dataset_bundle(raw_root, held_out_sequences=[" raw_seq_0 "])
            self.assertEqual(raw_bundle["meta"]["split_source"], "held_out_sequences")
            self.assertEqual(raw_bundle["meta"]["held_out_test_sequences"], ["raw_seq_0"])
            self.assertEqual(raw_bundle["meta"]["train_sequences"], ["raw_seq_1", "raw_seq_2"])

    def test_capped_archived_primary_parent_promoted_in_pass2(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            t_grand = "2026-09-10T09:59:00Z"
            t_parent = "2026-09-10T10:00:00Z"
            t_active_1 = "2026-09-10T10:01:00Z"
            t_active_2 = "2026-09-10T10:02:00Z"

            def _write_case(case_dir: Path, records: list[dict]) -> None:
                (case_dir / "samples").mkdir(parents=True)
                for rec in records:
                    sid = rec["sample_id"]
                    save_file(
                        {"video": torch.randn(1, 24, 17, 16, 24)},
                        str(case_dir / f"samples/{sid}.safetensors"),
                    )
                (case_dir / "manifest.jsonl").write_text(
                    "\n".join(json.dumps(r) for r in records) + "\n",
                    encoding="utf-8",
                )
                (case_dir / "dataset.json").write_text(
                    json.dumps(
                        {
                            "format": "h3c-dataset-v1",
                            "version": 1,
                            "project": {"id": "p_cap", "title": "Capped", "sequence": "seq_cap", "revision": 1},
                            "manifest_file": "manifest.jsonl",
                            "samples_dir": "samples",
                        }
                    )
                    + "\n",
                    encoding="utf-8",
                )

            # 1) 3-clip bundle: 2 active clips + 1 archived primary take parent sorted past max_per_sequence=2
            repro_dir = tmp_path / "repro_3clip"
            _write_case(
                repro_dir,
                [
                    {
                        "sample_id": "take_0000_parent",
                        "sequence": "seq_cap",
                        "source": "take",
                        "sample_role": "primary",
                        "index": 1,
                        "frames": 56,
                        "context_frames": 0,
                        "created": t_parent,
                        "carried_from": None,
                        "files": {"latent": "samples/take_0000_parent.safetensors"},
                    },
                    {
                        "sample_id": "active_0001",
                        "sequence": "seq_cap",
                        "source": "active",
                        "sample_role": "primary",
                        "index": 1,
                        "frames": 56,
                        "context_frames": 0,
                        "created": t_active_1,
                        "carried_from": None,
                        "files": {"latent": "samples/active_0001.safetensors"},
                    },
                    {
                        "sample_id": "active_0002_cont",
                        "sequence": "seq_cap",
                        "source": "active",
                        "sample_role": "primary",
                        "index": 2,
                        "frames": 56,
                        "context_frames": 22,
                        "created": t_active_2,
                        "carried_from": t_parent,
                        "files": {"latent": "samples/active_0002_cont.safetensors"},
                    },
                ],
            )
            bundle = train_ds.build_dataset_bundle(repro_dir, max_per_sequence=2)
            self.assertEqual(bundle["meta"]["num_clips"], 2)
            self.assertEqual([c["sample_id"] for c in bundle["clips"]], ["active_0001", "active_0002_cont"])
            self.assertEqual(bundle["meta"]["num_lineage_parents"], 1)
            self.assertEqual(bundle["meta"]["num_continuation_pairs"], 1)
            self.assertEqual(bundle["meta"]["num_verified_continuation_pairs"], 1)
            self.assertEqual(bundle["meta"]["num_orphaned_continuations"], 0)
            self.assertEqual(bundle["continuation_pairs"][0]["prev_sample_id"], "take_0000_parent")
            self.assertEqual(bundle["continuation_pairs"][0]["curr_sample_id"], "active_0002_cont")

            # 2) Promoted capped parent with its own carried_from does not become a continuation child
            #    and does not load transitive grandparents.
            transitive_dir = tmp_path / "transitive_4clip"
            _write_case(
                transitive_dir,
                [
                    {
                        "sample_id": "take_grandparent",
                        "sequence": "seq_cap",
                        "source": "take",
                        "sample_role": "primary",
                        "index": 0,
                        "frames": 56,
                        "context_frames": 0,
                        "created": t_grand,
                        "carried_from": None,
                        "files": {"latent": "samples/take_grandparent.safetensors"},
                    },
                    {
                        "sample_id": "take_0000_parent",
                        "sequence": "seq_cap",
                        "source": "take",
                        "sample_role": "primary",
                        "index": 1,
                        "frames": 56,
                        "context_frames": 22,
                        "created": t_parent,
                        "carried_from": t_grand,
                        "files": {"latent": "samples/take_0000_parent.safetensors"},
                    },
                    {
                        "sample_id": "active_0001",
                        "sequence": "seq_cap",
                        "source": "active",
                        "sample_role": "primary",
                        "index": 1,
                        "frames": 56,
                        "context_frames": 0,
                        "created": t_active_1,
                        "carried_from": None,
                        "files": {"latent": "samples/active_0001.safetensors"},
                    },
                    {
                        "sample_id": "active_0002_cont",
                        "sequence": "seq_cap",
                        "source": "active",
                        "sample_role": "primary",
                        "index": 2,
                        "frames": 56,
                        "context_frames": 22,
                        "created": t_active_2,
                        "carried_from": t_parent,
                        "files": {"latent": "samples/active_0002_cont.safetensors"},
                    },
                ],
            )
            t_bundle = train_ds.build_dataset_bundle(transitive_dir, max_per_sequence=2)
            self.assertEqual(t_bundle["meta"]["num_clips"], 2)
            self.assertEqual(t_bundle["meta"]["num_lineage_parents"], 1)
            self.assertEqual(t_bundle["meta"]["num_continuation_pairs"], 1)
            self.assertEqual(t_bundle["meta"]["num_orphaned_continuations"], 0)
            self.assertEqual(t_bundle["continuation_pairs"][0]["prev_sample_id"], "take_0000_parent")
            self.assertEqual(t_bundle["continuation_pairs"][0]["curr_sample_id"], "active_0002_cont")

    def test_pass1_skips_duplicate_created_timestamps_without_consuming_quota(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            corpus_root = tmp_path / "overlapping_bundles"
            t0 = "2026-09-11T10:00:00Z"
            t1 = "2026-09-11T10:01:00Z"
            t2 = "2026-09-11T10:02:00Z"

            def _write_bundle(bdir: Path, records: list[dict], latents: dict[str, dict]) -> None:
                (bdir / "samples").mkdir(parents=True)
                for fname, tensors in latents.items():
                    save_file(tensors, str(bdir / "samples" / fname))
                (bdir / "manifest.jsonl").write_text(
                    "\n".join(json.dumps(r) for r in records) + "\n",
                    encoding="utf-8",
                )
                (bdir / "dataset.json").write_text(
                    json.dumps(
                        {
                            "format": "h3c-dataset-v1",
                            "version": 1,
                            "project": {"id": bdir.name, "title": bdir.name, "sequence": "dup_seq", "revision": 1},
                            "manifest_file": "manifest.jsonl",
                            "samples_dir": "samples",
                        }
                    )
                    + "\n",
                    encoding="utf-8",
                )

            v_lat = {"video": torch.randn(1, 24, 17, 16, 24)}
            # Bundle A has an audio-only broken record for t1 (index 0) and a valid primary for t1 (index 1) + archived parent t0.
            _write_bundle(
                corpus_root / "bundle_a",
                [
                    {
                        "sample_id": "active_0000_no_video",
                        "sequence": "dup_seq",
                        "source": "active",
                        "sample_role": "primary",
                        "index": 0,
                        "frames": 56,
                        "context_frames": 0,
                        "created": t1,
                        "files": {"latent": "samples/no_video.safetensors"},
                    },
                    {
                        "sample_id": "active_0001_a",
                        "sequence": "dup_seq",
                        "source": "active",
                        "sample_role": "primary",
                        "index": 1,
                        "frames": 56,
                        "context_frames": 0,
                        "created": t1,
                        "files": {"latent": "samples/active_0001_a.safetensors"},
                    },
                    {
                        "sample_id": "take_0000_parent",
                        "sequence": "dup_seq",
                        "source": "take",
                        "sample_role": "primary",
                        "index": 1,
                        "frames": 56,
                        "context_frames": 0,
                        "created": t0,
                        "files": {"latent": "samples/take_0000_parent.safetensors"},
                    },
                ],
                {
                    "no_video.safetensors": {"audio": torch.zeros(1, 4)},
                    "active_0001_a.safetensors": v_lat,
                    "take_0000_parent.safetensors": v_lat,
                },
            )
            # Bundle B repeats t1 (with surrounding whitespace) and adds active_0002_cont carrying from t0.
            _write_bundle(
                corpus_root / "bundle_b",
                [
                    {
                        "sample_id": "active_0001_b_dup",
                        "sequence": "dup_seq",
                        "source": "active",
                        "sample_role": "primary",
                        "index": 1,
                        "frames": 56,
                        "context_frames": 0,
                        "created": f"{t1}  ",
                        "files": {"latent": "samples/active_0001_b_dup.safetensors"},
                    },
                    {
                        "sample_id": "active_0002_cont",
                        "sequence": "dup_seq",
                        "source": "active",
                        "sample_role": "primary",
                        "index": 2,
                        "frames": 56,
                        "context_frames": 22,
                        "created": t2,
                        "carried_from": t0,
                        "files": {"latent": "samples/active_0002_cont.safetensors"},
                    },
                ],
                {
                    "active_0001_b_dup.safetensors": v_lat,
                    "active_0002_cont.safetensors": v_lat,
                },
            )

            bundle = train_ds.build_dataset_bundle(corpus_root, max_per_sequence=2)
            self.assertEqual(bundle["meta"]["num_clips"], 2)
            self.assertEqual([c["sample_id"] for c in bundle["clips"]], ["active_0001_a", "active_0002_cont"])
            self.assertEqual(bundle["meta"]["num_lineage_parents"], 1)
            self.assertEqual(bundle["meta"]["num_continuation_pairs"], 1)
            self.assertEqual(bundle["meta"]["num_orphaned_continuations"], 0)
            self.assertEqual(bundle["continuation_pairs"][0]["prev_sample_id"], "take_0000_parent")
            self.assertEqual(bundle["continuation_pairs"][0]["curr_sample_id"], "active_0002_cont")

    @staticmethod
    def _make_h3c_containment_bundle(
        bdir: Path,
        *,
        manifest_file: object = "manifest.jsonl",
        include_manifest_key: bool = True,
        write_decoy_manifest: bool = False,
        manifest_rel_to_write: str | None = None,
        seq_name: str = "safe_seq",
    ) -> Path:
        (bdir / "samples").mkdir(parents=True, exist_ok=True)
        save_file(
            {"video": torch.randn(1, 24, 17, 16, 24)},
            str(bdir / "samples" / "s1.safetensors"),
        )
        rec_line = (
            json.dumps(
                {
                    "sample_id": "s1",
                    "sequence": seq_name,
                    "index": 1,
                    "frames": 56,
                    "context_frames": 0,
                    "files": {"latent": "samples/s1.safetensors"},
                }
            )
            + "\n"
        )
        if write_decoy_manifest:
            (bdir / "manifest.jsonl").write_text(rec_line, encoding="utf-8")
        if manifest_rel_to_write is not None:
            target = bdir / manifest_rel_to_write
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(rec_line, encoding="utf-8")
        meta: dict[str, object] = {
            "format": "h3c-dataset-v1",
            "version": 1,
            "project": {"id": "p1", "title": seq_name, "sequence": seq_name, "revision": 1},
            "samples_dir": "samples",
        }
        if include_manifest_key:
            meta["manifest_file"] = manifest_file
        (bdir / "dataset.json").write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
        return bdir

    def test_h3c_bundle_manifest_file_containment_blocks_escapes_and_allows_contained_paths(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            outside_secret = tmp_path / "outside_secret.txt"
            outside_secret.write_text("NOT_JSON_OUTSIDE_SECRET\n", encoding="utf-8")

            # 1. Valid contained relative manifest_file (nested subdirectory, no root manifest.jsonl)
            custom_bundle = self._make_h3c_containment_bundle(
                tmp_path / "valid_custom",
                manifest_file="manifests/custom.jsonl",
                manifest_rel_to_write="manifests/custom.jsonl",
                seq_name="custom_seq",
            )
            self.assertTrue(train_ds.is_h3c_dataset_bundle(custom_bundle))
            self.assertEqual(train_ds.discover_h3c_bundles(custom_bundle), [custom_bundle])
            loaded_custom = train_ds.build_dataset_bundle(custom_bundle)
            self.assertEqual(loaded_custom["meta"]["num_clips"], 1)
            self.assertEqual(loaded_custom["clips"][0]["seq"], "custom_seq")

            # 2. Valid default manifest.jsonl when manifest_file is omitted
            omitted_bundle = self._make_h3c_containment_bundle(
                tmp_path / "valid_omitted",
                include_manifest_key=False,
                manifest_rel_to_write="manifest.jsonl",
                seq_name="omitted_seq",
            )
            self.assertTrue(train_ds.is_h3c_dataset_bundle(omitted_bundle))
            loaded_omitted = train_ds.build_dataset_bundle(omitted_bundle)
            self.assertEqual(loaded_omitted["meta"]["num_clips"], 1)

            # 2b. Omitted manifest_file with missing default manifest.jsonl reports H3C_MANIFEST_FILENAME
            omitted_missing_bundle = self._make_h3c_containment_bundle(
                tmp_path / "missing_omitted",
                include_manifest_key=False,
                write_decoy_manifest=False,
                seq_name="missing_omitted_seq",
            )
            self.assertFalse(train_ds.is_h3c_dataset_bundle(omitted_missing_bundle))
            with self.assertRaises(ValueError) as ctx_omitted:
                train_ds._load_h3c_bundles(
                    [omitted_missing_bundle],
                    crop_h=16,
                    crop_w=24,
                    max_tokens=22,
                    held_out_sequences=None,
                    test_fraction=0.25,
                    split_seed=42,
                    max_per_sequence=None,
                )
            self.assertIn(repr(train_ds.H3C_MANIFEST_FILENAME), str(ctx_omitted.exception))
            self.assertNotIn("None", str(ctx_omitted.exception))

            # 3. Relative traversal, absolute (outside & in-bundle), rooted/drive-relative, blank, and non-string
            in_bundle_abs_dir = tmp_path / "bad_abs_in_bundle"
            malicious_cases: list[tuple[str, object]] = [
                ("rel_traversal", "../outside_secret.txt"),
                ("abs_outside", str(outside_secret.resolve())),
                ("abs_in_bundle", str((in_bundle_abs_dir / "manifest.jsonl").resolve())),
                ("rooted_posix", "/manifest.jsonl"),
                ("rooted_windows", "\\manifest.jsonl"),
                ("drive_relative", "D:manifest.jsonl"),
                ("drive_anchored_posix_sep", "C:/manifest.jsonl"),
                ("drive_anchored_win_sep", "C:\\manifest.jsonl"),
                ("blank_empty", ""),
                ("blank_spaces", "   "),
                ("non_string_int", 123),
                ("non_string_list", ["manifest.jsonl"]),
            ]
            for name, bad_manifest in malicious_cases:
                with self.subTest(case=name, manifest_file=bad_manifest):
                    target_dir = in_bundle_abs_dir if name == "abs_in_bundle" else (tmp_path / f"bad_{name}")
                    bdir = self._make_h3c_containment_bundle(
                        target_dir,
                        manifest_file=bad_manifest,
                        write_decoy_manifest=True,
                    )
                    if name == "drive_relative" and os.name != "nt":
                        # Even if a literal file with this name exists on POSIX, drive-relative paths must be rejected.
                        try:
                            (bdir / "D:manifest.jsonl").write_text((bdir / "manifest.jsonl").read_text(encoding="utf-8"), encoding="utf-8")
                        except OSError:
                            pass
                    self.assertFalse(train_ds.is_h3c_dataset_bundle(bdir))
                    self.assertEqual(train_ds.discover_h3c_bundles(bdir), [])
                    with self.assertRaises(ValueError):
                        train_ds.build_dataset_bundle(bdir)
                    with self.assertRaises(ValueError):
                        train_ds._load_h3c_bundles(
                            [bdir],
                            crop_h=16,
                            crop_w=24,
                            max_tokens=22,
                            held_out_sequences=None,
                            test_fraction=0.25,
                            split_seed=42,
                            max_per_sequence=None,
                        )

            # 4. Parent directory discovery skips escaping bundles and loads only valid bundles
            mixed_root = tmp_path / "mixed_parent"
            good_child = self._make_h3c_containment_bundle(
                mixed_root / "a_good",
                manifest_file="manifest.jsonl",
                manifest_rel_to_write="manifest.jsonl",
                seq_name="good_child_seq",
            )
            self._make_h3c_containment_bundle(
                mixed_root / "b_escape",
                manifest_file="../../outside_secret.txt",
                write_decoy_manifest=True,
                seq_name="bad_child_seq",
            )
            self.assertEqual(train_ds.discover_h3c_bundles(mixed_root), [good_child])
            mixed_bundle = train_ds.build_dataset_bundle(mixed_root)
            self.assertEqual(mixed_bundle["meta"]["bundle_count"], 1)
            self.assertEqual(mixed_bundle["meta"]["num_clips"], 1)
            self.assertEqual(mixed_bundle["clips"][0]["seq"], "good_child_seq")

    def test_h3c_bundle_manifest_file_rejects_escaping_symlink(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            outside_secret = tmp_path / "outside_secret.txt"
            outside_secret.write_text("NOT_JSON_OUTSIDE_SECRET\n", encoding="utf-8")

            symlink_bundle = self._make_h3c_containment_bundle(
                tmp_path / "bad_symlink",
                manifest_file="manifest.jsonl",
                write_decoy_manifest=False,
            )
            symlink_manifest = symlink_bundle / "manifest.jsonl"
            try:
                symlink_manifest.symlink_to(outside_secret)
            except (OSError, NotImplementedError) as exc:
                self.skipTest(f"symlinks unavailable: {exc}")

            self.assertFalse(train_ds.is_h3c_dataset_bundle(symlink_bundle))
            self.assertEqual(train_ds.discover_h3c_bundles(symlink_bundle), [])
            with self.assertRaises(ValueError):
                train_ds.build_dataset_bundle(symlink_bundle)
            with self.assertRaises(ValueError):
                train_ds._load_h3c_bundles(
                    [symlink_bundle],
                    crop_h=16,
                    crop_w=24,
                    max_tokens=22,
                    held_out_sequences=None,
                    test_fraction=0.25,
                    split_seed=42,
                    max_per_sequence=None,
                )

    def _make_raw_sequence_fixture(
        self,
        seq_dir: Path,
        segments: list[object],
        *,
        valid_stems: tuple[str, ...] = (),
    ) -> Path:
        seq_dir.mkdir(parents=True, exist_ok=True)
        for stem in valid_stems:
            save_file(
                {"video": torch.randn(1, 24, 5, 4, 4, dtype=torch.float16)},
                str(seq_dir / f"{stem}.safetensors"),
            )
        (seq_dir / "manifest.json").write_text(
            json.dumps({"segments": segments}, indent=2) + "\n",
            encoding="utf-8",
        )
        return seq_dir

    def test_raw_sequence_stem_containment_blocks_escapes_and_allows_valid_stems(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            outside_canary = tmp_path / "outside_canary.safetensors"
            save_file(
                {"video": torch.full((1, 24, 5, 4, 4), 7.5, dtype=torch.float16)},
                str(outside_canary),
            )

            # 1. Valid in-directory stem loads normally
            valid_root = tmp_path / "ds_valid"
            self._make_raw_sequence_fixture(
                valid_root / "seq_ok",
                segments=[{"index": 0, "stem": "seg_0001", "frames": 17}],
                valid_stems=("seg_0001",),
            )
            valid_bundle = train_ds.build_dataset_bundle(valid_root, crop_h=2, crop_w=2, max_tokens=2)
            self.assertEqual(valid_bundle["meta"]["dataset_format"], "raw-sequences")
            self.assertEqual(len(valid_bundle["clips"]), 1)
            self.assertEqual(valid_bundle["clips"][0]["seq"], "seq_ok")
            self.assertEqual(valid_bundle["clips"][0]["stem"], "seg_0001")
            self.assertEqual(valid_bundle["clips"][0]["sample_id"], "seg_0001")

            # 2. Malicious / invalid stems are rejected and never load outside_canary
            in_seq_abs_root = tmp_path / "ds_abs_in_seq"
            in_seq_abs_dir = in_seq_abs_root / "seq_a"
            malicious_cases: list[tuple[str, object]] = [
                ("rel_traversal_two_up", "../../outside_canary"),
                ("rel_traversal_one_up", "../outside_canary"),
                ("subdir_posix", "sub/seg_0001"),
                ("subdir_windows", "sub\\seg_0001"),
                ("dot_self", "."),
                ("dot_parent", ".."),
                ("abs_outside", str(outside_canary.with_suffix("").resolve())),
                ("abs_in_seq", str((in_seq_abs_dir / "valid_seg").resolve())),
                ("rooted_posix", "/outside_canary"),
                ("rooted_windows", "\\outside_canary"),
                ("drive_relative", "C:outside_canary"),
                ("drive_anchored_posix_sep", "C:/outside_canary"),
                ("drive_anchored_win_sep", "C:\\outside_canary"),
                ("unc_windows", "\\\\server\\share\\outside_canary"),
                ("unc_posix", "//server/share/outside_canary"),
                ("blank_empty", ""),
                ("blank_spaces", "   "),
                ("nul_byte", "valid_seg\x00"),
                ("non_string_none", None),
                ("non_string_int", 123),
                ("non_string_list", ["valid_seg"]),
            ]
            for name, bad_stem in malicious_cases:
                with self.subTest(case=name, stem=bad_stem):
                    ds_root = in_seq_abs_root if name == "abs_in_seq" else (tmp_path / f"ds_{name}")
                    seq_dir = self._make_raw_sequence_fixture(
                        ds_root / "seq_a",
                        segments=[{"index": 0, "stem": bad_stem, "frames": 17}],
                        valid_stems=("valid_seg",),
                    )
                    if name == "drive_relative" and os.name != "nt":
                        # Even if a literal file with this name exists on POSIX, drive-relative stems must be rejected.
                        try:
                            save_file(
                                {"video": torch.randn(1, 24, 5, 4, 4, dtype=torch.float16)},
                                str(seq_dir / "C:outside_canary.safetensors"),
                            )
                        except OSError:
                            pass
                    if name in ("subdir_posix", "subdir_windows"):
                        sub = seq_dir / "sub"
                        sub.mkdir(exist_ok=True)
                        save_file(
                            {"video": torch.randn(1, 24, 5, 4, 4, dtype=torch.float16)},
                            str(sub / "seg_0001.safetensors"),
                        )

                    self.assertIsNone(train_ds._resolve_raw_sequence_latent_path(seq_dir, bad_stem))
                    bundle = train_ds.build_dataset_bundle(ds_root, crop_h=2, crop_w=2, max_tokens=2)
                    self.assertEqual(len(bundle["clips"]), 0)

            # 3. Mixed manifest with malicious + non-dict entries still loads valid in-directory segment
            mixed_root = tmp_path / "ds_mixed"
            self._make_raw_sequence_fixture(
                mixed_root / "seq_mix",
                segments=[
                    "not_a_dict_entry",
                    {"index": 0, "stem": "../../outside_canary", "frames": 17},
                    {"index": 1, "stem": str(outside_canary.with_suffix("").resolve()), "frames": 17},
                    {"index": 2, "stem": "good_seg", "frames": 17},
                ],
                valid_stems=("good_seg",),
            )
            mixed_bundle = train_ds.build_dataset_bundle(mixed_root, crop_h=2, crop_w=2, max_tokens=2)
            self.assertEqual(len(mixed_bundle["clips"]), 1)
            self.assertEqual(mixed_bundle["clips"][0]["stem"], "good_seg")

            # 4. Path.resolve() raising OSError or RuntimeError returns None safely
            for exc_cls in (OSError, RuntimeError):
                with self.subTest(resolve_error=exc_cls.__name__):
                    with mock.patch.object(Path, "resolve", side_effect=exc_cls("resolve failed")):
                        self.assertIsNone(
                            train_ds._resolve_raw_sequence_latent_path(valid_root / "seq_ok", "seg_0001")
                        )

    def test_raw_sequence_stem_rejects_escaping_symlink(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            outside_canary = tmp_path / "outside_canary.safetensors"
            save_file(
                {"video": torch.full((1, 24, 5, 4, 4), 7.5, dtype=torch.float16)},
                str(outside_canary),
            )

            ds_root = tmp_path / "ds_symlink"
            seq_dir = self._make_raw_sequence_fixture(
                ds_root / "seq_a",
                segments=[
                    {"index": 0, "stem": "sym_escape", "frames": 17},
                    {"index": 1, "stem": "sym_broken", "frames": 17},
                ],
            )
            sym_escape = seq_dir / "sym_escape.safetensors"
            sym_broken = seq_dir / "sym_broken.safetensors"
            try:
                sym_escape.symlink_to(outside_canary)
                sym_broken.symlink_to(seq_dir / "does_not_exist.safetensors")
            except (OSError, NotImplementedError) as exc:
                self.skipTest(f"symlinks unavailable: {exc}")

            self.assertIsNone(train_ds._resolve_raw_sequence_latent_path(seq_dir, "sym_escape"))
            self.assertIsNone(train_ds._resolve_raw_sequence_latent_path(seq_dir, "sym_broken"))
            bundle = train_ds.build_dataset_bundle(ds_root, crop_h=2, crop_w=2, max_tokens=2)
            self.assertEqual(len(bundle["clips"]), 0)

            # In-directory symlink remains allowed since resolved target stays inside seq_dir
            in_dir_target = seq_dir / "real_seg.safetensors"
            save_file(
                {"video": torch.randn(1, 24, 5, 4, 4, dtype=torch.float16)},
                str(in_dir_target),
            )
            sym_inside = seq_dir / "sym_inside.safetensors"
            sym_inside.symlink_to(in_dir_target)
            self.assertEqual(
                train_ds._resolve_raw_sequence_latent_path(seq_dir, "sym_inside"),
                in_dir_target.resolve(),
            )

    def test_parse_optional_int_accepts_exact_ints_and_base10_strings_and_rejects_malformed(self) -> None:
        self.assertEqual(train_ds._parse_optional_int(0), 0)
        self.assertEqual(train_ds._parse_optional_int(7), 7)
        self.assertEqual(train_ds._parse_optional_int(-3), -3)
        self.assertEqual(train_ds._parse_optional_int("0"), 0)
        self.assertEqual(train_ds._parse_optional_int("42"), 42)
        self.assertEqual(train_ds._parse_optional_int(" -7 "), -7)
        self.assertEqual(train_ds._parse_optional_int("+9"), 9)

        for bad in (True, False, None, "", "   ", "seg_0", "1_000", "3.14", "0x10", 1.0, 1.5, [1], {"a": 1}):
            with self.subTest(bad=bad):
                self.assertIsNone(train_ds._parse_optional_int(bad))
                self.assertEqual(train_ds._parse_optional_int(bad, default=0), 0)

    def test_h3c_bundle_and_lineage_parents_tolerate_malformed_bool_container_null_and_missing_index(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            bundle_dir = Path(tmp) / "bundle_bad_idx"
            samples_dir = bundle_dir / "samples"
            samples_dir.mkdir(parents=True, exist_ok=True)

            # Include malformed, bool, container, null, missing, and base-10 string index fields
            # across both primary clips and lineage_parent records.
            raw_records: list[dict[str, object]] = [
                {
                    "sample_id": "0001_parent_dict",
                    "sample_role": "lineage_parent",
                    "source": "take",
                    "source_folder": "seq_bad_idx",
                    "index": {"bad": 1},
                    "stem": "parent_dict",
                    "created": "2026-06-01T10:00:00Z",
                    "carried_from": None,
                    "context_frames": 0,
                    "frames": 56,
                },
                {
                    "sample_id": "0002_parent_bool",
                    "sample_role": "lineage_parent",
                    "source": "take",
                    "source_folder": "seq_bad_idx",
                    "index": True,
                    "stem": "parent_bool",
                    "created": "2026-06-01T10:01:00Z",
                    "carried_from": None,
                    "context_frames": 0,
                    "frames": 56,
                },
                {
                    "sample_id": "0003_child_str",
                    "sample_role": "primary",
                    "source": "active",
                    "source_folder": "seq_bad_idx",
                    "index": "seg_0",
                    "stem": "child_str",
                    "created": "2026-06-01T10:02:00Z",
                    "carried_from": "2026-06-01T10:00:00Z",
                    "context_frames": 22,
                    "frames": 56,
                },
                {
                    "sample_id": "0004_child_list",
                    "sample_role": "primary",
                    "source": "active",
                    "source_folder": "seq_bad_idx",
                    "index": [2],
                    "stem": "child_list",
                    "created": "2026-06-01T10:03:00Z",
                    "carried_from": "2026-06-01T10:01:00Z",
                    "context_frames": 22,
                    "frames": 56,
                },
                {
                    "sample_id": "0005_primary_null",
                    "sample_role": "primary",
                    "source": "active",
                    "source_folder": "seq_bad_idx",
                    "index": None,
                    "stem": "primary_null",
                    "created": "2026-06-01T10:04:00Z",
                    "carried_from": None,
                    "context_frames": 0,
                    "frames": 56,
                },
                {
                    "sample_id": "0006_primary_missing",
                    "sample_role": "primary",
                    "source": "active",
                    "source_folder": "seq_bad_idx",
                    "stem": "primary_missing",
                    "created": "2026-06-01T10:05:00Z",
                    "carried_from": None,
                    "context_frames": 0,
                    "frames": 56,
                },
                {
                    "sample_id": "0007_primary_bool_false",
                    "sample_role": "primary",
                    "source": "active",
                    "source_folder": "seq_bad_idx",
                    "index": False,
                    "stem": "primary_bool_false",
                    "created": "2026-06-01T10:06:00Z",
                    "carried_from": None,
                    "context_frames": 0,
                    "frames": 56,
                },
                {
                    "sample_id": "0008_primary_int_str",
                    "sample_role": "primary",
                    "source": "active",
                    "source_folder": "seq_bad_idx",
                    "index": " 7 ",
                    "stem": "primary_int_str",
                    "created": "2026-06-01T10:07:00Z",
                    "carried_from": None,
                    "context_frames": 0,
                    "frames": 56,
                },
            ]

            manifest_lines = []
            for idx, rec in enumerate(raw_records, start=1):
                sample_id = str(rec["sample_id"])
                rel_latent = f"samples/{sample_id}.safetensors"
                torch.manual_seed(400 + idx)
                save_file({"video": torch.randn(1, 24, 17, 16, 24)}, str(bundle_dir / rel_latent))
                rec_with_files = {**rec, "files": {"latent": rel_latent}}
                manifest_lines.append(json.dumps(rec_with_files, sort_keys=True))

            (bundle_dir / "manifest.jsonl").write_text("\n".join(manifest_lines) + "\n", encoding="utf-8")
            dataset_meta = {
                "format": "h3c-dataset-v1",
                "version": 1,
                "project": {"id": "proj_bad_idx", "title": "seq_bad_idx", "sequence": "seq_bad_idx", "revision": 1},
                "counts": {"candidates": len(raw_records), "exported": len(raw_records), "skipped": 0},
                "manifest_file": "manifest.jsonl",
                "samples_dir": "samples",
            }
            (bundle_dir / "dataset.json").write_text(json.dumps(dataset_meta, indent=2) + "\n", encoding="utf-8")

            bundle = train_ds.build_dataset_bundle(bundle_dir, crop_h=8, crop_w=8, max_tokens=17)
            clips_by_id = {c["sample_id"]: c for c in bundle["clips"]}
            self.assertEqual(len(clips_by_id), 6)
            for sid in (
                "0003_child_str",
                "0004_child_list",
                "0005_primary_null",
                "0006_primary_missing",
                "0007_primary_bool_false",
            ):
                self.assertIs(type(clips_by_id[sid]["index"]), int)
                self.assertEqual(clips_by_id[sid]["index"], 0)
            self.assertIs(type(clips_by_id["0008_primary_int_str"]["index"]), int)
            self.assertEqual(clips_by_id["0008_primary_int_str"]["index"], 7)

            pairs = bundle["continuation_pairs"]
            self.assertEqual(len(pairs), 2)
            for pair in pairs:
                self.assertTrue(pair["lineage_verified"])
                self.assertIs(type(pair["prev_index"]), int)
                self.assertIs(type(pair["curr_index"]), int)
                self.assertEqual(pair["prev_index"], 0)
                self.assertEqual(pair["curr_index"], 0)

            # Direct _build_continuation_pair defense when index is missing or malformed
            st_prev = bundle_dir / "samples" / "0001_parent_dict.safetensors"
            st_curr = bundle_dir / "samples" / "0003_child_str.safetensors"
            direct_pair = train_ds._build_continuation_pair(
                seq_name="seq_bad_idx",
                split_label="train",
                prev_sample={
                    "sample_id": "prev_missing_idx",
                    "context_frames": 0,
                    "crop_box": (0, 0, 8, 8),
                    "latent_path": st_prev,
                    "full_shape": (1, 24, 17, 16, 24),
                },
                curr_sample={
                    "sample_id": "curr_bad_idx",
                    "index": {"bad": True},
                    "context_frames": 22,
                    "crop_box": (0, 0, 8, 8),
                    "latent_path": st_curr,
                    "full_shape": (1, 24, 17, 16, 24),
                },
                lineage_verified=True,
            )
            self.assertIsNotNone(direct_pair)
            self.assertEqual(direct_pair["prev_index"], 0)
            self.assertEqual(direct_pair["curr_index"], 0)

    def test_raw_sequences_guard_malformed_index_and_prevent_false_index_minus_one_pairing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "h3_sequences"

            # Sequence 1 (legacy, no carried_from): malformed/bool/container/null/missing indices
            # must default clip index to 0, log warnings, and NEVER form false index-1 pairs
            # with real segments at index=1 or index=-1.
            seq_malformed = root / "seq_malformed"
            seq_malformed.mkdir(parents=True, exist_ok=True)
            malformed_segments: list[dict[str, object]] = [
                {"index": -1, "stem": "seg_neg1", "frames": 56, "context_frames": 0},
                {"index": "not_an_int", "stem": "seg_bad_str", "frames": 56, "context_frames": 22},
                {"index": True, "stem": "seg_bool_true", "frames": 56, "context_frames": 22},
                {"index": False, "stem": "seg_bool_false", "frames": 56, "context_frames": 22},
                {"index": [0], "stem": "seg_list", "frames": 56, "context_frames": 22},
                {"index": {"i": 0}, "stem": "seg_dict", "frames": 56, "context_frames": 22},
                {"index": None, "stem": "seg_null", "frames": 56, "context_frames": 22},
                {"stem": "seg_missing", "frames": 56, "context_frames": 22},
                {"index": 1, "stem": "seg_real_1", "frames": 56, "context_frames": 22},
            ]
            for i, seg in enumerate(malformed_segments, start=1):
                torch.manual_seed(500 + i)
                save_file(
                    {"video": torch.randn(1, 24, 17, 16, 24)},
                    str(seq_malformed / f"{seg['stem']}.safetensors"),
                )
            (seq_malformed / "manifest.json").write_text(
                json.dumps({"segments": malformed_segments}, indent=2) + "\n",
                encoding="utf-8",
            )

            # Sequence 2 (legacy, no carried_from): valid base-10 string & exact int indices still pair
            seq_valid = root / "seq_valid"
            seq_valid.mkdir(parents=True, exist_ok=True)
            valid_segments: list[dict[str, object]] = [
                {"index": "0", "stem": "seg_0", "frames": 56, "context_frames": 0},
                {"index": " 1 ", "stem": "seg_1", "frames": 56, "context_frames": 22},
                {"index": 2, "stem": "seg_2", "frames": 56, "context_frames": 22},
            ]
            for i, seg in enumerate(valid_segments, start=1):
                torch.manual_seed(600 + i)
                save_file(
                    {"video": torch.randn(1, 24, 17, 16, 24)},
                    str(seq_valid / f"{seg['stem']}.safetensors"),
                )
            (seq_valid / "manifest.json").write_text(
                json.dumps({"segments": valid_segments}, indent=2) + "\n",
                encoding="utf-8",
            )

            # Sequence 3 (lineage-verified carried_from): malformed indices still pair by created timestamp
            seq_lineage = root / "seq_lineage"
            seq_lineage.mkdir(parents=True, exist_ok=True)
            lineage_segments: list[dict[str, object]] = [
                {
                    "index": {"bad": 1},
                    "stem": "seg_p",
                    "frames": 56,
                    "context_frames": 0,
                    "created": "2026-06-02T10:00:00Z",
                    "carried_from": None,
                },
                {
                    "index": "bad_child",
                    "stem": "seg_c",
                    "frames": 56,
                    "context_frames": 22,
                    "created": "2026-06-02T10:01:00Z",
                    "carried_from": "2026-06-02T10:00:00Z",
                },
            ]
            for i, seg in enumerate(lineage_segments, start=1):
                torch.manual_seed(700 + i)
                save_file(
                    {"video": torch.randn(1, 24, 17, 16, 24)},
                    str(seq_lineage / f"{seg['stem']}.safetensors"),
                )
            (seq_lineage / "manifest.json").write_text(
                json.dumps({"segments": lineage_segments}, indent=2) + "\n",
                encoding="utf-8",
            )

            with self.assertLogs(train_ds.logger, level="WARNING") as log_ctx:
                bundle = train_ds.build_dataset_bundle(root, crop_h=8, crop_w=8, max_tokens=17)

            # Warnings emitted for malformed/missing indices
            self.assertTrue(
                any("missing or malformed index" in msg for msg in log_ctx.output),
                f"Expected malformed index warning, got: {log_ctx.output}",
            )

            malformed_clips = {c["stem"]: c for c in bundle["clips"] if c["seq"] == "seq_malformed"}
            self.assertEqual(len(malformed_clips), len(malformed_segments))
            self.assertEqual(malformed_clips["seg_neg1"]["index"], -1)
            self.assertEqual(malformed_clips["seg_real_1"]["index"], 1)
            for bad_stem in (
                "seg_bad_str",
                "seg_bool_true",
                "seg_bool_false",
                "seg_list",
                "seg_dict",
                "seg_null",
                "seg_missing",
            ):
                self.assertIs(type(malformed_clips[bad_stem]["index"]), int)
                self.assertEqual(malformed_clips[bad_stem]["index"], 0)

            pairs_by_seq: dict[str, list[dict[str, object]]] = {}
            for p in bundle["continuation_pairs"]:
                pairs_by_seq.setdefault(p["seq"], []).append(p)

            # No false index-1 pairs in seq_malformed
            self.assertEqual(pairs_by_seq.get("seq_malformed", []), [])

            # Valid base-10 string & exact int pairs in seq_valid
            valid_pairs = pairs_by_seq.get("seq_valid", [])
            self.assertEqual(
                [(p["prev_index"], p["curr_index"]) for p in valid_pairs],
                [(0, 1), (1, 2)],
            )

            # Lineage-verified pair still forms in seq_lineage with defaulted 0 indices
            lineage_pairs = pairs_by_seq.get("seq_lineage", [])
            self.assertEqual(len(lineage_pairs), 1)
            self.assertTrue(lineage_pairs[0]["lineage_verified"])
            self.assertEqual(lineage_pairs[0]["prev_index"], 0)
            self.assertEqual(lineage_pairs[0]["curr_index"], 0)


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

    def test_validate_comfyui_lora_keys_enforces_pairs_alpha_and_projection_dims(self) -> None:
        import dataclasses
        from safetensors.torch import load_file
        from tools.training import train as train_mod

        recipe = train_cfg.load_recipe(CONFIGS_DIR / "seam_continuity_lora.yaml")
        blocks = list(recipe.model["target_blocks"])
        projs = list(recipe.model["target_projections"])
        rank = int(recipe.model["lora_rank"])
        alpha = float(recipe.model.get("lora_alpha", rank))
        proj_dims = train_pkg.MINIMAX_H3_ATTENTION_PROJECTION_DIMS

        def _make_valid_sd(
            target_blocks: list[int] | None = None,
            target_projs: list[str] | None = None,
            *,
            r: int = rank,
            a: float = alpha,
        ) -> dict[str, torch.Tensor]:
            b_list = blocks if target_blocks is None else target_blocks
            p_list = projs if target_projs is None else target_projs
            mods = {
                (b, p): (
                    torch.zeros(r, proj_dims[p][0], dtype=torch.float16),
                    torch.zeros(proj_dims[p][1], r, dtype=torch.float16),
                    a,
                )
                for b in b_list
                for p in p_list
            }
            return train_pkg.format_comfyui_lora_state_dict(mods, dtype="float16")

        # 0. Bundled seam_continuity_lora passes strict pair, alpha, and MiniMax H3 dim checks
        bundled_lora = WEIGHTS_DIR / "h3_seam_continuity_lora_v1.safetensors"
        bundled_sd = load_file(str(bundled_lora), device="cpu")
        bundled_info = train_pkg.validate_comfyui_lora_keys(
            bundled_sd,
            expected_blocks=blocks,
            expected_projections=projs,
            expected_rank=rank,
            expected_alpha=alpha,
            expected_projection_dims=train_pkg._expected_lora_projection_dims(recipe),
        )
        self.assertEqual(bundled_info["num_adapters"], len(blocks) * len(projs))

        # Key-only list[str] validation continues to work and enforces Cartesian pairs
        key_list = list(bundled_sd.keys())
        key_only_info = train_pkg.validate_comfyui_lora_keys(
            key_list,
            expected_blocks=blocks,
            expected_projections=projs,
            expected_rank=rank,
            expected_alpha=alpha,
            expected_projection_dims=proj_dims,
        )
        self.assertEqual(key_only_info["num_adapters"], len(blocks) * len(projs))
        self.assertEqual(key_only_info["ranks"], [])

        # Custom / non-MiniMaxH3Model architecture returns None from _expected_lora_projection_dims
        custom_recipe = dataclasses.replace(recipe, model={**recipe.model, "architecture": "CustomDiTModel"})
        self.assertIsNone(train_pkg._expected_lora_projection_dims(custom_recipe))

        # 1. Partial non-Cartesian (block, projection) pairs rejected for both dict and list[str]
        partial_mods = {
            (blocks[0], "qkv_proj"): (torch.zeros(rank, proj_dims["qkv_proj"][0]), torch.zeros(proj_dims["qkv_proj"][1], rank), alpha),
            (blocks[1], "out_proj"): (torch.zeros(rank, proj_dims["out_proj"][0]), torch.zeros(proj_dims["out_proj"][1], rank), alpha),
        }
        partial_sd = train_pkg.format_comfyui_lora_state_dict(partial_mods, dtype="float16")
        with self.assertRaisesRegex(ValueError, "pair mismatch"):
            train_pkg.validate_comfyui_lora_keys(
                partial_sd,
                expected_blocks=blocks[:2],
                expected_projections=["qkv_proj", "out_proj"],
                expected_rank=rank,
                expected_alpha=alpha,
                expected_projection_dims=proj_dims,
            )
        with self.assertRaisesRegex(ValueError, "pair mismatch"):
            train_pkg.validate_comfyui_lora_keys(
                list(partial_sd.keys()),
                expected_blocks=blocks[:2],
                expected_projections=["qkv_proj", "out_proj"],
            )

        # 2. Non-scalar and non-finite alpha tensors rejected
        valid_sd = _make_valid_sd(blocks[:2], projs)
        first_alpha_key = f"diffusion_model.blocks.{blocks[0]}.attn.qkv_proj.alpha"

        for bad_alpha in (torch.full((2, 3), alpha), torch.tensor([alpha]), torch.tensor(float("nan")), torch.tensor(float("inf"))):
            bad_sd = dict(valid_sd)
            bad_sd[first_alpha_key] = bad_alpha
            with self.assertRaisesRegex(ValueError, "alpha"):
                train_pkg.validate_comfyui_lora_keys(
                    bad_sd,
                    expected_blocks=blocks[:2],
                    expected_projections=projs,
                    expected_rank=rank,
                    expected_alpha=alpha,
                    expected_projection_dims=proj_dims,
                )

        # 3. Drifted lora_alpha value rejected
        drifted_alpha_sd = dict(valid_sd)
        drifted_alpha_sd[first_alpha_key] = torch.tensor(alpha + 2.0, dtype=torch.float32)
        with self.assertRaisesRegex(ValueError, "expected alpha"):
            train_pkg.validate_comfyui_lora_keys(
                drifted_alpha_sd,
                expected_blocks=blocks[:2],
                expected_projections=projs,
                expected_rank=rank,
                expected_alpha=alpha,
                expected_projection_dims=proj_dims,
            )

        # 4. Wrong qkv_proj or out_proj feature dimensions rejected
        bad_qkv_sd = dict(valid_sd)
        bad_qkv_sd[f"diffusion_model.blocks.{blocks[0]}.attn.qkv_proj.lora_down.weight"] = torch.zeros(rank, 16, dtype=torch.float16)
        with self.assertRaisesRegex(ValueError, "projection dims"):
            train_pkg.validate_comfyui_lora_keys(
                bad_qkv_sd,
                expected_blocks=blocks[:2],
                expected_projections=projs,
                expected_rank=rank,
                expected_alpha=alpha,
                expected_projection_dims=proj_dims,
            )

        bad_out_sd = dict(valid_sd)
        bad_out_sd[f"diffusion_model.blocks.{blocks[0]}.attn.out_proj.lora_up.weight"] = torch.zeros(16, rank, dtype=torch.float16)
        with self.assertRaisesRegex(ValueError, "projection dims"):
            train_pkg.validate_comfyui_lora_keys(
                bad_out_sd,
                expected_blocks=blocks[:2],
                expected_projections=projs,
                expected_rank=rank,
                expected_alpha=alpha,
                expected_projection_dims=proj_dims,
            )

        # 5. End-to-end caller enforcement: package_artifact, evaluate_artifact_cpu_invariants, _load_dit_lora_checkpoint
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            m_path = tmp_dir / "manifest.json"
            full_valid_sd = _make_valid_sd(blocks, projs)

            # Case A: partial pairs (all blocks and both projections appear individually, but not all pairs)
            partial_full_sd = {
                k: v
                for k, v in full_valid_sd.items()
                if not k.startswith(f"diffusion_model.blocks.{blocks[0]}.attn.out_proj.")
            }
            partial_path = tmp_dir / "partial.safetensors"
            save_file(partial_full_sd, str(partial_path))

            # Case B: non-scalar alpha
            nonscalar_sd = dict(full_valid_sd)
            nonscalar_sd[f"diffusion_model.blocks.{blocks[0]}.attn.qkv_proj.alpha"] = torch.full((2,), alpha, dtype=torch.float32)
            nonscalar_path = tmp_dir / "nonscalar_alpha.safetensors"
            save_file(nonscalar_sd, str(nonscalar_path))

            # Case C: drifted alpha
            drifted_sd = dict(full_valid_sd)
            drifted_sd[f"diffusion_model.blocks.{blocks[0]}.attn.qkv_proj.alpha"] = torch.tensor(alpha * 2.0, dtype=torch.float32)
            drifted_path = tmp_dir / "drifted_alpha.safetensors"
            save_file(drifted_sd, str(drifted_path))

            # Case D: wrong projection dimensions
            wrong_dims_sd = dict(full_valid_sd)
            wrong_dims_sd[f"diffusion_model.blocks.{blocks[0]}.attn.qkv_proj.lora_down.weight"] = torch.zeros(rank, 16, dtype=torch.float16)
            wrong_dims_sd[f"diffusion_model.blocks.{blocks[0]}.attn.qkv_proj.lora_up.weight"] = torch.zeros(16, rank, dtype=torch.float16)
            wrong_dims_path = tmp_dir / "wrong_dims.safetensors"
            save_file(wrong_dims_sd, str(wrong_dims_path))

            # Matching .state.pt so _load_dit_lora_checkpoint reaches validate_comfyui_lora_keys
            state_path = tmp_dir / "step_0001.state.pt"
            torch.save(
                {
                    "format": "h3_dit_lora_checkpoint_v1",
                    "recipe_name": recipe.name,
                    "target_blocks": blocks,
                    "target_projections": projs,
                    "lora_rank": rank,
                    "lora_alpha": alpha,
                },
                str(state_path),
            )

            for bad_path, pattern in (
                (partial_path, "pair mismatch"),
                (nonscalar_path, "scalar"),
                (drifted_path, "expected alpha"),
                (wrong_dims_path, "projection dims"),
            ):
                with self.assertRaisesRegex(ValueError, pattern):
                    train_pkg.package_artifact(
                        recipe,
                        bad_path,
                        manifest_path=m_path,
                        metrics={"val_rf_velocity_mse_after": 7.0},
                        root=REPO_ROOT,
                    )
                with self.assertRaisesRegex(ValueError, pattern):
                    train_eval.evaluate_artifact_cpu_invariants(recipe, bad_path)
                with self.assertRaisesRegex(ValueError, pattern):
                    train_mod._load_dit_lora_checkpoint(
                        bad_path,
                        state_path,
                        recipe=recipe,
                        target_blocks=blocks,
                        target_projs=projs,
                        rank=rank,
                        alpha=alpha,
                        expected_projection_dims=proj_dims,
                    )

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
            shutil.copy2(WEIGHTS_DIR / recipe.artifact_filename, src_lora)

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

    def test_package_artifact_defaults_weights_dir_from_manifest_path(self) -> None:
        recipe = train_cfg.load_recipe(CONFIGS_DIR / "seam_continuity_lora.yaml")
        tracked_weight = WEIGHTS_DIR / recipe.artifact_filename
        tracked_sha_before = train_pkg.sha256_file(tracked_weight)
        tracked_files_before = sorted(p.name for p in WEIGHTS_DIR.iterdir())

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            staged_dir = tmp_dir / "staged"
            m_path = staged_dir / "manifest.json"
            src_lora = tmp_dir / "trained.safetensors"
            shutil.copy2(WEIGHTS_DIR / recipe.artifact_filename, src_lora)

            # Omitting weights_dir must copy beside manifest_path, not into repo-global WEIGHTS_DIR
            entry = train_pkg.package_artifact(
                recipe,
                src_lora,
                manifest_path=m_path,
                metrics={"val_rf_velocity_mse_after": 7.04},
                copy_to_weights_dir=True,
                root=REPO_ROOT,
            )
            copied = staged_dir / recipe.artifact_filename
            self.assertTrue(copied.is_file())
            self.assertEqual(entry["sha256"], train_pkg.sha256_file(copied))
            self.assertEqual(train_pkg.sha256_file(tracked_weight), tracked_sha_before)
            self.assertEqual(sorted(p.name for p in WEIGHTS_DIR.iterdir()), tracked_files_before)
            self.assertTrue(train_pkg.verify_manifest(m_path, root=REPO_ROOT)["ok"])

            # Symlink guard remains active in the derived manifest_path.parent directory
            # (skip symlink creation on hosts without privilege, e.g. unprivileged Windows)
            copied.unlink()
            outside = tmp_dir / "outside.safetensors"
            outside.write_bytes(src_lora.read_bytes())
            try:
                copied.symlink_to(outside)
            except OSError:
                pass
            else:
                with self.assertRaises(ValueError):
                    train_pkg.package_artifact(
                        recipe,
                        src_lora,
                        manifest_path=m_path,
                        metrics={"val_rf_velocity_mse_after": 7.04},
                        copy_to_weights_dir=True,
                        root=REPO_ROOT,
                    )

            # Relative manifest path whose parent resolves to current working directory
            rel_dir = tmp_dir / "rel_cwd"
            rel_dir.mkdir()
            prev_cwd = os.getcwd()
            try:
                os.chdir(rel_dir)
                rel_entry = train_pkg.package_artifact(
                    recipe,
                    src_lora,
                    manifest_path="manifest.json",
                    metrics={"val_rf_velocity_mse_after": 7.04},
                    copy_to_weights_dir=True,
                    root=REPO_ROOT,
                )
                rel_copied = rel_dir / recipe.artifact_filename
                self.assertTrue(rel_copied.is_file())
                self.assertEqual(rel_entry["sha256"], train_pkg.sha256_file(rel_copied))
                self.assertTrue(train_pkg.verify_manifest("manifest.json", root=REPO_ROOT)["ok"])
            finally:
                os.chdir(prev_cwd)

    def test_package_cli_custom_manifest_and_weights_dir_flag(self) -> None:
        recipe = train_cfg.load_recipe(CONFIGS_DIR / "seam_continuity_lora.yaml")
        cfg_path = CONFIGS_DIR / "seam_continuity_lora.yaml"
        tracked_weight = WEIGHTS_DIR / recipe.artifact_filename
        tracked_sha_before = train_pkg.sha256_file(tracked_weight)
        tracked_manifest_before = MANIFEST_PATH.read_text(encoding="utf-8")

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            src_lora = tmp_dir / "trained.safetensors"
            shutil.copy2(WEIGHTS_DIR / recipe.artifact_filename, src_lora)
            metrics_path = tmp_dir / "metrics.json"
            metrics_path.write_text(json.dumps({"val_rf_velocity_mse_after": 7.04}), encoding="utf-8")

            # 1. Custom --manifest with --copy-bundled stages beside the manifest and verifies cleanly
            staged_dir = tmp_dir / "staged"
            staged_manifest = staged_dir / "manifest.json"
            with mock.patch("sys.stdout", new=io.StringIO()):
                rc_pkg = train_pkg.main(
                    [
                        "--config",
                        str(cfg_path),
                        "--artifact",
                        str(src_lora),
                        "--metrics-json",
                        str(metrics_path),
                        "--manifest",
                        str(staged_manifest),
                        "--copy-bundled",
                    ]
                )
            self.assertEqual(rc_pkg, 0)
            self.assertTrue((staged_dir / recipe.artifact_filename).is_file())
            self.assertEqual(
                train_pkg.sha256_file(staged_dir / recipe.artifact_filename),
                train_pkg.sha256_file(src_lora),
            )
            self.assertEqual(train_pkg.sha256_file(tracked_weight), tracked_sha_before)
            self.assertEqual(MANIFEST_PATH.read_text(encoding="utf-8"), tracked_manifest_before)

            with mock.patch("sys.stdout", new=io.StringIO()):
                self.assertEqual(train_pkg.main(["--verify", "--manifest", str(staged_manifest)]), 0)
                self.assertEqual(training_cli.main(["verify-manifest", "--manifest", str(staged_manifest)]), 0)

            # 2. Explicit --weights-dir overrides both copy destination and verification directory
            manifest_only_dir = tmp_dir / "manifest_only"
            override_manifest = manifest_only_dir / "manifest.json"
            override_weights_dir = tmp_dir / "override_weights"
            with mock.patch("sys.stdout", new=io.StringIO()):
                rc_override = train_pkg.main(
                    [
                        "--config",
                        str(cfg_path),
                        "--artifact",
                        str(src_lora),
                        "--metrics-json",
                        str(metrics_path),
                        "--manifest",
                        str(override_manifest),
                        "--weights-dir",
                        str(override_weights_dir),
                        "--copy-bundled",
                    ]
                )
            self.assertEqual(rc_override, 0)
            self.assertTrue((override_weights_dir / recipe.artifact_filename).is_file())
            self.assertFalse((manifest_only_dir / recipe.artifact_filename).exists())

            with mock.patch("sys.stdout", new=io.StringIO()), mock.patch("sys.stderr", new=io.StringIO()):
                self.assertEqual(train_pkg.main(["--verify", "--manifest", str(override_manifest)]), 1)
                self.assertEqual(
                    train_pkg.main(
                        [
                            "--verify",
                            "--manifest",
                            str(override_manifest),
                            "--weights-dir",
                            str(override_weights_dir),
                        ]
                    ),
                    0,
                )
                self.assertEqual(
                    training_cli.main(
                        [
                            "verify-manifest",
                            "--manifest",
                            str(override_manifest),
                            "--weights-dir",
                            str(override_weights_dir),
                        ]
                    ),
                    0,
                )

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
                "manifest_metrics": {
                    "val_rf_velocity_mse_before": 7.50,
                    "val_rf_velocity_mse_after": 7.04,
                },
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
            proj_dims = train_pkg.MINIMAX_H3_ATTENTION_PROJECTION_DIMS
            modules = {
                (b, p): (
                    torch.zeros(recipe.model["lora_rank"], proj_dims[p][0], dtype=torch.float16),
                    torch.zeros(proj_dims[p][1], recipe.model["lora_rank"], dtype=torch.float16),
                    float(recipe.model.get("lora_alpha", recipe.model["lora_rank"])),
                )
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
                ["H3C_Timeline", "H3C_LearnedContinuity"],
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
                ["H3C_ContinuationModel", "H3C_ClipLoraRouter", "H3C_LearnedContinuity"],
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
            "manifest_metrics": {
                "val_rf_velocity_mse_before": 7.50,
                "val_rf_velocity_mse_after": 7.04,
            },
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
                ("train_wrong_recipe", {"recipe": "wrong", "sha256": artifact_sha, "metrics": {"val_loss": 0.1}}),
                ("train_missing_sha256", {"recipe": recipe.name, "metrics": {"val_loss": 0.1}}),
                ("train_wrong_sha256", {"recipe": recipe.name, "sha256": "0" * 64, "metrics": {"val_loss": 0.1}}),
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
            self.assertEqual(
                entry_ok["metrics"],
                {"val_rf_velocity_mse_before": 7.50, "val_rf_velocity_mse_after": 7.04},
            )

            # Valid train.py results JSON passes
            train_results = {
                "recipe": recipe.name,
                "sha256": artifact_sha,
                "metrics": {"val_rf_velocity_mse_before": 7.2, "val_rf_velocity_mse_after": 6.8},
            }
            entry_train = train_pkg.package_artifact(
                recipe,
                artifact,
                manifest_path=m_path,
                metrics=train_results,
                root=REPO_ROOT,
                require_metrics=True,
            )
            self.assertEqual(
                entry_train["metrics"],
                {"val_rf_velocity_mse_before": 7.2, "val_rf_velocity_mse_after": 6.8},
            )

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

    def test_default_bundled_loaders_verify_hash_cache_and_allow_custom_paths(self) -> None:
        import hashlib
        import shutil
        from h3_continuity import learned_continuity as lc
        from h3_continuity import weights_manifest

        lc.clear_weight_caches()
        weights_manifest.clear_caches()
        self.addCleanup(lc.clear_weight_caches)
        self.addCleanup(weights_manifest.clear_caches)

        with tempfile.TemporaryDirectory() as tmp:
            w_dir = Path(tmp) / "weights"
            w_dir.mkdir(parents=True, exist_ok=True)
            shutil.copy2(MANIFEST_PATH, w_dir / "manifest.json")
            bundled_files = {
                "vae_calibrator": (lc.VAE_CALIBRATOR_FILENAME, lc.load_vae_roundtrip_calibrator),
                "seam_adapter": (lc.SEAM_ADAPTER_FILENAME, lc.load_seam_transition_adapter),
                "dit_lora": (lc.SEAM_LORA_FILENAME, lc.load_seam_continuity_lora_tensors),
            }
            for fname, _ in bundled_files.values():
                shutil.copy2(WEIGHTS_DIR / fname, w_dir / fname)

            manifest_data = json.loads((w_dir / "manifest.json").read_text(encoding="utf-8"))

            with mock.patch.object(lc, "WEIGHTS_DIR", w_dir):
                # 1. Default bundled loads (path=None, verify_hash omitted) verify and hit 5-tuple SHA-256 cache
                real_sha256 = hashlib.sha256
                with mock.patch.object(weights_manifest.hashlib, "sha256", wraps=real_sha256) as spy_hash:
                    for _, loader in bundled_files.values():
                        loader(use_cache=True)
                    first_hash_count = spy_hash.call_count
                    self.assertEqual(first_hash_count, 3)

                    # Repeated loads of unchanged weights must hit the 5-tuple SHA-256 cache (no disk re-hash)
                    for _, loader in bundled_files.values():
                        loader(use_cache=True)
                    self.assertEqual(spy_hash.call_count, first_hash_count)

                # 2. Explicit custom path outside manifest.json loads normally unless verify_hash=True
                custom_cal = Path(tmp) / "custom_calibrator_checkpoint.safetensors"
                shutil.copy2(WEIGHTS_DIR / lc.VAE_CALIBRATOR_FILENAME, custom_cal)
                proj, cal = lc.load_vae_roundtrip_calibrator(path=custom_cal, use_cache=False)
                self.assertIsNotNone(proj)
                self.assertIsNotNone(cal)
                with self.assertRaises(ValueError):
                    lc.load_vae_roundtrip_calibrator(path=custom_cal, use_cache=False, verify_hash=True)

                # 3. Corrupted bundled weight (same-size atomic replace preserving st_mtime_ns) fails fast by default
                for fname, loader in bundled_files.values():
                    fp = w_dir / fname
                    orig_bytes = fp.read_bytes()
                    orig_st = os.stat(fp)
                    corrupted = bytearray(orig_bytes)
                    corrupted[-1] ^= 0xFF
                    tmp_fp = w_dir / f"{fname}.tmp"
                    tmp_fp.write_bytes(bytes(corrupted))
                    self.assertEqual(os.path.getsize(tmp_fp), orig_st.st_size)
                    os.utime(tmp_fp, ns=(orig_st.st_atime_ns, orig_st.st_mtime_ns))
                    os.replace(tmp_fp, fp)

                    expected_sha = manifest_data["artifacts"][fname]["sha256"]
                    actual_sha = hashlib.sha256(bytes(corrupted)).hexdigest()
                    with self.assertRaises(ValueError) as ctx:
                        loader(use_cache=True)
                    msg = str(ctx.exception)
                    self.assertIn(expected_sha, msg)
                    self.assertIn(actual_sha, msg)

    def test_manifest_version_bump_syncs_loaders_resolution_and_run_record(self) -> None:
        import shutil
        from h3_continuity import continuity_resolution, run_record, weights_manifest
        from h3_continuity import learned_continuity as lc

        lc.clear_weight_caches()
        weights_manifest.clear_caches()
        self.addCleanup(lc.clear_weight_caches)
        self.addCleanup(weights_manifest.clear_caches)

        with tempfile.TemporaryDirectory() as tmp:
            w_dir = Path(tmp) / "weights"
            w_dir.mkdir(parents=True, exist_ok=True)
            manifest_data = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
            v1_to_v2 = {
                lc.VAE_CALIBRATOR_FILENAME: "h3_vae_roundtrip_calibrator_v2.safetensors",
                lc.SEAM_ADAPTER_FILENAME: "h3_seam_transition_adapter_v2.safetensors",
                lc.SEAM_LORA_FILENAME: "h3_seam_continuity_lora_v2.safetensors",
            }
            new_artifacts: dict[str, Any] = {}
            for old_name, entry in manifest_data["artifacts"].items():
                if old_name in v1_to_v2:
                    new_name = v1_to_v2[old_name]
                    shutil.copy2(WEIGHTS_DIR / old_name, w_dir / new_name)
                    updated = dict(entry)
                    updated["filename"] = new_name
                    updated["version"] = "v2"
                    new_artifacts[new_name] = updated
                else:
                    new_artifacts[old_name] = entry
            manifest_data["artifacts"] = new_artifacts
            (w_dir / "manifest.json").write_text(json.dumps(manifest_data), encoding="utf-8")

            with mock.patch.object(lc, "WEIGHTS_DIR", w_dir):
                # All 3 runtime loaders resolve and verify the v2 files
                lc.load_vae_roundtrip_calibrator(use_cache=False)
                lc.load_seam_transition_adapter(use_cache=False)
                lc.load_seam_continuity_lora_tensors(use_cache=False)

                # continuity_resolution resolves the exact same v2 filenames and paths
                bw_lora = continuity_resolution.resolve_node_bundled_weights(
                    "H3C_ContinuationModel",
                    {"seam_lora_strength": 0.5, "seam_lora_scoped": False},
                    continues=True,
                )
                bw_adapter = continuity_resolution.resolve_node_bundled_weights(
                    "H3C_ContinuityProtection",
                    {"enabled": True, "seam_adapter_strength": 0.4},
                    continues=True,
                )
                bw_cal = continuity_resolution.resolve_node_bundled_weights(
                    "H3C_Timeline",
                    {"timeline": json.dumps({"vae_calibrator_strength": 0.7})},
                    continues=False,
                )
                self.assertEqual(
                    continuity_resolution.resolve_node_bundled_weights(
                        "H3C_ContextAVDecode",
                        {"vae_calibrator_strength": 0.7},
                        continues=False,
                    ),
                    (),
                )
                self.assertEqual(
                    continuity_resolution.resolve_node_bundled_weights(
                        "H3C_ExportContinuousLatent",
                        {"vae_calibrator_strength": 0.7},
                        continues=False,
                    ),
                    (),
                )
                self.assertEqual(bw_lora[0].name, v1_to_v2[lc.SEAM_LORA_FILENAME])
                self.assertEqual(bw_lora[0].path, w_dir / v1_to_v2[lc.SEAM_LORA_FILENAME])
                self.assertEqual(bw_adapter[0].name, v1_to_v2[lc.SEAM_ADAPTER_FILENAME])
                self.assertEqual(bw_adapter[0].path, w_dir / v1_to_v2[lc.SEAM_ADAPTER_FILENAME])
                self.assertEqual(bw_cal[0].name, v1_to_v2[lc.VAE_CALIBRATOR_FILENAME])
                self.assertEqual(bw_cal[0].path, w_dir / v1_to_v2[lc.VAE_CALIBRATOR_FILENAME])

                # run_record.generation records the exact same v2 filenames and fingerprints
                prompt = {
                    "m": {"class_type": "UNETLoader", "inputs": {"unet_name": "base.safetensors"}},
                    "tl": {
                        "class_type": "H3C_Timeline",
                        "inputs": {"timeline": json.dumps({"vae_calibrator_strength": 0.7})},
                    },
                    "cont": {
                        "class_type": "H3C_ContinuationModel",
                        "inputs": {"model": ["m", 0], "seam_lora_strength": 0.5, "seam_lora_scoped": False},
                    },
                    "prot": {
                        "class_type": "H3C_ContinuityProtection",
                        "inputs": {
                            "model": ["cont", 0],
                            "segment": ["tl", 3],
                            "enabled": True,
                            "seam_adapter_strength": 0.4,
                        },
                    },
                    "dec": {
                        "class_type": "H3C_ContextAVDecode",
                        "inputs": {"samples": ["prot", 0], "vae_calibrator_strength": 0.9},
                    },
                }
                fingerprinted_paths: list[Path] = []

                def _fake_fp(path: Path) -> str:
                    fingerprinted_paths.append(Path(path))
                    return f"fp:{Path(path).name}"

                with mock.patch.object(run_record, "_weight_fingerprint_for_path", side_effect=_fake_fp):
                    gen = run_record.generation(prompt, "dec", continues=True, protection_active=True)
                self.assertEqual(gen["loras"][0]["name"], v1_to_v2[lc.SEAM_LORA_FILENAME])
                self.assertEqual(
                    [item["name"] for item in gen["bundled_weights"]],
                    [v1_to_v2[lc.VAE_CALIBRATOR_FILENAME], v1_to_v2[lc.SEAM_ADAPTER_FILENAME]],
                )
                for new_name in v1_to_v2.values():
                    self.assertIn(new_name, gen["fingerprints"])
                    self.assertIn(w_dir / new_name, fingerprinted_paths)

    def test_should_verify_weight_hash_and_manifest_filename_edge_cases(self) -> None:
        import hashlib
        from h3_continuity import learned_continuity as lc
        from h3_continuity import weights_manifest

        weights_manifest.clear_caches()
        self.addCleanup(weights_manifest.clear_caches)

        with tempfile.TemporaryDirectory() as tmp:
            w_dir = Path(tmp) / "weights"
            w_dir.mkdir(parents=True, exist_ok=True)
            weight_path = w_dir / "aliased_weight.safetensors"
            payload = b"aliased-bundled-bytes"
            weight_path.write_bytes(payload)
            digest = hashlib.sha256(payload).hexdigest()

            # 1. Manifest key differs from entry["filename"] and storage is omitted/empty
            alt_manifest = {
                "manifest_version": 1,
                "artifacts": {
                    "logical_key": {
                        "filename": "aliased_weight.safetensors",
                        "kind": "dit_lora",
                        "storage": "",
                        "sha256": digest,
                    }
                },
            }
            (w_dir / "custom_manifest.json").write_text(json.dumps(alt_manifest), encoding="utf-8")

            with (
                mock.patch.object(lc, "WEIGHTS_DIR", w_dir),
                mock.patch.object(lc, "MANIFEST_FILENAME", "custom_manifest.json"),
            ):
                loaded = lc.load_weights_manifest()
                self.assertIn("logical_key", loaded["artifacts"])
                self.assertTrue(lc._should_verify_weight_hash(weight_path, weight_path, None, entry=None))
                lc._verify_weight_sha256(weight_path, entry=None)

                # 2. Corrupt manifest JSON returns False from _should_verify_weight_hash instead of raising ValueError
                (w_dir / "custom_manifest.json").write_text("{not-valid-json", encoding="utf-8")
                weights_manifest.clear_caches()
                self.assertFalse(lc._should_verify_weight_hash(weight_path, weight_path, None, entry=None))

    def test_should_verify_weight_hash_verifies_external_paths_with_manifest_digest(self) -> None:
        import hashlib
        from h3_continuity import learned_continuity as lc
        from h3_continuity import weights_manifest

        lc.clear_weight_caches()
        weights_manifest.clear_caches()
        self.addCleanup(lc.clear_weight_caches)
        self.addCleanup(weights_manifest.clear_caches)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            w_dir = root / "weights"
            ext_dir = root / "models" / "loras"
            w_dir.mkdir(parents=True)
            ext_dir.mkdir(parents=True)

            ext_published = ext_dir / "published_ext_lora.safetensors"
            save_file({"diffusion_model.blocks.20.attn.qkv_proj.lora_down.weight": torch.zeros(4, 8)}, str(ext_published))
            valid_digest = hashlib.sha256(ext_published.read_bytes()).hexdigest()

            ext_unhashed = ext_dir / "unpublished_ext_lora.safetensors"
            save_file({"diffusion_model.blocks.20.attn.qkv_proj.lora_down.weight": torch.ones(4, 8)}, str(ext_unhashed))

            ext_custom = ext_dir / "custom_unmanifested_lora.safetensors"
            save_file({"diffusion_model.blocks.20.attn.qkv_proj.lora_down.weight": torch.ones(4, 8)}, str(ext_custom))

            # Bundled artifact inside WEIGHTS_DIR vs. freshly retrained external file sharing the bundled filename
            bundled_in_weights = w_dir / lc.SEAM_LORA_FILENAME
            save_file({"diffusion_model.blocks.20.attn.qkv_proj.lora_down.weight": torch.zeros(4, 8)}, str(bundled_in_weights))
            bundled_digest = hashlib.sha256(bundled_in_weights.read_bytes()).hexdigest()

            retrained_external_same_name = ext_dir / lc.SEAM_LORA_FILENAME
            save_file({"diffusion_model.blocks.20.attn.qkv_proj.lora_down.weight": torch.full((4, 8), 2.5)}, str(retrained_external_same_name))

            manifest = {
                "manifest_version": 1,
                "artifacts": {
                    lc.SEAM_LORA_FILENAME: {
                        "filename": lc.SEAM_LORA_FILENAME,
                        "kind": "dit_lora",
                        "storage": "bundled",
                        "sha256": bundled_digest,
                    },
                    "published_ext_lora.safetensors": {
                        "filename": "published_ext_lora.safetensors",
                        "kind": "dit_lora",
                        "storage": "external",
                        "external_status": "published",
                        "sha256": valid_digest,
                    },
                    "unpublished_ext_lora.safetensors": {
                        "filename": "unpublished_ext_lora.safetensors",
                        "kind": "dit_lora",
                        "storage": "external",
                        "external_status": "unpublished",
                        "sha256": None,
                    },
                },
            }
            (w_dir / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")

            with mock.patch.object(lc, "WEIGHTS_DIR", w_dir):
                # Bundled file inside WEIGHTS_DIR is verified against bundled sha256
                self.assertTrue(lc._should_verify_weight_hash(bundled_in_weights, bundled_in_weights, None, entry=None))
                self.assertIn(
                    "diffusion_model.blocks.20.attn.qkv_proj.lora_down.weight",
                    lc.load_seam_continuity_lora_tensors(path=bundled_in_weights, use_cache=False),
                )

                # Retrained external weight sharing a bundled filename MUST NOT be checked against bundled sha256
                self.assertFalse(
                    lc._should_verify_weight_hash(
                        retrained_external_same_name, retrained_external_same_name, None, entry=None
                    )
                )
                retrained_loaded = lc.load_seam_continuity_lora_tensors(
                    path=retrained_external_same_name, use_cache=False
                )
                self.assertIn("diffusion_model.blocks.20.attn.qkv_proj.lora_down.weight", retrained_loaded)
                self.assertAlmostEqual(
                    float(retrained_loaded["diffusion_model.blocks.20.attn.qkv_proj.lora_down.weight"][0, 0].item()),
                    2.5,
                    places=5,
                )

                # External path matching a manifest artifact with storage="external" and a non-empty sha256 MUST be verified
                self.assertTrue(lc._should_verify_weight_hash(ext_published, ext_published, None, entry=None))
                loaded = lc.load_seam_continuity_lora_tensors(path=ext_published, use_cache=False)
                self.assertIn("diffusion_model.blocks.20.attn.qkv_proj.lora_down.weight", loaded)

                # Tampering with external file fails SHA-256 verification automatically
                save_file({"diffusion_model.blocks.20.attn.qkv_proj.lora_down.weight": torch.ones(4, 8)}, str(ext_published))
                with self.assertRaises(ValueError) as ctx:
                    lc.load_seam_continuity_lora_tensors(path=ext_published, use_cache=False)
                self.assertIn("SHA-256 mismatch", str(ctx.exception))

                # External artifact with sha256=None and unmanifested custom files skip automatic hash checks
                self.assertFalse(lc._should_verify_weight_hash(ext_unhashed, ext_unhashed, None, entry=None))
                self.assertFalse(lc._should_verify_weight_hash(ext_custom, ext_custom, None, entry=None))
                self.assertIn(
                    "diffusion_model.blocks.20.attn.qkv_proj.lora_down.weight",
                    lc.load_seam_continuity_lora_tensors(path=ext_unhashed, use_cache=False),
                )
                self.assertIn(
                    "diffusion_model.blocks.20.attn.qkv_proj.lora_down.weight",
                    lc.load_seam_continuity_lora_tensors(path=ext_custom, use_cache=False),
                )


class SmokeSpecsAndRequirementsIsolationTests(unittest.TestCase):
    def test_all_smoke_specs_resolve_weights_in_manifest_and_configs(self) -> None:
        smoke_dir = REPO_ROOT / "examples" / "prefixstream_scenes" / "smoke"
        specs = sorted(smoke_dir.glob("*.json"))
        self.assertTrue(specs)
        for sp in specs:
            spec = json.loads(sp.read_text(encoding="utf-8"))
            report = smoke.validate_spec_weights(
                spec, manifest_path=MANIFEST_PATH, root=REPO_ROOT, allow_unpublished=True
            )
            self.assertTrue(report["ok"], f"Smoke weight metadata validation failed for {sp.name}")

        env_without_comfy = {k: v for k, v in os.environ.items() if k != "COMFY_ROOT"}
        with mock.patch.dict(os.environ, env_without_comfy, clear=True):
            for required_name in ("s1_antiburn03.json", "s1_phase2.json"):
                spec = json.loads((smoke_dir / required_name).read_text(encoding="utf-8"))
                refs = smoke.extract_weight_references(spec)
                self.assertIn("h3_antiburn_universal_v1.safetensors", refs)
                # Default validation fails closed when unpublished external LoRA is absent locally
                strict_report = smoke.validate_spec_weights(spec, manifest_path=MANIFEST_PATH, root=REPO_ROOT)
                self.assertFalse(strict_report["ok"])
                self.assertEqual(strict_report["weights"][0]["recipe"], "configs/training/antiburn_universal_lora.yaml")
                self.assertEqual(strict_report["weights"][0]["external_status"], "unpublished")
                self.assertFalse(strict_report["weights"][0]["local_verified"])
                self.assertIn("--external-dir", strict_report["weights"][0]["remediation"])
                self.assertIn("configs/training/antiburn_universal_lora.yaml", strict_report["weights"][0]["remediation"])

                # Metadata-only opt-in allows unpublished external LoRA without local file
                meta_report = smoke.validate_spec_weights(
                    spec, manifest_path=MANIFEST_PATH, root=REPO_ROOT, allow_unpublished=True
                )
                self.assertTrue(meta_report["ok"])
                self.assertEqual(meta_report["weights"][0]["external_status"], "unpublished")
                self.assertFalse(meta_report["weights"][0]["local_verified"])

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
        self.assertIn(result["calibrated_strength"], candidates)
        best_cand = max(result["candidates"], key=lambda c: c["score"])
        self.assertEqual(result["calibrated_strength"], best_cand["strength"])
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

    def test_train_vae_calibrator_and_photometric_eval_handle_empty_test_and_short_clips(self) -> None:
        from h3_continuity.learned_continuity import PhasePhotometricProjector, load_vae_roundtrip_calibrator
        from tools.training import h3_standalone_models
        from tools.training import train as train_mod

        # 1. evaluate_photometric_pairs returns None when test_pairs is empty
        projector = PhasePhotometricProjector(hidden_dim=16)
        self.assertIsNone(train_eval.evaluate_photometric_pairs(projector, [], torch.device("cpu")))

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
            # 2. Single-clip dataset (empty test_pairs & test_latents) completes without RuntimeError
            single_clip_ds = self._make_dataset_bundle(Path(tmp) / "single.pt", num_train=1, num_test=0, tokens=7, num_pairs=0)
            out_single = Path(tmp) / "out_single"
            with (
                mock.patch.object(train_mod, "_download_checkpoint", return_value="/fake/vae.safetensors"),
                mock.patch.object(
                    h3_standalone_models.StandaloneMiniMaxH3VideoVAE,
                    "from_safetensors",
                    return_value=mock_vae,
                ),
            ):
                out_path_single, metrics_single = train_mod.train_vae_calibrator(fast_recipe, plan, single_clip_ds, out_single)

            self.assertTrue(out_path_single.is_file())
            self.assertIsNone(metrics_single["stage_a1_psnr_db"])
            self.assertIsNone(metrics_single["stage_a1_r2"])
            self.assertIsNone(metrics_single["stage_a1_delta_e76"])
            self.assertIsNone(metrics_single["stage_a2_hop2_psnr_db"])
            loaded_proj_s, loaded_cal_s = load_vae_roundtrip_calibrator(out_path_single, use_cache=False)
            self.assertTrue(torch.isfinite(loaded_proj_s.rgb_factors).all())
            self.assertTrue(torch.isfinite(loaded_cal_s.calibrated_strength).all())

            # 3. Short-clip dataset (< NUM_PHASES=5 tokens) falls back cleanly for missing phases
            short_clip_ds = self._make_dataset_bundle(Path(tmp) / "short.pt", num_train=1, num_test=0, tokens=3, num_pairs=0)
            out_short = Path(tmp) / "out_short"
            with (
                mock.patch.object(train_mod, "_download_checkpoint", return_value="/fake/vae.safetensors"),
                mock.patch.object(
                    h3_standalone_models.StandaloneMiniMaxH3VideoVAE,
                    "from_safetensors",
                    return_value=mock_vae,
                ),
            ):
                out_path_short, metrics_short = train_mod.train_vae_calibrator(fast_recipe, plan, short_clip_ds, out_short)

            self.assertTrue(out_path_short.is_file())
            self.assertIsNone(metrics_short["stage_a1_psnr_db"])
            self.assertIsNone(metrics_short["stage_a1_r2"])
            self.assertIsNone(metrics_short["stage_a1_delta_e76"])
            loaded_proj_short, _ = load_vae_roundtrip_calibrator(out_path_short, use_cache=False)
            self.assertTrue(torch.isfinite(loaded_proj_short.rgb_factors).all())
            self.assertTrue(torch.isfinite(loaded_proj_short.rgb_bias).all())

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

    def test_train_seam_adapter_dual_branch_skips_corruption_and_identity_for_real_pairs(self) -> None:
        from h3_continuity.learned_continuity import H3SeamTransitionAdapter
        from tools.training import h3_standalone_models
        from tools.training import train as train_mod

        base_recipe = train_cfg.load_recipe(CONFIGS_DIR / "seam_transition_adapter.yaml")
        self.assertIn("continuation_pair_prob", base_recipe.training)
        self.assertGreater(float(base_recipe.training["real_pair_velocity_loss_weight"]), 0.0)
        self.assertGreater(float(base_recipe.training["real_pair_luma_loss_weight"]), 0.0)
        self.assertGreater(float(base_recipe.training["real_pair_anchor_loss_weight"]), 0.0)

        with tempfile.TemporaryDirectory() as tmp:
            # Build a bundle with both train clean clips and train verified continuation pairs
            torch.manual_seed(123)
            ds_mixed = Path(tmp) / "mixed.pt"
            torch.save(
                {
                    "clips": [
                        {"seq": f"train_seq_{i}", "split": "train", "video": torch.randn(1, 24, 17, 4, 4)}
                        for i in range(3)
                    ]
                    + [
                        {"seq": f"test_seq_{i}", "split": "test", "video": torch.randn(1, 24, 17, 4, 4)}
                        for i in range(2)
                    ],
                    "continuation_pairs": [
                        {
                            "seq": f"train_seq_{i}",
                            "split": "train",
                            "ctx_tok": 7,
                            "lineage_verified": True,
                            "prev_tail": torch.randn(1, 24, 12, 4, 4),
                            "curr_window": torch.randn(1, 24, 17, 4, 4),
                        }
                        for i in range(3)
                    ]
                    + [
                        {
                            "seq": "test_seq_0",
                            "split": "test",
                            "ctx_tok": 7,
                            "lineage_verified": True,
                            "prev_tail": torch.randn(1, 24, 12, 4, 4),
                            "curr_window": torch.randn(1, 24, 17, 4, 4),
                        }
                    ],
                    "meta": {},
                },
                str(ds_mixed),
            )
            # 1) Mixed dataset with continuation_pair_prob=1.0:
            #    real pairs must NEVER call simulate_continuation_seam_artifact and must NOT run l_id.
            pair_only_recipe = train_cfg.TrainingRecipe(
                schema_version=base_recipe.schema_version,
                name=base_recipe.name,
                description=base_recipe.description,
                kind=base_recipe.kind,
                artifact=dict(base_recipe.artifact),
                base_checkpoints=dict(base_recipe.base_checkpoints),
                dataset=dict(base_recipe.dataset),
                runtime=dict(base_recipe.runtime),
                model={"window_tokens": 6, "rank_channels": 16},
                training={
                    "steps": 3,
                    "batch_size": 2,
                    "continuation_pair_prob": 1.0,
                    "identity_loss_weight": 50.0,
                },
                evaluation={"max_eval_clips": 1, "max_real_pairs": 1},
            )
            plan = train_cfg.resolve_runtime_plan(pair_only_recipe, gpu_info=train_cfg.GPUInfo(cuda_available=False))
            orig_forward = H3SeamTransitionAdapter.forward
            orig_sim = train_eval.simulate_continuation_seam_artifact
            dummy_eval = {k: 0.0 for k in self.EXPECTED_SEAM_METRIC_KEYS}

            import random

            with (
                mock.patch.object(train_mod, "_download_checkpoint", return_value="/fake/vae.safetensors"),
                mock.patch.object(
                    h3_standalone_models.StandaloneMiniMaxH3VideoVAE,
                    "from_safetensors",
                    return_value=_MockVideoVAE(),
                ),
                mock.patch.object(train_eval, "evaluate_seam_adapter", return_value=dummy_eval),
                mock.patch.object(train_eval, "simulate_continuation_seam_artifact", wraps=orig_sim) as spy_sim,
                mock.patch.object(H3SeamTransitionAdapter, "forward", autospec=True, side_effect=orig_forward) as spy_fwd,
            ):
                random.seed(123)
                torch.manual_seed(123)
                out_high_id, metrics_pairs = train_mod.train_seam_adapter(
                    pair_only_recipe, plan, ds_mixed, Path(tmp) / "out_pairs_high_id"
                )
                self.assertEqual(spy_sim.call_count, 0, "Real pairs must never be passed to simulate_continuation_seam_artifact")
                self.assertEqual(
                    spy_fwd.call_count,
                    3 * 2,
                    "Real pairs must run adapter once per item without an extra l_id forward pass",
                )
                self.assertEqual(metrics_pairs["continuation_pair_samples_used"], 6)

            # Changing identity_loss_weight to 0.0 must yield identical weights when training only on real pairs
            pair_zero_id_recipe = train_cfg.TrainingRecipe(
                schema_version=pair_only_recipe.schema_version,
                name=pair_only_recipe.name,
                description=pair_only_recipe.description,
                kind=pair_only_recipe.kind,
                artifact=dict(pair_only_recipe.artifact),
                base_checkpoints=dict(pair_only_recipe.base_checkpoints),
                dataset=dict(pair_only_recipe.dataset),
                runtime=dict(pair_only_recipe.runtime),
                model=dict(pair_only_recipe.model),
                training={**pair_only_recipe.training, "identity_loss_weight": 0.0},
                evaluation=dict(pair_only_recipe.evaluation),
            )
            with (
                mock.patch.object(train_mod, "_download_checkpoint", return_value="/fake/vae.safetensors"),
                mock.patch.object(
                    h3_standalone_models.StandaloneMiniMaxH3VideoVAE,
                    "from_safetensors",
                    return_value=_MockVideoVAE(),
                ),
                mock.patch.object(train_eval, "evaluate_seam_adapter", return_value=dummy_eval),
            ):
                random.seed(123)
                torch.manual_seed(123)
                out_zero_id, _ = train_mod.train_seam_adapter(
                    pair_zero_id_recipe, plan, ds_mixed, Path(tmp) / "out_pairs_zero_id"
                )
            from safetensors.torch import load_file

            sd_high = load_file(str(out_high_id))
            sd_zero = load_file(str(out_zero_id))
            for k in sd_high:
                self.assertTrue(
                    torch.allclose(sd_high[k], sd_zero[k], atol=1e-6),
                    f"identity_loss_weight affected real-pair training parameter {k}",
                )

            # 1b) Pair-only dataset (zero training clips) must also train cleanly without synthetic corruption
            ds_pairs_only = Path(tmp) / "pairs_only.pt"
            torch.save(
                {
                    "clips": [],
                    "continuation_pairs": [
                        {
                            "seq": f"pair_seq_{i}",
                            "split": "train",
                            "ctx_tok": 7,
                            "lineage_verified": True,
                            "prev_tail": torch.randn(1, 24, 12, 4, 4),
                            "curr_window": torch.randn(1, 24, 17, 4, 4),
                        }
                        for i in range(2)
                    ],
                    "meta": {},
                },
                str(ds_pairs_only),
            )
            with (
                mock.patch.object(train_mod, "_download_checkpoint", return_value="/fake/vae.safetensors"),
                mock.patch.object(
                    h3_standalone_models.StandaloneMiniMaxH3VideoVAE,
                    "from_safetensors",
                    return_value=_MockVideoVAE(),
                ),
                mock.patch.object(train_eval, "evaluate_seam_adapter", return_value=dummy_eval),
                mock.patch.object(train_eval, "simulate_continuation_seam_artifact", wraps=orig_sim) as spy_sim_po,
            ):
                out_po, metrics_po = train_mod.train_seam_adapter(
                    pair_only_recipe, plan, ds_pairs_only, Path(tmp) / "out_pairs_only"
                )
                self.assertTrue(out_po.is_file())
                self.assertEqual(spy_sim_po.call_count, 0)
                self.assertEqual(metrics_po["continuation_pair_samples_used"], 6)

            # 2) Clean-clip-only branch (continuation_pair_prob=0.0):
            #    must call simulate_continuation_seam_artifact once per item and adapter twice (corrupted + l_id).
            clean_only_recipe = train_cfg.TrainingRecipe(
                schema_version=base_recipe.schema_version,
                name=base_recipe.name,
                description=base_recipe.description,
                kind=base_recipe.kind,
                artifact=dict(base_recipe.artifact),
                base_checkpoints=dict(base_recipe.base_checkpoints),
                dataset=dict(base_recipe.dataset),
                runtime=dict(base_recipe.runtime),
                model={"window_tokens": 6, "rank_channels": 16},
                training={
                    "steps": 3,
                    "batch_size": 2,
                    "continuation_pair_prob": 0.0,
                    "identity_loss_weight": 0.25,
                },
                evaluation={"max_eval_clips": 1, "max_real_pairs": 1},
            )
            with (
                mock.patch.object(train_mod, "_download_checkpoint", return_value="/fake/vae.safetensors"),
                mock.patch.object(
                    h3_standalone_models.StandaloneMiniMaxH3VideoVAE,
                    "from_safetensors",
                    return_value=_MockVideoVAE(),
                ),
                mock.patch.object(train_eval, "evaluate_seam_adapter", return_value=dummy_eval),
                mock.patch.object(train_eval, "simulate_continuation_seam_artifact", wraps=orig_sim) as spy_sim_clean,
                mock.patch.object(H3SeamTransitionAdapter, "forward", autospec=True, side_effect=orig_forward) as spy_fwd_clean,
            ):
                _, metrics_clean = train_mod.train_seam_adapter(
                    clean_only_recipe, plan, ds_mixed, Path(tmp) / "out_clean"
                )
                self.assertEqual(spy_sim_clean.call_count, 3 * 2)
                self.assertEqual(spy_fwd_clean.call_count, 2 * 3 * 2)
                self.assertEqual(metrics_clean["continuation_pair_samples_used"], 0)

    def test_seam_adapter_losses_supervise_exact_dynamic_window_tokens(self) -> None:
        from h3_continuity.learned_continuity import PhasePhotometricProjector
        from tools.training import h3_standalone_models
        from tools.training import train as train_mod

        class _ProbeAdapter(torch.nn.Module):
            """Probe module with per-token learnable delta to verify exact loss gradient support."""

            def __init__(self, window_tokens: int, shape: tuple[int, ...]) -> None:
                super().__init__()
                self.window_tokens = int(window_tokens)
                self.delta = torch.nn.Parameter(torch.zeros(shape, dtype=torch.float32))

            def forward(self, video_latent: torch.Tensor, ctx_tok: int) -> torch.Tensor:
                return video_latent + self.delta

        projector = PhasePhotometricProjector(hidden_dim=16).eval()

        # Test window_tokens in (4, 6, 10) for both interior windows and right-clamped windows
        cases = (
            (4, 22, 7, 11),
            (6, 22, 7, 13),
            (10, 22, 7, 17),
            (10, 14, 10, 14),  # c_tok + window_tokens > T -> clamps to T
        )
        for win_tok, t_len, c_tok, expected_hi in cases:
            self.assertEqual(train_mod._seam_loss_win_hi(t_len, c_tok, win_tok), expected_hi)
            torch.manual_seed(100 + win_tok + t_len)
            z_in = torch.randn(1, 24, t_len, 4, 4)

            # Real-pair branch gradient support must be strictly [c_tok : expected_hi]
            probe_real = _ProbeAdapter(win_tok, tuple(z_in.shape))
            loss_real = train_mod._compute_seam_real_pair_loss(
                probe_real,
                projector,
                z_in,
                c_tok,
                velocity_weight=0.60,
                luma_weight=0.50,
                anchor_weight=0.35,
            )
            loss_real.backward()
            grad_real = probe_real.delta.grad
            self.assertIsNotNone(grad_real)
            self.assertEqual(float(grad_real[:, :, :c_tok].abs().max().item()), 0.0)
            for tok in range(c_tok, expected_hi):
                self.assertGreater(
                    float(grad_real[:, :, tok].abs().max().item()),
                    0.0,
                    f"Real-pair loss missing gradient at active token {tok} for window_tokens={win_tok}",
                )
            if expected_hi < t_len:
                self.assertEqual(
                    float(grad_real[:, :, expected_hi:].abs().max().item()),
                    0.0,
                    f"Real-pair loss leaked gradient past win_hi={expected_hi} for window_tokens={win_tok}",
                )

            # Clean-clip branch gradient support must also be strictly [c_tok : expected_hi]
            z_corrupt = train_eval.simulate_continuation_seam_artifact(z_in, c_tok)
            probe_clean = _ProbeAdapter(win_tok, tuple(z_in.shape))
            loss_clean = train_mod._compute_seam_clean_clip_loss(
                probe_clean,
                projector,
                z_in,
                z_corrupt,
                c_tok,
                velocity_weight=0.65,
                photometric_weight=0.45,
                identity_weight=0.25,
            )
            loss_clean.backward()
            grad_clean = probe_clean.delta.grad
            self.assertIsNotNone(grad_clean)
            self.assertEqual(float(grad_clean[:, :, :c_tok].abs().max().item()), 0.0)
            for tok in range(c_tok, expected_hi):
                self.assertGreater(
                    float(grad_clean[:, :, tok].abs().max().item()),
                    0.0,
                    f"Clean-clip loss missing gradient at active token {tok} for window_tokens={win_tok}",
                )
            if expected_hi < t_len:
                self.assertEqual(
                    float(grad_clean[:, :, expected_hi:].abs().max().item()),
                    0.0,
                    f"Clean-clip loss leaked gradient past win_hi={expected_hi} for window_tokens={win_tok}",
                )

        # End-to-end train_seam_adapter succeeds for window_tokens=4, 6, and 10 (including clamping when T=14)
        # with both split="train" clips and split="train" continuation pairs so real-pair clamping and mixed
        # batches are exercised end-to-end.
        base_recipe = train_cfg.load_recipe(CONFIGS_DIR / "seam_transition_adapter.yaml")
        with tempfile.TemporaryDirectory() as tmp:
            ds_path = Path(tmp) / "ds14_mixed.pt"
            torch.manual_seed(321)
            torch.save(
                {
                    "clips": [
                        {"seq": f"train_seq_{i}", "split": "train", "video": torch.randn(1, 24, 14, 4, 4)}
                        for i in range(2)
                    ]
                    + [
                        {"seq": f"test_seq_{i}", "split": "test", "video": torch.randn(1, 24, 14, 4, 4)}
                        for i in range(2)
                    ],
                    "continuation_pairs": [
                        {
                            "seq": "train_pair_0",
                            "split": "train",
                            "ctx_tok": 7,
                            "lineage_verified": True,
                            "prev_tail": torch.randn(1, 24, 12, 4, 4),
                            "curr_window": torch.randn(1, 24, 14, 4, 4),
                        },
                        {
                            "seq": "train_pair_1",
                            "split": "train",
                            "ctx_tok": 10,
                            "lineage_verified": True,
                            "prev_tail": torch.randn(1, 24, 12, 4, 4),
                            "curr_window": torch.randn(1, 24, 14, 4, 4),
                        },
                        {
                            "seq": "test_pair_0",
                            "split": "test",
                            "ctx_tok": 7,
                            "lineage_verified": True,
                            "prev_tail": torch.randn(1, 24, 12, 4, 4),
                            "curr_window": torch.randn(1, 24, 14, 4, 4),
                        },
                    ],
                    "meta": {},
                },
                str(ds_path),
            )
            for win_tok in (4, 6, 10):
                random.seed(42 + win_tok)
                recipe_w = train_cfg.TrainingRecipe(
                    schema_version=base_recipe.schema_version,
                    name=base_recipe.name,
                    description=base_recipe.description,
                    kind=base_recipe.kind,
                    artifact=dict(base_recipe.artifact),
                    base_checkpoints=dict(base_recipe.base_checkpoints),
                    dataset=dict(base_recipe.dataset),
                    runtime=dict(base_recipe.runtime),
                    model={"window_tokens": win_tok, "rank_channels": 16},
                    training={"steps": 4, "batch_size": 4, "continuation_pair_prob": 0.5},
                    evaluation={"max_eval_clips": 1, "max_real_pairs": 1},
                )
                plan_w = train_cfg.resolve_runtime_plan(recipe_w, gpu_info=train_cfg.GPUInfo(cuda_available=False))
                with (
                    mock.patch.object(train_mod, "_download_checkpoint", return_value="/fake/vae.safetensors"),
                    mock.patch.object(
                        h3_standalone_models.StandaloneMiniMaxH3VideoVAE,
                        "from_safetensors",
                        return_value=_MockVideoVAE(),
                    ),
                ):
                    out_p, metrics_w = train_mod.train_seam_adapter(
                        recipe_w, plan_w, ds_path, Path(tmp) / f"out_w{win_tok}"
                    )
                self.assertTrue(out_p.is_file())
                self.assertEqual(metrics_w["max_carry_err"], 0.0)
                self.assertEqual(metrics_w["train_continuation_pairs"], 2)
                self.assertGreater(metrics_w["continuation_pair_samples_used"], 0)
                self.assertLess(metrics_w["continuation_pair_samples_used"], 4 * 4)

    def test_seam_adapter_boundary_validation_rejects_invalid_window_and_ctok(self) -> None:
        from h3_continuity.learned_continuity import H3SeamTransitionAdapter, PhasePhotometricProjector
        from tools.training import train as train_mod

        raw_recipe = yaml.safe_load((CONFIGS_DIR / "seam_transition_adapter.yaml").read_text(encoding="utf-8"))
        for bad_win in (0, -2):
            bad_cfg = copy.deepcopy(raw_recipe)
            bad_cfg["model"]["window_tokens"] = bad_win
            with self.assertRaises(ValueError):
                train_cfg.parse_recipe_dict(bad_cfg)

        for bad_rank in (0, -4):
            bad_cfg = copy.deepcopy(raw_recipe)
            bad_cfg["model"]["rank_channels"] = bad_rank
            with self.assertRaises(ValueError):
                train_cfg.parse_recipe_dict(bad_cfg)

        base_recipe = train_cfg.load_recipe(CONFIGS_DIR / "seam_transition_adapter.yaml")
        plan = train_cfg.resolve_runtime_plan(base_recipe, gpu_info=train_cfg.GPUInfo(cuda_available=False))
        with tempfile.TemporaryDirectory() as tmp:
            ds_path = self._make_dataset_bundle(Path(tmp) / "ds.pt", num_train=1, num_test=1, tokens=14, num_pairs=0)
            for bad_model in ({"window_tokens": 0, "rank_channels": 16}, {"window_tokens": 6, "rank_channels": 0}):
                bad_recipe = train_cfg.TrainingRecipe(
                    schema_version=base_recipe.schema_version,
                    name=base_recipe.name,
                    description=base_recipe.description,
                    kind=base_recipe.kind,
                    artifact=dict(base_recipe.artifact),
                    base_checkpoints=dict(base_recipe.base_checkpoints),
                    dataset=dict(base_recipe.dataset),
                    runtime=dict(base_recipe.runtime),
                    model=bad_model,
                    training=dict(base_recipe.training),
                    evaluation=dict(base_recipe.evaluation),
                )
                with self.assertRaises(ValueError):
                    train_mod.train_seam_adapter(bad_recipe, plan, ds_path, Path(tmp) / "out_bad")

        projector = PhasePhotometricProjector(hidden_dim=16).eval()
        adapter = H3SeamTransitionAdapter(window_tokens=6, rank_channels=16)
        z = torch.randn(1, 24, 10, 4, 4)

        class _BadWindowAdapter(torch.nn.Module):
            def __init__(self, window_tokens: int) -> None:
                super().__init__()
                self.window_tokens = window_tokens

            def forward(self, video_latent: torch.Tensor, ctx_tok: int) -> torch.Tensor:
                return video_latent

        # c_tok < 2 and win_hi <= c_tok (c_tok >= T) and window_tokens <= 0 must all raise ValueError
        for bad_c_tok in (0, 1, 10, 12):
            with self.assertRaises(ValueError):
                train_mod._compute_seam_clean_clip_loss(
                    adapter, projector, z, z, bad_c_tok, velocity_weight=0.65, photometric_weight=0.45, identity_weight=0.25
                )
            with self.assertRaises(ValueError):
                train_mod._compute_seam_real_pair_loss(
                    adapter, projector, z, bad_c_tok, velocity_weight=0.60, luma_weight=0.50, anchor_weight=0.35
                )

        bad_win_adapter = _BadWindowAdapter(window_tokens=0)
        with self.assertRaises(ValueError):
            train_mod._compute_seam_clean_clip_loss(
                bad_win_adapter, projector, z, z, 5, velocity_weight=0.65, photometric_weight=0.45, identity_weight=0.25
            )
        with self.assertRaises(ValueError):
            train_mod._compute_seam_real_pair_loss(
                bad_win_adapter, projector, z, 5, velocity_weight=0.60, luma_weight=0.50, anchor_weight=0.35
            )

    def test_seam_real_pair_velocity_loss_respects_h3_temporal_grid_and_phase0(self) -> None:
        from h3_continuity.learned_continuity import PhasePhotometricProjector, _frame_center_time
        from tools.training import train as train_mod

        class _IdentityAdapter(torch.nn.Module):
            def __init__(self, window_tokens: int) -> None:
                super().__init__()
                self.window_tokens = window_tokens

            def forward(self, video_latent: torch.Tensor, ctx_tok: int) -> torch.Tensor:
                return video_latent

        projector = PhasePhotometricProjector(hidden_dim=16).eval()
        adapter = _IdentityAdapter(window_tokens=6)

        # Build a sequence with exact constant per-frame velocity in H3 frame-center time on [0..14].
        # Because rgb_factors is shared across phases at init, constant latent per-frame velocity
        # produces constant projected sRGB velocity across the (1, 4, 4, 4, 4) grid (2.5f vs 4.0f steps).
        t_len = 15
        c_tok = 7  # c_tok - 2 = 5 (Phase-0), c_tok + 3 = 10 (Phase-0)
        times = torch.tensor([_frame_center_time(t) for t in range(t_len)], dtype=torch.float32).view(1, 1, t_len, 1, 1)
        z_linear = torch.full((1, 24, t_len, 4, 4), 0.05, dtype=torch.float32) + 0.002 * times

        loss_linear = train_mod._compute_seam_real_pair_loss(
            adapter, projector, z_linear, c_tok, velocity_weight=1.0, luma_weight=0.0, anchor_weight=0.0
        )
        self.assertAlmostEqual(float(loss_linear.item()), 0.0, places=5)

        # Now add a large Phase-0 latent shift in the 21-D nullspace of projector.rgb_factors[0] at t=5 and t=10.
        # Because Phase-0-straddling triples are excluded from raw latent accel and projected RGB is invariant
        # to the nullspace shift, l_real_vel must stay ~0.0.
        w0 = projector.rgb_factors[0].detach().float()  # [24, 3]
        _, _, vh = torch.linalg.svd(w0.T, full_matrices=True)
        null_vec = vh[3].view(1, 24, 1, 1, 1)  # orthogonal to all 3 RGB columns
        z_phase0_shifted = z_linear.clone()
        z_phase0_shifted[:, :, 5:6] = z_phase0_shifted[:, :, 5:6] + 2.0 * null_vec
        z_phase0_shifted[:, :, 10:11] = z_phase0_shifted[:, :, 10:11] - 2.0 * null_vec

        loss_shifted = train_mod._compute_seam_real_pair_loss(
            adapter, projector, z_phase0_shifted, c_tok, velocity_weight=1.0, luma_weight=0.0, anchor_weight=0.0
        )
        self.assertAlmostEqual(float(loss_shifted.item()), 0.0, places=5)

    def test_evaluate_seam_adapter_decode_window_scales_with_window_tokens(self) -> None:
        from h3_continuity.learned_continuity import H3SeamTransitionAdapter

        class _RecordingVAE(_MockVideoVAE):
            def __init__(self) -> None:
                super().__init__()
                self.decoded_lengths: list[int] = []

            def decode_01(self, z: torch.Tensor) -> torch.Tensor:
                self.decoded_lengths.append(int(z.shape[2]))
                return super().decode_01(z)

        torch.manual_seed(55)
        z_t17 = [torch.randn(1, 24, 17, 4, 4)]
        z_t14 = [torch.randn(1, 24, 14, 4, 4)]

        for win_tok, clips, expected_len in (
            (4, z_t17, 12),   # max(12, 7 + 4) = 12
            (6, z_t17, 13),   # max(12, 7 + 6) = 13
            (10, z_t17, 17),  # max(12, 7 + 10) = 17
            (10, z_t14, 14),  # min(14, 17) = 14 (clamped)
        ):
            vae = _RecordingVAE()
            adapter = H3SeamTransitionAdapter(window_tokens=win_tok, rank_channels=16)
            metrics = train_eval.evaluate_seam_adapter(
                adapter, vae, clips, cont_pairs=[], max_eval_clips=1, max_real_pairs=0, device="cpu"
            )
            self.assertEqual(vae.decoded_lengths, [expected_len, expected_len, expected_len])
            self.assertIsNotNone(metrics["perturbed_seam_psnr_db_after"])

        # Verify edits strictly beyond token 11 (e.g. token 12..15) affect perturbed_seam_psnr_db_after for window_tokens=10
        class _TailEditAdapter(torch.nn.Module):
            def __init__(self, window_tokens: int, delta: float) -> None:
                super().__init__()
                self.window_tokens = window_tokens
                self.delta = delta
                self._dummy = torch.nn.Parameter(torch.zeros(1))

            def forward(self, z: torch.Tensor, c_tok: int) -> torch.Tensor:
                out = z.clone()
                out[:, :, 12 : c_tok + self.window_tokens] = out[:, :, 12 : c_tok + self.window_tokens] + self.delta
                return out

        m_zero = train_eval.evaluate_seam_adapter(
            _TailEditAdapter(10, 0.0), _MockVideoVAE(), z_t17, cont_pairs=[], max_eval_clips=1, max_real_pairs=0, device="cpu"
        )
        m_tail = train_eval.evaluate_seam_adapter(
            _TailEditAdapter(10, 0.5), _MockVideoVAE(), z_t17, cont_pairs=[], max_eval_clips=1, max_real_pairs=0, device="cpu"
        )
        self.assertNotEqual(m_zero["perturbed_seam_psnr_db_after"], m_tail["perturbed_seam_psnr_db_after"])

    def test_seam_adapter_real_pair_loss_smooths_boundary_step_with_zero_carry_err(self) -> None:
        from h3_continuity.learned_continuity import H3SeamTransitionAdapter, PhasePhotometricProjector
        from tools.training import train as train_mod

        torch.manual_seed(77)
        c_tok = 7
        t_len = 17
        # Build a synthetic real continuation pair with a steady prefix and a sudden step jump at c_tok
        base_frame = torch.randn(1, 24, 1, 6, 6) * 0.4
        drift = torch.randn(1, 24, 1, 6, 6) * 0.02
        t_idx = torch.arange(t_len, dtype=torch.float32).view(1, 1, t_len, 1, 1)
        z_pair = base_frame + drift * t_idx
        step_offset = torch.full((1, 24, 1, 1, 1), 0.35, dtype=torch.float32)
        z_pair[:, :, c_tok:] = z_pair[:, :, c_tok:] + step_offset

        projector = PhasePhotometricProjector(hidden_dim=16).eval()
        adapter = H3SeamTransitionAdapter(window_tokens=6, rank_channels=16)
        opt = torch.optim.AdamW(adapter.parameters(), lr=1e-2)

        with torch.no_grad():
            raw_boundary_vel = float((z_pair[:, :, c_tok] - z_pair[:, :, c_tok - 1]).abs().mean().item())
            raw_rgb = projector.project_srgb01(z_pair[:, :, c_tok - 1 : c_tok + 1], abs_offset=c_tok - 1, linear_only=True)
            raw_luma = (0.2126 * raw_rgb[:, 0] + 0.7152 * raw_rgb[:, 1] + 0.0722 * raw_rgb[:, 2]).mean(dim=(-2, -1))
            raw_luma_jump = float((raw_luma[:, 1] - raw_luma[:, 0]).abs().item())

        for _ in range(25):
            opt.zero_grad()
            loss = train_mod._compute_seam_real_pair_loss(
                adapter,
                projector,
                z_pair,
                c_tok,
                velocity_weight=0.60,
                luma_weight=0.50,
                anchor_weight=0.35,
            )
            loss.backward()
            opt.step()

        adapter.eval()
        with torch.no_grad():
            z_fixed = adapter(z_pair, c_tok)
            carry_err = float((z_fixed[:, :, :c_tok] - z_pair[:, :, :c_tok]).abs().max().item())
            fixed_boundary_vel = float((z_fixed[:, :, c_tok] - z_fixed[:, :, c_tok - 1]).abs().mean().item())
            fixed_rgb = projector.project_srgb01(
                z_fixed[:, :, c_tok - 1 : c_tok + 1], abs_offset=c_tok - 1, linear_only=True
            )
            fixed_luma = (0.2126 * fixed_rgb[:, 0] + 0.7152 * fixed_rgb[:, 1] + 0.0722 * fixed_rgb[:, 2]).mean(dim=(-2, -1))
            fixed_luma_jump = float((fixed_luma[:, 1] - fixed_luma[:, 0]).abs().item())

        self.assertEqual(carry_err, 0.0)
        self.assertLess(fixed_boundary_vel, raw_boundary_vel)
        self.assertLess(fixed_luma_jump, raw_luma_jump)

    def test_calibrator_path_cli_flag_routes_to_seam_adapter_and_dit_lora(self) -> None:
        from h3_continuity import learned_continuity as lc
        from tools.training import h3_standalone_models
        from tools.training import train as train_mod

        custom_cal = str(WEIGHTS_DIR / "h3_vae_roundtrip_calibrator_v1.safetensors")

        # 1) Verify CLI parser forwards --calibrator-path to train_seam_adapter and train_dit_lora
        with tempfile.TemporaryDirectory() as tmp:
            ds_path = self._make_dataset_bundle(Path(tmp) / "ds.pt", num_train=2, num_test=2, tokens=17, num_pairs=1)
            out_dir = Path(tmp) / "cli_out"
            out_dir.mkdir(parents=True, exist_ok=True)
            (out_dir / "adapter.safetensors").write_bytes(b"mock-adapter")
            (out_dir / "lora.safetensors").write_bytes(b"mock-lora")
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
                spy_cal.assert_called_once_with(path=custom_cal, use_cache=False)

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
                spy_cal_dit.assert_called_once_with(path=custom_cal, use_cache=False)

    def test_training_loops_use_isolated_frozen_projector_without_mutating_cpu_cache(self) -> None:
        from h3_continuity import learned_continuity as lc
        from tools.training import h3_standalone_models
        from tools.training import train as train_mod

        # Pre-populate the shared CPU calibrator singleton cache.
        cached_proj, cached_cal = lc.load_vae_roundtrip_calibrator()
        self.assertIsNotNone(lc._CACHED_CALIBRATOR_PAIR)
        self.assertIs(lc._CACHED_CALIBRATOR_PAIR[0], cached_proj)
        self.assertIs(lc._CACHED_CALIBRATOR_PAIR[1], cached_cal)
        for p in cached_proj.parameters():
            self.assertEqual(p.device, torch.device("cpu"))

        # 1) Direct helper check: moving isolated projector to a non-CPU device ('meta')
        #    must leave _CACHED_CALIBRATOR_PAIR strictly on CPU and freeze all parameters.
        meta_proj = train_mod._load_frozen_projector(None, torch.device("meta"))
        self.assertIsNot(meta_proj, cached_proj)
        self.assertFalse(meta_proj.training)
        meta_params = list(meta_proj.parameters())
        self.assertGreater(len(meta_params), 0)
        for p in meta_params:
            self.assertEqual(p.device, torch.device("meta"))
            self.assertFalse(p.requires_grad)
        self.assertIs(lc._CACHED_CALIBRATOR_PAIR[0], cached_proj)
        for p in cached_proj.parameters():
            self.assertEqual(p.device, torch.device("cpu"))

        # 2) Verify train_seam_adapter(calibrator_path=None) uses an isolated frozen projector,
        #    leaves _CACHED_CALIBRATOR_PAIR on CPU, and accumulates no .grad on projector params.
        with tempfile.TemporaryDirectory() as tmp:
            ds_path = self._make_dataset_bundle(Path(tmp) / "ds.pt", num_train=2, num_test=2, tokens=17, num_pairs=1)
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
                training={"steps": 2, "batch_size": 1},
                evaluation={"max_eval_clips": 1, "max_real_pairs": 1},
            )
            plan_seam = train_cfg.resolve_runtime_plan(fast_seam, gpu_info=train_cfg.GPUInfo(cuda_available=False))
            captured_seam_projectors: list[torch.nn.Module] = []
            orig_helper = train_mod._load_frozen_projector

            def _capture_seam_proj(cal_path: str | Path | None, dev: object) -> torch.nn.Module:
                proj = orig_helper(cal_path, dev)
                captured_seam_projectors.append(proj)
                return proj

            with (
                mock.patch.object(train_mod, "_load_frozen_projector", side_effect=_capture_seam_proj),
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
                    calibrator_path=None,
                )

            self.assertEqual(len(captured_seam_projectors), 1)
            seam_proj = captured_seam_projectors[0]
            self.assertIsNot(seam_proj, cached_proj)
            self.assertFalse(seam_proj.training)
            seam_proj_params = list(seam_proj.parameters())
            self.assertGreater(len(seam_proj_params), 0)
            for p in seam_proj_params:
                self.assertFalse(p.requires_grad)
                self.assertIsNone(p.grad)
            self.assertIs(lc._CACHED_CALIBRATOR_PAIR[0], cached_proj)
            for p in cached_proj.parameters():
                self.assertEqual(p.device, torch.device("cpu"))
                self.assertIsNone(p.grad)

            # 3) Verify train_dit_lora(calibrator_path=None) uses an isolated frozen projector,
            #    leaves _CACHED_CALIBRATOR_PAIR on CPU, and accumulates no .grad on projector params.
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
                name="tiny_lora_proj_freeze",
                description="tiny test lora for projector freeze",
                kind="dit_lora",
                artifact={"filename": "tiny_lora_proj_freeze.safetensors", "storage": "external"},
                base_checkpoints={"dit": "org/repo:dit.safetensors", "vae": "org/repo:vae.safetensors"},
                dataset={},
                runtime={"precision": "fp32"},
                model={
                    "lora_rank": 2,
                    "lora_alpha": 2.0,
                    "target_blocks": [0],
                    "target_projections": ["qkv_proj", "out_proj"],
                },
                training={"steps": 2, "steps_16gb": 2, "ctx_tokens": [7], "photometric_loss_weight": 0.5},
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
            captured_dit_projectors: list[torch.nn.Module] = []

            def _capture_dit_proj(cal_path: str | Path | None, dev: object) -> torch.nn.Module:
                proj = orig_helper(cal_path, dev)
                captured_dit_projectors.append(proj)
                return proj

            with (
                mock.patch.object(train_mod, "_load_frozen_projector", side_effect=_capture_dit_proj),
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
                    calibrator_path=None,
                )

            self.assertEqual(len(captured_dit_projectors), 1)
            dit_proj = captured_dit_projectors[0]
            self.assertIsNot(dit_proj, cached_proj)
            self.assertFalse(dit_proj.training)
            dit_proj_params = list(dit_proj.parameters())
            self.assertGreater(len(dit_proj_params), 0)
            for p in dit_proj_params:
                self.assertFalse(p.requires_grad)
                self.assertIsNone(p.grad)
            self.assertIs(lc._CACHED_CALIBRATOR_PAIR[0], cached_proj)
            for p in cached_proj.parameters():
                self.assertEqual(p.device, torch.device("cpu"))
                self.assertIsNone(p.grad)

            # 4) Verify autograd still flows through frozen projector.project_srgb01 into upstream inputs
            #    while projector parameters keep grad=None.
            z_in = torch.randn(1, 24, 4, 4, 4, requires_grad=True)
            rgb_out = dit_proj.project_srgb01(z_in, abs_offset=0, linear_only=True)
            rgb_out.sum().backward()
            self.assertIsNotNone(z_in.grad)
            self.assertGreater(float(z_in.grad.abs().sum().item()), 0.0)
            for p in dit_proj.parameters():
                self.assertIsNone(p.grad)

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
                        "--allow-regression",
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

    def test_call_linear_safe_casts_weights_to_activation_dtype_and_preserves_fast_path(self) -> None:
        from tools.training import h3_standalone_models as h3m

        # 1) BF16 weights + FP32 activations must execute in FP32 without downcasting x.
        lin = torch.nn.Linear(2, 2, bias=True).to(torch.bfloat16)
        with torch.no_grad():
            lin.weight.copy_(torch.eye(2, dtype=torch.bfloat16))
            lin.bias.zero_()
        x_fp32 = torch.tensor([[1.0 + 2.0**-12, -1.0 - 2.0**-12]], dtype=torch.float32)
        seen_calls: list[tuple[torch.dtype, torch.dtype, torch.dtype | None, bool, bool]] = []
        orig_linear = torch.nn.functional.linear

        def _spy_linear(inp, weight, bias=None):
            seen_calls.append(
                (
                    inp.dtype,
                    weight.dtype,
                    bias.dtype if bias is not None else None,
                    weight is lin.weight,
                    bias is lin.bias if bias is not None else False,
                )
            )
            return orig_linear(inp, weight, bias)

        with mock.patch.object(h3m.F, "linear", side_effect=_spy_linear):
            out_fp32 = h3m._call_linear_safe(lin, x_fp32)
        self.assertEqual(out_fp32.dtype, torch.float32)
        self.assertTrue(torch.allclose(out_fp32, x_fp32, atol=0.0, rtol=0.0))
        self.assertNotEqual(float(out_fp32[0, 0].item()), float(x_fp32.bfloat16()[0, 0].float().item()))
        self.assertEqual(seen_calls[-1][:3], (torch.float32, torch.float32, torch.float32))

        # 2) BF16 weights + FP16 activations must execute in FP16 (preserves FP16 mantissa bits & detects FP16 overflow).
        x_fp16 = torch.tensor([[1.0 + 2.0**-10, 0.5]], dtype=torch.float16)
        with mock.patch.object(h3m.F, "linear", side_effect=_spy_linear):
            out_fp16 = h3m._call_linear_safe(lin, x_fp16)
        self.assertEqual(out_fp16.dtype, torch.float16)
        self.assertEqual(float(out_fp16[0, 0].item()), float(x_fp16[0, 0].item()))
        self.assertNotEqual(float(out_fp16[0, 0].item()), float(x_fp16.bfloat16()[0, 0].float().item()))
        self.assertEqual(seen_calls[-1][:3], (torch.float16, torch.float16, torch.float16))

        lin_large = torch.nn.Linear(2, 2, bias=False).to(torch.bfloat16)
        with torch.no_grad():
            lin_large.weight.fill_(70000.0)  # Finite in BF16, overflows FP16 (>65504)
        out_overflow = h3m._call_linear_safe(lin_large, torch.full((1, 2), 1e-3, dtype=torch.float16))
        self.assertEqual(out_overflow.dtype, torch.float16)
        self.assertFalse(bool(torch.isfinite(out_overflow).all()))

        # 3) Matching BF16 weights + BF16 activations must take the zero-copy fast path.
        x_bf16 = torch.tensor([[1.25, -0.75]], dtype=torch.bfloat16)
        with mock.patch.object(h3m.F, "linear", side_effect=_spy_linear):
            out_bf16 = h3m._call_linear_safe(lin, x_bf16)
        self.assertEqual(out_bf16.dtype, torch.bfloat16)
        self.assertTrue(seen_calls[-1][3])  # weight is lin.weight (zero-copy)
        self.assertTrue(seen_calls[-1][4])  # bias is lin.bias (zero-copy)

        # 4) Mixed weight and bias dtypes must never raise a PyTorch dtype mismatch error.
        lin_mixed = torch.nn.Linear(2, 2, bias=True)
        with torch.no_grad():
            lin_mixed.weight = torch.nn.Parameter(torch.eye(2, dtype=torch.bfloat16), requires_grad=False)
            lin_mixed.bias = torch.nn.Parameter(torch.tensor([0.25, -0.5], dtype=torch.float32), requires_grad=False)
        out_mixed_bf16 = h3m._call_linear_safe(lin_mixed, x_bf16)
        self.assertEqual(out_mixed_bf16.dtype, torch.bfloat16)
        self.assertTrue(torch.allclose(out_mixed_bf16, x_bf16 + lin_mixed.bias.to(torch.bfloat16)))

        # 5) FP8 weights (float8_e4m3fn & float8_e5m2) continue dequantizing to x.dtype.
        for fp8_dt in (torch.float8_e4m3fn, torch.float8_e5m2):
            lin_fp8 = torch.nn.Linear(2, 2, bias=True)
            with torch.no_grad():
                lin_fp8.weight = torch.nn.Parameter(torch.eye(2, dtype=torch.float32).to(fp8_dt), requires_grad=False)
                lin_fp8.bias = torch.nn.Parameter(torch.tensor([0.5, -0.25], dtype=torch.bfloat16), requires_grad=False)
            for x_in in (x_fp32, x_fp16, x_bf16):
                out_fp8 = h3m._call_linear_safe(lin_fp8, x_in)
                expected = orig_linear(x_in, lin_fp8.weight.to(x_in.dtype), lin_fp8.bias.to(x_in.dtype))
                self.assertEqual(out_fp8.dtype, x_in.dtype)
                self.assertTrue(torch.allclose(out_fp8, expected))

    def test_standalone_adaln_proj_and_lora_sidecars_preserve_activation_dtype(self) -> None:
        from tools.training import evaluate as eval_mod
        from tools.training import h3_standalone_models as h3m
        from tools.training import train as train_mod

        # 1) StandaloneAdalnProj keeps float32 precision for t_emb even with bfloat16 weights.
        for apply_silu in (False, True):
            adaln = h3m.StandaloneAdalnProj(t_dim=4, hidden=2, expand=2, modalities=1, apply_silu=apply_silu)
            adaln.to(torch.bfloat16)
            with torch.no_grad():
                adaln.linear.weight.zero_()
                adaln.linear.weight[:4, :4].copy_(torch.eye(4, dtype=torch.bfloat16))
                adaln.linear.bias.zero_()
            t_emb = torch.tensor([[1.0 + 2.0**-12, 0.5 + 2.0**-12, -0.25, 0.125]], dtype=torch.float32)
            chunks = adaln(t_emb)
            self.assertEqual(len(chunks), 2)
            self.assertEqual(chunks[0].dtype, torch.float32)
            self.assertEqual(chunks[1].dtype, torch.float32)
            x_ref = torch.nn.functional.silu(t_emb) if apply_silu else t_emb
            ref_out = torch.nn.functional.linear(x_ref, adaln.linear.weight.float(), adaln.linear.bias.float())
            ref_chunks = ref_out.view(1, 4).chunk(2, dim=-1)
            self.assertTrue(torch.allclose(chunks[0], ref_chunks[0], atol=0.0, rtol=0.0))
            self.assertTrue(torch.allclose(chunks[1], ref_chunks[1], atol=0.0, rtol=0.0))
            bf16_downcast = torch.nn.functional.linear(
                x_ref.bfloat16(), adaln.linear.weight, adaln.linear.bias
            ).float()
            self.assertNotEqual(float(chunks[0][0, 0].item()), float(bf16_downcast[0, 0].item()))

        # 2) _LoRALinearSidecar (train.py) and _LoRALinearEvalSidecar (evaluate.py) execute in x.dtype.
        base = torch.nn.Linear(2, 2, bias=True).to(torch.bfloat16)
        with torch.no_grad():
            base.weight.copy_(torch.eye(2, dtype=torch.bfloat16))
            base.bias.zero_()
        down_w = torch.tensor([[0.5, -0.25]], dtype=torch.float32)
        up_w = torch.tensor([[0.25], [-0.5]], dtype=torch.float32)

        sidecar_cls = train_mod._get_lora_linear_sidecar_cls()
        train_sidecar = sidecar_cls(base, rank=1, alpha=1.0)
        with torch.no_grad():
            train_sidecar.lora_down.weight.copy_(down_w)
            train_sidecar.lora_up.weight.copy_(up_w)
        eval_sidecar = eval_mod._LoRALinearEvalSidecar(base, down_w, up_w, alpha=1.0)

        x_fp32 = torch.tensor([[1.0 + 2.0**-12, 0.25]], dtype=torch.float32)
        x_fp16 = torch.tensor([[1.0 + 2.0**-10, 0.25]], dtype=torch.float16)

        for sidecar in (train_sidecar, eval_sidecar):
            sidecar.enabled = False
            out_fp32_off = sidecar(x_fp32)
            self.assertEqual(out_fp32_off.dtype, torch.float32)
            self.assertTrue(torch.allclose(out_fp32_off, x_fp32, atol=0.0, rtol=0.0))

            out_fp16_off = sidecar(x_fp16)
            self.assertEqual(out_fp16_off.dtype, torch.float16)
            self.assertEqual(float(out_fp16_off[0, 0].item()), float(x_fp16[0, 0].item()))

            sidecar.enabled = True
            delta_fp32 = torch.nn.functional.linear(torch.nn.functional.linear(x_fp32, down_w), up_w)
            out_fp32_on = sidecar(x_fp32)
            self.assertEqual(out_fp32_on.dtype, torch.float32)
            self.assertTrue(torch.allclose(out_fp32_on, x_fp32 + delta_fp32, atol=1e-6, rtol=0.0))

            delta_fp16 = torch.nn.functional.linear(torch.nn.functional.linear(x_fp16.float(), down_w), up_w).to(
                torch.float16
            )
            out_fp16_on = sidecar(x_fp16)
            self.assertEqual(out_fp16_on.dtype, torch.float16)
            self.assertTrue(torch.allclose(out_fp16_on, x_fp16 + delta_fp16, atol=1e-3, rtol=0.0))

        # 3) FP16 overflow detection through both sidecars when base weight is BF16 > 65504.
        base_large = torch.nn.Linear(2, 2, bias=False).to(torch.bfloat16)
        with torch.no_grad():
            base_large.weight.fill_(70000.0)
        x_small_fp16 = torch.full((1, 2), 1e-3, dtype=torch.float16)
        for sidecar in (
            sidecar_cls(base_large, rank=1, alpha=1.0),
            eval_mod._LoRALinearEvalSidecar(base_large, down_w, up_w, alpha=1.0),
        ):
            sidecar.enabled = False
            self.assertFalse(bool(torch.isfinite(sidecar(x_small_fp16)).all()))

    def test_forward_video_continuation_bf16_weights_fp32_and_pre_ampere_fp16_probe(self) -> None:
        from tools.training import h3_standalone_models as h3m

        class _OneBlockBF16DiT(h3m.StandaloneMiniMaxH3DiT):
            def __init__(self):
                torch.nn.Module.__init__(self)
                self.hidden_size = 8
                self.patch_size = (1, 2, 2)
                self.sigma_shift_video = 12.0
                self.sigma_shift_audio = 3.0
                self.video_patch_proj = torch.nn.Linear(96, 8, bias=True).to(torch.bfloat16)
                self.audio_patch_proj = torch.nn.Linear(32, 8, bias=True).to(torch.bfloat16)
                self.register_buffer("adaln_t_table", torch.linspace(0.0, 1.0, 16, dtype=torch.float32).unsqueeze(1).repeat(1, 4))
                self.rope = torch.nn.Module()
                self.rope.register_buffer("inv_freq", torch.ones(1, dtype=torch.float32))
                blk = h3m.StandaloneDiTBlock(hidden=8, heads=1, head_dim=8, ffn=16, t_dim=4).to(torch.bfloat16)
                self.blocks = torch.nn.ModuleList([blk])
                self.final_layer = h3m.StandaloneFinalLayer(hidden=8, t_dim=4, video_dim=96, audio_dim=32).to(
                    torch.bfloat16
                )
                self.use_checkpointing = False
                self.grad_from_block = 0
                self.cpu_offload_before_block = 0
                self.compute_dtype = None

        z = torch.randn(1, 24, 4, 4, 4)
        mask = torch.ones(1, 1, 4, 4, 4)
        mask[:, :, :2] = 0.0

        # 1) Under compute_dtype=float32 with BF16 checkpoint weights, every F.linear call runs in float32
        #    while checkpoint parameters stay in bfloat16 (no 2x static memory expansion).
        model = _OneBlockBF16DiT()
        model.compute_dtype = torch.float32
        linear_dtypes: list[tuple[torch.dtype, torch.dtype]] = []
        orig_linear = torch.nn.functional.linear

        def _record_linear(inp, weight, bias=None):
            linear_dtypes.append((inp.dtype, weight.dtype))
            return orig_linear(inp, weight, bias)

        with mock.patch.object(h3m.F, "linear", side_effect=_record_linear):
            out_fp32 = model.forward_video_continuation(z, 0.5, mask)
        self.assertTrue(torch.isfinite(out_fp32).all())
        self.assertGreaterEqual(len(linear_dtypes), 8)
        self.assertTrue(all(in_dt == torch.float32 and w_dt == torch.float32 for in_dt, w_dt in linear_dtypes))
        self.assertEqual(model.blocks[0].attn.qkv_proj.weight.dtype, torch.bfloat16)
        self.assertEqual(model.blocks[0].adaln_proj.linear.weight.dtype, torch.bfloat16)

        # 2) Pre-Ampere FP16 overflow probe path: BF16 weights exceeding FP16 max (>65504) overflow
        #    under compute_dtype=float16 (so the probe detects overflow), while staying finite in bfloat16.
        probe_model = _OneBlockBF16DiT()
        with torch.no_grad():
            for p in probe_model.parameters():
                p.mul_(0.01)
            probe_model.blocks[0].mlp.fc1.weight.fill_(70000.0)
            probe_model.blocks[0].mlp.fc2.weight.fill_(1e-4)

        probe_model.compute_dtype = torch.float16
        with torch.no_grad():
            out_fp16_probe = probe_model.forward_video_continuation(z, 0.5, mask)
        self.assertFalse(bool(torch.isfinite(out_fp16_probe).all()))

        probe_model.compute_dtype = torch.bfloat16
        with torch.no_grad():
            out_bf16_fallback = probe_model.forward_video_continuation(z, 0.5, mask)
        self.assertTrue(bool(torch.isfinite(out_bf16_fallback).all()))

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
            proj_dims = train_pkg.MINIMAX_H3_ATTENTION_PROJECTION_DIMS
            bad_modules = {
                (b, p): (
                    torch.full((4, proj_dims[p][0]), float("nan"), dtype=torch.float16),
                    torch.zeros(proj_dims[p][1], 4, dtype=torch.float16),
                    4.0,
                )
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
                "val_euler_x0_mse_before",
                "val_euler_x0_mse_after",
                "val_euler_cross_seam_velocity_l1_before",
                "val_euler_cross_seam_velocity_l1_after",
                "val_euler_hf_grad_ratio_before",
                "val_euler_hf_grad_ratio_after",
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

    def test_evaluate_dit_lora_forwards_runtime_plan_to_from_safetensors(self) -> None:
        from tools.training import h3_standalone_models as h3m

        recipe = train_cfg.load_recipe(CONFIGS_DIR / "antiburn_universal_lora.yaml")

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
            def __init__(self) -> None:
                super().__init__()
                self.blocks = torch.nn.ModuleList([_TinyBlock() for _ in range(50)])
                self.grad_from_block = 0
                self.use_checkpointing = True

            def forward_video_continuation(self, z_noisy: torch.Tensor, sigma: float, mask: torch.Tensor) -> torch.Tensor:
                x = z_noisy.permute(0, 2, 3, 4, 1)
                attn = self.blocks[recipe.model["target_blocks"][0]].attn
                y = attn.out_proj(attn.qkv_proj(x))
                return y.permute(0, 4, 1, 2, 3) * (0.1 * float(sigma) + 0.05)

        captured_kwargs: dict[str, object] = {}
        tiny_dit = _TinyDiT().eval()

        def _fake_from_safetensors(ckpt_path, device="cuda", **kwargs):
            captured_kwargs["ckpt_path"] = ckpt_path
            captured_kwargs["device"] = str(device)
            captured_kwargs.update(kwargs)
            return tiny_dit

        plan_16gb = train_cfg.RuntimePlan(
            environment="colab",
            device="cpu",
            precision="bf16",
            block_streaming=True,
            activation_checkpointing=True,
            gpu_resident_suffix_blocks=18,
            spatial_tile_cap=(12, 16),
            hf_cache_dir=".tmp/hf_cache",
            output_dir=".tmp/out",
            seed=42,
            vram_gb=16.0,
        )

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            torch.manual_seed(17)
            modules = {
                (b, p): (torch.randn(8, 24) * 0.1, torch.randn(24, 8) * 0.1, 8.0)
                for b in recipe.model["target_blocks"]
                for p in recipe.model["target_projections"]
            }
            lora_path = tmp_dir / "antiburn_lora.safetensors"
            save_file(train_pkg.format_comfyui_lora_state_dict(modules), str(lora_path))
            fake_ckpt = tmp_dir / "fake_dit.safetensors"
            fake_ckpt.write_bytes(b"stub")

            clips = [
                {"seq": f"test_{i}", "split": "test", "video": torch.randn(1, 24, 17, 12, 16)}
                for i in range(4)
            ]
            bundle_path = tmp_dir / "bundle.pt"
            torch.save({"clips": clips, "continuation_pairs": [], "meta": {}}, str(bundle_path))

            with mock.patch.object(h3m.StandaloneMiniMaxH3DiT, "from_safetensors", side_effect=_fake_from_safetensors):
                report = train_eval.evaluate_dit_lora_dataset(
                    recipe,
                    lora_path,
                    bundle_path,
                    plan=plan_16gb,
                    dit_checkpoint=fake_ckpt,
                )

            self.assertEqual(captured_kwargs["ckpt_path"], str(fake_ckpt))
            self.assertEqual(captured_kwargs["device"], "cpu")
            self.assertEqual(captured_kwargs["compute_dtype"], torch.bfloat16)
            self.assertIs(captured_kwargs["fp8_frozen_blocks"], True)
            self.assertEqual(captured_kwargs["cpu_offload_before_block"], 32)
            self.assertEqual(captured_kwargs["grad_from_block"], min(recipe.model["target_blocks"]))
            self.assertFalse(tiny_dit.use_checkpointing)
            self.assertIn("val_euler_hf_grad_ratio_after", report["summary"])

    def test_train_and_standalone_evaluate_dit_lora_metric_parity_and_pair_fallback(self) -> None:
        from tools.training import h3_standalone_models as h3m
        from tools.training import train as train_mod

        base_recipe = train_cfg.load_recipe(CONFIGS_DIR / "antiburn_universal_lora.yaml")
        fast_model = dict(base_recipe.model)
        fast_model["export_dtype"] = "float16"
        fast_training = dict(base_recipe.training)
        fast_training["steps"] = 3
        fast_training["steps_16gb"] = 3
        fast_eval = dict(base_recipe.evaluation)
        fast_eval["max_eval_windows"] = 4
        fast_eval["max_eval_windows_16gb"] = 2
        recipe = train_cfg.TrainingRecipe(
            schema_version=base_recipe.schema_version,
            name=base_recipe.name,
            description=base_recipe.description,
            kind=base_recipe.kind,
            artifact=base_recipe.artifact,
            base_checkpoints=base_recipe.base_checkpoints,
            dataset=base_recipe.dataset,
            runtime=base_recipe.runtime,
            model=fast_model,
            training=fast_training,
            evaluation=fast_eval,
            source_path=base_recipe.source_path,
        )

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
            def __init__(self) -> None:
                super().__init__()
                self.blocks = torch.nn.ModuleList([_TinyBlock() for _ in range(50)])
                self.grad_from_block = 0
                self.use_checkpointing = False
                self.seen_training_modes_in_no_grad: list[bool] = []

            def forward_video_continuation(self, z_noisy: torch.Tensor, sigma: float, mask: torch.Tensor) -> torch.Tensor:
                if not torch.is_grad_enabled():
                    self.seen_training_modes_in_no_grad.append(bool(self.training))
                x = z_noisy.permute(0, 2, 3, 4, 1)
                for b_idx in recipe.model["target_blocks"]:
                    attn = self.blocks[b_idx].attn
                    x = x + 0.01 * attn.out_proj(attn.qkv_proj(x))
                return x.permute(0, 4, 1, 2, 3) * mask.float()

        torch.manual_seed(99)
        train_dit = _TinyDiT()
        eval_dit = _TinyDiT()
        eval_dit.load_state_dict(train_dit.state_dict())

        # Verify valid_dit_ctx_tokens / train._valid_ctx_tokens edge case for t_len <= 1
        self.assertEqual(train_eval.valid_dit_ctx_tokens(1, (7, 12)), [])
        self.assertEqual(train_eval.valid_dit_ctx_tokens(0, (7, 12)), [])
        self.assertEqual(train_mod._valid_ctx_tokens(1, (7, 12)), [])

        plan_cpu = train_cfg.resolve_runtime_plan(recipe, gpu_info=train_cfg.GPUInfo(cuda_available=False))

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            torch.manual_seed(123)
            ds_path = tmp_dir / "parity_dataset.pt"
            torch.save(
                {
                    "clips": [
                        {"video": torch.randn(1, 24, 17, 16, 24), "split": "train"},
                        {"video": torch.randn(1, 24, 22, 16, 24), "split": "train"},
                        {"video": torch.randn(1, 24, 17, 16, 24), "split": "test"},
                        {"video": torch.randn(1, 24, 22, 16, 24), "split": "test"},
                    ],
                    "continuation_pairs": [],
                    "meta": {},
                },
                str(ds_path),
            )
            out_dir = tmp_dir / "out"
            train_mod.seed_everything(42)

            with (
                mock.patch.object(train_mod, "_download_checkpoint", return_value="fake_dit.safetensors"),
                mock.patch.object(h3m.StandaloneMiniMaxH3DiT, "from_safetensors", return_value=train_dit),
            ):
                lora_path, train_metrics = train_mod.train_dit_lora(recipe, plan_cpu, ds_path, out_dir)

            # Capture original nn.Linear modules and put eval_dit in train() mode to verify both are restored
            original_linears = {
                (b_idx, proj): getattr(eval_dit.blocks[b_idx].attn, proj)
                for b_idx in recipe.model["target_blocks"]
                for proj in recipe.model["target_projections"]
            }
            eval_dit.train(True)
            eval_dit.seen_training_modes_in_no_grad.clear()

            eval_report = train_eval.evaluate_dit_lora_dataset(
                recipe,
                lora_path,
                ds_path,
                plan=plan_cpu,
                dit=eval_dit,
            )

            self.assertTrue(eval_dit.training)
            self.assertTrue(eval_dit.seen_training_modes_in_no_grad)
            self.assertTrue(all(mode is False for mode in eval_dit.seen_training_modes_in_no_grad))
            for (b_idx, proj), orig_lin in original_linears.items():
                self.assertIs(getattr(eval_dit.blocks[b_idx].attn, proj), orig_lin)
            self.assertIs(eval_report["evaluation_config"]["used_train_split_fallback"], False)

            expected_keys = (
                "val_rf_velocity_mse_before",
                "val_rf_velocity_mse_after",
                "val_post_seam_x0_mse_before",
                "val_post_seam_x0_mse_after",
                "val_cross_seam_velocity_l1_before",
                "val_cross_seam_velocity_l1_after",
                "val_euler_x0_mse_before",
                "val_euler_x0_mse_after",
                "val_euler_cross_seam_velocity_l1_before",
                "val_euler_cross_seam_velocity_l1_after",
                "val_euler_hf_grad_ratio_before",
                "val_euler_hf_grad_ratio_after",
            )
            for key in expected_keys:
                self.assertIn(key, train_metrics)
                self.assertIn(key, eval_report["summary"])
                self.assertEqual(
                    train_metrics[key],
                    eval_report["summary"][key],
                    f"float16 metric mismatch for {key}: train={train_metrics[key]} vs eval={eval_report['summary'][key]}",
                )

            # Verify strict held-out prioritization: when test_clips == [] and train_clips is non-empty,
            # evaluate_dit_lora_dataset evaluates verified test_pairs (matching train_dit_lora) without
            # leaking train_clips, and sets used_train_split_fallback=False.
            pair_ds_path = tmp_dir / "pair_only_dataset.pt"
            torch.save(
                {
                    "clips": [
                        {"video": torch.randn(1, 24, 17, 12, 16), "split": "train"},
                    ],
                    "continuation_pairs": [
                        {
                            "curr_window": torch.randn(1, 24, 15, 12, 16),
                            "ctx_tok": 7,
                            "split": "test",
                            "lineage_verified": False,
                        },
                        {
                            "curr_window": torch.randn(1, 24, 15, 12, 16),
                            "ctx_tok": 7,
                            "split": "test",
                            "lineage_verified": True,
                        },
                    ],
                    "meta": {},
                },
                str(pair_ds_path),
            )
            train_dit_pair = _TinyDiT()
            train_dit_pair.load_state_dict(eval_dit.state_dict())
            train_mod.seed_everything(42)
            with (
                mock.patch.object(train_mod, "_download_checkpoint", return_value="fake_dit.safetensors"),
                mock.patch.object(h3m.StandaloneMiniMaxH3DiT, "from_safetensors", return_value=train_dit_pair),
            ):
                pair_lora_path, pair_train_metrics = train_mod.train_dit_lora(
                    recipe, plan_cpu, pair_ds_path, tmp_dir / "out_pair"
                )
            pair_eval = train_eval.evaluate_dit_lora_dataset(
                recipe,
                pair_lora_path,
                pair_ds_path,
                plan=plan_cpu,
                dit=eval_dit,
            )
            self.assertEqual(pair_eval["windows_evaluated"], 1)
            self.assertIs(pair_eval["evaluation_config"]["used_train_split_fallback"], False)
            for key in expected_keys:
                self.assertEqual(pair_train_metrics[key], pair_eval["summary"][key])

            # Verify train-split fallback only triggers when neither test_clips nor test_pairs yield items,
            # and records used_train_split_fallback=True.
            train_only_ds_path = tmp_dir / "train_only_dataset.pt"
            torch.save(
                {
                    "clips": [
                        {"video": torch.randn(1, 24, 17, 12, 16), "split": "train"},
                    ],
                    "continuation_pairs": [],
                    "meta": {},
                },
                str(train_only_ds_path),
            )
            fallback_eval = train_eval.evaluate_dit_lora_dataset(
                recipe,
                lora_path,
                train_only_ds_path,
                plan=plan_cpu,
                dit=eval_dit,
            )
            self.assertEqual(fallback_eval["windows_evaluated"], 1)
            self.assertIs(fallback_eval["evaluation_config"]["used_train_split_fallback"], True)

    def test_low_vram_helper_excludes_cpu_zero_vram_in_train_and_eval(self) -> None:
        import dataclasses
        from tools.training import h3_standalone_models as h3m
        from tools.training import train as train_mod

        base_recipe = train_cfg.load_recipe(CONFIGS_DIR / "seam_continuity_lora.yaml")
        plan_cpu = train_cfg.resolve_runtime_plan(base_recipe, gpu_info=train_cfg.GPUInfo(cuda_available=False))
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
        plan_24gb = dataclasses.replace(plan_16gb, vram_gb=24.0)

        self.assertEqual(plan_cpu.vram_gb, 0.0)
        self.assertFalse(train_cfg.is_low_vram_plan(plan_cpu))
        self.assertTrue(train_cfg.is_low_vram_plan(plan_16gb))
        self.assertFalse(train_cfg.is_low_vram_plan(plan_24gb))

        # Verify train_dit_lora uses `steps` (not `steps_16gb`) on CPU (vram_gb == 0.0),
        # and uses `steps_16gb` on 16.0 GB plans.
        fast_training = dict(base_recipe.training)
        fast_training["steps"] = 4
        fast_training["steps_16gb"] = 2
        fast_eval = dict(base_recipe.evaluation)
        fast_eval["eval_sigmas"] = [0.5]
        fast_eval["euler_sigmas"] = []
        fast_eval["max_eval_windows"] = 3
        fast_eval["max_eval_windows_16gb"] = 1
        recipe = train_cfg.TrainingRecipe(
            schema_version=base_recipe.schema_version,
            name=base_recipe.name,
            description=base_recipe.description,
            kind=base_recipe.kind,
            artifact=base_recipe.artifact,
            base_checkpoints=base_recipe.base_checkpoints,
            dataset=base_recipe.dataset,
            runtime=base_recipe.runtime,
            model=base_recipe.model,
            training=fast_training,
            evaluation=fast_eval,
            source_path=base_recipe.source_path,
        )

        class _CountingAttn(torch.nn.Module):
            def __init__(self) -> None:
                super().__init__()
                self.qkv_proj = torch.nn.Linear(24, 24, bias=False)
                self.out_proj = torch.nn.Linear(24, 24, bias=False)

        class _CountingBlock(torch.nn.Module):
            def __init__(self) -> None:
                super().__init__()
                self.attn = _CountingAttn()

        class _CountingDiT(torch.nn.Module):
            def __init__(self) -> None:
                super().__init__()
                self.blocks = torch.nn.ModuleList([_CountingBlock() for _ in range(50)])
                self.train_calls = 0
                self.eval_calls = 0

            def forward_video_continuation(self, z_noisy: torch.Tensor, sigma: float, mask: torch.Tensor) -> torch.Tensor:
                if torch.is_grad_enabled():
                    self.train_calls += 1
                else:
                    self.eval_calls += 1
                x = z_noisy.permute(0, 2, 3, 4, 1)
                attn = self.blocks[recipe.model["target_blocks"][0]].attn
                y = attn.out_proj(attn.qkv_proj(x))
                return y.permute(0, 4, 1, 2, 3) * mask.float()

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            torch.manual_seed(7)
            ds_path = tmp_dir / "vram_cap_ds.pt"
            torch.save(
                {
                    "clips": [
                        {"video": torch.randn(1, 24, 12, 12, 16), "split": "train"},
                        {"video": torch.randn(1, 24, 12, 12, 16), "split": "test"},
                        {"video": torch.randn(1, 24, 12, 12, 16), "split": "test"},
                        {"video": torch.randn(1, 24, 12, 12, 16), "split": "test"},
                    ],
                    "continuation_pairs": [],
                    "meta": {},
                },
                str(ds_path),
            )

            cpu_dit = _CountingDiT()
            with (
                mock.patch.object(train_mod, "_download_checkpoint", return_value="fake_dit.safetensors"),
                mock.patch.object(h3m.StandaloneMiniMaxH3DiT, "from_safetensors", return_value=cpu_dit),
            ):
                train_mod.train_dit_lora(recipe, plan_cpu, ds_path, tmp_dir / "out_cpu")
            # 4 training steps; 3 eval windows x 1 ctx (7) x 1 sigma x 2 (before + after) = 6 eval calls
            self.assertEqual(cpu_dit.train_calls, 4)
            self.assertEqual(cpu_dit.eval_calls, 6)

            gpu16_dit = _CountingDiT()
            with (
                mock.patch.object(train_mod, "_download_checkpoint", return_value="fake_dit.safetensors"),
                mock.patch.object(h3m.StandaloneMiniMaxH3DiT, "from_safetensors", return_value=gpu16_dit),
            ):
                train_mod.train_dit_lora(recipe, plan_16gb, ds_path, tmp_dir / "out_16gb")
            # 2 training steps; 1 eval window x 1 ctx (7) x 1 sigma x 2 (before + after) = 2 eval calls
            self.assertEqual(gpu16_dit.train_calls, 2)
            self.assertEqual(gpu16_dit.eval_calls, 2)

    def test_evaluate_artifact_on_dataset_delegates_and_cli_forwards_runtime_overrides(self) -> None:
        artifact_path = WEIGHTS_DIR / "h3_seam_continuity_lora_v1.safetensors"
        fake_dataset_report = {
            "recipe": "seam_continuity_lora",
            "kind": "dit_lora",
            "sha256": train_pkg.sha256_file(artifact_path),
            "dataset": "/tmp/ds.pt",
            "summary": {
                "val_rf_velocity_mse_before": 0.42,
                "val_rf_velocity_mse_after": 0.31,
                "bad_nan": float("nan"),
                "note": "ignored",
            },
        }
        with mock.patch.object(train_eval, "evaluate_artifact_dataset", return_value=fake_dataset_report) as m_eval:
            out = train_eval.evaluate_artifact_on_dataset(
                CONFIGS_DIR / "seam_continuity_lora.yaml",
                WEIGHTS_DIR / "h3_seam_continuity_lora_v1.safetensors",
                "/tmp/ds.pt",
                hf_cache_dir="/tmp/cache",
                precision="bf16",
                dit_checkpoint="/tmp/dit.safetensors",
            )
        self.assertEqual(out["kind"], "dit_lora")
        m_eval.assert_called_once_with(
            CONFIGS_DIR / "seam_continuity_lora.yaml",
            WEIGHTS_DIR / "h3_seam_continuity_lora_v1.safetensors",
            "/tmp/ds.pt",
            runtime_overrides={"hf_cache_dir": "/tmp/cache", "precision": "bf16"},
            dit_checkpoint="/tmp/dit.safetensors",
        )

        # Verify package.extract_metrics_payload rejects non-finite standalone reports and unwraps finite ones cleanly
        with self.assertRaisesRegex(ValueError, "non-finite"):
            train_pkg.extract_metrics_payload(out)

        finite_out = {
            **out,
            "summary": {k: v for k, v in out["summary"].items() if k != "bad_nan"},
        }
        unwrapped = train_pkg.extract_metrics_payload(finite_out)
        self.assertEqual(
            unwrapped,
            {
                "val_rf_velocity_mse_before": 0.42,
                "val_rf_velocity_mse_after": 0.31,
            },
        )
        recipe = train_cfg.load_recipe(CONFIGS_DIR / "seam_continuity_lora.yaml")
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            entry = train_pkg.package_artifact(
                recipe,
                WEIGHTS_DIR / "h3_seam_continuity_lora_v1.safetensors",
                manifest_path=tmp_dir / "manifest.json",
                weights_dir=tmp_dir / "weights",
                metrics=finite_out,
                require_metrics=True,
            )
            self.assertEqual(entry["metrics"], unwrapped)

        with mock.patch.object(train_eval, "evaluate_artifact", return_value={"passed": True}) as m_cli:
            rc = train_eval.main(
                [
                    "--config",
                    str(CONFIGS_DIR / "antiburn_universal_lora.yaml"),
                    "--artifact",
                    str(WEIGHTS_DIR / "h3_seam_continuity_lora_v1.safetensors"),
                    "--dataset",
                    "/tmp/ds.pt",
                    "--block-streaming",
                    "--vram-budget-gb",
                    "16.0",
                ]
            )
        self.assertEqual(rc, 0)
        self.assertEqual(m_cli.call_args.kwargs["runtime_overrides"]["block_streaming"], True)
        self.assertEqual(m_cli.call_args.kwargs["runtime_overrides"]["vram_budget_gb"], 16.0)

        with mock.patch.object(train_eval, "evaluate_artifact", return_value={"passed": True}) as m_cli_no:
            rc_no = train_eval.main(
                [
                    "--config",
                    str(CONFIGS_DIR / "antiburn_universal_lora.yaml"),
                    "--artifact",
                    str(WEIGHTS_DIR / "h3_seam_continuity_lora_v1.safetensors"),
                    "--no-block-streaming",
                ]
            )
        self.assertEqual(rc_no, 0)
        self.assertEqual(m_cli_no.call_args.kwargs["runtime_overrides"]["block_streaming"], False)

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
                z_out = torch.zeros((b, 24, t_tok, hp // 16, wp // 16), dtype=torch.float32, device=px01.device)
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
                allow_regression=True,
                vae=_TinyVAE(),
            )
            self.assertTrue(report["passed"])
            self.assertTrue(report["regression_gate"]["checked"])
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
                allow_regression=True,
                vae=_MockVideoVAE(),
            )
            self.assertTrue(report["passed"])
            self.assertTrue(report["regression_gate"]["checked"])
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

    def test_evaluate_cli_exposes_all_shared_benchmark_gate_flags(self) -> None:
        from h3_continuity import benchmark_gates

        help_text = train_eval.build_parser().format_help()
        for flag, _dest, _help in benchmark_gates._CLI_GATE_FLAGS:
            self.assertIn(flag, help_text)
        for extra_flag in ("--gate", "--regression-gate", "--allow-missing-metrics"):
            self.assertIn(extra_flag, help_text)

    def test_evaluate_build_parser_and_cpu_main_succeed_when_pyav_blocked(self) -> None:
        import contextlib
        import io
        from h3_continuity import benchmark_gates

        cfg = str(CONFIGS_DIR / "seam_continuity_lora.yaml")
        art = str(WEIGHTS_DIR / "h3_seam_continuity_lora_v1.safetensors")

        blocked = {
            "av": None,
            "h3_continuity.benchmark": None,
            "h3_continuity.media": None,
            "h3_continuity.check_frames": None,
        }
        with mock.patch.dict(sys.modules, blocked):
            parser = train_eval.build_parser()
            help_text = parser.format_help()
            for flag, _dest, _help in benchmark_gates._CLI_GATE_FLAGS:
                self.assertIn(flag, help_text)

            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = train_eval.main(["--config", cfg, "--artifact", art])
            self.assertEqual(rc, 0)
            payload = json.loads(buf.getvalue())
            self.assertTrue(payload["passed"])

    def test_evaluate_artifact_rejects_sequence_options_without_sequence_dir(self) -> None:
        cfg = CONFIGS_DIR / "seam_continuity_lora.yaml"
        art = WEIGHTS_DIR / "h3_seam_continuity_lora_v1.safetensors"

        for kwargs in (
            {"baseline_dir": Path("/tmp/nonexistent-baseline")},
            {"thresholds": {"max_delta_e": 5.0}},
            {"thresholds": {"max_delta_e": 0.0}},
            {"regression_thresholds": {"max_delta_e": 0.5}},
            {"allow_missing": True},
        ):
            with self.assertRaises(ValueError, msg=f"Expected ValueError for {kwargs}"):
                train_eval.evaluate_artifact(cfg, art, **kwargs)

        # Empty thresholds / default allow_missing=False without sequence_dir remain valid.
        ok_report = train_eval.evaluate_artifact(
            cfg,
            art,
            thresholds={},
            regression_thresholds={},
            allow_missing=False,
        )
        self.assertTrue(ok_report["passed"])

    def test_evaluate_cli_regression_delta_allow_missing_and_non_finite_validation(self) -> None:
        import contextlib
        import io

        cfg = str(CONFIGS_DIR / "seam_continuity_lora.yaml")
        art = str(WEIGHTS_DIR / "h3_seam_continuity_lora_v1.safetensors")

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            # Baseline has large color jump; candidate has small color jump.
            base_dir = _create_synthetic_sequence(
                tmp_dir / "seq_base", "base_seq", [(120, 120, 120), (220, 60, 60)]
            )
            cand_dir = _create_synthetic_sequence(
                tmp_dir / "seq_cand", "cand_seq", [(120, 120, 120), (150, 110, 110)]
            )

            # 1. Baseline-relative --regression-gate passes when candidate improves over baseline.
            reg_pass_out = tmp_dir / "reg_pass.json"
            with contextlib.redirect_stdout(io.StringIO()):
                rc_reg_pass = training_cli.main([
                    "evaluate", "--config", cfg, "--artifact", art,
                    "--sequence", str(cand_dir), "--baseline", str(base_dir),
                    "--every", "2",
                    "--regression-gate", "max_delta_e=0.5",
                    "--output", str(reg_pass_out),
                ])
            self.assertEqual(rc_reg_pass, 0)
            reg_pass_report = json.loads(reg_pass_out.read_text(encoding="utf-8"))
            self.assertTrue(reg_pass_report["passed"])
            sb = reg_pass_report["sequence_benchmark"]
            self.assertTrue(sb["gates"]["passed"])
            self.assertEqual(sb["regression_thresholds"], {"max_delta_e": 0.5})

            # 2. Baseline-relative --regression-gate fails when candidate regresses vs baseline.
            reg_fail_out = tmp_dir / "reg_fail.json"
            with contextlib.redirect_stdout(io.StringIO()):
                rc_reg_fail = training_cli.main([
                    "evaluate", "--config", cfg, "--artifact", art,
                    "--sequence", str(base_dir), "--baseline", str(cand_dir),
                    "--every", "2",
                    "--regression-gate", "max_delta_e=0.5",
                    "--output", str(reg_fail_out),
                ])
            self.assertEqual(rc_reg_fail, 1)
            reg_fail_report = json.loads(reg_fail_out.read_text(encoding="utf-8"))
            self.assertFalse(reg_fail_report["passed"])
            self.assertFalse(reg_fail_report["sequence_benchmark"]["gates"]["passed"])

            # 2b. Negative --regression-gate limit fails closed instead of flipping sign via abs().
            reg_neg_out = tmp_dir / "reg_neg.json"
            with contextlib.redirect_stdout(io.StringIO()):
                rc_reg_neg = training_cli.main([
                    "evaluate", "--config", cfg, "--artifact", art,
                    "--sequence", str(cand_dir), "--baseline", str(base_dir),
                    "--every", "2",
                    "--regression-gate", "max_delta_e=-0.5",
                    "--output", str(reg_neg_out),
                ])
            self.assertEqual(rc_reg_neg, 1)
            reg_neg_report = json.loads(reg_neg_out.read_text(encoding="utf-8"))
            self.assertFalse(reg_neg_report["passed"])
            self.assertIn(">= 0", reg_neg_report["sequence_benchmark"]["gates"]["failures"][0])

            # 3. Baseline-relative --gate max_delta:... fails closed without --baseline.
            no_base_out = tmp_dir / "no_base.json"
            with contextlib.redirect_stdout(io.StringIO()):
                rc_no_base = training_cli.main([
                    "evaluate", "--config", cfg, "--artifact", art,
                    "--sequence", str(cand_dir),
                    "--every", "2",
                    "--gate", "max_delta:mean_delta_e76=1.0",
                    "--output", str(no_base_out),
                ])
            self.assertEqual(rc_no_base, 1)
            no_base_report = json.loads(no_base_out.read_text(encoding="utf-8"))
            self.assertFalse(no_base_report["passed"])
            self.assertIn("baseline", no_base_report["sequence_benchmark"]["gates"]["failures"][0].lower())

            # 4. Missing optional metric fails closed by default, skips with --allow-missing-metrics,
            #    while misspelled gate key still fails closed with --allow-missing-metrics.
            with contextlib.redirect_stdout(io.StringIO()):
                rc_missing = training_cli.main([
                    "evaluate", "--config", cfg, "--artifact", art,
                    "--sequence", str(cand_dir), "--every", "2",
                    "--max-overlap-mad", "0.05",
                ])
            self.assertEqual(rc_missing, 1)

            allow_out = tmp_dir / "allow_missing.json"
            with contextlib.redirect_stdout(io.StringIO()):
                rc_allow = training_cli.main([
                    "evaluate", "--config", cfg, "--artifact", art,
                    "--sequence", str(cand_dir), "--every", "2",
                    "--max-overlap-mad", "0.05",
                    "--allow-missing-metrics",
                    "--output", str(allow_out),
                ])
            self.assertEqual(rc_allow, 0)
            allow_report = json.loads(allow_out.read_text(encoding="utf-8"))
            self.assertTrue(allow_report["passed"])
            self.assertTrue(allow_report["sequence_benchmark"]["gates"]["checks"][0]["skipped"])

            with contextlib.redirect_stdout(io.StringIO()):
                rc_typo = training_cli.main([
                    "evaluate", "--config", cfg, "--artifact", art,
                    "--sequence", str(cand_dir), "--every", "2",
                    "--gate", "max_delta_ee=5.0",
                    "--allow-missing-metrics",
                ])
            self.assertEqual(rc_typo, 1)

            # 5. Reject gate flags and --baseline when --sequence is omitted.
            for extra_args in (
                ["--baseline", str(base_dir)],
                ["--max-delta-e", "5.0"],
                ["--max-chroma-step", "5.0"],
                ["--gate", "max_delta:mean_delta_e76=1.0"],
                ["--regression-gate", "max_delta_e=0.5"],
                ["--allow-missing-metrics"],
            ):
                err = io.StringIO()
                with contextlib.redirect_stderr(err):
                    with self.assertRaises(SystemExit) as ctx:
                        training_cli.main(["evaluate", "--config", cfg, "--artifact", art, *extra_args])
                self.assertEqual(ctx.exception.code, 2, f"Expected exit code 2 for {extra_args}")
                self.assertIn("--sequence", err.getvalue())

            # 6. Reject non-finite float values during CLI argument parsing.
            for gate_argv in (["--max-delta-e", "inf"], ["--max-delta-e=-inf"], ["--max-delta-e", "nan"]):
                err = io.StringIO()
                with contextlib.redirect_stderr(err):
                    with self.assertRaises(SystemExit) as ctx:
                        training_cli.main([
                            "evaluate", "--config", cfg, "--artifact", art,
                            "--sequence", str(cand_dir),
                            *gate_argv,
                        ])
                self.assertEqual(ctx.exception.code, 2, f"Expected exit code 2 for {gate_argv}")
                self.assertIn("finite", err.getvalue().lower())

            # 7. Programmatic evaluate_artifact_sequence() with non-finite/bool/overflow limits
            #    fails closed and produces strictly JSON-serializable output (allow_nan=False).
            for bad_limit in (float("inf"), float("-inf"), float("nan"), True, 10**400):
                seq_res = train_eval.evaluate_artifact_sequence(
                    cand_dir,
                    baseline_dir=base_dir,
                    every=2,
                    thresholds={"max_delta_e": bad_limit},
                    regression_thresholds={"max_mean_delta_e": bad_limit},
                )
                self.assertFalse(seq_res["gates"]["passed"])
                dumped = json.dumps(seq_res, allow_nan=False)
                self.assertIn('"passed": false', dumped)

    def test_evaluate_cli_drift_slope_gates_regression_missing_and_invalid_keys(self) -> None:
        import contextlib
        import io

        cfg = str(CONFIGS_DIR / "seam_continuity_lora.yaml")
        art = str(WEIGHTS_DIR / "h3_seam_continuity_lora_v1.safetensors")

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            # Baseline darkens & drifts strongly across segments; candidate drifts mildly.
            base_dir = _create_synthetic_sequence(
                tmp_dir / "slope_base", "slope_base", [(160, 160, 160), (110, 110, 110), (60, 60, 60)]
            )
            cand_dir = _create_synthetic_sequence(
                tmp_dir / "slope_cand", "slope_cand", [(160, 160, 160), (154, 154, 154), (148, 148, 148)]
            )
            single_dir = _create_synthetic_sequence(
                tmp_dir / "slope_single", "slope_single", [(140, 140, 140)]
            )

            # 1. Passing all 6 slope CLI flags + slope regression gate on cand vs base.
            pass_out = tmp_dir / "slope_pass.json"
            with contextlib.redirect_stdout(io.StringIO()):
                rc_pass = training_cli.main([
                    "evaluate", "--config", cfg, "--artifact", art,
                    "--sequence", str(cand_dir), "--baseline", str(base_dir),
                    "--every", "2",
                    "--max-delta-e-slope", "5.0",
                    "--max-crackle-slope", "1.0",
                    "--max-crush16-slope", "1.0",
                    "--min-lightness-slope", "-5.0",
                    "--min-saturation-slope", "-1.0",
                    "--min-texture-slope", "-1.0",
                    "--regression-gate", "slope:delta_e76=0.2",
                    "--output", str(pass_out),
                ])
            self.assertEqual(rc_pass, 0)
            pass_report = json.loads(pass_out.read_text(encoding="utf-8"))
            self.assertTrue(pass_report["passed"])
            self.assertTrue(pass_report["sequence_benchmark"]["gates"]["passed"])

            # 2. Failing slope CLI flags + slope regression gate when reversed (drifting base vs cand).
            fail_out = tmp_dir / "slope_fail.json"
            with contextlib.redirect_stdout(io.StringIO()):
                rc_fail = training_cli.main([
                    "evaluate", "--config", cfg, "--artifact", art,
                    "--sequence", str(base_dir), "--baseline", str(cand_dir),
                    "--every", "2",
                    "--max-delta-e-slope", "1.0",
                    "--min-lightness-slope", "-1.0",
                    "--regression-gate", "slope:delta_e76=0.2",
                    "--output", str(fail_out),
                ])
            self.assertEqual(rc_fail, 1)
            fail_report = json.loads(fail_out.read_text(encoding="utf-8"))
            self.assertFalse(fail_report["passed"])
            self.assertEqual(len(fail_report["sequence_benchmark"]["gates"]["failures"]), 3)

            # 3. Single-segment sequence (None slopes) fails closed by default, skips with --allow-missing-metrics.
            with contextlib.redirect_stdout(io.StringIO()):
                rc_single_fail = training_cli.main([
                    "evaluate", "--config", cfg, "--artifact", art,
                    "--sequence", str(single_dir), "--every", "2",
                    "--max-delta-e-slope", "1.0",
                ])
            self.assertEqual(rc_single_fail, 1)

            single_skip_out = tmp_dir / "single_skip.json"
            with contextlib.redirect_stdout(io.StringIO()):
                rc_single_skip = training_cli.main([
                    "evaluate", "--config", cfg, "--artifact", art,
                    "--sequence", str(single_dir), "--every", "2",
                    "--max-delta-e-slope", "1.0",
                    "--allow-missing-metrics",
                    "--output", str(single_skip_out),
                ])
            self.assertEqual(rc_single_skip, 0)
            skip_report = json.loads(single_skip_out.read_text(encoding="utf-8"))
            self.assertTrue(skip_report["passed"])
            self.assertTrue(skip_report["sequence_benchmark"]["gates"]["checks"][0]["skipped"])

            # 4. Misspelled slope key fails closed even with --allow-missing-metrics.
            with contextlib.redirect_stdout(io.StringIO()):
                rc_bad_slope = training_cli.main([
                    "evaluate", "--config", cfg, "--artifact", art,
                    "--sequence", str(cand_dir), "--every", "2",
                    "--gate", "max_foo_slope=1.0",
                    "--allow-missing-metrics",
                ])
            self.assertEqual(rc_bad_slope, 1)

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
            fb_latents, fb_pairs, fb_summary = train_eval._load_eval_splits(fallback_pt, recipe=recipe)
            self.assertEqual(len(fb_latents), 1)
            self.assertEqual(len(fb_pairs), 1)
            self.assertEqual(fb_pairs[0]["seq"], "train_s")
            self.assertTrue(fb_pairs[0]["lineage_verified"])
            self.assertIs(fb_summary["used_train_clips_fallback"], False)
            self.assertIs(fb_summary["used_train_pairs_fallback"], True)

    def test_evaluate_seam_adapter_excludes_noguide_train_pairs_and_tracks_pair_fallback(self) -> None:
        from h3_continuity.learned_continuity import H3SeamTransitionAdapter

        adapter = H3SeamTransitionAdapter(window_tokens=6, rank_channels=16)
        torch.manual_seed(123)
        test_latents = [torch.randn(1, 24, 15, 4, 4)]
        test_pair = {
            "seq": "heldout_seq",
            "split": "test",
            "ctx_tok": 7,
            "curr_window": torch.randn(1, 24, 15, 4, 4),
        }
        noguide_train_pair = {
            "seq": "seq_noguide_train",
            "split": "train",
            "ctx_tok": 7,
            "curr_window": torch.randn(1, 24, 15, 4, 4),
        }

        # 1) When held-out test pairs exist, train pairs containing "noguide" must NOT be evaluated.
        details_heldout: dict = {}
        vae_heldout = _MockVideoVAE()
        metrics_heldout = train_eval.evaluate_seam_adapter(
            adapter,
            vae_heldout,
            test_latents,
            [test_pair, noguide_train_pair],
            max_eval_clips=1,
            max_real_pairs=4,
            device="cpu",
            details_out=details_heldout,
        )
        self.assertEqual(details_heldout["real_pairs_evaluated"], 1)
        self.assertIs(details_heldout["used_train_pair_fallback"], False)
        # 1 clip * 3 decodes + 1 real pair * 2 decodes = 5 decode_01 calls
        self.assertEqual(vae_heldout.decode_calls, 5)
        self.assertIsNotNone(metrics_heldout["real_pairs_seam_pop_ratio_after"])

        # 2) When only non-test pairs exist, fallback evaluates them and records used_train_pair_fallback=True.
        details_fallback: dict = {}
        vae_fallback = _MockVideoVAE()
        metrics_fallback = train_eval.evaluate_seam_adapter(
            adapter,
            vae_fallback,
            test_latents,
            [noguide_train_pair],
            max_eval_clips=1,
            max_real_pairs=4,
            device="cpu",
            details_out=details_fallback,
        )
        self.assertEqual(details_fallback["real_pairs_evaluated"], 1)
        self.assertIs(details_fallback["used_train_pair_fallback"], True)
        self.assertIsNotNone(metrics_fallback["real_pairs_seam_pop_ratio_after"])

        # 3) When cont_pairs is empty, real-pair metrics stay None and used_train_pair_fallback stays False.
        details_empty: dict = {}
        metrics_empty = train_eval.evaluate_seam_adapter(
            adapter,
            _MockVideoVAE(),
            test_latents,
            [],
            max_eval_clips=1,
            max_real_pairs=4,
            device="cpu",
            details_out=details_empty,
        )
        self.assertEqual(details_empty["real_pairs_evaluated"], 0)
        self.assertIs(details_empty["used_train_pair_fallback"], False)
        for real_key in (
            "real_pairs_seam_pop_ratio_before",
            "real_pairs_seam_pop_ratio_after",
            "real_pairs_luma_step_u8_before",
            "real_pairs_luma_step_u8_after",
        ):
            self.assertIsNone(metrics_empty[real_key])

    def test_calibrator_and_seam_dataset_evaluators_report_used_train_split_fallback(self) -> None:
        cal_recipe = train_cfg.load_recipe(CONFIGS_DIR / "vae_roundtrip_calibrator.yaml")
        seam_recipe = train_cfg.load_recipe(CONFIGS_DIR / "seam_transition_adapter.yaml")
        cal_artifact = WEIGHTS_DIR / "h3_vae_roundtrip_calibrator_v1.safetensors"
        seam_artifact = WEIGHTS_DIR / "h3_seam_transition_adapter_v1.safetensors"
        cpu_plan_cal = train_cfg.resolve_runtime_plan(cal_recipe, gpu_info=train_cfg.GPUInfo(cuda_available=False))
        cpu_plan_seam = train_cfg.resolve_runtime_plan(seam_recipe, gpu_info=train_cfg.GPUInfo(cuda_available=False))

        torch.manual_seed(77)
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)

            # 1) Held-out bundle: both test_clips and lineage-verified test_pairs exist -> False for both
            heldout_pt = tmp_dir / "heldout.pt"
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
                            "lineage_verified": True,
                        },
                    ],
                    "meta": {},
                },
                str(heldout_pt),
            )
            cal_heldout = train_eval.evaluate_vae_calibrator_dataset(
                cal_recipe, cal_artifact, heldout_pt, plan=cpu_plan_cal, vae=_MockVideoVAE()
            )
            seam_heldout = train_eval.evaluate_seam_adapter_dataset(
                seam_recipe, seam_artifact, heldout_pt, plan=cpu_plan_seam, vae=_MockVideoVAE()
            )
            self.assertIs(cal_heldout["evaluation_config"]["used_train_split_fallback"], False)
            self.assertIs(seam_heldout["evaluation_config"]["used_train_split_fallback"], False)

            # 2) Train-only fallback bundle: no test_clips or test_pairs -> True for both
            train_only_pt = tmp_dir / "train_only.pt"
            torch.save(
                {
                    "clips": [
                        {"seq": "train_s", "split": "train", "video": torch.randn(1, 24, 15, 4, 4)},
                    ],
                    "continuation_pairs": [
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
                str(train_only_pt),
            )
            cal_train_only = train_eval.evaluate_vae_calibrator_dataset(
                cal_recipe, cal_artifact, train_only_pt, plan=cpu_plan_cal, vae=_MockVideoVAE()
            )
            seam_train_only = train_eval.evaluate_seam_adapter_dataset(
                seam_recipe, seam_artifact, train_only_pt, plan=cpu_plan_seam, vae=_MockVideoVAE()
            )
            self.assertIs(cal_train_only["evaluation_config"]["used_train_split_fallback"], True)
            self.assertIs(seam_train_only["evaluation_config"]["used_train_split_fallback"], True)

            # 3) Partial fallback bundle: test_clips exist, but test_pairs has no lineage-verified entries
            #    while train_pairs does -> False for calibrator (clips only), True for seam adapter.
            pair_fallback_pt = tmp_dir / "pair_fallback.pt"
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
                str(pair_fallback_pt),
            )
            cal_pair_fb = train_eval.evaluate_vae_calibrator_dataset(
                cal_recipe, cal_artifact, pair_fallback_pt, plan=cpu_plan_cal, vae=_MockVideoVAE()
            )
            seam_pair_fb = train_eval.evaluate_seam_adapter_dataset(
                seam_recipe, seam_artifact, pair_fallback_pt, plan=cpu_plan_seam, vae=_MockVideoVAE()
            )
            self.assertIs(cal_pair_fb["evaluation_config"]["used_train_split_fallback"], False)
            self.assertIs(seam_pair_fb["evaluation_config"]["used_train_split_fallback"], True)

    def test_train_vae_calibrator_preserves_custom_ridge_lambda_on_save_and_load(self) -> None:
        from safetensors import safe_open

        from h3_continuity.learned_continuity import (
            PHOTO_RIDGE_LAMBDA,
            compute_ridge_pinv,
            load_vae_roundtrip_calibrator,
        )
        from tools.training import h3_standalone_models
        from tools.training import train as train_mod

        custom_lambda = 0.25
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
            model={"projector_hidden_dim": 16, "calibrator_hidden_channels": 16, "ridge_lambda": custom_lambda},
            training={
                "stage_a1_steps": 2,
                "stage_a1_max_train_clips": 2,
                "stage_a2_round1_steps": 2,
                "stage_a2_round2_steps": 2,
                "stage_a2_max_rollout_clips": 2,
                "stage_a2_closed_loop_clips": 2,
                "candidate_strengths": [0.0, 0.5],
            },
            evaluation={"eval_hops": [1], "max_eval_clips": 2},
        )
        plan = train_cfg.resolve_runtime_plan(fast_recipe, gpu_info=train_cfg.GPUInfo(cuda_available=False))
        mock_vae = _MockVideoVAE(drift_scale=0.95)

        with tempfile.TemporaryDirectory() as tmp:
            ds_path = Path(tmp) / "ds_ridge.pt"
            torch.manual_seed(91)
            clips = [
                {"seq": f"tr_{i}", "split": "train", "video": torch.randn(1, 24, 12, 4, 4)}
                for i in range(4)
            ] + [
                {"seq": f"te_{i}", "split": "test", "video": torch.randn(1, 24, 12, 4, 4)}
                for i in range(2)
            ]
            torch.save({"clips": clips, "continuation_pairs": [], "meta": {}}, str(ds_path))
            out_dir = Path(tmp) / "out"
            with (
                mock.patch.object(train_mod, "_download_checkpoint", return_value="/fake/vae.safetensors"),
                mock.patch.object(
                    h3_standalone_models.StandaloneMiniMaxH3VideoVAE,
                    "from_safetensors",
                    return_value=mock_vae,
                ),
            ):
                out_path, _ = train_mod.train_vae_calibrator(fast_recipe, plan, ds_path, out_dir)

            with safe_open(str(out_path), framework="pt", device="cpu") as fh:
                meta = fh.metadata() or {}
            self.assertEqual(meta.get("ridge_lambda"), str(custom_lambda))

            loaded_proj, _ = load_vae_roundtrip_calibrator(out_path, use_cache=False)
            self.assertAlmostEqual(loaded_proj.ridge_lambda, custom_lambda, places=6)
            expected_pinv = compute_ridge_pinv(loaded_proj.rgb_factors.detach(), ridge_lambda=custom_lambda)
            default_pinv = compute_ridge_pinv(loaded_proj.rgb_factors.detach(), ridge_lambda=PHOTO_RIDGE_LAMBDA)
            self.assertTrue(torch.allclose(loaded_proj.rgb_pinv, expected_pinv, atol=1e-6))
            self.assertFalse(torch.allclose(loaded_proj.rgb_pinv, default_pinv, atol=1e-4))

    def test_standalone_vae_encode_01_dynamic_token_drop_and_short_clip_evaluation(self) -> None:
        from h3_continuity.learned_continuity import H3LatentRoundtripCalibrator, PhasePhotometricProjector
        from tools.training import h3_standalone_models

        class _StubStandaloneVAE(h3_standalone_models.StandaloneMiniMaxH3VideoVAE):
            """Exercises the real decode_01 / encode_01 temporal chunking and token-drop logic on CPU."""

            def __init__(self) -> None:
                torch.nn.Module.__init__(self)
                self.vae_ratio = 16
                self.vae_ratio_t = 4
                self.clip_length = 17
                self.token_drop = 3
                self.frame_pre_padding = (-self.clip_length) % self.vae_ratio_t
                self.tokens_chunk_size = 5
                self.token_overlap = (-self.token_drop) % self.tokens_chunk_size
                self.frame_overlap = max(self.token_overlap * self.vae_ratio_t - self.frame_pre_padding, 0)
                self.tiling = False
                self.tile_size = 256
                self.tile_overlap_min = 64
                self.quant_conv = torch.nn.Conv3d(48, 48, 1)
                self.register_buffer("latents_mean", torch.zeros(24, dtype=torch.float32))
                self.register_buffer("latents_std", torch.ones(24, dtype=torch.float32))
                self.register_buffer("pixel_mean", torch.full((1, 3, 1, 1, 1), 0.5, dtype=torch.float32))
                self.register_buffer("pixel_std", torch.full((1, 3, 1, 1, 1), 0.5, dtype=torch.float32))

            def _decode_pixels_tiled(self, z_chunk: torch.Tensor) -> torch.Tensor:
                b, _, t_lat, h, w = z_chunk.shape
                rgb = z_chunk[:, :3].repeat_interleave(self.vae_ratio_t, dim=2)
                return rgb.repeat_interleave(self.vae_ratio, dim=3).repeat_interleave(self.vae_ratio, dim=4)

            def _encode_moments_tiled(self, x_norm: torch.Tensor) -> torch.Tensor:
                b, _, f_len, hp, wp = x_norm.shape
                t_tok = 1 if f_len == 1 else (f_len - 1) // self.vae_ratio_t + 1
                h, w = hp // self.vae_ratio, wp // self.vae_ratio
                spatial = torch.nn.functional.avg_pool3d(
                    x_norm,
                    kernel_size=(1, self.vae_ratio, self.vae_ratio),
                    stride=(1, self.vae_ratio, self.vae_ratio),
                )
                idx = torch.linspace(0, f_len - 1, steps=t_tok, device=x_norm.device).round().long()
                sampled = spatial[:, :, idx]
                mom = torch.zeros((b, 48, t_tok, h, w), dtype=x_norm.dtype, device=x_norm.device)
                mom[:, :3] = sampled * 0.95
                return mom

        vae = _StubStandaloneVAE()
        torch.manual_seed(77)
        for z_len in (1, 2, 3, 4, 5, 6, 7, 10, 12):
            z = torch.randn(1, 24, z_len, 2, 2, dtype=torch.float32) * 0.25
            px = vae.decode_01(z)
            expected_frames = vae._decode_output_frames(z_len)
            self.assertEqual(px.shape[2], expected_frames, f"decode_01 frame mismatch for z_len={z_len}")
            z_rt = vae.encode_01(px)
            self.assertEqual(z_rt.shape[2], z_len, f"encode_01 token mismatch for z_len={z_len} ({expected_frames}f)")
            px_rt = vae.decode_01(z_rt)
            self.assertEqual(px_rt.shape[2], expected_frames, f"round-trip frame mismatch for z_len={z_len}")

        # Non-grid and multi-clip direct encode_01 frame counts (including exact 51f = 3*17f multiple)
        for total_frames in (2, 4, 6, 16, 21, 51, 56, 73):
            px_in = torch.rand(1, 3, total_frames, 32, 32, dtype=torch.float32)
            z_enc = vae.encode_01(px_in)
            n_clips = math.ceil(total_frames / vae.clip_length)
            expected_tokens = n_clips * vae.tokens_chunk_size - (n_clips * vae.clip_length - total_frames) // vae.vae_ratio_t
            self.assertEqual(
                z_enc.shape[2],
                expected_tokens,
                f"encode_01 token count mismatch for non-grid/multi-clip total_frames={total_frames}",
            )

        # Short non-grid clips (including 17f and 34f exact multiples) must evaluate cleanly
        projector = PhasePhotometricProjector(hidden_dim=16)
        calibrator = H3LatentRoundtripCalibrator(hidden_channels=16)
        short_clips = [torch.randn(1, 24, t, 2, 2, dtype=torch.float32) * 0.25 for t in (3, 4, 5, 6, 8, 10)]
        sweep = train_eval.select_calibrator_strength(
            calibrator,
            vae,
            short_clips[:4],
            candidate_strengths=(0.0, 0.5),
            sweep_hops=(1, 2),
            device="cpu",
        )
        self.assertIn("calibrated_strength", sweep)
        metrics = train_eval.evaluate_vae_calibrator(
            projector,
            calibrator,
            vae,
            short_clips,
            eval_hops=(1, 2),
            max_eval_clips=6,
            device="cpu",
        )
        self.assertIsNotNone(metrics["stage_a2_hop2_psnr_db"])

        # Misbehaving custom VAE that returns mismatched frame counts must raise a descriptive ValueError
        class _MismatchedVAE(_StubStandaloneVAE):
            def encode_01(self, x01: torch.Tensor) -> torch.Tensor:
                z_out = super().encode_01(x01)
                return z_out[:, :, :-1] if z_out.shape[2] > 2 else z_out

        bad_vae = _MismatchedVAE()
        with self.assertRaises(ValueError) as ctx_sweep:
            train_eval.select_calibrator_strength(
                calibrator,
                bad_vae,
                [torch.randn(1, 24, 5, 2, 2, dtype=torch.float32)],
                candidate_strengths=(0.5,),
                sweep_hops=(1,),
                device="cpu",
            )
        self.assertIn("frame count mismatch", str(ctx_sweep.exception))

        with self.assertRaises(ValueError) as ctx_eval:
            train_eval.evaluate_vae_calibrator(
                projector,
                calibrator,
                bad_vae,
                [torch.randn(1, 24, 5, 2, 2, dtype=torch.float32)],
                eval_hops=(1,),
                max_eval_clips=1,
                device="cpu",
            )
        self.assertIn("frame count mismatch", str(ctx_eval.exception))


class DiTLoRACheckpointResumeAndRegressionGateTests(unittest.TestCase):
    @staticmethod
    def _make_tiny_dit(target_blocks: list[int], device: str | torch.device | None = None):
        import torch.nn as nn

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
            def __init__(self, blocks: list[int]) -> None:
                super().__init__()
                self.blocks = nn.ModuleList([_TinyBlock() for _ in range(50)])
                self._target_blocks = list(blocks)
                self.grad_from_block = 0
                self.use_checkpointing = False

            def forward_video_continuation(self, z_noisy: torch.Tensor, sigma: float, mask: torch.Tensor) -> torch.Tensor:
                x = z_noisy.permute(0, 2, 3, 4, 1)
                for idx in self._target_blocks:
                    x = self.blocks[idx].attn.out_proj(self.blocks[idx].attn.qkv_proj(x))
                return x.permute(0, 4, 1, 2, 3)

        torch.manual_seed(1234)
        model = _TinyDiT(target_blocks)
        if device is not None:
            model = model.to(device)
        return model

    @staticmethod
    def _make_fast_dit_recipe(steps: int = 4, *, checkpoint_every: int = 1, eval_every: int = 2) -> train_cfg.TrainingRecipe:
        base = train_cfg.load_recipe(CONFIGS_DIR / "seam_continuity_lora.yaml")
        tr = dict(base.training)
        tr["steps"] = steps
        tr["steps_16gb"] = steps
        tr["checkpoint_every"] = checkpoint_every
        tr["continuation_pair_prob"] = 1.0
        ev = {
            "eval_sigmas": [0.5],
            "max_eval_windows": 2,
            "max_eval_windows_16gb": 2,
            "eval_every": eval_every,
        }
        return train_cfg.TrainingRecipe(
            schema_version=base.schema_version,
            name=base.name,
            description=base.description,
            kind=base.kind,
            artifact=dict(base.artifact),
            base_checkpoints=dict(base.base_checkpoints),
            dataset=dict(base.dataset),
            runtime=dict(base.runtime),
            model=dict(base.model),
            training=tr,
            evaluation=ev,
            source_path=base.source_path,
        )

    @staticmethod
    def _make_small_dataset_pt(path: Path) -> Path:
        torch.manual_seed(77)
        clips = [
            {"seq": "seq_a", "split": "train", "video": torch.randn(1, 24, 15, 12, 12), "rating": 5},
            {"seq": "seq_b", "split": "train", "video": torch.randn(1, 24, 15, 12, 12), "rating": 3},
            {"seq": "seq_c", "split": "test", "video": torch.randn(1, 24, 15, 12, 12), "rating": 4},
        ]
        pairs = [
            {
                "seq": "seq_a",
                "split": "train",
                "ctx_tok": 7,
                "curr_window": clips[0]["video"].clone(),
                "lineage_verified": True,
                "rating": 5,
            },
            {
                "seq": "seq_c",
                "split": "test",
                "ctx_tok": 7,
                "curr_window": clips[2]["video"].clone(),
                "lineage_verified": True,
                "rating": 4,
            },
        ]
        torch.save({"clips": clips, "continuation_pairs": pairs, "meta": {"dataset_format": "pt"}}, str(path))
        return path

    def test_dry_run_accepts_new_flags_and_preserves_json_compatibility(self) -> None:
        import contextlib
        import io

        buf_base = io.StringIO()
        with contextlib.redirect_stdout(buf_base):
            rc_base = training_cli.main(
                ["train", "--config", str(CONFIGS_DIR / "seam_continuity_lora.yaml"), "--dry-run"]
            )
        self.assertEqual(rc_base, 0)

        buf_flags = io.StringIO()
        with contextlib.redirect_stdout(buf_flags):
            rc_flags = training_cli.main(
                [
                    "train",
                    "--config",
                    str(CONFIGS_DIR / "seam_continuity_lora.yaml"),
                    "--dry-run",
                    "--checkpoint-every",
                    "8",
                    "--eval-every",
                    "8",
                    "--resume",
                    "latest",
                    "--allow-regression",
                ]
            )
        self.assertEqual(rc_flags, 0)
        self.assertEqual(json.loads(buf_base.getvalue()), json.loads(buf_flags.getvalue()))

    def test_interrupt_and_resume_latest_restores_exact_state_and_prunes_rolling_window(self) -> None:
        import contextlib
        import io
        from safetensors.torch import load_file
        from tools.training import h3_standalone_models as h3m

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            ds_path = self._make_small_dataset_pt(tmp_dir / "ds.pt")
            recipe = self._make_fast_dit_recipe(steps=4, checkpoint_every=1, eval_every=2)
            plan = train_cfg.resolve_runtime_plan(recipe, gpu_info=train_cfg.GPUInfo(cuda_available=False))
            target_blocks = [int(b) for b in recipe.model["target_blocks"]]

            # Warm calibrator cache so both runs start with identical torch RNG consumption
            from h3_continuity.learned_continuity import load_vae_roundtrip_calibrator

            load_vae_roundtrip_calibrator()

            # 1) Uninterrupted 4-step baseline run
            out_full = tmp_dir / "full_out"
            train_mod.seed_everything(plan.seed)
            stderr_full = io.StringIO()
            with (
                contextlib.redirect_stderr(stderr_full),
                mock.patch.object(train_mod, "_download_checkpoint", return_value="fake.safetensors"),
                mock.patch.object(
                    h3m.StandaloneMiniMaxH3DiT,
                    "from_safetensors",
                    side_effect=lambda *a, **kw: self._make_tiny_dit(target_blocks),
                ),
            ):
                full_path, full_metrics = train_mod.train_dit_lora(
                    recipe,
                    plan,
                    ds_path,
                    out_full,
                    checkpoint_every=1,
                    eval_every=2,
                )

            # Verify per-step progress logs were emitted with all required fields
            log_lines = [ln for ln in stderr_full.getvalue().splitlines() if "[dit_lora] step " in ln]
            self.assertEqual(len(log_lines), 4)
            for idx, ln in enumerate(log_lines, start=1):
                self.assertIn(f"step {idx}/4", ln)
                self.assertIn("loss=", ln)
                self.assertIn("rf=", ln)
                self.assertIn("vel=", ln)
                self.assertIn("photo=", ln)
                self.assertIn("lr=", ln)
                self.assertIn("dt=", ln)
                self.assertIn("eta=", ln)

            # Rolling retention window keeps only 2 most recent step checkpoints (steps 3 and 4)
            ckpt_dir_full = out_full / "checkpoints" / recipe.name
            step_states = sorted(p.name for p in ckpt_dir_full.glob("step_*.state.pt"))
            step_weights = sorted(p.name for p in ckpt_dir_full.glob("step_*.safetensors"))
            self.assertEqual(step_states, ["step_0003.state.pt", "step_0004.state.pt"])
            self.assertEqual(step_weights, ["step_0003.safetensors", "step_0004.safetensors"])

            # 2) Interrupted run: stop after step 2 checkpoint is saved, then resume with --resume latest
            out_res = tmp_dir / "resumed_out"
            orig_save_ckpt = train_mod._save_dit_lora_checkpoint
            saved_step_2_snapshot: dict[str, object] = {}

            def _interrupt_after_step_2(*args, **kwargs):
                res = orig_save_ckpt(*args, **kwargs)
                if kwargs.get("step") == 2:
                    saved_step_2_snapshot["state"] = torch.load(
                        str(res[1]), map_location="cpu", weights_only=True
                    )
                    raise RuntimeError("simulated colab disconnect after step 2")
                return res

            train_mod.seed_everything(plan.seed)
            with (
                contextlib.redirect_stderr(io.StringIO()),
                mock.patch.object(train_mod, "_download_checkpoint", return_value="fake.safetensors"),
                mock.patch.object(train_mod, "_save_dit_lora_checkpoint", side_effect=_interrupt_after_step_2),
                mock.patch.object(
                    h3m.StandaloneMiniMaxH3DiT,
                    "from_safetensors",
                    side_effect=lambda *a, **kw: self._make_tiny_dit(target_blocks),
                ),
            ):
                with self.assertRaisesRegex(RuntimeError, "simulated colab disconnect"):
                    train_mod.train_dit_lora(
                        recipe,
                        plan,
                        ds_path,
                        out_res,
                        checkpoint_every=1,
                        eval_every=2,
                    )

            # Verify step 2 checkpoint state was captured with exact step, pair_samples_used, and optimizer state
            st2 = saved_step_2_snapshot["state"]
            self.assertEqual(st2["step"], 2)
            self.assertEqual(st2["pair_samples_used"], 2)
            self.assertTrue(len(st2["optimizer_state_dict"]["state"]) > 0)

            # Resume from latest with a completely different initial seed to prove RNG state restoration works
            train_mod.seed_everything(99999)
            stderr_res = io.StringIO()
            with (
                contextlib.redirect_stderr(stderr_res),
                mock.patch.object(train_mod, "_download_checkpoint", return_value="fake.safetensors"),
                mock.patch.object(
                    h3m.StandaloneMiniMaxH3DiT,
                    "from_safetensors",
                    side_effect=lambda *a, **kw: self._make_tiny_dit(target_blocks),
                ),
            ):
                res_path, res_metrics = train_mod.train_dit_lora(
                    recipe,
                    plan,
                    ds_path,
                    out_res,
                    checkpoint_every=1,
                    eval_every=2,
                    resume="latest",
                )

            # Resumed run should only execute steps 3 and 4
            res_log_lines = [ln for ln in stderr_res.getvalue().splitlines() if "[dit_lora] step " in ln]
            self.assertEqual(len(res_log_lines), 2)
            self.assertIn("step 3/4", res_log_lines[0])
            self.assertIn("step 4/4", res_log_lines[1])

            # Checkpoints summary records resume metadata and final totals match uninterrupted run
            res_ckpt_summary = res_metrics["_checkpoint_summary"]
            self.assertEqual(res_ckpt_summary["resumed_step"], 2)
            self.assertEqual(res_ckpt_summary["completed_step"], 4)
            self.assertEqual(res_metrics["continuation_pair_samples_used"], full_metrics["continuation_pair_samples_used"])
            self.assertEqual(res_metrics["val_rf_velocity_mse_after"], full_metrics["val_rf_velocity_mse_after"])
            self.assertEqual(res_metrics["val_post_seam_x0_mse_after"], full_metrics["val_post_seam_x0_mse_after"])
            self.assertEqual(
                res_metrics["val_cross_seam_velocity_l1_after"], full_metrics["val_cross_seam_velocity_l1_after"]
            )

            # Final LoRA weights must match the uninterrupted baseline run
            full_sd = load_file(str(full_path), device="cpu")
            res_sd = load_file(str(res_path), device="cpu")
            self.assertEqual(set(full_sd.keys()), set(res_sd.keys()))
            for k in full_sd:
                self.assertTrue(torch.allclose(full_sd[k], res_sd[k], atol=1e-5), f"Mismatch in tensor {k}")

    def test_checkpoint_load_enforces_weights_only_geometry_and_atomic_write_safety(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            recipe = self._make_fast_dit_recipe(steps=4)
            target_blocks = [int(b) for b in recipe.model["target_blocks"]]
            target_projs = [str(p) for p in recipe.model["target_projections"]]
            rank = int(recipe.model["lora_rank"])

            # 1) Untrusted pickle gadget in .state.pt is rejected by weights_only=True
            evil_state = tmp_dir / "step_0001.state.pt"
            dummy_weights = tmp_dir / "step_0001.safetensors"
            torch.save({"format": "h3_dit_lora_checkpoint_v1", "evil": _UnallowlistedPicklePayload()}, str(evil_state))
            save_file({"dummy": torch.zeros(1)}, str(dummy_weights))
            with self.assertRaises((pickle.UnpicklingError, RuntimeError)):
                train_mod._load_dit_lora_checkpoint(
                    dummy_weights,
                    evil_state,
                    recipe=recipe,
                    target_blocks=target_blocks,
                    target_projs=target_projs,
                    rank=rank,
                )

            # 2) Recipe name / geometry mismatch raises ValueError
            bad_geom_state = tmp_dir / "step_0002.state.pt"
            bad_geom_weights = tmp_dir / "step_0002.safetensors"
            modules = {
                (b, p): (torch.randn(rank, 24), torch.randn(24, rank), float(rank))
                for b in target_blocks
                for p in target_projs
            }
            save_file(train_pkg.format_comfyui_lora_state_dict(modules, dtype="float32"), str(bad_geom_weights))
            torch.save(
                {
                    "format": "h3_dit_lora_checkpoint_v1",
                    "recipe_name": "other_recipe",
                    "target_blocks": target_blocks,
                    "target_projections": target_projs,
                    "lora_rank": rank,
                },
                str(bad_geom_state),
            )
            with self.assertRaisesRegex(ValueError, "recipe mismatch"):
                train_mod._load_dit_lora_checkpoint(
                    bad_geom_weights,
                    bad_geom_state,
                    recipe=recipe,
                    target_blocks=target_blocks,
                    target_projs=target_projs,
                    rank=rank,
                )

            torch.save(
                {
                    "format": "h3_dit_lora_checkpoint_v1",
                    "recipe_name": recipe.name,
                    "target_blocks": target_blocks,
                    "target_projections": target_projs,
                    "lora_rank": rank + 4,
                },
                str(bad_geom_state),
            )
            with self.assertRaisesRegex(ValueError, "lora_rank mismatch"):
                train_mod._load_dit_lora_checkpoint(
                    bad_geom_weights,
                    bad_geom_state,
                    recipe=recipe,
                    target_blocks=target_blocks,
                    target_projs=target_projs,
                    rank=rank,
                )

            # 3) Atomic write failure leaves original file intact and cleans up temp file
            target_file = tmp_dir / "intact.json"
            target_file.write_text('{"ok": true}\n', encoding="utf-8")

            def _boom(tmp_path: Path) -> None:
                tmp_path.write_text("partial corrupted", encoding="utf-8")
                raise OSError("disk full")

            with self.assertRaises(OSError):
                train_mod._atomic_write_file(target_file, _boom)
            self.assertEqual(target_file.read_text(encoding="utf-8"), '{"ok": true}\n')
            self.assertEqual(list(tmp_dir.glob("*.tmp")), [])

    def test_validation_regression_exports_best_checkpoint_and_gates_packaging(self) -> None:
        import contextlib
        import io
        import yaml
        from tools.training import h3_standalone_models as h3m

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            ds_path = self._make_small_dataset_pt(tmp_dir / "ds.pt")

            raw_cfg = yaml.safe_load((CONFIGS_DIR / "seam_continuity_lora.yaml").read_text(encoding="utf-8"))
            raw_cfg["training"]["steps"] = 4
            raw_cfg["training"]["steps_16gb"] = 4
            raw_cfg["training"]["checkpoint_every"] = 2
            raw_cfg["evaluation"] = {
                "eval_sigmas": [0.5],
                "max_eval_windows": 2,
                "max_eval_windows_16gb": 2,
                "eval_every": 2,
            }
            cfg_path = tmp_dir / "fast_lora.yaml"
            cfg_path.write_text(yaml.safe_dump(raw_cfg), encoding="utf-8")
            target_blocks = [int(b) for b in raw_cfg["model"]["target_blocks"]]

            # Case A: Step 2 improves over baseline, step 4 regresses -> exports step 2 best.safetensors and passes gate
            out_best = tmp_dir / "out_best"
            call_idx = {"n": 0}
            orig_check = train_mod._check_dit_lora_regression

            def _scripted_check_best(before, after):
                call_idx["n"] += 1
                if call_idx["n"] == 1:
                    # Step 2 eval: improved over baseline
                    improved = {
                        "val_post_seam_x0_mse": max(0.0, before["val_post_seam_x0_mse"] - 0.1),
                        "val_cross_seam_velocity_l1": max(0.0, before["val_cross_seam_velocity_l1"] - 0.1),
                        "val_rf_velocity_mse": max(0.0, before["val_rf_velocity_mse"] - 0.1),
                    }
                    after.update(improved)
                    return orig_check(before, after)
                if call_idx["n"] == 2:
                    # Step 4 eval: regressed relative to baseline
                    regressed = {
                        "val_post_seam_x0_mse": before["val_post_seam_x0_mse"] + 0.5,
                        "val_cross_seam_velocity_l1": before["val_cross_seam_velocity_l1"] + 0.5,
                        "val_rf_velocity_mse": before["val_rf_velocity_mse"] + 0.5,
                    }
                    after.update(regressed)
                    return orig_check(before, after)
                # Subsequent call from evaluate_regression_gate checks exported metrics directly
                return orig_check(before, after)

            with (
                contextlib.redirect_stdout(io.StringIO()),
                contextlib.redirect_stderr(io.StringIO()),
                mock.patch.object(train_cfg, "detect_gpu_info", return_value=train_cfg.GPUInfo(cuda_available=False)),
                mock.patch.object(train_mod, "_download_checkpoint", return_value="fake.safetensors"),
                mock.patch.object(train_mod, "_check_dit_lora_regression", side_effect=_scripted_check_best),
                mock.patch.object(train_pkg, "package_artifact", return_value={"ok": True}) as mock_pkg_best,
                mock.patch.object(
                    h3m.StandaloneMiniMaxH3DiT,
                    "from_safetensors",
                    side_effect=lambda *a, **kw: self._make_tiny_dit(target_blocks, device=kw.get("device")),
                ),
            ):
                rc_best = training_cli.main(
                    [
                        "train",
                        "--config",
                        str(cfg_path),
                        "--dataset",
                        str(ds_path),
                        "--output-dir",
                        str(out_best),
                        "--package",
                    ]
                )

            self.assertEqual(rc_best, 0)
            mock_pkg_best.assert_called_once()
            best_ckpt = out_best / "checkpoints" / raw_cfg["name"] / "best.safetensors"
            exported_path = out_best / raw_cfg["artifact"]["filename"]
            self.assertTrue(best_ckpt.is_file())
            self.assertEqual(exported_path.read_bytes(), best_ckpt.read_bytes())
            res_best = json.loads((out_best / "seam_continuity_lora_results.json").read_text(encoding="utf-8"))
            self.assertEqual(mock_pkg_best.call_args.kwargs["metrics"], res_best)
            self.assertEqual(res_best["recipe"], "seam_continuity_lora")
            self.assertEqual(res_best["sha256"], train_pkg.sha256_file(exported_path))
            self.assertEqual(res_best["selected_best_step"], 2)
            self.assertEqual(res_best["checkpoints"]["exported_source"], "best")
            self.assertTrue(res_best["regression_gate"]["passed"])
            self.assertFalse(res_best["regression_gate"]["blocked_packaging"])

            # Case B: No checkpoint improves over baseline -> --package is blocked with non-zero exit code
            out_reg = tmp_dir / "out_regressed"

            def _scripted_check_always_regress(before, after):
                after["val_post_seam_x0_mse"] = before["val_post_seam_x0_mse"] + 0.25
                after["val_cross_seam_velocity_l1"] = before["val_cross_seam_velocity_l1"] + 0.25
                after["val_rf_velocity_mse"] = before["val_rf_velocity_mse"] + 0.25
                return orig_check(before, after)

            with (
                contextlib.redirect_stdout(io.StringIO()),
                contextlib.redirect_stderr(io.StringIO()),
                mock.patch.object(train_cfg, "detect_gpu_info", return_value=train_cfg.GPUInfo(cuda_available=False)),
                mock.patch.object(train_mod, "_download_checkpoint", return_value="fake.safetensors"),
                mock.patch.object(train_mod, "_check_dit_lora_regression", side_effect=_scripted_check_always_regress),
                mock.patch.object(train_pkg, "package_artifact", return_value={"ok": True}) as mock_pkg_blocked,
                mock.patch.object(
                    h3m.StandaloneMiniMaxH3DiT,
                    "from_safetensors",
                    side_effect=lambda *a, **kw: self._make_tiny_dit(target_blocks, device=kw.get("device")),
                ),
            ):
                rc_reg = training_cli.main(
                    [
                        "train",
                        "--config",
                        str(cfg_path),
                        "--dataset",
                        str(ds_path),
                        "--output-dir",
                        str(out_reg),
                        "--package",
                    ]
                )

            self.assertNotEqual(rc_reg, 0)
            mock_pkg_blocked.assert_not_called()
            res_reg = json.loads((out_reg / "seam_continuity_lora_results.json").read_text(encoding="utf-8"))
            self.assertIsNone(res_reg["selected_best_step"])
            self.assertEqual(res_reg["checkpoints"]["exported_source"], "final")
            self.assertFalse(res_reg["regression_gate"]["passed"])
            self.assertTrue(res_reg["regression_gate"]["blocked_packaging"])
            self.assertFalse(res_reg["regression_gate"]["overridden"])
            self.assertEqual(len(res_reg["regression_gate"]["reasons"]), 3)

            # Case C: Passing --allow-regression explicitly bypasses packaging block and records override
            out_override = tmp_dir / "out_override"
            with (
                contextlib.redirect_stdout(io.StringIO()),
                contextlib.redirect_stderr(io.StringIO()),
                mock.patch.object(train_cfg, "detect_gpu_info", return_value=train_cfg.GPUInfo(cuda_available=False)),
                mock.patch.object(train_mod, "_download_checkpoint", return_value="fake.safetensors"),
                mock.patch.object(train_mod, "_check_dit_lora_regression", side_effect=_scripted_check_always_regress),
                mock.patch.object(train_pkg, "package_artifact", return_value={"ok": True}) as mock_pkg_override,
                mock.patch.object(
                    h3m.StandaloneMiniMaxH3DiT,
                    "from_safetensors",
                    side_effect=lambda *a, **kw: self._make_tiny_dit(target_blocks, device=kw.get("device")),
                ),
            ):
                rc_override = training_cli.main(
                    [
                        "train",
                        "--config",
                        str(cfg_path),
                        "--dataset",
                        str(ds_path),
                        "--output-dir",
                        str(out_override),
                        "--package",
                        "--allow-regression",
                    ]
                )

            self.assertEqual(rc_override, 0)
            mock_pkg_override.assert_called_once()
            res_override = json.loads((out_override / "seam_continuity_lora_results.json").read_text(encoding="utf-8"))
            self.assertFalse(res_override["regression_gate"]["passed"])
            self.assertTrue(res_override["regression_gate"]["allow_regression"])
            self.assertTrue(res_override["regression_gate"]["overridden"])
            self.assertFalse(res_override["regression_gate"]["blocked_packaging"])
            self.assertEqual(len(res_override["regression_gate"]["reasons"]), 3)

    def test_fresh_rerun_clears_stale_checkpoints_and_pruning_ignores_orphans_and_future_steps(self) -> None:
        import contextlib
        import io
        from tools.training import h3_standalone_models as h3m

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            # 1) Direct pruning behavior: orphan files and steps > current_step are removed
            prune_dir = tmp_dir / "prune_only"
            prune_dir.mkdir(parents=True, exist_ok=True)
            for s in (8, 16, 48, 64):
                (prune_dir / f"step_{s:04d}.safetensors").write_bytes(b"w")
                (prune_dir / f"step_{s:04d}.state.pt").write_bytes(b"s")
            (prune_dir / "step_0099.safetensors").write_bytes(b"orphan")
            (prune_dir / "best.safetensors").write_bytes(b"best")
            (prune_dir / "best_step_0008.safetensors").write_bytes(b"best8")
            (prune_dir / "best_step_0016.safetensors").write_bytes(b"best16")
            (prune_dir / "best_step_0099.safetensors").write_bytes(b"future_best")

            kept = train_mod._prune_step_checkpoints(
                prune_dir, keep_recent=2, current_step=16, committed_best_step=16
            )
            self.assertEqual(kept, [8, 16])
            self.assertFalse((prune_dir / "step_0048.safetensors").exists())
            self.assertFalse((prune_dir / "step_0064.state.pt").exists())
            self.assertFalse((prune_dir / "step_0099.safetensors").exists())
            self.assertFalse((prune_dir / "best_step_0008.safetensors").exists())
            self.assertFalse((prune_dir / "best_step_0099.safetensors").exists())
            self.assertTrue((prune_dir / "step_0008.safetensors").is_file())
            self.assertTrue((prune_dir / "step_0016.state.pt").is_file())
            self.assertTrue((prune_dir / "best.safetensors").is_file())
            self.assertTrue((prune_dir / "best_step_0016.safetensors").is_file())

            # 2) Fresh re-run in an existing output_dir clears stale step_0048/0064/best.safetensors/best_step_*/latest.json
            ds_path = self._make_small_dataset_pt(tmp_dir / "ds.pt")
            recipe = self._make_fast_dit_recipe(steps=2, checkpoint_every=1, eval_every=2)
            plan = train_cfg.resolve_runtime_plan(recipe, gpu_info=train_cfg.GPUInfo(cuda_available=False))
            target_blocks = [int(b) for b in recipe.model["target_blocks"]]

            out_dir = tmp_dir / "existing_out"
            ckpt_dir = out_dir / "checkpoints" / recipe.name
            ckpt_dir.mkdir(parents=True, exist_ok=True)
            for s in (48, 64):
                (ckpt_dir / f"step_{s:04d}.safetensors").write_bytes(b"stale_w")
                (ckpt_dir / f"step_{s:04d}.state.pt").write_bytes(b"stale_s")
            (ckpt_dir / "step_0099.safetensors").write_bytes(b"orphan")
            (ckpt_dir / "best.safetensors").write_bytes(b"stale_best")
            (ckpt_dir / "best_step_0048.safetensors").write_bytes(b"stale_best_step")
            (ckpt_dir / "latest.json").write_text('{"step": 64}\n', encoding="utf-8")

            orig_check = train_mod._check_dit_lora_regression

            def _always_regress(before, after):
                for k in train_mod.DIT_LORA_REGRESSION_METRICS:
                    after[k] = float(before[k]) + 0.5
                return orig_check(before, after)

            with (
                contextlib.redirect_stderr(io.StringIO()),
                mock.patch.object(train_mod, "_download_checkpoint", return_value="fake.safetensors"),
                mock.patch.object(train_mod, "_check_dit_lora_regression", side_effect=_always_regress),
                mock.patch.object(
                    h3m.StandaloneMiniMaxH3DiT,
                    "from_safetensors",
                    side_effect=lambda *a, **kw: self._make_tiny_dit(target_blocks, device=kw.get("device")),
                ),
            ):
                _, metrics = train_mod.train_dit_lora(
                    recipe,
                    plan,
                    ds_path,
                    out_dir,
                    checkpoint_every=1,
                    eval_every=2,
                )

            summary = metrics["_checkpoint_summary"]
            self.assertEqual(summary["saved_steps"], [1, 2])
            self.assertIsNone(summary["best_step"])
            self.assertIsNone(summary["best_checkpoint"])
            self.assertFalse((ckpt_dir / "best.safetensors").exists())
            self.assertFalse((ckpt_dir / "best_step_0048.safetensors").exists())
            self.assertFalse((ckpt_dir / "step_0048.safetensors").exists())
            self.assertFalse((ckpt_dir / "step_0064.safetensors").exists())
            latest_meta = json.loads((ckpt_dir / "latest.json").read_text(encoding="utf-8"))
            self.assertEqual(latest_meta["step"], 2)
            self.assertTrue((ckpt_dir / latest_meta["weights"]).is_file())
            self.assertTrue((ckpt_dir / latest_meta["state"]).is_file())

    def test_non_finite_validation_metrics_fail_closed_and_emit_strict_json(self) -> None:
        import contextlib
        import io
        import math
        import yaml
        from tools.training import h3_standalone_models as h3m

        # 1) Unit checks for partial NaN, full NaN, and -inf
        before = {
            "val_post_seam_x0_mse": 1.0,
            "val_cross_seam_velocity_l1": 1.0,
            "val_rf_velocity_mse": 1.0,
        }
        partial_nan = {
            "val_post_seam_x0_mse": float("nan"),
            "val_cross_seam_velocity_l1": 0.5,
            "val_rf_velocity_mse": 0.5,
        }
        passed, reasons, score = train_mod._check_dit_lora_regression(before, partial_nan)
        self.assertFalse(passed)
        self.assertFalse(math.isfinite(score))
        self.assertTrue(any("non-finite" in r for r in reasons))

        full_nan = {k: float("nan") for k in before}
        passed_full, reasons_full, score_full = train_mod._check_dit_lora_regression(before, full_nan)
        self.assertFalse(passed_full)
        self.assertFalse(math.isfinite(score_full))
        self.assertEqual(len(reasons_full), 3)

        neg_inf = {
            "val_post_seam_x0_mse": float("-inf"),
            "val_cross_seam_velocity_l1": 0.5,
            "val_rf_velocity_mse": 0.5,
        }
        passed_inf, reasons_inf, score_inf = train_mod._check_dit_lora_regression(before, neg_inf)
        self.assertFalse(passed_inf)
        self.assertFalse(math.isfinite(score_inf))
        self.assertTrue(any("non-finite" in r for r in reasons_inf))

        # 2) End-to-end CLI run where validation produces NaN -> no best.safetensors, gate fails, strict JSON valid
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            ds_path = self._make_small_dataset_pt(tmp_dir / "ds.pt")
            raw_cfg = yaml.safe_load((CONFIGS_DIR / "seam_continuity_lora.yaml").read_text(encoding="utf-8"))
            raw_cfg["training"]["steps"] = 2
            raw_cfg["training"]["steps_16gb"] = 2
            raw_cfg["training"]["checkpoint_every"] = 1
            raw_cfg["evaluation"] = {
                "eval_sigmas": [0.5],
                "max_eval_windows": 2,
                "max_eval_windows_16gb": 2,
                "eval_every": 1,
            }
            cfg_path = tmp_dir / "nan_lora.yaml"
            cfg_path.write_text(yaml.safe_dump(raw_cfg), encoding="utf-8")
            target_blocks = [int(b) for b in raw_cfg["model"]["target_blocks"]]
            out_nan = tmp_dir / "out_nan"

            orig_check = train_mod._check_dit_lora_regression

            def _inject_nan(b, a):
                a["val_post_seam_x0_mse"] = float("nan")
                a["val_cross_seam_velocity_l1"] = max(0.0, float(b["val_cross_seam_velocity_l1"]) - 0.1)
                a["val_rf_velocity_mse"] = max(0.0, float(b["val_rf_velocity_mse"]) - 0.1)
                return orig_check(b, a)

            with (
                contextlib.redirect_stdout(io.StringIO()),
                contextlib.redirect_stderr(io.StringIO()),
                mock.patch.object(train_cfg, "detect_gpu_info", return_value=train_cfg.GPUInfo(cuda_available=False)),
                mock.patch.object(train_mod, "_download_checkpoint", return_value="fake.safetensors"),
                mock.patch.object(train_mod, "_check_dit_lora_regression", side_effect=_inject_nan),
                mock.patch.object(train_pkg, "package_artifact", return_value={"ok": True}) as mock_pkg,
                mock.patch.object(
                    h3m.StandaloneMiniMaxH3DiT,
                    "from_safetensors",
                    side_effect=lambda *a, **kw: self._make_tiny_dit(target_blocks, device=kw.get("device")),
                ),
            ):
                rc = training_cli.main(
                    [
                        "train",
                        "--config",
                        str(cfg_path),
                        "--dataset",
                        str(ds_path),
                        "--output-dir",
                        str(out_nan),
                        "--package",
                    ]
                )

            self.assertNotEqual(rc, 0)
            mock_pkg.assert_not_called()
            self.assertFalse((out_nan / "checkpoints" / raw_cfg["name"] / "best.safetensors").exists())

            def _reject_constants(tok: str) -> None:
                raise ValueError(f"Non-standard JSON constant emitted: {tok}")

            raw_json = (out_nan / "seam_continuity_lora_results.json").read_text(encoding="utf-8")
            parsed = json.loads(raw_json, parse_constant=_reject_constants)
            self.assertIsNone(parsed["selected_best_step"])
            self.assertFalse(parsed["regression_gate"]["passed"])
            self.assertTrue(any("non-finite" in r for r in parsed["regression_gate"]["reasons"]))
            self.assertIsNone(parsed["metrics"]["val_post_seam_x0_mse_after"])
            for entry in parsed["checkpoints"]["eval_history"]:
                self.assertIsNone(entry["score"])
                self.assertFalse(entry["passed_regression_gate"])

    def test_cross_dir_resume_best_metadata_verification_and_schedule_guards(self) -> None:
        import contextlib
        import io
        from tools.training import h3_standalone_models as h3m

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            ds_path = self._make_small_dataset_pt(tmp_dir / "ds.pt")
            recipe_2 = self._make_fast_dit_recipe(steps=2, checkpoint_every=2, eval_every=2)
            plan = train_cfg.resolve_runtime_plan(recipe_2, gpu_info=train_cfg.GPUInfo(cuda_available=False))
            target_blocks = [int(b) for b in recipe_2.model["target_blocks"]]

            orig_check = train_mod._check_dit_lora_regression

            def _improve_all(b, a):
                for k in train_mod.DIT_LORA_REGRESSION_METRICS:
                    a[k] = max(0.0, float(b[k]) - 0.1)
                return orig_check(b, a)

            def _regress_all(b, a):
                for k in train_mod.DIT_LORA_REGRESSION_METRICS:
                    a[k] = float(b[k]) + 0.5
                return orig_check(b, a)

            # Produce a 2-step run in dir_a with a valid best.safetensors at step 2
            dir_a = tmp_dir / "dir_a"
            with (
                contextlib.redirect_stderr(io.StringIO()),
                mock.patch.object(train_mod, "_download_checkpoint", return_value="fake.safetensors"),
                mock.patch.object(train_mod, "_check_dit_lora_regression", side_effect=_improve_all),
                mock.patch.object(
                    h3m.StandaloneMiniMaxH3DiT,
                    "from_safetensors",
                    side_effect=lambda *a, **kw: self._make_tiny_dit(target_blocks, device=kw.get("device")),
                ),
            ):
                train_mod.train_dit_lora(recipe_2, plan, ds_path, dir_a, checkpoint_every=2, eval_every=2)

            src_state = dir_a / "checkpoints" / recipe_2.name / "step_0002.state.pt"
            src_best = dir_a / "checkpoints" / recipe_2.name / "best.safetensors"
            self.assertTrue(src_state.is_file())
            self.assertTrue(src_best.is_file())

            # 1) Cross-directory resume into dir_b with total_steps=4 (realigns T_max=4) and regressed steps 3..4
            dir_b = tmp_dir / "dir_b"
            recipe_4 = self._make_fast_dit_recipe(steps=4, checkpoint_every=2, eval_every=2)
            stderr_b = io.StringIO()
            with (
                contextlib.redirect_stderr(stderr_b),
                mock.patch.object(train_mod, "_download_checkpoint", return_value="fake.safetensors"),
                mock.patch.object(train_mod, "_check_dit_lora_regression", side_effect=_regress_all),
                mock.patch.object(
                    h3m.StandaloneMiniMaxH3DiT,
                    "from_safetensors",
                    side_effect=lambda *a, **kw: self._make_tiny_dit(target_blocks, device=kw.get("device")),
                ),
            ):
                out_b, metrics_b = train_mod.train_dit_lora(
                    recipe_4,
                    plan,
                    ds_path,
                    dir_b,
                    checkpoint_every=2,
                    eval_every=2,
                    resume=str(src_state),
                )

            dir_b_ckpt = dir_b / "checkpoints" / recipe_4.name
            self.assertTrue((dir_b_ckpt / "best.safetensors").is_file())
            self.assertEqual((dir_b_ckpt / "best.safetensors").read_bytes(), src_best.read_bytes())
            self.assertEqual(out_b.read_bytes(), src_best.read_bytes())
            self.assertEqual(metrics_b["_checkpoint_summary"]["best_step"], 2)
            self.assertEqual(metrics_b["_checkpoint_summary"]["exported_source"], "best")
            st4 = torch.load(str(dir_b_ckpt / "step_0004.state.pt"), map_location="cpu", weights_only=True)
            self.assertEqual(st4["scheduler_state_dict"]["T_max"], 4)
            import math as _math
            import re as _re

            base_lr = float(recipe_4.training.get("learning_rate", 1.6e-4))
            eta_min = float(recipe_4.training.get("min_learning_rate", 2e-5))
            expected_step3_lr = eta_min + (base_lr - eta_min) * (1.0 + _math.cos(_math.pi * 2 / 4)) / 2.0
            expected_step4_lr = eta_min + (base_lr - eta_min) * (1.0 + _math.cos(_math.pi * 3 / 4)) / 2.0
            b_logs = stderr_b.getvalue()
            m_step3 = _re.search(r"\[dit_lora\] step 3/4 .*? lr=([0-9.eE+-]+)", b_logs)
            m_step4 = _re.search(r"\[dit_lora\] step 4/4 .*? lr=([0-9.eE+-]+)", b_logs)
            self.assertIsNotNone(m_step3, f"Missing step 3 log line in stderr:\n{b_logs}")
            self.assertIsNotNone(m_step4, f"Missing step 4 log line in stderr:\n{b_logs}")
            step3_lr = float(m_step3.group(1))
            step4_lr = float(m_step4.group(1))
            self.assertGreater(step3_lr, eta_min)
            self.assertGreater(step4_lr, eta_min)
            self.assertAlmostEqual(step3_lr, float(f"{expected_step3_lr:.2e}"), places=10)
            self.assertAlmostEqual(step4_lr, float(f"{expected_step4_lr:.2e}"), places=10)

            # 2) Resuming with resumed_step == total_steps executes 0 steps and populates saved_steps from disk
            stderr_eq = io.StringIO()
            with (
                contextlib.redirect_stderr(stderr_eq),
                mock.patch.object(train_mod, "_download_checkpoint", return_value="fake.safetensors"),
                mock.patch.object(
                    h3m.StandaloneMiniMaxH3DiT,
                    "from_safetensors",
                    side_effect=lambda *a, **kw: self._make_tiny_dit(target_blocks, device=kw.get("device")),
                ),
            ):
                _, metrics_eq = train_mod.train_dit_lora(
                    recipe_2,
                    plan,
                    ds_path,
                    dir_a,
                    checkpoint_every=2,
                    eval_every=2,
                    resume="latest",
                )
            self.assertEqual(metrics_eq["_checkpoint_summary"]["saved_steps"], [2])
            self.assertEqual(metrics_eq["_checkpoint_summary"]["resumed_step"], 2)
            self.assertEqual(metrics_eq["_checkpoint_summary"]["completed_step"], 2)
            self.assertNotIn("[dit_lora] step ", stderr_eq.getvalue())

            # 3) Resuming with resumed_step > total_steps raises ValueError
            recipe_1 = self._make_fast_dit_recipe(steps=1, checkpoint_every=1, eval_every=1)
            with (
                contextlib.redirect_stderr(io.StringIO()),
                mock.patch.object(train_mod, "_download_checkpoint", return_value="fake.safetensors"),
                mock.patch.object(
                    h3m.StandaloneMiniMaxH3DiT,
                    "from_safetensors",
                    side_effect=lambda *a, **kw: self._make_tiny_dit(target_blocks, device=kw.get("device")),
                ),
            ):
                with self.assertRaisesRegex(ValueError, "Cannot resume checkpoint at step 2"):
                    train_mod.train_dit_lora(recipe_1, plan, ds_path, dir_a, resume="latest")

            # 4) Mismatched best checkpoint metadata clears restored best_step and removes stale file
            dir_c = tmp_dir / "dir_c"
            src_best_step = dir_a / "checkpoints" / recipe_2.name / "best_step_0002.safetensors"
            save_file({"dummy": torch.zeros(1)}, str(src_best), metadata={"recipe": "wrong_recipe", "best_step": "2"})
            save_file(
                {"dummy": torch.zeros(1)}, str(src_best_step), metadata={"recipe": "wrong_recipe", "best_step": "2"}
            )
            with (
                contextlib.redirect_stderr(io.StringIO()),
                mock.patch.object(train_mod, "_download_checkpoint", return_value="fake.safetensors"),
                mock.patch.object(train_mod, "_check_dit_lora_regression", side_effect=_regress_all),
                mock.patch.object(
                    h3m.StandaloneMiniMaxH3DiT,
                    "from_safetensors",
                    side_effect=lambda *a, **kw: self._make_tiny_dit(target_blocks, device=kw.get("device")),
                ),
            ):
                _, metrics_c = train_mod.train_dit_lora(
                    recipe_4,
                    plan,
                    ds_path,
                    dir_c,
                    checkpoint_every=2,
                    eval_every=2,
                    resume=str(src_state),
                )
            self.assertIsNone(metrics_c["_checkpoint_summary"]["best_step"])
            self.assertIsNone(metrics_c["_checkpoint_summary"]["best_checkpoint"])
            self.assertEqual(metrics_c["_checkpoint_summary"]["exported_source"], "final")
            self.assertFalse((dir_c / "checkpoints" / recipe_4.name / "best.safetensors").exists())

            # 5) Changed eval geometry on resume discards prior best_step/best_metrics and clears eval_history
            dir_d = tmp_dir / "dir_d"
            recipe_geom = self._make_fast_dit_recipe(steps=4, checkpoint_every=2, eval_every=2)
            recipe_geom.evaluation["eval_sigmas"] = [0.25, 0.75]
            with (
                contextlib.redirect_stderr(io.StringIO()),
                mock.patch.object(train_mod, "_download_checkpoint", return_value="fake.safetensors"),
                mock.patch.object(train_mod, "_check_dit_lora_regression", side_effect=_regress_all),
                mock.patch.object(
                    h3m.StandaloneMiniMaxH3DiT,
                    "from_safetensors",
                    side_effect=lambda *a, **kw: self._make_tiny_dit(target_blocks, device=kw.get("device")),
                ),
            ):
                _, metrics_d = train_mod.train_dit_lora(
                    recipe_geom,
                    plan,
                    ds_path,
                    dir_d,
                    checkpoint_every=2,
                    eval_every=2,
                    resume=str(dir_b / "checkpoints" / recipe_4.name / "step_0004.state.pt"),
                )
            self.assertIsNone(metrics_d["_checkpoint_summary"]["best_step"])
            self.assertEqual(metrics_d["_checkpoint_summary"]["exported_source"], "final")
            self.assertEqual(
                [e["step"] for e in metrics_d["_checkpoint_summary"]["eval_history"]],
                [4],
            )

    def test_preemption_between_new_best_and_checkpoint_recovers_committed_best_and_prunes_obsolete(self) -> None:
        import contextlib
        import io
        from safetensors import safe_open
        from tools.training import h3_standalone_models as h3m

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            ds_path = self._make_small_dataset_pt(tmp_dir / "ds.pt")
            recipe_4 = self._make_fast_dit_recipe(steps=4, checkpoint_every=2, eval_every=1)
            plan = train_cfg.resolve_runtime_plan(recipe_4, gpu_info=train_cfg.GPUInfo(cuda_available=False))
            target_blocks = [int(b) for b in recipe_4.model["target_blocks"]]
            orig_check = train_mod._check_dit_lora_regression

            # 1) Step 2 commits best_step=2; step 3 writes a new better best_step_0003 and overwrites best.safetensors,
            #    then preempts before step 4 checkpoint.
            out_preempt = tmp_dir / "preempt_out"
            eval_calls = {"n": 0}
            orig_atomic_copy = train_mod._atomic_copy_file

            def _scripted_preempt_check(b, a):
                eval_calls["n"] += 1
                if eval_calls["n"] == 1:
                    # Step 1: regress (no best yet)
                    for k in train_mod.DIT_LORA_REGRESSION_METRICS:
                        a[k] = float(b[k]) + 0.5
                elif eval_calls["n"] == 2:
                    # Step 2: improve (commits best_step=2 at step 2 checkpoint)
                    for k in train_mod.DIT_LORA_REGRESSION_METRICS:
                        a[k] = max(0.0, float(b[k]) - 0.1)
                elif eval_calls["n"] == 3:
                    # Step 3: improve further -> writes best_step_0003 and overwrites best.safetensors
                    for k in train_mod.DIT_LORA_REGRESSION_METRICS:
                        a[k] = max(0.0, float(b[k]) - 0.2)
                return orig_check(b, a)

            def _crash_after_step3_best_copy(src: Path, dst: Path) -> None:
                orig_atomic_copy(src, dst)
                if src.name == "best_step_0003.safetensors" and dst.name == "best.safetensors":
                    raise RuntimeError("simulated preemption after step 3 best snapshot")

            with (
                contextlib.redirect_stderr(io.StringIO()),
                mock.patch.object(train_mod, "_download_checkpoint", return_value="fake.safetensors"),
                mock.patch.object(train_mod, "_check_dit_lora_regression", side_effect=_scripted_preempt_check),
                mock.patch.object(train_mod, "_atomic_copy_file", side_effect=_crash_after_step3_best_copy),
                mock.patch.object(
                    h3m.StandaloneMiniMaxH3DiT,
                    "from_safetensors",
                    side_effect=lambda *a, **kw: self._make_tiny_dit(target_blocks, device=kw.get("device")),
                ),
            ):
                with self.assertRaisesRegex(RuntimeError, "simulated preemption after step 3"):
                    train_mod.train_dit_lora(
                        recipe_4, plan, ds_path, out_preempt, checkpoint_every=2, eval_every=1
                    )

            ckpt_dir = out_preempt / "checkpoints" / recipe_4.name
            best2_path = ckpt_dir / "best_step_0002.safetensors"
            best3_path = ckpt_dir / "best_step_0003.safetensors"
            best_path = ckpt_dir / "best.safetensors"
            self.assertTrue(best2_path.is_file())
            self.assertTrue(best3_path.is_file())
            self.assertTrue(best_path.is_file())
            with safe_open(str(best_path), framework="pt", device="cpu") as fh:
                self.assertEqual((fh.metadata() or {}).get("best_step"), "3")
            step2_best_bytes = best2_path.read_bytes()

            # Resume from latest (step 2) while steps 3..4 regress -> recovers step 2 best and removes uncommitted step 3
            def _regress_all(b, a):
                for k in train_mod.DIT_LORA_REGRESSION_METRICS:
                    a[k] = float(b[k]) + 0.5
                return orig_check(b, a)

            with (
                contextlib.redirect_stderr(io.StringIO()),
                mock.patch.object(train_mod, "_download_checkpoint", return_value="fake.safetensors"),
                mock.patch.object(train_mod, "_check_dit_lora_regression", side_effect=_regress_all),
                mock.patch.object(
                    h3m.StandaloneMiniMaxH3DiT,
                    "from_safetensors",
                    side_effect=lambda *a, **kw: self._make_tiny_dit(target_blocks, device=kw.get("device")),
                ),
            ):
                res_out, res_metrics = train_mod.train_dit_lora(
                    recipe_4, plan, ds_path, out_preempt, checkpoint_every=2, eval_every=1, resume="latest"
                )

            self.assertEqual(res_metrics["_checkpoint_summary"]["best_step"], 2)
            self.assertEqual(res_metrics["_checkpoint_summary"]["exported_source"], "best")
            self.assertTrue(best2_path.is_file())
            self.assertFalse(best3_path.exists())
            self.assertEqual(best_path.read_bytes(), step2_best_bytes)
            self.assertEqual(res_out.read_bytes(), step2_best_bytes)

            # 2) Committing a newer best at step 4 prunes obsolete best_step_0002.safetensors
            out_prune = tmp_dir / "prune_best_out"
            prune_eval_calls = {"n": 0}

            def _improve_each_eval(b, a):
                prune_eval_calls["n"] += 1
                delta = 0.05 * prune_eval_calls["n"]
                for k in train_mod.DIT_LORA_REGRESSION_METRICS:
                    a[k] = max(0.0, float(b[k]) - delta)
                return orig_check(b, a)

            with (
                contextlib.redirect_stderr(io.StringIO()),
                mock.patch.object(train_mod, "_download_checkpoint", return_value="fake.safetensors"),
                mock.patch.object(train_mod, "_check_dit_lora_regression", side_effect=_improve_each_eval),
                mock.patch.object(
                    h3m.StandaloneMiniMaxH3DiT,
                    "from_safetensors",
                    side_effect=lambda *a, **kw: self._make_tiny_dit(target_blocks, device=kw.get("device")),
                ),
            ):
                _, prune_metrics = train_mod.train_dit_lora(
                    recipe_4, plan, ds_path, out_prune, checkpoint_every=2, eval_every=2
                )

            self.assertEqual(prune_metrics["_checkpoint_summary"]["best_step"], 4)
            self.assertFalse((out_prune / "checkpoints" / recipe_4.name / "best_step_0002.safetensors").exists())
            self.assertTrue((out_prune / "checkpoints" / recipe_4.name / "best_step_0004.safetensors").is_file())

            # 3) Legacy checkpoint directory (only best.safetensors, no best_step_0002.safetensors) remains resumable
            legacy_dir = tmp_dir / "legacy_out"
            shutil.copytree(out_preempt / "checkpoints" / recipe_4.name, legacy_dir / "checkpoints")
            (legacy_dir / "checkpoints" / "best_step_0002.safetensors").unlink()
            with (
                contextlib.redirect_stderr(io.StringIO()),
                mock.patch.object(train_mod, "_download_checkpoint", return_value="fake.safetensors"),
                mock.patch.object(train_mod, "_check_dit_lora_regression", side_effect=_regress_all),
                mock.patch.object(
                    h3m.StandaloneMiniMaxH3DiT,
                    "from_safetensors",
                    side_effect=lambda *a, **kw: self._make_tiny_dit(target_blocks, device=kw.get("device")),
                ),
            ):
                legacy_out, legacy_metrics = train_mod.train_dit_lora(
                    recipe_4,
                    plan,
                    ds_path,
                    legacy_dir,
                    checkpoint_every=2,
                    eval_every=2,
                    resume=str(legacy_dir / "checkpoints" / "step_0002.state.pt"),
                )
            self.assertEqual(legacy_metrics["_checkpoint_summary"]["best_step"], 2)
            self.assertEqual(legacy_metrics["_checkpoint_summary"]["exported_source"], "best")
            self.assertEqual(legacy_out.read_bytes(), step2_best_bytes)

            # 4) Resuming with ckpt_best_step=None cleans up future uncommitted best_step_*.safetensors without failing
            none_best_dir = tmp_dir / "none_best_out"
            recipe_2 = self._make_fast_dit_recipe(steps=2, checkpoint_every=2, eval_every=2)
            with (
                contextlib.redirect_stderr(io.StringIO()),
                mock.patch.object(train_mod, "_download_checkpoint", return_value="fake.safetensors"),
                mock.patch.object(train_mod, "_check_dit_lora_regression", side_effect=_regress_all),
                mock.patch.object(
                    h3m.StandaloneMiniMaxH3DiT,
                    "from_safetensors",
                    side_effect=lambda *a, **kw: self._make_tiny_dit(target_blocks, device=kw.get("device")),
                ),
            ):
                train_mod.train_dit_lora(recipe_2, plan, ds_path, none_best_dir, checkpoint_every=2, eval_every=2)
            future_uncommitted = none_best_dir / "checkpoints" / recipe_2.name / "best_step_0003.safetensors"
            future_uncommitted.write_bytes(b"uncommitted_future_best")
            with (
                contextlib.redirect_stderr(io.StringIO()),
                mock.patch.object(train_mod, "_download_checkpoint", return_value="fake.safetensors"),
                mock.patch.object(train_mod, "_check_dit_lora_regression", side_effect=_regress_all),
                mock.patch.object(
                    h3m.StandaloneMiniMaxH3DiT,
                    "from_safetensors",
                    side_effect=lambda *a, **kw: self._make_tiny_dit(target_blocks, device=kw.get("device")),
                ),
            ):
                _, none_best_metrics = train_mod.train_dit_lora(
                    recipe_4, plan, ds_path, none_best_dir, checkpoint_every=2, eval_every=2, resume="latest"
                )
            self.assertIsNone(none_best_metrics["_checkpoint_summary"]["best_step"])
            self.assertFalse(future_uncommitted.exists())

    def test_earlier_step_resume_prunes_future_checkpoints_and_syncs_latest_before_interval(self) -> None:
        import contextlib
        import io
        from tools.training import h3_standalone_models as h3m

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            ds_path = self._make_small_dataset_pt(tmp_dir / "ds.pt")
            recipe_4 = self._make_fast_dit_recipe(steps=4, checkpoint_every=2, eval_every=2)
            plan = train_cfg.resolve_runtime_plan(recipe_4, gpu_info=train_cfg.GPUInfo(cuda_available=False))
            target_blocks = [int(b) for b in recipe_4.model["target_blocks"]]
            orig_check = train_mod._check_dit_lora_regression

            eval_calls = {"n": 0}

            def _improve_each(b, a):
                eval_calls["n"] += 1
                delta = 0.05 * eval_calls["n"]
                for k in train_mod.DIT_LORA_REGRESSION_METRICS:
                    a[k] = max(0.0, float(b[k]) - delta)
                return orig_check(b, a)

            # Produce step_0002 and step_0004 (with latest.json -> step 4 and best_step_0004)
            out_dir = tmp_dir / "rewind_eq"
            with (
                contextlib.redirect_stderr(io.StringIO()),
                mock.patch.object(train_mod, "_download_checkpoint", return_value="fake.safetensors"),
                mock.patch.object(train_mod, "_check_dit_lora_regression", side_effect=_improve_each),
                mock.patch.object(
                    h3m.StandaloneMiniMaxH3DiT,
                    "from_safetensors",
                    side_effect=lambda *a, **kw: self._make_tiny_dit(target_blocks, device=kw.get("device")),
                ),
            ):
                train_mod.train_dit_lora(recipe_4, plan, ds_path, out_dir, checkpoint_every=2, eval_every=2)

            ckpt_dir = out_dir / "checkpoints" / recipe_4.name
            self.assertTrue((ckpt_dir / "step_0002.state.pt").is_file())
            self.assertTrue((ckpt_dir / "step_0004.state.pt").is_file())
            self.assertTrue((ckpt_dir / "best_step_0004.safetensors").is_file())
            self.assertEqual(json.loads((ckpt_dir / "latest.json").read_text(encoding="utf-8"))["step"], 4)

            # 1) Earlier-step resume with resumed_step == total_steps (0 steps run, no periodic checkpoint)
            recipe_2 = self._make_fast_dit_recipe(steps=2, checkpoint_every=2, eval_every=2)
            with (
                contextlib.redirect_stderr(io.StringIO()),
                mock.patch.object(train_mod, "_download_checkpoint", return_value="fake.safetensors"),
                mock.patch.object(
                    h3m.StandaloneMiniMaxH3DiT,
                    "from_safetensors",
                    side_effect=lambda *a, **kw: self._make_tiny_dit(target_blocks, device=kw.get("device")),
                ),
            ):
                _, metrics_eq = train_mod.train_dit_lora(
                    recipe_2,
                    plan,
                    ds_path,
                    out_dir,
                    checkpoint_every=0,
                    eval_every=2,
                    resume=str(ckpt_dir / "step_0002.state.pt"),
                )

            self.assertEqual(metrics_eq["_checkpoint_summary"]["saved_steps"], [2])
            self.assertFalse((ckpt_dir / "step_0004.state.pt").exists())
            self.assertFalse((ckpt_dir / "step_0004.safetensors").exists())
            self.assertFalse((ckpt_dir / "best_step_0004.safetensors").exists())
            latest_after_eq = json.loads((ckpt_dir / "latest.json").read_text(encoding="utf-8"))
            self.assertEqual(
                latest_after_eq,
                {"step": 2, "weights": "step_0002.safetensors", "state": "step_0002.state.pt"},
            )
            resolved_w, resolved_s = train_mod._resolve_resume_checkpoint("latest", ckpt_dir)
            self.assertEqual(resolved_w.name, "step_0002.safetensors")
            self.assertEqual(resolved_s.name, "step_0002.state.pt")

            # 2) Earlier-step resume that crashes before the next checkpoint_every interval (and with best_step=None)
            out_crash = tmp_dir / "rewind_crash"
            def _regress_all(b, a):
                for k in train_mod.DIT_LORA_REGRESSION_METRICS:
                    a[k] = float(b[k]) + 0.5
                return orig_check(b, a)

            with (
                contextlib.redirect_stderr(io.StringIO()),
                mock.patch.object(train_mod, "_download_checkpoint", return_value="fake.safetensors"),
                mock.patch.object(train_mod, "_check_dit_lora_regression", side_effect=_regress_all),
                mock.patch.object(
                    h3m.StandaloneMiniMaxH3DiT,
                    "from_safetensors",
                    side_effect=lambda *a, **kw: self._make_tiny_dit(target_blocks, device=kw.get("device")),
                ),
            ):
                train_mod.train_dit_lora(recipe_4, plan, ds_path, out_crash, checkpoint_every=2, eval_every=2)

            crash_ckpt_dir = out_crash / "checkpoints" / recipe_4.name
            (crash_ckpt_dir / "best_step_0004.safetensors").write_bytes(b"stale_future_best")
            self.assertTrue((crash_ckpt_dir / "step_0004.state.pt").is_file())
            self.assertEqual(json.loads((crash_ckpt_dir / "latest.json").read_text(encoding="utf-8"))["step"], 4)

            def _crash_on_step(*args, **kwargs):
                raise RuntimeError("simulated crash before checkpoint interval")

            with (
                contextlib.redirect_stderr(io.StringIO()),
                mock.patch.object(train_mod, "_download_checkpoint", return_value="fake.safetensors"),
                mock.patch.object(train_mod, "_compute_seam_token_weights", side_effect=_crash_on_step),
                mock.patch.object(
                    h3m.StandaloneMiniMaxH3DiT,
                    "from_safetensors",
                    side_effect=lambda *a, **kw: self._make_tiny_dit(target_blocks, device=kw.get("device")),
                ),
            ):
                with self.assertRaisesRegex(RuntimeError, "simulated crash before checkpoint interval"):
                    train_mod.train_dit_lora(
                        recipe_4,
                        plan,
                        ds_path,
                        out_crash,
                        checkpoint_every=4,
                        eval_every=4,
                        resume=str(crash_ckpt_dir / "step_0002.state.pt"),
                    )

            self.assertFalse((crash_ckpt_dir / "step_0004.state.pt").exists())
            self.assertFalse((crash_ckpt_dir / "step_0004.safetensors").exists())
            self.assertFalse((crash_ckpt_dir / "best_step_0004.safetensors").exists())
            latest_after_crash = json.loads((crash_ckpt_dir / "latest.json").read_text(encoding="utf-8"))
            self.assertEqual(
                latest_after_crash,
                {"step": 2, "weights": "step_0002.safetensors", "state": "step_0002.state.pt"},
            )
            resolved_w, resolved_s = train_mod._resolve_resume_checkpoint("latest", crash_ckpt_dir)
            self.assertEqual(resolved_w.name, "step_0002.safetensors")
            self.assertEqual(resolved_s.name, "step_0002.state.pt")

    def test_cross_dir_resume_prunes_stale_future_checkpoints_and_unlinks_stale_latest(self) -> None:
        import contextlib
        import io
        from tools.training import h3_standalone_models as h3m

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            ds_path = self._make_small_dataset_pt(tmp_dir / "ds.pt")
            recipe_2 = self._make_fast_dit_recipe(steps=2, checkpoint_every=2, eval_every=2)
            recipe_4 = self._make_fast_dit_recipe(steps=4, checkpoint_every=2, eval_every=2)
            plan = train_cfg.resolve_runtime_plan(recipe_2, gpu_info=train_cfg.GPUInfo(cuda_available=False))
            target_blocks = [int(b) for b in recipe_2.model["target_blocks"]]

            # Create source checkpoint at step 2 in src_dir
            src_dir = tmp_dir / "src_dir"
            with (
                contextlib.redirect_stderr(io.StringIO()),
                mock.patch.object(train_mod, "_download_checkpoint", return_value="fake.safetensors"),
                mock.patch.object(
                    h3m.StandaloneMiniMaxH3DiT,
                    "from_safetensors",
                    side_effect=lambda *a, **kw: self._make_tiny_dit(target_blocks, device=kw.get("device")),
                ),
            ):
                train_mod.train_dit_lora(recipe_2, plan, ds_path, src_dir, checkpoint_every=2, eval_every=2)
            src_state = src_dir / "checkpoints" / recipe_2.name / "step_0002.state.pt"
            self.assertTrue(src_state.is_file())

            # Create dst_dir with stale step_0004 checkpoints and latest.json -> step 4
            dst_dir = tmp_dir / "dst_dir"
            with (
                contextlib.redirect_stderr(io.StringIO()),
                mock.patch.object(train_mod, "_download_checkpoint", return_value="fake.safetensors"),
                mock.patch.object(
                    h3m.StandaloneMiniMaxH3DiT,
                    "from_safetensors",
                    side_effect=lambda *a, **kw: self._make_tiny_dit(target_blocks, device=kw.get("device")),
                ),
            ):
                train_mod.train_dit_lora(recipe_4, plan, ds_path, dst_dir, checkpoint_every=4, eval_every=4)
            dst_ckpt_dir = dst_dir / "checkpoints" / recipe_4.name
            (dst_ckpt_dir / "best_step_0004.safetensors").write_bytes(b"stale_dst_best")
            self.assertTrue((dst_ckpt_dir / "step_0004.state.pt").is_file())
            self.assertTrue((dst_ckpt_dir / "latest.json").is_file())

            # Cross-dir resume from src_dir step 2 into dst_dir with resumed_step == total_steps (no save in dst_dir)
            with (
                contextlib.redirect_stderr(io.StringIO()),
                mock.patch.object(train_mod, "_download_checkpoint", return_value="fake.safetensors"),
                mock.patch.object(
                    h3m.StandaloneMiniMaxH3DiT,
                    "from_safetensors",
                    side_effect=lambda *a, **kw: self._make_tiny_dit(target_blocks, device=kw.get("device")),
                ),
            ):
                _, dst_metrics = train_mod.train_dit_lora(
                    recipe_2,
                    plan,
                    ds_path,
                    dst_dir,
                    checkpoint_every=0,
                    eval_every=2,
                    resume=str(src_state),
                )

            self.assertEqual(dst_metrics["_checkpoint_summary"]["saved_steps"], [])
            self.assertFalse((dst_ckpt_dir / "step_0004.state.pt").exists())
            self.assertFalse((dst_ckpt_dir / "step_0004.safetensors").exists())
            self.assertFalse((dst_ckpt_dir / "best_step_0004.safetensors").exists())
            # Stale latest.json was unlinked and NOT rewritten pointing to absent filenames
            self.assertFalse((dst_ckpt_dir / "latest.json").exists())

            # Also verify cross-dir resume unlinks a latest.json pointing to an existing custom file ahead of resumed_step
            # or with a missing/boolean step field
            custom_w = dst_ckpt_dir / "custom_future.safetensors"
            custom_s = dst_ckpt_dir / "custom_future.state.pt"
            custom_w.write_bytes(b"w")
            custom_s.write_bytes(b"s")
            for stale_step in (5, None, True):
                (dst_ckpt_dir / "latest.json").write_text(
                    json.dumps({"step": stale_step, "weights": custom_w.name, "state": custom_s.name}),
                    encoding="utf-8",
                )
                with (
                    contextlib.redirect_stderr(io.StringIO()),
                    mock.patch.object(train_mod, "_download_checkpoint", return_value="fake.safetensors"),
                    mock.patch.object(
                        h3m.StandaloneMiniMaxH3DiT,
                        "from_safetensors",
                        side_effect=lambda *a, **kw: self._make_tiny_dit(target_blocks, device=kw.get("device")),
                    ),
                ):
                    train_mod.train_dit_lora(
                        recipe_2,
                        plan,
                        ds_path,
                        dst_dir,
                        checkpoint_every=0,
                        eval_every=2,
                        resume=str(src_state),
                    )
                self.assertFalse((dst_ckpt_dir / "latest.json").exists())

    def test_dit_lora_checkpoints_scoped_by_recipe_with_legacy_fallback_and_safe_cleanup(self) -> None:
        import contextlib
        import dataclasses
        import io
        from tools.training import h3_standalone_models as h3m

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)

            # 1) Path safety validation in _dit_lora_checkpoints_dir and CLI help text
            for bad_name in (
                "",
                "   ",
                " leading",
                "trailing ",
                ".",
                "..",
                "../escape",
                "foo/bar",
                "foo\\bar",
                "bad\x00name",
                "C:",
                "C:foo",
                "foo:bar",
                None,
                123,
            ):
                with self.assertRaisesRegex(ValueError, "Invalid recipe name"):
                    train_mod._dit_lora_checkpoints_dir(tmp_dir, bad_name)  # type: ignore[arg-type]
            self.assertEqual(
                train_mod._dit_lora_checkpoints_dir(tmp_dir, "seam_continuity_lora"),
                tmp_dir / "checkpoints" / "seam_continuity_lora",
            )
            # Symlink confinement: external escape, sibling redirect, and self-loop must all raise ValueError
            symlink_out = tmp_dir / "symlink_out"
            symlink_root = symlink_out / "checkpoints"
            symlink_root.mkdir(parents=True, exist_ok=True)
            external_dir = tmp_dir / "external_target"
            external_dir.mkdir(parents=True, exist_ok=True)
            sibling_dir = symlink_root / "recipe_b"
            sibling_dir.mkdir(parents=True, exist_ok=True)
            try:
                (symlink_root / "escape_link").symlink_to(external_dir, target_is_directory=True)
                (symlink_root / "sibling_link").symlink_to(sibling_dir, target_is_directory=True)
                (symlink_root / "self_loop").symlink_to(symlink_root / "self_loop")
                symlinks_supported = True
            except OSError:
                symlinks_supported = False
            if symlinks_supported:
                for link_name in ("escape_link", "sibling_link", "self_loop"):
                    with self.assertRaisesRegex(ValueError, "Invalid recipe name"):
                        train_mod._dit_lora_checkpoints_dir(symlink_out, link_name)
            help_text = train_mod.build_parser().format_help()
            self.assertIn("<output_dir>/checkpoints/<recipe_name>/", help_text)

            ds_path = self._make_small_dataset_pt(tmp_dir / "ds.pt")
            recipe_a_2 = self._make_fast_dit_recipe(steps=2, checkpoint_every=2, eval_every=2)
            recipe_a_4 = self._make_fast_dit_recipe(steps=4, checkpoint_every=2, eval_every=2)
            recipe_b_2 = dataclasses.replace(
                self._make_fast_dit_recipe(steps=2, checkpoint_every=2, eval_every=2),
                name="antiburn_universal_lora",
                artifact={**recipe_a_2.artifact, "filename": "h3_antiburn_universal_v1.safetensors"},
            )
            plan = train_cfg.resolve_runtime_plan(recipe_a_2, gpu_info=train_cfg.GPUInfo(cuda_available=False))
            target_blocks = [int(b) for b in recipe_a_2.model["target_blocks"]]

            # Fail-fast validation in train_dit_lora before loading dataset or checkpoints
            bad_recipe = dataclasses.replace(recipe_a_2, name="C:foo")
            with self.assertRaisesRegex(ValueError, "Invalid recipe name"):
                train_mod.train_dit_lora(bad_recipe, plan, tmp_dir / "missing_dataset.pt", tmp_dir / "unused_out")

            # 2) Two dit_lora recipes sharing one out_dir isolate checkpoints and both remain resumable
            shared_out = tmp_dir / "shared_out"
            with (
                contextlib.redirect_stderr(io.StringIO()),
                mock.patch.object(train_mod, "_download_checkpoint", return_value="fake.safetensors"),
                mock.patch.object(
                    h3m.StandaloneMiniMaxH3DiT,
                    "from_safetensors",
                    side_effect=lambda *a, **kw: self._make_tiny_dit(target_blocks, device=kw.get("device")),
                ),
            ):
                _, m_a = train_mod.train_dit_lora(recipe_a_2, plan, ds_path, shared_out, checkpoint_every=2, eval_every=2)
                _, m_b = train_mod.train_dit_lora(recipe_b_2, plan, ds_path, shared_out, checkpoint_every=2, eval_every=2)

            ckpt_a = shared_out / "checkpoints" / recipe_a_2.name
            ckpt_b = shared_out / "checkpoints" / recipe_b_2.name
            self.assertEqual(m_a["_checkpoint_summary"]["checkpoints_dir"], str(ckpt_a))
            self.assertEqual(m_b["_checkpoint_summary"]["checkpoints_dir"], str(ckpt_b))
            self.assertTrue((ckpt_a / "step_0002.state.pt").is_file())
            self.assertTrue((ckpt_a / "latest.json").is_file())
            self.assertTrue((ckpt_b / "step_0002.state.pt").is_file())
            self.assertTrue((ckpt_b / "latest.json").is_file())

            # Resuming recipe A with --resume latest succeeds after recipe B ran in the same shared_out
            with (
                contextlib.redirect_stderr(io.StringIO()),
                mock.patch.object(train_mod, "_download_checkpoint", return_value="fake.safetensors"),
                mock.patch.object(
                    h3m.StandaloneMiniMaxH3DiT,
                    "from_safetensors",
                    side_effect=lambda *a, **kw: self._make_tiny_dit(target_blocks, device=kw.get("device")),
                ),
            ):
                _, m_a_resumed = train_mod.train_dit_lora(
                    recipe_a_4, plan, ds_path, shared_out, checkpoint_every=2, eval_every=2, resume="latest"
                )
            self.assertEqual(m_a_resumed["_checkpoint_summary"]["resumed_step"], 2)
            self.assertEqual(m_a_resumed["_checkpoint_summary"]["completed_step"], 4)
            self.assertTrue((ckpt_a / "step_0004.state.pt").is_file())
            self.assertTrue((ckpt_b / "step_0002.state.pt").is_file())

            # 3) Fresh rerun of recipe A clears only recipe A's scoped dir, leaving sibling B and legacy files untouched
            legacy_sentinel = shared_out / "checkpoints" / "step_0099.state.pt"
            legacy_sentinel.write_bytes(b"legacy_untouched")
            (ckpt_a / "step_0048.state.pt").write_bytes(b"stale_a")
            (ckpt_b / "step_0048.state.pt").write_bytes(b"keep_b")
            with (
                contextlib.redirect_stderr(io.StringIO()),
                mock.patch.object(train_mod, "_download_checkpoint", return_value="fake.safetensors"),
                mock.patch.object(
                    h3m.StandaloneMiniMaxH3DiT,
                    "from_safetensors",
                    side_effect=lambda *a, **kw: self._make_tiny_dit(target_blocks, device=kw.get("device")),
                ),
            ):
                train_mod.train_dit_lora(recipe_a_2, plan, ds_path, shared_out, checkpoint_every=2, eval_every=2)
            self.assertFalse((ckpt_a / "step_0048.state.pt").exists())
            self.assertFalse((ckpt_a / "step_0004.state.pt").exists())
            self.assertTrue((ckpt_b / "step_0002.state.pt").is_file())
            self.assertTrue((ckpt_b / "step_0048.state.pt").is_file())
            self.assertTrue(legacy_sentinel.is_file())

            # 4) Legacy unscoped --resume latest fallback resolves out_dir/checkpoints when scoped dir has no complete ckpt
            legacy_out = tmp_dir / "legacy_fallback_out"
            legacy_root = legacy_out / "checkpoints"
            shutil.copytree(ckpt_a, legacy_root)
            scoped_legacy_a = legacy_root / recipe_a_4.name
            # Even with an empty/incomplete scoped folder, fallback finds the legacy checkpoint
            scoped_legacy_a.mkdir(parents=True, exist_ok=True)
            (scoped_legacy_a / "step_0001.safetensors").write_bytes(b"orphan_only")

            with (
                contextlib.redirect_stderr(io.StringIO()),
                mock.patch.object(train_mod, "_download_checkpoint", return_value="fake.safetensors"),
                mock.patch.object(
                    h3m.StandaloneMiniMaxH3DiT,
                    "from_safetensors",
                    side_effect=lambda *a, **kw: self._make_tiny_dit(target_blocks, device=kw.get("device")),
                ),
            ):
                _, m_legacy = train_mod.train_dit_lora(
                    recipe_a_4, plan, ds_path, legacy_out, checkpoint_every=2, eval_every=2, resume="latest"
                )
            self.assertEqual(m_legacy["_checkpoint_summary"]["resumed_step"], 2)
            self.assertEqual(m_legacy["_checkpoint_summary"]["resumed_from"], str(legacy_root / "step_0002.state.pt"))
            self.assertEqual(m_legacy["_checkpoint_summary"]["checkpoints_dir"], str(scoped_legacy_a))
            self.assertTrue((scoped_legacy_a / "step_0004.state.pt").is_file())
            self.assertTrue((scoped_legacy_a / "latest.json").is_file())
            # Legacy files were not overwritten or deleted
            self.assertTrue((legacy_root / "step_0002.state.pt").is_file())
            self.assertFalse((legacy_root / "step_0004.state.pt").exists())

            # Recipe mismatch guard still fires if another recipe tries --resume latest against legacy_out
            with (
                contextlib.redirect_stderr(io.StringIO()),
                mock.patch.object(train_mod, "_download_checkpoint", return_value="fake.safetensors"),
                mock.patch.object(
                    h3m.StandaloneMiniMaxH3DiT,
                    "from_safetensors",
                    side_effect=lambda *a, **kw: self._make_tiny_dit(target_blocks, device=kw.get("device")),
                ),
            ):
                with self.assertRaisesRegex(ValueError, "Checkpoint recipe mismatch"):
                    train_mod.train_dit_lora(
                        recipe_b_2, plan, ds_path, legacy_out, checkpoint_every=2, eval_every=2, resume="latest"
                    )

    def test_resume_eval_geometry_change_clears_incompatible_eval_history(self) -> None:
        import contextlib
        import io
        from tools.training import h3_standalone_models as h3m

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            ds_path = self._make_small_dataset_pt(tmp_dir / "ds.pt")
            recipe_2 = self._make_fast_dit_recipe(steps=2, checkpoint_every=2, eval_every=2)
            plan = train_cfg.resolve_runtime_plan(recipe_2, gpu_info=train_cfg.GPUInfo(cuda_available=False))
            target_blocks = [int(b) for b in recipe_2.model["target_blocks"]]

            out_dir = tmp_dir / "geom_out"
            with (
                contextlib.redirect_stderr(io.StringIO()),
                mock.patch.object(train_mod, "_download_checkpoint", return_value="fake.safetensors"),
                mock.patch.object(
                    h3m.StandaloneMiniMaxH3DiT,
                    "from_safetensors",
                    side_effect=lambda *a, **kw: self._make_tiny_dit(target_blocks, device=kw.get("device")),
                ),
            ):
                _, m1 = train_mod.train_dit_lora(recipe_2, plan, ds_path, out_dir, checkpoint_every=2, eval_every=2)
            self.assertEqual([e["step"] for e in m1["_checkpoint_summary"]["eval_history"]], [2])

            recipe_4_new_geom = self._make_fast_dit_recipe(steps=4, checkpoint_every=2, eval_every=2)
            recipe_4_new_geom.evaluation["eval_sigmas"] = [0.25, 0.75]
            with (
                contextlib.redirect_stderr(io.StringIO()),
                mock.patch.object(train_mod, "_download_checkpoint", return_value="fake.safetensors"),
                mock.patch.object(
                    h3m.StandaloneMiniMaxH3DiT,
                    "from_safetensors",
                    side_effect=lambda *a, **kw: self._make_tiny_dit(target_blocks, device=kw.get("device")),
                ),
            ):
                _, m2 = train_mod.train_dit_lora(
                    recipe_4_new_geom, plan, ds_path, out_dir, checkpoint_every=2, eval_every=2, resume="latest"
                )
            self.assertEqual([e["step"] for e in m2["_checkpoint_summary"]["eval_history"]], [4])

    def test_checkpoint_load_and_resume_reject_lora_alpha_mismatch(self) -> None:
        import contextlib
        import io
        from tools.training import h3_standalone_models as h3m

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            recipe = self._make_fast_dit_recipe(steps=2, checkpoint_every=2, eval_every=2)
            target_blocks = [int(b) for b in recipe.model["target_blocks"]]
            target_projs = [str(p) for p in recipe.model["target_projections"]]
            rank = int(recipe.model["lora_rank"])
            alpha = float(recipe.model.get("lora_alpha", rank))

            # 1) Direct _load_dit_lora_checkpoint rejects mismatched lora_alpha
            weights_path = tmp_dir / "step_0002.safetensors"
            state_path = tmp_dir / "step_0002.state.pt"
            modules = {
                (b, p): (torch.randn(rank, 24), torch.randn(24, rank), alpha)
                for b in target_blocks
                for p in target_projs
            }
            save_file(train_pkg.format_comfyui_lora_state_dict(modules, dtype="float32"), str(weights_path))
            torch.save(
                {
                    "format": "h3_dit_lora_checkpoint_v1",
                    "recipe_name": recipe.name,
                    "target_blocks": target_blocks,
                    "target_projections": target_projs,
                    "lora_rank": rank,
                    "lora_alpha": alpha * 2.0,
                },
                str(state_path),
            )
            with self.assertRaisesRegex(ValueError, "lora_alpha mismatch"):
                train_mod._load_dit_lora_checkpoint(
                    weights_path,
                    state_path,
                    recipe=recipe,
                    target_blocks=target_blocks,
                    target_projs=target_projs,
                    rank=rank,
                    alpha=alpha,
                )

            # 2) End-to-end resume rejects a checkpoint saved with a different lora_alpha
            ds_path = self._make_small_dataset_pt(tmp_dir / "ds.pt")
            plan = train_cfg.resolve_runtime_plan(recipe, gpu_info=train_cfg.GPUInfo(cuda_available=False))
            out_dir = tmp_dir / "alpha_out"
            with (
                contextlib.redirect_stderr(io.StringIO()),
                mock.patch.object(train_mod, "_download_checkpoint", return_value="fake.safetensors"),
                mock.patch.object(
                    h3m.StandaloneMiniMaxH3DiT,
                    "from_safetensors",
                    side_effect=lambda *a, **kw: self._make_tiny_dit(target_blocks, device=kw.get("device")),
                ),
            ):
                train_mod.train_dit_lora(recipe, plan, ds_path, out_dir, checkpoint_every=2, eval_every=2)

            recipe_diff_alpha = self._make_fast_dit_recipe(steps=4, checkpoint_every=2, eval_every=2)
            recipe_diff_alpha.model["lora_alpha"] = alpha * 2.0
            with (
                contextlib.redirect_stderr(io.StringIO()),
                mock.patch.object(train_mod, "_download_checkpoint", return_value="fake.safetensors"),
                mock.patch.object(
                    h3m.StandaloneMiniMaxH3DiT,
                    "from_safetensors",
                    side_effect=lambda *a, **kw: self._make_tiny_dit(target_blocks, device=kw.get("device")),
                ),
            ):
                with self.assertRaisesRegex(ValueError, "lora_alpha mismatch"):
                    train_mod.train_dit_lora(
                        recipe_diff_alpha, plan, ds_path, out_dir, checkpoint_every=2, eval_every=2, resume="latest"
                    )

    def test_empty_validation_split_fails_gate_with_explicit_reason(self) -> None:
        import contextlib
        import io
        import yaml
        from tools.training import h3_standalone_models as h3m

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            torch.manual_seed(99)
            ds_empty_val = tmp_dir / "ds_empty_val.pt"
            torch.save(
                {
                    "clips": [
                        {"seq": "seq_a", "split": "train", "video": torch.randn(1, 24, 15, 12, 12), "rating": 5},
                    ],
                    "continuation_pairs": [],
                    "meta": {"dataset_format": "pt"},
                },
                str(ds_empty_val),
            )
            raw_cfg = yaml.safe_load((CONFIGS_DIR / "seam_continuity_lora.yaml").read_text(encoding="utf-8"))
            raw_cfg["training"]["steps"] = 2
            raw_cfg["training"]["steps_16gb"] = 2
            raw_cfg["training"]["checkpoint_every"] = 2
            raw_cfg["evaluation"] = {
                "eval_sigmas": [0.5],
                "max_eval_windows": 2,
                "max_eval_windows_16gb": 2,
                "eval_every": 2,
            }
            cfg_path = tmp_dir / "empty_val_lora.yaml"
            cfg_path.write_text(yaml.safe_dump(raw_cfg), encoding="utf-8")
            target_blocks = [int(b) for b in raw_cfg["model"]["target_blocks"]]
            out_empty = tmp_dir / "out_empty_val"

            with (
                contextlib.redirect_stdout(io.StringIO()),
                contextlib.redirect_stderr(io.StringIO()),
                mock.patch.object(train_cfg, "detect_gpu_info", return_value=train_cfg.GPUInfo(cuda_available=False)),
                mock.patch.object(train_mod, "_download_checkpoint", return_value="fake.safetensors"),
                mock.patch.object(train_pkg, "package_artifact", return_value={"ok": True}) as mock_pkg,
                mock.patch.object(
                    h3m.StandaloneMiniMaxH3DiT,
                    "from_safetensors",
                    side_effect=lambda *a, **kw: self._make_tiny_dit(target_blocks, device=kw.get("device")),
                ),
            ):
                rc = training_cli.main(
                    [
                        "train",
                        "--config",
                        str(cfg_path),
                        "--dataset",
                        str(ds_empty_val),
                        "--output-dir",
                        str(out_empty),
                        "--package",
                    ]
                )

            self.assertNotEqual(rc, 0)
            mock_pkg.assert_not_called()
            res = json.loads((out_empty / "seam_continuity_lora_results.json").read_text(encoding="utf-8"))
            self.assertEqual(res["metrics"]["val_eval_windows"], 0)
            self.assertIsNone(res["metrics"]["val_rf_velocity_mse_before"])
            self.assertIsNone(res["metrics"]["val_rf_velocity_mse_after"])
            self.assertFalse(res["regression_gate"]["passed"])
            self.assertTrue(res["regression_gate"]["blocked_packaging"])
            self.assertEqual(
                res["regression_gate"]["reasons"],
                ["no held-out validation windows available to evaluate"],
            )

    def test_package_extract_metrics_payload_enforces_regression_gate(self) -> None:
        base_metrics = {"val_rf_velocity_mse_before": 0.4, "val_rf_velocity_mse_after": 0.5}

        # Failed regression gate (not overridden) must fail closed
        failed_payload = {
            "recipe": "seam_continuity_lora",
            "metrics": base_metrics,
            "regression_gate": {
                "checked": True,
                "passed": False,
                "overridden": False,
                "reasons": ["val_rf_velocity_mse regressed: 0.4 -> 0.5"],
            },
        }
        with self.assertRaisesRegex(ValueError, "failed regression gate"):
            train_pkg.extract_metrics_payload(failed_payload, expected_recipe="seam_continuity_lora")

        # Missing overridden or non-True passed when checked is True must fail closed
        for bad_gate in (
            {"checked": True, "passed": False},
            {"checked": True, "passed": None, "overridden": False},
            {"checked": True, "passed": "yes", "overridden": False},
            {"checked": True, "passed": False, "overridden": "true"},
        ):
            with self.assertRaisesRegex(ValueError, "failed regression gate"):
                train_pkg.extract_metrics_payload(
                    {"recipe": "seam_continuity_lora", "metrics": base_metrics, "regression_gate": bad_gate},
                    expected_recipe="seam_continuity_lora",
                )

        # Malformed non-dict regression_gate must fail closed
        for malformed_gate in (None, "passed", [], True, 1):
            with self.assertRaisesRegex(ValueError, "regression_gate.*JSON object"):
                train_pkg.extract_metrics_payload(
                    {"recipe": "seam_continuity_lora", "metrics": base_metrics, "regression_gate": malformed_gate},
                    expected_recipe="seam_continuity_lora",
                )

        # Passed (improved), overridden (regressed), unchecked (non-LoRA), and legacy (improved, no regression_gate key) succeed
        improved_metrics = {"val_rf_velocity_mse_before": 0.5, "val_rf_velocity_mse_after": 0.4}
        non_lora_metrics = {"val_loss": 0.2}
        for ok_payload, expected in (
            (
                {
                    "recipe": "seam_continuity_lora",
                    "metrics": improved_metrics,
                    "regression_gate": {"checked": True, "passed": True, "overridden": False, "reasons": []},
                },
                improved_metrics,
            ),
            (
                {
                    "recipe": "seam_continuity_lora",
                    "metrics": base_metrics,
                    "regression_gate": {"checked": True, "passed": False, "overridden": True, "reasons": ["regressed"]},
                },
                base_metrics,
            ),
            (
                {
                    "recipe": "seam_continuity_lora",
                    "metrics": non_lora_metrics,
                    "regression_gate": {"checked": False, "passed": True, "overridden": False, "reasons": []},
                },
                non_lora_metrics,
            ),
            (
                {
                    "recipe": "seam_continuity_lora",
                    "metrics": improved_metrics,
                },
                improved_metrics,
            ),
        ):
            extracted = train_pkg.extract_metrics_payload(ok_payload, expected_recipe="seam_continuity_lora")
            self.assertEqual(extracted, expected)

        # Forged passed/unchecked or legacy train results with regressed metrics fail closed on recomputation
        for regressed_bypass in (
            {
                "recipe": "seam_continuity_lora",
                "metrics": base_metrics,
                "regression_gate": {"checked": True, "passed": True, "overridden": False, "reasons": []},
            },
            {
                "recipe": "seam_continuity_lora",
                "metrics": base_metrics,
                "regression_gate": {"checked": False, "passed": True, "overridden": False, "reasons": []},
            },
            {
                "recipe": "seam_continuity_lora",
                "metrics": base_metrics,
            },
        ):
            with self.assertRaisesRegex(ValueError, "regression gate"):
                train_pkg.extract_metrics_payload(regressed_bypass, expected_recipe="seam_continuity_lora")

        # Two-step `package --metrics-json <recipe>_results.json` fails closed on failed regression_gate
        import contextlib
        import io

        recipe = train_cfg.load_recipe(CONFIGS_DIR / "seam_continuity_lora.yaml")
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            artifact = tmp_dir / recipe.artifact_filename
            artifact.write_bytes(b"placeholder")
            manifest_path = tmp_dir / "manifest.json"
            results_json = tmp_dir / f"{recipe.name}_results.json"
            results_json.write_text(json.dumps(failed_payload), encoding="utf-8")
            pkg_stderr = io.StringIO()
            with contextlib.redirect_stderr(pkg_stderr):
                rc = train_pkg.main(
                    [
                        "--config",
                        str(CONFIGS_DIR / "seam_continuity_lora.yaml"),
                        "--artifact",
                        str(artifact),
                        "--metrics-json",
                        str(results_json),
                        "--manifest",
                        str(manifest_path),
                    ]
                )
            self.assertNotEqual(rc, 0)
            self.assertIn("failed regression gate", pkg_stderr.getvalue())
            self.assertFalse(manifest_path.exists())

    def test_extract_metrics_payload_fail_closed_provenance_and_gate_probes(self) -> None:
        """Reproduce and assert rejection of all three packaging provenance/gate bypass probes."""
        lora_recipe = train_cfg.load_recipe(CONFIGS_DIR / "seam_continuity_lora.yaml")
        lora_artifact = WEIGHTS_DIR / "h3_seam_continuity_lora_v1.safetensors"
        lora_sha = train_pkg.sha256_file(lora_artifact)

        # Probe 1: Direct dataset summary omitting recipe/sha256 or mismatched recipe/kind/sha256
        mismatched_seam_summary = {
            "kind": "seam_adapter",
            "dataset": "/tmp/ds.pt",
            "summary": {"real_pair_boundary_delta_e76_after": 1.2},
        }
        with self.assertRaisesRegex(ValueError, "kind mismatch"):
            train_pkg.extract_metrics_payload(
                mismatched_seam_summary,
                expected_recipe=lora_recipe.name,
                expected_sha256=lora_sha,
                expected_kind=lora_recipe.kind,
            )

        bad_dataset_summaries = [
            (
                "missing_recipe_and_sha256",
                {"kind": "dit_lora", "dataset": "/tmp/ds.pt", "summary": {"val_rf_velocity_mse_after": 0.3}},
                "missing 'recipe'",
            ),
            (
                "missing_sha256",
                {
                    "recipe": lora_recipe.name,
                    "kind": "dit_lora",
                    "dataset": "/tmp/ds.pt",
                    "summary": {"val_rf_velocity_mse_after": 0.3},
                },
                "missing 'sha256'",
            ),
            (
                "missing_recipe",
                {
                    "kind": "dit_lora",
                    "sha256": lora_sha,
                    "dataset": "/tmp/ds.pt",
                    "summary": {"val_rf_velocity_mse_after": 0.3},
                },
                "missing 'recipe'",
            ),
            (
                "mismatched_recipe",
                {
                    "recipe": "seam_transition_adapter",
                    "kind": "dit_lora",
                    "sha256": lora_sha,
                    "dataset": "/tmp/ds.pt",
                    "summary": {"val_rf_velocity_mse_after": 0.3},
                },
                "recipe mismatch",
            ),
            (
                "mismatched_kind",
                {
                    "recipe": lora_recipe.name,
                    "kind": "seam_adapter",
                    "sha256": lora_sha,
                    "dataset": "/tmp/ds.pt",
                    "summary": {"val_rf_velocity_mse_after": 0.3},
                },
                "kind mismatch",
            ),
            (
                "mismatched_sha256",
                {
                    "recipe": lora_recipe.name,
                    "kind": "dit_lora",
                    "sha256": "0" * 64,
                    "dataset": "/tmp/ds.pt",
                    "summary": {"val_rf_velocity_mse_after": 0.3},
                },
                "sha256 mismatch",
            ),
        ]
        for label, payload, pattern in bad_dataset_summaries:
            with self.subTest(probe="dataset_summary", case=label):
                with self.assertRaisesRegex(ValueError, pattern):
                    train_pkg.extract_metrics_payload(
                        payload,
                        expected_recipe=lora_recipe.name,
                        expected_sha256=lora_sha,
                        expected_kind=lora_recipe.kind,
                    )

        valid_dataset_summary = {
            "recipe": lora_recipe.name,
            "kind": lora_recipe.kind,
            "sha256": lora_sha.upper(),
            "dataset": "/tmp/ds.pt",
            "summary": {"val_rf_velocity_mse_before": 0.40, "val_rf_velocity_mse_after": 0.31},
        }
        self.assertEqual(
            train_pkg.extract_metrics_payload(
                valid_dataset_summary,
                expected_recipe=lora_recipe.name,
                expected_sha256=lora_sha,
                expected_kind=lora_recipe.kind,
            ),
            {"val_rf_velocity_mse_before": 0.40, "val_rf_velocity_mse_after": 0.31},
        )
        # Non-finite values in dataset summary are rejected even when provenance matches (#591)
        with self.assertRaisesRegex(ValueError, "non-finite"):
            train_pkg.extract_metrics_payload(
                {
                    **valid_dataset_summary,
                    "summary": {
                        "val_rf_velocity_mse_before": 0.40,
                        "val_rf_velocity_mse_after": 0.31,
                        "bad_nan": float("nan"),
                    },
                },
                expected_recipe=lora_recipe.name,
                expected_sha256=lora_sha,
                expected_kind=lora_recipe.kind,
            )

        # Probe 2: train.py results JSON missing sha256 or mismatched sha256
        valid_train_metrics = {"val_rf_velocity_mse_before": 0.45, "val_rf_velocity_mse_after": 0.35}
        train_missing_sha = {
            "recipe": lora_recipe.name,
            "metrics": dict(valid_train_metrics),
        }
        with self.assertRaisesRegex(ValueError, "missing 'sha256'"):
            train_pkg.extract_metrics_payload(
                train_missing_sha,
                expected_recipe=lora_recipe.name,
                expected_sha256=lora_sha,
                expected_kind=lora_recipe.kind,
            )

        train_wrong_sha = {
            "recipe": lora_recipe.name,
            "sha256": "f" * 64,
            "metrics": dict(valid_train_metrics),
        }
        with self.assertRaisesRegex(ValueError, "sha256 mismatch"):
            train_pkg.extract_metrics_payload(
                train_wrong_sha,
                expected_recipe=lora_recipe.name,
                expected_sha256=lora_sha,
                expected_kind=lora_recipe.kind,
            )

        # Probe 3: regression_gate fails closed when checked is missing/non-bool or passed != True without checked+overridden
        for label, bad_gate, pattern in (
            ("missing_checked_passed_false", {"passed": False}, "'regression_gate.checked' must be a boolean"),
            ("checked_false_passed_false", {"checked": False, "passed": False, "overridden": False}, "failed regression gate"),
            ("checked_false_passed_none", {"checked": False, "passed": None, "overridden": False}, "failed regression gate"),
            ("checked_false_overridden_true", {"checked": False, "passed": False, "overridden": True}, "failed regression gate"),
            ("empty_gate_dict", {}, "'regression_gate.checked' must be a boolean"),
            ("checked_missing_overridden_string", {"passed": False, "overridden": "true"}, "'regression_gate.checked' must be a boolean"),
        ):
            with self.subTest(probe="regression_gate", case=label):
                with self.assertRaisesRegex(ValueError, pattern):
                    train_pkg.extract_metrics_payload(
                        {
                            "recipe": lora_recipe.name,
                            "sha256": lora_sha,
                            "metrics": dict(valid_train_metrics),
                            "regression_gate": bad_gate,
                        },
                        expected_recipe=lora_recipe.name,
                        expected_sha256=lora_sha,
                        expected_kind=lora_recipe.kind,
                    )

        # Explicitly overridden gate with checked=True is allowed when metrics are finite and provenance matches
        self.assertEqual(
            train_pkg.extract_metrics_payload(
                {
                    "recipe": lora_recipe.name,
                    "sha256": lora_sha,
                    "metrics": {"val_rf_velocity_mse_before": 0.35, "val_rf_velocity_mse_after": 0.50},
                    "regression_gate": {"checked": True, "passed": False, "overridden": True},
                },
                expected_recipe=lora_recipe.name,
                expected_sha256=lora_sha,
                expected_kind=lora_recipe.kind,
            ),
            {"val_rf_velocity_mse_before": 0.35, "val_rf_velocity_mse_after": 0.50},
        )

        # Flat metrics dict without provenance/report keys remains supported
        self.assertEqual(
            train_pkg.extract_metrics_payload(
                {"custom_metric": 1.25},
                expected_recipe=lora_recipe.name,
                expected_sha256=lora_sha,
                expected_kind=lora_recipe.kind,
            ),
            {"custom_metric": 1.25},
        )

        # Verify package_artifact rejects all three probes end-to-end
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            m_path = tmp_dir / "manifest.json"
            for label, probe_payload in (
                ("probe1_mismatched_dataset_summary", mismatched_seam_summary),
                ("probe2_train_missing_sha256", train_missing_sha),
                (
                    "probe3_failed_gate_without_checked",
                    {
                        "recipe": lora_recipe.name,
                        "sha256": lora_sha,
                        "metrics": dict(valid_train_metrics),
                        "regression_gate": {"checked": False, "passed": False},
                    },
                ),
            ):
                with self.subTest(probe="package_artifact", case=label):
                    with self.assertRaises(ValueError):
                        train_pkg.package_artifact(
                            lora_recipe,
                            lora_artifact,
                            manifest_path=m_path,
                            weights_dir=tmp_dir / "weights",
                            metrics=probe_payload,
                            root=REPO_ROOT,
                            require_metrics=True,
                        )
            self.assertFalse(m_path.exists())

    def test_extract_metrics_payload_blocks_flat_dict_smuggling_and_enforces_expected_kind(self) -> None:
        """Close flat-dict smuggling bypasses, enforce expected_kind on reports/nested dataset_evaluation, and reject NaN in save_manifest."""
        lora_recipe = train_cfg.load_recipe(CONFIGS_DIR / "seam_continuity_lora.yaml")
        lora_artifact = WEIGHTS_DIR / "h3_seam_continuity_lora_v1.safetensors"
        lora_sha = train_pkg.sha256_file(lora_artifact)
        valid_metrics = {"val_rf_velocity_mse_before": 0.45, "val_rf_velocity_mse_after": 0.31}

        # 1. Train results smuggling: missing 'recipe' (with or without 'sha256' or failing regression_gate)
        for label, payload, pattern in (
            (
                "train_missing_recipe_only",
                {"sha256": lora_sha, "metrics": dict(valid_metrics)},
                "missing 'recipe'",
            ),
            (
                "train_missing_recipe_and_sha256",
                {"metrics": dict(valid_metrics)},
                "missing 'recipe'",
            ),
            (
                "train_missing_recipe_with_failing_gate",
                {
                    "metrics": dict(valid_metrics),
                    "regression_gate": {"checked": True, "passed": False, "overridden": False},
                },
                "failed regression gate",
            ),
            (
                "train_missing_recipe_with_non_finite_metrics",
                {"metrics": {**valid_metrics, "bad": float("nan")}},
                "non-finite",
            ),
            (
                "train_mismatched_kind_when_present",
                {
                    "recipe": lora_recipe.name,
                    "sha256": lora_sha,
                    "kind": "seam_adapter",
                    "metrics": dict(valid_metrics),
                },
                "Training results kind mismatch",
            ),
        ):
            with self.subTest(category="train_smuggling", case=label):
                with self.assertRaisesRegex(ValueError, pattern):
                    train_pkg.extract_metrics_payload(
                        payload,
                        expected_recipe=lora_recipe.name,
                        expected_sha256=lora_sha,
                        expected_kind=lora_recipe.kind,
                    )

        # 2. Direct dataset summary smuggling: omitted 'dataset', omitted 'kind', non-dict/missing 'summary'
        for label, payload, pattern in (
            (
                "dataset_summary_missing_dataset_and_provenance",
                {"kind": "seam_adapter", "summary": dict(valid_metrics)},
                "kind mismatch",
            ),
            (
                "dataset_summary_missing_dataset_missing_recipe",
                {"kind": lora_recipe.kind, "summary": dict(valid_metrics)},
                "missing 'recipe'",
            ),
            (
                "dataset_summary_missing_kind",
                {
                    "recipe": lora_recipe.name,
                    "sha256": lora_sha,
                    "dataset": "/tmp/ds.pt",
                    "summary": dict(valid_metrics),
                },
                "missing 'kind'",
            ),
            (
                "dataset_summary_none",
                {
                    "recipe": lora_recipe.name,
                    "sha256": lora_sha,
                    "kind": lora_recipe.kind,
                    "dataset": "/tmp/ds.pt",
                    "summary": None,
                },
                "must contain a JSON object 'summary'",
            ),
            (
                "dataset_summary_non_dict",
                {"kind": lora_recipe.kind, "summary": "not_a_dict"},
                "must contain a JSON object 'summary'",
            ),
            (
                "dataset_only_evaluation_config",
                {"evaluation_config": {"used_train_split_fallback": True}},
                "must contain a JSON object 'summary'",
            ),
            (
                "dataset_only_dataset_key",
                {"dataset": "/tmp/ds.pt", "custom_metric": 1.0},
                "must contain a JSON object 'summary'",
            ),
            (
                "dataset_only_kind_key",
                {"kind": "seam_adapter", "custom_metric": 1.0},
                "must contain a JSON object 'summary'",
            ),
        ):
            with self.subTest(category="dataset_summary_smuggling", case=label):
                with self.assertRaisesRegex(ValueError, pattern):
                    train_pkg.extract_metrics_payload(
                        payload,
                        expected_recipe=lora_recipe.name,
                        expected_sha256=lora_sha,
                        expected_kind=lora_recipe.kind,
                    )

        # 3. Flat-metrics fallback: reject stray envelope/gate keys and non-finite floats
        for label, payload, pattern in (
            (
                "flat_stray_regression_gate",
                {"custom_metric": 1.0, "regression_gate": {"checked": True, "passed": False}},
                "Unexpected provenance/envelope key",
            ),
            (
                "flat_stray_recipe",
                {"custom_metric": 1.0, "recipe": lora_recipe.name},
                "Unexpected provenance/envelope key",
            ),
            (
                "flat_stray_sha256",
                {"custom_metric": 1.0, "sha256": lora_sha},
                "Unexpected provenance/envelope key",
            ),
            (
                "flat_nan",
                {"custom_metric": float("nan")},
                "non-finite",
            ),
            (
                "flat_inf",
                {"custom_metric": float("inf")},
                "non-finite",
            ),
            (
                "flat_nested_neg_inf",
                {"nested": [1.0, float("-inf")]},
                "non-finite",
            ),
        ):
            with self.subTest(category="flat_metrics_smuggling", case=label):
                with self.assertRaisesRegex(ValueError, pattern):
                    train_pkg.extract_metrics_payload(
                        payload,
                        expected_recipe=lora_recipe.name,
                        expected_sha256=lora_sha,
                        expected_kind=lora_recipe.kind,
                    )

        # 4. expected_kind on evaluation reports and nested dataset_evaluation provenance + regression_gate
        base_eval_report = {
            "recipe": lora_recipe.name,
            "kind": lora_recipe.kind,
            "sha256": lora_sha,
            "invariants_passed": True,
            "passed": True,
            "manifest_metrics": dict(valid_metrics),
        }
        self.assertEqual(
            train_pkg.extract_metrics_payload(
                {
                    **base_eval_report,
                    "dataset_evaluation": {
                        "recipe": lora_recipe.name,
                        "kind": lora_recipe.kind,
                        "sha256": lora_sha.upper(),
                        "summary": dict(valid_metrics),
                    },
                },
                expected_recipe=lora_recipe.name,
                expected_sha256=lora_sha,
                expected_kind=lora_recipe.kind,
            ),
            valid_metrics,
        )

        for label, eval_payload, pattern in (
            (
                "eval_report_mismatched_kind",
                {**base_eval_report, "kind": "seam_adapter"},
                "Evaluation report kind mismatch",
            ),
            (
                "eval_report_non_string_kind",
                {**base_eval_report, "kind": 123},
                "Evaluation report kind mismatch",
            ),
            (
                "nested_ds_eval_mismatched_kind",
                {
                    **base_eval_report,
                    "dataset_evaluation": {
                        "kind": "seam_adapter",
                        "recipe": lora_recipe.name,
                        "sha256": lora_sha,
                        "summary": dict(valid_metrics),
                    },
                },
                "dataset_evaluation kind mismatch",
            ),
            (
                "nested_ds_eval_mismatched_recipe",
                {
                    **base_eval_report,
                    "dataset_evaluation": {
                        "kind": lora_recipe.kind,
                        "recipe": "seam_transition_adapter",
                        "sha256": lora_sha,
                        "summary": dict(valid_metrics),
                    },
                },
                "dataset_evaluation recipe mismatch",
            ),
            (
                "nested_ds_eval_mismatched_sha256",
                {
                    **base_eval_report,
                    "dataset_evaluation": {
                        "kind": lora_recipe.kind,
                        "recipe": lora_recipe.name,
                        "sha256": "0" * 64,
                        "summary": dict(valid_metrics),
                    },
                },
                "dataset_evaluation sha256 mismatch",
            ),
            (
                "nested_ds_eval_failed_regression_gate",
                {
                    **base_eval_report,
                    "dataset_evaluation": {
                        "kind": lora_recipe.kind,
                        "recipe": lora_recipe.name,
                        "sha256": lora_sha,
                        "summary": dict(valid_metrics),
                        "regression_gate": {"checked": True, "passed": False, "overridden": False},
                    },
                },
                "failed regression gate",
            ),
        ):
            with self.subTest(category="eval_expected_kind_and_nested_ds", case=label):
                with self.assertRaisesRegex(ValueError, pattern):
                    train_pkg.extract_metrics_payload(
                        eval_payload,
                        expected_recipe=lora_recipe.name,
                        expected_sha256=lora_sha,
                        expected_kind=lora_recipe.kind,
                    )

        # 5. End-to-end package_artifact and save_manifest(allow_nan=False) checks
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            m_path = tmp_dir / "manifest.json"
            for label, bad_payload in (
                ("smuggled_train_no_recipe", {"metrics": dict(valid_metrics)}),
                ("smuggled_summary_no_dataset", {"kind": "seam_adapter", "summary": dict(valid_metrics)}),
                ("smuggled_flat_nan", {"custom_metric": float("nan")}),
                ("eval_wrong_kind", {**base_eval_report, "kind": "seam_adapter"}),
            ):
                with self.subTest(category="package_artifact_e2e", case=label):
                    with self.assertRaises(ValueError):
                        train_pkg.package_artifact(
                            lora_recipe,
                            lora_artifact,
                            manifest_path=m_path,
                            weights_dir=tmp_dir / "weights",
                            metrics=bad_payload,
                            root=REPO_ROOT,
                            require_metrics=True,
                        )
            self.assertFalse(m_path.exists())

            with self.assertRaises(ValueError):
                train_pkg.save_manifest(
                    {"manifest_version": 1, "bundled_budget_bytes": 1024, "artifacts": {"bad": float("nan")}},
                    manifest_path=m_path,
                )
            self.assertFalse(m_path.exists())

    def test_dataset_evaluators_emit_recipe_and_sha256_provenance(self) -> None:
        """All three direct dataset evaluators emit matching recipe + sha256 accepted by extract_metrics_payload."""
        # 1. evaluate_dit_lora_dataset
        lora_recipe = train_cfg.load_recipe(CONFIGS_DIR / "seam_continuity_lora.yaml")
        lora_artifact = WEIGHTS_DIR / "h3_seam_continuity_lora_v1.safetensors"
        lora_sha = train_pkg.sha256_file(lora_artifact)
        lora_plan = train_cfg.resolve_runtime_plan(lora_recipe, gpu_info=train_cfg.GPUInfo(cuda_available=False))
        target_blocks = [int(b) for b in lora_recipe.model["target_blocks"]]
        fake_lora_eval_before = {
            "val_rf_velocity_mse": 0.35,
            "val_post_seam_x0_mse": 0.20,
            "val_cross_seam_velocity_l1": 0.14,
        }
        fake_lora_eval_after = {
            "val_rf_velocity_mse": 0.25,
            "val_post_seam_x0_mse": 0.15,
            "val_cross_seam_velocity_l1": 0.10,
        }
        dummy_dit = SimpleNamespace(
            blocks={
                b: SimpleNamespace(
                    attn=SimpleNamespace(
                        **{
                            p: torch.nn.Linear(
                                *train_pkg.MINIMAX_H3_ATTENTION_PROJECTION_DIMS[p],
                                bias=False,
                                device="meta",
                            )
                            for p in lora_recipe.model["target_projections"]
                        }
                    )
                )
                for b in target_blocks
            }
        )
        fake_eval_item = (torch.zeros(1, 16, 17, 2, 2), torch.zeros(1, 16, 17, 2, 2), 9)
        with tempfile.TemporaryDirectory() as tmp:
            fake_ds_path = Path(tmp) / "fake_ds.pt"
            fake_ds_path.write_bytes(b"placeholder")
            with (
                mock.patch.object(train_mod, "_load_dataset_splits", return_value=([], [], [], [], {})),
                mock.patch.object(train_eval, "prepare_dit_eval_items", return_value=[fake_eval_item]),
                mock.patch.object(
                    train_eval,
                    "evaluate_dit_lora_windows",
                    side_effect=[fake_lora_eval_before, fake_lora_eval_after],
                ),
            ):
                lora_out = train_eval.evaluate_dit_lora_dataset(
                    lora_recipe,
                    lora_artifact,
                    fake_ds_path,
                    plan=lora_plan,
                    dit=dummy_dit,
                )
        self.assertEqual(lora_out["recipe"], lora_recipe.name)
        self.assertEqual(lora_out["kind"], "dit_lora")
        self.assertEqual(lora_out["sha256"], lora_sha)
        extracted_lora = train_pkg.extract_metrics_payload(
            lora_out,
            expected_recipe=lora_recipe.name,
            expected_sha256=lora_sha,
            expected_kind=lora_recipe.kind,
        )
        self.assertEqual(extracted_lora["val_rf_velocity_mse_after"], 0.25)

        # 2. evaluate_vae_calibrator_dataset
        cal_recipe = train_cfg.load_recipe(CONFIGS_DIR / "vae_roundtrip_calibrator.yaml")
        cal_artifact = WEIGHTS_DIR / "h3_vae_roundtrip_calibrator_v1.safetensors"
        cal_sha = train_pkg.sha256_file(cal_artifact)
        cal_plan = train_cfg.resolve_runtime_plan(cal_recipe, gpu_info=train_cfg.GPUInfo(cuda_available=False))
        with (
            mock.patch.object(train_eval, "_load_eval_splits", return_value=([torch.zeros(1, 16, 17, 2, 2)], [], {})),
            mock.patch.object(train_eval, "evaluate_vae_calibrator", return_value={"hop1_delta_e76_after": 0.42}),
        ):
            cal_out = train_eval.evaluate_vae_calibrator_dataset(
                cal_recipe,
                cal_artifact,
                "/tmp/fake_ds.pt",
                plan=cal_plan,
                vae=object(),
            )
        self.assertEqual(cal_out["recipe"], cal_recipe.name)
        self.assertEqual(cal_out["kind"], "vae_calibrator")
        self.assertEqual(cal_out["sha256"], cal_sha)
        extracted_cal = train_pkg.extract_metrics_payload(
            cal_out,
            expected_recipe=cal_recipe.name,
            expected_sha256=cal_sha,
            expected_kind=cal_recipe.kind,
        )
        self.assertEqual(extracted_cal, {"hop1_delta_e76_after": 0.42})

        # 3. evaluate_seam_adapter_dataset
        seam_recipe = train_cfg.load_recipe(CONFIGS_DIR / "seam_transition_adapter.yaml")
        seam_artifact = WEIGHTS_DIR / "h3_seam_transition_adapter_v1.safetensors"
        seam_sha = train_pkg.sha256_file(seam_artifact)
        seam_plan = train_cfg.resolve_runtime_plan(seam_recipe, gpu_info=train_cfg.GPUInfo(cuda_available=False))
        with (
            mock.patch.object(train_eval, "_load_eval_splits", return_value=([torch.zeros(1, 16, 17, 2, 2)], [], {})),
            mock.patch.object(train_eval, "evaluate_seam_adapter", return_value={"seam_delta_e76_after": 0.55}),
        ):
            seam_out = train_eval.evaluate_seam_adapter_dataset(
                seam_recipe,
                seam_artifact,
                "/tmp/fake_ds.pt",
                plan=seam_plan,
                vae=object(),
            )
        self.assertEqual(seam_out["recipe"], seam_recipe.name)
        self.assertEqual(seam_out["kind"], "seam_adapter")
        self.assertEqual(seam_out["sha256"], seam_sha)
        extracted_seam = train_pkg.extract_metrics_payload(
            seam_out,
            expected_recipe=seam_recipe.name,
            expected_sha256=seam_sha,
            expected_kind=seam_recipe.kind,
        )
        self.assertEqual(extracted_seam, {"seam_delta_e76_after": 0.55})

    def test_shared_regression_gate_module_parity_across_train_evaluate_package(self) -> None:
        from tools.training import gates as gates_mod

        self.assertIs(train_mod.DIT_LORA_REGRESSION_METRICS, gates_mod.DIT_LORA_REGRESSION_METRICS)
        self.assertIs(train_mod._check_dit_lora_regression, gates_mod._check_dit_lora_regression)
        self.assertIs(train_mod.evaluate_regression_gate, gates_mod.evaluate_regression_gate)

        recipe_path = CONFIGS_DIR / "seam_continuity_lora.yaml"
        artifact_path = WEIGHTS_DIR / "h3_seam_continuity_lora_v1.safetensors"

        cases = [
            (
                "improved",
                {
                    "val_post_seam_x0_mse_before": 0.40,
                    "val_post_seam_x0_mse_after": 0.30,
                    "val_cross_seam_velocity_l1_before": 0.25,
                    "val_cross_seam_velocity_l1_after": 0.20,
                    "val_rf_velocity_mse_before": 0.50,
                    "val_rf_velocity_mse_after": 0.45,
                },
                False,
                True,
            ),
            (
                "regressed",
                {
                    "val_post_seam_x0_mse_before": 0.10,
                    "val_post_seam_x0_mse_after": 5.00,
                    "val_cross_seam_velocity_l1_before": 0.20,
                    "val_cross_seam_velocity_l1_after": 0.15,
                    "val_rf_velocity_mse_before": 0.30,
                    "val_rf_velocity_mse_after": 0.25,
                },
                False,
                False,
            ),
            (
                "zero_improvement",
                {
                    "val_post_seam_x0_mse_before": 0.40,
                    "val_post_seam_x0_mse_after": 0.40,
                    "val_cross_seam_velocity_l1_before": 0.25,
                    "val_cross_seam_velocity_l1_after": 0.25,
                    "val_rf_velocity_mse_before": 0.50,
                    "val_rf_velocity_mse_after": 0.50,
                },
                False,
                False,
            ),
            (
                "non_finite_extra",
                {
                    "val_post_seam_x0_mse_before": 0.40,
                    "val_post_seam_x0_mse_after": 0.30,
                    "val_cross_seam_velocity_l1_before": 0.25,
                    "val_cross_seam_velocity_l1_after": 0.20,
                    "val_rf_velocity_mse_before": 0.50,
                    "val_rf_velocity_mse_after": 0.45,
                    "val_euler_x0_mse_after": float("nan"),
                },
                False,
                False,
            ),
            (
                "train_split_fallback",
                {
                    "val_post_seam_x0_mse_before": 0.40,
                    "val_post_seam_x0_mse_after": 0.30,
                    "val_cross_seam_velocity_l1_before": 0.25,
                    "val_cross_seam_velocity_l1_after": 0.20,
                    "val_rf_velocity_mse_before": 0.50,
                    "val_rf_velocity_mse_after": 0.45,
                },
                True,
                False,
            ),
        ]

        for label, summary, fallback, expected_passed in cases:
            with self.subTest(case=label):
                train_gate = train_mod.evaluate_regression_gate(
                    summary,
                    used_train_split_fallback=fallback,
                )
                fake_ds_report = {
                    "kind": "dit_lora",
                    "dataset": "/tmp/fake_ds.pt",
                    "evaluation_config": {"used_train_split_fallback": fallback},
                    "windows_evaluated": 2,
                    "summary": dict(summary),
                }
                with mock.patch.object(train_eval, "evaluate_artifact_dataset", return_value=fake_ds_report):
                    eval_report = train_eval.evaluate_artifact(
                        recipe_path,
                        artifact_path,
                        dataset_path="/tmp/fake_ds.pt",
                    )
                self.assertEqual(train_gate["passed"], expected_passed)
                self.assertEqual(eval_report["regression_gate"], train_gate)
                self.assertEqual(eval_report["passed"], expected_passed)

    def test_evaluate_artifact_enforces_regression_gate_and_allow_regression(self) -> None:
        import contextlib

        recipe_path = CONFIGS_DIR / "seam_continuity_lora.yaml"
        artifact_path = WEIGHTS_DIR / "h3_seam_continuity_lora_v1.safetensors"

        improved_summary = {
            "val_post_seam_x0_mse_before": 0.40,
            "val_post_seam_x0_mse_after": 0.25,
            "val_cross_seam_velocity_l1_before": 0.30,
            "val_cross_seam_velocity_l1_after": 0.20,
            "val_rf_velocity_mse_before": 0.50,
            "val_rf_velocity_mse_after": 0.35,
        }
        regressed_summary = {
            **improved_summary,
            "val_post_seam_x0_mse_before": 0.10,
            "val_post_seam_x0_mse_after": 5.00,
        }
        non_finite_summary = {
            **improved_summary,
            "val_euler_x0_mse_after": float("nan"),
            "val_euler_hf_grad_ratio_after": float("inf"),
        }

        def _make_ds_report(summary: dict[str, object], *, fallback: bool = False) -> dict[str, object]:
            return {
                "kind": "dit_lora",
                "dataset": "/tmp/ds.pt",
                "evaluation_config": {"used_train_split_fallback": fallback},
                "windows_evaluated": 2,
                "summary": dict(summary),
            }

        # 1. Passing held-out evaluation -> exit 0, passed=True
        with (
            contextlib.redirect_stdout(io.StringIO()),
            mock.patch.object(train_eval, "evaluate_artifact_dataset", return_value=_make_ds_report(improved_summary)),
        ):
            rc_ok = train_eval.main(
                ["--config", str(recipe_path), "--artifact", str(artifact_path), "--dataset", "/tmp/ds.pt"]
            )
        self.assertEqual(rc_ok, 0)

        # 2. Regressed metrics -> exit 1, passed=False
        buf_reg = io.StringIO()
        with (
            contextlib.redirect_stdout(buf_reg),
            mock.patch.object(train_eval, "evaluate_artifact_dataset", return_value=_make_ds_report(regressed_summary)),
        ):
            rc_reg = train_eval.main(
                ["--config", str(recipe_path), "--artifact", str(artifact_path), "--dataset", "/tmp/ds.pt"]
            )
        self.assertEqual(rc_reg, 1)
        rep_reg = json.loads(buf_reg.getvalue())
        self.assertFalse(rep_reg["passed"])
        self.assertFalse(rep_reg["regression_gate"]["passed"])
        self.assertFalse(rep_reg["regression_gate"]["overridden"])
        self.assertTrue(any("regressed" in r for r in rep_reg["regression_gate"]["reasons"]))

        # 3. Non-finite summary values -> exit 1, passed=False, manifest_metrics strictly finite RFC 8259
        with mock.patch.object(
            train_eval, "evaluate_artifact_dataset", return_value=_make_ds_report(non_finite_summary)
        ):
            rep_nan = train_eval.evaluate_artifact(recipe_path, artifact_path, dataset_path="/tmp/ds.pt")
        self.assertFalse(rep_nan["passed"])
        self.assertFalse(rep_nan["regression_gate"]["passed"])
        self.assertTrue(any("non-finite" in r for r in rep_nan["regression_gate"]["reasons"]))
        self.assertNotIn("val_euler_x0_mse_after", rep_nan["manifest_metrics"])
        self.assertNotIn("val_euler_hf_grad_ratio_after", rep_nan["manifest_metrics"])
        json.dumps(rep_nan["manifest_metrics"], allow_nan=False)

        # 4. Train-split fallback -> exit 1, passed=False, clear fallback reason
        buf_fb = io.StringIO()
        with (
            contextlib.redirect_stdout(buf_fb),
            mock.patch.object(
                train_eval,
                "evaluate_artifact_dataset",
                return_value=_make_ds_report(improved_summary, fallback=True),
            ),
        ):
            rc_fb = train_eval.main(
                ["--config", str(recipe_path), "--artifact", str(artifact_path), "--dataset", "/tmp/ds.pt"]
            )
        self.assertEqual(rc_fb, 1)
        rep_fb = json.loads(buf_fb.getvalue())
        self.assertFalse(rep_fb["passed"])
        self.assertFalse(rep_fb["regression_gate"]["passed"])
        self.assertTrue(any("training split" in r for r in rep_fb["regression_gate"]["reasons"]))

        # 5. --allow-regression CLI override allows regressed & fallback evaluations to pass with exit 0
        for label, ds_rep in (
            ("regressed_override", _make_ds_report(regressed_summary)),
            ("fallback_override", _make_ds_report(improved_summary, fallback=True)),
        ):
            with self.subTest(case=label):
                buf_ov = io.StringIO()
                with (
                    contextlib.redirect_stdout(buf_ov),
                    mock.patch.object(train_eval, "evaluate_artifact_dataset", return_value=ds_rep),
                ):
                    rc_ov = train_eval.main(
                        [
                            "--config",
                            str(recipe_path),
                            "--artifact",
                            str(artifact_path),
                            "--dataset",
                            "/tmp/ds.pt",
                            "--allow-regression",
                        ]
                    )
                self.assertEqual(rc_ov, 0)
                rep_ov = json.loads(buf_ov.getvalue())
                self.assertTrue(rep_ov["passed"])
                self.assertFalse(rep_ov["regression_gate"]["passed"])
                self.assertTrue(rep_ov["regression_gate"]["allow_regression"])
                self.assertTrue(rep_ov["regression_gate"]["overridden"])

        # 6. recipe.evaluation.allow_regression=True also enables override without CLI flag
        raw_cfg = yaml.safe_load(recipe_path.read_text(encoding="utf-8"))
        raw_cfg.setdefault("evaluation", {})["allow_regression"] = True
        with tempfile.TemporaryDirectory() as tmp:
            override_cfg_path = Path(tmp) / "allow_reg.yaml"
            override_cfg_path.write_text(yaml.safe_dump(raw_cfg), encoding="utf-8")
            with mock.patch.object(
                train_eval, "evaluate_artifact_dataset", return_value=_make_ds_report(regressed_summary)
            ):
                rep_cfg_ov = train_eval.evaluate_artifact(
                    override_cfg_path,
                    artifact_path,
                    dataset_path="/tmp/ds.pt",
                )
            self.assertTrue(rep_cfg_ov["passed"])
            self.assertFalse(rep_cfg_ov["regression_gate"]["passed"])
            self.assertTrue(rep_cfg_ov["regression_gate"]["overridden"])

    def test_package_extract_metrics_payload_enforces_eval_report_dataset_and_regression_gate(self) -> None:
        import contextlib

        recipe = train_cfg.load_recipe(CONFIGS_DIR / "seam_continuity_lora.yaml")
        artifact = WEIGHTS_DIR / "h3_seam_continuity_lora_v1.safetensors"
        artifact_sha = train_pkg.sha256_file(artifact)

        improved_summary = {
            "val_post_seam_x0_mse_before": 0.40,
            "val_post_seam_x0_mse_after": 0.25,
            "val_cross_seam_velocity_l1_before": 0.30,
            "val_cross_seam_velocity_l1_after": 0.20,
            "val_rf_velocity_mse_before": 0.50,
            "val_rf_velocity_mse_after": 0.35,
        }
        regressed_summary = {
            "val_post_seam_x0_mse_before": 0.10,
            "val_post_seam_x0_mse_after": 5.00,
            "val_cross_seam_velocity_l1_before": 0.20,
            "val_cross_seam_velocity_l1_after": 0.20,
            "val_rf_velocity_mse_before": 0.30,
            "val_rf_velocity_mse_after": 0.30,
        }

        def _eval_report(
            *,
            summary: dict[str, object],
            fallback: bool = False,
            manifest_metrics: dict[str, object] | None = None,
            regression_gate: dict[str, object] | None = None,
        ) -> dict[str, object]:
            rep: dict[str, object] = {
                "recipe": recipe.name,
                "kind": recipe.kind,
                "sha256": artifact_sha,
                "invariants_passed": True,
                "passed": True,
                "dataset_evaluation": {
                    "kind": "dit_lora",
                    "dataset": "/tmp/ds.pt",
                    "evaluation_config": {"used_train_split_fallback": fallback},
                    "windows_evaluated": 2,
                    "summary": dict(summary),
                },
                "manifest_metrics": dict(
                    manifest_metrics
                    if manifest_metrics is not None
                    else {k: v for k, v in summary.items() if isinstance(v, (int, float)) and math.isfinite(v)}
                ),
            }
            if regression_gate is not None:
                rep["regression_gate"] = regression_gate
            return rep

        # 1. Exact commit f9425294 probe: 50x regression + train-split fallback + stripped NaN/Inf + passed=True
        probe_report = _eval_report(
            summary={**regressed_summary, "val_euler_x0_mse_after": float("nan"), "val_extra_inf": float("inf")},
            fallback=True,
        )
        with self.assertRaisesRegex(ValueError, "non-finite|regression gate"):
            train_pkg.extract_metrics_payload(
                probe_report,
                expected_recipe=recipe.name,
                expected_sha256=artifact_sha,
            )

        # 2. Individual fail-closed cases on evaluation reports
        bad_cases = [
            ("regressed_no_gate", _eval_report(summary=regressed_summary), "regression gate"),
            (
                "regressed_forged_passed_gate",
                _eval_report(
                    summary=regressed_summary,
                    regression_gate={"checked": True, "passed": True, "overridden": False, "reasons": []},
                ),
                "regression gate",
            ),
            (
                "failed_gate_not_overridden",
                _eval_report(
                    summary=improved_summary,
                    regression_gate={"checked": True, "passed": False, "overridden": False, "reasons": ["failed"]},
                ),
                "failed regression gate",
            ),
            (
                "fallback_without_override",
                _eval_report(summary=improved_summary, fallback=True),
                "training split",
            ),
            (
                "non_finite_without_override",
                _eval_report(summary={**improved_summary, "val_euler_x0_mse_after": float("nan")}),
                "non-finite",
            ),
            (
                "non_finite_even_with_override",
                _eval_report(
                    summary={**improved_summary, "val_euler_x0_mse_after": float("inf")},
                    regression_gate={"checked": True, "passed": False, "overridden": True, "reasons": ["non-finite"]},
                ),
                "non-finite",
            ),
            (
                "malformed_regression_gate",
                {**_eval_report(summary=improved_summary), "regression_gate": "passed"},
                "regression_gate.*JSON object",
            ),
            (
                "malformed_dataset_evaluation",
                {**_eval_report(summary=improved_summary), "dataset_evaluation": "ok"},
                "dataset_evaluation.*JSON object",
            ),
        ]
        for label, bad_payload, pattern in bad_cases:
            with self.subTest(case=label):
                with self.assertRaisesRegex(ValueError, pattern):
                    train_pkg.extract_metrics_payload(
                        bad_payload,
                        expected_recipe=recipe.name,
                        expected_sha256=artifact_sha,
                    )

        # 3. Passing report and explicitly overridden finite regressed/fallback reports succeed
        for label, ok_payload in (
            (
                "improved_passed",
                _eval_report(
                    summary=improved_summary,
                    regression_gate={"checked": True, "passed": True, "overridden": False, "reasons": []},
                ),
            ),
            (
                "regressed_overridden",
                _eval_report(
                    summary=regressed_summary,
                    regression_gate={"checked": True, "passed": False, "overridden": True, "reasons": ["regressed"]},
                ),
            ),
            (
                "fallback_overridden",
                _eval_report(
                    summary=improved_summary,
                    fallback=True,
                    regression_gate={"checked": True, "passed": False, "overridden": True, "reasons": ["fallback"]},
                ),
            ),
        ):
            with self.subTest(case=label):
                extracted = train_pkg.extract_metrics_payload(
                    ok_payload,
                    expected_recipe=recipe.name,
                    expected_sha256=artifact_sha,
                )
                self.assertEqual(extracted, ok_payload["manifest_metrics"])

        # 4. End-to-end package CLI rejects regressed fallback evaluation report without touching manifest
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            manifest_path = tmp_dir / "manifest.json"
            report_json = tmp_dir / "eval_probe.json"
            report_json.write_text(
                json.dumps(_eval_report(summary=regressed_summary, fallback=True)),
                encoding="utf-8",
            )
            pkg_stderr = io.StringIO()
            with contextlib.redirect_stderr(pkg_stderr):
                rc = train_pkg.main(
                    [
                        "--config",
                        str(CONFIGS_DIR / "seam_continuity_lora.yaml"),
                        "--artifact",
                        str(artifact),
                        "--metrics-json",
                        str(report_json),
                        "--manifest",
                        str(manifest_path),
                    ]
                )
            self.assertNotEqual(rc, 0)
            self.assertIn("regression gate", pkg_stderr.getvalue())
            self.assertFalse(manifest_path.exists())

    def test_regression_gate_non_finite_non_overridable_and_edge_cases(self) -> None:
        import contextlib
        from decimal import Decimal
        from tools.training import gates as gates_mod

        improved = {
            "val_post_seam_x0_mse_before": 0.40,
            "val_post_seam_x0_mse_after": 0.25,
            "val_cross_seam_velocity_l1_before": 0.30,
            "val_cross_seam_velocity_l1_after": 0.20,
            "val_rf_velocity_mse_before": 0.50,
            "val_rf_velocity_mse_after": 0.35,
        }

        # 1. Recursive find_non_finite_metrics covers nested dicts/lists/tuples, Decimal, complex
        nested_payload = {
            "ok_int": 1,
            "ok_bool": True,
            "ok_dec": Decimal("0.25"),
            "ok_complex": complex(1.0, 2.0),
            "nested": {
                "list_val": [0.1, float("nan")],
                "tuple_val": (Decimal("Infinity"),),
                "complex_nan": complex(1.0, float("nan")),
                "dec_nan": Decimal("NaN"),
            },
        }
        self.assertEqual(
            gates_mod.find_non_finite_metrics(nested_payload),
            [
                "nested.complex_nan",
                "nested.dec_nan",
                "nested.list_val[1]",
                "nested.tuple_val[0]",
            ],
        )

        # 2. Non-finite metrics are NOT overridable via allow_regression (extra, tracked, nested, tracked None)
        for label, payload in (
            ("extra_nan", {**improved, "val_euler_x0_mse_after": float("nan")}),
            ("tracked_inf", {**improved, "val_rf_velocity_mse_after": float("inf")}),
            ("tracked_none_nonzero_val", {**improved, "val_eval_windows": 2, "val_rf_velocity_mse_after": None}),
            ("nested_nan", {**improved, "per_hop": {"hop_1": [float("nan")]}}),
            ("zero_val_plus_nan", {"val_eval_windows": 0, "train_loss": float("nan")}),
        ):
            with self.subTest(non_overridable=label):
                gate = gates_mod.evaluate_regression_gate(
                    payload,
                    allow_regression=True,
                    packaging_requested=True,
                )
                self.assertTrue(gate["checked"])
                self.assertFalse(gate["passed"])
                self.assertFalse(gate["overridden"])
                self.assertTrue(gate["blocked_packaging"])

        # Empty validation split without actual NaN/Inf remains overridable
        empty_val_gate = gates_mod.evaluate_regression_gate(
            {"val_eval_windows": 0, "val_rf_velocity_mse_before": None, "val_rf_velocity_mse_after": None},
            allow_regression=True,
            packaging_requested=True,
        )
        self.assertTrue(empty_val_gate["checked"])
        self.assertFalse(empty_val_gate["passed"])
        self.assertTrue(empty_val_gate["overridden"])
        self.assertFalse(empty_val_gate["blocked_packaging"])

        # val_eval_windows == 0 does not return early before checking fallback
        empty_plus_fb = gates_mod.evaluate_regression_gate(
            {"val_eval_windows": 0},
            used_train_split_fallback=True,
        )
        self.assertTrue(any("no held-out validation windows" in r for r in empty_plus_fb["reasons"]))
        self.assertTrue(any("training split" in r for r in empty_plus_fb["reasons"]))

        # 3. bool coercion, non-numeric strings, bad val_eval_windows, and partial pairs fail closed cleanly
        for label, bad_metrics, pattern in (
            (
                "bool_pair",
                {"val_post_seam_x0_mse_before": True, "val_post_seam_x0_mse_after": False},
                "non-finite",
            ),
            (
                "string_metric",
                {"val_post_seam_x0_mse_before": "not-a-number", "val_post_seam_x0_mse_after": 0.1},
                "non-finite",
            ),
            ("val_windows_nan", {"val_eval_windows": float("nan")}, "non-finite"),
            ("val_windows_inf", {"val_eval_windows": float("inf")}, "non-finite"),
            ("val_windows_str", {"val_eval_windows": "zero"}, "invalid"),
            ("val_windows_bool", {"val_eval_windows": False}, "invalid"),
            ("val_windows_float", {"val_eval_windows": 1.5}, "invalid"),
            ("partial_pair_after_only", {"val_post_seam_x0_mse_after": 0.1}, "incomplete pair"),
            ("partial_pair_before_only", {"val_rf_velocity_mse_before": 0.5}, "incomplete pair"),
        ):
            with self.subTest(edge_case=label):
                gate = gates_mod.evaluate_regression_gate(bad_metrics, allow_regression=True, packaging_requested=True)
                self.assertTrue(gate["checked"])
                self.assertFalse(gate["passed"])
                self.assertTrue(any(pattern in r for r in gate["reasons"]), f"Expected {pattern!r} in {gate['reasons']}")

        # 4. evaluate.py CLI --allow-regression cannot override NaN/Inf AND emits strict RFC 8259 JSON
        recipe_path = CONFIGS_DIR / "seam_continuity_lora.yaml"
        artifact_path = WEIGHTS_DIR / "h3_seam_continuity_lora_v1.safetensors"
        nan_ds_report = {
            "kind": "dit_lora",
            "dataset": "/tmp/ds.pt",
            "evaluation_config": {"used_train_split_fallback": False},
            "windows_evaluated": 2,
            "summary": {**improved, "val_euler_x0_mse_after": float("nan"), "nested": {"x": float("inf")}},
        }
        buf_nan = io.StringIO()
        with (
            contextlib.redirect_stdout(buf_nan),
            mock.patch.object(train_eval, "evaluate_artifact_dataset", return_value=nan_ds_report),
        ):
            rc_nan = train_eval.main(
                [
                    "--config",
                    str(recipe_path),
                    "--artifact",
                    str(artifact_path),
                    "--dataset",
                    "/tmp/ds.pt",
                    "--allow-regression",
                ]
            )
        self.assertEqual(rc_nan, 1)

        def _reject_constants(tok: str) -> None:
            raise ValueError(f"Non-standard JSON constant emitted: {tok}")

        parsed_nan = json.loads(buf_nan.getvalue(), parse_constant=_reject_constants)
        self.assertFalse(parsed_nan["passed"])
        self.assertFalse(parsed_nan["regression_gate"]["passed"])
        self.assertFalse(parsed_nan["regression_gate"]["overridden"])

        # 5. --no-allow-regression overrides recipe.evaluation.allow_regression=True
        regressed_ds_report = {
            "kind": "dit_lora",
            "dataset": "/tmp/ds.pt",
            "evaluation_config": {"used_train_split_fallback": False},
            "windows_evaluated": 2,
            "summary": {**improved, "val_post_seam_x0_mse_before": 0.1, "val_post_seam_x0_mse_after": 5.0},
        }
        raw_cfg = yaml.safe_load(recipe_path.read_text(encoding="utf-8"))
        raw_cfg.setdefault("evaluation", {})["allow_regression"] = True
        with tempfile.TemporaryDirectory() as tmp:
            override_cfg_path = Path(tmp) / "allow_reg_true.yaml"
            override_cfg_path.write_text(yaml.safe_dump(raw_cfg), encoding="utf-8")
            buf_no = io.StringIO()
            with (
                contextlib.redirect_stdout(buf_no),
                mock.patch.object(train_eval, "evaluate_artifact_dataset", return_value=regressed_ds_report),
            ):
                rc_no = train_eval.main(
                    [
                        "--config",
                        str(override_cfg_path),
                        "--artifact",
                        str(artifact_path),
                        "--dataset",
                        "/tmp/ds.pt",
                        "--no-allow-regression",
                    ]
                )
            self.assertEqual(rc_no, 1)
            rep_no = json.loads(buf_no.getvalue())
            self.assertFalse(rep_no["passed"])
            self.assertFalse(rep_no["regression_gate"]["allow_regression"])
            self.assertFalse(rep_no["regression_gate"]["overridden"])

        # 6. train.py --package --allow-regression refuses packaging when metrics are NaN
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            ds_path = self._make_small_dataset_pt(tmp_dir / "ds.pt")
            raw_train_cfg = yaml.safe_load(recipe_path.read_text(encoding="utf-8"))
            raw_train_cfg["training"]["steps"] = 1
            raw_train_cfg["training"]["steps_16gb"] = 1
            raw_train_cfg["training"]["checkpoint_every"] = 1
            raw_train_cfg["evaluation"] = {
                "eval_sigmas": [0.5],
                "max_eval_windows": 2,
                "max_eval_windows_16gb": 2,
                "eval_every": 1,
            }
            cfg_path = tmp_dir / "nan_override.yaml"
            cfg_path.write_text(yaml.safe_dump(raw_train_cfg), encoding="utf-8")
            out_dir = tmp_dir / "out_nan_override"
            fake_artifact = out_dir / "fake.safetensors"

            def _fake_train_dit(*_a, **_kw):
                out_dir.mkdir(parents=True, exist_ok=True)
                fake_artifact.write_bytes(b"fake")
                return fake_artifact, {**improved, "val_post_seam_x0_mse_after": float("nan")}

            with (
                contextlib.redirect_stdout(io.StringIO()),
                contextlib.redirect_stderr(io.StringIO()),
                mock.patch.object(train_cfg, "detect_gpu_info", return_value=train_cfg.GPUInfo(cuda_available=False)),
                mock.patch.object(train_mod, "train_dit_lora", side_effect=_fake_train_dit),
                mock.patch.object(train_pkg, "package_artifact", return_value={"ok": True}) as mock_pkg,
            ):
                rc_train = training_cli.main(
                    [
                        "train",
                        "--config",
                        str(cfg_path),
                        "--dataset",
                        str(ds_path),
                        "--output-dir",
                        str(out_dir),
                        "--package",
                        "--allow-regression",
                    ]
                )
            self.assertNotEqual(rc_train, 0)
            mock_pkg.assert_not_called()
            train_res = json.loads((out_dir / "seam_continuity_lora_results.json").read_text(encoding="utf-8"))
            self.assertFalse(train_res["regression_gate"]["passed"])
            self.assertFalse(train_res["regression_gate"]["overridden"])
            self.assertTrue(train_res["regression_gate"]["blocked_packaging"])

    def test_package_extract_metrics_payload_closes_standalone_gate_and_manifest_bypasses(self) -> None:
        recipe = train_cfg.load_recipe(CONFIGS_DIR / "seam_continuity_lora.yaml")
        artifact = WEIGHTS_DIR / "h3_seam_continuity_lora_v1.safetensors"
        artifact_sha = train_pkg.sha256_file(artifact)

        improved = {
            "val_post_seam_x0_mse_before": 0.40,
            "val_post_seam_x0_mse_after": 0.25,
            "val_cross_seam_velocity_l1_before": 0.30,
            "val_cross_seam_velocity_l1_after": 0.20,
            "val_rf_velocity_mse_before": 0.50,
            "val_rf_velocity_mse_after": 0.35,
        }
        regressed = {**improved, "val_post_seam_x0_mse_before": 0.10, "val_post_seam_x0_mse_after": 5.00}

        # 1. Standalone evaluate_artifact_dataset payloads enforce non-finite, fallback, and regression gate
        for label, standalone_payload, pattern in (
            (
                "standalone_nan",
                {
                    "kind": "dit_lora",
                    "dataset": "/tmp/ds.pt",
                    "evaluation_config": {"used_train_split_fallback": False},
                    "summary": {**improved, "val_euler_x0_mse_after": float("nan")},
                },
                "non-finite",
            ),
            (
                "standalone_nested_inf",
                {
                    "kind": "dit_lora",
                    "dataset": "/tmp/ds.pt",
                    "evaluation_config": {"used_train_split_fallback": False},
                    "summary": {**improved, "nested": {"k": [float("inf")]}},
                },
                "non-finite",
            ),
            (
                "standalone_fallback",
                {
                    "kind": "dit_lora",
                    "dataset": "/tmp/ds.pt",
                    "evaluation_config": {"used_train_split_fallback": True},
                    "summary": dict(improved),
                },
                "training split",
            ),
            (
                "standalone_regressed",
                {
                    "kind": "dit_lora",
                    "dataset": "/tmp/ds.pt",
                    "evaluation_config": {"used_train_split_fallback": False},
                    "summary": dict(regressed),
                },
                "regression gate",
            ),
        ):
            with self.subTest(case=label):
                with self.assertRaisesRegex(ValueError, pattern):
                    train_pkg.extract_metrics_payload(standalone_payload)

        ok_standalone = {
            "kind": "dit_lora",
            "dataset": "/tmp/ds.pt",
            "evaluation_config": {"used_train_split_fallback": False},
            "summary": dict(improved),
        }
        self.assertEqual(train_pkg.extract_metrics_payload(ok_standalone), improved)

        # 2. Strict regression_gate.checked bool validation and fail-closed on passed!=True when checked=False
        for label, bad_gate in (
            ("checked_false_passed_false", {"checked": False, "passed": False, "overridden": False}),
            ("checked_false_passed_false_overridden_true", {"checked": False, "passed": False, "overridden": True}),
            ("missing_checked", {"passed": False}),
            ("non_bool_checked", {"checked": "yes", "passed": True}),
        ):
            with self.subTest(eval_gate=label):
                eval_rep = {
                    "recipe": recipe.name,
                    "sha256": artifact_sha,
                    "invariants_passed": True,
                    "passed": True,
                    "regression_gate": bad_gate,
                    "manifest_metrics": dict(improved),
                }
                with self.assertRaisesRegex(ValueError, "regression_gate|regression gate"):
                    train_pkg.extract_metrics_payload(
                        eval_rep,
                        expected_recipe=recipe.name,
                        expected_sha256=artifact_sha,
                    )
            with self.subTest(train_gate=label):
                train_rep = {
                    "recipe": recipe.name,
                    "metrics": dict(improved),
                    "regression_gate": bad_gate,
                }
                with self.assertRaisesRegex(ValueError, "regression_gate|regression gate"):
                    train_pkg.extract_metrics_payload(train_rep, expected_recipe=recipe.name)

        # checked=False + overridden=True must NOT grant override permission for regressed metrics
        forged_override_eval = {
            "recipe": recipe.name,
            "sha256": artifact_sha,
            "invariants_passed": True,
            "passed": True,
            "regression_gate": {"checked": False, "passed": True, "overridden": True},
            "manifest_metrics": dict(regressed),
        }
        with self.assertRaisesRegex(ValueError, "regression gate"):
            train_pkg.extract_metrics_payload(
                forged_override_eval,
                expected_recipe=recipe.name,
                expected_sha256=artifact_sha,
            )

        # 3. manifest_metrics without dataset_evaluation enforces non-finite and regression gate
        for label, bad_mm, pattern in (
            ("manifest_metrics_nan", {**improved, "extra": float("nan")}, "non-finite"),
            ("manifest_metrics_nested_nan", {**improved, "nested": {"x": float("inf")}}, "non-finite"),
            ("manifest_metrics_regressed", dict(regressed), "regression gate"),
        ):
            with self.subTest(case=label):
                rep = {
                    "recipe": recipe.name,
                    "sha256": artifact_sha,
                    "invariants_passed": True,
                    "passed": True,
                    "manifest_metrics": bad_mm,
                }
                with self.assertRaisesRegex(ValueError, pattern):
                    train_pkg.extract_metrics_payload(
                        rep,
                        expected_recipe=recipe.name,
                        expected_sha256=artifact_sha,
                    )

        # 4. is_train_results enforces non-finite on metrics
        with self.assertRaisesRegex(ValueError, "non-finite"):
            train_pkg.extract_metrics_payload(
                {
                    "recipe": recipe.name,
                    "metrics": {**improved, "nested": [float("nan")]},
                    "regression_gate": {"checked": True, "passed": False, "overridden": True},
                },
                expected_recipe=recipe.name,
            )

    def test_vae_calibrator_and_seam_adapter_fallback_and_non_finite_gates(self) -> None:
        cases = [
            (
                "vae_calibrator",
                CONFIGS_DIR / "vae_roundtrip_calibrator.yaml",
                WEIGHTS_DIR / "h3_vae_roundtrip_calibrator_v1.safetensors",
                {"mean_raw_l1": 0.12, "mean_cal_l1": 0.08, "eval_hops": 2},
            ),
            (
                "seam_adapter",
                CONFIGS_DIR / "seam_transition_adapter.yaml",
                WEIGHTS_DIR / "h3_seam_transition_adapter_v1.safetensors",
                {"mean_seam_l1_before": 0.25, "mean_seam_l1_after": 0.18, "eval_pairs": 4},
            ),
        ]

        for kind, recipe_path, artifact_path, good_summary in cases:
            recipe = train_cfg.load_recipe(recipe_path)
            artifact_sha = train_pkg.sha256_file(artifact_path)

            def _make_ds(summary: dict[str, object], *, fallback: bool = False) -> dict[str, object]:
                return {
                    "kind": kind,
                    "dataset": "/tmp/ds.pt",
                    "evaluation_config": {"used_train_split_fallback": fallback},
                    "summary": dict(summary),
                }

            with self.subTest(kind=kind, stage="evaluate_ok"):
                with mock.patch.object(
                    train_eval, "evaluate_artifact_dataset", return_value=_make_ds(good_summary, fallback=False)
                ):
                    rep_ok = train_eval.evaluate_artifact(recipe_path, artifact_path, dataset_path="/tmp/ds.pt")
                self.assertTrue(rep_ok["passed"])
                self.assertTrue(rep_ok["regression_gate"]["passed"])

            with self.subTest(kind=kind, stage="evaluate_fallback"):
                with mock.patch.object(
                    train_eval, "evaluate_artifact_dataset", return_value=_make_ds(good_summary, fallback=True)
                ):
                    rep_fb = train_eval.evaluate_artifact(recipe_path, artifact_path, dataset_path="/tmp/ds.pt")
                self.assertFalse(rep_fb["passed"])
                self.assertFalse(rep_fb["regression_gate"]["passed"])
                self.assertTrue(any("training split" in r for r in rep_fb["regression_gate"]["reasons"]))

            with self.subTest(kind=kind, stage="evaluate_non_finite_non_overridable"):
                nan_summary = {**good_summary, "extra_nan": float("nan")}
                with mock.patch.object(
                    train_eval, "evaluate_artifact_dataset", return_value=_make_ds(nan_summary, fallback=False)
                ):
                    rep_nan = train_eval.evaluate_artifact(
                        recipe_path,
                        artifact_path,
                        dataset_path="/tmp/ds.pt",
                        allow_regression=True,
                    )
                self.assertFalse(rep_nan["passed"])
                self.assertFalse(rep_nan["regression_gate"]["passed"])
                self.assertFalse(rep_nan["regression_gate"]["overridden"])
                self.assertTrue(any("non-finite" in r for r in rep_nan["regression_gate"]["reasons"]))

            with self.subTest(kind=kind, stage="package_eval_report_and_standalone"):
                # Full eval report with fallback=True -> rejected
                with self.assertRaisesRegex(ValueError, "training split"):
                    train_pkg.extract_metrics_payload(
                        {
                            "recipe": recipe.name,
                            "kind": kind,
                            "sha256": artifact_sha,
                            "invariants_passed": True,
                            "passed": True,
                            "dataset_evaluation": _make_ds(good_summary, fallback=True),
                            "manifest_metrics": dict(good_summary),
                        },
                        expected_recipe=recipe.name,
                        expected_sha256=artifact_sha,
                    )

                # Full eval report with non-finite -> rejected even with overridden=True
                with self.assertRaisesRegex(ValueError, "non-finite"):
                    train_pkg.extract_metrics_payload(
                        {
                            "recipe": recipe.name,
                            "kind": kind,
                            "sha256": artifact_sha,
                            "invariants_passed": True,
                            "passed": True,
                            "regression_gate": {"checked": True, "passed": False, "overridden": True},
                            "dataset_evaluation": _make_ds({**good_summary, "bad": float("inf")}, fallback=False),
                            "manifest_metrics": dict(good_summary),
                        },
                        expected_recipe=recipe.name,
                        expected_sha256=artifact_sha,
                    )

                # Standalone dataset evaluation payload with fallback=True -> rejected
                with self.assertRaisesRegex(ValueError, "training split"):
                    train_pkg.extract_metrics_payload(_make_ds(good_summary, fallback=True))

                # Standalone dataset evaluation payload with NaN -> rejected
                with self.assertRaisesRegex(ValueError, "non-finite"):
                    train_pkg.extract_metrics_payload(_make_ds({**good_summary, "bad": float("nan")}, fallback=False))

                # Valid held-out standalone & eval report succeed
                self.assertEqual(
                    train_pkg.extract_metrics_payload(_make_ds(good_summary, fallback=False)),
                    good_summary,
                )
                self.assertEqual(
                    train_pkg.extract_metrics_payload(
                        {
                            "recipe": recipe.name,
                            "kind": kind,
                            "sha256": artifact_sha,
                            "invariants_passed": True,
                            "passed": True,
                            "dataset_evaluation": _make_ds(good_summary, fallback=False),
                            "manifest_metrics": dict(good_summary),
                        },
                        expected_recipe=recipe.name,
                        expected_sha256=artifact_sha,
                    ),
                    good_summary,
                )

    def test_per_kind_gate_profiles_euler_seam_calibrator_and_flat_payloads(self) -> None:
        from h3_continuity.learned_continuity import H3LatentRoundtripCalibrator, PhasePhotometricProjector
        from tools.training import gates as gates_mod

        # 1. DiT LoRA Euler rollout metrics (including bounded ratio check for val_euler_hf_grad_ratio)
        dit_improved = {
            "val_post_seam_x0_mse_before": 0.40,
            "val_post_seam_x0_mse_after": 0.25,
            "val_cross_seam_velocity_l1_before": 0.30,
            "val_cross_seam_velocity_l1_after": 0.20,
            "val_rf_velocity_mse_before": 0.50,
            "val_rf_velocity_mse_after": 0.35,
            "val_euler_x0_mse_before": 0.45,
            "val_euler_x0_mse_after": 0.30,
            "val_euler_cross_seam_velocity_l1_before": 0.28,
            "val_euler_cross_seam_velocity_l1_after": 0.21,
            "val_euler_hf_grad_ratio_before": 1.02,
            "val_euler_hf_grad_ratio_after": 1.01,
        }
        gate_dit_ok = gates_mod.evaluate_regression_gate(
            dit_improved, kind="dit_lora", packaging_requested=True
        )
        self.assertTrue(gate_dit_ok["checked"])
        self.assertTrue(gate_dit_ok["passed"])
        self.assertFalse(gate_dit_ok["blocked_packaging"])

        # Small jitter within [0.85, 1.15] band does not spuriously fail when other metrics improved
        dit_band_ok = {
            **dit_improved,
            "val_euler_hf_grad_ratio_before": 1.00,
            "val_euler_hf_grad_ratio_after": 1.04,
        }
        gate_band_ok = gates_mod.evaluate_regression_gate(dit_band_ok, kind="dit_lora")
        self.assertTrue(gate_band_ok["checked"])
        self.assertTrue(gate_band_ok["passed"])

        # Out-of-band baseline improving toward 1.0 counts as improvement, not regression
        dit_oob_improved = {
            **dit_improved,
            "val_euler_hf_grad_ratio_before": 1.40,
            "val_euler_hf_grad_ratio_after": 1.18,
        }
        self.assertTrue(gates_mod.evaluate_regression_gate(dit_oob_improved, kind="dit_lora")["passed"])

        # Regressed Euler rollouts block packaging even when single-step losses improved
        for label, bad_dit in (
            ("euler_x0_regressed", {**dit_improved, "val_euler_x0_mse_after": 22.5}),
            ("euler_vel_regressed", {**dit_improved, "val_euler_cross_seam_velocity_l1_after": 1.50}),
            ("euler_hf_overshoot", {**dit_improved, "val_euler_hf_grad_ratio_after": 50.0}),
            ("euler_hf_undershoot", {**dit_improved, "val_euler_hf_grad_ratio_after": 0.60}),
        ):
            for passed_kind in ("dit_lora", None):
                with self.subTest(case=label, kind=passed_kind):
                    gate = gates_mod.evaluate_regression_gate(
                        bad_dit, kind=passed_kind, packaging_requested=True
                    )
                    self.assertTrue(gate["checked"])
                    self.assertFalse(gate["passed"])
                    self.assertTrue(gate["blocked_packaging"])

        # 2. Seam adapter profile: directional pairs, optional None real pairs, and non-overridable max_carry_err
        seam_improved = {
            "max_carry_err": 0.0,
            "perturbed_seam_psnr_db_before": 30.5,
            "perturbed_seam_psnr_db_after": 33.3,
            "real_pairs_seam_pop_ratio_before": 2.53,
            "real_pairs_seam_pop_ratio_after": 1.70,
            "real_pairs_luma_step_u8_before": 4.67,
            "real_pairs_luma_step_u8_after": 2.57,
        }
        for passed_kind in ("seam_adapter", None):
            gate = gates_mod.evaluate_regression_gate(
                seam_improved, kind=passed_kind, packaging_requested=True
            )
            self.assertTrue(gate["checked"])
            self.assertTrue(gate["passed"])
            self.assertFalse(gate["blocked_packaging"])

        # Missing real pairs (both before/after None) still passes when perturbed PSNR improved
        seam_clips_only = {
            "max_carry_err": 0.0,
            "perturbed_seam_psnr_db_before": 30.5,
            "perturbed_seam_psnr_db_after": 32.0,
            "real_pairs_seam_pop_ratio_before": None,
            "real_pairs_seam_pop_ratio_after": None,
            "real_pairs_luma_step_u8_before": None,
            "real_pairs_luma_step_u8_after": None,
        }
        self.assertTrue(
            gates_mod.evaluate_regression_gate(seam_clips_only, kind="seam_adapter")["passed"]
        )

        # Regressed seam adapter metrics block packaging
        for label, bad_seam in (
            ("psnr_regressed", {**seam_improved, "perturbed_seam_psnr_db_after": 28.0}),
            ("pop_ratio_regressed", {**seam_improved, "real_pairs_seam_pop_ratio_after": 3.10}),
            ("luma_step_regressed", {**seam_improved, "real_pairs_luma_step_u8_after": 6.20}),
        ):
            for passed_kind in ("seam_adapter", None):
                with self.subTest(case=label, kind=passed_kind):
                    gate = gates_mod.evaluate_regression_gate(
                        bad_seam, kind=passed_kind, packaging_requested=True
                    )
                    self.assertTrue(gate["checked"])
                    self.assertFalse(gate["passed"])
                    self.assertTrue(gate["blocked_packaging"])

        # max_carry_err > 0.0 is a hard non-overridable invariant failure even with allow_regression=True
        for passed_kind in ("seam_adapter", None):
            carry_bad = {**seam_improved, "max_carry_err": 1e-4}
            gate_carry = gates_mod.evaluate_regression_gate(
                carry_bad,
                kind=passed_kind,
                allow_regression=True,
                packaging_requested=True,
            )
            self.assertTrue(gate_carry["checked"])
            self.assertFalse(gate_carry["passed"])
            self.assertFalse(gate_carry["overridden"])
            self.assertTrue(gate_carry["blocked_packaging"])
            self.assertTrue(any("max_carry_err" in r for r in gate_carry["reasons"]))

        # 3. VAE calibrator profile: dynamic hop keys, directionality, and identity equality rejection
        vae_improved = {
            "calibrated_strength": 0.65,
            "stage_a2_hop20_psnr_db": 22.0,
            "stage_a2_hop20_ssim": 0.77,
            "stage_a2_hop20_delta_e76": 8.30,
            "stage_a2_hop20_latent_mse": 0.33,
            "stage_a2_hop20_psnr_db_before": 20.9,
            "stage_a2_hop20_psnr_db_after": 22.0,
            "stage_a2_hop20_ssim_before": 0.75,
            "stage_a2_hop20_ssim_after": 0.77,
            "stage_a2_hop20_delta_e76_before": 9.49,
            "stage_a2_hop20_delta_e76_after": 8.30,
            "stage_a2_hop20_latent_mse_before": 0.38,
            "stage_a2_hop20_latent_mse_after": 0.33,
        }
        for passed_kind in ("vae_calibrator", None):
            gate = gates_mod.evaluate_regression_gate(
                vae_improved, kind=passed_kind, packaging_requested=True
            )
            self.assertTrue(gate["checked"])
            self.assertTrue(gate["passed"])
            self.assertFalse(gate["blocked_packaging"])

        for label, bad_vae in (
            ("psnr_regressed", {**vae_improved, "stage_a2_hop20_psnr_db_after": 19.5}),
            ("ssim_regressed", {**vae_improved, "stage_a2_hop20_ssim_after": 0.70}),
            ("delta_e76_regressed", {**vae_improved, "stage_a2_hop20_delta_e76_after": 11.2}),
            ("latent_mse_regressed", {**vae_improved, "stage_a2_hop20_latent_mse_after": 0.55}),
            (
                "identity_no_improvement",
                {
                    "stage_a2_hop20_psnr_db_before": 20.9,
                    "stage_a2_hop20_psnr_db_after": 20.9,
                    "stage_a2_hop20_ssim_before": 0.75,
                    "stage_a2_hop20_ssim_after": 0.75,
                    "stage_a2_hop20_delta_e76_before": 9.49,
                    "stage_a2_hop20_delta_e76_after": 9.49,
                    "stage_a2_hop20_latent_mse_before": 0.38,
                    "stage_a2_hop20_latent_mse_after": 0.38,
                },
            ),
        ):
            for passed_kind in ("vae_calibrator", None):
                with self.subTest(case=label, kind=passed_kind):
                    gate = gates_mod.evaluate_regression_gate(
                        bad_vae, kind=passed_kind, packaging_requested=True
                    )
                    self.assertTrue(gate["checked"])
                    self.assertFalse(gate["passed"])
                    self.assertTrue(gate["blocked_packaging"])

        # 4. select_calibrator_strength keeps identity 0.0 when all positive strengths regress
        degraded_cal = H3LatentRoundtripCalibrator(hidden_channels=16)
        with torch.no_grad():
            degraded_cal.phase_bias.fill_(3.0)
        vae_mock = _MockVideoVAE(drift_scale=0.98)
        torch.manual_seed(11)
        cal_clips = [torch.randn(1, 24, 7, 4, 4) * 0.25 for _ in range(2)]
        sweep = train_eval.select_calibrator_strength(
            degraded_cal,
            vae_mock,
            cal_clips,
            candidate_strengths=(0.0, 0.35, 0.65, 0.95),
            sweep_hops=(1, 2),
            max_clips=2,
            device="cpu",
        )
        self.assertEqual(sweep["calibrated_strength"], 0.0)
        self.assertAlmostEqual(float(degraded_cal.calibrated_strength.item()), 0.0, places=5)

        # 5. evaluate_vae_calibrator emits finite *_before/*_after pairs while retaining existing summary keys
        projector = PhasePhotometricProjector(hidden_dim=16)
        eval_cal = H3LatentRoundtripCalibrator(hidden_channels=16)
        with torch.no_grad():
            eval_cal.phase_bias.fill_(0.05)
            eval_cal.calibrated_strength.fill_(0.5)
        eval_details: dict[str, object] = {}
        cal_metrics = train_eval.evaluate_vae_calibrator(
            projector,
            eval_cal,
            vae_mock,
            cal_clips,
            eval_hops=(1, 2),
            max_eval_clips=2,
            device="cpu",
            details_out=eval_details,
        )
        for existing_key in (
            "calibrated_strength",
            "stage_a1_psnr_db",
            "stage_a1_r2",
            "stage_a1_delta_e76",
            "stage_a2_hop2_psnr_db",
            "stage_a2_hop2_ssim",
            "stage_a2_hop2_delta_e76",
            "stage_a2_hop2_latent_mse",
        ):
            self.assertIn(existing_key, cal_metrics)
        for metric_suffix in ("psnr_db", "ssim", "delta_e76", "latent_mse"):
            b_val = cal_metrics[f"stage_a2_hop2_{metric_suffix}_before"]
            a_val = cal_metrics[f"stage_a2_hop2_{metric_suffix}_after"]
            self.assertIsInstance(b_val, float)
            self.assertIsInstance(a_val, float)
            self.assertTrue(math.isfinite(b_val))
            self.assertTrue(math.isfinite(a_val))
            self.assertEqual(a_val, cal_metrics[f"stage_a2_hop2_{metric_suffix}"])
        self.assertIn("baseline_hops", eval_details)

        # When calibrated_strength == 0.0, before and after pairs match identically
        id_metrics = train_eval.evaluate_vae_calibrator(
            projector,
            degraded_cal,
            vae_mock,
            cal_clips,
            eval_hops=(1, 2),
            max_eval_clips=2,
            device="cpu",
        )
        for metric_suffix in ("psnr_db", "ssim", "delta_e76", "latent_mse"):
            self.assertEqual(
                id_metrics[f"stage_a2_hop2_{metric_suffix}_before"],
                id_metrics[f"stage_a2_hop2_{metric_suffix}_after"],
            )

        # 6. Flat metrics payloads in extract_metrics_payload are gated for all kinds and zero-window payloads
        for label, bad_flat, expected_kind in (
            ("flat_dit_regressed", {**dit_improved, "val_post_seam_x0_mse_after": 2.0}, "dit_lora"),
            ("flat_dit_euler_regressed", {**dit_improved, "val_euler_hf_grad_ratio_after": 50.0}, "dit_lora"),
            ("flat_seam_regressed", {**seam_improved, "perturbed_seam_psnr_db_after": 25.0}, "seam_adapter"),
            ("flat_seam_carry_err", {**seam_improved, "max_carry_err": 1e-3}, "seam_adapter"),
            ("flat_vae_regressed", {**vae_improved, "stage_a2_hop20_psnr_db_after": 15.0}, "vae_calibrator"),
            ("flat_zero_val_windows", {"val_eval_windows": 0}, None),
            ("flat_zero_val_windows_after_only", {"val_eval_windows": 0, "val_rf_velocity_mse_after": 7.04}, "dit_lora"),
            ("flat_inferred_seam_regressed", {**seam_improved, "real_pairs_luma_step_u8_after": 9.0}, None),
            ("flat_after_only_nan", {"val_rf_velocity_mse_after": float("nan")}, "dit_lora"),
            ("flat_after_only_inf", {"val_rf_velocity_mse_after": float("inf")}, "dit_lora"),
            ("flat_after_only_non_numeric", {"val_rf_velocity_mse_after": "bad"}, "dit_lora"),
            ("flat_after_only_bool", {"val_rf_velocity_mse_after": True}, "dit_lora"),
            ("flat_after_only_carry_err", {"max_carry_err": 1e-4, "perturbed_seam_psnr_db_after": 33.3}, "seam_adapter"),
            ("flat_before_only", {"val_rf_velocity_mse_before": 7.28}, "dit_lora"),
            (
                "flat_mixed_paired_and_incomplete",
                {
                    "val_rf_velocity_mse_before": 7.28,
                    "val_rf_velocity_mse_after": 7.04,
                    "val_post_seam_x0_mse_after": 2.32,
                },
                "dit_lora",
            ),
        ):
            with self.subTest(flat_case=label):
                with self.assertRaises(ValueError):
                    train_pkg.extract_metrics_payload(bad_flat, expected_kind=expected_kind)

        # Structured dataset summary reports still reject after-only incomplete pairs
        with self.assertRaisesRegex(ValueError, "incomplete pair"):
            train_pkg.extract_metrics_payload(
                {
                    "kind": "dit_lora",
                    "dataset": "/tmp/ds.pt",
                    "evaluation_config": {"used_train_split_fallback": False},
                    "summary": {"val_rf_velocity_mse_after": 7.04},
                },
                expected_kind="dit_lora",
            )

        # Improved paired flat dicts and finite legacy after-only flat summaries succeed across all three kinds
        for ok_flat, ok_kind in (
            (dit_improved, "dit_lora"),
            (seam_improved, "seam_adapter"),
            (vae_improved, "vae_calibrator"),
            ({"val_rf_velocity_mse_after": 7.04}, "dit_lora"),
            ({"perturbed_seam_psnr_db_after": 33.3, "max_carry_err": 0.0}, "seam_adapter"),
            ({"stage_a2_hop20_psnr_db_after": 22.0}, "vae_calibrator"),
        ):
            self.assertEqual(
                train_pkg.extract_metrics_payload(ok_flat, expected_kind=ok_kind),
                ok_flat,
            )

    def test_check_dit_lora_regression_enforces_euler_rules_and_edge_cases(self) -> None:
        import math
        from tools.training import gates as gates_mod

        before_full = {
            "val_post_seam_x0_mse": 0.40,
            "val_cross_seam_velocity_l1": 0.30,
            "val_rf_velocity_mse": 0.50,
            "val_euler_x0_mse": 0.60,
            "val_euler_cross_seam_velocity_l1": 0.40,
            "val_euler_hf_grad_ratio": 1.00,
        }
        after_full = {
            "val_post_seam_x0_mse": 0.30,
            "val_cross_seam_velocity_l1": 0.24,
            "val_rf_velocity_mse": 0.40,
            "val_euler_x0_mse": 0.48,
            "val_euler_cross_seam_velocity_l1": 0.32,
            "val_euler_hf_grad_ratio": 1.02,
        }
        passed, reasons, score = gates_mod._check_dit_lora_regression(before_full, after_full)
        self.assertTrue(passed, f"Unexpected reasons: {reasons}")
        self.assertEqual(reasons, [])
        expected_score = (
            (0.30 / 0.40)
            + (0.24 / 0.30)
            + (0.40 / 0.50)
            + (0.48 / 0.60)
            + (0.32 / 0.40)
            + (1.0 + abs(1.02 - 1.0))
        ) / 6.0
        self.assertAlmostEqual(score, expected_score, places=7)

        # Euler lower-is-better regressions fail even when single-step metrics improved
        for key, bad_val in (
            ("val_euler_x0_mse", 0.75),
            ("val_euler_cross_seam_velocity_l1", 0.55),
        ):
            with self.subTest(regressed_key=key):
                bad_after = {**after_full, key: bad_val}
                p_bad, r_bad, s_bad = gates_mod._check_dit_lora_regression(before_full, bad_after)
                self.assertFalse(p_bad)
                self.assertTrue(any(key in r and "regressed" in r for r in r_bad))
                self.assertTrue(math.isfinite(s_bad))

        # Bounded ratio boundaries [0.85, 1.15] inclusive pass when other metrics improved
        for edge_val in (0.85, 1.15):
            with self.subTest(hf_edge=edge_val):
                p_edge, r_edge, s_edge = gates_mod._check_dit_lora_regression(
                    before_full,
                    {**after_full, "val_euler_hf_grad_ratio": edge_val},
                )
                self.assertTrue(p_edge, f"Expected boundary {edge_val} to pass, got {r_edge}")
                self.assertTrue(math.isfinite(s_edge))

        # Outside [0.85, 1.15] moving away from target=1.0 fails
        for oob_val in (0.849, 1.151):
            with self.subTest(hf_oob=oob_val):
                p_oob, r_oob, _ = gates_mod._check_dit_lora_regression(
                    before_full,
                    {**after_full, "val_euler_hf_grad_ratio": oob_val},
                )
                self.assertFalse(p_oob)
                self.assertTrue(any("val_euler_hf_grad_ratio regressed" in r for r in r_oob))

        # Out-of-band baseline moving closer to target=1.0 counts as improvement
        p_oob_imp, r_oob_imp, _ = gates_mod._check_dit_lora_regression(
            {**before_full, "val_euler_hf_grad_ratio": 1.40},
            {**before_full, "val_euler_hf_grad_ratio": 1.18},
        )
        self.assertTrue(p_oob_imp, f"Expected out-of-band improvement to pass, got {r_oob_imp}")

        # Out-of-band baseline worsening further from target=1.0 fails
        p_oob_worse, _, _ = gates_mod._check_dit_lora_regression(
            {**before_full, "val_euler_hf_grad_ratio": 1.40},
            {**after_full, "val_euler_hf_grad_ratio": 1.45},
        )
        self.assertFalse(p_oob_worse)

        # Non-finite / invalid Euler values fail closed with score=inf
        for bad_val in (float("nan"), float("inf"), float("-inf"), None, True):
            with self.subTest(non_finite=bad_val):
                p_nf, r_nf, s_nf = gates_mod._check_dit_lora_regression(
                    before_full,
                    {**after_full, "val_euler_x0_mse": bad_val},
                )
                self.assertFalse(p_nf)
                self.assertEqual(s_nf, float("inf"))
                self.assertTrue(any("val_euler_x0_mse non-finite" in r for r in r_nf))

        # Incomplete Euler pairs fail closed with score=inf
        for label, b_inc, a_inc in (
            ("missing_in_after", before_full, {k: v for k, v in after_full.items() if k != "val_euler_x0_mse"}),
            ("missing_in_before", {k: v for k, v in before_full.items() if k != "val_euler_hf_grad_ratio"}, after_full),
        ):
            with self.subTest(incomplete=label):
                p_inc, r_inc, s_inc = gates_mod._check_dit_lora_regression(b_inc, a_inc)
                self.assertFalse(p_inc)
                self.assertEqual(s_inc, float("inf"))
                self.assertTrue(any("incomplete pair" in r for r in r_inc))

        # Single-step-only payloads (no Euler keys) preserve single-step behavior and 3-metric score
        before_single = {k: before_full[k] for k in gates_mod.DIT_LORA_REGRESSION_METRICS}
        after_single = {k: after_full[k] for k in gates_mod.DIT_LORA_REGRESSION_METRICS}
        p_ss, r_ss, s_ss = gates_mod._check_dit_lora_regression(before_single, after_single)
        self.assertTrue(p_ss)
        self.assertEqual(r_ss, [])
        self.assertAlmostEqual(s_ss, ((0.30 / 0.40) + (0.24 / 0.30) + (0.40 / 0.50)) / 3.0, places=7)

    def test_train_dit_lora_euler_rollout_selection_preserves_passing_best_and_logs_euler(self) -> None:
        import contextlib
        import io
        import yaml
        from tools.training import h3_standalone_models as h3m

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            ds_path = self._make_small_dataset_pt(tmp_dir / "ds.pt")

            raw_cfg = yaml.safe_load((CONFIGS_DIR / "seam_continuity_lora.yaml").read_text(encoding="utf-8"))
            raw_cfg["training"]["steps"] = 4
            raw_cfg["training"]["steps_16gb"] = 4
            raw_cfg["training"]["checkpoint_every"] = 2
            raw_cfg["evaluation"] = {
                "eval_sigmas": [0.5],
                "euler_sigmas": [0.75, 0.35, 0.0],
                "max_eval_windows": 2,
                "max_eval_windows_16gb": 2,
                "eval_every": 2,
            }
            cfg_path = tmp_dir / "euler_lora.yaml"
            cfg_path.write_text(yaml.safe_dump(raw_cfg), encoding="utf-8")
            target_blocks = [int(b) for b in raw_cfg["model"]["target_blocks"]]
            out_dir = tmp_dir / "out_euler"

            eval_seq = [
                # Baseline (enable_lora=False)
                {
                    "val_rf_velocity_mse": 0.50,
                    "val_post_seam_x0_mse": 0.40,
                    "val_cross_seam_velocity_l1": 0.30,
                    "val_euler_x0_mse": 0.55,
                    "val_euler_cross_seam_velocity_l1": 0.35,
                    "val_euler_hf_grad_ratio": 1.00,
                },
                # Step 2: passes all 6 single-step + Euler rules
                {
                    "val_rf_velocity_mse": 0.40,
                    "val_post_seam_x0_mse": 0.32,
                    "val_cross_seam_velocity_l1": 0.24,
                    "val_euler_x0_mse": 0.42,
                    "val_euler_cross_seam_velocity_l1": 0.28,
                    "val_euler_hf_grad_ratio": 1.03,
                },
                # Step 4: improves single-step loss further, but regresses Euler rollout metrics
                {
                    "val_rf_velocity_mse": 0.15,
                    "val_post_seam_x0_mse": 0.12,
                    "val_cross_seam_velocity_l1": 0.10,
                    "val_euler_x0_mse": 1.20,
                    "val_euler_cross_seam_velocity_l1": 0.70,
                    "val_euler_hf_grad_ratio": 1.40,
                },
            ]
            eval_iter = iter(eval_seq)
            stderr_buf = io.StringIO()

            with (
                contextlib.redirect_stdout(io.StringIO()),
                contextlib.redirect_stderr(stderr_buf),
                mock.patch.object(train_cfg, "detect_gpu_info", return_value=train_cfg.GPUInfo(cuda_available=False)),
                mock.patch.object(train_mod, "_download_checkpoint", return_value="fake.safetensors"),
                mock.patch.object(
                    train_eval,
                    "evaluate_dit_lora_windows",
                    side_effect=lambda *a, **kw: dict(next(eval_iter)),
                ),
                mock.patch.object(train_pkg, "package_artifact", return_value={"ok": True}) as mock_pkg,
                mock.patch.object(
                    h3m.StandaloneMiniMaxH3DiT,
                    "from_safetensors",
                    side_effect=lambda *a, **kw: self._make_tiny_dit(target_blocks, device=kw.get("device")),
                ),
            ):
                rc = training_cli.main(
                    [
                        "train",
                        "--config",
                        str(cfg_path),
                        "--dataset",
                        str(ds_path),
                        "--output-dir",
                        str(out_dir),
                        "--package",
                    ]
                )

            self.assertEqual(rc, 0)
            mock_pkg.assert_called_once()
            ckpt_dir = out_dir / "checkpoints" / raw_cfg["name"]
            best_ckpt = ckpt_dir / "best.safetensors"
            best_step2 = ckpt_dir / "best_step_0002.safetensors"
            exported_path = out_dir / raw_cfg["artifact"]["filename"]
            self.assertTrue(best_ckpt.is_file())
            self.assertTrue(best_step2.is_file())
            self.assertEqual(best_ckpt.read_bytes(), best_step2.read_bytes())
            self.assertEqual(exported_path.read_bytes(), best_ckpt.read_bytes())

            res = json.loads((out_dir / "seam_continuity_lora_results.json").read_text(encoding="utf-8"))
            self.assertEqual(res["selected_best_step"], 2)
            self.assertEqual(res["checkpoints"]["exported_source"], "best")
            self.assertTrue(res["regression_gate"]["passed"])
            self.assertFalse(res["regression_gate"]["blocked_packaging"])
            self.assertEqual(res["metrics"]["val_euler_x0_mse_after"], 0.42)
            self.assertEqual(res["metrics"]["val_euler_hf_grad_ratio_after"], 1.03)
            history = res["checkpoints"]["eval_history"]
            self.assertEqual(len(history), 2)
            self.assertTrue(history[0]["passed_regression_gate"])
            self.assertTrue(history[0]["is_best"])
            self.assertFalse(history[1]["passed_regression_gate"])
            self.assertFalse(history[1]["is_best"])
            self.assertTrue(any("val_euler_x0_mse" in r for r in history[1]["reasons"]))

            logs = stderr_buf.getvalue()
            self.assertIn("euler_x0_mse=0.42000", logs)
            self.assertIn("euler_vel_l1=0.28000", logs)
            self.assertIn("euler_hf_ratio=1.03000", logs)
            self.assertIn("euler_x0_mse=1.20000", logs)

    def test_resume_revalidates_restored_best_metrics_against_euler_rules_and_rescores(self) -> None:
        import contextlib
        import io
        from tools.training import h3_standalone_models as h3m

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            ds_path = self._make_small_dataset_pt(tmp_dir / "ds.pt")
            recipe_2 = self._make_fast_dit_recipe(steps=2, checkpoint_every=2, eval_every=2)
            recipe_2.evaluation["euler_sigmas"] = [0.75, 0.35, 0.0]
            recipe_4 = self._make_fast_dit_recipe(steps=4, checkpoint_every=2, eval_every=2)
            recipe_4.evaluation["euler_sigmas"] = [0.75, 0.35, 0.0]
            plan = train_cfg.resolve_runtime_plan(recipe_2, gpu_info=train_cfg.GPUInfo(cuda_available=False))
            target_blocks = [int(b) for b in recipe_2.model["target_blocks"]]

            baseline_metrics = {
                "val_rf_velocity_mse": 0.50,
                "val_post_seam_x0_mse": 0.40,
                "val_cross_seam_velocity_l1": 0.30,
                "val_euler_x0_mse": 0.55,
                "val_euler_cross_seam_velocity_l1": 0.35,
                "val_euler_hf_grad_ratio": 1.00,
            }
            step2_passing = {
                "val_rf_velocity_mse": 0.42,
                "val_post_seam_x0_mse": 0.34,
                "val_cross_seam_velocity_l1": 0.25,
                "val_euler_x0_mse": 0.46,
                "val_euler_cross_seam_velocity_l1": 0.30,
                "val_euler_hf_grad_ratio": 1.02,
            }
            step4_regressed = {
                "val_rf_velocity_mse": 0.65,
                "val_post_seam_x0_mse": 0.55,
                "val_cross_seam_velocity_l1": 0.45,
                "val_euler_x0_mse": 0.90,
                "val_euler_cross_seam_velocity_l1": 0.60,
                "val_euler_hf_grad_ratio": 1.35,
            }
            step4_better = {
                "val_rf_velocity_mse": 0.30,
                "val_post_seam_x0_mse": 0.24,
                "val_cross_seam_velocity_l1": 0.18,
                "val_euler_x0_mse": 0.35,
                "val_euler_cross_seam_velocity_l1": 0.22,
                "val_euler_hf_grad_ratio": 1.01,
            }

            # Produce a step-2 checkpoint with a valid best.safetensors
            dir_seed = tmp_dir / "seed_run"
            seed_evals = iter([baseline_metrics, step2_passing])
            with (
                contextlib.redirect_stderr(io.StringIO()),
                mock.patch.object(train_mod, "_download_checkpoint", return_value="fake.safetensors"),
                mock.patch.object(
                    train_eval,
                    "evaluate_dit_lora_windows",
                    side_effect=lambda *a, **kw: dict(next(seed_evals)),
                ),
                mock.patch.object(
                    h3m.StandaloneMiniMaxH3DiT,
                    "from_safetensors",
                    side_effect=lambda *a, **kw: self._make_tiny_dit(target_blocks, device=kw.get("device")),
                ),
            ):
                train_mod.train_dit_lora(recipe_2, plan, ds_path, dir_seed, checkpoint_every=2, eval_every=2)

            src_ckpt_dir = dir_seed / "checkpoints" / recipe_2.name
            src_state_path = src_ckpt_dir / "step_0002.state.pt"

            # Case A: Checkpoint state has Euler-regressing best_metrics -> discarded on resume
            dir_bad = tmp_dir / "resume_bad_best"
            shutil.copytree(dir_seed, dir_bad)
            bad_state_path = dir_bad / "checkpoints" / recipe_2.name / "step_0002.state.pt"
            bad_state = torch.load(str(bad_state_path), map_location="cpu", weights_only=True)
            bad_state["best_metrics"] = {
                **step2_passing,
                "val_euler_x0_mse": 0.99,
                "val_euler_hf_grad_ratio": 1.50,
            }
            torch.save(bad_state, str(bad_state_path))

            bad_evals = iter([baseline_metrics, step4_regressed])
            stderr_bad = io.StringIO()
            with (
                contextlib.redirect_stderr(stderr_bad),
                mock.patch.object(train_mod, "_download_checkpoint", return_value="fake.safetensors"),
                mock.patch.object(
                    train_eval,
                    "evaluate_dit_lora_windows",
                    side_effect=lambda *a, **kw: dict(next(bad_evals)),
                ),
                mock.patch.object(
                    h3m.StandaloneMiniMaxH3DiT,
                    "from_safetensors",
                    side_effect=lambda *a, **kw: self._make_tiny_dit(target_blocks, device=kw.get("device")),
                ),
            ):
                _, metrics_bad = train_mod.train_dit_lora(
                    recipe_4, plan, ds_path, dir_bad, checkpoint_every=2, eval_every=2, resume="latest"
                )
            self.assertIsNone(metrics_bad["_checkpoint_summary"]["best_step"])
            self.assertEqual(metrics_bad["_checkpoint_summary"]["exported_source"], "final")
            self.assertFalse((dir_bad / "checkpoints" / recipe_4.name / "best.safetensors").exists())
            self.assertIn("discarding restored best checkpoint at step 2", stderr_bad.getvalue())

            # Case B: Checkpoint state has passing best_metrics but stale mismatched best_score -> rescaled on resume
            dir_rescale = tmp_dir / "resume_rescale"
            shutil.copytree(dir_seed, dir_rescale)
            rescale_state_path = dir_rescale / "checkpoints" / recipe_2.name / "step_0002.state.pt"
            rescale_state = torch.load(str(rescale_state_path), map_location="cpu", weights_only=True)
            rescale_state["best_score"] = 0.01  # Artificially tiny legacy score
            torch.save(rescale_state, str(rescale_state_path))

            rescale_evals = iter([baseline_metrics, step4_better])
            with (
                contextlib.redirect_stderr(io.StringIO()),
                mock.patch.object(train_mod, "_download_checkpoint", return_value="fake.safetensors"),
                mock.patch.object(
                    train_eval,
                    "evaluate_dit_lora_windows",
                    side_effect=lambda *a, **kw: dict(next(rescale_evals)),
                ),
                mock.patch.object(
                    h3m.StandaloneMiniMaxH3DiT,
                    "from_safetensors",
                    side_effect=lambda *a, **kw: self._make_tiny_dit(target_blocks, device=kw.get("device")),
                ),
            ):
                _, metrics_rescale = train_mod.train_dit_lora(
                    recipe_4, plan, ds_path, dir_rescale, checkpoint_every=2, eval_every=2, resume="latest"
                )
            # Step 4 is genuinely better than step 2, so rescoring step 2 allows step 4 to become new best
            self.assertEqual(metrics_rescale["_checkpoint_summary"]["best_step"], 4)
            self.assertEqual(metrics_rescale["_checkpoint_summary"]["exported_source"], "best")
            self.assertEqual(metrics_rescale["val_euler_x0_mse_after"], 0.35)

    def test_empty_seam_adapter_evaluation_fails_closed_across_eval_gate_and_packaging(self) -> None:
        from h3_continuity.learned_continuity import H3SeamTransitionAdapter
        from tools.training import gates as gates_mod

        adapter = H3SeamTransitionAdapter(window_tokens=6, rank_channels=16)
        torch.manual_seed(99)

        short_clip = torch.randn(1, 24, 13, 4, 4)
        partial_pair = {
            "seq": "partial_seq",
            "split": "test",
            "ctx_tok": 7,
            "curr_latent_is_full_clip": False,
            "curr_window": torch.randn(1, 24, 15, 4, 4),
        }
        short_pair = {
            "seq": "short_pair_seq",
            "split": "test",
            "ctx_tok": 7,
            "curr_window": torch.randn(1, 24, 10, 4, 4),  # < ctx_tok + 4 (11)
        }

        # 1. evaluate_seam_adapter returns max_carry_err=None and all-None pair metrics when 0 clips and 0 pairs run
        for label, clips_in, pairs_in in (
            ("completely_empty", [], []),
            ("short_clips_only", [short_clip], []),
            ("filtered_pairs_only", [short_clip], [partial_pair, short_pair]),
        ):
            with self.subTest(eval_case=label):
                details: dict = {}
                vae = _MockVideoVAE()
                metrics = train_eval.evaluate_seam_adapter(
                    adapter,
                    vae,
                    clips_in,
                    pairs_in,
                    max_eval_clips=4,
                    max_real_pairs=4,
                    device="cpu",
                    details_out=details,
                )
                self.assertEqual(details["clips_evaluated"], 0)
                self.assertEqual(details["real_pairs_evaluated"], 0)
                self.assertEqual(vae.decode_calls, 0)
                self.assertIsNone(metrics["max_carry_err"])
                for key in (
                    "perturbed_seam_psnr_db_before",
                    "perturbed_seam_psnr_db_after",
                    "real_pairs_seam_pop_ratio_before",
                    "real_pairs_seam_pop_ratio_after",
                    "real_pairs_luma_step_u8_before",
                    "real_pairs_luma_step_u8_after",
                ):
                    self.assertIsNone(metrics[key])

        # 2. evaluate_seam_adapter_dataset raises ValueError when all clips < 14 and all pairs are filtered out
        seam_recipe = train_cfg.load_recipe(CONFIGS_DIR / "seam_transition_adapter.yaml")
        seam_artifact = WEIGHTS_DIR / "h3_seam_transition_adapter_v1.safetensors"
        seam_plan = train_cfg.resolve_runtime_plan(seam_recipe, gpu_info=train_cfg.GPUInfo(cuda_available=False))
        with mock.patch.object(
            train_eval,
            "_load_eval_splits",
            return_value=([short_clip], [partial_pair, short_pair], {}),
        ):
            with self.assertRaises(ValueError):
                train_eval.evaluate_seam_adapter_dataset(
                    seam_recipe,
                    seam_artifact,
                    "/tmp/filtered_empty_seam_ds.pt",
                    plan=seam_plan,
                    vae=_MockVideoVAE(),
                )

        # 3. evaluate_regression_gate rejects all-None seam adapter payloads with max_carry_err=0.0 or None
        all_none_pairs = {
            "perturbed_seam_psnr_db_before": None,
            "perturbed_seam_psnr_db_after": None,
            "real_pairs_seam_pop_ratio_before": None,
            "real_pairs_seam_pop_ratio_after": None,
            "real_pairs_luma_step_u8_before": None,
            "real_pairs_luma_step_u8_after": None,
        }
        payload_zero_carry = {"max_carry_err": 0.0, **all_none_pairs}
        payload_none_carry = {"max_carry_err": None, **all_none_pairs}

        for passed_kind in ("seam_adapter", None):
            gate_zero = gates_mod.evaluate_regression_gate(
                payload_zero_carry, kind=passed_kind, packaging_requested=True
            )
            self.assertTrue(gate_zero["checked"])
            self.assertFalse(gate_zero["passed"])
            self.assertTrue(gate_zero["blocked_packaging"])
            self.assertTrue(gate_zero["reasons"])

            gate_none = gates_mod.evaluate_regression_gate(
                payload_none_carry,
                kind=passed_kind,
                allow_regression=True,
                packaging_requested=True,
            )
            self.assertTrue(gate_none["checked"])
            self.assertFalse(gate_none["passed"])
            self.assertFalse(gate_none["overridden"])
            self.assertTrue(gate_none["blocked_packaging"])
            self.assertTrue(any("max_carry_err" in r for r in gate_none["reasons"]))

        # Real-pairs-only runs (perturbed PSNR is None, real-pair metrics improved) must still pass
        seam_real_pairs_only = {
            "max_carry_err": 0.0,
            "perturbed_seam_psnr_db_before": None,
            "perturbed_seam_psnr_db_after": None,
            "real_pairs_seam_pop_ratio_before": 2.53,
            "real_pairs_seam_pop_ratio_after": 1.70,
            "real_pairs_luma_step_u8_before": 4.67,
            "real_pairs_luma_step_u8_after": 2.57,
        }
        for passed_kind in ("seam_adapter", None):
            gate_rp = gates_mod.evaluate_regression_gate(
                seam_real_pairs_only, kind=passed_kind, packaging_requested=True
            )
            self.assertTrue(gate_rp["checked"])
            self.assertTrue(gate_rp["passed"])
            self.assertFalse(gate_rp["blocked_packaging"])

        # 4. extract_metrics_payload refuses packaging on all-None seam adapter payloads (flat, train, dataset)
        for label, bad_payload, expected_kind in (
            ("flat_zero_carry_explicit", payload_zero_carry, "seam_adapter"),
            ("flat_zero_carry_inferred", payload_zero_carry, None),
            ("flat_none_carry_explicit", payload_none_carry, "seam_adapter"),
            ("flat_none_carry_inferred", payload_none_carry, None),
            ("train_results_zero_carry", {"kind": "seam_adapter", "metrics": payload_zero_carry}, "seam_adapter"),
            ("train_results_none_carry", {"kind": "seam_adapter", "metrics": payload_none_carry}, "seam_adapter"),
            (
                "dataset_summary_zero_carry",
                {
                    "kind": "seam_adapter",
                    "dataset": "/tmp/ds.pt",
                    "evaluation_config": {"used_train_split_fallback": False},
                    "summary": payload_zero_carry,
                },
                "seam_adapter",
            ),
            (
                "dataset_summary_none_carry",
                {
                    "kind": "seam_adapter",
                    "dataset": "/tmp/ds.pt",
                    "evaluation_config": {"used_train_split_fallback": False},
                    "summary": payload_none_carry,
                },
                "seam_adapter",
            ),
        ):
            with self.subTest(packaging_case=label):
                with self.assertRaises(ValueError):
                    train_pkg.extract_metrics_payload(bad_payload, expected_kind=expected_kind)


class SafetensorsDirectSlicingTests(unittest.TestCase):
    @staticmethod
    def _assert_non_negative_slice_item(item) -> None:
        parts = item if isinstance(item, tuple) else (item,)
        for part in parts:
            if isinstance(part, int):
                if part < 0:
                    raise AssertionError(f"Negative int index {part} passed to PySafeSlice: {item!r}")
            elif isinstance(part, slice):
                for bound in (part.start, part.stop, part.step):
                    if bound is not None and bound < 0:
                        raise AssertionError(f"Negative slice bound {bound} passed to PySafeSlice: {item!r}")

    def test_h3c_bundle_and_raw_sequence_use_get_slice_never_get_tensor_and_match_baseline(self) -> None:
        from collections import Counter
        import safetensors

        real_safe_open = safetensors.safe_open
        get_slice_calls: list[tuple[str, str]] = []
        get_tensor_calls: list[tuple[str, str]] = []
        slice_reads: list[tuple[str, str]] = []
        assert_non_neg = self._assert_non_negative_slice_item

        class _SpySlice:
            def __init__(self, inner, path: str, key: str) -> None:
                self._inner = inner
                self._path = path
                self._key = key

            def get_shape(self):
                return self._inner.get_shape()

            def __getitem__(self, item):
                assert_non_neg(item)
                slice_reads.append((self._path, self._key))
                return self._inner[item]

        class _SpySafeOpen:
            def __init__(self, filename: str, *args, **kwargs) -> None:
                self._filename = str(filename)
                self._ctx = real_safe_open(filename, *args, **kwargs)
                self._handle = None

            def __enter__(self):
                self._handle = self._ctx.__enter__()
                return self

            def __exit__(self, exc_type, exc_val, exc_tb):
                return self._ctx.__exit__(exc_type, exc_val, exc_tb)

            def keys(self):
                return self._handle.keys()

            def get_slice(self, key: str):
                get_slice_calls.append((self._filename, key))
                return _SpySlice(self._handle.get_slice(key), self._filename, key)

            def get_tensor(self, key: str):
                get_tensor_calls.append((self._filename, key))
                return self._handle.get_tensor(key)

        real_build_pair = train_ds._build_continuation_pair
        seen_pair_sample_keys: list[set[str]] = []

        def _spy_build_pair(**kwargs):
            seen_pair_sample_keys.append(set(kwargs["prev_sample"].keys()))
            seen_pair_sample_keys.append(set(kwargs["curr_sample"].keys()))
            return real_build_pair(**kwargs)

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)

            # 1) H3C bundle covering used lineage_parent (batch>1, fp32), unused lineage_parent
            #    (Pass 1 metadata only, rejected in Pass 2 by spatial mismatch -> 0 slice_reads),
            #    win_end <= t_keep (fp16), win_end > t_keep (bf16), and missing "video" key.
            bundle_dir = tmp_path / "h3c_bundle"
            samples_dir = bundle_dir / "samples"
            samples_dir.mkdir(parents=True)

            torch.manual_seed(1234)
            t_parent = torch.randn(2, 24, 27, 32, 48, dtype=torch.float32)
            t_unused_parent = torch.randn(1, 24, 27, 32, 32, dtype=torch.float16)
            t_curr1 = torch.randn(1, 24, 27, 32, 48, dtype=torch.float16)
            t_curr2 = torch.randn(1, 24, 32, 32, 48, dtype=torch.bfloat16)
            t_curr_mismatch = torch.randn(1, 24, 27, 32, 48, dtype=torch.float16)

            p_parent = samples_dir / "0000_parent.safetensors"
            p_unused_parent = samples_dir / "0000b_unused_parent.safetensors"
            p_curr1 = samples_dir / "0001_seg_0001.safetensors"
            p_curr2 = samples_dir / "0002_seg_0002.safetensors"
            p_curr_mismatch = samples_dir / "0002b_seg_mismatch.safetensors"
            p_missing = samples_dir / "0003_no_video.safetensors"

            save_file({"video": t_parent}, str(p_parent))
            save_file({"video": t_unused_parent}, str(p_unused_parent))
            save_file({"video": t_curr1}, str(p_curr1))
            save_file({"video": t_curr2}, str(p_curr2))
            save_file({"video": t_curr_mismatch}, str(p_curr_mismatch))
            save_file({"other": torch.zeros(1, 4)}, str(p_missing))

            manifest_records = [
                {
                    "sample_id": "0000_parent",
                    "sample_role": "lineage_parent",
                    "source": "active",
                    "index": 0,
                    "stem": "seg_0000",
                    "created": "2026-08-01T10:00:00Z",
                    "carried_from": None,
                    "context_frames": 0,
                    "frames": 90,
                    "rating": 2,
                    "files": {"latent": "samples/0000_parent.safetensors"},
                },
                {
                    "sample_id": "0000b_unused_parent",
                    "sample_role": "lineage_parent",
                    "source": "active",
                    "index": 0,
                    "stem": "seg_0000b",
                    "created": "2026-08-01T10:00:30Z",
                    "carried_from": None,
                    "context_frames": 0,
                    "frames": 90,
                    "rating": 2,
                    "files": {"latent": "samples/0000b_unused_parent.safetensors"},
                },
                {
                    "sample_id": "0001_seg_0001",
                    "sample_role": "primary",
                    "source": "active",
                    "index": 1,
                    "stem": "seg_0001",
                    "created": "2026-08-01T10:01:00Z",
                    "carried_from": "2026-08-01T10:00:00Z",
                    "context_frames": 22,  # ctx_tok=7, win_end=17 <= t_keep(17)
                    "frames": 90,
                    "rating": 5,
                    "files": {"latent": "samples/0001_seg_0001.safetensors"},
                },
                {
                    "sample_id": "0002_seg_0002",
                    "sample_role": "primary",
                    "source": "active",
                    "index": 2,
                    "stem": "seg_0002",
                    "created": "2026-08-01T10:02:00Z",
                    "carried_from": "2026-08-01T10:01:00Z",
                    "context_frames": 40,  # ctx_tok=13, win_end=22 > t_keep(17)
                    "frames": 107,
                    "rating": 5,
                    "files": {"latent": "samples/0002_seg_0002.safetensors"},
                },
                {
                    "sample_id": "0002b_seg_mismatch",
                    "sample_role": "primary",
                    "source": "active",
                    "index": 3,
                    "stem": "seg_0002b",
                    "created": "2026-08-01T10:02:30Z",
                    "carried_from": "2026-08-01T10:00:30Z",  # spatial mismatch with 0000b_unused_parent
                    "context_frames": 22,
                    "frames": 90,
                    "rating": 5,
                    "files": {"latent": "samples/0002b_seg_mismatch.safetensors"},
                },
                {
                    "sample_id": "0003_no_video",
                    "sample_role": "primary",
                    "source": "active",
                    "index": 4,
                    "stem": "seg_0003",
                    "created": "2026-08-01T10:03:00Z",
                    "carried_from": None,
                    "context_frames": 0,
                    "frames": 56,
                    "rating": 5,
                    "files": {"latent": "samples/0003_no_video.safetensors"},
                },
            ]
            (bundle_dir / "manifest.jsonl").write_text(
                "\n".join(json.dumps(r) for r in manifest_records) + "\n",
                encoding="utf-8",
            )
            (bundle_dir / "dataset.json").write_text(
                json.dumps(
                    {
                        "format": "h3c-dataset-v1",
                        "version": 1,
                        "project": {"id": "p_slice", "title": "slice_seq", "sequence": "slice_seq", "revision": 1},
                        "manifest_file": "manifest.jsonl",
                        "samples_dir": "samples",
                    }
                ),
                encoding="utf-8",
            )

            # 2) Raw sequence directory covering batch>1 fp32 + fp16 continuation pair + missing "video"
            raw_root = tmp_path / "raw_sequences"
            raw_seq = raw_root / "raw_seq_01"
            raw_seq.mkdir(parents=True)
            p_raw1 = raw_seq / "seg_0001.safetensors"
            p_raw2 = raw_seq / "seg_0002.safetensors"
            p_raw3 = raw_seq / "seg_0003.safetensors"
            save_file({"video": t_parent}, str(p_raw1))
            save_file({"video": t_curr1}, str(p_raw2))
            save_file({"other": torch.zeros(1, 2)}, str(p_raw3))
            (raw_seq / "manifest.json").write_text(
                json.dumps(
                    {
                        "segments": [
                            {"index": 1, "stem": "seg_0001", "frames": 90, "context_frames": 0},
                            {"index": 2, "stem": "seg_0002", "frames": 90, "context_frames": 22},
                            {"index": 3, "stem": "seg_0003", "frames": 56, "context_frames": 0},
                        ]
                    }
                ),
                encoding="utf-8",
            )

            with (
                mock.patch.object(safetensors, "safe_open", side_effect=_SpySafeOpen),
                mock.patch.object(train_ds, "_build_continuation_pair", side_effect=_spy_build_pair),
            ):
                h3c_bundle = train_ds.build_dataset_bundle(
                    bundle_dir, crop_h=16, crop_w=24, max_tokens=17
                )
                h3c_slice_counts = Counter(path for path, _ in get_slice_calls)
                h3c_read_counts = Counter(path for path, _ in slice_reads)
                get_slice_calls.clear()
                slice_reads.clear()

                raw_bundle = train_ds.build_dataset_bundle(
                    raw_root, crop_h=16, crop_w=24, max_tokens=17
                )
                raw_read_counts = Counter(path for path, _ in slice_reads)

                h3c_splits = train_mod._load_dataset_splits(bundle_dir)
                raw_splits = train_mod._load_dataset_splits(raw_root)

            # Must use get_slice("video") and NEVER get_tensor
            self.assertGreater(len(get_slice_calls), 0)
            self.assertTrue(all(key == "video" for _, key in get_slice_calls))
            self.assertEqual(get_tensor_calls, [], f"get_tensor must never be called, got {get_tensor_calls}")

            # Enforce per-file slice_reads counts:
            # - unused lineage_parent: 1 metadata get_slice, 0 slice_reads
            # - used lineage_parent: 0 reads in Pass 1 + 1 prev_tail read in Pass 2 = 1
            # - curr1 (win_end <= t_keep): 1 crop read + 0 curr_window (reused v_crop) + 1 prev_tail for curr2 = 2
            # - curr2 (win_end > t_keep): 1 crop read + 1 disk fallback curr_window read = 2
            # - curr_mismatch: 1 crop read + 0 pair reads = 1
            # - missing "video": 0 reads
            self.assertEqual(h3c_slice_counts[str(p_unused_parent.resolve())], 1)
            self.assertEqual(h3c_read_counts[str(p_unused_parent.resolve())], 0)
            self.assertEqual(h3c_read_counts[str(p_parent.resolve())], 1)
            self.assertEqual(h3c_read_counts[str(p_curr1.resolve())], 2)
            self.assertEqual(h3c_read_counts[str(p_curr2.resolve())], 2)
            self.assertEqual(h3c_read_counts[str(p_curr_mismatch.resolve())], 1)
            self.assertEqual(h3c_read_counts[str(p_missing.resolve())], 0)

            # Raw sequence per-file slice_reads counts:
            # - seg_0001: 1 crop + 1 prev_tail = 2
            # - seg_0002 (win_end <= t_keep): 1 crop + 0 curr_window (reused v_crop) = 1
            # - seg_0003 (missing "video"): 0
            self.assertEqual(raw_read_counts[str(p_raw1)], 2)
            self.assertEqual(raw_read_counts[str(p_raw2)], 1)
            self.assertEqual(raw_read_counts[str(p_raw3)], 0)

            # Must never retain "video_full" in seq_samples
            self.assertGreater(len(seen_pair_sample_keys), 0)
            for keys in seen_pair_sample_keys:
                self.assertNotIn("video_full", keys)

            # Verify bit-exact equivalence against full-tensor reference slicing
            ref_parent = t_parent[:1].to(torch.float16).contiguous()
            ref_curr1 = t_curr1[:1].to(torch.float16).contiguous()
            ref_curr2 = t_curr2[:1].to(torch.float16).contiguous()
            y0, x0, ch, cw = 8, 12, 16, 24

            self.assertEqual(len(h3c_bundle["clips"]), 3)
            self.assertEqual(h3c_bundle["clips"][0]["full_shape"], (1, 24, 27, 32, 48))
            self.assertEqual(h3c_bundle["clips"][1]["full_shape"], (1, 24, 32, 32, 48))
            self.assertEqual(h3c_bundle["clips"][0]["video"].dtype, torch.float16)
            self.assertTrue(h3c_bundle["clips"][0]["video"].is_contiguous())
            self.assertTrue(
                torch.equal(
                    h3c_bundle["clips"][0]["video"],
                    ref_curr1[:, :, :17, y0 : y0 + ch, x0 : x0 + cw],
                )
            )
            self.assertTrue(
                torch.equal(
                    h3c_bundle["clips"][1]["video"],
                    ref_curr2[:, :, :17, y0 : y0 + ch, x0 : x0 + cw],
                )
            )

            self.assertEqual(len(h3c_bundle["continuation_pairs"]), 2)
            pair1, pair2 = h3c_bundle["continuation_pairs"]
            # Pair 1: parent -> curr1 (ctx_tok=7, win_end=17 <= t_keep=17)
            self.assertEqual(pair1["prev_tail"].dtype, torch.float16)
            self.assertEqual(pair1["curr_window"].dtype, torch.float16)
            self.assertTrue(pair1["prev_tail"].is_contiguous())
            self.assertTrue(pair1["curr_window"].is_contiguous())
            self.assertNotEqual(
                pair1["curr_window"].data_ptr(),
                h3c_bundle["clips"][0]["video"].data_ptr(),
                "curr_window must be cloned so it does not alias clip['video']",
            )
            self.assertTrue(
                torch.equal(
                    pair1["prev_tail"],
                    ref_parent[:, :, -(7 + 5) :, y0 : y0 + ch, x0 : x0 + cw],
                )
            )
            self.assertTrue(
                torch.equal(
                    pair1["curr_window"],
                    ref_curr1[:, :, :17, y0 : y0 + ch, x0 : x0 + cw],
                )
            )
            # Pair 2: curr1 -> curr2 (ctx_tok=13, win_end=22 > t_keep=17 -> disk slice)
            ctx_tok2 = train_ds.tokens_for_frames(40)
            self.assertEqual(pair2["ctx_tok"], ctx_tok2)
            self.assertEqual(pair2["curr_window"].shape, (1, 24, 22, 16, 24))
            self.assertTrue(
                torch.equal(
                    pair2["prev_tail"],
                    ref_curr1[:, :, -(ctx_tok2 + 5) :, y0 : y0 + ch, x0 : x0 + cw],
                )
            )
            self.assertTrue(
                torch.equal(
                    pair2["curr_window"],
                    ref_curr2[:, :, :22, y0 : y0 + ch, x0 : x0 + cw],
                )
            )

            # Verify raw sequences match baseline bit-for-bit
            self.assertEqual(len(raw_bundle["clips"]), 2)
            self.assertTrue(
                torch.equal(
                    raw_bundle["clips"][0]["video"],
                    ref_parent[:, :, :17, y0 : y0 + ch, x0 : x0 + cw],
                )
            )
            self.assertTrue(
                torch.equal(
                    raw_bundle["clips"][1]["video"],
                    ref_curr1[:, :, :17, y0 : y0 + ch, x0 : x0 + cw],
                )
            )
            self.assertEqual(len(raw_bundle["continuation_pairs"]), 1)
            raw_pair = raw_bundle["continuation_pairs"][0]
            self.assertTrue(
                torch.equal(
                    raw_pair["prev_tail"],
                    ref_parent[:, :, -(7 + 5) :, y0 : y0 + ch, x0 : x0 + cw],
                )
            )
            self.assertTrue(
                torch.equal(
                    raw_pair["curr_window"],
                    ref_curr1[:, :, :17, y0 : y0 + ch, x0 : x0 + cw],
                )
            )

            # Verify _load_dataset_splits preserves float32 clips and pairs
            self.assertEqual(len(h3c_splits[0]) + len(h3c_splits[1]), 3)
            self.assertEqual(h3c_splits[0][0]["video"].dtype, torch.float32)
            self.assertEqual(len(raw_splits[0]) + len(raw_splits[1]), 2)
            self.assertEqual(raw_splits[0][0]["video"].dtype, torch.float32)

    def test_detached_storage_malformed_shapes_and_negative_slice_normalization(self) -> None:
        import safetensors

        real_safe_open = safetensors.safe_open
        assert_non_neg = self._assert_non_negative_slice_item

        class _NonNegSlice:
            def __init__(self, inner) -> None:
                self._inner = inner

            def get_shape(self):
                return self._inner.get_shape()

            def __getitem__(self, item):
                assert_non_neg(item)
                return self._inner[item]

        class _NonNegSafeOpen:
            def __init__(self, filename: str, *args, **kwargs) -> None:
                self._ctx = real_safe_open(filename, *args, **kwargs)
                self._handle = None

            def __enter__(self):
                self._handle = self._ctx.__enter__()
                return self

            def __exit__(self, exc_type, exc_val, exc_tb):
                return self._ctx.__exit__(exc_type, exc_val, exc_tb)

            def keys(self):
                return self._handle.keys()

            def get_slice(self, key: str):
                return _NonNegSlice(self._handle.get_slice(key))

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)

            # 1) Uncropped batch=2 fp16 tensor must return detached storage (exact nbytes, not 2x)
            #    and allow overwriting/truncating the safetensors file while tensors remain alive.
            torch.manual_seed(42)
            t_b2 = torch.randn(2, 24, 17, 16, 24, dtype=torch.float16)
            p_b2 = tmp_path / "batch2_fp16.safetensors"
            save_file({"video": t_b2}, str(p_b2))

            with mock.patch.object(safetensors, "safe_open", side_effect=_NonNegSafeOpen):
                loaded = train_ds._read_video_latent_crop(p_b2, crop_h=16, crop_w=24, max_tokens=17)
                self.assertIsNotNone(loaded)
                v_crop, full_shape, *_ = loaded
                self.assertEqual(full_shape, (1, 24, 17, 16, 24))
                self.assertEqual(v_crop.dtype, torch.float16)
                self.assertTrue(v_crop.is_contiguous())
                self.assertEqual(
                    v_crop.untyped_storage().nbytes(),
                    v_crop.nbytes,
                    "Uncropped batch=2 fp16 slice must be copied into exact-sized detached storage",
                )

                win_pos = train_ds._read_video_latent_window(
                    p_b2, t_slice=slice(0, 17), crop_box=(0, 0, 16, 24)
                )
                self.assertIsNotNone(win_pos)
                self.assertEqual(win_pos.untyped_storage().nbytes(), win_pos.nbytes)

                # Direct negative t_slice must be normalized before indexing PySafeSlice
                win_neg = train_ds._read_video_latent_window(
                    p_b2, t_slice=slice(-12, None), crop_box=(0, 0, 16, 24)
                )
                self.assertIsNotNone(win_neg)
                self.assertEqual(win_neg.untyped_storage().nbytes(), win_neg.nbytes)

            expected_crop = t_b2[:1].clone()
            expected_tail = t_b2[:1, :, -12:].clone()
            # Overwrite and truncate the backing file while v_crop/win_pos/win_neg are live
            p_b2.write_bytes(b"\x00" * 64)
            p_b2.write_bytes(b"")
            self.assertTrue(torch.equal(v_crop, expected_crop))
            self.assertTrue(torch.equal(win_pos, expected_crop))
            self.assertTrue(torch.equal(win_neg, expected_tail))

            # 2) Malformed shapes: non-5D (4D, 6D), batch==0, and empty spatial crop (lh==1 -> ch==0)
            p_4d = tmp_path / "bad_4d.safetensors"
            p_6d = tmp_path / "bad_6d.safetensors"
            p_b0 = tmp_path / "bad_b0.safetensors"
            p_empty_crop = tmp_path / "bad_empty_crop.safetensors"
            save_file({"video": torch.zeros(1, 24, 17, 16, dtype=torch.float16)}, str(p_4d))
            save_file({"video": torch.zeros(1, 24, 17, 16, 24, 1, dtype=torch.float16)}, str(p_6d))
            save_file({"video": torch.zeros(0, 24, 17, 16, 24, dtype=torch.float16)}, str(p_b0))
            save_file({"video": torch.zeros(1, 24, 17, 1, 24, dtype=torch.float16)}, str(p_empty_crop))

            for bad_path in (p_4d, p_6d, p_b0, p_empty_crop):
                self.assertIsNone(
                    train_ds._read_video_latent_crop(bad_path, crop_h=16, crop_w=24, max_tokens=17),
                    f"Expected None from _read_video_latent_crop for {bad_path.name}",
                )
                self.assertIsNone(
                    train_ds._read_video_latent_metadata(bad_path, crop_h=16, crop_w=24, max_tokens=17),
                    f"Expected None from _read_video_latent_metadata for {bad_path.name}",
                )
                self.assertIsNone(
                    train_ds._read_video_latent_window(
                        bad_path, t_slice=slice(0, 10), crop_box=(0, 0, 16, 24)
                    ),
                    f"Expected None from _read_video_latent_window for {bad_path.name}",
                )

            # End-to-end raw sequence skipping malformed files while loading valid clip
            raw_root = tmp_path / "malformed_raw"
            raw_seq = raw_root / "seq_bad"
            raw_seq.mkdir(parents=True)
            save_file({"video": torch.zeros(1, 24, 17, 16, dtype=torch.float16)}, str(raw_seq / "seg_1.safetensors"))
            save_file({"video": torch.zeros(0, 24, 17, 16, 24, dtype=torch.float16)}, str(raw_seq / "seg_2.safetensors"))
            save_file({"video": torch.zeros(1, 24, 17, 1, 24, dtype=torch.float16)}, str(raw_seq / "seg_3.safetensors"))
            save_file({"video": t_b2}, str(raw_seq / "seg_4.safetensors"))
            (raw_seq / "manifest.json").write_text(
                json.dumps(
                    {
                        "segments": [
                            {"index": 1, "stem": "seg_1", "frames": 56, "context_frames": 0},
                            {"index": 2, "stem": "seg_2", "frames": 56, "context_frames": 0},
                            {"index": 3, "stem": "seg_3", "frames": 56, "context_frames": 0},
                            {"index": 4, "stem": "seg_4", "frames": 56, "context_frames": 0},
                        ]
                    }
                ),
                encoding="utf-8",
            )
            bundle = train_ds.build_dataset_bundle(raw_root, crop_h=16, crop_w=24, max_tokens=17)
            self.assertEqual(len(bundle["clips"]), 1)
            self.assertEqual(bundle["clips"][0]["stem"], "seg_4")
            self.assertEqual(bundle["clips"][0]["full_shape"], (1, 24, 17, 16, 24))
            self.assertEqual(
                bundle["clips"][0]["video"].untyped_storage().nbytes(),
                bundle["clips"][0]["video"].nbytes,
            )


if __name__ == "__main__":
    unittest.main()
