"""Unit tests for Zero-GPU AI Rough-Cut Pacing Analyzer & Non-Destructive Trim Advisor."""

from __future__ import annotations

import copy
import json
import unittest

from h3_continuity import timeline as timeline_rules
from h3_continuity.pacing_rough_cut import (
    DEFAULT_SPEECH_PAD_FRAMES,
    analyze_sequence_pacing,
    apply_rough_cut_trims,
    summarize_selected_trims,
)


class PacingRoughCutTest(unittest.TestCase):
    def test_empty_and_balanced_sequence_produce_zero_false_positives(self):
        empty = analyze_sequence_pacing({"boxes": []})
        self.assertEqual(empty["total_frames"], 0)
        self.assertEqual(empty["opportunities"], [])
        self.assertEqual(empty["pacing_metrics"]["clip_count"], 0)

        balanced = {
            "prompt": "Clean dialogue scene.",
            "boxes": [
                {"id": "c1", "frames": 73, "cut": True, "new_scene": True, "prompt": "Shot 1"},
                {"id": "c2", "frames": 73, "cut": True, "prompt": "Shot 2"},
                {"id": "c3", "frames": 73, "cut": True, "prompt": "Shot 3"},
            ],
        }
        res = analyze_sequence_pacing(balanced)
        self.assertEqual(res["total_frames"], 219)
        self.assertEqual(res["total_frames_saved"], 0)
        self.assertEqual(res["opportunities"], [])
        self.assertEqual(res["pacing_outliers"], [])
        self.assertEqual(res["pacing_metrics"]["shot_count"], 3)
        self.assertEqual(res["pacing_metrics"]["cut_count"], 2)
        self.assertAlmostEqual(res["pacing_metrics"]["asl_frames"], 73.0)
        # 2 cuts over 219/24 = 9.125s -> 13.15 cuts/min
        self.assertAlmostEqual(res["pacing_metrics"]["cuts_per_minute"], 13.15)

    def test_opening_seam_freeze_on_cut_vs_continuing_clip_protection(self):
        state = {
            "boxes": [
                {"id": "c1", "frames": 73, "cut": True, "new_scene": True, "prompt": "Establish"},
                {"id": "c2", "frames": 73, "cut": True, "prompt": "Cut with seam freeze"},
                {"id": "c3", "frames": 68, "cut": False, "prompt": "Continuing clip with freeze flag"},
            ],
        }
        status = {
            "ok": True,
            "boxes": [
                {"id": "c1", "status": "done", "check": {"holds": []}},
                {
                    "id": "c2",
                    "status": "done",
                    "check": {
                        "continuity": {
                            "seam_freeze": {"frozen": True, "head_duplicate": True},
                            "speed_ratio": {"ratio": 0.35, "flagged": True},
                        },
                        "holds": [{"start_ms": 0, "frames": 8, "join": False}],
                    },
                },
                {
                    "id": "c3",
                    "status": "done",
                    "check": {
                        "seam_freeze": True,
                        "holds": [{"start_ms": 0, "frames": 10, "join": True}],
                    },
                },
            ],
        }
        res = analyze_sequence_pacing(state, status)
        by_id = {c["box_id"]: c for c in res["clips"]}

        # c2 is a cut clip: seam_freeze + sluggish speed_ratio + 8f opening hold -> +8f trim_in
        self.assertEqual(by_id["c2"]["head_trim_frames"], 8)
        self.assertEqual(by_id["c2"]["suggested_trim_in"], 8)
        self.assertIn("seam_freeze", by_id["c2"]["reasons"])

        # c3 is a continuing clip (cut=False): opening trim_in MUST be blocked to keep seamless continuation
        self.assertEqual(by_id["c3"]["head_blocked_reason"], "continuing_clip_head")
        self.assertEqual(by_id["c3"]["head_trim_frames"], 0)
        self.assertEqual(by_id["c3"]["suggested_trim_in"], 0)

        # Stale check metrics are ignored cleanly
        stale_status = copy.deepcopy(status)
        stale_status["boxes"][1]["check"]["stale"] = True
        res_stale = analyze_sequence_pacing(state, stale_status)
        self.assertEqual(res_stale["opportunities"], [])

    def test_speech_word_boundaries_never_clipped_and_respect_configurable_pad(self):
        # Clip 1: 90f (exact=True -> 90f = 3.75s). Spoken words run from 0.75s (frame 18) to 2.00s (frame 48).
        # Even if visual holds claim [0..22) and [45..90), speech protection must clamp to [18-pad .. 48+pad]!
        state = {
            "boxes": [
                {"id": "c1", "frames": 90, "exact": True, "cut": True, "new_scene": True, "prompt": "Line"},
            ],
            "audio_clips": [
                {"slot": "audio1", "start": 0.0, "source_start": 10.0, "duration": 4.0},
            ],
            "timed_text": {
                "version": 1,
                "enabled": True,
                "sync_audio": True,
                "audio_slot": "audio1",
                "start": 0.0,
                "source_start": 0.0,
                "duration": 4.0,
                "cues": [{"id": "cue1", "start": 10.2, "end": 13.5, "text": "Wait right now"}],
                "words": [
                    {"id": "w1", "start": 10.75, "end": 11.20, "text": "Wait"},
                    {"id": "w2", "start": 11.25, "end": 11.60, "text": "right"},
                    {"id": "w3", "start": 11.65, "end": 12.00, "text": "now"},
                ],
            },
        }
        status = {
            "ok": True,
            "boxes": [
                {
                    "id": "c1",
                    "status": "done",
                    "check": {
                        "seam_freeze": True,
                        "holds": [
                            {"start_frame": 0, "frames": 24},
                            {"start_frame": 44, "frames": 46},
                        ],
                    },
                }
            ],
        }

        res_default = analyze_sequence_pacing(state, status)
        self.assertEqual(res_default["speech_pad_frames"], DEFAULT_SPEECH_PAD_FRAMES)
        clip_def = res_default["clips"][0]
        self.assertEqual(clip_def["first_speech_frame"], 18)
        self.assertEqual(clip_def["last_speech_frame"], 48)
        # Default speech_pad_frames = 4 -> trim_in <= 14, trim_out >= 52
        self.assertEqual(clip_def["suggested_trim_in"], 14)
        self.assertEqual(clip_def["suggested_trim_out"], 52)
        self.assertIn("pre_speech_dead_air", clip_def["reasons"])
        self.assertIn("post_dialogue_dead_air", clip_def["reasons"])

        # Custom speech_pad_frames = 8 -> trim_in <= 10, trim_out >= 56
        res_pad8 = analyze_sequence_pacing(state, status, speech_pad_frames=8)
        clip_pad8 = res_pad8["clips"][0]
        self.assertEqual(clip_pad8["suggested_trim_in"], 10)
        self.assertEqual(clip_pad8["suggested_trim_out"], 56)

    def test_downstream_continue_respects_17f_carry_and_avoids_conflicts(self):
        # Case A: Downstream continuing clip c2 is RENDERED -> c1 tail trim is locked to preserve zero-GPU carry.
        state = {
            "boxes": [
                {"id": "c1", "frames": 90, "cut": True, "new_scene": True, "prompt": "Part 1"},
                {"id": "c2", "frames": 68, "cut": False, "prompt": "Part 2 continues Part 1"},
            ],
        }
        rendered_status = {
            "ok": True,
            "boxes": [
                {
                    "id": "c1",
                    "status": "done",
                    "video": {"file": "c1.mp4", "frames": 90},
                    "check": {"holds": [{"start_frame": 40, "frames": 50}]},
                },
                {
                    "id": "c2",
                    "status": "done",
                    "video": {"file": "c2.mp4", "frames": 68},
                },
            ],
        }
        res_locked = analyze_sequence_pacing(state, rendered_status, context_frames=39)
        c1_locked = res_locked["clips"][0]
        self.assertEqual(c1_locked["tail_blocked_reason"], "rendered_downstream_continuation")
        self.assertEqual(c1_locked["tail_trim_frames"], 0)
        self.assertEqual(c1_locked["suggested_trim_out"], 90)

        # Case B: Downstream continuing clip c2 is UNRENDERED, and c1 has both opening freeze and huge trailing hold.
        # Visible frames after trim MUST stay >= max(17, context_frames=39) so carry_conflict never triggers!
        unrendered_status = {
            "ok": True,
            "boxes": [
                {
                    "id": "c1",
                    "status": "done",
                    "video": {"file": "c1.mp4", "frames": 90},
                    "check": {
                        "seam_freeze": True,
                        "holds": [
                            {"start_frame": 0, "frames": 25},
                            {"start_frame": 30, "frames": 60},
                        ],
                    },
                },
                {"id": "c2", "status": "pending"},
            ],
        }
        res_unrendered = analyze_sequence_pacing(state, unrendered_status, context_frames=39)
        c1_unren = res_unrendered["clips"][0]
        self.assertGreaterEqual(c1_unren["suggested_visible_frames"], 39)

        applied = apply_rough_cut_trims(state, res_unrendered["opportunities"])
        parsed_tl = timeline_rules.parse(json.dumps(applied["timeline"]))
        self.assertEqual(timeline_rules.carry_conflict(parsed_tl, 1, 39), "")
        # Verify box_length raises zero drop_conflict as well
        frames_2, carried_2 = timeline_rules.box_length(parsed_tl, 1, 39)
        self.assertEqual((frames_2, carried_2), (68, 39))

    def test_active_patches_and_bridges_are_protected(self):
        state = {
            "boxes": [
                {
                    "id": "c1",
                    "frames": 90,
                    "exact": True,
                    "cut": True,
                    "new_scene": True,
                    "patches": [
                        {"id": "p1", "kind": "ai_chunk", "in_frame": 10, "out_frame": 78, "bypass": False},
                    ],
                },
                {"id": "c2", "frames": 90, "exact": True, "cut": True},
            ],
            "bridges": [
                {"before": "c2", "mode": "insert", "frames": 29, "bypass": False},
            ],
        }
        status = {
            "ok": True,
            "boxes": [
                {
                    "id": "c1",
                    "status": "done",
                    "check": {
                        "seam_freeze": True,
                        "holds": [{"start_frame": 0, "frames": 22}, {"start_frame": 60, "frames": 30}],
                    },
                },
                {
                    "id": "c2",
                    "status": "done",
                    "check": {"seam_freeze": True, "holds": [{"start_frame": 0, "frames": 20}]},
                },
            ],
        }
        res = analyze_sequence_pacing(state, status)
        by_id = {c["box_id"]: c for c in res["clips"]}

        # c1 opening trim clamped to patch in_frame (10); closing edge blocked by outgoing active bridge into c2!
        self.assertEqual(by_id["c1"]["suggested_trim_in"], 10)
        self.assertEqual(by_id["c1"]["tail_blocked_reason"], "active_outgoing_bridge")
        self.assertEqual(by_id["c1"]["suggested_trim_out"], 90)

        # c2 opening edge blocked by incoming active bridge (29f insert bridge shifts movie_start_frame to 90+29=119)
        self.assertEqual(by_id["c2"]["head_blocked_reason"], "active_incoming_bridge")
        self.assertEqual(by_id["c2"]["suggested_trim_in"], 0)
        self.assertEqual(by_id["c2"]["movie_start_frame"], 119)

    def test_pacing_rhythm_outliers_and_selected_summary_and_timeline_dataclass(self):
        state = {
            "boxes": [
                {"id": "s1c1", "frames": 56, "cut": True, "new_scene": True},
                {"id": "s1c2", "frames": 56, "cut": True},
                {"id": "s1c3", "frames": 56, "cut": True},
                # Silent dragging outlier: 158f vs 56f scene median (2.82x > 2.2x)
                {"id": "s1c4", "frames": 158, "cut": True},
                # Scene 2 with dialogue-protected outlier
                {"id": "s2c1", "frames": 56, "cut": True, "new_scene": True},
                {"id": "s2c2", "frames": 56, "cut": True},
                {"id": "s2c3", "frames": 158, "cut": True},
            ],
            "timed_text": [
                # Scene 1 ends at 56*3 + 158 = 326f; Scene 2 s2c3 starts at 326 + 112 = 438f (18.25s) to 596f (24.833s)
                {"start": 18.30, "end": 24.75, "text": "Continuous monologue across entire outlier shot"},
            ],
        }
        res = analyze_sequence_pacing(state)
        self.assertEqual(len(res["scenes"]), 2)
        self.assertEqual(res["pacing_metrics"]["outlier_count"], 2)

        outliers = {o["box_id"]: o for o in res["pacing_outliers"]}
        self.assertIn("s1c4", outliers)
        self.assertIn("s2c3", outliers)
        self.assertTrue(outliers["s1c4"]["trimmable"])
        self.assertGreater(outliers["s1c4"]["frames_saved"], 0)
        # s2c3 has active dialogue spanning its full duration -> never clipped!
        self.assertFalse(outliers["s2c3"]["trimmable"])
        self.assertEqual(outliers["s2c3"]["frames_saved"], 0)

        # Subset selection summary
        none_sel = summarize_selected_trims(res, set())
        self.assertEqual(none_sel["frames_saved"], 0)
        all_sel = summarize_selected_trims(res, None)
        self.assertEqual(all_sel["frames_saved"], res["total_frames_saved"])

        # Parsed Timeline dataclass compatibility
        clean_for_parse = copy.deepcopy(state)
        clean_for_parse.pop("timed_text", None)
        parsed_obj = timeline_rules.parse(json.dumps(clean_for_parse))
        res_from_obj = analyze_sequence_pacing(parsed_obj)
        res_from_dict = analyze_sequence_pacing(clean_for_parse)
        self.assertEqual(res_from_obj["opportunities"], res_from_dict["opportunities"])

    def test_multitrack_freeze_and_loop_to_start_guards(self):
        state = {
            "tracks": [
                {"id": "v1", "type": "video", "name": "V1"},
                {"id": "v2", "type": "video", "name": "V2"},
            ],
            "boxes": [
                {"id": "t1a", "track": "v1", "start": 0, "frames": 90, "exact": True, "cut": True},
                {
                    "id": "t1b",
                    "track": "v1",
                    "start": 90,
                    "frames": 73,
                    "cut": True,
                    "loop_to_start": True,
                },
                {
                    "id": "t2a",
                    "track": "v2",
                    "start": 0,
                    "frames": 90,
                    "exact": True,
                    "cut": True,
                    "freeze": {"source_take": "take_1", "source_frame": 0, "frames": 60},
                },
            ],
        }
        status = {
            "ok": True,
            "boxes": [
                {
                    "id": "t1a",
                    "status": "done",
                    "check": {"seam_freeze": True, "holds": [{"start_frame": 0, "frames": 10}, {"start_frame": 60, "frames": 30}]},
                },
                {
                    "id": "t1b",
                    "status": "done",
                    "check": {"holds": [{"start_frame": 40, "frames": 33}]},
                },
                {
                    "id": "t2a",
                    "status": "done",
                    "check": {"seam_freeze": True, "holds": [{"start_frame": 0, "frames": 60}]},
                },
            ],
        }
        res = analyze_sequence_pacing(state, status)
        self.assertTrue(res["is_tracks"])
        by_id = {c["box_id"]: c for c in res["clips"]}
        # Freeze clip t2a is untouched
        self.assertEqual(by_id["t2a"]["head_blocked_reason"], "freeze_clip")
        self.assertEqual(by_id["t2a"]["frames_saved"], 0)
        # Closing loop_to_start clip t1b protects its closing anchor
        self.assertEqual(by_id["t1b"]["tail_blocked_reason"], "loop_to_start_anchor")
        self.assertEqual(by_id["t1b"]["tail_trim_frames"], 0)

        # Summary in tracks mode matches full analysis tightened_total_frames
        full_sum = summarize_selected_trims(res, None)
        self.assertEqual(full_sum["tightened_total_frames"], res["tightened_total_frames"])

        # Applying trims in tracks mode advances box.start by +trim_in
        applied = apply_rough_cut_trims(state, res["opportunities"])
        t1a_after = applied["timeline"]["boxes"][0]
        self.assertEqual(t1a_after["start"], t1a_after["trim_in"])

    def test_box_audio_windows_by_box_and_inserted_bridge_speech_clock(self):
        # Clip 1: 72f exact (3.0s) pre-trimmed [12..72) -> 60f visible (Timeline [0..2.5s]).
        # Inserted bridge before Clip 2: 24f (1.0s) -> shifts Movie clock of Clip 2 to 3.5s,
        # while Timeline clock of Clip 2 stays at 2.5s!
        # Clip 2: 90f exact (Timeline [2.5s..6.25s], Movie [3.5s..7.25s]).
        state = {
            "requires": ["box-audio-windows-1", "clip-edits-1"],
            "boxes": [
                {"id": "c1", "frames": 72, "exact": True, "trim_in": 12, "cut": True, "new_scene": True},
                {"id": "c2", "frames": 90, "exact": True, "cut": True},
            ],
            "bridges": [
                {"before": "c2", "mode": "insert", "frames": 24, "bypass": False},
            ],
            "audio_clips": [
                {
                    "slot": "audio1",
                    "start": 0.0,
                    "source_start": 20.0,
                    "duration": 10.0,
                    "box_windows": {
                        "version": 1,
                        "source": {"source": "audio1"},
                        "placement": {"start": 0.0, "source_start": 20.0, "duration": 10.0},
                        "by_box": {
                            # Base-take offset 0.25s (6f); c1 has trim_in=12 (0.50s), so visible starts at source 20.50s!
                            "c1": {"offset": 0.25, "source_start": 20.25, "duration": 2.75},
                            # c2 starts at base-take offset 0.0s, source_start 23.00s for 3.75s
                            "c2": {"offset": 0.0, "source_start": 23.0, "duration": 3.75},
                        },
                    },
                },
                {
                    "slot": "audio2",
                    "start": 0.0,
                    "source_start": 0.0,
                    "duration": 10.0,
                },
            ],
            "timed_text": {
                "version": 1,
                "enabled": True,
                "sync_audio": True,
                "audio_slot": "audio1",
                "start": 0.0,
                "source_start": 0.0,
                "duration": 10.0,
                "cues": [],
                "words": [
                    # On c1: source [21.25..22.00] -> 0.75s..1.50s into visible c1 -> local [12+18=30 .. 12+36=48]
                    {"id": "w1", "start": 21.25, "end": 22.0, "text": "Locked"},
                    # On c2 (after 24f insert bridge!): source [23.75..25.00] -> 0.75s..2.00s into c2 -> local [18..48]
                    {"id": "w2", "start": 23.75, "end": 25.0, "text": "Unshifted"},
                ],
            },
            "text_lanes": [
                {
                    "id": "tl1",
                    "name": "Unlocked lane",
                    "attachment": {
                        "version": 1,
                        "enabled": True,
                        "sync_audio": True,
                        "audio_slot": "audio2",
                        "start": 0.0,
                        "source_start": 0.0,
                        "duration": 10.0,
                        "cues": [],
                        # Timeline clock for c2 is [2.50s..6.25s]; word at Timeline [3.25s..4.50s] -> local [18..48]
                        "words": [{"id": "lw1", "start": 3.25, "end": 4.50, "text": "TimelineClock"}],
                    },
                }
            ],
        }
        status = {
            "ok": True,
            "boxes": [
                {"id": "c1", "status": "done", "check": {"seam_freeze": True, "holds": [{"start_frame": 0, "frames": 25}]}},
                {"id": "c2", "status": "done", "check": {"holds": [{"start_frame": 42, "frames": 48}]}},
            ],
        }
        res = analyze_sequence_pacing(state, status, speech_pad_frames=4)
        by_id = {c["box_id"]: c for c in res["clips"]}

        # c1: first_speech_frame == 30 (protected with 4f pad -> suggested_trim_in == 26)
        self.assertEqual(by_id["c1"]["first_speech_frame"], 30)
        self.assertEqual(by_id["c1"]["last_speech_frame"], 48)
        self.assertEqual(by_id["c1"]["suggested_trim_in"], 26)

        # c2: after 24f insert bridge, word boundaries stay exact [18..48] (zero -24f bridge shift!),
        # while movie_start_frame is 60 + 24 = 84 (3.50s) for playback region!
        self.assertEqual(by_id["c2"]["first_speech_frame"], 18)
        self.assertEqual(by_id["c2"]["last_speech_frame"], 48)
        self.assertEqual(by_id["c2"]["suggested_trim_out"], 52)
        self.assertEqual(by_id["c2"]["movie_start_frame"], 84)
        self.assertEqual(by_id["c2"]["before_region"], {"start": 3.5, "end": 7.25})
        self.assertEqual(by_id["c2"]["tightened_region"], {"start": 3.5, "end": 5.667})

    def test_tracks_unrendered_continue_locks_non_ripple_tail_and_sequential_apply_refreshes_topo(self):
        state = {
            "tracks": [{"id": "v1", "type": "video", "name": "V1"}],
            "boxes": [
                {"id": "tr1", "track": "v1", "start": 0, "frames": 90, "cut": True, "new_scene": True},
                {"id": "tr2", "track": "v1", "start": 90, "frames": 68, "cut": False},
            ],
        }
        status = {
            "ok": True,
            "boxes": [
                {
                    "id": "tr1",
                    "status": "done",
                    "check": {"seam_freeze": True, "holds": [{"start_frame": 0, "frames": 8}, {"start_frame": 45, "frames": 45}]},
                },
                {"id": "tr2", "status": "pending"},
            ],
        }
        res = analyze_sequence_pacing(state, status, context_frames=22)
        tr1 = res["clips"][0]
        # Head trim is safe (start advances to 8, end remains 8 + 82 = 90 == tr2.start!),
        # while tail trim is blocked so non-ripple track end never separates from tr2.start!
        self.assertEqual(tr1["tail_blocked_reason"], "tracks_downstream_continuation")
        self.assertEqual(tr1["tail_trim_frames"], 0)
        self.assertEqual(tr1["head_trim_frames"], 8)

        applied = apply_rough_cut_trims(state, res["opportunities"])
        b1, b2 = applied["timeline"]["boxes"]
        self.assertEqual(b1["start"] + (90 - b1["trim_in"]), b2["start"])
        parsed_tl = timeline_rules.parse(json.dumps({
            "requires": ["timeline-tracks-1", "clip-edits-1"],
            **applied["timeline"],
        }))
        self.assertFalse(timeline_rules.is_fresh(parsed_tl, 1))
        self.assertEqual(timeline_rules.carry_conflict(parsed_tl, 1, 22), "")


if __name__ == "__main__":
    unittest.main()
