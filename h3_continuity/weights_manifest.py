"""Lightweight pure-stdlib reader for h3_continuity/weights/manifest.json."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Callable, Iterable

_DEFAULT_WEIGHTS_DIR = Path(__file__).resolve().parent / "weights"
_SHA256_CACHE: dict[tuple[str, int, int], str] = {}


def _file_sha256(path: Path) -> str:
    stat = path.stat()
    cache_key = (str(path), stat.st_size, stat.st_mtime_ns)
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
                candidate_path = Path(resolved)
                if candidate_path.is_file():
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
    artifacts = manifest.get("artifacts")
    if not isinstance(artifacts, dict):
        return []

    results: list[dict[str, Any]] = []
    for key, entry in artifacts.items():
        if not isinstance(entry, dict):
            continue
        filename = str(entry.get("filename") or key)
        storage = str(entry.get("storage") or "bundled")
        expected_sha256 = entry.get("sha256")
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
            candidate = root / filename
            if candidate.is_file():
                available = True
                file_path = candidate

        if file_path is not None:
            try:
                size_bytes = file_path.stat().st_size
                if isinstance(expected_sha256, str) and expected_sha256:
                    sha256_verified = _file_sha256(file_path).lower() == expected_sha256.lower()
            except OSError:
                available = False
                sha256_verified = False

        record: dict[str, Any] = {
            "filename": filename,
            "kind": entry.get("kind"),
            "version": entry.get("version"),
            "storage": storage,
            "compatible_nodes": list(entry.get("compatible_nodes") or []),
            "available": available,
            "size_bytes": size_bytes,
            "sha256": expected_sha256,
            "sha256_verified": sha256_verified,
        }
        if storage == "external" or "external_status" in entry:
            record["external_status"] = entry.get("external_status")
        results.append(record)
    return results
