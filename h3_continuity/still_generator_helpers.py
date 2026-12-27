"""Shared leaf helpers for native still-image generator nodes (P-H3-Image, MiniMax H3 Image).

This module intentionally has zero upward imports into ``h3_continuity``.
"""

from __future__ import annotations

from typing import Any, Callable, Iterable


def normalize_model_basename(name: str) -> str:
    """Return the lowercased filename component of a ComfyUI model path."""
    return name.replace("\\", "/").rsplit("/", 1)[-1].lower()


def list_installed_models(
    folder: str,
    *,
    contains: str | None = None,
    prefix: str | None = None,
    excludes: Iterable[str] = (),
    get_filename_list: Callable[[str], Iterable[str]] | None = None,
) -> list[str]:
    """List installed ComfyUI models in ``folder`` matching substring/prefix/exclude rules."""
    if get_filename_list is None:
        import folder_paths
        get_filename_list = folder_paths.get_filename_list
    excluded = tuple(excludes)
    names: list[str] = []
    for name in get_filename_list(folder):
        base = normalize_model_basename(name)
        if prefix is not None and not base.startswith(prefix):
            continue
        if contains is not None and contains not in base:
            continue
        if excluded and any(word in base for word in excluded):
            continue
        names.append(name)
    return names


def choose_installed_model(
    name: str,
    found: list[str],
    *,
    missing_sentinel: str = "(none installed)",
    missing_message: Callable[[], str] | str,
    invalid_message: Callable[[list[str]], str] | str | None = None,
) -> str:
    """Validate ``name`` against ``found`` installed models or raise a descriptive ``ValueError``."""
    if name in found:
        return name
    if not found or name == missing_sentinel or invalid_message is None:
        msg = missing_message() if callable(missing_message) else missing_message
        raise ValueError(msg)
    msg = invalid_message(found) if callable(invalid_message) else invalid_message
    raise ValueError(msg)


def apply_lora_stack(graph: Any, model_link: Any, clip_link: Any, lora_stack: Any) -> tuple[Any, Any]:
    """Append ``LoraLoader`` nodes to ``graph`` for every active entry in ``lora_stack``."""
    for lora_name, strength_model, strength_clip in lora_stack or []:
        if not lora_name or lora_name == "None" or (strength_model == 0 and strength_clip == 0):
            continue
        lora = graph.node(
            "LoraLoader",
            model=model_link,
            clip=clip_link,
            lora_name=lora_name,
            strength_model=strength_model,
            strength_clip=strength_clip,
        )
        model_link, clip_link = lora.out(0), lora.out(1)
    return model_link, clip_link


def sorted_reference_images(images: dict[str, Any] | None) -> dict[str, Any]:
    """Return non-None reference images sorted by trailing numeric slot index (``image_1``, ``image_2``, ...)."""
    return {
        name: value
        for name, value in sorted(
            (images or {}).items(),
            key=lambda item: int(item[0].rsplit("_", 1)[-1]),
        )
        if value is not None
    }
