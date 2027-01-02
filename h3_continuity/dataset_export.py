"""Built-in Studio dataset exporter for curated LoRA and continuity model training bundles.

Packages rated segments and archived takes with their pre-encoded `.safetensors` latents,
optional played `.mp4` and `_overlap.mp4` clips, compiled prompts, validated `prompt_spec`
JSON, `carried_from` lineage, and `generation` provenance without decoding latents or
re-encoding video.
"""

from __future__ import annotations

import contextlib
import copy
import datetime
import errno
import hashlib
import json
import math
import os
import re
import shutil
import struct
import tempfile
import uuid
from dataclasses import dataclass
from typing import Any, Callable, Iterable

from . import prompt_spec

DATASET_FORMAT = "h3c-dataset-v1"
DATASET_VERSION = 1
MANIFEST_FILENAME = "manifest.jsonl"
METADATA_FILENAME = "dataset.json"
SAMPLES_DIRNAME = "samples"
OVERLAP_SUFFIX = "_overlap.mp4"
MARKS_FILENAME = "takes_marks.json"
SEQUENCE_MANIFEST_FILENAME = "manifest.json"
VALID_LINK_MODES = ("hardlink", "copy")
VALID_TAKE_KINDS = ("box", "bridge", "layer", "patch")
DEFAULT_TAKE_KINDS = ("box", "layer")
_ACTIVE_MANIFEST_COLLECTIONS: tuple[tuple[str, str], ...] = (
    ("segments", "box"),
    ("layers", "layer"),
    ("bridges", "bridge"),
    ("patches", "patch"),
)
_MAX_SAFETENSORS_HEADER_BYTES = 100 * 1024 * 1024
_WINDOWS_DRIVE_RE = re.compile(r"^[A-Za-z]:")
_PIN_UNSUPPORTED_ERRNOS = frozenset(
    code
    for code in (
        errno.EXDEV,
        getattr(errno, "ENOTSUP", None),
        getattr(errno, "EOPNOTSUPP", None),
        getattr(errno, "ENOSYS", None),
    )
    if code is not None
)


@dataclass
class _PinnedFile:
    """Reference to a source file pinned via hardlink or copied under a sequence read lock."""

    src_path: str
    pin_path: str
    copied_under_lock: bool = False


class _PinManager:
    """Pin matched source files into a destination-volume sibling temp dir under lock.

    Prefers same-filesystem hardlinks into a sibling temp directory in `parent_dir`
    (zero open FDs, zero writes to `sequence_folder`, preserves inode identity for
    `hardlink` mode, and survives concurrent unlink/replace on POSIX and Windows).
    When hardlinks fail (e.g. cross-volume `EXDEV` or unsupported filesystem), copies
    the file into the sibling temp directory while the sequence read lock is still held
    so no source FDs remain open across unlocked Phase 2 and no file is ever silently
    left unpinned.
    """

    def __init__(self, parent_dir: str, *, prefix: str = ".h3_export.pins.") -> None:
        self._parent_dir = parent_dir
        self._prefix = prefix
        self._primary_pin_dir: str | None = None
        self._unpinnable_volumes: set[int | str] = set()
        self._counter = 0

    def _next_pin_name(self, src_path: str) -> str:
        self._counter += 1
        ext = os.path.splitext(src_path)[1]
        safe_ext = ext if ext and len(ext) <= 16 and "/" not in ext and "\\" not in ext else ""
        return f"pin_{self._counter:06d}{safe_ext}"

    def _ensure_primary_dir(self) -> str:
        if self._primary_pin_dir is None:
            self._primary_pin_dir = tempfile.mkdtemp(dir=self._parent_dir, prefix=self._prefix)
        return self._primary_pin_dir

    @staticmethod
    def _volume_key(src_path: str, sequence_folder: str) -> int | str:
        try:
            dev = os.stat(src_path).st_dev
            if dev:
                return dev
        except OSError:
            pass
        return os.path.normcase(os.path.realpath(os.path.abspath(sequence_folder)))

    def pin(self, src_path: str, sequence_folder: str) -> _PinnedFile:
        pin_name = self._next_pin_name(src_path)
        primary_dir = self._ensure_primary_dir()
        primary_pin = os.path.join(primary_dir, pin_name)
        vol_key = self._volume_key(src_path, sequence_folder)

        # 1. Try temporary hardlink in destination-volume sibling pin dir (zero writes to sequence_folder).
        if vol_key not in self._unpinnable_volumes:
            try:
                os.link(src_path, primary_pin)
                return _PinnedFile(src_path=src_path, pin_path=primary_pin, copied_under_lock=False)
            except OSError as exc:
                if exc.errno in _PIN_UNSUPPORTED_ERRNOS:
                    self._unpinnable_volumes.add(vol_key)

        # 2. Cross-volume / unsupported-FS fallback: copy into sibling temp dir while lock is held.
        shutil.copy2(src_path, primary_pin)
        return _PinnedFile(src_path=src_path, pin_path=primary_pin, copied_under_lock=True)

    def close(self) -> None:
        if self._primary_pin_dir is not None and os.path.exists(self._primary_pin_dir):
            shutil.rmtree(self._primary_pin_dir, ignore_errors=True)
        self._primary_pin_dir = None


def datasets_root() -> str:
    """Default root directory for exported Studio datasets (`<output>/h3_datasets`)."""
    import folder_paths

    return os.path.join(folder_paths.get_output_directory(), "h3_datasets")


def _inspect_safetensors(path: str) -> tuple[bool, dict[str, Any] | None, list[str], str | None]:
    """Validate a `.safetensors` header and tensor byte offsets without loading tensor data.

    Returns `(ok, h3c_entry, tensor_names, error_reason)` where `error_reason` is
    `None`, `"invalid_safetensors_header"`, or `"missing_video_tensor"`.
    """
    try:
        file_size = os.path.getsize(path)
        if file_size < 8:
            return False, None, [], "invalid_safetensors_header"
        with open(path, "rb") as handle:
            raw_len = handle.read(8)
            if len(raw_len) != 8:
                return False, None, [], "invalid_safetensors_header"
            (header_len,) = struct.unpack("<Q", raw_len)
            if header_len == 0 or header_len > _MAX_SAFETENSORS_HEADER_BYTES or header_len > file_size - 8:
                return False, None, [], "invalid_safetensors_header"
            header_bytes = handle.read(header_len)
            if len(header_bytes) != header_len:
                return False, None, [], "invalid_safetensors_header"
        header = json.loads(header_bytes.decode("utf-8"))
    except (OSError, ValueError, struct.error, UnicodeDecodeError):
        return False, None, [], "invalid_safetensors_header"
    if not isinstance(header, dict):
        return False, None, [], "invalid_safetensors_header"

    data_len = file_size - 8 - header_len
    meta = header.get("__metadata__")
    if meta is not None and not isinstance(meta, dict):
        return False, None, [], "invalid_safetensors_header"

    tensors: list[str] = []
    for key, info in header.items():
        if key == "__metadata__":
            continue
        if not isinstance(info, dict):
            return False, None, [], "invalid_safetensors_header"
        offsets = info.get("data_offsets")
        if not isinstance(offsets, list) or len(offsets) != 2:
            return False, None, [], "invalid_safetensors_header"
        start, end = offsets[0], offsets[1]
        if type(start) is not int or type(end) is not int or start < 0 or end < start or end > data_len:
            return False, None, [], "invalid_safetensors_header"
        tensors.append(key)
    tensors.sort()

    entry = None
    if isinstance(meta, dict) and isinstance(meta.get("h3c"), str):
        try:
            parsed = json.loads(meta["h3c"])
            if isinstance(parsed, dict):
                entry = parsed
        except ValueError:
            entry = None

    if "video" not in tensors:
        return False, entry, tensors, "missing_video_tensor"
    return True, entry, tensors, None


def read_safetensors_header(path: str) -> tuple[dict[str, Any] | None, list[str]]:
    """Read `h3c` metadata and tensor names from a `.safetensors` file without loading tensors."""
    _, entry, tensors, error = _inspect_safetensors(path)
    if error == "invalid_safetensors_header":
        return None, []
    return entry, tensors


def _played_frames(entry: dict[str, Any]) -> int:
    if "played" in entry and entry["played"] is not None:
        return int(entry["played"])
    return int(entry.get("frames") or 0) - int(entry.get("context_frames") or 0)


def _load_sequence_manifest(sequence_folder: str) -> dict[str, Any]:
    path = os.path.join(sequence_folder, SEQUENCE_MANIFEST_FILENAME)
    if not os.path.isfile(path):
        return {"version": 1, "name": os.path.basename(sequence_folder), "segments": [], "takes": []}
    with open(path, encoding="utf-8") as handle:
        data = json.load(handle)
    if not isinstance(data, dict):
        raise ValueError(f"Sequence manifest is not a JSON object: {path}")
    return data


def _load_marks(sequence_folder: str) -> dict[str, dict[str, Any]]:
    path = os.path.join(sequence_folder, MARKS_FILENAME)
    try:
        with open(path, encoding="utf-8") as handle:
            found = json.load(handle).get("takes")
    except (OSError, ValueError, AttributeError):
        return {}
    return found if isinstance(found, dict) else {}


def _normalize_tag_list(tags: Any, label: str) -> list[str]:
    if tags is None:
        return []
    if isinstance(tags, str):
        items = [part.strip() for part in tags.split(",")]
    elif isinstance(tags, (list, tuple, set)):
        items = []
        for item in tags:
            if not isinstance(item, str):
                raise ValueError(f"{label} entries must be strings.")
            items.append(item.strip())
    else:
        raise ValueError(f"{label} must be a list of strings.")
    seen: set[str] = set()
    normalized: list[str] = []
    for item in items:
        if not item:
            continue
        key = item.lower()
        if key not in seen:
            seen.add(key)
            normalized.append(key)
    return normalized


def _tag_tokens(raw_tag: str) -> set[str]:
    cleaned = raw_tag.strip().lower()
    if not cleaned:
        return set()
    tokens = {part.strip() for part in cleaned.split(",") if part.strip()}
    tokens.add(cleaned)
    return tokens


def _normalize_kind_list(kinds: Any) -> list[str]:
    if kinds is None:
        return list(DEFAULT_TAKE_KINDS)
    if isinstance(kinds, str):
        items = [part.strip() for part in kinds.split(",")]
    elif isinstance(kinds, (list, tuple, set)):
        items = []
        for item in kinds:
            if not isinstance(item, str):
                raise ValueError("include_kinds entries must be strings.")
            items.append(item.strip())
    else:
        raise ValueError("include_kinds must be a list of strings.")
    seen: set[str] = set()
    normalized: list[str] = []
    for item in items:
        if not item:
            continue
        key = item.lower()
        if key not in VALID_TAKE_KINDS:
            raise ValueError(f"include_kinds entries must be one of {', '.join(VALID_TAKE_KINDS)}.")
        if key not in seen:
            seen.add(key)
            normalized.append(key)
    if not normalized:
        raise ValueError(f"include_kinds must include at least one of {', '.join(VALID_TAKE_KINDS)}.")
    return normalized


def _classify_take_kind(entry: dict[str, Any], default_kind: str | None = None) -> str:
    """Classify a saved entry into 'box', 'bridge', 'layer', or 'patch' matching takes._target."""
    record = entry.get("timeline") if isinstance(entry.get("timeline"), dict) else {}
    if record.get("bridge") is not None:
        return "bridge"
    if record.get("layer") is not None or entry.get("layer") is not None:
        return "layer"
    if record.get("patch") is not None or entry.get("patch") is not None:
        return "patch"
    return default_kind if default_kind in VALID_TAKE_KINDS else "box"


def _entry_box_id(entry: dict[str, Any]) -> Any:
    tl = entry.get("timeline") if isinstance(entry.get("timeline"), dict) else {}
    box_id = tl.get("box")
    if box_id is not None:
        return box_id
    top_box = entry.get("box")
    if top_box is not None:
        return top_box
    return tl.get("bridge")


def _entry_layer_id(entry: dict[str, Any]) -> Any:
    tl = entry.get("timeline") if isinstance(entry.get("timeline"), dict) else {}
    layer_id = tl.get("layer")
    return layer_id if layer_id is not None else entry.get("layer")


def _entry_latent_is_full_clip(entry: dict[str, Any]) -> bool:
    """Return True if the entry's saved latent covers the full clip, inferring partial status for legacy entries."""
    explicit = entry.get("latent_is_full_clip")
    if isinstance(explicit, bool):
        return explicit
    tl = entry.get("timeline") if isinstance(entry.get("timeline"), dict) else {}
    for container in (entry, tl):
        for key in ("patch_window", "audio_window"):
            window = container.get(key)
            if isinstance(window, dict) and window.get("is_full_clip") is False:
                return False
    origin = entry.get("patch_origin_frame")
    if origin is not None and not isinstance(origin, bool):
        try:
            if int(origin) > 0:
                return False
        except (TypeError, ValueError):
            pass
    return True


def _validate_filters(
    *,
    min_rating: int,
    required_tags: Any,
    excluded_tags: Any,
    active_only: bool,
    continuation_only: bool,
    include_lineage_parents: bool = True,
    include_kinds: Any,
    include_partial_patches: bool,
    include_video: bool,
    include_overlap: bool,
    link_mode: str,
    overwrite: bool,
) -> dict[str, Any]:
    if type(min_rating) is not int or not 0 <= min_rating <= 5:
        raise ValueError("min_rating must be an integer between 0 and 5.")
    if not isinstance(active_only, bool):
        raise ValueError("active_only must be a boolean.")
    if not isinstance(continuation_only, bool):
        raise ValueError("continuation_only must be a boolean.")
    if not isinstance(include_lineage_parents, bool):
        raise ValueError("include_lineage_parents must be a boolean.")
    if not isinstance(include_partial_patches, bool):
        raise ValueError("include_partial_patches must be a boolean.")
    if not isinstance(include_video, bool):
        raise ValueError("include_video must be a boolean.")
    if not isinstance(include_overlap, bool):
        raise ValueError("include_overlap must be a boolean.")
    if not isinstance(overwrite, bool):
        raise ValueError("overwrite must be a boolean.")
    if not isinstance(link_mode, str) or link_mode not in VALID_LINK_MODES:
        raise ValueError(f"link_mode must be one of {', '.join(VALID_LINK_MODES)}.")
    req = _normalize_tag_list(required_tags, "required_tags")
    exc = _normalize_tag_list(excluded_tags, "excluded_tags")
    kinds = _normalize_kind_list(include_kinds)
    return {
        "min_rating": min_rating,
        "required_tags": req,
        "excluded_tags": exc,
        "active_only": active_only,
        "continuation_only": continuation_only,
        "include_lineage_parents": include_lineage_parents,
        "include_kinds": kinds,
        "include_partial_patches": include_partial_patches,
        "include_video": include_video,
        "include_overlap": include_overlap,
        "link_mode": link_mode,
        "overwrite": overwrite,
    }


def _has_traversal_segment(raw_path: str) -> bool:
    if "\x00" in raw_path:
        return True
    parts = re.split(r"[\\/]+", raw_path)
    return any(part == ".." for part in parts)


def _safe_token(raw: str, fallback: str = "dataset") -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_.-]+", "_", str(raw or "").strip()).strip(".")
    return cleaned or fallback


def assign_sequence_splits(
    sequence_names: Iterable[str],
    *,
    test_fraction: float = 0.25,
    seed: int = 42,
) -> dict[str, str]:
    """Deterministically assign each unique sequence name to `'train'` or `'test'`.

    Matches `tools/training/dataset.py:assign_sequence_splits` so multi-sequence corpora
    produce leak-free sequence-level train/test splits when two or more unique sequences exist.
    """
    unique = sorted({str(name) for name in sequence_names if str(name)})
    if not unique:
        return {}
    if len(unique) == 1:
        test_set: set[str] = set()
    else:
        frac = min(0.5, max(0.0, float(test_fraction)))
        n_test = max(1, min(len(unique) - 1, int(round(len(unique) * frac))))
        ranked = sorted(
            unique,
            key=lambda s: hashlib.sha256(f"{int(seed)}:{s}".encode("utf-8")).hexdigest(),
        )
        test_set = set(ranked[:n_test])
    return {s: ("test" if s in test_set else "train") for s in unique}


def _validate_split_options(*, test_fraction: float, split_seed: int) -> tuple[float, int]:
    if isinstance(test_fraction, bool) or not isinstance(test_fraction, (int, float)):
        raise ValueError("test_fraction must be a number between 0.0 and 0.5.")
    frac = float(test_fraction)
    if not math.isfinite(frac) or not 0.0 <= frac <= 0.5:
        raise ValueError("test_fraction must be between 0.0 and 0.5.")
    if type(split_seed) is not int:
        raise ValueError("split_seed must be an integer.")
    return frac, split_seed


def _validate_destination(
    output_dir: str | None,
    *,
    allowed_root: str | None,
    default_name: str,
    sequence_folder: str | None = None,
    sequence_folders: Iterable[str] | None = None,
    overwrite: bool,
    dry_run: bool = False,
) -> str | None:
    """Validate and resolve the destination directory against path traversal and unsafe overwrites."""
    if output_dir is None or (isinstance(output_dir, str) and not output_dir.strip()):
        if not allowed_root:
            if dry_run:
                return None
            raise ValueError("output_dir is required.")
        safe_name = _safe_token(default_name, "dataset")
        raw_target = os.path.join(allowed_root, safe_name)
    else:
        if not isinstance(output_dir, str):
            raise ValueError("output_dir must be a string path.")
        stripped = output_dir.strip()
        if _has_traversal_segment(stripped):
            raise ValueError(f"Invalid output_dir (path traversal is not allowed): {output_dir!r}")
        if allowed_root is not None:
            if os.path.isabs(stripped) or _WINDOWS_DRIVE_RE.match(stripped):
                raw_target = stripped
            else:
                raw_target = os.path.join(allowed_root, stripped)
        else:
            raw_target = stripped

    resolved = os.path.realpath(os.path.abspath(raw_target))

    if allowed_root is not None:
        real_root = os.path.realpath(os.path.abspath(allowed_root))
        try:
            common = os.path.commonpath([real_root, resolved])
        except ValueError as err:
            raise ValueError(f"output_dir must stay within {real_root!r}.") from err
        if common != real_root or resolved == real_root:
            raise ValueError(f"output_dir must be a subdirectory within {real_root!r}.")

    all_seq_folders: list[str] = []
    if sequence_folder:
        all_seq_folders.append(sequence_folder)
    if sequence_folders:
        all_seq_folders.extend(sequence_folders)
    for folder in all_seq_folders:
        real_seq = os.path.realpath(os.path.abspath(folder))
        try:
            seq_common = os.path.commonpath([real_seq, resolved])
        except ValueError:
            seq_common = ""
        if seq_common in (real_seq, resolved):
            raise ValueError("output_dir cannot be inside or enclose the source sequence folder.")

    if os.path.exists(resolved):
        if not os.path.isdir(resolved):
            raise ValueError(f"Destination exists and is not a directory: {resolved!r}")
        if not dry_run:
            with os.scandir(resolved) as it:
                has_entries = any(True for _ in it)
            if has_entries and not overwrite:
                raise ValueError(
                    f"Destination directory {resolved!r} already exists and is not empty; "
                    "enable overwrite to replace it."
                )
    return resolved


def _index_timeline_prompts(timeline: dict[str, Any] | None) -> tuple[dict[str, dict[str, Any]], dict[tuple[str, str], dict[str, Any]]]:
    boxes_by_id: dict[str, dict[str, Any]] = {}
    layers_by_key: dict[tuple[str, str], dict[str, Any]] = {}
    if not isinstance(timeline, dict):
        return boxes_by_id, layers_by_key
    for box in timeline.get("boxes") or ():
        if not isinstance(box, dict):
            continue
        box_id = box.get("id")
        if isinstance(box_id, str) and box_id:
            boxes_by_id[box_id] = box
            for layer in box.get("layers") or ():
                if isinstance(layer, dict) and isinstance(layer.get("id"), str) and layer["id"]:
                    layers_by_key[(box_id, layer["id"])] = layer
    return boxes_by_id, layers_by_key


def _try_compile_prompt_spec(raw_spec: Any) -> tuple[str, dict[str, Any]] | None:
    if not isinstance(raw_spec, dict):
        return None
    try:
        validated = prompt_spec.validate_prompt_spec(raw_spec)
        compiled = prompt_spec.compile_prompt_spec(validated)
    except (ValueError, TypeError):
        return None
    return compiled, validated


def _resolve_prompt(
    entry: dict[str, Any],
    boxes_by_id: dict[str, dict[str, Any]],
    layers_by_key: dict[tuple[str, str], dict[str, Any]],
    *,
    kind: str | None = None,
) -> tuple[str, dict[str, Any] | None]:
    tl = entry.get("timeline") if isinstance(entry.get("timeline"), dict) else {}
    resolved_kind = kind if kind in VALID_TAKE_KINDS else _classify_take_kind(entry)
    if resolved_kind in ("box", "layer"):
        box_id = _entry_box_id(entry)
        layer_id = _entry_layer_id(entry)
    elif resolved_kind == "patch":
        box_id = tl.get("box")
        layer_id = tl.get("layer")
    else:
        box_id = None
        layer_id = None

    source_obj: dict[str, Any] | None = None
    if isinstance(box_id, str) and isinstance(layer_id, str):
        source_obj = layers_by_key.get((box_id, layer_id))
    if source_obj is None and isinstance(box_id, str):
        source_obj = boxes_by_id.get(box_id)

    # 1. Recorded structured prompt_spec on the entry itself always wins.
    resolved_entry_spec = _try_compile_prompt_spec(tl.get("prompt_spec"))
    if resolved_entry_spec is not None:
        return resolved_entry_spec

    # 2. Recorded render-time text on the entry (timeline.prompt or description) takes
    # precedence over current timeline box/layer prompts. Only attach the current
    # timeline prompt_spec when its compiled text matches the recorded caption.
    recorded: str | None = None
    for candidate in (tl.get("prompt"), entry.get("description")):
        if isinstance(candidate, str) and candidate.strip():
            recorded = candidate.strip()
            break

    if recorded is not None:
        if isinstance(source_obj, dict):
            resolved_source_spec = _try_compile_prompt_spec(source_obj.get("prompt_spec"))
            if resolved_source_spec is not None:
                compiled, validated = resolved_source_spec
                if compiled.strip() == recorded:
                    return recorded, validated
        return recorded, None

    # 3. Fallback to current timeline box/layer fields when no render-time caption exists.
    if isinstance(source_obj, dict):
        resolved_source_spec = _try_compile_prompt_spec(source_obj.get("prompt_spec"))
        if resolved_source_spec is not None:
            return resolved_source_spec
        tl_prompt = source_obj.get("prompt")
        if isinstance(tl_prompt, str) and tl_prompt.strip():
            return tl_prompt.strip(), None
    return "", None


def _resolve_trim_fields(
    entry: dict[str, Any],
    source: str,
    boxes_by_id: dict[str, dict[str, Any]],
    *,
    kind: str | None = None,
    is_full_clip: bool = True,
) -> dict[str, int]:
    tl = entry.get("timeline") if isinstance(entry.get("timeline"), dict) else {}
    resolved_kind = kind if kind in VALID_TAKE_KINDS else _classify_take_kind(entry)
    allow_active_box_trims = resolved_kind in ("box", "layer") or (resolved_kind == "patch" and is_full_clip)
    box_id = _entry_box_id(entry) if source == "active" and allow_active_box_trims else None
    active_box = boxes_by_id.get(box_id) if isinstance(box_id, str) else None

    trims: dict[str, int] = {}
    for key in ("trim_in", "trim_out", "trim_start_frames"):
        for container in (entry, tl, active_box):
            if not isinstance(container, dict):
                continue
            val = container.get(key)
            if type(val) is int:
                trims[key] = val
                break
    return trims


def _safe_filename(name: Any) -> str | None:
    if not isinstance(name, str) or not name:
        return None
    if os.path.basename(name) != name or "/" in name or "\\" in name or "\x00" in name:
        return None
    return name


def _normalize_index(value: Any) -> int | None:
    """Return exact int index values (excluding bool), or None for all other types."""
    return value if type(value) is int else None


def _collect_candidates(sequence_folder: str, manifest: dict[str, Any]) -> list[dict[str, Any]]:
    candidates: list[dict[str, Any]] = []
    for manifest_key, default_kind in _ACTIVE_MANIFEST_COLLECTIONS:
        entries = manifest.get(manifest_key) if isinstance(manifest.get(manifest_key), list) else []
        active_sorted = sorted(
            (entry for entry in entries if isinstance(entry, dict)),
            key=lambda e: (
                idx if (idx := _normalize_index(e.get("index"))) is not None else 0,
                str(e.get("created") or ""),
                str(e.get("stem") or ""),
            ),
        )
        for entry in active_sorted:
            stem = _safe_filename(entry.get("stem"))
            latent_path = os.path.join(sequence_folder, f"{stem}.safetensors") if stem else None
            candidates.append(
                {
                    "source": "active",
                    "source_folder": "",
                    "directory": sequence_folder,
                    "entry": entry,
                    "kind": _classify_take_kind(entry, default_kind=default_kind),
                    "latent_path": latent_path,
                }
            )

    takes_root = os.path.join(sequence_folder, "takes")
    if os.path.isdir(takes_root):
        try:
            with os.scandir(takes_root) as it:
                subdirs = sorted((item for item in it if item.is_dir(follow_symlinks=True)), key=lambda d: d.name)
        except OSError:
            subdirs = []
        take_items: list[dict[str, Any]] = []
        for subdir in subdirs:
            latents: list[str] = []
            try:
                with os.scandir(subdir.path) as items:
                    for item in items:
                        if item.is_file(follow_symlinks=True) and item.name.endswith(".safetensors"):
                            latents.append(item.path)
            except OSError:
                continue
            latents.sort()
            latent_path = latents[0] if len(latents) == 1 else None
            if latent_path:
                _, entry, tensors, header_error = _inspect_safetensors(latent_path)
            else:
                entry, tensors, header_error = None, [], None
            take_items.append(
                {
                    "source": "take",
                    "source_folder": f"takes/{subdir.name}",
                    "directory": subdir.path,
                    "entry": entry,
                    "latent_path": latent_path,
                    "tensors": tensors,
                    "header_checked": latent_path is not None,
                    "header_error": header_error,
                }
            )
        take_items.sort(
            key=lambda item: (
                str((item["entry"] or {}).get("created") or ""),
                item["source_folder"],
                str((item["entry"] or {}).get("stem") or ""),
            )
        )
        candidates.extend(take_items)
    return candidates


def _link_or_copy(src: str, dst: str, link_mode: str) -> str:
    if link_mode == "hardlink":
        try:
            os.link(src, dst)
            return "hardlink"
        except OSError:
            pass
    shutil.copy2(src, dst)
    return "copy"


def _write_text_fsync(path: str, content: str) -> None:
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(content)
        handle.flush()
        os.fsync(handle.fileno())


def _commit_staged_dir(staging_dir: str, destination: str, *, overwrite: bool) -> None:
    """Atomically move `staging_dir` to `destination` without leaving partial bundles on failure."""
    backup_dir: str | None = None
    if os.path.exists(destination):
        with os.scandir(destination) as it:
            has_entries = any(True for _ in it)
        if not has_entries:
            os.rmdir(destination)
        else:
            if not overwrite:
                raise ValueError(
                    f"Destination directory {destination!r} already exists and is not empty; "
                    "enable overwrite to replace it."
                )
            parent = os.path.dirname(destination)
            backup_dir = os.path.join(parent, f".{os.path.basename(destination)}.backup.{uuid.uuid4().hex[:8]}")
            os.rename(destination, backup_dir)
    try:
        os.rename(staging_dir, destination)
    except Exception:
        if backup_dir and os.path.exists(backup_dir) and not os.path.exists(destination):
            try:
                os.rename(backup_dir, destination)
            except OSError:
                pass
        raise
    if backup_dir and os.path.exists(backup_dir):
        shutil.rmtree(backup_dir, ignore_errors=True)


def _filter_sequence_candidates(
    sequence_folder: str,
    *,
    timeline: dict[str, Any] | None,
    filters: dict[str, Any],
    project_id: str | None = None,
    sequence_name: str | None = None,
    seen_created: set[str] | None = None,
    seen_latent_paths: set[str] | None = None,
) -> tuple[dict[str, Any], list[dict[str, Any]], list[dict[str, Any]], int]:
    """Load sequence manifest/marks and partition candidates into matched and skipped lists."""
    manifest = _load_sequence_manifest(sequence_folder)
    marks_map = _load_marks(sequence_folder)
    boxes_by_id, layers_by_key = _index_timeline_prompts(timeline)
    candidates = _collect_candidates(sequence_folder, manifest)

    matched: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    seen = seen_created if seen_created is not None else set()
    seen_latents = seen_latent_paths if seen_latent_paths is not None else set()

    min_rating = filters["min_rating"]
    req_tags = filters["required_tags"]
    exc_tags = filters["excluded_tags"]
    active_only = filters["active_only"]
    continuation_only = filters["continuation_only"]
    include_lineage_parents = filters.get("include_lineage_parents", True)
    allowed_kinds = set(filters["include_kinds"])
    allow_partial_patches = filters["include_partial_patches"]

    curation_skipped_by_created: dict[str, list[tuple[int, dict[str, Any]]]] = {}

    for item in candidates:
        source = item["source"]
        source_folder = item["source_folder"]
        entry = item["entry"]
        kind = (
            item.get("kind") or _classify_take_kind(entry)
            if isinstance(entry, dict)
            else None
        )

        def _skip(reason: str, *, curation_eligible: bool = False) -> None:
            rec: dict[str, Any] = {
                "source": source,
                "source_folder": source_folder,
                "created": entry.get("created") if isinstance(entry, dict) else None,
                "stem": entry.get("stem") if isinstance(entry, dict) else None,
                "box_id": _entry_box_id(entry) if isinstance(entry, dict) else None,
                "kind": kind,
                "reason": reason,
            }
            if project_id is not None:
                rec["project_id"] = project_id
            if sequence_name is not None:
                rec["sequence"] = sequence_name
            skip_idx = len(skipped)
            skipped.append(rec)
            if curation_eligible and isinstance(entry, dict):
                cand_created = entry.get("created")
                if isinstance(cand_created, str) and cand_created.strip():
                    curation_skipped_by_created.setdefault(cand_created.strip(), []).append((skip_idx, item))

        if source == "take" and active_only:
            _skip("active_only", curation_eligible=True)
            continue
        if item.get("header_error") == "invalid_safetensors_header":
            _skip("invalid_safetensors_header")
            continue
        if not isinstance(entry, dict):
            _skip("unreadable_entry")
            continue
        if entry.get("imported"):
            _skip("imported_no_latents")
            continue
        latent_is_full_clip = _entry_latent_is_full_clip(entry)
        if not latent_is_full_clip and not allow_partial_patches:
            _skip("partial_patch_latent")
            continue
        if kind not in allowed_kinds:
            _skip("excluded_kind")
            continue
        latent_path = item["latent_path"]
        if not latent_path or not os.path.isfile(latent_path):
            _skip("missing_latent")
            continue

        raw_created = entry.get("created")
        created = raw_created.strip() if isinstance(raw_created, str) and raw_created.strip() else None
        if created:
            if created in seen:
                _skip("duplicate_created")
                continue

        norm_latent = os.path.normcase(os.path.realpath(os.path.abspath(latent_path)))
        if norm_latent in seen_latents:
            _skip("duplicate_created")
            continue

        mark_rec = marks_map.get(raw_created) if isinstance(raw_created, str) else None
        if mark_rec is None and created is not None:
            mark_rec = marks_map.get(created)
        rating = int(mark_rec.get("rating", 0)) if isinstance(mark_rec, dict) else 0
        tag = str(mark_rec.get("tag", "")) if isinstance(mark_rec, dict) else ""

        if rating < min_rating:
            _skip("rating_below_min", curation_eligible=True)
            continue

        tag_tokens = _tag_tokens(tag)
        if req_tags and not all(req in tag_tokens for req in req_tags):
            _skip("missing_required_tag", curation_eligible=True)
            continue
        if exc_tags and any(exc in tag_tokens for exc in exc_tags):
            _skip("excluded_tag", curation_eligible=True)
            continue

        carried_from = entry.get("carried_from")
        has_carried_from = isinstance(carried_from, str) and bool(carried_from.strip())
        context_frames = int(entry.get("context_frames") or 0)
        if continuation_only and not (has_carried_from or context_frames > 0):
            _skip("not_continuation", curation_eligible=True)
            continue

        if item.get("header_checked"):
            tensors = item.get("tensors") or []
            header_error = item.get("header_error")
        else:
            _, _, tensors, header_error = _inspect_safetensors(latent_path)

        if header_error is not None:
            _skip(header_error)
            continue

        if created:
            seen.add(created)
        seen_latents.add(norm_latent)

        compiled_prompt, validated_spec = _resolve_prompt(entry, boxes_by_id, layers_by_key, kind=kind)
        trim_fields = _resolve_trim_fields(entry, source, boxes_by_id, kind=kind, is_full_clip=latent_is_full_clip)
        matched.append(
            {
                "source": source,
                "source_folder": source_folder,
                "directory": item["directory"],
                "entry": entry,
                "kind": kind,
                "sample_role": "primary",
                "latent_is_full_clip": latent_is_full_clip,
                "trim_fields": trim_fields,
                "latent_path": latent_path,
                "tensors": tensors,
                "rating": rating,
                "tag": tag,
                "prompt": compiled_prompt,
                "prompt_spec": validated_spec,
            }
        )

    # Pass 2: Pull in missing immediate carried_from parents as context-only lineage_parent records.
    if include_lineage_parents and matched:
        promoted_skip_indices: set[int] = set()
        primary_matches = list(matched)
        for sample in primary_matches:
            child_entry = sample["entry"]
            if int(child_entry.get("context_frames") or 0) <= 0:
                continue
            parent_created = child_entry.get("carried_from")
            if not isinstance(parent_created, str) or not parent_created.strip():
                continue
            parent_created = parent_created.strip()
            raw_child_created = child_entry.get("created")
            child_created = (
                raw_child_created.strip()
                if isinstance(raw_child_created, str) and raw_child_created.strip()
                else None
            )
            if parent_created == child_created or parent_created in seen:
                continue
            for skip_idx, p_item in curation_skipped_by_created.get(parent_created, ()):
                if skip_idx in promoted_skip_indices:
                    continue
                p_entry = p_item["entry"]
                if p_item.get("header_error") == "invalid_safetensors_header":
                    continue
                if not isinstance(p_entry, dict):
                    continue
                if p_entry.get("imported"):
                    continue
                p_latent_is_full_clip = _entry_latent_is_full_clip(p_entry)
                if not p_latent_is_full_clip and not allow_partial_patches:
                    continue
                p_kind = p_item.get("kind") or _classify_take_kind(p_entry)
                if p_kind not in allowed_kinds:
                    continue
                p_latent_path = p_item["latent_path"]
                if not p_latent_path or not os.path.isfile(p_latent_path):
                    continue
                p_norm_latent = os.path.normcase(os.path.realpath(os.path.abspath(p_latent_path)))
                if p_norm_latent in seen_latents:
                    continue
                if p_item.get("header_checked"):
                    p_tensors = p_item.get("tensors") or []
                    p_header_error = p_item.get("header_error")
                else:
                    _, _, p_tensors, p_header_error = _inspect_safetensors(p_latent_path)
                if p_header_error is not None:
                    continue

                seen.add(parent_created)
                seen_latents.add(p_norm_latent)
                promoted_skip_indices.add(skip_idx)

                p_raw_created = p_entry.get("created")
                p_mark = marks_map.get(p_raw_created) if isinstance(p_raw_created, str) else None
                if p_mark is None:
                    p_mark = marks_map.get(parent_created)
                p_rating = int(p_mark.get("rating", 0)) if isinstance(p_mark, dict) else 0
                p_tag = str(p_mark.get("tag", "")) if isinstance(p_mark, dict) else ""
                p_prompt, p_spec = _resolve_prompt(p_entry, boxes_by_id, layers_by_key, kind=p_kind)
                p_trim_fields = _resolve_trim_fields(
                    p_entry,
                    p_item["source"],
                    boxes_by_id,
                    kind=p_kind,
                    is_full_clip=p_latent_is_full_clip,
                )
                matched.append(
                    {
                        "source": p_item["source"],
                        "source_folder": p_item["source_folder"],
                        "directory": p_item["directory"],
                        "entry": p_entry,
                        "kind": p_kind,
                        "sample_role": "lineage_parent",
                        "latent_is_full_clip": p_latent_is_full_clip,
                        "trim_fields": p_trim_fields,
                        "latent_path": p_latent_path,
                        "tensors": p_tensors,
                        "rating": p_rating,
                        "tag": p_tag,
                        "prompt": p_prompt,
                        "prompt_spec": p_spec,
                    }
                )
                break

        if promoted_skip_indices:
            skipped = [rec for idx, rec in enumerate(skipped) if idx not in promoted_skip_indices]

    return manifest, matched, skipped, len(candidates)


def _resolve_overlap_filename(
    entry: dict[str, Any],
    latent_path: str,
    fallback_stem: str | None = None,
) -> str | None:
    video_meta = entry.get("video") if isinstance(entry.get("video"), dict) else None
    overlap_meta = video_meta.get("overlap") if isinstance(video_meta, dict) else None
    explicit = _safe_filename(overlap_meta.get("file")) if isinstance(overlap_meta, dict) else None
    if explicit:
        return explicit
    latent_stem = _safe_filename(os.path.splitext(os.path.basename(latent_path))[0])
    stem = _safe_filename(entry.get("stem")) or latent_stem or fallback_stem
    return f"{stem}{OVERLAP_SUFFIX}" if stem else None


def _snapshot_sequence_candidates(
    sequence_folder: str,
    *,
    timeline: dict[str, Any] | None,
    filters: dict[str, Any],
    pin_manager: _PinManager,
    project_id: str | None = None,
    sequence_name: str | None = None,
    seen_created: set[str] | None = None,
    seen_latent_paths: set[str] | None = None,
) -> tuple[dict[str, Any], list[dict[str, Any]], list[dict[str, Any]], int]:
    """Filter candidates and pin every matched source file while the sequence read lock is held."""
    manifest, matched, skipped, candidate_count = _filter_sequence_candidates(
        sequence_folder,
        timeline=timeline,
        filters=filters,
        project_id=project_id,
        sequence_name=sequence_name,
        seen_created=seen_created,
        seen_latent_paths=seen_latent_paths,
    )
    include_video = filters["include_video"]
    include_overlap = filters["include_overlap"]

    for sample in matched:
        entry = sample["entry"]
        is_context_parent = sample.get("sample_role") == "lineage_parent"
        pinned: dict[str, _PinnedFile] = {
            "latent": pin_manager.pin(sample["latent_path"], sequence_folder),
        }

        video_meta = entry.get("video") if isinstance(entry.get("video"), dict) else None
        if include_video and not is_context_parent and video_meta:
            video_name = _safe_filename(video_meta.get("file"))
            if video_name:
                video_src = os.path.join(sample["directory"], video_name)
                if os.path.isfile(video_src):
                    pinned["video"] = pin_manager.pin(video_src, sequence_folder)

        if include_overlap and not is_context_parent:
            overlap_name = _resolve_overlap_filename(entry, sample["latent_path"])
            if overlap_name:
                overlap_src = os.path.join(sample["directory"], overlap_name)
                if os.path.isfile(overlap_src):
                    pinned["overlap"] = pin_manager.pin(overlap_src, sequence_folder)

        sample["pinned_files"] = pinned

    return manifest, matched, skipped, candidate_count


def _stage_pinned_file(pinned: _PinnedFile, dst: str, link_mode: str) -> str:
    if pinned.copied_under_lock:
        os.replace(pinned.pin_path, dst)
        return "copy"
    return _link_or_copy(pinned.pin_path, dst, link_mode)


def _stage_sample_record(
    sample: dict[str, Any],
    *,
    sample_id: str,
    stem: str,
    staging_dir: str,
    include_video: bool,
    include_overlap: bool,
    link_mode: str,
    actual_link_modes: set[str],
    extra_fields: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Stage latent and optional video/overlap files for one matched sample and build its manifest record."""
    entry = sample["entry"]
    tl = entry.get("timeline") if isinstance(entry.get("timeline"), dict) else {}
    pinned_files = sample.get("pinned_files") if isinstance(sample.get("pinned_files"), dict) else None

    latent_rel = f"{SAMPLES_DIRNAME}/{sample_id}.safetensors"
    if pinned_files is not None and "latent" in pinned_files:
        actual_link_modes.add(
            _stage_pinned_file(
                pinned_files["latent"],
                os.path.join(staging_dir, latent_rel),
                link_mode,
            )
        )
    else:
        actual_link_modes.add(
            _link_or_copy(
                sample["latent_path"],
                os.path.join(staging_dir, latent_rel),
                link_mode,
            )
        )
    files_map: dict[str, str] = {"latent": latent_rel}
    sample_role = sample.get("sample_role") or "primary"
    is_context_parent = sample_role == "lineage_parent"

    video_meta = entry.get("video") if isinstance(entry.get("video"), dict) else None
    if include_video and not is_context_parent and video_meta:
        if pinned_files is not None:
            pinned_video = pinned_files.get("video")
            if pinned_video is not None:
                video_rel = f"{SAMPLES_DIRNAME}/{sample_id}.mp4"
                actual_link_modes.add(
                    _stage_pinned_file(pinned_video, os.path.join(staging_dir, video_rel), link_mode)
                )
                files_map["video"] = video_rel
        else:
            video_name = _safe_filename(video_meta.get("file"))
            if video_name:
                video_src = os.path.join(sample["directory"], video_name)
                if os.path.isfile(video_src):
                    video_rel = f"{SAMPLES_DIRNAME}/{sample_id}.mp4"
                    actual_link_modes.add(
                        _link_or_copy(video_src, os.path.join(staging_dir, video_rel), link_mode)
                    )
                    files_map["video"] = video_rel

    if include_overlap and not is_context_parent:
        if pinned_files is not None:
            pinned_overlap = pinned_files.get("overlap")
            if pinned_overlap is not None:
                overlap_rel = f"{SAMPLES_DIRNAME}/{sample_id}{OVERLAP_SUFFIX}"
                actual_link_modes.add(
                    _stage_pinned_file(pinned_overlap, os.path.join(staging_dir, overlap_rel), link_mode)
                )
                files_map["overlap"] = overlap_rel
        else:
            overlap_name = _resolve_overlap_filename(entry, sample["latent_path"], fallback_stem=stem)
            if overlap_name:
                overlap_src = os.path.join(sample["directory"], overlap_name)
                if os.path.isfile(overlap_src):
                    overlap_rel = f"{SAMPLES_DIRNAME}/{sample_id}{OVERLAP_SUFFIX}"
                    actual_link_modes.add(
                        _link_or_copy(overlap_src, os.path.join(staging_dir, overlap_rel), link_mode)
                    )
                    files_map["overlap"] = overlap_rel

    generation = copy.deepcopy(entry.get("generation")) if isinstance(entry.get("generation"), dict) else {}

    record: dict[str, Any] = {
        "sample_id": sample_id,
        **(extra_fields or {}),
        "sample_role": sample_role,
        "source": sample["source"],
        "source_folder": sample["source_folder"],
        "kind": sample["kind"],
        "latent_is_full_clip": sample["latent_is_full_clip"],
        "index": _normalize_index(entry.get("index")),
        "stem": stem,
        "box_id": _entry_box_id(entry),
        "layer_id": _entry_layer_id(entry),
        "created": entry.get("created"),
        "carried_from": entry.get("carried_from"),
        "context_frames": int(entry.get("context_frames") or 0),
        "frames": entry.get("frames"),
        "played": _played_frames(entry),
        "carried_audio": bool(entry.get("carried_audio", False)),
        "latent_width": entry.get("latent_width"),
        "latent_height": entry.get("latent_height"),
        "audio_sample_rate": entry.get("audio_sample_rate"),
        "seed": tl.get("seed"),
        "rating": sample["rating"],
        "tag": sample["tag"],
        "prompt": sample["prompt"],
        "generation": generation,
        "tensors": list(sample["tensors"]),
        "files": files_map,
    }
    for trim_key, trim_val in sample["trim_fields"].items():
        record[trim_key] = trim_val
    if sample["prompt_spec"] is not None:
        record["prompt_spec"] = sample["prompt_spec"]
    if video_meta is not None:
        record["video"] = copy.deepcopy(video_meta)

    return record


def _summarize_lineage_counts(records: list[dict[str, Any]]) -> tuple[int, int, int]:
    """Return `(lineage_parent_count, verified_pair_count, orphaned_continuation_count)` for matched or exported records."""
    created_by_seq: dict[str, set[str]] = {}
    lineage_parent_count = 0
    for rec in records:
        if rec.get("sample_role") == "lineage_parent":
            lineage_parent_count += 1
        entry = rec["entry"] if isinstance(rec.get("entry"), dict) else rec
        seq_key = str(rec.get("sequence") or "")
        created = entry.get("created")
        if isinstance(created, str) and created.strip():
            created_by_seq.setdefault(seq_key, set()).add(created.strip())

    verified_pair_count = 0
    orphaned_continuation_count = 0
    for rec in records:
        if rec.get("sample_role") == "lineage_parent":
            continue
        entry = rec["entry"] if isinstance(rec.get("entry"), dict) else rec
        carried_from = entry.get("carried_from")
        context_frames = int(entry.get("context_frames") or 0)
        if context_frames <= 0 or not isinstance(carried_from, str) or not carried_from.strip():
            continue
        parent_id = carried_from.strip()
        raw_created = entry.get("created")
        own_created = raw_created.strip() if isinstance(raw_created, str) and raw_created.strip() else None
        seq_key = str(rec.get("sequence") or "")
        if parent_id != own_created and parent_id in created_by_seq.get(seq_key, ()):
            verified_pair_count += 1
        else:
            orphaned_continuation_count += 1

    return lineage_parent_count, verified_pair_count, orphaned_continuation_count


def export_sequence_dataset(
    sequence_folder: str,
    output_dir: str | None,
    *,
    project_metadata: dict[str, Any] | None = None,
    timeline: dict[str, Any] | None = None,
    allowed_root: str | None = None,
    min_rating: int = 0,
    required_tags: list[str] | tuple[str, ...] | None = None,
    excluded_tags: list[str] | tuple[str, ...] | None = None,
    active_only: bool = False,
    continuation_only: bool = False,
    include_lineage_parents: bool = True,
    include_kinds: list[str] | tuple[str, ...] | None = None,
    include_partial_patches: bool = False,
    include_video: bool = True,
    include_overlap: bool = True,
    link_mode: str = "hardlink",
    overwrite: bool = False,
    dry_run: bool = False,
    lock_factory: Callable[[str], contextlib.AbstractContextManager[Any]] | None = None,
) -> dict[str, Any]:
    """Export a filtered dataset bundle from `sequence_folder` to `output_dir`.

    Never decodes latents or re-encodes video. Snapshots metadata and pins matched source
    files under `lock_factory(sequence_folder)` (when provided), then releases the lock
    before copying/linking files, fsyncing manifests, and atomically committing `output_dir`.
    When `dry_run=True`, runs candidate filtering under `lock_factory` without writing any files.
    """
    if not isinstance(sequence_folder, str) or not os.path.isdir(sequence_folder):
        raise ValueError(f"Sequence folder does not exist: {sequence_folder!r}")
    if not isinstance(dry_run, bool):
        raise ValueError("dry_run must be a boolean.")

    filters = _validate_filters(
        min_rating=min_rating,
        required_tags=required_tags,
        excluded_tags=excluded_tags,
        active_only=active_only,
        continuation_only=continuation_only,
        include_lineage_parents=include_lineage_parents,
        include_kinds=include_kinds,
        include_partial_patches=include_partial_patches,
        include_video=include_video,
        include_overlap=include_overlap,
        link_mode=link_mode,
        overwrite=overwrite,
    )

    proj_meta = dict(project_metadata or {})
    default_name = str(proj_meta.get("id") or proj_meta.get("sequence") or os.path.basename(sequence_folder))
    destination = _validate_destination(
        output_dir,
        allowed_root=allowed_root,
        default_name=default_name,
        sequence_folder=sequence_folder,
        overwrite=overwrite,
        dry_run=dry_run,
    )

    public_filters = {k: v for k, v in filters.items() if k != "overwrite"}
    if dry_run:
        lock_ctx = lock_factory(sequence_folder) if lock_factory is not None else contextlib.nullcontext()
        with lock_ctx:
            manifest, matched, skipped, _candidate_count = _filter_sequence_candidates(
                sequence_folder,
                timeline=timeline,
                filters=filters,
                project_id=proj_meta.get("id"),
                sequence_name=proj_meta.get("sequence"),
            )
        lineage_parent_count, verified_pair_count, orphaned_continuation_count = _summarize_lineage_counts(matched)
        seq_name = proj_meta.get("sequence") or manifest.get("name") or os.path.basename(sequence_folder)
        project_summary = {
            "id": proj_meta.get("id"),
            "title": proj_meta.get("title") or manifest.get("name") or os.path.basename(sequence_folder),
            "sequence": seq_name,
            "revision": proj_meta.get("revision"),
            "split": None,
            "sample_count": len(matched),
            "skipped_count": len(skipped),
        }
        return {
            "ok": True,
            "dry_run": True,
            "format": DATASET_FORMAT,
            "version": DATASET_VERSION,
            "project_id": proj_meta.get("id"),
            "sequence": seq_name,
            "projects": [project_summary],
            "skipped_projects": [],
            "splits": None,
            "output_dir": destination,
            "manifest_path": None,
            "metadata_path": None,
            "sample_count": len(matched),
            "lineage_parent_count": lineage_parent_count,
            "verified_pair_count": verified_pair_count,
            "orphaned_continuation_count": orphaned_continuation_count,
            "skipped_count": len(skipped),
            "skipped": skipped,
            "filters": public_filters,
        }

    assert destination is not None
    parent_dir = os.path.dirname(destination)
    os.makedirs(parent_dir, exist_ok=True)
    staging_dir = tempfile.mkdtemp(dir=parent_dir, prefix=f".{os.path.basename(destination)}.export.")
    pin_manager = _PinManager(parent_dir, prefix=f".{os.path.basename(destination)}.pins.")

    try:
        # Phase 1: Snapshot metadata and pin matched source files under the sequence read lock.
        lock_ctx = lock_factory(sequence_folder) if lock_factory is not None else contextlib.nullcontext()
        with lock_ctx:
            manifest, matched, skipped, candidate_count = _snapshot_sequence_candidates(
                sequence_folder,
                timeline=timeline,
                filters=filters,
                pin_manager=pin_manager,
                project_id=proj_meta.get("id"),
                sequence_name=proj_meta.get("sequence"),
            )

        # Phase 2: Stage pinned files, write manifests with fsync, and commit unlocked.
        samples_dir = os.path.join(staging_dir, SAMPLES_DIRNAME)
        os.makedirs(samples_dir, exist_ok=True)

        records: list[dict[str, Any]] = []
        actual_link_modes: set[str] = set()

        for idx, sample in enumerate(matched, start=1):
            entry = sample["entry"]
            stem = _safe_filename(entry.get("stem")) or f"seg_{idx:04d}"
            sample_id = f"{idx:04d}_{stem}"
            records.append(
                _stage_sample_record(
                    sample,
                    sample_id=sample_id,
                    stem=stem,
                    staging_dir=staging_dir,
                    include_video=include_video,
                    include_overlap=include_overlap,
                    link_mode=link_mode,
                    actual_link_modes=actual_link_modes,
                )
            )

        manifest_lines = [
            json.dumps(rec, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":"))
            for rec in records
        ]
        manifest_text = ("\n".join(manifest_lines) + "\n") if manifest_lines else ""
        _write_text_fsync(os.path.join(staging_dir, MANIFEST_FILENAME), manifest_text)

        lineage_parent_count, verified_pair_count, orphaned_continuation_count = _summarize_lineage_counts(records)

        metadata = {
            "format": DATASET_FORMAT,
            "version": DATASET_VERSION,
            "exported": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
            "project": {
                "id": proj_meta.get("id"),
                "title": proj_meta.get("title") or manifest.get("name") or os.path.basename(sequence_folder),
                "sequence": proj_meta.get("sequence") or manifest.get("name") or os.path.basename(sequence_folder),
                "revision": proj_meta.get("revision"),
            },
            "filters": public_filters,
            "link_modes_used": sorted(actual_link_modes),
            "counts": {
                "candidates": candidate_count,
                "exported": len(records),
                "lineage_parent_count": lineage_parent_count,
                "verified_pair_count": verified_pair_count,
                "orphaned_continuation_count": orphaned_continuation_count,
                "skipped": len(skipped),
            },
            "manifest_file": MANIFEST_FILENAME,
            "samples_dir": SAMPLES_DIRNAME,
            "skipped": skipped,
        }
        metadata_text = json.dumps(metadata, ensure_ascii=False, allow_nan=False, sort_keys=True, indent=2) + "\n"
        _write_text_fsync(os.path.join(staging_dir, METADATA_FILENAME), metadata_text)

        pin_manager.close()
        _commit_staged_dir(staging_dir, destination, overwrite=overwrite)
        staging_dir = ""
    finally:
        pin_manager.close()
        if staging_dir and os.path.exists(staging_dir):
            shutil.rmtree(staging_dir, ignore_errors=True)

    seq_name = proj_meta.get("sequence") or manifest.get("name") or os.path.basename(sequence_folder)
    project_summary = {
        "id": proj_meta.get("id"),
        "title": proj_meta.get("title") or manifest.get("name") or os.path.basename(sequence_folder),
        "sequence": seq_name,
        "revision": proj_meta.get("revision"),
        "split": None,
        "sample_count": len(records),
        "skipped_count": len(skipped),
    }
    return {
        "ok": True,
        "dry_run": False,
        "format": DATASET_FORMAT,
        "version": DATASET_VERSION,
        "project_id": proj_meta.get("id"),
        "sequence": seq_name,
        "projects": [project_summary],
        "skipped_projects": [],
        "splits": None,
        "output_dir": destination,
        "manifest_path": os.path.join(destination, MANIFEST_FILENAME),
        "metadata_path": os.path.join(destination, METADATA_FILENAME),
        "sample_count": len(records),
        "lineage_parent_count": lineage_parent_count,
        "verified_pair_count": verified_pair_count,
        "orphaned_continuation_count": orphaned_continuation_count,
        "skipped_count": len(skipped),
        "skipped": skipped,
        "filters": public_filters,
    }


_UNSET: Any = object()


def export_project_dataset(
    project_id: str,
    *,
    output_dir: str | None = None,
    allowed_root: Any = _UNSET,
    min_rating: int = 0,
    required_tags: list[str] | tuple[str, ...] | None = None,
    excluded_tags: list[str] | tuple[str, ...] | None = None,
    active_only: bool = False,
    continuation_only: bool = False,
    include_lineage_parents: bool = True,
    include_kinds: list[str] | tuple[str, ...] | None = None,
    include_partial_patches: bool = False,
    include_video: bool = True,
    include_overlap: bool = True,
    link_mode: str = "hardlink",
    overwrite: bool = False,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Export a curated dataset bundle for a saved Studio project under its sequence read lock."""
    from . import nodes, project_store, store

    pid = project_store._validate_id(project_id, "project_id")
    with project_store.LOCK:
        current = project_store.load_current(pid)
    if current is None:
        raise ValueError(f"Project {pid!r} not found.")

    sequence_name = current.get("sequence") or ""
    if not sequence_name:
        raise ValueError(f"Project {pid!r} has no associated sequence folder.")

    seq_folder = store.sequence_dir(nodes.sequences_root(), sequence_name)
    if not os.path.isdir(seq_folder):
        raise ValueError(f"Sequence folder for project {pid!r} ({sequence_name!r}) does not exist.")

    root = datasets_root() if allowed_root is _UNSET else allowed_root
    project_meta = {
        "id": current.get("id") or pid,
        "title": current.get("title") or "Untitled project",
        "sequence": sequence_name,
        "revision": current.get("revision"),
    }
    timeline = current.get("timeline") if isinstance(current.get("timeline"), dict) else {}

    return export_sequence_dataset(
        seq_folder,
        output_dir,
        project_metadata=project_meta,
        timeline=timeline,
        allowed_root=root,
        min_rating=min_rating,
        required_tags=required_tags,
        excluded_tags=excluded_tags,
        active_only=active_only,
        continuation_only=continuation_only,
        include_lineage_parents=include_lineage_parents,
        include_kinds=include_kinds,
        include_partial_patches=include_partial_patches,
        include_video=include_video,
        include_overlap=include_overlap,
        link_mode=link_mode,
        overwrite=overwrite,
        dry_run=dry_run,
        lock_factory=nodes.sequence_read_lock,
    )


def export_sequences_dataset(
    sequence_sources: list[dict[str, Any]] | tuple[dict[str, Any], ...],
    output_dir: str | None,
    *,
    allowed_root: str | None = None,
    min_rating: int = 0,
    required_tags: list[str] | tuple[str, ...] | None = None,
    excluded_tags: list[str] | tuple[str, ...] | None = None,
    active_only: bool = False,
    continuation_only: bool = False,
    include_lineage_parents: bool = True,
    include_kinds: list[str] | tuple[str, ...] | None = None,
    include_partial_patches: bool = False,
    include_video: bool = True,
    include_overlap: bool = True,
    link_mode: str = "hardlink",
    overwrite: bool = False,
    dry_run: bool = False,
    test_fraction: float = 0.25,
    split_seed: int = 42,
    folder: str | None = None,
    skipped_projects: list[dict[str, Any]] | tuple[dict[str, Any], ...] | None = None,
    lock_factory: Callable[[str], contextlib.AbstractContextManager[Any]] | None = None,
) -> dict[str, Any]:
    """Package one or more sequence folders into one atomic multi-sequence `h3c-dataset-v1` corpus.

    Each item in `sequence_sources` is a dict with:
      - `sequence_folder`: path to sequence directory on disk
      - `project_metadata` (optional): dict with `id`, `title`, `sequence`, `revision`
      - `timeline` (optional): project timeline dict

    Snapshots one sequence folder at a time under `lock_factory(sequence_folder)` (when provided),
    pins matched source files, assigns train/test splits across populated sequences, and runs all
    file staging, manifest fsyncs, and atomic commit unlocked. When `dry_run=True`, runs Phase 1
    candidate filtering without creating temporary directories, pinning files, or writing output.
    """
    if not isinstance(sequence_sources, (list, tuple)) or not sequence_sources:
        raise ValueError("At least one sequence source is required.")
    if not isinstance(dry_run, bool):
        raise ValueError("dry_run must be a boolean.")

    filters = _validate_filters(
        min_rating=min_rating,
        required_tags=required_tags,
        excluded_tags=excluded_tags,
        active_only=active_only,
        continuation_only=continuation_only,
        include_lineage_parents=include_lineage_parents,
        include_kinds=include_kinds,
        include_partial_patches=include_partial_patches,
        include_video=include_video,
        include_overlap=include_overlap,
        link_mode=link_mode,
        overwrite=overwrite,
    )
    frac, seed_int = _validate_split_options(test_fraction=test_fraction, split_seed=split_seed)
    skipped_projects_list = [dict(item) for item in (skipped_projects or ())]

    normalized_sources: list[dict[str, Any]] = []
    for raw in sequence_sources:
        if not isinstance(raw, dict):
            raise ValueError("Each sequence source must be a dict.")
        seq_folder = raw.get("sequence_folder")
        if not isinstance(seq_folder, str) or not os.path.isdir(seq_folder):
            raise ValueError(f"Sequence folder does not exist: {seq_folder!r}")
        proj_meta = dict(raw.get("project_metadata") or {})
        timeline = raw.get("timeline") if isinstance(raw.get("timeline"), dict) else None
        explicit_seq = proj_meta.get("sequence")
        if explicit_seq:
            seq_name = str(explicit_seq)
        else:
            probe_lock = lock_factory(seq_folder) if lock_factory is not None else contextlib.nullcontext()
            with probe_lock:
                manifest_probe = _load_sequence_manifest(seq_folder)
            seq_name = str(manifest_probe.get("name") or os.path.basename(os.path.normpath(seq_folder)))
        normalized_sources.append(
            {
                "sequence_folder": seq_folder,
                "sequence": seq_name,
                "project_metadata": proj_meta,
                "timeline": timeline,
            }
        )

    # Sort deterministically so output is invariant to input order
    normalized_sources.sort(
        key=lambda item: (
            item["sequence"],
            str(item["project_metadata"].get("id") or ""),
            os.path.normcase(os.path.realpath(os.path.abspath(item["sequence_folder"]))),
        )
    )

    if folder:
        default_name = f"corpus_{_safe_token(folder, 'folder')}"
    elif len(normalized_sources) == 1:
        only = normalized_sources[0]
        default_name = str(only["project_metadata"].get("id") or only["sequence"])
    else:
        sig_input = "|".join(
            f"{s['project_metadata'].get('id') or ''}:{s['sequence']}" for s in normalized_sources
        )
        digest = hashlib.sha256(sig_input.encode("utf-8")).hexdigest()[:8]
        default_name = f"corpus_{len(normalized_sources)}p_{digest}"

    destination = _validate_destination(
        output_dir,
        allowed_root=allowed_root,
        default_name=default_name,
        sequence_folders=[s["sequence_folder"] for s in normalized_sources],
        overwrite=overwrite,
        dry_run=dry_run,
    )

    unique_sequences = sorted({s["sequence"] for s in normalized_sources})

    # Build collision-free safe prefixes per unique sequence name
    seq_prefixes: dict[str, str] = {}
    used_prefixes: set[str] = set()
    for seq_name in unique_sequences:
        base_prefix = _safe_token(seq_name, "seq")
        prefix = base_prefix
        if prefix in used_prefixes:
            short_hash = hashlib.sha256(seq_name.encode("utf-8")).hexdigest()[:6]
            prefix = f"{base_prefix}_{short_hash}"
            suffix = 2
            while prefix in used_prefixes:
                prefix = f"{base_prefix}_{short_hash}_{suffix}"
                suffix += 1
        used_prefixes.add(prefix)
        seq_prefixes[seq_name] = prefix

    folder_groups: dict[str, list[tuple[int, dict[str, Any]]]] = {}
    for src_idx, src in enumerate(normalized_sources):
        norm_folder = os.path.normcase(os.path.realpath(os.path.abspath(src["sequence_folder"])))
        folder_groups.setdefault(norm_folder, []).append((src_idx, src))

    public_filters = {
        **{k: v for k, v in filters.items() if k != "overwrite"},
        "test_fraction": frac,
        "split_seed": seed_int,
    }

    def _summarize_phase1(
        per_source_results: dict[int, tuple[dict[str, Any], list[dict[str, Any]], list[dict[str, Any]], int]],
    ) -> tuple[
        list[dict[str, Any]],
        list[dict[str, Any]],
        list[dict[str, Any]],
        dict[str, Any],
        dict[str, Any],
        int,
    ]:
        # Assign splits only across sequences with at least one matched sample
        populated_sequences = sorted(
            {
                normalized_sources[src_idx]["sequence"]
                for src_idx in range(len(normalized_sources))
                if per_source_results[src_idx][1]
            }
        )
        sequence_splits = assign_sequence_splits(populated_sequences, test_fraction=frac, seed=seed_int)

        all_matched: list[dict[str, Any]] = []
        all_skipped: list[dict[str, Any]] = []
        projects_summary: list[dict[str, Any]] = []
        split_counts = {"train": 0, "test": 0}
        total_candidates = 0

        for src_idx, src in enumerate(normalized_sources):
            proj_meta = src["project_metadata"]
            seq_name = src["sequence"]
            pid = proj_meta.get("id")
            manifest, matched, skipped, cand_count = per_source_results[src_idx]
            total_candidates += cand_count
            all_skipped.extend(skipped)

            split_label = sequence_splits.get(seq_name)
            for sample in matched:
                sample_split = split_label or "train"
                sample["project_id"] = pid
                sample["sequence"] = seq_name
                sample["split"] = sample_split
                sample["seq_prefix"] = seq_prefixes[seq_name]
                split_counts[sample_split] = split_counts.get(sample_split, 0) + 1
                all_matched.append(sample)

            projects_summary.append(
                {
                    "id": pid,
                    "title": proj_meta.get("title") or manifest.get("name") or seq_name,
                    "sequence": seq_name,
                    "revision": proj_meta.get("revision"),
                    "split": split_label,
                    "sample_count": len(matched),
                    "skipped_count": len(skipped),
                }
            )

        train_sequences = [s for s in populated_sequences if sequence_splits.get(s) == "train"]
        test_sequences = [s for s in populated_sequences if sequence_splits.get(s) == "test"]
        splits_summary = {
            "strategy": "sequence_hash",
            "test_fraction": frac,
            "split_seed": seed_int,
            "sequence_splits": sequence_splits,
            "train_sequences": train_sequences,
            "test_sequences": test_sequences,
            "counts": split_counts,
        }

        if len(projects_summary) == 1:
            primary_project = {
                "id": projects_summary[0]["id"],
                "title": projects_summary[0]["title"],
                "sequence": projects_summary[0]["sequence"],
                "revision": projects_summary[0]["revision"],
            }
        else:
            corpus_title = f"Folder: {folder}" if folder else f"Corpus ({len(projects_summary)} projects)"
            primary_project = {
                "id": None,
                "title": corpus_title,
                "sequence": None,
                "revision": None,
            }

        return all_matched, all_skipped, projects_summary, splits_summary, primary_project, total_candidates

    if dry_run:
        per_source_results: dict[int, tuple[dict[str, Any], list[dict[str, Any]], list[dict[str, Any]], int]] = {}
        for norm_folder in sorted(folder_groups):
            group = folder_groups[norm_folder]
            lock_folder = group[0][1]["sequence_folder"]
            folder_seen_created: set[str] = set()
            folder_seen_latents: set[str] = set()
            lock_ctx = lock_factory(lock_folder) if lock_factory is not None else contextlib.nullcontext()
            with lock_ctx:
                for src_idx, src in group:
                    proj_meta = src["project_metadata"]
                    seq_name = src["sequence"]
                    pid = proj_meta.get("id")
                    per_source_results[src_idx] = _filter_sequence_candidates(
                        src["sequence_folder"],
                        timeline=src["timeline"],
                        filters=filters,
                        project_id=pid,
                        sequence_name=seq_name,
                        seen_created=folder_seen_created,
                        seen_latent_paths=folder_seen_latents,
                    )

        all_matched, all_skipped, projects_summary, splits_summary, primary_project, _total_candidates = (
            _summarize_phase1(per_source_results)
        )
        lineage_parent_count, verified_pair_count, orphaned_continuation_count = _summarize_lineage_counts(all_matched)
        return {
            "ok": True,
            "dry_run": True,
            "format": DATASET_FORMAT,
            "version": DATASET_VERSION,
            "project_id": primary_project["id"],
            "project_ids": [p["id"] for p in projects_summary if p.get("id")],
            "folder": folder,
            "sequence": primary_project["sequence"],
            "sequences": unique_sequences,
            "projects": projects_summary,
            "skipped_projects": skipped_projects_list,
            "splits": splits_summary,
            "output_dir": destination,
            "manifest_path": None,
            "metadata_path": None,
            "sample_count": len(all_matched),
            "lineage_parent_count": lineage_parent_count,
            "verified_pair_count": verified_pair_count,
            "orphaned_continuation_count": orphaned_continuation_count,
            "skipped_count": len(all_skipped),
            "skipped": all_skipped,
            "filters": public_filters,
        }

    assert destination is not None
    parent_dir = os.path.dirname(destination)
    os.makedirs(parent_dir, exist_ok=True)
    staging_dir = tempfile.mkdtemp(dir=parent_dir, prefix=f".{os.path.basename(destination)}.export.")
    pin_manager = _PinManager(parent_dir, prefix=f".{os.path.basename(destination)}.pins.")

    try:
        # Phase 1: Snapshot metadata and pin matched source files, locking one sequence folder at a time.
        per_source_results = {}
        for norm_folder in sorted(folder_groups):
            group = folder_groups[norm_folder]
            lock_folder = group[0][1]["sequence_folder"]
            folder_seen_created = set()
            folder_seen_latents = set()
            lock_ctx = lock_factory(lock_folder) if lock_factory is not None else contextlib.nullcontext()
            with lock_ctx:
                for src_idx, src in group:
                    proj_meta = src["project_metadata"]
                    seq_name = src["sequence"]
                    pid = proj_meta.get("id")
                    per_source_results[src_idx] = _snapshot_sequence_candidates(
                        src["sequence_folder"],
                        timeline=src["timeline"],
                        filters=filters,
                        pin_manager=pin_manager,
                        project_id=pid,
                        sequence_name=seq_name,
                        seen_created=folder_seen_created,
                        seen_latent_paths=folder_seen_latents,
                    )

        all_matched, all_skipped, projects_summary, splits_summary, primary_project, total_candidates = (
            _summarize_phase1(per_source_results)
        )

        # Phase 2: Stage pinned files, write manifests with fsync, and commit unlocked.
        samples_dir = os.path.join(staging_dir, SAMPLES_DIRNAME)
        os.makedirs(samples_dir, exist_ok=True)

        records: list[dict[str, Any]] = []
        actual_link_modes: set[str] = set()
        used_sample_ids: set[str] = set()

        for idx, sample in enumerate(all_matched, start=1):
            entry = sample["entry"]
            stem = _safe_filename(entry.get("stem")) or f"seg_{idx:04d}"
            base_id = f"{sample['seq_prefix']}_{idx:04d}_{stem}"
            sample_id = base_id
            disambig = 2
            while sample_id in used_sample_ids:
                sample_id = f"{base_id}_{disambig}"
                disambig += 1
            used_sample_ids.add(sample_id)

            split_label = sample["split"]
            records.append(
                _stage_sample_record(
                    sample,
                    sample_id=sample_id,
                    stem=stem,
                    staging_dir=staging_dir,
                    include_video=include_video,
                    include_overlap=include_overlap,
                    link_mode=link_mode,
                    actual_link_modes=actual_link_modes,
                    extra_fields={
                        "project_id": sample["project_id"],
                        "sequence": sample["sequence"],
                        "split": split_label,
                    },
                )
            )

        manifest_lines = [
            json.dumps(rec, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":"))
            for rec in records
        ]
        manifest_text = ("\n".join(manifest_lines) + "\n") if manifest_lines else ""
        _write_text_fsync(os.path.join(staging_dir, MANIFEST_FILENAME), manifest_text)

        lineage_parent_count, verified_pair_count, orphaned_continuation_count = _summarize_lineage_counts(records)

        metadata = {
            "format": DATASET_FORMAT,
            "version": DATASET_VERSION,
            "exported": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
            "project": primary_project,
            "projects": projects_summary,
            "skipped_projects": skipped_projects_list,
            "folder": folder,
            "splits": splits_summary,
            "filters": public_filters,
            "link_modes_used": sorted(actual_link_modes),
            "counts": {
                "candidates": total_candidates,
                "exported": len(records),
                "lineage_parent_count": lineage_parent_count,
                "verified_pair_count": verified_pair_count,
                "orphaned_continuation_count": orphaned_continuation_count,
                "skipped": len(all_skipped),
            },
            "manifest_file": MANIFEST_FILENAME,
            "samples_dir": SAMPLES_DIRNAME,
            "skipped": all_skipped,
        }
        metadata_text = json.dumps(metadata, ensure_ascii=False, allow_nan=False, sort_keys=True, indent=2) + "\n"
        _write_text_fsync(os.path.join(staging_dir, METADATA_FILENAME), metadata_text)

        pin_manager.close()
        _commit_staged_dir(staging_dir, destination, overwrite=overwrite)
        staging_dir = ""
    finally:
        pin_manager.close()
        if staging_dir and os.path.exists(staging_dir):
            shutil.rmtree(staging_dir, ignore_errors=True)

    return {
        "ok": True,
        "dry_run": False,
        "format": DATASET_FORMAT,
        "version": DATASET_VERSION,
        "project_id": primary_project["id"],
        "project_ids": [p["id"] for p in projects_summary if p.get("id")],
        "folder": folder,
        "sequence": primary_project["sequence"],
        "sequences": unique_sequences,
        "projects": projects_summary,
        "skipped_projects": skipped_projects_list,
        "splits": splits_summary,
        "output_dir": destination,
        "manifest_path": os.path.join(destination, MANIFEST_FILENAME),
        "metadata_path": os.path.join(destination, METADATA_FILENAME),
        "sample_count": len(records),
        "lineage_parent_count": lineage_parent_count,
        "verified_pair_count": verified_pair_count,
        "orphaned_continuation_count": orphaned_continuation_count,
        "skipped_count": len(all_skipped),
        "skipped": all_skipped,
        "filters": public_filters,
    }


def export_corpus_dataset(
    project_ids: list[str] | tuple[str, ...] | None = None,
    *,
    folder: str | None = None,
    output_dir: str | None = None,
    allowed_root: Any = _UNSET,
    min_rating: int = 0,
    required_tags: list[str] | tuple[str, ...] | None = None,
    excluded_tags: list[str] | tuple[str, ...] | None = None,
    active_only: bool = False,
    continuation_only: bool = False,
    include_lineage_parents: bool = True,
    include_kinds: list[str] | tuple[str, ...] | None = None,
    include_partial_patches: bool = False,
    include_video: bool = True,
    include_overlap: bool = True,
    link_mode: str = "hardlink",
    overwrite: bool = False,
    dry_run: bool = False,
    test_fraction: float = 0.25,
    split_seed: int = 42,
) -> dict[str, Any]:
    """Export one or more Studio projects (by explicit IDs or library folder) into one atomic corpus bundle.

    Acquires `sequence_read_lock` for one sequence folder at a time in sorted order during
    metadata snapshotting and file pinning, then stages and commits unlocked. In folder mode,
    projects lacking a rendered sequence directory are skipped and reported in `skipped_projects`.
    """
    from . import nodes, project_store, store

    has_ids = project_ids is not None
    has_folder = folder is not None and (not isinstance(folder, str) or bool(folder.strip()))
    if has_ids and has_folder:
        raise ValueError("Specify either project_ids or folder, not both.")
    if not has_ids and not has_folder:
        raise ValueError("Specify project_ids or folder.")

    resolved_folder: str | None = None
    target_ids: list[str] = []
    batched_loader = getattr(project_store, "load_corpus_projects", None)
    project_entries: list[tuple[str, dict[str, Any] | None]] = []

    if has_folder:
        if not isinstance(folder, str) or not folder.strip():
            raise ValueError("folder must be a non-empty string.")
        resolved_folder = folder.strip()
        if callable(batched_loader):
            loaded_projects = batched_loader(folder=resolved_folder)
            if not loaded_projects:
                raise ValueError(f"No active projects found in folder {resolved_folder!r}.")
            project_entries = [(str(item.get("id") or ""), item) for item in loaded_projects]
        else:
            from . import library_service

            listing = library_service.list_projects(
                folder=resolved_folder,
                view="active",
                include_projects=True,
            )
            found_projects = listing.get("projects") if isinstance(listing, dict) else []
            target_ids = [
                str(item["id"])
                for item in (found_projects or [])
                if isinstance(item, dict) and item.get("id")
            ]
            if not target_ids:
                raise ValueError(f"No active projects found in folder {resolved_folder!r}.")
            with project_store.LOCK:
                project_entries = [(pid, project_store.load_current(pid)) for pid in target_ids]
    else:
        if not isinstance(project_ids, (list, tuple)) or not project_ids:
            raise ValueError("project_ids must be a non-empty list of project IDs.")
        seen_ids: set[str] = set()
        for raw_pid in project_ids:
            pid = project_store._validate_id(raw_pid, "project_id")
            if pid not in seen_ids:
                seen_ids.add(pid)
                target_ids.append(pid)
        if callable(batched_loader):
            loaded_projects = batched_loader(project_ids=target_ids)
            loaded_by_id = {str(item.get("id") or ""): item for item in loaded_projects}
            project_entries = [(pid, loaded_by_id.get(pid)) for pid in target_ids]
        else:
            with project_store.LOCK:
                project_entries = [(pid, project_store.load_current(pid)) for pid in target_ids]

    sources: list[dict[str, Any]] = []
    skipped_projects: list[dict[str, Any]] = []
    for pid, current in project_entries:
        if current is None:
            if has_folder:
                skipped_projects.append(
                    {
                        "id": pid,
                        "title": pid,
                        "sequence": None,
                        "reason": "project_not_found",
                    }
                )
                continue
            raise ValueError(f"Project {pid!r} not found.")
        sequence_name = current.get("sequence") or ""
        if not sequence_name:
            if has_folder:
                skipped_projects.append(
                    {
                        "id": current.get("id") or pid,
                        "title": current.get("title") or "Untitled project",
                        "sequence": None,
                        "reason": "no_sequence",
                    }
                )
                continue
            raise ValueError(f"Project {pid!r} has no associated sequence folder.")
        seq_folder = store.sequence_dir(nodes.sequences_root(), sequence_name)
        if not os.path.isdir(seq_folder):
            if has_folder:
                skipped_projects.append(
                    {
                        "id": current.get("id") or pid,
                        "title": current.get("title") or "Untitled project",
                        "sequence": sequence_name,
                        "reason": "missing_sequence_folder",
                    }
                )
                continue
            raise ValueError(f"Sequence folder for project {pid!r} ({sequence_name!r}) does not exist.")
        sources.append(
            {
                "sequence_folder": seq_folder,
                "project_metadata": {
                    "id": current.get("id") or pid,
                    "title": current.get("title") or "Untitled project",
                    "sequence": sequence_name,
                    "revision": current.get("revision"),
                },
                "timeline": current.get("timeline") if isinstance(current.get("timeline"), dict) else {},
            }
        )

    if not sources:
        raise ValueError(
            f"No exportable projects with rendered sequence folders found in folder {resolved_folder!r}."
        )

    root = datasets_root() if allowed_root is _UNSET else allowed_root

    return export_sequences_dataset(
        sources,
        output_dir,
        allowed_root=root,
        min_rating=min_rating,
        required_tags=required_tags,
        excluded_tags=excluded_tags,
        active_only=active_only,
        continuation_only=continuation_only,
        include_lineage_parents=include_lineage_parents,
        include_kinds=include_kinds,
        include_partial_patches=include_partial_patches,
        include_video=include_video,
        include_overlap=include_overlap,
        link_mode=link_mode,
        overwrite=overwrite,
        dry_run=dry_run,
        test_fraction=test_fraction,
        split_seed=split_seed,
        folder=resolved_folder,
        skipped_projects=skipped_projects,
        lock_factory=nodes.sequence_read_lock,
    )
