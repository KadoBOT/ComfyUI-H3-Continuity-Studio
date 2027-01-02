"""Lightweight pure-stdlib reader for h3_continuity/weights/manifest.json."""

from __future__ import annotations

import copy
import hashlib
import json
import os
import re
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

SHA256_HEX_RE = re.compile(r"\A[0-9a-fA-F]{64}\Z")
VALID_EXTERNAL_STATUS = frozenset({"published", "unpublished"})
_SHA256_CHUNK_SIZE = 1024 * 1024
_FILE_ATTRIBUTE_REPARSE_POINT = 0x400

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


def _sha256_stream(handle: Any) -> str:
    """Stream an open binary file handle in 1 MiB chunks and return its lowercase hex SHA-256."""
    digest = hashlib.sha256()
    while True:
        chunk = handle.read(_SHA256_CHUNK_SIZE)
        if not chunk:
            break
        digest.update(chunk)
    return digest.hexdigest()


def _is_link_or_junction(path: Path) -> bool:
    """Return True if ``path`` is a symlink or Windows NTFS junction/reparse point."""
    try:
        if path.is_symlink():
            return True
    except OSError:
        pass
    isjunction = getattr(os.path, "isjunction", None)
    if callable(isjunction):
        try:
            if isjunction(path):
                return True
        except OSError:
            pass
    try:
        st = os.lstat(path)
    except OSError:
        return False
    attrs = getattr(st, "st_file_attributes", 0)
    return bool(attrs & _FILE_ATTRIBUTE_REPARSE_POINT)


def sha256_file(path: str | os.PathLike[str], *, use_cache: bool = False) -> str:
    """Compute hex SHA-256 digest of ``path`` using 1 MiB streaming chunks.

    Performs a fresh uncached disk read by default (for CLI and packaging integrity tools).
    Pass ``use_cache=True`` to delegate to :func:`file_sha256` and reuse its 5-tuple stat cache.
    """
    if use_cache:
        return file_sha256(path)
    with Path(path).open("rb") as fh:
        return _sha256_stream(fh)


def _validate_bundled_weight_path(
    filename: str,
    *,
    weights_dir: str | Path,
    resolved_weights_dir: Path | None = None,
) -> Path:
    """Validate bundled relative filename, reject symlinks/junctions, and enforce weights_dir containment."""
    if not isinstance(filename, str) or not filename.strip():
        raise ValueError(f"Bundled artifact filename must be a non-empty relative path, got {filename!r}")
    if "\x00" in filename:
        raise ValueError(f"Bundled artifact filename must not contain NUL bytes, got {filename!r}")
    rel_fp = Path(filename)
    if (
        rel_fp.is_absolute()
        or filename.startswith(("/", "\\"))
        or bool(rel_fp.drive)
        or (len(filename) >= 2 and filename[1] == ":" and filename[0].isalpha())
    ):
        raise ValueError(f"Bundled artifact filename must be relative, got {filename!r}")

    w_dir = Path(weights_dir)
    fp = w_dir / rel_fp

    # Reject symlinks and Windows NTFS junctions on intermediate parents and leaf before is_file()
    cur = w_dir
    for part in rel_fp.parts:
        if part in ("", ".", ".."):
            cur = cur / part
            continue
        cur = cur / part
        if _is_link_or_junction(cur):
            raise ValueError(f"Bundled artifact must not be a symlink or junction: {cur}")
    if rel_fp.parts and rel_fp.parts[-1] not in (".", "..") and _is_link_or_junction(fp):
        raise ValueError(f"Bundled artifact must not be a symlink or junction: {fp}")

    # Always canonicalize both root and candidate (even when weights_dir does not exist)
    # before is_file() so traversal/escape raises ValueError rather than FileNotFoundError.
    root_for_canonical = resolved_weights_dir if resolved_weights_dir is not None else w_dir
    canon_root = os.path.normcase(os.path.realpath(root_for_canonical))
    canon_fp = os.path.normcase(os.path.realpath(fp))
    try:
        contained = os.path.commonpath([canon_root, canon_fp]) == canon_root
    except ValueError:
        contained = False
    if not contained:
        raise ValueError(f"Bundled artifact escapes weights_dir: {fp}")

    return fp


def verify_bundled_weight_entry(
    filename: str,
    entry: dict[str, Any],
    *,
    weights_dir: str | Path,
    resolved_weights_dir: Path | None = None,
) -> dict[str, Any]:
    """Verify a bundled weight file against its manifest entry (symlink/junction, containment, size, SHA-256)."""
    fp = _validate_bundled_weight_path(
        filename,
        weights_dir=weights_dir,
        resolved_weights_dir=resolved_weights_dir,
    )

    if not fp.is_file():
        raise FileNotFoundError(f"Bundled artifact missing on disk: {fp}")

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


def _stat_matches_open_file(
    before_key: tuple[str, int, int, int, int],
    after_key: tuple[str, int, int, int, int],
    fst: os.stat_result,
    st_after: os.stat_result,
) -> bool:
    """Confirm the open file descriptor still matches ``st_after`` without relying on ``fstat().st_ctime_ns``.

    On Windows (Python 3.12+), ``os.stat()`` and ``os.fstat()`` can disagree on ``st_ctime_ns``
    (ChangeTime vs CreationTime), so cache keys are built consistently from ``os.stat()`` while
    ``os.fstat()``'s ``st_size``/``st_mtime_ns``/``st_ino`` guard against TOCTOU replacement.
    """
    if fst.st_size != st_after.st_size or fst.st_mtime_ns != st_after.st_mtime_ns:
        return False
    if fst.st_ino and st_after.st_ino:
        return fst.st_ino == st_after.st_ino
    return before_key == after_key


def file_sha256(path: str | os.PathLike[str]) -> str:
    """Compute and cache the SHA-256 hex digest for ``path`` keyed by a 5-tuple stat signature."""
    src = Path(path)
    realpath = os.path.realpath(src)
    st = os.stat(realpath)
    cache_key = (realpath, st.st_mtime_ns, st.st_ctime_ns, st.st_size, st.st_ino)
    with _SHA256_CACHE_LOCK:
        cached = _SHA256_CACHE.get(cache_key)
        if cached is not None:
            _SHA256_CACHE.move_to_end(cache_key)
            return cached
    with open(realpath, "rb") as handle:
        fst = os.fstat(handle.fileno())
        result = _sha256_stream(handle)
    try:
        st_after = os.stat(realpath)
    except OSError:
        return result
    insert_key = (realpath, st_after.st_mtime_ns, st_after.st_ctime_ns, st_after.st_size, st_after.st_ino)
    if _stat_matches_open_file(cache_key, insert_key, fst, st_after):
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
    st = os.stat(realpath)
    cache_key = (realpath, st.st_mtime_ns, st.st_ctime_ns, st.st_size, st.st_ino)
    with _MANIFEST_CACHE_LOCK:
        cached = _MANIFEST_CACHE.get(cache_key)
        if cached is not None:
            _MANIFEST_CACHE.move_to_end(cache_key)
            return cached
    with open(realpath, "r", encoding="utf-8") as handle:
        fst = os.fstat(handle.fileno())
        parsed = json.loads(handle.read())
    if not isinstance(parsed, dict):
        raise ValueError(f"H3 weights manifest at {manifest_path} must be a JSON object")
    try:
        st_after = os.stat(realpath)
    except OSError:
        return parsed
    insert_key = (realpath, st_after.st_mtime_ns, st_after.st_ctime_ns, st_after.st_size, st_after.st_ino)
    if _stat_matches_open_file(cache_key, insert_key, fst, st_after):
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
        raw_recipe = entry.get("recipe")
        recipe = raw_recipe.strip() if isinstance(raw_recipe, str) and raw_recipe.strip() else None
        raw_download_url = entry.get("download_url")
        download_url = (
            raw_download_url.strip()
            if isinstance(raw_download_url, str) and raw_download_url.strip()
            else None
        )
        raw_storage_note = entry.get("storage_note")
        storage_note = (
            raw_storage_note.strip()
            if isinstance(raw_storage_note, str) and raw_storage_note.strip()
            else None
        )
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

        bundled_candidate: Path | None = None
        if storage == "external":
            available, file_path = _resolve_external_path(
                filename,
                installed_loras,
                lora_path_resolver,
            )
        else:
            try:
                bundled_candidate = _validate_bundled_weight_path(filename, weights_dir=root)
            except (OSError, ValueError, TypeError):
                bundled_candidate = None
            if bundled_candidate is not None and _safe_is_file(bundled_candidate):
                available = True
                file_path = bundled_candidate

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
        if recipe is not None:
            record["recipe"] = recipe
        if storage != "external" and entry.get("kind") == "dit_lora":
            installed_in_loras = False
            installed_sha256_verified = False
            if bundled_candidate is not None and ".." not in Path(filename.replace("\\", "/")).parts:
                installed_in_loras, installed_path = _resolve_external_path(
                    filename,
                    installed_loras,
                    lora_path_resolver,
                )
                if installed_in_loras and installed_path is not None and expected_sha256:
                    try:
                        installed_sha256_verified = _file_sha256(installed_path).lower() == expected_sha256.lower()
                    except OSError:
                        installed_sha256_verified = False
            record["installed_in_loras"] = installed_in_loras
            record["installed_sha256_verified"] = installed_sha256_verified
        if storage == "external" or "external_status" in entry:
            external_status = entry.get("external_status")
            if storage == "external" and available and not expected_sha256:
                external_status = "local_installed"
            record["external_status"] = external_status
        if storage == "external" or "download_url" in entry:
            record["download_url"] = download_url
        if storage_note is not None:
            record["storage_note"] = storage_note
        if local_sha256 is not None:
            record["local_sha256"] = local_sha256
        results.append(record)
    return results
