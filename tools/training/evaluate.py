"""Evaluation utilities & CLI for MiniMax H3 continuity calibrators, adapters, and LoRAs."""

from __future__ import annotations

import argparse
import dataclasses
import json
import math
import os
import pickle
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

    invariants_passed = True
    if recipe.kind == "dit_lora":
        sd = load_file(str(src), device="cpu")
        lora_info = validate_comfyui_lora_keys(
            sd,
            expected_blocks=recipe.model.get("target_blocks"),
            expected_projections=recipe.model.get("target_projections"),
            expected_rank=recipe.model.get("lora_rank"),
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
    return {"bf16": torch.bfloat16, "fp16": torch.float16, "fp32": torch.float32}[precision]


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
    from huggingface_hub import hf_hub_download
    from tools.training.config import split_checkpoint_spec

    os.environ.setdefault("HF_HUB_ENABLE_HF_TRANSFER", "1")
    repo_id, filename = split_checkpoint_spec(spec)
    return hf_hub_download(repo_id=repo_id, filename=filename, cache_dir=cache_dir)


def _load_eval_splits(
    dataset_path: str | Path,
) -> tuple[list[torch.Tensor], list[dict[str, Any]], dict[str, Any]]:
    """Load held-out test clips and continuation pairs from an extracted ``.pt`` bundle."""
    path = Path(dataset_path)
    if not path.is_file():
        raise FileNotFoundError(f"Dataset bundle not found: {path}")
    try:
        bundle = torch.load(str(path), map_location="cpu", weights_only=True)
    except pickle.UnpicklingError as exc:
        raise pickle.UnpicklingError(
            f"Failed to safely load dataset bundle '{path}' with weights_only=True. "
            "Re-extract the dataset with tools/training/dataset.py so it contains only plain Python primitives, "
            "containers, and torch.Tensor objects."
        ) from exc
    if not isinstance(bundle, dict) or not isinstance(bundle.get("clips"), list):
        raise ValueError(
            f"Malformed dataset bundle '{path}': expected a dict containing a 'clips' list."
        )
    clips = bundle["clips"]
    cont_pairs = bundle.get("continuation_pairs", [])

    test_latents = [c["video"].float() for c in clips if c.get("split") == "test"]
    if not test_latents:
        all_latents = [c["video"].float() for c in clips]
        if len(all_latents) >= 2:
            split_at = max(1, int(len(all_latents) * 0.75))
            test_latents = all_latents[split_at:]
        else:
            test_latents = all_latents

    test_pairs = [p for p in cont_pairs if p.get("split") == "test"]
    if not test_pairs:
        test_pairs = list(cont_pairs)

    return test_latents, test_pairs, dict(bundle.get("meta", {}))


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
        w = self.base.weight
        if w.dtype in (torch.float8_e4m3fn, torch.float8_e5m2):
            b = self.base.bias.to(x.dtype) if self.base.bias is not None else None
            base_out = F.linear(x, w.to(x.dtype), b)
        else:
            b = self.base.bias.to(w.dtype) if self.base.bias is not None else None
            base_out = F.linear(x.to(w.dtype), w, b).to(x.dtype)
        if not self.enabled:
            return base_out
        delta = F.linear(F.linear(x.float(), self.lora_down), self.lora_up) * self.scale
        return base_out + delta.to(base_out.dtype)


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
    from tools.training.config import LOW_VRAM_THRESHOLD_GB, resolve_runtime_plan
    from tools.training.h3_standalone_models import StandaloneMiniMaxH3DiT
    from tools.training.package import validate_comfyui_lora_keys

    resolved_plan = plan if plan is not None else resolve_runtime_plan(recipe)
    device = torch.device(resolved_plan.device)
    test_latents, _, ds_meta = _load_eval_splits(dataset_path)

    ev = recipe.evaluation
    tr = recipe.training
    eval_sigmas = tuple(float(s) for s in ev.get("eval_sigmas", (0.30, 0.55, 0.75)))
    euler_sigmas = tuple(float(s) for s in ev.get("euler_sigmas", ()))
    use_16gb_cap = bool(0.0 < resolved_plan.vram_gb <= LOW_VRAM_THRESHOLD_GB)
    max_eval = int(ev.get("max_eval_windows_16gb", 6) if use_16gb_cap else ev.get("max_eval_windows", 8))

    ctx_choices = tuple(int(c) for c in tr.get("ctx_tokens", (7, 12)))
    ctx_eval = ctx_choices[0]
    seam_span_cfg = int(tr.get("seam_span_tokens", 4))
    h_cap, w_cap = resolved_plan.spatial_tile_cap

    eval_wins: list[torch.Tensor] = []
    for z in test_latents:
        t_len, h_len, w_len = int(z.shape[2]), int(z.shape[3]), int(z.shape[4])
        if t_len <= ctx_eval or h_len < 2 or w_len < 2:
            continue
        t_win = min(12, t_len)
        if t_win <= ctx_eval:
            t_win = t_len
        h_even = min(h_cap, h_len) - (min(h_cap, h_len) % 2)
        w_even = min(w_cap, w_len) - (min(w_cap, w_len) % 2)
        if h_even >= 2 and w_even >= 2:
            eval_wins.append(z[:, :, :t_win, :h_even, :w_even].float())
        if len(eval_wins) >= max_eval:
            break

    if not eval_wins:
        raise ValueError(
            f"Dataset bundle {dataset_path} has no held-out test windows with T > {ctx_eval} for dit_lora evaluation."
        )

    lora_sd = load_file(str(artifact_path), device="cpu")
    validate_comfyui_lora_keys(
        lora_sd,
        expected_blocks=recipe.model.get("target_blocks"),
        expected_projections=recipe.model.get("target_projections"),
        expected_rank=recipe.model.get("lora_rank"),
    )

    if dit is None:
        dit_ckpt = _resolve_checkpoint_path(
            recipe.base_checkpoints["dit"],
            resolved_plan.hf_cache_dir,
            override_path=dit_checkpoint,
        )
        dit_model = StandaloneMiniMaxH3DiT.from_safetensors(dit_ckpt, device=device)
    else:
        dit_model = dit

    target_blocks = [int(b) for b in recipe.model["target_blocks"]]
    target_projs = [str(p) for p in recipe.model["target_projections"]]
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

        def _eval_single_step(enable_lora: bool) -> dict[str, float]:
            for mod in lora_modules.values():
                mod.enabled = enable_lora
            rf_losses, x0_mses, vel_errs = [], [], []
            with torch.no_grad():
                for wi, z0_cpu in enumerate(eval_wins):
                    z0 = z0_cpu.to(device)
                    t_len = int(z0.shape[2])
                    span = min(seam_span_cfg, t_len - ctx_eval)
                    mask = torch.ones((1, 1, t_len, z0.shape[3], z0.shape[4]), device=device)
                    mask[:, :, :ctx_eval] = 0.0
                    for sv in eval_sigmas:
                        gen = torch.Generator(device="cpu").manual_seed(1000 + wi * 31 + int(round(sv * 100)))
                        eps = torch.randn(z0.shape, generator=gen, dtype=torch.float32).to(device)
                        z_noisy = z0.clone()
                        z_noisy[:, :, ctx_eval:] = (1.0 - sv) * z0[:, :, ctx_eval:] + sv * eps[:, :, ctx_eval:]
                        v_pred = dit_model.forward_video_continuation(z_noisy, sv, mask)
                        v_target = (eps - z0) * mask
                        rf_losses.append(float(((v_pred[:, :, ctx_eval:] - v_target[:, :, ctx_eval:]) ** 2).mean().item()))
                        x0_hat = z_noisy - sv * v_pred
                        x0_hat[:, :, :ctx_eval] = z0[:, :, :ctx_eval]
                        x0_mses.append(float(F.mse_loss(x0_hat[:, :, ctx_eval : ctx_eval + span], z0[:, :, ctx_eval : ctx_eval + span]).item()))
                        vel_pred = x0_hat[:, :, ctx_eval : ctx_eval + span] - x0_hat[:, :, ctx_eval - 1 : ctx_eval + span - 1]
                        vel_true = z0[:, :, ctx_eval : ctx_eval + span] - z0[:, :, ctx_eval - 1 : ctx_eval + span - 1]
                        vel_errs.append(float(F.l1_loss(vel_pred, vel_true).item()))
            return {
                "val_rf_velocity_mse": round(float(np.mean(rf_losses)), 5),
                "val_post_seam_x0_mse": round(float(np.mean(x0_mses)), 5),
                "val_cross_seam_velocity_l1": round(float(np.mean(vel_errs)), 5),
            }

        def _eval_euler_rollout(enable_lora: bool) -> dict[str, float]:
            for mod in lora_modules.values():
                mod.enabled = enable_lora
            x0_mses, vel_errs = [], []
            sv0 = euler_sigmas[0]
            with torch.no_grad():
                for wi, z0_cpu in enumerate(eval_wins):
                    z0 = z0_cpu.to(device)
                    t_len = int(z0.shape[2])
                    span = min(seam_span_cfg, t_len - ctx_eval)
                    mask = torch.ones((1, 1, t_len, z0.shape[3], z0.shape[4]), device=device)
                    mask[:, :, :ctx_eval] = 0.0
                    gen = torch.Generator(device="cpu").manual_seed(2000 + wi * 31)
                    eps = torch.randn(z0.shape, generator=gen, dtype=torch.float32).to(device)
                    z_cur = z0.clone()
                    z_cur[:, :, ctx_eval:] = (1.0 - sv0) * z0[:, :, ctx_eval:] + sv0 * eps[:, :, ctx_eval:]
                    for s_curr, s_next in zip(euler_sigmas[:-1], euler_sigmas[1:]):
                        v_pred = dit_model.forward_video_continuation(z_cur, s_curr, mask)
                        z_cur[:, :, ctx_eval:] = z_cur[:, :, ctx_eval:] + (s_next - s_curr) * v_pred[:, :, ctx_eval:]
                        z_cur[:, :, :ctx_eval] = z0[:, :, :ctx_eval]
                    x0_mses.append(float(F.mse_loss(z_cur[:, :, ctx_eval : ctx_eval + span], z0[:, :, ctx_eval : ctx_eval + span]).item()))
                    vel_pred = z_cur[:, :, ctx_eval : ctx_eval + span] - z_cur[:, :, ctx_eval - 1 : ctx_eval + span - 1]
                    vel_true = z0[:, :, ctx_eval : ctx_eval + span] - z0[:, :, ctx_eval - 1 : ctx_eval + span - 1]
                    vel_errs.append(float(F.l1_loss(vel_pred, vel_true).item()))
            return {
                "val_euler_post_seam_x0_mse": round(float(np.mean(x0_mses)), 5),
                "val_euler_cross_seam_velocity_l1": round(float(np.mean(vel_errs)), 5),
            }

        before = _eval_single_step(enable_lora=False)
        after = _eval_single_step(enable_lora=True)
        summary: dict[str, float] = {
            "val_rf_velocity_mse_before": before["val_rf_velocity_mse"],
            "val_rf_velocity_mse_after": after["val_rf_velocity_mse"],
            "val_post_seam_x0_mse_before": before["val_post_seam_x0_mse"],
            "val_post_seam_x0_mse_after": after["val_post_seam_x0_mse"],
            "val_cross_seam_velocity_l1_before": before["val_cross_seam_velocity_l1"],
            "val_cross_seam_velocity_l1_after": after["val_cross_seam_velocity_l1"],
        }

        result: dict[str, Any] = {
            "kind": "dit_lora",
            "dataset": str(dataset_path),
            "dataset_meta": ds_meta,
            "runtime_plan": dataclasses.asdict(resolved_plan),
            "evaluation_config": {
                "eval_sigmas": list(eval_sigmas),
                "euler_sigmas": list(euler_sigmas),
                "max_eval_windows": max_eval,
                "used_16gb_cap": use_16gb_cap,
                "ctx_tokens": ctx_eval,
            },
            "windows_evaluated": len(eval_wins),
            "before": before,
            "after": after,
            "summary": summary,
        }

        if len(euler_sigmas) >= 2:
            euler_before = _eval_euler_rollout(enable_lora=False)
            euler_after = _eval_euler_rollout(enable_lora=True)
            result["euler_before"] = euler_before
            result["euler_after"] = euler_after
            summary["val_euler_post_seam_x0_mse_before"] = euler_before["val_euler_post_seam_x0_mse"]
            summary["val_euler_post_seam_x0_mse_after"] = euler_after["val_euler_post_seam_x0_mse"]
            summary["val_euler_cross_seam_velocity_l1_before"] = euler_before["val_euler_cross_seam_velocity_l1"]
            summary["val_euler_cross_seam_velocity_l1_after"] = euler_after["val_euler_cross_seam_velocity_l1"]

        return result
    finally:
        for attn, proj_name, orig_lin in originals:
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
    test_latents, _, ds_meta = _load_eval_splits(dataset_path)

    ev = recipe.evaluation
    eval_hops = tuple(sorted({int(h) for h in ev.get("eval_hops", (1, 5, 10, 20)) if int(h) >= 1}))
    if not eval_hops:
        eval_hops = (1,)
    max_eval_clips = int(ev.get("max_eval_clips", 6))

    eval_clips = [
        z[:, :, : min(12, int(z.shape[2]))].to(device=device, dtype=torch.float32)
        for z in test_latents[:max_eval_clips]
    ]
    if not eval_clips:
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

    test_pairs: list[tuple[torch.Tensor, torch.Tensor]] = []
    with torch.no_grad():
        for z_gpu in eval_clips:
            gt_srgb = pool_decoded_frames_to_tokens(vae_model.decode_01(z_gpu), int(z_gpu.shape[2]))
            test_pairs.append((z_gpu.detach(), gt_srgb.detach()))
    a1_eval = evaluate_photometric_pairs(projector, test_pairs, device)

    hop_rows: dict[int, list[dict[str, float]]] = {h: [] for h in eval_hops}
    hop_max = max(eval_hops)
    with torch.no_grad():
        for z_orig in eval_clips:
            px_ref = vae_model.decode_01(z_orig)
            z1_ref = vae_model.encode_01(px_ref).float()
            z_enc = z1_ref.clone()
            for hop in range(1, hop_max + 1):
                px_out = vae_model.decode_01(calibrator(z_enc))
                z_next_enc = vae_model.encode_01(px_out).float()
                if hop in hop_rows:
                    m = compute_video_metrics(px_out, px_ref)
                    m["latent_mse"] = round(float(F.mse_loss(z_next_enc, z1_ref).item()), 5)
                    hop_rows[hop].append(m)
                z_enc = z_next_enc

    hops_summary: dict[str, dict[str, float]] = {}
    for hop in eval_hops:
        rows = hop_rows[hop]
        hops_summary[str(hop)] = {
            "psnr_db": round(float(np.mean([r["psnr_db"] for r in rows])), 4),
            "ssim": round(float(np.mean([r["ssim"] for r in rows])), 4),
            "delta_e76": round(float(np.mean([r["delta_e76"] for r in rows])), 4),
            "latent_mse": round(float(np.mean([r["latent_mse"] for r in rows])), 4),
            "hf_grad_ratio": round(float(np.mean([r["hf_grad_ratio"] for r in rows])), 4),
        }

    max_hop_metrics = hops_summary[str(hop_max)]
    summary = {
        "stage_a1_psnr_db": a1_eval["calibrated_phase_gated_mlp"]["psnr_db"],
        "stage_a1_r2": a1_eval["calibrated_phase_gated_mlp"]["r2"],
        "stage_a1_delta_e76": a1_eval["calibrated_phase_gated_mlp"]["delta_e76_overall"],
        f"stage_a2_hop{hop_max}_psnr_db": max_hop_metrics["psnr_db"],
        f"stage_a2_hop{hop_max}_ssim": max_hop_metrics["ssim"],
        f"stage_a2_hop{hop_max}_delta_e76": max_hop_metrics["delta_e76"],
        f"stage_a2_hop{hop_max}_latent_mse": max_hop_metrics["latent_mse"],
    }

    return {
        "kind": "vae_calibrator",
        "dataset": str(dataset_path),
        "dataset_meta": ds_meta,
        "runtime_plan": dataclasses.asdict(resolved_plan),
        "evaluation_config": {
            "eval_hops": list(eval_hops),
            "max_eval_clips": max_eval_clips,
        },
        "clips_evaluated": len(eval_clips),
        "stage_a1": a1_eval,
        "hops": hops_summary,
        "summary": summary,
    }


def _seam_pop_ratio(z: torch.Tensor, ctx_tok: int) -> float:
    """Ratio of cross-seam token L1 velocity to mean interior token L1 velocity."""
    diffs = (z[:, :, 1:] - z[:, :, :-1]).abs().mean(dim=(0, 1, 3, 4))
    seam_idx = ctx_tok - 1
    seam_vel = float(diffs[seam_idx].item())
    mask = torch.ones(diffs.shape[0], dtype=torch.bool, device=diffs.device)
    mask[seam_idx] = False
    interior = diffs[mask]
    denom = float(interior.mean().item()) if interior.numel() > 0 else seam_vel
    return float(seam_vel / max(1e-6, denom))


def _seam_luma_step_u8(projector: PhasePhotometricProjector, z: torch.Tensor, ctx_tok: int) -> float:
    """Absolute sRGB Rec.709 luminance jump (0..255 scale) across ``ctx_tok - 1 -> ctx_tok``."""
    pair = z[:, :, ctx_tok - 1 : ctx_tok + 1]
    rgb01 = projector.project_srgb01(pair, abs_offset=ctx_tok - 1, linear_only=True)
    luma = 0.2126 * rgb01[:, 0] + 0.7152 * rgb01[:, 1] + 0.0722 * rgb01[:, 2]
    return float((luma[:, 1].mean() - luma[:, 0].mean()).abs().item() * 255.0)


def evaluate_seam_adapter_dataset(
    recipe: Any,
    artifact_path: str | Path,
    dataset_path: str | Path,
    *,
    plan: Any | None = None,
    projector: PhasePhotometricProjector | None = None,
) -> dict[str, Any]:
    """Evaluate a ``seam_adapter`` artifact on held-out clips and real continuation pairs."""
    from tools.training.config import resolve_runtime_plan

    resolved_plan = plan if plan is not None else resolve_runtime_plan(recipe)
    device = torch.device(resolved_plan.device)
    test_latents, test_pairs, ds_meta = _load_eval_splits(dataset_path)

    ev = recipe.evaluation
    mdl = recipe.model
    max_eval_clips = int(ev.get("max_eval_clips", 6))
    max_real_pairs = int(ev.get("max_real_pairs", 8))
    window_tokens = int(mdl.get("window_tokens", 6))

    adapter = load_seam_transition_adapter(artifact_path, use_cache=False).to(device).eval()
    if projector is None:
        proj, _ = load_vae_roundtrip_calibrator()
        proj = proj.to(device).eval()
    else:
        proj = projector.to(device).eval()

    eligible_clips = [z for z in test_latents if int(z.shape[2]) >= 10][:max_eval_clips]
    if not eligible_clips and not test_pairs:
        raise ValueError(
            f"Dataset bundle {dataset_path} has no held-out clips (T >= 10) or continuation pairs for seam_adapter evaluation."
        )

    psnr_before, psnr_after = [], []
    mse_before, mse_after = [], []
    max_carry_err = 0.0

    with torch.no_grad():
        for idx, z_cpu in enumerate(eligible_clips):
            z_true = z_cpu.to(device=device, dtype=torch.float32)
            t_len = int(z_true.shape[2])
            c_tok = 7 if t_len >= 14 else max(2, t_len // 2)
            post_len = t_len - c_tok
            gen = torch.Generator(device="cpu").manual_seed(3000 + idx * 17)
            freeze_mix = 0.25 + 0.55 * float(torch.rand((), generator=gen).item())
            ch_shift = (torch.randn((1, z_true.shape[1], 1, 1, 1), generator=gen) * 0.14).to(device)
            ch_scale = (1.0 + torch.randn((1, z_true.shape[1], 1, 1, 1), generator=gen) * 0.08).to(device)
            taper = torch.exp(-0.22 * torch.arange(post_len, device=device, dtype=torch.float32)).view(1, 1, post_len, 1, 1)

            z_corrupt = z_true.clone()
            z_corrupt[:, :, c_tok] = (1.0 - freeze_mix) * z_true[:, :, c_tok] + freeze_mix * z_true[:, :, c_tok - 1]
            z_corrupt[:, :, c_tok:] = (z_corrupt[:, :, c_tok:] * (1.0 + (ch_scale - 1.0) * taper)) + ch_shift * taper

            z_fixed = adapter(z_corrupt, c_tok)
            carry_err = float((z_fixed[:, :, :c_tok] - z_corrupt[:, :, :c_tok]).abs().max().item())
            max_carry_err = max(max_carry_err, carry_err)

            win_hi = min(t_len, c_tok + window_tokens)
            sub_true = z_true[:, :, c_tok:win_hi]
            sub_corr = z_corrupt[:, :, c_tok:win_hi]
            sub_fix = z_fixed[:, :, c_tok:win_hi]
            mse_before.append(float(F.mse_loss(sub_corr, sub_true).item()))
            mse_after.append(float(F.mse_loss(sub_fix, sub_true).item()))

            rgb_true = proj.project_srgb01(sub_true, abs_offset=c_tok, linear_only=True)
            rgb_corr = proj.project_srgb01(sub_corr, abs_offset=c_tok, linear_only=True)
            rgb_fix = proj.project_srgb01(sub_fix, abs_offset=c_tok, linear_only=True)
            psnr_before.append(compute_psnr(rgb_corr, rgb_true))
            psnr_after.append(compute_psnr(rgb_fix, rgb_true))

    pop_before, pop_after = [], []
    luma_before, luma_after = [], []
    eval_pairs = [
        p
        for p in test_pairs
        if "curr_window" in p
        and int(p.get("ctx_tok", 0)) >= 1
        and int(p["curr_window"].shape[2]) > int(p.get("ctx_tok", 0)) + 1
    ][:max_real_pairs]

    with torch.no_grad():
        for pair in eval_pairs:
            z_curr = pair["curr_window"].float().to(device)
            c_tok = int(pair["ctx_tok"])
            z_fixed = adapter(z_curr, c_tok)
            carry_err = float((z_fixed[:, :, :c_tok] - z_curr[:, :, :c_tok]).abs().max().item())
            max_carry_err = max(max_carry_err, carry_err)

            pop_before.append(_seam_pop_ratio(z_curr, c_tok))
            pop_after.append(_seam_pop_ratio(z_fixed, c_tok))
            luma_before.append(_seam_luma_step_u8(proj, z_curr, c_tok))
            luma_after.append(_seam_luma_step_u8(proj, z_fixed, c_tok))

    summary: dict[str, float] = {
        "max_carry_err": round(max_carry_err, 6),
    }
    if psnr_before:
        summary["perturbed_seam_psnr_db_before"] = round(float(np.mean(psnr_before)), 3)
        summary["perturbed_seam_psnr_db_after"] = round(float(np.mean(psnr_after)), 3)
        summary["perturbed_seam_latent_mse_before"] = round(float(np.mean(mse_before)), 5)
        summary["perturbed_seam_latent_mse_after"] = round(float(np.mean(mse_after)), 5)
    if pop_before:
        summary["real_pairs_seam_pop_ratio_before"] = round(float(np.mean(pop_before)), 4)
        summary["real_pairs_seam_pop_ratio_after"] = round(float(np.mean(pop_after)), 4)
        summary["real_pairs_luma_step_u8_before"] = round(float(np.mean(luma_before)), 4)
        summary["real_pairs_luma_step_u8_after"] = round(float(np.mean(luma_after)), 4)

    return {
        "kind": "seam_adapter",
        "dataset": str(dataset_path),
        "dataset_meta": ds_meta,
        "runtime_plan": dataclasses.asdict(resolved_plan),
        "evaluation_config": {
            "max_eval_clips": max_eval_clips,
            "max_real_pairs": max_real_pairs,
            "window_tokens": window_tokens,
        },
        "clips_evaluated": len(eligible_clips),
        "real_pairs_evaluated": len(eval_pairs),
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
) -> dict[str, Any]:
    """Run read-only multi-segment temporal stability benchmark via ``h3_continuity.benchmark``."""
    from h3_continuity import benchmark

    seq_report = benchmark.evaluate_sequence(sequence_dir, every=every, plugins=plugins)
    comparison: dict[str, Any] | None = None
    if baseline_dir is not None:
        base_report = benchmark.evaluate_sequence(baseline_dir, every=every, plugins=plugins)
        comparison = benchmark.compare_reports(base_report, seq_report)

    active_thresholds = {
        k: float(v)
        for k, v in (thresholds or {}).items()
        if v is not None
    }
    gates = benchmark.evaluate_gates(seq_report, active_thresholds or None)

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
        result["thresholds"] = active_thresholds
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
    runtime_overrides: dict[str, Any] | None = None,
    plan: Any | None = None,
    dit: Any | None = None,
    vae: Any | None = None,
    projector: PhasePhotometricProjector | None = None,
    dit_checkpoint: str | Path | None = None,
    vae_checkpoint: str | Path | None = None,
) -> dict[str, Any]:
    """Run CPU invariants plus optional held-out dataset evaluation and sequence benchmark."""
    report = evaluate_artifact_cpu_invariants(recipe_path, artifact_path)
    dataset_report: dict[str, Any] | None = None
    benchmark_report: dict[str, Any] | None = None

    if dataset_path is not None:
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
        report["dataset_evaluation"] = dataset_report

    gates_passed = True
    if sequence_dir is not None:
        benchmark_report = evaluate_artifact_sequence(
            sequence_dir,
            baseline_dir=baseline_dir,
            every=every,
            plugins=plugins,
            thresholds=thresholds,
        )
        report["sequence_benchmark"] = benchmark_report
        gates_passed = bool(benchmark_report["gates"]["passed"])

    report["manifest_metrics"] = build_manifest_metrics(
        dataset_report=dataset_report,
        benchmark_report=benchmark_report,
    )
    report["passed"] = bool(report.get("invariants_passed", True) and gates_passed)
    return report


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Evaluate a trained H3 continuity weight artifact.")
    parser.add_argument("--config", required=True, help="Path to YAML recipe in configs/training/")
    parser.add_argument("--artifact", required=True, help="Path to .safetensors artifact to evaluate")
    parser.add_argument("--output", help="Optional path to write JSON evaluation report")

    ds_group = parser.add_argument_group("Held-out dataset evaluation")
    ds_group.add_argument("--dataset", help="Optional path to extracted .pt dataset bundle for recipe evaluation")
    ds_group.add_argument("--hf-cache", help="Override runtime.hf_cache_dir for standalone model checkpoints")
    ds_group.add_argument("--target", choices=["auto", "local", "colab"], help="Override runtime.target")
    ds_group.add_argument("--precision", choices=["auto", "bf16", "fp16", "fp32"], help="Override runtime.precision")
    ds_group.add_argument("--dit-checkpoint", help="Optional local path to MiniMax H3 DiT .safetensors checkpoint")
    ds_group.add_argument("--vae-checkpoint", help="Optional local path to MiniMax H3 Video VAE .safetensors checkpoint")

    seq_group = parser.add_argument_group("Sequence temporal benchmark & threshold gates")
    seq_group.add_argument("--sequence", help="Optional saved sequence folder (manifest.json) to benchmark read-only")
    seq_group.add_argument("--baseline", help="Optional baseline sequence folder for delta comparison (requires --sequence)")
    seq_group.add_argument("--every", type=int, default=8, help="Frame sampling stride for sequence benchmark (default: 8)")
    seq_group.add_argument("--plugin", action="append", help="Optional benchmark metric plugin(s): ssim, lpips, face_similarity, all")
    seq_group.add_argument("--max-delta-e", type=float, default=None, help="Gate: maximum allowed peak ΔE76")
    seq_group.add_argument("--max-mean-delta-e", type=float, default=None, help="Gate: maximum allowed mean ΔE76")
    seq_group.add_argument("--max-crackle", type=float, default=None, help="Gate: maximum allowed mean crackle")
    seq_group.add_argument("--max-crush16", type=float, default=None, help="Gate: maximum allowed mean crush16")
    seq_group.add_argument("--max-seam-luma-step", type=float, default=None, help="Gate: maximum allowed |seam L* step|")
    seq_group.add_argument("--max-overlap-mad", type=float, default=None, help="Gate: maximum allowed latent overlap MAD")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    thresholds = {
        "max_delta_e": args.max_delta_e,
        "max_mean_delta_e": args.max_mean_delta_e,
        "max_crackle": args.max_crackle,
        "max_crush16": args.max_crush16,
        "max_seam_luma_step": args.max_seam_luma_step,
        "max_overlap_mad": args.max_overlap_mad,
    }
    if args.baseline and not args.sequence:
        parser.error("--baseline requires --sequence")
    if any(v is not None for v in thresholds.values()) and not args.sequence:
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
        runtime_overrides={
            "hf_cache_dir": args.hf_cache,
            "target": args.target,
            "precision": args.precision,
        },
        dit_checkpoint=args.dit_checkpoint,
        vae_checkpoint=args.vae_checkpoint,
    )
    text = json.dumps(report, indent=2)
    if args.output:
        out = Path(args.output)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(text + "\n", encoding="utf-8")
    print(text)
    return 0 if report.get("passed", True) else 1


if __name__ == "__main__":
    raise SystemExit(main())
