"""Behavioral tests for patched visual memory (hybrid latent fast path), staleness, and still continuity."""

import json
import os
import tempfile
import unittest
from unittest import mock

import numpy as np
import torch
from PIL import Image
from safetensors.torch import save_file

from tests.continuity_support import enable_comfy_cpu

enable_comfy_cpu()

from h3_continuity import (  # noqa: E402
    media,
    nodes as continuity,
    stacks,
    still_continuity,
    stills,
    store,
    timeline as rules,
    timeline_node,
    timing,
    visual_memory,
)
from h3_continuity.timeline_api import contracts  # noqa: E402

from .helpers import box, document, parse  # noqa: E402


def _write_video(path, rgb_value, count, *, size=32, fps=24.0):
    frames = torch.zeros((count, size, size, 3), dtype=torch.float32)
    frames[..., 0] = rgb_value[0] / 255.0
    frames[..., 1] = rgb_value[1] / 255.0
    frames[..., 2] = rgb_value[2] / 255.0
    media.write_segment_video(path, frames, fps=fps, crf=0)
    return path


def _write_latents(path, tokens, fill_value, *, size=32, entry_meta=None):
    lh = size // 16
    lw = size // 16
    video = torch.full((1, 24, tokens, lh, lw), float(fill_value), dtype=torch.float32)
    audio = torch.zeros((1, 32, 2, timing.ticks_for_frames(timing.frames_for_tokens(tokens))), dtype=torch.float32)
    meta = {"h3c": json.dumps(entry_meta)} if entry_meta is not None else None
    save_file({"video": video, "audio": audio}, path, metadata=meta)
    return path


def _base_entry(index, box_id, frames, *, context=0, stem=None, created="2026-12-01T10:00:00",
                layout="lay1", size=32):
    stem = stem or store.stem(index)
    played = max(1, frames - context)
    return {
        "index": index,
        "stem": stem,
        "frames": frames,
        "context_frames": context,
        "played": played,
        "latent_width": size,
        "latent_height": size,
        "created": created,
        "video": {"file": f"{stem}.mp4", "fps": 24.0, "width": size, "height": size, "frames": played, "color_space": "sRGB"},
        "timeline": {"box": box_id, "layout": layout},
    }


def _patch_entry(patch_id, box_id, frames, *, context=0, origin=0, is_full_clip=True,
                 latent_is_full_clip=False, output_start_l=0, base_take="2026-12-01T10:00:00",
                 created="2026-12-01T10:05:00", size=32):
    stem = f"patch@{patch_id}"
    played = max(1, frames - context)
    entry = {
        "patch": patch_id,
        "box": box_id,
        "stem": stem,
        "frames": frames,
        "context_frames": context,
        "played": played,
        "base_take": base_take,
        "latent_width": size,
        "latent_height": size,
        "created": created,
        "video": {"file": f"{stem}.mp4", "fps": 24.0, "width": size, "height": size, "frames": played, "color_space": "sRGB"},
        "timeline": {"box": box_id, "patch": patch_id},
        "patch_window": {
            "is_full_clip": is_full_clip,
            "output_start_l": output_start_l,
            "context_frames": context,
        },
    }
    if origin:
        entry["patch_origin_frame"] = origin
    if latent_is_full_clip:
        entry["latent_is_full_clip"] = True
    return entry


class _FakeVAE:
    """Deterministic fake VAE that encodes average RGB into channel 0..2 of a 24-ch H3 latent."""

    def __init__(self):
        self.encode_calls = 0

    def encode(self, frames_t):
        self.encode_calls += 1
        # frames_t: [N, H, W, 3]
        n = int(frames_t.shape[0])
        h = int(frames_t.shape[1]) // 16
        w = int(frames_t.shape[2]) // 16
        tokens = timing.tokens_for_frames(n)
        out = torch.zeros((1, 24, tokens, h, w), dtype=torch.float32)
        mean_rgb = frames_t.mean(dim=(0, 1, 2))
        out[:, 0] = mean_rgb[0]
        out[:, 1] = mean_rgb[1]
        out[:, 2] = mean_rgb[2]
        return out


class PatchedVisualMemoryTest(unittest.TestCase):
    def _build_two_clip_timeline(self, patches_b1=None, *, trim_b1=None, memory_b2="selected", memories_b2=None, new_scene_b2=True):
        b1 = box("b1", 39, "Clip 1.", cut=True, new_scene=True, memory="off")
        if patches_b1 is not None:
            b1["patches"] = patches_b1
        if trim_b1 is not None:
            b1["trim"] = trim_b1
        b2_kwargs = {"cut": True, "new_scene": new_scene_b2, "memory": memory_b2}
        if memories_b2 is not None:
            b2_kwargs["memories"] = memories_b2
        b2 = box("b2", 22, "Clip 2.", **b2_kwargs)
        return parse([b1, b2])

    def test_unpatched_and_audio_only_patch_preserve_records_without_patches_field(self):
        with tempfile.TemporaryDirectory() as folder:
            base = _base_entry(1, "b1", 39)
            _write_video(os.path.join(folder, base["video"]["file"]), (200, 20, 20), 39)
            _write_latents(os.path.join(folder, base["stem"] + ".safetensors"), timing.tokens_for_frames(39), 1.0)
            manifest = {"name": "seq1", "segments": [base], "patches": []}
            store.write_manifest(folder, manifest)
            entries = {1: base}

            tl_plain = self._build_two_clip_timeline(
                patches_b1=None,
                memories_b2=[{"box": "b1", "frame": 17, "label": "wardrobe"}],
            )
            recs_plain = visual_memory.records(tl_plain, 1, folder, entries, lambda _i, _e: True, 32, 32, manifest=manifest)
            self.assertEqual(len(recs_plain), 1)
            self.assertNotIn("patches", recs_plain[0])

            # Audio-only patch overlapping [17, 22) must NOT alter visual memory records.
            tl_audio = self._build_two_clip_timeline(
                patches_b1=[{"id": "ap1", "kind": "audio_patch", "in_frame": 10, "out_frame": 30, "audio_mode": "mute"}],
                memories_b2=[{"box": "b1", "frame": 17, "label": "wardrobe"}],
            )
            recs_audio = visual_memory.records(tl_audio, 1, folder, entries, lambda _i, _e: True, 32, 32, manifest=manifest)
            self.assertEqual(recs_audio, recs_plain)
            self.assertNotIn("patches", recs_audio[0])

    def test_single_unfaded_ai_chunk_windowed_patch_uses_zero_vae_fast_path_and_patch_pixels(self):
        with tempfile.TemporaryDirectory() as folder:
            base = _base_entry(1, "b1", 39)
            _write_video(os.path.join(folder, base["video"]["file"]), (220, 10, 10), 39)
            _write_latents(os.path.join(folder, base["stem"] + ".safetensors"), timing.tokens_for_frames(39), 1.0)

            # Windowed ai_chunk patch starting at frame 17 (output_start_l=17, origin=17), length 22 frames (7 tokens).
            patch = {
                "id": "p1",
                "kind": "ai_chunk",
                "in_frame": 17,
                "out_frame": 39,
                "prompt": "Fixed wardrobe.",
                "seed": 42,
            }
            p_entry = _patch_entry(
                "p1", "b1", 22, context=0, origin=17, is_full_clip=False, latent_is_full_clip=False, output_start_l=17
            )
            _write_video(os.path.join(folder, p_entry["video"]["file"]), (10, 230, 20), 22)
            _write_latents(os.path.join(folder, p_entry["stem"] + ".safetensors"), timing.tokens_for_frames(22), 7.5)

            manifest = {"name": "seq1", "segments": [base], "patches": [p_entry]}
            store.write_manifest(folder, manifest)
            entries = {1: base}

            tl = self._build_two_clip_timeline(
                patches_b1=[patch],
                memories_b2=[{"box": "b1", "frame": 17, "label": "fixed coat"}],
            )
            recs = visual_memory.records(tl, 1, folder, entries, lambda _i, _e: True, 32, 32, manifest=manifest)
            self.assertEqual(len(recs), 1)
            self.assertIn("patches", recs[0])
            self.assertEqual(len(recs[0]["patches"]), 1)
            self.assertEqual(recs[0]["patches"][0]["id"], "p1")
            self.assertIn("file_stamp", recs[0]["patches"][0])

            fake_vae = _FakeVAE()
            with mock.patch.object(stacks, "ensure_clip_stack", side_effect=AssertionError("must not build stack@")):
                loaded = visual_memory.load(
                    folder, entries, recs, vae=fake_vae, width=32, height=32, manifest=manifest, timeline=tl
                )
                pixels = visual_memory.load_pixels(folder, entries, recs, manifest=manifest, timeline=tl)

            self.assertEqual(fake_vae.encode_calls, 0)
            self.assertEqual(len(loaded), 1)
            self.assertEqual(tuple(loaded[0].shape), (1, 24, 2, 2, 2))
            self.assertTrue(torch.allclose(loaded[0], torch.full_like(loaded[0], 7.5)))

            self.assertEqual(len(pixels), 1)
            self.assertIsNotNone(pixels[0])
            rgb_tensor, _ts = pixels[0]
            # Green patch video (10, 230, 20), not red base video (220, 10, 10).
            self.assertGreater(float(rgb_tensor[..., 1].mean()), 0.7)
            self.assertLess(float(rgb_tensor[..., 0].mean()), 0.3)

    def test_single_unfaded_full_clip_patch_slices_at_latent_offset(self):
        with tempfile.TemporaryDirectory() as folder:
            base = _base_entry(1, "b1", 39)
            _write_video(os.path.join(folder, base["video"]["file"]), (220, 10, 10), 39)
            _write_latents(os.path.join(folder, base["stem"] + ".safetensors"), timing.tokens_for_frames(39), 1.0)

            patch = {
                "id": "p_full",
                "kind": "keyframe_chunk",
                "in_frame": 17,
                "out_frame": 39,
                "prompt": "Repaired pose.",
                "seed": 7,
            }
            p_entry = _patch_entry(
                "p_full", "b1", 39, context=0, origin=0, is_full_clip=True, latent_is_full_clip=True, output_start_l=0
            )
            _write_video(os.path.join(folder, p_entry["video"]["file"]), (20, 30, 230), 39)
            # Put distinct values in tokens [0..4] vs [5..11] to verify offset slicing at frame 17 -> token 5.
            p_lat = torch.zeros((1, 24, timing.tokens_for_frames(39), 2, 2), dtype=torch.float32)
            p_lat[:, :, :5] = 2.0
            p_lat[:, :, 5:] = 9.25
            save_file(
                {"video": p_lat, "audio": torch.zeros((1, 32, 2, timing.ticks_for_frames(39)))},
                os.path.join(folder, p_entry["stem"] + ".safetensors"),
            )

            manifest = {"name": "seq1", "segments": [base], "patches": [p_entry]}
            store.write_manifest(folder, manifest)
            entries = {1: base}
            tl = self._build_two_clip_timeline(
                patches_b1=[patch],
                memories_b2=[{"box": "b1", "frame": 17, "label": "pose"}],
            )
            recs = visual_memory.records(tl, 1, folder, entries, lambda _i, _e: True, 32, 32, manifest=manifest)
            with mock.patch.object(stacks, "ensure_clip_stack", side_effect=AssertionError("must not build stack@")):
                loaded = visual_memory.load(folder, entries, recs, manifest=manifest, timeline=tl)
            self.assertTrue(torch.allclose(loaded[0], torch.full_like(loaded[0], 9.25)))

    def test_faded_patch_falls_back_to_clip_stack_and_respects_trim_in(self):
        with tempfile.TemporaryDirectory() as folder:
            base = _base_entry(1, "b1", 39)
            _write_video(os.path.join(folder, base["video"]["file"]), (220, 10, 10), 39)
            _write_latents(os.path.join(folder, base["stem"] + ".safetensors"), timing.tokens_for_frames(39), 1.0)

            # Faded patch overlapping [17, 22) with fade_in=5 -> not raw-latent-eligible -> must composite via stack@.
            patch = {
                "id": "p_fade",
                "kind": "ai_chunk",
                "in_frame": 17,
                "out_frame": 39,
                "fade_in": 5,
                "prompt": "Soft blended repair.",
                "seed": 11,
            }
            p_entry = _patch_entry("p_fade", "b1", 39, context=0, origin=0, is_full_clip=True, latent_is_full_clip=True)
            _write_video(os.path.join(folder, p_entry["video"]["file"]), (10, 230, 20), 39)
            _write_latents(os.path.join(folder, p_entry["stem"] + ".safetensors"), timing.tokens_for_frames(39), 6.0)

            # Pre-create a stack@b1.mp4 with blue frames (10, 20, 230) to verify stack@ is used with trim_in=17 offset.
            stack_entry = {
                "stack": "b1",
                "stem": "stack@b1",
                "frames": 22,
                "context_frames": 0,
                "played": 22,
                "video": {"file": "stack@b1.mp4", "fps": 24.0, "width": 32, "height": 32, "frames": 22, "color_space": "sRGB"},
                "timeline": {"box": "b1"},
            }
            _write_video(os.path.join(folder, "stack@b1.mp4"), (10, 20, 230), 22)

            manifest = {"name": "seq1", "segments": [base], "patches": [p_entry]}
            store.write_manifest(folder, manifest)
            entries = {1: base}
            tl = self._build_two_clip_timeline(
                patches_b1=[patch],
                trim_b1={"in_frame": 17, "out_frame": 39},
                memories_b2=[{"box": "b1", "frame": 17, "label": "blended"}],
            )
            recs = visual_memory.records(tl, 1, folder, entries, lambda _i, _e: True, 32, 32, manifest=manifest)
            fake_vae = _FakeVAE()
            with mock.patch.object(stacks, "ensure_clip_stack", return_value=stack_entry) as mock_stack:
                loaded = visual_memory.load(
                    folder, entries, recs, vae=fake_vae, width=32, height=32, manifest=manifest, timeline=tl
                )
                pixels = visual_memory.load_pixels(folder, entries, recs, manifest=manifest, timeline=tl)

            self.assertEqual(mock_stack.call_count, 2)
            self.assertEqual(fake_vae.encode_calls, 1)
            # Channel 2 (blue) should dominate in VAE-encoded latent and loaded pixels.
            self.assertGreater(float(loaded[0][0, 2].mean()), 0.7)
            self.assertLess(float(loaded[0][0, 0].mean()), 0.3)
            self.assertIsNotNone(pixels[0])
            rgb_t, _ = pixels[0]
            self.assertGreater(float(rgb_t[..., 2].mean()), 0.7)
            self.assertLess(float(rgb_t[..., 0].mean()), 0.3)

    def test_patch_changes_trigger_remembered_staleness_in_timeline_node(self):
        with tempfile.TemporaryDirectory() as folder:
            base1 = _base_entry(1, "b1", 39)
            _write_video(os.path.join(folder, base1["video"]["file"]), (220, 10, 10), 39)
            _write_latents(os.path.join(folder, base1["stem"] + ".safetensors"), timing.tokens_for_frames(39), 1.0)

            tl_unpatched = self._build_two_clip_timeline(
                patches_b1=None,
                memories_b2=[{"box": "b1", "frame": 17, "label": "coat"}],
            )
            slots = rules.box_slots(tl_unpatched, 1, 39)
            settings = rules.box_settings(True, slots.mode, 32, 32, 39, True, "match")
            layout_b2 = rules.layout_key(tl_unpatched, 1, 39)
            entries = {1: base1}
            saved_memories = visual_memory.records(tl_unpatched, 1, folder, entries, lambda _i, _e: True, 32, 32)
            base2 = _base_entry(2, "b2", 22, layout=layout_b2)
            base2["timeline"]["memories"] = saved_memories
            base2["timeline"]["settings"] = settings
            _write_video(os.path.join(folder, base2["video"]["file"]), (100, 100, 100), 22)
            _write_latents(os.path.join(folder, base2["stem"] + ".safetensors"), timing.tokens_for_frames(22), 2.0)
            entries[2] = base2
            manifest = {"name": "seq1", "segments": [base1, base2], "patches": []}
            store.write_manifest(folder, manifest)

            known = {"width": 32, "height": 32, "context_frames": 39, "carry_audio": True, "ref_image_size": "match"}
            # Baseline unpatched clip 2 is up-to-date.
            prob = timeline_node.box_problem(
                tl_unpatched, 1, base2, folder, entries, known, 39, lambda _i, _e: True, manifest=manifest
            )
            self.assertIsNone(prob)

            # Adding an overlapping ai_chunk patch invalidates clip 2 with reason "remembered".
            patch = {"id": "p1", "kind": "ai_chunk", "in_frame": 17, "out_frame": 39, "prompt": "Fix.", "seed": 1}
            p_entry = _patch_entry("p1", "b1", 39)
            _write_video(os.path.join(folder, p_entry["video"]["file"]), (10, 230, 10), 39)
            _write_latents(os.path.join(folder, p_entry["stem"] + ".safetensors"), timing.tokens_for_frames(39), 5.0)
            manifest["patches"] = [p_entry]
            store.write_manifest(folder, manifest)

            tl_patched = self._build_two_clip_timeline(
                patches_b1=[patch],
                memories_b2=[{"box": "b1", "frame": 17, "label": "coat"}],
            )
            prob_added = timeline_node.box_problem(
                tl_patched, 1, base2, folder, entries, known, 39, lambda _i, _e: True, manifest=manifest
            )
            self.assertIsNotNone(prob_added)
            self.assertEqual(prob_added[0], "remembered")

            # After clip 2 is re-rendered with the patched memory record, it becomes up-to-date.
            base2["timeline"]["memories"] = visual_memory.records(
                tl_patched, 1, folder, entries, lambda _i, _e: True, 32, 32, manifest=manifest
            )
            self.assertIsNone(
                timeline_node.box_problem(
                    tl_patched, 1, base2, folder, entries, known, 39, lambda _i, _e: True, manifest=manifest
                )
            )

            # Re-rendering the patch (new created timestamp) invalidates clip 2 again ("remembered").
            p_entry_v2 = _patch_entry("p1", "b1", 39, created="2026-12-01T10:15:00")
            manifest["patches"] = [p_entry_v2]
            store.write_manifest(folder, manifest)
            prob_rerendered = timeline_node.box_problem(
                tl_patched, 1, base2, folder, entries, known, 39, lambda _i, _e: True, manifest=manifest
            )
            self.assertIsNotNone(prob_rerendered)
            self.assertEqual(prob_rerendered[0], "remembered")

            # Bypassing the patch also invalidates clip 2 (saved had patch, now none).
            tl_bypassed = self._build_two_clip_timeline(
                patches_b1=[{**patch, "bypass": True}],
                memories_b2=[{"box": "b1", "frame": 17, "label": "coat"}],
            )
            prob_bypassed = timeline_node.box_problem(
                tl_bypassed, 1, base2, folder, entries, known, 39, lambda _i, _e: True, manifest=manifest
            )
            self.assertIsNotNone(prob_bypassed)
            self.assertEqual(prob_bypassed[0], "remembered")


class PatchedStillContinuityAndPinsTest(unittest.TestCase):
    def test_closing_frame_bypasses_unpatched_last_png_for_single_patch_and_validates_pin(self):
        with tempfile.TemporaryDirectory() as root:
            seq_name = "seq_patch"
            folder = os.path.join(root, seq_name)
            os.makedirs(folder, exist_ok=True)

            base = _base_entry(1, "b1", 22)
            _write_video(os.path.join(folder, base["video"]["file"]), (230, 10, 10), 22)
            _write_latents(os.path.join(folder, base["stem"] + ".safetensors"), timing.tokens_for_frames(22), 1.0)
            # Save an unpatched RED _last.png that MUST be bypassed when patched.
            Image.new("RGB", (32, 32), (230, 10, 10)).save(os.path.join(folder, base["stem"] + "_last.png"))

            # Windowed GREEN patch covering closing frame 21 (origin=17, 5 frames).
            patch = {"id": "p_close", "kind": "ai_chunk", "in_frame": 17, "out_frame": 22, "prompt": "Fix end.", "seed": 3}
            p_entry = _patch_entry(
                "p_close", "b1", 5, context=0, origin=17, is_full_clip=False, latent_is_full_clip=False, output_start_l=17
            )
            _write_video(os.path.join(folder, p_entry["video"]["file"]), (10, 230, 20), 5)

            manifest = {"name": seq_name, "segments": [base], "patches": [p_entry]}
            store.write_manifest(folder, manifest)

            b1 = box("b1", 22, "Clip 1.", cut=True)
            b1["patches"] = [patch]
            b2 = box("b2", 22, "Clip 2.", cut=True, memory="scene_tail")
            doc = document([b1, b2])
            parsed = rules.parse(json.dumps(doc))

            with mock.patch.object(stacks, "ensure_clip_stack", side_effect=AssertionError("must not build stack@")):
                plan = still_continuity.resolve(parsed, 1, {"kind": "first"}, manifest=manifest, folder=folder)
                closing_sources = [s for s in plan["sources"] if s.get("closing")]
                self.assertEqual(len(closing_sources), 1)
                src = closing_sources[0]
                self.assertIsNone(src["file"])
                self.assertEqual(src["patch_mode"], "patch")
                self.assertEqual(src["video_frame"], 4)  # 21 - 17
                # Unpatched mid-action frame outside [17, 22) must remain unpatched.
                mid_sources = [s for s in plan["sources"] if not s.get("closing")]
                for mid in mid_sources:
                    self.assertNotIn("patch_mode", mid)

                img = still_continuity.extract_frame_image(src, folder)
            self.assertIsNotNone(img)
            r, g, b = img.getpixel((16, 16))
            self.assertGreater(g, 180)
            self.assertLess(r, 80)

            # Schema validation via contracts.py must accept the patched pin.
            pin = src["pin"]
            self.assertEqual(pin["patch_mode"], "patch")
            self.assertEqual(pin["patch_id"], "p_close")
            self.assertIsNone(pin["latent_stamp"])
            doc_with_pin = json.loads(json.dumps(doc))
            doc_with_pin["boxes"][1]["previews"] = [{"target": {"kind": "first"}, "frame": 0, "still_source": pin}]
            contracts.validate("timeline", doc_with_pin)

            # stills.resolve_pin and stills.load_source honor the patched pin and return GREEN pixels.
            body = {"name": seq_name, "timeline": json.dumps(doc), "box": "b2", "target": {"kind": "first"}}
            with mock.patch.object(continuity, "sequences_root", return_value=root):
                resolved, frame_t = stills.load_source(body, pin)
                self.assertEqual(resolved["conditioning"], "pixels")
                self.assertEqual(resolved["patch_mode"], "patch")
                self.assertGreater(float(frame_t[..., 1].mean()), 0.7)
                self.assertLess(float(frame_t[..., 0].mean()), 0.3)

                # Bypassing the patch invalidates the pinned still source!
                doc_bypassed = json.loads(json.dumps(doc))
                doc_bypassed["boxes"][0]["patches"][0]["bypass"] = True
                body_bypassed = {**body, "timeline": json.dumps(doc_bypassed)}
                with self.assertRaises(ValueError):
                    stills.resolve_pin(body_bypassed, pin)

    def test_masked_or_faded_patch_uses_stack_for_still_extraction_and_load_source(self):
        with tempfile.TemporaryDirectory() as root:
            seq_name = "seq_stack"
            folder = os.path.join(root, seq_name)
            os.makedirs(folder, exist_ok=True)

            base = _base_entry(1, "b1", 22)
            _write_video(os.path.join(folder, base["video"]["file"]), (230, 10, 10), 22)
            Image.new("RGB", (32, 32), (230, 10, 10)).save(os.path.join(folder, base["stem"] + "_last.png"))

            # Faded patch at closing frame 21 -> requires stack@.
            patch = {
                "id": "p_fade",
                "kind": "ai_chunk",
                "in_frame": 17,
                "out_frame": 22,
                "fade_out": 3,
                "prompt": "Fade.",
                "seed": 5,
            }
            p_entry = _patch_entry("p_fade", "b1", 22)
            _write_video(os.path.join(folder, p_entry["video"]["file"]), (10, 230, 10), 22)

            stack_entry = {
                "stack": "b1",
                "stem": "stack@b1",
                "frames": 22,
                "context_frames": 0,
                "played": 22,
                "video": {"file": "stack@b1.mp4", "fps": 24.0, "width": 32, "height": 32, "frames": 22, "color_space": "sRGB"},
                "timeline": {"box": "b1"},
            }
            _write_video(os.path.join(folder, "stack@b1.mp4"), (15, 25, 230), 22)

            manifest = {"name": seq_name, "segments": [base], "patches": [p_entry]}
            store.write_manifest(folder, manifest)

            b1 = box("b1", 22, "Clip 1.", cut=True)
            b1["patches"] = [patch]
            b2 = box("b2", 22, "Clip 2.", cut=True, memory="scene_tail")
            doc = document([b1, b2])
            parsed = rules.parse(json.dumps(doc))

            # resolve() must NOT build stack@ eagerly.
            with mock.patch.object(stacks, "ensure_clip_stack", side_effect=AssertionError("must not build during resolve")):
                plan = still_continuity.resolve(parsed, 1, {"kind": "first"}, manifest=manifest, folder=folder)
            src = next(s for s in plan["sources"] if s.get("closing"))
            self.assertEqual(src["patch_mode"], "stack")
            self.assertIsNone(src["file"])

            # extract_frame_image builds/reuses stack@ and returns BLUE pixels.
            with mock.patch.object(stacks, "ensure_clip_stack", return_value=stack_entry) as mock_stack:
                img = still_continuity.extract_frame_image(src, folder)
            self.assertEqual(mock_stack.call_count, 1)
            r, g, b = img.getpixel((16, 16))
            self.assertGreater(b, 180)
            self.assertLess(r, 80)

            # stills.load_source honors the stack pin and returns BLUE pixels.
            body = {"name": seq_name, "timeline": json.dumps(doc), "box": "b2", "target": {"kind": "first"}}
            with mock.patch.object(continuity, "sequences_root", return_value=root), \
                    mock.patch.object(stacks, "ensure_clip_stack", return_value=stack_entry) as mock_stack_load:
                resolved, frame_t = stills.load_source(body, src["pin"])
            self.assertEqual(mock_stack_load.call_count, 1)
            self.assertEqual(resolved["patch_mode"], "stack")
            self.assertGreater(float(frame_t[..., 2].mean()), 0.7)
            self.assertLess(float(frame_t[..., 0].mean()), 0.3)

    def test_unpatched_pin_is_rejected_when_visual_patch_added_but_valid_for_audio_patch(self):
        with tempfile.TemporaryDirectory() as root:
            seq_name = "seq_stale"
            folder = os.path.join(root, seq_name)
            os.makedirs(folder, exist_ok=True)

            base = _base_entry(1, "b1", 22)
            _write_video(os.path.join(folder, base["video"]["file"]), (230, 10, 10), 22)
            _write_latents(os.path.join(folder, base["stem"] + ".safetensors"), timing.tokens_for_frames(22), 1.0)
            manifest = {"name": seq_name, "segments": [base], "patches": []}
            store.write_manifest(folder, manifest)

            doc = document([box("b1", 22, "Clip 1.", cut=True), box("b2", 22, "Clip 2.", cut=True, memory="scene_tail")])
            parsed = rules.parse(json.dumps(doc))
            plan = still_continuity.resolve(parsed, 1, {"kind": "first"}, manifest=manifest, folder=folder)
            unpatched_pin = next(s for s in plan["sources"] if s.get("closing"))["pin"]
            self.assertNotIn("patches", unpatched_pin)

            # Audio-only patch does NOT invalidate the unpatched pin.
            doc_audio = json.loads(json.dumps(doc))
            doc_audio["boxes"][0]["patches"] = [
                {"id": "ap1", "kind": "audio_patch", "in_frame": 0, "out_frame": 22, "audio_mode": "mute"}
            ]
            body_audio = {"name": seq_name, "timeline": json.dumps(doc_audio), "box": "b2", "target": {"kind": "first"}}
            with mock.patch.object(continuity, "sequences_root", return_value=root):
                resolved = stills.resolve_pin(body_audio, unpatched_pin)
                self.assertEqual(resolved["conditioning"], "original_latent")

            # Adding an overlapping visual patch DOES invalidate the unpatched pin.
            p_entry = _patch_entry("p_new", "b1", 22)
            _write_video(os.path.join(folder, p_entry["video"]["file"]), (10, 230, 10), 22)
            manifest["patches"] = [p_entry]
            store.write_manifest(folder, manifest)
            doc_visual = json.loads(json.dumps(doc))
            doc_visual["boxes"][0]["patches"] = [
                {"id": "p_new", "kind": "ai_chunk", "in_frame": 17, "out_frame": 22, "prompt": "Fix.", "seed": 9}
            ]
            body_visual = {"name": seq_name, "timeline": json.dumps(doc_visual), "box": "b2", "target": {"kind": "first"}}
            with mock.patch.object(continuity, "sequences_root", return_value=root):
                with self.assertRaises(ValueError):
                    stills.resolve_pin(body_visual, unpatched_pin)

    def test_retimed_reversed_patched_clip_skips_raw_latent_fast_path_and_uses_stack(self):
        with tempfile.TemporaryDirectory() as folder:
            base = _base_entry(1, "b1", 39)
            _write_video(os.path.join(folder, base["video"]["file"]), (220, 20, 20), 39)
            _write_latents(os.path.join(folder, base["stem"] + ".safetensors"), timing.tokens_for_frames(39), 1.0)

            p_entry = _patch_entry("p_rev", "b1", 39)
            _write_video(os.path.join(folder, p_entry["video"]["file"]), (20, 220, 20), 39)
            _write_latents(os.path.join(folder, p_entry["stem"] + ".safetensors"), timing.tokens_for_frames(39), 7.0)

            stack_entry = {
                "stem": "stack@b1",
                "frames": 20,
                "context_frames": 0,
                "latent_width": 64,
                "latent_height": 64,
                "video": {"file": "stack@b1.mp4", "width": 64, "height": 64, "fps": 24, "frames": 20, "color_space": "sRGB"},
            }
            _write_video(os.path.join(folder, "stack@b1.mp4"), (20, 40, 220), 20)

            manifest = {"name": "seq_retimed_patch", "segments": [base], "patches": [p_entry]}
            b1 = box("b1", 39, "Clip 1.", cut=True)
            b1["speed"] = 2.0
            b1["reverse"] = True
            b1["patches"] = [
                {"id": "p_rev", "kind": "ai_chunk", "in_frame": 0, "out_frame": 39, "prompt": "Patched.", "seed": 11}
            ]
            b2 = box("b2", 22, "Clip 2.", cut=True, memory="scene_tail")
            parsed = rules.parse(json.dumps(document([b1, b2])))

            recs = visual_memory.records(
                parsed, 1, folder, {1: base}, lambda *_: True, manifest=manifest,
            )
            self.assertEqual(len(recs), 1)
            self.assertTrue(recs[0].get("reverse"))
            self.assertEqual(recs[0].get("speed"), 2.0)
            self.assertEqual(len(recs[0].get("patches") or []), 1)

            from h3_continuity import imported_videos
            vae = _FakeVAE()
            encode_calls = []

            def _fake_encode(dir_path, entry, start_frame, want_frames, tw, th, vae_obj, carry_audio=False):
                encode_calls.append((entry["stem"], start_frame, want_frames))
                return torch.full((1, 24, 2, 2, 2), 5.5, dtype=torch.float32), None, None

            with mock.patch.object(stacks, "ensure_clip_stack", return_value=stack_entry) as mock_stack, \
                    mock.patch.object(imported_videos, "encode_clip_window", side_effect=_fake_encode), \
                    mock.patch.object(store, "load_video_window", side_effect=AssertionError("must not slice raw causal latents when reversed")):
                windows = visual_memory.load(
                    folder, {1: base}, recs, vae=vae, width=64, height=64, manifest=manifest, timeline=parsed,
                )

            self.assertEqual(mock_stack.call_count, 1)
            self.assertEqual(len(encode_calls), 1)
            self.assertEqual(encode_calls[0][0], "stack@b1")
            self.assertTrue(torch.allclose(windows[0], torch.full((1, 24, 2, 2, 2), 5.5)))

            pixels = visual_memory.load_pixels(folder, {1: base}, recs, manifest=manifest, timeline=parsed)
            self.assertIsNotNone(pixels[0])
            rgb_t, _ = pixels[0]
            self.assertGreater(float(rgb_t[..., 1].mean()), 0.7)
            self.assertLess(float(rgb_t[..., 0].mean()), 0.3)

    def test_stills_sources_pixel_source_scene_refs_and_nodes_fingerprint_for_patched_pins(self):
        """stills.sources, load_pixel_source, _continuity_pixel_ref, still_scene.references, and still_nodes honor patch@ offset and stack@."""
        from h3_continuity import still_nodes, still_scene
        with tempfile.TemporaryDirectory() as folder:
            base = _base_entry(1, "b1", 22)
            _write_video(os.path.join(folder, base["video"]["file"]), (220, 20, 20), 22)
            _write_latents(os.path.join(folder, base["stem"] + ".safetensors"), timing.tokens_for_frames(22), 1.0)

            # Windowed patch covering [17, 22) (origin=17, 5 frames): frame 0 BLUE (moment 17), frames 1..4 RED
            p_win = _patch_entry("p_win", "b1", 5, origin=17, is_full_clip=False, output_start_l=17)
            win_frames = torch.zeros((5, 32, 32, 3), dtype=torch.float32)
            win_frames[0, ..., 2] = 0.90  # BLUE at local index 0 (clip frame 17)
            win_frames[1:, ..., 0] = 0.90  # RED at local indices 1..4 (clip frames 18..21)
            media.write_segment_video(os.path.join(folder, p_win["video"]["file"]), win_frames, fps=24.0, crf=0)

            # Faded patch (forces patch_mode="stack")
            p_fade = _patch_entry("p_fade", "b1", 22)
            _write_video(os.path.join(folder, p_fade["video"]["file"]), (20, 220, 20), 22)
            stack_entry = {
                "stem": "stack@b1",
                "frames": 22,
                "context_frames": 0,
                "video": {"file": "stack@b1.mp4", "width": 32, "height": 32, "fps": 24.0, "frames": 22, "color_space": "sRGB"},
            }
            _write_video(os.path.join(folder, "stack@b1.mp4"), (20, 220, 20), 22)

            # --- Case A: windowed patch_mode="patch" (origin=17) ---
            manifest_win = {"name": "seq_win", "segments": [base], "patches": [p_win]}
            store.write_manifest(folder, manifest_win)
            b1_win = box("b1", 22, "Clip 1.", cut=True)
            b1_win["patches"] = [{"id": "p_win", "kind": "ai_chunk", "in_frame": 17, "out_frame": 22, "prompt": "Win.", "seed": 3}]
            b2 = box("b2", 22, "Clip 2.", cut=True, memory="scene_tail")
            tl_win_str = json.dumps(document([b1_win, b2]))
            body_win = {"name": "seq_win", "timeline": tl_win_str, "box": "b1", "target": {"kind": "last"}}

            with mock.patch.object(stills, "_sequence", return_value=(rules.parse(tl_win_str), folder, "seq_win")), \
                    mock.patch.object(still_continuity, "resolve", return_value={"status": "ready", "sources": [], "missing": [], "anchors": []}), \
                    mock.patch.object(stills, "_contained", side_effect=lambda root, *parts: os.path.join(root, *parts)):
                src_res = stills.sources(body_win)
                self.assertTrue(src_res["ok"], src_res)
                b1_pin = next(c for c in src_res["choices"] if c["box"] == "b1")
                self.assertEqual(b1_pin["patch_mode"], "patch")
                self.assertEqual(b1_pin["patch_id"], "p_win")
                self.assertIsNone(b1_pin["latent_stamp"])
                self.assertEqual(b1_pin["moment"], 21)
                resolved_last = stills.resolve_pin(body_win, b1_pin)
                self.assertEqual(resolved_last["video_frame"], 4)

                # Pinning moment=17 (patch local frame 0 = BLUE, while frames 1..4 are RED) must decode BLUE, NOT clamp to frame 4 RED
                pin_m17 = {**b1_pin, "moment": 17}
                resolved_win = stills.resolve_pin(body_win, pin_m17)
                self.assertEqual(resolved_win["video_frame"], 0)
                scene_refs = still_scene.references({**body_win, "source": pin_m17}, rules.parse(tl_win_str), 0, 17)
                action_ref = next(r for r in scene_refs if "current action state" in r["roles"])
                pix_win = stills.load_pixel_source(action_ref)
                self.assertGreater(float(pix_win[..., 2].mean()), 0.7)
                self.assertLess(float(pix_win[..., 0].mean()), 0.3)

                # H3C_StillImageSource fingerprint includes patch metadata & video_frame
                fp_win = still_nodes.H3C_StillImageSource.fingerprint_inputs(source=json.dumps(action_ref))
                self.assertIsInstance(fp_win, tuple)
                self.assertIn("patch", fp_win)

            # --- Case B: faded patch -> patch_mode="stack" (uses stack@b1.mp4 GREEN, not base RED) ---
            manifest_fade = {"name": "seq_fade", "segments": [base], "patches": [p_fade]}
            store.write_manifest(folder, manifest_fade)
            b1_fade = box("b1", 22, "Clip 1.", cut=True)
            b1_fade["patches"] = [{"id": "p_fade", "kind": "ai_chunk", "in_frame": 0, "out_frame": 22, "fade_out": 4, "prompt": "Fade.", "seed": 4}]
            tl_fade_str = json.dumps(document([b1_fade, b2]))
            body_fade = {"name": "seq_fade", "timeline": tl_fade_str, "box": "b2", "target": {"kind": "first"}}

            with mock.patch.object(stills, "_sequence", return_value=(rules.parse(tl_fade_str), folder, "seq_fade")), \
                    mock.patch.object(still_continuity, "resolve", return_value={"status": "ready", "sources": [], "missing": [], "anchors": []}), \
                    mock.patch.object(stacks, "ensure_clip_stack", return_value=stack_entry), \
                    mock.patch.object(stills, "_contained", side_effect=lambda root, *parts: os.path.join(root, *parts)):
                src_fade = stills.sources(body_fade)
                self.assertTrue(src_fade["ok"], src_fade)
                fade_pin = next(c for c in src_fade["choices"] if c["box"] == "b1")
                self.assertEqual(fade_pin["patch_mode"], "stack")
                self.assertIsNone(fade_pin["latent_stamp"])
                cont_ref = stills._continuity_pixel_ref(
                    {"kind": "video_frame", "box_id": "b1", "clip": 1, "frame": 21, "closing": True, "label": "closing", "pin": fade_pin},
                    body_fade, "seq_fade", folder,
                )
                pix_fade = stills.load_pixel_source(cont_ref)
                self.assertGreater(float(pix_fade[..., 1].mean()), 0.7)
                self.assertLess(float(pix_fade[..., 0].mean()), 0.3)

                fp_fade = still_nodes.H3C_StillImageSource.fingerprint_inputs(source=json.dumps(cont_ref))
                self.assertIsInstance(fp_fade, tuple)
                self.assertIn("stack", fp_fade)
                self.assertTrue(fp_fade[0].endswith("stack@b1.mp4"))

    def test_retimed_reversed_stack_frame_mapping_explicit_pin_invalidation_and_dim_fallback(self):
        """stack@ still decoding maps speed/reverse accurately, _resolve_explicit_pin rejects stale pins, and load() checks dimensions."""
        with tempfile.TemporaryDirectory() as folder:
            base = _base_entry(1, "b1", 22, size=32)
            _write_video(os.path.join(folder, base["video"]["file"]), (220, 20, 20), 22, size=32)
            _write_latents(os.path.join(folder, base["stem"] + ".safetensors"), timing.tokens_for_frames(22), 1.0, size=32)

            p_fade = _patch_entry("p_rev_fade", "b1", 22, size=32)
            _write_video(os.path.join(folder, p_fade["video"]["file"]), (20, 220, 20), 22, size=32)
            _write_latents(os.path.join(folder, p_fade["stem"] + ".safetensors"), timing.tokens_for_frames(22), 9.0, size=32)

            # Reversed stack@b1.mp4: playback frame 0 (source frame 21) = BLUE, playback frames 1..21 = RED
            rev_frames = torch.zeros((22, 32, 32, 3), dtype=torch.float32)
            rev_frames[0, ..., 2] = 0.90   # playback frame 0 (source frame 21) BLUE
            rev_frames[1:, ..., 0] = 0.90  # playback frames 1..21 (source 20..0) RED
            media.write_segment_video(os.path.join(folder, "stack@b1.mp4"), rev_frames, fps=24.0, crf=0)
            stack_entry = {
                "stem": "stack@b1",
                "frames": 22,
                "context_frames": 0,
                "video": {"file": "stack@b1.mp4", "width": 32, "height": 32, "fps": 24.0, "frames": 22, "color_space": "sRGB"},
            }

            b1 = box("b1", 22, "Clip 1.", cut=True)
            b1["reverse"] = True
            b1["patches"] = [{"id": "p_rev_fade", "kind": "ai_chunk", "in_frame": 0, "out_frame": 22, "fade_in": 4, "fade_out": 4, "prompt": "Fade.", "seed": 5}]
            b2 = box("b2", 22, "Clip 2.", cut=True, memory="scene_tail")
            tl_str = json.dumps(document([b1, b2]))
            parsed = rules.parse(tl_str)
            manifest = {"name": "seq_rev", "segments": [base], "patches": [p_fade]}
            store.write_manifest(folder, manifest)

            # 1. stack_playback_frame on reversed clip maps source frame 21 -> stack frame 0, source frame 0 -> stack frame 21
            self.assertEqual(still_continuity.stack_playback_frame(parsed, 0, 21), 0)
            self.assertEqual(still_continuity.stack_playback_frame(parsed, 0, 0), 21)

            # Speed 2.0x clip (22f -> 11f visible): source frame 8 -> stack frame 4
            b1_fast = box("b1", 22, "Clip 1.", cut=True)
            b1_fast["speed"] = 2.0
            parsed_fast = rules.parse(json.dumps(document([b1_fast, b2])))
            self.assertEqual(still_continuity.stack_playback_frame(parsed_fast, 0, 8), 4)

            # Verify extract_frame_image & stills.load_source decode RED (stack frame 21 = visible - 1) for closing source frame 0 (trim_in)
            plan = still_continuity.resolve(parsed, 1, {"kind": "first"}, manifest=manifest, folder=folder, continuity="auto")
            src = next(s for s in plan["sources"] if s.get("label") == "moment before this cut")
            self.assertEqual(src["patch_mode"], "stack")
            self.assertEqual(src["frame"], 0)
            self.assertEqual(src["video_frame"], 21)
            self.assertFalse(src["closing"])
            self.assertEqual(src["pin"]["speed"], 1.0)
            self.assertTrue(src["pin"]["reverse"])
            with mock.patch.object(stacks, "ensure_clip_stack", return_value=stack_entry):
                img = still_continuity.extract_frame_image(src, folder=folder)
            self.assertIsNotNone(img)
            arr = np.array(img)
            self.assertGreater(float(arr[..., 0].mean()), 180.0)
            self.assertLess(float(arr[..., 2].mean()), 60.0)

            seq_name = os.path.basename(folder)
            body = {"name": seq_name, "timeline": tl_str, "box": "b2", "target": {"kind": "first"}}
            with mock.patch.object(stills, "_sequence", return_value=(parsed, folder, seq_name)), \
                    mock.patch.object(stacks, "ensure_clip_stack", return_value=stack_entry), \
                    mock.patch.object(stills, "_contained", side_effect=lambda root, *parts: os.path.join(root, *parts)):
                _, loaded_pix = stills.load_source(body, src["pin"])
            self.assertGreater(float(loaded_pix[..., 0].mean()), 0.7)
            self.assertLess(float(loaded_pix[..., 2].mean()), 0.3)

            # Toggling reverse or changing speed invalidates the pin in both _resolve_explicit_pin and stills.resolve_pin
            b1_fwd = box("b1", 22, "Clip 1.", cut=True)
            b1_fwd["patches"] = [{"id": "p_rev_fade", "kind": "ai_chunk", "in_frame": 0, "out_frame": 22, "fade_out": 4, "prompt": "Fade.", "seed": 5}]
            tl_fwd = json.dumps(document([b1_fwd, b2]))
            parsed_fwd = rules.parse(tl_fwd)
            self.assertIsNone(
                still_continuity._resolve_explicit_pin(
                    parsed_fwd, src["pin"], {"b1": base}, {}, folder, seq_name, False, manifest=manifest,
                )
            )
            with mock.patch.object(stills, "_sequence", return_value=(parsed_fwd, folder, seq_name)), \
                    mock.patch.object(stills, "_contained", side_effect=lambda root, *parts: os.path.join(root, *parts)):
                with self.assertRaises(ValueError):
                    stills.resolve_pin({"name": seq_name, "timeline": tl_fwd, "box": "b2"}, src["pin"])

            # 2. _resolve_explicit_pin rejects stale patched pin once the covering patch is bypassed
            b1_byp = box("b1", 22, "Clip 1.", cut=True)
            b1_byp["reverse"] = True
            b1_byp["patches"] = [{"id": "p_rev_fade", "kind": "ai_chunk", "in_frame": 0, "out_frame": 22, "fade_out": 4, "bypass": True, "prompt": "Fade.", "seed": 5}]
            parsed_byp = rules.parse(json.dumps(document([b1_byp, b2])))
            stale_explicit = still_continuity._resolve_explicit_pin(
                parsed_byp, src["pin"], {"b1": base}, {}, folder, "seq_rev", False, manifest=manifest,
            )
            self.assertIsNone(stale_explicit)

            # And rejects an unpatched explicit pin when a covering visual patch is active
            unpatched_pin = {k: v for k, v in src["pin"].items() if k not in ("patch_mode", "patches", "patch_id")}
            stale_unpatched = still_continuity._resolve_explicit_pin(
                parsed, unpatched_pin, {"b1": base}, {}, folder, "seq_rev", False, manifest=manifest,
            )
            self.assertIsNone(stale_unpatched)

            # 3. visual_memory.load falls back to stack@ + VAE when patch@ latent dims (32x32) != requested (64x64)
            b1_dim = box("b1", 22, "Clip 1.", cut=True)
            b1_dim["patches"] = [{"id": "p_rev_fade", "kind": "ai_chunk", "in_frame": 0, "out_frame": 22, "prompt": "Unfaded.", "seed": 6}]
            b2_mem = box("b2", 22, "Clip 2.", cut=True, memory="scene_tail")
            parsed_dim = rules.parse(json.dumps(document([b1_dim, b2_mem])))
            recs_dim = visual_memory.records(parsed_dim, 1, folder, {1: base}, lambda *_: True, manifest=manifest)
            from h3_continuity import imported_videos
            encode_calls = []

            def _fake_encode(dir_path, entry, start_frame, want_frames, tw, th, vae_obj, carry_audio=False):
                encode_calls.append((entry["stem"], tw, th))
                return torch.full((1, 24, 5, 4, 4), 4.25, dtype=torch.float32), None, None

            with mock.patch.object(stacks, "ensure_clip_stack", return_value=stack_entry), \
                    mock.patch.object(imported_videos, "encode_clip_window", side_effect=_fake_encode), \
                    mock.patch.object(store, "load_video_window", side_effect=AssertionError("must fall back on dim mismatch")):
                wins = visual_memory.load(
                    folder, {1: base}, recs_dim, vae=_FakeVAE(), width=64, height=64, manifest=manifest, timeline=parsed_dim,
                )
            self.assertEqual(encode_calls, [("stack@b1", 64, 64)])
            self.assertEqual(tuple(wins[0].shape[-2:]), (4, 4))


if __name__ == "__main__":
    unittest.main()
