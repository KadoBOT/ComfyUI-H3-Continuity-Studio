"""Transient unfreeze_ending run flag lets ordered batches rebuild outdated clips safely."""

import json
import os
import shutil
import tempfile
import unittest
from unittest import mock

import torch

from h3_continuity import conditioning, latents, nodes, regeneration, store, timeline as rules, timeline_node, timing
from h3_continuity.timeline_api import contracts
from h3_continuity.timeline_api.contracts import APIError
from .helpers import box, document
from .test_api_replacement import planner, project


KNOWN = dict(width=64, height=64, context_frames=39, carry_audio=True, ref_image_size="match",
             audio_context_frames=0)


class BatchRenderUnfreezeEndingTest(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.mkdtemp(prefix="h3c-batch-unfreeze-")
        self.line = document([box("a", 107), box("b", 102)])
        self.manifest = dict(version=1, name="seq", segments=[], takes=[])
        for index, item in enumerate(self.line["boxes"], 1):
            carried = 0 if index == 1 else 39
            entry = dict(index=index, stem=store.stem(index), frames=141 if carried else 107,
                         context_frames=carried, latent_width=64, latent_height=64,
                         created=f"2026-12-23T10:0{index}:00", timeline={"box": item["id"]})
            self.manifest["segments"].append(entry)
            self._write(entry)
        store.write_manifest(self.folder, self.manifest)

    def tearDown(self):
        shutil.rmtree(self.folder)

    def _write(self, entry):
        store.save_segment(self.folder, entry,
                           torch.zeros(1, 24, timing.tokens_for_frames(entry["frames"]), 4, 4),
                           torch.zeros(1, 32, 2, timing.ticks_for_frames(entry["frames"])), None)

    def _file_bytes(self, stem):
        path = os.path.join(self.folder, stem + ".safetensors")
        with open(path, "rb") as handle:
            return handle.read()

    def test_unfreeze_ending_is_in_unsaved_and_forbidden_in_managed_schema(self):
        self.assertIn("unfreeze_ending", nodes.UNSAVED)
        with self.assertRaises(APIError):
            contracts.validate("timeline", {**self.line, "unfreeze_ending": True})

    def test_unfreeze_ending_validation_errors(self):
        seq_root = os.path.dirname(self.folder)
        seq_name = os.path.basename(self.folder)
        with mock.patch.object(nodes, "sequences_root", return_value=seq_root), \
                mock.patch("h3_continuity.timeline_api.service.authorize_sequence", return_value=None):
            with self.assertRaisesRegex(ValueError, "unfreeze_ending must be true or false"):
                timeline_node.H3C_Timeline.execute(
                    clip=object(), vae=object(), name=seq_name, width=64, height=64,
                    timeline=json.dumps({**self.line, "render_box": 1, "unfreeze_ending": "yes"}),
                )
            with self.assertRaisesRegex(ValueError, "unfreeze_ending requires render_box"):
                timeline_node.H3C_Timeline.execute(
                    clip=object(), vae=object(), name=seq_name, width=64, height=64,
                    timeline=json.dumps({**self.line, "unfreeze_ending": True}),
                )
            receipt = {"box": "a", "fingerprint": "0" * 64, "rebuild": True}
            with self.assertRaisesRegex(ValueError, "unfreeze_ending cannot be combined with rebuild_continuity"):
                timeline_node.H3C_Timeline.execute(
                    clip=object(), vae=object(), name=seq_name, width=64, height=64,
                    timeline=json.dumps({**self.line, "render_box": 1, "unfreeze_ending": True,
                                         "rebuild_continuity": receipt}),
                )

    def test_unfreeze_ending_generates_unfrozen_end_and_preserves_follower_on_disk(self):
        # Shorten Box 1 so its overlap with continuing Box 2 is incompatible.
        self.line["boxes"][0]["frames"] = 22
        parsed = rules.parse(json.dumps(self.line))
        self.assertTrue(regeneration.inspect(self.folder, parsed, KNOWN, "a")["needs_rebuild"])

        before_manifest = store.load_manifest(self.folder)
        follower_before = self._file_bytes("seg_0002")
        sequence = nodes.SequenceRef(os.path.basename(self.folder), self.folder, 1, None, None, None)
        segment = nodes.SegmentPlan(sequence, 0, 0, 22, (4, 4), None, None)
        line = {**self.line, "render_box": 1, "unfreeze_ending": True}
        with mock.patch.object(nodes, "sequences_root", return_value=os.path.dirname(self.folder)), \
                mock.patch("h3_continuity.timeline_api.service.authorize_sequence", return_value=None), \
                mock.patch.object(conditioning, "encode", return_value=([], {})), \
                mock.patch.object(nodes, "prepare_segment", return_value=({}, [], None, segment, 0)), \
                mock.patch.object(timeline_node, "_status", return_value={}), \
                mock.patch.object(latents, "build_ending") as build_ending:
            output = timeline_node.H3C_Timeline.execute(
                clip=object(), vae=object(), name=os.path.basename(self.folder),
                width=64, height=64, timeline=json.dumps(line),
            )
        info = output[6]
        build_ending.assert_not_called()
        self.assertIsNone(segment.ending_video)
        self.assertTrue(segment.preserve_following)
        self.assertNotIn("ending_context_frames", segment.timeline)
        self.assertNotIn("unfreeze_ending", segment.timeline)
        self.assertIn("Following continuation is scheduled for rebuilding in this batch.", info)
        self.assertEqual(store.load_manifest(self.folder), before_manifest)
        self.assertEqual(self._file_bytes("seg_0002"), follower_before)

    def test_unfreeze_ending_track_mode_uses_following_index(self):
        track_folder = tempfile.mkdtemp(prefix="h3c-batch-track-")
        try:
            track_line = document(
                [
                    box("a", 102, track="v1", start=56),
                    box("b", 56, track="v1", start=0, cut=True),
                ],
                requires=["timeline-tracks-1"],
                tracks=[{"id": "v1", "type": "video", "name": "Video 1"}],
            )
            parsed = rules.parse(json.dumps(track_line))
            self.assertEqual(rules.following_index(parsed, 1), 0)

            manifest = dict(version=1, name="track_seq", segments=[], takes=[])
            seg_a = dict(index=1, stem="seg_0001", frames=107, context_frames=0,
                         latent_width=64, latent_height=64, created="2026-12-23T11:01:00",
                         timeline={"box": "a"})
            seg_b = dict(index=2, stem="seg_0002", frames=56, context_frames=0,
                         latent_width=64, latent_height=64, created="2026-12-23T11:02:00",
                         timeline={"box": "b"})
            manifest["segments"].extend([seg_a, seg_b])
            for entry in manifest["segments"]:
                store.save_segment(track_folder, entry,
                                   torch.zeros(1, 24, timing.tokens_for_frames(entry["frames"]), 4, 4),
                                   torch.zeros(1, 32, 2, timing.ticks_for_frames(entry["frames"])), None)
            store.write_manifest(track_folder, manifest)
            self.assertTrue(regeneration.inspect(track_folder, parsed, KNOWN, "b")["needs_rebuild"])

            before_manifest = store.load_manifest(track_folder)
            with open(os.path.join(track_folder, "seg_0001.safetensors"), "rb") as handle:
                follower_before = handle.read()
            sequence = nodes.SequenceRef(os.path.basename(track_folder), track_folder, 1, None, None, None)
            segment = nodes.SegmentPlan(sequence, 0, 0, 56, (4, 4), None, None)
            line = {**track_line, "render_box": 2, "unfreeze_ending": True}
            with mock.patch.object(nodes, "sequences_root", return_value=os.path.dirname(track_folder)), \
                    mock.patch("h3_continuity.timeline_api.service.authorize_sequence", return_value=None), \
                    mock.patch.object(conditioning, "encode", return_value=([], {})), \
                    mock.patch.object(nodes, "prepare_segment", return_value=({}, [], None, segment, 0)), \
                    mock.patch.object(timeline_node, "_status", return_value={}), \
                    mock.patch.object(latents, "build_ending") as build_ending:
                output = timeline_node.H3C_Timeline.execute(
                    clip=object(), vae=object(), name=os.path.basename(track_folder),
                    width=64, height=64, timeline=json.dumps(line),
                )
            info = output[6]
            build_ending.assert_not_called()
            self.assertIsNone(segment.ending_video)
            self.assertTrue(segment.preserve_following)
            self.assertNotIn("ending_context_frames", segment.timeline)
            self.assertNotIn("unfreeze_ending", segment.timeline)
            self.assertIn("Following continuation is scheduled for rebuilding in this batch.", info)
            self.assertEqual(store.load_manifest(track_folder), before_manifest)
            with open(os.path.join(track_folder, "seg_0001.safetensors"), "rb") as handle:
                self.assertEqual(handle.read(), follower_before)
        finally:
            shutil.rmtree(track_folder)

    def test_planner_selected_graph_strips_unfreeze_ending(self):
        value = project({**self.line, "unfreeze_ending": True})
        value["prepared"]["workflow"] = {"timeline_node": "1", "api": {"1": {"inputs": {}}}}
        graph = planner({"boxes": []}).selected_graph(value, {"kind": "box", "box_id": "a"})
        emitted = json.loads(graph["1"]["inputs"]["timeline"])
        self.assertNotIn("unfreeze_ending", emitted)
