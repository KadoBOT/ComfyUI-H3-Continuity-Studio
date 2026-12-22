"""Single-source loader for web/h3c_camera_catalog.mjs (55 framing presets + 24 movement archetypes)."""

from functools import lru_cache
import json
from pathlib import Path

_CATALOG_PATH = Path(__file__).resolve().parent.parent / "web" / "h3c_camera_catalog.mjs"
_PREFIX = "export default "


def _unique_preserve(values):
    seen, out = set(), []
    for item in values:
        if item and item not in seen:
            seen.add(item)
            out.append(item)
    return tuple(out)


@lru_cache(maxsize=1)
def load_camera_catalog() -> dict:
    raw = _CATALOG_PATH.read_text(encoding="utf-8").strip()
    if not raw.startswith(_PREFIX):
        raise ValueError(f"{_CATALOG_PATH} must start with {_PREFIX!r}")
    body = raw[len(_PREFIX):].rstrip()
    if body.endswith(";"):
        body = body[:-1].rstrip()
    return json.loads(body)


@lru_cache(maxsize=1)
def framing_shot_size_suggestions() -> tuple[str, ...]:
    cat = load_camera_catalog()
    return _unique_preserve(p["cues"]["shot_size"] for p in cat["framing"])


@lru_cache(maxsize=1)
def framing_composition_suggestions() -> tuple[str, ...]:
    cat = load_camera_catalog()
    return _unique_preserve(cat["compositionSuggestions"])


@lru_cache(maxsize=1)
def camera_movement_suggestions() -> tuple[str, ...]:
    cat = load_camera_catalog()
    return _unique_preserve(
        variant["cues"]["camera_movement"]
        for move in cat["movements"]
        for variant in move["variants"]
    )
