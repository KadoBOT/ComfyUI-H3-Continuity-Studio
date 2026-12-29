"""Standalone pure-PyTorch MiniMax H3 Video VAE & 50-Block DiT loader for Google Colab GPUs.

Mirrors ComfyUI's ``comfy/ldm/minimax/vae.py`` (``EncoderFCN3D`` + 36-layer ``ViT3DDecoder``)
and ``comfy/ldm/minimax/model.py`` (50-block ``MiniMaxH3Model`` with curve AdaLN and split-half
3D RoPE) in pure PyTorch so reproducible GPU training & multi-hop evaluation run directly on a
clean Colab H100 / G4 runtime without requiring a full ComfyUI installation.
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

import torch
import torch.nn as nn
import torch.nn.functional as F
from safetensors import safe_open

IMAGENET_MEAN = (0.485, 0.456, 0.406)
IMAGENET_STD = (0.229, 0.224, 0.225)

LATENTS_MEAN = [
    0.858090341091156, -0.9606591463088989, 1.0661640167236328, -0.5090325474739075,
    -0.2727581858634949, -1.3675414323806763, -0.2553254961967468, -0.26907554268836975,
    -0.5376840829849243, -0.0464097298681736, 0.6657370328903198, 0.19690127670764923,
    -0.5460608005523682, -0.4035342037677765, -0.23683024942874908, 0.25928452610969543,
    -0.30133944749832153, 0.211341992020607, -1.1206848621368408, 0.3581933379173279,
    -0.04225143790245056, 0.2604829967021942, 0.22864092886447906, 0.7056031823158264,
]

LATENTS_STD = [
    1.2223774194717407, 1.2767263650894165, 1.68317747116088865, 1.7549455165863037,
    1.5636216402053833, 2.194143533706665, 0.96531379222869875, 1.05698859691619875,
    0.841948926448822, 0.7729952931404114, 1.8955937623977661, 0.946841835975647,
    0.7996809482574463, 0.44988900423049925, 0.7197399735450745, 0.69362932443618775,
    2.961095094680786, 2.7694199085235595, 3.0496184825897215, 2.1088054180145265,
    3.276226282119751, 3.1627357006073, 2.28168129920959475, 2.6127843856811525,
]

FRAME_PER_TOKEN = (1, 4, 4, 4, 4)
FRAME_RESCALE = 5.0 / 3.0
VISUAL_COND_TIMESTEP = 0.999
AUDIO_COND_TIMESTEP = 1.0


def rms_norm_pure(x: torch.Tensor, weight: torch.Tensor | None = None, eps: float = 1e-5) -> torch.Tensor:
    xf = x.float()
    out = xf * torch.rsqrt(xf.pow(2).mean(dim=-1, keepdim=True) + eps)
    if weight is not None:
        out = out * weight.float()
    return out.to(x.dtype)


def rms_rope_split_half_pure(
    q: torch.Tensor,
    k: torch.Tensor,
    freqs_cis: torch.Tensor,
    q_scale: torch.Tensor,
    k_scale: torch.Tensor | None = None,
    epsilon: float = 1e-5,
    rot_dim: int = 0,
) -> tuple[torch.Tensor, torch.Tensor]:
    """Per-head RMSNorm + partial split-half RoPE matching ``comfy_kitchen.rms_rope_split_half``."""
    if k_scale is None:
        k_scale = q_scale
    head_dim = q.shape[-1]
    rot = rot_dim if rot_dim else head_dim
    half = rot // 2

    def _apply(x: torch.Tensor, scale: torch.Tensor) -> torch.Tensor:
        xf = x.float()
        inv_rms = torch.rsqrt(xf.pow(2).mean(dim=-1, keepdim=True) + epsilon)
        xn = (xf * inv_rms * scale.float().view(1, 1, 1, -1)).to(x.dtype)
        x0 = xn[..., :half].float()
        x1 = xn[..., half:rot].float()
        f00 = freqs_cis[..., 0, 0].float()
        f01 = freqs_cis[..., 0, 1].float()
        f10 = freqs_cis[..., 1, 0].float()
        f11 = freqs_cis[..., 1, 1].float()
        o0 = (f00 * x0 + f01 * x1).to(x.dtype)
        o1 = (f10 * x0 + f11 * x1).to(x.dtype)
        if rot < head_dim:
            return torch.cat([o0, o1, xn[..., rot:]], dim=-1)
        return torch.cat([o0, o1], dim=-1)

    return _apply(q, q_scale), _apply(k, k_scale)


# ==============================================================================
# 1. Standalone MiniMaxH3VideoVAE (EncoderFCN3D + 36-Layer ViT3DDecoder)
# ==============================================================================


class CausalConv3d(nn.Conv3d):
    def __init__(self, in_channels: int, out_channels: int, kernel_size: Any, stride: Any = 1, padding: Any = 0):
        super().__init__(in_channels, out_channels, kernel_size=kernel_size, stride=stride, padding=0)
        self.causal_padding = (padding,) * 3 if isinstance(padding, int) else tuple(padding)

    def forward(
        self,
        x: torch.Tensor,
        pre_norm: nn.Module | None = None,
        spatial_pad: tuple[int, int, int, int] | None = None,
        residual: torch.Tensor | None = None,
    ) -> torch.Tensor:
        pad_t, pad_h, pad_w = self.causal_padding
        if spatial_pad is None:
            spatial_pad = (pad_w, pad_w, pad_h, pad_h)
        front = pad_t * 2

        if pre_norm is not None:
            x = F.silu(pre_norm(x))
        if any(spatial_pad):
            x = F.pad(x, (*spatial_pad, 0, 0), mode="reflect")
        if front:
            x = F.pad(x, (0, 0, 0, 0, front, 0), mode="constant", value=0.0)

        out = F.conv3d(x, self.weight.to(x.dtype), self.bias.to(x.dtype) if self.bias is not None else None, self.stride)
        if residual is not None:
            out = out + residual
        return out


class TemporalIsolatedGroupNorm(nn.GroupNorm):
    def forward(self, x: torch.Tensor) -> torch.Tensor:
        if x.dim() == 5:
            b, c, t, h, w = x.shape
            x2 = x.permute(0, 2, 1, 3, 4).contiguous().view(b * t, c, 1, h, w)
            y = F.group_norm(
                x2.float(),
                self.num_groups,
                self.weight.float() if self.weight is not None else None,
                self.bias.float() if self.bias is not None else None,
                self.eps,
            ).to(x.dtype)
            return y.view(b, t, c, h, w).permute(0, 2, 1, 3, 4).contiguous()
        return super().forward(x)


class Downsample3D(nn.Module):
    def __init__(self, in_channels: int, out_channels: int, time_stride: int = 1, space_stride: int = 2):
        super().__init__()
        self.space_stride = space_stride
        self.conv = CausalConv3d(
            in_channels,
            out_channels,
            kernel_size=3,
            padding=(1, 0, 0),
            stride=(time_stride, space_stride, space_stride),
        )

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        if self.space_stride == 2:
            return self.conv(x, spatial_pad=(0, 1, 0, 1))
        return self.conv(x)


class ResnetBlock3D(nn.Module):
    def __init__(self, in_channels: int, out_channels: int | None = None):
        super().__init__()
        self.in_channels = in_channels
        out_channels = in_channels if out_channels is None else out_channels
        self.out_channels = out_channels
        self.norm1 = TemporalIsolatedGroupNorm(32, in_channels, eps=1e-6, affine=True)
        self.norm2 = TemporalIsolatedGroupNorm(32, out_channels, eps=1e-6, affine=True)
        self.conv1 = CausalConv3d(in_channels, out_channels, kernel_size=3, padding=1)
        self.conv2 = CausalConv3d(out_channels, out_channels, kernel_size=3, padding=1)
        if in_channels != out_channels:
            self.nin_shortcut = CausalConv3d(in_channels, out_channels, kernel_size=1)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        h = self.conv1(x, pre_norm=self.norm1)
        if self.in_channels != self.out_channels:
            x = self.nin_shortcut(x)
        return self.conv2(h, pre_norm=self.norm2, residual=x)


class EncoderFCN3D(nn.Module):
    def __init__(
        self,
        ch: int = 128,
        ch_mult: tuple[int, ...] = (1, 2, 2, 4, 4, 8),
        space_down: tuple[int, ...] = (2, 2, 2, 2, 1, 1),
        time_down: tuple[int, ...] = (1, 2, 2, 1, 1, 1),
        num_res_blocks: int = 2,
        in_channels: int = 3,
        z_channels: int = 24,
        double_z: bool = True,
    ):
        super().__init__()
        self.num_levels = len(ch_mult)
        self.num_res_blocks = [num_res_blocks] * self.num_levels
        block_mid = [ch * ch_mult[i] for i in range(self.num_levels)]
        block_in = [block_mid[0]] + block_mid[:-1]
        block_out = block_mid

        self.conv_in = CausalConv3d(in_channels, block_in[0], kernel_size=3, padding=1)
        self.down = nn.ModuleList()
        for i_level in range(self.num_levels):
            down = nn.Module()
            down.block = nn.ModuleList(
                [
                    ResnetBlock3D(
                        in_channels=block_in[i_level] if i == 0 else block_mid[i_level],
                        out_channels=block_mid[i_level],
                    )
                    for i in range(self.num_res_blocks[i_level])
                ]
            )
            if space_down[i_level] * time_down[i_level] > 1:
                down.downsample = Downsample3D(
                    block_mid[i_level],
                    block_out[i_level],
                    time_stride=time_down[i_level],
                    space_stride=space_down[i_level],
                )
            self.down.append(down)

        self.norm_out = TemporalIsolatedGroupNorm(32, block_out[-1], eps=1e-6, affine=True)
        self.conv_out = CausalConv3d(
            block_out[-1],
            2 * z_channels if double_z else z_channels,
            kernel_size=3,
            padding=1,
        )

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        h = self.conv_in(x)
        for i_level in range(self.num_levels):
            for i_block in range(self.num_res_blocks[i_level]):
                h = self.down[i_level].block[i_block](h)
            if hasattr(self.down[i_level], "downsample"):
                h = self.down[i_level].downsample(h)
        return self.conv_out(h, pre_norm=self.norm_out)


def _create_token_ids(patch_dims: tuple[int, ...], device: torch.device, dtype: torch.dtype) -> torch.Tensor:
    coords_list = []
    for dim_size in patch_dims:
        coords = torch.arange(0.5, dim_size, dtype=torch.float32, device=device) / dim_size
        coords_list.append(2.0 * coords - 1.0)
    coords = torch.stack(torch.meshgrid(*coords_list, indexing="ij"), dim=-1)
    return coords.flatten(0, len(patch_dims) - 1).unsqueeze(0).to(dtype)


class RotaryEmbeddingND(nn.Module):
    def __init__(self, dim: int, rotary_base: float = 100.0, n_dim: int = 3):
        super().__init__()
        self.n_dim = n_dim
        self.angle_scale = 2.0 * math.pi
        inv_freq = 1.0 / (rotary_base ** torch.arange(0, 1, 2 * n_dim / dim, dtype=torch.float32))
        self.register_buffer("inv_freq", inv_freq, persistent=False)

    def forward(self, img_ids: torch.Tensor) -> torch.Tensor:
        angles = self.angle_scale * img_ids[:, :, :, None].float() * self.inv_freq.to(img_ids.device)[None, None, None, :]
        angles = angles.flatten(2, 3)
        c, s = torch.cos(angles), torch.sin(angles)
        table = torch.stack([c, -s, s, c], dim=-1).reshape(*angles.shape[:2], 1, angles.shape[-1], 2, 2)
        return table.to(img_ids.dtype)


class ViTFeedForward(nn.Module):
    def __init__(self, dim: int, mult: int = 4, bias: bool = True):
        super().__init__()
        inner = dim * mult
        self.w1 = nn.Linear(dim, inner * 2, bias=bias)
        self.w2 = nn.Linear(inner, dim, bias=bias)

    def forward(self, x: torch.Tensor, pre_norm_weight: torch.Tensor, residual: torch.Tensor, scale: torch.Tensor, eps: float = 1e-5) -> torch.Tensor:
        xn = rms_norm_pure(x, pre_norm_weight, eps=eps)
        a, b = F.linear(xn, self.w1.weight.to(xn.dtype), self.w1.bias.to(xn.dtype) if self.w1.bias is not None else None).chunk(2, dim=-1)
        h = F.silu(a) * b
        out = F.linear(h, self.w2.weight.to(h.dtype), self.w2.bias.to(h.dtype) if self.w2.bias is not None else None)
        return residual + out * scale.to(out.dtype)


class ViTAttention(nn.Module):
    def __init__(self, heads: int = 32, dim_head: int = 64, bias: bool = True, eps: float = 1e-5):
        super().__init__()
        self.heads = heads
        self.dim_head = dim_head
        self.eps = eps
        inner = heads * dim_head
        self.register_buffer("qk_norm_scale", torch.ones(dim_head), persistent=False)
        self.to_qkv = nn.Linear(inner, inner * 3, bias=bias)
        self.to_out = nn.Linear(inner, inner, bias=bias)

    def attend(self, x: torch.Tensor, rotary_pos_emb: torch.Tensor, norm1_weight: torch.Tensor) -> torch.Tensor:
        bsz, seq_len, _ = x.shape
        xn = rms_norm_pure(x, norm1_weight, eps=self.eps)
        qkv = F.linear(xn, self.to_qkv.weight.to(xn.dtype), self.to_qkv.bias.to(xn.dtype) if self.to_qkv.bias is not None else None)
        qkv = qkv.view(bsz, seq_len, self.heads, 3 * self.dim_head)
        q, k, v = torch.chunk(qkv, 3, dim=-1)
        q, k = rms_rope_split_half_pure(
            q,
            k,
            rotary_pos_emb,
            self.qk_norm_scale.to(q.device),
            epsilon=self.eps,
            rot_dim=rotary_pos_emb.shape[-3] * 2,
        )
        out = F.scaled_dot_product_attention(q.transpose(1, 2), k.transpose(1, 2), v.transpose(1, 2))
        return out.transpose(1, 2).reshape(bsz, seq_len, -1)


class ViTTransformerBlock(nn.Module):
    def __init__(self, heads: int = 32, dim_head: int = 64, bias: bool = True, eps: float = 1e-5):
        super().__init__()
        dim = heads * dim_head
        self.eps = eps
        self.norm1 = nn.RMSNorm(dim, eps=eps, elementwise_affine=True)
        self.attn = ViTAttention(heads=heads, dim_head=dim_head, bias=bias, eps=eps)
        self.scale1 = nn.Parameter(torch.empty(dim))
        self.norm2 = nn.RMSNorm(dim, eps=eps, elementwise_affine=True)
        self.ff = ViTFeedForward(dim=dim, bias=bias)
        self.scale2 = nn.Parameter(torch.empty(dim))

    def forward(self, x: torch.Tensor, rotary_pos_emb: torch.Tensor) -> torch.Tensor:
        attn_out = self.attn.attend(x, rotary_pos_emb, self.norm1.weight)
        proj = F.linear(
            attn_out,
            self.attn.to_out.weight.to(attn_out.dtype),
            self.attn.to_out.bias.to(attn_out.dtype) if self.attn.to_out.bias is not None else None,
        )
        x = x + proj * self.scale1.to(x.dtype)
        return self.ff(x, self.norm2.weight, x, self.scale2, eps=self.eps)


class ViT3DDecoder(nn.Module):
    def __init__(
        self,
        patch_size: int = 16,
        patch_size_t: int = 4,
        in_channels: int = 24,
        out_channels: int = 3,
        num_layers: int = 36,
        heads: int = 32,
        dim_head: int = 64,
        rope_theta: float = 100.0,
        rope_dim_ratio: float = 0.75,
        rope_dims: int = 3,
        num_register_tokens: int = 4,
    ):
        super().__init__()
        dim = heads * dim_head
        self.patch_size = patch_size
        self.patch_size_t = patch_size_t
        self.out_channels = out_channels
        self.num_register_tokens = num_register_tokens

        self.pos_embed = RotaryEmbeddingND(int(dim_head * rope_dim_ratio), rope_theta, n_dim=rope_dims)
        self.x_embedder = nn.Linear(in_channels, dim)
        self.register_tokens = nn.Parameter(torch.empty(1, num_register_tokens, dim))
        self.register_buffer("mask_token", torch.empty(1, 1, dim))
        self.transformer_blocks = nn.ModuleList(
            [ViTTransformerBlock(heads=heads, dim_head=dim_head) for _ in range(num_layers)]
        )
        self.norm_out = nn.LayerNorm(dim, eps=1e-5, elementwise_affine=True)
        self.proj_out = nn.Linear(dim, out_channels * patch_size_t * patch_size * patch_size)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        b, _, lat_t, lat_h, lat_w = x.shape
        xt = x.flatten(2).transpose(1, 2)
        h = F.linear(xt, self.x_embedder.weight.to(xt.dtype), self.x_embedder.bias.to(xt.dtype))
        num_patches = h.shape[1]
        num_suffix = 1 + self.num_register_tokens
        h = torch.cat([h, self.register_tokens.to(h.dtype).expand(b, -1, -1), torch.zeros_like(h[:, 0:1, :])], dim=1)

        img_ids = _create_token_ids((lat_t, lat_h, lat_w), x.device, x.dtype).expand(b, -1, -1)
        suffix_ids = torch.zeros((b, num_suffix, 3), device=x.device, dtype=img_ids.dtype)
        rot = self.pos_embed(torch.cat([img_ids, suffix_ids], dim=1))

        for blk in self.transformer_blocks:
            h = blk(h, rot)

        hn = F.layer_norm(h.float(), (h.shape[-1],), self.norm_out.weight.float(), self.norm_out.bias.float(), 1e-5).to(h.dtype)
        out = F.linear(hn[:, :num_patches], self.proj_out.weight.to(hn.dtype), self.proj_out.bias.to(hn.dtype))
        out = out.view(b, lat_t, lat_h, lat_w, self.out_channels, self.patch_size_t, self.patch_size, self.patch_size)
        return out.permute(0, 4, 1, 5, 2, 6, 3, 7).reshape(
            b, self.out_channels, lat_t * self.patch_size_t, lat_h * self.patch_size, lat_w * self.patch_size
        )


class StandaloneMiniMaxH3VideoVAE(nn.Module):
    """Exact standalone ``MiniMaxH3VideoVAE`` loading ``minimax_h3_video_vae_fp16.safetensors``."""

    def __init__(
        self,
        tiling: bool = True,
        tile_size: int = 256,
        tile_overlap_min: int = 64,
        num_layers: int = 36,
        ch: int = 128,
        ch_mult: tuple[int, ...] = (1, 2, 2, 4, 4, 8),
        num_res_blocks: int = 2,
        heads: int = 32,
        dim_head: int = 64,
    ):
        super().__init__()
        self.vae_ratio = 16
        self.vae_ratio_t = 4
        self.clip_length = 17
        self.token_drop = 3
        self.frame_pre_padding = (-self.clip_length) % self.vae_ratio_t  # 3
        self.tokens_chunk_size = math.ceil(self.clip_length / self.vae_ratio_t)  # 5
        self.token_overlap = (-self.token_drop) % self.tokens_chunk_size  # 2
        self.frame_overlap = max(self.token_overlap * self.vae_ratio_t - self.frame_pre_padding, 0)  # 5
        self.tiling = tiling
        self.tile_size = tile_size
        self.tile_overlap_min = tile_overlap_min

        self.encoder = EncoderFCN3D(ch=ch, ch_mult=ch_mult, num_res_blocks=num_res_blocks)
        self.quant_conv = nn.Conv3d(48, 48, 1)
        self.post_quant_conv = nn.Conv3d(24, 24, 1)
        self.decoder = ViT3DDecoder(num_layers=num_layers, heads=heads, dim_head=dim_head)

        self.register_buffer("latents_mean", torch.tensor(LATENTS_MEAN, dtype=torch.float32))
        self.register_buffer("latents_std", torch.tensor(LATENTS_STD, dtype=torch.float32))
        self.register_buffer("pixel_mean", torch.tensor(IMAGENET_MEAN, dtype=torch.float32).view(1, 3, 1, 1, 1), persistent=False)
        self.register_buffer("pixel_std", torch.tensor(IMAGENET_STD, dtype=torch.float32).view(1, 3, 1, 1, 1), persistent=False)

    @classmethod
    def from_safetensors(
        cls,
        ckpt_path: str,
        device: torch.device | str = "cuda",
        dtype: torch.dtype = torch.float16,
        **init_kwargs: Any,
    ) -> "StandaloneMiniMaxH3VideoVAE":
        dev = torch.device(device)
        with torch.device("meta"):
            model = cls(**init_kwargs)
        sd: dict[str, torch.Tensor] = {}
        with safe_open(ckpt_path, framework="pt", device="cpu") as f:
            for k in f.keys():
                sd[k] = f.get_tensor(k).to(device=dev, dtype=dtype)
        missing, unexpected = model.load_state_dict(sd, strict=False, assign=True)
        if missing:
            raise RuntimeError(f"Missing keys loading MiniMaxH3VideoVAE: {missing[:10]}")
        if unexpected:
            raise RuntimeError(f"Unexpected keys loading MiniMaxH3VideoVAE: {unexpected[:10]}")
        # Materialize non-persistent buffers after meta-init
        model.pixel_mean = torch.tensor(IMAGENET_MEAN, dtype=torch.float32, device=dev).view(1, 3, 1, 1, 1)
        model.pixel_std = torch.tensor(IMAGENET_STD, dtype=torch.float32, device=dev).view(1, 3, 1, 1, 1)
        rot_dim = int(model.decoder.transformer_blocks[0].attn.dim_head * 0.75)
        model.decoder.pos_embed.inv_freq = 1.0 / (
            100.0 ** torch.arange(0, 1, 2 * 3 / rot_dim, dtype=torch.float32, device=dev)
        )
        dh = int(model.decoder.transformer_blocks[0].attn.dim_head)
        for blk in model.decoder.transformer_blocks:
            blk.attn.qk_norm_scale = torch.ones(dh, dtype=dtype, device=dev)
        model.requires_grad_(False)
        model.eval()
        return model

    def _normalize_pixels_01(self, x01: torch.Tensor) -> torch.Tensor:
        """Normalize ``[B, 3, T, H, W]`` pixels in ``[0, 1]`` to ImageNet stats in model dtype."""
        w_dtype = self.quant_conv.weight.dtype
        norm = (x01.float() - self.pixel_mean.float().to(x01.device)) / self.pixel_std.float().to(x01.device)
        return norm.to(w_dtype)

    def _finalize_pixels(self, raw: torch.Tensor) -> torch.Tensor:
        px = raw.float() * self.pixel_std.float().to(raw.device) + self.pixel_mean.float().to(raw.device)
        return px.clamp(0.0, 1.0)

    def _split_tiles(self, input_len: int) -> tuple[list[int], list[int], list[int]]:
        if not self.tiling or self.tile_size >= input_len:
            return [0], [input_len], []
        n = math.ceil(input_len / self.tile_size)
        while True:
            overlaps = [self.tile_overlap_min] * (n - 1)
            rem = self.tile_size * n - sum(overlaps) - input_len
            if rem < 0:
                n += 1
            else:
                break
        for i in range(rem // self.vae_ratio):
            overlaps[i % (n - 1)] += self.vae_ratio
        starts = [0]
        for i in range(n - 1):
            starts.append(starts[-1] + self.tile_size - overlaps[i])
        return starts, [self.tile_size] * n, overlaps

    def _blend(self, a: torch.Tensor, b: torch.Tensor, extent: int, dim: int) -> torch.Tensor:
        extent = min(a.shape[dim], b.shape[dim], extent)
        if extent <= 0:
            return b
        pos = torch.arange(extent, device=b.device, dtype=b.dtype)
        wa = (1.0 - pos / extent).view([extent if d == (dim % a.ndim) else 1 for d in range(a.ndim)])
        wb = (pos / extent).view([extent if d == (dim % a.ndim) else 1 for d in range(a.ndim)])
        sa = [slice(None)] * a.ndim
        sa[dim] = slice(-extent, None)
        sb = [slice(None)] * b.ndim
        sb[dim] = slice(0, extent)
        blended = a[tuple(sa)] * wa + b[tuple(sb)] * wb
        if extent < b.shape[dim]:
            sr = [slice(None)] * b.ndim
            sr[dim] = slice(extent, None)
            return torch.cat([blended, b[tuple(sr)]], dim=dim)
        return blended

    def _encode_moments_tiled(self, x: torch.Tensor) -> torch.Tensor:
        h, w = x.shape[-2], x.shape[-1]
        y_idx, y_len, y_ov = self._split_tiles(h)
        x_idx, x_len, x_ov = self._split_tiles(w)
        if len(y_idx) == 1 and len(x_idx) == 1:
            return F.conv3d(self.encoder(x), self.quant_conv.weight.to(x.dtype), self.quant_conv.bias.to(x.dtype))
        rows = []
        for ip, il in zip(y_idx, y_len):
            row = []
            for jp, jl in zip(x_idx, x_len):
                tile = x[..., ip : ip + il, jp : jp + jl]
                row.append(F.conv3d(self.encoder(tile), self.quant_conv.weight.to(x.dtype), self.quant_conv.bias.to(x.dtype)))
            rows.append(row)
        ly = [o // self.vae_ratio for o in y_ov]
        lx = [o // self.vae_ratio for o in x_ov]
        res_rows = []
        for i, row in enumerate(rows):
            r_row = []
            for j, tile in enumerate(row):
                if i > 0:
                    tile = self._blend(rows[i - 1][j], tile, ly[i - 1], dim=-2)
                if j > 0:
                    tile = self._blend(row[j - 1], tile, lx[j - 1], dim=-1)
                if i < len(rows) - 1:
                    tile = tile[..., : -ly[i], :]
                if j < len(row) - 1:
                    tile = tile[..., :, : -lx[j]]
                r_row.append(tile)
            res_rows.append(torch.cat(r_row, dim=-1))
        return torch.cat(res_rows, dim=-2)

    def _decode_pixels_tiled(self, z: torch.Tensor) -> torch.Tensor:
        h, w = z.shape[-2] * self.vae_ratio, z.shape[-1] * self.vae_ratio
        y_idx, y_len, y_ov = self._split_tiles(h)
        x_idx, x_len, x_ov = self._split_tiles(w)
        if len(y_idx) == 1 and len(x_idx) == 1:
            pq = F.conv3d(z, self.post_quant_conv.weight.to(z.dtype), self.post_quant_conv.bias.to(z.dtype))
            return self.decoder(pq)
        rows = []
        for ip, il in zip(y_idx, y_len):
            zi, zl = ip // self.vae_ratio, il // self.vae_ratio
            row = []
            for jp, jl in zip(x_idx, x_len):
                zj, zlw = jp // self.vae_ratio, jl // self.vae_ratio
                sub = z[..., zi : zi + zl, zj : zj + zlw]
                pq = F.conv3d(sub, self.post_quant_conv.weight.to(z.dtype), self.post_quant_conv.bias.to(z.dtype))
                row.append(self.decoder(pq))
            rows.append(row)
        res_rows = []
        for i, row in enumerate(rows):
            r_row = []
            for j, tile in enumerate(row):
                if i > 0:
                    tile = self._blend(rows[i - 1][j], tile, y_ov[i - 1], dim=-2)
                if j > 0:
                    tile = self._blend(row[j - 1], tile, x_ov[j - 1], dim=-1)
                if i < len(rows) - 1:
                    tile = tile[..., : -y_ov[i], :]
                if j < len(row) - 1:
                    tile = tile[..., :, : -x_ov[j]]
                r_row.append(tile)
            res_rows.append(torch.cat(r_row, dim=-1))
        return torch.cat(res_rows, dim=-2)

    def _decode_temporal_chunks(self, z_len: int) -> tuple[int, int]:
        pseudo = z_len + self.token_drop
        pad_tok = (-pseudo) % self.tokens_chunk_size
        pseudo += pad_tok
        num_chunks = pseudo // self.tokens_chunk_size - 1
        if num_chunks < 1:
            pad_tok += self.tokens_chunk_size
            num_chunks += 1
        return pad_tok, num_chunks

    def _decode_output_frames(self, z_len: int) -> int:
        if z_len == 1:
            return 1
        pad_tok, num_chunks = self._decode_temporal_chunks(z_len)
        padded = z_len + pad_tok
        chunk_dec = self.tokens_chunk_size * self.vae_ratio_t
        total_f = 0
        final_ov = 0
        for i in range(num_chunks):
            t0 = i * self.tokens_chunk_size
            t1 = t0 + self.tokens_chunk_size + self.token_overlap
            clen = max(0, min(t1, padded) - min(t0, padded)) * self.vae_ratio_t
            for j in range(2):
                f0 = j * chunk_dec
                f1 = min(f0 + chunk_dec, clen)
                cf = max(0, f1 - f0 - self.frame_pre_padding)
                if j == 0:
                    total_f += cf
                else:
                    final_ov = cf
        total_f += final_ov
        intra_tail = self.clip_length % self.vae_ratio_t
        pad_f = sum(
            (intra_tail if (z_len + k) % self.tokens_chunk_size == 0 else self.vae_ratio_t)
            for k in range(pad_tok)
        )
        return total_f - pad_f

    @torch.no_grad()
    def decode_01(self, z: torch.Tensor) -> torch.Tensor:
        """Decode normalized H3 latent ``[B, 24, T_lat, H, W]`` -> float32 pixels ``[B, 3, F, 16H, 16W]`` in ``[0, 1]``."""
        dev = self.quant_conv.weight.device
        dt = self.quant_conv.weight.dtype
        zin = z.to(device=dev, dtype=torch.float32)
        lm = self.latents_mean.float().view(1, -1, 1, 1, 1).to(dev)
        ls = self.latents_std.float().view(1, -1, 1, 1, 1).to(dev)
        z_denorm = (zin * ls + lm).to(dt)

        z_len = int(z_denorm.shape[2])
        total_frames = self._decode_output_frames(z_len)
        if z_len == 1:
            rep = z_denorm.repeat(1, 1, self.tokens_chunk_size, 1, 1)
            dec = self._decode_pixels_tiled(rep)[:, :, self.frame_pre_padding : self.frame_pre_padding + 1]
            return self._finalize_pixels(dec)

        pad_tok, num_chunks = self._decode_temporal_chunks(z_len)
        if pad_tok > 0:
            z_denorm = torch.cat([z_denorm, z_denorm[:, :, -1:].repeat(1, 1, pad_tok, 1, 1)], dim=2)

        chunk_dec = self.tokens_chunk_size * self.vae_ratio_t
        parts: list[torch.Tensor] = []
        dec_overlap: torch.Tensor | None = None
        emitted = 0

        for i in range(num_chunks):
            t0 = i * self.tokens_chunk_size
            t1 = t0 + self.tokens_chunk_size + self.token_overlap
            clip_dec = self._decode_pixels_tiled(z_denorm[:, :, t0:t1])
            for j in range(2):
                f0 = j * chunk_dec
                f1 = min(f0 + chunk_dec, int(clip_dec.shape[2]))
                part = clip_dec[:, :, f0:f1][:, :, self.frame_pre_padding :]
                if j == 0:
                    if dec_overlap is not None:
                        part = self._blend(dec_overlap, part, self.frame_overlap, dim=-3)
                        dec_overlap = None
                    take = min(int(part.shape[2]), total_frames - emitted)
                    if take > 0:
                        parts.append(self._finalize_pixels(part[:, :, :take]))
                        emitted += take
                else:
                    dec_overlap = part.contiguous()
            if i == num_chunks - 1 and dec_overlap is not None:
                take = min(int(dec_overlap.shape[2]), total_frames - emitted)
                if take > 0:
                    parts.append(self._finalize_pixels(dec_overlap[:, :, :take]))
                    emitted += take
                dec_overlap = None
        return torch.cat(parts, dim=2)

    @torch.no_grad()
    def encode_01(self, x01: torch.Tensor) -> torch.Tensor:
        """Encode float pixels ``[B, 3, F, H, W]`` in ``[0, 1]`` -> normalized H3 latent ``[B, 24, T_lat, H/16, W/16]``."""
        dev = self.quant_conv.weight.device
        total_frames = int(x01.shape[2])
        if total_frames == 1:
            mom = self._encode_moments_tiled(self._normalize_pixels_01(x01.to(dev)))[:, :, -1:]
        else:
            z_list = []
            n_clips = math.ceil(total_frames / self.clip_length)
            for i in range(n_clips):
                clip_x = x01[:, :, i * self.clip_length : (i + 1) * self.clip_length].to(dev)
                if clip_x.shape[2] < self.clip_length:
                    pad_f = clip_x[:, :, -1:].repeat(1, 1, self.clip_length - clip_x.shape[2], 1, 1)
                    clip_x = torch.cat([clip_x, pad_f], dim=2)
                z_list.append(self._encode_moments_tiled(self._normalize_pixels_01(clip_x)))
            mom = torch.cat(z_list, dim=2)
            drop_tokens = (n_clips * self.clip_length - total_frames) // self.vae_ratio_t
            if drop_tokens > 0:
                mom = mom[:, :, :-drop_tokens]

        mean = torch.chunk(mom.float(), 2, dim=1)[0]
        lm = self.latents_mean.float().view(1, -1, 1, 1, 1).to(dev)
        ls = self.latents_std.float().view(1, -1, 1, 1, 1).to(dev)
        return (mean - lm) / ls


# ==============================================================================
# 2. Standalone 50-Block MiniMaxH3Model DiT (for Real GPU Seam LoRA Training)
# ==============================================================================


def _time_shift_sigma(sigma: torch.Tensor | float, from_shift: float, to_shift: float) -> torch.Tensor | float:
    base = sigma / (from_shift + sigma * (1.0 - from_shift))
    return to_shift * base / (1.0 + (to_shift - 1.0) * base)


def patchify_video(latent: torch.Tensor, patch_size: tuple[int, int, int] = (1, 2, 2)) -> torch.Tensor:
    b, c, tf, hf, wf = latent.shape
    pt, ph, pw = patch_size
    t, h, w = tf // pt, hf // ph, wf // pw
    x = latent.reshape(b, c, t, pt, h, ph, w, pw)
    return torch.einsum("nctrhpwq->nthwcrpq", x).reshape(b * t * h * w, c * pt * ph * pw)


def unpatchify_video(rows: torch.Tensor, t: int, h: int, w: int, c: int = 24, patch_size: tuple[int, int, int] = (1, 2, 2)) -> torch.Tensor:
    pt, ph, pw = patch_size
    x = rows.reshape(-1, t, h, w, c, pt, ph, pw)
    return torch.einsum("nthwcrpq->nctrhpwq", x).reshape(-1, c, t * pt, h * ph, w * pw)


def pack_audio(latent: torch.Tensor) -> torch.Tensor:
    _, c, ch, t = latent.shape
    return latent[0].permute(1, 2, 0).reshape(ch * t, c)


def _axis_from_sqrt_area(dim: int, patch: int, sqrt_area: float) -> torch.Tensor:
    ratio = dim / sqrt_area
    n = dim // patch
    return (torch.arange(n, dtype=torch.float64) * (ratio / n) + (1.0 - ratio) / 2.0) * 32.0


def _frame_grid(h: int, w: int) -> tuple[torch.Tensor, torch.Tensor]:
    area = math.sqrt(h * w)
    hh, ww = torch.meshgrid(_axis_from_sqrt_area(h, 2, area), _axis_from_sqrt_area(w, 2, area), indexing="ij")
    return torch.stack([hh.reshape(-1), ww.reshape(-1)], dim=-1), _axis_from_sqrt_area(w, 2, area)


def _video_t_grid(n: int, origin: float) -> torch.Tensor:
    spans = torch.tensor([FRAME_RESCALE * FRAME_PER_TOKEN[k % 5] for k in range(n)], dtype=torch.float64)
    return float(origin) + torch.cat([torch.zeros(1, dtype=torch.float64), spans[:-1].cumsum(0)])


def _call_linear_safe(mod: nn.Module, x: torch.Tensor) -> torch.Tensor:
    if isinstance(mod, nn.Linear):
        w = mod.weight
        if w.dtype in (torch.float8_e4m3fn, torch.float8_e5m2):
            b = mod.bias.to(x.dtype) if mod.bias is not None else None
            return F.linear(x, w.to(x.dtype), b)
        return F.linear(
            x.to(w.dtype),
            w,
            mod.bias.to(w.dtype) if mod.bias is not None else None,
        ).to(x.dtype)
    return mod(x).to(x.dtype)


class StandaloneDiTAttention(nn.Module):
    def __init__(self, hidden: int = 5376, heads: int = 56, head_dim: int = 128, eps: float = 1e-5):
        super().__init__()
        self.heads = heads
        self.head_dim = head_dim
        self.eps = eps
        inner = heads * head_dim
        self.qkv_proj = nn.Linear(hidden, inner * 3, bias=False)
        self.q_norm = nn.RMSNorm(head_dim, eps=eps)
        self.k_norm = nn.RMSNorm(head_dim, eps=eps)
        self.out_proj = nn.Linear(inner, hidden, bias=False)

    def forward(self, x: torch.Tensor, rope_freqs: torch.Tensor) -> torch.Tensor:
        s = x.shape[0]
        q, k, v = _call_linear_safe(self.qkv_proj, x).split(self.heads * self.head_dim, dim=-1)
        q = q.view(1, s, self.heads, self.head_dim)
        k = k.view(1, s, self.heads, self.head_dim)
        v = v.view(1, s, self.heads, self.head_dim)
        q, k = rms_rope_split_half_pure(
            q,
            k,
            rope_freqs,
            self.q_norm.weight,
            self.k_norm.weight,
            epsilon=self.eps,
            rot_dim=rope_freqs.shape[-3] * 2,
        )
        out = F.scaled_dot_product_attention(q.transpose(1, 2), k.transpose(1, 2), v.transpose(1, 2))
        return _call_linear_safe(self.out_proj, out.transpose(1, 2).reshape(s, -1))


class StandaloneDiTMLP(nn.Module):
    def __init__(self, hidden: int = 5376, ffn: int = 14336):
        super().__init__()
        self.fc1 = nn.Linear(hidden, ffn * 2, bias=False)
        self.fc2 = nn.Linear(ffn, hidden, bias=False)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        a, b = _call_linear_safe(self.fc1, x).chunk(2, dim=-1)
        return _call_linear_safe(self.fc2, F.silu(a) * b)


class StandaloneAdalnProj(nn.Module):
    def __init__(self, t_dim: int, hidden: int, expand: int, modalities: int, apply_silu: bool = False):
        super().__init__()
        self.expand = expand
        self.modalities = modalities
        self.hidden = hidden
        self.apply_silu = apply_silu
        self.linear = nn.Linear(t_dim, expand * hidden * modalities, bias=True)

    def forward(self, t_emb: torch.Tensor) -> tuple[torch.Tensor, ...]:
        x = F.silu(t_emb) if self.apply_silu else t_emb
        w_dt = self.linear.weight.dtype
        b = self.linear.bias.to(w_dt) if self.linear.bias is not None else None
        out = F.linear(x.to(w_dt), self.linear.weight, b)
        out = out.view(out.shape[0] * self.modalities, self.expand * self.hidden)
        return out.chunk(self.expand, dim=-1)


def _mod_scale_shift_functional(
    h: torch.Tensor, shift: torch.Tensor, scale: torch.Tensor, segments: list[tuple[int, int, Any]]
) -> torch.Tensor:
    parts = []
    for a, b, row in segments:
        sc = scale[row].float()
        sh = shift[row].float()
        parts.append((h[a:b].float() * (1.0 + sc) + sh).to(h.dtype))
    return torch.cat(parts, dim=0)


def _mod_gate_functional(
    x: torch.Tensor, gate: torch.Tensor, other: torch.Tensor, segments: list[tuple[int, int, Any]]
) -> torch.Tensor:
    parts = []
    for a, b, row in segments:
        gt = gate[row].float()
        parts.append((x[a:b].float() + other[a:b].float() * gt).to(x.dtype))
    return torch.cat(parts, dim=0)


class StandaloneDiTBlock(nn.Module):
    def __init__(self, hidden: int = 5376, heads: int = 56, head_dim: int = 128, ffn: int = 14336, t_dim: int = 8):
        super().__init__()
        self.norm1 = nn.RMSNorm(hidden, eps=1e-5)
        self.norm2 = nn.RMSNorm(hidden, eps=1e-5)
        self.attn = StandaloneDiTAttention(hidden, heads, head_dim, eps=1e-5)
        self.mlp = StandaloneDiTMLP(hidden, ffn)
        self.adaln_proj = StandaloneAdalnProj(t_dim, hidden, 6, 3, apply_silu=False)

    def forward(
        self,
        x: torch.Tensor,
        t_emb: torch.Tensor,
        mod_segments: list[tuple[int, int, Any]],
        rope_freqs: torch.Tensor,
    ) -> torch.Tensor:
        shift_msa, scale_msa, gate_msa, shift_mlp, scale_mlp, gate_mlp = self.adaln_proj(t_emb)
        h1 = _mod_scale_shift_functional(rms_norm_pure(x, self.norm1.weight, 1e-5), shift_msa, scale_msa, mod_segments)
        x = _mod_gate_functional(x, gate_msa, self.attn(h1, rope_freqs), mod_segments)
        h2 = _mod_scale_shift_functional(rms_norm_pure(x, self.norm2.weight, 1e-5), shift_mlp, scale_mlp, mod_segments)
        return _mod_gate_functional(x, gate_mlp, self.mlp(h2), mod_segments)


class StandaloneFinalLayer(nn.Module):
    def __init__(self, hidden: int = 5376, t_dim: int = 8, video_dim: int = 96, audio_dim: int = 32):
        super().__init__()
        self.norm = nn.RMSNorm(hidden, eps=1e-5)
        self.adaln_proj = StandaloneAdalnProj(t_dim, hidden, 2, 1, apply_silu=False)
        self.video_out = nn.Linear(hidden, video_dim, bias=True)
        self.audio_out = nn.Linear(hidden, audio_dim, bias=True)

    def forward(self, x: torch.Tensor, t_emb: torch.Tensor, video_seg: tuple[int, int, Any]) -> torch.Tensor:
        shift, scale = self.adaln_proj(t_emb)
        a, b, row = video_seg
        xn = rms_norm_pure(x[a:b], self.norm.weight, 1e-5).float()
        mod = xn * (1.0 + scale[row].float()) + shift[row].float()
        return F.linear(mod, self.video_out.weight.float(), self.video_out.bias.float())


def _move_frozen_only(blk: nn.Module, target_dev: torch.device) -> None:
    """Move only frozen parameters/buffers of ``blk`` to ``target_dev``, leaving trainable LoRA sidecars on GPU."""
    for p in blk.parameters():
        if not p.requires_grad and p.device != target_dev:
            p.data = p.data.to(target_dev, non_blocking=True)
    for b in blk.buffers():
        if b.device != target_dev:
            b.data = b.data.to(target_dev, non_blocking=True)


class _StreamedCheckpointedBlockFn(torch.autograd.Function):
    """Exact activation-checkpointed + CPU-offloaded DiT block forward/backward for 24–40 GB GPUs (L4 / A100)."""

    @staticmethod
    def forward(  # type: ignore[override]
        ctx: Any,
        h: torch.Tensor,
        t_emb: torch.Tensor,
        rope_freqs: torch.Tensor,
        blk: nn.Module,
        mod_segments: list[tuple[int, int, Any]],
        *trainable_params: torch.Tensor,
    ) -> torch.Tensor:
        dev = h.device
        _move_frozen_only(blk, dev)
        with torch.no_grad():
            out = blk(h, t_emb, mod_segments, rope_freqs)
        _move_frozen_only(blk, torch.device("cpu"))
        ctx.save_for_backward(h.detach(), t_emb.detach(), rope_freqs.detach())
        ctx.blk = blk
        ctx.mod_segments = mod_segments
        ctx.num_trainable = len(trainable_params)
        return out

    @staticmethod
    def backward(ctx: Any, grad_out: torch.Tensor) -> tuple[Any, ...]:  # type: ignore[override]
        h, t_emb, rope_freqs = ctx.saved_tensors
        blk = ctx.blk
        dev = h.device
        _move_frozen_only(blk, dev)
        with torch.enable_grad():
            h_req = h.detach().requires_grad_(True)
            y = blk(h_req, t_emb, ctx.mod_segments, rope_freqs)
            trainable_ps = [p for p in blk.parameters() if p.requires_grad]
            grads = torch.autograd.grad(
                y,
                [h_req, *trainable_ps],
                grad_out,
                allow_unused=True,
            )
        _move_frozen_only(blk, torch.device("cpu"))
        return (grads[0], None, None, None, None, *grads[1:])


class StandaloneMiniMaxH3DiT(nn.Module):
    """Standalone 50-block ``MiniMaxH3Model`` supporting gradient-checkpointed Rank-4 Seam LoRA training."""

    def __init__(self, num_layers: int = 50, adaln_curve_grid: int = 1025, time_embed_dim: int = 8):
        super().__init__()
        self.hidden_size = 5376
        self.patch_size = (1, 2, 2)
        self.sigma_shift_video = 12.0
        self.sigma_shift_audio = 3.0

        self.video_patch_proj = nn.Linear(96, 5376, bias=True)
        self.audio_patch_proj = nn.Linear(32, 5376, bias=True)
        self.register_buffer("adaln_t_table", torch.empty(adaln_curve_grid, time_embed_dim, dtype=torch.float32))
        self.rope = nn.Module()
        self.rope.register_buffer("inv_freq", torch.empty(16, dtype=torch.float32))
        self.blocks = nn.ModuleList([StandaloneDiTBlock(t_dim=time_embed_dim) for _ in range(num_layers)])
        self.final_layer = StandaloneFinalLayer(t_dim=time_embed_dim)
        self.use_checkpointing = True
        self.grad_from_block = 20
        self.cpu_offload_before_block = 0
        self.compute_dtype: torch.dtype | None = None

    @classmethod
    def from_safetensors(
        cls,
        ckpt_path: str,
        device: torch.device | str = "cuda",
        *,
        grad_from_block: int = 20,
        compute_dtype: torch.dtype | None = None,
        cpu_offload_before_block: int | None = None,
        fp8_frozen_blocks: bool | None = None,
    ) -> "StandaloneMiniMaxH3DiT":
        dev = torch.device(device)
        cpu_prefix = max(0, min(50, int(cpu_offload_before_block))) if cpu_offload_before_block is not None else 0
        use_fp8_blocks = bool(fp8_frozen_blocks) if fp8_frozen_blocks is not None else False
        if (
            dev.type == "cuda"
            and torch.cuda.is_available()
            and (fp8_frozen_blocks is None or cpu_offload_before_block is None)
        ):
            vram_gb = torch.cuda.get_device_properties(dev).total_memory / 1e9
            if vram_gb < 60.0:
                # On <60 GB GPUs (A100-40GB, L4-24GB, T4-16GB), store frozen 2D DiT block matrices
                # in float8_e4m3fn (~0.41 GB/block vs 0.82 GB/block in BF16):
                #   - A100 (40GB): all 50 blocks stay on GPU (~20.3 GB VRAM, 0 CPU offload)
                #   - L4   (24GB): 34 blocks stay on GPU (~13.9 GB VRAM), 16 on CPU (~6.5 GB RAM)
                #   - T4   (16GB): 18 blocks stay on GPU (~7.4 GB VRAM), 32 on CPU (~13.0 GB RAM)
                if fp8_frozen_blocks is None:
                    use_fp8_blocks = True
                if cpu_offload_before_block is None:
                    per_block_gb = 0.42 if use_fp8_blocks else 0.82
                    headroom_gb = 7.8 if vram_gb < 20.0 else 9.5
                    gpu_blocks = max(4, min(50, int((vram_gb - headroom_gb) / per_block_gb)))
                    cpu_prefix = max(0, 50 - gpu_blocks)

        with safe_open(ckpt_path, framework="pt", device="cpu") as f:
            t_shape = f.get_slice("adaln_t_table").get_shape()
            # Initialize on meta device first so zero duplicate 40 GB CPU allocation occurs!
            with torch.device("meta"):
                model = cls(num_layers=50, adaln_curve_grid=int(t_shape[0]), time_embed_dim=int(t_shape[1]))
            model.grad_from_block = int(grad_from_block)
            model.cpu_offload_before_block = int(cpu_prefix)
            model.compute_dtype = compute_dtype

            sd: dict[str, torch.Tensor] = {}
            for k in f.keys():
                if k.startswith(("condition_proj.", "token_refiner.")):
                    continue
                target_dev = dev
                is_block_2d = False
                if k.startswith("blocks."):
                    b_idx = int(k.split(".")[1])
                    if cpu_prefix > 0 and b_idx < cpu_prefix:
                        target_dev = torch.device("cpu")
                    is_block_2d = not k.endswith((".bias", "norm1.weight", "norm2.weight", "q_norm.weight", "k_norm.weight"))
                t_cpu = f.get_tensor(k)
                if use_fp8_blocks and is_block_2d and t_cpu.ndim == 2 and "adaln_proj" not in k:
                    t_cpu = t_cpu.to(torch.float8_e4m3fn)
                sd[k] = t_cpu if target_dev.type == "cpu" else t_cpu.to(target_dev)
                del t_cpu

        missing, unexpected = model.load_state_dict(sd, strict=False, assign=True)
        del sd
        if missing or unexpected:
            raise RuntimeError(f"DiT load mismatch: missing={missing[:5]}, unexpected={unexpected[:5]}")
        model.requires_grad_(False)
        model.eval()
        return model

    def _time_embedding(self, unique_t: list[float], device: torch.device) -> torch.Tensor:
        t_vals = torch.tensor(unique_t, dtype=torch.float32, device=device)
        pos = t_vals.clamp(0.0, 1.0) * (self.adaln_t_table.shape[0] - 1)
        i0 = pos.floor().long().clamp(max=self.adaln_t_table.shape[0] - 2)
        return torch.lerp(self.adaln_t_table[i0], self.adaln_t_table[i0 + 1], (pos - i0).unsqueeze(1))

    def _rope_table(self, position_ids: torch.Tensor, device: torch.device, dtype: torch.dtype) -> torch.Tensor:
        pos = position_ids.to(dtype=torch.float32, device=device)
        per_axis = pos.unsqueeze(-1) * self.rope.inv_freq.view(1, 1, -1)
        t_f, h_f, w_f = per_axis.unbind(dim=1)
        ang = torch.cat((t_f, h_f, w_f), dim=-1)  # [S, 48]
        c, s = torch.cos(ang), torch.sin(ang)
        return torch.stack([c, -s, s, c], dim=-1).reshape(1, ang.shape[0], 1, ang.shape[-1], 2, 2).to(dtype)

    def forward_video_continuation(
        self,
        video_x: torch.Tensor,
        sigma_v: float,
        denoise_mask: torch.Tensor,
        *,
        audio_x: torch.Tensor | None = None,
        text_embed: torch.Tensor | None = None,
    ) -> torch.Tensor:
        """Run 50-block DiT velocity prediction on ``[1, 24, T, H, W]`` masked continuation latent."""
        dev = video_x.device
        if self.compute_dtype is None:
            if dev.type != "cuda" or not torch.cuda.is_available():
                self.compute_dtype = torch.float32
            elif torch.cuda.get_device_capability(dev)[0] >= 8:
                self.compute_dtype = torch.bfloat16
            else:
                # On pre-Ampere GPUs (e.g. Turing T4 SM 7.5), probe native FP16 Tensor Cores once;
                # fall back to BF16 automatically if deep DiT blocks exceed FP16 dynamic range.
                self.compute_dtype = torch.float16
                with torch.no_grad():
                    probe = self.forward_video_continuation(
                        video_x.detach(), sigma_v, denoise_mask.detach(), audio_x=audio_x, text_embed=text_embed
                    )
                if not bool(torch.isfinite(probe).all()):
                    print("  [DiT] Pre-Ampere FP16 probe overflowed; switching compute_dtype -> bfloat16", flush=True)
                    self.compute_dtype = torch.bfloat16
                else:
                    print("  [DiT] Pre-Ampere FP16 Tensor Core probe finite; using compute_dtype = float16", flush=True)
        compute_dtype = self.compute_dtype
        _, _, lat_t, lat_h, lat_w = video_x.shape
        frame_coords, w_grid = _frame_grid(lat_h, lat_w)
        frame_rows = int(frame_coords.shape[0])

        if text_embed is None:
            text_embed = torch.zeros((4, self.hidden_size), device=dev, dtype=compute_dtype)
        text_len = int(text_embed.shape[0])

        if audio_x is None:
            audio_t = max(4, round(lat_t * 5.0 / 3.0))
            audio_x = torch.zeros((1, 32, 2, audio_t), device=dev, dtype=torch.float32)
        else:
            audio_t = int(audio_x.shape[-1])

        # Build packed layout [text | audio | video]
        pos_text = torch.zeros((text_len, 3), dtype=torch.float64)
        pos_text[:, 0] = torch.arange(text_len, dtype=torch.float64)
        cursor = float(text_len)

        pos_audio = torch.zeros((audio_t * 2, 3), dtype=torch.float64)
        pos_audio[:, 0] = (cursor + torch.arange(audio_t, dtype=torch.float64)).repeat(2)
        pos_audio[:audio_t, 2] = float(w_grid[0])
        pos_audio[audio_t:, 2] = float(w_grid[-1])

        pos_video = torch.empty((lat_t, frame_rows, 3), dtype=torch.float64)
        pos_video[:, :, 0] = _video_t_grid(lat_t, cursor)[:, None]
        pos_video[:, :, 1:] = frame_coords[None]

        position_ids = torch.cat([pos_text, pos_audio, pos_video.reshape(-1, 3)], dim=0)
        rope_freqs = self._rope_table(position_ids, dev, compute_dtype)

        # Embed streams
        v_rows = patchify_video(video_x.float(), self.patch_size)
        v_emb = F.linear(v_rows, self.video_patch_proj.weight.float(), self.video_patch_proj.bias.float()).to(compute_dtype)
        a_rows = pack_audio(audio_x.float())
        a_emb = F.linear(a_rows, self.audio_patch_proj.weight.float(), self.audio_patch_proj.bias.float()).to(compute_dtype)
        h = torch.cat([text_embed.to(compute_dtype), a_emb, v_emb], dim=0)

        # Timestep & per-row mask modulation
        sv = max(1e-5, float(sigma_v))
        t_v = float(1.0 - sv)
        t_a = float(1.0 - _time_shift_sigma(sv, self.sigma_shift_video, self.sigma_shift_audio))
        t_pin_v = max(t_v, VISUAL_COND_TIMESTEP)

        m_rows = denoise_mask[0, 0].float().reshape(lat_t, lat_h // 2, 2, lat_w // 2, 2).amax(dim=(2, 4)).reshape(-1)
        video_rows_t = (1.0 - m_rows * sv).clamp(max=t_pin_v)

        unique_t = sorted({t_v, t_a} | set(video_rows_t.unique().tolist()))
        t_row = {tv: idx for idx, tv in enumerate(unique_t)}
        t_emb = self._time_embedding(unique_t, dev)

        levels = video_rows_t.unique()
        base = torch.tensor([t_row[float(v)] * 3 + 0 for v in levels.tolist()], dtype=torch.long, device=dev)
        vid_mod_rows = base[torch.searchsorted(levels, video_rows_t)]

        a0 = text_len
        v0 = text_len + audio_t * 2
        v1 = v0 + lat_t * frame_rows

        mod_segments: list[tuple[int, int, Any]] = [
            (0, a0, t_row[t_v] * 3 + 1),
            (a0, v0, t_row[t_a] * 3 + 2),
            (v0, v1, vid_mod_rows),
        ]
        video_final_seg = (v0, v1, vid_mod_rows // 3)

        offload_cut = int(getattr(self, "cpu_offload_before_block", 0))
        grad_cut = int(getattr(self, "grad_from_block", 0))
        for b_idx, blk in enumerate(self.blocks):
            need_grad_here = torch.is_grad_enabled() and b_idx >= grad_cut
            if b_idx < offload_cut:
                if not need_grad_here:
                    with torch.no_grad():
                        _move_frozen_only(blk, dev)
                        h = blk(h, t_emb, mod_segments, rope_freqs)
                        _move_frozen_only(blk, torch.device("cpu"))
                    if torch.is_grad_enabled() and (b_idx + 1 >= grad_cut or b_idx + 1 >= offload_cut):
                        h = h.detach().requires_grad_(True)
                else:
                    if not h.requires_grad:
                        h = h.detach().requires_grad_(True)
                    t_ps = [p for p in blk.parameters() if p.requires_grad]
                    h = _StreamedCheckpointedBlockFn.apply(h, t_emb, rope_freqs, blk, mod_segments, *t_ps)
            elif torch.is_grad_enabled() and b_idx < grad_cut:
                with torch.no_grad():
                    h = blk(h, t_emb, mod_segments, rope_freqs)
                if b_idx + 1 >= grad_cut:
                    h = h.detach().requires_grad_(True)
            elif self.use_checkpointing and torch.is_grad_enabled():
                if not h.requires_grad:
                    h = h.detach().requires_grad_(True)
                h = torch.utils.checkpoint.checkpoint(
                    blk, h, t_emb, mod_segments, rope_freqs, use_reentrant=False
                )
            else:
                h = blk(h, t_emb, mod_segments, rope_freqs)

        v_pred_rows = self.final_layer(h, t_emb, video_final_seg)
        v_pred = unpatchify_video(v_pred_rows, lat_t, lat_h // 2, lat_w // 2, c=24, patch_size=self.patch_size)
        return v_pred * denoise_mask.float()


def precision_to_torch_dtype(precision: str) -> torch.dtype:
    """Map a ``RuntimePlan.precision`` string to the corresponding PyTorch dtype."""
    return {"bf16": torch.bfloat16, "fp16": torch.float16, "fp32": torch.float32}[precision]


def load_dit_from_runtime_plan(
    ckpt_path: str | Path,
    plan: Any,
    *,
    grad_from_block: int = 20,
    use_checkpointing: bool | None = None,
) -> StandaloneMiniMaxH3DiT:
    """Load ``StandaloneMiniMaxH3DiT`` applying ``RuntimePlan`` precision, FP8 streaming, and CPU offload."""
    cpu_offload_before_block = max(0, 50 - int(plan.gpu_resident_suffix_blocks))
    dit = StandaloneMiniMaxH3DiT.from_safetensors(
        str(ckpt_path),
        device=torch.device(plan.device),
        grad_from_block=int(grad_from_block),
        compute_dtype=precision_to_torch_dtype(plan.precision),
        fp8_frozen_blocks=bool(plan.block_streaming),
        cpu_offload_before_block=cpu_offload_before_block,
    )
    dit.grad_from_block = int(grad_from_block)
    dit.use_checkpointing = (
        bool(plan.activation_checkpointing) if use_checkpointing is None else bool(use_checkpointing)
    )
    return dit
