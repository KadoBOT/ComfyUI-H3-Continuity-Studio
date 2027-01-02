"""Unit tests for CalibratedVAEWrapper timeline wiring and H3C_ExportContinuousLatent calibration.

Runs both with a real ComfyUI/torch environment and in standalone Python by installing lightweight
in-memory stubs (reusing tests.test_node_lifecycle_contract._install_comfy_stubs_if_needed) when
ComfyUI/torch are absent.
"""

from __future__ import annotations

import json
import math
import os
import sys
import tempfile
import types
import unittest
from contextlib import nullcontext
from fractions import Fraction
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

    def __init__(self, shape, fill: float = 0.25, dtype: str = "float32", device: str = "cpu", tag: str = "raw", token_values=None):
        self.shape = tuple(shape)
        self.ndim = len(self.shape)
        self.fill = float(fill)
        self.dtype = dtype
        self.device = device
        self.tag = tag
        if token_values is not None:
            self.token_values = list(token_values)
        elif self.ndim == 5:
            self.token_values = [self.fill] * self.shape[2]
        else:
            self.token_values = None

    def float(self):
        return self

    def cpu(self):
        return _FakeTensor(self.shape, self.fill, self.dtype, "cpu", self.tag, self.token_values)

    def detach(self):
        return self

    def clone(self):
        return _FakeTensor(self.shape, self.fill, self.dtype, self.device, self.tag, self.token_values)

    def copy_(self, _src):
        return self

    def contiguous(self):
        return self

    def to(self, *args, **kwargs):
        dev = kwargs.get("device", self.device)
        dt = kwargs.get("dtype", self.dtype)
        return _FakeTensor(self.shape, self.fill, dt, dev, self.tag, self.token_values)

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

    def squeeze(self, dim):
        s = list(self.shape)
        idx = dim if dim >= 0 else len(s) + dim
        if 0 <= idx < len(s) and s[idx] == 1:
            s.pop(idx)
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
        tok_vals = list(self.token_values) if self.token_values is not None else None
        dim = 0
        for part in item:
            if part is Ellipsis:
                break
            if dim >= len(new_shape):
                break
            if isinstance(part, slice):
                start, stop, step = part.indices(new_shape[dim])
                if dim == 2 and tok_vals is not None:
                    tok_vals = tok_vals[start:stop:step]
                new_shape[dim] = max(0, (stop - start + (step - 1)) // step)
                dim += 1
            elif isinstance(part, int):
                new_shape.pop(dim)
        return _FakeTensor(tuple(new_shape), self.fill, self.dtype, self.device, self.tag, tok_vals if len(new_shape) == 5 else None)

    def __setitem__(self, item, value):
        if (
            self.token_values is not None
            and isinstance(item, tuple)
            and len(item) >= 3
            and isinstance(item[2], slice)
            and isinstance(value, _FakeTensor)
            and value.token_values is not None
        ):
            start, stop, step = item[2].indices(self.shape[2])
            self.token_values[start:stop:step] = value.token_values[: len(range(start, stop, step))]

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


def _fake_cat(tensors, dim=0):
    first = tensors[0]
    shape = list(first.shape)
    shape[dim] = sum(int(t.shape[dim]) for t in tensors)
    tok_vals = None
    if dim == 2 and all(isinstance(t, _FakeTensor) and t.token_values is not None for t in tensors):
        tok_vals = []
        for t in tensors:
            tok_vals.extend(t.token_values)
    return _FakeTensor(tuple(shape), first.fill, first.dtype, first.device, first.tag, tok_vals)


class _StubCalibratedVAEWrapper:
    """Drop-in CalibratedVAEWrapper double for stub runs without torch."""

    def __init__(
        self,
        vae,
        calibrator=None,
        *,
        strength: float = 1.0,
        abs_offset: int = 0,
        weight_path=None,
        weight_name=None,
    ):
        self._vae = vae
        self._calibrator = calibrator
        self.strength = float(strength)
        self.abs_offset = int(abs_offset)
        self.weight_path = Path(weight_path) if weight_path is not None else None
        if weight_name is not None:
            self.weight_name = str(weight_name)
        elif self.weight_path is not None:
            self.weight_name = self.weight_path.name
        else:
            self.weight_name = None
        self.encode_calls = 0
        self.calibrate_calls = []

    def calibrate(self, latent, *, abs_offset=None, preserve_prefix_tokens=0, preserve_suffix_tokens=0):
        off = self.abs_offset if abs_offset is None else int(abs_offset)
        self.calibrate_calls.append(
            {
                "tokens": int(latent.shape[2]) if getattr(latent, "ndim", 0) >= 3 else 0,
                "abs_offset": off,
                "strength": self.strength,
                "preserve_prefix_tokens": int(preserve_prefix_tokens),
                "preserve_suffix_tokens": int(preserve_suffix_tokens),
            }
        )
        if self.strength == 0.0:
            return latent
        start = max(0, int(preserve_prefix_tokens))
        end = int(latent.shape[2]) - max(0, int(preserve_suffix_tokens))
        if isinstance(latent, _FakeTensor) and latent.token_values is not None:
            new_vals = list(latent.token_values)
            for idx in range(start, max(start, end)):
                new_vals[idx] = new_vals[idx] + 0.1 * self.strength
            return _FakeTensor(latent.shape, latent.fill, latent.dtype, latent.device, "calibrated", new_vals)
        if _HAS_REAL_TORCH:
            out = latent.clone()
            if start < end:
                out[:, :, start:end] = out[:, :, start:end] + 0.1 * self.strength
            return out
        return latent

    def encode(self, pixels, *args, **kwargs):
        self.encode_calls += 1
        encoded = self._vae.encode(pixels, *args, **kwargs)
        return self.calibrate(encoded)

    def decode(self, *args, **kwargs):
        return self._vae.decode(*args, **kwargs)

    def __getattr__(self, name):
        return getattr(self._vae, name)


_StubCalibratedVAEWrapper.__name__ = "CalibratedVAEWrapper"


def _make_raw_vae(device: str | None = None):
    from h3_continuity import timing

    class _RawVAE:
        def __init__(self):
            self.encode_calls = 0
            self.decode_calls = 0
            if device is not None:
                self.device = device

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


class TimelineParseAndLayoutKeyCalibratorTests(unittest.TestCase):
    """Timeline.parse() and layout_key() tests for vae_calibrator_strength."""

    def _parse(self, extra: dict | None = None, boxes: list[dict] | None = None):
        from h3_continuity import timeline as rules

        payload = {
            "version": 1,
            "boxes": boxes or [{"id": "b1", "frames": 39, "prompt": "Opening", "seed": 1}],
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

    def test_layout_key_omits_zero_and_invalidates_when_strength_changes(self):
        from h3_continuity import timeline as rules

        boxes = [
            {"id": "b1", "frames": 39, "prompt": "Opening", "seed": 1},
            {"id": "b2", "frames": 39, "prompt": "Continuing", "seed": 2, "cut": False},
        ]
        p_default = self._parse(boxes=boxes)
        p_zero = self._parse({"vae_calibrator_strength": 0.0}, boxes=boxes)
        p_half = self._parse({"vae_calibrator_strength": 0.5}, boxes=boxes)
        p_high = self._parse({"vae_calibrator_strength": 0.8}, boxes=boxes)

        for idx in (0, 1):
            # 0.0 stays bit-identical to omitted default
            self.assertNotIn("vae_calibrator_strength", rules._layout_payload(p_default, idx))
            self.assertEqual(rules.layout_key(p_default, idx), rules.layout_key(p_zero, idx))
            # Nonzero strength is included and invalidates layout_key on change
            self.assertEqual(rules._layout_payload(p_half, idx).get("vae_calibrator_strength"), 0.5)
            self.assertNotEqual(rules.layout_key(p_default, idx), rules.layout_key(p_half, idx))
            self.assertNotEqual(rules.layout_key(p_half, idx), rules.layout_key(p_high, idx))


class CalibratedVAETimelineAndExportTests(unittest.TestCase):
    """Behavioral wiring tests for H3C_Timeline, all 6 re-encode paths, raw external encodes, and continuous export."""

    def _make_stub_learned_continuity(self):
        stub = types.ModuleType("h3_continuity.learned_continuity")
        stub.CalibratedVAEWrapper = _StubCalibratedVAEWrapper
        stub.wrap_calls = []

        def wrap_vae_with_calibrator(vae, *, strength=1.0, abs_offset=0, path=None):
            req_s = float(strength)
            req_off = int(abs_offset)
            if isinstance(vae, _StubCalibratedVAEWrapper):
                if path is None and vae.strength == req_s and vae.abs_offset == req_off:
                    return vae
                base = vae._vae
            else:
                base = vae
            wrapped = _StubCalibratedVAEWrapper(
                base,
                strength=req_s,
                abs_offset=req_off,
                weight_path=path,
                weight_name=Path(path).name if path is not None else None,
            )
            stub.wrap_calls.append((base, req_s, req_off, path, wrapped))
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

    def test_timeline_execute_defers_weight_loading_on_continuous_export_and_finish(self):
        from h3_continuity import continuous_decode, timeline_node

        raw_vae = _make_raw_vae()
        stub_lc = self._make_stub_learned_continuity()
        captured_exports = []

        def fake_export(folder, seq_name, vae, **kwargs):
            captured_exports.append((vae, kwargs.get("vae_calibrator_strength")))
            return os.path.join(folder, f"{seq_name}_continuous.mp4"), "ok"

        with tempfile.TemporaryDirectory() as tmp:
            mod_patches = {"h3_continuity.learned_continuity": stub_lc, **self._make_stub_timeline_api_service()}
            with (
                mock.patch.dict(sys.modules, mod_patches),
                mock.patch.object(sys.modules["h3_continuity"], "learned_continuity", stub_lc, create=True),
                mock.patch.object(timeline_node.continuity, "sequences_root", return_value=tmp),
                mock.patch.object(continuous_decode, "export_continuous_latent", side_effect=fake_export),
            ):
                # 1. Default 0.0 skips wrapping and forwards 0.0
                tl_default = json.dumps({
                    "version": 1,
                    "boxes": [{"id": "b1", "frames": 39, "prompt": "A", "seed": 1}],
                    "render_continuous_export": True,
                })
                timeline_node.H3C_Timeline.execute(vae=raw_vae, name="seq1", timeline=tl_default)
                self.assertEqual(len(stub_lc.wrap_calls), 0)
                self.assertIs(captured_exports[-1][0], raw_vae)
                self.assertEqual(captured_exports[-1][1], 0.0)

                # 2. Timeline strength=0.6 with render_continuous_export NEVER eagerly wraps VAE
                #    and NEVER forwards parsed.vae_calibrator_strength to export (encode-only).
                tl_cal = json.dumps({
                    "version": 1,
                    "vae_calibrator_strength": 0.6,
                    "boxes": [{"id": "b1", "frames": 39, "prompt": "A", "seed": 1}],
                    "render_continuous_export": True,
                })
                timeline_node.H3C_Timeline.execute(vae=raw_vae, name="seq1", timeline=tl_cal)
                self.assertEqual(len(stub_lc.wrap_calls), 0)
                self.assertIs(captured_exports[-1][0], raw_vae)
                self.assertEqual(captured_exports[-1][1], 0.0)

                # 3. Explicit deprecated export override is ignored (still forwards 0.0) and logs a warning
                tl_override = json.dumps({
                    "version": 1,
                    "vae_calibrator_strength": 0.6,
                    "boxes": [{"id": "b1", "frames": 39, "prompt": "A", "seed": 1}],
                    "render_continuous_export": {"vae_calibrator_strength": 0.5},
                })
                with self.assertLogs("h3_continuity.timeline_node", level="WARNING") as cm:
                    timeline_node.H3C_Timeline.execute(vae=raw_vae, name="seq1", timeline=tl_override)
                self.assertTrue(any("deprecated" in msg.lower() for msg in cm.output))
                self.assertEqual(len(stub_lc.wrap_calls), 0)
                self.assertEqual(captured_exports[-1][1], 0.0)

                # Invalid explicit override still raises ValueError
                tl_bad_override = json.dumps({
                    "version": 1,
                    "boxes": [{"id": "b1", "frames": 39, "prompt": "A", "seed": 1}],
                    "render_continuous_export": {"vae_calibrator_strength": 1.5},
                })
                with self.assertRaises(ValueError):
                    timeline_node.H3C_Timeline.execute(vae=raw_vae, name="seq1", timeline=tl_bad_override)

                # 4. Pre-wrapped CalibratedVAEWrapper is unwrapped to raw_vae for continuous export
                pre_wrapped = _StubCalibratedVAEWrapper(raw_vae, strength=0.4)
                timeline_node.H3C_Timeline.execute(vae=pre_wrapped, name="seq1", timeline=tl_cal)
                self.assertEqual(len(stub_lc.wrap_calls), 0)
                self.assertIs(captured_exports[-1][0], raw_vae)

                # 5. Finish-only run (all boxes already taken -> early cls.finish) never loads weights
                tl_finish = json.dumps({
                    "version": 1,
                    "vae_calibrator_strength": 0.6,
                    "boxes": [{"id": "b1", "frames": 39, "prompt": "A", "seed": 1}],
                })
                entry = {"index": 1, "frames": 39, "context_frames": 0, "timeline": {"box": "b1"}}
                with (
                    mock.patch.object(timeline_node, "saved_manifest", return_value={"segments": [entry]}),
                    mock.patch.object(timeline_node.reference_replacements, "media", side_effect=lambda _p, imgs, auds, _l: (imgs, auds)),
                    mock.patch.object(timeline_node.store, "has_segment_latents", return_value=True),
                    mock.patch.object(timeline_node.H3C_Timeline, "finish", return_value="finished") as mock_finish,
                ):
                    res = timeline_node.H3C_Timeline.execute(
                        clip=object(), vae=raw_vae, name="seq1", timeline=tl_finish
                    )
                self.assertEqual(res, "finished")
                mock_finish.assert_called_once()
                self.assertEqual(len(stub_lc.wrap_calls), 0)

    def test_timeline_execute_routes_raw_vae_to_external_encodes_and_cal_vae_to_reencodes(self):
        from h3_continuity import timeline_node

        raw_vae = _make_raw_vae()
        stub_lc = self._make_stub_learned_continuity()
        seen = {}

        def fake_tail_carry(folder, parsed, prev_idx, prev_entry, ctx, carry_audio, vae, audio_vae, **kw):
            seen["tail_carry_vae"] = vae
            return _FakeTensor((1, 24, 11, 2, 2)), None, None

        def fake_cond_encode(box, eff_clip, vae, audio_vae, width, height, ref_image_size, *args, **kw):
            seen["conditioning_encode_vae"] = vae
            return [], {"samples": _FakeTensor((1, 24, 11, 2, 2))}

        def fake_add_guides(positive, latent, vae, guides):
            seen["add_guides_vae"] = vae
            return positive

        def fake_prepare_segment(sequence, latent, ctx, carry_audio, pos, neg, **kw):
            seen["noise_vae"] = kw.get("noise_vae")
            seg = types.SimpleNamespace(
                preserve_following=False, regeneration=None, lora_overrides=[],
                ending_video=None, ending_audio=None, timeline={}, box_order=[],
                restack=None, description="", timeline_complete=False,
                protection_source=None, bridge_splicer=None, carried_video=None,
            )
            return latent, pos, neg, seg, "info"

        with tempfile.TemporaryDirectory() as tmp:
            tl = json.dumps({
                "version": 1,
                "context_noise": True,
                "vae_calibrator_strength": 0.65,
                "boxes": [
                    {"id": "b1", "frames": 39, "prompt": "First", "seed": 1},
                    {"id": "b2", "frames": 39, "prompt": "Second", "seed": 2, "cut": False},
                ],
                "render_box": 2,
            })
            prev_entry = {"index": 1, "frames": 39, "context_frames": 0, "timeline": {"box": "b1", "mode": "t2va", "media": {}}}
            mod_patches = {"h3_continuity.learned_continuity": stub_lc, **self._make_stub_timeline_api_service()}
            with (
                mock.patch.dict(sys.modules, mod_patches),
                mock.patch.object(sys.modules["h3_continuity"], "learned_continuity", stub_lc, create=True),
                mock.patch.object(timeline_node.continuity, "sequences_root", return_value=tmp),
                mock.patch.object(timeline_node, "saved_manifest", return_value={"segments": [prev_entry]}),
                mock.patch.object(timeline_node.reference_replacements, "media", side_effect=lambda _p, imgs, auds, _l: (imgs, auds)),
                mock.patch.object(timeline_node.store, "has_segment_latents", return_value=True),
                mock.patch.object(timeline_node.store, "load_continuation_frame", return_value=None),
                mock.patch.object(timeline_node.regeneration, "inspect", return_value={"needs_rebuild": False}),
                mock.patch.object(timeline_node, "_resolve_tail_carry", side_effect=fake_tail_carry),
                mock.patch.object(timeline_node, "_tail_carry_digest", return_value="d"),
                mock.patch.object(timeline_node.conditioning, "encode", side_effect=fake_cond_encode),
                mock.patch.object(timeline_node.shot_preview, "add_guides", side_effect=fake_add_guides),
                mock.patch.object(timeline_node.continuity, "prepare_segment", side_effect=fake_prepare_segment),
                mock.patch.object(timeline_node.continuity, "apply_clip_loras_to_clip", side_effect=lambda c, _: c),
                mock.patch.object(timeline_node, "_status", return_value={}),
            ):
                # Pass a pre-wrapped VAE with stale strength 0.2 -> must unwrap to raw_vae and re-wrap at 0.65
                pre_wrapped = _StubCalibratedVAEWrapper(raw_vae, strength=0.2)
                timeline_node.H3C_Timeline.execute(
                    clip=object(), vae=pre_wrapped, name="seq1", timeline=tl, carry_audio=False
                )

        # External / first-gen encodes & context_noise receive raw_vae (NOT CalibratedVAEWrapper)
        self.assertIs(seen["conditioning_encode_vae"], raw_vae)
        self.assertIs(seen["add_guides_vae"], raw_vae)
        self.assertIs(seen["noise_vae"], raw_vae)
        # Pixel re-encode site (_resolve_tail_carry) receives CalibratedVAEWrapper(raw_vae, strength=0.65)
        self.assertIsInstance(seen["tail_carry_vae"], _StubCalibratedVAEWrapper)
        self.assertIs(seen["tail_carry_vae"]._vae, raw_vae)
        self.assertEqual(seen["tail_carry_vae"].strength, 0.65)

    def test_timeline_execute_routes_wrapped_vae_to_flatten(self):
        from h3_continuity import timeline_node

        raw_vae = _make_raw_vae()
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
                mock.patch.object(sys.modules["h3_continuity"], "learned_continuity", stub_lc, create=True),
                mock.patch.object(timeline_node.continuity, "sequences_root", return_value=tmp),
                mock.patch.object(timeline_node, "saved_manifest", return_value={"segments": []}),
                mock.patch.object(timeline_node.H3C_Timeline, "flatten", side_effect=fake_flatten),
            ):
                res = timeline_node.H3C_Timeline.execute(vae=raw_vae, name="seq1", timeline=tl_flatten)
                self.assertEqual(res, "flattened")
                self.assertEqual(len(seen_flatten_vaes), 1)
                self.assertIsInstance(seen_flatten_vaes[0], _StubCalibratedVAEWrapper)
                self.assertEqual(seen_flatten_vaes[0].strength, 0.75)

    def test_wired_calibrated_wrapper_preserved_across_all_seven_reencode_paths_at_default_strength(self):
        from h3_continuity import continuous_decode, timeline_node

        raw_vae = _make_raw_vae()
        custom_cal = object()
        custom_path = Path("/tmp/custom_h3_calibrator.safetensors")
        wired = _StubCalibratedVAEWrapper(
            raw_vae, custom_cal, strength=0.8, abs_offset=2, weight_path=custom_path
        )
        stub_lc = self._make_stub_learned_continuity()
        seen: dict[str, object] = {}

        def fake_flatten(index, parsed, name, folder, manifest, width, height, context, carry_audio,
                         ref_image_size, audio_context_frames, clip, vae, audio_vae, negative, **kwargs):
            seen["flatten_vae"] = vae
            return "flattened"

        def fake_patch(parsed, render_patch, **kwargs):
            seen["patch_vae"] = kwargs.get("vae")
            seen["patch_cal_vae"] = kwargs.get("cal_vae")
            return "patched"

        def fake_layer(chosen, parsed, name, folder, manifest, by_index, is_done, box_known, known, complete,
                       media, clip, vae, audio_vae, negative, **kwargs):
            seen["layer_vae"] = vae
            seen["layer_cal_vae"] = kwargs.get("cal_vae")
            return "layered"

        def fake_bridge(chosen, parsed, name, folder, manifest, by_index, is_done, known, complete,
                        clip, vae, audio_vae, ref_image_size, negative, **kwargs):
            seen["bridge_vae"] = vae
            seen["bridge_cal_vae"] = kwargs.get("cal_vae")
            return "bridged"

        def fake_replace(chosen, parsed, name, folder, manifest, by_index, is_done, known,
                         clip, vae, audio_vae, ref_image_size, negative, **kwargs):
            seen["replace_vae"] = vae
            seen["replace_cal_vae"] = kwargs.get("cal_vae")
            return "replaced"

        def fake_tail_carry(folder, parsed, prev_idx, prev_entry, ctx, carry_audio, vae, audio_vae, **kw):
            seen["tail_carry_vae"] = vae
            return _FakeTensor((1, 24, 11, 2, 2)), None, None

        def fake_vm_load(folder, by_index, memories, layer_entries, **kw):
            seen["visual_memory_vae"] = kw.get("vae")
            return [_FakeTensor((1, 24, 2, 2, 2))]

        def fake_cond_encode(box, eff_clip, vae, audio_vae, width, height, ref_image_size, *args, **kw):
            seen["conditioning_encode_vae"] = vae
            return [], {"samples": _FakeTensor((1, 24, 11, 2, 2))}

        def fake_add_guides(positive, latent, vae, guides):
            seen["add_guides_vae"] = vae
            return positive

        def fake_prepare_segment(sequence, latent, ctx, carry_audio, pos, neg, **kw):
            seen["noise_vae"] = kw.get("noise_vae")
            seg = types.SimpleNamespace(
                preserve_following=False, regeneration=None, lora_overrides=[],
                ending_video=None, ending_audio=None, timeline={}, box_order=[],
                restack=None, description="", timeline_complete=False,
                protection_source=None, bridge_splicer=None, carried_video=None,
            )
            return latent, pos, neg, seg, "info"

        def fake_export(folder, seq_name, vae, **kwargs):
            seen["export_vae"] = vae
            return os.path.join(folder, f"{seq_name}_continuous.mp4"), "ok"

        from contextlib import ExitStack

        with tempfile.TemporaryDirectory() as tmp:
            mod_patches = {"h3_continuity.learned_continuity": stub_lc, **self._make_stub_timeline_api_service()}
            prev_entry = {"index": 1, "frames": 39, "context_frames": 0, "timeline": {"box": "b1", "mode": "t2va", "media": {}}}
            patches = [
                mock.patch.dict(sys.modules, mod_patches),
                mock.patch.object(sys.modules["h3_continuity"], "learned_continuity", stub_lc, create=True),
                mock.patch.object(timeline_node.continuity, "sequences_root", return_value=tmp),
                mock.patch.object(timeline_node, "saved_manifest", return_value={"segments": [prev_entry]}),
                mock.patch.object(timeline_node.reference_replacements, "media", side_effect=lambda _p, imgs, auds, _l: (imgs, auds)),
                mock.patch.object(timeline_node.store, "has_segment_latents", return_value=True),
                mock.patch.object(timeline_node.store, "load_continuation_frame", return_value=None),
                mock.patch.object(timeline_node.regeneration, "inspect", return_value={"needs_rebuild": False}),
                mock.patch.object(timeline_node.H3C_Timeline, "flatten", side_effect=fake_flatten),
                mock.patch.object(timeline_node.H3C_Timeline, "patch", side_effect=fake_patch),
                mock.patch.object(timeline_node.H3C_Timeline, "layer", side_effect=fake_layer),
                mock.patch.object(timeline_node.H3C_Timeline, "bridge", side_effect=fake_bridge),
                mock.patch.object(timeline_node.H3C_Timeline, "replace", side_effect=fake_replace),
                mock.patch.object(timeline_node, "_resolve_tail_carry", side_effect=fake_tail_carry),
                mock.patch.object(timeline_node, "_tail_carry_digest", return_value="d"),
                mock.patch.object(timeline_node.visual_memory, "records", return_value=[{"index": 1, "frames": 5}]),
                mock.patch.object(timeline_node.visual_memory, "load", side_effect=fake_vm_load),
                mock.patch.object(timeline_node.visual_memory, "load_pixels", return_value=[]),
                mock.patch.object(timeline_node.visual_memory, "box_prompt", side_effect=lambda _p, _i, _c, b, _m, **k: b.prompt),
                mock.patch.object(timeline_node.conditioning, "encode", side_effect=fake_cond_encode),
                mock.patch.object(timeline_node.shot_preview, "add_guides", side_effect=fake_add_guides),
                mock.patch.object(timeline_node.continuity, "prepare_segment", side_effect=fake_prepare_segment),
                mock.patch.object(timeline_node.continuity, "apply_clip_loras_to_clip", side_effect=lambda c, _: c),
                mock.patch.object(timeline_node, "_status", return_value={}),
                mock.patch.object(continuous_decode, "export_continuous_latent", side_effect=fake_export),
            ]
            with ExitStack() as stack:
                for p in patches:
                    stack.enter_context(p)
                # 1. cls.flatten (default vae_calibrator_strength omitted -> 0.0)
                tl_flatten = json.dumps({
                    "version": 1,
                    "boxes": [{"id": "b1", "frames": 39, "prompt": "A", "seed": 1}],
                    "render_flatten": "b1",
                })
                self.assertEqual(
                    timeline_node.H3C_Timeline.execute(vae=wired, name="seq1", timeline=tl_flatten),
                    "flattened",
                )

                # 2. cls.patch
                tl_patch = json.dumps({
                    "version": 1,
                    "boxes": [{"id": "b1", "frames": 39, "prompt": "A", "seed": 1}],
                    "render_patch": "p1",
                })
                self.assertEqual(
                    timeline_node.H3C_Timeline.execute(clip=object(), vae=wired, name="seq1", timeline=tl_patch),
                    "patched",
                )

                # 3. cls.layer
                layer_state = types.SimpleNamespace(status="next", layer={"id": "l1"})
                tl_layer = json.dumps({
                    "version": 1,
                    "requires": ["video-layers-1"],
                    "boxes": [{
                        "id": "b1",
                        "frames": 39,
                        "prompt": "A",
                        "seed": 1,
                        "layers": [{"id": "l1", "prompt": "Overlay", "seed": 3}],
                        "switch": {"fade": 0, "cuts": [{"at": 20, "to": "l1"}]},
                    }],
                })
                with mock.patch.object(timeline_node.layers, "states", return_value=[layer_state]):
                    self.assertEqual(
                        timeline_node.H3C_Timeline.execute(clip=object(), vae=wired, name="seq1", timeline=tl_layer),
                        "layered",
                    )

                # 4. cls.bridge
                bridge_state = types.SimpleNamespace(status="next", bridge={"before": "b2"}, index=1)
                tl_bridge = json.dumps({
                    "version": 1,
                    "boxes": [
                        {"id": "b1", "frames": 39, "prompt": "A", "seed": 1},
                        {"id": "b2", "frames": 39, "prompt": "B", "seed": 2, "cut": True},
                    ],
                    "bridges": [{"before": "b2", "mode": "edit", "left": 6, "right": 6, "prompt": "Join", "seed": 4}],
                    "render_bridge": "b2",
                })
                with mock.patch.object(timeline_node.bridges, "states", return_value=[bridge_state]):
                    self.assertEqual(
                        timeline_node.H3C_Timeline.execute(clip=object(), vae=wired, name="seq1", timeline=tl_bridge),
                        "bridged",
                    )

                # 5. cls.replace
                replace_state = types.SimpleNamespace(status="next", bridge={"before": "b2"}, index=1)
                tl_replace = json.dumps({
                    "version": 1,
                    "boxes": [
                        {"id": "b1", "frames": 39, "prompt": "A", "seed": 1},
                        {"id": "b2", "frames": 39, "prompt": "B", "seed": 2, "cut": True},
                    ],
                    "bridges": [{"before": "b2", "mode": "replace", "left": 6, "right": 6, "prompt": "Replace", "seed": 5}],
                    "render_bridge": "b2",
                })
                with mock.patch.object(timeline_node.replacement_candidates, "states", return_value=[replace_state]):
                    self.assertEqual(
                        timeline_node.H3C_Timeline.execute(clip=object(), vae=wired, name="seq1", timeline=tl_replace),
                        "replaced",
                    )

                # 6 & 7. _resolve_tail_carry + visual_memory.load (plus raw_vae for first-gen/guides/context_noise)
                tl_cont = json.dumps({
                    "version": 1,
                    "context_noise": True,
                    "boxes": [
                        {"id": "b1", "frames": 39, "prompt": "First", "seed": 1},
                        {"id": "b2", "frames": 39, "prompt": "Second", "seed": 2, "cut": False},
                    ],
                    "render_box": 2,
                })
                timeline_node.H3C_Timeline.execute(
                    clip=object(), vae=wired, name="seq1", timeline=tl_cont, carry_audio=False
                )

                # Continuous export still receives raw_vae
                tl_export = json.dumps({
                    "version": 1,
                    "boxes": [{"id": "b1", "frames": 39, "prompt": "A", "seed": 1}],
                    "render_continuous_export": True,
                })
                timeline_node.H3C_Timeline.execute(vae=wired, name="seq1", timeline=tl_export)

        # All 7 multi-hop re-encode paths receive the EXACT wired CalibratedVAEWrapper
        for key in (
            "flatten_vae",
            "patch_cal_vae",
            "layer_cal_vae",
            "bridge_cal_vae",
            "replace_cal_vae",
            "tail_carry_vae",
            "visual_memory_vae",
        ):
            with self.subTest(path=key):
                self.assertIs(seen[key], wired)
        # No bundled weight reload occurred
        self.assertEqual(len(stub_lc.wrap_calls), 0)
        # First-generation encodes, guides, context_noise, continuous export, and non-cal vae args stay raw_vae
        for key in (
            "patch_vae",
            "layer_vae",
            "bridge_vae",
            "replace_vae",
            "conditioning_encode_vae",
            "add_guides_vae",
            "noise_vae",
            "export_vae",
        ):
            with self.subTest(raw_path=key):
                self.assertIs(seen[key], raw_vae)

    def test_wired_calibrated_wrapper_zero_strength_falls_back_to_raw_vae(self):
        from h3_continuity import timeline_node

        raw_vae = _make_raw_vae()
        wired_zero = _StubCalibratedVAEWrapper(raw_vae, object(), strength=0.0, weight_path="/tmp/custom.safetensors")
        stub_lc = self._make_stub_learned_continuity()
        seen_flatten = []

        def fake_flatten(index, parsed, name, folder, manifest, width, height, context, carry_audio,
                         ref_image_size, audio_context_frames, clip, vae, audio_vae, negative, **kwargs):
            seen_flatten.append(vae)
            return "flattened"

        with tempfile.TemporaryDirectory() as tmp:
            tl_flatten = json.dumps({
                "version": 1,
                "boxes": [{"id": "b1", "frames": 39, "prompt": "A", "seed": 1}],
                "render_flatten": "b1",
            })
            mod_patches = {"h3_continuity.learned_continuity": stub_lc, **self._make_stub_timeline_api_service()}
            with (
                mock.patch.dict(sys.modules, mod_patches),
                mock.patch.object(sys.modules["h3_continuity"], "learned_continuity", stub_lc, create=True),
                mock.patch.object(timeline_node.continuity, "sequences_root", return_value=tmp),
                mock.patch.object(timeline_node, "saved_manifest", return_value={"segments": []}),
                mock.patch.object(timeline_node.H3C_Timeline, "flatten", side_effect=fake_flatten),
            ):
                timeline_node.H3C_Timeline.execute(vae=wired_zero, name="seq1", timeline=tl_flatten)

        self.assertEqual(len(seen_flatten), 1)
        self.assertIs(seen_flatten[0], raw_vae)
        self.assertEqual(len(stub_lc.wrap_calls), 0)

    def test_timeline_strength_override_retains_custom_calibrator_and_weight_path(self):
        from h3_continuity import timeline_node

        raw_vae = _make_raw_vae()
        custom_cal = object()
        custom_path = Path("/tmp/custom_override_cal.safetensors")
        wired = _StubCalibratedVAEWrapper(
            raw_vae, custom_cal, strength=0.2, abs_offset=3, weight_path=custom_path
        )
        stub_lc = self._make_stub_learned_continuity()
        seen = {}

        def fake_tail_carry(folder, parsed, prev_idx, prev_entry, ctx, carry_audio, vae, audio_vae, **kw):
            seen["tail_carry_vae"] = vae
            return _FakeTensor((1, 24, 11, 2, 2)), None, None

        def fake_cond_encode(box, eff_clip, vae, audio_vae, width, height, ref_image_size, *args, **kw):
            seen["conditioning_encode_vae"] = vae
            return [], {"samples": _FakeTensor((1, 24, 11, 2, 2))}

        def fake_add_guides(positive, latent, vae, guides):
            seen["add_guides_vae"] = vae
            return positive

        def fake_prepare_segment(sequence, latent, ctx, carry_audio, pos, neg, **kw):
            seen["noise_vae"] = kw.get("noise_vae")
            seg = types.SimpleNamespace(
                preserve_following=False, regeneration=None, lora_overrides=[],
                ending_video=None, ending_audio=None, timeline={}, box_order=[],
                restack=None, description="", timeline_complete=False,
                protection_source=None, bridge_splicer=None, carried_video=None,
            )
            return latent, pos, neg, seg, "info"

        with tempfile.TemporaryDirectory() as tmp:
            tl = json.dumps({
                "version": 1,
                "context_noise": True,
                "vae_calibrator_strength": 0.65,
                "boxes": [
                    {"id": "b1", "frames": 39, "prompt": "First", "seed": 1},
                    {"id": "b2", "frames": 39, "prompt": "Second", "seed": 2, "cut": False},
                ],
                "render_box": 2,
            })
            prev_entry = {"index": 1, "frames": 39, "context_frames": 0, "timeline": {"box": "b1", "mode": "t2va", "media": {}}}
            mod_patches = {"h3_continuity.learned_continuity": stub_lc, **self._make_stub_timeline_api_service()}
            with (
                mock.patch.dict(sys.modules, mod_patches),
                mock.patch.object(sys.modules["h3_continuity"], "learned_continuity", stub_lc, create=True),
                mock.patch.object(timeline_node.continuity, "sequences_root", return_value=tmp),
                mock.patch.object(timeline_node, "saved_manifest", return_value={"segments": [prev_entry]}),
                mock.patch.object(timeline_node.reference_replacements, "media", side_effect=lambda _p, imgs, auds, _l: (imgs, auds)),
                mock.patch.object(timeline_node.store, "has_segment_latents", return_value=True),
                mock.patch.object(timeline_node.store, "load_continuation_frame", return_value=None),
                mock.patch.object(timeline_node.regeneration, "inspect", return_value={"needs_rebuild": False}),
                mock.patch.object(timeline_node, "_resolve_tail_carry", side_effect=fake_tail_carry),
                mock.patch.object(timeline_node, "_tail_carry_digest", return_value="d"),
                mock.patch.object(timeline_node.conditioning, "encode", side_effect=fake_cond_encode),
                mock.patch.object(timeline_node.shot_preview, "add_guides", side_effect=fake_add_guides),
                mock.patch.object(timeline_node.continuity, "prepare_segment", side_effect=fake_prepare_segment),
                mock.patch.object(timeline_node.continuity, "apply_clip_loras_to_clip", side_effect=lambda c, _: c),
                mock.patch.object(timeline_node, "_status", return_value={}),
            ):
                timeline_node.H3C_Timeline.execute(
                    clip=object(), vae=wired, name="seq1", timeline=tl, carry_audio=False
                )

        # First-gen / guides / context_noise stay raw_vae
        self.assertIs(seen["conditioning_encode_vae"], raw_vae)
        self.assertIs(seen["add_guides_vae"], raw_vae)
        self.assertIs(seen["noise_vae"], raw_vae)
        # Re-encode path gets overridden strength=0.65 with the SAME custom _calibrator, abs_offset, and weight_path
        resolved = seen["tail_carry_vae"]
        self.assertIsInstance(resolved, _StubCalibratedVAEWrapper)
        self.assertIsNot(resolved, wired)
        self.assertIs(resolved._vae, raw_vae)
        self.assertIs(resolved._calibrator, custom_cal)
        self.assertEqual(resolved.strength, 0.65)
        self.assertEqual(resolved.abs_offset, 3)
        self.assertEqual(resolved.weight_path, custom_path)
        self.assertEqual(resolved.weight_name, custom_path.name)
        # Must NOT have reloaded bundled weights via wrap_vae_with_calibrator
        self.assertEqual(len(stub_lc.wrap_calls), 0)

    def test_timeline_fingerprint_tracks_wired_calibrator_weight_and_strength(self):
        from h3_continuity import timeline_node

        raw_vae = _make_raw_vae()
        tl_default = json.dumps({
            "version": 1,
            "boxes": [{"id": "b1", "frames": 39, "prompt": "A", "seed": 1}],
        })
        tl_override = json.dumps({
            "version": 1,
            "vae_calibrator_strength": 0.65,
            "boxes": [{"id": "b1", "frames": 39, "prompt": "A", "seed": 1}],
        })

        with tempfile.TemporaryDirectory() as tmp:
            cal_a = Path(tmp) / "cal_custom_a.safetensors"
            cal_b = Path(tmp) / "cal_custom_b.safetensors"
            cal_a.write_bytes(b"cal-a-v1" * 16)
            cal_b.write_bytes(b"cal-b-v1" * 16)

            with mock.patch.object(timeline_node.continuity, "sequences_root", return_value=tmp):
                fp_raw = timeline_node.H3C_Timeline.fingerprint_inputs("seq_fp", timeline=tl_default, vae=raw_vae)

                wired_a = _StubCalibratedVAEWrapper(raw_vae, object(), strength=0.8, weight_path=cal_a)
                fp_a1 = timeline_node.H3C_Timeline.fingerprint_inputs("seq_fp", timeline=tl_default, vae=wired_a)
                self.assertNotEqual(fp_a1, fp_raw)

                # Changing wired wrapper strength invalidates fingerprint
                wired_a_half = _StubCalibratedVAEWrapper(raw_vae, object(), strength=0.5, weight_path=cal_a)
                fp_a_half = timeline_node.H3C_Timeline.fingerprint_inputs("seq_fp", timeline=tl_default, vae=wired_a_half)
                self.assertNotEqual(fp_a_half, fp_a1)

                # Switching weight file path invalidates fingerprint
                wired_b = _StubCalibratedVAEWrapper(raw_vae, object(), strength=0.8, weight_path=cal_b)
                fp_b = timeline_node.H3C_Timeline.fingerprint_inputs("seq_fp", timeline=tl_default, vae=wired_b)
                self.assertNotEqual(fp_b, fp_a1)

                # Mutating weight file content on disk invalidates fingerprint
                cal_a.write_bytes(b"cal-a-v2-mutated-contents" * 16)
                fp_a2 = timeline_node.H3C_Timeline.fingerprint_inputs("seq_fp", timeline=tl_default, vae=wired_a)
                self.assertNotEqual(fp_a2, fp_a1)

                # Timeline strength override + wired wrapper tracks custom weight file and overridden strength
                fp_override_1 = timeline_node.H3C_Timeline.fingerprint_inputs("seq_fp", timeline=tl_override, vae=wired_a)
                self.assertNotEqual(fp_override_1, fp_a2)
                cal_a.write_bytes(b"cal-a-v3-mutated-again" * 16)
                fp_override_2 = timeline_node.H3C_Timeline.fingerprint_inputs("seq_fp", timeline=tl_override, vae=wired_a)
                self.assertNotEqual(fp_override_2, fp_override_1)

                # Wired wrapper with strength=0.0 at default timeline matches raw_vae (calibration off)
                wired_zero = _StubCalibratedVAEWrapper(raw_vae, object(), strength=0.0, weight_path=cal_a)
                fp_zero = timeline_node.H3C_Timeline.fingerprint_inputs("seq_fp", timeline=tl_default, vae=wired_zero)
                self.assertEqual(fp_zero, fp_raw)

                # Invalid strength on wired wrapper propagates bare NaN
                wired_nan = _StubCalibratedVAEWrapper(raw_vae, object(), strength=0.5, weight_path=cal_a)
                wired_nan.strength = float("nan")
                fp_nan = timeline_node.H3C_Timeline.fingerprint_inputs("seq_fp", timeline=tl_default, vae=wired_nan)
                self.assertIsInstance(fp_nan, float)
                self.assertTrue(math.isnan(fp_nan))

    def test_six_pixel_reencode_sites_and_raw_context_noise_delta(self):
        from h3_continuity import imported_videos, latents, media, timeline as rules, timeline_node, timing

        raw_vae = _make_raw_vae()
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

        # Raw differential context_noise_delta() unwraps CalibratedVAEWrapper and calls raw_vae.encode()
        prev_wrapped = wrapped.encode_calls
        prev_raw = raw_vae.encode_calls
        if not _HAS_REAL_TORCH:
            import torch as stub_torch
            ctx_patches = (
                mock.patch.object(stub_torch, "randn", side_effect=lambda shape, **kw: _FakeTensor(shape), create=True),
                mock.patch.object(stub_torch, "arange", side_effect=lambda n, **kw: _FakeTensor((n,)), create=True),
                mock.patch.object(stub_torch, "cos", side_effect=lambda x: x, create=True),
                mock.patch.object(stub_torch, "pi", math.pi, create=True),
                mock.patch.object(stub_torch, "Generator", side_effect=lambda: types.SimpleNamespace(manual_seed=lambda _s: None), create=True),
            )
        else:
            ctx_patches = ()
        with (ctx_patches[0] if ctx_patches else nullcontext()), \
             (ctx_patches[1] if len(ctx_patches) > 1 else nullcontext()), \
             (ctx_patches[2] if len(ctx_patches) > 2 else nullcontext()), \
             (ctx_patches[3] if len(ctx_patches) > 3 else nullcontext()), \
             (ctx_patches[4] if len(ctx_patches) > 4 else nullcontext()):
            delta = latents.context_noise_delta(wrapped, video56, context_frames=22)
        self.assertEqual(wrapped.encode_calls, prev_wrapped)
        self.assertEqual(raw_vae.encode_calls, prev_raw + 2)
        self.assertEqual(delta.shape, (1, 24, timing.tokens_for_frames(22), 2, 2))

        parsed_stub = rules.parse(json.dumps({
            "version": 1,
            "boxes": [{"id": "b1", "frames": 39, "prompt": "A", "seed": 1}],
        }))

        # Helper fake av container & numpy stack for composited pixel re-encode call sites (2, 3, 5)
        class _FakeAVDecodeContainer:
            def __init__(self, n_frames):
                self._n = n_frames

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def decode(self, video=0):
                return [object() for _ in range(self._n)]

        def _fake_from_numpy(arr):
            if _HAS_REAL_TORCH:
                import torch
                return torch.zeros((len(arr), 32, 32, 3), dtype=torch.float32)
            return _FakeTensor((len(arr), 32, 32, 3))

        fake_np = types.SimpleNamespace(stack=lambda items, axis=0: items)
        fake_av = types.SimpleNamespace(open=lambda _p: _FakeAVDecodeContainer(39))

        # Call site 2: composited tail carry (_resolve_tail_carry) calls CalibratedVAEWrapper.encode()
        prev_calls = wrapped.encode_calls
        stack_entry = {"video": {"file": "stack.mp4", "width": 32, "height": 32}}
        base_entry = {"index": 1, "frames": 39, "context_frames": 0, "latent_width": 32, "latent_height": 32}
        import torch as mod_torch
        with (
            mock.patch.dict(sys.modules, {"av": fake_av, "numpy": fake_np}),
            mock.patch.object(mod_torch, "from_numpy", side_effect=_fake_from_numpy, create=True),
            mock.patch.object(timeline_node, "saved_manifest", return_value={"segments": [base_entry]}),
            mock.patch.object(timeline_node.stacks, "_resolve_base_entry", return_value=("/tmp", base_entry)),
            mock.patch.object(timeline_node.stacks, "_box_trim", return_value=(0, 39, 39)),
            mock.patch.object(timeline_node.stacks, "_box_freeze", return_value=None),
            mock.patch.object(timeline_node.stacks, "_active_patches", return_value=[]),
            mock.patch.object(timeline_node.stacks, "has_clip_edits", return_value=True),
            mock.patch.object(timeline_node.stacks, "ensure_clip_stack", return_value=stack_entry),
            mock.patch.object(timeline_node.store, "has_segment_latents", return_value=False),
            mock.patch.object(media, "_signature", return_value=(32, 32, 39, None, Fraction(24), "sRGB")),
            mock.patch.object(media, "_source_frames", return_value=39),
            mock.patch.object(media, "_picks", return_value=(list(range(39)), Fraction(0))),
            mock.patch.object(media, "_frame_to_rgb", return_value=object()),
        ):
            tail_v, _, _ = timeline_node._resolve_tail_carry(
                "/tmp", parsed_stub, 0, base_entry, 22, False, wrapped, None, width=32, height=32
            )
        self.assertEqual(wrapped.encode_calls, prev_calls + 1)
        self.assertEqual(tail_v.shape[2], timing.tokens_for_frames(22))

        # Call site 3: composited bridge edge carry (_resolve_bridge_edge) calls CalibratedVAEWrapper.encode()
        prev_calls = wrapped.encode_calls
        with (
            mock.patch.dict(sys.modules, {"av": fake_av, "numpy": fake_np}),
            mock.patch.object(mod_torch, "from_numpy", side_effect=_fake_from_numpy, create=True),
            mock.patch.object(timeline_node.stacks, "_resolve_base_entry", return_value=("/tmp", base_entry)),
            mock.patch.object(timeline_node.stacks, "_box_trim", return_value=(0, 39, 39)),
            mock.patch.object(timeline_node.stacks, "_box_freeze", return_value=None),
            mock.patch.object(timeline_node.stacks, "_active_patches", return_value=[]),
            mock.patch.object(timeline_node.stacks, "ensure_clip_stack", return_value=stack_entry),
            mock.patch.object(timeline_node.store, "has_segment_latents", return_value=False),
            mock.patch.object(media, "_signature", return_value=(32, 32, 39, None, Fraction(24), "sRGB")),
            mock.patch.object(media, "_source_frames", return_value=39),
            mock.patch.object(media, "_picks", return_value=(list(range(39)), Fraction(0))),
            mock.patch.object(media, "_frame_to_rgb", return_value=object()),
        ):
            edge_v, _, _ = timeline_node._resolve_bridge_edge(
                "/tmp", parsed_stub, {"segments": [base_entry]}, 0, 22, "before", 32, 32, False, wrapped, None
            )
        self.assertEqual(wrapped.encode_calls, prev_calls + 1)
        self.assertEqual(edge_v.shape[2], timing.tokens_for_frames(22))

        # Call site 4: 5-frame bridge carry (_extract_edit_carry_clip) calls CalibratedVAEWrapper.encode()
        fake_5f = _FakeTensor((5, 32, 32, 3)) if not _HAS_REAL_TORCH else __import__("torch").zeros((5, 32, 32, 3))
        prev_calls = wrapped.encode_calls
        with (
            mock.patch.object(timeline_node, "_extract_visible_frames_srgb", return_value=fake_5f),
            mock.patch.object(timeline_node.bridges, "_resolve_side", return_value=("/tmp", base_entry)),
            mock.patch.object(timeline_node.stacks, "_active_patches", return_value=[]),
            mock.patch.object(timeline_node.store, "has_segment_latents", return_value=False),
        ):
            _, clip_v = timeline_node._extract_edit_carry_clip(
                "/tmp", parsed_stub, {"segments": [base_entry]}, 0, 3, 32, 32, wrapped
            )
        self.assertEqual(wrapped.encode_calls, prev_calls + 1)
        self.assertEqual(clip_v.shape[2], timing.tokens_for_frames(5))

        # Call site 6: imported_videos.encode_clip_window() -> chunked_encode.encode_video_file()
        # Encodes chunks with raw_vae and applies CalibratedVAEWrapper.calibrate() once on the assembled latent.
        from h3_continuity import chunked_encode

        def _fake_iter_picked_rgb_frames(*_args, **_kwargs):
            if _HAS_REAL_TORCH:
                import numpy as real_np
                for _ in range(22):
                    yield real_np.zeros((32, 32, 3), dtype=real_np.float32)
            else:
                for _ in range(22):
                    yield _FakeTensor((32, 32, 3))

        prev_wrapped_encode = wrapped.encode_calls
        prev_raw_encode = raw_vae.encode_calls
        prev_cal_calls = len(wrapped.calibrate_calls)
        with (
            mock.patch.object(os.path, "isfile", return_value=True),
            mock.patch.object(chunked_encode, "_iter_picked_rgb_frames", side_effect=_fake_iter_picked_rgb_frames),
            mock.patch.object(media, "_signature", return_value=(32, 32, 22, None, Fraction(24), "sRGB")),
            mock.patch.object(media, "_source_frames", return_value=22),
            mock.patch.object(media, "_picks", return_value=(list(range(22)), Fraction(0))),
            mock.patch.object(chunked_encode.torch, "float16", "float16", create=True)
            if not _HAS_REAL_TORCH else nullcontext(),
            mock.patch.object(chunked_encode.torch, "dtype", type(None), create=True)
            if not _HAS_REAL_TORCH else nullcontext(),
            mock.patch.object(chunked_encode.torch, "empty", side_effect=lambda shape, **kw: _FakeTensor(shape), create=True)
            if not _HAS_REAL_TORCH else nullcontext(),
            mock.patch.object(chunked_encode.torch, "from_numpy", side_effect=lambda arr: arr, create=True)
            if not _HAS_REAL_TORCH else nullcontext(),
            mock.patch.object(chunked_encode.torch, "no_grad", side_effect=nullcontext, create=True)
            if not _HAS_REAL_TORCH else nullcontext(),
            mock.patch.object(chunked_encode.torch, "cat", side_effect=_fake_cat, create=True)
            if not _HAS_REAL_TORCH else nullcontext(),
            mock.patch.object(imported_videos.torch, "zeros", side_effect=lambda shape, **kw: _FakeTensor(shape), create=True)
            if not _HAS_REAL_TORCH else nullcontext(),
        ):
            imp_v, _, grid_f = imported_videos.encode_clip_window(
                "/tmp", {"video": {"file": "clip.mp4"}}, 0, 22, 32, 32, wrapped, carry_audio=False
            )
        self.assertEqual(wrapped.encode_calls, prev_wrapped_encode)
        self.assertEqual(raw_vae.encode_calls, prev_raw_encode + 1)
        self.assertEqual(len(wrapped.calibrate_calls), prev_cal_calls + 1)
        self.assertEqual(wrapped.calibrate_calls[-1]["tokens"], timing.tokens_for_frames(grid_f))
        self.assertEqual(wrapped.calibrate_calls[-1]["preserve_prefix_tokens"], 0)
        self.assertEqual(imp_v.shape[2], timing.tokens_for_frames(grid_f))

    def test_chunked_encode_multi_chunk_calibrates_assembled_latent_once(self):
        from h3_continuity import chunked_encode, media, timing

        raw_vae = _make_raw_vae()
        wrapped = _StubCalibratedVAEWrapper(raw_vae, strength=0.6, abs_offset=0)
        grid_frames = 90  # 27 tokens; with max_chunk_frames=56 -> 2 chunks

        def _fake_iter_picked_rgb_frames(*_args, **_kwargs):
            if _HAS_REAL_TORCH:
                import numpy as real_np
                for _ in range(grid_frames):
                    yield real_np.zeros((32, 32, 3), dtype=real_np.float32)
            else:
                for _ in range(grid_frames):
                    yield _FakeTensor((32, 32, 3))

        with (
            mock.patch.object(os.path, "isfile", return_value=True),
            mock.patch.object(chunked_encode, "_iter_picked_rgb_frames", side_effect=_fake_iter_picked_rgb_frames),
            mock.patch.object(media, "_signature", return_value=(32, 32, grid_frames, None, Fraction(24), "sRGB")),
            mock.patch.object(media, "_source_frames", return_value=grid_frames),
            mock.patch.object(media, "_picks", return_value=(list(range(grid_frames)), Fraction(0))),
            mock.patch.object(chunked_encode.torch, "float16", "float16", create=True)
            if not _HAS_REAL_TORCH else nullcontext(),
            mock.patch.object(chunked_encode.torch, "dtype", type(None), create=True)
            if not _HAS_REAL_TORCH else nullcontext(),
            mock.patch.object(chunked_encode.torch, "empty", side_effect=lambda shape, **kw: _FakeTensor(shape), create=True)
            if not _HAS_REAL_TORCH else nullcontext(),
            mock.patch.object(chunked_encode.torch, "from_numpy", side_effect=lambda arr: arr, create=True)
            if not _HAS_REAL_TORCH else nullcontext(),
            mock.patch.object(chunked_encode.torch, "no_grad", side_effect=nullcontext, create=True)
            if not _HAS_REAL_TORCH else nullcontext(),
            mock.patch.object(chunked_encode.torch, "cat", side_effect=_fake_cat, create=True)
            if not _HAS_REAL_TORCH else nullcontext(),
        ):
            assembled, _ = chunked_encode.encode_video_file(
                "/tmp/multi.mp4",
                start_frame=0,
                frame_count=grid_frames,
                grid_frames=grid_frames,
                width=32,
                height=32,
                vae=wrapped,
                max_chunk_frames=56,
            )

        # Raw VAE encodes each chunk; wrapper.encode() is bypassed; calibrate() runs ONCE on assembled latent.
        self.assertGreaterEqual(raw_vae.encode_calls, 2)
        self.assertEqual(wrapped.encode_calls, 0)
        self.assertEqual(len(wrapped.calibrate_calls), 1)
        self.assertEqual(wrapped.calibrate_calls[0]["tokens"], timing.tokens_for_frames(grid_frames))
        self.assertEqual(wrapped.calibrate_calls[0]["abs_offset"], 0)
        self.assertEqual(wrapped.calibrate_calls[0]["preserve_prefix_tokens"], 0)
        self.assertEqual(assembled.shape[2], timing.tokens_for_frames(grid_frames))

    def test_flatten_splices_base_prefix_and_calibrates_once_with_preserve_prefix_tokens(self):
        from h3_continuity import chunked_encode, flatten as flatten_mod, timeline as rules, timeline_node, timing

        raw_vae = _make_raw_vae()
        wrapped = _StubCalibratedVAEWrapper(raw_vae, strength=0.75, abs_offset=0)
        out_ctx = 22
        visible = 34
        grid_frames = 56  # out_ctx + visible = 56 (17*3 + 5)
        ctx_tokens = timing.tokens_for_frames(out_ctx)  # 7
        total_tokens = timing.tokens_for_frames(grid_frames)  # 17

        if _HAS_REAL_TORCH:
            import torch
            base_video = torch.full((1, 24, total_tokens, 2, 2), 3.0, dtype=torch.float32)
            encoded_video = torch.full((1, 24, total_tokens, 2, 2), 1.0, dtype=torch.float32)
            ctx_frames_t = torch.zeros((out_ctx, 32, 32, 3), dtype=torch.float32)
        else:
            base_video = _FakeTensor((1, 24, total_tokens, 2, 2), fill=3.0)
            encoded_video = _FakeTensor((1, 24, total_tokens, 2, 2), fill=1.0)
            ctx_frames_t = _FakeTensor((out_ctx, 32, 32, 3), fill=0.0)

        seen_encode_vaes = []
        captured_video_latents = []

        def fake_encode_video_file(*_args, **kwargs):
            seen_encode_vaes.append(kwargs.get("vae"))
            return encoded_video.clone(), None

        def fake_nested_tensor(pair):
            captured_video_latents.append(pair[0])
            return pair

        parsed = rules.parse(json.dumps({
            "version": 1,
            "vae_calibrator_strength": 0.75,
            "boxes": [{"id": "b1", "frames": 39, "prompt": "A", "seed": 1}],
        }))
        base_entry = {"index": 1, "frames": 56, "context_frames": 22, "video": {"file": "seg_0001.mp4"}}
        stack_entry = {"stem": "stack@b1", "video": {"file": "stack@b1.mp4"}}
        cont = types.SimpleNamespace(
            out_ctx=out_ctx,
            incoming_video_intact=True,
            incoming_audio_intact=False,
            carried_from=None,
            audio_carried_from=None,
            audio_pin=None,
            overlap_source=None,
            overlap_meta=None,
        )
        plan = {"visible_frames": visible, "needs_audio_vae": False}

        comfy_nested = types.ModuleType("comfy.nested_tensor")
        comfy_nested.NestedTensor = fake_nested_tensor
        comfy_mod = sys.modules.get("comfy")
        if comfy_mod is None:
            comfy_mod = types.ModuleType("comfy")

        from contextlib import ExitStack

        patches = [
            mock.patch.dict(sys.modules, {"comfy": comfy_mod, "comfy.nested_tensor": comfy_nested}),
            mock.patch.object(comfy_mod, "nested_tensor", comfy_nested, create=True),
            mock.patch.object(flatten_mod, "build_gpu_flatten_plan", return_value=plan),
            mock.patch.object(timeline_node.stacks, "_resolve_base_entry", return_value=("/tmp", base_entry)),
            mock.patch.object(timeline_node.stacks, "_resolve_audio_base_entry", return_value=("/tmp", base_entry)),
            mock.patch.object(timeline_node.stacks, "_box_trim", return_value=(0, 39, 39)),
            mock.patch.object(timeline_node.stacks, "_active_patches", return_value=[]),
            mock.patch.object(timeline_node.stacks, "_box_freeze", return_value=None),
            mock.patch.object(timeline_node.stacks, "_is_retimed", return_value=False),
            mock.patch.object(timeline_node.stacks, "_switch", return_value=None),
            mock.patch.object(timeline_node.stacks, "ensure_clip_stack", return_value=stack_entry),
            mock.patch.object(flatten_mod, "resolve_flatten_continuity", return_value=cont),
            mock.patch.object(timeline_node.store, "load_segment_latents", return_value=(base_video, None)),
            mock.patch.object(timeline_node.H3C_Timeline, "_load_gpu_flatten_context_frames", return_value=ctx_frames_t),
            mock.patch.object(chunked_encode, "encode_video_file", side_effect=fake_encode_video_file),
            mock.patch.object(timeline_node.store, "load_waveform", return_value=None),
            mock.patch.object(timeline_node.continuity, "SequenceRef", side_effect=lambda *a, **k: types.SimpleNamespace()),
            mock.patch.object(timeline_node.continuity, "SegmentPlan", side_effect=lambda *a, **k: types.SimpleNamespace(timeline={})),
            mock.patch.object(timeline_node, "_status", return_value={}),
            mock.patch.object(timeline_node, "ExecutionBlocker", side_effect=lambda x: x),
            mock.patch.object(timeline_node.io, "NodeOutput", side_effect=lambda *a, **k: (a, k)),
        ]
        if not _HAS_REAL_TORCH:
            torch_mod = sys.modules["torch"]
            patches.extend([
                mock.patch.object(torch_mod, "zeros", side_effect=lambda shape, **kw: _FakeTensor(shape), create=True),
                mock.patch.object(torch_mod, "float32", "float32", create=True),
            ])
        with ExitStack() as stack:
            for p in patches:
                stack.enter_context(p)
            timeline_node.H3C_Timeline.flatten(
                0, parsed, "seq1", "/tmp", {"segments": [base_entry]}, 32, 32, 22, False, "match", 0,
                clip=object(), vae=wrapped, audio_vae=None, negative=[],
            )

        # encode_video_file receives raw_vae (never CalibratedVAEWrapper)
        self.assertEqual(len(seen_encode_vaes), 1)
        self.assertIs(seen_encode_vaes[0], raw_vae)
        # CalibratedVAEWrapper.calibrate() called ONCE with preserve_prefix_tokens=ctx_tokens
        self.assertEqual(len(wrapped.calibrate_calls), 1)
        self.assertEqual(wrapped.calibrate_calls[0]["tokens"], total_tokens)
        self.assertEqual(wrapped.calibrate_calls[0]["preserve_prefix_tokens"], ctx_tokens)
        # Resulting video_latent (first NestedTensor call: samples; second is noise_mask)
        # preserves [:ctx_tokens] bit-identically to base_video and calibrates [ctx_tokens:]
        self.assertEqual(len(captured_video_latents), 2)
        out_v = captured_video_latents[0]
        if _HAS_REAL_TORCH:
            import torch
            self.assertTrue(torch.equal(out_v[:, :, :ctx_tokens], base_video[:, :, :ctx_tokens]))
            self.assertTrue(torch.allclose(out_v[:, :, ctx_tokens:], encoded_video[:, :, ctx_tokens:] + 0.1 * 0.75))
        else:
            self.assertEqual(out_v.token_values[:ctx_tokens], [3.0] * ctx_tokens)
            self.assertEqual(out_v.token_values[ctx_tokens:], [1.0 + 0.1 * 0.75] * (total_tokens - ctx_tokens))

    def test_export_continuous_latent_ignores_deprecated_calibrator_strength_and_unwraps_vae(self):
        from h3_continuity import continuous_decode, timing

        raw_vae = _make_raw_vae(device="cuda:0")
        wrapped_vae = _StubCalibratedVAEWrapper(raw_vae, strength=0.8)
        small_scene = (
            __import__("torch").randn((1, 24, timing.tokens_for_frames(22), 2, 2))
            if _HAS_REAL_TORCH
            else _FakeTensor((1, 24, timing.tokens_for_frames(22), 2, 2), device="cpu", tag="raw_scene")
        )
        seen_iter_args = []
        stub_lc = types.ModuleType("h3_continuity.learned_continuity")
        load_calls = []

        def fake_load():
            load_calls.append(True)
            raise AssertionError("export_continuous_latent must never load H3LatentRoundtripCalibrator")

        stub_lc.load_vae_roundtrip_calibrator = fake_load

        def fake_iter_chunks(vae_arg, z, check_cancel=None, **_kw):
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
                mock.patch.object(sys.modules["h3_continuity"], "learned_continuity", stub_lc, create=True),
                mock.patch.object(continuous_decode.torch, "no_grad", side_effect=nullcontext, create=True)
                if not _HAS_REAL_TORCH else nullcontext(),
                mock.patch.object(continuous_decode.store, "load_manifest", return_value={"segments": [entry]}),
                mock.patch.object(continuous_decode.store, "load_segment_latents", return_value=(small_scene, None)),
                mock.patch.object(continuous_decode, "partition_scenes", return_value=[scene]),
                mock.patch.object(continuous_decode.latents, "stitch_scene_latents",
                                  return_value=(small_scene, None, {"crossfaded_seams": 0, "exact_seams": 0})),
                mock.patch.object(continuous_decode, "iter_video_vae_chunks", side_effect=fake_iter_chunks),
                mock.patch.object(continuous_decode.delivery, "resolve_delivery_spec", return_value={
                    "extension": ".mp4", "audio_format": "aac", "crf": 16,
                    "video_codec": "libx264", "video_bitrate": None, "audio_bitrate": None,
                }),
                mock.patch.object(continuous_decode.av, "open", return_value=_FakeContainer()),
                mock.patch.object(continuous_decode.media, "_add_video_stream", return_value=_FakeVideoStream()),
                mock.patch.object(continuous_decode.media, "_is_high_bit_depth_pix_fmt", return_value=False),
                mock.patch.object(continuous_decode.media, "_replace", side_effect=lambda _src, dst: (dst, None)),
            ):
                # 1. Default strength=0.0 never loads calibrator and unwraps wrapped_vae
                continuous_decode.export_continuous_latent(tmp, "seq", wrapped_vae, vae_calibrator_strength=0.0)
                self.assertEqual(len(load_calls), 0)
                self.assertIs(seen_iter_args[-1][0], raw_vae)
                self.assertIs(seen_iter_args[-1][1], small_scene)

                # 2. Non-zero strength is a deprecated no-op: logs warning, never loads calibrator,
                #    unwraps wrapped_vae, and passes identical uncalibrated scene_video to decode
                with self.assertLogs("h3_continuity.continuous_decode", level="WARNING") as cm:
                    continuous_decode.export_continuous_latent(tmp, "seq", wrapped_vae, vae_calibrator_strength=0.45)
                self.assertTrue(any("deprecated" in msg.lower() for msg in cm.output))
                self.assertEqual(len(load_calls), 0)
                self.assertIs(seen_iter_args[-1][0], raw_vae)
                self.assertIs(seen_iter_args[-1][1], small_scene)

                # 3. Invalid strength still rejected
                for bad in (-0.1, 1.5, True, float("nan"), float("inf")):
                    with self.subTest(bad=bad):
                        with self.assertRaises(ValueError):
                            continuous_decode.export_continuous_latent(tmp, "seq", raw_vae, vae_calibrator_strength=bad)

    def test_decode_context_av_ignores_deprecated_calibrator_strength(self):
        from h3_continuity import continuous_decode, timing

        raw_vae = _make_raw_vae()
        wrapped_vae = _StubCalibratedVAEWrapper(raw_vae, strength=0.8)
        toks = timing.tokens_for_frames(22)
        video = (
            __import__("torch").randn((1, 24, toks, 2, 2))
            if _HAS_REAL_TORCH
            else _FakeTensor((1, 24, toks, 2, 2), fill=2.0)
        )
        audio = (
            __import__("torch").zeros((1, 32, 2, timing.ticks_for_frames(22)))
            if _HAS_REAL_TORCH
            else _FakeTensor((1, 32, 2, timing.ticks_for_frames(22)))
        )
        seen_iter = []

        def fake_iter(vae_arg, z_arg, check_cancel=None, **_kw):
            seen_iter.append((vae_arg, z_arg))
            out_chunk = (
                __import__("torch").zeros((22, 32, 32, 3))
                if _HAS_REAL_TORCH
                else _FakeTensor((22, 32, 32, 3))
            )
            return "mock", (c for c in (out_chunk,))

        stub_lc = types.ModuleType("h3_continuity.learned_continuity")

        def fail_load():
            raise AssertionError("decode_context_av must never load H3LatentRoundtripCalibrator")

        stub_lc.load_vae_roundtrip_calibrator = fail_load

        with (
            mock.patch.dict(sys.modules, {"h3_continuity.learned_continuity": stub_lc}),
            mock.patch.object(sys.modules["h3_continuity"], "learned_continuity", stub_lc, create=True),
            mock.patch.object(continuous_decode.latents, "split_h3_latent", return_value=(video, audio)),
            mock.patch.object(continuous_decode, "iter_video_vae_chunks", side_effect=fake_iter),
            mock.patch.object(continuous_decode.torch, "cat", side_effect=_fake_cat, create=True)
            if not _HAS_REAL_TORCH else nullcontext(),
        ):
            continuous_decode.decode_context_av({}, wrapped_vae, vae_calibrator_strength=0.0)
            with self.assertLogs("h3_continuity.continuous_decode", level="WARNING") as cm:
                continuous_decode.decode_context_av({}, wrapped_vae, vae_calibrator_strength=1.0)
            self.assertTrue(any("deprecated" in msg.lower() for msg in cm.output))

        self.assertEqual(len(seen_iter), 2)
        self.assertIs(seen_iter[0][0], raw_vae)
        self.assertIs(seen_iter[1][0], raw_vae)
        if _HAS_REAL_TORCH:
            import torch
            self.assertTrue(torch.equal(seen_iter[0][1], seen_iter[1][1]))
        else:
            self.assertEqual(seen_iter[0][1].token_values, seen_iter[1][1].token_values)


@unittest.skipUnless(_HAS_REAL_TORCH, "Requires real PyTorch")
class RealTorchCalibratorBehaviorTests(unittest.TestCase):
    """Real-PyTorch behavioral tests exercising learned_continuity, latents, and windowed export calibration."""

    def test_wrap_vae_with_calibrator_unwraps_and_respects_changed_settings(self):
        from h3_continuity import learned_continuity

        raw_vae = _make_raw_vae()
        cal1 = learned_continuity.H3LatentRoundtripCalibrator(hidden_channels=16)
        cal2 = learned_continuity.H3LatentRoundtripCalibrator(hidden_channels=16)
        load_paths = []

        def fake_load(path=None, **kw):
            load_paths.append(path)
            return None, (cal2 if path is not None else cal1)

        with mock.patch.object(learned_continuity, "load_vae_roundtrip_calibrator", side_effect=fake_load):
            w1 = learned_continuity.wrap_vae_with_calibrator(raw_vae, strength=0.5, abs_offset=0)
            self.assertIsInstance(w1, learned_continuity.CalibratedVAEWrapper)
            self.assertIs(w1._vae, raw_vae)
            self.assertEqual(w1.strength, 0.5)
            self.assertIsNotNone(w1.weight_path)
            self.assertEqual(w1.weight_name, w1.weight_path.name)

            # Identical settings + path=None returns existing wrapper without reloading
            w_same = learned_continuity.wrap_vae_with_calibrator(w1, strength=0.5, abs_offset=0)
            self.assertIs(w_same, w1)
            self.assertEqual(len(load_paths), 1)

            # Changed strength unwraps base_vae (never double-wraps!) and re-wraps at new strength
            w_new_s = learned_continuity.wrap_vae_with_calibrator(w1, strength=0.8, abs_offset=0)
            self.assertIsNot(w_new_s, w1)
            self.assertIs(w_new_s._vae, raw_vae)
            self.assertEqual(w_new_s.strength, 0.8)

            # Changed abs_offset re-wraps base_vae
            w_new_off = learned_continuity.wrap_vae_with_calibrator(w_new_s, strength=0.8, abs_offset=5)
            self.assertIs(w_new_off._vae, raw_vae)
            self.assertEqual(w_new_off.abs_offset, 5)

            # Explicit path reloads weights even when strength/abs_offset match
            w_new_path = learned_continuity.wrap_vae_with_calibrator(
                w_new_off, strength=0.8, abs_offset=5, path="/tmp/custom_cal.safetensors"
            )
            self.assertIs(w_new_path._vae, raw_vae)
            self.assertIs(w_new_path._calibrator, cal2)
            self.assertEqual(w_new_path.weight_path, Path("/tmp/custom_cal.safetensors"))
            self.assertEqual(w_new_path.weight_name, "custom_cal.safetensors")

    def test_real_calibrated_wrapper_window_and_raw_context_noise_delta(self):
        import torch
        from h3_continuity import latents, learned_continuity, timing

        raw_vae = _make_raw_vae()
        cal = learned_continuity.H3LatentRoundtripCalibrator(hidden_channels=16)
        with torch.no_grad():
            cal.phase_bias.fill_(0.05)
        wrapped = learned_continuity.CalibratedVAEWrapper(raw_vae, cal, strength=1.0)

        toks56 = timing.tokens_for_frames(56)
        video56 = torch.zeros((1, 24, toks56, 2, 2), dtype=torch.float32)
        audio56 = torch.zeros((1, 32, 2, timing.ticks_for_frames(56)), dtype=torch.float32)

        # Off-grid latents.window applies real CalibratedVAEWrapper.encode -> shifts latent by phase_bias
        win_raw, _ = latents.window(video56, audio56, start=3, frames=22, vae=raw_vae)
        win_cal, _ = latents.window(video56, audio56, start=3, frames=22, vae=wrapped)
        self.assertGreater(float((win_cal - win_raw).abs().max()), 1e-3)

        # context_noise_delta unwraps CalibratedVAEWrapper and uses raw_vae directly
        d_raw = latents.context_noise_delta(raw_vae, video56, context_frames=22, seed=7)
        d_wrapped = latents.context_noise_delta(wrapped, video56, context_frames=22, seed=7)
        self.assertTrue(torch.allclose(d_raw, d_wrapped))

    def test_real_calibrator_wrapper_calibrate_prefix_preservation_and_missing_weights(self):
        import torch
        from h3_continuity import learned_continuity

        raw_vae = _make_raw_vae()
        cal = learned_continuity.H3LatentRoundtripCalibrator(hidden_channels=16)
        with torch.no_grad():
            cal.phase_bias.fill_(0.04)
        wrapped = learned_continuity.CalibratedVAEWrapper(raw_vae, cal, strength=0.75)

        z = torch.randn((1, 24, 17, 2, 2), dtype=torch.float32)
        out = wrapped.calibrate(z, preserve_prefix_tokens=7)
        self.assertEqual(tuple(out.shape), tuple(z.shape))
        self.assertTrue(torch.equal(out[:, :, :7], z[:, :, :7]))
        self.assertGreater(float((out[:, :, 7:] - z[:, :, 7:]).abs().max()), 1e-3)

        # strength=0.0 is a strict no-op
        wrapped_zero = learned_continuity.CalibratedVAEWrapper(raw_vae, cal, strength=0.0)
        self.assertIs(wrapped_zero.calibrate(z), z)

        # Missing weights: FileNotFoundError at strength > 0.0
        with tempfile.TemporaryDirectory() as tmp:
            missing_path = Path(tmp) / "does_not_exist.safetensors"
            with self.assertRaises(FileNotFoundError):
                learned_continuity.wrap_vae_with_calibrator(raw_vae, strength=0.5, path=missing_path)


if __name__ == "__main__":
    unittest.main()
