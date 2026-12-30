"""Tests for non-destructive clip disable (`clip-edits-1`):
- timeline.py parsing, validation, clip_disabled(), and layout_key() invariance
- track_output.py edit_list skipping disabled clips, revealing lower tracks, skipping edit bridges,
  omitting disabled clip audio in _assemble_rows_audio, and changing fingerprint()
- delivery.py is_audio_clip_audible respecting disabled flag
- nle_interchange.py FCPXML 1.11 enabled="0" on disabled spine & connected video clips,
  and CMX 3600 EDL omission of disabled clips
"""

import dataclasses
import importlib
import importlib.util
import json
import os
import sys
import tempfile
import types
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

_SAVED_SYS_MODULES: dict[str, object] | None = None
_SAVED_PKG_ATTRS: dict[str, object] | None = None
_MISSING_ATTR = object()
_USING_FALLBACK_STUBS = False

timeline = None
track_output = None
delivery = None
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
    ("h3_continuity.nle_interchange", "h3_continuity/nle_interchange.py"),
    ("h3_continuity.track_output", "h3_continuity/track_output.py"),
)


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


def setUpModule():
    global timeline, track_output, delivery, nle_interchange
    global _USING_FALLBACK_STUBS, _SAVED_SYS_MODULES, _SAVED_PKG_ATTRS

    _SAVED_SYS_MODULES = dict(sys.modules)
    existing_pkg = sys.modules.get("h3_continuity")
    _SAVED_PKG_ATTRS = dict(existing_pkg.__dict__) if existing_pkg is not None else None
    _USING_FALLBACK_STUBS = True

    # Provide minimal isolated stubs for heavy optional deps (torch, av, numpy, PIL, store, stacks, etc.)
    for mod_name in ("torch", "av", "numpy", "PIL", "PIL.Image", "PIL.ImageDraw", "safetensors"):
        if mod_name not in sys.modules:
            stub = types.ModuleType(mod_name)
            if mod_name == "PIL":
                stub.Image = types.ModuleType("PIL.Image")
                stub.ImageDraw = types.ModuleType("PIL.ImageDraw")
            sys.modules[mod_name] = stub

    if "h3_continuity" not in sys.modules:
        pkg = types.ModuleType("h3_continuity")
        pkg.__path__ = [str(ROOT / "h3_continuity")]
        sys.modules["h3_continuity"] = pkg

    # Minimal stubs for modules imported by track_output/timeline that aren't needed for pure logic tests
    store_stub = types.ModuleType("h3_continuity.store")
    store_stub.BRIDGE_SOUND = "bridge-v1"
    store_stub.box_of = lambda entry: entry.get("box") or (entry.get("timeline") or {}).get("box")
    store_stub.played_frames = lambda entry: int((entry.get("video") or {}).get("frames") or 0)
    store_stub.load_waveform = lambda folder, entry: ("wave:" + str(entry.get("box")), int(entry.get("audio_sample_rate") or 48000))
    store_stub.active_take = lambda folder, box_id: None
    sys.modules["h3_continuity.store"] = store_stub
    setattr(sys.modules["h3_continuity"], "store", store_stub)

    stacks_stub = types.ModuleType("h3_continuity.stacks")
    stacks_stub.has_clip_edits = lambda tl, idx: False
    stacks_stub._active_patches = lambda *a, **kw: []
    sys.modules["h3_continuity.stacks"] = stacks_stub
    setattr(sys.modules["h3_continuity"], "stacks", stacks_stub)

    audio_tracks_stub = types.ModuleType("h3_continuity.audio_tracks")
    audio_tracks_stub.marked = lambda parsed, ref=None: []
    audio_tracks_stub.soundtrack_sources = lambda st: []
    audio_tracks_stub.mix = lambda *a, **kw: None
    sys.modules["h3_continuity.audio_tracks"] = audio_tracks_stub
    setattr(sys.modules["h3_continuity"], "audio_tracks", audio_tracks_stub)

    bridges_stub = types.ModuleType("h3_continuity.bridges")
    bridges_stub.layout = lambda parsed, br: "bridge-layout"
    sys.modules["h3_continuity.bridges"] = bridges_stub
    setattr(sys.modules["h3_continuity"], "bridges", bridges_stub)

    media_stub = types.ModuleType("h3_continuity.media")
    media_stub.delivery_fingerprint_key = lambda d: None
    sys.modules["h3_continuity.media"] = media_stub
    setattr(sys.modules["h3_continuity"], "media", media_stub)

    color_stub = types.ModuleType("h3_continuity.color")
    sys.modules["h3_continuity.color"] = color_stub
    setattr(sys.modules["h3_continuity"], "color", color_stub)

    subtitles_stub = types.ModuleType("h3_continuity.subtitles")
    subtitles_stub.attach_subtitle_digest = lambda d, *a, **kw: d
    sys.modules["h3_continuity.subtitles"] = subtitles_stub
    setattr(sys.modules["h3_continuity"], "subtitles", subtitles_stub)

    ref_assets_stub = types.ModuleType("h3_continuity.reference_assets")
    ref_assets_stub.validate = lambda x: x
    ref_assets_stub.native_prompt = lambda tl, idx: ""
    sys.modules["h3_continuity.reference_assets"] = ref_assets_stub
    setattr(sys.modules["h3_continuity"], "reference_assets", ref_assets_stub)

    for name, rel in _FALLBACK_SUBMODULES:
        _load_submodule(name, rel)

    timeline = sys.modules["h3_continuity.timeline"]
    track_output = sys.modules["h3_continuity.track_output"]
    delivery = sys.modules["h3_continuity.delivery"]
    nle_interchange = sys.modules["h3_continuity.nle_interchange"]


def tearDownModule():
    if not _USING_FALLBACK_STUBS or _SAVED_SYS_MODULES is None:
        return
    for key in list(sys.modules.keys()):
        if key not in _SAVED_SYS_MODULES:
            sys.modules.pop(key, None)
    for key, val in _SAVED_SYS_MODULES.items():
        sys.modules[key] = val
    if _SAVED_PKG_ATTRS is not None and "h3_continuity" in sys.modules:
        pkg = sys.modules["h3_continuity"]
        for attr in list(pkg.__dict__.keys()):
            if attr not in _SAVED_PKG_ATTRS:
                delattr(pkg, attr)
        for attr, val in _SAVED_PKG_ATTRS.items():
            setattr(pkg, attr, val)


class ClipDisableBackendTests(unittest.TestCase):
    def test_timeline_parse_clip_disabled_and_layout_key_invariance(self):
        # Box dataclass must not include disabled so layout_key stays invariant.
        box_fields = {f.name for f in dataclasses.fields(timeline.Box)}
        self.assertNotIn("disabled", box_fields)

        base_doc = {
            "version": 1,
            "requires": ["clip-edits-1"],
            "prompt": "Shared scene",
            "boxes": [
                {"id": "c1", "frames": 39, "prompt": "Shot 1", "seed": 11},
                {"id": "c2", "frames": 34, "prompt": "Shot 2", "seed": 22},
                {"id": "c3", "frames": 34, "prompt": "Shot 3", "seed": 33},
            ],
        }
        disabled_doc = json.loads(json.dumps(base_doc))
        disabled_doc["boxes"][1]["disabled"] = True

        tl_base = timeline.parse(json.dumps(base_doc))
        tl_dis = timeline.parse(json.dumps(disabled_doc))

        self.assertEqual(tl_base.disabled, [False, False, False])
        self.assertEqual(tl_dis.disabled, [False, True, False])
        self.assertFalse(timeline.clip_disabled(tl_dis, 0))
        self.assertTrue(timeline.clip_disabled(tl_dis, 1))
        self.assertFalse(timeline.clip_disabled(tl_dis, 2))
        self.assertFalse(timeline.clip_disabled(tl_dis, 99))

        for idx in range(3):
            self.assertEqual(
                timeline.layout_key(tl_base, idx),
                timeline.layout_key(tl_dis, idx),
                f"layout_key changed for box {idx}",
            )

        bad_doc = json.loads(json.dumps(base_doc))
        bad_doc["boxes"][0]["disabled"] = "yes"
        with self.assertRaises(ValueError):
            timeline.parse(json.dumps(bad_doc))

    def test_track_output_edit_list_skips_disabled_reveals_lower_track_and_changes_fingerprint(self):
        doc_enabled = {
            "version": 1,
            "requires": ["timeline-tracks-1", "clip-edits-1"],
            "prompt": "Multi-track",
            "tracks": [{"id": "t1", "type": "video", "name": "V1"}, {"id": "t2", "type": "video", "name": "V2"}],
            "boxes": [
                {"id": "v1a", "track": "t1", "start": 0, "frames": 73, "prompt": "Main A", "seed": 1},
                {"id": "v2b", "track": "t2", "start": 20, "frames": 22, "prompt": "Cutaway B", "seed": 2},
            ],
        }
        doc_disabled = json.loads(json.dumps(doc_enabled))
        doc_disabled["boxes"][1]["disabled"] = True

        tl_en = timeline.parse(json.dumps(doc_enabled))
        tl_dis = timeline.parse(json.dumps(doc_disabled))
        manifest = {
            "segments": [
                {"box": "v1a", "video": {"file": "v1a.mp4", "frames": 73}},
                {"box": "v2b", "video": {"file": "v2b.mp4", "frames": 22}},
            ]
        }

        rows_en = track_output.edit_list(tl_en, manifest)
        rows_dis = track_output.edit_list(tl_dis, manifest)

        # Enabled: V2 cutaway overrides frames 20..42
        self.assertEqual([r["sources"][0]["id"] for r in rows_en], ["v1a", "v2b", "v1a"])
        # Disabled: V2 cutaway is skipped and V1 plays continuously 0..73
        self.assertEqual(len(rows_dis), 1)
        self.assertEqual(rows_dis[0]["start"], 0)
        self.assertEqual(rows_dis[0]["end"], 73)
        self.assertEqual(rows_dis[0]["sources"][0]["id"], "v1a")
        self.assertEqual(rows_dis[0]["sound"], "v1a")

        # Fingerprint must change when disabled is toggled
        with tempfile.TemporaryDirectory() as tmp:
            fp_en = track_output.fingerprint(tmp, tl_en, manifest, "auto")
            fp_dis = track_output.fingerprint(tmp, tl_dis, manifest, "auto")
            self.assertNotEqual(fp_en, fp_dis)

    def test_track_output_primary_disabled_clip_becomes_silent_black_gap_and_skips_edit_bridge(self):
        doc = {
            "version": 1,
            "requires": ["timeline-tracks-1", "clip-edits-1", "join-bridges-1"],
            "prompt": "Single-track with disabled middle",
            "tracks": [{"id": "t1", "type": "video", "name": "V1"}],
            "boxes": [
                {"id": "c1", "track": "t1", "start": 0, "frames": 39, "prompt": "A", "seed": 1},
                {"id": "c2", "track": "t1", "start": 39, "frames": 22, "cut": True, "prompt": "B", "seed": 2, "disabled": True},
                {"id": "c3", "track": "t1", "start": 61, "frames": 22, "cut": True, "prompt": "C", "seed": 3},
            ],
            "bridges": [
                {"before": "c2", "mode": "edit", "left": 6, "right": 6, "seed": 99, "prompt": "Bridge"},
            ],
        }
        tl = timeline.parse(json.dumps(doc))
        manifest = {
            "segments": [
                {"box": "c1", "video": {"file": "c1.mp4", "frames": 39}},
                {"box": "c2", "video": {"file": "c2.mp4", "frames": 22}},
                {"box": "c3", "video": {"file": "c3.mp4", "frames": 22}},
            ],
            "bridges": [
                {"box": "c2", "video": {"file": "br.mp4", "frames": 12}, "timeline": {"mode": "edit", "left": 6, "right": 6}},
            ],
        }
        rows = track_output.edit_list(tl, manifest)
        self.assertEqual(len(rows), 3)
        self.assertEqual(rows[0]["sources"][0]["id"], "c1")
        self.assertEqual(rows[1]["sources"], [])
        self.assertIsNone(rows[1]["sound"])
        self.assertEqual((rows[1]["start"], rows[1]["end"]), (39, 61))
        self.assertEqual(rows[2]["sources"][0]["id"], "c3")

    def test_delivery_is_audio_clip_audible_respects_disabled(self):
        c1 = {"slot": "audio1", "disabled": True}
        c2 = {"slot": "audio2"}
        self.assertFalse(delivery.is_audio_clip_audible(c1, [c1, c2]))
        self.assertTrue(delivery.is_audio_clip_audible(c2, [c1, c2]))

    def test_fcpxml_emits_enabled_zero_and_edl_omits_disabled_clips(self):
        with tempfile.TemporaryDirectory() as tmp:
            for fname in ("c1.mp4", "c2.mp4", "c3.mp4", "v2.mp4"):
                (Path(tmp) / fname).write_bytes(b"mp4")

            doc = {
                "version": 1,
                "requires": ["timeline-tracks-1", "clip-edits-1", "cut-transitions-1"],
                "prompt": "Interchange test",
                "tracks": [{"id": "t1", "type": "video", "name": "V1"}, {"id": "t2", "type": "video", "name": "V2"}],
                "boxes": [
                    {"id": "c1", "track": "t1", "start": 0, "frames": 39, "prompt": "A", "seed": 1},
                    {"id": "c2", "track": "t1", "start": 39, "frames": 22, "cut": True, "prompt": "B", "seed": 2, "disabled": True},
                    {"id": "c3", "track": "t1", "start": 61, "frames": 22, "cut": True, "prompt": "C", "seed": 3},
                    {"id": "v2", "track": "t2", "start": 10, "frames": 22, "prompt": "Overlay", "seed": 4, "disabled": True},
                ],
                "cut_transitions": [
                    {"before": "c3", "type": "cross_dissolve", "frames": 8},
                ],
            }
            tl = timeline.parse(json.dumps(doc))
            manifest = {
                "segments": [
                    {"box": "c1", "video": {"file": "c1.mp4", "frames": 39, "width": 1280, "height": 720, "fps": 24}, "audio_sample_rate": 48000},
                    {"box": "c2", "video": {"file": "c2.mp4", "frames": 22, "width": 1280, "height": 720, "fps": 24}, "audio_sample_rate": 48000},
                    {"box": "c3", "video": {"file": "c3.mp4", "frames": 22, "width": 1280, "height": 720, "fps": 24}, "audio_sample_rate": 48000},
                    {"box": "v2", "video": {"file": "v2.mp4", "frames": 22, "width": 1280, "height": 720, "fps": 24}, "audio_sample_rate": 48000},
                ]
            }

            xml_text, _ = nle_interchange.build_fcpxml(tmp, "DisableTest", tl, manifest)
            root = ET.fromstring(xml_text)
            clips_by_name = {el.attrib["name"]: el for el in root.findall(".//asset-clip")}
            self.assertNotIn("enabled", clips_by_name["Clip 1 (c1)"].attrib)
            self.assertEqual(clips_by_name["Clip 2 (c2)"].attrib.get("enabled"), "0")
            self.assertNotIn("enabled", clips_by_name["Clip 3 (c3)"].attrib)
            self.assertEqual(clips_by_name["Clip 4 (v2)"].attrib.get("enabled"), "0")

            edl_text, stats = nle_interchange.build_edl(tmp, "DisableTest", tl, manifest)
            self.assertEqual(stats["clips"], 2)
            self.assertEqual(stats["transitions"], 0)
            self.assertIn("Clip 1 (c1)", edl_text)
            self.assertNotIn("Clip 2 (c2)", edl_text)
            self.assertIn("Clip 3 (c3)", edl_text)
            # Disabled spine Clip 2 must emit a BL filler event to keep record timecodes contiguous
            self.assertIn("002  BL", edl_text)
            # No dissolve should attach from skipped disabled Clip 2 onto Clip 3
            self.assertNotIn("V     D", edl_text)
            # FCPXML must suppress transition adjacent to disabled clip
            self.assertEqual(root.findall(".//transition"), [])

    def test_single_track_disabled_legacy_synthesis_insert_bridges_and_loop_trim(self):
        doc = {
            "version": 1,
            "requires": ["clip-edits-1", "join-bridges-1"],
            "prompt": "Legacy single-track",
            "boxes": [
                {"id": "c1", "frames": 39, "prompt": "A", "seed": 1},
                {"id": "c2", "frames": 22, "cut": True, "prompt": "B", "seed": 2, "disabled": True},
                {"id": "c3", "frames": 22, "cut": True, "prompt": "C", "seed": 3, "loop_to_start": True},
            ],
            "bridges": [
                {"before": "c2", "mode": "insert", "frames": 12, "seed": 10, "prompt": "Br1"},
                {"before": "c3", "mode": "insert", "frames": 12, "seed": 11, "prompt": "Br2"},
            ],
        }
        tl = timeline.parse(json.dumps(doc))
        self.assertTrue(timeline.has_disabled_clips(tl))
        self.assertTrue(timeline.is_loop_trim_active(tl))

        # Both insert bridges are adjacent to disabled c2 and must be skipped
        spans = sys.modules["h3_continuity.tracks"].output_spans(sys.modules["h3_continuity.tracks"].document(tl))
        self.assertEqual([s["bridgeId"] for s in spans if s["bridgeId"]], [])

        manifest = {
            "segments": [
                {"box": "c1", "video": {"file": "c1.mp4", "frames": 39}},
                {"box": "c3", "video": {"file": "c3.mp4", "frames": 22}},
            ]
        }
        rows = track_output.edit_list(tl, manifest)
        self.assertEqual(len(rows), 3)
        self.assertEqual(rows[0]["sources"][0]["id"], "c1")
        self.assertEqual(rows[1]["sources"], [])
        self.assertIsNone(rows[1]["sound"])
        self.assertEqual(rows[2]["sources"][0]["id"], "c3")

        # Disabling the loop-closing last clip must deactivate loop trim
        doc["boxes"][2]["disabled"] = True
        tl_last_dis = timeline.parse(json.dumps(doc))
        self.assertFalse(timeline.is_loop_trim_active(tl_last_dis))

    def test_all_clips_disabled_build_returns_clear_message(self):
        doc = {
            "version": 1,
            "requires": ["clip-edits-1"],
            "prompt": "All disabled",
            "boxes": [
                {"id": "c1", "frames": 39, "prompt": "A", "seed": 1, "disabled": True},
                {"id": "c2", "frames": 22, "cut": True, "prompt": "B", "seed": 2, "disabled": True},
            ],
        }
        tl = timeline.parse(json.dumps(doc))
        manifest = {"segments": []}
        subtitles_stub = sys.modules["h3_continuity.subtitles"]
        subtitles_stub.make_burn_in_renderer = lambda *a, **kw: None
        media_stub = sys.modules["h3_continuity.media"]
        media_stub.resolve_delivery_spec = lambda *a, **kw: {"crf": 16}
        with tempfile.TemporaryDirectory() as tmp:
            rec, note = track_output.build(tmp, "AllDis", tl, manifest, 16, mode="full")
            self.assertIsNone(rec)
            self.assertEqual(note, "All clips are disabled.")

    def test_nle_interchange_unrendered_disabled_clips_markers_bl_and_suppressed_edits(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "c1.mp4").write_bytes(b"mp4")
            (Path(tmp) / "c3.mp4").write_bytes(b"mp4")
            (Path(tmp) / "br.mp4").write_bytes(b"mp4")

            doc = {
                "version": 1,
                "requires": ["clip-edits-1", "cut-transitions-1", "join-bridges-1"],
                "prompt": "Unrendered disabled middle and tail",
                "boxes": [
                    {"id": "c1", "frames": 39, "prompt": "A", "seed": 1},
                    {"id": "c2", "frames": 24, "cut": True, "prompt": "Unrendered Disabled Mid", "seed": 2, "disabled": True},
                    {"id": "c3", "frames": 22, "cut": True, "prompt": "C", "seed": 3},
                    {"id": "c4", "frames": 24, "cut": True, "prompt": "Unrendered Disabled Tail", "seed": 4, "disabled": True},
                ],
                "bridges": [
                    {"before": "c2", "mode": "edit", "left": 6, "right": 6, "seed": 9, "prompt": "EditBridge"},
                ],
                "cut_transitions": [
                    {"before": "c3", "type": "cross_dissolve", "frames": 8, "audio_offset": -4, "audio_crossfade": 4},
                ],
                "markers": [
                    {"id": "m1", "frame": 90, "label": "Note on disabled tail"},
                ],
            }
            tl = timeline.parse(json.dumps(doc))
            manifest = {
                "segments": [
                    {"box": "c1", "video": {"file": "c1.mp4", "frames": 39, "width": 1280, "height": 720, "fps": 24}, "audio_sample_rate": 48000},
                    {"box": "c3", "video": {"file": "c3.mp4", "frames": 22, "width": 1280, "height": 720, "fps": 24}, "audio_sample_rate": 48000},
                ],
                "bridges": [
                    {"box": "c2", "video": {"file": "br.mp4", "frames": 12}, "timeline": {"mode": "edit", "left": 6, "right": 6}},
                ],
            }

            xml_text, xml_stats = nle_interchange.build_fcpxml(tmp, "UnrenderedDis", tl, manifest)
            root = ET.fromstring(xml_text)
            self.assertEqual(xml_stats["clips"], 2)
            self.assertEqual(xml_stats["transitions"], 0)
            self.assertEqual(root.findall(".//transition"), [])
            # Unrendered disabled spine clips emit <gap> elements and suppress J/L audio offsets and edit bridges
            gaps = root.findall(".//spine/gap")
            self.assertEqual(len(gaps), 2)
            self.assertTrue(all("Disabled" in g.attrib.get("name", "") for g in gaps))
            for ac in root.findall(".//spine/asset-clip"):
                self.assertNotIn("audioStart", ac.attrib)
                self.assertNotIn("audioDuration", ac.attrib)
            # Zero-time edit bridge before disabled c2 must not trim c1
            c1_el = root.findall(".//spine/asset-clip")[0]
            self.assertEqual(c1_el.attrib["duration"], nle_interchange.rational_time(39, 24))

            edl_text, edl_stats = nle_interchange.build_edl(tmp, "UnrenderedDis", tl, manifest)
            self.assertEqual(edl_stats["clips"], 2)
            self.assertEqual(edl_stats["markers"], 1)
            self.assertIn("002  BL", edl_text)
            self.assertIn("004  BL", edl_text)
            self.assertIn("Note on disabled tail", edl_text)
            # Total duration preserved (39 + 24 + 22 + 24 = 109 frames -> 00:00:04:13 at 24fps)
            self.assertIn("00:00:04:13", edl_text)

            # _is_soundtrack_audible aligned with delivery.is_audio_clip_audible
            self.assertFalse(nle_interchange._is_soundtrack_audible({"slot": "a1", "disabled": True}, []))

    def test_stacks_waiting_skips_disabled_clips_with_unrendered_layers(self):
        import ast
        from h3_continuity import layers, stacks

        if hasattr(stacks, "waiting"):
            waiting_fn = stacks.waiting
        else:
            src = (ROOT / "h3_continuity" / "stacks.py").read_text(encoding="utf-8")
            tree = ast.parse(src)
            fn_node = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "waiting")
            ns = {
                "rules": timeline,
                "layers": layers,
                "_takes": lambda _folder, tl_obj, _manifest, cid: ({}, [item["id"] for item in tl_obj.layers.get(cid, ())]),
            }
            exec(compile(ast.Module(body=[fn_node], type_ignores=[]), "stacks.py", "exec"), ns)
            waiting_fn = ns["waiting"]

        doc = {
            "version": 1,
            "requires": ["clip-edits-1", "video-layers-1"],
            "prompt": "Layered clips",
            "boxes": [
                {"id": "c1", "frames": 39, "prompt": "Enabled", "seed": 1},
                {
                    "id": "c2",
                    "frames": 22,
                    "cut": True,
                    "prompt": "Disabled layered",
                    "seed": 2,
                    "disabled": True,
                    "layers": [{"id": "alt", "prompt": "Unrendered alt take", "seed": 99}],
                    "switch": {"sound": "screen", "fade": 0, "cuts": [{"at": 10, "to": "alt"}]},
                },
            ],
        }
        tl = timeline.parse(json.dumps(doc))
        manifest = {"segments": [{"box": "c1", "video": {"file": "c1.mp4", "frames": 39}}]}
        with tempfile.TemporaryDirectory() as tmp:
            # Disabled c2 has an unrendered layer, so stacks.waiting() must return empty
            self.assertEqual(waiting_fn(tmp, tl, manifest, len(tl.boxes)), [])
            # When c2 is enabled, stacks.waiting() reports the unrendered layer
            tl.disabled[1] = False
            notes = waiting_fn(tmp, tl, manifest, len(tl.boxes))
            self.assertEqual(len(notes), 1)
            self.assertIn("Clip 2", notes[0])

    def test_fcpxml_unrendered_disabled_gap_parent_offsets_ignore_trim_in(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "c1.mp4").write_bytes(b"mp4")
            (Path(tmp) / "c3.mp4").write_bytes(b"mp4")
            (Path(tmp) / "v2.mp4").write_bytes(b"mp4")

            doc = {
                "version": 1,
                "requires": ["timeline-tracks-1", "clip-edits-1"],
                "prompt": "Trimmed unrendered disabled gap with child and marker",
                "tracks": [
                    {"id": "t1", "type": "video", "name": "V1"},
                    {"id": "t2", "type": "video", "name": "V2"},
                ],
                "boxes": [
                    {"id": "c1", "track": "t1", "start": 0, "frames": 22, "prompt": "A", "seed": 1},
                    {"id": "c2", "track": "t1", "start": 22, "frames": 39, "trim_in": 12, "prompt": "Dis", "seed": 2, "disabled": True},
                    {"id": "c3", "track": "t1", "start": 49, "frames": 22, "prompt": "C", "seed": 3},
                    {"id": "v2", "track": "t2", "start": 28, "frames": 22, "prompt": "Overlay", "seed": 4},
                ],
                "markers": [
                    {"id": "m1", "frame": 32, "label": "Mid-gap marker"},
                ],
            }
            tl = timeline.parse(json.dumps(doc))
            manifest = {
                "segments": [
                    {"box": "c1", "video": {"file": "c1.mp4", "frames": 22, "width": 1280, "height": 720, "fps": 24}},
                    {"box": "c3", "video": {"file": "c3.mp4", "frames": 22, "width": 1280, "height": 720, "fps": 24}},
                    {"box": "v2", "video": {"file": "v2.mp4", "frames": 22, "width": 1280, "height": 720, "fps": 24}},
                ],
            }
            xml_text, _ = nle_interchange.build_fcpxml(tmp, "GapOffsets", tl, manifest)
            root = ET.fromstring(xml_text)
            gap = root.find(".//spine/gap")
            self.assertIsNotNone(gap)
            self.assertEqual(gap.attrib["start"], "0s")
            # Connected clip starts at frame 28 on timeline; gap starts at 22 -> parent-relative offset must be 6f (not 12+6=18f)
            child_clip = gap.find("asset-clip")
            self.assertIsNotNone(child_clip)
            self.assertEqual(child_clip.attrib["offset"], nle_interchange.rational_time(6, 24))
            # Marker at frame 32 on timeline; gap starts at 22 -> parent-relative start must be 10f (not 12+10=22f)
            marker = gap.find("marker")
            self.assertIsNotNone(marker)
            self.assertEqual(marker.attrib["start"], nle_interchange.rational_time(10, 24))

    def test_multitrack_range_scope_skips_insert_bridge_adjacent_to_disabled(self):
        doc = {
            "version": 1,
            "requires": ["timeline-tracks-1", "clip-edits-1", "join-bridges-1"],
            "prompt": "MT range scope with disabled clip bridge",
            "tracks": [{"id": "t1", "type": "video", "name": "V1"}],
            "boxes": [
                {"id": "c1", "track": "t1", "start": 0, "frames": 22, "prompt": "A", "seed": 1},
                {"id": "c2", "track": "t1", "start": 22, "frames": 22, "cut": True, "prompt": "B", "seed": 2, "disabled": True},
                {"id": "c3", "track": "t1", "start": 44, "frames": 22, "cut": True, "prompt": "C", "seed": 3},
            ],
            "bridges": [
                {"before": "c2", "mode": "insert", "frames": 12, "seed": 7, "prompt": "BridgeToDisabled"},
                {"before": "c3", "mode": "insert", "frames": 12, "seed": 8, "prompt": "BridgeFromDisabled"},
            ],
        }
        tl = timeline.parse(json.dumps(doc))
        manifest = {
            "segments": [],
            "bridges": [
                {"box": "c2", "video": {"file": "b1.mp4", "frames": 12}},
                {"box": "c3", "video": {"file": "b2.mp4", "frames": 12}},
            ],
        }
        total_frames, range_boxes = nle_interchange.multitrack_range_scope(tl, manifest, {"c2", "c3"}, 0, 66)
        # Neither insert bridge adjacent to disabled c2 should inflate total_frames beyond 66
        self.assertEqual(total_frames, 66)
        self.assertEqual(range_boxes, {0, 1, 2})

    def test_nle_interchange_coverage_parts_omit_disabled_clips(self):
        # Multi-track coverage parts skip disabled placements
        doc = {
            "version": 1,
            "requires": ["timeline-tracks-1", "clip-edits-1"],
            "prompt": "MT coverage",
            "tracks": [
                {"id": "t1", "type": "video", "name": "V1"},
                {"id": "t2", "type": "video", "name": "V2"},
            ],
            "boxes": [
                {"id": "v1", "track": "t1", "start": 0, "frames": 30, "prompt": "Main", "seed": 1},
                {"id": "v2", "track": "t2", "start": 10, "frames": 10, "prompt": "Disabled overlay", "seed": 2, "disabled": True},
            ],
        }
        tl = timeline.parse(json.dumps(doc))
        box_assets = {
            "v1": {"audio_trim_in": 0, "disabled": False},
            "v2": {"audio_trim_in": 0, "disabled": True},
        }
        projector = nle_interchange._BridgeProjector([], 30)
        parts = nle_interchange._build_multitrack_coverage_parts(tl, box_assets, projector)
        covered_boxes = {c["box"] for p in parts for c in p.get("coverage", ())}
        self.assertEqual(covered_boxes, {"v1"})


if __name__ == "__main__":
    unittest.main()
