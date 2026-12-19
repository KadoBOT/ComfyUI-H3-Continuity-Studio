from __future__ import annotations

import json
import logging
import sys
from pathlib import Path

import pytest

from h3_continuity.extensions.loader import load_extension, sanitize_package_id
from h3_continuity.extensions.registry import (
    EXTENSION_ID_RE,
    VALID_HOOKS,
    ExtensionContext,
    discover_extensions,
    get_extensions_dir,
    load_manifest,
    resolve_active_stack,
)


def _write_ext(
    root: Path,
    ext_id: str,
    *,
    manifest_overrides: dict | None = None,
    harness_code: str = "HOOKS = {}\nTOOLS = {}\n",
    extra_files: dict[str, str] | None = None,
) -> Path:
    ext_dir = root / ext_id
    ext_dir.mkdir(parents=True, exist_ok=True)
    manifest = {
        "schema_version": 1,
        "id": ext_id,
        "name": ext_id.replace("-", " ").title(),
        "version": "0.1.0",
        "description": f"Test extension {ext_id}",
        "entry": "harness.py",
        "hooks": [],
        "tools": [],
        "ui": {},
        "requirements": {},
        "default_config": {},
    }
    if manifest_overrides:
        manifest.update(manifest_overrides)
    (ext_dir / "extension.json").write_text(json.dumps(manifest), encoding="utf-8")
    (ext_dir / "harness.py").write_text(harness_code, encoding="utf-8")
    for rel, content in (extra_files or {}).items():
        target = ext_dir / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    return ext_dir


def test_get_extensions_dir_env_override(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("H3C_EXTENSIONS_DIR", str(tmp_path))
    assert get_extensions_dir() == tmp_path

    monkeypatch.delenv("H3C_EXTENSIONS_DIR", raising=False)
    assert get_extensions_dir(repo_root=tmp_path) == tmp_path / "extensions"


def test_discover_and_resolve_stack_precedence(tmp_path: Path) -> None:
    _write_ext(
        tmp_path,
        "alpha-ext",
        manifest_overrides={
            "default_config": {"fps": 24, "palette": "ao", "strength": 1},
            "requirements": {
                "python": ["json", "nonexistent_h3c_pkg_xyz"],
                "optional_python": ["nonexistent_h3c_opt_xyz"],
                "system": ["nonexistent_h3c_bin_xyz"],
            },
        },
    )
    _write_ext(
        tmp_path,
        "beta-ext",
        manifest_overrides={
            "default_config": {"mode": "fast", "fps": 30},
        },
    )

    discovered = discover_extensions(tmp_path)
    assert set(discovered.keys()) == {"alpha-ext", "beta-ext"}

    alpha = discovered["alpha-ext"]
    assert alpha.missing_requirements["python"] == ["nonexistent_h3c_pkg_xyz"]
    assert alpha.missing_requirements["optional_python"] == ["nonexistent_h3c_opt_xyz"]
    assert alpha.missing_requirements["system"] == ["nonexistent_h3c_bin_xyz"]

    project_stack = [
        {"id": "alpha-ext", "enabled": True, "config": {"palette": "urban", "strength": 2}},
        {"id": "beta-ext", "enabled": False, "config": {"mode": "slow"}},
    ]
    resolved_project = resolve_active_stack(discovered, project_stack)
    assert [rec.id for rec, _ in resolved_project] == ["alpha-ext"]
    assert resolved_project[0][1] == {"fps": 24, "palette": "urban", "strength": 2}

    graph_stack = [
        {"id": "beta-ext", "enabled": True, "config": {"fps": 25}},
        {"id": "none", "enabled": True, "config": {}},
        {"id": "alpha-ext", "enabled": True, "config": {"strength": 5}},
        {"id": "beta-ext", "enabled": True, "config": {"fps": 60}},
    ]
    resolved_graph = resolve_active_stack(discovered, project_stack, graph_stack)
    assert [rec.id for rec, _ in resolved_graph] == ["alpha-ext", "beta-ext"]
    assert resolved_graph[0][1] == {"fps": 24, "palette": "urban", "strength": 5}
    assert resolved_graph[1][1] == {"mode": "slow", "fps": 60}


def test_registry_rejects_path_traversal_and_id_mismatch(tmp_path: Path) -> None:
    mismatch_dir = _write_ext(
        tmp_path,
        "folder-a",
        manifest_overrides={"id": "different-id"},
    )
    with pytest.raises(ValueError, match="mismatch|id"):
        load_manifest(mismatch_dir)

    escape_entry_dir = _write_ext(
        tmp_path,
        "escape-entry",
        manifest_overrides={"entry": "../escape.py"},
    )
    with pytest.raises(ValueError, match="traversal|outside|escape"):
        load_manifest(escape_entry_dir)

    escape_ui_dir = _write_ext(
        tmp_path,
        "escape-ui",
        manifest_overrides={"ui": {"drawer": {"entry": "../../evil.mjs", "label": "Evil"}}},
    )
    with pytest.raises(ValueError, match="traversal|outside|escape"):
        load_manifest(escape_ui_dir)

    bad_hook_dir = _write_ext(
        tmp_path,
        "bad-hook",
        manifest_overrides={"hooks": ["not_a_real_hook"]},
    )
    with pytest.raises(ValueError, match="hook"):
        load_manifest(bad_hook_dir)

    assert EXTENSION_ID_RE.match("beat-sync-motion-graphics")
    assert "post_assemble" in VALID_HOOKS


def test_loader_isolates_sibling_modules_across_extensions(tmp_path: Path) -> None:
    _write_ext(
        tmp_path,
        "ext-one",
        manifest_overrides={
            "tools": [{"name": "tag", "description": "Return tag"}],
        },
        harness_code=(
            "from .planner import TAG\n"
            "def tag(payload, ctx):\n"
            "    return {'tag': TAG}\n"
            "HOOKS = {}\n"
            "TOOLS = {'tag': tag}\n"
        ),
        extra_files={"planner.py": "TAG = 'ONE'\n"},
    )
    _write_ext(
        tmp_path,
        "ext-two",
        manifest_overrides={
            "tools": [{"name": "tag", "description": "Return tag"}],
        },
        harness_code=(
            "from .planner import TAG\n"
            "def tag(payload, ctx):\n"
            "    return {'tag': TAG}\n"
            "HOOKS = {}\n"
            "TOOLS = {'tag': tag}\n"
        ),
        extra_files={"planner.py": "TAG = 'TWO'\n"},
    )

    discovered = discover_extensions(tmp_path)
    loaded_one = load_extension(discovered["ext-one"], reload=True)
    loaded_two = load_extension(discovered["ext-two"], reload=True)

    assert sanitize_package_id("ext-one") == "ext_one"
    assert loaded_one.package_name == "h3c_ext.ext_one"
    assert loaded_two.package_name == "h3c_ext.ext_two"
    assert sys.modules["h3c_ext.ext_one.planner"] is not sys.modules["h3c_ext.ext_two.planner"]

    ctx = ExtensionContext(
        project_id="p1",
        project_dir=tmp_path,
        output_dir=tmp_path,
        timeline={},
        config={},
        generate_text=None,
        queue_render=None,
        logger=logging.getLogger("test"),
    )
    assert loaded_one.tools["tag"]({}, ctx) == {"tag": "ONE"}
    assert loaded_two.tools["tag"]({}, ctx) == {"tag": "TWO"}
