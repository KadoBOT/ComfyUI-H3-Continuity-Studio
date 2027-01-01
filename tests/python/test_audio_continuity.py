import math
import unittest

import numpy as np
import torch

from tests.continuity_support import enable_comfy_cpu

enable_comfy_cpu()

from h3_continuity import audio_continuity, audio_halo, latents


def _rms(x: torch.Tensor) -> float:
    return float(x.float().pow(2).mean().sqrt().item())


def _rms_db(x: torch.Tensor) -> float:
    return 20.0 * math.log10(max(1e-12, _rms(x)))


def _make_colored_noise(
    num_samples: int,
    sample_rate: int,
    *,
    exponent: float,
    target_rms: float,
    channels: int = 2,
    seed: int = 42,
) -> torch.Tensor:
    """Synthesize exact power-law noise `PSD(f) ~ 1 / f^exponent` (`0.0` = white, `1.0` = pink)."""
    gen = torch.Generator().manual_seed(seed)
    white = torch.randn((channels, num_samples), generator=gen, dtype=torch.float32)
    spec = torch.fft.rfft(white, dim=-1)
    freqs = torch.fft.rfftfreq(num_samples, d=1.0 / float(sample_rate))
    # Amplitude scales as f^(-exponent / 2) so PSD = |A|^2 ~ f^(-exponent).
    amp = torch.zeros_like(freqs)
    pos = freqs >= 40.0
    amp[pos] = torch.pow(freqs[pos] / 1000.0, -0.5 * float(exponent))
    low = (freqs > 0.0) & (freqs < 40.0)
    if bool(low.any()):
        amp[low] = math.pow(40.0 / 1000.0, -0.5 * float(exponent))
    colored = torch.fft.irfft(spec * amp.unsqueeze(0), n=num_samples, dim=-1)
    colored = colored - colored.mean(dim=-1, keepdim=True)
    cur = colored.pow(2).mean(dim=-1, keepdim=True).sqrt().clamp_min(1e-9)
    return colored * (float(target_rms) / cur)


def _make_speech_latent_bursts(
    channels: int,
    spatial: int,
    ticks: int,
    *,
    spans: list[tuple[int, int]],
    seed: int,
) -> tuple[torch.Tensor, torch.Tensor]:
    """Build deterministic high-energy speech/transient bursts on H3's 40 Hz audio latent grid."""
    gen = torch.Generator().manual_seed(seed)
    burst = torch.zeros((1, channels, spatial, ticks), dtype=torch.float32)
    mask = torch.zeros((ticks,), dtype=torch.bool)
    t_axis = torch.arange(ticks, dtype=torch.float32)
    ch_phase = torch.linspace(0.0, 3.0 * math.pi, steps=channels, dtype=torch.float32).view(1, channels, 1, 1)
    for idx, (s0, s1) in enumerate(spans):
        s0_c, s1_c = max(0, s0), min(ticks, s1)
        if s1_c <= s0_c:
            continue
        mask[s0_c:s1_c] = True
        local_t = t_axis[s0_c:s1_c].view(1, 1, 1, -1)
        # Multi-channel formant carrier + rapid consonant transient onset spike at s0_c
        carrier = 1.35 * torch.sin(0.9 * local_t + ch_phase + idx) + 0.75 * torch.cos(1.7 * local_t - 0.5 * ch_phase)
        jitter = 0.35 * torch.randn((1, channels, spatial, s1_c - s0_c), generator=gen)
        seg = carrier + jitter
        # Sharp plosive onset transient on opening 2 ticks of each burst
        onset_sign = torch.where(
            (torch.arange(channels) % 2 == 0).view(1, channels, 1, 1),
            torch.ones((1, channels, 1, 1)),
            -torch.ones((1, channels, 1, 1)),
        )
        seg[..., :1] += 1.6 * onset_sign
        if s1_c - s0_c >= 2:
            seg[..., 1:2] -= 1.2 * onset_sign
        burst[..., s0_c:s1_c] = seg
    return burst, mask


class AudioLatentContinuityTest(unittest.TestCase):
    def test_shape_and_dtype_compatibility_3d_4d_fp16_bf16_fp32_and_zero_carry_error(self):
        gen = torch.Generator().manual_seed(20261226)
        shapes = [
            (1, 32, 2, 160),  # Native H3 stereo BigVGAN 40 Hz audio latent
            (2, 32, 1, 120),  # 4D mono batched
            (1, 32, 140),     # 3D (B, C, T_ticks)
        ]
        dtypes = [torch.float32, torch.float16, torch.bfloat16]

        for shape in shapes:
            root_f32 = 0.12 * torch.randn(shape, generator=gen, dtype=torch.float32) + 0.15
            drifted_f32 = (
                0.28 * torch.randn(shape, generator=gen, dtype=torch.float32)
                + 0.85
            )
            for dtype in dtypes:
                root = root_f32.to(dtype=dtype)
                cur = drifted_f32.to(dtype=dtype)
                out = audio_continuity.stabilize_audio_latent_continuity(
                    cur,
                    root,
                    ctx_ticks=32,
                    end_ticks=16,
                    strength=1.0,
                )
                self.assertEqual(tuple(out.shape), shape)
                self.assertEqual(out.dtype, dtype)
                self.assertTrue(torch.isfinite(out.float()).all())

                # Frozen :ctx_ticks and -end_ticks: must have exact 0.0 carry error across all dtypes
                carry_err_head = float((out[..., :32].float() - cur[..., :32].float()).abs().max().item())
                carry_err_tail = float((out[..., -16:].float() - cur[..., -16:].float()).abs().max().item())
                self.assertEqual(carry_err_head, 0.0, f"shape={shape} dtype={dtype} head carryErr={carry_err_head}")
                self.assertEqual(carry_err_tail, 0.0, f"shape={shape} dtype={dtype} tail carryErr={carry_err_tail}")

                if len(shape) == 4 and shape[0] == 1 and shape[2] == 2:
                    dummy_v = torch.zeros((1, 24, 12, 4, 4), dtype=dtype)
                    diff = latents.carried_difference(dummy_v, out, dummy_v[:, :, :5], cur[..., :32])
                    self.assertEqual(diff, 0.0)

        # Strength=0 and fully-frozen spans are strict bit-exact no-ops
        z = torch.randn((1, 32, 2, 64), generator=gen, dtype=torch.float16)
        self.assertTrue(torch.equal(audio_continuity.stabilize_audio_latent_continuity(z, z, strength=0.0), z))
        self.assertTrue(
            torch.equal(audio_continuity.stabilize_audio_latent_continuity(z, z, ctx_ticks=40, end_ticks=24), z)
        )

        with self.assertRaises(ValueError):
            audio_continuity.stabilize_audio_latent_continuity(torch.zeros((32, 64)), z)
        with self.assertRaises(ValueError):
            audio_continuity.stabilize_audio_latent_continuity(z, z, ctx_ticks=-1)

    def test_15_hop_multihop_hiss_and_drift_suppression_leaves_speech_peaks_uncompressed(self):
        gen = torch.Generator().manual_seed(14501)
        ticks = 160      # 4.0 s @ 40 Hz
        ctx_ticks = 40   # 1.0 s frozen continuation carry
        channels, spatial = 32, 2

        # Clean scene root: stationary per-channel baseline + quiet noise floor + active speech bursts
        root_base = 0.25 * torch.randn((1, channels, spatial, 1), generator=gen)
        root_bg = 0.10 * torch.randn((1, channels, spatial, ticks), generator=gen)
        root_speech, _ = _make_speech_latent_bursts(
            channels, spatial, ticks, spans=[(20, 48), (82, 112)], seed=900
        )
        root_z = root_base + root_bg + root_speech
        root_stats = audio_continuity.compute_audio_latent_stats(root_z)

        # Systematic per-hop bias vector simulating autoregressive latent drift + Nyquist 20 Hz metallic hiss
        hop_bias = 0.055 * torch.randn((1, channels, spatial, 1), generator=gen) + 0.045
        alt_sign = torch.where(
            (torch.arange(ticks - ctx_ticks) % 2 == 0).view(1, 1, 1, -1),
            torch.ones((1, 1, 1, ticks - ctx_ticks)),
            -torch.ones((1, 1, 1, ticks - ctx_ticks)),
        )

        prev_unstab = root_z.clone()
        prev_stab = root_z.clone()
        last_speech_burst = None
        last_speech_mask = None

        for hop in range(1, 16):
            free_len = ticks - ctx_ticks
            unit_bg = torch.randn((1, channels, spatial, free_len), generator=gen)
            hf_noise = torch.randn((1, channels, spatial, free_len), generator=gen) * 0.15 + 0.85
            # Speech bursts in free region [40:160], keeping last 30 ticks quiet so carry tail propagates room floor
            speech_full, mask_full = _make_speech_latent_bursts(
                channels, spatial, ticks, spans=[(56, 84), (96, 124)], seed=1000 + hop
            )
            speech_free = speech_full[..., ctx_ticks:]
            last_speech_burst = speech_free
            last_speech_mask = mask_full[ctx_ticks:]

            def _simulate_step(prev_clip: torch.Tensor) -> torch.Tensor:
                carried = prev_clip[..., -ctx_ticks:].clone()
                tail_stats = audio_continuity.compute_audio_latent_stats(carried)
                # Next hop inherits carried tail's mean & noise floor and adds per-hop drift + HF hiss inflation
                gen_mean = tail_stats.bg_mean + hop_bias
                gen_std = tail_stats.bg_rms * 1.11
                hiss = 0.042 * (1.0 + 0.08 * hop) * alt_sign * hf_noise
                free = gen_mean + gen_std * unit_bg + hiss + speech_free
                return torch.cat([carried, free], dim=-1)

            raw_unstab = _simulate_step(prev_unstab)
            prev_unstab = raw_unstab

            raw_stab = _simulate_step(prev_stab)
            carried_ref = raw_stab[..., :ctx_ticks].clone()
            prev_stab = audio_continuity.stabilize_audio_latent_continuity(
                raw_stab,
                root_stats,
                ctx_ticks=ctx_ticks,
                strength=1.0,
            )
            carry_err = float((prev_stab[..., :ctx_ticks] - carried_ref).abs().max().item())
            self.assertEqual(carry_err, 0.0, f"hop {hop}: non-zero carryErr={carry_err}")

        # Evaluate hop-15 drift & HF hiss inflation on free region [ctx_ticks:]
        unstab_stats = audio_continuity.compute_audio_latent_stats(prev_unstab[..., ctx_ticks:])
        stab_stats = audio_continuity.compute_audio_latent_stats(prev_stab[..., ctx_ticks:])

        unstab_mean_drift = float((unstab_stats.bg_mean - root_stats.bg_mean).abs().mean().item())
        stab_mean_drift = float((stab_stats.bg_mean - root_stats.bg_mean).abs().mean().item())
        mean_drift_reduction = 1.0 - (stab_mean_drift / max(1e-8, unstab_mean_drift))

        unstab_rms_drift = float((unstab_stats.bg_rms - root_stats.bg_rms).abs().mean().item())
        stab_rms_drift = float((stab_stats.bg_rms - root_stats.bg_rms).abs().mean().item())
        rms_drift_reduction = 1.0 - (stab_rms_drift / max(1e-8, unstab_rms_drift))

        unstab_hf_drift = float((unstab_stats.bg_hf_rms - root_stats.bg_hf_rms).abs().mean().item())
        stab_hf_drift = float((stab_stats.bg_hf_rms - root_stats.bg_hf_rms).abs().mean().item())
        hf_drift_reduction = 1.0 - (stab_hf_drift / max(1e-8, unstab_hf_drift))

        self.assertGreater(mean_drift_reduction, 0.85, f"mean drift reduction too low: {mean_drift_reduction:.3f}")
        self.assertGreater(rms_drift_reduction, 0.85, f"RMS drift reduction too low: {rms_drift_reduction:.3f}")
        self.assertGreater(hf_drift_reduction, 0.85, f"HF hiss drift reduction too low: {hf_drift_reduction:.3f}")

        # Verify active speech/transient peaks (> p60 energy ticks) are 100% uncompressed on a single pass
        assert last_speech_burst is not None and last_speech_mask is not None
        pre_last = torch.cat(
            [
                prev_stab[..., :ctx_ticks],
                (root_base + 0.70) + 0.28 * torch.randn((1, channels, spatial, ticks - ctx_ticks), generator=gen)
                + last_speech_burst,
            ],
            dim=-1,
        )
        post_last = audio_continuity.stabilize_audio_latent_continuity(pre_last, root_stats, ctx_ticks=ctx_ticks)
        pre_free = pre_last[..., ctx_ticks:]
        post_free = post_last[..., ctx_ticks:]

        # Every tick above p60 energy (away from 4-tick seam ramp) undergoes pure baseline shift (zero AC compression!)
        e_free = audio_continuity._compute_tick_activity_energy(pre_free)
        e_p60 = torch.quantile(e_free, 0.60, dim=-1, keepdim=True)
        hi_mask = (e_free[0] > e_p60[0]) & (torch.arange(ticks - ctx_ticks) >= 8)
        self.assertGreater(int(hi_mask.sum()), 15)

        delta_hi = post_free[..., hi_mask] - pre_free[..., hi_mask]
        # Pure constant baseline shift across all >p60 ticks => zero tick-to-tick variation in (post - pre)!
        ac_distortion = float((delta_hi - delta_hi.mean(dim=-1, keepdim=True)).abs().max().item())
        self.assertLess(ac_distortion, 1e-5, f"active >p60 speech ticks were compressed: {ac_distortion}")

        # Speech burst SNR improves substantially at hop 15 compared to unstabilized chain
        sp_idx = last_speech_mask
        bg_idx = ~last_speech_mask
        snr_unstab = _rms_db(prev_unstab[..., ctx_ticks:][..., sp_idx] - unstab_stats.bg_mean) - _rms_db(
            prev_unstab[..., ctx_ticks:][..., bg_idx] - unstab_stats.bg_mean
        )
        snr_stab = _rms_db(prev_stab[..., ctx_ticks:][..., sp_idx] - stab_stats.bg_mean) - _rms_db(
            prev_stab[..., ctx_ticks:][..., bg_idx] - stab_stats.bg_mean
        )
        self.assertGreater(snr_stab - snr_unstab, 6.0)

    def test_15_hop_pure_ambient_chain_without_speech_suppresses_hiss_above_85_percent(self):
        gen = torch.Generator().manual_seed(7721)
        ticks, ctx_ticks = 120, 32
        root = 0.09 * torch.randn((1, 32, 2, ticks), generator=gen) - 0.12
        bias = 0.06 * torch.ones((1, 32, 2, 1))
        alt = torch.where(
            (torch.arange(ticks - ctx_ticks) % 2 == 0).view(1, 1, 1, -1), 1.0, -1.0
        )

        u_cur = root.clone()
        s_cur = root.clone()
        for _ in range(15):
            noise = torch.randn((1, 32, 2, ticks - ctx_ticks), generator=gen)

            def _hop(prev_z: torch.Tensor) -> torch.Tensor:
                c = prev_z[..., -ctx_ticks:].clone()
                st = audio_continuity.compute_audio_latent_stats(c)
                free = (st.bg_mean + bias) + (st.bg_rms * 1.12) * noise + 0.05 * alt
                return torch.cat([c, free], dim=-1)

            u_cur = _hop(u_cur)
            s_raw = _hop(s_cur)
            s_cur = audio_continuity.stabilize_audio_latent_continuity(s_raw, root, ctx_ticks=ctx_ticks)
            self.assertEqual(float((s_cur[..., :ctx_ticks] - s_raw[..., :ctx_ticks]).abs().max()), 0.0)

        r_st = audio_continuity.compute_audio_latent_stats(root)
        u_st = audio_continuity.compute_audio_latent_stats(u_cur[..., ctx_ticks:])
        s_st = audio_continuity.compute_audio_latent_stats(s_cur[..., ctx_ticks:])

        mean_red = 1.0 - float((s_st.bg_mean - r_st.bg_mean).abs().mean()) / float(
            (u_st.bg_mean - r_st.bg_mean).abs().mean()
        )
        hf_red = 1.0 - float((s_st.bg_hf_rms - r_st.bg_hf_rms).abs().mean()) / float(
            (u_st.bg_hf_rms - r_st.bg_hf_rms).abs().mean()
        )
        self.assertGreater(mean_red, 0.85)
        self.assertGreater(hf_red, 0.85)


class SceneRoomToneAndCrossbedTest(unittest.TestCase):
    def test_minimum_statistics_profile_ignores_440hz_and_speech_bursts_and_recovers_pink_vs_white_tilt(self):
        sr = 32000
        duration_s = 3.0
        n = int(sr * duration_s)
        true_rms = 0.016  # ~ -35.9 dBFS room floor

        white_bed = _make_colored_noise(n, sr, exponent=0.0, target_rms=true_rms, seed=101)
        pink_bed = _make_colored_noise(n, sr, exponent=1.0, target_rms=true_rms, seed=202)

        # Loud 440 Hz pure tone + multi-formant speech bursts across ~62% of the clip + leading dead-zero drop-out
        t = torch.arange(n, dtype=torch.float32) / float(sr)
        burst = torch.zeros((2, n), dtype=torch.float32)
        b1 = (t >= 0.35) & (t <= 1.25)
        b2 = (t >= 1.65) & (t <= 2.60)
        tone_440 = 0.62 * torch.sin(2.0 * math.pi * 440.0 * t)
        formants = (
            0.35 * torch.sin(2.0 * math.pi * 880.0 * t) * (0.5 + 0.5 * torch.sin(2.0 * math.pi * 6.0 * t))
            + 0.25 * torch.cos(2.0 * math.pi * 1760.0 * t)
        )
        burst[:, b1] = (tone_440 + formants)[b1].unsqueeze(0).expand(2, -1)
        burst[:, b2] = (0.55 * tone_440 + 1.2 * formants)[b2].unsqueeze(0).expand(2, -1)

        white_mix = white_bed + burst
        pink_mix = pink_bed + burst
        # Inject dead digital-zero drop-out at opening 100 ms to ensure zero-frames don't pull floor to 0
        white_mix[:, : int(0.10 * sr)] = 0.0
        pink_mix[:, : int(0.10 * sr)] = 0.0

        p_white = audio_continuity.extract_room_tone_profile(white_mix, sr)
        p_pink = audio_continuity.extract_room_tone_profile(pink_mix, sr)

        # White noise ~ 0.0 dB/oct; Pink 1/f noise ~ -3.01 dB/oct
        self.assertAlmostEqual(p_white.spectral_tilt_db_per_oct, 0.0, delta=0.75)
        self.assertAlmostEqual(p_pink.spectral_tilt_db_per_oct, -3.01, delta=0.85)
        self.assertGreater(p_white.spectral_tilt_db_per_oct - p_pink.spectral_tilt_db_per_oct, 2.1)

        # Recovered noise-floor RMS must match underlying 0.016 room bed within 1.2 dB (ignoring +32 dB bursts!)
        white_err_db = abs(20.0 * math.log10(float(p_white.rms.mean()) / true_rms))
        pink_err_db = abs(20.0 * math.log10(float(p_pink.rms.mean()) / true_rms))
        self.assertLess(white_err_db, 1.2, f"white RMS err={white_err_db:.2f} dB")
        self.assertLess(pink_err_db, 1.2, f"pink RMS err={pink_err_db:.2f} dB")

        # Verify 440 Hz bin has zero spike leakage compared to neighboring non-440 Hz bins (300 Hz & 620 Hz)
        bin_440 = int(torch.argmin((p_white.freqs - 440.0).abs()).item())
        bin_300 = int(torch.argmin((p_white.freqs - 300.0).abs()).item())
        bin_620 = int(torch.argmin((p_white.freqs - 620.0).abs()).item())
        neighbor_psd = 0.5 * (float(p_white.psd[:, bin_300].mean()) + float(p_white.psd[:, bin_620].mean()))
        spike_db = 10.0 * math.log10(float(p_white.psd[:, bin_440].mean()) / max(1e-18, neighbor_psd))
        self.assertLess(abs(spike_db), 2.0, f"440 Hz burst leaked into room profile: {spike_db:.2f} dB")

        # Even a 100%-duty-cycle continuous 440 Hz pure tone is notched out by the 17-bin spectral median clamp
        cont_440 = pink_bed + 0.50 * tone_440.unsqueeze(0).expand(2, -1)
        p_cont = audio_continuity.extract_room_tone_profile(cont_440, sr)
        self.assertAlmostEqual(p_cont.spectral_tilt_db_per_oct, -3.01, delta=0.95)
        cont_neighbor = 0.5 * (float(p_cont.psd[:, bin_300].mean()) + float(p_cont.psd[:, bin_620].mean()))
        cont_spike_db = 10.0 * math.log10(float(p_cont.psd[:, bin_440].mean()) / max(1e-18, cont_neighbor))
        self.assertLess(abs(cont_spike_db), 2.0)

    def test_match_scene_room_tone_fills_digital_zero_dropouts_matches_color_ducks_speech_no_clipping(self):
        sr = 32000
        n = 2 * sr
        root_rms = 0.020
        root_wave = _make_colored_noise(n, sr, exponent=1.0, target_rms=root_rms, seed=303)
        profile = audio_continuity.extract_room_tone_profile(root_wave, sr)

        # Same-scene cut clip: dead digital-zero gaps [0..0.45s], [0.95..1.45s], [1.75..2.0s]
        # + near-full-scale speech bursts peaking at 0.985 to stress anti-clipping headroom guard
        t = torch.arange(n, dtype=torch.float32) / float(sr)
        cut_clip = torch.zeros((2, n), dtype=torch.float32)
        w1 = (t >= 0.45) & (t < 0.95)
        w2 = (t >= 1.45) & (t < 1.75)
        env1 = torch.sin(math.pi * (t[w1] - 0.45) / 0.50).pow(0.4)
        env2 = torch.sin(math.pi * (t[w2] - 1.45) / 0.30).pow(0.4)
        speech1 = 0.985 * env1 * (0.7 * torch.sin(2.0 * math.pi * 220.0 * t[w1]) + 0.3 * torch.sin(2.0 * math.pi * 1100.0 * t[w1]))
        speech2 = 0.960 * env2 * torch.sin(2.0 * math.pi * 330.0 * t[w2])
        cut_clip[:, w1] = speech1.unsqueeze(0).expand(2, -1)
        cut_clip[:, w2] = speech2.unsqueeze(0).expand(2, -1)

        matched = audio_continuity.match_scene_room_tone(cut_clip, profile, sr, join="cut", seed=77)
        self.assertIsInstance(matched, torch.Tensor)
        self.assertEqual(tuple(matched.shape), (2, n))
        # Strict anti-clipping guarantee
        self.assertLessEqual(float(matched.abs().max().item()), 1.0)

        # Dead-zero gaps are filled smoothly to match root_rms (~0.020) with pink spectral tilt
        gap1 = matched[:, int(0.08 * sr) : int(0.38 * sr)]
        gap2 = matched[:, int(1.03 * sr) : int(1.37 * sr)]
        self.assertEqual(_rms(cut_clip[:, int(0.08 * sr) : int(0.38 * sr)]), 0.0)
        self.assertLess(abs(_rms_db(gap1) - _rms_db(root_wave)), 1.5)
        self.assertLess(abs(_rms_db(gap2) - _rms_db(root_wave)), 1.5)

        gap_profile = audio_continuity.extract_room_tone_profile(gap1, sr, n_fft=512, hop_length=128)
        self.assertLess(gap_profile.spectral_tilt_db_per_oct, -1.8)

        # Active dialogue interior remains crystal clear & uncolored (correlation > 0.999)
        sp_orig = cut_clip[:, int(0.52 * sr) : int(0.88 * sr)].flatten()
        sp_out = matched[:, int(0.52 * sr) : int(0.88 * sr)].flatten()
        corr = float((sp_orig * sp_out).sum() / (sp_orig.norm() * sp_out.norm()))
        self.assertGreater(corr, 0.999)

        # Shifted background hiss color: quiet white hiss clip is re-colored toward root's warm pink HVAC profile
        shifted_white = _make_colored_noise(n, sr, exponent=0.0, target_rms=root_rms * 1.1, seed=404)
        recolored = audio_continuity.match_scene_room_tone(shifted_white, profile, sr, join="cut", seed=88)
        recolored_prof = audio_continuity.extract_room_tone_profile(recolored, sr)
        self.assertLess(recolored_prof.spectral_tilt_db_per_oct, -1.8)

        # join="new_scene" is a strict no-op (never bleeds prior room tone into a new scene)
        new_scene_out = audio_continuity.match_scene_room_tone(cut_clip, profile, sr, join="new_scene")
        self.assertTrue(torch.equal(new_scene_out, cut_clip))

        # Shape & type preservation: 1D, 3D [B, C, L], fp16, and NumPy ndarray
        m_1d = audio_continuity.match_scene_room_tone(cut_clip[0], profile, sr)
        self.assertEqual(tuple(m_1d.shape), (n,))
        m_3d = audio_continuity.match_scene_room_tone(cut_clip.unsqueeze(0).half(), profile, sr)
        self.assertEqual(tuple(m_3d.shape), (1, 2, n))
        self.assertEqual(m_3d.dtype, torch.float16)
        m_np = audio_continuity.match_scene_room_tone(cut_clip.numpy(), profile, sr)
        self.assertIsInstance(m_np, np.ndarray)
        self.assertEqual(m_np.shape, (2, n))

    def test_equal_power_crossfade_and_crossbed_preserve_constant_rms_power_sin2_plus_cos2(self):
        sr = 32000
        fade_s = 0.10  # 100 ms (3200 samples) for high-precision RMS window measurement
        fade_n = int(fade_s * sr)

        # Verify exact sin^2 + cos^2 == 1.0 weight identity via unit impulse/constant basis test
        theta = ((torch.arange(fade_n, dtype=torch.float64) + 0.5) / float(fade_n)) * (0.5 * math.pi)
        power_sum = torch.sin(theta).pow(2) + torch.cos(theta).pow(2)
        self.assertLess(float((power_sum - 1.0).abs().max().item()), 1e-12)

        # Monte Carlo ensemble over 32 independent uncorrelated room-tone pairs to measure exact seam RMS trajectory
        n_seg = sr  # 1.0 s each
        target_rms = 0.05
        eq_mid_powers: list[float] = []
        lin_mid_powers: list[float] = []
        bed_mid_powers: list[float] = []

        for trial in range(24):
            a = _make_colored_noise(n_seg, sr, exponent=1.0, target_rms=target_rms, seed=5000 + trial * 2)
            b = _make_colored_noise(n_seg, sr, exponent=1.0, target_rms=target_rms, seed=5001 + trial * 2)

            # 1. Direct overlap equal_power_crossfade (L_a + L_b - fade_n)
            eq = audio_continuity.equal_power_crossfade(a, b, fade_n)
            self.assertEqual(eq.shape[-1], 2 * n_seg - fade_n)
            mid_start = n_seg - fade_n + fade_n // 4
            mid_end = n_seg - fade_n + (3 * fade_n) // 4
            eq_mid_powers.append(float(eq[:, mid_start:mid_end].pow(2).mean().item()))

            # Compare against naive linear crossfade (suffers -3.01 dB power dip at midpoint!)
            w_lin = torch.linspace(0.0, 1.0, steps=fade_n).unsqueeze(0)
            lin_seamed = (1.0 - w_lin) * a[:, -fade_n:] + w_lin * b[:, :fade_n]
            lin_mid_powers.append(float(lin_seamed[:, fade_n // 4 : (3 * fade_n) // 4].pow(2).mean().item()))

            # 2. Timeline-length-preserving crossbed_same_scene_cut_audio (exact L_a + L_b samples!)
            prof = audio_continuity.extract_room_tone_profile(a, sr)
            crossbedded = audio_continuity.crossbed_same_scene_cut_audio(
                a,
                b,
                sr,
                root_profile=prof,
                join="cut",
                crossfade_seconds=fade_s,
                preserve_length=True,
                match_room_tone=False,
                seed=trial,
            )
            self.assertEqual(crossbedded.shape[-1], 2 * n_seg)
            bed_mid_powers.append(
                float(crossbedded[:, n_seg - fade_n // 2 : n_seg + fade_n // 2].pow(2).mean().item())
            )

        ref_pow = target_rms ** 2
        eq_err_db = abs(10.0 * math.log10(sum(eq_mid_powers) / len(eq_mid_powers) / ref_pow))
        lin_dip_db = 10.0 * math.log10(sum(lin_mid_powers) / len(lin_mid_powers) / ref_pow)
        bed_err_db = abs(10.0 * math.log10(sum(bed_mid_powers) / len(bed_mid_powers) / ref_pow))

        self.assertLess(lin_dip_db, -2.0, f"expected linear crossfade ~-2.6..-3 dB dip, got {lin_dip_db:.2f} dB")
        self.assertLess(eq_err_db, 0.35, f"equal-power overlap RMS drifted by {eq_err_db:.2f} dB")
        self.assertLess(bed_err_db, 0.45, f"crossbed seam RMS drifted by {bed_err_db:.2f} dB")

        # End-to-end cut clip with dead-zero drop-out at seam is filled & cross-bedded seamlessly without clipping
        prev_clip = _make_colored_noise(n_seg, sr, exponent=1.0, target_rms=0.02, seed=801)
        next_dropout = torch.zeros((2, n_seg), dtype=torch.float32)
        t_seg = torch.arange(n_seg, dtype=torch.float32) / float(sr)
        sp_win = (t_seg >= 0.35) & (t_seg <= 0.75)
        next_dropout[:, sp_win] = (0.85 * torch.sin(2.0 * math.pi * 260.0 * t_seg[sp_win])).unsqueeze(0).expand(2, -1)

        joined = audio_continuity.crossbed_same_scene_cut_audio(prev_clip, next_dropout, sr, join="cut", seed=99)
        self.assertEqual(tuple(joined.shape), (2, 2 * n_seg))
        self.assertLessEqual(float(joined.abs().max().item()), 1.0)
        # Opening 250 ms of next_dropout (originally dead digital 0.0) now carries continuous room tone
        seam_after = joined[:, n_seg + int(0.02 * sr) : n_seg + int(0.25 * sr)]
        self.assertLess(abs(_rms_db(seam_after) - _rms_db(prev_clip)), 1.6)

        # Anti-phase tonal wave with phase_coherent=True avoids midpoint cancellation
        t_f = torch.arange(4000, dtype=torch.float32) / float(sr)
        sine_pos = (0.2 * torch.sin(2.0 * math.pi * 200.0 * t_f)).unsqueeze(0)
        sine_neg = -sine_pos
        coherent = audio_continuity.equal_power_crossfade(sine_pos, sine_neg, 1600, phase_coherent=True)
        mid_coherent_rms = _rms(coherent[:, 2400:4000])
        self.assertGreater(mid_coherent_rms, 0.12)

    def test_audio_halo_opt_in_hooks_preserve_default_behavior_and_enable_continuity(self):
        from tests.python.test_audio_halo_decode import _ScaleAudioVAE

        vae = _ScaleAudioVAE(hop=800, sample_rate=32000)
        gen = torch.Generator().manual_seed(2026)
        root_z = 0.08 * torch.randn((1, 32, 2, 80), generator=gen)
        drifted_z = 0.25 * torch.randn((1, 32, 2, 80), generator=gen) + 0.45
        drifted_z[..., :20] = root_z[..., -20:]

        # Default behavior (stabilize_strength=0.0, room_tone_profile=None) is bit-identical
        default_wave, sr = audio_halo.decode_audio_halo(vae, drifted_z, core_ticks=32, halo_ticks=16)
        explicit_off, _ = audio_halo.decode_audio_halo(
            vae,
            drifted_z,
            core_ticks=32,
            halo_ticks=16,
            root_audio_latent=root_z,
            stabilize_strength=0.0,
            room_tone_profile=None,
        )
        self.assertTrue(torch.equal(default_wave, explicit_off))

        # Opt-in latent stabilization damps drifted background ticks before BigVGAN decode
        stab_wave, _ = audio_halo.decode_audio_halo(
            vae,
            drifted_z,
            core_ticks=32,
            halo_ticks=16,
            root_audio_latent=root_z,
            stabilize_strength=1.0,
            stabilize_ctx_ticks=20,
        )
        self.assertLess(_rms(stab_wave[:, 20 * 800 :]), _rms(default_wave[:, 20 * 800 :]) * 0.65)

        # Opt-in room_tone_profile + crossbed_cut_audio_waveforms fills dead-zero cut clip
        room_ref = _make_colored_noise(32000, sr, exponent=1.0, target_rms=0.02, seed=12)
        prof = audio_continuity.extract_room_tone_profile(room_ref, sr)
        silent_z = torch.zeros((1, 32, 2, 40))
        filled_wave, _ = audio_halo.decode_audio_halo(
            vae, silent_z, room_tone_profile=prof, room_tone_join="cut"
        )
        self.assertGreater(_rms(filled_wave), 0.012)

        unfilled_new_scene, _ = audio_halo.decode_audio_halo(
            vae, silent_z, room_tone_profile=prof, room_tone_join="new_scene"
        )
        self.assertEqual(_rms(unfilled_new_scene), 0.0)

        joined = audio_halo.crossbed_cut_audio_waveforms(
            [room_ref, torch.zeros_like(room_ref)],
            sr,
            joins=["continue", "cut"],
        )
        self.assertEqual(tuple(joined.shape), (2, 64000))
        self.assertGreater(_rms(joined[:, 36000:60000]), 0.012)

    def test_boundary_edge_cases_short_spans_40_hop_chain_silent_roots_and_seam_speech_ducking(self):
        gen = torch.Generator().manual_seed(9991)

        # 1. Tiny free latent spans (1, 2, 3 free ticks) and 3D <-> 4D root/target adaptation
        root_4d = 0.10 * torch.randn((1, 32, 2, 48), generator=gen)
        for free_ticks in (1, 2, 3):
            z_tiny = 0.25 * torch.randn((1, 32, 2, 10 + free_ticks + 6), generator=gen) + 0.5
            out_tiny = audio_continuity.stabilize_audio_latent_continuity(
                z_tiny, root_4d, ctx_ticks=10, end_ticks=6
            )
            self.assertEqual(tuple(out_tiny.shape), tuple(z_tiny.shape))
            self.assertEqual(float((out_tiny[..., :10] - z_tiny[..., :10]).abs().max()), 0.0)
            self.assertEqual(float((out_tiny[..., -6:] - z_tiny[..., -6:]).abs().max()), 0.0)
            self.assertTrue(torch.isfinite(out_tiny).all())

        # Cross-rank: 4D stereo root -> 3D target and 3D root -> 4D stereo target
        z_3d = 0.20 * torch.randn((1, 32, 64), generator=gen) + 0.4
        out_3d = audio_continuity.stabilize_audio_latent_continuity(z_3d, root_4d, ctx_ticks=16)
        self.assertEqual(tuple(out_3d.shape), (1, 32, 64))
        self.assertEqual(float((out_3d[..., :16] - z_3d[..., :16]).abs().max()), 0.0)

        root_3d = 0.10 * torch.randn((1, 32, 48), generator=gen)
        z_4d = 0.20 * torch.randn((1, 32, 2, 64), generator=gen) + 0.4
        out_4d = audio_continuity.stabilize_audio_latent_continuity(z_4d, root_3d, ctx_ticks=16)
        self.assertEqual(tuple(out_4d.shape), (1, 32, 2, 64))
        self.assertEqual(float((out_4d[..., :16] - z_4d[..., :16]).abs().max()), 0.0)

        # 2. 40-hop long-chain asymptote check (> 90% drift suppression, zero divergence)
        cur_u = root_4d.clone()
        cur_s = root_4d.clone()
        r_stats = audio_continuity.compute_audio_latent_stats(root_4d)
        for _ in range(40):
            n_step = torch.randn((1, 32, 2, 32), generator=gen)
            cur_u = torch.cat([cur_u[..., -16:], cur_u[..., -16:].mean(dim=-1, keepdim=True) + 0.05 + 0.16 * n_step], dim=-1)
            raw_s = torch.cat([cur_s[..., -16:], cur_s[..., -16:].mean(dim=-1, keepdim=True) + 0.05 + 0.16 * n_step], dim=-1)
            cur_s = audio_continuity.stabilize_audio_latent_continuity(raw_s, r_stats, ctx_ticks=16)
            self.assertEqual(float((cur_s[..., :16] - raw_s[..., :16]).abs().max()), 0.0)

        u40 = audio_continuity.compute_audio_latent_stats(cur_u[..., 16:])
        s40 = audio_continuity.compute_audio_latent_stats(cur_s[..., 16:])
        red_40 = 1.0 - float((s40.bg_mean - r_stats.bg_mean).abs().mean()) / float(
            (u40.bg_mean - r_stats.bg_mean).abs().mean()
        )
        self.assertGreater(red_40, 0.90)

        # 3. Dead-silent root, short waveform (< n_fft), mono->stereo crossbed, and boundary speech ducking
        sr = 32000
        dead_root = torch.zeros((2, 4096), dtype=torch.float32)
        dead_prof = audio_continuity.extract_room_tone_profile(dead_root, sr)
        self.assertEqual(float(dead_prof.rms.max()), 0.0)
        self.assertTrue(torch.isfinite(dead_prof.psd).all())

        short_wave = 0.02 * torch.randn((1, 128), generator=gen)
        short_prof = audio_continuity.extract_room_tone_profile(short_wave, sr)
        self.assertTrue(torch.isfinite(short_prof.psd).all())

        # Plosive right at cut opening of `next_clip` is preserved via boundary speech ducking
        prev_room = _make_colored_noise(16000, sr, exponent=1.0, target_rms=0.015, channels=1, seed=61)
        next_plosive = torch.zeros((2, 16000), dtype=torch.float32)
        t_p = torch.arange(16000, dtype=torch.float32) / float(sr)
        next_plosive[:, :1600] = (0.75 * torch.sin(2.0 * math.pi * 350.0 * t_p[:1600])).unsqueeze(0).expand(2, -1)
        cb_plosive = audio_continuity.crossbed_same_scene_cut_audio(
            prev_room.to(torch.bfloat16),
            next_plosive.to(torch.bfloat16),
            sr,
            join="cut",
            crossfade_seconds=0.04,
        )
        self.assertEqual(cb_plosive.dtype, torch.bfloat16)
        self.assertEqual(tuple(cb_plosive.shape), (1, 32000))
        # Plosive energy right after 3 ms micro-fade remains unattenuated (> 0.45 RMS)
        self.assertGreater(_rms(cb_plosive[:, 16150:17400]), 0.45)


class SceneScopedRoomToneExportWiringTest(unittest.TestCase):
    def test_crossbed_cut_audio_waveforms_10_clip_linear_once_per_clip(self):
        import time
        from unittest import mock

        sr = 32000
        clip_len = 16000  # 0.5 s per clip
        clips = [
            _make_colored_noise(clip_len, sr, exponent=1.0, target_rms=0.02, seed=100 + i)
            if (i % 2 == 0)
            else torch.zeros((2, clip_len), dtype=torch.float32)
            for i in range(10)
        ]
        joins = ["continue"] + ["cut"] * 9

        with mock.patch.object(
            audio_continuity, "match_scene_room_tone", wraps=audio_continuity.match_scene_room_tone
        ) as match_spy, mock.patch.object(
            audio_continuity,
            "crossbed_same_scene_cut_audio",
            wraps=audio_continuity.crossbed_same_scene_cut_audio,
        ) as crossbed_spy:
            t0 = time.perf_counter()
            out_10 = audio_halo.crossbed_cut_audio_waveforms(clips, sr, joins=joins, seed=7)
            dt_10 = time.perf_counter() - t0

        # Exact total sample length preserved
        self.assertEqual(tuple(out_10.shape), (2, 10 * clip_len))
        # Each clip passes through match_scene_room_tone at most once (<= 10 calls, not O(N^2))
        self.assertLessEqual(match_spy.call_count, 10)
        self.assertEqual(match_spy.call_count, 10)
        # Every seam call uses match_room_tone=False on bounded boundary slices (not full growing acc)
        self.assertEqual(crossbed_spy.call_count, 9)
        for call in crossbed_spy.call_args_list:
            self.assertFalse(call.kwargs.get("match_room_tone", True))
            prev_arg, next_arg = call.args[0], call.args[1]
            self.assertLessEqual(int(prev_arg.shape[-1]), 4096)
            self.assertLessEqual(int(next_arg.shape[-1]), 4096)

        # Silent odd clips are filled with continuous room tone
        for i in range(1, 10, 2):
            seg = out_10[:, i * clip_len + 2000 : (i + 1) * clip_len - 2000]
            self.assertGreater(_rms(seg), 0.012)

        # Linear scaling sanity check vs 5 clips (O(N), not O(N^2))
        t1 = time.perf_counter()
        out_5 = audio_halo.crossbed_cut_audio_waveforms(clips[:5], sr, joins=joins[:5], seed=7)
        dt_5 = max(1e-4, time.perf_counter() - t1)
        self.assertEqual(tuple(out_5.shape), (2, 5 * clip_len))
        self.assertLess(dt_10, max(5.0, dt_5 * 4.0))

    def test_crossbed_cut_audio_waveforms_two_scene_isolation_and_new_scene_declick(self):
        sr = 32000
        clip_len = 16000
        s1_a = _make_colored_noise(clip_len, sr, exponent=1.0, target_rms=0.015, seed=21)
        s1_b = torch.zeros((2, clip_len), dtype=torch.float32)
        s2_a = _make_colored_noise(clip_len, sr, exponent=0.0, target_rms=0.12, seed=22)
        s2_b = torch.zeros((2, clip_len), dtype=torch.float32)

        # Taper the exact boundary sample to 0 to verify 100% bit-identical Scene 1 isolation
        s1_b_clean = s1_b.clone()
        s2_a_clean = s2_a.clone()
        s2_a_clean[:, :4] = 0.0

        s1_only = audio_halo.crossbed_cut_audio_waveforms([s1_a, s1_b_clean], sr, joins=["continue", "cut"], seed=5)
        two_scene = audio_halo.crossbed_cut_audio_waveforms(
            [s1_a, s1_b_clean, s2_a_clean, s2_b],
            sr,
            joins=["continue", "cut", "new_scene", "cut"],
            seed=5,
        )
        self.assertEqual(tuple(two_scene.shape), (2, 4 * clip_len))
        # S1_a is 100% bit-identical to Scene-1-only run; S1_b body is bit-identical (except <= 2.5ms micro-declick if jump > 1e-4)
        half_declick = round(0.0025 * sr)
        self.assertTrue(torch.equal(two_scene[:, : 2 * clip_len - half_declick], s1_only[:, : 2 * clip_len - half_declick]))
        # Scene 2's silent clip gets Scene 2's loud room tone (~0.12 RMS), never Scene 1's quiet tone
        self.assertGreater(_rms(two_scene[:, 3 * clip_len + 2000 : 4 * clip_len - 2000]), 0.07)
        # Scene 1's silent clip stays at Scene 1's quiet room tone (~0.015 RMS), never polluted by Scene 2
        self.assertLess(_rms(two_scene[:, clip_len + 2000 : 2 * clip_len - 2000]), 0.03)

        # Hard step discontinuity across new_scene boundary triggers _micro_declick_seam without bleeding room tone
        s1_step = s1_b.clone()
        s1_step[:, -512:] = 0.5
        s2_step = s2_a.clone()
        s2_step[:, :512] = -0.5
        s1_step_only = audio_halo.crossbed_cut_audio_waveforms([s1_a, s1_step], sr, joins=["continue", "cut"], seed=5)
        two_step = audio_halo.crossbed_cut_audio_waveforms(
            [s1_a, s1_step, s2_step, s2_b],
            sr,
            joins=["continue", "cut", "new_scene", "cut"],
            seed=5,
        )
        cut_idx = 2 * clip_len
        self.assertLess(float(two_step[:, cut_idx - 10 : cut_idx + 10].diff(dim=-1).abs().max()), 0.05)
        self.assertTrue(torch.equal(two_step[:, : cut_idx - half_declick], s1_step_only[:, : cut_idx - half_declick]))

    def test_export_continuous_latent_room_tone_continuity_scene_isolation_and_toggle(self):
        import os
        import tempfile
        import wave as wave_mod
        import numpy as np
        from h3_continuity import continuous_decode, store, timing

        class _MinimalVideoVAE:
            def decode(self, z):
                tokens = int(z.shape[2])
                frames = timing.frames_for_tokens(tokens)
                return torch.full((1, frames, 32, 32, 3), 0.25, dtype=torch.float32)

        class _PatternAudioVAE:
            audio_sample_rate_output = 32000
            upscale_ratio = 800

            def decode(self, z):
                # Channel 0 mean encodes mode: >= 0.5 -> pink room tone, else silence
                ticks = int(z.shape[-1])
                n_samples = ticks * self.upscale_ratio
                level = float(z[0, 0, 0].mean().item())
                if level >= 0.5:
                    w = _make_colored_noise(n_samples, 32000, exponent=1.0, target_rms=0.025, channels=2, seed=42)
                else:
                    w = torch.zeros((2, n_samples), dtype=torch.float32)
                return w.movedim(0, -1).unsqueeze(0)  # [1, L, 2]

        def _read_wav(path):
            with wave_mod.open(path, "rb") as wf:
                sr_w = wf.getframerate()
                ch = wf.getnchannels()
                sw = wf.getsampwidth()
                raw = wf.readframes(wf.getnframes())
            if sw == 3:
                arr = np.frombuffer(raw, dtype=np.uint8).reshape(-1, 3)
                vals = (arr[:, 0].astype(np.int32) | (arr[:, 1].astype(np.int32) << 8) | (arr[:, 2].astype(np.int32) << 16))
                vals = np.where(vals >= 0x800000, vals - 0x1000000, vals)
                f = vals.astype(np.float32) / 8388608.0
            else:
                f = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
            return torch.from_numpy(f.reshape(-1, ch).T.copy()), sr_w

        with tempfile.TemporaryDirectory() as tmp:
            folder = os.path.join(tmp, "rt_demo")
            os.makedirs(folder, exist_ok=True)
            f_cnt = 22
            toks = timing.tokens_for_frames(f_cnt)
            ticks = timing.ticks_for_frames(f_cnt)
            v = torch.zeros((1, 24, toks, 2, 2), dtype=torch.float32)
            a_room = torch.ones((1, 32, 2, ticks), dtype=torch.float32)
            a_silent = torch.zeros((1, 32, 2, ticks), dtype=torch.float32)
            w_dummy = torch.zeros((2, timing.sample_at_frame(f_cnt, 32000)), dtype=torch.float32)

            entries = [
                {
                    "index": 1, "stem": "seg_0001", "frames": f_cnt, "context_frames": 0,
                    "carried_audio": False, "latent_width": 32, "latent_height": 32,
                    "audio_sample_rate": 32000, "created": "2026-12-30T10:00:01",
                },
                {
                    "index": 2, "stem": "seg_0002", "frames": f_cnt, "context_frames": 0,
                    "carried_audio": False, "latent_width": 32, "latent_height": 32,
                    "audio_sample_rate": 32000, "created": "2026-12-30T10:00:02",
                    "new_scene": False,
                },
                {
                    "index": 3, "stem": "seg_0003", "frames": f_cnt, "context_frames": 0,
                    "carried_audio": False, "latent_width": 32, "latent_height": 32,
                    "audio_sample_rate": 32000, "created": "2026-12-30T10:00:03",
                    "new_scene": True,
                },
            ]
            for e, a in zip(entries, (a_room, a_silent, a_silent)):
                store.save_segment(folder, e, v, a, w_dummy)
            store.write_manifest(folder, {"segments": entries})

            seg_s = timing.sample_at_frame(f_cnt, 32000)
            expected_samples = 3 * seg_s

            # Default: room_tone_matching=True fills seg 2 (same-scene cut), isolates seg 3 (new_scene)
            artifacts_on = {}
            continuous_decode.export_continuous_latent(
                folder,
                "rt_demo",
                _MinimalVideoVAE(),
                audio_vae=_PatternAudioVAE(),
                output_suffix="_rt_on",
                export_stems=True,
                stem_format="wav",
                artifacts=artifacts_on,
            )
            gen_stem_on = next(s["path"] for s in artifacts_on["stems"] if s["role"] == "generated")
            wav_on, sr_on = _read_wav(gen_stem_on)
            self.assertEqual(sr_on, 32000)
            self.assertEqual(int(wav_on.shape[-1]), expected_samples)
            self.assertGreater(_rms(wav_on[:, seg_s + 2000 : 2 * seg_s - 2000]), 0.015)
            self.assertLess(_rms(wav_on[:, 2 * seg_s + 2000 : 3 * seg_s - 2000]), 1e-4)

            # Toggle off: room_tone_matching=False keeps seg 2 silent for raw diagnostic export
            artifacts_off = {}
            continuous_decode.export_continuous_latent(
                folder,
                "rt_demo",
                _MinimalVideoVAE(),
                audio_vae=_PatternAudioVAE(),
                output_suffix="_rt_off",
                export_stems=True,
                stem_format="wav",
                room_tone_matching=False,
                artifacts=artifacts_off,
            )
            gen_stem_off = next(s["path"] for s in artifacts_off["stems"] if s["role"] == "generated")
            wav_off, sr_off = _read_wav(gen_stem_off)
            self.assertEqual(sr_off, 32000)
            self.assertEqual(int(wav_off.shape[-1]), expected_samples)
            self.assertLess(_rms(wav_off[:, seg_s + 2000 : 2 * seg_s - 2000]), 1e-4)

    def test_media_assemble_audio_room_tone_continuity_scene_isolation_and_toggle(self):
        from unittest import mock
        from h3_continuity import media, timing

        sr = 32000
        f_cnt = 24  # 1.0 s -> 32000 samples
        n_s = timing.sample_at_frame(f_cnt, sr)
        s1_a = _make_colored_noise(n_s, sr, exponent=1.0, target_rms=0.02, seed=31)
        s1_b = torch.zeros((2, n_s), dtype=torch.float32)
        s2_a = _make_colored_noise(n_s, sr, exponent=0.0, target_rms=0.11, seed=32)
        s2_b = torch.zeros((2, n_s), dtype=torch.float32)

        parts = [(f_cnt, 0, s1_a, sr), (f_cnt, 0, s1_b, sr), (f_cnt, 0, s2_a, sr), (f_cnt, 0, s2_b, sr)]
        joins = ["continue", "cut", "new_scene", "cut"]

        with mock.patch.object(
            audio_continuity, "match_scene_room_tone", wraps=audio_continuity.match_scene_room_tone
        ) as match_spy:
            out_on, out_sr = media.assemble_audio(parts, joins=joins)

        self.assertEqual(out_sr, sr)
        self.assertEqual(tuple(out_on.shape), (2, 4 * n_s))
        # At most once per clip (<= 4 calls)
        self.assertLessEqual(match_spy.call_count, 4)
        # Same-scene cut in Scene 1 filled with Scene 1 room tone (~0.02)
        self.assertGreater(_rms(out_on[:, n_s + 2000 : 2 * n_s - 2000]), 0.012)
        self.assertLess(_rms(out_on[:, n_s + 2000 : 2 * n_s - 2000]), 0.04)
        # Same-scene cut in Scene 2 filled with Scene 2 room tone (~0.11)
        self.assertGreater(_rms(out_on[:, 3 * n_s + 2000 : 4 * n_s - 2000]), 0.065)

        # Toggle off: raw diagnostic export leaves silent cuts untouched
        out_off, _ = media.assemble_audio(parts, joins=joins, room_tone_matching=False)
        self.assertEqual(tuple(out_off.shape), (2, 4 * n_s))
        self.assertLess(_rms(out_off[:, n_s + 2000 : 2 * n_s - 2000]), 1e-4)
        self.assertLess(_rms(out_off[:, 3 * n_s + 2000 : 4 * n_s - 2000]), 1e-4)

    def test_decode_raw_audio_latent_forwards_room_tone_profile_and_join_and_delivery_toggle(self):
        from h3_continuity import delivery, nodes

        sr = 32000

        class _ZeroAudioVAE:
            audio_sample_rate_output = sr
            upscale_ratio = 800

            def decode(self, z):
                return torch.zeros((1, int(z.shape[-1]) * self.upscale_ratio, 2), dtype=torch.float32)

        room_ref = _make_colored_noise(32000, sr, exponent=1.0, target_rms=0.02, seed=55)
        prof = audio_continuity.extract_room_tone_profile(room_ref, sr)
        z = torch.zeros((1, 32, 2, 40), dtype=torch.float32)

        filled, out_sr = nodes.decode_raw_audio_latent(
            _ZeroAudioVAE(), z, room_tone_profile=prof, room_tone_join="cut"
        )
        self.assertEqual(out_sr, sr)
        self.assertGreater(_rms(filled), 0.012)

        isolated, _ = nodes.decode_raw_audio_latent(
            _ZeroAudioVAE(), z, room_tone_profile=prof, room_tone_join="new_scene"
        )
        self.assertEqual(_rms(isolated), 0.0)

        # Delivery spec toggle: enabled by default, False disables & changes fingerprint, non-bool raises
        spec_default = delivery.resolve_delivery_spec({}, check_available=False)
        self.assertTrue(spec_default["room_tone_matching"])
        self.assertTrue(spec_default["is_default_mp4"])
        self.assertIsNone(delivery.delivery_fingerprint_key(spec_default))

        spec_off = delivery.resolve_delivery_spec({"room_tone_matching": False}, check_available=False)
        self.assertFalse(spec_off["room_tone_matching"])
        self.assertFalse(spec_off["is_default_mp4"])
        fp_off = delivery.delivery_fingerprint_key(spec_off)
        self.assertIsNotNone(fp_off)
        self.assertFalse(fp_off["room_tone_matching"])

        with self.assertRaises(ValueError):
            delivery.resolve_delivery_spec({"room_tone_matching": "no"}, check_available=False)


if __name__ == "__main__":
    unittest.main()
