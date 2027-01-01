"""Comprehensive unit & route integration tests for Industry NLE Timeline Export (`h3_continuity/nle_export.py`)."""

from __future__ import annotations

import asyncio
import base64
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
                    "stem": "seg_0003",
                    "frames": 73,
                    "context_frames": 0,
                    "created": "2026-12-25T10:10:00Z",
                    "audio_sample_rate": 48000,
                    "timeline": {"box": "b3", "seed": 33},
                    "video": {"file": "seg_0003.mp4", "played_frames": 73, "width": 1280, "height": 720, "fps": 24},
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

    def test_zip_stream_to_file_and_non_download_disk_staging(self) -> None:
        # Reference in-memory export for exact SHA-256 parity
        ref = nle_export.export_timeline(
            self.timeline,
            format="zip",
            include_media=True,
            folder=str(self.seq_dir),
            audio_roots={"input": str(self.input_dir)},
            return_bytes=True,
        )

        # 1. stream_to_file=True without output_path stages a temp file under temp_dir with cleanup_temp=True
        staged = nle_export.export_timeline(
            self.timeline,
            format="zip",
            include_media=True,
            folder=str(self.seq_dir),
            audio_roots={"input": str(self.input_dir)},
            stream_to_file=True,
            temp_dir=self.seq_root,
        )
        self.assertNotIn("raw_bytes", staged)
        self.assertTrue(staged["cleanup_temp"])
        archive_path = Path(staged["archive_path"])
        try:
            self.assertTrue(archive_path.is_file())
            self.assertEqual(archive_path.parent, self.seq_root)
            self.assertEqual(staged["size"], archive_path.stat().st_size)
            self.assertEqual(staged["sha256"], ref["sha256"])
            self.assertEqual(staged["size"], ref["size"])
        finally:
            archive_path.unlink(missing_ok=True)

        # 2. stream_to_file=True with explicit output_path stages a private per-request archive
        #    (cleanup_temp=True) independently of publishing dest_path.
        explicit_zip = self.root / "exports" / "explicit_stream.zip"
        staged_explicit = nle_export.export_timeline(
            self.timeline,
            format="zip",
            include_media=True,
            folder=str(self.seq_dir),
            audio_roots={"input": str(self.input_dir)},
            output_path=explicit_zip,
            stream_to_file=True,
            temp_dir=self.seq_root,
        )
        self.assertNotIn("raw_bytes", staged_explicit)
        self.assertTrue(staged_explicit["cleanup_temp"])
        explicit_archive_path = Path(staged_explicit["archive_path"])
        try:
            self.assertNotEqual(explicit_archive_path.resolve(), explicit_zip.resolve())
            self.assertEqual(explicit_archive_path.parent, self.seq_root)
            self.assertTrue(explicit_archive_path.is_file())
            self.assertEqual(staged_explicit["saved_path"], str(explicit_zip))
            self.assertEqual(staged_explicit["sha256"], ref["sha256"])
            self.assertEqual(staged_explicit["size"], ref["size"])
            self.assertTrue(explicit_zip.is_file())
            self.assertEqual(explicit_archive_path.read_bytes(), ref["raw_bytes"])
            self.assertEqual(explicit_zip.read_bytes(), ref["raw_bytes"])
        finally:
            explicit_archive_path.unlink(missing_ok=True)

        # 3. Non-download JSON metadata call (return_bytes=False, output_path=None) stages to disk,
        # includes content_base64 when <= threshold, omits it when > threshold, and cleans up temp files.
        small_meta = nle_export.export_timeline(
            self.timeline,
            format="zip",
            include_media=True,
            folder=str(self.seq_dir),
            audio_roots={"input": str(self.input_dir)},
            temp_dir=self.seq_root,
        )
        self.assertNotIn("raw_bytes", small_meta)
        self.assertNotIn("archive_path", small_meta)
        self.assertNotIn("cleanup_temp", small_meta)
        self.assertEqual(small_meta["sha256"], ref["sha256"])
        self.assertEqual(base64.b64decode(small_meta["content_base64"]), ref["raw_bytes"])
        self.assertEqual(list(self.seq_root.glob(".nle_export_*.zip")), [])

        with mock.patch.object(nle_export, "_ZIP_INLINE_BASE64_MAX_BYTES", 16):
            large_meta = nle_export.export_timeline(
                self.timeline,
                format="zip",
                include_media=True,
                folder=str(self.seq_dir),
                audio_roots={"input": str(self.input_dir)},
                temp_dir=self.seq_root,
            )
        self.assertNotIn("content_base64", large_meta)
        self.assertEqual(large_meta["sha256"], ref["sha256"])
        self.assertEqual(large_meta["size"], ref["size"])
        self.assertEqual(list(self.seq_root.glob(".nle_export_*.zip")), [])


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

    def _seed_media_sequence(self, seq_name: str = "stream_seq", payload: bytes = b"STREAM_MEDIA_BYTES" * 1024) -> dict:
        seq_dir = self.seq_root / seq_name
        seq_dir.mkdir(parents=True, exist_ok=True)
        (seq_dir / "seg_0001.mp4").write_bytes(payload)
        manifest = {
            "version": 1,
            "name": seq_name,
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
        return {
            "name": seq_name,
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

    async def test_route_zip_download_streams_with_headers_and_cleans_up_temp(self) -> None:
        from aiohttp import web
        from aiohttp.test_utils import TestClient, TestServer

        media_bytes = b"FAKE_MP4_PAYLOAD_" * 4096
        zip_body = self._seed_media_sequence("stream_seq", media_bytes)

        app = web.Application()
        app.router.add_post("/h3c/timeline/export-nle", routes.timeline_export_nle)
        async with TestClient(TestServer(app)) as client:
            async with client.post("/h3c/timeline/export-nle", json=zip_body) as resp:
                self.assertEqual(resp.status, 200)
                self.assertEqual(resp.content_type, "application/zip")
                self.assertEqual(
                    resp.headers.get("Content-Disposition"),
                    'attachment; filename="Streamed_Bundle_nle_bundle.zip"',
                )
                self.assertEqual(resp.headers.get("X-H3C-Export-Filename"), "Streamed_Bundle_nle_bundle.zip")
                raw = await resp.read()
                self.assertEqual(resp.headers.get("Content-Length"), str(len(raw)))
                self.assertEqual(resp.headers.get("X-H3C-Export-SHA256"), hashlib.sha256(raw).hexdigest())

        with zipfile.ZipFile(io.BytesIO(raw), "r") as zf:
            self.assertIn("Streamed_Bundle.fcpxml", zf.namelist())
            self.assertEqual(zf.read("media/seg_0001.mp4"), media_bytes)

        self.assertEqual(list(self.seq_root.glob(".nle_export_*.zip")), [])

    async def test_route_zip_download_disconnect_cleans_temp_and_preserves_output_path(self) -> None:
        zip_body = self._seed_media_sequence("cancel_seq", b"CANCEL_MEDIA_" * 2048)

        class _FailingStreamResponse:
            def __init__(self, *, status=200, headers=None, exc_to_raise=None):
                self.status = status
                self.headers = dict(headers or {})
                self._exc_to_raise = exc_to_raise
                self.prepared = False
                self.written = bytearray()

            async def prepare(self, request):
                self.prepared = True

            async def write(self, chunk):
                if self._exc_to_raise is not None:
                    raise self._exc_to_raise
                self.written.extend(chunk)

            async def write_eof(self):
                return None

        # 1. Client cancellation without output_path removes temp file
        with mock.patch.object(
            routes.web,
            "StreamResponse",
            side_effect=lambda **kw: _FailingStreamResponse(exc_to_raise=asyncio.CancelledError(), **kw),
        ):
            with self.assertRaises(asyncio.CancelledError):
                await routes.timeline_export_nle(_FakeJsonRequest(zip_body))
        self.assertEqual(list(self.seq_root.glob(".nle_export_*.zip")), [])

        # 2. Client disconnect (ConnectionResetError) without output_path returns prepared response and removes temp file
        with mock.patch.object(
            routes.web,
            "StreamResponse",
            side_effect=lambda **kw: _FailingStreamResponse(exc_to_raise=ConnectionResetError("client gone"), **kw),
        ):
            resp_reset = await routes.timeline_export_nle(_FakeJsonRequest(zip_body))
            self.assertTrue(resp_reset.prepared)
        self.assertEqual(list(self.seq_root.glob(".nle_export_*.zip")), [])

        # 3. Client cancellation WITH explicit output_path cleans the private staged temp file and preserves output_path
        kept_zip = self.out_dir / "exports" / "kept_on_cancel.zip"
        with mock.patch("folder_paths.get_output_directory", return_value=str(self.out_dir)), mock.patch.object(
            routes.web,
            "StreamResponse",
            side_effect=lambda **kw: _FailingStreamResponse(exc_to_raise=asyncio.CancelledError(), **kw),
        ):
            with self.assertRaises(asyncio.CancelledError):
                await routes.timeline_export_nle(_FakeJsonRequest({**zip_body, "output_path": str(kept_zip)}))
        self.assertTrue(kept_zip.is_file())
        with zipfile.ZipFile(kept_zip, "r") as zf:
            self.assertIn("media/seg_0001.mp4", zf.namelist())
        self.assertEqual(list(self.seq_root.glob(".nle_export_*.zip")), [])

    async def test_route_zip_download_interleaved_same_output_path_streams_request_local_bytes(self) -> None:
        from aiohttp import web
        from aiohttp.test_utils import TestClient, TestServer

        media_a = b"FIRST_EXPORT_BYTES_" * 4096
        media_b = b"SECOND_EXPORT_DIFFERENT_LENGTH_" * 8192
        shared_zip = self.out_dir / "exports" / "shared_destination.zip"

        body_a = {
            **self._seed_media_sequence("interleave_a", media_a),
            "title": "First Export",
            "slug": "First_Export",
            "output_path": str(shared_zip),
        }
        body_b = {
            **self._seed_media_sequence("interleave_b", media_b),
            "title": "Second Export",
            "slug": "Second_Export",
            "output_path": str(shared_zip),
        }

        first_prepared = asyncio.Event()
        second_published = asyncio.Event()
        orig_stream_response = routes.web.StreamResponse
        call_index = 0

        class _InterleavingStreamResponse(orig_stream_response):
            def __init__(self, *args, **kwargs):
                nonlocal call_index
                super().__init__(*args, **kwargs)
                call_index += 1
                self._req_index = call_index

            async def prepare(self, request):
                prepared_resp = await super().prepare(request)
                if self._req_index == 1:
                    first_prepared.set()
                    await asyncio.wait_for(second_published.wait(), timeout=10.0)
                else:
                    second_published.set()
                return prepared_resp

        app = web.Application()
        app.router.add_post("/h3c/timeline/export-nle", routes.timeline_export_nle)

        async def _post_and_read(client: TestClient, payload: dict) -> tuple[int, dict[str, str], bytes]:
            async with client.post("/h3c/timeline/export-nle", json=payload) as resp:
                raw = await resp.read()
                return resp.status, dict(resp.headers), raw

        with mock.patch("folder_paths.get_output_directory", return_value=str(self.out_dir)), mock.patch.object(
            routes.web, "StreamResponse", _InterleavingStreamResponse
        ):
            async with TestClient(TestServer(app)) as client:
                task_a = asyncio.create_task(_post_and_read(client, body_a))
                await asyncio.wait_for(first_prepared.wait(), timeout=10.0)
                task_b = asyncio.create_task(_post_and_read(client, body_b))
                (status_a, headers_a, raw_a), (status_b, headers_b, raw_b) = await asyncio.gather(task_a, task_b)

        self.assertEqual(status_a, 200)
        self.assertEqual(status_b, 200)
        self.assertEqual(headers_a.get("Content-Length"), str(len(raw_a)))
        self.assertEqual(headers_b.get("Content-Length"), str(len(raw_b)))
        self.assertEqual(headers_a.get("X-H3C-Export-SHA256"), hashlib.sha256(raw_a).hexdigest())
        self.assertEqual(headers_b.get("X-H3C-Export-SHA256"), hashlib.sha256(raw_b).hexdigest())
        self.assertNotEqual(len(raw_a), len(raw_b))
        self.assertNotEqual(headers_a.get("X-H3C-Export-SHA256"), headers_b.get("X-H3C-Export-SHA256"))

        with zipfile.ZipFile(io.BytesIO(raw_a), "r") as zf_a:
            self.assertIn("First_Export.fcpxml", zf_a.namelist())
            self.assertEqual(zf_a.read("media/seg_0001.mp4"), media_a)
        with zipfile.ZipFile(io.BytesIO(raw_b), "r") as zf_b:
            self.assertIn("Second_Export.fcpxml", zf_b.namelist())
            self.assertEqual(zf_b.read("media/seg_0001.mp4"), media_b)

        # Shared destination holds the second export's valid ZIP, and all private staged temp files are cleaned up.
        self.assertTrue(shared_zip.is_file())
        self.assertEqual(shared_zip.read_bytes(), raw_b)
        self.assertEqual(list(self.seq_root.glob(".nle_export_*.zip")), [])
        self.assertEqual(list(shared_zip.parent.glob("*.tmp*")), [])

    async def test_route_zip_non_download_omits_internal_keys_and_cleans_up_temp(self) -> None:
        zip_body = {**self._seed_media_sequence("meta_seq", b"META_MEDIA_" * 512), "download": False}
        resp = await routes.timeline_export_nle(_FakeJsonRequest(zip_body))
        self.assertEqual(resp.status, 200)
        payload = json.loads(resp.body.decode("utf-8"))
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["format"], "zip")
        self.assertIn("content_base64", payload)
        self.assertNotIn("raw_bytes", payload)
        self.assertNotIn("archive_path", payload)
        self.assertNotIn("cleanup_temp", payload)
        self.assertEqual(list(self.seq_root.glob(".nle_export_*.zip")), [])


if __name__ == "__main__":
    unittest.main()
