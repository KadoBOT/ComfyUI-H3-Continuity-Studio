"""Unit tests for native `audio_source_take` resolution across stack gating, stale-tail digesting,
continuation tail carry, bridge edges, flatten eligibility, and instant CPU flatten."""

import copy
import json
import os
import tempfile
import unittest
from unittest import mock

import av
import numpy as np
import torch

from tests.continuity_support import enable_comfy_cpu

enable_comfy_cpu()

from h3_continuity import (  # noqa: E402
    bridges,
    conditioning,
    flatten as flatten_mod,
    media,
    nodes,
    patches,
    stacks,
    store,
    timeline as rules,
    timeline_node,
    timing,
    track_output,
    tracks,
)

from .helpers import box, document  # noqa: E402
from .test_partial_video import coded  # noqa: E402
from .test_patch_render_and_carry import FakeCoreNodes, RecordingClip  # noqa: E402

RATE = 8000
SIZE = 64


def _make_ramped_audio_latent(frames, offset=0.0):
    """Create a `(1, 32, 2, ticks)` tensor where tick `t` has value `offset + t / 1000.0`."""
    ticks = timing.ticks_for_frames(frames)
    ramp = torch.arange(ticks, dtype=torch.float32) / 1000.0 + float(offset)
    return ramp.view(1, 1, 1, ticks).expand(1, 32, 2, ticks).clone()


def _write_segment(
    folder,
    stem,
    images,
    audio_level,
    *,
    created,
    index=None,
    box_id=None,
    patch_id=None,
    base_take=None,
    context_frames=0,
    played=None,
    video_fill=0.2,
    audio_latent=None,
    waveform=None,
    carried_audio=False,
    extra=None,
):
    frame_count = images.shape[0]
    total_frames = context_frames + (frame_count if played is None else max(frame_count, played))
    grid_total = total_frames
    if grid_total < 5 or (grid_total - 5) % 17 != 0:
        grid_total = 5 + 17 * max(0, (grid_total - 5 + 16) // 17)
    tokens = timing.tokens_for_frames(grid_total)
    ticks = timing.ticks_for_frames(grid_total)
    video_latent = torch.full((1, 24, tokens, SIZE // 16, SIZE // 16), float(video_fill), dtype=torch.float32)
    if audio_latent is None:
        audio_latent = torch.full((1, 32, 2, ticks), float(audio_level), dtype=torch.float32)
    if waveform is None:
        waveform = torch.full((2, timing.sample_at_frame(grid_total, RATE)), float(audio_level), dtype=torch.float32)
    tl = {}
    if box_id is not None:
        tl["box"] = box_id
    if patch_id is not None:
        tl["patch"] = patch_id
    if base_take is not None:
        tl["base_take"] = base_take
    entry = {
        "stem": stem,
        "frames": grid_total,
        "context_frames": context_frames,
        "carried_audio": bool(carried_audio),
        "latent_width": SIZE,
        "latent_height": SIZE,
        "audio_sample_rate": RATE,
        "created": created,
        "video": {
            "file": stem + ".mp4",
            "frames": frame_count,
            "fps": 24,
            "width": images.shape[2],
            "height": images.shape[1],
            "color_space": "sRGB",
            "codec": "H.264",
        },
        "timeline": tl,
    }
    if index is not None:
        entry["index"] = index
    if patch_id is not None:
        entry["patch"] = patch_id
        entry["box"] = box_id
    if base_take is not None:
        entry["base_take"] = base_take
    if played is not None:
        entry["played"] = played
    if extra:
        entry.update(extra)

    mp4_path = os.path.join(folder, stem + ".mp4")
    media.write_segment_video(mp4_path, images, 24, 18)
    store.save_segment(folder, entry, video_latent, audio_latent, waveform)
    store.save_first_frame(folder, entry, images[0])
    store.save_last_frame(folder, entry, images[-1])
    return entry


def _write_imported_segment(folder, stem, images, audio_level, *, created, index=None, box_id=None):
    frame_count = images.shape[0]
    waveform = torch.full((2, timing.sample_at_frame(frame_count, RATE)), float(audio_level), dtype=torch.float32)
    entry = {
        "stem": stem,
        "frames": frame_count,
        "played": frame_count,
        "context_frames": 0,
        "imported": True,
        "latent_width": SIZE,
        "latent_height": SIZE,
        "audio_sample_rate": RATE,
        "created": created,
        "video": {
            "file": stem + ".mp4",
            "frames": frame_count,
            "fps": 24,
            "width": images.shape[2],
            "height": images.shape[1],
            "color_space": "sRGB",
            "codec": "H.264",
        },
        "timeline": {"box": box_id} if box_id else {},
    }
    if index is not None:
        entry["index"] = index
    mp4_path = os.path.join(folder, stem + ".mp4")
    media.write_segment_video(mp4_path, images, 24, 18)
    store.save_imported_segment(folder, entry, waveform)
    store.save_first_frame(folder, entry, images[0])
    store.save_last_frame(folder, entry, images[-1])
    return entry


class _FakeVideoVAE:
    def __init__(self, fill_v=0.33):
        self.fill_v = fill_v
        self.encode_calls = 0

    def encode(self, frames):
        self.encode_calls += 1
        n = int(frames.shape[0])
        tokens = timing.tokens_for_frames(n)
        h = int(frames.shape[1]) // 16
        w = int(frames.shape[2]) // 16
        return torch.full((1, 24, tokens, h, w), float(self.fill_v), dtype=torch.float32)

    def decode(self, latent):
        n = timing.frames_for_tokens(int(latent.shape[2]))
        h = int(latent.shape[3]) * 16
        w = int(latent.shape[4]) * 16
        return torch.full((1, n, h, w, 3), 0.5, dtype=torch.float32)


class _FakeAudioVAE:
    audio_sample_rate = RATE

    def __init__(self):
        self.encode_calls = 0
        self.last_mean = None

    def encode(self, wave_b_t_c):
        self.encode_calls += 1
        mean_val = float(wave_b_t_c.mean().item())
        self.last_mean = mean_val
        # 1 tick = RATE / 40 samples
        ticks = max(1, round(int(wave_b_t_c.shape[1]) * timing.AUDIO_TICKS_PER_SECOND / RATE))
        return torch.full((1, 32, 2, ticks), mean_val, dtype=torch.float32)


class TestAudioSourceTake(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.folder = self.tmp.name

    def tearDown(self):
        self.tmp.cleanup()

    def test_standalone_audio_source_take_triggers_compositing_and_resolver_fallback(self):
        base_created = "2026-12-01T10:00:01"
        audio_created = "2026-12-01T10:00:02"
        frames = 56
        base_entry = _write_segment(
            self.folder, "seg_0001", coded(frames, 0, SIZE), 0.85,
            created=base_created, index=1, box_id="a", context_frames=0,
        )
        audio_entry = _write_segment(
            self.folder, "seg_0001_alt", coded(frames, 1, SIZE), 0.25,
            created=audio_created, index=99, box_id="other", context_frames=0,
        )
        manifest = {"version": 1, "name": "seq", "segments": [base_entry, audio_entry], "patches": [], "takes": []}
        store.write_manifest(self.folder, manifest)

        doc = document(
            [box("a", frames, "Standalone audio override.", cut=True, exact=True, audio_source_take=audio_created)],
            requires=[patches.FEATURE],
        )
        tl = rules.parse(json.dumps(doc))

        # Requirement 1: shared resolver returns audio_entry when present, falls back when absent or missing
        resolved_a = stacks._resolve_audio_base_entry(self.folder, tl, manifest, 0, base_pair=(self.folder, base_entry))
        self.assertIsNotNone(resolved_a)
        self.assertEqual(resolved_a[1]["created"], audio_created)

        doc_missing = copy.deepcopy(doc)
        doc_missing["boxes"][0]["audio_source_take"] = "2026-12-01T99:99:99"
        tl_missing = rules.parse(json.dumps(doc_missing))
        resolved_missing = stacks._resolve_audio_base_entry(
            self.folder, tl_missing, manifest, 0, base_pair=(self.folder, base_entry)
        )
        self.assertEqual(resolved_missing[1]["created"], base_created)

        # Requirement 2: _needs_compositing returns True for standalone audio_source_take
        self.assertTrue(stacks.has_clip_edits(tl, 0))
        self.assertTrue(stacks._needs_compositing(tl, 0, False, []))

        # Stack compositing produces a composited stack@ MP4 with overridden audio (0.25, not 0.85)
        stack_entry = stacks.ensure_clip_stack(self.folder, tl, manifest, 0)
        self.assertIsNotNone(stack_entry)
        self.assertEqual(stack_entry.get("stack"), "a")
        wave = store.load_waveform(self.folder, stack_entry)
        self.assertIsNotNone(wave)
        self.assertAlmostEqual(float(wave.mean()), 0.25, places=3)

    def test_tail_carry_digest_audio_source_take(self):
        base_created = "2026-12-01T11:00:01"
        audio_a = "2026-12-01T11:00:02"
        audio_b = "2026-12-01T11:00:03"
        frames = 56
        base_entry = _write_segment(
            self.folder, "seg_0001", coded(frames, 0, SIZE), 0.5,
            created=base_created, index=1, box_id="a", context_frames=0,
        )
        manifest = {"version": 1, "name": "seq", "segments": [base_entry], "patches": [], "takes": []}

        doc_plain = document([box("a", frames, "Plain.", cut=True, exact=True)], requires=[patches.FEATURE])
        tl_plain = rules.parse(json.dumps(doc_plain))
        d_plain = timeline_node._tail_carry_digest(self.folder, tl_plain, 0, base_entry, manifest, 39, carried_audio=True)
        d_default = timeline_node._default_tail_digest(base_entry, 39)
        self.assertEqual(d_plain, d_default)

        doc_a = document(
            [box("a", frames, "With audio A.", cut=True, exact=True, audio_source_take=audio_a)],
            requires=[patches.FEATURE],
        )
        tl_a = rules.parse(json.dumps(doc_a))
        d_a_carried = timeline_node._tail_carry_digest(self.folder, tl_a, 0, base_entry, manifest, 39, carried_audio=True)
        d_a_no_audio = timeline_node._tail_carry_digest(self.folder, tl_a, 0, base_entry, manifest, 39, carried_audio=False)
        self.assertNotEqual(d_a_carried, d_plain)
        self.assertEqual(d_a_no_audio, d_plain)

        doc_b = document(
            [box("a", frames, "With audio B.", cut=True, exact=True, audio_source_take=audio_b)],
            requires=[patches.FEATURE],
        )
        tl_b = rules.parse(json.dumps(doc_b))
        d_b_carried = timeline_node._tail_carry_digest(self.folder, tl_b, 0, base_entry, manifest, 39, carried_audio=True)
        self.assertNotEqual(d_b_carried, d_a_carried)
        self.assertNotEqual(d_b_carried, d_plain)

    def test_resolve_tail_carry_fast_paths_and_fallback(self):
        # Video source_take has context_frames=0, played=56; audio_source_take has context_frames=39, played=56 (total=95)
        video_created = "2026-12-01T12:00:01"
        audio_created = "2026-12-01T12:00:02"
        patch_created = "2026-12-01T12:00:03"
        imp_audio_created = "2026-12-01T12:00:04"
        played = 56
        audio_total = 95  # 39 ctx + 56 played

        video_entry = _write_segment(
            self.folder, "seg_v", coded(played, 1, SIZE), 0.90,
            created=video_created, index=1, box_id="a", context_frames=0, video_fill=0.7,
        )
        ramped_audio = _make_ramped_audio_latent(audio_total, offset=10.0)
        audio_entry = _write_segment(
            self.folder, "seg_a", coded(played, 0, SIZE), 0.25,
            created=audio_created, index=2, box_id="orig", context_frames=39, played=played,
            video_fill=0.2, audio_latent=ramped_audio, carried_audio=True,
        )
        patch_entry = _write_segment(
            self.folder, "patch@p1", coded(played, 2, SIZE), 0.80,
            created=patch_created, index=1, box_id="a", patch_id="p1", base_take=video_created,
            context_frames=0, video_fill=0.45, extra={"patch": "p1", "played": played, "latent_is_full_clip": True},
        )
        imp_audio_entry = _write_imported_segment(
            self.folder, "imp_a", coded(played, 0, SIZE), 0.42,
            created=imp_audio_created, index=3, box_id="imp",
        )
        manifest = {
            "version": 1,
            "name": "seq",
            "segments": [video_entry, audio_entry, imp_audio_entry],
            "patches": [patch_entry],
            "takes": [],
        }
        store.write_manifest(self.folder, manifest)

        # 1. Fast Path 1: untrimmed promoted clip, zero VAE & zero Audio VAE
        doc_fp1 = document(
            [box("a", played, "Promoted.", cut=True, exact=True, source_take=video_created, audio_source_take=audio_created)],
            requires=[patches.FEATURE],
        )
        tl_fp1 = rules.parse(json.dumps(doc_fp1))
        tv, ta, _ = timeline_node._resolve_tail_carry(
            self.folder, tl_fp1, 0, None, 39, True, vae=None, audio_vae=None
        )
        expected_fp1 = timeline_node._slice_audio_ticks(ramped_audio, 39 + (56 - 39), 39)
        self.assertTrue(torch.allclose(tv, torch.full_like(tv, 0.7)))
        self.assertTrue(torch.allclose(ta, expected_fp1))

        # 2. Fast Path 2: trimmed clip (trim_out=39, context=22), zero VAE & zero Audio VAE
        doc_fp2 = document(
            [box("a", played, "Trimmed.", cut=True, exact=True, trim_out=39, source_take=video_created, audio_source_take=audio_created)],
            requires=[patches.FEATURE],
        )
        tl_fp2 = rules.parse(json.dumps(doc_fp2))
        tv2, ta2, _ = timeline_node._resolve_tail_carry(
            self.folder, tl_fp2, 0, None, 22, True, vae=None, audio_vae=None
        )
        expected_fp2 = timeline_node._slice_audio_ticks(ramped_audio, 39 + (39 - 22), 22)
        self.assertTrue(torch.allclose(ta2, expected_fp2))

        # 3. Fast Path 3: single unfaded AI patch with keep_original + audio_source_take, zero VAE
        doc_fp3 = document(
            [
                box(
                    "a", played, "Patched.", cut=True, exact=True,
                    source_take=video_created, audio_source_take=audio_created,
                    patches=[{"id": "p1", "kind": "ai_chunk", "in_frame": 0, "out_frame": played, "audio_mode": "keep_original"}],
                )
            ],
            requires=[patches.FEATURE],
        )
        tl_fp3 = rules.parse(json.dumps(doc_fp3))
        tv3, ta3, _ = timeline_node._resolve_tail_carry(
            self.folder, tl_fp3, 0, None, 39, True, vae=None, audio_vae=None
        )
        self.assertTrue(torch.allclose(tv3, torch.full_like(tv3, 0.45)))
        self.assertTrue(torch.allclose(ta3, expected_fp1))

        # 4. General Path 4 (faded patch -> needs Video VAE, but audio_mode=keep_original -> ZERO Audio VAE!)
        doc_gp4 = document(
            [
                box(
                    "a", played, "Faded.", cut=True, exact=True,
                    source_take=video_created, audio_source_take=audio_created,
                    patches=[{"id": "p1", "kind": "ai_chunk", "in_frame": 15, "out_frame": played, "fade_in": 4, "audio_mode": "keep_original"}],
                )
            ],
            requires=[patches.FEATURE],
        )
        tl_gp4 = rules.parse(json.dumps(doc_gp4))
        fake_vae = _FakeVideoVAE()
        tv4, ta4, _ = timeline_node._resolve_tail_carry(
            self.folder, tl_gp4, 0, None, 39, True, vae=fake_vae, audio_vae=None
        )
        self.assertGreater(fake_vae.encode_calls, 0)
        self.assertTrue(torch.allclose(ta4, expected_fp1))

        # 5. Fallback to stack@ + audio_vae when audio_source_take is imported (lacks .safetensors latents)
        doc_imp = document(
            [box("a", played, "Imported audio.", cut=True, exact=True, source_take=video_created, audio_source_take=imp_audio_created)],
            requires=[patches.FEATURE],
        )
        tl_imp = rules.parse(json.dumps(doc_imp))
        fake_vae2 = _FakeVideoVAE()
        fake_avae = _FakeAudioVAE()
        _, ta_imp, _ = timeline_node._resolve_tail_carry(
            self.folder, tl_imp, 0, None, 39, True, vae=fake_vae2, audio_vae=fake_avae
        )
        self.assertEqual(fake_avae.encode_calls, 1)
        self.assertAlmostEqual(float(ta_imp.mean()), 0.42, places=2)

        # 6. Missing archived audio_source_take falls back cleanly to base_entry (0.90) without crashing
        doc_miss = document(
            [box("a", played, "Missing audio.", cut=True, exact=True, source_take=video_created, audio_source_take="2026-12-01T99:99:99")],
            requires=[patches.FEATURE],
        )
        tl_miss = rules.parse(json.dumps(doc_miss))
        _, ta_miss, _ = timeline_node._resolve_tail_carry(
            self.folder, tl_miss, 0, None, 39, True, vae=None, audio_vae=None
        )
        self.assertAlmostEqual(float(ta_miss.mean()), 0.90, places=3)

    def test_resolve_bridge_edge_fast_paths_and_fallback(self):
        video_created = "2026-12-01T13:00:01"
        audio_created = "2026-12-01T13:00:02"
        patch_created = "2026-12-01T13:00:03"
        imp_audio_created = "2026-12-01T13:00:04"
        played = 56
        audio_total = 95

        video_entry = _write_segment(
            self.folder, "seg_v", coded(played, 1, SIZE), 0.90,
            created=video_created, index=1, box_id="a", context_frames=0, video_fill=0.7,
        )
        ramped_audio = _make_ramped_audio_latent(audio_total, offset=20.0)
        audio_entry = _write_segment(
            self.folder, "seg_a", coded(played, 0, SIZE), 0.25,
            created=audio_created, index=2, box_id="orig", context_frames=39, played=played,
            video_fill=0.2, audio_latent=ramped_audio, carried_audio=True,
        )
        patch_entry = _write_segment(
            self.folder, "patch@p1", coded(played, 2, SIZE), 0.80,
            created=patch_created, index=1, box_id="a", patch_id="p1", base_take=video_created,
            context_frames=0, video_fill=0.45, extra={"patch": "p1", "played": played, "latent_is_full_clip": True},
        )
        imp_audio_entry = _write_imported_segment(
            self.folder, "imp_a", coded(played, 0, SIZE), 0.37,
            created=imp_audio_created, index=3, box_id="imp",
        )
        manifest = {
            "version": 1,
            "name": "seq",
            "segments": [video_entry, audio_entry, imp_audio_entry],
            "patches": [patch_entry],
            "takes": [],
        }
        store.write_manifest(self.folder, manifest)

        doc_fp1 = document(
            [box("a", played, "Promoted.", cut=True, exact=True, source_take=video_created, audio_source_take=audio_created)],
            requires=[patches.FEATURE],
        )
        tl_fp1 = rules.parse(json.dumps(doc_fp1))

        # Fast Path 1 "before" (edge_frames=22 -> clip [34, 56), audio [39+34, 39+56))
        ev_b, ea_b, _ = timeline_node._resolve_bridge_edge(
            self.folder, tl_fp1, manifest, 0, 22, "before", SIZE, SIZE, True, vae=None, audio_vae=None
        )
        self.assertTrue(torch.allclose(ev_b, torch.full_like(ev_b, 0.7)))
        self.assertTrue(torch.allclose(ea_b, timeline_node._slice_audio_ticks(ramped_audio, 39 + 34, 22)))

        # Fast Path 1 "after" (edge_frames=22 -> clip [0, 22), audio [39+0, 39+22))
        ev_a, ea_a, _ = timeline_node._resolve_bridge_edge(
            self.folder, tl_fp1, manifest, 0, 22, "after", SIZE, SIZE, True, vae=None, audio_vae=None
        )
        self.assertTrue(torch.allclose(ea_a, timeline_node._slice_audio_ticks(ramped_audio, 39 + 0, 22)))

        # Fast Path 2 (single unfaded patch with keep_original + audio_source_take)
        doc_fp2 = document(
            [
                box(
                    "a", played, "Patched.", cut=True, exact=True,
                    source_take=video_created, audio_source_take=audio_created,
                    patches=[{"id": "p1", "kind": "ai_chunk", "in_frame": 0, "out_frame": played, "audio_mode": "keep_original"}],
                )
            ],
            requires=[patches.FEATURE],
        )
        tl_fp2 = rules.parse(json.dumps(doc_fp2))
        ev_p, ea_p, _ = timeline_node._resolve_bridge_edge(
            self.folder, tl_fp2, manifest, 0, 22, "after", SIZE, SIZE, True, vae=None, audio_vae=None
        )
        self.assertTrue(torch.allclose(ev_p, torch.full_like(ev_p, 0.45)))
        self.assertTrue(torch.allclose(ea_p, timeline_node._slice_audio_ticks(ramped_audio, 39, 22)))

        # General Path 3 (faded patch -> needs Video VAE, not audio_changed -> ZERO Audio VAE)
        doc_gp3 = document(
            [
                box(
                    "a", played, "Faded.", cut=True, exact=True,
                    source_take=video_created, audio_source_take=audio_created,
                    patches=[{"id": "p1", "kind": "ai_chunk", "in_frame": 0, "out_frame": played, "fade_in": 4, "audio_mode": "keep_original"}],
                )
            ],
            requires=[patches.FEATURE],
        )
        tl_gp3 = rules.parse(json.dumps(doc_gp3))
        fake_vae = _FakeVideoVAE()
        _, ea_gp3, _ = timeline_node._resolve_bridge_edge(
            self.folder, tl_gp3, manifest, 0, 22, "after", SIZE, SIZE, True, vae=fake_vae, audio_vae=None
        )
        self.assertGreater(fake_vae.encode_calls, 0)
        self.assertTrue(torch.allclose(ea_gp3, timeline_node._slice_audio_ticks(ramped_audio, 39, 22)))

        # Fallback to audio_vae when audio_source_take is imported
        doc_imp = document(
            [box("a", played, "Imp.", cut=True, exact=True, source_take=video_created, audio_source_take=imp_audio_created)],
            requires=[patches.FEATURE],
        )
        tl_imp = rules.parse(json.dumps(doc_imp))
        fake_vae2 = _FakeVideoVAE()
        fake_avae = _FakeAudioVAE()
        _, ea_imp, _ = timeline_node._resolve_bridge_edge(
            self.folder, tl_imp, manifest, 0, 22, "before", SIZE, SIZE, True, vae=fake_vae2, audio_vae=fake_avae
        )
        self.assertEqual(fake_avae.encode_calls, 1)
        self.assertAlmostEqual(float(ea_imp.mean()), 0.37, places=2)

    def test_check_flatten_eligibility_audio_source_take(self):
        played_ctx0 = 56  # 0 + 56 = 56 (3*17 + 5)
        played_ctx39 = 51  # 39 + 51 = 90 (5*17 + 5)
        v_ctx0 = _write_segment(
            self.folder, "v_ctx0", coded(played_ctx0, 0, SIZE), 0.8,
            created="2026-12-01T14:00:01", index=1, box_id="a", context_frames=0,
        )
        v_ctx39 = _write_segment(
            self.folder, "v_ctx39", coded(played_ctx39, 1, SIZE), 0.8,
            created="2026-12-01T14:00:02", index=2, box_id="b", context_frames=39, played=played_ctx39,
        )
        a_ctx39 = _write_segment(
            self.folder, "a_ctx39", coded(played_ctx0, 0, SIZE), 0.25,
            created="2026-12-01T14:00:03", index=3, box_id="c", context_frames=39, played=played_ctx0,
        )
        a_ctx0 = _write_segment(
            self.folder, "a_ctx0", coded(played_ctx0, 0, SIZE), 0.25,
            created="2026-12-01T14:00:04", index=4, box_id="d", context_frames=0, played=played_ctx0,
        )
        a_short = _write_segment(
            self.folder, "a_short", coded(22, 0, SIZE), 0.25,
            created="2026-12-01T14:00:05", index=5, box_id="e", context_frames=0, played=22,
        )
        a_imp = _write_imported_segment(
            self.folder, "a_imp", coded(played_ctx0, 0, SIZE), 0.25,
            created="2026-12-01T14:00:06", index=6, box_id="f",
        )
        manifest = {
            "version": 1,
            "name": "seq",
            "segments": [v_ctx0, v_ctx39, a_ctx39, a_ctx0, a_short, a_imp],
            "patches": [],
            "takes": [],
        }

        # 1. Valid: v_ctx0 + a_ctx39 (audio has extra ctx, covers [0..56)) -> instant
        tl_ok = rules.parse(json.dumps(document(
            [box("a", played_ctx0, "OK.", cut=True, exact=True, source_take=v_ctx0["created"], audio_source_take=a_ctx39["created"])],
            requires=[patches.FEATURE],
        )))
        e_ok = patches.check_flatten_eligibility(tl_ok, 0, self.folder, manifest)
        self.assertEqual(e_ok.mode, "instant")

        # 2. Valid: v_ctx39 + a_ctx0 with trim_in=12 (clip_start_l=39+12=51 on grid, span=39, audio covers [12..51)) -> instant
        tl_trim_ok = rules.parse(json.dumps(document(
            [box("b", played_ctx39, "Trim OK.", cut=True, exact=True, trim_in=12, source_take=v_ctx39["created"], audio_source_take=a_ctx0["created"])],
            requires=[patches.FEATURE],
        )))
        e_trim_ok = patches.check_flatten_eligibility(tl_trim_ok, 0, self.folder, manifest)
        self.assertEqual(e_trim_ok.mode, "instant")

        # 3. GPU: v_ctx39 + a_ctx0 untrimmed (needs out_ctx=39 prefix, but a_ctx0 has context_frames=0)
        tl_no_ctx = rules.parse(json.dumps(document(
            [box("b", played_ctx39, "No ctx.", cut=True, exact=True, source_take=v_ctx39["created"], audio_source_take=a_ctx0["created"])],
            requires=[patches.FEATURE],
        )))
        e_no_ctx = patches.check_flatten_eligibility(tl_no_ctx, 0, self.folder, manifest)
        self.assertEqual(e_no_ctx.mode, "gpu")
        self.assertTrue(e_no_ctx.needs_audio_vae)

        # 4. GPU: a_short too short to cover 56 frames
        tl_short = rules.parse(json.dumps(document(
            [box("a", played_ctx0, "Short.", cut=True, exact=True, source_take=v_ctx0["created"], audio_source_take=a_short["created"])],
            requires=[patches.FEATURE],
        )))
        e_short = patches.check_flatten_eligibility(tl_short, 0, self.folder, manifest)
        self.assertEqual(e_short.mode, "gpu")
        self.assertTrue(e_short.needs_audio_vae)

        # 5. GPU: a_imp imported (no native .safetensors latents)
        tl_imp = rules.parse(json.dumps(document(
            [box("a", played_ctx0, "Imp.", cut=True, exact=True, source_take=v_ctx0["created"], audio_source_take=a_imp["created"])],
            requires=[patches.FEATURE],
        )))
        e_imp = patches.check_flatten_eligibility(tl_imp, 0, self.folder, manifest)
        self.assertEqual(e_imp.mode, "gpu")
        self.assertTrue(e_imp.needs_audio_vae)

    def test_flatten_instant_cpu_audio_source_take_untrimmed_and_trimmed(self):
        played = 51
        ctx = 39
        total = ctx + played  # 90 = 5*17 + 5
        v_created = "2026-12-01T15:00:01"
        a_created = "2026-12-01T15:00:02"

        # Video source_take has video_fill=0.75, audio=0.90, carried_audio=False
        v_entry = _write_segment(
            self.folder, "seg_0001", coded(played, 2, SIZE), 0.90,
            created=v_created, index=1, box_id="a", context_frames=ctx, played=played,
            video_fill=0.75, carried_audio=False,
        )
        # Audio source_take has distinct prefix waveform (0.15) and played waveform (0.35), ramped audio latents, carried_audio=True
        ctx_s = timing.sample_at_frame(ctx, RATE)
        play_s = timing.sample_at_frame(played, RATE)
        a_wave = torch.cat([
            torch.full((2, ctx_s), 0.15, dtype=torch.float32),
            torch.full((2, play_s), 0.35, dtype=torch.float32),
        ], dim=1)
        a_ramped = _make_ramped_audio_latent(total, offset=5.0)
        a_entry = _write_segment(
            self.folder, "seg_orig_audio", coded(played, 0, SIZE), 0.35,
            created=a_created, index=99, box_id="orig", context_frames=ctx, played=played,
            video_fill=0.1, audio_latent=a_ramped, waveform=a_wave, carried_audio=True,
            extra={"audio_pin": {"source": "orig_pin"}},
        )
        manifest = {"version": 1, "name": "seq", "segments": [v_entry, a_entry], "patches": [], "takes": []}
        store.write_manifest(self.folder, manifest)

        doc = document(
            [box("a", played, "Flatten promoted.", cut=False, exact=True, source_take=v_created, audio_source_take=a_created)],
            requires=[patches.FEATURE],
        )
        tl = rules.parse(json.dumps(doc))
        res = flatten_mod.flatten_instant_cpu(self.folder, tl, manifest, 0)
        self.assertTrue(res["ok"])
        self.assertEqual(res["mode"], "instant")
        self.assertIsNone(tl.audio_source_take[0])
        self.assertIsNone(tl.source_take[0])

        flat_entry = res["entry"]
        self.assertTrue(flat_entry["carried_audio"])
        self.assertEqual(flat_entry.get("audio_pin"), {"source": "orig_pin"})

        flat_v, flat_a = store.load_segment_latents(self.folder, flat_entry)
        self.assertTrue(torch.allclose(flat_v, torch.full_like(flat_v, 0.75)))
        self.assertTrue(torch.allclose(flat_a, a_ramped))

        flat_wave = store.load_waveform(self.folder, flat_entry)
        self.assertIsNotNone(flat_wave)
        self.assertAlmostEqual(float(flat_wave[:, :ctx_s].mean()), 0.15, places=3)
        self.assertAlmostEqual(float(flat_wave[:, ctx_s:].mean()), 0.35, places=3)

        # Trimmed case: base_ctx=39, audio_ctx=0, trim_in=12 -> clip_start_l=51, span=39, out_ctx=0
        a0_created = "2026-12-01T15:00:03"
        a0_ramped = _make_ramped_audio_latent(56, offset=30.0)
        a0_entry = _write_segment(
            self.folder, "seg_a0", coded(56, 0, SIZE), 0.22,
            created=a0_created, index=98, box_id="orig0", context_frames=0, played=56,
            video_fill=0.1, audio_latent=a0_ramped,
        )
        manifest2 = store.load_manifest(self.folder)
        manifest2["segments"].append(a0_entry)
        store.write_manifest(self.folder, manifest2)

        doc_trim = document(
            [box("a", played, "Trim flatten.", cut=True, exact=True, trim_in=12, source_take=flat_entry["created"], audio_source_take=a0_created)],
            requires=[patches.FEATURE],
        )
        tl_trim = rules.parse(json.dumps(doc_trim))
        res_trim = flatten_mod.flatten_instant_cpu(self.folder, tl_trim, manifest2, 0)
        self.assertTrue(res_trim["ok"])
        self.assertIsNone(tl_trim.audio_source_take[0])
        _, flat_trim_a = store.load_segment_latents(self.folder, res_trim["entry"])
        expected_trim_a = timeline_node._slice_audio_ticks(a0_ramped, 12, 39)
        self.assertTrue(torch.allclose(flat_trim_a, expected_trim_a))
        flat_trim_wave = store.load_waveform(self.folder, res_trim["entry"])
        self.assertAlmostEqual(float(flat_trim_wave.mean()), 0.22, places=3)

        # Standalone audio_source_take (no source_take, no patches, no trims)
        a_only_created = "2026-12-01T15:00:04"
        a_only_ramped = _make_ramped_audio_latent(39, offset=40.0)
        a_only_entry = _write_segment(
            self.folder, "seg_a_only", coded(39, 0, SIZE), 0.44,
            created=a_only_created, index=97, box_id="orig_only", context_frames=0, played=39,
            video_fill=0.1, audio_latent=a_only_ramped,
        )
        manifest3 = store.load_manifest(self.folder)
        manifest3["segments"].append(a_only_entry)
        store.write_manifest(self.folder, manifest3)

        doc_only = document(
            [box("a", 39, "Standalone flatten.", cut=True, exact=True, audio_source_take=a_only_created)],
            requires=[patches.FEATURE],
        )
        tl_only = rules.parse(json.dumps(doc_only))
        res_only = flatten_mod.flatten_instant_cpu(self.folder, tl_only, manifest3, 0)
        self.assertTrue(res_only["ok"])
        self.assertIsNone(tl_only.audio_source_take[0])
        _, flat_only_a = store.load_segment_latents(self.folder, res_only["entry"])
        self.assertTrue(torch.allclose(flat_only_a, a_only_ramped))
        flat_only_wave = store.load_waveform(self.folder, res_only["entry"])
        self.assertAlmostEqual(float(flat_only_wave.mean()), 0.44, places=3)

    def test_render_audio_patch_resolves_audio_source_take(self):
        played = 56
        audio_ctx = 39
        audio_total = audio_ctx + played  # 95 frames
        v_created = "2026-12-01T16:00:01"
        a_created = "2026-12-01T16:00:02"
        imp_created = "2026-12-01T16:00:03"
        v_ctx39_created = "2026-12-01T16:00:04"
        a_ctx0_created = "2026-12-01T16:00:05"

        base_audio = _make_ramped_audio_latent(played, offset=1.0)
        v_entry = _write_segment(
            self.folder, "seg_0001", coded(played, 0, SIZE), 0.90,
            created=v_created, index=1, box_id="a", context_frames=0,
            audio_latent=base_audio,
        )
        override_audio = _make_ramped_audio_latent(audio_total, offset=10.0)
        a_entry = _write_segment(
            self.folder, "seg_a_ctx39", coded(played, 1, SIZE), 0.25,
            created=a_created, index=2, box_id="orig", context_frames=audio_ctx, played=played,
            audio_latent=override_audio, carried_audio=True,
        )
        imp_entry = _write_imported_segment(
            self.folder, "imp_a", coded(played, 0, SIZE), 0.42,
            created=imp_created, index=3, box_id="imp",
        )
        # Reverse context_frames case: base_ctx=39, played=51 (total 90); audio_ctx=0, played=51
        v39_entry = _write_segment(
            self.folder, "seg_v_ctx39", coded(51, 0, SIZE), 0.88,
            created=v_ctx39_created, index=4, box_id="b", context_frames=39, played=51,
            audio_latent=_make_ramped_audio_latent(90, offset=2.0),
        )
        a0_audio = _make_ramped_audio_latent(51, offset=25.0)
        a0_entry = _write_segment(
            self.folder, "seg_a_ctx0", coded(51, 1, SIZE), 0.30,
            created=a_ctx0_created, index=5, box_id="orig0", context_frames=0, played=51,
            audio_latent=a0_audio,
        )
        manifest = {
            "version": 1,
            "name": "seq",
            "segments": [v_entry, a_entry, imp_entry, v39_entry, a0_entry],
            "patches": [],
            "takes": [],
        }
        store.write_manifest(self.folder, manifest)

        patch_spec = {
            "id": "ap1",
            "kind": "audio_patch",
            "in_frame": 10,
            "out_frame": 25,
            "audio_mode": "ai_audio_only",
            "prompt": "Raindrops tapping on a tin roof.",
            "seed": 123,
        }
        known = {"width": SIZE, "height": SIZE, "context_frames": 22, "carry_audio": True}
        fake_core = FakeCoreNodes()
        fake_vae = _FakeVideoVAE()
        clip = RecordingClip()

        def _run(box_spec, box_idx=0, audio_vae=None):
            doc = document([box_spec], requires=[patches.FEATURE])
            tl = rules.parse(json.dumps(doc))
            with mock.patch.object(conditioning, "_core", return_value=fake_core):
                return timeline_node.H3C_Timeline._render_audio_patch(
                    box_idx,
                    patch_spec,
                    tl,
                    name="seq",
                    folder=self.folder,
                    manifest=manifest,
                    by_index={e["index"]: e for e in manifest["segments"] if "index" in e},
                    is_done=lambda i, e: True,
                    known=known,
                    ref_image_size=SIZE,
                    complete=True,
                    media=lambda p, idx: ({}, {}),
                    clip=clip,
                    vae=fake_vae,
                    audio_vae=audio_vae,
                    negative=[],
                    defer_full_video=True,
                )

        # 1. Native audio_source_take (base_ctx=0, audio_ctx=39): zero audio_vae, exact clip-local ticks
        fake_avae = _FakeAudioVAE()
        out = _run(
            box("a", played, "Clip A.", cut=True, exact=True, source_take=v_created, audio_source_take=a_created, patches=[patch_spec]),
            audio_vae=fake_avae,
        )
        latent = out.args[2]
        _, sa = latent["samples"].tensors
        vm, am = latent["noise_mask"].tensors
        self.assertEqual(fake_avae.encode_calls, 0)
        expected_audio = timeline_node._slice_audio_ticks(override_audio, audio_ctx, played)
        in_tick = int(out.args[3].timeline["in_tick"])
        out_tick = int(out.args[3].timeline["out_tick"])
        self.assertTrue(torch.allclose(sa[..., :in_tick], expected_audio[..., :in_tick]))
        self.assertTrue(torch.allclose(sa[..., out_tick:], expected_audio[..., out_tick:]))
        # Binary 0.0 / 1.0 temporal masks preserved
        self.assertEqual(float(vm.abs().max()), 0.0)
        self.assertEqual((float(am[..., :in_tick].abs().max()), float(am[..., out_tick:].abs().max())), (0.0, 0.0))
        self.assertEqual((float(am[..., in_tick:out_tick].min()), float(am[..., in_tick:out_tick].max())), (1.0, 1.0))

        # 2. Reverse context_frames (base_ctx=39, audio_ctx=0): zero audio_vae, clip-local [0..51) aligned at tick 65
        fake_avae2 = _FakeAudioVAE()
        out_rev = _run(
            box("b", 51, "Clip B.", cut=False, exact=True, source_take=v_ctx39_created, audio_source_take=a_ctx0_created, patches=[patch_spec]),
            audio_vae=fake_avae2,
        )
        _, sa_rev = out_rev.args[2]["samples"].tensors
        self.assertEqual(fake_avae2.encode_calls, 0)
        ctx_ticks = timing.ticks_for_frames(39)
        in_tick_rev = int(out_rev.args[3].timeline["in_tick"])
        out_tick_rev = int(out_rev.args[3].timeline["out_tick"])
        self.assertTrue(torch.allclose(sa_rev[..., ctx_ticks:in_tick_rev], a0_audio[..., :in_tick_rev - ctx_ticks]))
        self.assertTrue(torch.allclose(sa_rev[..., out_tick_rev:], a0_audio[..., out_tick_rev - ctx_ticks:]))

        # 3. Imported audio_source_take: encodes via audio_vae
        fake_avae3 = _FakeAudioVAE()
        out_imp = _run(
            box("a", played, "Clip A imp.", cut=True, exact=True, source_take=v_created, audio_source_take=imp_created, patches=[patch_spec]),
            audio_vae=fake_avae3,
        )
        _, sa_imp = out_imp.args[2]["samples"].tensors
        self.assertEqual(fake_avae3.encode_calls, 1)
        self.assertAlmostEqual(float(sa_imp[..., :in_tick].mean()), 0.42, places=2)
        self.assertAlmostEqual(float(sa_imp[..., out_tick:].mean()), 0.42, places=2)

        # 4. Missing archived audio_source_take falls back cleanly to base_entry
        fake_avae4 = _FakeAudioVAE()
        out_miss = _run(
            box("a", played, "Clip A miss.", cut=True, exact=True, source_take=v_created, audio_source_take="2026-12-01T99:99:99", patches=[patch_spec]),
            audio_vae=fake_avae4,
        )
        _, sa_miss = out_miss.args[2]["samples"].tensors
        self.assertEqual(fake_avae4.encode_calls, 0)
        self.assertTrue(torch.allclose(sa_miss[..., :in_tick], base_audio[..., :in_tick]))
        self.assertTrue(torch.allclose(sa_miss[..., out_tick:], base_audio[..., out_tick:]))

    def test_render_ai_chunk_and_keyframe_chunk_patch_resolve_audio_source_take(self):
        played = 90  # 5*17 + 5 -> allows both prefix pin and suffix pin around [30, 50)
        audio_ctx = 39
        audio_total = audio_ctx + played  # 129 frames
        v_created = "2026-12-01T17:00:01"
        a_created = "2026-12-01T17:00:02"
        imp_created = "2026-12-01T17:00:03"

        base_audio = _make_ramped_audio_latent(played, offset=1.0)
        v_entry = _write_segment(
            self.folder, "seg_0001", coded(played, 0, SIZE), 0.90,
            created=v_created, index=1, box_id="a", context_frames=0,
            audio_latent=base_audio,
        )
        override_audio = _make_ramped_audio_latent(audio_total, offset=15.0)
        a_entry = _write_segment(
            self.folder, "seg_a_ctx39", coded(played, 1, SIZE), 0.25,
            created=a_created, index=2, box_id="orig", context_frames=audio_ctx, played=played,
            audio_latent=override_audio, carried_audio=True,
        )
        imp_entry = _write_imported_segment(
            self.folder, "imp_a", coded(played, 0, SIZE), 0.37,
            created=imp_created, index=3, box_id="imp",
        )
        manifest = {
            "version": 1,
            "name": "seq",
            "segments": [v_entry, a_entry, imp_entry],
            "patches": [],
            "takes": [],
        }
        store.write_manifest(self.folder, manifest)

        chunk_patch = {
            "id": "cp1",
            "kind": "ai_chunk",
            "in_frame": 30,
            "out_frame": 50,
            "exit_mode": "keep_ending",
            "audio_mode": "regenerate",
            "ref_mode": "no_video_ref",
            "prompt": "A bright lantern swings gently.",
            "seed": 321,
        }
        kf_patch = {
            "id": "kf1",
            "kind": "keyframe_chunk",
            "in_frame": 30,
            "out_frame": 50,
            "exit_mode": "keep_ending",
            "audio_mode": "regenerate",
            "ref_mode": "no_video_ref",
            "prompt": "A bright lantern swings gently.",
            "keyframe_guides": [{"frame": 40, "image": {"filename": "guide_40.png", "subfolder": "h3_previews", "type": "input"}}],
            "seed": 322,
        }
        fake_core = FakeCoreNodes()
        fake_vae = _FakeVideoVAE()
        clip = RecordingClip()

        def _run_chunk(patch_dict, audio_source_take, *, carry_audio=True, audio_vae=None, keyframe=False):
            known = {"width": SIZE, "height": SIZE, "context_frames": 22, "carry_audio": carry_audio}
            doc = document(
                [box("a", played, "Clip A.", cut=True, exact=True, source_take=v_created, audio_source_take=audio_source_take, patches=[patch_dict])],
                requires=[patches.FEATURE],
            )
            tl = rules.parse(json.dumps(doc))
            fn = timeline_node.H3C_Timeline._render_keyframe_chunk_patch if keyframe else timeline_node.H3C_Timeline._render_ai_chunk_patch
            with mock.patch.object(conditioning, "_core", return_value=fake_core), \
                    mock.patch("h3_continuity.shot_preview.load_patch_guide_image", return_value=torch.full((1, SIZE, SIZE, 3), 0.5)):
                return fn(
                    0,
                    patch_dict,
                    tl,
                    name="seq",
                    folder=self.folder,
                    manifest=manifest,
                    by_index={e["index"]: e for e in manifest["segments"] if "index" in e},
                    is_done=lambda i, e: True,
                    known=known,
                    ref_image_size=SIZE,
                    complete=True,
                    media=lambda p, idx: ({}, {}),
                    clip=clip,
                    vae=fake_vae,
                    audio_vae=audio_vae,
                    negative=[],
                    defer_full_video=True,
                )

        # 1. Native audio_source_take (base_ctx=0, audio_ctx=39): prefix_a & suffix_a from override_audio, zero audio_vae
        fake_avae = _FakeAudioVAE()
        out = _run_chunk(chunk_patch, a_created, carry_audio=True, audio_vae=fake_avae)
        latent, segment = out.args[2], out.args[3]
        pw = segment.patch_meta["patch_window"]
        self.assertTrue(pw["has_prefix_pin"])
        self.assertTrue(pw["has_suffix_pin"])
        self.assertEqual(fake_avae.encode_calls, 0)
        prefix_frames = pw["edit_start_l"] - pw["output_start_l"]
        suffix_frames = pw["output_end_l"] - pw["edit_end_l"]
        expected_prefix = timeline_node._slice_audio_ticks(override_audio, audio_ctx + pw["output_start_l"], prefix_frames)
        expected_suffix = timeline_node._slice_audio_ticks(override_audio, audio_ctx + pw["edit_end_l"], suffix_frames)
        self.assertTrue(torch.allclose(segment.carried_audio, expected_prefix))
        self.assertTrue(torch.allclose(segment.ending_audio, expected_suffix))
        _, sa = latent["samples"].tensors
        vm, am = latent["noise_mask"].tensors
        self.assertTrue(torch.allclose(sa[..., :expected_prefix.shape[-1]], expected_prefix))
        self.assertTrue(torch.allclose(sa[..., -expected_suffix.shape[-1]:], expected_suffix))
        # Binary 0.0 / 1.0 temporal masks preserved
        self.assertFalse(bool(((vm > 0.0) & (vm < 1.0)).any()))
        self.assertFalse(bool(((am > 0.0) & (am < 1.0)).any()))

        # 2. _render_keyframe_chunk_patch delegates to _render_ai_chunk_patch and inherits override audio
        fake_avae_kf = _FakeAudioVAE()
        out_kf = _run_chunk(kf_patch, a_created, carry_audio=True, audio_vae=fake_avae_kf, keyframe=True)
        seg_kf = out_kf.args[3]
        self.assertEqual(fake_avae_kf.encode_calls, 0)
        self.assertTrue(torch.allclose(seg_kf.carried_audio, expected_prefix))
        self.assertTrue(torch.allclose(seg_kf.ending_audio, expected_suffix))

        # 3. Imported audio_source_take: encodes prefix & suffix via audio_vae
        fake_avae_imp = _FakeAudioVAE()
        out_imp = _run_chunk(chunk_patch, imp_created, carry_audio=True, audio_vae=fake_avae_imp)
        seg_imp = out_imp.args[3]
        self.assertEqual(fake_avae_imp.encode_calls, 2)
        self.assertAlmostEqual(float(seg_imp.carried_audio.mean()), 0.37, places=2)
        self.assertAlmostEqual(float(seg_imp.ending_audio.mean()), 0.37, places=2)

        # 4. carry_audio=False skips audio override resolution entirely
        fake_avae_off = _FakeAudioVAE()
        out_off = _run_chunk(chunk_patch, imp_created, carry_audio=False, audio_vae=fake_avae_off)
        seg_off = out_off.args[3]
        self.assertEqual(fake_avae_off.encode_calls, 0)
        self.assertIsNone(seg_off.carried_audio)
        self.assertIsNone(seg_off.ending_audio)

        # 5. Missing archived audio_source_take falls back cleanly to base_entry
        out_miss = _run_chunk(chunk_patch, "2026-12-01T99:99:99", carry_audio=True, audio_vae=None)
        seg_miss = out_miss.args[3]
        expected_base_prefix = timeline_node._slice_audio_ticks(base_audio, pw["output_start_l"], prefix_frames)
        expected_base_suffix = timeline_node._slice_audio_ticks(base_audio, pw["edit_end_l"], suffix_frames)
        self.assertTrue(torch.allclose(seg_miss.carried_audio, expected_base_prefix))
        self.assertTrue(torch.allclose(seg_miss.ending_audio, expected_base_suffix))

    def test_bridge_edge_digest_invalidates_on_audio_source_take(self):
        frames = 56
        a_base_t = "2026-12-01T18:00:01"
        b_base_t = "2026-12-01T18:00:02"
        alt1_t = "2026-12-01T18:00:03"
        alt2_t = "2026-12-01T18:00:04"

        seg_a = _write_segment(
            self.folder, "seg_0001", coded(frames, 0, SIZE), 0.5,
            created=a_base_t, index=1, box_id="a", context_frames=0,
        )
        seg_b = _write_segment(
            self.folder, "seg_0002", coded(frames, 1, SIZE), 0.6,
            created=b_base_t, index=2, box_id="b", context_frames=0,
        )
        alt1 = _write_segment(
            self.folder, "seg_alt1", coded(frames, 2, SIZE), 0.2,
            created=alt1_t, index=3, box_id="alt1", context_frames=0,
        )
        alt2 = _write_segment(
            self.folder, "seg_alt2", coded(frames, 1, SIZE), 0.3,
            created=alt2_t, index=4, box_id="alt2", context_frames=0,
        )
        manifest = {"version": 1, "name": "seq", "segments": [seg_a, seg_b, alt1, alt2], "patches": [], "takes": []}

        def _tl(ast_a=None, ast_b=None):
            return rules.parse(json.dumps(document(
                [
                    box("a", frames, "Clip A.", cut=True, exact=True, audio_source_take=ast_a),
                    box("b", frames, "Clip B.", cut=True, exact=True, audio_source_take=ast_b),
                ],
                requires=[patches.FEATURE],
                bridges=[{"before": "b", "frames": 12, "prompt": "Bridge."}],
            )))

        # "before" side (clip a)
        tl_plain = _tl()
        d_before_plain = bridges.edge_digest(self.folder, tl_plain, 0, seg_a, "before", manifest)
        d_before_alt1 = bridges.edge_digest(self.folder, _tl(ast_a=alt1_t), 0, seg_a, "before", manifest)
        d_before_alt2 = bridges.edge_digest(self.folder, _tl(ast_a=alt2_t), 0, seg_a, "before", manifest)
        d_before_cleared = bridges.edge_digest(self.folder, _tl(ast_a=None), 0, seg_a, "before", manifest)
        self.assertNotEqual(d_before_alt1, d_before_plain)
        self.assertNotEqual(d_before_alt2, d_before_alt1)
        self.assertEqual(d_before_cleared, d_before_plain)

        # "after" side (clip b)
        d_after_plain = bridges.edge_digest(self.folder, tl_plain, 1, seg_b, "after", manifest)
        d_after_alt1 = bridges.edge_digest(self.folder, _tl(ast_b=alt1_t), 1, seg_b, "after", manifest)
        d_after_alt2 = bridges.edge_digest(self.folder, _tl(ast_b=alt2_t), 1, seg_b, "after", manifest)
        d_after_cleared = bridges.edge_digest(self.folder, _tl(ast_b=None), 1, seg_b, "after", manifest)
        self.assertNotEqual(d_after_alt1, d_after_plain)
        self.assertNotEqual(d_after_alt2, d_after_alt1)
        self.assertEqual(d_after_cleared, d_after_plain)

        # Updating resolved audio base file on disk invalidates edge_digest
        alt1_lat = os.path.join(self.folder, alt1["stem"] + ".safetensors")
        st = os.stat(alt1_lat)
        os.utime(alt1_lat, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000))
        d_before_alt1_touched = bridges.edge_digest(self.folder, _tl(ast_a=alt1_t), 0, seg_a, "before", manifest)
        self.assertNotEqual(d_before_alt1_touched, d_before_alt1)

    def test_resolve_patch_audio_window_partial_coverage_native_latents(self):
        # 1. Partial-origin native take with audio_origin > 0 and audio_ctx > 0 when clip_start_frame < audio_origin
        audio_ctx = 12
        audio_origin = 20
        audio_played = 44  # total 56 frames in safetensors
        ramped_origin = _make_ramped_audio_latent(audio_ctx + audio_played, offset=7.0)
        origin_entry = _write_segment(
            self.folder, "seg_origin", coded(audio_played, 0, SIZE), 0.3,
            created="2026-12-01T18:30:01", index=10, box_id="orig_p",
            context_frames=audio_ctx, played=audio_played,
            audio_latent=ramped_origin,
            extra={"patch_origin_frame": audio_origin},
        )
        clip_start = 10
        req_frames = 40  # [10, 50): overlaps [20, 50) -> 30 frames from src_start_l=12
        expected_ticks = timing.ticks_for_frames(req_frames)
        ref = torch.zeros((1, 32, 2, expected_ticks), dtype=torch.float32)
        resolved = timeline_node._resolve_patch_audio_window(
            self.folder, origin_entry, clip_start, req_frames,
            expected_ticks=expected_ticks, audio_vae=None, ref_tensor=ref, patch_id="p_origin",
        )
        pad_ticks = round((audio_origin - clip_start) * timing.AUDIO_TICKS_PER_SECOND / timing.FPS)
        src_t0 = round(audio_ctx * timing.AUDIO_TICKS_PER_SECOND / timing.FPS)
        copy_ticks = min(timing.ticks_for_frames(50 - audio_origin), expected_ticks - pad_ticks)
        self.assertEqual(tuple(resolved.shape), (1, 32, 2, expected_ticks))
        self.assertEqual(float(resolved[..., :pad_ticks].abs().max()), 0.0)
        self.assertTrue(torch.allclose(
            resolved[..., pad_ticks:pad_ticks + copy_ticks],
            ramped_origin[:1, ..., src_t0:src_t0 + copy_ticks],
        ))

        # 2. Short-tail native take shorter than clip_start_frame + frames (audio_vae=None -> zero VAE calls)
        short_frames = 22
        ramped_short = _make_ramped_audio_latent(short_frames, offset=19.0)
        short_entry = _write_segment(
            self.folder, "seg_short_tail", coded(short_frames, 1, SIZE), 0.35,
            created="2026-12-01T18:30:02", index=11, box_id="short_p",
            context_frames=0, played=short_frames,
            audio_latent=ramped_short,
        )
        req_long = 56
        expected_long_ticks = timing.ticks_for_frames(req_long)
        ref_long = torch.zeros((1, 32, 2, expected_long_ticks), dtype=torch.float32)
        resolved_short = timeline_node._resolve_patch_audio_window(
            self.folder, short_entry, 0, req_long,
            expected_ticks=expected_long_ticks, audio_vae=None, ref_tensor=ref_long, patch_id="p_short",
        )
        avail_ticks = int(ramped_short.shape[-1])
        self.assertEqual(tuple(resolved_short.shape), (1, 32, 2, expected_long_ticks))
        self.assertTrue(torch.allclose(resolved_short[..., :avail_ticks], ramped_short[:1]))
        self.assertEqual(float(resolved_short[..., avail_ticks:].abs().max()), 0.0)

        # 3. Dynamic (ref.shape[1], ref.shape[2]) preserved when fallback returns zeros
        custom_ref = torch.zeros((1, 16, 4, 20), dtype=torch.float32)
        zeros_out = timeline_node._resolve_patch_audio_window(
            self.folder, None, 0, 12,
            expected_ticks=20, audio_vae=None, ref_tensor=custom_ref, patch_id="p_none",
        )
        self.assertEqual(tuple(zeros_out.shape), (1, 16, 4, 20))

    def test_latentless_base_with_context_frames_and_native_audio_override(self):
        played = 90  # allows prefix + suffix pins in ai_chunk and full-clip in audio_patch
        base_ctx = 39
        base_created = "2026-12-01T18:40:01"
        audio_created = "2026-12-01T18:40:02"

        # Imported segment carrying context_frames=39 (mp4 + waveform-only .safetensors, no video/audio latents)
        base_entry = _write_imported_segment(
            self.folder, "seg_latentless", coded(played, 0, SIZE), 0.90,
            created=base_created, index=1, box_id="a",
        )
        base_entry["context_frames"] = base_ctx
        self.assertFalse(store.has_segment_latents(self.folder, base_entry))
        self.assertTrue(store.has_segment_media(self.folder, base_entry))

        override_audio = _make_ramped_audio_latent(played, offset=22.0)
        audio_entry = _write_segment(
            self.folder, "seg_native_aud", coded(played, 1, SIZE), 0.25,
            created=audio_created, index=2, box_id="aud", context_frames=0, played=played,
            audio_latent=override_audio,
        )
        manifest = {"version": 1, "name": "seq", "segments": [base_entry, audio_entry], "patches": [], "takes": []}
        store.write_manifest(self.folder, manifest)

        fake_core = FakeCoreNodes()
        fake_vae = _FakeVideoVAE()
        clip = RecordingClip()
        known = {"width": SIZE, "height": SIZE, "context_frames": 22, "carry_audio": True}

        # 1. _render_audio_patch: audio_vae NOT called for base audio, and alignment uses eff_base_ctx=0
        ap_spec = {
            "id": "ap_ll",
            "kind": "audio_patch",
            "in_frame": 20,
            "out_frame": 40,
            "audio_mode": "ai_audio_only",
            "prompt": "Soft wind.",
            "seed": 11,
        }
        doc_ap = document(
            [box("a", played, "Latentless A.", cut=False, exact=True, audio_source_take=audio_created, patches=[ap_spec])],
            requires=[patches.FEATURE],
        )
        tl_ap = rules.parse(json.dumps(doc_ap))
        fake_avae = _FakeAudioVAE()
        with mock.patch.object(conditioning, "_core", return_value=fake_core):
            out_ap = timeline_node.H3C_Timeline._render_audio_patch(
                0, ap_spec, tl_ap, name="seq", folder=self.folder, manifest=manifest,
                by_index={1: base_entry, 2: audio_entry}, is_done=lambda i, e: True,
                known=known, ref_image_size=SIZE, complete=True, media=lambda p, idx: ({}, {}),
                clip=clip, vae=fake_vae, audio_vae=fake_avae, negative=[], defer_full_video=True,
            )
        self.assertEqual(fake_avae.encode_calls, 0)
        _, sa_ap = out_ap.args[2]["samples"].tensors
        in_tick = int(out_ap.args[3].timeline["in_tick"])
        out_tick = int(out_ap.args[3].timeline["out_tick"])
        # Aligned at clip-local frame 0 (NOT shifted by -39!)
        self.assertTrue(torch.allclose(sa_ap[..., :in_tick], override_audio[:1, ..., :in_tick]))
        self.assertTrue(torch.allclose(sa_ap[..., out_tick:override_audio.shape[-1]], override_audio[:1, ..., out_tick:]))

        # 2. _render_ai_chunk_patch: prefix_a & suffix_a aligned with eff_base_ctx=0
        cp_spec = {
            "id": "cp_ll",
            "kind": "ai_chunk",
            "in_frame": 30,
            "out_frame": 50,
            "exit_mode": "keep_ending",
            "audio_mode": "regenerate",
            "ref_mode": "no_video_ref",
            "prompt": "Lantern glows.",
            "seed": 12,
        }
        doc_cp = document(
            [box("a", played, "Latentless A.", cut=False, exact=True, audio_source_take=audio_created, patches=[cp_spec])],
            requires=[patches.FEATURE],
        )
        tl_cp = rules.parse(json.dumps(doc_cp))
        with mock.patch.object(conditioning, "_core", return_value=fake_core):
            out_cp = timeline_node.H3C_Timeline._render_ai_chunk_patch(
                0, cp_spec, tl_cp, name="seq", folder=self.folder, manifest=manifest,
                by_index={1: base_entry, 2: audio_entry}, is_done=lambda i, e: True,
                known=known, ref_image_size=SIZE, complete=True, media=lambda p, idx: ({}, {}),
                clip=clip, vae=fake_vae, audio_vae=None, negative=[], defer_full_video=True,
            )
        seg_cp = out_cp.args[3]
        pw = seg_cp.patch_meta["patch_window"]
        prefix_frames = pw["edit_start_l"] - pw["output_start_l"]
        suffix_frames = pw["output_end_l"] - pw["edit_end_l"]
        expected_prefix = timeline_node._slice_audio_ticks(override_audio, pw["output_start_l"], prefix_frames)
        expected_suffix = timeline_node._slice_audio_ticks(override_audio, pw["edit_end_l"], suffix_frames)
        self.assertTrue(torch.allclose(seg_cp.carried_audio, expected_prefix))
        self.assertTrue(torch.allclose(seg_cp.ending_audio, expected_suffix))

    def test_track_output_fingerprint_and_ensure_with_audio_source_take(self):
        frames = 56
        base_t = "2026-12-01T19:00:01"
        alt1_t = "2026-12-01T19:00:02"
        alt2_t = "2026-12-01T19:00:03"
        arch_t = "2026-12-01T19:00:04"

        seg_a = _write_segment(
            self.folder, "seg_0001", coded(frames, 0, SIZE), 0.85,
            created=base_t, index=1, box_id="a", context_frames=0,
        )
        alt1 = _write_segment(
            self.folder, "seg_alt1", coded(frames, 1, SIZE), 0.25,
            created=alt1_t, index=2, box_id="alt1", context_frames=0,
        )
        alt2 = _write_segment(
            self.folder, "seg_alt2", coded(frames, 2, SIZE), 0.45,
            created=alt2_t, index=3, box_id="alt2", context_frames=0,
        )
        # Archived take in takes/ (not present in manifest['segments'])
        arch_dir = os.path.join(self.folder, "takes", "20261201_190004")
        os.makedirs(arch_dir, exist_ok=True)
        arch_entry = _write_segment(
            arch_dir, "seg_arch", coded(frames, 1, SIZE), 0.55,
            created=arch_t, index=1, box_id="a", context_frames=0,
        )
        with open(os.path.join(arch_dir, "manifest.json"), "w", encoding="utf-8") as fh:
            json.dump({"version": 1, "name": "seq", "segments": [arch_entry]}, fh)

        manifest = {"version": 1, "name": "seq", "segments": [seg_a, alt1, alt2], "patches": [], "takes": []}
        store.write_manifest(self.folder, manifest)

        def _mt_tl(ast=None):
            box_doc = {"id": "a", "track": "v1", "start": 0, "frames": frames, "exact": True, "cut": True, "prompt": "Clip A."}
            if ast is not None:
                box_doc["audio_source_take"] = ast
            return rules.parse(json.dumps({
                "version": 1,
                "requires": [tracks.FEATURE, patches.FEATURE],
                "tracks": [{"id": "v1", "type": "video", "name": "Video 1"}],
                "boxes": [box_doc],
            }))

        tl_plain = _mt_tl(None)
        tl_alt1 = _mt_tl(alt1_t)
        tl_alt2 = _mt_tl(alt2_t)
        tl_arch = _mt_tl(arch_t)

        fp_plain = track_output.fingerprint(self.folder, tl_plain, manifest, "full", crf=18)
        fp_alt1_pre_stack = track_output.fingerprint(self.folder, tl_alt1, manifest, "full", crf=18)
        fp_alt2 = track_output.fingerprint(self.folder, tl_alt2, manifest, "full", crf=18)
        self.assertNotEqual(fp_alt1_pre_stack, fp_plain)
        self.assertNotEqual(fp_alt2, fp_alt1_pre_stack)

        # Updating an archived audio_source_take backing file on disk invalidates fingerprint()
        fp_arch_before = track_output.fingerprint(self.folder, tl_arch, manifest, "full", crf=18)
        arch_lat = os.path.join(arch_dir, arch_entry["stem"] + ".safetensors")
        st_arch = os.stat(arch_lat)
        os.utime(arch_lat, ns=(st_arch.st_atime_ns, st_arch.st_mtime_ns + 5_000_000))
        fp_arch_after = track_output.fingerprint(self.folder, tl_arch, manifest, "full", crf=18)
        self.assertNotEqual(fp_arch_after, fp_arch_before)

        # Clearing audio_source_take returns fingerprint to plain
        fp_cleared = track_output.fingerprint(self.folder, _mt_tl(None), manifest, "full", crf=18)
        self.assertEqual(fp_cleared, fp_plain)

        def _wait_ensure(tl_obj):
            with mock.patch("h3_continuity.nodes._notify"):
                rec, building, err = track_output.ensure(self.folder, "seq", tl_obj, store.load_manifest(self.folder), crf=18, mode="full")
                self.assertEqual(err, "")
                if building:
                    job_key = (os.path.normcase(self.folder), "full", "master")
                    with track_output._LOCK:
                        th = (track_output._JOBS.get(job_key) or {}).get("thread")
                    if th is not None:
                        th.join(timeout=30)
                        self.assertFalse(th.is_alive())
            latest = store.load_manifest(self.folder)
            return latest.get("track_full")

        # Regression 1: track_output.ensure() when stack@a does NOT exist yet retains output on first run
        self.assertIsNone(stacks.saved(self.folder, "a"))
        rec1 = _wait_ensure(tl_alt1)
        self.assertIsNotNone(rec1, "track_output.ensure() must retain output when stack@a is created during build")
        self.assertTrue(os.path.isfile(os.path.join(self.folder, rec1["file"])))
        self.assertEqual(rec1["sources"], fp_alt1_pre_stack)
        # Fingerprint remains invariant after stack@a is built on disk
        self.assertEqual(track_output.fingerprint(self.folder, tl_alt1, store.load_manifest(self.folder), "full", crf=18), fp_alt1_pre_stack)

        # Regression 2: track_output.ensure() when stack@a is stale (built for alt1, now switching to alt2) retains output on first run
        self.assertIsNotNone(stacks.saved(self.folder, "a"))
        rec2 = _wait_ensure(tl_alt2)
        self.assertIsNotNone(rec2, "track_output.ensure() must retain output when stale stack@a is rebuilt during build")
        self.assertTrue(os.path.isfile(os.path.join(self.folder, rec2["file"])))
        self.assertEqual(rec2["sources"], fp_alt2)
        self.assertNotEqual(rec2["file"], rec1["file"])


if __name__ == "__main__":
    unittest.main()
