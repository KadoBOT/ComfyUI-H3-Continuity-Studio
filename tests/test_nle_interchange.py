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
    spec = importlib.util.spec_from_file_location(name, REPO_ROOT / rel_path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


if "h3_continuity" not in sys.modules:
    pkg = types.ModuleType("h3_continuity")
    pkg.__path__ = [str(REPO_ROOT / "h3_continuity")]
    sys.modules["h3_continuity"] = pkg

atomic_io = _load_module("h3_continuity.atomic_io", "h3_continuity/atomic_io.py")
timing = _load_module("h3_continuity.timing", "h3_continuity/timing.py")
tracks = _load_module("h3_continuity.tracks", "h3_continuity/tracks.py")
cut_transitions = _load_module("h3_continuity.cut_transitions", "h3_continuity/cut_transitions.py")
nle_interchange = _load_module("h3_continuity.nle_interchange", "h3_continuity/nle_interchange.py")
delivery = _load_module("h3_continuity.delivery", "h3_continuity/delivery.py")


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
            self.assertEqual(aud_clip.attrib["role"], "music")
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
        self.assertEqual(ids, ["fcpxml", "edl"])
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

        def _set_mod(name, mod):
            if name not in saved:
                saved[name] = sys.modules.get(name)
            sys.modules[name] = mod

        def _load_saved(name, rel_path):
            if name not in saved:
                saved[name] = sys.modules.get(name)
            return _load_module(name, rel_path)

        def _restore():
            for name, prev in saved.items():
                if prev is None:
                    sys.modules.pop(name, None)
                else:
                    sys.modules[name] = prev

        self.addCleanup(_restore)

        if "h3_continuity.timeline_api" not in sys.modules:
            tpkg = types.ModuleType("h3_continuity.timeline_api")
            tpkg.__path__ = [str(REPO_ROOT / "h3_continuity" / "timeline_api")]
            _set_mod("h3_continuity.timeline_api", tpkg)

        for stub_name in ("audio_tracks", "nodes", "store", "timeline", "timeline_node", "track_output"):
            full = f"h3_continuity.{stub_name}"
            if full not in sys.modules:
                _set_mod(full, types.ModuleType(full))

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
        return arts, out_root, APIError, artifacts_mod

    def test_timeline_api_export_interchange_fcpxml_and_edl_artifacts(self):
        with tempfile.TemporaryDirectory() as td:
            arts, out_root, APIError, artifacts_mod = self._make_artifacts(td)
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

            tl_node.request_export_interchange = _req_interchange

            for mod_name, cls_name in (
                ("h3_continuity.timeline_api.records", "Records"),
                ("h3_continuity.timeline_api.profiles", "Profiles"),
                ("h3_continuity.timeline_api.jobs", "Jobs"),
            ):
                if mod_name not in sys.modules:
                    m = types.ModuleType(mod_name)
                    setattr(m, cls_name, object)
                    sys.modules[mod_name] = m

            service_mod = _load_module("h3_continuity.timeline_api.service", "h3_continuity/timeline_api/service.py")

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
            arts, out_root, _APIError, _artifacts_mod = DeliveryCapabilitiesAndTimelineAPIInterchangeTests._make_artifacts(
                DeliveryCapabilitiesAndTimelineAPIInterchangeTests(), td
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

            tl_node.request_export_interchange = _req_interchange
            tl_node.request_export_stems = _req_stems

            service_mod = _load_module("h3_continuity.timeline_api.service", "h3_continuity/timeline_api/service.py")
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


if __name__ == "__main__":
    unittest.main()
