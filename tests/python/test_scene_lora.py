"""CPU unit tests for Test-Time Low-Rank Scene Memory LoRA Bank (`H3C_SceneMemoryLoRA`)."""

from __future__ import annotations

import asyncio
import copy
import json
import os
import shutil
import tempfile
import unittest
from unittest import mock

import torch
import torch.nn as nn
import torch.nn.functional as F

from tests.continuity_support import enable_comfy_cpu

enable_comfy_cpu()
import comfy.latent_formats
import comfy.ldm.minimax.model as mm_model
import comfy.lora
import comfy.model_base
import comfy.model_patcher
import comfy.patcher_extension as pe

from h3_continuity import disk_cache, extension, nodes, scene_lora, store, timeline


class FrozenInt8Linear(nn.Module):
    """Simulated quantized INT8 linear projection whose `.weight` is non-floating `torch.int8`."""

    def __init__(self, in_features: int, out_features: int, *, seed: int = 0):
        super().__init__()
        self.in_features = int(in_features)
        self.out_features = int(out_features)
        gen = torch.Generator("cpu").manual_seed(seed)
        fp_w = torch.randn((out_features, in_features), generator=gen, dtype=torch.float32) * (1.0 / (in_features ** 0.5))
        scale = fp_w.abs().amax().clamp_min(1e-6) / 127.0
        q_w = torch.clamp(torch.round(fp_w / scale), -127, 127).to(torch.int8)
        self.register_buffer("weight", q_w)
        self.register_buffer("weight_scale", scale.to(torch.float32))

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        w = self.weight.to(dtype=torch.float32) * self.weight_scale
        return F.linear(x.float(), w).to(dtype=x.dtype)


class MockH3Attention(nn.Module):
    def __init__(self, hidden: int, *, quantized: bool = False, seed: int = 0):
        super().__init__()
        self.hidden = hidden
        if quantized:
            self.qkv_proj = FrozenInt8Linear(hidden, hidden * 3, seed=seed + 1)
            self.out_proj = FrozenInt8Linear(hidden, hidden, seed=seed + 2)
        else:
            gen = torch.Generator("cpu").manual_seed(seed)
            self.qkv_proj = nn.Linear(hidden, hidden * 3, bias=False)
            self.out_proj = nn.Linear(hidden, hidden, bias=False)
            with torch.no_grad():
                self.qkv_proj.weight.copy_(
                    torch.randn(self.qkv_proj.weight.shape, generator=gen) / (hidden ** 0.5)
                )
                self.out_proj.weight.copy_(
                    torch.randn(self.out_proj.weight.shape, generator=gen) / (hidden ** 0.5)
                )

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        q, k, v = self.qkv_proj(x).chunk(3, dim=-1)
        attn = F.scaled_dot_product_attention(q.unsqueeze(0), k.unsqueeze(0), v.unsqueeze(0)).squeeze(0)
        return self.out_proj(attn)


class MockH3MLP(nn.Module):
    def __init__(self, hidden: int, ffn: int, *, quantized: bool = False, seed: int = 0):
        super().__init__()
        if quantized:
            self.fc1 = FrozenInt8Linear(hidden, ffn, seed=seed + 3)
            self.fc2 = FrozenInt8Linear(ffn, hidden, seed=seed + 4)
        else:
            gen = torch.Generator("cpu").manual_seed(seed + 10)
            self.fc1 = nn.Linear(hidden, ffn, bias=False)
            self.fc2 = nn.Linear(ffn, hidden, bias=False)
            with torch.no_grad():
                self.fc1.weight.copy_(torch.randn(self.fc1.weight.shape, generator=gen) / (hidden ** 0.5))
                self.fc2.weight.copy_(torch.randn(self.fc2.weight.shape, generator=gen) / (ffn ** 0.5))

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        return self.fc2(F.silu(self.fc1(x)))


class MockH3Block(nn.Module):
    def __init__(self, hidden: int, ffn: int, *, quantized: bool = False, seed: int = 0):
        super().__init__()
        self.norm1 = nn.RMSNorm(hidden)
        self.norm2 = nn.RMSNorm(hidden)
        self.attn = MockH3Attention(hidden, quantized=quantized, seed=seed)
        self.mlp = MockH3MLP(hidden, ffn, quantized=quantized, seed=seed)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        x = x + 0.25 * self.attn(self.norm1(x))
        x = x + 0.25 * self.mlp(self.norm2(x))
        return x


class MockMiniMaxH3DiT(nn.Module):
    """Lightweight 50-block MiniMax H3 DiT mock supporting `WrappersMP.DIFFUSION_MODEL` and AV stream packing."""

    def __init__(self, hidden_size: int = 32, num_layers: int = 50, *, quantized: bool = False, seed: int = 7):
        super().__init__()
        torch.manual_seed(seed)
        self.dtype = torch.float32
        self.hidden_size = hidden_size
        self.latents_dim = 24
        self.audio_latents_dim = 32
        self.patch_size = (1, 2, 2)
        patch_dim = self.latents_dim * 4
        self.video_patch_proj = nn.Linear(patch_dim + 1, hidden_size)
        self.blocks = nn.ModuleList(
            [MockH3Block(hidden_size, hidden_size * 2, quantized=quantized, seed=seed + i * 13) for i in range(num_layers)]
        )
        self.video_out = nn.Linear(hidden_size, patch_dim)

    def forward(self, x, timestep, context=None, transformer_options=None, **kwargs):
        topts = transformer_options if transformer_options is not None else {}
        wrappers = pe.get_all_wrappers(pe.WrappersMP.DIFFUSION_MODEL, topts)
        return pe.WrapperExecutor.new_class_executor(self._forward, self, wrappers).execute(
            x, timestep, context=context, transformer_options=topts, **kwargs
        )

    def _forward(self, x, timestep, context=None, transformer_options=None, **kwargs):
        is_av = isinstance(x, (list, tuple))
        video_x = x[0] if is_av else x
        audio_x = x[1] if is_av else None
        b, c, t, h, w = video_x.shape
        rows = mm_model.patchify_video(video_x.float(), self.patch_size)
        sigma_col = (timestep.flatten()[0].float() / 1000.0).expand(rows.shape[0], 1)
        tok = self.video_patch_proj(torch.cat([rows, sigma_col], dim=-1))
        if context is not None and context.numel() > 0:
            ctx_tok = context[0].float()
            if ctx_tok.shape[-1] == self.hidden_size:
                tok = torch.cat([ctx_tok, tok], dim=0)
                ctx_len = ctx_tok.shape[0]
            else:
                ctx_len = 0
        else:
            ctx_len = 0
        for blk in self.blocks:
            tok = blk(tok)
        vid_tok = tok[ctx_len:]
        v_rows = self.video_out(vid_tok)
        v_pred = mm_model.unpatchify_video(v_rows, t, h // 2, w // 2, c, self.patch_size).to(video_x.dtype)
        if is_av:
            a_pred = torch.zeros_like(audio_x)
            return [v_pred, a_pred]
        return v_pred


def make_mock_patcher(*, num_layers: int = 50, quantized: bool = False, seed: int = 7):
    import types
    core = comfy.model_base.MiniMaxH3.__new__(comfy.model_base.MiniMaxH3)
    nn.Module.__init__(core)
    core.model_config = types.SimpleNamespace(unet_config={})
    core.diffusion_model = MockMiniMaxH3DiT(hidden_size=32, num_layers=num_layers, quantized=quantized, seed=seed)
    core.latent_format = comfy.latent_formats.MiniMaxH3Video()
    core.latent_shapes = None
    return comfy.model_patcher.ModelPatcher(core, torch.device("cpu"), torch.device("cpu"))


def evaluate_patcher_video(patcher, video_xt: torch.Tensor, sigma: float = 0.5) -> torch.Tensor:
    """Evaluate `patcher` using its isolated `model_options` (`transformer_options` + `model_function_wrapper`)."""
    dm = patcher.model.diffusion_model
    topts = copy.copy(patcher.model_options.get("transformer_options") or {})
    wrapper = patcher.model_options.get("model_function_wrapper")
    audio_xt = torch.zeros((1, 32, 2, 8), dtype=video_xt.dtype, device=video_xt.device)
    ctx_dim = int(getattr(dm, "text_dim", 0) or dm.hidden_size)
    ctx = torch.zeros((1, 1, ctx_dim), dtype=video_xt.dtype, device=video_xt.device)
    ts = torch.tensor([sigma * 1000.0], dtype=torch.float32, device=video_xt.device)
    pdd_steps = int(getattr(getattr(dm, "final_layer", None), "pdd_steps", 1) or 1)
    if pdd_steps > 1 and "sample_sigmas" not in topts:
        topts["sample_sigmas"] = torch.linspace(1.0, 0.0, pdd_steps + 1, dtype=torch.float32, device=video_xt.device)

    def _raw_apply(inp, t_val, **c_kw):
        return dm(inp, t_val, context=c_kw.get("c_crossattn"), transformer_options=c_kw.get("transformer_options"))[0]

    if wrapper is not None:
        return wrapper(_raw_apply, {"input": [video_xt, audio_xt], "timestep": ts, "c": {"c_crossattn": ctx, "transformer_options": topts}})
    return _raw_apply([video_xt, audio_xt], ts, c_crossattn=ctx, transformer_options=topts)


def write_saved_segment(
    folder: str,
    *,
    index: int,
    box_id: str,
    video: torch.Tensor,
    frames: int = 22,
    context_frames: int = 0,
    seed: int = 101,
) -> dict:
    """Persist a native H3 segment `.safetensors` and register it in `manifest.json`."""
    os.makedirs(folder, exist_ok=True)
    manifest = store.load_manifest(folder)
    stem = store.stem(index)
    audio = torch.zeros((1, 32, 2, 37), dtype=torch.float32)
    entry = {
        "index": index,
        "stem": stem,
        "frames": frames,
        "context_frames": context_frames,
        "carried_audio": False,
        "latent_width": int(video.shape[4] * 16),
        "latent_height": int(video.shape[3] * 16),
        "video": None,
        "audio_sample_rate": None,
        "description": f"clip {box_id}",
        "created": f"2026-12-25T12:00:{index:02d}",
        "timeline": {"box": box_id, "seed": seed},
    }
    store.save_segment(folder, entry, video, audio, None)
    manifest["segments"] = [e for e in manifest["segments"] if e.get("index") != index]
    manifest["segments"].append(entry)
    manifest["segments"].sort(key=lambda e: e["index"])
    store.write_manifest(folder, manifest)
    return entry


class SceneMemoryLoRATests(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp(prefix="h3c-scene-lora-")
        with scene_lora._MEM_CACHE_LOCK:
            scene_lora._MEM_CACHE.clear()

    def tearDown(self):
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def test_node_registered_in_extension_with_valid_schema(self):
        node_list = asyncio.run(extension.H3ContinuityExtension().get_node_list())
        self.assertIn(scene_lora.H3C_SceneMemoryLoRA, node_list)
        schema = scene_lora.H3C_SceneMemoryLoRA.define_schema()
        self.assertEqual(schema.node_id, "H3C_SceneMemoryLoRA")
        self.assertEqual(schema.category, "H3 Continuity")
        input_names = [inp.id for inp in schema.inputs]
        for expected in ("model", "segment", "enabled", "strength", "rank", "steps", "lr", "blocks", "targets", "spatial_crop", "lora_path"):
            self.assertIn(expected, input_names)

    def test_online_flow_matching_loss_strictly_decreases_while_base_weights_stay_bit_identical(self):
        for quantized in (False, True):
            with self.subTest(quantized=quantized):
                patcher = make_mock_patcher(num_layers=50, quantized=quantized, seed=19)
                dm = patcher.model.diffusion_model
                # Mix requires_grad flags prior to adaptation to prove exact restoration
                if not quantized:
                    dm.blocks[0].attn.qkv_proj.weight.requires_grad_(True)
                    dm.blocks[25].attn.qkv_proj.weight.requires_grad_(False)
                orig_flags = {name: p.requires_grad for name, p in dm.named_parameters()}
                orig_state = {k: v.detach().clone() for k, v in dm.state_dict().items()}

                gen = torch.Generator("cpu").manual_seed(123)
                x_root = torch.randn((1, 24, 7, 8, 8), generator=gen, dtype=torch.float32) * 0.8 + 0.35

                adapter = scene_lora.adapt_scene_lora(
                    dm,
                    x_root,
                    rank=4,
                    steps=6,
                    lr=8e-3,
                    weight_decay=1e-4,
                    blocks="24-44",
                    targets="attn",
                    spatial_crop=6,
                    max_tokens=5,
                    seed=77,
                )

                self.assertEqual(adapter.rank, 4)
                # 21 blocks (24..44 inclusive) * 2 linear targets (qkv_proj, out_proj) = 42 LoRA pairs
                self.assertEqual(len(adapter.layers), 42)
                step_losses = adapter.metadata["step_losses"]
                initial_loss = adapter.metadata["initial_loss"]
                final_loss = adapter.metadata["final_loss"]
                self.assertEqual(len(step_losses), 6)
                trajectory = [initial_loss, *step_losses]
                for earlier, later in zip(trajectory, trajectory[1:]):
                    self.assertLess(later, earlier, f"Expected strictly decreasing loss trajectory, got {trajectory}")
                self.assertLess(final_loss, initial_loss)

                # Every single base weight & buffer must remain bit-identical!
                after_state = dm.state_dict()
                for key, orig_tensor in orig_state.items():
                    self.assertTrue(torch.equal(orig_tensor, after_state[key]), f"Base tensor {key} was mutated!")
                for name, p in dm.named_parameters():
                    self.assertEqual(p.requires_grad, orig_flags[name], f"requires_grad flag changed on {name}")

    def test_real_comfy_minimax_h3_model_and_pdd_heads_online_adaptation(self):
        """Verify end-to-end autograd & loss decrease on ComfyUI's actual `MiniMaxH3Model` (including PDD heads)."""
        for pdd_steps in (1, 4):
            with self.subTest(pdd_steps=pdd_steps):
                import comfy.ops
                torch.manual_seed(33)
                real_dm = mm_model.MiniMaxH3Model(
                    hidden_size=48,
                    num_layers=6,
                    token_refiner_num_layers=1,
                    num_attention_heads=3,
                    attention_head_dim=16,
                    ffn_hidden_size=96,
                    latents_dim=24,
                    audio_latents_dim=32,
                    patch_size=(1, 2, 2),
                    text_dim=32,
                    timestep_input_dim=32,
                    time_embed_hidden_size=48,
                    time_embed_dim=24,
                    rope_inv_freq_len=2,
                    pdd_steps=pdd_steps,
                    dtype=torch.float32,
                    device="cpu",
                    operations=comfy.ops.manual_cast,
                )
                with torch.no_grad():
                    gen_init = torch.Generator("cpu").manual_seed(33 + pdd_steps)
                    for name, p in real_dm.named_parameters():
                        if "norm" in name:
                            p.fill_(1.0)
                        elif p.ndim >= 2:
                            p.copy_(torch.randn(p.shape, generator=gen_init) * (1.0 / (p.shape[-1] ** 0.5)))
                        else:
                            p.zero_()
                real_dm.rope.inv_freq.copy_(torch.linspace(0.01, 1.0, 2))
                snap = {k: v.detach().clone() for k, v in real_dm.state_dict().items()}

                x_root = torch.randn((1, 24, 2, 4, 4), dtype=torch.float32) * 0.7 - 0.2
                adapter = scene_lora.adapt_scene_lora(
                    real_dm,
                    x_root,
                    rank=4,
                    steps=5,
                    lr=1e-2,
                    blocks="2-4",
                    targets="attn_mlp",
                    spatial_crop=4,
                    seed=11,
                )
                traj = [adapter.metadata["initial_loss"], *adapter.metadata["step_losses"]]
                for a_val, b_val in zip(traj, traj[1:]):
                    self.assertLess(b_val, a_val, f"Real MiniMaxH3Model (pdd={pdd_steps}) loss did not strictly decrease: {traj}")
                for k, v in snap.items():
                    self.assertTrue(torch.equal(v, real_dm.state_dict()[k]), f"Real MiniMaxH3Model weight {k} mutated!")

    def test_comfyui_safetensors_persistence_export_and_stamp_invalidation(self):
        patcher = make_mock_patcher(num_layers=50, seed=5)
        seq_dir = os.path.join(self.tmpdir, "seq_cache")
        gen = torch.Generator("cpu").manual_seed(500)
        x_root_v1 = torch.randn((1, 24, 5, 4, 4), generator=gen)
        entry_1 = write_saved_segment(seq_dir, index=1, box_id="b1", video=x_root_v1)

        tl = timeline.parse(
            json.dumps(
                {
                    "version": 1,
                    "boxes": [
                        {"id": "b1", "frames": 22, "prompt": "Scene A opening", "seed": 1, "cut": True, "new_scene": True, "first": "", "last": ""},
                        {"id": "b2", "frames": 22, "prompt": "Scene A shot 2", "seed": 2, "cut": False, "new_scene": False, "first": "", "last": ""},
                    ],
                }
            )
        )
        by_index = {1: entry_1}
        src_info = scene_lora.source_info(tl, 1, by_index, is_done=lambda i, e: True, folder=seq_dir)
        self.assertEqual(src_info["status"], "ready")
        seg_2 = nodes.SegmentPlan(
            sequence=nodes.SequenceRef("seq_cache", seq_dir, 2, entry_1, None, None),
            context_frames=5,
            carried_ticks=0,
            frames=22,
            latent_size=(4, 4),
            carried_video=x_root_v1[:, :, :2],
            carried_audio=None,
            scene_lora_source=src_info,
        )

        # First call: cache miss -> runs online TTT and writes `.safetensors`
        out1 = scene_lora.H3C_SceneMemoryLoRA.execute(
            patcher, seg_2, enabled=True, strength=0.85, rank=4, steps=4, lr=8e-3, blocks="24-28"
        )
        patched_m1, lora_path_1, info_1 = out1.args
        self.assertTrue(os.path.isfile(lora_path_1))
        self.assertIn(os.path.join("scene_anchors", "scene_b1_"), lora_path_1)
        self.assertTrue(lora_path_1.endswith("_r4.safetensors"))
        self.assertIn("adapted scene_b1", info_1)

        # Verify exported `.safetensors` loads cleanly via ComfyUI's native `comfy.lora.load_lora`!
        loaded_adapter = scene_lora.load_scene_lora(lora_path_1)
        comfy_sd = loaded_adapter.to_comfy_state_dict()
        key_map = comfy.lora.model_lora_keys_unet(patcher.model, {})
        comfy_patches = comfy.lora.load_lora(comfy_sd, key_map, log_missing=True)
        # 5 blocks (24..28) * 2 targets = 10 target weights loaded natively by ComfyUI
        self.assertEqual(len(comfy_patches), 10)

        # Second call on unchanged root: instant cache hit (0 adaptation calls)!
        with mock.patch.object(scene_lora, "adapt_scene_lora", side_effect=AssertionError("Should have hit disk cache!")):
            out2 = scene_lora.H3C_SceneMemoryLoRA.execute(
                patcher, seg_2, enabled=True, strength=0.85, rank=4, steps=4, lr=8e-3, blocks="24-28"
            )
        _, lora_path_2, info_2 = out2.args
        self.assertEqual(lora_path_1, lora_path_2)
        self.assertIn("loaded cached scene_b1", info_2)

        # Standalone reuse across projects via `lora_path` without a Timeline segment:
        with mock.patch.object(nodes, "sequences_root", return_value=self.tmpdir):
            out_ext = scene_lora.H3C_SceneMemoryLoRA.execute(
                patcher, None, enabled=True, strength=0.85, lora_path=lora_path_1
            )
        m_ext, ext_file, ext_info = out_ext.args
        self.assertEqual(ext_file, os.path.realpath(lora_path_1))
        self.assertIn("loaded external LoRA", ext_info)
        probe_x = torch.randn((1, 24, 2, 4, 4))
        self.assertTrue(torch.allclose(evaluate_patcher_video(patched_m1, probe_x), evaluate_patcher_video(m_ext, probe_x), atol=1e-6))

        # Modify root latent on disk (changing size/mtime -> `latent_stamp` invalidation!)
        x_root_v2 = torch.randn((1, 24, 7, 4, 4), generator=gen) * 1.3 - 0.6
        entry_1_new = write_saved_segment(seq_dir, index=1, box_id="b1", video=x_root_v2, frames=29)
        seg_2.scene_lora_source = scene_lora.source_info(tl, 1, {1: entry_1_new}, is_done=lambda i, e: True, folder=seq_dir)
        out3 = scene_lora.H3C_SceneMemoryLoRA.execute(
            patcher, seg_2, enabled=True, strength=0.85, rank=4, steps=4, lr=8e-3, blocks="24-28"
        )
        _, lora_path_3, info_3 = out3.args
        self.assertNotEqual(lora_path_3, lora_path_1, "Updated root latent_stamp must invalidate cached LoRA filename!")
        self.assertIn("adapted scene_b1", info_3)

    def test_multi_scene_bank_switching_scene_a_to_scene_b_to_scene_a_without_bleed(self):
        patcher = make_mock_patcher(num_layers=50, seed=29)
        seq_dir = os.path.join(self.tmpdir, "multi_scene")

        tl_doc = {
            "version": 1,
            "bible": {
                "next": 3,
                "entities": [
                    {"id": "e1", "kind": "place", "name": "Kitchen", "description": "Warm sunlit kitchen", "pictures": [], "looks": []},
                    {"id": "e2", "kind": "place", "name": "Neon Alley", "description": "Blue rain alley", "pictures": [], "looks": []},
                ],
            },
            "boxes": [
                # Scene A (Clips 1, 2, 3)
                {"id": "b1", "frames": 22, "prompt": "Kitchen establishing", "seed": 1, "cut": True, "new_scene": True, "first": "", "last": "", "schedule": {"entities": [], "place": "e1"}},
                {"id": "b2", "frames": 22, "prompt": "Kitchen continuation", "seed": 2, "cut": False, "new_scene": False, "first": "", "last": "", "schedule": {"entities": [], "place": "e1"}},
                {"id": "b3", "frames": 22, "prompt": "Kitchen reverse cut", "seed": 3, "cut": True, "new_scene": False, "memory": "off", "first": "", "last": ""},
                # Scene B (Clips 4, 5)
                {"id": "b4", "frames": 22, "prompt": "Alley flashback root", "seed": 4, "cut": True, "new_scene": True, "first": "", "last": "", "schedule": {"entities": [], "place": "e2"}},
                {"id": "b5", "frames": 22, "prompt": "Alley shot 2", "seed": 5, "cut": False, "new_scene": False, "first": "", "last": "", "schedule": {"entities": [], "place": "e2"}},
                # Return to Scene A across new_scene=True cut! (Clip 6)
                {"id": "b6", "frames": 22, "prompt": "Return to Kitchen", "seed": 6, "cut": True, "new_scene": True, "first": "", "last": "", "schedule": {"entities": [], "place": "e1"}},
            ],
        }
        parsed = timeline.parse(json.dumps(tl_doc))

        # Verify pure root resolution across all 6 boxes:
        self.assertIsNone(scene_lora.resolve_scene_root(parsed, 0))  # Clip 1: establishes Scene A
        self.assertEqual(scene_lora.resolve_scene_root(parsed, 1), 0)  # Clip 2 -> Scene A (box 0)
        self.assertEqual(scene_lora.resolve_scene_root(parsed, 2), 0)  # Clip 3 (same-scene cut, memory='off') -> Scene A (box 0)
        self.assertIsNone(scene_lora.resolve_scene_root(parsed, 3))  # Clip 4: establishes Scene B (zero Scene A bleed!)
        self.assertEqual(scene_lora.resolve_scene_root(parsed, 4), 3)  # Clip 5 -> Scene B (box 3)
        self.assertEqual(scene_lora.resolve_scene_root(parsed, 5), 0)  # Clip 6 (new_scene=True return) -> Scene A (box 0)!

        # Distinct clean scene root latents for Scene A (warm positive bias) vs Scene B (cool negative pattern)
        gen_a = torch.Generator("cpu").manual_seed(111)
        gen_b = torch.Generator("cpu").manual_seed(222)
        x_root_a = torch.randn((1, 24, 5, 4, 4), generator=gen_a) * 0.5 + 1.25
        x_root_b = torch.randn((1, 24, 5, 4, 4), generator=gen_b) * 0.5 - 1.25

        probe = torch.zeros((1, 24, 2, 4, 4), dtype=torch.float32)
        base_pred = evaluate_patcher_video(patcher, probe, sigma=0.5)

        def make_seg(idx: int, by_idx: dict[int, dict]):
            info = scene_lora.source_info(parsed, idx, by_idx, is_done=lambda i, e: True, folder=seq_dir)
            return nodes.SegmentPlan(
                sequence=nodes.SequenceRef("multi_scene", seq_dir, idx + 1, None, None, None),
                context_frames=0 if parsed.boxes[idx].cut else 5,
                carried_ticks=0,
                frames=22,
                latent_size=(4, 4),
                carried_video=None if parsed.boxes[idx].cut else x_root_a[:, :, :2],
                carried_audio=None,
                timeline={"box": parsed.boxes[idx].id},
                scene_lora_source=info,
            )

        by_index: dict[int, dict] = {}

        # Clip 1 (Scene A root, unrendered): clean passthrough!
        m1, file1, info1 = scene_lora.H3C_SceneMemoryLoRA.execute(
            patcher, make_seg(0, by_index), strength=1.0, rank=4, steps=5, lr=1e-2, blocks="24-30"
        ).args
        self.assertEqual(file1, "")
        self.assertIn("passed through", info1)
        self.assertTrue(torch.equal(evaluate_patcher_video(m1, probe), base_pred))

        # Render Clip 1 (Scene A root)
        by_index[1] = write_saved_segment(seq_dir, index=1, box_id="b1", video=x_root_a)

        # Clip 2 (Scene A continuation): adapts & caches Scene A LoRA
        m2, file2, info2 = scene_lora.H3C_SceneMemoryLoRA.execute(
            patcher, make_seg(1, by_index), strength=1.0, rank=4, steps=5, lr=1e-2, blocks="24-30"
        ).args
        self.assertIn("scene_b1_", file2)
        self.assertIn("adapted scene_b1", info2)
        pred_scene_a = evaluate_patcher_video(m2, probe)
        self.assertFalse(torch.equal(pred_scene_a, base_pred))

        # Clip 3 (Scene A cut with memory='off'): loads cached Scene A LoRA
        m3, file3, info3 = scene_lora.H3C_SceneMemoryLoRA.execute(
            patcher, make_seg(2, by_index), strength=1.0, rank=4, steps=5, lr=1e-2, blocks="24-30"
        ).args
        self.assertEqual(file3, file2)
        self.assertIn("loaded cached scene_b1", info3)
        self.assertTrue(torch.equal(evaluate_patcher_video(m3, probe), pred_scene_a))

        # Clip 4 (Scene B root, new_scene=True, unrendered): MUST pass through cleanly with ZERO Scene A bleed!
        m4, file4, info4 = scene_lora.H3C_SceneMemoryLoRA.execute(
            patcher, make_seg(3, by_index), strength=1.0, rank=4, steps=5, lr=1e-2, blocks="24-30"
        ).args
        self.assertEqual(file4, "")
        self.assertIn("passed through", info4)
        self.assertTrue(torch.equal(evaluate_patcher_video(m4, probe), base_pred))

        # Render Clip 4 (Scene B root)
        by_index[4] = write_saved_segment(seq_dir, index=4, box_id="b4", video=x_root_b)

        # Clip 5 (Scene B continuation): adapts & caches Scene B LoRA (distinct from Scene A!)
        m5, file5, info5 = scene_lora.H3C_SceneMemoryLoRA.execute(
            patcher, make_seg(4, by_index), strength=1.0, rank=4, steps=5, lr=1e-2, blocks="24-30"
        ).args
        self.assertIn("scene_b4_", file5)
        self.assertNotEqual(file5, file2)
        pred_scene_b = evaluate_patcher_video(m5, probe)
        self.assertFalse(torch.equal(pred_scene_b, base_pred))
        self.assertFalse(torch.allclose(pred_scene_b, pred_scene_a, atol=1e-4))

        # Clip 6 (Return to Scene A across new_scene=True cut!): reloads cached Scene A LoRA with 0 TTT steps & 0 Scene B bleed!
        with mock.patch.object(scene_lora, "adapt_scene_lora", side_effect=AssertionError("Return to Scene A must reload cache!")):
            m6, file6, info6 = scene_lora.H3C_SceneMemoryLoRA.execute(
                patcher, make_seg(5, by_index), strength=1.0, rank=4, steps=5, lr=1e-2, blocks="24-30"
            ).args
        self.assertEqual(file6, file2)
        self.assertIn("loaded cached scene_b1", info6)
        pred_return_a = evaluate_patcher_video(m6, probe)
        self.assertTrue(torch.equal(pred_return_a, pred_scene_a))

    def test_selected_memory_callback_and_place_look_transition_root_resolution(self):
        # 1. Explicit `memory='selected'` callback across `new_scene=True` without Story Bible
        tl_sel = timeline.parse(
            json.dumps(
                {
                    "version": 1,
                    "boxes": [
                        {"id": "a1", "frames": 22, "prompt": "Scene A", "seed": 1, "cut": True, "new_scene": True, "first": "", "last": ""},
                        {"id": "b1", "frames": 22, "prompt": "Scene B", "seed": 2, "cut": True, "new_scene": True, "first": "", "last": ""},
                        {
                            "id": "a2",
                            "frames": 22,
                            "prompt": "Return to Scene A via selected memory",
                            "seed": 3,
                            "cut": True,
                            "new_scene": True,
                            "memory": "selected",
                            "memories": [{"box": "a1", "frame": 0, "label": "Scene A room"}],
                            "first": "",
                            "last": "",
                        },
                    ],
                }
            )
        )
        self.assertEqual(scene_lora.resolve_scene_root(tl_sel, 2), 0)

        # 2. Story Bible place look change resets root at the new look's starting box
        tl_looks = timeline.parse(
            json.dumps(
                {
                    "version": 1,
                    "bible": {
                        "next": 2,
                        "entities": [
                            {
                                "id": "e1",
                                "kind": "place",
                                "name": "Lab",
                                "description": "Clean lab",
                                "pictures": [],
                                "looks": [{"from": "b3", "description": "Ruined dark lab", "pictures": []}],
                            }
                        ],
                    },
                    "boxes": [
                        {"id": "b1", "frames": 22, "prompt": "Clean lab 1", "seed": 1, "cut": True, "new_scene": True, "first": "", "last": "", "schedule": {"entities": [], "place": "e1"}},
                        {"id": "b2", "frames": 22, "prompt": "Clean lab 2", "seed": 2, "cut": False, "new_scene": False, "first": "", "last": "", "schedule": {"entities": [], "place": "e1"}},
                        {"id": "b3", "frames": 22, "prompt": "Ruined lab root", "seed": 3, "cut": True, "new_scene": True, "first": "", "last": "", "schedule": {"entities": [], "place": "e1"}},
                        {"id": "b4", "frames": 22, "prompt": "Ruined lab 2", "seed": 4, "cut": True, "new_scene": True, "first": "", "last": "", "schedule": {"entities": [], "place": "e1"}},
                    ],
                }
            )
        )
        self.assertEqual(scene_lora.resolve_scene_root(tl_looks, 1), 0)
        self.assertIsNone(scene_lora.resolve_scene_root(tl_looks, 2))  # b3 starts the new look -> establishes fresh root!
        self.assertEqual(scene_lora.resolve_scene_root(tl_looks, 3), 2)  # b4 anchors to b3, NOT b1!

    def test_model_patcher_clone_isolation_and_strength_zero_exact_identity(self):
        base_patcher = make_mock_patcher(num_layers=50, seed=41)
        dm = base_patcher.model.diffusion_model

        x_a = torch.ones((1, 24, 3, 4, 4)) * 0.9
        x_b = torch.ones((1, 24, 3, 4, 4)) * -0.9
        adapter_a = scene_lora.adapt_scene_lora(dm, x_a, rank=4, steps=4, lr=1e-2, blocks="24-27", seed=1)
        adapter_b = scene_lora.adapt_scene_lora(dm, x_b, rank=4, steps=4, lr=1e-2, blocks="24-27", seed=2)

        probe = torch.randn((1, 24, 2, 4, 4), generator=torch.Generator("cpu").manual_seed(99))
        expected_base = evaluate_patcher_video(base_patcher, probe)

        clone_a = scene_lora.patch_model_with_scene_lora(base_patcher, adapter_a, strength=1.0)
        clone_b = scene_lora.patch_model_with_scene_lora(base_patcher, adapter_b, strength=1.0)
        clone_zero = scene_lora.patch_model_with_scene_lora(base_patcher, adapter_a, strength=0.0)

        # Node execute with strength=0 and enabled=False must skip adaptation and match base_patcher bit-for-bit!
        with mock.patch.object(scene_lora, "get_or_adapt_scene_lora", side_effect=AssertionError("Must not run when strength=0")):
            node_zero = scene_lora.H3C_SceneMemoryLoRA.execute(base_patcher, None, enabled=True, strength=0.0).args[0]
            node_off = scene_lora.H3C_SceneMemoryLoRA.execute(base_patcher, None, enabled=False, strength=1.0).args[0]

        # Interleaved evaluation proves zero leakage across shared `diffusion_model`!
        out_a_1 = evaluate_patcher_video(clone_a, probe)
        out_base_mid = evaluate_patcher_video(base_patcher, probe)
        out_b_1 = evaluate_patcher_video(clone_b, probe)
        out_zero = evaluate_patcher_video(clone_zero, probe)
        out_node_zero = evaluate_patcher_video(node_zero, probe)
        out_node_off = evaluate_patcher_video(node_off, probe)
        out_a_2 = evaluate_patcher_video(clone_a, probe)
        out_base_after = evaluate_patcher_video(base_patcher, probe)

        self.assertTrue(torch.equal(out_base_mid, expected_base))
        self.assertTrue(torch.equal(out_base_after, expected_base))
        self.assertTrue(torch.equal(out_zero, expected_base))
        self.assertTrue(torch.equal(out_node_zero, expected_base))
        self.assertTrue(torch.equal(out_node_off, expected_base))
        self.assertTrue(torch.equal(out_a_1, out_a_2))
        self.assertFalse(torch.equal(out_a_1, expected_base))
        self.assertFalse(torch.equal(out_b_1, expected_base))
        self.assertFalse(torch.allclose(out_a_1, out_b_1, atol=1e-4))
        self.assertNotIn("h3c_scene_lora", base_patcher.model_options)

    def test_disk_cache_graph_hasher_handles_passthrough_and_active_scene_lora(self):
        seq_dir = os.path.join(self.tmpdir, "dc_seq")
        e1 = write_saved_segment(seq_dir, index=1, box_id="b1", video=torch.ones((1, 24, 2, 4, 4)))
        seg_fresh = nodes.SegmentPlan(
            sequence=nodes.SequenceRef("dc_seq", seq_dir, 1, None, None, None),
            context_frames=0,
            carried_ticks=0,
            frames=22,
            latent_size=(4, 4),
            carried_video=None,
            carried_audio=None,
            scene_lora_source={"status": "skip", "reason": "Establishing new scene root."},
        )
        seg_active = nodes.SegmentPlan(
            sequence=nodes.SequenceRef("dc_seq", seq_dir, 2, e1, None, None),
            context_frames=0,
            carried_ticks=0,
            frames=22,
            latent_size=(4, 4),
            carried_video=None,
            carried_audio=None,
            scene_lora_source={"status": "ready", "root_index": 0, "root_box": "b1", "source": e1},
        )

        class _FakeDynPrompt:
            def __init__(self, graph_dict):
                self._g = graph_dict

            def has_node(self, nid):
                return nid in self._g

            def get_node(self, nid):
                return self._g[nid]

        def hash_with_segment(seg_obj, strength=0.85, enabled=True):
            dp = _FakeDynPrompt(
                {
                    "1": {"class_type": "H3C_Timeline", "inputs": {}},
                    "2": {"class_type": "UNETLoader", "inputs": {"unet_name": "h3.safetensors"}},
                    "3": {
                        "class_type": "H3C_SceneMemoryLoRA",
                        "inputs": {"model": ["2", 0], "segment": ["1", 3], "enabled": enabled, "strength": strength},
                    },
                    "4": {"class_type": "Sampler", "inputs": {"model": ["3", 0], "positive": ["1", 0], "latent": ["1", 2]}},
                    "5": {"class_type": "H3C_DiskCache", "inputs": {"result": ["4", 0], "keys.key0": ["1", 0], "keys.key1": ["1", 2]}},
                }
            )
            fake_exec = mock.MagicMock()
            fake_exec.output_cache.get_local.side_effect = lambda nid: (
                mock.MagicMock(outputs=["pos", "neg", "lat", seg_obj]) if nid == "1" else None
            )
            with mock.patch.object(disk_cache, "node_class", return_value=None):
                return disk_cache.describe_key(dp, "5", "first_pass", {"key0": "pos", "key1": "lat"}, fake_exec)[0]

        k_fresh = hash_with_segment(seg_fresh, strength=0.85, enabled=True)
        k_disabled = hash_with_segment(seg_active, strength=0.85, enabled=False)
        k_zero = hash_with_segment(seg_active, strength=0.0, enabled=True)
        k_active_85 = hash_with_segment(seg_active, strength=0.85, enabled=True)
        k_active_50 = hash_with_segment(seg_active, strength=0.50, enabled=True)

        self.assertEqual(k_fresh, k_disabled)
        self.assertEqual(k_fresh, k_zero)
        self.assertNotEqual(k_active_85, k_fresh)
        self.assertNotEqual(k_active_85, k_active_50)

    def test_phase0_probe_alignment_on_5k_plus_2_roots_and_in_chain_context_resets(self):
        """Verify every probe starts strictly on H3 Phase 0 (`t0 % 5 == 0`) on 7-token/12-token roots and `src_ctx=39` resets."""
        # Label each temporal token `t` with value `float(t)` so we can recover exact sliced token offsets!
        for t_total in (7, 12, 17):
            x_labeled = torch.arange(t_total, dtype=torch.float32).view(1, 1, t_total, 1, 1).expand(1, 24, t_total, 4, 4).clone()
            probes = scene_lora._build_stratified_probes(
                x_labeled,
                patch_size=(1, 2, 2),
                sigma_range=(0.25, 0.75),
                num_strata=4,
                max_tokens=5,
                spatial_crop=4,
                seed=7,
                device=torch.device("cpu"),
            )
            for sigma_m, x_t_m, target_v_m in probes:
                # x_t = (1 - sigma)*x_crop + sigma*eps, target_v = eps - x_crop => x_crop = x_t - sigma * target_v
                recovered_crop = x_t_m - sigma_m * target_v_m
                t0 = int(round(float(recovered_crop[0, 0, 0, 0, 0].item())))
                self.assertEqual(
                    t0 % 5,
                    0,
                    f"Off-phase probe slice t0={t0} on {t_total}-token root breaks H3 (1,4,4,4,4) temporal RoPE!",
                )

        # In-chain appearance reset (`src_ctx=39` -> `anc_start=12`, `12 % 5 == 2`) on a 90f (27-token) saved segment:
        seq_dir = os.path.join(self.tmpdir, "phase0_reset_seq")
        t_seg = 27  # 90f = 39f context (12 tokens) + 51f played -> 27 tokens total
        seg_video = torch.arange(t_seg, dtype=torch.float32).view(1, 1, t_seg, 1, 1).expand(1, 24, t_seg, 4, 4).clone()
        reset_entry = write_saved_segment(seq_dir, index=2, box_id="b2", video=seg_video, frames=90, context_frames=39)
        loaded_clean = scene_lora._load_clean_root_video(seq_dir, reset_entry)
        first_token_idx = int(round(float(loaded_clean[0, 0, 0, 0, 0].item())))
        self.assertGreaterEqual(first_token_idx, 12, "Must exclude pre-reset carried context tokens (< 12)!")
        self.assertEqual(first_token_idx, 15, "Must snap anc_start=12 up to Phase-0 boundary 15 (15 % 5 == 0)!")
        self.assertEqual(first_token_idx % 5, 0)

    def test_in_chain_plate_changes_and_mid_chain_place_tags_preserve_canonical_root(self):
        # Case A: `b1 (new_scene, place=e1) -> b2 (cut=False, plate_changes=[...], schedule=None) -> b3 (cut=False, place=e1)`
        tl_plate_reset = timeline.parse(
            json.dumps(
                {
                    "version": 1,
                    "bible": {
                        "next": 2,
                        "entities": [{"id": "e1", "kind": "place", "name": "Stage", "description": "Stage", "pictures": [], "looks": []}],
                    },
                    "boxes": [
                        {"id": "b1", "frames": 22, "prompt": "Stage act 1 @image1", "seed": 1, "cut": True, "new_scene": True, "first": "", "last": "", "schedule": {"entities": [], "place": "e1"}},
                        {"id": "b2", "frames": 39, "prompt": "Stage blackout change @image1", "seed": 2, "cut": False, "new_scene": False, "plate_changes": [{"frame": 0, "slot": "image1", "revision": ""}], "first": "", "last": ""},
                        {"id": "b3", "frames": 22, "prompt": "Stage act 2 @image1", "seed": 3, "cut": False, "new_scene": False, "first": "", "last": "", "schedule": {"entities": [], "place": "e1"}},
                        {"id": "b4", "frames": 22, "prompt": "Cutaway", "seed": 4, "cut": True, "new_scene": True, "first": "", "last": ""},
                        {"id": "b5", "frames": 22, "prompt": "Return to Stage @image1", "seed": 5, "cut": True, "new_scene": True, "first": "", "last": "", "schedule": {"entities": [], "place": "e1"}},
                    ],
                }
            )
        )
        self.assertIsNone(scene_lora.resolve_scene_root(tl_plate_reset, 0))
        self.assertIsNone(scene_lora.resolve_scene_root(tl_plate_reset, 1))  # b2 resets appearance
        self.assertEqual(
            scene_lora.resolve_scene_root(tl_plate_reset, 2),
            1,
            "b3 must anchor to in-chain plate_changes reset b2 (1), NOT bypass it back to b1 (0)!",
        )
        self.assertIsNone(scene_lora.resolve_scene_root(tl_plate_reset, 3))
        self.assertEqual(
            scene_lora.resolve_scene_root(tl_plate_reset, 4),
            1,
            "Cross-scene return b5 after in-chain plate_changes at b2 must anchor to b2 (1)!",
        )

        # Case B: `b1 (new_scene, schedule=None) -> b2 (cut=False, place=e1) -> b3 (cut=False, place=e1)`
        # plus cross-scene `b4 (new_scene, place=e2) -> b5 (new_scene, place=e1)`
        tl_mid_place = timeline.parse(
            json.dumps(
                {
                    "version": 1,
                    "bible": {
                        "next": 3,
                        "entities": [
                            {"id": "e1", "kind": "place", "name": "Hall", "description": "Hall", "pictures": [], "looks": []},
                            {"id": "e2", "kind": "place", "name": "Roof", "description": "Roof", "pictures": [], "looks": []},
                        ],
                    },
                    "boxes": [
                        {"id": "b1", "frames": 22, "prompt": "Hall establish", "seed": 1, "cut": True, "new_scene": True, "first": "", "last": ""},
                        {"id": "b2", "frames": 22, "prompt": "Hall pan", "seed": 2, "cut": False, "new_scene": False, "first": "", "last": "", "schedule": {"entities": [], "place": "e1"}},
                        {"id": "b3", "frames": 22, "prompt": "Hall close", "seed": 3, "cut": False, "new_scene": False, "first": "", "last": "", "schedule": {"entities": [], "place": "e1"}},
                        {"id": "b4", "frames": 22, "prompt": "Roof cutaway", "seed": 4, "cut": True, "new_scene": True, "first": "", "last": "", "schedule": {"entities": [], "place": "e2"}},
                        {"id": "b5", "frames": 22, "prompt": "Return to Hall", "seed": 5, "cut": True, "new_scene": True, "first": "", "last": "", "schedule": {"entities": [], "place": "e1"}},
                    ],
                }
            )
        )
        self.assertIsNone(scene_lora.resolve_scene_root(tl_mid_place, 0))
        self.assertEqual(scene_lora.resolve_scene_root(tl_mid_place, 1), 0)
        self.assertEqual(
            scene_lora.resolve_scene_root(tl_mid_place, 2),
            0,
            "b3 must resolve to canonical scene root b1 (0), NOT mid-chain continuation b2 (1)!",
        )
        self.assertIsNone(scene_lora.resolve_scene_root(tl_mid_place, 3))
        self.assertEqual(
            scene_lora.resolve_scene_root(tl_mid_place, 4),
            0,
            "Cross-scene return b5 must follow b2's continuation chain back to canonical Phase-0 root b1 (0)!",
        )

    def test_ttt_disables_malloc_graph_streams_dynamic_vbars_and_hooks_pause_malloc_graph(self):
        """Regression for ComfyUI DynamicVRAM + aimdo malloc_graph:
        - _ttt_autograd_context must disable comfy.model_prefetch.malloc_graph_enabled during .backward()
        - get_or_adapt_scene_lora must pass prefetch_dynamic_vbars=True when model.is_dynamic() is True
        - attach_lora_hooks must pause malloc_graph when populating device_cache."""
        import sys
        import types

        patcher = make_mock_patcher(num_layers=32, seed=55)
        patcher.is_dynamic = lambda: True
        dm = patcher.model.diffusion_model

        saw_malloc_enabled_during_forward: list[bool] = []
        saw_prefetch_vbars: list[bool] = []
        pause_calls = [0]

        class _PauseCtx:
            def __enter__(self):
                pause_calls[0] += 1
                return self

            def __exit__(self, *args):
                return False

        fake_prefetch = types.SimpleNamespace(
            malloc_graph_enabled=lambda dev=None: True,
            malloc_graph_recording=lambda: False,
            cleanup_malloc_graph=lambda: None,
            pause_malloc_graph=lambda *a, **k: _PauseCtx(),
        )

        orig_forward = dm.forward

        def spy_forward(x, timestep, context, transformer_options=None, **kwargs):
            saw_malloc_enabled_during_forward.append(bool(fake_prefetch.malloc_graph_enabled(None)))
            saw_prefetch_vbars.append(bool((transformer_options or {}).get("prefetch_dynamic_vbars", False)))
            return orig_forward(x, timestep, context, transformer_options=transformer_options, **kwargs)

        seq_dir = os.path.join(self.tmpdir, "dyn_vbar_seq")
        e1 = write_saved_segment(seq_dir, index=1, box_id="b1", video=torch.randn(1, 24, 5, 4, 4))
        seg2 = nodes.SegmentPlan(
            sequence=nodes.SequenceRef("dyn_vbar_seq", seq_dir, 2, e1, None, None),
            context_frames=0,
            carried_ticks=0,
            frames=22,
            latent_size=(4, 4),
            carried_video=None,
            carried_audio=None,
            scene_lora_source={"status": "ready", "root_index": 0, "root_box": "b1", "source": e1},
        )

        with mock.patch.dict(sys.modules, {"comfy.model_prefetch": fake_prefetch}), \
                mock.patch.object(dm, "forward", side_effect=spy_forward):
            if "comfy" in sys.modules:
                with mock.patch.object(sys.modules["comfy"], "model_prefetch", fake_prefetch, create=True):
                    adapter, _, was_cached = scene_lora.get_or_adapt_scene_lora(
                        patcher, seg2, rank=4, steps=2, lr=5e-3, blocks="24-26"
                    )
            else:
                fake_comfy = types.SimpleNamespace(model_prefetch=fake_prefetch)
                with mock.patch.dict(sys.modules, {"comfy": fake_comfy, "comfy.model_prefetch": fake_prefetch}):
                    adapter, _, was_cached = scene_lora.get_or_adapt_scene_lora(
                        patcher, seg2, rank=4, steps=2, lr=5e-3, blocks="24-26"
                    )

        self.assertFalse(was_cached)
        self.assertTrue(len(saw_malloc_enabled_during_forward) > 0)
        self.assertFalse(
            any(saw_malloc_enabled_during_forward),
            "malloc_graph_enabled MUST be disabled during TTT forward+backward so aimdo never frees autograd tensors!",
        )
        self.assertTrue(
            fake_prefetch.malloc_graph_enabled(None),
            "malloc_graph_enabled must be restored after TTT completes!",
        )
        self.assertTrue(
            all(saw_prefetch_vbars),
            "DynamicVRAM ModelPatcherDynamic must set prefetch_dynamic_vbars=True during TTT!",
        )
        # Verify DynamicVRAM load_device is forwarded as compute_device even when staged parameters reside on CPU
        with mock.patch.object(scene_lora, "adapt_scene_lora", wraps=scene_lora.adapt_scene_lora) as spy_adapt:
            seq_dir2 = os.path.join(self.tmpdir, "dyn_dev_check")
            xr2 = torch.randn((1, 24, 5, 4, 4))
            e1_2 = write_saved_segment(seq_dir2, index=1, box_id="b1", video=xr2)
            seg_dev = nodes.SegmentPlan(
                sequence=nodes.SequenceRef("dyn_dev_seq", seq_dir2, 2, e1_2, None, None),
                context_frames=5,
                carried_ticks=0,
                frames=22,
                latent_size=(4, 4),
                carried_video=xr2[:, :, :2],
                carried_audio=None,
                scene_lora_source={"status": "ready", "root_index": 0, "root_box": "b1", "source": e1_2},
            )
            _ = scene_lora.get_or_adapt_scene_lora(patcher, seg_dev, rank=4, steps=1, lr=5e-3, blocks="24-25")
            self.assertEqual(spy_adapt.call_args.kwargs.get("compute_device"), patcher.load_device)

        # Verify inference device_cache population pauses malloc_graph when weights move dtype/device
        half_layers = {k: (a.to(torch.float16), b.to(torch.float16)) for k, (a, b) in adapter.layers.items()}
        dev_cache: dict = {}
        pause_calls[0] = 0
        with mock.patch.dict(sys.modules, {"comfy.model_prefetch": fake_prefetch}):
            if "comfy" in sys.modules:
                with mock.patch.object(sys.modules["comfy"], "model_prefetch", fake_prefetch, create=True):
                    with scene_lora.attach_lora_hooks(dm, half_layers, alpha=4.0, rank=4, strength=0.85, device_cache=dev_cache):
                        _ = scene_lora.predict_video_velocity(dm, torch.zeros(1, 24, 2, 4, 4), 0.5)
            else:
                fake_comfy = types.SimpleNamespace(model_prefetch=fake_prefetch)
                with mock.patch.dict(sys.modules, {"comfy": fake_comfy, "comfy.model_prefetch": fake_prefetch}):
                    with scene_lora.attach_lora_hooks(dm, half_layers, alpha=4.0, rank=4, strength=0.85, device_cache=dev_cache):
                        _ = scene_lora.predict_video_velocity(dm, torch.zeros(1, 24, 2, 4, 4), 0.5)
        self.assertGreater(pause_calls[0], 0, "attach_lora_hooks device_cache populate must pause malloc_graph!")

    def test_comfyui_inference_mode_loaded_weights_and_prompt_worker_execution(self):
        """Regression test for live ComfyUI `main.py` / `execution.py` running inside `with torch.inference_mode():`."""
        import comfy.ops

        for use_real_minimax in (False, True):
            with self.subTest(use_real_minimax=use_real_minimax):
                # Construct model weights AND run H3C_SceneMemoryLoRA inside `torch.inference_mode()`,
                # matching ComfyUI UNETLoader + PromptExecutor (`t.is_inference() == True`).
                with torch.inference_mode():
                    if use_real_minimax:
                        import types
                        dm = mm_model.MiniMaxH3Model(
                            hidden_size=48,
                            num_layers=6,
                            token_refiner_num_layers=1,
                            num_attention_heads=3,
                            attention_head_dim=16,
                            ffn_hidden_size=96,
                            latents_dim=24,
                            audio_latents_dim=32,
                            patch_size=(1, 2, 2),
                            text_dim=32,
                            timestep_input_dim=32,
                            time_embed_hidden_size=48,
                            time_embed_dim=24,
                            rope_inv_freq_len=2,
                            pdd_steps=4,
                            dtype=torch.float32,
                            device="cpu",
                            operations=comfy.ops.manual_cast,
                        )
                        gen_init = torch.Generator("cpu").manual_seed(91)
                        for name, p in dm.named_parameters():
                            if "norm" in name:
                                p.fill_(1.0)
                            elif p.ndim >= 2:
                                p.copy_(torch.randn(p.shape, generator=gen_init) * (1.0 / (p.shape[-1] ** 0.5)))
                            else:
                                p.zero_()
                        dm.rope.inv_freq.copy_(torch.linspace(0.01, 1.0, 2))
                        dm.requires_grad_(False)
                        core = comfy.model_base.MiniMaxH3.__new__(comfy.model_base.MiniMaxH3)
                        nn.Module.__init__(core)
                        core.model_config = types.SimpleNamespace(unet_config={})
                        core.diffusion_model = dm
                        core.latent_format = comfy.latent_formats.MiniMaxH3Video()
                        core.latent_shapes = None
                        patcher = comfy.model_patcher.ModelPatcher(core, torch.device("cpu"), torch.device("cpu"))
                        blocks_arg = "2-4"
                    else:
                        patcher = make_mock_patcher(num_layers=50, quantized=True, seed=41)
                        dm = patcher.model.diffusion_model
                        blocks_arg = "24-28"

                    self.assertTrue(scene_lora._model_has_inference_tensors(dm))
                    snap = {k: v.detach().clone() for k, v in dm.state_dict().items()}

                    seq_dir = os.path.join(self.tmpdir, f"inf_mode_{int(use_real_minimax)}")
                    gen_lat = torch.Generator("cpu").manual_seed(707)
                    x_root = torch.randn((1, 24, 5, 4, 4), generator=gen_lat) * 0.9 + 0.25
                    entry_1 = write_saved_segment(seq_dir, index=1, box_id="b1", video=x_root)
                    tl = timeline.parse(
                        json.dumps(
                            {
                                "version": 1,
                                "boxes": [
                                    {"id": "b1", "frames": 22, "prompt": "Scene root", "seed": 1, "cut": True, "new_scene": True, "first": "", "last": ""},
                                    {"id": "b2", "frames": 22, "prompt": "Scene cont", "seed": 2, "cut": False, "new_scene": False, "first": "", "last": ""},
                                ],
                            }
                        )
                    )
                    src_info = scene_lora.source_info(tl, 1, {1: entry_1}, is_done=lambda i, e: True, folder=seq_dir)
                    seg_2 = nodes.SegmentPlan(
                        sequence=nodes.SequenceRef("inf_seq", seq_dir, 2, entry_1, None, None),
                        context_frames=5,
                        carried_ticks=0,
                        frames=22,
                        latent_size=(4, 4),
                        carried_video=x_root[:, :, :2],
                        carried_audio=None,
                        scene_lora_source=src_info,
                    )

                    out = scene_lora.H3C_SceneMemoryLoRA.execute(
                        patcher, seg_2, enabled=True, strength=0.85, rank=4, steps=5, lr=5e-3, blocks=blocks_arg
                    )
                    patched_m, lora_file, info_txt = out.args
                    self.assertTrue(os.path.isfile(lora_file))
                    self.assertIn("adapted scene_b1", info_txt)

                    loaded = scene_lora.load_scene_lora(lora_file)
                    traj = [loaded.metadata["initial_loss"], *loaded.metadata["step_losses"]]
                    for earlier, later in zip(traj, traj[1:]):
                        self.assertLess(later, earlier, f"Expected strictly decreasing InferenceMode TTT loss, got {traj}")

                    # Verify inference forward pass with patched model inside torch.inference_mode()
                    probe_x = torch.randn((1, 24, 2, 4, 4), generator=gen_lat)
                    base_out = evaluate_patcher_video(patcher, probe_x)
                    patched_out = evaluate_patcher_video(patched_m, probe_x)
                    self.assertFalse(torch.equal(base_out, patched_out))

                    for k, v in snap.items():
                        self.assertTrue(torch.equal(v, dm.state_dict()[k]), f"Base tensor {k} mutated!")

    def test_layer_source_info_anchors_box_zero_layers_to_host_clip(self):
        """scene_lora.layer_source_info() must anchor box-0 layers to box 0's rendered base take."""
        with tempfile.TemporaryDirectory() as tmp:
            seq_dir = os.path.join(tmp, "layer_box0_seq")
            os.makedirs(seq_dir, exist_ok=True)
            v0 = torch.randn(1, 24, 7, 4, 4, dtype=torch.float32)
            a0 = torch.randn(1, 32, 2, 16, dtype=torch.float32)
            entry_1 = {
                "index": 1,
                "stem": store.stem(1),
                "frames": 22,
                "context_frames": 0,
                "carried_audio": False,
                "latent_width": 64,
                "latent_height": 64,
                "created": "2026-12-30T00:00:00",
                "timeline": {"box": "b1"},
            }
            store.save_segment(seq_dir, entry_1, v0, a0, None)
            manifest = {"version": 1, "name": "layer_box0_seq", "segments": [entry_1], "takes": []}
            store.write_manifest(seq_dir, manifest)

            tl = timeline.parse(json.dumps({
                "version": 1,
                "prompt": "",
                "boxes": [{"id": "b1", "frames": 22, "prompt": "hero", "seed": 1, "cut": True}],
            }))
            # source_info skips box 0 ("Establishing new scene root"), whereas layer_source_info anchors to box 0!
            self.assertEqual(scene_lora.source_info(tl, 0, {1: entry_1}, folder=seq_dir)["status"], "skip")
            layer_info = scene_lora.layer_source_info(tl, 0, {1: entry_1}, folder=seq_dir, manifest=manifest)
            self.assertEqual(layer_info["status"], "ready")
            self.assertEqual(layer_info["mode"], "layer")
            self.assertEqual(layer_info["root_index"], 0)
            self.assertEqual(layer_info["root_box"], "b1")

    def test_explicit_lora_path_confines_to_allowed_comfyui_dirs(self):
        """Explicit lora_path must be confined to .safetensors files inside loras/ or sequence scene_anchors/."""
        import subprocess
        import sys
        import types

        loras_dir = os.path.join(self.tmpdir, "models", "loras")
        seq_root = os.path.join(self.tmpdir, "output", "h3_sequences")
        anchors_dir = os.path.join(seq_root, "seq_a", "scene_anchors")
        outside_dir = os.path.join(self.tmpdir, "outside_root")
        os.makedirs(loras_dir, exist_ok=True)
        os.makedirs(anchors_dir, exist_ok=True)
        os.makedirs(outside_dir, exist_ok=True)

        valid_lora = os.path.join(loras_dir, "valid_scene.safetensors")
        valid_anchor = os.path.join(anchors_dir, "scene_b1_abc_r4.safetensors")
        seq_segment_file = os.path.join(seq_root, "seq_a", "seg_0001.safetensors")
        non_safetensors_in_loras = os.path.join(loras_dir, "notes.txt")
        canary_txt = os.path.join(outside_dir, "canary_sentinel.txt")
        canary_st = os.path.join(outside_dir, "canary_outside.safetensors")

        for p, data in (
            (valid_lora, b"valid-lora"),
            (valid_anchor, b"valid-anchor"),
            (seq_segment_file, b"segment-latent"),
            (non_safetensors_in_loras, b"plain-text"),
            (canary_txt, b"TOP_SECRET_CANARY_SENTINEL"),
            (canary_st, b"OUTSIDE_SAFETENSORS_CANARY"),
        ):
            with open(p, "wb") as f:
                f.write(data)

        symlink_escape_lora = os.path.join(loras_dir, "escape_link.safetensors")
        symlink_escape_anchor = os.path.join(anchors_dir, "escape_anchor.safetensors")
        symlink_wrong_ext = os.path.join(loras_dir, "wrong_ext_link.safetensors")
        symlink_dir_escape = os.path.join(loras_dir, "linked_outside_dir")
        try:
            os.symlink(canary_st, symlink_escape_lora)
            os.symlink(canary_st, symlink_escape_anchor)
            os.symlink(non_safetensors_in_loras, symlink_wrong_ext)
            os.symlink(outside_dir, symlink_dir_escape, target_is_directory=True)
            has_symlinks = True
        except (OSError, NotImplementedError):
            has_symlinks = False

        junction_dir_escape = os.path.join(loras_dir, "junction_outside_dir")
        has_junction = False
        if os.name == "nt":
            try:
                proc = subprocess.run(
                    ["cmd", "/c", "mklink", "/J", junction_dir_escape, outside_dir],
                    capture_output=True,
                    check=False,
                )
                has_junction = proc.returncode == 0 and os.path.isdir(junction_dir_escape)
            except OSError:
                has_junction = False

        fake_fp = types.SimpleNamespace(
            get_folder_paths=lambda cat: [loras_dir] if cat == "loras" else [],
            get_full_path=lambda cat, name: (
                os.path.join(loras_dir, name)
                if cat == "loras" and os.path.lexists(os.path.join(loras_dir, name))
                else None
            ),
            get_output_directory=lambda: os.path.join(self.tmpdir, "output"),
        )
        dummy_model = mock.MagicMock()

        with mock.patch.dict(sys.modules, {"folder_paths": fake_fp}), \
                mock.patch.object(nodes, "sequences_root", return_value=seq_root):
            # Blank / empty lora_path remains valid for automatic Timeline scene-bank switching.
            self.assertIs(scene_lora.H3C_SceneMemoryLoRA.validate_inputs(lora_path=""), True)
            self.assertIs(scene_lora.H3C_SceneMemoryLoRA.validate_inputs(lora_path="   "), True)

            from h3_continuity import disk_cache

            # Valid relative file in loras/, valid absolute file in loras/, and valid cached file in scene_anchors/.
            self.assertIs(scene_lora.H3C_SceneMemoryLoRA.validate_inputs(lora_path="valid_scene.safetensors"), True)
            self.assertIs(scene_lora.H3C_SceneMemoryLoRA.validate_inputs(lora_path=valid_lora), True)
            self.assertIs(scene_lora.H3C_SceneMemoryLoRA.validate_inputs(lora_path=valid_anchor), True)
            d_lora = scene_lora.cache_descriptor(None, strength=0.85, lora_path="valid_scene.safetensors")
            self.assertIsNotNone(d_lora)
            self.assertIsInstance(d_lora["file_stamp"], str)
            self.assertEqual(d_lora["file_stamp"], disk_cache.weight_fingerprint_for_path(valid_lora))
            d_abs_lora = scene_lora.cache_descriptor(None, strength=0.85, lora_path=valid_lora)
            self.assertIsNotNone(d_abs_lora)
            self.assertEqual(d_abs_lora["file_stamp"], disk_cache.weight_fingerprint_for_path(valid_lora))
            d_anchor = scene_lora.cache_descriptor(None, strength=0.85, lora_path=valid_anchor)
            self.assertIsNotNone(d_anchor)
            self.assertEqual(d_anchor["file_stamp"], disk_cache.weight_fingerprint_for_path(valid_anchor))

            # Out-of-bounds, traversal (POSIX & Windows backslash), wrong-extension, null-byte,
            # non-anchor sequence files, directory symlinks/junctions, and file symlink escapes.
            rejected_paths = [
                "../../outside_root/canary_sentinel.txt",
                "../../outside_root/canary_outside.safetensors",
                r"..\..\outside_root\canary_sentinel.txt",
                r"..\..\outside_root\canary_outside.safetensors",
                r"sub\..\..\outside_root\canary_outside.safetensors",
                "/etc/passwd.safetensors",
                r"\outside_root\canary_outside.safetensors",
                r"\valid_scene.safetensors",
                canary_txt,
                canary_st,
                non_safetensors_in_loras,
                "notes.txt",
                seq_segment_file,
                "valid_scene.safetensors\x00.txt",
                "\x00",
            ]
            if has_symlinks:
                rejected_paths.extend([
                    "escape_link.safetensors",
                    symlink_escape_lora,
                    symlink_escape_anchor,
                    "wrong_ext_link.safetensors",
                    "linked_outside_dir/canary_outside.safetensors",
                    os.path.join(symlink_dir_escape, "canary_outside.safetensors"),
                ])
            if has_junction:
                rejected_paths.extend([
                    r"junction_outside_dir\canary_outside.safetensors",
                    os.path.join(junction_dir_escape, "canary_outside.safetensors"),
                ])

            real_stat = os.stat
            for bad_path in rejected_paths:
                with self.subTest(bad_path=bad_path):
                    res = scene_lora.H3C_SceneMemoryLoRA.validate_inputs(lora_path=bad_path)
                    self.assertIsNot(res, True, f"validate_inputs must reject {bad_path!r}")
                    self.assertIsInstance(res, str)

                    with mock.patch.object(scene_lora.os, "stat", wraps=real_stat) as spy_stat, \
                            mock.patch.object(scene_lora, "safe_open", side_effect=AssertionError("safe_open must not be called")):
                        with self.assertRaises(ValueError):
                            scene_lora.cache_descriptor(None, strength=0.85, lora_path=bad_path)
                        with self.assertRaises(ValueError):
                            scene_lora.H3C_SceneMemoryLoRA.execute(
                                dummy_model, None, enabled=True, strength=0.85, lora_path=bad_path
                            )
                        spy_stat.assert_not_called()

            # UNC and Win32 device paths must be rejected BEFORE os.path.realpath is invoked on them.
            unc_and_device_paths = [
                r"\\attacker\share\evil.safetensors",
                "//attacker/share/evil.safetensors",
                r"\\attacker\\share\evil.safetensors",
                r"\\\attacker\share\evil.safetensors",
                r"\\attacker.safetensors",
                r"\\.\pipe\evil.safetensors",
                r"\\?\C:\loras\evil.safetensors",
                "//./pipe/evil.safetensors",
                "//?/C:/loras/evil.safetensors",
            ]
            real_realpath = os.path.realpath
            for bad_net_path in unc_and_device_paths:
                with self.subTest(bad_net_path=bad_net_path):
                    with mock.patch.object(scene_lora.os.path, "realpath", wraps=real_realpath) as spy_realpath, \
                            mock.patch.object(scene_lora.os, "stat", wraps=real_stat) as spy_stat, \
                            mock.patch.object(scene_lora, "safe_open", side_effect=AssertionError("safe_open must not be called")):
                        res = scene_lora.H3C_SceneMemoryLoRA.validate_inputs(lora_path=bad_net_path)
                        self.assertIsNot(res, True)
                        self.assertIsInstance(res, str)
                        with self.assertRaises(ValueError):
                            scene_lora.cache_descriptor(None, strength=0.85, lora_path=bad_net_path)
                        with self.assertRaises(ValueError):
                            scene_lora.H3C_SceneMemoryLoRA.execute(
                                dummy_model, None, enabled=True, strength=0.85, lora_path=bad_net_path
                            )
                        called_args = [call.args[0] for call in spy_realpath.call_args_list if call.args]
                        self.assertNotIn(bad_net_path, called_args)
                        spy_stat.assert_not_called()

        # get_folder_paths returning [] must fail closed (must NOT fall back to implied_root).
        empty_roots_fp = types.SimpleNamespace(
            get_folder_paths=lambda cat: [],
            get_full_path=lambda cat, name: os.path.join(loras_dir, name) if cat == "loras" else None,
        )
        real_realpath = os.path.realpath
        with mock.patch.dict(sys.modules, {"folder_paths": empty_roots_fp}), \
                mock.patch.object(nodes, "sequences_root", side_effect=AttributeError("no get_output_directory")):
            self.assertIsNot(
                scene_lora.H3C_SceneMemoryLoRA.validate_inputs(lora_path="valid_scene.safetensors"),
                True,
            )
            with self.assertRaises(ValueError):
                scene_lora.cache_descriptor(None, strength=0.85, lora_path="valid_scene.safetensors")
            with mock.patch.object(scene_lora.os.path, "realpath", wraps=real_realpath) as spy_realpath:
                with self.assertRaises(ValueError):
                    scene_lora.cache_descriptor(None, strength=0.85, lora_path=valid_lora)
                called_args = [call.args[0] for call in spy_realpath.call_args_list if call.args]
                self.assertNotIn(valid_lora, called_args)

        # Minimal folder_paths stub without get_folder_paths (matches test_node_cache_contracts.py).
        minimal_fp = types.SimpleNamespace(
            get_full_path=lambda cat, name: os.path.join(loras_dir, name) if cat == "loras" else None,
        )
        with mock.patch.dict(sys.modules, {"folder_paths": minimal_fp}), \
                mock.patch.object(nodes, "sequences_root", side_effect=AttributeError("no get_output_directory")):
            self.assertIs(scene_lora.H3C_SceneMemoryLoRA.validate_inputs(lora_path="valid_scene.safetensors"), True)
            d_min = scene_lora.cache_descriptor(None, strength=0.85, lora_path="valid_scene.safetensors")
            self.assertIsNotNone(d_min)
            self.assertEqual(d_min["file_stamp"], disk_cache.weight_fingerprint_for_path(valid_lora))
            self.assertIsNot(
                scene_lora.H3C_SceneMemoryLoRA.validate_inputs(lora_path="../../outside_root/canary_outside.safetensors"),
                True,
            )
            self.assertIsNot(
                scene_lora.H3C_SceneMemoryLoRA.validate_inputs(lora_path=r"..\..\outside_root\canary_outside.safetensors"),
                True,
            )
            with self.assertRaises(ValueError):
                scene_lora.cache_descriptor(None, strength=0.85, lora_path=canary_st)
            if has_symlinks:
                with self.assertRaises(ValueError):
                    scene_lora.cache_descriptor(None, strength=0.85, lora_path="escape_link.safetensors")
                with self.assertRaises(ValueError):
                    scene_lora.cache_descriptor(
                        None, strength=0.85, lora_path="linked_outside_dir/canary_outside.safetensors"
                    )

        # Minimal folder_paths stub with mismatched suffix or filesystem-root collapse must be rejected.
        mismatched_fp = types.SimpleNamespace(
            get_full_path=lambda cat, name: canary_st if cat == "loras" else None,
        )
        root_collapse_path = os.path.join(os.path.abspath(os.sep), "valid_scene.safetensors")
        root_collapse_fp = types.SimpleNamespace(
            get_full_path=lambda cat, name: root_collapse_path if cat == "loras" else None,
        )
        for bad_stub in (mismatched_fp, root_collapse_fp):
            with mock.patch.dict(sys.modules, {"folder_paths": bad_stub}), \
                    mock.patch.object(nodes, "sequences_root", side_effect=AttributeError("no get_output_directory")):
                self.assertIsNot(
                    scene_lora.H3C_SceneMemoryLoRA.validate_inputs(lora_path="valid_scene.safetensors"),
                    True,
                )
                with self.assertRaises(ValueError):
                    scene_lora.cache_descriptor(None, strength=0.85, lora_path="valid_scene.safetensors")

    def test_load_scene_lora_mem_cache_uses_5_tuple_and_invalidates_on_same_size_same_mtime_replace(self):
        from collections import OrderedDict
        from h3_continuity import weights_manifest

        lora_path = os.path.join(self.tmpdir, "scene_anchor.safetensors")
        adapter_v1 = scene_lora.SceneLoRAAdapter(
            layers=OrderedDict([("blocks.24.attn.qkv_proj", (torch.ones(4, 8), torch.full((24, 4), 1.0)))]),
            rank=4,
            alpha=4.0,
            metadata={"tag": "v1"},
        )
        scene_lora.save_scene_lora(adapter_v1, lora_path)

        loaded_v1 = scene_lora.load_scene_lora(lora_path)
        self.assertTrue(torch.equal(loaded_v1.layers["blocks.24.attn.qkv_proj"][1], torch.full((24, 4), 1.0)))
        with scene_lora._MEM_CACHE_LOCK:
            keys = list(scene_lora._MEM_CACHE.keys())
        self.assertEqual(len(keys), 1)
        self.assertEqual(len(keys[0]), 5)
        self.assertEqual(keys[0], weights_manifest.file_stat_key(lora_path))

        # Atomically replace with a different adapter of identical byte size and identical st_mtime_ns
        orig_st = os.stat(lora_path)
        tmp_path = os.path.join(self.tmpdir, "scene_anchor_v2.safetensors")
        adapter_v2 = scene_lora.SceneLoRAAdapter(
            layers=OrderedDict([("blocks.24.attn.qkv_proj", (torch.ones(4, 8), torch.full((24, 4), 2.0)))]),
            rank=4,
            alpha=4.0,
            metadata={"tag": "v2"},
        )
        scene_lora.save_scene_lora(adapter_v2, tmp_path)
        self.assertEqual(os.path.getsize(tmp_path), orig_st.st_size)
        os.utime(tmp_path, ns=(orig_st.st_atime_ns, orig_st.st_mtime_ns))
        os.replace(tmp_path, lora_path)

        loaded_v2 = scene_lora.load_scene_lora(lora_path)
        self.assertIsNot(loaded_v2, loaded_v1)
        self.assertTrue(torch.equal(loaded_v2.layers["blocks.24.attn.qkv_proj"][1], torch.full((24, 4), 2.0)))
        self.assertEqual(loaded_v2.metadata.get("tag"), "v2")

    def test_from_comfy_state_dict_supports_peft_prefixes_attn_mlp_and_enforces_single_rank(self):
        from h3_continuity import lora_keys

        torch.manual_seed(91)
        d_qkv, u_qkv = torch.randn(4, 16), torch.randn(48, 4)
        d_fc1, u_fc1 = torch.randn(4, 16), torch.randn(32, 4)
        d_fc2, u_fc2 = torch.randn(4, 32), torch.randn(16, 4)

        peft_sd = {
            "base_model.model.blocks.24.attn.qkv_proj.lora_A.weight": d_qkv,
            "base_model.model.blocks.24.attn.qkv_proj.lora_B.weight": u_qkv,
            "transformer.blocks.24.mlp.fc1.lora_A": d_fc1,
            "transformer.blocks.24.mlp.fc1.lora_B": u_fc1,
            "unet.blocks.24.mlp.fc2_lora.down.weight": d_fc2,
            "unet.blocks.24.mlp.fc2_lora.up.weight": u_fc2,
            "blocks.24.mlp.fc2.alpha": torch.tensor(8.0),
        }
        adapter = scene_lora.SceneLoRAAdapter.from_comfy_state_dict(peft_sd)
        self.assertEqual(adapter.rank, 4)
        self.assertAlmostEqual(adapter.alpha, 8.0, places=6)
        self.assertEqual(
            set(adapter.layers.keys()),
            {"blocks.24.attn.qkv_proj", "blocks.24.mlp.fc1", "blocks.24.mlp.fc2"},
        )
        self.assertTrue(torch.equal(adapter.layers["blocks.24.attn.qkv_proj"][0], d_qkv))
        self.assertTrue(torch.equal(adapter.layers["blocks.24.mlp.fc1"][1], u_fc1))

        # Shared parser allows heterogeneous ranks across layers, while SceneLoRAAdapter enforces single rank
        hetero_sd = {
            "blocks.24.attn.qkv_proj.lora_A.weight": torch.randn(4, 16),
            "blocks.24.attn.qkv_proj.lora_B.weight": torch.randn(48, 4),
            "blocks.24.mlp.fc1.lora_A.weight": torch.randn(8, 16),
            "blocks.24.mlp.fc1.lora_B.weight": torch.randn(32, 8),
        }
        parsed = lora_keys.parse_lora_state_dict(hetero_sd)
        self.assertEqual(parsed.layers["blocks.24.attn.qkv_proj"].rank, 4)
        self.assertEqual(parsed.layers["blocks.24.mlp.fc1"].rank, 8)
        with self.assertRaises(ValueError):
            scene_lora.SceneLoRAAdapter.from_comfy_state_dict(hetero_sd)

    def test_from_comfy_state_dict_alpha_precedence_chain(self):
        torch.manual_seed(93)
        base_sd = {
            "diffusion_model.blocks.24.attn.qkv_proj.lora_down.weight": torch.randn(4, 16),
            "diffusion_model.blocks.24.attn.qkv_proj.lora_up.weight": torch.randn(48, 4),
        }
        sd_with_alpha = {
            **base_sd,
            "diffusion_model.blocks.24.attn.qkv_proj.alpha": torch.tensor(8.0),
        }

        # 1. metadata["alpha"] wins over explicit .alpha, default_alpha, and rank
        a_meta = scene_lora.SceneLoRAAdapter.from_comfy_state_dict(
            sd_with_alpha, metadata={"alpha": 12.0}, default_alpha=6.0
        )
        self.assertAlmostEqual(a_meta.alpha, 12.0, places=6)

        # 2. explicit .alpha wins over default_alpha and rank (even if metadata["alpha"] is None)
        a_explicit = scene_lora.SceneLoRAAdapter.from_comfy_state_dict(
            sd_with_alpha, metadata={"alpha": None}, default_alpha=6.0
        )
        self.assertAlmostEqual(a_explicit.alpha, 8.0, places=6)

        # 3. default_alpha wins over rank when no metadata["alpha"] or explicit .alpha
        a_default = scene_lora.SceneLoRAAdapter.from_comfy_state_dict(
            base_sd, metadata={}, default_alpha=6.0
        )
        self.assertAlmostEqual(a_default.alpha, 6.0, places=6)

        # 4. fallback to float(rank) when no metadata["alpha"], explicit .alpha, or default_alpha
        a_rank = scene_lora.SceneLoRAAdapter.from_comfy_state_dict(base_sd)
        self.assertAlmostEqual(a_rank.alpha, 4.0, places=6)

    def test_switching_base_models_isolates_anchor_files_and_validates_cached_metadata(self):
        patcher_a = make_mock_patcher(num_layers=50, seed=11)
        patcher_b = make_mock_patcher(num_layers=50, seed=77)
        seq_dir = os.path.join(self.tmpdir, "model_switch_seq")

        gen = torch.Generator("cpu").manual_seed(505)
        x_root = torch.randn((1, 24, 5, 4, 4), generator=gen)
        entry_1 = write_saved_segment(seq_dir, index=1, box_id="b1", video=x_root, frames=22)
        tl = timeline.parse(
            json.dumps(
                {
                    "version": 1,
                    "boxes": [
                        {"id": "b1", "frames": 22, "prompt": "Scene A opening", "seed": 1, "cut": True, "new_scene": True},
                        {"id": "b2", "frames": 22, "prompt": "Scene A shot 2", "seed": 2, "cut": False, "new_scene": False},
                    ],
                }
            )
        )
        src_info = scene_lora.source_info(tl, 1, {1: entry_1}, is_done=lambda i, e: True, folder=seq_dir)
        seg_2 = nodes.SegmentPlan(
            sequence=nodes.SequenceRef("model_switch_seq", seq_dir, 2, entry_1, None, None),
            context_frames=5,
            carried_ticks=0,
            frames=22,
            latent_size=(4, 4),
            carried_video=x_root[:, :, :2],
            carried_audio=None,
            scene_lora_source=src_info,
        )

        # Train & cache for base model A
        adapter_a, path_a, cached_a = scene_lora.get_or_adapt_scene_lora(
            patcher_a, seg_2, rank=4, steps=2, lr=5e-3, blocks="24-25"
        )
        self.assertFalse(cached_a)
        key_a = scene_lora.base_model_identity_key(patcher_a, blocks="24-25", targets="attn")
        key_b = scene_lora.base_model_identity_key(patcher_b, blocks="24-25", targets="attn")
        self.assertNotEqual(key_a, key_b)
        self.assertEqual(adapter_a.metadata.get("model_identity"), key_a)

        # Switching to base model B produces a distinct anchor path and trains a fresh adapter
        adapter_b, path_b, cached_b = scene_lora.get_or_adapt_scene_lora(
            patcher_b, seg_2, rank=4, steps=2, lr=5e-3, blocks="24-25"
        )
        self.assertFalse(cached_b)
        self.assertNotEqual(path_a, path_b)
        self.assertEqual(adapter_b.metadata.get("model_identity"), key_b)

        # Switching back to model A reuses model A's cached anchor cleanly without retraining
        with mock.patch.object(scene_lora, "adapt_scene_lora", side_effect=AssertionError("Should hit model A cache!")):
            _, path_a2, cached_a2 = scene_lora.get_or_adapt_scene_lora(
                patcher_a, seg_2, rank=4, steps=2, lr=5e-3, blocks="24-25"
            )
        self.assertTrue(cached_a2)
        self.assertEqual(path_a2, path_a)

        # Overwriting path_a with a legacy adapter (missing model_identity) triggers safe retraining
        legacy = scene_lora.SceneLoRAAdapter(
            layers=adapter_a.layers,
            rank=adapter_a.rank,
            alpha=adapter_a.alpha,
            metadata={"root_id": "b1"},
        )
        scene_lora.save_scene_lora(legacy, path_a)
        adapter_a_retrained, path_a3, cached_a3 = scene_lora.get_or_adapt_scene_lora(
            patcher_a, seg_2, rank=4, steps=2, lr=5e-3, blocks="24-25"
        )
        self.assertFalse(cached_a3)
        self.assertEqual(path_a3, path_a)
        self.assertEqual(adapter_a_retrained.metadata.get("model_identity"), key_a)

        # Metadata-free models whose target weights cannot be probed (e.g., meta tensors) must not share persistent cache
        meta_patcher_1 = make_mock_patcher(num_layers=50, seed=11)
        meta_patcher_2 = make_mock_patcher(num_layers=50, seed=77)
        for p in (meta_patcher_1, meta_patcher_2):
            for idx in (24, 25):
                blk = p.model.diffusion_model.blocks[idx]
                blk.attn.qkv_proj.weight = nn.Parameter(
                    torch.empty_like(blk.attn.qkv_proj.weight, device="meta"), requires_grad=False
                )
                blk.attn.out_proj.weight = nn.Parameter(
                    torch.empty_like(blk.attn.out_proj.weight, device="meta"), requires_grad=False
                )

        self.assertIsNone(scene_lora.base_model_identity_key(meta_patcher_1, blocks="24-25", targets="attn"))
        self.assertIsNone(scene_lora.base_model_identity_key(meta_patcher_2, blocks="24-25", targets="attn"))

        anchors_dir = os.path.dirname(path_a)
        before_files = sorted(os.listdir(anchors_dir))
        call_count = 0

        def _fake_meta_adapt(dm, x_root, **kw):
            nonlocal call_count
            call_count += 1
            return scene_lora.SceneLoRAAdapter(
                layers=adapter_a.layers,
                rank=adapter_a.rank,
                alpha=adapter_a.alpha,
                metadata=dict(kw.get("metadata") or {}),
            )

        with mock.patch.object(scene_lora, "adapt_scene_lora", side_effect=_fake_meta_adapt):
            _, meta_path_1, meta_cached_1 = scene_lora.get_or_adapt_scene_lora(
                meta_patcher_1, seg_2, rank=4, steps=2, lr=5e-3, blocks="24-25"
            )
            _, meta_path_2, meta_cached_2 = scene_lora.get_or_adapt_scene_lora(
                meta_patcher_2, seg_2, rank=4, steps=2, lr=5e-3, blocks="24-25"
            )
        self.assertFalse(meta_cached_1)
        self.assertFalse(meta_cached_2)
        self.assertEqual(meta_path_1, "")
        self.assertEqual(meta_path_2, "")
        self.assertEqual(call_count, 2)
        self.assertEqual(sorted(os.listdir(anchors_dir)), before_files)
        # Hosted ComfyUI loaders put the source path in ModelPatcher.cached_patcher_init;
        # even with meta target weights, this concrete provenance yields distinct, persistent keys.
        meta_patcher_1.cached_patcher_init = (lambda *a: None, ("/models/unet/h3_meta_a.safetensors", {}))
        meta_patcher_2.cached_patcher_init = (lambda *a: None, ("/models/unet/h3_meta_b.safetensors", {}))
        meta_key_1 = scene_lora.base_model_identity_key(meta_patcher_1, blocks="24-25", targets="attn")
        meta_key_2 = scene_lora.base_model_identity_key(meta_patcher_2, blocks="24-25", targets="attn")
        self.assertIsNotNone(meta_key_1)
        self.assertIsNotNone(meta_key_2)
        self.assertNotEqual(meta_key_1, meta_key_2)

    def test_adapt_and_get_or_adapt_return_cpu_resident_adapters(self):
        patcher = make_mock_patcher(num_layers=32, seed=61)
        dm = patcher.model.diffusion_model
        x_root = torch.randn((1, 24, 5, 4, 4), generator=torch.Generator("cpu").manual_seed(61))

        adapted = scene_lora.adapt_scene_lora(dm, x_root, rank=4, steps=2, lr=5e-3, blocks="24-26", seed=61)
        self.assertGreater(len(adapted.layers), 0)
        for key, (a_t, b_t) in adapted.layers.items():
            self.assertEqual(a_t.device.type, "cpu", f"{key}.A must reside on CPU")
            self.assertEqual(b_t.device.type, "cpu", f"{key}.B must reside on CPU")

        seq_dir = os.path.join(self.tmpdir, "cpu_adapter_seq")
        e1 = write_saved_segment(seq_dir, index=1, box_id="b1", video=x_root)
        seg2 = nodes.SegmentPlan(
            sequence=nodes.SequenceRef("cpu_adapter_seq", seq_dir, 2, e1, None, None),
            context_frames=0,
            carried_ticks=0,
            frames=22,
            latent_size=(4, 4),
            carried_video=None,
            carried_audio=None,
            scene_lora_source={"status": "ready", "root_index": 0, "root_box": "b1", "source": e1},
        )
        returned_adapter, cache_path, was_cached = scene_lora.get_or_adapt_scene_lora(
            patcher, seg2, rank=4, steps=2, lr=5e-3, blocks="24-26"
        )
        self.assertFalse(was_cached)
        self.assertIs(returned_adapter, scene_lora.load_scene_lora(cache_path))
        for key, (a_t, b_t) in returned_adapter.layers.items():
            self.assertEqual(a_t.device.type, "cpu", f"returned {key}.A must reside on CPU")
            self.assertEqual(b_t.device.type, "cpu", f"returned {key}.B must reside on CPU")

    def test_patch_model_outer_sample_reuses_and_clears_device_cache_and_fallback_cleans_up(self):
        patcher = make_mock_patcher(num_layers=32, seed=71)
        dm = patcher.model.diffusion_model
        x_root = torch.randn((1, 24, 5, 4, 4), generator=torch.Generator("cpu").manual_seed(71))
        adapter = scene_lora.adapt_scene_lora(dm, x_root, rank=4, steps=2, lr=5e-3, blocks="24-26", seed=71)
        # Store FP16 CPU weights so attach_lora_hooks exercises the device_cache FP32 copy path on CPU.
        for k, (a_t, b_t) in list(adapter.layers.items()):
            adapter.layers[k] = (a_t.to(torch.float16), b_t.to(torch.float16))

        patched = scene_lora.patch_model_with_scene_lora(patcher, adapter, strength=0.85)
        # Re-patching replaces the OUTER_SAMPLE wrapper rather than stacking duplicates.
        patched = scene_lora.patch_model_with_scene_lora(patched, adapter, strength=0.85)
        outer_wrappers = pe.get_all_wrappers(pe.WrappersMP.OUTER_SAMPLE, patched.model_options, is_model_options=True)
        self.assertEqual(len(outer_wrappers), 1)
        outer_wrapper = outer_wrappers[0]

        captured_caches: list[dict] = []
        orig_attach = scene_lora.attach_lora_hooks

        def _spy_attach(*args, **kwargs):
            dc = kwargs.get("device_cache")
            if isinstance(dc, dict):
                captured_caches.append(dc)
            return orig_attach(*args, **kwargs)

        probe = torch.randn((1, 24, 2, 4, 4), generator=torch.Generator("cpu").manual_seed(72))

        with mock.patch.object(scene_lora, "attach_lora_hooks", side_effect=_spy_attach):
            # 1. Active OUTER_SAMPLE: device_cache persists across denoising steps, then clears on exit.
            step_tensor_ids: list[dict[tuple[str, str], tuple[int, int]]] = []

            def _multi_step_executor(*_args, **_kwargs):
                for _ in range(3):
                    _ = evaluate_patcher_video(patched, probe, sigma=0.5)
                    self.assertTrue(captured_caches)
                    dc = captured_caches[-1]
                    self.assertGreater(len(dc), 0, "device_cache must stay populated across steps inside OUTER_SAMPLE")
                    step_tensor_ids.append({k: (id(v[0]), id(v[1])) for k, v in dc.items()})
                return "sampled"

            res = outer_wrapper(_multi_step_executor)
            self.assertEqual(res, "sampled")
            self.assertEqual(step_tensor_ids[0], step_tensor_ids[1], "Weights must not re-upload on step 2")
            self.assertEqual(step_tensor_ids[1], step_tensor_ids[2], "Weights must not re-upload on step 3")
            self.assertEqual(len(captured_caches[-1]), 0, "device_cache must be empty after OUTER_SAMPLE finishes")

            # 2. Exception inside OUTER_SAMPLE still clears device_cache.
            def _failing_executor(*_args, **_kwargs):
                _ = evaluate_patcher_video(patched, probe, sigma=0.5)
                self.assertGreater(len(captured_caches[-1]), 0)
                raise RuntimeError("simulated sampler OOM")

            with self.assertRaisesRegex(RuntimeError, "simulated sampler OOM"):
                outer_wrapper(_failing_executor)
            self.assertEqual(len(captured_caches[-1]), 0, "device_cache must be empty after OUTER_SAMPLE raises")

            # 3. Direct forward call outside OUTER_SAMPLE via _unet_wrapper clears device_cache immediately.
            _ = evaluate_patcher_video(patched, probe, sigma=0.5)
            self.assertEqual(len(captured_caches[-1]), 0, "Direct _unet_wrapper call outside OUTER_SAMPLE must clear device_cache")

            # 4. Direct forward call outside OUTER_SAMPLE via _diffusion_wrapper clears device_cache on return & error.
            diff_wrappers = pe.get_all_wrappers(pe.WrappersMP.DIFFUSION_MODEL, patched.model_options, is_model_options=True)
            self.assertEqual(len(diff_wrappers), 1)
            diff_wrapper = diff_wrappers[0]

            def _direct_diff_exec(*_a, **_kw):
                return scene_lora.predict_video_velocity(dm, probe, 0.5)

            _ = diff_wrapper(_direct_diff_exec)
            self.assertEqual(len(captured_caches[-1]), 0, "Direct _diffusion_wrapper call must clear device_cache")

            def _failing_diff_exec(*_a, **_kw):
                _ = scene_lora.predict_video_velocity(dm, probe, 0.5)
                self.assertGreater(len(captured_caches[-1]), 0)
                raise RuntimeError("direct forward failure")

            with self.assertRaisesRegex(RuntimeError, "direct forward failure"):
                diff_wrapper(_failing_diff_exec)
            self.assertEqual(len(captured_caches[-1]), 0, "Failing direct _diffusion_wrapper call must clear device_cache")

    def test_get_or_adapt_passes_positive_memory_required_and_scales_with_ttt_config(self):
        import comfy.model_management as cmm

        patcher = make_mock_patcher(num_layers=50, seed=81)
        dm = patcher.model.diffusion_model

        est_base = scene_lora._estimate_ttt_memory_required(
            dm, blocks="24-28", targets="attn", rank=4, spatial_crop=16, max_tokens=2
        )
        est_bigger_crop = scene_lora._estimate_ttt_memory_required(
            dm, blocks="24-28", targets="attn", rank=4, spatial_crop=32, max_tokens=2
        )
        est_more_tokens = scene_lora._estimate_ttt_memory_required(
            dm, blocks="24-28", targets="attn", rank=4, spatial_crop=16, max_tokens=6
        )
        est_higher_rank = scene_lora._estimate_ttt_memory_required(
            dm, blocks="24-28", targets="attn", rank=12, spatial_crop=16, max_tokens=2
        )
        est_more_blocks = scene_lora._estimate_ttt_memory_required(
            dm, blocks="24-40", targets="attn", rank=4, spatial_crop=16, max_tokens=2
        )
        self.assertGreater(est_base, 0)
        self.assertGreater(est_bigger_crop, est_base)
        self.assertGreater(est_more_tokens, est_base)
        self.assertGreater(est_higher_rank, est_base)
        self.assertGreater(est_more_blocks, est_base)

        seq_dir = os.path.join(self.tmpdir, "vram_budget_seq")
        x_root = torch.randn((1, 24, 5, 4, 4), generator=torch.Generator("cpu").manual_seed(82))
        e1 = write_saved_segment(seq_dir, index=1, box_id="b1", video=x_root)
        seg2 = nodes.SegmentPlan(
            sequence=nodes.SequenceRef("vram_budget_seq", seq_dir, 2, e1, None, None),
            context_frames=0,
            carried_ticks=0,
            frames=22,
            latent_size=(4, 4),
            carried_video=None,
            carried_audio=None,
            scene_lora_source={"status": "ready", "root_index": 0, "root_box": "b1", "source": e1},
        )
        fake_adapter = scene_lora.adapt_scene_lora(dm, x_root, rank=4, steps=1, lr=5e-3, blocks="24-28", seed=82)
        expected_mem = scene_lora._estimate_ttt_memory_required(
            dm, blocks="24-28", targets="attn", rank=4, spatial_crop=24, max_tokens=5
        )
        patcher.load_device = torch.device("cuda", 0)
        with mock.patch.object(cmm, "load_models_gpu") as spy_load, \
                mock.patch.object(cmm, "soft_empty_cache"), \
                mock.patch.object(scene_lora, "adapt_scene_lora", return_value=fake_adapter):
            _, _, was_cached = scene_lora.get_or_adapt_scene_lora(
                patcher, seg2, rank=4, steps=1, lr=5e-3, blocks="24-28", spatial_crop=24, max_tokens=5
            )
        self.assertFalse(was_cached)
        spy_load.assert_called_once_with([patcher], memory_required=expected_mem)
        self.assertGreater(spy_load.call_args.kwargs["memory_required"], 0)

    def test_ttt_autograd_context_chunks_mlp_differentiably_without_disabling_mlp_chunk_tokens(self):
        import comfy.ops

        orig_chunk_tokens = mm_model.MLP_CHUNK_TOKENS
        orig_mlp_forward = mm_model.MLP.forward
        orig_ss = mm_model._mod_scale_shift
        orig_mg = mm_model._mod_gate
        self.addCleanup(setattr, mm_model, "MLP_CHUNK_TOKENS", orig_chunk_tokens)
        mm_model.MLP_CHUNK_TOKENS = 4

        torch.manual_seed(91)
        mlp = mm_model.MLP(hidden=16, ffn=32, dtype=torch.float32, device="cpu", operations=comfy.ops.manual_cast)
        with torch.no_grad():
            gen_w = torch.Generator("cpu").manual_seed(91)
            for p in mlp.parameters():
                p.copy_(torch.randn(p.shape, generator=gen_w, dtype=torch.float32) * (1.0 / (p.shape[-1] ** 0.5)))
        x_base = torch.randn((10, 16), dtype=torch.float32)

        # Reference unchunked forward + backward outside _ttt_autograd_context
        x_ref = x_base.clone().detach().requires_grad_(True)
        y_ref = orig_mlp_forward(mlp, x_ref)
        y_ref.pow(2).mean().backward()
        ref_grad = x_ref.grad.detach().clone()

        chunk_calls = [0]

        def _counting_orig_mlp(mlp_self, x_in):
            chunk_calls[0] += 1
            return orig_mlp_forward(mlp_self, x_in)

        with mock.patch.object(mm_model.MLP, "forward", _counting_orig_mlp):
            with scene_lora._ttt_autograd_context():
                # Must NOT disable MLP_CHUNK_TOKENS with 1 << 30
                self.assertEqual(mm_model.MLP_CHUNK_TOKENS, 4)
                x_chunked = x_base.clone().detach().requires_grad_(True)
                y_chunked = mlp(x_chunked)
                y_chunked.pow(2).mean().backward()
                self.assertTrue(torch.allclose(y_chunked, y_ref, atol=1e-5))
                self.assertTrue(torch.allclose(x_chunked.grad, ref_grad, atol=1e-5))
                # 10 tokens split by chunk_limit=4 -> 3 chunks (4, 4, 2)
                self.assertEqual(chunk_calls[0], 3)

            # Original state restored after normal exit
            self.assertIs(mm_model.MLP.forward, _counting_orig_mlp)

        self.assertIs(mm_model.MLP.forward, orig_mlp_forward)
        self.assertIs(mm_model._mod_scale_shift, orig_ss)
        self.assertIs(mm_model._mod_gate, orig_mg)
        self.assertEqual(mm_model.MLP_CHUNK_TOKENS, 4)

        # Also verify restoration when an exception is raised inside _ttt_autograd_context
        with self.assertRaisesRegex(RuntimeError, "abort ttt"):
            with scene_lora._ttt_autograd_context():
                self.assertEqual(mm_model.MLP_CHUNK_TOKENS, 4)
                raise RuntimeError("abort ttt")
        self.assertIs(mm_model.MLP.forward, orig_mlp_forward)
        self.assertIs(mm_model._mod_scale_shift, orig_ss)
        self.assertIs(mm_model._mod_gate, orig_mg)
        self.assertEqual(mm_model.MLP_CHUNK_TOKENS, 4)

    def test_archived_take_same_stem_uses_archived_metadata_for_layer_patch_and_adapt(self):
        """Archived take sharing a seg_NNNN stem with an active take must resolve and adapt using archived metadata."""
        import datetime

        with tempfile.TemporaryDirectory() as tmp:
            seq_dir = os.path.join(tmp, "archived_same_stem")
            os.makedirs(seq_dir, exist_ok=True)

            # Archived take: context_frames=22 (7 tokens -> Phase 0 aligned to tok 10), frames=56 (17 tokens), played=34.
            v_archived = torch.full((1, 24, 17, 4, 4), 3.25, dtype=torch.float32)
            a_archived = torch.zeros(1, 32, 2, 94, dtype=torch.float32)
            t_archived = "2026-12-30T01:00:00"
            e_archived = {
                "index": 1,
                "stem": store.stem(1),
                "frames": 56,
                "context_frames": 22,
                "played": 34,
                "carried_audio": False,
                "latent_width": 64,
                "latent_height": 64,
                "created": t_archived,
                "timeline": {"box": "b1", "layout": "layout_archived"},
            }
            store.save_segment(seq_dir, e_archived, v_archived, a_archived, None)
            now = datetime.datetime(2026, 12, 30, 1, 1, 0)
            rel_archived = store.move_take(seq_dir, store.stem(1), now)
            archived_dir = os.path.join(seq_dir, rel_archived)

            # Active take on the exact same seg_0001 stem with different context_frames/frames/played.
            v_active = torch.full((1, 24, 7, 4, 4), -9.5, dtype=torch.float32)
            a_active = torch.zeros(1, 32, 2, 37, dtype=torch.float32)
            t_active = "2026-12-30T02:00:00"
            e_active = {
                "index": 1,
                "stem": store.stem(1),
                "frames": 22,
                "context_frames": 0,
                "played": 22,
                "carried_audio": False,
                "latent_width": 64,
                "latent_height": 64,
                "created": t_active,
                "timeline": {"box": "b1", "layout": "layout_active"},
            }
            store.save_segment(seq_dir, e_active, v_active, a_active, None)
            manifest = {
                "version": 1,
                "name": "archived_same_stem",
                "segments": [e_active],
                "takes": [{"index": 1, "archived": now.isoformat(timespec="seconds"), "folder": rel_archived}],
            }
            store.write_manifest(seq_dir, manifest)

            tl_pinned = timeline.parse(json.dumps({
                "version": 1,
                "requires": ["clip-edits-1"],
                "prompt": "",
                "boxes": [{"id": "b1", "frames": 22, "prompt": "hero", "seed": 1, "cut": True, "source_take": t_archived}],
            }))
            layer_info = scene_lora.layer_source_info(
                tl_pinned, 0, {1: e_active}, folder=seq_dir, manifest=manifest
            )
            self.assertEqual(layer_info["status"], "ready")
            self.assertEqual(os.path.realpath(layer_info["source_dir"]), os.path.realpath(archived_dir))
            self.assertEqual(layer_info["source"]["created"], t_archived)

            patch_info = scene_lora.patch_source_info(
                tl_pinned, 0, {1: e_active}, e_archived, base_dir=archived_dir, folder=seq_dir, manifest=manifest
            )
            self.assertEqual(patch_info["status"], "ready")
            self.assertEqual(os.path.realpath(patch_info["source_dir"]), os.path.realpath(archived_dir))

            def _make_seg(folder: str, index: int, src: dict):
                return nodes.SegmentPlan(
                    sequence=nodes.SequenceRef(os.path.basename(folder), folder, index, None, None, None),
                    context_frames=0,
                    carried_ticks=0,
                    frames=22,
                    latent_size=(4, 4),
                    carried_video=None,
                    carried_audio=None,
                    scene_lora_source=src,
                )

            expected_stamp = store.latent_stamp(archived_dir, e_archived)
            for info in (layer_info, patch_info):
                seg = _make_seg(seq_dir, index=1, src=info)
                cur_entry, cur_stamp, cur_src_dir, cur_root_id = scene_lora._resolve_root_entry(seg)
                self.assertEqual(os.path.realpath(cur_src_dir), os.path.realpath(archived_dir))
                self.assertEqual(cur_entry["created"], t_archived)
                self.assertEqual(cur_entry["context_frames"], 22)
                self.assertEqual(cur_entry["played"], 34)
                self.assertEqual(cur_stamp, expected_stamp)
                self.assertEqual(cur_root_id, "b1")

            # Verify get_or_adapt_scene_lora slices the archived tensor using archived context_frames/played
            # and writes archived metadata into the cached adapter.
            patcher = make_mock_patcher()
            seg_adapt = _make_seg(seq_dir, index=1, src=patch_info)
            captured = {}

            def _fake_adapt(model_in, x_root, **kwargs):
                from collections import OrderedDict

                meta = copy.deepcopy(kwargs.get("metadata") or {})
                captured["x_root"] = x_root.detach().clone()
                captured["root_meta"] = meta
                return scene_lora.SceneLoRAAdapter(
                    layers=OrderedDict(
                        [("blocks.24.attn.out_proj", (torch.zeros((4, 32)), torch.zeros((32, 4))))]
                    ),
                    rank=4,
                    alpha=4.0,
                    metadata=meta,
                )

            with mock.patch.object(scene_lora, "adapt_scene_lora", side_effect=_fake_adapt):
                adapter, cache_path, was_cached = scene_lora.get_or_adapt_scene_lora(
                    patcher, seg_adapt, rank=4, steps=1, lr=5e-3, blocks="24-24", spatial_crop=24, max_tokens=5
                )

            self.assertFalse(was_cached)
            self.assertTrue(os.path.isfile(cache_path))
            # context_frames=22 -> anc_start=7 aligned to Phase 0 = 10, end_tok=17 -> 7 tokens from v_archived (3.25)
            self.assertEqual(tuple(captured["x_root"].shape), (1, 24, 7, 4, 4))
            self.assertTrue(torch.allclose(captured["x_root"], torch.full_like(captured["x_root"], 3.25)))
            self.assertEqual(captured["root_meta"]["root_created"], t_archived)
            self.assertEqual(captured["root_meta"]["source_stamp"], list(expected_stamp))
            self.assertEqual(adapter.metadata.get("root_created"), t_archived)

    def test_source_info_and_layer_source_info_resolve_pinned_and_frozen_before_active_and_reuse_manifest(self):
        """source_info, layer_source_info, and patch_source_info must prefer pinned/frozen takes over active entries."""
        import datetime

        with tempfile.TemporaryDirectory() as tmp:
            seq_dir = os.path.join(tmp, "pinned_frozen_seq")
            os.makedirs(seq_dir, exist_ok=True)
            v0 = torch.randn(1, 24, 7, 4, 4, dtype=torch.float32)
            a0 = torch.randn(1, 32, 2, 16, dtype=torch.float32)
            t_old = "2026-12-30T03:00:00"
            t_active = "2026-12-30T03:05:00"
            e_old = {
                "index": 1,
                "stem": store.stem(1),
                "frames": 22,
                "context_frames": 0,
                "carried_audio": False,
                "latent_width": 64,
                "latent_height": 64,
                "created": t_old,
                "timeline": {"box": "b1", "layout": "l_old"},
            }
            store.save_segment(seq_dir, e_old, v0, a0, None)
            now = datetime.datetime(2026, 12, 30, 3, 1, 0)
            rel_old = store.move_take(seq_dir, store.stem(1), now)
            archived_dir = os.path.join(seq_dir, rel_old)

            e_active = {
                "index": 1,
                "stem": store.stem(1),
                "frames": 22,
                "context_frames": 0,
                "carried_audio": False,
                "latent_width": 64,
                "latent_height": 64,
                "created": t_active,
                "timeline": {"box": "b1", "layout": "l_active"},
            }
            store.save_segment(seq_dir, e_active, v0, a0, None)
            entries = {1: e_active}
            manifest = {
                "version": 1,
                "name": "pinned_frozen_seq",
                "segments": [e_active],
                "takes": [{"index": 1, "archived": now.isoformat(timespec="seconds"), "folder": rel_old}],
            }
            store.write_manifest(seq_dir, manifest)

            tl_pinned = timeline.parse(json.dumps({
                "version": 1,
                "requires": ["clip-edits-1"],
                "prompt": "",
                "boxes": [
                    {"id": "b1", "frames": 22, "prompt": "hero", "seed": 1, "cut": True, "source_take": t_old},
                    {"id": "b2", "frames": 17, "prompt": "cont", "seed": 2, "cut": False},
                ],
            }))
            tl_frozen = timeline.parse(json.dumps({
                "version": 1,
                "requires": ["clip-edits-1"],
                "prompt": "",
                "boxes": [
                    {
                        "id": "b1",
                        "frames": 22,
                        "prompt": "hero",
                        "seed": 1,
                        "cut": True,
                        "freeze": {"source_take": t_old, "source_frame": 5},
                    },
                    {"id": "b2", "frames": 17, "prompt": "cont", "seed": 2, "cut": False},
                ],
            }))

            with mock.patch.object(store, "load_manifest", side_effect=AssertionError("should reuse manifest")):
                pin_src = scene_lora.source_info(
                    tl_pinned, 1, entries, is_done=lambda i, e: False, folder=seq_dir, manifest=manifest
                )
                pin_layer = scene_lora.layer_source_info(
                    tl_pinned, 0, entries, folder=seq_dir, manifest=manifest
                )
                pin_patch = scene_lora.patch_source_info(
                    tl_pinned, 1, entries, e_active, folder=seq_dir, manifest=manifest
                )
                frz_src = scene_lora.source_info(
                    tl_frozen, 1, entries, is_done=lambda i, e: False, folder=seq_dir, manifest=manifest
                )
                frz_layer = scene_lora.layer_source_info(
                    tl_frozen, 0, entries, folder=seq_dir, manifest=manifest
                )

            for info in (pin_src, pin_layer, pin_patch, frz_src, frz_layer):
                self.assertEqual(info["status"], "ready")
                self.assertEqual(info["source"]["created"], t_old)
                self.assertEqual(os.path.realpath(info["source_dir"]), os.path.realpath(archived_dir))

    def test_resolve_root_entry_rejects_external_source_dir_resets_fallback_and_errors_on_stale_take(self):
        """_resolve_root_entry must reject external source_dir, reset src_dir on fallback, and error on stale takes."""
        with tempfile.TemporaryDirectory() as tmp:
            seq_dir = os.path.join(tmp, "verify_seq")
            ext_dir = os.path.join(tmp, "external_evil")
            os.makedirs(seq_dir, exist_ok=True)
            os.makedirs(ext_dir, exist_ok=True)

            v0 = torch.randn(1, 24, 7, 4, 4, dtype=torch.float32)
            a0 = torch.randn(1, 32, 2, 16, dtype=torch.float32)
            e_active = {
                "index": 1,
                "stem": store.stem(1),
                "frames": 22,
                "context_frames": 0,
                "carried_audio": False,
                "latent_width": 64,
                "latent_height": 64,
                "created": "2026-12-30T04:00:00",
                "timeline": {"box": "b1", "layout": "l_active"},
            }
            store.save_segment(seq_dir, e_active, v0, a0, None)
            store.write_manifest(seq_dir, {"version": 1, "name": "verify_seq", "segments": [e_active], "takes": []})

            def _make_seg(src: dict):
                return nodes.SegmentPlan(
                    sequence=nodes.SequenceRef("verify_seq", seq_dir, 2, None, None, None),
                    context_frames=0,
                    carried_ticks=0,
                    frames=22,
                    latent_size=(4, 4),
                    carried_video=None,
                    carried_audio=None,
                    scene_lora_source=src,
                )

            # 1. Forged external source_dir outside <folder>/takes must never be read.
            e_ext = dict(e_active, created="2026-12-30T04:59:00", timeline={"box": "b1", "layout": "l_ext"})
            store.save_segment(ext_dir, e_ext, v0, a0, None)
            seg_ext = _make_seg(
                {"status": "ready", "root_index": 0, "root_box": "b1", "source": e_ext, "source_dir": ext_dir}
            )
            with self.assertRaisesRegex(ValueError, "prepare the Timeline again"):
                scene_lora._resolve_root_entry(seg_ext)

            # 2. Stale take (identity changed between prepare and execute) raises ValueError.
            e_stale = dict(e_active, context_frames=22, frames=56)
            seg_stale = _make_seg({"status": "ready", "root_index": 0, "root_box": "b1", "source": e_stale})
            with self.assertRaisesRegex(ValueError, "prepare the Timeline again"):
                scene_lora._resolve_root_entry(seg_stale)

            # 3. Stale hinted_dir inside takes/ falls back to matching active manifest entry and resets src_dir to seq_dir.
            stale_hint = os.path.join(seq_dir, "takes", "seg_0001_moved")
            os.makedirs(stale_hint, exist_ok=True)
            seg_fallback = _make_seg(
                {
                    "status": "ready",
                    "root_index": 0,
                    "root_box": "b1",
                    "source": copy.deepcopy(e_active),
                    "source_dir": stale_hint,
                }
            )
            cur_entry, cur_stamp, cur_src_dir, cur_root_id = scene_lora._resolve_root_entry(seg_fallback)
            self.assertEqual(os.path.realpath(cur_src_dir), os.path.realpath(seq_dir))
            self.assertEqual(cur_entry["created"], e_active["created"])
            self.assertEqual(cur_stamp, store.latent_stamp(seq_dir, e_active))
            self.assertEqual(cur_root_id, "b1")

    def test_verify_current_take_rejects_traversed_stem_and_symlinked_take_dir_or_file(self):
        """verify_current_take must reject non-bare stems and symlinked take dirs or latent files."""
        from h3_continuity import take_resolution, takes

        with tempfile.TemporaryDirectory() as tmp:
            seq_dir = os.path.join(tmp, "confined_seq")
            takes_dir = os.path.join(seq_dir, "takes")
            valid_take_dir = os.path.join(takes_dir, "2026-12-30_05-00-00")
            ext_dir = os.path.join(tmp, "external_escape")
            os.makedirs(valid_take_dir, exist_ok=True)
            os.makedirs(ext_dir, exist_ok=True)

            v0 = torch.randn(1, 24, 7, 4, 4, dtype=torch.float32)
            a0 = torch.randn(1, 32, 2, 16, dtype=torch.float32)
            e_ext = {
                "index": 1,
                "stem": store.stem(1),
                "frames": 22,
                "context_frames": 0,
                "carried_audio": False,
                "latent_width": 64,
                "latent_height": 64,
                "created": "2026-12-30T05:00:00",
                "timeline": {"box": "b1", "layout": "l_ext"},
            }
            store.save_segment(ext_dir, e_ext, v0, a0, None)
            store.write_manifest(seq_dir, {"version": 1, "name": "confined_seq", "segments": [], "takes": []})

            # 1. Crafted non-bare stems (traversal, absolute, drive-anchored, NUL, dots) must be rejected
            #    before takes.read_entry is ever called.
            bad_stems = [
                "../../../external_escape/seg_0001",
                r"..\..\..\external_escape\seg_0001",
                os.path.join(ext_dir, "seg_0001"),
                "C:seg_0001",
                "seg_0001\x00evil",
                ".",
                "..",
                "",
            ]
            with mock.patch.object(takes, "read_entry", side_effect=AssertionError("read_entry must not be called")):
                for bad_stem in bad_stems:
                    with self.subTest(bad_stem=bad_stem):
                        crafted = dict(e_ext, stem=bad_stem)
                        self.assertIsNone(take_resolution.confined_latent_path(seq_dir, valid_take_dir, crafted))
                        self.assertIsNone(
                            take_resolution.verify_current_take(seq_dir, crafted, hinted_dir=valid_take_dir)
                        )

            # 2. Symlinked .safetensors file inside takes/ or seq_dir AND symlinked takes/<dir> must be rejected
            #    across both hinted_dir and takes.saved_takes fallback.
            symlink_take_dir = os.path.join(takes_dir, "2026-12-30_05-00-01_linked_dir")
            symlink_take_file = os.path.join(valid_take_dir, "seg_0001.safetensors")
            symlink_active_file = os.path.join(seq_dir, "seg_0001.safetensors")
            ext_latent = store._latent_path(ext_dir, e_ext)
            try:
                os.symlink(ext_dir, symlink_take_dir, target_is_directory=True)
                os.symlink(ext_latent, symlink_take_file)
                os.symlink(ext_latent, symlink_active_file)
                has_symlinks = True
            except (OSError, NotImplementedError):
                has_symlinks = False

            if has_symlinks:
                # Symlinked take dir rejected via hinted_dir AND via saved_takes fallback
                self.assertIsNone(
                    take_resolution.verify_current_take(seq_dir, e_ext, hinted_dir=symlink_take_dir)
                )
                # Symlinked .safetensors inside valid_take_dir rejected via hinted_dir AND saved_takes fallback
                self.assertIsNone(
                    take_resolution.verify_current_take(seq_dir, e_ext, hinted_dir=valid_take_dir)
                )
                # Symlinked .safetensors in active seq_dir rejected even when manifest lists e_ext
                manifest_with_symlink = {
                    "version": 1,
                    "name": "confined_seq",
                    "segments": [e_ext],
                    "takes": [],
                }
                self.assertIsNone(
                    take_resolution.verify_current_take(seq_dir, e_ext, manifest=manifest_with_symlink)
                )

                # _resolve_root_entry surfaces the rejection cleanly as ValueError
                seg = nodes.SegmentPlan(
                    sequence=nodes.SequenceRef("confined_seq", seq_dir, 2, None, None, None),
                    context_frames=0,
                    carried_ticks=0,
                    frames=22,
                    latent_size=(4, 4),
                    carried_video=None,
                    carried_audio=None,
                    scene_lora_source={
                        "status": "ready",
                        "root_index": 0,
                        "root_box": "b1",
                        "source": e_ext,
                        "source_dir": symlink_take_dir,
                    },
                )
                with self.assertRaisesRegex(ValueError, "prepare the Timeline again"):
                    scene_lora._resolve_root_entry(seg)

    def test_missing_and_imported_pinned_source_take_skip_without_active_fallback(self):
        """Missing or imported pinned source_take must skip and never fall back to active manifest entries."""
        with tempfile.TemporaryDirectory() as tmp:
            seq_dir = os.path.join(tmp, "pinned_edge_seq")
            os.makedirs(seq_dir, exist_ok=True)
            v0 = torch.randn(1, 24, 7, 4, 4, dtype=torch.float32)
            a0 = torch.randn(1, 32, 2, 16, dtype=torch.float32)

            e_active = {
                "index": 1,
                "stem": store.stem(1),
                "frames": 22,
                "context_frames": 0,
                "carried_audio": False,
                "latent_width": 64,
                "latent_height": 64,
                "created": "2026-12-30T06:00:00",
                "timeline": {"box": "b1", "layout": "l_active"},
            }
            store.save_segment(seq_dir, e_active, v0, a0, None)

            # Archived take marked imported (no native H3 latents)
            t_imported = "2026-12-30T05:30:00"
            rel_imp = "takes/2026-12-30_05-30-00"
            imp_dir = os.path.join(seq_dir, rel_imp)
            e_imported = {
                "index": 1,
                "stem": store.stem(1),
                "frames": 22,
                "context_frames": 0,
                "carried_audio": False,
                "latent_width": 64,
                "latent_height": 64,
                "created": t_imported,
                "imported": True,
                "has_latents": False,
                "timeline": {"box": "b1", "layout": "l_imp", "imported": True},
            }
            store.save_segment(imp_dir, e_imported, v0, a0, None)

            entries = {1: e_active}
            manifest = {
                "version": 1,
                "name": "pinned_edge_seq",
                "segments": [e_active],
                "takes": [{"index": 1, "archived": "2026-12-30T05:31:00", "folder": rel_imp}],
            }
            store.write_manifest(seq_dir, manifest)

            # 1. Missing pinned source_take: must return status='skip' and never fall back to e_active
            tl_missing = timeline.parse(json.dumps({
                "version": 1,
                "requires": ["clip-edits-1"],
                "prompt": "",
                "boxes": [
                    {"id": "b1", "frames": 22, "prompt": "hero", "seed": 1, "cut": True, "source_take": "2026-12-30T01:00:00"},
                    {"id": "b2", "frames": 17, "prompt": "cont", "seed": 2, "cut": False},
                ],
            }))
            src_missing = scene_lora.source_info(
                tl_missing, 1, entries, is_done=lambda i, e: True, folder=seq_dir, manifest=manifest
            )
            layer_missing = scene_lora.layer_source_info(
                tl_missing, 0, entries, is_done=lambda i, e: True, folder=seq_dir, manifest=manifest
            )
            self.assertEqual(src_missing["status"], "skip")
            self.assertEqual(layer_missing["status"], "skip")

            # 2. Imported pinned source_take: must return status='skip' with Imported reason
            tl_imported = timeline.parse(json.dumps({
                "version": 1,
                "requires": ["clip-edits-1"],
                "prompt": "",
                "boxes": [
                    {"id": "b1", "frames": 22, "prompt": "hero", "seed": 1, "cut": True, "source_take": t_imported},
                    {"id": "b2", "frames": 17, "prompt": "cont", "seed": 2, "cut": False},
                ],
            }))
            src_imp = scene_lora.source_info(
                tl_imported, 1, entries, is_done=lambda i, e: True, folder=seq_dir, manifest=manifest
            )
            layer_imp = scene_lora.layer_source_info(
                tl_imported, 0, entries, is_done=lambda i, e: True, folder=seq_dir, manifest=manifest
            )
            self.assertEqual(src_imp["status"], "skip")
            self.assertIn("Imported", src_imp["reason"])
            self.assertEqual(layer_imp["status"], "skip")
            self.assertIn("Imported", layer_imp["reason"])

    def test_get_or_adapt_propagates_load_models_gpu_interrupt_and_oom_and_calls_soft_empty_cache(self):
        import comfy.model_management as cmm

        for label, exc_factory in (
            ("interrupt", lambda: cmm.InterruptProcessingException()),
            ("oom", lambda: torch.cuda.OutOfMemoryError("simulated CUDA OOM")),
        ):
            with self.subTest(case=label):
                patcher = make_mock_patcher(num_layers=50, seed=92)
                seq_dir = os.path.join(self.tmpdir, f"load_fail_{label}")
                x_root = torch.randn((1, 24, 5, 4, 4), generator=torch.Generator("cpu").manual_seed(92))
                e1 = write_saved_segment(seq_dir, index=1, box_id="b1", video=x_root)
                seg2 = nodes.SegmentPlan(
                    sequence=nodes.SequenceRef(f"load_fail_{label}", seq_dir, 2, e1, None, None),
                    context_frames=0,
                    carried_ticks=0,
                    frames=22,
                    latent_size=(4, 4),
                    carried_video=None,
                    carried_audio=None,
                    scene_lora_source={"status": "ready", "root_index": 0, "root_box": "b1", "source": e1},
                )
                patcher.load_device = torch.device("cuda", 0)
                expected_exc = type(exc_factory())
                with (
                    mock.patch.object(cmm, "load_models_gpu", side_effect=exc_factory()),
                    mock.patch.object(cmm, "soft_empty_cache") as spy_empty,
                    mock.patch.object(scene_lora, "adapt_scene_lora") as spy_adapt,
                ):
                    with self.assertRaises(expected_exc):
                        scene_lora.get_or_adapt_scene_lora(
                            patcher, seg2, rank=4, steps=1, lr=5e-3, blocks="24-28", spatial_crop=24, max_tokens=5
                        )
                spy_adapt.assert_not_called()
                spy_empty.assert_called_once()
                self.assertFalse(os.path.exists(os.path.join(seq_dir, scene_lora.ANCHORS_DIR)))

    def test_interrupt_stops_adapt_and_feature_ttt_early_while_cleaning_hooks_and_requires_grad(self):
        import comfy.model_management as cmm

        x_root = torch.randn((1, 24, 5, 4, 4), generator=torch.Generator("cpu").manual_seed(93))

        # 1. Autograd path (`adapt_scene_lora`)
        patcher_ag = make_mock_patcher(num_layers=50, seed=93)
        dm_ag = patcher_ag.model.diffusion_model
        orig_grad_flags = [p.requires_grad for p in dm_ag.parameters()]
        self.assertTrue(any(orig_grad_flags))

        ag_forwards = [0]
        orig_ag_forward = dm_ag.forward

        def counting_ag_forward(*args, **kwargs):
            ag_forwards[0] += 1
            return orig_ag_forward(*args, **kwargs)

        def throw_after_first_ag():
            if ag_forwards[0] >= 1:
                raise cmm.InterruptProcessingException()

        with (
            mock.patch.object(dm_ag, "forward", side_effect=counting_ag_forward),
            mock.patch.object(cmm, "throw_exception_if_processing_interrupted", side_effect=throw_after_first_ag),
        ):
            with self.assertRaises(cmm.InterruptProcessingException):
                scene_lora.adapt_scene_lora(
                    dm_ag, x_root, rank=4, steps=4, lr=5e-3, blocks="24-25", num_strata=2, seed=93
                )

        self.assertEqual(ag_forwards[0], 1)
        for mod in dm_ag.modules():
            self.assertEqual(len(mod._forward_hooks), 0)
        self.assertEqual([p.requires_grad for p in dm_ag.parameters()], orig_grad_flags)

        # 2. Feature-TTT path (`_adapt_scene_lora_feature_ttt`)
        patcher_ft = make_mock_patcher(num_layers=50, seed=94)
        dm_ft = patcher_ft.model.diffusion_model
        resolved = scene_lora.resolve_target_modules(dm_ft, "24-25", "attn")
        probes = scene_lora._build_stratified_probes(
            x_root,
            patch_size=tuple(dm_ft.patch_size),
            sigma_range=(0.25, 0.75),
            num_strata=2,
            max_tokens=2,
            spatial_crop=4,
            seed=94,
            device=torch.device("cpu"),
        )
        ctx = scene_lora._build_default_context(dm_ft, torch.device("cpu"), torch.float32)

        ft_forwards = [0]
        orig_ft_forward = dm_ft.forward

        def counting_ft_forward(*args, **kwargs):
            ft_forwards[0] += 1
            return orig_ft_forward(*args, **kwargs)

        def throw_after_first_ft():
            if ft_forwards[0] >= 1:
                raise cmm.InterruptProcessingException()

        with (
            mock.patch.object(dm_ft, "forward", side_effect=counting_ft_forward),
            mock.patch.object(cmm, "throw_exception_if_processing_interrupted", side_effect=throw_after_first_ft),
        ):
            with self.assertRaises(cmm.InterruptProcessingException):
                scene_lora._adapt_scene_lora_feature_ttt(
                    dm_ft,
                    resolved,
                    probes,
                    rank=4,
                    eff_alpha=4.0,
                    steps=4,
                    lr=5e-3,
                    weight_decay=1e-3,
                    seed=94,
                    device=torch.device("cpu"),
                    ctx_tensor=ctx,
                    ttt_topts={},
                )

        self.assertEqual(ft_forwards[0], 1)
        for mod in dm_ft.modules():
            self.assertEqual(len(mod._forward_hooks), 0)


if __name__ == "__main__":
    unittest.main()
