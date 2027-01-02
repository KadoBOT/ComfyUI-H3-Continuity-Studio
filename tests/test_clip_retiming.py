"""Tests for non-destructive constant speed & reverse in clip-edits-1:
- timeline.py parsing, validation, freeze precedence, layout_key() invariance, and JS visibleFrames parity
- audio_retime.py PyAV libavfilter atempo / areverse / varispeed duration & pitch preservation
- nle_interchange.py FCPXML 1.11 <timeMap> and CMX 3600 EDL M2 speed statements
"""

import bisect
import importlib
import importlib.util
import json
import math
import os
import subprocess
import sys
import tempfile
import types
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

_REAL_STACKS = None
_REAL_STORE = None
_USING_FALLBACK_STUBS = False
_SAVED_SYS_MODULES: dict[str, object] | None = None

timeline = None
audio_retime = None
nle_interchange = None

_FALLBACK_SUBMODULES = (
    ("h3_continuity.atomic_io", "h3_continuity/atomic_io.py"),
    ("h3_continuity.timing", "h3_continuity/timing.py"),
    ("h3_continuity.tracks", "h3_continuity/tracks.py"),
    ("h3_continuity.audio_windows", "h3_continuity/audio_windows.py"),
    ("h3_continuity.cut_transitions", "h3_continuity/cut_transitions.py"),
    ("h3_continuity.delivery", "h3_continuity/delivery.py"),
    ("h3_continuity.timed_text", "h3_continuity/timed_text.py"),
    ("h3_continuity.layers", "h3_continuity/layers.py"),
    ("h3_continuity.patches", "h3_continuity/patches.py"),
    ("h3_continuity.prompt_spec", "h3_continuity/prompt_spec.py"),
    ("h3_continuity.scene_maps", "h3_continuity/scene_maps.py"),
    ("h3_continuity.still_scene", "h3_continuity/still_scene.py"),
    ("h3_continuity.dialogue", "h3_continuity/dialogue.py"),
    ("h3_continuity.timeline", "h3_continuity/timeline.py"),
    ("h3_continuity.audio_retime", "h3_continuity/audio_retime.py"),
    ("h3_continuity.nle_interchange", "h3_continuity/nle_interchange.py"),
)


_SAVED_PKG_ATTRS: dict[str, object] | None = None
_MISSING_ATTR = object()


def _load_submodule(name: str, rel_path: str):
    if name in sys.modules:
        mod = sys.modules[name]
    else:
        spec = importlib.util.spec_from_file_location(name, ROOT / rel_path)
        mod = importlib.util.module_from_spec(spec)
        sys.modules[name] = mod
        spec.loader.exec_module(mod)
    if name.startswith("h3_continuity.") and "h3_continuity" in sys.modules:
        setattr(sys.modules["h3_continuity"], name.split(".", 1)[1], mod)
    return mod


def _try_import_real_modules() -> bool:
    global timeline, audio_retime, nle_interchange, _REAL_STACKS, _REAL_STORE
    try:
        store_mod = importlib.import_module("h3_continuity.store")
        if not hasattr(store_mod, "validate_name"):
            return False
        ref_mod = importlib.import_module("h3_continuity.reference_assets")
        if not hasattr(ref_mod, "native_prompt"):
            return False
        timeline = importlib.import_module("h3_continuity.timeline")
        audio_retime = importlib.import_module("h3_continuity.audio_retime")
        nle_interchange = importlib.import_module("h3_continuity.nle_interchange")
        _REAL_STORE = store_mod
        try:
            _REAL_STACKS = importlib.import_module("h3_continuity.stacks")
        except Exception:
            _REAL_STACKS = None
        return True
    except Exception:
        return False


def _has_spec(name: str) -> bool:
    try:
        return importlib.util.find_spec(name) is not None
    except ValueError:
        return False


_HAS_REAL_MODULES = _try_import_real_modules()
_HAS_AV_AND_NUMPY = _has_spec("av") and _has_spec("numpy")
_HAS_STACKS_RUNTIME = (
    _REAL_STACKS is not None
    and _REAL_STORE is not None
    and _has_spec("torch")
    and _has_spec("numpy")
    and _has_spec("av")
)


def setUpModule():
    global timeline, audio_retime, nle_interchange, _USING_FALLBACK_STUBS, _SAVED_SYS_MODULES, _SAVED_PKG_ATTRS
    if _HAS_REAL_MODULES:
        return
    touched = [
        "h3_continuity",
        "h3_continuity.store",
        "h3_continuity.reference_assets",
        "h3_continuity.bridges",
        *(name for name, _ in _FALLBACK_SUBMODULES),
    ]
    _SAVED_SYS_MODULES = {k: sys.modules.get(k) for k in touched}
    existing_pkg = sys.modules.get("h3_continuity")
    if existing_pkg is not None:
        _SAVED_PKG_ATTRS = {
            name.split(".", 1)[1]: getattr(existing_pkg, name.split(".", 1)[1], _MISSING_ATTR)
            for name in touched
            if name.startswith("h3_continuity.")
        }
    else:
        _SAVED_PKG_ATTRS = None
    _USING_FALLBACK_STUBS = True

    if "h3_continuity" not in sys.modules:
        pkg = types.ModuleType("h3_continuity")
        pkg.__path__ = [str(ROOT / "h3_continuity")]
        sys.modules["h3_continuity"] = pkg
    pkg = sys.modules["h3_continuity"]

    existing_store = sys.modules.get("h3_continuity.store")
    if existing_store is None or not hasattr(existing_store, "validate_name"):
        stub_store = types.ModuleType("h3_continuity.store")
        stub_store.box_of = lambda entry: ((entry.get("timeline") or {}).get("box") if isinstance(entry, dict) else None)
        stub_store.validate_name = lambda name: name
        sys.modules["h3_continuity.store"] = stub_store
        setattr(pkg, "store", stub_store)

    existing_ref = sys.modules.get("h3_continuity.reference_assets")
    if existing_ref is None or not hasattr(existing_ref, "validate") or not hasattr(existing_ref, "native_prompt"):
        stub_ref = types.ModuleType("h3_continuity.reference_assets")
        stub_ref.validate = getattr(existing_ref, "validate", lambda value: value)
        stub_ref.native_prompt = lambda *a, **kw: ""
        sys.modules["h3_continuity.reference_assets"] = stub_ref
        setattr(pkg, "reference_assets", stub_ref)

    for mod_name, rel_path in _FALLBACK_SUBMODULES:
        _load_submodule(mod_name, rel_path)

    timeline = sys.modules["h3_continuity.timeline"]
    if not hasattr(getattr(timeline, "reference_assets", None), "native_prompt"):
        timeline.reference_assets = sys.modules["h3_continuity.reference_assets"]
    audio_retime = sys.modules["h3_continuity.audio_retime"]
    nle_interchange = sys.modules["h3_continuity.nle_interchange"]


def tearDownModule():
    global _USING_FALLBACK_STUBS, _SAVED_SYS_MODULES, _SAVED_PKG_ATTRS
    if not _USING_FALLBACK_STUBS or _SAVED_SYS_MODULES is None:
        return
    for k, prev in _SAVED_SYS_MODULES.items():
        if prev is None:
            sys.modules.pop(k, None)
        else:
            sys.modules[k] = prev
    pkg = sys.modules.get("h3_continuity")
    if pkg is not None and _SAVED_PKG_ATTRS is not None:
        for attr, prev_val in _SAVED_PKG_ATTRS.items():
            if prev_val is _MISSING_ATTR:
                if hasattr(pkg, attr):
                    delattr(pkg, attr)
            else:
                setattr(pkg, attr, prev_val)
    _SAVED_SYS_MODULES = None
    _SAVED_PKG_ATTRS = None
    _USING_FALLBACK_STUBS = False


def _estimate_dominant_freq_hz(samples: list[float], sample_rate: int) -> float:
    """Zero-crossing frequency estimator for a clean sine wave."""
    crossings = 0
    for a, b in zip(samples, samples[1:]):
        if a <= 0.0 < b:
            crossings += 1
    duration = len(samples) / float(sample_rate)
    return crossings / duration if duration > 0 else 0.0


class ClipRetimingTimelineTest(unittest.TestCase):
    def test_layout_key_unchanged_when_speed_reverse_or_pitch_change(self):
        base_doc = {
            "version": 1,
            "prompt": "Shared",
            "boxes": [
                {"id": "b1", "frames": 90, "prompt": "First shot", "seed": 42},
                {"id": "b2", "frames": 68, "prompt": "Second shot", "seed": 43},
            ],
        }
        retimed_doc = {
            "version": 1,
            "prompt": "Shared",
            "requires": ["clip-edits-1"],
            "boxes": [
                {
                    "id": "b1",
                    "frames": 90,
                    "prompt": "First shot",
                    "seed": 42,
                    "speed": 0.5,
                    "reverse": True,
                    "audio_pitch_preserve": False,
                },
                {
                    "id": "b2",
                    "frames": 68,
                    "prompt": "Second shot",
                    "seed": 43,
                    "speed": 2.0,
                },
            ],
        }
        t_base = timeline.parse(json.dumps(base_doc))
        t_retime = timeline.parse(json.dumps(retimed_doc))

        # layout_key() and played_frames() MUST stay identical
        for idx in (0, 1):
            self.assertEqual(timeline.layout_key(t_base, idx), timeline.layout_key(t_retime, idx))
            self.assertEqual(timeline.played_frames(t_base, idx), timeline.played_frames(t_retime, idx))

        # visible_frames reflects retiming
        self.assertEqual(timeline.visible_frames(t_retime, 0), 180)
        self.assertEqual(timeline.visible_frames(t_retime, 1), 34)

    def test_freeze_precedence_ignores_speed_and_reverse(self):
        doc = {
            "version": 1,
            "requires": ["clip-edits-1"],
            "boxes": [
                {
                    "id": "b1",
                    "frames": 90,
                    "prompt": "Freeze clip",
                    "freeze": {"source_take": "2026-01-01T00:00:00", "source_frame": 12, "frames": 48},
                    "speed": 0.5,
                    "reverse": True,
                }
            ],
        }
        parsed = timeline.parse(json.dumps(doc))
        self.assertEqual(timeline.clip_speed(parsed, 0), 1.0)
        self.assertIs(timeline.clip_reverse(parsed, 0), False)
        self.assertEqual(timeline.visible_frames(parsed, 0), 48)

    def test_validation_rejects_invalid_speed_and_types(self):
        for bad in (0.1, 0.24, 4.01, -1.0, True, "2.0"):
            doc = {"version": 1, "boxes": [{"id": "b1", "frames": 73, "prompt": "x", "speed": bad}]}
            with self.assertRaises(ValueError):
                timeline.parse(json.dumps(doc))
        with self.assertRaises(ValueError):
            timeline.parse(json.dumps({"version": 1, "boxes": [{"id": "b1", "frames": 73, "prompt": "x", "reverse": "yes"}]}))
        with self.assertRaises(ValueError):
            timeline.parse(json.dumps({"version": 1, "boxes": [{"id": "b1", "frames": 73, "prompt": "x", "audio_pitch_preserve": 1}]}))

    def test_python_and_js_visible_frames_exact_parity(self):
        cases = [
            {"frames": 90, "trim_in": 0, "trim_out": None, "speed": 0.25},
            {"frames": 90, "trim_in": 0, "trim_out": None, "speed": 0.5},
            {"frames": 90, "trim_in": 10, "trim_out": 15, "speed": 2.0},   # 5 / 2.0 = 2.5 -> 3
            {"frames": 90, "trim_in": 0, "trim_out": 7, "speed": 2.0},     # 7 / 2.0 = 3.5 -> 4
            {"frames": 73, "trim_in": 5, "trim_out": 60, "speed": 1.5},    # 55 / 1.5 = 36.67 -> 37
            {"frames": 73, "trim_in": 0, "trim_out": None, "speed": 0.75},
            {"frames": 73, "trim_in": 0, "trim_out": None, "speed": 1.25},
            {"frames": 73, "trim_in": 0, "trim_out": None, "speed": 4.0},
            {"frames": 22, "trim_in": 20, "trim_out": 21, "speed": 4.0},   # clamped to min 1
        ]
        script = (
            "import * as m from './web/h3c_timeline_model.mjs';"
            "const cases = JSON.parse(process.argv[1]);"
            "const out = cases.map(c => {"
            "  const box = { id: 'b1', frames: c.frames, prompt: 'p', speed: c.speed };"
            "  if (c.trim_in) box.trim_in = c.trim_in;"
            "  if (c.trim_out !== null) box.trim_out = c.trim_out;"
            "  const st = m.parseState(JSON.stringify({ version: 1, boxes: [box] }));"
            "  return m.visibleFrames(st, 0);"
            "});"
            "console.log(JSON.stringify(out));"
        )
        proc = subprocess.run(
            ["node", "--input-type=module", "-e", script, json.dumps(cases)],
            cwd=str(ROOT),
            check=True,
            capture_output=True,
            text=True,
        )
        js_results = json.loads(proc.stdout.strip())
        for case, js_vis in zip(cases, js_results):
            box = {"id": "b1", "frames": case["frames"], "prompt": "p", "speed": case["speed"]}
            if case["trim_in"]:
                box["trim_in"] = case["trim_in"]
            if case["trim_out"] is not None:
                box["trim_out"] = case["trim_out"]
            parsed = timeline.parse(json.dumps({"version": 1, "boxes": [box]}))
            py_vis = timeline.visible_frames(parsed, 0)
            self.assertEqual(py_vis, js_vis, f"Mismatch for {case}: py={py_vis} vs js={js_vis}")


class ClipRetimingAudioTest(unittest.TestCase):
    def test_atempo_chain_factors_stay_within_ffmpeg_bounds(self):
        self.assertEqual(audio_retime.atempo_chain(1.0), [])
        self.assertEqual(audio_retime.atempo_chain(0.25), [0.5, 0.5])
        self.assertEqual(audio_retime.atempo_chain(4.0), [2.0, 2.0])
        for spd in (0.25, 0.33, 0.5, 0.75, 1.25, 1.5, 2.0, 3.0, 4.0):
            factors = audio_retime.atempo_chain(spd)
            self.assertTrue(all(0.5 <= f <= 2.0 for f in factors))
            prod = math.prod(factors)
            self.assertAlmostEqual(prod, spd, places=4)

    def test_pitch_preserve_vs_varispeed_and_duration_accuracy(self):
        sr = 48000
        one_frame_samples = sr // 24
        # 1.0s of 440 Hz stereo sine wave
        tone = [math.sin(2.0 * math.pi * 440.0 * i / sr) for i in range(sr)]

        # 0.5x pitch-preserved: duration ~2.0s (within 1 video frame), pitch stays ~440 Hz
        slow_pp = audio_retime.retime_float_channels([tone, tone], sr, speed=0.5, pitch_preserve=True)
        self.assertLessEqual(abs(len(slow_pp[0]) - 2 * sr), one_frame_samples)
        mid = slow_pp[0][sr // 2 : sr + sr // 2]
        self.assertAlmostEqual(_estimate_dominant_freq_hz(mid, sr), 440.0, delta=15.0)

        # 0.5x varispeed (pitch_preserve=False): duration ~2.0s, pitch drops to ~220 Hz
        slow_vari = audio_retime.retime_float_channels([tone], sr, speed=0.5, pitch_preserve=False)
        self.assertLessEqual(abs(len(slow_vari[0]) - 2 * sr), one_frame_samples)
        mid_vari = slow_vari[0][sr // 2 : sr + sr // 2]
        self.assertAlmostEqual(_estimate_dominant_freq_hz(mid_vari, sr), 220.0, delta=10.0)

        # 2.0x reversed + target_samples exact fit
        target = sr // 2
        fast_rev = audio_retime.retime_float_channels(
            [tone], sr, speed=2.0, reverse=True, pitch_preserve=True, target_samples=target
        )
        self.assertEqual(len(fast_rev[0]), target)


class ClipRetimingInterchangeTest(unittest.TestCase):
    def test_fcpxml_timemap_and_edl_m2_for_retimed_and_reversed_clips(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            for fname in ("seg_001.mp4", "seg_002.mp4", "seg_003.mp4"):
                (folder / fname).write_bytes(b"fake-mp4")

            doc = {
                "version": 1,
                "requires": ["clip-edits-1"],
                "boxes": [
                    {"id": "b1", "frames": 48, "prompt": "Slow", "speed": 0.5},
                    {"id": "b2", "frames": 48, "prompt": "Fast rev", "speed": 2.0, "reverse": True},
                    {"id": "b3", "frames": 48, "prompt": "Normal"},
                ],
            }
            parsed = timeline.parse(json.dumps(doc))
            manifest = {
                "segments": [
                    {"timeline": {"box": "b1"}, "played": 48, "audio_sample_rate": 48000, "video": {"file": "seg_001.mp4", "fps": 24, "width": 1280, "height": 720}},
                    {"timeline": {"box": "b2"}, "played": 48, "audio_sample_rate": 48000, "video": {"file": "seg_002.mp4", "fps": 24, "width": 1280, "height": 720}},
                    {"timeline": {"box": "b3"}, "played": 48, "audio_sample_rate": 48000, "video": {"file": "seg_003.mp4", "fps": 24, "width": 1280, "height": 720}},
                ]
            }

            xml_text, xml_stats = nle_interchange.build_fcpxml(str(folder), "retime_seq", parsed, manifest)
            # Total duration: 96 + 24 + 48 = 168 frames
            self.assertEqual(xml_stats["duration_frames"], 168)
            root = ET.fromstring(xml_text.split("<!DOCTYPE fcpxml>\n", 1)[1])
            clips = root.findall(".//spine/asset-clip")
            self.assertEqual(len(clips), 3)

            # Clip 1: 0.5x slow -> duration 96 frames (9600/2400s), timeMap 0s->0s to 9600/2400s->4800/2400s
            tm1 = clips[0].find("timeMap")
            self.assertIsNotNone(tm1)
            pts1 = tm1.findall("timept")
            self.assertEqual(len(pts1), 2)
            self.assertEqual(pts1[0].attrib["time"], "0s")
            self.assertEqual(pts1[0].attrib["value"], "0s")
            self.assertEqual(pts1[1].attrib["time"], "9600/2400s")
            self.assertEqual(pts1[1].attrib["value"], "4800/2400s")

            # Clip 2: 2.0x reversed -> duration 24 frames (2400/2400s), timeMap 0s->4800/2400s to 2400/2400s->0s
            tm2 = clips[1].find("timeMap")
            self.assertIsNotNone(tm2)
            pts2 = tm2.findall("timept")
            self.assertEqual(len(pts2), 2)
            self.assertEqual(pts2[0].attrib["time"], "0s")
            self.assertEqual(pts2[0].attrib["value"], "4800/2400s")
            self.assertEqual(pts2[1].attrib["time"], "2400/2400s")
            self.assertEqual(pts2[1].attrib["value"], "0s")

            # Clip 3: normal 1.0x -> no timeMap
            self.assertIsNone(clips[2].find("timeMap"))

            # EDL: M2 speed statements for clips 1 and 2, none for clip 3
            edl_text, edl_stats = nle_interchange.build_edl(str(folder), "retime_seq", parsed, manifest)
            self.assertEqual(edl_stats["duration_frames"], 168)
            m2_lines = [line for line in edl_text.splitlines() if line.startswith("M2   ")]
            self.assertEqual(len(m2_lines), 2)
            self.assertIn("012.0", m2_lines[0])   # 24 * 0.5 = 12.0 fps
            self.assertIn("-48.0", m2_lines[1])   # -24 * 2.0 = -48.0 fps

    def test_fcpxml_note_precedes_timemap_and_reversed_slice_steps_backward(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            for fname in ("seg_001.mp4", "seg_002.mp4", "bridge_001.mp4"):
                (folder / fname).write_bytes(b"fake-mp4")

            # Item 8a: audio_crossfade > 0 + retimed clip emits <note> BEFORE <timeMap>
            doc_xfade = {
                "version": 1,
                "requires": ["clip-edits-1", "cut-transitions-1"],
                "boxes": [
                    {"id": "b1", "frames": 48, "exact": True, "prompt": "First"},
                    {"id": "b2", "frames": 48, "exact": True, "cut": True, "prompt": "Slow", "speed": 0.5},
                ],
                "cut_transitions": [
                    {"before": "b2", "kind": "cut", "frames": 0, "audio_crossfade": 4},
                ],
            }
            parsed_xfade = timeline.parse(json.dumps(doc_xfade))
            manifest_xfade = {
                "segments": [
                    {"timeline": {"box": "b1"}, "played": 48, "audio_sample_rate": 48000, "video": {"file": "seg_001.mp4", "fps": 24, "width": 1280, "height": 720}},
                    {"timeline": {"box": "b2"}, "played": 48, "audio_sample_rate": 48000, "video": {"file": "seg_002.mp4", "fps": 24, "width": 1280, "height": 720}},
                ]
            }
            xml_xfade, _ = nle_interchange.build_fcpxml(str(folder), "xfade_seq", parsed_xfade, manifest_xfade)
            root_xfade = ET.fromstring(xml_xfade.split("<!DOCTYPE fcpxml>\n", 1)[1])
            clip1 = root_xfade.findall(".//spine/asset-clip")[1]
            child_tags = [child.tag for child in list(clip1)]
            self.assertIn("note", child_tags)
            self.assertIn("timeMap", child_tags)
            self.assertLess(child_tags.index("note"), child_tags.index("timeMap"))

            # Item 8b: Reversed clip split by an inserted bridge steps backward from trim_in + src_dur
            # Clip b_rev is trimmed [10, 58) (48 src frames), reversed at 1.0x on V2 spanning timeline [0, 48).
            # V1 has b_a [0, 24) and b_b [24, 48) with a 12-frame inserted bridge before b_b (at timeline frame 24).
            # That splits V2 clip b_rev into two slices: [0, 24) (24f) and [24, 48) (24f).
            # For reversed b_rev ([10, 58)): slice 1 plays source [34, 58) reversed (start=34 -> 58..34),
            # slice 2 plays source [10, 34) reversed (start=10 -> 34..10).
            doc_rev_split = {
                "version": 1,
                "requires": ["clip-edits-1", "timeline-tracks-1"],
                "tracks": [{"id": "t1", "name": "V1", "type": "video"}, {"id": "t2", "name": "V2", "type": "video"}],
                "boxes": [
                    {"id": "b_a", "track": "t1", "start": 0, "frames": 24, "exact": True, "prompt": "A"},
                    {"id": "b_b", "track": "t1", "start": 24, "frames": 24, "exact": True, "cut": True, "prompt": "B"},
                    {"id": "b_rev", "track": "t2", "start": 0, "frames": 72, "exact": True, "trim_in": 10, "trim_out": 58, "reverse": True, "prompt": "Rev"},
                ],
                "bridges": [{"before": "b_b", "frames": 12}],
            }
            parsed_rev = timeline.parse(json.dumps(doc_rev_split))
            manifest_rev = {
                "segments": [
                    {"timeline": {"box": "b_a"}, "played": 24, "audio_sample_rate": 48000, "video": {"file": "seg_001.mp4", "fps": 24, "width": 1280, "height": 720}},
                    {"timeline": {"box": "b_b"}, "played": 24, "audio_sample_rate": 48000, "video": {"file": "seg_002.mp4", "fps": 24, "width": 1280, "height": 720}},
                    {"timeline": {"box": "b_rev"}, "played": 72, "audio_sample_rate": 48000, "video": {"file": "seg_001.mp4", "fps": 24, "width": 1280, "height": 720}},
                ],
                "bridges": [
                    {"box": "b_b", "timeline": {"box": "b_b", "before": "b_b", "mode": "insert"}, "played": 12, "audio_sample_rate": 48000, "video": {"file": "bridge_001.mp4", "fps": 24, "width": 1280, "height": 720}},
                ],
            }
            xml_rev, _ = nle_interchange.build_fcpxml(
                str(folder), "rev_split", parsed_rev, manifest_rev, active_bridges=["b_b"]
            )
            root_rev = ET.fromstring(xml_rev.split("<!DOCTYPE fcpxml>\n", 1)[1])
            lane_clips = [c for c in root_rev.findall(".//asset-clip") if c.attrib.get("lane") == "1"]
            self.assertEqual(len(lane_clips), 2)
            # Slice 1 starts at frame 34 (3400/2400s), slice 2 starts at frame 10 (1000/2400s)
            self.assertEqual(lane_clips[0].attrib["start"], "3400/2400s")
            self.assertEqual(lane_clips[1].attrib["start"], "1000/2400s")

    def test_range_export_slices_retimed_and_reversed_clips_in_fcpxml_and_edl(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder / "seg_001.mp4").write_bytes(b"\x00\x00\x00\x18ftypmp42")
            (folder / "seg_002.mp4").write_bytes(b"\x00\x00\x00\x18ftypmp42")

            # Single-track:
            # b1: 96 src frames @ 2.0x forward -> 48 visible frames [0, 48)
            # b2: 96 src frames @ 2.0x reverse -> 48 visible frames [48, 96)
            # Range export [12, 84) trims 12f off start of b1 and 12f off end of b2:
            # - b1 surviving: timeline [0, 36), duration=36, source [24, 96) (src_start=24, src_dur=72)
            # - b2 surviving: timeline [36, 72), duration=36, reversed source [24, 96) (src_start=24, src_dur=72 -> 96..24)
            doc = {
                "version": 1,
                "requires": ["clip-edits-1"],
                "boxes": [
                    {"id": "b1", "frames": 96, "exact": True, "speed": 2.0, "prompt": "Fast"},
                    {"id": "b2", "frames": 96, "exact": True, "cut": True, "speed": 2.0, "reverse": True, "prompt": "FastRev"},
                ],
            }
            parsed = timeline.parse(json.dumps(doc))
            manifest = {
                "segments": [
                    {"timeline": {"box": "b1"}, "played": 96, "audio_sample_rate": 48000, "video": {"file": "seg_001.mp4", "fps": 24, "width": 1280, "height": 720}},
                    {"timeline": {"box": "b2"}, "played": 96, "audio_sample_rate": 48000, "video": {"file": "seg_002.mp4", "fps": 24, "width": 1280, "height": 720}},
                ]
            }

            xml_text, meta = nle_interchange.build_fcpxml(
                str(folder), "retime_range", parsed, manifest, in_frame=12, out_frame=84
            )
            self.assertEqual(meta["duration_frames"], 72)
            root = ET.fromstring(xml_text.split("<!DOCTYPE fcpxml>\n", 1)[1])
            clips = root.findall(".//spine/asset-clip")
            self.assertEqual(len(clips), 2)

            # b1: start=2400/2400s (24f), duration=3600/2400s (36f), timeMap 0s->24f, 36f->96f
            self.assertEqual(clips[0].attrib["start"], "2400/2400s")
            self.assertEqual(clips[0].attrib["duration"], "3600/2400s")
            pts0 = clips[0].findall("./timeMap/timept")
            self.assertEqual(len(pts0), 2)
            self.assertEqual(pts0[0].attrib["value"], "2400/2400s")
            self.assertEqual(pts0[1].attrib["time"], "3600/2400s")
            self.assertEqual(pts0[1].attrib["value"], "9600/2400s")

            # b2: start=2400/2400s (24f), duration=3600/2400s (36f), timeMap 0s->96f, 36f->24f
            self.assertEqual(clips[1].attrib["start"], "2400/2400s")
            self.assertEqual(clips[1].attrib["duration"], "3600/2400s")
            pts1 = clips[1].findall("./timeMap/timept")
            self.assertEqual(len(pts1), 2)
            self.assertEqual(pts1[0].attrib["value"], "9600/2400s")
            self.assertEqual(pts1[1].attrib["time"], "3600/2400s")
            self.assertEqual(pts1[1].attrib["value"], "2400/2400s")

            # EDL: verify M2 speed lines and source in/out match [24, 96) = 00:00:01:00 -> 00:00:04:00
            edl_text, edl_meta = nle_interchange.build_edl(
                str(folder), "retime_range", parsed, manifest, in_frame=12, out_frame=84
            )
            self.assertEqual(edl_meta["duration_frames"], 72)
            self.assertIn("00:00:01:00 00:00:04:00 00:00:00:00 00:00:01:12", edl_text)
            self.assertIn("00:00:01:00 00:00:04:00 00:00:01:12 00:00:03:00", edl_text)
            self.assertIn("048.0", edl_text)
            self.assertIn("-48.0", edl_text)

            # Multi-track connected V2 reversed clip sliced by range [12, 36):
            # V2 b_rev: 48 src frames reversed @ 1.0x on [0, 48) -> surviving [12, 36) plays source [12, 36) reversed (36..12)
            doc_mt = {
                "version": 1,
                "requires": ["clip-edits-1", "timeline-tracks-1"],
                "tracks": [{"id": "t1", "name": "V1", "type": "video"}, {"id": "t2", "name": "V2", "type": "video"}],
                "boxes": [
                    {"id": "b_v1", "track": "t1", "start": 0, "frames": 48, "exact": True, "prompt": "V1"},
                    {"id": "b_rev", "track": "t2", "start": 0, "frames": 48, "exact": True, "reverse": True, "prompt": "V2Rev"},
                ],
            }
            parsed_mt = timeline.parse(json.dumps(doc_mt))
            manifest_mt = {
                "segments": [
                    {"timeline": {"box": "b_v1"}, "played": 48, "audio_sample_rate": 48000, "video": {"file": "seg_001.mp4", "fps": 24, "width": 1280, "height": 720}},
                    {"timeline": {"box": "b_rev"}, "played": 48, "audio_sample_rate": 48000, "video": {"file": "seg_002.mp4", "fps": 24, "width": 1280, "height": 720}},
                ]
            }
            xml_mt, _ = nle_interchange.build_fcpxml(
                str(folder), "mt_retime_range", parsed_mt, manifest_mt, in_frame=12, out_frame=36
            )
            root_mt = ET.fromstring(xml_mt.split("<!DOCTYPE fcpxml>\n", 1)[1])
            lane_clips = [c for c in root_mt.findall(".//asset-clip") if c.attrib.get("lane") == "1"]
            self.assertEqual(len(lane_clips), 1)
            self.assertEqual(lane_clips[0].attrib["start"], "1200/2400s")
            self.assertEqual(lane_clips[0].attrib["duration"], "2400/2400s")
            pts_mt = lane_clips[0].findall("./timeMap/timept")
            self.assertEqual(len(pts_mt), 2)
            self.assertEqual(pts_mt[0].attrib["value"], "3600/2400s")
            self.assertEqual(pts_mt[1].attrib["value"], "1200/2400s")


def _exec_defs(rel_path: str, names: tuple[str, ...], extra_globals: dict | None = None) -> dict:
    """Compile and execute selected top-level function/class definitions from a module in an isolated dict."""
    import ast
    src = (ROOT / rel_path).read_text(encoding="utf-8")
    tree = ast.parse(src)
    wanted = set(names)
    selected = [
        node for node in tree.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and node.name in wanted
    ]
    mod_ast = ast.Module(body=selected, type_ignores=[])
    ns: dict = dict(extra_globals or {})
    exec(compile(mod_ast, str(ROOT / rel_path), "exec"), ns)
    return ns


class ClipRetimingReviewRegressionTests(unittest.TestCase):
    def test_item1_and_item9_stacks_needs_compositing_and_chunked_frames_decode(self):
        open_calls = []

        class _FakeArray:
            def __init__(self, idx, nbytes):
                self.idx = idx
                self.nbytes = nbytes

        class _FakeFrame:
            def __init__(self, idx, container, nbytes):
                self._idx = idx
                self._container = container
                self._nbytes = nbytes

            def reformat(self, **_kw):
                if self._container.closed:
                    raise RuntimeError("VideoFrame accessed after av.open() closed")
                return self

            def to_ndarray(self):
                if self._container.closed:
                    raise RuntimeError("VideoFrame converted after av.open() closed")
                return _FakeArray(self._idx, self._nbytes)

        class _FakeContainer:
            def __init__(self, n_frames, frame_bytes):
                self.closed = False
                self._n_frames = n_frames
                self._frame_bytes = frame_bytes

            def __enter__(self):
                open_calls.append(1)
                return self

            def __exit__(self, *_exc):
                self.closed = True

            def decode(self, video=0):
                for i in range(self._n_frames):
                    yield _FakeFrame(i, self, self._frame_bytes)

        frame_bytes = 64 * 64 * 3
        n_frames = 8
        fake_av = types.SimpleNamespace(open=lambda _path: _FakeContainer(n_frames, frame_bytes))

        ns = _exec_defs(
            "h3_continuity/stacks.py",
            (
                "_box_freeze",
                "_box_source_take",
                "_box_audio_source_take",
                "_box_trim",
                "_box_patches",
                "_box_speed",
                "_box_reverse",
                "_is_retimed",
                "_needs_compositing",
                "_estimate_frame_bytes",
                "_build_video_pts_index",
                "_decode_batch_sequential",
                "_frames",
            ),
            {
                "av": fake_av,
                "bisect": bisect,
                "os": os,
                "rules": timeline,
                "_NON_MONOTONIC_CACHE_MAX_BYTES": 256 * 1024 * 1024,
            },
        )

        # Item 1: untrimmed clip with only speed=0.5 or reverse=True needs compositing
        p_norm = timeline.parse(json.dumps({"version": 1, "boxes": [{"id": "b1", "frames": 48, "prompt": "A"}]}))
        p_slow = timeline.parse(json.dumps({"version": 1, "requires": ["clip-edits-1"], "boxes": [{"id": "b1", "frames": 48, "prompt": "A", "speed": 0.5}]}))
        p_rev = timeline.parse(json.dumps({"version": 1, "requires": ["clip-edits-1"], "boxes": [{"id": "b1", "frames": 48, "prompt": "A", "reverse": True}]}))
        self.assertFalse(ns["_needs_compositing"](p_norm, 0, False, []))
        self.assertTrue(ns["_needs_compositing"](p_slow, 0, False, []))
        self.assertTrue(ns["_needs_compositing"](p_rev, 0, False, []))

        # Item 9: reversed picks with 2-frame cache budget forces 4 bounded chunk passes and never touches closed frames
        picks = list(reversed(range(n_frames)))
        decoded = list(ns["_frames"]("/tmp/fake.mp4", picks, (64, 64), "rgb24", max_cache_bytes=frame_bytes * 2))
        self.assertEqual([d.idx for d in decoded], picks)
        self.assertEqual(len(open_calls), 4)

        # Also verify out-of-range tail pick converts last_frame BEFORE container close
        out_of_range = list(ns["_frames"]("/tmp/fake.mp4", [12, 0], (64, 64), "rgb24"))
        self.assertEqual([d.idx for d in out_of_range], [n_frames - 1, 0])

    def test_item2_flatten_invalidates_continuity_and_clears_loop_on_retimed(self):
        from dataclasses import dataclass

        @dataclass(frozen=True)
        class FlattenContinuity:
            out_ctx: int
            incoming_video_intact: bool
            incoming_audio_intact: bool
            carried_from: str | None
            audio_pin: dict | None
            overlap_source: str | None
            overlap_meta: dict | None
            audio_carried_from: str | None = None

        class _StubPatches:
            GRID_BASE = 5

        class _StubStacks:
            @staticmethod
            def _patch_origin_frame(_entry):
                return 0

            @staticmethod
            def _is_retimed(tl, idx):
                spds = getattr(tl, "speed", None) or ()
                revs = getattr(tl, "reverse", None) or ()
                spd = spds[idx] if idx < len(spds) else 1.0
                rev = bool(revs[idx]) if idx < len(revs) else False
                return rev or abs(float(spd) - 1.0) > 1e-6

        class _StubStore:
            @staticmethod
            def has_segment_latents(_d, _e):
                return True

            @staticmethod
            def has_overlap_video(_d, _e):
                return True

        ns = _exec_defs(
            "h3_continuity/flatten.py",
            ("_grid_frames_for", "resolve_flatten_continuity", "_apply_flattened_box_state"),
            {
                "math": math,
                "FlattenContinuity": FlattenContinuity,
                "GRID_STEP": 17,
                "patches": _StubPatches,
                "stacks": _StubStacks,
                "store": _StubStore,
                "layers": sys.modules["h3_continuity.layers"],
                "rules": timeline,
            },
        )

        base_entry = {"context_frames": 22, "created": "2026-01-01T00:00:00"}
        c_normal = ns["resolve_flatten_continuity"](None, base_entry, None, 0, [], retimed=False)
        c_retimed = ns["resolve_flatten_continuity"](None, base_entry, None, 0, [], retimed=True)
        self.assertTrue(c_normal.incoming_video_intact)
        self.assertEqual(c_normal.out_ctx, 22)
        self.assertFalse(c_retimed.incoming_video_intact)
        self.assertEqual(c_retimed.out_ctx, 0)

        # _apply_flattened_box_state clears loop_to_start when was_retimed
        doc = {
            "version": 1,
            "requires": ["clip-edits-1"],
            "boxes": [{"id": "b1", "frames": 48, "prompt": "Loop", "loop_to_start": True, "reverse": True}],
        }
        parsed = timeline.parse(json.dumps(doc))
        self.assertTrue(parsed.boxes[0].loop_to_start)
        ns["_apply_flattened_box_state"](parsed, 0, 48, out_ctx=0)
        self.assertFalse(parsed.boxes[0].loop_to_start)
        self.assertEqual(parsed.speed[0], 1.0)
        self.assertFalse(parsed.reverse[0])

        # Verify H3C_Timeline.flatten passes retimed=stacks._is_retimed(...)
        tn_src = (ROOT / "h3_continuity/timeline_node.py").read_text(encoding="utf-8")
        self.assertIn("retimed=stacks._is_retimed(parsed, index)", tn_src)

    def test_item3_carry_bridge_and_loop_digests_react_to_retiming(self):
        bridges = _load_submodule("h3_continuity.bridges", "h3_continuity/bridges.py")
        stacks_ns = _exec_defs(
            "h3_continuity/stacks.py",
            (
                "_box_freeze",
                "_box_source_take",
                "_box_audio_source_take",
                "_box_trim",
                "_box_patches",
                "_box_speed",
                "_box_reverse",
                "_box_audio_pitch_preserve",
                "_is_retimed",
            ),
            {"rules": timeline},
        )
        stub_stacks = types.ModuleType("h3_continuity.stacks")
        for k, v in stacks_ns.items():
            setattr(stub_stacks, k, v)
        stub_stacks.TakeIndex = lambda folder: None
        stub_stacks._resolve_base_entry = lambda folder, tl, mf, idx, take_index=None: (folder, {"created": "T1"})
        stub_stacks._active_patches = lambda *a, **kw: []
        stub_stacks.patch_digest_record = lambda p, pe: p

        prev_stacks = sys.modules.get("h3_continuity.stacks")
        prev_has_lat = getattr(sys.modules["h3_continuity.store"], "has_segment_latents", None)
        sys.modules["h3_continuity.stacks"] = stub_stacks
        sys.modules["h3_continuity.store"].has_segment_latents = lambda _d, _e: False
        try:
            base = timeline.parse(json.dumps({
                "version": 1,
                "boxes": [
                    {"id": "b1", "frames": 48, "exact": True, "prompt": "A"},
                    {"id": "b2", "frames": 48, "exact": True, "prompt": "B", "cut": True},
                ],
            }))
            slow = timeline.parse(json.dumps({
                "version": 1,
                "requires": ["clip-edits-1"],
                "boxes": [
                    {"id": "b1", "frames": 48, "exact": True, "prompt": "A", "speed": 0.5},
                    {"id": "b2", "frames": 48, "exact": True, "prompt": "B", "cut": True},
                ],
            }))
            rev = timeline.parse(json.dumps({
                "version": 1,
                "requires": ["clip-edits-1"],
                "boxes": [
                    {"id": "b1", "frames": 48, "exact": True, "prompt": "A", "reverse": True},
                    {"id": "b2", "frames": 48, "exact": True, "prompt": "B", "cut": True},
                ],
            }))
            varispeed = timeline.parse(json.dumps({
                "version": 1,
                "requires": ["clip-edits-1"],
                "boxes": [
                    {"id": "b1", "frames": 48, "exact": True, "prompt": "A", "speed": 0.5, "audio_pitch_preserve": False},
                    {"id": "b2", "frames": 48, "exact": True, "prompt": "B", "cut": True},
                ],
            }))
            entry = {"created": "T1", "timeline": {"box": "b1"}, "played": 48}
            mf = {"segments": [entry]}
            d_base = bridges.edge_digest("/tmp", base, 0, entry, "before", mf)
            d_slow = bridges.edge_digest("/tmp", slow, 0, entry, "before", mf)
            d_rev = bridges.edge_digest("/tmp", rev, 0, entry, "before", mf)
            d_vari = bridges.edge_digest("/tmp", varispeed, 0, entry, "before", mf)
            self.assertEqual(len({d_base, d_slow, d_rev, d_vari}), 4)
        finally:
            if prev_stacks is None:
                sys.modules.pop("h3_continuity.stacks", None)
            else:
                sys.modules["h3_continuity.stacks"] = prev_stacks
            if prev_has_lat is None:
                delattr(sys.modules["h3_continuity.store"], "has_segment_latents")
            else:
                sys.modules["h3_continuity.store"].has_segment_latents = prev_has_lat

        # Verify box_checks.py gates raw fast path on not stacks._is_retimed
        bc_src = (ROOT / "h3_continuity/box_checks.py").read_text(encoding="utf-8")
        self.assertIn("not stacks._is_retimed(parsed, prev_idx)", bc_src)

    def test_item4_track_output_fingerprint_reacts_to_reverse_and_pitch(self):
        class _StubMedia:
            @staticmethod
            def fingerprint(payload):
                return json.dumps(payload, sort_keys=True)

            @staticmethod
            def delivery_fingerprint_key(*_a, **_kw):
                return None

        class _StubAudioTracks:
            @staticmethod
            def marked(*_a, **_kw):
                return []

            @staticmethod
            def fingerprint_payload(*_a, **_kw):
                return []

            @staticmethod
            def soundtrack_sources(*_a, **_kw):
                return []

        class _StubCutTransitions:
            @staticmethod
            def fingerprint_payload(*_a, **_kw):
                return []

        ns = _exec_defs(
            "h3_continuity/track_output.py",
            ("_clip_disabled", "_entries", "_active_inserting_bridges", "fingerprint"),
            {
                "__package__": "h3_continuity",
                "__name__": "h3_continuity.track_output",
                "os": __import__("os"),
                "tracks": sys.modules["h3_continuity.tracks"],
                "rules": timeline,
                "media": _StubMedia,
                "store": sys.modules["h3_continuity.store"],
                "audio_tracks": _StubAudioTracks,
                "bridges": _load_submodule("h3_continuity.bridges", "h3_continuity/bridges.py"),
                "cut_transitions": _StubCutTransitions,
                "stacks": types.SimpleNamespace(
                    has_clip_edits=lambda _tl, _i: True,
                    TakeIndex=lambda _f: None,
                    _resolve_base_entry=lambda *a, **kw: None,
                    _resolve_audio_base_entry=lambda *a, **kw: None,
                    _active_patches=lambda *a, **kw: [],
                    _box_freeze=lambda *a: None,
                    _box_source_take=lambda *a: None,
                    _box_audio_source_take=lambda *a: None,
                ),
                "_stamp_entry_files": lambda *a, **kw: None,
            },
        )
        doc1 = {"version": 1, "requires": ["clip-edits-1", "timeline-tracks-1"], "tracks": [{"id": "t1", "name": "V1", "type": "video"}],
                "boxes": [{"id": "b1", "track": "t1", "start": 0, "frames": 48, "exact": True, "prompt": "A", "speed": 0.5}]}
        doc2 = {"version": 1, "requires": ["clip-edits-1", "timeline-tracks-1"], "tracks": [{"id": "t1", "name": "V1", "type": "video"}],
                "boxes": [{"id": "b1", "track": "t1", "start": 0, "frames": 48, "exact": True, "prompt": "A", "speed": 0.5, "reverse": True}]}
        doc3 = {"version": 1, "requires": ["clip-edits-1", "timeline-tracks-1"], "tracks": [{"id": "t1", "name": "V1", "type": "video"}],
                "boxes": [{"id": "b1", "track": "t1", "start": 0, "frames": 48, "exact": True, "prompt": "A", "speed": 0.5, "audio_pitch_preserve": False}]}
        manifest = {"segments": [{"timeline": {"box": "b1"}, "played": 48, "video": {"file": "a.mp4"}}]}
        fp1 = ns["fingerprint"]("/tmp", timeline.parse(json.dumps(doc1)), manifest, "video")
        fp2 = ns["fingerprint"]("/tmp", timeline.parse(json.dumps(doc2)), manifest, "video")
        fp3 = ns["fingerprint"]("/tmp", timeline.parse(json.dumps(doc3)), manifest, "video")
        self.assertEqual(len({fp1, fp2, fp3}), 3)

    def test_item7_no_global_comfy_or_folder_paths_stubs_in_sys_modules(self):
        import subprocess

        code = (
            f"import sys; sys.path.insert(0, {str(ROOT)!r}); "
            "import tests.test_clip_retiming; "
            "leaked = [n for n in ('comfy', 'comfy.model_management', 'folder_paths') "
            "if n in sys.modules and getattr(sys.modules[n], '__spec__', None) is None]; "
            "assert not leaked, f'leaked synthetic sys.modules stubs: {leaked}'"
        )
        proc = subprocess.run(
            [sys.executable, "-c", code],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)

    def test_item13_batch_plan_simulate_post_commit_bakes_retimed_frames(self):
        import dataclasses

        ns = _exec_defs(
            "h3_continuity/batch_plan.py",
            ("_simulate_post_commit_parsed",),
            {"dataclasses": dataclasses, "rules": timeline},
        )
        parsed = timeline.parse(json.dumps({
            "version": 1,
            "requires": ["clip-edits-1"],
            "boxes": [{"id": "b1", "frames": 48, "exact": True, "prompt": "Slow", "speed": 0.5, "reverse": True, "audio_pitch_preserve": False}],
        }))
        sim = ns["_simulate_post_commit_parsed"](parsed, 0, context=5)
        self.assertEqual(sim.boxes[0].frames, 96)
        self.assertEqual(sim.speed[0], 1.0)
        self.assertFalse(sim.reverse[0])
        self.assertTrue(sim.audio_pitch_preserve[0])

    def test_item14_audio_retime_rejects_bool_speed_and_invalid_pcm_planes(self):
        with self.assertRaises(TypeError):
            audio_retime.atempo_chain(True)
        with self.assertRaises(TypeError):
            audio_retime.atempo_chain(False)
        with self.assertRaises(TypeError):
            audio_retime.retime_pcm_planes([b"\x00" * 16], 48000, speed=True)
        with self.assertRaises(ValueError):
            audio_retime.retime_pcm_planes([b"\x00" * 10], 48000, speed=0.5)
        with self.assertRaises(ValueError):
            audio_retime.retime_pcm_planes([b"\x00" * 16, b"\x00" * 20], 48000, speed=0.5)

    def test_item5_interchange_export_resets_retiming_on_non_stacked_clips(self):
        tn_src = (ROOT / "h3_continuity/timeline_node.py").read_text(encoding="utf-8")
        # Verify stack_parsed resets speed, reverse, and audio_pitch_preserve on non-stacked indices
        self.assertIn("stack_parsed.speed = [", tn_src)
        self.assertIn("stack_parsed.reverse = [", tn_src)
        self.assertIn("stack_parsed.audio_pitch_preserve = [", tn_src)
        self.assertIn("orig_spd[i] if (i in stacked_indices and i < len(orig_spd)) else 1.0", tn_src)

    def test_round2_is_loop_trim_active_skips_reversed_closing_clip(self):
        base = {
            "version": 1,
            "requires": ["clip-edits-1"],
            "boxes": [
                {"id": "b1", "frames": 48, "exact": True, "prompt": "Open", "seed": 1},
                {"id": "b2", "frames": 48, "exact": True, "cut": True, "loop_to_start": True, "prompt": "Close", "seed": 2},
            ],
        }
        parsed_fwd = timeline.parse(json.dumps(base))
        self.assertTrue(timeline.is_loop_trim_active(parsed_fwd))

        rev_doc = json.loads(json.dumps(base))
        rev_doc["boxes"][1]["reverse"] = True
        parsed_rev = timeline.parse(json.dumps(rev_doc))
        self.assertFalse(timeline.is_loop_trim_active(parsed_rev))

    def test_round2_load_loop_target_image_gates_fast_paths_on_retiming(self):
        tn_src = (ROOT / "h3_continuity/timeline_node.py").read_text(encoding="utf-8")
        self.assertIn("is_retimed = stacks._is_retimed(parsed, first_idx)", tn_src)
        self.assertIn("if trim_in == 0 and freeze is None and not patches_at_start and not has_layers and not is_retimed:", tn_src)
        self.assertIn("elif trim_in > 0 and not patches_at_start and not has_layers and not is_retimed:", tn_src)
        self.assertIn("fallback_frame = max(trim_in, trim_end - 1)", tn_src)

    def test_round2_studio_batches_retiming_commit_matches_batch_plan(self):
        from typing import Any

        sb_ns = _exec_defs(
            "h3_continuity/studio_batches.py",
            ("_is_int", "_is_finite_number", "_visible_length_raw"),
            {"Any": Any, "math": math, "rules": timeline},
        )
        self.assertEqual(sb_ns["_visible_length_raw"]({"frames": 48, "speed": 0.5}), 96)
        self.assertEqual(sb_ns["_visible_length_raw"]({"frames": 48, "trim_in": 10, "trim_out": 15, "speed": 2.0}), 3)
        self.assertEqual(
            sb_ns["_visible_length_raw"]({"frames": 48, "speed": 0.5, "freeze": {"frames": 24, "source_frame": 0}}),
            24,
        )
        sb_src = (ROOT / "h3_continuity/studio_batches.py").read_text(encoding="utf-8")
        self.assertIn('"audio_pitch_preserve"', sb_src)
        self.assertIn("rules.retimed_frames(trimmed, speed)", sb_src)

    def test_estimate_frame_bytes_format_budgets(self):
        ns = _exec_defs(
            "h3_continuity/stacks.py",
            ("_estimate_frame_bytes",),
            {},
        )
        est = ns["_estimate_frame_bytes"]
        cache_budget = 256 * 1024 * 1024

        # Exact byte sizes for yuv420p (8-bit 4:2:0), yuv420p10le (10-bit 4:2:0), and rgb24
        self.assertEqual(est((1920, 1080), "yuv420p"), 1920 * 1080 * 3 // 2)
        self.assertEqual(est((1920, 1080), types.SimpleNamespace(name="yuv420p")), 1920 * 1080 * 3 // 2)
        self.assertEqual(est((1920, 1080), "yuv420p10le"), 1920 * 1080 * 3)
        self.assertEqual(est((1920, 1080), "rgb24"), 1920 * 1080 * 3)
        self.assertEqual(est((3840, 2160), "yuv420p"), 3840 * 2160 * 3 // 2)
        self.assertEqual(est((3840, 2160), "yuv420p10le"), 3840 * 2160 * 3)

        # High-bit-depth RGB and YUV formats
        self.assertEqual(est((1920, 1080), "p010le"), 1920 * 1080 * 3)
        self.assertEqual(est((1920, 1080), "yuv422p10le"), 1920 * 1080 * 4)
        self.assertEqual(est((1920, 1080), "yuva420p10le"), 1920 * 1080 * 5)
        self.assertEqual(est((1920, 1080), "yuv444p10le"), 1920 * 1080 * 6)
        self.assertEqual(est((1920, 1080), "rgb48le"), 1920 * 1080 * 6)
        self.assertEqual(est((1920, 1080), "rgba64le"), 1920 * 1080 * 8)

        # 8-bit yuv420p doubles batch capacity vs 3 bytes/pixel at 1080p and 4K
        cap_1080_8bit = cache_budget // est((1920, 1080), "yuv420p")
        cap_1080_10bit = cache_budget // est((1920, 1080), "yuv420p10le")
        cap_4k_8bit = cache_budget // est((3840, 2160), "yuv420p")
        cap_4k_10bit = cache_budget // est((3840, 2160), "yuv420p10le")
        self.assertGreaterEqual(cap_1080_8bit, cap_1080_10bit * 2)
        self.assertGreaterEqual(cap_4k_8bit, cap_4k_10bit * 2)

    def test_frames_seek_fallback_on_malformed_pts_and_seek_failure(self):
        class _FakeArray:
            def __init__(self, idx):
                self.idx = idx

        class _FakeFrame:
            def __init__(self, idx, pts):
                self.idx = idx
                self.pts = pts

            def reformat(self, **_kw):
                return self

            def to_ndarray(self):
                return _FakeArray(self.idx)

        class _FakePacket:
            def __init__(self, pts, dts=0, is_discard=False, is_corrupt=False, is_keyframe=False, size=100):
                self.pts = pts
                self.dts = dts
                self.is_discard = is_discard
                self.is_corrupt = is_corrupt
                self.is_keyframe = is_keyframe
                self.size = size

        lifecycle = {"enters": 0, "exits": 0, "seeks": 0}

        class _MalformedContainer:
            def __init__(self, mode, n_frames=6):
                self._mode = mode
                self._n_frames = n_frames
                self._last_seek_ts = None
                self.streams = types.SimpleNamespace(video=[object()])

            def __enter__(self):
                lifecycle["enters"] += 1
                return self

            def __exit__(self, *_exc):
                lifecycle["exits"] += 1
                return False

            def demux(self, _stream):
                if self._mode == "missing_pts":
                    yield _FakePacket(0, 0, is_keyframe=True)
                    yield _FakePacket(None, 1)
                elif self._mode == "non_empty_none_pts_dts":
                    yield _FakePacket(0, 0, is_keyframe=True)
                    yield _FakePacket(None, None, size=100)
                    for i in range(2, self._n_frames):
                        yield _FakePacket(i * 100, i * 100)
                elif self._mode == "zero_size_with_pts":
                    yield _FakePacket(0, 0, is_keyframe=True)
                    yield _FakePacket(100, 100, size=0)
                    for i in range(2, self._n_frames):
                        yield _FakePacket(i * 100, i * 100)
                elif self._mode == "non_keyframe_start":
                    for i in range(self._n_frames):
                        yield _FakePacket(i * 100, i * 100, is_keyframe=(i == 3))
                elif self._mode == "leading_rasl":
                    yield _FakePacket(100, 0, is_keyframe=True)
                    yield _FakePacket(50, 50, is_keyframe=False)
                    for i in range(2, self._n_frames):
                        yield _FakePacket(i * 100, i * 100)
                elif self._mode == "duplicate_pts":
                    yield _FakePacket(0, 0, is_keyframe=True)
                    yield _FakePacket(0, 1)
                elif self._mode == "overshoot_retry":
                    # Keyframes at 0 (pts=100, dts=0) and 3 (pts=400, dts=300)
                    for i in range(self._n_frames):
                        yield _FakePacket((i + 1) * 100, i * 100, is_keyframe=(i in (0, 3)))
                elif self._mode == "single_batch_overshoot_fallback":
                    # Keyframes at 0 (pts=0, dts=0) and 3 (pts=300, dts=300)
                    for i in range(self._n_frames):
                        yield _FakePacket(i * 100, i * 100, is_keyframe=(i in (0, 3)))
                else:
                    for i in range(self._n_frames):
                        yield _FakePacket(i * 100, i * 100, is_keyframe=(i == 0))
                yield _FakePacket(None, None, size=0)

            def seek(self, ts, *_a, **_kw):
                lifecycle["seeks"] += 1
                self._last_seek_ts = ts
                if self._mode == "seek_error":
                    raise OSError("seek failed")

            def decode(self, video=0):
                if self._mode == "non_monotonic_decode" and video != 0:
                    # Emit non-monotonic PTS when called with video_stream (seek path)
                    for idx, pts in [(0, 200), (1, 100)]:
                        yield _FakeFrame(idx, pts)
                    return
                if self._mode == "overshoot_retry" and video != 0:
                    # Simulate overshoot when seeking to kf1.pts (400), succeeding on kf1.dts (300)
                    start = 4 if self._last_seek_ts == 400 else (3 if self._last_seek_ts == 300 else 0)
                    for i in range(start, self._n_frames):
                        yield _FakeFrame(i, (i + 1) * 100)
                    return
                if self._mode == "single_batch_overshoot_fallback" and video != 0:
                    # Always overshoot on batch targeting frame 3 (kf1=300 -> start=5), but succeed on frame 0 (kf0=0 -> start=0)
                    start = 5 if self._last_seek_ts == 300 else 0
                    for i in range(start, self._n_frames):
                        yield _FakeFrame(i, i * 100)
                    return
                for i in range(self._n_frames):
                    pts = (i + 1) * 100 if self._mode == "overshoot_retry" else i * 100
                    yield _FakeFrame(i, pts)

        picks = [9, 5, 4, 3, 2, 1, 0]
        expected = [5, 5, 4, 3, 2, 1, 0]
        frame_bytes = 64 * 64 * 3 // 2

        modes = (
            "missing_pts",
            "non_empty_none_pts_dts",
            "zero_size_with_pts",
            "non_keyframe_start",
            "leading_rasl",
            "duplicate_pts",
            "seek_error",
            "non_monotonic_decode",
            "overshoot_retry",
            "single_batch_overshoot_fallback",
        )
        for mode in modes:
            lifecycle["enters"] = lifecycle["exits"] = lifecycle["seeks"] = 0
            fake_av = types.SimpleNamespace(open=lambda _p, m=mode: _MalformedContainer(m))
            ns = _exec_defs(
                "h3_continuity/stacks.py",
                ("_estimate_frame_bytes", "_build_video_pts_index", "_decode_batch_sequential", "_frames"),
                {"av": fake_av, "bisect": bisect, "os": os, "_NON_MONOTONIC_CACHE_MAX_BYTES": 256 * 1024 * 1024},
            )
            got = list(ns["_frames"]("/tmp/malformed.mp4", picks, (64, 64), "yuv420p", max_cache_bytes=frame_bytes * 2))
            self.assertEqual([g.idx for g in got], expected, f"fallback failed for mode={mode}")
            self.assertGreaterEqual(lifecycle["enters"], 1, f"expected at least one container open for mode={mode}")
            self.assertEqual(
                lifecycle["enters"],
                lifecycle["exits"],
                f"unbalanced __enter__/__exit__ for mode={mode}",
            )
            if mode == "overshoot_retry":
                # Must stay on the single open container and retry seek via kf_dts without sequential fallback
                self.assertEqual(lifecycle["enters"], 1)
                self.assertGreaterEqual(lifecycle["seeks"], 4)
            elif mode == "single_batch_overshoot_fallback":
                # Even if one batch overshoots, it retries preceding keyframe (0) and stays on 1 container open
                self.assertEqual(lifecycle["enters"], 1)
            elif mode in ("non_empty_none_pts_dts", "zero_size_with_pts", "non_keyframe_start", "leading_rasl"):
                # Must reject index during demux and never attempt seek
                self.assertEqual(lifecycle["seeks"], 0, f"mode={mode} should fall back before seeking")


@unittest.skipUnless(_HAS_AV_AND_NUMPY, "requires PyAV and NumPy")
class FramesKeyframeSeekRegressionTest(unittest.TestCase):
    @staticmethod
    def _encode_clip(path, num_frames, width, height, codec="libx264", options=None, start_pts_offset=0, mux_options=None):
        import av
        import numpy as np

        open_kwargs = {"mode": "w"}
        if mux_options:
            open_kwargs["options"] = mux_options
        with av.open(path, **open_kwargs) as container:
            stream = container.add_stream(codec, rate=24)
            stream.width = width
            stream.height = height
            stream.pix_fmt = "yuv420p"
            if options:
                stream.options = options
            for i in range(num_frames):
                img = np.zeros((height, width, 3), dtype=np.uint8)
                img[:, :, 0] = (i * 5) % 256
                img[:, :, 1] = (i * 11) % 256
                img[:, :, 2] = (i * 17) % 256
                frame = av.VideoFrame.from_ndarray(img, format="rgb24")
                for pkt in stream.encode(frame):
                    if start_pts_offset:
                        if pkt.pts is not None:
                            pkt.pts += start_pts_offset
                        if pkt.dts is not None:
                            pkt.dts += start_pts_offset
                    container.mux(pkt)
            for pkt in stream.encode(None):
                if start_pts_offset:
                    if pkt.pts is not None:
                        pkt.pts += start_pts_offset
                    if pkt.dts is not None:
                        pkt.dts += start_pts_offset
                container.mux(pkt)

    def test_reversed_multi_gop_mp4_seeks_under_2x_decoded_frames_and_matches_sequential(self):
        import av
        import numpy as np

        stats = {"opens": 0, "seeks": 0, "decoded": 0}
        real_open = av.open

        class _InstrumentedContainer:
            def __init__(self, inner):
                self._inner = inner

            def __enter__(self):
                stats["opens"] += 1
                self._inner.__enter__()
                return self

            def __exit__(self, *args):
                return self._inner.__exit__(*args)

            def __getattr__(self, name):
                return getattr(self._inner, name)

            def seek(self, *args, **kwargs):
                stats["seeks"] += 1
                return self._inner.seek(*args, **kwargs)

            def decode(self, *args, **kwargs):
                for frame in self._inner.decode(*args, **kwargs):
                    stats["decoded"] += 1
                    yield frame

        instrumented_av = types.SimpleNamespace(
            open=lambda *a, **kw: _InstrumentedContainer(real_open(*a, **kw)),
            error=av.error,
        )
        ns = _exec_defs(
            "h3_continuity/stacks.py",
            ("_estimate_frame_bytes", "_build_video_pts_index", "_decode_batch_sequential", "_frames"),
            {"av": instrumented_av, "bisect": bisect, "os": os, "_NON_MONOTONIC_CACHE_MAX_BYTES": 256 * 1024 * 1024},
        )
        frames_fn = ns["_frames"]
        est_bytes = ns["_estimate_frame_bytes"]

        width, height = 128, 96
        num_frames = 120
        frame_bytes = est_bytes((width, height), "yuv420p")
        self.assertEqual(frame_bytes, width * height * 3 // 2)

        variants = [
            ("h264_bframes_gop24", "libx264", {"g": "24", "bf": "3", "preset": "ultrafast"}, 0, None),
            ("h264_no_editlist_bframes_gop24", "libx264", {"g": "24", "bf": "3", "preset": "ultrafast"}, 0, {"use_editlist": "0"}),
            ("h264_nonzero_start", "libx264", {"g": "24", "bf": "3", "preset": "ultrafast"}, 40000, None),
            ("h264_intra", "libx264", {"g": "1", "preset": "ultrafast"}, 0, None),
        ]

        with tempfile.TemporaryDirectory() as tmpdir:
            for label, codec, opts, pts_offset, mux_opts in variants:
                mp4_path = os.path.join(tmpdir, f"{label}.mp4")
                self._encode_clip(
                    mp4_path,
                    num_frames,
                    width,
                    height,
                    codec=codec,
                    options=opts,
                    start_pts_offset=pts_offset,
                    mux_options=mux_opts,
                )

                # Reference sequential decode from frame 0
                with av.open(mp4_path) as ref_c:
                    ref_frames = [
                        f.reformat(width=width, height=height, format="yuv420p").to_ndarray()
                        for f in ref_c.decode(video=0)
                    ]
                self.assertEqual(len(ref_frames), num_frames)

                # Strict reversed pass with tight 20-frame cache budget (6 batches)
                picks_rev = list(reversed(range(num_frames)))
                stats["opens"] = stats["seeks"] = stats["decoded"] = 0
                got_rev = list(frames_fn(mp4_path, picks_rev, (width, height), "yuv420p", max_cache_bytes=frame_bytes * 20))
                self.assertEqual(len(got_rev), num_frames)
                self.assertEqual(stats["opens"], 1, f"{label} should open container once")
                self.assertGreaterEqual(stats["seeks"], 6, f"{label} should seek per batch")
                self.assertLess(
                    stats["decoded"],
                    num_frames * 2,
                    f"{label} decoded {stats['decoded']} frames (>= 2x {num_frames}), regression to full rescan",
                )
                for pick, arr in zip(picks_rev, got_rev):
                    np.testing.assert_array_equal(arr, ref_frames[pick])

                # Batch min_needed immediately before a keyframe (frame 23 before KF at 24, frame 47 before KF at 48)
                picks_pre_kf = [48, 47, 24, 23, 0]
                stats["opens"] = stats["seeks"] = stats["decoded"] = 0
                got_pre_kf = list(frames_fn(mp4_path, picks_pre_kf, (width, height), "yuv420p", max_cache_bytes=frame_bytes * 2))
                self.assertEqual(stats["opens"], 1, f"{label} pre-keyframe batch should not fall back to sequential")
                self.assertEqual(len(got_pre_kf), len(picks_pre_kf))
                for pick, arr in zip(picks_pre_kf, got_pre_kf):
                    np.testing.assert_array_equal(arr, ref_frames[pick])

                # Picks past EOF + repeated picks + non-monotonic order
                picks_mixed = [num_frames + 10, num_frames, num_frames - 1, 50, 50, 0, 75, 0]
                stats["opens"] = stats["seeks"] = stats["decoded"] = 0
                got_mixed = list(frames_fn(mp4_path, picks_mixed, (width, height), "yuv420p", max_cache_bytes=frame_bytes * 3))
                self.assertEqual(stats["opens"], 1)
                self.assertEqual(len(got_mixed), len(picks_mixed))
                for pick, arr in zip(picks_mixed, got_mixed):
                    np.testing.assert_array_equal(arr, ref_frames[min(pick, num_frames - 1)])


@unittest.skipUnless(_HAS_STACKS_RUNTIME, "requires ComfyUI Python runtime (torch, numpy, av, h3_continuity.stacks)")
class StacksEndToEndRetimingTest(unittest.TestCase):
    def test_stacks_substitute_and_build_end_to_end_untrimmed_retimed_reversed_clip(self):
        import av
        import numpy as np
        import torch

        stacks_mod = _REAL_STACKS
        store_mod = _REAL_STORE
        fps = 24
        num_frames = 24
        width, height = 64, 64
        sr = 48000

        with tempfile.TemporaryDirectory() as folder:
            mp4_name = "seg_001.mp4"
            mp4_path = os.path.join(folder, mp4_name)
            with av.open(mp4_path, mode="w") as container:
                stream = container.add_stream("libx264", rate=fps)
                stream.width = width
                stream.height = height
                stream.pix_fmt = "yuv420p"
                for i in range(num_frames):
                    luma = 16 + int((220 * i) / (num_frames - 1))
                    img = np.full((height, width, 3), luma, dtype=np.uint8)
                    frame = av.VideoFrame.from_ndarray(img, format="rgb24")
                    for pkt in stream.encode(frame):
                        container.mux(pkt)
                for pkt in stream.encode(None):
                    container.mux(pkt)

            t = torch.arange(sr, dtype=torch.float32) / float(sr)
            waveform = torch.sin(2.0 * math.pi * 440.0 * t).unsqueeze(0).repeat(2, 1)
            seg_entry = {
                "index": 1,
                "stem": "seg_001",
                "frames": num_frames,
                "context_frames": 0,
                "played": num_frames,
                "video": {
                    "file": mp4_name,
                    "fps": fps,
                    "width": width,
                    "height": height,
                    "frames": num_frames,
                    "color_space": "bt709",
                    "codec": "H.264",
                },
                "audio_sample_rate": sr,
                "created": "2026-12-29T00:00:00",
                "timeline": {"box": "b1"},
            }
            store_mod.save_segment(
                folder,
                seg_entry,
                torch.zeros(1, 1, 1, 1, 1),
                torch.zeros(1, 1, 1, 1),
                waveform,
            )
            manifest = {"segments": [seg_entry], "stacks": [], "patches": [], "layers": []}
            parsed = timeline.parse(json.dumps({
                "version": 1,
                "requires": ["clip-edits-1"],
                "boxes": [{
                    "id": "b1",
                    "frames": num_frames,
                    "exact": True,
                    "speed": 2.0,
                    "reverse": True,
                    "prompt": "Fast reversed",
                    "seed": 7,
                }],
            }))

            view, _ = stacks_mod.substitute(folder, parsed, manifest, 1)
            out_entry = view["segments"][0]
            self.assertEqual(out_entry["frames"], 12)
            self.assertEqual(out_entry["played"], 12)
            stack_mp4 = os.path.join(folder, out_entry["video"]["file"])
            self.assertTrue(os.path.isfile(stack_mp4))

            decoded_means = []
            with av.open(stack_mp4) as container:
                for frame in container.decode(video=0):
                    decoded_means.append(float(frame.to_ndarray(format="rgb24").mean()))
            self.assertEqual(len(decoded_means), 12)
            # Reversed: opening frame must be significantly brighter than closing frame
            self.assertGreater(decoded_means[0] - decoded_means[-1], 100.0)

            out_audio = store_mod.load_waveform(folder, out_entry)
            self.assertIsNotNone(out_audio)
            expected_samples = int(round((12 / float(fps)) * sr))
            self.assertLessEqual(abs(int(out_audio.shape[-1]) - expected_samples), sr // fps)

    def test_locked_audio_windows_nle_and_subtitles_parity_for_speed_and_trimmed_reverse(self):
        from h3_continuity import audio_windows, subtitles

        doc = {
            "version": 1,
            "requires": ["clip-edits-1", "box-audio-windows-1"],
            "boxes": [
                {"id": "b_slow", "frames": 96, "exact": True, "cut": True, "trim_in": 24, "trim_out": 72, "speed": 0.5, "prompt": "Slow trim"},
                {"id": "b_fast", "frames": 96, "exact": True, "cut": True, "speed": 2.0, "prompt": "Fast 2x"},
                {"id": "b_rev", "frames": 96, "exact": True, "cut": True, "trim_in": 24, "reverse": True, "prompt": "Trim rev"},
            ],
            "audio_clips": [
                {
                    "slot": "audio1",
                    "file": {"type": "input", "subfolder": "", "filename": "line.wav"},
                    "start": 0.0,
                    "source_start": 0.0,
                    "duration": 12.0,
                    "in_full_video": True,
                    "box_windows": {
                        "version": 1,
                        "source": {"file": {"type": "input", "subfolder": "", "filename": "line.wav"}},
                        "placement": {"start": 0.0, "source_start": 0.0, "duration": 12.0},
                        "by_box": {
                            "b_slow": {"offset": 0.0, "source_start": 0.0, "duration": 4.0},
                            "b_fast": {"offset": 0.0, "source_start": 4.0, "duration": 4.0},
                            "b_rev": {"offset": 0.0, "source_start": 8.0, "duration": 4.0},
                        },
                    },
                }
            ],
            "timed_text": {
                "version": 1,
                "source_name": "line.srt",
                "source_sha256": "0" * 64,
                "enabled": True,
                "sync_audio": True,
                "audio_slot": "audio1",
                "start": 0.0,
                "source_start": 0.0,
                "duration": 12.0,
                "direction": "",
                "cues": [
                    {"id": "c_slow", "start": 1.5, "end": 2.5, "text": "Slow mid"},
                    {"id": "c_fast_late", "start": 6.0, "end": 8.0, "text": "Fast late"},
                    {"id": "c_rev_head", "start": 8.0, "end": 8.8, "text": "Trimmed head"},
                    {"id": "c_rev_early", "start": 9.0, "end": 10.0, "text": "Rev early"},
                    {"id": "c_rev_late", "start": 11.0, "end": 12.0, "text": "Rev late"},
                ],
            },
        }
        parsed = timeline.parse(json.dumps(doc))
        spans = timeline.audio_box_spans(parsed)
        resolved = audio_windows.resolve(parsed.audio_clips[0], spans)
        parts = [
            {"frames": 96, "coverage": [{"box": "b_slow", "first": 0, "frames": 96, "speed": 0.5, "reverse": False, "source_start": 24, "source_end": 72, "visible_frames": 96}], "inserted": False},
            {"frames": 48, "coverage": [{"box": "b_fast", "first": 0, "frames": 48, "speed": 2.0, "reverse": False, "source_start": 0, "source_end": 96, "visible_frames": 48}], "inserted": False},
            {"frames": 72, "coverage": [{"box": "b_rev", "first": 0, "frames": 72, "speed": 1.0, "reverse": True, "source_start": 24, "source_end": 96, "visible_frames": 72}], "inserted": False},
        ]
        out_wins = audio_windows.on_output(parsed.audio_clips[0], resolved, parts)
        self.assertEqual(out_wins, [
            {"box": "b_slow", "offset": 1.0, "start": 0.0, "source_start": 1.0, "duration": 4.0, "source_duration": 2.0, "speed": 0.5},
            {"box": "b_fast", "offset": 0.0, "start": 4.0, "source_start": 4.0, "duration": 2.0, "source_duration": 4.0, "speed": 2.0},
            {"box": "b_rev", "offset": 1.0, "start": 6.0, "source_start": 9.0, "duration": 3.0, "reverse": True},
        ])

        sub_cues = [(c["id"], round(c["start_ms"] / 1000.0, 3), round(c["end_ms"] / 1000.0, 3)) for c in subtitles.collect_cues(parsed, source="timed_text")]
        projector = nle_interchange._BridgeProjector([])
        nle_cues = [
            (c["id"], round(c["start_sec"], 3), round(c["end_sec"], 3))
            for c in nle_interchange._collect_subtitle_cues(parsed, projector, coverage_parts=parts)
        ]
        expected = [
            ("c_slow", 1.0, 3.0),
            ("c_fast_late", 5.0, 6.0),
            ("c_rev_late", 6.0, 7.0),
            ("c_rev_early", 8.0, 9.0),
        ]
        self.assertEqual(sub_cues, expected)
        self.assertEqual(nle_cues, expected)

    @unittest.skipUnless(_HAS_AV_AND_NUMPY and _has_spec("torch"), "requires av, numpy, and torch")
    def test_audio_tracks_samples_retimes_speed_and_trimmed_reversed_windows(self):
        import torch

        audio_tracks_mod = importlib.import_module("h3_continuity.audio_tracks")
        sr = 24000
        # 4.0s linear ramp from 0.0 to 1.0 so we can verify speed duration and reversed slice [1.0s, 4.0s)
        total_samples = 4 * sr
        ramp = torch.linspace(0.0, 1.0, total_samples, dtype=torch.float32).unsqueeze(0)
        source = {"waveform": ramp, "sample_rate": sr}

        # 1) 2.0x speed window: 4.0s source compressed to 2.0s output
        fast_win = [{"box": "b1", "offset": 0.0, "start": 0.0, "source_start": 0.0, "duration": 2.0, "source_duration": 4.0, "speed": 2.0}]
        fast_chunk = audio_tracks_mod.samples(source, fast_win, 0, 2 * sr)
        self.assertEqual(tuple(fast_chunk.shape), (1, 2 * sr))
        # Ramp energy increases from start to end of the 2.0s output
        self.assertGreater(float(fast_chunk[0, -sr // 4:].mean()), float(fast_chunk[0, :sr // 4].mean()) + 0.3)

        # 2) Trimmed reversed window [1.0s, 4.0s) -> 3.0s reversed output, excluding [0.0s, 1.0s) head
        rev_win = [{"box": "b2", "offset": 1.0, "start": 0.0, "source_start": 1.0, "duration": 3.0, "reverse": True}]
        rev_chunk = audio_tracks_mod.samples(source, rev_win, 0, 3 * sr)
        self.assertEqual(tuple(rev_chunk.shape), (1, 3 * sr))
        # Reversed [0.25..1.0] ramp starts near 1.0 and ends near 0.25 (never drops near 0.0 from trimmed-out head)
        self.assertGreater(float(rev_chunk[0, :sr // 10].mean()), 0.9)
        self.assertGreater(float(rev_chunk[0, -sr // 10:].mean()), 0.2)
        self.assertLess(float(rev_chunk[0, -sr // 10:].mean()), 0.35)

        # 3) Placement clock + mid-window chunk slicing [0.5s, 1.5s) on a 2.0x window [0.0s, 2.0s)
        placement = {"start": 0.0, "source_start": 0.0, "duration": 4.0}
        mid_chunk = audio_tracks_mod.samples(source, fast_win, sr // 2, (3 * sr) // 2, placement=placement)
        self.assertEqual(tuple(mid_chunk.shape), (1, sr))
        # Slice [0.5s, 1.5s) of 2.0x [0..1] ramp spans source [1.0s, 3.0s) -> values ~[0.25..0.75]
        self.assertGreater(float(mid_chunk[0, :sr // 10].mean()), 0.2)
        self.assertLess(float(mid_chunk[0, :sr // 10].mean()), 0.4)
        self.assertGreater(float(mid_chunk[0, -sr // 10:].mean()), 0.65)
        self.assertLess(float(mid_chunk[0, -sr // 10:].mean()), 0.85)

        # 4) 0.25x and 4.0x bounds + defensive clamping of out-of-range speeds (0.1 -> 0.25, 8.0 -> 4.0)
        slow_win = [{"box": "b_slow", "offset": 0.0, "start": 0.0, "source_start": 0.0, "duration": 4.0, "source_duration": 1.0, "speed": 0.25}]
        slow_chunk = audio_tracks_mod.samples(source, slow_win, 0, 4 * sr)
        self.assertEqual(tuple(slow_chunk.shape), (1, 4 * sr))

        ultra_fast_win = [{"box": "b_fast4", "offset": 0.0, "start": 0.0, "source_start": 0.0, "duration": 1.0, "source_duration": 4.0, "speed": 4.0}]
        ultra_fast_chunk = audio_tracks_mod.samples(source, ultra_fast_win, 0, sr)
        self.assertEqual(tuple(ultra_fast_chunk.shape), (1, sr))

        clamped_low = [{"box": "b_lo", "offset": 0.0, "start": 0.0, "source_start": 0.0, "duration": 2.0, "source_duration": 0.5, "speed": 0.1}]
        clamped_hi = [{"box": "b_hi", "offset": 0.0, "start": 0.0, "source_start": 0.0, "duration": 1.0, "source_duration": 4.0, "speed": 8.0}]
        self.assertEqual(tuple(audio_tracks_mod.samples(source, clamped_low, 0, 2 * sr).shape), (1, 2 * sr))
        self.assertEqual(tuple(audio_tracks_mod.samples(source, clamped_hi, 0, sr).shape), (1, sr))

        # 5) _unsliced_clip_span(is_full_output=False) and _render_clip_windows on 2.0x locked clip with volume_keyframes + fade_out_sec
        clip = {
            "slot": "audio1",
            "start": 0.0,
            "source_start": 0.0,
            "duration": 4.0,
            "fade_out_sec": 0.5,
            "volume_keyframes": [
                {"t_sec": 0.0, "gain_db": 0.0},
                {"t_sec": 2.0, "gain_db": -12.0},
                {"t_sec": 4.0, "gain_db": -12.0},
            ],
        }
        resolved = [{"box": "b1", "offset": 0.0, "start": 0.0, "source_start": 0.0, "duration": 4.0}]
        span_start, span_end = audio_tracks_mod._unsliced_clip_span(clip, resolved, fast_win, is_full_output=False)
        self.assertAlmostEqual(span_start, 0.0, places=6)
        self.assertAlmostEqual(span_end, 2.0, places=6)

        ones = torch.ones((1, 4 * sr), dtype=torch.float32)
        target = torch.zeros((1, 2 * sr), dtype=torch.float32)
        audio_tracks_mod._render_clip_windows(ones, sr, clip, fast_win, 0, 2 * sr, span_start, span_end, target)
        # At t=1.0s output (= 2.0s source at 2.0x), volume_keyframes reaches -12dB (~0.251 linear) before fade_out starts at 1.5s
        self.assertAlmostEqual(float(target[0, sr]), 10 ** (-12.0 / 20.0), places=2)
        # Fade out over [1.5s, 2.0s] ramps down toward 0 at the end of the 2.0s output clip
        self.assertLess(float(target[0, -1]), 0.01)

    def test_delivery_apply_clip_mix_envelope_scales_keyframes_by_speed(self):
        """delivery.apply_clip_mix_envelope scales volume_keyframes local time by speed on forward and reversed windows."""
        delivery = importlib.import_module("h3_continuity.delivery")
        sr = 100
        # 2.0s output window at 2.0x speed -> spans [0.0s, 4.0s] clip-local time
        ones = [[1.0] * (2 * sr)]
        kfs = [
            {"t_sec": 0.0, "gain_db": 0.0},
            {"t_sec": 3.0, "gain_db": -12.0},
            {"t_sec": 4.0, "gain_db": -12.0},
        ]
        out_fwd = delivery.apply_clip_mix_envelope(
            ones,
            sr,
            window_start_sec=0.0,
            clip_start_sec=0.0,
            clip_end_sec=2.0,
            volume_keyframes=kfs,
            source_offset_sec=0.0,
            reverse=False,
            keyframe_duration_sec=4.0,
            speed=2.0,
        )
        expected_db12 = 10.0 ** (-12.0 / 20.0)
        # Output t=1.5s -> local_t=3.0s -> -12dB
        self.assertAlmostEqual(out_fwd[0][int(1.5 * sr)], expected_db12, places=3)
        # Output t=0.0s -> local_t=0.0s -> 0dB
        self.assertAlmostEqual(out_fwd[0][0], 1.0, places=3)

        # Reversed 2.0x: output t=0.5s -> local_t = (2.0 - 0.5) * 2.0 = 3.0s -> -12dB
        out_rev = delivery.apply_clip_mix_envelope(
            ones,
            sr,
            window_start_sec=0.0,
            clip_start_sec=0.0,
            clip_end_sec=2.0,
            volume_keyframes=kfs,
            source_offset_sec=0.0,
            reverse=True,
            keyframe_duration_sec=4.0,
            speed=2.0,
        )
        self.assertAlmostEqual(out_rev[0][int(0.5 * sr)], expected_db12, places=3)
        self.assertAlmostEqual(out_rev[0][int(1.99 * sr)], 1.0, places=1)

    def test_audio_windows_on_output_speed_bounds_025x_and_4x(self):
        """audio_windows.on_output projects exact duration and source_duration at 0.25x and 4.0x bounds."""
        audio_windows = importlib.import_module("h3_continuity.audio_windows")
        clip = {
            "slot": "audio1",
            "start": 0.0,
            "source_start": 0.0,
            "duration": 8.0,
            "box_windows": {
                "version": 1,
                "source": {"file": {"filename": "a.wav", "subfolder": "", "type": "input"}},
                "placement": {"start": 0.0, "source_start": 0.0, "duration": 8.0},
                "by_box": {
                    "b_slow": {"offset": 0.0, "source_start": 0.0, "duration": 4.0},
                    "b_fast": {"offset": 0.0, "source_start": 4.0, "duration": 4.0},
                },
            },
        }
        resolved = [
            {"box": "b_slow", "offset": 0.0, "start": 0.0, "source_start": 0.0, "duration": 4.0},
            {"box": "b_fast", "offset": 0.0, "start": 16.0, "source_start": 4.0, "duration": 4.0},
        ]
        parts = [
            {"frames": 384, "coverage": [{"box": "b_slow", "first": 0, "frames": 384, "speed": 0.25, "reverse": False, "source_start": 0, "source_end": 96, "visible_frames": 384}], "inserted": False},
            {"frames": 24, "coverage": [{"box": "b_fast", "first": 0, "frames": 24, "speed": 4.0, "reverse": False, "source_start": 0, "source_end": 96, "visible_frames": 24}], "inserted": False},
        ]
        out_wins = audio_windows.on_output(clip, resolved, parts)
        self.assertEqual(out_wins, [
            {"box": "b_slow", "offset": 0.0, "start": 0.0, "source_start": 0.0, "duration": 16.0, "source_duration": 4.0, "speed": 0.25},
            {"box": "b_fast", "offset": 0.0, "start": 16.0, "source_start": 4.0, "duration": 1.0, "source_duration": 4.0, "speed": 4.0},
        ])


if __name__ == "__main__":
    unittest.main()
