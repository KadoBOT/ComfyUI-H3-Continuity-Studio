"""Lightweight pure-stdlib reader for h3_continuity/weights/manifest.json."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Callable, Iterable

_DEFAULT_WEIGHTS_DIR = Path(__file__).resolve().parent / "weights"
_MANIFEST_FILENAME = "manifest.json"
_SHA256_CACHE: dict[tuple[str, int, int], str] = {}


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

        local_sha256: str | None = None
        if file_path is not None:
            try:
                size_bytes = file_path.stat().st_size
                if expected_sha256:
                    sha256_verified = _file_sha256(file_path).lower() == expected_sha256.lower()
                elif storage == "external":
                    local_sha256 = _file_sha256(file_path)
            except OSError:
                available = False
                sha256_verified = False
                local_sha256 = None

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
            external_status = entry.get("external_status")
            if storage == "external" and available and not expected_sha256:
                external_status = "local_installed"
            record["external_status"] = external_status
        if local_sha256 is not None:
            record["local_sha256"] = local_sha256
        results.append(record)
    return results
