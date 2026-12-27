"""Unit and end-to-end tests for dual-endpoint continuity protection on bridges, replacements, and layers."""

import json
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

import torch


def _bootstrap_comfy():
    """Use real ComfyUI when COMFY_ROOT is configured; otherwise install minimal in-memory stubs for CPU tests."""
    comfy_root = os.environ.get('COMFY_ROOT')
    if comfy_root and (Path(comfy_root) / 'main.py').is_file():
        from tests.continuity_support import enable_comfy_cpu
        enable_comfy_cpu()
        return False

    if 'comfy.nested_tensor' in sys.modules:
        return True

    class NestedTensor:
        is_nested = True

        def __init__(self, tensors):
            self.tensors = tuple(tensors)

        def clone(self):
            return NestedTensor(tuple(t.clone() for t in self.tensors))

        def cpu(self):
            return NestedTensor(tuple(t.cpu() for t in self.tensors))

    def pack_latents(tensors):
        shapes = [tuple(t.shape) for t in tensors]
        flat = torch.cat([t.reshape(t.shape[0], -1) for t in tensors], dim=1)
        return flat, shapes

    def unpack_latents(packed, shapes):
        parts = []
        offset = 0
        for shape in shapes:
            size = 1
            for d in shape[1:]:
                size *= d
            parts.append(packed[:, offset:offset + size].reshape(shape))
            offset += size
        return tuple(parts)

    class MiniMaxH3AV:
        scale_factor = 1.0

        def process_in(self, latent):
            return latent * self.scale_factor

        def process_out(self, latent):
            return latent / self.scale_factor

    class MiniMaxH3(torch.nn.Module):
        def __init__(self):
            super().__init__()
            self.diffusion_model = types.SimpleNamespace(patch_size=(1, 2, 2), blocks=list(range(48)))
            self.latent_format = MiniMaxH3AV()
            self.model_sampling = types.SimpleNamespace(audio_scale=3.0)
            self.latent_shapes = None

        def audio_scale(self):
            return float(self.model_sampling.audio_scale)

        def _denoise_mask_values(self, denoise_mask, latent_shapes):
            return {'denoise_mask': denoise_mask}

        def process_latent_in(self, samples):
            if getattr(samples, 'is_nested', False):
                v, a = samples.tensors
                return NestedTensor((self.latent_format.process_in(v), self.latent_format.process_in(a) * self.audio_scale()))
            return self.latent_format.process_in(samples)

        def process_latent_out(self, samples):
            if getattr(samples, 'is_nested', False):
                v, a = samples.tensors
                return NestedTensor((self.latent_format.process_out(v), self.latent_format.process_out(a) / self.audio_scale()))
            return self.latent_format.process_out(samples)

    class MiniMaxH3Image(MiniMaxH3):
        pass

    class ModelPatcher:
        def __init__(self, model, load_device, offload_device):
            self.model = model
            self.load_device = load_device
            self.offload_device = offload_device
            self.model_options = {}
            self.wrappers = {}

        def clone(self):
            cloned = ModelPatcher(self.model, self.load_device, self.offload_device)
            cloned.model_options = {
                k: (dict(v) if isinstance(v, dict) else v) for k, v in self.model_options.items()
            }
            if 'transformer_options' in cloned.model_options:
                to = dict(cloned.model_options['transformer_options'])
                if 'patches_replace' in to:
                    to['patches_replace'] = {
                        k: dict(v) for k, v in to['patches_replace'].items()
                    }
                cloned.model_options['transformer_options'] = to
            return cloned

        def set_model_unet_function_wrapper(self, fn):
            self.model_options['model_function_wrapper'] = fn

        def set_model_sampler_post_cfg_function(self, fn, disable_cfg1_optimization=False):
            self.model_options.setdefault('sampler_post_cfg_function', []).append(fn)

        def set_model_patch_replace(self, patch, name, block_name, number):
            to = self.model_options.setdefault('transformer_options', {})
            pr = to.setdefault('patches_replace', {})
            pr.setdefault(name, {})[(block_name, number)] = patch

    class _WrappersMP:
        OUTER_SAMPLE = 'outer_sample'
        DIFFUSION_MODEL = 'diffusion_model'

    def add_wrapper_with_key(wrapper_type, key, wrapper, options, is_model_options=False):
        options.setdefault('wrappers', {}).setdefault(wrapper_type, {})[key] = wrapper

    def prepare_mask(mask, shape, device):
        return mask.to(device=device).expand(shape)

    class _NodeOutput:
        def __init__(self, *args, ui=None):
            self.args = args
            self.ui = ui

    class _InputType:
        @staticmethod
        def Input(name, **kwargs):
            return types.SimpleNamespace(id=name, **kwargs)

        @staticmethod
        def Output(**kwargs):
            return types.SimpleNamespace(**kwargs)

    class _Custom:
        def __init__(self, io_type):
            self.io_type = io_type

        def Input(self, name, **kwargs):
            return types.SimpleNamespace(id=name, io_type=self.io_type, **kwargs)

        def Output(self, **kwargs):
            return types.SimpleNamespace(io_type=self.io_type, **kwargs)

    io_mod = types.SimpleNamespace(
        ComfyNode=object,
        Schema=lambda **kw: types.SimpleNamespace(**kw),
        NodeOutput=_NodeOutput,
        Model=_InputType,
        Latent=_InputType,
        Boolean=_InputType,
        Float=_InputType,
        Int=_InputType,
        String=_InputType,
        Combo=_InputType,
        Image=_InputType,
        Audio=_InputType,
        Clip=_InputType,
        Vae=_InputType,
        Conditioning=_InputType,
        Sigmas=_InputType,
        Custom=_Custom,
        Hidden=types.SimpleNamespace(extra_pnginfo='extra_pnginfo', prompt='prompt', unique_id='unique_id'),
    )
    ui_mod = types.SimpleNamespace(PreviewText=lambda text: {'text': [text]})

    comfy_pkg = types.ModuleType('comfy')
    comfy_pkg.__path__ = []
    nested_mod = types.ModuleType('comfy.nested_tensor')
    nested_mod.NestedTensor = NestedTensor
    utils_mod = types.ModuleType('comfy.utils')
    utils_mod.pack_latents = pack_latents
    utils_mod.unpack_latents = unpack_latents
    model_base_mod = types.ModuleType('comfy.model_base')
    model_base_mod.MiniMaxH3 = MiniMaxH3
    model_base_mod.MiniMaxH3Image = MiniMaxH3Image
    model_patcher_mod = types.ModuleType('comfy.model_patcher')
    model_patcher_mod.ModelPatcher = ModelPatcher
    pe_mod = types.ModuleType('comfy.patcher_extension')
    pe_mod.WrappersMP = _WrappersMP
    pe_mod.add_wrapper_with_key = add_wrapper_with_key
    sampler_helpers_mod = types.ModuleType('comfy.sampler_helpers')
    sampler_helpers_mod.prepare_mask = prepare_mask
    latent_formats_mod = types.ModuleType('comfy.latent_formats')
    latent_formats_mod.MiniMaxH3AV = MiniMaxH3AV
    comfy_pkg.nested_tensor = nested_mod
    comfy_pkg.utils = utils_mod
    comfy_pkg.model_base = model_base_mod
    comfy_pkg.model_patcher = model_patcher_mod
    comfy_pkg.patcher_extension = pe_mod
    comfy_pkg.sampler_helpers = sampler_helpers_mod
    comfy_pkg.latent_formats = latent_formats_mod

    comfy_api_pkg = types.ModuleType('comfy_api')
    comfy_api_latest = types.ModuleType('comfy_api.latest')
    comfy_api_latest.__path__ = []
    comfy_api_latest.io = io_mod
    comfy_api_latest.ui = ui_mod
    comfy_api_input_impl = types.ModuleType('comfy_api.latest._input_impl')
    comfy_api_input_impl.__path__ = []
    comfy_api_video_types = types.ModuleType('comfy_api.latest._input_impl.video_types')
    comfy_api_video_types.set_video_color_properties = lambda *a, **kw: None
    comfy_api_video_types.video_stream_color_space = lambda *a, **kw: None

    folder_paths_mod = types.ModuleType('folder_paths')
    folder_paths_mod.get_output_directory = lambda: tempfile.gettempdir()
    folder_paths_mod.get_input_directory = lambda: tempfile.gettempdir()
    folder_paths_mod.get_temp_directory = lambda: tempfile.gettempdir()

    node_helpers_mod = types.ModuleType('node_helpers')
    node_helpers_mod.conditioning_set_values = lambda cond, values, append=False: cond

    comfy_extras_pkg = types.ModuleType('comfy_extras')
    comfy_extras_audio = types.ModuleType('comfy_extras.nodes_audio')
    comfy_extras_audio.load = lambda path: (torch.zeros(2, 1), 24000)

    comfy_exec_pkg = types.ModuleType('comfy_execution')
    comfy_exec_pkg.__path__ = []
    comfy_exec_graph = types.ModuleType('comfy_execution.graph_utils')
    comfy_exec_graph.ExecutionBlocker = type('ExecutionBlocker', (), {})
    comfy_exec_graph.is_link = lambda v: False

    for name, mod in {
        'comfy': comfy_pkg,
        'comfy.nested_tensor': nested_mod,
        'comfy.utils': utils_mod,
        'comfy.model_base': model_base_mod,
        'comfy.model_patcher': model_patcher_mod,
        'comfy.patcher_extension': pe_mod,
        'comfy.sampler_helpers': sampler_helpers_mod,
        'comfy.latent_formats': latent_formats_mod,
        'comfy_api': comfy_api_pkg,
        'comfy_api.latest': comfy_api_latest,
        'comfy_api.latest._input_impl': comfy_api_input_impl,
        'comfy_api.latest._input_impl.video_types': comfy_api_video_types,
        'comfy_extras': comfy_extras_pkg,
        'comfy_extras.nodes_audio': comfy_extras_audio,
        'comfy_execution': comfy_exec_pkg,
        'comfy_execution.graph_utils': comfy_exec_graph,
        'folder_paths': folder_paths_mod,
        'node_helpers': node_helpers_mod,
    }.items():
        sys.modules.setdefault(name, mod)
    return True


_USING_STUBS = _bootstrap_comfy()

import comfy.latent_formats
import comfy.model_base
import comfy.model_patcher
import comfy.utils
from comfy.nested_tensor import NestedTensor

from h3_continuity import latents, nodes, protection, store, timeline, timing


def _make_patcher():
    core = comfy.model_base.MiniMaxH3.__new__(comfy.model_base.MiniMaxH3)
    torch.nn.Module.__init__(core)
    core.diffusion_model = types.SimpleNamespace(patch_size=(1, 2, 2), blocks=list(range(48)))
    core.latent_format = comfy.latent_formats.MiniMaxH3AV()
    core.model_sampling = types.SimpleNamespace(audio_scale=3.0)
    core.latent_shapes = None
    return comfy.model_patcher.ModelPatcher(core, torch.device('cpu'), torch.device('cpu'))


def _parsed(boxes, **extra):
    return timeline.parse(json.dumps(dict(version=1, boxes=boxes, **extra)))


def _entry(index, box_id, *, frames=90, context_frames=0, imported=False, has_latents=True, created='take1'):
    e = dict(
        index=index,
        stem=f'seg_{index:04}',
        created=created,
        frames=frames,
        context_frames=context_frames,
        latent_width=64,
        latent_height=64,
        timeline=dict(box=box_id, layout=f'layout_{box_id}'),
    )
    if imported:
        e['imported'] = True
        e['timeline']['imported'] = True
    if not has_latents:
        e['has_latents'] = False
    return e


def _latent_from_rgb_map(rgb_map):
    """Map [B, 3, T, H, W] linear RGB in [-1, +1] to 24ch H3 latent via ridge pseudoinverse."""
    bias = protection._H3_LATENT_RGB_BIAS.view(1, 3, 1, 1, 1)
    pinv = protection._H3_RGB_RIDGE_PINV  # [3, 24]
    return torch.einsum('bdthw,dc->bcthw', rgb_map - bias, pinv)


def _run_patched_sampler(model, prepared, *, steps=4, drift_delta=0.0):
    """Drive the OUTER_SAMPLE wrapper, model_function_wrapper, and post_cfg_function on CPU."""
    core = model.model
    outer = model.model_options['wrappers']['outer_sample'][protection.METHOD]
    eval_fn = model.model_options['model_function_wrapper']
    post_cfgs = model.model_options.get('sampler_post_cfg_function') or []
    samples_packed, shapes = comfy.utils.pack_latents(prepared['samples'].tensors)
    masks = prepared.get('noise_mask')
    if masks is not None:
        mask_packed, _ = comfy.utils.pack_latents([
            m.expand(s).float() for m, s in zip(masks.tensors, shapes)
        ])
    else:
        mask_packed = None
    sigmas = torch.linspace(1.0, 0.0, steps + 1)
    denoised_steps = []

    def executor(noise, latent_image, sampler, sigmas_in, denoise_mask, callback, disable_pbar, seed, latent_shapes=None):
        core.latent_shapes = latent_shapes
        x = latent_image.clone()
        for i, s in enumerate(sigmas_in[:-1]):
            c = {'latent_shapes': latent_shapes, 'transformer_options': {'sample_sigmas': sigmas_in}}
            pred = eval_fn(
                lambda xx, tt, **cc: xx + drift_delta,
                {'input': x, 'timestep': torch.full((x.shape[0],), float(s)), 'c': c, 'cond_or_uncond': [0]},
            )
            denoised = pred
            for fn in post_cfgs:
                denoised = fn({'denoised': denoised, 'sigma': s, 'model': core})
            denoised_steps.append(denoised.clone())
            x = denoised
            if callback:
                callback(i, x, x, len(sigmas_in) - 1)
        return x

    executor_obj = types.SimpleNamespace(class_obj=model)
    # Bind executor_obj onto callable wrapper
    class _Exec:
        class_obj = model
        def __call__(self, *args, **kwargs):
            return executor(*args, **kwargs)

    out_packed = outer(
        _Exec(),
        torch.zeros_like(samples_packed),
        samples_packed,
        object(),
        sigmas,
        denoise_mask=mask_packed,
        callback=None,
        disable_pbar=True,
        seed=42,
        latent_shapes=shapes,
    )
    out_tensors = comfy.utils.unpack_latents(out_packed, shapes)
    out_latent = dict(prepared, samples=NestedTensor(out_tensors))
    return out_latent, denoised_steps, shapes


class DualEndpointSourceAndPassthroughTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.folder = self.temp.name
        torch.manual_seed(7)
        self.vid_a = torch.randn(1, 24, 27, 4, 4) * 0.35 + 0.4
        self.vid_b = torch.randn(1, 24, 27, 4, 4) * 0.35 - 0.1
        self.vid_c = torch.randn(1, 24, 27, 4, 4) * 0.50 - 0.5
        self.aud = torch.zeros(1, 32, 2, timing.ticks_for_frames(90))
        self.e1 = _entry(1, 'a')
        self.e2 = _entry(2, 'b')
        self.e3 = _entry(3, 'c')
        store.save_segment(self.folder, self.e1, self.vid_a, self.aud, None)
        store.save_segment(self.folder, self.e2, self.vid_b, self.aud, None)
        store.save_segment(self.folder, self.e3, self.vid_c, self.aud, None)
        self.entries = {1: self.e1, 2: self.e2, 3: self.e3}
        store.write_manifest(self.folder, dict(version=1, name='test', segments=[self.e1, self.e2, self.e3]))

    def test_passthrough_reason_gates_bridges_replacements_and_layers_by_protection_source(self):
        seq = nodes.SequenceRef('test', self.folder, 2, self.e1, None, None)
        carried_v = torch.zeros(1, 24, 12, 4, 4)

        for kind in ('bridge', 'replacement', 'layer'):
            # Without protection_source -> passes through cleanly.
            seg_none = nodes.SegmentPlan(seq, 39, 0, 124, (4, 4), carried_v, None,
                                         timeline={kind: 'b'}, protection_source=None)
            self.assertIsNotNone(protection.passthrough_reason(seg_none))

            # With status='skip' -> returns the specific skip reason.
            seg_skip = nodes.SegmentPlan(seq, 39, 0, 124, (4, 4), carried_v, None,
                                         timeline={kind: 'b'},
                                         protection_source=dict(status='skip', reason='Imported clip skipped.'))
            self.assertEqual(protection.passthrough_reason(seg_skip), 'Imported clip skipped.')

            # With status='ready' -> protected (passthrough_reason is None).
            mode = 'cut_memory' if kind == 'layer' else 'continuation'
            cv = None if kind == 'layer' else carried_v
            seg_ready = nodes.SegmentPlan(seq, 0 if kind == 'layer' else 39, 0, 90, (4, 4), cv, None,
                                          timeline={kind: 'b'},
                                          protection_source=dict(status='ready', mode=mode))
            self.assertIsNone(protection.passthrough_reason(seg_ready))

        # GPU flatten and audio-only patches remain on unconditional passthrough even if status='ready'.
        seg_flat = nodes.SegmentPlan(seq, 0, 0, 90, (4, 4), carried_v, None,
                                     timeline={'flatten': 'a'},
                                     protection_source=dict(status='ready', mode='continuation'))
        self.assertIn('GPU flatten', protection.passthrough_reason(seg_flat))

        seg_aud = nodes.SegmentPlan(seq, 39, 0, 90, (4, 4), carried_v, None,
                                    timeline={'patch': 'p1', 'audio_only': True},
                                    protection_source=dict(status='ready', mode='continuation'))
        self.assertIn('Audio-only', protection.passthrough_reason(seg_aud))

    def test_bridge_source_info_same_scene_cross_scene_non_carry_and_imported_skip(self):
        # Same-scene: a (fresh) -> b (cont) -> c (cut, new_scene=True)
        doc = _parsed([
            dict(id='a', frames=90, prompt='Room', seed=1),
            dict(id='b', frames=90, prompt='Continue room', seed=2),
            dict(id='c', frames=90, prompt='Night exterior', seed=3, cut=True, new_scene=True),
        ])

        # 1. Same-scene continuation bridge (a -> b)
        same = protection.bridge_source_info(
            doc, 0, 1, self.entries, before_entry=self.e1, after_entry=self.e2, folder=self.folder, carried=True
        )
        self.assertEqual(same['status'], 'ready')
        self.assertEqual(same['mode'], 'continuation')
        self.assertTrue(same['dual_endpoint'])
        self.assertTrue(same['same_scene'])
        self.assertTrue(same['same_shot'])
        self.assertEqual(same['source']['timeline']['box'], 'a')
        self.assertEqual(same['after_source']['timeline']['box'], 'a')
        self.assertTrue(same['capstone_suppressed'])

        # 2. Cross-scene bridge (b -> c where c is new_scene=True)
        cross = protection.bridge_source_info(
            doc, 1, 2, self.entries, before_entry=self.e2, after_entry=self.e3, folder=self.folder, carried=True
        )
        self.assertEqual(cross['status'], 'ready')
        self.assertEqual(cross['mode'], 'continuation')
        self.assertTrue(cross['dual_endpoint'])
        self.assertFalse(cross['same_scene'])
        self.assertFalse(cross['same_shot'])
        self.assertEqual(cross['source']['timeline']['box'], 'a')
        self.assertEqual(cross['after_source']['timeline']['box'], 'c')
        self.assertTrue(cross['capstone_suppressed'])

        # 3. Non-carry flf2va / off-grid edit bridge -> mode='cut_memory'
        flf = protection.bridge_source_info(
            doc, 1, 2, self.entries, before_entry=self.e2, after_entry=self.e3, folder=self.folder, carried=False
        )
        self.assertEqual(flf['status'], 'ready')
        self.assertEqual(flf['mode'], 'cut_memory')
        self.assertTrue(flf['dual_endpoint'])
        self.assertFalse(flf['same_shot'])

        # 4. Imported clip endpoint skips cleanly without error
        imp = _entry(3, 'c', imported=True, has_latents=False)
        entries_imp = {1: self.e1, 2: self.e2, 3: imp}
        skipped = protection.bridge_source_info(
            doc, 1, 2, entries_imp, before_entry=self.e2, after_entry=imp, folder=self.folder, carried=True
        )
        self.assertEqual(skipped['status'], 'skip')
        self.assertIn('native H3 latents', skipped['reason'])

    def test_layer_source_info_memory_backed_fresh_and_imported(self):
        doc = _parsed([
            dict(id='a', frames=90, prompt='Room', seed=1),
            dict(id='b', frames=90, prompt='Continue room', seed=2),
            dict(id='c', frames=90, prompt='Cut angle', seed=3, cut=True),
        ])

        # Fresh layer without visual memory -> skip
        fresh = protection.layer_source_info(doc, 2, [], self.entries, folder=self.folder)
        self.assertEqual(fresh['status'], 'skip')

        # Layer with visual memory referencing box 2 (whose clean scene root is box 1 'a') -> ready cut_memory rooted at 'a'
        backed = protection.layer_source_info(
            doc, 2, [{'box': 'b', 'index': 2, 'frame': 0}], self.entries, folder=self.folder
        )
        self.assertEqual(backed['status'], 'ready')
        self.assertEqual(backed['mode'], 'cut_memory')
        self.assertFalse(backed['same_shot'])
        self.assertEqual(backed['source']['timeline']['box'], 'a')
        self.assertTrue(backed['capstone_suppressed'])

        # Layer referencing an imported clip -> skip
        imp_a = _entry(1, 'a', imported=True, has_latents=False)
        entries_imp = {1: imp_a, 2: self.e2, 3: self.e3}
        skipped = protection.layer_source_info(
            doc, 2, [{'box': 'b', 'index': 2, 'frame': 0}], entries_imp, folder=self.folder
        )
        self.assertEqual(skipped['status'], 'skip')


class DualEndpointStabilizationMathTest(unittest.TestCase):
    def test_compute_ending_entrance_stats_phase_alignment(self):
        # 7-token ending starting at abs_offset=15 (15%5==0 -> phase 0, 16%5==1 -> phase 1)
        ending = torch.zeros(1, 24, 7, 6, 6)
        ending[:, :, 0] = 1.2   # abs 15 -> phase 0 entrance
        ending[:, :, 1] = -0.7  # abs 16 -> phase 1 entrance
        ending[:, :, 5] = 9.0   # beyond CARRIED_TAIL_TOKENS=5, must be ignored
        st = protection.compute_ending_entrance_stats(ending, abs_offset=15)
        self.assertAlmostEqual(st[0][0].mean().item(), 1.2, places=4)
        self.assertAlmostEqual(st[1][0].mean().item(), -0.7, places=4)

        # 2-token 5f edit carry starting at abs_offset=5 (5%5==0 -> p0, 6%5==1 -> p1)
        edit_end = torch.zeros(1, 24, 2, 6, 6)
        edit_end[:, :, 0] = 0.5
        edit_end[:, :, 1] = -0.3
        st2 = protection.compute_ending_entrance_stats(edit_end, abs_offset=5)
        self.assertAlmostEqual(st2[0][0].mean().item(), 0.5, places=4)
        self.assertAlmostEqual(st2[1][0].mean().item(), -0.3, places=4)

    def test_same_scene_dual_endpoint_removes_darkening_and_clamps_std_hf(self):
        torch.manual_seed(17)
        anchor = torch.randn(1, 24, 15, 8, 8) * 0.35 + 0.20
        carried = torch.randn(1, 24, 12, 8, 8) * 0.35 + 0.18
        ending = torch.randn(1, 24, 7, 8, 8) * 0.35 + 0.22
        stats = protection.compute_phase_stats(anchor, abs_offset=0)
        tail_stats = protection.compute_carried_tail_stats(carried)
        end_stats = protection.compute_ending_entrance_stats(ending, abs_offset=20)

        # Simulated unprotected single-hop drift: darkened mean (-0.40), 1.4x inflated std, checkerboard HF spike
        gen = torch.randn(1, 24, 8, 8, 8) * 0.55 - 0.40
        gen[:, :12, :, ::2, ::2] += 1.2

        out = protection._stabilize_video(
            gen, stats, abs_offset=12, strength=0.70, mean_strength=0.70, match_mean=True,
            tail_stats=tail_stats, ending_stats=end_stats, same_shot=True,
            seam_ramp=protection.SEAM_RAMP_TOKENS, end_ramp=protection.SEAM_RAMP_TOKENS,
            local_mean=True, phase1_std_headroom=protection.PHASE1_STD_HEADROOM,
        )
        # Mean darkening is substantially corrected toward ~0.20
        self.assertLess(abs(out.mean().item() - 0.20), abs(gen.mean().item() - 0.20) * 0.45)
        # Channel std overshoot is clamped down
        self.assertLess(out.std(dim=(2, 3, 4)).mean().item(), gen.std(dim=(2, 3, 4)).mean().item())

    def test_cross_lighting_bridge_cosine_interpolates_mean_and_photometric(self):
        # Moderate cross-lighting transition: warm dim (-0.15) -> brighter (+0.15), ||d_rgb|| ~ 0.52 -> wait: keep within FULL gate
        # RGB delta of +0.20 per channel => ||d_rgb|| = sqrt(3)*0.20 = 0.346 <= DUAL_RGB_GATE_FULL (0.45) => gate == 1.0
        def make_rgb_clip(t_len, lo, hi):
            rgb = torch.zeros(1, 3, t_len, 6, 6)
            rgb[:, :, :, :3, :] = lo
            rgb[:, :, :, 3:, :] = hi
            return _latent_from_rgb_map(rgb)

        before_lat = make_rgb_clip(12, -0.35, 0.10)
        after_lat = make_rgb_clip(7, -0.15, 0.30)
        anc_before = protection.compute_phase_stats(before_lat, abs_offset=0)
        anc_after = protection.compute_phase_stats(after_lat, abs_offset=0)
        tail_stats = protection.compute_carried_tail_stats(before_lat)
        end_stats = protection.compute_ending_entrance_stats(after_lat, abs_offset=20)
        for st_dict in (anc_before, anc_after, tail_stats, end_stats):
            for ph in (0, 1):
                self.assertIsNone(st_dict[ph].rgb_p95)
                self.assertIsNotNone(st_dict[ph].rgb_mid)

        # Flat drifted generated middle (stuck at before_lat - 0.08)
        gen = make_rgb_clip(8, -0.43, 0.02)

        # (a) Full mode: token means ramp monotonically from before toward after
        out_full = protection._stabilize_video(
            gen, anc_before, abs_offset=12, strength=1.0, mean_strength=1.0, match_mean=True,
            tail_stats=tail_stats, ending_stats=end_stats, after_stats=anc_after,
            same_shot=False, local_mean=True,
        )
        tok_means = [out_full[:, :, k].mean().item() for k in range(8)]
        self.assertLess(tok_means[0], tok_means[3])
        self.assertLess(tok_means[3], tok_means[-1])
        # Opening token stays close to before exit; closing token approaches after entrance
        self.assertLess(abs(tok_means[0] - before_lat[:, :, -1].mean().item()), 0.08)
        self.assertLess(abs(tok_means[-1] - after_lat[:, :, 0].mean().item()), 0.08)

        # (b) Photometric mode: drifted ramp transitioning from before toward after corrects monotonically
        gen_ramp_rgb = torch.zeros(1, 3, 8, 6, 6)
        for k in range(8):
            frac = (k + 1) / 9.0
            gen_ramp_rgb[:, :, k, :3, :] = -0.35 + frac * 0.20 - 0.08
            gen_ramp_rgb[:, :, k, 3:, :] = 0.10 + frac * 0.20 - 0.08
        gen_ramp = _latent_from_rgb_map(gen_ramp_rgb)
        out_photo = protection._stabilize_video(
            gen_ramp, anc_before, abs_offset=12, strength=1.0, mean_strength=1.0, match_mean=False,
            photometric=True, tail_stats=tail_stats, ending_stats=end_stats, after_stats=anc_after,
            same_shot=False, local_mean=True,
        )
        mid_first, _, _ = protection._compute_rgb_photometric_stats(out_photo[:, :, 0:1])
        mid_last, _, _ = protection._compute_rgb_photometric_stats(out_photo[:, :, -1:])
        mid_raw_last, _, _ = protection._compute_rgb_photometric_stats(gen_ramp[:, :, -1:])
        self.assertLess(mid_first.mean().item(), mid_last.mean().item())
        self.assertGreater(mid_last.mean().item(), mid_raw_last.mean().item() + 0.04)

    def test_dual_endpoint_gate_uses_rgb_mid_and_vectorized_photometric_anchor(self):
        # 1. Verify _dual_endpoint_gate reads PhaseStats.rgb_mid (slot 6) when rgb_p95 (slot 4) is None,
        # even when latent mean delta is 0 (so latent fallback would erroneously return 1.0).
        zero_mean = torch.zeros(1, 24, 1, 1, 1)
        unit_std = torch.ones(1, 24, 1, 1, 1)
        unit_hf = torch.ones(1, 24, 1, 1, 1)

        def make_ph(rgb_val):
            return protection.PhaseStats(
                zero_mean, unit_std, unit_hf, unit_hf, None,
                torch.tensor([-0.2]), torch.tensor([rgb_val, rgb_val, rgb_val], dtype=torch.float32),
            )

        start_ph = make_ph(0.0)
        # ||d_mid|| = sqrt(3) * 0.10 = 0.173 <= DUAL_RGB_GATE_FULL (0.45) -> gate == 1.0
        self.assertAlmostEqual(protection._dual_endpoint_gate(start_ph, make_ph(0.10), unit_std), 1.0, places=5)
        # ||d_mid|| = sqrt(3) * 0.39 = 0.675 in (0.45, 0.90) -> gate == 0.5
        mid_gate = protection._dual_endpoint_gate(start_ph, make_ph(0.39), unit_std)
        self.assertGreater(mid_gate, 0.4)
        self.assertLess(mid_gate, 0.6)
        # ||d_mid|| = sqrt(3) * 0.60 = 1.039 >= DUAL_RGB_GATE_ZERO (0.90) -> gate == 0.0
        self.assertAlmostEqual(protection._dual_endpoint_gate(start_ph, make_ph(0.60), unit_std), 0.0, places=5)

        # 2. Verify trimmed [p20, p80] rgb_mid ignores highlight spikes (>p80) and dual-endpoint photometric
        # branch invokes vectorized per-token _apply_rgb_photometric_anchor once per phase (2 calls, not 8).
        def make_banded_clip(t_len, shadow, mid, hi):
            # 10x10 = 100 pixels: 15% shadow (<p20), 70% midtone ([p20, p80]), 15% highlight (>p80).
            rgb = torch.full((1, 3, t_len, 10, 10), mid, dtype=torch.float32)
            flat = rgb.reshape(1, 3, t_len, 100)
            flat[:, :, :, :15] = shadow
            flat[:, :, :, 85:] = hi
            return _latent_from_rgb_map(rgb)

        before_clean = make_banded_clip(12, -0.50, -0.10, 0.30)
        before_spec = make_banded_clip(12, -0.50, -0.10, 0.95)
        after_lat = make_banded_clip(7, -0.35, 0.05, 0.45)
        st_clean = protection.compute_carried_tail_stats(before_clean)
        st_spec = protection.compute_carried_tail_stats(before_spec)
        self.assertTrue(torch.allclose(st_clean[1].rgb_mid, st_spec[1].rgb_mid, atol=1e-4))

        anc_before = protection.compute_phase_stats(before_clean, abs_offset=0)
        anc_after = protection.compute_phase_stats(after_lat, abs_offset=0)
        end_stats = protection.compute_ending_entrance_stats(after_lat, abs_offset=20)
        gen = make_banded_clip(8, -0.56, -0.16, 0.24)

        call_shapes = []
        orig_apply = protection._apply_rgb_photometric_anchor

        def spy_apply(x_sub, root_mid, root_y_p15, *args, **kwargs):
            call_shapes.append((tuple(x_sub.shape), tuple(root_mid.shape), tuple(root_y_p15.shape)))
            return orig_apply(x_sub, root_mid, root_y_p15, *args, **kwargs)

        with mock.patch.object(protection, '_apply_rgb_photometric_anchor', side_effect=spy_apply):
            protection._stabilize_video(
                gen, anc_before, abs_offset=12, strength=1.0, mean_strength=1.0, match_mean=False,
                photometric=True, tail_stats=st_clean, ending_stats=end_stats, after_stats=anc_after,
                same_shot=False, local_mean=True,
            )

        # Exactly 2 vectorized calls (phase 0 with 1 token, phase 1 with 7 tokens) with [T, 3] and [T] targets.
        self.assertEqual(len(call_shapes), 2)
        for x_shape, mid_shape, y15_shape in call_shapes:
            t_phase = x_shape[2]
            self.assertEqual(mid_shape, (t_phase, 3))
            self.assertEqual(y15_shape, (t_phase,))

    def test_sharp_exposure_divergence_gates_mean_and_photometric_interpolation(self):
        # Extreme dark (-0.75) -> bright (+0.75): ||d_rgb|| = sqrt(3)*1.5 = 2.60 >> DUAL_RGB_GATE_ZERO (0.90) => gate == 0.0
        def make_rgb_clip(t_len, lo, hi):
            rgb = torch.zeros(1, 3, t_len, 6, 6)
            rgb[:, :, :, :3, :] = lo
            rgb[:, :, :, 3:, :] = hi
            return _latent_from_rgb_map(rgb)

        dark = make_rgb_clip(12, -0.85, -0.65)
        bright = make_rgb_clip(7, 0.55, 0.75)
        anc_dark = protection.compute_phase_stats(dark, abs_offset=0)
        anc_bright = protection.compute_phase_stats(bright, abs_offset=0)
        tail_stats = protection.compute_carried_tail_stats(dark)
        end_stats = protection.compute_ending_entrance_stats(bright, abs_offset=20)

        # Generated tokens have an intentional hard cut inside (first half dark, second half bright)
        gen = torch.cat([make_rgb_clip(4, -0.85, -0.65), make_rgb_clip(4, 0.55, 0.75)], dim=2)

        out_contrast = protection._stabilize_video(
            gen, anc_dark, abs_offset=12, strength=1.0, mean_strength=1.0, match_mean=False,
            photometric=False, tail_stats=tail_stats, ending_stats=end_stats, after_stats=anc_bright,
            same_shot=False, local_mean=True,
        )
        out_full = protection._stabilize_video(
            gen, anc_dark, abs_offset=12, strength=1.0, mean_strength=1.0, match_mean=True,
            photometric=False, tail_stats=tail_stats, ending_stats=end_stats, after_stats=anc_bright,
            same_shot=False, local_mean=True,
        )
        out_photo = protection._stabilize_video(
            gen, anc_dark, abs_offset=12, strength=1.0, mean_strength=1.0, match_mean=False,
            photometric=True, tail_stats=tail_stats, ending_stats=end_stats, after_stats=anc_bright,
            same_shot=False, local_mean=True,
        )
        # Because gate == 0.0, both full and photometric reduce identically to contrast_only (no mid-cut washout!)
        self.assertTrue(torch.allclose(out_full, out_contrast, atol=1e-5))
        self.assertTrue(torch.allclose(out_photo, out_contrast, atol=1e-5))


class DualEndpointEndToEndPipelineTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.folder = self.temp.name
        torch.manual_seed(99)
        self.vid_a = torch.randn(1, 24, 27, 4, 4) * 0.30 + 0.25
        self.vid_b = torch.randn(1, 24, 27, 4, 4) * 0.30 + 0.15
        self.aud = torch.zeros(1, 32, 2, timing.ticks_for_frames(90))
        self.e1 = _entry(1, 'a')
        self.e2 = _entry(2, 'b')
        store.save_segment(self.folder, self.e1, self.vid_a, self.aud, None)
        store.save_segment(self.folder, self.e2, self.vid_b, self.aud, None)
        self.entries = {1: self.e1, 2: self.e2}
        store.write_manifest(self.folder, dict(version=1, name='seq', segments=[self.e1, self.e2]))

    def _build_two_sided_segment(self, kind, doc, c_frames, new_frames, e_frames):
        total_frames = c_frames + new_frames + e_frames
        toks = timing.tokens_for_frames(total_frames)
        ticks = timing.ticks_for_frames(total_frames)
        video = torch.randn(1, 24, toks, 4, 4)
        audio = torch.randn(1, 32, 2, ticks)
        latent, cv, ca, c_ticks = latents.build_continuation(
            dict(samples=NestedTensor((video, audio))), self.vid_a, self.aud, c_frames, True
        )
        latent, ev, ea = latents.build_ending(latent, self.vid_b, self.aud, e_frames, True, c_frames)
        seq = nodes.SequenceRef('seq', self.folder, 2, self.e1, None, None)
        seg = nodes.SegmentPlan(
            seq, c_frames, c_ticks, total_frames, (4, 4), cv, ca,
            ending_video=ev, ending_audio=ea,
            timeline={kind: 'b', 'played': new_frames, 'seed': 1},
            protection_source=protection.bridge_source_info(
                doc, 0, 1, self.entries, before_entry=self.e1, after_entry=self.e2, folder=self.folder, carried=True
            ),
        )
        return latent, seg

    def test_continuation_bridge_edit_carry_and_replacement_end_to_end(self):
        doc_cross = _parsed([
            dict(id='a', frames=90, prompt='Warm room', seed=1),
            dict(id='b', frames=90, prompt='Cool hall', seed=2, cut=True, new_scene=True),
        ])
        cases = [
            ('bridge', 39, 12, 22),      # insert bridge
            ('bridge', 5, 12, 5),        # 5f latent-carry edit bridge on 17k+12
            ('replacement', 22, 12, 22), # replacement candidate
        ]
        base_model = object()
        cont_model = object()
        for kind, c_f, new_f, e_f in cases:
            with self.subTest(kind=kind, c_f=c_f, new_f=new_f, e_f=e_f):
                latent, seg = self._build_two_sided_segment(kind, doc_cross, c_f, new_f, e_f)
                self.assertIsNone(protection.passthrough_reason(seg))
                # Requirement 7: H3C_ContinuationModel routes carried segments to continuation_model
                routed = nodes.H3C_ContinuationModel.execute(base_model, seg, cont_model).args[0]
                self.assertIs(routed, cont_model)

                model, prepared, owned, info = protection.H3C_ContinuityProtection.execute(
                    _make_patcher(), latent, seg, enabled=True, strength=0.70, mode='full'
                ).args
                self.assertIn('dual-endpoint', info)
                self.assertIsNotNone(owned.protection_receipt)

                out_latent, _, _ = _run_patched_sampler(model, prepared, steps=4, drift_delta=-0.2)
                out_v, out_a = out_latent['samples'].tensors
                # Zero carry drift on both prefix and frozen ending video/audio
                self.assertTrue(torch.equal(out_v[:, :, :seg.carried_video.shape[2]], seg.carried_video))
                self.assertTrue(torch.equal(out_v[:, :, -seg.ending_video.shape[2]:], seg.ending_video))
                self.assertTrue(torch.equal(out_a[..., :seg.carried_audio.shape[-1]], seg.carried_audio))

                # Requirement 7: validate_save receipt check succeeds and records dual_endpoint + after_source_box
                applied = protection.validate_save(owned, out_latent)
                self.assertEqual(applied['method'], protection.METHOD)
                self.assertTrue(applied['dual_endpoint'])
                self.assertEqual(applied['source_box'], 'a')
                self.assertEqual(applied['after_source_box'], 'b')

    def test_memory_backed_layer_and_non_carry_flf2va_end_to_end(self):
        doc = _parsed([
            dict(id='a', frames=90, prompt='Room', seed=1),
            dict(id='b', frames=90, prompt='Cut angle', seed=2, cut=True, memory='scene'),
        ])
        toks = timing.tokens_for_frames(90)
        ticks = timing.ticks_for_frames(90)
        base_model = object()
        cont_model = object()

        # 1. Memory-backed video layer (cut_memory, carried_video=None)
        layer_latent = dict(samples=NestedTensor((torch.randn(1, 24, toks, 4, 4), torch.randn(1, 32, 2, ticks))))
        seq = nodes.SequenceRef('seq', self.folder, 2, None, None, None)
        layer_seg = nodes.SegmentPlan(
            seq, 0, 0, 90, (4, 4), None, None,
            timeline={'layer': 'b2', 'box': 'b', 'seed': 7},
            protection_source=protection.layer_source_info(
                doc, 1, [{'box': 'a', 'index': 1, 'frame': 0}], self.entries, folder=self.folder
            ),
        )
        self.assertIsNone(protection.passthrough_reason(layer_seg))
        self.assertIs(nodes.H3C_ContinuationModel.execute(base_model, layer_seg, cont_model).args[0], base_model)
        model, prepared, owned, info = protection.H3C_ContinuityProtection.execute(
            _make_patcher(), layer_latent, layer_seg, enabled=True, strength=0.70, mode='full'
        ).args
        self.assertIn('cut memory', info)
        out_latent, _, _ = _run_patched_sampler(model, prepared, steps=3, drift_delta=-0.15)
        applied = protection.validate_save(owned, out_latent)
        self.assertEqual(applied['mode'], 'cut_memory')
        self.assertEqual(applied['source_box'], 'a')

        # 2. Non-carry flf2va bridge (cut_memory, dual_endpoint=True, carried_video=None)
        flf_latent = dict(samples=NestedTensor((torch.randn(1, 24, toks, 4, 4), torch.randn(1, 32, 2, ticks))))
        flf_seg = nodes.SegmentPlan(
            seq, 0, 0, 90, (4, 4), None, None,
            timeline={'bridge': 'b', 'mode': 'flf2va', 'played': 88, 'seed': 3},
            protection_source=protection.bridge_source_info(
                doc, 0, 1, self.entries, before_entry=self.e1, after_entry=self.e2, folder=self.folder, carried=False
            ),
        )
        self.assertIsNone(protection.passthrough_reason(flf_seg))
        model, prepared, owned, info = protection.H3C_ContinuityProtection.execute(
            _make_patcher(), flf_latent, flf_seg, enabled=True, strength=0.70, mode='full'
        ).args
        self.assertIn('dual-endpoint', info)
        out_latent, _, _ = _run_patched_sampler(model, prepared, steps=3, drift_delta=-0.15)
        applied = protection.validate_save(owned, out_latent)
        self.assertEqual(applied['mode'], 'cut_memory')
        self.assertTrue(applied['dual_endpoint'])


class TimelineWiringTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.folder = self.temp.name
        torch.manual_seed(123)
        self.vid_a = torch.randn(1, 24, timing.tokens_for_frames(90), 4, 4) * 0.3 + 0.2
        self.vid_b = torch.randn(1, 24, timing.tokens_for_frames(90), 4, 4) * 0.3 - 0.1
        self.aud = torch.zeros(1, 32, 2, timing.ticks_for_frames(90))
        self.e1 = _entry(1, 'a', frames=90)
        self.e2 = _entry(2, 'b', frames=90)
        store.save_segment(self.folder, self.e1, self.vid_a, self.aud, None)
        store.save_segment(self.folder, self.e2, self.vid_b, self.aud, None)
        self.entries = {1: self.e1, 2: self.e2}
        self.manifest = dict(version=1, name='seq', segments=[self.e1, self.e2], takes=[])
        store.write_manifest(self.folder, self.manifest)
        self.known = dict(width=64, height=64, context_frames=39, carry_audio=True,
                          ref_image_size='match', audio_context_frames=0)

    def _empty_latent(self, frames):
        return dict(samples=NestedTensor((
            torch.zeros(1, 24, timing.tokens_for_frames(frames), 4, 4),
            torch.zeros(1, 32, 2, timing.ticks_for_frames(frames)),
        )))

    def test_timeline_bridge_insert_sets_dual_endpoint_protection_source(self):
        from h3_continuity import bridges, conditioning, timeline_node
        doc = _parsed([
            dict(id='a', frames=90, prompt='Room', seed=1),
            dict(id='b', frames=90, prompt='Cut hall', seed=2, cut=True, new_scene=True),
        ])
        bridge_spec = dict(before='b', frames=12, prompt='Transition', seed=5, mode='insert')
        state = bridges.State(bridge=bridge_spec, index=1, status='missing')
        with mock.patch.object(conditioning, 'encode', side_effect=lambda plan, *a, **kw: ([], self._empty_latent(plan.generated))), \
                mock.patch.object(timeline_node, '_status', return_value={}):
            out = timeline_node.H3C_Timeline.bridge(
                state, doc, 'seq', self.folder, self.manifest, self.entries, lambda i, e: True,
                self.known, False, object(), object(), object(), 'match', [],
            )
        seg = out.args[3]
        self.assertIsNone(protection.passthrough_reason(seg))
        self.assertEqual(seg.protection_source['status'], 'ready')
        self.assertEqual(seg.protection_source['mode'], 'continuation')
        self.assertTrue(seg.protection_source['dual_endpoint'])
        self.assertEqual(seg.protection_source['source']['timeline']['box'], 'a')
        self.assertEqual(seg.protection_source['after_source']['timeline']['box'], 'b')

    def test_timeline_edit_carry_and_flf2va_bridges_set_protection_source(self):
        from h3_continuity import bridges, conditioning, timeline_node
        doc = _parsed([
            dict(id='a', frames=90, prompt='Room', seed=1),
            dict(id='b', frames=90, prompt='Room angle 2', seed=2, cut=True, memory='scene'),
        ])
        # (a) 5f latent-carry edit bridge on 17k+12 (left=6, right=6 => 12f)
        edit_spec = dict(before='b', left=6, right=6, prompt='Pan', seed=5, mode='edit', audio_mode='generate')
        state_edit = bridges.State(bridge=edit_spec, index=1, status='missing')
        fake_srgb = torch.zeros(5, 64, 64, 3)
        fake_lat5 = torch.randn(1, 24, 2, 4, 4)
        with mock.patch.object(conditioning, 'encode', side_effect=lambda plan, *a, **kw: ([], self._empty_latent(plan.generated))), \
                mock.patch.object(timeline_node, '_extract_edit_carry_clip', return_value=(fake_srgb, fake_lat5)), \
                mock.patch.object(timeline_node, '_status', return_value={}):
            out_edit = timeline_node.H3C_Timeline.bridge(
                state_edit, doc, 'seq', self.folder, self.manifest, self.entries, lambda i, e: True,
                self.known, False, object(), object(), object(), 'match', [],
            )
        seg_edit = out_edit.args[3]
        self.assertIsNone(protection.passthrough_reason(seg_edit))
        self.assertEqual(seg_edit.protection_source['mode'], 'continuation')
        self.assertTrue(seg_edit.protection_source['dual_endpoint'])
        self.assertTrue(seg_edit.protection_source['same_scene'])

        # (b) Non-carry flf2va bridge -> mode='cut_memory'
        flf_spec = dict(before='b', frames=20, prompt='Pan', seed=6, mode='flf2va')
        state_flf = bridges.State(bridge=flf_spec, index=1, status='missing')
        with mock.patch.object(conditioning, 'encode', side_effect=lambda plan, *a, **kw: ([], self._empty_latent(plan.generated))), \
                mock.patch.object(timeline_node, '_extract_visible_frame_srgb', return_value=torch.zeros(1, 64, 64, 3)), \
                mock.patch.object(timeline_node, '_status', return_value={}):
            out_flf = timeline_node.H3C_Timeline.bridge(
                state_flf, doc, 'seq', self.folder, self.manifest, self.entries, lambda i, e: True,
                self.known, False, object(), object(), object(), 'match', [],
            )
        seg_flf = out_flf.args[3]
        self.assertIsNone(protection.passthrough_reason(seg_flf))
        self.assertEqual(seg_flf.protection_source['mode'], 'cut_memory')
        self.assertTrue(seg_flf.protection_source['dual_endpoint'])

    def test_timeline_replace_sets_dual_endpoint_protection_source(self):
        from h3_continuity import conditioning, replacement, timeline_node
        doc = _parsed([
            dict(id='a', frames=90, prompt='Room', seed=1),
            dict(id='b', frames=90, prompt='Continue', seed=2),
        ])
        bridge_dict = dict(before='b', left=6, right=6, prompt='Repair', seed=11)
        geom = replacement.geometry(doc, bridge_dict, 39)
        state = types.SimpleNamespace(
            index=1,
            bridge=bridge_dict,
            geometry=geom,
            region='r1',
            recipe='rec1',
        )
        class _FakeVae:
            def decode(self, video):
                return torch.zeros(timing.frames_for_tokens(video.shape[2]), 64, 64, 3)

            def encode(self, pixels):
                return torch.zeros(1, 24, timing.tokens_for_frames(pixels.shape[0]), 4, 4)

        with mock.patch.object(conditioning, 'encode', side_effect=lambda plan, *a, **kw: ([], self._empty_latent(plan.generated))), \
                mock.patch.object(timeline_node, '_status', return_value={}):
            out = timeline_node.H3C_Timeline.replace(
                state, doc, 'seq', self.folder, self.manifest, self.entries, lambda i, e: True,
                self.known, object(), _FakeVae(), object(), 'match', [],
            )
        seg = out.args[3]
        self.assertIsNone(protection.passthrough_reason(seg))
        self.assertEqual(seg.protection_source['status'], 'ready')
        self.assertEqual(seg.protection_source['mode'], 'continuation')
        self.assertTrue(seg.protection_source['dual_endpoint'])
        self.assertTrue(seg.protection_source['same_scene'])

    def test_timeline_layer_with_and_without_visual_memory(self):
        from h3_continuity import conditioning, layers, shot_preview, timeline_node, visual_memory
        layer_backed = dict(id='b2', seed=7, prompt='Alt', first='', last='', previews=[],
                            memory='scene', memories=[], dialogue='cues')
        layer_fresh = dict(id='b3', seed=8, prompt='Fresh', first='', last='', previews=[],
                           memory='off', memories=[], dialogue='cues')
        doc = _parsed([
            dict(id='a', frames=90, prompt='Room', seed=1),
            dict(id='b', frames=90, prompt='Main', seed=2, cut=True, exact=True,
                 layers=[layer_backed, layer_fresh],
                 switch=dict(cuts=[dict(at=30, to='b2'), dict(at=60, to='b3')], fade=6, sound='screen')),
        ], requires=['video-layers-1'])

        def run_layer(item):
            st = layers.State(layer=item, index=1, status='missing')
            with mock.patch.object(conditioning, 'encode', side_effect=lambda plan, *a, **kw: ([], self._empty_latent(plan.generated))), \
                    mock.patch.object(shot_preview, 'add_guides', side_effect=lambda pos, *a, **kw: pos), \
                    mock.patch.object(visual_memory, 'load', return_value=[torch.zeros(1, 24, 2, 4, 4)]), \
                    mock.patch.object(visual_memory, 'load_pixels', return_value=[]), \
                    mock.patch.object(timeline_node, '_status', return_value={}):
                out = timeline_node.H3C_Timeline.layer(
                    st, doc, 'seq', self.folder, self.manifest, self.entries, lambda i, e: True,
                    self.known, self.known, False, lambda v, idx: ({}, {}),
                    object(), object(), object(), [],
                )
            return out.args[3]

        seg_backed = run_layer(layer_backed)
        self.assertIsNone(protection.passthrough_reason(seg_backed))
        self.assertEqual(seg_backed.protection_source['status'], 'ready')
        self.assertEqual(seg_backed.protection_source['mode'], 'cut_memory')
        self.assertEqual(seg_backed.protection_source['source']['timeline']['box'], 'a')

        seg_fresh = run_layer(layer_fresh)
        self.assertIsNotNone(protection.passthrough_reason(seg_fresh))
        self.assertEqual(seg_fresh.protection_source['status'], 'skip')


if __name__ == '__main__':
    unittest.main()
