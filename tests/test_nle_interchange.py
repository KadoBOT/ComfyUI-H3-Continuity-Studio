"""Unit tests for native FCPXML 1.11 and CMX 3600 EDL interchange export, Timeline API, and artifacts."""

import importlib.util
import json
import os
import sys
import tempfile
import types
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from types import SimpleNamespace

REPO_ROOT = Path(__file__).resolve().parents[1]


def _load_module(name, rel_path):
    existing = sys.modules.get(name)
    if existing is not None:
        mod = existing
    else:
        spec = importlib.util.spec_from_file_location(name, REPO_ROOT / rel_path)
        mod = importlib.util.module_from_spec(spec)
        sys.modules[name] = mod
        spec.loader.exec_module(mod)
    if name.startswith("h3_continuity.") and "h3_continuity" in sys.modules:
        setattr(sys.modules["h3_continuity"], name.split(".", 1)[1], mod)
    return mod


if "h3_continuity" not in sys.modules:
    pkg = types.ModuleType("h3_continuity")
    pkg.__path__ = [str(REPO_ROOT / "h3_continuity")]
    sys.modules["h3_continuity"] = pkg

atomic_io = _load_module("h3_continuity.atomic_io", "h3_continuity/atomic_io.py")
timing = _load_module("h3_continuity.timing", "h3_continuity/timing.py")
tracks = _load_module("h3_continuity.tracks", "h3_continuity/tracks.py")
audio_windows = _load_module("h3_continuity.audio_windows", "h3_continuity/audio_windows.py")
cut_transitions = _load_module("h3_continuity.cut_transitions", "h3_continuity/cut_transitions.py")
nle_interchange = _load_module("h3_continuity.nle_interchange", "h3_continuity/nle_interchange.py")
delivery = _load_module("h3_continuity.delivery", "h3_continuity/delivery.py")
# Load pure-Python timeline rules for real rules.audio_box_spans() tests (stubbing store only if numpy/store is unavailable)
if "h3_continuity.store" not in sys.modules:
    try:
        import importlib as _importlib
        _importlib.import_module("h3_continuity.store")
    except Exception:
        _stub_store = types.ModuleType("h3_continuity.store")
        _stub_store.box_of = lambda entry: ((entry.get("timeline") or {}).get("box") if isinstance(entry, dict) else None)
        sys.modules["h3_continuity.store"] = _stub_store
for _mod_name, _rel_path in (
    ("h3_continuity.timed_text", "h3_continuity/timed_text.py"),
    ("h3_continuity.layers", "h3_continuity/layers.py"),
    ("h3_continuity.patches", "h3_continuity/patches.py"),
    ("h3_continuity.prompt_spec", "h3_continuity/prompt_spec.py"),
    ("h3_continuity.scene_maps", "h3_continuity/scene_maps.py"),
    ("h3_continuity.timeline", "h3_continuity/timeline.py"),
):
    if _mod_name not in sys.modules:
        _load_module(_mod_name, _rel_path)
rules = sys.modules["h3_continuity.timeline"]


def _touch_media(folder: Path, filename: str) -> str:
    p = folder / filename
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(b"\x00\x00\x00\x18ftypmp42")
    return filename


def _single_track_fixture(tmp: Path):
    f1 = _touch_media(tmp, "seg_001.mp4")
    f2 = _touch_media(tmp, "seg_002.mp4")
    f3 = _touch_media(tmp, "seg_003.mp4")
    fb = _touch_media(tmp, "bridge_b3.mp4")
    parsed = SimpleNamespace(
        boxes=[
            SimpleNamespace(id="b1", frames=48, cut=True),
            SimpleNamespace(id="b2", frames=60, cut=True),
            SimpleNamespace(id="b3", frames=48, cut=True),
        ],
        tracks=None,
        placements={},
        all_bridges=[
            {"before": "b3", "mode": "insert", "frames": 24, "bypass": False},
        ],
        bridges=[
            {"before": "b3", "mode": "insert", "frames": 24, "bypass": False},
        ],
        overlap_switches=[],
        cut_transitions=[
            {
                "before": "b2",
                "type": "cross_dissolve",
                "frames": 12,
                "audio_offset": -6,
                "audio_crossfade": 4,
            }
        ],
        trim_in=[6, 12, 0],
        trim_out=[42, 48, None],
        audio_clips=[],
    )
    manifest = {
        "segments": [
            {
                "timeline": {"box": "b1"},
                "frames": 48,
                "context_frames": 0,
                "video": {"file": f1, "fps": 24, "width": 1280, "height": 720},
                "audio_sample_rate": 48000,
            },
            {
                "timeline": {"box": "b2"},
                "frames": 60,
                "context_frames": 0,
                "video": {"file": f2, "fps": 24, "width": 1280, "height": 720},
                "audio_sample_rate": 48000,
            },
            {
                "timeline": {"box": "b3"},
                "frames": 48,
                "context_frames": 0,
                "video": {"file": f3, "fps": 24, "width": 1280, "height": 720},
                "audio_sample_rate": 48000,
            },
        ],
        "bridges": [
            {
                "box": "b3",
                "frames": 24,
                "context_frames": 0,
                "video": {"file": fb, "fps": 24, "width": 1280, "height": 720},
                "audio_sample_rate": 48000,
            }
        ],
    }
    return parsed, manifest


def _multitrack_fixture(tmp: Path):
    f1 = _touch_media(tmp, "v1_c1.mp4")
    f2 = _touch_media(tmp, "v1_c2.mp4")
    f3 = _touch_media(tmp, "v2_overlay.mp4")
    audio_f = _touch_media(tmp, "score.wav")
    parsed = SimpleNamespace(
        boxes=[
            SimpleNamespace(id="c1", frames=48, cut=True),
            SimpleNamespace(id="c2", frames=48, cut=True),
            SimpleNamespace(id="c3", frames=24, cut=True),
        ],
        tracks=[
            {"id": "t_v1", "type": "video", "name": "Video 1"},
            {"id": "t_v2", "type": "video", "name": "Video 2"},
            {"id": "t_a1", "type": "audio", "name": "Audio 1"},
        ],
        placements={
            "c1": {"id": "c1", "track": "t_v1", "start": 0, "end": 48},
            "c2": {"id": "c2", "track": "t_v1", "start": 48, "end": 96},
            "c3": {"id": "c3", "track": "t_v2", "start": 36, "end": 60},
        },
        all_bridges=[],
        bridges=[],
        overlap_switches=[
            {"id": "sw1", "from": "c1", "to": "c3", "at": 42, "fade": 6, "sound": "screen"},
        ],
        cut_transitions=[
            {
                "before": "c2",
                "type": "wipe",
                "direction": "right",
                "frames": 12,
                "audio_offset": 8,
                "audio_crossfade": 0,
            }
        ],
        trim_in=[0, 0, 4],
        trim_out=[None, None, None],
        audio_clips=[],
    )
    manifest = {
        "segments": [
            {"timeline": {"box": "c1"}, "frames": 48, "video": {"file": f1, "fps": 24, "width": 1920, "height": 1080}, "audio_sample_rate": 48000},
            {"timeline": {"box": "c2"}, "frames": 48, "video": {"file": f2, "fps": 24, "width": 1920, "height": 1080}, "audio_sample_rate": 48000},
            {"timeline": {"box": "c3"}, "frames": 36, "video": {"file": f3, "fps": 24, "width": 1920, "height": 1080}, "audio_sample_rate": 48000},
        ],
        "bridges": [],
    }
    soundtrack_clips = [
        {"slot": "audio1", "path": str(tmp / audio_f), "start": 0.0, "source_start": 0.5, "duration": 4.0, "role": "music"}
    ]
    return parsed, manifest, soundtrack_clips


class FCPXMLInterchangeTests(unittest.TestCase):
    def test_rational_timing_helpers(self):
        self.assertEqual(nle_interchange.frame_duration_str(24), "100/2400s")
        self.assertEqual(nle_interchange.frame_duration_str(48), "100/4800s")
        self.assertEqual(nle_interchange.frame_duration_str(23.976), "1001/24000s")
        self.assertEqual(nle_interchange.rational_time(0, 24), "0s")
        self.assertEqual(nle_interchange.rational_time(1, 24), "100/2400s")
        self.assertEqual(nle_interchange.rational_time(48, 24), "4800/2400s")

    def test_single_track_fcpxml_structure_trims_bridges_transitions_and_jl_audio(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            parsed, manifest = _single_track_fixture(tmp)
            xml_text, stats = nle_interchange.build_fcpxml(str(tmp), "single_demo", parsed, manifest)
            self.assertIn('<!DOCTYPE fcpxml>', xml_text)

            root = ET.fromstring(xml_text.split("<!DOCTYPE fcpxml>\n", 1)[1])
            self.assertEqual(root.tag, "fcpxml")
            self.assertEqual(root.attrib["version"], "1.11")

            fmt = root.find("./resources/format")
            self.assertIsNotNone(fmt)
            self.assertEqual(fmt.attrib["frameDuration"], "100/2400s")
            self.assertEqual(fmt.attrib["width"], "1280")
            self.assertEqual(fmt.attrib["height"], "720")

            assets = root.findall("./resources/asset")
            self.assertEqual(len(assets), 4)  # 3 clips + 1 bridge
            for asset in assets:
                rep = asset.find("media-rep")
                self.assertIsNotNone(rep)
                self.assertTrue(rep.attrib["src"].startswith("file://"))

            spine = root.find("./library/event/project/sequence/spine")
            self.assertIsNotNone(spine)
            children = list(spine)
            # Clip b1 (36f), transition (12f), Clip b2 (36f), Bridge b3 (24f), Clip b3 (48f)
            self.assertEqual([c.tag for c in children], ["asset-clip", "transition", "asset-clip", "asset-clip", "asset-clip"])

            c1, tr, c2, br, c3 = children
            # Trims: b1 trim_in=6, visible=36; b2 trim_in=12, visible=36
            self.assertEqual(c1.attrib["start"], "600/2400s")
            self.assertEqual(c1.attrib["duration"], "3600/2400s")
            self.assertEqual(c1.attrib["offset"], "0s")

            # Transition at cut (36 - 6 = 30f), duration 12f
            self.assertEqual(tr.attrib["name"], "Cross Dissolve")
            self.assertEqual(tr.attrib["offset"], "3000/2400s")
            self.assertEqual(tr.attrib["duration"], "1200/2400s")

            # J-cut audio_offset = -6 on b2: c1 audioDuration shortens by 6f (30f), c2 audioStart shifts -6f (6f) & audioDuration increases by 6f (42f)
            self.assertEqual(c1.attrib["audioStart"], "600/2400s")
            self.assertEqual(c1.attrib["audioDuration"], "3000/2400s")
            self.assertEqual(c2.attrib["start"], "1200/2400s")
            self.assertEqual(c2.attrib["audioStart"], "600/2400s")
            self.assertEqual(c2.attrib["audioDuration"], "4200/2400s")
            self.assertEqual(c2.find("note").text, "audio_crossfade=4f")

            # Inserted bridge before b3 at offset 72f, duration 24f
            self.assertEqual(br.attrib["offset"], "7200/2400s")
            self.assertEqual(br.attrib["duration"], "2400/2400s")
            self.assertEqual(c3.attrib["offset"], "9600/2400s")
            self.assertEqual(c3.attrib["duration"], "4800/2400s")

            self.assertEqual(stats["clips"], 4)
            self.assertEqual(stats["transitions"], 1)
            self.assertEqual(stats["duration_frames"], 144)

    def test_multitrack_fcpxml_lanes_switches_transitions_and_soundtrack(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            parsed, manifest, soundtrack_clips = _multitrack_fixture(tmp)
            xml_text, stats = nle_interchange.build_fcpxml(
                str(tmp), "multi_demo", parsed, manifest, soundtrack_clips=soundtrack_clips
            )
            root = ET.fromstring(xml_text.split("<!DOCTYPE fcpxml>\n", 1)[1])
            spine = root.find("./library/event/project/sequence/spine")
            spine_children = list(spine)
            # Spine: c1 (0..48), wipe transition (12f), c2 (48..96)
            self.assertEqual([c.tag for c in spine_children], ["asset-clip", "transition", "asset-clip"])

            c1, wipe_tr, c2 = spine_children
            self.assertEqual(wipe_tr.attrib["name"], "Wipe")
            direction_param = wipe_tr.find("./filter-video/param[@name='Direction']")
            self.assertIsNotNone(direction_param)
            self.assertEqual(direction_param.attrib["value"], "right")

            # L-cut audio_offset = +8 on c2 -> c1 audioDuration extends to 56f, c2 audioStart shifts to 8f and audioDuration to 40f
            self.assertEqual(c1.attrib["audioDuration"], "5600/2400s")
            self.assertEqual(c2.attrib["audioStart"], "800/2400s")
            self.assertEqual(c2.attrib["audioDuration"], "4000/2400s")

            # Connected clips anchored to c1: video track 2 (lane="1") and soundtrack audio (lane="-1")
            connected = c1.findall("asset-clip")
            lanes = {el.attrib["lane"]: el for el in connected}
            self.assertIn("1", lanes)
            self.assertIn("-1", lanes)

            v2_clip = lanes["1"]
            self.assertEqual(v2_clip.attrib["offset"], "3600/2400s")
            self.assertEqual(v2_clip.attrib["start"], "400/2400s")  # trim_in=4
            self.assertEqual(v2_clip.attrib["duration"], "2400/2400s")
            # Overlap switch marker & opacity keyframes
            marker = v2_clip.find("marker")
            self.assertIsNotNone(marker)
            self.assertIn("c1 -> c3", marker.attrib["value"])
            kfs = v2_clip.findall("./adjust-blend/param[@name='Opacity']/keyframeAnimation/keyframe")
            self.assertEqual(len(kfs), 2)

            aud_clip = lanes["-1"]
            self.assertEqual(aud_clip.attrib["audioRole"], "music")
            self.assertNotIn("role", aud_clip.attrib)
            self.assertEqual(aud_clip.attrib["start"], "1200/2400s")  # 0.5s at 24fps = 12f
            self.assertEqual(aud_clip.attrib["duration"], "9600/2400s")  # 4.0s at 24fps = 96f

            self.assertEqual(stats["tracks"], 2)
            self.assertEqual(stats["audio_clips"], 1)

    def test_missing_or_escaping_media_rejected_before_writing(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            parsed, manifest = _single_track_fixture(tmp)
            os.remove(tmp / "seg_002.mp4")
            with self.assertRaisesRegex(ValueError, "missing media file.*b2"):
                nle_interchange.export_interchange(str(tmp), "demo", parsed, manifest, fmt="fcpxml")
            self.assertFalse((tmp / "demo_timeline.fcpxml").exists())

            # Path traversal rejected
            manifest["segments"][1]["video"]["file"] = "../../etc/passwd"
            with self.assertRaisesRegex(ValueError, "escapes the sequence folder"):
                nle_interchange.export_interchange(str(tmp), "demo", parsed, manifest, fmt="edl")
            self.assertFalse((tmp / "demo_timeline.edl").exists())

    def test_absolute_path_containment_enforced_for_clips_bridges_stems_only_soundtrack_external(self):
        with tempfile.TemporaryDirectory() as td, tempfile.TemporaryDirectory() as external_td:
            tmp = Path(td)
            ext_dir = Path(external_td)
            ext_video = ext_dir / "outside.mp4"
            ext_video.write_bytes(b"\x00\x00\x00\x18ftypmp42")
            ext_audio = ext_dir / "external_score.wav"
            ext_audio.write_bytes(b"RIFF\x00\x00\x00\x00WAVE")

            # External absolute clip video is rejected
            parsed, manifest = _single_track_fixture(tmp)
            manifest["segments"][0]["video"]["file"] = str(ext_video)
            with self.assertRaisesRegex(ValueError, "escapes the sequence folder"):
                nle_interchange.build_fcpxml(str(tmp), "demo", parsed, manifest)

            # External absolute bridge video is rejected
            parsed, manifest = _single_track_fixture(tmp)
            manifest["bridges"][0]["video"]["file"] = str(ext_video)
            with self.assertRaisesRegex(ValueError, "escapes the sequence folder"):
                nle_interchange.build_fcpxml(str(tmp), "demo", parsed, manifest)

            # External absolute stem path is rejected
            parsed, manifest = _single_track_fixture(tmp)
            with self.assertRaisesRegex(ValueError, "escapes the sequence folder"):
                nle_interchange.build_fcpxml(
                    str(tmp), "demo", parsed, manifest,
                    stems=[{"role": "generated", "path": str(ext_audio)}],
                )

            # External absolute soundtrack path IS allowed
            xml_text, stats = nle_interchange.build_fcpxml(
                str(tmp), "demo", parsed, manifest,
                soundtrack_clips=[{"slot": "audio1", "path": str(ext_audio), "start": 0.0, "duration": 2.0}],
            )
            self.assertEqual(stats["audio_clips"], 1)
            self.assertIn("external_score.wav", xml_text)

            # Relative traversal soundtrack path is still rejected
            with self.assertRaisesRegex(ValueError, "escapes the sequence folder"):
                nle_interchange.build_fcpxml(
                    str(tmp), "demo", parsed, manifest,
                    soundtrack_clips=[{"slot": "audio1", "path": "../outside.wav", "start": 0.0, "duration": 2.0}],
                )

    def test_single_track_edit_and_replace_bridges_trim_neighbors_zero_time(self):
        for mode in ("edit", "replace"):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as td:
                tmp = Path(td)
                f1 = _touch_media(tmp, "seg_001.mp4")
                f2 = _touch_media(tmp, "seg_002.mp4")
                fb = _touch_media(tmp, f"bridge_{mode}.mp4")
                parsed = SimpleNamespace(
                    boxes=[
                        SimpleNamespace(id="b1", frames=48, cut=True),
                        SimpleNamespace(id="b2", frames=48, cut=True),
                    ],
                    tracks=None,
                    placements={},
                    all_bridges=[
                        {"before": "b2", "mode": mode, "left": 6, "right": 8, "bypass": False},
                    ],
                    bridges=[],
                    overlap_switches=[],
                    cut_transitions=[],
                    trim_in=[0, 4],
                    trim_out=[None, None],
                    audio_clips=[],
                )
                manifest = {
                    "segments": [
                        {"timeline": {"box": "b1"}, "frames": 48, "video": {"file": f1, "fps": 24, "width": 1280, "height": 720}},
                        {"timeline": {"box": "b2"}, "frames": 52, "video": {"file": f2, "fps": 24, "width": 1280, "height": 720}},
                    ],
                    "bridges": [
                        {"box": "b2", "frames": 14, "video": {"file": fb, "fps": 24, "width": 1280, "height": 720}},
                    ],
                }
                xml_text, stats = nle_interchange.build_fcpxml(str(tmp), "zero_time_single", parsed, manifest)
                root = ET.fromstring(xml_text.split("<!DOCTYPE fcpxml>\n", 1)[1])
                spine = root.find("./library/event/project/sequence/spine")
                clips = list(spine)
                self.assertEqual([c.tag for c in clips], ["asset-clip", "asset-clip", "asset-clip"])
                c1, br, c2 = clips
                # b1 trimmed by left=6: 0..42 (dur 42)
                self.assertEqual(c1.attrib["offset"], "0s")
                self.assertEqual(c1.attrib["duration"], "4200/2400s")
                # bridge: 42..56 (dur 14 = 6 + 8)
                self.assertEqual(br.attrib["name"], "Bridge -> b2")
                self.assertEqual(br.attrib["offset"], "4200/2400s")
                self.assertEqual(br.attrib["duration"], "1400/2400s")
                # b2 trimmed by right=8: start = trim_in(4) + 8 = 12, dur = (48-4) - 8 = 36, offset = 56
                self.assertEqual(c2.attrib["offset"], "5600/2400s")
                self.assertEqual(c2.attrib["start"], "1200/2400s")
                self.assertEqual(c2.attrib["duration"], "3600/2400s")
                # Total duration preserved (48 + 44 = 92 = 42 + 14 + 36)
                self.assertEqual(stats["duration_frames"], 92)
                self.assertEqual(stats["clips"], 3)

                # EDL also emits all 3 events with matching record timecodes
                edl_text, edl_stats = nle_interchange.build_edl(str(tmp), "zero_time_single", parsed, manifest)
                self.assertEqual(edl_stats["clips"], 3)
                self.assertEqual(edl_stats["duration_frames"], 92)
                self.assertIn("* FROM CLIP NAME: Bridge -> b2", edl_text)

    def test_multitrack_edit_and_replace_bridges_trim_neighbors_zero_time(self):
        for mode in ("edit", "replace"):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as td:
                tmp = Path(td)
                f1 = _touch_media(tmp, "v1_c1.mp4")
                f2 = _touch_media(tmp, "v1_c2.mp4")
                fb = _touch_media(tmp, f"mt_bridge_{mode}.mp4")
                parsed = SimpleNamespace(
                    boxes=[
                        SimpleNamespace(id="c1", frames=48, cut=True),
                        SimpleNamespace(id="c2", frames=48, cut=True),
                    ],
                    tracks=[
                        {"id": "t_v1", "type": "video", "name": "Video 1"},
                    ],
                    placements={
                        "c1": {"id": "c1", "track": "t_v1", "start": 0, "end": 48},
                        "c2": {"id": "c2", "track": "t_v1", "start": 48, "end": 96},
                    },
                    all_bridges=[
                        {"before": "c2", "mode": mode, "left": 6, "right": 6, "bypass": False},
                    ],
                    bridges=[],
                    overlap_switches=[],
                    cut_transitions=[],
                    trim_in=[0, 2],
                    trim_out=[None, None],
                    audio_clips=[],
                )
                manifest = {
                    "segments": [
                        {"timeline": {"box": "c1"}, "frames": 48, "video": {"file": f1, "fps": 24, "width": 1920, "height": 1080}},
                        {"timeline": {"box": "c2"}, "frames": 50, "video": {"file": f2, "fps": 24, "width": 1920, "height": 1080}},
                    ],
                    "bridges": [
                        {"box": "c2", "frames": 12, "video": {"file": fb, "fps": 24, "width": 1920, "height": 1080}},
                    ],
                }
                xml_text, stats = nle_interchange.build_fcpxml(str(tmp), "zero_time_mt", parsed, manifest)
                root = ET.fromstring(xml_text.split("<!DOCTYPE fcpxml>\n", 1)[1])
                spine = root.find("./library/event/project/sequence/spine")
                clips = list(spine)
                self.assertEqual([c.tag for c in clips], ["asset-clip", "asset-clip", "asset-clip"])
                c1, br, c2 = clips
                # c1: 0..42 (dur 42)
                self.assertEqual(c1.attrib["offset"], "0s")
                self.assertEqual(c1.attrib["duration"], "4200/2400s")
                # bridge: 42..54 (dur 12)
                self.assertEqual(br.attrib["name"], "Bridge -> c2")
                self.assertEqual(br.attrib["offset"], "4200/2400s")
                self.assertEqual(br.attrib["duration"], "1200/2400s")
                # c2: 54..96 (dur 42), source_start = trim_in(2) + right(6) = 8
                self.assertEqual(c2.attrib["offset"], "5400/2400s")
                self.assertEqual(c2.attrib["start"], "800/2400s")
                self.assertEqual(c2.attrib["duration"], "4200/2400s")
                # Zero-time preserved (total 96 frames) and no unused assets
                self.assertEqual(stats["duration_frames"], 96)
                self.assertEqual(stats["clips"], 3)
                assets = root.findall("./resources/asset")
                used_refs = {c.attrib["ref"] for c in clips}
                self.assertEqual({a.attrib["id"] for a in assets}, used_refs)

                edl_text, edl_stats = nle_interchange.build_edl(str(tmp), "zero_time_mt", parsed, manifest)
                self.assertEqual(edl_stats["clips"], 3)
                self.assertEqual(edl_stats["duration_frames"], 96)
                self.assertIn("* FROM CLIP NAME: Bridge -> c2", edl_text)


class CMX3600EDLTests(unittest.TestCase):
    def test_edl_timecodes_reels_cuts_dissolves_and_comments(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            parsed, manifest = _single_track_fixture(tmp)
            edl_text, stats = nle_interchange.build_edl(str(tmp), "single_demo", parsed, manifest)
            lines = edl_text.splitlines()
            self.assertEqual(lines[0], "TITLE: single_demo")
            self.assertEqual(lines[1], "FCM: NON-DROP FRAME")

            # Event 001: b1 cut, src 00:00:00:06 -> 00:00:01:18, rec 00:00:00:00 -> 00:00:01:12
            self.assertTrue(any("001  B1       V     C        00:00:00:06 00:00:01:18 00:00:00:00 00:00:01:12" in l for l in lines))
            # Event 002: b2 dissolve 012 frames (left=6 -> src_in 00:00:00:06, rec_in 00:00:01:06)
            self.assertTrue(any("002  B2       V     D    012 00:00:00:06 00:00:02:00 00:00:01:06 00:00:03:00" in l for l in lines))
            # Clip name & source file comment lines
            self.assertTrue(any("* FROM CLIP NAME: Clip 1 (b1)" in l for l in lines))
            self.assertTrue(any("* SOURCE FILE:" in l and "seg_001.mp4" in l for l in lines))
            self.assertTrue(any("* COMMENT: TRANSITION cross_dissolve 12f" in l for l in lines))

            self.assertEqual(stats["clips"], 4)
            self.assertEqual(stats["transitions"], 1)

    def test_edl_at_48fps_and_start_tc_offset(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            parsed, manifest = _single_track_fixture(tmp)
            # 1 hour at 48fps = 172800 frames -> 01:00:00:00
            edl_text, stats = nle_interchange.build_edl(
                str(tmp), "fps48_demo", parsed, manifest, output_fps=48, start_tc_frames=172800
            )
            self.assertEqual(stats["fps"], 48.0)
            self.assertIn("01:00:00:00", edl_text)
            # 12f at 24fps scales to 24f dissolve at 48fps
            self.assertIn("D    024", edl_text)

    def test_atomic_export_writes_files_without_temp_leftovers(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            parsed, manifest = _single_track_fixture(tmp)
            res_xml = nle_interchange.export_interchange(str(tmp), "atomic_demo", parsed, manifest, fmt="fcpxml")
            res_edl = nle_interchange.export_interchange(str(tmp), "atomic_demo", parsed, manifest, fmt="edl")
            self.assertTrue(os.path.isfile(res_xml["path"]))
            self.assertTrue(os.path.isfile(res_edl["path"]))
            leftovers = [f for f in os.listdir(tmp) if ".tmp" in f]
            self.assertEqual(leftovers, [])

    def test_fcpxml_and_edl_export_user_markers_with_notes_colors_and_clamping(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            parsed, manifest = _single_track_fixture(tmp)
            # Spine timeline spans: b1=[0,36) src_start=6, b2=[36,72) src_start=12, bridge=[72,96), b3=[96,144)
            parsed.markers = [
                {"id": "m0", "frame": 0, "label": "Start beat", "color": "#4EA1F3"},
                {"id": "m0b", "frame": 0, "label": "   ", "color": "#B294BB"},
                {"id": "m1", "frame": 10, "label": "Intro beat", "color": "#4EA1F3"},
                {"id": "m2", "frame": 50, "label": "VFX Cue", "color": "#E0605A", "notes": "Check sparks\nline 2"},
                {"id": "m3", "frame": 999, "label": "Past end", "color": "#52C48A", "notes": "Clamped to tail"},
            ]

            xml_text, xml_stats = nle_interchange.build_fcpxml(str(tmp), "markers_demo", parsed, manifest)
            self.assertEqual(xml_stats["markers"], 5)
            root = ET.fromstring(xml_text.split("<!DOCTYPE fcpxml>\n", 1)[1])
            spine = root.find(".//spine")
            spine_clips = [c for c in list(spine) if c.tag in ("asset-clip", "gap")]
            self.assertEqual(len(spine_clips), 4)

            # b1 (index 0): frames 0, 0, 10 -> parent-relative starts 6f, 6f, 16f
            m_b1 = spine_clips[0].findall("marker")
            self.assertEqual(len(m_b1), 3)
            self.assertEqual(m_b1[0].attrib["value"], "Start beat")
            self.assertEqual(m_b1[0].attrib["start"], nle_interchange.rational_time(6, 24))
            self.assertEqual(m_b1[1].attrib["value"], "m0b", "whitespace-only label must fall back to marker id")
            self.assertEqual(m_b1[2].attrib["value"], "Intro beat")
            self.assertEqual(m_b1[2].attrib["start"], nle_interchange.rational_time(16, 24))
            self.assertEqual(m_b1[2].attrib["duration"], nle_interchange.rational_time(1, 24))
            self.assertNotIn("note", m_b1[2].attrib)

            # b2 (index 1): frame 50 -> parent-relative start = 12 + (50 - 36) = 26f
            m_b2 = spine_clips[1].findall("marker")
            self.assertEqual(len(m_b2), 1)
            self.assertEqual(m_b2[0].attrib["value"], "VFX Cue")
            self.assertEqual(m_b2[0].attrib["start"], nle_interchange.rational_time(26, 24))
            self.assertEqual(m_b2[0].attrib["note"], "Check sparks\nline 2")

            # b3 (index 3): frame 999 clamped to last frame of final spine clip (96 + 47 = 143 -> rel 47f)
            m_b3 = spine_clips[3].findall("marker")
            self.assertEqual(len(m_b3), 1)
            self.assertEqual(m_b3[0].attrib["value"], "Past end")
            self.assertEqual(m_b3[0].attrib["start"], nle_interchange.rational_time(47, 24))
            self.assertEqual(m_b3[0].attrib["note"], "Clamped to tail")

            # EDL: only first marker sitting at event rec_in gets Resolve |C:|M:|D:1;
            # colliding rec_in markers and mid-clip / clamped markers get exact timestamped comments.
            edl_text, edl_stats = nle_interchange.build_edl(str(tmp), "markers_demo", parsed, manifest)
            self.assertEqual(edl_stats["markers"], 5)
            self.assertIn("* |C:ResolveColorBlue |M:Start beat |D:1", edl_text)
            self.assertIn("* COMMENT: MARKER 00:00:00:00 [ResolveColorPink] m0b", edl_text)
            self.assertIn("* COMMENT: MARKER 00:00:00:10 [ResolveColorBlue] Intro beat", edl_text)
            self.assertIn("* COMMENT: MARKER 00:00:02:02 [ResolveColorRed] VFX Cue — Check sparks line 2", edl_text)
            self.assertIn("* COMMENT: MARKER 00:00:05:23 [ResolveColorGreen] Past end — Clamped to tail", edl_text)
            # Mid-clip markers must NOT be emitted as Resolve |C:|M:|D:1 (which would shift them to event rec_in)
            self.assertNotIn("|M:Intro beat", edl_text)
            self.assertNotIn("|M:VFX Cue", edl_text)
            self.assertNotIn("|M:Past end", edl_text)

    def test_fcpxml_user_markers_coexist_with_overlap_switch_markers_and_obey_dtd_order(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            parsed, manifest, _audio_f = _multitrack_fixture(tmp)
            parsed.markers = [
                {"id": "u1", "frame": 12, "label": "Director note", "color": "#F0C674", "notes": "Hold framing"},
            ]
            xml_text, stats = nle_interchange.build_fcpxml(str(tmp), "mt_markers", parsed, manifest)
            self.assertEqual(stats["markers"], 1)
            root = ET.fromstring(xml_text.split("<!DOCTYPE fcpxml>\n", 1)[1])
            all_markers = root.findall(".//marker")
            values = [m.attrib.get("value", "") for m in all_markers]
            self.assertTrue(any(v == "Director note" for v in values), "user marker must be emitted")
            self.assertTrue(any("Overlap Switch:" in v for v in values), "overlap switch marker must remain intact")

            # FCPXML 1.11 DTD: connected clips (<asset-clip lane="...">) must precede <marker> children
            spine = root.find(".//spine")
            checked_combined = False
            for spine_el in list(spine):
                if spine_el.tag not in ("asset-clip", "gap"):
                    continue
                children = list(spine_el)
                connected_indices = [i for i, ch in enumerate(children) if ch.tag == "asset-clip"]
                marker_indices = [i for i, ch in enumerate(children) if ch.tag == "marker"]
                if connected_indices and marker_indices:
                    checked_combined = True
                    self.assertLess(
                        max(connected_indices),
                        min(marker_indices),
                        f"FCPXML 1.11 DTD requires connected clips to precede markers on <{spine_el.tag}>: "
                        f"{[ch.tag for ch in children]}",
                    )
            self.assertTrue(checked_combined, "fixture must exercise a spine element with both connected clips and markers")

    def test_empty_spine_reports_zero_emitted_markers(self):
        with tempfile.TemporaryDirectory() as td:
            empty_model = {
                "name": "empty_spine",
                "fps": 24.0,
                "width": 1280,
                "height": 720,
                "assets": [],
                "spine": [],
                "connected_video": [],
                "connected_audio": [],
                "transitions": [],
                "overlap_switches": [],
                "markers": [{"id": "m1", "frame": 0, "label": "Orphan", "color": "#4EA1F3"}],
                "track_count": 1,
                "total_tl_frames": 0,
            }
            orig_collect = nle_interchange._collect_interchange_model
            nle_interchange._collect_interchange_model = lambda *a, **kw: empty_model
            try:
                _xml_text, xml_stats = nle_interchange.build_fcpxml(td, "empty_spine", None, {})
                _edl_text, edl_stats = nle_interchange.build_edl(td, "empty_spine", None, {})
            finally:
                nle_interchange._collect_interchange_model = orig_collect
            self.assertEqual(xml_stats["markers"], 0)
            self.assertEqual(edl_stats["markers"], 0)


class DeliveryCapabilitiesAndTimelineAPIInterchangeTests(unittest.TestCase):
    def test_delivery_probe_capabilities_advertises_interchange_formats(self):
        caps = delivery.probe_capabilities(force=True)
        self.assertIn("interchange_formats", caps)
        ids = [f["id"] for f in caps["interchange_formats"]]
        self.assertEqual(ids, ["fcpxml", "edl", "otio", "zip"])
        for fmt in caps["interchange_formats"]:
            self.assertTrue(fmt["available"])
            self.assertIn("extension", fmt)
            self.assertIn("mime_type", fmt)

    def _make_artifacts(self, tmp_dir):
        root = Path(tmp_dir)
        out_root = root / "output"
        out_root.mkdir(parents=True, exist_ok=True)
        records_root = root / "records"
        records_root.mkdir(parents=True, exist_ok=True)

        saved = {}
        saved_attrs = {}
        _MISSING = object()

        def _sync_parent(name, mod):
            if "." not in name:
                return
            parent_name, attr = name.rsplit(".", 1)
            parent = sys.modules.get(parent_name)
            if parent is not None:
                if (parent_name, attr) not in saved_attrs:
                    saved_attrs[(parent_name, attr)] = getattr(parent, attr, _MISSING)
                setattr(parent, attr, mod)

        def _set_mod(name, mod):
            if name not in saved:
                saved[name] = sys.modules.get(name)
            sys.modules[name] = mod
            _sync_parent(name, mod)

        def _load_saved(name, rel_path):
            if name not in saved:
                saved[name] = sys.modules.get(name)
            mod = _load_module(name, rel_path)
            _sync_parent(name, mod)
            return mod

        def _restore():
            for name, prev in saved.items():
                if prev is None:
                    sys.modules.pop(name, None)
                else:
                    sys.modules[name] = prev
            for (parent_name, attr), prev in saved_attrs.items():
                parent = sys.modules.get(parent_name)
                if parent is None:
                    continue
                if prev is _MISSING:
                    if hasattr(parent, attr):
                        delattr(parent, attr)
                else:
                    setattr(parent, attr, prev)

        self.addCleanup(_restore)

        if "h3_continuity.timeline_api" not in sys.modules:
            tpkg = types.ModuleType("h3_continuity.timeline_api")
            tpkg.__path__ = [str(REPO_ROOT / "h3_continuity" / "timeline_api")]
            _set_mod("h3_continuity.timeline_api", tpkg)

        for stub_name in ("audio_tracks", "nodes", "store", "timeline", "timeline_node", "track_output"):
            full = f"h3_continuity.{stub_name}"
            if full not in sys.modules:
                _set_mod(full, types.ModuleType(full))

        if "h3_continuity.timeline_api.contracts" in sys.modules:
            contracts = sys.modules["h3_continuity.timeline_api.contracts"]
            APIError = contracts.APIError
        else:
            contracts = types.ModuleType("h3_continuity.timeline_api.contracts")

            class APIError(Exception):
                def __init__(self, code, message, *, status=400, path=None, details=None):
                    super().__init__(message)
                    self.code, self.message, self.status, self.path, self.details = code, message, status, path, details or {}

            contracts.APIError = APIError
            contracts.API_VERSION = 1
            contracts.LIMITS = {}
            contracts.SCHEMAS = {}
            contracts.schemas = lambda: {}
            contracts.validate = lambda _name, body: body
            contracts.canonical = lambda obj: json.dumps(obj, sort_keys=True, separators=(",", ":"))
            contracts.digest = lambda obj: __import__("hashlib").sha256(contracts.canonical(obj).encode()).hexdigest()[:24]
            _set_mod("h3_continuity.timeline_api.contracts", contracts)

        if "h3_continuity.timeline_api.planning" not in sys.modules:
            planning = types.ModuleType("h3_continuity.timeline_api.planning")
            planning.media_units = lambda *a, **kw: []
            planning.native_status = lambda *a, **kw: {}
            _set_mod("h3_continuity.timeline_api.planning", planning)

        _load_saved("h3_continuity.timeline_api.assets", "h3_continuity/timeline_api/assets.py")
        artifacts_mod = _load_saved("h3_continuity.timeline_api.artifacts", "h3_continuity/timeline_api/artifacts.py")

        class MemRecords:
            def __init__(self, r):
                self.root = r
                self._blobs = {}

            def put_immutable_blob_record(self, kind, rec):
                self._blobs[(kind, rec["id"])] = rec

            def get_blob_record(self, kind, ident):
                return self._blobs[(kind, ident)]

        arts = artifacts_mod.Artifacts(MemRecords(records_root), out_root)
        return arts, out_root, APIError, artifacts_mod, _set_mod, _load_saved

    def test_timeline_api_export_interchange_fcpxml_and_edl_artifacts(self):
        with tempfile.TemporaryDirectory() as td:
            arts, out_root, APIError, artifacts_mod, _set_mod, _load_saved = self._make_artifacts(td)
            self.assertIn(".fcpxml", artifacts_mod.SUPPORTED_ARTIFACT_EXTENSIONS)
            self.assertIn(".edl", artifacts_mod.SUPPORTED_ARTIFACT_EXTENSIONS)
            self.assertEqual(artifacts_mod.ARTIFACT_MEDIA_TYPES[".fcpxml"], "application/xml")
            self.assertEqual(artifacts_mod.ARTIFACT_MEDIA_TYPES[".edl"], "text/plain")

            seq_dir = out_root / "h3_sequences" / "demo"
            seq_dir.mkdir(parents=True, exist_ok=True)
            parsed, manifest = _single_track_fixture(seq_dir)

            # Stub timeline_node.request_export_interchange to call real nle_interchange.export_interchange
            tl_node = sys.modules["h3_continuity.timeline_node"]

            def _req_interchange(req):
                res = nle_interchange.export_interchange(
                    str(seq_dir),
                    req["name"],
                    parsed,
                    manifest,
                    fmt=req.get("format", "fcpxml"),
                    output_fps=req.get("output_fps"),
                )
                return {
                    "ok": True,
                    **res,
                    "view": {"filename": res["filename"], "subfolder": "h3_sequences/demo", "type": "output"},
                }

            _SENTINEL = object()
            prev_req_ic = getattr(tl_node, "request_export_interchange", _SENTINEL)
            tl_node.request_export_interchange = _req_interchange

            def _restore_req_ic():
                if prev_req_ic is _SENTINEL:
                    if hasattr(tl_node, "request_export_interchange"):
                        delattr(tl_node, "request_export_interchange")
                else:
                    tl_node.request_export_interchange = prev_req_ic

            self.addCleanup(_restore_req_ic)

            for mod_name, cls_name in (
                ("h3_continuity.timeline_api.records", "Records"),
                ("h3_continuity.timeline_api.profiles", "Profiles"),
                ("h3_continuity.timeline_api.jobs", "Jobs"),
            ):
                if mod_name not in sys.modules:
                    m = types.ModuleType(mod_name)
                    setattr(m, cls_name, object)
                    _set_mod(mod_name, m)

            service_mod = _load_saved("h3_continuity.timeline_api.service", "h3_continuity/timeline_api/service.py")

            project = {
                "id": "proj_ic",
                "sequence": "demo",
                "revision": 2,
                "lease": None,
                "profile_sha256": "deadbeef",
                "profile_snapshot": {"output_fps": 24},
                "prepared": {"timeline": {"version": 1, "boxes": []}, "settings": {"width": 1280, "height": 720}},
            }

            class StubRecords:
                def get_project(self, pid):
                    return project

            api = object.__new__(service_mod.TimelineAPI)
            api.artifacts = arts
            api.records = StubRecords()

            # Export FCPXML via Timeline API
            fcpxml_resp = api.export_project("proj_ic", {"kind": "interchange", "format": "fcpxml", "expected_revision": 2})
            self.assertEqual(fcpxml_resp["kind"], "interchange")
            self.assertEqual(fcpxml_resp["format"], "fcpxml")
            art_xml = fcpxml_resp["artifact"]
            self.assertEqual(art_xml["extension"], ".fcpxml")
            self.assertEqual(art_xml["media_type"], "application/xml")
            self.assertEqual(art_xml["interchange"]["version"], "1.11")
            self.assertTrue(arts.path(art_xml["id"]).is_file())

            # Export EDL via Timeline API
            edl_resp = api.export_project("proj_ic", {"kind": "interchange", "format": "edl", "expected_revision": 2})
            self.assertEqual(edl_resp["kind"], "interchange")
            self.assertEqual(edl_resp["format"], "edl")
            art_edl = edl_resp["artifact"]
            self.assertEqual(art_edl["extension"], ".edl")
            self.assertEqual(art_edl["media_type"], "text/plain")
            self.assertEqual(art_edl["interchange"]["format"], "edl")
            self.assertTrue(arts.path(art_edl["id"]).is_file())

            # Reject malformed .fcpxml and .edl during artifact snapshotting
            (seq_dir / "bad.fcpxml").write_text("<not-fcpxml/>", encoding="utf-8")
            with self.assertRaises(APIError) as ctx:
                arts.snapshot(
                    project,
                    {"id": "j1", "created": "2026-12-27T00:00:00Z"},
                    {"type": "output", "subfolder": "h3_sequences/demo", "filename": "bad.fcpxml"},
                    expected_frames=0,
                    kind="interchange_fcpxml",
                )
            self.assertEqual(ctx.exception.code, "media_invalid")

            (seq_dir / "bad.edl").write_text("not an edl file", encoding="utf-8")
            with self.assertRaises(APIError) as ctx:
                arts.snapshot(
                    project,
                    {"id": "j2", "created": "2026-12-27T00:00:00Z"},
                    {"type": "output", "subfolder": "h3_sequences/demo", "filename": "bad.edl"},
                    expected_frames=0,
                    kind="interchange_edl",
                )
            self.assertEqual(ctx.exception.code, "media_invalid")


class InterchangeRangeExportTests(unittest.TestCase):
    def test_single_track_fcpxml_range_trims_clips_clamps_transitions_rebases_markers_and_matches_stem_duration(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            parsed, manifest = _single_track_fixture(tmp)
            # Single-track layout:
            # b1: trim_in=6, trim_out=42 -> dur=36 -> [0, 36)
            # b2: trim_in=12, trim_out=48 -> dur=36 -> [36, 72) (12f cross_dissolve before b2 at cut 36)
            # bridge b3: dur=24 -> [72, 96)
            # b3: dur=48 -> [96, 144)
            parsed.markers = [
                {"id": "m_before", "frame": 10, "label": "Before"},
                {"id": "m_in", "frame": 32, "label": "Start Edge"},
                {"id": "m_mid", "frame": 40, "label": "Inside B2"},
                {"id": "m_after", "frame": 60, "label": "At Out Edge"},
            ]
            stem_f = _touch_media(tmp, "demo_stem_mix.wav")
            stems = [{"role": "mix", "file": stem_f, "sample_rate": 48000, "channels": 2}]

            # Range [32, 60): duration = 28f
            # b1: [32, 36) -> dur=4, timeline_start=0, source_start=6 + 32 = 38
            # b2: [36, 60) -> dur=24, timeline_start=4, source_start=12
            # cut_transition before b2 (12f requested): clamped by b1 dur=4 -> left+right <= 4
            xml_text, stats = nle_interchange.build_fcpxml(
                str(tmp),
                "range_single",
                parsed,
                manifest,
                stems=stems,
                in_frame=32,
                out_frame=60,
            )
            self.assertEqual(stats["duration_frames"], 28)
            self.assertEqual(stats["in_frame"], 32)
            self.assertEqual(stats["out_frame"], 60)
            self.assertEqual(stats["clips"], 2)
            self.assertEqual(stats["transitions"], 1)
            self.assertEqual(stats["markers"], 2)
            self.assertEqual(stats["audio_clips"], 1)

            root = ET.fromstring(xml_text.split("<!DOCTYPE fcpxml>\n", 1)[1])
            seq = root.find("./library/event/project/sequence")
            self.assertEqual(seq.attrib["duration"], "2800/2400s")
            self.assertEqual(seq.attrib["tcStart"], "0s")

            spine = seq.find("spine")
            spine_children = list(spine)
            self.assertEqual([c.tag for c in spine_children], ["asset-clip", "transition", "asset-clip"])

            c1, tr, c2 = spine_children
            self.assertEqual(c1.attrib["offset"], "0s")
            self.assertEqual(c1.attrib["start"], "3800/2400s")
            self.assertEqual(c1.attrib["duration"], "400/2400s")
            self.assertEqual(c2.attrib["offset"], "400/2400s")
            self.assertEqual(c2.attrib["start"], "1200/2400s")
            self.assertEqual(c2.attrib["duration"], "2400/2400s")

            # Transition span: cut_transitions.transition_span(12, 4, 24) -> left=4, right=8 (total 12f, offset=0s)
            self.assertEqual(tr.attrib["duration"], "1200/2400s")
            self.assertEqual(tr.attrib["offset"], "0s")

            # Tighter range [32, 40) trims both sides to 4f each -> transition clamped to 8f (4+4)
            xml_tight, tight_stats = nle_interchange.build_fcpxml(
                str(tmp),
                "range_tight",
                parsed,
                manifest,
                in_frame=32,
                out_frame=40,
            )
            self.assertEqual(tight_stats["duration_frames"], 8)
            tight_root = ET.fromstring(xml_tight.split("<!DOCTYPE fcpxml>\n", 1)[1])
            tight_tr = tight_root.find("./library/event/project/sequence/spine/transition")
            self.assertEqual(tight_tr.attrib["duration"], "800/2400s")
            self.assertEqual(tight_tr.attrib["offset"], "0s")

            # DTD ordering: connected stem clip appears before markers on c1
            c1_tags = [child.tag for child in list(c1)]
            self.assertLess(c1_tags.index("asset-clip"), c1_tags.index("marker"))

            # Bundled stem duration matches sliced range duration (28f)
            stem_clip = c1.find("asset-clip")
            self.assertEqual(stem_clip.attrib["duration"], "2800/2400s")
            self.assertEqual(stem_clip.attrib["start"], "0s")
            stem_asset = root.find(f"./resources/asset[@id='{stem_clip.attrib['ref']}']")
            self.assertEqual(stem_asset.attrib["duration"], "2800/2400s")

            # Markers filtered and rebased
            markers = root.findall(".//marker")
            self.assertEqual([m.attrib["value"] for m in markers], ["Start Edge", "Inside B2"])
            self.assertEqual(markers[0].attrib["start"], "3800/2400s")  # c1.start(38) + (0 - 0)
            self.assertEqual(markers[1].attrib["start"], "1600/2400s")  # c2.start(12) + (8 - 4)

    def test_multitrack_fcpxml_range_slices_connected_video_soundtrack_and_switches(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            parsed, manifest, soundtrack_clips = _multitrack_fixture(tmp)
            # c1 [0, 48), c2 [48, 96), c3 on v2 [36, 60) with trim_in=4
            # overlap switch sw1: at=42, fade=6, to=c3
            # soundtrack: start=0.0, source_start=0.5s (12f), duration=4.0s (96f)
            # Range [40, 70): duration=30f
            # c1: [40, 48) -> dur=8, timeline_start=0, source_start=40
            # c2: [48, 70) -> dur=22, timeline_start=8, source_start=0
            # c3: [40, 60) -> dur=20, timeline_start=0, source_start=4 + (40-36) = 8
            # soundtrack: [40, 70) -> dur=30, timeline_start=0, source_start=12 + 40 = 52
            # sw1: at=42 -> rebased at=2
            xml_text, stats = nle_interchange.build_fcpxml(
                str(tmp),
                "range_mt",
                parsed,
                manifest,
                soundtrack_clips=soundtrack_clips,
                in_frame=40,
                out_frame=70,
            )
            self.assertEqual(stats["duration_frames"], 30)
            self.assertEqual(stats["clips"], 3)
            self.assertEqual(stats["audio_clips"], 1)

            root = ET.fromstring(xml_text.split("<!DOCTYPE fcpxml>\n", 1)[1])
            spine = root.find("./library/event/project/sequence/spine")
            c1 = spine.findall("asset-clip")[0]
            self.assertEqual(c1.attrib["start"], "4000/2400s")
            self.assertEqual(c1.attrib["duration"], "800/2400s")

            connected = c1.findall("asset-clip")
            v2_clip = [c for c in connected if c.attrib.get("lane") == "1"][0]
            self.assertEqual(v2_clip.attrib["start"], "800/2400s")
            self.assertEqual(v2_clip.attrib["duration"], "2000/2400s")
            self.assertEqual(v2_clip.attrib["offset"], "4000/2400s")  # c1.start(40) + (0 - 0)

            sw_marker = v2_clip.find("marker")
            self.assertIsNotNone(sw_marker)
            # v2_clip.start(8) + (sw.at(2) - v2_clip.timeline_start(0)) = 10
            self.assertEqual(sw_marker.attrib["start"], "1000/2400s")

            st_clip = [c for c in connected if c.attrib.get("lane") == "-1"][0]
            self.assertEqual(st_clip.attrib["start"], "5200/2400s")
            self.assertEqual(st_clip.attrib["duration"], "3000/2400s")

    def test_edl_range_projects_spine_adjusts_timecodes_clamps_dissolve_and_filters_markers(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            parsed, manifest = _single_track_fixture(tmp)
            parsed.markers = [
                {"id": "m0", "frame": 5, "label": "Too Early"},
                {"id": "m1", "frame": 34, "label": "In Range"},
                {"id": "m2", "frame": 80, "label": "Too Late"},
            ]
            # Range [32, 40): b1 [32,36) src 38..42 rec 0..4; b2 [36,40) src 12..16 rec 4..8
            # Dissolve before b2 clamped to 8f (left=4, right=4)
            edl_text, stats = nle_interchange.build_edl(
                str(tmp),
                "range_edl",
                parsed,
                manifest,
                in_frame=32,
                out_frame=40,
            )
            self.assertEqual(stats["duration_frames"], 8)
            self.assertEqual(stats["clips"], 2)
            self.assertEqual(stats["transitions"], 1)
            self.assertEqual(stats["markers"], 1)
            self.assertIn("00:00:01:14 00:00:01:18 00:00:00:00 00:00:00:04", edl_text)  # b1: src 38..42, rec 0..4
            self.assertIn("D    008 00:00:00:08 00:00:00:16 00:00:00:00 00:00:00:08", edl_text)  # b2 dissolve clamped to 8f
            self.assertIn("In Range", edl_text)
            self.assertNotIn("Too Early", edl_text)
            self.assertNotIn("Too Late", edl_text)

    def test_invalid_range_bounds_rejected_without_writing_files(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            parsed, manifest = _single_track_fixture(tmp)
            for bad_in, bad_out in (
                (-1, 24),
                (24, 24),
                (30, 10),
                (0, None),
                (None, 24),
                (0, 999),
                (True, 24),
            ):
                with self.assertRaises(ValueError):
                    nle_interchange.export_interchange(
                        str(tmp),
                        "bad_range",
                        parsed,
                        manifest,
                        fmt="fcpxml",
                        in_frame=bad_in,
                        out_frame=bad_out,
                    )
            self.assertFalse((tmp / "bad_range_timeline.fcpxml").exists())

    def test_timeline_api_forwards_range_and_loudness_preset_for_stems_and_interchange(self):
        with tempfile.TemporaryDirectory() as td:
            arts, out_root, _APIError, _artifacts_mod, _set_mod, _load_saved = (
                DeliveryCapabilitiesAndTimelineAPIInterchangeTests._make_artifacts(self, td)
            )
            seq_dir = out_root / "h3_sequences" / "demo"
            seq_dir.mkdir(parents=True, exist_ok=True)
            parsed, manifest = _single_track_fixture(seq_dir)
            import wave
            stem_file = "demo_stem_mix.wav"
            with wave.open(str(seq_dir / stem_file), "wb") as wf:
                wf.setnchannels(2)
                wf.setsampwidth(3)
                wf.setframerate(48000)
                wf.writeframes(b"\x00" * (2 * 3 * 4800))

            tl_node = sys.modules["h3_continuity.timeline_node"]
            captured = {"interchange": [], "stems": []}

            def _req_interchange(req):
                captured["interchange"].append(dict(req))
                res = nle_interchange.export_interchange(
                    str(seq_dir),
                    req["name"],
                    parsed,
                    manifest,
                    fmt=req.get("format", "fcpxml"),
                    in_frame=req.get("in_frame"),
                    out_frame=req.get("out_frame"),
                )
                return {
                    "ok": True,
                    **res,
                    "view": {"filename": res["filename"], "subfolder": "h3_sequences/demo", "type": "output"},
                }

            def _req_stems(req):
                captured["stems"].append(dict(req))
                return {
                    "ok": True,
                    "format": req.get("stem_format", "wav"),
                    "audio_routing": req.get("audio_routing", "mix"),
                    "in_frame": req.get("in_frame"),
                    "out_frame": req.get("out_frame"),
                    "stems": [
                        {
                            "role": "mix",
                            "format": "wav",
                            "file": stem_file,
                            "sample_rate": 48000,
                            "view": {"filename": stem_file, "subfolder": "h3_sequences/demo", "type": "output"},
                        }
                    ],
                }

            _SENTINEL = object()
            prev_req_ic = getattr(tl_node, "request_export_interchange", _SENTINEL)
            prev_req_st = getattr(tl_node, "request_export_stems", _SENTINEL)
            tl_node.request_export_interchange = _req_interchange
            tl_node.request_export_stems = _req_stems

            def _restore_tl_node_hooks():
                for attr, prev in (
                    ("request_export_interchange", prev_req_ic),
                    ("request_export_stems", prev_req_st),
                ):
                    if prev is _SENTINEL:
                        if hasattr(tl_node, attr):
                            delattr(tl_node, attr)
                    else:
                        setattr(tl_node, attr, prev)

            self.addCleanup(_restore_tl_node_hooks)

            service_mod = _load_saved("h3_continuity.timeline_api.service", "h3_continuity/timeline_api/service.py")
            project = {
                "id": "proj_rng",
                "sequence": "demo",
                "revision": 4,
                "lease": None,
                "profile_sha256": "deadbeef",
                "profile_snapshot": {"output_fps": 24},
                "prepared": {"timeline": {"version": 1, "boxes": []}, "settings": {"width": 1280, "height": 720}},
            }

            class StubRecords:
                def get_project(self, pid):
                    return project

            api = object.__new__(service_mod.TimelineAPI)
            api.artifacts = arts
            api.records = StubRecords()

            ic_resp = api.export_project(
                "proj_rng",
                {
                    "kind": "interchange",
                    "format": "fcpxml",
                    "expected_revision": 4,
                    "include_stems": True,
                    "loudness_preset": "streaming_14",
                    "in_frame": 12,
                    "out_frame": 60,
                },
            )
            self.assertEqual(ic_resp["in_frame"], 12)
            self.assertEqual(ic_resp["out_frame"], 60)
            self.assertEqual(captured["interchange"][0]["in_frame"], 12)
            self.assertEqual(captured["interchange"][0]["out_frame"], 60)
            self.assertEqual(captured["interchange"][0]["loudness_preset"], "streaming_14")

            st_resp = api.export_project(
                "proj_rng",
                {
                    "kind": "stems",
                    "stem_format": "wav",
                    "expected_revision": 4,
                    "in_frame": 12,
                    "out_frame": 60,
                },
            )
            self.assertEqual(st_resp["in_frame"], 12)
            self.assertEqual(st_resp["out_frame"], 60)
            self.assertEqual(captured["stems"][0]["in_frame"], 12)
            self.assertEqual(captured["stems"][0]["out_frame"], 60)

    def test_range_clamps_jl_audio_splits_and_crossfade(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            f1 = _touch_media(tmp, "jl1.mp4")
            f2 = _touch_media(tmp, "jl2.mp4")

            def _make_pair(ao: int, axf: int):
                parsed = types.SimpleNamespace(
                    boxes=[
                        types.SimpleNamespace(id="a", frames=24, name="Clip A"),
                        types.SimpleNamespace(id="b", frames=36, name="Clip B"),
                    ],
                    tracks=None,
                    placements={},
                    all_bridges=[],
                    bridges=[],
                    overlap_switches=[],
                    cut_transitions=[
                        {"before": "b", "type": "cut", "frames": 0, "audio_offset": ao, "audio_crossfade": axf}
                    ],
                    trim_in=[0, 12],  # Clip B has 12f handle so J-cut can pull audio earlier
                    trim_out=[24, 36],  # Clip A = 24f [0..24), Clip B = 24f [24..48)
                    audio_clips=[],
                )
                manifest = {
                    "segments": [
                        {"timeline": {"box": "a"}, "frames": 24, "video": {"file": f1, "fps": 24, "width": 1280, "height": 720}, "audio_sample_rate": 48000},
                        {"timeline": {"box": "b"}, "frames": 36, "video": {"file": f2, "fps": 24, "width": 1280, "height": 720}, "audio_sample_rate": 48000},
                    ],
                    "bridges": [],
                }
                return parsed, manifest

            # 1. J-cut (-12f) with Clip A lead-trimmed to 5f: range [19, 48) -> A=[0..5), B=[5..29)
            j_parsed, j_manifest = _make_pair(-12, 8)
            j_xml, j_stats = nle_interchange.build_fcpxml(
                str(tmp), "j_clamp", j_parsed, j_manifest, in_frame=19, out_frame=48
            )
            self.assertEqual(j_stats["duration_frames"], 29)
            j_root = ET.fromstring(j_xml.split("<!DOCTYPE fcpxml>\n", 1)[1])
            j_clips = j_root.find("./library/event/project/sequence/spine").findall("asset-clip")
            self.assertEqual(len(j_clips), 2)
            ja, jb = j_clips
            # Clip A is fully eclipsed: no spurious 1f audioDuration blip, muted with -96dB
            self.assertNotIn("audioStart", ja.attrib)
            self.assertNotIn("audioDuration", ja.attrib)
            ja_vol = ja.find("adjust-volume")
            self.assertIsNotNone(ja_vol)
            self.assertEqual(ja_vol.attrib["amount"], "-96dB")
            # Clip B audio_offset_in clamped to -5f: start=12f, audioStart=7f (timeline 5-5=0s, never negative!)
            self.assertEqual(jb.attrib["start"], "1200/2400s")
            self.assertEqual(jb.attrib["audioStart"], "700/2400s")
            self.assertEqual(jb.attrib["audioDuration"], "2900/2400s")
            self.assertEqual(jb.find("note").text, "audio_crossfade=5f")

            # 2. L-cut (+12f) with Clip B trail-trimmed to 5f: range [0, 29) -> A=[0..24), B=[24..29)
            l_parsed, l_manifest = _make_pair(12, 8)
            l_xml, l_stats = nle_interchange.build_fcpxml(
                str(tmp), "l_clamp", l_parsed, l_manifest, in_frame=0, out_frame=29
            )
            self.assertEqual(l_stats["duration_frames"], 29)
            l_root = ET.fromstring(l_xml.split("<!DOCTYPE fcpxml>\n", 1)[1])
            l_clips = l_root.find("./library/event/project/sequence/spine").findall("asset-clip")
            la, lb = l_clips
            # Clip A audio_offset_out clamped to +5f: audioDuration=29f (ends at sequence end, never past!)
            self.assertEqual(la.attrib["audioStart"], "0s")
            self.assertEqual(la.attrib["audioDuration"], "2900/2400s")
            # Clip B is fully eclipsed: no out-of-range audioStart/audioDuration blip, muted with -96dB
            self.assertNotIn("audioStart", lb.attrib)
            self.assertNotIn("audioDuration", lb.attrib)
            lb_vol = lb.find("adjust-volume")
            self.assertIsNotNone(lb_vol)
            self.assertEqual(lb_vol.attrib["amount"], "-96dB")
            self.assertEqual(lb.find("note").text, "audio_crossfade=5f")

    def test_partial_range_succeeds_with_unrendered_clips_and_bridges_outside_range(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            f1 = _touch_media(tmp, "p1.mp4")
            f2 = _touch_media(tmp, "p2.mp4")
            parsed = types.SimpleNamespace(
                boxes=[
                    types.SimpleNamespace(id="b1", frames=24, name="Rendered 1"),
                    types.SimpleNamespace(id="b2", frames=24, name="Rendered 2"),
                    types.SimpleNamespace(id="b3", frames=24, name="Unrendered 3"),
                ],
                tracks=None,
                placements={},
                all_bridges=[{"before": "b3", "mode": "insert", "frames": 12, "bypass": False}],
                bridges=[{"before": "b3", "mode": "insert", "frames": 12, "bypass": False}],
                overlap_switches=[],
                cut_transitions=[],
                trim_in=[0, 0, 0],
                trim_out=[None, None, None],
                audio_clips=[],
            )
            # b3 and bridge before b3 have NO rendered video in manifest
            manifest = {
                "segments": [
                    {"timeline": {"box": "b1"}, "frames": 24, "video": {"file": f1, "fps": 24, "width": 1280, "height": 720}},
                    {"timeline": {"box": "b2"}, "frames": 24, "video": {"file": f2, "fps": 24, "width": 1280, "height": 720}},
                ],
                "bridges": [],
            }
            # Out-of-range soundtrack file does not exist on disk
            soundtrack_clips = [
                {"slot": "audio1", "path": str(tmp / "missing_late.wav"), "start": 2.5, "source_start": 0.0, "duration": 1.0}
            ]
            xml_text, stats = nle_interchange.build_fcpxml(
                str(tmp),
                "partial_ok",
                parsed,
                manifest,
                soundtrack_clips=soundtrack_clips,
                in_frame=0,
                out_frame=40,
            )
            self.assertEqual(stats["clips"], 2)
            self.assertEqual(stats["duration_frames"], 40)
            root = ET.fromstring(xml_text.split("<!DOCTYPE fcpxml>\n", 1)[1])
            assets = root.findall("./resources/asset")
            self.assertEqual(len(assets), 2)

            # Range intersecting unrendered bridge/clip MUST still fail
            with self.assertRaises(ValueError):
                nle_interchange.build_fcpxml(
                    str(tmp), "partial_fail", parsed, manifest, in_frame=36, out_frame=60
                )

    def test_range_cross_boundary_jl_spillover_emits_connected_audio_lanes_and_dtd_order(self):
        """Cross-boundary L-cut at in_frame and J-cut at out_frame emit audio-only connected clips and clamped spine offsets."""
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            f1 = _touch_media(tmp, "spill_a.mp4")
            f2 = _touch_media(tmp, "spill_b.mp4")
            f3 = _touch_media(tmp, "spill_c.mp4")

            # Clip A [0..24) (36f source, trim_out=24 -> 12f tail handle)
            # Clip B [24..60) (36f source)
            # Clip C [60..84) (36f source, trim_in=12 -> 12f head handle)
            # L-cut (+12f, crossfade 6f) at A->B; J-cut (-10f, crossfade 4f) at B->C
            parsed = types.SimpleNamespace(
                boxes=[
                    types.SimpleNamespace(id="a", frames=36, name="Clip A"),
                    types.SimpleNamespace(id="b", frames=36, name="Clip B"),
                    types.SimpleNamespace(id="c", frames=36, name="Clip C"),
                ],
                tracks=None,
                placements={},
                all_bridges=[],
                bridges=[],
                overlap_switches=[],
                cut_transitions=[
                    {"before": "b", "type": "none", "frames": 0, "audio_offset": 12, "audio_crossfade": 6},
                    {"before": "c", "type": "none", "frames": 0, "audio_offset": -10, "audio_crossfade": 4},
                ],
                trim_in=[0, 0, 12],
                trim_out=[24, 36, 36],
                audio_clips=[],
                markers=[{"id": "m1", "frame": 30, "label": "Mid", "color": "#4EA1F3"}],
            )
            manifest = {
                "segments": [
                    {"timeline": {"box": "a"}, "frames": 36, "video": {"file": f1, "fps": 24, "width": 1280, "height": 720}, "audio_sample_rate": 48000},
                    {"timeline": {"box": "b"}, "frames": 36, "video": {"file": f2, "fps": 24, "width": 1280, "height": 720}, "audio_sample_rate": 48000},
                    {"timeline": {"box": "c"}, "frames": 36, "video": {"file": f3, "fps": 24, "width": 1280, "height": 720}, "audio_sample_rate": 48000},
                ],
                "bridges": [],
            }

            # 1. Range [24, 60) = exactly Clip B (both A and C dropped)
            xml_text, stats = nle_interchange.build_fcpxml(
                str(tmp), "both_spill", parsed, manifest, in_frame=24, out_frame=60
            )
            self.assertEqual(stats["duration_frames"], 36)
            root = ET.fromstring(xml_text.split("<!DOCTYPE fcpxml>\n", 1)[1])
            assets_by_id = {a.attrib["id"]: a for a in root.findall("./resources/asset")}
            # 3 assets: Clip B (video+audio) + Clip A audio-only + Clip C audio-only
            self.assertEqual(len(assets_by_id), 3)
            spine = root.find("./library/event/project/sequence/spine")
            spine_clips = spine.findall("asset-clip")
            self.assertEqual(len(spine_clips), 1)
            sb = spine_clips[0]
            # Surviving Clip B keeps clamped audio_offset_in=+12f and audio_offset_out=-10f -> audioStart=12f, audioDuration=14f
            self.assertEqual(sb.attrib["audioStart"], "1200/2400s")
            self.assertEqual(sb.attrib["audioDuration"], "1400/2400s")
            # Connected audio-only clips anchored to sb on negative lanes
            conn_clips = sb.findall("asset-clip")
            self.assertEqual(len(conn_clips), 2)
            l_clip, j_clip = conn_clips
            self.assertEqual(l_clip.attrib["lane"], "-1")
            self.assertEqual(l_clip.attrib["offset"], "0s")
            self.assertEqual(l_clip.attrib["start"], "2400/2400s")  # Clip A tail handle starts at 24f
            self.assertEqual(l_clip.attrib["duration"], "1200/2400s")
            self.assertEqual(l_clip.attrib["audioRole"], "dialogue")
            self.assertEqual(assets_by_id[l_clip.attrib["ref"]].attrib["hasVideo"], "0")
            self.assertEqual(assets_by_id[l_clip.attrib["ref"]].attrib["hasAudio"], "1")

            self.assertEqual(j_clip.attrib["lane"], "-2")
            self.assertEqual(j_clip.attrib["offset"], "2600/2400s")  # 36 - 10 = 26f
            self.assertEqual(j_clip.attrib["start"], "200/2400s")  # Clip C head handle 12 - 10 = 2f
            self.assertEqual(j_clip.attrib["duration"], "1000/2400s")
            self.assertEqual(j_clip.attrib["audioRole"], "dialogue")
            self.assertEqual(assets_by_id[j_clip.attrib["ref"]].attrib["hasVideo"], "0")
            self.assertEqual(assets_by_id[j_clip.attrib["ref"]].attrib["hasAudio"], "1")

            # FCPXML 1.11 DTD ordering inside <asset-clip>: <note> before connected <asset-clip> before <marker>
            child_tags = [ch.tag for ch in list(sb)]
            self.assertEqual(child_tags, ["note", "asset-clip", "asset-clip", "marker"])

            # 2. Mid-spillover range [28, 56): L-cut has 8f remaining, J-cut has 6f remaining
            xml_mid, stats_mid = nle_interchange.build_fcpxml(
                str(tmp), "mid_spill", parsed, manifest, in_frame=28, out_frame=56
            )
            self.assertEqual(stats_mid["duration_frames"], 28)
            mid_root = ET.fromstring(xml_mid.split("<!DOCTYPE fcpxml>\n", 1)[1])
            mid_sb = mid_root.find("./library/event/project/sequence/spine/asset-clip")
            # Clip B source_start=4f, dur=28f; ao_in=+8f -> audioStart=12f; ao_out=-6f -> audioDuration=14f
            self.assertEqual(mid_sb.attrib["start"], "400/2400s")
            self.assertEqual(mid_sb.attrib["audioStart"], "1200/2400s")
            self.assertEqual(mid_sb.attrib["audioDuration"], "1400/2400s")
            mid_l, mid_j = mid_sb.findall("asset-clip")
            self.assertEqual(mid_l.attrib["start"], "2800/2400s")
            self.assertEqual(mid_l.attrib["duration"], "800/2400s")
            self.assertEqual(mid_j.attrib["start"], "200/2400s")
            self.assertEqual(mid_j.attrib["duration"], "600/2400s")

    def test_range_omits_spillover_clip_and_asset_when_neighbor_has_no_audio_or_is_unrendered(self):
        """Dropped boundary neighbors without audio or unrendered media emit no spillover clip or asset and do not fail."""
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            f1 = _touch_media(tmp, "silent_a.mp4")
            f2 = _touch_media(tmp, "rendered_b.mp4")
            parsed = types.SimpleNamespace(
                boxes=[
                    types.SimpleNamespace(id="a", frames=24, name="Silent A"),
                    types.SimpleNamespace(id="b", frames=24, name="Rendered B"),
                    types.SimpleNamespace(id="c", frames=24, name="Unrendered C"),
                ],
                tracks=None,
                placements={},
                all_bridges=[],
                bridges=[],
                overlap_switches=[],
                cut_transitions=[
                    {"before": "b", "type": "none", "frames": 0, "audio_offset": 10, "audio_crossfade": 0},
                    {"before": "c", "type": "none", "frames": 0, "audio_offset": -10, "audio_crossfade": 0},
                ],
                trim_in=[0, 0, 0],
                trim_out=[24, 24, 24],
                audio_clips=[],
            )
            # Clip A has NO audio_sample_rate; Clip C is unrendered (not in manifest)
            manifest = {
                "segments": [
                    {"timeline": {"box": "a"}, "frames": 24, "video": {"file": f1, "fps": 24, "width": 1280, "height": 720}},
                    {"timeline": {"box": "b"}, "frames": 24, "video": {"file": f2, "fps": 24, "width": 1280, "height": 720}, "audio_sample_rate": 48000},
                ],
                "bridges": [],
            }
            xml_text, stats = nle_interchange.build_fcpxml(
                str(tmp), "omit_spill", parsed, manifest, in_frame=24, out_frame=48
            )
            self.assertEqual(stats["duration_frames"], 24)
            root = ET.fromstring(xml_text.split("<!DOCTYPE fcpxml>\n", 1)[1])
            # Only Clip B's asset is registered (neither silent A nor unrendered C)
            assets = root.findall("./resources/asset")
            self.assertEqual(len(assets), 1)
            sb = root.find("./library/event/project/sequence/spine/asset-clip")
            self.assertEqual(sb.findall("asset-clip"), [])
            self.assertNotIn("audioStart", sb.attrib)
            self.assertNotIn("audioDuration", sb.attrib)

    def test_range_spillover_respects_real_handles_and_suppresses_under_soundtrack(self):
        """Boundary spillover must clamp strictly to real handles (#572) and stay suppressed when soundtrack is active."""
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            f1 = _touch_media(tmp, "nh_a.mp4")
            f2 = _touch_media(tmp, "nh_b.mp4")
            f3 = _touch_media(tmp, "nh_c.mp4")
            st_wav = _touch_media(tmp, "st.wav")

            # 1. Zero handles on A (trim_out=24 of 24f) and C (trim_in=0 of 24f) -> no spillover emitted!
            parsed_no_handles = types.SimpleNamespace(
                boxes=[
                    types.SimpleNamespace(id="a", frames=24, name="Clip A"),
                    types.SimpleNamespace(id="b", frames=24, name="Clip B"),
                    types.SimpleNamespace(id="c", frames=24, name="Clip C"),
                ],
                tracks=None,
                placements={},
                all_bridges=[],
                bridges=[],
                overlap_switches=[],
                cut_transitions=[
                    {"before": "b", "type": "none", "frames": 0, "audio_offset": 10, "audio_crossfade": 4},
                    {"before": "c", "type": "none", "frames": 0, "audio_offset": -10, "audio_crossfade": 0},
                ],
                trim_in=[0, 0, 0],
                trim_out=[24, 24, 24],
                audio_clips=[],
            )
            manifest = {
                "segments": [
                    {"timeline": {"box": "a"}, "frames": 24, "video": {"file": f1, "fps": 24, "width": 1280, "height": 720}, "audio_sample_rate": 48000},
                    {"timeline": {"box": "b"}, "frames": 24, "video": {"file": f2, "fps": 24, "width": 1280, "height": 720}, "audio_sample_rate": 48000},
                    {"timeline": {"box": "c"}, "frames": 24, "video": {"file": f3, "fps": 24, "width": 1280, "height": 720}, "audio_sample_rate": 48000},
                ],
                "bridges": [],
            }
            xml_nh, _ = nle_interchange.build_fcpxml(
                str(tmp), "no_handles", parsed_no_handles, manifest, in_frame=24, out_frame=48
            )
            root_nh = ET.fromstring(xml_nh.split("<!DOCTYPE fcpxml>\n", 1)[1])
            self.assertEqual(len(root_nh.findall("./resources/asset")), 1)
            sb_nh = root_nh.find("./library/event/project/sequence/spine/asset-clip")
            self.assertEqual(sb_nh.findall("asset-clip"), [])
            self.assertNotIn("audioStart", sb_nh.attrib)
            self.assertNotIn("audioDuration", sb_nh.attrib)

            # 2. Partial handles (A has 4f tail, C has 5f head) + active soundtrack -> suppressed under soundtrack!
            parsed_handles = types.SimpleNamespace(
                boxes=[
                    types.SimpleNamespace(id="a", frames=28, name="Clip A"),
                    types.SimpleNamespace(id="b", frames=24, name="Clip B"),
                    types.SimpleNamespace(id="c", frames=29, name="Clip C"),
                ],
                tracks=None,
                placements={},
                all_bridges=[],
                bridges=[],
                overlap_switches=[],
                cut_transitions=[
                    {"before": "b", "type": "none", "frames": 0, "audio_offset": 12, "audio_crossfade": 0},
                    {"before": "c", "type": "none", "frames": 0, "audio_offset": -12, "audio_crossfade": 0},
                ],
                trim_in=[0, 0, 5],
                trim_out=[24, 24, 29],
                audio_clips=[],
            )
            manifest_h = {
                "segments": [
                    {"timeline": {"box": "a"}, "frames": 28, "video": {"file": f1, "fps": 24, "width": 1280, "height": 720}, "audio_sample_rate": 48000},
                    {"timeline": {"box": "b"}, "frames": 24, "video": {"file": f2, "fps": 24, "width": 1280, "height": 720}, "audio_sample_rate": 48000},
                    {"timeline": {"box": "c"}, "frames": 29, "video": {"file": f3, "fps": 24, "width": 1280, "height": 720}, "audio_sample_rate": 48000},
                ],
                "bridges": [],
            }
            # Without soundtrack: clamped to 4f (L-cut) and 5f (J-cut)
            xml_clamped, _ = nle_interchange.build_fcpxml(
                str(tmp), "clamped_handles", parsed_handles, manifest_h, in_frame=24, out_frame=48
            )
            root_c = ET.fromstring(xml_clamped.split("<!DOCTYPE fcpxml>\n", 1)[1])
            sb_c = root_c.find("./library/event/project/sequence/spine/asset-clip")
            self.assertEqual(sb_c.attrib["audioStart"], "400/2400s")
            self.assertEqual(sb_c.attrib["audioDuration"], "1500/2400s")  # 24 - 4 - 5 = 15f
            l_el, j_el = sb_c.findall("asset-clip")
            self.assertEqual(l_el.attrib["duration"], "400/2400s")
            self.assertEqual(j_el.attrib["duration"], "500/2400s")

            # With active soundtrack: no dialogue spillover clips emitted over soundtrack
            parsed_handles.audio_clips = [{"slot": "audio1", "in_full_video": True}]
            st_clips = [{"slot": "audio1", "path": str(tmp / st_wav), "start": 0.0, "source_start": 0.0, "duration": 3.0, "in_full_video": True}]
            xml_st, _ = nle_interchange.build_fcpxml(
                str(tmp), "soundtrack_active", parsed_handles, manifest_h,
                in_frame=24, out_frame=48, soundtrack_clips=st_clips,
            )
            root_st = ET.fromstring(xml_st.split("<!DOCTYPE fcpxml>\n", 1)[1])
            sb_st = root_st.find("./library/event/project/sequence/spine/asset-clip")
            dialogue_conns = [c for c in sb_st.findall("asset-clip") if c.attrib.get("audioRole") == "dialogue"]
            self.assertEqual(dialogue_conns, [])

    def test_range_spillover_retimed_and_reversed_neighbors_emit_timemap_and_source_bounds(self):
        """Retimed 2.0x L-cut neighbor and reversed J-cut neighbor align handles and emit <timeMap> (#583)."""
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            f1 = _touch_media(tmp, "rt_a.mp4")
            f2 = _touch_media(tmp, "rt_b.mp4")
            f3 = _touch_media(tmp, "rt_c.mp4")

            # Clip A: 60f source, trim_out=48, speed=2.0 -> 24f timeline, 12f source tail handle (= 6f timeline handle)
            # Clip B: 24f source, normal 1.0x -> [24, 48)
            # Clip C: 36f source, trim_out=24, reverse=True -> 24f timeline, 12f source head handle above src_end=24
            parsed = types.SimpleNamespace(
                boxes=[
                    types.SimpleNamespace(id="a", frames=60, name="Fast A"),
                    types.SimpleNamespace(id="b", frames=24, name="Mid B"),
                    types.SimpleNamespace(id="c", frames=36, name="Rev C"),
                ],
                tracks=None,
                placements={},
                all_bridges=[],
                bridges=[],
                overlap_switches=[],
                cut_transitions=[
                    {"before": "b", "type": "none", "frames": 0, "audio_offset": 12, "audio_crossfade": 0},
                    {"before": "c", "type": "none", "frames": 0, "audio_offset": -10, "audio_crossfade": 0},
                ],
                trim_in=[0, 0, 0],
                trim_out=[48, 24, 24],
                speed=[2.0, 1.0, 1.0],
                reverse=[False, False, True],
                audio_clips=[],
            )
            manifest = {
                "segments": [
                    {"timeline": {"box": "a"}, "frames": 60, "video": {"file": f1, "fps": 24, "width": 1280, "height": 720}, "audio_sample_rate": 48000},
                    {"timeline": {"box": "b"}, "frames": 24, "video": {"file": f2, "fps": 24, "width": 1280, "height": 720}, "audio_sample_rate": 48000},
                    {"timeline": {"box": "c"}, "frames": 36, "video": {"file": f3, "fps": 24, "width": 1280, "height": 720}, "audio_sample_rate": 48000},
                ],
                "bridges": [],
            }
            xml_text, _ = nle_interchange.build_fcpxml(
                str(tmp), "retimed_spill", parsed, manifest, in_frame=24, out_frame=48
            )
            root = ET.fromstring(xml_text.split("<!DOCTYPE fcpxml>\n", 1)[1])
            sb = root.find("./library/event/project/sequence/spine/asset-clip")
            # A's 12f source tail at 2.0x = 6f timeline L-cut; C's 12f reversed head = 10f J-cut -> B audio [6..14) = 8f
            self.assertEqual(sb.attrib["audioStart"], "600/2400s")
            self.assertEqual(sb.attrib["audioDuration"], "800/2400s")
            l_el, j_el = sb.findall("asset-clip")
            # Fast A L-cut audio: start=48f, dur=6f, timeMap 0s->48f, 6f->60f
            self.assertEqual(l_el.attrib["start"], "4800/2400s")
            self.assertEqual(l_el.attrib["duration"], "600/2400s")
            l_tpts = l_el.findall("./timeMap/timept")
            self.assertEqual(len(l_tpts), 2)
            self.assertEqual((l_tpts[0].attrib["value"], l_tpts[1].attrib["value"]), ("4800/2400s", "6000/2400s"))
            # Reversed C J-cut audio: start=24f, dur=10f, timeMap 0s->34f, 10f->24f
            self.assertEqual(j_el.attrib["start"], "2400/2400s")
            self.assertEqual(j_el.attrib["duration"], "1000/2400s")
            j_tpts = j_el.findall("./timeMap/timept")
            self.assertEqual(len(j_tpts), 2)
            self.assertEqual((j_tpts[0].attrib["value"], j_tpts[1].attrib["value"]), ("3400/2400s", "2400/2400s"))

    def test_range_soundtrack_piece_fade_keyframes_under_range_trimming(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            parsed, manifest, _ = _multitrack_fixture(tmp)
            a1 = _touch_media(tmp, "fade_st.wav")
            # Soundtrack spans [0, 96) (4.0s) with 1.0s fade-in and 1.0s fade-out, gain_db=-2.0
            soundtrack_clips = [
                {
                    "slot": "audio1",
                    "path": str(tmp / a1),
                    "start": 0.0,
                    "source_start": 0.0,
                    "duration": 4.0,
                    "gain_db": -2.0,
                    "fade_in_sec": 1.0,
                    "fade_out_sec": 1.0,
                }
            ]
            # Range [12, 84) trims 0.5s from leading fade-in and 0.5s from trailing fade-out
            xml_text, stats = nle_interchange.build_fcpxml(
                str(tmp),
                "fade_range",
                parsed,
                manifest,
                soundtrack_clips=soundtrack_clips,
                in_frame=12,
                out_frame=84,
            )
            self.assertEqual(stats["duration_frames"], 72)
            root = ET.fromstring(xml_text.split("<!DOCTYPE fcpxml>\n", 1)[1])
            st_clip = root.find(".//asset-clip[@lane='-1']")
            self.assertIsNotNone(st_clip)
            self.assertEqual(st_clip.attrib["start"], "1200/2400s")
            self.assertEqual(st_clip.attrib["duration"], "7200/2400s")
            kfs = st_clip.findall("./adjust-volume/param[@name='amount']/keyframeAnimation/keyframe")
            self.assertEqual(len(kfs), 4)
            # At trimmed start (source 12f), halfway through 1s fade-in -> intermediate gain (~ -8.02dB = -2 + 20*log10(0.5))
            self.assertEqual(kfs[0].attrib["time"], "1200/2400s")
            self.assertNotEqual(kfs[0].attrib["value"], "-96dB")
            self.assertNotEqual(kfs[0].attrib["value"], "-2dB")
            # Fade-in completes at source 24f (0.5s into sliced clip) -> full gain -2dB
            self.assertEqual(kfs[1].attrib["time"], "2400/2400s")
            self.assertEqual(kfs[1].attrib["value"], "-2dB")
            # Fade-out begins at source 72f (2.5s into sliced clip) -> full gain -2dB
            self.assertEqual(kfs[2].attrib["time"], "7200/2400s")
            self.assertEqual(kfs[2].attrib["value"], "-2dB")
            # Trimmed end at source 84f -> halfway through 1s fade-out (intermediate gain, not -96dB)
            self.assertEqual(kfs[3].attrib["time"], "8400/2400s")
            self.assertNotEqual(kfs[3].attrib["value"], "-96dB")
            self.assertNotEqual(kfs[3].attrib["value"], "-2dB")

    def test_range_mid_bridge_slicing_inserted_and_zero_time_edit(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            # 1. Mid-inserted-bridge slicing on _single_track_fixture:
            # b1 [0, 36), b2 [36, 72), inserted bridge b3 [72, 96) (24f), b3 [96, 144)
            parsed, manifest = _single_track_fixture(tmp)
            xml_ins, stats_ins = nle_interchange.build_fcpxml(
                str(tmp), "mid_ins", parsed, manifest, in_frame=80, out_frame=110
            )
            self.assertEqual(stats_ins["duration_frames"], 30)
            root_ins = ET.fromstring(xml_ins.split("<!DOCTYPE fcpxml>\n", 1)[1])
            clips_ins = root_ins.find("./library/event/project/sequence/spine").findall("asset-clip")
            self.assertEqual(len(clips_ins), 2)
            # Bridge sliced from [80, 96): source_start=8f, duration=16f, offset=0s
            self.assertEqual(clips_ins[0].attrib["offset"], "0s")
            self.assertEqual(clips_ins[0].attrib["start"], "800/2400s")
            self.assertEqual(clips_ins[0].attrib["duration"], "1600/2400s")
            # b3 sliced from [96, 110): source_start=0s, duration=14f, offset=16f
            self.assertEqual(clips_ins[1].attrib["offset"], "1600/2400s")
            self.assertEqual(clips_ins[1].attrib["start"], "0s")
            self.assertEqual(clips_ins[1].attrib["duration"], "1400/2400s")

            # 2. Mid-zero-time-edit-bridge slicing:
            # b1 (24f) + zero-time edit bridge (left=12, right=12 -> [12, 36)) + b2 (24f)
            f1 = _touch_media(tmp, "eb1.mp4")
            f2 = _touch_media(tmp, "eb2.mp4")
            fb = _touch_media(tmp, "ebr.mp4")
            edit_parsed = types.SimpleNamespace(
                boxes=[
                    types.SimpleNamespace(id="b1", frames=24, name="B1"),
                    types.SimpleNamespace(id="b2", frames=24, name="B2"),
                ],
                tracks=None,
                placements={},
                all_bridges=[{"before": "b2", "mode": "edit", "left": 12, "right": 12, "frames": 24, "bypass": False}],
                bridges=[{"before": "b2", "mode": "edit", "left": 12, "right": 12, "frames": 24, "bypass": False}],
                overlap_switches=[],
                cut_transitions=[],
                trim_in=[0, 0],
                trim_out=[None, None],
                audio_clips=[],
            )
            edit_manifest = {
                "segments": [
                    {"timeline": {"box": "b1"}, "frames": 24, "video": {"file": f1, "fps": 24, "width": 1280, "height": 720}},
                    {"timeline": {"box": "b2"}, "frames": 24, "video": {"file": f2, "fps": 24, "width": 1280, "height": 720}},
                ],
                "bridges": [
                    {"box": "b2", "frames": 24, "video": {"file": fb, "fps": 24, "width": 1280, "height": 720}},
                ],
            }
            # Spine: b1 [0, 12), edit-bridge [12, 36), b2 [36, 48) (src_start=12)
            # Slice [18, 42) -> edit-bridge [0, 18) with src_start=6, b2 [18, 24) with src_start=12
            xml_ed, stats_ed = nle_interchange.build_fcpxml(
                str(tmp), "mid_edit", edit_parsed, edit_manifest, in_frame=18, out_frame=42
            )
            self.assertEqual(stats_ed["duration_frames"], 24)
            root_ed = ET.fromstring(xml_ed.split("<!DOCTYPE fcpxml>\n", 1)[1])
            clips_ed = root_ed.find("./library/event/project/sequence/spine").findall("asset-clip")
            self.assertEqual(len(clips_ed), 2)
            self.assertEqual(clips_ed[0].attrib["offset"], "0s")
            self.assertEqual(clips_ed[0].attrib["start"], "600/2400s")
            self.assertEqual(clips_ed[0].attrib["duration"], "1800/2400s")
            self.assertEqual(clips_ed[1].attrib["offset"], "1800/2400s")
            self.assertEqual(clips_ed[1].attrib["start"], "1200/2400s")
            self.assertEqual(clips_ed[1].attrib["duration"], "600/2400s")

    def test_range_full_bounds_zero_to_total_matches_unbounded_export(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            parsed, manifest = _single_track_fixture(tmp)
            parsed.markers = [{"id": "m1", "frame": 12, "label": "M1"}, {"id": "m2", "frame": 100, "label": "M2"}]
            full_xml, full_stats = nle_interchange.build_fcpxml(str(tmp), "eq_demo", parsed, manifest)
            total = full_stats["duration_frames"]
            range_xml, range_stats = nle_interchange.build_fcpxml(
                str(tmp), "eq_demo", parsed, manifest, in_frame=0, out_frame=total
            )
            self.assertEqual(range_stats["duration_frames"], full_stats["duration_frames"])
            self.assertEqual(range_stats["clips"], full_stats["clips"])
            self.assertEqual(range_stats["transitions"], full_stats["transitions"])
            self.assertEqual(range_stats["markers"], full_stats["markers"])
            full_spine = ET.fromstring(full_xml.split("<!DOCTYPE fcpxml>\n", 1)[1]).find("./library/event/project/sequence/spine")
            range_spine = ET.fromstring(range_xml.split("<!DOCTYPE fcpxml>\n", 1)[1]).find("./library/event/project/sequence/spine")
            self.assertEqual(
                [(c.tag, c.attrib.get("offset"), c.attrib.get("start"), c.attrib.get("duration")) for c in full_spine],
                [(c.tag, c.attrib.get("offset"), c.attrib.get("start"), c.attrib.get("duration")) for c in range_spine],
            )


class BridgeProjectionMixAndStacksTests(unittest.TestCase):
    @staticmethod
    def _tc_to_frames(tc: str, fps: int = 24) -> int:
        hh, mm, ss, ff = (int(part) for part in tc.split(":"))
        return ((hh * 3600 + mm * 60 + ss) * fps) + ff

    def test_fcpxml_soundtrack_audio_mix_mute_solo_gain_and_fades(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            parsed, manifest, _ = _multitrack_fixture(tmp)
            a1 = _touch_media(tmp, "mix_a1.wav")
            a2 = _touch_media(tmp, "mix_a2.wav")
            a3 = _touch_media(tmp, "mix_a3.wav")
            soundtrack_clips = [
                {
                    "slot": "audio1",
                    "path": str(tmp / a1),
                    "start": 0.0,
                    "source_start": 0.0,
                    "duration": 4.0,
                    "solo": True,
                    "gain_db": -3.5,
                    "fade_in_sec": 0.5,
                    "fade_out_sec": 1.0,
                },
                {
                    "slot": "audio2",
                    "path": str(tmp / a2),
                    "start": 0.0,
                    "source_start": 0.0,
                    "duration": 2.0,
                    "gain_db": 2.0,
                    "fade_in_sec": 2.0,
                    "fade_out_sec": 2.0,
                },
                {
                    "slot": "audio3",
                    "path": str(tmp / a3),
                    "start": 0.0,
                    "source_start": 0.0,
                    "duration": 2.0,
                    "muted": True,
                    "solo": True,
                },
            ]
            xml_text, stats = nle_interchange.build_fcpxml(
                str(tmp), "mix_demo", parsed, manifest, soundtrack_clips=soundtrack_clips
            )
            self.assertEqual(stats["audio_clips"], 3)
            root = ET.fromstring(xml_text.split("<!DOCTYPE fcpxml>\n", 1)[1])
            audio_clips = {
                el.attrib["name"]: el
                for el in root.findall(".//spine/asset-clip/asset-clip")
                if el.attrib.get("audioRole") == "music"
            }

            # audio1: solo=True -> audible (no enabled="0"), gain -3.5dB, fade_in=12f, fade_out=24f over 96f
            el1 = audio_clips["Soundtrack (audio1)"]
            self.assertNotIn("enabled", el1.attrib)
            vol1 = el1.find("adjust-volume")
            self.assertIsNotNone(vol1)
            self.assertEqual(vol1.attrib["amount"], "-3.5dB")
            kfs1 = [(k.attrib["time"], k.attrib["value"]) for k in vol1.findall("./param[@name='amount']/keyframeAnimation/keyframe")]
            self.assertEqual(
                kfs1,
                [
                    ("0s", "-96dB"),
                    ("1200/2400s", "-3.5dB"),
                    ("7200/2400s", "-3.5dB"),
                    ("9600/2400s", "-96dB"),
                ],
            )

            # audio2: non-solo while audio1 is solo -> enabled="0", gain 2dB, fades proportionally clamped to 1s+1s
            el2 = audio_clips["Soundtrack (audio2)"]
            self.assertEqual(el2.attrib.get("enabled"), "0")
            vol2 = el2.find("adjust-volume")
            self.assertIsNotNone(vol2)
            self.assertEqual(vol2.attrib["amount"], "2dB")
            kfs2 = [(k.attrib["time"], k.attrib["value"]) for k in vol2.findall("./param[@name='amount']/keyframeAnimation/keyframe")]
            self.assertEqual(
                kfs2,
                [
                    ("0s", "-96dB"),
                    ("2400/2400s", "2dB"),
                    ("4800/2400s", "-96dB"),
                ],
            )

            # audio3: muted=True overrides solo=True -> enabled="0", no adjust-volume when gain=0 and no fades
            el3 = audio_clips["Soundtrack (audio3)"]
            self.assertEqual(el3.attrib.get("enabled"), "0")
            self.assertIsNone(el3.find("adjust-volume"))

    def test_fcpxml_stem_roles_map_soundtrack_prefix_and_audio_to_music(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            parsed, manifest = _single_track_fixture(tmp)
            s_gen = _touch_media(tmp, "stem_gen.wav")
            s_st = _touch_media(tmp, "stem_soundtrack_audio1.wav")
            s_aud = _touch_media(tmp, "stem_audio2.wav")
            s_mix = _touch_media(tmp, "stem_mix.wav")
            stems = [
                {"role": "generated", "file": s_gen, "sample_rate": 48000, "channels": 2},
                {"role": "soundtrack_audio1", "file": s_st, "sample_rate": 48000, "channels": 2},
                {"role": "audio2", "file": s_aud, "sample_rate": 48000, "channels": 2},
                {"role": "mix", "file": s_mix, "sample_rate": 48000, "channels": 2},
            ]
            xml_text, _ = nle_interchange.build_fcpxml(str(tmp), "stems_demo", parsed, manifest, stems=stems)
            root = ET.fromstring(xml_text.split("<!DOCTYPE fcpxml>\n", 1)[1])
            stem_roles = {
                el.attrib["name"]: el.attrib["audioRole"]
                for el in root.findall(".//spine/asset-clip/asset-clip")
                if el.attrib.get("name", "").startswith("Stem (")
            }
            self.assertEqual(stem_roles["Stem (generated)"], "dialogue")
            self.assertEqual(stem_roles["Stem (soundtrack_audio1)"], "music")
            self.assertEqual(stem_roles["Stem (audio2)"], "music")
            self.assertEqual(stem_roles["Stem (mix)"], "effects")

    def test_multitrack_v2_clips_and_v2_zero_time_bridges_split_across_inserted_bridge(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            f_c1 = _touch_media(tmp, "v1_c1.mp4")
            f_c2 = _touch_media(tmp, "v1_c2.mp4")
            f_v2l = _touch_media(tmp, "v2_left.mp4")
            f_v2r = _touch_media(tmp, "v2_right.mp4")
            f_v3 = _touch_media(tmp, "v3_span.mp4")
            f_br_ins = _touch_media(tmp, "br_ins_c2.mp4")
            f_br_v2 = _touch_media(tmp, "br_edit_v2r.mp4")
            parsed = SimpleNamespace(
                boxes=[
                    SimpleNamespace(id="c1", frames=48, cut=True),
                    SimpleNamespace(id="c2", frames=48, cut=True),
                    SimpleNamespace(id="v2l", frames=50, cut=True),
                    SimpleNamespace(id="v2r", frames=46, cut=True),
                    SimpleNamespace(id="v3", frames=48, cut=True),
                ],
                tracks=[
                    {"id": "t_v1", "type": "video", "name": "Video 1"},
                    {"id": "t_v2", "type": "video", "name": "Video 2"},
                    {"id": "t_v3", "type": "video", "name": "Video 3"},
                ],
                placements={
                    "c1": {"id": "c1", "track": "t_v1", "start": 0, "end": 48},
                    "c2": {"id": "c2", "track": "t_v1", "start": 48, "end": 96},
                    "v2l": {"id": "v2l", "track": "t_v2", "start": 0, "end": 50},
                    "v2r": {"id": "v2r", "track": "t_v2", "start": 50, "end": 96},
                    "v3": {"id": "v3", "track": "t_v3", "start": 24, "end": 72},
                },
                all_bridges=[
                    {"before": "c2", "mode": "insert", "frames": 24, "bypass": False},
                    {"before": "v2r", "mode": "edit", "left": 6, "right": 6, "bypass": False},
                ],
                bridges=[],
                overlap_switches=[
                    {"id": "sw1", "from": "c1", "to": "v3", "at": 36, "fade": 6, "sound": "screen"},
                ],
                cut_transitions=[],
                trim_in=[0, 0, 0, 0, 6],
                trim_out=[None, None, None, None, None],
                audio_clips=[],
            )
            manifest = {
                "segments": [
                    {"timeline": {"box": "c1"}, "frames": 48, "video": {"file": f_c1, "fps": 24, "width": 1280, "height": 720}},
                    {"timeline": {"box": "c2"}, "frames": 48, "video": {"file": f_c2, "fps": 24, "width": 1280, "height": 720}},
                    {"timeline": {"box": "v2l"}, "frames": 50, "video": {"file": f_v2l, "fps": 24, "width": 1280, "height": 720}},
                    {"timeline": {"box": "v2r"}, "frames": 46, "video": {"file": f_v2r, "fps": 24, "width": 1280, "height": 720}},
                    {"timeline": {"box": "v3"}, "frames": 54, "video": {"file": f_v3, "fps": 24, "width": 1280, "height": 720}},
                ],
                "bridges": [
                    {"box": "c2", "frames": 24, "video": {"file": f_br_ins, "fps": 24, "width": 1280, "height": 720}},
                    {"box": "v2r", "frames": 12, "video": {"file": f_br_v2, "fps": 24, "width": 1280, "height": 720}},
                ],
            }

            xml_text, stats = nle_interchange.build_fcpxml(str(tmp), "v2_split", parsed, manifest)
            self.assertEqual(stats["duration_frames"], 120)
            root = ET.fromstring(xml_text.split("<!DOCTYPE fcpxml>\n", 1)[1])
            spine_clips = list(root.find(".//spine"))
            # Spine: c1 [0..48), bridge c2 [48..72), c2 [72..120)
            self.assertEqual(len(spine_clips), 3)
            el_c1, el_br, el_c2 = spine_clips

            # V3 clip (lane="2") straddling inserted bridge at 48 must split into 2 pieces:
            # Piece 1 anchored on c1: offset=24f, start=6f, duration=24f (and owns overlap switch marker)
            # Piece 2 anchored on c2: offset=0s, start=30f, duration=24f (no duplicate overlap switch marker)
            v3_on_c1 = [e for e in el_c1.findall("asset-clip") if e.attrib.get("lane") == "2"]
            v3_on_c2 = [e for e in el_c2.findall("asset-clip") if e.attrib.get("lane") == "2"]
            self.assertEqual(len(v3_on_c1), 1)
            self.assertEqual(len(v3_on_c2), 1)
            self.assertEqual(v3_on_c1[0].attrib["offset"], "2400/2400s")
            self.assertEqual(v3_on_c1[0].attrib["start"], "600/2400s")
            self.assertEqual(v3_on_c1[0].attrib["duration"], "2400/2400s")
            self.assertEqual(len(v3_on_c1[0].findall("marker")), 1)
            self.assertEqual(v3_on_c2[0].attrib["offset"], "0s")
            self.assertEqual(v3_on_c2[0].attrib["start"], "3000/2400s")
            self.assertEqual(v3_on_c2[0].attrib["duration"], "2400/2400s")
            self.assertEqual(len(v3_on_c2[0].findall("marker")), 0)

            # V2 zero-time edit bridge ([44..56) on timeline) straddles inserted bridge at 48 -> splits into 2 pieces:
            # Piece 1 on c1: offset=44f, start=0s, duration=4f
            # Piece 2 on c2: offset=0s, start=4f, duration=8f
            v2_br_c1 = [e for e in el_c1.findall("asset-clip") if e.attrib.get("name") == "Bridge -> v2r"]
            v2_br_c2 = [e for e in el_c2.findall("asset-clip") if e.attrib.get("name") == "Bridge -> v2r"]
            self.assertEqual(len(v2_br_c1), 1)
            self.assertEqual(len(v2_br_c2), 1)
            self.assertEqual(v2_br_c1[0].attrib["offset"], "4400/2400s")
            self.assertEqual(v2_br_c1[0].attrib["start"], "0s")
            self.assertEqual(v2_br_c1[0].attrib["duration"], "400/2400s")
            self.assertEqual(v2_br_c2[0].attrib["offset"], "0s")
            self.assertEqual(v2_br_c2[0].attrib["start"], "400/2400s")
            self.assertEqual(v2_br_c2[0].attrib["duration"], "800/2400s")
            # No connected clips anchored on the inserted bridge itself
            self.assertEqual(el_br.findall("asset-clip"), [])

    def test_single_track_and_multitrack_markers_projected_across_inserted_bridges(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            # Single-track: b1=[0,36), b2=[36,72), inserted bridge 24f at 72, b3 timeline [72,120) -> output [96,144)
            parsed, manifest = _single_track_fixture(tmp)
            parsed.markers = [
                {"id": "m_cut", "frame": 72, "label": "Start of B3", "color": "#4EA1F3"},
                {"id": "m_mid", "frame": 80, "label": "Into B3", "color": "#E0605A"},
            ]
            xml_text, _ = nle_interchange.build_fcpxml(str(tmp), "st_br_markers", parsed, manifest)
            root = ET.fromstring(xml_text.split("<!DOCTYPE fcpxml>\n", 1)[1])
            spine_clips = [c for c in list(root.find(".//spine")) if c.tag == "asset-clip"]
            # b3 is index 3 (after b1, b2, bridge)
            b3_markers = spine_clips[3].findall("marker")
            self.assertEqual(len(b3_markers), 2)
            self.assertEqual(b3_markers[0].attrib["value"], "Start of B3")
            self.assertEqual(b3_markers[0].attrib["start"], "0s")
            self.assertEqual(b3_markers[1].attrib["value"], "Into B3")
            self.assertEqual(b3_markers[1].attrib["start"], "800/2400s")

            edl_text, _ = nle_interchange.build_edl(str(tmp), "st_br_markers", parsed, manifest)
            # Frame 72 -> output 96 (exact rec_in of b3) gets Resolve marker; frame 80 -> output 104 (00:00:04:08)
            self.assertIn("* |C:ResolveColorBlue |M:Start of B3 |D:1", edl_text)
            self.assertIn("* COMMENT: MARKER 00:00:04:08 [ResolveColorRed] Into B3", edl_text)

            # Multi-track with inserted bridge at 48 (24f)
            mt_parsed, mt_manifest, _ = _multitrack_fixture(tmp)
            fb = _touch_media(tmp, "mt_br_c2.mp4")
            mt_parsed.all_bridges = [{"before": "c2", "mode": "insert", "frames": 24, "bypass": False}]
            mt_parsed.cut_transitions = []
            mt_manifest["bridges"] = [{"box": "c2", "frames": 24, "video": {"file": fb, "fps": 24, "width": 1920, "height": 1080}}]
            mt_parsed.markers = [{"id": "mt_m", "frame": 60, "label": "C2 Beat", "color": "#52C48A"}]

            mt_xml, _ = nle_interchange.build_fcpxml(str(tmp), "mt_br_markers", mt_parsed, mt_manifest)
            mt_root = ET.fromstring(mt_xml.split("<!DOCTYPE fcpxml>\n", 1)[1])
            mt_spine = [c for c in list(mt_root.find(".//spine")) if c.tag == "asset-clip"]
            c2_markers = mt_spine[2].findall("marker")
            self.assertEqual(len(c2_markers), 1)
            self.assertEqual(c2_markers[0].attrib["start"], "1200/2400s")

            mt_edl, _ = nle_interchange.build_edl(str(tmp), "mt_br_markers", mt_parsed, mt_manifest)
            # 60 + 24 = 84 frames = 00:00:03:12
            self.assertIn("* COMMENT: MARKER 00:00:03:12 [ResolveColorGreen] C2 Beat", mt_edl)

    def test_soundtrack_projection_splits_around_bridges_unless_through_bridges_or_windows(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            parsed, manifest = _single_track_fixture(tmp)
            # Single-track timeline: b1=[0,36), b2=[36,72), bridge 24f at 72, b3=[72,120) -> output [96,144)
            s1 = _touch_media(tmp, "score_split.wav")
            s2 = _touch_media(tmp, "score_through.wav")
            s3 = _touch_media(tmp, "score_windows.wav")
            soundtrack_clips = [
                {
                    "slot": "audio1",
                    "path": str(tmp / s1),
                    "start": 1.0,
                    "source_start": 0.5,
                    "duration": 4.0,
                    "fade_in_sec": 0.5,
                    "fade_out_sec": 0.5,
                },
                {
                    "slot": "audio2",
                    "path": str(tmp / s2),
                    "start": 1.0,
                    "source_start": 0.5,
                    "duration": 4.0,
                    "through_bridges": True,
                },
                {
                    "slot": "audio3",
                    "path": str(tmp / s3),
                    "start": 1.0,
                    "source_start": 0.5,
                    "duration": 4.0,
                    "through_bridges": True,
                    "windows": [
                        {"box": "b1", "start": 1.0, "source_start": 0.5, "duration": 0.5},
                        {"box": "b2", "start": 1.5, "source_start": 1.0, "duration": 1.5},
                        {"box": "b3", "start": 3.0, "source_start": 3.5, "duration": 2.0},
                    ],
                },
            ]
            xml_text, _ = nle_interchange.build_fcpxml(
                str(tmp), "st_bridge_audio", parsed, manifest, soundtrack_clips=soundtrack_clips
            )
            root = ET.fromstring(xml_text.split("<!DOCTYPE fcpxml>\n", 1)[1])
            by_lane: dict[str, list[ET.Element]] = {}
            for clip_el in root.findall(".//spine/asset-clip/asset-clip"):
                if clip_el.attrib.get("audioRole") == "music":
                    by_lane.setdefault(clip_el.attrib["lane"], []).append(clip_el)

            # audio1 (lane="-1"): split into 2 pieces around bridge [72..96)
            self.assertEqual(len(by_lane["-1"]), 2)
            p1, p2 = by_lane["-1"]
            self.assertEqual(p1.attrib["start"], "1200/2400s")
            self.assertEqual(p1.attrib["duration"], "4800/2400s")
            self.assertEqual(p2.attrib["start"], "6000/2400s")
            self.assertEqual(p2.attrib["duration"], "4800/2400s")
            # Piece 1 gets fade-in only; Piece 2 gets fade-out only
            p1_kfs = [(k.attrib["time"], k.attrib["value"]) for k in p1.findall(".//keyframe")]
            p2_kfs = [(k.attrib["time"], k.attrib["value"]) for k in p2.findall(".//keyframe")]
            self.assertEqual(p1_kfs, [("1200/2400s", "-96dB"), ("2400/2400s", "0dB")])
            self.assertEqual(p2_kfs, [("9600/2400s", "0dB"), ("10800/2400s", "-96dB")])

            # audio2 (lane="-2"): through_bridges=True -> 1 continuous clip spanning 24..144 (dur 120f)
            self.assertEqual(len(by_lane["-2"]), 1)
            self.assertEqual(by_lane["-2"][0].attrib["start"], "1200/2400s")
            self.assertEqual(by_lane["-2"][0].attrib["duration"], "12000/2400s")

            # audio3 (lane="-3"): explicit windows + through_bridges=True -> coalesced to 1 continuous 120f clip
            self.assertEqual(len(by_lane["-3"]), 1)
            self.assertEqual(by_lane["-3"][0].attrib["start"], "1200/2400s")
            self.assertEqual(by_lane["-3"][0].attrib["duration"], "12000/2400s")

    def test_edl_dissolve_handle_clamping_preserves_equal_source_and_record_durations(self):
        import re

        event_re = re.compile(
            r"^\d{3}\s+\S+\s+V\s+(C|D)\s+(?:(\d{3})\s+)?(\d{2}:\d{2}:\d{2}:\d{2})\s+(\d{2}:\d{2}:\d{2}:\d{2})\s+(\d{2}:\d{2}:\d{2}:\d{2})\s+(\d{2}:\d{2}:\d{2}:\d{2})$"
        )
        for label, trim_in, expected_kind, expected_dur in (
            ("untrimmed_zero_handle", [0, 0, 0], "D", 12),
            ("partial_handle_3f", [0, 3, 0], "D", 12),
            ("full_handle_12f", [6, 12, 0], "D", 12),
        ):
            with self.subTest(label=label), tempfile.TemporaryDirectory() as td:
                tmp = Path(td)
                parsed, manifest = _single_track_fixture(tmp)
                parsed.trim_in = trim_in
                parsed.trim_out = [None, None, None]
                edl_text, stats = nle_interchange.build_edl(str(tmp), label, parsed, manifest)
                events = []
                for line in edl_text.splitlines():
                    m = event_re.match(line.strip())
                    if m:
                        kind, d_dur, s_in, s_out, r_in, r_out = m.groups()
                        si, so = self._tc_to_frames(s_in), self._tc_to_frames(s_out)
                        ri, ro = self._tc_to_frames(r_in), self._tc_to_frames(r_out)
                        self.assertGreaterEqual(si, 0)
                        self.assertGreaterEqual(ri, 0)
                        self.assertEqual(so - si, ro - ri, f"Source/record duration mismatch in line: {line}")
                        events.append((kind, int(d_dur) if d_dur else 0, si, so, ri, ro))
                self.assertEqual(len(events), 4)
                ev2 = events[1]
                self.assertEqual(ev2[0], expected_kind)
                self.assertEqual(ev2[1], expected_dur)
                self.assertEqual(stats["transitions"], 1)

        # Fallback to cut event when dissolve_dur clamps to 0
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            f1 = _touch_media(tmp, "a.mp4")
            f2 = _touch_media(tmp, "b.mp4")
            empty_tr_model = {
                "name": "zero_dissolve",
                "fps": 24.0,
                "width": 1280,
                "height": 720,
                "total_tl_frames": 48,
                "assets": [],
                "spine": [
                    {"kind": "clip", "id": "b1", "box_id": "b1", "asset_id": "r2", "name": "B1", "path": str(tmp / f1), "timeline_start": 0, "duration": 24, "source_start": 0},
                    {"kind": "clip", "id": "b2", "box_id": "b2", "asset_id": "r3", "name": "B2", "path": str(tmp / f2), "timeline_start": 24, "duration": 24, "source_start": 0},
                ],
                "connected_video": [],
                "connected_audio": [],
                "transitions": [{"before": "b2", "after_index": 0, "type": "cross_dissolve", "frames": 0, "left": 0, "right": 0, "timeline_offset": 24}],
                "overlap_switches": [],
                "markers": [],
                "track_count": 1,
            }
            orig_collect = nle_interchange._collect_interchange_model
            nle_interchange._collect_interchange_model = lambda *a, **kw: empty_tr_model
            try:
                edl_text, stats = nle_interchange.build_edl(str(tmp), "zero_dissolve", None, {})
            finally:
                nle_interchange._collect_interchange_model = orig_collect
            self.assertEqual(stats["transitions"], 0)
            self.assertNotIn(" V     D ", edl_text)
            self.assertNotIn("* COMMENT: TRANSITION", edl_text)

    def test_baked_stack_avoids_double_trimming_while_trim_only_preserves_handles(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            f1 = _touch_media(tmp, "raw_trimmed.mp4")
            f2 = _touch_media(tmp, "stack_b2.mp4")
            f3 = _touch_media(tmp, "stack_b3_freeze.mp4")
            parsed = SimpleNamespace(
                boxes=[
                    SimpleNamespace(id="b1", frames=48, cut=True),
                    SimpleNamespace(id="b2", frames=60, cut=True),
                    SimpleNamespace(id="b3", frames=48, cut=True),
                ],
                tracks=None,
                placements={},
                all_bridges=[],
                bridges=[],
                overlap_switches=[],
                cut_transitions=[],
                trim_in=[6, 12, 0],
                trim_out=[42, 48, None],
                audio_clips=[],
            )
            manifest = {
                "segments": [
                    {
                        "timeline": {"box": "b1"},
                        "frames": 48,
                        "context_frames": 0,
                        "video": {"file": f1, "fps": 24, "width": 1280, "height": 720},
                        "audio_sample_rate": 48000,
                    },
                    {
                        "stack": "b2",
                        "timeline": {"box": "b2"},
                        "frames": 36,
                        "context_frames": 0,
                        "trim_in": 12,
                        "video": {"file": f2, "fps": 24, "width": 1280, "height": 720},
                        "audio_sample_rate": 48000,
                    },
                    {
                        "stack": "b3",
                        "timeline": {"box": "b3"},
                        "frames": 24,
                        "context_frames": 0,
                        "video": {"file": f3, "fps": 24, "width": 1280, "height": 720},
                        "audio_sample_rate": 48000,
                    },
                ],
                "bridges": [],
            }
            xml_text, stats = nle_interchange.build_fcpxml(str(tmp), "stacks_demo", parsed, manifest)
            root = ET.fromstring(xml_text.split("<!DOCTYPE fcpxml>\n", 1)[1])
            assets_by_name = {a.attrib["name"]: a for a in root.findall("./resources/asset")}
            clips = list(root.find(".//spine"))

            # b1 (raw trim-only): full 48f source handle preserved, start=6f, duration=36f
            self.assertEqual(assets_by_name["Clip 1 (b1)"].attrib["duration"], "4800/2400s")
            self.assertEqual(clips[0].attrib["start"], "600/2400s")
            self.assertEqual(clips[0].attrib["duration"], "3600/2400s")

            # b2 (baked stack): NOT double-trimmed -> start=0s, duration=36f, asset duration=36f
            self.assertEqual(assets_by_name["Clip 2 (b2)"].attrib["duration"], "3600/2400s")
            self.assertEqual(clips[1].attrib["start"], "0s")
            self.assertEqual(clips[1].attrib["duration"], "3600/2400s")

            # b3 (baked freeze stack): uses baked 24f duration
            self.assertEqual(assets_by_name["Clip 3 (b3)"].attrib["duration"], "2400/2400s")
            self.assertEqual(clips[2].attrib["start"], "0s")
            self.assertEqual(clips[2].attrib["duration"], "2400/2400s")
            self.assertEqual(stats["duration_frames"], 96)

    def test_baked_stack_trim_handles_pure_python_without_stacks_import(self):
        """Padded stack trim handles must export without importing h3_continuity.stacks (pure-Python invariant)."""
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            f1 = _touch_media(tmp, "stack_b1_padded.mp4")
            f2 = _touch_media(tmp, "stack_b2_legacy.mp4")
            parsed = SimpleNamespace(
                boxes=[
                    SimpleNamespace(id="b1", frames=60, cut=True),
                    SimpleNamespace(id="b2", frames=48, cut=True),
                ],
                tracks=None,
                placements={},
                all_bridges=[],
                bridges=[],
                overlap_switches=[],
                cut_transitions=[],
                trim_in=[12, 6],
                trim_out=[48, 42],
                audio_clips=[],
            )
            manifest = {
                "segments": [
                    {
                        "stack": "b1",
                        "timeline": {"box": "b1"},
                        "frames": 36,
                        "played": 36,
                        "context_frames": 0,
                        "trim_in": 12,
                        "trim_head_handle": 12,
                        "trim_tail_handle": 6,
                        "video": {"file": f1, "frames": 54, "fps": 24, "width": 1280, "height": 720},
                        "audio_sample_rate": 48000,
                    },
                    {
                        "stack": "b2",
                        "timeline": {"box": "b2"},
                        "frames": 36,
                        "played": 36,
                        "context_frames": 0,
                        "trim_in": 6,
                        "video": {"file": f2, "fps": 24, "width": 1280, "height": 720},
                        "audio_sample_rate": 48000,
                    },
                ],
                "bridges": [],
            }
            # Block h3_continuity.stacks import even when running inside a full ComfyUI venv
            from unittest import mock
            with mock.patch.dict(sys.modules, {"h3_continuity.stacks": None}):
                xml_text, stats = nle_interchange.build_fcpxml(str(tmp), "stack_handles_pure_py", parsed, manifest)

            root = ET.fromstring(xml_text.split("<!DOCTYPE fcpxml>\n", 1)[1])
            assets_by_name = {a.attrib["name"]: a for a in root.findall("./resources/asset")}
            clips = list(root.find(".//spine"))

            # b1 (padded stack): asset duration = 12 + 36 + 6 = 54f, start = 12f, duration = 36f
            self.assertEqual(assets_by_name["Clip 1 (b1)"].attrib["duration"], "5400/2400s")
            self.assertEqual(clips[0].attrib["start"], "1200/2400s")
            self.assertEqual(clips[0].attrib["duration"], "3600/2400s")

            # b2 (legacy stack without handle fields): asset duration = 36f, start = 0s, duration = 36f
            self.assertEqual(assets_by_name["Clip 2 (b2)"].attrib["duration"], "3600/2400s")
            self.assertEqual(clips[1].attrib["start"], "0s")
            self.assertEqual(clips[1].attrib["duration"], "3600/2400s")
            self.assertEqual(stats["duration_frames"], 72)

    def test_request_export_interchange_stack_resolution_and_mix_forwarding(self):
        """Verify request_export_interchange resolves stacks outside sequence_read_lock and forwards mix fields."""
        import ast
        import contextlib
        import copy

        src_path = REPO_ROOT / "h3_continuity" / "timeline_node.py"
        src = src_path.read_text(encoding="utf-8")
        tree = ast.parse(src)
        fn_node = next(
            node for node in tree.body
            if isinstance(node, ast.FunctionDef) and node.name == "request_export_interchange"
        )
        fn_src = ast.get_source_segment(src, fn_node)
        self.assertIsNotNone(fn_src)

        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            f1 = _touch_media(tmp, "seg_001.mp4")
            f2_stack = _touch_media(tmp, "stack_b2.mp4")
            sc_file = _touch_media(tmp, "score.wav")

            lock_state = {"held": False}
            substitute_calls = []
            export_calls = []

            @contextlib.contextmanager
            def fake_read_lock(_folder):
                lock_state["held"] = True
                try:
                    yield
                finally:
                    lock_state["held"] = False

            parsed = SimpleNamespace(
                boxes=[
                    SimpleNamespace(id="b1", frames=48, cut=True),
                    SimpleNamespace(id="b2", frames=48, cut=True),
                ],
                tracks=None,
                placements={},
                all_bridges=[],
                bridges=[],
                overlap_switches=[],
                cut_transitions=[],
                trim_in=[6, 4],
                trim_out=[42, 44],
                freeze=[None, {"frames": 24, "source_frame": 0}],
                source_take=[None, None],
                audio_source_take=[None, None],
                patches=[[], []],
                layers={},
                audio_clips=[],
            )
            raw_manifest = {
                "segments": [
                    {"index": 1, "timeline": {"box": "b1"}, "frames": 48, "video": {"file": f1, "fps": 24, "width": 1280, "height": 720}},
                ],
                "bridges": [],
            }

            take_index_inits = []

            class FakeTakeIndex:
                def __init__(self, folder, *, cancelled=None):
                    self.folder = folder
                    self.cancelled = cancelled
                    take_index_inits.append((folder, cancelled))

            def fake_substitute(folder, stack_parsed, manifest, count, crf, partial=False, make=True, take_index=None):
                self.assertFalse(lock_state["held"], "stacks.substitute(make=True) must run outside sequence_read_lock")
                self.assertTrue(make)
                self.assertIsInstance(take_index, FakeTakeIndex)
                substitute_calls.append({
                    "trim_in": list(stack_parsed.trim_in),
                    "trim_out": list(stack_parsed.trim_out),
                    "take_index": take_index,
                })
                new_manifest = copy.deepcopy(manifest)
                new_manifest["segments"].append({
                    "index": 2,
                    "stack": "b2",
                    "timeline": {"box": "b2"},
                    "frames": 24,
                    "context_frames": 0,
                    "video": {"file": f2_stack, "fps": 24, "width": 1280, "height": 720},
                })
                return new_manifest, []

            fake_stacks = SimpleNamespace(
                TakeIndex=FakeTakeIndex,
                waiting=lambda folder, tl, manifest, count: [],
                _box_freeze=lambda tl, i: tl.freeze[i],
                _box_source_take=lambda tl, i: tl.source_take[i],
                _box_audio_source_take=lambda tl, i: tl.audio_source_take[i],
                _box_patches=lambda tl, i: tl.patches[i],
                _resolve_base_entry=lambda folder, tl, manifest, i, take_index=None: None,
                _active_patches=lambda folder, tl, manifest, i, main_entry, take_index=None: [],
                substitute=fake_substitute,
            )
            fake_audio_tracks = SimpleNamespace(
                MIX_KEYS=("gain_db", "fade_in_sec", "fade_out_sec", "muted", "solo"),
                marked=lambda _parsed, _ref: [
                    {
                        "slot": "audio1",
                        "file": {"filename": sc_file, "type": "output"},
                        "start": 0.0,
                        "source_start": 0.0,
                        "duration": 2.0,
                        "gain_db": -6.0,
                        "fade_in_sec": 0.25,
                        "fade_out_sec": 0.5,
                        "muted": True,
                        "solo": False,
                        "through_bridges": True,
                        "windows": [{"box": "b1", "start": 0.0, "source_start": 0.0, "duration": 1.5}],
                    }
                ],
                file_path=lambda f: str(tmp / f["filename"]),
            )

            orig_export = nle_interchange.export_interchange

            def spy_export(*args, **kwargs):
                export_calls.append(kwargs)
                return orig_export(*args, **kwargs)

            fake_service = types.ModuleType("h3_continuity.timeline_api.service")
            fake_service.authorize_sequence = lambda *a, **kw: None
            saved_service = sys.modules.get("h3_continuity.timeline_api.service")
            sys.modules["h3_continuity.timeline_api.service"] = fake_service
            nle_interchange.export_interchange = spy_export
            try:
                ns = {
                    "__package__": "h3_continuity",
                    "os": os,
                    "copy": copy,
                    "FULL_VIDEO_CRF": 16,
                    "_check_cancelled": lambda _c: None,
                    "read_request": lambda _b: (parsed, str(tmp), {"width": 1280, "height": 720}, 22),
                    "bridges": SimpleNamespace(
                        settings=lambda *a, **kw: {},
                        splice=lambda *a, **kw: [],
                        spliced=lambda *a, **kw: [],
                    ),
                    "continuity": SimpleNamespace(sequence_read_lock=fake_read_lock),
                    "store": SimpleNamespace(
                        load_manifest=lambda _f: raw_manifest,
                        align=lambda _m, _ids: None,
                        placed=lambda m, c: [e for e in m["segments"] if 1 <= int(e.get("index", 1)) <= c],
                    ),
                    "stacks": fake_stacks,
                    "audio_tracks": fake_audio_tracks,
                    "_invalidate_disk_bytes_cache": lambda _f: None,
                    "_view": lambda n, fn, sz: {"filename": fn, "subfolder": n, "size": sz},
                }
                exec(fn_src, ns)
                resp = ns["request_export_interchange"]({"name": "demo", "format": "fcpxml"})
            finally:
                nle_interchange.export_interchange = orig_export
                if saved_service is None:
                    sys.modules.pop("h3_continuity.timeline_api.service", None)
                else:
                    sys.modules["h3_continuity.timeline_api.service"] = saved_service

            self.assertTrue(resp["ok"], resp)
            self.assertEqual(len(substitute_calls), 1)
            # Trim-only box b1 has trim cleared during stack resolution; frozen box b2 retains its trim
            self.assertEqual(substitute_calls[0]["trim_in"], [0, 4])
            self.assertEqual(substitute_calls[0]["trim_out"], [None, 44])
            # All audio-mix-1 + through_bridges + windows fields forwarded
            self.assertEqual(len(export_calls), 1)
            sc_forwarded = export_calls[0]["soundtrack_clips"][0]
            self.assertEqual(sc_forwarded["gain_db"], -6.0)
            self.assertEqual(sc_forwarded["fade_in_sec"], 0.25)
            self.assertEqual(sc_forwarded["fade_out_sec"], 0.5)
            self.assertIs(sc_forwarded["muted"], True)
            self.assertIs(sc_forwarded["solo"], False)
            self.assertIs(sc_forwarded["through_bridges"], True)
            self.assertEqual(len(sc_forwarded["windows"]), 1)

    def test_real_audio_windows_trimmed_single_track_and_overlapping_multitrack(self):
        """Real audio_windows.resolve(clip, rules.audio_box_spans(parsed)) on trimmed single-track and overlapping multi-track."""
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            f1 = _touch_media(tmp, "st_b1.mp4")
            f2 = _touch_media(tmp, "st_b2.mp4")
            sc_file = _touch_media(tmp, "score_real.wav")

            # 1) Trimmed single-track: b1 (frames=48, trim_in=6, trim_out=42 -> vis=36f),
            #    b2 (frames=48, trim_in=12, trim_out=None -> vis=36f). Total output = 72f (3.0s).
            st_parsed = SimpleNamespace(
                boxes=[
                    SimpleNamespace(id="b1", frames=48, cut=True),
                    SimpleNamespace(id="b2", frames=48, cut=True),
                ],
                tracks=None,
                placements={},
                all_bridges=[],
                bridges=[],
                overlap_switches=[],
                cut_transitions=[],
                trim_in=[6, 12],
                trim_out=[42, None],
                freeze=[None, None],
                exact=[True, True],
                imported=[],
                audio_clips=[],
            )
            st_manifest = {
                "segments": [
                    {"index": 1, "timeline": {"box": "b1"}, "frames": 48, "video": {"file": f1, "fps": 24, "width": 1280, "height": 720}},
                    {"index": 2, "timeline": {"box": "b2"}, "frames": 48, "video": {"file": f2, "fps": 24, "width": 1280, "height": 720}},
                ],
                "bridges": [],
            }
            box_spans = rules.audio_box_spans(st_parsed)
            # Capture box_windows on the untrimmed spans, then resolve
            raw_clip = {"slot": "audio1", "start": 0.0, "source_start": 0.0, "duration": 3.0}
            raw_clip["box_windows"] = audio_windows.capture(raw_clip, box_spans, {"file": sc_file})
            resolved_wins = audio_windows.resolve(raw_clip, box_spans)
            self.assertEqual(len(resolved_wins), 2)

            xml_text, _ = nle_interchange.build_fcpxml(
                str(tmp),
                "real_st_windows",
                st_parsed,
                st_manifest,
                soundtrack_clips=[{
                    "slot": "audio1",
                    "path": str(tmp / sc_file),
                    "start": 0.0,
                    "source_start": 0.0,
                    "duration": 3.0,
                    "windows": resolved_wins,
                }],
            )
            root = ET.fromstring(xml_text.split("<!DOCTYPE fcpxml>\n", 1)[1])
            aud_els = [
                el for el in root.findall(".//spine/asset-clip/asset-clip")
                if el.attrib.get("audioRole") == "music"
            ]
            # b1: captured [0..48f) ∩ visible [6..42f) = [6..42f) -> source_start=6f (0.25s), dur=36f
            # b2: captured [0..36f) ∩ visible [12..48f) = [12..36f) -> source_start=48f (2.0s), dur=24f
            self.assertEqual(len(aud_els), 2)
            self.assertEqual(aud_els[0].attrib["start"], "600/2400s")
            self.assertEqual(aud_els[0].attrib["duration"], "3600/2400s")
            self.assertEqual(aud_els[1].attrib["start"], "4800/2400s")
            self.assertEqual(aud_els[1].attrib["duration"], "2400/2400s")

            # 2) Overlapping multi-track with negative base_start:
            #    V1 c1 at [0..48) with trim_in=6 (base_start = -0.25s, played=54f)
            #    V2 v2 at [24..72) with trim_in=0 (base_start = 1.0s, played=48f) -> V2 wins [24..48)
            fc1 = _touch_media(tmp, "mt_c1.mp4")
            fv2 = _touch_media(tmp, "mt_v2.mp4")
            mt_parsed = SimpleNamespace(
                boxes=[
                    SimpleNamespace(id="c1", frames=54, cut=True),
                    SimpleNamespace(id="v2", frames=48, cut=True),
                ],
                tracks=[
                    {"id": "t_v1", "type": "video", "name": "Video 1"},
                    {"id": "t_v2", "type": "video", "name": "Video 2"},
                ],
                placements={
                    "c1": {"id": "c1", "track": "t_v1", "start": 0, "end": 48},
                    "v2": {"id": "v2", "track": "t_v2", "start": 24, "end": 72},
                },
                all_bridges=[],
                bridges=[],
                overlap_switches=[],
                cut_transitions=[],
                trim_in=[6, 0],
                trim_out=[None, None],
                freeze=[None, None],
                exact=[True, True],
                imported=[],
                audio_clips=[],
            )
            mt_manifest = {
                "segments": [
                    {"index": 1, "timeline": {"box": "c1"}, "frames": 54, "video": {"file": fc1, "fps": 24, "width": 1280, "height": 720}},
                    {"index": 2, "timeline": {"box": "v2"}, "frames": 48, "video": {"file": fv2, "fps": 24, "width": 1280, "height": 720}},
                ],
                "bridges": [],
            }
            mt_box_spans = rules.audio_box_spans(mt_parsed)
            self.assertLess(mt_box_spans[0]["start"], 0.0, "trimmed V1 clip at t=0 must have negative base_start")
            mt_clip = {"slot": "audio1", "start": 0.0, "source_start": 0.0, "duration": 3.0}
            mt_clip["box_windows"] = audio_windows.capture(mt_clip, mt_box_spans, {"file": sc_file})
            mt_resolved = audio_windows.resolve(mt_clip, mt_box_spans)
            self.assertEqual(len(mt_resolved), 2)

            mt_xml, _ = nle_interchange.build_fcpxml(
                str(tmp),
                "real_mt_windows",
                mt_parsed,
                mt_manifest,
                soundtrack_clips=[{
                    "slot": "audio1",
                    "path": str(tmp / sc_file),
                    "start": 0.0,
                    "source_start": 0.0,
                    "duration": 3.0,
                    "windows": mt_resolved,
                }],
            )
            mt_root = ET.fromstring(mt_xml.split("<!DOCTYPE fcpxml>\n", 1)[1])
            mt_aud = [
                el for el in mt_root.findall(".//spine//asset-clip")
                if el.attrib.get("lane") == "-1"
            ]
            # c1 owns [0..24f) (src 0..24f) and v2 owns [24..72f) (src 24..72f) -> coalesced to ONE 72f clip, NO overlap!
            self.assertEqual(len(mt_aud), 1)
            self.assertEqual(mt_aud[0].attrib["start"], "0s")
            self.assertEqual(mt_aud[0].attrib["duration"], "7200/2400s")

    def test_superseded_rest_segment_after_store_align_does_not_shadow_baked_stack(self):
        """Superseded trailing rest segment for the same box must never shadow a freshly baked stack."""
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            f_old = _touch_media(tmp, "seg_old_rest.mp4")
            f_stack = _touch_media(tmp, "stack_b1.mp4")
            parsed = SimpleNamespace(
                boxes=[SimpleNamespace(id="b1", frames=48, cut=True)],
                tracks=None,
                placements={},
                all_bridges=[],
                bridges=[],
                overlap_switches=[],
                cut_transitions=[],
                trim_in=[6],
                trim_out=[42],
                audio_clips=[],
            )
            # Simulate manifest after store.align + stacks.substitute:
            # index=1 is the freshly baked stack; index=2 is the superseded raw `rest` segment for the same box!
            manifest = {
                "segments": [
                    {
                        "index": 1,
                        "stack": "b1",
                        "timeline": {"box": "b1"},
                        "frames": 36,
                        "context_frames": 0,
                        "trim_in": 6,
                        "video": {"file": f_stack, "fps": 24, "width": 1280, "height": 720},
                    },
                    {
                        "index": 2,
                        "timeline": {"box": "b1"},
                        "frames": 48,
                        "context_frames": 0,
                        "video": {"file": f_old, "fps": 24, "width": 1280, "height": 720},
                    },
                ],
                "bridges": [],
            }
            xml_text, _ = nle_interchange.build_fcpxml(str(tmp), "rest_shadow", parsed, manifest)
            root = ET.fromstring(xml_text.split("<!DOCTYPE fcpxml>\n", 1)[1])
            media_rep = root.find("./resources/asset/media-rep")
            self.assertIsNotNone(media_rep)
            self.assertIn("stack_b1.mp4", media_rep.attrib["src"])
            self.assertNotIn("seg_old_rest.mp4", media_rep.attrib["src"])
            spine_clip = root.find(".//spine/asset-clip")
            self.assertEqual(spine_clip.attrib["start"], "0s")
            self.assertEqual(spine_clip.attrib["duration"], "3600/2400s")

    def test_adjacent_multitrack_inserted_bridges_coalesce_with_through_bridges(self):
        """Two inserted bridges at the same timeline frame coalesce so through_bridges=True stays continuous."""
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            fc1 = _touch_media(tmp, "c1.mp4")
            fc2 = _touch_media(tmp, "c2.mp4")
            fv2a = _touch_media(tmp, "v2a.mp4")
            fv2b = _touch_media(tmp, "v2b.mp4")
            fbr1 = _touch_media(tmp, "br_c2.mp4")
            fbr2 = _touch_media(tmp, "br_v2b.mp4")
            sc_file = _touch_media(tmp, "score_adj.wav")

            parsed = SimpleNamespace(
                boxes=[
                    SimpleNamespace(id="c1", frames=48, cut=True),
                    SimpleNamespace(id="c2", frames=48, cut=True),
                    SimpleNamespace(id="v2a", frames=48, cut=True),
                    SimpleNamespace(id="v2b", frames=48, cut=True),
                ],
                tracks=[
                    {"id": "t_v1", "type": "video", "name": "Video 1"},
                    {"id": "t_v2", "type": "video", "name": "Video 2"},
                ],
                placements={
                    "c1": {"id": "c1", "track": "t_v1", "start": 0, "end": 48},
                    "c2": {"id": "c2", "track": "t_v1", "start": 48, "end": 96},
                    "v2a": {"id": "v2a", "track": "t_v2", "start": 0, "end": 48},
                    "v2b": {"id": "v2b", "track": "t_v2", "start": 48, "end": 96},
                },
                all_bridges=[
                    {"before": "c2", "mode": "insert", "frames": 24, "bypass": False},
                    {"before": "v2b", "mode": "insert", "frames": 12, "bypass": False},
                ],
                bridges=[
                    {"before": "c2", "mode": "insert", "frames": 24, "bypass": False},
                    {"before": "v2b", "mode": "insert", "frames": 12, "bypass": False},
                ],
                overlap_switches=[],
                cut_transitions=[],
                trim_in=[0, 0, 0, 0],
                trim_out=[None, None, None, None],
                freeze=[None, None, None, None],
                exact=[True, True, True, True],
                imported=[],
                audio_clips=[],
            )
            manifest = {
                "segments": [
                    {"index": 1, "timeline": {"box": "c1"}, "frames": 48, "video": {"file": fc1, "fps": 24, "width": 1280, "height": 720}},
                    {"index": 2, "timeline": {"box": "c2"}, "frames": 48, "video": {"file": fc2, "fps": 24, "width": 1280, "height": 720}},
                    {"index": 3, "timeline": {"box": "v2a"}, "frames": 48, "video": {"file": fv2a, "fps": 24, "width": 1280, "height": 720}},
                    {"index": 4, "timeline": {"box": "v2b"}, "frames": 48, "video": {"file": fv2b, "fps": 24, "width": 1280, "height": 720}},
                ],
                "bridges": [
                    {"box": "c2", "frames": 24, "video": {"file": fbr1, "fps": 24, "width": 1280, "height": 720}},
                    {"box": "v2b", "frames": 12, "video": {"file": fbr2, "fps": 24, "width": 1280, "height": 720}},
                ],
            }
            mt_spans = rules.audio_box_spans(parsed)
            clip_def = {"slot": "audio1", "start": 0.0, "source_start": 0.0, "duration": 4.0, "through_bridges": True}
            wins = audio_windows.resolve(clip_def, mt_spans)

            xml_text, stats = nle_interchange.build_fcpxml(
                str(tmp),
                "adj_bridges",
                parsed,
                manifest,
                soundtrack_clips=[{
                    "slot": "audio1",
                    "path": str(tmp / sc_file),
                    "start": 0.0,
                    "source_start": 0.0,
                    "duration": 4.0,
                    "through_bridges": True,
                    "windows": wins,
                }],
            )
            # Total output = 48 + 24 + 12 + 48 = 132 frames
            self.assertEqual(stats["duration_frames"], 132)
            root = ET.fromstring(xml_text.split("<!DOCTYPE fcpxml>\n", 1)[1])
            aud_els = [
                el for el in root.findall(".//spine//asset-clip")
                if el.attrib.get("lane") == "-1"
            ]
            # Must coalesce into ONE continuous 132f audio clip bridging both adjacent inserts (24f + 12f = 36f)!
            self.assertEqual(len(aud_els), 1)
            self.assertEqual(aud_els[0].attrib["start"], "0s")
            self.assertEqual(aud_els[0].attrib["duration"], "13200/2400s")

    def test_split_soundtrack_fades_clamp_to_total_span_with_intermediate_db_keyframes(self):
        """Split soundtrack fades clamp once to total projected span and emit exact intermediate dB keyframes."""
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            parsed, manifest = _single_track_fixture(tmp)
            # Single-track: b1=[0..36), b2=[36..72), inserted bridge [72..96) (1s), b3=[96..144) (2s)
            # Soundtrack at start=2.0s (48f) dur=3.0s (72f) splits into:
            #   Piece 1: output [48..72) = [2.0s..3.0s] (dur 1.0s)
            #   Bridge gap: [72..96) = [3.0s..4.0s]
            #   Piece 2: output [96..144) = [4.0s..6.0s] (dur 2.0s)
            # Total projected span = [2.0s..6.0s] (4.0s). With fade_in_sec=2.0s, fade_in spans [2.0s..4.0s]:
            #   Piece 1 [2.0s..3.0s] ramps from 0 (-96dB) to 0.5 (-6.0206dB), NOT clamped to Piece 1's 1.0s!
            #   Piece 2 [4.0s..6.0s] starts at t=4.0s (ramp=1.0 -> 0dB), no fade keyframes!
            sc_file = _touch_media(tmp, "score_split_fade.wav")
            xml_text, _ = nle_interchange.build_fcpxml(
                str(tmp),
                "split_fade_demo",
                parsed,
                manifest,
                soundtrack_clips=[{
                    "slot": "audio1",
                    "path": str(tmp / sc_file),
                    "start": 2.0,
                    "source_start": 0.0,
                    "duration": 3.0,
                    "fade_in_sec": 2.0,
                    "fade_out_sec": 0.0,
                }],
            )
            root = ET.fromstring(xml_text.split("<!DOCTYPE fcpxml>\n", 1)[1])
            aud_els = [
                el for el in root.findall(".//spine//asset-clip")
                if el.attrib.get("lane") == "-1"
            ]
            self.assertEqual(len(aud_els), 2)
            p1_kfs = [(k.attrib["time"], k.attrib["value"]) for k in aud_els[0].findall(".//keyframe")]
            self.assertEqual(p1_kfs, [("0s", "-96dB"), ("2400/2400s", "-6.0206dB")])
            self.assertIsNone(aud_els[1].find("adjust-volume"))

    def test_unrendered_patch_on_trimmed_clip_preserves_raw_handles_and_checks_waiting(self):
        """Unrendered/stale non-bypassed patch on a trimmed clip must not bake a trim-only stack; waiting short-circuits."""
        import ast
        import contextlib
        import copy

        src_path = REPO_ROOT / "h3_continuity" / "timeline_node.py"
        src = src_path.read_text(encoding="utf-8")
        tree = ast.parse(src)
        fn_node = next(
            node for node in tree.body
            if isinstance(node, ast.FunctionDef) and node.name == "request_export_interchange"
        )
        fn_src = ast.get_source_segment(src, fn_node)
        self.assertIsNotNone(fn_src)

        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            f1 = _touch_media(tmp, "raw_trimmed_patch.mp4")

            @contextlib.contextmanager
            def fake_read_lock(_folder):
                yield

            parsed = SimpleNamespace(
                boxes=[SimpleNamespace(id="b1", frames=48, cut=True)],
                tracks=None,
                placements={},
                all_bridges=[],
                bridges=[],
                overlap_switches=[],
                cut_transitions=[],
                trim_in=[6],
                trim_out=[42],
                freeze=[None],
                source_take=[None],
                audio_source_take=[None],
                # Non-bypassed but UNRENDERED patch -> _active_patches returns []
                patches=[[{"id": "p1", "kind": "ai_chunk", "bypass": False, "in_frame": 6, "out_frame": 24}]],
                layers={"b1": []},
                audio_clips=[],
            )
            raw_manifest = {
                "segments": [
                    {"index": 1, "timeline": {"box": "b1"}, "frames": 48, "video": {"file": f1, "fps": 24, "width": 1280, "height": 720}},
                ],
                "bridges": [],
            }

            substitute_called = []
            waiting_result = []

            class FakeTakeIndex:
                def __init__(self, folder, *, cancelled=None):
                    self.folder = folder
                    self.cancelled = cancelled

            def fake_substitute(*args, **kwargs):
                substitute_called.append((args, kwargs))
                return raw_manifest, []

            fake_stacks = SimpleNamespace(
                TakeIndex=FakeTakeIndex,
                waiting=lambda folder, tl, manifest, count: list(waiting_result),
                _box_freeze=lambda tl, i: tl.freeze[i],
                _box_source_take=lambda tl, i: tl.source_take[i],
                _box_audio_source_take=lambda tl, i: tl.audio_source_take[i],
                _box_patches=lambda tl, i: tl.patches[i],
                _resolve_base_entry=lambda folder, tl, manifest, i, take_index=None: (folder, manifest["segments"][0]),
                _active_patches=lambda folder, tl, manifest, i, main_entry, take_index=None: [],
                substitute=fake_substitute,
            )

            fake_service = types.ModuleType("h3_continuity.timeline_api.service")
            fake_service.authorize_sequence = lambda *a, **kw: None
            saved_service = sys.modules.get("h3_continuity.timeline_api.service")
            sys.modules["h3_continuity.timeline_api.service"] = fake_service
            try:
                ns = {
                    "__package__": "h3_continuity",
                    "os": os,
                    "copy": copy,
                    "FULL_VIDEO_CRF": 16,
                    "_check_cancelled": lambda _c: None,
                    "read_request": lambda _b: (parsed, str(tmp), {"width": 1280, "height": 720}, 22),
                    "bridges": SimpleNamespace(
                        settings=lambda *a, **kw: {},
                        splice=lambda *a, **kw: [],
                        spliced=lambda *a, **kw: [],
                    ),
                    "continuity": SimpleNamespace(sequence_read_lock=fake_read_lock),
                    "store": SimpleNamespace(
                        load_manifest=lambda _f: raw_manifest,
                        align=lambda _m, _ids: None,
                        placed=lambda m, c: [e for e in m["segments"] if 1 <= int(e.get("index", 1)) <= c],
                    ),
                    "stacks": fake_stacks,
                    "audio_tracks": SimpleNamespace(MIX_KEYS=(), marked=lambda *a, **kw: []),
                    "_invalidate_disk_bytes_cache": lambda _f: None,
                    "_view": lambda n, fn, sz: {"filename": fn, "subfolder": n, "size": sz},
                }
                exec(fn_src, ns)

                # Case 1: unrendered patch + empty layers list -> stacks.substitute NOT called; raw trimmed handles kept
                resp = ns["request_export_interchange"]({"name": "demo", "format": "fcpxml"})
                self.assertTrue(resp["ok"], resp)
                self.assertEqual(substitute_called, [], "unrendered patch must not trigger trim-only stack baking")

                # Case 2: stacks.waiting returns a note -> fails early before stacks.substitute
                waiting_result.append("Clip 1's video Layer 2 has no take yet.")
                resp_wait = ns["request_export_interchange"]({"name": "demo", "format": "fcpxml"})
                self.assertFalse(resp_wait["ok"])
                self.assertIn("no take yet", resp_wait["error"])
                self.assertEqual(substitute_called, [])
            finally:
                if saved_service is None:
                    sys.modules.pop("h3_continuity.timeline_api.service", None)
                else:
                    sys.modules["h3_continuity.timeline_api.service"] = saved_service

    def test_fcpxml_dtd_audio_role_and_single_adjust_blend_before_markers(self):
        """FCPXML 1.11 DTD: connected audio uses audioRole; connected video emits a single adjust-blend before markers."""
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            parsed, manifest, soundtrack_clips = _multitrack_fixture(tmp)
            # Add a second faded overlap switch on the same V2 clip c3 to verify single <adjust-blend> before <marker>
            parsed.overlap_switches.append(
                {"id": "sw2", "from": "c1", "to": "c3", "at": 48, "fade": 4, "sound": "screen"}
            )
            xml_text, _ = nle_interchange.build_fcpxml(
                str(tmp),
                "dtd_check",
                parsed,
                manifest,
                soundtrack_clips=soundtrack_clips,
            )
            root = ET.fromstring(xml_text.split("<!DOCTYPE fcpxml>\n", 1)[1])
            connected = root.findall(".//spine/asset-clip/asset-clip")
            v2_clip = next(c for c in connected if c.attrib.get("lane") == "1")
            children = list(v2_clip)
            blend_indices = [i for i, ch in enumerate(children) if ch.tag == "adjust-blend"]
            marker_indices = [i for i, ch in enumerate(children) if ch.tag == "marker"]
            self.assertEqual(len(blend_indices), 1, "FCPXML 1.11 DTD allows at most one <adjust-blend> per clip")
            self.assertEqual(len(marker_indices), 2)
            self.assertLess(
                blend_indices[0],
                min(marker_indices),
                f"<adjust-blend> must precede <marker> children: {[ch.tag for ch in children]}",
            )
            aud_clip = next(c for c in connected if c.attrib.get("lane") == "-1")
            self.assertEqual(aud_clip.attrib.get("audioRole"), "music")
            self.assertNotIn("role", aud_clip.attrib)

    def test_export_interchange_supports_otio_and_zip_formats_atomically(self):
        import zipfile

        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            parsed, manifest, soundtrack_clips = _multitrack_fixture(tmp)
            soundtrack_clips[0]["volume_keyframes"] = [
                {"t_sec": 0.0, "gain_db": -6.0},
                {"t_sec": 2.0, "gain_db": 0.0},
            ]
            res_otio = nle_interchange.export_interchange(
                str(tmp),
                "multi_demo",
                parsed,
                manifest,
                fmt="otio",
                soundtrack_clips=soundtrack_clips,
            )
            self.assertEqual(res_otio["format"], "otio")
            self.assertTrue(Path(res_otio["path"]).is_file())
            otio_doc = json.loads(Path(res_otio["path"]).read_text(encoding="utf-8"))
            self.assertEqual(otio_doc["OTIO_SCHEMA"], "Timeline.1")
            self.assertEqual(len([t for t in otio_doc["tracks"]["children"] if t["kind"] == "Video"]), 2)

            res_zip = nle_interchange.export_interchange(
                str(tmp),
                "multi_demo",
                parsed,
                manifest,
                fmt="zip",
                soundtrack_clips=soundtrack_clips,
                include_media=True,
            )
            self.assertEqual(res_zip["format"], "zip")
            self.assertTrue(Path(res_zip["path"]).is_file())
            self.assertEqual(res_zip["bundled_media_files"], 4)
            with zipfile.ZipFile(res_zip["path"], "r") as zf:
                names = set(zf.namelist())
                self.assertIn("multi_demo.fcpxml", names)
                self.assertIn("multi_demo.otio", names)
                self.assertIn("multi_demo.edl", names)
                self.assertIn("multi_demo.srt", names)
                self.assertIn("media/manifest.json", names)
                mp4_infos = [i for i in zf.infolist() if i.filename.startswith("media/") and i.filename.endswith(".mp4")]
                wav_infos = [i for i in zf.infolist() if i.filename.startswith("media/") and i.filename.endswith(".wav")]
                self.assertTrue(mp4_infos and all(i.compress_type == zipfile.ZIP_STORED for i in mp4_infos))
                self.assertTrue(wav_infos and all(i.compress_type == zipfile.ZIP_DEFLATED for i in wav_infos))


class RetimedFCPXMLAndEDLTests(unittest.TestCase):
    @staticmethod
    def _tc_to_frames(tc: str, fps: int = 24) -> int:
        hh, mm, ss, ff = (int(p) for p in tc.split(":"))
        return ((hh * 3600) + (mm * 60) + ss) * fps + ff

    @staticmethod
    def _make_two_clip_fixture(
        tmp: Path,
        *,
        frames=(48, 60),
        trim_in=(0, 0),
        trim_out=(None, None),
        speed=(1.0, 1.0),
        reverse=(False, False),
        cut_transitions=None,
    ):
        f1 = _touch_media(tmp, "ret_a.mp4")
        f2 = _touch_media(tmp, "ret_b.mp4")
        parsed = types.SimpleNamespace(
            boxes=[
                types.SimpleNamespace(id="a", frames=frames[0], name="Clip A"),
                types.SimpleNamespace(id="b", frames=frames[1], name="Clip B"),
            ],
            tracks=None,
            placements={},
            all_bridges=[],
            bridges=[],
            overlap_switches=[],
            cut_transitions=cut_transitions or [],
            trim_in=list(trim_in),
            trim_out=list(trim_out),
            speed=list(speed),
            reverse=list(reverse),
            audio_clips=[],
        )
        manifest = {
            "segments": [
                {
                    "timeline": {"box": "a"},
                    "frames": frames[0],
                    "video": {"file": f1, "fps": 24, "width": 1280, "height": 720},
                    "audio_sample_rate": 48000,
                },
                {
                    "timeline": {"box": "b"},
                    "frames": frames[1],
                    "video": {"file": f2, "fps": 24, "width": 1280, "height": 720},
                    "audio_sample_rate": 48000,
                },
            ],
            "bridges": [],
        }
        return parsed, manifest

    def test_fcpxml_retimed_2x_j_cut_scales_audio_offsets_to_source_frames(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            # Clip B: 60 source frames, trim_in=12 -> source_duration=48, @ 2.0x -> duration=24.
            # J-cut -6f shifts audioStart by -12 source frames (12 -> 0) and spans 60 source frames.
            parsed, manifest = self._make_two_clip_fixture(
                tmp,
                frames=(48, 60),
                trim_in=(0, 12),
                trim_out=(48, 60),
                speed=(1.0, 2.0),
                cut_transitions=[{"before": "b", "type": "cut", "frames": 0, "audio_offset": -6, "audio_crossfade": 4}],
            )
            xml_text, _ = nle_interchange.build_fcpxml(str(tmp), "retime_2x_jcut", parsed, manifest)
            root = ET.fromstring(xml_text.split("<!DOCTYPE fcpxml>\n", 1)[1])
            clips = root.findall(".//spine/asset-clip")
            self.assertEqual(len(clips), 2)
            cb = clips[1]
            self.assertEqual(cb.attrib["start"], "1200/2400s")
            self.assertEqual(cb.attrib["duration"], "2400/2400s")
            self.assertEqual(cb.attrib["audioStart"], "0s")
            self.assertEqual(cb.attrib["audioDuration"], "6000/2400s")
            tm = cb.find("timeMap")
            self.assertIsNotNone(tm)
            pts = tm.findall("timept")
            self.assertEqual((pts[0].attrib["time"], pts[0].attrib["value"]), ("0s", "1200/2400s"))
            self.assertEqual((pts[1].attrib["time"], pts[1].attrib["value"]), ("2400/2400s", "6000/2400s"))

    def test_fcpxml_retimed_half_speed_l_cut_scales_and_clamps_to_source_frames(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            # Case 1: Clip A @ 0.5x with tail handle (source_frames=60, trim_out=48 -> 12f handle)
            # +8f L-cut extends source audio by +4f -> audioDuration=52f.
            parsed, manifest = self._make_two_clip_fixture(
                tmp,
                frames=(60, 48),
                trim_in=(0, 0),
                trim_out=(48, 48),
                speed=(0.5, 1.0),
                cut_transitions=[{"before": "b", "type": "cut", "frames": 0, "audio_offset": 8}],
            )
            xml_text, _ = nle_interchange.build_fcpxml(str(tmp), "retime_half_lcut", parsed, manifest)
            root = ET.fromstring(xml_text.split("<!DOCTYPE fcpxml>\n", 1)[1])
            ca = root.findall(".//spine/asset-clip")[0]
            self.assertEqual(ca.attrib["duration"], "9600/2400s")
            self.assertEqual(ca.attrib["audioStart"], "0s")
            self.assertEqual(ca.attrib["audioDuration"], "5200/2400s")

            # Case 2: Clip A @ 0.5x without tail handle (source_frames=48, trim_out=48) -> clamped to 48f.
            parsed_clamped, manifest_clamped = self._make_two_clip_fixture(
                tmp,
                frames=(48, 48),
                trim_in=(0, 0),
                trim_out=(48, 48),
                speed=(0.5, 1.0),
                cut_transitions=[{"before": "b", "type": "cut", "frames": 0, "audio_offset": 8}],
            )
            xml_clamped, _ = nle_interchange.build_fcpxml(
                str(tmp), "retime_half_lcut_clamped", parsed_clamped, manifest_clamped
            )
            root_clamped = ET.fromstring(xml_clamped.split("<!DOCTYPE fcpxml>\n", 1)[1])
            ca_clamped = root_clamped.findall(".//spine/asset-clip")[0]
            self.assertEqual(ca_clamped.attrib["audioStart"], "0s")
            self.assertEqual(ca_clamped.attrib["audioDuration"], "4800/2400s")

    def test_fcpxml_reversed_jl_splits_invert_boundaries_clamp_and_mute_on_eclipse(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            # Clip A: reversed 1.0x, source_frames=72, [12, 60) (src_dur=48); L-cut +8f extends tail into [4, 60) -> 56f.
            # Clip B: reversed 2.0x, source_frames=72, [12, 60) (src_dur=48, dur=24); J-cut -4f extends head into [12, 68) -> 56f.
            parsed_l, manifest_l = self._make_two_clip_fixture(
                tmp,
                frames=(72, 72),
                trim_in=(12, 12),
                trim_out=(60, 60),
                speed=(1.0, 2.0),
                reverse=(True, True),
                cut_transitions=[{"before": "b", "type": "cut", "frames": 0, "audio_offset": 8}],
            )
            xml_l, _ = nle_interchange.build_fcpxml(str(tmp), "rev_lcut", parsed_l, manifest_l)
            root_l = ET.fromstring(xml_l.split("<!DOCTYPE fcpxml>\n", 1)[1])
            ca_l, cb_l = root_l.findall(".//spine/asset-clip")
            # Clip A (reversed 1.0x, ao_out=+8): lower boundary 12 - 8 = 4, upper = 60 -> dur 56
            self.assertEqual(ca_l.attrib["audioStart"], "400/2400s")
            self.assertEqual(ca_l.attrib["audioDuration"], "5600/2400s")
            # Clip B (reversed 2.0x, ao_in=+8 -> +16 src): lower = 12, upper = 60 - 16 = 44 -> dur 32
            self.assertEqual(cb_l.attrib["audioStart"], "1200/2400s")
            self.assertEqual(cb_l.attrib["audioDuration"], "3200/2400s")

            # J-cut -4f on reversed 2.0x Clip B (ao_in=-4 -> -8 src): upper = 60 - (-8) = 68, lower = 12 -> dur 56
            parsed_j, manifest_j = self._make_two_clip_fixture(
                tmp,
                frames=(72, 72),
                trim_in=(12, 12),
                trim_out=(60, 60),
                speed=(1.0, 2.0),
                reverse=(True, True),
                cut_transitions=[{"before": "b", "type": "cut", "frames": 0, "audio_offset": -4}],
            )
            xml_j, _ = nle_interchange.build_fcpxml(str(tmp), "rev_jcut", parsed_j, manifest_j)
            root_j = ET.fromstring(xml_j.split("<!DOCTYPE fcpxml>\n", 1)[1])
            ca_j, cb_j = root_j.findall(".//spine/asset-clip")
            # Clip A (reversed 1.0x, ao_out=-4): lower = 12 - (-4) = 16, upper = 60 -> dur 44
            self.assertEqual(ca_j.attrib["audioStart"], "1600/2400s")
            self.assertEqual(ca_j.attrib["audioDuration"], "4400/2400s")
            # Clip B (reversed 2.0x, ao_in=-4 -> -8 src): lower = 12, upper = 68 -> dur 56
            self.assertEqual(cb_j.attrib["audioStart"], "1200/2400s")
            self.assertEqual(cb_j.attrib["audioDuration"], "5600/2400s")

            # Eclipse case: reversed 2.0x Clip B (src_dur=48, dur=24) with L-cut +24f (+48 src) collapses audio span to 0
            parsed_ec, manifest_ec = self._make_two_clip_fixture(
                tmp,
                frames=(72, 72),
                trim_in=(12, 12),
                trim_out=(60, 60),
                speed=(1.0, 2.0),
                reverse=(False, True),
                cut_transitions=[{"before": "b", "type": "cut", "frames": 0, "audio_offset": 24, "audio_crossfade": 4}],
            )
            xml_ec, _ = nle_interchange.build_fcpxml(str(tmp), "rev_eclipse", parsed_ec, manifest_ec)
            root_ec = ET.fromstring(xml_ec.split("<!DOCTYPE fcpxml>\n", 1)[1])
            cb_ec = root_ec.findall(".//spine/asset-clip")[1]
            self.assertNotIn("audioStart", cb_ec.attrib)
            self.assertNotIn("audioDuration", cb_ec.attrib)
            vol = cb_ec.find("adjust-volume")
            self.assertIsNotNone(vol)
            self.assertEqual(vol.attrib["amount"], "-96dB")
            # FCPXML 1.11 DTD order: <note> before <timeMap> before <adjust-volume>
            tags = [ch.tag for ch in list(cb_ec)]
            self.assertLess(tags.index("note"), tags.index("timeMap"))
            self.assertLess(tags.index("timeMap"), tags.index("adjust-volume"))

    def test_edl_retimed_forward_dissolve_scales_handles_clamps_and_syncs_m2(self):
        import re

        event_re = re.compile(
            r"^\d{3}\s+(\S+)\s+V\s+(C|D)\s+(?:(\d{3})\s+)?(\d{2}:\d{2}:\d{2}:\d{2})\s+(\d{2}:\d{2}:\d{2}:\d{2})\s+(\d{2}:\d{2}:\d{2}:\d{2})\s+(\d{2}:\d{2}:\d{2}:\d{2})$"
        )
        m2_re = re.compile(r"^M2\s+(\S+)\s+([+-]?\d+\.\d)\s+(\d{2}:\d{2}:\d{2}:\d{2})$")

        def _parse_events(edl_text: str):
            evs = []
            m2s = []
            for line in edl_text.splitlines():
                s = line.strip()
                m = event_re.match(s)
                if m:
                    reel, kind, d_dur, s_in, s_out, r_in, r_out = m.groups()
                    evs.append((reel, kind, int(d_dur) if d_dur else 0, s_in, s_out, r_in, r_out))
                    continue
                mm = m2_re.match(s)
                if mm:
                    m2s.append(mm.groups())
            return evs, m2s

        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            # 1. 2.0x clip with 12f dissolve (left=6), trim_in=18, source_duration=48 -> d_src_in = 18 - 12 = 6, M2 matches 6.
            parsed, manifest = self._make_two_clip_fixture(
                tmp,
                frames=(48, 66),
                trim_in=(0, 18),
                trim_out=(48, 66),
                speed=(1.0, 2.0),
                cut_transitions=[{"before": "b", "type": "cross_dissolve", "frames": 12}],
            )
            edl_text, stats = nle_interchange.build_edl(str(tmp), "edl_2x_dissolve", parsed, manifest)
            evs, m2s = _parse_events(edl_text)
            self.assertEqual(stats["transitions"], 1)
            self.assertEqual(len(evs), 2)
            reel_b, kind, d_dur, s_in, s_out, r_in, r_out = evs[1]
            self.assertEqual(kind, "D")
            self.assertEqual(d_dur, 12)
            self.assertEqual(self._tc_to_frames(s_in), 6)   # 18 - 12
            self.assertEqual(self._tc_to_frames(s_out), 66)  # 18 + 48
            self.assertEqual(self._tc_to_frames(r_in), 42)   # 48 - 6
            self.assertEqual(self._tc_to_frames(r_out), 72)  # 48 + 24
            self.assertEqual(len(m2s), 1)
            self.assertEqual(m2s[0][0], reel_b)
            self.assertEqual(m2s[0][1], "048.0")
            self.assertEqual(m2s[0][2], s_in)

            # 2. 0.5x clip with 12f dissolve (left=6), trim_in=10 -> src_left=3, d_src_in=7, M2 matches 7.
            parsed_half, manifest_half = self._make_two_clip_fixture(
                tmp,
                frames=(48, 58),
                trim_in=(0, 10),
                trim_out=(48, 58),
                speed=(1.0, 0.5),
                cut_transitions=[{"before": "b", "type": "cross_dissolve", "frames": 12}],
            )
            edl_half, _ = nle_interchange.build_edl(str(tmp), "edl_half_dissolve", parsed_half, manifest_half)
            evs_h, m2s_h = _parse_events(edl_half)
            _, kind_h, d_dur_h, s_in_h, s_out_h, r_in_h, _ = evs_h[1]
            self.assertEqual((kind_h, d_dur_h), ("D", 12))
            self.assertEqual(self._tc_to_frames(s_in_h), 7)   # 10 - 3
            self.assertEqual(self._tc_to_frames(s_out_h), 58)  # 10 + 48
            self.assertEqual(self._tc_to_frames(r_in_h), 42)   # 48 - 6
            self.assertEqual(m2s_h[0][2], s_in_h)

            # 3. Insufficient source head on 2.0x clip (trim_in=5, left=6):
            # max_tl_from_src = floor(5 / 2.0) = 2 -> actual_left=2, src_left=4, d_src_in=1 >= 0, M2 matches 1.
            parsed_clamp, manifest_clamp = self._make_two_clip_fixture(
                tmp,
                frames=(48, 53),
                trim_in=(0, 5),
                trim_out=(48, 53),
                speed=(1.0, 2.0),
                cut_transitions=[{"before": "b", "type": "cross_dissolve", "frames": 12}],
            )
            edl_clamp, _ = nle_interchange.build_edl(str(tmp), "edl_2x_clamp", parsed_clamp, manifest_clamp)
            evs_c, m2s_c = _parse_events(edl_clamp)
            _, kind_c, _, s_in_c, s_out_c, r_in_c, _ = evs_c[1]
            self.assertEqual(kind_c, "D")
            self.assertEqual(self._tc_to_frames(s_in_c), 1)   # 5 - 4 >= 0
            self.assertEqual(self._tc_to_frames(s_out_c), 53)
            self.assertEqual(self._tc_to_frames(r_in_c), 46)  # 48 - 2
            self.assertEqual(m2s_c[0][2], s_in_c)

            # 4. Fallback to C event when dissolve_dur clamps to 0 on retimed clip -> M2 uses src_in_f.
            f1 = _touch_media(tmp, "z_a.mp4")
            f2 = _touch_media(tmp, "z_b.mp4")
            zero_model = {
                "name": "retimed_zero_dissolve",
                "fps": 24.0,
                "width": 1280,
                "height": 720,
                "total_tl_frames": 48,
                "assets": [],
                "spine": [
                    {"kind": "clip", "id": "a", "box_id": "a", "asset_id": "r2", "name": "A", "path": str(tmp / f1), "timeline_start": 0, "duration": 24, "source_start": 0, "source_duration": 24, "source_frames": 24, "speed": 1.0, "reverse": False},
                    {"kind": "clip", "id": "b", "box_id": "b", "asset_id": "r3", "name": "B", "path": str(tmp / f2), "timeline_start": 24, "duration": 24, "source_start": 12, "source_duration": 48, "source_frames": 60, "speed": 2.0, "reverse": False},
                ],
                "connected_video": [],
                "connected_audio": [],
                "transitions": [{"before": "b", "after_index": 0, "type": "cross_dissolve", "frames": 0, "left": 6, "right": 0, "timeline_offset": 18}],
                "overlap_switches": [],
                "markers": [],
                "track_count": 1,
            }
            orig_collect = nle_interchange._collect_interchange_model
            nle_interchange._collect_interchange_model = lambda *a, **kw: zero_model
            try:
                edl_zero, stats_zero = nle_interchange.build_edl(str(tmp), "retimed_zero_dissolve", None, {})
            finally:
                nle_interchange._collect_interchange_model = orig_collect
            evs_z, m2s_z = _parse_events(edl_zero)
            self.assertEqual(stats_zero["transitions"], 0)
            self.assertEqual(evs_z[1][1], "C")
            self.assertEqual(self._tc_to_frames(evs_z[1][3]), 12)
            self.assertEqual(m2s_z[0][2], evs_z[1][3])

    def test_edl_reversed_dissolve_extends_source_tail_and_clamps_to_source_frames(self):
        import re

        event_re = re.compile(
            r"^\d{3}\s+(\S+)\s+V\s+(C|D)\s+(?:(\d{3})\s+)?(\d{2}:\d{2}:\d{2}:\d{2})\s+(\d{2}:\d{2}:\d{2}:\d{2})\s+(\d{2}:\d{2}:\d{2}:\d{2})\s+(\d{2}:\d{2}:\d{2}:\d{2})$"
        )
        m2_re = re.compile(r"^M2\s+(\S+)\s+([+-]?\d+\.\d)\s+(\d{2}:\d{2}:\d{2}:\d{2})$")

        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            # 1. Reversed 2.0x clip: source_frames=60, trim_in=0, trim_out=48 (avail_tail=12), dissolve left=6.
            # Extends d_src_out from 48 -> 60 instead of subtracting from src_in_f=0.
            parsed, manifest = self._make_two_clip_fixture(
                tmp,
                frames=(48, 60),
                trim_in=(0, 0),
                trim_out=(48, 48),
                speed=(1.0, 2.0),
                reverse=(False, True),
                cut_transitions=[{"before": "b", "type": "cross_dissolve", "frames": 12}],
            )
            edl_text, stats = nle_interchange.build_edl(str(tmp), "edl_rev_2x", parsed, manifest)
            self.assertEqual(stats["transitions"], 1)
            evs = [event_re.match(l.strip()).groups() for l in edl_text.splitlines() if event_re.match(l.strip())]
            m2s = [m2_re.match(l.strip()).groups() for l in edl_text.splitlines() if m2_re.match(l.strip())]
            _, kind, d_dur, s_in, s_out, r_in, r_out = evs[1]
            self.assertEqual((kind, int(d_dur)), ("D", 12))
            self.assertEqual(self._tc_to_frames(s_in), 0)
            self.assertEqual(self._tc_to_frames(s_out), 60)  # 48 + 12
            self.assertEqual(self._tc_to_frames(r_in), 42)   # 48 - 6
            self.assertEqual(self._tc_to_frames(r_out), 72)
            self.assertEqual(m2s[0][1], "-48.0")
            self.assertEqual(m2s[0][2], s_in)

            # 2. Reversed 1.0x clip: source_frames=60, trim_in=0, trim_out=48 (avail_tail=12), dissolve left=6.
            parsed_1x, manifest_1x = self._make_two_clip_fixture(
                tmp,
                frames=(48, 60),
                trim_in=(0, 0),
                trim_out=(48, 48),
                speed=(1.0, 1.0),
                reverse=(False, True),
                cut_transitions=[{"before": "b", "type": "cross_dissolve", "frames": 12}],
            )
            edl_1x, _ = nle_interchange.build_edl(str(tmp), "edl_rev_1x", parsed_1x, manifest_1x)
            evs_1x = [event_re.match(l.strip()).groups() for l in edl_1x.splitlines() if event_re.match(l.strip())]
            m2s_1x = [m2_re.match(l.strip()).groups() for l in edl_1x.splitlines() if m2_re.match(l.strip())]
            _, kind_1x, d_dur_1x, s_in_1x, s_out_1x, r_in_1x, _ = evs_1x[1]
            self.assertEqual((kind_1x, int(d_dur_1x)), ("D", 12))
            self.assertEqual(self._tc_to_frames(s_in_1x), 0)
            self.assertEqual(self._tc_to_frames(s_out_1x), 54)  # 48 + 6
            self.assertEqual(self._tc_to_frames(r_in_1x), 42)   # 48 - 6
            self.assertEqual(m2s_1x[0][1], "-24.0")
            self.assertEqual(m2s_1x[0][2], s_in_1x)

            # 3. Reversed 2.0x clip with insufficient tail (source_frames=54, trim_out=48 -> avail_tail=6):
            # actual_left clamps to floor(6 / 2.0) = 3, d_src_out clamps at 54, d_src_in stays 0.
            parsed_short, manifest_short = self._make_two_clip_fixture(
                tmp,
                frames=(48, 54),
                trim_in=(0, 0),
                trim_out=(48, 48),
                speed=(1.0, 2.0),
                reverse=(False, True),
                cut_transitions=[{"before": "b", "type": "cross_dissolve", "frames": 12}],
            )
            edl_short, _ = nle_interchange.build_edl(str(tmp), "edl_rev_2x_clamp", parsed_short, manifest_short)
            evs_s = [event_re.match(l.strip()).groups() for l in edl_short.splitlines() if event_re.match(l.strip())]
            m2s_s = [m2_re.match(l.strip()).groups() for l in edl_short.splitlines() if m2_re.match(l.strip())]
            _, kind_s, _, s_in_s, s_out_s, r_in_s, _ = evs_s[1]
            self.assertEqual(kind_s, "D")
            self.assertEqual(self._tc_to_frames(s_in_s), 0)
            self.assertEqual(self._tc_to_frames(s_out_s), 54)  # clamped to source_frames
            self.assertEqual(self._tc_to_frames(r_in_s), 45)   # 48 - 3
            self.assertEqual(m2s_s[0][2], s_in_s)

    def test_fcpxml_retimed_trimmed_soundtrack_projects_without_trim_in_leak(self):
        """Retimed trimmed clip (trim_in=24, trim_out=72, speed=0.5, vis=96) projects full 4.0s soundtrack in single- and multi-track FCPXML."""
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            f1 = _touch_media(tmp, "retimed_trim.mp4")
            sc_file = _touch_media(tmp, "score.wav")

            # Single-track: vis = round((72 - 24) / 0.5) = 96 frames (4.0s)
            parsed_seq = SimpleNamespace(
                boxes=[SimpleNamespace(id="b1", frames=96, cut=True)],
                tracks=None,
                placements={},
                all_bridges=[],
                bridges=[],
                overlap_switches=[],
                cut_transitions=[],
                trim_in=[24],
                trim_out=[72],
                freeze=[None],
                speed=[0.5],
                reverse=[False],
                audio_pitch_preserve=[True],
                exact=[True],
                imported=[],
                audio_clips=[],
            )
            manifest_seq = {
                "segments": [
                    {"index": 1, "timeline": {"box": "b1"}, "frames": 96, "video": {"file": f1, "fps": 24, "width": 1280, "height": 720}},
                ],
                "bridges": [],
            }
            sc_clip = {
                "slot": "audio1",
                "path": str(tmp / sc_file),
                "start": 0.0,
                "source_start": 0.0,
                "duration": 4.0,
                "windows": [{"box": "b1", "offset": 0.0, "start": 0.0, "source_start": 0.0, "duration": 4.0}],
            }
            xml_seq, _ = nle_interchange.build_fcpxml(
                str(tmp), "retimed_seq_sc", parsed_seq, manifest_seq, soundtrack_clips=[sc_clip]
            )
            root_seq = ET.fromstring(xml_seq.split("<!DOCTYPE fcpxml>\n", 1)[1])
            aud_seq = [el for el in root_seq.findall(".//spine//asset-clip") if el.attrib.get("lane") == "-1"]
            self.assertEqual(len(aud_seq), 1)
            self.assertEqual(aud_seq[0].attrib["start"], "2400/2400s")
            self.assertEqual(aud_seq[0].attrib["duration"], "9600/2400s")
            tm_seq = aud_seq[0].find("timeMap")
            self.assertIsNotNone(tm_seq, "0.5x soundtrack clip must emit <timeMap>")
            pts_seq = [(pt.attrib["time"], pt.attrib["value"]) for pt in tm_seq.findall("timept")]
            self.assertEqual(pts_seq, [("0s", "2400/2400s"), ("9600/2400s", "7200/2400s")])

            # Multi-track: same clip on track v1 at [0, 96)
            parsed_mt = SimpleNamespace(
                boxes=[SimpleNamespace(id="b1", frames=96, cut=True)],
                tracks=[{"id": "v1", "type": "video", "name": "V1"}],
                placements={"b1": {"id": "b1", "track": "v1", "start": 0, "end": 96}},
                all_bridges=[],
                bridges=[],
                overlap_switches=[],
                cut_transitions=[],
                trim_in=[24],
                trim_out=[72],
                freeze=[None],
                speed=[0.5],
                reverse=[False],
                audio_pitch_preserve=[True],
                exact=[True],
                imported=[],
                audio_clips=[],
            )
            xml_mt, _ = nle_interchange.build_fcpxml(
                str(tmp), "retimed_mt_sc", parsed_mt, manifest_seq, soundtrack_clips=[sc_clip]
            )
            root_mt = ET.fromstring(xml_mt.split("<!DOCTYPE fcpxml>\n", 1)[1])
            aud_mt = [el for el in root_mt.findall(".//spine//asset-clip") if el.attrib.get("lane") == "-1"]
            self.assertEqual(len(aud_mt), 1)
            self.assertEqual(aud_mt[0].attrib["start"], "2400/2400s")
            self.assertEqual(aud_mt[0].attrib["duration"], "9600/2400s")
            tm_mt = aud_mt[0].find("timeMap")
            self.assertIsNotNone(tm_mt, "multi-track 0.5x soundtrack clip must emit <timeMap>")
            pts_mt = [(pt.attrib["time"], pt.attrib["value"]) for pt in tm_mt.findall("timept")]
            self.assertEqual(pts_mt, [("0s", "2400/2400s"), ("9600/2400s", "7200/2400s")])

    def test_nle_retimed_soundtrack_exports_timemap_otio_edl_keyframes_and_range_slice(self):
        """2.0x retimed locked soundtrack preserves speed & source_duration in FCPXML (<timeMap> + keyframes), OTIO (LinearTimeWarp), EDL (M2), and range slicing."""
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            f1 = _touch_media(tmp, "fast2x.mp4")
            sc_file = _touch_media(tmp, "score2x.wav")

            parsed = SimpleNamespace(
                boxes=[SimpleNamespace(id="b1", frames=96, cut=True)],
                tracks=None,
                placements={},
                all_bridges=[],
                bridges=[],
                overlap_switches=[],
                cut_transitions=[],
                trim_in=[0],
                trim_out=[96],
                freeze=[None],
                speed=[2.0],
                reverse=[False],
                audio_pitch_preserve=[True],
                exact=[True],
                imported=[],
                audio_clips=[],
            )
            manifest = {
                "segments": [
                    {"index": 1, "timeline": {"box": "b1"}, "frames": 96, "video": {"file": f1, "fps": 24, "width": 1280, "height": 720}},
                ],
                "bridges": [],
            }
            sc_clip = {
                "slot": "audio1",
                "path": str(tmp / sc_file),
                "start": 0.0,
                "source_start": 0.0,
                "duration": 4.0,
                "in_full_video": True,
                "box_locked": True,
                "through_bridges": True,
                "volume_keyframes": [
                    {"t_sec": 0.0, "gain_db": 0.0},
                    {"t_sec": 3.0, "gain_db": -12.0},
                    {"t_sec": 4.0, "gain_db": 0.0},
                ],
                "windows": [{"box": "b1", "offset": 0.0, "start": 0.0, "source_start": 0.0, "duration": 4.0}],
            }

            # 1) Model preserves speed=2.0, duration=48f, source_duration=96f, and asset duration >= 96f
            model = nle_interchange._collect_interchange_model(
                str(tmp), "fast2x_sc", parsed, manifest, soundtrack_clips=[sc_clip]
            )
            self.assertEqual(len(model["connected_audio"]), 1)
            ca = model["connected_audio"][0]
            self.assertEqual(ca["duration"], 48)
            self.assertEqual(ca["source_duration"], 96)
            self.assertAlmostEqual(ca["speed"], 2.0, places=6)
            asset = next(a for a in model["assets"] if a["id"] == ca["asset_id"])
            self.assertGreaterEqual(asset["duration_frames"], 96)

            # 2) FCPXML emits <timeMap> and speed-scaled <keyframe> at t_sec=3.0 -> output 1.5s (36f)
            xml_text, _ = nle_interchange.build_fcpxml(
                str(tmp), "fast2x_sc", parsed, manifest, soundtrack_clips=[sc_clip]
            )
            root = ET.fromstring(xml_text.split("<!DOCTYPE fcpxml>\n", 1)[1])
            aud = [el for el in root.findall(".//spine//asset-clip") if el.attrib.get("lane") == "-1"]
            self.assertEqual(len(aud), 1)
            tm = aud[0].find("timeMap")
            self.assertIsNotNone(tm)
            pts = [(pt.attrib["time"], pt.attrib["value"]) for pt in tm.findall("timept")]
            self.assertEqual(pts, [("0s", "0s"), ("4800/2400s", "9600/2400s")])
            kfs = [(kf.attrib["time"], kf.attrib["value"]) for kf in aud[0].findall(".//adjust-volume//keyframe")]
            self.assertIn(("3600/2400s", "-12dB"), kfs)

            # 3) OTIO emits LinearTimeWarp.1 with time_scalar == 2.0 on the audio track clip
            otio_text, _ = nle_interchange._render_otio(model)
            otio_doc = json.loads(otio_text)
            audio_tracks = [t for t in otio_doc["tracks"]["children"] if t["kind"] == "Audio"]
            self.assertEqual(len(audio_tracks), 1)
            audio_clip = audio_tracks[0]["children"][0]
            warps = [e for e in audio_clip["effects"] if e.get("OTIO_SCHEMA") == "LinearTimeWarp.1"]
            self.assertEqual(len(warps), 1)
            self.assertAlmostEqual(warps[0]["time_scalar"], 2.0, places=6)

            # 4) EDL with audio events emits M2 at 048.0 fps and 4s source span
            edl_text, _ = nle_interchange._render_edl(model, include_audio_events=True)
            self.assertIn("00:00:00:00 00:00:04:00 00:00:00:00 00:00:02:00", edl_text)
            self.assertRegex(edl_text, r"M2\s+AUDIO1\s+048\.0\s+00:00:00:00")

            # 5) In/Out range slicing [12, 36) (1.0s output) preserves speed=2.0, source_start=24, source_duration=48, source_offset_sec=1.0
            sliced_model = nle_interchange._collect_interchange_model(
                str(tmp), "fast2x_sc_slice", parsed, manifest, soundtrack_clips=[sc_clip], in_frame=12, out_frame=36
            )
            self.assertEqual(len(sliced_model["connected_audio"]), 1)
            sca = sliced_model["connected_audio"][0]
            self.assertEqual(sca["timeline_start"], 0)
            self.assertEqual(sca["duration"], 24)
            self.assertEqual(sca["source_start"], 24)
            self.assertEqual(sca["source_duration"], 48)
            self.assertAlmostEqual(sca["speed"], 2.0, places=6)
            self.assertAlmostEqual(sca["source_offset_sec"], 1.0, places=6)

    def test_nle_export_prepare_sets_box_locked_when_through_bridges_also_true(self):
        """nle_export._prepare_manifest_and_audio emits box_locked=True on sc_entry when both box_windows and through_bridges are present."""
        nle_export = importlib.import_module("h3_continuity.nle_export")
        from h3_continuity import timeline as rules

        rec_file = {"filename": "score.wav", "subfolder": "", "type": "input"}
        parsed = rules.Timeline(
            prompt="",
            boxes=[rules.Box(id="b1", frames=96, prompt="Fast", seed=0, first="", last="", cut=True)],
            exact=[True],
            trim_in=[0],
            trim_out=[96],
            freeze=[None],
            speed=[2.0],
            reverse=[False],
            audio_pitch_preserve=[True],
            audio_clips=[
                {
                    "slot": "audio1",
                    "file": rec_file,
                    "start": 0.0,
                    "source_start": 0.0,
                    "duration": 4.0,
                    "in_full_video": True,
                    "through_bridges": True,
                    "box_windows": {
                        "version": 1,
                        "source": {"file": rec_file},
                        "placement": {"start": 0.0, "source_start": 0.0, "duration": 4.0},
                        "by_box": {"b1": {"offset": 0.0, "source_start": 0.0, "duration": 4.0}},
                    },
                }
            ],
        )
        _, sc_clips = nle_export._prepare_manifest_and_audio(
            parsed, folder=None, manifest={"segments": [], "bridges": []}, materialize_stacks=False, audio_roots=None
        )
        self.assertEqual(len(sc_clips), 1)
        self.assertTrue(sc_clips[0].get("box_locked"))
        self.assertTrue(sc_clips[0].get("through_bridges"))

    def test_collect_captions_inverts_reversed_box_windows_cues(self):
        """Reversed clip with synced box_windows timed_text cues inverts caption output timestamps."""
        from h3_continuity import timeline as rules

        rec_file = {"filename": "dialog.wav", "subfolder": "", "type": "input"}
        parsed = rules.Timeline(
            prompt="",
            boxes=[rules.Box(id="b1", frames=96, prompt="Reversed", seed=0, first="", last="", cut=True)],
            exact=[True],
            trim_in=[0],
            trim_out=[96],
            freeze=[None],
            speed=[1.0],
            reverse=[True],
            audio_pitch_preserve=[True],
            audio_clips=[
                {
                    "slot": "audio1",
                    "file": rec_file,
                    "start": 0.0,
                    "source_start": 0.0,
                    "duration": 4.0,
                    "in_full_video": True,
                    "box_windows": {
                        "version": 1,
                        "source": {"file": rec_file},
                        "placement": {"start": 0.0, "source_start": 0.0, "duration": 4.0},
                        "by_box": {"b1": {"offset": 0.0, "source_start": 0.0, "duration": 4.0}},
                    },
                }
            ],
            timed_text={
                "version": 1,
                "source_name": "sub.srt",
                "source_sha256": "a" * 64,
                "direction": "",
                "enabled": True,
                "sync_audio": True,
                "audio_slot": "audio1",
                "start": 0.0,
                "source_start": 0.0,
                "duration": 4.0,
                "cues": [
                    {"id": "c1", "start": 0.5, "end": 1.5, "text": "Early"},
                    {"id": "c2", "start": 2.5, "end": 3.5, "text": "Late"},
                ],
            },
        )
        cov = nle_interchange._cover_for_box(parsed, "b1", {"index": 0, "source_frames": 96, "audio_trim_in": 0}, 0, 96)
        parts = [{"frames": 96, "inserted": False, "coverage": [cov]}]
        projector = nle_interchange._BridgeProjector([], 96)
        cues = nle_interchange._resolve_output_captions(parsed, projector, coverage_parts=parts)
        self.assertEqual(len(cues), 2)
        # In reversed 4.0s clip: Late [2.5, 3.5] -> [0.5, 1.5], Early [0.5, 1.5] -> [2.5, 3.5]
        self.assertEqual(cues[0]["text"], "Late")
        self.assertAlmostEqual(cues[0]["start_sec"], 0.5, places=3)
        self.assertAlmostEqual(cues[0]["end_sec"], 1.5, places=3)
        self.assertEqual(cues[1]["text"], "Early")
        self.assertAlmostEqual(cues[1]["start_sec"], 2.5, places=3)
        self.assertAlmostEqual(cues[1]["end_sec"], 3.5, places=3)

    def test_boundary_spillover_offline_folder_none_dedupe_stream_key_and_otio_edl_retiming(self):
        """Regression tests for folder=None offline spillover, ZIP dedupe stream keys, and OTIO/EDL retimed spillover."""
        with tempfile.TemporaryDirectory() as tmp_str:
            tmp = Path(tmp_str)
            shared_mp4 = tmp / "shared.mp4"
            shared_mp4.write_bytes(b"mp4-shared")
            doc = {
                "version": 1,
                "requires": ["clip-edits-1", "cut-transitions-1"],
                "boxes": [
                    {"id": "a", "frames": 48, "trim_in": 12, "speed": 2.0, "reverse": True, "cut": True, "exact": True, "prompt": "a"},
                    {"id": "b", "frames": 36, "cut": True, "exact": True, "prompt": "b"},
                ],
                "cut_transitions": [
                    {"before": "b", "type": "none", "frames": 0, "audio_offset": 6, "audio_crossfade": 2},
                ],
            }
            parsed = rules.parse(json.dumps(doc))
            manifest = {
                "segments": [
                    {"index": 1, "stem": "seg_a", "frames": 48, "context_frames": 0, "video": {"file": "shared.mp4", "fps": 24}, "audio_sample_rate": 48000, "timeline": {"box": "a"}},
                    {"index": 2, "stem": "seg_b", "frames": 36, "context_frames": 0, "video": {"file": "shared.mp4", "fps": 24}, "audio_sample_rate": 48000, "timeline": {"box": "b"}},
                ],
                "bridges": [],
            }
            # 1. Offline folder=None with boundary J/L cut must not raise TypeError in _try_ensure_box_audio_asset
            offline_model = nle_interchange._collect_interchange_model(
                None, "offline_spill", parsed, manifest,
                in_frame=18, out_frame=54, allow_offline_media=True,
            )
            self.assertEqual(len(offline_model["spine"]), 1)

            # 2. ZIP dedupe_shared_media=True: surviving spine video keeps hasVideo="1" while negative-lane spillover
            #    gets its own hasVideo="0" hasAudio="1" asset ID sharing the same deduplicated archive_path.
            dedupe_model = nle_interchange._collect_interchange_model(
                str(tmp), "dedupe_spill", parsed, manifest,
                in_frame=18, out_frame=54, dedupe_shared_media=True,
            )
            assets_by_id = {a["id"]: a for a in dedupe_model["assets"]}
            spine_asset = assets_by_id[dedupe_model["spine"][0]["asset_id"]]
            self.assertTrue(spine_asset["has_video"])
            self.assertEqual(len(dedupe_model["connected_audio"]), 1)
            spill_item = dedupe_model["connected_audio"][0]
            spill_asset = assets_by_id[spill_item["asset_id"]]
            self.assertNotEqual(spill_asset["id"], spine_asset["id"])
            self.assertFalse(spill_asset["has_video"])
            self.assertTrue(spill_asset["has_audio"])
            self.assertEqual(spill_asset["archive_path"], spine_asset["archive_path"])

            # 3. OTIO connected audio emits LinearTimeWarp.1 effect with negative speed for reversed 2.0x spillover
            otio_text, _ = nle_interchange.build_otio(
                str(tmp), "otio_spill", parsed, manifest, in_frame=18, out_frame=54,
            )
            otio_doc = json.loads(otio_text)
            audio_tracks = [t for t in otio_doc["tracks"]["children"] if t["kind"] == "Audio"]
            self.assertEqual(len(audio_tracks), 1)
            audio_clip = [c for c in audio_tracks[0]["children"] if c["OTIO_SCHEMA"] == "Clip.1"][0]
            self.assertEqual(len(audio_clip["effects"]), 1)
            self.assertEqual(audio_clip["effects"][0]["OTIO_SCHEMA"], "LinearTimeWarp.1")
            self.assertEqual(audio_clip["effects"][0]["time_scalar"], -2.0)

            # 4. EDL with include_audio_events=True (used in ZIP bundles) uses source_duration and emits M2 -48.0
            edl_text, _ = nle_interchange._render_edl(
                dedupe_model, include_audio_events=True,
            )
            self.assertRegex(edl_text, r"AA\s+C\s+00:00:00:00 00:00:00:12 00:00:00:00 00:00:00:06")
            self.assertRegex(edl_text, r"M2\s+\S+\s+-48\.0\s+00:00:00:00")


class NleExportFailFastAndOtioPathModeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.nle_export = _load_module("h3_continuity.nle_export", "h3_continuity/nle_export.py")

    @staticmethod
    def _collect_otio_target_urls(otio_doc: dict) -> list[str]:
        urls: list[str] = []
        for track in otio_doc["tracks"]["children"]:
            for child in track.get("children") or ():
                ref = child.get("media_reference") or {}
                if ref.get("OTIO_SCHEMA") == "ExternalReference.1":
                    urls.append(ref["target_url"])
        return urls

    def test_load_manifest_pure_raises_on_corrupt_or_unreadable_and_allows_missing(self):
        nle_export = self.nle_export
        self.assertEqual(nle_export._load_manifest_pure(None, ["b1"])["segments"], [])
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            # Missing manifest.json returns empty segments (unrendered sequence)
            self.assertEqual(nle_export._load_manifest_pure(str(tmp), ["b1"])["segments"], [])

            # Invalid JSON raises ValueError naming manifest.json
            (tmp / "manifest.json").write_text("{broken", encoding="utf-8")
            with self.assertRaises(ValueError) as ctx:
                nle_export._load_manifest_pure(str(tmp), ["b1"])
            self.assertIn("manifest.json", str(ctx.exception))

            # Non-object JSON raises ValueError naming manifest.json
            (tmp / "manifest.json").write_text("[1, 2, 3]", encoding="utf-8")
            with self.assertRaises(ValueError) as ctx_type:
                nle_export._load_manifest_pure(str(tmp), ["b1"])
            self.assertIn("manifest.json", str(ctx_type.exception))

            # Directory at manifest.json raises OSError naming manifest.json
            (tmp / "manifest.json").unlink()
            (tmp / "manifest.json").mkdir()
            with self.assertRaises(OSError) as ctx_os:
                nle_export._load_manifest_pure(str(tmp), ["b1"])
            self.assertIn("manifest.json", str(ctx_os.exception))

    @staticmethod
    def _make_timeline(boxes, **attrs):
        tl = object.__new__(rules.Timeline)
        tl.boxes = boxes
        tl.exact = attrs.pop("exact", [True] * len(boxes))
        tl.imported = attrs.pop("imported", [False] * len(boxes))
        tl.layers = attrs.pop("layers", {})
        tl.patches = attrs.pop("patches", [[] for _ in boxes])
        tl.freeze = attrs.pop("freeze", [None] * len(boxes))
        tl.trim_in = attrs.pop("trim_in", [0] * len(boxes))
        tl.trim_out = attrs.pop("trim_out", [None] * len(boxes))
        tl.speed = attrs.pop("speed", [1.0] * len(boxes))
        tl.reverse = attrs.pop("reverse", [False] * len(boxes))
        tl.disabled = attrs.pop("disabled", [False] * len(boxes))
        tl.source_take = attrs.pop("source_take", [None] * len(boxes))
        tl.audio_clips = attrs.pop("audio_clips", [])
        tl.disabled_refs = attrs.pop("disabled_refs", set())
        tl.reference_replacements = attrs.pop("reference_replacements", {})
        tl.tracks = attrs.pop("tracks", None)
        tl.placements = attrs.pop("placements", {})
        tl.all_bridges = attrs.pop("all_bridges", [])
        tl.bridges = attrs.pop("bridges", [])
        tl.overlap_switches = attrs.pop("overlap_switches", [])
        tl.cut_transitions = attrs.pop("cut_transitions", [])
        tl.markers = attrs.pop("markers", [])
        tl.timed_text = attrs.pop("timed_text", None)
        tl.text_lanes = attrs.pop("text_lanes", [])
        tl.story_data = attrs.pop("story_data", {})
        for k, v in attrs.items():
            setattr(tl, k, v)
        return tl

    @staticmethod
    def _patch_stacks(fake_stacks):
        import contextlib
        from unittest import mock
        import h3_continuity

        @contextlib.contextmanager
        def _cm():
            with mock.patch.dict(sys.modules, {"h3_continuity.stacks": fake_stacks}), \
                 mock.patch.object(h3_continuity, "stacks", fake_stacks, create=True):
                yield fake_stacks

        return _cm()

    def test_prepare_manifest_propagates_stack_errors_and_rejects_stale_stack_files(self):
        from unittest import mock

        nle_export = self.nle_export
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            _touch_media(tmp, "seg_0001.mp4")
            _touch_media(tmp, "stack@c1.mp4")
            base_manifest = {
                "version": 1,
                "name": "comp_seq",
                "segments": [
                    {
                        "index": 1,
                        "frames": 48,
                        "context_frames": 0,
                        "audio_sample_rate": 48000,
                        "timeline": {"box": "c1"},
                        "video": {"file": "seg_0001.mp4", "played_frames": 48, "width": 1280, "height": 720, "fps": 24},
                    }
                ],
                "bridges": [],
                "patches": [],
            }
            (tmp / "manifest.json").write_text(json.dumps(base_manifest), encoding="utf-8")
            parsed = self._make_timeline(
                [SimpleNamespace(id="c1", frames=48, cut=True)],
                patches=[[{"id": "p1", "kind": "audio_patch", "audio_mode": "mute", "in_frame": 0, "out_frame": 24}]],
            )

            # 1. host_stacks.substitute exception propagates under materialize_stacks=True
            fake_err = SimpleNamespace(substitute=mock.Mock(side_effect=RuntimeError("stack build failed")))
            with self._patch_stacks(fake_err):
                with self.assertRaisesRegex(RuntimeError, "stack build failed"):
                    nle_export._prepare_manifest_and_audio(
                        parsed, folder=str(tmp), manifest=None, materialize_stacks=True, audio_roots=None
                    )

            # 2. Omitted stack entry fails under materialize_stacks=True and never falls back to stale stack@c1.mp4
            fake_omit = SimpleNamespace(substitute=mock.Mock(return_value=(base_manifest, [])))
            with self._patch_stacks(fake_omit):
                with self.assertRaisesRegex(ValueError, "c1"):
                    nle_export._prepare_manifest_and_audio(
                        parsed, folder=str(tmp), manifest=None, materialize_stacks=True, audio_roots=None
                    )

                resolved_manifest, _ = nle_export._prepare_manifest_and_audio(
                    parsed, folder=str(tmp), manifest=None, materialize_stacks=False, audio_roots=None
                )
                self.assertEqual(resolved_manifest["segments"][0]["video"]["file"], "seg_0001.mp4")

    def test_prepare_manifest_preserves_offline_composited_clips_and_ignores_out_of_range_stacks(self):
        from unittest import mock

        nle_export = self.nle_export
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            # 1. Offline composited clip (no manifest.json, stale stack@ on disk) succeeds with materialize_stacks=True
            offline_dir = tmp / "offline"
            offline_dir.mkdir()
            _touch_media(offline_dir, "stack@c1.mp4")
            offline_tl = self._make_timeline(
                [SimpleNamespace(id="c1", frames=48, cut=True)],
                patches=[[{"id": "p1", "kind": "audio_patch", "audio_mode": "mute", "in_frame": 0, "out_frame": 24}]],
            )
            fake_boom = SimpleNamespace(substitute=mock.Mock(side_effect=AssertionError("must not call substitute")))
            with self._patch_stacks(fake_boom):
                res = nle_export.export_timeline(
                    offline_tl, format="otio", folder=str(offline_dir), materialize_stacks=True
                )
            self.assertTrue(res["ok"])
            self.assertEqual(res["summary"]["online_assets"], 0)
            self.assertNotIn("stack@c1.mp4", res["content"])

            # 2. Single-track In/Out range excludes out-of-range rendered composited clip while failing fast in-range
            st_dir = tmp / "single_track"
            st_dir.mkdir()
            _touch_media(st_dir, "seg_0001.mp4")
            _touch_media(st_dir, "seg_0002.mp4")
            st_manifest = {
                "version": 1,
                "name": "single_track",
                "segments": [
                    {
                        "index": 1,
                        "frames": 48,
                        "context_frames": 0,
                        "audio_sample_rate": 48000,
                        "timeline": {"box": "c1"},
                        "video": {"file": "seg_0001.mp4", "played_frames": 48, "width": 1280, "height": 720, "fps": 24},
                    },
                    {
                        "index": 2,
                        "frames": 48,
                        "context_frames": 0,
                        "audio_sample_rate": 48000,
                        "timeline": {"box": "c2"},
                        "video": {"file": "seg_0002.mp4", "played_frames": 48, "width": 1280, "height": 720, "fps": 24},
                    },
                ],
                "bridges": [],
                "patches": [],
            }
            (st_dir / "manifest.json").write_text(json.dumps(st_manifest), encoding="utf-8")
            st_tl = self._make_timeline(
                [SimpleNamespace(id="c1", frames=48, cut=True), SimpleNamespace(id="c2", frames=48, cut=True)],
                patches=[[], [{"id": "p2", "kind": "audio_patch", "audio_mode": "mute", "in_frame": 0, "out_frame": 24}]],
            )
            fake_omit = SimpleNamespace(substitute=mock.Mock(return_value=(st_manifest, [])))
            with self._patch_stacks(fake_omit):
                ok_range = nle_export.export_timeline(
                    st_tl, format="otio", folder=str(st_dir), materialize_stacks=True, in_frame=0, out_frame=48
                )
                self.assertTrue(ok_range["ok"])
                self.assertEqual(ok_range["summary"]["clips"], 1)
                fake_omit.substitute.assert_not_called()

                with self.assertRaisesRegex(ValueError, "c2"):
                    nle_export.export_timeline(
                        st_tl, format="otio", folder=str(st_dir), materialize_stacks=True, in_frame=48, out_frame=96
                    )
                fake_omit.substitute.assert_called_once()
                self.assertEqual(fake_omit.substitute.call_args.kwargs.get("indices"), {1})

            # 3. Multi-track In/Out range excludes out-of-range composited clip on another track
            mt_tl = self._make_timeline(
                [SimpleNamespace(id="c1", frames=48, cut=True), SimpleNamespace(id="c2", frames=48, cut=True)],
                patches=[[], [{"id": "p2", "kind": "audio_patch", "audio_mode": "mute", "in_frame": 0, "out_frame": 24}]],
                tracks=[{"id": "v1", "type": "video", "name": "V1"}, {"id": "v2", "type": "video", "name": "V2"}],
                placements={
                    "c1": {"id": "c1", "track": "v1", "start": 0, "end": 48},
                    "c2": {"id": "c2", "track": "v2", "start": 48, "end": 96},
                },
            )
            fake_mt_omit = SimpleNamespace(substitute=mock.Mock(return_value=(st_manifest, [])))
            with self._patch_stacks(fake_mt_omit):
                mt_ok = nle_export.export_timeline(
                    mt_tl, format="otio", folder=str(st_dir), materialize_stacks=True, in_frame=0, out_frame=48
                )
                self.assertTrue(mt_ok["ok"])
                fake_mt_omit.substitute.assert_not_called()

                with self.assertRaisesRegex(ValueError, "c2"):
                    nle_export.export_timeline(
                        mt_tl, format="otio", folder=str(st_dir), materialize_stacks=True, in_frame=48, out_frame=96
                    )
                self.assertEqual(fake_mt_omit.substitute.call_args.kwargs.get("indices"), {1})

    def test_otio_target_url_and_export_timeline_honor_media_path_mode(self):
        nle_export = self.nle_export
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            f1 = _touch_media(tmp, "seg_0001.mp4")
            asset_rel = {
                "path": str(tmp / f1),
                "archive_path": "media/seg_0001.mp4",
                "src": "seg_0001.mp4",
            }
            self.assertEqual(
                nle_interchange._otio_target_url(asset_rel, relative_media=False, media_path_mode="relative"),
                "seg_0001.mp4",
            )
            self.assertEqual(
                nle_interchange._otio_target_url(asset_rel, relative_media=True, media_path_mode="relative"),
                "media/seg_0001.mp4",
            )
            # Never leak file:// when media_path_mode="relative" even if src fell back to file://
            asset_abs_src = {
                "path": str(tmp / f1),
                "archive_path": "media/seg_0001.mp4",
                "src": (tmp / f1).resolve().as_uri(),
            }
            self.assertEqual(
                nle_interchange._otio_target_url(asset_abs_src, relative_media=False, media_path_mode="relative"),
                "media/seg_0001.mp4",
            )
            self.assertTrue(
                nle_interchange._otio_target_url(asset_abs_src, relative_media=False, media_path_mode="absolute").startswith("file://")
            )

            # End-to-end export_timeline with standalone OTIO relative vs absolute
            parsed_ns, manifest = _single_track_fixture(tmp)
            parsed = self._make_timeline(
                parsed_ns.boxes,
                all_bridges=parsed_ns.all_bridges,
                bridges=parsed_ns.bridges,
                cut_transitions=parsed_ns.cut_transitions,
                trim_in=parsed_ns.trim_in,
                trim_out=parsed_ns.trim_out,
                story_data={"title": "OTIO Path Mode"},
            )
            (tmp / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")

            rel_res = nle_export.export_timeline(
                parsed, format="otio", folder=str(tmp), manifest=manifest, media_path_mode="relative"
            )
            rel_urls = self._collect_otio_target_urls(json.loads(rel_res["content"]))
            self.assertTrue(rel_urls)
            for url in rel_urls:
                self.assertFalse(url.startswith("file://"), url)
                self.assertFalse(os.path.isabs(url), url)
            self.assertIn("seg_001.mp4", rel_urls)

            abs_res = nle_export.export_timeline(
                parsed, format="otio", folder=str(tmp), manifest=manifest, media_path_mode="absolute"
            )
            abs_urls = self._collect_otio_target_urls(json.loads(abs_res["content"]))
            self.assertTrue(all(url.startswith("file://") for url in abs_urls), abs_urls)


if __name__ == "__main__":
    unittest.main()
