"""Unit tests for feathered 2D spatial mask compositing across patches, stills, shot_preview, and stacks."""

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
from PIL import Image

# Allow running cleanly in environments without a full ComfyUI installation.
if "folder_paths" not in sys.modules:
    _fp = types.ModuleType("folder_paths")
    _fp._out = tempfile.mkdtemp(prefix="h3c_mask_out_")
    _fp._in = tempfile.mkdtemp(prefix="h3c_mask_in_")
    _fp._tmp = tempfile.mkdtemp(prefix="h3c_mask_tmp_")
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

if "torch" not in sys.modules:
    _torch = types.ModuleType("torch")
    _torch.__path__ = []
    _torch.Tensor = type("Tensor", (), {})
    _torch.dtype = type("dtype", (), {})
    _torch.device = type("device", (), {})
    _torch.float32 = "float32"
    _torch.tensor = lambda data, *a, **kw: np.asarray(data, dtype=np.float32)
    _nn = types.ModuleType("torch.nn")
    _nn.__path__ = []
    _nn.Module = object
    _fn = types.ModuleType("torch.nn.functional")
    _nn.functional = _fn
    _torch.nn = _nn
    sys.modules["torch"] = _torch
    sys.modules["torch.nn"] = _nn
    sys.modules["torch.nn.functional"] = _fn
    if "safetensors.torch" not in sys.modules:
        _st_torch = types.ModuleType("safetensors.torch")
        _st_torch.save_file = lambda *a, **kw: None
        _st_torch.load_file = lambda *a, **kw: {}
        sys.modules["safetensors.torch"] = _st_torch

if "comfy" not in sys.modules:
    _comfy = types.ModuleType("comfy")
    _nt = types.ModuleType("comfy.nested_tensor")
    _nt.NestedTensor = type("NestedTensor", (), {})
    _comfy.nested_tensor = _nt
    sys.modules["comfy"] = _comfy
    sys.modules["comfy.nested_tensor"] = _nt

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

    class _DynamicIO:
        ComfyNode = object

        def __getattr__(self, name):
            if name in ("Schema", "NodeOutput"):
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
    _gu.is_link = lambda v: isinstance(v, list) and len(v) == 2
    _cx.graph_utils = _gu
    sys.modules["comfy_execution"] = _cx
    sys.modules["comfy_execution.graph_utils"] = _gu

import folder_paths  # noqa: E402
from h3_continuity import patches, shot_preview, stacks, stills, timeline as rules  # noqa: E402


def _png_bytes(img: Image.Image) -> bytes:
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


class SpatialMaskSchemaAndEligibilityTests(unittest.TestCase):
    def test_parse_spatial_mask_on_visual_patches_and_clear_on_non_visual(self):
        parsed = patches.parse_patches({
            "frames": 124,
            "patches": [
                {
                    "id": "p_ai",
                    "kind": "ai_chunk",
                    "in_frame": 10,
                    "out_frame": 40,
                    "spatial_mask": {
                        "file": {"filename": "mask_abc.png", "subfolder": "h3_previews", "type": "output"},
                        "feather_px": 16,
                        "invert": True,
                        "bbox": [0.1, 0.2, 0.5, 0.6],
                    },
                },
                {
                    "id": "p_kf",
                    "kind": "keyframe_chunk",
                    "in_frame": 40,
                    "out_frame": 80,
                    "guide_frame": 50,
                    "spatial_mask": {
                        "file": {"filename": "mask_kf.png", "subfolder": "h3_previews", "type": "output"},
                        "feather_px": 0,
                        "invert": False,
                    },
                },
                {
                    "id": "p_aud",
                    "kind": "audio_patch",
                    "in_frame": 0,
                    "out_frame": 10,
                    "audio_mode": "mute",
                    "spatial_mask": {
                        "file": {"filename": "mask_ignored.png", "subfolder": "h3_previews", "type": "output"},
                        "feather_px": 8,
                        "invert": False,
                    },
                },
                {
                    "id": "p_take",
                    "kind": "take",
                    "in_frame": 80,
                    "out_frame": 100,
                    "source_take": "2026-12-01T00:00:00",
                    "spatial_mask": {
                        "file": {"filename": "mask_ignored2.png", "subfolder": "h3_previews", "type": "output"},
                        "feather_px": 8,
                        "invert": False,
                    },
                },
            ],
        })
        self.assertEqual(
            parsed[0]["spatial_mask"],
            {
                "file": {"filename": "mask_abc.png", "subfolder": "h3_previews", "type": "output"},
                "feather_px": 16,
                "invert": True,
                "bbox": [0.1, 0.2, 0.5, 0.6],
            },
        )
        self.assertEqual(
            parsed[1]["spatial_mask"],
            {
                "file": {"filename": "mask_kf.png", "subfolder": "h3_previews", "type": "output"},
                "feather_px": 0,
                "invert": False,
            },
        )
        self.assertIsNone(parsed[2]["spatial_mask"])
        self.assertIsNone(parsed[3]["spatial_mask"])

    def test_reject_invalid_spatial_mask_payloads(self):
        base = {"id": "p1", "kind": "ai_chunk", "in_frame": 0, "out_frame": 30}
        good_file = {"filename": "mask_ok.png", "subfolder": "h3_previews", "type": "output"}
        bad_masks = [
            "not-a-dict",
            {"feather_px": 8},  # missing file
            {"file": {"filename": "../evil.png", "subfolder": "h3_previews", "type": "output"}},
            {"file": {"filename": "a/b.png", "subfolder": "h3_previews", "type": "output"}},
            {"file": {"filename": "mask.png", "subfolder": "../etc", "type": "output"}},
            {"file": {"filename": "mask.png", "subfolder": "h3_previews", "type": "invalid_root"}},
            {"file": good_file, "feather_px": -1},
            {"file": good_file, "feather_px": patches.MAX_MASK_FEATHER_PX + 1},
            {"file": good_file, "feather_px": True},
            {"file": good_file, "feather_px": float("nan")},
            {"file": good_file, "feather_px": float("inf")},
            {"file": good_file, "invert": "yes"},
            {"file": good_file, "bbox": [0.0, 0.0, 0.5]},
            {"file": good_file, "bbox": [-0.1, 0.0, 0.5, 0.5]},
            {"file": good_file, "bbox": [0.0, 0.0, 0.0, 0.5]},
            {"file": good_file, "bbox": [0.0, 0.0, 1.5, 0.5]},
        ]
        for bad in bad_masks:
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    patches.parse_patches({"frames": 60, "patches": [{**base, "spatial_mask": bad}]})

    def test_backward_compatibility_without_spatial_mask(self):
        parsed = patches.parse_patches({
            "frames": 60,
            "patches": [{"id": "p_legacy", "kind": "ai_chunk", "in_frame": 0, "out_frame": 30}],
        })
        self.assertIsNone(parsed[0]["spatial_mask"])

    def test_flatten_eligibility_requires_gpu_for_active_spatial_mask(self):
        mask = {
            "file": {"filename": "mask_1.png", "subfolder": "h3_previews", "type": "output"},
            "feather_px": 12,
            "invert": False,
        }
        with tempfile.TemporaryDirectory() as tmp:
            clip_dir = Path(tmp)
            (clip_dir / "base.mp4").write_bytes(b"base")
            (clip_dir / "patch.mp4").write_bytes(b"patch")
            (clip_dir / "seg_001.safetensors").write_bytes(b"s")
            (clip_dir / "patch_001.safetensors").write_bytes(b"p")
            main_entry = {
                "stem": "seg_001",
                "index": 1,
                "timeline": {"box": "b1"},
                "created": "2026-12-01T00:00:00",
                "frames": 56,
                "context_frames": 0,
                "video": {"file": "base.mp4", "fps": 24},
            }
            patch_entry = {
                "stem": "patch_001",
                "created": "2026-12-01T00:01:00",
                "patch": "p1",
                "base_take": "2026-12-01T00:00:00",
                "frames": 56,
                "played": 56,
                "context_frames": 0,
                "video": {"file": "patch.mp4", "fps": 24},
            }
            manifest = {"segments": [main_entry], "patches": [patch_entry]}

            def _tl(patch_obj):
                return rules.parse(json.dumps({
                    "version": 1,
                    "prompt": "",
                    "boxes": [{"id": "b1", "frames": 56, "patches": [patch_obj]}],
                }))

            # Full-clip unmasked AI patch -> instant
            with mock.patch.object(patches, "_entry_latent_shape", return_value=(1, 24, 4, 4, 4)):
                res_unmasked = patches.flatten_eligibility(
                    _tl({"id": "p1", "kind": "ai_chunk", "in_frame": 0, "out_frame": 56, "fade_in": 0, "fade_out": 0}),
                    0,
                    str(clip_dir),
                    manifest,
                )
                self.assertEqual(res_unmasked.mode, "instant")

                # Full-clip spatially masked AI patch -> gpu
                res_masked = patches.check_flatten_eligibility(
                    _tl({"id": "p1", "kind": "ai_chunk", "in_frame": 0, "out_frame": 56, "fade_in": 0, "fade_out": 0, "spatial_mask": mask}),
                    0,
                    str(clip_dir),
                    manifest,
                )
                self.assertEqual(res_masked.mode, "gpu")
                self.assertIn("spatial mask", res_masked.reason.lower())

                # Bypassed spatially masked patch -> instant
                res_bypassed = patches.flatten_eligibility(
                    _tl({
                        "id": "p1",
                        "kind": "ai_chunk",
                        "in_frame": 0,
                        "out_frame": 56,
                        "fade_in": 0,
                        "fade_out": 0,
                        "bypass": True,
                        "spatial_mask": mask,
                    }),
                    0,
                    str(clip_dir),
                    manifest,
                )
                self.assertEqual(res_bypassed.mode, "instant")


class MaskUploadAndCompositingTests(unittest.TestCase):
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

    def test_import_mask_writes_grayscale_png_and_resolves_safely(self):
        # RGBA image with a white opaque rectangle in the middle over transparent background.
        rgba = Image.new("RGBA", (64, 64), (255, 255, 255, 0))
        for y in range(20, 44):
            for x in range(20, 44):
                rgba.putpixel((x, y), (255, 255, 255, 255))
        desc = stills.import_mask(_png_bytes(rgba))
        self.assertEqual(desc["subfolder"], "h3_previews")
        self.assertEqual(desc["type"], "output")
        self.assertTrue(desc["filename"].startswith("mask_"))
        self.assertTrue(desc["filename"].endswith(".png"))

        resolved = shot_preview.resolve_patch_mask_path(desc)
        self.assertTrue(os.path.isfile(resolved))
        with Image.open(resolved) as loaded:
            self.assertEqual(loaded.mode, "L")
            self.assertEqual(loaded.size, (64, 64))
            self.assertEqual(loaded.getpixel((0, 0)), 0)
            self.assertEqual(loaded.getpixel((32, 32)), 255)

        # Path traversal must be rejected
        with self.assertRaises(ValueError):
            shot_preview.resolve_patch_mask_path({"filename": "../escape.png", "subfolder": "h3_previews", "type": "output"})
        with self.assertRaises(ValueError):
            shot_preview.resolve_patch_mask_path({"filename": "missing.png", "subfolder": "h3_previews", "type": "output"})

    def test_8bit_and_10bit_yuv420_feathered_compositing_bit_identical_outside_mask(self):
        w, h = 64, 64
        mask = Image.new("L", (w, h), 0)
        for y in range(20, 44):
            for x in range(20, 44):
                mask.putpixel((x, y), 255)
        desc = stills.import_mask(_png_bytes(mask))

        spatial_mask = {"file": desc, "feather_px": 4, "invert": False}
        alpha = stacks._load_spatial_mask_yuv420(spatial_mask, w, h)
        self.assertEqual(alpha.shape, (h * 3 // 2, w))
        self.assertEqual(alpha.dtype, np.float32)

        # Corners far outside blur support must be strictly 0.0 in Y and UV
        self.assertEqual(float(alpha[0, 0]), 0.0)
        self.assertEqual(float(alpha[h, 0]), 0.0)
        # Center well inside mask must be 1.0
        self.assertEqual(float(alpha[32, 32]), 1.0)
        # Feather boundary must contain fractional values strictly between 0 and 1
        edge_slice = alpha[16:24, 32]
        self.assertTrue(np.any((edge_slice > 0.05) & (edge_slice < 0.95)))

        # 8-bit SDR yuv420p compositing
        base_8 = np.full((h * 3 // 2, w), 37, dtype=np.uint8)
        patch_8 = np.full((h * 3 // 2, w), 219, dtype=np.uint8)
        out_8 = np.rint(stacks._blend_patch_yuv(base_8, patch_8, 1.0, alpha)).clip(0, 255).astype(np.uint8)
        self.assertTrue(np.array_equal(out_8[alpha == 0.0], base_8[alpha == 0.0]))
        self.assertTrue(np.array_equal(out_8[alpha == 1.0], patch_8[alpha == 1.0]))
        self.assertGreater(int(out_8[20, 32]), 37)
        self.assertLess(int(out_8[20, 32]), 219)

        # 10-bit HDR yuv420p10le compositing
        base_10 = np.full((h * 3 // 2, w), 148, dtype=np.uint16)
        patch_10 = np.full((h * 3 // 2, w), 876, dtype=np.uint16)
        out_10 = np.rint(stacks._blend_patch_yuv(base_10, patch_10, 1.0, alpha)).clip(0, 1023).astype(np.uint16)
        self.assertTrue(np.array_equal(out_10[alpha == 0.0], base_10[alpha == 0.0]))
        self.assertTrue(np.array_equal(out_10[alpha == 1.0], patch_10[alpha == 1.0]))
        self.assertGreater(int(out_10[20, 32]), 148)
        self.assertLess(int(out_10[20, 32]), 876)

        # Temporal _patch_weight multiplies spatial alpha (e.g., 0.5 at fade boundary)
        out_half = np.rint(stacks._blend_patch_yuv(base_8, patch_8, 0.5, alpha)).clip(0, 255).astype(np.uint8)
        self.assertEqual(int(out_half[0, 0]), 37)
        self.assertEqual(int(out_half[32, 32]), round(37 * 0.5 + 219 * 0.5))

        # Invert swaps inside and outside
        inv_alpha = stacks._load_spatial_mask_yuv420({**spatial_mask, "invert": True}, w, h)
        self.assertEqual(float(inv_alpha[0, 0]), 1.0)
        self.assertEqual(float(inv_alpha[32, 32]), 0.0)

    def test_single_pass_bypass_and_sources_cache_invalidation(self):
        mask = Image.new("L", (32, 32), 255)
        desc = stills.import_mask(_png_bytes(mask))

        clip_dir = Path(self.tmp.name) / "clip"
        clip_dir.mkdir(parents=True, exist_ok=True)
        base_vid = clip_dir / "base.mp4"
        patch_vid = clip_dir / "patch.mp4"
        base_vid.write_bytes(b"base-video-bytes")
        patch_vid.write_bytes(b"patch-video-bytes")

        main_entry = {"stem": "seg_001", "created": "2026-12-01T00:00:00", "frames": 56, "video": {"file": "base.mp4", "fps": 24}}
        patch_entry = {
            "stem": "patch_001",
            "created": "2026-12-01T00:01:00",
            "patch": "p1",
            "base_take": "2026-12-01T00:00:00",
            "frames": 56,
            "played": 56,
            "video": {"file": "patch.mp4", "fps": 24},
        }
        manifest = {"segments": [main_entry], "patches": [patch_entry]}

        def _tl(spatial_mask):
            doc = json.dumps({
                "version": 1,
                "prompt": "",
                "boxes": [{
                    "id": "b1",
                    "frames": 56,
                    "patches": [{
                        "id": "p1",
                        "kind": "ai_chunk",
                        "in_frame": 0,
                        "out_frame": 56,
                        "fade_in": 0,
                        "fade_out": 0,
                        "audio_mode": "regenerate",
                        **({"spatial_mask": spatial_mask} if spatial_mask is not None else {}),
                    }],
                }],
            })
            return rules.parse(doc)

        # Without spatial_mask, full-clip patch qualifies for single-pass shortcut
        tl_unmasked = _tl(None)
        active_unmasked = stacks._active_patches(str(clip_dir), tl_unmasked, manifest, 0, main_entry)
        self.assertIsNotNone(stacks._single_pass_patch(tl_unmasked, 0, None, active_unmasked, 56))

        # With spatial_mask, single-pass shortcut MUST be bypassed
        tl_masked_f0 = _tl({"file": desc, "feather_px": 0, "invert": False})
        active_masked_f0 = stacks._active_patches(str(clip_dir), tl_masked_f0, manifest, 0, main_entry)
        self.assertIsNone(stacks._single_pass_patch(tl_masked_f0, 0, None, active_masked_f0, 56))

        # Changing feather_px or invert must invalidate stacks.sources() fingerprint
        tl_masked_f12 = _tl({"file": desc, "feather_px": 12, "invert": False})
        tl_masked_inv = _tl({"file": desc, "feather_px": 12, "invert": True})
        s0 = stacks.sources(str(clip_dir), tl_masked_f0, 0, main_entry, manifest=manifest)
        s12 = stacks.sources(str(clip_dir), tl_masked_f12, 0, main_entry, manifest=manifest)
        sinv = stacks.sources(str(clip_dir), tl_masked_inv, 0, main_entry, manifest=manifest)
        self.assertIsNotNone(s0)
        self.assertNotEqual(s0, s12)
        self.assertNotEqual(s12, sinv)

        # Changing dilation_px or keyframes must invalidate stacks.sources() fingerprint
        tl_dil = _tl({"file": desc, "feather_px": 12, "dilation_px": 8, "invert": True})
        tl_kf1 = _tl({
            "file": desc,
            "feather_px": 12,
            "dilation_px": 8,
            "invert": True,
            "keyframes": [
                {"frame": 0, "tx": 0, "ty": 0, "sx": 1, "sy": 1, "rot_deg": 0},
                {"frame": 50, "tx": 10, "ty": 0, "sx": 1, "sy": 1, "rot_deg": 0},
            ],
        })
        tl_kf2 = _tl({
            "file": desc,
            "feather_px": 12,
            "dilation_px": 8,
            "invert": True,
            "keyframes": [
                {"frame": 0, "tx": 0, "ty": 0, "sx": 1, "sy": 1, "rot_deg": 0},
                {"frame": 50, "tx": 24, "ty": -6, "sx": 1.2, "sy": 1.0, "rot_deg": 5},
            ],
        })
        sdil = stacks.sources(str(clip_dir), tl_dil, 0, main_entry, manifest=manifest)
        skf1 = stacks.sources(str(clip_dir), tl_kf1, 0, main_entry, manifest=manifest)
        skf2 = stacks.sources(str(clip_dir), tl_kf2, 0, main_entry, manifest=manifest)
        self.assertNotEqual(sinv, sdil)
        self.assertNotEqual(sdil, skf1)
        self.assertNotEqual(skf1, skf2)

    def test_keyframed_affine_mask_validation_and_per_frame_yuv_compositing(self):
        w, h = 64, 64
        mask = Image.new("L", (w, h), 0)
        for y in range(24, 40):
            for x in range(24, 40):
                mask.putpixel((x, y), 255)
        desc = stills.import_mask(_png_bytes(mask))

        # Validation accepts unsorted keyframes + dilation_px and sorts them ascending
        parsed = patches.parse_patches({
            "frames": 60,
            "patches": [{
                "id": "p_anim",
                "kind": "ai_chunk",
                "in_frame": 10,
                "out_frame": 50,
                "spatial_mask": {
                    "file": desc,
                    "feather_px": 0,
                    "dilation_px": 6,
                    "invert": False,
                    "keyframes": [
                        {"frame": 30, "tx": 16, "ty": 0, "sx": 1.0, "sy": 1.0, "rot_deg": 0.0},
                        {"frame": 10, "tx": 0, "ty": 0},
                    ],
                },
            }],
        })
        sm = parsed[0]["spatial_mask"]
        self.assertEqual(sm["dilation_px"], 6)
        self.assertEqual([kf["frame"] for kf in sm["keyframes"]], [10, 30])

        # Reject invalid keyframe bounds, duplicate frames, non-numeric transforms, non-positive scale, bad dilation
        bad_cases = [
            {"file": desc, "dilation_px": -1},
            {"file": desc, "dilation_px": patches.MAX_MASK_DILATION_PX + 1},
            {"file": desc, "dilation_px": True},
            {"file": desc, "keyframes": "not-a-list"},
            {"file": desc, "keyframes": [{"frame": 5}]},  # < in_frame=10
            {"file": desc, "keyframes": [{"frame": 50}]},  # >= out_frame=50
            {"file": desc, "keyframes": [{"frame": 10}, {"frame": 10}]},
            {"file": desc, "keyframes": [{"frame": 10, "tx": "bad"}]},
            {"file": desc, "keyframes": [{"frame": 10, "sx": 0}]},
            {"file": desc, "keyframes": [{"frame": 10, "sy": -0.5}]},
            {"file": desc, "keyframes": [{"frame": 10, "rot_deg": float("nan")}]},
            {"file": desc, "keyframes": [{"frame": 10, "file": {"filename": "../evil.png", "subfolder": "h3_previews", "type": "output"}}]},
        ]
        for bad in bad_cases:
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    patches.parse_patches({
                        "frames": 60,
                        "patches": [{"id": "p_bad", "kind": "ai_chunk", "in_frame": 10, "out_frame": 50, "spatial_mask": bad}],
                    })

        # Per-frame affine evaluation shifts the active alpha region smoothly across frames
        cache = {}
        alpha_f10 = stacks._load_spatial_mask_yuv420(sm, w, h, frame=10, _image_cache=cache)
        alpha_f20 = stacks._load_spatial_mask_yuv420(sm, w, h, frame=20, _image_cache=cache)
        alpha_f30 = stacks._load_spatial_mask_yuv420(sm, w, h, frame=30, _image_cache=cache)
        self.assertFalse(np.array_equal(alpha_f10, alpha_f20))
        self.assertFalse(np.array_equal(alpha_f20, alpha_f30))
        # At frame 10 (tx=0): center (32, 32) active, (32, 48) inactive
        self.assertEqual(float(alpha_f10[32, 32]), 1.0)
        self.assertEqual(float(alpha_f10[32, 48]), 0.0)
        # At frame 20 (tx=8): center shifted to x=40 -> (32, 40) active, (32, 24) inactive
        self.assertEqual(float(alpha_f20[32, 40]), 1.0)
        self.assertEqual(float(alpha_f20[32, 24]), 0.0)
        # At frame 30 (tx=16): center shifted to x=48 -> (32, 48) active, (32, 32) inactive
        self.assertEqual(float(alpha_f30[32, 48]), 1.0)
        self.assertEqual(float(alpha_f30[32, 32]), 0.0)

    def test_composite_patch_still_preserves_unmasked_pixels_bit_identically(self):
        w, h = 64, 64
        source_img = Image.new("RGB", (w, h), (30, 60, 90))
        source_desc = stills.import_image(_png_bytes(source_img))
        gen_img = Image.new("RGB", (w, h), (220, 180, 40))

        mask = Image.new("L", (w, h), 0)
        for y in range(20, 44):
            for x in range(20, 44):
                mask.putpixel((x, y), 255)
        mask_desc = stills.import_mask(_png_bytes(mask))

        sm = {
            "file": mask_desc,
            "feather_px": 2,
            "invert": False,
            "keyframes": [
                {"frame": 10, "tx": 0, "ty": 0, "sx": 1, "sy": 1, "rot_deg": 0},
                {"frame": 30, "tx": 12, "ty": 0, "sx": 1, "sy": 1, "rot_deg": 0},
            ],
        }
        out_bytes = stills.composite_patch_still(_png_bytes(gen_img), source_desc, sm, frame=20)
        with Image.open(io.BytesIO(out_bytes)) as out_img:
            self.assertEqual(out_img.size, (w, h))
            # Unmasked corner is bit-identical to source_img
            self.assertEqual(out_img.getpixel((0, 0)), (30, 60, 90))
            # Shifted center (tx=6 at frame 20 -> x=38, y=32) matches generated image
            self.assertEqual(out_img.getpixel((38, 32)), (220, 180, 40))

    def test_js_split_and_update_patch_pass_python_parse_patches_validation(self):
        import shutil
        import subprocess

        node = shutil.which("node")
        if not node:
            self.skipTest("node is required for JS->Python round-trip validation")

        repo_root = Path(__file__).resolve().parents[2]
        js_script = """
import { splitClipAt, updatePatch } from './web/h3c_timeline_model.mjs';
const baseFile = { filename: 'mask_base.png', subfolder: 'h3_previews', type: 'output' };
const overrideFile = { filename: 'mask_override.png', subfolder: 'h3_previews', type: 'output' };
const origMask = {
  file: baseFile,
  feather_px: 8,
  dilation_px: 4,
  invert: false,
  keyframes: [
    { frame: 10, tx: 0, ty: 0, sx: 1, sy: 1, rot_deg: 0, file: overrideFile },
    { frame: 30, tx: 20, ty: -10, sx: 1.4, sy: 0.8, rot_deg: 20 },
  ],
};
const splitState = {
  version: 1,
  boxes: [{
    id: 'b1',
    frames: 60,
    source_take: 'take-base',
    patches: [{
      id: 'p1',
      kind: 'ai_chunk',
      in_frame: 10,
      out_frame: 40,
      prompt: 'split me',
      seed: 1,
      spatial_mask: structuredClone(origMask),
    }],
  }],
};
splitClipAt(splitState, 0, 20, 'take-base');

const trimState = {
  version: 1,
  boxes: [{
    id: 'b2',
    frames: 60,
    patches: [{
      id: 'p2',
      kind: 'ai_chunk',
      in_frame: 10,
      out_frame: 40,
      prompt: 'trim me',
      seed: 2,
      spatial_mask: structuredClone(origMask),
    }],
  }],
};
updatePatch(trimState, 0, 'p2', { in_frame: 15, out_frame: 25 });
console.log(JSON.stringify({ origMask, splitBoxes: splitState.boxes, trimBox: trimState.boxes[0] }));
"""
        proc = subprocess.run(
            [node, "--input-type=module", "-e", js_script],
            cwd=str(repo_root),
            capture_output=True,
            text=True,
            check=True,
        )
        payload = json.loads(proc.stdout)
        orig_mask = payload["origMask"]

        left_patches = patches.parse_patches(payload["splitBoxes"][0], rendered_frames=60)
        right_patches = patches.parse_patches(payload["splitBoxes"][1], rendered_frames=60)
        trim_patches = patches.parse_patches(payload["trimBox"], rendered_frames=60)

        self.assertEqual(len(left_patches), 1)
        self.assertEqual(len(right_patches), 1)
        self.assertEqual(len(trim_patches), 1)

        left_sm = left_patches[0]["spatial_mask"]
        right_sm = right_patches[0]["spatial_mask"]
        trim_sm = trim_patches[0]["spatial_mask"]

        for f in range(10, 20):
            exp = patches.resolve_spatial_mask_at_frame(orig_mask, f)
            act = patches.resolve_spatial_mask_at_frame(left_sm, f)
            self.assertEqual(act["file"], exp["file"])
            for k in ("tx", "ty", "sx", "sy", "rot_deg"):
                self.assertAlmostEqual(act[k], exp[k], places=6)

        for f in range(20, 40):
            exp = patches.resolve_spatial_mask_at_frame(orig_mask, f)
            act = patches.resolve_spatial_mask_at_frame(right_sm, f)
            self.assertEqual(act["file"], exp["file"])
            for k in ("tx", "ty", "sx", "sy", "rot_deg"):
                self.assertAlmostEqual(act[k], exp[k], places=6)

        for f in range(15, 25):
            exp = patches.resolve_spatial_mask_at_frame(orig_mask, f)
            act = patches.resolve_spatial_mask_at_frame(trim_sm, f)
            self.assertEqual(act["file"], exp["file"])
            for k in ("tx", "ty", "sx", "sy", "rot_deg"):
                self.assertAlmostEqual(act[k], exp[k], places=6)

    def test_rebase_spatial_mask_keyframes_trims_interpolation_and_edge_cases(self):
        base_file = {"filename": "mask_base.png", "subfolder": "h3_previews", "type": "output"}
        override_file = {"filename": "mask_override.png", "subfolder": "h3_previews", "type": "output"}
        alt_file = {"filename": "mask_alt.png", "subfolder": "h3_previews", "type": "output"}

        # 1. Head trim with override file hold-forward and boundary interpolation
        orig_mask = {
            "file": base_file,
            "feather_px": 8,
            "invert": False,
            "keyframes": [
                {"frame": 10, "tx": 0, "ty": 0, "sx": 1, "sy": 1, "rot_deg": 0, "file": override_file},
                {"frame": 30, "tx": 20, "ty": -10, "sx": 1.4, "sy": 0.8, "rot_deg": 20},
            ],
        }
        patch_head = {"id": "p_head", "spatial_mask": orig_mask}
        patches.rebase_spatial_mask_keyframes(patch_head, keep_in=20, keep_out=40, shift=10)
        # Original mask dict is not mutated in place
        self.assertEqual([kf["frame"] for kf in orig_mask["keyframes"]], [10, 30])
        kfs = patch_head["spatial_mask"]["keyframes"]
        self.assertEqual([kf["frame"] for kf in kfs], [10, 20])
        self.assertAlmostEqual(kfs[0]["tx"], 10.0)
        self.assertAlmostEqual(kfs[0]["ty"], -5.0)
        self.assertAlmostEqual(kfs[0]["sx"], 1.2)
        self.assertAlmostEqual(kfs[0]["sy"], 0.9)
        self.assertAlmostEqual(kfs[0]["rot_deg"], 10.0)
        self.assertEqual(kfs[0]["file"], override_file)
        self.assertNotIn("file", kfs[1])

        # 2. Tail trim interpolates at keep_out - 1 without redundant override file when earlier kf exists
        patch_tail = {"id": "p_tail", "spatial_mask": orig_mask}
        patches.rebase_spatial_mask_keyframes(patch_tail, keep_in=10, keep_out=21, shift=0)
        tail_kfs = patch_tail["spatial_mask"]["keyframes"]
        self.assertEqual([kf["frame"] for kf in tail_kfs], [10, 20])
        self.assertEqual(tail_kfs[0]["file"], override_file)
        self.assertAlmostEqual(tail_kfs[1]["tx"], 10.0)
        self.assertNotIn("file", tail_kfs[1])

        # 3. Existing keyframe at keep_in inherits hold-forward override file only if it lacks its own file
        patch_existing = {
            "id": "p_existing",
            "spatial_mask": {
                "file": base_file,
                "keyframes": [
                    {"frame": 5, "tx": 0, "file": override_file},
                    {"frame": 20, "tx": 10},
                ],
            },
        }
        patches.rebase_spatial_mask_keyframes(patch_existing, keep_in=20, keep_out=30, shift=5)
        self.assertEqual(patch_existing["spatial_mask"]["keyframes"][0]["frame"], 15)
        self.assertEqual(patch_existing["spatial_mask"]["keyframes"][0]["file"], override_file)

        patch_existing_own = {
            "id": "p_existing_own",
            "spatial_mask": {
                "file": base_file,
                "keyframes": [
                    {"frame": 5, "tx": 0, "file": override_file},
                    {"frame": 20, "tx": 10, "file": alt_file},
                ],
            },
        }
        patches.rebase_spatial_mask_keyframes(patch_existing_own, keep_in=20, keep_out=30, shift=5)
        self.assertEqual(patch_existing_own["spatial_mask"]["keyframes"][0]["file"], alt_file)

        # 4. All keyframes after keep_out: synthesized tail boundary carries clamped override file
        patch_all_after = {
            "id": "p_after",
            "spatial_mask": {
                "file": base_file,
                "keyframes": [{"frame": 35, "tx": 12, "file": override_file}],
            },
        }
        patches.rebase_spatial_mask_keyframes(patch_all_after, keep_in=10, keep_out=20, shift=10)
        self.assertEqual(len(patch_all_after["spatial_mask"]["keyframes"]), 1)
        self.assertEqual(patch_all_after["spatial_mask"]["keyframes"][0]["frame"], 9)
        self.assertAlmostEqual(patch_all_after["spatial_mask"]["keyframes"][0]["tx"], 12.0)
        self.assertEqual(patch_all_after["spatial_mask"]["keyframes"][0]["file"], override_file)

        # 5. One-frame window (keep_out == keep_in + 1)
        patch_one = {"id": "p_one", "spatial_mask": orig_mask}
        patches.rebase_spatial_mask_keyframes(patch_one, keep_in=20, keep_out=21, shift=15)
        one_kfs = patch_one["spatial_mask"]["keyframes"]
        self.assertEqual(len(one_kfs), 1)
        self.assertEqual(one_kfs[0]["frame"], 5)
        self.assertAlmostEqual(one_kfs[0]["tx"], 10.0)
        self.assertEqual(one_kfs[0]["file"], override_file)

        # 6. Malformed spatial_mask (missing file, non-integer frames, duplicate frames)
        patch_missing_file = {
            "id": "p_no_file",
            "spatial_mask": {
                "feather_px": 4,
                "keyframes": [
                    {"frame": "bad"},
                    {"frame": True},
                    None,
                    {"frame": 5, "tx": 1},
                    {"frame": 15, "tx": 2},
                    {"frame": 15, "tx": 99},
                    {"frame": 40, "tx": 3},
                ],
            },
        }
        patches.rebase_spatial_mask_keyframes(patch_missing_file, keep_in=10, keep_out=30, shift=10)
        self.assertEqual(patch_missing_file["spatial_mask"]["keyframes"], [{"frame": 5, "tx": 2}])

        patch_missing_file_empty = {
            "id": "p_no_file_empty",
            "spatial_mask": {
                "feather_px": 4,
                "keyframes": [{"frame": 5, "tx": 1}, {"frame": 40, "tx": 3}],
            },
        }
        patches.rebase_spatial_mask_keyframes(patch_missing_file_empty, keep_in=10, keep_out=30, shift=10)
        self.assertNotIn("keyframes", patch_missing_file_empty["spatial_mask"])

        patch_all_malformed = {
            "id": "p_all_bad",
            "spatial_mask": {
                "file": base_file,
                "keyframes": [{"frame": "nope"}, {"frame": 1.5}, {"frame": False}, "not-a-dict"],
            },
        }
        patches.rebase_spatial_mask_keyframes(patch_all_malformed, keep_in=10, keep_out=30, shift=5)
        self.assertNotIn("keyframes", patch_all_malformed["spatial_mask"])

        # 7. Patches without spatial_mask or without keyframes remain untouched
        patch_static = {"id": "p_static", "spatial_mask": {"file": base_file, "feather_px": 4}}
        patches.rebase_spatial_mask_keyframes(patch_static, keep_in=10, keep_out=30, shift=5)
        self.assertEqual(patch_static, {"id": "p_static", "spatial_mask": {"file": base_file, "feather_px": 4}})

    def test_rebase_spatial_mask_keyframes_matches_js_model(self):
        import shutil
        import subprocess

        node = shutil.which("node")
        if not node:
            self.skipTest("node is required for JS/Python parity test")

        base_file = {"filename": "mask_base.png", "subfolder": "h3_previews", "type": "output"}
        override_file = {"filename": "mask_override.png", "subfolder": "h3_previews", "type": "output"}
        scenarios = [
            {
                "name": "head_and_tail_trim",
                "keep_in": 15,
                "keep_out": 26,
                "shift": 10,
                "mask": {
                    "file": base_file,
                    "feather_px": 8,
                    "invert": False,
                    "keyframes": [
                        {"frame": 10, "tx": 0, "ty": 0, "sx": 1, "sy": 1, "rot_deg": 0, "file": override_file},
                        {"frame": 20, "tx": 10, "ty": -5, "sx": 1.2, "sy": 0.9, "rot_deg": 10},
                        {"frame": 30, "tx": 20, "ty": -10, "sx": 1.4, "sy": 0.8, "rot_deg": 20},
                    ],
                },
            },
            {
                "name": "existing_start_inherits_override_file",
                "keep_in": 20,
                "keep_out": 35,
                "shift": 12,
                "mask": {
                    "file": base_file,
                    "keyframes": [
                        {"frame": 5, "tx": 0, "ty": 0, "sx": 1, "sy": 1, "rot_deg": 0, "file": override_file},
                        {"frame": 20, "tx": 12, "ty": 4, "sx": 1.1, "sy": 1.0, "rot_deg": 5},
                    ],
                },
            },
            {
                "name": "all_after_with_override",
                "keep_in": 10,
                "keep_out": 20,
                "shift": 10,
                "mask": {
                    "file": base_file,
                    "keyframes": [
                        {"frame": 35, "tx": 12, "ty": -3, "sx": 1.5, "sy": 0.75, "rot_deg": -15, "file": override_file},
                    ],
                },
            },
            {
                "name": "one_frame_window",
                "keep_in": 20,
                "keep_out": 21,
                "shift": 15,
                "mask": {
                    "file": base_file,
                    "keyframes": [
                        {"frame": 10, "tx": 0, "ty": 0, "sx": 1, "sy": 1, "rot_deg": 0, "file": override_file},
                        {"frame": 30, "tx": 20, "ty": -10, "sx": 1.4, "sy": 0.8, "rot_deg": 20},
                    ],
                },
            },
            {
                "name": "missing_file_and_malformed_entries",
                "keep_in": 10,
                "keep_out": 30,
                "shift": 10,
                "mask": {
                    "feather_px": 4,
                    "keyframes": [
                        {"frame": "bad"},
                        {"frame": 5, "tx": 1},
                        {"frame": 15, "tx": 2},
                        {"frame": 15, "tx": 99},
                        {"frame": 40, "tx": 3},
                    ],
                },
            },
            {
                "name": "explicit_null_transforms_and_invalid_file",
                "keep_in": 20,
                "keep_out": 40,
                "shift": 10,
                "mask": {
                    "file": base_file,
                    "keyframes": [
                        {"frame": 10, "tx": None, "sx": None, "file": "invalid"},
                        {"frame": 30, "tx": 20, "ty": -10, "sx": 1.4, "sy": 0.8, "rot_deg": 20},
                    ],
                },
            },
        ]

        repo_root = Path(__file__).resolve().parents[2]
        js_script = (
            "import { rebaseSpatialMaskKeyframes } from './web/h3c_timeline_model.mjs';\n"
            f"const scenarios = {json.dumps(scenarios)};\n"
            "const out = scenarios.map((sc) => {\n"
            "  const patch = { id: sc.name, spatial_mask: structuredClone(sc.mask) };\n"
            "  rebaseSpatialMaskKeyframes(patch, sc.keep_in, sc.keep_out, sc.shift);\n"
            "  return patch.spatial_mask;\n"
            "});\n"
            "console.log(JSON.stringify(out));\n"
        )
        proc = subprocess.run(
            [node, "--input-type=module", "-e", js_script],
            cwd=str(repo_root),
            capture_output=True,
            text=True,
            check=True,
        )
        js_results = json.loads(proc.stdout)

        for sc, js_mask in zip(scenarios, js_results):
            with self.subTest(scenario=sc["name"]):
                py_patch = {"id": sc["name"], "spatial_mask": sc["mask"]}
                patches.rebase_spatial_mask_keyframes(py_patch, sc["keep_in"], sc["keep_out"], sc["shift"])
                self.assertEqual(py_patch["spatial_mask"], js_mask)

        # Direct resolve_spatial_mask_at_frame check on explicit None transforms and non-dict file
        resolved_null = patches.resolve_spatial_mask_at_frame(
            {"file": base_file, "keyframes": [{"frame": 10, "tx": None, "sx": None, "file": "invalid"}]},
            10,
        )
        self.assertEqual(
            resolved_null,
            {"file": base_file, "tx": 0.0, "ty": 0.0, "sx": 1.0, "sy": 1.0, "rot_deg": 0.0},
        )

    def test_patch_raw_latent_eligible_shared_predicate(self):
        base = {
            "id": "p1",
            "kind": "ai_chunk",
            "in_frame": 34,
            "out_frame": 90,
            "fade_in": 0,
            "fade_out": 0,
            "audio_mode": "keep_original",
            "spatial_mask": None,
        }
        self.assertTrue(stacks.patch_raw_latent_eligible(base, 51, 90))
        self.assertTrue(stacks.patch_raw_latent_eligible({**base, "kind": "keyframe_chunk"}, 51, 90))
        # Non-null spatial_mask always disqualifies raw latent substitution
        sm = {"file": {"filename": "m.png", "subfolder": "h3_previews", "type": "output"}, "feather_px": 4}
        self.assertFalse(stacks.patch_raw_latent_eligible({**base, "spatial_mask": sm}, 51, 90))
        self.assertFalse(stacks.patch_raw_latent_eligible({**base, "kind": "keyframe_chunk", "spatial_mask": sm}, 51, 90))
        # Overlapping fades disqualify; non-overlapping fades remain eligible
        self.assertTrue(stacks.patch_raw_latent_eligible({**base, "fade_in": 17}, 51, 90))
        self.assertFalse(stacks.patch_raw_latent_eligible({**base, "fade_in": 18}, 51, 90))
        self.assertTrue(stacks.patch_raw_latent_eligible({**base, "out_frame": 100, "fade_out": 10}, 51, 90))
        self.assertFalse(stacks.patch_raw_latent_eligible({**base, "out_frame": 100, "fade_out": 11}, 51, 90))
        # Incomplete span coverage disqualifies
        self.assertFalse(stacks.patch_raw_latent_eligible({**base, "in_frame": 52}, 51, 90))
        self.assertFalse(stacks.patch_raw_latent_eligible({**base, "out_frame": 89}, 51, 90))
        self.assertFalse(stacks.patch_raw_latent_eligible(base, 90, 90))
        # Disallowed kinds and audio_modes disqualify
        self.assertFalse(stacks.patch_raw_latent_eligible({**base, "kind": "audio_patch"}, 51, 90))
        self.assertTrue(
            stacks.patch_raw_latent_eligible(
                base, 51, 90, allowed_audio_modes=("keep_original", "regenerate")
            )
        )
        self.assertFalse(
            stacks.patch_raw_latent_eligible(
                {**base, "audio_mode": "ai_audio_only"},
                51,
                90,
                allowed_audio_modes=("keep_original", "regenerate"),
            )
        )

    def test_patch_digest_record_preserves_unmasked_keys_and_stamps_mask(self):
        patch = {
            "id": "p1",
            "kind": "ai_chunk",
            "in_frame": 34,
            "out_frame": 90,
            "fade_in": 0,
            "fade_out": 0,
            "audio_mode": "keep_original",
            "gain_db": -1.5,
            "source_take": "2026-11-30T01:00:00",
            "spatial_mask": None,
        }
        entry = {"created": "2026-11-30T01:05:00"}

        edge_rec = stacks.patch_digest_record(patch, entry)
        self.assertNotIn("spatial_mask", edge_rec)
        self.assertEqual(
            edge_rec,
            {
                "id": "p1",
                "kind": "ai_chunk",
                "in_frame": 34,
                "out_frame": 90,
                "fade_in": 0,
                "fade_out": 0,
                "audio_mode": "keep_original",
                "gain_db": -1.5,
                "source_take": "2026-11-30T01:00:00",
                "created": "2026-11-30T01:05:00",
            },
        )

        tail_rec = stacks.patch_digest_record(patch, entry, bound_keys=("in", "out"), include_source_take=False)
        self.assertNotIn("spatial_mask", tail_rec)
        self.assertNotIn("source_take", tail_rec)
        self.assertEqual(
            tail_rec,
            {
                "id": "p1",
                "kind": "ai_chunk",
                "in": 34,
                "out": 90,
                "fade_in": 0,
                "fade_out": 0,
                "audio_mode": "keep_original",
                "gain_db": -1.5,
                "created": "2026-11-30T01:05:00",
            },
        )

        mask_desc = stills.import_mask(_png_bytes(Image.new("L", (32, 32), 255)))
        sm = {"file": mask_desc, "feather_px": 6, "dilation_px": 2, "invert": False}
        masked_rec = stacks.patch_digest_record({**patch, "spatial_mask": sm}, entry)
        self.assertIn("spatial_mask", masked_rec)
        self.assertEqual(masked_rec["spatial_mask"], stacks._spatial_mask_stamp(sm))

    def test_overlapping_spatial_mask_patches_preserve_box_order_and_composite_deterministically(self):
        import av

        w, h, n_frames = 64, 64, 22
        clip_dir = Path(self.tmp.name) / "zorder_clip"
        clip_dir.mkdir(parents=True, exist_ok=True)

        def _write_solid_mp4(path: Path, y_val: int) -> None:
            with av.open(str(path), mode="w") as container:
                stream = container.add_stream("libx264", rate=24)
                stream.width = w
                stream.height = h
                stream.pix_fmt = "yuv420p"
                stream.options = {"crf": "0"}
                yuv = np.empty((h * 3 // 2, w), dtype=np.uint8)
                yuv[:h, :] = y_val
                yuv[h:, :] = 128
                for _ in range(n_frames):
                    frame = av.VideoFrame.from_ndarray(yuv, format="yuv420p")
                    for pkt in stream.encode(frame):
                        container.mux(pkt)
                for pkt in stream.encode(None):
                    container.mux(pkt)

        def _read_y_frames(path: Path) -> list[np.ndarray]:
            out = []
            with av.open(str(path), mode="r") as container:
                for frame in container.decode(video=0):
                    out.append(frame.to_ndarray(format="yuv420p")[:h, :].copy())
            return out

        _write_solid_mp4(clip_dir / "base.mp4", 30)
        _write_solid_mp4(clip_dir / "patch_a.mp4", 120)
        _write_solid_mp4(clip_dir / "patch_b.mp4", 220)

        # Mask A covers x in [0, 40), Mask B covers x in [24, 64); overlap is x in [24, 40)
        mask_a_img = Image.new("L", (w, h), 0)
        mask_b_img = Image.new("L", (w, h), 0)
        for y in range(h):
            for x in range(0, 40):
                mask_a_img.putpixel((x, y), 255)
            for x in range(24, 64):
                mask_b_img.putpixel((x, y), 255)
        desc_a = stills.import_mask(_png_bytes(mask_a_img))
        desc_b = stills.import_mask(_png_bytes(mask_b_img))

        main_entry = {
            "stem": "seg_001",
            "created": "2026-12-01T00:00:00",
            "frames": n_frames,
            "context_frames": 0,
            "audio_sample_rate": None,
            "video": {"file": "base.mp4", "fps": 24, "width": w, "height": h, "frames": n_frames},
        }
        entry_a = {
            "stem": "patch_a",
            "created": "2026-12-01T00:01:00",
            "patch": "p_z",
            "base_take": "2026-12-01T00:00:00",
            "frames": n_frames,
            "played": n_frames,
            "video": {"file": "patch_a.mp4", "fps": 24, "width": w, "height": h, "frames": n_frames},
        }
        entry_b = {
            "stem": "patch_b",
            "created": "2026-12-01T00:02:00",
            "patch": "p_a",
            "base_take": "2026-12-01T00:00:00",
            "frames": n_frames,
            "played": n_frames,
            "video": {"file": "patch_b.mp4", "fps": 24, "width": w, "height": h, "frames": n_frames},
        }
        manifest = {"segments": [main_entry], "patches": [entry_a, entry_b]}

        # Deliberately give p_z a later in_frame and larger id than p_a to verify box.patches order wins over sorting.
        patch_a = {
            "id": "p_z",
            "kind": "ai_chunk",
            "in_frame": 4,
            "out_frame": 20,
            "fade_in": 0,
            "fade_out": 0,
            "audio_mode": "keep_original",
            "spatial_mask": {"file": desc_a, "feather_px": 0, "invert": False},
        }
        patch_b = {
            "id": "p_a",
            "kind": "ai_chunk",
            "in_frame": 0,
            "out_frame": 16,
            "fade_in": 0,
            "fade_out": 0,
            "audio_mode": "keep_original",
            "spatial_mask": {"file": desc_b, "feather_px": 0, "invert": False},
        }

        def _parse(order):
            return rules.parse(json.dumps({
                "version": 1,
                "prompt": "",
                "requires": [rules.CLIP_EDITS_FEATURE],
                "boxes": [{"id": "b1", "frames": n_frames, "patches": order}],
            }))

        tl_ab = _parse([patch_a, patch_b])
        tl_ba = _parse([patch_b, patch_a])

        active_ab = stacks._active_patches(str(clip_dir), tl_ab, manifest, 0, main_entry)
        active_ba = stacks._active_patches(str(clip_dir), tl_ba, manifest, 0, main_entry)
        self.assertEqual([p["id"] for p, _, _ in active_ab], ["p_z", "p_a"])
        self.assertEqual([p["id"] for p, _, _ in active_ba], ["p_a", "p_z"])

        # Single-pass fast path must remain disabled for multi-patch masked stacks
        self.assertIsNone(stacks._single_pass_patch(tl_ab, 0, None, active_ab, n_frames))

        # Swapping overlapping patch order must change stacks.sources() cache digest
        sig_ab = stacks.sources(str(clip_dir), tl_ab, 0, main_entry, manifest=manifest)
        sig_ba = stacks.sources(str(clip_dir), tl_ba, 0, main_entry, manifest=manifest)
        self.assertIsNotNone(sig_ab)
        self.assertNotEqual(sig_ab, sig_ba)

        # Build stacks in both orders and verify deterministic z-order compositing on overlapping frame 8
        with mock.patch.object(stacks.store, "save_segment", return_value=None), \
             mock.patch.object(stacks.torch, "zeros", create=True, return_value=None):
            out_ab_1 = stacks.build(str(clip_dir), tl_ab, 0, main_entry, crf=0, manifest=manifest)
            y_ab_1 = _read_y_frames(clip_dir / out_ab_1["video"]["file"])

            out_ab_2 = stacks.build(str(clip_dir), tl_ab, 0, main_entry, crf=0, manifest=manifest)
            y_ab_2 = _read_y_frames(clip_dir / out_ab_2["video"]["file"])

            out_ba = stacks.build(str(clip_dir), tl_ba, 0, main_entry, crf=0, manifest=manifest)
            y_ba = _read_y_frames(clip_dir / out_ba["video"]["file"])

        # Repeated builds for the same order must produce identical pixels
        np.testing.assert_array_equal(y_ab_1[8], y_ab_2[8])

        # Frame 8 is active for both p_z (A, luma=120) and p_a (B, luma=220).
        # Left-only (x=8): A (~120); Right-only (x=56): B (~220); Overlap (x=32): top patch wins.
        self.assertAlmostEqual(float(y_ab_1[8][32, 8]), 120.0, delta=2.0)
        self.assertAlmostEqual(float(y_ab_1[8][32, 56]), 220.0, delta=2.0)
        self.assertAlmostEqual(float(y_ab_1[8][32, 32]), 220.0, delta=2.0)  # B on top in [A, B]

        self.assertAlmostEqual(float(y_ba[8][32, 8]), 120.0, delta=2.0)
        self.assertAlmostEqual(float(y_ba[8][32, 56]), 220.0, delta=2.0)
        self.assertAlmostEqual(float(y_ba[8][32, 32]), 120.0, delta=2.0)  # A on top in [B, A]

        # Frame 20 is outside both patches -> base luma (~30) everywhere
        self.assertAlmostEqual(float(y_ab_1[20][32, 32]), 30.0, delta=2.0)

    def test_spatial_mask_transform_cache_reuses_held_and_clamped_frames_bit_identically(self):
        w, h = 64, 64
        mask = Image.new("L", (w, h), 0)
        for y in range(20, 44):
            for x in range(20, 44):
                mask.putpixel((x, y), 255)
        desc = stills.import_mask(_png_bytes(mask))

        # 1. Pre-sorted ordered_keyframes matches unsorted resolve_spatial_mask_at_frame
        unsorted_sm = {
            "file": desc,
            "feather_px": 4,
            "invert": False,
            "keyframes": [
                {"frame": 44, "tx": 12, "ty": -4, "sx": 1.1, "sy": 0.9, "rot_deg": 5},
                {"frame": 40, "tx": 0, "ty": 0, "sx": 1.0, "sy": 1.0, "rot_deg": 0},
            ],
        }
        ordered_kfs = sorted(unsorted_sm["keyframes"], key=lambda kf: kf["frame"])
        for f in (0, 20, 40, 42, 44, 80, 120):
            self.assertEqual(
                patches.resolve_spatial_mask_at_frame(unsorted_sm, f, ordered_keyframes=ordered_kfs),
                patches.resolve_spatial_mask_at_frame(unsorted_sm, f),
            )

        # 2. 121 held frames (single keyframe clamped across 0..120) filter only once
        held_sm = {
            "file": desc,
            "feather_px": 4,
            "invert": False,
            "keyframes": [{"frame": 60, "tx": 6, "ty": -2, "sx": 1.05, "sy": 1.0, "rot_deg": 3}],
        }
        held_kfs = sorted(held_sm["keyframes"], key=lambda kf: kf["frame"])
        orig_filter = Image.Image.filter
        held_cache: dict = {}
        with mock.patch.object(Image.Image, "filter", autospec=True, side_effect=orig_filter) as spy_filter:
            first_held = stacks._load_spatial_mask_yuv420(
                held_sm, w, h, frame=0, _image_cache=held_cache, _ordered_keyframes=held_kfs
            )
            for f in range(1, 121):
                cur = stacks._load_spatial_mask_yuv420(
                    held_sm, w, h, frame=f, _image_cache=held_cache, _ordered_keyframes=held_kfs
                )
                self.assertIs(cur, first_held)
            self.assertEqual(spy_filter.call_count, 1)

        # Cached YUV alpha array must be read-only so callers cannot corrupt shared cache entries
        self.assertFalse(first_held.flags.writeable)
        with self.assertRaises(ValueError):
            first_held[0, 0] = 0.5
        uncached_held = stacks._load_spatial_mask_yuv420(held_sm, w, h, frame=60, _image_cache=None)
        self.assertTrue(np.array_equal(first_held, uncached_held))

        # 3. 121 frames with clamped keyframes at 40 and 44 -> 5 unique transforms (40, 41, 42, 43, 44)
        clamped_cache: dict = {}
        cached_samples = {}
        with mock.patch.object(Image.Image, "filter", autospec=True, side_effect=orig_filter) as spy_filter:
            for f in range(121):
                arr = stacks._load_spatial_mask_yuv420(
                    unsorted_sm, w, h, frame=f, _image_cache=clamped_cache, _ordered_keyframes=ordered_kfs
                )
                if f in (0, 39, 40, 41, 42, 43, 44, 45, 120):
                    cached_samples[f] = arr
            self.assertEqual(spy_filter.call_count, 5)
        for f, arr in cached_samples.items():
            ref = stacks._load_spatial_mask_yuv420(unsorted_sm, w, h, frame=f, _image_cache=None)
            self.assertTrue(np.array_equal(arr, ref), f"Mismatch at frame {f}")

        # 4. Direct evaluate_spatial_mask_luma caches by resolved transform and isolates caller mutations
        luma_cache: dict = {}
        with mock.patch.object(Image.Image, "filter", autospec=True, side_effect=orig_filter) as spy_filter:
            img_a = stacks.evaluate_spatial_mask_luma(
                held_sm, w, h, frame=0, apply_feather=True, _image_cache=luma_cache, _ordered_keyframes=held_kfs
            )
            img_a.putpixel((0, 0), 123)
            img_b = stacks.evaluate_spatial_mask_luma(
                held_sm, w, h, frame=100, apply_feather=True, _image_cache=luma_cache, _ordered_keyframes=held_kfs
            )
            self.assertEqual(spy_filter.call_count, 1)
        self.assertEqual(img_b.getpixel((0, 0)), 0)

        # 5. 121 continuously animated frames keep bounded LRU caches within EVALUATED_MASK_CACHE_MAX_ENTRIES
        anim_sm = {
            "file": desc,
            "feather_px": 4,
            "invert": False,
            "keyframes": [
                {"frame": 0, "tx": 0, "ty": 0, "sx": 1.0, "sy": 1.0, "rot_deg": 0},
                {"frame": 120, "tx": 24, "ty": 12, "sx": 1.2, "sy": 0.9, "rot_deg": 15},
            ],
        }
        anim_kfs = sorted(anim_sm["keyframes"], key=lambda kf: kf["frame"])
        anim_cache: dict = {}
        for f in range(121):
            arr = stacks._load_spatial_mask_yuv420(
                anim_sm, w, h, frame=f, _image_cache=anim_cache, _ordered_keyframes=anim_kfs
            )
            self.assertLessEqual(len(anim_cache["_yuv420_cache"]), stacks.EVALUATED_MASK_CACHE_MAX_ENTRIES)
            self.assertLessEqual(len(anim_cache["_luma_cache"]), stacks.EVALUATED_MASK_CACHE_MAX_ENTRIES)
            if f in (0, 60, 120):
                ref = stacks._load_spatial_mask_yuv420(anim_sm, w, h, frame=f, _image_cache=None)
                self.assertTrue(np.array_equal(arr, ref))


if __name__ == "__main__":
    unittest.main()
