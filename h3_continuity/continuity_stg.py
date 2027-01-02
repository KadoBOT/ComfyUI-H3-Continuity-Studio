"""Veda-compatible Context-Contrastive Spatio-Temporal Guidance (STG) for CFG=1 distilled MiniMax H3.

Implements training-free contrastive trajectory guidance (Nam et al., CVPR 2025 STG; Karras et al.,
NeurIPS 2024 Autoguidance) via ComfyUI's ``patches_replace["dit"][("double_block", b)]`` hook, which
``VedaSparseAttention`` leaves completely intact.
"""

from __future__ import annotations

from contextlib import contextmanager, nullcontext
import itertools
import math
import threading
from typing import NamedTuple
import uuid

import torch

from . import timing

WHO = "H3 Continuation Model"
STG_MODES = ("context_contrast", "temporal_skip", "hybrid")
DEFAULT_STG_SCALE = 0.0
DEFAULT_STG_MODE = "context_contrast"
DEFAULT_STG_BLOCKS = "28"
DEFAULT_STG_START = 0.10
DEFAULT_STG_END = 0.38
HYBRID_GEN_RESIDUAL_KEEP = 0.50
RESCALE_EPS = 1e-6

_H3C_STG_STATE_KEY = "_h3c_continuity_stg"
_H3C_STG_ACTIVE_KEY = "_h3c_stg_active_token"
_H3C_STG_PERTURBED_KEY = "_h3c_stg_perturbed_token"

_TOKEN_COUNTER = itertools.count(1)
_STG_TLS = threading.local()


class StgConfig(NamedTuple):
    scale: float
    mode: str
    blocks: tuple[int, ...]
    start: float
    end: float
    ctx_tok: int
    end_tok: int
    total_tok: int


def _tls_sets() -> tuple[set[int], set[int]]:
    active = getattr(_STG_TLS, "active_tokens", None)
    if active is None:
        active = set()
        _STG_TLS.active_tokens = active
    perturbed = getattr(_STG_TLS, "perturbed_tokens", None)
    if perturbed is None:
        perturbed = set()
        _STG_TLS.perturbed_tokens = perturbed
    return active, perturbed


class _StgRuntimeState:
    """Clone-safe runtime state shared between the UNet wrapper and double_block patches."""

    def __init__(self, config: StgConfig):
        self.token = next(_TOKEN_COUNTER)
        self.pert_uuid = uuid.uuid4()
        self.config = config
        self.clean_passes = 0
        self.perturbed_passes = 0
        self.skipped_window_passes = 0
        self.perturbed_block_calls = 0

    def __deepcopy__(self, memo):
        return self

    def reset_counters(self) -> None:
        self.clean_passes = 0
        self.perturbed_passes = 0
        self.skipped_window_passes = 0
        self.perturbed_block_calls = 0

    def is_active(self, transformer_options: dict | None = None) -> bool:
        if transformer_options and transformer_options.get(_H3C_STG_ACTIVE_KEY) == self.token:
            return True
        active, _ = _tls_sets()
        return self.token in active

    def is_perturbed(self, transformer_options: dict | None = None) -> bool:
        if transformer_options and transformer_options.get(_H3C_STG_PERTURBED_KEY) == self.token:
            return True
        _, perturbed = _tls_sets()
        return self.token in perturbed

    @contextmanager
    def enter_eval(self):
        active, _ = _tls_sets()
        active.add(self.token)
        try:
            yield
        finally:
            active.discard(self.token)

    @contextmanager
    def enter_perturbed(self):
        _, perturbed = _tls_sets()
        perturbed.add(self.token)
        try:
            yield
        finally:
            perturbed.discard(self.token)


def get_stg_state(model) -> _StgRuntimeState | None:
    """Return the active ``_StgRuntimeState`` attached to a patched ``ModelPatcher``, or ``None``."""
    opts = getattr(model, "model_options", None)
    if not isinstance(opts, dict):
        return None
    state = opts.get(_H3C_STG_STATE_KEY)
    return state if isinstance(state, _StgRuntimeState) else None


def parse_stg_blocks(text: str, *, who: str = WHO) -> tuple[int, ...]:
    """Parse comma/semicolon-separated DiT block indices and inclusive ranges (e.g. ``'28'``, ``'27-29, 32'``)."""
    blocks: set[int] = set()
    for part in str(text if text is not None else "").replace(";", ",").split(","):
        ends = [end.strip() for end in part.split("-")]
        if ends == [""]:
            continue
        if len(ends) > 2 or not all(end.isdigit() for end in ends):
            raise ValueError(
                f"{who}: cannot read stg_blocks {part.strip()!r}; use block numbers or ranges such as '28' or '28, 32'."
            )
        lo, hi = min(map(int, ends)), max(map(int, ends))
        blocks.update(range(lo, hi + 1))
    return tuple(sorted(blocks))


def validate_stg_params(
    stg_scale: float = DEFAULT_STG_SCALE,
    stg_mode: str = DEFAULT_STG_MODE,
    stg_blocks: str = DEFAULT_STG_BLOCKS,
    stg_start: float = DEFAULT_STG_START,
    stg_end: float = DEFAULT_STG_END,
) -> tuple[float, str, tuple[int, ...], float, float]:
    """Validate STG parameters and return normalized ``(scale, mode, blocks, start, end)``."""
    scale = float(stg_scale)
    if not math.isfinite(scale) or scale < 0.0:
        raise ValueError(f"{WHO}: stg_scale must be a finite number >= 0.0 (got {stg_scale!r}).")
    mode = str(stg_mode)
    if mode not in STG_MODES:
        raise ValueError(f"{WHO}: unsupported stg_mode {stg_mode!r}; expected one of {STG_MODES}.")
    blocks = parse_stg_blocks(stg_blocks)
    if scale > 0.0 and not blocks:
        raise ValueError(f"{WHO}: stg_blocks must specify at least one DiT block when stg_scale > 0.")
    start = float(stg_start)
    end = float(stg_end)
    if not math.isfinite(start) or not math.isfinite(end) or not (0.0 <= start <= 1.0) or not (0.0 <= end <= 1.0):
        raise ValueError(f"{WHO}: stg_start and stg_end must be within [0.0, 1.0] (got [{stg_start!r}, {stg_end!r}]).")
    if start > end:
        raise ValueError(f"{WHO}: stg_start ({start:g}) must be <= stg_end ({end:g}).")
    return scale, mode, blocks, start, end


def resolve_segment_tokens(segment) -> tuple[int, int, int, bool]:
    """Resolve ``(ctx_tok, end_tok, total_tok, skip_video)`` from an H3 ``SegmentPlan``."""
    if segment is None:
        return 0, 0, 0, False
    record = getattr(segment, "timeline", None) or {}
    skip_video = bool(
        "flatten" in record or record.get("audio_only") or record.get("patch_kind") == "audio_patch"
    )
    is_patch = "patch" in record
    carried_video = getattr(segment, "carried_video", None)
    if carried_video is None:
        ctx_tok = 0
    elif is_patch and torch.is_tensor(carried_video) and carried_video.ndim >= 3:
        ctx_tok = int(carried_video.shape[2])
    else:
        context_frames = int(getattr(segment, "context_frames", 0) or 0)
        if context_frames > 0:
            ctx_tok = timing.tokens_for_frames(context_frames)
        elif torch.is_tensor(carried_video) and carried_video.ndim >= 3:
            ctx_tok = int(carried_video.shape[2])
        else:
            ctx_tok = 0

    ending_video = getattr(segment, "ending_video", None)
    end_tok = (
        int(ending_video.shape[2])
        if (torch.is_tensor(ending_video) and ending_video.ndim >= 3)
        else 0
    )
    frames = int(getattr(segment, "frames", 0) or 0)
    try:
        total_tok = timing.tokens_for_frames(frames) if frames > 0 else 0
    except ValueError:
        total_tok = 0
    return ctx_tok, end_tok, total_tok, skip_video


def normalized_step_progress(sigma: float, sample_sigmas=None) -> float:
    """Map current noise level ``sigma`` to normalized sampling progress ``u in [0.0, 1.0]``.

    When ``sample_sigmas`` is present (ComfyUI's descending schedule ``[s_0, ..., s_{N-1}, 0]``),
    matches ``protection.py``'s ``step_idx / (N - 1)`` progression (with smooth piecewise-linear
    interpolation for multi-stage solvers). Otherwise falls back to Flow-Matching ``1 - sigma``.
    """
    sigma_norm = float(sigma) / 1000.0 if float(sigma) > 1.0 + 1e-5 else float(sigma)
    if sample_sigmas is not None:
        if torch.is_tensor(sample_sigmas):
            sched = sample_sigmas.detach().double().cpu().flatten().tolist()
        else:
            sched = [float(v) for v in sample_sigmas]
        if sched and sched[0] > 1.0 + 1e-5:
            sched = [v / 1000.0 for v in sched]
        active = sched[:-1] if (len(sched) >= 2 and abs(sched[-1]) <= 1e-9) else sched
        n = len(active)
        if n >= 2 and all(math.isfinite(v) for v in active):
            if all(a > b for a, b in zip(active, active[1:])):
                if sigma_norm >= active[0]:
                    return 0.0
                if sigma_norm <= active[-1]:
                    return 1.0
                for k in range(n - 1):
                    hi, lo = active[k], active[k + 1]
                    if hi >= sigma_norm >= lo:
                        frac = (hi - sigma_norm) / max(1e-12, hi - lo)
                        return (k + frac) / float(n - 1)
            step_idx = min(range(n), key=lambda k: abs(active[k] - sigma_norm))
            return step_idx / float(n - 1)
    return max(0.0, min(1.0, 1.0 - sigma_norm))


def in_stg_window(sigma: float, start: float, end: float, sample_sigmas=None) -> bool:
    """Return ``True`` iff ``sigma > 0`` falls inside the inclusive progress window ``[start, end]``."""
    if not math.isfinite(sigma) or sigma <= 1e-6:
        return False
    u = normalized_step_progress(sigma, sample_sigmas)
    return bool((start - 1e-7) <= u <= (end + 1e-7))


def _resolve_video_token_span(
    h: torch.Tensor,
    layout,
    expected_total_tok: int,
) -> tuple[int, int, int, int] | None:
    """Return ``(va, vb, latent_t, frame_tokens)`` for packed DiT hidden state ``h``."""
    seq_len = int(h.shape[-2])
    if layout is not None:
        segs = getattr(layout, "segments", None)
        sig = getattr(layout, "signature", None)
        if segs and sig and len(sig) >= 4:
            video_seg = next((s for s in segs if s[2] == "video"), None)
            if video_seg is None:
                return None
            va, vb, _ = int(video_seg[0]), int(video_seg[1]), video_seg[2]
            latent_t, lat_h, lat_w = int(sig[1]), int(sig[2]), int(sig[3])
            if latent_t <= 0 or va < 0 or vb > seq_len or vb <= va:
                return None
            hp, wp = max(1, lat_h // 2), max(1, lat_w // 2)
            patch_ft = hp * wp
            if (vb - va) == latent_t * patch_ft:
                return va, vb, latent_t, patch_ft
            if (vb - va) % latent_t == 0:
                return va, vb, latent_t, (vb - va) // latent_t
            return None
    if expected_total_tok > 0 and seq_len >= expected_total_tok and seq_len % expected_total_tok == 0:
        return 0, seq_len, expected_total_tok, seq_len // expected_total_tok
    return None


def _pause_malloc_graph():
    """Pause ComfyUI's aimdo allocation graph so STG temporary buffers never break or bloat block graphs."""
    try:
        import comfy.model_prefetch as cmp  # type: ignore[import-not-found]
        pause_fn = getattr(cmp, "pause_malloc_graph", None)
        if callable(pause_fn):
            return pause_fn()
    except Exception:
        pass
    return nullcontext()


def _blend_span_inplace(dst_span: torch.Tensor, src_orig: torch.Tensor, keep: float, chunk_rows: int = 4096) -> None:
    """Blend ``dst_span <- src_orig + keep * (dst_span - src_orig)`` in bounded slices without full-sequence FP32 copies."""
    if keep <= 0.0:
        dst_span.copy_(src_orig.to(dtype=dst_span.dtype))
        return
    total_rows = int(dst_span.shape[-2])
    step = max(1, int(chunk_rows))
    for r0 in range(0, total_rows, step):
        r1 = min(total_rows, r0 + step)
        d_sub = dst_span[..., r0:r1, :]
        o_sub = src_orig[..., r0:r1, :].float()
        d_sub.copy_((o_sub + keep * (d_sub.float() - o_sub)).to(dtype=dst_span.dtype))


def _compute_prefix_mean(h_ctx: torch.Tensor) -> torch.Tensor:
    """Compute spatiotemporal mean across inherited prefix video tokens ``[..., N_ctx, D]``."""
    ctx_f = h_ctx.float()
    if int(ctx_f.shape[-2]) > 1:
        pooled = ctx_f.mean(dim=-2, keepdim=True)
    else:
        pooled = ctx_f.mean(dim=-1, keepdim=True)
    return pooled.expand_as(h_ctx).to(dtype=h_ctx.dtype)


class _StgDoubleBlockPatch:
    """ComfyUI ``patches_replace["dit"][("double_block", b)]`` wrapper for Veda-safe STG perturbation."""

    _h3c_continuity_stg = True

    def __init__(self, block_index: int, state: _StgRuntimeState, previous=None):
        self.block_index = int(block_index)
        self.state = state
        self.previous = previous

    def _call_inner(self, args: dict, extra_args: dict) -> dict:
        if self.previous is not None:
            return self.previous(args, extra_args)
        return extra_args["original_block"](args)

    def __call__(self, args: dict, extra_args: dict) -> dict:
        topts = args.get("transformer_options") or {}
        if not self.state.is_perturbed(topts) or topts.get("context_window") is not None:
            return self._call_inner(args, extra_args)

        h_in = args.get("img")
        if not torch.is_tensor(h_in) or h_in.ndim not in (2, 3):
            return self._call_inner(args, extra_args)

        cfg = self.state.config
        layout = args.get("layout")
        if layout is None:
            layout = topts.get("minimax_h3_layout")
        resolved = _resolve_video_token_span(h_in, layout, cfg.total_tok)
        if resolved is None:
            return self._call_inner(args, extra_args)

        va, vb, latent_t, frame_tokens = resolved
        ctx_span = min(max(0, cfg.ctx_tok), latent_t)
        end_span = min(max(0, cfg.end_tok), max(0, latent_t - ctx_span))
        gen_span = latent_t - ctx_span - end_span

        s_ctx0 = va
        s_ctx1 = va + ctx_span * frame_tokens
        s_gen0 = s_ctx1
        s_gen1 = vb - end_span * frame_tokens

        mode = cfg.mode
        if mode == "temporal_skip":
            if gen_span <= 0:
                return self._call_inner(args, extra_args)
            with _pause_malloc_graph():
                gen_orig = h_in[..., s_gen0:s_gen1, :].clone()
                h_work = h_in.clone()
            res = self._call_inner(dict(args, img=h_work), extra_args)
            with _pause_malloc_graph():
                h_out = res["img"]
                if h_out.data_ptr() == h_in.data_ptr():
                    h_out = h_out.clone()
                h_out[..., s_gen0:s_gen1, :].copy_(gen_orig.to(dtype=h_out.dtype))
                del gen_orig
            self.state.perturbed_block_calls += 1
            return dict(res, img=h_out)

        if mode == "context_contrast":
            if ctx_span <= 0:
                return self._call_inner(args, extra_args)
            with _pause_malloc_graph():
                ctx_orig = h_in[..., s_ctx0:s_ctx1, :].clone()
                ctx_mean = _compute_prefix_mean(ctx_orig)
                if torch.allclose(ctx_orig.float(), ctx_mean.float(), rtol=1e-5, atol=1e-6):
                    del ctx_orig, ctx_mean
                    self.state.perturbed_block_calls += 1
                    return self._call_inner(args, extra_args)
                h_work = h_in.clone()
                h_work[..., s_ctx0:s_ctx1, :] = ctx_mean
            res = self._call_inner(dict(args, img=h_work), extra_args)
            with _pause_malloc_graph():
                h_out = res["img"]
                if h_out.data_ptr() == h_in.data_ptr():
                    h_out = h_out.clone()
                # Keep block b's residual update (against immutable pre-block ctx_mean, since real DiTBlock
                # mutates args["img"] in place via _mod_gate) while preserving clean prefix highway features.
                _blend_ctx = (ctx_orig.float() + (h_out[..., s_ctx0:s_ctx1, :].float() - ctx_mean.float())).to(dtype=h_out.dtype)
                h_out[..., s_ctx0:s_ctx1, :].copy_(_blend_ctx)
                del ctx_orig, ctx_mean, _blend_ctx
            self.state.perturbed_block_calls += 1
            return dict(res, img=h_out)

        # mode == "hybrid": combines prefix-continuity contrast with generated-token residual block damping.
        if ctx_span <= 0 and gen_span <= 0:
            return self._call_inner(args, extra_args)
        with _pause_malloc_graph():
            ctx_orig = h_in[..., s_ctx0:s_ctx1, :].clone() if ctx_span > 0 else None
            ctx_mean = _compute_prefix_mean(ctx_orig) if ctx_orig is not None else None
            has_ctx_contrast = (
                ctx_orig is not None
                and ctx_mean is not None
                and not torch.allclose(ctx_orig.float(), ctx_mean.float(), rtol=1e-5, atol=1e-6)
            )
            gen_orig = h_in[..., s_gen0:s_gen1, :].clone() if gen_span > 0 else None
            h_work = h_in.clone()
            if has_ctx_contrast:
                h_work[..., s_ctx0:s_ctx1, :] = ctx_mean
        res = self._call_inner(dict(args, img=h_work), extra_args)
        with _pause_malloc_graph():
            h_out = res["img"]
            if h_out.data_ptr() == h_in.data_ptr():
                h_out = h_out.clone()
            if has_ctx_contrast and ctx_orig is not None and ctx_mean is not None:
                _blend_ctx = (ctx_orig.float() + (h_out[..., s_ctx0:s_ctx1, :].float() - ctx_mean.float())).to(dtype=h_out.dtype)
                h_out[..., s_ctx0:s_ctx1, :].copy_(_blend_ctx)
                del _blend_ctx
            del ctx_orig, ctx_mean
            if gen_orig is not None:
                keep = HYBRID_GEN_RESIDUAL_KEEP if ctx_span > 0 else 0.0
                _blend_span_inplace(h_out[..., s_gen0:s_gen1, :], gen_orig, keep)
                del gen_orig
        self.state.perturbed_block_calls += 1
        return dict(res, img=h_out)


def combine_guided_velocity(
    v_clean: torch.Tensor,
    v_pert: torch.Tensor,
    stg_scale: float,
    *,
    ctx_tok: int = 0,
    end_tok: int = 0,
    denoise_mask: torch.Tensor | None = None,
    eps: float = RESCALE_EPS,
) -> torch.Tensor:
    """Combine ``v_clean`` and ``v_pert`` with per-phase/per-channel variance-clamped velocity rescaling.

    Guarantees:
    - ``std(v_stg) <= std(v_clean)`` per (phase, channel), per phase, and across the generated video span.
    - Exact zero guidance delta on frozen carried prefix ``:ctx_tok`` and frozen ending ``-end_tok:``
      (preserving ``carryErr == 0.0``).
    """
    scale_w = float(stg_scale)
    if scale_w <= 0.0 or v_clean.ndim != 5 or torch.equal(v_clean, v_pert):
        return v_clean

    total_t = int(v_clean.shape[2])
    c0 = min(max(0, int(ctx_tok)), total_t)
    gen_end = max(c0, total_t - max(0, int(end_tok)))
    if c0 >= gen_end:
        return v_clean

    orig_dtype = v_clean.dtype
    vc_gen = v_clean[:, :, c0:gen_end].float()
    vp_gen = v_pert[:, :, c0:gen_end].float()
    delta = vc_gen - vp_gen
    if float(delta.abs().max().item()) == 0.0:
        return v_clean

    v_raw = vc_gen + scale_w * delta
    t_gen = gen_end - c0
    p0 = [k for k in range(t_gen) if (c0 + k) % 5 == 0]
    p1 = [k for k in range(t_gen) if (c0 + k) % 5 != 0]

    v_rescaled = v_raw.clone()
    for idx in (p0, p1):
        if not idx:
            continue
        uc = vc_gen[:, :, idx]
        ur = v_raw[:, :, idx]
        std_c = uc.std(dim=(2, 3, 4), unbiased=False, keepdim=True)
        std_r = ur.std(dim=(2, 3, 4), unbiased=False, keepdim=True)
        gain_pc = torch.where(std_r > std_c, std_c / (std_r + eps), torch.ones_like(std_c))
        up = ur * gain_pc

        p_std_c = uc.std(dim=(1, 2, 3, 4), unbiased=False, keepdim=True)
        p_std_u = up.std(dim=(1, 2, 3, 4), unbiased=False, keepdim=True)
        gain_p = torch.where(p_std_u > p_std_c, p_std_c / (p_std_u + eps), torch.ones_like(p_std_c))
        v_rescaled[:, :, idx] = up * gain_p

    g_std_c = vc_gen.std(dim=(1, 2, 3, 4), unbiased=False, keepdim=True)
    g_std_u = v_rescaled.std(dim=(1, 2, 3, 4), unbiased=False, keepdim=True)
    gain_g = torch.where(g_std_u > g_std_c, g_std_c / (g_std_u + eps), torch.ones_like(g_std_c))
    v_rescaled = v_rescaled * gain_g

    if (
        denoise_mask is not None
        and torch.is_tensor(denoise_mask)
        and denoise_mask.ndim == 5
        and int(denoise_mask.shape[2]) == total_t
    ):
        m_sub = denoise_mask[:, :, c0:gen_end].to(device=v_rescaled.device)
        if m_sub.shape[-2:] == v_rescaled.shape[-2:] and m_sub.shape[1] in (1, v_rescaled.shape[1]):
            frozen = (m_sub == 0).expand_as(v_rescaled)
            v_rescaled = torch.where(frozen, vc_gen, v_rescaled)

    out_gen = v_rescaled.to(dtype=orig_dtype)
    if orig_dtype in (torch.float16, torch.bfloat16):
        q_std = out_gen.float().std(dim=(1, 2, 3, 4), unbiased=False, keepdim=True)
        if bool((q_std > g_std_c).any()):
            fix = torch.where(q_std > g_std_c, (g_std_c / (q_std + 1e-4)) * 0.996, torch.ones_like(q_std))
            out_gen = (v_rescaled * fix).to(dtype=orig_dtype)

    out = v_clean.clone()
    out[:, :, c0:gen_end] = out_gen
    return out


def _unpack_video_stream(tensor, shapes):
    """Unpack ``tensor`` into ``(video_5d, rest_streams, pack_kind)``."""
    if getattr(tensor, "is_nested", False):
        streams = list(tensor.tensors)
        return streams[0], streams[1:], "nested"
    if shapes is not None and len(shapes) >= 2 and torch.is_tensor(tensor) and tensor.ndim != 5:
        import comfy.utils
        streams = list(comfy.utils.unpack_latents(tensor, shapes))
        return streams[0], streams[1:], "packed"
    return tensor, (), "direct"


def _unpack_video_denoise_mask(denoise_mask, shapes):
    """Extract a 5D video denoise mask from plain, nested, or packed AV masks."""
    if denoise_mask is None:
        return None
    is_nested = getattr(denoise_mask, "is_nested", False)
    if is_nested:
        if not getattr(denoise_mask, "tensors", None):
            return None
    elif not torch.is_tensor(denoise_mask):
        return None
    elif denoise_mask.ndim != 5:
        try:
            if shapes is None or len(shapes) < 2:
                return None
            expected_len = sum(math.prod(int(d) for d in s[1:]) for s in shapes)
        except (TypeError, ValueError):
            return None
        if (
            denoise_mask.ndim != 3
            or int(denoise_mask.shape[1]) != 1
            or int(denoise_mask.shape[2]) != expected_len
        ):
            return None
    try:
        vid_mask, _, _ = _unpack_video_stream(denoise_mask, shapes)
    except (IndexError, RuntimeError, TypeError, ValueError):
        return None
    if torch.is_tensor(vid_mask) and vid_mask.ndim == 5:
        return vid_mask
    return None


def _repack_video_stream(video: torch.Tensor, rest, pack_kind: str):
    if pack_kind == "nested":
        from comfy.nested_tensor import NestedTensor
        return NestedTensor((video, *rest))
    if pack_kind == "packed":
        import comfy.utils
        return comfy.utils.pack_latents((video, *rest))[0]
    return video


def _invoke_wrapper_chain(prev_wrapper, apply_model, args: dict):
    if prev_wrapper is not None:
        return prev_wrapper(apply_model, args)
    return apply_model(args["input"], args["timestep"], **args["c"])


def _merge_dit_patches(c: dict, patcher_dit_patches: dict) -> dict:
    """Ensure STG ``patches_replace['dit']`` entries are visible in ``c['transformer_options']``."""
    c_topts = dict(c.get("transformer_options") or {})
    patches_replace = dict(c_topts.get("patches_replace") or {})
    dit_map = dict(patches_replace.get("dit") or {})
    for key, patch in patcher_dit_patches.items():
        if key not in dit_map:
            dit_map[key] = patch
    patches_replace["dit"] = dit_map
    c_topts["patches_replace"] = patches_replace
    return dict(c, transformer_options=c_topts)


def apply_continuity_stg(
    model,
    segment,
    *,
    stg_scale: float = DEFAULT_STG_SCALE,
    stg_mode: str = DEFAULT_STG_MODE,
    stg_blocks: str = DEFAULT_STG_BLOCKS,
    stg_start: float = DEFAULT_STG_START,
    stg_end: float = DEFAULT_STG_END,
):
    """Return a cloned ``ModelPatcher`` wired with Veda-compatible Context-Contrastive STG, or ``model`` unchanged."""
    scale, mode, blocks, start, end = validate_stg_params(
        stg_scale=stg_scale,
        stg_mode=stg_mode,
        stg_blocks=stg_blocks,
        stg_start=stg_start,
        stg_end=stg_end,
    )
    if scale == 0.0:
        return model

    ctx_tok, end_tok, total_tok, skip_video = resolve_segment_tokens(segment)
    if skip_video:
        return model
    if mode == "context_contrast" and ctx_tok <= 0:
        return model
    if total_tok > 0 and (ctx_tok + end_tok) >= total_tok:
        return model

    if not hasattr(model, "clone") or not hasattr(model, "model_options"):
        raise ValueError(f"{WHO}: expected a ComfyUI ModelPatcher when stg_scale > 0.")

    core = getattr(model, "model", None)
    dm = getattr(core, "diffusion_model", None)
    dm_blocks = getattr(dm, "blocks", None)
    if hasattr(dm_blocks, "__len__") and len(dm_blocks) > 0:
        block_count = len(dm_blocks)
        invalid = [b for b in blocks if b < 0 or b >= block_count]
        if invalid:
            raise ValueError(
                f"{WHO}: stg_blocks {invalid} do not exist in this model (valid range 0..{block_count - 1})."
            )

    config = StgConfig(
        scale=scale,
        mode=mode,
        blocks=blocks,
        start=start,
        end=end,
        ctx_tok=ctx_tok,
        end_tok=end_tok,
        total_tok=total_tok,
    )
    state = _StgRuntimeState(config)

    m = model.clone()
    m.model_options[_H3C_STG_STATE_KEY] = state

    existing_dit = ((m.model_options.get("transformer_options") or {}).get("patches_replace") or {}).get("dit") or {}
    stg_dit_patches: dict[tuple[str, int], _StgDoubleBlockPatch] = {}
    for b_idx in blocks:
        prev_patch = existing_dit.get(("double_block", b_idx))
        while prev_patch is not None and getattr(prev_patch, "_h3c_continuity_stg", False):
            prev_patch = getattr(prev_patch, "previous", None)
        patch = _StgDoubleBlockPatch(b_idx, state, previous=prev_patch)
        m.set_model_patch_replace(patch, "dit", "double_block", b_idx)
        stg_dit_patches[("double_block", b_idx)] = patch

    prev_wrapper = m.model_options.get("model_function_wrapper")
    while prev_wrapper is not None and getattr(prev_wrapper, "_h3c_continuity_stg", False):
        prev_wrapper = getattr(prev_wrapper, "_previous_wrapper", None)

    def stg_unet_wrapper(apply_model, args: dict):
        c = args.get("c") or {}
        c_topts = c.get("transformer_options") or {}
        if state.is_active(c_topts) or c_topts.get("context_window") is not None:
            return _invoke_wrapper_chain(prev_wrapper, apply_model, args)

        c_base = _merge_dit_patches(c, stg_dit_patches)
        c_base_topts = dict(c_base["transformer_options"])
        c_base_topts[_H3C_STG_ACTIVE_KEY] = state.token
        clean_args = dict(args, c=dict(c_base, transformer_options=c_base_topts))

        timestep = args["timestep"]
        sigma_val = float(timestep.detach().float().flatten()[0].item())
        sample_sigmas = c_base_topts.get("sample_sigmas")
        if sample_sigmas is None:
            sample_sigmas = (m.model_options.get("transformer_options") or {}).get("sample_sigmas")

        with state.enter_eval():
            state.clean_passes += 1
            clean_out = _invoke_wrapper_chain(prev_wrapper, apply_model, clean_args)

            if not in_stg_window(sigma_val, config.start, config.end, sample_sigmas):
                state.skipped_window_passes += 1
                return clean_out

            cond_or_uncond = args.get("cond_or_uncond")
            if cond_or_uncond is not None and 0 not in cond_or_uncond:
                state.skipped_window_passes += 1
                return clean_out

            c_pert_topts = dict(c_base_topts)
            c_pert_topts[_H3C_STG_PERTURBED_KEY] = state.token
            base_uuids = tuple(c_base_topts.get("uuids") or ())
            c_pert_topts["uuids"] = [*base_uuids, state.pert_uuid]
            pert_args = dict(args, c=dict(c_base, transformer_options=c_pert_topts))

            with state.enter_perturbed():
                state.perturbed_passes += 1
                pert_out = _invoke_wrapper_chain(prev_wrapper, apply_model, pert_args)

        shapes = c.get("latent_shapes") or getattr(core, "latent_shapes", None)
        x_in = args["input"]
        vid_clean, rest_clean, pack_kind = _unpack_video_stream(clean_out, shapes)
        vid_pert, _, _ = _unpack_video_stream(pert_out, shapes)
        if not torch.is_tensor(vid_clean) or vid_clean.ndim != 5:
            return clean_out

        has_calc_denoised = callable(getattr(getattr(core, "model_sampling", None), "calculate_denoised", None))
        denoise_mask = _unpack_video_denoise_mask(c.get("denoise_mask"), shapes)
        sigma_eff = sigma_val / 1000.0 if sigma_val > 1.0 + 1e-5 else sigma_val

        if has_calc_denoised and sigma_eff > 1e-6:
            vid_in, _, _ = _unpack_video_stream(x_in, shapes)
            inv_sigma = 1.0 / float(sigma_eff)
            v_clean = (vid_in.float() - vid_clean.float()) * inv_sigma
            v_pert = (vid_in.float() - vid_pert.float()) * inv_sigma
            v_stg = combine_guided_velocity(
                v_clean,
                v_pert,
                config.scale,
                ctx_tok=config.ctx_tok,
                end_tok=config.end_tok,
                denoise_mask=denoise_mask,
            )
            c0 = min(max(0, config.ctx_tok), int(vid_clean.shape[2]))
            gen_end = max(c0, int(vid_clean.shape[2]) - max(0, config.end_tok))
            vid_guided = vid_clean.clone()
            if c0 < gen_end:
                guided_span = vid_in[:, :, c0:gen_end].float() - float(sigma_eff) * v_stg[:, :, c0:gen_end]
                vid_guided[:, :, c0:gen_end] = guided_span.to(dtype=vid_clean.dtype)
        else:
            vid_guided = combine_guided_velocity(
                vid_clean,
                vid_pert,
                config.scale,
                ctx_tok=config.ctx_tok,
                end_tok=config.end_tok,
                denoise_mask=denoise_mask,
            )

        if cond_or_uncond is not None and len(cond_or_uncond) == int(vid_clean.shape[0]) and any(tag != 0 for tag in cond_or_uncond):
            vid_mixed = vid_clean.clone()
            for row_idx, tag in enumerate(cond_or_uncond):
                if tag == 0:
                    vid_mixed[row_idx] = vid_guided[row_idx]
            vid_guided = vid_mixed

        return _repack_video_stream(vid_guided, rest_clean, pack_kind)

    stg_unet_wrapper._h3c_continuity_stg = True
    stg_unet_wrapper._previous_wrapper = prev_wrapper
    m.set_model_unet_function_wrapper(stg_unet_wrapper)
    return m
