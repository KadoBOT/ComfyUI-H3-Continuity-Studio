"""Tests for per-clip primary color grading, 3D LUTs, mastering, and Timeline API."""
from __future__ import annotations

import json
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

if "folder_paths" not in sys.modules:
    _fp = types.ModuleType("folder_paths")
    _fp.get_output_directory = lambda: tempfile.gettempdir()
    _fp.get_input_directory = lambda: tempfile.gettempdir()
    _fp.get_temp_directory = lambda: tempfile.gettempdir()
    _fp.get_folder_paths = lambda _kind: [tempfile.gettempdir()]
    sys.modules["folder_paths"] = _fp

if "comfy_api" not in sys.modules:
    _ca = types.ModuleType("comfy_api")
    _cal = types.ModuleType("comfy_api.latest")

    class _AnyObj:
        def __call__(self, *a, **kw):
            return _AnyObj()

        def __getattr__(self, name):
            if name.startswith("__"):
                raise AttributeError(name)
            return _AnyObj()

    class _MockIO(types.ModuleType):
        ComfyNode = object
        NodeOutput = object

        def __getattr__(self, _name):
            if _name.startswith("__"):
                raise AttributeError(_name)
            return _AnyObj()

    _io = _MockIO("comfy_api.latest.io")
    _ui = _MockIO("comfy_api.latest.ui")
    _ii = types.ModuleType("comfy_api.latest._input_impl")
    _vt = types.ModuleType("comfy_api.latest._input_impl.video_types")
    _vt.set_video_color_properties = lambda *a, **kw: None
    _vt.video_stream_color_space = lambda *a, **kw: None
    _ii.video_types = _vt
    _cal.__path__ = []
    _cal.io = _io
    _cal.ui = _ui
    _cal._input_impl = _ii
    _ca.latest = _cal
    sys.modules["comfy_api"] = _ca
    sys.modules["comfy_api.latest"] = _cal
    sys.modules["comfy_api.latest.io"] = _io
    sys.modules["comfy_api.latest.ui"] = _ui
    sys.modules["comfy_api.latest._input_impl"] = _ii
    sys.modules["comfy_api.latest._input_impl.video_types"] = _vt

if "comfy_extras" not in sys.modules:
    _ce = types.ModuleType("comfy_extras")
    _na = types.ModuleType("comfy_extras.nodes_audio")
    _na.load = lambda *a, **kw: None
    _ce.nodes_audio = _na
    sys.modules["comfy_extras"] = _ce
    sys.modules["comfy_extras.nodes_audio"] = _na

if "comfy_execution" not in sys.modules:
    _cex = types.ModuleType("comfy_execution")
    _gu = types.ModuleType("comfy_execution.graph_utils")
    _gu.ExecutionBlocker = object
    _gu.is_link = lambda _v: False
    _cex.graph_utils = _gu
    sys.modules["comfy_execution"] = _cex
    sys.modules["comfy_execution.graph_utils"] = _gu

if "comfy" not in sys.modules:
    _cm = types.ModuleType("comfy")
    _nt = types.ModuleType("comfy.nested_tensor")
    _nt.NestedTensor = object
    _cm.nested_tensor = _nt
    sys.modules["comfy"] = _cm
    sys.modules["comfy.nested_tensor"] = _nt

from h3_continuity import clip_edits, lut, timeline

try:
    import numpy as np
except Exception:
    np = None

try:
    import av
except Exception:
    av = None

try:
    import torch
except Exception:
    torch = None


def _make_identity_cube_3d(size: int = 17, title: str = "Identity") -> str:
    lines = [f'TITLE "{title}"', f"LUT_3D_SIZE {size}"]
    denom = max(1, size - 1)
    for b in range(size):
        for g in range(size):
            for r in range(size):
                lines.append(f"{r / denom:.6f} {g / denom:.6f} {b / denom:.6f}")
    return "\n".join(lines) + "\n"


def _make_swap_rb_cube_3d(size: int = 17, title: str = "SwapRB") -> str:
    lines = [f'TITLE "{title}"', f"LUT_3D_SIZE {size}"]
    denom = max(1, size - 1)
    for b in range(size):
        for g in range(size):
            for r in range(size):
                lines.append(f"{b / denom:.6f} {g / denom:.6f} {r / denom:.6f}")
    return "\n".join(lines) + "\n"


def _make_gain_cube_1d(size: int = 17, scale: float = 0.5, title: str = "Half1D") -> str:
    lines = [f'TITLE "{title}"', f"LUT_1D_SIZE {size}"]
    denom = max(1, size - 1)
    for i in range(size):
        v = (i / denom) * scale
        lines.append(f"{v:.6f} {v:.6f} {v:.6f}")
    return "\n".join(lines) + "\n"


class TestClipEditsColorGrade(unittest.TestCase):
    def test_normalize_defaults_bounds_and_validation(self):
        self.assertIsNone(clip_edits.normalize_color_grade(None))
        self.assertFalse(clip_edits.is_color_grade_active(clip_edits.DEFAULT_COLOR_GRADE))

        valid = clip_edits.normalize_color_grade({
            "exposure": 4.0,
            "contrast": 0.0,
            "saturation": 3.0,
            "temperature": -1.0,
            "tint": 1.0,
            "lift": [-1.0, 0.25, 1.0],
            "gamma": [0.1, 1.0, 4.0],
            "gain": [0.0, 1.5, 4.0],
            "lut_name": "film.cube",
            "lut_intensity": 0.75,
            "enabled": True,
        })
        self.assertEqual(valid["exposure"], 4.0)
        self.assertEqual(valid["contrast"], 0.0)
        self.assertEqual(valid["saturation"], 3.0)
        self.assertEqual(valid["temperature"], -1.0)
        self.assertEqual(valid["tint"], 1.0)
        self.assertEqual(valid["lift"], [-1.0, 0.25, 1.0])
        self.assertEqual(valid["gamma"], [0.1, 1.0, 4.0])
        self.assertEqual(valid["gain"], [0.0, 1.5, 4.0])
        self.assertEqual(valid["lut_name"], "film.cube")
        self.assertEqual(valid["lut_intensity"], 0.75)
        self.assertTrue(clip_edits.is_color_grade_active(valid))

        # Out-of-range values raise ValueError
        with self.assertRaises(ValueError):
            clip_edits.normalize_color_grade({"exposure": 99.0})
        with self.assertRaises(ValueError):
            clip_edits.normalize_color_grade({"gamma": [0.01, 1.0, 1.0]})

    def test_bypass_disables_active_check(self):
        grade = clip_edits.normalize_color_grade({"exposure": 1.2, "enabled": False})
        self.assertFalse(clip_edits.is_color_grade_active(grade))

    def test_validate_lut_name_rejects_traversal(self):
        self.assertEqual(clip_edits.validate_lut_name("kodak_2383.cube"), "kodak_2383.cube")
        self.assertIsNone(clip_edits.validate_lut_name(""))
        for bad in ("../secret.cube", "sub/dir.cube", "foo.txt", "/abs/path.cube"):
            with self.assertRaises(ValueError):
                clip_edits.validate_lut_name(bad)

    def test_timeline_parse_and_layout_key_invariance(self):
        base_doc = {
            "prompt": "Shared prompt",
            "boxes": [
                {"id": "b1", "frames": 39, "prompt": "Shot one"},
                {"id": "b2", "frames": 34, "prompt": "Shot two"},
            ],
        }
        graded_doc = {
            "prompt": "Shared prompt",
            "boxes": [
                {
                    "id": "b1",
                    "frames": 39,
                    "prompt": "Shot one",
                    "color_grade": {
                        "exposure": 0.75,
                        "contrast": 1.15,
                        "lut_name": "warm.cube",
                        "lut_intensity": 0.8,
                    },
                },
                {"id": "b2", "frames": 34, "prompt": "Shot two"},
            ],
            "look_lut": {"lut_name": "show_lut.cube", "lut_intensity": 0.6, "enabled": True},
        }
        t_base = timeline.parse(json.dumps(base_doc))
        t_graded = timeline.parse(json.dumps(graded_doc))

        # layout_key() MUST be identical for every box (non-destructive clip-edits-1 invariant)
        self.assertEqual(timeline.layout_key(t_base, 0), timeline.layout_key(t_graded, 0))
        self.assertEqual(timeline.layout_key(t_base, 1), timeline.layout_key(t_graded, 1))
        self.assertFalse(timeline.has_active_color_grades(t_base))
        self.assertTrue(timeline.has_active_color_grades(t_graded))

        g0 = timeline.clip_color_grade(t_graded, 0)
        g1 = timeline.clip_color_grade(t_graded, 1)
        self.assertAlmostEqual(g0["exposure"], 0.75)
        self.assertEqual(g0["lut_name"], "warm.cube")
        self.assertFalse(clip_edits.is_color_grade_active(g1))

        look = timeline.timeline_look_lut(t_graded)
        self.assertIsNotNone(look)
        self.assertEqual(look["lut_name"], "show_lut.cube")
        self.assertAlmostEqual(look["lut_intensity"], 0.6)


@unittest.skipIf(np is None, "numpy required")
class TestCubeLutParserAndEvaluator(unittest.TestCase):
    def test_parse_and_evaluate_3d_identity_17_33_65(self):
        rng = np.random.default_rng(42)
        sample = rng.uniform(0.0, 1.0, size=(8, 8, 3)).astype(np.float32)
        for size in (17, 33, 65):
            cube = lut.parse_cube_lut(_make_identity_cube_3d(size), name=f"id_{size}.cube")
            self.assertEqual(cube.kind, "3D")
            self.assertEqual(cube.size, size)
            out_tri = lut.evaluate_lut_3d_trilinear(sample, cube)
            out_tet = lut.evaluate_lut_3d_tetrahedral(sample, cube)
            self.assertLess(float(np.max(np.abs(out_tri - sample))), 1e-5)
            self.assertLess(float(np.max(np.abs(out_tet - sample))), 1e-5)

    def test_parse_and_evaluate_3d_channel_swap(self):
        cube = lut.parse_cube_lut(_make_swap_rb_cube_3d(17), name="swap.cube")
        rgb = np.array([[[0.2, 0.4, 0.8], [0.9, 0.1, 0.3]]], dtype=np.float32)
        expected = rgb[..., ::-1]
        out_tri = lut.evaluate_lut_3d_trilinear(rgb, cube)
        out_tet = lut.evaluate_lut_3d_tetrahedral(rgb, cube)
        self.assertLess(float(np.max(np.abs(out_tri - expected))), 1e-5)
        self.assertLess(float(np.max(np.abs(out_tet - expected))), 1e-5)

        blended = lut.apply_lut(rgb, cube, intensity=0.5, interpolation="tetrahedral")
        expected_blend = rgb * 0.5 + expected * 0.5
        self.assertLess(float(np.max(np.abs(blended - expected_blend))), 1e-5)

    def test_parse_and_evaluate_1d_lut(self):
        cube = lut.parse_cube_lut(_make_gain_cube_1d(17, scale=0.5), name="half.cube")
        self.assertEqual(cube.kind, "1D")
        rgb = np.array([[[0.2, 0.6, 1.0]]], dtype=np.float32)
        out = lut.apply_lut(rgb, cube, intensity=1.0)
        self.assertLess(float(np.max(np.abs(out - rgb * 0.5))), 1e-5)

    def test_malformed_and_oversized_luts_rejected(self):
        with self.assertRaises(ValueError):
            lut.parse_cube_lut("LUT_3D_SIZE 66\n")
        with self.assertRaises(ValueError):
            lut.parse_cube_lut("LUT_3D_SIZE 2\n0 0 0\n")
        with self.assertRaises(ValueError):
            lut.parse_cube_lut("LUT_3D_SIZE 2\n0 0 0\n1 0 0\n0 1 0\n1 1 0\n0 0 1\n1 0 1\n0 1 1\nNaN 1 1\n")
        with self.assertRaises(ValueError):
            lut.parse_cube_lut('TITLE "No size"\n0 0 0\n')

    def test_lut_directory_traversal_and_symlink_protection(self):
        with tempfile.TemporaryDirectory() as tmp:
            lut_dir = Path(tmp) / "luts"
            lut_dir.mkdir()
            outside = Path(tmp) / "outside.cube"
            outside.write_text(_make_identity_cube_3d(2), encoding="utf-8")
            good = lut_dir / "good.cube"
            good.write_text(_make_identity_cube_3d(2), encoding="utf-8")
            sym = lut_dir / "escape.cube"
            sym.symlink_to(outside)

            loaded = lut.load_lut_from_dir(lut_dir, "good.cube")
            self.assertEqual(loaded.size, 2)

            for bad in ("../outside.cube", "sub/good.cube", "escape.cube", "good.txt"):
                with self.assertRaises(ValueError):
                    lut.validate_lut_path(lut_dir, bad)

            listed = lut.list_luts(lut_dir=lut_dir)
            self.assertEqual([item["name"] for item in listed], ["good.cube"])


@unittest.skipIf(np is None or torch is None, "numpy and torch required")
class TestMasteringAndCacheInvalidation(unittest.TestCase):
    def test_cache_tag_invalidates_on_grade_or_lut_change(self):
        from h3_continuity import sequence_mastering

        with tempfile.TemporaryDirectory() as tmp:
            lut_dir = Path(tmp)
            lut_path = lut_dir / "look.cube"
            lut_path.write_text(_make_identity_cube_3d(2, "V1"), encoding="utf-8")

            doc_plain = {"boxes": [{"id": "b1", "frames": 39, "prompt": "A"}]}
            doc_graded = {
                "boxes": [{
                    "id": "b1",
                    "frames": 39,
                    "prompt": "A",
                    "color_grade": {"exposure": 0.5, "lut_name": "look.cube"},
                }],
            }
            doc_bypass = {
                "boxes": [{
                    "id": "b1",
                    "frames": 39,
                    "prompt": "A",
                    "color_grade": {"exposure": 0.5, "lut_name": "look.cube", "enabled": False},
                }],
            }
            t_plain = timeline.parse(json.dumps(doc_plain))
            t_graded = timeline.parse(json.dumps(doc_graded))
            t_bypass = timeline.parse(json.dumps(doc_bypass))

            tag_plain = sequence_mastering.cache_tag(("clip1.mp4",), timeline=t_plain, lut_dir=lut_dir)
            tag_bypass = sequence_mastering.cache_tag(("clip1.mp4",), timeline=t_bypass, lut_dir=lut_dir)
            tag_graded_v1 = sequence_mastering.cache_tag(("clip1.mp4",), timeline=t_graded, lut_dir=lut_dir)

            self.assertEqual(tag_plain, tag_bypass)
            self.assertNotEqual(tag_plain, tag_graded_v1)

            lut_path.write_text(_make_swap_rb_cube_3d(2, "V2_changed"), encoding="utf-8")
            tag_graded_v2 = sequence_mastering.cache_tag(("clip1.mp4",), timeline=t_graded, lut_dir=lut_dir)
            self.assertNotEqual(tag_graded_v1, tag_graded_v2)

    def test_hdr_highlight_safety_and_pipeline_order(self):
        from h3_continuity import sequence_mastering

        clip_lut = lut.parse_cube_lut(_make_swap_rb_cube_3d(17), name="swap.cube")
        grader = sequence_mastering.ClipColorGrader(
            primary_grade=clip_edits.normalize_color_grade({"exposure": 1.0, "enabled": True}),
            clip_lut=clip_lut,
        )
        hdr = np.array([[[0.2, 0.5, 1.8]]], dtype=np.float32)
        out = grader.grade_srgb(hdr)
        self.assertTrue(np.all(np.isfinite(out)))
        self.assertGreater(float(out[0, 0, 0]), float(out[0, 0, 2]))


@unittest.skipIf(np is None or av is None or torch is None, "numpy, av, and torch required")
class TestPyAVMasteringColorGrade(unittest.TestCase):
    def _write_solid_mp4(self, path: Path, rgb_u8: tuple[int, int, int], frames: int = 8) -> None:
        container = av.open(str(path), mode="w")
        stream = container.add_stream("libx264", rate=24)
        stream.width = 64
        stream.height = 64
        stream.pix_fmt = "yuv420p"
        stream.options = {"crf": "0", "preset": "ultrafast"}
        arr = np.full((64, 64, 3), rgb_u8, dtype=np.uint8)
        for _ in range(frames):
            frame = av.VideoFrame.from_ndarray(arr, format="rgb24")
            for pkt in stream.encode(frame):
                container.mux(pkt)
        for pkt in stream.encode():
            container.mux(pkt)
        container.close()

    def _mean_rgb(self, path: Path) -> np.ndarray:
        container = av.open(str(path))
        vals = []
        for frame in container.decode(video=0):
            vals.append(frame.to_ndarray(format="rgb24").astype(np.float32))
        container.close()
        return np.mean(np.stack(vals, axis=0), axis=(0, 1, 2))

    def test_build_full_video_applies_primary_grade_and_lut(self):
        from h3_continuity import media

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "clip.mp4"
            out_path = root / "graded.mp4"
            lut_dir = root / "luts"
            lut_dir.mkdir()
            (lut_dir / "swap.cube").write_text(_make_swap_rb_cube_3d(17), encoding="utf-8")

            # Solid blue-ish clip (R=40, G=120, B=200) -> SwapRB should make it (R≈200, G≈120, B≈40)
            self._write_solid_mp4(src, (40, 120, 200), frames=8)
            window_scenes = [{
                "cut": True,
                "scene_index": 0,
                "seam_window": False,
                "seam_frames": 0,
                "color_grade": clip_edits.normalize_color_grade({
                    "lut_name": "swap.cube",
                    "lut_intensity": 1.0,
                    "enabled": True,
                }),
            }]
            media.build_full_video(
                str(out_path),
                [str(src)],
                None,
                18,
                window_scenes=window_scenes,
                lut_dir=lut_dir,
            )
            mean_rgb = self._mean_rgb(out_path)
            self.assertGreater(float(mean_rgb[0]), 180.0)
            self.assertLess(float(mean_rgb[2]), 60.0)
            self.assertLess(abs(float(mean_rgb[1]) - 120.0), 12.0)


class TestTimelineApiColorEndpoints(unittest.TestCase):
    def test_service_luts_and_grade_endpoints(self):
        from h3_continuity.timeline_api.records import Records
        from h3_continuity.timeline_api.profiles import Profiles
        from h3_continuity.timeline_api.service import TimelineAPI

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            lut_dir = root / "luts"
            lut_dir.mkdir()
            (lut_dir / "cinema.cube").write_text(_make_identity_cube_3d(2, "Cinema"), encoding="utf-8")

            class _StubProfiles:
                def get(self, profile_id):
                    return {"id": profile_id, "workflow": {}, "defaults": {}}

            class _MemRecords:
                def __init__(self, doc):
                    self._doc = doc

                def get_project(self, project_id):
                    assert project_id == self._doc["project_id"]
                    return self._doc

                def _check_edit(self, current, expected_revision):
                    if current["revision"] != expected_revision:
                        raise ValueError("revision mismatch")

                def update_project(self, project_id, expected_revision, update_fn):
                    self._check_edit(self._doc, expected_revision)
                    self._doc = update_fn(self._doc)
                    self._doc["revision"] = expected_revision + 1
                    return self._doc

            class _StubService(TimelineAPI):
                def update_project(self, project_id, doc):
                    cur = self.records.get_project(project_id)
                    cur["timeline"] = doc["timeline"]
                    cur["revision"] += 1
                    return {"project_id": project_id, "revision": cur["revision"], "timeline": cur["timeline"]}

            records = _MemRecords({
                "project_id": "proj-1",
                "name": "grade_test",
                "profile": "default",
                "revision": 1,
                "assets": [],
                "timeline": {
                    "prompt": "Base",
                    "boxes": [{"id": "clip-1", "frames": 39, "prompt": "Shot 1"}],
                },
                "settings": {},
                "status": "ready",
            })
            svc = _StubService(records, profiles=_StubProfiles(), assets=None)
            pid = "proj-1"
            rev = 1

            with mock.patch.dict(os.environ, {"H3C_LUT_DIR": str(lut_dir)}):
                listed = svc.list_luts()
                self.assertEqual([item["name"] for item in listed["luts"]], ["cinema.cube"])

                raw_text = svc.get_lut_text("cinema.cube")
                self.assertIn("LUT_3D_SIZE 2", raw_text)

                with self.assertRaises(Exception):
                    svc.get_lut_text("../escape.cube")

                res = svc.set_clip_color_grade(pid, "clip-1", {
                    "expected_revision": rev,
                    "color_grade": {
                        "exposure": 0.5,
                        "contrast": 1.2,
                        "lut_name": "cinema.cube",
                        "lut_intensity": 0.75,
                    },
                })
                self.assertAlmostEqual(res["color_grade"]["exposure"], 0.5)
                self.assertEqual(res["color_grade"]["lut_name"], "cinema.cube")

                # Partial update merges into existing clip grade without wiping omitted fields
                res2 = svc.set_clip_color_grade(pid, "clip-1", {
                    "expected_revision": res["revision"],
                    "color_grade": {"saturation": 1.4},
                })
                self.assertAlmostEqual(res2["color_grade"]["exposure"], 0.5)
                self.assertAlmostEqual(res2["color_grade"]["contrast"], 1.2)
                self.assertAlmostEqual(res2["color_grade"]["saturation"], 1.4)
                self.assertEqual(res2["color_grade"]["lut_name"], "cinema.cube")

                look_res = svc.set_look_lut(pid, {
                    "expected_revision": res2["revision"],
                    "look_lut": {
                        "lut_name": "cinema.cube",
                        "lut_intensity": 0.5,
                        "enabled": True,
                    },
                })
                self.assertEqual(look_res["look_lut"]["lut_name"], "cinema.cube")
                self.assertAlmostEqual(look_res["look_lut"]["lut_intensity"], 0.5)

                # Partial sequence look_lut update preserves lut_name when omitted
                look_res2 = svc.set_look_lut(pid, {
                    "expected_revision": look_res["revision"],
                    "look_lut": {"lut_intensity": 0.25},
                })
                self.assertEqual(look_res2["look_lut"]["lut_name"], "cinema.cube")
                self.assertAlmostEqual(look_res2["look_lut"]["lut_intensity"], 0.25)

    def test_real_timeline_api_track_locked_and_partial_grade(self):
        import copy
        from types import SimpleNamespace
        from h3_continuity.timeline_api.contracts import APIError
        from h3_continuity.timeline_api.records import Records
        from h3_continuity.timeline_api.service import TimelineAPI

        fake_profile = {"id": "p_default", "sha256": "0" * 64}
        fake_profiles = SimpleNamespace(
            list=lambda: [fake_profile],
            get=lambda pid, sha=None: fake_profile,
            prepare=lambda prof, seq, body, resolved: {
                "name": seq,
                "timeline": copy.deepcopy(body["timeline"]),
                "settings": copy.deepcopy(body.get("settings") or {"context_frames": 39}),
                "boxes": [],
                "fingerprint": "f" * 64,
            },
        )
        fake_assets = SimpleNamespace(resolve=lambda assets, tl, prof: [])

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            records = Records(root / "records")
            svc = TimelineAPI(records, fake_profiles, fake_assets)
            created = svc.create_project({
                "name": "locked_grade_test",
                "profile": "p_default",
                "timeline": {
                    "version": 1,
                    "prompt": "Base",
                    "tracks": [
                        {"id": "v1", "type": "video", "name": "V1", "locked": True},
                        {"id": "v2", "type": "video", "name": "V2", "locked": False},
                    ],
                    "boxes": [
                        {"id": "clip-1", "frames": 39, "prompt": "Shot 1", "track": "v1"},
                        {"id": "clip-2", "frames": 39, "prompt": "Shot 2", "track": "v2"},
                    ],
                },
            }, "create-locked-1")
            pid = created["id"]
            rev = created["revision"]

            # Locked video track must reject color-grade edits with 409 track_locked
            with self.assertRaises(APIError) as ctx:
                svc.set_clip_color_grade(pid, "clip-1", {
                    "expected_revision": rev,
                    "color_grade": {"exposure": 0.5},
                })
            self.assertEqual(ctx.exception.status, 409)
            self.assertEqual(ctx.exception.code, "track_locked")

            # Unlocked track accepts partial grade updates without wiping prior fields
            res1 = svc.set_clip_color_grade(pid, "clip-2", {
                "expected_revision": rev,
                "color_grade": {"exposure": 0.75, "saturation": 1.2},
            })
            res2 = svc.set_clip_color_grade(pid, "clip-2", {
                "expected_revision": res1["revision"],
                "color_grade": {"contrast": 1.15},
            })
            self.assertAlmostEqual(res2["color_grade"]["exposure"], 0.75)
            self.assertAlmostEqual(res2["color_grade"]["saturation"], 1.2)
            self.assertAlmostEqual(res2["color_grade"]["contrast"], 1.15)

    def test_lut_security_hardening_and_symlink_dedup(self):
        from h3_continuity import clip_edits, lut

        for bad in ("C:evil.cube", "a:b.cube", "foo\n.cube", "foo\r.cube", "foo\t.cube", "foo\x7f.cube"):
            with self.assertRaises(ValueError):
                clip_edits.validate_lut_name(bad)

        # Early row-cap enforcement prevents buffering excessive rows
        crafted = "LUT_3D_SIZE 2\n" + ("0.5 0.5 0.5\n" * 20)
        with self.assertRaises(ValueError) as ctx:
            lut.parse_cube_lut(crafted)
        self.assertIn("maximum allowed row count", str(ctx.exception))

        # Symlink deduplication inside lut_dir
        with tempfile.TemporaryDirectory() as tmp:
            lut_dir = Path(tmp)
            real_file = lut_dir / "real.cube"
            real_file.write_text(_make_identity_cube_3d(2, "Real"), encoding="utf-8")
            link_file = lut_dir / "alias.cube"
            try:
                os.symlink(real_file, link_file)
            except (OSError, NotImplementedError):
                return
            listed = lut.list_luts(lut_dir)
            self.assertEqual(len(listed), 1)

    def test_cache_invalidation_all_three_paths(self):
        from h3_continuity import partial_video, sequence_mastering, store, timeline, track_output

        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "seq"
            folder.mkdir()
            lut_dir = Path(tmp) / "luts"
            lut_dir.mkdir()
            lut_file = lut_dir / "show.cube"
            lut_file.write_text(_make_identity_cube_3d(2, "Show v1"), encoding="utf-8")

            seg_video = folder / "seg1.mp4"
            seg_video.write_bytes(b"fake-mp4-data")
            src_video = folder / "source.mp4"
            src_video.write_bytes(b"fake-source-data")

            manifest = {
                "segments": [{
                    "index": 1,
                    "box": "c1",
                    "stem": "seg1",
                    "frames": 39,
                    "played": 39,
                    "video": {"file": "seg1.mp4"},
                }],
                "source": {"slot": "video1", "file": "source.mp4", "frames": 80},
            }

            def _parse(grade=None, look=None):
                box1 = {"id": "c1", "frames": 39, "prompt": "Shot 1"}
                if grade is not None:
                    box1["color_grade"] = grade
                box2 = {"id": "c2", "frames": 34, "prompt": "Shot 2"}
                raw = {"version": 1, "prompt": "Base", "boxes": [box1, box2]}
                if look is not None:
                    raw["look_lut"] = look
                tl = timeline.parse(json.dumps(raw))
                tl.video_slices = {"video1": {}}
                return tl

            with mock.patch.dict(os.environ, {"H3C_LUT_DIR": str(lut_dir)}):
                tl_ungraded = _parse()
                tl_graded = _parse(grade={"exposure": 0.5, "enabled": True})
                tl_bypassed = _parse(grade={"exposure": 0.5, "enabled": False})
                tl_lut = _parse(look={"lut_name": "show.cube", "lut_intensity": 1.0, "enabled": True})

                # 1. track_output.fingerprint()
                tf_ungraded = track_output.fingerprint(str(folder), tl_ungraded, manifest, "full")
                tf_graded = track_output.fingerprint(str(folder), tl_graded, manifest, "full")
                tf_bypassed = track_output.fingerprint(str(folder), tl_bypassed, manifest, "full")
                tf_lut_v1 = track_output.fingerprint(str(folder), tl_lut, manifest, "full")
                self.assertNotEqual(tf_ungraded, tf_graded)
                self.assertEqual(tf_ungraded, tf_bypassed)
                self.assertNotEqual(tf_ungraded, tf_lut_v1)

                # 2. partial_video._prepare()
                _, _, _, pf_ungraded, _ = partial_video._prepare(str(folder), tl_ungraded, manifest, {0}, ())
                _, _, _, pf_graded, _ = partial_video._prepare(str(folder), tl_graded, manifest, {0}, ())
                _, _, _, pf_bypassed, _ = partial_video._prepare(str(folder), tl_bypassed, manifest, {0}, ())
                _, _, _, pf_lut_v1, _ = partial_video._prepare(str(folder), tl_lut, manifest, {0}, ())
                self.assertNotEqual(pf_ungraded, pf_graded)
                self.assertEqual(pf_ungraded, pf_bypassed)
                self.assertNotEqual(pf_ungraded, pf_lut_v1)

                # 3. store.full_video_fingerprint() & store.current_full_video()
                cg_ungraded = sequence_mastering.grade_fingerprint(tl_ungraded)
                cg_graded = sequence_mastering.grade_fingerprint(tl_graded)
                cg_lut_v1 = sequence_mastering.grade_fingerprint(tl_lut)
                sf_ungraded = store.full_video_fingerprint(str(folder), manifest, color_grade_hash=cg_ungraded)
                sf_graded = store.full_video_fingerprint(str(folder), manifest, color_grade_hash=cg_graded)
                sf_lut_v1 = store.full_video_fingerprint(str(folder), manifest, color_grade_hash=cg_lut_v1)
                self.assertNotEqual(sf_ungraded, sf_graded)
                self.assertNotEqual(sf_ungraded, sf_lut_v1)

                # current_full_video rejects stale ungraded cache when grade is active
                out_file = folder / "full.mp4"
                out_file.write_bytes(b"out")
                manifest["full_video"] = {"file": "full.mp4", "sources": sf_ungraded}
                self.assertIsNotNone(store.current_full_video(str(folder), manifest, color_grade_hash=cg_ungraded))
                self.assertIsNone(store.current_full_video(str(folder), manifest, color_grade_hash=cg_graded))

                # Modifying .cube file on disk invalidates all 3 paths
                lut_file.write_text(_make_identity_cube_3d(2, "Show v2") + "\n# changed\n", encoding="utf-8")
                os.utime(lut_file, (lut_file.stat().st_atime + 2, lut_file.stat().st_mtime + 2))
                tf_lut_v2 = track_output.fingerprint(str(folder), tl_lut, manifest, "full")
                _, _, _, pf_lut_v2, _ = partial_video._prepare(str(folder), tl_lut, manifest, {0}, ())
                cg_lut_v2 = sequence_mastering.grade_fingerprint(tl_lut)
                sf_lut_v2 = store.full_video_fingerprint(str(folder), manifest, color_grade_hash=cg_lut_v2)
                self.assertNotEqual(tf_lut_v1, tf_lut_v2)
                self.assertNotEqual(pf_lut_v1, pf_lut_v2)
                self.assertNotEqual(sf_lut_v1, sf_lut_v2)

    def test_prepare_track_source_graders_preserves_per_clip_grades_for_dissolves(self):
        from h3_continuity import sequence_mastering, timeline

        tl = timeline.parse(json.dumps({
            "version": 1,
            "prompt": "Base",
            "boxes": [
                {"id": "c1", "frames": 39, "prompt": "Shot 1", "color_grade": {"exposure": 1.0, "enabled": True}},
                {"id": "c2", "frames": 39, "prompt": "Shot 2", "color_grade": {"exposure": -0.5, "enabled": True}},
            ],
        }))
        source_graders = sequence_mastering.prepare_track_source_graders(tl)
        self.assertIn("c1", source_graders)
        self.assertIn("c2", source_graders)
        self.assertTrue(source_graders["c1"].has_user_grade)
        self.assertTrue(source_graders["c2"].has_user_grade)


class TestLutUpload(unittest.TestCase):
    def test_save_lut_to_dir_atomic_and_validations(self):
        from h3_continuity import lut

        valid_bytes = _make_identity_cube_3d(2, "Harbor Nocturne").encode("utf-8")
        with tempfile.TemporaryDirectory() as tmp:
            lut_dir = Path(tmp) / "luts"
            parsed, resolved, size_bytes = lut.save_lut_to_dir(lut_dir, "harbor.cube", valid_bytes)
            self.assertEqual(parsed.name, "harbor.cube")
            self.assertEqual(parsed.title, "Harbor Nocturne")
            self.assertEqual(size_bytes, len(valid_bytes))
            self.assertTrue(resolved.is_file())
            # No leftover temp files in directory
            self.assertEqual([p.name for p in lut_dir.iterdir()], ["harbor.cube"])

            # Path traversal and non-.cube rejected
            with self.assertRaises(ValueError):
                lut.save_lut_to_dir(lut_dir, "../escape.cube", valid_bytes)
            with self.assertRaises(ValueError):
                lut.save_lut_to_dir(lut_dir, "sub/nested.cube", valid_bytes)
            with self.assertRaises(ValueError):
                lut.save_lut_to_dir(lut_dir, "notes.txt", valid_bytes)
            # Empty and oversized rejected
            with self.assertRaises(ValueError):
                lut.save_lut_to_dir(lut_dir, "empty.cube", b"")
            with self.assertRaises(ValueError):
                lut.save_lut_to_dir(lut_dir, "huge.cube", b"a" * (lut.MAX_LUT_FILE_BYTES + 1))
            # Malformed syntax rejected without leaving partial files
            with self.assertRaises(ValueError):
                lut.save_lut_to_dir(lut_dir, "bad.cube", b"NOT A VALID CUBE FILE\n")
            self.assertFalse((lut_dir / "bad.cube").exists())
            self.assertEqual([p.name for p in lut_dir.iterdir()], ["harbor.cube"])

    def test_timeline_api_post_luts_route(self):
        import asyncio
        from aiohttp import FormData, web
        from aiohttp.test_utils import TestClient, TestServer
        from h3_continuity import lut
        from h3_continuity.timeline_api import routes as api_routes
        from h3_continuity.timeline_api.service import TimelineAPI

        valid_bytes = _make_identity_cube_3d(2, "Uploaded Look").encode("utf-8")

        class _StubProfiles:
            def snapshot(self, *_args, **_kwargs):
                return {}

        with tempfile.TemporaryDirectory() as tmp:
            lut_dir = Path(tmp) / "luts"
            svc = TimelineAPI(records=None, profiles=_StubProfiles(), assets=None)
            svc.lut_dir = lut_dir

            app = web.Application()
            route_table = web.RouteTableDef()
            instance = type("_Inst", (), {"routes": route_table})()
            api_routes.register(instance, svc)
            app.add_routes(route_table)

            async def _exercise():
                async with TestClient(TestServer(app)) as client:
                    # Valid upload returns 201 and is listed by GET /luts
                    form = FormData()
                    form.add_field("file", valid_bytes, filename="uploaded_look.cube", content_type="text/plain")
                    resp = await client.post("/h3c/api/v1/luts", data=form)
                    self.assertEqual(resp.status, 201)
                    payload = await resp.json()
                    self.assertEqual(payload["lut"]["name"], "uploaded_look.cube")
                    self.assertEqual(payload["lut"]["title"], "Uploaded Look")

                    list_resp = await client.get("/h3c/api/v1/luts")
                    self.assertEqual(list_resp.status, 200)
                    listed = await list_resp.json()
                    self.assertEqual([item["name"] for item in listed["luts"]], ["uploaded_look.cube"])

                    # Path traversal rejected with 400
                    bad_path_form = FormData()
                    bad_path_form.add_field("file", valid_bytes, filename="../evil.cube", content_type="text/plain")
                    resp_trav = await client.post("/h3c/api/v1/luts", data=bad_path_form)
                    self.assertEqual(resp_trav.status, 400)

                    # Non-.cube extension rejected with 400
                    bad_ext_form = FormData()
                    bad_ext_form.add_field("file", valid_bytes, filename="evil.txt", content_type="text/plain")
                    resp_ext = await client.post("/h3c/api/v1/luts", data=bad_ext_form)
                    self.assertEqual(resp_ext.status, 400)

                    # Invalid .cube syntax rejected with 422
                    bad_cube_form = FormData()
                    bad_cube_form.add_field("file", b"TITLE Broken\n", filename="broken.cube", content_type="text/plain")
                    resp_bad = await client.post("/h3c/api/v1/luts", data=bad_cube_form)
                    self.assertEqual(resp_bad.status, 422)
                    bad_body = await resp_bad.json()
                    self.assertEqual(bad_body["error"]["code"], "invalid_lut")

                    # Oversized upload rejected with 413
                    with mock.patch.object(lut, "MAX_LUT_FILE_BYTES", 64):
                        big_form = FormData()
                        big_form.add_field("file", valid_bytes, filename="too_big.cube", content_type="text/plain")
                        resp_big = await client.post("/h3c/api/v1/luts", data=big_form)
                        self.assertEqual(resp_big.status, 413)
                        big_body = await resp_big.json()
                        self.assertEqual(big_body["error"]["code"], "payload_too_large")

            asyncio.run(_exercise())


if __name__ == "__main__":
    unittest.main()
