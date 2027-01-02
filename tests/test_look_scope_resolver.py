"""Pure-stdlib unit tests for shared track-scoped look, picture, window, and pin resolution."""

from __future__ import annotations

import unittest

from h3_continuity import _look_scope as resolver, continuity_preflight


class LookScopeResolverTest(unittest.TestCase):
    def test_flat_timeline_preserves_legacy_index_ordering(self):
        ids = ["b1", "b2", "b3", "b4"]
        pos = {bid: i for i, bid in enumerate(ids)}
        ent = {
            "id": "e1",
            "pictures": ["image1"],
            "looks": [
                {"from": "b2", "description": "Coat", "pictures": ["image2"]},
                {"from": "b4", "description": "Hat", "pictures": []},
            ],
            "pins": [
                {"box": "b1", "frame": 5},
                {"box": "b2", "frame": 8},
                {"box": "b3", "frame": 12},
            ],
        }

        self.assertEqual(resolver.active_look_info(ent, ids, 0, position=pos), (0, None, None))
        self.assertIsNone(resolver.active_look_start(ent, ids, 0, position=pos))
        self.assertEqual(resolver.look_at(ent, ids, 1, position=pos), 1)
        self.assertEqual(resolver.active_look_start(ent, ids, 2, position=pos), 1)
        self.assertEqual(resolver.pictures_at(ent, ids, 0, position=pos), ["image1"])
        self.assertEqual(resolver.pictures_at(ent, ids, 3, position=pos), ["image2"])

        # Pins for b4 (index 3) where look 2 starts at b4 (index 3): no earlier pin in look window [3, 3)
        self.assertEqual(
            resolver.valid_entity_pins(ent, ids, 3, position=pos, played_frames_fn=lambda _i: 56),
            [],
        )
        # Pins for b3 (index 2) where look 1 starts at b2 (index 1): only b2 is in [1, 2)
        self.assertEqual(
            resolver.valid_entity_pins(ent, ids, 2, position=pos, played_frames_fn=lambda _i: 56),
            [(1, 1, 1, 8)],
        )

    def test_multi_track_late_v2_at_index_zero_does_not_drop_earlier_v1_appearances(self):
        # boxes[0] is on V2 at start=500; V1 clips are at indices 1, 2, 3 with starts 0, 56, 112.
        ids = ["v2_late", "v1_a", "v1_b", "v1_c"]
        pos = {bid: i for i, bid in enumerate(ids)}
        scope = {
            "track": ["v2", "v1", "v1", "v1"],
            "start": [500, 0, 56, 112],
        }
        ent = {
            "id": "e1",
            "pictures": ["image1"],
            "looks": [],
            "pins": [{"box": "v2_late", "frame": 4}, {"box": "v1_a", "frame": 10}],
        }

        # No active look -> look_start is None (NOT 0!)
        self.assertEqual(resolver.active_look_info(ent, ids, 3, position=pos, scope=scope), (0, None, None))
        # Earlier V1 clips remain inside look window even though boxes[0] has start=500.
        self.assertTrue(resolver.in_look_window(1, 3, None, scope=scope))
        self.assertTrue(resolver.in_look_window(2, 3, None, scope=scope))
        # V2 clip is excluded from V1 window.
        self.assertFalse(resolver.in_look_window(0, 3, None, scope=scope))
        # Negative indices are rejected on both flat and multi-track timelines.
        self.assertFalse(resolver.in_look_window(-1, 2, None))
        self.assertFalse(resolver.in_look_window(0, -1, None))
        self.assertFalse(resolver.in_look_window(-1, 3, None, scope=scope))
        self.assertFalse(resolver.in_look_window(1, -1, None, scope=scope))
        # Only V1 pin survives; V2 pin is ignored.
        self.assertEqual(
            resolver.valid_entity_pins(ent, ids, 3, position=pos, scope=scope, played_frames_fn=lambda _i: 56),
            [(0, 1, 1, 10)],
        )

    def test_multi_track_out_of_order_boxes_isolate_looks_pictures_and_rank_pins_chronologically(self):
        # Out-of-order boxes[]:
        #   0: v1_late   (v1, start=200)
        #   1: v2_mid    (v2, start=100)
        #   2: v1_mid    (v1, start=100)
        #   3: v1_early  (v1, start=0)
        #   4: v1_target (v1, start=300)
        ids = ["v1_late", "v2_mid", "v1_mid", "v1_early", "v1_target"]
        pos = {bid: i for i, bid in enumerate(ids)}
        scope = {
            "track": ["v1", "v2", "v1", "v1", "v1"],
            "start": [200, 100, 100, 0, 300],
        }
        ent = {
            "id": "e1",
            "pictures": ["image1"],
            "looks": [
                {"from": "v2_mid", "description": "V2 look", "pictures": ["image9"]},
                {"from": "v1_late", "description": "V1 late look", "pictures": ["image3"]},
                {"from": "v1_mid", "description": "V1 mid look", "pictures": ["image2"]},
            ],
            "pins": [
                {"box": "v2_mid", "frame": 20},
                {"box": "v1_late", "frame": 5},
                {"box": "v1_mid", "frame": 15},
                {"box": "v1_early", "frame": 25},
            ],
        }

        # At v1_mid (start=100): V2 look is ignored, V1 late look (start=200) is future -> look 3 (v1_mid) is active.
        self.assertEqual(resolver.look_at(ent, ids, 2, position=pos, scope=scope), 3)
        self.assertEqual(resolver.active_look_start(ent, ids, 2, position=pos, scope=scope), 2)
        self.assertEqual(resolver.pictures_at(ent, ids, 2, position=pos, scope=scope), ["image2"])

        # At v1_early (start=0): no V1 look at or before 0 -> look 0, base pictures.
        self.assertEqual(resolver.look_at(ent, ids, 3, position=pos, scope=scope), 0)
        self.assertIsNone(resolver.active_look_start(ent, ids, 3, position=pos, scope=scope))
        self.assertEqual(resolver.pictures_at(ent, ids, 3, position=pos, scope=scope), ["image1"])

        # At v1_target (start=300): look 2 (v1_late, start=200) is active; only v1_late pin falls in [200, 300).
        self.assertEqual(resolver.look_at(ent, ids, 4, position=pos, scope=scope), 2)
        self.assertEqual(resolver.active_look_start(ent, ids, 4, position=pos, scope=scope), 0)
        self.assertEqual(
            resolver.valid_entity_pins(ent, ids, 4, position=pos, scope=scope, played_frames_fn=lambda _i: 56),
            [(200, 0, 1, 5)],
        )

        # With no looks active at v1_target, all earlier V1 pins are ranked chronologically by (start, index, order, frame).
        ent_no_looks = {**ent, "looks": []}
        pins = resolver.valid_entity_pins(
            ent_no_looks, ids, 4, position=pos, scope=scope, played_frames_fn=lambda _i: 56
        )
        # v1_late (start=200, idx=0) beats v1_mid (start=100, idx=2) and v1_early (start=0, idx=3) despite smaller array index!
        self.assertEqual(max(pins), (200, 0, 1, 5))

        # order_key sorts chronologically
        self.assertEqual(
            sorted(range(len(ids)), key=lambda i: resolver.order_key(i, scope)),
            [3, 1, 2, 0, 4],
        )

    def test_malformed_bible_entries_do_not_raise(self):
        ids = ["b1", "b2"]
        pos = {"b1": 0, "b2": 1}
        scope = {"track": ["v1", "v1"], "start": [0, 56]}
        for bad in (
            None,
            "not-a-dict",
            {},
            {"looks": "bad", "pictures": None, "pins": "bad"},
            {"looks": [None, {"from": ["unhashable"], "pictures": None}], "pins": [None, {"box": ["bad"], "frame": True}]},
        ):
            self.assertEqual(resolver.active_look_info(bad, ids, 1, position=pos, scope=scope), (0, None, None))
            self.assertEqual(resolver.pictures_at(bad, ids, 1, position=pos, scope=scope), [])
            self.assertEqual(resolver.valid_entity_pins(bad, ids, 1, position=pos, scope=scope), [])

    def test_preflight_multi_track_late_v2_at_box0_preserves_v1_cast_and_returned_place(self):
        bible = {
            "entities": [
                {
                    "id": "e1",
                    "kind": "character",
                    "name": "Alice",
                    "pictures": [],
                    "looks": [{"from": "v2_late", "description": "V2 coat", "pictures": ["image9"]}],
                    "pins": [{"box": "v2_late", "frame": 5}],
                },
                {
                    "id": "e2",
                    "kind": "place",
                    "name": "Cafe",
                    "pictures": [],
                    "looks": [{"from": "v2_late", "description": "V2 night", "pictures": []}],
                    "pins": [],
                },
                {"id": "e3", "kind": "place", "name": "Street", "pictures": [], "looks": [], "pins": []},
            ]
        }
        tl = {
            "version": 1,
            "tracks": [{"id": "v1", "type": "video"}, {"id": "v2", "type": "video"}],
            "bible": bible,
            "boxes": [
                # boxes[0] sits on V2 at start=500!
                {
                    "id": "v2_late",
                    "track": "v2",
                    "start": 500,
                    "frames": 56,
                    "prompt": "Alternate V2 clip.",
                    "seed": 1,
                    "cut": True,
                    "schedule": {"entities": ["e1"], "place": "e2"},
                },
                {
                    "id": "v1_cafe",
                    "track": "v1",
                    "start": 0,
                    "frames": 56,
                    "prompt": "Alice at Cafe.",
                    "seed": 2,
                    "cut": True,
                    "schedule": {"entities": ["e1"], "place": "e2"},
                },
                {
                    "id": "v1_street",
                    "track": "v1",
                    "start": 56,
                    "frames": 56,
                    "prompt": "Empty street.",
                    "seed": 3,
                    "cut": True,
                    "new_scene": True,
                    "memory": "off",
                    "schedule": {"entities": [], "place": "e3"},
                },
                {
                    "id": "v1_return_fp",
                    "track": "v1",
                    "start": 112,
                    "frames": 56,
                    "prompt": "Alice returns to Cafe.",
                    "seed": 4,
                    "cut": True,
                    "new_scene": True,
                    "memory": "framepack",
                    "schedule": {"entities": ["e1"], "place": "e2"},
                },
            ],
        }
        rep = continuity_preflight.run_continuity_preflight(
            tl,
            steps=[{"kind": "box", "id": "v1_return_fp", "number": 4}],
            box_statuses={"v2_late": "pending", "v1_cafe": "pending", "v1_street": "done", "v1_return_fp": "pending"},
            context_frames=39,
        )
        upstream = [w["prev_box_id"] for w in rep["warnings"] if w["kind"] == "upstream_prerequisite_missing"]
        # Must depend on v1_cafe (returned place + Alice) and MUST NOT depend on v2_late!
        self.assertEqual(upstream, ["v1_cafe"])


if __name__ == "__main__":
    unittest.main()
