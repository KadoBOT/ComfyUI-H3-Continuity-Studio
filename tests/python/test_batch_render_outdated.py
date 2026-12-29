"""Transient unfreeze_ending run flag lets ordered batches rebuild outdated clips safely."""

import asyncio
import json
import os
import shutil
import tempfile
import unittest
from unittest import mock

import torch

from h3_continuity import (
    batch_plan,
    bridges,
    conditioning,
    latents,
    layers,
    nodes,
    regeneration,
    replacement,
    routes,
    store,
    timeline as rules,
    timeline_node,
    timing,
    visual_memory,
)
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


def _dummy_video(folder, filename):
    path = os.path.join(folder, filename)
    with open(path, "wb") as handle:
        handle.write(b"mp4")
    return {"file": filename, "frames": 107, "fps": 24}


def _img(filename="ref.png"):
    return {"filename": filename, "subfolder": "h3_previews", "type": "output"}


def _save_box(
    folder,
    manifest,
    parsed,
    idx,
    known=KNOWN,
    *,
    created=None,
    frames=None,
    carried=None,
    width=None,
    height=None,
    stem_name=None,
    video=None,
    extra_timeline=None,
    entries_by_index=None,
):
    ctx = known["context_frames"]
    slots = rules.box_slots(parsed, idx, ctx)
    fresh = rules.is_fresh(parsed, idx)
    box_frames, box_carried = rules.box_length(parsed, idx, ctx)
    use_carried = box_carried if carried is None else carried
    use_frames = (box_frames + use_carried) if frames is None else frames
    w = known["width"] if width is None else width
    h = known["height"] if height is None else height
    saved_settings = rules.box_settings(
        fresh, slots.mode, w, h, ctx, known["carry_audio"], known["ref_image_size"],
        audio_context_frames=known.get("audio_context_frames", 0),
    )
    layout = rules.layout_key(parsed, idx, ctx)
    tl_meta = {
        "box": parsed.boxes[idx].id,
        "layout": layout,
        "settings": saved_settings,
    }
    guide = rules.guide_chain(parsed, idx, ctx)
    if guide:
        tl_meta["guide_chain"] = guide
    plate = rules.plate_chain(parsed, idx)
    if plate:
        tl_meta["plate_chain"] = plate
    text = rules.text_chain(parsed, idx, ctx)
    if text:
        tl_meta["text_chain"] = text
    by_idx = entries_by_index if entries_by_index is not None else {e["index"]: e for e in manifest["segments"]}
    if parsed.boxes[idx].memory != "off" and (extra_timeline is None or "memories" not in extra_timeline):
        try:
            tl_meta["memories"] = visual_memory.records(
                parsed, idx, folder, by_idx, lambda _i, _e: True, w, h,
            )
        except ValueError:
            tl_meta["memories"] = []
    if rules.is_loop_closing(parsed, idx) and (extra_timeline is None or "loop_source" not in extra_timeline):
        loop_info = timeline_node._resolve_loop_source(folder, os.path.basename(folder), parsed, manifest, context=ctx)
        if loop_info and loop_info.get("ready"):
            tl_meta["loop_source"] = loop_info["source_record"]
    if extra_timeline:
        tl_meta.update(extra_timeline)
    seg_stem = stem_name or store.stem(idx + 1)
    entry = {
        "index": idx + 1,
        "stem": seg_stem,
        "frames": use_frames,
        "context_frames": use_carried,
        "latent_width": w,
        "latent_height": h,
        "created": created or f"2026-12-23T12:0{idx + 1}:00",
        "timeline": tl_meta,
    }
    if video is not None:
        entry["video"] = video
    store.save_segment(
        folder,
        entry,
        torch.zeros(1, 24, timing.tokens_for_frames(use_frames), h // 16, w // 16),
        torch.zeros(1, 32, 2, timing.ticks_for_frames(use_frames)),
        None,
    )
    manifest["segments"] = [e for e in manifest["segments"] if e["index"] != idx + 1]
    manifest["segments"].append(entry)
    manifest["segments"].sort(key=lambda e: e["index"])
    return entry


class BatchPlanTest(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.mkdtemp(prefix="h3c-batch-plan-")

    def tearDown(self):
        shutil.rmtree(self.folder)

    def _manifest(self):
        return {"version": 1, "name": os.path.basename(self.folder), "segments": [], "takes": []}

    def _plan(self, line, known=KNOWN, selected_outdated=None, pin_target_audio=False):
        parsed = rules.parse(json.dumps(line))
        return batch_plan.inspect(
            self.folder, parsed, known,
            selected_outdated=selected_outdated,
            pin_target_audio=pin_target_audio,
        )

    def test_batch_plan_preserves_compatible_continuing_clip(self):
        line = document([
            box("b1", 107, prompt="Shot 1"),
            box("b2", 102, prompt="Shot 2"),
            box("b3", 102, prompt="Shot 3"),
            box("b4", 102, prompt="Shot 4"),
        ])
        parsed = rules.parse(json.dumps(line))
        manifest = self._manifest()
        for idx in (0, 1, 2):
            _save_box(self.folder, manifest, parsed, idx)
        store.write_manifest(self.folder, manifest)

        # Prompt change on Clip 2 leaves overlap with continuing done Clip 3 compatible.
        line["boxes"][1]["prompt"] = "Shot 2 edited"
        plan = self._plan(line)
        self.assertTrue(plan["ok"])
        self.assertEqual(plan["order"], ["b1", "b2", "b3", "b4"])
        self.assertEqual(plan["unrendered_count"], 1)
        self.assertEqual([item["key"] for item in plan["outdated_items"]], ["box:b2"])
        self.assertEqual([s["id"] for s in plan["steps"]], ["b2", "b4"])
        self.assertEqual(plan["steps"][0]["role"], "outdated")
        self.assertFalse(plan["steps"][0]["unfreeze_ending"])
        self.assertEqual(plan["steps"][1]["role"], "unrendered")
        self.assertEqual([s["defer_full_video"] for s in plan["steps"]], [True, False])
        self.assertNotIn("b3", [s["id"] for s in plan["steps"]])

    def test_batch_plan_unfreezes_when_follower_also_outdated(self):
        line = document([
            box("b1", 107, prompt="Shot 1"),
            box("b2", 102, prompt="Shot 2"),
            box("b3", 102, prompt="Shot 3"),
        ])
        parsed = rules.parse(json.dumps(line))
        manifest = self._manifest()
        for idx in (0, 1, 2):
            _save_box(self.folder, manifest, parsed, idx)
        store.write_manifest(self.folder, manifest)

        line["boxes"][1]["prompt"] = "Shot 2 edited"
        line["boxes"][2]["prompt"] = "Shot 3 edited"
        plan = self._plan(line, selected_outdated=["box:b2", "box:b3"])
        self.assertEqual([s["id"] for s in plan["steps"]], ["b2", "b3"])
        self.assertTrue(plan["steps"][0]["unfreeze_ending"])
        self.assertFalse(plan["steps"][1]["unfreeze_ending"])

    def test_batch_plan_immediate_incompatible_follower_only(self):
        line = document([
            box("b1", 107, prompt="Shot 1"),
            box("b2", 102, prompt="Shot 2"),
            box("b3", 102, prompt="Shot 3"),
            box("b4", 102, prompt="Shot 4"),
        ])
        parsed = rules.parse(json.dumps(line))
        manifest = self._manifest()
        for idx in (0, 1, 2, 3):
            _save_box(self.folder, manifest, parsed, idx)
        store.write_manifest(self.folder, manifest)

        # Shorten Clip 2 so its generated length (17+39=56) cannot preserve both 39f neighbors.
        line["boxes"][1]["frames"] = 17
        plan = self._plan(line)
        self.assertTrue(plan["box_meta"]["b2"]["incompatible_rebuild"])
        self.assertEqual(plan["box_meta"]["b2"]["required_continuations"], ["b3"])
        self.assertFalse(plan["box_meta"]["b3"]["incompatible_rebuild"])
        self.assertEqual([s["id"] for s in plan["steps"]], ["b2", "b3"])
        self.assertTrue(plan["steps"][0]["unfreeze_ending"])
        self.assertEqual(plan["steps"][1]["role"], "forced")
        self.assertFalse(plan["steps"][1]["unfreeze_ending"])
        self.assertNotIn("b4", [s["id"] for s in plan["steps"]])

    def test_batch_plan_upstream_hard_prerequisites_lock_and_block_skip(self):
        # 1. Continuing predecessor resolution mismatch + pending follower blocks Skip outdated.
        with self.subTest("resolution_mismatch_pending_blocks_skip"):
            sub = tempfile.mkdtemp(prefix="h3c-bp-res-")
            try:
                line = document([box("b1", 107), box("b2", 102)])
                parsed = rules.parse(json.dumps(line))
                manifest = {"version": 1, "name": os.path.basename(sub), "segments": [], "takes": []}
                _save_box(sub, manifest, parsed, 0, width=64, height=64)
                store.write_manifest(sub, manifest)
                plan = batch_plan.inspect(sub, parsed, {**KNOWN, "width": 96, "height": 96})
                self.assertEqual(plan["locked_required"]["b1"]["direction"], "upstream")
                self.assertEqual(plan["locked_required"]["b1"]["reason"], "Resolution changed")
                self.assertTrue(plan["skip_outdated_blocked"]["blocked"])
                self.assertTrue(plan["skip_outdated_blocked"]["blockers"])
                self.assertEqual([s["id"] for s in plan["steps"]], ["b1", "b2"])
                self.assertEqual(plan["steps"][0]["role"], "forced_outdated")
            finally:
                shutil.rmtree(sub)

        # 2. Review Focus #1: No lock deadlock when unrendered_count == 0.
        with self.subTest("no_lock_deadlock_when_no_unrendered"):
            sub = tempfile.mkdtemp(prefix="h3c-bp-deadlock-")
            try:
                line = document([box("b1", 107), box("b2", 102)])
                parsed = rules.parse(json.dumps(line))
                manifest = {"version": 1, "name": os.path.basename(sub), "segments": [], "takes": []}
                _save_box(sub, manifest, parsed, 0, width=64, height=64)
                _save_box(sub, manifest, parsed, 1, width=64, height=64)
                store.write_manifest(sub, manifest)
                new_known = {**KNOWN, "width": 96, "height": 96}
                both = batch_plan.inspect(sub, parsed, new_known, selected_outdated=["box:b1", "box:b2"])
                self.assertEqual(both["unrendered_count"], 0)
                self.assertIn("b1", both["locked_required"])
                self.assertEqual(both["locked_required"]["b1"]["caused_by_id"], "b2")
                self.assertEqual(both["locked_required"]["b1"]["direction"], "upstream")
                none_sel = batch_plan.inspect(sub, parsed, new_known, selected_outdated=[])
                self.assertEqual(none_sel["locked_required"], {})
                self.assertEqual(none_sel["steps"], [])
                self.assertFalse(none_sel["skip_outdated_blocked"]["blocked"])
            finally:
                shutil.rmtree(sub)

        # 3. Preview guides changed (guide_chain).
        with self.subTest("guide_chain"):
            sub = tempfile.mkdtemp(prefix="h3c-bp-guide-")
            try:
                line = document([box("b1", 107), box("b2", 102)])
                parsed = rules.parse(json.dumps(line))
                manifest = {"version": 1, "name": os.path.basename(sub), "segments": [], "takes": []}
                _save_box(sub, manifest, parsed, 0)
                store.write_manifest(sub, manifest)
                line["boxes"][0]["previews"] = [{"target": {"kind": "first"}, "frame": 0, "guide": _img("g1.png")}]
                plan = batch_plan.inspect(sub, rules.parse(json.dumps(line)), KNOWN)
                self.assertEqual(plan["locked_required"]["b1"]["reason"], "Preview guides changed")
                self.assertTrue(plan["skip_outdated_blocked"]["blocked"])
            finally:
                shutil.rmtree(sub)

        # 4. Appearance plates changed (plate_chain).
        with self.subTest("plate_chain"):
            sub = tempfile.mkdtemp(prefix="h3c-bp-plate-")
            try:
                line = document(
                    [box("b1", 107, prompt="Hero @image1"), box("b2", 102)],
                    plates=[{"id": "p1", "slot": "image1", "image": _img("p1.png")}],
                )
                parsed = rules.parse(json.dumps(line))
                manifest = {"version": 1, "name": os.path.basename(sub), "segments": [], "takes": []}
                _save_box(sub, manifest, parsed, 0)
                store.write_manifest(sub, manifest)
                line["boxes"][0]["plate_changes"] = [{"slot": "image1", "frame": 0, "revision": "p1"}]
                plan = batch_plan.inspect(sub, rules.parse(json.dumps(line)), KNOWN)
                self.assertEqual(plan["locked_required"]["b1"]["reason"], "Appearance plates changed")
                self.assertTrue(plan["skip_outdated_blocked"]["blocked"])
            finally:
                shutil.rmtree(sub)

        # 5. Timed text changed (text_chain).
        with self.subTest("text_chain"):
            sub = tempfile.mkdtemp(prefix="h3c-bp-text-")
            try:
                line = document([box("b1", 107), box("b2", 102)])
                parsed = rules.parse(json.dumps(line))
                manifest = {"version": 1, "name": os.path.basename(sub), "segments": [], "takes": []}
                _save_box(sub, manifest, parsed, 0, extra_timeline={"text_chain": "old-digest", "layout": "stale-layout"})
                store.write_manifest(sub, manifest)
                plan = batch_plan.inspect(sub, parsed, KNOWN)
                self.assertEqual(plan["locked_required"]["b1"]["reason"], "Timed text changed")
                self.assertTrue(plan["skip_outdated_blocked"]["blocked"])
            finally:
                shutil.rmtree(sub)

        # 6. Predecessor visual memory outdated.
        with self.subTest("predecessor_visual_memory_outdated"):
            sub = tempfile.mkdtemp(prefix="h3c-bp-prevmem-")
            try:
                line = document([
                    box("b1", 107, prompt="Src"),
                    box("b2", 102, memory="selected", memories=[{"box": "b1", "frame": 0, "label": "coat"}]),
                    box("b3", 102),
                ])
                parsed = rules.parse(json.dumps(line))
                manifest = {"version": 1, "name": os.path.basename(sub), "segments": [], "takes": []}
                _save_box(sub, manifest, parsed, 0)
                _save_box(sub, manifest, parsed, 1)
                store.write_manifest(sub, manifest)
                line["boxes"][0]["prompt"] = "Src edited"
                plan = batch_plan.inspect(sub, rules.parse(json.dumps(line)), KNOWN)
                self.assertEqual(plan["locked_required"]["b2"]["direction"], "upstream")
                self.assertEqual(plan["locked_required"]["b2"]["reason"], "Visual memory changed")
                self.assertTrue(plan["skip_outdated_blocked"]["blocked"])
            finally:
                shutil.rmtree(sub)

        # 7. context_frames > predecessor saved frames.
        with self.subTest("context_exceeds_saved_predecessor"):
            sub = tempfile.mkdtemp(prefix="h3c-bp-ctx-")
            try:
                line = document([box("b1", 22), box("b2", 102)])
                parsed = rules.parse(json.dumps(line))
                manifest = {"version": 1, "name": os.path.basename(sub), "segments": [], "takes": []}
                _save_box(sub, manifest, parsed, 0, known={**KNOWN, "context_frames": 22})
                store.write_manifest(sub, manifest)
                line["boxes"][0]["frames"] = 56
                plan = batch_plan.inspect(sub, rules.parse(json.dumps(line)), {**KNOWN, "context_frames": 39})
                self.assertEqual(plan["locked_required"]["b1"]["reason"], "Saved clip shorter than context frames")
                self.assertTrue(plan["skip_outdated_blocked"]["blocked"])
            finally:
                shutil.rmtree(sub)

        # 8. Visual-memory source: continuing clip with outdated source.
        with self.subTest("continuing_clip_outdated_memory_source"):
            sub = tempfile.mkdtemp(prefix="h3c-bp-mem-cont-")
            try:
                line = document([
                    box("b1", 107, prompt="Src"),
                    box("b2", 102, cut=True, prompt="Mid"),
                    box("b3", 102, memory="selected", memories=[{"box": "b1", "frame": 0, "label": "coat"}]),
                ])
                parsed = rules.parse(json.dumps(line))
                manifest = {"version": 1, "name": os.path.basename(sub), "segments": [], "takes": []}
                _save_box(sub, manifest, parsed, 0)
                _save_box(sub, manifest, parsed, 1)
                store.write_manifest(sub, manifest)
                line["boxes"][0]["prompt"] = "Src edited"
                plan = batch_plan.inspect(sub, rules.parse(json.dumps(line)), KNOWN)
                self.assertEqual(plan["locked_required"]["b1"]["direction"], "upstream")
                self.assertEqual(plan["locked_required"]["b1"]["reason"], "Visual memory source is outdated")
                self.assertTrue(plan["skip_outdated_blocked"]["blocked"])
            finally:
                shutil.rmtree(sub)

        # 9. Visual-memory source: Cut clip with resolution-mismatched source.
        with self.subTest("cut_clip_memory_source_resolution_mismatch"):
            sub = tempfile.mkdtemp(prefix="h3c-bp-mem-res-")
            try:
                line = document([
                    box("b1", 107, prompt="Src"),
                    box("b2", 107, cut=True, memory="selected", memories=[{"box": "b1", "frame": 0, "label": "coat"}]),
                ])
                parsed = rules.parse(json.dumps(line))
                manifest = {"version": 1, "name": os.path.basename(sub), "segments": [], "takes": []}
                _save_box(sub, manifest, parsed, 0, width=64, height=64)
                store.write_manifest(sub, manifest)
                plan = batch_plan.inspect(sub, parsed, {**KNOWN, "width": 96, "height": 96})
                self.assertEqual(plan["locked_required"]["b1"]["direction"], "upstream")
                self.assertEqual(plan["locked_required"]["b1"]["reason"], "Visual memory source resolution changed")
                self.assertTrue(plan["skip_outdated_blocked"]["blocked"])
            finally:
                shutil.rmtree(sub)

    def test_batch_plan_memory_and_loop_dependents_soft_vs_done(self):
        # Done loop/memory dependent is auto-pulled into auto_dependents and steps.
        line = document([
            box("b1", 107, prompt="Start"),
            box("b2", 107, cut=True, prompt="Middle"),
            box("b3", 107, cut=True, loop_to_start=True, memory="selected",
                memories=[{"box": "b1", "frame": 0, "label": "start"}]),
        ])
        parsed = rules.parse(json.dumps(line))
        manifest = self._manifest()
        _save_box(self.folder, manifest, parsed, 0, video=_dummy_video(self.folder, "seg_0001.mp4"))
        _save_box(self.folder, manifest, parsed, 1)
        _save_box(self.folder, manifest, parsed, 2)
        store.write_manifest(self.folder, manifest)

        # Editing Clip 1's prompt marks b1 outdated while b3 remains done on disk.
        line["boxes"][0]["prompt"] = "Start edited"
        plan = self._plan(line, selected_outdated=["box:b1"])
        self.assertEqual(plan["box_meta"]["b1"]["status"], "outdated")
        self.assertEqual(plan["box_meta"]["b3"]["status"], "done")
        self.assertIn("b3", plan["auto_dependents"])
        self.assertEqual(plan["auto_dependents"]["b3"]["caused_by_id"], "b1")
        self.assertEqual([s["id"] for s in plan["steps"]], ["b1", "b3"])
        self.assertEqual(plan["steps"][1]["role"], "forced")

        # When b3 is itself outdated and omitted from selected_outdated, it is NOT locked or forced.
        line["boxes"][2]["prompt"] = "End edited"
        plan2 = self._plan(line, selected_outdated=["box:b1"])
        self.assertEqual(plan2["box_meta"]["b3"]["status"], "outdated")
        self.assertNotIn("b3", plan2["locked_required"])
        self.assertNotIn("b3", plan2["auto_dependents"])
        self.assertEqual([s["id"] for s in plan2["steps"]], ["b1"])

    def test_batch_plan_excludes_imported_source_take_and_freeze(self):
        line = document(
            [
                box("b1", 107, prompt="Start"),
                box("imp", 56, cut=True, imported=True, import_name="clip.mp4"),
                box("spl", 56, cut=True, source_take="2026-12-23T12:01:00", memory="selected",
                    memories=[{"box": "b1", "frame": 0, "label": "start"}]),
                box("frz", 24, cut=True, freeze={"source_take": "2026-12-23T12:01:00", "source_frame": 0, "frames": 24},
                    loop_to_start=True),
            ],
            requires=["imported-videos-1", "clip-edits-1"],
        )
        parsed = rules.parse(json.dumps(line))
        manifest = self._manifest()
        video = _dummy_video(self.folder, "seg_0001.mp4")
        _save_box(self.folder, manifest, parsed, 0, video=video)
        manifest["segments"].append({
            "index": 2, "stem": "seg_0002", "frames": 56, "context_frames": 0,
            "imported": True, "created": "2026-12-23T12:02:00",
            "timeline": {"box": "imp", "imported": True},
            "video": _dummy_video(self.folder, "seg_0002.mp4"),
        })
        store.write_manifest(self.folder, manifest)
        line["boxes"][0]["prompt"] = "Start edited"
        plan = self._plan(line)
        self.assertEqual(plan["order"], ["b1"])
        self.assertEqual(list(plan["box_meta"].keys()), ["b1"])
        self.assertEqual([item["id"] for item in plan["outdated_items"]], ["b1"])
        self.assertEqual(plan["locked_required"], {})
        self.assertEqual(plan["auto_dependents"], {})
        self.assertEqual([s["id"] for s in plan["steps"]], ["b1"])

    def test_batch_plan_trimmed_outdated_clip_simulates_post_commit_length(self):
        line = document(
            [
                box("b1", 107, prompt="Shot 1", trim_in=0, trim_out=30),
                box("b2", 102, prompt="Shot 2"),
            ],
            requires=["clip-edits-1"],
        )
        parsed = rules.parse(json.dumps(line))
        manifest = self._manifest()
        _save_box(self.folder, manifest, parsed, 0)
        _save_box(self.folder, manifest, parsed, 1)
        store.write_manifest(self.folder, manifest)

        # Prompt change makes Clip 1 outdated; trim_out=30 snaps post-commit length to 22 (< 39).
        line["boxes"][0]["prompt"] = "Shot 1 edited"
        plan = self._plan(line)
        self.assertTrue(plan["box_meta"]["b1"]["incompatible_rebuild"])
        self.assertEqual(plan["box_meta"]["b1"]["required_continuations"], ["b2"])
        self.assertIn("b2", plan["locked_required"])
        self.assertEqual(plan["locked_required"]["b2"]["direction"], "downstream")
        self.assertEqual([s["id"] for s in plan["steps"]], ["b1", "b2"])
        self.assertTrue(plan["steps"][0]["unfreeze_ending"])
        self.assertEqual(plan["steps"][1]["role"], "forced")

    def test_batch_plan_track_mode_order_layers_and_affected_bridges(self):
        line = document(
            [
                # Intentionally out of array order: b2 starts at 0, b1 at 107, b3 at 214, b4 at 321 (loop_to_start).
                box("b1", 107, track="v1", start=107, cut=True, prompt="Second",
                    layers=[{
                        "id": "l1", "seed": 2, "prompt": "Alt layer", "first": "", "last": "",
                        "memory": "off", "memories": [], "dialogue": "cues",
                    }],
                    switch={"fade": 0, "cuts": [{"at": 40, "to": "l1"}]}),
                box("b2", 107, track="v1", start=0, cut=True, prompt="First"),
                box("b3", 107, track="v1", start=214, cut=True, prompt="Third"),
                box("b4", 107, track="v1", start=321, cut=True, prompt="Last", loop_to_start=True),
            ],
            requires=["timeline-tracks-1", "video-layers-1"],
            tracks=[{"id": "v1", "type": "video", "name": "Video 1"}],
            bridges=[
                {"before": "b1", "frames": 12, "seed": 5, "prompt": "Bridge 2->1"},
                {"before": "b4", "mode": "replace", "left": 6, "right": 6, "seed": 6,
                 "prompt": "Replace 3->4", "selected": "cand1"},
            ],
        )
        parsed = rules.parse(json.dumps(line))
        self.assertEqual([parsed.boxes[i].id for i in rules.render_order(parsed)], ["b2", "b1", "b3", "b4"])
        manifest = self._manifest()
        _save_box(self.folder, manifest, parsed, 0, video=_dummy_video(self.folder, "seg_0001.mp4"))
        _save_box(self.folder, manifest, parsed, 1, video=_dummy_video(self.folder, "seg_0002.mp4"))
        _save_box(self.folder, manifest, parsed, 2, video=_dummy_video(self.folder, "seg_0003.mp4"))
        _save_box(self.folder, manifest, parsed, 3, video=_dummy_video(self.folder, "seg_0004.mp4"))

        # Save an outdated video layer l1 on b1.
        layer_entry = {
            "layer": "l1",
            "stem": layers.stem("l1"),
            "frames": 107,
            "context_frames": 0,
            "latent_width": 64,
            "latent_height": 64,
            "created": "2026-12-23T12:10:00",
            "timeline": {
                "layer": "l1",
                "layout": "stale-layer-layout",
                "settings": layers.settings(parsed, 0, parsed.layers["b1"][0], KNOWN, KNOWN["context_frames"]),
            },
        }
        store.save_segment(
            self.folder, layer_entry,
            torch.zeros(1, 24, timing.tokens_for_frames(107), 4, 4),
            torch.zeros(1, 32, 2, timing.ticks_for_frames(107)), None,
        )
        manifest["layers"] = [layer_entry]

        # Save a done insert bridge before b1 (touches b2 and b1).
        bridge_spec = parsed.bridges[0]
        bridge_key = bridges.key(
            parsed, bridge_spec,
            bridges.settings(64, 64, 39, True, audio_context_frames=0),
            folder=self.folder, manifest=manifest,
        )
        bridge_entry = {
            "box": "b1",
            "stem": bridges.stem("b1"),
            "frames": 12 + 39,
            "context_frames": 39,
            "latent_width": 64,
            "latent_height": 64,
            "created": "2026-12-23T12:11:00",
            "video": _dummy_video(self.folder, bridges.stem("b1") + ".mp4"),
            "timeline": {
                **bridge_key,
                "bridge": "b1",
                "from": bridges.link(self.folder, manifest["segments"][1], box_id="b2"),
                "to": bridges.link(self.folder, manifest["segments"][0], box_id="b1"),
            },
        }
        store.save_segment(
            self.folder, bridge_entry,
            torch.zeros(1, 24, timing.tokens_for_frames(12 + 39 + 39), 4, 4),
            torch.zeros(1, 32, 2, timing.ticks_for_frames(12 + 39 + 39)), None,
        )
        manifest["bridges"] = [bridge_entry]

        # Save a done replacement bridge before b4 (touches b3 and b4).
        rep_spec = parsed.replacements[0]
        rep_idx = replacement.position(parsed, rep_spec)
        by_idx = {e["index"]: e for e in manifest["segments"]}
        links = [bridges.link(self.folder, by_idx[n]) for n in (rep_idx, rep_idx + 1)]
        region = replacement.region_key(replacement.static_key(parsed, rep_spec, 39), *links)
        rep_spec["review"] = region
        line["bridges"][1]["review"] = region
        rep_video = _dummy_video(self.folder, "replace_b4_cand1.mp4")
        manifest["replacements"] = [{
            "box": "b4",
            "candidate": "cand1",
            "stem": "replace_b4_cand1",
            "frames": 12,
            "played": 12,
            "created": "2026-12-23T12:12:00",
            "video": rep_video,
            "timeline": {
                "region": region,
                "recipe": replacement.recipe(parsed, rep_spec),
                "settings": bridges.settings(64, 64, 39, True, audio_context_frames=0),
            },
        }]
        # Mark b1 and b3 outdated so b1 -> l1, b3 follows in track render order, bridge b1 is appended,
        # and done replacement b4 (touching b3) is listed in affected_replacements (never queued).
        manifest["segments"][0]["timeline"]["layout"] = "stale-b1"
        manifest["segments"][2]["timeline"]["layout"] = "stale-b3"
        store.write_manifest(self.folder, manifest)

        plan = self._plan(line)
        self.assertEqual(plan["order"], ["b2", "b1", "b3", "b4"])
        self.assertEqual(
            [(s["kind"], s["id"], s["role"]) for s in plan["steps"]],
            [
                ("box", "b1", "outdated"),
                ("layer", "l1", "outdated"),
                ("box", "b3", "outdated"),
                ("bridge", "b1", "affected"),
            ],
        )
        self.assertEqual([r["id"] for r in plan["affected_replacements"]], ["b4"])

    def test_batch_plan_deferred_when_settings_unresolved(self):
        line = document([box("b1", 107, prompt="Shot 1"), box("b2", 102, prompt="Shot 2")])
        parsed = rules.parse(json.dumps(line))
        manifest = self._manifest()
        _save_box(self.folder, manifest, parsed, 0)
        _save_box(self.folder, manifest, parsed, 1)
        store.write_manifest(self.folder, manifest)
        line["boxes"][0]["prompt"] = "Shot 1 edited"

        plan = self._plan(line, known={**KNOWN, "width": None})
        self.assertTrue(plan["ok"])
        self.assertTrue(plan["box_meta"]["b1"]["deferred"])
        self.assertFalse(plan["box_meta"]["b1"]["incompatible_rebuild"])
        self.assertTrue(plan["outdated_items"][0]["deferred"])

    def test_batch_plan_is_read_only_and_resolves_linked_scalars(self):
        line = document(
            [box("b2", 107), box("b1", 107, cut=True)],
            bridges=[{"before": "b1", "frames": 12, "seed": 5, "prompt": "Bridge"}],
        )
        parsed = rules.parse(json.dumps(line))
        manifest = self._manifest()
        # Write manifest with intentionally swapped indices so store.align would mutate it if written.
        manifest["segments"] = [
            {
                "index": 1, "stem": "seg_0001", "frames": 107, "context_frames": 0,
                "latent_width": 64, "latent_height": 64, "created": "2026-12-23T12:01:00",
                "timeline": {"box": "b1", "layout": rules.layout_key(parsed, 1, 39),
                             "settings": rules.box_settings(True, "t2va", 64, 64, 39, True, "match")},
            },
            {
                "index": 2, "stem": "seg_0002", "frames": 107, "context_frames": 0,
                "latent_width": 64, "latent_height": 64, "created": "2026-12-23T12:02:00",
                "timeline": {"box": "b2", "layout": rules.layout_key(parsed, 0, 39),
                             "settings": rules.box_settings(True, "t2va", 64, 64, 39, True, "match")},
            },
        ]
        for entry in manifest["segments"]:
            store.save_segment(
                self.folder, entry,
                torch.zeros(1, 24, timing.tokens_for_frames(107), 4, 4),
                torch.zeros(1, 32, 2, timing.ticks_for_frames(107)), None,
            )
        store.write_manifest(self.folder, manifest)
        manifest_path = os.path.join(self.folder, store.MANIFEST)
        with open(manifest_path, "rb") as handle:
            before_bytes = handle.read()

        graph = {
            "1": {"inputs": {"width": ["2", 0]}},
            "2": {"class_type": "PrimitiveInt", "inputs": {"value": 64}},
        }
        with mock.patch.object(nodes, "sequences_root", return_value=os.path.dirname(self.folder)), \
                mock.patch.object(bridges, "states", wraps=bridges.states) as bridges_spy:
            result = batch_plan.request({
                "name": os.path.basename(self.folder),
                "timeline": json.dumps(line),
                "settings": {**KNOWN, "width": None, "pin_target_audio": True},
                "workflow": graph,
                "timeline_node": "1",
            })
        self.assertTrue(result["ok"], result)
        self.assertFalse(result["box_meta"]["b2"]["deferred"])
        bridges_spy.assert_called_once()
        self.assertTrue(bridges_spy.call_args.kwargs.get("pin_target_audio"))
        with open(manifest_path, "rb") as handle:
            self.assertEqual(handle.read(), before_bytes)

    def test_batch_plan_waiting_bridge_on_missing_imported_clip_not_auto_rendered(self):
        line = document(
            [
                box("imp", 56, cut=True, imported=True, import_name="missing.mp4"),
                box("b2", 107, cut=True, prompt="After missing"),
            ],
            requires=["imported-videos-1"],
            bridges=[{"before": "b2", "frames": 12, "seed": 5, "prompt": "Bridge imp->b2"}],
        )
        parsed = rules.parse(json.dumps(line))
        manifest = self._manifest()
        # Only b2 is rendered; imported clip imp has no media file on disk.
        _save_box(self.folder, manifest, parsed, 1, video=_dummy_video(self.folder, "seg_0002.mp4"))
        store.write_manifest(self.folder, manifest)

        plan = self._plan(line)
        self.assertEqual(len(plan["bridges_meta"]), 1)
        bridge_meta = plan["bridges_meta"][0]
        self.assertEqual(bridge_meta["status"], "waiting")
        self.assertFalse(bridge_meta["can_auto_render"])
        self.assertEqual(plan["unrendered_count"], 0)
        self.assertEqual(plan["steps"], [])

    def test_batch_plan_mutual_hard_dependency_cycle_metadata(self):
        # Without unrendered clips: b1 <-> b2 form a mutual hard-dependency cycle.
        line = document([box("b1", 107), box("b2", 102)])
        parsed = rules.parse(json.dumps(line))
        manifest = self._manifest()
        _save_box(self.folder, manifest, parsed, 0, width=64, height=64)
        _save_box(self.folder, manifest, parsed, 1, width=64, height=64)
        store.write_manifest(self.folder, manifest)

        new_known = {**KNOWN, "width": 96, "height": 96}
        plan = self._plan(line, known=new_known, selected_outdated=None)
        self.assertEqual(plan["unrendered_count"], 0)
        self.assertFalse(plan["locked_required"]["b1"]["by_unrendered"])
        self.assertEqual(plan["locked_required"]["b1"]["mutual_group"], ["b1", "b2"])
        self.assertFalse(plan["locked_required"]["b2"]["by_unrendered"])
        self.assertEqual(plan["locked_required"]["b2"]["mutual_group"], ["b1", "b2"])

        # With pending Clip 3 continuing b2: both b1 and b2 are locked by unrendered work.
        line_with_pending = document([box("b1", 107), box("b2", 102), box("b3", 102)])
        plan_pending = self._plan(line_with_pending, known=new_known, selected_outdated=None)
        self.assertTrue(plan_pending["locked_required"]["b1"]["by_unrendered"])
        self.assertEqual(plan_pending["locked_required"]["b1"]["mutual_group"], [])
        self.assertTrue(plan_pending["locked_required"]["b2"]["by_unrendered"])
        self.assertEqual(plan_pending["locked_required"]["b2"]["mutual_group"], [])

    def test_batch_plan_externally_required_cycle_stays_locked_until_outer_unchecked(self):
        # b3 -> b1 <-> b2: Clips 1-2 continue each other and Clip 3 (Cut) pulls visual memory from Clip 1.
        line = document([
            box("b1", 107, prompt="Start"),
            box("b2", 102, prompt="Continue"),
            box("b3", 107, cut=True, memory="selected", memories=[{"box": "b1", "frame": 0, "label": "start"}]),
        ])
        parsed = rules.parse(json.dumps(line))
        manifest = self._manifest()
        _save_box(self.folder, manifest, parsed, 0, width=64, height=64)
        _save_box(self.folder, manifest, parsed, 1, width=64, height=64)
        _save_box(self.folder, manifest, parsed, 2, width=64, height=64)
        store.write_manifest(self.folder, manifest)

        # Shorten b1 so b1 <-> b2 forms a real mutual hard cycle under the resolution change.
        line["boxes"][0]["frames"] = 22
        new_known = {**KNOWN, "width": 96, "height": 96}

        all_three = self._plan(line, known=new_known, selected_outdated=["box:b1", "box:b2", "box:b3"])
        self.assertEqual(all_three["unrendered_count"], 0)
        self.assertEqual(all_three["locked_required"]["b1"]["mutual_group"], [])
        self.assertEqual(all_three["locked_required"]["b1"]["caused_by_id"], "b3")
        self.assertEqual(all_three["locked_required"]["b2"]["mutual_group"], [])
        self.assertEqual(all_three["locked_required"]["b2"]["caused_by_id"], "b3")
        self.assertNotIn("b3", all_three["locked_required"])

        without_outer = self._plan(line, known=new_known, selected_outdated=["box:b1", "box:b2"])
        self.assertFalse(without_outer["locked_required"]["b1"]["by_unrendered"])
        self.assertEqual(without_outer["locked_required"]["b1"]["mutual_group"], ["b1", "b2"])
        self.assertFalse(without_outer["locked_required"]["b2"]["by_unrendered"])
        self.assertEqual(without_outer["locked_required"]["b2"]["mutual_group"], ["b1", "b2"])

    def test_batch_plan_soft_cycle_and_pending_soft_chain_skip_semantics(self):
        with self.subTest("soft_cycle_unlockable_no_deadlock"):
            box_meta = {
                "a": {
                    "id": "a", "number": 1, "status": "outdated", "reason": "Resolution changed",
                    "following_id": None, "incompatible_rebuild": False, "incompatible_reason": "",
                    "required_continuations": [], "upstream_prerequisites": [],
                    "memory_loop_dependents": [
                        {"id": "d", "number": 2, "kind": "memory", "reason": "Uses visual memory from Clip 1"},
                    ],
                },
                "d": {
                    "id": "d", "number": 2, "status": "done", "reason": "",
                    "following_id": None, "incompatible_rebuild": False, "incompatible_reason": "",
                    "required_continuations": [],
                    "upstream_prerequisites": [{"id": "b", "number": 3, "reason": "Resolution changed"}],
                    "memory_loop_dependents": [],
                },
                "b": {
                    "id": "b", "number": 3, "status": "outdated", "reason": "Resolution changed",
                    "following_id": None, "incompatible_rebuild": False, "incompatible_reason": "",
                    "required_continuations": [],
                    "upstream_prerequisites": [{"id": "a", "number": 1, "reason": "Resolution changed"}],
                    "memory_loop_dependents": [],
                },
            }
            res = batch_plan.resolve_steps(["a", "d", "b"], box_meta, [], [], ["box:a", "box:b"])
            self.assertFalse(res["locked_required"]["a"]["by_unrendered"])
            self.assertEqual(res["locked_required"]["a"]["mutual_group"], ["a", "b"])
            self.assertFalse(res["locked_required"]["b"]["by_unrendered"])
            self.assertEqual(res["locked_required"]["b"]["mutual_group"], ["a", "b"])

        with self.subTest("pending_soft_done_hard_outdated_allows_skip"):
            box_meta = {
                "a": {
                    "id": "a", "number": 1, "status": "outdated", "reason": "Resolution changed",
                    "following_id": None, "incompatible_rebuild": False, "incompatible_reason": "",
                    "required_continuations": [], "upstream_prerequisites": [],
                    "memory_loop_dependents": [],
                },
                "d": {
                    "id": "d", "number": 2, "status": "done", "reason": "",
                    "following_id": None, "incompatible_rebuild": False, "incompatible_reason": "",
                    "required_continuations": [],
                    "upstream_prerequisites": [{"id": "a", "number": 1, "reason": "Resolution changed"}],
                    "memory_loop_dependents": [],
                },
                "p": {
                    "id": "p", "number": 3, "status": "pending", "reason": "",
                    "following_id": None, "incompatible_rebuild": False, "incompatible_reason": "",
                    "required_continuations": [], "upstream_prerequisites": [],
                    "memory_loop_dependents": [
                        {"id": "d", "number": 2, "kind": "memory", "reason": "Uses visual memory from Clip 3"},
                    ],
                },
            }
            res = batch_plan.resolve_steps(["a", "d", "p"], box_meta, [], [], ["box:a"])
            self.assertTrue(res["locked_required"]["a"]["by_unrendered"])
            self.assertEqual(res["locked_required"]["a"]["mutual_group"], [])
            self.assertFalse(res["skip_outdated_blocked"]["blocked"])
            self.assertEqual(res["skip_outdated_blocked"]["blockers"], [])

    def test_batch_plan_handles_box_length_value_error_from_regeneration_reason(self):
        line = document([
            box("b1", 107, prompt="Start"),
            box("b2", 306, prompt="Long continuation"),
            box("b3", 102, prompt="Follower"),
        ])
        parsed = rules.parse(json.dumps(line))
        manifest = self._manifest()
        _save_box(self.folder, manifest, parsed, 0)
        _save_box(self.folder, manifest, parsed, 1)
        _save_box(self.folder, manifest, parsed, 2)
        store.write_manifest(self.folder, manifest)

        # Raising context_frames to 90 pushes continuing b2 past max_frames - context_frames (306 + 90 > 362).
        plan = self._plan(line, known={**KNOWN, "context_frames": 90})
        self.assertTrue(plan["ok"])
        self.assertTrue(plan["box_meta"]["b2"]["incompatible_rebuild"])
        self.assertFalse(plan["box_meta"]["b2"]["incompatible_reason"].startswith("H3 Timeline: "))
        self.assertIn("306", plan["box_meta"]["b2"]["incompatible_reason"])
        self.assertEqual(plan["box_meta"]["b2"]["required_continuations"], ["b3"])

    def test_batch_plan_request_guards_malformed_workflow_and_empty_audio_context(self):
        line = document([box("b1", 107, prompt="Start")])
        parsed = rules.parse(json.dumps(line))
        manifest = self._manifest()
        _save_box(self.folder, manifest, parsed, 0)
        store.write_manifest(self.folder, manifest)

        plan = self._plan(line, known={**KNOWN, "audio_context_frames": ""})
        self.assertTrue(plan["ok"])

        with mock.patch.object(nodes, "sequences_root", return_value=os.path.dirname(self.folder)):
            bad_graph = batch_plan.request({
                "name": os.path.basename(self.folder),
                "timeline": json.dumps(line),
                "settings": {**KNOWN},
                "workflow": ["not-a-dict"],
                "timeline_node": "1",
            })
            self.assertFalse(bad_graph["ok"])
            bad_node = batch_plan.request({
                "name": os.path.basename(self.folder),
                "timeline": json.dumps(line),
                "settings": {**KNOWN},
                "workflow": {"1": "not-a-dict"},
                "timeline_node": "1",
            })
            self.assertFalse(bad_node["ok"])

    def test_batch_plan_route_registered(self):
        self.assertEqual(routes.BATCH_PLAN_ROUTE, "/h3c/timeline/batch-plan")

        class _FakeRequest:
            async def json(self):
                return ["not-an-object"]

        response = asyncio.run(routes.timeline_batch_plan(_FakeRequest()))
        self.assertEqual(response.status, 400)
        payload = json.loads(response.text)
        self.assertFalse(payload["ok"])

    def test_batch_plan_include_all_selects_done_clips_layers_and_bridges_in_order(self):
        line = document(
            [
                box("b1", 107, prompt="Start"),
                box("b2", 102, prompt="Continue"),
                box(
                    "b3", 107, cut=True, prompt="After cut",
                    layers=[{"id": "l1", "prompt": "Alt angle", "seed": 42}],
                    switch={"fade": 0, "cuts": [{"at": 40, "to": "l1"}]},
                ),
                {"id": "imp", "frames": 39, "cut": True, "prompt": "", "imported": True},
            ],
            requires=["video-layers-1", "imported-videos-1"],
            bridges=[{"before": "b3", "frames": 12, "prompt": "Bridge", "seed": 99}],
        )
        parsed = rules.parse(json.dumps(line))
        manifest = self._manifest()
        _save_box(self.folder, manifest, parsed, 0, video=_dummy_video(self.folder, "seg_0001.mp4"))
        _save_box(self.folder, manifest, parsed, 1, video=_dummy_video(self.folder, "seg_0002.mp4"))
        _save_box(self.folder, manifest, parsed, 2, video=_dummy_video(self.folder, "seg_0003.mp4"))

        # Save a done video layer l1 on b3.
        layer_spec = parsed.layers["b3"][0]
        layer_entry = {
            "layer": "l1",
            "stem": layers.stem("l1"),
            "frames": 107,
            "context_frames": 0,
            "latent_width": 64,
            "latent_height": 64,
            "created": "2026-12-23T12:10:00",
            "timeline": {
                "layer": "l1",
                "layout": layers.layer_key(parsed, 2, layer_spec, KNOWN["context_frames"]),
                "settings": layers.settings(parsed, 2, layer_spec, KNOWN, KNOWN["context_frames"]),
            },
        }
        store.save_segment(
            self.folder, layer_entry,
            torch.zeros(1, 24, timing.tokens_for_frames(107), 4, 4),
            torch.zeros(1, 32, 2, timing.ticks_for_frames(107)), None,
        )
        manifest["layers"] = [layer_entry]

        # Save a done insert bridge before b3 (touches b2 and b3).
        bridge_spec = parsed.bridges[0]
        bridge_key = bridges.key(
            parsed, bridge_spec,
            bridges.settings(64, 64, 39, True, audio_context_frames=0),
            folder=self.folder, manifest=manifest,
        )
        bridge_entry = {
            "box": "b3",
            "stem": bridges.stem("b3"),
            "frames": 12 + 39,
            "context_frames": 39,
            "latent_width": 64,
            "latent_height": 64,
            "created": "2026-12-23T12:11:00",
            "video": _dummy_video(self.folder, bridges.stem("b3") + ".mp4"),
            "timeline": {
                **bridge_key,
                "bridge": "b3",
                "from": bridges.link(self.folder, manifest["segments"][1], box_id="b2"),
                "to": bridges.link(self.folder, manifest["segments"][2], box_id="b3"),
            },
        }
        store.save_segment(
            self.folder, bridge_entry,
            torch.zeros(1, 24, timing.tokens_for_frames(12 + 39 + 39), 4, 4),
            torch.zeros(1, 32, 2, timing.ticks_for_frames(12 + 39 + 39)), None,
        )
        manifest["bridges"] = [bridge_entry]
        store.write_manifest(self.folder, manifest)

        # Default (include_all=False): rendered_items populated, steps empty because everything is done.
        default_plan = batch_plan.inspect(self.folder, parsed, KNOWN)
        self.assertTrue(default_plan["ok"])
        self.assertEqual(default_plan["fps"], timing.FPS)
        self.assertEqual(default_plan["box_meta"]["b1"]["frames"], 107)
        self.assertEqual(default_plan["box_meta"]["b2"]["frames"], 102)
        self.assertEqual(default_plan["box_meta"]["b3"]["frames"], 107)
        self.assertEqual(default_plan["bridges_meta"][0]["frames"], 12)
        self.assertEqual(default_plan["outdated_items"], [])
        self.assertEqual([item["key"] for item in default_plan["rendered_items"]], ["box:b1", "box:b2", "box:b3", "layer:l1"])
        self.assertEqual(default_plan["steps"], [])

        # include_all=True: all eligible done boxes, layers, and bridges included in canonical order with unfreeze_ending.
        all_plan = batch_plan.inspect(self.folder, parsed, KNOWN, include_all=True)
        self.assertTrue(all_plan["ok"])
        self.assertEqual(all_plan["locked_required"], {})
        self.assertEqual(
            [(s["kind"], s["id"], s["role"], s.get("unfreeze_ending"), s["defer_full_video"]) for s in all_plan["steps"]],
            [
                ("box", "b1", "rerender", True, True),
                ("box", "b2", "rerender", False, True),
                ("box", "b3", "rerender", False, True),
                ("layer", "l1", "rerender", None, True),
                ("bridge", "b3", "affected", None, False),
            ],
        )

        # Unchecking b2 keeps b1's ending frozen (unfreeze_ending=False) and skips b2 cleanly.
        partial_plan = batch_plan.inspect(
            self.folder, parsed, KNOWN, selected_outdated=["box:b1", "box:b3"], include_all=True,
        )
        self.assertEqual(
            [(s["kind"], s["id"], s["role"], s.get("unfreeze_ending")) for s in partial_plan["steps"]],
            [
                ("box", "b1", "rerender", False),
                ("box", "b3", "rerender", False),
                ("bridge", "b3", "affected", None),
            ],
        )

        # request() validates boolean include_all.
        with mock.patch.object(nodes, "sequences_root", return_value=os.path.dirname(self.folder)):
            bad = batch_plan.request({
                "name": os.path.basename(self.folder),
                "timeline": json.dumps(line),
                "settings": {**KNOWN},
                "include_all": "yes",
            })
            self.assertFalse(bad["ok"])
            self.assertIn("include_all", bad["error"])


class OutdatedFollowerEndingFreezeTest(unittest.TestCase):
    """Single-clip renders must not freeze their ending to an already-outdated continuing follower."""

    def setUp(self):
        self.folder = tempfile.mkdtemp(prefix="h3c-outdated-follower-")

    def tearDown(self):
        shutil.rmtree(self.folder, ignore_errors=True)

    def _save_matched(self, manifest, parsed, idx, *, trigger_words="", extra_timeline=None, created=None, fill=0.0):
        ctx = KNOWN["context_frames"]
        slots = rules.box_slots(parsed, idx, ctx)
        fresh = rules.is_fresh(parsed, idx)
        box_frames, box_carried = rules.box_length(parsed, idx, ctx)
        total = box_frames + box_carried
        w, h = KNOWN["width"], KNOWN["height"]
        saved_settings = rules.box_settings(
            fresh, slots.mode, w, h, ctx, KNOWN["carry_audio"], KNOWN["ref_image_size"],
            audio_context_frames=KNOWN["audio_context_frames"],
            trigger_words=trigger_words,
        )
        empty_hashes = timeline_node.MediaHashes({}, {})
        tl_meta = {
            "box": parsed.boxes[idx].id,
            "layout": rules.layout_key(parsed, idx, ctx),
            "settings": saved_settings,
            "media": empty_hashes.of(slots),
            "references": empty_hashes.of(slots, keyframes=False),
        }
        by_idx = {e["index"]: e for e in manifest["segments"]}
        if parsed.boxes[idx].memory != "off":
            tl_meta["memories"] = visual_memory.records(
                parsed, idx, self.folder, by_idx, lambda _i, _e: True, w, h,
            )
        if extra_timeline:
            tl_meta.update(extra_timeline)
        entry = {
            "index": idx + 1,
            "stem": store.stem(idx + 1),
            "frames": total,
            "context_frames": box_carried,
            "latent_width": w,
            "latent_height": h,
            "created": created or f"2026-12-23T12:0{idx + 1}:00",
            "timeline": tl_meta,
        }
        store.save_segment(
            self.folder, entry,
            torch.full((1, 24, timing.tokens_for_frames(total), h // 16, w // 16), fill),
            torch.zeros(1, 32, 2, timing.ticks_for_frames(total)),
            None,
        )
        manifest["segments"] = [e for e in manifest["segments"] if e["index"] != idx + 1]
        manifest["segments"].append(entry)
        manifest["segments"].sort(key=lambda e: e["index"])
        store.write_manifest(self.folder, manifest)
        return entry

    def _run_render_box(self, line, render_box, *, frames, trigger_words="", fake_build_ending=False):
        seq_name = os.path.basename(self.folder)
        sequence = nodes.SequenceRef(seq_name, self.folder, render_box, None, None, None)
        segment = nodes.SegmentPlan(sequence, 0, 0, frames, (4, 4), None, None)
        payload = {**line, "render_box": render_box}
        ending_patch = (
            mock.patch.object(latents, "build_ending", side_effect=lambda lat, nv, na, *a, **kw: (lat, nv, na))
            if fake_build_ending
            else mock.patch.object(latents, "build_ending")
        )
        with mock.patch.object(nodes, "sequences_root", return_value=os.path.dirname(self.folder)), \
                mock.patch("h3_continuity.timeline_api.service.authorize_sequence", return_value=None), \
                mock.patch.object(conditioning, "encode", return_value=([], {})), \
                mock.patch.object(nodes, "prepare_segment", return_value=({}, [], None, segment, 0)), \
                mock.patch.object(timeline_node, "_status", return_value={}), \
                ending_patch as build_ending:
            output = timeline_node.H3C_Timeline.execute(
                clip=object(), vae=object(), name=seq_name,
                width=KNOWN["width"], height=KNOWN["height"],
                context_frames=str(KNOWN["context_frames"]),
                carry_audio=KNOWN["carry_audio"],
                ref_image_size=KNOWN["ref_image_size"],
                timeline=json.dumps(payload),
                trigger_words=trigger_words,
            )
        return segment, output[6], build_ending

    def test_trigger_words_changed_on_follower_skips_ending_freeze(self):
        line = document([box("a", 107, "Shot 1."), box("b", 102, "Shot 2.")])
        parsed = rules.parse(json.dumps(line))
        manifest = dict(version=1, name="seq", segments=[], takes=[])
        self._save_matched(manifest, parsed, 0, trigger_words="")
        self._save_matched(manifest, parsed, 1, trigger_words="")

        segment, info, build_ending = self._run_render_box(
            line, 1, frames=107, trigger_words="amv_kinetic, orryrivals",
        )
        build_ending.assert_not_called()
        self.assertIsNone(segment.ending_video)
        self.assertTrue(segment.preserve_following)
        self.assertNotIn("ending_context_frames", segment.timeline)
        self.assertIn("Following continuation is outdated", info)

    def test_follower_prompt_layout_changed_skips_ending_freeze(self):
        old_line = document([box("a", 107, "Shot 1."), box("b", 102, "Old follower prompt.")])
        old_parsed = rules.parse(json.dumps(old_line))
        manifest = dict(version=1, name="seq", segments=[], takes=[])
        self._save_matched(manifest, old_parsed, 0)
        self._save_matched(manifest, old_parsed, 1)

        new_line = document([box("a", 107, "Shot 1."), box("b", 102, "Updated follower prompt.")])
        segment, info, build_ending = self._run_render_box(new_line, 1, frames=107)
        build_ending.assert_not_called()
        self.assertIsNone(segment.ending_video)
        self.assertTrue(segment.preserve_following)
        self.assertNotIn("ending_context_frames", segment.timeline)
        self.assertIn("Following continuation is outdated", info)

    def test_follower_with_stale_upstream_memory_source_skips_ending_freeze(self):
        line = document([
            box("a", 107, "Establishing shot."),
            box("b", 107, "Cut shot.", cut=True),
            box("c", 102, "Continuing shot.", cut=False, memory="scene"),
        ])
        parsed = rules.parse(json.dumps(line))
        manifest = dict(version=1, name="seq", segments=[], takes=[])
        self._save_matched(manifest, parsed, 0, created="2026-12-23T12:01:00")
        self._save_matched(manifest, parsed, 1, created="2026-12-23T12:02:00")
        self._save_matched(manifest, parsed, 2, created="2026-12-23T12:03:00")
        # Re-render upstream box 1 (a) so box 3's saved memory record for box 1 is now stale.
        self._save_matched(manifest, parsed, 0, created="2026-12-24T12:01:00", fill=0.5)

        segment, info, build_ending = self._run_render_box(line, 2, frames=107)
        build_ending.assert_not_called()
        self.assertIsNone(segment.ending_video)
        self.assertTrue(segment.preserve_following)
        self.assertNotIn("ending_context_frames", segment.timeline)
        self.assertIn("Following continuation is outdated", info)

    def test_up_to_date_follower_with_scene_memory_still_freezes_ending(self):
        old_line = document([
            box("a", 107, "Establishing shot."),
            box("b", 107, "Cut shot.", cut=True),
            box("c", 102, "Continuing shot.", cut=False, memory="scene"),
        ])
        old_parsed = rules.parse(json.dumps(old_line))
        manifest = dict(version=1, name="seq", segments=[], takes=[])
        triggers = "amv_kinetic, orryrivals"
        self._save_matched(manifest, old_parsed, 0, trigger_words=triggers)
        self._save_matched(manifest, old_parsed, 1, trigger_words=triggers)
        self._save_matched(manifest, old_parsed, 2, trigger_words=triggers)

        # Edit only box 2 (b); continuing box 3 (c) is completely up-to-date on disk.
        edited_line = document([
            box("a", 107, "Establishing shot."),
            box("b", 107, "Edited cut shot.", cut=True, seed=99),
            box("c", 102, "Continuing shot.", cut=False, memory="scene"),
        ])
        segment, info, build_ending = self._run_render_box(
            edited_line, 2, frames=107, trigger_words=triggers, fake_build_ending=True,
        )
        build_ending.assert_called_once()
        self.assertEqual(segment.timeline.get("ending_context_frames"), 39)
        self.assertIn("Ending frozen to the first 39 frames of box 3", info)
