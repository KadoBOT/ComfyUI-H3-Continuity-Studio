"""Unit, integration, performance, and auto-fix undo tests for h3_continuity.continuity_preflight."""

from __future__ import annotations

import json
import os
import shutil
import tempfile
import unittest

import torch

from h3_continuity import (
    batch_plan,
    continuity_preflight,
    store,
    timeline as rules,
    timing,
)

KNOWN = {
    "width": 64,
    "height": 64,
    "context_frames": 39,
    "audio_context_frames": 0,
    "carry_audio": True,
    "ref_image_size": 1024,
}


def _make_bible():
    return {
        "next": 5,
        "entities": [
            {
                "id": "e1",
                "kind": "character",
                "name": "Alice",
                "description": "A detective in a navy coat",
                "pictures": ["image1"],
                "looks": [],
            },
            {
                "id": "e2",
                "kind": "character",
                "name": "Bob",
                "description": "A barista in a green apron",
                "pictures": ["image2"],
                "looks": [],
            },
            {
                "id": "e3",
                "kind": "place",
                "name": "Rainy Cafe",
                "description": "Warm neon coffee shop interior",
                "pictures": ["image3"],
                "looks": [],
            },
            {
                "id": "e4",
                "kind": "place",
                "name": "Rooftop Heliport",
                "description": "Windy concrete rooftop at night",
                "pictures": ["image4"],
                "looks": [],
            },
        ],
    }


def _save_rendered_box(folder: str, manifest: dict, parsed, index: int, known: dict = KNOWN) -> None:
    ctx = known["context_frames"]
    slots = rules.box_slots(parsed, index, ctx)
    fresh = rules.is_fresh(parsed, index)
    box_frames, box_carried = rules.box_length(parsed, index, ctx)
    total = box_frames + box_carried
    w, h = known["width"], known["height"]
    saved_settings = rules.box_settings(
        fresh,
        slots.mode,
        w,
        h,
        ctx,
        known["carry_audio"],
        known["ref_image_size"],
        audio_context_frames=known.get("audio_context_frames", 0),
    )
    entry = {
        "index": index + 1,
        "stem": store.stem(index + 1),
        "frames": total,
        "context_frames": box_carried,
        "latent_width": w,
        "latent_height": h,
        "created": f"2026-12-23T12:0{index + 1}:00",
        "timeline": {
            "box": parsed.boxes[index].id,
            "layout": rules.layout_key(parsed, index, ctx),
            "settings": saved_settings,
        },
    }
    store.save_segment(
        folder,
        entry,
        torch.zeros(1, 24, timing.tokens_for_frames(total), h // 16, w // 16),
        torch.zeros(1, 32, 2, timing.ticks_for_frames(total)),
        None,
    )
    manifest["segments"] = [e for e in manifest["segments"] if e["index"] != index + 1]
    manifest["segments"].append(entry)
    manifest["segments"].sort(key=lambda e: e["index"])


class ContinuityPreflightTest(unittest.TestCase):
    def test_rule1_disconnected_same_scene_cut_cast_vs_scene_and_new_scene_ok(self):
        doc_no_cast = {
            "version": 1,
            "boxes": [
                {"id": "b1", "frames": 56, "prompt": "Wide room shot.", "seed": 1},
                {"id": "b2", "frames": 56, "prompt": "Reverse angle.", "seed": 2, "cut": True, "memory": "off"},
                {"id": "b3", "frames": 56, "prompt": "Next day.", "seed": 3, "cut": True, "new_scene": True, "memory": "off"},
                {"id": "b4", "frames": 51, "prompt": "Continuous follow.", "seed": 4, "cut": False, "memory": "off"},
            ],
        }
        rep = continuity_preflight.run_continuity_preflight(doc_no_cast)
        self.assertEqual([w["id"] for w in rep["warnings"]], ["disconnected_same_scene_cut:b2"])
        self.assertEqual(rep["warnings"][0]["fix_target"]["to"], "scene")

        doc_with_cast = {
            "version": 1,
            "bible": _make_bible(),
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
                    "prompt": "Alice glances up.",
                    "seed": 2,
                    "cut": True,
                    "memory": "off",
                    "schedule": {"entities": ["e1"], "place": "e3"},
                },
            ],
        }
        parsed = rules.parse(json.dumps(doc_with_cast))
        rep_cast = continuity_preflight.run_continuity_preflight(parsed)
        self.assertEqual([w["id"] for w in rep_cast["warnings"]], ["disconnected_same_scene_cut:b2"])
        self.assertEqual(rep_cast["warnings"][0]["fix_target"]["to"], "cast")

    def test_rule2_place_drop_place_jump_pop_in_and_cast_drop(self):
        doc = {
            "version": 1,
            "bible": _make_bible(),
            "boxes": [
                {
                    "id": "b1",
                    "frames": 56,
                    "prompt": "Alice sits alone at a corner booth.",
                    "seed": 1,
                    "schedule": {"entities": ["e1"], "place": "e3"},
                },
                {
                    "id": "b2",
                    "frames": 51,
                    "prompt": "Alice and Bob sit talking; Bob appears calm.",
                    "seed": 2,
                    "cut": False,
                    "schedule": {"entities": ["e1", "e2"], "place": None},
                },
                {
                    "id": "b3",
                    "frames": 56,
                    "prompt": "Alice stands in the wind.",
                    "seed": 3,
                    "cut": True,
                    "new_scene": False,
                    "memory": "cast",
                    "schedule": {"entities": ["e1"], "place": "e4"},
                },
                {
                    "id": "b4",
                    "frames": 56,
                    "prompt": "New chapter on the roof; Bob sits waiting.",
                    "seed": 4,
                    "cut": True,
                    "new_scene": True,
                    "memory": "off",
                    "schedule": {"entities": ["e2"], "place": "e4"},
                },
                {
                    "id": "b5",
                    "frames": 51,
                    "prompt": "Wide shot of the empty concrete pad.",
                    "seed": 5,
                    "cut": False,
                    "schedule": {"entities": [], "place": "e4"},
                },
            ],
        }
        rep = continuity_preflight.run_continuity_preflight(doc)
        kinds_by_box = [(w["box_id"], w["kind"]) for w in rep["warnings"]]
        self.assertEqual(
            kinds_by_box,
            [
                ("b2", "same_scene_place_drop"),
                ("b2", "unannounced_subject_pop_in"),
                ("b3", "same_scene_place_jump"),
                ("b5", "same_scene_cast_drop"),
            ],
        )
        pop_w = next(w for w in rep["warnings"] if w["kind"] == "unannounced_subject_pop_in")
        self.assertEqual(pop_w["details"]["subjects"], ["Bob"])
        self.assertFalse(pop_w["auto_fixable"])

    def test_rule2_entrance_reveal_shot_reverse_shot_and_exit_close_up_prevent_false_positives(self):
        doc = {
            "version": 1,
            "bible": _make_bible(),
            "boxes": [
                {
                    "id": "b1",
                    "frames": 56,
                    "prompt": "Alice sits at a cafe booth.",
                    "seed": 1,
                    "schedule": {"entities": ["e1"], "place": "e3"},
                },
                {
                    "id": "b2",
                    "frames": 51,
                    "prompt": "The bell chimes as Bob walks into the cafe carrying espresso.",
                    "seed": 2,
                    "cut": False,
                    "schedule": {"entities": ["e1", "e2"], "place": "e3"},
                },
                {
                    "id": "b3",
                    "frames": 56,
                    "prompt": "Tight close-up on Alice listening intently.",
                    "seed": 3,
                    "cut": True,
                    "memory": "cast",
                    "schedule": {"entities": ["e1"], "place": "e3"},
                },
                {
                    "id": "b4",
                    "frames": 56,
                    "prompt": "Reverse medium shot on Bob replying.",
                    "seed": 4,
                    "cut": True,
                    "memory": "cast",
                    "schedule": {"entities": ["e2"], "place": "e3"},
                },
                {
                    "id": "b5",
                    "frames": 51,
                    "prompt": "Bob walks out the door, leaving Alice alone.",
                    "seed": 5,
                    "cut": False,
                    "schedule": {"entities": ["e1"], "place": "e3"},
                },
            ],
        }
        rep = continuity_preflight.run_continuity_preflight(doc)
        self.assertTrue(rep["clean"], f"Expected zero false positives, got {rep['warnings']}")

    def test_rule3_upstream_continuation_and_memory_look_scoping(self):
        bible = _make_bible()
        bible["entities"][0]["looks"] = [
            {"from": "b3", "description": "Alice in evening dress", "pictures": ["image5"]},
        ]
        doc = {
            "version": 1,
            "bible": bible,
            "boxes": [
                {
                    "id": "b1",
                    "frames": 56,
                    "prompt": "Alice early look.",
                    "seed": 1,
                    "schedule": {"entities": ["e1"], "place": "e3"},
                },
                {
                    "id": "b2",
                    "frames": 51,
                    "prompt": "Alice continues.",
                    "seed": 2,
                    "cut": False,
                    "schedule": {"entities": ["e1"], "place": "e3"},
                },
                {
                    "id": "b3",
                    "frames": 56,
                    "prompt": "Evening scene with Alice.",
                    "seed": 3,
                    "cut": True,
                    "new_scene": True,
                    "memory": "off",
                    "schedule": {"entities": ["e1"], "place": "e4"},
                },
                {
                    "id": "b4",
                    "frames": 56,
                    "prompt": "Cut angle on Alice in evening dress.",
                    "seed": 4,
                    "cut": True,
                    "new_scene": False,
                    "memory": "cast",
                    "schedule": {"entities": ["e1"], "place": "e4"},
                },
            ],
        }
        # 1) Queuing only b4 when b1 is outdated and b3 is done -> clean because Alice's active look starts at b3!
        rep_look = continuity_preflight.run_continuity_preflight(
            doc,
            steps=[{"kind": "box", "id": "b4", "number": 4}],
            box_statuses={"b1": "outdated", "b2": "done", "b3": "done", "b4": "pending"},
        )
        self.assertTrue(rep_look["clean"], f"Superseded look on b1 must not flag b4: {rep_look['warnings']}")

        # 2) Queuing b2 when b1 is unrendered (pending) -> error severity upstream continuation missing.
        rep_cont = continuity_preflight.run_continuity_preflight(
            doc,
            steps=[{"kind": "box", "id": "b2", "number": 2}],
            box_statuses={"b1": "pending", "b2": "pending", "b3": "done", "b4": "done"},
        )
        self.assertEqual(len(rep_cont["warnings"]), 1)
        w = rep_cont["warnings"][0]
        self.assertEqual(w["kind"], "upstream_prerequisite_missing")
        self.assertEqual(w["severity"], "error")
        self.assertEqual(w["fix_target"]["key"], "box:b1")

    def test_rule4_timing_carry_drop_orphan_and_max_frames_conflicts(self):
        # Carry + Drop + Max frames
        doc = {
            "version": 1,
            "boxes": [
                {"id": "b1", "frames": 22, "prompt": "Too short for 39f carry.", "seed": 1},
                {"id": "b2", "frames": 30, "exact": True, "prompt": "Off-grid exact.", "seed": 2, "cut": False},
                {"id": "b3", "frames": 340, "prompt": "Exceeds continuing limit.", "seed": 3, "cut": False},
            ],
        }
        rep = continuity_preflight.run_continuity_preflight(doc, context_frames=39)
        conflict_types = [w["details"]["conflict_type"] for w in rep["warnings"] if w["kind"] == "timing_grid_conflict"]
        self.assertEqual(conflict_types, ["carry_conflict", "drop_conflict", "max_frames_exceeded"])
        self.assertTrue(all(w["severity"] == "error" and not w["auto_fixable"] for w in rep["warnings"]))

        # Multi-track orphan Continue
        tracks_doc = {
            "version": 1,
            "tracks": [{"id": "v1", "type": "video"}],
            "boxes": [
                {"id": "b1", "track": "v1", "start": 0, "frames": 56, "prompt": "First.", "seed": 1, "cut": True},
                {"id": "b2", "track": "v1", "start": 80, "frames": 51, "prompt": "Gapped continue.", "seed": 2, "cut": False},
            ],
        }
        rep_tracks = continuity_preflight.run_continuity_preflight(tracks_doc, context_frames=39)
        self.assertEqual(
            [w["details"]["conflict_type"] for w in rep_tracks["warnings"]],
            ["orphan_continue"],
        )

    def test_autofix_applies_memory_place_and_transitive_upstream_and_undoes_cleanly(self):
        doc = {
            "version": 1,
            "bible": _make_bible(),
            "boxes": [
                {
                    "id": "b1",
                    "frames": 56,
                    "prompt": "Alice enters cafe.",
                    "seed": 1,
                    "schedule": {"entities": ["e1"], "place": "e3"},
                },
                {
                    "id": "b2",
                    "frames": 51,
                    "prompt": "Alice sits.",
                    "seed": 2,
                    "cut": False,
                    "schedule": {"entities": ["e1"], "place": None},
                },
                {
                    "id": "b3",
                    "frames": 56,
                    "prompt": "Cut angle on Alice.",
                    "seed": 3,
                    "cut": True,
                    "new_scene": False,
                    "memory": "off",
                },
            ],
        }
        original = json.loads(json.dumps(doc))
        fix_res = continuity_preflight.apply_continuity_auto_fixes(
            doc,
            steps=[{"kind": "box", "id": "b3", "number": 3}],
            selected_keys=[],
            box_statuses={"b1": "outdated", "b2": "outdated", "b3": "pending"},
            include_upstream=True,
        )
        self.assertTrue(fix_res["timeline_mutated"])
        self.assertTrue(fix_res["selection_expanded"])
        self.assertEqual(doc["boxes"][2]["schedule"], {"entities": [], "place": "e3"})
        self.assertEqual(doc["boxes"][2]["memory"], "cast")
        # Upgrading b3 to Cast memory references b2/b1; b2 continues b1 -> both b1 and b2 included!
        self.assertEqual(set(fix_res["added_keys"]), {"box:b1", "box:b2"})

        # Undo restores exact original dict
        fix_res["undo"]()
        self.assertEqual(doc, original)

    def test_batch_plan_inspect_attaches_preflight_metadata_and_runs_under_budget(self):
        folder = tempfile.mkdtemp(prefix="h3c-preflight-plan-")
        try:
            doc = {
                "version": 1,
                "bible": _make_bible(),
                "boxes": [
                    {
                        "id": "b1",
                        "frames": 56,
                        "prompt": "Alice at booth.",
                        "seed": 1,
                        "schedule": {"entities": ["e1"], "place": "e3"},
                    },
                    {
                        "id": "b2",
                        "frames": 56,
                        "prompt": "Cut to Alice close-up.",
                        "seed": 2,
                        "cut": True,
                        "new_scene": False,
                        "memory": "off",
                        "schedule": {"entities": ["e1"], "place": None},
                    },
                ],
            }
            parsed = rules.parse(json.dumps(doc))
            manifest = {"version": 1, "name": "seq", "segments": [], "takes": []}
            _save_rendered_box(folder, manifest, parsed, 0)
            store.write_manifest(folder, manifest)

            plan = batch_plan.inspect(folder, parsed, KNOWN)
            self.assertTrue(plan["ok"])
            self.assertIn("preflight_warnings", plan)
            self.assertIn("preflight_summary", plan)
            self.assertIn("preflight_timeline", plan)
            self.assertEqual(
                [w["kind"] for w in plan["preflight_warnings"]],
                ["disconnected_same_scene_cut", "same_scene_place_drop"],
            )
            self.assertEqual(plan["preflight_summary"]["auto_fixable_count"], 2)
        finally:
            shutil.rmtree(folder)

        # Performance budget check on a 50-clip timeline (< 20 ms generous CI bound; typically < 1 ms)
        big_doc = {
            "version": 1,
            "bible": _make_bible(),
            "boxes": [
                {
                    "id": f"b{i + 1}",
                    "frames": 56 if (i == 0 or i % 3 == 0) else 51,
                    "prompt": f"Alice walks through the cafe in shot {i + 1}.",
                    "seed": i + 1,
                    "cut": i % 3 == 0,
                    "new_scene": i % 10 == 0,
                    "memory": "off" if i % 6 == 3 else "cast",
                    "schedule": {"entities": ["e1"], "place": "e3"},
                }
                for i in range(50)
            ],
        }
        big_rep = continuity_preflight.run_continuity_preflight(big_doc)
        self.assertLess(big_rep["elapsed_ms"], 25.0)
        self.assertGreater(big_rep["summary"]["total"], 0)

    def test_disabled_clips_are_skipped_by_preflight(self):
        doc = {
            "version": 1,
            "bible": _make_bible(),
            "boxes": [
                {
                    "id": "b1",
                    "frames": 56,
                    "prompt": "Alice at booth.",
                    "seed": 1,
                    "schedule": {"entities": ["e1"], "place": "e3"},
                },
                {
                    "id": "b2_disabled",
                    "frames": 56,
                    "prompt": "Cut to Alice close-up.",
                    "seed": 2,
                    "cut": True,
                    "new_scene": False,
                    "memory": "off",
                    "disabled": True,
                    "schedule": {"entities": ["e1"], "place": None},
                },
            ],
        }
        rep = continuity_preflight.run_continuity_preflight(doc)
        self.assertEqual(rep["warnings"], [])


if __name__ == "__main__":
    unittest.main()
