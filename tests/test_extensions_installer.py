from __future__ import annotations

import json
import zipfile
from pathlib import Path

import pytest

from h3_continuity.extensions.installer import (
    DEFAULT_REGISTRY_URL,
    fetch_registry,
    get_registry_url,
    install_extension,
    uninstall_extension,
)


def _create_ext_source(base: Path, ext_id: str, *, version: str = "0.1.0") -> Path:
    ext_dir = base / ext_id
    ext_dir.mkdir(parents=True, exist_ok=True)
    manifest = {
        "schema_version": 1,
        "id": ext_id,
        "name": ext_id.replace("-", " ").title(),
        "version": version,
        "description": f"Test {ext_id}",
        "entry": "harness.py",
        "hooks": [],
        "tools": [],
    }
    (ext_dir / "extension.json").write_text(json.dumps(manifest), encoding="utf-8")
    (ext_dir / "harness.py").write_text(f"VERSION = {version!r}\nHOOKS = {{}}\nTOOLS = {{}}\n", encoding="utf-8")
    return ext_dir


def test_install_from_local_extension_dir_and_library_repo(tmp_path: Path) -> None:
    dest = tmp_path / "installed"

    # 1. Direct local extension folder
    direct_src = _create_ext_source(tmp_path / "direct", "demo-ext", version="0.1.0")
    rec1 = install_extension(direct_src, dest_root=dest)
    assert rec1.id == "demo-ext"
    assert rec1.version == "0.1.0"
    assert (dest / "demo-ext" / "harness.py").is_file()

    # 2. Local library repo layout (<repo>/extensions/<ext_id>)
    repo_root = tmp_path / "library-repo"
    _create_ext_source(repo_root / "extensions", "repo-ext", version="0.2.0")
    rec2 = install_extension(repo_root, dest_root=dest, ext_id="repo-ext")
    assert rec2.id == "repo-ext"
    assert rec2.version == "0.2.0"
    assert (dest / "repo-ext" / "extension.json").is_file()


def test_install_from_zip_and_rejects_zip_slip_traversal(tmp_path: Path) -> None:
    dest = tmp_path / "installed"

    # Valid zipball (GitHub-style top-level prefix + extensions/<ext_id>)
    good_zip = tmp_path / "good.zip"
    manifest = {
        "schema_version": 1,
        "id": "zip-ext",
        "name": "Zip Ext",
        "version": "1.0.0",
        "description": "From zip",
        "entry": "harness.py",
        "hooks": [],
        "tools": [],
    }
    with zipfile.ZipFile(good_zip, "w") as zf:
        zf.writestr("H3-Continuity-Extensions-main/extensions/zip-ext/extension.json", json.dumps(manifest))
        zf.writestr("H3-Continuity-Extensions-main/extensions/zip-ext/harness.py", "HOOKS = {}\nTOOLS = {}\n")

    rec = install_extension(good_zip, dest_root=dest, ext_id="zip-ext")
    assert rec.id == "zip-ext"
    assert rec.version == "1.0.0"
    assert (dest / "zip-ext" / "harness.py").is_file()

    # Malicious zip-slip archive
    evil_zip = tmp_path / "evil.zip"
    with zipfile.ZipFile(evil_zip, "w") as zf:
        zf.writestr("../../evil.txt", "pwned")
        zf.writestr("evil-ext/extension.json", json.dumps({**manifest, "id": "evil-ext"}))
        zf.writestr("evil-ext/harness.py", "HOOKS = {}\nTOOLS = {}\n")

    with pytest.raises(ValueError, match="traversal|outside|escape|unsafe"):
        install_extension(evil_zip, dest_root=dest)
    assert not (tmp_path / "evil.txt").exists()
    assert not (dest / "evil-ext").exists()


def test_installer_preserves_existing_on_invalid_update(tmp_path: Path) -> None:
    dest = tmp_path / "installed"
    v1_src = _create_ext_source(tmp_path / "v1", "stable-ext", version="0.1.0")
    rec = install_extension(v1_src, dest_root=dest)
    assert rec.version == "0.1.0"

    # Broken update missing extension.json
    broken_src = tmp_path / "broken" / "stable-ext"
    broken_src.mkdir(parents=True)
    (broken_src / "harness.py").write_text("BROKEN = True\n", encoding="utf-8")

    with pytest.raises(ValueError):
        install_extension(broken_src, dest_root=dest, overwrite=True)

    # Original v0.1.0 must remain intact
    installed_manifest = json.loads((dest / "stable-ext" / "extension.json").read_text(encoding="utf-8"))
    assert installed_manifest["version"] == "0.1.0"
    assert "VERSION = '0.1.0'" in (dest / "stable-ext" / "harness.py").read_text(encoding="utf-8")


def test_fetch_registry_env_override_and_local_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("H3C_EXTENSIONS_REGISTRY_URL", raising=False)
    assert get_registry_url() == DEFAULT_REGISTRY_URL

    reg_file = tmp_path / "registry.json"
    reg_payload = {
        "schema_version": 1,
        "updated_at": "2026-11-29",
        "extensions": [{"id": "demo-ext", "name": "Demo", "version": "0.1.0"}],
    }
    reg_file.write_text(json.dumps(reg_payload), encoding="utf-8")

    monkeypatch.setenv("H3C_EXTENSIONS_REGISTRY_URL", str(reg_file))
    assert get_registry_url() == str(reg_file)

    fetched = fetch_registry()
    assert fetched["schema_version"] == 1
    assert fetched["extensions"][0]["id"] == "demo-ext"


def test_uninstall_extension_removes_dir_and_rejects_traversal(tmp_path: Path) -> None:
    dest = tmp_path / "installed"
    src = _create_ext_source(tmp_path / "src", "removable-ext")
    install_extension(src, dest_root=dest)
    assert (dest / "removable-ext").is_dir()

    assert uninstall_extension("removable-ext", dest_root=dest) is True
    assert not (dest / "removable-ext").exists()
    assert uninstall_extension("removable-ext", dest_root=dest) is False

    with pytest.raises(ValueError, match="Invalid extension id|traversal"):
        uninstall_extension("../escape", dest_root=dest)
