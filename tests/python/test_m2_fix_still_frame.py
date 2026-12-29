"""Milestone 2 Task 6 tests: Clip frame extraction (`/h3c/patches/extract-frame`),
`stills.extract_clip_frame` (native, archived `box.source_take`, 48/72fps mapping, bounds & traversal
rejection), `stills.prepare` `patch_frame` target pinning `<Picture 1>` on `H3C_MiniMaxH3ImageStill`
and unsized auto `still_image` subgraphs, and `stills.result` compatibility."""

import asyncio
import hashlib
import io
import json
import os
import re
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np
import torch
from PIL import Image

from tests.continuity_support import enable_comfy_cpu

enable_comfy_cpu()

import folder_paths  # noqa: E402
import nodes as comfy_nodes  # noqa: E402
from h3_continuity import (  # noqa: E402
    media,
    minimax_image_nodes as minimax_image,
    nodes as continuity_nodes,
    patches,
    routes,
    stills,
    store,
    timeline as rules,
)
from tests.python.helpers import box, document  # noqa: E402
from tests.python.test_minimax_image_still import ARGS as MINIMAX_ARGS, FILES as MINIMAX_FILES  # noqa: E402
from tests.python.test_ph3_image_recipe import recipe as minimax_recipe  # noqa: E402
from tests.python.test_still_workflow import CLASSES as WORKFLOW_CLASSES, at as wf_at, recipe as auto_recipe, workflow as auto_workflow  # noqa: E402


def _make_distinct_video(path: str, frame_count: int, fps: int, size=(320, 180), special=None):
    """Write a PyAV MP4 where default frames are green and `special` maps frame index -> (r, g, b)."""
    w, h = size
    special = special or {}
    frames = np.zeros((frame_count, h, w, 3), dtype=np.float32)
    frames[..., 0] = 30.0 / 255.0
    frames[..., 1] = 200.0 / 255.0
    frames[..., 2] = 30.0 / 255.0
    for idx, (r, g, b) in special.items():
        if 0 <= idx < frame_count:
            frames[idx, ..., 0] = r / 255.0
            frames[idx, ..., 1] = g / 255.0
            frames[idx, ..., 2] = b / 255.0
    os.makedirs(os.path.dirname(path), exist_ok=True)
    enc_w, enc_h = media.write_segment_video(path, torch.from_numpy(frames), fps, crf=12)
    return enc_w, enc_h


def _make_png_bytes(size=(1280, 720), rgb=(180, 90, 45)) -> bytes:
    w, h = size
    arr = np.zeros((h, w, 3), dtype=np.uint8)
    arr[..., 0], arr[..., 1], arr[..., 2] = rgb
    buf = io.BytesIO()
    Image.fromarray(arr, mode="RGB").save(buf, format="PNG")
    return buf.getvalue()


def _fake_request(payload, *, raw_error=False):
    class _Req:
        async def json(self):
            if raw_error:
                raise ValueError("not json")
            return payload

    return _Req()


class M2FixStillFrameTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="h3c-m2-fix-still-")
        self.seq_root = os.path.join(self.tmp, "sequences")
        self.input_dir = os.path.join(self.tmp, "input")
        self.output_dir = os.path.join(self.tmp, "output")
        self.temp_dir = os.path.join(self.tmp, "temp")
        for d in (self.seq_root, self.input_dir, self.output_dir, self.temp_dir):
            os.makedirs(d, exist_ok=True)
        self.seq_name = "seq_fix"
        self.folder = os.path.join(self.seq_root, self.seq_name)
        os.makedirs(self.folder, exist_ok=True)
        self._patches = [
            mock.patch.object(continuity_nodes, "sequences_root", return_value=self.seq_root),
            mock.patch.object(folder_paths, "get_input_directory", return_value=self.input_dir),
            mock.patch.object(folder_paths, "get_output_directory", return_value=self.output_dir),
            mock.patch.object(folder_paths, "get_temp_directory", return_value=self.temp_dir),
            mock.patch("folder_paths.get_filename_list", lambda folder: list(MINIMAX_FILES.get(folder, []))),
        ]
        for p in self._patches:
            p.start()

    def tearDown(self):
        for p in reversed(self._patches):
            p.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    # ------------------------------------------------------------------
    # 1. stills.extract_clip_frame: native, 48/72fps, archived source_take, errors
    # ------------------------------------------------------------------
    def test_extract_clip_frame_reads_native_and_source_take_and_maps_48fps(self):
        # 1a. 48fps native clip: 22 frames at 24fps == 44 video frames at 48fps.
        #     Extracting 24fps frame k=10 must read video frame window_at_fps(10, 1, 48)[0] == 20.
        self.assertEqual(media.window_at_fps(10, 1, 48)[0], 20)
        w, h = _make_distinct_video(
            os.path.join(self.folder, "seg_0001.mp4"),
            frame_count=44,
            fps=48,
            size=(320, 180),
            special={10: (30, 30, 230), 20: (230, 30, 30)},
        )
        t_active = "2026-11-30T02:00:00"
        seg_native = {
            "index": 1,
            "stem": "seg_0001",
            "frames": 22,
            "played": 22,
            "context_frames": 0,
            "created": t_active,
            "video": {"file": "seg_0001.mp4", "width": w, "height": h, "fps": 48, "frames": 44},
            "timeline": {"box": "b1"},
        }

        # 1b. 72fps native clip on second box: k=5 -> video frame 15.
        self.assertEqual(media.window_at_fps(5, 1, 72)[0], 15)
        w72, h72 = _make_distinct_video(
            os.path.join(self.folder, "seg_0002.mp4"),
            frame_count=66,
            fps=72,
            size=(256, 144),
            special={5: (20, 20, 220), 15: (235, 220, 25)},
        )
        seg_72 = {
            "index": 2,
            "stem": "seg_0002",
            "frames": 22,
            "played": 22,
            "context_frames": 0,
            "created": "2026-11-30T02:01:00",
            "video": {"file": "seg_0002.mp4", "width": w72, "height": h72, "fps": 72, "frames": 66},
            "timeline": {"box": "b2"},
        }

        # 1c. Archived take in takes/ referenced by split right-half box.source_take.
        t_archived = "2026-11-30T01:00:01"
        take_dir = os.path.join(self.folder, "takes", "seg_0001_20261130-010001")
        os.makedirs(take_dir, exist_ok=True)
        wa, ha = _make_distinct_video(
            os.path.join(take_dir, "seg_0001.mp4"),
            frame_count=124,
            fps=24,
            size=(320, 180),
            special={80: (220, 30, 220)},
        )
        archived_entry = {
            "index": 1,
            "stem": "seg_0001",
            "frames": 124,
            "played": 124,
            "context_frames": 0,
            "created": t_archived,
            "video": {"file": "seg_0001.mp4", "width": wa, "height": ha, "fps": 24, "frames": 124},
            "timeline": {"box": "b1"},
        }
        store.save_segment(
            take_dir,
            archived_entry,
            torch.zeros(1, 24, 2, 2, 2),
            torch.zeros(1, 16, 4),
            None,
        )

        store.write_manifest(
            self.folder,
            {
                "version": 1,
                "name": self.seq_name,
                "segments": [seg_native, seg_72],
                "takes": [{"index": 1, "archived": t_archived, "folder": "takes/seg_0001_20261130-010001"}],
            },
        )

        tl = json.dumps(
            document(
                [
                    box("b1", 22, "Clip 1.", cut=True),
                    box("b2", 22, "Clip 2.", cut=True),
                    box(
                        "b1_r",
                        124,
                        "Split right half.",
                        cut=True,
                        trim_in=60,
                        trim_out=124,
                        source_take=t_archived,
                        source_box="b1",
                    ),
                    box(
                        "b1_active_ref",
                        22,
                        "Split half pointing at active manifest take.",
                        cut=True,
                        source_take=t_active,
                        source_box="b1",
                    ),
                    box(
                        "b_missing_take",
                        124,
                        "Broken source take.",
                        cut=True,
                        source_take="2099-01-01T00:00:00",
                    ),
                ],
                requires=[patches.FEATURE],
            )
        )

        # Extract 24fps frame 10 from 48fps native clip -> must decode video frame 20 (bright red)
        res = stills.extract_clip_frame({"name": self.seq_name, "timeline": tl, "box": "b1", "frame": 10})
        self.assertTrue(res.get("ok"), res)
        self.assertEqual(res["frame"], 10)
        self.assertEqual((res["width"], res["height"]), (320, 180))
        file_desc = res["file"]
        self.assertEqual(file_desc["subfolder"], "h3_previews")
        self.assertEqual(file_desc["type"], "output")
        self.assertRegex(file_desc["filename"], r"^import_[a-f0-9]{64}\.png$")
        png_path = Path(self.output_dir) / "h3_previews" / file_desc["filename"]
        self.assertTrue(png_path.is_file())
        self.assertEqual(file_desc["filename"], f"import_{hashlib.sha256(png_path.read_bytes()).hexdigest()}.png")
        with Image.open(png_path) as img:
            self.assertEqual(img.size, (320, 180))
            arr = np.asarray(img.convert("RGB"), dtype=np.float32)
        self.assertGreater(float(arr[..., 0].mean()), 190.0)
        self.assertLess(float(arr[..., 1].mean()), 60.0)
        self.assertLess(float(arr[..., 2].mean()), 60.0)

        # Extract 24fps frame 5 from 72fps native clip -> must decode video frame 15 (yellow)
        res72 = stills.extract_clip_frame({"name": self.seq_name, "timeline": tl, "box": "b2", "frame": 5})
        self.assertTrue(res72.get("ok"), res72)
        self.assertEqual(res72["frame"], 5)
        self.assertEqual((res72["width"], res72["height"]), (256, 144))
        with Image.open(Path(self.output_dir) / "h3_previews" / res72["file"]["filename"]) as img:
            arr72 = np.asarray(img.convert("RGB"), dtype=np.float32)
        self.assertGreater(float(arr72[..., 0].mean()), 190.0)
        self.assertGreater(float(arr72[..., 1].mean()), 180.0)
        self.assertLess(float(arr72[..., 2].mean()), 60.0)

        # Extract frame 80 from split right-half resolving archived box.source_take in takes/ (magenta)
        res_split = stills.extract_clip_frame({"name": self.seq_name, "timeline": tl, "box": "b1_r", "frame": 80})
        self.assertTrue(res_split.get("ok"), res_split)
        self.assertEqual(res_split["frame"], 80)
        self.assertEqual((res_split["width"], res_split["height"]), (320, 180))
        with Image.open(Path(self.output_dir) / "h3_previews" / res_split["file"]["filename"]) as img:
            arr_split = np.asarray(img.convert("RGB"), dtype=np.float32)
        self.assertGreater(float(arr_split[..., 0].mean()), 185.0)
        self.assertLess(float(arr_split[..., 1].mean()), 60.0)
        self.assertGreater(float(arr_split[..., 2].mean()), 185.0)

        # Extract frame 10 from split box whose source_take is still active in manifest["segments"] (48fps -> frame 20 red)
        res_active_st = stills.extract_clip_frame({"name": self.seq_name, "timeline": tl, "box": "b1_active_ref", "frame": 10})
        self.assertTrue(res_active_st.get("ok"), res_active_st)
        self.assertEqual(res_active_st["file"], res["file"])

        # Missing pinned source_take must fail (never fall back to another clip's segment)
        res_missing_take = stills.extract_clip_frame(
            {"name": self.seq_name, "timeline": tl, "box": "b_missing_take", "frame": 0}
        )
        self.assertFalse(res_missing_take["ok"])
        self.assertTrue(res_missing_take.get("error"))

        # Out-of-bounds frames, bad frame types, missing box, and traversal sequence names must fail cleanly
        bad_requests = [
            {"name": self.seq_name, "timeline": tl, "box": "b1", "frame": -1},
            {"name": self.seq_name, "timeline": tl, "box": "b1", "frame": 22},
            {"name": self.seq_name, "timeline": tl, "box": "b1", "frame": 999},
            {"name": self.seq_name, "timeline": tl, "box": "b1", "frame": True},
            {"name": self.seq_name, "timeline": tl, "box": "b1", "frame": 10.5},
            {"name": self.seq_name, "timeline": tl, "box": "b1", "frame": "10"},
            {"name": self.seq_name, "timeline": tl, "box": "b1", "frame": None},
            {"name": self.seq_name, "timeline": tl, "box": "no_such_box", "frame": 0},
            {"name": "../escape", "timeline": tl, "box": "b1", "frame": 0},
            {"name": "..\\escape", "timeline": tl, "box": "b1", "frame": 0},
            {"name": "..", "timeline": tl, "box": "b1", "frame": 0},
            {"name": "/etc/passwd", "timeline": tl, "box": "b1", "frame": 0},
            {"name": "", "timeline": tl, "box": "b1", "frame": 0},
            {"name": 123, "timeline": tl, "box": "b1", "frame": 0},
            "not-a-dict",
        ]
        for bad in bad_requests:
            with self.subTest(bad=bad):
                out = stills.extract_clip_frame(bad)
                self.assertIsInstance(out, dict)
                self.assertFalse(out["ok"])
                self.assertTrue(out.get("error"))

    # ------------------------------------------------------------------
    # 2. stills.prepare with target.kind == "patch_frame" on MiniMax H3 Image & unsized subgraphs
    # ------------------------------------------------------------------
    def test_stills_prepare_patch_frame_pins_extracted_frame_as_picture_1_on_minimax_still(self):
        extracted_1280 = stills.import_image(_make_png_bytes((1280, 720), rgb=(200, 100, 50)))
        extracted_small = stills.import_image(_make_png_bytes((64, 64), rgb=(80, 160, 240)))
        loc_file = stills.import_image(_make_png_bytes((512, 512), rgb=(40, 120, 40)))
        cast_file = stills.import_image(_make_png_bytes((512, 512), rgb=(120, 40, 120)))

        saved = {"api": {"5": {"class_type": "H3C_MiniMaxH3ImageStill", "inputs": {**MINIMAX_ARGS}}}}
        mm_recipe = {**minimax_recipe(), "label": "MiniMax H3 Image"}
        tl_plain = json.dumps(document([box("b1", 124, "A dimly lit kitchen.", cut=True)]))

        target = {"kind": "patch_frame", "patch": "p1", "frame": 60, "source_file": extracted_1280}
        body = {
            "request_id": "req_fix_1",
            "name": self.seq_name,
            "box": "b1",
            "target": target,
            "prompt": "Fix the left hand in <Picture 1>, keeping lighting unchanged.",
            "seed": 77,
            "timeline": tl_plain,
            "workflow": saved,
            "recipe": mm_recipe,
        }

        with mock.patch.dict(
            comfy_nodes.NODE_CLASS_MAPPINGS,
            {"H3C_MiniMaxH3ImageStill": minimax_image.H3C_MiniMaxH3ImageStill},
        ):
            prepared = stills.prepare(body)

        self.assertTrue(prepared.get("ok"), prepared)
        graph = prepared["prompt"]
        native = graph["5"]["inputs"]

        # <Picture 1> (images.image_1) is pinned to h3c_still_source_0 carrying extracted_1280
        self.assertEqual(native["images.image_1"], ["h3c_still_source_0", 0])
        self.assertEqual(graph["h3c_still_source_0"]["class_type"], "H3C_StillImageSource")
        src_payload = json.loads(graph["h3c_still_source_0"]["inputs"]["source"])
        self.assertEqual(src_payload["slot"], "patch_source")
        self.assertEqual(src_payload["file"], extracted_1280)
        self.assertEqual(prepared["provenance"]["references"][0]["label"], "<Picture 1>")
        self.assertEqual(prepared["provenance"]["frame"], 60)
        self.assertEqual(prepared["provenance"]["target"], target)

        # Runtime pixel loader reads the pinned patch_source cleanly
        loaded_pixels = stills.load_pixel_source(src_payload)
        self.assertEqual(tuple(loaded_pixels.shape), (1, 720, 1280, 3))

        # Default size matches clip aspect ratio, snapped to multiple of 32 in [256, 8192]
        width, height = native["width"], native["height"]
        self.assertEqual((width, height), (1280, 704))
        self.assertEqual(width % 32, 0)
        self.assertEqual(height % 32, 0)
        self.assertTrue(256 <= width <= 8192 and 256 <= height <= 8192)
        self.assertEqual((prepared["provenance"]["width"], prepared["provenance"]["height"]), (1280, 704))

        # Collector is h3c_still_output and works end-to-end with stills.result(...)
        self.assertEqual(prepared["outputs"], ["h3c_still_output"])
        collector = graph["h3c_still_output"]
        self.assertEqual(collector["class_type"], "SaveImage")
        prefix = collector["inputs"]["filename_prefix"]
        self.assertRegex(prefix, r"^h3_previews/still_[A-Za-z0-9_-]+$")
        out_name = prefix.split("/", 1)[1] + "_00001_.png"
        out_path = Path(self.output_dir) / "h3_previews" / out_name
        out_path.write_bytes(_make_png_bytes((1280, 704), rgb=(100, 180, 90)))

        receipt = {
            "request_id": body["request_id"],
            "prompt_id": prepared["prompt_id"],
            "provenance": prepared["provenance"],
        }
        queue_row = (
            1,
            prepared["prompt_id"],
            graph,
            {"h3c_still": {**receipt, "collector": "h3c_still_output"}},
            ["h3c_still_output"],
        )
        fake_queue = mock.MagicMock()
        fake_queue.get_current_queue.return_value = ([], [])
        fake_queue.get_history.return_value = {
            prepared["prompt_id"]: {
                "prompt": queue_row,
                "status": {"status_str": "success", "completed": True, "messages": []},
                "outputs": {
                    "h3c_still_output": {
                        "images": [{"filename": out_name, "subfolder": "h3_previews", "type": "output"}]
                    }
                },
            }
        }
        fake_server_mod = mock.MagicMock()
        fake_server_mod.PromptServer.instance.prompt_queue = fake_queue
        with mock.patch.dict("sys.modules", {"server": fake_server_mod}):
            collected = stills.result(receipt)
        self.assertTrue(collected.get("ok"), collected)
        self.assertEqual(collected["state"], "complete")
        self.assertEqual(len(collected["images"]), 1)
        self.assertEqual(collected["images"][0]["file"]["subfolder"], "h3_previews")

        # Small extracted clip (64x64) clamps default size up to 256x256; explicit size is respected
        with mock.patch.dict(
            comfy_nodes.NODE_CLASS_MAPPINGS,
            {"H3C_MiniMaxH3ImageStill": minimax_image.H3C_MiniMaxH3ImageStill},
        ):
            clamped = stills.prepare(
                dict(body, target={**target, "source_file": extracted_small})
            )
            explicit = stills.prepare(dict(body, size={"width": 1024, "height": 576}))
        self.assertTrue(clamped.get("ok"), clamped)
        self.assertEqual((clamped["prompt"]["5"]["inputs"]["width"], clamped["prompt"]["5"]["inputs"]["height"]), (256, 256))
        self.assertTrue(explicit.get("ok"), explicit)
        self.assertEqual((explicit["prompt"]["5"]["inputs"]["width"], explicit["prompt"]["5"]["inputs"]["height"]), (1024, 576))

        # Even when a clip mentions a Story Bible location (@image20) and character (@image21),
        # patch_source MUST stay <Picture 1> (images.image_1 == ['h3c_still_source_0', 0]).
        tl_with_refs = json.dumps(
            document(
                [box("b1", 124, "Kitchen scene with @image20 and @image21.", cut=True)],
                bible={
                    "entities": [
                        {"id": "e1", "kind": "place", "name": "Kitchen", "pictures": ["image20"], "description": "Kitchen", "looks": []},
                        {"id": "e2", "kind": "character", "name": "Mara", "pictures": ["image21"], "description": "Mara", "looks": []},
                    ]
                },
                pictures=[
                    {"slot": "image20", "title": "Kitchen sheet", "file": loc_file},
                    {"slot": "image21", "title": "Mara sheet", "file": cast_file},
                ],
            )
        )
        with mock.patch.dict(
            comfy_nodes.NODE_CLASS_MAPPINGS,
            {"H3C_MiniMaxH3ImageStill": minimax_image.H3C_MiniMaxH3ImageStill},
        ):
            with_refs = stills.prepare(
                dict(
                    body,
                    timeline=tl_with_refs,
                    prompt="Fix <Picture 1> keeping @image20 lighting and @image21 face.",
                )
            )
        self.assertTrue(with_refs.get("ok"), with_refs)
        self.assertEqual(with_refs["prompt"]["5"]["inputs"]["images.image_1"], ["h3c_still_source_0", 0])
        self.assertEqual(with_refs["provenance"]["references"][0]["slot"], "patch_source")
        self.assertEqual(with_refs["provenance"]["references"][0]["label"], "<Picture 1>")
        self.assertEqual({ref["slot"] for ref in with_refs["provenance"]["references"][1:]}, {"image20", "image21"})
        self.assertEqual(
            with_refs["prompt"]["5"]["inputs"]["prompt"],
            "Fix <Picture 1> keeping <Picture 2> lighting and <Picture 3> face.",
        )

        # Auto still_image subgraph with EMPTY size bindings must NOT fail with missing size error
        unsized_recipe = auto_recipe([wf_at("9:3", "image1"), wf_at("9:3", "image2")], size=False)
        unsized_body = {
            "request_id": "req_unsized",
            "name": self.seq_name,
            "box": "b1",
            "target": target,
            "prompt": "Fix the watch in image 1.",
            "seed": 11,
            "timeline": tl_plain,
            "workflow": auto_workflow(),
            "recipe": unsized_recipe,
        }
        with mock.patch.dict(comfy_nodes.NODE_CLASS_MAPPINGS, WORKFLOW_CLASSES):
            unsized = stills.prepare(unsized_body)
        self.assertTrue(unsized.get("ok"), unsized)
        self.assertEqual(unsized["prompt"]["9:3"]["inputs"]["image1"], ["h3c_still_source_0", 0])
        self.assertIsNone(unsized["provenance"]["width"])
        self.assertIsNone(unsized["provenance"]["height"])
        self.assertEqual(unsized["outputs"], ["h3c_still_output"])

        # Out-of-bounds patch_frame, missing/traversal source_file, and non-pixel v1 recipe fail cleanly
        with mock.patch.dict(
            comfy_nodes.NODE_CLASS_MAPPINGS,
            {"H3C_MiniMaxH3ImageStill": minimax_image.H3C_MiniMaxH3ImageStill},
        ):
            for bad_target in (
                {"kind": "patch_frame", "patch": "p1", "frame": -1, "source_file": extracted_1280},
                {"kind": "patch_frame", "patch": "p1", "frame": 124, "source_file": extracted_1280},
                {"kind": "patch_frame", "patch": "p1", "frame": True, "source_file": extracted_1280},
                {"kind": "patch_frame", "patch": "p1", "frame": 10},
                {
                    "kind": "patch_frame",
                    "patch": "p1",
                    "frame": 10,
                    "source_file": {"filename": "../secret.png", "subfolder": "h3_previews", "type": "output"},
                },
            ):
                with self.subTest(bad_target=bad_target):
                    bad_res = stills.prepare(dict(body, target=bad_target))
                    self.assertFalse(bad_res["ok"])
                    self.assertTrue(bad_res.get("error"))

            v1_res = stills.prepare(dict(body, recipe={"version": 1, "output": ["5", 0], "bindings": {}}))
            self.assertFalse(v1_res["ok"])

    # ------------------------------------------------------------------
    # 3. Route registration and HTTP handler behavior
    # ------------------------------------------------------------------
    def test_extract_frame_route_registered(self):
        self.assertTrue(hasattr(routes, "patch_extract_frame"))

        registered_posts = {}

        class _FakeRoutes:
            def post(self, path):
                def _dec(fn):
                    registered_posts[path] = fn
                    return fn

                return _dec

            def get(self, path):
                return lambda fn: fn

            def put(self, path):
                return lambda fn: fn

            def delete(self, path):
                return lambda fn: fn

            def put(self, path):
                return lambda fn: fn

        fake_instance = mock.MagicMock()
        fake_instance.routes = _FakeRoutes()
        fake_server_mod = mock.MagicMock()
        fake_server_mod.PromptServer.instance = fake_instance
        with mock.patch.dict("sys.modules", {"server": fake_server_mod}):
            with mock.patch("h3_continuity.scene_map.register"), \
                 mock.patch("h3_continuity.timeline_api.routes.runtime"), \
                 mock.patch("h3_continuity.timeline_api.routes.register"), \
                 mock.patch("h3_continuity.agent_api.routes.register"):
                self.assertTrue(routes.register())
        self.assertIn("/h3c/patches/extract-frame", registered_posts)
        self.assertIs(registered_posts["/h3c/patches/extract-frame"], routes.patch_extract_frame)

        # Handler returns HTTP 400 on invalid JSON and on ok=False, HTTP 200 on ok=True
        bad_json_resp = asyncio.run(routes.patch_extract_frame(_fake_request(None, raw_error=True)))
        self.assertEqual(bad_json_resp.status, 400)
        self.assertFalse(json.loads(bad_json_resp.text)["ok"])

        w, h = _make_distinct_video(
            os.path.join(self.folder, "seg_0001.mp4"),
            frame_count=22,
            fps=24,
            size=(160, 96),
            special={4: (210, 40, 210)},
        )
        store.write_manifest(
            self.folder,
            {
                "version": 1,
                "name": self.seq_name,
                "segments": [
                    {
                        "index": 1,
                        "stem": "seg_0001",
                        "frames": 22,
                        "played": 22,
                        "context_frames": 0,
                        "created": "2026-11-30T03:00:00",
                        "video": {"file": "seg_0001.mp4", "width": w, "height": h, "fps": 24, "frames": 22},
                        "timeline": {"box": "b1"},
                    }
                ],
                "takes": [],
            },
        )
        tl = json.dumps(document([box("b1", 22, "Clip.", cut=True)]))

        oob_resp = asyncio.run(
            routes.patch_extract_frame(
                _fake_request({"name": self.seq_name, "timeline": tl, "box": "b1", "frame": 22})
            )
        )
        self.assertEqual(oob_resp.status, 400)
        self.assertFalse(json.loads(oob_resp.text)["ok"])

        ok_resp = asyncio.run(
            routes.patch_extract_frame(
                _fake_request({"name": self.seq_name, "timeline": tl, "box": "b1", "frame": 4})
            )
        )
        self.assertEqual(ok_resp.status, 200)
        payload = json.loads(ok_resp.text)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["frame"], 4)
        self.assertEqual((payload["width"], payload["height"]), (160, 96))
        self.assertEqual(payload["file"]["subfolder"], "h3_previews")

        # Final Review M3: audio-only MP4 (no video stream -> IndexError in media.read_frames) returns clean 400 ok=False
        import av

        audio_only_mp4 = os.path.join(self.folder, "audio_only.mp4")
        with av.open(audio_only_mp4, mode="w") as container:
            astream = container.add_stream("aac", rate=32000)
            frame = av.AudioFrame.from_ndarray(np.zeros((1, 1024), dtype=np.float32), format="fltp", layout="mono")
            frame.sample_rate = 32000
            for pkt in astream.encode(frame):
                container.mux(pkt)
            for pkt in astream.encode():
                container.mux(pkt)
        store.write_manifest(
            self.folder,
            {
                "version": 1,
                "name": self.seq_name,
                "segments": [
                    {
                        "index": 1,
                        "stem": "audio_only",
                        "frames": 22,
                        "played": 22,
                        "context_frames": 0,
                        "created": "2026-11-30T03:05:00",
                        "video": {"file": "audio_only.mp4", "width": 160, "height": 96, "fps": 24, "frames": 22},
                        "timeline": {"box": "b1"},
                    }
                ],
                "takes": [],
            },
        )
        no_vid_resp = asyncio.run(
            routes.patch_extract_frame(
                _fake_request({"name": self.seq_name, "timeline": tl, "box": "b1", "frame": 0})
            )
        )
        self.assertEqual(no_vid_resp.status, 400)
        self.assertFalse(json.loads(no_vid_resp.text)["ok"])


if __name__ == "__main__":
    unittest.main()
