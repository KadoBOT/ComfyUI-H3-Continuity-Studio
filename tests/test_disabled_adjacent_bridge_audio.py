"""Host-runnable Python tests (no torch/numpy/av) for disabled-adjacent bridges and inserted=False gaps."""

import importlib.util
import json
import sys
import types
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

_SAVED_SYS_MODULES = None
_SAVED_PKG_ATTRS = None
timeline = None
audio_windows = None
dialogue = None

_SUBMODULES = (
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
    ("h3_continuity.subtitles", "h3_continuity/subtitles.py"),
    ("h3_continuity.timeline", "h3_continuity/timeline.py"),
)


def setUpModule():
    global timeline, audio_windows, dialogue, _SAVED_SYS_MODULES, _SAVED_PKG_ATTRS
    _SAVED_SYS_MODULES = dict(sys.modules)
    existing_pkg = sys.modules.get("h3_continuity")
    _SAVED_PKG_ATTRS = dict(existing_pkg.__dict__) if existing_pkg is not None else None

    if "h3_continuity" not in sys.modules:
        pkg = types.ModuleType("h3_continuity")
        pkg.__path__ = [str(ROOT / "h3_continuity")]
        sys.modules["h3_continuity"] = pkg
    pkg = sys.modules["h3_continuity"]

    for stub_name in ("store", "reference_assets"):
        full = f"h3_continuity.{stub_name}"
        if full not in sys.modules:
            mod = types.ModuleType(full)
            if stub_name == "reference_assets":
                mod.validate = lambda x: x
                mod.native_prompt = lambda tl, idx: ""
            sys.modules[full] = mod
            setattr(pkg, stub_name, mod)

    for name, rel in _SUBMODULES:
        if name not in sys.modules:
            spec = importlib.util.spec_from_file_location(name, ROOT / rel)
            mod = importlib.util.module_from_spec(spec)
            sys.modules[name] = mod
            setattr(pkg, name.split(".", 1)[1], mod)
            spec.loader.exec_module(mod)

    timeline = sys.modules["h3_continuity.timeline"]
    audio_windows = sys.modules["h3_continuity.audio_windows"]
    dialogue = sys.modules["h3_continuity.dialogue"]


def tearDownModule():
    if _SAVED_SYS_MODULES is None:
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


FILE = {"type": "input", "filename": "song.wav", "subfolder": ""}


class DisabledAdjacentBridgeAudioTests(unittest.TestCase):
    def test_disabled_target_excludes_inserted_bridge_and_keeps_b3_at_6s(self):
        doc = {
            "version": 1,
            "requires": ["clip-edits-1", "audio-through-bridges-1", "join-bridges-1"],
            "prompt": "Test",
            "boxes": [
                {"id": "b1", "frames": 72, "exact": True, "prompt": "One", "seed": 1},
                {"id": "b2", "frames": 72, "exact": True, "cut": True, "disabled": True, "prompt": "Two", "seed": 2},
                {"id": "b3", "frames": 72, "exact": True, "cut": True, "prompt": "Three", "seed": 3},
            ],
            "bridges": [{"before": "b2", "mode": "flf2va", "frames": 48, "seed": 1, "prompt": ""}],
            "audio_clips": [
                {
                    "slot": "audio1",
                    "file": FILE,
                    "start": 0.0,
                    "source_start": 0.0,
                    "duration": 9.0,
                    "through_bridges": True,
                    "in_full_video": True,
                }
            ],
        }
        tl = timeline.parse(json.dumps(doc))
        spans = timeline.audio_box_spans(tl)
        base_spans = timeline.base_audio_box_spans(tl)
        expected = [
            {"id": "b1", "start": 0, "duration": 3.0},
            {"id": "b2", "start": 3.0, "duration": 3.0},
            {"id": "b3", "start": 6.0, "duration": 3.0},
        ]
        self.assertEqual(spans, expected)
        self.assertEqual(base_spans, expected)
        self.assertNotIn("inserted", spans[2])

        clip = dict(
            tl.audio_clips[0],
            box_windows=audio_windows.capture(tl.audio_clips[0], spans, {"file": FILE}),
        )
        resolved = audio_windows.resolve(clip, spans)
        b3_win = next(w for w in resolved if w["box"] == "b3")
        self.assertEqual(b3_win["source_start"], 6.0)

        parts = [
            {"frames": 72, "coverage": [{"box": "b1", "first": 0, "frames": 72}], "inserted": False},
            {"frames": 72, "coverage": [], "inserted": False},
            {"frames": 72, "coverage": [{"box": "b3", "first": 0, "frames": 72}], "inserted": False},
        ]
        out = audio_windows.coalesce(audio_windows.on_output(clip, resolved, parts))
        self.assertEqual(
            [(w["box"], w["start"], w["source_start"], w["duration"]) for w in out],
            [("b1", 0.0, 0.0, 3.0), ("b3", 6.0, 6.0, 3.0)],
        )

    def test_disabled_predecessor_excludes_inserted_bridge(self):
        doc = {
            "version": 1,
            "requires": ["clip-edits-1", "audio-through-bridges-1"],
            "prompt": "Test",
            "boxes": [
                {"id": "b1", "frames": 72, "exact": True, "disabled": True, "prompt": "One", "seed": 1},
                {"id": "b2", "frames": 72, "exact": True, "cut": True, "prompt": "Two", "seed": 2},
                {"id": "b3", "frames": 72, "exact": True, "cut": True, "prompt": "Three", "seed": 3},
            ],
            "bridges": [{"before": "b2", "frames": 29, "seed": 1, "prompt": ""}],
            "audio_clips": [
                {
                    "slot": "audio1",
                    "file": FILE,
                    "start": 0.0,
                    "source_start": 0.0,
                    "duration": 9.0,
                    "through_bridges": True,
                }
            ],
        }
        tl = timeline.parse(json.dumps(doc))
        self.assertFalse(any("inserted" in s for s in timeline.audio_box_spans(tl)))
        self.assertFalse(any("inserted" in s for s in timeline.base_audio_box_spans(tl)))

    def test_multitrack_keeps_active_bridge_and_excludes_disabled_adjacent_bridge(self):
        doc = {
            "version": 1,
            "requires": ["timeline-tracks-1", "clip-edits-1", "audio-through-bridges-1"],
            "prompt": "Test",
            "tracks": [
                {"id": "v1", "type": "video", "name": "V1"},
                {"id": "a1", "type": "audio", "name": "A1"},
            ],
            "boxes": [
                {"id": "b1", "track": "v1", "start": 0, "frames": 72, "exact": True, "prompt": "One", "seed": 1},
                {"id": "b2", "track": "v1", "start": 72, "frames": 72, "exact": True, "cut": True, "prompt": "Two", "seed": 2},
                {"id": "b3", "track": "v1", "start": 144, "frames": 72, "exact": True, "cut": True, "disabled": True, "prompt": "Three", "seed": 3},
                {"id": "b4", "track": "v1", "start": 216, "frames": 72, "exact": True, "cut": True, "prompt": "Four", "seed": 4},
            ],
            "bridges": [
                {"before": "b2", "frames": 12, "seed": 1, "prompt": ""},
                {"before": "b3", "frames": 29, "seed": 2, "prompt": ""},
            ],
            "audio_clips": [
                {
                    "slot": "audio1",
                    "track": "a1",
                    "file": FILE,
                    "start": 0.0,
                    "source_start": 0.0,
                    "duration": 12.0,
                    "through_bridges": True,
                    "in_full_video": True,
                }
            ],
        }
        tl = timeline.parse(json.dumps(doc))
        spans = timeline.audio_box_spans(tl)
        self.assertEqual([s.get("inserted") for s in spans], [None, 0.5, 0.5, 0.5])
        self.assertEqual([s.get("inserted") for s in timeline.base_audio_box_spans(tl)], [None, 0.5, 0.5, 0.5])

        resolved = audio_windows.resolve(tl.audio_clips[0], spans)
        self.assertEqual(
            [(w["box"], w["source_start"]) for w in resolved],
            [("b1", 0.0), ("b2", 3.5), ("b3", 6.5), ("b4", 9.5)],
        )
        parts = [
            {"frames": 72, "coverage": [{"box": "b1", "first": 0, "frames": 72}], "inserted": False},
            {"frames": 12, "coverage": [], "inserted": True},
            {"frames": 72, "coverage": [{"box": "b2", "first": 0, "frames": 72}], "inserted": False},
            {"frames": 72, "coverage": [], "inserted": False},
            {"frames": 72, "coverage": [{"box": "b4", "first": 0, "frames": 72}], "inserted": False},
        ]
        out = audio_windows.coalesce(audio_windows.on_output(tl.audio_clips[0], resolved, parts))
        self.assertEqual(
            [(w["start"], w["source_start"], w["duration"]) for w in out],
            [(0.0, 0.0, 6.5), (9.5, 9.5, 3.0)],
        )

    def test_dialogue_lock_conflicts_ignores_disabled_adjacent_and_bypassed_bridges(self):
        doc = {
            "version": 1,
            "requires": ["clip-edits-1", "join-bridges-1"],
            "prompt": "Test",
            "boxes": [
                {"id": "b1", "frames": 72, "exact": True, "prompt": "One", "seed": 1},
                {"id": "b2", "frames": 72, "exact": True, "cut": True, "disabled": True, "prompt": "Two", "seed": 2},
                {"id": "b3", "frames": 72, "exact": True, "cut": True, "prompt": "Three", "seed": 3},
            ],
            "bridges": [{"before": "b2", "mode": "flf2va", "frames": 48, "seed": 1, "prompt": ""}],
            "audio_clips": [
                {
                    "slot": "audio1",
                    "file": FILE,
                    "start": 0.0,
                    "source_start": 0.0,
                    "duration": 9.0,
                    "locked": True,
                    "in_full_video": True,
                }
            ],
        }
        tl = timeline.parse(json.dumps(doc))
        self.assertEqual(timeline.active_inserted_bridges(tl), [])
        self.assertEqual(dialogue.lock_conflicts(tl), [])

        # Enabling b2 makes the bridge active, so lock_conflicts now flags it.
        doc["boxes"][1].pop("disabled")
        active_tl = timeline.parse(json.dumps(doc))
        self.assertEqual(len(timeline.active_inserted_bridges(active_tl)), 1)
        self.assertEqual(len(dialogue.lock_conflicts(active_tl)), 1)

        # Bypassing the bridge on enabled clips clears lock_conflicts and audio span shifts.
        doc["bridges"][0]["bypass"] = True
        bypassed_tl = timeline.parse(json.dumps(doc))
        self.assertEqual(timeline.active_inserted_bridges(bypassed_tl), [])
        self.assertEqual(dialogue.lock_conflicts(bypassed_tl), [])
        self.assertFalse(any("inserted" in s for s in timeline.audio_box_spans(bypassed_tl)))
        self.assertFalse(any("inserted" in s for s in timeline.base_audio_box_spans(bypassed_tl)))

    def test_consecutive_disabled_clips_exclude_all_adjacent_bridges(self):
        doc = {
            "version": 1,
            "requires": ["clip-edits-1", "audio-through-bridges-1", "join-bridges-1"],
            "prompt": "Test",
            "boxes": [
                {"id": "b1", "frames": 72, "exact": True, "prompt": "One", "seed": 1},
                {"id": "b2", "frames": 72, "exact": True, "cut": True, "disabled": True, "prompt": "Two", "seed": 2},
                {"id": "b3", "frames": 72, "exact": True, "cut": True, "disabled": True, "prompt": "Three", "seed": 3},
                {"id": "b4", "frames": 72, "exact": True, "cut": True, "prompt": "Four", "seed": 4},
            ],
            "bridges": [
                {"before": "b2", "mode": "flf2va", "frames": 48, "seed": 1, "prompt": ""},
                {"before": "b3", "mode": "flf2va", "frames": 48, "seed": 2, "prompt": ""},
                {"before": "b4", "mode": "flf2va", "frames": 48, "seed": 3, "prompt": ""},
            ],
            "audio_clips": [
                {
                    "slot": "audio1",
                    "file": FILE,
                    "start": 0.0,
                    "source_start": 0.0,
                    "duration": 12.0,
                    "locked": True,
                    "in_full_video": True,
                }
            ],
        }
        tl = timeline.parse(json.dumps(doc))
        spans = timeline.audio_box_spans(tl)
        self.assertEqual(timeline.active_inserted_bridges(tl), [])
        self.assertFalse(any("inserted" in s for s in spans))
        self.assertFalse(any("inserted" in s for s in timeline.base_audio_box_spans(tl)))
        self.assertEqual(dialogue.lock_conflicts(tl), [])
        locked_clip = dict(
            tl.audio_clips[0],
            box_windows=audio_windows.capture(tl.audio_clips[0], spans, {"file": FILE}),
        )
        resolved = audio_windows.resolve(locked_clip, spans)
        b4_win = next(w for w in resolved if w["box"] == "b4")
        self.assertEqual(b4_win["source_start"], 9.0)


if __name__ == "__main__":
    unittest.main()
