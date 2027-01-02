"""Tests for video-to-still continuity resolution, frame extraction, prompt clauses, and VL grounding."""

import asyncio
import io
import json
import os
import tempfile
import unittest
from contextlib import asynccontextmanager
from unittest import mock

import numpy as np
import torch
from PIL import Image

from tests.continuity_support import enable_comfy_cpu

enable_comfy_cpu()

from h3_continuity import (  # noqa: E402
    field_assist,
    image_descriptions,
    media,
    still_continuity,
    story_inputs,
    story_vram,
    story_writer,
    timeline as rules,
)

from .helpers import box, document, parse  # noqa: E402


def _segment_entry(index, box_id, *, frames=39, context_frames=0, played=None, stem=None,
                   fps=24.0, created="2026-12-01T10:00:00", layout="lay1"):
    stem = stem or f"seg_{index:04d}"
    entry = {
        "index": index,
        "stem": stem,
        "frames": frames,
        "context_frames": context_frames,
        "created": created,
        "video": {"file": f"{stem}.mp4", "fps": fps, "width": 64, "height": 64, "frames": frames - context_frames},
        "timeline": {"box": box_id, "layout": layout},
    }
    if played is not None:
        entry["played"] = played
    return entry


def _layer_entry(layer_id, box_id, *, frames=39, stem=None, fps=24.0, created="2026-12-01T10:01:00", layout="lay_l"):
    stem = stem or f"layer@{layer_id}"
    return {
        "layer": layer_id,
        "box": box_id,
        "stem": stem,
        "frames": frames,
        "context_frames": 0,
        "created": created,
        "video": {"file": f"{stem}.mp4", "fps": fps, "width": 64, "height": 64, "frames": frames},
        "timeline": {"layer": layer_id, "box": box_id, "layout": layout},
    }


def _save_png(path, rgb):
    Image.new("RGB", (16, 16), rgb).save(path, format="PNG")


def _png_bytes(rgb):
    buf = io.BytesIO()
    Image.new("RGB", (16, 16), rgb).save(buf, format="PNG")
    return buf.getvalue()


class TimelinePreviewContinuityValidationTest(unittest.TestCase):
    def test_preview_still_continuity_off_parses(self):
        parsed = parse([
            box("b1", 39, "Clip 1.", cut=True, previews=[
                {"target": {"kind": "first"}, "frame": 0, "still_continuity": "off"}
            ]),
        ])
        self.assertEqual(parsed.boxes[0].previews[0]["still_continuity"], "off")

    def test_preview_still_continuity_rejects_invalid_value(self):
        with self.assertRaises(ValueError):
            parse([
                box("b1", 39, "Clip 1.", cut=True, previews=[
                    {"target": {"kind": "first"}, "frame": 0, "still_continuity": "auto"}
                ]),
            ])


class StillContinuityResolveTest(unittest.TestCase):
    def test_continuing_clip_carries_mid_and_closing_frames_even_when_memory_off(self):
        parsed = parse([
            box("b1", 39, "Man enters lobby.", cut=True, memory="off"),
            box("b2", 34, "Man walks to elevator.", cut=False, memory="off"),
        ])
        manifest = {"name": "seq1", "segments": [_segment_entry(1, "b1", frames=39)]}
        plan = still_continuity.resolve(parsed, 1, {"kind": "first"}, manifest=manifest)
        self.assertTrue(plan["active"])
        self.assertEqual(plan["mode"], "continue")
        self.assertEqual(plan["reason"], "continue")
        self.assertTrue(plan["inherited"])
        self.assertEqual(plan["summary"], "Continue · Clip 1 mid-action, Clip 1 last frame")
        self.assertEqual(len(plan["sources"]), 2)
        mid, closing = plan["sources"]
        self.assertEqual(mid["kind"], "video_frame")
        self.assertEqual(mid["box_id"], "b1")
        self.assertEqual(mid["clip"], 1)
        self.assertEqual(mid["frame"], int(39 * 0.40))
        self.assertFalse(mid["closing"])
        self.assertEqual(mid["label"], "mid-action view from previous clip")
        self.assertEqual(closing["box_id"], "b1")
        self.assertEqual(closing["frame"], 38)
        self.assertTrue(closing["closing"])
        self.assertEqual(closing["scope"], "full")
        self.assertTrue(closing["pin"]["closing"])

    def test_short_clip_deduplicates_to_closing_frame_only(self):
        parsed = parse([
            box("b1", 10, "Very short clip.", cut=True, memory="off", exact=True),
            box("b2", 39, "Next shot.", cut=True, memory="scene_tail"),
        ])
        manifest = {"name": "seq1", "segments": [_segment_entry(1, "b1", frames=22, played=10)]}
        plan = still_continuity.resolve(parsed, 1, {"kind": "first"}, manifest=manifest)
        self.assertTrue(plan["active"])
        self.assertEqual(len(plan["sources"]), 1)
        self.assertTrue(plan["sources"][0]["closing"])
        self.assertEqual(plan["sources"][0]["frame"], 9)
        self.assertEqual(plan["summary"], "Scene tail · Clip 1 last frame")

    def test_cut_with_memory_off_returns_inactive(self):
        parsed = parse([
            box("b1", 39, "Man enters lobby.", cut=True, memory="off"),
            box("b2", 39, "Close-up of brass elevator.", cut=True, memory="off"),
        ])
        manifest = {"name": "seq1", "segments": [_segment_entry(1, "b1", frames=39)]}
        plan = still_continuity.resolve(parsed, 1, {"kind": "first"}, manifest=manifest)
        self.assertFalse(plan["active"])
        self.assertEqual(plan["mode"], "off")
        self.assertEqual(plan["reason"], "off")
        self.assertEqual(plan["summary"], "Off (Visual memory is off)")
        self.assertEqual(plan["sources"], [])
        self.assertEqual(plan["missing"], [])

    def test_cut_scene_mode_prioritizes_pre_cut_mid_and_closing_then_establishing(self):
        parsed = parse([
            box("b1", 39, "Lobby wide.", cut=True, memory="off"),
            box("b2", 39, "Lobby mid.", cut=True, memory="scene"),
            box("b3", 39, "Elevator door close-up.", cut=True, memory="scene"),
        ])
        manifest = {
            "name": "seq1",
            "segments": [
                _segment_entry(1, "b1", frames=39),
                _segment_entry(2, "b2", frames=39),
            ],
        }
        plan = still_continuity.resolve(parsed, 2, {"kind": "first"}, manifest=manifest)
        self.assertTrue(plan["active"])
        self.assertEqual(plan["mode"], "scene")
        self.assertEqual(plan["reason"], "cut")
        self.assertEqual(plan["summary"], "Scene · Clip 2 mid-action, Clip 2 last frame")
        self.assertEqual(len(plan["sources"]), 3)
        self.assertEqual(plan["sources"][0]["box_id"], "b2")
        self.assertFalse(plan["sources"][0]["closing"])
        self.assertEqual(plan["sources"][0]["frame"], int(39 * 0.40))
        self.assertEqual(plan["sources"][0]["label"], "mid-action view from previous clip")
        self.assertEqual(plan["sources"][1]["box_id"], "b2")
        self.assertTrue(plan["sources"][1]["closing"])
        self.assertEqual(plan["sources"][1]["frame"], 38)
        self.assertEqual(plan["sources"][1]["label"], "moment before this cut")
        self.assertEqual(plan["sources"][2]["box_id"], "b1")
        self.assertFalse(plan["sources"][2]["closing"])
        self.assertEqual(plan["sources"][2]["frame"], 0)
        self.assertEqual(plan["sources"][2]["label"], "scene establishing view")

    def test_cut_scene_tail_mode_carries_pre_cut_mid_and_closing(self):
        parsed = parse([
            box("b1", 39, "Lobby wide.", cut=True, memory="off"),
            box("b2", 39, "Elevator angle.", cut=True, memory="scene_tail"),
        ])
        manifest = {"name": "seq1", "segments": [_segment_entry(1, "b1", frames=39)]}
        plan = still_continuity.resolve(parsed, 1, {"kind": "first"}, manifest=manifest)
        self.assertTrue(plan["active"])
        self.assertEqual(plan["mode"], "scene_tail")
        self.assertEqual(plan["summary"], "Scene tail · Clip 1 mid-action, Clip 1 last frame")
        self.assertEqual(len(plan["sources"]), 2)
        self.assertEqual(plan["sources"][0]["frame"], int(39 * 0.40))
        self.assertFalse(plan["sources"][0]["closing"])
        self.assertTrue(plan["sources"][1]["closing"])
        self.assertEqual(plan["sources"][1]["frame"], 38)

    def test_cut_selected_same_scene_and_new_scene(self):
        parsed = parse([
            box("b1", 39, "Lobby wide.", cut=True, memory="off"),
            box("b2", 39, "Hallway.", cut=True, memory="selected",
                memories=[{"box": "b1", "frame": 10, "label": "suit and suitcase"}]),
            box("b3", 39, "Rooftop night.", cut=True, new_scene=True, memory="selected",
                memories=[{"box": "b1", "frame": 10, "label": "suit and suitcase"}]),
        ])
        manifest = {
            "name": "seq1",
            "segments": [
                _segment_entry(1, "b1", frames=39),
                _segment_entry(2, "b2", frames=39),
            ],
        }
        # Same-scene cut prepends closing frame + user's selected moment
        plan_same = still_continuity.resolve(parsed, 1, {"kind": "first"}, manifest=manifest)
        self.assertTrue(plan_same["active"])
        self.assertEqual([s["frame"] for s in plan_same["sources"]], [38, 10])
        self.assertEqual([s["scope"] for s in plan_same["sources"]], ["full", "full"])

        # New scene blocks previous-scene closing frame and marks selected moment subject_only
        plan_new = still_continuity.resolve(parsed, 2, {"kind": "first"}, manifest=manifest)
        self.assertTrue(plan_new["active"])
        self.assertTrue(plan_new["new_scene"])
        self.assertEqual(len(plan_new["sources"]), 1)
        self.assertEqual(plan_new["sources"][0]["box_id"], "b1")
        self.assertEqual(plan_new["sources"][0]["frame"], 10)
        self.assertEqual(plan_new["sources"][0]["scope"], "subject_only")

    def test_cut_cast_mode_same_scene_and_new_scene_blocks_place_and_tail(self):
        bible = {
            "entities": [
                {"id": "e1", "kind": "character", "name": "Marco", "pictures": [], "description": "Curly hair, grey suit.", "looks": []},
                {"id": "e2", "kind": "place", "name": "Lobby", "pictures": [], "description": "Warm marble lobby.", "looks": []},
                {"id": "e3", "kind": "place", "name": "Street", "pictures": [], "description": "Rainy street.", "looks": []},
            ]
        }
        parsed = parse(
            [
                box("b1", 39, "Marco enters lobby.", cut=True, memory="off",
                    schedule={"entities": ["e1"], "place": "e2"}, cast={"<Subject 1>": "e1"}),
                box("b2", 39, "Marco presses button.", cut=True, memory="cast",
                    schedule={"entities": ["e1"], "place": "e2"}, cast={"<Subject 1>": "e1"}),
                box("b3", 39, "Marco steps onto rainy street.", cut=True, new_scene=True, memory="cast",
                    schedule={"entities": ["e1"], "place": "e3"}, cast={"<Subject 1>": "e1"}),
            ],
            bible=bible,
        )
        manifest = {
            "name": "seq1",
            "segments": [
                _segment_entry(1, "b1", frames=39),
                _segment_entry(2, "b2", frames=39),
            ],
        }
        plan_same = still_continuity.resolve(parsed, 1, {"kind": "first"}, manifest=manifest)
        self.assertTrue(plan_same["active"])
        self.assertEqual(plan_same["sources"][0]["box_id"], "b1")
        self.assertEqual(plan_same["sources"][0]["frame"], int(39 * 0.40))
        self.assertTrue(plan_same["sources"][1]["closing"])
        self.assertEqual(plan_same["sources"][1]["box_id"], "b1")
        self.assertEqual(plan_same["sources"][1]["scope"], "full")

        plan_new = still_continuity.resolve(parsed, 2, {"kind": "first"}, manifest=manifest)
        self.assertTrue(plan_new["active"])
        self.assertTrue(plan_new["new_scene"])
        self.assertEqual(len(plan_new["sources"]), 1)
        self.assertEqual(plan_new["sources"][0]["box_id"], "b2")
        self.assertEqual(plan_new["sources"][0]["scope"], "subject_only")
        self.assertIn("<Subject 1>", plan_new["sources"][0]["label"])

        # Same-place new_scene=True (e.g. night -> morning in the same lobby) also suppresses place/tail via shared cast_memory.windows()
        self.assertFalse(hasattr(still_continuity, "_cast_character_windows"))
        bible_pinned = {
            "entities": [
                {"id": "e1", "kind": "character", "name": "Marco", "pictures": [], "description": "Curly hair, grey suit.",
                 "looks": [], "pins": [{"box": "b1", "frame": 10}]},
                {"id": "e2", "kind": "place", "name": "Lobby", "pictures": [], "description": "Warm marble lobby.", "looks": []},
            ]
        }
        parsed_same_place = parse(
            [
                box("b1", 39, "Marco in lobby at night.", cut=True, memory="off",
                    schedule={"entities": ["e1"], "place": "e2"}, cast={"<Subject 1>": "e1"}),
                box("b2", 39, "Marco in lobby at dawn.", cut=True, new_scene=True, memory="cast",
                    schedule={"entities": ["e1"], "place": "e2"}, cast={"<Subject 1>": "e1"}),
            ],
            bible=bible_pinned,
        )
        plan_same_place_new = still_continuity.resolve(parsed_same_place, 1, {"kind": "first"}, manifest=manifest)
        self.assertTrue(plan_same_place_new["active"])
        self.assertTrue(plan_same_place_new["new_scene"])
        self.assertEqual(len(plan_same_place_new["sources"]), 1)
        self.assertEqual(plan_same_place_new["sources"][0]["box_id"], "b1")
        self.assertEqual(plan_same_place_new["sources"][0]["frame"], 10)
        self.assertEqual(plan_same_place_new["sources"][0]["scope"], "subject_only")
        self.assertIn("<Subject 1>", plan_same_place_new["sources"][0]["label"])

    def test_cut_cast_mode_cross_location_blocks_predecessor_and_scopes_subjects(self):
        bible = {
            "entities": [
                {"id": "e1", "kind": "character", "name": "Marco", "pictures": [], "description": "Curly hair, grey suit.",
                 "looks": [], "pins": [{"box": "b2", "frame": 10}]},
                {"id": "e2", "kind": "prop", "name": "Lantern", "pictures": [], "description": "Brass lantern.",
                 "looks": [], "pins": [{"box": "b2", "frame": 16}]},
                {"id": "e3", "kind": "place", "name": "Room A", "pictures": [], "description": "Warm study.", "looks": []},
                {"id": "e4", "kind": "place", "name": "Room B", "pictures": [], "description": "Cold hallway.", "looks": []},
            ]
        }
        parsed = parse(
            [
                box("b1", 39, "Empty cold hallway.", cut=True, memory="off",
                    schedule={"entities": [], "place": "e4"}),
                box("b2", 39, "Marco holds lantern in Room A.", cut=True, memory="cast",
                    schedule={"entities": ["e1", "e2"], "place": "e3"}, cast={"<Subject 1>": "e1"}),
                box("b3", 39, "Marco walks into Room B with lantern.", cut=True, new_scene=False, memory="cast",
                    schedule={"entities": ["e1", "e2"], "place": "e4"}, cast={"<Subject 1>": "e1"}),
            ],
            bible=bible,
        )
        manifest = {
            "name": "seq1",
            "segments": [
                _segment_entry(1, "b1", frames=39),
                _segment_entry(2, "b2", frames=39),
            ],
        }
        # Cross-location cut (Room A -> Room B, new_scene=False):
        # - excludes Room A predecessor pair (closing / 40% frame of b2)
        # - carries Marco and Lantern with subject_only scope
        # - keeps earlier Room B view (b1) with full scope
        plan = still_continuity.resolve(parsed, 2, {"kind": "first"}, manifest=manifest)
        self.assertTrue(plan["active"])
        self.assertFalse(plan["new_scene"])
        self.assertFalse(any(src["closing"] for src in plan["sources"]))
        self.assertFalse(any(src["box_id"] == "b2" and src["scope"] == "full" for src in plan["sources"]))
        by_label = {src["label"]: src for src in plan["sources"]}
        self.assertEqual(by_label["showing <Subject 1>"]["scope"], "subject_only")
        self.assertEqual(by_label["showing <Subject 1>"]["box_id"], "b2")
        self.assertEqual(by_label["showing Lantern"]["scope"], "subject_only")
        self.assertEqual(by_label["showing Lantern"]["box_id"], "b2")
        self.assertEqual(by_label["showing Room B"]["scope"], "full")
        self.assertEqual(by_label["showing Room B"]["box_id"], "b1")

        # Fallback Cast cut without bible/schedule still carries full predecessor pair
        parsed_fallback = parse([
            box("b1", 39, "Shot 1.", cut=True, memory="off"),
            box("b2", 39, "Shot 2.", cut=True, new_scene=False, memory="cast"),
        ])
        plan_fb = still_continuity.resolve(parsed_fallback, 1, {"kind": "first"}, manifest=manifest)
        self.assertTrue(plan_fb["active"])
        self.assertGreaterEqual(len(plan_fb["sources"]), 2)
        self.assertEqual(plan_fb["sources"][0]["box_id"], "b1")
        self.assertEqual(plan_fb["sources"][0]["frame"], int(39 * 0.40))
        self.assertTrue(plan_fb["sources"][1]["closing"])
        self.assertTrue(all(src["scope"] == "full" for src in plan_fb["sources"]))

    def test_cut_cast_mode_unpinned_aba_intercut_keeps_target_place_full_scope(self):
        from h3_continuity import cast_memory

        bible = {
            "entities": [
                {"id": "e1", "kind": "character", "name": "Mara", "pictures": [], "description": "Mara.", "looks": []},
                {"id": "e2", "kind": "character", "name": "Jon", "pictures": [], "description": "Jon.", "looks": []},
                {"id": "e3", "kind": "place", "name": "Room A", "pictures": [], "description": "Warm study.", "looks": []},
                {"id": "e4", "kind": "place", "name": "Room B", "pictures": [], "description": "Cold hallway.", "looks": []},
                {"id": "e5", "kind": "prop", "name": "Room B", "pictures": [], "description": "Key tag labeled Room B.",
                 "looks": [], "pins": [{"box": "b2", "frame": 14}]},
            ]
        }
        parsed = parse(
            [
                box("b1", 39, "Mara stands in Room B.", cut=True, memory="off",
                    schedule={"entities": ["e1"], "place": "e4"}),
                box("b2", 39, "Jon inspects the Room B key tag in Room A.", cut=True, memory="cast",
                    schedule={"entities": ["e2", "e5"], "place": "e3"}),
                box("b3", 39, "Mara returns in Room B with the key tag.", cut=True, new_scene=False, memory="cast",
                    schedule={"entities": ["e1", "e5"], "place": "e4"}, cast={"<Subject 1>": "e1"}),
            ],
            bible=bible,
        )
        manifest = {
            "name": "seq1",
            "segments": [
                _segment_entry(1, "b1", frames=39),
                _segment_entry(2, "b2", frames=39),
            ],
        }
        # Both Mara and Room B resolve to unpinned (0, 34); cast_memory.windows deduplicates to Mara's label.
        windows = cast_memory.windows(parsed, 2)
        self.assertEqual(windows, [
            (0, 34, "showing <Subject 1>"),
            (1, 14, "showing Room B"),
        ])
        # Still continuity must keep (b1, 34) at full scope (Room B) and keep the prop named "Room B"
        # from Room A (b2, 14) at subject_only scope (no label-string false positive).
        plan = still_continuity.resolve(parsed, 2, {"kind": "first"}, manifest=manifest)
        self.assertTrue(plan["active"])
        self.assertFalse(any(src["closing"] for src in plan["sources"]))
        by_box = {src["box_id"]: src for src in plan["sources"]}
        self.assertEqual(by_box["b1"]["frame"], 34)
        self.assertEqual(by_box["b1"]["scope"], "full")
        self.assertEqual(by_box["b2"]["frame"], 14)
        self.assertEqual(by_box["b2"]["scope"], "subject_only")

    def test_dialogue_does_not_suppress_still_continuity(self):
        parsed = parse([
            box("b1", 39, "Marco says <d>Hold the elevator!</d>", cut=True, memory="off", dialogue="manual"),
            box("b2", 39, "Marco says <d>Going up.</d>", cut=True, memory="scene_tail", dialogue="manual"),
        ])
        manifest = {"name": "seq1", "segments": [_segment_entry(1, "b1", frames=39)]}
        # Video suppresses replays_previous because both sides speak, but stills MUST still carry predecessor frames
        self.assertFalse(rules.replays_previous(parsed, 1))
        plan = still_continuity.resolve(parsed, 1, {"kind": "first"}, manifest=manifest)
        self.assertTrue(plan["active"])
        self.assertEqual(len(plan["sources"]), 2)
        self.assertEqual(plan["sources"][0]["frame"], int(39 * 0.40))
        self.assertTrue(plan["sources"][1]["closing"])

    def test_opt_out_via_param_or_preview_field(self):
        parsed = parse([
            box("b1", 39, "Lobby.", cut=True, memory="off"),
            box("b2", 39, "Elevator.", cut=True, memory="scene_tail",
                previews=[{"target": {"kind": "last"}, "frame": 38, "still_continuity": "off"}]),
        ])
        manifest = {"name": "seq1", "segments": [_segment_entry(1, "b1", frames=39)]}

        off_param = still_continuity.resolve(parsed, 1, {"kind": "first"}, manifest=manifest, continuity="off")
        self.assertFalse(off_param["active"])
        self.assertEqual(off_param["reason"], "disabled_on_still")
        self.assertFalse(off_param["inherited"])

        off_preview = still_continuity.resolve(parsed, 1, {"kind": "last"}, manifest=manifest)
        self.assertFalse(off_preview["active"])
        self.assertEqual(off_preview["reason"], "disabled_on_still")

        on_first = still_continuity.resolve(parsed, 1, {"kind": "first"}, manifest=manifest)
        self.assertTrue(on_first["active"])

    def test_stacked_layers_resolve_closing_and_on_screen_layer(self):
        parsed = rules.parse(json.dumps(document(
            [
                box("b1", 39, "Wide lobby.", cut=True, memory="off",
                    layers=[{
                        "id": "b1v1", "seed": 2, "prompt": "Close on suitcase.",
                        "first": "", "last": "", "previews": [], "memory": "off", "memories": [], "dialogue": "cues",
                    }],
                    switch={"cuts": [{"at": 20, "to": "b1v1"}], "fade": 4, "sound": "screen"}),
                box("b2", 39, "Elevator doors.", cut=True, memory="scene"),
            ],
            requires=["video-layers-1"],
        )))
        manifest = {
            "name": "seq1",
            "segments": [_segment_entry(1, "b1", frames=39)],
            "layers": [_layer_entry("b1v1", "b1", frames=39)],
        }
        plan = still_continuity.resolve(parsed, 1, {"kind": "first"}, manifest=manifest)
        self.assertTrue(plan["active"])
        # Mid-action frame 15 (< 20) is on main box b1; closing frame 38 is on layer b1v1
        self.assertEqual(plan["sources"][0]["video_id"], "b1")
        self.assertNotIn("video_id", plan["sources"][0]["pin"])
        self.assertEqual(plan["sources"][1]["video_id"], "b1v1")
        self.assertEqual(plan["sources"][1]["pin"]["video_id"], "b1v1")

    def test_multi_track_resolves_same_track_predecessor(self):
        parsed = rules.parse(json.dumps(document(
            [
                box("b1", 39, "Track A clip 1.", cut=True, track="v1", start=0),
                box("b2", 39, "Track B unrelated clip.", cut=True, track="v2", start=0),
                box("b3", 39, "Track A clip 2.", cut=True, memory="scene_tail", track="v1", start=50),
            ],
            requires=["timeline-tracks-1"],
            tracks=[{"id": "v1", "type": "video", "name": "V1"}, {"id": "v2", "type": "video", "name": "V2"}],
        )))
        manifest = {
            "name": "seq1",
            "segments": [
                _segment_entry(1, "b1", frames=39),
                _segment_entry(2, "b2", frames=39),
            ],
        }
        plan = still_continuity.resolve(parsed, 2, {"kind": "first"}, manifest=manifest)
        self.assertTrue(plan["active"])
        self.assertEqual(len(plan["sources"]), 2)
        self.assertTrue(all(s["box_id"] == "b1" for s in plan["sources"]))

    def test_within_box_earlier_guide_included_for_last_target(self):
        guide = {"type": "output", "subfolder": "h3_previews", "filename": "still_abc.png"}
        parsed = parse([
            box("b1", 39, "Lobby.", cut=True, memory="off"),
            box("b2", 39, "Elevator interior.", cut=True, memory="scene_tail",
                previews=[{"target": {"kind": "first"}, "frame": 0, "guide": guide}]),
        ])
        manifest = {"name": "seq1", "segments": [_segment_entry(1, "b1", frames=39)]}
        plan = still_continuity.resolve(parsed, 1, {"kind": "last"}, manifest=manifest)
        self.assertTrue(plan["active"])
        self.assertEqual(len(plan["sources"]), 3)
        self.assertEqual(plan["sources"][0]["kind"], "guide")
        self.assertEqual(plan["sources"][0]["box_id"], "b2")
        self.assertEqual(plan["sources"][0]["label"], "opening frame of this clip (t=0s)")
        self.assertTrue(plan["sources"][0]["same_clip"])
        self.assertTrue(plan["sources"][0]["same_clip_opening"])
        self.assertEqual(plan["target_kind"], "last")
        self.assertEqual(plan["duration_seconds"], 1.6)
        self.assertEqual(plan["sources"][1]["kind"], "video_frame")
        self.assertEqual(plan["sources"][1]["box_id"], "b1")
        self.assertEqual(plan["sources"][2]["kind"], "video_frame")
        self.assertTrue(plan["sources"][2]["closing"])

    def test_unrendered_predecessor_records_missing_and_falls_back_to_same_scene_guide(self):
        guide = {"type": "output", "subfolder": "h3_previews", "filename": "still_prev.png"}
        parsed = parse([
            box("b1", 39, "Lobby.", cut=True, memory="off",
                previews=[{"target": {"kind": "first"}, "frame": 0, "guide": guide}]),
            box("b2", 39, "Elevator.", cut=True, memory="scene_tail"),
            box("b3", 39, "Rooftop.", cut=True, new_scene=True, memory="scene_tail"),
        ])
        empty_manifest = {"name": "seq1", "segments": []}
        plan = still_continuity.resolve(parsed, 1, {"kind": "first"}, manifest=empty_manifest)
        self.assertTrue(plan["active"])
        self.assertEqual(len(plan["missing"]), 1)
        self.assertEqual(plan["missing"][0]["box_id"], "b1")
        self.assertEqual(plan["missing"][0]["reason"], "not_rendered")
        self.assertEqual(len(plan["sources"]), 1)
        self.assertEqual(plan["sources"][0]["kind"], "guide")
        self.assertEqual(plan["sources"][0]["box_id"], "b1")

        # No guide on box 1 -> still active with missing note, never raises
        parsed_no_guide = parse([
            box("b1", 39, "Lobby.", cut=True, memory="off"),
            box("b2", 39, "Elevator.", cut=True, memory="scene_tail"),
        ])
        plan_wait = still_continuity.resolve(parsed_no_guide, 1, {"kind": "first"}, manifest=empty_manifest)
        self.assertTrue(plan_wait["active"])
        self.assertEqual(plan_wait["sources"], [])
        self.assertEqual(plan_wait["summary"], "Scene tail · Clip 1 not rendered yet")

        # new_scene=True does not fall back to previous scene's guide
        plan_new = still_continuity.resolve(parsed, 2, {"kind": "first"}, manifest=empty_manifest)
        self.assertFalse(plan_new["active"])
        self.assertEqual(plan_new["sources"], [])

    def test_exact_dropped_frames_uses_played_last_frame(self):
        parsed = parse([
            box("b1", 30, "Exact clip.", cut=True, exact=True),
            box("b2", 39, "Cut after exact.", cut=True, memory="scene_tail"),
        ])
        manifest = {"name": "seq1", "segments": [_segment_entry(1, "b1", frames=39, played=30)]}
        plan = still_continuity.resolve(parsed, 1, {"kind": "first"}, manifest=manifest)
        self.assertTrue(plan["active"])
        self.assertEqual(plan["sources"][0]["frame"], int(30 * 0.40))
        self.assertEqual(plan["sources"][1]["frame"], 29)
        self.assertTrue(plan["sources"][1]["closing"])

    def test_continuing_clip_with_scene_memory_keeps_mid_closing_and_establishing(self):
        parsed = parse([
            box("b1", 39, "Establish lobby.", cut=True, memory="off"),
            box("b2", 34, "Move to desk.", cut=False, memory="scene"),
            box("b3", 34, "Turn to elevator.", cut=False, memory="scene"),
        ])
        manifest = {
            "name": "seq1",
            "segments": [
                _segment_entry(1, "b1", frames=39),
                _segment_entry(2, "b2", frames=73, context_frames=39),
            ],
        }
        plan = still_continuity.resolve(parsed, 2, {"kind": "first"}, manifest=manifest)
        self.assertTrue(plan["active"])
        self.assertEqual(plan["reason"], "continue")
        self.assertEqual(plan["sources"][0]["box_id"], "b2")
        self.assertEqual(plan["sources"][0]["frame"], int(34 * 0.40))
        self.assertEqual(plan["sources"][1]["box_id"], "b2")
        self.assertTrue(plan["sources"][1]["closing"])
        self.assertEqual(plan["sources"][1]["frame"], 33)
        self.assertTrue(any(s["box_id"] == "b1" and s["frame"] == 0 for s in plan["sources"]))

    def test_explicit_source_pin_overrides_cut_memory_off(self):
        parsed = parse([
            box("b1", 39, "Lobby.", cut=True, memory="off"),
            box("b2", 39, "Hallway.", cut=True, memory="off"),
        ])
        entry = _segment_entry(1, "b1", frames=39)
        manifest = {"name": "seq1", "segments": [entry]}
        pin = {
            "sequence": "seq1",
            "box": "b1",
            "take": still_continuity._take_hash(entry),
            "created": entry["created"],
            "layout": entry["timeline"]["layout"],
            "latent_stamp": None,
            "moment": 12,
        }
        plan = still_continuity.resolve(parsed, 1, {"kind": "first"}, manifest=manifest, explicit_source=pin)
        self.assertTrue(plan["active"])
        self.assertEqual(plan["reason"], "explicit")
        self.assertFalse(plan["inherited"])
        self.assertEqual(len(plan["sources"]), 1)
        self.assertEqual(plan["sources"][0]["frame"], 12)


class FrameExtractionTest(unittest.TestCase):
    def test_closing_prefers_last_png_over_mp4(self):
        with tempfile.TemporaryDirectory() as folder:
            _save_png(os.path.join(folder, "seg_0001_last.png"), (200, 30, 40))
            parsed = parse([
                box("b1", 22, "Clip 1.", cut=True),
                box("b2", 22, "Clip 2.", cut=True, memory="scene_tail"),
            ])
            manifest = {"name": "seq1", "segments": [_segment_entry(1, "b1", frames=22)]}
            plan = still_continuity.resolve(parsed, 1, {"kind": "first"}, manifest=manifest, folder=folder)
            self.assertEqual(len(plan["sources"]), 1)
            img = still_continuity.extract_frame_image(plan["sources"][0], folder)
            self.assertIsNotNone(img)
            self.assertEqual(img.getpixel((8, 8)), (200, 30, 40))
            png = still_continuity.extract_frame_png(plan["sources"][0], folder)
            self.assertTrue(png.startswith(b"\x89PNG"))

    def test_interpolated_48fps_frame_scales_24fps_moment(self):
        with tempfile.TemporaryDirectory() as folder:
            # Build a 48fps video of 20 frames (10 frames at 24fps):
            # 24fps frame 5 -> 48fps index 10. Paint frames 0..9 red, 10..19 green.
            frames = torch.zeros((20, 16, 16, 3), dtype=torch.float32)
            frames[:10, :, :, 0] = 1.0  # red
            frames[10:, :, :, 1] = 1.0  # green
            video_path = os.path.join(folder, "seg_0001.mp4")
            media.write_segment_video(video_path, frames, fps=48.0, crf=0)

            source = {
                "kind": "video_frame",
                "box": 0,
                "box_id": "b1",
                "clip": 1,
                "frame": 5,
                "closing": False,
                "label": "selected",
                "scope": "full",
                "pin": None,
                "file": None,
                "video_path": video_path,
                "fps": 48.0,
            }
            img = still_continuity.extract_frame_image(source, folder)
            self.assertIsNotNone(img)
            r, g, b = img.getpixel((8, 8))
            self.assertGreater(g, 180)
            self.assertLess(r, 80)


class PinnedTakesAndTrimsTest(unittest.TestCase):
    @staticmethod
    def _write_safetensors_take(directory, entry):
        from safetensors.torch import save_file
        path = os.path.join(directory, entry["stem"] + ".safetensors")
        save_file({"latent": torch.zeros((1,), dtype=torch.float32)}, path, metadata={"h3c": json.dumps(entry)})
        return path

    def test_pinned_source_take_resolves_archived_take_and_passes_resolve_pin(self):
        from h3_continuity import stills, takes

        with tempfile.TemporaryDirectory() as root:
            seq_name = "seq_pinned"
            folder = os.path.join(root, seq_name)
            take_rel = "takes/2026-12-01T10-00-00"
            take_dir = os.path.join(folder, take_rel)
            os.makedirs(take_dir, exist_ok=True)

            # Archived earlier take (red)
            archived_entry = _segment_entry(1, "b1", frames=22, created="2026-12-01T10:00:00", layout="lay_old")
            self._write_safetensors_take(take_dir, archived_entry)
            _save_png(os.path.join(take_dir, "seg_0001_last.png"), (220, 20, 20))
            red_frames = torch.zeros((22, 16, 16, 3), dtype=torch.float32)
            red_frames[:, :, :, 0] = 1.0
            media.write_segment_video(os.path.join(take_dir, "seg_0001.mp4"), red_frames, fps=24.0, crf=0)

            # Active newer take in manifest (green)
            newer_entry = _segment_entry(1, "b1", frames=22, created="2026-12-01T10:05:00", layout="lay_new")
            self._write_safetensors_take(folder, newer_entry)
            _save_png(os.path.join(folder, "seg_0001_last.png"), (20, 220, 20))
            green_frames = torch.zeros((22, 16, 16, 3), dtype=torch.float32)
            green_frames[:, :, :, 1] = 1.0
            media.write_segment_video(os.path.join(folder, "seg_0001.mp4"), green_frames, fps=24.0, crf=0)

            manifest = {"name": seq_name, "segments": [newer_entry]}
            with open(os.path.join(folder, "manifest.json"), "w", encoding="utf-8") as fh:
                json.dump(manifest, fh)

            doc = document([
                box("b1", 22, "Clip 1.", cut=True, source_take="2026-12-01T10:00:00"),
                box("b2", 22, "Clip 2.", cut=True, memory="scene_tail"),
            ])
            parsed = rules.parse(json.dumps(doc))

            # 1. Resolves archived take from takes/ with directory-scoped paths and stamps
            plan = still_continuity.resolve(parsed, 1, {"kind": "first"}, manifest=manifest, folder=folder)
            self.assertTrue(plan["active"])
            self.assertEqual(plan["missing"], [])
            self.assertEqual(len(plan["sources"]), 2)
            mid_src, close_src = plan["sources"]
            for src in (mid_src, close_src):
                self.assertEqual(src["pin"]["created"], "2026-12-01T10:00:00")
                self.assertEqual(src["video_path"], os.path.join(take_dir, "seg_0001.mp4"))
                self.assertIsNotNone(src["pin"]["latent_stamp"])
                self.assertIsNotNone(src["pin"]["pixel_stamp"])
            self.assertEqual(close_src["file"], os.path.join(take_dir, "seg_0001_last.png"))
            self.assertTrue(close_src["closing"])
            self.assertTrue(close_src["pin"]["closing"])

            # Pixel extraction reads archived take (red), not active newer take (green)
            img = still_continuity.extract_frame_image(close_src, folder)
            self.assertIsNotNone(img)
            self.assertEqual(img.getpixel((8, 8)), (220, 20, 20))

            # stills.resolve_pin accepts the archived take pin with original_latent conditioning
            body = {"name": seq_name, "timeline": json.dumps(doc), "box": "b2"}
            with mock.patch.object(stills.continuity, "sequences_root", return_value=root):
                resolved = stills.resolve_pin(body, close_src["pin"])
            self.assertEqual(resolved["conditioning"], "original_latent")
            self.assertEqual(os.path.realpath(resolved["folder"]), os.path.realpath(take_dir))
            self.assertEqual(resolved["entry"]["created"], "2026-12-01T10:00:00")

            # 2. Caller-provided saved_takes is reused without scanning takes/ again
            preloaded = takes.saved_takes(folder)
            with mock.patch.object(takes, "saved_takes", side_effect=AssertionError("should not rescan takes/")):
                plan_cached = still_continuity.resolve(
                    parsed, 1, {"kind": "first"}, manifest=manifest, folder=folder, saved_takes=preloaded
                )
            self.assertEqual(plan_cached["sources"][1]["pin"]["created"], "2026-12-01T10:00:00")

    def test_pinned_source_take_resolves_from_manifest_sections(self):
        from h3_continuity import stills

        with tempfile.TemporaryDirectory() as root:
            seq_name = "seq_sections"
            folder = os.path.join(root, seq_name)
            os.makedirs(folder, exist_ok=True)

            patch_entry = {
                "patch": "p1",
                "box": "b1",
                "stem": "patch@p1",
                "frames": 22,
                "context_frames": 0,
                "created": "2026-12-01T11:00:00",
                "video": {"file": "patch@p1.mp4", "fps": 24.0, "width": 16, "height": 16, "frames": 22},
                "timeline": {"box": "b1", "layout": "lay_p1"},
            }
            layer_entry = {
                "layer": "b1_alt",
                "stem": "layer@b1_alt",
                "frames": 22,
                "context_frames": 0,
                "created": "2026-12-01T11:30:00",
                "video": {"file": "layer@b1_alt.mp4", "fps": 24.0, "width": 16, "height": 16, "frames": 22},
                "timeline": {"box": "b1", "layout": "lay_l1"},
            }
            newer_seg = _segment_entry(1, "b1", frames=39, created="2026-12-01T12:00:00", layout="lay_seg")
            frames_22 = torch.zeros((22, 16, 16, 3), dtype=torch.float32)
            for entry in (patch_entry, layer_entry):
                self._write_safetensors_take(folder, entry)
                media.write_segment_video(os.path.join(folder, entry["video"]["file"]), frames_22, fps=24.0, crf=0)

            manifest = {
                "name": seq_name,
                "segments": [newer_seg],
                "patches": [patch_entry],
                "layers": [layer_entry],
            }
            with open(os.path.join(folder, "manifest.json"), "w", encoding="utf-8") as fh:
                json.dump(manifest, fh)

            # 1. Active manifest["patches"] take passes still_continuity.resolve, stills.resolve_pin, and explicit_source
            doc_patch = document([
                box("b1", 39, "Clip 1.", cut=True, source_take="2026-12-01T11:00:00"),
                box("b2", 22, "Clip 2.", cut=True, memory="scene_tail"),
            ])
            parsed_patch = rules.parse(json.dumps(doc_patch))
            plan_patch = still_continuity.resolve(parsed_patch, 1, {"kind": "first"}, manifest=manifest, folder=folder)
            self.assertTrue(plan_patch["active"])
            self.assertEqual(plan_patch["missing"], [])
            patch_pin = plan_patch["sources"][-1]["pin"]
            self.assertEqual(patch_pin["created"], "2026-12-01T11:00:00")
            self.assertEqual(plan_patch["sources"][-1]["frame"], 21)

            body_patch = {"name": seq_name, "timeline": json.dumps(doc_patch), "box": "b2"}
            with mock.patch.object(stills.continuity, "sequences_root", return_value=root):
                resolved_patch = stills.resolve_pin(body_patch, patch_pin)
            self.assertEqual(resolved_patch["conditioning"], "original_latent")
            self.assertEqual(resolved_patch["entry"]["created"], "2026-12-01T11:00:00")
            self.assertEqual(resolved_patch["entry"]["patch"], "p1")

            explicit_plan = still_continuity.resolve(
                parsed_patch, 1, {"kind": "first"}, manifest=manifest, folder=folder, explicit_source=patch_pin
            )
            self.assertTrue(explicit_plan["active"])
            self.assertEqual(explicit_plan["sources"][0]["pin"]["created"], "2026-12-01T11:00:00")

            # 2. Active manifest["layers"] take pinned via source_take also passes stills.resolve_pin
            doc_layer = document([
                box("b1", 39, "Clip 1.", cut=True, source_take="2026-12-01T11:30:00"),
                box("b2", 22, "Clip 2.", cut=True, memory="scene_tail"),
            ])
            parsed_layer = rules.parse(json.dumps(doc_layer))
            plan_layer = still_continuity.resolve(parsed_layer, 1, {"kind": "first"}, manifest=manifest, folder=folder)
            layer_pin = plan_layer["sources"][-1]["pin"]
            self.assertEqual(layer_pin["created"], "2026-12-01T11:30:00")

            body_layer = {"name": seq_name, "timeline": json.dumps(doc_layer), "box": "b2"}
            with mock.patch.object(stills.continuity, "sequences_root", return_value=root):
                resolved_layer = stills.resolve_pin(body_layer, layer_pin)
            self.assertEqual(resolved_layer["conditioning"], "original_latent")
            self.assertEqual(resolved_layer["entry"]["created"], "2026-12-01T11:30:00")
            self.assertEqual(resolved_layer["entry"]["layer"], "b1_alt")

    def test_stills_sources_excludes_active_manifest_patches_and_layers(self):
        from h3_continuity import stills

        with tempfile.TemporaryDirectory() as root:
            seq_name = "seq_sources_scope"
            folder = os.path.join(root, seq_name)
            os.makedirs(folder, exist_ok=True)

            seg_entry = _segment_entry(1, "b1", frames=39, created="2026-12-01T10:00:00", layout="lay_seg")
            patch_entry = {
                "patch": "p1",
                "stem": "patch_0001",
                "frames": 15,
                "context_frames": 0,
                "created": "2026-12-01T11:00:00",
                "video": {"file": "patch_0001.mp4", "fps": 24.0, "width": 64, "height": 64, "frames": 15},
                "timeline": {"box": "b1", "layout": "lay_patch"},
            }
            layer_entry = {
                "layer": "b1_alt",
                "stem": "layer@b1_alt",
                "frames": 39,
                "context_frames": 0,
                "created": "2026-12-01T11:30:00",
                "video": {"file": "layer@b1_alt.mp4", "fps": 24.0, "width": 64, "height": 64, "frames": 39},
                "timeline": {"box": "b1", "layout": "lay_layer"},
            }
            for entry in (seg_entry, patch_entry, layer_entry):
                self._write_safetensors_take(folder, entry)

            manifest = {
                "name": seq_name,
                "segments": [seg_entry],
                "patches": [patch_entry],
                "layers": [layer_entry],
            }
            with open(os.path.join(folder, "manifest.json"), "w", encoding="utf-8") as fh:
                json.dump(manifest, fh)

            doc = document([
                box("b1", 39, "Clip 1.", cut=True),
                box("b2", 22, "Clip 2.", cut=False),
            ])
            body = {"name": seq_name, "timeline": json.dumps(doc), "box": "b2", "target": {"kind": "first"}}
            with mock.patch.object(stills.continuity, "sequences_root", return_value=root):
                res = stills.sources(body)
            self.assertTrue(res["ok"])
            self.assertEqual([c["created"] for c in res["choices"]], ["2026-12-01T10:00:00"])
            self.assertIsNotNone(res["suggested"])
            self.assertEqual(res["suggested"]["created"], "2026-12-01T10:00:00")

            # Without any segments, active patches/layers alone must not appear as main-box choices or suggested
            manifest_no_seg = {
                "name": seq_name,
                "segments": [],
                "patches": [patch_entry],
                "layers": [layer_entry],
            }
            with open(os.path.join(folder, "manifest.json"), "w", encoding="utf-8") as fh:
                json.dump(manifest_no_seg, fh)
            with mock.patch.object(stills.continuity, "sequences_root", return_value=root):
                res_empty = stills.sources(body)
            self.assertTrue(res_empty["ok"])
            self.assertEqual(res_empty["choices"], [])
            self.assertIsNone(res_empty["suggested"])

    def test_split_clip_source_take_passes_resolve_pin_and_explicit_pin(self):
        from h3_continuity import stills

        with tempfile.TemporaryDirectory() as root:
            seq_name = "seq_split"
            folder = os.path.join(root, seq_name)
            os.makedirs(folder, exist_ok=True)

            orig_entry = _segment_entry(1, "b1", frames=39, created="2026-12-01T10:00:00", layout="lay_orig")
            self._write_safetensors_take(folder, orig_entry)
            frames = torch.zeros((39, 16, 16, 3), dtype=torch.float32)
            media.write_segment_video(os.path.join(folder, "seg_0001.mp4"), frames, fps=24.0, crf=0)

            manifest = {"name": seq_name, "segments": [orig_entry]}
            with open(os.path.join(folder, "manifest.json"), "w", encoding="utf-8") as fh:
                json.dump(manifest, fh)

            doc = document([
                box("b1", 39, "Clip 1a.", cut=True, trim_out=15),
                box("b1_split", 39, "Clip 1b.", cut=True, source_box="b1", source_take="2026-12-01T10:00:00", trim_in=15, trim_out=30),
                box("b2", 22, "Clip 2.", cut=True, memory="scene_tail"),
            ])
            parsed = rules.parse(json.dumps(doc))
            plan = still_continuity.resolve(parsed, 2, {"kind": "first"}, manifest=manifest, folder=folder)
            self.assertTrue(plan["active"])
            self.assertEqual(plan["missing"], [])
            close_src = plan["sources"][-1]
            self.assertEqual(close_src["box_id"], "b1_split")
            self.assertEqual(close_src["frame"], 29)
            self.assertFalse(close_src["closing"])
            split_pin = close_src["pin"]
            self.assertEqual(split_pin["box"], "b1_split")
            self.assertEqual(split_pin["created"], "2026-12-01T10:00:00")

            # Round-trip stills.resolve_pin accepts the split-clip pin
            body = {"name": seq_name, "timeline": json.dumps(doc), "box": "b2"}
            with mock.patch.object(stills.continuity, "sequences_root", return_value=root):
                resolved = stills.resolve_pin(body, split_pin)
            self.assertEqual(resolved["conditioning"], "original_latent")
            self.assertEqual(resolved["entry"]["timeline"]["box"], "b1")
            self.assertEqual(resolved["entry"]["created"], "2026-12-01T10:00:00")

            # Round-trip explicit_source also accepts the split-clip pin
            explicit_plan = still_continuity.resolve(
                parsed, 2, {"kind": "first"}, manifest=manifest, folder=folder, explicit_source=split_pin
            )
            self.assertTrue(explicit_plan["active"])
            self.assertEqual(explicit_plan["sources"][0]["box_id"], "b1_split")
            self.assertEqual(explicit_plan["sources"][0]["pin"]["created"], "2026-12-01T10:00:00")

            # Without matching source_take on b1_split, foreign-box pins are still rejected
            doc_unpinned = document([
                box("b1", 39, "Clip 1a.", cut=True),
                box("b1_split", 39, "Clip 1b.", cut=True),
                box("b2", 22, "Clip 2.", cut=True, memory="scene_tail"),
            ])
            body_unpinned = {"name": seq_name, "timeline": json.dumps(doc_unpinned), "box": "b2"}
            with mock.patch.object(stills.continuity, "sequences_root", return_value=root):
                with self.assertRaises(ValueError):
                    stills.resolve_pin(body_unpinned, split_pin)

    def test_layers_on_screen_uses_clamped_actual_frame_from_resolved_entry(self):
        layer_def = {
            "id": "b1_alt",
            "prompt": "Alternate camera angle.",
            "seed": 7,
            "first": None,
            "last": None,
            "previews": [],
            "memory": "off",
            "memories": [],
        }
        switch_def = {
            "cuts": [{"at": 30, "to": "b1_alt"}],
            "fade": 0,
            "sound": "screen",
        }
        b1_box = box("b1", 39, "Main camera.", cut=True)
        b1_box["layers"] = [layer_def]
        b1_box["switch"] = switch_def
        b2_box = box("b2", 22, "Next clip.", cut=True, memory="scene_tail")

        doc = {
            "version": 1,
            "requires": ["video-layers-1"],
            "boxes": [b1_box, b2_box],
        }
        parsed = rules.parse(json.dumps(doc))

        # Resolved base entry only has 22 frames (< swap at 30) while layer entry exists -> clamps to 21 -> main clip
        short_main = _segment_entry(1, "b1", frames=22, created="2026-12-01T10:00:00", layout="lay_short")
        layer_entry = {
            "layer": "b1_alt",
            "stem": "layer@b1_alt",
            "frames": 39,
            "context_frames": 0,
            "created": "2026-12-01T10:01:00",
            "video": {"file": "layer@b1_alt.mp4", "fps": 24.0, "width": 64, "height": 64, "frames": 39},
            "timeline": {"box": "b1", "layout": "lay_layer"},
        }
        manifest_short = {"name": "seq_layers", "segments": [short_main], "layers": [layer_entry]}
        plan_short = still_continuity.resolve(parsed, 1, {"kind": "first"}, manifest=manifest_short)
        self.assertTrue(plan_short["active"])
        self.assertEqual(plan_short["sources"][-1]["frame"], 21)
        self.assertEqual(plan_short["sources"][-1]["video_id"], "b1")
        self.assertNotIn("video_id", plan_short["sources"][-1]["pin"])

        # Full 39-frame main entry without trim -> frame 38 >= 30 -> layer b1_alt is on screen
        full_main = _segment_entry(1, "b1", frames=39, created="2026-12-01T10:02:00", layout="lay_full")
        manifest_full = {"name": "seq_layers", "segments": [full_main], "layers": [layer_entry]}
        plan_full = still_continuity.resolve(parsed, 1, {"kind": "first"}, manifest=manifest_full)
        self.assertEqual(plan_full["sources"][-1]["frame"], 38)
        self.assertEqual(plan_full["sources"][-1]["video_id"], "b1_alt")
        self.assertEqual(plan_full["sources"][-1]["pin"]["video_id"], "b1_alt")

    def test_missing_pinned_source_take_reports_missing_without_fallback(self):
        with tempfile.TemporaryDirectory() as folder:
            newer_entry = _segment_entry(1, "b1", frames=39, created="2026-12-01T10:05:00")
            _save_png(os.path.join(folder, "seg_0001_last.png"), (20, 220, 20))
            manifest = {"name": "seq1", "segments": [newer_entry]}
            parsed = parse([
                box("b1", 39, "Clip 1.", cut=True, source_take="2026-12-01T09:00:00"),
                box("b2", 39, "Clip 2.", cut=True, memory="scene_tail"),
            ])
            plan = still_continuity.resolve(parsed, 1, {"kind": "first"}, manifest=manifest, folder=folder)
            self.assertTrue(plan["active"])
            self.assertEqual(plan["sources"], [])
            self.assertEqual(len(plan["missing"]), 1)
            self.assertEqual(plan["missing"][0]["box_id"], "b1")
            self.assertEqual(plan["missing"][0]["reason"], "not_rendered")

    def test_trim_out_suppresses_last_png_and_decodes_trimmed_closing_frame(self):
        from h3_continuity import stills

        with tempfile.TemporaryDirectory() as folder:
            # Frames 0..29 blue, frames 30..38 red; _last.png is red (untrimmed tail)
            frames = torch.zeros((39, 16, 16, 3), dtype=torch.float32)
            frames[:30, :, :, 2] = 1.0  # blue
            frames[30:, :, :, 0] = 1.0  # red
            video_path = os.path.join(folder, "seg_0001.mp4")
            media.write_segment_video(video_path, frames, fps=24.0, crf=0)
            _save_png(os.path.join(folder, "seg_0001_last.png"), (220, 20, 20))

            entry = _segment_entry(1, "b1", frames=39)
            manifest = {"name": "seq1", "segments": [entry]}
            parsed = parse([
                box("b1", 39, "Clip 1.", cut=True, trim_out=30),
                box("b2", 39, "Clip 2.", cut=True, memory="scene_tail"),
            ])
            plan = still_continuity.resolve(parsed, 1, {"kind": "first"}, manifest=manifest, folder=folder)
            self.assertTrue(plan["active"])
            self.assertEqual(plan["missing"], [])
            self.assertEqual(len(plan["sources"]), 2)
            mid_src, close_src = plan["sources"]
            self.assertEqual(mid_src["frame"], int(30 * 0.40))
            self.assertFalse(mid_src["closing"])
            self.assertEqual(close_src["frame"], 29)
            self.assertFalse(close_src["closing"])
            self.assertFalse(close_src["pin"]["closing"])
            self.assertIsNone(close_src["file"])
            self.assertEqual(close_src["video_path"], video_path)

            # Frame extraction decodes blue frame 29 from mp4 instead of red _last.png
            img = still_continuity.extract_frame_image(close_src, folder)
            self.assertIsNotNone(img)
            r, g, b = img.getpixel((8, 8))
            self.assertGreater(b, 180)
            self.assertLess(r, 80)

            # stills._pixel_source_path also skips _last.png because pin["closing"] is False
            pixel_path, is_last_png = stills._pixel_source_path(folder, entry, close_src["pin"])
            self.assertFalse(is_last_png)
            self.assertEqual(os.path.realpath(pixel_path), os.path.realpath(video_path))

            # If .mp4 is absent when trim_out cuts the tail, _last.png alone must NOT be served
            os.remove(video_path)
            plan_no_mp4 = still_continuity.resolve(parsed, 1, {"kind": "first"}, manifest=manifest, folder=folder)
            self.assertEqual(plan_no_mp4["sources"], [])
            self.assertEqual(len(plan_no_mp4["missing"]), 1)
            self.assertEqual(plan_no_mp4["missing"][0]["box_id"], "b1")

    def test_trim_in_and_trim_out_clamp_mid_action_establishing_and_selected_frames(self):
        manifest = {
            "name": "seq1",
            "segments": [
                _segment_entry(1, "b1", frames=39),
                _segment_entry(2, "b2", frames=39),
            ],
        }

        # 1. Both trim_in=10 and trim_out=30 (visible length 20 >= MID_ACTION_MIN_FRAMES=15)
        parsed_mid = parse([
            box("b1", 39, "Clip 1.", cut=True, trim_in=10, trim_out=30),
            box("b2", 39, "Clip 2.", cut=True, memory="scene_tail"),
        ])
        plan_mid = still_continuity.resolve(parsed_mid, 1, {"kind": "first"}, manifest=manifest)
        self.assertEqual([s["frame"] for s in plan_mid["sources"]], [10 + int(20 * 0.40), 29])
        self.assertFalse(plan_mid["sources"][0]["closing"])
        self.assertFalse(plan_mid["sources"][1]["closing"])

        # 2. Shortened below MID_ACTION_MIN_FRAMES (visible length 14 < 15) -> closing frame only
        parsed_short = parse([
            box("b1", 39, "Clip 1.", cut=True, trim_in=10, trim_out=24),
            box("b2", 39, "Clip 2.", cut=True, memory="scene_tail"),
        ])
        plan_short = still_continuity.resolve(parsed_short, 1, {"kind": "first"}, manifest=manifest)
        self.assertEqual(len(plan_short["sources"]), 1)
        self.assertEqual(plan_short["sources"][0]["frame"], 23)
        self.assertFalse(plan_short["sources"][0]["closing"])

        # 3. trim_in only (tail untrimmed) -> closing stays True, establishing frame 0 clamps to trim_in
        parsed_head = parse([
            box("b1", 39, "Lobby wide.", cut=True, trim_in=10),
            box("b2", 39, "Lobby mid.", cut=True, memory="scene"),
            box("b3", 39, "Elevator.", cut=True, memory="scene"),
        ])
        plan_head = still_continuity.resolve(parsed_head, 2, {"kind": "first"}, manifest=manifest)
        est = next(s for s in plan_head["sources"] if s["box_id"] == "b1")
        self.assertEqual(est["frame"], 10)
        plan_head_b2 = still_continuity.resolve(parsed_head, 1, {"kind": "first"}, manifest=manifest)
        self.assertEqual([s["frame"] for s in plan_head_b2["sources"]], [10 + int(29 * 0.40), 38])
        self.assertTrue(plan_head_b2["sources"][1]["closing"])

        # 4. selected memory frames outside [trim_in, trim_end) clamp into visible window
        parsed_sel = parse([
            box("b1", 39, "Clip 1.", cut=True, trim_in=10, trim_out=30),
            box("b2", 39, "Clip 2.", cut=True, memory="selected",
                memories=[{"box": "b1", "frame": 2, "label": "early detail"}]),
        ])
        plan_sel = still_continuity.resolve(parsed_sel, 1, {"kind": "first"}, manifest=manifest)
        self.assertEqual([s["frame"] for s in plan_sel["sources"]], [29, 10])
        self.assertFalse(plan_sel["sources"][0]["closing"])

    def test_reversed_predecessor_resolves_trim_in_skips_last_png_and_requires_mp4(self):
        from h3_continuity import stills

        with tempfile.TemporaryDirectory() as folder:
            # Frame 0..9 green (played last when reversed), frame 38 red (_last.png)
            frames = torch.zeros((39, 16, 16, 3), dtype=torch.float32)
            frames[:10, :, :, 1] = 1.0   # green at trim_in=0..9
            frames[10:, :, :, 0] = 1.0   # red at 10..38
            video_path = os.path.join(folder, "seg_0001.mp4")
            media.write_segment_video(video_path, frames, fps=24.0, crf=0)
            _save_png(os.path.join(folder, "seg_0001_last.png"), (220, 20, 20))

            entry = _segment_entry(1, "b1", frames=39)
            manifest = {"name": "seq1", "segments": [entry]}
            b1 = box("b1", 39, "Clip 1.", cut=True)
            b1["reverse"] = True
            b2 = box("b2", 39, "Clip 2.", cut=True, memory="scene_tail")
            parsed = parse([b1, b2])

            plan = still_continuity.resolve(parsed, 1, {"kind": "first"}, manifest=manifest, folder=folder)
            self.assertTrue(plan["active"])
            self.assertEqual(plan["missing"], [])
            self.assertEqual(len(plan["sources"]), 2)
            mid_src, close_src = plan["sources"]
            # Mid-action at 40% of 39 = vis 15 -> reversed source 39 - 15 - 1 = 23
            self.assertEqual(mid_src["frame"], 23)
            self.assertFalse(mid_src["closing"])
            # Closing frame on reversed clip is trim_in (0), not played - 1 (38)
            self.assertEqual(close_src["frame"], 0)
            self.assertFalse(close_src["closing"])
            self.assertFalse(close_src["pin"]["closing"])
            self.assertEqual(close_src["pin"]["speed"], 1.0)
            self.assertTrue(close_src["pin"]["reverse"])
            self.assertIsNone(close_src["file"])
            self.assertEqual(close_src["video_path"], video_path)

            # extract_frame_image decodes green frame 0 from mp4 instead of red _last.png
            img = still_continuity.extract_frame_image(close_src, folder)
            self.assertIsNotNone(img)
            r, g, b = img.getpixel((8, 8))
            self.assertGreater(g, 180)
            self.assertLess(r, 80)

            # stills._pixel_source_path skips _last.png even if closing were set on pin
            forced_pin = dict(close_src["pin"], closing=True)
            pixel_path, is_last_png = stills._pixel_source_path(folder, entry, forced_pin)
            self.assertFalse(is_last_png)
            self.assertEqual(os.path.realpath(pixel_path), os.path.realpath(video_path))

            # Removing .mp4 leaves only _last.png: reversed closing frame must report as missing
            os.remove(video_path)
            plan_no_mp4 = still_continuity.resolve(parsed, 1, {"kind": "first"}, manifest=manifest, folder=folder)
            self.assertEqual(plan_no_mp4["sources"], [])
            self.assertEqual(len(plan_no_mp4["missing"]), 1)
            self.assertEqual(plan_no_mp4["missing"][0]["box_id"], "b1")

    def test_retimed_speed_and_reverse_mid_action_establishing_and_selected_mapping(self):
        manifest = {
            "name": "seq1",
            "segments": [
                _segment_entry(1, "b1", frames=22),
                _segment_entry(2, "b2", frames=39),
            ],
        }

        # 1. Sped-up clip (22f @ 2.0x -> 11 visible < MID_ACTION_MIN_FRAMES=15) suppresses mid-action
        b1_fast = box("b1", 22, "Clip 1.", cut=True)
        b1_fast["speed"] = 2.0
        parsed_fast = parse([b1_fast, box("b2", 22, "Clip 2.", cut=True, memory="scene_tail")])
        plan_fast = still_continuity.resolve(parsed_fast, 1, {"kind": "first"}, manifest=manifest)
        self.assertEqual([s["frame"] for s in plan_fast["sources"]], [21])
        self.assertEqual(plan_fast["sources"][0]["pin"]["speed"], 2.0)
        self.assertFalse(plan_fast["sources"][0]["pin"]["reverse"])

        # 2. Slowed-down short clip (10f @ 0.5x -> 20 visible >= 15) enables mid-action
        manifest_short = {"name": "seq1", "segments": [_segment_entry(1, "b1", frames=22, played=10)]}
        b1_slow = box("b1", 10, "Short clip.", cut=True, exact=True)
        b1_slow["speed"] = 0.5
        parsed_slow = parse([b1_slow, box("b2", 22, "Clip 2.", cut=True, memory="scene_tail")])
        plan_slow = still_continuity.resolve(parsed_slow, 1, {"kind": "first"}, manifest=manifest_short)
        # vis_len=20 -> mid_vis=8 -> source round(8 * 0.5) = 4, closing = 9
        self.assertEqual([s["frame"] for s in plan_slow["sources"]], [4, 9])

        # 3. Reversed + trimmed establishing frame 0 mirrors to trim_end - 1; mid-action & closing mirror
        manifest39 = {
            "name": "seq1",
            "segments": [
                _segment_entry(1, "b1", frames=39),
                _segment_entry(2, "b2", frames=39),
            ],
        }
        b1_rev_trim = box("b1", 39, "Lobby wide.", cut=True, trim_in=5, trim_out=35)
        b1_rev_trim["reverse"] = True
        b2_mid = box("b2", 39, "Lobby mid.", cut=True, memory="scene")
        b3_cut = box("b3", 39, "Elevator.", cut=True, memory="scene")
        parsed_rev_scene = parse([b1_rev_trim, b2_mid, b3_cut])
        plan_b3 = still_continuity.resolve(parsed_rev_scene, 2, {"kind": "first"}, manifest=manifest39)
        est = next(s for s in plan_b3["sources"] if s["box_id"] == "b1")
        # Opening playback frame 0 of reversed [5, 35) is source frame 34
        self.assertEqual(est["frame"], 34)
        self.assertFalse(est["closing"])

        plan_b2 = still_continuity.resolve(parsed_rev_scene, 1, {"kind": "first"}, manifest=manifest39)
        # trimmed_len=30, mid_vis=12 -> reversed source 35 - 12 - 1 = 22; closing -> trim_in = 5
        self.assertEqual([s["frame"] for s in plan_b2["sources"]], [22, 5])

        # 4. Selected memory on reversed trimmed clip uses visible playback coordinates & near-end dedup
        b2_sel_early = box(
            "b2", 39, "Clip 2.", cut=True, memory="selected",
            memories=[{"box": "b1", "frame": 2, "label": "early detail"}],
        )
        plan_sel_early = still_continuity.resolve(parse([b1_rev_trim, b2_sel_early]), 1, {"kind": "first"}, manifest=manifest39)
        # Prepending closing (trim_in=5) + visible frame 2 (35 - 2 - 1 = 32)
        self.assertEqual([s["frame"] for s in plan_sel_early["sources"]], [5, 32])

        b2_sel_near_end = box(
            "b2", 39, "Clip 2.", cut=True, memory="selected",
            memories=[{"box": "b1", "frame": 28, "label": "near end"}],
        )
        plan_sel_near = still_continuity.resolve(parse([b1_rev_trim, b2_sel_near_end]), 1, {"kind": "first"}, manifest=manifest39)
        # Visible frame 28 >= 30 - 5 = 25 -> suppresses redundant closing frame; maps to 35 - 28 - 1 = 6
        self.assertEqual([s["frame"] for s in plan_sel_near["sources"]], [6])

    def test_pin_retiming_invalidation_legacy_compat_and_stills_sources(self):
        from h3_continuity import stills

        with tempfile.TemporaryDirectory() as folder:
            frames = torch.zeros((22, 16, 16, 3), dtype=torch.float32)
            frames[:, :, :, 2] = 1.0
            video_path = os.path.join(folder, "seg_0001.mp4")
            media.write_segment_video(video_path, frames, fps=24.0, crf=0)
            entry = _segment_entry(1, "b1", frames=22)
            seq_name = os.path.basename(folder)
            manifest = {"name": seq_name, "segments": [entry]}
            with open(os.path.join(folder, "manifest.json"), "w", encoding="utf-8") as fh:
                json.dump(manifest, fh)

            # Default unretimed timeline
            b1_def = box("b1", 22, "Clip 1.", cut=True)
            b2 = box("b2", 22, "Clip 2.", cut=False, memory="off")
            tl_def = json.dumps(document([b1_def, b2]))
            parsed_def = rules.parse(tl_def)

            plan_def = still_continuity.resolve(parsed_def, 1, {"kind": "first"}, manifest=manifest, folder=folder)
            pin_def = plan_def["sources"][-1]["pin"]
            self.assertEqual(pin_def["speed"], 1.0)
            self.assertFalse(pin_def["reverse"])

            # Legacy pin (no speed/reverse keys) stays valid on default clip
            legacy_pin = {k: v for k, v in pin_def.items() if k not in ("speed", "reverse")}
            resolved_legacy = still_continuity._resolve_explicit_pin(
                parsed_def, legacy_pin, {"b1": entry}, {}, folder, seq_name, False, manifest=manifest,
            )
            self.assertIsNotNone(resolved_legacy)
            with mock.patch.object(stills, "_sequence", return_value=(parsed_def, folder, seq_name)), \
                    mock.patch.object(stills, "_contained", side_effect=lambda root, *parts: os.path.join(root, *parts)):
                self.assertIsNotNone(stills.resolve_pin({"name": seq_name, "timeline": tl_def, "box": "b2"}, legacy_pin))

            # Changing speed or toggling reverse rejects both new and legacy pins
            b1_spd = box("b1", 22, "Clip 1.", cut=True)
            b1_spd["speed"] = 1.5
            tl_spd = json.dumps(document([b1_spd, b2]))
            parsed_spd = rules.parse(tl_spd)
            b1_rev_only = box("b1", 22, "Clip 1.", cut=True)
            b1_rev_only["reverse"] = True
            tl_rev_only = json.dumps(document([b1_rev_only, b2]))
            parsed_rev_only = rules.parse(tl_rev_only)
            for parsed_alt, tl_alt in ((parsed_spd, tl_spd), (parsed_rev_only, tl_rev_only)):
                for test_pin in (pin_def, legacy_pin):
                    self.assertIsNone(
                        still_continuity._resolve_explicit_pin(
                            parsed_alt, test_pin, {"b1": entry}, {}, folder, seq_name, False, manifest=manifest,
                        )
                    )
                    with mock.patch.object(stills, "_sequence", return_value=(parsed_alt, folder, seq_name)), \
                            mock.patch.object(stills, "_contained", side_effect=lambda root, *parts: os.path.join(root, *parts)):
                        with self.assertRaises(ValueError):
                            stills.resolve_pin({"name": seq_name, "timeline": tl_alt, "box": "b2"}, test_pin)

            # Invalid moment values (bool, negative, >= played, non-int, missing) are rejected
            invalid_moments = [True, False, -1, 22, 30, 1.5, "0", None]
            bad_moment_pins = [dict(pin_def, moment=bad) for bad in invalid_moments]
            bad_moment_pins.append({k: v for k, v in pin_def.items() if k != "moment"})
            for bad_pin in bad_moment_pins:
                self.assertIsNone(
                    still_continuity._resolve_explicit_pin(
                        parsed_def, bad_pin, {"b1": entry}, {}, folder, seq_name, False, manifest=manifest,
                    ),
                    msg=f"expected invalid moment pin to be rejected: {bad_pin!r}",
                )
                with mock.patch.object(stills, "_sequence", return_value=(parsed_def, folder, seq_name)), \
                        mock.patch.object(stills, "_contained", side_effect=lambda root, *parts: os.path.join(root, *parts)):
                    with self.assertRaises(ValueError):
                        stills.resolve_pin({"name": seq_name, "timeline": tl_def, "box": "b2"}, bad_pin)

            # Invalid speed / reverse values (bool, 0, negative, NaN, Inf, explicit None, non-bool reverse) are rejected
            bad_retiming_pins = [
                dict(pin_def, speed=True),
                dict(pin_def, speed=False),
                dict(pin_def, speed=0),
                dict(pin_def, speed=-1.0),
                dict(pin_def, speed=float("nan")),
                dict(pin_def, speed=float("inf")),
                dict(pin_def, speed=float("-inf")),
                dict(pin_def, speed=None),
                dict(pin_def, speed="1.0"),
                dict(pin_def, reverse=None),
                dict(pin_def, reverse=1),
                dict(pin_def, reverse="false"),
            ]
            for bad_pin in bad_retiming_pins:
                self.assertIsNone(
                    still_continuity._resolve_explicit_pin(
                        parsed_def, bad_pin, {"b1": entry}, {}, folder, seq_name, False, manifest=manifest,
                    ),
                    msg=f"expected invalid speed/reverse pin to be rejected: {bad_pin!r}",
                )
                with mock.patch.object(stills, "_sequence", return_value=(parsed_def, folder, seq_name)), \
                        mock.patch.object(stills, "_contained", side_effect=lambda root, *parts: os.path.join(root, *parts)):
                    with self.assertRaises(ValueError):
                        stills.resolve_pin({"name": seq_name, "timeline": tl_def, "box": "b2"}, bad_pin)

            # Freeze clips ignore leftover speed/reverse metadata
            b1_freeze = box("b1", 22, "Clip 1.", cut=True)
            b1_freeze["freeze"] = {"source_take": entry["created"], "source_frame": 0, "frames": 22}
            b1_freeze["speed"] = 2.0
            b1_freeze["reverse"] = True
            tl_freeze = json.dumps(document([b1_freeze, b2]))
            parsed_freeze = rules.parse(tl_freeze)
            plan_freeze = still_continuity.resolve(
                parsed_freeze, 1, {"kind": "first"}, manifest=manifest, folder=folder,
            )
            freeze_closing = plan_freeze["sources"][-1]
            self.assertEqual(freeze_closing["frame"], 21)
            self.assertEqual(freeze_closing["pin"]["speed"], 1.0)
            self.assertFalse(freeze_closing["pin"]["reverse"])
            self.assertIsNotNone(
                still_continuity._resolve_explicit_pin(
                    parsed_freeze, legacy_pin, {"b1": entry}, {}, folder, seq_name, False, manifest=manifest,
                )
            )

            # stills.sources suggests trim_in for reversed trimmed predecessor and includes speed/reverse metadata
            b1_rev = box("b1", 22, "Clip 1.", cut=True, trim_in=4, trim_out=18)
            b1_rev["reverse"] = True
            b1_rev["speed"] = 1.5
            tl_rev = json.dumps(document([b1_rev, b2]))
            parsed_rev = rules.parse(tl_rev)
            with mock.patch.object(stills, "_sequence", return_value=(parsed_rev, folder, seq_name)), \
                    mock.patch.object(stills, "_contained", side_effect=lambda root, *parts: os.path.join(root, *parts)):
                res = stills.sources({"name": seq_name, "timeline": tl_rev, "box": "b2", "target": {"kind": "first"}})
            self.assertTrue(res["ok"])
            self.assertIsNotNone(res["suggested"])
            self.assertEqual(res["suggested"]["moment"], 4)
            self.assertEqual(res["suggested"]["speed"], 1.5)
            self.assertTrue(res["suggested"]["reverse"])

    def test_retimed_framepack_and_cast_tail_labels_and_half_up_rounding(self):
        from h3_continuity import cast_memory, visual_memory

        # Half-up rounding parity with JS timelineOffsetToSourceFrame / sourceFrameToTimelineOffset
        # On .5 midpoints (1 * 0.5 = 0.5, 5 * 0.5 = 2.5), banker's rounding gave 0/2; half-up gives 1/3.
        self.assertEqual(rules.map_retimed_playback_frame(1, 0, 22, 0.5, False, delivered=1), 1)
        self.assertEqual(rules.map_retimed_playback_frame(5, 0, 22, 0.5, False, delivered=1), 3)
        self.assertEqual(rules.map_retimed_playback_frame(1, 0, 22, 0.5, True, delivered=1), 20)
        self.assertEqual(rules.map_retimed_playback_frame(5, 0, 22, 0.5, True, delivered=1), 18)

        b_spd = box("b1", 22, "Clip 1.", cut=True)
        b_spd["speed"] = 2.0
        parsed_spd = parse([b_spd])
        # offset=1 / 2.0 = 0.5 -> half-up 1 (banker's rounding would give 0); offset=5 / 2.0 = 2.5 -> 3
        self.assertEqual(still_continuity.stack_playback_frame(parsed_spd, 0, 1), 1)
        self.assertEqual(still_continuity.stack_playback_frame(parsed_spd, 0, 5), 3)

        # Shared tail-label predicate includes FramePack's "earlier landmark showing {name}"
        self.assertTrue(rules.is_tail_memory_label("earlier landmark showing Hero"))
        self.assertTrue(rules.is_tail_memory_label("showing Hero"))
        self.assertFalse(rules.is_tail_memory_label("earlier scene landmark showing Hero"))

        # visual_memory._map_retimed_moment promotes "earlier landmark showing Hero" to tail/closing
        self.assertEqual(
            visual_memory._map_retimed_moment(17, 2, 20, 22, 0.5, False, "earlier landmark showing Hero"),
            17,  # trim_end(20) - span(3) = 17, not mid-clip
        )
        self.assertEqual(
            visual_memory._map_retimed_moment(17, 2, 20, 22, 0.5, True, "earlier landmark showing Hero"),
            2,  # trim_in(2) when reversed
        )

        # still_continuity.resolve promotes FramePack "earlier landmark showing Hero" and cast "showing Hero" on retimed clips
        entry22 = _segment_entry(1, "b1", frames=22)
        manifest22 = {"name": "seq", "segments": [entry22]}

        for speed, reverse, expected_frame in ((0.5, False, 19), (0.5, True, 2)):
            b1 = box("b1", 22, "Hero stands in hallway.", cut=True, trim_in=2, trim_out=20)
            b1["speed"] = speed
            b1["reverse"] = reverse
            b2_fp = box("b2", 22, "Hero enters room.", cut=True, new_scene=True, memory="framepack")
            parsed_fp = parse([b1, b2_fp])
            with mock.patch.object(rules, "memory_sources", return_value=[(0, 17, "earlier landmark showing Hero")]):
                plan_fp = still_continuity.resolve(parsed_fp, 1, {"kind": "first"}, manifest=manifest22)
            self.assertEqual([s["frame"] for s in plan_fp["sources"]], [expected_frame])

            b2_cast = box("b2", 22, "Hero enters room.", cut=True, new_scene=True, memory="cast")
            parsed_cast = parse([b1, b2_cast])
            with mock.patch.object(cast_memory, "windows", return_value=[(0, 17, "showing Hero")]):
                plan_cast = still_continuity.resolve(parsed_cast, 1, {"kind": "first"}, manifest=manifest22)
            self.assertEqual([s["frame"] for s in plan_cast["sources"]], [expected_frame])

    def test_still_continuity_module_avoids_heavy_top_level_imports(self):
        import ast
        path = os.path.join(os.path.dirname(still_continuity.__file__), "still_continuity.py")
        with open(path, "r", encoding="utf-8") as fh:
            tree = ast.parse(fh.read(), filename=path)
        forbidden = {"torch", "av", "comfy_api", "stacks"}
        top_level_imported = set()
        for node in tree.body:
            if isinstance(node, ast.Import):
                for alias in node.names:
                    top_level_imported.add(alias.name.split(".")[0])
            elif isinstance(node, ast.ImportFrom):
                if node.module:
                    top_level_imported.add(node.module.split(".")[0])
                for alias in node.names:
                    top_level_imported.add(alias.name.split(".")[0])
        self.assertEqual(top_level_imported & forbidden, set())


class PromptClauseAndApiSummaryTest(unittest.TestCase):
    def test_prompt_clause_variants(self):
        self.assertEqual(still_continuity.prompt_clause({"reason": "cut"}, []), "")

        cont_first = still_continuity.prompt_clause(
            {"reason": "continue"},
            [("<Picture 1>", {"scope": "full"})],
            target_kind="first",
        )
        self.assertIn("Seamlessly continue from <Picture 1>", cont_first)

        cut_full = still_continuity.prompt_clause(
            {"reason": "cut"},
            [("<Picture 1>", {"scope": "full"}), ("<Picture 2>", {"scope": "full"})],
            target_kind="first",
            vl_summary="Curly-haired man in grey suit holding dark suitcase in warm marble lobby.",
        )
        self.assertIn("<Picture 1> and <Picture 2>", cut_full)
        self.assertIn("new camera angle", cut_full)
        self.assertIn("rather than copying <Picture 1> and <Picture 2>'s pose or composition", cut_full)
        self.assertIn("Continuity facts from <Picture 1> and <Picture 2>: Curly-haired man", cut_full)

        new_scene_subj = still_continuity.prompt_clause(
            {"reason": "cut"},
            [("<Picture 1>", {"scope": "subject_only"})],
            target_kind="first",
        )
        self.assertIn("Preserve only the carried subject identity", new_scene_subj)
        self.assertIn("new setting, lighting", new_scene_subj)

        vl_only = still_continuity.prompt_clause({"reason": "cut"}, [], vl_summary="Warm brass elevator.")
        self.assertEqual(vl_only, "Continuity details: Warm brass elevator.")

        # Cut Last frame with same-clip opening ref X + duration + time-invariant VL traits
        last_same = still_continuity.prompt_clause(
            {"reason": "cut", "target_kind": "last", "duration_seconds": 5.0},
            [("<Picture 3>", {"scope": "full", "same_clip": True, "same_clip_opening": True})],
            target_kind="last",
            vl_summary="Woman in burgundy trench coat in rain-slicked brick alley.",
            duration_s=5.0,
        )
        self.assertIn("FINAL frame 5 seconds later", last_same)
        self.assertIn("EARLIER opening moment (t = 0s)", last_same)
        self.assertIn("do NOT copy the opening pose", last_same)
        self.assertIn("Time-invariant identity and setting traits", last_same)

        # Cut Last frame with sheets-only (X omitted from pixel refs, VL-only)
        last_vl_only = still_continuity.prompt_clause(
            {"reason": "cut", "target_kind": "last", "duration_seconds": 4.0},
            [],
            target_kind="last",
            vl_summary="Warm tungsten café interior, woman in green wool coat.",
            duration_s=4.0,
        )
        self.assertIn("FINAL frame after 4 seconds", last_vl_only)
        self.assertIn("Time-invariant identity and setting traits", last_vl_only)

    def test_project_last_frame_prompt_extracts_end_state_and_closing_shot(self):
        multi_shot = (
            "subject_definitions:\n"
            "<Subject 1> is Mira wearing a dark green coat; appearance reference: @image1\n\n"
            "detailed_description:\n"
            "Clean modern digital cinematography, warm tungsten light.\n"
            "[Shot 1] Wide shot. Initial state: <Subject 1> stands near the doorway holding a closed brass key.\n"
            "Trigger: She hears footsteps.\n"
            "End state: <Subject 1> sits beside the window looking out.\n"
            "[Shot 2] At 00:02.000, Close-up. Initial state: <Subject 1> reaches toward the tabletop lamp.\n"
            "End state: <Subject 1> has switched the lamp off, resting both palms flat on the dark wooden table in dim blue twilight.\n\n"
            "overall_soundscape:\nRain against glass.\n\n"
            "non_diegetic_music:\nLow cello."
        )
        end_state = still_continuity.extract_closing_end_state(multi_shot)
        self.assertIn("switched the lamp off", end_state)
        self.assertNotIn("doorway", end_state)

        projected = still_continuity.project_last_frame_prompt(
            multi_shot,
            duration_s=5.0,
            ending_summary="Mira rests both hands on the darkened table beside the unlit lamp.",
        )
        self.assertIn("t = 5 seconds", projected)
        self.assertIn("Mira rests both hands on the darkened table", projected)
        self.assertIn("switched the lamp off", projected)
        self.assertIn("@image1", projected)
        self.assertNotIn("Initial state:", projected)
        self.assertNotIn("subject_definitions:", projected)
        self.assertNotIn("detailed_description:", projected)
        self.assertNotIn("overall_soundscape:", projected)
        self.assertNotIn("non_diegetic_music:", projected)
        self.assertNotIn("doorway", projected)

    def test_surgical_preamble_conflict_stripping_never_mutates_shot_body(self):
        raw_prompt = (
            "integrated_multimodal_description:\n"
            "Live-action 35mm anamorphic photography; each situation keeps its own palette, "
            "the concert hall is cold steel blue with one white light bar and haze.\n"
            "[Shot 1] Inside the brass elevator looking out; the concert hall is cold steel blue with one white light bar and haze stays untouched if inside shot.\n"
            "Camera position: Behind the woman's shoulder.\n\n"
            "overall_soundscape:\nSilent.\n\n"
            "non_diegetic_music:\nN/A"
        )
        # When inactive, prompt is returned byte-for-byte untouched
        untouched, stripped_none = still_continuity.apply_prompt_continuity(
            raw_prompt, {"reason": "off"}, [], vl_summary="", conflicting_phrases=["the concert hall is cold steel blue with one white light bar and haze"]
        )
        self.assertEqual(untouched, raw_prompt)
        self.assertEqual(stripped_none, [])

        # When active, removes conflict ONLY from preamble before [Shot 1], strips video-only wrapper/audio footers
        grounded, stripped = still_continuity.apply_prompt_continuity(
            raw_prompt,
            {"reason": "cut"},
            [("<Picture 1>", {"scope": "full"}), ("<Picture 2>", {"scope": "full"})],
            vl_summary="Man carries black duffel bag in dim warm marble lobby.",
            conflicting_phrases=["the concert hall is cold steel blue with one white light bar and haze"],
        )
        self.assertEqual(stripped, ["the concert hall is cold steel blue with one white light bar and haze"])
        self.assertNotIn("integrated_multimodal_description:", grounded)
        self.assertNotIn("overall_soundscape:", grounded)
        self.assertNotIn("non_diegetic_music:", grounded)
        preamble, shot_body = grounded.split("[Shot 1]", 1)
        self.assertNotIn("cold steel blue", preamble)
        self.assertIn("Live-action 35mm anamorphic photography", preamble)
        # Body after [Shot 1] must NEVER be mutated!
        self.assertIn("the concert hall is cold steel blue with one white light bar and haze stays untouched if inside shot.", shot_body)
        self.assertIn("Camera position: Behind the woman's shoulder.", shot_body)
        self.assertIn("Continuity facts from <Picture 1> and <Picture 2>: Man carries black duffel bag", grounded)

    def test_api_summary_shape_excludes_filesystem_paths(self):
        parsed = parse([
            box("b1", 39, "Lobby.", cut=True),
            box("b2", 39, "Elevator.", cut=True, memory="scene_tail"),
        ])
        manifest = {"name": "seq1", "segments": [_segment_entry(1, "b1", frames=39)]}
        plan = still_continuity.resolve(parsed, 1, {"kind": "first"}, manifest=manifest)
        summary = still_continuity.api_summary(plan, vl_available=True)
        self.assertTrue(summary["active"])
        self.assertEqual(summary["mode"], "scene_tail")
        self.assertEqual(summary["reason"], "cut")
        self.assertFalse(summary["new_scene"])
        self.assertTrue(summary["inherited"])
        self.assertTrue(summary["vl_available"])
        self.assertEqual(summary["summary"], "Scene tail · Clip 1 mid-action, Clip 1 last frame")
        self.assertEqual(
            summary["sources"],
            [
                {
                    "kind": "video_frame",
                    "box": 0,
                    "box_id": "b1",
                    "clip": 1,
                    "frame": int(39 * 0.40),
                    "label": "mid-action view from previous clip",
                    "ready": True,
                },
                {
                    "kind": "video_frame",
                    "box": 0,
                    "box_id": "b1",
                    "clip": 1,
                    "frame": 38,
                    "label": "moment before this cut",
                    "ready": True,
                },
            ],
        )
        self.assertEqual(summary["missing"], [])


class VisionContinuityTest(unittest.TestCase):
    def setUp(self):
        self._reset_vram()

    def tearDown(self):
        self._reset_vram()

    @staticmethod
    def _reset_vram():
        with story_vram._STATE_LOCK:
            story_vram._RESIDENT = None
            story_vram._ACTIVE_AI_CALLS = 0
            story_vram._FAST_AI_HANDLES.clear()
            story_vram._AI_IDLE.set()
            story_vram._RELEASE_DONE = None
            story_vram.RELEASES.clear()
        story_vram.TURNS.clear()

    def _workflow(self, *, vision_model="", model="", base_url="http://127.0.0.1:1234/v1", pictures=True):
        return {
            "timeline_node": "1",
            "api": {
                "1": {"class_type": "H3C_Timeline", "inputs": {"story": ["2", 0]}},
                "2": {
                    "class_type": "H3C_Story",
                    "inputs": {
                        "base_url": base_url,
                        "model": model,
                        "vision_base_url": "",
                        "vision_model": vision_model,
                        "pictures": pictures,
                        "free_vram": True,
                        "thinking": "off",
                    },
                },
            },
        }

    def test_has_vision_provider_and_local_discovery(self):
        self.assertFalse(image_descriptions.has_vision_provider(None))
        self.assertFalse(image_descriptions.has_vision_provider({"api": {}}))
        self.assertFalse(image_descriptions.has_vision_provider(self._workflow()))
        self.assertTrue(image_descriptions.has_vision_provider(self._workflow(vision_model="qwen-vl")))
        self.assertTrue(image_descriptions.has_vision_provider(self._workflow(model="gpt-4o", pictures=True)))
        self.assertFalse(image_descriptions.has_vision_provider(self._workflow(model="gpt-4o", pictures=False)))

        with mock.patch("folder_paths.get_filename_list", return_value=[
            "qwen3vl_32b_h3_ultra_uncensored_heretic_int8_convrot.safetensors",
            "qwen3vl_32b_minimax_h3_int8_convrot.safetensors",
            "qwen3.5_9b_int8_convrot.safetensors",
            "qwen3.5_9b_w4a8_gptq.safetensors",
        ]):
            models = image_descriptions.local_vision_models()
            self.assertEqual(models, ["qwen3.5_9b_w4a8_gptq.safetensors", "qwen3.5_9b_int8_convrot.safetensors"])
            self.assertTrue(image_descriptions.has_local_vision_provider())
            self.assertTrue(image_descriptions.has_continuity_vision(None))

        with mock.patch("folder_paths.get_filename_list", return_value=[
            "qwen3vl_32b_h3_ultra_uncensored_heretic_int8_convrot.safetensors",
        ]):
            self.assertEqual(image_descriptions.local_vision_models(), [])
            self.assertFalse(image_descriptions.has_local_vision_provider())

    def test_describe_continuity_gracefully_skips_without_provider(self):
        with mock.patch.object(image_descriptions, "local_vision_models", return_value=[]):
            result = asyncio.run(image_descriptions.describe_continuity(
                [{"kind": "video_frame", "scope": "full"}], None, self._workflow()
            ))
        self.assertEqual(result, {"facts": "", "conflicting_phrases": []})

    def test_describe_continuity_caches_json_by_sha256_and_unloads_vram(self):
        wf = self._workflow(vision_model="qwen-vl")
        png = _png_bytes((120, 90, 60))
        state = {}
        calls = {"complete": 0, "unload": 0}

        @asynccontextmanager
        async def fake_gpu_turn(candidates, free_vram):
            yield True

        async def fake_complete(url, model, messages, **kwargs):
            calls["complete"] += 1
            return json.dumps({
                "continuity_facts": "Young curly-haired man in grey suit carrying dark suitcase in warm marble lobby.",
                "conflicting_phrases": ["the concert hall is cold steel blue with one white light bar and haze"],
            })

        async def fake_unload(url, model, key):
            calls["unload"] += 1
            return "LM Studio unloaded the model"

        with (
            mock.patch.object(image_descriptions, "local_vision_models", return_value=[]),
            mock.patch.object(image_descriptions, "gpu_turn", side_effect=fake_gpu_turn),
            mock.patch.object(image_descriptions.llm, "complete", side_effect=fake_complete),
            mock.patch.object(story_vram, "unload", side_effect=fake_unload),
            mock.patch.object(story_vram, "on_this_pc", return_value=True),
            mock.patch.object(story_vram, "Comfy", side_effect=ImportError),
            mock.patch.object(story_writer.WRITER_JOBS, "busy", return_value=None),
        ):
            target = "35mm; the concert hall is cold steel blue with one white light bar and haze.\n[Shot 1] Inside elevator."
            first = asyncio.run(image_descriptions.describe_continuity(
                [{"kind": "video_frame", "scope": "full"}], None, wf, state=state,
                extract_fn=lambda s, f: png, target_prompt=target,
            ))
            second = asyncio.run(image_descriptions.describe_continuity(
                [{"kind": "video_frame", "scope": "full"}], None, wf, state=state,
                extract_fn=lambda s, f: png, target_prompt=target,
            ))
            # subject_only uses a separate cache key and strips conflicting_phrases
            third = asyncio.run(image_descriptions.describe_continuity(
                [{"kind": "video_frame", "scope": "subject_only"}], None, wf, state=state,
                extract_fn=lambda s, f: png, target_prompt=target,
            ))

        self.assertIn("curly-haired man", first["facts"])
        self.assertEqual(first["conflicting_phrases"], ["the concert hall is cold steel blue with one white light bar and haze"])
        self.assertEqual(first, second)
        self.assertEqual(calls["complete"], 2)  # full (cached on 2nd) + subject_only
        self.assertEqual(calls["unload"], 0)
        self.assertIsNotNone(story_vram.get_resident())
        self.assertEqual(story_vram.get_resident().model, "qwen-vl")
        self.assertFalse(story_vram.has_active_local_ai())
        self.assertIn("curly-haired man", third["facts"])
        self.assertEqual(third["conflicting_phrases"], [])

    def test_describe_continuity_falls_back_to_local_textgen_v2_and_caches(self):
        wf = self._workflow()  # No H3C_Story vision model configured
        png1 = _png_bytes((120, 90, 60))
        png2 = _png_bytes((80, 70, 50))
        state = {}
        local_calls = []

        def fake_local_vl(model_name, png_list, sys_prompt, user_prompt):
            local_calls.append((model_name, len(png_list), user_prompt))
            return json.dumps({
                "continuity_facts": "Curly-haired man carries black laptop bag in dim warm marble lobby.",
                "conflicting_phrases": ["the concert hall is cold steel blue"],
            })

        imgs = [png1, png2]
        with (
            mock.patch.object(image_descriptions, "local_vision_models", return_value=["qwen3.5_9b_int8_convrot.safetensors"]),
            mock.patch.object(image_descriptions, "_run_local_textgen_vl", side_effect=fake_local_vl),
            mock.patch.object(story_vram, "Comfy", side_effect=ImportError),
            mock.patch.object(story_writer.WRITER_JOBS, "busy", return_value=None),
        ):
            target = "35mm; the concert hall is cold steel blue.\n[Shot 1] Inside elevator."
            out1 = asyncio.run(image_descriptions.describe_continuity(
                [{"kind": "video_frame", "scope": "full"}, {"kind": "video_frame", "scope": "full"}],
                None, wf, state=state,
                extract_fn=lambda s, f: imgs.pop(0) if imgs else png1,
                previous_prompt="Man runs with laptop bag.",
                target_prompt=target,
            ))
            imgs[:] = [png1, png2]
            out2 = asyncio.run(image_descriptions.describe_continuity(
                [{"kind": "video_frame", "scope": "full"}, {"kind": "video_frame", "scope": "full"}],
                None, wf, state=state,
                extract_fn=lambda s, f: imgs.pop(0) if imgs else png1,
                previous_prompt="Man runs with laptop bag.",
                target_prompt=target,
            ))

        self.assertEqual(len(local_calls), 1)
        self.assertEqual(local_calls[0][0], "qwen3.5_9b_int8_convrot.safetensors")
        self.assertEqual(local_calls[0][1], 2)
        self.assertIn("Man runs with laptop bag.", local_calls[0][2])
        self.assertEqual(out1, out2)
        self.assertIn("black laptop bag", out1["facts"])
        self.assertEqual(out1["conflicting_phrases"], ["the concert hall is cold steel blue"])

    def test_describe_continuity_unloads_and_returns_empty_on_error(self):
        wf = self._workflow(vision_model="qwen-vl")
        png = _png_bytes((50, 50, 50))
        unloaded = []

        @asynccontextmanager
        async def fake_gpu_turn(candidates, free_vram):
            yield True

        async def failing_complete(*args, **kwargs):
            raise image_descriptions.llm.ChatError("timeout after load", reached=True)

        async def fake_unload(url, model, key):
            unloaded.append(model)
            return "LM Studio unloaded the model"

        with (
            mock.patch.object(image_descriptions, "local_vision_models", return_value=[]),
            mock.patch.object(image_descriptions, "gpu_turn", side_effect=fake_gpu_turn),
            mock.patch.object(image_descriptions.llm, "complete", side_effect=failing_complete),
            mock.patch.object(story_vram, "unload", side_effect=fake_unload),
            mock.patch.object(story_vram, "on_this_pc", return_value=True),
            mock.patch.object(story_vram, "Comfy", side_effect=ImportError),
            mock.patch.object(story_writer.WRITER_JOBS, "busy", return_value=None),
        ):
            out = asyncio.run(image_descriptions.describe_continuity(
                [{"kind": "video_frame", "scope": "full"}], None, wf, state={}, extract_fn=lambda s, f: png
            ))

        self.assertEqual(out, {"facts": "", "conflicting_phrases": []})
        self.assertEqual(unloaded, [])
        self.assertIsNotNone(story_vram.get_resident())
        self.assertEqual(story_vram.get_resident().model, "qwen-vl")
        self.assertFalse(story_vram.has_active_local_ai())

    def test_run_local_textgen_vl_always_unloads_vram_in_finally(self):
        import comfy.model_management
        import nodes

        png = _png_bytes((110, 95, 80))
        events = []

        class FakeCLIPLoader:
            def load_clip(self, clip_name, type, device):
                events.append(("load", clip_name, type))
                return ("FAKE_CLIP",)

        class FakeTextGenOK:
            @classmethod
            def execute(cls, **kwargs):
                events.append(("exec", kwargs["clip"], len(kwargs["images"])))
                return ('{"continuity_facts": "Man holds dark duffel bag.", "conflicting_phrases": []}', "")

        class FakeTextGenFail:
            @classmethod
            def execute(cls, **kwargs):
                raise RuntimeError("OOM during decode")

        with (
            mock.patch.dict(nodes.NODE_CLASS_MAPPINGS, {"CLIPLoader": FakeCLIPLoader, "TextGenerateV2": FakeTextGenOK}),
            mock.patch.object(comfy.model_management, "unload_all_models", side_effect=lambda: events.append("unload")),
            mock.patch.object(comfy.model_management, "soft_empty_cache", side_effect=lambda: events.append("cache")),
            mock.patch.object(
                comfy.model_management,
                "cleanup_ephemeral_models",
                side_effect=lambda: events.append("ephemeral"),
                create=True,
            ),
        ):
            out = image_descriptions._run_local_textgen_vl(
                "qwen3.5_9b_int8_convrot.safetensors", [png, png], "sys", "user"
            )
        self.assertIn("dark duffel bag", out)
        self.assertEqual(events, [
            ("load", "qwen3.5_9b_int8_convrot.safetensors", "minimax"),
            ("exec", "FAKE_CLIP", 2),
            "unload",
            "cache",
            "ephemeral",
        ])

        events.clear()
        with (
            mock.patch.dict(nodes.NODE_CLASS_MAPPINGS, {"CLIPLoader": FakeCLIPLoader, "TextGenerateV2": FakeTextGenFail}),
            mock.patch.object(comfy.model_management, "unload_all_models", side_effect=lambda: events.append("unload")),
            mock.patch.object(comfy.model_management, "soft_empty_cache", side_effect=lambda: events.append("cache")),
            mock.patch.object(
                comfy.model_management,
                "cleanup_ephemeral_models",
                side_effect=lambda: events.append("ephemeral"),
                create=True,
            ),
        ):
            with self.assertRaises(RuntimeError):
                image_descriptions._run_local_textgen_vl(
                    "qwen3.5_9b_int8_convrot.safetensors", [png], "sys", "user"
                )
        self.assertEqual(events[-3:], ["unload", "cache", "ephemeral"])

    def test_local_vision_and_describe_continuity_log_failures(self):
        import comfy.model_management
        import nodes

        png = _png_bytes((100, 90, 80))
        model_name = "qwen3.5_9b_w4a8_gptq.safetensors"

        class FakeCLIPLoader:
            def load_clip(self, clip_name, type, device):
                return ("FAKE_CLIP",)

        class FakeTextGenOK:
            @classmethod
            def execute(cls, **kwargs):
                return ('{"continuity_facts": "OK.", "conflicting_phrases": []}', "")

        class FakeTextGenOOM:
            @classmethod
            def execute(cls, **kwargs):
                raise RuntimeError("CUDA out of memory")

        # 1. Missing node logs warning naming model and missing node
        with (
            mock.patch.dict(nodes.NODE_CLASS_MAPPINGS, {"CLIPLoader": FakeCLIPLoader}, clear=True),
            self.assertLogs(image_descriptions._log, level="WARNING") as logs,
        ):
            self.assertEqual(image_descriptions._run_local_textgen_vl(model_name, [png], "sys", "user"), "")
        self.assertTrue(any(model_name in msg and "TextGenerateV2" in msg for msg in logs.output))

        # 2. Inference failure + finally cleanup failure both emit logs
        with (
            mock.patch.dict(nodes.NODE_CLASS_MAPPINGS, {"CLIPLoader": FakeCLIPLoader, "TextGenerateV2": FakeTextGenOOM}),
            mock.patch.object(comfy.model_management, "unload_all_models", side_effect=RuntimeError("cleanup boom")),
            mock.patch.object(comfy.model_management, "soft_empty_cache"),
            self.assertLogs(image_descriptions._log, level="WARNING") as logs,
        ):
            with self.assertRaises(RuntimeError):
                image_descriptions._run_local_textgen_vl(model_name, [png], "sys", "user")
        self.assertTrue(any("inference failed" in msg and model_name in msg for msg in logs.output))
        self.assertTrue(any("cleanup failed" in msg and model_name in msg for msg in logs.output))

        # 3. Cleanup failure on otherwise successful inference still logs warning
        with (
            mock.patch.dict(nodes.NODE_CLASS_MAPPINGS, {"CLIPLoader": FakeCLIPLoader, "TextGenerateV2": FakeTextGenOK}),
            mock.patch.object(comfy.model_management, "unload_all_models", side_effect=RuntimeError("cleanup boom")),
            mock.patch.object(comfy.model_management, "soft_empty_cache"),
            self.assertLogs(image_descriptions._log, level="WARNING") as logs,
        ):
            out = image_descriptions._run_local_textgen_vl(model_name, [png], "sys", "user")
        self.assertIn("OK.", out)
        self.assertTrue(any("cleanup failed" in msg and model_name in msg for msg in logs.output))

        # 4. describe_continuity logs local VL fallback exception and releases turn cleanly
        wf = self._workflow()
        with (
            mock.patch.object(image_descriptions, "local_vision_models", return_value=[model_name]),
            mock.patch.object(image_descriptions, "_run_local_textgen_vl", side_effect=RuntimeError("CUDA out of memory")),
            mock.patch.object(story_vram, "Comfy", side_effect=ImportError),
            mock.patch.object(story_writer.WRITER_JOBS, "busy", return_value=None),
            self.assertLogs(image_descriptions._log, level="ERROR") as logs,
        ):
            res = asyncio.run(image_descriptions.describe_continuity(
                [{"kind": "video_frame", "scope": "full"}], None, wf, state={}, extract_fn=lambda s, f: png
            ))
        self.assertEqual(res, {"facts": "", "conflicting_phrases": []})
        self.assertTrue(any("fallback failed" in msg and model_name in msg for msg in logs.output))

        # 5. describe_continuity logs unexpected outer exception instead of silently swallowing it
        def exploding_extract(src, folder):
            raise RuntimeError("frame decode boom")

        with (
            mock.patch.object(image_descriptions, "local_vision_models", return_value=[model_name]),
            self.assertLogs(image_descriptions._log, level="ERROR") as logs,
        ):
            res = asyncio.run(image_descriptions.describe_continuity(
                [{"kind": "video_frame", "scope": "full"}], None, wf, state={}, extract_fn=exploding_extract
            ))
        self.assertEqual(res, {"facts": "", "conflicting_phrases": []})
        self.assertTrue(any("Unexpected error" in msg for msg in logs.output))

    def test_run_local_textgen_vl_interrupt_and_ownership_loss_guards(self):
        import comfy.model_management
        import nodes

        png = _png_bytes((110, 95, 80))
        model_name = "qwen3.5_9b_int8_convrot.safetensors"
        events = []

        class _FakePatcher:
            def detach(self):
                events.append("patcher_detach")

        class _FakeClip:
            def __init__(self):
                self.patcher = _FakePatcher()

        class FakeCLIPLoader:
            def load_clip(self, clip_name, type, device):
                events.append(("load", clip_name))
                return (_FakeClip(),)

        class FakeTextGen:
            @classmethod
            def execute(cls, **kwargs):
                events.append(("exec",))
                return ('{"continuity_facts": "Fact.", "conflicting_phrases": []}', "")

        # 1. Interrupted before CLIPLoader -> exits early without loading, inference, or global unload
        pre_interrupted = story_vram.Turn()
        pre_interrupted.owns_gpu.set()
        pre_interrupted.interrupted.set()
        with (
            mock.patch.dict(nodes.NODE_CLASS_MAPPINGS, {"CLIPLoader": FakeCLIPLoader, "TextGenerateV2": FakeTextGen}),
            mock.patch.object(comfy.model_management, "unload_all_models", side_effect=lambda: events.append("unload")),
            mock.patch.object(comfy.model_management, "soft_empty_cache", side_effect=lambda: events.append("cache")),
        ):
            out = image_descriptions._run_local_textgen_vl(model_name, [png], "sys", "user", turn=pre_interrupted)
        self.assertEqual(out, "")
        self.assertEqual(events, [])

        # 2. Interrupted during CLIPLoader while turn still owns GPU -> skips TextGenerateV2, still unloads cleanly
        mid_load_turn = story_vram.Turn()
        mid_load_turn.owns_gpu.set()

        class InterruptingCLIPLoader:
            def load_clip(self, clip_name, type, device):
                events.append(("load", clip_name))
                mid_load_turn.interrupted.set()
                return (_FakeClip(),)

        with (
            mock.patch.dict(nodes.NODE_CLASS_MAPPINGS, {"CLIPLoader": InterruptingCLIPLoader, "TextGenerateV2": FakeTextGen}),
            mock.patch.object(comfy.model_management, "unload_all_models", side_effect=lambda: events.append("unload")),
            mock.patch.object(comfy.model_management, "soft_empty_cache", side_effect=lambda: events.append("cache")),
            mock.patch.object(comfy.model_management, "cleanup_ephemeral_models", side_effect=lambda: events.append("ephemeral"), create=True),
        ):
            out = image_descriptions._run_local_textgen_vl(model_name, [png], "sys", "user", turn=mid_load_turn)
        self.assertEqual(out, "")
        self.assertEqual(events, [("load", model_name), "unload", "cache", "ephemeral"])

        # 3. Ownership lost during TextGenerateV2 -> skips global unload, releases only local clip patcher
        events.clear()
        lost_owner_turn = story_vram.Turn()
        lost_owner_turn.owns_gpu.set()

        class OwnershipLosingTextGen:
            @classmethod
            def execute(cls, **kwargs):
                events.append(("exec",))
                lost_owner_turn.interrupted.set()
                lost_owner_turn.owns_gpu.clear()
                return ('{"continuity_facts": "Late.", "conflicting_phrases": []}', "")

        with (
            mock.patch.dict(nodes.NODE_CLASS_MAPPINGS, {"CLIPLoader": FakeCLIPLoader, "TextGenerateV2": OwnershipLosingTextGen}),
            mock.patch.object(comfy.model_management, "unload_all_models", side_effect=lambda: events.append("unload")),
            mock.patch.object(comfy.model_management, "soft_empty_cache", side_effect=lambda: events.append("cache")),
            mock.patch.object(comfy.model_management, "cleanup_ephemeral_models", side_effect=lambda: events.append("ephemeral"), create=True),
            self.assertLogs(image_descriptions._log, level="WARNING") as logs,
        ):
            out = image_descriptions._run_local_textgen_vl(model_name, [png], "sys", "user", turn=lost_owner_turn)
        self.assertIn("Late.", out)
        self.assertEqual(events, [("load", model_name), ("exec",), "patcher_detach"])
        self.assertTrue(any("lost GPU ownership" in msg for msg in logs.output))

    def test_providers_and_describe_continuity_respect_field_assist_lock(self):
        linked_body = {
            "story": "2",
            "prompt": {
                "2": {
                    "class_type": "H3C_Story",
                    "inputs": {
                        "base_url": ["3", 0],
                        "model": "qwen-vl",
                        "free_vram": True,
                    },
                },
                "3": {
                    "class_type": "SomeDynamicStringNode",
                    "inputs": {},
                },
            },
        }

        async def fake_resolve(comfy, prompt, links):
            return {"base_url": "http://127.0.0.1:1234/v1"}

        class _IdleComfy:
            def busy(self):
                return False

        async def run_providers_check():
            with (
                mock.patch.object(story_vram, "Comfy", return_value=_IdleComfy()),
                mock.patch.object(story_inputs, "resolve", side_effect=fake_resolve) as resolve_mock,
            ):
                # Real WRITER_JOBS.busy() refuses while FIELD_ASSIST_LOCK is held
                async with field_assist.FIELD_ASSIST_LOCK:
                    with self.assertRaises(ValueError) as ctx:
                        await image_descriptions.providers(linked_body)
                    self.assertEqual(str(ctx.exception), field_assist.BUSY_MESSAGE)
                    resolve_mock.assert_not_called()

                    # Even when WRITER_JOBS.busy is mocked to None, FIELD_ASSIST_LOCK still blocks providers()
                    with mock.patch.object(story_writer.WRITER_JOBS, "busy", return_value=None):
                        with self.assertRaises(ValueError) as ctx2:
                            await image_descriptions.providers(linked_body)
                        self.assertEqual(str(ctx2.exception), field_assist.BUSY_MESSAGE)
                        resolve_mock.assert_not_called()

                # After releasing FIELD_ASSIST_LOCK, providers() resolves normally
                settings, notes = await image_descriptions.providers(linked_body)
                self.assertEqual(settings["base_url"], "http://127.0.0.1:1234/v1")
                self.assertEqual(notes, [])
                resolve_mock.assert_called_once()

        asyncio.run(run_providers_check())

        wf = self._workflow(vision_model="qwen-vl")
        png = _png_bytes((120, 90, 60))
        calls = {"complete": 0}

        @asynccontextmanager
        async def fake_gpu_turn(candidates, free_vram):
            yield True

        async def fake_complete(url, model, messages, **kwargs):
            calls["complete"] += 1
            return json.dumps({
                "continuity_facts": "Woman in olive coat holds brass lantern.",
                "conflicting_phrases": [],
            })

        async def run_continuity_check():
            with (
                mock.patch.object(image_descriptions, "local_vision_models", return_value=[]),
                mock.patch.object(image_descriptions, "gpu_turn", side_effect=fake_gpu_turn),
                mock.patch.object(image_descriptions.llm, "complete", side_effect=fake_complete),
                mock.patch.object(story_vram, "on_this_pc", return_value=False),
                mock.patch.object(story_vram, "Comfy", side_effect=ImportError),
            ):
                async with field_assist.FIELD_ASSIST_LOCK:
                    res_real = await image_descriptions.describe_continuity(
                        [{"kind": "video_frame", "scope": "full"}], None, wf, state={}, extract_fn=lambda s, f: png
                    )
                    self.assertEqual(res_real, {"facts": "", "conflicting_phrases": []})

                    # Even when WRITER_JOBS.busy is mocked to None, FIELD_ASSIST_LOCK still skips generation
                    with mock.patch.object(story_writer.WRITER_JOBS, "busy", return_value=None):
                        res_mocked = await image_descriptions.describe_continuity(
                            [{"kind": "video_frame", "scope": "full"}], None, wf, state={}, extract_fn=lambda s, f: png
                        )
                    self.assertEqual(res_mocked, {"facts": "", "conflicting_phrases": []})
                    self.assertEqual(calls["complete"], 0)

                # Once FIELD_ASSIST_LOCK is released, vision continuity generation resumes
                res_after = await image_descriptions.describe_continuity(
                    [{"kind": "video_frame", "scope": "full"}], None, wf, state={}, extract_fn=lambda s, f: png
                )
                self.assertIn("brass lantern", res_after["facts"])
                self.assertEqual(calls["complete"], 1)

        asyncio.run(run_continuity_check())


if __name__ == "__main__":
    unittest.main()
