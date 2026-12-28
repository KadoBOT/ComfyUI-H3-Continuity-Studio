"""TDD regression tests for visual-memory replay caps, scene_tail/new_scene gating, cached Qwen frames, and example workflows."""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np
import torch

from h3_continuity import conditioning, media, prompt_spec, store, timeline as rules, timing, visual_memory

from .helpers import box, clip, cue, parse


def _make_entry(index, box_id, frames, *, context=0, played=None, width=64, height=64, video=None):
    entry = {
        "index": index,
        "stem": store.stem(index),
        "frames": frames,
        "context_frames": context,
        "latent_width": width,
        "latent_height": height,
        "created": f"2026-12-13T10:00:0{index}",
        "timeline": {"box": box_id, "layout": f"layout_{index}"},
    }
    if played is not None:
        entry["played"] = played
    if video is not None:
        entry["video"] = video
    return entry


class ReplayGatingTest(unittest.TestCase):
    """Bug 1 (scene_tail) and Bug 2 (new_scene) gating in timeline.replays_previous / memory_sources."""

    def test_scene_tail_on_silent_cut_is_never_hijacked_by_whole_replay(self):
        tl = parse([
            box("b1", 124, prompt="Walking into hall.", cut=True, new_scene=True, memory="off"),
            box("b2", 110, prompt="Close-up on hands.", cut=True, new_scene=False, memory="scene_tail"),
        ])
        self.assertFalse(rules.replays_previous(tl, 1))
        self.assertEqual(rules.memory_sources(tl, 1), [(0, 119, "the moment before this cut")])

        entries = {1: _make_entry(1, "b1", 124)}
        with mock.patch.object(store, "has_segment_latents", return_value=True), \
                mock.patch.object(store, "latent_stamp", return_value=[1, 1]):
            recs = visual_memory.records(tl, 1, "", entries, lambda idx, e: True)
        self.assertEqual(len(recs), 1)
        self.assertFalse(recs[0].get("whole", False))
        self.assertEqual(recs[0].get("tokens", 2), 2)
        self.assertEqual(recs[0]["frame"], 119)

    def test_scene_tail_on_new_scene_cut_returns_empty(self):
        tl = parse([
            box("b1", 124, prompt="Hall.", cut=True, new_scene=True, memory="off"),
            box("b2", 124, prompt="Rooftop.", cut=True, new_scene=True, memory="scene_tail"),
        ])
        self.assertFalse(rules.replays_previous(tl, 1))
        self.assertEqual(rules.memory_sources(tl, 1), [])

    def test_new_scene_cut_never_replays_previous_scene(self):
        bible = {
            "entities": [
                {"id": "e1", "kind": "character", "name": "Kira", "pictures": [], "description": "Coat.", "looks": []},
                {"id": "e2", "kind": "place", "name": "Hall", "pictures": [], "description": "Marble.", "looks": []},
                {"id": "e3", "kind": "place", "name": "Street", "pictures": [], "description": "Rain.", "looks": []},
            ]
        }
        # memory="scene" with new_scene=True -> empty
        tl_scene = parse([
            box("b1", 124, prompt="Hall.", cut=True, new_scene=True, memory="off"),
            box("b2", 124, prompt="Street.", cut=True, new_scene=True, memory="scene"),
        ])
        self.assertFalse(rules.replays_previous(tl_scene, 1))
        self.assertEqual(rules.memory_sources(tl_scene, 1), [])

        # memory="cast" with new_scene=True -> only compact character window, no whole replay or old-scene tail
        tl_cast = parse([
            box("b1", 124, prompt="Kira in hall.", cut=True, new_scene=True, memory="off",
                schedule={"entities": ["e1"], "place": "e2"}, cast={"<Subject 1>": "e1"}),
            box("b2", 124, prompt="Kira on street.", cut=True, new_scene=True, memory="cast",
                schedule={"entities": ["e1"], "place": "e3"}, cast={"<Subject 1>": "e1"}),
        ], bible=bible)
        self.assertFalse(rules.replays_previous(tl_cast, 1))
        self.assertEqual(rules.memory_sources(tl_cast, 1), [(0, 119, "showing <Subject 1>")])

        # memory="selected" with new_scene=True -> only explicit user moments
        tl_sel = parse([
            box("b1", 124, prompt="Hall.", cut=True, new_scene=True, memory="off"),
            box("b2", 124, prompt="Street.", cut=True, new_scene=True, memory="selected",
                memories=[{"box": "b1", "frame": 34, "label": "the blue scarf"}]),
        ])
        self.assertFalse(rules.replays_previous(tl_sel, 1))
        self.assertEqual(rules.memory_sources(tl_sel, 1), [(0, 34, "the blue scarf")])

    def test_new_scene_same_place_cast_cut_blocks_place_and_tail_and_sets_new_scene_record(self):
        bible = {
            "entities": [
                {"id": "e1", "kind": "character", "name": "Kira", "pictures": [], "description": "Coat.", "looks": [],
                 "pins": [{"box": "b1", "frame": 17}]},
                {"id": "e2", "kind": "place", "name": "Hall", "pictures": [], "description": "Marble.", "looks": []},
            ]
        }
        tl = parse([
            box("b1", 124, prompt="Kira in hall at night.", cut=True, new_scene=True, memory="off",
                schedule={"entities": ["e1"], "place": "e2"}, cast={"<Subject 1>": "e1"}),
            box("b2", 124, prompt="Kira in hall at dawn.", cut=True, new_scene=True, memory="cast",
                schedule={"entities": ["e1"], "place": "e2"}, cast={"<Subject 1>": "e1"}),
        ], bible=bible)
        self.assertFalse(rules.replays_previous(tl, 1))
        self.assertEqual(rules.memory_sources(tl, 1), [(0, 17, "showing <Subject 1>")])

        entries = {1: _make_entry(1, "b1", 124)}
        with mock.patch.object(store, "has_segment_latents", return_value=True), \
                mock.patch.object(store, "latent_stamp", return_value=[1, 1]):
            recs = visual_memory.records(tl, 1, "", entries, lambda idx, e: True)
        self.assertEqual(len(recs), 1)
        self.assertFalse(recs[0].get("whole", False))
        self.assertTrue(recs[0].get("new_scene"))

    def test_new_scene_selected_memory_sets_new_scene_flag_on_non_whole_records(self):
        tl = parse([
            box("b1", 124, prompt="Hall.", cut=True, new_scene=True, memory="off"),
            box("b2", 124, prompt="Rooftop.", cut=True, new_scene=True, memory="selected",
                memories=[{"box": "b1", "frame": 34, "label": "the blue scarf"}]),
        ])
        entries = {1: _make_entry(1, "b1", 124)}
        with mock.patch.object(store, "has_segment_latents", return_value=True), \
                mock.patch.object(store, "latent_stamp", return_value=[1, 1]):
            recs = visual_memory.records(tl, 1, "", entries, lambda idx, e: True)
        self.assertEqual(len(recs), 1)
        self.assertFalse(recs[0].get("whole", False))
        self.assertTrue(recs[0].get("new_scene"))

    def test_with_note_emits_new_scene_wording_independently_of_whole(self):
        # Non-whole new_scene=True (e.g. Cast or Selected memory on a new scene)
        note_non_whole_new = visual_memory.with_note(
            "[Shot 1] Kira walks into sunlit courtyard.",
            [{"label": "showing <Subject 1>", "new_scene": True}],
            first_video=1,
            cast=True,
        )
        self.assertIn("<Video 1> is an earlier moment of this film showing <Subject 1>.", note_non_whole_new)
        self.assertIn("new scene", note_non_whole_new)
        self.assertIn("new setting, time, lighting, style", note_non_whole_new)
        self.assertNotIn("keeps the people, clothing, setting, lighting and style", note_non_whole_new)

        # Whole + new_scene=True still emits new-scene wording
        note_whole_new = visual_memory.with_note(
            "[Shot 1] Kira steps outside.",
            [{"label": "the previous shot before this cut", "whole": True, "new_scene": True}],
            first_video=1,
        )
        self.assertIn("defines the new setting, time, appearance, lighting", note_whole_new)
        self.assertNotIn("Keep the scene's people, clothing, object appearance, layout", note_whole_new)

        # Non-whole same-scene (new_scene=False) keeps existing wording unchanged
        note_same = visual_memory.with_note(
            "[Shot 1] Close-up on Kira.",
            [{"label": "showing <Subject 1>"}],
            first_video=1,
            cast=True,
        )
        self.assertIn("keeps the people, clothing, setting, lighting and style these videos show", note_same)

    def test_box_problem_flags_legacy_new_scene_saved_records_without_new_scene_flag(self):
        from tests.continuity_support import enable_comfy_cpu
        enable_comfy_cpu()
        from h3_continuity import timeline_node

        with tempfile.TemporaryDirectory(prefix="h3c-new-scene-stale-") as folder:
            known = {"width": 64, "height": 64, "carry_audio": True, "ref_image_size": "match", "audio_context_frames": 0}
            tl = parse([
                box("a", 39, prompt="Hall at night.", cut=True, new_scene=True, memory="off"),
                box("b", 56, prompt="Rooftop at dawn.", cut=True, new_scene=True, memory="selected",
                    memories=[{"box": "a", "frame": 17, "label": "the blue scarf"}]),
            ])
            e1 = {
                **_make_entry(1, "a", 39, width=64, height=64),
                "timeline": {"box": "a", "layout": rules.layout_key(tl, 0, 39),
                             "settings": rules.box_settings(True, "t2va", 64, 64, 39, True, "match")},
            }
            store.save_segment(folder, e1, torch.zeros(1, 24, 12, 4, 4), torch.zeros(1, 32, 2, 65), None)
            current_recs = visual_memory.records(tl, 1, folder, {1: e1}, lambda idx, e: True, 64, 64)
            self.assertTrue(current_recs[0]["new_scene"])
            # Simulate a legacy saved record rendered before new_scene was attached to non-whole records
            legacy_recs = [{k: v for k, v in current_recs[0].items() if k != "new_scene"}]
            e2 = {
                **_make_entry(2, "b", 56, width=64, height=64),
                "timeline": {
                    "box": "b",
                    "layout": rules.layout_key(tl, 1, 39),
                    "settings": rules.box_settings(True, "t2va", 64, 64, 39, True, "match"),
                    "memories": legacy_recs,
                },
            }
            store.save_segment(folder, e2, torch.zeros(1, 24, 17, 4, 4), torch.zeros(1, 32, 2, 95), None)
            entries = {1: e1, 2: e2}
            is_done, _ = timeline_node.status_test(tl, folder, entries, known, 39)
            problem = timeline_node.box_problem(tl, 1, e2, folder, entries, known, 39, is_done)
            self.assertIsNotNone(problem)
            self.assertEqual(problem[0], "sources")



class ReplayCapAndContextSliceTest(unittest.TestCase):
    """Bug 3: same-scene silent-cut replay is capped to trailing phase-aligned own frames (never context_frames)."""

    def _records_for(self, prev_entry, prev_frames=124, curr_memory="scene", prev_cut=True):
        boxes = [
            box("b1", prev_frames, prompt="Shot one.", cut=prev_cut, new_scene=True, memory="off"),
            box("b2", 124, prompt="Shot two.", cut=True, new_scene=False, memory=curr_memory),
        ]
        tl = parse(boxes)
        entries = {1: prev_entry}
        with mock.patch.object(store, "has_segment_latents", return_value=True), \
                mock.patch.object(store, "latent_stamp", return_value=[1, 1]):
            return visual_memory.records(tl, 1, "", entries, lambda idx, e: True)

    def test_same_scene_silent_cut_caps_124f_source_to_trailing_22f_7_tokens(self):
        recs = self._records_for(_make_entry(1, "b1", 124, context=0))
        self.assertEqual(len(recs), 1)
        rec = recs[0]
        self.assertTrue(rec["whole"])
        self.assertEqual(rec["frame"], 102)   # 6 * 17
        self.assertEqual(rec["frames"], 22)   # 124 - 102
        self.assertEqual(rec["tokens"], 7)    # timing.tokens_for_frames(22)

    def test_continuing_source_never_replays_prior_context_frames(self):
        # 209f segment with 39f carried overlap + 170f own played frames
        recs = self._records_for(_make_entry(1, "b1", 209, context=39), prev_frames=170)
        rec = recs[0]
        self.assertTrue(rec["whole"])
        self.assertGreaterEqual(rec["frame"], 51)   # ceil(39/17)*17 == 51
        self.assertEqual(rec["frame"], 187)          # 11 * 17
        self.assertEqual(rec["frames"], 22)
        self.assertEqual(rec["tokens"], 7)

        # Short continuing source: 56f total = 39f carried + 17f played -> starts at frame 51 (own frames only!)
        recs_short = self._records_for(_make_entry(1, "b1", 56, context=39), prev_frames=17)
        rec_s = recs_short[0]
        self.assertTrue(rec_s["whole"])
        self.assertEqual(rec_s["frame"], 51)
        self.assertEqual(rec_s["frames"], 5)
        self.assertEqual(rec_s["tokens"], 2)

    def test_exact_dropped_source_stays_in_6_to_22_frames_phase_aligned(self):
        # 124f generated, played=110 (dropped last 14): ceil((110-22)/17)*17 = 102 -> 8 frames, 3 tokens
        recs = self._records_for(_make_entry(1, "b1", 124, context=0, played=110), prev_frames=110)
        rec = recs[0]
        self.assertTrue(rec["whole"])
        self.assertEqual(rec["frame"], 102)
        self.assertEqual(rec["frames"], 8)
        self.assertEqual(rec["tokens"], 3)

    def test_sample_memory_indices_packs_compact_qwen_video_blocks(self):
        self.assertEqual(conditioning.sample_memory_indices(5, False), [0])
        # 22f (0.92s) -> exactly 2 frames [0, 21] = 1 Qwen3-VL 2-frame video block
        self.assertEqual(conditioning.sample_memory_indices(22, True), [0, 21])
        # 8f -> [0, 7] = 1 block
        self.assertEqual(conditioning.sample_memory_indices(8, True), [0, 7])
        # 39f -> [0, 12, 24, 38] = 4 frames = 2 blocks (snaps 2f tail instead of adding a 5th frame / 3rd block)
        self.assertEqual(conditioning.sample_memory_indices(39, True), [0, 12, 24, 38])


class CachedMemoryPixelsTest(unittest.TestCase):
    """Bug 4: avoid full-latent VideoVAE decode by reading cached keyframes or un-post-processed MP4."""

    def test_store_memory_frames_roundtrip_and_stem_archiving(self):
        with tempfile.TemporaryDirectory() as folder:
            entry = _make_entry(1, "b1", 39, width=32, height=32)
            # Distinct per-frame luma values so we verify exact frame indices
            raw = torch.stack([torch.full((32, 32, 3), i / 40.0, dtype=torch.float32) for i in range(39)], dim=0)
            store.save_memory_frames(folder, entry, raw)
            # Must be picked up automatically by store._stem_files for archiving/takes!
            self.assertTrue(any(name.endswith("_mem.zip") for name in store._stem_files(folder, entry["stem"])))

            loaded = store.load_memory_frames(folder, entry, [17, 38])
            self.assertIsNotNone(loaded)
            self.assertEqual(tuple(loaded.shape), (2, 32, 32, 3))
            self.assertAlmostEqual(float(loaded[0].mean()), 17 / 40.0, delta=0.02)
            self.assertAlmostEqual(float(loaded[1].mean()), 38 / 40.0, delta=0.02)
            # Missing uncached index cleanly returns None
            self.assertIsNone(store.load_memory_frames(folder, entry, [3]))

    def test_load_pixels_prefers_mem_cache_then_raw_mp4_with_zero_vae_decode(self):
        with tempfile.TemporaryDirectory() as folder:
            # 124f segment with context_frames=0, SDR 24fps MP4 matching latent 64x64
            entry = _make_entry(
                1, "b1", 124, context=0, width=64, height=64,
                video={"file": "seg_0001.mp4", "fps": 24.0, "width": 64, "height": 64, "frames": 124, "color_space": "sRGB"},
            )
            latent_v = torch.zeros(1, 24, timing.tokens_for_frames(124), 4, 4)
            store.save_segment(folder, entry, latent_v, torch.zeros(1, 32, 2, 207), None)
            frames = torch.stack([torch.full((64, 64, 3), min(1.0, i / 124.0), dtype=torch.float32) for i in range(124)], dim=0)
            media.write_segment_video(os.path.join(folder, "seg_0001.mp4"), frames, 24.0, 14, None, color_space="sRGB", codec="H.264")

            entries = {1: entry}
            rec = {"index": 1, "box": "b1", "frame": 102, "tokens": 7, "frames": 22, "whole": True, "label": "prev"}

            # Tier 2: NO _mem.zip yet -> reads frames [102, 123] directly from seg_0001.mp4 via PyAV!
            pixels = visual_memory.load_pixels(folder, entries, [rec])
            self.assertEqual(len(pixels), 1)
            self.assertIsNotNone(pixels[0])
            sampled, ts = pixels[0]
            self.assertEqual(tuple(sampled.shape), (2, 64, 64, 3))
            self.assertEqual(ts, [0.0, 21 / 24.0])
            self.assertAlmostEqual(float(sampled[0].mean()), 102 / 124.0, delta=0.04)
            self.assertAlmostEqual(float(sampled[1].mean()), 123 / 124.0, delta=0.04)

            # Verify conditioning.memory_references NEVER calls vae.decode when memory_pixels is provided!
            class ForbidDecodeVAE:
                def decode(self, _):
                    raise AssertionError("vae.decode must not be called when cached memory_pixels exist")

            class DummyClip:
                def __init__(self):
                    self.seen = None
                def tokenize(self, prompt, minimax_ref_items=None, images=None):
                    self.seen = minimax_ref_items
                    return {"ok": True}

            clip_stub = DummyClip()
            wrapped, blocks = conditioning.memory_references(
                clip_stub, ForbidDecodeVAE(), [latent_v[:, :, 30:37]], memory_frames=[22], memory_pixels=pixels
            )
            wrapped.tokenize("Prompt.")
            self.assertEqual(len(blocks), 1)
            self.assertEqual(blocks[0]["latent_t"], 7)
            self.assertEqual(len(clip_stub.seen), 1)
            self.assertEqual(tuple(clip_stub.seen[0]["data"].shape), (2, 64, 64, 3))
            self.assertEqual(clip_stub.seen[0]["timestamps"], [0.0, 21 / 24.0])

            # Tier 3: Post-processed MP4 (fps=48) without _mem.zip -> load_pixels returns None -> falls back to vae.decode
            entry_pp = {**entry, "video": {**entry["video"], "fps": 48.0}}
            self.assertEqual(visual_memory.load_pixels(folder, {1: entry_pp}, [rec]), [None])

            # Tier 1: Even on post-processed MP4, saving _mem.zip from raw guide_frames gives a cache hit!
            store.save_memory_frames(folder, entry_pp, frames)
            pixels_pp = visual_memory.load_pixels(folder, {1: entry_pp}, [rec])
            self.assertIsNotNone(pixels_pp[0])
            self.assertEqual(tuple(pixels_pp[0][0].shape), (2, 64, 64, 3))


class BundledWorkflowProtectionTest(unittest.TestCase):
    """Every bundled H3 video Timeline UI workflow in examples/ wires H3C_ContinuityProtection cleanly."""

    WORKFLOWS = (
        "examples/h3_story_studio.json",
        "examples/h3_story_studio_qwen_references.json",
        "examples/h3_timeline_fizgig_still.json",
        "examples/h3_timeline_flf2va_cached_refmods.json",
        "examples/h3c_timeline_generate_text_editing.json",
    )

    def test_all_bundled_h3_timeline_workflows_include_wired_continuity_protection(self):
        root = Path(__file__).resolve().parents[2]
        for rel in self.WORKFLOWS:
            wf = json.loads((root / rel).read_text(encoding="utf-8"))
            nodes = {n["id"]: n for n in wf["nodes"]}
            links = {l[0]: l for l in wf["links"]}
            cp_nodes = [n for n in wf["nodes"] if n.get("type") == "H3C_ContinuityProtection"]
            self.assertEqual(len(cp_nodes), 1, f"{rel} must contain exactly one H3C_ContinuityProtection node")
            cp = cp_nodes[0]
            self.assertEqual(cp.get("mode", 0), 0, f"{rel}: H3C_ContinuityProtection must be enabled (mode=0)")

            # Inputs: model, latent, segment all linked
            in_by_name = {i["name"]: i.get("link") for i in cp["inputs"]}
            for req in ("model", "latent", "segment"):
                self.assertIn(in_by_name.get(req), links, f"{rel}: H3C_ContinuityProtection.{req} must be linked")

            # Outputs: slot 0 (model) -> BasicGuider, slot 1 (latent) -> SamplerCustomAdvanced, slot 2 (segment) -> H3C_SaveSegment
            out_targets = {}
            for slot_idx, out in enumerate(cp["outputs"][:3]):
                for lid in out.get("links") or []:
                    self.assertIn(lid, links, f"{rel}: dangling output link {lid}")
                    _, src, sslot, dst, dslot, _ = links[lid]
                    self.assertEqual((src, sslot), (cp["id"], slot_idx))
                    out_targets.setdefault(slot_idx, []).append(nodes[dst]["type"])
            self.assertIn("BasicGuider", out_targets.get(0, []), rel)
            self.assertIn("SamplerCustomAdvanced", out_targets.get(1, []), rel)
            self.assertIn("H3C_SaveSegment", out_targets.get(2, []), rel)

            # Widget defaults parity with locked H3C_ContinuityProtection schema defaults
            from h3_continuity import protection
            wv = cp.get("widgets_values")
            self.assertIsInstance(wv, list, f"{rel}: widgets_values must be a list")
            self.assertEqual(len(wv), 7, f"{rel}: widgets_values must cover all 7 protection widgets")
            self.assertIs(wv[0], True, rel)
            self.assertAlmostEqual(wv[1], protection.DEFAULT_STRENGTH, places=5, msg=rel)
            self.assertEqual(wv[2], "full", rel)
            self.assertAlmostEqual(wv[3], 1.0, places=5, msg=rel)
            self.assertEqual(wv[4], protection.LIGHTING_BLOCKS, rel)
            self.assertAlmostEqual(wv[5], protection.DEFAULT_FEATURE_GUARD, places=5, msg=rel)
            self.assertAlmostEqual(wv[6], protection.DEFAULT_TAIL_NOISE_AUG, places=5, msg=rel)
            wvn = cp.get("widgets_values_named") or {}
            self.assertEqual(wvn.get("mode"), "full", rel)
            self.assertAlmostEqual(wvn.get("strength"), protection.DEFAULT_STRENGTH, places=5, msg=rel)
            self.assertAlmostEqual(wvn.get("feature_guard"), protection.DEFAULT_FEATURE_GUARD, places=5, msg=rel)
            self.assertAlmostEqual(wvn.get("tail_noise_aug"), protection.DEFAULT_TAIL_NOISE_AUG, places=5, msg=rel)

            # Bi-directional link integrity and monotonic last_node_id / last_link_id
            self.assertGreaterEqual(wf["last_node_id"], max(nodes))
            self.assertGreaterEqual(wf["last_link_id"], max(links))
            for lid, (_, src, sslot, dst, dslot, _) in links.items():
                self.assertIn(lid, nodes[src]["outputs"][sslot]["links"], f"{rel}: missing out link {lid}")
                self.assertEqual(nodes[dst]["inputs"][dslot]["link"], lid, f"{rel}: mismatched in link {lid}")


class CutSavedTakeMemoryTest(unittest.TestCase):
    """Cuts may reference an older saved take on disk when box identity, files and resolution match;
    continuations still require current memory sources and distinguish outdated sources from unrendered ones."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="h3c-cut-memory-")
        self.addCleanup(self.temp.cleanup)
        self.folder = self.temp.name
        self.entry = {
            "index": 1,
            "stem": "seg_0001",
            "frames": 39,
            "context_frames": 0,
            "latent_width": 64,
            "latent_height": 64,
            "created": "2026-12-13T10:00:01",
            "timeline": {"box": "a", "layout": "layout_old"},
        }
        store.save_segment(
            self.folder,
            self.entry,
            torch.zeros(1, 24, 12, 4, 4),
            torch.zeros(1, 32, 2, 65),
            None,
        )

    def test_cut_scene_tail_reads_outdated_saved_take_and_clamps_length_drift(self):
        # Planned length of box 1 drifted to 90f after it was rendered at 39f, so is_done is False.
        tl = parse([
            box("a", 90, prompt="Edited prompt on earlier shot."),
            box("b", 56, prompt="New angle.", cut=True, memory="scene_tail"),
        ])
        recs = visual_memory.records(tl, 1, self.folder, {1: self.entry}, lambda idx, e: False, 64, 64)
        self.assertEqual(len(recs), 1)
        self.assertEqual(recs[0]["box"], "a")
        self.assertFalse(recs[0].get("whole", False))
        # Clamped to the last 17-frame phase-aligned 5f window inside the 39f saved take (frame 34).
        self.assertEqual(recs[0]["frame"], 34)
        windows = visual_memory.load(self.folder, {1: self.entry}, recs)
        self.assertEqual(tuple(windows[0].shape), (1, 24, 2, 4, 4))

    def test_cut_scene_replay_reads_outdated_saved_take(self):
        tl = parse([
            box("a", 39, prompt="Edited prompt."),
            box("b", 56, prompt="Silent cut.", cut=True, memory="scene"),
        ])
        recs = visual_memory.records(tl, 1, self.folder, {1: self.entry}, lambda idx, e: False, 64, 64)
        self.assertEqual(len(recs), 1)
        self.assertTrue(recs[0]["whole"])
        self.assertEqual(recs[0]["tokens"], 7)
        windows = visual_memory.load(self.folder, {1: self.entry}, recs)
        self.assertEqual(tuple(windows[0].shape), (1, 24, 7, 4, 4))

    def test_continuation_still_rejects_outdated_memory_source_with_clear_reason(self):
        tl = parse([
            box("a", 39, prompt="Room."),
            box("b", 34, prompt="Continue.", memory="selected",
                memories=[{"box": "a", "frame": 0, "label": "setting"}]),
        ])
        with self.assertRaisesRegex(ValueError, "outdated and needs re-rendering first"):
            visual_memory.records(tl, 1, self.folder, {1: self.entry}, lambda idx, e: False, 64, 64)

    def test_cut_still_rejects_missing_latents_wrong_box_and_wrong_resolution(self):
        tl = parse([
            box("a", 39, prompt="Room."),
            box("b", 56, prompt="Cut.", cut=True, memory="scene_tail"),
        ])
        wrong_box = {**self.entry, "timeline": {"box": "other"}}
        with self.assertRaisesRegex(ValueError, "needs rendering first"):
            visual_memory.records(tl, 1, self.folder, {1: wrong_box}, lambda idx, e: False, 64, 64)

        wrong_res = {**self.entry, "latent_width": 128}
        with self.assertRaisesRegex(ValueError, "different resolution"):
            visual_memory.records(tl, 1, self.folder, {1: wrong_res}, lambda idx, e: False, 64, 64)

        os.remove(os.path.join(self.folder, "seg_0001.safetensors"))
        with self.assertRaisesRegex(ValueError, "needs rendering first"):
            visual_memory.records(tl, 1, self.folder, {1: self.entry}, lambda idx, e: False, 64, 64)

    def test_box_problem_keeps_cut_current_until_source_is_actually_rerendered(self):
        from tests.continuity_support import enable_comfy_cpu
        enable_comfy_cpu()
        from h3_continuity import timeline_node

        known = {"width": 64, "height": 64, "carry_audio": True, "ref_image_size": "match", "audio_context_frames": 0}
        tl = parse([
            box("a", 39, prompt="Original shot."),
            box("b", 56, prompt="Cut.", cut=True, memory="scene_tail"),
        ])
        e1 = {**self.entry, "timeline": {"box": "a", "layout": rules.layout_key(tl, 0, 39),
                                         "settings": rules.box_settings(True, "t2va", 64, 64, 39, True, "match")}}
        recs = visual_memory.records(tl, 1, self.folder, {1: e1}, lambda idx, e: True, 64, 64)
        e2 = {
            "index": 2,
            "stem": "seg_0002",
            "frames": 56,
            "context_frames": 0,
            "latent_width": 64,
            "latent_height": 64,
            "created": "2026-12-13T10:00:02",
            "timeline": {
                "box": "b",
                "layout": rules.layout_key(tl, 1, 39),
                "settings": rules.box_settings(True, "t2va", 64, 64, 39, True, "match"),
                "memories": recs,
            },
        }
        store.save_segment(self.folder, e2, torch.zeros(1, 24, 17, 4, 4), torch.zeros(1, 32, 2, 95), None)
        entries = {1: e1, 2: e2}

        # Editing box 1's prompt makes box 1 outdated, but box 2 still matches box 1's saved take on disk.
        tl_edited = parse([
            box("a", 39, prompt="Edited prompt, not re-rendered yet."),
            box("b", 56, prompt="Cut.", cut=True, memory="scene_tail"),
        ])
        is_done, _ = timeline_node.status_test(tl_edited, self.folder, entries, known, 39)
        self.assertFalse(is_done(0, e1))
        self.assertIsNone(timeline_node.box_problem(tl_edited, 1, e2, self.folder, entries, known, 39, is_done))

        # Once box 1 is actually re-rendered (new created timestamp), box 2 is marked remembered/outdated.
        e1_rerendered = {**e1, "created": "2026-12-13T10:05:00",
                         "timeline": {**e1["timeline"], "layout": rules.layout_key(tl_edited, 0, 39)}}
        entries_after = {1: e1_rerendered, 2: e2}
        is_done_after, _ = timeline_node.status_test(tl_edited, self.folder, entries_after, known, 39)
        problem = timeline_node.box_problem(tl_edited, 1, e2, self.folder, entries_after, known, 39, is_done_after)
        self.assertIsNotNone(problem)
        self.assertEqual(problem[0], "remembered")
        self.assertIn("Box 1, which it remembers, was rendered again", problem[1])


class BoxPromptCarryMsTest(unittest.TestCase):
    """visual_memory.box_prompt forwards context to assemble_prompt so continuing prompt_spec clips keep carry_ms."""

    @staticmethod
    def _two_shot_spec():
        spec = prompt_spec.create_empty_prompt_spec(advanced=False)
        spec["shots"] = [
            {
                **spec["shots"][0],
                "number": 1,
                "start_ms": 0,
                "action_chain": {**spec["shots"][0]["action_chain"], "primary_action": "A barista pours espresso"},
            },
            {
                **spec["shots"][0],
                "number": 2,
                "start_ms": 2500,
                "transition": "cut",
                "action_chain": {**spec["shots"][0]["action_chain"], "primary_action": "The barista lifts the cup"},
            },
        ]
        return spec

    def test_continuing_prompt_spec_preserves_carry_ms_with_visual_memory(self):
        tl = parse([
            box("b1", 48, prompt="Opening shot.", cut=True, new_scene=True, memory="off"),
            box("b2", 72, prompt="", prompt_spec=self._two_shot_spec(), cut=False, memory="selected",
                memories=[{"box": "b1", "frame": 0, "label": "the blue scarf"}]),
        ], requires=[prompt_spec.FEATURE])
        records = [{"label": "the blue scarf", "whole": False, "new_scene": False}]

        # context=39 frames at 24 fps -> carry_ms=1625 -> Shot 2 shifts 00:02.500 -> 00:04.125
        plan = rules.plan_box(tl, 1, 39, True, 768, 448, "match", {}, {})
        self.assertIn("[Shot 2] At 00:04.125,", plan.prompt)

        prompt = visual_memory.box_prompt(tl, 1, 39, plan, records)
        self.assertIn("<Video 1> is an earlier moment of this film (the blue scarf).", prompt)
        self.assertIn("[Shot 2] At 00:04.125,", prompt)
        self.assertNotIn("[Shot 2] At 00:02.500,", prompt)
        self.assertEqual(tl.boxes[1].prompt_spec["shots"][1]["start_ms"], 2500)

        # context=0 keeps carry_ms=0
        plan_zero = rules.plan_box(tl, 1, 0, True, 768, 448, "match", {}, {})
        prompt_zero = visual_memory.box_prompt(tl, 1, 0, plan_zero, records)
        self.assertIn("[Shot 2] At 00:02.500,", prompt_zero)

    def test_fresh_cut_prompt_spec_keeps_zero_carry_ms_with_visual_memory(self):
        tl = parse([
            box("b1", 48, prompt="Opening shot.", cut=True, new_scene=True, memory="off"),
            box("b2", 72, prompt="", prompt_spec=self._two_shot_spec(), cut=True, memory="scene"),
        ], requires=[prompt_spec.FEATURE])
        records = [{"label": "the previous shot before this cut", "whole": True, "new_scene": False}]

        plan = rules.plan_box(tl, 1, 39, True, 768, 448, "match", {}, {})
        self.assertIn("[Shot 2] At 00:02.500,", plan.prompt)

        prompt = visual_memory.box_prompt(tl, 1, 39, plan, records)
        self.assertIn("<Video 1> is an earlier moment of this film (the previous shot before this cut).", prompt)
        self.assertIn("[Shot 2] At 00:02.500,", prompt)
        self.assertNotIn("[Shot 2] At 00:04.125,", prompt)


if __name__ == "__main__":
    unittest.main()
