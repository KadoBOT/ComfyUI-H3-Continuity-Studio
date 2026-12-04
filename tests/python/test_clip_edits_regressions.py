import json
import os
import tempfile
import unittest
from unittest import mock

import numpy as np
import torch

from h3_continuity import (
    media,
    store,
    story_check,
    story_writer,
    timeline as rules,
    timing,
    visual_memory,
)


def _doc(boxes, **extra):
    return json.dumps({"version": 1, "prompt": "", "boxes": boxes, **extra})


def _write_test_segment(folder, entry, frames_rgb):
    """Write a minimal .safetensors + .mp4 segment inside `folder`."""
    os.makedirs(folder, exist_ok=True)
    n_frames = len(frames_rgb)
    tokens = timing.tokens_for_frames(entry["frames"])
    video_latent = torch.arange(tokens, dtype=torch.float32).view(1, 1, tokens, 1, 1).expand(1, 24, tokens, 4, 4).contiguous()
    audio_latent = torch.zeros((1, 32, 2, timing.ticks_for_frames(entry["frames"])), dtype=torch.float32)
    arr = torch.from_numpy(np.stack(frames_rgb, axis=0)).float() / 255.0
    video_file = entry["stem"] + ".mp4"
    w, h = media.write_segment_video(os.path.join(folder, video_file), arr, 24.0, 18, None)
    entry["video"] = {"file": video_file, "fps": 24.0, "width": w, "height": h, "frames": n_frames}
    entry["latent_width"] = 4
    entry["latent_height"] = 4
    store.save_segment(folder, entry, video_latent, audio_latent, None)
    store.save_last_frame(folder, entry, arr[-1])


class ClipEditsRegressionTests(unittest.TestCase):
    def test_carry_conflict_honors_visible_frames_for_trimmed_and_freeze_clips(self):
        # Fresh clip trimmed shorter than context -> carry_conflict fires
        tl_fresh_trim = rules.parse(_doc([
            {"id": "a", "frames": 124, "cut": True, "trim_out": 24, "prompt": "One."},
            {"id": "b", "frames": 85, "cut": False, "prompt": "Two."},
        ], requires=[rules.CLIP_EDITS_FEATURE]))
        self.assertIn("plays 24 frames", rules.carry_conflict(tl_fresh_trim, 1, 39))

        # Continuing clip left-trimmed shorter than context -> carry_conflict fires
        tl_cont_left = rules.parse(_doc([
            {"id": "a", "frames": 90, "cut": True, "prompt": "One."},
            {"id": "b", "frames": 85, "cut": False, "trim_in": 65, "prompt": "Two."},
            {"id": "c", "frames": 85, "cut": False, "prompt": "Three."},
        ], requires=[rules.CLIP_EDITS_FEATURE]))
        self.assertIn("plays 20 frames", rules.carry_conflict(tl_cont_left, 2, 39))

        # Continuing clip right-trimmed with trim_in == 0 -> allowed (carried prefix covers context)
        tl_cont_right = rules.parse(_doc([
            {"id": "a", "frames": 90, "cut": True, "prompt": "One."},
            {"id": "b", "frames": 85, "cut": False, "trim_out": 20, "prompt": "Two."},
            {"id": "c", "frames": 85, "cut": False, "prompt": "Three."},
        ], requires=[rules.CLIP_EDITS_FEATURE]))
        self.assertEqual(rules.carry_conflict(tl_cont_right, 2, 39), "")

        # Short freeze clip -> carry_conflict fires
        tl_freeze = rules.parse(_doc([
            {"id": "a", "frames": 90, "cut": True, "prompt": "One."},
            {"id": "b", "frames": 24, "exact": True, "cut": True,
             "freeze": {"source_take": "T1", "source_frame": 5, "frames": 24}, "prompt": "Hold."},
            {"id": "c", "frames": 85, "cut": False, "prompt": "Three."},
        ], requires=[rules.CLIP_EDITS_FEATURE]))
        self.assertIn("plays 24 frames", rules.carry_conflict(tl_freeze, 2, 39))

    def test_visual_memory_resolves_split_source_take_and_clamps_trimmed_source(self):
        with tempfile.TemporaryDirectory() as folder:
            t1_created = "2026-12-04T07:00:00"
            take_rel = os.path.join("takes", "seg_0001_archived")
            take_dir = os.path.join(folder, take_rel)
            frames = [np.full((32, 32, 3), min(255, i * 2), dtype=np.uint8) for i in range(90)]
            take_entry = {
                "index": 1,
                "stem": "seg_0001",
                "frames": 90,
                "context_frames": 0,
                "created": t1_created,
                "timeline": {"box": "a", "layout": "L1"},
            }
            _write_test_segment(take_dir, take_entry, frames)
            manifest = {
                "segments": [],
                "takes": [{"box": "a", "archived": t1_created, "folder": take_rel}],
            }
            store.write_manifest(folder, manifest)

            # Box 1 is split right-half pinned via source_take and trimmed to [34, 68);
            # Box 2 uses scene memory (Cut, speaks) referencing Box 1!
            tl = rules.parse(_doc([
                {"id": "b_right", "frames": 90, "cut": True, "trim_in": 34, "trim_out": 68,
                 "source_take": t1_created, "source_box": "a", "prompt": "Right half."},
                {"id": "c", "frames": 56, "cut": True, "memory": "scene", "prompt": "She says <d>hello</d>."},
            ], requires=[rules.CLIP_EDITS_FEATURE]))

            recs = visual_memory.records(tl, 1, folder, {}, lambda idx, e: True, width=4, height=4)
            self.assertTrue(recs)
            for rec in recs:
                self.assertEqual(rec["source_take"], t1_created)
                # Frame must stay inside [34, 68) (phase-aligned to 17-frame cycles: 34 or 51, NOT 0 or 85!)
                self.assertGreaterEqual(rec["frame"], 34)
                self.assertLess(rec["frame"], 68)

            loaded = visual_memory.load(folder, {}, recs)
            self.assertEqual(len(loaded), len(recs))
            self.assertEqual(loaded[0].shape[1], 24)
            self.assertEqual(loaded[0].shape[2], 2)

    def test_story_writer_box_visible_frames_honors_trims_and_freeze(self):
        self.assertEqual(story_writer._box_visible_frames({"frames": 150}), 150)
        self.assertEqual(story_writer._box_visible_frames({"frames": 150, "trim_out": 75}), 75)
        self.assertEqual(story_writer._box_visible_frames({"frames": 150, "trim_in": 75}), 75)
        self.assertEqual(story_writer._box_visible_frames({"frames": 150, "trim_in": 25, "trim_out": 100}), 75)
        self.assertEqual(story_writer._box_visible_frames({"frames": 150, "freeze": {"frames": 48, "source_take": "T1", "source_frame": 0}}), 48)

    def test_story_check_reads_split_source_take_and_respects_trimmed_range(self):
        with tempfile.TemporaryDirectory() as root:
            seq_name = "clip_check_seq"
            folder = store.sequence_dir(root, seq_name)
            t1_created = "2026-12-04T07:10:00"
            take_rel = os.path.join("takes", "seg_0001_split")
            take_dir = os.path.join(folder, take_rel)
            # First 30 frames are static (hold!), frames 30..89 vary cleanly every frame
            frames = [
                np.full((32, 32, 3), 20 if i < 30 else min(255, (i - 30) * 4), dtype=np.uint8)
                for i in range(90)
            ]
            take_entry = {
                "index": 1,
                "stem": "seg_0001",
                "frames": 90,
                "context_frames": 0,
                "created": t1_created,
                "timeline": {"box": "a", "layout": "L1"},
            }
            _write_test_segment(take_dir, take_entry, frames)
            manifest = {
                "segments": [],
                "takes": [{"box": "a", "archived": t1_created, "folder": take_rel}],
            }
            store.write_manifest(folder, manifest)

            tl_text = _doc([
                {"id": "b_right", "frames": 90, "cut": True, "trim_in": 35, "trim_out": 85,
                 "source_take": t1_created, "source_box": "a", "prompt": "Moving right half."},
            ], requires=[rules.CLIP_EDITS_FEATURE])
            prompt_graph = {
                "1": {
                    "class_type": "H3C_Timeline",
                    "inputs": {"name": seq_name, "timeline": tl_text},
                }
            }
            with mock.patch.object(story_check.continuity, "sequences_root", return_value=root):
                ctx = story_check.read(prompt_graph, timeline_id="1", sequence=seq_name)
                self.assertIn("b_right", ctx.rendered)
                entry = ctx.rendered["b_right"]
                picks = story_check.frame_picks(ctx, 0, entry)
                # Every picked frame must lie within trimmed [35, 85)
                self.assertTrue(all(35 <= frame < 85 for _, frame in picks), f"Unexpected picks: {picks}")
                # Holds check on [35, 85) must NOT report the trimmed-out hold in [0, 30)
                holds = story_check._holds(ctx, 0, entry)
                self.assertEqual(holds, [])


if __name__ == "__main__":
    unittest.main()
