"""Tests for social aspect presets, per-clip crop_x reframing, PyAV compositing, and delivery queue."""

import asyncio
import json
import os
import sys
import tempfile
import types
import unittest
from fractions import Fraction

import av
import numpy as np

if "folder_paths" not in sys.modules:
    _fp = types.ModuleType("folder_paths")
    _fp.get_output_directory = lambda: tempfile.gettempdir()
    sys.modules["folder_paths"] = _fp

if "torch" not in sys.modules:
    _torch = types.ModuleType("torch")
    _torch.Tensor = type("Tensor", (), {})
    _torch.float32 = np.float32
    _torch.tensor = lambda x, **kw: np.asarray(x, dtype=np.float32)
    sys.modules["torch"] = _torch

if "comfy_api" not in sys.modules:
    _ca = types.ModuleType("comfy_api")
    _cal = types.ModuleType("comfy_api.latest")
    _caio = types.ModuleType("comfy_api.latest.io")
    _caio.ComfyNode = object
    _caio.NodeOutput = object
    _cal.io = _caio
    _cal.ui = types.ModuleType("comfy_api.latest.ui")
    _ca.latest = _cal
    sys.modules["comfy_api"] = _ca
    sys.modules["comfy_api.latest"] = _cal
    sys.modules["comfy_api.latest.io"] = _caio
    sys.modules["comfy_api.latest.ui"] = _cal.ui

if "safetensors" not in sys.modules:
    _st = types.ModuleType("safetensors")
    _st.safe_open = lambda *a, **kw: None
    _st.SafetensorError = RuntimeError
    _st_torch = types.ModuleType("safetensors.torch")
    _st_torch.load_file = lambda *a, **kw: {}
    _st_torch.save_file = lambda *a, **kw: None
    sys.modules["safetensors"] = _st
    sys.modules["safetensors.torch"] = _st_torch

from h3_continuity import delivery, delivery_queue, media, timeline

if "h3_continuity.still_scene" not in sys.modules:
    _ss = types.ModuleType("h3_continuity.still_scene")
    _ss.validate = lambda x: x
    sys.modules["h3_continuity.still_scene"] = _ss
if "h3_continuity.reference_assets" not in sys.modules:
    _ra = types.ModuleType("h3_continuity.reference_assets")
    _ra.validate = lambda x: x
    _ra.native_prompt = lambda *a, **kw: ""
    sys.modules["h3_continuity.reference_assets"] = _ra


def _make_three_band_mp4(
    path: str,
    *,
    width: int = 320,
    height: int = 180,
    frames: int = 4,
    fps: int = 24,
    hdr: bool = False,
) -> None:
    """Create a 16:9 test MP4 with distinct left=red, center=green, right=blue vertical bands."""
    with av.open(path, mode="w") as out:
        codec = "libx265" if hdr else "libx264"
        pix_fmt = "yuv420p10le" if hdr else "yuv420p"
        opts = {"crf": "18", "preset": "ultrafast"}
        if hdr:
            opts["x265-params"] = "log-level=error"
        vs = out.add_stream(codec, rate=Fraction(fps, 1))
        vs.width = width
        vs.height = height
        vs.pix_fmt = pix_fmt
        vs.options = opts
        if hdr:
            vs.color_primaries = 9   # bt2020
            vs.color_trc = 16        # smpte2084
            vs.colorspace = 9        # bt2020nc
            vs.color_range = 1       # tv

        t1 = width // 3
        t2 = (2 * width) // 3
        if hdr:
            rgb = np.zeros((height, width, 3), dtype=np.uint16)
            rgb[:, :t1] = [56000, 6000, 6000]
            rgb[:, t1:t2] = [6000, 56000, 6000]
            rgb[:, t2:] = [6000, 6000, 56000]
            fmt = "rgb48le"
        else:
            rgb = np.zeros((height, width, 3), dtype=np.uint8)
            rgb[:, :t1] = [220, 25, 25]
            rgb[:, t1:t2] = [25, 220, 25]
            rgb[:, t2:] = [25, 25, 220]
            fmt = "rgb24"

        for i in range(frames):
            frame = av.VideoFrame.from_ndarray(rgb, format=fmt)
            frame = frame.reformat(format=pix_fmt)
            frame.pts = i
            frame.time_base = Fraction(1, fps)
            for pkt in vs.encode(frame):
                out.mux(pkt)
        for pkt in vs.encode():
            out.mux(pkt)


def _decode_first_frame_rgb(path: str) -> tuple[np.ndarray, dict]:
    with av.open(path) as container:
        vs = container.streams.video[0]
        meta = {
            "width": vs.width,
            "height": vs.height,
            "pix_fmt": vs.pix_fmt,
            "color_primaries": getattr(vs.codec_context, "color_primaries", None),
            "color_trc": getattr(vs.codec_context, "color_trc", None),
            "colorspace": getattr(vs.codec_context, "colorspace", None),
        }
        frame = next(container.decode(vs))
        arr = frame.to_ndarray(format="rgb24")
        return arr, meta


class SocialDeliverySpecTest(unittest.TestCase):
    def test_probe_capabilities_exposes_aspect_presets_and_framing_modes(self):
        caps = delivery.probe_capabilities()
        self.assertIn("aspect_presets", caps)
        self.assertIn("framing_modes", caps)
        preset_ids = [p["id"] for p in caps["aspect_presets"]]
        self.assertEqual(
            preset_ids,
            ["native", "vertical_9_16", "square_1_1", "portrait_4_5", "landscape_16_9"],
        )
        mode_ids = [m["id"] for m in caps["framing_modes"]]
        self.assertEqual(mode_ids, ["center_crop", "fit_letterbox", "fit_blur_bg"])

    def test_resolve_delivery_spec_backward_compat_and_aliases(self):
        default_spec = delivery.resolve_delivery_spec({"quality": "master"}, default_crf=16, check_available=False)
        self.assertEqual(default_spec["aspect_preset"], "native")
        self.assertEqual(default_spec["framing_mode"], "center_crop")
        self.assertIsNone(default_spec["target_width"])
        self.assertIsNone(default_spec["target_height"])
        self.assertTrue(default_spec["is_default_mp4"])
        self.assertIsNone(delivery.delivery_fingerprint_key(default_spec))

        # Aliases normalize cleanly
        vert = delivery.resolve_delivery_spec(
            {"quality": "master", "aspect_preset": "9:16", "framing_mode": "blur"},
            default_crf=16,
            check_available=False,
        )
        self.assertEqual(vert["aspect_preset"], "vertical_9_16")
        self.assertEqual(vert["framing_mode"], "fit_blur_bg")
        self.assertEqual((vert["target_width"], vert["target_height"]), (1080, 1920))
        self.assertFalse(vert["is_default_mp4"])
        fp = delivery.delivery_fingerprint_key(vert)
        self.assertIsInstance(fp, dict)
        self.assertEqual(fp["aspect_preset"], "vertical_9_16")
        self.assertEqual(fp["framing_mode"], "fit_blur_bg")

        # Invalid values raise ValueError
        with self.assertRaises(ValueError):
            delivery.resolve_delivery_spec({"aspect_preset": "ultra_wide_21_9"}, check_available=False)
        with self.assertRaises(ValueError):
            delivery.resolve_delivery_spec({"framing_mode": "stretch_distort"}, check_available=False)

    def test_attach_reframing_digest_distinguishes_crop_x(self):
        tl_center = timeline.parse(json.dumps({"boxes": [{"id": "b1", "prompt": "a", "frames": 85}]}))
        tl_left = timeline.parse(json.dumps({"boxes": [{"id": "b1", "prompt": "a", "frames": 85, "crop_x": -0.75}]}))
        tl_right = timeline.parse(json.dumps({"boxes": [{"id": "b1", "prompt": "a", "frames": 85, "crop_x": 0.75}]}))

        # Native ignores crop_x so default MP4 fingerprint stays None
        spec_native = delivery.resolve_delivery_spec({"quality": "master"}, check_available=False)
        spec_native = delivery.attach_reframing_digest(spec_native, tl_left)
        self.assertTrue(spec_native["is_default_mp4"])
        self.assertIsNone(delivery.delivery_fingerprint_key(spec_native))

        # Non-native attaches distinct reframing_digest for different crop_x values
        s1 = delivery.attach_reframing_digest(
            delivery.resolve_delivery_spec({"aspect_preset": "vertical_9_16"}, check_available=False),
            tl_center,
        )
        s2 = delivery.attach_reframing_digest(
            delivery.resolve_delivery_spec({"aspect_preset": "vertical_9_16"}, check_available=False),
            tl_left,
        )
        s3 = delivery.attach_reframing_digest(
            delivery.resolve_delivery_spec({"aspect_preset": "vertical_9_16"}, check_available=False),
            tl_right,
        )
        fp1 = delivery.delivery_fingerprint_key(s1)
        fp2 = delivery.delivery_fingerprint_key(s2)
        fp3 = delivery.delivery_fingerprint_key(s3)
        self.assertNotEqual(fp1, fp2)
        self.assertNotEqual(fp2, fp3)


class TimelineCropXPersistenceTest(unittest.TestCase):
    def test_crop_x_parse_validation_and_layout_key_invariance(self):
        base_doc = {
            "boxes": [
                {"id": "b1", "prompt": "sunset", "frames": 85, "seed": 42},
                {"id": "b2", "prompt": "ocean", "frames": 85, "seed": 43, "cut": True},
            ]
        }
        panned_doc = {
            "requires": ["clip-edits-1"],
            "boxes": [
                {"id": "b1", "prompt": "sunset", "frames": 85, "seed": 42, "crop_x": -0.6},
                {"id": "b2", "prompt": "ocean", "frames": 85, "seed": 43, "cut": True, "crop_x": 0.85},
            ],
        }
        tl_base = timeline.parse(json.dumps(base_doc))
        tl_panned = timeline.parse(json.dumps(panned_doc))

        self.assertEqual(tl_base.crop_x, [0.0, 0.0])
        self.assertAlmostEqual(timeline.clip_crop_x(tl_panned, 0), -0.6)
        self.assertAlmostEqual(timeline.clip_crop_x(tl_panned, 1), 0.85)
        self.assertEqual(timeline.clip_crop_x(tl_panned, 99), 0.0)

        # Invariant: crop_x MUST NOT alter Box fields or layout_key
        self.assertEqual(tl_base.boxes, tl_panned.boxes)
        for idx in range(len(tl_base.boxes)):
            self.assertEqual(timeline.layout_key(tl_base, idx), timeline.layout_key(tl_panned, idx))

        # Validation rejects out-of-range, bool, NaN
        for bad in (-1.5, 1.01, True, "left"):
            with self.assertRaises(ValueError):
                timeline.parse(json.dumps({"boxes": [{"id": "b1", "prompt": "a", "frames": 85, "crop_x": bad}]}))


class PyAVSocialReframingTest(unittest.TestCase):
    def test_center_crop_pan_letterbox_and_blur_bg_outputs(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = os.path.join(tmp, "src_16_9.mp4")
            _make_three_band_mp4(src, width=320, height=180, frames=4, fps=24)

            # 1. vertical_9_16 center_crop with crop_x = -1.0 (left/red), 0.0 (center/green), +1.0 (right/blue)
            for label, crop_x, dom_ch in (("left_red", -1.0, 0), ("center_green", 0.0, 1), ("right_blue", 1.0, 2)):
                out = os.path.join(tmp, f"vert_{label}.mp4")
                media.build_full_video(
                    out,
                    [(src, 0, 4)],
                    None,
                    18,
                    size=(180, 320),
                    framing_mode="center_crop",
                    window_crop_x=[crop_x],
                )
                arr, meta = _decode_first_frame_rgb(out)
                self.assertEqual((meta["width"], meta["height"]), (180, 320))
                means = arr.mean(axis=(0, 1))
                self.assertGreater(means[dom_ch], 150.0, f"{label} expected channel {dom_ch} dominant, got {means}")
                for other in range(3):
                    if other != dom_ch:
                        self.assertLess(means[other], 60.0, f"{label} non-dominant channel too bright: {means}")

            # 2. fit_letterbox: black top/bottom bars + all three bands preserved horizontally
            out_lb = os.path.join(tmp, "vert_letterbox.mp4")
            media.build_full_video(
                out_lb,
                [(src, 0, 4)],
                None,
                18,
                size=(180, 320),
                framing_mode="fit_letterbox",
                window_crop_x=[0.0],
            )
            arr_lb, meta_lb = _decode_first_frame_rgb(out_lb)
            self.assertEqual((meta_lb["width"], meta_lb["height"]), (180, 320))
            self.assertLess(arr_lb[:40].mean(), 15.0, "Top letterbox bar should be black")
            self.assertLess(arr_lb[-40:].mean(), 15.0, "Bottom letterbox bar should be black")
            mid_y = arr_lb.shape[0] // 2
            self.assertGreater(arr_lb[mid_y, 20, 0], 150)   # left red
            self.assertGreater(arr_lb[mid_y, 90, 1], 150)   # center green
            self.assertGreater(arr_lb[mid_y, 160, 2], 150)  # right blue

            # 3. fit_blur_bg: non-black blurred background bars + sharp centered foreground
            out_blur = os.path.join(tmp, "vert_blur.mp4")
            media.build_full_video(
                out_blur,
                [(src, 0, 4)],
                None,
                18,
                size=(180, 320),
                framing_mode="fit_blur_bg",
                window_crop_x=[0.0],
            )
            arr_blur, meta_blur = _decode_first_frame_rgb(out_blur)
            self.assertEqual((meta_blur["width"], meta_blur["height"]), (180, 320))
            self.assertGreater(arr_blur[:40].mean(), 25.0, "Top blur-bg bar should be non-black")
            self.assertGreater(arr_blur[-40:].mean(), 25.0, "Bottom blur-bg bar should be non-black")
            self.assertGreater(arr_blur[mid_y, 20, 0], 150)
            self.assertGreater(arr_blur[mid_y, 90, 1], 150)
            self.assertGreater(arr_blur[mid_y, 160, 2], 150)

    def test_social_preset_exact_dimensions_and_even_rounding(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = os.path.join(tmp, "src.mp4")
            _make_three_band_mp4(src, width=320, height=180, frames=2, fps=24)

            for preset_id, expected_wh in (
                ("vertical_9_16", (1080, 1920)),
                ("square_1_1", (1080, 1080)),
                ("portrait_4_5", (1080, 1350)),
                ("landscape_16_9", (1920, 1080)),
            ):
                spec = delivery.resolve_delivery_spec({"aspect_preset": preset_id}, check_available=False)
                out = os.path.join(tmp, f"{preset_id}.mp4")
                media.build_full_video(
                    out,
                    [(src, 0, 2)],
                    None,
                    18,
                    size=(spec["target_width"], spec["target_height"]),
                    framing_mode=spec["framing_mode"],
                    window_crop_x=[0.0],
                )
                _, meta = _decode_first_frame_rgb(out)
                self.assertEqual((meta["width"], meta["height"]), expected_wh)

            # Odd requested size is safely rounded down to even integers
            out_even = os.path.join(tmp, "even.mp4")
            media.build_full_video(
                out_even,
                [(src, 0, 2)],
                None,
                18,
                size=(181, 321),
                framing_mode="center_crop",
                window_crop_x=[0.0],
            )
            _, meta_even = _decode_first_frame_rgb(out_even)
            self.assertEqual((meta_even["width"], meta_even["height"]), (180, 320))

    def test_hdr_high_bit_depth_reframing_preserves_precision(self):
        # Pure PyAV (rgb48le) + numpy float32 HDR reframing preserves high-bit-depth precision and bands
        rgb = np.zeros((180, 320, 3), dtype=np.float32)
        rgb[:, :106] = [0.85, 0.05, 0.05]
        rgb[:, 106:213] = [0.05, 0.85, 0.05]
        rgb[:, 213:] = [0.05, 0.05, 0.85]

        for mode in ("center_crop", "fit_letterbox", "fit_blur_bg"):
            out = media.reframe_rgb_frame(rgb, 180, 320, framing_mode=mode, crop_x=-1.0, high_bit_depth=True)
            self.assertEqual(out.dtype, np.float32)
            self.assertEqual(out.shape, (320, 180, 3))
            if mode == "center_crop":
                self.assertGreater(out[:, :, 0].mean(), 0.75)
            elif mode == "fit_letterbox":
                self.assertEqual(float(out[:40].max()), 0.0)
            elif mode == "fit_blur_bg":
                self.assertGreater(out[:40].mean(), 0.1)


class SocialDeliveryQueueTest(unittest.TestCase):
    def test_distinct_aspect_presets_produce_distinct_fingerprints_and_outputs(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = os.path.join(tmp, "dq.sqlite3")
            seen_payloads = []

            def fake_build(body, *, cancelled=None):
                seen_payloads.append(dict(body))
                preset = body.get("aspect_preset") or "native"
                return {
                    "ok": True,
                    "delivery_video": {
                        "building": False,
                        "file": {
                            "filename": f"demo_{preset}.mp4",
                            "subfolder": "h3_sequences/demo",
                            "type": "output",
                        },
                    },
                }

            async def _run():
                runner = delivery_queue.DeliveryQueueRunner(
                    db_path=db_path,
                    build_fn=fake_build,
                    folder_fn=lambda seq: None,
                    is_building_folder_fn=lambda folder: False,
                    check_available=False,
                )
                jobs = await runner.enqueue_jobs(
                    {
                        "name": "demo",
                        "jobs": [
                            {"quality": "master", "aspect_preset": "vertical_9_16", "framing_mode": "center_crop"},
                            {"quality": "master", "aspect_preset": "square_1_1", "framing_mode": "fit_blur_bg"},
                        ],
                    }
                )
                self.assertEqual(len(jobs), 2)
                spec0 = jobs[0]["delivery_spec"]
                spec1 = jobs[1]["delivery_spec"]
                self.assertEqual(spec0["aspect_preset"], "vertical_9_16")
                self.assertEqual(spec1["aspect_preset"], "square_1_1")
                self.assertNotEqual(
                    delivery.delivery_fingerprint_key(spec0),
                    delivery.delivery_fingerprint_key(spec1),
                )
                await runner.start_queue(sequence="demo")
                await runner.wait_idle(timeout=5.0)
                j0 = delivery_queue.get_job(jobs[0]["id"], db_path=db_path)
                j1 = delivery_queue.get_job(jobs[1]["id"], db_path=db_path)
                self.assertEqual(j0["state"], "succeeded")
                self.assertEqual(j1["state"], "succeeded")
                self.assertNotEqual(j0["output"]["file"]["filename"], j1["output"]["file"]["filename"])

            asyncio.run(_run())
            self.assertEqual([p.get("aspect_preset") for p in seen_payloads], ["vertical_9_16", "square_1_1"])
            self.assertEqual([p.get("framing_mode") for p in seen_payloads], ["center_crop", "fit_blur_bg"])


class SocialDeliveryRegressionTest(unittest.TestCase):
    def test_nan_and_nonfinite_crop_x_defaults_to_center(self):
        # NaN/Inf must never pan hard-right; they must fall back to centered 0.0
        center = media.compute_crop_window(1920, 1080, 1080, 1920, crop_x=0.0)
        for bad in (float("nan"), float("inf"), float("-inf"), None, True):
            self.assertEqual(
                media.compute_crop_window(1920, 1080, 1080, 1920, crop_x=bad),
                center,
                f"Expected centered crop window for crop_x={bad!r}",
            )

        spec = delivery.resolve_delivery_spec({"aspect_preset": "vertical_9_16"}, check_available=False)
        fake_tl = types.SimpleNamespace(
            boxes=[types.SimpleNamespace(id="b1")],
            crop_x=[float("nan")],
        )
        attached = delivery.attach_reframing_digest(spec, fake_tl)
        self.assertNotIn("reframing_digest", attached)

        fake_tl_inf = types.SimpleNamespace(
            boxes=[types.SimpleNamespace(id="b1")],
            crop_x=[float("inf")],
        )
        attached_inf = delivery.attach_reframing_digest(spec, fake_tl_inf)
        self.assertNotIn("reframing_digest", attached_inf)

    def test_checkpoint_diff_recompute_requires_includes_clip_edits_for_crop_x(self):
        from h3_continuity import checkpoint_diff

        tl = {"version": 1, "boxes": [{"id": "b1", "frames": 85, "crop_x": -0.4}]}
        reqs = checkpoint_diff._recompute_requires(tl, tl["boxes"], [])
        self.assertIn("clip-edits-1", reqs)

        tl_zero = {"version": 1, "boxes": [{"id": "b1", "frames": 85, "crop_x": 0.0}]}
        reqs_zero = checkpoint_diff._recompute_requires(tl_zero, tl_zero["boxes"], [])
        self.assertNotIn("clip-edits-1", reqs_zero)

    def test_managed_export_forwards_social_aspect_and_attaches_reframing_digest(self):
        import contextlib
        import pathlib
        from unittest import mock

        from h3_continuity.timeline_api import service

        # 1. _expected_export_candidates fallback must attach reframing_digest so crop_x changes the fingerprint
        parsed_center = timeline.parse(json.dumps({
            "version": 1,
            "boxes": [{"id": "b1", "prompt": "a", "frames": 85, "seed": 1}],
        }))
        parsed_panned = timeline.parse(json.dumps({
            "version": 1,
            "requires": ["clip-edits-1"],
            "boxes": [{"id": "b1", "prompt": "a", "frames": 85, "seed": 1, "crop_x": -0.65}],
        }))
        spec = delivery.resolve_delivery_spec(
            {"aspect_preset": "vertical_9_16", "framing_mode": "center_crop"},
            check_available=False,
        )
        seen_dkeys = []

        class _StubStore:
            @staticmethod
            def full_video_fingerprint(seq_folder, manifest, spliced, sources, **kw):
                seen_dkeys.append(kw.get("delivery_key"))
                return f"fp-{len(seen_dkeys)}-{json.dumps(kw.get('delivery_key'), sort_keys=True)}"

        stub_tl_node = types.SimpleNamespace(FULL_VIDEO_CRF=16)
        _, cands_center = service._expected_export_candidates(
            pathlib.Path("."), {}, {}, spec, "master",
            parsed=parsed_center, store=_StubStore, timeline_node=stub_tl_node, track_output=None,
        )
        _, cands_panned = service._expected_export_candidates(
            pathlib.Path("."), {}, {}, spec, "master",
            parsed=parsed_panned, store=_StubStore, timeline_node=stub_tl_node, track_output=None,
        )
        self.assertNotEqual(cands_center, cands_panned)
        self.assertIsNone((seen_dkeys[0] or {}).get("reframing_digest"))
        self.assertTrue((seen_dkeys[1] or {}).get("reframing_digest"))

        # 2. TimelineService.export_project must forward aspect_preset and framing_mode to timeline_node.request_video_build
        import h3_continuity

        captured_reqs = []
        with tempfile.TemporaryDirectory() as tmp:
            seq_dir = pathlib.Path(tmp) / "seq_managed"
            seq_dir.mkdir(parents=True, exist_ok=True)
            out_file = seq_dir / "managed_social.mp4"
            out_file.write_bytes(b"mp4bytes")
            project = {
                "project_id": "proj_social",
                "revision": 1,
                "sequence": "seq_managed",
                "prepared": {
                    "timeline": {
                        "version": 1,
                        "requires": ["clip-edits-1"],
                        "boxes": [{"id": "b1", "prompt": "a", "frames": 85, "seed": 1, "crop_x": 0.5}],
                    },
                    "settings": {"width": 832, "height": 480},
                },
            }
            expected_fp = "fp-managed-social"
            manifest = {
                "delivery_video": {
                    "sources": expected_fp,
                    "file": "managed_social.mp4",
                    "output_frames": 85,
                    "width": 1080,
                    "height": 1920,
                    "fps": 24,
                    "frames": 85,
                },
            }

            class _FakeTimelineNode:
                FULL_VIDEO_CRF = 16

                @staticmethod
                def request_video_build(req):
                    captured_reqs.append(dict(req))
                    return {"ok": True}

                @staticmethod
                def expected_video_export(req, manifest_, spec_):
                    return False, [("delivery_video", expected_fp)]

            fake_nodes = types.SimpleNamespace(
                sequences_root=lambda: pathlib.Path(tmp),
                wait_full_video=lambda folder, timeout=None: None,
                sequence_read_lock=lambda folder: contextlib.nullcontext(),
                full_video_state=lambda folder, mode: {"building": False},
            )
            fake_store = types.SimpleNamespace(
                sequence_dir=lambda root, seq: seq_dir,
                load_manifest=lambda folder: manifest,
            )
            fake_track_output = types.SimpleNamespace()
            fake_seq_mastering = types.SimpleNamespace(
                normalize_options=lambda req: {},
                cache_tag=lambda fp, opts, **_kw: fp,
                options_match=lambda a, b: True,
            )

            svc = object.__new__(service.TimelineAPI)
            svc.records = types.SimpleNamespace(get_project=lambda pid: project)
            svc.artifacts = types.SimpleNamespace(
                snapshot=lambda proj, job, desc, expected_frames=0, kind="video": {
                    "id": "art_1",
                    "kind": kind,
                    "file": desc.get("filename"),
                }
            )

            with mock.patch.dict(
                sys.modules,
                {
                    "h3_continuity.nodes": fake_nodes,
                    "h3_continuity.store": fake_store,
                    "h3_continuity.timeline_node": _FakeTimelineNode,
                    "h3_continuity.track_output": fake_track_output,
                    "h3_continuity.sequence_mastering": fake_seq_mastering,
                },
            ), mock.patch.object(h3_continuity, "nodes", fake_nodes, create=True), \
                mock.patch.object(h3_continuity, "store", fake_store, create=True), \
                mock.patch.object(h3_continuity, "timeline_node", _FakeTimelineNode, create=True), \
                mock.patch.object(h3_continuity, "track_output", fake_track_output, create=True), \
                mock.patch.object(h3_continuity, "sequence_mastering", fake_seq_mastering, create=True):
                result = svc.export_project(
                    "proj_social",
                    {
                        "expected_revision": 1,
                        "kind": "video",
                        "quality": "master",
                        "aspect_preset": "vertical_9_16",
                        "framing_mode": "fit_blur_bg",
                    },
                )

            self.assertEqual(len(captured_reqs), 1)
            self.assertEqual(captured_reqs[0].get("aspect_preset"), "vertical_9_16")
            self.assertEqual(captured_reqs[0].get("framing_mode"), "fit_blur_bg")
            self.assertEqual(result["kind"], "video")


if __name__ == "__main__":
    unittest.main()
