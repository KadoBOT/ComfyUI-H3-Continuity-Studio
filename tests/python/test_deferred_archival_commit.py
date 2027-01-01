"""Unit tests for write-new-stems-first and deferred archival commit rollback across
GPU flatten (`H3C_SaveSegment.save_flatten`), instant CPU flatten (`flatten.flatten_instant_cpu`),
and video re-import (`imported_videos.import_video_to_sequence`).
"""

from __future__ import annotations

import contextlib
import json
import os
import shutil
import sys
import tempfile
import types
import unittest
from types import SimpleNamespace
from unittest import mock

import av
import numpy as np
import torch


def _bootstrap_comfy_or_stubs():
    """Use real ComfyUI CPU when COMFY_ROOT is configured; otherwise install minimal stubs."""
    if os.environ.get("COMFY_ROOT"):
        from tests.continuity_support import enable_comfy_cpu

        enable_comfy_cpu()
        import comfy.model_management as mm

        return mm

    if "comfy.model_management" in sys.modules:
        return sys.modules["comfy.model_management"]

    class InterruptProcessingException(Exception):
        pass

    comfy_pkg = types.ModuleType("comfy")
    comfy_pkg.__path__ = []
    mm = types.ModuleType("comfy.model_management")
    mm.InterruptProcessingException = InterruptProcessingException
    mm._interrupted = False

    def _throw_if_interrupted():
        if mm._interrupted:
            raise InterruptProcessingException("Processing interrupted")

    @contextlib.contextmanager
    def _cuda_device_context(_device):
        yield

    mm.throw_exception_if_processing_interrupted = _throw_if_interrupted
    mm.cuda_device_context = _cuda_device_context

    nt = types.ModuleType("comfy.nested_tensor")

    class _NestedTensor:
        is_nested = True

        def __init__(self, tensors):
            self.tensors = list(tensors)

    nt.NestedTensor = _NestedTensor
    comfy_pkg.model_management = mm
    comfy_pkg.nested_tensor = nt
    sys.modules["comfy"] = comfy_pkg
    sys.modules["comfy.model_management"] = mm
    sys.modules["comfy.nested_tensor"] = nt

    if "folder_paths" not in sys.modules:
        fp = types.ModuleType("folder_paths")
        fp._output_dir = tempfile.mkdtemp(prefix="h3c-stub-output-")
        fp.get_output_directory = lambda: fp._output_dir
        fp.get_input_directory = lambda: fp._output_dir
        fp.get_temp_directory = lambda: fp._output_dir
        sys.modules["folder_paths"] = fp

    if "comfy_api.latest" not in sys.modules:
        comfy_api = types.ModuleType("comfy_api")
        latest = types.ModuleType("comfy_api.latest")
        io_mod = types.ModuleType("comfy_api.latest.io")
        ui_mod = types.ModuleType("comfy_api.latest.ui")
        input_impl = types.ModuleType("comfy_api.latest._input_impl")
        video_types = types.ModuleType("comfy_api.latest._input_impl.video_types")

        class _NodeOutput(tuple):
            def __new__(cls, *args, ui=None):
                obj = super().__new__(cls, args)
                obj.ui = ui
                return obj

        class _ComfyNode:
            hidden = None

        class _TypeFactory:
            def __init__(self, name="ANY"):
                self.name = name

            def Input(self, *args, **kwargs):
                return (self.name, args, kwargs)

            def Output(self, *args, **kwargs):
                return (self.name, args, kwargs)

        io_mod.ComfyNode = _ComfyNode
        io_mod.NodeOutput = _NodeOutput
        io_mod.Schema = lambda **kwargs: kwargs
        io_mod.Custom = lambda name: _TypeFactory(name)
        for type_name in (
            "String",
            "Int",
            "Float",
            "Boolean",
            "Combo",
            "Vae",
            "Latent",
            "Image",
            "Audio",
            "Model",
        ):
            setattr(io_mod, type_name, _TypeFactory(type_name))
        io_mod.Hidden = SimpleNamespace(
            extra_pnginfo="extra_pnginfo", prompt="prompt", unique_id="unique_id"
        )
        ui_mod.PreviewText = lambda text: {"text": text}
        video_types.set_video_color_properties = lambda *_args, **_kwargs: None
        video_types.video_stream_color_space = lambda *_args, **_kwargs: "sRGB"
        latest.io = io_mod
        latest.ui = ui_mod
        latest._input_impl = input_impl
        input_impl.video_types = video_types
        comfy_api.latest = latest
        sys.modules["comfy_api"] = comfy_api
        sys.modules["comfy_api.latest"] = latest
        sys.modules["comfy_api.latest.io"] = io_mod
        sys.modules["comfy_api.latest.ui"] = ui_mod
        sys.modules["comfy_api.latest._input_impl"] = input_impl
        sys.modules["comfy_api.latest._input_impl.video_types"] = video_types

    if "comfy_execution.graph_utils" not in sys.modules:
        ce = types.ModuleType("comfy_execution")
        gu = types.ModuleType("comfy_execution.graph_utils")
        gu.ExecutionBlocker = type("ExecutionBlocker", (), {})
        gu.is_link = lambda v: isinstance(v, list) and len(v) == 2
        gu.GraphBuilder = type("GraphBuilder", (), {})
        ce.graph_utils = gu
        sys.modules["comfy_execution"] = ce
        sys.modules["comfy_execution.graph_utils"] = gu

    if "server" not in sys.modules:
        srv = types.ModuleType("server")

        class _PromptServer:
            instance = None

        srv.PromptServer = _PromptServer
        sys.modules["server"] = srv

    if "aiohttp" not in sys.modules:
        aio = types.ModuleType("aiohttp")
        aio.ClientError = type("ClientError", (Exception,), {})
        aio.web = types.ModuleType("aiohttp.web")
        sys.modules["aiohttp"] = aio
        sys.modules["aiohttp.web"] = aio.web

    if "comfy_extras.nodes_audio" not in sys.modules:
        ce_pkg = types.ModuleType("comfy_extras")
        ce_pkg.__path__ = []
        na = types.ModuleType("comfy_extras.nodes_audio")
        na.load = lambda *_args, **_kwargs: (torch.zeros((1, 1)), 32000)
        ce_pkg.nodes_audio = na
        sys.modules["comfy_extras"] = ce_pkg
        sys.modules["comfy_extras.nodes_audio"] = na

    return mm


_MM = _bootstrap_comfy_or_stubs()

from h3_continuity import (  # noqa: E402
    flatten,
    imported_videos,
    media,
    nodes,
    store,
    timeline as rules,
    timing,
)
from tests.python.helpers import box, document  # noqa: E402

SIZE = 32
RATE = 32000


def _make_images(frames: int, shade: float = 0.25, size: int = SIZE) -> torch.Tensor:
    out = torch.full((frames, size, size, 3), shade, dtype=torch.float32)
    for idx in range(frames):
        out[idx, :, :, 0] = min(1.0, shade + idx * 0.01)
    return out


def _make_latents(frames: int, h: int = 2, w: int = 2, fill: float = 0.1):
    grid = frames
    if grid < 5 or (grid - 5) % 17 != 0:
        grid = 5 + 17 * max(0, (grid - 5 + 16) // 17)
    tokens = timing.tokens_for_frames(grid)
    ticks = timing.ticks_for_frames(grid)
    return (
        torch.full((1, 24, tokens, h, w), fill, dtype=torch.float32),
        torch.full((1, 32, 2, ticks), fill, dtype=torch.float32),
    )


def _write_clean_mp4(path: str, width: int = 64, height: int = 64, frames: int = 24, fps: int = 24):
    with av.open(path, mode="w") as container:
        vstream = media._add_video_stream(
            container, fps, width, height, crf=18, codec="H.264", preset="veryfast"
        )
        for idx in range(frames):
            arr = np.zeros((height, width, 3), dtype=np.uint8)
            arr[:, :, 0] = min(255, 30 + idx * 5)
            arr[:, :, 1] = 80
            arr[:, :, 2] = 160
            frame = av.VideoFrame.from_ndarray(arr, format="rgb24")
            frame = frame.reformat(
                width=width,
                height=height,
                format=vstream.pix_fmt,
                dst_colorspace=vstream.codec_context.colorspace,
            )
            container.mux(vstream.encode(frame))
        container.mux(vstream.encode(None))


def _write_native_segment(
    folder: str,
    stem: str,
    frames: int = 39,
    *,
    created: str = "2026-12-03T10:00:00",
    index: int = 1,
    box_id: str = "a",
    shade: float = 0.2,
):
    images = _make_images(frames, shade=shade)
    video_lat, audio_lat = _make_latents(frames, fill=shade)
    waveform = torch.zeros((2, timing.sample_at_frame(frames, RATE)), dtype=torch.float32)
    entry = {
        "index": index,
        "stem": stem,
        "frames": frames,
        "context_frames": 0,
        "carried_audio": False,
        "latent_width": SIZE,
        "latent_height": SIZE,
        "audio_sample_rate": RATE,
        "created": created,
        "video": {
            "file": stem + ".mp4",
            "frames": frames,
            "fps": 24,
            "width": SIZE,
            "height": SIZE,
            "color_space": "sRGB",
            "codec": "H.264",
        },
        "timeline": {"box": box_id},
    }
    media.write_segment_video(
        os.path.join(folder, entry["video"]["file"]),
        images,
        24,
        16,
        (waveform, RATE),
    )
    store.save_first_frame(folder, entry, images[0])
    store.save_last_frame(folder, entry, images[-1])
    store.save_segment(folder, entry, video_lat, audio_lat, waveform)
    return entry


def _write_patch_entry(
    folder: str,
    patch_id: str = "p1",
    stem: str = "patch_p1",
    box_id: str = "a",
    base_take: str = "2026-12-03T10:00:00",
    frames: int = 22,
):
    images = _make_images(frames, shade=0.5)
    video_lat, audio_lat = _make_latents(frames, fill=0.5)
    waveform = torch.zeros((2, timing.sample_at_frame(frames, RATE)), dtype=torch.float32)
    entry = {
        "patch": patch_id,
        "box": box_id,
        "stem": stem,
        "frames": frames,
        "context_frames": 0,
        "played": frames,
        "base_take": base_take,
        "patch_origin_frame": 0,
        "latent_width": SIZE,
        "latent_height": SIZE,
        "audio_sample_rate": RATE,
        "created": "2026-12-03T10:01:00",
        "video": {
            "file": stem + ".mp4",
            "frames": frames,
            "fps": 24,
            "width": SIZE,
            "height": SIZE,
            "color_space": "sRGB",
            "codec": "H.264",
        },
        "timeline": {"box": box_id, "patch": patch_id},
    }
    media.write_segment_video(
        os.path.join(folder, entry["video"]["file"]),
        images,
        24,
        16,
        (waveform, RATE),
    )
    store.save_first_frame(folder, entry, images[0])
    store.save_last_frame(folder, entry, images[-1])
    store.save_segment(folder, entry, video_lat, audio_lat, waveform)
    return entry


def _snapshot_manifest(folder: str) -> str:
    with open(os.path.join(folder, store.MANIFEST), encoding="utf-8") as f:
        return f.read()


class GpuFlattenDeferredArchivalTests(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="h3c-gpu-flatten-defer-")
        self.folder = os.path.join(self.root, "seq")
        os.makedirs(self.folder, exist_ok=True)
        self.base_entry = _write_native_segment(self.folder, "seg_0001", frames=39, box_id="a")
        self.patch_entry = _write_patch_entry(
            self.folder, patch_id="p1", stem="patch_p1", box_id="a", base_take=self.base_entry["created"]
        )
        manifest = {
            "version": 1,
            "name": "seq",
            "segments": [self.base_entry],
            "patches": [self.patch_entry],
            "takes": [],
        }
        store.write_manifest(self.folder, manifest)
        self.initial_manifest_raw = _snapshot_manifest(self.folder)
        self.initial_seg_files = sorted(store._stem_files(self.folder, "seg_0001"))
        self.initial_patch_files = sorted(store._stem_files(self.folder, "patch_p1"))

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def _build_segment(self):
        seq = nodes.SequenceRef("seq", self.folder, 1, self.base_entry, None, None)
        return nodes.SegmentPlan(
            seq,
            0,
            0,
            39,
            (4, 4),
            None,
            None,
            timeline={
                "box": "a",
                "flatten": "a",
                "played": 39,
                "patch_ids": ["p1"],
                "defer_full_video": True,
            },
        )

    def test_interrupt_in_write_video_leaves_segment_patches_and_manifest_intact(self):
        seg = self._build_segment()
        video, audio_lat = _make_latents(39, fill=0.7)
        waveform = torch.zeros((2, timing.sample_at_frame(39, RATE)), dtype=torch.float32)

        def _interrupt_write_video(folder, entry, *_args, **_kwargs):
            # Simulate partial output written under the new stem before user cancels.
            with open(os.path.join(folder, entry["stem"] + ".mp4"), "wb") as f:
                f.write(b"partial-mp4")
            with open(os.path.join(folder, entry["stem"] + "_last.png"), "wb") as f:
                f.write(b"partial-png")
            raise _MM.InterruptProcessingException("User cancelled GPU flatten")

        with (
            mock.patch.object(nodes, "_write_video", side_effect=_interrupt_write_video),
            mock.patch.object(nodes, "_notify", lambda _name: None),
            mock.patch("h3_continuity.timeline_api.service.authorize_sequence", lambda *a, **k: None),
        ):
            with self.assertRaises(_MM.InterruptProcessingException):
                nodes.H3C_SaveSegment.save_flatten(
                    seg, video, audio_lat, 39, 24.0, 16, _make_images(39, shade=0.7), waveform, RATE, "", []
                )

        self.assertEqual(sorted(store._stem_files(self.folder, "seg_0001")), self.initial_seg_files)
        self.assertEqual(sorted(store._stem_files(self.folder, "patch_p1")), self.initial_patch_files)
        self.assertEqual(store._stem_files(self.folder, "seg_0001-2"), [])
        self.assertFalse(os.path.exists(os.path.join(self.folder, "takes")))
        self.assertEqual(_snapshot_manifest(self.folder), self.initial_manifest_raw)

    def test_write_manifest_failure_restores_archived_takes_and_cleans_new_stem(self):
        seg = self._build_segment()
        video, audio_lat = _make_latents(39, fill=0.7)
        waveform = torch.zeros((2, timing.sample_at_frame(39, RATE)), dtype=torch.float32)

        with (
            mock.patch.object(store, "write_manifest", side_effect=OSError("disk full")),
            mock.patch.object(nodes, "_notify", lambda _name: None),
            mock.patch("h3_continuity.timeline_api.service.authorize_sequence", lambda *a, **k: None),
        ):
            with self.assertRaises(OSError):
                nodes.H3C_SaveSegment.save_flatten(
                    seg, video, audio_lat, 39, 24.0, 16, _make_images(39, shade=0.7), waveform, RATE, "", []
                )

        self.assertEqual(sorted(store._stem_files(self.folder, "seg_0001")), self.initial_seg_files)
        self.assertEqual(sorted(store._stem_files(self.folder, "patch_p1")), self.initial_patch_files)
        self.assertEqual(store._stem_files(self.folder, "seg_0001-2"), [])
        self.assertFalse(os.path.exists(os.path.join(self.folder, "takes")))
        self.assertEqual(_snapshot_manifest(self.folder), self.initial_manifest_raw)

    def test_gpu_flatten_success_archives_takes_and_updates_manifest(self):
        seg = self._build_segment()
        video, audio_lat = _make_latents(39, fill=0.7)
        waveform = torch.zeros((2, timing.sample_at_frame(39, RATE)), dtype=torch.float32)

        with (
            mock.patch.object(nodes, "_notify", lambda _name: None),
            mock.patch("h3_continuity.timeline_api.service.authorize_sequence", lambda *a, **k: None),
        ):
            nodes.H3C_SaveSegment.save_flatten(
                seg, video, audio_lat, 39, 24.0, 16, _make_images(39, shade=0.7), waveform, RATE, "", []
            )

        saved = store.load_manifest(self.folder)
        self.assertEqual(len(saved["segments"]), 1)
        new_entry = saved["segments"][0]
        self.assertEqual(new_entry["stem"], "seg_0001-2")
        self.assertTrue(os.path.isfile(os.path.join(self.folder, "seg_0001-2.mp4")))
        self.assertTrue(os.path.isfile(os.path.join(self.folder, "seg_0001-2.safetensors")))
        self.assertEqual(saved.get("patches"), [])
        self.assertEqual(len(saved.get("takes", [])), 2)
        for take in saved["takes"]:
            self.assertTrue(os.path.isdir(os.path.join(self.folder, take["folder"])))


class InstantFlattenDeferredArchivalTests(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="h3c-cpu-flatten-defer-")
        self.folder = os.path.join(self.root, "seq")
        os.makedirs(self.folder, exist_ok=True)
        self.base_entry = _write_native_segment(self.folder, "seg_0001", frames=39, box_id="a")
        self.patch_entry = _write_patch_entry(
            self.folder, patch_id="p1", stem="patch_p1", box_id="a", base_take=self.base_entry["created"], frames=39
        )
        manifest = {
            "version": 1,
            "name": "seq",
            "segments": [self.base_entry],
            "patches": [self.patch_entry],
            "takes": [],
        }
        store.write_manifest(self.folder, manifest)
        self.initial_manifest_raw = _snapshot_manifest(self.folder)
        self.initial_seg_files = sorted(store._stem_files(self.folder, "seg_0001"))
        self.initial_patch_files = sorted(store._stem_files(self.folder, "patch_p1"))

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def _build_timeline(self):
        doc = document(
            [
                box(
                    "a",
                    39,
                    "first clip",
                    patches=[
                        {
                            "id": "p1",
                            "kind": "ai_chunk",
                            "in_frame": 0,
                            "out_frame": 39,
                            "feather_in": 0,
                            "feather_out": 0,
                            "channels": ["video", "audio"],
                            "audio_mode": "regenerate",
                        }
                    ],
                )
            ],
            requires=["clip-edits-1"],
        )
        return rules.parse(json.dumps(doc))

    def test_save_segment_oserror_keeps_existing_files_and_cleans_new_stem(self):
        tl = self._build_timeline()
        manifest = store.load_manifest(self.folder)

        with mock.patch.object(store, "save_segment", side_effect=OSError("write failed")):
            with self.assertRaises(OSError):
                flatten.flatten_instant_cpu(self.folder, tl, manifest, 0)

        self.assertEqual(sorted(store._stem_files(self.folder, "seg_0001")), self.initial_seg_files)
        self.assertEqual(sorted(store._stem_files(self.folder, "patch_p1")), self.initial_patch_files)
        self.assertEqual(store._stem_files(self.folder, "seg_0001-2"), [])
        self.assertFalse(os.path.exists(os.path.join(self.folder, "takes")))
        self.assertEqual(_snapshot_manifest(self.folder), self.initial_manifest_raw)

    def test_write_manifest_oserror_restores_archived_takes_and_cleans_new_stem(self):
        tl = self._build_timeline()
        manifest = store.load_manifest(self.folder)

        with mock.patch.object(store, "write_manifest", side_effect=OSError("manifest write failed")):
            with self.assertRaises(OSError):
                flatten.flatten_instant_cpu(self.folder, tl, manifest, 0)

        self.assertEqual(sorted(store._stem_files(self.folder, "seg_0001")), self.initial_seg_files)
        self.assertEqual(sorted(store._stem_files(self.folder, "patch_p1")), self.initial_patch_files)
        self.assertEqual(store._stem_files(self.folder, "seg_0001-2"), [])
        self.assertFalse(os.path.exists(os.path.join(self.folder, "takes")))
        self.assertEqual(_snapshot_manifest(self.folder), self.initial_manifest_raw)

    def test_instant_flatten_success_archives_takes_and_updates_manifest(self):
        tl = self._build_timeline()
        manifest = store.load_manifest(self.folder)

        result = flatten.flatten_instant_cpu(self.folder, tl, manifest, 0)
        self.assertTrue(result["ok"])
        saved = store.load_manifest(self.folder)
        self.assertEqual(len(saved["segments"]), 1)
        self.assertEqual(saved["segments"][0]["stem"], "seg_0001-2")
        self.assertTrue(os.path.isfile(os.path.join(self.folder, "seg_0001-2.mp4")))
        self.assertTrue(os.path.isfile(os.path.join(self.folder, "seg_0001-2.safetensors")))
        self.assertEqual(saved.get("patches"), [])
        self.assertEqual(len(saved.get("takes", [])), 2)
        for take in saved["takes"]:
            self.assertTrue(os.path.isdir(os.path.join(self.folder, take["folder"])))


class ImportedVideoReimportDeferredArchivalTests(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="h3c-reimport-defer-")
        self.folder = os.path.join(self.root, "seq")
        self.src_dir = os.path.join(self.root, "src")
        os.makedirs(self.folder, exist_ok=True)
        os.makedirs(self.src_dir, exist_ok=True)
        self.src_v1 = os.path.join(self.src_dir, "v1.mp4")
        self.src_v2 = os.path.join(self.src_dir, "v2.mp4")
        _write_clean_mp4(self.src_v1, width=64, height=64, frames=24, fps=24)
        _write_clean_mp4(self.src_v2, width=64, height=64, frames=30, fps=24)

        first = imported_videos.ingest_video(
            self.folder, self.src_v1, "box_imp", "v1.mp4", seed=11
        )
        self.assertTrue(first["ok"])
        self.initial_stem = first["entry"]["stem"]
        self.initial_manifest_raw = _snapshot_manifest(self.folder)
        self.initial_stem_files = sorted(store._stem_files(self.folder, self.initial_stem))

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def test_save_imported_segment_oserror_keeps_existing_box_and_cleans_new_files(self):
        with mock.patch.object(store, "save_imported_segment", side_effect=OSError("safetensors write failed")):
            with self.assertRaises(OSError):
                imported_videos.ingest_video(
                    self.folder, self.src_v2, "box_imp", "v2.mp4", seed=22
                )

        self.assertEqual(sorted(store._stem_files(self.folder, self.initial_stem)), self.initial_stem_files)
        self.assertEqual(store._stem_files(self.folder, f"{self.initial_stem}-2"), [])
        self.assertFalse(os.path.exists(os.path.join(self.folder, "takes")))
        self.assertEqual(_snapshot_manifest(self.folder), self.initial_manifest_raw)

    def test_write_manifest_oserror_restores_archived_box_and_cleans_new_files(self):
        with mock.patch.object(store, "write_manifest", side_effect=OSError("manifest write failed")):
            with self.assertRaises(OSError):
                imported_videos.ingest_video(
                    self.folder, self.src_v2, "box_imp", "v2.mp4", seed=22
                )

        self.assertEqual(sorted(store._stem_files(self.folder, self.initial_stem)), self.initial_stem_files)
        self.assertEqual(store._stem_files(self.folder, f"{self.initial_stem}-2"), [])
        self.assertFalse(os.path.exists(os.path.join(self.folder, "takes")))
        self.assertEqual(_snapshot_manifest(self.folder), self.initial_manifest_raw)

    def test_reimport_success_archives_previous_take_and_updates_manifest(self):
        res = imported_videos.ingest_video(
            self.folder, self.src_v2, "box_imp", "v2.mp4", seed=22
        )
        self.assertTrue(res["ok"])
        saved = store.load_manifest(self.folder)
        self.assertEqual(len(saved["segments"]), 1)
        self.assertEqual(saved["segments"][0]["stem"], f"{self.initial_stem}-2")
        self.assertEqual(saved["segments"][0]["source_name"], "v2.mp4")
        self.assertTrue(os.path.isfile(os.path.join(self.folder, f"{self.initial_stem}-2.mp4")))
        self.assertTrue(os.path.isfile(os.path.join(self.folder, f"{self.initial_stem}-2.safetensors")))
        self.assertEqual(len(saved.get("takes", [])), 1)
        self.assertTrue(os.path.isdir(os.path.join(self.folder, saved["takes"][0]["folder"])))


if __name__ == "__main__":
    unittest.main()
