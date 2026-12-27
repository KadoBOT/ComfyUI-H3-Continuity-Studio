"""Leaf ComfyUI node contracts and shared inter-node metadata types.

This module intentionally has zero imports from the rest of ``h3_continuity`` so every
node and helper module can depend on it without introducing import cycles.
"""

from __future__ import annotations

import copy
from typing import Any

try:
    from comfy_api.latest import io as _comfy_io
except ImportError:  # pragma: no cover - pure-Python test environments without ComfyUI
    _comfy_io = None


class _FallbackCustomType:
    """Minimal stand-in for ``comfy_api.latest.io.Custom`` in pure-Python test environments."""

    def __init__(self, io_type: str):
        self.io_type = io_type

    def Input(self, id: str, **kwargs: Any) -> dict[str, Any]:
        return {"id": id, "type": self.io_type, **kwargs}

    def Output(self, id: str | None = None, **kwargs: Any) -> dict[str, Any]:
        return {"id": id, "type": self.io_type, **kwargs}


def _custom_type(name: str):
    if _comfy_io is not None:
        return _comfy_io.Custom(name)
    return _FallbackCustomType(name)


CATEGORY = "H3 Continuity"


class RequestCancelled(Exception):
    """Raised when a Studio request is cancelled while a blocking check is running."""


API_VERSION = 1


class APIError(ValueError):
    """Structured API error shared across sequence authorization and timeline API."""

    def __init__(self, code, message, *, status=400, path="", details=None):
        super().__init__(message)
        self.code, self.status, self.path = code, status, path
        self.details = copy.deepcopy(details or {})

    def response(self):
        return {
            "api_version": API_VERSION,
            "ok": False,
            "error": {
                "code": self.code,
                "message": str(self),
                "path": self.path,
                "details": copy.deepcopy(self.details),
            },
        }

# Canonical custom socket types shared across ComfyUI nodes.
STILL_RECIPE_SOCKET = "H3C_STILL_RECIPE"
STORY_SOCKET = "H3C_STORY"
SEQUENCE_SOCKET = "H3C_SEQUENCE"
SEGMENT_SOCKET = "H3C_SEGMENT"
REFERENCE_SIZING_SOCKET = "H3C_REFERENCE_SIZING"

StillRecipeType = _custom_type(STILL_RECIPE_SOCKET)
StoryType = _custom_type(STORY_SOCKET)
SequenceType = _custom_type(SEQUENCE_SOCKET)
SegmentType = _custom_type(SEGMENT_SOCKET)
ReferenceSizingType = _custom_type(REFERENCE_SIZING_SOCKET)

# Explicit reference-sizing metadata contract (replaces dynamic torch.Tensor attributes).
REFERENCE_SIZING_VERSION = 1
DEFAULT_REFERENCE_MEGAPIXELS = 4.0
# Kept solely for temporary read fallback with legacy callers/workflows.
LEGACY_REFERENCE_MEGAPIXELS_ATTR = "h3c_reference_megapixels"


def make_reference_sizing(megapixels: float | int | None, *, source: str = "") -> dict[str, Any] | None:
    """Build an explicit reference-sizing metadata payload, or ``None`` when no override applies."""
    if megapixels is None:
        return None
    try:
        value = float(megapixels)
    except (TypeError, ValueError):
        return None
    if value <= 0:
        return None
    payload: dict[str, Any] = {
        "version": REFERENCE_SIZING_VERSION,
        "megapixels": value,
    }
    if source:
        payload["source"] = str(source)
    return payload


def _extract_megapixels(entry: Any) -> float | None:
    if entry is None:
        return None
    if isinstance(entry, dict):
        raw = entry.get("megapixels")
    elif hasattr(entry, "megapixels"):
        raw = getattr(entry, "megapixels")
    else:
        raw = entry
    if raw is None:
        return None
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return None
    return value if value > 0 else None


def resolve_reference_megapixels(
    slot_key: str,
    image: Any,
    reference_sizing: Any = None,
    *,
    default: float = DEFAULT_REFERENCE_MEGAPIXELS,
) -> float:
    """Resolve the reference megapixel budget for ``slot_key``.

    Precedence:
    1. Explicit ``reference_sizing`` contract (either a per-slot mapping such as
       ``{'image_2': {'version': 1, 'megapixels': 1.0}}`` from ComfyUI Autogrow or a single
       metadata payload).
    2. Temporary legacy fallback reading ``getattr(image, 'h3c_reference_megapixels', None)``
       for backward compatibility with legacy callers.
    3. ``default`` (4.0 MP).
    """
    if isinstance(reference_sizing, dict):
        if slot_key in reference_sizing:
            explicit = _extract_megapixels(reference_sizing.get(slot_key))
            if explicit is not None:
                return explicit
        elif "megapixels" in reference_sizing:
            target_slot = reference_sizing.get("slot")
            if not target_slot or target_slot == slot_key:
                explicit = _extract_megapixels(reference_sizing)
                if explicit is not None:
                    return explicit
    elif reference_sizing is not None:
        explicit = _extract_megapixels(reference_sizing)
        if explicit is not None:
            return explicit

    legacy = getattr(image, LEGACY_REFERENCE_MEGAPIXELS_ATTR, None)
    legacy_value = _extract_megapixels(legacy)
    if legacy_value is not None:
        return legacy_value
    return float(default)
