"""Config-driven PyTorch trainer CLI for MiniMax H3 continuity LoRAs and calibrators.

Supports both local CUDA GPUs and remote Google Colab runtimes through one YAML config
schema in ``configs/training/``, with automatic precision selection (BF16 / FP16 / FP32)
and automatic FP8 CPU->GPU prefix block streaming + activation checkpointing for 16 GB GPUs.
"""

from __future__ import annotations

import argparse
import dataclasses
import gc
import json
import math
import os
import platform
import random
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from tools.training.config import RuntimePlan, TrainingRecipe, load_recipe, resolve_runtime_plan, split_checkpoint_spec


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
    from tools.training.dataset import build_dataset_bundle

    ds_cfg = recipe.dataset if recipe is not None else {}
    bundle = build_dataset_bundle(
        dataset_path,
        crop_h=int(ds_cfg.get("crop_h", 16)),
        crop_w=int(ds_cfg.get("crop_w", 24)),
        max_tokens=int(ds_cfg.get("max_tokens", 22)),
        held_out_sequences=ds_cfg.get("held_out_sequences"),
        test_fraction=float(ds_cfg.get("test_fraction", 0.25)),
        split_seed=int(ds_cfg.get("split_seed", 42)),
    )
    clips = bundle["clips"]
    cont_pairs = bundle.get("continuation_pairs", [])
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
    import torch

    return {"bf16": torch.bfloat16, "fp16": torch.float16, "fp32": torch.float32}[precision]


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

    projector = PhasePhotometricProjector(hidden_dim=int(mdl.get("projector_hidden_dim", 48))).to(device)
    with torch.no_grad():
        for p in range(NUM_PHASES):
            xs_list, ys_list = [], []
            for z_t, gt_t in train_pairs:
                ph = token_phases(int(z_t.shape[2]), 0, device=device)
                idx = (ph == p).nonzero(as_tuple=False).flatten()
                if idx.numel() == 0:
                    continue
                xs_list.append(z_t[:, :, idx].permute(0, 2, 3, 4, 1).reshape(-1, LATENT_CHANNELS))
                ys_list.append((gt_t[:, :, idx] * 2.0 - 1.0).permute(0, 2, 3, 4, 1).reshape(-1, 3))
            x_all = torch.cat(xs_list, dim=0)
            y_all = torch.cat(ys_list, dim=0)
            x_aug = torch.cat([x_all, torch.ones((x_all.shape[0], 1), device=device)], dim=1)
            reg = 1e-2 * torch.eye(LATENT_CHANNELS + 1, device=device)
            reg[-1, -1] = 0.0
            sol = torch.linalg.solve(x_aug.T @ x_aug + reg * (x_all.shape[0] / 1000.0), x_aug.T @ y_all)
            projector.rgb_factors.data[p].copy_(sol[:LATENT_CHANNELS])
            projector.rgb_bias.data[p].copy_(sol[LATENT_CHANNELS])
        projector.refresh_pinv(ridge_lambda=float(mdl.get("ridge_lambda", 0.015)))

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
    projector.refresh_pinv(ridge_lambda=float(mdl.get("ridge_lambda", 0.015)))
    projector.eval()
    a1_eval = evaluate_photometric_pairs(projector, test_pairs, device)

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
        load_vae_roundtrip_calibrator,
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

    device = torch.device(plan.device)
    train_clips, test_clips, train_pairs, test_pairs, dataset_summary = _load_dataset_splits(dataset_path, recipe=recipe)
    train_long = [
        {"video": c["video"].to(device=device, dtype=torch.float32), "rating": int(c.get("rating") or 0)}
        for c in train_clips
        if int(c["video"].shape[2]) >= 14
    ]
    verified_train_pairs = [
        {
            "video": p["curr_window"].to(device=device, dtype=torch.float32),
            "ctx_tok": int(p["ctx_tok"]),
            "rating": int(p.get("rating") or 0),
        }
        for p in train_pairs
        if p.get("lineage_verified", True)
        and int(p.get("ctx_tok", 0)) >= 2
        and int(p["curr_window"].shape[2]) >= int(p["ctx_tok"]) + 2
    ]
    verified_test_pairs = [
        p
        for p in test_pairs
        if p.get("lineage_verified", True)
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

    projector, _ = load_vae_roundtrip_calibrator(path=calibrator_path)
    projector = projector.to(device).eval()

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

    test_latents = [c["video"] for c in test_clips]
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
    valid = [int(c) for c in ctx_choices if 1 <= int(c) < int(t_len)]
    if valid:
        return valid
    fallback = min(int(c) for c in ctx_choices) if ctx_choices else 7
    return [max(1, min(fallback, int(t_len) - 1))]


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


def train_dit_lora(
    recipe: TrainingRecipe,
    plan: RuntimePlan,
    dataset_path: str | Path,
    out_dir: Path,
    *,
    calibrator_path: str | Path | None = None,
) -> tuple[Path, dict[str, Any]]:
    import numpy as np
    import torch
    import torch.nn as nn
    import torch.nn.functional as F
    from safetensors.torch import save_file

    from h3_continuity.learned_continuity import load_vae_roundtrip_calibrator
    from tools.training.h3_standalone_models import StandaloneMiniMaxH3DiT
    from tools.training.package import format_comfyui_lora_state_dict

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
            w = self.base.weight
            if w.dtype in (torch.float8_e4m3fn, torch.float8_e5m2):
                b = self.base.bias.to(x.dtype) if self.base.bias is not None else None
                base_out = F.linear(x, w.to(x.dtype), b)
            else:
                b = self.base.bias.to(w.dtype) if self.base.bias is not None else None
                base_out = F.linear(x.to(w.dtype), w, b).to(x.dtype)
            if not self.enabled:
                return base_out
            return base_out + (self.lora_up(self.lora_down(x.float())) * self.scale).to(base_out.dtype)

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
    cpu_offload_before_block = max(0, 50 - int(plan.gpu_resident_suffix_blocks))

    dit = StandaloneMiniMaxH3DiT.from_safetensors(
        dit_ckpt,
        device=device,
        grad_from_block=grad_from_block,
        compute_dtype=_precision_to_torch_dtype(plan.precision),
        fp8_frozen_blocks=bool(plan.block_streaming),
        cpu_offload_before_block=cpu_offload_before_block,
    )
    dit.grad_from_block = grad_from_block
    dit.use_checkpointing = bool(plan.activation_checkpointing)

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

    def _prep_windows(src_clips: list[dict[str, Any]]) -> list[dict[str, Any]]:
        wins = []
        for c in src_clips:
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
            if not p.get("lineage_verified", True):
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
    test_wins = _prep_windows(test_clips)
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
    max_eval = int(ev.get("max_eval_windows_16gb", 6) if plan.vram_gb <= 16.5 else ev.get("max_eval_windows", 8))

    eval_items: list[tuple[torch.Tensor, int | None]] = [(w["video"], None) for w in test_wins[:max_eval]]
    if not eval_items:
        eval_items = [(p["video"], int(p["ctx_tok"])) for p in verified_test_pairs[:max_eval]]

    def _eval(enable_lora: bool) -> dict[str, float]:
        for m in lora_modules.values():
            m.enabled = enable_lora
        rf_losses, x0_mses, vel_errs = [], [], []
        euler_x0_mses, euler_vel_errs, euler_hf_ratios = [], [], []
        with torch.no_grad():
            for wi, (z0_cpu, explicit_c_eval) in enumerate(eval_items):
                z0 = z0_cpu.to(device)
                t_len = int(z0.shape[2])
                eval_ctx_list = (
                    [explicit_c_eval]
                    if explicit_c_eval is not None and 1 <= explicit_c_eval < t_len
                    else _valid_ctx_tokens(t_len, ctx_choices)
                )
                for c_eval in eval_ctx_list:
                    eval_span = min(4, t_len - c_eval)
                    if eval_span <= 0:
                        continue
                    mask = torch.ones((1, 1, t_len, z0.shape[3], z0.shape[4]), device=device)
                    mask[:, :, :c_eval] = 0.0
                    for sv in sigmas_eval:
                        gen = torch.Generator(device="cpu").manual_seed(1000 + wi * 31 + c_eval * 7 + int(sv * 100))
                        eps = torch.randn(z0.shape, generator=gen, dtype=torch.float32).to(device)
                        z_noisy = z0.clone()
                        z_noisy[:, :, c_eval:] = (1.0 - sv) * z0[:, :, c_eval:] + sv * eps[:, :, c_eval:]
                        v_pred = dit.forward_video_continuation(z_noisy, sv, mask)
                        v_target = (eps - z0) * mask
                        rf_losses.append(float(((v_pred[:, :, c_eval:] - v_target[:, :, c_eval:]) ** 2).mean().item()))
                        x0_hat = z_noisy - sv * v_pred
                        x0_hat[:, :, :c_eval] = z0[:, :, :c_eval]
                        x0_mses.append(
                            float(F.mse_loss(x0_hat[:, :, c_eval : c_eval + eval_span], z0[:, :, c_eval : c_eval + eval_span]).item())
                        )
                        vel_pred = x0_hat[:, :, c_eval : c_eval + eval_span] - x0_hat[:, :, c_eval - 1 : c_eval + eval_span - 1]
                        vel_true = z0[:, :, c_eval : c_eval + eval_span] - z0[:, :, c_eval - 1 : c_eval + eval_span - 1]
                        vel_errs.append(float(F.l1_loss(vel_pred, vel_true).item()))

                    if len(euler_sigmas) >= 2:
                        s0 = euler_sigmas[0]
                        gen_e = torch.Generator(device="cpu").manual_seed(2000 + wi * 31 + c_eval * 7)
                        eps_e = torch.randn(z0.shape, generator=gen_e, dtype=torch.float32).to(device)
                        z_roll = z0.clone()
                        z_roll[:, :, c_eval:] = (1.0 - s0) * z0[:, :, c_eval:] + s0 * eps_e[:, :, c_eval:]
                        for s_cur, s_next in zip(euler_sigmas[:-1], euler_sigmas[1:]):
                            v_pred = dit.forward_video_continuation(z_roll, s_cur, mask)
                            z_roll[:, :, c_eval:] = z_roll[:, :, c_eval:] + (s_next - s_cur) * v_pred[:, :, c_eval:]
                            z_roll[:, :, :c_eval] = z0[:, :, :c_eval]
                        euler_x0_mses.append(float(F.mse_loss(z_roll[:, :, c_eval:], z0[:, :, c_eval:]).item()))
                        e_vel_pred = z_roll[:, :, c_eval : c_eval + eval_span] - z_roll[:, :, c_eval - 1 : c_eval + eval_span - 1]
                        e_vel_true = z0[:, :, c_eval : c_eval + eval_span] - z0[:, :, c_eval - 1 : c_eval + eval_span - 1]
                        euler_vel_errs.append(float(F.l1_loss(e_vel_pred, e_vel_true).item()))
                        gx_p = (z_roll[:, :, c_eval:, :, 1:] - z_roll[:, :, c_eval:, :, :-1]).abs().mean()
                        gy_p = (z_roll[:, :, c_eval:, 1:, :] - z_roll[:, :, c_eval:, :-1, :]).abs().mean()
                        gx_r = (z0[:, :, c_eval:, :, 1:] - z0[:, :, c_eval:, :, :-1]).abs().mean()
                        gy_r = (z0[:, :, c_eval:, 1:, :] - z0[:, :, c_eval:, :-1, :]).abs().mean()
                        euler_hf_ratios.append(float(((gx_p + gy_p) / (gx_r + gy_r).clamp_min(1e-8)).item()))
        out: dict[str, float] = {
            "val_rf_velocity_mse": round(float(np.mean(rf_losses)), 5) if rf_losses else 0.0,
            "val_post_seam_x0_mse": round(float(np.mean(x0_mses)), 5) if x0_mses else 0.0,
            "val_cross_seam_velocity_l1": round(float(np.mean(vel_errs)), 5) if vel_errs else 0.0,
        }
        if euler_x0_mses:
            out["val_euler_x0_mse"] = round(float(np.mean(euler_x0_mses)), 5)
            out["val_euler_cross_seam_velocity_l1"] = round(float(np.mean(euler_vel_errs)), 5)
            out["val_euler_hf_grad_ratio"] = round(float(np.mean(euler_hf_ratios)), 5)
        return out

    before = _eval(enable_lora=False)
    for m in lora_modules.values():
        m.enabled = True

    total_steps = int(tr.get("steps_16gb", 56) if plan.vram_gb <= 16.5 else tr.get("steps", 72))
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
    projector, _ = load_vae_roundtrip_calibrator(path=calibrator_path)
    projector = projector.to(device).eval()

    w_vel = float(tr.get("velocity_loss_weight", 0.35))
    w_photo = float(tr.get("photometric_loss_weight", 0.25))
    w_hf = float(tr.get("hf_overshoot_weight", 0.0))
    seam_w = float(tr.get("seam_token_weight", 2.0))

    pair_samples_used = 0
    for _ in range(1, total_steps + 1):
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
        if w_hf > 0.0:
            loss = loss + w_hf * _compute_dit_hf_overshoot_loss(x0_hat[:, :, c_tok:], z0[:, :, c_tok:])

        loss.backward()
        torch.nn.utils.clip_grad_norm_(trainable_params, float(tr.get("grad_clip_norm", 1.0)))
        opt.step()
        sched.step()

    after = _eval(enable_lora=True)

    lora_sd = format_comfyui_lora_state_dict(
        {k: (m.lora_down.weight, m.lora_up.weight, m.alpha) for k, m in lora_modules.items()},
        dtype=str(mdl.get("export_dtype", "float16")),
    )
    out_path = out_dir / recipe.artifact_filename
    out_path.parent.mkdir(parents=True, exist_ok=True)
    save_file(
        lora_sd,
        str(out_path),
        metadata={
            "architecture": str(mdl.get("architecture", "MiniMaxH3Model")),
            "recipe": recipe.name,
            "rank": str(rank),
            "blocks": ",".join(map(str, target_blocks)),
            "objective": str(tr.get("objective", "")),
            "environment": plan.environment,
        },
    )
    metrics = {
        "elapsed_sec": round(time.time() - t0, 2),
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
    }
    for euler_key in ("val_euler_x0_mse", "val_euler_cross_seam_velocity_l1", "val_euler_hf_grad_ratio"):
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
        )
    else:
        raise ValueError(f"Unsupported recipe kind: {recipe.kind}")

    dataset_summary = metrics.pop("_dataset_summary", None)
    results_path = out_dir / f"{recipe.name}_results.json"
    results = {
        "recipe": recipe.name,
        "artifact": str(out_path),
        "dataset": dataset_summary,
        "runtime_plan": dataclasses.asdict(plan),
        "hardware": collect_hardware_telemetry(),
        "metrics": metrics,
    }
    results_path.write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")

    if args.package:
        from tools.training.package import package_artifact

        package_artifact(recipe, out_path, metrics=metrics, copy_to_weights_dir=(recipe.storage == "bundled"))

    print(json.dumps(results, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
