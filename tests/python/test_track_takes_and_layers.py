"""Multi-track regression tests for track-aware neighbor resolution in takes and layers."""

import json
import os
import shutil
import tempfile
import unittest
from unittest import mock

import torch

from h3_continuity import bridges, layers, nodes, store, takes, timeline as rules, timing, tracks, visual_memory
from .helpers import box, document
from .test_layers import layer as make_layer, stacked as make_stacked

KNOWN = dict(
    width=64,
    height=64,
    context_frames=39,
    carry_audio=True,
    ref_image_size="match",
    audio_context_frames=0,
)


def _make_entry(parsed, index, box_id, seed, created, *, frames=56, context_frames=0,
                carried_from=None, memories=None, stem=None):
    layout = rules.layout_key(parsed, index, KNOWN["context_frames"])
    settings = rules.box_settings(
        rules.is_fresh(parsed, index),
        rules.box_slots(parsed, index, KNOWN["context_frames"]).mode,
        KNOWN["width"],
        KNOWN["height"],
        KNOWN["context_frames"],
        KNOWN["carry_audio"],
        KNOWN["ref_image_size"],
        audio_context_frames=KNOWN["audio_context_frames"],
    )
    stem = stem or store.stem(index + 1)
    timeline_meta = {
        "box": box_id,
        "layout": layout,
        "settings": settings,
        "seed": seed,
    }
    if memories is not None:
        timeline_meta["memories"] = memories
    entry = {
        "index": index + 1,
        "stem": stem,
        "frames": frames,
        "context_frames": context_frames,
        "carried_audio": False,
        "latent_width": KNOWN["width"],
        "latent_height": KNOWN["height"],
        "video": {
            "file": f"{stem}.mp4",
            "width": KNOWN["width"],
            "height": KNOWN["height"],
            "frames": frames,
            "fps": 24.0,
        },
        "audio_sample_rate": 24000,
        "created": created,
        "timeline": timeline_meta,
    }
    if carried_from is not None:
        entry["carried_from"] = carried_from
    return entry


def _write_segment(folder, entry, video_tensor=None):
    os.makedirs(folder, exist_ok=True)
    tokens = timing.tokens_for_frames(entry["frames"])
    ticks = timing.ticks_for_frames(entry["frames"])
    if video_tensor is None:
        video_tensor = torch.zeros(1, 24, tokens, 4, 4)
    store.save_segment(
        folder,
        entry,
        video_tensor,
        torch.zeros(1, 32, 2, ticks),
        None,
    )
    with open(os.path.join(folder, entry["video"]["file"]), "wb") as handle:
        handle.write(b"fake-mp4-data")


def _edge_video(frames, start_val, end_val, carried=39):
    tokens = timing.tokens_for_frames(frames)
    edge = timing.tokens_for_frames(carried)
    tensor = torch.full((1, 24, tokens, 4, 4), 5.0)
    tensor[:, :, :edge, :, :] = float(start_val)
    tensor[:, :, -edge:, :, :] = float(end_val)
    return tensor


class MultiTrackTakesAndLayersTest(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="h3c-track-takes-")
        self.seq = "seq_multitrack_takes"
        self.folder = os.path.join(self.root, self.seq)
        os.makedirs(self.folder, exist_ok=True)
        self._patch_root = mock.patch.object(nodes, "sequences_root", return_value=self.root)
        self._patch_root.start()

    def tearDown(self):
        self._patch_root.stop()
        shutil.rmtree(self.root, ignore_errors=True)

    def _body(self, doc, **extra):
        return {"name": self.seq, "timeline": json.dumps(doc), "settings": KNOWN, **extra}

    def test_joins_validates_same_track_neighbors_not_array_offsets(self):
        # Track v2 chain: b2_first (idx 2, start=0) -> b2_cont (idx 0, start=56) -> b2_third (idx 3, start=112).
        # Track v1 unrelated clip: v1_other (idx 1, start=0) sits right after idx 0 in array order.
        doc = {
            "version": 1,
            "requires": [tracks.FEATURE],
            "tracks": [
                {"id": "v1", "type": "video", "name": "Video 1"},
                {"id": "v2", "type": "video", "name": "Video 2"},
            ],
            "boxes": [
                box("b2_cont", 51, "Middle on v2.", cut=False, seed=20, track="v2", start=56),
                box("v1_other", 56, "Unrelated on v1.", cut=True, seed=10, track="v1", start=0),
                box("b2_first", 56, "First on v2.", cut=True, seed=30, track="v2", start=0),
                box("b2_third", 51, "Third on v2.", cut=False, seed=40, track="v2", start=107),
            ],
        }
        parsed = rules.parse(json.dumps(doc))
        manifest = store.empty_manifest(self.seq)

        # b2_first ends with 1.0; b2_cont starts with 1.0 and ends with 2.0; b2_third starts with 2.0.
        # v1_other has 9.0 and context_frames=39 to ensure array-offset index+2 would fail if mistakenly checked.
        e_cont = _make_entry(parsed, 0, "b2_cont", 20, "2026-12-10T10:01:00", frames=90, context_frames=39)
        e_other = _make_entry(parsed, 1, "v1_other", 10, "2026-12-10T10:02:00", frames=56, context_frames=39)
        e_first = _make_entry(parsed, 2, "b2_first", 30, "2026-12-10T10:00:00", frames=56, context_frames=0)
        e_third = _make_entry(parsed, 3, "b2_third", 40, "2026-12-10T10:03:00", frames=90, context_frames=39)
        manifest["segments"] = [e_cont, e_other, e_first, e_third]

        _write_segment(self.folder, e_cont, _edge_video(90, 1.0, 2.0))
        _write_segment(self.folder, e_other, _edge_video(56, 9.0, 9.0))
        _write_segment(self.folder, e_first, _edge_video(56, 0.0, 1.0))
        _write_segment(self.folder, e_third, _edge_video(90, 2.0, 3.0))
        store.write_manifest(self.folder, manifest)

        sequence = takes._Sequence(self._body(doc))

        # Matching take for b2_cont (idx 0): matches b2_first (idx 2) and b2_third (idx 3), ignores v1_other (idx 1).
        good_dir = os.path.join(self.folder, "takes", "good_cont")
        good_entry = _make_entry(parsed, 0, "b2_cont", 21, "2026-12-10T10:10:00", frames=90, context_frames=39)
        _write_segment(good_dir, good_entry, _edge_video(90, 1.0, 2.0))
        self.assertEqual(takes.joins(sequence, 0, good_dir, good_entry), "")

        # Mismatched start edge (matches v1_other=9.0 instead of b2_first=1.0) must be rejected.
        bad_prev_dir = os.path.join(self.folder, "takes", "bad_prev")
        bad_prev_entry = _make_entry(parsed, 0, "b2_cont", 22, "2026-12-10T10:11:00", frames=90, context_frames=39)
        _write_segment(bad_prev_dir, bad_prev_entry, _edge_video(90, 9.0, 2.0))
        self.assertEqual(takes.joins(sequence, 0, bad_prev_dir, bad_prev_entry), "the box before changed")

        # Mismatched end edge (does not match b2_third=2.0) must be rejected.
        bad_next_dir = os.path.join(self.folder, "takes", "bad_next")
        bad_next_entry = _make_entry(parsed, 0, "b2_cont", 23, "2026-12-10T10:12:00", frames=90, context_frames=39)
        _write_segment(bad_next_dir, bad_next_entry, _edge_video(90, 1.0, 7.0))
        self.assertEqual(takes.joins(sequence, 0, bad_next_dir, bad_next_entry), "the box after changed")

        # Take for b2_first (idx 2) must validate against its same-track follower b2_cont (idx 0), not b2_third (idx 3).
        bad_first_dir = os.path.join(self.folder, "takes", "bad_first")
        bad_first_entry = _make_entry(parsed, 2, "b2_first", 31, "2026-12-10T10:13:00", frames=56, context_frames=0)
        _write_segment(bad_first_dir, bad_first_entry, _edge_video(56, 0.0, 2.0))
        self.assertEqual(takes.joins(sequence, 2, bad_first_dir, bad_first_entry), "the box after changed")

    def test_warnings_scans_render_order_memories_and_track_adjacent_bridges_and_replacements(self):
        # Array order:
        # idx 0: mem_early_idx (v2, start=112, remembers src) -> earlier array index than src (idx 2)!
        # idx 1: v1_follow (v1, start=56) -> has a done bridge on v1 (unrelated to src).
        # idx 2: src (v2, start=0) -> target box.
        # idx 3: v1_head (v1, start=0) -> sits at index + 1 of src in array order, unrelated track!
        # idx 4: v2_follow (v2, start=56) -> true same-track follower of src!
        # idx 5: mem_late_idx (v1, start=168, remembers src) -> plays after mem_early_idx.
        doc = {
            "version": 1,
            "requires": [tracks.FEATURE],
            "tracks": [
                {"id": "v1", "type": "video", "name": "Video 1"},
                {"id": "v2", "type": "video", "name": "Video 2"},
            ],
            "boxes": [
                box("mem_early_idx", 56, "Later v2 memory.", cut=True, seed=1, track="v2", start=112,
                    memory="selected", memories=[{"box": "src", "frame": 10}]),
                box("v1_follow", 56, "Second on v1.", cut=True, seed=2, track="v1", start=56),
                box("src", 56, "Source on v2.", cut=True, seed=3, track="v2", start=0),
                box("v1_head", 56, "First on v1.", cut=True, seed=4, track="v1", start=0),
                box("v2_follow", 56, "Second on v2.", cut=True, seed=5, track="v2", start=56),
                box("mem_late_idx", 56, "Latest v1 memory.", cut=True, seed=6, track="v1", start=168,
                    memory="selected", memories=[{"box": "src", "frame": 5}]),
            ],
            "bridges": [
                {"before": "v2_follow", "frames": 12, "prompt": "Bridge on v2.", "seed": 50},
                {"before": "v1_follow", "frames": 12, "prompt": "Bridge on v1.", "seed": 51},
            ],
        }
        parsed = rules.parse(json.dumps(doc))
        manifest = store.empty_manifest(self.seq)
        entries_by_idx = {}
        for idx, item in enumerate(doc["boxes"]):
            entry = _make_entry(parsed, idx, item["id"], item["seed"], f"2026-12-10T11:0{idx}:00")
            entries_by_idx[idx + 1] = entry
            manifest["segments"].append(entry)
            _write_segment(self.folder, entry)
        for idx, item in enumerate(doc["boxes"]):
            if item.get("memories"):
                recs = visual_memory.records(
                    parsed, idx, self.folder, entries_by_idx, lambda _i, _e: True, KNOWN["width"], KNOWN["height"]
                )
                entries_by_idx[idx + 1]["timeline"]["memories"] = recs
                _write_segment(self.folder, entries_by_idx[idx + 1])
        store.write_manifest(self.folder, manifest)

        sequence = takes._Sequence(self._body(doc))
        fake_bridge_states = [
            bridges.State(doc["bridges"][0], 4, "done"),  # before v2_follow (true follower of src)
            bridges.State(doc["bridges"][1], 1, "done"),  # before v1_follow (unrelated)
            bridges.State({"before": "v1_head"}, 3, "done"),  # at index + 1 (unrelated)
        ]
        with mock.patch.object(bridges, "states", return_value=fake_bridge_states):
            found = takes.warnings(sequence, 2)

        self.assertIn("Boxes 1 and 6 remember a frame of box 3 and will need a new render.", found)
        self.assertIn("The bridge before box 5 will need a new render.", found)
        self.assertFalse(any("bridge before box 4" in line for line in found), found)
        self.assertFalse(any("bridge before box 2" in line for line in found), found)

        # Also check replacements against {index, following}.
        doc_rep = {
            **doc,
            "bridges": [
                {"before": "v2_follow", "mode": "replace", "left": 14, "right": 15,
                 "prompt": "Replace v2.", "seed": 60, "selected": "cand_v2"},
                {"before": "v1_follow", "mode": "replace", "left": 14, "right": 15,
                 "prompt": "Replace v1.", "seed": 61, "selected": "cand_v1"},
            ],
        }
        seq_rep = takes._Sequence(self._body(doc_rep))
        with mock.patch.object(bridges, "states", return_value=[]):
            rep_found = takes.warnings(seq_rep, 2)
        self.assertTrue(any("replacement before box 5" in line for line in rep_found), rep_found)
        self.assertFalse(any("replacement before box 2" in line for line in rep_found), rep_found)
        self.assertFalse(any("replacement before box 4" in line for line in rep_found), rep_found)

    def test_listing_for_sequence_reports_same_track_before_and_clip_number(self):
        # b2_cont is at array index 0 (clip 1), but its track predecessor is b2_first at array index 2 (clip 3).
        # v1_only is at array index 1 (clip 2), with no predecessor on track v1.
        doc = {
            "version": 1,
            "requires": [tracks.FEATURE],
            "tracks": [
                {"id": "v1", "type": "video", "name": "Video 1"},
                {"id": "v2", "type": "video", "name": "Video 2"},
            ],
            "boxes": [
                box("b2_cont", 34, "Continue on v2.", cut=False, seed=20, track="v2", start=56),
                box("v1_only", 56, "Solo on v1.", cut=True, seed=10, track="v1", start=0),
                box("b2_first", 56, "First on v2.", cut=True, seed=30, track="v2", start=0),
            ],
        }
        parsed = rules.parse(json.dumps(doc))
        manifest = store.empty_manifest(self.seq)
        e_cont = _make_entry(parsed, 0, "b2_cont", 20, "2026-12-10T12:01:00", frames=73, context_frames=39,
                             carried_from="2026-12-10T12:00:00")
        e_v1 = _make_entry(parsed, 1, "v1_only", 10, "2026-12-10T12:02:00", frames=56, context_frames=0)
        e_first = _make_entry(parsed, 2, "b2_first", 30, "2026-12-10T12:00:00", frames=56, context_frames=0)
        manifest["segments"] = [e_cont, e_v1, e_first]
        for entry in manifest["segments"]:
            _write_segment(self.folder, entry)
        store.write_manifest(self.folder, manifest)

        sequence = takes._Sequence(self._body(doc))
        listed_cont = takes.listing_for_sequence(sequence, "b2_cont")
        self.assertEqual(listed_cont["box"]["before"], {"created": "2026-12-10T12:00:00", "number": 3})

        listed_v1 = takes.listing_for_sequence(sequence, "v1_only")
        self.assertIsNone(listed_v1["box"]["before"])

        # Even if the predecessor has no active take, its clip number is still reported.
        manifest["segments"] = [e_cont, e_v1]
        store.write_manifest(self.folder, manifest)
        sequence.reload()
        listed_no_active_prev = takes.listing_for_sequence(sequence, "b2_cont")
        self.assertEqual(listed_no_active_prev["box"]["before"], {"created": None, "number": 3})

        # Single-track compatibility: clip 2 reports before number 1, clip 1 reports None.
        single_doc = document([box("a", 56, cut=True, seed=1), box("b", 34, cut=False, seed=2)])
        single_parsed = rules.parse(json.dumps(single_doc))
        single_manifest = store.empty_manifest(self.seq)
        s_a = _make_entry(single_parsed, 0, "a", 1, "2026-12-10T13:00:00", frames=56, context_frames=0)
        s_b = _make_entry(single_parsed, 1, "b", 2, "2026-12-10T13:01:00", frames=73, context_frames=39,
                          carried_from="2026-12-10T13:00:00")
        single_manifest["segments"] = [s_a, s_b]
        for entry in single_manifest["segments"]:
            _write_segment(self.folder, entry)
        store.write_manifest(self.folder, single_manifest)
        single_seq = takes._Sequence(self._body(single_doc))
        self.assertIsNone(takes.listing_for_sequence(single_seq, "a")["box"]["before"])
        self.assertEqual(takes.listing_for_sequence(single_seq, "b")["box"]["before"],
                         {"created": "2026-12-10T13:00:00", "number": 1})

    def test_follow_sequence_restores_in_render_order_on_reversed_array(self):
        # Array order is reversed relative to playback time:
        # idx 0: b2_cont (start=56, cut=False) continues idx 1: b2_first (start=0, cut=True).
        doc = {
            "version": 1,
            "requires": [tracks.FEATURE],
            "tracks": [{"id": "v2", "type": "video", "name": "Video 2"}],
            "boxes": [
                box("b2_cont", 51, "Second on v2.", cut=False, seed=202, track="v2", start=56),
                box("b2_first", 56, "First on v2.", cut=True, seed=101, track="v2", start=0),
            ],
        }
        parsed = rules.parse(json.dumps(doc))
        manifest = store.empty_manifest(self.seq)

        take_first = _make_entry(parsed, 1, "b2_first", 101, "2026-12-10T14:00:00", frames=56, context_frames=0)
        take_cont = _make_entry(parsed, 0, "b2_cont", 202, "2026-12-10T14:01:00", frames=90, context_frames=39,
                                carried_from="2026-12-10T14:00:00")
        _write_segment(os.path.join(self.folder, "takes", "t_first"), take_first, _edge_video(56, 0.0, 1.0))
        _write_segment(os.path.join(self.folder, "takes", "t_cont"), take_cont, _edge_video(90, 1.0, 2.0))
        manifest["takes"] = [
            {"index": 2, "archived": "2026-12-10T14:02:00", "folder": "takes/t_first"},
            {"index": 1, "archived": "2026-12-10T14:02:01", "folder": "takes/t_cont"},
        ]
        store.write_manifest(self.folder, manifest)

        sequence = takes._Sequence(self._body(doc))
        followed = takes._follow_sequence(sequence)

        self.assertEqual([item["box"] for item in followed], ["b2_first", "b2_cont"])
        self.assertTrue(sequence.done(1))
        self.assertTrue(sequence.done(0))

    def test_layers_continue_after_formats_actual_following_clip_number(self):
        # Stacked clip at idx 0 (Clip 1) followed on track v1 by continuing clip at idx 2 (Clip 3).
        doc = {
            "version": 1,
            "requires": [tracks.FEATURE, layers.FEATURE],
            "tracks": [
                {"id": "v1", "type": "video", "name": "Video 1"},
                {"id": "v2", "type": "video", "name": "Video 2"},
            ],
            "boxes": [
                make_stacked(box_id="s1", frames=90, videos=[make_layer("s1v1")], track="v1", start=0),
                box("other", 90, "Other track.", cut=True, track="v2", start=0),
                box("cont", 73, "Continues s1.", cut=False, track="v1", start=90),
            ],
        }
        with self.assertRaises(ValueError) as caught:
            rules.parse(json.dumps(doc))
        self.assertIn(
            "Clip 3 continues from clip 1. With several videos in clip 1, clip 3 must start with a Cut.",
            str(caught.exception),
        )

        # Reversed array order: continuing clip at idx 0 (Clip 1) follows stacked clip at idx 1 (Clip 2).
        doc_rev = {
            "version": 1,
            "requires": [tracks.FEATURE, layers.FEATURE],
            "tracks": [{"id": "v1", "type": "video", "name": "Video 1"}],
            "boxes": [
                box("cont", 73, "Continues s1.", cut=False, track="v1", start=90),
                make_stacked(box_id="s1", frames=90, videos=[make_layer("s1v1")], track="v1", start=0),
            ],
        }
        with self.assertRaises(ValueError) as caught_rev:
            rules.parse(json.dumps(doc_rev))
        self.assertIn(
            "Clip 1 continues from clip 2. With several videos in clip 2, clip 1 must start with a Cut.",
            str(caught_rev.exception),
        )


if __name__ == "__main__":
    unittest.main()
