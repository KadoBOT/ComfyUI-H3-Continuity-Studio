"""Evaluation utilities & CLI for MiniMax H3 continuity calibrators, adapters, and LoRAs."""

from __future__ import annotations

import argparse
import json
import math
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import numpy as np
import torch
import torch.nn.functional as F

from h3_continuity.learned_continuity import (
    PhasePhotometricProjector,
    H3LatentRoundtripCalibrator,
    H3SeamTransitionAdapter,
    load_seam_transition_adapter,
    load_vae_roundtrip_calibrator,
    srgb01_to_cielab,
    token_phases,
    STATIC_H3_RGB_BIAS,
    STATIC_H3_RGB_FACTORS,
)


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
    """Pixel quality & photometric drift metrics for ``[1, 3, F, H, W]`` in ``[0, 1]``."""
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
    if p_l.numel() > 1_000_000:
        stride = p_l.numel() // 1_000_000 + 1
        p_q = torch.quantile(p_l[::stride], q_levels)
        r_q = torch.quantile(r_l[::stride], q_levels)
    else:
        p_q = torch.quantile(p_l, q_levels)
        r_q = torch.quantile(r_l, q_levels)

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
    """Pool ``[1, 3, F, 16H, 16W]`` ViT3DDecoder output to per-token ``[1, 3, T_tok, H, W]`` sRGB."""
    _, _, f_total, hp, wp = px01.shape
    spatial_16 = F.avg_pool2d(px01[0].permute(1, 0, 2, 3), kernel_size=16, stride=16)
    tok_maps = []
    cursor = 0
    for k in range(t_tokens):
        span = 1 if (k % 5 == 0) else 4
        hi = min(f_total, cursor + span)
        lo = min(cursor, max(0, hi - 1))
        tok_maps.append(spatial_16[lo:hi].mean(dim=0))
        cursor += span
    return torch.stack(tok_maps, dim=1).unsqueeze(0)


def evaluate_photometric_pairs(
    projector: PhasePhotometricProjector,
    test_pairs: list[tuple[torch.Tensor, torch.Tensor]],
    device: torch.device,
) -> dict[str, dict[str, float]]:
    """Benchmark static ComfyUI factors vs calibrated phase linear vs gated MLP on held-out pairs."""

    def _eval(mode: str) -> dict[str, float]:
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
                de_tok = torch.sqrt(((pr_lab - gt_lab) ** 2).sum(dim=1) + 1e-12).mean(dim=(-2, -1))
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
            "delta_e76_phase0": round(float(np.mean(des_p0)), 3) if des_p0 else 0.0,
            "delta_e76_phase1_4": round(float(np.mean(des_p1)), 3) if des_p1 else 0.0,
        }

    return {
        "static_comfy_rgb_factors": _eval("static_comfy"),
        "calibrated_phase_linear": _eval("phase_linear"),
        "calibrated_phase_gated_mlp": _eval("phase_mlp"),
    }


def select_calibrator_strength(
    calibrator: H3LatentRoundtripCalibrator,
    vae: Any,
    calibration_latents: Sequence[torch.Tensor],
    *,
    candidate_strengths: Sequence[float] = (0.0, 0.35, 0.50, 0.65, 0.80, 0.95),
    sweep_hops: Sequence[int] = (1, 5, 12),
    max_clips: int = 4,
    max_tokens: int = 7,
    hf_threshold: float = 1.03,
    hf_penalty_weight: float = 8.0,
    device: torch.device | str | None = None,
) -> dict[str, Any]:
    """Sweep ``candidate_strengths`` on calibration/training rollouts and set ``calibrator.calibrated_strength`` in place.

    Strictly operates on caller-supplied calibration/training clips so held-out test clips remain uncontaminated.
    """
    candidates = [float(c) for c in candidate_strengths]
    if not candidates:
        raise ValueError("candidate_strengths must contain at least one scalar value.")
    hops = sorted({int(h) for h in sweep_hops if int(h) >= 1})
    if not hops:
        raise ValueError("sweep_hops must contain at least one positive hop index.")
    src_clips = list(calibration_latents)[: max(1, int(max_clips))]
    if not src_clips:
        raise ValueError("calibration_latents must contain at least one clip for strength calibration.")

    dev = torch.device(device) if device is not None else next(calibrator.parameters()).device
    calibrator.eval()
    max_hop = max(hops)
    hops_set = set(hops)
    val_clips = [
        z[:, :, : min(int(max_tokens), int(z.shape[2]))].to(device=dev, dtype=torch.float32)
        for z in src_clips
    ]

    sweep_results: list[dict[str, float]] = []
    best_pos_alpha: float | None = None
    best_pos_score = -1e9
    best_any_alpha = candidates[0]
    best_any_score = -1e9

    with torch.no_grad():
        val_refs = [vae.decode_01(zc) for zc in val_clips]
        val_z1s = [vae.encode_01(pr).float() for pr in val_refs]
        for cand in candidates:
            calibrator.calibrated_strength.fill_(float(cand))
            hop_psnrs: list[float] = []
            hf_pen = 0.0
            for px_r, z1_r in zip(val_refs, val_z1s):
                z_e = z1_r.clone()
                for h_i in range(1, max_hop + 1):
                    z_cal = z_e if cand == 0.0 else calibrator(z_e)
                    px_out = vae.decode_01(z_cal)
                    if h_i in hops_set:
                        mv = compute_video_metrics(px_out, px_r)
                        hop_psnrs.append(mv["psnr_db"])
                        if h_i == max_hop and mv["hf_grad_ratio"] > hf_threshold:
                            hf_pen += hf_penalty_weight * (mv["hf_grad_ratio"] - hf_threshold)
                    if h_i < max_hop:
                        z_e = vae.encode_01(px_out).float()
            mean_psnr = float(np.mean(hop_psnrs))
            score = mean_psnr - hf_pen
            sweep_results.append(
                {
                    "strength": round(cand, 4),
                    "mean_psnr_db": round(mean_psnr, 4),
                    "hf_penalty": round(hf_pen, 4),
                    "score": round(score, 4),
                }
            )
            if score > best_any_score:
                best_any_score = score
                best_any_alpha = float(cand)
            if cand > 0.0 and score > best_pos_score:
                best_pos_score = score
                best_pos_alpha = float(cand)

        chosen_alpha = best_pos_alpha if best_pos_alpha is not None else best_any_alpha
        chosen_score = best_pos_score if best_pos_alpha is not None else best_any_score
        calibrator.calibrated_strength.fill_(float(chosen_alpha))

    return {
        "calibrated_strength": round(float(chosen_alpha), 4),
        "best_score": round(float(chosen_score), 4),
        "candidates": sweep_results,
    }


def evaluate_vae_calibrator(
    projector: PhasePhotometricProjector,
    calibrator: H3LatentRoundtripCalibrator,
    vae: Any,
    test_latents: Sequence[torch.Tensor],
    *,
    eval_hops: Sequence[int] = (1, 5, 10, 20),
    max_eval_clips: int = 6,
    max_stage_a1_clips: int = 14,
    a1_eval: dict[str, dict[str, float]] | None = None,
    device: torch.device | str | None = None,
) -> dict[str, Any]:
    """Evaluate Stage A1 photometric projection and Stage A2 multi-hop VAE rollouts on held-out clips."""
    dev = torch.device(device) if device is not None else next(calibrator.parameters()).device
    projector.eval()
    calibrator.eval()

    hops = tuple(sorted({int(h) for h in eval_hops if int(h) >= 1}))
    if not hops:
        hops = (1,)
    hop_max = max(hops)

    test_list = list(test_latents)
    if a1_eval is None:
        test_pairs: list[tuple[torch.Tensor, torch.Tensor]] = []
        with torch.no_grad():
            for z in test_list[: max(0, int(max_stage_a1_clips))]:
                z_dev = z.to(device=dev, dtype=torch.float32)
                gt_srgb = pool_decoded_frames_to_tokens(vae.decode_01(z_dev), int(z_dev.shape[2]))
                test_pairs.append((z_dev.detach(), gt_srgb.detach()))
        if test_pairs:
            a1_eval = evaluate_photometric_pairs(projector, test_pairs, dev)

    eval_clips = [
        z[:, :, : min(12, int(z.shape[2]))].to(device=dev, dtype=torch.float32)
        for z in test_list[: max(0, int(max_eval_clips))]
    ]
    hop_rows: dict[int, list[dict[str, float]]] = {h: [] for h in hops}
    with torch.no_grad():
        for z_orig in eval_clips:
            px_ref = vae.decode_01(z_orig)
            z1_ref = vae.encode_01(px_ref).float()
            z_enc = z1_ref.clone()
            for hop in range(1, hop_max + 1):
                px_out = vae.decode_01(calibrator(z_enc))
                z_next_enc = vae.encode_01(px_out).float()
                if hop in hop_rows:
                    m = compute_video_metrics(px_out, px_ref)
                    m["latent_mse"] = round(float(F.mse_loss(z_next_enc, z1_ref).item()), 5)
                    hop_rows[hop].append(m)
                z_enc = z_next_enc

    a1_mlp = a1_eval["calibrated_phase_gated_mlp"] if a1_eval else None
    max_rows = hop_rows[hop_max]
    return {
        "calibrated_strength": round(float(calibrator.calibrated_strength.item()), 4),
        "stage_a1_psnr_db": a1_mlp["psnr_db"] if a1_mlp else None,
        "stage_a1_r2": a1_mlp["r2"] if a1_mlp else None,
        "stage_a1_delta_e76": a1_mlp["delta_e76_overall"] if a1_mlp else None,
        f"stage_a2_hop{hop_max}_psnr_db": round(float(np.mean([r["psnr_db"] for r in max_rows])), 4) if max_rows else None,
        f"stage_a2_hop{hop_max}_ssim": round(float(np.mean([r["ssim"] for r in max_rows])), 4) if max_rows else None,
        f"stage_a2_hop{hop_max}_delta_e76": round(float(np.mean([r["delta_e76"] for r in max_rows])), 4) if max_rows else None,
        f"stage_a2_hop{hop_max}_latent_mse": round(float(np.mean([r["latent_mse"] for r in max_rows])), 4) if max_rows else None,
    }


def simulate_continuation_seam_artifact(
    z_clean: torch.Tensor,
    ctx_tok: int,
    *,
    rng: torch.Generator | None = None,
) -> torch.Tensor:
    """Synthesize a continuation seam freeze + channel shift/scale drift starting at ``ctx_tok``."""
    z_pert = z_clean.clone()
    _, c, t_total, _, _ = z_clean.shape
    c_tok = int(ctx_tok)
    post_len = t_total - c_tok
    if post_len <= 1:
        return z_pert

    if rng is None:
        freeze_mix = float(torch.rand(()).item()) * 0.55 + 0.25
        ch_shift = torch.randn((1, c, 1, 1, 1), device=z_clean.device, dtype=torch.float32) * 0.14
        ch_scale = 1.0 + torch.randn((1, c, 1, 1, 1), device=z_clean.device, dtype=torch.float32) * 0.08
    else:
        freeze_mix = float(torch.rand((), generator=rng).item()) * 0.55 + 0.25
        ch_shift = torch.randn((1, c, 1, 1, 1), generator=rng, dtype=torch.float32).to(z_clean.device) * 0.14
        ch_scale = 1.0 + torch.randn((1, c, 1, 1, 1), generator=rng, dtype=torch.float32).to(z_clean.device) * 0.08

    z_pert[:, :, c_tok] = (1.0 - freeze_mix) * z_clean[:, :, c_tok] + freeze_mix * z_clean[:, :, c_tok - 1]
    taper = torch.exp(-0.22 * torch.arange(post_len, device=z_clean.device, dtype=torch.float32)).view(
        1, 1, post_len, 1, 1
    )
    z_pert[:, :, c_tok:] = (z_pert[:, :, c_tok:] * (1.0 + (ch_scale - 1.0) * taper)) + ch_shift * taper
    return z_pert


def evaluate_seam_adapter(
    adapter: H3SeamTransitionAdapter,
    vae: Any,
    test_latents: Sequence[torch.Tensor],
    cont_pairs: Sequence[dict[str, Any]] | None = None,
    *,
    max_eval_clips: int = 6,
    max_real_pairs: int = 8,
    seed: int = 2026,
    device: torch.device | str | None = None,
) -> dict[str, float | None]:
    """Evaluate ``H3SeamTransitionAdapter`` on perturbed held-out clips and real continuation pairs.

    Emits all seven metrics tracked in ``h3_continuity/weights/manifest.json``. When ``cont_pairs`` is
    empty or yields no valid pairs, perturbed-seam metrics are still computed and real-pair metrics are
    returned as ``None`` (serialized as JSON ``null``).
    """
    dev = torch.device(device) if device is not None else next(adapter.parameters()).device
    adapter.eval()

    max_clips_n = max(0, int(max_eval_clips))
    max_pairs_n = max(0, int(max_real_pairs))
    test_long = [z for z in test_latents if int(z.shape[2]) >= 14][:max_clips_n]

    gen_eval = torch.Generator(device="cpu").manual_seed(int(seed))
    gt_before_psnr: list[float] = []
    gt_after_psnr: list[float] = []
    max_carry_err = 0.0

    with torch.no_grad():
        for z_true in test_long:
            c_tok = 7
            z_true_dev = z_true.to(device=dev, dtype=torch.float32)
            z_pert = simulate_continuation_seam_artifact(z_true.cpu().float(), c_tok, rng=gen_eval).to(dev)
            z_fix = adapter(z_pert, c_tok)
            carry_diff = float((z_fix[:, :, :c_tok] - z_pert[:, :, :c_tok]).abs().max().item())
            max_carry_err = max(max_carry_err, carry_diff)

            px_true = vae.decode_01(z_true_dev[:, :, :12])
            px_pert = vae.decode_01(z_pert[:, :, :12])
            px_fix = vae.decode_01(z_fix[:, :, :12])
            f_total = int(px_true.shape[2])
            sf = 22 if f_total > 22 else max(1, min(f_total - 1, int(round(f_total * (c_tok / 12.0)))))
            gt_before_psnr.append(compute_psnr(px_pert[:, :, sf:], px_true[:, :, sf:]))
            gt_after_psnr.append(compute_psnr(px_fix[:, :, sf:], px_true[:, :, sf:]))

    pairs_all = list(cont_pairs or [])
    eval_pairs = [p for p in pairs_all if p.get("split") == "test"] + [
        p for p in pairs_all if p.get("split") != "test" and "noguide" in str(p.get("seq", ""))
    ]
    if not eval_pairs:
        eval_pairs = pairs_all

    real_pop_before: list[float] = []
    real_pop_after: list[float] = []
    real_luma_step_before: list[float] = []
    real_luma_step_after: list[float] = []

    with torch.no_grad():
        for pair in eval_pairs[:max_pairs_n]:
            c_tok = int(pair["ctx_tok"])
            z_win = pair["curr_window"].to(device=dev, dtype=torch.float32)
            if int(z_win.shape[2]) < c_tok + 4:
                continue
            z_sm = adapter(z_win, c_tok)
            max_carry_err = max(
                max_carry_err,
                float((z_sm[:, :, :c_tok] - z_win[:, :, :c_tok]).abs().max().item()),
            )

            t_lo = (max(0, c_tok - 5) // 5) * 5
            t_hi = min(int(z_win.shape[2]), t_lo + 12)
            if t_hi - t_lo >= 7:
                local_c = c_tok - t_lo
                q, r = divmod(local_c, 5)
                sf_local = 17 * q + (0 if r == 0 else (1 if r == 1 else 1 + 4 * (r - 1)))
                px_raw = vae.decode_01(z_win[:, :, t_lo:t_hi])[0]
                px_sm = vae.decode_01(z_sm[:, :, t_lo:t_hi])[0]
                if 3 <= sf_local < int(px_raw.shape[1]) - 3:
                    for px_cur, pop_list, luma_list in (
                        (px_raw, real_pop_before, real_luma_step_before),
                        (px_sm, real_pop_after, real_luma_step_after),
                    ):
                        steps_all = (px_cur[:, 1:] - px_cur[:, :-1]).abs().mean(dim=(0, 2, 3)) * 255.0
                        seam_max = float(steps_all[sf_local - 1 : sf_local + 2].max().item())
                        med_base = max(0.25, float(steps_all.median().item()))
                        pop_list.append(seam_max / med_base)
                        luma = (
                            0.2126 * px_cur[0] + 0.7152 * px_cur[1] + 0.0722 * px_cur[2]
                        ).mean(dim=(-2, -1)) * 255.0
                        luma_jump = float((luma[sf_local : sf_local + 3] - luma[sf_local - 1]).abs().max().item())
                        luma_list.append(luma_jump)

    return {
        "max_carry_err": max_carry_err,
        "perturbed_seam_psnr_db_before": round(float(np.mean(gt_before_psnr)), 3) if gt_before_psnr else None,
        "perturbed_seam_psnr_db_after": round(float(np.mean(gt_after_psnr)), 3) if gt_after_psnr else None,
        "real_pairs_seam_pop_ratio_before": round(float(np.mean(real_pop_before)), 4) if real_pop_before else None,
        "real_pairs_seam_pop_ratio_after": round(float(np.mean(real_pop_after)), 4) if real_pop_after else None,
        "real_pairs_luma_step_u8_before": round(float(np.mean(real_luma_step_before)), 4) if real_luma_step_before else None,
        "real_pairs_luma_step_u8_after": round(float(np.mean(real_luma_step_after)), 4) if real_luma_step_after else None,
    }


def evaluate_artifact_on_dataset(
    recipe_path: str | Path,
    artifact_path: str | Path,
    dataset_path: str | Path,
    *,
    hf_cache_dir: str | None = None,
    precision: str | None = None,
) -> dict[str, Any]:
    """Run dataset-backed VAE evaluation on a saved ``vae_calibrator`` or ``seam_adapter`` artifact."""
    from tools.training.config import load_recipe, resolve_runtime_plan
    from tools.training.h3_standalone_models import StandaloneMiniMaxH3VideoVAE
    from tools.training.train import _download_checkpoint, _load_dataset_splits, _precision_to_torch_dtype

    recipe = load_recipe(recipe_path)
    src = Path(artifact_path)
    if not src.is_file():
        raise FileNotFoundError(f"Artifact not found: {src}")

    if recipe.kind not in ("vae_calibrator", "seam_adapter"):
        raise NotImplementedError(
            f"Dataset-backed evaluation is supported for 'vae_calibrator' and 'seam_adapter' recipes, got {recipe.kind!r}."
        )

    plan = resolve_runtime_plan(
        recipe,
        overrides={
            "hf_cache_dir": hf_cache_dir,
            "precision": precision,
        },
    )
    device = torch.device(plan.device)
    vae_dtype = _precision_to_torch_dtype(plan.precision)
    _, test_clips, train_pairs, test_pairs, _ = _load_dataset_splits(dataset_path, recipe=recipe)
    test_latents = [c["video"] for c in test_clips]
    cont_pairs = [p for p in test_pairs if p.get("lineage_verified", True)]
    if not cont_pairs:
        cont_pairs = [p for p in train_pairs if p.get("lineage_verified", True)]
    vae_ckpt = _download_checkpoint(recipe.base_checkpoints["vae"], plan.hf_cache_dir)
    vae = StandaloneMiniMaxH3VideoVAE.from_safetensors(vae_ckpt, device=device, dtype=vae_dtype)

    ev = recipe.evaluation
    if recipe.kind == "vae_calibrator":
        projector, calibrator = load_vae_roundtrip_calibrator(src, use_cache=False)
        projector = projector.to(device).eval()
        calibrator = calibrator.to(device).eval()
        eval_hops = tuple(int(h) for h in ev.get("eval_hops", (1, 5, 10, 20)))
        return evaluate_vae_calibrator(
            projector,
            calibrator,
            vae,
            test_latents,
            eval_hops=eval_hops,
            max_eval_clips=int(ev.get("max_eval_clips", 6)),
            device=device,
        )

    adapter = load_seam_transition_adapter(src, use_cache=False).to(device).eval()
    return evaluate_seam_adapter(
        adapter,
        vae,
        test_latents,
        cont_pairs,
        max_eval_clips=int(ev.get("max_eval_clips", 6)),
        max_real_pairs=int(ev.get("max_real_pairs", 8)),
        device=device,
    )


def evaluate_artifact_cpu_invariants(recipe_path: Any, artifact_path: str | Path) -> dict[str, Any]:
    """Run fast CPU structural & invariant checks on a trained artifact without downloading checkpoints."""
    from safetensors.torch import load_file

    from tools.training.config import TrainingRecipe, load_recipe
    from tools.training.package import sha256_file, validate_comfyui_lora_keys

    recipe = recipe_path if isinstance(recipe_path, TrainingRecipe) else load_recipe(recipe_path)
    src = Path(artifact_path)
    if not src.is_file():
        raise FileNotFoundError(f"Artifact not found: {src}")

    report: dict[str, Any] = {
        "recipe": recipe.name,
        "kind": recipe.kind,
        "artifact": str(src),
        "size_bytes": src.stat().st_size,
        "sha256": sha256_file(src),
    }

    if recipe.kind == "dit_lora":
        sd = load_file(str(src), device="cpu")
        lora_info = validate_comfyui_lora_keys(
            sd,
            expected_blocks=recipe.model.get("target_blocks"),
            expected_projections=recipe.model.get("target_projections"),
            expected_rank=recipe.model.get("lora_rank"),
        )
        all_finite = all(bool(torch.isfinite(t).all()) for t in sd.values())
        report.update({"all_finite": all_finite, "lora": lora_info})
    elif recipe.kind == "vae_calibrator":
        sd = load_file(str(src), device="cpu")
        tensors_finite = all(bool(torch.isfinite(t).all()) for t in sd.values())
        projector, calibrator = load_vae_roundtrip_calibrator(src, use_cache=False)
        z = torch.randn(1, 24, 12, 8, 8)
        proj_out = projector.project_srgb01(z)
        out = calibrator(z, preserve_prefix_tokens=5)
        report.update(
            {
                "all_finite": bool(
                    tensors_finite and bool(torch.isfinite(proj_out).all()) and bool(torch.isfinite(out).all())
                ),
                "prefix_preserved": bool(torch.equal(out[:, :, :5], z[:, :, :5])),
                "calibrated_strength": round(float(calibrator.calibrated_strength.item()), 4),
            }
        )
    elif recipe.kind == "seam_adapter":
        sd = load_file(str(src), device="cpu")
        tensors_finite = all(bool(torch.isfinite(t).all()) for t in sd.values())
        adapter = load_seam_transition_adapter(src, use_cache=False)
        z = torch.randn(1, 24, 17, 8, 8)
        out = adapter(z, ctx_tok=7, ending_tokens=2)
        carry_err = float((out[:, :, :7] - z[:, :, :7]).abs().max().item())
        end_err = float((out[:, :, -2:] - z[:, :, -2:]).abs().max().item())
        report.update(
            {
                "all_finite": bool(tensors_finite and bool(torch.isfinite(out).all())),
                "max_carry_err": carry_err,
                "max_ending_err": end_err,
            }
        )
    return report


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Evaluate a trained H3 continuity weight artifact.")
    parser.add_argument("--config", required=True, help="Path to YAML recipe in configs/training/")
    parser.add_argument("--artifact", required=True, help="Path to .safetensors artifact to evaluate")
    parser.add_argument("--dataset", help="Optional path to extracted .pt dataset bundle for dataset-backed evaluation")
    parser.add_argument("--hf-cache", help="Override runtime.hf_cache_dir for checkpoint downloads")
    parser.add_argument("--precision", choices=["auto", "bf16", "fp16", "fp32"], help="Override runtime.precision")
    parser.add_argument("--output", help="Optional path to write JSON evaluation report")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    report = evaluate_artifact_cpu_invariants(args.config, args.artifact)
    if args.dataset:
        report["dataset"] = str(args.dataset)
        report["metrics"] = evaluate_artifact_on_dataset(
            args.config,
            args.artifact,
            args.dataset,
            hf_cache_dir=args.hf_cache,
            precision=args.precision,
        )
    text = json.dumps(report, indent=2)
    if args.output:
        out = Path(args.output)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(text + "\n", encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
