"""Shared take-resolution, directory-containment, and identity-verification helpers.

Used by both `h3_continuity.protection` (`H3C_ContinuityProtection`) and
`h3_continuity.scene_lora` (`H3C_SceneMemoryLoRA`) so archived, pinned, and frozen
takes resolve identically without duplicating path-containment or take-identity rules.
"""

from __future__ import annotations

import os
from collections.abc import Mapping

from . import store, timeline

IDENTITY_KEYS: tuple[str, ...] = (
    "index",
    "stem",
    "created",
    "frames",
    "context_frames",
    "played",
    "latent_width",
    "latent_height",
    "timeline",
)


def entry_is_imported(parsed, box_index: int, source: dict | None, *, pinned: bool = False) -> bool:
    """Return True when `source` (or an unpinned `box_index`) is an imported/latentless clip."""
    if source is not None and (
        source.get("imported")
        or (source.get("timeline") or {}).get("imported")
        or source.get("has_latents") is False
    ):
        return True
    return (not pinned) and timeline.is_imported(parsed, box_index)


def resolve_box_source(
    parsed,
    box_index: int,
    entries: Mapping[int, dict],
    folder: str | None,
    manifest_holder: list[dict | None],
    take_index=None,
) -> tuple[dict | None, str | None, bool, bool]:
    """Resolve `(source, src_dir, is_imported, is_pinned)` for `box_index`.

    Checks frozen takes (`stacks._box_freeze`) and pinned takes (`stacks._box_source_take`)
    before falling back to the active manifest entry in `entries`.
    """
    from . import stacks

    freeze = stacks._box_freeze(parsed, box_index)
    if isinstance(freeze, dict):
        pinned = freeze.get("source_take")
        is_pinned = True
    else:
        pinned = stacks._box_source_take(parsed, box_index)
        is_pinned = pinned is not None
    if is_pinned:
        if not pinned:
            return None, folder, False, True
        if manifest_holder[0] is None:
            manifest_holder[0] = (
                store.load_manifest(folder)
                if folder is not None
                else {"segments": list(entries.values())}
            )
        resolved = stacks._find_take_by_created(folder, manifest_holder[0], pinned, take_index=take_index)
        if resolved is None:
            return None, folder, False, True
        src_dir, source = resolved
        return source, src_dir, entry_is_imported(parsed, box_index, source, pinned=True), True
    source = entries.get(box_index + 1)
    return source, folder, entry_is_imported(parsed, box_index, source, pinned=False), False


def take_identity(entry: Mapping) -> dict:
    """Return the canonical identity fields used to verify a take across prepare and execute."""
    return {key: entry.get(key) for key in IDENTITY_KEYS}


def is_valid_source_dir(folder: str | None, candidate: str | None) -> bool:
    """Allow only `folder` itself or a subdirectory strictly inside `<folder>/takes`."""
    if not isinstance(candidate, str) or not candidate or not folder:
        return False
    try:
        root_real = os.path.realpath(folder)
        cand_real = os.path.realpath(candidate)
        if cand_real == root_real:
            return True
        takes_real = os.path.realpath(os.path.join(folder, "takes"))
        return os.path.commonpath([takes_real, cand_real]) == takes_real and cand_real != takes_real
    except ValueError:
        return False


def external_source_dir(src_dir: str | None, folder: str | None) -> str | None:
    """Return `src_dir` when it lives outside `folder` (or `folder` is None), else `None`."""
    if src_dir is not None and (
        folder is None
        or os.path.normcase(os.path.abspath(src_dir)) != os.path.normcase(os.path.abspath(folder))
    ):
        return src_dir
    return None


def verify_current_take(
    folder: str,
    expected: dict,
    *,
    hinted_dir: str | None = None,
    manifest: dict | None = None,
) -> tuple[dict, str] | None:
    """Locate and identity-verify `expected` across `hinted_dir`, `manifest`, and saved takes.

    Returns `(current_entry, src_dir)` when a take matching `take_identity(expected)` is verified,
    or `None` otherwise. Always resets `src_dir` to `folder` when falling back to active manifest
    entries.
    """
    if not isinstance(expected, dict):
        return None
    expected_id = take_identity(expected)

    if is_valid_source_dir(folder, hinted_dir) and os.path.realpath(hinted_dir) != os.path.realpath(folder):
        if isinstance(expected.get("stem"), str) and expected["stem"]:
            from . import takes

            hinted_entry = takes.read_entry(store._latent_path(hinted_dir, expected))
            if hinted_entry is not None and take_identity(hinted_entry) == expected_id:
                return hinted_entry, hinted_dir

    if manifest is None:
        manifest = store.load_manifest(folder)
    segments = manifest.get("segments") or []
    exp_box = store.box_of(expected)
    if exp_box is not None:
        candidate = next((e for e in segments if store.box_of(e) == exp_box), None)
    else:
        candidate = next((e for e in segments if e.get("index") == expected.get("index")), None)
    if candidate is not None and take_identity(candidate) == expected_id:
        return candidate, folder

    created = expected.get("created")
    if created:
        for section in ("segments", "patches", "layers"):
            for entry in manifest.get(section) or []:
                if (
                    isinstance(entry, dict)
                    and entry.get("created") == created
                    and take_identity(entry) == expected_id
                ):
                    return entry, folder
        from . import takes

        for item in takes.saved_takes(folder):
            entry = item.get("entry") if isinstance(item, dict) else None
            if (
                isinstance(entry, dict)
                and entry.get("created") == created
                and take_identity(entry) == expected_id
            ):
                return entry, os.path.join(folder, item["folder"])

    return None
