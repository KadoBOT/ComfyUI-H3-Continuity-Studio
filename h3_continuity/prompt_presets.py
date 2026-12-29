"""Workspace-persisted and built-in read-only prompt presets for H3 Continuity Studio.

Presets store partial canonical `prompt_spec` shot fields (`style`, `composition`,
`camera_chain`, `lighting`) so creators and agents can reuse visual looks across clips
and projects without overwriting narrative `subject_state`, `action_chain`, or `dialogue`.
"""

from __future__ import annotations

import copy
import re
from typing import Any
import uuid

from . import prompt_spec, studio_db

BUILTIN_PREFIX = "builtin:"
MAX_TITLE = 120
MAX_CATEGORY = 40
MAX_DESCRIPTION = 400
MAX_FIELD_TEXT = 1000
_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$")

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


def normalize_preset_fields(fields: Any) -> dict[str, Any]:
    """Validate and normalize partial prompt_spec shot fields."""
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
    if not out:
        raise ValueError("Preset must include at least one non-empty style, composition, camera_chain, or lighting field.")
    return out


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
    if not _ID_RE.fullmatch(cleaned) or cleaned in (".", ".."):
        raise ValueError(f"Invalid preset id: {preset_id!r}")
    return cleaned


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

    workspace = studio_db.prompt_preset_list(path=path) if clean_scope in ("all", "workspace") else []
    builtins = [copy.deepcopy(p) for p in BUILTIN_PRESETS] if clean_scope in ("all", "builtin") else []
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
        return copy.deepcopy(_BUILTIN_BY_ID[cleaned])
    return studio_db.prompt_preset_get(cleaned, path=path)


def create_preset(
    *,
    title: str,
    fields: dict[str, Any],
    category: str = "look",
    description: str = "",
    preset_id: str | None = None,
    path: str | None = None,
) -> dict[str, Any]:
    clean_title = _normalize_title(title)
    clean_category = _normalize_category(category)
    clean_description = _normalize_description(description)
    clean_fields = normalize_preset_fields(fields)
    if preset_id is not None and str(preset_id).strip():
        pid = _validate_workspace_id(preset_id)
    else:
        pid = f"preset_{uuid.uuid4().hex[:12]}"
    preset = studio_db.prompt_preset_insert(
        pid,
        title=clean_title,
        category=clean_category,
        description=clean_description,
        fields=clean_fields,
        path=path,
    )
    return {"ok": True, "preset": preset}


def update_preset(
    preset_id: str,
    *,
    title: str | None = None,
    fields: dict[str, Any] | None = None,
    category: str | None = None,
    description: str | None = None,
    path: str | None = None,
) -> dict[str, Any]:
    pid = _validate_workspace_id(preset_id)
    next_title = None if title is None else _normalize_title(title)
    next_category = None if category is None else _normalize_category(category)
    next_description = None if description is None else _normalize_description(description)
    next_fields = None if fields is None else normalize_preset_fields(fields)

    def _merge(existing: dict[str, Any]) -> dict[str, Any]:
        return {
            "title": existing["title"] if next_title is None else next_title,
            "category": existing["category"] if next_category is None else next_category,
            "description": existing["description"] if next_description is None else next_description,
            "fields": existing["fields"] if next_fields is None else next_fields,
        }

    preset = studio_db.prompt_preset_update(pid, _merge, path=path)
    return {"ok": True, "preset": preset}


def delete_preset(preset_id: str, *, path: str | None = None) -> dict[str, Any]:
    pid = _validate_workspace_id(preset_id)
    deleted = studio_db.prompt_preset_delete(pid, path=path)
    if not deleted:
        raise LookupError(f"Prompt preset not found: {pid}")
    return {"ok": True, "deleted": True, "id": pid}
