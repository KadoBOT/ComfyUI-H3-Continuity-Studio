"""Unit and end-to-end tests for post-render sequence color matching and ITU-R BS.1770-4 loudness mastering."""

from __future__ import annotations

import json
import math
import os
import shutil
import tempfile
import unittest
from unittest import mock

import av
import numpy as np
import torch

from tests.continuity_support import enable_comfy_cpu

enable_comfy_cpu()

from h3_continuity import (  # noqa: E402
    check_frames,
    media,
    nodes,
    partial_video,
    sequence_mastering as sm,
    store,
    takes,
    timeline_node,
    track_output,
)
from .helpers import box, document, parse  # noqa: E402


def _decode_mp4_video_rgb(path: str) -> np.ndarray:
    """Decode all frames of `path` into uint8 `[F, H, W, 3]` sRGB."""
    frames = []
    with av.open(path) as container:
        for frame in container.decode(video=0):
            frames.append(frame.to_ndarray(format="rgb24"))
    return np.stack(frames, axis=0)


def _decode_mp4_audio(path: str) -> tuple[np.ndarray, int]:
    """Decode audio stream of `path` into float64 `[C, S]` and `sample_rate`."""
    chunks = []
    rate = 48000
    with av.open(path) as container:
        stream = container.streams.audio[0]
        rate = int(stream.codec_context.sample_rate or stream.rate)
        for frame in container.decode(stream):
            arr = frame.to_ndarray()
            if arr.ndim == 1:
                arr = arr[None, :]
            chunks.append(arr.astype(np.float64))
    return np.concatenate(chunks, axis=1), rate


def _pink_noise(samples: int, seed: int = 12345) -> np.ndarray:
    """Generate deterministic `1/f` pink noise (`1 / sqrt(f)` amplitude spectrum)."""
    rng = np.random.default_rng(seed)
    white = rng.standard_normal(samples)
    spec = np.fft.rfft(white)
    freqs = np.fft.rfftfreq(samples)
    scale = np.ones_like(freqs)
    nonzero = freqs > 0
    scale[nonzero] = 1.0 / np.sqrt(freqs[nonzero])
    scale[0] = 0.0
    pink = np.fft.irfft(spec * scale, n=samples)
    pink /= max(1e-9, float(np.std(pink)))
    return pink.astype(np.float64)


def _textured_scene_clip(frames: int, height: int, width: int, kind: str) -> np.ndarray:
    """Build deterministic multi-tone RGB `[F, H, W, 3]` float32 clip in `[0, 1]`."""
    yy, xx = np.meshgrid(
        np.linspace(0.0, 1.0, height, dtype=np.float32),
        np.linspace(0.0, 1.0, width, dtype=np.float32),
        indexing="ij",
    )
    checker = (0.06 * np.sin(2.0 * math.pi * 3.0 * xx) * np.cos(2.0 * math.pi * 3.0 * yy)).astype(np.float32)
    if kind == "day_anchor":
        base = np.stack(
            [
                0.14 + 0.66 * xx + checker,
                0.18 + 0.58 * yy + checker,
                0.22 + 0.48 * (0.5 * xx + 0.5 * yy) - checker,
            ],
            axis=-1,
        )
    elif kind == "day_dark_lifted":
        anc = _textured_scene_clip(1, height, width, "day_anchor")[0]
        base = anc * np.float32(0.70) + np.float32(0.04)
    elif kind == "day_warm":
        anc = _textured_scene_clip(1, height, width, "day_anchor")[0]
        base = anc * np.array([1.24, 1.01, 0.73], dtype=np.float32)
    elif kind == "day_cool_bright":
        anc = _textured_scene_clip(1, height, width, "day_anchor")[0]
        base = anc * np.array([0.78, 1.07, 1.26], dtype=np.float32) + np.float32(0.07)
    elif kind == "day_washed":
        anc = _textured_scene_clip(1, height, width, "day_anchor")[0]
        base = (anc - np.float32(0.5)) * np.float32(0.62) + np.float32(0.63)
    elif kind == "night_anchor":
        base = np.stack(
            [
                0.03 + 0.11 * xx + 0.3 * checker,
                0.05 + 0.16 * yy + 0.3 * checker,
                0.15 + 0.38 * yy - 0.3 * checker,
            ],
            axis=-1,
        )
    elif kind == "night_drifted":
        anc = _textured_scene_clip(1, height, width, "night_anchor")[0]
        base = anc * np.array([1.25, 1.32, 0.78], dtype=np.float32) + np.float32(0.05)
    else:
        raise ValueError(kind)

    base = np.clip(base, 0.0, 1.0)
    out = np.empty((frames, height, width, 3), dtype=np.float32)
    for t in range(frames):
        # Gentle temporal motion shimmer so frames are non-identical.
        shift = int(t % 4)
        out[t] = np.roll(base, shift=shift, axis=1)
    return out


class ItuBs1770LoudnessAndDeclickTest(unittest.TestCase):
    def test_48khz_k_weighting_coefficients_and_biquad_match_itu_table1_and_direct_recursion(self):
        (b1, a1), (b2, a2) = sm.k_weighting_coefficients(48000)
        np.testing.assert_allclose(
            b1,
            [1.53512485958697, -2.69169618940638, 1.19839281085285],
            rtol=0.0,
            atol=1e-12,
        )
        np.testing.assert_allclose(
            a1,
            [1.0, -1.69065929318241, 0.73248077421585],
            rtol=0.0,
            atol=1e-12,
        )
        np.testing.assert_allclose(b2, [1.0, -2.0, 1.0], rtol=0.0, atol=1e-12)
        np.testing.assert_allclose(
            a2,
            [1.0, -1.99004745483398, 0.99007225036621],
            rtol=0.0,
            atol=1e-12,
        )

        # Verify block state-space FFT solver matches direct float64 difference equation across > 3 blocks.
        rng = np.random.default_rng(99)
        x = rng.standard_normal((2, 7000))
        y_fast = sm.biquad_filter(x, b1, a1)
        y_ref = np.zeros_like(x)
        for ch in range(2):
            for n in range(x.shape[1]):
                u = (
                    b1[0] * x[ch, n]
                    + (b1[1] * x[ch, n - 1] if n >= 1 else 0.0)
                    + (b1[2] * x[ch, n - 2] if n >= 2 else 0.0)
                )
                y_ref[ch, n] = (
                    u
                    - (a1[1] * y_ref[ch, n - 1] if n >= 1 else 0.0)
                    - (a1[2] * y_ref[ch, n - 2] if n >= 2 else 0.0)
                )
        self.assertLess(float(np.max(np.abs(y_fast - y_ref))), 1e-12)

    def test_lufs_accuracy_on_1khz_sine_pink_noise_and_gated_silence(self):
        # 1. EBU Tech 3341 / ITU-R BS.1770-4 reference: 997 Hz / 1 kHz stereo sine at -23.0 dBFS == -23.00 LUFS.
        for sr in (48000, 44100, 24000):
            t = np.arange(sr * 3, dtype=np.float64) / float(sr)
            amp = 10.0 ** (-23.0 / 20.0)
            stereo_1k = np.stack([amp * np.sin(2.0 * math.pi * 1000.0 * t)] * 2, axis=0)
            measured = sm.measure_integrated_lufs(stereo_1k, sr)
            self.assertAlmostEqual(measured, -23.0, delta=0.05, msg=f"1 kHz reference failed at sr={sr}")

        # 2. Pink noise scale linearity: +6.00 dB gain shifts integrated LUFS by exact +6.00 LU.
        sr = 48000
        pink = np.stack([_pink_noise(sr * 4, seed=11), _pink_noise(sr * 4, seed=22)], axis=0) * 0.05
        lufs_base = sm.measure_integrated_lufs(pink, sr)
        lufs_plus6 = sm.measure_integrated_lufs(pink * (10.0 ** (6.0 / 20.0)), sr)
        self.assertTrue(-35.0 < lufs_base < -15.0)
        self.assertAlmostEqual(lufs_plus6 - lufs_base, 6.0, delta=1e-3)

        # 3. Absolute gate (-70 LKFS) & Relative gate (-10 LU):
        # Pure silence and sub-threshold -76 dBFS hiss return -inf.
        self.assertEqual(sm.measure_integrated_lufs(np.zeros((2, sr * 2)), sr), float("-inf"))
        sub_gate = pink * (10.0 ** (-55.0 / 20.0))  # ~ -80 LUFS < -70 LKFS
        self.assertEqual(sm.measure_integrated_lufs(sub_gate, sr), float("-inf"))

        # Appending 3 seconds of silence OR -45 LUFS room tone (> 10 LU below -18 LUFS foreground)
        # gates out all 27 trailing pure-silence/room-tone blocks, leaving only the 27 active blocks
        # plus the 3 overlapping 400 ms transition blocks ([2.7..3.1], [2.8..3.2], [2.9..3.3]) whose
        # exact analytical mean energy is (27 + 0.75 + 0.50 + 0.25) / 30 = 0.95 -> -18.0 + 10*log10(0.95) = -18.223 LUFS
        # (compared to -21.01 LUFS without ITU-R BS.1770-4 gating!).
        t_active = np.arange(sr * 3, dtype=np.float64) / float(sr)
        fg_amp = 10.0 ** (-18.0 / 20.0)
        fg = np.stack([fg_amp * np.sin(2.0 * math.pi * 1000.0 * t_active)] * 2, axis=0)
        room = np.stack([10.0 ** (-45.0 / 20.0) * np.sin(2.0 * math.pi * 1000.0 * t_active)] * 2, axis=0)
        with_silence = np.concatenate([fg, np.zeros_like(fg)], axis=1)
        with_quiet_room = np.concatenate([fg, room], axis=1)
        expected_gated = sm.measure_integrated_lufs(fg, sr) + 10.0 * math.log10(28.5 / 30.0)
        self.assertAlmostEqual(sm.measure_integrated_lufs(with_silence, sr), expected_gated, delta=0.03)
        self.assertAlmostEqual(sm.measure_integrated_lufs(with_quiet_room, sr), expected_gated, delta=0.03)
        # On a 12 s foreground + 12 s silence signal, gated loudness stays within 0.08 LU of -18.0 LUFS.
        fg_long = np.tile(fg, (1, 4))
        self.assertAlmostEqual(
            sm.measure_integrated_lufs(np.concatenate([fg_long, np.zeros_like(fg_long)], axis=1), sr),
            -18.0,
            delta=0.08,
        )

    def test_target_lufs_normalization_and_minus_1dbtp_true_peak_limiting(self):
        sr = 48000
        t = np.arange(sr * 4, dtype=np.float64) / float(sr)
        pink_l = _pink_noise(sr * 4, seed=101)
        pink_r = _pink_noise(sr * 4, seed=202)
        program = np.stack(
            [
                0.04 * np.sin(2.0 * math.pi * 440.0 * t) + 0.03 * pink_l,
                0.04 * np.sin(2.0 * math.pi * 554.37 * t) + 0.03 * pink_r,
            ],
            axis=0,
        ).astype(np.float32)
        # Inject sharp transient spikes that would exceed 0 dBFS after +12 dB LUFS boost without lookahead limiting.
        program[:, 48000:48015] = 0.85
        program[:, 96000:96010] = -0.92
        tensor_in = torch.from_numpy(program)

        for preset, target in (
            ("streaming_-14lufs", -14.0),
            ("broadcast_-23lufs", -23.0),
            ("cinema_-27lufs", -27.0),
        ):
            mastered, report = sm.master_audio((tensor_in, sr), loudness_preset=preset)
            self.assertIsNotNone(mastered)
            out_wave, out_sr = mastered
            self.assertEqual(out_sr, sr)
            self.assertIsInstance(out_wave, torch.Tensor)
            self.assertEqual(out_wave.shape, tensor_in.shape)
            measured_lufs = sm.measure_integrated_lufs(out_wave, sr)
            measured_tp = sm.measure_true_peak_dbtp(out_wave, sr)
            self.assertAlmostEqual(
                measured_lufs,
                target,
                delta=0.2,
                msg=f"{preset} missed target {target} LUFS: got {measured_lufs:.3f}",
            )
            self.assertLessEqual(
                measured_tp,
                -1.0 + 1e-3,
                msg=f"{preset} exceeded -1.0 dBTP true-peak ceiling: got {measured_tp:.3f}",
            )
            self.assertTrue(report["applied"])

        # Intersample peak torture test: fs/4 cosine at pi/4 has sample peak -3.01 dBFS but ~0.0 dBTP true peak!
        n = np.arange(sr, dtype=np.float64)
        isp = np.cos(0.5 * math.pi * n + 0.25 * math.pi)[None, :]
        self.assertLess(20.0 * math.log10(float(np.max(np.abs(isp)))), -2.9)
        self.assertGreater(sm.measure_true_peak_dbtp(isp, sr), -0.1)
        isp_limited = sm.limit_true_peak(isp, sr, ceiling_dbtp=-1.0)
        self.assertLessEqual(sm.measure_true_peak_dbtp(isp_limited, sr), -1.0 + 1e-3)

        # Default "off" is 100% bit-exact pass-through.
        passthrough, rep_off = sm.master_audio((tensor_in, sr), loudness_preset="off", declick_seams=False)
        self.assertFalse(rep_off["applied"])
        self.assertTrue(torch.equal(passthrough[0], tensor_in))

    def test_declick_seams_suppresses_dc_offset_and_cut_step_clicks_and_balances_clips(self):
        sr = 48000
        seg_len = sr  # 1.0 s per clip
        t = np.arange(seg_len, dtype=np.float64) / float(sr)
        # Clip 1 ends at +0.35 + DC(+0.05); Clip 2 starts at -0.40 + DC(-0.06) -> 0.86 step click at seam!
        c1 = 0.35 * np.cos(2.0 * math.pi * 220.0 * t) + 0.05
        c2 = -0.40 * np.cos(2.0 * math.pi * 330.0 * t) - 0.06
        joined = torch.from_numpy(np.concatenate([c1, c2])[None, :].astype(np.float32))
        cut = seg_len

        raw_jump = float(torch.abs(joined[:, cut] - joined[:, cut - 1]).max())
        self.assertGreater(raw_jump, 0.70)
        raw_d2 = float(np.abs(np.diff(joined.numpy(), n=2, axis=1)[:, cut - 4:cut + 4]).max())

        repaired = sm.declick_audio_seams(joined, sr, seam_samples=[cut], window_ms=4.0, remove_dc=True)
        fixed_jump = float(torch.abs(repaired[:, cut] - repaired[:, cut - 1]).max())
        fixed_d2 = float(np.abs(np.diff(repaired.numpy(), n=2, axis=1)[:, cut - 4:cut + 4]).max())

        self.assertLess(fixed_jump, 0.02, f"Expected step discontinuity to vanish, got {fixed_jump}")
        self.assertLess(fixed_d2, raw_d2 * 0.08, "Expected > 22 dB transient click impulse suppression")
        # DC offset removed on both segments.
        self.assertLess(abs(float(repaired[:, : cut - 200].mean())), 1e-3)
        self.assertLess(abs(float(repaired[:, cut + 200 :].mean())), 1e-3)
        # Samples far from seam match DC-centered original bit-for-bit.
        expected_mid = c1[5000] - c1.mean()
        self.assertAlmostEqual(float(repaired[0, 5000]), float(expected_mid), places=5)

        # Per-clip loudness balance levels quiet dialogue up and loud clip down without boosting near-silent room tone.
        loud_clip = 0.45 * np.sin(2.0 * math.pi * 600.0 * t)
        quiet_dialogue = 0.10 * np.sin(2.0 * math.pi * 600.0 * t)
        silent_room = 1e-4 * _pink_noise(seg_len, seed=5)
        multi = np.concatenate([loud_clip, quiet_dialogue, silent_room])[None, :]
        spans = [(0, seg_len), (seg_len, 2 * seg_len), (2 * seg_len, 3 * seg_len)]
        leveled = sm.balance_clip_loudness(multi, sr, clip_spans=spans, target_lufs=-16.0)
        l0 = sm.measure_integrated_lufs(leveled[:, 2000:seg_len - 2000], sr)
        l1 = sm.measure_integrated_lufs(leveled[:, seg_len + 2000:2 * seg_len - 2000], sr)
        self.assertLess(abs(l0 - l1), 0.5)
        # Silent room-tone span stayed untouched (not boosted into loud hiss).
        self.assertLess(float(np.max(np.abs(leveled[:, 2 * seg_len + 2000:]))), 1e-3)


class SceneAwareColorMatchingTest(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.mkdtemp(prefix="h3c-seq-master-")

    def tearDown(self):
        nodes.wait_full_video(self.folder, 30)
        shutil.rmtree(self.folder, ignore_errors=True)

    def test_cielab_roundtrip_and_pchip_monotonicity(self):
        clip = _textured_scene_clip(2, 48, 64, "day_anchor")
        lab = sm.srgb_to_lab(clip)
        recon = sm.lab_to_srgb(lab)
        self.assertLess(float(np.max(np.abs(recon - clip))), 1e-5)

        # Matches check_frames._lab to high precision on uint8 frames.
        u8 = np.clip(np.rint(clip[0] * 255.0), 0, 255).astype(np.uint8)
        np.testing.assert_allclose(
            sm.srgb_to_lab(u8).reshape(-1, 3).mean(axis=0),
            check_frames._lab(u8),
            rtol=0.0,
            atol=1e-3,
        )

        # PCHIP LUT is strictly non-decreasing (zero tone-inversion or posterization).
        dark_lab = sm.srgb_to_lab(_textured_scene_clip(2, 32, 32, "day_dark_lifted"))
        lut = sm.fit_monotone_pchip_lut(dark_lab[..., 0], lab[..., 0])
        self.assertTrue(np.all(np.diff(lut) >= 0.0))

        # Low-key night scene regression: q=0.25 shadow knot (~2.8) must not be dropped when q=0.02 sits near 0.
        rng = np.random.default_rng(42)
        ref_l = np.clip(np.concatenate([rng.uniform(0.1, 4.5, 400), rng.uniform(4.5, 48.0, 1200)]), 0.0, 100.0).astype(np.float32)
        src_l = np.clip(np.concatenate([rng.uniform(0.0, 3.0, 400), rng.uniform(3.0, 48.0, 1200)]), 0.0, 100.0).astype(np.float32)
        low_lut = sm.fit_monotone_pchip_lut(src_l, ref_l)
        self.assertTrue(np.all(np.diff(low_lut) >= 0.0))
        mapped_l = sm._eval_l_lut(src_l, low_lut)
        self.assertAlmostEqual(float(mapped_l.mean()), float(ref_l.mean()), delta=0.5)
        q25_mapped = float(np.quantile(mapped_l, 0.25))
        q25_ref = float(np.quantile(ref_l, 0.25))
        self.assertAlmostEqual(q25_mapped, q25_ref, delta=0.75)

    def test_scene_lock_reduces_5_clip_intra_scene_drift_over_80pct_and_preserves_new_scene(self):
        scene1 = [
            _textured_scene_clip(12, 64, 64, "day_anchor"),
            _textured_scene_clip(12, 64, 64, "day_dark_lifted"),
            _textured_scene_clip(12, 64, 64, "day_warm"),
            _textured_scene_clip(12, 64, 64, "day_cool_bright"),
            _textured_scene_clip(12, 64, 64, "day_washed"),
        ]
        scene2_anchor = _textured_scene_clip(12, 64, 64, "night_anchor")
        scene2_follow = _textured_scene_clip(12, 64, 64, "night_drifted")
        clips = [*scene1, scene2_anchor, scene2_follow]
        new_scene_flags = [False, False, False, False, False, True, False]
        continues_flags = [False, True, False, False, True, False, True]

        # 1. "off" is 100% bit-exact pass-through.
        off_out = sm.grade_clip_sequence(
            clips, color_match="off", new_scene_flags=new_scene_flags, continues_flags=continues_flags
        )
        for orig, out in zip(clips, off_out):
            np.testing.assert_array_equal(orig, out)

        # 2. "scene_lock" reduces Scene 1 intra-scene Delta E drift across all 5 clips by > 80%
        #    while leaving Scene 2's new_scene=True night anchor 100% untouched!
        graded = sm.grade_clip_sequence(
            clips, color_match="scene_lock", new_scene_flags=new_scene_flags, continues_flags=continues_flags
        )
        anc1_lab = sm.srgb_to_lab(scene1[0]).mean(axis=(0, 1, 2))
        before_de = [sm.delta_e_cie76(sm.srgb_to_lab(c).mean(axis=(0, 1, 2)), anc1_lab) for c in scene1[1:]]
        after_de = [sm.delta_e_cie76(sm.srgb_to_lab(c).mean(axis=(0, 1, 2)), anc1_lab) for c in graded[1:5]]
        reduction = 1.0 - (sum(after_de) / sum(before_de))
        self.assertGreater(
            reduction,
            0.80,
            f"Expected > 80% intra-scene CIELAB dE reduction across 5 clips, got {reduction * 100:.1f}% "
            f"(before={before_de}, after={after_de})",
        )

        # Scene 1 anchor and Scene 2 new_scene=True anchor are both untouched!
        np.testing.assert_allclose(graded[0], scene1[0], rtol=0.0, atol=1e-6)
        np.testing.assert_allclose(graded[5], scene2_anchor, rtol=0.0, atol=1e-6)

        # Scene 2 follower matches Scene 2's night anchor (NOT Scene 1's daytime anchor!).
        anc2_lab = sm.srgb_to_lab(scene2_anchor).mean(axis=(0, 1, 2))
        s2_before = sm.delta_e_cie76(sm.srgb_to_lab(scene2_follow).mean(axis=(0, 1, 2)), anc2_lab)
        s2_after = sm.delta_e_cie76(sm.srgb_to_lab(graded[6]).mean(axis=(0, 1, 2)), anc2_lab)
        self.assertLess(s2_after, s2_before * 0.20)

        # 3. "seam_grade" eliminates boundary seam jumps within each scene while leaving new_scene=True crisp.
        seam_graded = sm.grade_clip_sequence(
            clips, color_match="seam_grade", new_scene_flags=new_scene_flags, continues_flags=continues_flags
        )
        np.testing.assert_allclose(seam_graded[5], scene2_anchor, rtol=0.0, atol=1e-6)
        seam_jump_before = sm.delta_e_cie76(
            sm.srgb_to_lab(clips[1][-1]).mean(axis=(0, 1)),
            sm.srgb_to_lab(clips[2][0]).mean(axis=(0, 1)),
        )
        seam_jump_after = sm.delta_e_cie76(
            sm.srgb_to_lab(seam_graded[1][-1]).mean(axis=(0, 1)),
            sm.srgb_to_lab(seam_graded[2][0]).mean(axis=(0, 1)),
        )
        self.assertLess(seam_jump_after, seam_jump_before * 0.20)

    def _write_test_sequence(self) -> tuple[dict, list[dict]]:
        """Write a 6-clip sequence on disk: 5 drifted Scene-1 clips + 1 new_scene=True night Scene-2 clip."""
        sr = 48000
        kinds = [
            ("b1", "day_anchor", False, False, 0.04, 0.03),
            ("b2", "day_dark_lifted", False, False, 0.08, -0.04),
            ("b3", "day_warm", True, False, 0.03, 0.05),
            ("b4", "day_cool_bright", True, False, 0.12, -0.02),
            ("b5", "day_washed", False, False, 0.05, 0.01),
            ("b6", "night_anchor", True, True, 0.06, 0.00),
        ]
        frames_per_clip = 12
        segments = []
        boxes = []
        for idx, (bid, kind, cut, new_scene, amp, dc) in enumerate(kinds, start=1):
            context = 0 if (idx == 1 or cut) else 5
            total_frames = frames_per_clip + context
            rgb = torch.from_numpy(_textured_scene_clip(frames_per_clip, 64, 64, kind))
            n_samp = total_frames * sr // 24
            t = np.arange(n_samp, dtype=np.float64) / float(sr)
            wave = torch.from_numpy(
                np.stack([amp * np.sin(2.0 * math.pi * (440.0 + 40 * idx) * t) + dc] * 2, axis=0).astype(np.float32)
            )
            stem = store.stem(idx)
            vfile = f"{stem}.mp4"
            media.write_segment_video(os.path.join(self.folder, vfile), rgb, 24, 14)
            entry = {
                "index": idx,
                "stem": stem,
                "frames": total_frames,
                "played": frames_per_clip,
                "context_frames": context,
                "audio_sample_rate": sr,
                "timeline": {"box": bid},
                "video": {"file": vfile, "frames": frames_per_clip, "fps": 24, "width": 64, "height": 64},
            }
            store.save_segment(
                self.folder,
                entry,
                torch.zeros(1, 1, 1, 1, 1),
                torch.zeros(1, 1, 1, 1),
                wave,
            )
            segments.append(entry)
            boxes.append(box(bid, frames_per_clip, cut=cut, new_scene=new_scene))
        manifest = {"segments": segments}
        store.write_manifest(self.folder, manifest)
        return manifest, boxes

    def test_end_to_end_request_video_build_masters_video_and_audio_with_status_cache_parity(self):
        _, boxes = self._write_test_sequence()
        name = os.path.basename(self.folder)
        parent = os.path.dirname(self.folder)
        body = {
            "name": name,
            "timeline": json.dumps(document(boxes)),
            "settings": {
                "width": 64,
                "height": 64,
                "context_frames": 5,
                "carry_audio": True,
                "audio_context_frames": 0,
            },
        }

        with mock.patch("h3_continuity.nodes.sequences_root", return_value=parent), \
                mock.patch("h3_continuity.timeline_api.service.authorize_sequence", lambda *a, **kw: None), \
                mock.patch.object(timeline_node, "status_test", return_value=(lambda i, e: True, {})):
            # Invalid parameter values reject cleanly with ok=False.
            bad = timeline_node.request_video_build({**body, "quality": "master", "color_match": "bogus"})
            self.assertFalse(bad["ok"])
            self.assertIn("color_match", bad["error"])

            bad_lufs = timeline_node.request_video_build({**body, "quality": "master", "loudness_preset": "loud"})
            self.assertFalse(bad_lufs["ok"])
            self.assertIn("loudness_preset", bad_lufs["error"])

            # 1. Build default ("off") master first and measure baseline drift & loudness.
            res_off = timeline_node.request_video_build({**body, "quality": "master"})
            self.assertTrue(res_off["ok"], res_off)
            nodes.wait_full_video(self.folder, 30)

            off_file = store.load_manifest(self.folder)["full_video"]["file"]
            frames_off = _decode_mp4_video_rgb(os.path.join(self.folder, off_file))
            self.assertEqual(frames_off.shape[0], 72)

            # 2. Now rebuild with scene_lock + streaming_-14lufs + declick_seams + balance_clips.
            res_mastered = timeline_node.request_video_build(
                {
                    **body,
                    "quality": "master",
                    "color_match": "scene_lock",
                    "loudness_preset": "streaming_-14lufs",
                    "declick_seams": True,
                    "balance_clips": True,
                }
            )
            self.assertTrue(res_mastered["ok"], res_mastered)
            nodes.wait_full_video(self.folder, 30)

            # Read-only status poll (no mastering args) must recognize the mastered full_video as current & ready!
            st = takes.status(body)
            self.assertTrue(st["video_export"]["ready"])
            self.assertTrue(st["video_export"]["master_ready"])
            self.assertEqual(st["video_export"]["mastering"]["color_match"], "scene_lock")
            self.assertEqual(st["video_export"]["mastering"]["loudness_preset"], "streaming_-14lufs")
            self.assertTrue(st["video_export"]["mastering"]["declick_seams"])

            # Calling request_video_build again with the same mastering options is a fast no-op cache hit!
            with unittest.mock.patch.object(media, "build_full_video") as spy_build:
                again = timeline_node.request_video_build(
                    {
                        **body,
                        "quality": "master",
                        "color_match": "scene_lock",
                        "loudness_preset": "streaming_-14lufs",
                        "declick_seams": True,
                        "balance_clips": True,
                    }
                )
            self.assertTrue(again["ok"])
            spy_build.assert_not_called()

        # Verify decoded MP4 video intra-scene Delta E reduction > 80% AND Scene 2 new_scene=True preservation!
        mastered_file = store.load_manifest(self.folder)["full_video"]["file"]
        self.assertNotEqual(mastered_file, off_file, "master publication uses a new file")
        full_path = os.path.join(self.folder, mastered_file)
        frames_on = _decode_mp4_video_rgb(full_path)
        anc_lab = check_frames.lab_mean(frames_off[0:12])
        de_off = [
            sm.delta_e_cie76(check_frames.lab_mean(frames_off[i * 12:(i + 1) * 12]), anc_lab)
            for i in range(1, 5)
        ]
        de_on = [
            sm.delta_e_cie76(check_frames.lab_mean(frames_on[i * 12:(i + 1) * 12]), anc_lab)
            for i in range(1, 5)
        ]
        mp4_reduction = 1.0 - (sum(de_on) / sum(de_off))
        self.assertGreater(
            mp4_reduction,
            0.80,
            f"Decoded MP4 intra-scene dE reduction was {mp4_reduction * 100:.1f}% (off={de_off}, on={de_on})",
        )
        # Scene 2 (frames 60..72, new_scene=True) keeps its dark night palette untouched!
        s2_off_lab = check_frames.lab_mean(frames_off[60:72])
        s2_on_lab = check_frames.lab_mean(frames_on[60:72])
        self.assertLess(sm.delta_e_cie76(s2_off_lab, s2_on_lab), 1.0)

        # Verify decoded AAC audio hits -14 LUFS target (within AAC codec tolerance) without clipping.
        aac_wave, aac_sr = _decode_mp4_audio(full_path)
        aac_lufs = sm.measure_integrated_lufs(aac_wave, aac_sr)
        self.assertAlmostEqual(aac_lufs, -14.0, delta=0.45)

        # Verify requesting a draft with a DIFFERENT mastering preset supersedes the previous master cleanly,
        # and reverting back to default "off" restores unmastered metadata.
        with mock.patch("h3_continuity.nodes.sequences_root", return_value=parent), \
                mock.patch("h3_continuity.timeline_api.service.authorize_sequence", lambda *a, **kw: None), \
                mock.patch.object(timeline_node, "status_test", return_value=(lambda i, e: True, {})):
            res_draft_new = timeline_node.request_video_build(
                {**body, "quality": "draft", "color_match": "seam_grade", "loudness_preset": "broadcast_-23lufs"}
            )
            self.assertTrue(res_draft_new["ok"])
            nodes.wait_full_video(self.folder, 30)
            st_draft = takes.status(body)
            self.assertEqual(st_draft["video_export"]["quality"], "draft")
            self.assertEqual(st_draft["video_export"]["mastering"]["color_match"], "seam_grade")
            self.assertEqual(st_draft["video_export"]["mastering"]["loudness_preset"], "broadcast_-23lufs")

            res_revert = timeline_node.request_video_build({**body, "quality": "master", "color_match": "off"})
            self.assertTrue(res_revert["ok"])
            nodes.wait_full_video(self.folder, 30)
            st_revert = takes.status(body)
            self.assertEqual(st_revert["video_export"]["quality"], "master")
            self.assertNotIn("mastering", st_revert["video_export"])

    def test_partial_video_and_track_output_support_sequence_mastering(self):
        manifest, boxes = self._write_test_sequence()
        # 1. partial_video.build with box 2 unrendered (gap filled from source) + scene_lock + broadcast_-23lufs.
        parsed_partial = parse(boxes[:3], video_slices=["video1"])
        src_frames = torch.full((40, 64, 64, 3), 0.5, dtype=torch.float32)
        src_audio = {
            "video_audio1": {
                "waveform": torch.full((1, 2, 40 * 48000 // 24), 0.04, dtype=torch.float32),
                "sample_rate": 48000,
            }
        }
        partial_video.keep_source(self.folder, "seq", "video1", {"video1": src_frames}, src_audio, 64, 64, lambda s: s)
        partial_manifest = store.load_manifest(self.folder)
        partial_manifest["segments"] = [manifest["segments"][0], manifest["segments"][2]]
        store.write_manifest(self.folder, partial_manifest)

        rec, note = partial_video.build(
            self.folder,
            "seq",
            parsed_partial,
            partial_manifest,
            {0, 2},
            [],
            16,
            color_match="scene_lock",
            loudness_preset="broadcast_-23lufs",
            declick_seams=True,
        )
        self.assertEqual(note, "")
        self.assertIsNotNone(rec)
        self.assertEqual(rec["mastering"]["color_match"], "scene_lock")
        self.assertEqual(rec["mastering"]["loudness_preset"], "broadcast_-23lufs")
        p_frames = _decode_mp4_video_rgb(os.path.join(self.folder, rec["file"]))
        # Box 3 (frames 24..36) was warm-drifted; scene_lock matches it to Box 1 (frames 0..12), while Box 2 (12..24) stays neutral grey source!
        b1_lab = check_frames.lab_mean(p_frames[0:12])
        b2_src_lab = check_frames.lab_mean(p_frames[12:24])
        b3_lab = check_frames.lab_mean(p_frames[24:36])
        self.assertLess(sm.delta_e_cie76(b3_lab, b1_lab), 2.5)
        self.assertLess(abs(float(b2_src_lab[1])) + abs(float(b2_src_lab[2])), 2.0)

        # 2. Multi-track track_output.build with Track 2 cutaway inheriting Scene 1 anchor.
        store.write_manifest(self.folder, manifest)
        tr_boxes = [
            {**box("b1", 12, cut=True, exact=True), "track": "v1", "start": 0},
            {**box("b2", 12, cut=True, exact=True), "track": "v1", "start": 12},
            {**box("b3", 12, cut=True, exact=True), "track": "v2", "start": 6},  # Cutaway over Scene 1
            {**box("b6", 12, cut=True, new_scene=True, exact=True), "track": "v1", "start": 24},
        ]
        parsed_tracks = parse(
            tr_boxes,
            tracks=[
                {"id": "v1", "type": "video", "name": "Track 1"},
                {"id": "v2", "type": "video", "name": "Track 2"},
            ],
            requires=["timeline-tracks-1"],
        )
        t_manifest = {
            "segments": [
                manifest["segments"][0],
                manifest["segments"][1],
                manifest["segments"][2],
                manifest["segments"][5],
            ]
        }
        t_rec, t_note = track_output.build(
            self.folder,
            "seq",
            parsed_tracks,
            t_manifest,
            16,
            mode="full",
            quality="master",
            mastering={"color_match": "scene_lock", "loudness_preset": "broadcast_-23lufs", "declick_seams": True},
        )
        self.assertEqual(t_note, "")
        self.assertEqual(t_rec["mastering"]["color_match"], "scene_lock")
        t_frames = _decode_mp4_video_rgb(os.path.join(self.folder, t_rec["file"]))
        # Frames 0..6 are b1 (anchor), 6..18 are b3 cutaway matched to b1, 24..36 are b6 night scene untouched!
        self.assertLess(
            sm.delta_e_cie76(check_frames.lab_mean(t_frames[6:18]), check_frames.lab_mean(t_frames[0:6])),
            2.5,
        )
        self.assertLess(float(check_frames.lab_mean(t_frames[24:36])[0]), 30.0)

    def test_hdr_hevc_scene_lock_preserves_10bit_metadata_and_matches_exposure(self):
        c1_path = os.path.join(self.folder, "hdr1.mp4")
        c2_path = os.path.join(self.folder, "hdr2.mp4")
        out_path = os.path.join(self.folder, "hdr_mastered.mp4")
        clip1 = torch.from_numpy(_textured_scene_clip(8, 64, 64, "day_anchor"))
        clip2 = torch.from_numpy(_textured_scene_clip(8, 64, 64, "day_warm"))
        media.write_segment_video(c1_path, clip1, 24, 14, color_space="HDR", codec="HEVC")
        media.write_segment_video(c2_path, clip2, 24, 14, color_space="HDR", codec="HEVC")
        report = {}
        written, note = media.build_full_video(
            out_path,
            [c1_path, c2_path],
            None,
            14,
            report=report,
            color_match="scene_lock",
            window_scenes=[
                {"scene_id": 0, "is_anchor_candidate": True, "continues_prev": False},
                {"scene_id": 0, "is_anchor_candidate": True, "continues_prev": False},
            ],
        )
        self.assertEqual(written, out_path)
        self.assertIn("Color-matched 1 clip (scene_lock)", note)
        self.assertEqual(report["color_graded_clips"], 1)
        with av.open(out_path) as container:
            stream = container.streams.video[0]
            self.assertEqual(stream.codec_context.name, "hevc")
            self.assertEqual(stream.codec_context.pix_fmt, "yuv420p10le")

    def test_bt709_yuv420p_seam_roundtrip_has_zero_luma_truncation_drift(self):
        from h3_continuity import color

        # Warm low-key clip where libswscale's fast RGB24 decode previously truncated ~-1.2 luma levels per roundtrip.
        warm = np.zeros((10, 66, 98, 3), dtype=np.float32)
        warm[..., 0] = 90.0 / 255.0
        warm[..., 1] = 45.0 / 255.0
        warm[..., 2] = 20.0 / 255.0
        seg_a = os.path.join(self.folder, "warm_a.mp4")
        seg_b = os.path.join(self.folder, "warm_b.mp4")
        ov_path = os.path.join(self.folder, "warm_ov.mp4")
        out_path = os.path.join(self.folder, "warm_joined.mp4")
        media.write_segment_video(seg_a, torch.from_numpy(warm), 24, 14, color_space="sRGB", codec="H.264")
        media.write_segment_video(seg_b, torch.from_numpy(warm), 24, 14, color_space="sRGB", codec="H.264")
        media.write_segment_video(ov_path, torch.from_numpy(warm[:4]), 24, 14, color_space="sRGB", codec="H.264")

        with av.open(seg_a) as container:
            stream = container.streams.video[0]
            frame0 = next(container.decode(stream))
            y0 = np.asarray(frame0.planes[0], dtype=np.uint8).reshape(
                frame0.height, frame0.planes[0].line_size
            )[:, :frame0.width].astype(np.float64)
            rgb = media._frame_to_rgb(frame0, "sRGB", "sRGB", frame0.width, frame0.height, color)
            re_frame = media._rgb_to_frame(rgb, stream, "sRGB", False)
            y1 = np.asarray(re_frame.planes[0], dtype=np.uint8).reshape(
                re_frame.height, re_frame.planes[0].line_size
            )[:, :re_frame.width].astype(np.float64)
        self.assertLess(abs(float((y1 - y0).mean())), 0.05)
        self.assertLess(float(np.abs(y1 - y0).mean()), 0.1)

        report = {}
        written, _ = media.build_full_video(
            out_path,
            [seg_a, seg_b],
            None,
            14,
            seams=[None, {"overlap": ov_path}],
            report=report,
        )
        self.assertEqual(written, out_path)
        self.assertEqual(report["blended_seams"], 1)
        y_means = []
        with av.open(out_path) as container:
            for frame in container.decode(video=0):
                y_plane = np.asarray(frame.planes[0], dtype=np.uint8).reshape(
                    frame.height, frame.planes[0].line_size
                )[:, :frame.width]
                y_means.append(float(y_plane.mean()))
        # Tail blended frames (7..9) must match pass-through body frames (0..6) and incoming Clip B frames (10..19).
        body_y = float(np.mean(y_means[:7]))
        tail_y = float(np.mean(y_means[7:10]))
        head_b_y = float(np.mean(y_means[10:13]))
        self.assertLess(abs(tail_y - body_y), 0.25)
        self.assertLess(abs(head_b_y - tail_y), 0.25)

    def test_sample_window_lab_respects_reverse_speed_and_skips_disabled(self):
        from h3_continuity import color, media, timeline as rules

        with tempfile.TemporaryDirectory() as tmp:
            # Create a 16-frame video whose opening 4 frames are dark (0.15) and closing 4 frames are bright (0.85).
            frames = np.full((16, 32, 32, 3), 0.50, dtype=np.float32)
            frames[:4] = 0.15
            frames[-4:] = 0.85
            seg = os.path.join(tmp, "ramp_clip.mp4")
            media.write_segment_video(seg, torch.from_numpy(frames), 24, 14, color_space="sRGB", codec="H.264")

            _, _, head_fwd, tail_fwd = sm._sample_window_lab(seg, 0, 16, "sRGB", 32, 32, color, speed=1.0, reverse=False)
            _, _, head_rev, tail_rev = sm._sample_window_lab(seg, 0, 16, "sRGB", 32, 32, color, speed=1.0, reverse=True)
            # Forward: head is dark, tail is bright
            self.assertLess(float(head_fwd[..., 0].mean()), float(tail_fwd[..., 0].mean()) - 30.0)
            # Reversed: playback head comes from raw tail (bright), playback tail comes from raw head (dark)
            self.assertGreater(float(head_rev[..., 0].mean()), float(tail_rev[..., 0].mean()) + 30.0)
            self.assertLess(abs(float(head_rev[..., 0].mean()) - float(tail_fwd[..., 0].mean())), 1.0)
            self.assertLess(abs(float(tail_rev[..., 0].mean()) - float(head_fwd[..., 0].mean())), 1.0)

            # Speed 2.0 halves effective output frame count
            cnt_2x, _, _, _ = sm._sample_window_lab(seg, 0, 16, "sRGB", 32, 32, color, speed=2.0, reverse=False)
            self.assertEqual(cnt_2x, 8)

            # Disabled clips are skipped in window_scenes_for_ordered_parts and receive identity graders
            tl = rules.parse(json.dumps({
                "version": 1,
                "prompt": "",
                "boxes": [
                    {"id": "b1", "frames": 22, "prompt": "a", "seed": 1, "cut": True},
                    {"id": "b2", "frames": 22, "prompt": "b", "seed": 2, "cut": True, "disabled": True},
                    {"id": "b3", "frames": 22, "prompt": "c", "seed": 3, "cut": True, "reverse": True, "speed": 2.0},
                ],
            }))
            ordered = [
                ({"timeline": {"box": "b1"}}, 0, 16, False),
                ({"timeline": {"box": "b2"}}, 0, 16, False),
                ({"timeline": {"box": "b3"}}, 0, 16, False),
            ]
            ws = sm.window_scenes_for_ordered_parts(ordered, tl)
            self.assertIsNone(ws[1]["scene_id"])
            self.assertTrue(ws[1].get("disabled"))
            self.assertTrue(ws[2].get("reverse"))
            self.assertEqual(ws[2].get("speed"), 2.0)

            sig = media._signature(seg)
            graders = sm.prepare_window_graders(
                [(seg, 0, 16), (seg, 0, 16), (seg, 0, 16)],
                [sig, sig, sig],
                32, 32, color,
                color_match="scene_lock",
                window_scenes=ws,
            )
            self.assertTrue(graders[1].is_identity)

    def test_managed_export_project_forwards_mastering_flags_and_fingerprints(self):
        from types import SimpleNamespace
        from unittest import mock
        from h3_continuity import nodes, store, timeline_node
        from h3_continuity.timeline_api import service

        with tempfile.TemporaryDirectory() as tmp:
            seq_name = "managed_mastering_seq"
            seq_dir = os.path.join(tmp, seq_name)
            os.makedirs(seq_dir, exist_ok=True)
            store.write_manifest(seq_dir, {"version": 1, "name": seq_name, "segments": [], "takes": []})

            captured_reqs = []
            captured_expected = []

            def _fake_request_video_build(req):
                captured_reqs.append(dict(req))
                return {"ok": True}

            orig_expected = timeline_node.expected_video_export

            def _spy_expected(req, manifest, spec):
                captured_expected.append(dict(req))
                return orig_expected(req, manifest, spec)

            project = {
                "id": "proj_m",
                "revision": 1,
                "name": "Mastered",
                "sequence": seq_name,
                "profile": "p1",
                "profile_sha256": "0" * 64,
                "profile_snapshot": {"output_fps": 24},
                "prepared": {
                    "settings": {"width": 64, "height": 64, "context_frames": 39, "carry_audio": True, "ref_image_size": "match"},
                    "timeline": {
                        "version": 1,
                        "prompt": "",
                        "boxes": [{"id": "b1", "frames": 22, "prompt": "a", "seed": 1, "cut": True}],
                    },
                },
            }
            fake_records = SimpleNamespace(get_project=lambda pid: project)
            fake_artifacts = SimpleNamespace(snapshot=lambda *a, **k: {"id": "art_1"})
            api = service.TimelineAPI(fake_records, None, None, artifacts=fake_artifacts)

            with (
                mock.patch.object(nodes, "sequences_root", return_value=tmp),
                mock.patch.object(nodes, "wait_full_video", return_value=None),
                mock.patch.object(timeline_node, "request_video_build", side_effect=_fake_request_video_build),
                mock.patch.object(timeline_node, "expected_video_export", side_effect=_spy_expected),
            ):
                # Calling export_project with mastering flags forwards all 3 flags into request_video_build
                # AND expected_video_export produces a distinct fingerprint vs default mastering!
                try:
                    api.export_project(
                        "proj_m",
                        {
                            "kind": "video",
                            "expected_revision": 1,
                            "quality": "master",
                            "color_match": "scene_lock",
                            "declick_seams": True,
                            "balance_clips": True,
                        },
                    )
                except Exception:
                    # No actual video file written by fake_request_video_build; we verify request forwarding & fingerprint below.
                    pass

            self.assertEqual(len(captured_reqs), 1)
            self.assertEqual(captured_reqs[0]["color_match"], "scene_lock")
            self.assertTrue(captured_reqs[0]["declick_seams"])
            self.assertTrue(captured_reqs[0]["balance_clips"])

            # Verify service.export_project enforces mastering option matching against cached full_video records:
            # an unmastered manifest record with the same source fingerprint must NOT satisfy a mastered request,
            # while a matching mastered record MUST succeed and return `mastering` metadata.
            from h3_continuity import delivery
            from h3_continuity.timeline_api.contracts import APIError
            seg_file = os.path.join(seq_dir, "seg_0001.mp4")
            with open(seg_file, "wb") as f:
                f.write(b"\x00" * 32)
            full_file = os.path.join(seq_dir, "full_video.mp4")
            with open(full_file, "wb") as f:
                f.write(b"\x00" * 32)
            seg_entry = {
                "index": 1,
                "stem": "seg_0001",
                "frames": 22,
                "context_frames": 0,
                "video": {"file": "seg_0001.mp4", "frames": 22, "fps": 24, "width": 64, "height": 64},
                "timeline": {"box": "b1"},
            }
            manifest = {"version": 1, "name": seq_name, "segments": [seg_entry], "takes": []}
            spec = delivery.resolve_delivery_spec(captured_reqs[0], default_crf=16, check_available=False)
            with mock.patch.object(nodes, "sequences_root", return_value=tmp):
                _, cands = timeline_node.expected_video_export(captured_reqs[0], manifest, spec)
            fp = cands[0][1]
            self.assertIsNotNone(fp)
            # 1) Unmastered cached full_video -> rejected with export_failed (422)
            manifest["full_video"] = {"file": "full_video.mp4", "sources": fp, "output_frames": 22}
            store.write_manifest(seq_dir, manifest)
            with (
                mock.patch.object(nodes, "sequences_root", return_value=tmp),
                mock.patch.object(nodes, "wait_full_video", return_value=None),
                mock.patch.object(timeline_node, "request_video_build", return_value={"ok": True}),
            ):
                with self.assertRaises(APIError):
                    api.export_project(
                        "proj_m",
                        {
                            "kind": "video",
                            "expected_revision": 1,
                            "quality": "master",
                            "color_match": "scene_lock",
                            "declick_seams": True,
                            "balance_clips": True,
                        },
                    )
            # 2) Mastered cached full_video matching requested options -> accepted and returns mastering
            mastering_opts = sm.normalize_options(captured_reqs[0])
            manifest["full_video"]["mastering"] = mastering_opts
            store.write_manifest(seq_dir, manifest)
            with (
                mock.patch.object(nodes, "sequences_root", return_value=tmp),
                mock.patch.object(nodes, "wait_full_video", return_value=None),
                mock.patch.object(timeline_node, "request_video_build", return_value={"ok": True}),
            ):
                out = api.export_project(
                    "proj_m",
                    {
                        "kind": "video",
                        "expected_revision": 1,
                        "quality": "master",
                        "color_match": "scene_lock",
                        "declick_seams": True,
                        "balance_clips": True,
                    },
                )
            self.assertEqual(out["mastering"], mastering_opts)
            self.assertNotEqual(sm.cache_tag(fp, mastering_opts), sm.cache_tag(fp, None))

    def test_scene_lock_continuation_seam_no_frame0_brightness_overshoot_media_and_track_output(self):
        # Clip A body sits near 0.40 and ramps to 0.54 at its tail; Clip B starts at 0.42 (matching Clip A body),
        # so scene_lock assigns a positive boundary_delta_lab ramp on Clip B frame 0.
        # Grading overlap at frame 0 keeps incoming_gain residual so frame 0 of Clip B matches Clip A's tail
        # without stacking full-gap incoming_gain on top of boundary_delta_lab.
        n_a, n_b, n_ov = 22, 17, 5
        clip_a = np.full((n_a, 48, 48, 3), 0.40, dtype=np.float32)
        for t in range(n_a - 6, n_a):
            frac = (t - (n_a - 6) + 1) / 6.0
            clip_a[t] = 0.40 + 0.14 * frac  # ends at 0.54
        clip_b = np.full((n_b, 48, 48, 3), 0.42, dtype=np.float32)
        ov_b = np.full((n_ov, 48, 48, 3), 0.42, dtype=np.float32)

        seg_a = os.path.join(self.folder, "A.mp4")
        seg_b = os.path.join(self.folder, "B.mp4")
        ov_path = os.path.join(self.folder, "B_overlap.mp4")
        media.write_segment_video(seg_a, torch.from_numpy(clip_a), 24, 12, color_space="sRGB", codec="H.264")
        media.write_segment_video(seg_b, torch.from_numpy(clip_b), 24, 12, color_space="sRGB", codec="H.264")
        media.write_segment_video(ov_path, torch.from_numpy(ov_b), 24, 12, color_space="sRGB", codec="H.264")

        # 1. media.build_full_video
        out_media = os.path.join(self.folder, "media_scene_lock.mp4")
        report = {}
        written, _ = media.build_full_video(
            out_media,
            [seg_a, seg_b],
            None,
            12,
            seams=[None, {"overlap": ov_path}],
            report=report,
            color_match="scene_lock",
            window_scenes=[
                {"scene_id": 0, "is_anchor_candidate": True, "continues_prev": False},
                {"scene_id": 0, "is_anchor_candidate": True, "continues_prev": True},
            ],
        )
        self.assertEqual(written, out_media)
        self.assertEqual(report["blended_seams"], 1)
        frames_media = _decode_mp4_video_rgb(out_media).astype(np.float32) / 255.0
        self.assertEqual(frames_media.shape[0], n_a + n_b)

        # 2. track_output.build
        tr_boxes = [
            {**box("A", n_a, cut=True, exact=True), "track": "v1", "start": 0},
            {**box("B", n_b, cut=False, exact=True), "track": "v1", "start": n_a},
        ]
        parsed_tracks = parse(
            tr_boxes,
            tracks=[{"id": "v1", "type": "video", "name": "Track 1"}],
            requires=["timeline-tracks-1"],
        )
        manifest = {
            "segments": [
                {
                    "index": 1,
                    "stem": "A",
                    "frames": n_a,
                    "context_frames": 0,
                    "timeline": {"box": "A"},
                    "video": {"file": "A.mp4", "fps": 24, "frames": n_a, "width": 48, "height": 48},
                },
                {
                    "index": 2,
                    "stem": "B",
                    "frames": n_b + n_ov,
                    "context_frames": n_ov,
                    "timeline": {"box": "B"},
                    "video": {
                        "file": "B.mp4",
                        "fps": 24,
                        "frames": n_b,
                        "width": 48,
                        "height": 48,
                        "overlap": {"file": "B_overlap.mp4", "fps": 24, "frames": n_ov, "color_space": "sRGB"},
                    },
                },
            ]
        }
        rec, note = track_output.build(
            self.folder,
            "seam_test",
            parsed_tracks,
            manifest,
            12,
            mode="full",
            quality="master",
            mastering={"color_match": "scene_lock"},
        )
        self.assertEqual(note, "")
        self.assertIsNotNone(rec)
        frames_track = _decode_mp4_video_rgb(os.path.join(self.folder, rec["file"])).astype(np.float32) / 255.0
        self.assertEqual(frames_track.shape[0], n_a + n_b)

        a_tail_media = float(frames_media[n_a - 1].mean())
        b0_media = float(frames_media[n_a].mean())
        a_tail_track = float(frames_track[n_a - 1].mean())
        b0_track = float(frames_track[n_a].mean())

        # Frame 0 of Clip B matches Clip A tail without brightness overshoot in both pipelines.
        self.assertLess(abs(b0_media - a_tail_media), 0.025, f"media seam jump: tail={a_tail_media:.4f}, b0={b0_media:.4f}")
        self.assertLessEqual(b0_media, a_tail_media + 0.015, f"media frame-0 overshoot: tail={a_tail_media:.4f}, b0={b0_media:.4f}")
        self.assertLess(abs(b0_track - a_tail_track), 0.025, f"track seam jump: tail={a_tail_track:.4f}, b0={b0_track:.4f}")
        self.assertLessEqual(b0_track, a_tail_track + 0.015, f"track frame-0 overshoot: tail={a_tail_track:.4f}, b0={b0_track:.4f}")
        # Both pipelines agree on seam luminance.
        self.assertLess(abs(b0_media - b0_track), 0.015)

    def test_identity_grader_with_boundary_ramp_grades_overlap_and_keeps_residual_gain_near_one(self):
        from h3_continuity import color

        grader = sm.ClipColorGrader.identity()
        grader.boundary_delta_lab = (8.0, 0.0, 0.0)
        grader.boundary_ramp_frames = 12
        self.assertTrue(grader.is_identity)

        raw_ov = np.full((4, 16, 16, 3), 0.42, dtype=np.float32)
        expected_f0 = grader.grade_in_space(raw_ov[0], "sRGB", color, frame_idx=0, total_frames=20)
        tail = [expected_f0.copy() for _ in range(4)]

        # Without frame-0 overlap grading, ungraded overlap would trigger full-gap gain near 1.12.
        _, ungraded_gain, applied_ungraded = media._blend_continuation_seam(tail, raw_ov, k=1, hdr=False, space="sRGB", color_mod=color)
        self.assertTrue(applied_ungraded)
        self.assertGreater(ungraded_gain, 1.08)

        # With shared _grade_overlap_frames, identity grader + active boundary ramp grades overlap at frame 0
        # so incoming_gain stays near 1.0.
        graded_ov = media._grade_overlap_frames(raw_ov, grader, "sRGB", color, total_frames=20)
        np.testing.assert_allclose(graded_ov[0], expected_f0, rtol=0.0, atol=1e-6)
        _, residual_gain, applied = media._blend_continuation_seam(tail, graded_ov, k=1, hdr=False, space="sRGB", color_mod=color)
        self.assertTrue(applied)
        self.assertAlmostEqual(residual_gain, 1.0, delta=0.01)

        # Pure identity grader with zero boundary delta is a no-op.
        pure_id = sm.ClipColorGrader.identity()
        untouched = media._grade_overlap_frames(raw_ov, pure_id, "sRGB", color, total_frames=20)
        self.assertIs(untouched, raw_ov)

    def test_hdr_and_hdr_pq_seam_blend_exposure_gain_preserves_highlights_above_sdr_white(self):
        from h3_continuity import color

        for space, hi_val in (("HDR", 0.92), ("HDR PQ", 0.80)):
            sdr_mid = torch.full((16, 8, 3), 0.40, dtype=torch.float32)
            hdr_mid = color.convert(sdr_mid, "sRGB", space).numpy()
            hdr_hi = np.full((16, 8, 3), hi_val, dtype=np.float32)
            frame = np.concatenate([hdr_mid, hdr_hi], axis=1)

            for gain in (1.10, 0.90):
                adj = media._apply_exposure_gain(frame, gain, space, color)
                raw_scaled = np.clip(frame * np.float32(gain), 0.0, 1.0)

                # Must not simply multiply raw non-linear HDR code values.
                self.assertGreater(float(np.abs(adj[:, 8:] - raw_scaled[:, 8:]).max()), 0.03)

                # Midtone region matches perceptual sRGB projection gain cleanly.
                expected_mid = color.convert((sdr_mid * gain).clamp(0.0, 1.0), "sRGB", space).numpy()
                np.testing.assert_allclose(adj[:, :8], expected_mid, rtol=0.0, atol=1e-4)

                # Specular highlights above SDR white stay preserved (no raw-code blowup or crush).
                sdr_white_hdr = float(color.convert(torch.ones((1, 1, 3), dtype=torch.float32), "sRGB", space).mean())
                hi_mean = float(adj[:, 8:].mean())
                hi_shift = abs(hi_mean - hi_val)
                raw_shift = abs(float(raw_scaled[:, 8:].mean()) - hi_val)
                self.assertGreater(hi_mean, sdr_white_hdr + 0.08, f"{space} gain={gain}: highlight dropped near SDR white")
                self.assertLess(hi_shift, raw_shift * 0.50, f"{space} gain={gain}: hi_shift={hi_shift}, raw={raw_shift}")

            # End-to-end _blend_continuation_seam in HDR / HDR PQ preserves highlights above SDR white.
            sdr_mid_bright = torch.full((16, 8, 3), 0.44, dtype=torch.float32)
            hdr_mid_bright = color.convert(sdr_mid_bright, "sRGB", space).numpy()
            tail_frame = np.concatenate([hdr_mid_bright, hdr_hi], axis=1)
            tail = [tail_frame.copy() for _ in range(4)]
            overlap = np.stack([frame.copy() for _ in range(4)], axis=0)

            blended, gain, applied = media._blend_continuation_seam(
                tail, overlap, k=1, hdr=True, space=space, color_mod=color
            )
            self.assertTrue(applied)
            self.assertGreater(gain, 1.01)
            # Highlight half of blended tail stays near hi_val without blowing up via raw multiplication.
            self.assertAlmostEqual(float(blended[-1][:, 8:].mean()), hi_val, delta=0.025)

    def test_hdr_pq_midtone_seam_closure_and_highlight_only_no_midtone_shift(self):
        from h3_continuity import color

        # 1. Full midtone +10% step in HDR PQ: gain estimation and application share the perceptual sRGB domain,
        # closing the midtone seam fully instead of under-correcting ~50% from raw PQ code values.
        sdr_a = torch.full((16, 16, 3), 0.44, dtype=torch.float32)
        sdr_o = torch.full((16, 16, 3), 0.40, dtype=torch.float32)
        pq_a = color.convert(sdr_a, "sRGB", "HDR PQ").numpy()
        pq_o = color.convert(sdr_o, "sRGB", "HDR PQ").numpy()

        tail = [pq_a.copy() for _ in range(4)]
        overlap = np.stack([pq_o.copy() for _ in range(4)], axis=0)
        # Also exercise color_mod=None resolution and target_space taking precedence over boolean hdr=False.
        blended, gain, applied = media._blend_continuation_seam(
            tail, overlap, k=1, hdr=False, space="HDR PQ", color_mod=None
        )
        self.assertTrue(applied)
        self.assertAlmostEqual(gain, 1.10, delta=0.01)
        adjusted_o = media._apply_exposure_gain(pq_o, gain, "HDR PQ", color)
        np.testing.assert_allclose(adjusted_o, pq_a, rtol=0.0, atol=5e-3)
        np.testing.assert_allclose(blended[-1], pq_a, rtol=0.0, atol=5e-3)

        # 2. Specular-highlight-only difference above SDR white must NOT shift already-matching midtones.
        for space, hi_a, hi_o in (("HDR PQ", 0.88, 0.70), ("HDR", 0.95, 0.85)):
            sdr_mid = torch.full((16, 8, 3), 0.40, dtype=torch.float32)
            hdr_mid = color.convert(sdr_mid, "sRGB", space).numpy()
            tail_frame = np.concatenate([hdr_mid, np.full((16, 8, 3), hi_a, dtype=np.float32)], axis=1)
            ov_frame = np.concatenate([hdr_mid, np.full((16, 8, 3), hi_o, dtype=np.float32)], axis=1)
            tail_hi = [tail_frame.copy() for _ in range(4)]
            ov_hi = np.stack([ov_frame.copy() for _ in range(4)], axis=0)

            blended_hi, gain_hi, applied_hi = media._blend_continuation_seam(
                tail_hi, ov_hi, k=1, hdr=True, space=space, color_mod=color
            )
            self.assertTrue(applied_hi)
            self.assertAlmostEqual(gain_hi, 1.0, delta=1e-6)
            np.testing.assert_allclose(blended_hi[-1][:, :8], hdr_mid, rtol=0.0, atol=1e-6)


if __name__ == "__main__":
    unittest.main()
