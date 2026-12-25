"""Unit tests for continuation scene-memory scoping, people-pop prevention in with_note, and cut ref caps."""
import json
import unittest

from h3_continuity import scene_maps, timeline as rules, visual_memory

from .helpers import box, clip, cue, document, parse


class ContinuationSceneMemoryScopingTest(unittest.TestCase):
    def test_continue_clip_feeds_outgoing_state_first_then_environment_anchor(self):
        tl = parse([
            box("b1", 39, prompt="Alice and Bob stand in doorway.", cut=True, new_scene=True, memory="off"),
            box("b2", 51, prompt="Bob exits down the corridor; camera orbits Alice.", cut=False, memory="scene"),
            box("b3", 68, prompt="Camera continues orbiting Alice alone.", cut=False, memory="scene"),
        ])
        # Clip 2 continues Clip 1: outgoing tail of Clip 1 (frame 34) first, scene anchor (0, 0) second.
        self.assertEqual(
            rules.memory_sources(tl, 1),
            [
                (0, 34, "outgoing state of the current scene"),
                (0, 0, "scene environment and lighting anchor"),
            ],
        )
        # Clip 3 continues Clip 2: outgoing tail of Clip 2 (played=51 -> frame 46) first, scene anchor (0, 0) second!
        self.assertEqual(
            rules.memory_sources(tl, 2),
            [
                (1, 46, "outgoing state of the current scene"),
                (0, 0, "scene environment and lighting anchor"),
            ],
        )

    def test_short_5f_first_clip_deduplicates_identical_outgoing_and_anchor_window(self):
        tl = parse([
            box("b1", 5, exact=True, prompt="Brief flash.", cut=True, new_scene=True, memory="off"),
            box("b2", 34, prompt="Continue motion.", cut=False, memory="scene"),
        ])
        self.assertEqual(
            rules.memory_sources(tl, 1),
            [(0, 0, "outgoing state of the current scene")],
        )

    def test_continuation_with_note_prevents_people_reintroduction_and_camera_reset(self):
        prompt = (
            "subject_definitions:\n"
            "<Subject 1> is Alice in a dark coat.\n\n"
            "detailed_description:\n"
            "[Shot 1] Tracking medium shot continuing the orbit around <Subject 1>.\n\n"
            "overall_soundscape:\nRoom tone."
        )
        records = [
            {"index": 2, "box": "b2", "frame": 51, "label": "outgoing state of the current scene"},
            {"index": 1, "box": "b1", "frame": 0, "label": "scene environment and lighting anchor"},
        ]
        noted = visual_memory.with_note(prompt, records, first_video=1)
        self.assertIn("<Video 1> is an earlier moment of this film (outgoing state of the current scene).", noted)
        self.assertIn("<Video 2> is an earlier moment of this film (scene environment and lighting anchor).", noted)
        self.assertIn("preserve the environment, lighting and color palette", noted)
        self.assertIn("without re-introducing exited people or resetting the outgoing camera framing", noted)
        self.assertNotIn("The target video keeps the people", noted)
        # Inserted cleanly at end of subject_definitions before detailed_description
        self.assertLess(noted.index("<Video 1>"), noted.index("detailed_description:"))

    def test_box_prompt_passes_continuation_scoping_even_for_selected_or_cast_continuations(self):
        tl = parse([
            box("b1", 39, prompt="[Shot 1] Wide hall with crowd.", cut=True, new_scene=True, memory="off"),
            box("b2", 34, prompt="[Shot 1] Empty alcove continuation.", cut=False, memory="selected",
                memories=[{"box": "b1", "frame": 0, "label": "hallway lighting"}]),
        ])
        plan = rules.plan_box(tl, 1, 39, True, 512, 512, 512, [], [])
        recs = [{"index": 1, "box": "b1", "frame": 0, "label": "hallway lighting"}]
        compiled = visual_memory.box_prompt(tl, 1, 39, plan, recs)
        self.assertIn("without re-introducing exited people or resetting the outgoing camera framing", compiled)
        self.assertNotIn("The target video keeps the people", compiled)


class SameSceneCutContinuityNoteAndCapTest(unittest.TestCase):
    def test_dialogue_same_scene_cut_keeps_spatial_layout_continuity_and_caps_selected_to_3(self):
        tl = parse([
            box("b1", 39, prompt="Shot 1.", cut=True, new_scene=True, memory="off"),
            box("b2", 56, prompt="Shot 2.", cut=True, new_scene=False, memory="off"),
            box("b3", 73, prompt="Shot 3.", cut=True, new_scene=False, memory="off"),
            box("b4", 90, prompt="Shot 4.", cut=True, new_scene=False, memory="off"),
            box("b5", 107, prompt="[Shot 1] Reverse angle; Mara says: <d>Stay right there.</d>",
                cut=True, new_scene=False, memory="selected",
                memories=[
                    {"box": "b1", "frame": 0, "label": "Mara coat"},
                    {"box": "b2", "frame": 17, "label": "desk lamp"},
                    {"box": "b3", "frame": 34, "label": "doorway"},
                ]),
        ])
        sources = rules.memory_sources(tl, 4)
        self.assertEqual(len(sources), 3)
        self.assertEqual(sources[-1], (3, 85, "the moment before this cut"))

        plan = rules.plan_box(tl, 4, 39, True, 512, 512, 512, [], [])
        recs = [
            {"index": src + 1, "box": tl.boxes[src].id, "frame": frame, "label": label}
            for src, frame, label in sources
        ]
        compiled = visual_memory.box_prompt(tl, 4, 39, plan, recs)
        self.assertIn("<Video 1>", compiled)
        self.assertIn("<Video 2>", compiled)
        self.assertIn("<Video 3> is an earlier moment of this film (the moment before this cut).", compiled)
        self.assertNotIn("<Video 4>", compiled)
        self.assertIn("room layout, spatial relationships", compiled)
        self.assertIn("without introducing unscheduled people", compiled)
        self.assertIn("Do not retain the reference camera or composition", compiled)

    def test_silent_same_scene_cut_with_3_selected_memories_never_overflows_3_videos(self):
        tl = parse([
            box("b1", 39, prompt="Shot 1.", cut=True, new_scene=True, memory="off"),
            box("b2", 56, prompt="Shot 2.", cut=True, new_scene=False, memory="off"),
            box("b3", 73, prompt="Shot 3.", cut=True, new_scene=False, memory="off"),
            box("b4", 90, prompt="Shot 4.", cut=True, new_scene=False, memory="off"),
            box("b5", 107, prompt="Silent reaction cut.", cut=True, new_scene=False, memory="selected",
                memories=[
                    {"box": "b1", "frame": 0, "label": "m1"},
                    {"box": "b2", "frame": 17, "label": "m2"},
                    {"box": "b3", "frame": 34, "label": "m3"},
                ]),
        ])
        sources = rules.memory_sources(tl, 4)
        self.assertEqual(len(sources), 3)
        self.assertEqual(sources[0], (3, 0, "the previous shot before this cut"))

    def test_scene_memory_dialogue_cut_prefers_frustum_matched_angle_when_scene_map_active(self):
        cam_north = {"x": 0.50, "y": 0.85, "tx": 0.50, "ty": 0.25}
        cam_south = {"x": 0.50, "y": 0.15, "tx": 0.50, "ty": 0.75}
        raw = document(
            [
                box("s1", 39, prompt="Establishing North wall.", cut=True, new_scene=True, memory="off",
                    scene_map={
                        "on": True,
                        "picture": {"type": "input", "subfolder": "maps", "filename": "room.png"},
                        "width": 1600,
                        "height": 1000,
                        "markers": [{"id": "m1", "label": "Hero"}],
                        "opening": {"camera": cam_north, "markers": {"m1": [0.5, 0.5]}},
                    }),
                box("s2", 56, prompt="Reverse South wall.", cut=True, new_scene=False, memory="scene",
                    scene_map={"on": True, "opening": {"camera": cam_south}}),
                box("s3", 73, prompt="North wall line: <d>Who is there?</d>", cut=True, new_scene=False, memory="scene",
                    scene_map={"on": True, "opening": {"camera": cam_north}}),
                box("s4", 90, prompt="South wall reply: <d>It's me.</d>", cut=True, new_scene=False, memory="scene",
                    scene_map={"on": True, "opening": {"camera": cam_south}}),
            ],
            requires=[scene_maps.FEATURE],
        )
        tl = rules.parse(json.dumps(raw))
        # s4 faces South (matching s2 at index 1, near_end=51) while s1 (index 0) and s3 (index 2) face North!
        sources = rules.memory_sources(tl, 3)
        self.assertEqual(
            sources,
            [
                (1, 51, "matching camera angle in the current scene"),
                (2, 68, "the moment before this cut"),
            ],
        )


if __name__ == "__main__":
    unittest.main()
