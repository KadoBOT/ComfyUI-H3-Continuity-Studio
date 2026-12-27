from __future__ import annotations

import json
import os
import re
import shutil
import stat
import tempfile
import urllib.request
import zipfile
from pathlib import Path
from typing import Any

from .loader import invalidate_extension
from .registry import EXTENSION_ID_RE, ExtensionRecord, get_extensions_dir, load_manifest

DEFAULT_REGISTRY_URL = "https://raw.githubusercontent.com/rambrogi/H3-Continuity-Extensions/main/registry.json"
_GITHUB_REPO_RE = re.compile(r"^https?://github\.com/([^/]+)/([^/]+?)(?:\.git)?/?$")


def get_registry_url() -> str:
    """Return the catalog registry.json URL (H3C_EXTENSIONS_REGISTRY_URL env override or default)."""
    return os.environ.get("H3C_EXTENSIONS_REGISTRY_URL", "").strip() or DEFAULT_REGISTRY_URL


def fetch_registry(registry_url: str | None = None, *, timeout: float = 15.0) -> dict[str, Any]:
    """Fetch and parse registry.json from an HTTP(S) URL or local filesystem path."""
    target = (registry_url if registry_url is not None else get_registry_url()).strip()
    if target.startswith(("http://", "https://")):
        with urllib.request.urlopen(target, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8")
    else:
        raw = Path(target).read_text(encoding="utf-8")
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise ValueError(f"Registry payload must be a JSON object: {target}")
    return data


def _extract_zip_safe(zip_path: Path, target_dir: Path) -> None:
    target_resolved = target_dir.resolve()
    with zipfile.ZipFile(zip_path, "r") as zf:
        for info in zf.infolist():
            raw_name = info.filename.replace("\\", "/")
            if not raw_name or raw_name.startswith("/") or re.match(r"^[A-Za-z]:", raw_name):
                raise ValueError(f"Unsafe zip member path (absolute): {info.filename!r}")
            parts = Path(raw_name).parts
            if any(p == ".." for p in parts):
                raise ValueError(f"Zip path traversal rejected: {info.filename!r}")
            mode = (info.external_attr >> 16) & 0o170000
            if mode == stat.S_IFLNK:
                raise ValueError(f"Symlink entry rejected in zip archive: {info.filename!r}")

            dest = (target_resolved / raw_name).resolve()
            if not dest.is_relative_to(target_resolved):
                raise ValueError(f"Zip path traversal escapes extraction root: {info.filename!r}")

            if info.is_dir():
                dest.mkdir(parents=True, exist_ok=True)
            else:
                dest.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(info, "r") as src_f, dest.open("wb") as dst_f:
                    shutil.copyfileobj(src_f, dst_f)


def _locate_extension_dir(root: Path, ext_id: str | None) -> Path:
    if ext_id is not None and not EXTENSION_ID_RE.match(ext_id):
        raise ValueError(f"Invalid extension id: {ext_id!r}")

    if (root / "extension.json").is_file():
        return root

    if ext_id is not None:
        candidates = [
            root / "extensions" / ext_id,
            root / ext_id,
        ]
        subdirs = [p for p in root.iterdir() if p.is_dir()]
        if len(subdirs) == 1:
            candidates.extend([
                subdirs[0] / "extensions" / ext_id,
                subdirs[0] / ext_id,
            ])
        for cand in candidates:
            if (cand / "extension.json").is_file():
                return cand
        raise ValueError(f"Extension {ext_id!r} with extension.json not found in {root}")

    found = [p.parent for p in root.rglob("extension.json") if len(p.relative_to(root).parts) <= 4]
    if len(found) == 1:
        return found[0]
    if not found:
        raise ValueError(f"No extension.json found in {root}")
    raise ValueError(f"Multiple extensions found in {root}; specify ext_id")


def _normalize_remote_zip_url(url: str) -> str:
    match = _GITHUB_REPO_RE.match(url.strip())
    if match:
        owner, repo = match.group(1), match.group(2)
        return f"https://github.com/{owner}/{repo}/archive/refs/heads/main.zip"
    return url


def install_extension(
    source: str | Path,
    *,
    dest_root: Path | None = None,
    ext_id: str | None = None,
    overwrite: bool = True,
    timeout: float = 30.0,
) -> ExtensionRecord:
    """Install or update an extension from a local directory, library repo, .zip, or GitHub URL.

    Stages and validates into a temporary sibling directory before swapping into place so
    an invalid update never corrupts an existing working installation.
    """
    root = (dest_root if dest_root is not None else get_extensions_dir()).resolve()
    root.mkdir(parents=True, exist_ok=True)

    stage_root = Path(tempfile.mkdtemp(prefix=".h3c_stage_", dir=root))
    try:
        src_str = str(source)
        if src_str.startswith(("http://", "https://")):
            zip_url = _normalize_remote_zip_url(src_str)
            downloaded = stage_root / "download.zip"
            with urllib.request.urlopen(zip_url, timeout=timeout) as resp, downloaded.open("wb") as out_f:
                shutil.copyfileobj(resp, out_f)
            extracted = stage_root / "extracted"
            extracted.mkdir()
            _extract_zip_safe(downloaded, extracted)
            candidate_dir = _locate_extension_dir(extracted, ext_id)
        else:
            src_path = Path(source)
            if not src_path.exists():
                raise ValueError(f"Extension source does not exist: {source}")
            if src_path.is_file() and src_path.suffix.lower() == ".zip":
                extracted = stage_root / "extracted"
                extracted.mkdir()
                _extract_zip_safe(src_path, extracted)
                candidate_dir = _locate_extension_dir(extracted, ext_id)
            elif src_path.is_dir():
                candidate_dir = _locate_extension_dir(src_path, ext_id)
            else:
                raise ValueError(f"Unsupported extension source: {source}")

        manifest_file = candidate_dir / "extension.json"
        if not manifest_file.is_file():
            raise ValueError(f"Missing extension.json in {candidate_dir}")
        try:
            raw_manifest = json.loads(manifest_file.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise ValueError(f"Invalid JSON in {manifest_file}: {exc}") from exc

        manifest_id = raw_manifest.get("id") if isinstance(raw_manifest, dict) else None
        if not isinstance(manifest_id, str) or not EXTENSION_ID_RE.match(manifest_id):
            raise ValueError(f"Invalid extension id in manifest: {manifest_id!r}")
        if ext_id is not None and manifest_id != ext_id:
            raise ValueError(f"Requested ext_id {ext_id!r} does not match manifest id {manifest_id!r}")

        staged_ext = stage_root / manifest_id
        shutil.copytree(candidate_dir, staged_ext, symlinks=False)

        # Full manifest validation before touching any existing install
        load_manifest(staged_ext)

        final_dir = (root / manifest_id).resolve()
        if not final_dir.is_relative_to(root):
            raise ValueError(f"Install target escapes extensions root: {final_dir}")
        if final_dir.exists() and not overwrite:
            raise FileExistsError(f"Extension {manifest_id!r} is already installed at {final_dir}")

        backup_dir = stage_root / f".backup_{manifest_id}"
        had_existing = final_dir.exists()
        if had_existing:
            shutil.move(str(final_dir), str(backup_dir))
        try:
            shutil.move(str(staged_ext), str(final_dir))
        except Exception:
            if had_existing and backup_dir.exists() and not final_dir.exists():
                shutil.move(str(backup_dir), str(final_dir))
            raise

        invalidate_extension(manifest_id)
        return load_manifest(final_dir)
    finally:
        shutil.rmtree(stage_root, ignore_errors=True)


def uninstall_extension(ext_id: str, *, dest_root: Path | None = None) -> bool:
    """Remove an installed extension directory. Returns False if not installed."""
    if not isinstance(ext_id, str) or not EXTENSION_ID_RE.match(ext_id):
        raise ValueError(f"Invalid extension id: {ext_id!r}")
    root = (dest_root if dest_root is not None else get_extensions_dir()).resolve()
    target = (root / ext_id).resolve()
    if not target.is_relative_to(root) or target == root:
        raise ValueError(f"Path traversal rejected for uninstall: {ext_id!r}")
    if not target.exists():
        return False
    shutil.rmtree(target)
    invalidate_extension(ext_id)
    return True


__all__ = [
    "DEFAULT_REGISTRY_URL",
    "fetch_registry",
    "get_registry_url",
    "install_extension",
    "uninstall_extension",
]
