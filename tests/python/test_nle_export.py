"""Comprehensive unit & route integration tests for Industry NLE Timeline Export (`h3_continuity/nle_export.py`)."""

from __future__ import annotations

import asyncio
import hashlib
import io
import json
import os
import re
import struct
import tempfile
import unittest
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from h3_continuity import nle_export, project_store, routes


def _strip_doctype(xml_text: str) -> str:
    return re.sub(r"<!DOCTYPE[^>]+>\s*", "", xml_text, count=1)


def _write_fake_safetensors(path: str, h3c_meta: dict) -> None:
    header_obj = {
        "__metadata__": {"h3c": json.dumps(h3c_meta)},
        "dummy": {"dtype": "F32", "shape": [1], "data_offsets": [0, 4]},
    }
    header_bytes = json.dumps(header_obj).encode("utf-8")
    with open(path, "wb") as f:
        f.write(struct.pack("<Q", len(header_bytes)))
        f.write(header_bytes)
        f.write(b"\x00\x00\x00\x00")


class _FakeJsonRequest:
    def __init__(self, body, query=None):
        self._body = body
        self.query = query or {}

    async def json(self):
        if isinstance(self._body, Exception):
            raise self._body
        return self._body


class NleExportFormatsTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.seq_root = self.root / "h3_sequences"
        self.seq_dir = self.seq_root / "neo_noir"
        self.seq_dir.mkdir(parents=True)
        self.input_dir = self.root / "input"
        self.input_dir.mkdir(parents=True)

        # Write fake active segment, stack, bridge, archived take, and audio files
        (self.seq_dir / "seg_0001.mp4").write_bytes(b"FAKE_MP4_SEG_1_85F")
        (self.seq_dir / "seg_0002.mp4").write_bytes(b"FAKE_MP4_SEG_2_48F")
        (self.seq_dir / "stack@b3.mp4").write_bytes(b"FAKE_MP4_COMP_STACK_B3_39F")
        (self.seq_dir / "bridge_b2.mp4").write_bytes(b"FAKE_MP4_INSERT_BRIDGE_29F")
        (self.seq_dir / "bridge_b3.mp4").write_bytes(b"FAKE_MP4_EDIT_BRIDGE_29F")
        (self.input_dir / "theme.wav").write_bytes(b"RIFF_FAKE_WAV_SCORE")

        manifest = {
            "version": 1,
            "name": "neo_noir",
            "segments": [
                {
                    "index": 1,
                    "stem": "seg_0001",
                    "frames": 85,
                    "context_frames": 0,
                    "created": "2026-12-25T10:00:00Z",
                    "audio_sample_rate": 48000,
                    "timeline": {"box": "b1", "seed": 11},
                    "video": {"file": "seg_0001.mp4", "played_frames": 85, "width": 1280, "height": 720, "fps": 24},
                },
                {
                    "index": 2,
                    "stem": "seg_0002",
                    "frames": 87,
                    "context_frames": 39,
                    "created": "2026-12-25T10:05:00Z",
                    "audio_sample_rate": 48000,
                    "timeline": {"box": "b2", "seed": 22},
                    "video": {"file": "seg_0002.mp4", "played_frames": 48, "width": 1280, "height": 720, "fps": 24},
                },
                {
                    "index": 3,
                    "stem": "stack@b3",
                    "stack": True,
                    "frames": 39,
                    "context_frames": 0,
                    "created": "2026-12-25T10:10:00Z",
                    "audio_sample_rate": 48000,
                    "timeline": {"box": "b3", "seed": 33},
                    "video": {"file": "stack@b3.mp4", "played_frames": 39, "width": 1280, "height": 720, "fps": 24},
                },
            ],
            "bridges": [
                {
                    "box": "b2",
                    "stem": "bridge@b2",
                    "frames": 34,
                    "context_frames": 5,
                    "audio_sample_rate": 48000,
                    "timeline": {"bridge": "b2", "mode": "insert", "frames": 29},
                    "video": {"file": "bridge_b2.mp4", "played_frames": 29, "width": 1280, "height": 720, "fps": 24},
                },
                {
                    "box": "b3",
                    "stem": "bridge@b3",
                    "frames": 39,
                    "context_frames": 10,
                    "audio_sample_rate": 48000,
                    "timeline": {"bridge": "b3", "mode": "edit", "left": 14, "right": 15},
                    "video": {"file": "bridge_b3.mp4", "played_frames": 29, "width": 1280, "height": 720, "fps": 24},
                },
            ],
            "patches": [],
        }
        (self.seq_dir / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")

        # Timeline featuring:
        # - b1: 85f base clip with non-destructive trim_in=10, trim_out=70 (60f visible, preserving 10f head & 15f tail handles!)
        # - inserted 29f bridge before b2
        # - b2: 48f clip (exact: true, cut: true)
        # - zero-time edit bridge before b3 (left=14, right=15, total=29f, audio_mode="keep_original")
        # - b3: 73f clip trimmed to [10, 49) = 39f visible WITH an active audio mute patch -> resolves to stack@b3.mp4!
        # - audio_clips: audio4 uploaded soundtrack window
        # - markers: standard + Chapter marker
        # - timed_text: 2 subtitle cues
        self.timeline = {
            "version": 1,
            "requires": ["clip-edits-1", "join-bridges-1"],
            "prompt": "Rainy neon street.",
            "story": {"title": "Neo Noir Cut"},
            "boxes": [
                {
                    "id": "b1",
                    "frames": 85,
                    "exact": True,
                    "cut": True,
                    "seed": 11,
                    "prompt": "Detective steps out.",
                    "trim_in": 10,
                    "trim_out": 70,
                },
                {
                    "id": "b2",
                    "frames": 48,
                    "exact": True,
                    "cut": True,
                    "seed": 22,
                    "prompt": "Car pulls up.",
                },
                {
                    "id": "b3",
                    "frames": 73,
                    "exact": True,
                    "cut": True,
                    "seed": 33,
                    "prompt": "Close-up dialogue.",
                    "trim_in": 10,
                    "trim_out": 49,
                    "patches": [
                        {
                            "id": "p_mute",
                            "kind": "audio_patch",
                            "audio_mode": "mute",
                            "in_frame": 12,
                            "out_frame": 24,
                        }
                    ],
                },
            ],
            "bridges": [
                {"before": "b2", "mode": "insert", "frames": 29, "seed": 101, "prompt": "Camera whip pan."},
                {
                    "before": "b3",
                    "mode": "edit",
                    "left": 14,
                    "right": 15,
                    "audio_mode": "keep_original",
                    "seam_mode": "motion_blur",
                    "seed": 102,
                    "prompt": "Rack focus across shoulder.",
                },
            ],
            "audio_clips": [
                {
                    "slot": "audio4",
                    "file": {"filename": "theme.wav", "subfolder": "", "type": "input"},
                    "start": 0.0,
                    "source_start": 2.0,
                    "duration": 5.0,
                    "in_full_video": False,
                }
            ],
            "markers": [
                {"id": "m1", "frame": 24, "label": "Clue spotted", "color": "#22c55e"},
                {"id": "m2", "frame": 60, "label": "Chapter 2: Arrival", "color": "#ef4444"},
            ],
            "timed_text": {
                "version": 1,
                "source_name": "dialogue.json",
                "source_sha256": "a" * 64,
                "enabled": True,
                "audio_slot": "audio4",
                "sync_audio": False,
                "start": 0.0,
                "source_start": 0.0,
                "duration": 8.0,
                "direction": "",
                "cues": [
                    {"id": "c1", "start": 0.5, "end": 2.0, "text": "Where were you at midnight?"},
                    {"id": "c2", "start": 3.0, "end": 4.5, "text": "Right here in the rain."},
                ],
            },
        }

    def test_fcpxml_1_10_rational_timecodes_handles_bridges_markers_and_captions(self) -> None:
        res = nle_export.export_timeline(
            self.timeline,
            format="fcpxml",
            folder=str(self.seq_dir),
            settings={"width": 1280, "height": 720},
            audio_roots={"input": str(self.input_dir)},
        )
        self.assertTrue(res["ok"])
        self.assertEqual(res["format"], "fcpxml")
        self.assertEqual(res["filename"], "Neo_Noir_Cut.fcpxml")
        xml_text = res["content"]
        self.assertIn("<!DOCTYPE fcpxml>", xml_text)

        root = ET.fromstring(_strip_doctype(xml_text))
        self.assertEqual(root.tag, "fcpxml")
        self.assertEqual(root.attrib["version"], "1.11")

        fmt_el = root.find("./resources/format")
        self.assertIsNotNone(fmt_el)
        self.assertEqual(fmt_el.attrib["frameDuration"], "100/2400s")
        self.assertEqual((fmt_el.attrib["width"], fmt_el.attrib["height"]), ("1280", "720"))

        # Total output duration: b1(60) + insert_br_b2(29) + [b2(48-14=34) + edit_br_b3(29) + b3(39-15=24) == 87] = 176f!
        seq_el = root.find("./library/event/project/sequence")
        self.assertIsNotNone(seq_el)
        self.assertEqual(seq_el.attrib["duration"], "17600/2400s")

        spine_clips = seq_el.findall("./spine/asset-clip")
        self.assertEqual(len(spine_clips), 5)

        # 1. b1 preserves full 85f underlying asset while trimmed non-destructively to start=10f duration=60f
        c_b1 = spine_clips[0]
        self.assertEqual((c_b1.attrib["offset"], c_b1.attrib["start"], c_b1.attrib["duration"]), ("0s", "1000/2400s", "6000/2400s"))
        b1_asset = root.find(f"./resources/asset[@id='{c_b1.attrib['ref']}']")
        self.assertEqual(b1_asset.attrib["duration"], "8500/2400s")

        # 2. Inserted bridge before b2: 29f at offset 60f
        c_br2 = spine_clips[1]
        self.assertEqual((c_br2.attrib["offset"], c_br2.attrib["start"], c_br2.attrib["duration"]), ("6000/2400s", "0s", "2900/2400s"))

        # 3. b2 shortened by edit bridge left=14 -> 48 - 14 = 34f at offset 89f
        c_b2 = spine_clips[2]
        self.assertEqual((c_b2.attrib["offset"], c_b2.attrib["start"], c_b2.attrib["duration"]), ("8900/2400s", "0s", "3400/2400s"))

        # 4. Zero-time edit bridge before b3: 29f at offset 123f
        c_br3 = spine_clips[3]
        self.assertEqual((c_br3.attrib["offset"], c_br3.attrib["start"], c_br3.attrib["duration"]), ("12300/2400s", "0s", "2900/2400s"))

        # 5. b3 resolves to active comp stack@b3.mp4 (39f stack) with head cut right=15 -> start=15f duration=24f
        c_b3 = spine_clips[4]
        self.assertEqual((c_b3.attrib["offset"], c_b3.attrib["start"], c_b3.attrib["duration"]), ("15200/2400s", "1500/2400s", "2400/2400s"))
        b3_asset = root.find(f"./resources/asset[@id='{c_b3.attrib['ref']}']")
        self.assertEqual(b3_asset.attrib["name"], "stack@b3.mp4")

        # Markers: m1 at tl frame 24 inside b1 (start=10 + 24 = 34f); m2 ("Chapter 2: Arrival") shifted by +29f bridge -> 89f (start=0s on c_b2!)
        std_markers = seq_el.findall(".//marker")
        chap_markers = seq_el.findall(".//chapter-marker")
        self.assertEqual(len(std_markers), 1)
        self.assertEqual((std_markers[0].attrib["value"], std_markers[0].attrib["start"]), ("Clue spotted", "3400/2400s"))
        self.assertEqual(len(chap_markers), 1)
        self.assertEqual((chap_markers[0].attrib["value"], chap_markers[0].attrib["start"]), ("Chapter 2: Arrival", "0s"))

        # Captions emit matching <text-style-def id="ts{i}"> for every <text-style ref="ts{i}">
        captions = seq_el.findall(".//caption")
        self.assertEqual(len(captions), 2)
        for cap in captions:
            ref_id = cap.find("./text/text-style").attrib["ref"]
            tsd = cap.find(f"./text-style-def[@id='{ref_id}']/text-style")
            self.assertIsNotNone(tsd, f"Missing <text-style-def id={ref_id!r}> on <caption>")
        neg_lane_audio = [el for el in seq_el.findall(".//asset-clip") if int(el.attrib.get("lane", "0")) < 0]
        self.assertGreaterEqual(len(neg_lane_audio), 2)

    def test_otio_timeline_1_schema_rational_time_and_split_sync_audio(self) -> None:
        res = nle_export.export_timeline(
            self.timeline,
            format="otio",
            folder=str(self.seq_dir),
            audio_roots={"input": str(self.input_dir)},
        )
        doc = json.loads(res["content"])
        self.assertEqual(doc["OTIO_SCHEMA"], "Timeline.1")
        self.assertEqual(doc["name"], "Neo Noir Cut")
        self.assertEqual(doc["global_start_time"], {"OTIO_SCHEMA": "RationalTime.1", "rate": 24.0, "value": 0.0})

        stack = doc["tracks"]
        self.assertEqual(stack["OTIO_SCHEMA"], "Stack.1")
        self.assertEqual(len(stack["markers"]), 2)
        self.assertEqual(stack["markers"][0]["OTIO_SCHEMA"], "Marker.2")
        self.assertEqual(stack["markers"][0]["color"], "GREEN")
        self.assertEqual(stack["markers"][0]["marked_range"]["start_time"]["value"], 24.0)
        self.assertEqual(stack["markers"][1]["color"], "RED")
        self.assertEqual(stack["markers"][1]["marked_range"]["start_time"]["value"], 89.0)

        v_tracks = [t for t in stack["children"] if t["kind"] == "Video"]
        a_tracks = [t for t in stack["children"] if t["kind"] == "Audio"]
        self.assertEqual(len(v_tracks), 1)
        self.assertEqual(len(a_tracks), 2)  # 1 split sync dialogue track (for keep_original edit bridge) + 1 audio4 track!

        v1_clips = v_tracks[0]["children"]
        self.assertEqual(len(v1_clips), 5)
        self.assertEqual(sum(c["source_range"]["duration"]["value"] for c in v1_clips), 176.0)
        self.assertEqual(v1_clips[0]["source_range"]["start_time"]["value"], 10.0)
        self.assertEqual(v1_clips[0]["source_range"]["duration"]["value"], 60.0)
        self.assertEqual(v1_clips[0]["media_reference"]["available_range"]["duration"]["value"], 85.0)

        # Sync audio track keeps full untouched b2 (48f) and b3 (39f) audio across the zero-time keep_original edit bridge!
        sync_track = a_tracks[0]
        self.assertEqual([c["source_range"]["duration"]["value"] for c in sync_track["children"]], [60.0, 29.0, 48.0, 39.0])
        self.assertEqual(sum(c["source_range"]["duration"]["value"] for c in sync_track["children"]), 176.0)

    def test_cmx3600_edl_24fps_timecodes_across_trims_bridges_markers_and_audio(self) -> None:
        res = nle_export.export_timeline(
            self.timeline,
            format="edl",
            folder=str(self.seq_dir),
            audio_roots={"input": str(self.input_dir)},
        )
        edl = res["content"]
        self.assertIn("TITLE: Neo Noir Cut", edl)
        self.assertIn("FCM: NON-DROP FRAME", edl)
        # Event 001: b1 source [00:00:00:10 .. 00:00:02:22] -> record [01:00:00:00 .. 01:00:02:12] (60 frames)
        self.assertIn("00:00:00:10 00:00:02:22 01:00:00:00 01:00:02:12", edl)
        # Event 002: inserted 29f bridge -> record [01:00:02:12 .. 01:00:03:17]
        self.assertIn("00:00:00:00 00:00:01:05 01:00:02:12 01:00:03:17", edl)
        # Marker locators & subtitle comments (Resolve marker format + subtitle + audio track)
        self.assertIn("Clue spotted", edl)
        self.assertIn("Chapter 2: Arrival", edl)
        self.assertIn("* SUBTITLE:", edl)
        self.assertIn("* FROM CLIP NAME: theme.wav", edl)

    def test_multitrack_lanes_and_overlap_switches_dissolves_across_fcpxml_otio_and_edl(self) -> None:
        mt_timeline = {
            "version": 1,
            "requires": ["timeline-tracks-1", "clip-edits-1"],
            "tracks": [
                {"id": "v1", "type": "video", "name": "V1"},
                {"id": "v2", "type": "video", "name": "V2"},
            ],
            "boxes": [
                {"id": "main1", "track": "v1", "start": 0, "frames": 60, "exact": True, "cut": True, "seed": 1, "prompt": "A1"},
                {"id": "broll", "track": "v2", "start": 30, "frames": 60, "exact": True, "cut": True, "seed": 2, "prompt": "B"},
                {"id": "main2", "track": "v1", "start": 70, "frames": 50, "exact": True, "cut": True, "seed": 3, "prompt": "A2"},
            ],
            "overlap_switches": [
                {"id": "sw_in", "from": "main1", "to": "broll", "at": 45, "fade": 6, "sound": "main1"},
                {"id": "sw_out", "from": "broll", "to": "main2", "at": 80, "fade": 6, "sound": "main2"},
            ],
        }

        # 1. FCPXML 1.11: V1 primary spine + V2 connected clip on lane="1" with adjust-blend opacity keyframes & no caption collision
        mt_with_cap = {**mt_timeline, "timed_text": self.timeline["timed_text"]}
        fcp = nle_export.export_timeline(mt_with_cap, format="fcpxml")["content"]
        fcp_root = ET.fromstring(_strip_doctype(fcp))
        v2_clip = fcp_root.find(".//asset-clip[@lane='1']")
        self.assertIsNotNone(v2_clip)
        self.assertIsNotNone(v2_clip.find("./adjust-blend"))
        # Captions placed on lane = max_video_lane + 1 = "2" (never colliding with V2 lane="1")
        mt_caps = fcp_root.findall(".//caption")
        self.assertEqual(len(mt_caps), 2)
        self.assertTrue(all(c.attrib["lane"] == "2" for c in mt_caps))

        # 2. OTIO: 2 Video Track.1 lanes with Transition.1 SMPTE_Dissolve
        otio_doc = json.loads(nle_export.export_timeline(mt_timeline, format="otio")["content"])
        v_tracks = [t for t in otio_doc["tracks"]["children"] if t["kind"] == "Video"]
        self.assertEqual([t["name"] for t in v_tracks], ["V1", "V2"])
        v2_children = v_tracks[1]["children"]
        v2_transitions = [c for c in v2_children if c["OTIO_SCHEMA"] == "Transition.1"]
        self.assertEqual(len(v2_transitions), 2)
        self.assertEqual(v2_transitions[0]["transition_type"], "SMPTE_Dissolve")

        # 3. CMX3600 EDL: valid events for V1 spine
        edl = nle_export.export_timeline(mt_timeline, format="edl")["content"]
        self.assertIn("001", edl)
        self.assertIn("BL", edl)

    def test_speed_reverse_disabled_and_zip_compression_types(self) -> None:
        tl = {
            "version": 1,
            "requires": ["clip-edits-1", "audio-mix-1"],
            "story": {"title": "Retime Disable Zip"},
            "boxes": [
                {"id": "b1", "frames": 85, "exact": True, "cut": True, "seed": 11, "prompt": "Fast rev", "speed": 2.0, "reverse": True},
                {"id": "b2", "frames": 48, "exact": True, "cut": True, "seed": 22, "prompt": "Off", "disabled": True},
            ],
            "audio_clips": [
                {
                    "slot": "audio4",
                    "file": {"filename": "theme.wav", "subfolder": "", "type": "input"},
                    "start": 0.0,
                    "source_start": 0.0,
                    "duration": 2.0,
                    "in_full_video": False,
                    "volume_keyframes": [{"t_sec": 0.0, "gain_db": -6.0}, {"t_sec": 2.0, "gain_db": 0.0}],
                }
            ],
        }
        fcp = nle_export.export_timeline(tl, format="fcpxml", folder=str(self.seq_dir), audio_roots={"input": str(self.input_dir)})["content"]
        root = ET.fromstring(_strip_doctype(fcp))
        spine_clips = root.findall("./library/event/project/sequence/spine/asset-clip")
        self.assertIsNotNone(spine_clips[0].find("./timeMap"))
        self.assertEqual(spine_clips[1].attrib.get("enabled"), "0")
        # volume_keyframes emitted as <adjust-volume><param name="amount"><keyframeAnimation>
        vol_kfs = root.findall(".//adjust-volume/param[@name='amount']/keyframeAnimation/keyframe")
        self.assertGreaterEqual(len(vol_kfs), 2)

        edl = nle_export.export_timeline(tl, format="edl", folder=str(self.seq_dir), audio_roots={"input": str(self.input_dir)})["content"]
        self.assertIn("M2   ", edl)
        self.assertIn("BL", edl)

        otio_doc = json.loads(nle_export.export_timeline(tl, format="otio", folder=str(self.seq_dir), audio_roots={"input": str(self.input_dir)})["content"])
        v1 = [t for t in otio_doc["tracks"]["children"] if t["kind"] == "Video"][0]
        self.assertEqual(v1["children"][0]["effects"][0]["OTIO_SCHEMA"], "LinearTimeWarp.1")
        self.assertEqual(v1["children"][0]["effects"][0]["time_scalar"], -2.0)
        self.assertFalse(v1["children"][1]["enabled"])

        # ZIP compression type honors ctype: .mp4 uses ZIP_STORED, .wav uses ZIP_DEFLATED
        zip_res = nle_export.export_timeline(
            tl, format="zip", include_media=True, folder=str(self.seq_dir), audio_roots={"input": str(self.input_dir)}, return_bytes=True
        )
        with zipfile.ZipFile(io.BytesIO(zip_res["raw_bytes"]), "r") as zf:
            mp4_info = next(i for i in zf.infolist() if i.filename.startswith("media/") and i.filename.endswith(".mp4"))
            wav_info = next(i for i in zf.infolist() if i.filename.startswith("media/") and i.filename.endswith(".wav"))
            self.assertEqual(mp4_info.compress_type, zipfile.ZIP_STORED)
            self.assertEqual(wav_info.compress_type, zipfile.ZIP_DEFLATED)

    def test_portable_zip_bundle_with_and_without_included_media_and_razor_split_dedup(self) -> None:
        # Also verify archived take lookup via pure-stdlib safetensors reader + deduplicated media bundling
        take_dir = self.seq_dir / "takes" / "seg_0001_archived"
        take_dir.mkdir(parents=True)
        (take_dir / "seg_0001.mp4").write_bytes(b"ARCHIVED_SPLIT_TAKE_BYTES")
        _write_fake_safetensors(
            str(take_dir / "seg_0001.safetensors"),
            {
                "index": 1,
                "stem": "seg_0001",
                "frames": 85,
                "context_frames": 0,
                "created": "2026-12-25T09:00:00Z",
                "timeline": {"box": "s1", "seed": 99},
                "video": {"file": "seg_0001.mp4", "played_frames": 85, "fps": 24},
            },
        )
        split_tl = {
            "version": 1,
            "requires": ["clip-edits-1"],
            "story": {"title": "Split Archive"},
            "boxes": [
                {
                    "id": "s1",
                    "frames": 85,
                    "exact": True,
                    "cut": True,
                    "seed": 99,
                    "prompt": "Left half",
                    "source_take": "2026-12-25T09:00:00Z",
                    "trim_in": 0,
                    "trim_out": 40,
                },
                {
                    "id": "s2",
                    "frames": 85,
                    "exact": True,
                    "cut": True,
                    "seed": 99,
                    "prompt": "Right half",
                    "source_take": "2026-12-25T09:00:00Z",
                    "trim_in": 40,
                    "trim_out": 85,
                },
            ],
            "timed_text": self.timeline["timed_text"],
        }

        # Lightweight ZIP (include_media=False)
        light = nle_export.export_timeline(split_tl, format="zip", include_media=False, folder=str(self.seq_dir))
        self.assertEqual(light["format"], "zip")
        self.assertEqual(light["summary"]["bundled_media_files"], 0)
        raw_light = io.BytesIO(nle_export.export_timeline(split_tl, format="zip", include_media=False, folder=str(self.seq_dir), return_bytes=True)["raw_bytes"])
        with zipfile.ZipFile(raw_light, "r") as zf:
            names = set(zf.namelist())
            self.assertIn("Split_Archive.fcpxml", names)
            self.assertIn("Split_Archive.otio", names)
            self.assertIn("Split_Archive.edl", names)
            self.assertIn("Split_Archive.srt", names)
            self.assertIn("media/manifest.json", names)
            srt_text = zf.read("Split_Archive.srt").decode("utf-8")
            self.assertIn("00:00:00,500 --> 00:00:02,000", srt_text)
            self.assertIn("Where were you at midnight?", srt_text)
            fcp_rel = zf.read("Split_Archive.fcpxml").decode("utf-8")
            self.assertIn('src="./media/seg_0001.mp4"', fcp_rel)

        # Full media-relocated ZIP (include_media=True): shared source_take is bundled ONCE in media/!
        out_zip = self.root / "exports" / "split_full.zip"
        full = nle_export.export_timeline(
            split_tl,
            format="zip",
            include_media=True,
            folder=str(self.seq_dir),
            output_path=out_zip,
        )
        self.assertTrue(out_zip.is_file())
        self.assertEqual(full["saved_path"], str(out_zip))
        self.assertEqual(full["summary"]["bundled_media_files"], 1)
        with zipfile.ZipFile(out_zip, "r") as zf:
            self.assertEqual(zf.read("media/seg_0001.mp4"), b"ARCHIVED_SPLIT_TAKE_BYTES")
            reloc = json.loads(zf.read("media/manifest.json").decode("utf-8"))
            self.assertEqual(reloc["bundled_media_files"], 1)
            self.assertEqual(
                reloc["media"][0]["sha256"],
                hashlib.sha256(b"ARCHIVED_SPLIT_TAKE_BYTES").hexdigest(),
            )

        # Disk-path return mode (return_file_path=True) returns managed temp file without buffering raw_bytes
        stage_dir = self.root / "zip_stage"
        disk_res = nle_export.export_timeline(
            split_tl,
            format="zip",
            include_media=True,
            folder=str(self.seq_dir),
            return_file_path=True,
            temp_dir=stage_dir,
        )
        self.assertNotIn("raw_bytes", disk_res)
        self.assertTrue(disk_res["temp_file"])
        disk_zip = Path(disk_res["file_path"])
        try:
            self.assertTrue(disk_zip.is_file())
            disk_bytes = disk_zip.read_bytes()
            self.assertEqual(disk_res["size"], len(disk_bytes))
            self.assertEqual(disk_res["sha256"], hashlib.sha256(disk_bytes).hexdigest())
            with zipfile.ZipFile(disk_zip, "r") as zf:
                self.assertEqual(zf.read("media/seg_0001.mp4"), b"ARCHIVED_SPLIT_TAKE_BYTES")
        finally:
            if disk_zip.exists():
                disk_zip.unlink()

        # Direct programmatic return_bytes=True cleans up its temporary file automatically
        before_stage = set(os.listdir(stage_dir))
        bytes_res = nle_export.export_timeline(
            split_tl,
            format="zip",
            include_media=False,
            folder=str(self.seq_dir),
            return_bytes=True,
            temp_dir=stage_dir,
        )
        self.assertIsInstance(bytes_res["raw_bytes"], bytes)
        self.assertEqual(bytes_res["sha256"], hashlib.sha256(bytes_res["raw_bytes"]).hexdigest())
        self.assertEqual(set(os.listdir(stage_dir)), before_stage)

        # return_file_path=True with output_path returns a request-private temp file decoupled from saved_path
        shared_dest = self.root / "shared_export.zip"
        private_res = nle_export.export_timeline(
            split_tl,
            format="zip",
            include_media=True,
            folder=str(self.seq_dir),
            output_path=shared_dest,
            return_file_path=True,
            temp_dir=stage_dir,
        )
        self.assertTrue(private_res["temp_file"])
        self.assertEqual(Path(private_res["saved_path"]), shared_dest)
        private_zip = Path(private_res["file_path"])
        try:
            self.assertNotEqual(private_zip.resolve(), shared_dest.resolve())
            self.assertTrue(private_zip.is_file())
            self.assertTrue(shared_dest.is_file())
            original_bytes = shared_dest.read_bytes()
            # Mutating or replacing shared_dest later must not affect the request-private file
            shared_dest.write_bytes(b"OVERWRITTEN_BY_ANOTHER_EXPORT")
            private_bytes = private_zip.read_bytes()
            self.assertEqual(private_bytes, original_bytes)
            self.assertEqual(private_res["size"], len(private_bytes))
            self.assertEqual(private_res["sha256"], hashlib.sha256(private_bytes).hexdigest())
        finally:
            if private_zip.exists():
                private_zip.unlink()

    def test_corrupt_manifest_raises_while_missing_manifest_preserves_offline_export(self) -> None:
        simple_tl = {
            "version": 1,
            "boxes": [{"id": "b1", "frames": 48, "exact": True, "cut": True, "seed": 1, "prompt": "Shot"}],
        }

        # Missing manifest.json on an unrendered sequence still succeeds with offline media,
        # including when a clip requires compositing and materialize_stacks=True
        unrendered_dir = self.seq_root / "unrendered_seq"
        unrendered_dir.mkdir()
        ok_res = nle_export.export_timeline(simple_tl, format="otio", folder=str(unrendered_dir))
        self.assertTrue(ok_res["ok"])
        self.assertEqual(ok_res["summary"]["online_assets"], 0)

        offline_comp_tl = {
            "version": 1,
            "requires": ["clip-edits-1"],
            "boxes": [
                {
                    "id": "b1",
                    "frames": 48,
                    "exact": True,
                    "cut": True,
                    "seed": 1,
                    "prompt": "Offline composited shot",
                    "patches": [{"id": "p1", "kind": "audio_patch", "audio_mode": "mute", "in_frame": 0, "out_frame": 24}],
                }
            ],
        }
        (unrendered_dir / "stack@b1.mp4").write_bytes(b"STALE_OFFLINE_STACK")
        with mock.patch("h3_continuity.stacks.substitute", side_effect=AssertionError("should not materialize offline clip")):
            offline_comp_res = nle_export.export_timeline(
                offline_comp_tl, format="otio", folder=str(unrendered_dir), materialize_stacks=True
            )
        self.assertTrue(offline_comp_res["ok"])
        self.assertEqual(offline_comp_res["summary"]["online_assets"], 0)
        self.assertNotIn("stack@b1.mp4", offline_comp_res["content"])

        # Invalid JSON in manifest.json fails fast with manifest path in error
        bad_json_dir = self.seq_root / "bad_json_seq"
        bad_json_dir.mkdir()
        (bad_json_dir / "manifest.json").write_text("{corrupt json", encoding="utf-8")
        with self.assertRaises(ValueError) as ctx:
            nle_export.export_timeline(simple_tl, format="fcpxml", folder=str(bad_json_dir))
        self.assertIn("manifest.json", str(ctx.exception))

        # Non-object JSON in manifest.json fails fast
        bad_type_dir = self.seq_root / "bad_type_seq"
        bad_type_dir.mkdir()
        (bad_type_dir / "manifest.json").write_text("[]", encoding="utf-8")
        with self.assertRaises(ValueError) as ctx_type:
            nle_export.export_timeline(simple_tl, format="otio", folder=str(bad_type_dir))
        self.assertIn("manifest.json", str(ctx_type.exception))

        # Unreadable manifest.json (directory) raises OSError
        dir_manifest_seq = self.seq_root / "dir_manifest_seq"
        (dir_manifest_seq / "manifest.json").mkdir(parents=True)
        with self.assertRaises(OSError) as ctx_os:
            nle_export.export_timeline(simple_tl, format="edl", folder=str(dir_manifest_seq))
        self.assertIn("manifest.json", str(ctx_os.exception))

    def test_stack_compositing_failure_and_stale_stack_file_rejection(self) -> None:
        comp_dir = self.seq_root / "comp_fail_seq"
        comp_dir.mkdir()
        (comp_dir / "seg_0001.mp4").write_bytes(b"RAW_BASE_CLIP")
        (comp_dir / "stack@c1.mp4").write_bytes(b"STALE_UNVALIDATED_STACK")
        base_manifest = {
            "version": 1,
            "name": "comp_fail_seq",
            "segments": [
                {
                    "index": 1,
                    "stem": "seg_0001",
                    "frames": 48,
                    "context_frames": 0,
                    "audio_sample_rate": 48000,
                    "timeline": {"box": "c1", "seed": 1},
                    "video": {"file": "seg_0001.mp4", "played_frames": 48, "width": 1280, "height": 720, "fps": 24},
                }
            ],
            "bridges": [],
            "patches": [],
        }
        (comp_dir / "manifest.json").write_text(json.dumps(base_manifest), encoding="utf-8")
        comp_tl = {
            "version": 1,
            "requires": ["clip-edits-1"],
            "boxes": [
                {
                    "id": "c1",
                    "frames": 48,
                    "exact": True,
                    "cut": True,
                    "seed": 1,
                    "prompt": "Comp shot",
                    "patches": [{"id": "p1", "kind": "audio_patch", "audio_mode": "mute", "in_frame": 0, "out_frame": 24}],
                }
            ],
        }

        # 1. host_stacks.substitute exception propagates when materialize_stacks=True
        with mock.patch("h3_continuity.stacks.substitute", side_effect=RuntimeError("stack compose boom")):
            with self.assertRaisesRegex(RuntimeError, "stack compose boom"):
                nle_export.export_timeline(comp_tl, format="otio", folder=str(comp_dir), materialize_stacks=True)

        # 2. When host_stacks.substitute omits a validated stack entry, materialize_stacks=True fails
        #    instead of exporting stale stack@c1.mp4 or raw seg_0001.mp4
        with mock.patch("h3_continuity.stacks.substitute", return_value=(base_manifest, [])):
            with self.assertRaisesRegex(ValueError, "c1"):
                nle_export.export_timeline(comp_tl, format="fcpxml", folder=str(comp_dir), materialize_stacks=True)

            # Under materialize_stacks=False, stale unvalidated stack@c1.mp4 is still never exported
            pure_res = nle_export.export_timeline(comp_tl, format="fcpxml", folder=str(comp_dir), materialize_stacks=False)
            self.assertNotIn("stack@c1.mp4", pure_res["content"])
            self.assertIn("seg_0001.mp4", pure_res["content"])

        # 3. Out-of-range composited clip is ignored under In/Out range export even when its stack fails,
        #    while an in-range rendered composited clip still fails fast
        range_dir = self.seq_root / "range_comp_seq"
        range_dir.mkdir()
        (range_dir / "seg_0001.mp4").write_bytes(b"CLIP_ONE")
        (range_dir / "seg_0002.mp4").write_bytes(b"CLIP_TWO_NEEDS_STACK")
        range_manifest = {
            "version": 1,
            "name": "range_comp_seq",
            "segments": [
                {
                    "index": 1,
                    "stem": "seg_0001",
                    "frames": 48,
                    "context_frames": 0,
                    "audio_sample_rate": 48000,
                    "timeline": {"box": "r1", "seed": 1},
                    "video": {"file": "seg_0001.mp4", "played_frames": 48, "width": 1280, "height": 720, "fps": 24},
                },
                {
                    "index": 2,
                    "stem": "seg_0002",
                    "frames": 48,
                    "context_frames": 0,
                    "audio_sample_rate": 48000,
                    "timeline": {"box": "r2", "seed": 2},
                    "video": {"file": "seg_0002.mp4", "played_frames": 48, "width": 1280, "height": 720, "fps": 24},
                },
            ],
            "bridges": [],
            "patches": [],
        }
        (range_dir / "manifest.json").write_text(json.dumps(range_manifest), encoding="utf-8")
        range_tl = {
            "version": 1,
            "requires": ["clip-edits-1"],
            "boxes": [
                {"id": "r1", "frames": 48, "exact": True, "cut": True, "seed": 1, "prompt": "Clean in-range shot"},
                {
                    "id": "r2",
                    "frames": 48,
                    "exact": True,
                    "cut": True,
                    "seed": 2,
                    "prompt": "Out-of-range draft stack shot",
                    "patches": [{"id": "p2", "kind": "audio_patch", "audio_mode": "mute", "in_frame": 0, "out_frame": 24}],
                },
            ],
        }
        with mock.patch("h3_continuity.stacks.substitute", side_effect=RuntimeError("out-of-range stack boom")) as mock_sub:
            in_range_ok = nle_export.export_timeline(
                range_tl,
                format="otio",
                folder=str(range_dir),
                materialize_stacks=True,
                in_frame=0,
                out_frame=48,
            )
            self.assertTrue(in_range_ok["ok"])
            self.assertEqual(in_range_ok["summary"]["clips"], 1)
            self.assertEqual(in_range_ok["summary"]["online_assets"], 1)
            mock_sub.assert_not_called()

            # Including r2 in the requested range still fails fast
            with self.assertRaisesRegex(RuntimeError, "out-of-range stack boom"):
                nle_export.export_timeline(
                    range_tl,
                    format="otio",
                    folder=str(range_dir),
                    materialize_stacks=True,
                    in_frame=48,
                    out_frame=96,
                )

        # 4. Unrendered clip with a patch alongside a rendered plain clip preserves offline placeholder
        draft_dir = self.seq_root / "draft_comp_seq"
        draft_dir.mkdir()
        (draft_dir / "seg_0001.mp4").write_bytes(b"CLIP_ONE")
        draft_manifest = {
            "version": 1,
            "name": "draft_comp_seq",
            "segments": [range_manifest["segments"][0]],
            "bridges": [],
            "patches": [],
        }
        (draft_dir / "manifest.json").write_text(json.dumps(draft_manifest), encoding="utf-8")
        with mock.patch("h3_continuity.stacks.substitute", side_effect=AssertionError("should not materialize unrendered clip")):
            draft_ok = nle_export.export_timeline(
                range_tl,
                format="otio",
                folder=str(draft_dir),
                materialize_stacks=True,
            )
        self.assertTrue(draft_ok["ok"])
        self.assertEqual(draft_ok["summary"]["clips"], 2)
        self.assertEqual(draft_ok["summary"]["online_assets"], 1)

    def test_standalone_otio_honors_relative_vs_absolute_media_path_mode_and_preserves_zip(self) -> None:
        def _collect_target_urls(otio_doc: dict) -> list[str]:
            urls: list[str] = []
            for track in otio_doc["tracks"]["children"]:
                for child in track.get("children") or ():
                    ref = child.get("media_reference") or {}
                    if ref.get("OTIO_SCHEMA") == "ExternalReference.1":
                        urls.append(ref["target_url"])
            return urls

        rel_res = nle_export.export_timeline(
            self.timeline,
            format="otio",
            folder=str(self.seq_dir),
            audio_roots={"input": str(self.input_dir)},
            media_path_mode="relative",
        )
        rel_urls = _collect_target_urls(json.loads(rel_res["content"]))
        self.assertTrue(rel_urls)
        for url in rel_urls:
            self.assertFalse(url.startswith("file://"), f"Unexpected absolute URI in relative OTIO: {url}")
            self.assertFalse(os.path.isabs(url), f"Unexpected absolute path in relative OTIO: {url}")
        self.assertIn("seg_0001.mp4", rel_urls)
        self.assertIn("stack@b3.mp4", rel_urls)

        # Even without a sequence folder, relative mode must not leak host-absolute file:/// URIs
        no_folder_rel = nle_export.export_timeline(
            self.timeline,
            format="otio",
            folder=None,
            audio_roots={"input": str(self.input_dir)},
            media_path_mode="relative",
        )
        for url in _collect_target_urls(json.loads(no_folder_rel["content"])):
            self.assertFalse(url.startswith("file://"), f"Leaked absolute URI without folder: {url}")

        # Absolute mode emits file:// URIs for online media
        abs_res = nle_export.export_timeline(
            self.timeline,
            format="otio",
            folder=str(self.seq_dir),
            audio_roots={"input": str(self.input_dir)},
            media_path_mode="absolute",
        )
        abs_urls = _collect_target_urls(json.loads(abs_res["content"]))
        self.assertTrue(all(url.startswith("file://") for url in abs_urls), abs_urls)

        # ZIP bundle OTIO continues to use media/... portable archive paths
        zip_res = nle_export.export_timeline(
            self.timeline,
            format="zip",
            include_media=False,
            folder=str(self.seq_dir),
            audio_roots={"input": str(self.input_dir)},
            media_path_mode="relative",
            return_bytes=True,
        )
        with zipfile.ZipFile(io.BytesIO(zip_res["raw_bytes"]), "r") as zf:
            zip_otio = json.loads(zf.read("Neo_Noir_Cut.otio").decode("utf-8"))
            zip_urls = _collect_target_urls(zip_otio)
            self.assertTrue(zip_urls)
            self.assertTrue(all(url.startswith("media/") for url in zip_urls), zip_urls)


class NleExportRouteIntegrationTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.out_dir = self.root / "output"
        self.seq_root = self.out_dir / "h3_sequences"
        self.proj_dir = self.root / "projects"
        self.seq_root.mkdir(parents=True)
        self.proj_dir.mkdir(parents=True)

        self.patch_seq = mock.patch("h3_continuity.nodes.sequences_root", return_value=str(self.seq_root))
        self.patch_proj = mock.patch.object(project_store, "projects_root", return_value=str(self.proj_dir))
        self.patch_seq.start()
        self.patch_proj.start()
        self.addCleanup(self.patch_seq.stop)
        self.addCleanup(self.patch_proj.stop)

    async def test_route_supports_direct_native_target_managed_target_binary_download_and_path_containment(self) -> None:
        # 1. Direct Studio payload + binary download=True
        direct_body = {
            "name": "studio_seq",
            "timeline": json.dumps({
                "version": 1,
                "story": {"title": "Direct Download"},
                "boxes": [{"id": "a", "frames": 48, "exact": True, "cut": True, "seed": 1, "prompt": "Hello"}],
            }),
            "settings": {"width": 1280, "height": 720},
            "format": "fcpxml",
            "download": True,
        }
        resp_dl = await routes.timeline_export_nle(_FakeJsonRequest(direct_body))
        self.assertEqual(resp_dl.status, 200)
        self.assertEqual(resp_dl.headers.get("X-H3C-Export-Filename"), "Direct_Download.fcpxml")
        self.assertIn(b"<fcpxml version=\"1.11\">", resp_dl.body)
        self.assertEqual(resp_dl.headers.get("X-H3C-Export-SHA256"), hashlib.sha256(resp_dl.body).hexdigest())

        # 2. Saved native project target + revision conflict check
        project_store.save_current(
            "proj_nle",
            title="Native Saved Film",
            sequence="native_seq",
            timeline={"version": 1, "boxes": [{"id": "b1", "frames": 22, "seed": 5, "cut": True, "prompt": "Shot"}]},
        )
        native_ok = await routes.timeline_export_nle(
            _FakeJsonRequest({
                "target": {"kind": "native", "project_id": "proj_nle", "timeline_node": "1"},
                "expected_revision": {"project": 1, "snapshot": 0},
                "format": "otio",
            })
        )
        self.assertEqual(native_ok.status, 200)
        native_payload = json.loads(native_ok.body.decode("utf-8"))
        self.assertTrue(native_payload["ok"])
        self.assertEqual(native_payload["format"], "otio")
        self.assertEqual(json.loads(native_payload["content"])["name"], "Native Saved Film")

        native_conflict = await routes.timeline_export_nle(
            _FakeJsonRequest({
                "target": {"kind": "native", "project_id": "proj_nle", "timeline_node": "1"},
                "expected_revision": {"project": 99, "snapshot": 0},
                "format": "otio",
            })
        )
        self.assertEqual(native_conflict.status, 409)

        # 3. Managed project target + revision conflict check
        fake_managed_project = {
            "id": "m_uuid_1",
            "revision": 3,
            "name": "Managed Trailer",
            "sequence": "api_" + ("a" * 32),
            "prepared": {
                "timeline": {"version": 1, "boxes": [{"id": "m1", "frames": 39, "exact": True, "cut": True, "seed": 7, "prompt": "Go"}]},
                "settings": {"width": 960, "height": 544},
            },
        }
        fake_api = SimpleNamespace(records=SimpleNamespace(get_project=lambda pid: fake_managed_project))
        with mock.patch.object(nle_export, "_resolve_managed_api", return_value=fake_api):
            m_ok = await routes.timeline_export_nle(
                _FakeJsonRequest({
                    "target": {"kind": "managed", "id": "m_uuid_1"},
                    "expected_revision": {"project": 3},
                    "format": "edl",
                })
            )
            self.assertEqual(m_ok.status, 200)
            m_json = json.loads(m_ok.body.decode("utf-8"))
            self.assertIn("TITLE: Managed Trailer", m_json["content"])

            m_conflict = await routes.timeline_export_nle(
                _FakeJsonRequest({
                    "target": {"kind": "managed", "id": "m_uuid_1"},
                    "expected_revision": {"project": 2},
                    "format": "edl",
                })
            )
            self.assertEqual(m_conflict.status, 409)

        # 4. Path-traversal outside ComfyUI output root is rejected with HTTP 400
        escape_path = str(self.root / "outside_secret.fcpxml")
        with mock.patch("folder_paths.get_output_directory", return_value=str(self.out_dir)):
            bad_path = await routes.timeline_export_nle(
                _FakeJsonRequest({
                    **direct_body,
                    "download": False,
                    "output_path": escape_path,
                })
            )
            self.assertEqual(bad_path.status, 400)
            self.assertFalse(os.path.exists(escape_path))

        # 5. SQLite storage error returns HTTP 503 with StudioStorageError classification
        import sqlite3
        with mock.patch.object(nle_export, "handle_export_request", side_effect=sqlite3.OperationalError("database is locked")):
            resp_503 = await routes.timeline_export_nle(_FakeJsonRequest(direct_body))
            self.assertEqual(resp_503.status, 503)
            self.assertIn("Retry-After", resp_503.headers)

        # 6. Corrupt manifest.json returns HTTP 400 error instead of ok: True
        corrupt_dir = self.seq_root / "corrupt_seq"
        corrupt_dir.mkdir(parents=True)
        (corrupt_dir / "manifest.json").write_text("{not valid json", encoding="utf-8")
        resp_corrupt = await routes.timeline_export_nle(
            _FakeJsonRequest({
                "name": "corrupt_seq",
                "timeline": direct_body["timeline"],
                "format": "otio",
            })
        )
        self.assertEqual(resp_corrupt.status, 400)
        corrupt_payload = json.loads(resp_corrupt.body.decode("utf-8"))
        self.assertFalse(corrupt_payload["ok"])
        self.assertIn("manifest.json", corrupt_payload["error"])

        # 7. Standalone OTIO via HTTP route honors media_path_mode="relative"
        rel_seq_dir = self.seq_root / "rel_otio_seq"
        rel_seq_dir.mkdir(parents=True)
        (rel_seq_dir / "seg_0001.mp4").write_bytes(b"FAKE_MP4")
        (rel_seq_dir / "manifest.json").write_text(
            json.dumps({
                "version": 1,
                "name": "rel_otio_seq",
                "segments": [
                    {
                        "index": 1,
                        "frames": 48,
                        "context_frames": 0,
                        "timeline": {"box": "a"},
                        "video": {"file": "seg_0001.mp4", "played_frames": 48, "width": 1280, "height": 720, "fps": 24},
                    }
                ],
                "bridges": [],
            }),
            encoding="utf-8",
        )
        resp_rel = await routes.timeline_export_nle(
            _FakeJsonRequest({
                "name": "rel_otio_seq",
                "timeline": direct_body["timeline"],
                "format": "otio",
                "media_path_mode": "relative",
            })
        )
        self.assertEqual(resp_rel.status, 200)
        rel_otio = json.loads(json.loads(resp_rel.body.decode("utf-8"))["content"])
        v1_ref = rel_otio["tracks"]["children"][0]["children"][0]["media_reference"]
        self.assertEqual(v1_ref["target_url"], "seg_0001.mp4")

        # 8. HTTP route (handle_export_request, materialize_stacks=True) preserves offline placeholder
        #    for an unrendered timeline whose clip requires compositing
        offline_comp_dir = self.seq_root / "offline_comp_route_seq"
        offline_comp_dir.mkdir(parents=True)
        offline_comp_tl = {
            "version": 1,
            "requires": ["clip-edits-1"],
            "boxes": [
                {
                    "id": "oc1",
                    "frames": 48,
                    "exact": True,
                    "cut": True,
                    "seed": 1,
                    "prompt": "Offline comp shot",
                    "patches": [{"id": "p1", "kind": "audio_patch", "audio_mode": "mute", "in_frame": 0, "out_frame": 24}],
                }
            ],
        }
        with mock.patch("h3_continuity.stacks.substitute", side_effect=AssertionError("offline route should not build stack")):
            resp_offline_comp = await routes.timeline_export_nle(
                _FakeJsonRequest({
                    "name": "offline_comp_route_seq",
                    "timeline": offline_comp_tl,
                    "format": "otio",
                })
            )
        self.assertEqual(resp_offline_comp.status, 200)
        offline_payload = json.loads(resp_offline_comp.body.decode("utf-8"))
        self.assertTrue(offline_payload["ok"])
        self.assertEqual(offline_payload["summary"]["online_assets"], 0)

        # 9. HTTP route In/Out range export ignores an out-of-range clip with a missing/failing stack,
        #    while failing fast (HTTP 400) when the rendered failing stack is in-range
        range_route_dir = self.seq_root / "range_route_seq"
        range_route_dir.mkdir(parents=True)
        (range_route_dir / "seg_0001.mp4").write_bytes(b"ROUTE_CLIP_1")
        (range_route_dir / "seg_0002.mp4").write_bytes(b"ROUTE_CLIP_2")
        range_route_manifest = {
            "version": 1,
            "name": "range_route_seq",
            "segments": [
                {
                    "index": 1,
                    "frames": 48,
                    "context_frames": 0,
                    "timeline": {"box": "rc1"},
                    "video": {"file": "seg_0001.mp4", "played_frames": 48, "width": 1280, "height": 720, "fps": 24},
                },
                {
                    "index": 2,
                    "frames": 48,
                    "context_frames": 0,
                    "timeline": {"box": "rc2"},
                    "video": {"file": "seg_0002.mp4", "played_frames": 48, "width": 1280, "height": 720, "fps": 24},
                },
            ],
            "bridges": [],
        }
        (range_route_dir / "manifest.json").write_text(json.dumps(range_route_manifest), encoding="utf-8")
        range_route_tl = {
            "version": 1,
            "requires": ["clip-edits-1"],
            "boxes": [
                {"id": "rc1", "frames": 48, "exact": True, "cut": True, "seed": 1, "prompt": "In-range clip"},
                {
                    "id": "rc2",
                    "frames": 48,
                    "exact": True,
                    "cut": True,
                    "seed": 2,
                    "prompt": "Out-of-range composited clip",
                    "patches": [{"id": "p2", "kind": "audio_patch", "audio_mode": "mute", "in_frame": 0, "out_frame": 24}],
                },
            ],
        }
        with mock.patch("h3_continuity.stacks.substitute", return_value=(range_route_manifest, [])) as mock_route_sub:
            resp_excl = await routes.timeline_export_nle(
                _FakeJsonRequest({
                    "name": "range_route_seq",
                    "timeline": range_route_tl,
                    "format": "otio",
                    "in_frame": 0,
                    "out_frame": 48,
                })
            )
            self.assertEqual(resp_excl.status, 200)
            excl_payload = json.loads(resp_excl.body.decode("utf-8"))
            self.assertTrue(excl_payload["ok"])
            self.assertEqual(excl_payload["summary"]["clips"], 1)
            mock_route_sub.assert_not_called()

            resp_incl = await routes.timeline_export_nle(
                _FakeJsonRequest({
                    "name": "range_route_seq",
                    "timeline": range_route_tl,
                    "format": "otio",
                    "in_frame": 48,
                    "out_frame": 96,
                })
            )
            self.assertEqual(resp_incl.status, 400)
            incl_payload = json.loads(resp_incl.body.decode("utf-8"))
            self.assertFalse(incl_payload["ok"])
            self.assertIn("rc2", incl_payload["error"])
            mock_route_sub.assert_called_once()
            self.assertEqual(mock_route_sub.call_args.kwargs.get("indices"), {1})

    async def test_route_streams_zip_download_in_chunks_and_cleans_up_temp_on_completion_and_cancellation(self) -> None:
        seq_dir = self.seq_root / "stream_seq"
        seq_dir.mkdir(parents=True)
        # > 1 MiB incompressible-ish payload so chunked streaming writes multiple 1 MiB chunks
        media_payload = os.urandom(1_200_000)
        (seq_dir / "seg_0001.mp4").write_bytes(media_payload)
        manifest = {
            "version": 1,
            "name": "stream_seq",
            "segments": [
                {
                    "index": 1,
                    "stem": "seg_0001",
                    "frames": 48,
                    "context_frames": 0,
                    "created": "2026-12-25T10:00:00Z",
                    "audio_sample_rate": 48000,
                    "timeline": {"box": "a", "seed": 1},
                    "video": {"file": "seg_0001.mp4", "played_frames": 48, "width": 1280, "height": 720, "fps": 24},
                }
            ],
            "bridges": [],
            "patches": [],
        }
        (seq_dir / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")

        zip_body = {
            "name": "stream_seq",
            "timeline": json.dumps({
                "version": 1,
                "story": {"title": "Streamed Bundle"},
                "boxes": [{"id": "a", "frames": 48, "exact": True, "cut": True, "seed": 1, "prompt": "Hello"}],
            }),
            "settings": {"width": 1280, "height": 720},
            "format": "zip",
            "include_media": True,
            "download": True,
        }

        class _CapturingStreamResponse:
            def __init__(self, status=200, headers=None):
                self.status = status
                self.headers = dict(headers or {})
                self.chunks = []
                self.prepared = False
                self.eof = False

            async def prepare(self, request):
                self.prepared = True
                return self

            async def write(self, chunk):
                self.chunks.append(bytes(chunk))

            async def write_eof(self):
                self.eof = True

        # 1. Normal completion streams valid ZIP in <= 1 MiB chunks with matching headers & removes temp file
        before_files = set(os.listdir(self.seq_root))
        with mock.patch.object(routes.web, "StreamResponse", _CapturingStreamResponse):
            resp = await routes.timeline_export_nle(_FakeJsonRequest(zip_body))

        self.assertEqual(resp.status, 200)
        self.assertTrue(resp.prepared)
        self.assertTrue(resp.eof)
        self.assertGreaterEqual(len(resp.chunks), 2)
        self.assertTrue(all(len(c) <= 1024 * 1024 for c in resp.chunks))
        streamed_bytes = b"".join(resp.chunks)
        expected_sha = hashlib.sha256(streamed_bytes).hexdigest()
        self.assertEqual(resp.headers.get("Content-Type"), "application/zip")
        self.assertEqual(resp.headers.get("Content-Disposition"), 'attachment; filename="Streamed_Bundle_nle_bundle.zip"')
        self.assertEqual(resp.headers.get("Content-Length"), str(len(streamed_bytes)))
        self.assertEqual(resp.headers.get("X-H3C-Export-Filename"), "Streamed_Bundle_nle_bundle.zip")
        self.assertEqual(resp.headers.get("X-H3C-Export-SHA256"), expected_sha)
        with zipfile.ZipFile(io.BytesIO(streamed_bytes), "r") as zf:
            self.assertEqual(zf.read("media/seg_0001.mp4"), media_payload)
        self.assertEqual(set(os.listdir(self.seq_root)), before_files)

        # 2. Client cancellation mid-stream closes handle and deletes temp ZIP file
        class _CancellingStreamResponse(_CapturingStreamResponse):
            async def write(self, chunk):
                self.chunks.append(bytes(chunk))
                raise asyncio.CancelledError()

        with mock.patch.object(routes.web, "StreamResponse", _CancellingStreamResponse):
            with self.assertRaises(asyncio.CancelledError):
                await routes.timeline_export_nle(_FakeJsonRequest(zip_body))
        self.assertEqual(set(os.listdir(self.seq_root)), before_files)

        # 3. Download with explicit output_path streams the saved ZIP without deleting output_path
        saved_zip = self.out_dir / "exports" / "kept_bundle.zip"
        with mock.patch("folder_paths.get_output_directory", return_value=str(self.out_dir)), \
             mock.patch.object(routes.web, "StreamResponse", _CapturingStreamResponse):
            resp_saved = await routes.timeline_export_nle(
                _FakeJsonRequest({**zip_body, "output_path": str(saved_zip)})
            )
        self.assertEqual(resp_saved.status, 200)
        self.assertTrue(saved_zip.is_file())
        saved_bytes = saved_zip.read_bytes()
        self.assertEqual(b"".join(resp_saved.chunks), saved_bytes)
        self.assertEqual(resp_saved.headers.get("X-H3C-Export-SHA256"), hashlib.sha256(saved_bytes).hexdigest())
        self.assertEqual(set(os.listdir(self.seq_root)), before_files)

    async def test_route_interleaved_downloads_to_same_output_path_preserve_per_request_archive_identity(self) -> None:
        # Regression test: two downloads targeting the exact same output_path must never
        # stream one archive's bytes with the other archive's Content-Length or SHA-256 digest.
        seq_a = self.seq_root / "race_seq_a"
        seq_b = self.seq_root / "race_seq_b"
        seq_a.mkdir(parents=True)
        seq_b.mkdir(parents=True)
        payload_a = b"ALPHA_" + os.urandom(1_150_000)
        payload_b = b"BETA__" + os.urandom(1_380_000)
        (seq_a / "seg_0001.mp4").write_bytes(payload_a)
        (seq_b / "seg_0001.mp4").write_bytes(payload_b)
        for name, sdir in (("race_seq_a", seq_a), ("race_seq_b", seq_b)):
            manifest = {
                "version": 1,
                "name": name,
                "segments": [
                    {
                        "index": 1,
                        "stem": "seg_0001",
                        "frames": 48,
                        "context_frames": 0,
                        "created": "2026-12-25T10:00:00Z",
                        "audio_sample_rate": 48000,
                        "timeline": {"box": "a", "seed": 1},
                        "video": {"file": "seg_0001.mp4", "played_frames": 48, "width": 1280, "height": 720, "fps": 24},
                    }
                ],
                "bridges": [],
                "patches": [],
            }
            (sdir / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")

        shared_zip = self.out_dir / "exports" / "shared_bundle.zip"
        body_a = {
            "name": "race_seq_a",
            "timeline": json.dumps({
                "version": 1,
                "story": {"title": "Archive Alpha"},
                "boxes": [{"id": "a", "frames": 48, "exact": True, "cut": True, "seed": 1, "prompt": "Alpha shot"}],
            }),
            "settings": {"width": 1280, "height": 720},
            "format": "zip",
            "include_media": True,
            "download": True,
            "output_path": str(shared_zip),
        }
        body_b = {
            "name": "race_seq_b",
            "timeline": json.dumps({
                "version": 1,
                "story": {"title": "Archive Beta"},
                "boxes": [{"id": "a", "frames": 48, "exact": True, "cut": True, "seed": 2, "prompt": "Beta shot"}],
            }),
            "settings": {"width": 1280, "height": 720},
            "format": "zip",
            "include_media": True,
            "download": True,
            "output_path": str(shared_zip),
        }

        first_prepared = asyncio.Event()
        second_finished = asyncio.Event()

        class _InterleavingStreamResponse:
            def __init__(self, status=200, headers=None):
                self.status = status
                self.headers = dict(headers or {})
                self.chunks = []
                self.prepared = False
                self.eof = False

            async def prepare(self, request):
                self.prepared = True
                # Pause request A right after headers (Content-Length & SHA-256) are prepared
                # and right BEFORE timeline_export_nle opens file_path for streaming, allowing
                # request B to overwrite shared_zip completely before request A reads its archive.
                if self.headers.get("X-H3C-Export-Filename") == "Archive_Alpha_nle_bundle.zip":
                    first_prepared.set()
                    await second_finished.wait()
                return self

            async def write(self, chunk):
                self.chunks.append(bytes(chunk))

            async def write_eof(self):
                self.eof = True

        before_files = set(os.listdir(self.seq_root))

        async def _run_second_after_first_prepares():
            await first_prepared.wait()
            try:
                return await routes.timeline_export_nle(_FakeJsonRequest(body_b))
            finally:
                second_finished.set()

        with mock.patch("folder_paths.get_output_directory", return_value=str(self.out_dir)), \
             mock.patch.object(routes.web, "StreamResponse", _InterleavingStreamResponse):
            resp_a, resp_b = await asyncio.gather(
                routes.timeline_export_nle(_FakeJsonRequest(body_a)),
                _run_second_after_first_prepares(),
            )

        bytes_a = b"".join(resp_a.chunks)
        bytes_b = b"".join(resp_b.chunks)
        self.assertEqual(resp_a.status, 200)
        self.assertEqual(resp_b.status, 200)
        self.assertTrue(resp_a.eof)
        self.assertTrue(resp_b.eof)
        self.assertNotEqual(len(bytes_a), len(bytes_b))
        self.assertNotEqual(resp_a.headers.get("X-H3C-Export-SHA256"), resp_b.headers.get("X-H3C-Export-SHA256"))

        # Each response's streamed bytes must match its own Content-Length, SHA-256, and media payload
        self.assertEqual(resp_a.headers.get("Content-Length"), str(len(bytes_a)))
        self.assertEqual(resp_a.headers.get("X-H3C-Export-SHA256"), hashlib.sha256(bytes_a).hexdigest())
        with zipfile.ZipFile(io.BytesIO(bytes_a), "r") as zf_a:
            self.assertEqual(zf_a.read("media/seg_0001.mp4"), payload_a)

        self.assertEqual(resp_b.headers.get("Content-Length"), str(len(bytes_b)))
        self.assertEqual(resp_b.headers.get("X-H3C-Export-SHA256"), hashlib.sha256(bytes_b).hexdigest())
        with zipfile.ZipFile(io.BytesIO(bytes_b), "r") as zf_b:
            self.assertEqual(zf_b.read("media/seg_0001.mp4"), payload_b)

        # Shared destination still exists with the last writer's archive, and no temp files leak
        self.assertTrue(shared_zip.is_file())
        self.assertEqual(shared_zip.read_bytes(), bytes_b)
        self.assertEqual(set(os.listdir(self.seq_root)), before_files)


if __name__ == "__main__":
    unittest.main()
