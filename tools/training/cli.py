"""Unified CLI dispatcher for ``python -m tools.training <command>``."""

from __future__ import annotations

import sys


USAGE = """Usage: python -m tools.training <command> [args...]

Commands:
  extract          Extract a read-only .pt dataset bundle from h3c-dataset-v1 exports or output/h3_sequences/
  train            Train a continuity LoRA, VAE calibrator, or seam adapter from a YAML recipe
  evaluate         Evaluate a trained .safetensors artifact against its recipe
  package          Validate a trained .safetensors artifact and update weights/manifest.json
  verify-manifest  Verify SHA-256 hashes, recipes, and 5 MB bundled budget in weights/manifest.json
"""


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args or args[0] in ("-h", "--help"):
        print(USAGE.strip())
        return 0

    cmd, rest = args[0], args[1:]
    if cmd == "extract":
        from tools.training import dataset

        return dataset.main(rest)
    if cmd == "train":
        from tools.training import train

        return train.main(rest)
    if cmd == "evaluate":
        from tools.training import evaluate

        return evaluate.main(rest)
    if cmd == "package":
        from tools.training import package

        return package.main(rest)
    if cmd == "verify-manifest":
        from tools.training import package

        return package.main(["--verify", *rest])

    print(f"Unknown command: {cmd!r}\n\n{USAGE.strip()}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
