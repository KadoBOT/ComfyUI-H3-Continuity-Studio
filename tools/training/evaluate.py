"""Evaluation utilities & CLI for MiniMax H3 continuity calibrators, adapters, and LoRAs."""

from __future__ import annotations

import argparse
import dataclasses
import json
import math
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import numpy as np
import torch
import torch.nn as nn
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
from tools.training.h3_standalone_models import _call_linear_safe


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
) -> dict[str, dict[str, float]] | None:
    """Benchmark static ComfyUI factors vs calibrated phase linear vs gated MLP on held-out pairs."""
    if not test_pairs:
        return None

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
                    if px_out.shape[2] != px_r.shape[2]:
                        raise ValueError(
                            f"VAE round-trip frame count mismatch in select_calibrator_strength "
                            f"(strength={cand}, hop={h_i}): decoded {px_out.shape[2]} frames "
                            f"vs reference {px_r.shape[2]} frames (latent tokens={z_cal.shape[2]})."
                        )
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

        chosen_alpha = best_any_alpha
        chosen_score = best_any_score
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
    details_out: dict[str, Any] | None = None,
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
    baseline_hop_rows: dict[int, list[dict[str, float]]] = {h: [] for h in hops}
    hop_rows: dict[int, list[dict[str, float]]] = {h: [] for h in hops}
    is_identity_strength = float(calibrator.calibrated_strength.item()) == 0.0

    def _rollout_clip(
        z1_ref: torch.Tensor,
        px_ref: torch.Tensor,
        *,
        apply_calibrator: bool,
        target_rows: dict[int, list[dict[str, float]]],
    ) -> None:
        z_enc = z1_ref.clone()
        for hop in range(1, hop_max + 1):
            z_step = calibrator(z_enc) if apply_calibrator else z_enc
            px_out = vae.decode_01(z_step)
            if px_out.shape[2] != px_ref.shape[2]:
                raise ValueError(
                    f"VAE round-trip frame count mismatch in evaluate_vae_calibrator "
                    f"(hop={hop}): decoded {px_out.shape[2]} frames "
                    f"vs reference {px_ref.shape[2]} frames (latent tokens={z_enc.shape[2]})."
                )
            z_next_enc = vae.encode_01(px_out).float()
            if hop in target_rows:
                m = compute_video_metrics(px_out, px_ref)
                m["latent_mse"] = round(float(F.mse_loss(z_next_enc, z1_ref).item()), 5)
                target_rows[hop].append(m)
            z_enc = z_next_enc

    with torch.no_grad():
        for z_orig in eval_clips:
            px_ref = vae.decode_01(z_orig)
            z1_ref = vae.encode_01(px_ref).float()
            _rollout_clip(z1_ref, px_ref, apply_calibrator=False, target_rows=baseline_hop_rows)
            if is_identity_strength:
                for hop in hops:
                    hop_rows[hop].append(dict(baseline_hop_rows[hop][-1]))
            else:
                _rollout_clip(z1_ref, px_ref, apply_calibrator=True, target_rows=hop_rows)

    def _summarize_hops(rows_by_hop: dict[int, list[dict[str, float]]]) -> dict[str, dict[str, float]]:
        summary_by_hop: dict[str, dict[str, float]] = {}
        for hop in hops:
            rows = rows_by_hop[hop]
            if rows:
                summary_by_hop[str(hop)] = {
                    "psnr_db": round(float(np.mean([r["psnr_db"] for r in rows])), 4),
                    "ssim": round(float(np.mean([r["ssim"] for r in rows])), 4),
                    "delta_e76": round(float(np.mean([r["delta_e76"] for r in rows])), 4),
                    "latent_mse": round(float(np.mean([r["latent_mse"] for r in rows])), 4),
                    "hf_grad_ratio": round(float(np.mean([r["hf_grad_ratio"] for r in rows])), 4),
                }
        return summary_by_hop

    if details_out is not None:
        details_out["clips_evaluated"] = len(eval_clips)
        details_out["stage_a1"] = a1_eval
        details_out["baseline_hops"] = _summarize_hops(baseline_hop_rows)
        details_out["hops"] = _summarize_hops(hop_rows)

    a1_mlp = a1_eval["calibrated_phase_gated_mlp"] if a1_eval else None
    max_rows = hop_rows[hop_max]
    base_max_rows = baseline_hop_rows[hop_max]

    def _mean_metric(rows: list[dict[str, float]], key: str) -> float | None:
        return round(float(np.mean([r[key] for r in rows])), 4) if rows else None

    psnr_before = _mean_metric(base_max_rows, "psnr_db")
    psnr_after = _mean_metric(max_rows, "psnr_db")
    ssim_before = _mean_metric(base_max_rows, "ssim")
    ssim_after = _mean_metric(max_rows, "ssim")
    de76_before = _mean_metric(base_max_rows, "delta_e76")
    de76_after = _mean_metric(max_rows, "delta_e76")
    lmse_before = _mean_metric(base_max_rows, "latent_mse")
    lmse_after = _mean_metric(max_rows, "latent_mse")

    return {
        "calibrated_strength": round(float(calibrator.calibrated_strength.item()), 4),
        "stage_a1_psnr_db": a1_mlp["psnr_db"] if a1_mlp else None,
        "stage_a1_r2": a1_mlp["r2"] if a1_mlp else None,
        "stage_a1_delta_e76": a1_mlp["delta_e76_overall"] if a1_mlp else None,
        f"stage_a2_hop{hop_max}_psnr_db": psnr_after,
        f"stage_a2_hop{hop_max}_ssim": ssim_after,
        f"stage_a2_hop{hop_max}_delta_e76": de76_after,
        f"stage_a2_hop{hop_max}_latent_mse": lmse_after,
        f"stage_a2_hop{hop_max}_psnr_db_before": psnr_before,
        f"stage_a2_hop{hop_max}_psnr_db_after": psnr_after,
        f"stage_a2_hop{hop_max}_ssim_before": ssim_before,
        f"stage_a2_hop{hop_max}_ssim_after": ssim_after,
        f"stage_a2_hop{hop_max}_delta_e76_before": de76_before,
        f"stage_a2_hop{hop_max}_delta_e76_after": de76_after,
        f"stage_a2_hop{hop_max}_latent_mse_before": lmse_before,
        f"stage_a2_hop{hop_max}_latent_mse_after": lmse_after,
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
    details_out: dict[str, Any] | None = None,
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
    max_carry_err: float | None = None

    with torch.no_grad():
        for z_true in test_long:
            c_tok = 7
            z_true_dev = z_true.to(device=dev, dtype=torch.float32)
            z_pert = simulate_continuation_seam_artifact(z_true.cpu().float(), c_tok, rng=gen_eval).to(dev)
            z_fix = adapter(z_pert, c_tok)
            carry_diff = float((z_fix[:, :, :c_tok] - z_pert[:, :, :c_tok]).abs().max().item())
            max_carry_err = carry_diff if max_carry_err is None else max(max_carry_err, carry_diff)

            eval_end = min(int(z_true_dev.shape[2]), max(12, c_tok + int(adapter.window_tokens)))
            px_true = vae.decode_01(z_true_dev[:, :, :eval_end])
            px_pert = vae.decode_01(z_pert[:, :, :eval_end])
            px_fix = vae.decode_01(z_fix[:, :, :eval_end])
            f_total = int(px_true.shape[2])
            sf = 22 if f_total > 22 else max(1, min(f_total - 1, int(round(f_total * (c_tok / float(eval_end))))))
            gt_before_psnr.append(compute_psnr(px_pert[:, :, sf:], px_true[:, :, sf:]))
            gt_after_psnr.append(compute_psnr(px_fix[:, :, sf:], px_true[:, :, sf:]))

    from tools.training.dataset import is_partial_patch_pair

    pairs_all = [p for p in (cont_pairs or []) if not is_partial_patch_pair(p)]
    eval_pairs = [p for p in pairs_all if p.get("split") == "test"]
    used_train_pair_fallback = False
    if not eval_pairs and pairs_all:
        eval_pairs = pairs_all
        used_train_pair_fallback = True

    real_pop_before: list[float] = []
    real_pop_after: list[float] = []
    real_luma_step_before: list[float] = []
    real_luma_step_after: list[float] = []
    real_pairs_evaluated = 0

    with torch.no_grad():
        for pair in eval_pairs[:max_pairs_n]:
            c_tok = int(pair["ctx_tok"])
            z_win = pair["curr_window"].to(device=dev, dtype=torch.float32)
            if int(z_win.shape[2]) < c_tok + 4:
                continue
            real_pairs_evaluated += 1
            z_sm = adapter(z_win, c_tok)
            pair_carry_diff = float((z_sm[:, :, :c_tok] - z_win[:, :, :c_tok]).abs().max().item())
            max_carry_err = pair_carry_diff if max_carry_err is None else max(max_carry_err, pair_carry_diff)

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

    if details_out is not None:
        details_out["clips_evaluated"] = len(test_long)
        details_out["real_pairs_evaluated"] = real_pairs_evaluated
        details_out["used_train_pair_fallback"] = used_train_pair_fallback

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
    **kwargs: Any,
) -> dict[str, Any]:
    """Compatibility wrapper delegating directly to :func:`evaluate_artifact_dataset`.

    Returns the structured dataset evaluation envelope (with flat scalar metrics under
    ``report["summary"]``), which :func:`tools.training.package.extract_metrics_payload`
    and :func:`tools.training.package.package_artifact` unwrap automatically.
    """
    runtime_overrides = dict(kwargs.pop("runtime_overrides", None) or {})
    if hf_cache_dir is not None:
        runtime_overrides["hf_cache_dir"] = hf_cache_dir
    if precision is not None:
        runtime_overrides["precision"] = precision
    return evaluate_artifact_dataset(
        recipe_path,
        artifact_path,
        dataset_path,
        runtime_overrides=runtime_overrides or None,
        **kwargs,
    )


def _extract_dit_projection_dims(
    dit_model: Any,
    target_blocks: list[int] | tuple[int, ...],
    target_projs: list[str] | tuple[str, ...],
) -> dict[str, tuple[int, int]] | None:
    """Derive ``{projection: (in_features, out_features)}`` from a DiT model's target attention layers."""
    if not target_blocks:
        return None
    blocks = getattr(dit_model, "blocks", None)
    if blocks is None:
        return None
    first_block = blocks[int(target_blocks[0])]
    attn = getattr(first_block, "attn", None)
    if attn is None:
        return None
    dims: dict[str, tuple[int, int]] = {}
    for proj_name in target_projs:
        mod = getattr(attn, str(proj_name), None)
        in_f = getattr(mod, "in_features", None)
        out_f = getattr(mod, "out_features", None)
        if in_f is not None and out_f is not None:
            dims[str(proj_name)] = (int(in_f), int(out_f))
    return dims or None


def evaluate_artifact_cpu_invariants(
    recipe_path: Any,
    artifact_path: str | Path,
    *,
    expected_projection_dims: dict[str, tuple[int, int]] | None = None,
) -> dict[str, Any]:
    """Run fast CPU structural & invariant checks on a trained artifact without downloading checkpoints."""
    from safetensors.torch import load_file

    from tools.training.config import TrainingRecipe, load_recipe
    from tools.training.package import _expected_lora_projection_dims, sha256_file, validate_comfyui_lora_keys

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

    invariants_passed = True
    if recipe.kind == "dit_lora":
        sd = load_file(str(src), device="cpu")
        expected_alpha = (
            float(recipe.model.get("lora_alpha", recipe.model["lora_rank"]))
            if "lora_alpha" in recipe.model or "lora_rank" in recipe.model
            else None
        )
        resolved_proj_dims = (
            expected_projection_dims
            if expected_projection_dims is not None
            else _expected_lora_projection_dims(recipe)
        )
        lora_info = validate_comfyui_lora_keys(
            sd,
            expected_blocks=recipe.model.get("target_blocks"),
            expected_projections=recipe.model.get("target_projections"),
            expected_rank=recipe.model.get("lora_rank"),
            expected_alpha=expected_alpha,
            expected_projection_dims=resolved_proj_dims,
        )
        all_finite = all(bool(torch.isfinite(t).all()) for t in sd.values())
        invariants_passed = bool(all_finite)
        report.update({"all_finite": all_finite, "lora": lora_info})
    elif recipe.kind == "vae_calibrator":
        sd = load_file(str(src), device="cpu")
        tensors_finite = all(bool(torch.isfinite(t).all()) for t in sd.values())
        projector, calibrator = load_vae_roundtrip_calibrator(src, use_cache=False)
        z = torch.randn(1, 24, 12, 8, 8)
        proj_out = projector.project_srgb01(z)
        out = calibrator(z, preserve_prefix_tokens=5)
        all_finite = bool(
            tensors_finite and bool(torch.isfinite(proj_out).all()) and bool(torch.isfinite(out).all())
        )
        prefix_preserved = bool(torch.equal(out[:, :, :5], z[:, :, :5]))
        invariants_passed = bool(all_finite and prefix_preserved)
        report.update(
            {
                "all_finite": all_finite,
                "prefix_preserved": prefix_preserved,
                "calibrated_strength": round(float(calibrator.calibrated_strength.item()), 4),
            }
        )
    elif recipe.kind == "seam_adapter":
        sd = load_file(str(src), device="cpu")
        tensors_finite = all(bool(torch.isfinite(t).all()) for t in sd.values())
        adapter = load_seam_transition_adapter(src, use_cache=False)
        z = torch.randn(1, 24, 17, 8, 8)
        out = adapter(z, ctx_tok=7, ending_tokens=2)
        all_finite = bool(tensors_finite and bool(torch.isfinite(out).all()))
        carry_err = float((out[:, :, :7] - z[:, :, :7]).abs().max().item())
        end_err = float((out[:, :, -2:] - z[:, :, -2:]).abs().max().item())
        invariants_passed = bool(all_finite and carry_err == 0.0 and end_err == 0.0)
        report.update(
            {
                "all_finite": all_finite,
                "max_carry_err": carry_err,
                "max_ending_err": end_err,
            }
        )
    report["invariants_passed"] = invariants_passed
    return report


def _precision_to_torch_dtype(precision: str) -> torch.dtype:
    from tools.training.h3_standalone_models import precision_to_torch_dtype

    return precision_to_torch_dtype(precision)


def _resolve_checkpoint_path(
    spec: str,
    cache_dir: str,
    override_path: str | Path | None = None,
) -> str:
    if override_path is not None:
        p = Path(override_path)
        if not p.is_file():
            raise FileNotFoundError(f"Checkpoint override not found: {p}")
        return str(p)
    from tools.training.train import _download_checkpoint

    return _download_checkpoint(spec, cache_dir)


def _load_eval_splits(
    dataset_path: str | Path,
    *,
    recipe: Any | None = None,
) -> tuple[list[torch.Tensor], list[dict[str, Any]], dict[str, Any]]:
    """Load held-out test clips and continuation pairs from a ``.pt`` bundle or dataset directory."""
    path = Path(dataset_path)
    if not path.exists():
        raise FileNotFoundError(f"Dataset path not found: {path}")
    from tools.training.dataset import is_partial_patch_clip, is_partial_patch_pair
    from tools.training.train import _load_dataset_splits

    train_clips, test_clips, train_pairs, test_pairs, dataset_summary = _load_dataset_splits(
        path,
        recipe=recipe,
    )
    full_test_clips = [c for c in test_clips if not is_partial_patch_clip(c)]
    full_train_clips = [c for c in train_clips if not is_partial_patch_clip(c)]
    used_train_clips_fallback = (not full_test_clips) and bool(full_train_clips)
    selected_clips = full_test_clips if full_test_clips else full_train_clips
    test_latents = [c["video"] for c in selected_clips]
    cont_pairs = [
        p for p in test_pairs if p.get("lineage_verified", True) and not is_partial_patch_pair(p)
    ]
    used_train_pairs_fallback = False
    if not cont_pairs:
        cont_pairs = [
            p for p in train_pairs if p.get("lineage_verified", True) and not is_partial_patch_pair(p)
        ]
        used_train_pairs_fallback = bool(cont_pairs)

    summary = dict(dataset_summary)
    summary["used_train_clips_fallback"] = used_train_clips_fallback
    summary["used_train_pairs_fallback"] = used_train_pairs_fallback
    return test_latents, cont_pairs, summary


class _LoRALinearEvalSidecar(nn.Module):
    """Read-only LoRA sidecar wrapper matching ``train.py`` evaluation semantics."""

    def __init__(
        self,
        base: nn.Module,
        down_weight: torch.Tensor,
        up_weight: torch.Tensor,
        alpha: float,
    ):
        super().__init__()
        self.base = base
        self.rank = int(down_weight.shape[0])
        self.alpha = float(alpha)
        self.scale = self.alpha / max(1, self.rank)
        self.register_buffer("lora_down", down_weight.detach().float())
        self.register_buffer("lora_up", up_weight.detach().float())
        self.enabled = True

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        base_out = _call_linear_safe(self.base, x)
        if not self.enabled:
            return base_out
        delta = F.linear(F.linear(x.float(), self.lora_down), self.lora_up) * self.scale
        return base_out + delta.to(base_out.dtype)


from tools.training.gates import DIT_LORA_EULER_METRIC_KEYS


def valid_dit_ctx_tokens(t_len: int, ctx_choices: Sequence[int]) -> list[int]:
    """Return all valid context token lengths ``1 <= c < t_len`` (with clamped fallback; ``[]`` if ``t_len <= 1``)."""
    t_int = int(t_len)
    if t_int <= 1:
        return []
    valid = [int(c) for c in ctx_choices if 1 <= int(c) < t_int]
    if valid:
        return valid
    fallback = min(int(c) for c in ctx_choices) if ctx_choices else 7
    return [max(1, min(fallback, t_int - 1))]


def prepare_dit_eval_items(
    clip_latents: Sequence[torch.Tensor],
    continuation_pairs: Sequence[dict[str, Any]],
    *,
    spatial_tile_cap: tuple[int, int],
    max_tokens: int = 22,
    seam_span_tokens: int = 4,
    max_eval_windows: int = 8,
) -> list[tuple[torch.Tensor, int | None]]:
    """Prepare held-out DiT evaluation windows up to ``max_tokens`` with verified continuation-pair fallback."""
    h_cap, w_cap = int(spatial_tile_cap[0]), int(spatial_tile_cap[1])
    t_cap = max(12, int(max_tokens))
    limit = max(0, int(max_eval_windows))
    if limit == 0:
        return []

    eval_items: list[tuple[torch.Tensor, int | None]] = []
    for z in clip_latents:
        t_len, h_len, w_len = int(z.shape[2]), int(z.shape[3]), int(z.shape[4])
        if t_len < 12 or h_len < 2 or w_len < 2:
            continue
        t_keep = min(t_cap, t_len)
        h_even = min(h_cap, h_len) - (min(h_cap, h_len) % 2)
        w_even = min(w_cap, w_len) - (min(w_cap, w_len) % 2)
        if h_even >= 2 and w_even >= 2:
            eval_items.append((z[:, :, :t_keep, :h_even, :w_even].float(), None))
            if len(eval_items) >= limit:
                return eval_items

    if eval_items:
        return eval_items

    from tools.training.dataset import is_partial_patch_pair

    for p in continuation_pairs:
        if not p.get("lineage_verified", True) or is_partial_patch_pair(p):
            continue
        z = p["curr_window"]
        c_tok = int(p.get("ctx_tok", 0))
        t_len, h_len, w_len = int(z.shape[2]), int(z.shape[3]), int(z.shape[4])
        if c_tok < 2 or t_len <= c_tok or h_len < 2 or w_len < 2:
            continue
        h_even = min(h_cap, h_len) - (min(h_cap, h_len) % 2)
        w_even = min(w_cap, w_len) - (min(w_cap, w_len) % 2)
        if h_even >= 2 and w_even >= 2:
            t_pair_cap = min(t_len, max(12, int(max_tokens), c_tok + int(seam_span_tokens) + 1))
            eval_items.append((z[:, :, :t_pair_cap, :h_even, :w_even].float(), c_tok))
            if len(eval_items) >= limit:
                break

    return eval_items


def evaluate_dit_lora_windows(
    dit_model: Any,
    eval_items: Sequence[tuple[torch.Tensor, int | None]],
    *,
    ctx_choices: Sequence[int],
    eval_sigmas: Sequence[float],
    euler_sigmas: Sequence[float],
    device: torch.device,
) -> dict[str, float]:
    """Shared DiT LoRA evaluation kernel computing single-step RF and multi-step Euler rollout metrics."""
    rf_losses: list[float] = []
    x0_mses: list[float] = []
    vel_errs: list[float] = []
    euler_x0_mses: list[float] = []
    euler_vel_errs: list[float] = []
    euler_hf_ratios: list[float] = []

    was_training = bool(getattr(dit_model, "training", False))
    if hasattr(dit_model, "eval") and callable(dit_model.eval):
        dit_model.eval()
    try:
        with torch.no_grad():
            for wi, (z0_cpu, explicit_c_eval) in enumerate(eval_items):
                z0 = z0_cpu.to(device)
                t_len = int(z0.shape[2])
                eval_ctx_list = (
                    [int(explicit_c_eval)]
                    if explicit_c_eval is not None and 1 <= int(explicit_c_eval) < t_len
                    else valid_dit_ctx_tokens(t_len, ctx_choices)
                )
                for c_eval in eval_ctx_list:
                    eval_span = min(4, t_len - c_eval)
                    if eval_span <= 0:
                        continue
                    mask = torch.ones((1, 1, t_len, z0.shape[3], z0.shape[4]), device=device)
                    mask[:, :, :c_eval] = 0.0
                    for sv in eval_sigmas:
                        gen = torch.Generator(device="cpu").manual_seed(1000 + wi * 31 + c_eval * 7 + int(sv * 100))
                        eps = torch.randn(z0.shape, generator=gen, dtype=torch.float32).to(device)
                        z_noisy = z0.clone()
                        z_noisy[:, :, c_eval:] = (1.0 - sv) * z0[:, :, c_eval:] + sv * eps[:, :, c_eval:]
                        v_pred = dit_model.forward_video_continuation(z_noisy, sv, mask)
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
                        s0 = float(euler_sigmas[0])
                        gen_e = torch.Generator(device="cpu").manual_seed(2000 + wi * 31 + c_eval * 7)
                        eps_e = torch.randn(z0.shape, generator=gen_e, dtype=torch.float32).to(device)
                        z_roll = z0.clone()
                        z_roll[:, :, c_eval:] = (1.0 - s0) * z0[:, :, c_eval:] + s0 * eps_e[:, :, c_eval:]
                        for s_cur, s_next in zip(euler_sigmas[:-1], euler_sigmas[1:]):
                            v_pred = dit_model.forward_video_continuation(z_roll, s_cur, mask)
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
    finally:
        if hasattr(dit_model, "train") and callable(dit_model.train):
            dit_model.train(was_training)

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


def evaluate_dit_lora_dataset(
    recipe: Any,
    artifact_path: str | Path,
    dataset_path: str | Path,
    *,
    plan: Any | None = None,
    dit: Any | None = None,
    dit_checkpoint: str | Path | None = None,
) -> dict[str, Any]:
    """Evaluate a ``dit_lora`` artifact on held-out test windows using ``recipe.evaluation``."""
    from safetensors.torch import load_file
    from tools.training.config import is_low_vram_plan, resolve_runtime_plan
    from tools.training.h3_standalone_models import load_dit_from_runtime_plan
    from tools.training.package import _expected_lora_projection_dims, validate_comfyui_lora_keys

    resolved_plan = plan if plan is not None else resolve_runtime_plan(recipe)
    device = torch.device(resolved_plan.device)
    ds_path = Path(dataset_path)
    if not ds_path.exists():
        raise FileNotFoundError(f"Dataset path not found: {ds_path}")
    from tools.training.train import _load_dataset_splits

    train_clips, test_clips, train_pairs, test_pairs, raw_ds_meta = _load_dataset_splits(
        ds_path,
        recipe=recipe,
    )
    ds_meta = dict(raw_ds_meta)

    ev = recipe.evaluation
    tr = recipe.training
    eval_sigmas = tuple(float(s) for s in ev.get("eval_sigmas", (0.30, 0.55, 0.75)))
    euler_sigmas = tuple(float(s) for s in ev.get("euler_sigmas", ()))
    use_16gb_cap = is_low_vram_plan(resolved_plan)
    max_eval = int(ev.get("max_eval_windows_16gb", 6) if use_16gb_cap else ev.get("max_eval_windows", 8))

    ctx_choices = tuple(int(c) for c in tr.get("ctx_tokens", (7, 12)))
    seam_span_cfg = int(tr.get("seam_span_tokens", 4))
    max_tokens = int(recipe.dataset.get("max_tokens", 22))

    from tools.training.dataset import is_partial_patch_clip

    eval_items = prepare_dit_eval_items(
        [c["video"] for c in test_clips if not is_partial_patch_clip(c)],
        test_pairs,
        spatial_tile_cap=resolved_plan.spatial_tile_cap,
        max_tokens=max_tokens,
        seam_span_tokens=seam_span_cfg,
        max_eval_windows=max_eval,
    )
    used_train_split_fallback = False
    if not eval_items:
        eval_items = prepare_dit_eval_items(
            [c["video"] for c in train_clips if not is_partial_patch_clip(c)],
            train_pairs,
            spatial_tile_cap=resolved_plan.spatial_tile_cap,
            max_tokens=max_tokens,
            seam_span_tokens=seam_span_cfg,
            max_eval_windows=max_eval,
        )
        used_train_split_fallback = bool(eval_items)
    if not eval_items:
        raise ValueError(
            f"Dataset bundle {dataset_path} has no eligible held-out test windows or verified continuation_pairs for dit_lora evaluation."
        )

    lora_sd = load_file(str(artifact_path), device="cpu")
    target_blocks = [int(b) for b in recipe.model["target_blocks"]]
    target_projs = [str(p) for p in recipe.model["target_projections"]]
    expected_alpha = (
        float(recipe.model.get("lora_alpha", recipe.model["lora_rank"]))
        if "lora_alpha" in recipe.model or "lora_rank" in recipe.model
        else None
    )
    injected_proj_dims = (
        _extract_dit_projection_dims(dit, target_blocks, target_projs) or _expected_lora_projection_dims(recipe)
        if dit is not None
        else None
    )
    validate_comfyui_lora_keys(
        lora_sd,
        expected_blocks=recipe.model.get("target_blocks"),
        expected_projections=recipe.model.get("target_projections"),
        expected_rank=recipe.model.get("lora_rank"),
        expected_alpha=expected_alpha,
        expected_projection_dims=injected_proj_dims,
    )

    if dit is None:
        dit_ckpt = _resolve_checkpoint_path(
            recipe.base_checkpoints["dit"],
            resolved_plan.hf_cache_dir,
            override_path=dit_checkpoint,
        )
        dit_model = load_dit_from_runtime_plan(
            dit_ckpt,
            resolved_plan,
            grad_from_block=min(target_blocks),
            use_checkpointing=False,
        )
        loaded_proj_dims = (
            _extract_dit_projection_dims(dit_model, target_blocks, target_projs)
            or _expected_lora_projection_dims(recipe)
        )
        if loaded_proj_dims is not None:
            validate_comfyui_lora_keys(
                lora_sd,
                expected_blocks=recipe.model.get("target_blocks"),
                expected_projections=recipe.model.get("target_projections"),
                expected_rank=recipe.model.get("lora_rank"),
                expected_alpha=expected_alpha,
                expected_projection_dims=loaded_proj_dims,
            )
    else:
        dit_model = dit

    originals: list[tuple[Any, str, nn.Module]] = []
    lora_modules: dict[tuple[int, str], _LoRALinearEvalSidecar] = {}

    try:
        for b_idx in target_blocks:
            attn = dit_model.blocks[b_idx].attn
            for proj_name in target_projs:
                prefix = f"diffusion_model.blocks.{b_idx}.attn.{proj_name}"
                orig_lin = getattr(attn, proj_name)
                down_w = lora_sd[f"{prefix}.lora_down.weight"].to(device=device)
                up_w = lora_sd[f"{prefix}.lora_up.weight"].to(device=device)
                alpha_val = float(lora_sd[f"{prefix}.alpha"].item())
                wrapped = _LoRALinearEvalSidecar(orig_lin, down_w, up_w, alpha_val)
                originals.append((attn, proj_name, orig_lin))
                setattr(attn, proj_name, wrapped)
                lora_modules[(b_idx, proj_name)] = wrapped

        def _run_eval(enable_lora: bool) -> dict[str, float]:
            for mod in lora_modules.values():
                mod.enabled = enable_lora
            return evaluate_dit_lora_windows(
                dit_model,
                eval_items,
                ctx_choices=ctx_choices,
                eval_sigmas=eval_sigmas,
                euler_sigmas=euler_sigmas,
                device=device,
            )

        before = _run_eval(enable_lora=False)
        after = _run_eval(enable_lora=True)
        summary: dict[str, float] = {
            "val_rf_velocity_mse_before": before["val_rf_velocity_mse"],
            "val_rf_velocity_mse_after": after["val_rf_velocity_mse"],
            "val_post_seam_x0_mse_before": before["val_post_seam_x0_mse"],
            "val_post_seam_x0_mse_after": after["val_post_seam_x0_mse"],
            "val_cross_seam_velocity_l1_before": before["val_cross_seam_velocity_l1"],
            "val_cross_seam_velocity_l1_after": after["val_cross_seam_velocity_l1"],
        }

        from tools.training.package import sha256_file

        result: dict[str, Any] = {
            "recipe": recipe.name,
            "kind": "dit_lora",
            "sha256": sha256_file(artifact_path),
            "dataset": str(dataset_path),
            "dataset_meta": ds_meta,
            "runtime_plan": dataclasses.asdict(resolved_plan),
            "evaluation_config": {
                "eval_sigmas": list(eval_sigmas),
                "euler_sigmas": list(euler_sigmas),
                "max_eval_windows": max_eval,
                "used_16gb_cap": use_16gb_cap,
                "used_train_split_fallback": used_train_split_fallback,
                "ctx_tokens": list(ctx_choices),
                "max_tokens": max_tokens,
            },
            "windows_evaluated": len(eval_items),
            "before": before,
            "after": after,
            "summary": summary,
        }

        euler_before = {k: before[k] for k in DIT_LORA_EULER_METRIC_KEYS if k in before}
        euler_after = {k: after[k] for k in DIT_LORA_EULER_METRIC_KEYS if k in after}
        if euler_before and euler_after:
            result["euler_before"] = euler_before
            result["euler_after"] = euler_after
            for euler_key in DIT_LORA_EULER_METRIC_KEYS:
                if euler_key in euler_before and euler_key in euler_after:
                    summary[f"{euler_key}_before"] = euler_before[euler_key]
                    summary[f"{euler_key}_after"] = euler_after[euler_key]

        return result
    finally:
        for attn, proj_name, orig_lin in reversed(originals):
            setattr(attn, proj_name, orig_lin)


def evaluate_vae_calibrator_dataset(
    recipe: Any,
    artifact_path: str | Path,
    dataset_path: str | Path,
    *,
    plan: Any | None = None,
    vae: Any | None = None,
    vae_checkpoint: str | Path | None = None,
) -> dict[str, Any]:
    """Evaluate a ``vae_calibrator`` artifact on held-out clips using ``recipe.evaluation``."""
    from tools.training.config import resolve_runtime_plan
    from tools.training.h3_standalone_models import StandaloneMiniMaxH3VideoVAE

    resolved_plan = plan if plan is not None else resolve_runtime_plan(recipe)
    device = torch.device(resolved_plan.device)
    vae_dtype = _precision_to_torch_dtype(resolved_plan.precision)
    test_latents, _, ds_meta = _load_eval_splits(dataset_path, recipe=recipe)

    ev = recipe.evaluation
    eval_hops = tuple(sorted({int(h) for h in ev.get("eval_hops", (1, 5, 10, 20)) if int(h) >= 1}))
    if not eval_hops:
        eval_hops = (1,)
    max_eval_clips = int(ev.get("max_eval_clips", 6))

    if not test_latents[: max(0, max_eval_clips)]:
        raise ValueError(f"Dataset bundle {dataset_path} has no held-out test clips for vae_calibrator evaluation.")

    projector, calibrator = load_vae_roundtrip_calibrator(artifact_path, use_cache=False)
    projector = projector.to(device).eval()
    calibrator = calibrator.to(device).eval()

    if vae is None:
        vae_ckpt = _resolve_checkpoint_path(
            recipe.base_checkpoints["vae"],
            resolved_plan.hf_cache_dir,
            override_path=vae_checkpoint,
        )
        vae_model = StandaloneMiniMaxH3VideoVAE.from_safetensors(vae_ckpt, device=device, dtype=vae_dtype)
    else:
        vae_model = vae

    details: dict[str, Any] = {}
    summary = evaluate_vae_calibrator(
        projector,
        calibrator,
        vae_model,
        test_latents,
        eval_hops=eval_hops,
        max_eval_clips=max_eval_clips,
        device=device,
        details_out=details,
    )

    from tools.training.package import sha256_file

    used_train_split_fallback = bool(ds_meta.get("used_train_clips_fallback", False))

    return {
        "recipe": recipe.name,
        "kind": "vae_calibrator",
        "sha256": sha256_file(artifact_path),
        "dataset": str(dataset_path),
        "dataset_meta": ds_meta,
        "runtime_plan": dataclasses.asdict(resolved_plan),
        "evaluation_config": {
            "eval_hops": list(eval_hops),
            "max_eval_clips": max_eval_clips,
            "used_train_split_fallback": used_train_split_fallback,
        },
        "clips_evaluated": details.get("clips_evaluated", 0),
        "stage_a1": details.get("stage_a1"),
        "hops": details.get("hops", {}),
        "summary": summary,
    }


def evaluate_seam_adapter_dataset(
    recipe: Any,
    artifact_path: str | Path,
    dataset_path: str | Path,
    *,
    plan: Any | None = None,
    vae: Any | None = None,
    vae_checkpoint: str | Path | None = None,
    projector: PhasePhotometricProjector | None = None,
) -> dict[str, Any]:
    """Evaluate a ``seam_adapter`` artifact on held-out clips and real continuation pairs."""
    from tools.training.config import resolve_runtime_plan
    from tools.training.h3_standalone_models import StandaloneMiniMaxH3VideoVAE

    _ = projector  # Reserved for backward compatibility; pixel-space evaluation uses the Video VAE.
    resolved_plan = plan if plan is not None else resolve_runtime_plan(recipe)
    device = torch.device(resolved_plan.device)
    vae_dtype = _precision_to_torch_dtype(resolved_plan.precision)
    test_latents, cont_pairs, ds_meta = _load_eval_splits(dataset_path, recipe=recipe)

    ev = recipe.evaluation
    mdl = recipe.model
    max_eval_clips = int(ev.get("max_eval_clips", 6))
    max_real_pairs = int(ev.get("max_real_pairs", 8))
    window_tokens = int(mdl.get("window_tokens", 6))

    from tools.training.dataset import is_partial_patch_pair

    eligible_clips = [z for z in test_latents if int(z.shape[2]) >= 14][: max(0, max_eval_clips)]
    pairs_all = [p for p in (cont_pairs or []) if not is_partial_patch_pair(p)]
    eval_pairs = [p for p in pairs_all if p.get("split") == "test"] or pairs_all
    eligible_pairs = [
        p
        for p in eval_pairs[: max(0, max_real_pairs)]
        if int(p["curr_window"].shape[2]) >= int(p["ctx_tok"]) + 4
    ]
    if not eligible_clips and not eligible_pairs:
        raise ValueError(
            f"Dataset bundle {dataset_path} has no held-out clips (T >= 14) or continuation pairs for seam_adapter evaluation."
        )

    adapter = load_seam_transition_adapter(artifact_path, use_cache=False).to(device).eval()
    if vae is None:
        vae_ckpt = _resolve_checkpoint_path(
            recipe.base_checkpoints["vae"],
            resolved_plan.hf_cache_dir,
            override_path=vae_checkpoint,
        )
        vae_model = StandaloneMiniMaxH3VideoVAE.from_safetensors(vae_ckpt, device=device, dtype=vae_dtype)
    else:
        vae_model = vae

    details: dict[str, Any] = {}
    summary = evaluate_seam_adapter(
        adapter,
        vae_model,
        test_latents,
        cont_pairs,
        max_eval_clips=max_eval_clips,
        max_real_pairs=max_real_pairs,
        device=device,
        details_out=details,
    )
    if (
        ("clips_evaluated" in details or "real_pairs_evaluated" in details)
        and int(details.get("clips_evaluated", 0)) == 0
        and int(details.get("real_pairs_evaluated", 0)) == 0
    ):
        raise ValueError(
            f"Dataset bundle {dataset_path} produced 0 evaluated clips and 0 evaluated continuation pairs for seam_adapter evaluation."
        )

    from tools.training.package import sha256_file

    used_train_split_fallback = bool(
        ds_meta.get("used_train_clips_fallback", False)
        or ds_meta.get("used_train_pairs_fallback", False)
        or details.get("used_train_pair_fallback", False)
    )

    return {
        "recipe": recipe.name,
        "kind": "seam_adapter",
        "sha256": sha256_file(artifact_path),
        "dataset": str(dataset_path),
        "dataset_meta": ds_meta,
        "runtime_plan": dataclasses.asdict(resolved_plan),
        "evaluation_config": {
            "max_eval_clips": max_eval_clips,
            "max_real_pairs": max_real_pairs,
            "window_tokens": window_tokens,
            "used_train_split_fallback": used_train_split_fallback,
        },
        "clips_evaluated": details.get("clips_evaluated", 0),
        "real_pairs_evaluated": details.get("real_pairs_evaluated", 0),
        "summary": summary,
    }


def evaluate_artifact_dataset(
    recipe_path: str | Path,
    artifact_path: str | Path,
    dataset_path: str | Path,
    *,
    runtime_overrides: dict[str, Any] | None = None,
    plan: Any | None = None,
    dit: Any | None = None,
    vae: Any | None = None,
    projector: PhasePhotometricProjector | None = None,
    dit_checkpoint: str | Path | None = None,
    vae_checkpoint: str | Path | None = None,
) -> dict[str, Any]:
    """Dispatch held-out dataset evaluation for a recipe kind."""
    from tools.training.config import load_recipe, resolve_runtime_plan

    recipe = load_recipe(recipe_path)
    resolved_plan = plan if plan is not None else resolve_runtime_plan(recipe, overrides=runtime_overrides)
    if recipe.kind == "dit_lora":
        return evaluate_dit_lora_dataset(
            recipe,
            artifact_path,
            dataset_path,
            plan=resolved_plan,
            dit=dit,
            dit_checkpoint=dit_checkpoint,
        )
    if recipe.kind == "vae_calibrator":
        return evaluate_vae_calibrator_dataset(
            recipe,
            artifact_path,
            dataset_path,
            plan=resolved_plan,
            vae=vae,
            vae_checkpoint=vae_checkpoint,
        )
    if recipe.kind == "seam_adapter":
        return evaluate_seam_adapter_dataset(
            recipe,
            artifact_path,
            dataset_path,
            plan=resolved_plan,
            vae=vae,
            vae_checkpoint=vae_checkpoint,
            projector=projector,
        )
    raise ValueError(f"Unsupported recipe kind for dataset evaluation: {recipe.kind}")


def evaluate_artifact_sequence(
    sequence_dir: str | Path,
    *,
    baseline_dir: str | Path | None = None,
    every: int = 8,
    plugins: list[str] | tuple[str, ...] | None = None,
    thresholds: dict[str, float | None] | None = None,
    regression_thresholds: dict[str, float | None] | None = None,
    allow_missing: bool = False,
) -> dict[str, Any]:
    """Run read-only multi-segment temporal stability benchmark via ``h3_continuity.benchmark``."""
    from h3_continuity import benchmark

    seq_report = benchmark.evaluate_sequence(sequence_dir, every=every, plugins=plugins)
    base_report: dict[str, Any] | None = None
    comparison: dict[str, Any] | None = None
    if baseline_dir is not None:
        base_report = benchmark.evaluate_sequence(baseline_dir, every=every, plugins=plugins)
        comparison = benchmark.compare_reports(base_report, seq_report)

    active_thresholds = {
        k: v
        for k, v in (thresholds or {}).items()
        if v is not None
    }
    active_regression_thresholds = {
        k: v
        for k, v in (regression_thresholds or {}).items()
        if v is not None
    }
    gates = benchmark.evaluate_gates(
        seq_report,
        active_thresholds or None,
        baseline=base_report,
        regression_thresholds=active_regression_thresholds or None,
        allow_missing=bool(allow_missing),
    )

    result: dict[str, Any] = {
        "sequence": str(sequence_dir),
        "every": int(every),
        "summary": seq_report.get("summary", {}),
        "slopes": seq_report.get("slopes", {}),
        "gates": gates,
        "report": seq_report,
    }
    if baseline_dir is not None:
        result["baseline"] = str(baseline_dir)
    if comparison is not None:
        result["comparison"] = comparison
    if active_thresholds:
        result["thresholds"] = benchmark.sanitize_gate_limits(active_thresholds)
    if active_regression_thresholds:
        result["regression_thresholds"] = benchmark.sanitize_gate_limits(active_regression_thresholds)
    return result


def build_manifest_metrics(
    *,
    dataset_report: dict[str, Any] | None = None,
    benchmark_report: dict[str, Any] | None = None,
) -> dict[str, int | float | bool]:
    """Flatten offline recipe metrics and temporal benchmark metrics for ``manifest.json``."""
    flat: dict[str, int | float | bool] = {}

    if dataset_report:
        for key, value in (dataset_report.get("summary") or {}).items():
            if isinstance(value, (int, float, bool)) and not (isinstance(value, float) and not math.isfinite(value)):
                flat[str(key)] = value

    if benchmark_report:
        summary = benchmark_report.get("summary") or {}
        for key in (
            "segment_count",
            "mean_delta_e76",
            "max_delta_e76",
            "mean_lightness",
            "mean_saturation",
            "mean_crush16",
            "mean_crackle",
            "mean_vignette",
            "total_holds",
            "seam_freeze_count",
            "seam_flash_count",
            "stale_overlap_count",
            "max_boundary_frame_mae",
            "max_abs_luma_step",
            "max_overlap_mad",
        ):
            val = summary.get(key)
            if isinstance(val, (int, float, bool)) and not (isinstance(val, float) and not math.isfinite(val)):
                flat[f"benchmark_{key}"] = val

        slopes = benchmark_report.get("slopes") or {}
        for key in ("delta_e76", "lightness", "crackle", "saturation", "crush16"):
            val = slopes.get(key)
            if isinstance(val, (int, float, bool)) and not (isinstance(val, float) and not math.isfinite(val)):
                flat[f"benchmark_{key}_slope"] = val

        comparison = benchmark_report.get("comparison") or {}
        summary_deltas = comparison.get("summary_deltas") or {}
        for key in (
            "mean_delta_e76",
            "max_delta_e76",
            "mean_lightness",
            "mean_saturation",
            "mean_crush16",
            "mean_crackle",
            "max_abs_luma_step",
            "max_overlap_mad",
        ):
            val = summary_deltas.get(key)
            if isinstance(val, (int, float, bool)) and not (isinstance(val, float) and not math.isfinite(val)):
                flat[f"benchmark_vs_baseline_{key}"] = val

    return flat


def evaluate_artifact(
    recipe_path: str | Path,
    artifact_path: str | Path,
    *,
    dataset_path: str | Path | None = None,
    sequence_dir: str | Path | None = None,
    baseline_dir: str | Path | None = None,
    every: int = 8,
    plugins: list[str] | tuple[str, ...] | None = None,
    thresholds: dict[str, float | None] | None = None,
    regression_thresholds: dict[str, float | None] | None = None,
    allow_missing: bool = False,
    allow_regression: bool | None = None,
    runtime_overrides: dict[str, Any] | None = None,
    plan: Any | None = None,
    dit: Any | None = None,
    vae: Any | None = None,
    projector: PhasePhotometricProjector | None = None,
    dit_checkpoint: str | Path | None = None,
    vae_checkpoint: str | Path | None = None,
) -> dict[str, Any]:
    """Run CPU invariants plus optional held-out dataset evaluation and sequence benchmark."""
    has_thresholds = any(v is not None for v in (thresholds or {}).values())
    has_regression_thresholds = any(v is not None for v in (regression_thresholds or {}).values())
    if sequence_dir is None:
        if baseline_dir is not None:
            raise ValueError("baseline_dir requires sequence_dir to be provided.")
        if has_thresholds or has_regression_thresholds or allow_missing:
            raise ValueError(
                "thresholds, regression_thresholds, and allow_missing require sequence_dir to be provided."
            )

    cpu_expected_proj_dims: dict[str, tuple[int, int]] | None = None
    if dit is not None:
        from tools.training.config import TrainingRecipe, load_recipe

        _recipe = recipe_path if isinstance(recipe_path, TrainingRecipe) else load_recipe(recipe_path)
        if _recipe.kind == "dit_lora":
            cpu_expected_proj_dims = _extract_dit_projection_dims(
                dit,
                [int(b) for b in _recipe.model.get("target_blocks", ())],
                [str(p) for p in _recipe.model.get("target_projections", ())],
            )
    report = evaluate_artifact_cpu_invariants(
        recipe_path,
        artifact_path,
        expected_projection_dims=cpu_expected_proj_dims,
    )
    dataset_report: dict[str, Any] | None = None
    benchmark_report: dict[str, Any] | None = None
    regression_gate_ok = True

    if dataset_path is not None:
        from tools.training.config import load_recipe
        from tools.training.gates import evaluate_regression_gate

        dataset_report = evaluate_artifact_dataset(
            recipe_path,
            artifact_path,
            dataset_path,
            runtime_overrides=runtime_overrides,
            plan=plan,
            dit=dit,
            vae=vae,
            projector=projector,
            dit_checkpoint=dit_checkpoint,
            vae_checkpoint=vae_checkpoint,
        )
        recipe = load_recipe(recipe_path)
        effective_allow_regression = (
            bool(recipe.evaluation.get("allow_regression", False))
            if allow_regression is None
            else bool(allow_regression)
        )
        eval_cfg = dataset_report.get("evaluation_config") or {}
        used_train_split_fallback = bool(eval_cfg.get("used_train_split_fallback", False))
        raw_summary = dataset_report.get("summary") or {}
        regression_gate = evaluate_regression_gate(
            raw_summary,
            kind=recipe.kind,
            allow_regression=effective_allow_regression,
            used_train_split_fallback=used_train_split_fallback,
        )
        report["dataset"] = str(dataset_path)
        report["dataset_evaluation"] = dataset_report
        report["metrics"] = dict(raw_summary)
        report["regression_gate"] = regression_gate
        regression_gate_ok = bool(regression_gate["passed"] or regression_gate["overridden"])

    gates_passed = True
    if sequence_dir is not None:
        benchmark_report = evaluate_artifact_sequence(
            sequence_dir,
            baseline_dir=baseline_dir,
            every=every,
            plugins=plugins,
            thresholds=thresholds,
            regression_thresholds=regression_thresholds,
            allow_missing=allow_missing,
        )
        report["sequence_benchmark"] = benchmark_report
        gates_passed = bool(benchmark_report["gates"]["passed"])

    report["manifest_metrics"] = build_manifest_metrics(
        dataset_report=dataset_report,
        benchmark_report=benchmark_report,
    )
    report["passed"] = bool(report.get("invariants_passed", True) and gates_passed and regression_gate_ok)
    return report


def build_parser() -> argparse.ArgumentParser:
    from h3_continuity import benchmark_gates

    parser = argparse.ArgumentParser(description="Evaluate a trained H3 continuity weight artifact.")
    parser.add_argument("--config", required=True, help="Path to YAML recipe in configs/training/")
    parser.add_argument("--artifact", required=True, help="Path to .safetensors artifact to evaluate")
    parser.add_argument("--output", help="Optional path to write JSON evaluation report")

    ds_group = parser.add_argument_group("Held-out dataset evaluation")
    ds_group.add_argument(
        "--dataset",
        help="Optional path to .pt dataset bundle, h3c-dataset-v1 bundle/parent dir, or raw sequences dir for recipe evaluation",
    )
    ds_group.add_argument("--hf-cache", help="Override runtime.hf_cache_dir for standalone model checkpoints")
    ds_group.add_argument("--target", choices=["auto", "local", "colab"], help="Override runtime.target")
    ds_group.add_argument("--precision", choices=["auto", "bf16", "fp16", "fp32"], help="Override runtime.precision")
    ds_group.add_argument("--vram-budget-gb", type=float, help="Override runtime.vram_budget_gb")
    ds_group.add_argument(
        "--block-streaming",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="Override runtime.block_streaming (--block-streaming / --no-block-streaming)",
    )
    ds_group.add_argument("--dit-checkpoint", help="Optional local path to MiniMax H3 DiT .safetensors checkpoint")
    ds_group.add_argument("--vae-checkpoint", help="Optional local path to MiniMax H3 Video VAE .safetensors checkpoint")
    ds_group.add_argument(
        "--allow-regression",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="Override recipe.evaluation.allow_regression (--allow-regression / --no-allow-regression); non-finite metrics cannot be overridden",
    )

    seq_group = parser.add_argument_group("Sequence temporal benchmark & threshold gates")
    seq_group.add_argument("--sequence", help="Optional saved sequence folder (manifest.json) to benchmark read-only")
    seq_group.add_argument("--baseline", help="Optional baseline sequence folder for delta comparison (requires --sequence)")
    seq_group.add_argument("--every", type=int, default=8, help="Frame sampling stride for sequence benchmark (default: 8)")
    seq_group.add_argument("--plugin", action="append", help="Optional benchmark metric plugin(s): ssim, lpips, face_similarity, all")
    benchmark_gates.add_gate_arguments(seq_group)
    return parser


def main(argv: list[str] | None = None) -> int:
    from h3_continuity import benchmark_gates

    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        thresholds, regression_thresholds, allow_missing = benchmark_gates.parse_gate_arguments(args)
    except ValueError as exc:
        parser.error(str(exc))

    if args.baseline and not args.sequence:
        parser.error("--baseline requires --sequence")
    if (thresholds or regression_thresholds or allow_missing) and not args.sequence:
        parser.error("Threshold gate flags require --sequence")

    report = evaluate_artifact(
        args.config,
        args.artifact,
        dataset_path=args.dataset,
        sequence_dir=args.sequence,
        baseline_dir=args.baseline,
        every=args.every,
        plugins=args.plugin,
        thresholds=thresholds,
        regression_thresholds=regression_thresholds,
        allow_missing=allow_missing,
        allow_regression=args.allow_regression,
        runtime_overrides={
            "hf_cache_dir": args.hf_cache,
            "target": args.target,
            "precision": args.precision,
            "vram_budget_gb": args.vram_budget_gb,
            "block_streaming": args.block_streaming,
        },
        dit_checkpoint=args.dit_checkpoint,
        vae_checkpoint=args.vae_checkpoint,
    )
    from tools.training.gates import sanitize_json_value

    text = json.dumps(sanitize_json_value(report), indent=2, allow_nan=False)
    if args.output:
        out = Path(args.output)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(text + "\n", encoding="utf-8")
    print(text)
    return 0 if report.get("passed", True) else 1


if __name__ == "__main__":
    raise SystemExit(main())
