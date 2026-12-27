"""Unified temporal stability measurement CLI for saved H3 sequence folders.

python tools/measure.py $COMFY_ROOT/output/h3_sequences/ps-s1-base [--every 8]
    [--format json|markdown] [--compare $COMFY_ROOT/output/h3_sequences/ps-s1-ref]
    [--plugin ssim]

Delegates all diagnostic, research color/drift, seam, and optional plugin evaluation to
`h3_continuity.benchmark`. Strictly read-only."""

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from h3_continuity import benchmark, check_frames, media  # noqa: E402

_frame_indices = benchmark._frame_indices


def measure(folder, every=8, *, plugins=None):
    """Return per-segment diagnostic rows for `folder` (compatible with legacy callers)."""
    return benchmark.evaluate_sequence(folder, every=every, plugins=plugins)["segments"]


def evaluate(folder, every=8, *, plugins=None, compare=None):
    """Evaluate `folder` and optionally compute a diff against `compare` baseline folder."""
    report = benchmark.evaluate_sequence(folder, every=every, plugins=plugins)
    comparison = None
    if compare:
        baseline_report = benchmark.evaluate_sequence(compare, every=every, plugins=plugins)
        comparison = benchmark.compare_reports(baseline_report, report)
        report["comparison"] = comparison
    return report, comparison


def main(argv=None):
    parser = argparse.ArgumentParser(description="Measure temporal stability metrics for a saved H3 sequence folder.")
    parser.add_argument("folder", help="Path to a sequence folder containing manifest.json")
    parser.add_argument("--every", type=int, default=benchmark.DEFAULT_EVERY, help="Frame sampling stride (default: 8)")
    parser.add_argument("--format", choices=("json", "markdown"), default="json", help="Output format (default: json)")
    parser.add_argument("--compare", help="Optional baseline sequence folder for arm-vs-arm comparison")
    parser.add_argument("--plugin", action="append", help="Optional metric plugin(s): ssim, lpips, face_similarity, all")
    args = parser.parse_args(argv)

    report, comparison = evaluate(args.folder, every=args.every, plugins=args.plugin, compare=args.compare)
    if args.format == "markdown":
        print(benchmark.format_markdown(report, comparison=comparison), end="")
    else:
        print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
