"""Unit tests for Cast memory recency, same-scene cut <=3 ref budget, and scene-map frustum ranking."""
import json
import unittest

from h3_continuity import cast_memory, scene_maps, timeline as rules

from .helpers import box, clip, cue, document, parse


def _bible(*, look_from=None):
    looks = [{"from": look_from, "description": "Alice in evening gown."}] if look_from else []
    return {
        "entities": [
            {
                "id": "e1",
                "kind": "character",
                "name": "Alice",
                "pictures": [],
                "description": "Alice in trench coat.",
                "looks": looks,
            },
            {
                "id": "e2",
                "kind": "character",
                "name": "Bob",
                "pictures": [],
                "description": "Bob in leather jacket.",
                "looks": [],
            },
            {
                "id": "e3",
                "kind": "character",
                "name": "Clara",
                "pictures": [],
                "description": "Clara in green sweater.",
                "looks": [],
            },
            {
                "id": "e4",
                "kind": "character",
                "name": "Dan",
                "pictures": ["image17"],
                "description": "Dan in suit.",
                "looks": [],
            },
            {
                "id": "e5",
                "kind": "place",
                "name": "Dining Room",
                "pictures": [],
                "description": "Warm oak dining room.",
                "looks": [],
            },
            {
                "id": "e6",
                "kind": "place",
                "name": "Balcony",
                "pictures": [],
                "description": "Rainy stone balcony.",
                "looks": [],
            },
        ]
    }


class CastMemoryRecencyTest(unittest.TestCase):
    def test_unpinned_character_pulls_most_recent_clip_in_active_look(self):
        tl = parse(
            [
                box("b1", 39, prompt="Alice enters empty room.", cut=True, new_scene=True,
                    schedule={"entities": ["e1"], "place": "e5"}, cast={"<Subject 1>": "e1"}),
                box("b2", 51, prompt="Alice picks up lantern.", cut=False,
                    schedule={"entities": ["e1"], "place": "e5"}, cast={"<Subject 1>": "e1"}),
                box("b3", 73, prompt="Bob waits on balcony.", cut=True, new_scene=True,
                    schedule={"entities": ["e2"], "place": "e6"}, cast={"<Subject 1>": "e2"}),
                box("b4_target", 51, prompt="Alice joins Bob on balcony.", cut=False, memory="cast",
                    schedule={"entities": ["e1", "e2"], "place": "e6"},
                    cast={"<Subject 1>": "e1", "<Subject 2>": "e2"}),
            ],
            bible=_bible(),
        )
        # Alice appeared in b1 (0, near_end=34) and b2 (1, played=51 -> near_end=46); recency must choose b2 (1, 46)!
        # Bob appeared in b3 (2, played=73 -> near_end=68).
        wins = cast_memory.windows(tl, 3)
        self.assertEqual(
            wins,
            [
                (1, 46, "showing <Subject 1>"),
                (2, 68, "showing <Subject 2>"),
            ],
        )

    def test_look_change_drops_older_clips_and_uses_most_recent_in_new_look(self):
        tl = parse(
            [
                box("b1", 39, prompt="Alice in trench coat.", cut=True, new_scene=True,
                    schedule={"entities": ["e1"], "place": "e5"}),
                box("b_gown_start", 56, prompt="Alice in evening gown arrival.", cut=True, new_scene=True,
                    schedule={"entities": ["e1"], "place": "e5"}),
                box("b_gown_toast", 85, prompt="Alice in evening gown toast.", cut=False,
                    schedule={"entities": ["e1"], "place": "e5"}),
                box("b_out", 56, prompt="Alice steps out.", cut=True, new_scene=True, memory="cast",
                    schedule={"entities": ["e1"], "place": "e6"}, cast={"<Subject 1>": "e1"}),
            ],
            bible=_bible(look_from="b_gown_start"),
        )
        # New look started at index 1; index 2 (played=85 -> near_end=80) is most recent in active look.
        self.assertEqual(cast_memory.windows(tl, 3), [(2, 80, "showing <Subject 1>")])

    def test_explicit_pin_in_active_look_wins_over_unpinned_recency(self):
        bible = _bible()
        bible["entities"][0]["pins"] = [{"box": "b1", "frame": 15}]
        tl = parse(
            [
                box("b1", 39, prompt="Hero close-up.", cut=True, new_scene=True,
                    schedule={"entities": ["e1"], "place": "e5"}),
                box("b2", 56, prompt="Wide back view.", cut=False,
                    schedule={"entities": ["e1"], "place": "e5"}),
                box("b3", 56, prompt="Balcony.", cut=True, new_scene=True, memory="cast",
                    schedule={"entities": ["e1"], "place": "e6"}, cast={"<Subject 1>": "e1"}),
            ],
            bible=bible,
        )
        self.assertEqual(cast_memory.windows(tl, 2), [(0, 15, "showing <Subject 1>")])


class SameSceneCutBudgetAndReservationTest(unittest.TestCase):
    def test_three_speaking_characters_on_same_scene_cut_never_overflow_3_and_preserve_pre_cut_moment(self):
        # 3 unpictured characters appeared in b1, b2, b3; b4 is a reaction shot right before b5 (speaking cut).
        tl = parse(
            [
                box("b1", 39, prompt="Alice speaks.", cut=True, new_scene=True,
                    schedule={"entities": ["e1"], "place": "e5"}),
                box("b2", 56, prompt="Bob enters.", cut=True, new_scene=False,
                    schedule={"entities": ["e2"], "place": "e5"}),
                box("b3", 73, prompt="Clara enters.", cut=True, new_scene=False,
                    schedule={"entities": ["e3"], "place": "e5"}),
                box("b4", 90, prompt="Table wide.", cut=True, new_scene=False,
                    schedule={"entities": [], "place": "e5"}),
                box("b5", 107, prompt="Alice says: <d>Everyone sit down.</d>", cut=True, new_scene=False,
                    memory="cast",
                    schedule={"entities": ["e1", "e2", "e3"], "place": "e5"},
                    cast={"<Subject 1>": "e1", "<Subject 2>": "e2", "<Subject 3>": "e3"}),
            ],
            bible=_bible(),
        )
        wins = cast_memory.windows(tl, 4)
        sources = rules.memory_sources(tl, 4)
        self.assertLessEqual(len(wins), cast_memory.MAX_WINDOWS)
        self.assertEqual(len(sources), 3)
        self.assertEqual(sources[-1], (3, 85, "the moment before this cut"))
        self.assertEqual(sources[0], (0, 34, "showing <Subject 1>"))
        self.assertEqual(sources[1], (1, 51, "showing <Subject 2>"))

    def test_same_scene_cut_without_place_still_preserves_moment_before_cut(self):
        tl = parse(
            [
                box("b1", 39, prompt="Alice.", cut=True, new_scene=True,
                    schedule={"entities": ["e1"], "place": None}),
                box("b2", 56, prompt="Bob.", cut=True, new_scene=False,
                    schedule={"entities": ["e2"], "place": None}),
                box("b3", 73, prompt="Clara.", cut=True, new_scene=False,
                    schedule={"entities": ["e3"], "place": None}),
                box("b4", 90, prompt="Beat before line.", cut=True, new_scene=False,
                    schedule={"entities": [], "place": None}),
                box("b5", 107, prompt="Bob says: <d>Wait.</d>", cut=True, new_scene=False, memory="cast",
                    schedule={"entities": ["e1", "e2", "e3"], "place": None}),
            ],
            bible=_bible(),
        )
        sources = rules.memory_sources(tl, 4)
        self.assertEqual(len(sources), 3)
        self.assertIn((3, 85, "the moment before this cut"), sources)

    def test_pictured_character_is_skipped_freeing_slot_for_remaining_cast_and_cut_tail(self):
        tl = parse(
            [
                box("b1", 39, prompt="Alice.", cut=True, new_scene=True,
                    schedule={"entities": ["e1"], "place": "e5"}),
                box("b2", 56, prompt="Bob.", cut=True, new_scene=False,
                    schedule={"entities": ["e2"], "place": "e5"}),
                box("b3", 73, prompt="Dan in @image17.", cut=True, new_scene=False,
                    schedule={"entities": ["e4"], "place": "e5"}),
                box("b4", 90, prompt="Alice, Bob and Dan (@image17) say: <d>Agreed.</d>",
                    cut=True, new_scene=False, memory="cast",
                    schedule={"entities": ["e1", "e2", "e4"], "place": "e5"},
                    cast={"<Subject 1>": "e1", "<Subject 2>": "e2", "<Subject 3>": "e4"}),
            ],
            bible=_bible(),
            pictures=[{"slot": "image17", "file": {"type": "input", "filename": "dan.png"}}],
        )
        sources = rules.memory_sources(tl, 3)
        self.assertEqual(
            sources,
            [
                (0, 34, "showing <Subject 1>"),
                (1, 51, "showing <Subject 2>"),
                (2, 68, "showing Dining Room"),
            ],
        )

    def test_external_video_slot_reduces_memory_budget_within_3_total_videos(self):
        tl = parse(
            [
                box("b1", 39, prompt="Alice.", cut=True, new_scene=True,
                    schedule={"entities": ["e1"], "place": "e5"}),
                box("b2", 56, prompt="Bob.", cut=True, new_scene=False,
                    schedule={"entities": ["e2"], "place": "e5"}),
                box("b3", 73, prompt="Clara.", cut=True, new_scene=False,
                    schedule={"entities": ["e3"], "place": "e5"}),
                box("b4", 90, prompt="Empty beat before cut.", cut=True, new_scene=False,
                    schedule={"entities": [], "place": "e5"}),
                box("b5", 107, prompt="Motion study @video1; Alice says: <d>Look.</d>",
                    cut=True, new_scene=False, memory="cast",
                    schedule={"entities": ["e1", "e2", "e3"], "place": "e5"},
                    cast={"<Subject 1>": "e1", "<Subject 2>": "e2", "<Subject 3>": "e3"}),
            ],
            bible=_bible(),
        )
        # @video1 uses 1 of H3's 3 video slots -> at most 2 memory windows, preserving pre-cut tail (box 3, frame 85).
        sources = rules.memory_sources(tl, 4)
        self.assertEqual(
            sources,
            [
                (0, 34, "showing <Subject 1>"),
                (3, 85, "the moment before this cut"),
            ],
        )


class FrustumMatchedCastSelectionTest(unittest.TestCase):
    def _map_spec(self, cam, *, root=False):
        base = {
            "on": True,
            "opening": {"camera": cam, "markers": {"m1": [0.35, 0.5], "m2": [0.65, 0.5]} if root else {}},
        }
        if root:
            base.update(
                picture={"type": "input", "subfolder": "maps", "filename": "dining.png"},
                width=2000,
                height=1000,
                markers=[
                    {"id": "m1", "label": "Alice", "entity": "e1"},
                    {"id": "m2", "label": "Bob", "entity": "e2"},
                ],
            )
        return base

    def test_shot_reverse_shot_prefers_matching_camera_frustum_over_opposite_180_wall(self):
        # Angle A looks East (from x=0.15 -> tx=0.70); Angle B looks West (from x=0.85 -> tx=0.30).
        cam_a = {"x": 0.15, "y": 0.50, "tx": 0.70, "ty": 0.50}
        cam_b = {"x": 0.85, "y": 0.50, "tx": 0.30, "ty": 0.50}
        cam_b_close = {"x": 0.80, "y": 0.52, "tx": 0.32, "ty": 0.50}

        raw = document(
            [
                box("a1", 39, prompt="Angle A on Bob.", cut=True, new_scene=True,
                    schedule={"entities": ["e2"], "place": "e5"},
                    scene_map=self._map_spec(cam_a, root=True)),
                box("b1", 56, prompt="Reverse Angle B on Alice.", cut=True, new_scene=False,
                    schedule={"entities": ["e1"], "place": "e5"},
                    scene_map=self._map_spec(cam_b)),
                box("a2", 73, prompt="Angle A on Bob speaking: <d>Tell me.</d>", cut=True, new_scene=False,
                    schedule={"entities": ["e1", "e2"], "place": "e5"},
                    scene_map=self._map_spec(cam_a)),
                box("b2", 90, prompt="Reverse Angle B on Alice replying: <d>I saw it.</d>",
                    cut=True, new_scene=False, memory="cast",
                    schedule={"entities": ["e1"], "place": "e5"},
                    cast={"<Subject 1>": "e1"},
                    scene_map=self._map_spec(cam_b_close)),
            ],
            bible=_bible(),
            requires=[scene_maps.FEATURE],
        )
        tl = rules.parse(json.dumps(raw))
        # Even though c1 was scheduled in both b1 (index 1) and a2 (index 2), a2's camera faces the opposite wall
        # (frustum similarity == 0.0) while b1's camera matches b2's reverse angle!
        # Meanwhile a2's pre-cut tail (2, 68) is STILL preserved via "the moment before this cut"!
        sources = rules.memory_sources(tl, 3)
        self.assertEqual(
            sources,
            [
                (1, 51, "showing <Subject 1>"),
                (2, 68, "the moment before this cut"),
            ],
        )


if __name__ == "__main__":
    unittest.main()
