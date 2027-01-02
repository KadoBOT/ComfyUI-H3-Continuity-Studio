"""Offline unit tests for shared active-clip queries across visual memory, still continuity, and preflight.

Covers:
- timeline.py: active_track_indices, active_previous_index, active_same_scene_previous,
  active_scene_span, memory_sources, replays_previous, scene_sources, scene_tail_sources,
  and structural layout_key/track_indices/previous_index invariance.
- framepack_memory.py: plan_sources (Tier-0/1/2, returned place, explicit pins, entity pins),
  plan_inverted_milestones, and resolve_records / _load_source_frame with unrendered/outdated disabled clips.
- cast_memory.py: allows_predecessor_continuity, matches_place, windows, entity pins, and fallbacks.
- still_continuity.py: _scene_start_index, _same_scene_fallback_guide, _raw_memory_candidates, and resolve
  returning zero disabled box indices across all five memory modes.
- visual_memory.py: records() succeeding when an upstream disabled clip is unrendered or outdated,
  while still failing fast for active unrendered prerequisites.
- continuity_preflight.py: _build_layout active sequences, _memory_source_dependencies excluding
  disabled clips across all five memory modes, non-blocking warnings for disabled explicit pins
  (box.memories & Story bible pins), and warning for disabled continuation predecessors.
"""

from __future__ import annotations

import importlib.util
import json
import sys
import tempfile
import types
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

_SAVED_SYS_MODULES: dict[str, object] | None = None
_SAVED_PKG_ATTRS: dict[str, object] | None = None

timeline = None
cast_memory = None
framepack_memory = None
still_continuity = None
visual_memory = None
continuity_preflight = None
store_stub = None

_SUBMODULES = (
    ("h3_continuity.atomic_io", "h3_continuity/atomic_io.py"),
    ("h3_continuity.timing", "h3_continuity/timing.py"),
    ("h3_continuity.tracks", "h3_continuity/tracks.py"),
    ("h3_continuity._look_scope", "h3_continuity/_look_scope.py"),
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
    ("h3_continuity.story_bible", "h3_continuity/story_bible.py"),
    ("h3_continuity.cast_memory", "h3_continuity/cast_memory.py"),
    ("h3_continuity.framepack_memory", "h3_continuity/framepack_memory.py"),
    ("h3_continuity.still_continuity", "h3_continuity/still_continuity.py"),
    ("h3_continuity.visual_memory", "h3_continuity/visual_memory.py"),
    ("h3_continuity.continuity_preflight", "h3_continuity/continuity_preflight.py"),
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
    global timeline, cast_memory, framepack_memory, still_continuity, visual_memory, continuity_preflight, store_stub
    global _SAVED_SYS_MODULES, _SAVED_PKG_ATTRS

    _SAVED_SYS_MODULES = dict(sys.modules)
    existing_pkg = sys.modules.get("h3_continuity")
    _SAVED_PKG_ATTRS = dict(existing_pkg.__dict__) if existing_pkg is not None else None

    # Minimal stubs for heavy optional deps so this suite runs offline without ComfyUI or PyTorch.
    for mod_name in ("torch", "torch.nn", "torch.nn.functional", "av", "numpy", "PIL", "PIL.Image", "PIL.ImageDraw", "PIL.ImageOps", "safetensors"):
        if mod_name not in sys.modules:
            stub = types.ModuleType(mod_name)
            if mod_name == "torch":
                stub.Tensor = object
                stub.float32 = "float32"
                stub.tensor = lambda *a, **kw: a[0] if a else None
                stub.nn = types.ModuleType("torch.nn")
                stub.nn.functional = types.ModuleType("torch.nn.functional")
            elif mod_name == "PIL":
                stub.Image = types.ModuleType("PIL.Image")
                stub.ImageDraw = types.ModuleType("PIL.ImageDraw")
                stub.ImageOps = types.ModuleType("PIL.ImageOps")
            sys.modules[mod_name] = stub

    if "h3_continuity" not in sys.modules:
        pkg = types.ModuleType("h3_continuity")
        pkg.__path__ = [str(ROOT / "h3_continuity")]
        sys.modules["h3_continuity"] = pkg

    store_stub = types.ModuleType("h3_continuity.store")
    store_stub.BRIDGE_SOUND = "bridge-v1"
    store_stub.box_of = lambda entry: entry.get("box") or (entry.get("timeline") or {}).get("box")
    store_stub.played_frames = lambda entry: int(entry.get("frames") or (entry.get("video") or {}).get("frames") or 56) - int(entry.get("context_frames") or 0)
    store_stub.has_segment_latents = lambda folder, entry: bool(entry and entry.get("_has_latents", True))
    store_stub.has_segment_media = lambda folder, entry: bool(entry and entry.get("_has_media", False))
    store_stub.latent_stamp = lambda folder, entry: entry.get("created", "stamp-1")
    store_stub.load_manifest = lambda folder: {"segments": [], "layers": []}
    store_stub.active_take = lambda folder, box_id: None
    store_stub.saved_takes = lambda folder: []
    store_stub.media_path = lambda folder, entry: None
    sys.modules["h3_continuity.store"] = store_stub
    setattr(sys.modules["h3_continuity"], "store", store_stub)

    stacks_stub = types.ModuleType("h3_continuity.stacks")
    stacks_stub.has_clip_edits = lambda tl, idx: False
    stacks_stub._active_patches = lambda *a, **kw: []
    stacks_stub._box_source_take = lambda tl, idx: None
    stacks_stub._box_trim = lambda tl, idx: (0, timeline.played_frames(tl, idx), timeline.played_frames(tl, idx))
    stacks_stub._box_patches = lambda tl, idx: []
    stacks_stub._find_take_by_created = lambda *a, **kw: None
    stacks_stub.TakeIndex = lambda folder: {}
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

    ref_assets_stub = types.ModuleType("h3_continuity.reference_assets")
    ref_assets_stub.validate = lambda x: x
    ref_assets_stub.native_prompt = lambda tl, idx: ""
    sys.modules["h3_continuity.reference_assets"] = ref_assets_stub
    setattr(sys.modules["h3_continuity"], "reference_assets", ref_assets_stub)

    stills_stub = types.ModuleType("h3_continuity.stills")
    stills_stub.file_path = lambda guide: str(guide.get("file", ""))
    sys.modules["h3_continuity.stills"] = stills_stub
    setattr(sys.modules["h3_continuity"], "stills", stills_stub)

    for name, rel in _SUBMODULES:
        _load_submodule(name, rel)

    timeline = sys.modules["h3_continuity.timeline"]
    cast_memory = sys.modules["h3_continuity.cast_memory"]
    framepack_memory = sys.modules["h3_continuity.framepack_memory"]
    still_continuity = sys.modules["h3_continuity.still_continuity"]
    visual_memory = sys.modules["h3_continuity.visual_memory"]
    continuity_preflight = sys.modules["h3_continuity.continuity_preflight"]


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


def _bible(*, alice_pins=None, cafe_pins=None):
    return {
        "next": 5,
        "entities": [
            {
                "id": "e1",
                "kind": "character",
                "name": "Alice",
                "description": "A detective in a navy coat",
                "pictures": [],
                "looks": [],
                "pins": list(alice_pins or []),
            },
            {
                "id": "e2",
                "kind": "prop",
                "name": "Brass Key",
                "description": "An ornate brass key",
                "pictures": [],
                "looks": [],
                "pins": [],
            },
            {
                "id": "e3",
                "kind": "place",
                "name": "Rainy Cafe",
                "description": "Warm neon coffee shop interior",
                "pictures": [],
                "looks": [],
                "pins": list(cafe_pins or []),
            },
            {
                "id": "e4",
                "kind": "place",
                "name": "Alleyway",
                "description": "Wet cobblestone alley at night",
                "pictures": [],
                "looks": [],
                "pins": [],
            },
        ],
    }


def _rendered_entry(parsed, idx: int, *, created: str = "2027-01-01T12:00:00"):
    played = timeline.played_frames(parsed, idx)
    return {
        "index": idx + 1,
        "frames": played,
        "context_frames": 0,
        "latent_width": 64,
        "latent_height": 64,
        "created": created,
        "timeline": {
            "box": parsed.boxes[idx].id,
            "layout": timeline.layout_key(parsed, idx),
        },
        "_has_latents": True,
    }


class ActiveClipTimelineTests(unittest.TestCase):
    def test_active_helpers_and_structural_invariance(self):
        doc = {
            "version": 1,
            "requires": ["clip-edits-1"],
            "boxes": [
                {"id": "b1", "frames": 56, "prompt": "Shot 1.", "seed": 1, "disabled": True},
                {"id": "b2", "frames": 56, "prompt": "Shot 2.", "seed": 2, "cut": True, "memory": "scene"},
                {"id": "b3", "frames": 56, "prompt": "Shot 3.", "seed": 3, "cut": True, "disabled": True, "memory": "scene"},
                {"id": "b4", "frames": 56, "prompt": "Shot 4.", "seed": 4, "cut": True, "memory": "scene"},
            ],
        }
        doc_enabled = json.loads(json.dumps(doc))
        for b in doc_enabled["boxes"]:
            b.pop("disabled", None)

        tl_dis = timeline.parse(json.dumps(doc))
        tl_en = timeline.parse(json.dumps(doc_enabled))

        # Raw structural helpers remain completely unchanged.
        for idx in range(4):
            self.assertEqual(timeline.track_indices(tl_dis, idx), [0, 1, 2, 3])
            self.assertEqual(timeline.previous_index(tl_dis, idx), idx - 1 if idx > 0 else None)
        # Unaffected clips (e.g. clips with memory='off' or upstream of muted clips) preserve layout_key.
        unaffected_doc = {
            "version": 1,
            "requires": ["clip-edits-1"],
            "boxes": [
                {"id": "u1", "frames": 56, "prompt": "Shot 1.", "seed": 1},
                {"id": "u2", "frames": 56, "prompt": "Shot 2.", "seed": 2, "cut": True, "memory": "off"},
                {"id": "u3", "frames": 56, "prompt": "Shot 3.", "seed": 3, "cut": True, "memory": "off"},
            ],
        }
        unaffected_muted = json.loads(json.dumps(unaffected_doc))
        unaffected_muted["boxes"][1]["disabled"] = True
        tl_u_en = timeline.parse(json.dumps(unaffected_doc))
        tl_u_dis = timeline.parse(json.dumps(unaffected_muted))
        for idx in range(3):
            self.assertEqual(timeline.layout_key(tl_u_dis, idx), timeline.layout_key(tl_u_en, idx))

        # Active helpers filter disabled clips cleanly.
        self.assertEqual(timeline.active_track_indices(tl_dis, 3), [1, 3])
        self.assertIsNone(timeline.active_previous_index(tl_dis, 1, adjacent=False))
        self.assertIsNone(timeline.active_previous_index(tl_dis, 1, adjacent=True))
        self.assertEqual(timeline.active_previous_index(tl_dis, 3, adjacent=False), 1)
        self.assertIsNone(timeline.active_previous_index(tl_dis, 3, adjacent=True))

        # First clip disabled -> second clip (index 1) has no earlier scene root,
        # and becomes the scene establishing anchor for index 3.
        self.assertEqual(timeline.active_scene_span(tl_dis, 1), (1, []))
        self.assertEqual(timeline.active_scene_span(tl_dis, 3), (1, [1]))
        self.assertEqual(timeline.scene_sources(tl_dis, 1), [])
        self.assertEqual(timeline.scene_tail_sources(tl_dis, 1), [])
        self.assertFalse(timeline.replays_previous(tl_dis, 1))
        self.assertEqual(timeline.memory_sources(tl_dis, 1), [])

        src_3 = timeline.scene_sources(tl_dis, 3)
        self.assertTrue(src_3)
        self.assertTrue(all(not timeline.clip_disabled(tl_dis, s[0]) for s in src_3))
        self.assertEqual(src_3[0][0], 1)

        tail_3 = timeline.scene_tail_sources(tl_dis, 3)
        self.assertEqual([s[0] for s in tail_3], [1])

        mem_3 = timeline.memory_sources(tl_dis, 3)
        self.assertTrue(mem_3)
        self.assertTrue(all(not timeline.clip_disabled(tl_dis, s[0]) for s in mem_3))
        self.assertEqual(mem_3[0][0], 1)

    def test_disabled_new_scene_boundary_prevents_cross_scene_leakage(self):
        doc = {
            "version": 1,
            "requires": ["clip-edits-1"],
            "boxes": [
                {"id": "s1a", "frames": 56, "prompt": "Scene 1 shot A.", "seed": 1},
                {"id": "s2a", "frames": 56, "prompt": "Scene 2 opener.", "seed": 2, "cut": True, "new_scene": True, "disabled": True},
                {"id": "s2b", "frames": 56, "prompt": "Scene 2 shot B.", "seed": 3, "cut": True, "memory": "scene"},
                {"id": "s2c", "frames": 56, "prompt": "Scene 2 shot C.", "seed": 4, "cut": True, "memory": "scene"},
            ],
        }
        tl = timeline.parse(json.dumps(doc))
        # s2a itself is a cut+new_scene clip -> active_same_scene_previous must NOT leak to s1a.
        self.assertIsNone(timeline.active_same_scene_previous(tl, 1))
        # s2b must NOT pull s1a from Scene 1 because disabled s2a started Scene 2.
        self.assertIsNone(timeline.active_same_scene_previous(tl, 2))
        self.assertEqual(timeline.active_scene_span(tl, 2), (2, []))
        self.assertEqual(timeline.scene_sources(tl, 2), [])
        self.assertFalse(timeline.replays_previous(tl, 2))
        self.assertEqual(timeline.memory_sources(tl, 2), [])

        # Even when a scene-opening clip is active, active_same_scene_previous must return None.
        doc_active_opener = json.loads(json.dumps(doc))
        doc_active_opener["boxes"][1].pop("disabled", None)
        tl_active_opener = timeline.parse(json.dumps(doc_active_opener))
        self.assertIsNone(timeline.active_same_scene_previous(tl_active_opener, 1))
        self.assertEqual(timeline.active_same_scene_previous(tl_active_opener, 2), 1)

        # s2c uses s2b (index 2) as its establishing anchor, never s1a (0) or disabled s2a (1).
        self.assertEqual(timeline.active_scene_span(tl, 3), (2, [2]))
        self.assertEqual({s[0] for s in timeline.memory_sources(tl, 3)}, {2})

    def test_selected_memory_skips_disabled_explicit_pin_and_keeps_data_intact(self):
        doc = {
            "version": 1,
            "requires": ["clip-edits-1"],
            "boxes": [
                {"id": "b1", "frames": 56, "prompt": "Shot 1.", "seed": 1},
                {"id": "b2", "frames": 56, "prompt": "Shot 2.", "seed": 2, "cut": True, "disabled": True},
                {
                    "id": "b3",
                    "frames": 56,
                    "prompt": "Shot 3.",
                    "seed": 3,
                    "cut": True,
                    "memory": "selected",
                    "memories": [{"box": "b2", "frame": 10, "label": "muted pin"}],
                },
            ],
        }
        tl = timeline.parse(json.dumps(doc))
        # Explicit pin stays intact on the parsed box.
        self.assertEqual(tl.boxes[2].memories[0]["box"], "b2")
        # But memory_sources skips disabled b2 and uses active b1 as predecessor.
        sources = timeline.memory_sources(tl, 2)
        self.assertTrue(all(s[0] != 1 for s in sources))
        self.assertEqual({s[0] for s in sources}, {0})

    def test_multitrack_cutaway_and_retimed_trimmed_frozen_disabled_clips(self):
        doc = {
            "version": 1,
            "requires": ["clip-edits-1", "timeline-tracks-1"],
            "bible": _bible(),
            "tracks": [
                {"id": "v1", "type": "video", "name": "V1"},
                {"id": "v2", "type": "video", "name": "V2"},
            ],
            "boxes": [
                {
                    "id": "v1_1",
                    "track": "v1",
                    "start": 0,
                    "frames": 56,
                    "prompt": "Alice at the cafe on v1.",
                    "seed": 1,
                    "schedule": {"entities": ["e1"], "place": "e3"},
                },
                {
                    "id": "v1_2",
                    "track": "v1",
                    "start": 56,
                    "frames": 73,
                    "speed": 2.0,
                    "reverse": True,
                    "trim_in": 4,
                    "trim_out": 8,
                    "cut": True,
                    "disabled": True,
                    "prompt": "Muted retimed reversed trimmed v1 clip.",
                    "seed": 2,
                    "schedule": {"entities": ["e1"], "place": "e3"},
                },
                {
                    "id": "v1_3",
                    "track": "v1",
                    "start": 100,
                    "frames": 56,
                    "cut": True,
                    "memory": "framepack",
                    "prompt": "Active v1 shot after muted retimed clip.",
                    "seed": 3,
                    "schedule": {"entities": ["e1"], "place": "e3"},
                },
                {
                    "id": "v2_1",
                    "track": "v2",
                    "start": 0,
                    "frames": 56,
                    "cut": True,
                    "disabled": True,
                    "freeze": {"source_take": "v1_1", "source_frame": 10},
                    "prompt": "Muted frozen v2 cutaway.",
                    "seed": 4,
                    "schedule": {"entities": ["e1"], "place": "e3"},
                },
                {
                    "id": "v2_2",
                    "track": "v2",
                    "start": 56,
                    "frames": 56,
                    "cut": True,
                    "memory": "scene",
                    "prompt": "Active v2 cutaway root.",
                    "seed": 5,
                    "schedule": {"entities": ["e1"], "place": "e3"},
                },
                {
                    "id": "v2_3",
                    "track": "v2",
                    "start": 112,
                    "frames": 56,
                    "cut": True,
                    "memory": "cast",
                    "prompt": "Second active v2 cutaway.",
                    "seed": 6,
                    "schedule": {"entities": ["e1"], "place": "e3"},
                },
            ],
        }
        tl = timeline.parse(json.dumps(doc))
        # Track-scoped active indices stay isolated per track and exclude muted clips.
        self.assertEqual(timeline.active_track_indices(tl, 2), [0, 2])
        self.assertEqual(timeline.active_track_indices(tl, 5), [4, 5])
        self.assertEqual(timeline.active_same_scene_previous(tl, 2), 0)
        self.assertIsNone(timeline.active_same_scene_previous(tl, 4))
        self.assertEqual(timeline.active_same_scene_previous(tl, 5), 4)
        self.assertEqual(timeline.active_scene_span(tl, 2), (0, [0]))
        self.assertEqual(timeline.active_scene_span(tl, 4), (4, []))
        self.assertEqual(timeline.active_scene_span(tl, 5), (4, [4]))

        # Visual memory on v1_3 skips muted retimed/reversed/trimmed v1_2 and never pulls v2 clips.
        fp_v1_3 = framepack_memory.plan_sources(tl, 2)
        self.assertTrue(fp_v1_3)
        self.assertEqual({s[0] for s in fp_v1_3}, {0})

        # Visual memory on v2_2 has no active earlier clip on v2; v2_3 uses active v2_2 (index 4).
        self.assertEqual(timeline.memory_sources(tl, 4), [])
        v2_3_wins = cast_memory.windows(tl, 5)
        self.assertTrue(v2_3_wins)
        self.assertEqual({w[0] for w in v2_3_wins}, {4})

    def test_all_disabled_timeline_queries_are_safe(self):
        doc = {
            "version": 1,
            "requires": ["clip-edits-1"],
            "boxes": [
                {"id": "b1", "frames": 56, "prompt": "Muted 1.", "seed": 1, "disabled": True},
                {"id": "b2", "frames": 56, "prompt": "Muted 2.", "seed": 2, "cut": True, "disabled": True, "memory": "scene"},
            ],
        }
        tl = timeline.parse(json.dumps(doc))
        self.assertEqual(timeline.active_track_indices(tl, 0), [])
        self.assertEqual(timeline.active_track_indices(tl, 1), [])
        self.assertIsNone(timeline.active_previous_index(tl, 1, adjacent=False))
        self.assertIsNone(timeline.active_same_scene_previous(tl, 1))
        self.assertEqual(timeline.active_scene_span(tl, 1), (1, []))
        self.assertEqual(timeline.memory_sources(tl, 1), [])
        self.assertEqual(framepack_memory.plan_sources(tl, 1), [])
        self.assertEqual(framepack_memory.plan_inverted_milestones(tl, stride=1, min_span_boxes=2, continuous_only=False), [])


class ActiveClipFramePackCastStillTests(unittest.TestCase):
    def test_framepack_skips_disabled_clips_pins_returned_place_and_milestones(self):
        doc = {
            "version": 1,
            "requires": ["clip-edits-1"],
            "bible": _bible(alice_pins=[{"box": "b2", "frame": 10}]),
            "boxes": [
                {
                    "id": "b1",
                    "frames": 56,
                    "prompt": "Alice at the cafe.",
                    "seed": 1,
                    "disabled": True,
                    "schedule": {"entities": ["e1"], "place": "e3"},
                },
                {
                    "id": "b2",
                    "frames": 56,
                    "prompt": "Alice pours coffee.",
                    "seed": 2,
                    "cut": True,
                    "disabled": True,
                    "schedule": {"entities": ["e1"], "place": "e3"},
                },
                {
                    "id": "b3",
                    "frames": 56,
                    "prompt": "Alice looks up at the rain.",
                    "seed": 3,
                    "cut": True,
                    "memory": "framepack",
                    "schedule": {"entities": ["e1"], "place": "e3"},
                },
                {
                    "id": "b4",
                    "frames": 56,
                    "prompt": "Alice checks the brass key.",
                    "seed": 4,
                    "cut": True,
                    "memory": "framepack",
                    "memories": [{"box": "b1", "frame": 5, "label": "muted explicit pin"}],
                    "schedule": {"entities": ["e1", "e2"], "place": "e3"},
                },
                {
                    "id": "b5",
                    "frames": 56,
                    "prompt": "Alleyway cutaway.",
                    "seed": 5,
                    "cut": True,
                    "new_scene": True,
                    "memory": "framepack",
                    "schedule": {"entities": [], "place": "e4"},
                },
                {
                    "id": "b6",
                    "frames": 56,
                    "prompt": "Back at the cafe with Alice.",
                    "seed": 6,
                    "cut": True,
                    "new_scene": True,
                    "memory": "framepack",
                    "schedule": {"entities": ["e1"], "place": "e3"},
                },
            ],
        }
        tl = timeline.parse(json.dumps(doc))
        # b3 is first active clip in scene -> no disabled sources.
        self.assertEqual(framepack_memory.plan_sources(tl, 2), [])
        # b4 selects active b3 as Tier-0/Tier-2, never disabled b1 or b2 (even though b1 is in box.memories and b2 is an entity pin).
        fp_b4 = framepack_memory.plan_sources(tl, 3)
        self.assertTrue(fp_b4)
        self.assertTrue(all(not timeline.clip_disabled(tl, s[0]) for s in fp_b4))
        self.assertEqual(fp_b4[0][0], 2)
        # b6 returns to Rainy Cafe -> canonical returned place root is active b3 (index 2), never disabled b1/b2.
        fp_b6 = framepack_memory.plan_sources(tl, 5)
        self.assertTrue(fp_b6)
        self.assertTrue(all(not timeline.clip_disabled(tl, s[0]) for s in fp_b6))
        self.assertEqual(fp_b6[0][0], 2)

        # plan_inverted_milestones must never include disabled boxes.
        milestones = framepack_memory.plan_inverted_milestones(tl, stride=1, min_span_boxes=2, continuous_only=False)
        for spec in milestones:
            self.assertFalse(timeline.clip_disabled(tl, spec.milestone_box_index))
            self.assertFalse(timeline.clip_disabled(tl, spec.scene_root_index))
            for span_idx in spec.span_box_indices:
                self.assertFalse(timeline.clip_disabled(tl, span_idx))

    def test_cast_memory_skips_disabled_predecessors_pins_and_scheduled_boxes(self):
        doc = {
            "version": 1,
            "requires": ["clip-edits-1"],
            "bible": _bible(
                alice_pins=[{"box": "b2", "frame": 12}],
                cafe_pins=[{"box": "b2", "frame": 8}],
            ),
            "boxes": [
                {
                    "id": "b1",
                    "frames": 56,
                    "prompt": "Alice sits in the cafe.",
                    "seed": 1,
                    "schedule": {"entities": ["e1"], "place": "e3"},
                },
                {
                    "id": "b2",
                    "frames": 56,
                    "prompt": "Muted bad take of Alice.",
                    "seed": 2,
                    "cut": True,
                    "disabled": True,
                    "schedule": {"entities": ["e1"], "place": "e3"},
                },
                {
                    "id": "b3",
                    "frames": 56,
                    "prompt": "Alice turns toward the window.",
                    "seed": 3,
                    "cut": True,
                    "memory": "cast",
                    "schedule": {"entities": ["e1"], "place": "e3"},
                },
            ],
        }
        tl = timeline.parse(json.dumps(doc))
        self.assertTrue(cast_memory.allows_predecessor_continuity(tl, 2))
        self.assertFalse(cast_memory.matches_place(tl, 2, 1, 8))
        self.assertTrue(cast_memory.matches_place(tl, 2, 0, 0))
        wins = cast_memory.windows(tl, 2)
        self.assertTrue(wins)
        self.assertTrue(all(not timeline.clip_disabled(tl, w[0]) for w in wins))
        self.assertEqual({w[0] for w in wins}, {0})

    def test_still_continuity_returns_zero_disabled_sources_across_all_five_modes(self):
        for mode in ("scene", "scene_tail", "selected", "cast", "framepack"):
            doc = {
                "version": 1,
                "requires": ["clip-edits-1"],
                "bible": _bible(alice_pins=[{"box": "b2", "frame": 10}]),
                "boxes": [
                    {
                        "id": "b1",
                        "frames": 56,
                        "prompt": "Alice sits in the cafe.",
                        "seed": 1,
                        "schedule": {"entities": ["e1"], "place": "e3"},
                        "previews": [{"target": {"kind": "first"}, "frame": 0, "guide": {"filename": "g1.png", "subfolder": "h3_previews", "type": "output"}}],
                    },
                    {
                        "id": "b2",
                        "frames": 56,
                        "prompt": "Muted bad take.",
                        "seed": 2,
                        "cut": True,
                        "disabled": True,
                        "schedule": {"entities": ["e1"], "place": "e3"},
                        "previews": [{"target": {"kind": "first"}, "frame": 0, "guide": {"filename": "g2.png", "subfolder": "h3_previews", "type": "output"}}],
                    },
                    {
                        "id": "b3",
                        "frames": 56,
                        "prompt": "Alice stands up.",
                        "seed": 3,
                        "cut": True,
                        "memory": mode,
                        "memories": [{"box": "b2", "frame": 10, "label": "muted pin"}] if mode in ("selected", "framepack") else [],
                        "schedule": {"entities": ["e1"], "place": "e3"},
                    },
                ],
            }
            tl = timeline.parse(json.dumps(doc))
            manifest = {"segments": [_rendered_entry(tl, 0)], "layers": []}
            resolved = still_continuity.resolve(
                tl,
                2,
                {"kind": "first"},
                manifest=manifest,
                explicit_source={"box": "b2", "moment": 5, "created": "c2", "layout": "l2", "take": "t2"},
            )
            for src in resolved.get("sources", []):
                self.assertFalse(
                    timeline.clip_disabled(tl, src["box"]),
                    f"still_continuity.resolve leaked disabled clip {src['box']} in mode={mode}",
                )
            fallback = still_continuity._same_scene_fallback_guide(tl, 2, 39, None)
            self.assertIsNotNone(fallback)
            self.assertEqual(fallback["box"], 0)
            self.assertEqual(still_continuity._scene_start_index(tl, 2), 0)

    def test_visual_memory_and_framepack_do_not_crash_on_unrendered_disabled_clip_but_fail_on_active_unrendered(self):
        doc = {
            "version": 1,
            "requires": ["clip-edits-1"],
            "boxes": [
                {"id": "b1", "frames": 56, "prompt": "Active rendered root.", "seed": 1},
                {"id": "b2", "frames": 56, "prompt": "Muted unrendered take.", "seed": 2, "cut": True, "disabled": True},
                {"id": "b3", "frames": 56, "prompt": "Active cut shot.", "seed": 3, "cut": True, "memory": "scene"},
                {"id": "b4", "frames": 56, "prompt": "Active framepack shot.", "seed": 4, "cut": True, "memory": "framepack"},
            ],
        }
        tl = timeline.parse(json.dumps(doc))
        # Only b1 (index 0) and b3 (index 2) are rendered; disabled b2 (index 1) is completely unrendered!
        entries = {1: _rendered_entry(tl, 0), 3: _rendered_entry(tl, 2)}

        with tempfile.TemporaryDirectory() as tmp:
            # Visual memory for active cut b3 succeeds cleanly without ValueError.
            recs = visual_memory.records(
                tl, 2, tmp, entries, lambda _i, _e: True, width=64, height=64
            )
            self.assertTrue(recs)
            self.assertTrue(all(r["box"] != "b2" for r in recs))

            # FramePack build_records for active cut b4 succeeds cleanly without ValueError.
            fp_recs = framepack_memory.build_records(
                tl, 3, tmp, entries, lambda _i, _e: True, width=64, height=64
            )
            self.assertTrue(fp_recs)
            self.assertTrue(all(r["box"] != "b2" for r in fp_recs))

            # Active unrendered prerequisite MUST still fail fast with ValueError!
            entries_missing_active = {3: _rendered_entry(tl, 2)}  # b1 (active) is missing
            with self.assertRaises(ValueError):
                visual_memory.records(
                    tl, 2, tmp, entries_missing_active, lambda _i, _e: True, width=64, height=64
                )
            with self.assertRaises(ValueError):
                framepack_memory.build_records(
                    tl, 3, tmp, entries_missing_active, lambda _i, _e: True, width=64, height=64
                )


class ActiveClipPreflightTests(unittest.TestCase):
    def test_preflight_excludes_disabled_deps_and_warns_on_disabled_pins_and_continuation(self):
        for mode in ("scene", "scene_tail", "selected", "cast", "framepack"):
            doc = {
                "version": 1,
                "bible": _bible(alice_pins=[{"box": "b2", "frame": 10}]),
                "boxes": [
                    {
                        "id": "b1",
                        "frames": 56,
                        "prompt": "Alice sits in the cafe.",
                        "seed": 1,
                        "schedule": {"entities": ["e1"], "place": "e3"},
                    },
                    {
                        "id": "b2",
                        "frames": 56,
                        "prompt": "Muted unrendered take.",
                        "seed": 2,
                        "cut": True,
                        "disabled": True,
                        "schedule": {"entities": ["e1"], "place": "e3"},
                    },
                    {
                        "id": "b3",
                        "frames": 56,
                        "prompt": "Alice stands up.",
                        "seed": 3,
                        "cut": True,
                        "memory": mode,
                        "memories": [{"box": "b2", "frame": 10}] if mode in ("selected", "framepack") else [],
                        "schedule": {"entities": ["e1"], "place": "e3"},
                    },
                ],
            }
            norm = continuity_preflight.normalize_preflight_timeline(doc)
            layout = continuity_preflight._build_layout(norm)
            self.assertEqual(layout["track_groups"]["legacy"], [0, 1, 2])
            self.assertEqual(layout["active_prev_same_scene"][2], 0)

            deps = continuity_preflight._memory_source_dependencies(norm, layout, 2)
            self.assertTrue(
                all(src_idx != 1 for src_idx, _ in deps),
                f"Preflight memory deps included disabled clip in mode={mode}: {deps}",
            )

            rep = continuity_preflight.run_continuity_preflight(
                doc,
                steps=[{"kind": "box", "id": "b3", "number": 3}],
                box_statuses={"b1": "done", "b2": "pending", "b3": "pending"},
            )
            # Zero blocking errors because b2 is disabled and b1 is done.
            self.assertEqual(rep["summary"]["error_count"], 0, f"Unexpected error in mode={mode}: {rep['warnings']}")
            if mode in ("selected", "cast", "framepack"):
                pin_warnings = [
                    w for w in rep["warnings"]
                    if (w.get("details") or {}).get("dependency_kind") == "disabled_pin"
                ]
                self.assertTrue(pin_warnings, f"Expected non-blocking disabled_pin warning in mode={mode}")
                for w in pin_warnings:
                    self.assertEqual(w["severity"], "warning")
                    self.assertFalse(w["auto_fixable"])
            else:
                self.assertEqual(rep["warnings"], [], f"Expected clean report in mode={mode}: {rep['warnings']}")

    def test_preflight_flags_disabled_continuation_predecessor(self):
        doc = {
            "version": 1,
            "boxes": [
                {"id": "b1", "frames": 56, "prompt": "Muted predecessor.", "seed": 1, "disabled": True},
                {"id": "b2", "frames": 51, "prompt": "Continuing shot.", "seed": 2, "cut": False, "memory": "scene"},
            ],
        }
        rep = continuity_preflight.run_continuity_preflight(
            doc,
            steps=[{"kind": "box", "id": "b2", "number": 2}],
            box_statuses={"b1": "done", "b2": "pending"},
        )
        cont_warnings = [
            w for w in rep["warnings"]
            if w["id"] == "upstream_prerequisite_missing:disabled_continuation:b2<-b1"
        ]
        self.assertEqual(len(cont_warnings), 1)
        self.assertEqual(cont_warnings[0]["severity"], "warning")
        self.assertFalse(cont_warnings[0]["auto_fixable"])
        self.assertIn("Cut", cont_warnings[0]["suggestion"])
        self.assertIn("unmute", cont_warnings[0]["suggestion"])

    def test_preflight_flags_disabled_loop_to_start_anchor(self):
        doc = {
            "version": 1,
            "boxes": [
                {"id": "b1", "frames": 56, "prompt": "Muted opening clip.", "seed": 1, "disabled": True},
                {"id": "b2", "frames": 56, "prompt": "Active middle clip.", "seed": 2, "cut": True, "memory": "scene"},
                {"id": "b3", "frames": 56, "prompt": "Closing loop clip.", "seed": 3, "cut": True, "memory": "scene", "loop_to_start": True},
            ],
        }
        # Pending muted Clip 1 -> blocking error (matching runtime requirement on first_clip_index).
        rep_pending = continuity_preflight.run_continuity_preflight(
            doc,
            steps=[{"kind": "box", "id": "b3", "number": 3}],
            box_statuses={"b1": "pending", "b2": "done", "b3": "pending"},
        )
        loop_errs = [w for w in rep_pending["warnings"] if w["id"] == "upstream_prerequisite_missing:disabled_loop:b3<-b1"]
        self.assertEqual(len(loop_errs), 1)
        self.assertEqual(loop_errs[0]["severity"], "error")
        self.assertFalse(loop_errs[0]["auto_fixable"])
        self.assertEqual(rep_pending["summary"]["error_count"], 1)

        # Rendered muted Clip 1 -> non-blocking warning.
        rep_done = continuity_preflight.run_continuity_preflight(
            doc,
            steps=[{"kind": "box", "id": "b3", "number": 3}],
            box_statuses={"b1": "done", "b2": "done", "b3": "pending"},
        )
        loop_warns = [w for w in rep_done["warnings"] if w["id"] == "upstream_prerequisite_missing:disabled_loop:b3<-b1"]
        self.assertEqual(len(loop_warns), 1)
        self.assertEqual(loop_warns[0]["severity"], "warning")
        self.assertFalse(loop_warns[0]["auto_fixable"])
        self.assertEqual(rep_done["summary"]["error_count"], 0)

    def test_preflight_story_bible_disabled_pin_warns_only_when_winning_pin_is_disabled(self):
        # Older disabled pin on b1 + newer active pin on b2 -> active pin wins -> no noisy warning.
        doc_active_wins = {
            "version": 1,
            "bible": _bible(alice_pins=[{"box": "b1", "frame": 10}, {"box": "b2", "frame": 12}]),
            "boxes": [
                {"id": "b1", "frames": 56, "prompt": "Muted old pin.", "seed": 1, "disabled": True, "schedule": {"entities": ["e1"], "place": "e3"}},
                {"id": "b2", "frames": 56, "prompt": "Active newer pin.", "seed": 2, "cut": True, "schedule": {"entities": ["e1"], "place": "e3"}},
                {"id": "b3", "frames": 56, "prompt": "Alice speaks.", "seed": 3, "cut": True, "memory": "cast", "schedule": {"entities": ["e1"], "place": "e3"}},
            ],
        }
        rep_active = continuity_preflight.run_continuity_preflight(
            doc_active_wins,
            steps=[{"kind": "box", "id": "b3", "number": 3}],
            box_statuses={"b1": "pending", "b2": "done", "b3": "pending"},
        )
        self.assertEqual(rep_active["warnings"], [])

        # Older active pin on b1 + newer disabled pin on b2 -> disabled pin would win -> emits warning for b2 only.
        doc_disabled_wins = {
            "version": 1,
            "bible": _bible(alice_pins=[{"box": "b1", "frame": 10}, {"box": "b2", "frame": 12}]),
            "boxes": [
                {"id": "b1", "frames": 56, "prompt": "Active older pin.", "seed": 1, "schedule": {"entities": ["e1"], "place": "e3"}},
                {"id": "b2", "frames": 56, "prompt": "Muted newer pin.", "seed": 2, "cut": True, "disabled": True, "schedule": {"entities": ["e1"], "place": "e3"}},
                {"id": "b3", "frames": 56, "prompt": "Alice speaks.", "seed": 3, "cut": True, "memory": "cast", "schedule": {"entities": ["e1"], "place": "e3"}},
            ],
        }
        rep_disabled = continuity_preflight.run_continuity_preflight(
            doc_disabled_wins,
            steps=[{"kind": "box", "id": "b3", "number": 3}],
            box_statuses={"b1": "done", "b2": "pending", "b3": "pending"},
        )
        self.assertEqual(
            [w["id"] for w in rep_disabled["warnings"]],
            ["upstream_prerequisite_missing:disabled_entity_pin:b3<-b2:e1"],
        )

    def test_preflight_empty_and_all_disabled_timelines_are_clean(self):
        rep_empty = continuity_preflight.run_continuity_preflight(
            {"version": 1, "boxes": []},
            steps=[],
            box_statuses={},
        )
        self.assertEqual(rep_empty["warnings"], [])
        self.assertEqual(rep_empty["summary"]["error_count"], 0)

        rep_all_disabled = continuity_preflight.run_continuity_preflight(
            {
                "version": 1,
                "boxes": [
                    {"id": "b1", "frames": 56, "prompt": "Muted 1.", "seed": 1, "disabled": True},
                    {"id": "b2", "frames": 56, "prompt": "Muted 2.", "seed": 2, "cut": True, "disabled": True, "loop_to_start": True},
                ],
            },
            steps=[],
            box_statuses={"b1": "pending", "b2": "pending"},
        )
        self.assertEqual(rep_all_disabled["warnings"], [])
        self.assertEqual(rep_all_disabled["summary"]["error_count"], 0)


if __name__ == "__main__":
    unittest.main()
