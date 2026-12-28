"""CLI entry point for exporting curated Studio datasets from projects or sequence folders.

Examples:
    python tools/export_dataset.py --sequence-dir /path/to/h3_sequences/my_seq --output /tmp/my_dataset --min-rating 4
    python tools/export_dataset.py --project-id my_project --comfy-root /path/to/ComfyUI --min-rating 4 --continuation-only
"""

from __future__ import annotations

import argparse
import json
import os
import sys

_REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from h3_continuity import dataset_export  # noqa: E402


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Export curated H3 Continuity Studio training datasets (latents, prompts, lineage, overlap clips)."
    )
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--project-id", help="Saved Studio project ID (requires ComfyUI project store).")
    source.add_argument("--sequence-dir", help="Path to a sequence folder containing manifest.json and takes/.")

    parser.add_argument("--comfy-root", help="Optional ComfyUI root directory to add to sys.path for --project-id mode.")
    parser.add_argument("--project-json", help="Optional h3c-project-json archive or current.json for --sequence-dir mode.")
    parser.add_argument("--timeline-json", help="Optional standalone timeline JSON file for --sequence-dir mode.")
    parser.add_argument("--output", dest="output_dir", help="Destination directory for the exported dataset bundle.")
    parser.add_argument("--min-rating", type=int, default=0, help="Minimum take rating 0-5 (default: 0).")
    parser.add_argument(
        "--require-tag",
        dest="required_tags",
        action="append",
        default=[],
        help="Require take tag (repeatable).",
    )
    parser.add_argument(
        "--exclude-tag",
        dest="excluded_tags",
        action="append",
        default=[],
        help="Exclude take tag (repeatable).",
    )
    parser.add_argument("--active-only", action="store_true", help="Export active timeline segments only (skip archived takes).")
    parser.add_argument(
        "--continuation-only",
        action="store_true",
        help="Export continuing segments only (requires carried_from or context_frames > 0).",
    )
    parser.add_argument(
        "--include-kind",
        dest="include_kinds",
        action="append",
        choices=dataset_export.VALID_TAKE_KINDS,
        default=None,
        help="Take kind to include (repeatable; default: box, layer).",
    )
    parser.add_argument(
        "--include-partial-patches",
        action="store_true",
        help="Include partial-window patch takes where latent_is_full_clip is false (requires --include-kind patch).",
    )
    parser.add_argument("--no-video", action="store_true", help="Omit played .mp4 video clips from the bundle.")
    parser.add_argument("--no-overlap", action="store_true", help="Omit _overlap.mp4 sidecars from the bundle.")
    parser.add_argument(
        "--link-mode",
        choices=dataset_export.VALID_LINK_MODES,
        default="hardlink",
        help="How to place media/latent files in the bundle (default: hardlink with copy fallback).",
    )
    parser.add_argument("--overwrite", action="store_true", help="Replace an existing non-empty destination directory.")
    return parser


def _load_json_file(path: str) -> dict:
    with open(path, encoding="utf-8-sig") as handle:
        data = json.load(handle)
    if not isinstance(data, dict):
        raise ValueError(f"Expected a JSON object in {path!r}.")
    return data


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)

    try:
        if args.project_id:
            if args.comfy_root:
                comfy_root = os.path.abspath(args.comfy_root)
                if comfy_root not in sys.path:
                    sys.path.insert(0, comfy_root)
            result = dataset_export.export_project_dataset(
                args.project_id,
                output_dir=args.output_dir,
                allowed_root=None if args.output_dir else dataset_export.datasets_root(),
                min_rating=args.min_rating,
                required_tags=args.required_tags,
                excluded_tags=args.excluded_tags,
                active_only=args.active_only,
                continuation_only=args.continuation_only,
                include_kinds=args.include_kinds,
                include_partial_patches=args.include_partial_patches,
                include_video=not args.no_video,
                include_overlap=not args.no_overlap,
                link_mode=args.link_mode,
                overwrite=args.overwrite,
            )
        else:
            if not args.output_dir:
                raise ValueError("--output is required when using --sequence-dir.")
            project_meta: dict = {}
            timeline: dict = {}
            if args.project_json:
                payload = _load_json_file(args.project_json)
                if isinstance(payload.get("metadata"), dict):
                    meta = payload["metadata"]
                    project_meta = {
                        "id": meta.get("source_id") or meta.get("id"),
                        "title": meta.get("title"),
                        "sequence": meta.get("sequence"),
                        "revision": meta.get("revision"),
                    }
                else:
                    project_meta = {
                        "id": payload.get("id"),
                        "title": payload.get("title"),
                        "sequence": payload.get("sequence"),
                        "revision": payload.get("revision"),
                    }
                if isinstance(payload.get("timeline"), dict):
                    timeline = payload["timeline"]
            if args.timeline_json:
                timeline = _load_json_file(args.timeline_json)

            result = dataset_export.export_sequence_dataset(
                args.sequence_dir,
                args.output_dir,
                project_metadata=project_meta,
                timeline=timeline,
                allowed_root=None,
                min_rating=args.min_rating,
                required_tags=args.required_tags,
                excluded_tags=args.excluded_tags,
                active_only=args.active_only,
                continuation_only=args.continuation_only,
                include_kinds=args.include_kinds,
                include_partial_patches=args.include_partial_patches,
                include_video=not args.no_video,
                include_overlap=not args.no_overlap,
                link_mode=args.link_mode,
                overwrite=args.overwrite,
            )
    except Exception as err:
        print(json.dumps({"ok": False, "error": str(err)}, ensure_ascii=False), file=sys.stderr)
        return 1

    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
