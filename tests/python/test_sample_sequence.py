"""Tests for on-demand procedural sample sequence synthesis and H3 timing compliance."""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import sys
import tempfile
import time
import types
import unittest
from unittest import mock

try:
    import av
    import numpy as np
    from PIL import Image  # noqa: F401
    _HAS_MEDIA_DEPS = True
except ImportError:
    _HAS_MEDIA_DEPS = False

from h3_continuity import timing


@contextlib.contextmanager
def _ensure_stubbed_runtime_deps():
    """Provide lightweight torch/safetensors/aiohttp stubs only when absent from bare uv test envs."""
    added: list[str] = []
    try:
        try:
            import torch  # noqa: F401
        except ImportError:
            torch_mod = types.ModuleType("torch")

            class _FakeTensor:
                def __init__(self, arr):
                    self._arr = np.asarray(arr)

                def detach(self):
                    return self

                def cpu(self):
                    return self

                def contiguous(self):
                    return self

                def float(self):
                    return self

                def numpy(self):
                    return self._arr

                @property
                def shape(self):
                    return self._arr.shape

            torch_mod.Tensor = _FakeTensor
            torch_mod.from_numpy = lambda arr: _FakeTensor(arr)
            torch_mod.tensor = lambda data, dtype=None, **kw: _FakeTensor(np.asarray(data, dtype=dtype or np.float32))
            torch_mod.float32 = np.float32
            torch_mod.__path__ = []
            torch_nn = types.ModuleType("torch.nn")
            torch_nn.__path__ = []
            torch_nn_func = types.ModuleType("torch.nn.functional")
            torch_nn.functional = torch_nn_func
            torch_mod.nn = torch_nn
            sys.modules["torch"] = torch_mod
            sys.modules["torch.nn"] = torch_nn
            sys.modules["torch.nn.functional"] = torch_nn_func
            added.extend(["torch", "torch.nn", "torch.nn.functional"])

        try:
            import safetensors.torch  # noqa: F401
        except ImportError:
            st_pkg = types.ModuleType("safetensors")
            st_torch = types.ModuleType("safetensors.torch")

            def _save_file(tensors, path, metadata=None):
                with open(path, "wb") as f:
                    payload = {
                        "metadata": metadata or {},
                        "keys": sorted(tensors.keys()),
                    }
                    f.write(json.dumps(payload).encode("utf-8"))

            st_torch.save_file = _save_file
            st_pkg.torch = st_torch
            st_pkg.safe_open = lambda *args, **kwargs: contextlib.nullcontext()
            st_pkg.SafetensorError = type("SafetensorError", (Exception,), {})
            sys.modules["safetensors"] = st_pkg
            sys.modules["safetensors.torch"] = st_torch
            added.extend(["safetensors", "safetensors.torch"])

        try:
            import comfy_api.latest  # noqa: F401
        except ImportError:
            ca_pkg = types.ModuleType("comfy_api")
            ca_pkg.__path__ = []
            ca_latest = types.ModuleType("comfy_api.latest")
            ca_latest.__path__ = []
            ca_impl = types.ModuleType("comfy_api.latest._input_impl")
            ca_impl.__path__ = []
            ca_vt = types.ModuleType("comfy_api.latest._input_impl.video_types")
            ca_vt.set_video_color_properties = lambda *a, **kw: None
            ca_vt.video_stream_color_space = lambda *a, **kw: None
            ca_impl.video_types = ca_vt

            class _AnyNamespace:
                def __getattr__(self, name):
                    return type(name, (), {"__init__": lambda self, *a, **kw: None})

            ca_latest.io = _AnyNamespace()
            ca_latest.ui = _AnyNamespace()
            ca_latest._input_impl = ca_impl
            ca_pkg.latest = ca_latest
            sys.modules["comfy_api"] = ca_pkg
            sys.modules["comfy_api.latest"] = ca_latest
            sys.modules["comfy_api.latest._input_impl"] = ca_impl
            sys.modules["comfy_api.latest._input_impl.video_types"] = ca_vt
            added.extend([
                "comfy_api",
                "comfy_api.latest",
                "comfy_api.latest._input_impl",
                "comfy_api.latest._input_impl.video_types",
            ])

        try:
            import comfy.utils  # noqa: F401
        except ImportError:
            comfy_pkg = types.ModuleType("comfy")
            comfy_pkg.__path__ = []
            comfy_utils = types.ModuleType("comfy.utils")
            comfy_mm = types.ModuleType("comfy.model_management")
            comfy_nt = types.ModuleType("comfy.nested_tensor")
            comfy_nt.NestedTensor = type("NestedTensor", (), {})
            comfy_cli = types.ModuleType("comfy.cli_args")
            comfy_cli.args = types.SimpleNamespace(cpu=True)
            comfy_pkg.utils = comfy_utils
            comfy_pkg.model_management = comfy_mm
            comfy_pkg.nested_tensor = comfy_nt
            comfy_pkg.cli_args = comfy_cli
            sys.modules["comfy"] = comfy_pkg
            sys.modules["comfy.utils"] = comfy_utils
            sys.modules["comfy.model_management"] = comfy_mm
            sys.modules["comfy.nested_tensor"] = comfy_nt
            sys.modules["comfy.cli_args"] = comfy_cli
            added.extend(["comfy", "comfy.utils", "comfy.model_management", "comfy.nested_tensor", "comfy.cli_args"])

        try:
            import comfy_extras.nodes_audio  # noqa: F401
        except ImportError:
            ce_pkg = types.ModuleType("comfy_extras")
            ce_audio = types.ModuleType("comfy_extras.nodes_audio")
            ce_audio.load = lambda *a, **kw: None
            ce_pkg.nodes_audio = ce_audio
            sys.modules["comfy_extras"] = ce_pkg
            sys.modules["comfy_extras.nodes_audio"] = ce_audio
            added.extend(["comfy_extras", "comfy_extras.nodes_audio"])

        try:
            import comfy_execution.graph_utils  # noqa: F401
        except ImportError:
            cex_pkg = types.ModuleType("comfy_execution")
            cex_gu = types.ModuleType("comfy_execution.graph_utils")
            cex_gu.ExecutionBlocker = type("ExecutionBlocker", (), {"__init__": lambda self, *a, **kw: None})
            cex_gu.is_link = lambda *a, **kw: False
            cex_pkg.graph_utils = cex_gu
            sys.modules["comfy_execution"] = cex_pkg
            sys.modules["comfy_execution.graph_utils"] = cex_gu
            added.extend(["comfy_execution", "comfy_execution.graph_utils"])

        try:
            import yaml  # noqa: F401
        except ImportError:
            yaml_mod = types.ModuleType("yaml")
            yaml_mod.safe_load = lambda *a, **kw: {}
            yaml_mod.safe_dump = lambda *a, **kw: ""
            sys.modules["yaml"] = yaml_mod
            added.append("yaml")

        try:
            import jsonschema  # noqa: F401
        except ImportError:
            js_mod = types.ModuleType("jsonschema")
            js_mod.Draft202012Validator = type("Draft202012Validator", (), {"__init__": lambda self, *a, **kw: None})
            sys.modules["jsonschema"] = js_mod
            added.append("jsonschema")

        try:
            import server  # noqa: F401
        except ImportError:
            server_mod = types.ModuleType("server")
            server_mod.PromptServer = type("PromptServer", (), {"instance": None})
            sys.modules["server"] = server_mod
            added.append("server")

        try:
            import aiohttp  # noqa: F401
        except ImportError:
            aiohttp_pkg = types.ModuleType("aiohttp")
            aiohttp_web = types.ModuleType("aiohttp.web")

            class _FakeResponse:
                def __init__(self, body, status=200):
                    self.status = status
                    self.body = body
                    self._data = body

            def _json_response(data, status=200):
                return _FakeResponse(data, status=status)

            aiohttp_web.json_response = _json_response
            aiohttp_web.Response = _FakeResponse
            aiohttp_web.StreamResponse = _FakeResponse
            aiohttp_web.FileResponse = _FakeResponse
            aiohttp_pkg.web = aiohttp_web
            aiohttp_pkg.ClientError = type("ClientError", (Exception,), {})
            sys.modules["aiohttp"] = aiohttp_pkg
            sys.modules["aiohttp.web"] = aiohttp_web
            added.extend(["aiohttp", "aiohttp.web"])

        try:
            import folder_paths  # noqa: F401
        except ImportError:
            fp_mod = types.ModuleType("folder_paths")
            fp_mod.get_output_directory = lambda: tempfile.gettempdir()
            fp_mod.get_input_directory = lambda: tempfile.gettempdir()
            fp_mod.get_temp_directory = lambda: tempfile.gettempdir()
            fp_mod.get_system_user_directory = lambda name="": os.path.join(tempfile.gettempdir(), name)
            sys.modules["folder_paths"] = fp_mod
            added.append("folder_paths")

        yield
    finally:
        for name in reversed(added):
            sys.modules.pop(name, None)


class _FakeRequest:
    def __init__(self, body=None, *, invalid_json: bool = False):
        self._body = body
        self._invalid_json = invalid_json

    async def json(self):
        if self._invalid_json:
            raise ValueError("not json")
        return self._body


class SampleSequenceTimingTest(unittest.TestCase):
    def test_sample_clip_specs_follow_h3_grid_and_40hz_audio(self):
        if not _HAS_MEDIA_DEPS:
            self.skipTest("av/numpy/PIL not installed in this Python environment")
        from h3_continuity import sample_sequence

        self.assertEqual(len(sample_sequence.SAMPLE_CLIP_SPECS), 2)
        c1, c2 = sample_sequence.SAMPLE_CLIP_SPECS
        self.assertEqual(c1["frames"], 56)
        self.assertEqual(c2["frames"], 51)
        self.assertEqual(c1["frames"] % timing.GRID_STEP, 5)
        self.assertEqual(c2["frames"] % timing.GRID_STEP, 0)
        self.assertEqual(timing.tokens_for_frames(c1["frames"]), 17)
        self.assertFalse(c2["cut"])
        self.assertIn("Procedural", c1["source_name"])
        self.assertIn("Procedural", c2["source_name"])

        ticks1, ticks2 = sample_sequence.validate_sample_grid(c1["frames"], c2["frames"])
        self.assertEqual(ticks1, 93)
        self.assertEqual(ticks2, 85)
        self.assertEqual(ticks1 + ticks2, timing.cumulative_ticks_for_frames(c1["frames"] + c2["frames"]))

    def test_validate_sample_grid_rejects_off_grid_lengths(self):
        if not _HAS_MEDIA_DEPS:
            self.skipTest("av/numpy/PIL not installed in this Python environment")
        from h3_continuity import sample_sequence

        with self.assertRaises(ValueError):
            sample_sequence.validate_sample_grid(50, 51)  # clip 1 not 17k+5
        with self.assertRaises(ValueError):
            sample_sequence.validate_sample_grid(56, 50)  # clip 2 not 17k

    def test_synthesize_and_cache_under_two_seconds_with_valid_mp4_streams(self):
        if not _HAS_MEDIA_DEPS:
            self.skipTest("av/numpy/PIL not installed in this Python environment")
        from h3_continuity import sample_sequence

        with tempfile.TemporaryDirectory() as tmpdir:
            t0 = time.perf_counter()
            items, was_cached = sample_sequence.ensure_sample_cache(tmpdir)
            elapsed = time.perf_counter() - t0

            self.assertFalse(was_cached)
            self.assertLess(elapsed, 2.0, f"Sample sequence synthesis took {elapsed:.2f}s (budget < 2.0s)")
            self.assertEqual(len(items), 2)

            for idx, (item, expected_frames, expected_ticks) in enumerate(zip(items, (56, 51), (93, 85))):
                self.assertTrue(os.path.isfile(item["mp4_path"]))
                self.assertTrue(os.path.isfile(item["first_png_path"]))
                self.assertTrue(os.path.isfile(item["last_png_path"]))
                self.assertTrue(os.path.isfile(item["waveform_path"]))

                wav = np.load(item["waveform_path"], allow_pickle=False)
                self.assertEqual(wav.shape, (2, expected_ticks * sample_sequence.SAMPLE_AUDIO_SAMPLES_PER_TICK))
                self.assertEqual(wav.dtype, np.float32)

                with av.open(item["mp4_path"]) as container:
                    self.assertEqual(len(container.streams.video), 1)
                    self.assertEqual(len(container.streams.audio), 1)
                    vstream = container.streams.video[0]
                    astream = container.streams.audio[0]
                    self.assertEqual(vstream.width, sample_sequence.SAMPLE_WIDTH)
                    self.assertEqual(vstream.height, sample_sequence.SAMPLE_HEIGHT)
                    self.assertEqual(int(round(float(vstream.average_rate))), 24)
                    self.assertEqual(astream.channels, 2)
                    self.assertEqual(astream.rate, 48000)
                    decoded_frames = sum(1 for _ in container.decode(video=0))
                    self.assertEqual(decoded_frames, expected_frames, f"Clip {idx + 1} frame count mismatch")

            # Second call hits cache immediately
            t1 = time.perf_counter()
            items2, was_cached2 = sample_sequence.ensure_sample_cache(tmpdir)
            cache_elapsed = time.perf_counter() - t1
            self.assertTrue(was_cached2)
            self.assertEqual(len(items2), 2)
            self.assertLess(cache_elapsed, 0.25)


class SampleSequenceRegistrationAndRouteTest(unittest.TestCase):
    def _response_json(self, resp):
        if hasattr(resp, "_data"):
            return resp._data
        if hasattr(resp, "text") and resp.text:
            return json.loads(resp.text)
        if hasattr(resp, "body") and isinstance(resp.body, (bytes, bytearray)):
            return json.loads(resp.body.decode("utf-8"))
        return resp.body

    def test_validate_sample_boxes_rejects_invalid_and_duplicate_ids(self):
        if not _HAS_MEDIA_DEPS:
            self.skipTest("av/numpy/PIL not installed in this Python environment")
        from h3_continuity import sample_sequence

        valid = sample_sequence.validate_sample_boxes([{"id": "clip_a", "seed": 7}, {"box_id": "clip_b", "seed": 8}])
        self.assertEqual(valid, [{"box_id": "clip_a", "seed": 7}, {"box_id": "clip_b", "seed": 8}])

        for bad in (
            "not-a-list",
            ["not-a-dict"],
            [{"id": "../escape"}],
            [{"id": "dir/sub"}],
            [{"id": ""}],
            [{"box_id": "bad id with spaces"}],
            [{"id": "dup"}, {"id": "dup"}],
            [{"id": "sample2"}],  # collides with Clip 2 default_box_id 'sample2'
        ):
            with self.assertRaises(ValueError, msg=f"Expected ValueError for {bad!r}"):
                sample_sequence.validate_sample_boxes(bad)

    def test_create_sample_sequence_registers_two_clips_and_is_idempotent(self):
        if not _HAS_MEDIA_DEPS:
            self.skipTest("av/numpy/PIL not installed in this Python environment")
        with _ensure_stubbed_runtime_deps():
            from h3_continuity import sample_sequence, store

            with tempfile.TemporaryDirectory() as tmpdir:
                folder = os.path.join(tmpdir, "demo_seq")
                first = sample_sequence.create_sample_sequence(
                    folder,
                    boxes=[{"id": "s1", "seed": 11}, {"id": "s2", "seed": 22}],
                    cache_root=tmpdir,
                )
                self.assertTrue(first["ok"])
                self.assertFalse(first["cached"])
                self.assertEqual([c["box_id"] for c in first["clips"]], ["s1", "s2"])

                manifest = store.load_manifest(folder)
                self.assertEqual(len(manifest["segments"]), 2)
                self.assertEqual([seg["timeline"]["box"] for seg in manifest["segments"]], ["s1", "s2"])
                for seg in manifest["segments"]:
                    stem = seg["stem"]
                    self.assertTrue(os.path.isfile(os.path.join(folder, f"{stem}.mp4")))
                    self.assertTrue(os.path.isfile(os.path.join(folder, f"{stem}_first.png")))
                    self.assertTrue(os.path.isfile(os.path.join(folder, f"{stem}_last.png")))
                    self.assertTrue(os.path.isfile(os.path.join(folder, f"{stem}.safetensors")))

                # Idempotent second call archives old takes and keeps 2 active segments
                second = sample_sequence.create_sample_sequence(
                    folder,
                    boxes=[{"id": "s1", "seed": 33}, {"id": "s2", "seed": 44}],
                    cache_root=tmpdir,
                )
                self.assertTrue(second["ok"])
                self.assertTrue(second["cached"])
                manifest2 = store.load_manifest(folder)
                self.assertEqual(len(manifest2["segments"]), 2)
                self.assertEqual(len(manifest2.get("takes") or []), 2)

    def test_create_sample_sequence_rolls_back_atomically_on_clip2_error(self):
        if not _HAS_MEDIA_DEPS:
            self.skipTest("av/numpy/PIL not installed in this Python environment")
        with _ensure_stubbed_runtime_deps():
            from h3_continuity import sample_sequence, store

            with tempfile.TemporaryDirectory() as tmpdir:
                folder = os.path.join(tmpdir, "atomic_seq")
                # Seed an initial sequence so we also verify existing takes are untouched on failure
                sample_sequence.create_sample_sequence(
                    folder,
                    boxes=[{"id": "s1", "seed": 1}, {"id": "s2", "seed": 2}],
                    cache_root=tmpdir,
                )
                before_manifest = store.load_manifest(folder)
                before_files = sorted(os.listdir(folder))

                # Fail while staging Clip 2
                real_save = store.save_imported_segment
                calls = {"count": 0}

                def _fail_on_clip2(f, entry, wav):
                    calls["count"] += 1
                    if calls["count"] == 2:
                        raise OSError("simulated disk full on Clip 2")
                    return real_save(f, entry, wav)

                with mock.patch.object(store, "save_imported_segment", side_effect=_fail_on_clip2):
                    with self.assertRaises(OSError):
                        sample_sequence.create_sample_sequence(
                            folder,
                            boxes=[{"id": "s1", "seed": 10}, {"id": "s2", "seed": 20}],
                            cache_root=tmpdir,
                        )

                self.assertEqual(store.load_manifest(folder), before_manifest)
                self.assertEqual(sorted(os.listdir(folder)), before_files)

                # Also test rollback when write_manifest fails AFTER archive_box ran for both clips
                with mock.patch.object(store, "write_manifest", side_effect=OSError("manifest write failed")):
                    with self.assertRaises(OSError):
                        sample_sequence.create_sample_sequence(
                            folder,
                            boxes=[{"id": "s1", "seed": 30}, {"id": "s2", "seed": 40}],
                            cache_root=tmpdir,
                        )

                self.assertEqual(store.load_manifest(folder), before_manifest)
                for seg in before_manifest["segments"]:
                    self.assertTrue(os.path.isfile(os.path.join(folder, f"{seg['stem']}.mp4")))
                    self.assertTrue(os.path.isfile(os.path.join(folder, f"{seg['stem']}.safetensors")))

    def test_timeline_sample_sequence_route_validation_confinement_and_busy(self):
        if not _HAS_MEDIA_DEPS:
            self.skipTest("av/numpy/PIL not installed in this Python environment")
        with _ensure_stubbed_runtime_deps():
            from h3_continuity import nodes as continuity, routes, takes

            with tempfile.TemporaryDirectory() as tmpdir:
                seq_root = os.path.join(tmpdir, "h3_sequences")
                os.makedirs(seq_root, exist_ok=True)
                outside = os.path.join(tmpdir, "outside")
                os.makedirs(outside, exist_ok=True)
                escape_link = os.path.join(seq_root, "escape_seq")
                os.symlink(outside, escape_link)

                with mock.patch.object(continuity, "sequences_root", return_value=seq_root):
                    # Invalid JSON -> 400
                    r = asyncio.run(routes.timeline_sample_sequence(_FakeRequest(invalid_json=True)))
                    self.assertEqual(r.status, 400)

                    # Missing sequence name -> 400
                    r = asyncio.run(routes.timeline_sample_sequence(_FakeRequest({"name": "   "})))
                    self.assertEqual(r.status, 400)

                    # Invalid box_id -> 400
                    r = asyncio.run(routes.timeline_sample_sequence(_FakeRequest({
                        "name": "ok_seq",
                        "boxes": [{"id": "../bad"}, {"id": "good2"}],
                    })))
                    self.assertEqual(r.status, 400)
                    self.assertIn("invalid clip ID", self._response_json(r)["error"])

                    # Duplicate box_id -> 400
                    r = asyncio.run(routes.timeline_sample_sequence(_FakeRequest({
                        "name": "ok_seq",
                        "boxes": [{"id": "same"}, {"id": "same"}],
                    })))
                    self.assertEqual(r.status, 400)
                    self.assertIn("duplicate clip ID", self._response_json(r)["error"])

                    # Symlink escape -> 400
                    r = asyncio.run(routes.timeline_sample_sequence(_FakeRequest({"name": "escape_seq"})))
                    self.assertEqual(r.status, 400)
                    self.assertIn("escapes sequences root", self._response_json(r)["error"])

                    # Busy sequence -> 409
                    with mock.patch.object(takes, "busy", return_value=True):
                        r = asyncio.run(routes.timeline_sample_sequence(_FakeRequest({"name": "ok_seq"})))
                        self.assertEqual(r.status, 409)
                        self.assertEqual(self._response_json(r)["error"], takes.BUSY)

                    # Valid request -> 200
                    r = asyncio.run(routes.timeline_sample_sequence(_FakeRequest({
                        "name": "ok_seq",
                        "boxes": [{"id": "demo1", "seed": 5}, {"id": "demo2", "seed": 6}],
                    })))
                    self.assertEqual(r.status, 200)
                    payload = self._response_json(r)
                    self.assertTrue(payload["ok"])
                    self.assertTrue(payload["sample_demo"])
                    self.assertEqual([c["box_id"] for c in payload["clips"]], ["demo1", "demo2"])


if __name__ == "__main__":
    unittest.main()
