"""Unit tests for end-to-end In/Out range export slicing, partial readiness validation, and cache isolation."""

import importlib.util
import json
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[1]


def _load_module(name, rel_path):
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, REPO_ROOT / rel_path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def _ensure_stub_pkg():
    if "h3_continuity" not in sys.modules:
        pkg = types.ModuleType("h3_continuity")
        pkg.__path__ = [str(REPO_ROOT / "h3_continuity")]
        sys.modules["h3_continuity"] = pkg
    if "h3_continuity.layers" not in sys.modules:
        _layers = types.ModuleType("h3_continuity.layers")
        _layers.FEATURE = "video-layers-1"
        _layers.ids = lambda parsed: []
        _layers.clip_layers = lambda parsed, idx: []
        _layers.validate = lambda parsed, boxes, requires: ({}, {})
        _layers.check_memory = lambda parsed: None
        _layers.layer_of = lambda parsed, target: None
        _layers.stacked = lambda parsed, index: False
        _layers.weight = lambda switch, at, frame: 1.0 if frame >= at["at"] else 0.0
        sys.modules["h3_continuity.layers"] = _layers
    if "h3_continuity.still_scene" not in sys.modules:
        _still_scene = types.ModuleType("h3_continuity.still_scene")
        _still_scene.validate = lambda *a, **kw: None
        sys.modules["h3_continuity.still_scene"] = _still_scene
    if "h3_continuity.reference_assets" not in sys.modules:
        _ref_assets = types.ModuleType("h3_continuity.reference_assets")
        _ref_assets.validate = lambda *a, **kw: None
        sys.modules["h3_continuity.reference_assets"] = _ref_assets


_ensure_stub_pkg()
delivery = _load_module("h3_continuity.delivery", "h3_continuity/delivery.py")
timing = _load_module("h3_continuity.timing", "h3_continuity/timing.py")
timeline = _load_module("h3_continuity.timeline", "h3_continuity/timeline.py")
tracks = _load_module("h3_continuity.tracks", "h3_continuity/tracks.py")


def _extract_functions(rel_path, func_names, namespace):
    """Compile and execute selected top-level functions from a module without importing ComfyUI/torch."""
    import ast
    mod_name = "h3_continuity." + Path(rel_path).stem
    namespace.setdefault("__name__", mod_name)
    namespace.setdefault("__package__", "h3_continuity")
    source = (REPO_ROOT / rel_path).read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(REPO_ROOT / rel_path))
    wanted = set(func_names)
    selected = [node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name in wanted]
    mod_ast = ast.Module(body=selected, type_ignores=[])
    ast.fix_missing_locations(mod_ast)
    code = compile(mod_ast, str(REPO_ROOT / rel_path), "exec")
    exec(code, namespace)
    return {name: namespace[name] for name in func_names}


class _FakeStore:
    @staticmethod
    def played_frames(entry):
        return entry["played"] if "played" in entry else entry["frames"] - entry.get("context_frames", 0)

    @staticmethod
    def box_of(entry):
        return (entry.get("timeline") or {}).get("box")


def _make_single_track_timeline(frames_list=(22, 22, 22)):
    doc = {
        "version": 1,
        "boxes": [
            {"id": f"box_{i + 1}", "frames": f, "cut": True, "exact": True, "prompt": f"shot {i + 1}"}
            for i, f in enumerate(frames_list)
        ],
    }
    return timeline.parse(json.dumps(doc))


def _make_multitrack_timeline():
    doc = {
        "version": 1,
        "requires": ["timeline-tracks-1"],
        "tracks": [
            {"id": "v1", "type": "video", "name": "V1"},
            {"id": "v2", "type": "video", "name": "V2"},
        ],
        "boxes": [
            {"id": "clip_a", "track": "v1", "start": 0, "frames": 24, "cut": True, "exact": True, "prompt": "a"},
            {"id": "clip_b", "track": "v1", "start": 24, "frames": 24, "cut": True, "exact": True, "prompt": "b"},
            {"id": "clip_c", "track": "v1", "start": 48, "frames": 24, "cut": True, "exact": True, "prompt": "c"},
            {"id": "overlay", "track": "v2", "start": 12, "frames": 18, "cut": True, "exact": True, "prompt": "o"},
        ],
    }
    return timeline.parse(json.dumps(doc))


class SingleTrackRangeSlicingTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        ns = {
            "store": _FakeStore,
            "timeline": timeline,
        }
        cls.funcs = _extract_functions(
            "h3_continuity/nodes.py",
            ["_prev_segment_for", "ordered_parts", "_slice_parts_to_range", "_ordered_parts_for_range"],
            ns,
        )

    def _seg(self, index, box_id, frames=22):
        return {
            "index": index,
            "stem": f"seg_{index}",
            "frames": frames,
            "context_frames": 0,
            "video": {"file": f"seg_{index}.mp4", "fps": 24},
            "timeline": {"box": box_id},
        }

    def test_slice_allows_unrendered_clip_after_range(self):
        parsed = _make_single_track_timeline((24, 24, 24))
        # Clips 1 & 2 rendered; clip 3 unrendered
        manifest = {"segments": [self._seg(1, "box_1", 24), self._seg(2, "box_2", 24)]}
        parts = self.funcs["_ordered_parts_for_range"](manifest, (), (), 10, 40, timeline=parsed)
        self.assertEqual(len(parts), 2)
        self.assertEqual(parts[0][0]["index"], 1)
        self.assertEqual((parts[0][1], parts[0][2]), (10, 14))
        self.assertEqual(parts[1][0]["index"], 2)
        self.assertEqual((parts[1][1], parts[1][2]), (0, 16))
        self.assertEqual(sum(p[2] for p in parts), 30)

    def test_slice_allows_unrendered_clip_before_range_non_contiguous(self):
        parsed = _make_single_track_timeline((24, 24, 24))
        # Clip 1 UNRENDERED; clips 2 & 3 rendered
        manifest = {"segments": [self._seg(2, "box_2", 24), self._seg(3, "box_3", 24)]}
        parts = self.funcs["_ordered_parts_for_range"](manifest, (), (), 30, 60, timeline=parsed)
        self.assertEqual(len(parts), 2)
        self.assertEqual(parts[0][0]["index"], 2)
        self.assertEqual((parts[0][1], parts[0][2]), (6, 18))
        self.assertEqual(parts[1][0]["index"], 3)
        self.assertEqual((parts[1][1], parts[1][2]), (0, 12))
        self.assertEqual(sum(p[2] for p in parts), 30)

    def test_slice_rejects_unrendered_clip_inside_range(self):
        parsed = _make_single_track_timeline((24, 24, 24))
        manifest = {"segments": [self._seg(1, "box_1", 24)]}
        with self.assertRaises(ValueError) as ctx:
            self.funcs["_ordered_parts_for_range"](manifest, (), (), 12, 36, timeline=parsed)
        self.assertIn("box_2", str(ctx.exception))

    def test_slice_rejects_out_frame_beyond_timeline_length(self):
        parsed = _make_single_track_timeline((24, 24))
        manifest = {"segments": [self._seg(1, "box_1", 24), self._seg(2, "box_2", 24)]}
        with self.assertRaises(ValueError) as ctx:
            self.funcs["_ordered_parts_for_range"](manifest, (), (), 10, 60, timeline=parsed)
        self.assertIn("exceeds timeline length", str(ctx.exception))

    def test_slice_with_inserting_bridge_and_edit_bridge(self):
        parsed = _make_single_track_timeline((24, 24, 24))
        manifest = {"segments": [self._seg(1, "box_1", 24), self._seg(2, "box_2", 24)]}
        insert_bridge = {
            "box": "box_2",
            "stem": "br_2",
            "frames": 12,
            "context_frames": 0,
            "video": {"file": "br_2.mp4", "fps": 24},
            "timeline": {"mode": "insert", "box": "box_2"},
        }
        # Timeline layout: box_1 [0, 24), insert_bridge [24, 36), box_2 [36, 60), unrendered box_3 [60, 84)
        parts = self.funcs["_ordered_parts_for_range"](manifest, [insert_bridge], (), 20, 44, timeline=parsed)
        self.assertEqual(len(parts), 3)
        self.assertEqual((parts[0][0]["index"], parts[0][1], parts[0][2], parts[0][3]), (1, 20, 4, False))
        self.assertEqual((parts[1][0]["box"], parts[1][1], parts[1][2], parts[1][3]), ("box_2", 0, 12, True))
        self.assertEqual((parts[2][0]["index"], parts[2][1], parts[2][2], parts[2][3]), (2, 0, 8, False))
        self.assertEqual(sum(p[2] for p in parts), 24)


class MultiTrackRangeSlicingTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        ns = {
            "tracks": tracks,
            "rules": timeline,
            "store": _FakeStore,
            "bridges": types.SimpleNamespace(layout=lambda *a, **kw: None),
        }
        cls.funcs = _extract_functions(
            "h3_continuity/track_output.py",
            ["_trim_offset", "_entries", "edit_list"],
            ns,
        )

    def test_multitrack_edit_list_slices_and_rebases_output_frames(self):
        parsed = _make_multitrack_timeline()
        # Layout: [0,12)=clip_a, [12,30)=overlay (on v2, higher priority), [30,48)=clip_b, [48,72)=clip_c
        manifest = {"segments": [], "bridges": []}
        rows = self.funcs["edit_list"](parsed, manifest, in_frame=6, out_frame=36)
        self.assertEqual(rows[0]["outputStart"], 0)
        self.assertEqual(rows[-1]["outputEnd"], 30)
        # Check each sliced row source + first frame
        self.assertEqual([(r["sources"][0]["id"], r["sources"][0]["first"], r["outputEnd"] - r["outputStart"]) for r in rows], [
            ("clip_a", 6, 6),
            ("overlay", 0, 18),
            ("clip_b", 6, 6),
        ])
        # clip_c (frames 48..72) is NOT referenced in [6, 36)
        used_ids = {s["id"] for r in rows for s in r["sources"]}
        self.assertNotIn("clip_c", used_ids)

    def test_multitrack_edit_list_rejects_out_frame_exceeding_length(self):
        parsed = _make_multitrack_timeline()
        with self.assertRaises(ValueError) as ctx:
            self.funcs["edit_list"](parsed, {"segments": []}, in_frame=0, out_frame=100)
        self.assertIn("exceeds timeline length", str(ctx.exception))


class RangeScopeReadinessTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        track_ns = {
            "tracks": tracks,
            "rules": timeline,
            "store": _FakeStore,
            "bridges": types.SimpleNamespace(layout=lambda *a, **kw: None),
        }
        track_funcs = _extract_functions("h3_continuity/track_output.py", ["_trim_offset", "_entries", "edit_list"], track_ns)
        fake_track_output = types.SimpleNamespace(edit_list=track_funcs["edit_list"])
        ns = {
            "rules": timeline,
            "store": _FakeStore,
            "track_output": fake_track_output,
        }
        cls.funcs = _extract_functions("h3_continuity/timeline_node.py", ["_range_scope"], ns)

    def test_range_scope_single_track_only_requires_overlapping_boxes(self):
        parsed = _make_single_track_timeline((24, 24, 24))
        total, boxes, spliced, replaced = self.funcs["_range_scope"](parsed, {"segments": []}, [], [], 0, 24)
        self.assertEqual(total, 72)
        self.assertEqual(boxes, {0})
        self.assertEqual(spliced, [])
        self.assertEqual(replaced, [])

        total, boxes, _, _ = self.funcs["_range_scope"](parsed, {"segments": []}, [], [], 24, 48)
        self.assertEqual(boxes, {1})

        total, boxes, _, _ = self.funcs["_range_scope"](parsed, {"segments": []}, [], [], 12, 36)
        self.assertEqual(boxes, {0, 1})

    def test_range_scope_multitrack_excludes_outside_boxes(self):
        parsed = _make_multitrack_timeline()
        total, boxes, _, _ = self.funcs["_range_scope"](parsed, {"segments": []}, [], [], 6, 36)
        self.assertEqual(total, 72)
        # clip_a (0), clip_b (1), overlay (3); clip_c (2) is outside [6, 36)
        self.assertEqual(boxes, {0, 1, 3})


class RequestVideoBuildAndServiceForwardingTest(unittest.TestCase):
    def test_request_video_build_range_readiness_and_cache_isolation(self):
        parsed = _make_single_track_timeline((24, 24, 24))
        with tempfile.TemporaryDirectory() as tmp:
            seg1_path = os.path.join(tmp, "seg_1.mp4")
            Path(seg1_path).write_bytes(b"fake-mp4-1")
            manifest = {
                "segments": [
                    {
                        "index": 1,
                        "stem": "seg_1",
                        "frames": 24,
                        "context_frames": 0,
                        "video": {"file": "seg_1.mp4", "fps": 24},
                        "timeline": {"box": "box_1"},
                    }
                ],
                "full_video": {"file": "seq_full.mp4", "sources": "cached-full-fp"},
            }
            rebuild_calls = []

            class _FakeLock:
                def __enter__(self): return None
                def __exit__(self, *a): return False

            fake_continuity = types.SimpleNamespace(
                BUILDING="building",
                sequence_lock=lambda folder: _FakeLock(),
                sequence_read_lock=lambda folder: _FakeLock(),
                rebuild_full_video=lambda *a, **kw: (rebuild_calls.append((a, kw)), "building")[1],
                full_video_state=lambda folder, kind="full": {"building": True, "error": None},
            )
            fake_store = types.SimpleNamespace(
                load_manifest=lambda folder: json.loads(json.dumps(manifest)),
                align=lambda m, ids: False,
                write_manifest=lambda folder, m: None,
                placed=lambda m, count: [e for e in m["segments"] if 1 <= e["index"] <= count],
                has_segment_latents=lambda folder, e: True,
                played_frames=_FakeStore.played_frames,
                current_full_video=lambda *a, **kw: None,
            )
            fake_stacks = types.SimpleNamespace(
                _box_source_take=lambda p, i: None,
                _box_freeze=lambda p, i: None,
                has_clip_edits=lambda p, i: False,
                waiting=lambda *a, **kw: [],
            )
            fake_bridges = types.SimpleNamespace(
                settings=lambda *a, **kw: {},
                splice=lambda *a, **kw: [],
                spliced=lambda *a, **kw: [],
            )
            fake_audio_tracks = types.SimpleNamespace(
                marked=lambda p, ref: [],
                soundtrack_sources=lambda st: (),
            )
            fake_media = types.SimpleNamespace(
                delivery_fingerprint_key=delivery.delivery_fingerprint_key,
            )
            fake_ct = types.SimpleNamespace(fingerprint_payload=lambda x: ())
            sys.modules["h3_continuity.cut_transitions"] = fake_ct
            fake_service = types.SimpleNamespace(authorize_sequence=lambda *a, **kw: None)
            sys.modules["h3_continuity.timeline_api"] = types.ModuleType("h3_continuity.timeline_api")
            sys.modules["h3_continuity.timeline_api.service"] = fake_service

            ns = {
                "os": os,
                "FULL_VIDEO_CRF": 16,
                "rules": timeline,
                "store": fake_store,
                "continuity": fake_continuity,
                "stacks": fake_stacks,
                "bridges": fake_bridges,
                "audio_tracks": fake_audio_tracks,
                "media": fake_media,
                "track_output": types.SimpleNamespace(),
                "replacement_candidates": types.SimpleNamespace(takes=lambda *a, **kw: None),
                "replacement_states": lambda *a, **kw: ([], [], ""),
                "_check_cancelled": lambda c: None,
                "read_request": lambda body: (parsed, tmp, {}, 0),
                "status_test": lambda *a, **kw: (lambda idx, entry: idx == 0, lambda idx, entry: ""),
                "_missing_media_error": lambda p, m: f"missing {sorted(m)}",
                "_status": lambda *a, **kw: {"ok": True},
                "_finish_status_timed_text": lambda status, parsed, context: status,
            }
            funcs = _extract_functions("h3_continuity/timeline_node.py", ["_range_scope", "request_video_build"], ns)
            req_build = funcs["request_video_build"]

            # 1. Full timeline export fails because clip 2 & 3 are unrendered
            res_full = req_build({"name": "demo", "quality": "master"})
            self.assertFalse(res_full["ok"])
            self.assertIn("Render every clip", res_full["error"])
            self.assertEqual(len(rebuild_calls), 0)

            # 2. Range [0, 24) covers only rendered clip 1 -> succeeds without blocking on clips 2 & 3!
            res_range_ok = req_build({"name": "demo", "quality": "master", "in_frame": 0, "out_frame": 24})
            self.assertTrue(res_range_ok["ok"], res_range_ok)
            self.assertEqual(len(rebuild_calls), 1)
            _, kw = rebuild_calls[0]
            self.assertEqual(kw["delivery"]["in_frame"], 0)
            self.assertEqual(kw["delivery"]["out_frame"], 24)
            self.assertFalse(kw["delivery"]["is_default_mp4"])
            self.assertFalse(kw["loop_trim"])
            # Cached full_video record stays untouched
            self.assertEqual(manifest["full_video"]["sources"], "cached-full-fp")

            # 3. Range [12, 36) overlaps unrendered clip 2 -> fails naming clip 2 without starting encode
            res_range_blocked = req_build({"name": "demo", "quality": "master", "in_frame": 12, "out_frame": 36})
            self.assertFalse(res_range_blocked["ok"])
            self.assertIn("clip 2 (box_2)", res_range_blocked["error"])
            self.assertEqual(len(rebuild_calls), 1)

            # 4. Range exceeding timeline length -> fails with clear bounds error
            res_range_oob = req_build({"name": "demo", "quality": "master", "in_frame": 0, "out_frame": 99})
            self.assertFalse(res_range_oob["ok"])
            self.assertIn("exceeds timeline length", res_range_oob["error"])
            self.assertEqual(len(rebuild_calls), 1)


if __name__ == "__main__":
    unittest.main()
