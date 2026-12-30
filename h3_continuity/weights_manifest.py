"""Lightweight pure-stdlib reader for h3_continuity/weights/manifest.json."""

from __future__ import annotations

import copy
import hashlib
import json
import os
import threading
from collections import OrderedDict
from pathlib import Path
from typing import Any, Callable, Iterable

DEFAULT_WEIGHTS_DIR = Path(__file__).resolve().parent / "weights"
_DEFAULT_WEIGHTS_DIR = DEFAULT_WEIGHTS_DIR
MANIFEST_FILENAME = "manifest.json"
SEAM_LORA_FILENAME = "h3_seam_continuity_lora_v1.safetensors"
SEAM_ADAPTER_FILENAME = "h3_seam_transition_adapter_v1.safetensors"
VAE_CALIBRATOR_FILENAME = "h3_vae_roundtrip_calibrator_v1.safetensors"

_KIND_ALIASES: dict[str, str] = {
    "seam_lora": "dit_lora",
}
DEFAULT_FILENAMES_BY_KIND: dict[str, str] = {
    "dit_lora": SEAM_LORA_FILENAME,
    "seam_lora": SEAM_LORA_FILENAME,
    "seam_adapter": SEAM_ADAPTER_FILENAME,
    "vae_calibrator": VAE_CALIBRATOR_FILENAME,
}

_SHA256_CACHE_MAX_ENTRIES = 128
_SHA256_CACHE_LOCK = threading.Lock()
_SHA256_CACHE: OrderedDict[tuple[str, int, int, int, int], str] = OrderedDict()

_MANIFEST_CACHE_MAX_ENTRIES = 32
_MANIFEST_CACHE_LOCK = threading.Lock()
_MANIFEST_CACHE: OrderedDict[tuple[str, int, int, int, int], dict[str, Any]] = OrderedDict()

_UNSET = object()


def file_stat_key(path: str | os.PathLike[str]) -> tuple[str, int | None, int | None, int | None, int | None]:
    """Build a 5-tuple cache key from resolved path and stat metadata, falling back on OSError.

    Includes ``st_ctime_ns`` and ``st_ino`` alongside ``st_mtime_ns`` and ``st_size`` so
    atomic same-size replacements that preserve mtime still invalidate in-memory caches.
    """
    try:
        st = os.stat(path)
        return (os.path.realpath(path), st.st_mtime_ns, st.st_ctime_ns, st.st_size, st.st_ino)
    except OSError:
        return (str(path), None, None, None, None)


def clear_caches() -> None:
    """Clear the in-memory SHA-256 and manifest caches in a thread-safe manner."""
    with _SHA256_CACHE_LOCK:
        _SHA256_CACHE.clear()
    with _MANIFEST_CACHE_LOCK:
        _MANIFEST_CACHE.clear()


def file_sha256(path: str | os.PathLike[str]) -> str:
    """Compute and cache the SHA-256 hex digest for ``path`` keyed by a 5-tuple stat signature."""
    src = Path(path)
    realpath = os.path.realpath(src)
    st = src.stat()
    cache_key = (realpath, st.st_mtime_ns, st.st_ctime_ns, st.st_size, st.st_ino)
    with _SHA256_CACHE_LOCK:
        cached = _SHA256_CACHE.get(cache_key)
        if cached is not None:
            _SHA256_CACHE.move_to_end(cache_key)
            return cached
    digest = hashlib.sha256()
    with src.open("rb") as handle:
        fst = os.fstat(handle.fileno())
        insert_key = (realpath, fst.st_mtime_ns, fst.st_ctime_ns, fst.st_size, fst.st_ino)
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    result = digest.hexdigest()
    with _SHA256_CACHE_LOCK:
        _SHA256_CACHE[insert_key] = result
        _SHA256_CACHE.move_to_end(insert_key)
        while len(_SHA256_CACHE) > _SHA256_CACHE_MAX_ENTRIES:
            _SHA256_CACHE.popitem(last=False)
    return result


def _file_sha256(path: str | os.PathLike[str]) -> str:
    return file_sha256(path)


def verify_file_sha256(path: Path | str, expected_sha256: str) -> str:
    """Verify ``path`` against ``expected_sha256`` using the 5-tuple stat-cached SHA-256 helper."""
    src = Path(path)
    expected = expected_sha256.strip().lower() if isinstance(expected_sha256, str) else ""
    if not expected:
        raise ValueError(f"No SHA-256 digest recorded in weights manifest for {src.name!r}")
    actual = file_sha256(src)
    if actual.lower() != expected:
        raise ValueError(
            f"SHA-256 mismatch for {src.name!r}: expected {expected_sha256}, got {actual}"
        )
    return actual


def _load_manifest_cached(manifest_path: Path) -> dict[str, Any]:
    """Load and parse a weights manifest JSON dict using a bounded 5-tuple stat-keyed cache."""
    if not manifest_path.is_file():
        raise FileNotFoundError(f"H3 weights manifest not found at {manifest_path}")
    realpath = os.path.realpath(manifest_path)
    st = manifest_path.stat()
    cache_key = (realpath, st.st_mtime_ns, st.st_ctime_ns, st.st_size, st.st_ino)
    with _MANIFEST_CACHE_LOCK:
        cached = _MANIFEST_CACHE.get(cache_key)
        if cached is not None:
            _MANIFEST_CACHE.move_to_end(cache_key)
            return cached
    with manifest_path.open("r", encoding="utf-8") as handle:
        fst = os.fstat(handle.fileno())
        insert_key = (realpath, fst.st_mtime_ns, fst.st_ctime_ns, fst.st_size, fst.st_ino)
        parsed = json.loads(handle.read())
    if not isinstance(parsed, dict):
        raise ValueError(f"H3 weights manifest at {manifest_path} must be a JSON object")
    with _MANIFEST_CACHE_LOCK:
        _MANIFEST_CACHE[insert_key] = parsed
        _MANIFEST_CACHE.move_to_end(insert_key)
        while len(_MANIFEST_CACHE) > _MANIFEST_CACHE_MAX_ENTRIES:
            _MANIFEST_CACHE.popitem(last=False)
    return parsed


def load_weights_manifest(
    path: str | os.PathLike[str] | None = None,
    *,
    weights_dir: str | os.PathLike[str] | None = None,
) -> dict[str, Any]:
    """Load the versioned weight manifest from ``h3_continuity/weights/manifest.json``."""
    if path is not None:
        src = Path(path)
    else:
        root = Path(weights_dir) if weights_dir is not None else DEFAULT_WEIGHTS_DIR
        src = root / MANIFEST_FILENAME
    return copy.deepcopy(_load_manifest_cached(src))


def load_manifest(path: Path | str | None = None) -> dict[str, Any]:
    """Load and parse the weights manifest JSON file (alias for ``load_weights_manifest``)."""
    return load_weights_manifest(path=path)


def resolve_bundled_weight(
    kind: str,
    *,
    weights_dir: str | os.PathLike[str] | None = None,
    fallback_filename: str | None = None,
    manifest: dict[str, Any] | None | object = _UNSET,
) -> tuple[str, Path, dict[str, Any] | None]:
    """Resolve ``(filename, path, manifest_entry)`` for a bundled continuity weight ``kind``.

    Uses the stat-keyed manifest cache when ``manifest`` is not explicitly provided, and falls
    back to ``fallback_filename`` (or the built-in default constant for ``kind``) when the
    manifest is absent or contains no bundled artifact for ``kind``.
    """
    root = Path(weights_dir) if weights_dir is not None else DEFAULT_WEIGHTS_DIR
    manifest_kind = _KIND_ALIASES.get(kind, kind)
    fallback = (
        fallback_filename
        if fallback_filename is not None
        else DEFAULT_FILENAMES_BY_KIND.get(kind, DEFAULT_FILENAMES_BY_KIND.get(manifest_kind, ""))
    )

    resolved_manifest: dict[str, Any] | None
    if manifest is _UNSET:
        try:
            resolved_manifest = _load_manifest_cached(root / MANIFEST_FILENAME)
        except (OSError, ValueError, TypeError):
            resolved_manifest = None
    elif isinstance(manifest, dict):
        resolved_manifest = manifest
    else:
        resolved_manifest = None

    artifacts = resolved_manifest.get("artifacts") if isinstance(resolved_manifest, dict) else None
    if isinstance(artifacts, dict):
        matches = [
            (fname, entry)
            for fname, entry in artifacts.items()
            if isinstance(entry, dict)
            and entry.get("kind") == manifest_kind
            and str(entry.get("storage") or "bundled") == "bundled"
        ]
        if matches:
            for fname, entry in matches:
                resolved_name = str(entry.get("filename") or fname)
                if fname == fallback or resolved_name == fallback:
                    return resolved_name, root / resolved_name, copy.deepcopy(entry)
            fname, entry = matches[0]
            resolved_name = str(entry.get("filename") or fname)
            return resolved_name, root / resolved_name, copy.deepcopy(entry)

    return fallback, root / fallback, None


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
    root = Path(weights_dir) if weights_dir is not None else DEFAULT_WEIGHTS_DIR
    manifest_path = root / MANIFEST_FILENAME
    try:
        manifest = _load_manifest_cached(manifest_path)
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
                measured_size = file_path.stat().st_size
                if expected_sha256:
                    sha256_verified = _file_sha256(file_path).lower() == expected_sha256.lower()
                elif storage == "external":
                    local_sha256 = _file_sha256(file_path)
                size_bytes = measured_size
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
