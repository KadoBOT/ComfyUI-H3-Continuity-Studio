"""Video layers render right after their clip, save beside the segments and show in the status."""

import json
import os
import shutil
import tempfile
import unittest
from unittest import mock

import torch

from h3_continuity import layers, store, timing

from .helpers import box, document

KNOWN = dict(width=64, height=64, context_frames=39, carry_audio=True, ref_image_size="match", audio_context_frames=0)


def video(layer_id, prompt="Another angle."):
    return {"id": layer_id, "seed": 7, "prompt": prompt, "first": "", "last": "", "previews": [], "memory": "off",
            "memories": [], "dialogue": "cues"}


def line(**extra):
    stacked = box("b", 90, "The lamp.", cut=True, exact=True, layers=[video("b2"), video("b3")],
                  switch={"cuts": [{"at": 30, "to": "b2"}, {"at": 60, "to": "b3"}], "fade": 6, "sound": "screen"})
    return document([box("a", 107), stacked, box("c", 73, "After.", cut=True)], requires=["video-layers-1"], **extra)


def write(folder, entry):
    store.save_segment(folder, entry, torch.zeros(1, 24, timing.tokens_for_frames(entry["frames"]), 4, 4),
                       torch.zeros(1, 32, 2, timing.ticks_for_frames(entry["frames"])), None)


class LayerRenderTest(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.mkdtemp(prefix="h3c-layers-")
        self.manifest = dict(version=1, name="seq", segments=[], takes=[])
        store.write_manifest(self.folder, self.manifest)

    def tearDown(self):
        shutil.rmtree(self.folder)

    def save_box(self, index, box_id, frames):
        entry = dict(index=index, stem=store.stem(index), frames=frames, context_frames=0, latent_width=64,
                     latent_height=64, created=f"2026-11-13T10:0{index}:00", timeline={"box": box_id})
        write(self.folder, entry)
        self.manifest["segments"].append(entry)
        store.write_manifest(self.folder, self.manifest)

    def save_layer(self, layer_id, clip_id="b"):
        entry = dict(layer=layer_id, box=clip_id, stem=layers.stem(layer_id), frames=90, context_frames=0,
                     latent_width=64, latent_height=64, created="2026-11-13T11:00:00",
                     timeline={"layer": layer_id, "box": clip_id, "layout": "old"})
        write(self.folder, entry)
        self.manifest.setdefault("layers", []).append(entry)
        store.write_manifest(self.folder, self.manifest)

    def run_timeline(self, timeline):
        from h3_continuity import conditioning, nodes, timeline_node
        sequence = nodes.SequenceRef("seq", self.folder, 1, None, None, None)
        segment = nodes.SegmentPlan(sequence, 0, 0, 90, (4, 4), None, None)
        with mock.patch.object(nodes, "sequences_root", return_value=os.path.dirname(self.folder)), \
                mock.patch("h3_continuity.timeline_api.service.authorize_sequence", return_value=None), \
                mock.patch.object(conditioning, "encode", return_value=([], {})), \
                mock.patch.object(nodes, "prepare_segment", return_value=({}, [], None, segment, 0)), \
                mock.patch.object(timeline_node, "_status", return_value={}):
            timeline_node.H3C_Timeline.execute(clip=object(), vae=object(), name=os.path.basename(self.folder),
                                               width=64, height=64, timeline=json.dumps(timeline))
        return segment

    def test_layers_render_right_after_their_clip(self):
        self.save_box(1, "a", 107)
        self.save_box(2, "b", 90)
        segment = self.run_timeline(line())
        self.assertEqual((segment.timeline["layer"], segment.timeline["box"]), ("b2", "b"))
        self.assertEqual(segment.timeline["layer_ids"], ["b2", "b3"])
        self.assertEqual(segment.timeline["seed"], 7)
        self.assertEqual(segment.timeline["settings"]["context_frames"], 0)
        self.assertFalse(segment.timeline_complete)
        self.save_layer("b2")
        self.assertEqual(self.run_timeline(line()).timeline["layer"], "b3")
        self.save_layer("b3")
        segment = self.run_timeline(line())
        self.assertEqual(segment.timeline["box"], "c")
        self.assertNotIn("layer", segment.timeline)
        self.assertTrue(segment.timeline_complete)

    def test_the_last_video_completes_the_timeline(self):
        self.save_box(1, "a", 107)
        self.save_box(2, "b", 90)
        self.save_box(3, "c", 73)
        self.save_layer("b2")
        segment = self.run_timeline(line())
        self.assertEqual(segment.timeline["layer"], "b3")
        self.assertTrue(segment.timeline_complete)

    def test_a_clip_is_not_complete_without_its_videos(self):
        self.save_box(1, "a", 107)
        segment = self.run_timeline(line())
        self.assertEqual(segment.timeline["box"], "b")
        self.save_box(2, "b", 90)
        self.save_layer("b2")
        self.save_layer("b3")
        self.manifest["segments"] = self.manifest["segments"][:1]
        store.write_manifest(self.folder, self.manifest)
        timeline = line()
        timeline["boxes"] = timeline["boxes"][:2]
        self.assertTrue(self.run_timeline(timeline).timeline_complete)
        self.manifest["layers"] = self.manifest["layers"][:1]
        store.write_manifest(self.folder, self.manifest)
        self.assertFalse(self.run_timeline(timeline).timeline_complete)

    def test_render_layer_waits_for_its_clip(self):
        self.save_box(1, "a", 107)
        with self.assertRaisesRegex(ValueError, r"^H3 Timeline: render clip 2 first; its video 2b plays inside it$"):
            self.run_timeline(line(render_layer="b2"))

    def test_render_layer_renders_that_video_again(self):
        self.save_box(1, "a", 107)
        self.save_box(2, "b", 90)
        self.save_layer("b2")
        self.assertEqual(self.run_timeline(line(render_layer="b2")).timeline["layer"], "b2")

    def test_save_layer_keeps_segments(self):
        from h3_continuity import latents, nodes
        self.save_box(1, "a", 107)
        self.save_layer("b2")
        self.save_layer("gone")
        before = store.load_manifest(self.folder)["segments"]
        sequence = nodes.SequenceRef("seq", self.folder, 2, None, None, None)
        segment = nodes.SegmentPlan(sequence, 0, 0, 90, (4, 4), None, None, box_order=["a", "b", "c"],
                                    timeline={"layer": "b2", "box": "b", "layout": "new", "layer_ids": ["b2", "b3"],
                                              "seed": 7})
        latent_video = torch.ones(1, 24, timing.tokens_for_frames(90), 4, 4)
        latent_audio = torch.ones(1, 32, 2, timing.ticks_for_frames(90))
        with mock.patch.object(latents, "split_h3_latent", return_value=(latent_video, latent_audio)), \
                mock.patch("h3_continuity.timeline_api.service.authorize_sequence", return_value=None):
            nodes.H3C_SaveSegment.execute(segment, {}, 24, False, 16, images=torch.rand(90, 64, 64, 3))
        saved = store.load_manifest(self.folder)
        self.assertEqual(saved["segments"], before)
        self.assertEqual([entry["layer"] for entry in saved["layers"]], ["b2"])
        entry = saved["layers"][0]
        self.assertEqual((entry["box"], entry["stem"], entry["timeline"]["layout"]), ("b", "layer@b2-2", "new"))
        self.assertNotIn("layer_ids", entry["timeline"])
        self.assertTrue(os.path.isfile(os.path.join(self.folder, "layer@b2-2.mp4")))
        self.assertTrue(store.has_segment_latents(self.folder, entry))
        self.assertEqual(sorted(take["layer"] for take in saved["takes"]), ["b2", "gone"])
        self.assertFalse(os.path.exists(os.path.join(self.folder, "layer@gone.safetensors")))

    def status(self, timeline):
        from h3_continuity import bridges, timeline as rules, timeline_node
        parsed = rules.parse(json.dumps(timeline))
        known = bridges.settings(64, 64, 39, True)
        with mock.patch("h3_continuity.timeline_api.service.authorize_sequence", return_value=None):
            return timeline_node._status("seq", self.folder, parsed, store.load_manifest(self.folder),
                                         lambda index, entry: True, known=known)

    def test_status_lists_videos(self):
        self.save_box(1, "a", 107)
        self.save_box(2, "b", 90)
        status = self.status(line())
        self.assertEqual(status["boxes"][1]["videos"], [{"id": "b2", "status": "next"}, {"id": "b3", "status": "pending"}])
        self.assertNotIn("videos", status["boxes"][0])
        self.assertEqual((status["layers_remaining"], status["done_layers"]), (2, []))
        self.assertEqual(status["message"], "Clip 2's video 2b is next.")

    def test_status_names_waiting_and_saved_videos(self):
        self.save_box(1, "a", 107)
        status = self.status(line())
        self.assertEqual([item["status"] for item in status["boxes"][1]["videos"]], ["waiting", "waiting"])
        self.assertEqual(status["boxes"][1]["videos"][0]["reason"], "render clip 2 first; its video 2b plays inside it")
        self.assertEqual(status["message"], "Box 2 is next.")
        self.save_box(2, "b", 90)
        self.save_layer("b2")
        item = self.status(line())["boxes"][1]["videos"][0]
        self.assertEqual(item["status"], "outdated")
        self.assertEqual(item["reason"], "Its prompt or settings changed since it was rendered.")

    def test_without_layers_status_is_unchanged(self):
        self.save_box(1, "a", 107)
        status = self.status(document([box("a", 107), box("c", 73, cut=True)]))
        for key in ("done_layers", "layers_remaining"):
            self.assertNotIn(key, status)
        self.assertTrue(all("videos" not in item for item in status["boxes"]))


class LayerBookkeepingTest(unittest.TestCase):
    def setUp(self):
        from h3_continuity import timeline as rules
        self.root = tempfile.mkdtemp(prefix="h3c-layer-books-")
        self.folder = os.path.join(self.root, "seq")
        os.makedirs(self.folder)
        self.parsed = rules.parse(json.dumps(line()))
        self.manifest = dict(version=1, name="seq", segments=[], takes=[])
        for index, (box_id, frames) in enumerate((("a", 107), ("b", 90)), 1):
            entry = dict(index=index, stem=store.stem(index), frames=frames, context_frames=0, latent_width=64,
                         latent_height=64, created=f"2026-11-13T10:0{index}:00", timeline={"box": box_id})
            write(self.folder, entry)
            self.manifest["segments"].append(entry)
        store.write_manifest(self.folder, self.manifest)

    def tearDown(self):
        shutil.rmtree(self.root)

    def layer_entry(self, layer_id="b2", seed=7):
        item = next(item for item in self.parsed.layers["b"] if item["id"] == layer_id)
        stem = layers.stem(layer_id)
        entry = dict(layer=layer_id, box="b", stem=stem, frames=90, context_frames=0, latent_width=64,
                     latent_height=64, created="2026-11-13T11:00:00",
                     video={"file": stem + ".mp4", "frames": 90, "fps": 24},
                     timeline={"layer": layer_id, "box": "b", "seed": seed,
                               "layout": layers.layer_key(self.parsed, 1, {**item, "seed": seed}, 39),
                               "settings": layers.settings(self.parsed, 1, item, KNOWN, 39)})
        write(self.folder, entry)
        with open(os.path.join(self.folder, entry["video"]["file"]), "wb") as handle:
            handle.write(b"video")
        return entry

    def archived(self, entry):
        import datetime
        self.manifest.setdefault("layers", []).append(entry)
        layers.archive(self.folder, self.manifest, entry, datetime.datetime(2026, 11, 13, 12))
        store.write_manifest(self.folder, self.manifest)

    def sequence(self):
        from h3_continuity import nodes, takes
        with mock.patch.object(nodes, "sequences_root", return_value=self.root):
            return takes._Sequence({"name": "seq", "timeline": json.dumps(line()), "settings": KNOWN})

    def test_layer_take_is_usable(self):
        from h3_continuity import takes
        self.archived(self.layer_entry(seed=99))
        sequence = self.sequence()
        [take] = sequence.takes_of("layer", "b2")
        self.assertEqual(takes._target(take["entry"]), ("layer", "b2"))
        self.assertEqual(sequence.why(take), "")
        self.assertEqual(takes.layer_fit(sequence, "b2", take), "")

    def test_layer_take_names_what_changed(self):
        from h3_continuity import takes
        entry = self.layer_entry()
        entry["timeline"]["layout"] = "old"
        write(self.folder, entry)
        self.archived(entry)
        sequence = self.sequence()
        [take] = sequence.takes_of("layer", "b2")
        self.assertEqual(sequence.why(take), "its prompt or settings changed since it was rendered")
        take["entry"] = {**take["entry"], "timeline": {**take["entry"]["timeline"], "layer": "zz"}}
        self.assertEqual(sequence.why(take), "its video isn't in the clip")
        take["entry"]["timeline"] = {**take["entry"]["timeline"], "box": "gone"}
        self.assertEqual(sequence.why(take), "its clip isn't in the Timeline")

    def test_delete_unusable_keeps_layer_takes(self):
        from h3_continuity import nodes, takes
        self.archived(self.layer_entry())
        with mock.patch.object(nodes, "sequences_root", return_value=self.root), \
                mock.patch("h3_continuity.timeline_api.service.authorize_sequence", return_value=None):
            found = takes.delete({"name": "seq", "timeline": json.dumps(line()), "settings": KNOWN,
                                  "scope": "unusable"})
        self.assertEqual((found["ok"], found["count"]), (True, 0))

    def fingerprint(self, manifest):
        from h3_continuity import regeneration
        seen = []
        dumps = json.dumps

        def capture(value, **kwargs):
            seen.append(value)
            return dumps(value, **kwargs)

        with mock.patch.object(regeneration.json, "dumps", side_effect=capture):
            digest = regeneration._fingerprint(self.folder, self.parsed, KNOWN, manifest, 0)
        return digest, seen[-1]

    def test_fingerprint_without_layers_is_unchanged(self):
        import dataclasses
        from h3_continuity import timeline as rules
        plain = rules.parse(json.dumps(document([box("a", 107), box("b", 90, cut=True)])))
        self.parsed = plain
        _, value = self.fingerprint(store.load_manifest(self.folder))
        fields = {field.name for field in dataclasses.fields(rules.Timeline)} - {"layers", "switches", "render_layer"}
        self.assertEqual(set(value[1]), fields)
        self.assertEqual(set(value[3]), {"segments", "bridges", "replacements"})

    def test_fingerprint_follows_layer_files(self):
        entry = self.layer_entry()
        manifest = {**store.load_manifest(self.folder), "layers": [entry]}
        before, value = self.fingerprint(manifest)
        self.assertIn("layers", value[1])
        self.assertEqual(value[3]["layers"], [entry])
        with open(os.path.join(self.folder, entry["video"]["file"]), "wb") as handle:
            handle.write(b"a longer video")
        self.assertNotEqual(self.fingerprint(manifest)[0], before)


class MainVisualMemoryLayerTest(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="h3c-layer-mem-")
        self.folder = os.path.join(self.root, "seq")
        os.makedirs(self.folder)
        self.manifest = dict(version=1, name="seq", segments=[], takes=[])
        store.write_manifest(self.folder, self.manifest)

    def tearDown(self):
        shutil.rmtree(self.root)

    def _timeline(self, *, c_memory="scene", c_memories=None, cuts=None, extra_boxes=None, **extra):
        switch = {
            "cuts": cuts if cuts is not None else [{"at": 30, "to": "b2"}, {"at": 60, "to": "b3"}],
            "fade": 6,
            "sound": "screen",
        }
        stacked = box("b", 90, "The lamp.", cut=True, exact=True, layers=[video("b2"), video("b3")], switch=switch)
        c_box = box("c", 73, "After.", cut=True, memory=c_memory)
        if c_memories is not None:
            c_box["memories"] = c_memories
        boxes = [box("a", 107), stacked, c_box, *(extra_boxes or [])]
        return document(boxes, requires=["video-layers-1"], **extra)

    def _save_box(self, index, box_id, frames, *, fill=0.0, timeline_extra=None, write_video=False):
        stem = store.stem(index)
        entry = dict(
            index=index,
            stem=stem,
            frames=frames,
            context_frames=0,
            latent_width=64,
            latent_height=64,
            created=f"2026-11-13T10:0{index}:00",
            timeline={"box": box_id, **(timeline_extra or {})},
        )
        if write_video:
            entry["video"] = {"file": stem + ".mp4", "frames": frames, "fps": 24}
        store.save_segment(
            self.folder,
            entry,
            torch.full((1, 24, timing.tokens_for_frames(frames), 4, 4), fill),
            torch.zeros(1, 32, 2, timing.ticks_for_frames(frames)),
            None,
        )
        if write_video:
            with open(os.path.join(self.folder, entry["video"]["file"]), "wb") as handle:
                handle.write(b"video")
        self.manifest["segments"] = [item for item in self.manifest["segments"] if item["index"] != index] + [entry]
        self.manifest["segments"].sort(key=lambda item: item["index"])
        store.write_manifest(self.folder, self.manifest)
        return entry

    def _save_layer(self, layer_id, *, clip_id="b", fill=1.0, with_pixels=False):
        stem = layers.stem(layer_id)
        entry = dict(
            layer=layer_id,
            box=clip_id,
            stem=stem,
            frames=90,
            context_frames=0,
            latent_width=64,
            latent_height=64,
            created=f"2026-11-13T11:00:0{0 if layer_id == 'b2' else 1}",
            timeline={"layer": layer_id, "box": clip_id, "layout": "old"},
        )
        store.save_segment(
            self.folder,
            entry,
            torch.full((1, 24, timing.tokens_for_frames(90), 4, 4), fill),
            torch.zeros(1, 32, 2, timing.ticks_for_frames(90)),
            None,
        )
        if with_pixels:
            store.save_memory_frames(self.folder, entry, torch.full((90, 64, 64, 3), 0.75))
        self.manifest["layers"] = [item for item in self.manifest.get("layers", []) if item["layer"] != layer_id] + [entry]
        store.write_manifest(self.folder, self.manifest)
        return entry

    def _rendered_c_entry(self, timeline_doc, *, seed=1, write_video=False):
        from h3_continuity import timeline as rules, visual_memory
        parsed = rules.parse(json.dumps(timeline_doc))
        entries = {entry["index"]: entry for entry in self.manifest["segments"]}
        layer_entries = {entry["layer"]: entry for entry in self.manifest.get("layers", [])}
        memories = visual_memory.records(parsed, 2, self.folder, entries, lambda i, e: True, 64, 64, layer_entries)
        plan = rules.plan_box(parsed, 2, 39, True, 64, 64, "match", {}, {}, audio_context_frames=0)
        tl_meta = {
            "box": "c",
            "layout": rules.layout_key(parsed, 2, 39),
            "mode": plan.slots.mode,
            "settings": {**plan.settings, "pin_target_audio": False},
            "media": {},
            "references": {},
            "seed": seed,
            "memories": memories,
        }
        return self._save_box(3, "c", 73, fill=4.0, timeline_extra=tl_meta, write_video=write_video)

    def _run_timeline(self, timeline_doc):
        from h3_continuity import conditioning, nodes, timeline_node
        sequence = nodes.SequenceRef("seq", self.folder, 1, None, None, None)
        segment = nodes.SegmentPlan(sequence, 0, 0, 73, (4, 4), None, None)
        captured = {}

        def fake_encode(*args, **kwargs):
            captured.update(kwargs)
            return [], {}

        with mock.patch.object(nodes, "sequences_root", return_value=self.root), \
                mock.patch("h3_continuity.timeline_api.service.authorize_sequence", return_value=None), \
                mock.patch.object(conditioning, "encode", side_effect=fake_encode), \
                mock.patch.object(nodes, "prepare_segment", return_value=({}, [], None, segment, 0)), \
                mock.patch.object(timeline_node, "_status", return_value={}):
            timeline_node.H3C_Timeline.execute(
                clip=object(), vae=object(), name="seq", width=64, height=64, timeline=json.dumps(timeline_doc)
            )
        return segment, captured

    def test_main_execute_reads_secondary_layer_memory_and_pixels(self):
        self._save_box(1, "a", 107, fill=1.0)
        self._save_box(2, "b", 90, fill=0.0)
        self._save_layer("b2", fill=2.0)
        self._save_layer("b3", fill=3.0, with_pixels=True)

        segment, captured = self._run_timeline(self._timeline(c_memory="scene"))
        self.assertEqual(segment.timeline["box"], "c")
        self.assertEqual(segment.timeline["memories"][0]["layer"], "b3")
        self.assertTrue(torch.allclose(captured["memories"][0], torch.full_like(captured["memories"][0], 3.0)))
        self.assertIsNotNone(captured["memory_pixels"][0])

    def test_main_execute_selected_memory_on_secondary_layer(self):
        self._save_box(1, "a", 107, fill=1.0)
        self._save_box(2, "b", 90, fill=0.0)
        self._save_layer("b2", fill=2.0, with_pixels=True)
        self._save_layer("b3", fill=3.0)

        tl = self._timeline(c_memory="selected", c_memories=[{"box": "b", "frame": 34, "label": "the alternate angle"}])
        segment, captured = self._run_timeline(tl)
        self.assertEqual(segment.timeline["box"], "c")
        self.assertEqual([item.get("layer") for item in segment.timeline["memories"]], ["b3", "b2"])
        self.assertTrue(torch.allclose(captured["memories"][0], torch.full_like(captured["memories"][0], 3.0)))
        self.assertTrue(torch.allclose(captured["memories"][1], torch.full_like(captured["memories"][1], 2.0)))
        self.assertIsNotNone(captured["memory_pixels"][1])

    def test_main_execute_requires_unrendered_secondary_layer(self):
        self._save_box(1, "a", 107)
        self._save_box(2, "b", 90)
        self._save_layer("b2")
        with self.assertRaisesRegex(ValueError, r"needs rendering first"):
            self._run_timeline(self._timeline(c_memory="scene", render_box=3))

    def test_execute_is_done_recognizes_box_with_secondary_layer_memory(self):
        self._save_box(1, "a", 107)
        self._save_box(2, "b", 90)
        self._save_layer("b2")
        self._save_layer("b3")
        tl = self._timeline(c_memory="scene", extra_boxes=[box("d", 73, "Closing.", cut=True, memory="off")])
        self._rendered_c_entry(tl)

        segment, _ = self._run_timeline(tl)
        self.assertEqual(segment.timeline["box"], "d")

    def test_box_problem_with_and_without_manifest_and_layer_switch(self):
        from h3_continuity import timeline as rules, timeline_node
        self._save_box(1, "a", 107)
        self._save_box(2, "b", 90)
        self._save_layer("b2")
        self._save_layer("b3")
        tl = self._timeline(c_memory="scene")
        c_entry = self._rendered_c_entry(tl)
        parsed = rules.parse(json.dumps(tl))
        entries = {entry["index"]: entry for entry in self.manifest["segments"]}

        self.assertIsNone(
            timeline_node.box_problem(parsed, 2, c_entry, self.folder, entries, KNOWN, 39, lambda i, e: True,
                                      manifest=self.manifest)
        )
        self.assertIsNone(
            timeline_node.box_problem(parsed, 2, c_entry, self.folder, entries, KNOWN, 39, lambda i, e: True)
        )

        # Switching the closing on-screen layer from b3 to b2 must report "sources".
        switched = rules.parse(json.dumps(
            self._timeline(c_memory="scene", cuts=[{"at": 30, "to": "b3"}, {"at": 60, "to": "b2"}])
        ))
        self.assertEqual(
            timeline_node.box_problem(switched, 2, c_entry, self.folder, entries, KNOWN, 39, lambda i, e: True,
                                      manifest=self.manifest),
            ("sources", "Its visual memory sources changed."),
        )

        # Unrendered secondary layer still reports "memory".
        manifest_missing = {**self.manifest, "layers": [item for item in self.manifest["layers"] if item["layer"] != "b3"]}
        problem = timeline_node.box_problem(parsed, 2, c_entry, self.folder, entries, KNOWN, 39, lambda i, e: True,
                                            manifest=manifest_missing)
        self.assertIsNotNone(problem)
        self.assertEqual(problem[0], "memory")
        self.assertIn("needs rendering first", problem[1])

    def test_takes_box_fit_with_secondary_layer_memory(self):
        import datetime
        from h3_continuity import nodes, takes
        self._save_box(1, "a", 107)
        self._save_box(2, "b", 90)
        self._save_layer("b2")
        self._save_layer("b3")
        tl = self._timeline(c_memory="scene")
        c_entry = self._rendered_c_entry(tl, seed=1, write_video=True)
        relative = store.move_take(self.folder, c_entry["stem"], datetime.datetime(2026, 11, 13, 12))
        self.manifest["takes"].append({"index": 3, "archived": "2026-11-13T12:00:00", "folder": relative})
        self.manifest["segments"] = [item for item in self.manifest["segments"] if item["index"] != 3]
        store.write_manifest(self.folder, self.manifest)

        with mock.patch.object(nodes, "sequences_root", return_value=self.root):
            sequence = takes._Sequence({"name": "seq", "timeline": json.dumps(tl), "settings": KNOWN})
            [take] = sequence.takes_of("box", "c")
            self.assertEqual(takes.box_fit(sequence, 2, take), "")
            self.assertEqual(sequence.why(take), "")

            switched_tl = self._timeline(c_memory="scene", cuts=[{"at": 30, "to": "b3"}, {"at": 60, "to": "b2"}])
            switched_seq = takes._Sequence({"name": "seq", "timeline": json.dumps(switched_tl), "settings": KNOWN})
            [switched_take] = switched_seq.takes_of("box", "c")
            self.assertEqual(takes.box_fit(switched_seq, 2, switched_take), "the box changed after this take")

    def test_visual_memory_load_and_load_pixels_with_secondary_layer(self):
        from h3_continuity import timeline as rules, visual_memory
        self._save_box(1, "a", 107)
        self._save_box(2, "b", 90, fill=0.0)
        self._save_layer("b2", fill=2.0)
        b3_entry = self._save_layer("b3", fill=3.0, with_pixels=True)
        parsed = rules.parse(json.dumps(self._timeline(c_memory="scene")))
        entries = {entry["index"]: entry for entry in self.manifest["segments"]}
        layer_entries = {"b3": b3_entry}
        records = visual_memory.records(parsed, 2, self.folder, entries, lambda i, e: True, 64, 64, layer_entries)
        layer_records = [item for item in records if item.get("layer") == "b3"]
        self.assertEqual(len(layer_records), 1)

        with self.assertRaisesRegex(ValueError, r"video layer 'b3' is missing"):
            visual_memory.load(self.folder, entries, layer_records, layer_entries=None)
        with self.assertRaisesRegex(ValueError, r"video layer 'b3' is missing"):
            visual_memory.load(self.folder, entries, layer_records, layer_entries={})

        windows = visual_memory.load(self.folder, entries, layer_records, layer_entries)
        self.assertEqual(len(windows), 1)
        self.assertTrue(torch.allclose(windows[0], torch.full_like(windows[0], 3.0)))

        pixels = visual_memory.load_pixels(self.folder, entries, layer_records, layer_entries)
        self.assertEqual(len(pixels), 1)
        self.assertIsNotNone(pixels[0])
        self.assertEqual(visual_memory.load_pixels(self.folder, entries, layer_records, None), [None])


if __name__ == "__main__":
    unittest.main()
