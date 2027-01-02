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
    framepack_memory,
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

    def test_speed_normalization_and_snapshot_preservation(self):
        bible = _make_bible()
        bible["entities"][0]["looks"] = [
            {"from": "b2", "description": "Evening dress", "pictures": ["image9"]},
        ]
        doc = {
            "version": 1,
            "bible": bible,
            "tracks": [{"id": "v1", "type": "video"}],
            "boxes": [
                {"id": "b1", "track": "v1", "start": 0, "frames": 73, "speed": 2.0, "prompt": "Fast shot.", "seed": 1, "cut": True},
                {"id": "b2", "track": "v1", "start": 37, "frames": 56, "speed": 2.0, "freeze": {"frame": 0, "frames": 40}, "prompt": "Freeze hold.", "seed": 2, "cut": True},
                {"id": "b3", "track": "v1", "start": 77, "frames": 56, "prompt": "Default speed.", "seed": 3, "cut": True},
                {"id": "b4", "track": "v1", "start": 133, "frames": 56, "speed": -1.0, "prompt": "Invalid negative speed.", "seed": 4, "cut": True},
                {"id": "b5", "track": "v1", "start": 189, "frames": 56, "speed": 0.1, "prompt": "Below min speed.", "seed": 5, "cut": True},
                {"id": "b6", "track": "v1", "start": 245, "frames": 56, "speed": 1e-320, "prompt": "Tiny positive speed.", "seed": 6, "cut": True},
                {"id": "b7", "track": "v1", "start": 301, "frames": 56, "speed": 5.0, "prompt": "Above max speed.", "seed": 7, "cut": True},
                {"id": "b8", "track": "v1", "start": 357, "frames": 56, "speed": 0.25, "prompt": "Min valid speed.", "seed": 8, "cut": True},
                {"id": "b9", "track": "v1", "start": 581, "frames": 56, "speed": 4.0, "prompt": "Max valid speed.", "seed": 9, "cut": True},
            ],
        }
        norm = continuity_preflight.normalize_preflight_timeline(doc)
        self.assertEqual([b["speed"] for b in norm["boxes"]], [2.0, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 0.25, 4.0])
        # Building layout with tiny out-of-range positive speed must not raise OverflowError
        layout = continuity_preflight._build_layout(norm)
        self.assertEqual(layout["visible"][5], 56)
        self.assertEqual(layout["visible"][7], 224)
        self.assertEqual(layout["visible"][8], 14)

        snap = continuity_preflight.build_preflight_timeline_snapshot(doc)
        self.assertEqual([b["speed"] for b in snap["boxes"]], [2.0, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 0.25, 4.0])
        alice_snap = next(e for e in snap["bible"]["entities"] if e["id"] == "e1")
        self.assertEqual(alice_snap["pictures"], ["image1"])

        # Parsed Timeline dataclass path (validates Timeline.speed preservation and freeze override)
        parsed = rules.parse(json.dumps({
            "version": 1,
            "requires": ["timeline-tracks-1", "clip-edits-1"],
            "tracks": [{"id": "v1", "type": "video", "name": "V1"}],
            "boxes": [
                {"id": "b1", "track": "v1", "start": 0, "frames": 73, "speed": 2.0, "prompt": "Fast shot.", "seed": 1, "cut": True},
                {"id": "b2", "track": "v1", "start": 37, "frames": 51, "speed": 0.5, "prompt": "Slow continue.", "seed": 2, "cut": False},
            ],
        }))
        parsed_norm = continuity_preflight.normalize_preflight_timeline(parsed)
        self.assertEqual([b["speed"] for b in parsed_norm["boxes"]], [2.0, 0.5])
        parsed_snap = continuity_preflight.build_preflight_timeline_snapshot(parsed)
        self.assertEqual([b["speed"] for b in parsed_snap["boxes"]], [2.0, 0.5])

    def test_retimed_multitrack_adjacency_carry_drop_and_freeze(self):
        # 1) 73f at speed=2.0 -> 37f visible span, adjacent continuing clip at start=37 -> carry_conflict (37 < 39), NO orphan_continue
        doc_fast = {
            "version": 1,
            "tracks": [{"id": "v1", "type": "video"}],
            "boxes": [
                {"id": "b1", "track": "v1", "start": 0, "frames": 73, "speed": 2.0, "prompt": "Fast shot.", "seed": 1, "cut": True},
                {"id": "b2", "track": "v1", "start": 37, "frames": 51, "prompt": "Adjacent continue.", "seed": 2, "cut": False},
            ],
        }
        rep_fast = continuity_preflight.run_continuity_preflight(doc_fast, context_frames=39)
        self.assertEqual(
            [w["details"]["conflict_type"] for w in rep_fast["warnings"]],
            ["carry_conflict"],
        )
        self.assertEqual(rep_fast["warnings"][0]["details"]["visible_frames"], 37)

        # 2) Exact off-grid 60f (drops 13f) at speed=2.0 -> 30f visible span, adjacent continue at start=30 -> drop_conflict + carry_conflict
        doc_drop = {
            "version": 1,
            "tracks": [{"id": "v1", "type": "video"}],
            "boxes": [
                {"id": "b1", "track": "v1", "start": 0, "frames": 60, "exact": True, "speed": 2.0, "prompt": "Exact fast.", "seed": 1, "cut": True},
                {"id": "b2", "track": "v1", "start": 30, "frames": 51, "prompt": "Adjacent continue.", "seed": 2, "cut": False},
            ],
        }
        rep_drop = continuity_preflight.run_continuity_preflight(doc_drop, context_frames=39)
        self.assertEqual(
            sorted(w["details"]["conflict_type"] for w in rep_drop["warnings"]),
            ["carry_conflict", "drop_conflict"],
        )

        # 3) Slow-mo 22f at speed=0.5 -> 44f visible span, adjacent continue at start=44 -> clean (44 >= 39)
        doc_slow = {
            "version": 1,
            "tracks": [{"id": "v1", "type": "video"}],
            "boxes": [
                {"id": "b1", "track": "v1", "start": 0, "frames": 22, "speed": 0.5, "prompt": "Slow-mo.", "seed": 1, "cut": True},
                {"id": "b2", "track": "v1", "start": 44, "frames": 51, "prompt": "Adjacent continue.", "seed": 2, "cut": False},
            ],
        }
        rep_slow = continuity_preflight.run_continuity_preflight(doc_slow, context_frames=39)
        self.assertTrue(rep_slow["clean"], f"Expected clean slow-mo adjacency, got {rep_slow['warnings']}")

        # 4) Freeze clip ignores speed=2.0 and stays at 40f visible span -> adjacent continue at start=40 is clean
        doc_freeze = {
            "version": 1,
            "tracks": [{"id": "v1", "type": "video"}],
            "boxes": [
                {"id": "b1", "track": "v1", "start": 0, "frames": 56, "speed": 2.0, "freeze": {"frame": 0, "frames": 40}, "prompt": "Freeze.", "seed": 1, "cut": True},
                {"id": "b2", "track": "v1", "start": 40, "frames": 51, "prompt": "Continue from freeze.", "seed": 2, "cut": False},
            ],
        }
        rep_freeze = continuity_preflight.run_continuity_preflight(doc_freeze, context_frames=39)
        self.assertTrue(rep_freeze["clean"], f"Expected clean freeze adjacency, got {rep_freeze['warnings']}")

        # 5) Fast-retimed clip exceeding max_frames (frames=400 -> played=396 > 362, visible=198 <= 362) must still emit max_frames_exceeded
        doc_over_max = {
            "version": 1,
            "boxes": [
                {"id": "b1", "frames": 400, "speed": 2.0, "prompt": "Overlong fast clip.", "seed": 1, "cut": True},
            ],
        }
        rep_over_max = continuity_preflight.run_continuity_preflight(doc_over_max, context_frames=39)
        self.assertEqual(
            [w["details"]["conflict_type"] for w in rep_over_max["warnings"]],
            ["max_frames_exceeded"],
        )
        self.assertEqual(rep_over_max["warnings"][0]["details"]["played_frames"], 396)

    def test_framepack_dependencies_without_plan_and_autofix(self):
        bible = _make_bible()
        bible["entities"][0]["looks"] = [
            {"from": "b4", "description": "Alice in evening coat", "pictures": ["image5"]},
        ]
        bible["entities"][0]["pins"] = [
            {"box": "b1", "frame": 5},   # superseded once b4 look starts
            {"box": "b4", "frame": 10},  # active-look pin for b6
        ]
        doc = {
            "version": 1,
            "bible": bible,
            "boxes": [
                {
                    "id": "b1",
                    "frames": 56,
                    "prompt": "Alice at the Rainy Cafe.",
                    "seed": 1,
                    "schedule": {"entities": ["e1"], "place": "e3"},
                },
                {
                    "id": "b2",
                    "frames": 56,
                    "prompt": "Bob walks into the Rainy Cafe.",
                    "seed": 2,
                    "cut": True,
                    "new_scene": False,
                    "memory": "framepack",
                    "schedule": {"entities": ["e2"], "place": "e3"},
                },
                {
                    "id": "b3",
                    "frames": 56,
                    "prompt": "Wide cafe shot with Alice and Bob.",
                    "seed": 3,
                    "cut": True,
                    "new_scene": False,
                    "memory": "framepack",
                    "schedule": {"entities": ["e1", "e2"], "place": "e3"},
                },
                {
                    "id": "b4",
                    "frames": 56,
                    "prompt": "Rooftop night scene with Alice.",
                    "seed": 4,
                    "cut": True,
                    "new_scene": True,
                    "memory": "off",
                    "schedule": {"entities": ["e1"], "place": "e4"},
                },
                {
                    "id": "b5",
                    "frames": 56,
                    "prompt": "Empty rooftop wind.",
                    "seed": 5,
                    "cut": True,
                    "new_scene": False,
                    "memory": "framepack",
                    "schedule": {"entities": [], "place": "e4"},
                },
                {
                    "id": "b6",
                    "frames": 56,
                    "prompt": "Return to Rainy Cafe with Alice and Bob.",
                    "seed": 6,
                    "cut": True,
                    "new_scene": True,
                    "memory": "framepack",
                    "memories": [{"box": "b5", "frame": 12}],
                    "schedule": {"entities": ["e1", "e2"], "place": "e3"},
                },
            ],
        }

        # 1) Same-scene cut (b3): depends on Tier 0 scene root (b1) + Tier 2 cut tail (b2)
        rep_same = continuity_preflight.run_continuity_preflight(
            doc,
            steps=[{"kind": "box", "id": "b3", "number": 3}],
            box_statuses={"b1": "pending", "b2": "outdated", "b3": "pending", "b4": "done", "b5": "done", "b6": "done"},
        )
        same_up = {w["prev_box_id"]: w["severity"] for w in rep_same["warnings"] if w["kind"] == "upstream_prerequisite_missing"}
        self.assertEqual(same_up, {"b1": "error", "b2": "warning"})
        self.assertTrue(all(w["fix_action"] == "include_upstream_box" for w in rep_same["warnings"]))

        # 2) Returned location + active-look Cast pin (Alice -> b4) + Cast appearance (Bob -> b3) + explicit pin (b5)
        rep_ret = continuity_preflight.run_continuity_preflight(
            doc,
            steps=[{"kind": "box", "id": "b6", "number": 6}],
            box_statuses={"b1": "outdated", "b2": "done", "b3": "pending", "b4": "outdated", "b5": "pending", "b6": "pending"},
        )
        ret_up = {w["prev_box_id"]: w["severity"] for w in rep_ret["warnings"] if w["kind"] == "upstream_prerequisite_missing"}
        self.assertEqual(ret_up, {"b1": "warning", "b3": "error", "b4": "warning", "b5": "error"})

        # One-click auto-fix includes all FramePack anchors
        fix = continuity_preflight.apply_continuity_auto_fixes(
            doc,
            steps=[{"kind": "box", "id": "b6", "number": 6}],
            selected_keys=[],
            box_statuses={"b1": "outdated", "b2": "done", "b3": "pending", "b4": "outdated", "b5": "pending", "b6": "pending"},
            include_upstream=True,
            mutate_timeline=False,
        )
        self.assertEqual(set(fix["added_keys"]), {"box:b1", "box:b3", "box:b4", "box:b5"})

        # 3) @image5 in prompt suppresses Alice's active-look Cast pin (b4), while foo@image5 / @@image5 do NOT
        doc_shown = json.loads(json.dumps(doc))
        doc_shown["boxes"][5]["prompt"] = "Return to Rainy Cafe with Alice @image5 and Bob."
        rep_shown = continuity_preflight.run_continuity_preflight(
            doc_shown,
            steps=[{"kind": "box", "id": "b6", "number": 6}],
            box_statuses={"b1": "done", "b2": "done", "b3": "done", "b4": "outdated", "b5": "done", "b6": "pending"},
        )
        self.assertTrue(rep_shown["clean"], f"Shown-by-picture entity must not require b4: {rep_shown['warnings']}")

        doc_false_mention = json.loads(json.dumps(doc))
        doc_false_mention["boxes"][5]["prompt"] = "Return to Rainy Cafe with Alice foo@image5 and @@image5 and Bob."
        rep_false_mention = continuity_preflight.run_continuity_preflight(
            doc_false_mention,
            steps=[{"kind": "box", "id": "b6", "number": 6}],
            box_statuses={"b1": "done", "b2": "done", "b3": "done", "b4": "outdated", "b5": "done", "b6": "pending"},
        )
        self.assertEqual(
            [w["prev_box_id"] for w in rep_false_mention["warnings"] if w["kind"] == "upstream_prerequisite_missing"],
            ["b4"],
        )

        # 4) Continuation pre-carry horizon: both long and short continuations require [0, 1]
        # (short continuation drops Tier 2 but still selects prev_scene as a Tier-1 landmark, matching plan_sources)
        doc_cont_long = {
            "version": 1,
            "boxes": [
                {"id": "c1", "frames": 56, "prompt": "Root.", "seed": 1},
                {"id": "c2", "frames": 56, "prompt": "Prev long.", "seed": 2, "cut": True, "memory": "framepack"},
                {"id": "c3", "frames": 51, "prompt": "Cont.", "seed": 3, "cut": False, "memory": "framepack"},
            ],
        }
        norm_long = continuity_preflight.normalize_preflight_timeline(doc_cont_long)
        layout_long = continuity_preflight._build_layout(norm_long)
        deps_long = continuity_preflight._memory_source_dependencies(norm_long, layout_long, 2)
        self.assertEqual([idx for idx, _ in deps_long], [0, 1])

        doc_cont_short = {
            "version": 1,
            "boxes": [
                {"id": "c1", "frames": 56, "prompt": "Root.", "seed": 1},
                {"id": "c2", "frames": 39, "prompt": "Prev short.", "seed": 2, "cut": True, "memory": "framepack"},
                {"id": "c3", "frames": 51, "prompt": "Cont.", "seed": 3, "cut": False, "memory": "framepack"},
            ],
        }
        norm_short = continuity_preflight.normalize_preflight_timeline(doc_cont_short)
        layout_short = continuity_preflight._build_layout(norm_short)
        deps_short = continuity_preflight._memory_source_dependencies(norm_short, layout_short, 2)
        self.assertEqual([idx for idx, _ in deps_short], [0, 1])

    def test_framepack_preflight_parity_with_plan_sources(self):
        def assert_matches_plan_sources(doc_dict: dict, target_idx: int) -> list[int]:
            parsed = rules.parse(json.dumps(doc_dict))
            expected_sources: list[int] = []
            for src, _, _ in framepack_memory.plan_sources(parsed, target_idx):
                if src not in expected_sources:
                    expected_sources.append(src)
            norm = continuity_preflight.normalize_preflight_timeline(doc_dict)
            layout = continuity_preflight._build_layout(norm)
            got = [idx for idx, _ in continuity_preflight._memory_source_dependencies(norm, layout, target_idx)]
            self.assertEqual(got, expected_sources)
            return got

        # 1) 4-clip same-scene sequence [b1, b2, b3, b4]: b4 must require Tier-1 landmark b2 as well as b1 & b3
        doc_4clip = {
            "version": 1,
            "boxes": [
                {"id": "b1", "frames": 56, "prompt": "Shot 1.", "seed": 1},
                {"id": "b2", "frames": 56, "prompt": "Shot 2.", "seed": 2, "cut": True, "new_scene": False, "memory": "framepack"},
                {"id": "b3", "frames": 56, "prompt": "Shot 3.", "seed": 3, "cut": True, "new_scene": False, "memory": "framepack"},
                {"id": "b4", "frames": 56, "prompt": "Shot 4.", "seed": 4, "cut": True, "new_scene": False, "memory": "framepack"},
            ],
        }
        self.assertEqual(assert_matches_plan_sources(doc_4clip, 3), [0, 1, 2])

        # 2) 12-clip same-scene sequence: Tier-1 landmark greedy selector caps at 6 mid landmarks + Tier 0 + Tier 2
        doc_12clip = {
            "version": 1,
            "bible": _make_bible(),
            "boxes": [
                {
                    "id": f"s{i + 1}",
                    "frames": 56,
                    "prompt": f"Cafe shot {i + 1}.",
                    "seed": i + 1,
                    "cut": True,
                    "new_scene": i == 0,
                    "memory": "off" if i == 0 else "framepack",
                    "schedule": {"entities": ["e1"] if i % 2 == 0 else ["e2"], "place": "e3"},
                }
                for i in range(12)
            ],
        }
        got_12 = assert_matches_plan_sources(doc_12clip, 11)
        self.assertEqual(len(got_12), 8)

        # 3) Multi-clip returned location with intervening foreign scene:
        #    cafe1(e1), cafe2(e2), rooftop(e2), cafe_return(e1, e2) -> requires [0, 1] and NOT foreign rooftop (2)
        doc_returned = {
            "version": 1,
            "bible": _make_bible(),
            "boxes": [
                {"id": "b1", "frames": 56, "prompt": "Alice at cafe.", "seed": 1, "schedule": {"entities": ["e1"], "place": "e3"}},
                {"id": "b2", "frames": 56, "prompt": "Bob at cafe.", "seed": 2, "cut": True, "new_scene": False, "memory": "framepack", "schedule": {"entities": ["e2"], "place": "e3"}},
                {"id": "b3", "frames": 56, "prompt": "Bob on rooftop.", "seed": 3, "cut": True, "new_scene": True, "memory": "off", "schedule": {"entities": ["e2"], "place": "e4"}},
                {"id": "b4", "frames": 56, "prompt": "Return to cafe with Alice and Bob.", "seed": 4, "cut": True, "new_scene": True, "memory": "framepack", "schedule": {"entities": ["e1", "e2"], "place": "e3"}},
            ],
        }
        self.assertEqual(assert_matches_plan_sources(doc_returned, 3), [0, 1])

        # 4) Short continuation (prev_played - 39 < 17): prev_scene enters Tier-1 landmark pool -> [0, 1]
        doc_cont_short = {
            "version": 1,
            "boxes": [
                {"id": "c1", "frames": 56, "prompt": "Root.", "seed": 1},
                {"id": "c2", "frames": 39, "prompt": "Prev short.", "seed": 2, "cut": True, "memory": "framepack"},
                {"id": "c3", "frames": 51, "prompt": "Cont.", "seed": 3, "cut": False, "memory": "framepack"},
            ],
        }
        self.assertEqual(assert_matches_plan_sources(doc_cont_short, 2), [0, 1])

        # 5) Long continuation (prev_played - 39 >= 17)
        doc_cont_long = {
            "version": 1,
            "boxes": [
                {"id": "c1", "frames": 56, "prompt": "Root.", "seed": 1},
                {"id": "c2", "frames": 56, "prompt": "Prev long.", "seed": 2, "cut": True, "memory": "framepack"},
                {"id": "c3", "frames": 51, "prompt": "Cont.", "seed": 3, "cut": False, "memory": "framepack"},
            ],
        }
        self.assertEqual(assert_matches_plan_sources(doc_cont_long, 2), [0, 1])

    def test_framepack_and_retimed_performance_and_pure_stdlib_guard(self):
        big_doc = {
            "version": 1,
            "bible": _make_bible(),
            "tracks": [{"id": "v1", "type": "video"}],
            "boxes": [],
        }
        cursor = 0
        for i in range(40):
            speed = 2.0 if i % 4 == 0 else (0.5 if i % 4 == 2 else 1.0)
            frames = 73 if (i == 0 or i % 3 == 0) else 51
            vis = continuity_preflight._retimed_frames(frames, speed)
            big_doc["boxes"].append({
                "id": f"b{i + 1}",
                "track": "v1",
                "start": cursor,
                "frames": frames,
                "speed": speed,
                "prompt": f"Alice walks through the cafe in shot {i + 1}.",
                "seed": i + 1,
                "cut": i == 0 or i % 3 == 0,
                "new_scene": i % 10 == 0,
                "memory": "framepack",
                "schedule": {"entities": ["e1"], "place": "e3" if i % 2 == 0 else "e4"},
            })
            cursor += vis
        rep = continuity_preflight.run_continuity_preflight(big_doc)
        self.assertLess(rep["elapsed_ms"], 25.0)

        with open(continuity_preflight.__file__, encoding="utf-8") as fh:
            src = fh.read()
        self.assertNotIn("import torch", src)
        self.assertNotIn("framepack_memory", src)
        self.assertNotIn("import comfy", src)

    def test_framepack_bucketed_selector_matches_plan_sources_and_edge_cases(self):
        bible = _make_bible()
        bible["entities"].append({
            "id": "e5",
            "kind": "character",
            "name": "Carol",
            "description": "Journalist",
            "pictures": ["image5"],
        })
        bible["entities"][0]["looks"] = [{"from": "b9", "description": "Alice coat", "pictures": ["image6"]}]
        bible["entities"][0]["pins"] = [{"box": "b2", "frame": 10}, {"box": "b10", "frame": 14}]

        # 1) Multi-scene + returning places + exact mid_frame pin override + duplicate-box pins + plate_changes
        boxes = []
        for i in range(16):
            is_new_scene = i in (0, 6, 10, 13)
            place = "e4" if 6 <= i < 10 else "e3"
            ents = [["e1"], ["e2"], ["e1", "e5"], ["e2", "e5"]][i % 4]
            b = {
                "id": f"b{i + 1}",
                "frames": 39 if i % 5 == 0 else 56,
                "prompt": f"Shot {i + 1}{' with @image6' if i == 14 else ''}.",
                "seed": i + 1,
                "cut": i % 3 != 2,
                "new_scene": is_new_scene,
                "memory": "off" if i == 0 else "framepack",
                "plate_changes": ["lighting"] if i == 4 else [],
                "schedule": {"entities": ents, "place": place},
            }
            if i == 15:
                b["memories"] = [
                    {"box": "b12", "frame": 30},
                    {"box": "b12", "frame": 12},
                    {"box": "b14", "frame": 28},
                    {"box": "b14", "frame": 4},
                    {"box": "b3", "frame": 20},
                ]
            boxes.append(b)
        doc_multi = {"version": 1, "bible": bible, "boxes": boxes}
        parsed = rules.parse(json.dumps(doc_multi))
        norm = continuity_preflight.normalize_preflight_timeline(doc_multi)
        layout = continuity_preflight._build_layout(norm)
        scan_index = continuity_preflight._build_scan_index(norm, layout)
        for idx in range(len(boxes)):
            expected: list[int] = []
            if boxes[idx]["memory"] == "framepack":
                for src, _, _ in framepack_memory.plan_sources(parsed, idx):
                    if src not in expected:
                        expected.append(src)
            got_cached = [src for src, _ in continuity_preflight._memory_source_dependencies(norm, layout, idx, None, scan_index)]
            got_standalone = [src for src, _ in continuity_preflight._memory_source_dependencies(norm, layout, idx)]
            self.assertEqual(got_cached, got_standalone)
            if boxes[idx]["memory"] == "framepack":
                self.assertEqual(got_cached, expected, f"Mismatch at idx={idx}")

        # 2) Tracks mode with non-monotonic box array indices (higher array index at earlier track start)
        non_mono_starts = [504, 168, 0, 392, 56, 448, 224, 112, 336, 280]
        non_mono_boxes = [
            {
                "id": f"t{i + 1}",
                "track": "v1",
                "start": start,
                "frames": 56,
                "prompt": f"Track shot {i + 1}.",
                "seed": i + 1,
                "cut": True,
                "new_scene": start in (0, 336),
                "memory": "off" if start == 0 else "framepack",
                "schedule": {"entities": [["e1"], ["e2"], ["e1", "e5"]][i % 3], "place": "e4" if start >= 336 else "e3"},
                "memories": [{"box": "t3", "frame": 28}, {"box": "t5", "frame": 10}, {"box": "t5", "frame": 22}] if start == 504 else [],
            }
            for i, start in enumerate(non_mono_starts)
        ]
        doc_tracks = {"version": 1, "bible": bible, "tracks": [{"id": "v1", "type": "video"}], "boxes": non_mono_boxes}
        parsed_t = rules.parse(json.dumps(doc_tracks))
        norm_t = continuity_preflight.normalize_preflight_timeline(doc_tracks)
        layout_t = continuity_preflight._build_layout(norm_t)
        scan_index_t = continuity_preflight._build_scan_index(norm_t, layout_t)
        for idx in range(len(non_mono_boxes)):
            got_cached = [src for src, _ in continuity_preflight._memory_source_dependencies(norm_t, layout_t, idx, None, scan_index_t)]
            got_standalone = [src for src, _ in continuity_preflight._memory_source_dependencies(norm_t, layout_t, idx)]
            self.assertEqual(got_cached, got_standalone)
            if non_mono_boxes[idx]["memory"] == "framepack":
                expected_t: list[int] = []
                for src, _, _ in framepack_memory.plan_sources(parsed_t, idx):
                    if src not in expected_t:
                        expected_t.append(src)
                self.assertEqual(got_cached, expected_t, f"Tracks mismatch at idx={idx}")

    def test_framepack_500_clip_linear_performance(self):
        bible = {
            "next": 6,
            "entities": [
                {"id": "e1", "kind": "character", "name": "Alice", "description": "Detective", "pictures": ["image1"]},
                {"id": "e2", "kind": "character", "name": "Bob", "description": "Barista", "pictures": ["image2"]},
                {"id": "e3", "kind": "character", "name": "Carol", "description": "Journalist", "pictures": ["image3"]},
                {"id": "e4", "kind": "place", "name": "Cafe", "description": "Coffee shop", "pictures": ["image4"]},
                {"id": "e5", "kind": "place", "name": "Rooftop", "description": "Roof", "pictures": ["image5"]},
            ],
        }
        n = 500
        boxes = [
            {
                "id": f"b{i + 1}",
                "frames": 56,
                "prompt": f"Shot {i + 1} at the cafe.",
                "seed": i + 1,
                "cut": True,
                "new_scene": i == 0,
                "memory": "off" if i == 0 else "framepack",
                "schedule": {"entities": [["e1"], ["e2"], ["e1", "e3"]][i % 3], "place": "e4"},
            }
            for i in range(n)
        ]
        doc = {"version": 1, "bible": bible, "boxes": boxes}
        rep_all = continuity_preflight.run_continuity_preflight(doc)
        self.assertLess(rep_all["elapsed_ms"], 150.0)

        steps = [{"kind": "box", "id": f"b{i + 1}", "number": i + 1} for i in range(n) if i % 2 == 1]
        statuses = {f"b{i + 1}": "pending" for i in range(n)}
        rep_partial = continuity_preflight.run_continuity_preflight(doc, steps=steps, box_statuses=statuses)
        self.assertLess(rep_partial["elapsed_ms"], 250.0)


if __name__ == "__main__":
    unittest.main()
