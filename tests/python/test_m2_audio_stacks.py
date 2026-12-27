"""Milestone 2 Task 2 tests: CPU audio envelopes (mute/duck + Review Focus #2 sub-40ms clamp),
20ms waveform crossfade splice, zero-reencode HEVC/10-bit HDR/48&72fps stream-copy (Review Focus #3),
and stacks.py audio-only fast path & stale ai_audio_only bypass vs CPU duck (Review Focus #5)."""

import datetime
import json
import os
import shutil
import tempfile
import unittest
from dataclasses import asdict
from unittest import mock

import av
import torch

from tests.continuity_support import enable_comfy_cpu

enable_comfy_cpu()

from comfy_api.latest._input_impl.video_types import video_stream_color_space  # noqa: E402
from h3_continuity import media, patches, stacks, store, timeline as rules, timing  # noqa: E402

from .helpers import box, document  # noqa: E402
from .test_partial_video import coded  # noqa: E402

SIZE = 32
RATE = 32000


def _make_latents(frames, h=2, w=2):
    grid = frames
    if grid < 5 or (grid - 5) % 17 != 0:
        grid = 5 + 17 * max(0, (grid - 5 + 16) // 17)
    tokens = timing.tokens_for_frames(grid)
    ticks = timing.ticks_for_frames(grid)
    return (
        torch.zeros((1, 24, tokens, h, w), dtype=torch.float32),
        torch.zeros((1, 32, 2, ticks), dtype=torch.float32),
    )


def _write_seg(
    folder,
    stem,
    images,
    waveform,
    *,
    created,
    sr=RATE,
    fps=24,
    codec="H.264",
    color_space="sRGB",
    index=1,
    box_id="a",
    context_frames=0,
    played=None,
):
    frame_count = images.shape[0]
    played_f = frame_count if played is None else played
    total_f = context_frames + played_f
    entry = {
        "index": index,
        "stem": stem,
        "frames": total_f,
        "context_frames": context_frames,
        "audio_sample_rate": sr,
        "created": created,
        "video": {
            "file": stem + ".mp4",
            "frames": frame_count,
            "fps": fps,
            "width": images.shape[2],
            "height": images.shape[1],
            "color_space": color_space,
            "codec": codec,
        },
        "timeline": {"box": box_id},
    }
    if played is not None:
        entry["played"] = played
    media.write_segment_video(
        os.path.join(folder, entry["video"]["file"]),
        images,
        fps,
        16,
        audio=(waveform, sr) if waveform is not None else None,
        color_space=color_space,
        codec=codec,
    )
    v_lat, a_lat = _make_latents(max(5, total_f))
    store.save_segment(folder, entry, v_lat, a_lat, waveform)
    return entry


def _inspect_video(path):
    with av.open(path) as container:
        vs = container.streams.video[0]
        vc = vs.codec_context
        packets = [(p.pts, p.dts, p.duration, str(p.time_base)) for p in container.demux(vs) if p.size]
        audio_streams = len(container.streams.audio)
        return {
            "codec": vc.name,
            "codec_tag": vs.codec_tag,
            "pix_fmt": vc.pix_fmt,
            "average_rate": vs.average_rate,
            "color_space": video_stream_color_space(vs),
            "color_primaries": vc.color_primaries,
            "color_trc": vc.color_trc,
            "colorspace": vc.colorspace,
            "packets": packets,
            "audio_streams": audio_streams,
        }


class M2AudioAndStacksTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.mkdtemp(prefix="h3c-m2-audio-")

    def tearDown(self):
        shutil.rmtree(self.folder, ignore_errors=True)

    # ------------------------------------------------------------------
    # 1. Mute & duck envelopes: 20ms cosine ramps + bit-identical outside
    # ------------------------------------------------------------------
    def test_mute_and_duck_envelope_20ms_cosine_and_bit_identical_outside(self):
        sr = 32000
        base = torch.full((2, sr * 2), 0.5, dtype=torch.float32)
        base_orig = base.clone()
        muted = media.apply_gain_envelope(base, sr, 16000, 48000, 0.0, ramp_seconds=0.020)
        # Input tensor is never mutated in place.
        self.assertTrue(torch.equal(base, base_orig))
        self.assertTrue(torch.equal(muted[:, :16000], base[:, :16000]))
        self.assertTrue(torch.equal(muted[:, 48000:], base[:, 48000:]))
        self.assertEqual(float(muted[:, 16640:47360].abs().max()), 0.0)
        self.assertLess(float(muted[0, 16000:16641].diff().abs().max()), 0.01)
        self.assertLess(float(muted[0, 47359:48001].diff().abs().max()), 0.01)

        duck_gain = 10 ** (-12.0 / 20.0)
        ducked = media.apply_gain_envelope(base, sr, 16000, 48000, duck_gain)
        self.assertTrue(torch.equal(ducked[:, :16000], base[:, :16000]))
        self.assertTrue(torch.equal(ducked[:, 48000:], base[:, 48000:]))
        self.assertAlmostEqual(float(ducked[0, 32000]), 0.5 * duck_gain, places=5)

        # Positive gain (+6 dB) also ramps smoothly from 1.0 -> gain -> 1.0.
        boost_gain = 10 ** (6.0 / 20.0)
        boosted = media.apply_gain_envelope(base, sr, 16000, 48000, boost_gain, ramp_seconds=0.020)
        self.assertTrue(torch.equal(boosted[:, :16000], base[:, :16000]))
        self.assertTrue(torch.equal(boosted[:, 48000:], base[:, 48000:]))
        self.assertAlmostEqual(float(boosted[0, 32000]), 0.5 * boost_gain, places=5)
        self.assertLess(float(boosted[0, 15999:16641].diff().abs().max()), 0.01)

    # ------------------------------------------------------------------
    # 2. Review Focus #2: sub-40ms ramp clamp without bleed
    # ------------------------------------------------------------------
    def test_cpu_ramp_clamps_on_sub_40ms_span_without_bleed(self):
        # Review Focus #2: 10ms span (320 samples @ 32kHz) < 2 * 20ms (1280 samples)
        base = torch.ones((2, 4000), dtype=torch.float32)
        out = media.apply_gain_envelope(base, 32000, 1000, 1320, 0.0, ramp_seconds=0.020)
        self.assertTrue(torch.equal(out[:, :1000], base[:, :1000]))
        self.assertTrue(torch.equal(out[:, 1320:], base[:, 1320:]))
        self.assertTrue(0.0 <= float(out.min()) and float(out.max()) <= 1.0)
        # Symmetry: midpoint dips down near 0.0 and ramps smoothly back up.
        self.assertLess(float(out[0, 1159]), 0.05)
        self.assertLess(float(out[0, 1160]), 0.05)

        # Odd-length sub-40ms span (321 samples): 160 fall + 1 exact midpoint + 160 rise.
        out_odd = media.apply_gain_envelope(base, 32000, 1000, 1321, 0.0, ramp_seconds=0.020)
        self.assertTrue(torch.equal(out_odd[:, :1000], base[:, :1000]))
        self.assertTrue(torch.equal(out_odd[:, 1321:], base[:, 1321:]))
        self.assertEqual(float(out_odd[0, 1160]), 0.0)

        # Empty/inverted span leaves waveform bit-identical.
        out_empty = media.apply_gain_envelope(base, 32000, 1000, 1000, 0.0, ramp_seconds=0.020)
        self.assertTrue(torch.equal(out_empty, base))

    # ------------------------------------------------------------------
    # 3. 20ms crossfade splice + clamping + resampling + channel/length match
    # ------------------------------------------------------------------
    def test_splice_audio_range_20ms_crossfade_preserves_outside_bit_identically(self):
        sr = 32000
        base = torch.full((2, sr * 2), 0.25, dtype=torch.float32)
        patch = torch.full((2, sr * 2), -0.75, dtype=torch.float32)
        out = media.splice_audio_range(base, patch, sr, 16000, 48000, crossfade_seconds=0.020)
        self.assertTrue(torch.equal(out[:, :16000], base[:, :16000]))
        self.assertTrue(torch.equal(out[:, 48000:], base[:, 48000:]))
        self.assertTrue(torch.allclose(out[:, 16640:47360], patch[:, 16640:47360]))
        self.assertLess(float(out[0, 15999:16641].diff().abs().max()), 0.02)
        self.assertLess(float(out[0, 47359:48001].diff().abs().max()), 0.02)

        # Clamp crossfade_seconds into [0.015, 0.025] when > 0.
        out_lo = media.splice_audio_range(base, patch, sr, 16000, 48000, crossfade_seconds=0.002)
        # 0.015 * 32000 = 480 samples -> 16000+480=16480 reaches full patch; 16200 is still mid-crossfade.
        self.assertTrue(torch.allclose(out_lo[:, 16480:47520], patch[:, 16480:47520]))
        self.assertGreater(float(out_lo[0, 16200]), -0.70)

        out_hi = media.splice_audio_range(base, patch, sr, 16000, 48000, crossfade_seconds=0.200)
        # 0.025 * 32000 = 800 samples -> 16000+800=16800 reaches full patch; 16700 is still mid-crossfade.
        self.assertTrue(torch.allclose(out_hi[:, 16800:47200], patch[:, 16800:47200]))
        self.assertGreater(float(out_hi[0, 16700]), -0.74)

        # crossfade_seconds <= 0 disables crossfade (hard splice).
        out_hard = media.splice_audio_range(base, patch, sr, 16000, 48000, crossfade_seconds=0.0)
        self.assertTrue(torch.equal(out_hard[:, :16000], base[:, :16000]))
        self.assertTrue(torch.equal(out_hard[:, 16000:48000], patch[:, 16000:48000]))
        self.assertTrue(torch.equal(out_hard[:, 48000:], base[:, 48000:]))

        # Different sample rate (24kHz mono patch -> 32kHz stereo base) resamples and matches channels/length.
        patch_24k_mono = torch.full((1, 24000 * 2), -0.5, dtype=torch.float32)
        out_rs = media.splice_audio_range(
            base, patch_24k_mono, sr, 16000, 48000, crossfade_seconds=0.020, patch_sample_rate=24000
        )
        self.assertEqual(tuple(out_rs.shape), tuple(base.shape))
        self.assertTrue(torch.equal(out_rs[:, :16000], base[:, :16000]))
        self.assertTrue(torch.equal(out_rs[:, 48000:], base[:, 48000:]))
        self.assertTrue(torch.allclose(out_rs[:, 17000:47000], torch.full((2, 30000), -0.5), atol=1e-2))

        # Full-range edge-aligned splice [0, total) replaces entire clip without bleeding base at edges.
        out_full = media.splice_audio_range(base, patch, sr, 0, sr * 2, crossfade_seconds=0.020)
        self.assertTrue(torch.allclose(out_full, patch))

    # ------------------------------------------------------------------
    # 4. Review Focus #3: HEVC hvc1 10-bit HDR 48fps & 72fps stream-copy
    # ------------------------------------------------------------------
    def test_stream_copy_preserves_hevc_hdr_and_48fps_timestamps(self):
        for fps in (48, 72):
            src = os.path.join(self.folder, f"src_{fps}.mp4")
            dst = os.path.join(self.folder, f"dst_{fps}.mp4")
            n_frames = fps  # 1 second of video
            imgs = torch.rand((n_frames, SIZE, SIZE, 3), dtype=torch.float32)
            orig_audio = (torch.full((2, RATE), 0.25, dtype=torch.float32), RATE)
            new_audio = (torch.full((2, RATE), -0.15, dtype=torch.float32), RATE)
            media.write_segment_video(src, imgs, fps, 16, audio=orig_audio, color_space="HDR", codec="HEVC")

            with mock.patch.object(av.VideoFrame, "from_ndarray", side_effect=AssertionError("must not re-encode")):
                meta = media.stream_copy_video_with_audio(src, dst, new_audio)

            self.assertEqual(meta["codec"], "HEVC")
            self.assertEqual(meta["width"], SIZE)
            self.assertEqual(meta["height"], SIZE)
            self.assertEqual(meta["fps"], fps)
            self.assertEqual(meta["frames"], n_frames)
            self.assertEqual(meta["color_space"], "HDR")

            src_info = _inspect_video(src)
            dst_info = _inspect_video(dst)
            self.assertEqual(dst_info["codec"], "hevc")
            self.assertEqual(dst_info["codec_tag"], "hvc1")
            self.assertEqual(dst_info["pix_fmt"], "yuv420p10le")
            self.assertEqual(dst_info["color_space"], "HDR")
            self.assertEqual(dst_info["color_primaries"], src_info["color_primaries"])
            self.assertEqual(dst_info["color_trc"], src_info["color_trc"])
            self.assertEqual(dst_info["colorspace"], src_info["colorspace"])
            self.assertEqual(dst_info["average_rate"], fps)
            self.assertEqual(dst_info["packets"], src_info["packets"])
            self.assertEqual(dst_info["audio_streams"], 1)
            self.assertEqual(media._signature(dst), media._signature(src))

        # Audio=None produces a video-only stream-copied MP4 with zero audio streams.
        dst_no_audio = os.path.join(self.folder, "dst_no_audio.mp4")
        meta_na = media.stream_copy_video_with_audio(os.path.join(self.folder, "src_48.mp4"), dst_no_audio, None)
        self.assertEqual(meta_na["frames"], 48)
        self.assertEqual(_inspect_video(dst_no_audio)["audio_streams"], 0)

        # End-to-end: 48fps 10-bit HDR HEVC clip with CPU duck builds stack@a via zero-reencode stream-copy
        # and packet-copies into full_video.mp4 with zero re-encoding.
        hdr_wave = torch.full((2, RATE), 0.5, dtype=torch.float32)
        hdr_entry = _write_seg(
            self.folder, "seg_hdr", torch.rand((48, SIZE, SIZE, 3), dtype=torch.float32), hdr_wave,
            created="2026-11-30T11:00:00", sr=RATE, fps=48, codec="HEVC", color_space="HDR",
            index=1, box_id="a", played=24,
        )
        hdr_manifest = {"version": 1, "name": "seq_hdr", "segments": [hdr_entry], "patches": [], "takes": []}
        tl_hdr = rules.parse(json.dumps(document([
            box("a", 24, "HDR.", cut=True, exact=True, patches=[
                {"id": "p_hdr_duck", "kind": "audio_patch", "in_frame": 4, "out_frame": 20, "audio_mode": "duck", "gain_db": -12.0}
            ])
        ], requires=[patches.FEATURE])))
        with mock.patch.object(av.VideoFrame, "from_ndarray", side_effect=AssertionError("HDR stack must not re-encode")):
            hdr_view, _ = stacks.substitute(self.folder, tl_hdr, hdr_manifest, 1, 16)
        hdr_stack_path = os.path.join(self.folder, hdr_view["segments"][0]["video"]["file"])
        hdr_src_path = os.path.join(self.folder, hdr_entry["video"]["file"])
        self.assertEqual(_inspect_video(hdr_stack_path)["packets"], _inspect_video(hdr_src_path)["packets"])
        full_path = os.path.join(self.folder, "full_hdr.mp4")
        written, note = media.build_full_video(full_path, [hdr_stack_path], (hdr_wave, RATE), 16)
        self.assertEqual(written, full_path)
        self.assertNotIn("re-encoded", note)

    # ------------------------------------------------------------------
    # 5. Review Focus #5: audio-only fast path, fingerprinting, stale ai_audio_only vs CPU duck, & trim order
    # ------------------------------------------------------------------
    def test_stacks_audio_only_fast_path_and_stale_ai_audio_bypass_vs_cpu_duck(self):
        t1_id = "2026-11-30T10:00:01"
        t2_id = "2026-11-30T10:05:01"
        n_frames = 48  # 2.0s @ 24fps
        wave_t1 = torch.full((2, timing.sample_at_frame(n_frames, RATE)), 0.5, dtype=torch.float32)
        wave_t2 = torch.full((2, timing.sample_at_frame(n_frames, RATE)), 0.4, dtype=torch.float32)
        t1 = _write_seg(self.folder, "seg_0001", coded(n_frames, 0, SIZE), wave_t1, created=t1_id, index=1, box_id="a")
        manifest_t1 = {"version": 1, "name": "seq_m2", "segments": [t1], "patches": [], "takes": []}
        store.write_manifest(self.folder, manifest_t1)

        def _tl_with_patches(patch_list, *, trim_in=0, trim_out=None):
            kw = {"cut": True, "exact": True, "patches": patch_list}
            if trim_in:
                kw["trim_in"] = trim_in
            if trim_out is not None:
                kw["trim_out"] = trim_out
            return rules.parse(json.dumps(document([box("a", n_frames, "Clip.", **kw)], requires=[patches.FEATURE])))

        # 1. Clip with ONLY CPU duck uses media.stream_copy_video_with_audio (zero video frame re-encode)
        #    and changing gain_db invalidates stacks.sources().
        tl_duck12 = _tl_with_patches([
            {"id": "p_duck", "kind": "audio_patch", "in_frame": 12, "out_frame": 36, "audio_mode": "duck", "gain_db": -12.0}
        ])
        tl_duck6 = _tl_with_patches([
            {"id": "p_duck", "kind": "audio_patch", "in_frame": 12, "out_frame": 36, "audio_mode": "duck", "gain_db": -6.0}
        ])
        tl_mute = _tl_with_patches([
            {"id": "p_duck", "kind": "audio_patch", "in_frame": 12, "out_frame": 36, "audio_mode": "mute"}
        ])

        sig12 = stacks.sources(self.folder, tl_duck12, 0, t1, manifest=manifest_t1)
        sig6 = stacks.sources(self.folder, tl_duck6, 0, t1, manifest=manifest_t1)
        sig_mute = stacks.sources(self.folder, tl_mute, 0, t1, manifest=manifest_t1)
        self.assertIsNotNone(sig12)
        self.assertNotEqual(sig12, sig6)
        self.assertNotEqual(sig12, sig_mute)
        # Also invalidates even when manifest is omitted for CPU-only audio patches.
        self.assertNotEqual(
            stacks.sources(self.folder, tl_duck12, 0, t1),
            stacks.sources(self.folder, tl_duck6, 0, t1),
        )

        with mock.patch.object(
            media, "stream_copy_video_with_audio", wraps=media.stream_copy_video_with_audio
        ) as spy_copy, mock.patch.object(
            av.VideoFrame, "from_ndarray", side_effect=AssertionError("audio-only fast path must not re-encode video")
        ):
            view, notes = stacks.substitute(self.folder, tl_duck12, manifest_t1, 1, 16)
        self.assertEqual(notes, [])
        self.assertEqual(spy_copy.call_count, 1)
        stack_entry = view["segments"][0]
        self.assertEqual(stack_entry["stack"], "a")
        w_out = store.load_waveform(self.folder, stack_entry)
        s0, s1 = timing.sample_at_frame(12, RATE), timing.sample_at_frame(36, RATE)
        self.assertTrue(torch.equal(w_out[:, :s0], wave_t1[:, :s0]))
        self.assertTrue(torch.equal(w_out[:, s1:], wave_t1[:, s1:]))
        self.assertAlmostEqual(float(w_out[0, (s0 + s1) // 2]), 0.5 * (10 ** (-12.0 / 20.0)), places=5)

        # 2. Active non-stale ai_audio_only on continuing clip (context_frames > 0) splices past context_frames
        #    and also takes the zero-reencode stream-copy path.
        ctx_f = 12
        cont_wave_base = torch.cat([
            torch.full((2, timing.sample_at_frame(ctx_f, RATE)), 0.1, dtype=torch.float32),
            torch.full((2, timing.sample_at_frame(n_frames, RATE)), 0.5, dtype=torch.float32),
        ], dim=1)
        cont_t1 = _write_seg(
            self.folder, "seg_0001", coded(n_frames, 0, SIZE), cont_wave_base,
            created=t1_id, index=1, box_id="a", context_frames=ctx_f, played=n_frames,
        )
        ai_patch_wave = torch.cat([
            torch.full((2, timing.sample_at_frame(ctx_f, RATE)), -0.9, dtype=torch.float32),
            torch.full((2, timing.sample_at_frame(n_frames, RATE)), -0.6, dtype=torch.float32),
        ], dim=1)
        v_lat, a_lat = _make_latents(ctx_f + n_frames)
        p_ai_entry = {
            "patch": "p_ai",
            "box": "a",
            "stem": "patch@p_ai",
            "frames": ctx_f + n_frames,
            "context_frames": ctx_f,
            "base_take": t1_id,
            "video": None,
            "audio_sample_rate": RATE,
            "created": "2026-11-30T10:01:00",
            "timeline": {"patch": "p_ai", "box": "a", "base_take": t1_id},
        }
        store.save_segment(self.folder, p_ai_entry, v_lat, a_lat, ai_patch_wave)
        manifest_ai = {"version": 1, "name": "seq_m2", "segments": [cont_t1], "patches": [p_ai_entry], "takes": []}

        tl_ai_and_duck = _tl_with_patches([
            {"id": "p_ai", "kind": "audio_patch", "in_frame": 6, "out_frame": 20, "audio_mode": "ai_audio_only"},
            {"id": "p_duck", "kind": "audio_patch", "in_frame": 28, "out_frame": 42, "audio_mode": "duck", "gain_db": -12.0},
        ])
        with mock.patch.object(
            media, "stream_copy_video_with_audio", wraps=media.stream_copy_video_with_audio
        ) as spy_ai, mock.patch.object(
            av.VideoFrame, "from_ndarray", side_effect=AssertionError("ai_audio_only fast path must not re-encode video")
        ):
            view_ai, _ = stacks.substitute(self.folder, tl_ai_and_duck, manifest_ai, 1, 16)
        self.assertEqual(spy_ai.call_count, 1)
        stack_ai = view_ai["segments"][0]
        self.assertEqual(stack_ai["context_frames"], ctx_f)
        self.assertEqual(stack_ai["frames"], ctx_f + n_frames)
        self.assertEqual(stack_ai["played"], n_frames)
        w_ai = store.load_waveform(self.folder, stack_ai)
        ctx_s = timing.sample_at_frame(ctx_f, RATE)
        # Carried audio prefix is preserved at [0 : ctx_s].
        self.assertTrue(torch.allclose(w_ai[:, :ctx_s], torch.full((2, ctx_s), 0.1)))
        w_played = w_ai[:, ctx_s:]
        a0, a1 = timing.sample_at_frame(6, RATE), timing.sample_at_frame(20, RATE)
        d0, d1 = timing.sample_at_frame(28, RATE), timing.sample_at_frame(42, RATE)
        # Outside both spans: untouched base played level 0.5 (not context level 0.1!).
        self.assertTrue(torch.allclose(w_played[:, :a0], torch.full((2, a0), 0.5)))
        # Middle of ai_audio_only span: patch played level -0.6 (not patch context level -0.9!).
        self.assertAlmostEqual(float(w_played[0, (a0 + a1) // 2]), -0.6, places=4)
        # Middle of duck span: base level 0.5 ducked by -12 dB.
        self.assertAlmostEqual(float(w_played[0, (d0 + d1) // 2]), 0.5 * (10 ** (-12.0 / 20.0)), places=5)

        # 3. Switching base take T1 -> T2 skips stale ai_audio_only (base_take="T1") while keeping CPU duck active.
        t2 = _write_seg(self.folder, "seg_0001", coded(n_frames, 1, SIZE), wave_t2, created=t2_id, index=1, box_id="a")
        manifest_t2 = {"version": 1, "name": "seq_m2", "segments": [t2], "patches": [p_ai_entry], "takes": []}
        with mock.patch.object(
            av.VideoFrame, "from_ndarray", side_effect=AssertionError("stale ai + cpu duck must still stream-copy")
        ):
            view_t2, _ = stacks.substitute(self.folder, tl_ai_and_duck, manifest_t2, 1, 16)
        w_t2 = store.load_waveform(self.folder, view_t2["segments"][0])
        # Stale ai_audio_only [6, 20) was skipped -> stays at T2 base level 0.4!
        self.assertTrue(torch.allclose(w_t2[:, :d0], torch.full((2, d0), 0.4)))
        # CPU duck [28, 42) stays active on T2!
        self.assertAlmostEqual(float(w_t2[0, (d0 + d1) // 2]), 0.4 * (10 ** (-12.0 / 20.0)), places=5)
        self.assertTrue(torch.allclose(w_t2[:, d1:], torch.full((2, w_t2.shape[1] - d1), 0.4)))

        # Direct stacks._sound call also skips stale ai_audio_only while applying CPU duck.
        direct = stacks._sound(
            self.folder,
            "a",
            None,
            {"a": t2},
            n_frames,
            patch_spans=[
                {"patch": {"id": "p_ai", "kind": "audio_patch", "in_frame": 6, "out_frame": 20, "audio_mode": "ai_audio_only"}, "entry": p_ai_entry},
                {"patch": {"id": "p_duck", "kind": "audio_patch", "in_frame": 28, "out_frame": 42, "audio_mode": "duck", "gain_db": -12.0}, "entry": None},
            ],
        )
        self.assertIsNotNone(direct)
        dw, _ = direct
        self.assertTrue(torch.allclose(dw[:, :d0], torch.full((2, d0), 0.4)))
        self.assertAlmostEqual(float(dw[0, (d0 + d1) // 2]), 0.4 * (10 ** (-12.0 / 20.0)), places=5)

        # 4. CPU mute/duck runs in base clip-local coordinates BEFORE [trim_in : trim_out] slicing.
        #    Patch [6, 24) straddles trim_in=12 -> sample 0 of trimmed output [12, 36) is ALREADY muted (0.0),
        #    and ramp-up happens before frame 24 (trimmed frame 12).
        trimmed = stacks._sound(
            self.folder,
            "a",
            None,
            {"a": t2},
            n_frames,
            patch_spans=[
                {"patch": {"id": "p_mute", "kind": "audio_patch", "in_frame": 6, "out_frame": 24, "audio_mode": "mute"}, "entry": None},
            ],
            trim=(12, 36),
        )
        self.assertIsNotNone(trimmed)
        tw, _ = trimmed
        self.assertEqual(tw.shape[1], timing.sample_at_frame(24, RATE))
        # At trimmed sample 0 (base frame 12, well inside [6, 24) past the 20ms fall at frame 6), audio is already 0.0!
        self.assertEqual(float(tw[:, :100].abs().max()), 0.0)
        # After base frame 24 (trimmed frame 12 = sample 16000), audio is untouched base level 0.4.
        self.assertTrue(torch.allclose(tw[:, timing.sample_at_frame(12, RATE):], torch.full((2, timing.sample_at_frame(12, RATE)), 0.4)))

    # ------------------------------------------------------------------
    # 6. Regression (Important #1): audio-only fast path caps longer source and falls back on short source
    # ------------------------------------------------------------------
    def test_audio_only_fast_path_caps_long_source_and_falls_back_on_short_source(self):
        sr = 8000
        # Case A: source video has 36 frames while clip visible length is 22 -> stream-copy must cap at 22 packets.
        long_id = "2026-11-30T12:00:01"
        long_wave = torch.full((2, timing.sample_at_frame(36, sr)), 0.4, dtype=torch.float32)
        long_entry = _write_seg(
            self.folder, "seg_long", coded(36, 0, SIZE), long_wave,
            created=long_id, sr=sr, fps=24, index=1, box_id="a", played=22,
        )
        m_long = {"version": 1, "name": "seq_cap", "segments": [long_entry], "patches": [], "takes": []}
        tl_long = rules.parse(json.dumps(document([
            box("a", 22, "Exact.", cut=True, exact=True, patches=[
                {"id": "p_duck", "kind": "audio_patch", "in_frame": 4, "out_frame": 18, "audio_mode": "duck", "gain_db": -12.0}
            ])
        ], requires=[patches.FEATURE])))
        with mock.patch.object(
            media, "stream_copy_video_with_audio", wraps=media.stream_copy_video_with_audio
        ) as spy_copy, mock.patch.object(
            av.VideoFrame, "from_ndarray", side_effect=AssertionError("long source must still stream-copy")
        ):
            view_long, _ = stacks.substitute(self.folder, tl_long, m_long, 1, 16)
        self.assertEqual(spy_copy.call_count, 1)
        self.assertEqual(spy_copy.call_args.kwargs.get("max_frames"), 22)
        stack_long = view_long["segments"][0]
        self.assertEqual(stack_long["video"]["frames"], 22)
        self.assertEqual(len(_inspect_video(os.path.join(self.folder, stack_long["video"]["file"]))["packets"]), 22)

        # Case B: source video has fewer frames (14) than visible (22) -> must NOT truncate via stream-copy;
        # falls back to frame decode/tail-repeat producing exactly 22 frames.
        short_id = "2026-11-30T12:05:01"
        short_wave = torch.full((2, timing.sample_at_frame(14, sr)), 0.3, dtype=torch.float32)
        short_entry = _write_seg(
            self.folder, "seg_short", coded(14, 1, SIZE), short_wave,
            created=short_id, sr=sr, fps=24, index=1, box_id="b", played=14,
        )
        m_short = {"version": 1, "name": "seq_cap", "segments": [short_entry], "patches": [], "takes": []}
        tl_short = rules.parse(json.dumps(document([
            box("b", 22, "Short src.", cut=True, exact=True, source_take=short_id)
        ], requires=[patches.FEATURE])))
        with mock.patch.object(
            media, "stream_copy_video_with_audio", side_effect=AssertionError("short source must fall back to tail-repeat")
        ):
            view_short, _ = stacks.substitute(self.folder, tl_short, m_short, 1, 16)
        stack_short = view_short["segments"][0]
        self.assertEqual(stack_short["video"]["frames"], 22)
        self.assertEqual(len(_inspect_video(os.path.join(self.folder, stack_short["video"]["file"]))["packets"]), 22)

    # ------------------------------------------------------------------
    # 7. Regression (Important #2 & Minor #2): windowed continuing AudioPatchWindow & defensive guards
    # ------------------------------------------------------------------
    def test_windowed_continuing_audio_window_origin_and_defensive_guards(self):
        sr = 8000
        base_ctx = 39
        played = 360
        total_l = base_ctx + played
        win = patches.compute_audio_tick_window(played, base_ctx, 200, 260, timing.ticks_for_frames(total_l))
        self.assertFalse(win.is_full_clip)
        win_dict = asdict(win)
        self.assertNotIn("context_frames", win_dict)

        base_id = "2026-11-30T13:00:01"
        base_wave = torch.cat([
            torch.full((2, timing.sample_at_frame(base_ctx, sr)), 0.1, dtype=torch.float32),
            torch.full((2, timing.sample_at_frame(played, sr)), 0.5, dtype=torch.float32),
        ], dim=1)
        v_lat, a_lat = _make_latents(total_l)
        base_entry = {
            "index": 1,
            "stem": "seg_cont",
            "frames": total_l,
            "context_frames": base_ctx,
            "played": played,
            "audio_sample_rate": sr,
            "created": base_id,
            "video": {"file": "seg_cont.mp4", "frames": played, "fps": 24, "width": SIZE, "height": SIZE},
            "timeline": {"box": "a"},
        }
        store.save_segment(self.folder, base_entry, v_lat, a_lat, base_wave)

        # Build windowed patch waveform starting at win.output_start_l with sentinel -0.1 outside [in_l, out_l)
        # and -0.6 strictly inside [base_ctx + 200, base_ctx + 260).
        p_wave = torch.full((2, timing.sample_at_frame(win.run_frames, sr)), -0.1, dtype=torch.float32)
        rel_in_f = (base_ctx + 200) - win.output_start_l
        rel_out_f = (base_ctx + 260) - win.output_start_l
        p_wave[:, timing.sample_at_frame(rel_in_f, sr):timing.sample_at_frame(rel_out_f, sr)] = -0.6
        pv_lat, pa_lat = _make_latents(win.run_frames)
        p_entry = {
            "patch": "p_win_aud",
            "box": "a",
            "stem": "patch@p_win_aud",
            "frames": win.run_frames,
            "context_frames": max(0, base_ctx - win.output_start_l),
            "base_take": base_id,
            "video": None,
            "audio_sample_rate": sr,
            "created": "2026-11-30T13:01:00",
            "audio_window": win_dict,
            "timeline": {"patch": "p_win_aud", "box": "a", "base_take": base_id},
        }
        store.save_segment(self.folder, p_entry, pv_lat, pa_lat, p_wave)

        res = stacks._sound(
            self.folder,
            "a",
            None,
            {"a": base_entry},
            played,
            patch_spans=[
                {"patch": {"id": "p_win_aud", "kind": "audio_patch", "in_frame": 200, "out_frame": 260, "audio_mode": "ai_audio_only"}, "entry": p_entry}
            ],
        )
        self.assertIsNotNone(res)
        out_w, out_sr = res
        self.assertEqual(out_sr, sr)
        s0 = timing.sample_at_frame(200, sr)
        s1 = timing.sample_at_frame(260, sr)
        xf = round(0.020 * sr)
        self.assertTrue(torch.equal(out_w[:, :s0], torch.full((2, s0), 0.5)))
        self.assertTrue(torch.equal(out_w[:, s1:], torch.full((2, out_w.shape[1] - s1), 0.5)))
        # Entire interior [s0 + xf, s1 - xf) must match -0.6 (zero base_ctx frame shift!).
        self.assertTrue(torch.allclose(out_w[:, s0 + xf:s1 - xf], torch.full((2, s1 - s0 - 2 * xf), -0.6), atol=1e-4))

        # Minor #2 defensive guards: 0-channel patch with SR mismatch & stream_copy with sample_rate=0.
        empty_ch = torch.zeros((0, 1000), dtype=torch.float32)
        base_2ch = torch.full((2, 2000), 0.25, dtype=torch.float32)
        spliced_empty = media.splice_audio_range(base_2ch, empty_ch, 16000, 400, 1600, patch_sample_rate=8000)
        self.assertEqual(tuple(spliced_empty.shape), (2, 2000))
        self.assertTrue(torch.equal(spliced_empty[:, :400], base_2ch[:, :400]))

        src_mp4 = os.path.join(self.folder, "guard_src.mp4")
        dst_mp4 = os.path.join(self.folder, "guard_dst.mp4")
        media.write_segment_video(src_mp4, coded(10, 0, SIZE), 24, 16)
        meta_zero_sr = media.stream_copy_video_with_audio(src_mp4, dst_mp4, (base_2ch, 0))
        self.assertEqual(meta_zero_sr["frames"], 10)
        self.assertEqual(_inspect_video(dst_mp4)["audio_streams"], 0)

    # ------------------------------------------------------------------
    # Final Review I4: apply_gain_envelope skips edge ramps at s0==0 / s1==total
    # ------------------------------------------------------------------
    def test_final_review_i4_apply_gain_envelope_zero_unmuted_burst_at_clip_edges(self):
        sr = 32000
        total = sr * 2  # 64000 samples (2s)
        base = torch.full((2, total), 0.5, dtype=torch.float32)
        r = round(0.020 * sr)  # 640 samples

        # 1. Full-clip mute [0, total): every sample is strictly 0.0 (zero 20ms burst at either edge)
        full_mute = media.apply_gain_envelope(base, sr, 0, total, 0.0, ramp_seconds=0.020)
        self.assertEqual(float(full_mute.abs().max()), 0.0)

        # 2. Start-aligned mute [0, 32000): sample 0 is 0.0 (no entry ramp), smooth 20ms rise at 32000, bit-identical after
        start_mute = media.apply_gain_envelope(base, sr, 0, 32000, 0.0, ramp_seconds=0.020)
        self.assertEqual(float(start_mute[:, :32000 - r].abs().max()), 0.0)
        self.assertGreater(float(start_mute[0, 32000 - 1]), 0.45)
        self.assertLess(float(start_mute[0, 32000 - r - 1:32001].diff().abs().max()), 0.01)
        self.assertTrue(torch.equal(start_mute[:, 32000:], base[:, 32000:]))

        # 3. End-aligned mute [32000, total): bit-identical before 32000, smooth 20ms fall at 32000, last sample is 0.0
        end_mute = media.apply_gain_envelope(base, sr, 32000, total, 0.0, ramp_seconds=0.020)
        self.assertTrue(torch.equal(end_mute[:, :32000], base[:, :32000]))
        self.assertLess(float(end_mute[0, 31999:32000 + r + 1].diff().abs().max()), 0.01)
        self.assertEqual(float(end_mute[:, 32000 + r:].abs().max()), 0.0)

    def test_overlapping_visual_and_audio_patches_composite_and_flatten_deterministically(self):
        from h3_continuity import flatten

        frames = 39  # 12 video tokens, 65 audio ticks
        v_tokens = timing.tokens_for_frames(frames)
        a_ticks = timing.ticks_for_frames(frames)
        n_samples = timing.sample_at_frame(frames, RATE)

        base_imgs = coded(frames, 0, SIZE)
        base_wave = torch.full((2, n_samples), 0.5, dtype=torch.float32)
        base_v_lat = torch.full((1, 24, v_tokens, 2, 2), 1.0, dtype=torch.float32)
        base_a_lat = torch.full((1, 32, 2, a_ticks), 1.0, dtype=torch.float32)
        base_entry = _write_seg(
            self.folder, "seg_0001", base_imgs, base_wave,
            created="2026-11-30T12:00:00", sr=RATE, fps=24, index=1, box_id="a", played=frames,
        )
        store.save_segment(self.folder, base_entry, base_v_lat, base_a_lat, base_wave)

        # Full-clip unfaded visual patch (keep_original) with distinct video pixels (channel 1) and video latents (2.0)
        vis_imgs = coded(frames, 1, SIZE)
        vis_v_lat = torch.full((1, 24, v_tokens, 2, 2), 2.0, dtype=torch.float32)
        vis_a_lat = torch.full((1, 32, 2, a_ticks), 9.0, dtype=torch.float32)
        vis_entry = _write_seg(
            self.folder, "patch@p_vis", vis_imgs, base_wave,
            created="2026-11-30T12:01:00", sr=RATE, fps=24, played=frames,
        )
        vis_entry["patch"] = "p_vis"
        vis_entry["base_take"] = base_entry["created"]
        vis_entry["patch_window"] = {"is_full_clip": True}
        store.save_segment(self.folder, vis_entry, vis_v_lat, vis_a_lat, base_wave)

        # Full-clip unfaded ai_audio_only patch with distinct audio waveform (-0.25) and audio latents (3.0)
        aud_wave = torch.full((2, n_samples), -0.25, dtype=torch.float32)
        aud_v_lat = torch.full((1, 24, v_tokens, 2, 2), 8.0, dtype=torch.float32)
        aud_a_lat = torch.full((1, 32, 2, a_ticks), 3.0, dtype=torch.float32)
        aud_entry = _write_seg(
            self.folder, "patch@p_aud", base_imgs, aud_wave,
            created="2026-11-30T12:02:00", sr=RATE, fps=24, played=frames,
        )
        aud_entry["patch"] = "p_aud"
        aud_entry["base_take"] = base_entry["created"]
        aud_entry["audio_window"] = {"is_full_clip": True}
        store.save_segment(self.folder, aud_entry, aud_v_lat, aud_a_lat, aud_wave)

        manifest = {
            "version": 1,
            "name": "seq_coexist",
            "segments": [base_entry],
            "patches": [vis_entry, aud_entry],
            "takes": [],
        }
        store.write_manifest(self.folder, manifest)

        # 1. Compositing full-clip visual (keep_original) + overlapping CPU mute uses single-pass video stream-copy
        # while applying the mute envelope to the audio stream.
        tl_mute = rules.parse(json.dumps(document([
            box("a", frames, "Coexist.", cut=True, exact=True, patches=[
                {"id": "p_vis", "kind": "ai_chunk", "in_frame": 5, "out_frame": 30, "fade_in": 0, "fade_out": 0, "audio_mode": "keep_original"},
                {"id": "p_mute", "kind": "audio_patch", "in_frame": 10, "out_frame": 25, "audio_mode": "mute"},
            ])
        ], requires=[patches.FEATURE])))
        with mock.patch.object(av.VideoFrame, "from_ndarray", side_effect=AssertionError("single-pass visual+audio must stream-copy video")):
            view_mute, notes_mute = stacks.substitute(self.folder, tl_mute, manifest, 1, 16)
        self.assertEqual(notes_mute, [])
        stack_mute = view_mute["segments"][0]
        mute_wave = store.load_waveform(self.folder, stack_mute)
        self.assertIsNotNone(mute_wave)
        s_mid = timing.sample_at_frame(17, RATE)
        self.assertLess(float(mute_wave[:, s_mid - 100:s_mid + 100].abs().max()), 1e-3)
        self.assertGreater(float(mute_wave[:, :timing.sample_at_frame(5, RATE)].abs().mean()), 0.4)

        # 2. Instant CPU flatten with coexisting full-clip visual (keep_original) + full-clip ai_audio_only
        # writes visual patch video latents (2.0) and audio patch audio latents (3.0) losslessly.
        tl_ai_combo = rules.parse(json.dumps(document([
            box("a", frames, "Coexist AI.", cut=True, exact=True, patches=[
                {"id": "p_vis", "kind": "ai_chunk", "in_frame": 5, "out_frame": 30, "fade_in": 0, "fade_out": 0, "audio_mode": "keep_original"},
                {"id": "p_aud", "kind": "audio_patch", "in_frame": 5, "out_frame": 30, "fade_in": 0, "fade_out": 0, "audio_mode": "ai_audio_only"},
            ])
        ], requires=[patches.FEATURE])))
        elig = patches.check_flatten_eligibility(tl_ai_combo, 0, self.folder, manifest)
        self.assertEqual((elig.mode, elig.needs_audio_vae), ("instant", False))
        flat_res = flatten.flatten_instant_cpu(self.folder, tl_ai_combo, manifest, 0)
        flat_entry = flat_res["entry"]
        flat_v, flat_a = store.load_segment_latents(self.folder, flat_entry)
        self.assertTrue(torch.allclose(flat_v, vis_v_lat))
        self.assertTrue(torch.allclose(flat_a, aud_a_lat))


if __name__ == "__main__":
    unittest.main()
