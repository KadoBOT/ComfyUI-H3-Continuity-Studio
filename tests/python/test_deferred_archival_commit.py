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
    bridges,
    flatten,
    imported_videos,
    latents,
    layers,
    media,
    nodes,
    regeneration,
    replacement_candidates,
    store,
    timeline as rules,
    timing,
)
from tests.python.helpers import box, document  # noqa: E402


class _InterruptBaseException(BaseException):
    """Non-Exception BaseException used to prove rollback handlers catch BaseException."""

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


def _make_h3_latent_dict(frames: int, fill: float = 0.6):
    import comfy.nested_tensor as nt

    video_lat, audio_lat = _make_latents(frames, fill=fill)
    return {"samples": nt.NestedTensor([video_lat, audio_lat])}


def _make_audio_dict(frames: int, rate: int = RATE):
    wave = torch.zeros((1, 2, timing.sample_at_frame(frames, rate)), dtype=torch.float32)
    return {"waveform": wave, "sample_rate": rate}


def _write_bridge_entry(folder: str, box_id: str, stem: str, frames: int = 22):
    images = _make_images(frames, shade=0.35)
    video_lat, audio_lat = _make_latents(frames, fill=0.35)
    waveform = torch.zeros((2, timing.sample_at_frame(frames, RATE)), dtype=torch.float32)
    entry = {
        "box": box_id,
        "stem": stem,
        "frames": frames,
        "context_frames": 0,
        "played": frames,
        "carried_audio": False,
        "latent_width": SIZE,
        "latent_height": SIZE,
        "audio_sample_rate": RATE,
        "created": "2026-12-03T10:02:00",
        "video": {
            "file": stem + ".mp4",
            "frames": frames,
            "fps": 24,
            "width": SIZE,
            "height": SIZE,
            "color_space": "sRGB",
            "codec": "H.264",
        },
        "timeline": {"bridge": box_id},
    }
    media.write_segment_video(os.path.join(folder, entry["video"]["file"]), images, 24, 16, (waveform, RATE))
    store.save_first_frame(folder, entry, images[0])
    store.save_last_frame(folder, entry, images[-1])
    store.save_segment(folder, entry, video_lat, audio_lat, waveform)
    return entry


def _write_layer_entry(folder: str, layer_id: str, box_id: str, stem: str, frames: int = 22):
    images = _make_images(frames, shade=0.4)
    video_lat, audio_lat = _make_latents(frames, fill=0.4)
    waveform = torch.zeros((2, timing.sample_at_frame(frames, RATE)), dtype=torch.float32)
    entry = {
        "layer": layer_id,
        "box": box_id,
        "stem": stem,
        "frames": frames,
        "context_frames": 0,
        "played": frames,
        "latent_width": SIZE,
        "latent_height": SIZE,
        "audio_sample_rate": RATE,
        "created": "2026-12-03T10:03:00",
        "video": {
            "file": stem + ".mp4",
            "frames": frames,
            "fps": 24,
            "width": SIZE,
            "height": SIZE,
            "color_space": "sRGB",
            "codec": "H.264",
        },
        "timeline": {"layer": layer_id, "box": box_id},
    }
    media.write_segment_video(os.path.join(folder, entry["video"]["file"]), images, 24, 16, (waveform, RATE))
    store.save_first_frame(folder, entry, images[0])
    store.save_last_frame(folder, entry, images[-1])
    store.save_segment(folder, entry, video_lat, audio_lat, waveform)
    return entry


def _folder_snapshot(folder: str) -> list[str]:
    return sorted(os.listdir(folder))


class SaveTransactionAndFreeStemTests(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="h3c-save-tx-")
        self.folder = os.path.join(self.root, "seq")
        os.makedirs(self.folder, exist_ok=True)

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def test_free_stem_for_avoids_manifest_and_disk_collisions_across_prefixes(self):
        manifest = {
            "version": 1,
            "segments": [{"index": 1, "stem": "seg_0001"}],
            "bridges": [{"box": "b", "stem": "bridge@b"}],
            "layers": [{"layer": "l1", "stem": "layer@l1"}],
            "patches": [{"patch": "p1", "stem": "patch@p1"}],
            "replacements": [{"box": "b", "candidate": "c1", "stem": "replace@b-c1"}],
        }
        # Disk orphan for -2 suffix on bridge@b
        with open(os.path.join(self.folder, "bridge@b-2.mp4"), "wb") as f:
            f.write(b"orphan")

        self.assertEqual(store.free_stem_for(self.folder, manifest, "seg_0001"), "seg_0001-2")
        self.assertEqual(store.free_stem_for(self.folder, manifest, "bridge@b"), "bridge@b-3")
        self.assertEqual(store.free_stem_for(self.folder, manifest, "layer@l1"), "layer@l1-2")
        self.assertEqual(store.free_stem_for(self.folder, manifest, "patch@p1"), "patch@p1-2")
        self.assertEqual(store.free_stem_for(self.folder, manifest, "replace@b-c1"), "replace@b-c1-2")

    def test_save_transaction_rolls_back_archived_takes_and_new_stems_on_base_exception(self):
        entry = _write_native_segment(self.folder, "seg_0001", frames=22, box_id="a")
        manifest = {"version": 1, "name": "seq", "segments": [entry], "takes": []}
        store.write_manifest(self.folder, manifest)
        initial_files = _folder_snapshot(self.folder)
        initial_manifest = _snapshot_manifest(self.folder)

        import datetime as _dt

        with self.assertRaises(_InterruptBaseException):
            with store.SaveTransaction(self.folder, manifest) as tx:
                new_stem = tx.allocate_stem(1)
                self.assertEqual(new_stem, "seg_0001-2")
                with open(os.path.join(self.folder, new_stem + ".mp4"), "wb") as f:
                    f.write(b"new-mp4")
                staged = os.path.join(self.folder, ".tmp_stage.mp4")
                with open(staged, "wb") as f:
                    f.write(b"staged")
                tx.track_staged(staged)
                store.archive_from(self.folder, manifest, 1, _dt.datetime.now())
                raise _InterruptBaseException("interrupted before commit")

        self.assertEqual(_folder_snapshot(self.folder), initial_files)
        self.assertEqual(_snapshot_manifest(self.folder), initial_manifest)


class ExecuteSequenceModeDeferredArchivalTests(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="h3c-exec-seq-")
        self.folder = os.path.join(self.root, "seq")
        os.makedirs(self.folder, exist_ok=True)
        self.seg1 = _write_native_segment(self.folder, "seg_0001", frames=22, index=1, box_id="a")
        self.seg2 = _write_native_segment(self.folder, "seg_0002", frames=22, index=2, box_id="b", shade=0.3)
        manifest = {"version": 1, "name": "seq", "segments": [self.seg1, self.seg2], "takes": []}
        store.write_manifest(self.folder, manifest)
        self.initial_manifest = _snapshot_manifest(self.folder)
        self.initial_files = _folder_snapshot(self.folder)

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def _build_plan(self):
        seq = nodes.SequenceRef("seq", self.folder, 1, self.seg1, None, None)
        return nodes.SegmentPlan(seq, 0, 0, 22, (2, 2), None, None, preserve_following=False)

    def _run_execute(self):
        seg = self._build_plan()
        latent = _make_h3_latent_dict(22, fill=0.8)
        images = _make_images(22, shade=0.8)
        audio = _make_audio_dict(22)
        return nodes.H3C_SaveSegment.execute(seg, latent, 24.0, False, 16, images=images, audio=audio)

    def test_interrupt_in_write_video_keeps_prior_segments_and_cleans_new_stem(self):
        def _interrupt_video(folder, entry, *_a, **_k):
            with open(os.path.join(folder, entry["stem"] + ".mp4"), "wb") as f:
                f.write(b"partial")
            raise _MM.InterruptProcessingException("cancelled during encode")

        with (
            mock.patch.object(nodes, "_write_video", side_effect=_interrupt_video),
            mock.patch.object(store, "archive_from", wraps=store.archive_from) as arch_spy,
            mock.patch.object(nodes, "_notify", lambda _n: None),
            mock.patch("h3_continuity.timeline_api.service.authorize_sequence", lambda *a, **k: None),
        ):
            with self.assertRaises(_MM.InterruptProcessingException):
                self._run_execute()
            arch_spy.assert_not_called()

        self.assertEqual(_folder_snapshot(self.folder), self.initial_files)
        self.assertEqual(_snapshot_manifest(self.folder), self.initial_manifest)

    def test_oserror_in_save_segment_keeps_prior_segments_and_cleans_new_stem(self):
        with (
            mock.patch.object(store, "save_segment", side_effect=OSError("disk full")),
            mock.patch.object(store, "archive_from", wraps=store.archive_from) as arch_spy,
            mock.patch.object(nodes, "_notify", lambda _n: None),
            mock.patch("h3_continuity.timeline_api.service.authorize_sequence", lambda *a, **k: None),
        ):
            with self.assertRaises(OSError):
                self._run_execute()
            arch_spy.assert_not_called()

        self.assertEqual(_folder_snapshot(self.folder), self.initial_files)
        self.assertEqual(_snapshot_manifest(self.folder), self.initial_manifest)

    def test_oserror_during_archive_from_restores_partial_moves_and_cleans_new_stem(self):
        real_move_take = store.move_take
        calls = {"n": 0}

        def _fail_second_move(folder, stem_name, now):
            calls["n"] += 1
            if calls["n"] == 2:
                raise OSError("locked file on seg_0002")
            return real_move_take(folder, stem_name, now)

        with (
            mock.patch.object(store, "move_take", side_effect=_fail_second_move),
            mock.patch.object(nodes, "_notify", lambda _n: None),
            mock.patch("h3_continuity.timeline_api.service.authorize_sequence", lambda *a, **k: None),
        ):
            with self.assertRaises(OSError):
                self._run_execute()

        self.assertEqual(calls["n"], 2)
        self.assertEqual(_folder_snapshot(self.folder), self.initial_files)
        self.assertEqual(_snapshot_manifest(self.folder), self.initial_manifest)

    def test_base_exception_in_write_manifest_restores_archived_takes_and_cleans_new_stem(self):
        with (
            mock.patch.object(store, "write_manifest", side_effect=_InterruptBaseException("interrupt")),
            mock.patch.object(nodes, "_notify", lambda _n: None),
            mock.patch("h3_continuity.timeline_api.service.authorize_sequence", lambda *a, **k: None),
        ):
            with self.assertRaises(_InterruptBaseException):
                self._run_execute()

        self.assertEqual(_folder_snapshot(self.folder), self.initial_files)
        self.assertEqual(_snapshot_manifest(self.folder), self.initial_manifest)

    def test_sequence_mode_success_uses_free_stem_and_archives_prior_takes(self):
        with (
            mock.patch.object(nodes, "_notify", lambda _n: None),
            mock.patch("h3_continuity.timeline_api.service.authorize_sequence", lambda *a, **k: None),
        ):
            self._run_execute()

        saved = store.load_manifest(self.folder)
        self.assertEqual(len(saved["segments"]), 1)
        self.assertEqual(saved["segments"][0]["stem"], "seg_0001-2")
        self.assertTrue(os.path.isfile(os.path.join(self.folder, "seg_0001-2.mp4")))
        self.assertTrue(os.path.isfile(os.path.join(self.folder, "seg_0001-2.safetensors")))
        self.assertEqual(len(saved.get("takes", [])), 2)


class ExecuteTimelineModeDeferredArchivalTests(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="h3c-exec-tl-")
        self.folder = os.path.join(self.root, "seq")
        os.makedirs(self.folder, exist_ok=True)
        self.seg1 = _write_native_segment(self.folder, "seg_0001", frames=22, index=1, box_id="a")
        self.stale_bridge = _write_bridge_entry(self.folder, "b", "bridge@b", frames=22)
        manifest = {
            "version": 1,
            "name": "seq",
            "segments": [self.seg1],
            "bridges": [self.stale_bridge],
            "takes": [],
        }
        store.write_manifest(self.folder, manifest)
        self.initial_manifest = _snapshot_manifest(self.folder)
        self.initial_files = _folder_snapshot(self.folder)

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def _build_plan(self):
        seq = nodes.SequenceRef("seq", self.folder, 1, self.seg1, None, None)
        return nodes.SegmentPlan(
            seq,
            0,
            0,
            22,
            (2, 2),
            None,
            None,
            timeline={"box": "a", "played": 22, "splice": {}},
            box_order=["a"],
        )

    def _run_execute(self):
        seg = self._build_plan()
        latent = _make_h3_latent_dict(22, fill=0.8)
        images = _make_images(22, shade=0.8)
        audio = _make_audio_dict(22)
        return nodes.H3C_SaveSegment.execute(seg, latent, 24.0, False, 16, images=images, audio=audio)

    def test_interrupt_in_write_video_keeps_box_bridge_and_manifest_intact(self):
        with (
            mock.patch.object(nodes, "_write_video", side_effect=_MM.InterruptProcessingException("cancel")),
            mock.patch.object(store, "archive_box", wraps=store.archive_box) as arch_spy,
            mock.patch.object(bridges, "keep", wraps=bridges.keep) as keep_spy,
            mock.patch.object(nodes, "_notify", lambda _n: None),
            mock.patch("h3_continuity.timeline_api.service.authorize_sequence", lambda *a, **k: None),
        ):
            with self.assertRaises(_MM.InterruptProcessingException):
                self._run_execute()
            arch_spy.assert_not_called()
            keep_spy.assert_not_called()

        self.assertEqual(_folder_snapshot(self.folder), self.initial_files)
        self.assertEqual(_snapshot_manifest(self.folder), self.initial_manifest)

    def test_oserror_in_bridges_keep_restores_archived_box_and_cleans_new_stem(self):
        with (
            mock.patch.object(bridges, "keep", side_effect=OSError("bridge prune failed")),
            mock.patch.object(nodes, "_notify", lambda _n: None),
            mock.patch("h3_continuity.timeline_api.service.authorize_sequence", lambda *a, **k: None),
        ):
            with self.assertRaises(OSError):
                self._run_execute()

        self.assertEqual(_folder_snapshot(self.folder), self.initial_files)
        self.assertEqual(_snapshot_manifest(self.folder), self.initial_manifest)

    def test_base_exception_in_write_manifest_restores_box_and_bridge_and_cleans_new_stem(self):
        with (
            mock.patch.object(store, "write_manifest", side_effect=_InterruptBaseException("interrupt")),
            mock.patch.object(nodes, "_notify", lambda _n: None),
            mock.patch("h3_continuity.timeline_api.service.authorize_sequence", lambda *a, **k: None),
        ):
            with self.assertRaises(_InterruptBaseException):
                self._run_execute()

        self.assertEqual(_folder_snapshot(self.folder), self.initial_files)
        self.assertEqual(_snapshot_manifest(self.folder), self.initial_manifest)

    def test_timeline_mode_success_archives_box_and_pruned_bridge(self):
        with (
            mock.patch.object(nodes, "_notify", lambda _n: None),
            mock.patch("h3_continuity.timeline_api.service.authorize_sequence", lambda *a, **k: None),
        ):
            self._run_execute()

        saved = store.load_manifest(self.folder)
        self.assertEqual(saved["segments"][0]["stem"], "seg_0001-2")
        self.assertEqual(saved.get("bridges"), [])
        self.assertEqual(len(saved.get("takes", [])), 2)


class SaveBridgeDeferredArchivalTests(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="h3c-bridge-defer-")
        self.folder = os.path.join(self.root, "seq")
        os.makedirs(self.folder, exist_ok=True)
        self.seg1 = _write_native_segment(self.folder, "seg_0001", frames=22, index=1, box_id="a")
        self.seg2 = _write_native_segment(self.folder, "seg_0002", frames=22, index=2, box_id="b")
        self.earlier = _write_bridge_entry(self.folder, "b", "bridge@b", frames=22)
        self.stale = _write_bridge_entry(self.folder, "c", "bridge@c", frames=22)
        manifest = {
            "version": 1,
            "name": "seq",
            "segments": [self.seg1, self.seg2],
            "bridges": [self.earlier, self.stale],
            "takes": [],
        }
        store.write_manifest(self.folder, manifest)
        self.initial_manifest = _snapshot_manifest(self.folder)
        self.initial_files = _folder_snapshot(self.folder)

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def _run_save_bridge(self):
        seq = nodes.SequenceRef("seq", self.folder, 2, self.seg2, None, None)
        seg = nodes.SegmentPlan(
            seq,
            0,
            0,
            22,
            (2, 2),
            None,
            None,
            timeline={"bridge": "b", "played": 22, "splice": {"b": {"key": "k"}}},
            box_order=["a", "b"],
        )
        video, audio_lat = _make_latents(22, fill=0.7)
        waveform = torch.zeros((2, timing.sample_at_frame(22, RATE)), dtype=torch.float32)
        return nodes.H3C_SaveSegment.save_bridge(
            seg, video, audio_lat, 22, 24.0, 16, _make_images(22, shade=0.7), waveform, RATE, "", []
        )

    def test_interrupt_in_write_video_leaves_bridges_and_manifest_intact(self):
        with (
            mock.patch.object(nodes, "_write_video", side_effect=_MM.InterruptProcessingException("cancel")),
            mock.patch.object(bridges, "archive", wraps=bridges.archive) as arch_spy,
            mock.patch.object(nodes, "_notify", lambda _n: None),
            mock.patch("h3_continuity.timeline_api.service.authorize_sequence", lambda *a, **k: None),
        ):
            with self.assertRaises(_MM.InterruptProcessingException):
                self._run_save_bridge()
            arch_spy.assert_not_called()

        self.assertEqual(_folder_snapshot(self.folder), self.initial_files)
        self.assertEqual(_snapshot_manifest(self.folder), self.initial_manifest)

    def test_oserror_in_save_segment_leaves_bridges_and_manifest_intact(self):
        with (
            mock.patch.object(store, "save_segment", side_effect=OSError("disk full")),
            mock.patch.object(bridges, "archive", wraps=bridges.archive) as arch_spy,
            mock.patch.object(nodes, "_notify", lambda _n: None),
            mock.patch("h3_continuity.timeline_api.service.authorize_sequence", lambda *a, **k: None),
        ):
            with self.assertRaises(OSError):
                self._run_save_bridge()
            arch_spy.assert_not_called()

        self.assertEqual(_folder_snapshot(self.folder), self.initial_files)
        self.assertEqual(_snapshot_manifest(self.folder), self.initial_manifest)

    def test_oserror_in_bridges_keep_restores_earlier_bridge_and_cleans_new_stem(self):
        with (
            mock.patch.object(bridges, "keep", side_effect=OSError("prune failed")),
            mock.patch.object(nodes, "_notify", lambda _n: None),
            mock.patch("h3_continuity.timeline_api.service.authorize_sequence", lambda *a, **k: None),
        ):
            with self.assertRaises(OSError):
                self._run_save_bridge()

        self.assertEqual(_folder_snapshot(self.folder), self.initial_files)
        self.assertEqual(_snapshot_manifest(self.folder), self.initial_manifest)

    def test_interrupt_in_write_manifest_restores_bridges_and_cleans_new_stem(self):
        with (
            mock.patch.object(store, "write_manifest", side_effect=_InterruptBaseException("interrupt")),
            mock.patch.object(nodes, "_notify", lambda _n: None),
            mock.patch("h3_continuity.timeline_api.service.authorize_sequence", lambda *a, **k: None),
        ):
            with self.assertRaises(_InterruptBaseException):
                self._run_save_bridge()

        self.assertEqual(_folder_snapshot(self.folder), self.initial_files)
        self.assertEqual(_snapshot_manifest(self.folder), self.initial_manifest)

    def test_save_bridge_success_uses_free_stem_and_archives_earlier(self):
        with (
            mock.patch.object(nodes, "_notify", lambda _n: None),
            mock.patch("h3_continuity.timeline_api.service.authorize_sequence", lambda *a, **k: None),
        ):
            self._run_save_bridge()

        saved = store.load_manifest(self.folder)
        self.assertEqual(len(saved["bridges"]), 1)
        self.assertEqual(saved["bridges"][0]["stem"], "bridge@b-2")
        self.assertTrue(os.path.isfile(os.path.join(self.folder, "bridge@b-2.mp4")))
        self.assertTrue(os.path.isfile(os.path.join(self.folder, "bridge@b-2.safetensors")))
        self.assertEqual(len(saved.get("takes", [])), 2)


class SaveLayerDeferredArchivalTests(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="h3c-layer-defer-")
        self.folder = os.path.join(self.root, "seq")
        os.makedirs(self.folder, exist_ok=True)
        self.seg1 = _write_native_segment(self.folder, "seg_0001", frames=22, index=1, box_id="a")
        self.earlier = _write_layer_entry(self.folder, "l1", "a", "layer@l1", frames=22)
        self.stale = _write_layer_entry(self.folder, "l2", "a", "layer@l2", frames=22)
        manifest = {
            "version": 1,
            "name": "seq",
            "segments": [self.seg1],
            "layers": [self.earlier, self.stale],
            "takes": [],
        }
        store.write_manifest(self.folder, manifest)
        self.initial_manifest = _snapshot_manifest(self.folder)
        self.initial_files = _folder_snapshot(self.folder)

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def _run_save_layer(self):
        seq = nodes.SequenceRef("seq", self.folder, 1, self.seg1, None, None)
        seg = nodes.SegmentPlan(
            seq,
            0,
            0,
            22,
            (2, 2),
            None,
            None,
            timeline={"layer": "l1", "box": "a", "played": 22, "layer_ids": ["l1"]},
            box_order=["a"],
        )
        video, audio_lat = _make_latents(22, fill=0.7)
        waveform = torch.zeros((2, timing.sample_at_frame(22, RATE)), dtype=torch.float32)
        return nodes.H3C_SaveSegment.save_layer(
            seg, video, audio_lat, 22, 24.0, 16, _make_images(22, shade=0.7), waveform, RATE, "", []
        )

    def test_interrupt_in_write_video_leaves_layers_and_manifest_intact(self):
        with (
            mock.patch.object(nodes, "_write_video", side_effect=_MM.InterruptProcessingException("cancel")),
            mock.patch.object(layers, "archive", wraps=layers.archive) as arch_spy,
            mock.patch.object(nodes, "_notify", lambda _n: None),
            mock.patch("h3_continuity.timeline_api.service.authorize_sequence", lambda *a, **k: None),
        ):
            with self.assertRaises(_MM.InterruptProcessingException):
                self._run_save_layer()
            arch_spy.assert_not_called()

        self.assertEqual(_folder_snapshot(self.folder), self.initial_files)
        self.assertEqual(_snapshot_manifest(self.folder), self.initial_manifest)

    def test_oserror_in_save_segment_leaves_layers_and_manifest_intact(self):
        with (
            mock.patch.object(store, "save_segment", side_effect=OSError("disk full")),
            mock.patch.object(layers, "archive", wraps=layers.archive) as arch_spy,
            mock.patch.object(nodes, "_notify", lambda _n: None),
            mock.patch("h3_continuity.timeline_api.service.authorize_sequence", lambda *a, **k: None),
        ):
            with self.assertRaises(OSError):
                self._run_save_layer()
            arch_spy.assert_not_called()

        self.assertEqual(_folder_snapshot(self.folder), self.initial_files)
        self.assertEqual(_snapshot_manifest(self.folder), self.initial_manifest)

    def test_oserror_in_layers_keep_restores_earlier_layer_and_cleans_new_stem(self):
        with (
            mock.patch.object(layers, "keep", side_effect=OSError("prune failed")),
            mock.patch.object(nodes, "_notify", lambda _n: None),
            mock.patch("h3_continuity.timeline_api.service.authorize_sequence", lambda *a, **k: None),
        ):
            with self.assertRaises(OSError):
                self._run_save_layer()

        self.assertEqual(_folder_snapshot(self.folder), self.initial_files)
        self.assertEqual(_snapshot_manifest(self.folder), self.initial_manifest)

    def test_interrupt_in_write_manifest_restores_layers_and_cleans_new_stem(self):
        with (
            mock.patch.object(store, "write_manifest", side_effect=_InterruptBaseException("interrupt")),
            mock.patch.object(nodes, "_notify", lambda _n: None),
            mock.patch("h3_continuity.timeline_api.service.authorize_sequence", lambda *a, **k: None),
        ):
            with self.assertRaises(_InterruptBaseException):
                self._run_save_layer()

        self.assertEqual(_folder_snapshot(self.folder), self.initial_files)
        self.assertEqual(_snapshot_manifest(self.folder), self.initial_manifest)

    def test_save_layer_success_uses_free_stem_and_archives_earlier(self):
        with (
            mock.patch.object(nodes, "_notify", lambda _n: None),
            mock.patch("h3_continuity.timeline_api.service.authorize_sequence", lambda *a, **k: None),
        ):
            self._run_save_layer()

        saved = store.load_manifest(self.folder)
        self.assertEqual(len(saved["layers"]), 1)
        self.assertEqual(saved["layers"][0]["stem"], "layer@l1-2")
        self.assertTrue(os.path.isfile(os.path.join(self.folder, "layer@l1-2.mp4")))
        self.assertTrue(os.path.isfile(os.path.join(self.folder, "layer@l1-2.safetensors")))
        self.assertEqual(len(saved.get("takes", [])), 2)


class SavePatchDeferredArchivalTests(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="h3c-patch-defer-")
        self.folder = os.path.join(self.root, "seq")
        os.makedirs(self.folder, exist_ok=True)
        self.seg1 = _write_native_segment(self.folder, "seg_0001", frames=39, index=1, box_id="a")
        self.earlier = _write_patch_entry(
            self.folder, patch_id="p1", stem="patch@p1", box_id="a", base_take=self.seg1["created"], frames=22
        )
        manifest = {
            "version": 1,
            "name": "seq",
            "segments": [self.seg1],
            "patches": [self.earlier],
            "takes": [],
        }
        store.write_manifest(self.folder, manifest)
        self.initial_manifest = _snapshot_manifest(self.folder)
        self.initial_files = _folder_snapshot(self.folder)

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def _run_save_patch(self):
        seq = nodes.SequenceRef("seq", self.folder, 1, self.seg1, None, None)
        seg = nodes.SegmentPlan(
            seq,
            0,
            0,
            22,
            (2, 2),
            None,
            None,
            timeline={
                "patch": "p1",
                "box": "a",
                "base_take": self.seg1["created"],
                "played": 22,
                "defer_full_video": True,
            },
            box_order=["a"],
        )
        latent = _make_h3_latent_dict(22, fill=0.75)
        images = _make_images(22, shade=0.75)
        audio = _make_audio_dict(22)
        return nodes.H3C_SaveSegment.save_patch(
            self.folder, None, seg, latent, images, audio, 24.0, crf=16
        )

    def test_interrupt_in_write_video_leaves_prior_patch_and_manifest_intact(self):
        with (
            mock.patch.object(nodes, "_write_video", side_effect=_MM.InterruptProcessingException("cancel")),
            mock.patch.object(store, "move_take", wraps=store.move_take) as move_spy,
            mock.patch.object(nodes, "_notify", lambda _n: None),
            mock.patch("h3_continuity.timeline_api.service.authorize_sequence", lambda *a, **k: None),
        ):
            with self.assertRaises(_MM.InterruptProcessingException):
                self._run_save_patch()
            move_spy.assert_not_called()

        self.assertEqual(_folder_snapshot(self.folder), self.initial_files)
        self.assertEqual(_snapshot_manifest(self.folder), self.initial_manifest)

    def test_oserror_in_save_segment_leaves_prior_patch_and_manifest_intact(self):
        with (
            mock.patch.object(store, "save_segment", side_effect=OSError("disk full")),
            mock.patch.object(store, "move_take", wraps=store.move_take) as move_spy,
            mock.patch.object(nodes, "_notify", lambda _n: None),
            mock.patch("h3_continuity.timeline_api.service.authorize_sequence", lambda *a, **k: None),
        ):
            with self.assertRaises(OSError):
                self._run_save_patch()
            move_spy.assert_not_called()

        self.assertEqual(_folder_snapshot(self.folder), self.initial_files)
        self.assertEqual(_snapshot_manifest(self.folder), self.initial_manifest)

    def test_oserror_in_move_take_cleans_new_stem_and_keeps_prior_patch(self):
        with (
            mock.patch.object(store, "move_take", side_effect=OSError("locked")),
            mock.patch.object(nodes, "_notify", lambda _n: None),
            mock.patch("h3_continuity.timeline_api.service.authorize_sequence", lambda *a, **k: None),
        ):
            with self.assertRaises(OSError):
                self._run_save_patch()

        self.assertEqual(_folder_snapshot(self.folder), self.initial_files)
        self.assertEqual(_snapshot_manifest(self.folder), self.initial_manifest)

    def test_interrupt_in_write_manifest_restores_prior_patch_and_cleans_new_stem(self):
        with (
            mock.patch.object(store, "write_manifest", side_effect=_InterruptBaseException("interrupt")),
            mock.patch.object(nodes, "_notify", lambda _n: None),
            mock.patch("h3_continuity.timeline_api.service.authorize_sequence", lambda *a, **k: None),
        ):
            with self.assertRaises(_InterruptBaseException):
                self._run_save_patch()

        self.assertEqual(_folder_snapshot(self.folder), self.initial_files)
        self.assertEqual(_snapshot_manifest(self.folder), self.initial_manifest)

    def test_save_patch_success_uses_free_stem_and_archives_earlier(self):
        with (
            mock.patch.object(nodes, "_notify", lambda _n: None),
            mock.patch("h3_continuity.timeline_api.service.authorize_sequence", lambda *a, **k: None),
        ):
            self._run_save_patch()

        saved = store.load_manifest(self.folder)
        self.assertEqual(len(saved["patches"]), 1)
        self.assertEqual(saved["patches"][0]["stem"], "patch@p1-2")
        self.assertTrue(os.path.isfile(os.path.join(self.folder, "patch@p1-2.mp4")))
        self.assertTrue(os.path.isfile(os.path.join(self.folder, "patch@p1-2.safetensors")))
        self.assertEqual(len(saved.get("takes", [])), 1)


class SaveAudioOnlyPatchDeferredArchivalTests(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="h3c-apatch-defer-")
        self.folder = os.path.join(self.root, "seq")
        os.makedirs(self.folder, exist_ok=True)
        self.seg1 = _write_native_segment(self.folder, "seg_0001", frames=39, index=1, box_id="a")
        self.earlier = _write_patch_entry(
            self.folder, patch_id="ap1", stem="patch@ap1", box_id="a", base_take=self.seg1["created"], frames=39
        )
        manifest = {
            "version": 1,
            "name": "seq",
            "segments": [self.seg1],
            "patches": [self.earlier],
            "takes": [],
        }
        store.write_manifest(self.folder, manifest)
        self.initial_manifest = _snapshot_manifest(self.folder)
        self.initial_files = _folder_snapshot(self.folder)

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def _run_audio_only_patch(self):
        seq = nodes.SequenceRef("seq", self.folder, 1, self.seg1, None, None)
        seg = nodes.SegmentPlan(
            seq,
            0,
            0,
            39,
            (2, 2),
            None,
            None,
            timeline={
                "patch": "ap1",
                "box": "a",
                "audio_only": True,
                "base_take": self.seg1["created"],
                "in_frame": 5,
                "out_frame": 25,
                "defer_full_video": True,
            },
            box_order=["a"],
        )
        latent = _make_h3_latent_dict(39, fill=0.65)
        audio = _make_audio_dict(39)
        return nodes.H3C_SaveSegment.save_patch(
            self.folder, None, seg, latent, None, audio, 24.0, crf=16
        )

    def test_interrupt_in_stream_copy_leaves_prior_patch_and_cleans_staged_mp4(self):
        with (
            mock.patch.object(
                media, "stream_copy_video_with_audio", side_effect=_MM.InterruptProcessingException("cancel")
            ),
            mock.patch.object(store, "move_take", wraps=store.move_take) as move_spy,
            mock.patch.object(nodes, "_notify", lambda _n: None),
            mock.patch("h3_continuity.timeline_api.service.authorize_sequence", lambda *a, **k: None),
        ):
            with self.assertRaises(_MM.InterruptProcessingException):
                self._run_audio_only_patch()
            move_spy.assert_not_called()

        self.assertEqual(_folder_snapshot(self.folder), self.initial_files)
        self.assertEqual(_snapshot_manifest(self.folder), self.initial_manifest)

    def test_oserror_in_save_segment_leaves_prior_patch_and_cleans_new_stem(self):
        with (
            mock.patch.object(store, "save_segment", side_effect=OSError("disk full")),
            mock.patch.object(store, "move_take", wraps=store.move_take) as move_spy,
            mock.patch.object(nodes, "_notify", lambda _n: None),
            mock.patch("h3_continuity.timeline_api.service.authorize_sequence", lambda *a, **k: None),
        ):
            with self.assertRaises(OSError):
                self._run_audio_only_patch()
            move_spy.assert_not_called()

        self.assertEqual(_folder_snapshot(self.folder), self.initial_files)
        self.assertEqual(_snapshot_manifest(self.folder), self.initial_manifest)

    def test_oserror_in_move_take_cleans_new_stem_and_keeps_prior_patch(self):
        with (
            mock.patch.object(store, "move_take", side_effect=OSError("locked")),
            mock.patch.object(nodes, "_notify", lambda _n: None),
            mock.patch("h3_continuity.timeline_api.service.authorize_sequence", lambda *a, **k: None),
        ):
            with self.assertRaises(OSError):
                self._run_audio_only_patch()

        self.assertEqual(_folder_snapshot(self.folder), self.initial_files)
        self.assertEqual(_snapshot_manifest(self.folder), self.initial_manifest)

    def test_interrupt_in_write_manifest_restores_prior_patch_and_cleans_new_stem(self):
        with (
            mock.patch.object(store, "write_manifest", side_effect=_InterruptBaseException("interrupt")),
            mock.patch.object(nodes, "_notify", lambda _n: None),
            mock.patch("h3_continuity.timeline_api.service.authorize_sequence", lambda *a, **k: None),
        ):
            with self.assertRaises(_InterruptBaseException):
                self._run_audio_only_patch()

        self.assertEqual(_folder_snapshot(self.folder), self.initial_files)
        self.assertEqual(_snapshot_manifest(self.folder), self.initial_manifest)

    def test_audio_only_patch_success_uses_free_stem_and_archives_earlier(self):
        with (
            mock.patch.object(nodes, "_notify", lambda _n: None),
            mock.patch("h3_continuity.timeline_api.service.authorize_sequence", lambda *a, **k: None),
        ):
            self._run_audio_only_patch()

        saved = store.load_manifest(self.folder)
        self.assertEqual(len(saved["patches"]), 1)
        self.assertEqual(saved["patches"][0]["stem"], "patch@ap1-2")
        self.assertTrue(os.path.isfile(os.path.join(self.folder, "patch@ap1-2.mp4")))
        self.assertTrue(os.path.isfile(os.path.join(self.folder, "patch@ap1-2.safetensors")))
        self.assertEqual(len(saved.get("takes", [])), 1)


class SaveReplacementDeferredArchivalTests(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="h3c-repl-defer-")
        self.folder = os.path.join(self.root, "seq")
        os.makedirs(self.folder, exist_ok=True)
        self.seg1 = _write_native_segment(self.folder, "seg_0001", frames=22, index=1, box_id="a")
        self.seg2 = _write_native_segment(self.folder, "seg_0002", frames=22, index=2, box_id="b")
        manifest = {"version": 1, "name": "seq", "segments": [self.seg1, self.seg2], "takes": []}
        store.write_manifest(self.folder, manifest)
        self.initial_manifest = _snapshot_manifest(self.folder)
        self.initial_files = _folder_snapshot(self.folder)

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def _run_save_replacement(self):
        seq = nodes.SequenceRef("seq", self.folder, 2, self.seg2, None, None)
        seg = nodes.SegmentPlan(
            seq,
            0,
            0,
            22,
            (2, 2),
            None,
            None,
            timeline={
                "replacement": "b",
                "seed": 42,
                "region": "reg-1",
                "left": 6,
                "right": 6,
                "played": 12,
            },
            box_order=["a", "b"],
        )
        video, audio_lat = _make_latents(22, fill=0.6)
        waveform = torch.zeros((2, timing.sample_at_frame(22, RATE)), dtype=torch.float32)
        return nodes.H3C_SaveSegment.save_replacement(
            seg, video, audio_lat, 22, 24.0, 16, _make_images(22, shade=0.6), waveform, RATE, "", []
        )

    def test_interrupt_in_write_video_removes_candidate_files_and_keeps_manifest(self):
        def _interrupt_video(folder, entry, *_a, **_k):
            with open(os.path.join(folder, entry["stem"] + ".mp4"), "wb") as f:
                f.write(b"partial")
            raise _MM.InterruptProcessingException("cancel")

        with (
            mock.patch.object(nodes, "_write_video", side_effect=_interrupt_video),
            mock.patch.object(nodes, "_notify", lambda _n: None),
            mock.patch("h3_continuity.timeline_api.service.authorize_sequence", lambda *a, **k: None),
        ):
            with self.assertRaises(_MM.InterruptProcessingException):
                self._run_save_replacement()

        self.assertEqual(_folder_snapshot(self.folder), self.initial_files)
        self.assertEqual(_snapshot_manifest(self.folder), self.initial_manifest)

    def test_oserror_in_save_segment_removes_candidate_files_and_keeps_manifest(self):
        with (
            mock.patch.object(store, "save_segment", side_effect=OSError("disk full")),
            mock.patch.object(nodes, "_notify", lambda _n: None),
            mock.patch("h3_continuity.timeline_api.service.authorize_sequence", lambda *a, **k: None),
        ):
            with self.assertRaises(OSError):
                self._run_save_replacement()

        self.assertEqual(_folder_snapshot(self.folder), self.initial_files)
        self.assertEqual(_snapshot_manifest(self.folder), self.initial_manifest)

    def test_base_exception_in_write_manifest_removes_candidate_files_and_keeps_manifest(self):
        with (
            mock.patch.object(nodes, "write_previews", return_value=""),
            mock.patch.object(store, "write_manifest", side_effect=_InterruptBaseException("interrupt")),
            mock.patch.object(nodes, "_notify", lambda _n: None),
            mock.patch("h3_continuity.timeline_api.service.authorize_sequence", lambda *a, **k: None),
        ):
            with self.assertRaises(_InterruptBaseException):
                self._run_save_replacement()

        self.assertEqual(_folder_snapshot(self.folder), self.initial_files)
        self.assertEqual(_snapshot_manifest(self.folder), self.initial_manifest)

    def test_save_replacement_success_persists_candidate(self):
        with (
            mock.patch.object(nodes, "write_previews", return_value=""),
            mock.patch.object(nodes, "_notify", lambda _n: None),
            mock.patch("h3_continuity.timeline_api.service.authorize_sequence", lambda *a, **k: None),
        ):
            self._run_save_replacement()

        saved = store.load_manifest(self.folder)
        self.assertEqual(len(saved.get("replacements", [])), 1)
        cand_stem = saved["replacements"][0]["stem"]
        self.assertTrue(cand_stem.startswith("replace@b-"))
        self.assertTrue(os.path.isfile(os.path.join(self.folder, cand_stem + ".mp4")))
        self.assertTrue(os.path.isfile(os.path.join(self.folder, cand_stem + ".safetensors")))


class RegenerationCommitBaseExceptionRollbackTests(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="h3c-regen-commit-")
        self.folder = os.path.join(self.root, "seq")
        os.makedirs(self.folder, exist_ok=True)
        self.seg1 = _write_native_segment(self.folder, "seg_0001", frames=22, index=1, box_id="a")
        self.seg2 = _write_native_segment(self.folder, "seg_0002", frames=22, index=2, box_id="b")
        manifest = {"version": 1, "name": "seq", "segments": [self.seg1, self.seg2], "takes": []}
        store.write_manifest(self.folder, manifest)
        self.initial_manifest = _snapshot_manifest(self.folder)
        self.initial_files = _folder_snapshot(self.folder)

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def test_base_exception_in_write_manifest_rolls_back_moved_takes(self):
        import datetime as _dt

        doc = document([box("a", 22, "clip a"), box("b", 22, "clip b")])
        new_entry = {**self.seg1, "stem": "seg_0001-2", "created": "2026-12-03T11:00:00"}
        recovery = {
            "timeline": doc,
            "settings": {},
            "box": "a",
            "receipt": "rcpt",
        }
        fake_validation = {
            "affected": [{"id": "b", "number": 2}],
            "bridges": [],
        }

        with (
            mock.patch.object(regeneration, "validate", return_value=fake_validation),
            mock.patch.object(store, "write_manifest", side_effect=_InterruptBaseException("interrupt")),
        ):
            with self.assertRaises(_InterruptBaseException):
                regeneration.commit(self.folder, new_entry, recovery, _dt.datetime.now())

        self.assertEqual(_folder_snapshot(self.folder), self.initial_files)
        self.assertEqual(_snapshot_manifest(self.folder), self.initial_manifest)

    def test_post_commit_base_exception_in_flush_held_does_not_rollback_regeneration(self):
        import datetime as _dt

        doc = document([box("a", 22, "clip a"), box("b", 22, "clip b")])
        new_entry = _write_native_segment(
            self.folder, "seg_0001-2", frames=22, index=1, box_id="a", created="2026-12-03T11:00:00"
        )
        recovery = {
            "timeline": doc,
            "settings": {},
            "box": "a",
            "receipt": "rcpt",
        }
        fake_validation = {
            "affected": [{"id": "b", "number": 2}],
            "bridges": [],
        }

        with (
            mock.patch.object(regeneration, "validate", return_value=fake_validation),
            mock.patch.object(store, "flush_held", side_effect=_InterruptBaseException("interrupt in flush")),
        ):
            with self.assertRaises(_InterruptBaseException):
                regeneration.commit(self.folder, new_entry, recovery, _dt.datetime.now())

        saved = store.load_manifest(self.folder)
        self.assertEqual([seg["stem"] for seg in saved["segments"]], ["seg_0001-2"])
        self.assertTrue(os.path.isfile(os.path.join(self.folder, "seg_0001-2.mp4")))
        self.assertTrue(os.path.isfile(os.path.join(self.folder, "seg_0001-2.safetensors")))
        self.assertFalse(os.path.exists(os.path.join(self.folder, "seg_0001.mp4")))
        self.assertEqual(len(saved.get("takes", [])), 2)

    def test_execute_regeneration_post_commit_base_exception_in_flush_held_keeps_live_take(self):
        doc = document([box("a", 22, "clip a"), box("b", 22, "clip b")])
        recovery = {
            "timeline": doc,
            "settings": {},
            "box": "a",
            "receipt": "rcpt",
        }
        fake_validation = {
            "affected": [{"id": "b", "number": 2}],
            "bridges": [],
        }
        seq_ref = nodes.SequenceRef("seq", self.folder, 1, None, None, None)
        plan = nodes.SegmentPlan(
            seq_ref,
            0,
            0,
            22,
            (2, 2),
            None,
            None,
            box_order=["a", "b"],
            timeline={"box": "a", "seed": 99},
            regeneration=recovery,
        )
        v_lat, a_lat = _make_latents(22, fill=0.7)

        with (
            mock.patch.object(latents, "split_h3_latent", return_value=(v_lat, a_lat)),
            mock.patch.object(regeneration, "validate", return_value=fake_validation),
            mock.patch.object(nodes, "_notify", lambda _n: None),
            mock.patch("h3_continuity.timeline_api.service.authorize_sequence", lambda *a, **k: None),
            mock.patch.object(store, "flush_held", side_effect=_InterruptBaseException("interrupt in flush")),
        ):
            with self.assertRaises(_InterruptBaseException):
                nodes.H3C_SaveSegment.execute(
                    plan,
                    {},
                    24.0,
                    False,
                    16,
                    images=_make_images(22, shade=0.6),
                    audio=None,
                )

        saved = store.load_manifest(self.folder)
        self.assertEqual([seg["stem"] for seg in saved["segments"]], ["seg_0001-2"])
        self.assertTrue(os.path.isfile(os.path.join(self.folder, "seg_0001-2.mp4")))
        self.assertTrue(os.path.isfile(os.path.join(self.folder, "seg_0001-2.safetensors")))
        self.assertFalse(os.path.exists(os.path.join(self.folder, "seg_0001.mp4")))


class ReviewRegressionTests(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="h3c-review-reg-")
        self.folder = os.path.join(self.root, "seq")
        os.makedirs(self.folder, exist_ok=True)

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def test_bridge_take_promotion_archives_active_free_stem_bridge_without_orphaning(self):
        from h3_continuity import takes

        seg_a = _write_native_segment(self.folder, "seg_0001", frames=22, index=1, box_id="a")
        seg_b = _write_native_segment(self.folder, "seg_0002", frames=22, index=2, box_id="b")
        manifest = {"version": 1, "name": "seq", "segments": [seg_a, seg_b], "bridges": [], "takes": []}
        store.write_manifest(self.folder, manifest)

        def _save_bridge(seed):
            seq_ref = nodes.SequenceRef("seq", self.folder, 2, None, None, None)
            plan = nodes.SegmentPlan(
                seq_ref,
                0,
                0,
                22,
                (4, 4),
                None,
                None,
                box_order=["a", "b"],
                timeline={"bridge": "b", "box": "b", "seed": seed, "played": 22, "splice": {"b": "k1"}},
            )
            v_lat, a_lat = _make_latents(22, fill=0.1 * seed)
            with (
                mock.patch.object(nodes, "_notify", lambda _n: None),
                mock.patch("h3_continuity.timeline_api.service.authorize_sequence", lambda *a, **k: None),
            ):
                nodes.H3C_SaveSegment.save_bridge(
                    plan,
                    v_lat,
                    a_lat,
                    22,
                    24.0,
                    16,
                    _make_images(22, shade=0.1 * seed),
                    None,
                    48000,
                    f"bridge seed {seed}",
                    [],
                )

        _save_bridge(1)
        _save_bridge(2)

        after_second = store.load_manifest(self.folder)
        self.assertEqual([b["stem"] for b in after_second["bridges"]], ["bridge@b-2"])
        self.assertEqual(len(after_second["takes"]), 1)
        take1_folder = after_second["takes"][0]["folder"]
        self.assertTrue(take1_folder.startswith("takes/bridge@b_"))

        saved_list = takes.saved_takes(self.folder)
        take1 = next(item for item in saved_list if item["folder"] == take1_folder)
        seq_stub = SimpleNamespace(
            folder=self.folder,
            manifest=after_second,
            in_use=lambda kind, bid: (
                next((item for item in after_second.get("bridges", []) if item.get("box") == bid), None)
                if kind == "bridge"
                else None
            ),
            reload=lambda **kw: None,
        )

        takes._put_back(seq_stub, "bridge", "b", take1)

        after_promote = store.load_manifest(self.folder)
        self.assertEqual([b["stem"] for b in after_promote["bridges"]], ["bridge@b"])
        self.assertEqual(after_promote["bridges"][0]["timeline"]["seed"], 1)
        self.assertTrue(os.path.isfile(os.path.join(self.folder, "bridge@b.mp4")))
        self.assertTrue(os.path.isfile(os.path.join(self.folder, "bridge@b.safetensors")))
        # Prior active bridge@b-2 must be archived in takes/ and NOT orphaned in the root folder.
        self.assertFalse(os.path.exists(os.path.join(self.folder, "bridge@b-2.mp4")))
        self.assertFalse(os.path.exists(os.path.join(self.folder, "bridge@b-2.safetensors")))
        self.assertEqual(len(after_promote["takes"]), 1)
        self.assertEqual(after_promote["takes"][0]["bridge"], "b")
        take2_folder = after_promote["takes"][0]["folder"]
        self.assertTrue(take2_folder.startswith("takes/bridge@b-2_"))
        self.assertTrue(os.path.isfile(os.path.join(self.folder, take2_folder, "bridge@b-2.mp4")))
        self.assertTrue(os.path.isfile(os.path.join(self.folder, take2_folder, "bridge@b-2.safetensors")))

    def test_save_transaction_post_commit_base_exception_in_flush_held_keeps_committed_take(self):
        import datetime as _dt

        seg1 = _write_native_segment(self.folder, "seg_0001", frames=22, index=1, box_id="a")
        manifest = {"version": 1, "name": "seq", "segments": [seg1], "takes": []}
        store.write_manifest(self.folder, manifest)

        with mock.patch.object(store, "flush_held", side_effect=_InterruptBaseException("interrupt in flush")):
            with self.assertRaises(_InterruptBaseException):
                with store.SaveTransaction(self.folder, manifest) as tx:
                    new_stem = tx.allocate_stem(1)
                    self.assertEqual(new_stem, "seg_0001-2")
                    new_entry = _write_native_segment(self.folder, new_stem, frames=22, index=1, box_id="a")
                    store.archive_box(self.folder, manifest, "a", _dt.datetime.now())
                    manifest["segments"].append(new_entry)
                    tx.commit(manifest)

        saved = store.load_manifest(self.folder)
        self.assertEqual([seg["stem"] for seg in saved["segments"]], ["seg_0001-2"])
        self.assertTrue(os.path.isfile(os.path.join(self.folder, "seg_0001-2.mp4")))
        self.assertTrue(os.path.isfile(os.path.join(self.folder, "seg_0001-2.safetensors")))
        self.assertFalse(os.path.exists(os.path.join(self.folder, "seg_0001.mp4")))
        self.assertEqual(len(saved.get("takes", [])), 1)

    def test_free_stem_for_confinement_and_case_insensitive_collisions_and_bool_rejection(self):
        manifest = {
            "version": 1,
            "name": "seq",
            "segments": [{"index": 1, "stem": "Bridge@B"}],
            "takes": [],
        }
        for bad in ("", ".", "..", ".hidden", "a/b", "a\\b", "a\x00b", None, 123):
            with self.assertRaises(ValueError):
                store.free_stem_for(self.folder, manifest, bad)

        tx = store.SaveTransaction(self.folder, manifest)
        for bad_bool in (True, False):
            with self.assertRaises(ValueError):
                tx.allocate_stem(bad_bool)

        # Manifest case-insensitive collision: Bridge@B blocks bridge@b -> bridge@b-2
        self.assertEqual(store.free_stem_for(self.folder, manifest, "bridge@b"), "bridge@b-2")

        # Disk case-insensitive collision: BRIDGE@B-2.mp4 blocks bridge@b-2 -> bridge@b-3
        with open(os.path.join(self.folder, "BRIDGE@B-2.mp4"), "wb") as f:
            f.write(b"x")
        self.assertEqual(store.free_stem_for(self.folder, manifest, "bridge@b"), "bridge@b-3")

        # extra_used case-insensitive collision: BRIDGE@B-3 blocks bridge@b-3 -> bridge@b-4
        self.assertEqual(
            store.free_stem_for(self.folder, manifest, "bridge@b", extra_used=("BRIDGE@B-3",)),
            "bridge@b-4",
        )

    def test_restore_takes_continues_after_per_file_oserror_and_uses_replace_with_retry(self):
        take_rel = "takes/seg_0001_20261203-120000"
        take_dir = os.path.join(self.folder, take_rel)
        os.makedirs(take_dir, exist_ok=True)
        for fname in ("seg_0001.mp4", "seg_0001.safetensors", "seg_0001_first.png"):
            with open(os.path.join(take_dir, fname), "wb") as f:
                f.write(b"data")

        real_replace = store._replace_with_retry
        calls = []

        def _flaky_replace(src, dst):
            calls.append((os.path.basename(src), os.path.basename(dst)))
            if os.path.basename(src) == "seg_0001.mp4":
                raise OSError("locked by viewer")
            return real_replace(src, dst)

        with mock.patch.object(store, "_replace_with_retry", side_effect=_flaky_replace):
            store.restore_takes(self.folder, [take_rel])

        self.assertEqual(len(calls), 3)
        # The locked file remains in take_dir, while the other two were restored to root.
        self.assertTrue(os.path.isfile(os.path.join(take_dir, "seg_0001.mp4")))
        self.assertTrue(os.path.isfile(os.path.join(self.folder, "seg_0001.safetensors")))
        self.assertTrue(os.path.isfile(os.path.join(self.folder, "seg_0001_first.png")))


if __name__ == "__main__":
    unittest.main()
