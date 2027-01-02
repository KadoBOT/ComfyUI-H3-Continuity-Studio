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
        track_funcs = _extract_functions(
            "h3_continuity/track_output.py",
            ["_trim_offset", "_clip_disabled", "_placements_by_id", "_entries", "_active_inserting_bridges", "edit_list"],
            track_ns,
        )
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
                _begin_video_build_request=lambda folder: "req-1",
                _end_video_build_request=lambda key: None,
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
                funcs = _extract_functions(
                    "h3_continuity/timeline_node.py",
                    ["_track_inserting_bridges", "_range_scope", "_single_track_range_inputs", "request_video_build"],
                    ns,
                )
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
                _begin_video_build_request=lambda folder: "req-2",
                _end_video_build_request=lambda key: None,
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
                funcs = _extract_functions(
                    "h3_continuity/timeline_node.py",
                    ["_track_inserting_bridges", "_range_scope", "_single_track_range_inputs", "request_video_build"],
                    ns,
                )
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
                    "h3_continuity/track_output.py",
                    ["_trim_offset", "_clip_disabled", "_placements_by_id", "_entries", "_active_inserting_bridges", "edit_list"],
                    track_ns,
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


try:
    import av as _real_av
    import torch as _real_torch
    _HAS_REAL_TORCH = (
        hasattr(_real_torch, "zeros")
        and hasattr(_real_torch, "allclose")
        and hasattr(_real_av, "open")
    )
except Exception:
    _real_av = None
    _real_torch = None
    _HAS_REAL_TORCH = False


class PaddedRangeAudioExportTests(unittest.TestCase):
    """Behavioral tests for padded-window generated audio assembly across single-track and multi-track pipelines."""

    def test_padded_audio_range_helpers_bounds_and_clamping(self):
        ct = _load_module("h3_continuity.cut_transitions", "h3_continuity/cut_transitions.py")
        self.assertEqual(ct.audio_range_pad([]), 0)
        self.assertEqual(ct.audio_range_pad([{"before": "b2", "type": "cross_dissolve", "frames": 12, "audio_offset": 0, "audio_crossfade": 0}]), 0)
        self.assertEqual(ct.audio_range_pad([{"before": "b2", "type": "none", "frames": 0, "audio_offset": 12, "audio_crossfade": 0, "bypass": True}]), 0)
        self.assertEqual(ct.audio_range_pad([{"before": "b2", "type": "none", "frames": 0, "audio_offset": 12, "audio_crossfade": 0}]), 13)
        self.assertEqual(ct.audio_range_pad([{"before": "b2", "type": "none", "frames": 0, "audio_offset": -12, "audio_crossfade": 8}]), 21)
        # Never exceeds MAX_AUDIO_OFFSET + MAX_AUDIO_CROSSFADE (144)
        self.assertEqual(
            ct.audio_range_pad([{"before": "b2", "type": "none", "frames": 0, "audio_offset": 72, "audio_crossfade": 72}]),
            ct.MAX_AUDIO_OFFSET + ct.MAX_AUDIO_CROSSFADE,
        )
        # Clamped to [0, total_frames] and MAX_AUDIO_RANGE_PAD
        self.assertEqual(ct.padded_audio_range(10, 40, 50, pad=20), (0, 50))
        self.assertEqual(ct.padded_audio_range(200, 250, 1000, pad=500), (200 - 144, 250 + 144))
        self.assertEqual(ct.padded_audio_range(500, 520, 100, pad=10), (100, 100))

    @unittest.skipUnless(_HAS_REAL_TORCH, "Real PyTorch required for waveform assembly tests")
    def test_slice_audio_frames_exact_sample_count_at_44100_and_48000(self):
        media = _load_module("h3_continuity.media", "h3_continuity/media.py")
        for sr in (48000, 44100):
            total_frames = 80
            total_samples = timing.sample_at_frame(total_frames, sr)
            wave = _real_torch.arange(total_samples, dtype=_real_torch.float32).unsqueeze(0).repeat(2, 1)
            sliced, out_sr = media.slice_audio_frames((wave, sr), offset_frames=13, count_frames=25)
            self.assertEqual(out_sr, sr)
            self.assertEqual(sliced.shape, (2, timing.sample_at_frame(25, sr)))
            expected_start = timing.sample_at_frame(13, sr)
            self.assertTrue(_real_torch.equal(sliced[0], wave[0, expected_start:expected_start + sliced.shape[1]]))
            self.assertIsNone(media.slice_audio_frames(None, 10, 20))

    def _build_single_track_audio_helpers(self, waveforms, *, load_log=None, missing_stems=()):
        import re as _re
        ct = _load_module("h3_continuity.cut_transitions", "h3_continuity/cut_transitions.py")
        media = _load_module("h3_continuity.media", "h3_continuity/media.py")

        class _Store(_FakeStore):
            @staticmethod
            def load_waveform(folder, entry):
                stem = entry["stem"]
                if load_log is not None:
                    load_log.append(stem)
                if stem in missing_stems:
                    raise FileNotFoundError(stem)
                return waveforms[stem].clone()

        ns = {
            "store": _Store,
            "media": media,
            "timeline": timeline,
            "re": _re,
            "cut_transitions": ct,
        }
        funcs = _extract_functions(
            "h3_continuity/nodes.py",
            [
                "_prev_segment_for",
                "_entry_trim_bounds",
                "ordered_parts",
                "_virtual_parts_for_range",
                "_slice_parts_to_range",
                "_leading_movie_frames",
                "_generated_audio",
                "_assemble_routed_audio",
            ],
            ns,
        )
        return ct, media, funcs

    @unittest.skipUnless(_HAS_REAL_TORCH, "Real PyTorch required for waveform assembly tests")
    def test_single_track_lcut_at_in_frame_jcut_at_out_frame_and_crossfade_match_full_timeline(self):
        sr = 48000
        spf = sr // 24  # 2000 samples/frame
        # 3 clips: box_1 [0..36), box_2 [36..72), box_3 [72..108)
        # box_1 has 12f tail handle (48f total, trim_out=36)
        # box_3 has 12f head handle (48f total, trim_in=12)
        doc = {
            "version": 1,
            "requires": ["clip-edits-1", "cut-transitions-1"],
            "boxes": [
                {"id": "box_1", "frames": 48, "trim_out": 36, "cut": True, "exact": True, "prompt": "1"},
                {"id": "box_2", "frames": 36, "cut": True, "exact": True, "prompt": "2"},
                {"id": "box_3", "frames": 48, "trim_in": 12, "cut": True, "exact": True, "prompt": "3"},
            ],
            "cut_transitions": [
                {"before": "box_2", "type": "none", "frames": 0, "audio_offset": 12, "audio_crossfade": 6},
                {"before": "box_3", "type": "none", "frames": 0, "audio_offset": -10, "audio_crossfade": 4},
            ],
        }
        parsed = timeline.parse(json.dumps(doc))
        waveforms = {
            "seg_1": _real_torch.full((2, 48 * spf), 0.25, dtype=_real_torch.float32),
            "seg_2": _real_torch.full((2, 36 * spf), 0.60, dtype=_real_torch.float32),
            "seg_3": _real_torch.full((2, 48 * spf), 0.90, dtype=_real_torch.float32),
        }
        manifest = {
            "segments": [
                {"index": 1, "stem": "seg_1", "frames": 48, "context_frames": 0, "video": {"file": "s1.mp4", "fps": 24}, "audio_sample_rate": sr, "timeline": {"box": "box_1"}},
                {"index": 2, "stem": "seg_2", "frames": 36, "context_frames": 0, "video": {"file": "s2.mp4", "fps": 24}, "audio_sample_rate": sr, "timeline": {"box": "box_2"}},
                {"index": 3, "stem": "seg_3", "frames": 48, "context_frames": 0, "video": {"file": "s3.mp4", "fps": 24}, "audio_sample_rate": sr, "timeline": {"box": "box_3"}},
            ]
        }
        ct, media, funcs = self._build_single_track_audio_helpers(waveforms)

        with tempfile.TemporaryDirectory() as tmp:
            # Full-timeline generated audio reference
            full_ordered = funcs["ordered_parts"](manifest, (), (), timeline=parsed)
            full_wave, full_sr = funcs["_generated_audio"](tmp, full_ordered, manifest=manifest, timeline=parsed)
            self.assertEqual(full_sr, sr)
            self.assertEqual(full_wave.shape, (2, 108 * spf))

            # Range [36, 72) = strictly box_2: L-cut from box_1 crosses in_frame=36, J-cut from box_3 crosses out_frame=72
            in_f, out_f = 36, 72
            vparts = funcs["_virtual_parts_for_range"](manifest, (), (), timeline=parsed)
            ordered = funcs["_slice_parts_to_range"](vparts, in_f, out_f)
            pad = ct.audio_range_pad(parsed.cut_transitions)
            pad_in, pad_out = ct.padded_audio_range(in_f, out_f, sum(p[2] for p in vparts), pad=pad)
            audio_ordered = funcs["_slice_parts_to_range"](vparts, pad_in, pad_out, allow_missing=True)
            _, gen_audio, _ = funcs["_assemble_routed_audio"](
                tmp,
                (),
                None,
                ordered,
                manifest=manifest,
                timeline=parsed,
                delivery={"audio_routing": "generated_only", "audio_clip_protection": False},
                audio_ordered=audio_ordered,
                audio_trim=(in_f - pad_in, out_f - in_f),
            )
            range_wave, range_sr = gen_audio
            self.assertEqual(range_sr, sr)
            self.assertEqual(range_wave.shape, (2, (out_f - in_f) * spf))
            expected_slice = full_wave[:, in_f * spf:out_f * spf]
            self.assertTrue(_real_torch.allclose(range_wave, expected_slice, atol=1e-6))
            # Confirm L-cut tail (0.25) is present at start and J-cut pre-roll (0.90) is present at end
            self.assertAlmostEqual(float(range_wave[0, 0]), 0.25, places=4)
            self.assertAlmostEqual(float(range_wave[0, -1]), 0.90, places=4)

            # Also verify timeline_node.request_export_stems wires audio_ordered & audio_trim for single-track stem export
            import copy as _copy
            stem_exports = []

            class _FakeLock:
                def __enter__(self): return None
                def __exit__(self, *a): return False

            fake_continuity = types.SimpleNamespace(
                sequence_read_lock=lambda folder: _FakeLock(),
                ordered_parts=funcs["ordered_parts"],
                _virtual_parts_for_range=funcs["_virtual_parts_for_range"],
                _slice_parts_to_range=funcs["_slice_parts_to_range"],
                _leading_movie_frames=funcs["_leading_movie_frames"],
                audio_parts=lambda *a, **kw: [],
                _virtual_audio_parts=lambda *a, **kw: [],
                _assemble_routed_audio=funcs["_assemble_routed_audio"],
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
                substitute=lambda folder, tl, m, count, crf, **kw: (m, []),
            )
            fake_bridges = types.SimpleNamespace(
                settings=lambda *a, **kw: {},
                splice=lambda *a, **kw: [],
                spliced=lambda *a, **kw: [],
            )
            fake_audio_tracks = types.SimpleNamespace(marked=lambda p, ref: [])
            fake_delivery = types.SimpleNamespace(
                resolve_delivery_spec=lambda raw, default_crf=16, check_available=False: {
                    "in_frame": raw.get("in_frame"),
                    "out_frame": raw.get("out_frame"),
                    "stem_format": "wav",
                    "audio_routing": "generated_only",
                    "audio_clip_protection": False,
                    "export_stems": True,
                },
                export_audio_stems=lambda folder, name, **kw: (stem_exports.append(kw), [{"role": "generated", "file": "g.wav", "samples": kw["generated"][0].shape[1]}])[1],
            )
            tn_ns = {
                "os": os,
                "copy": _copy,
                "FULL_VIDEO_CRF": 16,
                "rules": timeline,
                "timing": timing,
                "continuity": fake_continuity,
                "store": fake_store,
                "stacks": fake_stacks,
                "bridges": fake_bridges,
                "audio_tracks": fake_audio_tracks,
                "media": media,
                "timeline": timeline,
                "track_output": types.SimpleNamespace(),
                "replacement_candidates": types.SimpleNamespace(takes=lambda *a, **kw: None),
                "replacement_states": lambda *a, **kw: ([], [], ""),
                "status_test": lambda *a, **kw: (lambda idx, entry: True, lambda idx, entry: ""),
                "read_request": lambda body: (parsed, tmp, {"width": 1280, "height": 720}, 22),
                "_check_cancelled": lambda cancel: None,
                "_prune_standalone_stems": lambda *a, **kw: None,
                "_invalidate_disk_bytes_cache": lambda folder: None,
                "_view": lambda name, fn, tag: {"filename": fn},
            }
            fake_service = types.ModuleType("h3_continuity.timeline_api.service")
            fake_service.authorize_sequence = lambda *a, **kw: None
            h3_pkg = sys.modules.get("h3_continuity")
            if h3_pkg is None:
                h3_pkg = types.ModuleType("h3_continuity")
                h3_pkg.__path__ = [str(ROOT / "h3_continuity")]
            patch_modules = {
                "h3_continuity": h3_pkg,
                "h3_continuity.timeline_api.service": fake_service,
                "h3_continuity.delivery": fake_delivery,
            }
            with mock.patch.dict(sys.modules, patch_modules), mock.patch.object(h3_pkg, "delivery", fake_delivery, create=True):
                tn_funcs = _extract_functions("h3_continuity/timeline_node.py", ["_track_inserting_bridges", "_range_scope", "request_export_stems"], tn_ns)
                res = tn_funcs["request_export_stems"]({"name": "demo", "in_frame": in_f, "out_frame": out_f})
            self.assertTrue(res["ok"], res)
            self.assertEqual(len(stem_exports), 1)
            stem_wave, _ = stem_exports[0]["generated"]
            self.assertTrue(_real_torch.allclose(stem_wave, expected_slice, atol=1e-6))

    @unittest.skipUnless(_HAS_REAL_TORCH, "Real PyTorch required for waveform assembly tests")
    def test_single_track_unrendered_neighbor_and_missing_waveform_in_padded_margin_succeed(self):
        sr = 48000
        spf = sr // 24
        doc = {
            "version": 1,
            "requires": ["cut-transitions-1"],
            "boxes": [
                {"id": "box_1", "frames": 24, "cut": True, "exact": True, "prompt": "1"},
                {"id": "box_2", "frames": 24, "cut": True, "exact": True, "prompt": "2"},
                {"id": "box_3", "frames": 24, "cut": True, "exact": True, "prompt": "3"},
            ],
            "cut_transitions": [
                {"before": "box_2", "type": "none", "frames": 0, "audio_offset": 8, "audio_crossfade": 4},
                {"before": "box_3", "type": "none", "frames": 0, "audio_offset": -8, "audio_crossfade": 4},
            ],
        }
        parsed = timeline.parse(json.dumps(doc))
        waveforms = {
            "seg_2": _real_torch.full((2, 24 * spf), 0.5, dtype=_real_torch.float32),
        }
        # box_1 is completely unrendered (absent from manifest); box_3 has a manifest entry whose waveform file is missing
        manifest = {
            "segments": [
                {"index": 2, "stem": "seg_2", "frames": 24, "context_frames": 0, "video": {"file": "s2.mp4", "fps": 24}, "audio_sample_rate": sr, "timeline": {"box": "box_2"}},
                {"index": 3, "stem": "seg_3", "frames": 24, "context_frames": 0, "video": {"file": "s3.mp4", "fps": 24}, "audio_sample_rate": sr, "timeline": {"box": "box_3"}},
            ]
        }
        ct, _, funcs = self._build_single_track_audio_helpers(waveforms, missing_stems={"seg_3"})
        vparts = funcs["_virtual_parts_for_range"](manifest, (), (), timeline=parsed)
        in_f, out_f = 24, 48
        pad = ct.audio_range_pad(parsed.cut_transitions)
        pad_in, pad_out = ct.padded_audio_range(in_f, out_f, sum(p[2] for p in vparts), pad=pad)
        audio_ordered = funcs["_slice_parts_to_range"](vparts, pad_in, pad_out, allow_missing=True)
        with tempfile.TemporaryDirectory() as tmp:
            out_wave, out_sr = funcs["_generated_audio"](
                tmp, audio_ordered, manifest=manifest, timeline=parsed, audio_trim=(in_f - pad_in, out_f - in_f)
            )
            self.assertEqual(out_sr, sr)
            self.assertEqual(out_wave.shape, (2, 24 * spf))

    @unittest.skipUnless(_HAS_REAL_TORCH, "Real PyTorch required for waveform assembly tests")
    def test_single_track_loads_waveforms_only_within_padded_window(self):
        sr = 48000
        spf = sr // 24
        # 5 clips of 100f each -> total 500f. Range [200, 300) (box_3), audio_offset=12 -> pad=13 -> [187, 313).
        # Only box_2, box_3, box_4 intersect [187, 313); box_1 [0..100) and box_5 [400..500) MUST NOT be loaded.
        doc = {
            "version": 1,
            "requires": ["cut-transitions-1"],
            "boxes": [
                {"id": f"box_{i + 1}", "frames": 100, "cut": True, "exact": True, "prompt": str(i + 1)}
                for i in range(5)
            ],
            "cut_transitions": [
                {"before": "box_3", "type": "none", "frames": 0, "audio_offset": 12, "audio_crossfade": 0},
            ],
        }
        parsed = timeline.parse(json.dumps(doc))
        waveforms = {f"seg_{i + 1}": _real_torch.full((2, 100 * spf), 0.1 * (i + 1), dtype=_real_torch.float32) for i in range(5)}
        manifest = {
            "segments": [
                {"index": i + 1, "stem": f"seg_{i + 1}", "frames": 100, "context_frames": 0, "video": {"file": f"s{i + 1}.mp4", "fps": 24}, "audio_sample_rate": sr, "timeline": {"box": f"box_{i + 1}"}}
                for i in range(5)
            ]
        }
        load_log = []
        ct, _, funcs = self._build_single_track_audio_helpers(waveforms, load_log=load_log)
        vparts = funcs["_virtual_parts_for_range"](manifest, (), (), timeline=parsed)
        in_f, out_f = 200, 300
        pad = ct.audio_range_pad(parsed.cut_transitions)
        pad_in, pad_out = ct.padded_audio_range(in_f, out_f, sum(p[2] for p in vparts), pad=pad)
        audio_ordered = funcs["_slice_parts_to_range"](vparts, pad_in, pad_out, allow_missing=True)
        with tempfile.TemporaryDirectory() as tmp:
            funcs["_generated_audio"](tmp, audio_ordered, manifest=manifest, timeline=parsed, audio_trim=(in_f - pad_in, out_f - in_f))
        self.assertEqual(set(load_log), {"seg_2", "seg_3", "seg_4"})

    def _build_multitrack_audio_helpers(self, waveforms, *, load_log=None, missing_stems=()):
        ct = _load_module("h3_continuity.cut_transitions", "h3_continuity/cut_transitions.py")
        media = _load_module("h3_continuity.media", "h3_continuity/media.py")

        class _Store(_FakeStore):
            @staticmethod
            def load_waveform(folder, entry):
                stem = entry["stem"]
                if load_log is not None:
                    load_log.append(stem)
                if stem in missing_stems:
                    raise FileNotFoundError(stem)
                return waveforms[stem].clone()

        fake_audio_tracks = types.SimpleNamespace(
            marked=lambda p, ref: [],
            soundtrack_audio=lambda *a, **kw: None,
            soundtrack_slot_audios=lambda *a, **kw: {},
        )
        ns = {
            "os": os,
            "tracks": tracks,
            "rules": timeline,
            "store": _Store,
            "bridges": types.SimpleNamespace(layout=lambda *a, **kw: None),
            "audio_tracks": fake_audio_tracks,
            "media": media,
            "cut_transitions": ct,
        }
        funcs = _extract_functions(
            "h3_continuity/track_output.py",
            ["_trim_offset", "_clip_disabled", "_placements_by_id", "_entries", "_active_inserting_bridges", "edit_list", "_assemble_rows_audio"],
            ns,
        )
        return ct, media, funcs

    @unittest.skipUnless(_HAS_REAL_TORCH, "Real PyTorch required for waveform assembly tests")
    def test_multitrack_lcut_at_in_frame_jcut_at_out_frame_and_crossfade_match_full_timeline(self):
        sr = 48000
        spf = sr // 24
        doc = {
            "version": 1,
            "requires": ["timeline-tracks-1", "clip-edits-1", "cut-transitions-1"],
            "tracks": [{"id": "v1", "type": "video", "name": "V1"}],
            "boxes": [
                {"id": "clip_a", "track": "v1", "start": 0, "frames": 48, "trim_out": 36, "cut": True, "exact": True, "prompt": "a"},
                {"id": "clip_b", "track": "v1", "start": 36, "frames": 36, "cut": True, "exact": True, "prompt": "b"},
                {"id": "clip_c", "track": "v1", "start": 72, "frames": 48, "trim_in": 12, "cut": True, "exact": True, "prompt": "c"},
            ],
            "cut_transitions": [
                {"before": "clip_b", "type": "none", "frames": 0, "audio_offset": 12, "audio_crossfade": 6},
                {"before": "clip_c", "type": "none", "frames": 0, "audio_offset": -10, "audio_crossfade": 4},
            ],
        }
        parsed = timeline.parse(json.dumps(doc))
        waveforms = {
            "seg_a": _real_torch.full((2, 48 * spf), 0.20, dtype=_real_torch.float32),
            "seg_b": _real_torch.full((2, 36 * spf), 0.55, dtype=_real_torch.float32),
            "seg_c": _real_torch.full((2, 48 * spf), 0.85, dtype=_real_torch.float32),
        }
        manifest = {
            "segments": [
                {"index": 1, "stem": "seg_a", "frames": 48, "context_frames": 0, "video": {"file": "a.mp4", "fps": 24}, "audio_sample_rate": sr, "timeline": {"box": "clip_a"}},
                {"index": 2, "stem": "seg_b", "frames": 36, "context_frames": 0, "video": {"file": "b.mp4", "fps": 24}, "audio_sample_rate": sr, "timeline": {"box": "clip_b"}},
                {"index": 3, "stem": "seg_c", "frames": 48, "context_frames": 0, "video": {"file": "c.mp4", "fps": 24}, "audio_sample_rate": sr, "timeline": {"box": "clip_c"}},
            ],
            "bridges": [],
        }
        _, _, funcs = self._build_multitrack_audio_helpers(waveforms)
        entries = funcs["_entries"](manifest)

        with tempfile.TemporaryDirectory() as tmp:
            # Full-timeline multi-track generated audio
            full_rows = funcs["edit_list"](parsed, manifest)
            _, full_gen, _ = funcs["_assemble_rows_audio"](
                tmp, parsed, manifest, entries, full_rows,
                spec={"audio_routing": "generated_only", "audio_clip_protection": False},
            )
            full_wave, full_sr = full_gen
            self.assertEqual(full_sr, sr)
            self.assertEqual(full_wave.shape, (2, 108 * spf))

            # Range [36, 72) = clip_b
            in_f, out_f = 36, 72
            range_rows = funcs["edit_list"](parsed, manifest, in_frame=in_f, out_frame=out_f)
            _, range_gen, _ = funcs["_assemble_rows_audio"](
                tmp, parsed, manifest, entries, range_rows,
                spec={"in_frame": in_f, "out_frame": out_f, "audio_routing": "generated_only", "audio_clip_protection": False},
            )
            range_wave, range_sr = range_gen
            self.assertEqual(range_sr, sr)
            self.assertEqual(range_wave.shape, (2, 36 * spf))
            expected = full_wave[:, in_f * spf:out_f * spf]
            self.assertTrue(_real_torch.allclose(range_wave, expected, atol=1e-6))
            self.assertAlmostEqual(float(range_wave[0, 0]), 0.20, places=4)
            self.assertAlmostEqual(float(range_wave[0, -1]), 0.85, places=4)

    @unittest.skipUnless(_HAS_REAL_TORCH, "Real PyTorch required for waveform assembly tests")
    def test_multitrack_unrendered_neighbor_and_bounded_waveform_loading(self):
        sr = 48000
        spf = sr // 24
        doc = {
            "version": 1,
            "requires": ["timeline-tracks-1", "cut-transitions-1"],
            "tracks": [{"id": "v1", "type": "video", "name": "V1"}],
            "boxes": [
                {"id": "c1", "track": "v1", "start": 0, "frames": 100, "cut": True, "exact": True, "prompt": "1"},
                {"id": "c2", "track": "v1", "start": 100, "frames": 100, "cut": True, "exact": True, "prompt": "2"},
                {"id": "c3", "track": "v1", "start": 200, "frames": 100, "cut": True, "exact": True, "prompt": "3"},
                {"id": "c4", "track": "v1", "start": 300, "frames": 100, "cut": True, "exact": True, "prompt": "4"},
                {"id": "c5", "track": "v1", "start": 400, "frames": 100, "cut": True, "exact": True, "prompt": "5"},
            ],
            "cut_transitions": [
                {"before": "c3", "type": "none", "frames": 0, "audio_offset": 12, "audio_crossfade": 4},
                {"before": "c4", "type": "none", "frames": 0, "audio_offset": -12, "audio_crossfade": 4},
            ],
        }
        parsed = timeline.parse(json.dumps(doc))
        waveforms = {
            "s1": _real_torch.full((2, 100 * spf), 0.1, dtype=_real_torch.float32),
            "s3": _real_torch.full((2, 100 * spf), 0.5, dtype=_real_torch.float32),
            "s5": _real_torch.full((2, 100 * spf), 0.9, dtype=_real_torch.float32),
        }
        # c2 is unrendered (absent from manifest); c4 has missing waveform file on disk
        manifest = {
            "segments": [
                {"index": 1, "stem": "s1", "frames": 100, "context_frames": 0, "video": {"file": "s1.mp4", "fps": 24}, "audio_sample_rate": sr, "timeline": {"box": "c1"}},
                {"index": 3, "stem": "s3", "frames": 100, "context_frames": 0, "video": {"file": "s3.mp4", "fps": 24}, "audio_sample_rate": sr, "timeline": {"box": "c3"}},
                {"index": 4, "stem": "s4", "frames": 100, "context_frames": 0, "video": {"file": "s4.mp4", "fps": 24}, "audio_sample_rate": sr, "timeline": {"box": "c4"}},
                {"index": 5, "stem": "s5", "frames": 100, "context_frames": 0, "video": {"file": "s5.mp4", "fps": 24}, "audio_sample_rate": sr, "timeline": {"box": "c5"}},
            ],
            "bridges": [],
        }
        load_log = []
        _, _, funcs = self._build_multitrack_audio_helpers(waveforms, load_log=load_log, missing_stems={"s4"})
        entries = funcs["_entries"](manifest)
        rows = funcs["edit_list"](parsed, manifest, in_frame=200, out_frame=300)
        with tempfile.TemporaryDirectory() as tmp:
            _, gen, _ = funcs["_assemble_rows_audio"](
                tmp, parsed, manifest, entries, rows,
                spec={"in_frame": 200, "out_frame": 300, "audio_routing": "generated_only", "audio_clip_protection": False},
            )
        out_wave, out_sr = gen
        self.assertEqual(out_sr, sr)
        self.assertEqual(out_wave.shape, (2, 100 * spf))
        # c1 and c5 are outside padded window [183, 317) and must never be loaded
        self.assertNotIn("s1", load_log)
        self.assertNotIn("s5", load_log)
        self.assertIn("s3", load_log)

    def test_single_track_range_inputs_preserves_rendered_padded_neighbors_and_skips_missing(self):
        """request_video_build / expected_video_export must retain rendered padded neighbors for J/L audio."""
        ct = _load_module("h3_continuity.cut_transitions", "h3_continuity/cut_transitions.py")
        doc = {
            "version": 1,
            "requires": ["cut-transitions-1"],
            "boxes": [
                {"id": "box_1", "frames": 100, "cut": True, "exact": True, "prompt": "1"},
                {"id": "box_2", "frames": 100, "cut": True, "exact": True, "prompt": "2"},
                {"id": "box_3", "frames": 100, "cut": True, "exact": True, "prompt": "3"},
                {"id": "box_4", "frames": 100, "cut": True, "exact": True, "prompt": "4"},
                {"id": "box_5", "frames": 100, "cut": True, "exact": True, "prompt": "5"},
            ],
            "cut_transitions": [
                {"before": "box_3", "type": "none", "frames": 0, "audio_offset": 12, "audio_crossfade": 4},
                {"before": "box_4", "type": "none", "frames": 0, "audio_offset": -10, "audio_crossfade": 0},
            ],
        }
        parsed = timeline.parse(json.dumps(doc))
        with tempfile.TemporaryDirectory() as tmp:
            # box_1 (far), box_2 (left neighbor: video+audio present), box_3 (in-range: video+audio present),
            # box_4 (right neighbor: video present, audio safetensors MISSING), box_5 (far)
            for fname in ("s1.mp4", "s1.safetensors", "s2.mp4", "s2.safetensors", "s3.mp4", "s3.safetensors", "s4.mp4", "s5.mp4", "s5.safetensors"):
                Path(os.path.join(tmp, fname)).write_bytes(b"ok")
            manifest = {
                "segments": [
                    {"index": 1, "stem": "s1", "frames": 100, "context_frames": 0, "video": {"file": "s1.mp4", "fps": 24}, "audio_sample_rate": 48000, "timeline": {"box": "box_1"}},
                    {"index": 2, "stem": "s2", "frames": 100, "context_frames": 0, "video": {"file": "s2.mp4", "fps": 24}, "audio_sample_rate": 48000, "timeline": {"box": "box_2"}},
                    {"index": 3, "stem": "s3", "frames": 100, "context_frames": 0, "video": {"file": "s3.mp4", "fps": 24}, "audio_sample_rate": 48000, "timeline": {"box": "box_3"}},
                    {"index": 4, "stem": "s4", "frames": 100, "context_frames": 0, "video": {"file": "s4.mp4", "fps": 24}, "audio_sample_rate": 48000, "timeline": {"box": "box_4"}},
                    {"index": 5, "stem": "s5", "frames": 100, "context_frames": 0, "video": {"file": "s5.mp4", "fps": 24}, "audio_sample_rate": 48000, "timeline": {"box": "box_5"}},
                ],
                "bridges": [],
            }
            ns = {
                "os": os,
                "rules": timeline,
                "store": types.SimpleNamespace(
                    played_frames=_FakeStore.played_frames,
                    placed=lambda m, count: [e for e in m["segments"] if 1 <= e["index"] <= count],
                ),
            }
            with mock.patch.dict(sys.modules, {"h3_continuity.cut_transitions": ct}):
                funcs = _extract_functions(
                    "h3_continuity/timeline_node.py",
                    ["_track_inserting_bridges", "_range_scope", "_single_track_range_inputs"],
                    ns,
                )
                joined, use_spliced, use_replaced = funcs["_single_track_range_inputs"](
                    tmp, parsed, manifest, 5, [], [], 200, 300
                )
            kept_indices = [e["index"] for e in joined["segments"]]
            # box_2 (rendered padded neighbor) and box_3 (in-range) are preserved;
            # box_4 (missing waveform file) and far clips box_1, box_5 are excluded.
            self.assertEqual(kept_indices, [2, 3])
            self.assertEqual(use_spliced, [])
            self.assertEqual(use_replaced, [])

    @unittest.skipUnless(_HAS_REAL_TORCH, "Real PyTorch required for waveform assembly tests")
    def test_multitrack_load_row_wave_does_not_cache_none_across_pad_and_in_range_rows(self):
        """A clip missing its waveform in a padded-margin row must still raise when encountered inside the range."""
        sr = 48000
        spf = sr // 24
        # c1 spans [0, 60); c2 overlays V2 on [10, 20) splitting c1 into two rows: [0, 10) in pad margin and [20, 60) in range.
        doc = {
            "version": 1,
            "requires": ["timeline-tracks-1", "cut-transitions-1"],
            "tracks": [
                {"id": "v1", "type": "video", "name": "V1"},
                {"id": "v2", "type": "video", "name": "V2"},
            ],
            "boxes": [
                {"id": "c1", "track": "v1", "start": 0, "frames": 60, "cut": True, "exact": True, "prompt": "1"},
                {"id": "c2", "track": "v2", "start": 10, "frames": 10, "cut": True, "exact": True, "prompt": "2"},
                {"id": "c3", "track": "v1", "start": 60, "frames": 30, "cut": True, "exact": True, "prompt": "3"},
            ],
            "cut_transitions": [
                {"before": "c3", "type": "none", "frames": 0, "audio_offset": -10, "audio_crossfade": 0},
            ],
        }
        parsed = timeline.parse(json.dumps(doc))
        waveforms = {
            "s2": _real_torch.full((2, 10 * spf), 0.3, dtype=_real_torch.float32),
            "s3": _real_torch.full((2, 30 * spf), 0.7, dtype=_real_torch.float32),
        }
        manifest = {
            "segments": [
                {"index": 1, "stem": "s1", "frames": 60, "context_frames": 0, "video": {"file": "s1.mp4", "fps": 24}, "audio_sample_rate": sr, "timeline": {"box": "c1"}},
                {"index": 2, "stem": "s2", "frames": 10, "context_frames": 0, "video": {"file": "s2.mp4", "fps": 24}, "audio_sample_rate": sr, "timeline": {"box": "c2"}},
                {"index": 3, "stem": "s3", "frames": 30, "context_frames": 0, "video": {"file": "s3.mp4", "fps": 24}, "audio_sample_rate": sr, "timeline": {"box": "c3"}},
            ],
            "bridges": [],
        }
        _, _, funcs = self._build_multitrack_audio_helpers(waveforms, missing_stems={"s1"})
        entries = funcs["_entries"](manifest)
        # Range [20, 60): pad_in = 9, so gen_rows has c1 on [9, 10) (in_pad_margin=True) BEFORE c1 on [20, 60) (in_pad_margin=False)
        rows = funcs["edit_list"](parsed, manifest, in_frame=20, out_frame=60)
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(FileNotFoundError):
                funcs["_assemble_rows_audio"](
                    tmp, parsed, manifest, entries, rows,
                    spec={"in_frame": 20, "out_frame": 60, "audio_routing": "generated_only", "audio_clip_protection": False},
                )

    @unittest.skipUnless(_HAS_REAL_TORCH, "Real PyTorch required for waveform assembly tests")
    def test_single_track_request_video_build_and_expected_export_plan_padded_neighbors(self):
        """End-to-end check: request_video_build -> _plan_full_video and expected_video_export retain padded neighbors and match full audio."""
        import copy as _copy
        sr = 48000
        spf = sr // 24
        doc = {
            "version": 1,
            "requires": ["clip-edits-1", "cut-transitions-1"],
            "boxes": [
                {"id": "box_1", "frames": 48, "trim_out": 36, "cut": True, "exact": True, "prompt": "1"},
                {"id": "box_2", "frames": 36, "cut": True, "exact": True, "prompt": "2"},
                {"id": "box_3", "frames": 48, "trim_in": 12, "cut": True, "exact": True, "prompt": "3"},
            ],
            "cut_transitions": [
                {"before": "box_2", "type": "none", "frames": 0, "audio_offset": 12, "audio_crossfade": 6},
                {"before": "box_3", "type": "none", "frames": 0, "audio_offset": -10, "audio_crossfade": 4},
            ],
        }
        parsed = timeline.parse(json.dumps(doc))
        waveforms = {
            "seg_1": _real_torch.full((2, 48 * spf), 0.25, dtype=_real_torch.float32),
            "seg_2": _real_torch.full((2, 36 * spf), 0.60, dtype=_real_torch.float32),
            "seg_3": _real_torch.full((2, 48 * spf), 0.90, dtype=_real_torch.float32),
        }
        manifest = {
            "segments": [
                {"index": 1, "stem": "seg_1", "frames": 48, "context_frames": 0, "video": {"file": "s1.mp4", "fps": 24}, "audio_sample_rate": sr, "timeline": {"box": "box_1"}},
                {"index": 2, "stem": "seg_2", "frames": 36, "context_frames": 0, "video": {"file": "s2.mp4", "fps": 24}, "audio_sample_rate": sr, "timeline": {"box": "box_2"}},
                {"index": 3, "stem": "seg_3", "frames": 48, "context_frames": 0, "video": {"file": "s3.mp4", "fps": 24}, "audio_sample_rate": sr, "timeline": {"box": "box_3"}},
            ],
            "bridges": [],
        }
        ct, media, audio_funcs = self._build_single_track_audio_helpers(waveforms)
        in_f, out_f = 36, 72

        with tempfile.TemporaryDirectory() as tmp:
            for fname in ("s1.mp4", "seg_1.safetensors", "s2.mp4", "seg_2.safetensors", "s3.mp4", "seg_3.safetensors"):
                Path(os.path.join(tmp, fname)).write_bytes(b"ok")

            full_ordered = audio_funcs["ordered_parts"](manifest, (), (), timeline=parsed)
            full_wave, _ = audio_funcs["_generated_audio"](tmp, full_ordered, manifest=manifest, timeline=parsed)
            expected_slice = full_wave[:, in_f * spf:out_f * spf]

            def _fp(folder, m, bridges, sources, **kw):
                return f"fp:{[e['index'] for e in m['segments']]}:{kw.get('delivery_key')}:{kw.get('blend_seams')}:{kw.get('cut_transitions')}"

            class _PlanStore(_FakeStore):
                @staticmethod
                def load_waveform(folder, entry):
                    return waveforms[entry["stem"]].clone()

                @staticmethod
                def load_manifest(folder):
                    return _copy.deepcopy(manifest)

                @staticmethod
                def align(m, ids):
                    return False

                @staticmethod
                def placed(m, count):
                    return [e for e in m["segments"] if 1 <= e["index"] <= count]

                @staticmethod
                def has_segment_latents(folder, e):
                    return True

                @staticmethod
                def full_video_fingerprint(folder, m, bridges, sources, **kw):
                    return _fp(folder, m, bridges, sources, **kw)

                @staticmethod
                def current_full_video(*a, **kw):
                    return None

            fake_subtitles = types.SimpleNamespace(
                attach_subtitle_digest=lambda spec, tl, active_bridges=None: dict(spec),
            )
            fake_mastering = types.SimpleNamespace(
                normalize_options=lambda opts: {"loudness_preset": "none", "declick_seams": False, "balance_clips": False},
                is_audio_active=lambda opts: False,
                is_video_active=lambda opts: False,
                cache_tag=lambda fp, opts: fp,
            )
            fake_export_seams = types.SimpleNamespace(
                boundaries_from_ordered_parts=lambda *a, **kw: [],
            )
            fake_audio_tracks = types.SimpleNamespace(
                marked=lambda p, ref: [],
                soundtrack_sources=lambda s: [],
                named=lambda s: "",
            )
            fake_media_plan = types.SimpleNamespace(
                resolve_delivery_spec=lambda raw, default_crf=16, check_available=False: {
                    "in_frame": raw.get("in_frame") if isinstance(raw, dict) else None,
                    "out_frame": raw.get("out_frame") if isinstance(raw, dict) else None,
                    "crf": default_crf,
                    "is_default_mp4": False,
                    "audio_routing": "generated_only",
                    "audio_clip_protection": False,
                    "profile": "h264",
                    "video_codec": "libx264",
                    "extension": ".mp4",
                },
                delivery_fingerprint_key=lambda spec: f"r:{spec.get('in_frame')}:{spec.get('out_frame')}",
                slice_audio_frames=media.slice_audio_frames,
                assemble_audio=media.assemble_audio,
            )
            plan_ns = {
                "os": os,
                "copy": _copy,
                "store": _PlanStore,
                "media": fake_media_plan,
                "timeline": timeline,
                "timing": timing,
                "audio_tracks": fake_audio_tracks,
                "cut_transitions": ct,
                "_plural": lambda n, w: f"{n} {w}s",
                "_not_rebuilt": lambda err: str(err),
                "_video_seams": lambda folder, ordered: [None] * max(0, len(ordered) - 1),
                "_video_transitions": lambda ordered, tl: [None] * max(0, len(ordered) - 1),
                "_video_windows": lambda folder, ordered: [(p[0]["stem"], p[2]) for p in ordered],
                "ordered_parts": audio_funcs["ordered_parts"],
                "_virtual_parts_for_range": audio_funcs["_virtual_parts_for_range"],
                "_slice_parts_to_range": audio_funcs["_slice_parts_to_range"],
                "_leading_movie_frames": audio_funcs["_leading_movie_frames"],
                "_generated_audio": audio_funcs["_generated_audio"],
                "_assemble_routed_audio": audio_funcs["_assemble_routed_audio"],
                "audio_parts": lambda *a, **kw: [],
                "_virtual_audio_parts": lambda *a, **kw: [],
            }
            captured_plans = []

            class _FakeLock:
                def __enter__(self): return None
                def __exit__(self, *a): return False

            def _fake_rebuild(folder, name, joined, crf, spliced, soundtrack, **kw):
                plan, err = plan_funcs["_plan_full_video"](
                    folder, name, joined, crf, spliced, soundtrack, kw.get("replaced") or (),
                    defer_audio=False,
                    blend_seams=(kw.get("kind") != "draft"),
                    loop_trim=bool(kw.get("loop_trim")),
                    timeline=kw.get("timeline"),
                    mastering=kw.get("mastering"),
                    delivery=kw.get("delivery"),
                )
                self.assertEqual(err, "")
                captured_plans.append(plan)
                return "Building"

            fake_continuity = types.SimpleNamespace(
                sequence_read_lock=lambda folder: _FakeLock(),
                sequence_lock=lambda folder: _FakeLock(),
                rebuild_full_video=_fake_rebuild,
                video_build_state=lambda folder, kind: None,
                full_video_state=lambda folder, kind: {"building": True, "error": None},
                BUILDING="Building",
                _begin_video_build_request=lambda *a, **kw: (True, ""),
                _end_video_build_request=lambda *a, **kw: None,
            )
            fake_stacks = types.SimpleNamespace(
                _box_source_take=lambda p, i: None,
                _box_freeze=lambda p, i: None,
                has_clip_edits=lambda p, i: False,
                waiting=lambda *a, **kw: [],
                substitute=lambda folder, tl, m, count, crf, **kw: (m, []),
            )
            fake_bridges = types.SimpleNamespace(
                settings=lambda *a, **kw: {},
                splice=lambda *a, **kw: [],
                spliced=lambda *a, **kw: [],
            )
            fake_delivery = types.SimpleNamespace(
                resolve_delivery_spec=fake_media_plan.resolve_delivery_spec,
                delivery_fingerprint_key=fake_media_plan.delivery_fingerprint_key,
                is_default_mp4_spec=lambda spec: False,
            )
            tn_ns = {
                "os": os,
                "copy": _copy,
                "FULL_VIDEO_CRF": 16,
                "rules": timeline,
                "timing": timing,
                "continuity": fake_continuity,
                "store": _PlanStore,
                "stacks": fake_stacks,
                "bridges": fake_bridges,
                "audio_tracks": fake_audio_tracks,
                "media": fake_media_plan,
                "timeline": timeline,
                "track_output": types.SimpleNamespace(),
                "replacement_candidates": types.SimpleNamespace(takes=lambda *a, **kw: None),
                "replacement_states": lambda *a, **kw: ([], [], ""),
                "status_test": lambda *a, **kw: (lambda idx, entry: True, lambda idx, entry: ""),
                "read_request": lambda body: (parsed, tmp, {"width": 1280, "height": 720}, 22),
                "_check_cancelled": lambda cancel: None,
                "_begin_video_build_request": lambda *a, **kw: (True, ""),
                "_end_video_build_request": lambda *a, **kw: None,
                "_status": lambda *a, **kw: {"ok": True},
                "_finish_status_timed_text": lambda status, *a, **kw: status,
                "_view": lambda name, fn, tag: {"filename": fn},
            }
            fake_service = types.ModuleType("h3_continuity.timeline_api.service")
            fake_service.authorize_sequence = lambda *a, **kw: None
            h3_pkg = sys.modules.get("h3_continuity")
            if h3_pkg is None:
                h3_pkg = types.ModuleType("h3_continuity")
                h3_pkg.__path__ = [str(ROOT / "h3_continuity")]
            patch_modules = {
                "h3_continuity": h3_pkg,
                "h3_continuity.cut_transitions": ct,
                "h3_continuity.subtitles": fake_subtitles,
                "h3_continuity.sequence_mastering": fake_mastering,
                "h3_continuity.export_seams": fake_export_seams,
                "h3_continuity.delivery": fake_delivery,
                "h3_continuity.timeline_api.service": fake_service,
            }
            with (
                mock.patch.dict(sys.modules, patch_modules),
                mock.patch.object(h3_pkg, "cut_transitions", ct, create=True),
                mock.patch.object(h3_pkg, "subtitles", fake_subtitles, create=True),
                mock.patch.object(h3_pkg, "sequence_mastering", fake_mastering, create=True),
                mock.patch.object(h3_pkg, "export_seams", fake_export_seams, create=True),
                mock.patch.object(h3_pkg, "delivery", fake_delivery, create=True),
            ):
                plan_funcs = _extract_functions("h3_continuity/nodes.py", ["_plan_full_video"], plan_ns)
                tn_funcs = _extract_functions(
                    "h3_continuity/timeline_node.py",
                    ["_track_inserting_bridges", "_range_scope", "_single_track_range_inputs", "expected_video_export", "request_video_build"],
                    tn_ns,
                )
                req_body = {"name": "demo", "quality": "master", "in_frame": in_f, "out_frame": out_f}
                deliv_spec = fake_media_plan.resolve_delivery_spec(req_body, default_crf=16)
                is_track, expected_fps = tn_funcs["expected_video_export"](
                    req_body, _copy.deepcopy(manifest), deliv_spec,
                )
                res = tn_funcs["request_video_build"](req_body)
            self.assertFalse(is_track)
            self.assertTrue(res["ok"], res)
            self.assertEqual(len(captured_plans), 1)
            plan = captured_plans[0]
            # All 3 segments survive into _plan_full_video (box_1 & box_3 as rendered padded neighbors, box_2 in-range)
            self.assertEqual(plan["segment_indices"], [1, 2, 3])
            # Video windows stay strictly scoped to box_2 ([in_f, out_f))
            self.assertEqual(plan["windows"], [("seg_2", 36)])
            # Fingerprint computed by expected_video_export matches _plan_full_video exactly
            self.assertEqual(expected_fps, [("delivery_video", plan["fingerprint"])])
            # Planned audio includes both L-cut tail and J-cut pre-roll matching full timeline
            self.assertTrue(_real_torch.allclose(plan["audio"][0], expected_slice, atol=1e-6))


class PaddedRangeVisualExportTests(unittest.TestCase):
    """End-to-end tests for padded visual cut transitions and output-frame trimming in range exports."""

    def test_padded_visual_range_helpers_bounds_and_clamping(self):
        ct = _load_module("h3_continuity.cut_transitions", "h3_continuity/cut_transitions.py")
        self.assertEqual(ct.MAX_VISUAL_RANGE_PAD, ct.MAX_FRAMES + 1)
        self.assertEqual(ct.visual_range_pad([]), 0)
        self.assertEqual(
            ct.visual_range_pad([{"before": "b2", "type": "none", "frames": 0, "audio_offset": 12, "audio_crossfade": 8}]),
            0,
        )
        self.assertEqual(
            ct.visual_range_pad([{"before": "b2", "type": "cross_dissolve", "frames": 12, "bypass": True}]),
            0,
        )
        self.assertEqual(
            ct.visual_range_pad([{"before": "b2", "type": "cross_dissolve", "frames": 12}]),
            13,
        )
        self.assertEqual(
            ct.visual_range_pad([
                {"before": "b2", "type": "wipe", "frames": 8},
                {"before": "b3", "type": "dip_to_black", "frames": 72},
            ]),
            ct.MAX_FRAMES + 1,
        )
        self.assertEqual(ct.padded_visual_range(10, 40, 50, pad=20), (0, 50))
        self.assertEqual(ct.padded_visual_range(200, 250, 1000, pad=500), (200 - 73, 250 + 73))
        self.assertEqual(ct.padded_visual_range(500, 520, 100, pad=10), (100, 100))

    @staticmethod
    def _decode_rgb_frames(path):
        import av
        import numpy as np
        with av.open(path) as container:
            return [
                f.to_ndarray(format="rgb24", src_colorspace="itu709").astype(np.float32) / 255.0
                for f in container.decode(video=0)
            ]

    def _run_single_track_plan(self, tmp, parsed, manifest, *, in_frame=None, out_frame=None):
        import copy as _copy
        ct = _load_module("h3_continuity.cut_transitions", "h3_continuity/cut_transitions.py")
        media_mod = _load_module("h3_continuity.media", "h3_continuity/media.py")

        class _PlanStore:
            @staticmethod
            def played_frames(entry):
                return entry["frames"] - entry.get("context_frames", 0)

            @staticmethod
            def box_of(entry):
                return (entry.get("timeline") or {}).get("box")

            @staticmethod
            def full_video_fingerprint(*a, **kw):
                return "fp_visual_test"

            @staticmethod
            def has_overlap_video(*a, **kw):
                return False

        fake_subtitles = types.SimpleNamespace(attach_subtitle_digest=lambda spec, tl, **kw: spec)
        fake_mastering = types.SimpleNamespace(
            normalize_options=lambda m: {},
            is_audio_active=lambda m: False,
            is_video_active=lambda m: False,
            cache_tag=lambda fp, m: fp,
        )
        fake_export_seams = types.SimpleNamespace(boundaries_from_ordered_parts=lambda *a, **kw: [])
        fake_audio_tracks = types.SimpleNamespace(soundtrack_sources=lambda st: (), named=lambda st: "")
        helper_ns = {
            "os": os,
            "store": _PlanStore,
            "media": media_mod,
            "timing": timing,
            "timeline": timeline,
            "cut_transitions": ct,
        }
        helper_funcs = _extract_functions(
            "h3_continuity/nodes.py",
            [
                "ordered_parts",
                "_virtual_parts_for_range",
                "_slice_parts_to_range",
                "_leading_movie_frames",
                "_video_windows",
                "_video_transitions",
                "_video_seams",
            ],
            helper_ns,
        )
        plan_ns = {
            "os": os,
            "copy": _copy,
            "store": _PlanStore,
            "media": media_mod,
            "timing": timing,
            "audio_tracks": fake_audio_tracks,
            "cut_transitions": ct,
            "_plural": lambda n, w: f"{n} {w}s",
            "_not_rebuilt": lambda err: str(err),
            "_assemble_routed_audio": lambda *a, **kw: (None, None, {}),
            "audio_parts": lambda *a, **kw: [],
            "_virtual_audio_parts": lambda *a, **kw: [],
            **helper_funcs,
        }
        h3_pkg = sys.modules["h3_continuity"]
        patch_modules = {
            "h3_continuity.cut_transitions": ct,
            "h3_continuity.subtitles": fake_subtitles,
            "h3_continuity.sequence_mastering": fake_mastering,
            "h3_continuity.export_seams": fake_export_seams,
        }
        spec = media_mod.resolve_delivery_spec(
            {"in_frame": in_frame, "out_frame": out_frame} if in_frame is not None else None,
            default_crf=10,
            check_available=False,
        )
        with (
            mock.patch.dict(sys.modules, patch_modules),
            mock.patch.object(h3_pkg, "cut_transitions", ct, create=True),
            mock.patch.object(h3_pkg, "subtitles", fake_subtitles, create=True),
            mock.patch.object(h3_pkg, "sequence_mastering", fake_mastering, create=True),
            mock.patch.object(h3_pkg, "export_seams", fake_export_seams, create=True),
        ):
            plan_funcs = _extract_functions("h3_continuity/nodes.py", ["_plan_full_video"], plan_ns)
            return plan_funcs["_plan_full_video"](
                tmp, "demo", manifest, 10, [], [], [],
                defer_audio=False,
                blend_seams=False,
                loop_trim=False,
                timeline=parsed,
                delivery=spec,
            )

    def test_single_track_visual_transitions_match_full_export_across_boundaries(self):
        try:
            import av  # noqa: F401
            import numpy as np
            import torch
        except ImportError:
            self.skipTest("torch/av/numpy not installed")
        media_mod = _load_module("h3_continuity.media", "h3_continuity/media.py")

        with tempfile.TemporaryDirectory() as tmp:
            # Distinct per-frame colors so any timing shift is immediately visible
            img_a = torch.zeros((24, 32, 32, 3), dtype=torch.float32)
            for i in range(24):
                img_a[i, :, :, 0] = 0.2 + 0.6 * (i / 23.0)
            img_b = torch.zeros((24, 32, 32, 3), dtype=torch.float32)
            for i in range(24):
                img_b[i, :, :, 2] = 0.2 + 0.6 * (i / 23.0)
            media_mod.write_segment_video(os.path.join(tmp, "a.mp4"), img_a, fps=24, crf=0)
            media_mod.write_segment_video(os.path.join(tmp, "b.mp4"), img_b, fps=24, crf=0)
            manifest = {
                "segments": [
                    {"index": 1, "stem": "a", "frames": 24, "context_frames": 0, "timeline": {"box": "box_1"}, "video": {"file": "a.mp4", "fps": 24, "frames": 24}},
                    {"index": 2, "stem": "b", "frames": 24, "context_frames": 0, "timeline": {"box": "box_2"}, "video": {"file": "b.mp4", "fps": 24, "frames": 24}},
                ],
            }

            for tr_type in ("cross_dissolve", "dip_to_black", "dip_to_white", "wipe"):
                doc = {
                    "version": 1,
                    "requires": ["cut-transitions-1"],
                    "boxes": [
                        {"id": "box_1", "frames": 24, "cut": True, "exact": True, "prompt": "A"},
                        {"id": "box_2", "frames": 24, "cut": True, "exact": True, "prompt": "B"},
                    ],
                    "cut_transitions": [{"before": "box_2", "type": tr_type, "frames": 12}],
                }
                parsed = timeline.parse(json.dumps(doc))
                full_plan, err = self._run_single_track_plan(tmp, parsed, manifest)
                self.assertEqual(err, "")
                full_out = os.path.join(tmp, f"full_{tr_type}.mp4")
                written, note = media_mod.build_full_video(
                    full_out, full_plan["windows"], None, 0, transitions=full_plan["transitions"]
                )
                self.assertIsNotNone(written, note)
                full_frames = self._decode_rgb_frames(full_out)
                self.assertEqual(len(full_frames), 48)

                # Test before-cut, mid-dissolve-left, exact-cut, mid-dissolve-right, and end-inside-transition
                for in_f, out_f in ((14, 34), (21, 30), (24, 36), (26, 40), (10, 24), (10, 27)):
                    rng_plan, err = self._run_single_track_plan(tmp, parsed, manifest, in_frame=in_f, out_frame=out_f)
                    self.assertEqual(err, "")
                    self.assertIsNotNone(rng_plan["output_trim"])
                    rng_out = os.path.join(tmp, f"rng_{tr_type}_{in_f}_{out_f}.mp4")
                    written, note = media_mod.build_full_video(
                        rng_out,
                        rng_plan["windows"],
                        None,
                        0,
                        transitions=rng_plan["transitions"],
                        output_trim=rng_plan["output_trim"],
                        clock_origin=rng_plan["clock_origin"],
                    )
                    self.assertIsNotNone(written, note)
                    rng_frames = self._decode_rgb_frames(rng_out)
                    self.assertEqual(len(rng_frames), out_f - in_f, f"{tr_type} [{in_f},{out_f})")
                    for idx, (rf, ff) in enumerate(zip(rng_frames, full_frames[in_f:out_f])):
                        max_diff = float(np.abs(rf - ff).max())
                        self.assertLessEqual(
                            max_diff, 1e-4,
                            f"{tr_type} [{in_f},{out_f}) frame {idx} drifted by {max_diff}",
                        )

    def test_single_track_short_clip_mixed_fps_and_caption_burn_in(self):
        try:
            import av  # noqa: F401
            import numpy as np
            import torch
        except ImportError:
            self.skipTest("torch/av/numpy not installed")
        media_mod = _load_module("h3_continuity.media", "h3_continuity/media.py")

        with tempfile.TemporaryDirectory() as tmp:
            # 1) Short clip A (4f) -> clip B (24f) with 12f cross_dissolve (left=4, right=8)
            img_short = torch.full((4, 32, 32, 3), 0.8, dtype=torch.float32)
            img_short[:, :, :, 1:] = 0.0
            img_long = torch.full((24, 32, 32, 3), 0.8, dtype=torch.float32)
            img_long[:, :, :, :2] = 0.0
            media_mod.write_segment_video(os.path.join(tmp, "short.mp4"), img_short, fps=24, crf=0)
            media_mod.write_segment_video(os.path.join(tmp, "long.mp4"), img_long, fps=24, crf=0)
            doc_short = {
                "version": 1,
                "requires": ["cut-transitions-1"],
                "boxes": [
                    {"id": "box_1", "frames": 4, "cut": True, "exact": True, "prompt": "Short"},
                    {"id": "box_2", "frames": 24, "cut": True, "exact": True, "prompt": "Long"},
                ],
                "cut_transitions": [{"before": "box_2", "type": "cross_dissolve", "frames": 12}],
            }
            parsed_short = timeline.parse(json.dumps(doc_short))
            manifest_short = {
                "segments": [
                    {"index": 1, "stem": "short", "frames": 4, "context_frames": 0, "timeline": {"box": "box_1"}, "video": {"file": "short.mp4", "fps": 24, "frames": 4}},
                    {"index": 2, "stem": "long", "frames": 24, "context_frames": 0, "timeline": {"box": "box_2"}, "video": {"file": "long.mp4", "fps": 24, "frames": 24}},
                ],
            }
            full_plan, err = self._run_single_track_plan(tmp, parsed_short, manifest_short)
            self.assertEqual(err, "")
            full_path = os.path.join(tmp, "short_full.mp4")
            media_mod.build_full_video(full_path, full_plan["windows"], None, 0, transitions=full_plan["transitions"])
            full_frames = self._decode_rgb_frames(full_path)

            # Start at frame 6 (inside B's 8-frame incoming half, past A!)
            rng_plan, err = self._run_single_track_plan(tmp, parsed_short, manifest_short, in_frame=6, out_frame=18)
            self.assertEqual(err, "")
            rng_path = os.path.join(tmp, "short_rng.mp4")
            seen_caption_times = []

            class _FakeCaptionBurnIn:
                has_cues = True

                def has_caption_at(self, t):
                    return True

                def apply(self, rgb_arr, t, target_space="sRGB"):
                    seen_caption_times.append(round(t, 6))
                    return rgb_arr

            media_mod.build_full_video(
                rng_path,
                rng_plan["windows"],
                None,
                0,
                transitions=rng_plan["transitions"],
                output_trim=rng_plan["output_trim"],
                clock_origin=rng_plan["clock_origin"],
                caption_burn_in=_FakeCaptionBurnIn(),
            )
            rng_frames = self._decode_rgb_frames(rng_path)
            self.assertEqual(len(rng_frames), 12)
            for rf, ff in zip(rng_frames, full_frames[6:18]):
                self.assertLessEqual(float(np.abs(rf - ff).max()), 1.0 / 255.0 + 1e-5)
            # Caption timestamps must be rebased to 0..11/24 (not padded timestamps)
            self.assertEqual(seen_caption_times, [round(i / 24.0, 6) for i in range(12)])

            # 2) Mixed FPS (24fps odd 39f clip A + 60fps 39 timeline frames = 98f clip B)
            # Use per-frame varying colors so any pulldown phase shift is immediately caught.
            img_24 = torch.zeros((39, 32, 32, 3), dtype=torch.float32)
            for i in range(39):
                img_24[i, :, :, 0] = 0.15 + 0.75 * (i / 38.0)
                img_24[i, :, :, 1] = 0.1 + 0.4 * ((i % 7) / 6.0)
            img_60 = torch.zeros((98, 32, 32, 3), dtype=torch.float32)
            for i in range(98):
                img_60[i, :, :, 2] = 0.15 + 0.75 * (i / 97.0)
                img_60[i, :, :, 1] = 0.1 + 0.4 * ((i % 11) / 10.0)
            media_mod.write_segment_video(os.path.join(tmp, "m24.mp4"), img_24, fps=24, crf=0)
            media_mod.write_segment_video(os.path.join(tmp, "m60.mp4"), img_60, fps=60, crf=0)
            doc_mix = {
                "version": 1,
                "requires": ["cut-transitions-1"],
                "boxes": [
                    {"id": "box_1", "frames": 39, "cut": True, "exact": True, "prompt": "24fps"},
                    {"id": "box_2", "frames": 39, "cut": True, "exact": True, "prompt": "60fps"},
                ],
                "cut_transitions": [{"before": "box_2", "type": "cross_dissolve", "frames": 12}],
            }
            parsed_mix = timeline.parse(json.dumps(doc_mix))
            manifest_mix = {
                "segments": [
                    {"index": 1, "stem": "m24", "frames": 39, "context_frames": 0, "timeline": {"box": "box_1"}, "video": {"file": "m24.mp4", "fps": 24, "frames": 39}},
                    {"index": 2, "stem": "m60", "frames": 39, "context_frames": 0, "timeline": {"box": "box_2"}, "video": {"file": "m60.mp4", "fps": 60, "frames": 98}},
                ],
            }
            mix_full_plan, err = self._run_single_track_plan(tmp, parsed_mix, manifest_mix)
            self.assertEqual(err, "")
            mix_full_path = os.path.join(tmp, "mix_full.mp4")
            media_mod.build_full_video(
                mix_full_path, mix_full_plan["windows"], None, 0, transitions=mix_full_plan["transitions"]
            )
            mix_full_frames = self._decode_rgb_frames(mix_full_path)

            # Test both even and odd pad_in parities (in_frame=36 -> pad_in=23 odd; in_frame=38 -> pad_in=25 odd)
            for in_f, out_f in ((36, 46), (38, 48)):
                mix_rng_plan, err = self._run_single_track_plan(
                    tmp, parsed_mix, manifest_mix, in_frame=in_f, out_frame=out_f
                )
                self.assertEqual(err, "")
                mix_rng_path = os.path.join(tmp, f"mix_rng_{in_f}_{out_f}.mp4")
                media_mod.build_full_video(
                    mix_rng_path,
                    mix_rng_plan["windows"],
                    None,
                    0,
                    transitions=mix_rng_plan["transitions"],
                    output_trim=mix_rng_plan["output_trim"],
                    clock_origin=mix_rng_plan["clock_origin"],
                )
                mix_rng_frames = self._decode_rgb_frames(mix_rng_path)
                lo_out = round(in_f * 60 / 24)
                hi_out = round(out_f * 60 / 24)
                self.assertEqual(len(mix_rng_frames), hi_out - lo_out)
                for idx_f, (rf, ff) in enumerate(zip(mix_rng_frames, mix_full_frames[lo_out:hi_out])):
                    self.assertLessEqual(
                        float(np.abs(rf - ff).max()),
                        1.0 / 255.0 + 1e-5,
                        f"24->60 [{in_f},{out_f}) frame {idx_f} drifted",
                    )

            # 2b) Mixed FPS where manifest omits video.fps on the 60fps clip:
            # build_full_video must compute trim bounds from its actual PyAV stream rate (60fps), not manifest float fps.
            manifest_no_fps = {
                "segments": [
                    {"index": 1, "stem": "m24", "frames": 39, "context_frames": 0, "timeline": {"box": "box_1"}, "video": {"file": "m24.mp4", "frames": 39}},
                    {"index": 2, "stem": "m60", "frames": 39, "context_frames": 0, "timeline": {"box": "box_2"}, "video": {"file": "m60.mp4", "frames": 98}},
                ],
            }
            no_fps_plan, err = self._run_single_track_plan(tmp, parsed_mix, manifest_no_fps, in_frame=36, out_frame=46)
            self.assertEqual(err, "")
            # Replace window 2 count with None (full 98-frame clip) so PyAV reads the full 60fps clip
            no_fps_windows = [no_fps_plan["windows"][0], (no_fps_plan["windows"][1][0], 0, None)]
            no_fps_path = os.path.join(tmp, "mix_no_fps.mp4")
            media_mod.build_full_video(
                no_fps_path,
                no_fps_windows,
                None,
                0,
                transitions=no_fps_plan["transitions"],
                output_trim=no_fps_plan["output_trim"],
                clock_origin=no_fps_plan["clock_origin"],
            )
            no_fps_frames = self._decode_rgb_frames(no_fps_path)
            lo_out = round(36 * 60 / 24)
            hi_out = round(46 * 60 / 24)
            self.assertEqual(len(no_fps_frames), hi_out - lo_out)
            for idx_f, (rf, ff) in enumerate(zip(no_fps_frames, mix_full_frames[lo_out:hi_out])):
                self.assertLessEqual(
                    float(np.abs(rf - ff).max()),
                    1.0 / 255.0 + 1e-5,
                    f"no-fps manifest frame {idx_f} drifted",
                )

            # 3) Mixed FPS 60fps -> 24fps (25f @ 60fps = 62 src frames + 23f @ 24fps, 12f transition, [16, 48))
            # eff_pad_in=3 quantizes to start=8 at 60fps (8/60s, not 3/24=7.5/60s); must emit 80 frames matching full.
            img_60_a = torch.zeros((62, 32, 32, 3), dtype=torch.float32)
            for i in range(62):
                img_60_a[i, :, :, 0] = 0.15 + 0.75 * (i / 61.0)
                img_60_a[i, :, :, 1] = 0.1 + 0.4 * ((i % 9) / 8.0)
            img_24_b = torch.zeros((23, 32, 32, 3), dtype=torch.float32)
            for i in range(23):
                img_24_b[i, :, :, 2] = 0.15 + 0.75 * (i / 22.0)
                img_24_b[i, :, :, 1] = 0.1 + 0.4 * ((i % 5) / 4.0)
            media_mod.write_segment_video(os.path.join(tmp, "m60a.mp4"), img_60_a, fps=60, crf=0)
            media_mod.write_segment_video(os.path.join(tmp, "m24b.mp4"), img_24_b, fps=24, crf=0)
            doc_60_24 = {
                "version": 1,
                "requires": ["cut-transitions-1"],
                "boxes": [
                    {"id": "box_1", "frames": 25, "cut": True, "exact": True, "prompt": "60fps"},
                    {"id": "box_2", "frames": 23, "cut": True, "exact": True, "prompt": "24fps"},
                ],
                "cut_transitions": [{"before": "box_2", "type": "cross_dissolve", "frames": 12}],
            }
            parsed_60_24 = timeline.parse(json.dumps(doc_60_24))
            manifest_60_24 = {
                "segments": [
                    {"index": 1, "stem": "m60a", "frames": 25, "context_frames": 0, "timeline": {"box": "box_1"}, "video": {"file": "m60a.mp4", "fps": 60, "frames": 62}},
                    {"index": 2, "stem": "m24b", "frames": 23, "context_frames": 0, "timeline": {"box": "box_2"}, "video": {"file": "m24b.mp4", "fps": 24, "frames": 23}},
                ],
            }
            full_60_24_plan, err = self._run_single_track_plan(tmp, parsed_60_24, manifest_60_24)
            self.assertEqual(err, "")
            full_60_24_path = os.path.join(tmp, "full_60_24.mp4")
            media_mod.build_full_video(
                full_60_24_path, full_60_24_plan["windows"], None, 0, transitions=full_60_24_plan["transitions"]
            )
            full_60_24_frames = self._decode_rgb_frames(full_60_24_path)
            self.assertEqual(len(full_60_24_frames), 120)

            rng_60_24_plan, err = self._run_single_track_plan(
                tmp, parsed_60_24, manifest_60_24, in_frame=16, out_frame=48
            )
            self.assertEqual(err, "")
            rng_60_24_path = os.path.join(tmp, "rng_60_24.mp4")
            media_mod.build_full_video(
                rng_60_24_path,
                rng_60_24_plan["windows"],
                None,
                0,
                transitions=rng_60_24_plan["transitions"],
                output_trim=rng_60_24_plan["output_trim"],
                clock_origin=rng_60_24_plan["clock_origin"],
            )
            rng_60_24_frames = self._decode_rgb_frames(rng_60_24_path)
            self.assertEqual(len(rng_60_24_frames), 80)
            for idx_f, (rf, ff) in enumerate(zip(rng_60_24_frames, full_60_24_frames[40:120])):
                self.assertLessEqual(
                    float(np.abs(rf - ff).max()),
                    1.0 / 255.0 + 1e-5,
                    f"60->24 [16,48) frame {idx_f} drifted",
                )

    def test_single_track_missing_margin_clip_zero_pad_and_range_inputs(self):
        try:
            import av  # noqa: F401
            import torch
        except ImportError:
            self.skipTest("torch/av not installed")
        media_mod = _load_module("h3_continuity.media", "h3_continuity/media.py")
        ct = _load_module("h3_continuity.cut_transitions", "h3_continuity/cut_transitions.py")

        with tempfile.TemporaryDirectory() as tmp:
            img_b = torch.full((24, 32, 32, 3), 0.5, dtype=torch.float32)
            media_mod.write_segment_video(os.path.join(tmp, "b.mp4"), img_b, fps=24, crf=0)
            doc = {
                "version": 1,
                "requires": ["cut-transitions-1"],
                "boxes": [
                    {"id": "box_1", "frames": 24, "cut": True, "exact": True, "prompt": "Missing A"},
                    {"id": "box_2", "frames": 24, "cut": True, "exact": True, "prompt": "Rendered B"},
                    {"id": "box_3", "frames": 24, "cut": True, "exact": True, "prompt": "Missing C"},
                ],
                "cut_transitions": [
                    {"before": "box_2", "type": "cross_dissolve", "frames": 12},
                    {"before": "box_3", "type": "wipe", "frames": 12},
                ],
            }
            parsed = timeline.parse(json.dumps(doc))
            # Only box_2 is rendered; neighbors box_1 and box_3 are unrendered
            manifest = {
                "segments": [
                    {"index": 2, "stem": "b", "frames": 24, "context_frames": 0, "timeline": {"box": "box_2"}, "video": {"file": "b.mp4", "fps": 24, "frames": 24}},
                ],
            }
            # Exporting [24, 48) (box_2) succeeds and skips transitions to missing neighbors
            plan, err = self._run_single_track_plan(tmp, parsed, manifest, in_frame=24, out_frame=48)
            self.assertEqual(err, "")
            self.assertIsNotNone(plan)
            self.assertIsNone(plan["output_trim"])
            self.assertFalse(plan["has_active_transitions"])
            self.assertEqual(len(plan["windows"]), 1)

            # Exporting [20, 48) (overlaps unrendered box_1) MUST fail
            bad_plan, bad_err = self._run_single_track_plan(tmp, parsed, manifest, in_frame=20, out_frame=48)
            self.assertIsNone(bad_plan)
            self.assertIn("no saved frames", bad_err)

            # Verify _single_track_range_inputs retains rendered neighbor for visual-only cut transition
            media_mod.write_segment_video(os.path.join(tmp, "a.mp4"), img_b, fps=24, crf=0)
            full_view = {
                "segments": [
                    {"index": 1, "stem": "a", "frames": 24, "context_frames": 0, "timeline": {"box": "box_1"}, "video": {"file": "a.mp4", "fps": 24, "frames": 24}},
                    {"index": 2, "stem": "b", "frames": 24, "context_frames": 0, "timeline": {"box": "box_2"}, "video": {"file": "b.mp4", "fps": 24, "frames": 24}},
                ],
            }

            class _TinyStore:
                @staticmethod
                def placed(view, count):
                    return list(view["segments"])

                @staticmethod
                def played_frames(entry):
                    return entry["frames"] - entry.get("context_frames", 0)

                @staticmethod
                def box_of(entry):
                    return (entry.get("timeline") or {}).get("box")

            tn_ns = {"os": os, "rules": timeline, "store": _TinyStore}
            h3_pkg = sys.modules["h3_continuity"]
            with (
                mock.patch.dict(sys.modules, {"h3_continuity.cut_transitions": ct}),
                mock.patch.object(h3_pkg, "cut_transitions", ct, create=True),
            ):
                tn_funcs = _extract_functions(
                    "h3_continuity/timeline_node.py",
                    ["_track_inserting_bridges", "_range_scope", "_single_track_range_inputs"],
                    tn_ns,
                )
                joined, _, _ = tn_funcs["_single_track_range_inputs"](
                    tmp, parsed, full_view, 3, [], [], 24, 48
                )
            # box_1 is rendered and within visual_pad of [24, 48), so it must be retained
            self.assertEqual([e["index"] for e in joined["segments"]], [1, 2])

    def test_multitrack_visual_transitions_short_clip_mixed_fps_jl_audio_and_missing_margin(self):
        try:
            import av  # noqa: F401
            import numpy as np
            import torch
            from safetensors.torch import save_file
        except ImportError:
            self.skipTest("torch/av/numpy/safetensors not installed")
        media_mod = _load_module("h3_continuity.media", "h3_continuity/media.py")
        fake_stacks = types.ModuleType("h3_continuity.stacks")
        fake_stacks.has_clip_edits = lambda *a, **kw: False
        fake_stacks._box_trim_in = lambda *a, **kw: 0
        fake_stacks._box_trim_out = lambda *a, **kw: 0
        fake_stacks._box_speed = lambda *a, **kw: 1.0
        fake_stacks._box_reverse = lambda *a, **kw: False
        fake_stacks._box_freeze = lambda *a, **kw: None
        fake_stacks._box_patches = lambda *a, **kw: ()
        fake_stacks._box_audio_pitch_preserve = lambda *a, **kw: True
        fake_stacks.substitute = lambda folder, parsed, manifest, count, crf, **kw: (manifest, [])
        fake_stacks.waiting = lambda *a, **kw: []
        fake_bridges = types.ModuleType("h3_continuity.bridges")
        fake_bridges.bridge_audio_mode = lambda *a, **kw: "keep"
        fake_audio_tracks = types.ModuleType("h3_continuity.audio_tracks")
        fake_audio_tracks.marked = lambda *a, **kw: []
        fake_audio_tracks.soundtrack_sources = lambda *a, **kw: ()
        stub_mods = {}
        if "h3_continuity.audio_tracks" not in sys.modules:
            stub_mods["h3_continuity.audio_tracks"] = fake_audio_tracks
        if "h3_continuity.stacks" not in sys.modules:
            stub_mods["h3_continuity.stacks"] = fake_stacks
        if "h3_continuity.bridges" not in sys.modules:
            stub_mods["h3_continuity.bridges"] = fake_bridges
        with mock.patch.dict(sys.modules, stub_mods):
            track_output_mod = _load_module("h3_continuity.track_output", "h3_continuity/track_output.py")

        with tempfile.TemporaryDirectory() as tmp:
            # 1) Two 24fps clips on v1 with visual transition + J-cut audio offset
            img_a = torch.zeros((24, 32, 32, 3), dtype=torch.float32)
            for i in range(24):
                img_a[i, :, :, 0] = 0.2 + 0.6 * (i / 23.0)
            img_b = torch.zeros((24, 32, 32, 3), dtype=torch.float32)
            for i in range(24):
                img_b[i, :, :, 2] = 0.2 + 0.6 * (i / 23.0)
            media_mod.write_segment_video(os.path.join(tmp, "va.mp4"), img_a, fps=24, crf=0)
            media_mod.write_segment_video(os.path.join(tmp, "vb.mp4"), img_b, fps=24, crf=0)

            sr = 24000
            save_file({"waveform": torch.full((1, sr), 0.25, dtype=torch.float32)}, os.path.join(tmp, "va.safetensors"), metadata={"sample_rate": str(sr)})
            save_file({"waveform": torch.full((1, sr), -0.25, dtype=torch.float32)}, os.path.join(tmp, "vb.safetensors"), metadata={"sample_rate": str(sr)})

            manifest = {
                "segments": [
                    {"index": 1, "stem": "va", "frames": 24, "context_frames": 0, "audio_sample_rate": sr, "timeline": {"box": "clip_a"}, "video": {"file": "va.mp4", "fps": 24, "frames": 24}},
                    {"index": 2, "stem": "vb", "frames": 24, "context_frames": 0, "audio_sample_rate": sr, "timeline": {"box": "clip_b"}, "video": {"file": "vb.mp4", "fps": 24, "frames": 24}},
                ],
            }

            def _build_mt(parsed_tl, manifest_in, in_f=None, out_f=None):
                spec = media_mod.resolve_delivery_spec(
                    {"in_frame": in_f, "out_frame": out_f} if in_f is not None else None,
                    default_crf=0,
                    check_available=False,
                )
                with mock.patch.object(track_output_mod.stacks, "has_clip_edits", return_value=False):
                    return track_output_mod.build(tmp, "mt", parsed_tl, manifest_in, 0, "full", delivery=spec)

            for tr_type in ("cross_dissolve", "dip_to_black", "dip_to_white", "wipe"):
                doc = {
                    "version": 1,
                    "requires": ["timeline-tracks-1", "cut-transitions-1"],
                    "tracks": [{"id": "v1", "type": "video", "name": "V1"}],
                    "boxes": [
                        {"id": "clip_a", "track": "v1", "start": 0, "frames": 24, "cut": True, "exact": True, "prompt": "a"},
                        {"id": "clip_b", "track": "v1", "start": 24, "frames": 24, "cut": True, "exact": True, "prompt": "b"},
                    ],
                    "cut_transitions": [
                        {"before": "clip_b", "type": tr_type, "frames": 12, "audio_offset": -4, "audio_crossfade": 4}
                    ],
                }
                parsed = timeline.parse(json.dumps(doc))
                rec_full, note = _build_mt(parsed, manifest)
                self.assertIsNotNone(rec_full, note)
                full_frames = self._decode_rgb_frames(os.path.join(tmp, rec_full["file"]))
                self.assertEqual(len(full_frames), 48)

                for in_f, out_f in ((14, 34), (21, 30), (24, 36), (26, 40), (10, 24)):
                    rec_rng, note = _build_mt(parsed, manifest, in_f, out_f)
                    self.assertIsNotNone(rec_rng, note)
                    rng_frames = self._decode_rgb_frames(os.path.join(tmp, rec_rng["file"]))
                    self.assertEqual(len(rng_frames), out_f - in_f, f"mt {tr_type} [{in_f},{out_f})")
                    for idx, (rf, ff) in enumerate(zip(rng_frames, full_frames[in_f:out_f])):
                        self.assertLessEqual(
                            float(np.abs(rf - ff).max()), 1e-4,
                            f"mt {tr_type} [{in_f},{out_f}) frame {idx} drifted",
                        )

            # 2) Mixed FPS (24fps odd 39f + 60fps 39 timeline frames = 98f)
            # Use per-frame varying colors so any pulldown phase shift is immediately caught.
            img_24 = torch.zeros((39, 32, 32, 3), dtype=torch.float32)
            for i in range(39):
                img_24[i, :, :, 0] = 0.15 + 0.75 * (i / 38.0)
                img_24[i, :, :, 1] = 0.1 + 0.4 * ((i % 7) / 6.0)
            img_60 = torch.zeros((98, 32, 32, 3), dtype=torch.float32)
            for i in range(98):
                img_60[i, :, :, 2] = 0.15 + 0.75 * (i / 97.0)
                img_60[i, :, :, 1] = 0.1 + 0.4 * ((i % 11) / 10.0)
            media_mod.write_segment_video(os.path.join(tmp, "mt24.mp4"), img_24, fps=24, crf=0)
            media_mod.write_segment_video(os.path.join(tmp, "mt60.mp4"), img_60, fps=60, crf=0)
            doc_mix = {
                "version": 1,
                "requires": ["timeline-tracks-1", "cut-transitions-1"],
                "tracks": [{"id": "v1", "type": "video", "name": "V1"}],
                "boxes": [
                    {"id": "clip_a", "track": "v1", "start": 0, "frames": 39, "cut": True, "exact": True, "prompt": "a"},
                    {"id": "clip_b", "track": "v1", "start": 39, "frames": 39, "cut": True, "exact": True, "prompt": "b"},
                ],
                "cut_transitions": [{"before": "clip_b", "type": "cross_dissolve", "frames": 12}],
            }
            parsed_mix = timeline.parse(json.dumps(doc_mix))
            manifest_mix = {
                "segments": [
                    {"index": 1, "stem": "mt24", "frames": 39, "context_frames": 0, "timeline": {"box": "clip_a"}, "video": {"file": "mt24.mp4", "fps": 24, "frames": 39}},
                    {"index": 2, "stem": "mt60", "frames": 39, "context_frames": 0, "timeline": {"box": "clip_b"}, "video": {"file": "mt60.mp4", "fps": 60, "frames": 98}},
                ],
            }
            rec_mix_full, note = _build_mt(parsed_mix, manifest_mix)
            self.assertIsNotNone(rec_mix_full, note)
            mix_full_frames = self._decode_rgb_frames(os.path.join(tmp, rec_mix_full["file"]))
            export_seams_mod = _load_module("h3_continuity.export_seams", "h3_continuity/export_seams.py")
            orig_bft = export_seams_mod.boundaries_from_track_rows
            seen_row_counts = {}
            for in_f, out_f in ((36, 46), (37, 47), (38, 48)):
                def _spy_bft(rows_arg, row_out_counts_arg, *a, _key=(in_f, out_f), **kw):
                    seen_row_counts[_key] = list(row_out_counts_arg)
                    return orig_bft(rows_arg, row_out_counts_arg, *a, **kw)

                with mock.patch.object(export_seams_mod, "boundaries_from_track_rows", side_effect=_spy_bft):
                    rec_mix_rng, note = _build_mt(parsed_mix, manifest_mix, in_f, out_f)
                self.assertIsNotNone(rec_mix_rng, note)
                mix_rng_frames = self._decode_rgb_frames(os.path.join(tmp, rec_mix_rng["file"]))
                lo_out = round(in_f * 60 / 24)
                hi_out = round(out_f * 60 / 24)
                self.assertEqual(len(mix_rng_frames), hi_out - lo_out)
                for idx_f, (rf, ff) in enumerate(zip(mix_rng_frames, mix_full_frames[lo_out:hi_out])):
                    self.assertLessEqual(
                        float(np.abs(rf - ff).max()),
                        1.0 / 255.0 + 1e-5,
                        f"mt 24->60 [{in_f},{out_f}) frame {idx_f} drifted",
                    )
            # Odd in_frame=37..47 with cut at 39 at 60fps: round(37*60/24)=92, round(39*60/24)=98, round(47*60/24)=118
            # -> unpadded_row_out_counts must be [6, 20] (not [5, 20] from 0-based rounding).
            self.assertEqual(seen_row_counts[(37, 47)], [6, 20])

            # 3) Missing margin clip outside [in_frame, out_frame) succeeds; missing inside fails
            doc_3 = {
                "version": 1,
                "requires": ["timeline-tracks-1", "cut-transitions-1"],
                "tracks": [{"id": "v1", "type": "video", "name": "V1"}],
                "boxes": [
                    {"id": "clip_a", "track": "v1", "start": 0, "frames": 24, "cut": True, "exact": True, "prompt": "a"},
                    {"id": "clip_b", "track": "v1", "start": 24, "frames": 24, "cut": True, "exact": True, "prompt": "b"},
                    {"id": "clip_c", "track": "v1", "start": 48, "frames": 24, "cut": True, "exact": True, "prompt": "c"},
                ],
                "cut_transitions": [
                    {"before": "clip_b", "type": "cross_dissolve", "frames": 12},
                    {"before": "clip_c", "type": "wipe", "frames": 12},
                ],
            }
            parsed_3 = timeline.parse(json.dumps(doc_3))
            manifest_only_b = {"segments": [manifest["segments"][1]]}
            rec_ok, note_ok = _build_mt(parsed_3, manifest_only_b, 24, 48)
            self.assertIsNotNone(rec_ok, note_ok)
            self.assertEqual(len(self._decode_rgb_frames(os.path.join(tmp, rec_ok["file"]))), 24)
            rec_bad, note_bad = _build_mt(parsed_3, manifest_only_b, 20, 48)
            self.assertIsNone(rec_bad)
            self.assertIn("Missing footage", note_bad)

            # 4) No active visual cut transitions -> zero extra frame decoding
            doc_plain = {
                "version": 1,
                "requires": ["timeline-tracks-1"],
                "tracks": [{"id": "v1", "type": "video", "name": "V1"}],
                "boxes": [
                    {"id": "clip_a", "track": "v1", "start": 0, "frames": 24, "cut": True, "exact": True, "prompt": "a"},
                    {"id": "clip_b", "track": "v1", "start": 24, "frames": 24, "cut": True, "exact": True, "prompt": "b"},
                ],
            }
            parsed_plain = timeline.parse(json.dumps(doc_plain))
            orig_track_frames = track_output_mod._track_frames
            picked_counts = {}

            def _spy_track_frames(path, frames, *a, **kw):
                picked_counts[os.path.basename(path)] = len(frames)
                return orig_track_frames(path, frames, *a, **kw)

            with mock.patch.object(track_output_mod, "_track_frames", side_effect=_spy_track_frames):
                rec_plain, note_plain = _build_mt(parsed_plain, manifest, 24, 36)
            self.assertIsNotNone(rec_plain, note_plain)
            self.assertEqual(picked_counts, {"vb.mp4": 12})


if __name__ == "__main__":
    unittest.main()
