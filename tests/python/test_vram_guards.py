"""Offline unit tests verifying DynamicVRAM pause_malloc_graph guards across all DiT hooks.

Runs with real ``torch`` without requiring a live ComfyUI runtime (installs lightweight
``comfy`` stubs only when ``comfy`` is not already importable, and cleans them up).
"""

from __future__ import annotations

from contextlib import ExitStack, contextmanager, nullcontext
import copy
import sys
import types
import unittest
from unittest import mock

import torch


def _make_fake_comfy_modules() -> dict[str, types.ModuleType]:
    """Build minimal in-memory ``comfy.*`` modules so protection/hook modules run offline."""

    class _NestedTensor:
        is_nested = True

        def __init__(self, tensors):
            self.tensors = tuple(tensors)

    class _WrappersMP:
        DIFFUSION_MODEL = "diffusion_model"
        OUTER_SAMPLE = "outer_sample"
        SAMPLER_SAMPLE = "sampler_sample"
        PREPARE_SAMPLING = "prepare_sampling"

    def _add_wrapper_with_key(wrapper_type, key, wrapper_fn, options, is_model_options=False):
        target = options.setdefault("transformer_options", {}) if is_model_options else options
        wrappers = target.setdefault("wrappers", {})
        wrappers.setdefault(wrapper_type, {}).setdefault(key, []).append(wrapper_fn)

    def _pack_latents(tensors):
        shapes = [tuple(t.shape) for t in tensors]
        flat = torch.cat([t.reshape(t.shape[0], -1) for t in tensors], dim=1)
        return flat, shapes

    def _unpack_latents(packed, shapes):
        out = []
        offset = 0
        for s in shapes:
            size = 1
            for d in s[1:]:
                size *= int(d)
            out.append(packed[:, offset : offset + size].reshape(s))
            offset += size
        return out

    def _prepare_mask(mask, shape, device):
        return mask.to(device=device)

    comfy_mod = types.ModuleType("comfy")
    comfy_mod.__path__ = []  # type: ignore[attr-defined]
    nested_mod = types.ModuleType("comfy.nested_tensor")
    nested_mod.NestedTensor = _NestedTensor  # type: ignore[attr-defined]
    pe_mod = types.ModuleType("comfy.patcher_extension")
    pe_mod.WrappersMP = _WrappersMP  # type: ignore[attr-defined]
    pe_mod.add_wrapper_with_key = _add_wrapper_with_key  # type: ignore[attr-defined]
    utils_mod = types.ModuleType("comfy.utils")
    utils_mod.pack_latents = _pack_latents  # type: ignore[attr-defined]
    utils_mod.unpack_latents = _unpack_latents  # type: ignore[attr-defined]
    sh_mod = types.ModuleType("comfy.sampler_helpers")
    sh_mod.prepare_mask = _prepare_mask  # type: ignore[attr-defined]

    mb_mod = types.ModuleType("comfy.model_base")

    class _MiniMaxH3(torch.nn.Module):
        pass

    class _MiniMaxH3Image(torch.nn.Module):
        pass

    mb_mod.MiniMaxH3 = _MiniMaxH3  # type: ignore[attr-defined]
    mb_mod.MiniMaxH3Image = _MiniMaxH3Image  # type: ignore[attr-defined]
    comfy_mod.model_base = mb_mod  # type: ignore[attr-defined]

    comfy_mod.nested_tensor = nested_mod  # type: ignore[attr-defined]
    comfy_mod.patcher_extension = pe_mod  # type: ignore[attr-defined]
    comfy_mod.utils = utils_mod  # type: ignore[attr-defined]
    comfy_mod.sampler_helpers = sh_mod  # type: ignore[attr-defined]

    folder_paths_mod = types.ModuleType("folder_paths")
    folder_paths_mod.get_output_directory = lambda: "/tmp"  # type: ignore[attr-defined]
    folder_paths_mod.get_temp_directory = lambda: "/tmp"  # type: ignore[attr-defined]
    folder_paths_mod.get_input_directory = lambda: "/tmp"  # type: ignore[attr-defined]
    folder_paths_mod.get_folder_paths = lambda *a, **k: []  # type: ignore[attr-defined]
    folder_paths_mod.models_dir = "/tmp"  # type: ignore[attr-defined]

    class _StubIO:
        class ComfyNode:
            pass

        def __getattr__(self, _name):
            return lambda *a, **k: types.SimpleNamespace(Input=lambda *ia, **ik: None, Output=lambda *oa, **ok: None)

    comfy_api_mod = types.ModuleType("comfy_api")
    comfy_api_mod.__path__ = []  # type: ignore[attr-defined]
    comfy_api_latest_mod = types.ModuleType("comfy_api.latest")
    comfy_api_latest_mod.__path__ = []  # type: ignore[attr-defined]
    comfy_api_latest_mod.io = _StubIO()  # type: ignore[attr-defined]
    comfy_api_latest_mod.ui = types.SimpleNamespace()  # type: ignore[attr-defined]
    comfy_api_mod.latest = comfy_api_latest_mod  # type: ignore[attr-defined]

    comfy_exec_mod = types.ModuleType("comfy_execution")
    comfy_exec_mod.__path__ = []  # type: ignore[attr-defined]
    graph_utils_mod = types.ModuleType("comfy_execution.graph_utils")
    graph_utils_mod.ExecutionBlocker = lambda *a, **k: None  # type: ignore[attr-defined]
    graph_utils_mod.is_link = lambda v: isinstance(v, list) and len(v) == 2  # type: ignore[attr-defined]
    comfy_exec_mod.graph_utils = graph_utils_mod  # type: ignore[attr-defined]

    comfy_extras_mod = types.ModuleType("comfy_extras")
    comfy_extras_mod.__path__ = []  # type: ignore[attr-defined]
    nodes_audio_mod = types.ModuleType("comfy_extras.nodes_audio")
    nodes_audio_mod.load = lambda *a, **k: (torch.zeros(1, 1), 24000)  # type: ignore[attr-defined]
    comfy_extras_mod.nodes_audio = nodes_audio_mod  # type: ignore[attr-defined]

    comfy_api_input_mod = types.ModuleType("comfy_api.input_impl")
    comfy_api_input_mod.VideoFromComponents = lambda *a, **k: None  # type: ignore[attr-defined]
    comfy_api_input_mod.VideoFromFile = lambda *a, **k: None  # type: ignore[attr-defined]
    comfy_api_mod.input_impl = comfy_api_input_mod  # type: ignore[attr-defined]

    comfy_api_types_mod = types.ModuleType("comfy_api.util")
    comfy_api_types_mod.VideoComponents = lambda *a, **k: None  # type: ignore[attr-defined]
    comfy_api_types_mod.VideoCodec = types.SimpleNamespace(AUTO="auto", H264="h264")  # type: ignore[attr-defined]
    comfy_api_types_mod.VideoContainer = types.SimpleNamespace(MP4="mp4")  # type: ignore[attr-defined]
    comfy_api_mod.util = comfy_api_types_mod  # type: ignore[attr-defined]

    stubs: dict[str, types.ModuleType] = {
        "comfy": comfy_mod,
        "comfy.model_base": mb_mod,
        "comfy.nested_tensor": nested_mod,
        "comfy.patcher_extension": pe_mod,
        "comfy.utils": utils_mod,
        "comfy.sampler_helpers": sh_mod,
        "folder_paths": folder_paths_mod,
        "comfy_api": comfy_api_mod,
        "comfy_api.latest": comfy_api_latest_mod,
        "comfy_api.input_impl": comfy_api_input_mod,
        "comfy_api.util": comfy_api_types_mod,
        "comfy_execution": comfy_exec_mod,
        "comfy_execution.graph_utils": graph_utils_mod,
        "comfy_extras": comfy_extras_mod,
        "comfy_extras.nodes_audio": nodes_audio_mod,
    }
    if "av" not in sys.modules:
        try:
            import av  # noqa: F401
        except Exception:
            av_mod = types.ModuleType("av")
            av_mod.open = lambda *a, **k: None  # type: ignore[attr-defined]
            stubs["av"] = av_mod
    return stubs


@contextmanager
def _patch_model_prefetch(fake_mod):
    with ExitStack() as stack:
        comfy_pkg = sys.modules.get("comfy")
        if comfy_pkg is not None:
            stack.enter_context(mock.patch.dict(sys.modules, {"comfy.model_prefetch": fake_mod}))
            if fake_mod is None:
                if hasattr(comfy_pkg, "model_prefetch"):
                    stack.enter_context(mock.patch.object(comfy_pkg, "model_prefetch", None))
            else:
                stack.enter_context(mock.patch.object(comfy_pkg, "model_prefetch", fake_mod, create=True))
        elif fake_mod is None:
            stack.enter_context(mock.patch.dict(sys.modules, {"comfy.model_prefetch": None}))
        else:
            fake_comfy = types.SimpleNamespace(model_prefetch=fake_mod)
            stack.enter_context(
                mock.patch.dict(sys.modules, {"comfy": fake_comfy, "comfy.model_prefetch": fake_mod})
            )
        yield


class _FakePackedLayout:
    """Minimal PackedLayout compatible with protection._damp_context_tokens_hf and SubspaceDriftDamper."""

    def __init__(self, text_tokens: int, video_t: int, video_h: int, video_w: int, audio_t: int):
        hp, wp = video_h // 2, video_w // 2
        audio_tokens = audio_t * 1
        video_tokens = video_t * hp * wp
        self.segments = (
            (0, text_tokens, "text"),
            (text_tokens, text_tokens + audio_tokens, "audio"),
            (text_tokens + audio_tokens, text_tokens + audio_tokens + video_tokens, "video"),
        )
        self.signature = (text_tokens, video_t, video_h, video_w, audio_t)
        self.seq_len = text_tokens + audio_tokens + video_tokens


class _FakeLatentFormat:
    def process_in(self, x):
        return x * 0.5

    def process_out(self, x):
        return x * 2.0


class _FakeModelPatcher:
    """Minimal ModelPatcher stand-in supporting clone(), wrappers, and patches_replace."""

    def __init__(self, num_blocks: int = 8):
        import comfy.model_base

        rope = types.SimpleNamespace(inv_freq=torch.pow(10000.0, -torch.arange(16, dtype=torch.float32) / 16.0))
        dm = types.SimpleNamespace(blocks=list(range(num_blocks)), rope=rope, rope_freqs=lambda pos, dev: pos)
        core = comfy.model_base.MiniMaxH3.__new__(comfy.model_base.MiniMaxH3)
        if isinstance(core, torch.nn.Module):
            torch.nn.Module.__init__(core)
        core.diffusion_model = dm
        core.latent_format = _FakeLatentFormat()
        core.model_sampling = types.SimpleNamespace(audio_scale=3.0)
        core.latent_shapes = None
        core._denoise_mask_values = lambda *a, **k: None
        self.model = core
        self.model_options: dict = {}

    def clone(self):
        cloned = _FakeModelPatcher(len(self.model.diffusion_model.blocks))
        cloned.model = self.model
        cloned.model_options = copy.deepcopy(self.model_options)
        return cloned

    def set_model_patch_replace(self, patch, name, key, index):
        t_opts = self.model_options.setdefault("transformer_options", {})
        pr = t_opts.setdefault("patches_replace", {})
        pr.setdefault(name, {})[(key, index)] = patch

    def set_model_unet_function_wrapper(self, fn):
        self.model_options["model_function_wrapper"] = fn

    def set_model_sampler_post_cfg_function(self, fn, disable_cfg1_optimization=False):
        self.model_options.setdefault("sampler_post_cfg_function", []).append(fn)


def _make_pause_spy(events: list[str], depth: list[int] | None = None):
    if depth is None:
        depth = [0]

    class _PauseSpy:
        def __enter__(self):
            depth[0] += 1
            events.append("enter")
            return self

        def __exit__(self, exc_type, exc, tb):
            depth[0] -= 1
            events.append("exit")
            return False

    return types.SimpleNamespace(pause_malloc_graph=lambda *a, **k: _PauseSpy())


class DynamicVRAMGuardsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._sys_modules_patch = None
        if "comfy" not in sys.modules:
            try:
                import comfy.patcher_extension  # noqa: F401
            except Exception:
                cls._sys_modules_patch = mock.patch.dict(sys.modules, _make_fake_comfy_modules())
                cls._sys_modules_patch.start()

    @classmethod
    def tearDownClass(cls):
        if cls._sys_modules_patch is not None:
            cls._sys_modules_patch.stop()
            cls._sys_modules_patch = None

    def _build_patched_protection(self, *, tail_noise_aug: float = 0.0, balance: float = 1.0):
        from comfy.nested_tensor import NestedTensor
        from h3_continuity import protection

        torch.manual_seed(7)
        video = torch.randn(1, 24, 6, 4, 4, dtype=torch.float32)
        audio = torch.randn(1, 32, 2, 4, dtype=torch.float32)
        v_mask = torch.ones(1, 1, 6, 4, 4, dtype=torch.float32)
        v_mask[:, :, :2] = 0.0
        a_mask = torch.ones(1, 1, 2, 4, dtype=torch.float32)
        originals = video[:, :, :2].clone()
        front = video[:, :, :3].clone()
        prepared = {
            "samples": NestedTensor((video, audio)),
            "noise_mask": NestedTensor((v_mask, a_mask)),
        }
        segment = types.SimpleNamespace(
            frames=22,
            latent_size=(4, 4),
            ending_video=None,
            ending_audio=None,
            soft_prefix=None,
            protection_source=None,
            same_shot=True,
            is_cut=False,
        )
        base = _FakeModelPatcher(num_blocks=8)
        with mock.patch.object(protection, "_current_source"):
            patched, receipt = protection.patch_model(
                base,
                prepared,
                segment,
                originals,
                front,
                {"method": protection.METHOD, "source_stamp": [1, 2]},
                strength=0.70,
                balance=balance,
                blocks=frozenset([1]) if balance != 1.0 else frozenset(),
                feature_guard=0.55,
                feature_guard_blocks=(1,),
                tail_noise_aug=tail_noise_aug,
            )
        return protection, patched, receipt, video, audio, v_mask

    def test_all_hook_modules_share_single_pause_malloc_graph_and_fallback(self):
        from h3_continuity import (
            continuity_stg,
            learned_continuity,
            protection,
            riflex,
            scene_lora,
            soft_prefix_subspace,
            vram_guards,
        )

        for mod in (protection, soft_prefix_subspace, scene_lora, continuity_stg, learned_continuity, riflex):
            self.assertIs(mod._pause_malloc_graph, vram_guards.pause_malloc_graph, mod.__name__)
        self.assertIs(protection.pause_malloc_graph, vram_guards.pause_malloc_graph)
        self.assertIs(riflex.pause_malloc_graph, vram_guards.pause_malloc_graph)

        with _patch_model_prefetch(None):
            for mod in (protection, soft_prefix_subspace, scene_lora, continuity_stg, learned_continuity, riflex):
                ctx = mod._pause_malloc_graph()
                self.assertIsInstance(ctx, nullcontext)
                with ctx:
                    pass

    def test_feature_guard_block_patch_guards_hf_damp_and_not_inner_block(self):
        from h3_continuity import protection

        layout = _FakePackedLayout(text_tokens=4, video_t=6, video_h=8, video_w=8, audio_t=4)
        h_in = torch.randn(layout.seq_len, 16, dtype=torch.float32)
        receipt = protection.ProtectionReceipt()
        receipt.schedule = [1.0, 0.5, 0.0]

        events: list[str] = []
        fake_prefetch = _make_pause_spy(events)
        real_damp = protection._damp_context_tokens_hf

        def wrapped_damp(*args, **kwargs):
            self.assertEqual(events[-1:], ["enter"], "_damp_context_tokens_hf must run inside pause_malloc_graph")
            events.append("damp")
            return real_damp(*args, **kwargs)

        def original_block(args):
            self.assertNotEqual(events[-1:], ["enter"], "original_block must not run inside pause_malloc_graph")
            events.append("original_block")
            return {"img": args["img"]}

        patch = protection._FeatureGuardBlockPatch(1, prefix_steps=3, strength=0.6, receipt=receipt)
        with _patch_model_prefetch(fake_prefetch), mock.patch.object(
            protection, "_damp_context_tokens_hf", side_effect=wrapped_damp
        ):
            out = patch({"img": h_in.clone(), "layout": layout}, {"original_block": original_block})
        self.assertIn("img", out)
        self.assertEqual(events, ["enter", "damp", "exit", "original_block"])
        self.assertEqual(receipt.feature_guard_calls, 1)

    def test_attention_override_guards_balanced_attention_and_not_bypass(self):
        from h3_continuity import protection

        layout = _FakePackedLayout(text_tokens=4, video_t=6, video_h=4, video_w=4, audio_t=4)
        q = torch.randn(1, 2, layout.seq_len, 8, dtype=torch.float32)
        k = torch.randn(1, 2, layout.seq_len, 8, dtype=torch.float32)
        v = torch.randn(1, 2, layout.seq_len, 8, dtype=torch.float32)
        receipt = protection.ProtectionReceipt()

        events: list[str] = []
        fake_prefetch = _make_pause_spy(events)
        real_balanced = protection.balanced_attention

        def wrapped_balanced(*args, **kwargs):
            self.assertEqual(events[-1:], ["enter"], "balanced_attention must run inside pause_malloc_graph")
            events.append("balanced")
            return real_balanced(*args, **kwargs)

        def previous(func, q_, k_, v_, heads, **kwargs):
            self.assertNotEqual(events[-1:], ["enter"], "previous attention must not run inside pause_malloc_graph")
            events.append("previous")
            return func(q_, k_, v_, heads, **kwargs)

        def native_func(q_, k_, v_, heads, **kwargs):
            return torch.zeros(q_.shape[0], q_.shape[2], heads * q_.shape[3], dtype=q_.dtype)

        override = protection.attention_override(previous, receipt, tokens=6, held=[3], balance=2.0, blocks=frozenset([1]))

        with _patch_model_prefetch(fake_prefetch), mock.patch.object(
            protection, "balanced_attention", side_effect=wrapped_balanced
        ):
            override(
                native_func,
                q,
                k,
                v,
                2,
                skip_reshape=True,
                transformer_options={"minimax_h3_layout": layout, "block_index": 1},
            )
            override(
                native_func,
                q,
                k,
                v,
                2,
                skip_reshape=True,
                transformer_options={"minimax_h3_layout": layout, "block_index": 0},
            )

        self.assertEqual(events, ["enter", "balanced", "exit", "previous"])
        self.assertEqual(receipt.balanced, 1)

    def test_evaluate_guards_ref_cache_and_dev_stats_cache_and_not_apply_model(self):
        from comfy.nested_tensor import NestedTensor

        protection, patched, receipt, video, audio, _v_mask = self._build_patched_protection()
        receipt.schedule = [1.0, 0.5, 0.0]
        evaluate = patched.model_options["model_function_wrapper"]

        events: list[str] = []
        depth = [0]
        fake_prefetch = _make_pause_spy(events, depth)
        real_stats_on_dev = protection._stats_on_device
        real_stab = protection._stabilize_video

        def wrapped_stats_on_dev(*args, **kwargs):
            self.assertGreater(depth[0], 0, "_stats_on_device must run inside pause_malloc_graph")
            events.append("stats_on_device")
            return real_stats_on_dev(*args, **kwargs)

        def wrapped_stab(*args, **kwargs):
            self.assertGreater(depth[0], 0, "_stabilize_video must run inside pause_malloc_graph")
            events.append("stabilize_video")
            return real_stab(*args, **kwargs)

        def apply_model(x, timestep, **c):
            self.assertEqual(depth[0], 0, "apply_model must not run inside pause_malloc_graph")
            events.append("apply_model")
            return x

        ref_t = torch.randn(1, 24, 3, 4, 4, dtype=torch.float32)
        payload = {
            "refs": [{"latent": ref_t, "h3c_memory": True, "kind": "video"}],
            "keyframes": [],
            "cond_video_latents": [ref_t],
        }
        args = {
            "input": NestedTensor((video.clone(), audio.clone())),
            "timestep": torch.tensor([0.8], dtype=torch.float32),
            "c": {
                "transformer_options": {},
                "latent_shapes": [tuple(video.shape), tuple(audio.shape)],
                "minimax_payload": payload,
            },
        }

        with _patch_model_prefetch(fake_prefetch), mock.patch.object(
            protection, "_stats_on_device", side_effect=wrapped_stats_on_dev
        ), mock.patch.object(protection, "_stabilize_video", side_effect=wrapped_stab):
            # Step 0: ref_cache miss populates dev_stats_cache and ref_cache inside pause_malloc_graph
            evaluate(apply_model, args)
            # Step 1: ref_cache hit skips allocation and calls apply_model directly without entering pause_malloc_graph
            evaluate(apply_model, args)

        self.assertEqual(events, ["enter", "stats_on_device", "stabilize_video", "exit", "apply_model", "apply_model"])

    def test_stabilize_packed_guards_device_cache_writes_via_post_cfg(self):
        from comfy.nested_tensor import NestedTensor

        protection, patched, receipt, video, audio, _v_mask = self._build_patched_protection()
        receipt.schedule = [1.0, 0.5, 0.0]
        post_cfg = patched.model_options["sampler_post_cfg_function"][0]

        events: list[str] = []
        depth = [0]
        fake_prefetch = _make_pause_spy(events, depth)
        real_stats_on_dev = protection._stats_on_device
        real_stab = protection._stabilize_video

        def wrapped_stats_on_dev(*args, **kwargs):
            self.assertGreater(depth[0], 0, "_stats_on_device must run inside pause_malloc_graph")
            events.append("stats_on_device")
            return real_stats_on_dev(*args, **kwargs)

        def wrapped_stab(*args, **kwargs):
            self.assertGreater(depth[0], 0, "_stabilize_video must run inside pause_malloc_graph")
            events.append("stabilize_video")
            return real_stab(*args, **kwargs)

        denoised = NestedTensor((video.clone(), audio.clone()))
        with _patch_model_prefetch(fake_prefetch), mock.patch.object(
            protection, "_stats_on_device", side_effect=wrapped_stats_on_dev
        ), mock.patch.object(protection, "_stabilize_video", side_effect=wrapped_stab):
            out = post_cfg(
                {
                    "denoised": denoised,
                    "sigma": torch.tensor([1.0], dtype=torch.float32),
                    "model": types.SimpleNamespace(latent_shapes=[tuple(video.shape), tuple(audio.shape)]),
                }
            )
        self.assertTrue(getattr(out, "is_nested", False))
        self.assertEqual(events[0], "enter")
        self.assertEqual(events[-1], "exit")
        self.assertIn("stats_on_device", events)
        self.assertIn("stabilize_video", events)

    def test_diffusion_wrapper_guards_tail_noise_aug_and_not_executor(self):
        import comfy.patcher_extension as pe

        protection, patched, receipt, video, audio, v_mask = self._build_patched_protection(tail_noise_aug=0.15)
        receipt.schedule = [1.0, 0.5, 0.0]
        wrappers = patched.model_options["transformer_options"]["wrappers"][pe.WrappersMP.DIFFUSION_MODEL]
        diffusion_wrapper = wrappers[protection.METHOD][-1]

        events: list[str] = []
        fake_prefetch = _make_pause_spy(events)
        real_tail_aug = protection._apply_tail_noise_aug

        def wrapped_tail_aug(*args, **kwargs):
            self.assertEqual(events[-1:], ["enter"], "_apply_tail_noise_aug must run inside pause_malloc_graph")
            events.append("tail_noise_aug")
            return real_tail_aug(*args, **kwargs)

        def executor(x, timestep, context, transformer_options, **kwargs):
            self.assertNotEqual(events[-1:], ["enter"], "executor must not run inside pause_malloc_graph")
            events.append("executor")
            return x

        with _patch_model_prefetch(fake_prefetch), mock.patch.object(
            protection, "_apply_tail_noise_aug", side_effect=wrapped_tail_aug
        ):
            diffusion_wrapper(
                executor,
                [video.clone(), audio.clone()],
                torch.tensor([800.0], dtype=torch.float32),
                torch.randn(1, 4, 16),
                transformer_options={},
                denoise_mask=v_mask.clone(),
            )
        self.assertEqual(events, ["enter", "tail_noise_aug", "exit", "executor"])
        self.assertEqual(receipt.tail_noise_calls, 1)

    def test_subspace_drift_damper_guards_gen_in_probe_svd_and_transfers_not_inner_block(self):
        from h3_continuity import soft_prefix_subspace as sps

        layout = _FakePackedLayout(text_tokens=4, video_t=5, video_h=4, video_w=6, audio_t=6)
        h_in = torch.randn(layout.seq_len, 32, dtype=torch.float32)

        events: list[str] = []
        fake_prefetch = _make_pause_spy(events)
        real_probe = sps._anchor_probe
        real_compute = sps.compute_anchor_subspace
        real_damp = sps.damp_orthogonal_residual

        def wrapped_probe(*args, **kwargs):
            self.assertEqual(events[-1:], ["enter"], "_anchor_probe must run inside pause_malloc_graph")
            events.append("probe")
            return real_probe(*args, **kwargs)

        def wrapped_compute(*args, **kwargs):
            self.assertEqual(events[-1:], ["enter"], "compute_anchor_subspace must run inside pause_malloc_graph")
            events.append("svd")
            return real_compute(*args, **kwargs)

        def wrapped_damp(*args, **kwargs):
            self.assertEqual(events[-1:], ["enter"], "damp_orthogonal_residual must run inside pause_malloc_graph")
            events.append("damp")
            return real_damp(*args, **kwargs)

        def simple_block(args):
            self.assertNotEqual(events[-1:], ["enter"], "original_block must not run inside pause_malloc_graph")
            events.append("inner")
            x = args["img"]
            return {"img": x + 0.25 * torch.sin(x)}

        damper = sps.SubspaceDriftDamper(0, rank=4, damping=0.5, prefix_tokens=2)
        with _patch_model_prefetch(fake_prefetch), mock.patch.object(
            sps, "_anchor_probe", side_effect=wrapped_probe
        ), mock.patch.object(sps, "compute_anchor_subspace", side_effect=wrapped_compute), mock.patch.object(
            sps, "damp_orthogonal_residual", side_effect=wrapped_damp
        ):
            damper({"img": h_in.clone(), "layout": layout}, {"original_block": simple_block})
        self.assertEqual(events, ["enter", "probe", "exit", "inner", "enter", "svd", "exit", "enter", "damp", "exit"])

        # Cross-device transfer also runs inside pause_malloc_graph while inner block stays outside
        real_sub = damper._cached_subspace
        assert real_sub is not None

        class _FakeRemoteTensor:
            device = torch.device("meta")

            def __init__(self, inner: torch.Tensor):
                self._inner = inner

            def to(self, *, device=None, dtype=None):
                assert events and events[-1] in ("enter", "to"), (
                    "AnchorSubspace.to() must run inside pause_malloc_graph"
                )
                events.append("to")
                return self._inner.to(device=device, dtype=dtype)

        damper._cached_subspace = sps.AnchorSubspace(
            basis=_FakeRemoteTensor(real_sub.basis),  # type: ignore[arg-type]
            mean=_FakeRemoteTensor(real_sub.mean),  # type: ignore[arg-type]
            std=_FakeRemoteTensor(real_sub.std),  # type: ignore[arg-type]
            singular_values=_FakeRemoteTensor(real_sub.singular_values),  # type: ignore[arg-type]
            anchor_count=real_sub.anchor_count,
        )
        events.clear()
        with _patch_model_prefetch(fake_prefetch), mock.patch.object(
            sps, "_anchor_probe", side_effect=wrapped_probe
        ), mock.patch.object(sps, "damp_orthogonal_residual", side_effect=wrapped_damp):
            damper({"img": h_in.clone(), "layout": layout}, {"original_block": simple_block})
        self.assertEqual(
            events,
            ["enter", "probe", "exit", "inner", "enter", "to", "to", "to", "to", "exit", "enter", "damp", "exit"],
        )

    def test_subspace_diffusion_wrapper_guards_mask_spans_and_not_executor(self):
        import comfy.patcher_extension as pe
        from h3_continuity import soft_prefix_subspace as sps

        base = _FakeModelPatcher(num_blocks=4)
        patched, _receipt = sps.apply_subspace_drift_damper(base, rank=4, damping=0.5, blocks=(0,), prefix_tokens=2)
        wrappers = patched.model_options["transformer_options"]["wrappers"][pe.WrappersMP.DIFFUSION_MODEL]
        wrapper = wrappers[sps.METHOD][-1]

        events: list[str] = []
        fake_prefetch = _make_pause_spy(events)
        real_extract = sps._extract_mask_spans

        def wrapped_extract(*args, **kwargs):
            self.assertEqual(events[-1:], ["enter"], "_extract_mask_spans must run inside pause_malloc_graph")
            events.append("extract_mask_spans")
            return real_extract(*args, **kwargs)

        def executor(x, timestep, context, transformer_options, **kwargs):
            self.assertNotEqual(events[-1:], ["enter"], "executor must not run inside pause_malloc_graph")
            events.append("executor")
            return x

        video = torch.randn(1, 24, 6, 4, 4, dtype=torch.float32)
        v_mask = torch.ones(1, 1, 6, 4, 4, dtype=torch.float32)
        v_mask[:, :, :2] = 0.0
        with _patch_model_prefetch(fake_prefetch), mock.patch.object(
            sps, "_extract_mask_spans", side_effect=wrapped_extract
        ):
            wrapper(
                executor,
                [video],
                torch.tensor([500.0]),
                torch.randn(1, 4, 16),
                transformer_options={},
                denoise_mask=v_mask,
            )
        self.assertEqual(events, ["enter", "extract_mask_spans", "exit", "executor"])

    def test_riflex_diffusion_wrapper_guards_frequency_depression_and_not_executor(self):
        import comfy.patcher_extension as pe
        from h3_continuity import riflex

        base = _FakeModelPatcher(num_blocks=4)
        patched, _receipt = riflex.patch_model(base, mode="on", train_frames=362, target_frames=600)
        wrappers = patched.model_options["transformer_options"]["wrappers"][pe.WrappersMP.DIFFUSION_MODEL]
        wrapper = wrappers["h3c_riflex"][-1]

        events: list[str] = []
        fake_prefetch = _make_pause_spy(events)
        real_depress = riflex.depress_intrinsic_frequency

        def wrapped_depress(*args, **kwargs):
            self.assertEqual(events[-1:], ["enter"], "depress_intrinsic_frequency must run inside pause_malloc_graph")
            events.append("depress")
            return real_depress(*args, **kwargs)

        def executor(x, timestep, context, transformer_options, **kwargs):
            self.assertNotEqual(events[-1:], ["enter"], "executor must not run inside pause_malloc_graph")
            events.append("executor")
            return x

        video = torch.randn(1, 24, 6, 4, 4, dtype=torch.float32)
        with _patch_model_prefetch(fake_prefetch), mock.patch.object(
            riflex, "depress_intrinsic_frequency", side_effect=wrapped_depress
        ):
            wrapper(executor, [video], torch.tensor([500.0]), torch.randn(1, 4, 16), transformer_options={})
        self.assertEqual(events, ["enter", "depress", "exit", "executor"])


if __name__ == "__main__":
    unittest.main()
