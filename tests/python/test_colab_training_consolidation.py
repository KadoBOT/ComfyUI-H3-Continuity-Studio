"""Automated CPU tests for consolidating the Colab workflow onto `tools.training`."""

from __future__ import annotations

import contextlib
import io
import json
import os
import pickle
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import torch

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tools.colab_continuity_training import extract_real_dataset as colab_extract  # noqa: E402
from tools.colab_continuity_training import train_and_eval_colab as colab_train  # noqa: E402
from tools.training import CONFIGS_DIR  # noqa: E402
from tools.training import cli as training_cli  # noqa: E402


class _UntrustedPickleGadget:
    """Test-only pickle gadget blocked by `weights_only=True`."""

    def __reduce__(self):
        return (eval, ("1 + 1",))


class ColabTrainingConsolidationTests(unittest.TestCase):
    def test_simulated_clean_colab_imports_and_dry_run_succeed(self) -> None:
        env = dict(os.environ)
        env["COLAB_RELEASE_TAG"] = "release-colab-test"
        env["PYTHONPATH"] = str(REPO_ROOT)

        import_proc = subprocess.run(
            [sys.executable, "-c", "import h3_continuity.learned_continuity as lc; print(lc.MANIFEST_FILENAME)"],
            cwd=str(REPO_ROOT),
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(
            import_proc.returncode,
            0,
            f"Clean Colab import failed:\nSTDOUT:\n{import_proc.stdout}\nSTDERR:\n{import_proc.stderr}",
        )
        self.assertIn("manifest.json", import_proc.stdout)

        dry_run_proc = subprocess.run(
            [
                sys.executable,
                "-m",
                "tools.training",
                "train",
                "--config",
                "configs/training/seam_continuity_lora.yaml",
                "--dry-run",
            ],
            cwd=str(REPO_ROOT),
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(
            dry_run_proc.returncode,
            0,
            f"Clean Colab dry-run failed:\nSTDOUT:\n{dry_run_proc.stdout}\nSTDERR:\n{dry_run_proc.stderr}",
        )
        payload = json.loads(dry_run_proc.stdout)
        self.assertEqual(payload["recipe"], "seam_continuity_lora")
        self.assertEqual(payload["runtime_plan"]["environment"], "colab")

    def test_colab_shim_delegates_bundled_recipes_and_emits_deprecation_notice(self) -> None:
        stdout_buf = io.StringIO()
        stderr_buf = io.StringIO()
        with mock.patch.object(training_cli, "main", wraps=training_cli.main) as spy:
            with contextlib.redirect_stdout(stdout_buf), contextlib.redirect_stderr(stderr_buf):
                rc = colab_train.main(["--dry-run"])

        self.assertEqual(rc, 0)
        self.assertIn("deprecated", stderr_buf.getvalue().lower())
        self.assertIn("python -m tools.training train", stderr_buf.getvalue())
        self.assertEqual(spy.call_count, 3)

        delegated_configs = [Path(call.args[0][2]).name for call in spy.call_args_list]
        self.assertEqual(
            delegated_configs,
            [
                "vae_roundtrip_calibrator.yaml",
                "seam_transition_adapter.yaml",
                "seam_continuity_lora.yaml",
            ],
        )

    def test_colab_shim_delegates_single_explicit_config_dry_run(self) -> None:
        stdout_buf = io.StringIO()
        stderr_buf = io.StringIO()
        with mock.patch.object(training_cli, "main", wraps=training_cli.main) as spy:
            with contextlib.redirect_stdout(stdout_buf), contextlib.redirect_stderr(stderr_buf):
                rc = colab_train.main(
                    [
                        "--config",
                        str(CONFIGS_DIR / "antiburn_universal_lora.yaml"),
                        "--dry-run",
                        "--checkpoint-every",
                        "16",
                        "--eval-every",
                        "16",
                    ]
                )

        self.assertEqual(rc, 0)
        self.assertEqual(spy.call_count, 1)
        payload = json.loads(stdout_buf.getvalue())
        self.assertEqual(payload["recipe"], "antiburn_universal_lora")

    def test_colab_shim_rejects_multi_sequence_split_leakage_via_tools_training(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            bundle_path = Path(tmp) / "leaked_multi_seq.pt"
            out_dir = Path(tmp) / "out"
            bundle = {
                "clips": [
                    {"seq": "seq_a", "split": "train", "video": torch.zeros(1, 24, 5, 4, 4, dtype=torch.float16)},
                    {"seq": "seq_b", "split": "train", "video": torch.ones(1, 24, 5, 4, 4, dtype=torch.float16)},
                ],
                "continuation_pairs": [],
                "meta": {"num_clips": 2},
            }
            torch.save(bundle, str(bundle_path))

            stderr_buf = io.StringIO()
            with contextlib.redirect_stderr(stderr_buf):
                with self.assertRaises(ValueError) as ctx:
                    colab_train.main(["--dataset", str(bundle_path), "--output-dir", str(out_dir)])
            self.assertIn("clip_fallback", str(ctx.exception))
            self.assertIn("sequence leakage", str(ctx.exception))

    def test_colab_shim_enforces_weights_only_true_deserialization(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            evil_path = Path(tmp) / "evil.pt"
            out_dir = Path(tmp) / "out"
            torch.save({"clips": [], "gadget": _UntrustedPickleGadget()}, str(evil_path))

            stderr_buf = io.StringIO()
            with contextlib.redirect_stderr(stderr_buf):
                with self.assertRaises((pickle.UnpicklingError, RuntimeError)) as ctx:
                    colab_train.main(["--dataset", str(evil_path), "--output-dir", str(out_dir)])
            self.assertIn("weights_only=True", str(ctx.exception))

    def test_colab_extract_shim_delegates_and_guides_legacy_flags(self) -> None:
        stderr_buf = io.StringIO()
        with mock.patch.object(training_cli, "main", return_value=0) as spy:
            with contextlib.redirect_stderr(stderr_buf):
                rc = colab_extract.main(
                    [
                        "--sequences-root",
                        "/tmp/seqs",
                        "--output",
                        "/tmp/out.pt",
                        "--default-limit",
                        "8",
                        "--crop-h",
                        "16",
                    ]
                )
        self.assertEqual(rc, 0)
        self.assertIn("deprecated", stderr_buf.getvalue().lower())
        spy.assert_called_once_with(
            [
                "extract",
                "--sequences-root",
                "/tmp/seqs",
                "--output",
                "/tmp/out.pt",
                "--crop-h",
                "16",
                "--max-per-sequence",
                "8",
            ]
        )

        # Legacy --sequences / --held-out fail loudly with migration guidance rather than silently dropping splits
        err_buf = io.StringIO()
        with contextlib.redirect_stderr(err_buf):
            rc_legacy = colab_extract.main(
                [
                    "--sequences-root",
                    "/tmp/seqs",
                    "--sequences",
                    "seq_a:10",
                    "--held-out",
                    "seq_b",
                    "--output",
                    "/tmp/out.pt",
                ]
            )
        self.assertEqual(rc_legacy, 2)
        self.assertIn("python -m tools.training extract", err_buf.getvalue())
        self.assertIn("held_out_sequences", err_buf.getvalue())

    def test_colab_directory_contains_no_unsafe_torch_load_or_clip_fallback(self) -> None:
        colab_dir = REPO_ROOT / "tools" / "colab_continuity_training"
        py_files = sorted(colab_dir.glob("*.py"))
        self.assertTrue(py_files)
        for path in py_files:
            src = path.read_text(encoding="utf-8")
            self.assertNotRegex(
                src,
                r"weights_only\s*=\s*False",
                f"{path.name} must not call torch.load(..., weights_only=False)",
            )
            self.assertNotIn(
                "0.75",
                src,
                f"{path.name} must not contain an unguarded 75/25 clip fallback split",
            )

    def test_colab_readme_documents_canonical_cli_and_manifest_packaging(self) -> None:
        readme = (REPO_ROOT / "tools" / "colab_continuity_training" / "README.md").read_text(encoding="utf-8")
        self.assertIn("git clone", readme)
        self.assertIn("requirements-training.txt", readme)
        self.assertIn("python -m tools.training extract", readme)
        self.assertIn("configs/training/vae_roundtrip_calibrator.yaml", readme)
        self.assertIn("configs/training/seam_transition_adapter.yaml", readme)
        self.assertIn("configs/training/seam_continuity_lora.yaml", readme)
        self.assertIn("configs/training/antiburn_universal_lora.yaml", readme)
        self.assertIn("--resume latest", readme)
        self.assertIn("python -m tools.training package", readme)
        self.assertIn("--copy-bundled", readme)
        self.assertIn("python -m tools.training verify-manifest", readme)
        # Must not instruct partial 3-file uploads or direct overwrites into h3_continuity/weights/
        self.assertNotIn("colab upload -s h3train h3_continuity/learned_continuity.py", readme)
        self.assertNotRegex(
            readme,
            re.compile(r"colab download[^\n]+h3_continuity/weights/"),
        )

    def test_verify_manifest_cli_passes(self) -> None:
        stdout_buf = io.StringIO()
        with contextlib.redirect_stdout(stdout_buf):
            rc = training_cli.main(["verify-manifest"])
        self.assertEqual(rc, 0)
        result = json.loads(stdout_buf.getvalue())
        self.assertTrue(result["ok"])
        self.assertEqual(result["bundled_verified_count"], 3)


if __name__ == "__main__":
    unittest.main()
