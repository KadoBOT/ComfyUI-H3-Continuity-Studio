"""Read-only dataset loading, extraction & deterministic sequence-level splitting for H3 training.

Supports:
- Studio curated ``h3c-dataset-v1`` bundles (single bundle directory or parent directory of bundles)
- Legacy raw ComfyUI ``output/h3_sequences/`` directories (containing ``<seq>/manifest.json``)
- Pre-extracted ``.pt`` dataset bundles

Never modifies source files or touches the local GPU. Guarantees zero sequence overlap between
``train`` and ``test`` splits whenever at least two unique sequences are present.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import os
import pickle
import re
from pathlib import Path, PureWindowsPath
from typing import Any, Iterable

logger = logging.getLogger(__name__)

H3C_DATASET_FORMAT = "h3c-dataset-v1"
H3C_METADATA_FILENAME = "dataset.json"
H3C_MANIFEST_FILENAME = "manifest.jsonl"
H3C_SAMPLES_DIRNAME = "samples"
_BASE10_INT_RE = re.compile(r"^[+-]?[0-9]+$")


def _parse_optional_int(value: Any, *, default: int | None = None) -> int | None:
    """Parse an exact int (excluding bool) or valid base-10 integer string, else return default."""
    if type(value) is int:
        return value
    if isinstance(value, str):
        stripped = value.strip()
        if _BASE10_INT_RE.fullmatch(stripped):
            return int(stripped, 10)
    return default


def tokens_for_frames(frames: int) -> int:
    q, r = divmod(int(frames), 17)
    if r == 0:
        return 5 * q
    if r == 1:
        return 5 * q + 1
    return 5 * q + 1 + (r - 1 + 3) // 4


def _clean_label(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def assign_sequence_splits(
    sequence_names: Iterable[str],
    *,
    held_out_sequences: Iterable[str] | None = None,
    test_fraction: float = 0.25,
    seed: int = 42,
) -> dict[str, str]:
    """Deterministically assign each unique sequence name to ``'train'`` or ``'test'``.

    Explicit ``held_out_sequences`` are always assigned to ``'test'``. If none of the
    present sequences match ``held_out_sequences`` and at least 2 unique sequences exist,
    a deterministic SHA-256 ordering by ``(seed, seq_name)`` assigns ``max(1, round(N * test_fraction))``
    sequences to ``'test'`` with zero sequence leakage between splits.
    """
    unique = sorted({str(name) for name in sequence_names if str(name)})
    if not unique:
        return {}

    explicit = {
        cleaned for name in (held_out_sequences or ()) if (cleaned := _clean_label(name)) is not None
    }
    matched_explicit = [s for s in unique if s in explicit]

    if matched_explicit:
        # Ensure at least one train sequence when >= 2 sequences exist
        if len(matched_explicit) == len(unique) and len(unique) >= 2:
            matched_explicit = matched_explicit[:-1]
        test_set = set(matched_explicit)
    elif len(unique) == 1:
        test_set = set()
    else:
        frac = min(0.5, max(0.0, float(test_fraction)))
        n_test = max(1, min(len(unique) - 1, int(round(len(unique) * frac))))
        ranked = sorted(
            unique,
            key=lambda s: hashlib.sha256(f"{int(seed)}:{s}".encode("utf-8")).hexdigest(),
        )
        test_set = set(ranked[:n_test])

    return {s: ("test" if s in test_set else "train") for s in unique}


def _resolve_bundle_manifest_path(bundle_dir: Path, meta: dict[str, Any]) -> Path | None:
    """Resolve ``meta['manifest_file']`` confined to ``bundle_dir``, or return ``None``."""
    raw_manifest = meta.get("manifest_file")
    if raw_manifest is None:
        rel_path = Path(H3C_MANIFEST_FILENAME)
    else:
        if not isinstance(raw_manifest, str) or not raw_manifest.strip():
            return None
        rel = raw_manifest.strip()
        rel_path = Path(rel)
        win_path = PureWindowsPath(rel)
        if (
            rel_path.is_absolute()
            or bool(rel_path.anchor)
            or bool(rel_path.drive)
            or win_path.is_absolute()
            or bool(win_path.anchor)
            or bool(win_path.drive)
        ):
            return None
    try:
        bundle_root = bundle_dir.resolve()
        candidate = (bundle_root / rel_path).resolve()
        candidate.relative_to(bundle_root)
        return candidate if candidate.is_file() else None
    except (OSError, RuntimeError, ValueError):
        return None


def _resolve_raw_sequence_latent_path(seq_dir: Path, stem: Any) -> Path | None:
    """Resolve raw sequence ``<stem>.safetensors`` confined to ``seq_dir``, or return ``None``."""
    if not isinstance(stem, str):
        return None
    cleaned = stem.strip()
    if not cleaned or "\x00" in cleaned or "/" in cleaned or "\\" in cleaned:
        return None
    rel_path = Path(cleaned)
    win_path = PureWindowsPath(cleaned)
    if (
        rel_path.is_absolute()
        or bool(rel_path.anchor)
        or bool(rel_path.drive)
        or len(rel_path.parts) != 1
        or rel_path.parts[0] in ("", ".", "..")
        or win_path.is_absolute()
        or bool(win_path.anchor)
        or bool(win_path.drive)
        or len(win_path.parts) != 1
        or win_path.parts[0] in ("", ".", "..")
    ):
        return None
    try:
        seq_root = seq_dir.resolve()
        candidate = (seq_root / f"{cleaned}.safetensors").resolve()
        candidate.relative_to(seq_root)
        return candidate if candidate.is_file() else None
    except (OSError, RuntimeError, ValueError):
        return None


def is_h3c_dataset_bundle(path: str | Path) -> bool:
    """Return ``True`` if ``path`` is a valid ``h3c-dataset-v1`` bundle directory."""
    p = Path(path)
    meta_path = p / H3C_METADATA_FILENAME
    if not (p.is_dir() and meta_path.is_file()):
        return False
    try:
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    if not (isinstance(meta, dict) and meta.get("format") == H3C_DATASET_FORMAT):
        return False
    return _resolve_bundle_manifest_path(p, meta) is not None


def discover_h3c_bundles(root: str | Path) -> list[Path]:
    """Discover one or more ``h3c-dataset-v1`` bundle directories at or under ``root``."""
    p = Path(root)
    if not p.is_dir():
        return []
    if is_h3c_dataset_bundle(p):
        return [p]
    return [child for child in sorted(p.iterdir(), key=lambda c: c.name) if is_h3c_dataset_bundle(child)]


def discover_sequences(
    sequences_root: str | Path,
    *,
    max_per_sequence: int = 16,
) -> list[tuple[str, int]]:
    """Discover raw sequence directories containing ``manifest.json`` under ``sequences_root``."""
    root = Path(sequences_root)
    if not root.is_dir():
        return []

    found: list[tuple[str, int]] = []
    for child in sorted(root.iterdir(), key=lambda p: p.name):
        if child.is_dir() and (child / "manifest.json").is_file():
            found.append((child.name, int(max_per_sequence)))
    return found


def detect_dataset_format(path: str | Path) -> str:
    """Auto-detect whether ``path`` is a ``.pt`` bundle, ``h3c-dataset-v1`` dir(s), or raw sequences."""
    p = Path(path)
    if not p.exists():
        raise FileNotFoundError(f"Dataset path not found: {p}")
    if p.is_file():
        return "pt"
    if discover_h3c_bundles(p):
        return H3C_DATASET_FORMAT
    if discover_sequences(p):
        return "raw-sequences"
    raise ValueError(
        f"Unrecognized dataset path {p}: expected a .pt file, an {H3C_DATASET_FORMAT} bundle "
        f"(dataset.json + manifest.jsonl), a parent directory of bundles, or raw sequence folders with manifest.json."
    )


def _compute_latent_crop_spec(
    shape: Any,
    *,
    crop_h: int,
    crop_w: int,
    max_tokens: int,
) -> tuple[int, int, int, int, int, int, int, int]:
    t_tok, lh, lw = int(shape[2]), int(shape[3]), int(shape[4])
    ch = min(lh, crop_h) - (min(lh, crop_h) % 2)
    cw = min(lw, crop_w) - (min(lw, crop_w) % 2)
    y0, x0 = (lh - ch) // 2, (lw - cw) // 2

    t_keep = min(t_tok, max_tokens)
    if t_keep > 7:
        t_keep = ((t_keep - 2) // 5) * 5 + 2
    return t_tok, lh, lw, y0, x0, ch, cw, t_keep


def _crop_video_latent(v: Any, *, crop_h: int, crop_w: int, max_tokens: int) -> tuple[Any, int, int, int, int, int, int, int]:
    t_tok, lh, lw, y0, x0, ch, cw, t_keep = _compute_latent_crop_spec(
        v.shape, crop_h=crop_h, crop_w=crop_w, max_tokens=max_tokens
    )
    v_crop = v[:, :, :t_keep, y0 : y0 + ch, x0 : x0 + cw].clone()
    return v_crop, t_tok, lh, lw, y0, x0, ch, cw


def _read_video_latent_crop(
    st_path: Path,
    *,
    crop_h: int,
    crop_w: int,
    max_tokens: int,
) -> tuple[Any, tuple[int, int, int, int, int], int, int, int, int, int, int, int] | None:
    import torch
    from safetensors import safe_open

    with safe_open(str(st_path), framework="pt", device="cpu") as f:
        if "video" not in f.keys():
            return None
        sl = f.get_slice("video")
        raw_shape = sl.get_shape()
        if len(raw_shape) != 5 or int(raw_shape[0]) <= 0 or int(raw_shape[1]) <= 0:
            return None
        t_tok, lh, lw, y0, x0, ch, cw, t_keep = _compute_latent_crop_spec(
            raw_shape, crop_h=crop_h, crop_w=crop_w, max_tokens=max_tokens
        )
        if t_keep <= 0 or ch <= 0 or cw <= 0:
            return None
        v_crop = sl[0:1, :, 0:t_keep, y0 : y0 + ch, x0 : x0 + cw].to(
            dtype=torch.float16,
            memory_format=torch.contiguous_format,
            copy=True,
        )
        full_shape = (1, int(raw_shape[1]), t_tok, lh, lw)
    return v_crop, full_shape, t_tok, lh, lw, y0, x0, ch, cw


def _read_video_latent_metadata(
    st_path: Path,
    *,
    crop_h: int,
    crop_w: int,
    max_tokens: int,
) -> tuple[tuple[int, int, int, int, int], int, int, int, int, int, int, int] | None:
    from safetensors import safe_open

    with safe_open(str(st_path), framework="pt", device="cpu") as f:
        if "video" not in f.keys():
            return None
        raw_shape = f.get_slice("video").get_shape()
        if len(raw_shape) != 5 or int(raw_shape[0]) <= 0 or int(raw_shape[1]) <= 0:
            return None
        t_tok, lh, lw, y0, x0, ch, cw, t_keep = _compute_latent_crop_spec(
            raw_shape, crop_h=crop_h, crop_w=crop_w, max_tokens=max_tokens
        )
        if t_keep <= 0 or ch <= 0 or cw <= 0:
            return None
        full_shape = (1, int(raw_shape[1]), t_tok, lh, lw)
    return full_shape, t_tok, lh, lw, y0, x0, ch, cw


def _read_video_latent_window(
    st_path: Path,
    *,
    t_slice: slice,
    crop_box: tuple[int, int, int, int],
) -> Any | None:
    import torch
    from safetensors import safe_open

    y0, x0, ch, cw = crop_box
    if ch <= 0 or cw <= 0 or y0 < 0 or x0 < 0:
        return None
    with safe_open(str(st_path), framework="pt", device="cpu") as f:
        if "video" not in f.keys():
            return None
        sl = f.get_slice("video")
        raw_shape = sl.get_shape()
        if len(raw_shape) != 5 or int(raw_shape[0]) <= 0 or int(raw_shape[1]) <= 0:
            return None
        t_len, lh, lw = int(raw_shape[2]), int(raw_shape[3]), int(raw_shape[4])
        if y0 + ch > lh or x0 + cw > lw:
            return None
        t_start, t_stop, t_step = t_slice.indices(t_len)
        if t_step != 1 or t_stop <= t_start:
            return None
        return sl[0:1, :, t_start:t_stop, y0 : y0 + ch, x0 : x0 + cw].to(
            dtype=torch.float16,
            memory_format=torch.contiguous_format,
            copy=True,
        )


def _parse_latent_is_full_clip(value: Any) -> bool | None:
    if value is None:
        return None
    return bool(value)


def is_partial_patch_clip(record: dict[str, Any]) -> bool:
    """Return True iff ``record`` explicitly marks ``latent_is_full_clip`` as false.

    Missing provenance (``None``) is treated as full-clip for backwards compatibility.
    """
    val = record.get("latent_is_full_clip")
    return val is not None and not bool(val)


def _collect_partial_clip_keys(clips: Iterable[dict[str, Any]]) -> set[tuple[str, str, str]]:
    """Collect ``(kind, seq, identifier)`` keys for clips tagged ``latent_is_full_clip=False``."""
    keys: set[tuple[str, str, str]] = set()
    for clip in clips:
        if not isinstance(clip, dict) or not is_partial_patch_clip(clip):
            continue
        seq = str(clip.get("seq") or "")
        sample_id = _clean_label(clip.get("sample_id")) if isinstance(clip.get("sample_id"), str) else None
        created = _clean_label(clip.get("created")) if isinstance(clip.get("created"), str) else None
        if sample_id:
            keys.add(("sample_id", seq, sample_id))
        if created:
            keys.add(("created", seq, created))
    return keys


def is_partial_patch_pair(
    pair: dict[str, Any],
    *,
    partial_clip_keys: set[tuple[str, str, str]] | None = None,
) -> bool:
    """Return True if a continuation pair is explicitly tagged partial or references a partial clip."""
    for key in ("latent_is_full_clip", "prev_latent_is_full_clip", "curr_latent_is_full_clip"):
        val = pair.get(key)
        if val is not None and not bool(val):
            return True
    if partial_clip_keys:
        seq = str(pair.get("seq") or "")
        for field_name, kind in (
            ("prev_sample_id", "sample_id"),
            ("curr_sample_id", "sample_id"),
            ("prev_created", "created"),
            ("curr_created", "created"),
        ):
            raw = pair.get(field_name)
            cleaned = _clean_label(raw) if isinstance(raw, str) else None
            if cleaned and (kind, seq, cleaned) in partial_clip_keys:
                return True
    return False


def _build_continuation_pair(
    *,
    seq_name: str,
    split_label: str,
    prev_sample: dict[str, Any],
    curr_sample: dict[str, Any],
    lineage_verified: bool,
) -> dict[str, Any] | None:
    if is_partial_patch_clip(prev_sample) or is_partial_patch_clip(curr_sample):
        return None
    prev_shape = prev_sample["full_shape"]
    curr_shape = curr_sample["full_shape"]
    ctx_frames = int(curr_sample["context_frames"])
    if ctx_frames <= 0 or prev_shape[3:] != curr_shape[3:]:
        return None
    ctx_tok = tokens_for_frames(ctx_frames)
    if prev_shape[2] < ctx_tok + 5 or curr_shape[2] < ctx_tok + 8:
        return None

    win_end = min(int(curr_shape[2]), ctx_tok + 10)
    if win_end > 7:
        win_end = ((win_end - 2) // 5) * 5 + 2
    if win_end <= ctx_tok + 3:
        win_end = min(int(curr_shape[2]), ctx_tok + 10)

    crop_box = curr_sample["crop_box"]
    prev_t = int(prev_shape[2])
    prev_tail = _read_video_latent_window(
        prev_sample["latent_path"],
        t_slice=slice(prev_t - (ctx_tok + 5), prev_t),
        crop_box=crop_box,
    )
    if prev_tail is None:
        return None

    v_crop = curr_sample.get("video_crop")
    if v_crop is not None and win_end <= int(v_crop.shape[2]):
        import torch

        curr_window = v_crop[:, :, :win_end].clone(memory_format=torch.contiguous_format)
    else:
        curr_window = _read_video_latent_window(
            curr_sample["latent_path"],
            t_slice=slice(0, win_end),
            crop_box=crop_box,
        )
        if curr_window is None:
            return None

    return {
        "seq": seq_name,
        "split": split_label,
        "prev_index": _parse_optional_int(prev_sample.get("index"), default=0),
        "curr_index": _parse_optional_int(curr_sample.get("index"), default=0),
        "prev_sample_id": prev_sample.get("sample_id"),
        "curr_sample_id": curr_sample.get("sample_id"),
        "prev_created": prev_sample.get("created"),
        "curr_created": curr_sample.get("created"),
        "carried_from": curr_sample.get("carried_from"),
        "lineage_verified": bool(lineage_verified),
        "rating": int(curr_sample.get("rating", 0)),
        "prev_rating": int(prev_sample.get("rating", 0)),
        "context_frames": ctx_frames,
        "ctx_tok": ctx_tok,
        "prev_tail": prev_tail,
        "curr_window": curr_window,
    }


def _resolve_bundle_latent_path(bundle_dir: Path, rec: dict[str, Any], samples_dir: str) -> Path | None:
    files_map = rec.get("files") if isinstance(rec.get("files"), dict) else {}
    rel = files_map.get("latent")
    if not isinstance(rel, str) or not rel.strip():
        sample_id = rec.get("sample_id")
        if not isinstance(sample_id, str) or not sample_id.strip():
            return None
        rel = f"{samples_dir}/{sample_id}.safetensors"
    candidate = (bundle_dir / rel).resolve()
    bundle_root = bundle_dir.resolve()
    try:
        candidate.relative_to(bundle_root)
    except ValueError:
        return None
    return candidate if candidate.is_file() else None


def _normalize_split_label(value: Any, *, seq_name: str) -> str | None:
    cleaned = _clean_label(value)
    if cleaned is None:
        return None
    lowered = cleaned.lower()
    if lowered not in ("train", "test"):
        raise ValueError(
            f"Invalid split {value!r} for sequence {seq_name!r}; expected 'train' or 'test'."
        )
    return lowered


def _record_sort_key(rec: dict[str, Any]) -> tuple[bool, int, str, str]:
    source = str(rec.get("source") or "active")
    idx_val = _parse_optional_int(rec.get("index"), default=0)
    created = rec.get("created") if isinstance(rec.get("created"), str) else ""
    sample_id = str(rec.get("sample_id") or rec.get("stem") or f"seg_{idx_val:04d}")
    return (source != "active", idx_val, created, sample_id)


def _resolve_bundle_splits(
    sorted_sequences: list[str],
    exported_splits: dict[str, str],
    *,
    explicit_held_out: set[str],
    cross_bundle_conflicts: list[tuple[str, str, str]],
    test_fraction: float,
    split_seed: int,
) -> tuple[dict[str, str], str]:
    if not sorted_sequences:
        return {}, "assigned"

    matched_explicit = [s for s in sorted_sequences if s in explicit_held_out]
    if matched_explicit:
        splits = assign_sequence_splits(
            sorted_sequences,
            held_out_sequences=explicit_held_out,
            test_fraction=test_fraction,
            seed=split_seed,
        )
        return splits, "held_out_sequences"

    if cross_bundle_conflicts:
        seq_name, prev_split, next_split = cross_bundle_conflicts[0]
        raise ValueError(
            f"Conflicting exported splits for sequence {seq_name!r}: "
            f"saw both {prev_split!r} and {next_split!r}."
        )

    if exported_splits:
        unassigned = [s for s in sorted_sequences if s not in exported_splits]
        if unassigned:
            if len(sorted_sequences) >= 2 and "test" not in exported_splits.values():
                frac = min(0.5, max(0.0, float(test_fraction)))
                target_test = max(1, min(len(sorted_sequences) - 1, int(round(len(sorted_sequences) * frac))))
                n_test = min(target_test, len(unassigned))
                ranked = sorted(
                    unassigned,
                    key=lambda s: hashlib.sha256(f"{int(split_seed)}:{s}".encode("utf-8")).hexdigest(),
                )
                test_set = set(ranked[:n_test])
                fallback_splits = {s: ("test" if s in test_set else "train") for s in unassigned}
            else:
                fallback_splits = assign_sequence_splits(
                    unassigned,
                    held_out_sequences=None,
                    test_fraction=test_fraction,
                    seed=split_seed,
                )
            splits = {
                s: (exported_splits[s] if s in exported_splits else fallback_splits[s])
                for s in sorted_sequences
            }
            return splits, "exported+assigned"
        resolved = {s: exported_splits[s] for s in sorted_sequences}
        unique_classes = set(resolved.values())
        if len(sorted_sequences) >= 2 and unique_classes == {"train"}:
            logger.warning(
                "Exported splits are all 'train' across %d populated sequences %s; "
                "rebalancing deterministically with assign_sequence_splits (seed=%d, test_fraction=%.3f).",
                len(sorted_sequences),
                sorted_sequences,
                int(split_seed),
                float(test_fraction),
            )
            splits = assign_sequence_splits(
                sorted_sequences,
                held_out_sequences=None,
                test_fraction=test_fraction,
                seed=split_seed,
            )
            return splits, "exported_rebalanced"
        if unique_classes == {"test"}:
            logger.warning(
                "Exported splits are all 'test' across %d populated sequences %s with no 'train' split; "
                "preserving explicit 'test' assignments to protect held-out evaluation sequences.",
                len(sorted_sequences),
                sorted_sequences,
            )
        return resolved, "exported"

    splits = assign_sequence_splits(
        sorted_sequences,
        held_out_sequences=None,
        test_fraction=test_fraction,
        seed=split_seed,
    )
    return splits, "assigned"


def _load_h3c_bundles(
    bundle_dirs: list[Path],
    *,
    crop_h: int,
    crop_w: int,
    max_tokens: int,
    held_out_sequences: Iterable[str] | None,
    test_fraction: float,
    split_seed: int,
    max_per_sequence: int | None,
    allow_partial_patches: bool = False,
) -> dict[str, Any]:
    records_by_seq: dict[str, list[tuple[Path, Path, dict[str, Any], dict[str, Any]]]] = {}
    exported_splits: dict[str, str] = {}
    cross_bundle_conflicts: list[tuple[str, str, str]] = []
    all_sequence_names: set[str] = set()
    bundle_count = 0

    for bdir in bundle_dirs:
        meta = json.loads((bdir / H3C_METADATA_FILENAME).read_text(encoding="utf-8"))
        bundle_count += 1
        proj = meta.get("project") if isinstance(meta.get("project"), dict) else {}
        bundle_default_seq = (
            _clean_label(proj.get("sequence"))
            or _clean_label(proj.get("title"))
            or bdir.name
        )
        samples_dir = str(meta.get("samples_dir") or H3C_SAMPLES_DIRNAME)
        manifest_path = _resolve_bundle_manifest_path(bdir, meta)
        if manifest_path is None:
            reported_manifest = meta.get("manifest_file")
            if reported_manifest is None:
                reported_manifest = H3C_MANIFEST_FILENAME
            raise ValueError(
                f"Invalid or out-of-bundle manifest_file {reported_manifest!r} "
                f"in dataset bundle {bdir.name!r}."
            )

        meta_splits_obj = meta.get("splits") if isinstance(meta.get("splits"), dict) else {}
        meta_seq_splits = (
            meta_splits_obj.get("sequence_splits")
            if isinstance(meta_splits_obj.get("sequence_splits"), dict)
            else {}
        )

        bundle_seq_names: set[str] = set()
        bundle_exported_splits: dict[str, str] = {}

        for raw_line in manifest_path.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line:
                continue
            rec = json.loads(line)
            if not isinstance(rec, dict):
                continue

            st_path = _resolve_bundle_latent_path(bdir, rec, samples_dir)
            if st_path is None:
                continue

            seq_name = _clean_label(rec.get("sequence")) or bundle_default_seq
            bundle_seq_names.add(seq_name)
            all_sequence_names.add(seq_name)

            rec_split = _normalize_split_label(rec.get("split"), seq_name=seq_name)
            meta_split = _normalize_split_label(meta_seq_splits.get(seq_name), seq_name=seq_name)
            if rec_split is not None and meta_split is not None and rec_split != meta_split:
                raise ValueError(
                    f"Conflicting exported splits for sequence {seq_name!r} in bundle {bdir.name!r}: "
                    f"manifest record has {rec_split!r} but dataset.json has {meta_split!r}."
                )
            exported_split = rec_split if rec_split is not None else meta_split
            if exported_split is not None:
                prev_bundle_split = bundle_exported_splits.get(seq_name)
                if prev_bundle_split is not None and prev_bundle_split != exported_split:
                    raise ValueError(
                        f"Conflicting exported splits for sequence {seq_name!r} in bundle {bdir.name!r}: "
                        f"saw both {prev_bundle_split!r} and {exported_split!r}."
                    )
                bundle_exported_splits[seq_name] = exported_split

            records_by_seq.setdefault(seq_name, []).append((bdir, st_path, proj, rec))

        is_degenerate_single_seq_train = (
            len(bundle_dirs) > 1
            and len(bundle_seq_names) == 1
            and bool(bundle_exported_splits)
            and set(bundle_exported_splits.values()) == {"train"}
        )
        if not is_degenerate_single_seq_train:
            for seq_name, b_split in bundle_exported_splits.items():
                prev_split = exported_splits.get(seq_name)
                if prev_split is not None and prev_split != b_split:
                    cross_bundle_conflicts.append((seq_name, prev_split, b_split))
                else:
                    exported_splits[seq_name] = b_split

    sorted_sequences = sorted(all_sequence_names)
    explicit_held_out = {
        cleaned for name in (held_out_sequences or ()) if (cleaned := _clean_label(name)) is not None
    }
    splits, split_source = _resolve_bundle_splits(
        sorted_sequences,
        exported_splits,
        explicit_held_out=explicit_held_out,
        cross_bundle_conflicts=cross_bundle_conflicts,
        test_fraction=test_fraction,
        split_seed=split_seed,
    )

    per_seq_limit = max(0, int(max_per_sequence)) if max_per_sequence is not None else None
    clips: list[dict[str, Any]] = []
    continuation_pairs: list[dict[str, Any]] = []
    loaded_by_seq: dict[str, list[dict[str, Any]]] = {}
    num_lineage_parents = 0
    num_orphaned_continuations = 0
    num_skipped_partial_patches = 0

    for seq_name in sorted_sequences:
        seq_entries = sorted(records_by_seq.get(seq_name, ()), key=lambda item: _record_sort_key(item[3]))
        primary_entries = [
            item for item in seq_entries if (item[3].get("sample_role") or "primary") != "lineage_parent"
        ]
        parent_entries = [item for item in seq_entries if item[3].get("sample_role") == "lineage_parent"]
        seq_samples = loaded_by_seq.setdefault(seq_name, [])
        primary_loaded = 0
        needed_parents: set[str] = set()
        loaded_created: set[str] = set()

        capped_primary_entries: list[tuple[Path, Path, dict[str, Any], dict[str, Any]]] = []
        for primary_idx, (bdir, st_path, proj, rec) in enumerate(primary_entries):
            if per_seq_limit is not None and primary_loaded >= per_seq_limit:
                capped_primary_entries = primary_entries[primary_idx:]
                break

            created = _clean_label(rec.get("created")) if isinstance(rec.get("created"), str) else None
            if created and created in loaded_created:
                continue

            latent_is_full_clip = _parse_latent_is_full_clip(rec.get("latent_is_full_clip"))
            if not allow_partial_patches and latent_is_full_clip is False:
                num_skipped_partial_patches += 1
                continue

            loaded = _read_video_latent_crop(
                st_path, crop_h=crop_h, crop_w=crop_w, max_tokens=max_tokens
            )
            if loaded is None:
                continue
            v_crop, full_shape, t_tok, lh, lw, y0, x0, ch, cw = loaded
            split_label = splits.get(seq_name, "train")
            ctx_frames = int(rec.get("context_frames") or 0)
            idx_val = _parse_optional_int(rec.get("index"), default=0)
            sample_id = str(rec.get("sample_id") or rec.get("stem") or f"seg_{idx_val:04d}")
            carried_from = (
                _clean_label(rec.get("carried_from")) if isinstance(rec.get("carried_from"), str) else None
            )
            rating = int(rec.get("rating") or 0)
            tag = str(rec.get("tag") or "")
            source = str(rec.get("source") or "active")
            sample_role = str(rec.get("sample_role") or "primary")
            prompt = str(rec.get("prompt") or "")
            prompt_spec = rec.get("prompt_spec") if isinstance(rec.get("prompt_spec"), dict) else None
            kind = str(rec["kind"]) if rec.get("kind") is not None else None
            played = int(rec["played"]) if rec.get("played") is not None else None
            if "project_id" in rec:
                project_id = rec.get("project_id")
            else:
                project_id = proj.get("id") if isinstance(proj, dict) else None

            clip_rec: dict[str, Any] = {
                "seq": seq_name,
                "bundle": bdir.name,
                "split": split_label,
                "sample_id": sample_id,
                "index": idx_val,
                "stem": str(rec.get("stem") or sample_id),
                "frames": int(rec.get("frames") or 0),
                "context_frames": ctx_frames,
                "full_shape": full_shape,
                "video": v_crop,
                "rating": rating,
                "tag": tag,
                "source": source,
                "kind": kind,
                "latent_is_full_clip": latent_is_full_clip,
                "played": played,
                "project_id": project_id,
                "prompt": prompt,
                "prompt_spec": prompt_spec,
                "created": created,
                "carried_from": carried_from,
            }
            for key, val in rec.items():
                if isinstance(key, str) and key.startswith("trim_"):
                    clip_rec[key] = val

            clips.append(clip_rec)
            seq_samples.append(
                {
                    "sample_id": sample_id,
                    "sample_role": sample_role,
                    "index": idx_val,
                    "context_frames": ctx_frames,
                    "created": created,
                    "carried_from": carried_from,
                    "rating": rating,
                    "latent_is_full_clip": latent_is_full_clip,
                    "crop_box": (y0, x0, ch, cw),
                    "latent_path": st_path,
                    "full_shape": full_shape,
                    "video_crop": v_crop,
                }
            )
            primary_loaded += 1
            if created:
                loaded_created.add(created)
            if latent_is_full_clip is not False and ctx_frames > 0 and carried_from and carried_from != created:
                needed_parents.add(carried_from)

        if needed_parents:
            for bdir, st_path, _proj, rec in (*parent_entries, *capped_primary_entries):
                created = _clean_label(rec.get("created")) if isinstance(rec.get("created"), str) else None
                if not created or created not in needed_parents or created in loaded_created:
                    continue

                latent_is_full_clip = _parse_latent_is_full_clip(rec.get("latent_is_full_clip"))
                if latent_is_full_clip is False:
                    num_skipped_partial_patches += 1
                    continue

                parent_meta = _read_video_latent_metadata(
                    st_path, crop_h=crop_h, crop_w=crop_w, max_tokens=max_tokens
                )
                if parent_meta is None:
                    continue
                full_shape, _t_tok, _lh, _lw, y0, x0, ch, cw = parent_meta
                ctx_frames = int(rec.get("context_frames") or 0)
                idx_val = _parse_optional_int(rec.get("index"), default=0)
                sample_id = str(rec.get("sample_id") or rec.get("stem") or f"seg_{idx_val:04d}")
                carried_from = (
                    _clean_label(rec.get("carried_from")) if isinstance(rec.get("carried_from"), str) else None
                )
                rating = int(rec.get("rating") or 0)

                loaded_created.add(created)
                num_lineage_parents += 1
                seq_samples.append(
                    {
                        "sample_id": sample_id,
                        "sample_role": "lineage_parent",
                        "index": idx_val,
                        "context_frames": ctx_frames,
                        "created": created,
                        "carried_from": carried_from,
                        "rating": rating,
                        "latent_is_full_clip": latent_is_full_clip,
                        "crop_box": (y0, x0, ch, cw),
                        "latent_path": st_path,
                        "full_shape": full_shape,
                    }
                )

    loaded_sequences = sorted(
        seq
        for seq, samples in loaded_by_seq.items()
        if any(s.get("sample_role") != "lineage_parent" for s in samples)
    )
    if loaded_sequences != sorted_sequences:
        loaded_seq_set = set(loaded_sequences)
        pruned_exported = {s: v for s, v in exported_splits.items() if s in loaded_seq_set}
        pruned_conflicts = [c for c in cross_bundle_conflicts if c[0] in loaded_seq_set]
        splits, split_source = _resolve_bundle_splits(
            loaded_sequences,
            pruned_exported,
            explicit_held_out=explicit_held_out,
            cross_bundle_conflicts=pruned_conflicts,
            test_fraction=test_fraction,
            split_seed=split_seed,
        )
        for clip_rec in clips:
            clip_rec["split"] = splits.get(clip_rec["seq"], "train")

    # Pass 2: Build lineage-verified continuation_pairs per resolved sequence
    for seq_name, seq_samples in loaded_by_seq.items():
        split_label = splits.get(seq_name, "train")
        by_created: dict[str, dict[str, Any]] = {}
        for s in seq_samples:
            s_created = _clean_label(s.get("created")) if isinstance(s.get("created"), str) else None
            if s_created and s_created not in by_created:
                by_created[s_created] = s
        for curr in seq_samples:
            if curr.get("sample_role") == "lineage_parent":
                continue
            carried_from = _clean_label(curr.get("carried_from")) if isinstance(curr.get("carried_from"), str) else None
            if curr["context_frames"] <= 0 or not carried_from:
                continue
            parent = by_created.get(carried_from)
            curr_created = _clean_label(curr.get("created")) if isinstance(curr.get("created"), str) else None
            parent_created = (
                _clean_label(parent.get("created"))
                if parent is not None and isinstance(parent.get("created"), str)
                else None
            )
            if parent is None or parent is curr or (curr_created is not None and parent_created == curr_created):
                num_orphaned_continuations += 1
                logger.warning(
                    "Continuation sample %s in sequence %s could not resolve carried_from parent %r; skipping pair.",
                    curr.get("sample_id"),
                    seq_name,
                    carried_from,
                )
                continue
            if is_partial_patch_clip(parent) or is_partial_patch_clip(curr):
                num_orphaned_continuations += 1
                logger.warning(
                    "Continuation pair %s -> %s in sequence %s involves a partial patch latent "
                    "(latent_is_full_clip=False); skipping pair.",
                    parent.get("sample_id"),
                    curr.get("sample_id"),
                    seq_name,
                )
                continue
            pair = _build_continuation_pair(
                seq_name=seq_name,
                split_label=split_label,
                prev_sample=parent,
                curr_sample=curr,
                lineage_verified=True,
            )
            if pair is not None:
                continuation_pairs.append(pair)

    if num_skipped_partial_patches > 0:
        logger.warning(
            "Skipped %d partial patch record(s) (latent_is_full_clip=False) across %d h3c-dataset-v1 bundle(s). "
            "Pass allow_partial_patches=True to admit partial patches into clips "
            "(continuation_pairs always require full-clip latents).",
            num_skipped_partial_patches,
            bundle_count,
        )

    train_seqs = sorted({c["seq"] for c in clips if c["split"] == "train"})
    test_seqs = sorted({c["seq"] for c in clips if c["split"] == "test"})
    overlap = sorted(set(train_seqs) & set(test_seqs))
    if overlap:
        raise ValueError(
            f"Resolved dataset splits have sequence overlap between train and test: {overlap}."
        )
    return {
        "clips": clips,
        "continuation_pairs": continuation_pairs,
        "meta": {
            "dataset_format": H3C_DATASET_FORMAT,
            "bundle_count": bundle_count,
            "num_clips": len(clips),
            "num_train_clips": sum(1 for c in clips if c["split"] == "train"),
            "num_test_clips": sum(1 for c in clips if c["split"] == "test"),
            "num_lineage_parents": num_lineage_parents,
            "num_orphaned_continuations": num_orphaned_continuations,
            "num_skipped_partial_patches": num_skipped_partial_patches,
            "num_continuation_pairs": len(continuation_pairs),
            "num_verified_continuation_pairs": sum(1 for p in continuation_pairs if p.get("lineage_verified")),
            "train_sequences": train_seqs,
            "held_out_test_sequences": test_seqs,
            "split_assignments": dict(splits),
            "split_seed": int(split_seed),
            "split_source": split_source,
        },
    }


def _load_raw_sequences(
    root: Path,
    *,
    crop_h: int,
    crop_w: int,
    max_tokens: int,
    held_out_sequences: Iterable[str] | None,
    test_fraction: float,
    split_seed: int,
    max_per_sequence: int,
    allow_partial_patches: bool = False,
) -> dict[str, Any]:
    seq_entries = discover_sequences(root, max_per_sequence=max_per_sequence)
    explicit_held_out = {
        cleaned for name in (held_out_sequences or ()) if (cleaned := _clean_label(name)) is not None
    }

    clips: list[dict[str, Any]] = []
    continuation_pairs: list[dict[str, Any]] = []
    num_skipped_partial_patches = 0
    populated_seq_names: list[str] = []
    skipped_empty_sequences: list[str] = []

    for seq_name, limit in seq_entries:
        seq_dir = root / seq_name
        mpath = seq_dir / "manifest.json"
        manifest = json.loads(mpath.read_text(encoding="utf-8"))
        raw_segs = manifest.get("segments", []) if isinstance(manifest, dict) else []
        if not isinstance(raw_segs, list):
            raw_segs = []
        segs = sorted(
            (s for s in raw_segs if isinstance(s, dict)),
            key=lambda s: _parse_optional_int(s.get("index"), default=0),
        )[:limit]

        has_lineage_fields = any("carried_from" in s for s in segs if isinstance(s, dict))
        seq_samples: list[dict[str, Any]] = []
        loaded_by_idx: dict[int, dict[str, Any]] = {}
        loaded_by_created: dict[str, dict[str, Any]] = {}

        for s in segs:
            if not isinstance(s, dict):
                continue
            latent_is_full_clip = _parse_latent_is_full_clip(s.get("latent_is_full_clip"))
            if not allow_partial_patches and latent_is_full_clip is False:
                num_skipped_partial_patches += 1
                continue
            raw_stem = s.get("stem")
            st_path = _resolve_raw_sequence_latent_path(seq_dir, raw_stem)
            if st_path is None:
                logger.warning(
                    "Skipping raw sequence segment with invalid or missing stem %r in sequence %r.",
                    raw_stem,
                    seq_name,
                )
                continue
            stem = raw_stem.strip()
            loaded = _read_video_latent_crop(
                st_path, crop_h=crop_h, crop_w=crop_w, max_tokens=max_tokens
            )
            if loaded is None:
                continue
            v_crop, full_shape, t_tok, lh, lw, y0, x0, ch, cw = loaded
            ctx_frames = int(s.get("context_frames") or 0)
            raw_index = s.get("index")
            parsed_index = _parse_optional_int(raw_index)
            if parsed_index is None:
                logger.warning(
                    "Raw sequence segment %r in sequence %r has missing or malformed index %r; "
                    "defaulting clip index to 0 and disabling index-based fallback pairing.",
                    stem,
                    seq_name,
                    raw_index,
                )
            idx_val = parsed_index if parsed_index is not None else 0
            created = s.get("created") if isinstance(s.get("created"), str) and s.get("created") else None
            carried_from = (
                s.get("carried_from") if isinstance(s.get("carried_from"), str) and s.get("carried_from") else None
            )

            clips.append(
                {
                    "seq": seq_name,
                    "split": "train",
                    "sample_id": str(stem),
                    "index": idx_val,
                    "stem": stem,
                    "frames": int(s.get("frames") or 0),
                    "context_frames": ctx_frames,
                    "full_shape": full_shape,
                    "video": v_crop,
                    "rating": int(s.get("rating") or 0),
                    "tag": str(s.get("tag") or ""),
                    "source": "active",
                    "latent_is_full_clip": latent_is_full_clip,
                    "prompt": str(s.get("prompt") or ""),
                    "prompt_spec": s.get("prompt_spec") if isinstance(s.get("prompt_spec"), dict) else None,
                    "created": created,
                    "carried_from": carried_from,
                }
            )
            sample_entry = {
                "sample_id": str(stem),
                "index": idx_val,
                "parsed_index": parsed_index,
                "context_frames": ctx_frames,
                "created": created,
                "carried_from": carried_from,
                "has_carried_from_key": "carried_from" in s,
                "rating": int(s.get("rating") or 0),
                "latent_is_full_clip": latent_is_full_clip,
                "crop_box": (y0, x0, ch, cw),
                "latent_path": st_path,
                "full_shape": full_shape,
                "video_crop": v_crop,
            }
            seq_samples.append(sample_entry)
            if parsed_index is not None:
                loaded_by_idx[parsed_index] = sample_entry
            if created:
                loaded_by_created[created] = sample_entry

        if not seq_samples:
            skipped_empty_sequences.append(seq_name)
            continue
        populated_seq_names.append(seq_name)

        for curr in seq_samples:
            if curr["context_frames"] <= 0:
                continue
            if has_lineage_fields or curr["has_carried_from_key"]:
                cf = curr.get("carried_from")
                parent = loaded_by_created.get(cf) if cf else None
                if parent is None or parent is curr:
                    continue
                if is_partial_patch_clip(parent) or is_partial_patch_clip(curr):
                    continue
                pair = _build_continuation_pair(
                    seq_name=seq_name,
                    split_label="train",
                    prev_sample=parent,
                    curr_sample=curr,
                    lineage_verified=True,
                )
            else:
                curr_parsed_index = curr.get("parsed_index")
                if curr_parsed_index is None:
                    continue
                parent = loaded_by_idx.get(curr_parsed_index - 1)
                if parent is None:
                    continue
                if is_partial_patch_clip(parent) or is_partial_patch_clip(curr):
                    continue
                pair = _build_continuation_pair(
                    seq_name=seq_name,
                    split_label="train",
                    prev_sample=parent,
                    curr_sample=curr,
                    lineage_verified=False,
                )
            if pair is not None:
                continuation_pairs.append(pair)

    if num_skipped_partial_patches > 0:
        logger.warning(
            "Skipped %d partial patch record(s) (latent_is_full_clip=False) across %d raw sequence(s).",
            num_skipped_partial_patches,
            len(seq_entries),
        )

    skipped_empty_sequences = sorted(skipped_empty_sequences)
    if skipped_empty_sequences:
        logger.warning(
            "Skipped %d empty raw sequence folder(s) with no loadable clips: %s.",
            len(skipped_empty_sequences),
            skipped_empty_sequences,
        )

    split_source = (
        "held_out_sequences"
        if any(name in explicit_held_out for name in populated_seq_names)
        else "assigned"
    )
    splits = assign_sequence_splits(
        populated_seq_names,
        held_out_sequences=explicit_held_out,
        test_fraction=test_fraction,
        seed=split_seed,
    )
    for clip in clips:
        clip["split"] = splits.get(clip["seq"], "train")
    for pair in continuation_pairs:
        pair["split"] = splits.get(pair["seq"], "train")
    train_seqs = sorted({c["seq"] for c in clips if c["split"] == "train"})
    test_seqs = sorted({c["seq"] for c in clips if c["split"] == "test"})
    overlap = sorted(set(train_seqs) & set(test_seqs))
    if overlap:
        raise ValueError(
            f"Resolved dataset splits have sequence overlap between train and test: {overlap}."
        )
    return {
        "clips": clips,
        "continuation_pairs": continuation_pairs,
        "meta": {
            "dataset_format": "raw-sequences",
            "bundle_count": len(seq_entries),
            "num_clips": len(clips),
            "num_train_clips": sum(1 for c in clips if c["split"] == "train"),
            "num_test_clips": sum(1 for c in clips if c["split"] == "test"),
            "num_skipped_partial_patches": num_skipped_partial_patches,
            "num_continuation_pairs": len(continuation_pairs),
            "num_verified_continuation_pairs": sum(1 for p in continuation_pairs if p.get("lineage_verified")),
            "train_sequences": train_seqs,
            "held_out_test_sequences": test_seqs,
            "skipped_empty_sequences": skipped_empty_sequences,
            "split_assignments": dict(splits),
            "split_seed": int(split_seed),
            "split_source": split_source,
        },
    }


def build_dataset_bundle(
    dataset_path: str | Path,
    *,
    crop_h: int = 16,
    crop_w: int = 24,
    max_tokens: int = 22,
    held_out_sequences: Iterable[str] | None = None,
    test_fraction: float = 0.25,
    split_seed: int = 42,
    max_per_sequence: int | None = None,
    allow_partial_patches: bool = False,
) -> dict[str, Any]:
    """Load or build an in-memory training bundle from a ``.pt`` file, ``h3c-dataset-v1`` bundle(s), or raw sequences."""
    fmt = detect_dataset_format(dataset_path)
    p = Path(dataset_path)

    if fmt == "pt":
        import torch

        try:
            bundle = torch.load(str(p), map_location="cpu", weights_only=True)
        except pickle.UnpicklingError as exc:
            raise pickle.UnpicklingError(
                f"Failed to safely load dataset bundle '{p}' with weights_only=True. "
                "Re-extract the dataset with tools/training/dataset.py so it contains only plain Python primitives, "
                "containers, and torch.Tensor objects."
            ) from exc
        if not isinstance(bundle, dict) or not isinstance(bundle.get("clips"), list):
            raise ValueError(
                f"Malformed dataset bundle '{p}': expected a dict containing a 'clips' list."
            )
        meta = dict(bundle.get("meta") or {})
        raw_clips = bundle.get("clips", [])
        raw_cont_pairs = bundle.get("continuation_pairs", [])
        partial_clip_keys = _collect_partial_clip_keys(raw_clips)

        if allow_partial_patches:
            clips = list(raw_clips)
            skipped_clips = 0
        else:
            clips = [c for c in raw_clips if not is_partial_patch_clip(c)]
            skipped_clips = len(raw_clips) - len(clips)

        cont_pairs = [
            cp for cp in raw_cont_pairs if not is_partial_patch_pair(cp, partial_clip_keys=partial_clip_keys)
        ]
        skipped_pairs = len(raw_cont_pairs) - len(cont_pairs)

        bundle["clips"] = clips
        bundle["continuation_pairs"] = cont_pairs
        meta.setdefault("dataset_format", "pt")
        meta.setdefault("bundle_count", 1)
        if skipped_clips > 0 or skipped_pairs > 0:
            logger.warning(
                "Filtered %d partial patch clip(s) and %d partial continuation pair(s) while loading .pt bundle '%s'.",
                skipped_clips,
                skipped_pairs,
                p,
            )
            meta["num_clips"] = len(clips)
            meta["num_train_clips"] = sum(1 for c in clips if c.get("split", "train") == "train")
            meta["num_test_clips"] = sum(1 for c in clips if c.get("split") == "test")
            meta["num_continuation_pairs"] = len(cont_pairs)
            meta["num_verified_continuation_pairs"] = sum(
                1 for cp in cont_pairs if cp.get("lineage_verified", True)
            )
            meta["num_skipped_partial_patches"] = int(meta.get("num_skipped_partial_patches") or 0) + skipped_clips
            if skipped_clips > 0:
                meta["train_sequences"] = sorted({str(c["seq"]) for c in clips if c.get("seq") and c.get("split", "train") == "train"})
                meta["held_out_test_sequences"] = sorted({str(c["seq"]) for c in clips if c.get("seq") and c.get("split") == "test"})
                remaining_seqs = {str(c["seq"]) for c in clips if c.get("seq")}
                if isinstance(meta.get("split_assignments"), dict):
                    meta["split_assignments"] = {
                        k: v for k, v in meta["split_assignments"].items() if k in remaining_seqs
                    }
        else:
            meta.setdefault("num_clips", len(clips))
            meta.setdefault("num_train_clips", sum(1 for c in clips if c.get("split", "train") == "train"))
            meta.setdefault("num_test_clips", sum(1 for c in clips if c.get("split") == "test"))
            meta.setdefault("num_continuation_pairs", len(cont_pairs))
            meta.setdefault(
                "num_verified_continuation_pairs",
                sum(1 for cp in cont_pairs if cp.get("lineage_verified", True)),
            )
            meta.setdefault("num_skipped_partial_patches", 0)
        if "split_assignments" not in meta:
            assignments: dict[str, str] = {}
            for c in clips:
                seq = c.get("seq")
                if seq:
                    assignments[str(seq)] = str(c.get("split", "train"))
            meta["split_assignments"] = assignments
        meta.setdefault("split_source", "bundle")
        bundle["meta"] = meta
        return bundle

    if fmt == H3C_DATASET_FORMAT:
        return _load_h3c_bundles(
            discover_h3c_bundles(p),
            crop_h=crop_h,
            crop_w=crop_w,
            max_tokens=max_tokens,
            held_out_sequences=held_out_sequences,
            test_fraction=test_fraction,
            split_seed=split_seed,
            max_per_sequence=max_per_sequence,
            allow_partial_patches=allow_partial_patches,
        )

    return _load_raw_sequences(
        p,
        crop_h=crop_h,
        crop_w=crop_w,
        max_tokens=max_tokens,
        held_out_sequences=held_out_sequences,
        test_fraction=test_fraction,
        split_seed=split_seed,
        max_per_sequence=16 if max_per_sequence is None else int(max_per_sequence),
        allow_partial_patches=allow_partial_patches,
    )


def extract_bundle(
    sequences_root: str | Path,
    output_path: str | Path,
    *,
    crop_h: int = 16,
    crop_w: int = 24,
    max_tokens: int = 22,
    held_out_sequences: Iterable[str] | None = None,
    test_fraction: float = 0.25,
    split_seed: int = 42,
    max_per_sequence: int | None = None,
    allow_partial_patches: bool = False,
) -> dict[str, Any]:
    """Extract a compact CPU-only ``.pt`` dataset bundle with deterministic train/test splits."""
    import torch

    bundle = build_dataset_bundle(
        sequences_root,
        crop_h=crop_h,
        crop_w=crop_w,
        max_tokens=max_tokens,
        held_out_sequences=held_out_sequences,
        test_fraction=test_fraction,
        split_seed=split_seed,
        max_per_sequence=max_per_sequence,
        allow_partial_patches=allow_partial_patches,
    )
    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    # Keep bundle contents limited to built-in primitives, containers, and torch.Tensor
    # so tools/training/train.py can safely load bundles with weights_only=True.
    torch.save(bundle, str(out))
    return bundle["meta"]


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Extract compact H3 latent dataset bundle from h3c-dataset-v1 exports or raw output/h3_sequences."
    )
    parser.add_argument(
        "--sequences-root",
        "--dataset",
        dest="sequences_root",
        required=True,
        help="Read-only path to an h3c-dataset-v1 bundle, parent dir of bundles, or raw output/h3_sequences",
    )
    parser.add_argument("--output", required=True, help="Destination .pt bundle path")
    parser.add_argument("--config", help="Optional YAML recipe in configs/training/ for crop/split defaults")
    parser.add_argument("--crop-h", type=int, default=None)
    parser.add_argument("--crop-w", type=int, default=None)
    parser.add_argument("--max-tokens", type=int, default=None)
    parser.add_argument("--test-fraction", type=float, default=None)
    parser.add_argument("--split-seed", type=int, default=None)
    parser.add_argument("--max-per-sequence", type=int, default=None)
    parser.add_argument(
        "--allow-partial-patches",
        action="store_true",
        default=None,
        help="Admit partial patch latents (latent_is_full_clip=False) into clips (continuation_pairs always require full clips)",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    os.environ["CUDA_VISIBLE_DEVICES"] = ""

    ds_cfg: dict = {}
    if args.config:
        from tools.training.config import load_recipe

        ds_cfg = load_recipe(args.config).dataset

    meta = extract_bundle(
        args.sequences_root,
        args.output,
        crop_h=args.crop_h if args.crop_h is not None else int(ds_cfg.get("crop_h", 16)),
        crop_w=args.crop_w if args.crop_w is not None else int(ds_cfg.get("crop_w", 24)),
        max_tokens=args.max_tokens if args.max_tokens is not None else int(ds_cfg.get("max_tokens", 22)),
        held_out_sequences=ds_cfg.get("held_out_sequences"),
        test_fraction=args.test_fraction if args.test_fraction is not None else float(ds_cfg.get("test_fraction", 0.25)),
        split_seed=args.split_seed if args.split_seed is not None else int(ds_cfg.get("split_seed", 42)),
        max_per_sequence=args.max_per_sequence,
        allow_partial_patches=(
            args.allow_partial_patches
            if args.allow_partial_patches is not None
            else bool(ds_cfg.get("allow_partial_patches", False))
        ),
    )
    sz_mb = os.path.getsize(args.output) / 1e6
    print(json.dumps({"output": args.output, "size_mb": round(sz_mb, 2), **meta}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
