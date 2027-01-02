"""Self-contained `.h3c-archive.zip` project export and restore engine.

Pure Python standard-library implementation (no torch/av imports) so it can stream
multi-gigabyte media bundles with O(1) RAM and be unit-tested offline.
"""

from __future__ import annotations

import copy
import dataclasses
import datetime
import hashlib
import json
import ntpath
import os
import posixpath
import re
import shutil
import stat
import struct
import tempfile
import threading
import time
import uuid
import zipfile
from typing import Any, Callable

ARCHIVE_FORMAT = "h3c-project-archive"
ARCHIVE_VERSION = 1
ARCHIVE_MANIFEST = "archive_manifest.json"
PROJECT_JSON = "project.json"
_CHUNK_SIZE = 1024 * 1024  # 1 MiB streaming buffer
_MAX_METADATA_JSON_BYTES = 64 * 1024 * 1024  # 64 MiB cap for manifest/project JSON
_MAX_SAFETENSORS_HEADER_BYTES = 16 * 1024 * 1024  # 16 MiB cap for safetensors JSON header
_RETRYABLE_WINERRORS = frozenset({5, 32, 33})
MAX_ARCHIVE_ENTRIES = 10_000
MAX_ARCHIVE_UNCOMPRESSED_BYTES = 50 * 1024 * 1024 * 1024  # 50 GiB cumulative uncompressed cap
ARCHIVE_MAX_BYTES = 50 * 1024 * 1024 * 1024  # 50 GiB multipart upload cap

# Already-compressed or large binary media formats stored without re-compression
# to keep CPU usage and export latency low.
_STORED_EXTENSIONS = frozenset(
    {
        ".mp4",
        ".mov",
        ".m4v",
        ".mkv",
        ".webm",
        ".png",
        ".jpg",
        ".jpeg",
        ".webp",
        ".gif",
        ".mp3",
        ".aac",
        ".m4a",
        ".ogg",
        ".opus",
        ".flac",
        ".zip",
        ".safetensors",
    }
)

_FILENAME_FORBIDDEN = re.compile(r"[\\/:\x00]")
_PREVIEW_FILENAME_RE = re.compile(r"[A-Za-z0-9_-]+\.png")
_SAFE_STEM_RE = re.compile(r"[^A-Za-z0-9_-]+")
_SHA256_RE = re.compile(r"^[0-9a-fA-F]{64}$")


def _validate_sha256(value: Any, label: str) -> str:
    if not isinstance(value, str) or not _SHA256_RE.fullmatch(value):
        raise ValueError(f"Archive entry {label!r} is missing a valid SHA-256 checksum.")
    return value.lower()


def _check_cancelled(cancel_event: threading.Event | None, action: str) -> None:
    if cancel_event is not None and cancel_event.is_set():
        raise RuntimeError(f"Project archive {action} cancelled.")


def _compression_for(name: str) -> int:
    ext = os.path.splitext(name)[1].lower()
    if ext in _STORED_EXTENSIONS:
        return zipfile.ZIP_STORED
    return zipfile.ZIP_DEFLATED


def _is_within_directory(root: str, target: str, folder_paths_mod=None) -> bool:
    real_root = os.path.realpath(root)
    real_target = os.path.realpath(target)
    if folder_paths_mod is not None and hasattr(folder_paths_mod, "is_within_directory"):
        try:
            if not folder_paths_mod.is_within_directory(real_root, real_target):
                return False
        except Exception:
            return False
    try:
        return os.path.commonpath([real_root, real_target]) == real_root
    except ValueError:
        return False


def _normalize_subfolder(subfolder: str) -> str:
    if not isinstance(subfolder, str):
        return ""
    cleaned = subfolder.replace("\\", "/").strip("/")
    if not cleaned:
        return ""
    parts = [p for p in cleaned.split("/") if p]
    for part in parts:
        if part in (".", "..") or "\x00" in part or ":" in part:
            raise ValueError(f"Invalid asset subfolder: {subfolder!r}")
    return "/".join(parts)


def _is_file_descriptor(value: Any) -> bool:
    if not isinstance(value, dict):
        return False
    ftype = value.get("type")
    fname = value.get("filename")
    sub = value.get("subfolder", "")
    if ftype not in ("input", "output", "temp"):
        return False
    if not isinstance(fname, str) or fname in ("", ".", "..") or _FILENAME_FORBIDDEN.search(fname):
        return False
    if not isinstance(sub, str) or "\x00" in sub:
        return False
    return True


def _descriptor_key(desc: dict[str, Any]) -> tuple[str, str, str]:
    return (
        str(desc["type"]),
        _normalize_subfolder(desc.get("subfolder", "")),
        str(desc["filename"]),
    )


def _is_sequence_descriptor(desc: dict[str, Any], sequence_name: str) -> bool:
    if desc.get("type") != "output" or not sequence_name:
        return False
    sub = _normalize_subfolder(desc.get("subfolder", ""))
    prefix = f"h3_sequences/{sequence_name}"
    return sub == prefix or sub.startswith(prefix + "/")


def _collect_descriptors(obj: Any, found: list[dict[str, Any]]) -> None:
    if isinstance(obj, dict):
        if _is_file_descriptor(obj):
            found.append(obj)
        for val in obj.values():
            _collect_descriptors(val, found)
    elif isinstance(obj, list):
        for item in obj:
            _collect_descriptors(item, found)


def _rewrite_descriptors(
    obj: Any,
    asset_remap: dict[tuple[str, str, str], dict[str, str]],
    old_seq: str,
    new_seq: str,
) -> None:
    if isinstance(obj, dict):
        if _is_file_descriptor(obj):
            if old_seq and new_seq and old_seq != new_seq and _is_sequence_descriptor(obj, old_seq):
                sub = _normalize_subfolder(obj.get("subfolder", ""))
                old_prefix = f"h3_sequences/{old_seq}"
                suffix = sub[len(old_prefix):]
                obj["subfolder"] = f"h3_sequences/{new_seq}{suffix}"
            else:
                try:
                    key = _descriptor_key(obj)
                except ValueError:
                    key = None
                if key is not None and key in asset_remap:
                    mapped = asset_remap[key]
                    obj["type"] = mapped["type"]
                    obj["subfolder"] = mapped["subfolder"]
                    obj["filename"] = mapped["filename"]
        for val in obj.values():
            _rewrite_descriptors(val, asset_remap, old_seq, new_seq)
    elif isinstance(obj, list):
        for item in obj:
            _rewrite_descriptors(item, asset_remap, old_seq, new_seq)


def _write_bytes_to_zip(zf: zipfile.ZipFile, arcname: str, data: bytes, *, compress_type: int) -> dict[str, Any]:
    zi = zipfile.ZipInfo(arcname)
    zi.compress_type = compress_type
    zf.writestr(zi, data, compress_type=compress_type)
    return {
        "size": len(data),
        "sha256": hashlib.sha256(data).hexdigest(),
    }


def _stream_file_to_zip(
    zf: zipfile.ZipFile,
    src_path: str,
    arcname: str,
    *,
    cancel_event: threading.Event | None = None,
) -> dict[str, Any]:
    compress_type = _compression_for(arcname)
    zi = zipfile.ZipInfo.from_file(src_path, arcname)
    zi.compress_type = compress_type
    hasher = hashlib.sha256()
    total = 0
    with open(src_path, "rb") as src, zf.open(zi, "w") as dst:
        while True:
            _check_cancelled(cancel_event, "export")
            chunk = src.read(_CHUNK_SIZE)
            if not chunk:
                break
            hasher.update(chunk)
            dst.write(chunk)
            total += len(chunk)
    return {"size": total, "sha256": hasher.hexdigest()}


def _replace_with_retry(src: str, dst: str, *, attempts: int = 6, base_delay: float = 0.015) -> None:
    """Atomically replace `dst` with `src`, retrying transient Windows sharing-violation errors."""
    for attempt in range(attempts):
        try:
            os.replace(src, dst)
            return
        except OSError as exc:
            retryable = isinstance(exc, PermissionError) or getattr(exc, "winerror", None) in _RETRYABLE_WINERRORS
            if not retryable or attempt + 1 >= attempts:
                raise
            time.sleep(base_delay * (2 ** attempt))


def _atomic_write_json(path: str, data: Any) -> None:
    """Atomically write JSON `data` to `path` via a sibling temp file."""
    dst_abs = os.path.abspath(path)
    parent = os.path.dirname(dst_abs)
    os.makedirs(parent, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(dir=parent, prefix=f".{os.path.basename(dst_abs)}.", suffix=".tmp")
    try:
        handle = os.fdopen(fd, "w", encoding="utf-8")
        fd = None
        with handle:
            json.dump(data, handle, ensure_ascii=False, indent=2)
            handle.flush()
            try:
                os.fsync(handle.fileno())
            except OSError:
                pass
        _replace_with_retry(tmp_path, dst_abs)
        tmp_path = None
    finally:
        if fd is not None:
            try:
                os.close(fd)
            except OSError:
                pass
        if tmp_path and os.path.lexists(tmp_path):
            try:
                os.unlink(tmp_path)
            except OSError:
                pass


def _collect_timeline_source_takes(timeline: Any) -> set[str]:
    """Collect immutable `created` IDs referenced via box.source_take, box.audio_source_take, box.freeze.source_take, and patch.source_take."""
    out: set[str] = set()
    if not isinstance(timeline, dict):
        return out
    boxes = timeline.get("boxes")
    if not isinstance(boxes, list):
        return out
    for box in boxes:
        if not isinstance(box, dict):
            continue
        source_take = box.get("source_take")
        if isinstance(source_take, str) and source_take.strip():
            out.add(source_take.strip())
        audio_source_take = box.get("audio_source_take")
        if isinstance(audio_source_take, str) and audio_source_take.strip():
            out.add(audio_source_take.strip())
        freeze = box.get("freeze")
        if isinstance(freeze, dict):
            f_take = freeze.get("source_take")
            if isinstance(f_take, str) and f_take.strip():
                out.add(f_take.strip())
        box_patches = box.get("patches")
        if isinstance(box_patches, list):
            for patch in box_patches:
                if not isinstance(patch, dict):
                    continue
                p_take = patch.get("source_take")
                if isinstance(p_take, str) and p_take.strip():
                    out.add(p_take.strip())
    return out


def _read_safetensors_h3c_entry(path: str) -> dict[str, Any] | None:
    """Pure-stdlib safetensors header reader extracting `__metadata__.h3c` without torch or safetensors."""
    try:
        with open(path, "rb") as stream:
            head = stream.read(8)
            if len(head) != 8:
                return None
            header_len = struct.unpack("<Q", head)[0]
            if header_len <= 0 or header_len > _MAX_SAFETENSORS_HEADER_BYTES:
                return None
            raw_header = stream.read(header_len)
            if len(raw_header) != header_len:
                return None
            header = json.loads(raw_header.decode("utf-8"))
        meta = header.get("__metadata__") if isinstance(header, dict) else None
        raw = meta.get("h3c") if isinstance(meta, dict) else None
        parsed = json.loads(raw) if isinstance(raw, str) else None
        return parsed if isinstance(parsed, dict) else None
    except (OSError, ValueError, TypeError, UnicodeDecodeError, struct.error):
        return None


def _rewrite_safetensors_h3c_entry(
    path: str,
    entry: dict[str, Any],
    *,
    cancel_event: threading.Event | None = None,
) -> bool:
    """Atomically rewrite `__metadata__.h3c` in a `.safetensors` file using O(1) RAM streaming I/O."""
    dst_abs = os.path.abspath(path)
    parent = os.path.dirname(dst_abs)
    tmp_path: str | None = None
    try:
        with open(dst_abs, "rb") as src:
            head = src.read(8)
            if len(head) != 8:
                return False
            header_len = struct.unpack("<Q", head)[0]
            if header_len <= 0 or header_len > _MAX_SAFETENSORS_HEADER_BYTES:
                return False
            raw_header = src.read(header_len)
            if len(raw_header) != header_len:
                return False
            header = json.loads(raw_header.decode("utf-8"))
            if not isinstance(header, dict):
                return False
            meta = header.get("__metadata__")
            if not isinstance(meta, dict):
                meta = {}
                header["__metadata__"] = meta
            meta["h3c"] = json.dumps(entry, ensure_ascii=False)
            new_header_bytes = json.dumps(header, ensure_ascii=False, separators=(",", ":")).encode("utf-8")

            fd, tmp_path = tempfile.mkstemp(dir=parent, prefix=f".{os.path.basename(dst_abs)}.", suffix=".tmp")
            try:
                dst = os.fdopen(fd, "wb")
                fd = None
            except BaseException:
                if fd is not None:
                    try:
                        os.close(fd)
                    except OSError:
                        pass
                raise
            with dst:
                dst.write(struct.pack("<Q", len(new_header_bytes)))
                dst.write(new_header_bytes)
                while True:
                    _check_cancelled(cancel_event, "import")
                    chunk = src.read(_CHUNK_SIZE)
                    if not chunk:
                        break
                    dst.write(chunk)
                dst.flush()
                try:
                    os.fsync(dst.fileno())
                except OSError:
                    pass
        _replace_with_retry(tmp_path, dst_abs)
        tmp_path = None
        return True
    except (OSError, ValueError, TypeError, UnicodeDecodeError, struct.error):
        return False
    finally:
        if tmp_path and os.path.lexists(tmp_path):
            try:
                os.unlink(tmp_path)
            except OSError:
                pass


def _normalize_created_id(value: Any) -> str | None:
    if isinstance(value, str):
        stripped = value.strip()
        return stripped or None
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return str(value)
    return None


def _collect_active_manifest_created_ids(seq_folder: str, *, folder_paths_mod=None) -> set[str]:
    """Return `created` IDs present in active manifest.json sections (`segments`, `patches`, `layers`)."""
    found: set[str] = set()
    real_seq = os.path.realpath(seq_folder)
    manifest_path = os.path.join(seq_folder, "manifest.json")
    if os.path.islink(manifest_path) or not os.path.isfile(manifest_path):
        return found
    if not _is_within_directory(real_seq, manifest_path, folder_paths_mod):
        return found
    try:
        with open(manifest_path, "r", encoding="utf-8") as mf:
            manifest = json.load(mf)
    except (OSError, ValueError, UnicodeDecodeError):
        return found
    if not isinstance(manifest, dict):
        return found
    for section in ("segments", "patches", "layers"):
        items = manifest.get(section)
        if not isinstance(items, list):
            continue
        for entry in items:
            if isinstance(entry, dict):
                cid = _normalize_created_id(entry.get("created"))
                if cid:
                    found.add(cid)
    return found


def _scan_archived_take_folders(seq_folder: str, *, folder_paths_mod=None) -> dict[str, set[str]]:
    """Map archived take `created` IDs to their relative `takes/<folder>` paths using pure-stdlib header reads."""
    by_created: dict[str, set[str]] = {}
    real_seq = os.path.realpath(seq_folder)
    takes_root = os.path.join(seq_folder, "takes")
    if os.path.islink(takes_root) or not os.path.isdir(takes_root):
        return by_created
    if not _is_within_directory(real_seq, takes_root, folder_paths_mod):
        return by_created
    try:
        subdirs = sorted(os.listdir(takes_root))
    except OSError:
        return by_created
    for dname in subdirs:
        subdir_path = os.path.join(takes_root, dname)
        if os.path.islink(subdir_path) or not os.path.isdir(subdir_path):
            continue
        if not _is_within_directory(real_seq, subdir_path, folder_paths_mod):
            continue
        rel_folder = f"takes/{dname}"
        try:
            fnames = sorted(os.listdir(subdir_path))
        except OSError:
            continue
        found_in_dir = False
        for fname in fnames:
            if not fname.endswith(".safetensors"):
                continue
            fpath = os.path.join(subdir_path, fname)
            if os.path.islink(fpath) or not os.path.isfile(fpath):
                continue
            if not _is_within_directory(real_seq, fpath, folder_paths_mod):
                continue
            entry = _read_safetensors_h3c_entry(fpath)
            cid = _normalize_created_id(entry.get("created")) if isinstance(entry, dict) else None
            if cid:
                by_created.setdefault(cid, set()).add(rel_folder)
                found_in_dir = True
        if not found_in_dir:
            for fname in fnames:
                if not fname.endswith(".json"):
                    continue
                fpath = os.path.join(subdir_path, fname)
                if os.path.islink(fpath) or not os.path.isfile(fpath):
                    continue
                if not _is_within_directory(real_seq, fpath, folder_paths_mod):
                    continue
                try:
                    with open(fpath, "r", encoding="utf-8") as jf:
                        sidecar = json.load(jf)
                except (OSError, ValueError, UnicodeDecodeError):
                    continue
                cid = _normalize_created_id(sidecar.get("created")) if isinstance(sidecar, dict) else None
                if cid:
                    by_created.setdefault(cid, set()).add(rel_folder)
    return by_created


def _filter_manifest_takes(raw_bytes: bytes, *, kept_folders: set[str] | None = None) -> bytes:
    """When archived takes are excluded, prune unbundled takes/ entries from manifest.json without altering active segments."""
    try:
        manifest = json.loads(raw_bytes.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return raw_bytes
    if not isinstance(manifest, dict):
        return raw_bytes
    kept = {f.replace("\\", "/").strip("/") for f in (kept_folders or ())}
    takes_list = manifest.get("takes")
    if isinstance(takes_list, list):
        manifest["takes"] = [
            entry
            for entry in takes_list
            if not (
                isinstance(entry, dict)
                and isinstance(entry.get("folder"), str)
                and entry["folder"].replace("\\", "/").strip("/").startswith("takes/")
                and entry["folder"].replace("\\", "/").strip("/") not in kept
            )
        ]
    return json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8")


def _validate_zip_member_name(name: str) -> str:
    if not isinstance(name, str) or not name or "\x00" in name:
        raise ValueError(f"Invalid archive entry path: {name!r}")
    if (
        "\\" in name
        or "//" in name
        or ":" in name
        or name.startswith("/")
        or ntpath.isabs(name)
        or bool(ntpath.splitdrive(name)[0])
    ):
        raise ValueError(f"Unsafe archive entry path: {name!r}")
    normalized = posixpath.normpath(name)
    if normalized in (".", "..") or normalized.startswith("../") or normalized.startswith("/"):
        raise ValueError(f"Path traversal in archive entry: {name!r}")
    parts = [p for p in name.rstrip("/").split("/") if p]
    if any(part in (".", "..") for part in parts):
        raise ValueError(f"Path traversal in archive entry: {name!r}")
    return name


def _is_zip_symlink(info: zipfile.ZipInfo) -> bool:
    mode = info.external_attr >> 16
    return stat.S_ISLNK(mode)


def _validate_archive_zip(zf: zipfile.ZipFile) -> None:
    infos = zf.infolist()
    if len(infos) > MAX_ARCHIVE_ENTRIES:
        raise ValueError(f"Archive exceeds maximum entry count ({MAX_ARCHIVE_ENTRIES}).")
    seen: set[str] = set()
    total_declared_bytes = 0
    for info in infos:
        if _is_zip_symlink(info):
            raise ValueError(f"Archive contains forbidden symlink entry: {info.filename!r}")
        name = _validate_zip_member_name(info.filename)
        norm_key = os.path.normcase(name).lower()
        if norm_key in seen:
            raise ValueError(f"Archive contains duplicate or case-colliding entry: {name!r}")
        seen.add(norm_key)
        if info.file_size < 0:
            raise ValueError(f"Archive entry has invalid size: {name!r}")
        total_declared_bytes += info.file_size
        if total_declared_bytes > MAX_ARCHIVE_UNCOMPRESSED_BYTES:
            raise ValueError("Archive exceeds maximum uncompressed size limit.")
        if name in (ARCHIVE_MANIFEST, PROJECT_JSON):
            continue
        if name.startswith("sequence/") or name.startswith("assets/"):
            continue
        raise ValueError(f"Archive contains unexpected top-level entry: {name!r}")


def _read_zip_json(
    zf: zipfile.ZipFile,
    name: str,
    *,
    expected_sha256: str | None = None,
    remaining_bytes: int | None = None,
) -> tuple[dict[str, Any], int]:
    try:
        info = zf.getinfo(name)
    except KeyError as exc:
        raise ValueError(f"Archive is missing required {name}.") from exc
    if info.is_dir():
        raise ValueError(f"Archive entry {name} must be a file.")
    if info.file_size > _MAX_METADATA_JSON_BYTES:
        raise ValueError(f"Archive entry {name} exceeds metadata size limit.")
    if remaining_bytes is not None and info.file_size > remaining_bytes:
        raise ValueError("Archive exceeds maximum uncompressed size limit.")
    expected = _validate_sha256(expected_sha256, name) if expected_sha256 is not None else None
    chunks = []
    hasher = hashlib.sha256()
    total = 0
    with zf.open(info, "r") as handle:
        while True:
            chunk = handle.read(65536)
            if not chunk:
                break
            total += len(chunk)
            if total > _MAX_METADATA_JSON_BYTES:
                raise ValueError(f"Archive entry {name} exceeds metadata size limit.")
            if remaining_bytes is not None and total > remaining_bytes:
                raise ValueError("Archive exceeds maximum uncompressed size limit.")
            hasher.update(chunk)
            chunks.append(chunk)
    if expected is not None and hasher.hexdigest() != expected:
        raise ValueError(f"Checksum mismatch while restoring {name!r}.")
    try:
        data = json.loads(b"".join(chunks).decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as exc:
        raise ValueError(f"Archive entry {name} is not valid JSON.") from exc
    if not isinstance(data, dict):
        raise ValueError(f"Archive entry {name} must be a JSON object.")
    return data, total


def _stream_zip_member_to_file(
    zf: zipfile.ZipFile,
    info: zipfile.ZipInfo,
    target_path: str,
    *,
    expected_sha256: str,
    remaining_bytes: int | None = None,
    cancel_event: threading.Event | None = None,
) -> dict[str, Any]:
    expected = _validate_sha256(expected_sha256, info.filename)
    os.makedirs(os.path.dirname(target_path), exist_ok=True)
    hasher = hashlib.sha256()
    total = 0
    try:
        with zf.open(info, "r") as src, open(target_path, "wb") as dst:
            while True:
                _check_cancelled(cancel_event, "import")
                chunk = src.read(_CHUNK_SIZE)
                if not chunk:
                    break
                total += len(chunk)
                if remaining_bytes is not None and total > remaining_bytes:
                    raise ValueError("Archive exceeds maximum uncompressed size limit.")
                hasher.update(chunk)
                dst.write(chunk)
        digest = hasher.hexdigest()
        if digest != expected:
            raise ValueError(f"Checksum mismatch while restoring {info.filename!r}.")
        return {"size": total, "sha256": digest}
    except BaseException:
        try:
            if os.path.lexists(target_path) and not os.path.isdir(target_path):
                os.unlink(target_path)
        except OSError:
            pass
        raise


def _file_sha256(path: str) -> str:
    hasher = hashlib.sha256()
    with open(path, "rb") as handle:
        while True:
            chunk = handle.read(_CHUNK_SIZE)
            if not chunk:
                break
            hasher.update(chunk)
    return hasher.hexdigest()


def _strip_previous_import_prefix(subfolder: str) -> str:
    norm = _normalize_subfolder(subfolder)
    parts = norm.split("/") if norm else []
    if len(parts) >= 2 and parts[0] == "h3c_imports":
        return "/".join(parts[2:])
    return norm


def export_archive_to_path(
    project_payload: dict[str, Any],
    seq_folder: str | None,
    output_path: str,
    *,
    folder_paths_mod,
    include_archived_takes: bool = False,
    project_folder: str | None = None,
    cancel_event: threading.Event | None = None,
) -> dict[str, Any]:
    """Write a self-contained `.h3c-archive.zip` to `output_path` using streaming I/O."""
    _check_cancelled(cancel_event, "export")
    payload = copy.deepcopy(project_payload)
    meta = payload.setdefault("metadata", {})
    if project_folder and not meta.get("folder"):
        meta["folder"] = project_folder
    seq_name = str(meta.get("sequence") or "timeline")

    sequence_entries: list[dict[str, Any]] = []
    asset_entries: list[dict[str, Any]] = []
    missing_assets: list[dict[str, Any]] = []
    missing_takes: list[str] = []

    # Resolve active timeline take references for selective dependency closure and dangling take detection.
    active_take_ids = _collect_timeline_source_takes(payload.get("timeline"))
    active_manifest_created: set[str] = set()
    archived_takes_by_created: dict[str, set[str]] = {}
    if seq_folder and os.path.isdir(seq_folder):
        active_manifest_created = _collect_active_manifest_created_ids(seq_folder, folder_paths_mod=folder_paths_mod)
        archived_takes_by_created = _scan_archived_take_folders(seq_folder, folder_paths_mod=folder_paths_mod)

    required_take_folders: set[str] = set()
    for created_id in sorted(active_take_ids):
        if created_id in active_manifest_created:
            continue
        matched_folders = archived_takes_by_created.get(created_id)
        if matched_folders:
            required_take_folders.update(matched_folders)
        else:
            missing_takes.append(created_id)
            missing_assets.append({"type": "take", "created": created_id})

    os.makedirs(os.path.dirname(os.path.abspath(output_path)), exist_ok=True)
    with zipfile.ZipFile(output_path, mode="w", allowZip64=True) as zf:
        project_bytes = json.dumps(payload, ensure_ascii=False, allow_nan=False, indent=2).encode("utf-8")
        project_info = _write_bytes_to_zip(zf, PROJECT_JSON, project_bytes, compress_type=zipfile.ZIP_DEFLATED)

        # 1. Stream sequence folder files (excluding .latent_cache, .proxies, and unreferenced takes/ unless include_archived_takes=True).
        if seq_folder and os.path.isdir(seq_folder):
            real_seq_folder = os.path.realpath(seq_folder)
            for dirpath, dirnames, filenames in os.walk(seq_folder, followlinks=False):
                # Filter directories in-place so os.walk never descends into excluded trees.
                rel_dir = os.path.relpath(dirpath, seq_folder).replace("\\", "/")
                kept_dirs = []
                for dname in sorted(dirnames):
                    full_d = os.path.join(dirpath, dname)
                    if os.path.islink(full_d):
                        continue
                    if dname in (".latent_cache", ".proxies"):
                        continue
                    if not include_archived_takes:
                        if rel_dir == "." and dname == "takes":
                            if not required_take_folders:
                                continue
                        elif rel_dir == "takes" and f"takes/{dname}" not in required_take_folders:
                            continue
                    kept_dirs.append(dname)
                dirnames[:] = kept_dirs

                if not include_archived_takes and rel_dir == "takes":
                    continue

                for fname in sorted(filenames):
                    _check_cancelled(cancel_event, "export")
                    full_path = os.path.join(dirpath, fname)
                    if os.path.islink(full_path) or not os.path.isfile(full_path):
                        continue
                    if not _is_within_directory(real_seq_folder, full_path, folder_paths_mod):
                        continue
                    rel_path = os.path.relpath(full_path, seq_folder).replace("\\", "/")
                    arcname = f"sequence/{rel_path}"
                    if rel_path == "manifest.json" and not include_archived_takes:
                        with open(full_path, "rb") as mf:
                            filtered = _filter_manifest_takes(mf.read(), kept_folders=required_take_folders)
                        stats = _write_bytes_to_zip(zf, arcname, filtered, compress_type=zipfile.ZIP_DEFLATED)
                    else:
                        stats = _stream_file_to_zip(zf, full_path, arcname, cancel_event=cancel_event)
                    sequence_entries.append(
                        {
                            "archive_path": arcname,
                            "relative_path": rel_path,
                            "size": stats["size"],
                            "sha256": stats["sha256"],
                        }
                    )

        # 2. Collect and stream external ComfyUI assets referenced in timeline and bible.
        descriptors: list[dict[str, Any]] = []
        _collect_descriptors(payload.get("timeline"), descriptors)
        _collect_descriptors(payload.get("bible"), descriptors)

        seen_keys: set[tuple[str, str, str]] = set()
        asset_index = 0
        for desc in descriptors:
            if _is_sequence_descriptor(desc, seq_name):
                continue
            try:
                key = _descriptor_key(desc)
            except ValueError:
                continue
            if key in seen_keys:
                continue
            seen_keys.add(key)

            ftype, subfolder, filename = key
            root = folder_paths_mod.get_directory_by_type(ftype)
            if not root:
                missing_assets.append({"type": ftype, "subfolder": subfolder, "filename": filename})
                continue
            candidate = os.path.join(root, subfolder, filename) if subfolder else os.path.join(root, filename)
            if os.path.islink(candidate) or not os.path.isfile(candidate):
                missing_assets.append({"type": ftype, "subfolder": subfolder, "filename": filename})
                continue
            if not _is_within_directory(root, candidate, folder_paths_mod):
                continue

            asset_index += 1
            asset_id = f"asset_{asset_index:04d}"
            arcname = f"assets/{asset_id}/{filename}"
            stats = _stream_file_to_zip(zf, candidate, arcname, cancel_event=cancel_event)
            asset_entries.append(
                {
                    "id": asset_id,
                    "archive_path": arcname,
                    "type": ftype,
                    "subfolder": subfolder,
                    "filename": filename,
                    "size": stats["size"],
                    "sha256": stats["sha256"],
                }
            )

        manifest = {
            "format": ARCHIVE_FORMAT,
            "version": ARCHIVE_VERSION,
            "exported": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
            "include_archived_takes": bool(include_archived_takes),
            "metadata": copy.deepcopy(meta),
            "project_json": {
                "archive_path": PROJECT_JSON,
                "size": project_info["size"],
                "sha256": project_info["sha256"],
            },
            "sequence_files": sequence_entries,
            "assets": asset_entries,
            "missing_assets": missing_assets,
            "missing_takes": missing_takes,
        }
        manifest_bytes = json.dumps(manifest, ensure_ascii=False, allow_nan=False, indent=2).encode("utf-8")
        _write_bytes_to_zip(zf, ARCHIVE_MANIFEST, manifest_bytes, compress_type=zipfile.ZIP_DEFLATED)

    return manifest


def _allocate_asset_destination(
    *,
    ftype: str,
    orig_subfolder: str,
    filename: str,
    new_seq: str,
    expected_sha256: str | None,
    folder_paths_mod,
) -> tuple[str, str, str, str, bool]:
    """Return (dest_type, dest_subfolder, dest_filename, full_path, reuse_existing)."""
    if not isinstance(filename, str) or filename in ("", ".", "..") or _FILENAME_FORBIDDEN.search(filename):
        raise ValueError(f"Invalid asset filename in archive: {filename!r}")
    norm_sub = _normalize_subfolder(orig_subfolder)

    # Preserve required immutable directories for stills (`output/h3_previews`) and scene maps (`input/h3c_scene_maps`).
    if ftype == "output" and norm_sub == "h3_previews":
        dest_type = "output"
        dest_sub = "h3_previews"
        root = folder_paths_mod.get_directory_by_type(dest_type)
        if not root:
            raise ValueError("ComfyUI output directory is not configured.")
        base_dir = os.path.join(root, dest_sub)
        candidate_name = filename
        candidate_path = os.path.join(base_dir, candidate_name)
        if not _is_within_directory(root, candidate_path, folder_paths_mod):
            raise ValueError(f"Restored still path escapes output directory: {filename!r}")
        if os.path.lexists(candidate_path):
            if (
                not os.path.islink(candidate_path)
                and os.path.isfile(candidate_path)
                and expected_sha256
                and _file_sha256(candidate_path) == expected_sha256
            ):
                return dest_type, dest_sub, candidate_name, candidate_path, True
            stem, ext = os.path.splitext(filename)
            safe_stem = _SAFE_STEM_RE.sub("_", stem).strip("_") or "still"
            ext = ".png" if _PREVIEW_FILENAME_RE.fullmatch(filename) else (ext or ".png")
            for _ in range(100):
                candidate_name = f"{safe_stem}_{uuid.uuid4().hex[:8]}{ext}"
                candidate_path = os.path.join(base_dir, candidate_name)
                if not os.path.lexists(candidate_path):
                    break
            else:
                raise ValueError("Could not allocate unique still filename during restore.")
        if not _is_within_directory(root, candidate_path, folder_paths_mod):
            raise ValueError(f"Restored still path escapes output directory: {candidate_name!r}")
        return dest_type, dest_sub, candidate_name, candidate_path, False

    if ftype == "input" and norm_sub == "h3c_scene_maps":
        dest_type = "input"
        dest_sub = "h3c_scene_maps"
        root = folder_paths_mod.get_directory_by_type(dest_type)
        if not root:
            raise ValueError("ComfyUI input directory is not configured.")
        base_dir = os.path.join(root, dest_sub)
        candidate_name = filename
        candidate_path = os.path.join(base_dir, candidate_name)
        if not _is_within_directory(root, candidate_path, folder_paths_mod):
            raise ValueError(f"Restored scene map path escapes input directory: {filename!r}")
        if os.path.lexists(candidate_path):
            if (
                not os.path.islink(candidate_path)
                and os.path.isfile(candidate_path)
                and expected_sha256
                and _file_sha256(candidate_path) == expected_sha256
            ):
                return dest_type, dest_sub, candidate_name, candidate_path, True
            stem, ext = os.path.splitext(filename)
            for _ in range(100):
                candidate_name = f"{stem}_{uuid.uuid4().hex[:8]}{ext}"
                candidate_path = os.path.join(base_dir, candidate_name)
                if not os.path.lexists(candidate_path):
                    break
            else:
                raise ValueError("Could not allocate unique scene map filename during restore.")
        if not _is_within_directory(root, candidate_path, folder_paths_mod):
            raise ValueError(f"Restored scene map path escapes input directory: {candidate_name!r}")
        return dest_type, dest_sub, candidate_name, candidate_path, False

    # General external assets (audio tracks, voice clips, reference images, masks):
    # reuse the original (type, subfolder, filename) when unoccupied or SHA-256-identical
    # so restored rendered takes keep matching `timeline.layout_key()` hashes. Only isolate
    # under `<type>/h3c_imports/<new_seq>/<orig_subfolder>` on collision with different bytes,
    # symlinks, directories, or ephemeral `temp` sources.
    dest_type = "output" if ftype == "output" else "input"
    root = folder_paths_mod.get_directory_by_type(dest_type)
    if not root:
        raise ValueError(f"ComfyUI {dest_type} directory is not configured.")

    if ftype in ("input", "output"):
        orig_dir = os.path.join(root, norm_sub) if norm_sub else root
        orig_path = os.path.join(orig_dir, filename)
        if not _is_within_directory(root, orig_path, folder_paths_mod):
            raise ValueError(f"Restored asset path escapes ComfyUI {dest_type} directory: {filename!r}")
        if not os.path.lexists(orig_path):
            return dest_type, norm_sub, filename, orig_path, False
        if (
            not os.path.islink(orig_path)
            and os.path.isfile(orig_path)
            and expected_sha256
            and _file_sha256(orig_path) == expected_sha256
        ):
            return dest_type, norm_sub, filename, orig_path, True

    stripped = _strip_previous_import_prefix(norm_sub)
    dest_sub = f"h3c_imports/{new_seq}/{stripped}" if stripped else f"h3c_imports/{new_seq}"
    dest_sub = _normalize_subfolder(dest_sub)
    base_dir = os.path.join(root, dest_sub)
    candidate_name = filename
    candidate_path = os.path.join(base_dir, candidate_name)
    if os.path.lexists(candidate_path):
        stem, ext = os.path.splitext(filename)
        for _ in range(100):
            candidate_name = f"{stem}_{uuid.uuid4().hex[:8]}{ext}"
            candidate_path = os.path.join(base_dir, candidate_name)
            if not os.path.lexists(candidate_path):
                break
        else:
            raise ValueError(f"Could not allocate unique filename for {filename!r}.")
    if not _is_within_directory(root, candidate_path, folder_paths_mod):
        raise ValueError(f"Restored asset path escapes ComfyUI {dest_type} directory: {filename!r}")
    return dest_type, dest_sub, candidate_name, candidate_path, False


def _cleanup_created_assets(created_files: list[str], created_dirs: list[str]) -> None:
    for path in reversed(created_files):
        try:
            if os.path.isfile(path) or os.path.islink(path):
                os.unlink(path)
        except OSError:
            pass
    for directory in sorted(set(created_dirs), key=len, reverse=True):
        try:
            os.rmdir(directory)
        except OSError:
            pass


def _track_new_parent_dirs(target_path: str, stop_root: str, created_dirs: list[str]) -> None:
    real_stop = os.path.realpath(stop_root)
    cur = os.path.dirname(os.path.abspath(target_path))
    missing: list[str] = []
    while cur and os.path.realpath(cur) != real_stop:
        if os.path.exists(cur):
            break
        missing.append(cur)
        parent = os.path.dirname(cur)
        if parent == cur:
            break
        cur = parent
    created_dirs.extend(missing)


def _default_layout_keys_fn() -> Callable[[dict[str, Any], int, int], tuple[str, ...]] | None:
    try:
        from . import timeline as timeline_mod
    except Exception:
        return None

    def _keys(tl_dict: dict[str, Any], index: int, context: int) -> tuple[str, ...]:
        parsed = timeline_mod.parse(json.dumps(tl_dict))
        if index < 0 or index >= len(parsed.boxes):
            return ()
        return tuple(timeline_mod.layout_keys(parsed, index, context))

    return _keys


def _is_int_value(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _scan_restored_take_metadata(
    seq_dir: str,
    *,
    folder_paths_mod=None,
) -> tuple[list[tuple[str, dict[str, Any]]], list[tuple[str, dict[str, Any]]]]:
    """Inspect restored `takes/<folder>/` for `.safetensors` `__metadata__.h3c` and take sidecar `.json` dicts."""
    st_records: list[tuple[str, dict[str, Any]]] = []
    json_records: list[tuple[str, dict[str, Any]]] = []
    real_seq = os.path.realpath(seq_dir)
    takes_root = os.path.join(seq_dir, "takes")
    if os.path.islink(takes_root) or not os.path.isdir(takes_root):
        return st_records, json_records
    if not _is_within_directory(real_seq, takes_root, folder_paths_mod):
        return st_records, json_records
    try:
        subdirs = sorted(os.listdir(takes_root))
    except OSError:
        return st_records, json_records
    for dname in subdirs:
        subdir_path = os.path.join(takes_root, dname)
        if os.path.islink(subdir_path) or not os.path.isdir(subdir_path):
            continue
        if not _is_within_directory(real_seq, subdir_path, folder_paths_mod):
            continue
        try:
            fnames = sorted(os.listdir(subdir_path))
        except OSError:
            continue
        for fname in fnames:
            fpath = os.path.join(subdir_path, fname)
            if os.path.islink(fpath) or not os.path.isfile(fpath):
                continue
            if not _is_within_directory(real_seq, fpath, folder_paths_mod):
                continue
            if fname.endswith(".safetensors"):
                entry = _read_safetensors_h3c_entry(fpath)
                if isinstance(entry, dict):
                    st_records.append((fpath, entry))
            elif fname.endswith(".json"):
                try:
                    with open(fpath, "r", encoding="utf-8") as jf:
                        sidecar = json.load(jf)
                except (OSError, ValueError, UnicodeDecodeError):
                    continue
                if isinstance(sidecar, dict):
                    json_records.append((fpath, sidecar))
    return st_records, json_records


def _apply_layout_remap_to_entry(entry: dict[str, Any], layout_remap: dict[str, str]) -> bool:
    tl_rec = entry.get("timeline")
    if not isinstance(tl_rec, dict):
        return False
    changed = False
    cur_layout = tl_rec.get("layout")
    if isinstance(cur_layout, str) and cur_layout in layout_remap:
        tl_rec["layout"] = layout_remap[cur_layout]
        changed = True
    memories = tl_rec.get("memories")
    if isinstance(memories, list):
        for mem in memories:
            if isinstance(mem, dict) and isinstance(mem.get("layout"), str) and mem["layout"] in layout_remap:
                mem["layout"] = layout_remap[mem["layout"]]
                changed = True
    return changed


def _parsed_with_box_seed(timeline_mod, parsed: Any, index: int, seed: int) -> Any:
    new_box = dataclasses.replace(parsed.boxes[index], seed=seed)
    if hasattr(timeline_mod, "with_box"):
        return timeline_mod.with_box(parsed, index, new_box)
    new_boxes = list(parsed.boxes)
    new_boxes[index] = new_box
    variant = dataclasses.replace(parsed, boxes=new_boxes)
    if "_cache" in variant.__dict__:
        object.__setattr__(variant, "_cache", {})
    return variant


def _tl_dict_with_box_seed(tl_dict: dict[str, Any], index: int, seed: int) -> dict[str, Any]:
    boxes = list(tl_dict.get("boxes") or [])
    if index < 0 or index >= len(boxes) or not isinstance(boxes[index], dict):
        return tl_dict
    boxes[index] = {**boxes[index], "seed": seed}
    return {**tl_dict, "boxes": boxes}


def _remap_manifest_layouts(
    seq_manifest: dict[str, Any],
    old_tl: dict[str, Any],
    new_tl: dict[str, Any],
    *,
    compute_layout_keys: Callable[[dict[str, Any], int, int], tuple[str, ...]] | None = None,
    seq_dir: str | None = None,
    folder_paths_mod=None,
    cancel_event: threading.Event | None = None,
) -> bool:
    """Update rendered entry layout hashes in `manifest.json` and restored `takes/` metadata when remapped asset paths change `layout_key()`."""
    old_boxes = old_tl.get("boxes") if isinstance(old_tl.get("boxes"), list) else []
    new_boxes = new_tl.get("boxes") if isinstance(new_tl.get("boxes"), list) else []
    box_count = min(len(old_boxes), len(new_boxes))
    if box_count <= 0:
        return False

    contexts: set[int] = {0, 39}
    entries: list[dict[str, Any]] = []
    layer_seeds_by_id: dict[str, set[int]] = {}
    box_seeds_by_id: dict[str, set[int]] = {}

    def _inspect_entry(entry: dict[str, Any]) -> None:
        tl_rec = entry.get("timeline") if isinstance(entry.get("timeline"), dict) else None
        layer_id = entry.get("layer") or (tl_rec.get("layer") if tl_rec else None)
        if isinstance(layer_id, str) and layer_id:
            for seed_src in (tl_rec, entry):
                if isinstance(seed_src, dict) and _is_int_value(seed_src.get("seed")):
                    layer_seeds_by_id.setdefault(layer_id, set()).add(seed_src["seed"])
        else:
            box_id = tl_rec.get("box") if tl_rec else None
            if isinstance(box_id, str) and box_id:
                for seed_src in (tl_rec, entry):
                    if isinstance(seed_src, dict) and _is_int_value(seed_src.get("seed")):
                        box_seeds_by_id.setdefault(box_id, set()).add(seed_src["seed"])
        for container in (entry, tl_rec):
            if isinstance(container, dict):
                settings = container.get("settings")
                if isinstance(settings, dict) and _is_int_value(settings.get("context_frames")):
                    contexts.add(settings["context_frames"])
                ctx = container.get("context")
                if _is_int_value(ctx):
                    contexts.add(ctx)
                cf = container.get("context_frames")
                if _is_int_value(cf):
                    contexts.add(cf)

    for list_key in ("segments", "takes", "layers", "patches"):
        raw = seq_manifest.get(list_key)
        if isinstance(raw, list):
            for entry in raw:
                if isinstance(entry, dict):
                    entries.append(entry)
                    _inspect_entry(entry)

    st_take_records: list[tuple[str, dict[str, Any]]] = []
    json_take_records: list[tuple[str, dict[str, Any]]] = []
    if seq_dir and os.path.isdir(seq_dir):
        st_take_records, json_take_records = _scan_restored_take_metadata(seq_dir, folder_paths_mod=folder_paths_mod)
        for _path, entry in st_take_records:
            _inspect_entry(entry)
        for _path, sidecar in json_take_records:
            _inspect_entry(sidecar)

    if not entries and not st_take_records and not json_take_records:
        return False

    layout_remap: dict[str, str] = {}
    sorted_contexts = sorted(contexts)

    def _record_keys(old_keys: tuple[str, ...], new_keys: tuple[str, ...]) -> None:
        if not old_keys or not new_keys:
            return
        new_canonical = new_keys[0]
        if not isinstance(new_canonical, str) or not new_canonical:
            return
        for ok in old_keys:
            if isinstance(ok, str) and ok and ok != new_canonical:
                layout_remap[ok] = new_canonical

    if compute_layout_keys is not None:
        for idx in range(box_count):
            for ctx in sorted_contexts:
                try:
                    old_keys = compute_layout_keys(old_tl, idx, ctx)
                    new_keys = compute_layout_keys(new_tl, idx, ctx)
                except Exception:
                    continue
                _record_keys(old_keys, new_keys)
            bid = old_boxes[idx].get("id") if isinstance(old_boxes[idx], dict) else None
            cur_seed = old_boxes[idx].get("seed") if isinstance(old_boxes[idx], dict) else None
            if isinstance(bid, str) and bid in box_seeds_by_id:
                for seed in sorted(box_seeds_by_id[bid]):
                    if seed == cur_seed:
                        continue
                    seeded_old_tl = _tl_dict_with_box_seed(old_tl, idx, seed)
                    seeded_new_tl = _tl_dict_with_box_seed(new_tl, idx, seed)
                    for ctx in sorted_contexts:
                        try:
                            old_keys = compute_layout_keys(seeded_old_tl, idx, ctx)
                            new_keys = compute_layout_keys(seeded_new_tl, idx, ctx)
                        except Exception:
                            continue
                        _record_keys(old_keys, new_keys)
    else:
        try:
            from . import layers as layers_mod
            from . import timeline as timeline_mod
        except Exception:
            return False
        try:
            parsed_old = timeline_mod.parse(json.dumps(old_tl))
            parsed_new = timeline_mod.parse(json.dumps(new_tl))
        except Exception:
            return False
        parsed_box_count = min(len(parsed_old.boxes), len(parsed_new.boxes))
        old_layers_map = getattr(parsed_old, "layers", None) or {}
        new_layers_map = getattr(parsed_new, "layers", None) or {}
        for idx in range(parsed_box_count):
            for ctx in sorted_contexts:
                try:
                    old_keys = tuple(timeline_mod.layout_keys(parsed_old, idx, ctx))
                    new_keys = tuple(timeline_mod.layout_keys(parsed_new, idx, ctx))
                except Exception:
                    continue
                _record_keys(old_keys, new_keys)

            bid = parsed_old.boxes[idx].id
            cur_box_seed = parsed_old.boxes[idx].seed
            if isinstance(bid, str) and bid in box_seeds_by_id:
                for seed in sorted(box_seeds_by_id[bid]):
                    if seed == cur_box_seed:
                        continue
                    try:
                        seeded_old = _parsed_with_box_seed(timeline_mod, parsed_old, idx, seed)
                        seeded_new = _parsed_with_box_seed(timeline_mod, parsed_new, idx, seed)
                    except Exception:
                        continue
                    for ctx in sorted_contexts:
                        try:
                            old_skeys = tuple(timeline_mod.layout_keys(seeded_old, idx, ctx))
                            new_skeys = tuple(timeline_mod.layout_keys(seeded_new, idx, ctx))
                        except Exception:
                            continue
                        _record_keys(old_skeys, new_skeys)

            old_box_layers = old_layers_map.get(bid) or ()
            new_box_layers_by_id = {
                lyr["id"]: lyr
                for lyr in (new_layers_map.get(parsed_new.boxes[idx].id) or ())
                if isinstance(lyr, dict) and lyr.get("id")
            }
            for old_lyr in old_box_layers:
                if not isinstance(old_lyr, dict):
                    continue
                lid = old_lyr.get("id")
                new_lyr = new_box_layers_by_id.get(lid) if isinstance(lid, str) else None
                if new_lyr is None:
                    continue
                seeds: set[Any] = {old_lyr.get("seed")}
                if isinstance(lid, str) and lid in layer_seeds_by_id:
                    seeds.update(layer_seeds_by_id[lid])
                for seed in seeds:
                    seeded_old = old_lyr if seed == old_lyr.get("seed") else {**old_lyr, "seed": seed}
                    seeded_new = new_lyr if seed == new_lyr.get("seed") else {**new_lyr, "seed": seed}
                    try:
                        old_view = layers_mod.view(parsed_old, idx, seeded_old)
                        new_view = layers_mod.view(parsed_new, idx, seeded_new)
                    except Exception:
                        continue
                    for ctx in sorted_contexts:
                        try:
                            old_lkeys = tuple(
                                timeline_mod._digest({"layer": k})
                                for k in timeline_mod.layout_keys(old_view, idx, ctx)
                            )
                            new_lkeys = tuple(
                                timeline_mod._digest({"layer": k})
                                for k in timeline_mod.layout_keys(new_view, idx, ctx)
                            )
                        except Exception:
                            continue
                        _record_keys(old_lkeys, new_lkeys)

    if not layout_remap:
        return False

    changed = False
    for entry in entries:
        if _apply_layout_remap_to_entry(entry, layout_remap):
            changed = True

    for st_path, entry in st_take_records:
        if _apply_layout_remap_to_entry(entry, layout_remap):
            if _rewrite_safetensors_h3c_entry(st_path, entry, cancel_event=cancel_event):
                changed = True

    for json_path, sidecar in json_take_records:
        if _apply_layout_remap_to_entry(sidecar, layout_remap):
            _atomic_write_json(json_path, sidecar)
            changed = True

    return changed


def import_archive_from_path(
    archive_path: str,
    *,
    sequences_root: str,
    folder_paths_mod,
    allocate_sequence: Callable[[str], str],
    save_project: Callable[..., dict[str, Any]],
    rollback_project: Callable[[str], None] | None = None,
    folder: str | None = None,
    default_folder: str = "General",
    normalize_folder: Callable[[str], str] | None = None,
    normalize_title: Callable[[Any, str], str] | None = None,
    normalize_timeline: Callable[[Any], dict[str, Any]] | None = None,
    compute_layout_keys: Callable[[dict[str, Any], int, int], tuple[str, ...]] | None = None,
    cancel_event: threading.Event | None = None,
) -> dict[str, Any]:
    """Validate and restore a `.h3c-archive.zip` into a new independent project with full rollback on error."""
    _check_cancelled(cancel_event, "import")
    if not archive_path or not os.path.isfile(archive_path):
        raise ValueError("Archive file does not exist.")
    if folder is not None and not isinstance(folder, str):
        raise ValueError("Folder name must be text.")

    try:
        zf = zipfile.ZipFile(archive_path, mode="r")
    except (zipfile.BadZipFile, OSError) as exc:
        raise ValueError(f"Invalid project archive zip: {exc}") from exc

    created_seq_dir: str | None = None
    reserved_seq_dir = False
    created_asset_files: list[str] = []
    created_asset_dirs: list[str] = []
    created_project_id: str | None = None

    try:
        with zf:
            _validate_archive_zip(zf)
            streamed_bytes = 0
            manifest, manifest_bytes = _read_zip_json(
                zf,
                ARCHIVE_MANIFEST,
                remaining_bytes=MAX_ARCHIVE_UNCOMPRESSED_BYTES - streamed_bytes,
            )
            streamed_bytes += manifest_bytes
            if manifest.get("format") != ARCHIVE_FORMAT:
                raise ValueError(f"Unsupported archive format: {manifest.get('format')!r}")
            if manifest.get("version") != ARCHIVE_VERSION:
                raise ValueError(f"Unsupported archive version: {manifest.get('version')!r}")

            project_meta = manifest.get("project_json")
            if not isinstance(project_meta, dict):
                raise ValueError("Archive manifest is missing 'project_json' checksum metadata.")
            project_expected_sha = _validate_sha256(project_meta.get("sha256"), PROJECT_JSON)

            payload, project_bytes = _read_zip_json(
                zf,
                PROJECT_JSON,
                expected_sha256=project_expected_sha,
                remaining_bytes=MAX_ARCHIVE_UNCOMPRESSED_BYTES - streamed_bytes,
            )
            streamed_bytes += project_bytes
            if "timeline" not in payload and payload.get("format") != "h3c-project-json":
                raise ValueError("Archive project.json is missing 'timeline'.")

            meta = payload.get("metadata") if isinstance(payload.get("metadata"), dict) else {}
            manifest_meta = manifest.get("metadata") if isinstance(manifest.get("metadata"), dict) else {}
            old_seq = str(meta.get("sequence") or manifest_meta.get("sequence") or payload.get("sequence") or "timeline")

            resolved_folder = default_folder
            for candidate in (folder, payload.get("folder"), meta.get("folder"), manifest_meta.get("folder")):
                if isinstance(candidate, str) and candidate.strip():
                    resolved_folder = normalize_folder(candidate) if normalize_folder else candidate.strip()
                    break

            raw_title = meta.get("title") or manifest_meta.get("title") or payload.get("title")
            title = (
                normalize_title(raw_title, "Imported project")
                if normalize_title
                else (str(raw_title).strip() if raw_title else "Imported project")
            )

            tl = normalize_timeline(payload.get("timeline") or {}) if normalize_timeline else copy.deepcopy(payload.get("timeline") or {})
            if not isinstance(tl, dict):
                raise ValueError("Imported timeline must be a JSON object.")
            bible = payload.get("bible")
            if isinstance(bible, dict) and bible and "bible" not in tl:
                tl["bible"] = copy.deepcopy(bible)
            story_settings = payload.get("story_settings")
            if story_settings is None:
                story_settings = {}
            if not isinstance(story_settings, dict):
                raise ValueError("Imported story_settings must be a JSON object.")

            # Validate manifest sequence_files and assets declarations strictly before allocating/writing anything.
            seq_checksums: dict[str, str] = {}
            raw_seq_entries = manifest.get("sequence_files")
            if raw_seq_entries is None:
                raw_seq_entries = []
            if not isinstance(raw_seq_entries, list):
                raise ValueError("Archive manifest 'sequence_files' must be a list.")
            for entry in raw_seq_entries:
                if not isinstance(entry, dict):
                    raise ValueError("Invalid sequence_files entry in archive manifest.")
                arcname = entry.get("archive_path")
                if not isinstance(arcname, str) or not arcname.startswith("sequence/"):
                    raise ValueError(f"Invalid sequence archive_path: {arcname!r}")
                _validate_zip_member_name(arcname)
                if arcname in seq_checksums:
                    raise ValueError(f"Duplicate sequence_files manifest entry: {arcname!r}")
                seq_checksums[arcname] = _validate_sha256(entry.get("sha256"), arcname)

            seq_members = [
                info for info in zf.infolist() if info.filename.startswith("sequence/") and not info.is_dir()
            ]
            seq_member_names = {info.filename for info in seq_members}
            for info in seq_members:
                if info.filename not in seq_checksums:
                    raise ValueError(f"Archive contains undeclared sequence entry: {info.filename!r}")
            for declared_seq in seq_checksums:
                if declared_seq not in seq_member_names:
                    raise ValueError(f"Archive is missing declared sequence entry: {declared_seq!r}")

            raw_assets = manifest.get("assets")
            if raw_assets is None:
                raw_assets = []
            if not isinstance(raw_assets, list):
                raise ValueError("Archive manifest 'assets' must be a list.")
            declared_asset_entries: list[tuple[dict[str, Any], zipfile.ZipInfo, str]] = []
            declared_asset_paths: set[str] = set()
            for entry in raw_assets:
                if not isinstance(entry, dict):
                    raise ValueError("Invalid asset entry in archive manifest.")
                arcname = entry.get("archive_path")
                ftype = entry.get("type")
                if not isinstance(arcname, str) or not arcname.startswith("assets/"):
                    raise ValueError(f"Invalid asset archive_path: {arcname!r}")
                _validate_zip_member_name(arcname)
                if arcname in declared_asset_paths:
                    raise ValueError(f"Duplicate asset manifest entry: {arcname!r}")
                if ftype not in ("input", "output", "temp"):
                    raise ValueError(f"Invalid asset folder type: {ftype!r}")
                expected_sha = _validate_sha256(entry.get("sha256"), arcname)
                try:
                    info = zf.getinfo(arcname)
                except KeyError as exc:
                    raise ValueError(f"Archive is missing declared asset {arcname!r}.") from exc
                if info.is_dir():
                    raise ValueError(f"Declared asset {arcname!r} is a directory.")
                declared_asset_paths.add(arcname)
                declared_asset_entries.append((entry, info, expected_sha))

            for info in zf.infolist():
                if info.filename.startswith("assets/") and not info.is_dir() and info.filename not in declared_asset_paths:
                    raise ValueError(f"Archive contains undeclared asset entry: {info.filename!r}")

            new_seq = allocate_sequence(old_seq)
            new_id = uuid.uuid4().hex[:16]

            # 1. Unpack sequence files into sequences_root/<new_seq>.
            real_seq_root = os.path.realpath(sequences_root)
            dst_seq_dir = os.path.join(real_seq_root, new_seq)
            if not _is_within_directory(real_seq_root, dst_seq_dir, folder_paths_mod):
                raise ValueError(f"Restored sequence path escapes sequences root: {new_seq!r}")

            if os.path.isdir(dst_seq_dir):
                reserved_seq_dir = True
                created_seq_dir = dst_seq_dir

            restored_seq_count = 0
            real_dst_seq: str | None = None
            if seq_members:
                if not reserved_seq_dir:
                    os.makedirs(dst_seq_dir, exist_ok=False)
                    created_seq_dir = dst_seq_dir
                real_dst_seq = os.path.realpath(dst_seq_dir)
                for info in seq_members:
                    _check_cancelled(cancel_event, "import")
                    rel = info.filename[len("sequence/"):]
                    if not rel:
                        continue
                    target_path = os.path.join(real_dst_seq, *rel.split("/"))
                    if not _is_within_directory(real_seq_root, target_path, folder_paths_mod):
                        raise ValueError(f"Sequence entry escapes sequences root: {info.filename!r}")
                    if not _is_within_directory(real_dst_seq, target_path, folder_paths_mod):
                        raise ValueError(f"Sequence entry escapes sequence directory: {info.filename!r}")
                    stats = _stream_zip_member_to_file(
                        zf,
                        info,
                        target_path,
                        expected_sha256=seq_checksums[info.filename],
                        remaining_bytes=MAX_ARCHIVE_UNCOMPRESSED_BYTES - streamed_bytes,
                        cancel_event=cancel_event,
                    )
                    streamed_bytes += stats["size"]
                    restored_seq_count += 1

            # 2. Unpack external assets and build descriptor rewrite map.
            asset_remap: dict[tuple[str, str, str], dict[str, str]] = {}
            any_asset_remapped = False
            restored_asset_count = 0
            for entry, info, expected_sha in declared_asset_entries:
                _check_cancelled(cancel_event, "import")
                ftype = entry["type"]
                orig_sub = entry.get("subfolder", "")
                filename = entry.get("filename")

                dest_type, dest_sub, dest_name, target_path, reuse_existing = _allocate_asset_destination(
                    ftype=ftype,
                    orig_subfolder=orig_sub,
                    filename=filename,
                    new_seq=new_seq,
                    expected_sha256=expected_sha,
                    folder_paths_mod=folder_paths_mod,
                )
                if not reuse_existing:
                    root = folder_paths_mod.get_directory_by_type(dest_type)
                    _track_new_parent_dirs(target_path, root, created_asset_dirs)
                    created_asset_files.append(target_path)
                    stats = _stream_zip_member_to_file(
                        zf,
                        info,
                        target_path,
                        expected_sha256=expected_sha,
                        remaining_bytes=MAX_ARCHIVE_UNCOMPRESSED_BYTES - streamed_bytes,
                        cancel_event=cancel_event,
                    )
                    streamed_bytes += stats["size"]

                orig_key = (ftype, _normalize_subfolder(orig_sub), filename)
                if (dest_type, dest_sub, dest_name) != orig_key:
                    any_asset_remapped = True
                asset_remap[orig_key] = {
                    "type": dest_type,
                    "subfolder": dest_sub,
                    "filename": dest_name,
                }
                restored_asset_count += 1

            # 3. Rewrite all restored asset paths in timeline & bible.
            old_tl_snapshot = copy.deepcopy(tl) if (real_dst_seq and (any_asset_remapped or old_seq != new_seq)) else None
            _rewrite_descriptors(tl, asset_remap, old_seq, new_seq)
            if isinstance(tl.get("story"), dict):
                tl["story"]["title"] = title
            elif "story" in tl and title:
                tl["story"] = {"title": title}

            # Update manifest.json["name"] and remap rendered take layout hashes if any paths changed.
            if real_dst_seq:
                manifest_json_path = os.path.join(real_dst_seq, "manifest.json")
                if os.path.isfile(manifest_json_path):
                    with open(manifest_json_path, "r", encoding="utf-8") as mf:
                        seq_manifest = json.load(mf)
                    if isinstance(seq_manifest, dict):
                        seq_manifest["name"] = new_seq
                        if old_tl_snapshot is not None:
                            _remap_manifest_layouts(
                                seq_manifest,
                                old_tl_snapshot,
                                tl,
                                compute_layout_keys=compute_layout_keys,
                                seq_dir=real_dst_seq,
                                folder_paths_mod=folder_paths_mod,
                                cancel_event=cancel_event,
                            )
                        with open(manifest_json_path, "w", encoding="utf-8") as mf:
                            json.dump(seq_manifest, mf, ensure_ascii=False, indent=2)
                elif old_tl_snapshot is not None:
                    _remap_manifest_layouts(
                        {},
                        old_tl_snapshot,
                        tl,
                        compute_layout_keys=compute_layout_keys,
                        seq_dir=real_dst_seq,
                        folder_paths_mod=folder_paths_mod,
                        cancel_event=cancel_event,
                    )

            # 4. Persist project in SQLite.
            created_project_id = new_id
            project = save_project(
                new_id,
                title=title,
                sequence=new_seq,
                timeline=tl,
                story_settings=story_settings,
                folder=resolved_folder,
            )

            # If a sequence directory was reserved solely for concurrency safety but the
            # archive had no sequence files, remove the empty directory now that SQLite owns `new_seq`.
            if reserved_seq_dir and not seq_members and created_seq_dir and os.path.isdir(created_seq_dir):
                try:
                    os.rmdir(created_seq_dir)
                except OSError:
                    pass

            return {
                "project": project,
                "summary": {
                    "sequence": new_seq,
                    "source_sequence": old_seq,
                    "sequence_files": restored_seq_count,
                    "assets": restored_asset_count,
                    "include_archived_takes": bool(manifest.get("include_archived_takes", False)),
                },
            }
    except Exception:
        if created_project_id and rollback_project is not None:
            try:
                rollback_project(created_project_id)
            except Exception:
                pass
        if created_seq_dir and os.path.isdir(created_seq_dir):
            shutil.rmtree(created_seq_dir, ignore_errors=True)
        _cleanup_created_assets(created_asset_files, created_asset_dirs)
        raise
