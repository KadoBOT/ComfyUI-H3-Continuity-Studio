"""Lightweight pure-stdlib reader for h3_continuity/weights/manifest.json."""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any, Callable, Iterable

_DEFAULT_WEIGHTS_DIR = Path(__file__).resolve().parent / "weights"
_MANIFEST_FILENAME = "manifest.json"
_SHA256_CACHE: dict[tuple[str, int, int], str] = {}
SHA256_HEX_RE = re.compile(r"^[0-9a-fA-F]{64}$")
VALID_EXTERNAL_STATUS = frozenset({"published", "unpublished"})


def sha256_file(path: str | Path) -> str:
    """Compute hex SHA-256 digest of a file using 1 MiB streaming chunks."""
    digest = hashlib.sha256()
    with Path(path).open("rb") as fh:
        while True:
            chunk = fh.read(1024 * 1024)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def verify_bundled_weight_entry(
    filename: str,
    entry: dict[str, Any],
    *,
    weights_dir: str | Path,
    resolved_weights_dir: Path | None = None,
) -> dict[str, Any]:
    """Verify a bundled weight file against its manifest entry (symlink, containment, size, SHA-256)."""
    w_dir = Path(weights_dir)
    fp = w_dir / filename
    if fp.is_symlink():
        raise ValueError(f"Bundled artifact must not be a symlink: {fp}")
    if not fp.is_file():
        raise FileNotFoundError(f"Bundled artifact missing on disk: {fp}")
    resolved_dir = resolved_weights_dir
    if resolved_dir is None and w_dir.exists():
        resolved_dir = w_dir.resolve()
    if resolved_dir is not None and not fp.resolve().is_relative_to(resolved_dir):
        raise ValueError(f"Bundled artifact escapes weights_dir: {fp}")

    actual_size = fp.stat().st_size
    expected_size = entry.get("size_bytes")
    if not isinstance(expected_size, int) or isinstance(expected_size, bool) or expected_size < 0:
        raise ValueError(f"Invalid size_bytes for bundled artifact {filename!r}: {expected_size!r}")
    if actual_size != expected_size:
        raise ValueError(f"Size mismatch for {filename}: expected {expected_size}, got {actual_size}")

    expected_sha = entry.get("sha256")
    if not isinstance(expected_sha, str) or not SHA256_HEX_RE.match(expected_sha):
        raise ValueError(f"Invalid sha256 for bundled artifact {filename!r}: {expected_sha!r}")
    actual_sha = sha256_file(fp)
    if actual_sha.lower() != expected_sha.lower():
        raise ValueError(f"SHA-256 mismatch for {filename}: expected {expected_sha}, got {actual_sha}")

    return {
        "ok": True,
        "filename": filename,
        "storage": "bundled",
        "status": "verified",
        "size_bytes": actual_size,
        "sha256": actual_sha,
        "path": str(fp),
    }


def verify_external_weight_entry(
    filename: str,
    entry: dict[str, Any],
    *,
    local_path: str | Path | None = None,
    external_dir: str | Path | None = None,
    recipe_rel: str | None = None,
    allow_unpublished: bool = False,
    strict_external: bool = False,
    default_unpublished: bool = False,
    require_manifest_hash_for_local: bool = False,
    raise_on_missing_published: bool = False,
) -> dict[str, Any]:
    """Verify an external weight manifest entry and optional local file, returning a structured status record."""
    raw_status = entry.get("external_status")
    ext_status = (raw_status or "unpublished") if default_unpublished and raw_status is None else raw_status
    if ext_status not in VALID_EXTERNAL_STATUS:
        raise ValueError(f"Unknown external_status {ext_status!r} for external artifact {filename!r}")

    expected_size = entry.get("size_bytes")
    expected_sha = entry.get("sha256")
    download_url = entry.get("download_url")

    if ext_status == "published":
        if not isinstance(expected_size, int) or isinstance(expected_size, bool) or expected_size <= 0:
            raise ValueError(
                f"Published external artifact {filename!r} requires positive integer size_bytes, got {expected_size!r}"
            )
        if not isinstance(expected_sha, str) or not SHA256_HEX_RE.match(expected_sha):
            raise ValueError(
                f"Published external artifact {filename!r} requires 64-char hex sha256, got {expected_sha!r}"
            )
        if not isinstance(download_url, str) or not download_url.strip():
            raise ValueError(f"Published external artifact {filename!r} requires a non-empty download_url")
    elif strict_external:
        raise ValueError(f"External artifact {filename!r} is unpublished (strict external verification enabled)")

    resolved_local = Path(local_path) if local_path is not None else None
    if resolved_local is not None and not resolved_local.is_file():
        resolved_local = None

    local_verified = False
    ok = True
    remediation: str | None = None
    status: str

    if resolved_local is not None:
        has_expected_sha = isinstance(expected_sha, str) and bool(expected_sha.strip())
        if require_manifest_hash_for_local or has_expected_sha:
            if require_manifest_hash_for_local or expected_size is not None:
                if not isinstance(expected_size, int) or isinstance(expected_size, bool) or expected_size <= 0:
                    raise ValueError(
                        f"Local external artifact {filename!r} cannot be verified: manifest size_bytes is missing"
                    )
                actual_size = resolved_local.stat().st_size
                if actual_size != expected_size:
                    raise ValueError(
                        f"Size mismatch for external artifact {filename}: expected {expected_size}, got {actual_size}"
                    )
            if not isinstance(expected_sha, str) or not SHA256_HEX_RE.match(expected_sha):
                raise ValueError(
                    f"Local external artifact {filename!r} cannot be verified: manifest sha256 is missing or invalid"
                )
            actual_sha = sha256_file(resolved_local)
            if actual_sha.lower() != expected_sha.lower():
                raise ValueError(
                    f"SHA-256 mismatch for external artifact {filename}: expected {expected_sha}, got {actual_sha}"
                )
            local_verified = True
            status = "verified_local"
        else:
            if resolved_local.stat().st_size <= 0:
                raise ValueError(f"Local external weight {filename!r} is empty at {resolved_local}")
            status = "local_unhashed"
    elif ext_status == "published":
        if external_dir is not None:
            missing_fp = Path(external_dir) / filename
            if raise_on_missing_published:
                raise FileNotFoundError(
                    f"Published external artifact {filename!r} missing from external_dir: {missing_fp}"
                )
            status = "missing_published"
            ok = False
            remediation = (
                f"Published external weight {filename!r} was not found in --external-dir {external_dir}. "
                f"Download it from {download_url} and place it at {missing_fp}."
            )
        else:
            status = "published_metadata_only"
    else:
        recipe_hint = recipe_rel or entry.get("recipe") or "configs/training/"
        remediation = (
            f"External weight {filename!r} is unpublished and was not found locally. "
            f"Train or package it from {recipe_hint} and pass --external-dir <dir> "
            "(or pass --allow-unpublished-external for metadata-only checks)."
        )
        if allow_unpublished:
            status = "unpublished_allowed"
        else:
            status = "missing_unpublished"
            ok = False

    record: dict[str, Any] = {
        "ok": ok,
        "filename": filename,
        "storage": "external",
        "external_status": ext_status,
        "local_verified": local_verified,
        "status": status,
    }
    if recipe_rel is not None:
        record["recipe"] = recipe_rel
    if download_url:
        record["download_url"] = download_url
    if resolved_local is not None:
        record["local_path"] = str(resolved_local)
    if remediation is not None:
        record["remediation"] = remediation
    return record


def load_manifest(path: Path | str | None = None) -> dict[str, Any]:
    """Load and parse the weights manifest JSON file."""
    src = Path(path) if path is not None else (_DEFAULT_WEIGHTS_DIR / _MANIFEST_FILENAME)
    if not src.is_file():
        raise FileNotFoundError(f"H3 weights manifest not found at {src}")
    data = json.loads(src.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"H3 weights manifest at {src} must be a JSON object")
    return data


def _file_sha256(path: Path) -> str:
    stat = path.stat()
    cache_key = (str(path.resolve()), stat.st_size, stat.st_mtime_ns)
    cached = _SHA256_CACHE.get(cache_key)
    if cached is not None:
        return cached
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    result = digest.hexdigest()
    _SHA256_CACHE[cache_key] = result
    return result


def verify_file_sha256(path: Path | str, expected_sha256: str) -> str:
    """Verify ``path`` against ``expected_sha256`` using the stat-cached SHA-256 helper."""
    src = Path(path)
    expected = expected_sha256.strip().lower() if isinstance(expected_sha256, str) else ""
    if not expected:
        raise ValueError(f"No SHA-256 digest recorded in weights manifest for {src.name!r}")
    actual = _file_sha256(src)
    if actual.lower() != expected:
        raise ValueError(
            f"SHA-256 mismatch for {src.name!r}: expected {expected_sha256}, got {actual}"
        )
    return actual


def _safe_is_file(path: Path) -> bool:
    try:
        return path.is_file()
    except (OSError, ValueError):
        return False


def _resolve_external_path(
    filename: str,
    installed_loras: Iterable[str] | None,
    lora_path_resolver: Callable[[str], str | None] | None,
) -> tuple[bool, Path | None]:
    matched_name: str | None = None
    for item in installed_loras or ():
        normalized = str(item).replace("\\", "/")
        if normalized == filename or Path(normalized).name == filename:
            matched_name = str(item)
            break
    if lora_path_resolver is not None:
        for candidate in (matched_name, filename):
            if not candidate:
                continue
            try:
                resolved = lora_path_resolver(candidate)
            except Exception:
                resolved = None
            if resolved:
                try:
                    candidate_path = Path(resolved)
                except (OSError, ValueError, TypeError):
                    continue
                if _safe_is_file(candidate_path):
                    return True, candidate_path
    return matched_name is not None, None


def list_continuity_weights(
    *,
    weights_dir: Path | str | None = None,
    installed_loras: Iterable[str] | None = None,
    lora_path_resolver: Callable[[str], str | None] | None = None,
) -> list[dict[str, Any]]:
    """Return manifest metadata and on-disk availability for bundled and external H3 continuity weights."""
    root = Path(weights_dir) if weights_dir is not None else _DEFAULT_WEIGHTS_DIR
    manifest_path = root / "manifest.json"
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return []
    if not isinstance(manifest, dict):
        return []
    artifacts = manifest.get("artifacts")
    if not isinstance(artifacts, dict):
        return []

    results: list[dict[str, Any]] = []
    for key, entry in artifacts.items():
        if not isinstance(entry, dict):
            continue
        filename = str(entry.get("filename") or key)
        storage = str(entry.get("storage") or "bundled")
        raw_sha256 = entry.get("sha256")
        expected_sha256 = raw_sha256.strip() if isinstance(raw_sha256, str) and raw_sha256.strip() else None
        raw_compatible = entry.get("compatible_nodes")
        compatible_nodes = (
            [item for item in raw_compatible if isinstance(item, str)]
            if isinstance(raw_compatible, list)
            else []
        )
        size_bytes = entry.get("size_bytes")
        available = False
        sha256_verified = False
        file_path: Path | None = None

        if storage == "external":
            available, file_path = _resolve_external_path(
                filename,
                installed_loras,
                lora_path_resolver,
            )
        else:
            try:
                candidate = root / filename
            except (OSError, ValueError, TypeError):
                candidate = None
            if candidate is not None and _safe_is_file(candidate):
                available = True
                file_path = candidate

        if file_path is not None:
            try:
                size_bytes = file_path.stat().st_size
                if expected_sha256:
                    sha256_verified = _file_sha256(file_path).lower() == expected_sha256.lower()
            except OSError:
                available = False
                sha256_verified = False

        record: dict[str, Any] = {
            "filename": filename,
            "kind": entry.get("kind"),
            "version": entry.get("version"),
            "storage": storage,
            "compatible_nodes": compatible_nodes,
            "available": available,
            "size_bytes": size_bytes,
            "sha256": expected_sha256,
            "sha256_verified": sha256_verified,
        }
        if storage == "external" or "external_status" in entry:
            record["external_status"] = entry.get("external_status")
        results.append(record)
    return results
