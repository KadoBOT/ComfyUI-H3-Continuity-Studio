"""End-to-end Google Colab GPU training & quantitative benchmark suite for MiniMax H3 continuity.

Runs four real GPU training and evaluation stages on a Colab H100 / G4 runtime:
  - Stage A1: Train & benchmark ``PhasePhotometricProjector`` (per-phase 24-ch -> RGB / CIELAB
    projection + 21-D nullspace-safe Tikhonov pseudoinverse + gated nonlinear head) against
    exact ``MiniMaxH3VideoVAE`` (``ViT3DDecoder``) decoded frames vs static ``_H3_LATENT_RGB_FACTORS``.
  - Stage A2: Train ``H3LatentRoundtripCalibrator`` on multi-hop ``MiniMaxH3VideoVAE`` GPU rollouts
    and measure 1, 5, 10, and 20-hop pixel PSNR, SSIM, CIELAB DeltaE76, p15/p50/p95 luma error,
    high-frequency spatial gradient retention ratio, and 24-ch latent MSE on held-out sequences.
  - Stage B1: Train a Rank-4 ComfyUI-format MiniMax H3 DiT Continuation Seam-Continuity LoRA
    (``blocks 20, 24, 28, 32, 36, 40, 44, 47``) on the real 50-block ``MiniMaxH3Model`` using masked
    continuation Rectified-Flow Matching + cross-seam velocity/appearance consistency.
  - Stage B2: Train ``H3SeamTransitionAdapter`` across post-guide ``[ctx_tok : ctx_tok + 6]`` tokens
    and evaluate seam ``boundary_frame_mae``, ``boundary_luma_step``, ``join_pop_ratio``, and
    ``phase_drift`` decoded through ``MiniMaxH3VideoVAE`` with strict ``carryErr == 0.0``.
"""

from __future__ import annotations

import argparse
import gc
import json
import math
import os
import pickle
import platform
import random
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import numpy as np
import torch
import torch.nn as nn
import torch.nn.functional as F
from huggingface_hub import hf_hub_download
from safetensors.torch import save_file

THIS_DIR = Path(__file__).resolve().parent
REPO_ROOT = THIS_DIR.parent.parent
for p in (str(THIS_DIR), str(REPO_ROOT)):
    if p not in sys.path:
        sys.path.insert(0, p)

from tools.training.h3_standalone_models import StandaloneMiniMaxH3DiT, StandaloneMiniMaxH3VideoVAE  # noqa: E402
from h3_continuity.learned_continuity import (  # noqa: E402
    LATENT_CHANNELS,
    NUM_PHASES,
    SEAM_ADAPTER_FILENAME,
    SEAM_LORA_BLOCKS,
    SEAM_LORA_FILENAME,
    SEAM_LORA_RANK,
    STATIC_H3_RGB_BIAS,
    STATIC_H3_RGB_FACTORS,
    VAE_CALIBRATOR_FILENAME,
    H3LatentRoundtripCalibrator,
    H3SeamTransitionAdapter,
    PhasePhotometricProjector,
    save_seam_transition_adapter,
    save_vae_calibrator_bundle,
    srgb01_to_cielab,
    token_phases,
)


def seed_everything(seed: int = 42) -> None:
    random.seed(seed)
    np.random.seed(seed)
    torch.manual_seed(seed)
    if torch.cuda.is_available():
        torch.cuda.manual_seed_all(seed)


def collect_hardware_telemetry() -> dict[str, Any]:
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


def compute_psnr(pred01: torch.Tensor, target01: torch.Tensor) -> float:
    mse = float(F.mse_loss(pred01.float(), target01.float()).item())
    if mse <= 1e-12:
        return 99.0
    return float(10.0 * math.log10(1.0 / mse))


def compute_ssim_5d(pred01: torch.Tensor, target01: torch.Tensor) -> float:
    """5x5 box-window SSIM across ``[B, 3, F, H, W]`` sRGB frames in ``[0, 1]``."""
    b, c, f, h, w = pred01.shape
    x = pred01.float().permute(0, 2, 1, 3, 4).reshape(b * f, c, h, w)
    y = target01.float().permute(0, 2, 1, 3, 4).reshape(b * f, c, h, w)
    c1, c2 = 0.01**2, 0.03**2
    pad = (2, 2, 2, 2)
    mu_x = F.avg_pool2d(F.pad(x, pad, mode="reflect"), 5, 1)
    mu_y = F.avg_pool2d(F.pad(y, pad, mode="reflect"), 5, 1)
    mu_x2 = mu_x * mu_x
    mu_y2 = mu_y * mu_y
    mu_xy = mu_x * mu_y
    sig_x2 = (F.avg_pool2d(F.pad(x * x, pad, mode="reflect"), 5, 1) - mu_x2).clamp_min(0.0)
    sig_y2 = (F.avg_pool2d(F.pad(y * y, pad, mode="reflect"), 5, 1) - mu_y2).clamp_min(0.0)
    sig_xy = F.avg_pool2d(F.pad(x * y, pad, mode="reflect"), 5, 1) - mu_xy
    num = (2.0 * mu_xy + c1) * (2.0 * sig_xy + c2)
    den = (mu_x2 + mu_y2 + c1) * (sig_x2 + sig_y2 + c2)
    return float((num / den).mean().item())


def compute_video_metrics(pred01: torch.Tensor, ref01: torch.Tensor) -> dict[str, float]:
    """Comprehensive pixel quality & photometric drift metrics for ``[1, 3, F, H, W]`` in ``[0, 1]``."""
    p = pred01.float().clamp(0.0, 1.0)
    r = ref01.float().clamp(0.0, 1.0)
    psnr = compute_psnr(p, r)
    ssim = compute_ssim_5d(p, r)

    b, _, f, h, w = p.shape
    p_lab = srgb01_to_cielab(p.permute(0, 2, 1, 3, 4).reshape(b * f, 3, h, w))
    r_lab = srgb01_to_cielab(r.permute(0, 2, 1, 3, 4).reshape(b * f, 3, h, w))
    de76 = float(torch.sqrt(((p_lab - r_lab) ** 2).sum(dim=1) + 1e-12).mean().item())

    p_l = p_lab[:, 0].flatten()
    r_l = r_lab[:, 0].flatten()
    q_levels = torch.tensor([0.15, 0.50, 0.95], device=p.device, dtype=torch.float32)
    # Subsample deterministically if > 2M pixels for exact quantile speed
    if p_l.numel() > 1_000_000:
        stride = p_l.numel() // 1_000_000 + 1
        p_q = torch.quantile(p_l[::stride], q_levels)
        r_q = torch.quantile(r_l[::stride], q_levels)
    else:
        p_q = torch.quantile(p_l, q_levels)
        r_q = torch.quantile(r_l, q_levels)

    # Spatial high-frequency gradient ratio
    gx_p = (p[:, :, :, :, 1:] - p[:, :, :, :, :-1]).abs().mean()
    gy_p = (p[:, :, :, 1:, :] - p[:, :, :, :-1, :]).abs().mean()
    gx_r = (r[:, :, :, :, 1:] - r[:, :, :, :, :-1]).abs().mean()
    gy_r = (r[:, :, :, 1:, :] - r[:, :, :, :-1, :]).abs().mean()
    hf_ratio = float(((gx_p + gy_p) / (gx_r + gy_r).clamp_min(1e-8)).item())

    return {
        "psnr_db": round(psnr, 4),
        "ssim": round(ssim, 5),
        "delta_e76": round(de76, 4),
        "luma_p15_err": round(float((p_q[0] - r_q[0]).abs().item()), 4),
        "luma_p50_err": round(float((p_q[1] - r_q[1]).abs().item()), 4),
        "luma_p95_err": round(float((p_q[2] - r_q[2]).abs().item()), 4),
        "hf_grad_ratio": round(hf_ratio, 4),
    }


def pool_decoded_frames_to_tokens(px01: torch.Tensor, t_tokens: int) -> torch.Tensor:
    """Pool ``[1, 3, F, 16H, 16W]`` ViT3DDecoder output to per-token ``[1, 3, T_tok, H, W]`` sRGB in ``[0, 1]``
    using H3's exact ``(1, 4, 4, 4, 4)`` frame-per-token schedule."""
    _, _, f_total, hp, wp = px01.shape
    lh, lw = hp // 16, wp // 16
    spatial_16 = F.avg_pool2d(px01[0].permute(1, 0, 2, 3), kernel_size=16, stride=16)  # [F, 3, lh, lw]
    tok_maps = []
    cursor = 0
    for k in range(t_tokens):
        span = 1 if (k % 5 == 0) else 4
        hi = min(f_total, cursor + span)
        lo = min(cursor, max(0, hi - 1))
        tok_maps.append(spatial_16[lo:hi].mean(dim=0))
        cursor += span
    return torch.stack(tok_maps, dim=1).unsqueeze(0)  # [1, 3, T_tok, lh, lw]


# ==============================================================================
# Stage A1: Train & Evaluate PhasePhotometricProjector
# ==============================================================================


def train_and_eval_photometric_projector(
    vae: StandaloneMiniMaxH3VideoVAE,
    train_latents: list[torch.Tensor],
    test_latents: list[torch.Tensor],
    device: torch.device,
) -> tuple[PhasePhotometricProjector, dict[str, Any]]:
    print("\n=== Stage A1: Decoding Ground-Truth ViT3D Patch Targets & Training PhasePhotometricProjector ===", flush=True)
    t0 = time.time()

    train_pairs: list[tuple[torch.Tensor, torch.Tensor]] = []
    for z in train_latents[:28]:
        z_gpu = z.to(device=device, dtype=torch.float32)
        px = vae.decode_01(z_gpu)
        gt_srgb = pool_decoded_frames_to_tokens(px, int(z_gpu.shape[2]))
        train_pairs.append((z_gpu.detach(), gt_srgb.detach()))

    test_pairs: list[tuple[torch.Tensor, torch.Tensor]] = []
    for z in test_latents[:14]:
        z_gpu = z.to(device=device, dtype=torch.float32)
        px = vae.decode_01(z_gpu)
        gt_srgb = pool_decoded_frames_to_tokens(px, int(z_gpu.shape[2]))
        test_pairs.append((z_gpu.detach(), gt_srgb.detach()))

    projector = PhasePhotometricProjector(hidden_dim=48).to(device)

    # Step 1a: Exact per-phase closed-form Ridge Regression initialization for rgb_factors[p], rgb_bias[p]
    with torch.no_grad():
        for p in range(NUM_PHASES):
            xs_list, ys_list = [], []
            for z_t, gt_t in train_pairs:
                t_len = int(z_t.shape[2])
                ph = token_phases(t_len, 0, device=device)
                idx = (ph == p).nonzero(as_tuple=False).flatten()
                if idx.numel() == 0:
                    continue
                z_sel = z_t[:, :, idx].permute(0, 2, 3, 4, 1).reshape(-1, LATENT_CHANNELS)
                y_sel = (gt_t[:, :, idx] * 2.0 - 1.0).permute(0, 2, 3, 4, 1).reshape(-1, 3)
                xs_list.append(z_sel)
                ys_list.append(y_sel)
            x_all = torch.cat(xs_list, dim=0)
            y_all = torch.cat(ys_list, dim=0)
            ones = torch.ones((x_all.shape[0], 1), device=device, dtype=torch.float32)
            x_aug = torch.cat([x_all, ones], dim=1)  # [N, 25]
            reg = 1e-2 * torch.eye(LATENT_CHANNELS + 1, device=device, dtype=torch.float32)
            reg[-1, -1] = 0.0
            sol = torch.linalg.solve(x_aug.T @ x_aug + reg * (x_all.shape[0] / 1000.0), x_aug.T @ y_all)
            projector.rgb_factors.data[p].copy_(sol[:LATENT_CHANNELS])
            projector.rgb_bias.data[p].copy_(sol[LATENT_CHANNELS])
        projector.refresh_pinv()

    # Step 1b: Gradient fine-tuning of gated nonlinear MLP + phase factors under sRGB + CIELAB loss
    opt = torch.optim.AdamW(projector.parameters(), lr=3e-3, weight_decay=1e-4)
    sched = torch.optim.lr_scheduler.CosineAnnealingLR(opt, T_max=400, eta_min=1e-4)
    loss_curve: list[dict[str, float]] = []

    for step in range(1, 401):
        opt.zero_grad()
        batch_idx = random.sample(range(len(train_pairs)), k=min(8, len(train_pairs)))
        loss = torch.zeros((), device=device, dtype=torch.float32)
        for bi in batch_idx:
            z_t, gt_srgb = train_pairs[bi]
            pred_lin = projector.project_srgb01(z_t, linear_only=True)
            pred_full = projector.project_srgb01(z_t, linear_only=False)
            b_sz, _, t_l, h_l, w_l = gt_srgb.shape
            gt_lab = srgb01_to_cielab(gt_srgb.permute(0, 2, 1, 3, 4).reshape(b_sz * t_l, 3, h_l, w_l))
            pr_lab = srgb01_to_cielab(pred_full.permute(0, 2, 1, 3, 4).reshape(b_sz * t_l, 3, h_l, w_l))
            de = torch.sqrt(((pr_lab - gt_lab) ** 2).sum(dim=1) + 1e-6).mean()
            l_step = F.l1_loss(pred_full, gt_srgb) + 0.35 * F.mse_loss(pred_lin, gt_srgb) + 0.008 * de
            loss = loss + l_step / len(batch_idx)
        loss.backward()
        torch.nn.utils.clip_grad_norm_(projector.parameters(), 1.0)
        opt.step()
        sched.step()
        if step in (1, 50, 100, 200, 300, 400):
            loss_curve.append({"step": step, "loss": round(float(loss.item()), 5)})
            print(f"  [Photometric step {step:3d}/400] loss={loss.item():.5f}", flush=True)

    projector.refresh_pinv()
    projector.eval()

    # Evaluate on held-out test split: Static ComfyUI factors vs Calibrated Phase Linear vs Full Phase+MLP
    def _eval_proj(mode: str) -> dict[str, float]:
        w_static = STATIC_H3_RGB_FACTORS.to(device)
        b_static = STATIC_H3_RGB_BIAS.to(device)
        psnrs, des_all, des_p0, des_p1, r2_num, r2_den = [], [], [], [], 0.0, 0.0
        all_gt = torch.cat([gt.reshape(3, -1) for _, gt in test_pairs], dim=1)
        gt_mean = all_gt.mean(dim=1, keepdim=True)
        with torch.no_grad():
            for z_t, gt_srgb in test_pairs:
                if mode == "static_comfy":
                    rgb = torch.einsum("bcthw,cd->bdthw", z_t, w_static) + b_static.view(1, 3, 1, 1, 1)
                    pred = (rgb.clamp(-1.0, 1.0) * 0.5 + 0.5).clamp(0.0, 1.0)
                elif mode == "phase_linear":
                    pred = projector.project_srgb01(z_t, linear_only=True)
                else:
                    pred = projector.project_srgb01(z_t, linear_only=False)
                psnrs.append(compute_psnr(pred, gt_srgb))
                r2_num += float(((pred - gt_srgb) ** 2).sum().item())
                r2_den += float(((gt_srgb.reshape(3, -1) - gt_mean) ** 2).sum().item())
                b_sz, _, t_l, h_l, w_l = gt_srgb.shape
                gt_lab = srgb01_to_cielab(gt_srgb.permute(0, 2, 1, 3, 4).reshape(b_sz * t_l, 3, h_l, w_l))
                pr_lab = srgb01_to_cielab(pred.permute(0, 2, 1, 3, 4).reshape(b_sz * t_l, 3, h_l, w_l))
                de_tok = torch.sqrt(((pr_lab - gt_lab) ** 2).sum(dim=1) + 1e-12).mean(dim=(-2, -1))  # [T]
                des_all.append(float(de_tok.mean().item()))
                ph = token_phases(t_l, 0, device=device)
                if (ph == 0).any():
                    des_p0.append(float(de_tok[ph == 0].mean().item()))
                if (ph != 0).any():
                    des_p1.append(float(de_tok[ph != 0].mean().item()))
        return {
            "psnr_db": round(float(np.mean(psnrs)), 3),
            "r2": round(1.0 - r2_num / max(1e-8, r2_den), 4),
            "delta_e76_overall": round(float(np.mean(des_all)), 3),
            "delta_e76_phase0": round(float(np.mean(des_p0)), 3),
            "delta_e76_phase1_4": round(float(np.mean(des_p1)), 3),
        }

    metrics = {
        "elapsed_sec": round(time.time() - t0, 2),
        "loss_curve": loss_curve,
        "held_out_test": {
            "static_comfy_rgb_factors": _eval_proj("static_comfy"),
            "calibrated_phase_linear": _eval_proj("phase_linear"),
            "calibrated_phase_gated_mlp": _eval_proj("phase_mlp"),
        },
    }
    print("  Stage A1 Held-Out Results:", json.dumps(metrics["held_out_test"], indent=2), flush=True)
    return projector, metrics


# ==============================================================================
# Stage A2: Train H3LatentRoundtripCalibrator & Benchmark 1/5/10/20 VAE Hops
# ==============================================================================


def train_and_eval_roundtrip_calibrator(
    vae: StandaloneMiniMaxH3VideoVAE,
    projector: PhasePhotometricProjector,
    train_latents: list[torch.Tensor],
    test_latents: list[torch.Tensor],
    device: torch.device,
) -> tuple[H3LatentRoundtripCalibrator, dict[str, Any]]:
    print("\n=== Stage A2: Generating Multi-Hop MiniMaxH3VideoVAE Rollouts & Training Calibrator ===", flush=True)
    t0 = time.time()

    # Pre-compute real 4-hop encoder-manifold MiniMaxH3VideoVAE rollouts [z1, z2, z3, z4] from px_0 = D(z0)!
    # Crucially, z1 = E(D(z0)) projects off-manifold DiT nullspace components onto Range(EncoderFCN3D), so
    # supervising C(z2) -> z1, C(z3) -> z2, C(z4) -> z3 inverts the pure round-trip operator T = E o D without
    # injecting non-contractive DiT nullspace noise across 10-20 iterative hops.
    rollouts_train: list[list[torch.Tensor]] = []
    for idx, z in enumerate(train_latents[:24]):
        t_win = 12 if z.shape[2] >= 12 else int(z.shape[2])
        z0 = z[:, :, :t_win].to(device=device, dtype=torch.float32)
        px0 = vae.decode_01(z0)
        z1 = vae.encode_01(px0).float().detach()
        chain = [z1]
        zc = z1
        for _ in range(3):
            px = vae.decode_01(zc)
            zc = vae.encode_01(px).float().detach()
            chain.append(zc)
        rollouts_train.append(chain)  # [z1, z2, z3, z4] all strictly in Range(EncoderFCN3D)
        if (idx + 1) % 8 == 0:
            print(f"  Generated 4-hop encoder-manifold ViT3D rollout {idx + 1}/24", flush=True)

    calibrator = H3LatentRoundtripCalibrator(hidden_channels=64).to(device)
    projector.eval()
    for p in projector.parameters():
        p.requires_grad_(False)

    def _hf_loss_contractive(pred_z: torch.Tensor, true_z: torch.Tensor) -> torch.Tensor:
        gx_p = pred_z[:, :, :, :, 1:] - pred_z[:, :, :, :, :-1]
        gx_t = true_z[:, :, :, :, 1:] - true_z[:, :, :, :, :-1]
        gy_p = pred_z[:, :, :, 1:, :] - pred_z[:, :, :, :-1, :]
        gy_t = true_z[:, :, :, 1:, :] - true_z[:, :, :, :-1, :]
        fft_p = torch.fft.rfft2(pred_z, norm="ortho").abs()
        fft_t = torch.fft.rfft2(true_z, norm="ortho").abs()
        # Penalize any high-frequency energy overshoot so 20-hop eigenvalues stay <= 1.0 (zero ringing/frying)
        mag_p = gx_p.abs().mean(dim=(2, 3, 4)) + gy_p.abs().mean(dim=(2, 3, 4))
        mag_t = gx_t.abs().mean(dim=(2, 3, 4)) + gy_t.abs().mean(dim=(2, 3, 4))
        overshoot = F.relu(mag_p - mag_t).mean()
        return F.l1_loss(gx_p, gx_t) + F.l1_loss(gy_p, gy_t) + 0.20 * F.l1_loss(fft_p, fft_t) + 2.5 * overshoot

    loss_curve: list[dict[str, float]] = []

    # Round 1 (300 steps): Open-loop encoder-manifold inversion C(z_{k+1}) -> z_k across hops k=1,2,3
    opt = torch.optim.AdamW(calibrator.parameters(), lr=2.0e-3, weight_decay=3e-4)
    sched = torch.optim.lr_scheduler.CosineAnnealingLR(opt, T_max=300, eta_min=1e-4)
    for step in range(1, 301):
        opt.zero_grad()
        batch_chains = random.sample(rollouts_train, k=min(8, len(rollouts_train)))
        total_loss = torch.zeros((), device=device, dtype=torch.float32)

        for chain in batch_chains:
            z1, z2, z3, z4 = chain
            l_pair = torch.zeros((), device=device, dtype=torch.float32)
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
        opt.step()
        sched.step()
        if step in (1, 100, 200, 300):
            loss_curve.append({"step": step, "round": 1, "loss": round(float(total_loss.item()), 6)})
            print(f"  [Calibrator R1 step {step:3d}/300] loss={total_loss.item():.6f}", flush=True)

    # Round 2 (250 steps): Real closed-loop ViT3D + EncoderFCN3D multi-hop trajectory generation & damped fixed-point training!
    print("  Generating 5-hop CLOSED-LOOP calibrated ViT3D trajectories for contractive Round-2 refinement...", flush=True)
    closed_loop_pairs: list[tuple[torch.Tensor, torch.Tensor]] = []
    calibrator.eval()
    with torch.no_grad():
        for chain in rollouts_train[:14]:
            z1, z2, z3, _ = chain
            closed_loop_pairs.append((z2, z1))
            closed_loop_pairs.append((z3, z2))
            w_prev = calibrator(z1)
            for _ in range(4):
                u_next = vae.encode_01(vae.decode_01(w_prev)).float().detach()
                # Damped Newton target pulling E(D(w)) back to fixed-point z1 without oscillation
                w_target = (w_prev + 0.80 * (z1 - u_next)).detach()
                closed_loop_pairs.append((u_next, w_target))
                w_prev = calibrator(u_next)

    calibrator.train()
    opt2 = torch.optim.AdamW(calibrator.parameters(), lr=8.0e-4, weight_decay=4e-4)
    sched2 = torch.optim.lr_scheduler.CosineAnnealingLR(opt2, T_max=250, eta_min=4e-5)
    for step in range(1, 251):
        opt2.zero_grad()
        batch_pairs = random.sample(closed_loop_pairs, k=min(12, len(closed_loop_pairs)))
        total_loss = torch.zeros((), device=device, dtype=torch.float32)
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
        if step in (50, 150, 250):
            loss_curve.append({"step": 300 + step, "round": 2, "loss": round(float(total_loss.item()), 6)})
            print(f"  [Calibrator R2 step {step:3d}/250] loss={total_loss.item():.6f}", flush=True)

    calibrator.eval()

    # Step 3: Select optimal contractive calibrated_strength on 4 TRAINING validation clips (train_latents[24:28])
    # across real 12-hop closed-loop ViT3D rollouts (strictly zero access to test_latents!).
    val_train_src = train_latents[24:28] if len(train_latents) >= 28 else train_latents[-4:]
    val_clips = [z[:, :, : min(7, int(z.shape[2]))].to(device=device, dtype=torch.float32) for z in val_train_src]
    cand_alphas = (0.0, 0.35, 0.50, 0.65, 0.80, 0.95)
    best_alpha = 0.65
    best_score = -1e9
    with torch.no_grad():
        val_refs = [vae.decode_01(zc) for zc in val_clips]
        val_z1s = [vae.encode_01(pr).float() for pr in val_refs]
        for cand in cand_alphas:
            calibrator.calibrated_strength.fill_(float(cand))
            hop_psnrs = []
            hf_pen = 0.0
            for px_r, z1_r in zip(val_refs, val_z1s):
                z_e = z1_r.clone()
                for h_i in range(1, 13):
                    z_cal = z_e if cand == 0.0 else calibrator(z_e)
                    px_out = vae.decode_01(z_cal)
                    if h_i in (1, 5, 12):
                        mv = compute_video_metrics(px_out, px_r)
                        hop_psnrs.append(mv["psnr_db"])
                        if h_i == 12 and mv["hf_grad_ratio"] > 1.03:
                            hf_pen += 8.0 * (mv["hf_grad_ratio"] - 1.03)
                    if h_i < 12:
                        z_e = vae.encode_01(px_out).float()
            sc = float(np.mean(hop_psnrs)) - hf_pen
            print(f"    [Train-Val 12-Hop Sweep] alpha={cand:.2f} -> mean_psnr={np.mean(hop_psnrs):.3f} dB, score={sc:.3f}", flush=True)
            if cand > 0.0 and sc > best_score:
                best_score = sc
                best_alpha = float(cand)

    calibrator.calibrated_strength.fill_(best_alpha)
    print(f"  Selected contractive calibrated_strength = {best_alpha:.2f} on training validation split", flush=True)

    # Pre-compute global static channel mean/std affine baseline on Range(E) (z2 -> z1) from train rollouts
    with torch.no_grad():
        m1 = torch.cat([c[0] for c in rollouts_train], dim=2).mean(dim=(0, 2, 3, 4), keepdim=True)
        s1 = torch.cat([c[0] for c in rollouts_train], dim=2).std(dim=(0, 2, 3, 4), keepdim=True).clamp_min(1e-5)
        m2 = torch.cat([c[1] for c in rollouts_train], dim=2).mean(dim=(0, 2, 3, 4), keepdim=True)
        s2 = torch.cat([c[1] for c in rollouts_train], dim=2).std(dim=(0, 2, 3, 4), keepdim=True).clamp_min(1e-5)
        raw_gain = (s1 / s2).clamp(0.92, 1.08)
        gain_base = 1.0 + 0.70 * (raw_gain - 1.0)
        shift_base = 0.70 * (m1 - m2 * raw_gain)

    del rollouts_train, closed_loop_pairs
    gc.collect()
    if torch.cuda.is_available():
        torch.cuda.empty_cache()

    # Quantitative Real 1, 5, 10, 20-Hop MiniMaxH3VideoVAE GPU Evaluation on Held-Out Test Sequences!
    print("  Running REAL 1, 5, 10, 20-Hop MiniMaxH3VideoVAE GPU Rollouts on Held-Out Test Clips...", flush=True)
    eval_hops = (1, 5, 10, 20)
    arms = ("uncorrected_vae", "global_affine_baseline", "trained_calibrator")
    agg: dict[str, dict[int, list[dict[str, float]]]] = {arm: {h: [] for h in eval_hops} for arm in arms}

    eval_clips = [z[:, :, : min(12, int(z.shape[2]))].to(device=device, dtype=torch.float32) for z in test_latents[:6]]
    with torch.no_grad():
        for ci, z_orig in enumerate(eval_clips):
            px_ref = vae.decode_01(z_orig)
            z1_ref = vae.encode_01(px_ref).float()
            for arm in arms:
                z_enc = z1_ref.clone()
                for hop in range(1, max(eval_hops) + 1):
                    if arm == "uncorrected_vae":
                        z_cal = z_enc
                    elif arm == "global_affine_baseline":
                        z_cal = z_enc * gain_base + shift_base
                    else:
                        z_cal = calibrator(z_enc)
                    px_out = vae.decode_01(z_cal)
                    z_next_enc = vae.encode_01(px_out).float()
                    if hop in eval_hops:
                        m = compute_video_metrics(px_out, px_ref)
                        # Exact encoder-manifold latent drift E(px_out) vs E(px_ref)
                        m["latent_mse"] = round(float(F.mse_loss(z_next_enc, z1_ref).item()), 5)
                        agg[arm][hop].append(m)
                    z_enc = z_next_enc
            print(f"    Evaluated 20-hop ViT3D rollout on held-out test clip {ci + 1}/{len(eval_clips)}", flush=True)

    summary_table: dict[str, dict[str, dict[str, float]]] = {}
    for arm in arms:
        summary_table[arm] = {}
        for hop in eval_hops:
            rows = agg[arm][hop]
            keys = rows[0].keys()
            summary_table[arm][f"hop_{hop}"] = {
                k: round(float(np.mean([r[k] for r in rows])), 4) for k in keys
            }

    metrics = {
        "elapsed_sec": round(time.time() - t0, 2),
        "num_params": sum(p.numel() for p in calibrator.parameters()),
        "calibrated_strength": round(best_alpha, 4),
        "loss_curve": loss_curve,
        "multi_hop_held_out_benchmark": summary_table,
    }
    print("  Stage A2 Multi-Hop Results:", json.dumps(summary_table, indent=2), flush=True)
    return calibrator, metrics


# ==============================================================================
# Stage B1: Train Real 50-Block MiniMax H3 DiT Rank-4 Seam-Continuity LoRA
# ==============================================================================


class LoRALinearSidecar(nn.Module):
    """Wraps a frozen ``nn.Linear`` with trainable FP32 Rank-r ComfyUI-compatible ``(lora_down, lora_up)``."""

    def __init__(self, base: nn.Linear, rank: int = SEAM_LORA_RANK, alpha: float = float(SEAM_LORA_RANK)):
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
        delta = self.lora_up(self.lora_down(x.float())) * self.scale
        return base_out + delta.to(base_out.dtype)


def train_and_eval_dit_seam_lora(
    dit_ckpt_path: str,
    vae_ckpt_path: str,
    projector: PhasePhotometricProjector,
    train_latents: list[torch.Tensor],
    test_latents: list[torch.Tensor],
    output_lora_path: Path,
    device: torch.device,
) -> dict[str, Any]:
    print("\n=== Stage B1: Loading 50-Block MiniMaxH3Model DiT & Training Rank-4 Seam-Continuity LoRA ===", flush=True)
    t0 = time.time()

    gc.collect()
    if torch.cuda.is_available():
        torch.cuda.empty_cache()

    dit = StandaloneMiniMaxH3DiT.from_safetensors(dit_ckpt_path, device=device)
    dit.grad_from_block = min(SEAM_LORA_BLOCKS)
    dit.use_checkpointing = True

    # Attach Rank-4 LoRA adapters to qkv_proj and out_proj on SEAM_LORA_BLOCKS
    lora_modules: dict[str, LoRALinearSidecar] = {}
    trainable_params: list[nn.Parameter] = []
    for b_idx in SEAM_LORA_BLOCKS:
        attn = dit.blocks[b_idx].attn
        for proj_name in ("qkv_proj", "out_proj"):
            orig_lin = getattr(attn, proj_name)
            orig_lin.requires_grad_(False)
            wrapped = LoRALinearSidecar(orig_lin, rank=SEAM_LORA_RANK, alpha=float(SEAM_LORA_RANK))
            wrapped.lora_down.to(device)
            wrapped.lora_up.to(device)
            setattr(attn, proj_name, wrapped)
            key_prefix = f"diffusion_model.blocks.{b_idx}.attn.{proj_name}"
            lora_modules[key_prefix] = wrapped
            trainable_params.extend([wrapped.lora_down.weight, wrapped.lora_up.weight])

    num_lora_params = sum(p.numel() for p in trainable_params)
    print(f"  Attached Rank-{SEAM_LORA_RANK} Seam LoRA across blocks {SEAM_LORA_BLOCKS}: {num_lora_params:,} params", flush=True)

    vram_gb = (
        torch.cuda.get_device_properties(device).total_memory / 1e9
        if device.type == "cuda" and torch.cuda.is_available()
        else 80.0
    )
    h_cap, w_cap = (16, 20) if vram_gb >= 22.0 else (12, 16)
    eval_win_cap = 8 if vram_gb >= 22.0 else 6

    # Prepare uninterrupted real H3 continuation windows with ctx_tok = 7 (22f carry -> 17f gen)
    def _prep_windows(src_list: list[torch.Tensor]) -> list[torch.Tensor]:
        wins = []
        for z in src_list:
            if z.shape[2] >= 12 and z.shape[3] >= 12 and z.shape[4] >= 12:
                h_even = min(h_cap, int(z.shape[3])) - (min(h_cap, int(z.shape[3])) % 2)
                w_even = min(w_cap, int(z.shape[4])) - (min(w_cap, int(z.shape[4])) % 2)
                wins.append(z[:, :, :12, :h_even, :w_even].float())
        return wins

    train_wins = _prep_windows(train_latents)
    test_wins = _prep_windows(test_latents)
    ctx_tok = 7  # 22-frame H3 continuation prefix, generating tokens 7..11 (17 new frames across seam!)

    def _eval_dit_seam(enable_lora: bool) -> dict[str, float]:
        for m in lora_modules.values():
            m.enabled = enable_lora
        rf_losses, seam_vel_errs, x0_seam_mses = [], [], []
        sigmas_eval = (0.30, 0.55, 0.75)
        with torch.no_grad():
            for wi, z0_cpu in enumerate(test_wins[:eval_win_cap]):
                z0 = z0_cpu.to(device)
                mask = torch.ones((1, 1, z0.shape[2], z0.shape[3], z0.shape[4]), device=device, dtype=torch.float32)
                mask[:, :, :ctx_tok] = 0.0
                for sv in sigmas_eval:
                    gen = torch.Generator(device="cpu").manual_seed(1000 + wi * 31 + int(sv * 100))
                    eps = torch.randn(z0.shape, generator=gen, dtype=torch.float32).to(device)
                    z_noisy = z0.clone()
                    z_noisy[:, :, ctx_tok:] = (1.0 - sv) * z0[:, :, ctx_tok:] + sv * eps[:, :, ctx_tok:]
                    v_pred = dit.forward_video_continuation(z_noisy, sv, mask)
                    v_target = (eps - z0) * mask
                    rf_mse = float(((v_pred[:, :, ctx_tok:] - v_target[:, :, ctx_tok:]) ** 2).mean().item())
                    x0_hat = z_noisy - sv * v_pred
                    x0_hat[:, :, :ctx_tok] = z0[:, :, :ctx_tok]
                    seam_mse = float(F.mse_loss(x0_hat[:, :, ctx_tok : ctx_tok + 4], z0[:, :, ctx_tok : ctx_tok + 4]).item())
                    # Cross-seam velocity consistency (ctx_tok - 1 -> ctx_tok -> ctx_tok + 1 -> ctx_tok + 2)
                    vel_pred = x0_hat[:, :, ctx_tok : ctx_tok + 4] - x0_hat[:, :, ctx_tok - 1 : ctx_tok + 3]
                    vel_true = z0[:, :, ctx_tok : ctx_tok + 4] - z0[:, :, ctx_tok - 1 : ctx_tok + 3]
                    vel_err = float(F.l1_loss(vel_pred, vel_true).item())
                    rf_losses.append(rf_mse)
                    x0_seam_mses.append(seam_mse)
                    seam_vel_errs.append(vel_err)
        return {
            "val_rf_velocity_mse": round(float(np.mean(rf_losses)), 5),
            "val_post_seam_x0_mse": round(float(np.mean(x0_seam_mses)), 5),
            "val_cross_seam_velocity_l1": round(float(np.mean(seam_vel_errs)), 5),
        }

    before_metrics = _eval_dit_seam(enable_lora=False)
    print("  [DiT Seam Before LoRA]:", before_metrics, flush=True)

    for m in lora_modules.values():
        m.enabled = True

    opt = torch.optim.AdamW(trainable_params, lr=1.6e-4, weight_decay=1e-3)
    total_steps = 72 if vram_gb >= 22.0 else 56
    sched = torch.optim.lr_scheduler.CosineAnnealingLR(opt, T_max=total_steps, eta_min=2e-5)
    loss_curve: list[dict[str, float]] = []
    projector.to(device)

    # Seam token weighting: emphasize tokens [ctx_tok : ctx_tok + 4] right across the continuation join!
    for step in range(1, total_steps + 1):
        opt.zero_grad()
        z0 = random.choice(train_wins).to(device)
        t_len, h_l, w_l = int(z0.shape[2]), int(z0.shape[3]), int(z0.shape[4])
        c_tok = 7 if t_len <= 12 else random.choice((7, 12))
        mask = torch.ones((1, 1, t_len, h_l, w_l), device=device, dtype=torch.float32)
        mask[:, :, :c_tok] = 0.0

        sv = random.uniform(0.20, 0.80)
        eps = torch.randn_like(z0)
        z_noisy = z0.clone()
        z_noisy[:, :, c_tok:] = (1.0 - sv) * z0[:, :, c_tok:] + sv * eps[:, :, c_tok:]

        v_pred = dit.forward_video_continuation(z_noisy, sv, mask)
        v_target = eps - z0

        # Seam-focused token weights: 2.0x on immediate seam transition [c_tok : c_tok + 4], 1.0x beyond
        tok_w = torch.ones((1, 1, t_len - c_tok, 1, 1), device=device, dtype=torch.float32)
        seam_span = min(4, t_len - c_tok)
        tok_w[:, :, :seam_span] = 2.0
        tok_w = tok_w / tok_w.mean()

        l_rf = (((v_pred[:, :, c_tok:] - v_target[:, :, c_tok:]) ** 2) * tok_w).mean()
        x0_hat = z_noisy.clone()
        x0_hat[:, :, c_tok:] = z_noisy[:, :, c_tok:] - sv * v_pred[:, :, c_tok:]

        # Cross-seam temporal velocity + phase-aware RGB consistency across [c_tok - 1 : c_tok + 4]
        vel_hat = x0_hat[:, :, c_tok : c_tok + seam_span] - x0_hat[:, :, c_tok - 1 : c_tok + seam_span - 1]
        vel_true = z0[:, :, c_tok : c_tok + seam_span] - z0[:, :, c_tok - 1 : c_tok + seam_span - 1]
        l_vel = F.l1_loss(vel_hat, vel_true)

        rgb_hat = projector.project_srgb01(x0_hat[:, :, c_tok - 1 : c_tok + seam_span], abs_offset=c_tok - 1, linear_only=True)
        rgb_true = projector.project_srgb01(z0[:, :, c_tok - 1 : c_tok + seam_span], abs_offset=c_tok - 1, linear_only=True)
        l_photo = F.l1_loss(rgb_hat[:, :, 1:] - rgb_hat[:, :, :-1], rgb_true[:, :, 1:] - rgb_true[:, :, :-1])

        loss = l_rf + 0.35 * l_vel + 0.25 * l_photo
        loss.backward()
        torch.nn.utils.clip_grad_norm_(trainable_params, 1.0)
        opt.step()
        sched.step()

        if step in (1, 10, 20, 35, 50, total_steps):
            loss_curve.append(
                {
                    "step": step,
                    "total_loss": round(float(loss.item()), 5),
                    "rf_loss": round(float(l_rf.item()), 5),
                    "vel_loss": round(float(l_vel.item()), 5),
                }
            )
            print(f"  [DiT Seam LoRA step {step:2d}/{total_steps}] total={loss.item():.5f} rf={l_rf.item():.5f} vel={l_vel.item():.5f}", flush=True)

    after_metrics = _eval_dit_seam(enable_lora=True)
    print("  [DiT Seam After LoRA]:", after_metrics, flush=True)

    # Multi-step Euler continuation rollout test on held-out test clips (4-step continuation from sigma=0.75 -> 0)
    # comparing Base DiT vs Base DiT + Seam LoRA, then decoding through MiniMaxH3VideoVAE!
    rollout_samples: list[tuple[torch.Tensor, torch.Tensor, torch.Tensor]] = []
    euler_sigmas = [0.75, 0.50, 0.25, 0.0]
    with torch.no_grad():
        for wi, z0_cpu in enumerate(test_wins[:4]):
            z0 = z0_cpu.to(device)
            mask = torch.ones((1, 1, z0.shape[2], z0.shape[3], z0.shape[4]), device=device, dtype=torch.float32)
            mask[:, :, :ctx_tok] = 0.0
            gen = torch.Generator(device="cpu").manual_seed(777 + wi)
            eps = torch.randn(z0.shape, generator=gen, dtype=torch.float32).to(device)
            s_init = euler_sigmas[0]
            z_init = z0.clone()
            z_init[:, :, ctx_tok:] = (1.0 - s_init) * z0[:, :, ctx_tok:] + s_init * eps[:, :, ctx_tok:]

            outs = []
            for use_lora in (False, True):
                for m in lora_modules.values():
                    m.enabled = use_lora
                zt = z_init.clone()
                for si in range(len(euler_sigmas) - 1):
                    s_cur, s_nxt = euler_sigmas[si], euler_sigmas[si + 1]
                    vp = dit.forward_video_continuation(zt, s_cur, mask)
                    zt[:, :, ctx_tok:] = zt[:, :, ctx_tok:] + (s_nxt - s_cur) * vp[:, :, ctx_tok:]
                    zt[:, :, :ctx_tok] = z0[:, :, :ctx_tok]
                outs.append(zt.detach().cpu())
            rollout_samples.append((z0.detach().cpu(), outs[0], outs[1]))

    # Save ComfyUI-compatible .safetensors LoRA (FP16 weights + FP32 alpha scalars -> ~2.52 MB!)
    output_lora_path.parent.mkdir(parents=True, exist_ok=True)
    lora_sd: dict[str, torch.Tensor] = {}
    for prefix, mod in lora_modules.items():
        lora_sd[f"{prefix}.lora_down.weight"] = mod.lora_down.weight.detach().to(torch.float16).cpu().contiguous()
        lora_sd[f"{prefix}.lora_up.weight"] = mod.lora_up.weight.detach().to(torch.float16).cpu().contiguous()
        lora_sd[f"{prefix}.alpha"] = torch.tensor(float(mod.alpha), dtype=torch.float32)

    peak_vram_gb = round(torch.cuda.max_memory_allocated(device) / 1e9, 2) if torch.cuda.is_available() else 0.0
    save_file(
        lora_sd,
        str(output_lora_path),
        metadata={
            "architecture": "MiniMaxH3Model",
            "rank": str(SEAM_LORA_RANK),
            "blocks": ",".join(map(str, SEAM_LORA_BLOCKS)),
            "objective": "masked_continuation_rf_plus_seam_velocity",
        },
    )
    lora_mb = round(output_lora_path.stat().st_size / 1e6, 3)

    # Free DiT completely from GPU + CPU RAM and reload VAE from cached disk checkpoint for ViT3D pixel-seam verification!
    del dit, lora_modules, trainable_params, opt
    gc.collect()
    if torch.cuda.is_available():
        torch.cuda.empty_cache()
    vae = StandaloneMiniMaxH3VideoVAE.from_safetensors(vae_ckpt_path, device=device, dtype=torch.float16)

    base_psnrs, lora_psnrs, base_bmae, lora_bmae = [], [], [], []
    seam_frame_idx = 22  # ctx_tok = 7 -> frame 22 is the exact first generated pixel frame!
    with torch.no_grad():
        for z_gt_cpu, z_base_cpu, z_lora_cpu in rollout_samples:
            px_gt = vae.decode_01(z_gt_cpu.to(device))
            px_base = vae.decode_01(z_base_cpu.to(device))
            px_lora = vae.decode_01(z_lora_cpu.to(device))
            base_psnrs.append(compute_psnr(px_base[:, :, seam_frame_idx:], px_gt[:, :, seam_frame_idx:]))
            lora_psnrs.append(compute_psnr(px_lora[:, :, seam_frame_idx:], px_gt[:, :, seam_frame_idx:]))
            # Boundary step error vs ground-truth uninterrupted frame transition at seam_frame_idx - 1 -> seam_frame_idx + 3
            gt_steps = px_gt[:, :, seam_frame_idx : seam_frame_idx + 4] - px_gt[:, :, seam_frame_idx - 1 : seam_frame_idx + 3]
            b_steps = px_base[:, :, seam_frame_idx : seam_frame_idx + 4] - px_base[:, :, seam_frame_idx - 1 : seam_frame_idx + 3]
            l_steps = px_lora[:, :, seam_frame_idx : seam_frame_idx + 4] - px_lora[:, :, seam_frame_idx - 1 : seam_frame_idx + 3]
            base_bmae.append(float((b_steps - gt_steps).abs().mean().item() * 255.0))
            lora_bmae.append(float((l_steps - gt_steps).abs().mean().item() * 255.0))

    metrics = {
        "elapsed_sec": round(time.time() - t0, 2),
        "peak_vram_gb": peak_vram_gb,
        "lora_rank": SEAM_LORA_RANK,
        "target_blocks": list(SEAM_LORA_BLOCKS),
        "num_trainable_params": num_lora_params,
        "saved_size_mb": lora_mb,
        "loss_curve": loss_curve,
        "held_out_validation": {
            "before_lora": {
                **before_metrics,
                "euler_rollout_gen_psnr_db": round(float(np.mean(base_psnrs)), 3),
                "seam_transition_step_err_u8": round(float(np.mean(base_bmae)), 3),
            },
            "after_lora": {
                **after_metrics,
                "euler_rollout_gen_psnr_db": round(float(np.mean(lora_psnrs)), 3),
                "seam_transition_step_err_u8": round(float(np.mean(lora_bmae)), 3),
            },
        },
    }
    print("  Stage B1 Rollout Results:", json.dumps(metrics["held_out_validation"], indent=2), flush=True)
    return metrics


# ==============================================================================
# Stage B2: Train H3SeamTransitionAdapter & Evaluate ViT3D Pixel Join Smoothness
# ==============================================================================


def _simulate_continuation_seam_artifact(z_clean: torch.Tensor, c_tok: int, rng: torch.Generator | None = None) -> torch.Tensor:
    """Create realistic post-guide velocity reset + phase exposure/contrast jump on ``z_clean[:, :, c_tok:]``
    modeling the ``orbit_29->30`` static 1-frame guide freeze + post-guide trajectory snap and phase drift."""
    z_pert = z_clean.clone()
    b, c, t_total, h, w = z_clean.shape
    post_len = t_total - c_tok
    if post_len <= 1:
        return z_pert

    # 1) Static continuation_guide pins first token near prefix[-1], freezing motion at k=0 while k>=1 snaps
    freeze_mix = torch.rand((), generator=rng).item() * 0.55 + 0.25
    z_pert[:, :, c_tok] = (1.0 - freeze_mix) * z_clean[:, :, c_tok] + freeze_mix * z_clean[:, :, c_tok - 1]

    # 2) Post-seam exposure / phase-offset step + spatial shift drift decaying or persisting across post tokens
    ch_shift = torch.randn((1, c, 1, 1, 1), generator=rng, dtype=torch.float32).to(z_clean.device) * 0.14
    ch_scale = 1.0 + torch.randn((1, c, 1, 1, 1), generator=rng, dtype=torch.float32).to(z_clean.device) * 0.08
    taper = torch.exp(-0.22 * torch.arange(post_len, device=z_clean.device, dtype=torch.float32)).view(1, 1, post_len, 1, 1)
    z_pert[:, :, c_tok:] = (z_pert[:, :, c_tok:] * (1.0 + (ch_scale - 1.0) * taper)) + ch_shift * taper
    return z_pert


def train_and_eval_seam_transition_adapter(
    vae: StandaloneMiniMaxH3VideoVAE,
    projector: PhasePhotometricProjector,
    train_latents: list[torch.Tensor],
    test_latents: list[torch.Tensor],
    cont_pairs: list[dict[str, Any]],
    device: torch.device,
) -> tuple[H3SeamTransitionAdapter, dict[str, Any]]:
    print("\n=== Stage B2: Training H3SeamTransitionAdapter & Running ViT3D Pixel Seam Evaluation ===", flush=True)
    t0 = time.time()

    adapter = H3SeamTransitionAdapter(window_tokens=6, rank_channels=32).to(device)
    projector.to(device).eval()

    train_long = [z.to(device=device, dtype=torch.float32) for z in train_latents if int(z.shape[2]) >= 14]
    test_long = [z.to(device=device, dtype=torch.float32) for z in test_latents if int(z.shape[2]) >= 14]

    opt = torch.optim.AdamW(adapter.parameters(), lr=3e-3, weight_decay=2e-4)
    sched = torch.optim.lr_scheduler.CosineAnnealingLR(opt, T_max=500, eta_min=5e-5)
    loss_curve: list[dict[str, float]] = []

    for step in range(1, 501):
        opt.zero_grad()
        batch = random.sample(train_long, k=min(8, len(train_long)))
        loss = torch.zeros((), device=device, dtype=torch.float32)
        for z_true in batch:
            c_tok = 7 if int(z_true.shape[2]) < 17 else random.choice((7, 12))
            z_corrupt = _simulate_continuation_seam_artifact(z_true, c_tok)
            z_fixed = adapter(z_corrupt, c_tok)
            win_hi = min(int(z_true.shape[2]), c_tok + 7)
            sub_fix = z_fixed[:, :, c_tok - 1 : win_hi]
            sub_true = z_true[:, :, c_tok - 1 : win_hi]

            l_rec = F.l1_loss(sub_fix[:, :, 1:], sub_true[:, :, 1:]) + 0.5 * F.mse_loss(sub_fix[:, :, 1:], sub_true[:, :, 1:])
            l_vel = F.l1_loss(sub_fix[:, :, 1:] - sub_fix[:, :, :-1], sub_true[:, :, 1:] - sub_true[:, :, :-1])
            rgb_fix = projector.project_srgb01(sub_fix, abs_offset=c_tok - 1, linear_only=True)
            rgb_true = projector.project_srgb01(sub_true, abs_offset=c_tok - 1, linear_only=True)
            l_rgb = F.l1_loss(rgb_fix, rgb_true) + F.l1_loss(rgb_fix[:, :, 1:] - rgb_fix[:, :, :-1], rgb_true[:, :, 1:] - rgb_true[:, :, :-1])

            # Identity preservation on already-clean uninterrupted trajectory!
            z_id = adapter(z_true, c_tok)
            l_id = 0.25 * F.mse_loss(z_id[:, :, c_tok:win_hi], z_true[:, :, c_tok:win_hi])

            loss = loss + (l_rec + 0.65 * l_vel + 0.45 * l_rgb + l_id) / len(batch)

        loss.backward()
        torch.nn.utils.clip_grad_norm_(adapter.parameters(), 1.0)
        opt.step()
        sched.step()
        if step in (1, 100, 200, 300, 400, 500):
            loss_curve.append({"step": step, "loss": round(float(loss.item()), 5)})
            print(f"  [SeamAdapter step {step:3d}/500] loss={loss.item():.5f}", flush=True)

    adapter.eval()

    # 1) Held-out Ground-Truth Seam Recovery Benchmark decoded through real MiniMaxH3VideoVAE!
    gen_eval = torch.Generator(device="cpu").manual_seed(2026)
    gt_before_psnr, gt_after_psnr = [], []
    gt_before_step_u8, gt_after_step_u8 = [], []
    max_carry_err = 0.0
    with torch.no_grad():
        for i, z_true in enumerate(test_long[:6]):
            c_tok = 7
            # Build deterministic test perturbation on CPU generator then move
            z_cpu_pert = _simulate_continuation_seam_artifact(z_true.cpu(), c_tok, rng=gen_eval).to(device)
            z_fix = adapter(z_cpu_pert, c_tok)
            carry_diff = float((z_fix[:, :, :c_tok] - z_cpu_pert[:, :, :c_tok]).abs().max().item())
            max_carry_err = max(max_carry_err, carry_diff)

            px_true = vae.decode_01(z_true[:, :, :12])
            px_pert = vae.decode_01(z_cpu_pert[:, :, :12])
            px_fix = vae.decode_01(z_fix[:, :, :12])
            sf = 22  # exact seam frame for c_tok=7
            gt_before_psnr.append(compute_psnr(px_pert[:, :, sf:], px_true[:, :, sf:]))
            gt_after_psnr.append(compute_psnr(px_fix[:, :, sf:], px_true[:, :, sf:]))
            true_step = px_true[:, :, sf : sf + 6] - px_true[:, :, sf - 1 : sf + 5]
            pert_step = px_pert[:, :, sf : sf + 6] - px_pert[:, :, sf - 1 : sf + 5]
            fix_step = px_fix[:, :, sf : sf + 6] - px_fix[:, :, sf - 1 : sf + 5]
            gt_before_step_u8.append(float((pert_step - true_step).abs().mean().item() * 255.0))
            gt_after_step_u8.append(float((fix_step - true_step).abs().mean().item() * 255.0))

    # 2) Real Multi-Clip Continuation Pairs (held-out + unguided joins) Phase-Drift & Pixel Seam Pop Evaluation!
    eval_pairs = [p for p in cont_pairs if p.get("split") == "test"] + [p for p in cont_pairs if "noguide" in p.get("seq", "")]
    if not eval_pairs:
        eval_pairs = cont_pairs[:8]

    real_phase_mean_before, real_phase_mean_after = [], []
    real_pop_before, real_pop_after = [], []
    real_luma_step_before, real_luma_step_after = [], []

    with torch.no_grad():
        for pair in eval_pairs[:8]:
            c_tok = int(pair["ctx_tok"])
            z_win = pair["curr_window"].to(device=device, dtype=torch.float32)
            if z_win.shape[2] < c_tok + 4:
                continue
            z_sm = adapter(z_win, c_tok)
            max_carry_err = max(max_carry_err, float((z_sm[:, :, :c_tok] - z_win[:, :, :c_tok]).abs().max().item()))

            # Measure matching-phase mean drift across c_tok
            pm_b, pm_a = [], []
            for ph_i in range(5):
                src_i = [k for k in range(c_tok) if k % 5 == ph_i]
                dst_i = [k for k in range(c_tok, int(z_win.shape[2])) if k % 5 == ph_i]
                if src_i and dst_i:
                    a_tok = z_win[0, :, src_i[-1]].flatten(1).mean(dim=1)
                    b_raw = z_win[0, :, dst_i[0]].flatten(1).mean(dim=1)
                    b_sm = z_sm[0, :, dst_i[0]].flatten(1).mean(dim=1)
                    pm_b.append(float((b_raw - a_tok).abs().mean().item()))
                    pm_a.append(float((b_sm - a_tok).abs().mean().item()))
            if pm_b:
                real_phase_mean_before.append(float(np.mean(pm_b)))
                real_phase_mean_after.append(float(np.mean(pm_a)))

            # Decode seam neighborhood [c_tok - 5 : c_tok + 7] (12 tokens = 39 frames, seam at frame 17!)
            t_lo = max(0, c_tok - 5)
            # Align t_lo to multiple of 5 so H3 phase grid stays exact!
            t_lo = (t_lo // 5) * 5
            t_hi = min(int(z_win.shape[2]), t_lo + 12)
            if t_hi - t_lo >= 7:
                local_c = c_tok - t_lo
                q, r = divmod(local_c, 5)
                sf_local = 17 * q + (0 if r == 0 else (1 if r == 1 else 1 + 4 * (r - 1)))
                px_raw = vae.decode_01(z_win[:, :, t_lo:t_hi])[0]  # [3, F, H, W]
                px_sm = vae.decode_01(z_sm[:, :, t_lo:t_hi])[0]
                if 3 <= sf_local < px_raw.shape[1] - 3:
                    for px_cur, pop_list, luma_list in (
                        (px_raw, real_pop_before, real_luma_step_before),
                        (px_sm, real_pop_after, real_luma_step_after),
                    ):
                        # Max post-seam frame jump across [sf_local - 1 .. sf_local + 2] vs interior motion median
                        steps_all = (px_cur[:, 1:] - px_cur[:, :-1]).abs().mean(dim=(0, 2, 3)) * 255.0
                        seam_max = float(steps_all[sf_local - 1 : sf_local + 2].max().item())
                        med_base = max(0.25, float(steps_all.median().item()))
                        pop_list.append(seam_max / med_base)
                        luma = (0.2126 * px_cur[0] + 0.7152 * px_cur[1] + 0.0722 * px_cur[2]).mean(dim=(-2, -1)) * 255.0
                        luma_jump = float((luma[sf_local : sf_local + 3] - luma[sf_local - 1]).abs().max().item())
                        luma_list.append(luma_jump)

    metrics = {
        "elapsed_sec": round(time.time() - t0, 2),
        "num_params": sum(p.numel() for p in adapter.parameters()),
        "loss_curve": loss_curve,
        "max_carry_err": max_carry_err,
        "held_out_perturbed_seam_recovery": {
            "before_psnr_db": round(float(np.mean(gt_before_psnr)), 3),
            "after_psnr_db": round(float(np.mean(gt_after_psnr)), 3),
            "before_seam_step_err_u8": round(float(np.mean(gt_before_step_u8)), 3),
            "after_seam_step_err_u8": round(float(np.mean(gt_after_step_u8)), 3),
        },
        "real_continuation_pairs_eval": {
            "num_pairs": len(real_phase_mean_before),
            "phase_mean_drift_before": round(float(np.mean(real_phase_mean_before)), 5),
            "phase_mean_drift_after": round(float(np.mean(real_phase_mean_after)), 5),
            "seam_pop_ratio_before": round(float(np.mean(real_pop_before)), 4),
            "seam_pop_ratio_after": round(float(np.mean(real_pop_after)), 4),
            "ramp_luma_step_u8_before": round(float(np.mean(real_luma_step_before)), 4),
            "ramp_luma_step_u8_after": round(float(np.mean(real_luma_step_after)), 4),
        },
    }
    print("  Stage B2 Seam Adapter Results:", json.dumps(metrics, indent=2), flush=True)
    return adapter, metrics


def _load_dataset_bundle(dataset_path: str | Path) -> dict[str, Any]:
    try:
        bundle = torch.load(dataset_path, map_location="cpu", weights_only=True)
    except pickle.UnpicklingError as exc:
        raise pickle.UnpicklingError(
            f"Failed to safely load dataset bundle '{dataset_path}' with weights_only=True. "
            "Re-extract the bundle with tools/colab_continuity_training/extract_real_dataset.py "
            "so it contains only plain Python primitives, containers, and torch.Tensor objects."
        ) from exc
    if (
        not isinstance(bundle, dict)
        or not isinstance(bundle.get("clips"), list)
        or not isinstance(bundle.get("continuation_pairs"), list)
    ):
        raise ValueError(
            f"Malformed dataset bundle '{dataset_path}': expected a dict containing "
            "'clips' and 'continuation_pairs' lists."
        )
    return bundle


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Run full Colab GPU continuity training & evaluation.")
    parser.add_argument("--dataset", required=True, help="Path to extracted h3_real_dataset.pt bundle")
    parser.add_argument("--output-dir", required=True, help="Directory for trained .safetensors & results.json")
    parser.add_argument("--hf-cache", default="/content/hf_cache", help="Hugging Face download cache dir")
    args = parser.parse_args(argv)

    seed_everything(42)
    t_start = time.time()
    out_dir = Path(args.output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    hw = collect_hardware_telemetry()
    print("=== Hardware Telemetry ===", json.dumps(hw, indent=2), flush=True)

    bundle = _load_dataset_bundle(args.dataset)
    clips = bundle["clips"]
    cont_pairs = bundle["continuation_pairs"]
    train_latents = [c["video"].float() for c in clips if c.get("split", "train") == "train"]
    test_latents = [c["video"].float() for c in clips if c.get("split") == "test"]
    if not test_latents:
        split_at = max(1, int(len(train_latents) * 0.75))
        test_latents = train_latents[split_at:]
        train_latents = train_latents[:split_at]

    print(f"Loaded dataset: {len(train_latents)} train clips, {len(test_latents)} held-out test clips, {len(cont_pairs)} continuation pairs", flush=True)

    # Download official MiniMax H3 Video VAE (FP16) & 50-Block MiniMax H3 DiT (BF16) from Comfy-Org/MiniMax-H3
    os.environ["HF_HUB_ENABLE_HF_TRANSFER"] = "1"
    t_dl = time.time()
    print("Downloading Comfy-Org/MiniMax-H3 vae/minimax_h3_video_vae_fp16.safetensors...", flush=True)
    vae_ckpt = hf_hub_download(
        repo_id="Comfy-Org/MiniMax-H3",
        filename="vae/minimax_h3_video_vae_fp16.safetensors",
        cache_dir=args.hf_cache,
    )
    print(f"VAE ready ({time.time() - t_dl:.1f}s): {vae_ckpt}", flush=True)
    vae = StandaloneMiniMaxH3VideoVAE.from_safetensors(vae_ckpt, device=device, dtype=torch.float16)

    # Stage A1 & A2
    projector, a1_metrics = train_and_eval_photometric_projector(vae, train_latents, test_latents, device)
    calibrator, a2_metrics = train_and_eval_roundtrip_calibrator(vae, projector, train_latents, test_latents, device)

    cal_path = save_vae_calibrator_bundle(
        projector,
        calibrator,
        out_dir / VAE_CALIBRATOR_FILENAME,
        metadata={
            "trained_on": f"{hw['gpu_name']} (Google Colab)",
            "vae_checkpoint": "Comfy-Org/MiniMax-H3:vae/minimax_h3_video_vae_fp16.safetensors",
            "version": "v1",
        },
    )
    cal_mb = round(cal_path.stat().st_size / 1e6, 3)

    # Stage B2 (run before downloading 40GB DiT so disk & VRAM are clean, then Stage B1!)
    seam_adapter, b2_metrics = train_and_eval_seam_transition_adapter(
        vae, projector, train_latents, test_latents, cont_pairs, device
    )
    adap_path = save_seam_transition_adapter(
        seam_adapter,
        out_dir / SEAM_ADAPTER_FILENAME,
        metadata={
            "trained_on": f"{hw['gpu_name']} (Google Colab)",
            "window_tokens": "6",
            "version": "v1",
        },
    )
    adap_mb = round(adap_path.stat().st_size / 1e6, 3)

    # Free 5.2 GB VAE completely from GPU & CPU RAM before loading 50-block DiT so 51 GB VMs keep >30 GB free RAM!
    del vae, seam_adapter
    gc.collect()
    if torch.cuda.is_available():
        torch.cuda.empty_cache()

    # Stage B1: Download 50-Block MiniMax H3 DiT BF16 & train Rank-4 Seam-Continuity LoRA
    t_dl2 = time.time()
    print("Downloading Comfy-Org/MiniMax-H3 diffusion_models/minimax_h3_ref2va_pruned_bf16.safetensors...", flush=True)
    dit_ckpt = hf_hub_download(
        repo_id="Comfy-Org/MiniMax-H3",
        filename="diffusion_models/minimax_h3_ref2va_pruned_bf16.safetensors",
        cache_dir=args.hf_cache,
    )
    print(f"DiT ready ({time.time() - t_dl2:.1f}s): {dit_ckpt}", flush=True)

    lora_path = out_dir / SEAM_LORA_FILENAME
    b1_metrics = train_and_eval_dit_seam_lora(
        dit_ckpt, vae_ckpt, projector, train_latents, test_latents, lora_path, device
    )

    results = {
        "hardware": hw,
        "dataset_meta": bundle.get("meta", {}),
        "total_wall_sec": round(time.time() - t_start, 2),
        "artifacts": {
            VAE_CALIBRATOR_FILENAME: {"size_mb": cal_mb},
            SEAM_LORA_FILENAME: {"size_mb": b1_metrics["saved_size_mb"]},
            SEAM_ADAPTER_FILENAME: {"size_mb": adap_mb},
        },
        "stage_a1_photometric_projector": a1_metrics,
        "stage_a2_roundtrip_calibrator": a2_metrics,
        "stage_b1_dit_seam_lora": b1_metrics,
        "stage_b2_seam_transition_adapter": b2_metrics,
    }
    res_path = out_dir / "colab_training_results.json"
    res_path.write_text(json.dumps(results, indent=2), encoding="utf-8")
    print(f"\n=== ALL STAGES COMPLETE in {results['total_wall_sec']}s -> {res_path} ===", flush=True)


if __name__ == "__main__":
    main()
