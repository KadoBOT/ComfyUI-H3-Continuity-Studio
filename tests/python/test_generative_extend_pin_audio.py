"""Regression tests for Generative Extend with pin_target_audio=True and Continuity Protection.

Runs with real ComfyUI/torch when COMFY_ROOT is set, and with minimal pure-Python tensor stubs
in offline environments without torch/ComfyUI installed.
"""

from __future__ import annotations

import contextlib
import copy
import json
import os
import sys
import tempfile
import types
import unittest
from unittest import mock

import h3_continuity


class _FakeTensor:
    """Minimal multi-dimensional numeric tensor supporting slicing, zeros/ones, clone, and equality."""

    def __init__(self, shape: tuple[int, ...], data: list[float] | None = None, *, fill: float = 0.0):
        self.shape = tuple(int(d) for d in shape)
        self.ndim = len(self.shape)
        self.device = "cpu"
        self.dtype = "float32"
        total = 1
        for d in self.shape:
            total *= d
        if data is None:
            self._data = [float(fill)] * total
        else:
            if len(data) != total:
                raise ValueError(f"data len {len(data)} != shape {self.shape} ({total})")
            self._data = [float(x) for x in data]

    def _strides(self) -> tuple[int, ...]:
        strides = [1] * self.ndim
        for i in range(self.ndim - 2, -1, -1):
            strides[i] = strides[i + 1] * self.shape[i + 1]
        return tuple(strides)

    def _normalize_key(self, key):
        if not isinstance(key, tuple):
            key = (key,)
        if Ellipsis in key:
            idx = key.index(Ellipsis)
            non_ell = len(key) - 1
            pad = self.ndim - non_ell
            key = key[:idx] + (slice(None),) * pad + key[idx + 1 :]
        if len(key) < self.ndim:
            key = key + (slice(None),) * (self.ndim - len(key))
        return key

    def _index_ranges(self, key):
        key = self._normalize_key(key)
        ranges = []
        out_shape = []
        for dim, k in enumerate(key):
            n = self.shape[dim]
            if isinstance(k, int):
                i = k + n if k < 0 else k
                ranges.append([i])
            elif isinstance(k, slice):
                rng = list(range(*k.indices(n)))
                ranges.append(rng)
                out_shape.append(len(rng))
            else:
                raise TypeError(f"Unsupported index type: {type(k)}")
        return ranges, tuple(out_shape)

    def _flat_indices(self, ranges):
        strides = self._strides()
        indices = [0]
        for rng, st in zip(ranges, strides):
            indices = [base + i * st for base in indices for i in rng]
        return indices

    def __getitem__(self, key):
        ranges, out_shape = self._index_ranges(key)
        idxs = self._flat_indices(ranges)
        vals = [self._data[i] for i in idxs]
        if not out_shape:
            return vals[0]
        return _FakeTensor(out_shape, vals)

    def __setitem__(self, key, value):
        ranges, out_shape = self._index_ranges(key)
        idxs = self._flat_indices(ranges)
        if isinstance(value, _FakeTensor):
            if len(value._data) == len(idxs):
                for dst, val in zip(idxs, value._data):
                    self._data[dst] = val
            elif len(value._data) == 1:
                v = value._data[0]
                for dst in idxs:
                    self._data[dst] = v
            else:
                raise ValueError(f"Cannot assign {value.shape} to {out_shape}")
        else:
            v = float(value)
            for dst in idxs:
                self._data[dst] = v

    def new_zeros(self, shape):
        return _FakeTensor(tuple(shape), fill=0.0)

    def clone(self):
        return _FakeTensor(self.shape, list(self._data))

    def detach(self):
        return self

    def float(self):
        return self

    def cpu(self):
        return self

    def to(self, *_args, **_kwargs):
        return self

    def expand_as(self, other):
        if self.shape == other.shape:
            return self
        raise RuntimeError(f"Cannot expand {self.shape} to {other.shape}")

    def expand(self, *sizes):
        target = tuple(self.shape[i] if s == -1 else int(s) for i, s in enumerate(sizes))
        out = _FakeTensor(target, fill=0.0)
        if target == self.shape:
            return self.clone()
        # Support repeating a size-1 dimension (used for pad_ticks / pad_chunk).
        for idx in range(len(out._data)):
            rem = idx
            coords = []
            for d in reversed(target):
                coords.append(rem % d)
                rem //= d
            coords.reverse()
            src_coords = tuple(0 if self.shape[i] == 1 else coords[i] for i in range(self.ndim))
            src_idx = 0
            for c, st in zip(src_coords, self._strides()):
                src_idx += c * st
            out._data[idx] = self._data[src_idx]
        return out

    def unsqueeze(self, dim):
        d = dim if dim >= 0 else self.ndim + 1 + dim
        new_shape = self.shape[:d] + (1,) + self.shape[d:]
        return _FakeTensor(new_shape, list(self._data))

    def flip(self, dim):
        d = dim if dim >= 0 else self.ndim + dim
        if d != self.ndim - 1:
            raise NotImplementedError("Only last-dim flip supported in stub")
        n = self.shape[-1]
        out = []
        for i in range(0, len(self._data), n):
            out.extend(reversed(self._data[i : i + n]))
        return _FakeTensor(self.shape, out)

    def __eq__(self, other):
        val = float(other)
        return _FakeTensor(self.shape, [1.0 if x == val else 0.0 for x in self._data])

    def all(self):
        return all(x != 0.0 for x in self._data)

    @property
    def T(self):
        return self

    def __matmul__(self, _other):
        return self

    def __add__(self, _other):
        return self

    def __mul__(self, _other):
        return self

    def __rmul__(self, _other):
        return self

    def tolist(self):
        if self.ndim == 1:
            return list(self._data)
        stride = 1
        for d in self.shape[1:]:
            stride *= d
        return [
            _FakeTensor(self.shape[1:], self._data[i * stride : (i + 1) * stride]).tolist()
            for i in range(self.shape[0])
        ]


class _FakeNestedTensor:
    is_nested = True

    def __init__(self, tensors):
        self.tensors = tuple(tensors)

    def unbind(self):
        return list(self.tensors)


@contextlib.contextmanager
def _runtime_env():
    """Use real ComfyUI CPU when COMFY_ROOT is set; otherwise install minimal pure-Python stubs."""
    if os.environ.get("COMFY_ROOT"):
        from tests.continuity_support import enable_comfy_cpu

        enable_comfy_cpu()
        import torch
        import comfy.nested_tensor

        yield torch, comfy.nested_tensor.NestedTensor, False
        return

    needed = (
        "numpy",
        "torch",
        "torch.nn",
        "torch.nn.functional",
        "PIL",
        "PIL.Image",
        "safetensors",
        "safetensors.torch",
        "jsonschema",
        "av",
        "folder_paths",
        "comfy_api",
        "comfy_api.latest",
        "comfy_api.latest._input_impl",
        "comfy_api.latest._input_impl.video_types",
        "comfy",
        "comfy.model_management",
        "comfy.nested_tensor",
        "comfy.utils",
        "comfy_extras",
        "comfy_extras.nodes_audio",
        "comfy_extras.nodes_video",
        "comfy_execution",
        "comfy_execution.graph_utils",
        "nodes",
        "server",
        "aiohttp",
        "yaml",
    )
    before_modules = set(sys.modules)
    before_h3_attrs = set(vars(h3_continuity))
    installed_stubs = []
    try:
        for name in needed:
            if name in sys.modules:
                continue
            try:
                __import__(name)
                continue
            except ImportError:
                pass
            mod = types.ModuleType(name)
            mod.__path__ = []  # type: ignore[attr-defined]
            if name == "numpy":
                mod.array = lambda *_a, **_kw: None  # type: ignore[attr-defined]
                mod.ndarray = object  # type: ignore[attr-defined]
                mod.float32 = float  # type: ignore[attr-defined]
                mod.float64 = float  # type: ignore[attr-defined]
                mod.linalg = types.SimpleNamespace(inv=lambda *_a, **_kw: None)  # type: ignore[attr-defined]
            elif name == "torch":
                mod.Tensor = _FakeTensor  # type: ignore[attr-defined]
                mod.float32 = "float32"  # type: ignore[attr-defined]
                mod.tensor = lambda *_a, **_kw: _FakeTensor((1,))  # type: ignore[attr-defined]
                mod.eye = lambda n, **_kw: _FakeTensor((int(n), int(n)))  # type: ignore[attr-defined]
                mod.linalg = types.SimpleNamespace(solve=lambda *_a, **_kw: _FakeTensor((1,)))  # type: ignore[attr-defined]
                mod.zeros = lambda shape, **_kw: _FakeTensor(shape, fill=0.0)  # type: ignore[attr-defined]
                mod.ones = lambda shape, **_kw: _FakeTensor(shape, fill=1.0)  # type: ignore[attr-defined]
                def _cat(tensors, dim=0):
                    d = dim if dim >= 0 else tensors[0].ndim + dim
                    total = sum(t.shape[d] for t in tensors)
                    out_shape = list(tensors[0].shape)
                    out_shape[d] = total
                    out = _FakeTensor(tuple(out_shape), fill=0.0)
                    offset = 0
                    for t in tensors:
                        sl = [slice(None)] * t.ndim
                        sl[d] = slice(offset, offset + t.shape[d])
                        out[tuple(sl)] = t
                        offset += t.shape[d]
                    return out
                mod.cat = _cat  # type: ignore[attr-defined]
                mod.zeros_like = lambda t: _FakeTensor(t.shape, fill=0.0)  # type: ignore[attr-defined]
                mod.arange = lambda n, **_kw: _FakeTensor((int(n),), [float(i) for i in range(int(n))])  # type: ignore[attr-defined]
                mod.equal = lambda a, b: (  # type: ignore[attr-defined]
                    isinstance(a, _FakeTensor)
                    and isinstance(b, _FakeTensor)
                    and a.shape == b.shape
                    and a._data == b._data
                )
                mod.no_grad = lambda: (lambda fn: fn)  # type: ignore[attr-defined]
                mod.nn = types.ModuleType("torch.nn")  # type: ignore[attr-defined]
            elif name == "torch.nn.functional":
                def _pad(tensor, pad):
                    left, right = pad
                    out = tensor.new_zeros((*tensor.shape[:-1], tensor.shape[-1] + left + right))
                    out[..., left : left + tensor.shape[-1]] = tensor
                    return out
                mod.pad = _pad  # type: ignore[attr-defined]
            elif name == "comfy.nested_tensor":
                mod.NestedTensor = _FakeNestedTensor  # type: ignore[attr-defined]
            elif name == "comfy_extras.nodes_audio":
                mod.load = None  # type: ignore[attr-defined]
            elif name == "comfy_extras.nodes_video":
                mod.LoadVideo = object  # type: ignore[attr-defined]
                mod.GetVideoComponents = object  # type: ignore[attr-defined]
            elif name == "comfy_execution.graph_utils":
                mod.ExecutionBlocker = object  # type: ignore[attr-defined]
                mod.is_link = lambda *_a, **_kw: False  # type: ignore[attr-defined]
            elif name == "jsonschema":
                mod.Draft202012Validator = lambda *_a, **_kw: None  # type: ignore[attr-defined]
            elif name == "PIL":
                mod.Image = types.ModuleType("PIL.Image")  # type: ignore[attr-defined]
            elif name == "safetensors":
                mod.torch = types.ModuleType("safetensors.torch")  # type: ignore[attr-defined]
                mod.SafetensorError = type("SafetensorError", (Exception,), {})  # type: ignore[attr-defined]
                mod.safe_open = None  # type: ignore[attr-defined]
            elif name == "safetensors.torch":
                mod.load_file = None  # type: ignore[attr-defined]
                mod.save_file = None  # type: ignore[attr-defined]
            elif name == "comfy_api.latest._input_impl.video_types":
                mod.set_video_color_properties = lambda *_a, **_kw: None  # type: ignore[attr-defined]
                mod.video_stream_color_space = lambda *_a, **_kw: None  # type: ignore[attr-defined]
            elif name == "comfy_api.latest":
                class _NodeOutput(tuple):
                    def __new__(cls, *args, ui=None):
                        obj = super().__new__(cls, args)
                        obj.ui = ui
                        return obj
                mod.io = types.SimpleNamespace(
                    ComfyNode=object,
                    NodeOutput=_NodeOutput,
                    Custom=lambda *_a, **_kw: object,
                    FolderType=types.SimpleNamespace(output="output", input="input"),
                )  # type: ignore[attr-defined]
                mod.ui = types.SimpleNamespace()  # type: ignore[attr-defined]
                mod.ComfyExtension = object  # type: ignore[attr-defined]
            elif name == "aiohttp":
                mod.web = types.SimpleNamespace(RouteTableDef=object)  # type: ignore[attr-defined]
                mod.ClientError = Exception  # type: ignore[attr-defined]
            sys.modules[name] = mod
            installed_stubs.append(name)
        if "torch" in installed_stubs and "torch.nn" in sys.modules:
            sys.modules["torch"].nn = sys.modules["torch.nn"]
        if "torch.nn" in installed_stubs and "torch.nn.functional" in sys.modules:
            sys.modules["torch.nn"].functional = sys.modules["torch.nn.functional"]
        if "comfy" in installed_stubs and "comfy.nested_tensor" in sys.modules:
            sys.modules["comfy"].nested_tensor = sys.modules["comfy.nested_tensor"]
        if "h3_continuity.sequence_mastering" not in sys.modules and getattr(sys.modules.get("numpy"), "arange", None) is None:
            sm = types.ModuleType("h3_continuity.sequence_mastering")
            sm.DEFAULTS = {}  # type: ignore[attr-defined]
            sys.modules["h3_continuity.sequence_mastering"] = sm
            installed_stubs.append("h3_continuity.sequence_mastering")
        is_stub = sys.modules["torch"].Tensor is _FakeTensor
        yield sys.modules["torch"], sys.modules["comfy.nested_tensor"].NestedTensor, is_stub
    finally:
        for name in list(sys.modules):
            if name not in before_modules and (name in installed_stubs or name.startswith("h3_continuity.")):
                sys.modules.pop(name, None)
        for attr in list(vars(h3_continuity)):
            if attr not in before_h3_attrs:
                delattr(h3_continuity, attr)


def _make_ramp_wave(torch_mod, total_samples: int, channels: int = 2, is_stub: bool = False):
    """Create a deterministic [1, C, S] ramp waveform where sample index s has value s (ch0) and -s (ch1)."""
    if is_stub:
        ch0 = [float(i) for i in range(total_samples)]
        ch1 = [float(-i) for i in range(total_samples)]
        data = ch0 if channels == 1 else (ch0 + ch1)
        return _FakeTensor((1, channels, total_samples), data)
    ramp = torch_mod.arange(total_samples, dtype=torch_mod.float32)
    if channels == 1:
        return ramp.reshape(1, 1, total_samples)
    return torch_mod.stack([ramp, -ramp], dim=0).unsqueeze(0)


def _flat_ch0(wave) -> list[float]:
    if hasattr(wave, "tolist"):
        return [float(x) for x in wave[0, 0].tolist()]
    raise TypeError(type(wave))


def _make_latent_tensors(torch_mod, frames: int, *, fill_v: float = 1.0, fill_a: float = 2.0, is_stub: bool = False):
    from h3_continuity import timing

    tokens = timing.tokens_for_frames(frames)
    ticks = timing.ticks_for_frames(frames)
    if is_stub:
        v = _FakeTensor((1, 24, tokens, 2, 2), fill=fill_v)
        a = _FakeTensor((1, 32, 2, ticks), fill=fill_a)
        return v, a
    v = torch_mod.full((1, 24, tokens, 2, 2), float(fill_v), dtype=torch_mod.float32)
    a = torch_mod.full((1, 32, 2, ticks), float(fill_a), dtype=torch_mod.float32)
    return v, a


class GenerativeExtendPinAudioTest(unittest.TestCase):
    def test_slice_window_timed_clips_and_wired_inputs(self):
        with _runtime_env() as (torch_mod, _nested, is_stub):
            from h3_continuity import audio_tracks, audio_windows, timeline as rules, timing

            rate = 11025  # Non-24-divisible sample rate to verify absolute clock parity with for_box.
            wave = _make_ramp_wave(torch_mod, 12 * rate, channels=2, is_stub=is_stub)
            sources = {"audio1": {"waveform": wave, "sample_rate": rate}}

            # 1) Timed audio_clip (plain placement with non-zero start and source_start)
            doc = {
                "boxes": [
                    {"id": "b1", "frames": 73, "prompt": "clip 1", "cut": True},
                    {"id": "b2", "frames": 68, "prompt": "clip 2", "cut": False},
                ],
                "audio_clips": [
                    {
                        "slot": "audio1",
                        "start": 0.5,
                        "source_start": 1.25,
                        "duration": 8.0,
                        "file": {"filename": "song.wav", "subfolder": "", "type": "input"},
                    }
                ],
            }
            parsed = rules.parse(json.dumps(doc))
            # Verify slice_window over full box 0 matches for_box bit-for-bit.
            fb = audio_tracks.for_box(parsed, 0, 22, sources)["audio1"]["waveform"]
            sw = audio_tracks.slice_window(parsed, "audio1", 0.0, 73 / timing.FPS, sources)["waveform"]
            self.assertTrue(torch_mod.equal(fb, sw))

            # Verify tail window [base_start + (73 - 39)/24, base_start + (73 + 17)/24)
            tail_start = (73 - 39) / timing.FPS
            tail_end = (73 + 17) / timing.FPS
            tail_sliced = audio_tracks.slice_window(parsed, "audio1", tail_start, tail_end, sources)
            self.assertEqual(tail_sliced["sample_rate"], rate)
            expected_len = round(tail_end * rate) - round(tail_start * rate)
            self.assertEqual(tail_sliced["waveform"].shape[-1], expected_len)
            # First sample at tail_start maps to source_start + (tail_start - clip.start)
            expected_first_src = round(tail_start * rate) + round(1.25 * rate) - round(0.5 * rate)
            self.assertEqual(_flat_ch0(tail_sliced["waveform"])[0], float(expected_first_src))

            # 2) Timed audio_clip with box_windows enabled
            doc_bw = copy.deepcopy(doc)
            doc_bw["requires"] = [audio_windows.FEATURE]
            doc_bw["audio_clips"][0]["box_windows"] = audio_windows.capture(
                doc_bw["audio_clips"][0],
                rules.base_audio_box_spans(parsed),
                {"file": doc_bw["audio_clips"][0]["file"]},
            )
            parsed_bw = rules.parse(json.dumps(doc_bw))
            fb_bw = audio_tracks.for_box(parsed_bw, 1, 22, sources)["audio1"]["waveform"]
            b1_start = rules.base_start(parsed_bw, 1) - 22 / timing.FPS
            b1_end = b1_start + (68 + 22) / timing.FPS
            sw_bw = audio_tracks.slice_window(parsed_bw, "audio1", b1_start, b1_end, sources)["waveform"]
            self.assertTrue(torch_mod.equal(fb_bw, sw_bw))

            # 3) Raw wired audio2 input (no entry in timeline.audio_clips), including out-of-range zero-padding
            short_wave = _make_ramp_wave(torch_mod, 3 * rate, channels=2, is_stub=is_stub)
            wired_sources = {"audio2": {"waveform": short_wave, "sample_rate": rate}}
            # Window extends past end of short_wave (2.0s..4.0s on 3.0s waveform)
            wired_tail = audio_tracks.slice_window(parsed, "audio2", 2.0, 4.0, wired_sources)
            self.assertEqual(wired_tail["sample_rate"], rate)
            self.assertEqual(wired_tail["waveform"].shape, (1, 2, 2 * rate))
            ch0 = _flat_ch0(wired_tail["waveform"])
            self.assertEqual(ch0[0], float(2 * rate))
            self.assertEqual(ch0[rate - 1], float(3 * rate - 1))
            self.assertEqual(ch0[rate], 0.0)
            self.assertEqual(ch0[-1], 0.0)

            # Negative start_sec zero-pads the leading region cleanly
            wired_neg = audio_tracks.slice_window(parsed, "audio2", -0.5, 0.5, wired_sources)
            expected_neg_len = round(0.5 * rate) - round(-0.5 * rate)
            self.assertEqual(wired_neg["waveform"].shape, (1, 2, expected_neg_len))
            neg_ch0 = _flat_ch0(wired_neg["waveform"])
            lead_zeros = round(0.0 * rate) - round(-0.5 * rate)
            self.assertEqual(neg_ch0[0], 0.0)
            self.assertEqual(neg_ch0[lead_zeros - 1], 0.0)
            self.assertEqual(neg_ch0[lead_zeros], 0.0)
            self.assertEqual(neg_ch0[lead_zeros + 1], 1.0)

    def _run_timeline_execute_ge(
        self,
        *,
        direction: str,
        use_timed_clip: bool,
        box_carried: int = 0,
        ge_active: bool = True,
        pin_target_audio: bool = True,
        audio_continuation: str = "freeze",
        tracks_trim_in: int = 0,
    ):
        with _runtime_env() as (torch_mod, nested_cls, is_stub):
            from h3_continuity import (
                audio_tracks,
                conditioning,
                generative_extend,
                latents,
                nodes as continuity,
                protection,
                store,
                timeline as rules,
                timeline_node,
                timing,
            )

            rate = 2400  # 100 samples/frame at 24 fps -> exact integer sample offsets for crisp assertions
            total_samples = 20 * rate
            source_wave = _make_ramp_wave(torch_mod, total_samples, channels=2, is_stub=is_stub)
            raw_source = {"waveform": source_wave, "sample_rate": rate}

            # Build a 2-box timeline so we can test non-zero base_start and box.carried > 0 on box 1.
            box0_frames = 73
            prior_played = 68 if box_carried > 0 else 73
            anchor_ctx = 39
            new_frames = 17
            extended_frames = prior_played + new_frames

            if not ge_active:
                box1_frames = prior_played
                ge_spec = None
            else:
                box1_frames = extended_frames
                ge_spec = {
                    "direction": direction,
                    "mode": "head_precursor" if direction == "head" else "tail_continuation",
                    "generated_new_frames": new_frames,
                    "anchor_context_frames": anchor_ctx,
                    "previous_rendered_frames": prior_played,
                    "head_frame_shift": new_frames if direction == "head" else 0,
                    "carry_audio": True,
                    "audio_continuation": audio_continuation,
                    "audio_feather": 0,
                }
                if direction == "head" and box_carried > 0:
                    # Head extend on a continuing clip snaps base to 17k+5 (68 -> 73), so box.frames = 73 + 17 = 90.
                    box1_frames = generative_extend.ceiling_grid_frames(prior_played, True) + new_frames

            box0_doc: dict = {"id": "b0", "frames": box0_frames, "prompt": "opening scene", "cut": True}
            box1_doc: dict = {
                "id": "b1",
                "frames": box1_frames,
                "prompt": "extended scene",
                "cut": box_carried == 0,
            }
            if direction == "head" and box_carried > 0 and ge_active:
                box1_doc["exact"] = True
                box1_doc["trim_out"] = prior_played + new_frames
            if tracks_trim_in > 0:
                box0_doc["track"] = "v1"
                box0_doc["start"] = 0
                box1_doc["track"] = "v1"
                box1_doc["start"] = box0_frames + tracks_trim_in
                box1_doc["exact"] = True
                box1_doc["trim_in"] = tracks_trim_in
                box1_doc["trim_out"] = prior_played + new_frames if ge_active else prior_played
            if ge_spec is not None:
                box1_doc["generative_extend"] = ge_spec

            doc: dict = {
                "boxes": [box0_doc, box1_doc],
                "render_box": 2,
                "audio_continuation": audio_continuation,
            }
            if tracks_trim_in > 0:
                doc["requires"] = ["timeline-tracks-1", "clip-edits-1"]
                doc["tracks"] = [
                    {"id": "v1", "type": "video", "name": "Video 1"},
                    {"id": "a1", "type": "audio", "name": "Audio 1"},
                ]
            if use_timed_clip:
                clip_doc: dict = {
                    "slot": "audio1",
                    "start": 0.0,
                    "source_start": 0.0,
                    "duration": 15.0,
                    "file": {"filename": "track.wav", "subfolder": "", "type": "input"},
                }
                if tracks_trim_in > 0:
                    clip_doc["track"] = "a1"
                doc["audio_clips"] = [clip_doc]

            parsed_check = rules.parse(json.dumps(doc))
            base_start = rules.base_start(parsed_check, 1)
            box_start = rules.box_start(parsed_check, 1)

            # Prior saved latent for box 1 (index=2 in 1-based manifest):
            prior_total_frames = prior_played + box_carried
            prior_v, prior_a = _make_latent_tensors(torch_mod, prior_total_frames, fill_v=3.0, fill_a=7.0, is_stub=is_stub)
            box0_v, box0_a = _make_latent_tensors(torch_mod, box0_frames, fill_v=1.5, fill_a=4.0, is_stub=is_stub)

            manifest = {
                "version": 1,
                "segments": [
                    {
                        "index": 1,
                        "stem": "seg_001",
                        "frames": box0_frames,
                        "context_frames": 0,
                        "latent_width": 32,
                        "latent_height": 32,
                        "timeline": {"box": "b0", "references": {}},
                    },
                    {
                        "index": 2,
                        "stem": "seg_002",
                        "frames": prior_total_frames,
                        "context_frames": box_carried,
                        "latent_width": 32,
                        "latent_height": 32,
                        "carried_audio": True,
                        "timeline": {"box": "b1"},
                    },
                ],
            }

            captured_pins: list[dict] = []

            def _fake_encode(box_plan, _clip, _vae, _audio_vae, _w, _h, _ref_sz, _refs, _box_audios, **_kw):
                v, a = _make_latent_tensors(torch_mod, int(box_plan.generated), fill_v=0.0, fill_a=0.0, is_stub=is_stub)
                return [[None, {}]], {"samples": nested_cls((v, a))}

            def _fake_pin_target_audio(latent_in, audio_in, _audio_vae, node="H3 Timeline"):
                captured_pins.append(copy.deepcopy(audio_in))
                v, a = latents.split_h3_latent(latent_in, node)
                # Overwrite audio latent with distinct pinned values (9.0) + audio_mask=0.0,
                # matching real latents.pin_target_audio semantics that previously crashed protection.
                pinned_a = _FakeTensor(a.shape, fill=9.0) if is_stub else torch_mod.full_like(a, 9.0)
                masks = latent_in.get("noise_mask")
                vm = masks.tensors[0].clone() if masks is not None else (
                    _FakeTensor((1, 1) + tuple(v.shape[2:]), fill=1.0)
                    if is_stub
                    else torch_mod.ones((1, 1) + tuple(v.shape[2:]), dtype=torch_mod.float32)
                )
                am = (
                    _FakeTensor((1, 1) + tuple(pinned_a.shape[2:]), fill=0.0)
                    if is_stub
                    else torch_mod.zeros((1, 1) + tuple(pinned_a.shape[2:]), dtype=torch_mod.float32)
                )
                out = dict(latent_in)
                out["samples"] = nested_cls((v.clone(), pinned_a))
                out["noise_mask"] = nested_cls((vm, am))
                return out

            def _fake_load_segment_latents(_folder, entry):
                if entry["stem"] == "seg_001":
                    return box0_v, box0_a
                return prior_v, prior_a

            def _fake_offgrid_window_video(_src_v, _offset_f, target_frames, _vae, **_kw):
                v, _ = _make_latent_tensors(torch_mod, target_frames, fill_v=5.0, fill_a=0.0, is_stub=is_stub)
                return v

            fake_vae = types.SimpleNamespace(decode=lambda x: x, encode=lambda x: x)
            fake_audio_vae = types.SimpleNamespace()
            fake_clip = types.SimpleNamespace()

            base_protection_info = (
                {"status": "skip", "reason": "test"}
                if ge_active
                else {
                    "status": "ready",
                    "mode": "continuation",
                    "same_shot": True,
                    "source": manifest["segments"][0],
                    "context_noise": False,
                    "capstone_suppressed": "",
                }
            )

            with tempfile.TemporaryDirectory() as tmpdir, contextlib.ExitStack() as stack:
                seq_dir = os.path.join(tmpdir, "seq")
                os.makedirs(seq_dir, exist_ok=True)
                patches = [
                    mock.patch.object(continuity, "sequences_root", return_value=tmpdir),
                    mock.patch.object(store, "sequence_dir", return_value=seq_dir),
                    mock.patch.object(timeline_node, "saved_manifest", return_value=manifest),
                    mock.patch.object(store, "has_segment_latents", return_value=True),
                    mock.patch.object(store, "load_segment_latents", side_effect=_fake_load_segment_latents),
                    mock.patch.object(timeline_node, "_resolve_tail_carry", return_value=(box0_v, box0_a, None)),
                    mock.patch.object(timeline_node, "resolve_continuation_guide", return_value=(None, None)),
                    mock.patch.object(audio_tracks, "read", return_value=raw_source),
                    mock.patch.object(audio_tracks, "snapshot_replacements", return_value=False),
                    mock.patch.object(timeline_node, "MediaHashes", side_effect=lambda *_a, **_kw: types.SimpleNamespace(of=lambda *_x, **_y: {})),
                    mock.patch.object(conditioning, "encode", side_effect=_fake_encode),
                    mock.patch.object(latents, "pin_target_audio", side_effect=_fake_pin_target_audio),
                    mock.patch("h3_continuity.shot_preview.add_guides", side_effect=lambda pos, *_a, **_kw: pos),
                    mock.patch.object(timeline_node, "_status", return_value={}),
                    mock.patch.object(timeline_node, "attach_soundtrack"),
                    # Use real protection.generative_extend_source_info so head extend enters
                    # mode='generative_extend_head' / has_prefix_pin=False and exercises ending_audio checks.
                    mock.patch.object(protection, "source_info", return_value=base_protection_info),
                    mock.patch("h3_continuity.scene_lora.source_info", return_value=None),
                    mock.patch("h3_continuity.regeneration.inspect", return_value={"needs_rebuild": False}),
                    mock.patch("h3_continuity.latent_handover.offgrid_window_video", side_effect=_fake_offgrid_window_video),
                    mock.patch.object(continuity, "sequence_lock", return_value=contextlib.nullcontext()),
                    mock.patch.object(continuity, "sequence_read_lock", return_value=contextlib.nullcontext()),
                ]
                for p in patches:
                    stack.enter_context(p)
                result = timeline_node.H3C_Timeline.execute(
                    name="seq",
                    timeline=json.dumps(doc),
                    width=32,
                    height=32,
                    context_frames=box_carried or 22,
                    carry_audio=True,
                    ref_image_size="match",
                    clip=fake_clip,
                    vae=fake_vae,
                    audio_vae=fake_audio_vae,
                    audios=None if use_timed_clip else {"audio1": raw_source},
                    pin_target_audio=pin_target_audio,
                )

                positive_out = result[0]
                latent_out = result[2]
                segment_out = result[3]

                if ge_active:
                    self.assertIsNotNone(segment_out.timeline.get("generative_extend_stitch"))
                else:
                    self.assertIsNone(segment_out.timeline.get("generative_extend_stitch"))

                # Verify Continuity Protection accepts the pinned latent without raising ValueError.
                prepared, _orig = protection.prepare_latent(latent_out, segment_out)
                self.assertIsNotNone(prepared)

                return {
                    "positive": positive_out,
                    "segment": segment_out,
                    "latent": latent_out,
                    "pinned": captured_pins,
                    "base_start": base_start,
                    "box_start": box_start,
                    "base_played": prior_played,
                    "anchor_ctx": anchor_ctx,
                    "new_frames": new_frames,
                    "rate": rate,
                    "fps": timing.FPS,
                    "box_carried": box_carried,
                }

    def test_tail_extend_timed_audio_suppresses_carry_and_slices_window(self):
        res = self._run_timeline_execute_ge(direction="tail", use_timed_clip=True, box_carried=0)
        seg = res["segment"]
        self.assertIsNone(seg.carried_audio)
        self.assertIsNone(seg.ending_audio)
        self.assertEqual(seg.protection_source["mode"], "continuation")
        self.assertEqual(len(res["pinned"]), 1)

        pin_wave = res["pinned"][0]["waveform"]
        rate, fps = res["rate"], res["fps"]
        start_sec = res["base_start"] + (res["base_played"] - res["anchor_ctx"]) / fps
        end_sec = res["base_start"] + (res["base_played"] + res["new_frames"]) / fps
        expected_first = round(start_sec * rate)
        expected_len = round(end_sec * rate) - expected_first

        self.assertEqual(pin_wave.shape[-1], expected_len)
        ch0 = _flat_ch0(pin_wave)
        self.assertEqual(ch0[0], float(expected_first))
        self.assertNotEqual(ch0[0], 0.0)
        self.assertEqual(ch0[-1], float(expected_first + expected_len - 1))

    def test_tail_extend_wired_audio_uses_clip_local_offsets(self):
        for box_carried in (0, 22):
            with self.subTest(box_carried=box_carried):
                res = self._run_timeline_execute_ge(direction="tail", use_timed_clip=False, box_carried=box_carried)
                seg = res["segment"]
                self.assertIsNone(seg.carried_audio)
                self.assertIsNone(seg.ending_audio)
                self.assertGreater(res["base_start"], 0.0)
                self.assertEqual(len(res["pinned"]), 1)

                pin_wave = res["pinned"][0]["waveform"]
                rate, fps = res["rate"], res["fps"]
                # Raw wired inputs are unsliced from sample 0 in for_box, so offsets are clip-local
                # (relative to prior_base_ctx + base_played, never shifted by timeline base_start).
                start_sec = (box_carried + res["base_played"] - res["anchor_ctx"]) / fps
                end_sec = (box_carried + res["base_played"] + res["new_frames"]) / fps
                expected_first = round(start_sec * rate)
                expected_len = round(end_sec * rate) - expected_first

                self.assertEqual(pin_wave.shape[-1], expected_len)
                ch0 = _flat_ch0(pin_wave)
                self.assertEqual(ch0[0], float(expected_first))
                self.assertEqual(ch0[-1], float(expected_first + expected_len - 1))

    def test_head_extend_continuing_clip_timed_audio_starts_at_base_start(self):
        res = self._run_timeline_execute_ge(direction="head", use_timed_clip=True, box_carried=22)
        seg = res["segment"]
        self.assertIsNone(seg.carried_audio)
        self.assertIsNone(seg.ending_audio)
        self.assertEqual(seg.protection_source["mode"], "generative_extend_head")
        self.assertIs(seg.protection_source["has_prefix_pin"], False)
        self.assertEqual(len(res["pinned"]), 1)

        pin_wave = res["pinned"][0]["waveform"]
        rate, fps = res["rate"], res["fps"]
        start_sec = res["base_start"]
        end_sec = res["base_start"] + (res["new_frames"] + res["anchor_ctx"]) / fps
        expected_first = round(start_sec * rate)
        expected_len = round(end_sec * rate) - expected_first

        self.assertEqual(pin_wave.shape[-1], expected_len)
        ch0 = _flat_ch0(pin_wave)
        # Must start at base_start, NOT base_start - box_carried / FPS.
        self.assertEqual(ch0[0], float(expected_first))
        self.assertEqual(ch0[-1], float(expected_first + expected_len - 1))

    def test_head_extend_wired_audio_aligns_suffix_anchor_clip_local(self):
        # 1) Continuing clip (prior_base_ctx=22): stripped base_audio starts at raw sample 22/FPS,
        # so precursor window is [(22 - new_frames)/FPS, (22 + anchor_ctx)/FPS).
        res_cont = self._run_timeline_execute_ge(direction="head", use_timed_clip=False, box_carried=22)
        seg_cont = res_cont["segment"]
        self.assertIsNone(seg_cont.carried_audio)
        self.assertIsNone(seg_cont.ending_audio)
        self.assertEqual(seg_cont.protection_source["mode"], "generative_extend_head")
        self.assertIs(seg_cont.protection_source["has_prefix_pin"], False)
        self.assertEqual(len(res_cont["pinned"]), 1)

        rate, fps = res_cont["rate"], res_cont["fps"]
        pin_cont = res_cont["pinned"][0]["waveform"]
        start_cont = (22 - res_cont["new_frames"]) / fps
        end_cont = (22 + res_cont["anchor_ctx"]) / fps
        first_cont = round(start_cont * rate)
        len_cont = round(end_cont * rate) - first_cont
        self.assertEqual(pin_cont.shape[-1], len_cont)
        ch0_cont = _flat_ch0(pin_cont)
        self.assertEqual(ch0_cont[0], float(first_cont))
        # Suffix anchor starts at index new_frames * rate / fps -> raw sample 22 * rate / fps.
        anchor_offset_cont = round(res_cont["new_frames"] / fps * rate)
        self.assertEqual(ch0_cont[anchor_offset_cont], float(round(22 / fps * rate)))
        self.assertEqual(ch0_cont[-1], float(first_cont + len_cont - 1))

        # 2) Fresh clip (prior_base_ctx=0): base_audio starts at raw sample 0,
        # so precursor window is [-new_frames/FPS, anchor_ctx/FPS) with leading zeros
        # and suffix anchor aligned with raw sample [0, anchor_ctx/FPS).
        res_fresh = self._run_timeline_execute_ge(direction="head", use_timed_clip=False, box_carried=0)
        seg_fresh = res_fresh["segment"]
        self.assertIsNone(seg_fresh.carried_audio)
        self.assertIsNone(seg_fresh.ending_audio)
        self.assertEqual(seg_fresh.protection_source["mode"], "generative_extend_head")
        self.assertIs(seg_fresh.protection_source["has_prefix_pin"], False)
        self.assertEqual(len(res_fresh["pinned"]), 1)

        pin_fresh = res_fresh["pinned"][0]["waveform"]
        start_fresh = -res_fresh["new_frames"] / fps
        end_fresh = res_fresh["anchor_ctx"] / fps
        len_fresh = round(end_fresh * rate) - round(start_fresh * rate)
        self.assertEqual(pin_fresh.shape[-1], len_fresh)
        ch0_fresh = _flat_ch0(pin_fresh)
        lead_zeros = round(0.0 * rate) - round(start_fresh * rate)
        self.assertEqual(ch0_fresh[0], 0.0)
        self.assertEqual(ch0_fresh[lead_zeros - 1], 0.0)
        self.assertEqual(ch0_fresh[lead_zeros], 0.0)
        self.assertEqual(ch0_fresh[lead_zeros + 1], 1.0)
        self.assertEqual(ch0_fresh[-1], float(round(end_fresh * rate) - 1))

    def test_pin_target_audio_false_preserves_ge_carry_audio(self):
        # Tail extend with pin_target_audio=False keeps carried_audio intact and skips pinning.
        res_tail = self._run_timeline_execute_ge(
            direction="tail", use_timed_clip=True, box_carried=0, pin_target_audio=False
        )
        self.assertIsNotNone(res_tail["segment"].carried_audio)
        self.assertGreater(res_tail["segment"].carried_ticks, 0)
        self.assertEqual(len(res_tail["pinned"]), 0)

        # Head extend with pin_target_audio=False keeps ending_audio intact and skips pinning.
        res_head = self._run_timeline_execute_ge(
            direction="head", use_timed_clip=True, box_carried=0, pin_target_audio=False
        )
        self.assertIsNotNone(res_head["segment"].ending_audio)
        self.assertEqual(res_head["segment"].protection_source["mode"], "generative_extend_head")
        self.assertEqual(len(res_head["pinned"]), 0)

    def test_audio_continuation_guide_skipped_when_pin_target_audio_true(self):
        for direction in ("tail", "head"):
            with self.subTest(direction=direction):
                res = self._run_timeline_execute_ge(
                    direction=direction,
                    use_timed_clip=True,
                    box_carried=0,
                    pin_target_audio=True,
                    audio_continuation="guide",
                )
                seg = res["segment"]
                self.assertIsNone(seg.carried_audio)
                self.assertIsNone(seg.ending_audio)
                self.assertEqual(seg.audio_continuation, "freeze")
                self.assertNotIn("cond_audio", res["positive"][0][1])

    def test_tracks_mode_trim_in_head_and_tail_extend_pinning(self):
        for direction in ("tail", "head"):
            with self.subTest(direction=direction):
                res = self._run_timeline_execute_ge(
                    direction=direction,
                    use_timed_clip=True,
                    box_carried=0,
                    tracks_trim_in=12,
                )
                rate, fps = res["rate"], res["fps"]
                # Verify tracks-mode trim_in shifts base_start earlier than box_start.
                self.assertAlmostEqual(res["base_start"], res["box_start"] - 12 / fps, places=6)
                pin_wave = res["pinned"][0]["waveform"]
                if direction == "head":
                    start_sec = res["base_start"]
                    end_sec = res["base_start"] + (res["new_frames"] + res["anchor_ctx"]) / fps
                else:
                    start_sec = res["base_start"] + (res["base_played"] - res["anchor_ctx"]) / fps
                    end_sec = res["base_start"] + (res["base_played"] + res["new_frames"]) / fps
                expected_first = round(start_sec * rate)
                expected_len = round(end_sec * rate) - expected_first
                self.assertEqual(pin_wave.shape[-1], expected_len)
                ch0 = _flat_ch0(pin_wave)
                self.assertEqual(ch0[0], float(expected_first))
                self.assertEqual(ch0[-1], float(expected_first + expected_len - 1))

    def test_normal_render_keeps_full_box_pin_behavior(self):
        res = self._run_timeline_execute_ge(direction="tail", use_timed_clip=True, box_carried=22, ge_active=False)
        seg = res["segment"]
        self.assertIsNone(seg.carried_audio)
        self.assertIsNone(seg.ending_audio)
        self.assertEqual(len(res["pinned"]), 1)

        pin_wave = res["pinned"][0]["waveform"]
        rate, fps = res["rate"], res["fps"]
        # Non-GE continuing clip pins full-box audio starting at base_start - carried / FPS.
        full_start = res["base_start"] - res["box_carried"] / fps
        full_end = full_start + (res["base_played"] + res["box_carried"]) / fps
        expected_first = round(full_start * rate)
        expected_len = round(full_end * rate) - expected_first

        self.assertEqual(pin_wave.shape[-1], expected_len)
        self.assertEqual(_flat_ch0(pin_wave)[0], float(expected_first))


if __name__ == "__main__":
    unittest.main()
