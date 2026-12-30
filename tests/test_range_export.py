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
    import importlib
    if "h3_continuity" not in sys.modules:
        pkg = types.ModuleType("h3_continuity")
        pkg.__path__ = [str(REPO_ROOT / "h3_continuity")]
        sys.modules["h3_continuity"] = pkg
    if "h3_continuity.layers" not in sys.modules:
        try:
            importlib.import_module("h3_continuity.layers")
        except Exception:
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
        try:
            importlib.import_module("h3_continuity.still_scene")
        except Exception:
            _still_scene = types.ModuleType("h3_continuity.still_scene")
            _still_scene.validate = lambda *a, **kw: None
            sys.modules["h3_continuity.still_scene"] = _still_scene
    if "h3_continuity.reference_assets" not in sys.modules:
        try:
            importlib.import_module("h3_continuity.reference_assets")
        except Exception:
            _ref_assets = types.ModuleType("h3_continuity.reference_assets")
            _ref_assets.validate = lambda *a, **kw: None
            _ref_assets.native_prompt = lambda *a, **kw: ""
            sys.modules["h3_continuity.reference_assets"] = _ref_assets


_ensure_stub_pkg()
delivery = _load_module("h3_continuity.delivery", "h3_continuity/delivery.py")
timing = _load_module("h3_continuity.timing", "h3_continuity/timing.py")
timeline = _load_module("h3_continuity.timeline", "h3_continuity/timeline.py")
tracks = _load_module("h3_continuity.tracks", "h3_continuity/tracks.py")
audio_windows = _load_module("h3_continuity.audio_windows", "h3_continuity/audio_windows.py")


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
            [
                "_prev_segment_for",
                "_entry_trim_bounds",
                "_cover_for_box",
                "ordered_parts",
                "_slice_parts_to_range",
                "_leading_movie_frames",
                "_virtual_parts_for_range",
                "_ordered_parts_for_range",
                "audio_parts",
            ],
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

    def test_slice_strictly_after_inserting_bridge_preserves_offsets(self):
        # Concrete repro: [box_1: 24f] [insert_bridge before box_2: 12f] [box_2: 24f] (total 60f)
        parsed = _make_single_track_timeline((24, 24))
        # Only box_2 is rendered; box_1 is unrendered and range_spliced is [] because bridge ends at 36 == in_frame
        manifest = {"segments": [self._seg(2, "box_2", 24)]}
        insert_bridge = {
            "box": "box_2",
            "stem": "br_2",
            "frames": 12,
            "context_frames": 0,
            "video": {"file": "br_2.mp4", "fps": 24},
            "timeline": {"mode": "insert", "box": "box_2"},
        }
        parts = self.funcs["_ordered_parts_for_range"](
            manifest, [], (), 36, 60, timeline=parsed, layout_spliced=[insert_bridge]
        )
        self.assertEqual(len(parts), 1)
        self.assertEqual((parts[0][0]["index"], parts[0][1], parts[0][2], parts[0][3]), (2, 0, 24, False))

        sub_parts = self.funcs["_ordered_parts_for_range"](
            manifest, [], (), 40, 52, timeline=parsed, layout_spliced=[insert_bridge]
        )
        self.assertEqual(len(sub_parts), 1)
        self.assertEqual((sub_parts[0][0]["index"], sub_parts[0][1], sub_parts[0][2], sub_parts[0][3]), (2, 4, 12, False))

    def test_continuous_soundtrack_uses_leading_movie_offset_single_track(self):
        # Layout: [box_1: 24f] [insert_bridge: 12f] [box_2: 24f] [box_3: 24f] (total 84f output, 72f movie)
        parsed = _make_single_track_timeline((24, 24, 24))
        manifest = {"segments": [self._seg(2, "box_2", 24), self._seg(3, "box_3", 24)]}
        insert_bridge = {
            "box": "box_2",
            "stem": "br_2",
            "frames": 12,
            "context_frames": 0,
            "video": {"file": "br_2.mp4", "fps": 24},
            "timeline": {"mode": "insert", "box": "box_2"},
        }
        # Range [48, 72): second half of box_2 (12f) + first half of box_3 (12f).
        # Leading frames before 48: box_1 (24f movie) + insert_bridge (12f inserted, NOT movie) + box_2[0..12] (12f movie) = 36 movie frames (1.5s).
        vparts = self.funcs["_virtual_parts_for_range"](
            manifest, [], (), timeline=parsed, layout_spliced=[insert_bridge]
        )
        ordered = self.funcs["_slice_parts_to_range"](vparts, 48, 72)
        movie_offset = self.funcs["_leading_movie_frames"](vparts, 48)
        self.assertEqual(movie_offset, 36)

        parts = self.funcs["audio_parts"](manifest, ordered, timeline=parsed)
        clip = {"slot": "audio1", "start": 0.0, "source_start": 0.5, "duration": 3.0}
        windows = audio_windows.on_output(clip, audio_windows.resolve(clip, []), parts, movie_offset=movie_offset)
        self.assertEqual(len(windows), 1)
        self.assertAlmostEqual(windows[0]["start"], 0.0)
        self.assertAlmostEqual(windows[0]["source_start"], 2.0)  # 0.5 + 36/24
        self.assertAlmostEqual(windows[0]["duration"], 1.0)

        # Continuous clip starting inside the sliced range (at movie t=1.75s = frame 42)
        late_clip = {"slot": "audio2", "start": 1.75, "source_start": 0.2, "duration": 2.0}
        late_windows = audio_windows.on_output(
            late_clip, audio_windows.resolve(late_clip, []), parts, movie_offset=movie_offset
        )
        self.assertEqual(len(late_windows), 1)
        self.assertAlmostEqual(late_windows[0]["start"], 0.25)  # 1.75 - 1.50
        self.assertAlmostEqual(late_windows[0]["source_start"], 0.2)
        self.assertAlmostEqual(late_windows[0]["duration"], 0.75)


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
            ["_trim_offset", "_clip_disabled", "_placements_by_id", "_entries", "_active_inserting_bridges", "edit_list"],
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
        track_funcs = _extract_functions("h3_continuity/track_output.py", ["_trim_offset", "_clip_disabled", "_placements_by_id", "_entries", "_active_inserting_bridges", "edit_list"], track_ns)
        fake_track_output = types.SimpleNamespace(
            edit_list=track_funcs["edit_list"],
            _entries=track_funcs["_entries"],
            _active_inserting_bridges=track_funcs["_active_inserting_bridges"],
        )
        ns = {
            "rules": timeline,
            "store": _FakeStore,
            "track_output": fake_track_output,
        }
        cls.funcs = _extract_functions("h3_continuity/timeline_node.py", ["_track_inserting_bridges", "_range_scope"], ns)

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

    def test_range_scope_multitrack_active_vs_inactive_inserting_bridge(self):
        doc = {
            "version": 1,
            "requires": ["timeline-tracks-1"],
            "tracks": [{"id": "v1", "type": "video", "name": "V1"}],
            "boxes": [
                {"id": "clip_a", "track": "v1", "start": 0, "frames": 24, "cut": True, "exact": True, "prompt": "a"},
                {"id": "clip_b", "track": "v1", "start": 24, "frames": 24, "cut": True, "exact": True, "prompt": "b"},
            ],
            "bridges": [{"before": "clip_b", "frames": 12, "mode": "insert"}],
        }
        parsed = timeline.parse(json.dumps(doc))
        br_entry = {"box": "clip_b", "frames": 12, "context_frames": 0, "timeline": {"mode": "insert"}}
        manifest = {"segments": [], "bridges": [br_entry]}

        # Unrendered/inactive (spliced=[]): total_frames == 48, [24, 48) covers clip_b (1)
        total_inact, boxes_inact, spliced_inact, _ = self.funcs["_range_scope"](parsed, manifest, [], [], 24, 48)
        self.assertEqual(total_inact, 48)
        self.assertEqual(boxes_inact, {1})
        self.assertEqual(spliced_inact, [])

        # Active (spliced=[br_entry]): total_frames == 60, [36, 60) covers clip_b (1), [24, 36) covers bridge
        total_act, boxes_act, spliced_act, _ = self.funcs["_range_scope"](parsed, manifest, [br_entry], [], 24, 36)
        self.assertEqual(total_act, 60)
        self.assertEqual(boxes_act, set())
        self.assertEqual([e["box"] for e in spliced_act], ["clip_b"])

    def test_range_scope_strictly_after_inserting_bridge(self):
        parsed = _make_single_track_timeline((24, 24))
        insert_bridge = {
            "box": "box_2",
            "stem": "br_2",
            "frames": 12,
            "context_frames": 0,
            "video": {"file": "br_2.mp4", "fps": 24},
            "timeline": {"mode": "insert", "box": "box_2"},
        }
        total, boxes, range_spliced, _ = self.funcs["_range_scope"](
            parsed, {"segments": []}, [insert_bridge], [], 36, 60
        )
        self.assertEqual(total, 60)
        self.assertEqual(boxes, {1})
        self.assertEqual(range_spliced, [])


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
            fake_service = types.SimpleNamespace(authorize_sequence=lambda *a, **kw: None)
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
                "_invalidate_disk_bytes_cache": lambda folder: None,
                "read_request": lambda body: (parsed, tmp, {}, 0),
                "status_test": lambda *a, **kw: (lambda idx, entry: idx == 0, lambda idx, entry: ""),
                "_missing_media_error": lambda p, m: f"missing {sorted(m)}",
                "_status": lambda *a, **kw: {"ok": True},
                "_finish_status_timed_text": lambda status, parsed, context: status,
            }
            with mock.patch.dict(sys.modules, {
                "h3_continuity.cut_transitions": fake_ct,
                "h3_continuity.timeline_api": types.ModuleType("h3_continuity.timeline_api"),
                "h3_continuity.timeline_api.service": fake_service,
            }):
                funcs = _extract_functions("h3_continuity/timeline_node.py", ["_track_inserting_bridges", "_range_scope", "request_video_build"], ns)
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

    def test_request_video_build_passes_layout_spliced_for_earlier_inserting_bridge(self):
        parsed = _make_single_track_timeline((24, 24))
        insert_bridge = {
            "box": "box_2",
            "stem": "br_2",
            "frames": 12,
            "context_frames": 0,
            "video": {"file": "br_2.mp4", "fps": 24},
            "timeline": {"mode": "insert", "box": "box_2"},
        }
        with tempfile.TemporaryDirectory() as tmp:
            Path(os.path.join(tmp, "seg_2.mp4")).write_bytes(b"fake-mp4-2")
            manifest = {
                "segments": [
                    {
                        "index": 2,
                        "stem": "seg_2",
                        "frames": 24,
                        "context_frames": 0,
                        "video": {"file": "seg_2.mp4", "fps": 24},
                        "timeline": {"box": "box_2"},
                    }
                ],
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
                splice=lambda *a, **kw: ["br_2"],
                spliced=lambda *a, **kw: [insert_bridge],
            )
            fake_audio_tracks = types.SimpleNamespace(
                marked=lambda p, ref: [],
                soundtrack_sources=lambda st: (),
            )
            fake_media = types.SimpleNamespace(delivery_fingerprint_key=delivery.delivery_fingerprint_key)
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
                "_invalidate_disk_bytes_cache": lambda folder: None,
                "read_request": lambda body: (parsed, tmp, {}, 0),
                "status_test": lambda *a, **kw: (lambda idx, entry: idx == 1, lambda idx, entry: ""),
                "_missing_media_error": lambda p, m: f"missing {sorted(m)}",
                "_status": lambda *a, **kw: {"ok": True},
                "_finish_status_timed_text": lambda status, parsed, context: status,
            }
            with mock.patch.dict(sys.modules, {
                "h3_continuity.cut_transitions": types.SimpleNamespace(fingerprint_payload=lambda x: ()),
                "h3_continuity.timeline_api": types.ModuleType("h3_continuity.timeline_api"),
                "h3_continuity.timeline_api.service": types.SimpleNamespace(authorize_sequence=lambda *a, **kw: None),
            }):
                funcs = _extract_functions("h3_continuity/timeline_node.py", ["_track_inserting_bridges", "_range_scope", "request_video_build"], ns)
                res = funcs["request_video_build"]({"name": "demo", "quality": "master", "in_frame": 36, "out_frame": 60})
                self.assertTrue(res["ok"], res)
                self.assertEqual(len(rebuild_calls), 1)
                args, kw = rebuild_calls[0]
                # Positional arg 4 is use_spliced (empty for range fingerprinting); layout_spliced preserves insert_bridge.
                self.assertEqual(args[4], [])
                self.assertEqual(kw["layout_spliced"], [insert_bridge])

    def test_multitrack_assemble_rows_audio_passes_movie_offset_for_continuous_soundtrack(self):
        doc = {
            "version": 1,
            "requires": ["timeline-tracks-1"],
            "tracks": [{"id": "v1", "type": "video", "name": "V1"}],
            "boxes": [
                {"id": "clip_a", "track": "v1", "start": 0, "frames": 24, "cut": True, "exact": True, "prompt": "a"},
                {"id": "clip_b", "track": "v1", "start": 24, "frames": 24, "cut": True, "exact": True, "prompt": "b"},
                {"id": "clip_c", "track": "v1", "start": 48, "frames": 24, "cut": True, "exact": True, "prompt": "c"},
            ],
            "bridges": [{"before": "clip_b", "frames": 12, "mode": "insert"}],
        }
        parsed = timeline.parse(json.dumps(doc))
        # Output layout: clip_a [0,24), insert_bridge [24,36), clip_b [36,60), clip_c [60,84)
        # Range [48, 72): movie_offset should be 36 (24 from clip_a + 12 from clip_b[0..12], skipping bridge).
        st_clip = {"slot": "audio1", "start": 0.0, "source_start": 0.25, "duration": 3.0}
        audio_calls = []
        stem_calls = []
        fake_audio_tracks = types.SimpleNamespace(
            marked=lambda p, ref: [st_clip],
            soundtrack_audio=lambda st, cov, **kw: (audio_calls.append((st, cov, kw)), ("st", 48000))[1],
            soundtrack_slot_audios=lambda st, cov, **kw: (stem_calls.append((st, cov, kw)), {"audio1": ("st", 48000)})[1],
        )
        fake_media = types.SimpleNamespace(
            entry_audio_window=lambda *a, **kw: None,
            assemble_entry_audio=lambda *a, **kw: None,
            mix_audio_buses=lambda gen, st, **kw: st,
        )
        fake_ct = types.SimpleNamespace(
            by_before=lambda *a, **kw: {},
            is_audio_active=lambda *a, **kw: False,
        )
        ns = {
            "os": os,
            "tracks": tracks,
            "rules": timeline,
            "store": _FakeStore,
            "bridges": types.SimpleNamespace(layout=lambda *a, **kw: None),
            "audio_tracks": fake_audio_tracks,
            "media": fake_media,
            "cut_transitions": fake_ct,
        }
        funcs = _extract_functions(
            "h3_continuity/track_output.py",
            ["_trim_offset", "_clip_disabled", "_placements_by_id", "_entries", "_active_inserting_bridges", "edit_list", "_assemble_rows_audio"],
            ns,
        )
        manifest = {
            "segments": [],
            "bridges": [{"box": "clip_b", "frames": 12, "context_frames": 0, "timeline": {"mode": "insert"}}],
        }
        entries = funcs["_entries"](manifest)
        rows = funcs["edit_list"](parsed, manifest, in_frame=48, out_frame=72)
        funcs["_assemble_rows_audio"](
            "/tmp",
            parsed,
            manifest,
            entries,
            rows,
            spec={"in_frame": 48, "out_frame": 72, "audio_routing": "replace", "export_stems": True},
        )
        self.assertEqual(len(audio_calls), 1)
        self.assertEqual(len(stem_calls), 1)
        self.assertEqual(audio_calls[0][2]["movie_offset"], 36)
        self.assertEqual(stem_calls[0][2]["movie_offset"], 36)
        self.assertIs(stem_calls[0][2]["clip_protect"], True)
        funcs["_assemble_rows_audio"](
            "/tmp",
            parsed,
            manifest,
            entries,
            rows,
            spec={"in_frame": 48, "out_frame": 72, "audio_routing": "replace", "export_stems": True, "audio_clip_protection": False},
        )
        self.assertIs(stem_calls[1][2]["clip_protect"], False)
        windows = audio_windows.on_output(
            st_clip,
            audio_windows.resolve(st_clip, []),
            audio_calls[0][1],
            movie_offset=audio_calls[0][2]["movie_offset"],
        )
        self.assertEqual(len(windows), 1)
        self.assertAlmostEqual(windows[0]["start"], 0.0)
        self.assertAlmostEqual(windows[0]["source_start"], 1.75)  # 0.25 + 36/24
        self.assertAlmostEqual(windows[0]["duration"], 1.0)

        # Also verify clip_spans_on_output is called on full timeline coverage and shifted by -in_frame/24
        span_calls = []

        def fake_clip_spans(st, full_cov, *, output_offset_sec=0.0):
            span_calls.append((st, full_cov, output_offset_sec))
            return {"audio1": (0.0 - output_offset_sec, 3.5 - output_offset_sec)}

        fake_audio_tracks.clip_spans_on_output = fake_clip_spans
        funcs["_assemble_rows_audio"](
            "/tmp",
            parsed,
            manifest,
            entries,
            rows,
            spec={"in_frame": 48, "out_frame": 72, "audio_routing": "replace", "export_stems": True},
        )
        self.assertEqual(len(span_calls), 1)
        self.assertAlmostEqual(span_calls[0][2], 48 / 24.0)
        # Full coverage spans all 84 frames (clip_a 24 + bridge 12 + clip_b 24 + clip_c 24)
        self.assertEqual(sum(p["frames"] for p in span_calls[0][1]), 84)
        self.assertEqual(audio_calls[-1][2]["clip_spans"], {"audio1": (-2.0, 1.5)})
        self.assertEqual(stem_calls[-1][2]["clip_spans"], {"audio1": (-2.0, 1.5)})

        # With active_bridges=set(), the unrendered/inactive bridge does not shift movie_offset or full coverage
        rows_inactive = funcs["edit_list"](parsed, manifest, active_bridges=set(), in_frame=48, out_frame=72)
        funcs["_assemble_rows_audio"](
            "/tmp",
            parsed,
            manifest,
            entries,
            rows_inactive,
            spec={"in_frame": 48, "out_frame": 72, "audio_routing": "replace", "export_stems": True},
            active_bridges=set(),
        )
        self.assertEqual(audio_calls[-1][2]["movie_offset"], 48)
        self.assertEqual(sum(p["frames"] for p in span_calls[-1][1]), 72)

    def test_non_range_so_far_and_partial_preserve_full_box_windows_clip_spans(self):
        """Non-range so_far / partial / preview exports must compute clip_spans_on_output
        against the full timeline so box_windows fade-out spans are not prematurely truncated."""
        import copy
        import re

        # Extract real _unsliced_clip_span + clip_spans_on_output from audio_tracks.py
        at_funcs = _extract_functions(
            "h3_continuity/audio_tracks.py",
            ["_unsliced_clip_span", "clip_spans_on_output"],
            {"audio_windows": audio_windows},
        )
        real_clip_spans = at_funcs["clip_spans_on_output"]

        # 1) Multi-track track_output._assemble_rows_audio: so_far (truncated rows) and partial (cleared sources)
        doc = {
            "version": 1,
            "requires": ["timeline-tracks-1"],
            "tracks": [{"id": "v1", "type": "video", "name": "V1"}],
            "boxes": [
                {"id": "clip_a", "track": "v1", "start": 0, "frames": 24, "cut": True, "exact": True, "prompt": "a"},
                {"id": "clip_b", "track": "v1", "start": 24, "frames": 48, "cut": True, "exact": True, "prompt": "b"},
            ],
        }
        parsed = timeline.parse(json.dumps(doc))
        box_clip = {
            "slot": "audio1",
            "start": 0.0,
            "source_start": 0.0,
            "duration": 3.0,
            "fade_out_sec": 1.0,
            "windows": [
                {"box": "clip_a", "start": 0.0, "offset": 0.0, "source_start": 0.0, "duration": 1.0},
                {"box": "clip_b", "start": 1.0, "offset": 0.0, "source_start": 1.0, "duration": 2.0},
            ],
        }
        audio_calls = []
        fake_audio_tracks = types.SimpleNamespace(
            marked=lambda p, ref: [box_clip],
            clip_spans_on_output=real_clip_spans,
            soundtrack_audio=lambda st, cov, **kw: (audio_calls.append((st, cov, kw)), ("st", 48000))[1],
            soundtrack_slot_audios=lambda st, cov, **kw: {"audio1": ("st", 48000)},
        )
        fake_media = types.SimpleNamespace(
            entry_audio_window=lambda *a, **kw: None,
            assemble_entry_audio=lambda *a, **kw: None,
            mix_audio_buses=lambda gen, st, **kw: st,
        )
        fake_ct = types.SimpleNamespace(by_before=lambda *a, **kw: {}, is_audio_active=lambda *a, **kw: False)
        to_ns = {
            "os": os,
            "tracks": tracks,
            "rules": timeline,
            "store": _FakeStore,
            "bridges": types.SimpleNamespace(layout=lambda *a, **kw: None),
            "audio_tracks": fake_audio_tracks,
            "media": fake_media,
            "cut_transitions": fake_ct,
        }
        to_funcs = _extract_functions(
            "h3_continuity/track_output.py",
            ["_trim_offset", "_clip_disabled", "_placements_by_id", "_entries", "_active_inserting_bridges", "edit_list", "_assemble_rows_audio"],
            to_ns,
        )
        full_rows = to_funcs["edit_list"](parsed, {"segments": [], "bridges": []})
        # so_far truncates rows to only clip_a (24 frames = 1.0s)
        so_far_rows = [r for r in full_rows if r["outputEnd"] <= 24]
        self.assertEqual(len(so_far_rows), 1)
        to_funcs["_assemble_rows_audio"](
            "/tmp", parsed, {"segments": []}, {}, so_far_rows, spec={"audio_routing": "replace"}
        )
        self.assertEqual(audio_calls[-1][2]["clip_spans"], {"audio1": (0.0, 3.0)})

        # partial clears missing clip_b's sources (as _prepare_rows does for mode='partial')
        partial_rows = [
            full_rows[0],
            {**full_rows[1], "sources": [], "sound": None, "missing": "clip_b"},
        ]
        self.assertEqual(partial_rows[-1]["sources"], [])
        to_funcs["_assemble_rows_audio"](
            "/tmp", parsed, {"segments": []}, {}, partial_rows, spec={"audio_routing": "replace"}
        )
        self.assertEqual(audio_calls[-1][2]["clip_spans"], {"audio1": (0.0, 3.0)})

        # 2) Single-track nodes._plan_full_video: non-range _sofar.mp4 (len(segments) < len(timeline.boxes))
        st_timeline = _make_single_track_timeline((24, 48))
        st_box_clip = {
            "slot": "audio1",
            "start": 0.0,
            "source_start": 0.0,
            "duration": 3.0,
            "fade_out_sec": 1.0,
            "windows": [
                {"box": "box_1", "start": 0.0, "offset": 0.0, "source_start": 0.0, "duration": 1.0},
                {"box": "box_2", "start": 1.0, "offset": 0.0, "source_start": 1.0, "duration": 2.0},
            ],
        }
        partial_manifest = {
            "segments": [
                {
                    "index": 1,
                    "stem": "seg_1",
                    "frames": 24,
                    "context_frames": 0,
                    "video": {"file": "seg_1.mp4", "fps": 24},
                    "timeline": {"box": "box_1"},
                }
            ]
        }
        nodes_ns = {
            "copy": copy,
            "re": re,
            "timing": timing,
            "store": types.SimpleNamespace(
                played_frames=_FakeStore.played_frames,
                full_video_fingerprint=lambda *a, **kw: "fp-sofar",
            ),
            "audio_tracks": types.SimpleNamespace(
                soundtrack_sources=lambda st: [],
                clip_spans_on_output=real_clip_spans,
                named=lambda st: "",
            ),
            "media": types.SimpleNamespace(
                resolve_delivery_spec=delivery.resolve_delivery_spec,
                delivery_fingerprint_key=delivery.delivery_fingerprint_key,
            ),
            "_not_rebuilt": lambda e: str(e),
            "_plural": lambda n, w: f"{n} {w}",
            "_video_seams": lambda folder, ordered: [None] * len(ordered),
            "_video_transitions": lambda ordered, tl: [None] * len(ordered),
            "_video_windows": lambda folder, ordered: [],
            "_prev_segment_for": lambda *a, **kw: None,
        }
        with mock.patch.dict(sys.modules, {
            "h3_continuity.cut_transitions": types.SimpleNamespace(fingerprint_payload=lambda x: ()),
            "h3_continuity.export_seams": types.SimpleNamespace(
                seams_signature=lambda *a, **kw: None,
                boundaries_from_ordered_parts=lambda *a, **kw: [],
            ),
        }):
            nodes_funcs = _extract_functions(
                "h3_continuity/nodes.py",
                [
                    "ordered_parts",
                    "_entry_trim_bounds",
                    "_cover_for_box",
                    "_virtual_parts_for_range",
                    "audio_parts",
                    "_virtual_audio_parts",
                    "_plan_full_video",
                ],
                nodes_ns,
            )
            plan, note = nodes_funcs["_plan_full_video"](
                "/tmp",
                "demo",
                partial_manifest,
                16,
                [],
                [st_box_clip],
                [],
                defer_audio=True,
                timeline=st_timeline,
            )
        self.assertEqual(note, "")
        self.assertIsNotNone(plan)
        # plan["_deferred_audio"][6] is soundtrack_clip_spans; must span full 3.0s (box_1 + box_2), not 1.0s
        self.assertEqual(plan["_deferred_audio"][6], {"audio1": (0.0, 3.0)})

    def test_single_track_request_export_stems_slices_range_and_passes_movie_offset(self):
        import copy as _copy
        import re as _re
        parsed = _make_single_track_timeline((24, 24, 24))
        insert_bridge = {
            "box": "box_2",
            "stem": "br_2",
            "frames": 12,
            "context_frames": 0,
            "video": {"file": "br_2.mp4", "fps": 24},
            "timeline": {"mode": "insert", "box": "box_2"},
        }
        # Output layout: box_1 [0, 24), insert_bridge [24, 36), box_2 [36, 60), box_3 [60, 84)
        # Range [42, 66): 24 frames (18f of box_2 starting at 6 + 6f of box_3 starting at 0)
        # movie_offset = 24 (box_1) + 6 (leading box_2) = 30 (skipping 12f inserting bridge)
        with tempfile.TemporaryDirectory() as tmp:
            manifest = {
                "segments": [
                    {"index": 1, "stem": "seg_1", "frames": 24, "context_frames": 0, "video": {"file": "seg_1.mp4", "fps": 24}, "timeline": {"box": "box_1"}},
                    {"index": 2, "stem": "seg_2", "frames": 24, "context_frames": 0, "video": {"file": "seg_2.mp4", "fps": 24}, "timeline": {"box": "box_2"}},
                    {"index": 3, "stem": "seg_3", "frames": 24, "context_frames": 0, "video": {"file": "seg_3.mp4", "fps": 24}, "timeline": {"box": "box_3"}},
                ],
            }
            node_funcs = _extract_functions(
                "h3_continuity/nodes.py",
                [
                    "_prev_segment_for",
                    "_entry_trim_bounds",
                    "_cover_for_box",
                    "ordered_parts",
                    "_slice_parts_to_range",
                    "_leading_movie_frames",
                    "_virtual_parts_for_range",
                    "audio_parts",
                    "_virtual_audio_parts",
                ],
                {"store": _FakeStore, "timeline": timeline, "re": _re},
            )
            at_funcs = _extract_functions(
                "h3_continuity/audio_tracks.py",
                ["_unsliced_clip_span", "clip_spans_on_output"],
                {"audio_windows": audio_windows},
            )
            assembled_calls = []

            class _FakeLock:
                def __enter__(self): return None
                def __exit__(self, *a): return False

            def _fake_assemble_routed_audio(folder, soundtrack, parts_for_st, ordered, **kw):
                assembled_calls.append((ordered, kw))
                total_frames = sum(p[2] for p in ordered)
                samples = total_frames * 2000  # 48000 / 24 = 2000 samples per frame
                return (samples, samples, {"audio1": samples})

            fake_continuity = types.SimpleNamespace(
                sequence_read_lock=lambda folder: _FakeLock(),
                ordered_parts=node_funcs["ordered_parts"],
                _virtual_parts_for_range=node_funcs["_virtual_parts_for_range"],
                _slice_parts_to_range=node_funcs["_slice_parts_to_range"],
                _leading_movie_frames=node_funcs["_leading_movie_frames"],
                audio_parts=node_funcs["audio_parts"],
                _virtual_audio_parts=node_funcs["_virtual_audio_parts"],
                _assemble_routed_audio=_fake_assemble_routed_audio,
            )
            fake_store = types.SimpleNamespace(
                load_manifest=lambda folder: _copy.deepcopy(manifest),
                align=lambda m, ids: False,
                placed=lambda m, count: [e for e in m["segments"] if 1 <= e["index"] <= count],
                has_segment_latents=lambda folder, e: True,
                played_frames=_FakeStore.played_frames,
            )
            fake_stacks = types.SimpleNamespace(
                _box_source_take=lambda p, i: None,
                _box_freeze=lambda p, i: None,
                has_clip_edits=lambda p, i: False,
                waiting=lambda *a, **kw: [],
            )
            fake_bridges = types.SimpleNamespace(
                settings=lambda *a, **kw: {},
                splice=lambda *a, **kw: ["br_2"],
                spliced=lambda *a, **kw: [insert_bridge],
            )
            # Box-attached soundtrack clip spanning box_1 (1s) + box_2 (1s) + box_3 (1s) across the 12f (0.5s) insert bridge.
            # On the full output timeline, clip starts at 0.0s and ends at 3.5s (1.0 + 0.5 bridge + 1.0 + 1.0).
            box_clip = {
                "slot": "audio1",
                "start": 0.0,
                "source_start": 0.0,
                "duration": 3.0,
                "fade_in_sec": 1.0,
                "fade_out_sec": 1.0,
                "windows": [
                    {"box": "box_1", "start": 0.0, "offset": 0.0, "source_start": 0.0, "duration": 1.0},
                    {"box": "box_2", "start": 1.0, "offset": 0.0, "source_start": 1.0, "duration": 1.0},
                    {"box": "box_3", "start": 2.0, "offset": 0.0, "source_start": 2.0, "duration": 1.0},
                ],
            }
            fake_audio_tracks = types.SimpleNamespace(
                marked=lambda p, ref: [box_clip],
                clip_spans_on_output=at_funcs["clip_spans_on_output"],
            )
            _p_tapi = mock.patch.dict(
                sys.modules,
                {
                    "h3_continuity.timeline_api": types.ModuleType("h3_continuity.timeline_api"),
                    "h3_continuity.timeline_api.service": types.SimpleNamespace(
                        authorize_sequence=lambda *a, **kw: None
                    ),
                },
            )
            _p_tapi.start()
            self.addCleanup(_p_tapi.stop)

            delivery_mod = sys.modules.get("h3_continuity.delivery", delivery)
            orig_export_stems = delivery_mod.export_audio_stems
            try:
                delivery_mod.export_audio_stems = lambda folder, name, *, generated, soundtrack_slots, mixed, stem_format: [
                    {"role": "generated", "file": f"{name}_stem_generated.{stem_format}", "samples": generated, "sample_rate": 48000, "channels": 2, "format": stem_format},
                    {"role": "mix", "file": f"{name}_stem_mix.{stem_format}", "samples": mixed, "sample_rate": 48000, "channels": 2, "format": stem_format},
                ]
                ns = {
                    "os": os,
                    "copy": _copy,
                    "FULL_VIDEO_CRF": 16,
                    "rules": timeline,
                    "timing": timing,
                    "store": fake_store,
                    "continuity": fake_continuity,
                    "stacks": fake_stacks,
                    "bridges": fake_bridges,
                    "audio_tracks": fake_audio_tracks,
                    "track_output": types.SimpleNamespace(),
                    "replacement_candidates": types.SimpleNamespace(takes=lambda *a, **kw: None),
                    "replacement_states": lambda *a, **kw: ([], [], ""),
                    "_check_cancelled": lambda c: None,
                    "read_request": lambda body: (parsed, tmp, {}, 0),
                    "status_test": lambda *a, **kw: (lambda idx, entry: True, lambda idx, entry: ""),
                    "_prune_standalone_stems": lambda *a, **kw: None,
                    "_invalidate_disk_bytes_cache": lambda folder: None,
                    "_view": lambda name, filename, tag: {"filename": filename, "subfolder": name, "type": "output"},
                }
                funcs = _extract_functions("h3_continuity/timeline_node.py", ["_track_inserting_bridges", "_range_scope", "request_export_stems"], ns)
                res = funcs["request_export_stems"]({
                    "name": "demo",
                    "stem_format": "wav",
                    "audio_routing": "mix",
                    "in_frame": 42,
                    "out_frame": 66,
                })
                self.assertTrue(res["ok"], res)
                self.assertEqual(res["in_frame"], 42)
                self.assertEqual(res["out_frame"], 66)
                self.assertEqual(len(assembled_calls), 1)
                ordered, kw = assembled_calls[0]
                self.assertEqual([(p[0]["index"], p[1], p[2]) for p in ordered], [(2, 6, 18), (3, 0, 6)])
                self.assertEqual(kw["movie_offset"], 30)
                self.assertFalse(kw["loop_wrap"])
                # Unsliced full span is (0.0, 3.5); shifted by -42/24 (-1.75s) -> (-1.75, 1.75)
                self.assertEqual(kw["clip_spans"], {"audio1": (-1.75, 1.75)})
                self.assertEqual(res["stems"][0]["samples"], 24 * 2000)

                # Range [48, 72) (after 12f inserted bridge): full span (0.0, 3.5) shifted by -2.0s -> (-2.0, 1.5)
                res_after = funcs["request_export_stems"]({
                    "name": "demo",
                    "stem_format": "wav",
                    "audio_routing": "mix",
                    "in_frame": 48,
                    "out_frame": 72,
                })
                self.assertTrue(res_after["ok"], res_after)
                self.assertEqual(assembled_calls[-1][1]["clip_spans"], {"audio1": (-2.0, 1.5)})

                # Range [0, 24) (before 12f inserted bridge): full span (0.0, 3.5) shifted by 0.0s -> (0.0, 3.5)
                res_before = funcs["request_export_stems"]({
                    "name": "demo",
                    "stem_format": "wav",
                    "audio_routing": "mix",
                    "in_frame": 0,
                    "out_frame": 24,
                })
                self.assertTrue(res_before["ok"], res_before)
                self.assertEqual(assembled_calls[-1][1]["clip_spans"], {"audio1": (0.0, 3.5)})

                # Non-range full export preserves unsliced span (0.0, 3.5)
                res_full = funcs["request_export_stems"]({
                    "name": "demo",
                    "stem_format": "wav",
                    "audio_routing": "mix",
                })
                self.assertTrue(res_full["ok"], res_full)
                self.assertEqual(assembled_calls[-1][1]["clip_spans"], {"audio1": (0.0, 3.5)})

                # Out-of-bounds range is rejected cleanly before assembling audio
                oob = funcs["request_export_stems"]({
                    "name": "demo",
                    "stem_format": "wav",
                    "in_frame": 10,
                    "out_frame": 200,
                })
                self.assertFalse(oob["ok"])
                self.assertIn("exceeds timeline length", oob["error"])
                self.assertEqual(len(assembled_calls), 4)
            finally:
                delivery_mod.export_audio_stems = orig_export_stems

    def test_request_export_interchange_coordinates_range_with_bundled_stems(self):
        import copy as _copy
        parsed = _make_single_track_timeline((24, 24, 24))
        with tempfile.TemporaryDirectory() as tmp:
            # Create media for box_1 and box_2; leave box_3 unrendered (outside [12, 36))
            for fn in ("seg_1.mp4", "seg_2.mp4"):
                with open(os.path.join(tmp, fn), "wb") as fh:
                    fh.write(b"x")
            manifest = {
                "segments": [
                    {"index": 1, "stem": "seg_1", "frames": 24, "context_frames": 0, "video": {"file": "seg_1.mp4", "fps": 24}, "timeline": {"box": "box_1"}},
                    {"index": 2, "stem": "seg_2", "frames": 24, "context_frames": 0, "video": {"file": "seg_2.mp4", "fps": 24}, "timeline": {"box": "box_2"}},
                ],
            }
            stem_calls = []
            ic_calls = []
            waiting_calls = []

            class _FakeLock:
                def __enter__(self): return None
                def __exit__(self, *a): return False

            nle_ic = _load_module("h3_continuity.nle_interchange", "h3_continuity/nle_interchange.py")
            orig_export_ic = nle_ic.export_interchange
            try:
                def _fake_export_ic(*a, **kw):
                    ic_calls.append(kw)
                    return {
                        "format": "fcpxml",
                        "version": "1.11",
                        "filename": "demo_timeline.fcpxml",
                        "extension": ".fcpxml",
                        "mime_type": "application/xml",
                        "fps": 24.0,
                        "clips": 2,
                        "tracks": 1,
                        "transitions": 0,
                        "size": 123,
                        "in_frame": kw.get("in_frame"),
                        "out_frame": kw.get("out_frame"),
                    }

                nle_ic.export_interchange = _fake_export_ic
                _p_tapi = mock.patch.dict(
                    sys.modules,
                    {
                        "h3_continuity.timeline_api": types.ModuleType("h3_continuity.timeline_api"),
                        "h3_continuity.timeline_api.service": types.SimpleNamespace(
                            authorize_sequence=lambda *a, **kw: None
                        ),
                    },
                )
                _p_tapi.start()
                self.addCleanup(_p_tapi.stop)
                ns = {
                    "os": os,
                    "copy": _copy,
                    "rules": timeline,
                    "store": types.SimpleNamespace(
                        load_manifest=lambda folder: _copy.deepcopy(manifest),
                        align=lambda m, ids: False,
                        placed=lambda m, count: list(m.get("segments", []))[:count],
                        played_frames=_FakeStore.played_frames,
                    ),
                    "stacks": types.SimpleNamespace(
                        TakeIndex=lambda folder, cancelled=None: None,
                        waiting=lambda *a, **kw: (waiting_calls.append(kw.get("indices")), [])[1],
                        _box_freeze=lambda *a, **kw: None,
                        _box_source_take=lambda *a, **kw: None,
                        _box_audio_source_take=lambda *a, **kw: None,
                        _box_patches=lambda *a, **kw: [],
                    ),
                    "FULL_VIDEO_CRF": 18,
                    "continuity": types.SimpleNamespace(sequence_read_lock=lambda folder: _FakeLock()),
                    "bridges": types.SimpleNamespace(
                        settings=lambda *a, **kw: {},
                        splice=lambda *a, **kw: [],
                        spliced=lambda *a, **kw: [],
                    ),
                    "audio_tracks": types.SimpleNamespace(marked=lambda p, ref: []),
                    "_check_cancelled": lambda c: None,
                    "read_request": lambda body: (parsed, tmp, {"width": 1280, "height": 720}, 0),
                    "request_export_stems": lambda body, **kw: (
                        stem_calls.append(dict(body)),
                        {"ok": True, "stems": [{"role": "mix", "file": "demo_stem_mix.wav"}]},
                    )[1],
                    "_invalidate_disk_bytes_cache": lambda folder: None,
                    "_view": lambda name, filename, tag: {"filename": filename, "subfolder": name, "type": "output"},
                }
                funcs = _extract_functions("h3_continuity/timeline_node.py", ["_track_inserting_bridges", "_range_scope", "request_export_interchange"], ns)
                res = funcs["request_export_interchange"]({
                    "name": "demo",
                    "format": "fcpxml",
                    "include_stems": True,
                    "loudness_preset": "streaming_14",
                    "in_frame": 12,
                    "out_frame": 36,
                })
                self.assertTrue(res["ok"], res)
                self.assertEqual(res["in_frame"], 12)
                self.assertEqual(res["out_frame"], 36)
                # stacks.waiting scoped strictly to boxes overlapping [12, 36) -> {0, 1}, excluding unrendered box_3 (2)
                self.assertEqual(waiting_calls[-1], {0, 1})
                self.assertEqual(len(stem_calls), 1)
                self.assertEqual(stem_calls[0]["in_frame"], 12)
                self.assertEqual(stem_calls[0]["out_frame"], 36)
                self.assertEqual(stem_calls[0]["loudness_preset"], "streaming_14")
                self.assertEqual(len(ic_calls), 1)
                self.assertEqual(ic_calls[0]["in_frame"], 12)
                self.assertEqual(ic_calls[0]["out_frame"], 36)

                # Invalid range fails before calling request_export_stems
                bad = funcs["request_export_interchange"]({
                    "name": "demo",
                    "format": "fcpxml",
                    "include_stems": True,
                    "in_frame": 30,
                    "out_frame": 10,
                })
                self.assertFalse(bad["ok"])
                self.assertEqual(len(stem_calls), 1)

                # Range overlapping unrendered box_3 fails BEFORE calling request_export_stems (no destructive stem prune)
                unrendered = funcs["request_export_interchange"]({
                    "name": "demo",
                    "format": "fcpxml",
                    "include_stems": True,
                    "in_frame": 36,
                    "out_frame": 60,
                })
                self.assertFalse(unrendered["ok"])
                self.assertIn("no rendered video", unrendered["error"])
                self.assertEqual(len(stem_calls), 1)
            finally:
                nle_ic.export_interchange = orig_export_ic

    def test_multitrack_request_export_stems_validates_range_and_forwards_delivery(self):
        import copy as _copy
        parsed = _make_multitrack_timeline()
        with tempfile.TemporaryDirectory() as tmp:
            manifest = {
                "segments": [
                    {"index": 1, "stem": "seg_1", "frames": 24, "context_frames": 0, "video": {"file": "seg_1.mp4"}, "timeline": {"box": "b1"}},
                    {"index": 2, "stem": "seg_2", "frames": 24, "context_frames": 0, "video": {"file": "seg_2.mp4"}, "timeline": {"box": "b2"}},
                ],
            }
            assemble_calls = []

            class _FakeLock:
                def __enter__(self): return None
                def __exit__(self, *a): return False

            delivery_mod = sys.modules.get("h3_continuity.delivery", delivery)
            orig_export_stems = delivery_mod.export_audio_stems
            try:
                def _fake_export_stems(folder, name, **kw):
                    return [{"role": "mix", "format": "wav", "file": f"{name}_stem_mix.wav", "samples": 24 * 2000}]

                delivery_mod.export_audio_stems = _fake_export_stems

                def _fake_assemble_audio(folder, name, timeline, mf, crf, **kw):
                    assemble_calls.append(dict(kw))
                    return (object(), object(), [])

                _p_tapi = mock.patch.dict(
                    sys.modules,
                    {
                        "h3_continuity.timeline_api": types.ModuleType("h3_continuity.timeline_api"),
                        "h3_continuity.timeline_api.service": types.SimpleNamespace(
                            authorize_sequence=lambda *a, **kw: None
                        ),
                    },
                )
                _p_tapi.start()
                self.addCleanup(_p_tapi.stop)
                track_ns = {
                    "tracks": tracks,
                    "rules": timeline,
                    "store": _FakeStore,
                    "bridges": types.SimpleNamespace(layout=lambda *a, **kw: None),
                }
                track_funcs = _extract_functions(
                    "h3_continuity/track_output.py", ["_trim_offset", "_clip_disabled", "_placements_by_id", "_entries", "_active_inserting_bridges", "edit_list"], track_ns
                )
                ns = {
                    "os": os,
                    "copy": _copy,
                    "rules": timeline,
                    "store": types.SimpleNamespace(
                        load_manifest=lambda folder: _copy.deepcopy(manifest),
                        align=lambda m, ids: False,
                        placed=lambda m, count: list(m.get("segments", []))[:count],
                        has_segment_latents=lambda f, e: False,
                        played_frames=_FakeStore.played_frames,
                    ),
                    "track_output": types.SimpleNamespace(
                        edit_list=track_funcs["edit_list"],
                        assemble_audio=_fake_assemble_audio,
                    ),
                    "stacks": types.SimpleNamespace(
                        has_clip_edits=lambda p, i: False,
                        waiting=lambda *a, **kw: [],
                        substitute=lambda *a, **kw: (manifest, []),
                        _box_source_take=lambda p, i: None,
                        _box_freeze=lambda p, i: None,
                    ),
                    "FULL_VIDEO_CRF": 18,
                    "continuity": types.SimpleNamespace(sequence_read_lock=lambda folder: _FakeLock()),
                    "bridges": types.SimpleNamespace(
                        settings=lambda *a, **kw: {},
                        splice=lambda *a, **kw: [],
                        spliced=lambda *a, **kw: [],
                    ),
                    "replacement_candidates": types.SimpleNamespace(takes=lambda *a, **kw: None),
                    "replacement_states": lambda *a, **kw: (set(), [], ""),
                    "status_test": lambda *a, **kw: (lambda i, e: True, lambda i, e: []),
                    "audio_tracks": types.SimpleNamespace(marked=lambda p, ref: []),
                    "_check_cancelled": lambda c: None,
                    "read_request": lambda body: (parsed, tmp, {"width": 1280, "height": 720}, 0),
                    "_prune_standalone_stems": lambda *a, **kw: None,
                    "_invalidate_disk_bytes_cache": lambda folder: None,
                    "_view": lambda name, filename, tag: {"filename": filename, "subfolder": name, "type": "output"},
                }
                funcs = _extract_functions("h3_continuity/timeline_node.py", ["_track_inserting_bridges", "_range_scope", "request_export_stems"], ns)
                res = funcs["request_export_stems"]({
                    "name": "mt_demo",
                    "stem_format": "wav",
                    "in_frame": 12,
                    "out_frame": 36,
                })
                self.assertTrue(res["ok"], res)
                self.assertEqual(res["in_frame"], 12)
                self.assertEqual(res["out_frame"], 36)
                self.assertEqual(len(assemble_calls), 1)
                self.assertEqual(assemble_calls[0]["delivery"]["in_frame"], 12)
                self.assertEqual(assemble_calls[0]["delivery"]["out_frame"], 36)

                # Out-of-bounds range is rejected cleanly before calling track_output.assemble_audio
                oob = funcs["request_export_stems"]({
                    "name": "mt_demo",
                    "stem_format": "wav",
                    "in_frame": 12,
                    "out_frame": 999,
                })
                self.assertFalse(oob["ok"])
                self.assertIn("exceeds timeline length", oob["error"])
                self.assertEqual(len(assemble_calls), 1)
            finally:
                delivery_mod.export_audio_stems = orig_export_stems

    def test_multitrack_request_export_interchange_includes_occluded_v1_and_ignores_unrendered_bridge(self):
        import copy as _copy
        doc = {
            "version": 1,
            "requires": ["timeline-tracks-1"],
            "tracks": [
                {"id": "v1", "type": "video", "name": "V1"},
                {"id": "v2", "type": "video", "name": "V2"},
            ],
            "boxes": [
                {"id": "v1_a", "track": "v1", "start": 0, "frames": 24, "cut": True, "exact": True, "prompt": "a"},
                {"id": "v1_b", "track": "v1", "start": 24, "frames": 24, "cut": True, "exact": True, "prompt": "b"},
                {"id": "v1_c", "track": "v1", "start": 48, "frames": 24, "cut": True, "exact": True, "prompt": "c"},
                {"id": "v2_top", "track": "v2", "start": 24, "frames": 24, "cut": True, "exact": True, "prompt": "top"},
            ],
            # Unrendered insert bridge before v1_b: NOT in spliced, so it must NOT shift interchange range coordinates
            "bridges": [{"before": "v1_b", "frames": 12, "mode": "insert"}],
        }
        parsed = timeline.parse(json.dumps(doc))
        # Out-of-range v1_a has a layer; in-range occluded v1_b is frozen (index 1)
        parsed = _copy.copy(parsed)
        parsed.layers = {"v1_a": [{"id": "l1"}]}

        with tempfile.TemporaryDirectory() as tmp:
            for fn in ("v1_b.mp4", "v2_top.mp4"):
                with open(os.path.join(tmp, fn), "wb") as fh:
                    fh.write(b"x")
            manifest = {
                "segments": [
                    {"index": 1, "stem": "v1_a", "frames": 24, "context_frames": 0, "video": {"file": "v1_a.mp4", "fps": 24}, "timeline": {"box": "v1_a"}},
                    {"index": 2, "stem": "v1_b", "frames": 24, "context_frames": 0, "video": {"file": "v1_b.mp4", "fps": 24}, "timeline": {"box": "v1_b"}},
                    {"index": 3, "stem": "v1_c", "frames": 24, "context_frames": 0, "video": {"file": "v1_c.mp4", "fps": 24}, "timeline": {"box": "v1_c"}},
                    {"index": 4, "stem": "v2_top", "frames": 24, "context_frames": 0, "video": {"file": "v2_top.mp4", "fps": 24}, "timeline": {"box": "v2_top"}},
                ],
            }
            waiting_calls = []
            substitute_calls = []
            stem_calls = []

            class _FakeLock:
                def __enter__(self): return None
                def __exit__(self, *a): return False

            _load_module("h3_continuity.nle_interchange", "h3_continuity/nle_interchange.py")
            _p_tapi = mock.patch.dict(
                sys.modules,
                {
                    "h3_continuity.timeline_api": types.ModuleType("h3_continuity.timeline_api"),
                    "h3_continuity.timeline_api.service": types.SimpleNamespace(
                        authorize_sequence=lambda *a, **kw: None
                    ),
                },
            )
            _p_tapi.start()
            self.addCleanup(_p_tapi.stop)

            def _fake_substitute(fld, p, mf, cnt, crf=16, **kw):
                substitute_calls.append(dict(kw))
                return mf, []

            ns = {
                "os": os,
                "copy": _copy,
                "rules": timeline,
                "store": types.SimpleNamespace(
                    load_manifest=lambda folder: _copy.deepcopy(manifest),
                    align=lambda m, ids: False,
                    placed=lambda m, count: list(m.get("segments", []))[:count],
                    played_frames=_FakeStore.played_frames,
                ),
                "stacks": types.SimpleNamespace(
                    TakeIndex=lambda folder, cancelled=None: None,
                    waiting=lambda *a, **kw: (waiting_calls.append(kw.get("indices")), [])[1],
                    substitute=_fake_substitute,
                    # Mark occluded v1_b (index 1) as frozen so it must be discovered & substituted
                    _box_freeze=lambda p, i: {"source_frame": 0} if i == 1 else None,
                    _box_source_take=lambda *a, **kw: None,
                    _box_audio_source_take=lambda *a, **kw: None,
                    _box_patches=lambda *a, **kw: [],
                ),
                "FULL_VIDEO_CRF": 18,
                "continuity": types.SimpleNamespace(sequence_read_lock=lambda folder: _FakeLock()),
                "bridges": types.SimpleNamespace(
                    settings=lambda *a, **kw: {},
                    splice=lambda *a, **kw: [],
                    spliced=lambda *a, **kw: [],
                ),
                "audio_tracks": types.SimpleNamespace(marked=lambda p, ref: []),
                "_check_cancelled": lambda c: None,
                "read_request": lambda body: (parsed, tmp, {"width": 1280, "height": 720}, 0),
                "request_export_stems": lambda body, **kw: (
                    stem_calls.append(dict(body)),
                    {"ok": True, "stems": []},
                )[1],
                "_invalidate_disk_bytes_cache": lambda folder: None,
                "_view": lambda name, filename, tag: {"filename": filename, "subfolder": name, "type": "output"},
            }
            funcs = _extract_functions("h3_continuity/timeline_node.py", ["_track_inserting_bridges", "_range_scope", "request_export_interchange"], ns)

            # Range [24, 48): v2_top completely occludes v1_b on V1, and unrendered insert bridge precedes v1_b.
            # Both v1_b (1) and v2_top (3) must be in range_boxes; out-of-range stacked v1_a (0) must NOT be substituted.
            res = funcs["request_export_interchange"]({
                "name": "mt_demo",
                "format": "fcpxml",
                "in_frame": 24,
                "out_frame": 48,
            })
            self.assertTrue(res["ok"], res)
            self.assertEqual(res["in_frame"], 24)
            self.assertEqual(res["out_frame"], 48)
            self.assertEqual(waiting_calls[-1], {1, 3})
            self.assertEqual(len(substitute_calls), 1)
            self.assertEqual(substitute_calls[0].get("indices"), {1})
            self.assertTrue(substitute_calls[0].get("partial"))

            # Unrendered insert bridge does not inflate total_frames (72, not 84)
            oob = funcs["request_export_interchange"]({
                "name": "mt_demo",
                "format": "fcpxml",
                "in_frame": 24,
                "out_frame": 80,
            })
            self.assertFalse(oob["ok"])
            self.assertIn("exceeds timeline length (72 frames)", oob["error"])

            # Invalid start_tc_frames fails upfront BEFORE calling request_export_stems
            for bad_tc in ("not-an-int", True):
                bad = funcs["request_export_interchange"]({
                    "name": "mt_demo",
                    "format": "fcpxml",
                    "include_stems": True,
                    "start_tc_frames": bad_tc,
                    "in_frame": 24,
                    "out_frame": 48,
                })
                self.assertFalse(bad["ok"])
            self.assertEqual(len(stem_calls), 0)


if __name__ == "__main__":
    unittest.main()
