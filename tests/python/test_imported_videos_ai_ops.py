import json
import math
import os
import shutil
import tempfile
import unittest
from dataclasses import asdict
from unittest import mock

import av
import numpy as np
import torch
from comfy.nested_tensor import NestedTensor

from h3_continuity import (
    chunked_encode,
    imported_videos,
    media,
    nodes as continuity,
    patches,
    protection,
    store,
    timeline as rules,
    timeline_node,
    timing,
    visual_memory,
)


def _make_sine_waveform(frames_24fps: int, sample_rate: int = 48000, channels: int = 2, freq: float = 440.0) -> torch.Tensor:
    total = round(frames_24fps * sample_rate / 24)
    t = torch.arange(total, dtype=torch.float32) / float(sample_rate)
    tone = 0.25 * torch.sin(2.0 * math.pi * freq * t)
    if channels == 1:
        return tone.unsqueeze(0)
    return torch.stack([tone, -tone], dim=0)


def _write_clean_mp4(path: str, width: int, height: int, frames: int, fps: int = 24, *, with_audio: bool = False):
    waveform = _make_sine_waveform(round(frames * 24 / fps)) if with_audio else None
    with av.open(path, mode="w") as container:
        vstream = media._add_video_stream(container, fps, width, height, crf=18, codec="H.264", preset="veryfast")
        astream = media._add_audio_stream(container, waveform, 48000) if waveform is not None else None
        for idx in range(frames):
            arr = np.zeros((height, width, 3), dtype=np.uint8)
            arr[:, :, 0] = (idx * 5) % 255
            arr[:, :, 1] = 90
            arr[:, :, 2] = 160
            frame = av.VideoFrame.from_ndarray(arr, format="rgb24")
            frame = frame.reformat(
                width=width,
                height=height,
                format=vstream.pix_fmt,
                dst_colorspace=vstream.codec_context.colorspace,
            )
            container.mux(vstream.encode(frame))
        container.mux(vstream.encode(None))
        if astream is not None:
            media._mux_audio(container, astream, waveform, 48000)


class FakeVideoVAE:
    """Deterministic lightweight CPU Video VAE tracking every encode call and frame count."""

    def __init__(self):
        self.encode_calls = []
        self.decode_calls = []

    def encode(self, frames: torch.Tensor) -> torch.Tensor:
        # Expects [T, H, W, 3]
        t, h, w = int(frames.shape[0]), int(frames.shape[1]), int(frames.shape[2])
        self.encode_calls.append((t, h, w))
        toks = timing.tokens_for_frames(t)
        val = float(frames.float().mean().item())
        return torch.full((1, 24, toks, h // 16, w // 16), val, dtype=torch.float32)

    def decode(self, latent: torch.Tensor) -> torch.Tensor:
        self.decode_calls.append(tuple(latent.shape))
        toks = int(latent.shape[2])
        frames = timing.frames_for_tokens(toks)
        h, w = int(latent.shape[3]) * 16, int(latent.shape[4]) * 16
        return torch.full((frames, h, w, 3), 0.5, dtype=torch.float32)


class FakeAudioVAE:
    """Deterministic lightweight CPU Audio VAE (32 kHz stereo <-> 40 Hz 32ch stereo latents)."""

    audio_sample_rate = 32000
    audio_sample_rate_output = 32000

    def __init__(self):
        self.encode_calls = []
        self.decode_calls = []

    def encode(self, wave_blc: torch.Tensor) -> torch.Tensor:
        # Expects [B, L, 2]
        self.encode_calls.append(tuple(wave_blc.shape))
        samples = int(wave_blc.shape[1])
        ticks = max(1, round(samples * timing.AUDIO_TICKS_PER_SECOND / self.audio_sample_rate))
        mean_val = float(wave_blc.float().abs().mean().item())
        return torch.full((wave_blc.shape[0], 32, 2, ticks), mean_val, dtype=torch.float32)

    def decode(self, audio_latent: torch.Tensor) -> torch.Tensor:
        # Returns [B, L, 2]
        self.decode_calls.append(tuple(audio_latent.shape))
        ticks = int(audio_latent.shape[-1])
        samples = max(1, round(ticks * self.audio_sample_rate / timing.AUDIO_TICKS_PER_SECOND))
        t = torch.arange(samples, dtype=torch.float32) / float(self.audio_sample_rate)
        tone = 0.3 * torch.sin(2.0 * math.pi * 660.0 * t)
        stereo = torch.stack([tone, tone], dim=-1).unsqueeze(0)
        return stereo


class ImportedVideosAIOpsTests(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="h3c-import-ai-ops-")
        self.folder = os.path.join(self.root, "seq")
        self.src_dir = os.path.join(self.root, "src")
        os.makedirs(self.folder, exist_ok=True)
        os.makedirs(self.src_dir, exist_ok=True)
        free_vram_patcher = mock.patch.object(
            chunked_encode,
            "_get_free_vram_bytes",
            return_value=chunked_encode._DEFAULT_FREE_VRAM_BYTES,
        )
        free_vram_patcher.start()
        self.addCleanup(free_vram_patcher.stop)

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def test_short_imported_clip_visual_patch_caches_latents_by_resolution(self):
        src = os.path.join(self.src_dir, "short_96f.mp4")
        _write_clean_mp4(src, 160, 96, frames=96, fps=24, with_audio=True)
        entry = imported_videos.ingest_video(self.folder, src, box_id="imp_short", source_name="short_96f.mp4")["entry"]
        st_path = os.path.join(self.folder, f"{entry['stem']}.safetensors")
        st_before = (os.stat(st_path).st_mtime_ns, os.path.getsize(st_path))

        vae = FakeVideoVAE()
        audio_vae = FakeAudioVAE()

        # First resolve at 640x384 -> cache miss, encodes full padded clip once (96 -> 107f)
        v1, a1, win1, hit1 = imported_videos.resolve_visual_patch_latents(
            self.folder, self.folder, entry, 640, 384, vae, audio_vae,
            in_frame=24, out_frame=60, exit_mode="keep_ending", carry_budget=39, max_frames=362, carry_audio=True,
        )
        self.assertFalse(hit1)
        self.assertTrue(win1.is_full_clip)
        self.assertEqual(len(vae.encode_calls), 1)
        self.assertEqual(vae.encode_calls[0], (107, 384, 640))
        self.assertEqual(tuple(v1.shape), (1, 24, timing.tokens_for_frames(107), 24, 40))

        # Second resolve at 640x384 -> cache hit, zero extra VAE encode calls
        v2, a2, win2, hit2 = imported_videos.resolve_visual_patch_latents(
            self.folder, self.folder, entry, 640, 384, vae, audio_vae,
            in_frame=30, out_frame=70, exit_mode="keep_ending", carry_budget=39, max_frames=362, carry_audio=True,
        )
        self.assertTrue(hit2)
        self.assertTrue(win2.is_full_clip)
        self.assertEqual(len(vae.encode_calls), 1)
        self.assertTrue(torch.equal(v1, v2))
        self.assertTrue(torch.equal(a1, a2))

        # Resolve at a different resolution 512x288 -> cache miss, writes second sidecar file, original intact
        v3, a3, win3, hit3 = imported_videos.resolve_visual_patch_latents(
            self.folder, self.folder, entry, 512, 288, vae, audio_vae,
            in_frame=24, out_frame=60, exit_mode="keep_ending", carry_budget=39, max_frames=362, carry_audio=True,
        )
        self.assertFalse(hit3)
        self.assertTrue(win3.is_full_clip)
        self.assertEqual(len(vae.encode_calls), 2)
        self.assertEqual(tuple(v3.shape), (1, 24, timing.tokens_for_frames(107), 18, 32))

        cache_dir = os.path.join(self.folder, imported_videos.LATENT_CACHE_DIR)
        self.assertEqual(len(os.listdir(cache_dir)), 2)
        # Immutable <stem>.safetensors must NEVER be mutated
        st_after = (os.stat(st_path).st_mtime_ns, os.path.getsize(st_path))
        self.assertEqual(st_before, st_after)

        # SaveSegment.save_patch on a padded full-clip visual patch (107f latent -> 96f base_played) trims video to 96f
        images = torch.full((107, 96, 160, 3), 0.4, dtype=torch.float32)
        audio_dict = {"waveform": _make_sine_waveform(107, 48000, 2).unsqueeze(0), "sample_rate": 48000}
        seg_plan = continuity.SegmentPlan(
            sequence=continuity.SequenceRef("seq", self.folder, 1, entry, None, None),
            context_frames=0,
            carried_ticks=0,
            frames=107,
            latent_size=(24, 40),
            carried_video=None,
            carried_audio=None,
            timeline={
                "patch": "p_vis1",
                "box": "imp_short",
                "patch_kind": "ai_chunk",
                "base_take": entry["created"],
                "patch_window": asdict(win1),
                "base_played": 96,
            },
            patch_meta={"patch": "p_vis1", "box": "imp_short", "base_take": entry["created"], "base_played": 96},
        )
        continuity.H3C_SaveSegment.save_patch(
            self.folder,
            None,
            seg_plan,
            {"samples": NestedTensor((v1, a1))},
            images,
            audio_dict,
            24.0,
        )
        manifest = store.load_manifest(self.folder)
        saved_patch = next(p for p in manifest["patches"] if p["patch"] == "p_vis1")
        self.assertEqual(saved_patch["played"], 96)
        self.assertEqual(saved_patch["video"]["frames"], 96)

    def test_long_imported_clip_windowed_visual_and_audio_patch(self):
        # Review Focus #3: 600f (> 362f) real footage with windowed visual & audio patches
        src = os.path.join(self.src_dir, "long_600f.mp4")
        _write_clean_mp4(src, 128, 96, frames=600, fps=24, with_audio=True)
        entry = imported_videos.ingest_video(self.folder, src, box_id="imp_long", source_name="long_600f.mp4")["entry"]

        vae = FakeVideoVAE()
        audio_vae = FakeAudioVAE()

        # Visual patch on [250, 296) -> windowed only, never encodes 600f, never writes .latent_cache
        v_vis, a_vis, vwin, vhit = imported_videos.resolve_visual_patch_latents(
            self.folder, self.folder, entry, 128, 96, vae, audio_vae,
            in_frame=250, out_frame=296, exit_mode="keep_ending", carry_budget=39, max_frames=362, carry_audio=True,
        )
        self.assertFalse(vhit)
        self.assertFalse(vwin.is_full_clip)
        self.assertEqual(len(vae.encode_calls), 1)
        self.assertLessEqual(vae.encode_calls[0][0], 160)
        self.assertEqual(vae.encode_calls[0][0], vwin.output_end_l - vwin.output_start_l)
        cache_dir = os.path.join(self.folder, imported_videos.LATENT_CACHE_DIR)
        self.assertFalse(os.path.exists(cache_dir))

        # Audio patch on [250, 296) -> windowed only, never encodes 600f, never writes .latent_cache
        v_aud, a_aud, awin, ahit = imported_videos.resolve_audio_patch_latents(
            self.folder, self.folder, entry, 128, 96, vae, audio_vae,
            in_frame=250, out_frame=296, max_frames=362,
        )
        self.assertFalse(ahit)
        self.assertFalse(awin.is_full_clip)
        self.assertEqual(len(vae.encode_calls), 2)
        self.assertLessEqual(vae.encode_calls[1][0], 160)
        self.assertEqual(vae.encode_calls[1][0], awin.run_frames)
        self.assertFalse(os.path.exists(cache_dir))

        # SaveSegment._save_audio_only_patch on 600f imported clip (no base .safetensors video/audio latents)
        seg_plan = continuity.SegmentPlan(
            sequence=continuity.SequenceRef("seq", self.folder, 1, entry, None, None),
            context_frames=0,
            carried_ticks=0,
            frames=awin.run_frames,
            latent_size=tuple(v_aud.shape[3:]),
            carried_video=v_aud,
            carried_audio=None,
            audio_vae=audio_vae,
            timeline={
                "patch": "p_aud_long",
                "box": "imp_long",
                "patch_kind": "audio_patch",
                "audio_mode": "ai_audio_only",
                "audio_only": True,
                "base_take": entry["created"],
                "in_frame": 250,
                "out_frame": 296,
                "in_tick": awin.in_tick,
                "out_tick": awin.out_tick,
                "rel_in_tick": awin.rel_in_tick,
                "rel_out_tick": awin.rel_out_tick,
                "output_start_l": awin.output_start_l,
                "audio_window": {**asdict(awin), "context_frames": 0},
            },
        )
        continuity.H3C_SaveSegment.save_patch(
            self.folder,
            None,
            seg_plan,
            {"samples": NestedTensor((v_aud, a_aud))},
            None,
            None,
            24.0,
        )
        manifest = store.load_manifest(self.folder)
        saved = next(p for p in manifest["patches"] if p["patch"] == "p_aud_long")
        self.assertEqual(saved["played"], 600)
        self.assertFalse(saved["latent_is_full_clip"])
        self.assertEqual(saved["video"]["frames"], 600)
        spliced_wave = store.load_waveform(self.folder, saved)
        self.assertIsNotNone(spliced_wave)
        self.assertEqual(spliced_wave.shape[1], timing.sample_at_frame(600, saved["audio_sample_rate"]))

    def test_ai_audio_patch_on_silent_imported_clip(self):
        # Review Focus #2: Silent imported video + Arm D ai_audio_only patch generates new audio cleanly
        src = os.path.join(self.src_dir, "silent_96f.mp4")
        _write_clean_mp4(src, 128, 96, frames=96, fps=24, with_audio=False)
        entry = imported_videos.ingest_video(self.folder, src, box_id="imp_silent", source_name="silent_96f.mp4")["entry"]
        self.assertIsNone(store.load_waveform(self.folder, entry))

        vae = FakeVideoVAE()
        audio_vae = FakeAudioVAE()
        v_aud, a_aud, awin, _ = imported_videos.resolve_audio_patch_latents(
            self.folder, self.folder, entry, 128, 96, vae, audio_vae,
            in_frame=20, out_frame=70, max_frames=362,
        )
        self.assertTrue(awin.is_full_clip)
        self.assertEqual(float(a_aud.abs().max().item()), 0.0)

        # Simulate sampler producing non-zero audio latent in the edited tick range
        sampled_audio = a_aud.clone()
        sampled_audio[..., awin.rel_in_tick : awin.rel_out_tick] = 0.5
        seg_plan = continuity.SegmentPlan(
            sequence=continuity.SequenceRef("seq", self.folder, 1, entry, None, None),
            context_frames=0,
            carried_ticks=0,
            frames=awin.run_frames,
            latent_size=tuple(v_aud.shape[3:]),
            carried_video=v_aud,
            carried_audio=None,
            audio_vae=audio_vae,
            timeline={
                "patch": "p_aud_silent",
                "box": "imp_silent",
                "patch_kind": "audio_patch",
                "audio_mode": "ai_audio_only",
                "audio_only": True,
                "base_take": entry["created"],
                "in_frame": 20,
                "out_frame": 70,
                "in_tick": awin.in_tick,
                "out_tick": awin.out_tick,
                "rel_in_tick": awin.rel_in_tick,
                "rel_out_tick": awin.rel_out_tick,
                "output_start_l": awin.output_start_l,
                "audio_window": {**asdict(awin), "context_frames": 0},
            },
        )
        continuity.H3C_SaveSegment.save_patch(
            self.folder,
            None,
            seg_plan,
            {"samples": NestedTensor((v_aud, sampled_audio))},
            None,
            None,
            24.0,
        )
        manifest = store.load_manifest(self.folder)
        saved = next(p for p in manifest["patches"] if p["patch"] == "p_aud_silent")
        new_wave = store.load_waveform(self.folder, saved)
        self.assertIsNotNone(new_wave)
        sr = saved["audio_sample_rate"]
        # Edited region [20, 70) must now contain generated non-zero audio; outside stays silent!
        s_in = timing.sample_at_frame(20, sr)
        s_out = timing.sample_at_frame(70, sr)
        self.assertGreater(float(new_wave[:, s_in + 1000 : s_out - 1000].abs().max().item()), 0.05)
        self.assertLess(float(new_wave[:, : max(1, s_in - 1000)].abs().max().item()), 1e-4)

    def test_continue_and_bridge_edge_encode_only_tail_or_head_of_imported_clip(self):
        src1 = os.path.join(self.src_dir, "imp_a.mp4")
        src2 = os.path.join(self.src_dir, "imp_b.mp4")
        _write_clean_mp4(src1, 160, 96, frames=120, fps=24, with_audio=True)
        _write_clean_mp4(src2, 160, 96, frames=120, fps=24, with_audio=True)
        e1 = imported_videos.ingest_video(self.folder, src1, box_id="imp_a", source_name="imp_a.mp4")["entry"]
        imported_videos.ingest_video(self.folder, src2, box_id="imp_b", source_name="imp_b.mp4")

        parsed = rules.parse(
            json.dumps(
                {
                    "version": 1,
                    "requires": ["imported-videos-1"],
                    "boxes": [
                        {"id": "imp_a", "frames": 120, "exact": True, "cut": True, "imported": True, "import_name": "imp_a.mp4"},
                        {"id": "imp_b", "frames": 120, "exact": True, "cut": True, "imported": True, "import_name": "imp_b.mp4"},
                    ],
                }
            )
        )
        manifest = store.load_manifest(self.folder)
        vae = FakeVideoVAE()
        audio_vae = FakeAudioVAE()

        # Continuation tail: must encode ONLY 39 frames and NOT build stack@*.mp4
        tail_v, tail_a, guide = timeline_node._resolve_tail_carry(
            self.folder, parsed, 0, e1, 39, True, vae, audio_vae, width=160, height=96
        )
        self.assertEqual(vae.encode_calls, [(39, 96, 160)])
        self.assertEqual(tuple(tail_v.shape), (1, 24, timing.tokens_for_frames(39), 6, 10))
        self.assertEqual(tuple(tail_a.shape), (1, 32, 2, timing.ticks_for_frames(39)))
        self.assertEqual(tuple(guide.shape), (1, 96, 160, 3))
        self.assertEqual([f for f in os.listdir(self.folder) if f.startswith("stack@")], [])

        # Bridge edge "before" (closing 39f of clip 1) and "after" (opening 39f of clip 2)
        b_v, b_a, _ = timeline_node._resolve_bridge_edge(
            self.folder, parsed, manifest, 0, 39, "before", 160, 96, True, vae, audio_vae
        )
        a_v, a_a, _ = timeline_node._resolve_bridge_edge(
            self.folder, parsed, manifest, 1, 39, "after", 160, 96, True, vae, audio_vae
        )
        self.assertEqual(vae.encode_calls, [(39, 96, 160), (39, 96, 160), (39, 96, 160)])
        self.assertEqual(tuple(b_v.shape), (1, 24, timing.tokens_for_frames(39), 6, 10))
        self.assertEqual(tuple(a_v.shape), (1, 24, timing.tokens_for_frames(39), 6, 10))
        self.assertEqual([f for f in os.listdir(self.folder) if f.startswith("stack@")], [])

    def test_visual_memory_loads_5f_window_lazily_from_imported_clip(self):
        src = os.path.join(self.src_dir, "mem_120f.mp4")
        _write_clean_mp4(src, 160, 96, frames=120, fps=24, with_audio=False)
        entry = imported_videos.ingest_video(self.folder, src, box_id="imp_mem", source_name="mem_120f.mp4")["entry"]

        parsed = rules.parse(
            json.dumps(
                {
                    "version": 1,
                    "requires": ["imported-videos-1"],
                    "boxes": [
                        {"id": "imp_mem", "frames": 120, "exact": True, "cut": True, "imported": True, "import_name": "mem_120f.mp4"},
                        {"id": "gen_next", "frames": 56, "cut": True, "memory": "scene", "prompt": "Next shot in the same room."},
                    ],
                }
            )
        )
        entries = {1: entry}
        recs = visual_memory.records(parsed, 1, self.folder, entries, lambda idx, e: True, width=640, height=384)
        self.assertGreaterEqual(len(recs), 1)
        # Ensure we test a 5-frame memory window record
        five_f_rec = {**recs[0], "whole": False, "tokens": 2}
        five_f_rec.pop("frames", None)

        vae = FakeVideoVAE()
        windows = visual_memory.load(self.folder, entries, [five_f_rec], vae=vae, width=640, height=384)
        self.assertEqual(len(windows), 1)
        self.assertEqual(tuple(windows[0].shape), (1, 24, 2, 24, 40))
        self.assertEqual(vae.encode_calls, [(5, 384, 640)])

        # Also test whole=True replay memory on an imported clip (capped to MAX_FRAMES, padded to 17k+5 grid)
        whole_rec = {**recs[0], "whole": True, "frame": 0, "frames": 120, "tokens": timing.tokens_for_frames(124)}
        vae_whole = FakeVideoVAE()
        whole_windows = visual_memory.load(self.folder, entries, [whole_rec], vae=vae_whole, width=320, height=192)
        self.assertEqual(len(whole_windows), 1)
        self.assertEqual(tuple(whole_windows[0].shape), (1, 24, timing.tokens_for_frames(124), 12, 20))
        self.assertEqual(vae_whole.encode_calls, [(124, 192, 320)])

    def test_render_ai_chunk_and_audio_patch_handlers_on_imported_clips(self):
        # End-to-end verification of timeline_node._render_ai_chunk_patch (windowed long clip + @chunk)
        # and timeline_node._render_audio_patch (silent clip) wiring.
        src_long = os.path.join(self.src_dir, "handler_long.mp4")
        src_silent = os.path.join(self.src_dir, "handler_silent.mp4")
        _write_clean_mp4(src_long, 128, 96, frames=400, fps=24, with_audio=True)
        _write_clean_mp4(src_silent, 128, 96, frames=72, fps=24, with_audio=False)
        e_long = imported_videos.ingest_video(self.folder, src_long, box_id="imp_l", source_name="handler_long.mp4")["entry"]
        e_silent = imported_videos.ingest_video(self.folder, src_silent, box_id="imp_s", source_name="handler_silent.mp4")["entry"]

        raw_tl = {
            "version": 1,
            "requires": ["imported-videos-1", "clip-edits-1"],
            "boxes": [
                {
                    "id": "imp_l",
                    "frames": 400,
                    "exact": True,
                    "cut": True,
                    "imported": True,
                    "import_name": "handler_long.mp4",
                    "patches": [
                        {
                            "id": "pv1",
                            "kind": "ai_chunk",
                            "in_frame": 180,
                            "out_frame": 220,
                            "prompt": "Keep @chunk style but add warm sunset lighting.",
                            "exit_mode": "keep_ending",
                        }
                    ],
                },
                {
                    "id": "imp_s",
                    "frames": 72,
                    "exact": True,
                    "cut": True,
                    "imported": True,
                    "import_name": "handler_silent.mp4",
                    "patches": [
                        {
                            "id": "pa1",
                            "kind": "audio_patch",
                            "audio_mode": "ai_audio_only",
                            "in_frame": 10,
                            "out_frame": 50,
                            "prompt": "Gentle ocean waves and distant gulls.",
                        }
                    ],
                },
            ],
        }
        parsed = rules.parse(json.dumps(raw_tl))
        manifest = store.load_manifest(self.folder)
        by_index = {1: e_long, 2: e_silent}
        known = {"width": 128, "height": 96, "context_frames": 39, "carry_audio": True}
        vae = FakeVideoVAE()
        audio_vae = FakeAudioVAE()

        def fake_encode_chunk(prompt, run_frames, slots, clip, v, av, w, h, ref_size, imgs, auds, *, chunk_ref=None):
            self.assertIsNotNone(chunk_ref)
            chunk_item, chunk_block = chunk_ref
            self.assertEqual(chunk_item["type"], "video")
            self.assertEqual(chunk_block["kind"], "video")
            empty_v = torch.zeros((1, 24, timing.tokens_for_frames(run_frames), h // 16, w // 16))
            empty_a = torch.zeros((1, 32, 2, timing.ticks_for_frames(run_frames)))
            return ([[torch.zeros((1, 4)), {}]], {"samples": NestedTensor((empty_v, empty_a))})

        class _FakeCore:
            class MiniMaxH3ImageToVideo:
                @staticmethod
                def execute(clip, v, prompt, w, h, frames):
                    empty_v = torch.zeros((1, 24, timing.tokens_for_frames(frames), h // 16, w // 16))
                    empty_a = torch.zeros((1, 32, 2, timing.ticks_for_frames(frames)))
                    return mock.MagicMock(args=([[torch.zeros((1, 4)), {}]], {"samples": NestedTensor((empty_v, empty_a))}))

        with (
            mock.patch.object(timeline_node.conditioning, "encode_chunk", side_effect=fake_encode_chunk),
            mock.patch.object(timeline_node.conditioning, "_core", return_value=_FakeCore),
        ):
            out_vis = timeline_node.H3C_Timeline._render_ai_chunk_patch(
                0,
                raw_tl["boxes"][0]["patches"][0],
                parsed,
                name="seq",
                folder=self.folder,
                manifest=manifest,
                by_index=by_index,
                is_done=lambda idx, e: True,
                known=known,
                ref_image_size=1024,
                complete=True,
                media=lambda p, i: ({}, {}),
                clip=object(),
                vae=vae,
                audio_vae=audio_vae,
                negative=[[torch.zeros((1, 4)), {}]],
            )
            seg_vis = out_vis.args[3]
            self.assertFalse(seg_vis.timeline["patch_window"]["is_full_clip"])
            self.assertEqual(seg_vis.patch_meta["base_played"], 400)
            self.assertEqual(seg_vis.protection_source["status"], "skip")
            self.assertEqual(len(vae.encode_calls), 1)
            self.assertLessEqual(vae.encode_calls[0][0], 160)

            out_aud = timeline_node.H3C_Timeline._render_audio_patch(
                1,
                raw_tl["boxes"][1]["patches"][0],
                parsed,
                name="seq",
                folder=self.folder,
                manifest=manifest,
                by_index=by_index,
                is_done=lambda idx, e: True,
                known=known,
                ref_image_size=1024,
                complete=True,
                media=lambda p, i: ({}, {}),
                clip=object(),
                vae=vae,
                audio_vae=audio_vae,
                negative=[[torch.zeros((1, 4)), {}]],
            )
            seg_aud = out_aud.args[3]
            self.assertTrue(seg_aud.timeline["audio_only"])
            self.assertTrue(seg_aud.timeline["audio_window"]["is_full_clip"])
            self.assertEqual(seg_aud.timeline["played"], 72)

    def test_protection_skips_gracefully_for_latentless_imported_root(self):
        src = os.path.join(self.src_dir, "prot_root.mp4")
        _write_clean_mp4(src, 160, 96, frames=72, fps=24, with_audio=False)
        entry = imported_videos.ingest_video(self.folder, src, box_id="imp_root", source_name="prot_root.mp4")["entry"]

        parsed = rules.parse(
            json.dumps(
                {
                    "version": 1,
                    "requires": ["imported-videos-1"],
                    "boxes": [
                        {"id": "imp_root", "frames": 72, "exact": True, "cut": True, "imported": True, "import_name": "prot_root.mp4"},
                        {"id": "cont_child", "frames": 56, "cut": False, "prompt": "Continuation from imported clip."},
                    ],
                }
            )
        )
        info = protection.source_info(parsed, 1, {1: entry}, lambda idx, e: True, [], 0)
        self.assertEqual(info["status"], "skip")

        patch_info = protection.patch_source_info(parsed, 0, entry, base_dir=self.folder, folder=self.folder)
        self.assertEqual(patch_info["status"], "skip")

    def test_protection_multi_clip_imported_chain_falls_back_and_executes(self):
        src = os.path.join(self.src_dir, "prot_chain.mp4")
        _write_clean_mp4(src, 160, 96, frames=72, fps=24, with_audio=False)
        imp0 = imported_videos.ingest_video(self.folder, src, box_id="imp_root", source_name="prot_chain.mp4")["entry"]

        # Create native_1 (39f context + 51f new = 90f = 27 tokens, 150 audio ticks) on disk.
        lat_h, lat_w = 4, 4
        nat1_video = torch.randn(1, 24, 27, lat_h, lat_w, dtype=torch.float32) * 0.25 + 0.1
        nat1_audio = torch.zeros(1, 32, 2, 150, dtype=torch.float32)
        nat1 = {
            "index": 2,
            "stem": "seg_0002",
            "created": "2026-11-30T03:00:00",
            "frames": 90,
            "context_frames": 39,
            "played": 51,
            "latent_width": lat_w * 16,
            "latent_height": lat_h * 16,
            "timeline": {"box": "native_1", "layout": "l1"},
        }
        store.save_segment(self.folder, nat1, nat1_video, nat1_audio, None)

        nat2 = dict(nat1, index=3, stem="seg_0003", created="2026-11-30T03:01:00",
                    timeline={"box": "native_2", "layout": "l2"})
        store.save_segment(self.folder, nat2, nat1_video.clone(), nat1_audio.clone(), None)

        manifest = store.load_manifest(self.folder)
        manifest["segments"] = [imp0, nat1, nat2]
        store.write_manifest(self.folder, manifest)
        entries = {1: imp0, 2: nat1, 3: nat2}

        parsed = rules.parse(
            json.dumps(
                {
                    "version": 1,
                    "requires": ["imported-videos-1"],
                    "boxes": [
                        {"id": "imp_root", "frames": 72, "exact": True, "cut": True, "imported": True, "import_name": "prot_chain.mp4"},
                        {"id": "native_1", "frames": 51, "cut": False, "prompt": "Native continuation 1."},
                        {"id": "native_2", "frames": 51, "cut": False, "prompt": "Native continuation 2."},
                        {"id": "native_3", "frames": 51, "cut": False, "prompt": "Native continuation 3."},
                        {"id": "cut_4", "frames": 90, "cut": True, "memory": "scene", "prompt": "Same-scene cut."},
                    ],
                }
            )
        )

        # native_1 skips; native_2, native_3, and cut_4 anchor to native_1.
        self.assertEqual(protection.source_info(parsed, 1, entries, lambda i, e: True, [], 0, folder=self.folder)["status"], "skip")
        info_n2 = protection.source_info(parsed, 2, entries, lambda i, e: True, [], 0, folder=self.folder)
        info_n3 = protection.source_info(parsed, 3, entries, lambda i, e: True, [], 0, folder=self.folder)
        info_c4 = protection.source_info(parsed, 4, entries, lambda i, e: True, [], 0, folder=self.folder)
        for info in (info_n2, info_n3, info_c4):
            self.assertEqual(info["status"], "ready")
            self.assertEqual(info["source"]["timeline"]["box"], "native_1")
        self.assertEqual(info_n2["mode"], "continuation")
        self.assertTrue(info_n2["same_shot"])
        self.assertEqual(info_c4["mode"], "cut_memory")
        self.assertFalse(info_c4["same_shot"])

        # Exercise H3C_ContinuityProtection.execute on native_2 with full stabilization, feature_guard,
        # tail_noise_aug, and seam_adapter_strength.
        carried_v = nat1_video[:, :, -12:].clone()
        latent_v = torch.randn(1, 24, 27, lat_h, lat_w, dtype=torch.float32)
        latent_v[:, :, :12] = carried_v
        latent_a = torch.zeros(1, 32, 2, 150, dtype=torch.float32)
        vm = torch.ones(1, 1, 27, lat_h, lat_w, dtype=torch.float32)
        vm[:, :, :12] = 0.0
        am = torch.ones(1, 1, 1, 150, dtype=torch.float32)
        latent = {"samples": NestedTensor((latent_v, latent_a)), "noise_mask": NestedTensor((vm, am))}
        from h3_continuity import nodes
        seq = nodes.SequenceRef("seq", self.folder, 3, nat1, None, None)
        seg_n2 = nodes.SegmentPlan(
            seq, 39, 0, 90, (lat_h, lat_w), carried_v, None,
            protection_source=info_n2,
        )

        import comfy.model_base
        import comfy.model_patcher
        import types

        core = comfy.model_base.MiniMaxH3.__new__(comfy.model_base.MiniMaxH3)
        torch.nn.Module.__init__(core)
        core.diffusion_model = types.SimpleNamespace(patch_size=(1, 2, 2), blocks=[object()] * 48)
        core.latent_format = types.SimpleNamespace(
            process_in=lambda t: t,
            process_out=lambda t: t,
        )
        core.model_sampling = types.SimpleNamespace(audio_scale=3.0)
        core.latent_shapes = None
        if not hasattr(core, "_denoise_mask_values"):
            core._denoise_mask_values = lambda *a, **k: {}
        model = comfy.model_patcher.ModelPatcher(core, torch.device("cpu"), torch.device("cpu"))

        out = protection.H3C_ContinuityProtection.execute(
            model,
            latent,
            seg_n2,
            enabled=True,
            strength=0.70,
            mode="full",
            feature_guard=0.55,
            tail_noise_aug=0.06,
            seam_adapter_strength=0.5,
        )
        patched_model, prepared, owned_seg, message = out.args
        self.assertIn("prepared", message)
        self.assertIn("Feature guard", message)
        self.assertIn("Tail noise aug", message)
        self.assertIn(protection.RECEIPT_KEY, prepared)
        self.assertTrue(patched_model.model_options.get("h3c_protection"))
        self.assertEqual(owned_seg.protection_source["source"]["timeline"]["box"], "native_1")


if __name__ == "__main__":
    unittest.main()
