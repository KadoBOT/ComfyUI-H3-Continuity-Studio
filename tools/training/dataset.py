"""Read-only dataset extraction & deterministic sequence-level splitting for H3 training.

Extracts multi-clip 24-channel H3 video latents and continuation seam pairs from a ComfyUI
``output/h3_sequences/`` directory without modifying any source file or touching the local GPU.
Guarantees zero sequence overlap between ``train`` and ``test`` splits.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
from typing import Iterable

DEFAULT_SEQUENCES: tuple[tuple[str, int], ...] = (
    ("generation_2701108ee2f34004be88fe6fbf18f6e9", 14),
    ("generation_64933481474b4b2abef0f94d0afaff08", 10),
    ("ps-pf11-bf16base", 6),
    ("ps-s1-base", 6),
    ("ps-s1-noguide", 6),
    ("orixas_ep01_the_11_pm_street", 5),
    ("paper_moon_tutorial", 8),
    ("one_more_bowl", 6),
    ("lantern_pier_19b12075", 3),
    ("viral_01_kira_busy", 6),
)

DEFAULT_HELD_OUT_SEQUENCES: frozenset[str] = frozenset(
    {
        "generation_64933481474b4b2abef0f94d0afaff08",
        "orixas_ep01_the_11_pm_street",
        "lantern_pier_19b12075",
    }
)


def tokens_for_frames(frames: int) -> int:
    q, r = divmod(int(frames), 17)
    if r == 0:
        return 5 * q
    if r == 1:
        return 5 * q + 1
    return 5 * q + 1 + (r - 1 + 3) // 4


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

    explicit = {str(name) for name in (held_out_sequences or ())}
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


def discover_sequences(
    sequences_root: str | Path,
    *,
    max_per_sequence: int = 16,
    only_defaults: bool = False,
) -> list[tuple[str, int]]:
    """Discover sequence directories containing ``manifest.json`` under ``sequences_root``."""
    root = Path(sequences_root)
    if not root.is_dir():
        return []
    if only_defaults:
        return [(name, limit) for name, limit in DEFAULT_SEQUENCES if (root / name / "manifest.json").is_file()]

    default_limits = dict(DEFAULT_SEQUENCES)
    found: list[tuple[str, int]] = []
    for child in sorted(root.iterdir(), key=lambda p: p.name):
        if child.is_dir() and (child / "manifest.json").is_file():
            found.append((child.name, default_limits.get(child.name, int(max_per_sequence))))
    return found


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
    max_per_sequence: int = 16,
    only_defaults: bool = False,
) -> dict:
    """Extract a compact CPU-only ``.pt`` dataset bundle with deterministic train/test splits."""
    import torch
    from safetensors import safe_open

    root = Path(sequences_root)
    seq_entries = discover_sequences(root, max_per_sequence=max_per_sequence, only_defaults=only_defaults)
    splits = assign_sequence_splits(
        [name for name, _ in seq_entries],
        held_out_sequences=held_out_sequences if held_out_sequences is not None else DEFAULT_HELD_OUT_SEQUENCES,
        test_fraction=test_fraction,
        seed=split_seed,
    )

    clips: list[dict] = []
    continuation_pairs: list[dict] = []

    for seq_name, limit in seq_entries:
        seq_dir = root / seq_name
        mpath = seq_dir / "manifest.json"
        manifest = json.loads(mpath.read_text(encoding="utf-8"))
        segs = sorted(manifest.get("segments", []), key=lambda s: int(s.get("index", 0)))[:limit]
        loaded_by_idx: dict[int, tuple[dict, torch.Tensor, torch.Tensor | None]] = {}
        split_label = splits.get(seq_name, "train")

        for s in segs:
            stem = s.get("stem")
            st_path = seq_dir / f"{stem}.safetensors"
            if not st_path.is_file():
                continue
            with safe_open(str(st_path), framework="pt", device="cpu") as f:
                if "video" not in f.keys():
                    continue
                v = f.get_tensor("video")[:1].to(torch.float16).contiguous()
                a = f.get_tensor("audio")[:1].to(torch.float16).contiguous() if "audio" in f.keys() else None

            t_tok, lh, lw = int(v.shape[2]), int(v.shape[3]), int(v.shape[4])
            ctx_frames = int(s.get("context_frames") or 0)
            ch = min(lh, crop_h) - (min(lh, crop_h) % 2)
            cw = min(lw, crop_w) - (min(lw, crop_w) % 2)
            y0, x0 = (lh - ch) // 2, (lw - cw) // 2

            t_keep = min(t_tok, max_tokens)
            if t_keep > 7:
                t_keep = ((t_keep - 2) // 5) * 5 + 2
            v_crop = v[:, :, :t_keep, y0 : y0 + ch, x0 : x0 + cw].clone()

            clips.append(
                {
                    "seq": seq_name,
                    "split": split_label,
                    "index": int(s["index"]),
                    "stem": stem,
                    "frames": int(s.get("frames") or 0),
                    "context_frames": ctx_frames,
                    "full_shape": (1, 24, t_tok, lh, lw),
                    "video": v_crop,
                }
            )
            loaded_by_idx[int(s["index"])] = (s, v, a)

            prev_idx = int(s["index"]) - 1
            if ctx_frames > 0 and prev_idx in loaded_by_idx:
                _, pv, _ = loaded_by_idx[prev_idx]
                if pv.shape[3:] == v.shape[3:]:
                    ctx_tok = tokens_for_frames(ctx_frames)
                    if pv.shape[2] >= ctx_tok + 5 and v.shape[2] >= ctx_tok + 8:
                        win_end = min(int(v.shape[2]), ctx_tok + 10)
                        if win_end > 7:
                            win_end = ((win_end - 2) // 5) * 5 + 2
                        if win_end <= ctx_tok + 3:
                            win_end = min(int(v.shape[2]), ctx_tok + 10)
                        continuation_pairs.append(
                            {
                                "seq": seq_name,
                                "split": split_label,
                                "prev_index": prev_idx,
                                "curr_index": int(s["index"]),
                                "context_frames": ctx_frames,
                                "ctx_tok": ctx_tok,
                                "prev_tail": pv[:, :, -(ctx_tok + 5) :, y0 : y0 + ch, x0 : x0 + cw].clone(),
                                "curr_window": v[:, :, :win_end, y0 : y0 + ch, x0 : x0 + cw].clone(),
                            }
                        )

    train_seqs = sorted({c["seq"] for c in clips if c["split"] == "train"})
    test_seqs = sorted({c["seq"] for c in clips if c["split"] == "test"})
    bundle = {
        "clips": clips,
        "continuation_pairs": continuation_pairs,
        "meta": {
            "num_clips": len(clips),
            "num_train_clips": sum(1 for c in clips if c["split"] == "train"),
            "num_test_clips": sum(1 for c in clips if c["split"] == "test"),
            "num_continuation_pairs": len(continuation_pairs),
            "train_sequences": train_seqs,
            "held_out_test_sequences": test_seqs,
            "split_seed": int(split_seed),
        },
    }
    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    # Keep bundle contents limited to built-in primitives, containers, and torch.Tensor
    # so tools/training/train.py can safely load bundles with weights_only=True.
    torch.save(bundle, str(out))
    return bundle["meta"]


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Extract compact H3 latent dataset bundle for local or Colab training.")
    parser.add_argument("--sequences-root", required=True, help="Read-only path to ComfyUI output/h3_sequences")
    parser.add_argument("--output", required=True, help="Destination .pt bundle path")
    parser.add_argument("--config", help="Optional YAML recipe in configs/training/ for crop/split defaults")
    parser.add_argument("--crop-h", type=int, default=None)
    parser.add_argument("--crop-w", type=int, default=None)
    parser.add_argument("--max-tokens", type=int, default=None)
    parser.add_argument("--test-fraction", type=float, default=None)
    parser.add_argument("--split-seed", type=int, default=None)
    parser.add_argument("--only-defaults", action="store_true", help="Restrict extraction to DEFAULT_SEQUENCES")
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
        only_defaults=bool(args.only_defaults),
    )
    sz_mb = os.path.getsize(args.output) / 1e6
    print(json.dumps({"output": args.output, "size_mb": round(sz_mb, 2), **meta}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
