"""Tests for checkpoint_diff, project_store.get_checkpoint, and GET /h3c/projects/{id}?checkpoint_id=<cid>."""

from __future__ import annotations

import asyncio
import copy
import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from tests.continuity_support import enable_comfy_cpu

enable_comfy_cpu()

import folder_paths  # noqa: E402
from h3_continuity import checkpoint_diff, nodes, project_store, prompt_spec, routes, store, timeline as rules  # noqa: E402
from tests.python.helpers import box, document  # noqa: E402


class CheckpointDiffEngineTest(unittest.TestCase):
    def test_extract_timeline_payload_unwraps_checkpoint_project_and_export_envelopes(self):
        tl = document([box("b1", 39, prompt="Opening shot")])
        cp_env = {
            "checkpoint": {
                "id": "cp_1",
                "name": "Rough cut v1",
                "timeline": tl,
                "active_takes": {"b1": "2026-12-01T00:00:00"},
            }
        }
        unwrapped_cp = checkpoint_diff.extract_timeline_payload(cp_env)
        self.assertEqual(unwrapped_cp["label"], "Rough cut v1")
        self.assertEqual(unwrapped_cp["active_takes"], {"b1": "2026-12-01T00:00:00"})
        self.assertEqual(unwrapped_cp["timeline"]["boxes"][0]["id"], "b1")

        export_env = {
            "format": "h3c-project-json",
            "version": 1,
            "metadata": {"title": "Exported Director Cut"},
            "timeline": {"version": 1, "prompt": "noir", "boxes": [box("b1", 39, prompt="Rain")]},
            "bible": {
                "next": 2,
                "entities": [
                    {
                        "id": "e1",
                        "kind": "character",
                        "name": "Kira",
                        "description": "Lead vocalist in silver jacket",
                        "pictures": ["image1"],
                        "looks": [],
                    }
                ],
            },
        }
        unwrapped_exp = checkpoint_diff.extract_timeline_payload(json.dumps(export_env))
        self.assertEqual(unwrapped_exp["label"], "Exported Director Cut")
        self.assertEqual(unwrapped_exp["timeline"]["bible"]["entities"][0]["name"], "Kira")

    def test_diff_timelines_id_matching_interleaves_removed_and_detects_minimal_reorder(self):
        spec_v1 = prompt_spec.validate_prompt_spec(prompt_spec.normalize_prompt_spec({
            "version": 1,
            "summary": "Kira walks down the neon alley.",
            "shots": [
                {
                    "number": 1,
                    "composition": {"shot_size": "medium shot"},
                    "camera_chain": {"movement": "push in", "speed": "slow"},
                }
            ],
        }))
        spec_v2 = copy.deepcopy(spec_v1)
        spec_v2["summary"] = "Kira runs down the rain-soaked neon alley."
        spec_v2["shots"][0]["camera_chain"]["movement"] = "tracking shot"

        snap = {
            "version": 1,
            "requires": ["structured-prompts-1", "clip-edits-1"],
            "prompt": "35mm anamorphic film",
            "story": {
                "title": "Neon Alley",
                "premise": "Kira searches for the lost tape.",
                "rules": "Keep cyan/amber palette.",
                "continuity_notes": "Jacket stays zipped.",
            },
            "bible": {
                "next": 3,
                "style": {"look": "rainy cyberpunk"},
                "entities": [
                    {
                        "id": "e1",
                        "kind": "character",
                        "name": "Kira",
                        "description": "Silver jacket, dark bob",
                        "pictures": ["image1"],
                        "looks": [],
                    },
                    {
                        "id": "e2",
                        "kind": "prop",
                        "name": "Cassette",
                        "description": "Chrome cassette tape",
                        "pictures": ["image2"],
                        "looks": [],
                    },
                ],
            },
            "audio_clips": [
                {"slot": "audio1", "start": 0.0, "source_start": 0.0, "duration": 8.0, "layer": "music"}
            ],
            "boxes": [
                {
                    "id": "b1",
                    "frames": 56,
                    "cut": True,
                    "prompt": prompt_spec.compile_prompt_spec(spec_v1),
                    "prompt_spec": spec_v1,
                    "seed": 101,
                    "memory": "scene",
                },
                {
                    "id": "b_lost",
                    "frames": 34,
                    "cut": False,
                    "prompt": "Close-up on Kira's boots splashing through a puddle.",
                    "seed": 102,
                    "memory": "scene",
                },
                {
                    "id": "b2",
                    "frames": 56,
                    "cut": True,
                    "prompt": "Wide shot of the arcade entrance.",
                    "seed": 103,
                    "memory": "scene",
                },
                {
                    "id": "b3",
                    "frames": 56,
                    "cut": True,
                    "prompt": "Interior arcade cabinets glowing.",
                    "seed": 104,
                    "memory": "scene",
                },
            ],
            "bridges": [
                {"before": "b2", "frames": 29, "seed": 555, "prompt": "Whip pan to arcade"}
            ],
        }

        # Current:
        # - b3 dragged before b1 (reordered without content edit!)
        # - b1 modified (prompt_spec summary + camera_chain, trim_out, memory)
        # - b_lost removed
        # - b2 unchanged
        # - b_new added at end
        cur = copy.deepcopy(snap)
        cur["story"]["premise"] = "Kira finds the signal inside the arcade."
        cur["bible"]["entities"][0]["description"] = "Silver jacket with neon patch, dark bob"
        cur["bible"]["entities"] = [cur["bible"]["entities"][0]]  # e2 removed
        cur["audio_clips"][0]["duration"] = 12.0

        b1_mod = copy.deepcopy(snap["boxes"][0])
        b1_mod["prompt_spec"] = spec_v2
        b1_mod["prompt"] = prompt_spec.compile_prompt_spec(spec_v2)
        b1_mod["trim_out"] = 48
        b1_mod["memory"] = "cast"
        b2_same = copy.deepcopy(snap["boxes"][2])
        b3_moved = copy.deepcopy(snap["boxes"][3])
        b_new = {
            "id": "b_new",
            "frames": 39,
            "cut": True,
            "new_scene": True,
            "prompt": "Rooftop sunrise finale.",
            "seed": 999,
            "memory": "off",
        }
        cur["boxes"] = [b3_moved, b1_mod, b2_same, b_new]

        diff = checkpoint_diff.diff_timelines(
            cur,
            snap,
            current_active_takes={"b1": "take_v2", "b2": "take_b2"},
            snapshot_active_takes={"b1": "take_v1", "b2": "take_b2"},
        )

        self.assertEqual(diff["match_mode"], "id")
        s = diff["summary"]
        self.assertEqual(s["current_clip_count"], 4)
        self.assertEqual(s["snapshot_clip_count"], 4)
        self.assertEqual(s["clip_count_delta"], 0)
        self.assertEqual(s["added_clips"], 1)
        self.assertEqual(s["removed_clips"], 1)
        self.assertEqual(s["modified_clips"], 1)
        self.assertEqual(s["reordered_clips"], 1)
        self.assertEqual(s["unchanged_clips"], 1)
        self.assertEqual(s["cast_changes"], 2)  # e1 modified + e2 removed
        self.assertEqual(s["story_changes"], 1)  # premise
        self.assertEqual(s["audio_track_changes"], 1)
        self.assertEqual(s["active_take_changes"], 1)
        self.assertTrue(s["has_changes"])

        # Removed clip `b_lost` is interleaved right after `b1`!
        ordered_ids = [(c["box_id"], c["status"]) for c in diff["clips"]]
        self.assertEqual(
            ordered_ids,
            [
                ("b3", "reordered"),
                ("b1", "modified"),
                ("b_lost", "removed"),
                ("b2", "unchanged"),
                ("b_new", "added"),
            ],
        )

        b1_rec = next(c for c in diff["clips"] if c["box_id"] == "b1")
        self.assertEqual(b1_rec["frames_delta"], 48 - 56)
        self.assertTrue(b1_rec["trim_delta"]["changed"])
        self.assertEqual(b1_rec["memory_change"], {"before": "scene", "after": "cast", "pins_changed": False})
        self.assertTrue(b1_rec["prompt_changed"])
        self.assertIn("summary", b1_rec["prompt_diff"]["changed_spec_fields"])
        self.assertIn("shots.camera_chain", b1_rec["prompt_diff"]["changed_spec_fields"])
        self.assertTrue(b1_rec["active_take_changed"])

    def test_diff_timelines_falls_back_to_index_when_box_ids_have_zero_overlap(self):
        cur = document([
            box("fork_1", 39, prompt="Same opening", cut=True),
            box("fork_2", 56, prompt="Updated middle", cut=True),
        ])
        snap = document([
            box("orig_1", 39, prompt="Same opening", cut=True),
            box("orig_2", 39, prompt="Original middle", cut=True),
            box("orig_3", 39, prompt="Deleted ending", cut=True),
        ])
        diff = checkpoint_diff.diff_timelines(cur, snap)
        self.assertEqual(diff["match_mode"], "index")
        self.assertEqual(diff["summary"]["unchanged_clips"], 1)
        self.assertEqual(diff["summary"]["modified_clips"], 1)
        self.assertEqual(diff["summary"]["removed_clips"], 1)
        self.assertEqual(diff["clips"][1]["box_id"], "fork_2")
        self.assertEqual(diff["clips"][1]["snapshot_box_id"], "orig_2")
        self.assertEqual(diff["clips"][1]["frames_delta"], 17)

    def test_apply_selective_restore_reinserts_removed_clips_and_preserves_timeline_invariants(self):
        # Snapshot has [a (56f cut), lost_mid (51f continue), b (51f continue)]
        snap = {
            "version": 1,
            "prompt": "Snapshot shared style",
            "story": {
                "title": "Snapshot Title",
                "premise": "Snapshot Premise",
                "rules": "Snapshot Rules",
                "continuity_notes": "Keep red umbrella",
            },
            "pictures": [
                {"slot": "image17", "file": {"filename": "kira.png", "subfolder": "", "type": "input"}, "title": "Kira"}
            ],
            "bible": {
                "next": 2,
                "entities": [
                    {
                        "id": "e1",
                        "kind": "character",
                        "name": "Kira",
                        "description": "Holding red umbrella in @image17",
                        "pictures": ["image17"],
                        "looks": [{"from": "a", "description": "Raincoat"}],
                        "pins": [{"box": "a", "frame": 10}, {"box": "ghost_box", "frame": 999}],
                    }
                ],
            },
            "boxes": [
                {"id": "a", "frames": 56, "cut": True, "prompt": "Old A prompt", "seed": 1, "memory": "scene"},
                {"id": "lost_mid", "frames": 51, "cut": False, "prompt": "Lost middle @image17", "seed": 2, "memory": "scene"},
                {"id": "b", "frames": 51, "cut": False, "prompt": "Old B prompt", "seed": 3, "memory": "scene"},
            ],
        }

        # Current deleted `lost_mid` and shortened `a` with an off-grid exact length (25f < 39f carry!)
        # while `b` was made a cut with a new prompt we want to keep!
        cur = {
            "version": 1,
            "requires": ["clip-edits-1"],
            "prompt": "Current shared style",
            "story": {
                "title": "Current Title",
                "premise": "Accidental overwrite",
                "rules": "Current Rules",
                "continuity_notes": "",
            },
            "boxes": [
                {"id": "a", "frames": 25, "exact": True, "cut": True, "prompt": "Edited short A", "seed": 1, "memory": "scene"},
                {"id": "b", "frames": 56, "cut": True, "prompt": "Keep my new B prompt!", "seed": 3, "memory": "scene"},
            ],
        }
        cur_before = copy.deepcopy(cur)
        snap_before = copy.deepcopy(snap)

        restored = checkpoint_diff.apply_selective_restore(
            cur,
            snap,
            {
                "clips": [
                    {"box_id": "lost_mid", "mode": "full"},
                ],
                "cast": ["e1"],
                "story": ["premise", "continuity_notes"],
            },
        )

        # Inputs are never mutated
        self.assertEqual(cur, cur_before)
        self.assertEqual(snap, snap_before)

        # `lost_mid` re-inserted between `a` and `b`!
        self.assertEqual([b["id"] for b in restored["boxes"]], ["a", "lost_mid", "b"])
        # Because `a` in current is 25f exact (< 39f carry & drops frames), `lost_mid` was safely upgraded to `cut: True`
        # and snapped to fresh 17k+5 grid (56f) so `rules.parse` & `box_length` have zero carry/drop conflict!
        self.assertTrue(restored["boxes"][1]["cut"])
        self.assertEqual(restored["boxes"][1]["frames"], 56)
        # `b` kept its current prompt untouched!
        self.assertEqual(restored["boxes"][2]["prompt"], "Keep my new B prompt!")
        # Selected story fields restored while unselected `title` stayed `"Current Title"`!
        self.assertEqual(restored["story"]["title"], "Current Title")
        self.assertEqual(restored["story"]["premise"], "Snapshot Premise")
        self.assertEqual(restored["story"]["continuity_notes"], "Keep red umbrella")
        # Cast `e1` restored, dangling `ghost_box` pin pruned, and referenced Studio `image17` copied over!
        self.assertEqual(len(restored["bible"]["entities"]), 1)
        self.assertEqual(restored["bible"]["entities"][0]["pins"], [{"box": "a", "frame": 10}])
        self.assertEqual([p["slot"] for p in restored["pictures"]], ["image17"])

        # Validated by timeline.parse + box_length across all boxes
        parsed = rules.parse(json.dumps(restored))
        for idx in range(len(parsed.boxes)):
            frames, _ = rules.box_length(parsed, idx, 39)
            self.assertGreater(frames, 0)

    def test_apply_selective_restore_prompt_only_and_track_mode_overlap_safety(self):
        spec = prompt_spec.validate_prompt_spec(prompt_spec.normalize_prompt_spec({
            "version": 1,
            "summary": "Structured drone shot over harbor.",
            "shots": [{"number": 1, "camera_chain": {"movement": "drone aerial"}}],
        }))
        snap = {
            "version": 1,
            "requires": ["structured-prompts-1", "timeline-tracks-1"],
            "tracks": [{"id": "v1", "type": "video", "name": "Video 1"}],
            "boxes": [
                {
                    "id": "c1",
                    "track": "v1",
                    "start": 0,
                    "frames": 90,
                    "cut": True,
                    "prompt": prompt_spec.compile_prompt_spec(spec),
                    "prompt_spec": spec,
                    "seed": 10,
                },
                {
                    "id": "c_deleted",
                    "track": "v1",
                    "start": 90,
                    "frames": 73,
                    "cut": True,
                    "prompt": "Harbor crane insert.",
                    "seed": 20,
                },
                {
                    "id": "c2",
                    "track": "v1",
                    "start": 163,
                    "frames": 56,
                    "cut": True,
                    "prompt": "Dockside dialogue.",
                    "seed": 30,
                },
            ],
        }
        # Current has tracks without structured-prompts-1, c1 shortened to 56f with plain prompt, c2 pulled back to start=56
        cur = {
            "version": 1,
            "requires": ["timeline-tracks-1"],
            "tracks": [{"id": "v1", "type": "video", "name": "Video 1"}],
            "boxes": [
                {"id": "c1", "track": "v1", "start": 0, "frames": 56, "cut": True, "prompt": "Plain draft", "seed": 99},
                {"id": "c2", "track": "v1", "start": 56, "frames": 56, "cut": True, "prompt": "Dockside v2", "seed": 30},
            ],
        }

        restored = checkpoint_diff.apply_selective_restore(
            cur,
            snap,
            {
                "clips": [
                    {"box_id": "c1", "mode": "prompt_only"},
                    {"box_id": "c_deleted", "mode": "full"},
                ]
            },
        )
        # c1 kept its 56f length & seed=99, got structured prompt_spec, and `structured-prompts-1` was added to requires!
        self.assertEqual(restored["boxes"][0]["frames"], 56)
        self.assertEqual(restored["boxes"][0]["seed"], 99)
        self.assertIn("prompt_spec", restored["boxes"][0])
        self.assertIn("structured-prompts-1", restored["requires"])
        # c_deleted inserted at start=56 (73f -> ends at 129), shifting c2 cleanly to start=129 with ZERO overlap!
        self.assertEqual([b["id"] for b in restored["boxes"]], ["c1", "c_deleted", "c2"])
        self.assertEqual(restored["boxes"][1]["start"], 56)
        self.assertEqual(restored["boxes"][2]["start"], 56 + 73)
        rules.parse(json.dumps(restored))

    def test_audio_through_bridges_feature_token_and_box_windows_by_box_pruning(self):
        cur = {
            "version": 1,
            "requires": ["box-audio-windows-1", "audio-through-bridges-1"],
            "prompt": "",
            "audio_clips": [
                {
                    "slot": "audio1",
                    "start": 0.0,
                    "source_start": 0.0,
                    "duration": 6.0,
                    "layer": "music",
                    "through_bridges": True,
                    "box_windows": {
                        "version": 1,
                        "source": {"source": "audio1"},
                        "placement": {"start": 0.0, "source_start": 0.0, "duration": 6.0},
                        "by_box": {
                            "b1": {"offset": 0.0, "source_start": 0.0, "duration": 2.0},
                            "b_deleted": {"offset": 0.0, "source_start": 2.0, "duration": 1.5},
                        },
                    },
                }
            ],
            "boxes": [
                {"id": "b1", "frames": 56, "cut": True, "prompt": "Live shot 1", "seed": 1},
            ],
        }
        snap = {
            "version": 1,
            "prompt": "",
            "boxes": [
                {"id": "b1", "frames": 56, "cut": True, "prompt": "Restored shot 1", "seed": 1},
                {"id": "b_deleted", "frames": 39, "cut": True, "prompt": "Deleted shot 2", "seed": 2},
            ],
        }

        restored = checkpoint_diff.apply_selective_restore(
            cur,
            snap,
            {"clips": [{"box_id": "b1", "mode": "prompt_only"}]},
        )
        self.assertIn("audio-through-bridges-1", restored["requires"])
        self.assertIn("box-audio-windows-1", restored["requires"])
        self.assertNotIn("through-bridges-audio-1", restored["requires"])

        bw = restored["audio_clips"][0]["box_windows"]
        self.assertEqual(bw["version"], 1)
        self.assertEqual(bw["placement"], {"start": 0.0, "source_start": 0.0, "duration": 6.0})
        self.assertEqual(list(bw["by_box"].keys()), ["b1"])
        rules.parse(json.dumps(restored))

    def test_video_layers_switch_remaps_colliding_ids_and_clamps_shortened_cuts(self):
        # 1. Layer ID collision with both an existing layer ID (`shared_v2`) and a later box ID (`later_box`)
        cur = {
            "version": 1,
            "requires": ["video-layers-1"],
            "prompt": "",
            "boxes": [
                {
                    "id": "b1",
                    "frames": 56,
                    "cut": True,
                    "prompt": "Base A",
                    "seed": 1,
                    "layers": [
                        {"id": "shared_v2", "seed": 11, "prompt": "Angle A2", "memory": "scene"},
                    ],
                    "switch": {
                        "fade": 6,
                        "sound": "shared_v2",
                        "cuts": [{"at": 24, "to": "shared_v2"}],
                    },
                },
                {
                    "id": "later_box",
                    "frames": 56,
                    "cut": True,
                    "prompt": "Keep stable box ID later_box",
                    "seed": 3,
                },
            ],
        }
        snap = {
            "version": 1,
            "requires": ["video-layers-1"],
            "prompt": "",
            "boxes": [
                copy.deepcopy(cur["boxes"][0]),
                {
                    "id": "b_stack",
                    "frames": 56,
                    "cut": True,
                    "prompt": "Removed stacked clip",
                    "seed": 2,
                    "layers": [
                        {"id": "shared_v2", "seed": 21, "prompt": "Colliding layer 1", "memory": "scene"},
                        {"id": "later_box", "seed": 22, "prompt": "Colliding with later box ID", "memory": "off"},
                    ],
                    "switch": {
                        "fade": 4,
                        "sound": "shared_v2",
                        "cuts": [
                            {"at": 18, "to": "shared_v2"},
                            {"at": 36, "to": "later_box"},
                        ],
                        "align": {
                            "shared_v2": {"x": 0.0, "y": 0.0, "scale": 1.05},
                            "later_box": {"x": 2.0, "y": -1.0, "scale": 1.0},
                        },
                    },
                },
                copy.deepcopy(cur["boxes"][1]),
            ],
        }

        restored = checkpoint_diff.apply_selective_restore(
            cur,
            snap,
            {"clips": [{"box_id": "b_stack", "mode": "full"}]},
        )
        # `later_box` kept its stable box ID while `b_stack`'s colliding layers reminted cleanly
        self.assertEqual([b["id"] for b in restored["boxes"]], ["b1", "b_stack", "later_box"])
        reminted_lids = [lyr["id"] for lyr in restored["boxes"][1]["layers"]]
        self.assertEqual(reminted_lids, ["shared_v2_2", "later_box_2"])
        sw = restored["boxes"][1]["switch"]
        self.assertEqual(sw["sound"], "shared_v2_2")
        self.assertEqual([c["to"] for c in sw["cuts"]], ["shared_v2_2", "later_box_2"])
        self.assertEqual(set(sw["align"].keys()), {"shared_v2_2", "later_box_2"})
        rules.parse(json.dumps(restored))

        # 2. Zero-ID-overlap fork full restore remaps main box ID in `switch` AND clamps out-of-room swaps
        cur_fork = {
            "version": 1,
            "prompt": "",
            "boxes": [
                {"id": "cur_short", "frames": 39, "cut": True, "prompt": "Live fork", "seed": 1},
            ],
        }
        snap_fork = {
            "version": 1,
            "requires": ["video-layers-1"],
            "prompt": "",
            "boxes": [
                {
                    "id": "snap_orig",
                    "frames": 10,
                    "exact": True,
                    "cut": True,
                    "prompt": "Short exact stacked clip with out-of-range swaps",
                    "seed": 9,
                    "layers": [
                        {"id": "snap_orig_v2", "seed": 91, "prompt": "Alt angle", "memory": "off"},
                    ],
                    "switch": {
                        "fade": 12,
                        "sound": "snap_orig",
                        "cuts": [
                            {"at": 40, "to": "snap_orig_v2"},
                            {"at": 75, "to": "snap_orig"},
                        ],
                        "align": {"snap_orig": {"x": 0.0, "y": 0.0, "scale": 1.0}},
                    },
                }
            ],
        }
        restored_fork = checkpoint_diff.apply_selective_restore(
            cur_fork,
            snap_fork,
            {"clips": [{"box_id": "cur_short", "mode": "full"}]},
        )
        fork_box = restored_fork["boxes"][0]
        self.assertEqual(fork_box["id"], "cur_short")
        self.assertEqual(fork_box["switch"]["sound"], "cur_short")
        self.assertEqual([c["to"] for c in fork_box["switch"]["cuts"]], ["snap_orig_v2", "cur_short"])
        self.assertIn("cur_short", fork_box["switch"]["align"])
        self.assertLessEqual(fork_box["switch"]["fade"], 4)
        rules.parse(json.dumps(restored_fork))

    def test_cast_tag_fallback_updates_existing_entity_in_place_preserving_id_and_box_links(self):
        cur = {
            "version": 1,
            "prompt": "",
            "bible": {
                "next": 6,
                "entities": [
                    {
                        "id": "e5",
                        "kind": "character",
                        "name": "Kira",
                        "description": "Drifted live Kira description",
                        "pictures": [],
                        "looks": [],
                    }
                ],
            },
            "boxes": [
                {
                    "id": "b1",
                    "frames": 56,
                    "cut": True,
                    "prompt": "<Subject 1> sings.",
                    "seed": 1,
                    "memory": "cast",
                    "schedule": {"entities": ["e5"], "place": None},
                    "cast": {"<Subject 1>": "e5"},
                }
            ],
        }
        snap = {
            "version": 1,
            "prompt": "",
            "pictures": [
                {"slot": "image17", "file": {"filename": "kira.png", "subfolder": "", "type": "input"}, "title": "Kira"}
            ],
            "bible": {
                "next": 3,
                "entities": [
                    {
                        "id": "e1",
                        "kind": "character",
                        "name": "Kira",
                        "description": "Golden fork Kira @image17",
                        "pictures": ["image17"],
                        "looks": [],
                    },
                    {
                        "id": "e2",
                        "kind": "prop",
                        "name": "Microphone",
                        "description": "Vintage chrome mic",
                        "pictures": [],
                        "looks": [],
                    },
                ],
            },
            "boxes": [
                {"id": "s1", "frames": 56, "cut": True, "prompt": "<Subject 1> sings.", "seed": 1},
            ],
        }

        diff = checkpoint_diff.diff_timelines(cur, snap)
        kira_diff = next(e for e in diff["cast"]["entities"] if e["name"] == "Kira")
        self.assertEqual(kira_diff["status"], "modified")
        self.assertEqual(kira_diff["entity_id"], "e5")
        self.assertEqual(kira_diff["snapshot_entity_id"], "e1")

        # Cherry-picking by snapshot entity ID `e1` (what the UI checkbox emits) updates `e5` in-place without duplicating
        restored_single = checkpoint_diff.apply_selective_restore(cur, snap, {"cast": ["e1"]})
        self.assertEqual([e["id"] for e in restored_single["bible"]["entities"]], ["e5"])
        self.assertEqual(restored_single["bible"]["entities"][0]["name"], "Kira")
        self.assertEqual(restored_single["bible"]["entities"][0]["description"], "Golden fork Kira @image17")
        self.assertEqual(restored_single["boxes"][0]["schedule"]["entities"], ["e5"])
        self.assertEqual(restored_single["boxes"][0]["cast"], {"<Subject 1>": "e5"})
        self.assertEqual([p["slot"] for p in restored_single["pictures"]], ["image17"])
        rules.parse(json.dumps(restored_single))

        # Cherry-picking `cast: True` updates `e5` in-place AND appends `e2` (total 2 entities, zero duplicates)
        restored_all = checkpoint_diff.apply_selective_restore(cur, snap, {"cast": True})
        self.assertEqual([(e["id"], e["name"]) for e in restored_all["bible"]["entities"]], [("e5", "Kira"), ("e2", "Microphone")])
        self.assertEqual(restored_all["boxes"][0]["schedule"]["entities"], ["e5"])
        rules.parse(json.dumps(restored_all))


class ProjectStoreGetCheckpointRouteTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="h3c-cp-diff-store-")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.output_dir = self.root / "output"
        self.sequences_dir = self.output_dir / "h3_sequences"
        self.user_dir = self.root / "user"
        self.system_dir = self.user_dir / "__system"
        self.sequences_dir.mkdir(parents=True, exist_ok=True)
        self.system_dir.mkdir(parents=True, exist_ok=True)

        self.addCleanup(mock.patch.stopall)
        mock.patch.object(
            folder_paths,
            "get_system_user_directory",
            side_effect=lambda name="system": str(self.system_dir / name),
        ).start()
        mock.patch.object(folder_paths, "get_user_directory", return_value=str(self.user_dir)).start()
        mock.patch.object(folder_paths, "get_output_directory", return_value=str(self.output_dir)).start()
        mock.patch.object(nodes, "sequences_root", return_value=str(self.sequences_dir)).start()
        mock.patch("h3_continuity.takes.busy", return_value=False).start()

    def test_get_checkpoint_and_project_load_query_param(self):
        seq_folder = str(self.sequences_dir / "seq_diff")
        os.makedirs(seq_folder, exist_ok=True)
        store.write_manifest(
            seq_folder,
            {
                "version": 1,
                "name": "seq_diff",
                "segments": [
                    {
                        "index": 1,
                        "stem": "001",
                        "frames": 39,
                        "created": "2026-12-10T12:00:00",
                        "timeline": {"box": "b1", "seed": 7},
                    }
                ],
                "takes": [],
            },
        )

        tl_cp = document([box("b1", 39, prompt="Checkpoint v1"), box("b2", 56, prompt="Deleted later", cut=True)])
        tl_live = document([box("b1", 39, prompt="Live v2")])

        project_store.save_current("proj-diff", title="Diff Test", sequence="seq_diff", timeline=tl_live)
        saved_cp = project_store.save_checkpoint("proj-diff", "Cut v1", timeline=tl_cp, sequence="seq_diff")
        cid = saved_cp["id"]

        # Direct project_store.get_checkpoint validation
        fetched = project_store.get_checkpoint("proj-diff", cid)
        self.assertEqual(fetched["id"], cid)
        self.assertEqual(fetched["project_id"], "proj-diff")
        self.assertEqual(fetched["name"], "Cut v1")
        self.assertEqual(fetched["sequence"], "seq_diff")
        self.assertEqual(len(fetched["timeline"]["boxes"]), 2)
        self.assertEqual(fetched["active_takes"], {"b1": "2026-12-10T12:00:00"})

        # Mutating returned dict does not mutate subsequent loads
        fetched["timeline"]["boxes"].clear()
        self.assertEqual(len(project_store.get_checkpoint("proj-diff", cid)["timeline"]["boxes"]), 2)

        with self.assertRaises(KeyError):
            project_store.get_checkpoint("proj-diff", "cp_missing")
        with self.assertRaises(ValueError):
            project_store.get_checkpoint("proj-diff", "../bad")

        # Cross-project isolation
        project_store.save_current("proj-other", title="Other", sequence="seq_other", timeline=tl_live)
        with self.assertRaises(KeyError):
            project_store.get_checkpoint("proj-other", cid)

        # Route handler GET /h3c/projects/{id} WITH and WITHOUT ?checkpoint_id=
        async def _call_load(pid: str, query: dict):
            req = SimpleNamespace(match_info={"id": pid}, query=query)
            resp = await routes.project_load(req)
            return resp.status, json.loads(resp.text)

        status_plain, body_plain = asyncio.run(_call_load("proj-diff", {}))
        self.assertEqual(status_plain, 200)
        self.assertNotIn("checkpoint", body_plain)
        self.assertEqual(body_plain["project"]["id"], "proj-diff")
        self.assertEqual(len(body_plain["checkpoints"]), 1)

        status_cp, body_cp = asyncio.run(_call_load("proj-diff", {"checkpoint_id": cid}))
        self.assertEqual(status_cp, 200)
        self.assertIn("checkpoint", body_cp)
        self.assertEqual(body_cp["checkpoint"]["id"], cid)
        self.assertEqual(len(body_cp["checkpoint"]["timeline"]["boxes"]), 2)

        status_404, body_404 = asyncio.run(_call_load("proj-diff", {"checkpoint_id": "cp_does_not_exist"}))
        self.assertEqual(status_404, 404)
        self.assertIn("not found", body_404["error"])

        status_400, body_400 = asyncio.run(_call_load("proj-diff", {"checkpoint_id": "../bad"}))
        self.assertEqual(status_400, 400)
        self.assertIn("Invalid checkpoint_id", body_400["error"])


class CheckpointDiffAndCherryPickRouteTest(unittest.IsolatedAsyncioTestCase):
    async def test_checkpoint_diff_and_cherry_pick_routes_end_to_end(self) -> None:
        import sqlite3
        import tempfile
        from unittest import mock
        from h3_continuity import project_store, routes

        class _Req:
            def __init__(self, match_info, body=None):
                self.match_info = match_info
                self._body = body
                self.can_read_body = body is not None

            async def json(self):
                if isinstance(self._body, Exception):
                    raise self._body
                return self._body

        tl_v1 = {
            "version": 1,
            "prompt": "Shared v1",
            "story": {"title": "Film v1", "premise": "Original premise"},
            "boxes": [
                {"id": "b1", "frames": 56, "cut": True, "seed": 11, "prompt": "Original opening shot"},
                {"id": "b2", "frames": 56, "cut": True, "seed": 22, "prompt": "Original second shot"},
            ],
        }
        tl_v2 = {
            "version": 1,
            "prompt": "Shared v2",
            "story": {"title": "Film v2", "premise": "Edited premise"},
            "boxes": [
                {"id": "b1", "frames": 56, "cut": True, "seed": 99, "prompt": "Edited opening shot"},
                {"id": "b2", "frames": 56, "cut": True, "seed": 22, "prompt": "Original second shot"},
            ],
        }

        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(project_store, "projects_root", return_value=tmp):
                project_store.save_current("p_cp", title="CP Project", sequence="cp_seq", timeline=tl_v1)
                cp = project_store.save_checkpoint("p_cp", "Baseline v1", timeline=tl_v1, sequence="cp_seq")
                cid = cp["id"]
                saved_v2 = project_store.save_current("p_cp", title="CP Project", sequence="cp_seq", timeline=tl_v2)
                rev_v2 = saved_v2["revision"]

                # 1. Diff route returns structured diff between current v2 and checkpoint v1
                resp_diff = await routes.project_checkpoint_diff(_Req({"id": "p_cp", "cid": cid}, {}))
                self.assertEqual(resp_diff.status, 200)
                diff_data = json.loads(resp_diff.body.decode("utf-8"))
                self.assertTrue(diff_data["ok"])
                self.assertEqual(diff_data["checkpoint_id"], cid)
                b1_entry = next(c for c in diff_data["diff"]["clips"] if c["box_id"] == "b1")
                self.assertTrue(b1_entry["prompt_changed"])

                # 2. Cherry-pick dry run (save=False): restores b1 prompt_only without mutating stored project
                resp_dry = await routes.project_checkpoint_cherry_pick(
                    _Req(
                        {"id": "p_cp", "cid": cid},
                        {"selection": {"clips": [{"box_id": "b1", "mode": "prompt_only"}]}, "save": False},
                    )
                )
                self.assertEqual(resp_dry.status, 200)
                dry_data = json.loads(resp_dry.body.decode("utf-8"))
                self.assertFalse(dry_data["saved"])
                self.assertEqual(dry_data["timeline"]["boxes"][0]["prompt"], "Original opening shot")
                self.assertEqual(dry_data["timeline"]["boxes"][0]["seed"], 99)  # settings untouched!
                self.assertEqual(project_store.load_current("p_cp")["timeline"]["boxes"][0]["prompt"], "Edited opening shot")

                # 3. Cherry-pick persisted (save=True) + 409 conflict on stale expected_revision
                resp_409 = await routes.project_checkpoint_cherry_pick(
                    _Req(
                        {"id": "p_cp", "cid": cid},
                        {
                            "selection": {"clips": [{"id": "b1", "mode": "prompt_only"}]},
                            "save": True,
                            "expected_revision": rev_v2 + 10,
                        },
                    )
                )
                self.assertEqual(resp_409.status, 409)

                resp_save = await routes.project_checkpoint_cherry_pick(
                    _Req(
                        {"id": "p_cp", "cid": cid},
                        {
                            "selection": {"clips": [{"id": "b1", "mode": "prompt_only"}]},
                            "save": True,
                            "expected_revision": rev_v2,
                        },
                    )
                )
                self.assertEqual(resp_save.status, 200)
                save_data = json.loads(resp_save.body.decode("utf-8"))
                self.assertTrue(save_data["saved"])
                self.assertEqual(project_store.load_current("p_cp")["timeline"]["boxes"][0]["prompt"], "Original opening shot")

                # 4. 404 on missing checkpoint and 503 on SQLite error
                resp_404 = await routes.project_checkpoint_diff(_Req({"id": "p_cp", "cid": "missing_cp"}, {}))
                self.assertEqual(resp_404.status, 404)
                with mock.patch.object(project_store, "load_current", side_effect=sqlite3.OperationalError("database is locked")):
                    resp_503_diff = await routes.project_checkpoint_diff(_Req({"id": "p_cp", "cid": cid}, {}))
                    resp_503_cp = await routes.project_checkpoint_cherry_pick(
                        _Req({"id": "p_cp", "cid": cid}, {"selection": {"story": True}})
                    )
                    self.assertEqual(resp_503_diff.status, 503)
                    self.assertEqual(resp_503_cp.status, 503)


if __name__ == "__main__":
    unittest.main()
