"""Self-contained `.h3c-archive.zip` project export and restore engine.

Pure Python standard-library implementation (no torch/av imports) so it can stream
multi-gigabyte media bundles with O(1) RAM and be unit-tested offline.
"""

from __future__ import annotations

import copy
import datetime
import hashlib
import json
import ntpath
import os
import posixpath
import re
import shutil
import stat
import uuid
import zipfile
from typing import Any, Callable

ARCHIVE_FORMAT = "h3c-project-archive"
ARCHIVE_VERSION = 1
ARCHIVE_MANIFEST = "archive_manifest.json"
PROJECT_JSON = "project.json"
_CHUNK_SIZE = 1024 * 1024  # 1 MiB streaming buffer
_MAX_METADATA_JSON_BYTES = 64 * 1024 * 1024  # 64 MiB cap for manifest/project JSON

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


def _stream_file_to_zip(zf: zipfile.ZipFile, src_path: str, arcname: str) -> dict[str, Any]:
    compress_type = _compression_for(arcname)
    zi = zipfile.ZipInfo.from_file(src_path, arcname)
    zi.compress_type = compress_type
    hasher = hashlib.sha256()
    total = 0
    with open(src_path, "rb") as src, zf.open(zi, "w") as dst:
        while True:
            chunk = src.read(_CHUNK_SIZE)
            if not chunk:
                break
            hasher.update(chunk)
            dst.write(chunk)
            total += len(chunk)
    return {"size": total, "sha256": hasher.hexdigest()}


def _filter_manifest_takes(raw_bytes: bytes) -> bytes:
    """When archived takes are excluded, prune takes/ entries from manifest.json without altering active segments."""
    try:
        manifest = json.loads(raw_bytes.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return raw_bytes
    if not isinstance(manifest, dict):
        return raw_bytes
    takes_list = manifest.get("takes")
    if isinstance(takes_list, list):
        manifest["takes"] = [
            entry
            for entry in takes_list
            if not (
                isinstance(entry, dict)
                and isinstance(entry.get("folder"), str)
                and entry["folder"].replace("\\", "/").startswith("takes/")
            )
        ]
    return json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8")


def _validate_zip_member_name(name: str) -> str:
    if not isinstance(name, str) or not name or "\x00" in name:
        raise ValueError(f"Invalid archive entry path: {name!r}")
    if "\\" in name or name.startswith("/") or ntpath.isabs(name) or bool(ntpath.splitdrive(name)[0]):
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
    seen: set[str] = set()
    for info in zf.infolist():
        if _is_zip_symlink(info):
            raise ValueError(f"Archive contains forbidden symlink entry: {info.filename!r}")
        name = _validate_zip_member_name(info.filename)
        if name in seen:
            raise ValueError(f"Archive contains duplicate entry: {name!r}")
        seen.add(name)
        if name in (ARCHIVE_MANIFEST, PROJECT_JSON):
            continue
        if name.startswith("sequence/") or name.startswith("assets/"):
            continue
        raise ValueError(f"Archive contains unexpected top-level entry: {name!r}")


def _read_zip_json(zf: zipfile.ZipFile, name: str) -> dict[str, Any]:
    try:
        info = zf.getinfo(name)
    except KeyError as exc:
        raise ValueError(f"Archive is missing required {name}.") from exc
    if info.is_dir():
        raise ValueError(f"Archive entry {name} must be a file.")
    if info.file_size > _MAX_METADATA_JSON_BYTES:
        raise ValueError(f"Archive entry {name} exceeds metadata size limit.")
    chunks = []
    total = 0
    with zf.open(info, "r") as handle:
        while True:
            chunk = handle.read(65536)
            if not chunk:
                break
            total += len(chunk)
            if total > _MAX_METADATA_JSON_BYTES:
                raise ValueError(f"Archive entry {name} exceeds metadata size limit.")
            chunks.append(chunk)
    try:
        data = json.loads(b"".join(chunks).decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as exc:
        raise ValueError(f"Archive entry {name} is not valid JSON.") from exc
    if not isinstance(data, dict):
        raise ValueError(f"Archive entry {name} must be a JSON object.")
    return data


def _stream_zip_member_to_file(
    zf: zipfile.ZipFile,
    info: zipfile.ZipInfo,
    target_path: str,
    *,
    expected_sha256: str | None = None,
) -> dict[str, Any]:
    os.makedirs(os.path.dirname(target_path), exist_ok=True)
    hasher = hashlib.sha256()
    total = 0
    with zf.open(info, "r") as src, open(target_path, "wb") as dst:
        while True:
            chunk = src.read(_CHUNK_SIZE)
            if not chunk:
                break
            hasher.update(chunk)
            dst.write(chunk)
            total += len(chunk)
    digest = hasher.hexdigest()
    if expected_sha256 and digest != expected_sha256:
        raise ValueError(f"Checksum mismatch while restoring {info.filename!r}.")
    return {"size": total, "sha256": digest}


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
) -> dict[str, Any]:
    """Write a self-contained `.h3c-archive.zip` to `output_path` using streaming I/O."""
    payload = copy.deepcopy(project_payload)
    meta = payload.setdefault("metadata", {})
    if project_folder and not meta.get("folder"):
        meta["folder"] = project_folder
    seq_name = str(meta.get("sequence") or "timeline")

    sequence_entries: list[dict[str, Any]] = []
    asset_entries: list[dict[str, Any]] = []
    missing_assets: list[dict[str, Any]] = []

    os.makedirs(os.path.dirname(os.path.abspath(output_path)), exist_ok=True)
    with zipfile.ZipFile(output_path, mode="w", allowZip64=True) as zf:
        project_bytes = json.dumps(payload, ensure_ascii=False, allow_nan=False, indent=2).encode("utf-8")
        project_info = _write_bytes_to_zip(zf, PROJECT_JSON, project_bytes, compress_type=zipfile.ZIP_DEFLATED)

        # 1. Stream sequence folder files (excluding .latent_cache and optionally takes/).
        if seq_folder and os.path.isdir(seq_folder):
            real_seq_folder = os.path.realpath(seq_folder)
            for dirpath, dirnames, filenames in os.walk(seq_folder, followlinks=False):
                # Filter directories in-place so os.walk never descends into excluded trees.
                rel_dir = os.path.relpath(dirpath, seq_folder)
                kept_dirs = []
                for dname in sorted(dirnames):
                    full_d = os.path.join(dirpath, dname)
                    if os.path.islink(full_d):
                        continue
                    if dname == ".latent_cache":
                        continue
                    if not include_archived_takes and rel_dir == "." and dname == "takes":
                        continue
                    kept_dirs.append(dname)
                dirnames[:] = kept_dirs

                for fname in sorted(filenames):
                    full_path = os.path.join(dirpath, fname)
                    if os.path.islink(full_path) or not os.path.isfile(full_path):
                        continue
                    if not _is_within_directory(real_seq_folder, full_path, folder_paths_mod):
                        continue
                    rel_path = os.path.relpath(full_path, seq_folder).replace("\\", "/")
                    arcname = f"sequence/{rel_path}"
                    if rel_path == "manifest.json" and not include_archived_takes:
                        with open(full_path, "rb") as mf:
                            filtered = _filter_manifest_takes(mf.read())
                        stats = _write_bytes_to_zip(zf, arcname, filtered, compress_type=zipfile.ZIP_DEFLATED)
                    else:
                        stats = _stream_file_to_zip(zf, full_path, arcname)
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
            stats = _stream_file_to_zip(zf, candidate, arcname)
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
        if os.path.isfile(candidate_path):
            if expected_sha256 and _file_sha256(candidate_path) == expected_sha256:
                return dest_type, dest_sub, candidate_name, candidate_path, True
            stem, ext = os.path.splitext(filename)
            safe_stem = _SAFE_STEM_RE.sub("_", stem).strip("_") or "still"
            ext = ".png" if _PREVIEW_FILENAME_RE.fullmatch(filename) else (ext or ".png")
            for _ in range(100):
                candidate_name = f"{safe_stem}_{uuid.uuid4().hex[:8]}{ext}"
                candidate_path = os.path.join(base_dir, candidate_name)
                if not os.path.exists(candidate_path):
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
        if os.path.isfile(candidate_path):
            if expected_sha256 and _file_sha256(candidate_path) == expected_sha256:
                return dest_type, dest_sub, candidate_name, candidate_path, True
            stem, ext = os.path.splitext(filename)
            for _ in range(100):
                candidate_name = f"{stem}_{uuid.uuid4().hex[:8]}{ext}"
                candidate_path = os.path.join(base_dir, candidate_name)
                if not os.path.exists(candidate_path):
                    break
            else:
                raise ValueError("Could not allocate unique scene map filename during restore.")
        if not _is_within_directory(root, candidate_path, folder_paths_mod):
            raise ValueError(f"Restored scene map path escapes input directory: {candidate_name!r}")
        return dest_type, dest_sub, candidate_name, candidate_path, False

    # General external assets (audio tracks, voice clips, reference images, masks):
    # isolate under `<type>/h3c_imports/<new_seq>/<orig_subfolder>` so restoring alongside
    # the original project never collides with existing files.
    dest_type = "output" if ftype == "output" else "input"
    root = folder_paths_mod.get_directory_by_type(dest_type)
    if not root:
        raise ValueError(f"ComfyUI {dest_type} directory is not configured.")
    stripped = _strip_previous_import_prefix(norm_sub)
    dest_sub = f"h3c_imports/{new_seq}/{stripped}" if stripped else f"h3c_imports/{new_seq}"
    dest_sub = _normalize_subfolder(dest_sub)
    base_dir = os.path.join(root, dest_sub)
    candidate_name = filename
    candidate_path = os.path.join(base_dir, candidate_name)
    if os.path.exists(candidate_path):
        stem, ext = os.path.splitext(filename)
        for _ in range(100):
            candidate_name = f"{stem}_{uuid.uuid4().hex[:8]}{ext}"
            candidate_path = os.path.join(base_dir, candidate_name)
            if not os.path.exists(candidate_path):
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
) -> dict[str, Any]:
    """Validate and restore a `.h3c-archive.zip` into a new independent project with full rollback on error."""
    if not archive_path or not os.path.isfile(archive_path):
        raise ValueError("Archive file does not exist.")
    if folder is not None and not isinstance(folder, str):
        raise ValueError("Folder name must be text.")

    try:
        zf = zipfile.ZipFile(archive_path, mode="r")
    except (zipfile.BadZipFile, OSError) as exc:
        raise ValueError(f"Invalid project archive zip: {exc}") from exc

    created_seq_dir: str | None = None
    created_asset_files: list[str] = []
    created_asset_dirs: list[str] = []
    created_project_id: str | None = None

    try:
        with zf:
            _validate_archive_zip(zf)
            manifest = _read_zip_json(zf, ARCHIVE_MANIFEST)
            if manifest.get("format") != ARCHIVE_FORMAT:
                raise ValueError(f"Unsupported archive format: {manifest.get('format')!r}")
            if manifest.get("version") != ARCHIVE_VERSION:
                raise ValueError(f"Unsupported archive version: {manifest.get('version')!r}")

            payload = _read_zip_json(zf, PROJECT_JSON)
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

            new_seq = allocate_sequence(old_seq)
            new_id = uuid.uuid4().hex[:16]

            # Build lookup of manifest checksums for sequence files.
            seq_checksums: dict[str, str] = {}
            raw_seq_entries = manifest.get("sequence_files")
            if raw_seq_entries is not None:
                if not isinstance(raw_seq_entries, list):
                    raise ValueError("Archive manifest 'sequence_files' must be a list.")
                for entry in raw_seq_entries:
                    if isinstance(entry, dict) and isinstance(entry.get("archive_path"), str):
                        if isinstance(entry.get("sha256"), str):
                            seq_checksums[entry["archive_path"]] = entry["sha256"]

            # 1. Unpack sequence files into sequences_root/<new_seq>.
            real_seq_root = os.path.realpath(sequences_root)
            dst_seq_dir = os.path.join(real_seq_root, new_seq)
            if not _is_within_directory(real_seq_root, dst_seq_dir, folder_paths_mod):
                raise ValueError(f"Restored sequence path escapes sequences root: {new_seq!r}")

            seq_members = [
                info for info in zf.infolist() if info.filename.startswith("sequence/") and not info.is_dir()
            ]
            restored_seq_count = 0
            if seq_members:
                os.makedirs(dst_seq_dir, exist_ok=False)
                created_seq_dir = dst_seq_dir
                real_dst_seq = os.path.realpath(dst_seq_dir)
                for info in seq_members:
                    rel = info.filename[len("sequence/"):]
                    if not rel:
                        continue
                    target_path = os.path.join(real_dst_seq, *rel.split("/"))
                    if not _is_within_directory(real_seq_root, target_path, folder_paths_mod):
                        raise ValueError(f"Sequence entry escapes sequences root: {info.filename!r}")
                    if not _is_within_directory(real_dst_seq, target_path, folder_paths_mod):
                        raise ValueError(f"Sequence entry escapes sequence directory: {info.filename!r}")
                    _stream_zip_member_to_file(
                        zf,
                        info,
                        target_path,
                        expected_sha256=seq_checksums.get(info.filename),
                    )
                    restored_seq_count += 1

                # Update manifest.json["name"] to new_seq.
                manifest_json_path = os.path.join(real_dst_seq, "manifest.json")
                if os.path.isfile(manifest_json_path):
                    with open(manifest_json_path, "r", encoding="utf-8") as mf:
                        seq_manifest = json.load(mf)
                    if isinstance(seq_manifest, dict):
                        seq_manifest["name"] = new_seq
                        with open(manifest_json_path, "w", encoding="utf-8") as mf:
                            json.dump(seq_manifest, mf, ensure_ascii=False, indent=2)

            # 2. Unpack external assets and build descriptor rewrite map.
            raw_assets = manifest.get("assets") or []
            if not isinstance(raw_assets, list):
                raise ValueError("Archive manifest 'assets' must be a list.")

            asset_remap: dict[tuple[str, str, str], dict[str, str]] = {}
            restored_asset_count = 0
            for entry in raw_assets:
                if not isinstance(entry, dict):
                    raise ValueError("Invalid asset entry in archive manifest.")
                arcname = entry.get("archive_path")
                ftype = entry.get("type")
                orig_sub = entry.get("subfolder", "")
                filename = entry.get("filename")
                expected_sha = entry.get("sha256")
                if not isinstance(arcname, str) or not arcname.startswith("assets/"):
                    raise ValueError(f"Invalid asset archive_path: {arcname!r}")
                if ftype not in ("input", "output", "temp"):
                    raise ValueError(f"Invalid asset folder type: {ftype!r}")
                try:
                    info = zf.getinfo(arcname)
                except KeyError as exc:
                    raise ValueError(f"Archive is missing declared asset {arcname!r}.") from exc
                if info.is_dir():
                    raise ValueError(f"Declared asset {arcname!r} is a directory.")

                dest_type, dest_sub, dest_name, target_path, reuse_existing = _allocate_asset_destination(
                    ftype=ftype,
                    orig_subfolder=orig_sub,
                    filename=filename,
                    new_seq=new_seq,
                    expected_sha256=expected_sha if isinstance(expected_sha, str) else None,
                    folder_paths_mod=folder_paths_mod,
                )
                if not reuse_existing:
                    root = folder_paths_mod.get_directory_by_type(dest_type)
                    _track_new_parent_dirs(target_path, root, created_asset_dirs)
                    _stream_zip_member_to_file(
                        zf,
                        info,
                        target_path,
                        expected_sha256=expected_sha if isinstance(expected_sha, str) else None,
                    )
                    created_asset_files.append(target_path)

                orig_key = (ftype, _normalize_subfolder(orig_sub), filename)
                asset_remap[orig_key] = {
                    "type": dest_type,
                    "subfolder": dest_sub,
                    "filename": dest_name,
                }
                restored_asset_count += 1

            # 3. Rewrite all restored asset paths in timeline & bible.
            _rewrite_descriptors(tl, asset_remap, old_seq, new_seq)
            if isinstance(tl.get("story"), dict):
                tl["story"]["title"] = title
            elif "story" in tl and title:
                tl["story"] = {"title": title}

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
