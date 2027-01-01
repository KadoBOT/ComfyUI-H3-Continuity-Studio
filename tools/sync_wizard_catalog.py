#!/usr/bin/env python3
"""Sync Feature Wizard node schemas in `guide/assets/wizard/catalog.json` from Python AST.

Uses Python `define_schema()` contracts as the single source of truth for technical
node fields (`inputs`, `outputs`, `module`, `is_output_node`, `is_deprecated`,
`is_dev_only`) while preserving curated editorial fields (`display_name`, `stage`,
`role`, `description`, `when_to_use`, `when_to_skip`, `upstream`, `downstream`,
`guide_url`, and per-input `note` when an input name stays unchanged).

Usage:
    python3 tools/sync_wizard_catalog.py          # Update guide/assets/wizard/catalog.json
    python3 tools/sync_wizard_catalog.py --check  # Exit non-zero with diff if out of sync
"""

from __future__ import annotations

import argparse
import copy
import difflib
import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.ast_node_schemas import (  # noqa: E402
    InputSpec,
    NodeSchemaSpec,
    OutputSpec,
    discover_ast_node_schemas,
)

CATALOG_PATH = ROOT / "guide" / "assets" / "wizard" / "catalog.json"


def _build_input_entry(inp: InputSpec, existing_by_name: dict[str, dict[str, Any]]) -> dict[str, Any]:
    existing = existing_by_name.get(inp.name)
    entry: dict[str, Any] = {
        "name": inp.name,
        "type": inp.type,
        "optional": inp.optional,
        "advanced": inp.advanced,
        "lazy": inp.lazy,
    }
    if inp.has_default:
        entry["default"] = inp.default
    if inp.options is not None:
        entry["options"] = list(inp.options)
    elif inp.dynamic_options is not None:
        entry["options"] = inp.dynamic_options

    # Always preserve hand-authored notes when an input name stays unchanged.
    if existing is not None and isinstance(existing.get("note"), str) and existing["note"]:
        entry["note"] = existing["note"]
    elif existing is None and inp.tooltip:
        entry["note"] = inp.tooltip

    return entry


def _build_output_entry(out: OutputSpec) -> dict[str, Any]:
    return {
        "name": out.name,
        "type": out.type,
        "optional": out.optional,
        "advanced": out.advanced,
        "lazy": out.lazy,
    }


def sync_catalog_dict(
    catalog: dict[str, Any],
    ast_schemas: dict[str, NodeSchemaSpec] | None = None,
) -> dict[str, Any]:
    """Return a deep-copied catalog dict with node technical schemas synced from AST."""
    schemas = discover_ast_node_schemas() if ast_schemas is None else ast_schemas
    updated = copy.deepcopy(catalog)
    nodes = updated.get("nodes")
    if not isinstance(nodes, list):
        raise ValueError("catalog.json is missing a top-level 'nodes' list")

    catalog_ids = {n["id"] for n in nodes if isinstance(n, dict) and "id" in n}
    schema_ids = set(schemas.keys())
    missing_in_catalog = sorted(schema_ids - catalog_ids)
    extra_in_catalog = sorted(catalog_ids - schema_ids)
    if missing_in_catalog or extra_in_catalog:
        raise ValueError(
            f"Node ID mismatch between extension.py and catalog.json: "
            f"missing_in_catalog={missing_in_catalog}, extra_in_catalog={extra_in_catalog}"
        )

    for node in nodes:
        nid = node["id"]
        spec = schemas[nid]
        existing_inputs = {
            inp["name"]: inp
            for inp in node.get("inputs", [])
            if isinstance(inp, dict) and isinstance(inp.get("name"), str)
        }
        node["module"] = spec.module
        node["inputs"] = [_build_input_entry(inp, existing_inputs) for inp in spec.inputs]
        node["outputs"] = [_build_output_entry(out) for out in spec.outputs]
        node["is_deprecated"] = spec.is_deprecated
        node["is_dev_only"] = spec.is_dev_only
        node["is_output_node"] = spec.is_output_node

    return updated


def format_catalog_json(catalog: dict[str, Any]) -> str:
    return json.dumps(catalog, indent=2, ensure_ascii=False) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Sync Feature Wizard catalog.json node schemas from Python define_schema() AST."
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Check whether guide/assets/wizard/catalog.json is in sync without modifying it.",
    )
    parser.add_argument(
        "--catalog",
        type=Path,
        default=CATALOG_PATH,
        help=f"Path to catalog.json (default: {CATALOG_PATH.relative_to(ROOT)})",
    )
    args = parser.parse_args(argv)

    catalog_path: Path = args.catalog
    current_text = catalog_path.read_text(encoding="utf-8")
    current_data = json.loads(current_text)
    synced_data = sync_catalog_dict(current_data)
    synced_text = format_catalog_json(synced_data)

    if args.check:
        if current_text == synced_text:
            print(f"OK: {catalog_path.relative_to(ROOT)} is in sync with Python define_schema() contracts.")
            return 0
        diff_lines = list(
            difflib.unified_diff(
                current_text.splitlines(),
                synced_text.splitlines(),
                fromfile=f"a/{catalog_path.relative_to(ROOT)}",
                tofile=f"b/{catalog_path.relative_to(ROOT)}",
                lineterm="",
                n=2,
            )
        )
        max_lines = 120
        for line in diff_lines[:max_lines]:
            print(line)
        if len(diff_lines) > max_lines:
            print(f"... ({len(diff_lines) - max_lines} more diff lines truncated)")
        print(
            "\nERROR: guide/assets/wizard/catalog.json is out of sync with Python define_schema() contracts.\n"
            "Run 'python3 tools/sync_wizard_catalog.py' to update it.",
            file=sys.stderr,
        )
        return 1

    if current_text == synced_text:
        print(f"No changes needed: {catalog_path.relative_to(ROOT)} is already in sync.")
        return 0

    catalog_path.write_text(synced_text, encoding="utf-8")
    print(f"Updated {catalog_path.relative_to(ROOT)} from Python define_schema() contracts.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
