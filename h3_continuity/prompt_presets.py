"""Workspace-persisted and built-in read-only prompt presets & visual style moodboards.

Presets store partial canonical `prompt_spec` shot fields (`style`, `composition`,
`camera_chain`, `lighting`), optional workspace-stored style reference images (up to 16),
and optional per-clip LoRA overrides (`clip_loras`) so creators and agents can reuse
complete visual looks across clips and projects without overwriting narrative
`subject_state`, `action_chain`, or `dialogue`.
"""

from __future__ import annotations

import copy
import math
import ntpath
import os
import re
import shutil
from typing import Any
import uuid

from . import cast_library, prompt_spec, studio_db

BUILTIN_PREFIX = "builtin:"
MAX_TITLE = 120
MAX_CATEGORY = 40
MAX_DESCRIPTION = 400
MAX_FIELD_TEXT = 1000
MAX_STYLE_IMAGES = 16
MAX_CLIP_LORAS = 16
MAX_LORA_NAME = 260
MEDIA_DIRNAME = "prompt_presets"
IMPORT_SUBFOLDER = "h3c_preset_imports"

_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")
_SAFE_FILENAME_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9._-]{0,179}[A-Za-z0-9_-])?$")
_SLUG_RE = re.compile(r"[^A-Za-z0-9._-]+")
_IMAGE_MENTION_RE = re.compile(r"(?<![\w@])@(image[1-9]\d*)(?!\w)", re.IGNORECASE)
_SLOT_RE = re.compile(r"^image[1-9]\d*$")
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
_ALLOWED_IMAGE_EXTS = frozenset(_IMAGE_CONTENT_TYPES)

ALLOWED_COMPOSITION_KEYS = frozenset({"framing_id", "shot_size", "framing"})
ALLOWED_CAMERA_KEYS = frozenset(
    {
        "movement_id",
        "variant_id",
        "position",
        "movement",
        "direction",
        "speed",
        "amplitude",
        "subject_followed",
        "secondary_movement_id",
        "secondary_variant_id",
        "secondary_movement",
        "secondary_direction",
        "focus",
        "depth_of_field",
    }
)
CAMERA_MOTION_RESET_KEYS = (
    "movement_id",
    "variant_id",
    "movement",
    "direction",
    "speed",
    "amplitude",
    "secondary_movement_id",
    "secondary_variant_id",
    "secondary_movement",
    "secondary_direction",
)
ALLOWED_LIGHTING_KEYS = frozenset(
    {
        "lighting",
        "light_direction",
        "colour_contrast",
        "reflections",
        "atmosphere",
        "materials",
    }
)

BUILTIN_PRESETS: tuple[dict[str, Any], ...] = (
    {
        "id": "builtin:warm-golden-hour",
        "title": "Warm Golden Hour",
        "category": "look",
        "description": "Warm golden hour cinema look with amber key light and slow push-in.",
        "builtin": True,
        "fields": {
            "style": "Live-action cinema, warm amber color grade, rich natural texture",
            "lighting": {
                "lighting": "Warm golden hour key, soft bounced fill, rim highlight",
                "light_direction": "Low warm directional backlight",
                "atmosphere": "Soft golden haze",
            },
            "camera_chain": {
                "movement_id": "move-push-pull",
                "movement": "Push in",
                "speed": "slow",
                "depth_of_field": "Shallow depth of field",
            },
        },
        "style_images": [],
        "clip_loras": [],
        "created": 0.0,
        "updated": 0.0,
    },
    {
        "id": "builtin:crisp-studio-product",
        "title": "Crisp Studio Product",
        "category": "look",
        "description": "Clean commercial digital look with soft even studio lighting and gentle orbit.",
        "builtin": True,
        "fields": {
            "style": "Modern digital",
            "composition": {
                "shot_size": "Medium close-up",
                "framing": "Centered hero composition with clean studio backdrop",
            },
            "lighting": {
                "lighting": "Soft even key",
                "colour_contrast": "Clean neutral contrast with crisp specular highlights",
                "reflections": "Controlled softbox reflections",
            },
            "camera_chain": {
                "movement_id": "move-orbit-360",
                "movement": "Orbit",
                "speed": "slow",
                "depth_of_field": "Crisp focus on subject with softly separated background",
            },
        },
        "style_images": [],
        "clip_loras": [],
        "created": 0.0,
        "updated": 0.0,
    },
    {
        "id": "builtin:handheld-documentary",
        "title": "Handheld Documentary",
        "category": "look",
        "description": "Natural live-action realism with daylight lighting and organic handheld motion.",
        "builtin": True,
        "fields": {
            "style": "Live-action",
            "lighting": {
                "lighting": "Natural daylight",
                "colour_contrast": "True-to-life documentary tones",
            },
            "camera_chain": {
                "movement_id": "move-handheld",
                "movement": "Handheld",
                "amplitude": "small",
                "focus": "Natural reactive focus",
            },
        },
        "style_images": [],
        "clip_loras": [],
        "created": 0.0,
        "updated": 0.0,
    },
    {
        "id": "builtin:moody-neon-noir",
        "title": "Moody Neon Noir",
        "category": "lighting",
        "description": "High-contrast nocturnal look with side key lighting and wet surface reflections.",
        "builtin": True,
        "fields": {
            "style": "Neo-noir live-action cinematography, deep shadows, crisp nocturnal detail",
            "lighting": {
                "lighting": "Side light",
                "colour_contrast": "High contrast cool shadows and warm neon accents",
                "reflections": "Glossy wet reflections",
                "atmosphere": "Light nocturnal mist",
            },
        },
        "style_images": [],
        "clip_loras": [],
        "created": 0.0,
        "updated": 0.0,
    },
    {
        "id": "builtin:locked-dialogue-frame",
        "title": "Locked Dialogue Frame",
        "category": "camera",
        "description": "Eye-level over-the-shoulder framing with a locked-off camera and shallow focus.",
        "builtin": True,
        "fields": {
            "composition": {
                "shot_size": "Medium close-up",
                "framing": "Over-the-shoulder framing with balanced eyeline",
            },
            "camera_chain": {
                "movement_id": "move-static",
                "movement": "Static",
                "depth_of_field": "Shallow depth of field isolating the speaker",
            },
        },
        "style_images": [],
        "clip_loras": [],
        "created": 0.0,
        "updated": 0.0,
    },
)

_BUILTIN_BY_ID: dict[str, dict[str, Any]] = {p["id"]: p for p in BUILTIN_PRESETS}


def _clean_text(value: Any, *, max_len: int, field_name: str) -> str:
    if value is None:
        return ""
    if not isinstance(value, str):
        raise ValueError(f"{field_name} must be a string.")
    cleaned = value.strip()
    if len(cleaned) > max_len:
        raise ValueError(f"{field_name} must be at most {max_len} characters.")
    return cleaned


def _normalize_subdict(raw: Any, allowed_keys: frozenset[str], section: str) -> dict[str, str]:
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ValueError(f"fields.{section} must be a JSON object.")
    cleaned: dict[str, str] = {}
    for key, val in raw.items():
        if key not in allowed_keys:
            raise ValueError(f"Unsupported key {key!r} in fields.{section}.")
        text = _clean_text(val, max_len=MAX_FIELD_TEXT, field_name=f"fields.{section}.{key}")
        if text:
            cleaned[key] = text
    return cleaned


def normalize_preset_fields(fields: Any, *, allow_empty: bool = False) -> dict[str, Any]:
    """Validate and normalize partial prompt_spec shot fields."""
    if fields is None and allow_empty:
        return {}
    if not isinstance(fields, dict):
        raise ValueError("Preset fields must be a JSON object.")
    allowed_top = {"style", "composition", "camera_chain", "lighting"}
    unknown = sorted(set(fields.keys()) - allowed_top)
    if unknown:
        raise ValueError(
            f"Unsupported preset field group(s): {', '.join(unknown)}. "
            "Allowed groups: style, composition, camera_chain, lighting."
        )
    out: dict[str, Any] = {}
    if "style" in fields:
        style = _clean_text(fields.get("style"), max_len=MAX_FIELD_TEXT, field_name="fields.style")
        if style:
            out["style"] = style
    if "composition" in fields:
        comp = _normalize_subdict(fields.get("composition"), ALLOWED_COMPOSITION_KEYS, "composition")
        if comp:
            out["composition"] = comp
    if "camera_chain" in fields:
        cam = _normalize_subdict(fields.get("camera_chain"), ALLOWED_CAMERA_KEYS, "camera_chain")
        if "speed" in cam:
            cam["speed"] = cam["speed"].lower()
            if cam["speed"] not in prompt_spec.SPEED_ENUM:
                allowed = ", ".join(v for v in prompt_spec.SPEED_ENUM if v)
                raise ValueError(f"fields.camera_chain.speed must be one of: {allowed}.")
        if "amplitude" in cam:
            cam["amplitude"] = cam["amplitude"].lower()
            if cam["amplitude"] not in prompt_spec.AMPLITUDE_ENUM:
                allowed = ", ".join(v for v in prompt_spec.AMPLITUDE_ENUM if v)
                raise ValueError(f"fields.camera_chain.amplitude must be one of: {allowed}.")
        if cam:
            out["camera_chain"] = cam
    if "lighting" in fields:
        light = _normalize_subdict(fields.get("lighting"), ALLOWED_LIGHTING_KEYS, "lighting")
        if light:
            out["lighting"] = light
    if not out and not allow_empty:
        raise ValueError("Preset must include at least one non-empty style, composition, camera_chain, or lighting field.")
    return out


def normalize_clip_loras(clip_loras: Any) -> list[dict[str, Any]]:
    """Validate and normalize optional per-clip LoRA overrides for a visual style moodboard."""
    if clip_loras is None:
        return []
    if not isinstance(clip_loras, (list, tuple)):
        raise ValueError("clip_loras must be a list of LoRA override objects.")
    if len(clip_loras) > MAX_CLIP_LORAS:
        raise ValueError(f"At most {MAX_CLIP_LORAS} clip LoRAs are allowed per moodboard.")
    normalized: list[dict[str, Any]] = []
    for idx, item in enumerate(clip_loras):
        if not isinstance(item, dict):
            raise ValueError(f"clip_loras[{idx}] must be a JSON object.")
        raw_name = item.get("name")
        if not isinstance(raw_name, str) or "\x00" in raw_name:
            raise ValueError(f"clip_loras[{idx}].name must be a non-empty string.")
        name = raw_name.strip()
        if not name or name == "None":
            raise ValueError(f"clip_loras[{idx}].name must be a non-empty LoRA filename.")
        if len(name) > MAX_LORA_NAME:
            raise ValueError(f"clip_loras[{idx}].name must be at most {MAX_LORA_NAME} characters.")

        sm_raw = item.get("strength_model", 1.0)
        if isinstance(sm_raw, bool) or not isinstance(sm_raw, (int, float)) or not math.isfinite(float(sm_raw)):
            raise ValueError(f"clip_loras[{idx}].strength_model must be a finite number.")
        entry: dict[str, Any] = {
            "name": name,
            "strength_model": float(sm_raw),
            "enabled": bool(item.get("enabled", True)),
        }
        sc_raw = item.get("strength_clip")
        if sc_raw is not None and sc_raw != "":
            if isinstance(sc_raw, bool) or not isinstance(sc_raw, (int, float)) or not math.isfinite(float(sc_raw)):
                raise ValueError(f"clip_loras[{idx}].strength_clip must be a finite number.")
            entry["strength_clip"] = float(sc_raw)
        normalized.append(entry)
    return normalized


def _normalize_title(title: Any) -> str:
    cleaned = _clean_text(title, max_len=MAX_TITLE, field_name="title")
    if not cleaned:
        raise ValueError("Preset title is required.")
    return cleaned


def _normalize_category(category: Any) -> str:
    cleaned = _clean_text(category, max_len=MAX_CATEGORY, field_name="category").lower()
    return cleaned or "look"


def _normalize_description(description: Any) -> str:
    return _clean_text(description, max_len=MAX_DESCRIPTION, field_name="description")


def _validate_workspace_id(preset_id: Any) -> str:
    if not isinstance(preset_id, str) or not preset_id.strip():
        raise ValueError("Preset id must be a non-empty string.")
    cleaned = preset_id.strip()
    if cleaned.startswith(BUILTIN_PREFIX) or cleaned in _BUILTIN_BY_ID:
        raise ValueError("Built-in presets are read-only and cannot be modified or deleted.")
    if (
        not _ID_RE.fullmatch(cleaned)
        or ".." in cleaned
        or cleaned.endswith(".")
        or cleaned.upper() in _WINDOWS_RESERVED_NAMES
    ):
        raise ValueError(f"Invalid preset id: {preset_id!r}")
    return cleaned


def media_content_type(filename: str) -> str | None:
    """Return a safe allowlisted image MIME type for a stored preset media filename, or None."""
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
    return _IMAGE_CONTENT_TYPES.get(ext)


def _safe_image_filename(raw_name: str, *, prefix: str, default_ext: str = ".png") -> str:
    base = ntpath.basename(os.path.basename(str(raw_name or "").strip()))
    stem, ext = os.path.splitext(base)
    clean_stem = _SLUG_RE.sub("_", stem).strip("._-") or "style"
    clean_ext = _SLUG_RE.sub("", ext.lower()).rstrip(".")
    if not clean_ext.startswith(".") or clean_ext not in _ALLOWED_IMAGE_EXTS:
        clean_ext = default_ext
    candidate = f"{prefix}_{clean_stem[:60]}{clean_ext}"
    if not _SAFE_FILENAME_RE.fullmatch(candidate):
        candidate = f"{prefix}{clean_ext}"
    return candidate


def media_root(*, path: str | None = None) -> str:
    """Persistent workspace folder storing copied moodboard style images (survives project deletion)."""
    target_db = path or studio_db.db_path()
    base = os.path.dirname(os.path.abspath(target_db))
    return os.path.join(base, MEDIA_DIRNAME)


def _preset_media_dir(preset_id: str, *, path: str | None = None) -> str:
    pid = _validate_workspace_id(preset_id)
    root = os.path.realpath(media_root(path=path))
    candidate = os.path.realpath(os.path.join(root, pid))
    try:
        if os.path.commonpath([root, candidate]) != root or candidate == root:
            raise ValueError(f"Invalid preset media path for {pid!r}")
    except ValueError as exc:
        raise ValueError(f"Invalid preset media path for {pid!r}") from exc
    return candidate


def resolve_preset_media_path(preset_id: str, filename: str, *, path: str | None = None) -> str | None:
    """Resolve a stored workspace moodboard image file with strict directory containment."""
    pid = _validate_workspace_id(preset_id)
    if media_content_type(filename) is None:
        return None
    preset_dir = _preset_media_dir(pid, path=path)
    if not os.path.isdir(preset_dir):
        return None
    real_dir = os.path.realpath(preset_dir)
    real_target = os.path.realpath(os.path.join(real_dir, filename))
    try:
        if os.path.commonpath([real_dir, real_target]) != real_dir or real_target == real_dir:
            return None
    except ValueError:
        return None
    return real_target if os.path.isfile(real_target) else None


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


def _cleanup_written_files(paths: list[str], *, remove_empty_dir: str | None = None) -> None:
    for created in paths:
        try:
            if os.path.isfile(created):
                os.unlink(created)
        except OSError:
            pass
    if remove_empty_dir and os.path.isdir(remove_empty_dir):
        try:
            if not os.listdir(remove_empty_dir):
                os.rmdir(remove_empty_dir)
        except OSError:
            pass


def _stage_style_images(
    preset_id: str,
    style_images: Any,
    *,
    existing_images: list[dict[str, Any]] | None = None,
    path: str | None = None,
) -> tuple[list[dict[str, Any]], list[str]]:
    """Validate and copy style reference images into workspace storage for `preset_id`.

    Returns `(records, newly_written_paths)` so callers can roll back on DB failure.
    """
    if style_images is None:
        return [], []
    if not isinstance(style_images, (list, tuple)):
        raise ValueError("style_images must be a list of image descriptors.")
    if len(style_images) > MAX_STYLE_IMAGES:
        raise ValueError(f"At most {MAX_STYLE_IMAGES} style reference images are allowed per moodboard.")

    existing_by_name: dict[str, dict[str, Any]] = {}
    for item in existing_images or ():
        if isinstance(item, dict) and isinstance(item.get("filename"), str) and item["filename"]:
            existing_by_name[item["filename"]] = item

    preset_dir = _preset_media_dir(preset_id, path=path)
    dir_existed = os.path.isdir(preset_dir)
    records: list[dict[str, Any]] = []
    written: list[str] = []

    try:
        for idx, spec in enumerate(style_images):
            slot_hint = ""
            if isinstance(spec, dict):
                raw_hint = spec.get("slot_hint") or spec.get("slot") or ""
                if isinstance(raw_hint, str) and _SLOT_RE.fullmatch(raw_hint.strip()):
                    slot_hint = raw_hint.strip()

            # Allow retaining an already-stored workspace image on update without re-copying.
            if (
                isinstance(spec, dict)
                and not isinstance(spec.get("file"), dict)
                and "subfolder" not in spec
                and "type" not in spec
                and isinstance(spec.get("filename"), str)
                and spec["filename"] in existing_by_name
                and resolve_preset_media_path(preset_id, spec["filename"], path=path) is not None
            ):
                prev = existing_by_name[spec["filename"]]
                title = _clean_text(
                    spec.get("title") if "title" in spec else prev.get("title") or prev.get("original_filename") or prev["filename"],
                    max_len=MAX_TITLE,
                    field_name="style_images.title",
                ) or prev["filename"]
                rec: dict[str, Any] = {
                    "filename": prev["filename"],
                    "original_filename": str(prev.get("original_filename") or prev["filename"]),
                    "title": title,
                }
                if slot_hint or prev.get("slot_hint"):
                    rec["slot_hint"] = slot_hint or str(prev.get("slot_hint"))
                records.append(rec)
                continue

            src_path, orig_name, title = cast_library._resolve_source_picture_path(spec)
            token = uuid.uuid4().hex[:8]
            stored_name = _safe_image_filename(
                orig_name,
                prefix=f"img_{idx + 1:02d}_{token}",
                default_ext=".png",
            )
            dst_path = os.path.realpath(os.path.join(preset_dir, stored_name))
            real_dir = os.path.realpath(preset_dir)
            try:
                if os.path.commonpath([real_dir, dst_path]) != real_dir or dst_path == real_dir:
                    raise ValueError(f"Style image path escaped workspace media folder: {stored_name!r}")
            except ValueError as exc:
                raise ValueError(f"Style image path escaped workspace media folder: {stored_name!r}") from exc
            _copy_file_atomic(src_path, dst_path)
            written.append(dst_path)
            rec = {
                "filename": stored_name,
                "original_filename": orig_name,
                "title": title,
            }
            if slot_hint:
                rec["slot_hint"] = slot_hint
            records.append(rec)
    except BaseException:
        _cleanup_written_files(written, remove_empty_dir=None if dir_existed else preset_dir)
        raise

    return records, written


def _decorate_preset(preset: dict[str, Any]) -> dict[str, Any]:
    out = copy.deepcopy(preset)
    pid = out["id"]
    is_builtin = bool(out.get("builtin"))
    decorated_images: list[dict[str, Any]] = []
    for img in out.get("style_images") or []:
        if not isinstance(img, dict) or not img.get("filename"):
            continue
        item = dict(img)
        if not is_builtin:
            item["media_url"] = f"/h3c/prompt-presets/{pid}/media/{item['filename']}"
        decorated_images.append(item)
    out["style_images"] = decorated_images
    out["clip_loras"] = list(out.get("clip_loras") or [])
    return out


def _matches_query(preset: dict[str, Any], q: str) -> bool:
    if not q:
        return True
    needle = q.casefold()
    haystack_parts = [
        str(preset.get("title", "")),
        str(preset.get("category", "")),
        str(preset.get("description", "")),
    ]
    fields = preset.get("fields") or {}
    if isinstance(fields.get("style"), str):
        haystack_parts.append(fields["style"])
    for group in ("composition", "camera_chain", "lighting"):
        sub = fields.get(group)
        if isinstance(sub, dict):
            haystack_parts.extend(str(v) for v in sub.values())
    for img in preset.get("style_images") or []:
        if isinstance(img, dict):
            haystack_parts.append(str(img.get("title", "")))
            haystack_parts.append(str(img.get("original_filename", "")))
    for lora in preset.get("clip_loras") or []:
        if isinstance(lora, dict):
            haystack_parts.append(str(lora.get("name", "")))
    return needle in " ".join(haystack_parts).casefold()


def list_presets(
    *,
    q: str = "",
    category: str = "",
    scope: str = "all",
    path: str | None = None,
) -> dict[str, Any]:
    """List workspace and/or built-in presets with optional search, category, and scope filters."""
    clean_scope = (scope or "all").strip().lower()
    if clean_scope not in ("all", "workspace", "builtin"):
        raise ValueError("scope must be one of 'all', 'workspace', or 'builtin'.")
    clean_q = (q or "").strip()
    clean_cat = (category or "").strip().lower()

    workspace = (
        [_decorate_preset(p) for p in studio_db.prompt_preset_list(path=path)]
        if clean_scope in ("all", "workspace")
        else []
    )
    builtins = [_decorate_preset(p) for p in BUILTIN_PRESETS] if clean_scope in ("all", "builtin") else []
    combined = [*workspace, *builtins]

    all_categories = sorted({str(p.get("category") or "look").lower() for p in combined})
    filtered = [
        preset
        for preset in combined
        if (not clean_cat or str(preset.get("category") or "look").lower() == clean_cat)
        and _matches_query(preset, clean_q)
    ]
    return {
        "ok": True,
        "presets": filtered,
        "categories": all_categories,
        "workspace_count": len(workspace),
        "builtin_count": len(builtins),
    }


def get_preset(preset_id: str, *, path: str | None = None) -> dict[str, Any] | None:
    if not isinstance(preset_id, str) or not preset_id.strip():
        return None
    cleaned = preset_id.strip()
    if cleaned in _BUILTIN_BY_ID:
        return _decorate_preset(_BUILTIN_BY_ID[cleaned])
    found = studio_db.prompt_preset_get(cleaned, path=path)
    return _decorate_preset(found) if found is not None else None


def create_preset(
    *,
    title: str,
    fields: dict[str, Any] | None = None,
    style_images: list[Any] | None = None,
    clip_loras: list[dict[str, Any]] | None = None,
    category: str = "look",
    description: str = "",
    preset_id: str | None = None,
    path: str | None = None,
) -> dict[str, Any]:
    clean_title = _normalize_title(title)
    clean_category = _normalize_category(category)
    clean_description = _normalize_description(description)
    clean_loras = normalize_clip_loras(clip_loras)
    if style_images is not None:
        if not isinstance(style_images, (list, tuple)):
            raise ValueError("style_images must be a list of image descriptors.")
        if len(style_images) > MAX_STYLE_IMAGES:
            raise ValueError(f"At most {MAX_STYLE_IMAGES} style reference images are allowed per moodboard.")
    has_media_or_loras = bool(style_images) or bool(clean_loras)
    clean_fields = normalize_preset_fields(fields if fields is not None else {}, allow_empty=has_media_or_loras)

    if preset_id is not None and str(preset_id).strip():
        pid = _validate_workspace_id(preset_id)
    else:
        pid = f"preset_{uuid.uuid4().hex[:12]}"

    preset_dir = _preset_media_dir(pid, path=path)
    dir_existed = os.path.isdir(preset_dir)
    written_paths: list[str] = []

    try:
        staged_images, written_paths = _stage_style_images(pid, style_images, path=path)
        if not clean_fields and not staged_images and not clean_loras:
            raise ValueError(
                "Preset must include at least one non-empty look field, style reference image, or clip LoRA."
            )

        preset = studio_db.prompt_preset_insert(
            pid,
            title=clean_title,
            category=clean_category,
            description=clean_description,
            fields=clean_fields,
            style_images=staged_images,
            clip_loras=clean_loras,
            path=path,
        )
    except BaseException:
        _cleanup_written_files(written_paths, remove_empty_dir=None if dir_existed else preset_dir)
        raise

    return {"ok": True, "preset": _decorate_preset(preset)}


def update_preset(
    preset_id: str,
    *,
    title: str | None = None,
    fields: dict[str, Any] | None = None,
    style_images: list[Any] | None = None,
    clip_loras: list[dict[str, Any]] | None = None,
    category: str | None = None,
    description: str | None = None,
    path: str | None = None,
) -> dict[str, Any]:
    pid = _validate_workspace_id(preset_id)
    existing = studio_db.prompt_preset_get(pid, path=path)
    if existing is None:
        raise LookupError(f"Prompt preset not found: {pid}")

    next_title = None if title is None else _normalize_title(title)
    next_category = None if category is None else _normalize_category(category)
    next_description = None if description is None else _normalize_description(description)
    next_loras = None if clip_loras is None else normalize_clip_loras(clip_loras)

    if style_images is not None:
        if not isinstance(style_images, (list, tuple)):
            raise ValueError("style_images must be a list of image descriptors.")
        if len(style_images) > MAX_STYLE_IMAGES:
            raise ValueError(f"At most {MAX_STYLE_IMAGES} style reference images are allowed per moodboard.")

    will_have_images = bool(style_images) if style_images is not None else bool(existing.get("style_images"))
    effective_loras = existing.get("clip_loras") or [] if next_loras is None else next_loras
    next_fields = (
        None
        if fields is None
        else normalize_preset_fields(fields, allow_empty=will_have_images or bool(effective_loras))
    )
    effective_fields = existing.get("fields") or {} if next_fields is None else next_fields
    if not effective_fields and not will_have_images and not effective_loras:
        raise ValueError(
            "Preset must include at least one non-empty look field, style reference image, or clip LoRA."
        )

    preset_dir = _preset_media_dir(pid, path=path)
    dir_existed = os.path.isdir(preset_dir)
    staged_images: list[dict[str, Any]] | None = None
    written_paths: list[str] = []

    try:
        if style_images is not None:
            staged_images, written_paths = _stage_style_images(
                pid,
                style_images,
                existing_images=existing.get("style_images") or [],
                path=path,
            )

        def _merge(current: dict[str, Any]) -> dict[str, Any]:
            merged_fields = current["fields"] if next_fields is None else next_fields
            merged_images = current.get("style_images", []) if staged_images is None else staged_images
            merged_loras = current.get("clip_loras", []) if next_loras is None else next_loras
            if not merged_fields and not merged_images and not merged_loras:
                raise ValueError(
                    "Preset must include at least one non-empty look field, style reference image, or clip LoRA."
                )
            return {
                "title": current["title"] if next_title is None else next_title,
                "category": current["category"] if next_category is None else next_category,
                "description": current["description"] if next_description is None else next_description,
                "fields": merged_fields,
                "style_images": merged_images,
                "clip_loras": merged_loras,
            }

        preset = studio_db.prompt_preset_update(pid, _merge, path=path)
    except BaseException:
        _cleanup_written_files(written_paths, remove_empty_dir=None if dir_existed else preset_dir)
        raise

    # Clean up any removed workspace media files after DB commit succeeds.
    if staged_images is not None:
        kept = {img["filename"] for img in preset.get("style_images") or [] if isinstance(img, dict) and img.get("filename")}
        for old in existing.get("style_images") or []:
            old_name = old.get("filename") if isinstance(old, dict) else None
            if old_name and old_name not in kept:
                old_path = resolve_preset_media_path(pid, old_name, path=path)
                if old_path:
                    try:
                        os.unlink(old_path)
                    except OSError:
                        pass
        preset_dir = _preset_media_dir(pid, path=path)
        if not kept and os.path.isdir(preset_dir):
            try:
                if not os.listdir(preset_dir):
                    os.rmdir(preset_dir)
            except OSError:
                pass

    return {"ok": True, "preset": _decorate_preset(preset)}


def delete_preset(preset_id: str, *, path: str | None = None) -> dict[str, Any]:
    pid = _validate_workspace_id(preset_id)
    deleted = studio_db.prompt_preset_delete(pid, path=path)
    if not deleted:
        raise LookupError(f"Prompt preset not found: {pid}")
    preset_dir = _preset_media_dir(pid, path=path)
    if os.path.isdir(preset_dir):
        shutil.rmtree(preset_dir, ignore_errors=True)
    return {"ok": True, "deleted": True, "id": pid}


def _copy_preset_image_to_input(
    src_path: str,
    original_filename: str,
    *,
    prefix: str,
) -> tuple[dict[str, str], str]:
    """Copy a workspace moodboard image into ComfyUI's input/h3c_preset_imports/ folder."""
    import folder_paths

    input_root = os.path.realpath(folder_paths.get_input_directory())
    target_dir = os.path.realpath(os.path.join(input_root, IMPORT_SUBFOLDER))
    try:
        if os.path.commonpath([input_root, target_dir]) != input_root:
            raise ValueError("Import destination escaped ComfyUI input directory.")
    except ValueError as exc:
        raise ValueError("Import destination escaped ComfyUI input directory.") from exc

    token = uuid.uuid4().hex[:10]
    filename = _safe_image_filename(
        original_filename,
        prefix=f"{prefix}_{token}",
        default_ext=".png",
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


def _remap_image_mentions(text: str, slot_remap: dict[str, str]) -> str:
    if not text or not slot_remap:
        return text

    def _replace(match: re.Match[str]) -> str:
        raw = match.group(1)
        mapped = slot_remap.get(raw.lower())
        return f"@{mapped}" if mapped else match.group(0)

    return _IMAGE_MENTION_RE.sub(_replace, text)


def _remap_preset_fields(fields: dict[str, Any], slot_remap: dict[str, str]) -> dict[str, Any]:
    if not fields or not slot_remap:
        return copy.deepcopy(fields)
    lower_map = {k.lower(): v for k, v in slot_remap.items()}
    out = copy.deepcopy(fields)
    if isinstance(out.get("style"), str):
        out["style"] = _remap_image_mentions(out["style"], lower_map)
    for group in ("composition", "camera_chain", "lighting"):
        sub = out.get(group)
        if isinstance(sub, dict):
            for key, val in list(sub.items()):
                if isinstance(val, str):
                    sub[key] = _remap_image_mentions(val, lower_map)
    return out


def _detect_missing_loras(clip_loras: list[dict[str, Any]]) -> list[str]:
    """Return LoRA filenames from `clip_loras` that are not installed in ComfyUI's loras folder."""
    if not clip_loras:
        return []
    try:
        import folder_paths
    except ImportError:
        return []
    getter = getattr(folder_paths, "get_filename_list", None)
    if not callable(getter):
        return []
    try:
        installed = getter("loras")
    except Exception:
        return []
    if not isinstance(installed, (list, tuple, set)):
        return []
    norm_installed = {str(name).replace("\\", "/") for name in installed if isinstance(name, str)}
    missing: list[str] = []
    seen: set[str] = set()
    for item in clip_loras:
        name = str(item.get("name") or "").strip()
        if not name:
            continue
        norm_name = name.replace("\\", "/")
        if norm_name not in norm_installed and norm_name not in seen:
            seen.add(norm_name)
            missing.append(name)
    return missing


def _apply_fields_to_spec(spec: dict[str, Any] | None, fields: dict[str, Any], *, shot_index: int = 0) -> dict[str, Any]:
    """Merge only look fields into `spec.shots[shot_index]`, preserving subject_state, action_chain, and dialogue."""
    base = prompt_spec.normalize_prompt_spec(spec) if isinstance(spec, dict) else prompt_spec.create_empty_prompt_spec()
    shots = base.get("shots") or []
    if not shots:
        return base
    idx = max(0, min(shot_index, len(shots) - 1))
    shot = shots[idx]

    if isinstance(fields.get("style"), str) and fields["style"].strip():
        next_style = fields["style"].strip()
        shot["style"] = next_style
        base["style"] = next_style if len(shots) <= 1 else ""

    comp = fields.get("composition")
    if isinstance(comp, dict):
        overrides_framing = bool(str(comp.get("shot_size") or "").strip() or str(comp.get("framing") or "").strip())
        if overrides_framing and not str(comp.get("framing_id") or "").strip():
            shot["composition"]["framing_id"] = ""
        for key in ALLOWED_COMPOSITION_KEYS:
            val = str(comp.get(key) or "").strip()
            if val:
                shot["composition"][key] = val

    cam = fields.get("camera_chain")
    if isinstance(cam, dict):
        overrides_motion = bool(str(cam.get("movement") or "").strip() or str(cam.get("movement_id") or "").strip())
        if overrides_motion:
            for key in CAMERA_MOTION_RESET_KEYS:
                shot["camera_chain"][key] = ""
        for key in ALLOWED_CAMERA_KEYS:
            val = str(cam.get(key) or "").strip()
            if val:
                shot["camera_chain"][key] = val

    light = fields.get("lighting")
    if isinstance(light, dict):
        for key in ALLOWED_LIGHTING_KEYS:
            val = str(light.get(key) or "").strip()
            if val:
                shot["lighting"][key] = val

    return prompt_spec.normalize_prompt_spec(base)


def apply_preset(
    *,
    preset_id: str,
    timeline: dict[str, Any] | str,
    box_ids: list[str] | None = None,
    path: str | None = None,
) -> dict[str, Any]:
    """Import a moodboard's style reference images into unused `image17+` Studio picture slots.

    Copies workspace style images into ComfyUI's `input/h3c_preset_imports/` folder without
    colliding with existing project slots, checks for missing local LoRAs, and (when `box_ids`
    is supplied) merges look text fields and `lora_overrides` onto those clips without altering
    `subject_state`, `action_chain`, or `dialogue`.
    """
    preset = get_preset(preset_id, path=path)
    if preset is None:
        raise LookupError(f"Prompt preset not found: {preset_id}")

    target_ids: set[str] | None = None
    if box_ids is not None:
        if not isinstance(box_ids, list) or not all(isinstance(b, str) and b.strip() for b in box_ids):
            raise ValueError("box_ids must be a list of non-empty clip IDs.")
        target_ids = {b.strip() for b in box_ids}

    tl = copy.deepcopy(cast_library._parse_timeline(timeline))
    pictures = copy.deepcopy(tl.get("pictures")) if isinstance(tl.get("pictures"), list) else []
    working_tl = copy.deepcopy(tl)
    working_tl["pictures"] = pictures

    imported_pictures: list[dict[str, Any]] = []
    assigned_slots: list[str] = []
    slot_remap: dict[str, str] = {}
    used_pic_slots: set[str] = set()
    copied_paths: list[str] = []
    import_dir: str | None = None
    import_dir_existed = True

    style_images = [
        img for img in (preset.get("style_images") or [])
        if isinstance(img, dict) and img.get("filename")
    ]
    if style_images:
        import folder_paths

        input_root = os.path.realpath(folder_paths.get_input_directory())
        candidate_dir = os.path.realpath(os.path.join(input_root, IMPORT_SUBFOLDER))
        try:
            if os.path.commonpath([input_root, candidate_dir]) == input_root:
                import_dir = candidate_dir
                import_dir_existed = os.path.isdir(candidate_dir)
        except ValueError:
            pass

    try:
        for idx, img in enumerate(style_images):
            src_img = resolve_preset_media_path(preset["id"], img["filename"], path=path)
            if src_img is None:
                continue
            slot = cast_library.free_picture_slot(working_tl, extra_used=used_pic_slots)
            used_pic_slots.add(slot)
            file_desc, dst_path = _copy_preset_image_to_input(
                src_img,
                img.get("original_filename") or img["filename"],
                prefix=f"look_{idx + 1:02d}",
            )
            copied_paths.append(dst_path)
            title = str(img.get("title") or img.get("original_filename") or preset["title"])
            entry = {"slot": slot, "file": file_desc, "title": title}
            pictures.append(entry)
            assigned_slots.append(slot)
            imported_entry: dict[str, Any] = {"slot": slot, "title": title, "file": file_desc}
            if isinstance(img.get("slot_hint"), str) and img["slot_hint"]:
                slot_remap[img["slot_hint"]] = slot
                imported_entry["slot_hint"] = img["slot_hint"]
            imported_pictures.append(imported_entry)

        remapped_fields = _remap_preset_fields(preset.get("fields") or {}, slot_remap)
        clip_loras = copy.deepcopy(preset.get("clip_loras") or [])
        missing_loras = _detect_missing_loras(clip_loras)

        result: dict[str, Any] = {
            "ok": True,
            "preset": preset,
            "fields": remapped_fields,
            "pictures": pictures,
            "imported_pictures": imported_pictures,
            "assigned_slots": assigned_slots,
            "slot_remap": slot_remap,
            "clip_loras": clip_loras,
            "missing_loras": missing_loras,
        }

        if target_ids is not None:
            boxes = working_tl.get("boxes")
            if not isinstance(boxes, list):
                boxes = []
                working_tl["boxes"] = boxes
            applied_box_ids: list[str] = []
            for box in boxes:
                if not isinstance(box, dict) or box.get("id") not in target_ids:
                    continue
                if remapped_fields:
                    if isinstance(box.get("prompt_spec"), dict) or not str(box.get("prompt") or "").strip():
                        next_spec = _apply_fields_to_spec(box.get("prompt_spec"), remapped_fields)
                        box["prompt_spec"] = next_spec
                        box["prompt"] = prompt_spec.compile_prompt_spec(next_spec)
                    else:
                        # Legacy raw prompt: append/update only look cue lines without touching narrative lines.
                        raw_prompt = str(box.get("prompt") or "")
                        box["prompt"] = _apply_fields_to_legacy_prompt_text(raw_prompt, remapped_fields)
                if clip_loras:
                    box["lora_overrides"] = copy.deepcopy(clip_loras)
                applied_box_ids.append(str(box["id"]))
            result["timeline"] = working_tl
            result["applied_box_ids"] = applied_box_ids

        return result
    except BaseException:
        _cleanup_written_files(
            copied_paths,
            remove_empty_dir=None if import_dir_existed else import_dir,
        )
        raise


_LEGACY_CUE_LABELS: tuple[tuple[str, str, str | None], ...] = (
    ("Style", "style", None),
    ("Shot size", "composition", "shot_size"),
    ("Composition", "composition", "framing"),
    ("Camera position", "camera_chain", "position"),
    ("Camera movement", "camera_chain", "movement"),
    ("Camera direction", "camera_chain", "direction"),
    ("Camera speed", "camera_chain", "speed"),
    ("Camera amplitude", "camera_chain", "amplitude"),
    ("Camera subject", "camera_chain", "subject_followed"),
    ("Focus", "camera_chain", "focus"),
    ("Depth of field", "camera_chain", "depth_of_field"),
    ("Lighting", "lighting", "lighting"),
    ("Light direction", "lighting", "light_direction"),
    ("Colour contrast", "lighting", "colour_contrast"),
    ("Reflections", "lighting", "reflections"),
    ("Atmosphere", "lighting", "atmosphere"),
    ("Materials", "lighting", "materials"),
)


def _apply_fields_to_legacy_prompt_text(raw_prompt: str, fields: dict[str, Any]) -> str:
    """Update or append look cue lines on a legacy raw text prompt without modifying narrative lines."""
    lines = raw_prompt.splitlines()
    for label, group, key in _LEGACY_CUE_LABELS:
        if key is None:
            val = str(fields.get(group) or "").strip()
        else:
            sub = fields.get(group)
            val = str(sub.get(key) or "").strip() if isinstance(sub, dict) else ""
        if not val:
            continue
        if key in ("speed", "amplitude"):
            val = val[0].upper() + val[1:].lower()
        prefix_re = re.compile(rf"^\s*{re.escape(label)}\s*:", re.IGNORECASE)
        replaced = False
        for i, line in enumerate(lines):
            if prefix_re.match(line):
                lines[i] = f"{label}: {val}"
                replaced = True
                break
        if not replaced:
            lines.append(f"{label}: {val}")
    return "\n".join(lines)
