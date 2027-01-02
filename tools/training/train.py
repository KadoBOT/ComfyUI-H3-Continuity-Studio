"""Config-driven PyTorch trainer CLI for MiniMax H3 continuity LoRAs and calibrators.

Supports both local CUDA GPUs and remote Google Colab runtimes through one YAML config
schema in ``configs/training/``, with automatic precision selection (BF16 / FP16 / FP32)
and automatic FP8 CPU->GPU prefix block streaming + activation checkpointing for 16 GB GPUs.
"""

from __future__ import annotations

import argparse
import dataclasses
import functools
import gc
import json
import math
import os
import platform
import random
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path, PureWindowsPath
from typing import Any

from tools.training.config import (
    RuntimePlan,
    TrainingRecipe,
    is_low_vram_plan,
    load_recipe,
    resolve_runtime_plan,
    split_checkpoint_spec,
)
from tools.training import gates as _gates
from tools.training.gates import (
    DIT_LORA_REGRESSION_METRICS,
    _check_dit_lora_regression,
    evaluate_regression_gate,
)


def seed_everything(seed: int = 42) -> None:
    import numpy as np
    import torch

    random.seed(seed)
    np.random.seed(seed)
    torch.manual_seed(seed)
    if torch.cuda.is_available():
        torch.cuda.manual_seed_all(seed)


def collect_hardware_telemetry() -> dict[str, Any]:
    import torch

    smi = ""
    try:
        smi = subprocess.check_output(
            [
                "nvidia-smi",
                "--query-gpu=name,driver_version,memory.total,memory.free,compute_cap",
                "--format=csv,noheader",
            ],
            text=True,
        ).strip()
    except Exception as exc:
        smi = f"unavailable ({exc})"
    dev_name = torch.cuda.get_device_name(0) if torch.cuda.is_available() else "cpu"
    vram_gb = round(torch.cuda.get_device_properties(0).total_memory / 1e9, 2) if torch.cuda.is_available() else 0.0
    return {
        "python": sys.version.split()[0],
        "platform": platform.platform(),
        "torch_version": torch.__version__,
        "cuda_version": torch.version.cuda,
        "gpu_name": dev_name,
        "vram_total_gb": vram_gb,
        "nvidia_smi": smi,
        "cpu_count": os.cpu_count(),
    }


def _download_checkpoint(spec: str, cache_dir: str) -> str:
    from huggingface_hub import hf_hub_download

    os.environ.setdefault("HF_HUB_ENABLE_HF_TRANSFER", "1")
    repo_id, filename = split_checkpoint_spec(spec)
    return hf_hub_download(repo_id=repo_id, filename=filename, cache_dir=cache_dir)


def _load_frozen_projector(calibrator_path: str | Path | None, device: Any) -> Any:
    """Load an isolated, frozen ``PhasePhotometricProjector`` for training losses.

    Uses ``use_cache=False`` so moving the projector to ``device`` never mutates
    the shared CPU singleton in ``h3_continuity.learned_continuity``, and sets
    ``requires_grad_(False)`` on all parameters so autograd steps never allocate
    or accumulate projector gradients.
    """
    from h3_continuity.learned_continuity import load_vae_roundtrip_calibrator

    projector, _ = load_vae_roundtrip_calibrator(path=calibrator_path, use_cache=False)
    projector = projector.to(device).eval()
    for p in projector.parameters():
        p.requires_grad_(False)
    return projector


def _compute_sample_weights(
    items: list[dict[str, Any]],
    training_cfg: dict[str, Any],
) -> tuple[list[float], bool]:
    """Compute optional rating-based sample weights from recipe training config."""
    if not items:
        return [], False

    raw_map = training_cfg.get("rating_weights")
    scale = float(training_cfg.get("rating_weight_scale", 0.0) or 0.0)
    if not isinstance(raw_map, dict) and scale <= 0.0:
        return [1.0] * len(items), False

    weights: list[float] = []
    if isinstance(raw_map, dict):
        default_w = float(raw_map.get("default", 1.0))
        for item in items:
            rating = int(item.get("rating") or 0)
            if rating in raw_map:
                w = float(raw_map[rating])
            elif str(rating) in raw_map:
                w = float(raw_map[str(rating)])
            else:
                w = default_w
            weights.append(max(0.0, w))
    else:
        for item in items:
            rating = max(0, int(item.get("rating") or 0))
            weights.append(max(0.0, 1.0 + scale * rating))

    if sum(weights) <= 0.0:
        return [1.0] * len(items), False
    return weights, True


def _sample_one(items: list[Any], weights: list[float], weighted: bool) -> Any:
    if weighted:
        return random.choices(items, weights=weights, k=1)[0]
    return random.choice(items)


def _load_dataset_splits(
    dataset_path: str | Path,
    *,
    recipe: TrainingRecipe | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]], dict[str, Any]]:
    from tools.training.dataset import (
        _collect_partial_clip_keys,
        build_dataset_bundle,
        is_partial_patch_clip,
        is_partial_patch_pair,
    )

    ds_cfg = recipe.dataset if recipe is not None else {}
    allow_partial_patches = bool(ds_cfg.get("allow_partial_patches", False))
    bundle = build_dataset_bundle(
        dataset_path,
        crop_h=int(ds_cfg.get("crop_h", 16)),
        crop_w=int(ds_cfg.get("crop_w", 24)),
        max_tokens=int(ds_cfg.get("max_tokens", 22)),
        held_out_sequences=ds_cfg.get("held_out_sequences"),
        test_fraction=float(ds_cfg.get("test_fraction", 0.25)),
        split_seed=int(ds_cfg.get("split_seed", 42)),
        allow_partial_patches=allow_partial_patches,
    )
    raw_clips = bundle["clips"]
    raw_cont_pairs = bundle.get("continuation_pairs", [])
    partial_clip_keys = _collect_partial_clip_keys(raw_clips)
    if allow_partial_patches:
        clips = list(raw_clips)
        extra_skipped_clips = 0
    else:
        clips = [c for c in raw_clips if not is_partial_patch_clip(c)]
        extra_skipped_clips = len(raw_clips) - len(clips)
    cont_pairs = [
        p for p in raw_cont_pairs if not is_partial_patch_pair(p, partial_clip_keys=partial_clip_keys)
    ]
    meta = dict(bundle.get("meta") or {})

    train_clips: list[dict[str, Any]] = []
    test_clips: list[dict[str, Any]] = []
    for c in clips:
        rec = dict(c)
        rec["video"] = c["video"].float()
        if rec.get("split", "train") == "train":
            train_clips.append(rec)
        else:
            test_clips.append(rec)

    train_pairs = [dict(p) for p in cont_pairs if p.get("split", "train") == "train"]
    test_pairs = [dict(p) for p in cont_pairs if p.get("split") == "test"]

    train_seq_set = {str(c["seq"]) for c in train_clips if c.get("seq")}
    test_seq_set = {str(c["seq"]) for c in test_clips if c.get("seq")}
    overlap = sorted(train_seq_set & test_seq_set)
    if overlap:
        raise ValueError(
            f"Dataset {dataset_path} has sequence overlap between train and test splits: {overlap}."
        )

    unique_sequences = sorted(train_seq_set | test_seq_set)
    split_mode = "sequence"
    if not test_clips and len(train_clips) >= 2:
        if len(unique_sequences) > 1:
            raise ValueError(
                f"Dataset {dataset_path} contains {len(unique_sequences)} unique sequences "
                f"({unique_sequences}) but zero test clips; refusing clip_fallback to prevent sequence leakage."
            )
        split_mode = "clip_fallback"
        split_at = max(1, int(len(train_clips) * 0.75))
        test_clips = train_clips[split_at:]
        train_clips = train_clips[:split_at]
        test_ids = {
            c.get("sample_id") or c.get("created") or (c.get("seq"), c.get("index"))
            for c in test_clips
        }
        kept_train_pairs = []
        for p in train_pairs:
            curr_key = p.get("curr_sample_id") or p.get("curr_created") or (p.get("seq"), p.get("curr_index"))
            if curr_key in test_ids:
                test_pairs.append(p)
            else:
                kept_train_pairs.append(p)
        train_pairs = kept_train_pairs

    dataset_summary = {
        "path": str(dataset_path),
        "format": str(meta.get("dataset_format", "pt")),
        "bundle_count": int(meta.get("bundle_count", 1)),
        "num_clips": len(clips),
        "num_train_clips": len(train_clips),
        "num_test_clips": len(test_clips),
        "num_skipped_partial_patches": int(meta.get("num_skipped_partial_patches") or 0) + extra_skipped_clips,
        "num_continuation_pairs": len(cont_pairs),
        "num_verified_continuation_pairs": sum(1 for p in cont_pairs if p.get("lineage_verified", True)),
        "num_train_pairs": len(train_pairs),
        "num_test_pairs": len(test_pairs),
        "train_sequences": sorted({str(c["seq"]) for c in train_clips if c.get("seq")}),
        "held_out_test_sequences": sorted({str(c["seq"]) for c in test_clips if c.get("seq")}),
        "split_assignments": dict(meta.get("split_assignments") or {}),
        "split_seed": int(meta.get("split_seed", ds_cfg.get("split_seed", 42))),
        "split_mode": split_mode,
        "split_source": str(meta.get("split_source") or "bundle"),
    }
    return train_clips, test_clips, train_pairs, test_pairs, dataset_summary


def _precision_to_torch_dtype(precision: str):
    from tools.training.h3_standalone_models import precision_to_torch_dtype

    return precision_to_torch_dtype(precision)


def train_vae_calibrator(
    recipe: TrainingRecipe,
    plan: RuntimePlan,
    dataset_path: str | Path,
    out_dir: Path,
) -> tuple[Path, dict[str, Any]]:
    import numpy as np
    import torch
    import torch.nn.functional as F

    from h3_continuity.learned_continuity import (
        LATENT_CHANNELS,
        NUM_PHASES,
        PHOTO_RIDGE_LAMBDA,
        STATIC_H3_RGB_BIAS,
        STATIC_H3_RGB_FACTORS,
        H3LatentRoundtripCalibrator,
        PhasePhotometricProjector,
        save_vae_calibrator_bundle,
        srgb01_to_cielab,
        token_phases,
    )
    from tools.training.evaluate import (
        evaluate_photometric_pairs,
        evaluate_vae_calibrator,
        pool_decoded_frames_to_tokens,
        select_calibrator_strength,
    )
    from tools.training.h3_standalone_models import StandaloneMiniMaxH3VideoVAE

    device = torch.device(plan.device)
    vae_dtype = _precision_to_torch_dtype(plan.precision)
    train_clips, test_clips, _, _, dataset_summary = _load_dataset_splits(dataset_path, recipe=recipe)
    train_latents = [c["video"] for c in train_clips]
    test_latents = [c["video"] for c in test_clips]
    vae_ckpt = _download_checkpoint(recipe.base_checkpoints["vae"], plan.hf_cache_dir)
    vae = StandaloneMiniMaxH3VideoVAE.from_safetensors(vae_ckpt, device=device, dtype=vae_dtype)

    tr = recipe.training
    mdl = recipe.model
    ev = recipe.evaluation

    # Stage A1: PhasePhotometricProjector
    t0 = time.time()
    max_a1 = int(tr.get("stage_a1_max_train_clips", 28))
    train_pairs = []
    for z in train_latents[:max_a1]:
        z_gpu = z.to(device=device, dtype=torch.float32)
        gt_srgb = pool_decoded_frames_to_tokens(vae.decode_01(z_gpu), int(z_gpu.shape[2]))
        train_pairs.append((z_gpu.detach(), gt_srgb.detach()))
    test_pairs = []
    for z in test_latents[:14]:
        z_gpu = z.to(device=device, dtype=torch.float32)
        gt_srgb = pool_decoded_frames_to_tokens(vae.decode_01(z_gpu), int(z_gpu.shape[2]))
        test_pairs.append((z_gpu.detach(), gt_srgb.detach()))

    ridge_lambda = float(mdl.get("ridge_lambda", PHOTO_RIDGE_LAMBDA))
    projector = PhasePhotometricProjector(
        hidden_dim=int(mdl.get("projector_hidden_dim", 48)),
        ridge_lambda=ridge_lambda,
    ).to(device)
    with torch.no_grad():
        def _solve_phase_rgb(x_all: torch.Tensor, y_all: torch.Tensor) -> tuple[torch.Tensor, torch.Tensor]:
            x_aug = torch.cat([x_all, torch.ones((x_all.shape[0], 1), device=device, dtype=x_all.dtype)], dim=1)
            reg = 1e-2 * torch.eye(LATENT_CHANNELS + 1, device=device, dtype=x_all.dtype)
            reg[-1, -1] = 0.0
            sol = torch.linalg.solve(x_aug.T @ x_aug + reg * (x_all.shape[0] / 1000.0), x_aug.T @ y_all)
            return sol[:LATENT_CHANNELS], sol[LATENT_CHANNELS]

        pooled_fallback: tuple[torch.Tensor, torch.Tensor] | None = None
        pooled_computed = False

        for p in range(NUM_PHASES):
            xs_list, ys_list = [], []
            for z_t, gt_t in train_pairs:
                ph = token_phases(int(z_t.shape[2]), 0, device=device)
                idx = (ph == p).nonzero(as_tuple=False).flatten()
                if idx.numel() == 0:
                    continue
                xs_list.append(z_t[:, :, idx].permute(0, 2, 3, 4, 1).reshape(-1, LATENT_CHANNELS))
                ys_list.append((gt_t[:, :, idx] * 2.0 - 1.0).permute(0, 2, 3, 4, 1).reshape(-1, 3))
            if xs_list:
                x_all = torch.cat(xs_list, dim=0)
                y_all = torch.cat(ys_list, dim=0)
                factors_p, bias_p = _solve_phase_rgb(x_all, y_all)
            else:
                if not pooled_computed:
                    all_xs = [
                        z_t.permute(0, 2, 3, 4, 1).reshape(-1, LATENT_CHANNELS)
                        for z_t, _ in train_pairs
                        if int(z_t.shape[2]) > 0
                    ]
                    all_ys = [
                        (gt_t * 2.0 - 1.0).permute(0, 2, 3, 4, 1).reshape(-1, 3)
                        for _, gt_t in train_pairs
                        if int(gt_t.shape[2]) > 0
                    ]
                    if all_xs:
                        pooled_fallback = _solve_phase_rgb(torch.cat(all_xs, dim=0), torch.cat(all_ys, dim=0))
                    else:
                        pooled_fallback = (
                            STATIC_H3_RGB_FACTORS.to(device=device, dtype=projector.rgb_factors.dtype),
                            STATIC_H3_RGB_BIAS.to(device=device, dtype=projector.rgb_bias.dtype),
                        )
                    pooled_computed = True
                assert pooled_fallback is not None
                factors_p, bias_p = pooled_fallback
            projector.rgb_factors.data[p].copy_(factors_p)
            projector.rgb_bias.data[p].copy_(bias_p)
        projector.refresh_pinv(ridge_lambda=ridge_lambda)

    a1_steps = int(tr.get("stage_a1_steps", 400))
    opt = torch.optim.AdamW(projector.parameters(), lr=float(tr.get("stage_a1_lr", 3e-3)), weight_decay=1e-4)
    sched = torch.optim.lr_scheduler.CosineAnnealingLR(opt, T_max=a1_steps, eta_min=1e-4)
    for _ in range(1, a1_steps + 1):
        opt.zero_grad()
        batch_idx = random.sample(range(len(train_pairs)), k=min(8, len(train_pairs)))
        loss = torch.zeros((), device=device)
        for bi in batch_idx:
            z_t, gt_srgb = train_pairs[bi]
            pred_lin = projector.project_srgb01(z_t, linear_only=True)
            pred_full = projector.project_srgb01(z_t, linear_only=False)
            b_sz, _, t_l, h_l, w_l = gt_srgb.shape
            gt_lab = srgb01_to_cielab(gt_srgb.permute(0, 2, 1, 3, 4).reshape(b_sz * t_l, 3, h_l, w_l))
            pr_lab = srgb01_to_cielab(pred_full.permute(0, 2, 1, 3, 4).reshape(b_sz * t_l, 3, h_l, w_l))
            de = torch.sqrt(((pr_lab - gt_lab) ** 2).sum(dim=1) + 1e-6).mean()
            loss = loss + (F.l1_loss(pred_full, gt_srgb) + 0.35 * F.mse_loss(pred_lin, gt_srgb) + 0.008 * de) / len(batch_idx)
        loss.backward()
        torch.nn.utils.clip_grad_norm_(projector.parameters(), 1.0)
        opt.step()
        sched.step()
    projector.refresh_pinv(ridge_lambda=ridge_lambda)
    projector.eval()
    a1_eval = evaluate_photometric_pairs(projector, test_pairs, device) if test_pairs else None

    # Stage A2: H3LatentRoundtripCalibrator
    rollouts_train = []
    for z in train_latents[: int(tr.get("stage_a2_max_rollout_clips", 24))]:
        t_win = min(12, int(z.shape[2]))
        z0 = z[:, :, :t_win].to(device=device, dtype=torch.float32)
        z1 = vae.encode_01(vae.decode_01(z0)).float().detach()
        chain = [z1]
        zc = z1
        for _ in range(3):
            zc = vae.encode_01(vae.decode_01(zc)).float().detach()
            chain.append(zc)
        rollouts_train.append(chain)

    calibrator = H3LatentRoundtripCalibrator(hidden_channels=int(mdl.get("calibrator_hidden_channels", 64))).to(device)
    for p in projector.parameters():
        p.requires_grad_(False)

    def _hf_loss_contractive(pred_z: torch.Tensor, true_z: torch.Tensor) -> torch.Tensor:
        gx_p = pred_z[:, :, :, :, 1:] - pred_z[:, :, :, :, :-1]
        gx_t = true_z[:, :, :, :, 1:] - true_z[:, :, :, :, :-1]
        gy_p = pred_z[:, :, :, 1:, :] - pred_z[:, :, :, :-1, :]
        gy_t = true_z[:, :, :, 1:, :] - true_z[:, :, :, :-1, :]
        fft_p = torch.fft.rfft2(pred_z, norm="ortho").abs()
        fft_t = torch.fft.rfft2(true_z, norm="ortho").abs()
        mag_p = gx_p.abs().mean(dim=(2, 3, 4)) + gy_p.abs().mean(dim=(2, 3, 4))
        mag_t = gx_t.abs().mean(dim=(2, 3, 4)) + gy_t.abs().mean(dim=(2, 3, 4))
        overshoot = F.relu(mag_p - mag_t).mean()
        return F.l1_loss(gx_p, gx_t) + F.l1_loss(gy_p, gy_t) + 0.20 * F.l1_loss(fft_p, fft_t) + 2.5 * overshoot

    r1_steps = int(tr.get("stage_a2_round1_steps", 300))
    opt1 = torch.optim.AdamW(calibrator.parameters(), lr=float(tr.get("stage_a2_round1_lr", 2e-3)), weight_decay=3e-4)
    sched1 = torch.optim.lr_scheduler.CosineAnnealingLR(opt1, T_max=r1_steps, eta_min=1e-4)
    for _ in range(1, r1_steps + 1):
        opt1.zero_grad()
        batch_chains = random.sample(rollouts_train, k=min(8, len(rollouts_train)))
        total_loss = torch.zeros((), device=device)
        for z1, z2, z3, z4 in batch_chains:
            l_pair = torch.zeros((), device=device)
            for z_in, z_tgt, w_hop in ((z2, z1, 1.0), (z3, z2, 0.75), (z4, z3, 0.55)):
                z_corr = calibrator(z_in)
                delta = z_corr - z_in
                lh = (
                    F.mse_loss(z_corr, z_tgt)
                    + 0.35 * F.l1_loss(z_corr, z_tgt)
                    + 0.30 * _hf_loss_contractive(z_corr, z_tgt)
                    + 0.45 * F.mse_loss(projector.project_srgb01(z_corr), projector.project_srgb01(z_tgt))
                    + 0.06 * delta.pow(2).mean()
                )
                l_pair = l_pair + w_hop * lh / 2.30
            total_loss = total_loss + l_pair / len(batch_chains)
        total_loss.backward()
        torch.nn.utils.clip_grad_norm_(calibrator.parameters(), 1.0)
        opt1.step()
        sched1.step()

    closed_loop_pairs = []
    calibrator.eval()
    with torch.no_grad():
        for z1, z2, z3, _ in rollouts_train[: int(tr.get("stage_a2_closed_loop_clips", 14))]:
            closed_loop_pairs.append((z2, z1))
            closed_loop_pairs.append((z3, z2))
            w_prev = calibrator(z1)
            for _ in range(4):
                u_next = vae.encode_01(vae.decode_01(w_prev)).float().detach()
                closed_loop_pairs.append((u_next, (w_prev + 0.80 * (z1 - u_next)).detach()))
                w_prev = calibrator(u_next)

    calibrator.train()
    r2_steps = int(tr.get("stage_a2_round2_steps", 250))
    opt2 = torch.optim.AdamW(calibrator.parameters(), lr=float(tr.get("stage_a2_round2_lr", 8e-4)), weight_decay=4e-4)
    sched2 = torch.optim.lr_scheduler.CosineAnnealingLR(opt2, T_max=r2_steps, eta_min=4e-5)
    for _ in range(1, r2_steps + 1):
        opt2.zero_grad()
        batch_pairs = random.sample(closed_loop_pairs, k=min(12, len(closed_loop_pairs)))
        total_loss = torch.zeros((), device=device)
        for z_in, z_tgt in batch_pairs:
            z_corr = calibrator(z_in)
            delta = z_corr - z_in
            lp = (
                F.mse_loss(z_corr, z_tgt)
                + 0.35 * F.l1_loss(z_corr, z_tgt)
                + 0.35 * _hf_loss_contractive(z_corr, z_tgt)
                + 0.45 * F.mse_loss(projector.project_srgb01(z_corr), projector.project_srgb01(z_tgt))
                + 0.08 * delta.pow(2).mean()
            )
            total_loss = total_loss + lp / len(batch_pairs)
        total_loss.backward()
        torch.nn.utils.clip_grad_norm_(calibrator.parameters(), 1.0)
        opt2.step()
        sched2.step()
    calibrator.eval()

    cal_start = int(tr.get("stage_a2_max_rollout_clips", 24))
    cal_latents = (
        train_latents[cal_start : cal_start + 4]
        if len(train_latents) >= cal_start + 4
        else train_latents[-min(4, len(train_latents)) :]
    )
    candidate_strengths = tuple(float(c) for c in tr.get("candidate_strengths", (0.0, 0.35, 0.50, 0.65, 0.80, 0.95)))
    sweep = select_calibrator_strength(
        calibrator,
        vae,
        cal_latents,
        candidate_strengths=candidate_strengths,
        device=device,
    )

    eval_hops = tuple(int(h) for h in ev.get("eval_hops", (1, 5, 10, 20)))
    eval_metrics = evaluate_vae_calibrator(
        projector,
        calibrator,
        vae,
        test_latents,
        eval_hops=eval_hops,
        max_eval_clips=int(ev.get("max_eval_clips", 6)),
        a1_eval=a1_eval,
        device=device,
    )

    out_path = save_vae_calibrator_bundle(
        projector,
        calibrator,
        out_dir / recipe.artifact_filename,
        metadata={
            "recipe": recipe.name,
            "environment": plan.environment,
            "vae_checkpoint": recipe.base_checkpoints["vae"],
            "version": str(recipe.artifact.get("version", "v1")),
            "calibrated_strength": str(sweep["calibrated_strength"]),
            "ridge_lambda": str(ridge_lambda),
        },
    )
    metrics = {
        "elapsed_sec": round(time.time() - t0, 2),
        **eval_metrics,
        "_dataset_summary": dataset_summary,
    }
    return out_path, metrics


def _seam_loss_win_hi(total_tokens: int, c_tok: int, window_tokens: int) -> int:
    return min(int(total_tokens), int(c_tok) + int(window_tokens))


def _validate_seam_loss_window(total_tokens: int, c_tok: int, window_tokens: int) -> int:
    c_tok_i = int(c_tok)
    win_tok_i = int(window_tokens)
    t_total_i = int(total_tokens)
    if c_tok_i < 2:
        raise ValueError(f"Seam loss requires c_tok >= 2, got {c_tok_i}")
    if win_tok_i < 1:
        raise ValueError(f"Seam loss requires adapter.window_tokens >= 1, got {win_tok_i}")
    win_hi = _seam_loss_win_hi(t_total_i, c_tok_i, win_tok_i)
    if win_hi <= c_tok_i:
        raise ValueError(
            f"Seam loss requires win_hi > c_tok (got c_tok={c_tok_i}, total_tokens={t_total_i}, "
            f"window_tokens={win_tok_i}, win_hi={win_hi})"
        )
    return win_hi


def _compute_seam_clean_clip_loss(
    adapter: Any,
    projector: Any,
    z_true: Any,
    z_corrupt: Any,
    c_tok: int,
    *,
    velocity_weight: float,
    photometric_weight: float,
    identity_weight: float,
) -> Any:
    import torch
    import torch.nn.functional as F

    c_tok_i = int(c_tok)
    win_hi = _validate_seam_loss_window(int(z_true.shape[2]), c_tok_i, int(adapter.window_tokens))
    z_fixed = adapter(z_corrupt, c_tok_i)
    post_fix = z_fixed[:, :, c_tok_i:win_hi]
    sub_fix = torch.cat([z_corrupt[:, :, c_tok_i - 1 : c_tok_i].detach(), post_fix], dim=2)
    sub_true = z_true[:, :, c_tok_i - 1 : win_hi]
    l_rec = F.l1_loss(post_fix, sub_true[:, :, 1:]) + 0.5 * F.mse_loss(post_fix, sub_true[:, :, 1:])
    l_vel = F.l1_loss(sub_fix[:, :, 1:] - sub_fix[:, :, :-1], sub_true[:, :, 1:] - sub_true[:, :, :-1])
    rgb_fix = projector.project_srgb01(sub_fix, abs_offset=c_tok_i - 1, linear_only=True)
    rgb_true = projector.project_srgb01(sub_true, abs_offset=c_tok_i - 1, linear_only=True)
    l_rgb = F.l1_loss(rgb_fix, rgb_true) + F.l1_loss(
        rgb_fix[:, :, 1:] - rgb_fix[:, :, :-1],
        rgb_true[:, :, 1:] - rgb_true[:, :, :-1],
    )
    loss = l_rec + float(velocity_weight) * l_vel + float(photometric_weight) * l_rgb
    if float(identity_weight) > 0.0:
        l_id = float(identity_weight) * F.mse_loss(
            adapter(z_true, c_tok_i)[:, :, c_tok_i:win_hi],
            z_true[:, :, c_tok_i:win_hi],
        )
        loss = loss + l_id
    return loss


def _compute_seam_real_pair_loss(
    adapter: Any,
    projector: Any,
    z_pair: Any,
    c_tok: int,
    *,
    velocity_weight: float,
    luma_weight: float,
    anchor_weight: float,
) -> Any:
    import torch
    import torch.nn.functional as F

    from h3_continuity.learned_continuity import NUM_PHASES, _frame_center_time

    c_tok_i = int(c_tok)
    win_hi = _validate_seam_loss_window(int(z_pair.shape[2]), c_tok_i, int(adapter.window_tokens))
    z_fixed = adapter(z_pair, c_tok_i)
    post_fix = z_fixed[:, :, c_tok_i:win_hi]
    post_in = z_pair[:, :, c_tok_i:win_hi].detach()
    win_len = int(post_fix.shape[2])

    # Extended sequence [c_tok - 2 : win_hi] with carried prefix detached (zero prefix gradient).
    prefix_ext = z_pair[:, :, c_tok_i - 2 : c_tok_i].detach()
    sub_ext = torch.cat([prefix_ext, post_fix], dim=2)
    rgb_ext = projector.project_srgb01(sub_ext, abs_offset=c_tok_i - 2, linear_only=True)
    rgb_fix = rgb_ext[:, :, 1:]

    # 1. H3 frame-center dt-normalized temporal acceleration across [c_tok - 2 : win_hi]:
    #    - Phase-normalized projected sRGB acceleration covers all steps (including Phase-0 boundaries).
    #    - Raw latent acceleration is computed only on triples that do not straddle Phase-0 (t % 5 == 0)
    #      so Phase-0's distinct 1-frame latent manifold is never pushed toward Phases 1..4.
    dts = [
        max(1.0, _frame_center_time(c_tok_i - 1 + i) - _frame_center_time(c_tok_i - 2 + i))
        for i in range(win_len + 1)
    ]
    dt_t = torch.tensor(dts, device=z_pair.device, dtype=torch.float32).view(1, 1, win_len + 1, 1, 1)

    rgb_vel = (rgb_ext[:, :, 1:] - rgb_ext[:, :, :-1]) / dt_t
    rgb_accel = rgb_vel[:, :, 1:] - rgb_vel[:, :, :-1]
    l_rgb_vel = rgb_accel.abs().mean() + 0.5 * rgb_accel[:, :, :1].abs().mean()

    lat_vel = (sub_ext[:, :, 1:] - sub_ext[:, :, :-1]) / dt_t
    lat_accel = lat_vel[:, :, 1:] - lat_vel[:, :, :-1]
    non_p0 = [
        0.0 if any((c_tok_i - 2 + j + d) % NUM_PHASES == 0 for d in (0, 1, 2)) else 1.0
        for j in range(win_len)
    ]
    valid_triples = float(sum(non_p0))
    if valid_triples > 0.0:
        non_p0_mask = torch.tensor(non_p0, device=z_pair.device, dtype=torch.float32).view(1, 1, win_len, 1, 1)
        denom = valid_triples * float(
            lat_accel.shape[0] * lat_accel.shape[1] * lat_accel.shape[3] * lat_accel.shape[4]
        )
        l_lat_vel = (lat_accel.abs() * non_p0_mask).sum() / denom
        if non_p0[0] > 0.0:
            l_lat_vel = l_lat_vel + 0.5 * lat_accel[:, :, :1].abs().mean()
    else:
        l_lat_vel = torch.zeros((), device=z_pair.device, dtype=torch.float32)
    l_real_vel = l_rgb_vel + l_lat_vel

    # 2. Projected sRGB luminance step across c_tok - 1 into [c_tok : win_hi]
    luma_fix = 0.2126 * rgb_fix[:, 0] + 0.7152 * rgb_fix[:, 1] + 0.0722 * rgb_fix[:, 2]
    luma_mean = luma_fix.mean(dim=(-2, -1))
    l_real_luma = (
        (luma_mean[:, 1] - luma_mean[:, 0]).abs().mean()
        + (luma_mean[:, 1:] - luma_mean[:, :-1]).abs().mean()
        + 0.5 * (luma_fix[:, 1:] - luma_fix[:, :-1]).abs().mean()
    )

    # 3. Content-anchor regularizer: preserve spatial detail and anchor window tail to input
    l_spatial = torch.zeros((), device=z_pair.device, dtype=torch.float32)
    if int(post_fix.shape[4]) > 1:
        l_spatial = l_spatial + F.l1_loss(
            post_fix[:, :, :, :, 1:] - post_fix[:, :, :, :, :-1],
            post_in[:, :, :, :, 1:] - post_in[:, :, :, :, :-1],
        )
    if int(post_fix.shape[3]) > 1:
        l_spatial = l_spatial + F.l1_loss(
            post_fix[:, :, :, 1:, :] - post_fix[:, :, :, :-1, :],
            post_in[:, :, :, 1:, :] - post_in[:, :, :, :-1, :],
        )
    if win_len > 1:
        tail_w = torch.linspace(0.0, 1.0, win_len, device=z_pair.device, dtype=torch.float32).view(1, 1, win_len, 1, 1)
    else:
        tail_w = torch.ones((1, 1, 1, 1, 1), device=z_pair.device, dtype=torch.float32)
    l_tail = ((post_fix - post_in).abs() * tail_w).mean()
    l_real_anchor = l_tail + 0.5 * l_spatial

    return (
        float(velocity_weight) * l_real_vel
        + float(luma_weight) * l_real_luma
        + float(anchor_weight) * l_real_anchor
    )


def train_seam_adapter(
    recipe: TrainingRecipe,
    plan: RuntimePlan,
    dataset_path: str | Path,
    out_dir: Path,
    *,
    calibrator_path: str | Path | None = None,
) -> tuple[Path, dict[str, Any]]:
    import torch

    from h3_continuity.learned_continuity import (
        H3SeamTransitionAdapter,
        save_seam_transition_adapter,
    )
    from tools.training.evaluate import evaluate_seam_adapter, simulate_continuation_seam_artifact
    from tools.training.h3_standalone_models import StandaloneMiniMaxH3VideoVAE

    mdl = recipe.model
    window_tokens = int(mdl.get("window_tokens", 6))
    rank_channels = int(mdl.get("rank_channels", 32))
    if window_tokens < 1:
        raise ValueError(f"train_seam_adapter requires model.window_tokens >= 1, got {window_tokens}")
    if rank_channels < 1:
        raise ValueError(f"train_seam_adapter requires model.rank_channels >= 1, got {rank_channels}")

    from tools.training.dataset import is_partial_patch_clip, is_partial_patch_pair

    device = torch.device(plan.device)
    train_clips, test_clips, train_pairs, test_pairs, dataset_summary = _load_dataset_splits(dataset_path, recipe=recipe)
    train_long = [
        {"video": c["video"].to(device=device, dtype=torch.float32), "rating": int(c.get("rating") or 0)}
        for c in train_clips
        if not is_partial_patch_clip(c) and int(c["video"].shape[2]) >= 14
    ]
    verified_train_pairs = [
        {
            "video": p["curr_window"].to(device=device, dtype=torch.float32),
            "ctx_tok": int(p["ctx_tok"]),
            "rating": int(p.get("rating") or 0),
        }
        for p in train_pairs
        if p.get("lineage_verified", True)
        and not is_partial_patch_pair(p)
        and int(p.get("ctx_tok", 0)) >= 2
        and int(p["curr_window"].shape[2]) >= int(p["ctx_tok"]) + 2
    ]
    verified_test_pairs = [
        p
        for p in test_pairs
        if p.get("lineage_verified", True)
        and not is_partial_patch_pair(p)
        and int(p.get("ctx_tok", 0)) >= 2
        and int(p["curr_window"].shape[2]) >= int(p["ctx_tok"]) + 2
    ]
    if not train_long and not verified_train_pairs:
        max_tok = max((int(c["video"].shape[2]) for c in train_clips), default=0)
        raise ValueError(
            "train_seam_adapter requires at least one training clip with >= 14 tokens "
            "or a verified continuation pair "
            f"(found {len(train_clips)} training clips, max token length {max_tok}, "
            "0 verified continuation pairs)."
        )

    projector = _load_frozen_projector(calibrator_path, device)

    tr = recipe.training
    ev = recipe.evaluation
    t0 = time.time()

    adapter = H3SeamTransitionAdapter(
        window_tokens=window_tokens,
        rank_channels=rank_channels,
    ).to(device)

    clip_weights, clip_weighted = _compute_sample_weights(train_long, tr)
    pair_weights, pair_weighted = _compute_sample_weights(verified_train_pairs, tr)
    rating_weighting_enabled = bool(clip_weighted or pair_weighted)
    pair_prob = min(1.0, max(0.0, float(tr.get("continuation_pair_prob", 0.5))))
    steps = int(tr.get("steps", 500))
    batch_size = int(tr.get("batch_size", 8))
    total_available = len(train_long) + len(verified_train_pairs)
    effective_batch = max(1, min(batch_size, total_available))
    opt = torch.optim.AdamW(adapter.parameters(), lr=float(tr.get("learning_rate", 3e-3)), weight_decay=float(tr.get("weight_decay", 2e-4)))
    sched = torch.optim.lr_scheduler.CosineAnnealingLR(opt, T_max=steps, eta_min=float(tr.get("min_learning_rate", 5e-5)))

    w_vel = float(tr.get("velocity_loss_weight", 0.65))
    w_photo = float(tr.get("photometric_loss_weight", 0.45))
    w_id = float(tr.get("identity_loss_weight", 0.25))
    w_real_vel = float(tr.get("real_pair_velocity_loss_weight", 0.60))
    w_real_luma = float(tr.get("real_pair_luma_loss_weight", 0.50))
    w_real_anchor = float(tr.get("real_pair_anchor_loss_weight", 0.35))

    pair_samples_used = 0
    for _ in range(1, steps + 1):
        opt.zero_grad()
        batch_items: list[tuple[torch.Tensor, int, bool]] = []
        for _ in range(effective_batch):
            use_pair = bool(verified_train_pairs) and (not train_long or random.random() < pair_prob)
            if use_pair:
                p_item = _sample_one(verified_train_pairs, pair_weights, pair_weighted)
                batch_items.append((p_item["video"], int(p_item["ctx_tok"]), True))
                pair_samples_used += 1
            else:
                c_item = _sample_one(train_long, clip_weights, clip_weighted)
                z_clip = c_item["video"]
                c_tok = 7 if int(z_clip.shape[2]) < 17 else random.choice((7, 12))
                batch_items.append((z_clip, c_tok, False))

        loss = torch.zeros((), device=device)
        for z_item, c_tok, is_real_pair in batch_items:
            if is_real_pair:
                item_loss = _compute_seam_real_pair_loss(
                    adapter,
                    projector,
                    z_item,
                    c_tok,
                    velocity_weight=w_real_vel,
                    luma_weight=w_real_luma,
                    anchor_weight=w_real_anchor,
                )
            else:
                z_corrupt = simulate_continuation_seam_artifact(z_item, c_tok)
                item_loss = _compute_seam_clean_clip_loss(
                    adapter,
                    projector,
                    z_item,
                    z_corrupt,
                    c_tok,
                    velocity_weight=w_vel,
                    photometric_weight=w_photo,
                    identity_weight=w_id,
                )
            loss = loss + item_loss / len(batch_items)
        loss.backward()
        torch.nn.utils.clip_grad_norm_(adapter.parameters(), float(tr.get("grad_clip_norm", 1.0)))
        opt.step()
        sched.step()
    adapter.eval()

    test_latents = [c["video"] for c in test_clips if not is_partial_patch_clip(c)]
    vae_dtype = _precision_to_torch_dtype(plan.precision)
    vae_ckpt = _download_checkpoint(recipe.base_checkpoints["vae"], plan.hf_cache_dir)
    vae = StandaloneMiniMaxH3VideoVAE.from_safetensors(vae_ckpt, device=device, dtype=vae_dtype)
    eval_metrics = evaluate_seam_adapter(
        adapter,
        vae,
        test_latents,
        verified_test_pairs,
        max_eval_clips=int(ev.get("max_eval_clips", 6)),
        max_real_pairs=int(ev.get("max_real_pairs", 8)),
        device=device,
    )

    out_path = save_seam_transition_adapter(
        adapter,
        out_dir / recipe.artifact_filename,
        metadata={
            "recipe": recipe.name,
            "environment": plan.environment,
            "window_tokens": str(mdl.get("window_tokens", 6)),
            "version": str(recipe.artifact.get("version", "v1")),
        },
    )
    return out_path, {
        "elapsed_sec": round(time.time() - t0, 2),
        **eval_metrics,
        "train_continuation_pairs": len(verified_train_pairs),
        "test_continuation_pairs": len(verified_test_pairs),
        "continuation_pair_samples_used": pair_samples_used,
        "rating_weighting_enabled": rating_weighting_enabled,
        "_dataset_summary": dataset_summary,
    }


def _prep_dit_windows(
    src_list: list[Any],
    *,
    spatial_tile_cap: tuple[int, int],
    max_tokens: int = 22,
) -> list[Any]:
    h_cap, w_cap = int(spatial_tile_cap[0]), int(spatial_tile_cap[1])
    t_cap = max(12, int(max_tokens))
    wins = []
    for z in src_list:
        if z.shape[2] >= 12 and z.shape[3] >= 12 and z.shape[4] >= 12:
            t_keep = min(t_cap, int(z.shape[2]))
            h_even = min(h_cap, int(z.shape[3])) - (min(h_cap, int(z.shape[3])) % 2)
            w_even = min(w_cap, int(z.shape[4])) - (min(w_cap, int(z.shape[4])) % 2)
            wins.append(z[:, :, :t_keep, :h_even, :w_even].float())
    return wins


def _valid_ctx_tokens(t_len: int, ctx_choices: tuple[int, ...]) -> list[int]:
    from tools.training.evaluate import valid_dit_ctx_tokens

    return valid_dit_ctx_tokens(t_len, ctx_choices)


def _compute_seam_token_weights(
    post_len: int,
    seam_span_cfg: int,
    seam_w: float,
    *,
    device: Any,
) -> tuple[Any, int]:
    import torch

    tok_w = torch.ones((1, 1, int(post_len), 1, 1), device=device, dtype=torch.float32)
    seam_span = max(1, min(int(seam_span_cfg), int(post_len)))
    tok_w[:, :, :seam_span] = float(seam_w)
    if seam_span < int(post_len):
        tok_w = tok_w / tok_w.mean()
    return tok_w, seam_span


def _compute_dit_hf_overshoot_loss(pred_post: Any, target_post: Any) -> Any:
    import torch.nn.functional as F

    gx_h = (pred_post[:, :, :, :, 1:] - pred_post[:, :, :, :, :-1]).abs().mean(dim=(2, 3, 4))
    gx_t = (target_post[:, :, :, :, 1:] - target_post[:, :, :, :, :-1]).abs().mean(dim=(2, 3, 4))
    gy_h = (pred_post[:, :, :, 1:, :] - pred_post[:, :, :, :-1, :]).abs().mean(dim=(2, 3, 4))
    gy_t = (target_post[:, :, :, 1:, :] - target_post[:, :, :, :-1, :]).abs().mean(dim=(2, 3, 4))
    return F.relu(gx_h - gx_t).mean() + F.relu(gy_h - gy_t).mean()


CHECKPOINT_STEP_RE = re.compile(r"^step_(\d+)\.(safetensors|state\.pt)$")
CHECKPOINT_BEST_STEP_RE = re.compile(r"^best_step_(\d+)\.safetensors$")
CHECKPOINT_RETENTION_WINDOW = 2


def _format_eta(seconds: float) -> str:
    secs = max(0, int(round(seconds)))
    mins, rem = divmod(secs, 60)
    hours, mins = divmod(mins, 60)
    if hours > 0:
        return f"{hours}h{mins:02d}m{rem:02d}s"
    if mins > 0:
        return f"{mins}m{rem:02d}s"
    return f"{rem}s"


def _atomic_write_file(path: Path, write_fn: Any) -> None:
    """Write ``path`` atomically via a same-directory temp file and ``os.replace``."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=str(path.parent), prefix=f".{path.name}.", suffix=".tmp")
    os.close(fd)
    tmp_path = Path(tmp_name)
    try:
        write_fn(tmp_path)
        os.replace(str(tmp_path), str(path))
    except BaseException:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def _atomic_write_text(path: Path, text: str) -> None:
    def _writer(tmp_path: Path) -> None:
        with tmp_path.open("w", encoding="utf-8") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())

    _atomic_write_file(path, _writer)


def _atomic_save_safetensors(tensors: dict[str, Any], path: Path, metadata: dict[str, str] | None = None) -> None:
    from safetensors.torch import save_file

    def _writer(tmp_path: Path) -> None:
        save_file(tensors, str(tmp_path), metadata=metadata)

    _atomic_write_file(path, _writer)


def _atomic_torch_save(payload: dict[str, Any], path: Path) -> None:
    import torch

    def _writer(tmp_path: Path) -> None:
        torch.save(payload, str(tmp_path))

    _atomic_write_file(path, _writer)


def _atomic_copy_file(src: Path, dst: Path) -> None:
    def _writer(tmp_path: Path) -> None:
        shutil.copyfile(str(src), str(tmp_path))

    _atomic_write_file(dst, _writer)


def _capture_rng_state() -> dict[str, Any]:
    """Capture Python, NumPy, and PyTorch RNG states using only weights_only-safe primitives and tensors."""
    import numpy as np
    import torch

    py_state = random.getstate()
    np_state = np.random.get_state()
    rng: dict[str, Any] = {
        "python": (int(py_state[0]), [int(x) for x in py_state[1]], py_state[2]),
        "numpy": {
            "bit_generator": str(np_state[0]),
            "keys": [int(x) for x in np_state[1].tolist()],
            "pos": int(np_state[2]),
            "has_gauss": int(np_state[3]),
            "cached_gaussian": float(np_state[4]),
        },
        "torch_cpu": torch.get_rng_state().clone(),
    }
    if torch.cuda.is_available():
        rng["torch_cuda"] = [s.clone() for s in torch.cuda.get_rng_state_all()]
    return rng


def _restore_rng_state(rng: dict[str, Any]) -> None:
    """Restore Python, NumPy, and PyTorch RNG states captured by ``_capture_rng_state``."""
    import numpy as np
    import torch

    if not isinstance(rng, dict):
        return
    py_state = rng.get("python")
    if isinstance(py_state, (list, tuple)) and len(py_state) == 3:
        random.setstate((int(py_state[0]), tuple(int(x) for x in py_state[1]), py_state[2]))
    np_state = rng.get("numpy")
    if isinstance(np_state, dict) and "keys" in np_state:
        np.random.set_state(
            (
                str(np_state["bit_generator"]),
                np.array(np_state["keys"], dtype=np.uint32),
                int(np_state["pos"]),
                int(np_state["has_gauss"]),
                float(np_state["cached_gaussian"]),
            )
        )
    torch_cpu = rng.get("torch_cpu")
    if torch_cpu is not None:
        torch.set_rng_state(torch_cpu.to(device="cpu", dtype=torch.uint8))
    torch_cuda = rng.get("torch_cuda")
    if torch_cuda is not None and torch.cuda.is_available():
        cuda_states = [s.to(device="cpu", dtype=torch.uint8) for s in torch_cuda]
        if len(cuda_states) == torch.cuda.device_count():
            torch.cuda.set_rng_state_all(cuda_states)


def _sanitize_json_value(obj: Any) -> Any:
    """Convert non-finite floats (NaN/Inf) to ``None`` recursively for strict RFC 8259 JSON."""
    if isinstance(obj, float):
        return obj if math.isfinite(obj) else None
    if isinstance(obj, dict):
        return {k: _sanitize_json_value(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_sanitize_json_value(v) for v in obj]
    return obj


def _dit_lora_checkpoints_dir(out_dir: Path, recipe_name: str) -> Path:
    """Return the recipe-scoped DiT LoRA checkpoints directory ``<out_dir>/checkpoints/<recipe_name>``."""
    if not isinstance(recipe_name, str):
        raise ValueError(
            f"Invalid recipe name for checkpoints directory: {recipe_name!r} "
            "(must be a single non-empty path segment without leading/trailing whitespace, separators, colons, or '..')."
        )
    raw_name = recipe_name
    if (
        not raw_name
        or raw_name != raw_name.strip()
        or raw_name in (".", "..")
        or "/" in raw_name
        or "\\" in raw_name
        or ":" in raw_name
        or "\x00" in raw_name
        or PureWindowsPath(raw_name).drive != ""
        or Path(raw_name).parts != (raw_name,)
        or Path(raw_name).name != raw_name
    ):
        raise ValueError(
            f"Invalid recipe name for checkpoints directory: {recipe_name!r} "
            "(must be a single non-empty path segment without leading/trailing whitespace, separators, colons, or '..')."
        )
    try:
        checkpoints_root = (out_dir / "checkpoints").resolve()
    except (OSError, RuntimeError) as exc:
        raise ValueError(
            f"Invalid recipe name for checkpoints directory: {recipe_name!r} "
            f"(failed to resolve checkpoints root: {exc})."
        ) from exc
    scoped_dir = out_dir / "checkpoints" / raw_name
    try:
        is_symlink = scoped_dir.is_symlink()
        resolved_scoped = scoped_dir.resolve()
    except (OSError, RuntimeError) as exc:
        raise ValueError(
            f"Invalid recipe name for checkpoints directory: {recipe_name!r} "
            f"(failed to resolve checkpoints path: {exc})."
        ) from exc
    expected_resolved = checkpoints_root / raw_name
    if is_symlink or os.path.normcase(str(resolved_scoped)) != os.path.normcase(str(expected_resolved)):
        raise ValueError(
            f"Invalid recipe name for checkpoints directory: {recipe_name!r} "
            "(resolved path escapes or redirects within checkpoints root)."
        )
    return scoped_dir


def _clear_stale_checkpoints_dir(checkpoints_dir: Path) -> None:
    """Remove stale step checkpoints, ``latest.json``, ``best.safetensors``, and ``best_step_*.safetensors`` on a fresh run."""
    if not checkpoints_dir.is_dir():
        return
    for entry in checkpoints_dir.iterdir():
        if (
            entry.name in ("latest.json", "best.safetensors")
            or CHECKPOINT_STEP_RE.match(entry.name)
            or CHECKPOINT_BEST_STEP_RE.match(entry.name)
        ):
            try:
                entry.unlink(missing_ok=True)
            except OSError:
                pass


def _verify_best_checkpoint_metadata(path: Path, *, expected_recipe: str, expected_best_step: int) -> bool:
    """Verify ``best.safetensors`` header metadata matches the active recipe and recorded ``best_step``."""
    if not path.is_file():
        return False
    try:
        from safetensors import safe_open

        with safe_open(str(path), framework="pt", device="cpu") as fh:
            meta = fh.metadata() or {}
        return meta.get("recipe") == str(expected_recipe) and meta.get("best_step") == str(int(expected_best_step))
    except Exception:
        return False


def _prune_step_checkpoints(
    checkpoints_dir: Path,
    keep_recent: int = CHECKPOINT_RETENTION_WINDOW,
    *,
    current_step: int | None = None,
    committed_best_step: int | None = None,
) -> list[int]:
    """Retain only the ``keep_recent`` most recent complete step checkpoints while preserving ``best.safetensors``.

    Orphan half-written step files (missing either ``.safetensors`` or ``.state.pt``) and any
    checkpoint with step ``> current_step`` are removed so they cannot consume retention slots
    or delete newly saved checkpoints on re-runs or earlier-step resumes. Obsolete versioned
    ``best_step_*.safetensors`` files are pruned only when ``committed_best_step`` is provided
    or when their step is ahead of ``current_step``.
    """
    step_files: dict[int, dict[str, Path]] = {}
    best_step_files: dict[int, Path] = {}
    if checkpoints_dir.is_dir():
        for entry in checkpoints_dir.iterdir():
            m = CHECKPOINT_STEP_RE.match(entry.name)
            if m:
                step_num = int(m.group(1))
                step_files.setdefault(step_num, {})[m.group(2)] = entry
                continue
            bm = CHECKPOINT_BEST_STEP_RE.match(entry.name)
            if bm:
                best_step_files[int(bm.group(1))] = entry

    eligible_complete: list[int] = []
    for step_num in sorted(step_files.keys()):
        files = step_files[step_num]
        is_complete = "safetensors" in files and "state.pt" in files
        is_future = current_step is not None and step_num > int(current_step)
        if is_complete and not is_future:
            eligible_complete.append(step_num)

    limit = max(1, int(keep_recent))
    keep_set = set(eligible_complete[-limit:])
    if current_step is not None and int(current_step) in eligible_complete:
        keep_set.add(int(current_step))
        while len(keep_set) > limit:
            oldest = min(s for s in keep_set if s != int(current_step))
            keep_set.remove(oldest)

    for step_num, files in step_files.items():
        if step_num not in keep_set:
            for p in files.values():
                try:
                    p.unlink(missing_ok=True)
                except OSError:
                    pass

    for best_step_num, best_path in best_step_files.items():
        is_future_best = current_step is not None and best_step_num > int(current_step)
        is_obsolete_best = committed_best_step is not None and best_step_num != int(committed_best_step)
        if is_future_best or is_obsolete_best:
            try:
                best_path.unlink(missing_ok=True)
            except OSError:
                pass
    return sorted(keep_set)


def _save_dit_lora_checkpoint(
    checkpoints_dir: Path,
    *,
    recipe: TrainingRecipe,
    plan: RuntimePlan,
    target_blocks: list[int],
    target_projs: list[str],
    rank: int,
    alpha: float,
    step: int,
    total_steps: int,
    pair_samples_used: int,
    lora_modules: dict[tuple[int, str], Any],
    opt: Any,
    sched: Any,
    best_step: int | None,
    best_metrics: dict[str, float | None] | None,
    best_score: float | None,
    eval_history: list[dict[str, Any]],
    eval_geometry: dict[str, Any] | None = None,
) -> tuple[Path, Path, list[int]]:
    from tools.training.package import format_comfyui_lora_state_dict

    checkpoints_dir.mkdir(parents=True, exist_ok=True)
    stem = f"step_{int(step):04d}"
    weights_path = checkpoints_dir / f"{stem}.safetensors"
    state_path = checkpoints_dir / f"{stem}.state.pt"

    lora_sd = format_comfyui_lora_state_dict(
        {k: (m.lora_down.weight, m.lora_up.weight, m.alpha) for k, m in lora_modules.items()},
        dtype="float32",
    )
    metadata = {
        "architecture": str(recipe.model.get("architecture", "MiniMaxH3Model")),
        "recipe": recipe.name,
        "rank": str(rank),
        "blocks": ",".join(map(str, target_blocks)),
        "step": str(step),
        "total_steps": str(total_steps),
        "environment": plan.environment,
    }
    _atomic_save_safetensors(lora_sd, weights_path, metadata=metadata)

    state_payload: dict[str, Any] = {
        "format": "h3_dit_lora_checkpoint_v1",
        "recipe_name": recipe.name,
        "target_blocks": [int(b) for b in target_blocks],
        "target_projections": [str(p) for p in target_projs],
        "lora_rank": int(rank),
        "lora_alpha": float(alpha),
        "step": int(step),
        "total_steps": int(total_steps),
        "pair_samples_used": int(pair_samples_used),
        "optimizer_state_dict": opt.state_dict(),
        "scheduler_state_dict": sched.state_dict(),
        "rng_state": _capture_rng_state(),
        "best_step": int(best_step) if best_step is not None else None,
        "best_metrics": dict(best_metrics) if best_metrics is not None else None,
        "best_score": float(best_score) if (best_score is not None and math.isfinite(float(best_score))) else None,
        "eval_history": list(eval_history),
        "eval_geometry": dict(eval_geometry) if eval_geometry is not None else None,
        "weights_file": weights_path.name,
    }
    _atomic_torch_save(state_payload, state_path)

    latest_payload = {
        "step": int(step),
        "weights": weights_path.name,
        "state": state_path.name,
    }
    _atomic_write_text(checkpoints_dir / "latest.json", json.dumps(latest_payload, indent=2) + "\n")
    kept_steps = _prune_step_checkpoints(
        checkpoints_dir,
        keep_recent=CHECKPOINT_RETENTION_WINDOW,
        current_step=int(step),
        committed_best_step=int(best_step) if best_step is not None else None,
    )
    return weights_path, state_path, kept_steps


def _resolve_resume_checkpoint(
    resume_arg: str,
    checkpoints_dir: Path,
    *,
    legacy_checkpoints_dir: Path | None = None,
) -> tuple[Path, Path]:
    """Resolve ``--resume`` ('latest', directory, .state.pt, or .safetensors) to ``(weights_path, state_path)``."""
    raw = str(resume_arg).strip()
    if not raw:
        raise ValueError("--resume value must be non-empty")

    def _latest_in_dir(cdir: Path) -> tuple[Path, Path]:
        latest_json = cdir / "latest.json"
        if latest_json.is_file():
            try:
                meta = json.loads(latest_json.read_text(encoding="utf-8"))
                w_path = cdir / str(meta["weights"])
                s_path = cdir / str(meta["state"])
                if w_path.is_file() and s_path.is_file():
                    return w_path, s_path
            except Exception:
                pass
        if not cdir.is_dir():
            raise FileNotFoundError(f"No checkpoints directory found at {cdir}")
        complete: list[tuple[int, Path, Path]] = []
        for entry in cdir.iterdir():
            m = CHECKPOINT_STEP_RE.match(entry.name)
            if m and m.group(2) == "state.pt":
                step_num = int(m.group(1))
                w_cand = cdir / f"step_{m.group(1)}.safetensors"
                if w_cand.is_file():
                    complete.append((step_num, w_cand, entry))
        if not complete:
            raise FileNotFoundError(f"No complete resumable checkpoints found in {cdir}")
        complete.sort(key=lambda item: item[0])
        _, w_path, s_path = complete[-1]
        return w_path, s_path

    if raw == "latest":
        try:
            return _latest_in_dir(checkpoints_dir)
        except FileNotFoundError as scoped_exc:
            if (
                legacy_checkpoints_dir is not None
                and legacy_checkpoints_dir.resolve() != checkpoints_dir.resolve()
            ):
                try:
                    return _latest_in_dir(legacy_checkpoints_dir)
                except FileNotFoundError:
                    pass
            raise scoped_exc

    p = Path(raw)
    if p.is_dir():
        return _latest_in_dir(p)
    if p.name.endswith(".state.pt"):
        if not p.is_file():
            raise FileNotFoundError(f"Resume checkpoint state file not found: {p}")
        w_path = p.with_name(p.name[: -len(".state.pt")] + ".safetensors")
        if not w_path.is_file():
            raise FileNotFoundError(f"Matching LoRA weights file not found for {p}: expected {w_path}")
        return w_path, p
    if p.suffix == ".safetensors":
        if not p.is_file():
            raise FileNotFoundError(f"Resume checkpoint weights file not found: {p}")
        s_path = p.with_name(p.stem + ".state.pt")
        if not s_path.is_file():
            raise FileNotFoundError(f"Matching checkpoint state file not found for {p}: expected {s_path}")
        return p, s_path
    raise ValueError(
        f"Unsupported --resume path {resume_arg!r}: expected 'latest', a checkpoints directory, "
        "a '.state.pt' file, or a '.safetensors' checkpoint file."
    )


def _load_dit_lora_checkpoint(
    weights_path: Path,
    state_path: Path,
    *,
    recipe: TrainingRecipe,
    target_blocks: list[int],
    target_projs: list[str],
    rank: int,
    alpha: float | None = None,
    expected_projection_dims: dict[str, tuple[int, int]] | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Safely load and validate a DiT LoRA checkpoint using ``weights_only=True``."""
    import torch
    from safetensors.torch import load_file

    from tools.training.package import validate_comfyui_lora_keys

    state = torch.load(str(state_path), map_location="cpu", weights_only=True)
    if not isinstance(state, dict) or state.get("format") != "h3_dit_lora_checkpoint_v1":
        raise ValueError(f"Invalid or unsupported DiT LoRA checkpoint state file: {state_path}")

    ckpt_recipe = str(state.get("recipe_name") or "")
    if ckpt_recipe != recipe.name:
        raise ValueError(
            f"Checkpoint recipe mismatch: checkpoint has recipe={ckpt_recipe!r}, current recipe is {recipe.name!r}"
        )
    ckpt_blocks = [int(b) for b in (state.get("target_blocks") or [])]
    if ckpt_blocks != [int(b) for b in target_blocks]:
        raise ValueError(
            f"Checkpoint target_blocks mismatch: checkpoint has {ckpt_blocks}, recipe has {list(target_blocks)}"
        )
    ckpt_projs = [str(p) for p in (state.get("target_projections") or [])]
    if ckpt_projs != [str(p) for p in target_projs]:
        raise ValueError(
            f"Checkpoint target_projections mismatch: checkpoint has {ckpt_projs}, recipe has {list(target_projs)}"
        )
    ckpt_rank = int(state.get("lora_rank", 0))
    if ckpt_rank != int(rank):
        raise ValueError(f"Checkpoint lora_rank mismatch: checkpoint has {ckpt_rank}, recipe has {rank}")
    expected_alpha = float(recipe.model.get("lora_alpha", rank)) if alpha is None else float(alpha)
    raw_ckpt_alpha = state.get("lora_alpha")
    try:
        ckpt_alpha = float(raw_ckpt_alpha) if raw_ckpt_alpha is not None else float("nan")
    except (TypeError, ValueError):
        ckpt_alpha = float("nan")
    if not (
        math.isfinite(ckpt_alpha)
        and math.isfinite(expected_alpha)
        and math.isclose(ckpt_alpha, expected_alpha, rel_tol=1e-6, abs_tol=1e-9)
    ):
        raise ValueError(
            f"Checkpoint lora_alpha mismatch: checkpoint has {raw_ckpt_alpha!r}, recipe has {expected_alpha}"
        )

    lora_sd = load_file(str(weights_path), device="cpu")
    validate_comfyui_lora_keys(
        lora_sd,
        expected_blocks=target_blocks,
        expected_projections=target_projs,
        expected_rank=rank,
        expected_alpha=expected_alpha,
        expected_projection_dims=expected_projection_dims,
    )
    return lora_sd, state


@functools.lru_cache(maxsize=1)
def _get_lora_linear_sidecar_cls() -> type:
    import torch
    import torch.nn as nn

    from tools.training.h3_standalone_models import _call_linear_safe

    class _LoRALinearSidecar(nn.Module):
        def __init__(self, base: nn.Linear, rank: int, alpha: float):
            super().__init__()
            self.base = base
            self.rank = int(rank)
            self.alpha = float(alpha)
            self.scale = self.alpha / max(1, self.rank)
            self.lora_down = nn.Linear(base.in_features, self.rank, bias=False, dtype=torch.float32)
            self.lora_up = nn.Linear(self.rank, base.out_features, bias=False, dtype=torch.float32)
            nn.init.kaiming_uniform_(self.lora_down.weight, a=math.sqrt(5))
            nn.init.zeros_(self.lora_up.weight)
            self.enabled = True

        def forward(self, x: torch.Tensor) -> torch.Tensor:
            base_out = _call_linear_safe(self.base, x)
            if not self.enabled:
                return base_out
            return base_out + (self.lora_up(self.lora_down(x.float())) * self.scale).to(base_out.dtype)

    return _LoRALinearSidecar


def train_dit_lora(
    recipe: TrainingRecipe,
    plan: RuntimePlan,
    dataset_path: str | Path,
    out_dir: Path,
    *,
    calibrator_path: str | Path | None = None,
    checkpoint_every: int | None = None,
    eval_every: int | None = None,
    resume: str | None = None,
) -> tuple[Path, dict[str, Any]]:
    legacy_checkpoints_dir = out_dir / "checkpoints"
    checkpoints_dir = _dit_lora_checkpoints_dir(out_dir, recipe.name)
    best_ckpt_path = checkpoints_dir / "best.safetensors"

    import torch
    import torch.nn as nn
    import torch.nn.functional as F

    from tools.training.evaluate import (
        DIT_LORA_EULER_METRIC_KEYS,
        evaluate_dit_lora_windows,
        prepare_dit_eval_items,
    )
    from tools.training.h3_standalone_models import load_dit_from_runtime_plan
    from tools.training.package import format_comfyui_lora_state_dict

    _LoRALinearSidecar = _get_lora_linear_sidecar_cls()

    device = torch.device(plan.device)
    t0 = time.time()
    train_clips, test_clips, train_pairs, test_pairs, dataset_summary = _load_dataset_splits(dataset_path, recipe=recipe)
    dit_ckpt = _download_checkpoint(recipe.base_checkpoints["dit"], plan.hf_cache_dir)

    gc.collect()
    if torch.cuda.is_available():
        torch.cuda.empty_cache()

    mdl = recipe.model
    tr = recipe.training
    ev = recipe.evaluation

    target_blocks = [int(b) for b in mdl["target_blocks"]]
    target_projs = [str(p) for p in mdl["target_projections"]]
    rank = int(mdl["lora_rank"])
    alpha = float(mdl.get("lora_alpha", rank))
    grad_from_block = min(target_blocks)
    dit = load_dit_from_runtime_plan(dit_ckpt, plan, grad_from_block=grad_from_block)

    lora_modules: dict[tuple[int, str], _LoRALinearSidecar] = {}
    trainable_params: list[nn.Parameter] = []
    for b_idx in target_blocks:
        attn = dit.blocks[b_idx].attn
        for proj_name in target_projs:
            orig_lin = getattr(attn, proj_name)
            orig_lin.requires_grad_(False)
            wrapped = _LoRALinearSidecar(orig_lin, rank=rank, alpha=alpha)
            wrapped.lora_down.to(device)
            wrapped.lora_up.to(device)
            setattr(attn, proj_name, wrapped)
            lora_modules[(b_idx, proj_name)] = wrapped
            trainable_params.extend([wrapped.lora_down.weight, wrapped.lora_up.weight])

    h_cap, w_cap = int(plan.spatial_tile_cap[0]), int(plan.spatial_tile_cap[1])
    seam_span_cfg = int(tr.get("seam_span_tokens", 4))
    max_tokens = int(recipe.dataset.get("max_tokens", 22))

    from tools.training.dataset import is_partial_patch_clip, is_partial_patch_pair

    def _prep_windows(src_clips: list[dict[str, Any]]) -> list[dict[str, Any]]:
        wins = []
        for c in src_clips:
            if is_partial_patch_clip(c):
                continue
            prepped = _prep_dit_windows(
                [c["video"]],
                spatial_tile_cap=plan.spatial_tile_cap,
                max_tokens=max_tokens,
            )
            if prepped:
                wins.append({"video": prepped[0], "rating": int(c.get("rating") or 0)})
        return wins

    def _prep_pairs(src_pairs: list[dict[str, Any]]) -> list[dict[str, Any]]:
        out_pairs = []
        for p in src_pairs:
            if not p.get("lineage_verified", True) or is_partial_patch_pair(p):
                continue
            z = p["curr_window"]
            c_tok = int(p.get("ctx_tok", 0))
            if c_tok >= 2 and int(z.shape[2]) > c_tok and int(z.shape[3]) >= 12 and int(z.shape[4]) >= 12:
                h_even = min(h_cap, int(z.shape[3])) - (min(h_cap, int(z.shape[3])) % 2)
                w_even = min(w_cap, int(z.shape[4])) - (min(w_cap, int(z.shape[4])) % 2)
                t_cap = min(int(z.shape[2]), max(12, max_tokens, c_tok + seam_span_cfg + 1))
                out_pairs.append(
                    {
                        "video": z[:, :, :t_cap, :h_even, :w_even].float(),
                        "ctx_tok": c_tok,
                        "rating": int(p.get("rating") or 0),
                    }
                )
        return out_pairs

    train_wins = _prep_windows(train_clips)
    verified_train_pairs = _prep_pairs(train_pairs)
    verified_test_pairs = _prep_pairs(test_pairs)
    if not train_wins and not verified_train_pairs:
        raise ValueError("No eligible training windows or verified continuation_pairs found for dit_lora.")

    win_weights, win_weighted = _compute_sample_weights(train_wins, tr)
    pair_weights, pair_weighted = _compute_sample_weights(verified_train_pairs, tr)
    rating_weighting_enabled = bool(win_weighted or pair_weighted)
    pair_prob = min(1.0, max(0.0, float(tr.get("continuation_pair_prob", 0.5))))

    ctx_choices = tuple(int(c) for c in tr.get("ctx_tokens", (7, 12)))
    sigmas_eval = tuple(float(s) for s in ev.get("eval_sigmas", (0.30, 0.55, 0.75)))
    euler_sigmas = tuple(float(s) for s in ev.get("euler_sigmas", ()))
    use_16gb_cap = is_low_vram_plan(plan)
    max_eval = int(ev.get("max_eval_windows_16gb", 6) if use_16gb_cap else ev.get("max_eval_windows", 8))

    eval_items = prepare_dit_eval_items(
        [c["video"] for c in test_clips if not is_partial_patch_clip(c)],
        test_pairs,
        spatial_tile_cap=plan.spatial_tile_cap,
        max_tokens=max_tokens,
        seam_span_tokens=seam_span_cfg,
        max_eval_windows=max_eval,
    )
    val_eval_windows = len(eval_items)
    eval_geometry: dict[str, Any] = {
        "spatial_tile_cap": [int(h_cap), int(w_cap)],
        "max_tokens": int(max_tokens),
        "max_eval_windows": int(max_eval),
        "val_eval_windows": int(val_eval_windows),
        "eval_sigmas": [float(s) for s in sigmas_eval],
        "euler_sigmas": [float(s) for s in euler_sigmas],
        "ctx_tokens": [int(c) for c in ctx_choices],
    }

    def _eval(enable_lora: bool) -> dict[str, float | None]:
        for m in lora_modules.values():
            m.enabled = enable_lora
        if not eval_items:
            return {
                "val_rf_velocity_mse": None,
                "val_post_seam_x0_mse": None,
                "val_cross_seam_velocity_l1": None,
            }
        return evaluate_dit_lora_windows(
            dit,
            eval_items,
            ctx_choices=ctx_choices,
            eval_sigmas=sigmas_eval,
            euler_sigmas=euler_sigmas,
            device=device,
        )

    before = _eval(enable_lora=False)
    for m in lora_modules.values():
        m.enabled = True

    total_steps = int(tr.get("steps_16gb", 56) if use_16gb_cap else tr.get("steps", 72))
    opt = torch.optim.AdamW(
        trainable_params,
        lr=float(tr.get("learning_rate", 1.6e-4)),
        weight_decay=float(tr.get("weight_decay", 1e-3)),
    )
    sched = torch.optim.lr_scheduler.CosineAnnealingLR(
        opt,
        T_max=total_steps,
        eta_min=float(tr.get("min_learning_rate", 2e-5)),
    )
    projector = _load_frozen_projector(calibrator_path, device)

    w_vel = float(tr.get("velocity_loss_weight", 0.35))
    w_photo = float(tr.get("photometric_loss_weight", 0.25))
    w_hf = float(tr.get("hf_overshoot_weight", 0.0))
    seam_w = float(tr.get("seam_token_weight", 2.0))

    resolved_ckpt_every = int(
        checkpoint_every if checkpoint_every is not None else tr.get("checkpoint_every", 16)
    )
    resolved_eval_every = int(
        eval_every if eval_every is not None else ev.get("eval_every", 16)
    )
    if resolved_ckpt_every < 0:
        raise ValueError(f"checkpoint_every must be >= 0, got {resolved_ckpt_every}")
    if resolved_eval_every < 0:
        raise ValueError(f"eval_every must be >= 0, got {resolved_eval_every}")

    lora_export_metadata = {
        "architecture": str(mdl.get("architecture", "MiniMaxH3Model")),
        "recipe": recipe.name,
        "rank": str(rank),
        "blocks": ",".join(map(str, target_blocks)),
        "objective": str(tr.get("objective", "")),
        "environment": plan.environment,
    }
    export_dtype = str(mdl.get("export_dtype", "float16"))

    pair_samples_used = 0
    start_step = 1
    resumed_from: str | None = None
    resumed_step: int | None = None
    best_step: int | None = None
    best_metrics: dict[str, float | None] | None = None
    best_score: float | None = None
    eval_history: list[dict[str, Any]] = []
    saved_steps: list[int] = []
    eval_geom_matches = True

    if resume is None:
        _clear_stale_checkpoints_dir(checkpoints_dir)
    else:
        w_path, s_path = _resolve_resume_checkpoint(
            resume,
            checkpoints_dir,
            legacy_checkpoints_dir=legacy_checkpoints_dir,
        )
        live_projection_dims = {
            proj_name: (int(mod.lora_down.in_features), int(mod.lora_up.out_features))
            for (_, proj_name), mod in lora_modules.items()
        }
        loaded_lora_sd, ckpt_state = _load_dit_lora_checkpoint(
            w_path,
            s_path,
            recipe=recipe,
            target_blocks=target_blocks,
            target_projs=target_projs,
            rank=rank,
            alpha=alpha,
            expected_projection_dims=live_projection_dims,
        )
        resumed_step = int(ckpt_state.get("step", 0))
        if resumed_step > total_steps:
            raise ValueError(
                f"Cannot resume checkpoint at step {resumed_step} because total_steps={total_steps} is smaller "
                "(checkpoint is ahead of the active schedule; increase steps or match the original GPU tier)."
            )
        with torch.no_grad():
            for (b_idx, proj_name), mod in lora_modules.items():
                prefix = f"diffusion_model.blocks.{int(b_idx)}.attn.{proj_name}"
                mod.lora_down.weight.copy_(
                    loaded_lora_sd[f"{prefix}.lora_down.weight"].to(device=device, dtype=mod.lora_down.weight.dtype)
                )
                mod.lora_up.weight.copy_(
                    loaded_lora_sd[f"{prefix}.lora_up.weight"].to(device=device, dtype=mod.lora_up.weight.dtype)
                )
        opt.load_state_dict(ckpt_state["optimizer_state_dict"])
        sched.load_state_dict(ckpt_state["scheduler_state_dict"])
        if int(getattr(sched, "T_max", total_steps)) != total_steps:
            sched.T_max = int(total_steps)
            last_epoch = int(getattr(sched, "last_epoch", resumed_step))
            eta_min = float(getattr(sched, "eta_min", 0.0))
            t_max = max(1, int(sched.T_max))
            realigned_lrs: list[float] = []
            for group, base_lr in zip(opt.param_groups, sched.base_lrs):
                lr = eta_min + (float(base_lr) - eta_min) * (1.0 + math.cos(math.pi * last_epoch / t_max)) / 2.0
                group["lr"] = lr
                realigned_lrs.append(lr)
            sched._last_lr = realigned_lrs
        pair_samples_used = int(ckpt_state.get("pair_samples_used", 0))
        start_step = resumed_step + 1
        resumed_from = str(s_path)
        if isinstance(ckpt_state.get("eval_history"), list):
            eval_history = [
                entry
                for entry in ckpt_state["eval_history"]
                if isinstance(entry, dict) and int(entry.get("step", 0)) <= resumed_step
            ]
        ckpt_eval_geom = ckpt_state.get("eval_geometry")
        if isinstance(ckpt_eval_geom, dict) and ckpt_eval_geom != eval_geometry:
            eval_geom_matches = False
            eval_history = []
            print(
                f"[dit_lora] warning: eval geometry changed on resume "
                f"(checkpoint={ckpt_eval_geom} != current={eval_geometry}); "
                "discarding prior best checkpoint metrics and eval history",
                file=sys.stderr,
                flush=True,
            )
        ckpt_best_step = ckpt_state.get("best_step")
        ckpt_best_metrics = ckpt_state.get("best_metrics")
        ckpt_best_score = ckpt_state.get("best_score")
        best_restored = False
        if (
            eval_geom_matches
            and val_eval_windows > 0
            and ckpt_best_step is not None
            and int(ckpt_best_step) <= resumed_step
            and isinstance(ckpt_best_metrics, dict)
            and ckpt_best_score is not None
            and math.isfinite(float(ckpt_best_score))
        ):
            restored_passed, restored_reasons, restored_score = _gates._check_dit_lora_regression(
                before,
                dict(ckpt_best_metrics),
            )
            if not restored_passed or not math.isfinite(restored_score):
                print(
                    f"[dit_lora] warning: discarding restored best checkpoint at step {int(ckpt_best_step)} "
                    f"after revalidation against current gate rules: {'; '.join(restored_reasons) or 'invalid score'}",
                    file=sys.stderr,
                    flush=True,
                )
            else:
                best_step_int = int(ckpt_best_step)
                restored_best_src: Path | None = None
                for cand_best in (
                    w_path.parent / f"best_step_{best_step_int:04d}.safetensors",
                    w_path.parent / "best.safetensors",
                ):
                    if _verify_best_checkpoint_metadata(
                        cand_best,
                        expected_recipe=recipe.name,
                        expected_best_step=best_step_int,
                    ):
                        restored_best_src = cand_best
                        break
                if restored_best_src is not None:
                    dst_best_step_path = checkpoints_dir / f"best_step_{best_step_int:04d}.safetensors"
                    if restored_best_src.resolve() != best_ckpt_path.resolve():
                        _atomic_copy_file(restored_best_src, best_ckpt_path)
                    if restored_best_src.resolve() != dst_best_step_path.resolve():
                        _atomic_copy_file(restored_best_src, dst_best_step_path)
                    best_step = best_step_int
                    best_metrics = dict(ckpt_best_metrics)
                    best_score = float(restored_score)
                    best_restored = True
        if not best_restored:
            best_step = None
            best_metrics = None
            best_score = None
            try:
                best_ckpt_path.unlink(missing_ok=True)
            except OSError:
                pass
        saved_steps = _prune_step_checkpoints(
            checkpoints_dir,
            keep_recent=CHECKPOINT_RETENTION_WINDOW,
            current_step=resumed_step,
            committed_best_step=best_step,
        )
        latest_json = checkpoints_dir / "latest.json"
        if (
            w_path.parent.resolve() == checkpoints_dir.resolve()
            and s_path.parent.resolve() == checkpoints_dir.resolve()
            and w_path.is_file()
            and s_path.is_file()
        ):
            latest_payload = {
                "step": int(resumed_step),
                "weights": w_path.name,
                "state": s_path.name,
            }
            _atomic_write_text(latest_json, json.dumps(latest_payload, indent=2) + "\n")
        elif latest_json.is_file():
            remove_stale_latest = False
            try:
                meta = json.loads(latest_json.read_text(encoding="utf-8"))
                if not isinstance(meta, dict):
                    remove_stale_latest = True
                else:
                    meta_w = meta.get("weights")
                    meta_s = meta.get("state")
                    meta_step = meta.get("step")
                    if (
                        not isinstance(meta_w, str)
                        or not isinstance(meta_s, str)
                        or not (checkpoints_dir / meta_w).is_file()
                        or not (checkpoints_dir / meta_s).is_file()
                        or meta_step is None
                        or isinstance(meta_step, bool)
                        or int(meta_step) > resumed_step
                    ):
                        remove_stale_latest = True
            except Exception:
                remove_stale_latest = True
            if remove_stale_latest:
                try:
                    latest_json.unlink(missing_ok=True)
                except OSError:
                    pass
        _restore_rng_state(ckpt_state.get("rng_state") or {})
        print(
            f"[dit_lora] resumed from {s_path} at step {resumed_step}/{total_steps} "
            f"(continuing from step {start_step})",
            file=sys.stderr,
            flush=True,
        )

    def _eval_with_export_dtype(lora_sd: dict[str, torch.Tensor]) -> dict[str, float | None]:
        saved_weights: list[tuple[Any, torch.Tensor, torch.Tensor]] = []
        with torch.no_grad():
            for (b_idx, proj_name), mod in lora_modules.items():
                prefix = f"diffusion_model.blocks.{int(b_idx)}.attn.{proj_name}"
                saved_weights.append((mod, mod.lora_down.weight.detach().clone(), mod.lora_up.weight.detach().clone()))
                mod.lora_down.weight.copy_(
                    lora_sd[f"{prefix}.lora_down.weight"].to(device=device, dtype=mod.lora_down.weight.dtype)
                )
                mod.lora_up.weight.copy_(
                    lora_sd[f"{prefix}.lora_up.weight"].to(device=device, dtype=mod.lora_up.weight.dtype)
                )
        try:
            return _eval(enable_lora=True)
        finally:
            with torch.no_grad():
                for mod, orig_down, orig_up in saved_weights:
                    mod.lora_down.weight.copy_(orig_down)
                    mod.lora_up.weight.copy_(orig_up)

    def _run_validation_snapshot(step_num: int) -> dict[str, float | None]:
        nonlocal best_step, best_metrics, best_score
        snap_sd = format_comfyui_lora_state_dict(
            {k: (m.lora_down.weight, m.lora_up.weight, m.alpha) for k, m in lora_modules.items()},
            dtype=export_dtype,
        )
        val_metrics = _eval_with_export_dtype(snap_sd)
        for m in lora_modules.values():
            m.enabled = True
        if val_eval_windows <= 0:
            passed = False
            reasons = ["no held-out validation windows available to evaluate"]
            score = float("inf")
        else:
            passed, reasons, score = _check_dit_lora_regression(before, val_metrics)
        is_new_best = False
        if (
            passed
            and math.isfinite(score)
            and (best_score is None or not math.isfinite(best_score) or score < best_score)
        ):
            best_score = score
            best_step = int(step_num)
            best_metrics = dict(val_metrics)
            best_step_path = checkpoints_dir / f"best_step_{int(step_num):04d}.safetensors"
            _atomic_save_safetensors(
                snap_sd,
                best_step_path,
                metadata={**lora_export_metadata, "best_step": str(step_num)},
            )
            _atomic_copy_file(best_step_path, best_ckpt_path)
            is_new_best = True
        eval_history.append(
            {
                "step": int(step_num),
                "metrics": _sanitize_json_value(dict(val_metrics)),
                "passed_regression_gate": bool(passed),
                "reasons": list(reasons),
                "score": round(score, 6) if math.isfinite(score) else None,
                "is_best": bool(is_new_best),
            }
        )
        status_tag = (
            "NO_VAL"
            if val_eval_windows <= 0
            else ("NEW_BEST" if is_new_best else ("OK" if passed else "REGRESSED"))
        )

        def _fmt_metric(v: float | None) -> str:
            return "n/a" if v is None else f"{v:.5f}"

        euler_log_fields = (
            ("val_euler_x0_mse", "euler_x0_mse"),
            ("val_euler_cross_seam_velocity_l1", "euler_vel_l1"),
            ("val_euler_hf_grad_ratio", "euler_hf_ratio"),
        )
        euler_parts = [
            f" {label}={_fmt_metric(val_metrics.get(key))}"
            for key, label in euler_log_fields
            if key in val_metrics
        ]
        print(
            f"[dit_lora] eval step {step_num}/{total_steps} [{status_tag}] "
            f"x0_mse={_fmt_metric(val_metrics.get('val_post_seam_x0_mse'))} "
            f"vel_l1={_fmt_metric(val_metrics.get('val_cross_seam_velocity_l1'))} "
            f"rf_mse={_fmt_metric(val_metrics.get('val_rf_velocity_mse'))}"
            f"{''.join(euler_parts)}",
            file=sys.stderr,
            flush=True,
        )
        return val_metrics

    last_eval_step = int(eval_history[-1]["step"]) if (eval_history and eval_geom_matches) else 0
    final_eval: dict[str, float | None] | None = (
        dict(eval_history[-1]["metrics"]) if (eval_history and eval_geom_matches and last_eval_step == total_steps) else None
    )
    steps_done_this_run = 0
    run_step_elapsed = 0.0

    for step in range(start_step, total_steps + 1):
        step_t0 = time.monotonic()
        opt.zero_grad()
        use_pair = bool(verified_train_pairs) and (not train_wins or random.random() < pair_prob)
        if use_pair:
            p_item = _sample_one(verified_train_pairs, pair_weights, pair_weighted)
            z0 = p_item["video"].to(device)
            t_len, h_l, w_l = int(z0.shape[2]), int(z0.shape[3]), int(z0.shape[4])
            c_tok = max(1, min(int(p_item["ctx_tok"]), t_len - 1))
            pair_samples_used += 1
        else:
            w_item = _sample_one(train_wins, win_weights, win_weighted)
            z0 = w_item["video"].to(device)
            t_len, h_l, w_l = int(z0.shape[2]), int(z0.shape[3]), int(z0.shape[4])
            c_tok = random.choice(_valid_ctx_tokens(t_len, ctx_choices))
        mask = torch.ones((1, 1, t_len, h_l, w_l), device=device)
        mask[:, :, :c_tok] = 0.0

        sv = random.uniform(float(tr.get("sigma_min", 0.20)), float(tr.get("sigma_max", 0.80)))
        eps = torch.randn_like(z0)
        z_noisy = z0.clone()
        z_noisy[:, :, c_tok:] = (1.0 - sv) * z0[:, :, c_tok:] + sv * eps[:, :, c_tok:]

        v_pred = dit.forward_video_continuation(z_noisy, sv, mask)
        v_target = eps - z0

        tok_w, seam_span = _compute_seam_token_weights(t_len - c_tok, seam_span_cfg, seam_w, device=device)

        l_rf = (((v_pred[:, :, c_tok:] - v_target[:, :, c_tok:]) ** 2) * tok_w).mean()
        x0_hat = z_noisy.clone()
        x0_hat[:, :, c_tok:] = z_noisy[:, :, c_tok:] - sv * v_pred[:, :, c_tok:]

        vel_hat = x0_hat[:, :, c_tok : c_tok + seam_span] - x0_hat[:, :, c_tok - 1 : c_tok + seam_span - 1]
        vel_true = z0[:, :, c_tok : c_tok + seam_span] - z0[:, :, c_tok - 1 : c_tok + seam_span - 1]
        l_vel = F.l1_loss(vel_hat, vel_true)

        rgb_hat = projector.project_srgb01(x0_hat[:, :, c_tok - 1 : c_tok + seam_span], abs_offset=c_tok - 1, linear_only=True)
        rgb_true = projector.project_srgb01(z0[:, :, c_tok - 1 : c_tok + seam_span], abs_offset=c_tok - 1, linear_only=True)
        l_photo = F.l1_loss(rgb_hat[:, :, 1:] - rgb_hat[:, :, :-1], rgb_true[:, :, 1:] - rgb_true[:, :, :-1])

        loss = l_rf + w_vel * l_vel + w_photo * l_photo
        l_hf_val: float | None = None
        if w_hf > 0.0:
            l_hf = _compute_dit_hf_overshoot_loss(x0_hat[:, :, c_tok:], z0[:, :, c_tok:])
            loss = loss + w_hf * l_hf
            l_hf_val = float(l_hf.item())

        step_lr = float(opt.param_groups[0]["lr"])
        loss.backward()
        torch.nn.utils.clip_grad_norm_(trainable_params, float(tr.get("grad_clip_norm", 1.0)))
        opt.step()
        sched.step()

        step_dt = max(0.0, time.monotonic() - step_t0)
        steps_done_this_run += 1
        run_step_elapsed += step_dt
        avg_step_sec = run_step_elapsed / steps_done_this_run
        eta_sec = avg_step_sec * max(0, total_steps - step)
        hf_part = f" hf={l_hf_val:.5f}" if l_hf_val is not None else ""
        print(
            f"[dit_lora] step {step}/{total_steps} "
            f"loss={float(loss.item()):.5f} rf={float(l_rf.item()):.5f} "
            f"vel={float(l_vel.item()):.5f} photo={float(l_photo.item()):.5f}{hf_part} "
            f"lr={step_lr:.2e} dt={step_dt:.2f}s eta={_format_eta(eta_sec)}",
            file=sys.stderr,
            flush=True,
        )

        if resolved_eval_every > 0 and step % resolved_eval_every == 0:
            final_eval = _run_validation_snapshot(step)
            last_eval_step = step

        if resolved_ckpt_every > 0 and step % resolved_ckpt_every == 0:
            _, _, saved_steps = _save_dit_lora_checkpoint(
                checkpoints_dir,
                recipe=recipe,
                plan=plan,
                target_blocks=target_blocks,
                target_projs=target_projs,
                rank=rank,
                alpha=alpha,
                step=step,
                total_steps=total_steps,
                pair_samples_used=pair_samples_used,
                lora_modules=lora_modules,
                opt=opt,
                sched=sched,
                best_step=best_step,
                best_metrics=best_metrics,
                best_score=best_score,
                eval_history=eval_history,
                eval_geometry=eval_geometry,
            )

    if last_eval_step != total_steps or final_eval is None:
        final_eval = _run_validation_snapshot(total_steps)
        last_eval_step = total_steps
    out_path = out_dir / recipe.artifact_filename
    out_path.parent.mkdir(parents=True, exist_ok=True)
    if best_step is not None and best_metrics is not None and best_ckpt_path.is_file():
        _atomic_copy_file(best_ckpt_path, out_path)
        after = dict(best_metrics)
        exported_source = "best"
    else:
        lora_sd = format_comfyui_lora_state_dict(
            {k: (m.lora_down.weight, m.lora_up.weight, m.alpha) for k, m in lora_modules.items()},
            dtype=export_dtype,
        )
        _atomic_save_safetensors(lora_sd, out_path, metadata=lora_export_metadata)
        after = dict(final_eval)
        exported_source = "final"

    checkpoint_summary = {
        "checkpoints_dir": str(checkpoints_dir),
        "checkpoint_every": resolved_ckpt_every,
        "eval_every": resolved_eval_every,
        "resumed_from": resumed_from,
        "resumed_step": resumed_step,
        "completed_step": total_steps,
        "total_steps": total_steps,
        "saved_steps": saved_steps,
        "best_step": best_step,
        "best_checkpoint": str(best_ckpt_path) if (best_step is not None and best_ckpt_path.is_file()) else None,
        "exported_source": exported_source,
        "eval_history": eval_history,
    }
    metrics = {
        "elapsed_sec": round(time.time() - t0, 2),
        "val_eval_windows": int(val_eval_windows),
        "val_rf_velocity_mse_before": before["val_rf_velocity_mse"],
        "val_rf_velocity_mse_after": after["val_rf_velocity_mse"],
        "val_post_seam_x0_mse_before": before["val_post_seam_x0_mse"],
        "val_post_seam_x0_mse_after": after["val_post_seam_x0_mse"],
        "val_cross_seam_velocity_l1_before": before["val_cross_seam_velocity_l1"],
        "val_cross_seam_velocity_l1_after": after["val_cross_seam_velocity_l1"],
        "train_continuation_pairs": len(verified_train_pairs),
        "test_continuation_pairs": len(verified_test_pairs),
        "continuation_pair_samples_used": pair_samples_used,
        "rating_weighting_enabled": rating_weighting_enabled,
        "_dataset_summary": dataset_summary,
        "_checkpoint_summary": checkpoint_summary,
    }
    for euler_key in DIT_LORA_EULER_METRIC_KEYS:
        if euler_key in before and euler_key in after:
            metrics[f"{euler_key}_before"] = before[euler_key]
            metrics[f"{euler_key}_after"] = after[euler_key]
    return out_path, metrics


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Train a MiniMax H3 continuity weight from a YAML recipe.")
    parser.add_argument("--config", required=True, help="Path to YAML recipe in configs/training/")
    parser.add_argument(
        "--dataset",
        help="Path to an h3c-dataset-v1 bundle, parent dir of bundles, .pt bundle, or raw sequences (required unless --dry-run)",
    )
    parser.add_argument("--output-dir", help="Override runtime.output_dir")
    parser.add_argument("--hf-cache", help="Override runtime.hf_cache_dir")
    parser.add_argument("--target", choices=["auto", "local", "colab"], help="Override runtime.target")
    parser.add_argument("--precision", choices=["auto", "bf16", "fp16", "fp32"], help="Override runtime.precision")
    parser.add_argument("--calibrator-path", help="Optional path to a custom VAE calibrator .safetensors bundle")
    parser.add_argument("--vram-budget-gb", type=float, help="Override runtime.vram_budget_gb")
    parser.add_argument(
        "--block-streaming",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="Override runtime.block_streaming (--block-streaming / --no-block-streaming)",
    )
    parser.add_argument(
        "--checkpoint-every",
        type=int,
        default=None,
        help="Save resumable DiT LoRA checkpoint every N steps (0 disables; overrides training.checkpoint_every)",
    )
    parser.add_argument(
        "--eval-every",
        type=int,
        default=None,
        help="Run DiT LoRA validation snapshot every N steps (0 disables mid-loop eval; overrides evaluation.eval_every)",
    )
    parser.add_argument(
        "--resume",
        default=None,
        help="Resume DiT LoRA training from 'latest' or an explicit checkpoint path under <output_dir>/checkpoints/<recipe_name>/",
    )
    parser.add_argument(
        "--allow-regression",
        action="store_true",
        help="Allow packaging even if post-training validation metrics regress relative to baseline",
    )
    parser.add_argument("--dry-run", action="store_true", help="Resolve config and runtime plan without training")
    parser.add_argument("--package", action="store_true", help="Package output artifact into weights manifest after training")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    recipe = load_recipe(args.config)
    plan = resolve_runtime_plan(
        recipe,
        overrides={
            "output_dir": args.output_dir,
            "hf_cache_dir": args.hf_cache,
            "target": args.target,
            "precision": args.precision,
            "vram_budget_gb": args.vram_budget_gb,
            "block_streaming": args.block_streaming,
        },
    )
    if args.dry_run:
        print(
            json.dumps(
                {
                    "recipe": recipe.name,
                    "kind": recipe.kind,
                    "artifact": recipe.artifact_filename,
                    "storage": recipe.storage,
                    "runtime_plan": dataclasses.asdict(plan),
                },
                indent=2,
            )
        )
        return 0

    if not args.dataset:
        raise SystemExit("--dataset is required unless --dry-run is set.")

    if args.resume and recipe.kind != "dit_lora":
        raise SystemExit(f"--resume is only supported for dit_lora recipes, got kind={recipe.kind!r}.")

    seed_everything(plan.seed)
    out_dir = Path(plan.output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    if recipe.kind == "vae_calibrator":
        out_path, metrics = train_vae_calibrator(recipe, plan, args.dataset, out_dir)
    elif recipe.kind == "seam_adapter":
        out_path, metrics = train_seam_adapter(
            recipe,
            plan,
            args.dataset,
            out_dir,
            calibrator_path=args.calibrator_path,
        )
    elif recipe.kind == "dit_lora":
        out_path, metrics = train_dit_lora(
            recipe,
            plan,
            args.dataset,
            out_dir,
            calibrator_path=args.calibrator_path,
            checkpoint_every=args.checkpoint_every,
            eval_every=args.eval_every,
            resume=args.resume,
        )
    else:
        raise ValueError(f"Unsupported recipe kind: {recipe.kind}")

    dataset_summary = metrics.pop("_dataset_summary", None)
    checkpoint_summary = metrics.pop("_checkpoint_summary", None)
    allow_regression = bool(args.allow_regression or recipe.evaluation.get("allow_regression", False))
    regression_gate = evaluate_regression_gate(
        metrics,
        kind=recipe.kind,
        allow_regression=allow_regression,
        packaging_requested=bool(args.package),
    )

    from tools.training.package import sha256_file

    results_path = out_dir / f"{recipe.name}_results.json"
    results = _sanitize_json_value(
        {
            "recipe": recipe.name,
            "artifact": str(out_path),
            "sha256": sha256_file(out_path),
            "dataset": dataset_summary,
            "runtime_plan": dataclasses.asdict(plan),
            "hardware": collect_hardware_telemetry(),
            "metrics": metrics,
            "checkpoints": checkpoint_summary,
            "selected_best_step": checkpoint_summary["best_step"] if isinstance(checkpoint_summary, dict) else None,
            "regression_gate": regression_gate,
        }
    )
    _atomic_write_text(results_path, json.dumps(results, indent=2, allow_nan=False) + "\n")

    if regression_gate["checked"] and not regression_gate["passed"]:
        reason_text = "; ".join(regression_gate["reasons"])
        if args.package and not regression_gate["overridden"]:
            override_hint = (
                " Non-finite metrics or hard invariant failures cannot be overridden with --allow-regression."
                if allow_regression
                else " Pass --allow-regression to override."
            )
            print(
                f"Error: validation regression detected for {recipe.name!r}; refusing to package {out_path}: "
                f"{reason_text}.{override_hint}",
                file=sys.stderr,
                flush=True,
            )
            print(json.dumps(results, indent=2, allow_nan=False))
            return 1
        print(
            f"Warning: validation regression detected for {recipe.name!r}: {reason_text}"
            + (" (--allow-regression override active)." if regression_gate["overridden"] else "."),
            file=sys.stderr,
            flush=True,
        )

    if args.package:
        from tools.training.package import package_artifact

        package_artifact(recipe, out_path, metrics=results, copy_to_weights_dir=(recipe.storage == "bundled"))

    print(json.dumps(results, indent=2, allow_nan=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
