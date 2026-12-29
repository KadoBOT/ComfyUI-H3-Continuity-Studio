"""Unit tests for CalibratedVAEWrapper timeline wiring and H3C_ExportContinuousLatent calibration.

Runs both with a real ComfyUI/torch environment and in standalone Python by installing lightweight
in-memory stubs (reusing tests.test_node_lifecycle_contract._install_comfy_stubs_if_needed) when
ComfyUI/torch are absent.
"""

from __future__ import annotations

import json
import math
import sys
import tempfile
import types
import unittest
from contextlib import nullcontext
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tests import test_node_lifecycle_contract as _lifecycle_stubs

_HAS_REAL_TORCH = False
try:
    import torch as _real_torch  # noqa: F401
    _HAS_REAL_TORCH = getattr(_real_torch, "__file__", None) is not None
except Exception:
    _HAS_REAL_TORCH = False


def setUpModule() -> None:
    _lifecycle_stubs.setUpModule()


def tearDownModule() -> None:
    _lifecycle_stubs.tearDownModule()


class _FakeTensor:
    """Minimal tensor double for offline stub runs when torch is not installed."""

    def __init__(self, shape, fill: float = 0.25, dtype: str = "float32", device: str = "cpu", tag: str = "raw"):
        self.shape = tuple(shape)
        self.ndim = len(self.shape)
        self.fill = float(fill)
        self.dtype = dtype
        self.device = device
        self.tag = tag

    def float(self):
        return self

    def cpu(self):
        return self

    def detach(self):
        return self

    def clone(self):
        return _FakeTensor(self.shape, self.fill, self.dtype, self.device, self.tag)

    def to(self, *args, **kwargs):
        return self

    def clamp(self, *args, **kwargs):
        return self

    def round(self):
        return self

    def numpy(self):
        return self

    def astype(self, _dt):
        return self

    def unsqueeze(self, dim):
        s = list(self.shape)
        idx = dim if dim >= 0 else len(s) + dim + 1
        s.insert(idx, 1)
        return _FakeTensor(tuple(s), self.fill, self.dtype, self.device, self.tag)

    def reshape(self, *shape):
        if len(shape) == 1 and isinstance(shape[0], tuple):
            shape = shape[0]
        if shape and shape[0] == -1:
            return _FakeTensor((self.shape[0],) + tuple(shape[1:]), self.fill, self.dtype, self.device, self.tag)
        return _FakeTensor(shape, self.fill, self.dtype, self.device, self.tag)

    def view(self, *shape):
        if len(shape) == 1 and isinstance(shape[0], tuple):
            shape = shape[0]
        return _FakeTensor(shape, self.fill, self.dtype, self.device, self.tag)

    def __len__(self):
        return self.shape[0] if self.shape else 0

    def __iter__(self):
        for _ in range(self.shape[0]):
            yield _FakeTensor(self.shape[1:], self.fill, self.dtype, self.device, self.tag)

    def __getitem__(self, item):
        if not isinstance(item, tuple):
            item = (item,)
        new_shape = list(self.shape)
        dim = 0
        for part in item:
            if part is Ellipsis:
                break
            if dim >= len(new_shape):
                break
            if isinstance(part, slice):
                start, stop, step = part.indices(new_shape[dim])
                new_shape[dim] = max(0, (stop - start + (step - 1)) // step)
                dim += 1
            elif isinstance(part, int):
                new_shape.pop(dim)
        return _FakeTensor(tuple(new_shape), self.fill, self.dtype, self.device, self.tag)

    def __add__(self, other):
        return _FakeTensor(self.shape, self.fill, self.dtype, self.device, self.tag)

    def __radd__(self, other):
        return _FakeTensor(self.shape, self.fill, self.dtype, self.device, self.tag)

    def __sub__(self, other):
        return _FakeTensor(self.shape, self.fill, self.dtype, self.device, self.tag)

    def __mul__(self, other):
        return _FakeTensor(self.shape, self.fill, self.dtype, self.device, self.tag)

    def __rmul__(self, other):
        return _FakeTensor(self.shape, self.fill, self.dtype, self.device, self.tag)

    def __truediv__(self, other):
        return _FakeTensor(self.shape, self.fill, self.dtype, self.device, self.tag)


class _StubCalibratedVAEWrapper:
    """Drop-in CalibratedVAEWrapper double for stub runs without torch."""

    def __init__(self, vae, *, strength: float = 1.0):
        self._vae = vae
        self.strength = float(strength)
        self.encode_calls = 0

    def encode(self, pixels, *args, **kwargs):
        self.encode_calls += 1
        return self._vae.encode(pixels, *args, **kwargs)

    def decode(self, *args, **kwargs):
        return self._vae.decode(*args, **kwargs)

    def __getattr__(self, name):
        return getattr(self._vae, name)


_StubCalibratedVAEWrapper.__name__ = "CalibratedVAEWrapper"


class TimelineParseCalibratorStrengthTests(unittest.TestCase):
    """Timeline.parse() tests for vae_calibrator_strength."""

    def _parse(self, extra: dict | None = None):
        from h3_continuity import timeline as rules

        payload = {
            "version": 1,
            "boxes": [{"id": "b1", "frames": 39, "prompt": "Opening", "seed": 1}],
        }
        if extra:
            payload.update(extra)
        return rules.parse(json.dumps(payload))

    def test_defaults_to_zero_and_accepts_valid_range(self):
        parsed = self._parse()
        self.assertEqual(parsed.vae_calibrator_strength, 0.0)
        self.assertIsInstance(parsed.vae_calibrator_strength, float)

        for value, expected in ((0, 0.0), (0.0, 0.0), (0.35, 0.35), (1, 1.0), (1.0, 1.0)):
            with self.subTest(value=value):
                p = self._parse({"vae_calibrator_strength": value})
                self.assertEqual(p.vae_calibrator_strength, expected)
                self.assertIsInstance(p.vae_calibrator_strength, float)

    def test_rejects_invalid_values(self):
        from h3_continuity import timeline as rules

        for bad in (-0.01, 1.01, True, False, "0.5", None, float("nan"), float("inf"), float("-inf")):
            with self.subTest(bad=bad):
                payload = {
                    "version": 1,
                    "boxes": [{"id": "b1", "frames": 39, "prompt": "Opening", "seed": 1}],
                    "vae_calibrator_strength": bad,
                }
                with self.assertRaises(ValueError):
                    rules.parse(json.dumps(payload))


class CalibratedVAETimelineAndExportTests(unittest.TestCase):
    """End-to-end wiring tests for H3C_Timeline, all 6 re-encode paths, context_noise_delta, and continuous export."""

    def _make_raw_vae(self):
        from h3_continuity import timing

        class _RawVAE:
            def __init__(self):
                self.encode_calls = 0
                self.decode_calls = 0

            def encode(self, pixels):
                self.encode_calls += 1
                n_frames = int(pixels.shape[0])
                toks = timing.tokens_for_frames(n_frames)
                if _HAS_REAL_TORCH:
                    import torch
                    return torch.ones((1, 24, toks, 2, 2), dtype=torch.float32) * 0.25
                return _FakeTensor((1, 24, toks, 2, 2), fill=0.25, tag="encoded")

            def decode(self, z):
                self.decode_calls += 1
                n_frames = timing.frames_for_tokens(int(z.shape[2]))
                if _HAS_REAL_TORCH:
                    import torch
                    return torch.ones((n_frames, 32, 32, 3), dtype=torch.float32) * 0.5
                return _FakeTensor((n_frames, 32, 32, 3), fill=0.5, tag="decoded")

        return _RawVAE()

    def _make_stub_learned_continuity(self):
        stub = types.ModuleType("h3_continuity.learned_continuity")
        stub.CalibratedVAEWrapper = _StubCalibratedVAEWrapper
        stub.wrap_calls = []

        def wrap_vae_with_calibrator(vae, *, strength=1.0, abs_offset=0, path=None):
            if isinstance(vae, _StubCalibratedVAEWrapper):
                return vae
            wrapped = _StubCalibratedVAEWrapper(vae, strength=strength)
            stub.wrap_calls.append((vae, strength, wrapped))
            return wrapped

        stub.wrap_vae_with_calibrator = wrap_vae_with_calibrator
        return stub

    def _make_stub_timeline_api_service(self):
        pkg = types.ModuleType("h3_continuity.timeline_api")
        svc = types.ModuleType("h3_continuity.timeline_api.service")
        svc.authorize_sequence = lambda *args, **kwargs: None
        svc.sequence_owner = lambda *args, **kwargs: None
        pkg.service = svc
        return {
            "h3_continuity.timeline_api": pkg,
            "h3_continuity.timeline_api.service": svc,
        }

    def test_timeline_execute_wraps_once_prevents_double_wrap_and_forwards_continuous_export(self):
        import os
        from h3_continuity import continuous_decode, timeline_node

        raw_vae = self._make_raw_vae()
        stub_lc = self._make_stub_learned_continuity()
        captured_exports = []

        def fake_export(folder, seq_name, vae, **kwargs):
            captured_exports.append((vae, kwargs.get("vae_calibrator_strength")))
            return os.path.join(folder, f"{seq_name}_continuous.mp4"), "ok"

        with tempfile.TemporaryDirectory() as tmp:
            mod_patches = {"h3_continuity.learned_continuity": stub_lc, **self._make_stub_timeline_api_service()}
            with (
                mock.patch.dict(sys.modules, mod_patches),
                mock.patch.object(timeline_node.continuity, "sequences_root", return_value=tmp),
                mock.patch.object(continuous_decode, "export_continuous_latent", side_effect=fake_export),
            ):
                # 1. Default 0.0 skips wrapping and forwards 0.0 to export_continuous_latent
                tl_default = json.dumps({
                    "version": 1,
                    "boxes": [{"id": "b1", "frames": 39, "prompt": "A", "seed": 1}],
                    "render_continuous_export": True,
                })
                timeline_node.H3C_Timeline.execute(vae=raw_vae, name="seq1", timeline=tl_default)
                self.assertEqual(len(stub_lc.wrap_calls), 0)
                self.assertIs(captured_exports[-1][0], raw_vae)
                self.assertEqual(captured_exports[-1][1], 0.0)

                # 2. Timeline vae_calibrator_strength=0.6 wraps once at boundary; export inherits 0.6 and gets raw_vae
                tl_cal = json.dumps({
                    "version": 1,
                    "vae_calibrator_strength": 0.6,
                    "boxes": [{"id": "b1", "frames": 39, "prompt": "A", "seed": 1}],
                    "render_continuous_export": True,
                })
                timeline_node.H3C_Timeline.execute(vae=raw_vae, name="seq1", timeline=tl_cal)
                self.assertEqual(len(stub_lc.wrap_calls), 1)
                self.assertEqual(stub_lc.wrap_calls[0][1], 0.6)
                self.assertIs(captured_exports[-1][0], raw_vae)
                self.assertEqual(captured_exports[-1][1], 0.6)

                # 3. Explicit export option override (including 0.0) takes precedence over timeline strength
                tl_override = json.dumps({
                    "version": 1,
                    "vae_calibrator_strength": 0.6,
                    "boxes": [{"id": "b1", "frames": 39, "prompt": "A", "seed": 1}],
                    "render_continuous_export": {"vae_calibrator_strength": 0.0},
                })
                timeline_node.H3C_Timeline.execute(vae=raw_vae, name="seq1", timeline=tl_override)
                self.assertEqual(captured_exports[-1][1], 0.0)

                # 4. Passing an already-wrapped CalibratedVAEWrapper does NOT double-wrap
                pre_wrapped = _StubCalibratedVAEWrapper(raw_vae, strength=0.4)
                prev_wraps = len(stub_lc.wrap_calls)
                timeline_node.H3C_Timeline.execute(vae=pre_wrapped, name="seq1", timeline=tl_cal)
                self.assertEqual(len(stub_lc.wrap_calls), prev_wraps)
                self.assertIs(captured_exports[-1][0], raw_vae)

    def test_timeline_execute_routes_wrapped_vae_to_flatten(self):
        from h3_continuity import timeline_node

        raw_vae = self._make_raw_vae()
        stub_lc = self._make_stub_learned_continuity()
        seen_flatten_vaes = []

        def fake_flatten(index, parsed, name, folder, manifest, width, height, context, carry_audio,
                         ref_image_size, audio_context_frames, clip, vae, audio_vae, negative, **kwargs):
            seen_flatten_vaes.append(vae)
            return "flattened"

        with tempfile.TemporaryDirectory() as tmp:
            tl_flatten = json.dumps({
                "version": 1,
                "vae_calibrator_strength": 0.75,
                "boxes": [{"id": "b1", "frames": 39, "prompt": "A", "seed": 1}],
                "render_flatten": "b1",
            })
            mod_patches = {"h3_continuity.learned_continuity": stub_lc, **self._make_stub_timeline_api_service()}
            with (
                mock.patch.dict(sys.modules, mod_patches),
                mock.patch.object(timeline_node.continuity, "sequences_root", return_value=tmp),
                mock.patch.object(timeline_node, "saved_manifest", return_value={"segments": []}),
                mock.patch.object(timeline_node.H3C_Timeline, "flatten", side_effect=fake_flatten),
            ):
                res = timeline_node.H3C_Timeline.execute(vae=raw_vae, name="seq1", timeline=tl_flatten)
                self.assertEqual(res, "flattened")
                self.assertEqual(len(seen_flatten_vaes), 1)
                self.assertIsInstance(seen_flatten_vaes[0], _StubCalibratedVAEWrapper)
                self.assertEqual(seen_flatten_vaes[0].strength, 0.75)

    def test_six_pixel_reencode_sites_and_raw_context_noise_delta(self):
        from h3_continuity import imported_videos, latents, timeline_node, timing

        raw_vae = self._make_raw_vae()
        wrapped = _StubCalibratedVAEWrapper(raw_vae, strength=0.5)

        def _make_video(frames):
            toks = timing.tokens_for_frames(frames)
            if _HAS_REAL_TORCH:
                import torch
                return torch.zeros((1, 24, toks, 2, 2), dtype=torch.float32)
            return _FakeTensor((1, 24, toks, 2, 2))

        def _make_audio(frames):
            ticks = timing.ticks_for_frames(frames)
            if _HAS_REAL_TORCH:
                import torch
                return torch.zeros((1, 32, 2, ticks), dtype=torch.float32)
            return _FakeTensor((1, 32, 2, ticks))

        video56 = _make_video(56)
        audio56 = _make_audio(56)

        # Call site 1: off-grid latents.window() calls CalibratedVAEWrapper.encode()
        prev_calls = wrapped.encode_calls
        win_v, _ = latents.window(video56, audio56, start=3, frames=22, vae=wrapped)
        self.assertEqual(wrapped.encode_calls, prev_calls + 1)
        self.assertEqual(win_v.shape, (1, 24, timing.tokens_for_frames(22), 2, 2))

        # Requirement 4: context_noise_delta() unwraps CalibratedVAEWrapper and calls raw_vae.encode()
        prev_wrapped = wrapped.encode_calls
        prev_raw = raw_vae.encode_calls
        if not _HAS_REAL_TORCH:
            import torch as stub_torch
            stub_torch.randn = lambda shape, **kw: _FakeTensor(shape)
            stub_torch.arange = lambda n, **kw: _FakeTensor((n,))
            stub_torch.cos = lambda x: x
            stub_torch.pi = math.pi
            stub_torch.Generator = lambda: types.SimpleNamespace(manual_seed=lambda _s: None)
        delta = latents.context_noise_delta(wrapped, video56, context_frames=22)
        self.assertEqual(wrapped.encode_calls, prev_wrapped)
        self.assertEqual(raw_vae.encode_calls, prev_raw + 2)
        self.assertEqual(delta.shape, (1, 24, timing.tokens_for_frames(22), 2, 2))

        # Call site 4: 5-frame bridge carry (_extract_edit_carry_clip) calls CalibratedVAEWrapper.encode()
        fake_5f = _FakeTensor((5, 32, 32, 3)) if not _HAS_REAL_TORCH else __import__("torch").zeros((5, 32, 32, 3))
        prev_calls = wrapped.encode_calls
        from h3_continuity import timeline as rules
        parsed_stub = rules.parse(json.dumps({
            "version": 1,
            "boxes": [{"id": "b1", "frames": 39, "prompt": "A", "seed": 1}],
        }))
        with (
            mock.patch.object(timeline_node, "_extract_visible_frames_srgb", return_value=fake_5f),
            mock.patch.object(timeline_node.bridges, "_resolve_side", return_value=("/tmp", {"index": 1, "frames": 39, "context_frames": 0})),
            mock.patch.object(timeline_node.stacks, "_active_patches", return_value=[]),
            mock.patch.object(timeline_node.store, "has_segment_latents", return_value=False),
        ):
            _, clip_v = timeline_node._extract_edit_carry_clip(
                "/tmp", parsed_stub, {"segments": [{"index": 1, "frames": 39, "context_frames": 0}]}, 0, 3, 32, 32, wrapped
            )
        self.assertEqual(wrapped.encode_calls, prev_calls + 1)
        self.assertEqual(clip_v.shape[2], timing.tokens_for_frames(5))

        # Call site 6: imported_videos.encode_clip_window() calls CalibratedVAEWrapper.encode()
        fake_22f = _FakeTensor((22, 32, 32, 3)) if not _HAS_REAL_TORCH else __import__("torch").zeros((22, 32, 32, 3))
        prev_calls = wrapped.encode_calls
        with (
            mock.patch.object(imported_videos, "_decode_clip_frames", return_value=fake_22f),
            mock.patch.object(imported_videos.media, "fit_frame_count", side_effect=lambda f, n: f),
            mock.patch.object(imported_videos.torch, "zeros", side_effect=lambda shape, **kw: _FakeTensor(shape), create=True)
            if not _HAS_REAL_TORCH else nullcontext(),
        ):
            imp_v, _, grid_f = imported_videos.encode_clip_window(
                "/tmp", {}, 0, 22, 32, 32, wrapped, carry_audio=False
            )
        self.assertEqual(wrapped.encode_calls, prev_calls + 1)
        self.assertEqual(imp_v.shape[2], timing.tokens_for_frames(grid_f))

        # Verify remaining call sites (composited tail carry L1682, bridge edge carry L1944, GPU flatten L5320)
        # all call `vae.encode(...)` with the boundary-wrapped `vae` and `context_noise_delta` uses `raw_vae`.
        src = (ROOT / "h3_continuity" / "timeline_node.py").read_text(encoding="utf-8")
        self.assertIn("tail_v = vae.encode(frames_t)", src)
        self.assertIn("edge_v = vae.encode(frames_t)", src)
        self.assertIn("clip_v = vae.encode(clip_srgb)", src)
        self.assertIn("video_latent = vae.encode(padded)", src)
        self.assertIn("noise_vae=raw_vae if parsed.context_noise else None", src)

    def test_export_continuous_latent_calibrates_before_chunks_and_skips_at_zero(self):
        from h3_continuity import continuous_decode, timing

        raw_vae = self._make_raw_vae()
        wrapped_vae = _StubCalibratedVAEWrapper(raw_vae, strength=0.8)
        scene_video = (
            __import__("torch").randn((1, 24, timing.tokens_for_frames(22), 2, 2))
            if _HAS_REAL_TORCH
            else _FakeTensor((1, 24, timing.tokens_for_frames(22), 2, 2), tag="raw_scene")
        )
        cal_calls = []
        seen_iter_args = []

        def fake_calibrator(z, *, strength=1.0, preserve_prefix_tokens=0):
            cal_calls.append((strength, preserve_prefix_tokens))
            if _HAS_REAL_TORCH:
                return z + 0.1 * strength
            return _FakeTensor(z.shape, fill=z.fill + 0.1 * strength, tag="calibrated_scene")

        stub_lc = types.ModuleType("h3_continuity.learned_continuity")
        load_calls = []

        def fake_load():
            load_calls.append(True)
            return None, fake_calibrator

        stub_lc.load_vae_roundtrip_calibrator = fake_load

        def fake_iter_chunks(vae_arg, z, check_cancel=None):
            seen_iter_args.append((vae_arg, z))
            return "mock", (x for x in ())

        class _FakeVideoStream:
            pix_fmt = "yuv420p"
            codec_context = types.SimpleNamespace(colorspace=None)

            def encode(self, _frame):
                return []

        class _FakeContainer:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def mux(self, _packets):
                return None

        with tempfile.TemporaryDirectory() as tmp:
            entry = {"index": 1, "frames": 22, "context_frames": 0, "latent_width": 32, "latent_height": 32}
            scene = continuous_decode.SceneRun(entries=[entry], leading_skip_frames=0, played_frames=22)

            with (
                mock.patch.dict(sys.modules, {"h3_continuity.learned_continuity": stub_lc}),
                mock.patch.object(continuous_decode.store, "load_manifest", return_value={"segments": [entry]}),
                mock.patch.object(continuous_decode.store, "load_segment_latents", return_value=(scene_video, None)),
                mock.patch.object(continuous_decode, "partition_scenes", return_value=[scene]),
                mock.patch.object(continuous_decode.latents, "stitch_scene_latents",
                                  return_value=(scene_video, None, {"crossfaded_seams": 0, "exact_seams": 0})),
                mock.patch.object(continuous_decode, "iter_video_vae_chunks", side_effect=fake_iter_chunks),
                mock.patch.object(continuous_decode.av, "open", return_value=_FakeContainer()),
                mock.patch.object(continuous_decode.media, "_add_video_stream", return_value=_FakeVideoStream()),
                mock.patch.object(continuous_decode.media, "_replace", side_effect=lambda src, dst: (dst, "")),
                mock.patch.object(continuous_decode.media, "resolve_delivery_spec", return_value={
                    "extension": ".mp4", "audio_format": "aac", "crf": 16,
                    "video_codec": "libx264", "video_bitrate": None, "audio_bitrate": None,
                }),
                mock.patch.object(continuous_decode.torch, "no_grad", new=nullcontext, create=True),
            ):
                # 1. strength=0.0 skips loading calibrator weights completely
                continuous_decode.export_continuous_latent(tmp, "seq", raw_vae, vae_calibrator_strength=0.0)
                self.assertEqual(len(load_calls), 0)
                self.assertEqual(len(cal_calls), 0)
                self.assertIs(seen_iter_args[-1][0], raw_vae)
                self.assertIs(seen_iter_args[-1][1], scene_video)

                # 2. strength=0.5 loads calibrator once and applies preserve_prefix_tokens=0 before chunk decode
                # Also passing a CalibratedVAEWrapper unwraps it to raw_vae (no double wrapping).
                continuous_decode.export_continuous_latent(tmp, "seq", wrapped_vae, vae_calibrator_strength=0.5)
                self.assertEqual(len(load_calls), 1)
                self.assertEqual(cal_calls, [(0.5, 0)])
                self.assertIs(seen_iter_args[-1][0], raw_vae)
                self.assertIsNot(seen_iter_args[-1][1], scene_video)

                # 3. Invalid strengths raise ValueError
                for bad in (-0.1, 1.2, True, float("nan"), float("inf")):
                    with self.assertRaises(ValueError):
                        continuous_decode.export_continuous_latent(tmp, "seq", raw_vae, vae_calibrator_strength=bad)

    def test_manifest_compatible_nodes_updated(self):
        manifest = json.loads((ROOT / "h3_continuity" / "weights" / "manifest.json").read_text(encoding="utf-8"))
        compat = manifest["artifacts"]["h3_vae_roundtrip_calibrator_v1.safetensors"]["compatible_nodes"]
        self.assertEqual(compat, ["H3C_ContextAVDecode", "H3C_ExportContinuousLatent", "H3C_Timeline"])


if __name__ == "__main__":
    unittest.main()
