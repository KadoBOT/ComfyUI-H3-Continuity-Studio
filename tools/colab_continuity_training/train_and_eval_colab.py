"""Deprecated Google Colab training entry point.

All Google Colab and local GPU training now runs through the canonical
``python -m tools.training`` CLI using the declarative YAML recipes under
``configs/training/``.

This thin shim delegates directly to ``tools.training.cli.main`` so legacy
invocations inherit:
  - ``weights_only=True`` dataset deserialization (``tools/training/dataset.py``)
  - multi-sequence split-leakage rejection (``tools/training/train.py``)
  - automatic Colab / 16 GB FP8 block streaming & checkpointing
  - regression gating and versioned ``manifest.json`` packaging
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Sequence

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

BUNDLED_SUITE_RECIPES: tuple[str, ...] = (
    "configs/training/vae_roundtrip_calibrator.yaml",
    "configs/training/seam_transition_adapter.yaml",
    "configs/training/seam_continuity_lora.yaml",
)

DEPRECATION_NOTICE = """\
WARNING: tools/colab_continuity_training/train_and_eval_colab.py is deprecated.
Use the canonical `python -m tools.training` CLI with configs/training/*.yaml instead:

  python -m tools.training train --config configs/training/vae_roundtrip_calibrator.yaml --dataset <bundle.pt>
  python -m tools.training train --config configs/training/seam_transition_adapter.yaml --dataset <bundle.pt>
  python -m tools.training train --config configs/training/seam_continuity_lora.yaml --dataset <bundle.pt>

For external anti-burn LoRA training with Colab checkpoint resume:
  python -m tools.training train --config configs/training/antiburn_universal_lora.yaml --dataset <bundle.pt> --checkpoint-every 16 --eval-every 16 --resume latest

Delegating to `python -m tools.training train`...
"""


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Deprecated Colab wrapper that delegates to `python -m tools.training train` "
            "for all three bundled YAML recipes (or explicit --config recipe(s))."
        )
    )
    parser.add_argument(
        "--config",
        action="append",
        dest="configs",
        default=None,
        help=(
            "YAML recipe path under configs/training/ (may be repeated). "
            "When omitted, delegates all three bundled continuity recipes in order."
        ),
    )
    parser.add_argument(
        "--dataset",
        default=None,
        help="Path to an extracted .pt bundle, h3c-dataset-v1 bundle, or raw sequences (required unless --dry-run).",
    )
    parser.add_argument("--output-dir", default=None, help="Override runtime.output_dir for delegated training runs.")
    parser.add_argument("--hf-cache", default=None, help="Override runtime.hf_cache_dir.")
    parser.add_argument("--target", choices=["auto", "local", "colab"], default=None, help="Override runtime.target.")
    parser.add_argument(
        "--precision",
        choices=["auto", "bf16", "fp16", "fp32"],
        default=None,
        help="Override runtime.precision.",
    )
    parser.add_argument("--calibrator-path", default=None, help="Optional custom VAE calibrator .safetensors path.")
    parser.add_argument("--vram-budget-gb", type=float, default=None, help="Override runtime.vram_budget_gb.")
    parser.add_argument(
        "--block-streaming",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="Override runtime.block_streaming (--block-streaming / --no-block-streaming).",
    )
    parser.add_argument("--checkpoint-every", type=int, default=None, help="Save DiT LoRA checkpoints every N steps.")
    parser.add_argument("--eval-every", type=int, default=None, help="Run DiT LoRA validation snapshots every N steps.")
    parser.add_argument(
        "--resume",
        default=None,
        help="Resume DiT LoRA training from 'latest' or a checkpoint path (requires explicit --config).",
    )
    parser.add_argument("--allow-regression", action="store_true", help="Pass --allow-regression through.")
    parser.add_argument("--dry-run", action="store_true", help="Resolve config and runtime plan without training.")
    parser.add_argument("--package", action="store_true", help="Package trained artifacts into weights/manifest.json.")
    return parser


def _resolve_recipe_path(raw_path: str) -> str:
    candidate = Path(raw_path)
    if candidate.is_file():
        return str(candidate)
    repo_candidate = REPO_ROOT / raw_path
    if repo_candidate.is_file():
        return str(repo_candidate)
    return raw_path


def _build_train_argv(
    recipe_path: str,
    args: argparse.Namespace,
    *,
    calibrator_path: str | None = None,
) -> list[str]:
    argv = ["train", "--config", recipe_path]
    if args.dataset:
        argv.extend(["--dataset", args.dataset])
    if args.output_dir:
        argv.extend(["--output-dir", args.output_dir])
    if args.hf_cache:
        argv.extend(["--hf-cache", args.hf_cache])
    if args.target:
        argv.extend(["--target", args.target])
    if args.precision:
        argv.extend(["--precision", args.precision])
    effective_calibrator = args.calibrator_path or calibrator_path
    if effective_calibrator:
        argv.extend(["--calibrator-path", effective_calibrator])
    if args.vram_budget_gb is not None:
        argv.extend(["--vram-budget-gb", str(args.vram_budget_gb)])
    if args.block_streaming is True:
        argv.append("--block-streaming")
    elif args.block_streaming is False:
        argv.append("--no-block-streaming")
    if args.checkpoint_every is not None:
        argv.extend(["--checkpoint-every", str(args.checkpoint_every)])
    if args.eval_every is not None:
        argv.extend(["--eval-every", str(args.eval_every)])
    if args.resume:
        argv.extend(["--resume", args.resume])
    if args.allow_regression:
        argv.append("--allow-regression")
    if args.dry_run:
        argv.append("--dry-run")
    if args.package:
        argv.append("--package")
    return argv


def main(argv: Sequence[str] | None = None) -> int:
    print(DEPRECATION_NOTICE, file=sys.stderr, flush=True)
    args = build_parser().parse_args(list(argv) if argv is not None else None)

    if not args.dry_run and not args.dataset:
        print(
            "Error: --dataset is required unless --dry-run is set. "
            "See `python -m tools.training train --help` for canonical usage.",
            file=sys.stderr,
        )
        return 2

    if args.resume and (not args.configs or len(args.configs) != 1):
        print(
            "Error: --resume requires a single explicit DiT LoRA --config "
            "(for example: `python -m tools.training train --config configs/training/antiburn_universal_lora.yaml "
            "--dataset <bundle.pt> --resume latest`).",
            file=sys.stderr,
        )
        return 2

    from tools.training import cli as training_cli
    from tools.training.config import load_recipe

    recipes = (
        [_resolve_recipe_path(cfg) for cfg in args.configs]
        if args.configs
        else [_resolve_recipe_path(cfg) for cfg in BUNDLED_SUITE_RECIPES]
    )

    trained_calibrator: str | None = None
    for recipe_path in recipes:
        recipe_obj = load_recipe(recipe_path)
        is_calibrator = recipe_obj.kind == "vae_calibrator"
        cal_override = None if is_calibrator else trained_calibrator
        rc = training_cli.main(_build_train_argv(recipe_path, args, calibrator_path=cal_override))
        if rc != 0:
            return int(rc)
        if is_calibrator and not args.dry_run:
            cal_out_dir = (
                Path(args.output_dir)
                if args.output_dir
                else Path(str(recipe_obj.runtime.get("output_dir", f".tmp/training_out/{recipe_obj.name}")))
            )
            candidate_cal = cal_out_dir / recipe_obj.artifact_filename
            if candidate_cal.is_file():
                trained_calibrator = str(candidate_cal)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
