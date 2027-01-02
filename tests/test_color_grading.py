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

                look_res = svc.set_look_lut(pid, {
                    "expected_revision": res["revision"],
                    "look_lut": {
                        "lut_name": "cinema.cube",
                        "lut_intensity": 0.5,
                        "enabled": True,
                    },
                })
                self.assertEqual(look_res["look_lut"]["lut_name"], "cinema.cube")
                self.assertAlmostEqual(look_res["look_lut"]["lut_intensity"], 0.5)


if __name__ == "__main__":
    unittest.main()
