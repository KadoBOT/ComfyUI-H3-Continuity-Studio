"""Offline unit tests for forwarding `same_shot` into visual memory reference stabilization."""

from __future__ import annotations

import importlib.machinery
import importlib.util
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

_REPO_ROOT = str(Path(__file__).resolve().parent.parent)
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

try:
    import torch
    _HAS_REAL_TORCH = hasattr(torch, "randn") and hasattr(torch, "einsum")
except ImportError:
    torch = None  # type: ignore[assignment]
    _HAS_REAL_TORCH = False


def _has_real_module(name: str) -> bool:
    mod = sys.modules.get(name)
    if mod is not None:
        if getattr(mod, "__file__", None) is not None:
            return True
        paths = getattr(mod, "__path__", None) or ()
        return any(isinstance(p, (str, os.PathLike)) and os.path.isdir(p) for p in paths)
    try:
        spec = importlib.util.find_spec(name)
    except (ValueError, ImportError):
        return False
    if spec is None:
        return False
    if spec.origin is not None and spec.origin != "namespace":
        return True
    locs = spec.submodule_search_locations or ()
    return any(isinstance(p, (str, os.PathLike)) and os.path.isdir(p) for p in locs)


def _install_comfy_stubs(testcase: unittest.TestCase) -> None:
    """Install minimal ComfyUI stubs when running offline without COMFY_ROOT, restoring sys.modules on cleanup."""
    needed = ("folder_paths", "comfy_api", "comfy_execution", "comfy_extras", "comfy", "comfy.model_base", "comfy.utils")
    if all(_has_real_module(m) for m in needed):
        return
    if os.environ.get("COMFY_ROOT"):
        from tests.continuity_support import enable_comfy_cpu

        enable_comfy_cpu()
        if all(_has_real_module(m) for m in needed):
            return

    saved: dict[str, types.ModuleType | None] = {}
    preexisting_h3 = {
        name for name in sys.modules
        if name == "h3_continuity" or name.startswith("h3_continuity.")
    }

    def _register(name: str, mod: types.ModuleType, *, is_package: bool = False) -> types.ModuleType:
        if name not in saved:
            saved[name] = sys.modules.get(name)
        if getattr(mod, "__spec__", None) is None:
            mod.__spec__ = importlib.machinery.ModuleSpec(name, loader=None, is_package=is_package)
        if is_package and not hasattr(mod, "__path__"):
            mod.__path__ = []  # type: ignore[attr-defined]
        sys.modules[name] = mod
        return mod

    def _cleanup() -> None:
        for name, prev in reversed(list(saved.items())):
            if prev is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = prev
        for name in list(sys.modules):
            if (name == "h3_continuity" or name.startswith("h3_continuity.")) and name not in preexisting_h3:
                popped = sys.modules.pop(name, None)
                parent_name, sep, attr = name.rpartition(".")
                if sep and parent_name in preexisting_h3:
                    parent_mod = sys.modules.get(parent_name)
                    if parent_mod is not None and getattr(parent_mod, attr, None) is popped:
                        delattr(parent_mod, attr)

    testcase.addCleanup(_cleanup)

    if not _has_real_module("folder_paths"):
        fp_mod = _register("folder_paths", types.ModuleType("folder_paths"))
        fp_mod.get_output_directory = lambda: "/tmp"  # type: ignore[attr-defined]
        fp_mod.get_temp_directory = lambda: "/tmp"  # type: ignore[attr-defined]
        fp_mod.get_input_directory = lambda: "/tmp"  # type: ignore[attr-defined]
        fp_mod.get_user_directory = lambda: "/tmp"  # type: ignore[attr-defined]
        fp_mod.get_directory_by_type = lambda _t: "/tmp"  # type: ignore[attr-defined]
        fp_mod.get_filename_list = lambda _kind: []  # type: ignore[attr-defined]
        fp_mod.get_full_path = lambda _kind, name: name  # type: ignore[attr-defined]

    if not _has_real_module("comfy_api"):
        ca_pkg = _register("comfy_api", types.ModuleType("comfy_api"), is_package=True)
        ca_latest = _register("comfy_api.latest", types.ModuleType("comfy_api.latest"))

        class _InputFactory:
            def __init__(self, name: str):
                self._name = name

            def Input(self, *args, **kwargs):
                return (self._name, args, kwargs)

            def Output(self, *args, **kwargs):
                return (self._name, args, kwargs)

            def __call__(self, *args, **kwargs):
                return _InputFactory(self._name)

        class _IoNamespace:
            ComfyNode = object
            NodeOutput = staticmethod(lambda *a, **k: (a, k))
            Schema = staticmethod(lambda **k: k)
            Hidden = types.SimpleNamespace(
                unique_id="unique_id", prompt="prompt", extra_pnginfo="extra_pnginfo",
            )
            Autogrow = types.SimpleNamespace(
                Input=lambda *a, **k: ("Autogrow", a, k),
                TemplatePrefix=lambda *a, **k: ("TemplatePrefix", a, k),
                TemplateNames=lambda *a, **k: ("TemplateNames", a, k),
            )
            Custom = staticmethod(lambda name: _InputFactory(str(name)))

            def __getattr__(self, name: str):
                if name.startswith("__"):
                    raise AttributeError(name)
                return _InputFactory(name)

        ca_latest.io = _IoNamespace()  # type: ignore[attr-defined]
        ca_latest.ui = types.SimpleNamespace()  # type: ignore[attr-defined]
        ca_pkg.latest = ca_latest  # type: ignore[attr-defined]

    if not _has_real_module("comfy_execution"):
        ce_pkg = _register("comfy_execution", types.ModuleType("comfy_execution"), is_package=True)
        gu_mod = _register("comfy_execution.graph_utils", types.ModuleType("comfy_execution.graph_utils"))

        class _ExecutionBlocker:
            def __init__(self, msg=None):
                self.message = msg

        gu_mod.ExecutionBlocker = _ExecutionBlocker  # type: ignore[attr-defined]
        gu_mod.is_link = lambda v: isinstance(v, list) and len(v) == 2  # type: ignore[attr-defined]
        ce_pkg.graph_utils = gu_mod  # type: ignore[attr-defined]

    if not _has_real_module("comfy_extras"):
        cx_pkg = _register("comfy_extras", types.ModuleType("comfy_extras"), is_package=True)
        na_mod = _register("comfy_extras.nodes_audio", types.ModuleType("comfy_extras.nodes_audio"))
        na_mod.load = lambda *a, **k: None  # type: ignore[attr-defined]
        cx_pkg.nodes_audio = na_mod  # type: ignore[attr-defined]
        nv_mod = _register("comfy_extras.nodes_video", types.ModuleType("comfy_extras.nodes_video"))
        cx_pkg.nodes_video = nv_mod  # type: ignore[attr-defined]
        nm_mod = _register("comfy_extras.nodes_minimax_h3", types.ModuleType("comfy_extras.nodes_minimax_h3"))
        cx_pkg.nodes_minimax_h3 = nm_mod  # type: ignore[attr-defined]

    if not _has_real_module("node_helpers"):
        nh_mod = _register("node_helpers", types.ModuleType("node_helpers"))
        nh_mod.conditioning_set_values = lambda cond, values, append=False: cond  # type: ignore[attr-defined]

    if not _has_real_module("nodes"):
        nodes_mod = _register("nodes", types.ModuleType("nodes"))
        nodes_mod.NODE_CLASS_MAPPINGS = {}  # type: ignore[attr-defined]
        nodes_mod.SaveImage = object  # type: ignore[attr-defined]
        nodes_mod.LoadImage = object  # type: ignore[attr-defined]

    if _has_real_module("comfy") and _has_real_module("comfy.model_base"):
        return

    comfy_pkg = _register("comfy", types.ModuleType("comfy"), is_package=True)

    mm_mod = _register("comfy.model_management", types.ModuleType("comfy.model_management"))
    mm_mod.get_torch_device = lambda: torch.device("cpu")  # type: ignore[attr-defined]
    mm_mod.soft_empty_cache = lambda: None  # type: ignore[attr-defined]
    comfy_pkg.model_management = mm_mod  # type: ignore[attr-defined]

    mb_mod = _register("comfy.model_base", types.ModuleType("comfy.model_base"))

    class _MiniMaxH3:
        def _denoise_mask_values(self, denoise_mask, latent_shapes):
            return {}

    class _MiniMaxH3Image:
        pass

    mb_mod.MiniMaxH3 = _MiniMaxH3  # type: ignore[attr-defined]
    mb_mod.MiniMaxH3Image = _MiniMaxH3Image  # type: ignore[attr-defined]
    comfy_pkg.model_base = mb_mod  # type: ignore[attr-defined]

    utils_mod = _register("comfy.utils", types.ModuleType("comfy.utils"))

    def _pack_latents(tensors):
        shapes = [tuple(t.shape) for t in tensors]
        packed = torch.cat([t.reshape(t.shape[0], -1) for t in tensors], dim=1)
        return packed, shapes

    def _unpack_latents(packed, shapes):
        out = []
        offset = 0
        for shape in shapes:
            numel = 1
            for d in shape[1:]:
                numel *= int(d)
            out.append(packed[:, offset:offset + numel].reshape(shape))
            offset += numel
        return out

    utils_mod.pack_latents = _pack_latents  # type: ignore[attr-defined]
    utils_mod.unpack_latents = _unpack_latents  # type: ignore[attr-defined]
    comfy_pkg.utils = utils_mod  # type: ignore[attr-defined]

    pe_mod = _register("comfy.patcher_extension", types.ModuleType("comfy.patcher_extension"))

    class _WrappersMP:
        OUTER_SAMPLE = "outer_sample"

    pe_mod.WrappersMP = _WrappersMP  # type: ignore[attr-defined]
    pe_mod.add_wrapper_with_key = lambda *a, **k: None  # type: ignore[attr-defined]
    comfy_pkg.patcher_extension = pe_mod  # type: ignore[attr-defined]

    sh_mod = _register("comfy.sampler_helpers", types.ModuleType("comfy.sampler_helpers"))
    sh_mod.prepare_mask = lambda mask, shape, device: mask.to(device=device)  # type: ignore[attr-defined]
    comfy_pkg.sampler_helpers = sh_mod  # type: ignore[attr-defined]

    nt_mod = _register("comfy.nested_tensor", types.ModuleType("comfy.nested_tensor"))

    class _NestedTensor:
        is_nested = True

        def __init__(self, tensors):
            self.tensors = tuple(tensors)

    nt_mod.NestedTensor = _NestedTensor  # type: ignore[attr-defined]
    comfy_pkg.nested_tensor = nt_mod  # type: ignore[attr-defined]


def _latent_from_rgb_map(wavelet_ot, rgb_map: torch.Tensor) -> torch.Tensor:
    """Build a 24-ch H3 latent `[B, 24, T, H, W]` whose exact linear RGB projection equals `rgb_map`."""
    a = wavelet_ot.H3_LATENT_RGB_FACTORS
    bias = wavelet_ot.H3_LATENT_RGB_BIAS.view(1, 3, 1, 1, 1)
    pinv_exact = torch.linalg.pinv(a)
    return torch.einsum("bdthw,dc->bcthw", rgb_map.float() - bias, pinv_exact)


class _FakeLatentFormat:
    def process_in(self, x: torch.Tensor) -> torch.Tensor:
        return x

    def process_out(self, x: torch.Tensor) -> torch.Tensor:
        return x


class _FakeModelPatcher:
    """Minimal ModelPatcher double supporting `protection.patch_model()` wrapper registration."""

    def __init__(self) -> None:
        import comfy.model_base

        core = comfy.model_base.MiniMaxH3.__new__(comfy.model_base.MiniMaxH3)
        if isinstance(core, torch.nn.Module):
            torch.nn.Module.__init__(core)
        core.diffusion_model = types.SimpleNamespace(patch_size=(1, 2, 2))
        core.latent_format = _FakeLatentFormat()
        core.model_sampling = types.SimpleNamespace(audio_scale=3.0)
        core.latent_shapes = None
        core.process_latent_in = lambda x: x
        core.process_latent_out = lambda x: x
        if not hasattr(core, "_denoise_mask_values"):
            core._denoise_mask_values = lambda denoise_mask, latent_shapes: {}
        self.model = core
        self.model_options: dict = {}
        self.wrappers: dict = {}
        self.post_cfg_fns: list = []

    def clone(self) -> _FakeModelPatcher:
        cloned = _FakeModelPatcher()
        cloned.model = self.model
        cloned.model_options = dict(self.model_options)
        cloned.wrappers = {k: list(v) for k, v in self.wrappers.items()}
        return cloned

    def set_model_unet_function_wrapper(self, fn) -> None:
        self.model_options["model_function_wrapper"] = fn

    def set_model_sampler_post_cfg_function(self, fn, disable_cfg1_optimization: bool = False) -> None:
        self.post_cfg_fns.append((fn, disable_cfg1_optimization))

    def add_wrapper(self, key, fn) -> None:
        self.wrappers.setdefault(key, []).append(fn)


def _make_eval_fixture(same_shot: bool):
    """Build a minimal `cut_memory`-like prepared latent and segment for `patch_model()` + `evaluate()`."""
    video = torch.zeros(1, 24, 5, 8, 8, dtype=torch.float32)
    audio = torch.zeros(1, 32, 2, 20, dtype=torch.float32)
    samples = types.SimpleNamespace(tensors=(video, audio), is_nested=True)
    prepared = {"samples": samples}
    segment = types.SimpleNamespace(
        ending_video=None,
        ending_audio=None,
        soft_prefix=None,
        protection_source={
            "status": "ready",
            "mode": "cut_memory",
            "same_shot": same_shot,
            "context_noise": False,
        },
    )
    return prepared, segment


@unittest.skipUnless(_HAS_REAL_TORCH, "requires real torch")
class MemoryRefStabilizationTest(unittest.TestCase):
    def setUp(self) -> None:
        _install_comfy_stubs(self)
        from h3_continuity import protection, wavelet_ot
        self.protection = protection
        self.wavelet_ot = wavelet_ot

    def test_stabilize_video_mean_fallback_damps_cross_cut_and_preserves_same_shot(self) -> None:
        torch.manual_seed(101)
        anchor = torch.randn(1, 24, 10, 8, 8) * 0.3 + 0.8
        ref = torch.randn(1, 24, 5, 8, 8) * 0.3 - 0.8
        stats = self.protection.compute_phase_stats(anchor, abs_offset=0)

        out_same = self.protection._stabilize_video(
            ref, stats, abs_offset=0, strength=0.8, mean_strength=0.8,
            match_mean=True, same_shot=True, photometric=False,
        )
        out_cut = self.protection._stabilize_video(
            ref, stats, abs_offset=0, strength=0.8, mean_strength=0.8,
            match_mean=True, same_shot=False, photometric=False,
        )
        # Same-shot matches the default (same_shot omitted) bit-for-bit.
        out_default = self.protection._stabilize_video(
            ref, stats, abs_offset=0, strength=0.8, mean_strength=0.8,
            match_mean=True, photometric=False,
        )
        self.assertTrue(torch.equal(out_same, out_default))

        # Cross-cut damps the root mean shift by CROSS_CUT_ROOT_DAMP (0.55).
        delta_same = (out_same.mean(dim=(2, 3, 4)) - ref.mean(dim=(2, 3, 4))).abs().mean().item()
        delta_cut = (out_cut.mean(dim=(2, 3, 4)) - ref.mean(dim=(2, 3, 4))).abs().mean().item()
        self.assertGreater(delta_same, 0.5)
        self.assertAlmostEqual(delta_cut / delta_same, self.protection.CROSS_CUT_ROOT_DAMP, places=4)

    def test_stabilize_video_photometric_fallback_damps_cross_cut_midtones_and_shadows(self) -> None:
        h, w = 16, 8
        # Build anchor and ref within the photometric gate (||d_rgb|| <= 0.22) with crushed ref shadows.
        anc_rgb = torch.full((1, 3, 10, h, w), 0.12)
        anc_rgb[:, :, :, :3, :] = -0.50
        anc_rgb[:, :, :, 13:, :] = 0.55

        ref_rgb = torch.full((1, 3, 5, h, w), 0.02)
        ref_rgb[:, :, :, :3, :] = -0.80
        ref_rgb[:, :, :, 13:, :] = 0.55

        anchor = _latent_from_rgb_map(self.wavelet_ot, anc_rgb)
        ref = _latent_from_rgb_map(self.wavelet_ot, ref_rgb)
        stats = self.protection.compute_phase_stats(anchor, abs_offset=0)

        out_same = self.protection._stabilize_video(
            ref, stats, abs_offset=0, strength=0.0, mean_strength=1.0,
            match_mean=False, photometric=True, same_shot=True,
        )
        out_default = self.protection._stabilize_video(
            ref, stats, abs_offset=0, strength=0.0, mean_strength=1.0,
            match_mean=False, photometric=True,
        )
        out_cut = self.protection._stabilize_video(
            ref, stats, abs_offset=0, strength=0.0, mean_strength=1.0,
            match_mean=False, photometric=True, same_shot=False,
        )
        self.assertTrue(torch.equal(out_same, out_default))

        mid_ref, y15_ref, _ = self.protection._compute_rgb_photometric_stats(ref)
        mid_same, y15_same, _ = self.protection._compute_rgb_photometric_stats(out_same)
        mid_cut, y15_cut, _ = self.protection._compute_rgb_photometric_stats(out_cut)

        mid_shift_same = float((mid_same - mid_ref).mean().item())
        mid_shift_cut = float((mid_cut - mid_ref).mean().item())
        shadow_lift_same = float((y15_same - y15_ref).item())
        shadow_lift_cut = float((y15_cut - y15_ref).item())

        self.assertGreater(mid_shift_same, 0.05)
        self.assertGreater(shadow_lift_same, 0.01)
        self.assertAlmostEqual(mid_shift_cut / mid_shift_same, self.protection.CROSS_CUT_ROOT_DAMP, places=3)
        self.assertLess(shadow_lift_cut, shadow_lift_same * 0.75)
        self.assertGreater(shadow_lift_cut, 0.0)

    def test_wavelet_ot_direct_same_shot_false_pools_swd_and_skips_vignette(self) -> None:
        h, w = 16, 16
        y = torch.linspace(-1.0, 1.0, h).view(1, 1, 1, h, 1)
        x = torch.linspace(-1.0, 1.0, w).view(1, 1, 1, 1, w)
        r2 = 0.5 * (x * x + y * y)

        anc_rgb = (0.10 - 0.30 * r2).expand(1, 3, 5, h, w).clone()
        ref_rgb = (0.25 + 0.05 * torch.sin(2.0 * x)).expand(1, 3, 5, h, w).clone()
        anchor = _latent_from_rgb_map(self.wavelet_ot, anc_rgb)
        ref = _latent_from_rgb_map(self.wavelet_ot, ref_rgb)
        w_stats = self.wavelet_ot.compute_wavelet_phase_stats(anchor, abs_offset=0)

        with mock.patch.object(
            self.wavelet_ot, "apply_trimmed_swd_ot_ll2", wraps=self.wavelet_ot.apply_trimmed_swd_ot_ll2
        ) as swd_spy, mock.patch.object(
            self.wavelet_ot, "apply_radial_vignette_equalizer_ll2",
            wraps=self.wavelet_ot.apply_radial_vignette_equalizer_ll2,
        ) as vig_spy:
            out_cut = self.wavelet_ot.stabilize_wavelet_ot(
                ref, w_stats, abs_offset=0, strength=1.0, color_strength=0.8, same_shot=False,
            )
            self.assertEqual(vig_spy.call_count, 0)
            self.assertGreater(swd_spy.call_count, 0)
            for call in swd_spy.call_args_list:
                self.assertTrue(call.kwargs["pool_tokens"])
                self.assertAlmostEqual(call.kwargs["alpha"], 0.55 * 0.8, places=6)

        with mock.patch.object(
            self.wavelet_ot, "apply_trimmed_swd_ot_ll2", wraps=self.wavelet_ot.apply_trimmed_swd_ot_ll2
        ) as swd_spy, mock.patch.object(
            self.wavelet_ot, "apply_radial_vignette_equalizer_ll2",
            wraps=self.wavelet_ot.apply_radial_vignette_equalizer_ll2,
        ) as vig_spy:
            out_same = self.wavelet_ot.stabilize_wavelet_ot(
                ref, w_stats, abs_offset=0, strength=1.0, color_strength=0.8, same_shot=True,
            )
            self.assertGreater(vig_spy.call_count, 0)
            self.assertGreater(swd_spy.call_count, 0)
            for call in swd_spy.call_args_list:
                self.assertFalse(call.kwargs["pool_tokens"])
                self.assertAlmostEqual(call.kwargs["alpha"], 0.8, places=6)

        self.assertFalse(torch.equal(out_cut, out_same))

    def _run_evaluate_for_mode(
        self, *, mode: str, same_shot: bool, anchor: torch.Tensor, payload: dict, strength: float = 0.70,
        repeat_calls: int = 1,
    ):
        prepared, segment = _make_eval_fixture(same_shot=same_shot)
        base = _FakeModelPatcher()
        descriptor = {"method": self.protection.METHOD, "mode": "cut_memory", "source_stamp": [1, 2]}
        with mock.patch.object(self.protection, "_current_source"):
            patched, receipt = self.protection.patch_model(
                base, prepared, segment, None, None, descriptor,
                anchor_video=anchor, anchor_offset=0, strength=strength, mode=mode,
            )
        receipt.schedule = [1.0, 0.5, 0.0]
        evaluate_fn = patched.model_options["model_function_wrapper"]

        seen_payloads: list[dict] = []

        def fake_apply_model(x, t, **c):
            seen_payloads.append(c["minimax_payload"])
            return x

        dummy_x = torch.zeros(1, 16)
        dummy_t = torch.tensor([1.0])
        for _ in range(repeat_calls):
            evaluate_fn(
                fake_apply_model,
                {
                    "input": dummy_x,
                    "timestep": dummy_t,
                    "c": {"minimax_payload": payload, "transformer_options": {}},
                    "cond_or_uncond": [0],
                },
            )
        return seen_payloads, evaluate_fn

    def test_evaluate_wavelet_mode_forwards_same_shot_and_isolates_cache(self) -> None:
        h, w = 16, 16
        y = torch.linspace(-1.0, 1.0, h).view(1, 1, 1, h, 1)
        x = torch.linspace(-1.0, 1.0, w).view(1, 1, 1, 1, w)
        r2 = 0.5 * (x * x + y * y)

        anchor = _latent_from_rgb_map(self.wavelet_ot, (0.10 - 0.30 * r2).expand(1, 3, 5, h, w).clone())
        kf_t = torch.randn(1, 24, 1, h, w)
        img_t = torch.randn(1, 24, 1, h, w)
        user_vid_t = torch.randn(1, 24, 5, h, w)
        mem_vid_t = _latent_from_rgb_map(
            self.wavelet_ot, (0.25 + 0.05 * torch.sin(2.0 * x)).expand(1, 3, 5, h, w).clone()
        )
        payload = {
            "keyframes": [{"latent": kf_t}],
            "refs": [
                {"kind": "image", "latent": img_t},
                {"kind": "video", "latent": user_vid_t},
                {"kind": "video", "latent": mem_vid_t, "h3c_memory": True},
            ],
            "cond_video_latents": [kf_t, img_t, user_vid_t, mem_vid_t],
        }

        # same_shot=False: forwards same_shot=False, enables pooled SWD at 0.55 * color_w, skips vignette.
        with mock.patch.object(
            self.wavelet_ot, "stabilize_wavelet_ot", wraps=self.wavelet_ot.stabilize_wavelet_ot
        ) as wav_spy, mock.patch.object(
            self.wavelet_ot, "apply_trimmed_swd_ot_ll2", wraps=self.wavelet_ot.apply_trimmed_swd_ot_ll2
        ) as swd_spy, mock.patch.object(
            self.wavelet_ot, "apply_radial_vignette_equalizer_ll2",
            wraps=self.wavelet_ot.apply_radial_vignette_equalizer_ll2,
        ) as vig_spy:
            seen_cut, eval_cut = self._run_evaluate_for_mode(
                mode="wavelet_ot", same_shot=False, anchor=anchor, payload=payload, repeat_calls=2,
            )
            # Second evaluate() call hits ref_cache so stabilize_wavelet_ot runs only once.
            self.assertEqual(wav_spy.call_count, 1)
            self.assertFalse(wav_spy.call_args.kwargs["same_shot"])
            self.assertEqual(vig_spy.call_count, 0)
            self.assertGreater(swd_spy.call_count, 0)
            eff_w = min(1.0, 0.70 * self.protection.REF_STRENGTH_MULTIPLIER)
            for call in swd_spy.call_args_list:
                self.assertTrue(call.kwargs["pool_tokens"])
                self.assertAlmostEqual(call.kwargs["alpha"], 0.55 * eff_w, places=6)

        # same_shot=True: forwards same_shot=True, unpooled SWD at color_w, vignette applied.
        with mock.patch.object(
            self.wavelet_ot, "stabilize_wavelet_ot", wraps=self.wavelet_ot.stabilize_wavelet_ot
        ) as wav_spy, mock.patch.object(
            self.wavelet_ot, "apply_trimmed_swd_ot_ll2", wraps=self.wavelet_ot.apply_trimmed_swd_ot_ll2
        ) as swd_spy, mock.patch.object(
            self.wavelet_ot, "apply_radial_vignette_equalizer_ll2",
            wraps=self.wavelet_ot.apply_radial_vignette_equalizer_ll2,
        ) as vig_spy:
            seen_same, eval_same = self._run_evaluate_for_mode(
                mode="wavelet_ot", same_shot=True, anchor=anchor, payload=payload, repeat_calls=2,
            )
            self.assertEqual(wav_spy.call_count, 1)
            self.assertTrue(wav_spy.call_args.kwargs["same_shot"])
            self.assertGreater(vig_spy.call_count, 0)
            self.assertGreater(swd_spy.call_count, 0)
            for call in swd_spy.call_args_list:
                self.assertFalse(call.kwargs["pool_tokens"])
                self.assertAlmostEqual(call.kwargs["alpha"], eff_w, places=6)

        # User refs, stills, and keyframes stay untouched in both modes.
        for seen in (seen_cut[0]["cond_video_latents"], seen_same[0]["cond_video_latents"]):
            self.assertTrue(torch.equal(seen[0], kf_t))
            self.assertTrue(torch.equal(seen[1], img_t))
            self.assertTrue(torch.equal(seen[2], user_vid_t))
        self.assertFalse(torch.equal(seen_cut[0]["cond_video_latents"][3], seen_same[0]["cond_video_latents"][3]))

        # Same-shot output is bit-for-bit identical to direct stabilize_wavelet_ot(..., same_shot=True).
        direct_same = self.wavelet_ot.stabilize_wavelet_ot(
            mem_vid_t.float(),
            self.wavelet_ot.compute_wavelet_phase_stats(anchor.float(), abs_offset=0),
            abs_offset=0, strength=eff_w, color_strength=eff_w, same_shot=True,
        ).to(dtype=mem_vid_t.dtype)
        self.assertTrue(torch.equal(seen_same[0]["cond_video_latents"][3], direct_same))

        # Verify ref_cache keys include `same_shot`.
        def _get_ref_cache_keys(fn):
            idx = fn.__code__.co_freevars.index("ref_cache")
            return list(fn.__closure__[idx].cell_contents.keys())

        cut_keys = _get_ref_cache_keys(eval_cut)
        same_keys = _get_ref_cache_keys(eval_same)
        self.assertEqual(len(cut_keys), 1)
        self.assertEqual(len(same_keys), 1)
        self.assertIs(cut_keys[0][-1], False)
        self.assertIs(same_keys[0][-1], True)
        self.assertNotEqual(cut_keys[0], same_keys[0])

    def test_evaluate_photometric_and_full_modes_forward_same_shot_and_damp_cross_cut(self) -> None:
        h, w = 16, 8
        anc_rgb = torch.full((1, 3, 10, h, w), 0.12)
        anc_rgb[:, :, :, :3, :] = -0.50
        anc_rgb[:, :, :, 13:, :] = 0.55

        ref_rgb = torch.full((1, 3, 5, h, w), 0.02)
        ref_rgb[:, :, :, :3, :] = -0.80
        ref_rgb[:, :, :, 13:, :] = 0.55

        anchor = _latent_from_rgb_map(self.wavelet_ot, anc_rgb)
        mem_vid_t = _latent_from_rgb_map(self.wavelet_ot, ref_rgb)
        user_vid_t = torch.randn(1, 24, 5, h, w)
        payload = {
            "keyframes": [],
            "refs": [
                {"kind": "video", "latent": user_vid_t},
                {"kind": "video_audio", "latent": mem_vid_t, "h3c_memory": True},
            ],
            "cond_video_latents": [user_vid_t, mem_vid_t],
        }
        eff_w = min(1.0, 0.70 * self.protection.REF_STRENGTH_MULTIPLIER)
        anc_stats = self.protection.compute_phase_stats(anchor.float(), abs_offset=0)

        for mode, match_mean, photometric in (("photometric", False, True), ("full", True, False)):
            with self.subTest(mode=mode):
                with mock.patch.object(
                    self.protection, "_stabilize_video", wraps=self.protection._stabilize_video
                ) as stab_spy:
                    seen_cut, _ = self._run_evaluate_for_mode(
                        mode=mode, same_shot=False, anchor=anchor, payload=payload,
                    )
                    self.assertEqual(stab_spy.call_count, 1)
                    self.assertFalse(stab_spy.call_args.kwargs["same_shot"])

                with mock.patch.object(
                    self.protection, "_stabilize_video", wraps=self.protection._stabilize_video
                ) as stab_spy:
                    seen_same, _ = self._run_evaluate_for_mode(
                        mode=mode, same_shot=True, anchor=anchor, payload=payload,
                    )
                    self.assertEqual(stab_spy.call_count, 1)
                    self.assertTrue(stab_spy.call_args.kwargs["same_shot"])

                out_cut = seen_cut[0]["cond_video_latents"][1]
                out_same = seen_same[0]["cond_video_latents"][1]
                self.assertTrue(torch.equal(seen_cut[0]["cond_video_latents"][0], user_vid_t))
                self.assertTrue(torch.equal(seen_same[0]["cond_video_latents"][0], user_vid_t))

                # Same-shot output is bit-for-bit identical to direct _stabilize_video(..., same_shot=True).
                direct_same = self.protection._stabilize_video(
                    mem_vid_t.float(), anc_stats, abs_offset=0,
                    strength=eff_w, mean_strength=eff_w, match_mean=match_mean,
                    same_shot=True,
                    phase1_std_headroom=self.protection.PHASE1_STD_HEADROOM,
                    photometric=photometric,
                ).to(dtype=mem_vid_t.dtype)
                self.assertTrue(torch.equal(out_same, direct_same))

                # Cross-cut output pulls less strongly toward the root anchor than same-shot.
                shift_cut = (out_cut - mem_vid_t).abs().mean().item()
                shift_same = (out_same - mem_vid_t).abs().mean().item()
                self.assertGreater(shift_same, 0.0)
                self.assertLess(shift_cut, shift_same)


class ComfyStubHarnessTest(unittest.TestCase):
    def test_has_real_module_accepts_pep420_namespace_package_and_rejects_empty_stub(self) -> None:
        pkg_name = "_h3c_test_pep420_ns_pkg"
        with tempfile.TemporaryDirectory() as tmpdir:
            ns_dir = Path(tmpdir) / pkg_name
            ns_dir.mkdir()
            sys.path.insert(0, tmpdir)
            try:
                self.assertTrue(_has_real_module(pkg_name))
                imported = __import__(pkg_name)
                try:
                    self.assertIsNone(getattr(imported, "__file__", None))
                    self.assertTrue(_has_real_module(pkg_name))
                finally:
                    sys.modules.pop(pkg_name, None)
            finally:
                if tmpdir in sys.path:
                    sys.path.remove(tmpdir)

        stub_name = "_h3c_test_empty_stub_pkg"
        stub = types.ModuleType(stub_name)
        stub.__path__ = []  # type: ignore[attr-defined]
        stub.__spec__ = importlib.machinery.ModuleSpec(stub_name, loader=None, is_package=True)
        sys.modules[stub_name] = stub
        try:
            self.assertFalse(_has_real_module(stub_name))
        finally:
            sys.modules.pop(stub_name, None)

    def test_cleanup_removes_newly_imported_h3_continuity_modules_without_touching_preexisting(self) -> None:
        class _DummyCase(unittest.TestCase):
            def runTest(self) -> None:
                pass

        dummy = _DummyCase()
        fake_existing_name = "h3_continuity._test_preexisting_sentinel"
        fake_new_name = "h3_continuity._test_newly_imported_sentinel"
        existing_mod = types.ModuleType(fake_existing_name)
        sys.modules[fake_existing_name] = existing_mod
        try:
            with mock.patch.dict(os.environ, {}, clear=False):
                os.environ.pop("COMFY_ROOT", None)
                with mock.patch(f"{__name__}._has_real_module", return_value=False):
                    _install_comfy_stubs(dummy)
            new_mod = types.ModuleType(fake_new_name)
            sys.modules[fake_new_name] = new_mod
            parent = sys.modules.get("h3_continuity")
            if parent is not None:
                setattr(parent, "_test_newly_imported_sentinel", new_mod)

            dummy.doCleanups()

            self.assertIn(fake_existing_name, sys.modules)
            self.assertNotIn(fake_new_name, sys.modules)
            if parent is not None:
                self.assertFalse(hasattr(parent, "_test_newly_imported_sentinel"))
        finally:
            sys.modules.pop(fake_existing_name, None)
            sys.modules.pop(fake_new_name, None)

    def test_install_comfy_stubs_calls_enable_comfy_cpu_when_comfy_root_set(self) -> None:
        class _DummyCase(unittest.TestCase):
            def runTest(self) -> None:
                pass

        dummy = _DummyCase()
        ready = False

        def _fake_enable() -> None:
            nonlocal ready
            ready = True

        with mock.patch.dict(os.environ, {"COMFY_ROOT": "/fake/comfy"}, clear=False):
            with mock.patch("tests.continuity_support.enable_comfy_cpu", side_effect=_fake_enable) as enable_mock:
                with mock.patch(f"{__name__}._has_real_module", side_effect=lambda _m: ready):
                    _install_comfy_stubs(dummy)
        enable_mock.assert_called_once()
        self.assertEqual(len(dummy._cleanups), 0)


if __name__ == "__main__":
    unittest.main()
