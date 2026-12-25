from __future__ import annotations

import importlib.util
import json
import logging
import os
import re
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .context import ExtensionContext

logger = logging.getLogger(__name__)

EXTENSION_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,62}$")
VALID_HOOKS: tuple[str, ...] = (
    "before_plan",
    "plan",
    "transform_prompt",
    "before_render",
    "after_render",
    "post_assemble",
)
VALID_UI_SLOTS: tuple[str, ...] = ("drawer", "mode", "inspector")


@dataclass
class ExtensionRecord:
    """Validated manifest metadata and probed requirement status for one extension."""

    id: str
    name: str
    version: str
    description: str
    root: Path
    entry: Path
    hooks: tuple[str, ...]
    tools: dict[str, dict[str, Any]]
    ui: dict[str, dict[str, Any]]
    requirements: dict[str, list[str]]
    default_config: dict[str, Any]
    missing_requirements: dict[str, list[str]]
    manifest: dict[str, Any]


def get_extensions_dir(repo_root: Path | None = None) -> Path:
    """Resolve the extensions root directory (H3C_EXTENSIONS_DIR env override or <repo_root>/extensions)."""
    env_dir = os.environ.get("H3C_EXTENSIONS_DIR", "").strip()
    if env_dir:
        return Path(env_dir)
    base = repo_root if repo_root is not None else Path(__file__).resolve().parents[2]
    return base / "extensions"


def _resolve_contained(root_resolved: Path, rel_path: str, label: str) -> Path:
    if not isinstance(rel_path, str) or not rel_path.strip():
        raise ValueError(f"Invalid {label} path: must be a non-empty relative string")
    raw = Path(rel_path)
    if raw.is_absolute():
        raise ValueError(f"Path traversal rejected for {label}: absolute path {rel_path!r}")
    candidate = (root_resolved / raw).resolve()
    if not candidate.is_relative_to(root_resolved):
        raise ValueError(f"Path traversal rejected for {label}: {rel_path!r} escapes extension root")
    return candidate


def _probe_python_pkg(pkg: str) -> bool:
    for candidate in (pkg, pkg.replace("-", "_")):
        try:
            if importlib.util.find_spec(candidate) is not None:
                return True
        except (ImportError, ValueError):
            continue
    return False


def _probe_requirements(req: dict[str, list[str]]) -> dict[str, list[str]]:
    missing_py = [p for p in req.get("python", []) if not _probe_python_pkg(p)]
    missing_opt = [p for p in req.get("optional_python", []) if not _probe_python_pkg(p)]
    missing_sys = [b for b in req.get("system", []) if shutil.which(b) is None]
    return {
        "python": missing_py,
        "optional_python": missing_opt,
        "system": missing_sys,
    }


def load_manifest(ext_dir: Path) -> ExtensionRecord:
    """Load and validate an extension's extension.json manifest without executing extension code."""
    ext_dir_resolved = ext_dir.resolve()
    manifest_path = ext_dir_resolved / "extension.json"
    if not manifest_path.is_file():
        raise ValueError(f"Missing extension.json in {ext_dir}")

    try:
        data = json.loads(manifest_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"Invalid JSON in {manifest_path}: {exc}") from exc

    if not isinstance(data, dict):
        raise ValueError(f"Manifest must be a JSON object: {manifest_path}")

    if data.get("schema_version") != 1:
        raise ValueError(f"Unsupported schema_version {data.get('schema_version')!r} in {manifest_path}")

    ext_id = data.get("id")
    if not isinstance(ext_id, str) or not EXTENSION_ID_RE.match(ext_id):
        raise ValueError(f"Invalid extension id {ext_id!r} in {manifest_path}")
    if ext_id != ext_dir.name:
        raise ValueError(f"Extension id mismatch: manifest id {ext_id!r} != folder {ext_dir.name!r}")

    entry_rel = data.get("entry")
    entry_path = _resolve_contained(ext_dir_resolved, entry_rel, "entry")
    if not entry_path.is_file():
        raise ValueError(f"Extension entry file not found: {entry_path}")

    raw_hooks = data.get("hooks", [])
    if not isinstance(raw_hooks, list) or not all(isinstance(h, str) for h in raw_hooks):
        raise ValueError(f"Invalid hooks list in {manifest_path}")
    unknown_hooks = [h for h in raw_hooks if h not in VALID_HOOKS]
    if unknown_hooks:
        raise ValueError(f"Unknown hook(s) {unknown_hooks!r} in {manifest_path}")

    raw_tools = data.get("tools", [])
    if not isinstance(raw_tools, list):
        raise ValueError(f"Invalid tools list in {manifest_path}")
    tools_map: dict[str, dict[str, Any]] = {}
    for item in raw_tools:
        if not isinstance(item, dict) or not isinstance(item.get("name"), str) or not item["name"]:
            raise ValueError(f"Invalid tool entry {item!r} in {manifest_path}")
        tools_map[item["name"]] = item

    raw_ui = data.get("ui", {})
    if not isinstance(raw_ui, dict):
        raise ValueError(f"Invalid ui object in {manifest_path}")
    ui_map: dict[str, dict[str, Any]] = {}
    for slot, slot_cfg in raw_ui.items():
        if slot not in VALID_UI_SLOTS:
            raise ValueError(f"Unknown UI slot {slot!r} in {manifest_path}")
        if not isinstance(slot_cfg, dict):
            raise ValueError(f"Invalid UI slot config for {slot!r} in {manifest_path}")
        _resolve_contained(ext_dir_resolved, slot_cfg.get("entry", ""), f"ui.{slot}.entry")
        ui_map[slot] = dict(slot_cfg)

    raw_req = data.get("requirements", {})
    if not isinstance(raw_req, dict):
        raise ValueError(f"Invalid requirements object in {manifest_path}")
    requirements: dict[str, list[str]] = {
        "python": [str(x) for x in raw_req.get("python", [])],
        "optional_python": [str(x) for x in raw_req.get("optional_python", [])],
        "system": [str(x) for x in raw_req.get("system", [])],
    }

    default_config = data.get("default_config", {})
    if not isinstance(default_config, dict):
        raise ValueError(f"Invalid default_config in {manifest_path}")

    return ExtensionRecord(
        id=ext_id,
        name=str(data.get("name") or ext_id),
        version=str(data.get("version") or "0.0.0"),
        description=str(data.get("description") or ""),
        root=ext_dir_resolved,
        entry=entry_path,
        hooks=tuple(raw_hooks),
        tools=tools_map,
        ui=ui_map,
        requirements=requirements,
        default_config=dict(default_config),
        missing_requirements=_probe_requirements(requirements),
        manifest=data,
    )


def discover_extensions(ext_root: Path | None = None) -> dict[str, ExtensionRecord]:
    """Discover all valid extensions under ext_root (skipping invalid folders with a warning)."""
    root = ext_root if ext_root is not None else get_extensions_dir()
    if not root.is_dir():
        return {}

    found: dict[str, ExtensionRecord] = {}
    for child in sorted(root.iterdir(), key=lambda p: p.name):
        if not child.is_dir() or child.name.startswith("."):
            continue
        try:
            rec = load_manifest(child)
        except ValueError as exc:
            logger.warning("Skipping invalid extension %s: %s", child.name, exc)
            continue
        found[rec.id] = rec
    return found


def resolve_active_stack(
    discovered: dict[str, ExtensionRecord],
    project_stack: list[dict[str, Any]] | None,
    graph_stack: list[dict[str, Any]] | None = None,
) -> list[tuple[ExtensionRecord, dict[str, Any]]]:
    """Resolve active ordered extensions and merged configs.

    When graph_stack is non-empty, it defines the active execution order and
    merges per-extension config on top of any matching project_stack entry and
    the manifest default_config. Later duplicate IDs override config & position.
    """
    project_cfgs: dict[str, dict[str, Any]] = {}
    for entry in project_stack or []:
        if isinstance(entry, dict) and isinstance(entry.get("id"), str):
            cfg = entry.get("config")
            if isinstance(cfg, dict):
                project_cfgs[entry["id"]] = dict(cfg)

    use_graph = bool(graph_stack)
    source = graph_stack if use_graph else (project_stack or [])

    ordered_ids: list[str] = []
    merged_by_id: dict[str, dict[str, Any]] = {}

    for entry in source:
        if not isinstance(entry, dict):
            continue
        ext_id = entry.get("id")
        if not isinstance(ext_id, str) or ext_id == "none" or ext_id not in discovered:
            continue
        if entry.get("enabled", True) is False:
            continue

        rec = discovered[ext_id]
        cfg: dict[str, Any] = dict(rec.default_config)
        if use_graph and ext_id in project_cfgs:
            cfg.update(project_cfgs[ext_id])
        entry_cfg = entry.get("config")
        if isinstance(entry_cfg, dict):
            cfg.update(entry_cfg)

        if ext_id in ordered_ids:
            ordered_ids.remove(ext_id)
        ordered_ids.append(ext_id)
        merged_by_id[ext_id] = cfg

    return [(discovered[ext_id], merged_by_id[ext_id]) for ext_id in ordered_ids]


__all__ = [
    "EXTENSION_ID_RE",
    "VALID_HOOKS",
    "VALID_UI_SLOTS",
    "ExtensionContext",
    "ExtensionRecord",
    "discover_extensions",
    "get_extensions_dir",
    "load_manifest",
    "resolve_active_stack",
]
