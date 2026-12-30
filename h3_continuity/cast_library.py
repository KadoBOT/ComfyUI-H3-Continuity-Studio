"""Workspace-persisted Cast asset library with shared media storage for H3 Continuity Studio.

Stores reusable characters, places, and props (description, voice notes, tags, reference
pictures, and voice clips) in `studio.sqlite3` (`cast_assets`) with copied media files under
`<projects_root>/cast_assets/<asset_id>/` so saved assets survive source project deletion.

Importing an asset creates an independent snapshot copy in the target project with fresh
entity IDs (`eN`), unused Studio picture slots (`image17+`), unused voice clip slots
(`audio4+`), and copied files in ComfyUI's `input/h3c_cast_imports/` folder without ever
rewriting existing clip prompts or mutating previously imported projects.
"""

from __future__ import annotations

import copy
import json
import ntpath
import os
import re
import shutil
from typing import Any
import uuid

from . import studio_db

VALID_KINDS = ("character", "place", "prop")
STUDIO_PICTURES_FROM = 17
VOICE_CLIPS_FROM = 4
_ALLOWED_FOLDER_TYPES = ("input", "output", "temp")
_ANNOTATED_FOLDERS = (
    ("[output]", "output"),
    ("[input]", "input"),
    ("[temp]", "temp"),
)
MAX_NAME = 120
MAX_DESCRIPTION = 4000
MAX_VOICE = 1000
MAX_TAGS = 24
MAX_TAG_LEN = 48
MAX_PICTURES = 16
MAX_SOURCE_ID = 128
MEDIA_DIRNAME = "cast_assets"
IMPORT_SUBFOLDER = "h3c_cast_imports"

_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$")
_WINDOWS_RESERVED_NAMES = frozenset(
    {
        "CON",
        "PRN",
        "AUX",
        "NUL",
        *(f"COM{i}" for i in range(1, 10)),
        *(f"LPT{i}" for i in range(1, 10)),
    }
)
_ENTITY_ID_RE = re.compile(r"e[1-9]\d*")
_SAFE_FILENAME_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9._-]{0,179}[A-Za-z0-9_-])?$")
_SLUG_RE = re.compile(r"[^A-Za-z0-9._-]+")
_MENTION_RE = re.compile(r"(?<![\w@])@(image[1-9]\d*|audio[1-9]\d*)(?!\w)", re.IGNORECASE)

_IMAGE_CONTENT_TYPES: dict[str, str] = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".gif": "image/gif",
    ".bmp": "image/bmp",
    ".tif": "image/tiff",
    ".tiff": "image/tiff",
    ".avif": "image/avif",
}
_AUDIO_CONTENT_TYPES: dict[str, str] = {
    ".wav": "audio/wav",
    ".mp3": "audio/mpeg",
    ".flac": "audio/flac",
    ".ogg": "audio/ogg",
    ".oga": "audio/ogg",
    ".m4a": "audio/mp4",
    ".aac": "audio/aac",
    ".opus": "audio/opus",
    ".webm": "audio/webm",
}
_ALLOWED_IMAGE_EXTS = frozenset(_IMAGE_CONTENT_TYPES)
_ALLOWED_AUDIO_EXTS = frozenset(_AUDIO_CONTENT_TYPES)
_MEDIA_CONTENT_TYPES: dict[str, str] = {**_IMAGE_CONTENT_TYPES, **_AUDIO_CONTENT_TYPES}
_ALLOWED_MEDIA_EXTS = frozenset(_MEDIA_CONTENT_TYPES)


def _clean_text(value: Any, *, max_len: int, field_name: str) -> str:
    if value is None:
        return ""
    if not isinstance(value, str):
        raise ValueError(f"{field_name} must be a string.")
    cleaned = value.strip()
    if len(cleaned) > max_len:
        raise ValueError(f"{field_name} must be at most {max_len} characters.")
    return cleaned


def _normalize_name(name: Any) -> str:
    cleaned = _clean_text(name, max_len=MAX_NAME, field_name="name")
    if not cleaned:
        raise ValueError("Cast asset name is required.")
    return cleaned


def _normalize_kind(kind: Any) -> str:
    cleaned = _clean_text(kind, max_len=24, field_name="kind").lower() or "character"
    if cleaned not in VALID_KINDS:
        raise ValueError(f"kind must be one of: {', '.join(VALID_KINDS)}.")
    return cleaned


def _normalize_description(description: Any) -> str:
    return _clean_text(description, max_len=MAX_DESCRIPTION, field_name="description")


def _normalize_voice(voice: Any) -> str:
    return _clean_text(voice, max_len=MAX_VOICE, field_name="voice")


def _normalize_tags(tags: Any) -> list[str]:
    if tags is None:
        return []
    if isinstance(tags, str):
        raw_items = [part.strip() for part in tags.split(",")]
    elif isinstance(tags, (list, tuple)):
        raw_items = list(tags)
    else:
        raise ValueError("tags must be a list of strings.")
    cleaned: list[str] = []
    seen: set[str] = set()
    for item in raw_items:
        if not isinstance(item, str):
            raise ValueError("Each tag must be a string.")
        tag = item.strip()
        if not tag:
            continue
        if len(tag) > MAX_TAG_LEN:
            raise ValueError(f"Each tag must be at most {MAX_TAG_LEN} characters.")
        key = tag.casefold()
        if key in seen:
            continue
        seen.add(key)
        cleaned.append(tag)
        if len(cleaned) > MAX_TAGS:
            raise ValueError(f"At most {MAX_TAGS} tags are allowed.")
    return cleaned


def _validate_asset_id(asset_id: Any) -> str:
    if not isinstance(asset_id, str) or not asset_id.strip():
        raise ValueError("Cast asset id must be a non-empty string.")
    cleaned = asset_id.strip()
    if (
        not _ID_RE.fullmatch(cleaned)
        or cleaned.upper() in _WINDOWS_RESERVED_NAMES
    ):
        raise ValueError(f"Invalid cast asset id: {asset_id!r}")
    return cleaned


def media_content_type(filename: str) -> str | None:
    """Return a safe allowlisted MIME type for a stored Cast asset media filename, or None."""
    if (
        not isinstance(filename, str)
        or not filename
        or "\x00" in filename
        or "/" in filename
        or "\\" in filename
        or ":" in filename
        or ".." in filename
        or filename.endswith(".")
        or not _SAFE_FILENAME_RE.fullmatch(filename)
    ):
        return None
    ext = os.path.splitext(filename)[1].lower()
    return _MEDIA_CONTENT_TYPES.get(ext)


def _safe_filename(
    raw_name: str,
    *,
    prefix: str,
    default_ext: str,
    allowed_exts: frozenset[str] | None = None,
) -> str:
    base = ntpath.basename(os.path.basename(str(raw_name or "").strip()))
    stem, ext = os.path.splitext(base)
    clean_stem = _SLUG_RE.sub("_", stem).strip("._-") or "media"
    clean_ext = _SLUG_RE.sub("", ext.lower()).rstrip(".")
    valid_exts = allowed_exts if allowed_exts is not None else _ALLOWED_MEDIA_EXTS
    if not clean_ext.startswith(".") or clean_ext not in valid_exts:
        clean_ext = default_ext
    candidate = f"{prefix}_{clean_stem[:60]}{clean_ext}"
    if not _SAFE_FILENAME_RE.fullmatch(candidate):
        candidate = f"{prefix}{clean_ext}"
    return candidate


def media_root(*, path: str | None = None) -> str:
    """Persistent workspace folder storing copied Cast asset media (survives project deletion)."""
    target_db = path or studio_db.db_path()
    base = os.path.dirname(os.path.abspath(target_db))
    return os.path.join(base, MEDIA_DIRNAME)


def _asset_media_dir(asset_id: str, *, path: str | None = None) -> str:
    aid = _validate_asset_id(asset_id)
    root = os.path.realpath(media_root(path=path))
    candidate = os.path.realpath(os.path.join(root, aid))
    try:
        if os.path.commonpath([root, candidate]) != root or candidate == root:
            raise ValueError(f"Invalid cast asset media path for {aid!r}")
    except ValueError as exc:
        raise ValueError(f"Invalid cast asset media path for {aid!r}") from exc
    return candidate


def resolve_asset_media_path(asset_id: str, filename: str, *, path: str | None = None) -> str | None:
    """Resolve a stored workspace Cast asset media file with strict directory containment."""
    aid = _validate_asset_id(asset_id)
    if media_content_type(filename) is None:
        return None
    asset_dir = _asset_media_dir(aid, path=path)
    if not os.path.isdir(asset_dir):
        return None
    real_dir = os.path.realpath(asset_dir)
    real_target = os.path.realpath(os.path.join(real_dir, filename))
    try:
        if os.path.commonpath([real_dir, real_target]) != real_dir or real_target == real_dir:
            return None
    except ValueError:
        return None
    return real_target if os.path.isfile(real_target) else None


def _resolve_annotated_image_stdlib(annotated: str) -> str | None:
    if not isinstance(annotated, str) or "\x00" in annotated:
        return None
    raw = annotated.strip()
    if not raw:
        return None
    rel, folder_type = raw, "input"
    for suffix, ftype in _ANNOTATED_FOLDERS:
        if raw.endswith(suffix):
            rel, folder_type = raw[: -(len(suffix) + 1)], ftype
            break
    if folder_type not in _ALLOWED_FOLDER_TYPES:
        return None
    if not rel or os.path.isabs(rel) or ntpath.isabs(rel) or bool(ntpath.splitdrive(rel)[0]):
        return None

    import folder_paths

    getter = getattr(folder_paths, f"get_{folder_type}_directory", None)
    base_dir = getter() if callable(getter) else folder_paths.get_directory_by_type(folder_type)
    if not isinstance(base_dir, str) or not base_dir or "\x00" in base_dir:
        return None
    try:
        candidate = folder_paths.get_annotated_filepath(raw)
    except (TypeError, ValueError, OSError):
        return None
    if not isinstance(candidate, str) or not candidate or "\x00" in candidate:
        return None
    allowed_root = os.path.realpath(base_dir)
    real_target = os.path.realpath(candidate)
    try:
        if os.path.commonpath([allowed_root, real_target]) != allowed_root:
            return None
    except ValueError:
        return None
    if real_target == allowed_root:
        return None
    return real_target if os.path.isfile(real_target) else None


def _resolve_comfy_file_stdlib(file_desc: dict[str, Any], *, label: str) -> str | None:
    import folder_paths

    if not isinstance(file_desc, dict):
        raise ValueError(f"{label} descriptor must be a JSON object.")
    filename = file_desc.get("filename")
    subfolder = file_desc.get("subfolder", "")
    folder_type = file_desc.get("type", "input")
    if not isinstance(filename, str) or not filename.strip() or "\x00" in filename:
        raise ValueError(f"{label} requires a non-empty filename.")
    if not isinstance(subfolder, str) or "\x00" in subfolder:
        raise ValueError(f"{label} subfolder must be a string.")
    if folder_type not in _ALLOWED_FOLDER_TYPES:
        raise ValueError(f"{label} folder type must be input, output, or temp.")
    root = os.path.realpath(folder_paths.get_directory_by_type(folder_type))
    found = os.path.realpath(os.path.join(root, subfolder, filename))
    is_within = getattr(folder_paths, "is_within_directory", None)
    within = is_within(root, found) if callable(is_within) else (
        os.path.commonpath([root, found]) == root
    )
    if not within or found == root:
        raise ValueError(f"H3 Timeline: a {label} must stay inside its ComfyUI folder")
    return found if os.path.isfile(found) else None


def _validate_source_extension(file_path: str, orig_name: str, *, allowed_exts: frozenset[str], label: str) -> None:
    for candidate in (orig_name, os.path.basename(file_path)):
        ext = os.path.splitext(str(candidate or "").strip())[1].lower()
        if ext and ext not in allowed_exts:
            raise ValueError(f"Unsupported {label} file extension: {ext!r}")
    real_ext = os.path.splitext(os.path.basename(file_path))[1].lower()
    if real_ext not in allowed_exts:
        raise ValueError(f"Unsupported {label} file extension: {real_ext!r}")


def _resolve_source_picture_path(spec: Any) -> tuple[str, str, str]:
    """Validate and resolve a source picture descriptor inside ComfyUI's allowed folders.

    Returns (real_path, original_filename, title).
    """
    try:
        from . import studio_pictures
    except ImportError:
        studio_pictures = None

    if isinstance(spec, str):
        found = (
            studio_pictures.resolve_annotated_image_path(spec)
            if studio_pictures is not None
            else _resolve_annotated_image_stdlib(spec)
        )
        if not found:
            raise ValueError(f"Reference picture not found or outside allowed ComfyUI folders: {spec!r}")
        orig = os.path.basename(found)
        _validate_source_extension(found, orig, allowed_exts=_ALLOWED_IMAGE_EXTS, label="reference picture")
        return found, orig, orig
    if not isinstance(spec, dict):
        raise ValueError("Reference picture entry must be a JSON object or annotated image path.")
    file_desc = spec.get("file") if isinstance(spec.get("file"), dict) else spec
    found = (
        studio_pictures.path(file_desc)
        if studio_pictures is not None
        else _resolve_comfy_file_stdlib(file_desc, label="Studio picture")
    )
    if not found:
        raise ValueError(
            f"Reference picture {file_desc.get('filename', '')!r} is missing from ComfyUI's "
            f"{file_desc.get('type', 'input')} folder."
        )
    orig = str(file_desc.get("filename") or os.path.basename(found))
    _validate_source_extension(found, orig, allowed_exts=_ALLOWED_IMAGE_EXTS, label="reference picture")
    title = _clean_text(spec.get("title") or orig, max_len=MAX_NAME, field_name="picture title") or orig
    return found, orig, title


def _resolve_source_voice_path(spec: Any) -> tuple[str, str]:
    """Validate and resolve a source voice clip descriptor inside ComfyUI's allowed folders.

    Returns (real_path, original_filename).
    """
    try:
        from . import voice_clips
    except ImportError:
        voice_clips = None

    if not isinstance(spec, dict):
        raise ValueError("Voice clip descriptor must be a JSON object.")
    file_desc = spec.get("file") if isinstance(spec.get("file"), dict) else spec
    found = (
        voice_clips.path(file_desc)
        if voice_clips is not None
        else _resolve_comfy_file_stdlib(file_desc, label="voice clip")
    )
    if not found:
        raise ValueError(
            f"Voice clip {file_desc.get('filename', '')!r} is missing from ComfyUI's "
            f"{file_desc.get('type', 'input')} folder."
        )
    orig = str(file_desc.get("filename") or os.path.basename(found))
    _validate_source_extension(found, orig, allowed_exts=_ALLOWED_AUDIO_EXTS, label="voice clip")
    return found, orig


def _parse_timeline(raw: Any) -> dict[str, Any]:
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw or "{}")
        except json.JSONDecodeError as exc:
            raise ValueError(f"Invalid timeline JSON: {exc}") from exc
    elif isinstance(raw, dict):
        parsed = raw
    else:
        raise ValueError("timeline must be a JSON object or JSON string.")
    if not isinstance(parsed, dict):
        raise ValueError("timeline must be a JSON object.")
    return parsed


def _copy_file_atomic(src_path: str, dst_path: str) -> None:
    os.makedirs(os.path.dirname(dst_path), exist_ok=True)
    tmp_path = f"{dst_path}.{uuid.uuid4().hex[:8]}.tmp"
    try:
        shutil.copy2(src_path, tmp_path)
        os.replace(tmp_path, dst_path)
    finally:
        if os.path.exists(tmp_path):
            try:
                os.unlink(tmp_path)
            except OSError:
                pass


def _matches_query(asset: dict[str, Any], q: str) -> bool:
    if not q:
        return True
    needle = q.casefold()
    parts = [
        str(asset.get("name", "")),
        str(asset.get("kind", "")),
        str(asset.get("description", "")),
        str(asset.get("voice", "")),
        *(str(tag) for tag in (asset.get("tags") or [])),
    ]
    return needle in " ".join(parts).casefold()


def _decorate_asset(asset: dict[str, Any]) -> dict[str, Any]:
    out = copy.deepcopy(asset)
    aid = out["id"]
    decorated_pics = []
    for pic in out.get("pictures") or []:
        if not isinstance(pic, dict) or not pic.get("filename"):
            continue
        item = dict(pic)
        item["media_url"] = f"/h3c/cast-assets/{aid}/media/{item['filename']}"
        decorated_pics.append(item)
    out["pictures"] = decorated_pics
    vc = out.get("voice_clip")
    if isinstance(vc, dict) and vc.get("filename"):
        vc_copy = dict(vc)
        vc_copy["media_url"] = f"/h3c/cast-assets/{aid}/media/{vc_copy['filename']}"
        out["voice_clip"] = vc_copy
    else:
        out["voice_clip"] = None
    return out


def list_assets(
    *,
    q: str = "",
    kind: str = "",
    tag: str = "",
    path: str | None = None,
) -> dict[str, Any]:
    """List workspace Cast assets with optional search, kind, and tag filters."""
    clean_q = (q or "").strip()
    clean_kind = (kind or "").strip().lower()
    if clean_kind and clean_kind not in VALID_KINDS:
        raise ValueError(f"kind must be one of: {', '.join(VALID_KINDS)}.")
    clean_tag = (tag or "").strip().casefold()

    all_assets = [_decorate_asset(item) for item in studio_db.cast_asset_list(path=path)]
    counts = {"all": len(all_assets), "character": 0, "place": 0, "prop": 0}
    tag_set: dict[str, str] = {}
    for item in all_assets:
        k = item.get("kind", "character")
        if k in counts:
            counts[k] += 1
        for t in item.get("tags") or []:
            tag_set.setdefault(t.casefold(), t)

    filtered = [
        item
        for item in all_assets
        if (not clean_kind or item.get("kind") == clean_kind)
        and (not clean_tag or any(t.casefold() == clean_tag for t in (item.get("tags") or [])))
        and _matches_query(item, clean_q)
    ]
    return {
        "ok": True,
        "assets": filtered,
        "counts": counts,
        "tags": sorted(tag_set.values(), key=str.casefold),
    }


def get_asset(asset_id: str, *, path: str | None = None) -> dict[str, Any] | None:
    if not isinstance(asset_id, str) or not asset_id.strip():
        return None
    row = studio_db.cast_asset_get(asset_id.strip(), path=path)
    return _decorate_asset(row) if row is not None else None


def create_asset(
    *,
    name: str | None = None,
    kind: str | None = None,
    description: str | None = None,
    voice: str | None = None,
    tags: Any = None,
    pictures: list[Any] | None = None,
    voice_clip: Any = None,
    timeline: dict[str, Any] | str | None = None,
    entity_id: str | None = None,
    source_project_id: str = "",
    asset_id: str | None = None,
    path: str | None = None,
) -> dict[str, Any]:
    """Create a workspace Cast asset directly or by copying an entity from a Timeline."""
    skipped_pictures: list[dict[str, str]] = []
    source_entity_id = ""
    resolved_pictures: list[tuple[str, str, str, str]] = []  # (real_path, orig_filename, title, slot_hint)
    resolved_voice: tuple[str, str, str] | None = None  # (real_path, orig_filename, slot_hint)

    if timeline is not None or entity_id is not None:
        if timeline is None or not entity_id:
            raise ValueError("Both timeline and entity_id are required when saving from a timeline entity.")
        tl = _parse_timeline(timeline)
        bible = tl.get("bible")
        if not isinstance(bible, dict) or not isinstance(bible.get("entities"), list):
            raise ValueError("Timeline does not contain a Cast bible.")
        entity = next(
            (e for e in bible["entities"] if isinstance(e, dict) and e.get("id") == entity_id),
            None,
        )
        if entity is None:
            raise LookupError(f"Cast entity not found in timeline: {entity_id}")
        source_entity_id = str(entity.get("id") or "")
        if name is None:
            name = entity.get("name")
        if kind is None:
            kind = entity.get("kind", "character")
        if description is None:
            description = entity.get("description", "")
        if voice is None:
            voice = entity.get("voice", "")

        pic_by_slot = {
            pic["slot"]: pic
            for pic in (tl.get("pictures") or [])
            if isinstance(pic, dict) and isinstance(pic.get("slot"), str)
        }
        if pictures is None:
            for slot in entity.get("pictures") or []:
                if not isinstance(slot, str):
                    continue
                studio_pic = pic_by_slot.get(slot)
                if studio_pic is None:
                    skipped_pictures.append({"slot": slot, "reason": "wired_or_unmanaged_slot"})
                    continue
                real_p, orig, title = _resolve_source_picture_path(studio_pic)
                resolved_pictures.append((real_p, orig, title, slot))
        if voice_clip is None and entity.get("kind") == "character" and entity.get("voice_clip"):
            vc_slot = entity["voice_clip"]
            vc_entry = next(
                (
                    clip
                    for clip in (tl.get("voice_clips") or [])
                    if isinstance(clip, dict) and clip.get("slot") == vc_slot
                ),
                None,
            )
            if vc_entry is not None:
                v_path, v_orig = _resolve_source_voice_path(vc_entry)
                resolved_voice = (v_path, v_orig, str(vc_slot))

    clean_name = _normalize_name(name)
    clean_kind = _normalize_kind(kind)
    clean_description = _normalize_description(description)
    clean_voice = _normalize_voice(voice)
    clean_tags = _normalize_tags(tags)
    clean_source_project = _clean_text(source_project_id, max_len=MAX_SOURCE_ID, field_name="source_project_id")

    if pictures is not None:
        if not isinstance(pictures, list):
            raise ValueError("pictures must be a list.")
        if len(pictures) > MAX_PICTURES:
            raise ValueError(f"At most {MAX_PICTURES} reference pictures are allowed per Cast asset.")
        for pic_spec in pictures:
            real_p, orig, title = _resolve_source_picture_path(pic_spec)
            slot_hint = str(pic_spec.get("slot", "")) if isinstance(pic_spec, dict) else ""
            resolved_pictures.append((real_p, orig, title, slot_hint))

    if len(resolved_pictures) > MAX_PICTURES:
        raise ValueError(f"At most {MAX_PICTURES} reference pictures are allowed per Cast asset.")

    if voice_clip is not None:
        if clean_kind != "character":
            raise ValueError("Only character Cast assets can store a voice clip.")
        v_path, v_orig = _resolve_source_voice_path(voice_clip)
        v_slot_hint = str(voice_clip.get("slot", "")) if isinstance(voice_clip, dict) else ""
        resolved_voice = (v_path, v_orig, v_slot_hint)
    elif clean_kind != "character":
        resolved_voice = None

    if asset_id is not None and str(asset_id).strip():
        aid = _validate_asset_id(asset_id)
    else:
        aid = f"cast_{uuid.uuid4().hex[:12]}"

    # Fail fast before touching the filesystem if an asset with this ID (case-insensitive) already exists.
    if studio_db.cast_asset_exists_ci(aid, path=path):
        raise FileExistsError(f"Cast asset already exists: {aid}")

    dest_dir = _asset_media_dir(aid, path=path)
    if os.path.exists(dest_dir):
        raise FileExistsError(f"Cast asset media directory already exists: {aid}")
    stored_pictures: list[dict[str, Any]] = []
    stored_voice: dict[str, Any] | None = None
    staging_dir: str | None = None
    inserted_row = False

    try:
        if resolved_pictures or resolved_voice is not None:
            os.makedirs(os.path.dirname(dest_dir), exist_ok=True)
            staging_dir = os.path.join(os.path.dirname(dest_dir), f".staging_{aid}_{uuid.uuid4().hex[:8]}")
            os.makedirs(staging_dir, exist_ok=False)
            for idx, (src_path, orig_name, title, slot_hint) in enumerate(resolved_pictures, 1):
                dst_name = _safe_filename(
                    orig_name,
                    prefix=f"pic_{idx:02d}",
                    default_ext=".png",
                    allowed_exts=_ALLOWED_IMAGE_EXTS,
                )
                dst_path = os.path.join(staging_dir, dst_name)
                _copy_file_atomic(src_path, dst_path)
                entry: dict[str, Any] = {
                    "filename": dst_name,
                    "original_filename": orig_name,
                    "title": title,
                }
                if slot_hint:
                    entry["slot_hint"] = slot_hint
                stored_pictures.append(entry)
            if resolved_voice is not None:
                src_voice, orig_voice, v_slot_hint = resolved_voice
                dst_voice_name = _safe_filename(
                    orig_voice,
                    prefix="voice",
                    default_ext=".wav",
                    allowed_exts=_ALLOWED_AUDIO_EXTS,
                )
                dst_voice_path = os.path.join(staging_dir, dst_voice_name)
                _copy_file_atomic(src_voice, dst_voice_path)
                stored_voice = {
                    "filename": dst_voice_name,
                    "original_filename": orig_voice,
                }
                if v_slot_hint:
                    stored_voice["slot_hint"] = v_slot_hint

        row = studio_db.cast_asset_insert(
            aid,
            name=clean_name,
            kind=clean_kind,
            description=clean_description,
            voice=clean_voice,
            tags=clean_tags,
            pictures=stored_pictures,
            voice_clip=stored_voice,
            source_project_id=clean_source_project,
            source_entity_id=source_entity_id,
            path=path,
        )
        inserted_row = True

        if staging_dir is not None:
            if os.path.exists(dest_dir):
                raise FileExistsError(f"Cast asset media directory already exists: {aid}")
            try:
                os.rename(staging_dir, dest_dir)
            except FileExistsError as exc:
                raise FileExistsError(f"Cast asset media directory already exists: {aid}") from exc
            except OSError as exc:
                if os.path.exists(dest_dir):
                    raise FileExistsError(f"Cast asset media directory already exists: {aid}") from exc
                raise
            staging_dir = None
    except BaseException:
        if staging_dir is not None and os.path.isdir(staging_dir):
            shutil.rmtree(staging_dir, ignore_errors=True)
        if inserted_row:
            try:
                studio_db.cast_asset_delete(aid, path=path)
            except Exception:
                pass
        raise

    return {
        "ok": True,
        "asset": _decorate_asset(row),
        "skipped_pictures": skipped_pictures,
    }


def update_asset(
    asset_id: str,
    *,
    name: str | None = None,
    kind: str | None = None,
    description: str | None = None,
    voice: str | None = None,
    tags: Any = None,
    path: str | None = None,
) -> dict[str, Any]:
    """Update metadata of a workspace Cast asset without affecting existing projects."""
    aid = _validate_asset_id(asset_id)
    next_name = None if name is None else _normalize_name(name)
    next_kind = None if kind is None else _normalize_kind(kind)
    next_description = None if description is None else _normalize_description(description)
    next_voice = None if voice is None else _normalize_voice(voice)
    next_tags = None if tags is None else _normalize_tags(tags)

    orphaned_voice_files: list[str] = []

    def _merge(existing: dict[str, Any]) -> dict[str, Any]:
        merged_kind = existing["kind"] if next_kind is None else next_kind
        existing_voice_clip = existing.get("voice_clip")
        merged_voice_clip = existing_voice_clip if merged_kind == "character" else None
        if (
            merged_kind != "character"
            and isinstance(existing_voice_clip, dict)
            and isinstance(existing_voice_clip.get("filename"), str)
            and existing_voice_clip["filename"]
        ):
            orphaned_voice_files.append(existing_voice_clip["filename"])
        return {
            "name": existing["name"] if next_name is None else next_name,
            "kind": merged_kind,
            "description": existing["description"] if next_description is None else next_description,
            "voice": existing["voice"] if next_voice is None else next_voice,
            "tags": existing["tags"] if next_tags is None else next_tags,
            "pictures": existing.get("pictures") or [],
            "voice_clip": merged_voice_clip,
        }

    row = studio_db.cast_asset_update(aid, _merge, path=path)
    for orphan_name in orphaned_voice_files:
        orphan_path = resolve_asset_media_path(aid, orphan_name, path=path)
        if orphan_path is not None:
            try:
                os.unlink(orphan_path)
            except OSError:
                pass
    return {"ok": True, "asset": _decorate_asset(row)}


def delete_asset(asset_id: str, *, path: str | None = None) -> dict[str, Any]:
    """Delete a workspace Cast asset and its stored workspace media without affecting projects."""
    aid = _validate_asset_id(asset_id)
    deleted = studio_db.cast_asset_delete(aid, path=path)
    if not deleted:
        raise LookupError(f"Cast asset not found: {aid}")
    asset_dir = _asset_media_dir(aid, path=path)
    if os.path.isdir(asset_dir):
        shutil.rmtree(asset_dir, ignore_errors=True)
    return {"ok": True, "deleted": True, "id": aid}


def _collect_strings(obj: Any, out: list[str]) -> None:
    if isinstance(obj, str):
        out.append(obj)
    elif isinstance(obj, dict):
        for val in obj.values():
            _collect_strings(val, out)
    elif isinstance(obj, (list, tuple)):
        for item in obj:
            _collect_strings(item, out)


def _add_slot(used: set[str], value: Any) -> None:
    if isinstance(value, str):
        norm = value.strip().lstrip("@").lower()
        if norm:
            used.add(norm)


def _mentioned_slots(timeline: dict[str, Any]) -> set[str]:
    used: set[str] = set()
    texts: list[str] = []
    _collect_strings(timeline.get("prompt"), texts)
    for box in timeline.get("boxes") or []:
        if isinstance(box, dict):
            _collect_strings(box.get("prompt"), texts)
            if box.get("prompt_spec") is not None:
                _collect_strings(box.get("prompt_spec"), texts)
            for layer in box.get("layers") or []:
                if isinstance(layer, dict):
                    _collect_strings(layer.get("prompt"), texts)
                    if layer.get("prompt_spec") is not None:
                        _collect_strings(layer.get("prompt_spec"), texts)
            for patch in box.get("patches") or []:
                if isinstance(patch, dict):
                    _collect_strings(patch.get("prompt"), texts)
                    if patch.get("prompt_spec") is not None:
                        _collect_strings(patch.get("prompt_spec"), texts)
    for bridge in timeline.get("bridges") or []:
        if isinstance(bridge, dict):
            _collect_strings(bridge.get("prompt"), texts)
            if bridge.get("prompt_spec") is not None:
                _collect_strings(bridge.get("prompt_spec"), texts)
    bible = timeline.get("bible")
    if isinstance(bible, dict):
        for entity in bible.get("entities") or []:
            if isinstance(entity, dict):
                _collect_strings(entity.get("description"), texts)
                _collect_strings(entity.get("voice"), texts)
                for look in entity.get("looks") or []:
                    if isinstance(look, dict):
                        _collect_strings(look.get("description"), texts)
    for text in texts:
        for match in _MENTION_RE.finditer(text):
            used.add(match.group(1).lower())
    return used


def _remap_mentions(text: str, slot_map: dict[str, str]) -> str:
    if not text or not slot_map:
        return text
    norm_map = {k.strip().lstrip("@").lower(): v for k, v in slot_map.items() if isinstance(k, str) and k.strip()}
    if not norm_map:
        return text
    return _MENTION_RE.sub(
        lambda m: f"@{norm_map[m.group(1).lower()]}" if m.group(1).lower() in norm_map else m.group(0),
        text,
    )


def free_picture_slot(timeline: dict[str, Any], *, extra_used: set[str] | None = None) -> str:
    """Return the first unused Studio picture slot from image17 upward."""
    used: set[str] = set()
    for slot in extra_used or ():
        _add_slot(used, slot)
    for pic in timeline.get("pictures") or []:
        if isinstance(pic, dict):
            _add_slot(used, pic.get("slot"))
    for slot in timeline.get("disabled_refs") or []:
        _add_slot(used, slot)
    replacements = timeline.get("reference_replacements")
    if isinstance(replacements, dict):
        for key, val in replacements.items():
            _add_slot(used, key)
            if isinstance(val, dict):
                _add_slot(used, val.get("source"))
    ref_descs = timeline.get("reference_descriptions")
    if isinstance(ref_descs, dict):
        for key in ref_descs:
            _add_slot(used, key)
    for ref in timeline.get("refmods") or []:
        if isinstance(ref, dict):
            _add_slot(used, ref.get("slot"))
    for plate in timeline.get("plates") or []:
        if isinstance(plate, dict):
            _add_slot(used, plate.get("slot"))
    for box in timeline.get("boxes") or []:
        if not isinstance(box, dict):
            continue
        _add_slot(used, box.get("first"))
        _add_slot(used, box.get("last"))
        for change in box.get("plate_changes") or []:
            if isinstance(change, dict):
                _add_slot(used, change.get("slot"))
        for layer in box.get("layers") or []:
            if isinstance(layer, dict):
                _add_slot(used, layer.get("first"))
                _add_slot(used, layer.get("last"))
    bible = timeline.get("bible")
    if isinstance(bible, dict):
        for entity in bible.get("entities") or []:
            if not isinstance(entity, dict):
                continue
            for slot in entity.get("pictures") or []:
                _add_slot(used, slot)
            for look in entity.get("looks") or []:
                if isinstance(look, dict):
                    for slot in look.get("pictures") or []:
                        _add_slot(used, slot)
    used |= _mentioned_slots(timeline)

    number = STUDIO_PICTURES_FROM
    while f"image{number}" in used:
        number += 1
    return f"image{number}"


def free_voice_slot(timeline: dict[str, Any], *, extra_used: set[str] | None = None) -> str:
    """Return the first unused voice clip slot from audio4 upward."""
    used: set[str] = set()
    for slot in extra_used or ():
        _add_slot(used, slot)
    for clip in timeline.get("audio_clips") or []:
        if isinstance(clip, dict):
            _add_slot(used, clip.get("slot"))
    for clip in timeline.get("voice_clips") or []:
        if isinstance(clip, dict):
            _add_slot(used, clip.get("slot"))
    for slot in timeline.get("disabled_refs") or []:
        _add_slot(used, slot)
    replacements = timeline.get("reference_replacements")
    if isinstance(replacements, dict):
        for key, val in replacements.items():
            _add_slot(used, key)
            if isinstance(val, dict):
                _add_slot(used, val.get("source"))
    ref_descs = timeline.get("reference_descriptions")
    if isinstance(ref_descs, dict):
        for key in ref_descs:
            _add_slot(used, key)
    for ref in timeline.get("refmods") or []:
        if isinstance(ref, dict):
            _add_slot(used, ref.get("slot"))
    bible = timeline.get("bible")
    if isinstance(bible, dict):
        for entity in bible.get("entities") or []:
            if isinstance(entity, dict):
                _add_slot(used, entity.get("voice_clip"))
    timed_text = timeline.get("timed_text")
    if isinstance(timed_text, dict):
        _add_slot(used, timed_text.get("audio_slot"))
    for lane in timeline.get("text_lanes") or []:
        if isinstance(lane, dict):
            att = lane.get("attachment")
            if isinstance(att, dict):
                _add_slot(used, att.get("audio_slot"))
    dialogue = timeline.get("dialogue")
    if isinstance(dialogue, dict):
        for cue in dialogue.get("cues") or []:
            if isinstance(cue, dict):
                rec = cue.get("recording")
                if isinstance(rec, dict):
                    _add_slot(used, rec.get("slot"))
    used |= _mentioned_slots(timeline)

    number = VOICE_CLIPS_FROM
    while f"audio{number}" in used:
        number += 1
    return f"audio{number}"


def _next_entity_number(bible: dict[str, Any]) -> int:
    highest = 0
    for entity in bible.get("entities") or []:
        if not isinstance(entity, dict):
            continue
        eid = entity.get("id")
        if isinstance(eid, str) and _ENTITY_ID_RE.fullmatch(eid):
            highest = max(highest, int(eid[1:]))
    raw_next = bible.get("next")
    next_val = raw_next if type(raw_next) is int and raw_next >= 1 else 1
    return max(highest + 1, next_val)


def _copy_asset_file_to_input(
    src_path: str,
    original_filename: str,
    *,
    prefix: str,
    default_ext: str,
    allowed_exts: frozenset[str],
) -> tuple[dict[str, str], str]:
    """Copy a workspace Cast asset media file into ComfyUI's input/h3c_cast_imports/ folder."""
    import folder_paths

    input_root = os.path.realpath(folder_paths.get_input_directory())
    target_dir = os.path.realpath(os.path.join(input_root, IMPORT_SUBFOLDER))
    try:
        if os.path.commonpath([input_root, target_dir]) != input_root:
            raise ValueError("Import destination escaped ComfyUI input directory.")
    except ValueError as exc:
        raise ValueError("Import destination escaped ComfyUI input directory.") from exc

    token = uuid.uuid4().hex[:10]
    filename = _safe_filename(
        original_filename,
        prefix=f"{prefix}_{token}",
        default_ext=default_ext,
        allowed_exts=allowed_exts,
    )
    dst_path = os.path.realpath(os.path.join(target_dir, filename))
    try:
        if os.path.commonpath([target_dir, dst_path]) != target_dir:
            raise ValueError("Import file path escaped ComfyUI input directory.")
    except ValueError as exc:
        raise ValueError("Import file path escaped ComfyUI input directory.") from exc

    _copy_file_atomic(src_path, dst_path)
    return (
        {
            "filename": filename,
            "subfolder": IMPORT_SUBFOLDER,
            "type": "input",
        },
        dst_path,
    )


def import_assets(
    *,
    asset_ids: list[str],
    timeline: dict[str, Any] | str,
    path: str | None = None,
) -> dict[str, Any]:
    """Import one or more workspace Cast assets into a Timeline as independent copies.

    Allocates fresh entity IDs (`eN`), unused Studio picture slots (`image17+`), and
    unused voice clip slots (`audio4+`), copying media into ComfyUI's `input` folder so
    projects remain self-contained snapshots. Never modifies `boxes` or existing clip prompts.
    """
    if not isinstance(asset_ids, list) or not asset_ids:
        raise ValueError("asset_ids must be a non-empty list of Cast asset IDs.")
    clean_ids = [_validate_asset_id(aid) for aid in asset_ids]
    tl = copy.deepcopy(_parse_timeline(timeline))

    # Load all requested assets first so a missing ID fails atomically before copying media.
    assets: list[dict[str, Any]] = []
    for aid in clean_ids:
        asset = studio_db.cast_asset_get(aid, path=path)
        if asset is None:
            raise LookupError(f"Cast asset not found: {aid}")
        assets.append(asset)

    raw_bible = tl.get("bible")
    bible = copy.deepcopy(raw_bible) if isinstance(raw_bible, dict) else {"entities": [], "next": 1}
    if not isinstance(bible.get("entities"), list):
        bible["entities"] = []
    pictures = copy.deepcopy(tl.get("pictures")) if isinstance(tl.get("pictures"), list) else []
    voice_clips_list = copy.deepcopy(tl.get("voice_clips")) if isinstance(tl.get("voice_clips"), list) else []

    working_tl = copy.deepcopy(tl)
    working_tl["bible"] = bible
    working_tl["pictures"] = pictures
    working_tl["voice_clips"] = voice_clips_list

    imported: list[dict[str, Any]] = []
    used_pic_slots: set[str] = set()
    used_voice_slots: set[str] = set()
    copied_paths: list[str] = []

    try:
        for asset in assets:
            aid = asset["id"]
            next_num = _next_entity_number(bible)
            new_entity_id = f"e{next_num}"
            bible["next"] = next_num + 1

            slot_remap: dict[str, str] = {}
            assigned_pictures: list[str] = []
            for pic in asset.get("pictures") or []:
                if not isinstance(pic, dict) or not pic.get("filename"):
                    continue
                src_pic = resolve_asset_media_path(aid, pic["filename"], path=path)
                if src_pic is None:
                    continue
                slot = free_picture_slot(working_tl, extra_used=used_pic_slots)
                used_pic_slots.add(slot)
                file_desc, dst_path = _copy_asset_file_to_input(
                    src_pic,
                    pic.get("original_filename") or pic["filename"],
                    prefix=f"cast_{new_entity_id}",
                    default_ext=".png",
                    allowed_exts=_ALLOWED_IMAGE_EXTS,
                )
                copied_paths.append(dst_path)
                title = str(pic.get("title") or pic.get("original_filename") or asset["name"])
                pictures.append({"slot": slot, "file": file_desc, "title": title})
                assigned_pictures.append(slot)
                if isinstance(pic.get("slot_hint"), str) and pic["slot_hint"]:
                    slot_remap[pic["slot_hint"]] = slot

            assigned_voice_slot: str | None = None
            vc = asset.get("voice_clip")
            if asset.get("kind") == "character" and isinstance(vc, dict) and vc.get("filename"):
                src_voice = resolve_asset_media_path(aid, vc["filename"], path=path)
                if src_voice is not None:
                    v_slot = free_voice_slot(working_tl, extra_used=used_voice_slots)
                    used_voice_slots.add(v_slot)
                    file_desc, dst_path = _copy_asset_file_to_input(
                        src_voice,
                        vc.get("original_filename") or vc["filename"],
                        prefix=f"voice_{new_entity_id}",
                        default_ext=".wav",
                        allowed_exts=_ALLOWED_AUDIO_EXTS,
                    )
                    copied_paths.append(dst_path)
                    voice_clips_list.append({"slot": v_slot, "file": file_desc})
                    assigned_voice_slot = v_slot
                    if isinstance(vc.get("slot_hint"), str) and vc["slot_hint"]:
                        slot_remap[vc["slot_hint"]] = v_slot

            description = _remap_mentions(asset.get("description") or "", slot_remap)
            voice_notes = _remap_mentions(asset.get("voice") or "", slot_remap)
            entity: dict[str, Any] = {
                "id": new_entity_id,
                "kind": asset["kind"],
                "name": asset["name"],
                "pictures": assigned_pictures,
                "description": description,
                "looks": [],
            }
            if voice_notes:
                entity["voice"] = voice_notes
            if assigned_voice_slot is not None:
                entity["voice_clip"] = assigned_voice_slot

            bible["entities"].append(entity)
            imported.append(
                {
                    "asset_id": aid,
                    "entity_id": new_entity_id,
                    "name": entity["name"],
                    "kind": entity["kind"],
                    "pictures": assigned_pictures,
                    "voice_clip": assigned_voice_slot,
                }
            )

        # Validate the resulting bible and voice clip references against story_bible invariants when available.
        try:
            from . import story_bible
        except ImportError:
            story_bible = None
        if story_bible is not None:
            story_bible.entities(bible)
            story_bible.held_voices(bible, working_tl)
    except BaseException:
        for copied in copied_paths:
            try:
                if os.path.isfile(copied):
                    os.unlink(copied)
            except OSError:
                pass
        raise

    return {
        "ok": True,
        "bible": bible,
        "pictures": pictures,
        "voice_clips": voice_clips_list,
        "imported": imported,
    }
