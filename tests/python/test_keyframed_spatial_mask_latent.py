"""Unit tests for binary H3 latent spatial masking, timeline patch integration, and masked still workflow binding."""

from __future__ import annotations

import io
import json
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

import numpy as np
import torch
from PIL import Image

# Allow running cleanly in environments without a full ComfyUI installation.
if "folder_paths" not in sys.modules:
    _fp = types.ModuleType("folder_paths")
    _fp._out = tempfile.mkdtemp(prefix="h3c_lat_out_")
    _fp._in = tempfile.mkdtemp(prefix="h3c_lat_in_")
    _fp._tmp = tempfile.mkdtemp(prefix="h3c_lat_tmp_")
    _fp.get_output_directory = lambda: _fp._out
    _fp.get_input_directory = lambda: _fp._in
    _fp.get_temp_directory = lambda: _fp._tmp
    _fp.get_directory_by_type = lambda t: {
        "output": _fp.get_output_directory(),
        "input": _fp.get_input_directory(),
        "temp": _fp.get_temp_directory(),
    }.get(t)
    _fp.is_within_directory = (
        lambda base, target: os.path.commonpath([os.path.realpath(base), os.path.realpath(target)])
        == os.path.realpath(base)
    )
    sys.modules["folder_paths"] = _fp

if "comfy" not in sys.modules:
    class _FakeNestedTensor:
        is_nested = True

        def __init__(self, tensors):
            self.tensors = tuple(tensors)

    _comfy = types.ModuleType("comfy")
    _nt = types.ModuleType("comfy.nested_tensor")
    _nt.NestedTensor = _FakeNestedTensor
    _comfy.nested_tensor = _nt
    sys.modules["comfy"] = _comfy
    sys.modules["comfy.nested_tensor"] = _nt
else:
    _nt_mod = sys.modules.get("comfy.nested_tensor")
    _nt_cls = getattr(_nt_mod, "NestedTensor", None) if _nt_mod is not None else None
    try:
        _nt_ok = _nt_cls is not None and bool(getattr(_nt_cls([]), "is_nested", False))
    except Exception:
        _nt_ok = False
    if not _nt_ok:
        class _FakeNestedTensor:
            is_nested = True

            def __init__(self, tensors):
                self.tensors = tuple(tensors)

        if _nt_mod is None:
            _nt_mod = types.ModuleType("comfy.nested_tensor")
            sys.modules["comfy.nested_tensor"] = _nt_mod
            sys.modules["comfy"].nested_tensor = _nt_mod
        _nt_mod.NestedTensor = _FakeNestedTensor

if "comfy_api" not in sys.modules:
    class _CallableType:
        @staticmethod
        def Input(*a, **kw):
            return None

        @staticmethod
        def Output(*a, **kw):
            return None

        def __call__(self, *a, **kw):
            return self

    class _NodeOutput:
        def __init__(self, *args, ui=None):
            self.args = args
            self.ui = ui

    class _DynamicIO:
        ComfyNode = object

        def __getattr__(self, name):
            if name == "NodeOutput":
                return _NodeOutput
            if name == "Schema":
                return lambda *a, **kw: (a, kw)
            return _CallableType()

    _ca = types.ModuleType("comfy_api")
    _ca.__path__ = []
    _latest = types.ModuleType("comfy_api.latest")
    _latest.__path__ = []
    _latest.io = _DynamicIO()
    _latest.ui = types.SimpleNamespace()
    _impl = types.ModuleType("comfy_api.latest._input_impl")
    _impl.__path__ = []
    _vtypes = types.ModuleType("comfy_api.latest._input_impl.video_types")
    _vtypes.set_video_color_properties = lambda *a, **kw: None
    _vtypes.video_stream_color_space = lambda *a, **kw: None
    _ca.latest = _latest
    sys.modules["comfy_api"] = _ca
    sys.modules["comfy_api.latest"] = _latest
    sys.modules["comfy_api.latest._input_impl"] = _impl
    sys.modules["comfy_api.latest._input_impl.video_types"] = _vtypes

if "comfy_extras" not in sys.modules:
    _ce = types.ModuleType("comfy_extras")
    _ce.__path__ = []
    _na = types.ModuleType("comfy_extras.nodes_audio")
    _na.load = lambda *a, **kw: None
    _ce.nodes_audio = _na
    sys.modules["comfy_extras"] = _ce
    sys.modules["comfy_extras.nodes_audio"] = _na

if "comfy_execution" not in sys.modules:
    _cx = types.ModuleType("comfy_execution")
    _cx.__path__ = []
    _gu = types.ModuleType("comfy_execution.graph_utils")
    _gu.ExecutionBlocker = type("ExecutionBlocker", (), {"__init__": lambda self, *a, **kw: None})
    _gu.is_link = lambda value: isinstance(value, list) and len(value) == 2
    _cx.graph_utils = _gu
    sys.modules["comfy_execution"] = _cx
    sys.modules["comfy_execution.graph_utils"] = _gu

if "nodes" not in sys.modules:
    class _FakeInpaintNode:
        @classmethod
        def INPUT_TYPES(cls):
            return {"required": {}, "optional": {"image_1": ("IMAGE",), "mask": ("MASK",)}}

    _nodes = types.ModuleType("nodes")
    _nodes.NODE_CLASS_MAPPINGS = {"CustomInpaintGenerator": _FakeInpaintNode}
    sys.modules["nodes"] = _nodes

import comfy.nested_tensor  # noqa: E402
import folder_paths  # noqa: E402
from h3_continuity import image_recipe, latents, stills, timeline as rules, timeline_node, timing  # noqa: E402


def _png_bytes(img: Image.Image) -> bytes:
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


class BinaryLatentSpatialMaskTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.out_dir = Path(self.tmp.name) / "output"
        self.in_dir = Path(self.tmp.name) / "input"
        self.tmp_dir = Path(self.tmp.name) / "temp"
        for d in (self.out_dir, self.in_dir, self.tmp_dir):
            d.mkdir(parents=True, exist_ok=True)
        self._p1 = mock.patch.object(folder_paths, "get_output_directory", return_value=str(self.out_dir))
        self._p2 = mock.patch.object(folder_paths, "get_input_directory", return_value=str(self.in_dir))
        self._p3 = mock.patch.object(folder_paths, "get_temp_directory", return_value=str(self.tmp_dir))
        self._p1.start()
        self._p2.start()
        self._p3.start()
        self.addCleanup(self._p1.stop)
        self.addCleanup(self._p2.stop)
        self.addCleanup(self._p3.stop)

    def test_project_spatial_mask_to_latent_16x_downsample_dilation_and_temporal_max_pool(self):
        w, h = 64, 64  # 4x4 latent grid
        run_frames = 39  # 12 tokens: (1,4,4,4,4, 1,4,4,4,4, 1,4)
        mask = Image.new("L", (w, h), 0)
        # Single 16x16 cell at latent (y=1, x=0) -> pixels y=[16,32), x=[0,16)
        for y in range(16, 32):
            for x in range(0, 16):
                mask.putpixel((x, y), 255)
        desc = stills.import_mask(_png_bytes(mask))

        # Static mask with feather_px=12 must STILL produce strictly binary {0.0, 1.0} latent mask
        static_sm = {"file": desc, "feather_px": 12, "invert": False}
        lat_mask = latents.project_spatial_mask_to_latent(static_sm, w, h, run_frames)
        self.assertEqual(tuple(lat_mask.shape), (1, 1, timing.tokens_for_frames(run_frames), 4, 4))
        unique_vals = set(lat_mask.unique().tolist())
        self.assertTrue(unique_vals.issubset({0.0, 1.0}))
        self.assertEqual(float(lat_mask[0, 0, 0, 1, 0]), 1.0)
        self.assertEqual(float(lat_mask[0, 0, 0, 0, 0]), 0.0)
        self.assertEqual(float(lat_mask[0, 0, 0, 1, 1]), 0.0)

        # Adding dilation_px=16 expands into neighboring latent cells (0,0), (2,0), (1,1)
        dilated_sm = {"file": desc, "feather_px": 12, "dilation_px": 16, "invert": False}
        dil_mask = latents.project_spatial_mask_to_latent(dilated_sm, w, h, run_frames)
        self.assertTrue(set(dil_mask.unique().tolist()).issubset({0.0, 1.0}))
        self.assertEqual(float(dil_mask[0, 0, 0, 0, 0]), 1.0)
        self.assertEqual(float(dil_mask[0, 0, 0, 1, 1]), 1.0)
        self.assertEqual(float(dil_mask[0, 0, 0, 3, 3]), 0.0)

        # Keyframed mask translating +32px in X between frame 0 and frame 32 activates later X cells in later tokens
        kf_sm = {
            "file": desc,
            "feather_px": 8,
            "invert": False,
            "keyframes": [
                {"frame": 0, "tx": 0, "ty": 0, "sx": 1, "sy": 1, "rot_deg": 0},
                {"frame": 32, "tx": 32, "ty": 0, "sx": 1, "sy": 1, "rot_deg": 0},
            ],
        }
        kf_mask = latents.project_spatial_mask_to_latent(kf_sm, w, h, run_frames, start_clip_frame=0)
        self.assertTrue(set(kf_mask.unique().tolist()).issubset({0.0, 1.0}))
        # Token 0 (frame 0): x=0 active, x=2 inactive
        self.assertEqual(float(kf_mask[0, 0, 0, 1, 0]), 1.0)
        self.assertEqual(float(kf_mask[0, 0, 0, 1, 2]), 0.0)
        # Last token (frames 35..38, clamped to tx=32): x=2 active, x=0 inactive
        self.assertEqual(float(kf_mask[0, 0, -1, 1, 2]), 1.0)
        self.assertEqual(float(kf_mask[0, 0, -1, 1, 0]), 0.0)

    def test_apply_spatial_mask_copies_base_video_and_preserves_prefix_suffix_pins(self):
        tokens = 12  # 39 frames
        h_lat, w_lat = 4, 4
        target_v = torch.zeros((1, 24, tokens, h_lat, w_lat), dtype=torch.float32)
        target_a = torch.zeros((1, 32, 2, 65), dtype=torch.float32)
        base_v = torch.arange(1, 1 + 24 * tokens * h_lat * w_lat, dtype=torch.float32).reshape(
            (1, 24, tokens, h_lat, w_lat)
        )
        # Prefix pin (first 2 tokens) and suffix pin (last 2 tokens) frozen to 0.0
        v_mask = torch.ones((1, 1, tokens, h_lat, w_lat), dtype=torch.float32)
        v_mask[:, :, :2] = 0.0
        v_mask[:, :, -2:] = 0.0
        a_mask = torch.ones((1, 1, 2, 65), dtype=torch.float32)
        a_mask[..., :10] = 0.0

        latent = {
            "samples": comfy.nested_tensor.NestedTensor((target_v, target_a)),
            "noise_mask": comfy.nested_tensor.NestedTensor((v_mask, a_mask)),
        }
        # Deliberately pass fractional spatial_video_mask values to verify strict binarization
        spatial_mask = torch.zeros((1, 1, tokens, h_lat, w_lat), dtype=torch.float32)
        spatial_mask[:, :, :, 1:3, 1:3] = 0.35

        out = latents.apply_spatial_mask(
            latent,
            base_v,
            spatial_mask,
            edit_start_token=2,
            edit_end_token=10,
        )
        out_v, out_a = out["samples"].tensors
        out_vm, out_am = out["noise_mask"].tensors

        # Strictly binary {0.0, 1.0} with zero fractional values
        self.assertTrue(set(out_vm.unique().tolist()).issubset({0.0, 1.0}))
        # Prefix and suffix pins stay strictly 0.0 even inside the spatial mask region
        self.assertEqual(float(out_vm[:, :, :2].max()), 0.0)
        self.assertEqual(float(out_vm[:, :, -2:].max()), 0.0)
        # Edit span inside spatial mask is 1.0, outside spatial mask is 0.0
        self.assertEqual(float(out_vm[:, :, 2:10, 1:3, 1:3].min()), 1.0)
        self.assertEqual(float(out_vm[:, :, 2:10, 0, 0].max()), 0.0)
        # Edit span samples copied from base_video
        self.assertTrue(torch.equal(out_v[:, :, 2:10], base_v[:, :, 2:10]))
        # Prefix/suffix samples untouched (remain zeros from target_v)
        self.assertTrue(torch.equal(out_v[:, :, :2], torch.zeros_like(out_v[:, :, :2])))
        self.assertTrue(torch.equal(out_v[:, :, -2:], torch.zeros_like(out_v[:, :, -2:])))
        # Audio mask preserved unchanged
        self.assertTrue(torch.equal(out_am, a_mask))

    def test_render_ai_chunk_patch_applies_binary_latent_spatial_mask(self):
        w, h = 64, 64
        mask = Image.new("L", (w, h), 0)
        for y in range(16, 48):
            for x in range(16, 48):
                mask.putpixel((x, y), 255)
        mask_desc = stills.import_mask(_png_bytes(mask))

        total_frames = 56  # 17 tokens
        tokens = timing.tokens_for_frames(total_frames)
        ticks = timing.ticks_for_frames(total_frames)
        base_video = torch.full((1, 24, tokens, h // 16, w // 16), 7.5, dtype=torch.float32)
        base_audio = torch.full((1, 32, 2, ticks), 0.25, dtype=torch.float32)

        parsed = rules.parse(json.dumps({
            "version": 1,
            "prompt": "base clip",
            "boxes": [{
                "id": "b1",
                "frames": total_frames,
                "patches": [{
                    "id": "p1",
                    "kind": "ai_chunk",
                    "in_frame": 17,
                    "out_frame": 34,
                    "prompt": "replace prop",
                    "exit_mode": "keep_ending",
                    "ref_mode": "no_video_ref",
                    "spatial_mask": {
                        "file": mask_desc,
                        "feather_px": 10,
                        "invert": False,
                    },
                }],
            }],
        }))
        patch = parsed.patches[0][0]
        base_entry = {
            "stem": "seg_001",
            "index": 1,
            "created": "2026-12-01T00:00:00",
            "frames": total_frames,
            "played": total_frames,
            "context_frames": 0,
            "video": {"file": "seg_001.mp4", "fps": 24},
        }
        manifest = {"segments": [base_entry], "patches": []}
        known = {"width": w, "height": h, "context_frames": 17, "carry_audio": True}

        def _fake_encode_chunk(_prompt, run_frames, *_a, **_kw):
            t = timing.tokens_for_frames(run_frames)
            tk = timing.ticks_for_frames(run_frames)
            v = torch.zeros((1, 24, t, h // 16, w // 16), dtype=torch.float32)
            a = torch.zeros((1, 32, 2, tk), dtype=torch.float32)
            return [[torch.zeros((1, 1)), {}]], {"samples": comfy.nested_tensor.NestedTensor((v, a))}

        with (
            mock.patch.object(timeline_node.stacks, "_resolve_base_entry", return_value=(self.tmp.name, base_entry)),
            mock.patch.object(timeline_node.store, "has_segment_latents", return_value=True),
            mock.patch.object(timeline_node.store, "load_segment_latents", return_value=(base_video, base_audio)),
            mock.patch.object(timeline_node.conditioning, "encode_chunk", side_effect=_fake_encode_chunk),
            mock.patch.object(timeline_node, "_status", return_value={}),
        ):
            out = timeline_node.H3C_Timeline._render_ai_chunk_patch(
                0,
                patch,
                parsed,
                name="seq",
                folder=self.tmp.name,
                manifest=manifest,
                by_index={0: base_entry},
                is_done=set(),
                known=known,
                ref_image_size=768,
                complete=False,
                media=lambda _p, _i: ({}, {}),
                clip=None,
                vae=None,
                audio_vae=None,
                negative=[[torch.zeros((1, 1)), {}]],
            )

        latent_out = out.args[2]
        out_v, _ = latent_out["samples"].tensors
        out_vm, _ = latent_out["noise_mask"].tensors
        self.assertTrue(set(out_vm.unique().tolist()).issubset({0.0, 1.0}))
        # Unmasked corner outside [16,48)x[16,48) is frozen (0.0) and populated from base_video (7.5)
        self.assertEqual(float(out_vm[0, 0, :, 0, 0].max()), 0.0)
        self.assertTrue(torch.allclose(out_v[:, :, :, 0, 0], torch.full_like(out_v[:, :, :, 0, 0], 7.5)))
        # Inside edit span & inside spatial mask [1:3, 1:3] is active (1.0)
        self.assertEqual(float(out_vm[0, 0, :, 1:3, 1:3].max()), 1.0)

    def test_render_ai_chunk_patch_continuing_clip_spatial_mask_origin_uses_eff_base_ctx(self):
        w, h = 64, 64  # 4x4 latent grid
        mask = Image.new("L", (w, h), 0)
        # Single 16x16 cell at latent (y=1, x=0) -> pixels y=[16,32), x=[0,16)
        for y in range(16, 32):
            for x in range(0, 16):
                mask.putpixel((x, y), 255)
        mask_desc = stills.import_mask(_png_bytes(mask))

        # Keyframe translates +32px in X from frame 17 to frame 33 (inside patch [17, 34)).
        kf_spatial_mask = {
            "file": mask_desc,
            "feather_px": 0,
            "invert": False,
            "keyframes": [
                {"frame": 17, "tx": 0, "ty": 0, "sx": 1, "sy": 1, "rot_deg": 0},
                {"frame": 33, "tx": 32, "ty": 0, "sx": 1, "sy": 1, "rot_deg": 0},
            ],
        }

        base_ctx = 39
        played_frames = 51  # continuing clip: base_ctx (39) + 51 = 90 (17*5 + 5)
        parsed = rules.parse(json.dumps({
            "version": 1,
            "prompt": "continuing clip",
            "boxes": [
                {"id": "b0", "frames": 56, "prompt": "intro"},
                {
                    "id": "b1",
                    "frames": played_frames,
                    "prompt": "continuation",
                    "patches": [{
                        "id": "p1",
                        "kind": "ai_chunk",
                        "in_frame": 17,
                        "out_frame": 34,
                        "prompt": "replace prop",
                        "exit_mode": "keep_ending",
                        "ref_mode": "no_video_ref",
                        "spatial_mask": kf_spatial_mask,
                    }],
                },
            ],
        }))
        patch = parsed.patches[1][0]
        base_entry = {
            "stem": "seg_002",
            "index": 2,
            "created": "2026-12-01T00:00:00",
            "frames": base_ctx + played_frames,
            "played": played_frames,
            "context_frames": base_ctx,
            "video": {"file": "seg_002.mp4", "fps": 24},
        }
        manifest = {"segments": [base_entry], "patches": []}
        known = {"width": w, "height": h, "context_frames": 17, "carry_audio": True}

        def _fake_encode_chunk(_prompt, run_frames, *_a, **_kw):
            t = timing.tokens_for_frames(run_frames)
            tk = timing.ticks_for_frames(run_frames)
            v = torch.zeros((1, 24, t, h // 16, w // 16), dtype=torch.float32)
            a = torch.zeros((1, 32, 2, tk), dtype=torch.float32)
            return [[torch.zeros((1, 1)), {}]], {"samples": comfy.nested_tensor.NestedTensor((v, a))}

        # 1. Continuing clip missing saved latents (base_is_imported=True):
        #    resolve_visual_patch_latents pads played_frames (51 -> 56) onto the 17k+5 grid
        #    and calls patches.compute_window(..., context_frames=0), so output_start_l=0
        #    and start_clip_frame must be 0 (NOT -base_ctx = -39).
        fallback_win = timeline_node.patches.compute_window(
            rendered_frames=56,
            context_frames=0,
            in_frame=patch["in_frame"],
            out_frame=patch["out_frame"],
            exit_mode="keep_ending",
            carry_budget=17,
            max_frames=parsed.max_frames,
        )
        self.assertEqual(fallback_win.output_start_l, 0)
        fb_tokens = timing.tokens_for_frames(fallback_win.output_end_l - fallback_win.output_start_l)
        fb_ticks = timing.ticks_for_frames(fallback_win.output_end_l - fallback_win.output_start_l)
        fb_video = torch.full((1, 24, fb_tokens, h // 16, w // 16), 3.0, dtype=torch.float32)
        fb_audio = torch.full((1, 32, 2, fb_ticks), 0.1, dtype=torch.float32)

        with (
            mock.patch.object(timeline_node.stacks, "_resolve_base_entry", return_value=(self.tmp.name, base_entry)),
            mock.patch.object(timeline_node.store, "has_segment_latents", return_value=False),
            mock.patch.object(timeline_node.store, "has_segment_media", return_value=True),
            mock.patch.object(
                timeline_node.imported_videos,
                "resolve_visual_patch_latents",
                return_value=(fb_video, fb_audio, fallback_win, False),
            ),
            mock.patch.object(timeline_node.conditioning, "encode_chunk", side_effect=_fake_encode_chunk),
            mock.patch.object(timeline_node, "_status", return_value={}),
            mock.patch.object(
                timeline_node.latents,
                "project_spatial_mask_to_latent",
                wraps=latents.project_spatial_mask_to_latent,
            ) as spy_proj,
        ):
            out_fb = timeline_node.H3C_Timeline._render_ai_chunk_patch(
                1,
                patch,
                parsed,
                name="seq",
                folder=self.tmp.name,
                manifest=manifest,
                by_index={1: base_entry},
                is_done=set(),
                known=known,
                ref_image_size=768,
                complete=False,
                media=lambda _p, _i: ({}, {}),
                clip=None,
                vae=None,
                audio_vae=None,
                negative=[[torch.zeros((1, 1)), {}]],
            )

        self.assertEqual(spy_proj.call_count, 1)
        self.assertEqual(spy_proj.call_args.kwargs["start_clip_frame"], 0)
        self.assertEqual(out_fb.args[3].context_frames, 0)
        out_fb_vm, _ = out_fb.args[2]["noise_mask"].tensors
        self.assertTrue(set(out_fb_vm.unique().tolist()).issubset({0.0, 1.0}))
        # With start_clip_frame=0, frame 33 (tx=+32px -> latent x=2) is active in the edit span;
        # a -base_ctx (-39) shift would clamp all edit frames to frame 17 (tx=0) and leave x=2 at 0.0.
        self.assertEqual(float(out_fb_vm[0, 0, :, 1, 2].max()), 1.0)

        # 2. Native continuing clip with saved latents (base_is_imported=False):
        #    start_clip_frame remains window.output_start_l - base_ctx and context_frames remains base_ctx.
        native_total = base_ctx + played_frames
        nat_tokens = timing.tokens_for_frames(native_total)
        nat_ticks = timing.ticks_for_frames(native_total)
        nat_video = torch.full((1, 24, nat_tokens, h // 16, w // 16), 5.0, dtype=torch.float32)
        nat_audio = torch.full((1, 32, 2, nat_ticks), 0.2, dtype=torch.float32)
        native_win = timeline_node.patches.compute_window(
            rendered_frames=timing.frames_for_tokens(nat_tokens) - base_ctx,
            context_frames=base_ctx,
            in_frame=patch["in_frame"],
            out_frame=patch["out_frame"],
            exit_mode="keep_ending",
            carry_budget=17,
            max_frames=parsed.max_frames,
        )

        with (
            mock.patch.object(timeline_node.stacks, "_resolve_base_entry", return_value=(self.tmp.name, base_entry)),
            mock.patch.object(timeline_node.store, "has_segment_latents", return_value=True),
            mock.patch.object(timeline_node.store, "load_segment_latents", return_value=(nat_video, nat_audio)),
            mock.patch.object(timeline_node.conditioning, "encode_chunk", side_effect=_fake_encode_chunk),
            mock.patch.object(timeline_node, "_status", return_value={}),
            mock.patch.object(
                timeline_node.latents,
                "project_spatial_mask_to_latent",
                wraps=latents.project_spatial_mask_to_latent,
            ) as spy_proj_native,
        ):
            out_native = timeline_node.H3C_Timeline._render_ai_chunk_patch(
                1,
                patch,
                parsed,
                name="seq",
                folder=self.tmp.name,
                manifest=manifest,
                by_index={1: base_entry},
                is_done=set(),
                known=known,
                ref_image_size=768,
                complete=False,
                media=lambda _p, _i: ({}, {}),
                clip=None,
                vae=None,
                audio_vae=None,
                negative=[[torch.zeros((1, 1)), {}]],
            )

        self.assertEqual(spy_proj_native.call_count, 1)
        self.assertEqual(spy_proj_native.call_args.kwargs["start_clip_frame"], native_win.output_start_l - base_ctx)
        self.assertEqual(out_native.args[3].context_frames, base_ctx)

    def test_still_workflow_mask_binding_wires_h3c_mask_nodes(self):
        w, h = 64, 64
        mask = Image.new("L", (w, h), 0)
        for y in range(16, 48):
            for x in range(16, 48):
                mask.putpixel((x, y), 255)
        mask_desc = stills.import_mask(_png_bytes(mask))
        mask_ref = stills.pin_image(mask_desc)

        workflow = {
            "api": {
                "1": {
                    "class_type": "CustomInpaintGenerator",
                    "inputs": {
                        "prompt": "",
                        "seed": 1,
                        "width": 512,
                        "height": 512,
                        "image_1": None,
                        "mask": None,
                    },
                },
            }
        }
        recipe = {
            "version": 2,
            "adapter": "pixels",
            "label": "Inpaint Test",
            "output": ["1", 0],
            "reference_limit": 1,
            "reference_label": "<Picture {index}>",
            "bindings": {
                "prompt": {"node": "1", "input": "prompt"},
                "seed": {"node": "1", "input": "seed"},
                "size": {
                    "width": [{"node": "1", "input": "width"}],
                    "height": [{"node": "1", "input": "height"}],
                },
                "references": [{"node": "1", "input": "image_1"}],
                "mask": {"node": "1", "input": "mask"},
            },
        }
        body = {
            "recipe": recipe,
            "workflow": workflow,
            "prompt": "fix the sign",
            "seed": 42,
            "size": {"width": 512, "height": 512},
            "box": "b1",
            "target": {"kind": "patch_frame", "patch": "p1", "frame": 10},
            "_patch_mask_ref": mask_ref,
        }
        nodes_mod = sys.modules.get("nodes")
        if nodes_mod is not None and hasattr(nodes_mod, "NODE_CLASS_MAPPINGS"):
            class _FakeInpaintNode:
                @classmethod
                def INPUT_TYPES(cls):
                    return {
                        "required": {"prompt": ("STRING",), "seed": ("INT",), "width": ("INT",), "height": ("INT",)},
                        "optional": {"image_1": ("IMAGE",), "mask": ("MASK",)},
                    }
            with mock.patch.dict(nodes_mod.NODE_CLASS_MAPPINGS, {"CustomInpaintGenerator": _FakeInpaintNode}):
                prepared = image_recipe.prepare(recipe, workflow, body, [])
        else:
            prepared = image_recipe.prepare(recipe, workflow, body, [])
        self.assertTrue(prepared["ok"])
        graph = prepared["prompt"]
        self.assertIn("h3c_still_mask_source", graph)
        self.assertEqual(graph["h3c_still_mask_source"]["class_type"], "H3C_StillImageSource")
        self.assertIn("h3c_still_mask", graph)
        self.assertEqual(graph["h3c_still_mask"]["class_type"], "ImageToMask")
        self.assertEqual(graph["1"]["inputs"]["mask"], ["h3c_still_mask", 0])

    def test_project_spatial_mask_to_latent_caches_by_resolved_transform_and_bounds_memory(self):
        from collections import OrderedDict
        from h3_continuity import stacks

        w, h = 64, 64  # 4x4 latent grid
        run_frames = 124  # 17*7+5 = 124 frames (37 tokens on the (1,4,4,4,4) grid)
        mask = Image.new("L", (w, h), 0)
        for y in range(16, 32):
            for x in range(8, 24):
                mask.putpixel((x, y), 255)
        desc = stills.import_mask(_png_bytes(mask))

        def _uncached_reference(sm: dict) -> torch.Tensor:
            tokens = timing.tokens_for_frames(run_frames)
            h_lat, w_lat = h // 16, w // 16
            grid = np.zeros((1, 1, tokens, h_lat, w_lat), dtype=np.float32)
            run_frame = 0
            for token_idx in range(tokens):
                bucket_len = timing.FRAME_PER_TOKEN[token_idx % 5]
                bucket_max = np.zeros((h_lat, w_lat), dtype=np.float32)
                for offset in range(bucket_len):
                    luma = stacks.evaluate_spatial_mask_luma(
                        sm, w, h, frame=run_frame + offset, apply_feather=False, apply_dilation=True, _image_cache=None
                    )
                    arr = np.asarray(luma, dtype=np.uint8)
                    pooled = arr.reshape(h_lat, 16, w_lat, 16).max(axis=(1, 3))
                    np.maximum(bucket_max, (pooled > 0).astype(np.float32), out=bucket_max)
                grid[0, 0, token_idx] = (bucket_max > 0.0).astype(np.float32)
                run_frame += bucket_len
            return torch.from_numpy(grid)

        # 1. Held single keyframe across 121 frames: _dilate_mask_array runs once total
        held_sm = {
            "file": desc,
            "feather_px": 6,
            "dilation_px": 4,
            "invert": False,
            "keyframes": [{"frame": 60, "tx": 8, "ty": 0, "sx": 1.0, "sy": 1.0, "rot_deg": 0}],
        }
        expected_held = _uncached_reference(held_sm)
        with mock.patch.object(stacks, "_dilate_mask_array", wraps=stacks._dilate_mask_array) as spy_dilate:
            actual_held = latents.project_spatial_mask_to_latent(held_sm, w, h, run_frames, start_clip_frame=0)
            self.assertEqual(spy_dilate.call_count, 1)
        self.assertTrue(torch.equal(actual_held, expected_held))

        # 2. Clamped keyframes at frames 40 and 44 across 121 frames -> 5 unique resolved transforms
        clamped_sm = {
            "file": desc,
            "feather_px": 6,
            "dilation_px": 4,
            "invert": False,
            "keyframes": [
                {"frame": 44, "tx": 24, "ty": 0, "sx": 1.0, "sy": 1.0, "rot_deg": 0},
                {"frame": 40, "tx": 0, "ty": 0, "sx": 1.0, "sy": 1.0, "rot_deg": 0},
            ],
        }
        expected_clamped = _uncached_reference(clamped_sm)
        with mock.patch.object(stacks, "_dilate_mask_array", wraps=stacks._dilate_mask_array) as spy_dilate:
            actual_clamped = latents.project_spatial_mask_to_latent(clamped_sm, w, h, run_frames, start_clip_frame=0)
            self.assertEqual(spy_dilate.call_count, 5)
        self.assertTrue(torch.equal(actual_clamped, expected_clamped))

        # 3. 121 continuously animated frames: bounded LRU cache never exceeds EVALUATED_MASK_CACHE_MAX_ENTRIES
        anim_sm = {
            "file": desc,
            "feather_px": 6,
            "dilation_px": 4,
            "invert": False,
            "keyframes": [
                {"frame": 0, "tx": 0, "ty": 0, "sx": 1.0, "sy": 1.0, "rot_deg": 0},
                {"frame": 120, "tx": 32, "ty": 8, "sx": 1.1, "sy": 1.0, "rot_deg": 10},
            ],
        }
        expected_anim = _uncached_reference(anim_sm)
        slice_cache: OrderedDict = OrderedDict()
        actual_anim = latents.project_spatial_mask_to_latent(
            anim_sm, w, h, run_frames, start_clip_frame=0, _slice_cache=slice_cache
        )
        self.assertTrue(torch.equal(actual_anim, expected_anim))
        self.assertLessEqual(len(slice_cache), stacks.EVALUATED_MASK_CACHE_MAX_ENTRIES)
        self.assertGreater(len(slice_cache), 0)
        for cached_arr in slice_cache.values():
            self.assertFalse(cached_arr.flags.writeable)


if __name__ == "__main__":
    unittest.main()
