"""Read-only dataset packager for Colab MiniMax H3 continuity training & evaluation.

Extracts multi-clip 24-channel H3 video latents and continuation seam pairs from an existing
ComfyUI ``output/h3_sequences/`` directory without modifying any source file or touching the
local GPU. Produces a compact compressed ``.pt`` bundle ready for ``colab upload``.
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
from typing import Sequence

import torch
from safetensors import safe_open

DEFAULT_CLIPS_PER_SEQUENCE = 10


def parse_sequence_specs(
    raw_specs: Sequence[str] | None,
    *,
    sequences_root: Path,
    default_limit: int = DEFAULT_CLIPS_PER_SEQUENCE,
) -> list[tuple[str, int]]:
    """Parse ``--sequences`` specs (``name`` or ``name:limit``), or discover all manifests under ``sequences_root``."""
    specs: list[tuple[str, int]] = []
    if raw_specs:
        for item in raw_specs:
            for token in str(item).split(","):
                part = token.strip()
                if not part:
                    continue
                if ":" in part:
                    name, raw_lim = part.rsplit(":", 1)
                    name = name.strip()
                    limit = max(1, int(raw_lim.strip()))
                else:
                    name = part
                    limit = max(1, int(default_limit))
                if name:
                    specs.append((name, limit))
        return specs
    if not sequences_root.is_dir():
        return []
    for child in sorted(sequences_root.iterdir()):
        if child.is_dir() and (child / "manifest.json").is_file():
            specs.append((child.name, max(1, int(default_limit))))
    return specs


def tokens_for_frames(frames: int) -> int:
    q, r = divmod(int(frames), 17)
    if r == 0:
        return 5 * q
    if r == 1:
        return 5 * q + 1
    return 5 * q + 1 + (r - 1 + 3) // 4


def extract_bundle(
    sequences_root: str | Path,
    output_path: str | Path,
    *,
    sequences: Sequence[str] | Sequence[tuple[str, int]] | None = None,
    held_out: Sequence[str] | None = None,
    default_limit: int = DEFAULT_CLIPS_PER_SEQUENCE,
    crop_h: int = 16,
    crop_w: int = 24,
    max_tokens: int = 22,
) -> dict:
    root = Path(sequences_root)
    if sequences and isinstance(sequences[0], tuple):
        seq_specs = [(str(n), max(1, int(lim))) for n, lim in sequences]  # type: ignore[misc]
    else:
        seq_specs = parse_sequence_specs(
            sequences,  # type: ignore[arg-type]
            sequences_root=root,
            default_limit=default_limit,
        )
    held_out_set: set[str] = set()
    for item in held_out or ():
        for token in str(item).split(","):
            tok = token.strip()
            if tok:
                held_out_set.add(tok)
    clips: list[dict] = []
    continuation_pairs: list[dict] = []

    for seq_name, limit in seq_specs:
        seq_dir = root / seq_name
        mpath = seq_dir / "manifest.json"
        if not mpath.is_file():
            continue
        manifest = json.loads(mpath.read_text(encoding="utf-8"))
        segs = sorted(manifest.get("segments", []), key=lambda s: int(s.get("index", 0)))[:limit]
        loaded_by_idx: dict[int, tuple[dict, torch.Tensor, torch.Tensor | None]] = {}
        is_test = seq_name in held_out_set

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

            # Store 5k+2 grid token length (e.g. 12 = 39f, 17 = 56f, 22 = 73f)
            t_keep = min(t_tok, max_tokens)
            if t_keep > 7:
                t_keep = ((t_keep - 2) // 5) * 5 + 2
            v_crop = v[:, :, :t_keep, y0 : y0 + ch, x0 : x0 + cw].clone()

            clips.append(
                {
                    "seq": seq_name,
                    "split": "test" if is_test else "train",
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
                                "split": "test" if is_test else "train",
                                "prev_index": prev_idx,
                                "curr_index": int(s["index"]),
                                "context_frames": ctx_frames,
                                "ctx_tok": ctx_tok,
                                "prev_tail": pv[:, :, -(ctx_tok + 5) :, y0 : y0 + ch, x0 : x0 + cw].clone(),
                                "curr_window": v[:, :, :win_end, y0 : y0 + ch, x0 : x0 + cw].clone(),
                            }
                        )

    bundle = {
        "clips": clips,
        "continuation_pairs": continuation_pairs,
        "meta": {
            "num_clips": len(clips),
            "num_train_clips": sum(1 for c in clips if c["split"] == "train"),
            "num_test_clips": sum(1 for c in clips if c["split"] == "test"),
            "num_continuation_pairs": len(continuation_pairs),
            "sequences": [name for name, _ in seq_specs],
            "held_out_test_sequences": sorted(held_out_set),
        },
    }
    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    torch.save(bundle, str(out))
    return bundle["meta"]


def main() -> None:
    parser = argparse.ArgumentParser(description="Extract compact H3 latent dataset bundle for Colab training.")
    parser.add_argument("--sequences-root", required=True, help="Read-only path to ComfyUI output/h3_sequences")
    parser.add_argument("--output", required=True, help="Destination .pt bundle path")
    parser.add_argument(
        "--sequences",
        nargs="+",
        default=None,
        help="Sequence names (optionally name:max_clips, space or comma separated). "
             "When omitted, discovers all sequence folders containing manifest.json under --sequences-root.",
    )
    parser.add_argument(
        "--held-out",
        nargs="*",
        default=None,
        help="Sequence names assigned to the held-out test split (space or comma separated).",
    )
    parser.add_argument(
        "--default-limit",
        type=int,
        default=DEFAULT_CLIPS_PER_SEQUENCE,
        help="Default max clips per sequence when no :limit suffix is provided.",
    )
    parser.add_argument("--crop-h", type=int, default=16)
    parser.add_argument("--crop-w", type=int, default=24)
    parser.add_argument("--max-tokens", type=int, default=22)
    args = parser.parse_args()
    os.environ["CUDA_VISIBLE_DEVICES"] = ""
    meta = extract_bundle(
        args.sequences_root,
        args.output,
        sequences=args.sequences,
        held_out=args.held_out,
        default_limit=args.default_limit,
        crop_h=args.crop_h,
        crop_w=args.crop_w,
        max_tokens=args.max_tokens,
    )
    sz_mb = os.path.getsize(args.output) / 1e6
    print(json.dumps({"output": args.output, "size_mb": round(sz_mb, 2), **meta}, indent=2))


if __name__ == "__main__":
    main()
