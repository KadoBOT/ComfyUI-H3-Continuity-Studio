"""Deprecated Colab dataset extraction entry point.

Use the canonical ``python -m tools.training extract`` CLI instead, which
produces deterministic, leakage-free train/test splits and ``weights_only=True``
safe ``.pt`` bundles from ``h3c-dataset-v1`` exports or ``output/h3_sequences/``.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Sequence

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

DEPRECATION_NOTICE = """\
WARNING: tools/colab_continuity_training/extract_real_dataset.py is deprecated.
Use the canonical `python -m tools.training extract` CLI instead:

  python -m tools.training extract \\
    --sequences-root /path/to/ComfyUI/output/h3_sequences \\
    --config configs/training/seam_continuity_lora.yaml \\
    --output /tmp/h3_dataset.pt
"""


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Deprecated wrapper delegating to `python -m tools.training extract`."
    )
    parser.add_argument("--sequences-root", "--dataset", dest="sequences_root", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--config", default=None, help="Optional YAML recipe in configs/training/")
    parser.add_argument(
        "--sequences",
        nargs="+",
        default=None,
        help="Deprecated legacy flag (unsupported by `tools.training extract`; exits with migration guidance).",
    )
    parser.add_argument(
        "--held-out",
        nargs="*",
        default=None,
        help="Deprecated legacy flag (configure `dataset.held_out_sequences` in a YAML recipe instead).",
    )
    parser.add_argument("--default-limit", type=int, default=None, help="Mapped to --max-per-sequence.")
    parser.add_argument("--max-per-sequence", type=int, default=None)
    parser.add_argument("--crop-h", type=int, default=None)
    parser.add_argument("--crop-w", type=int, default=None)
    parser.add_argument("--max-tokens", type=int, default=None)
    parser.add_argument("--test-fraction", type=float, default=None)
    parser.add_argument("--split-seed", type=int, default=None)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    print(DEPRECATION_NOTICE, file=sys.stderr, flush=True)
    args = build_parser().parse_args(list(argv) if argv is not None else None)

    unsupported: list[str] = []
    if args.sequences is not None:
        unsupported.append("--sequences")
    if args.held_out is not None:
        unsupported.append("--held-out")
    if unsupported:
        flags = ", ".join(unsupported)
        print(
            f"Error: Legacy flag(s) {flags} are not supported by `python -m tools.training extract`.\n"
            "Migration guide:\n"
            "  - Point `--sequences-root` at a directory of sequences or an `h3c-dataset-v1` export.\n"
            "  - Use `--max-per-sequence <N>` instead of `name:limit` specs.\n"
            "  - Configure explicit held-out test sequences via `dataset.held_out_sequences` in a YAML recipe\n"
            "    passed to `--config`, or rely on deterministic sequence splits via `--test-fraction` and `--split-seed`.\n"
            "Example:\n"
            f"  python -m tools.training extract --sequences-root {args.sequences_root} "
            f"--config configs/training/seam_continuity_lora.yaml --output {args.output}",
            file=sys.stderr,
        )
        return 2

    from tools.training import cli as training_cli

    delegated = ["extract", "--sequences-root", args.sequences_root, "--output", args.output]
    if args.config:
        delegated.extend(["--config", args.config])
    if args.crop_h is not None:
        delegated.extend(["--crop-h", str(args.crop_h)])
    if args.crop_w is not None:
        delegated.extend(["--crop-w", str(args.crop_w)])
    if args.max_tokens is not None:
        delegated.extend(["--max-tokens", str(args.max_tokens)])
    if args.test_fraction is not None:
        delegated.extend(["--test-fraction", str(args.test_fraction)])
    if args.split_seed is not None:
        delegated.extend(["--split-seed", str(args.split_seed)])
    max_per_seq = args.max_per_sequence if args.max_per_sequence is not None else args.default_limit
    if max_per_seq is not None:
        delegated.extend(["--max-per-sequence", str(max_per_seq)])

    return int(training_cli.main(delegated))


if __name__ == "__main__":
    raise SystemExit(main())
