"""Evaluation utilities & CLI for MiniMax H3 continuity calibrators, adapters, and LoRAs."""

from __future__ import annotations

import argparse
import json
import math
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
    parser.add_argument("--output", help="Optional path to write JSON evaluation report")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    report = evaluate_artifact_cpu_invariants(args.config, args.artifact)
    text = json.dumps(report, indent=2)
    if args.output:
        out = Path(args.output)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(text + "\n", encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
