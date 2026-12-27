import math
import unittest

import torch
import torch.nn.functional as F

from tests.continuity_support import enable_comfy_cpu

enable_comfy_cpu()


class _FiniteRFConvAudioVAE:
    """Deterministic stereo/mono synthetic Audio VAE with exact half-RF = 31 ticks (matching BigVGAN's ~30.5-tick RF)."""

    def __init__(self, *, channels_last=True, stereo=True, sample_rate=32000, hop=800, half_rf=31):
        self.channels_last = channels_last
        self.stereo = stereo
        self.audio_sample_rate = sample_rate
        self.upscale_ratio = hop
        self.half_rf = half_rf
        self.calls = []
        gen = torch.Generator().manual_seed(20261221)
        # [1, 32, 2*half_rf + 1] conv kernel over tick axis
        kernel = torch.randn((1, 32, 2 * half_rf + 1), generator=gen, dtype=torch.float32)
        # Gentle decay toward outer edges, still non-trivial at +/-half_rf to catch any insufficient halo
        pos = torch.linspace(-1.0, 1.0, 2 * half_rf + 1)
        envelope = 0.25 + 0.75 * torch.cos(0.5 * math.pi * pos).pow(2)
        self.kernel = kernel * envelope.view(1, 1, -1) / math.sqrt(32.0 * (2 * half_rf + 1))

    def decode(self, z):
        # z: [B, 32, 2, T]
        self.calls.append(int(z.shape[-1]))
        b, c, s, t = z.shape
        out_ch = 2 if self.stereo else 1
        x = z[:, :, :out_ch, :].float().permute(0, 2, 1, 3).reshape(b * out_ch, c, t)
        y = F.conv1d(x, self.kernel, padding=self.half_rf)  # [b*out_ch, 1, T]
        # Deterministic intra-tick upsample (strictly local to each tick, zero cross-tick bleed)
        phase = torch.linspace(0.0, 2.0 * math.pi, self.upscale_ratio, dtype=torch.float32)
        basis = (0.7 + 0.3 * torch.sin(phase)).view(1, 1, 1, self.upscale_ratio)
        wave = (y.unsqueeze(-1) * basis).reshape(b, out_ch, t * self.upscale_ratio).clamp(-1.0, 1.0)
        if self.channels_last:
            return wave.movedim(1, -1)  # [B, L, C] matching ComfyUI VAE.decode
        return wave  # [B, C, L] matching raw MiniMaxH3AudioVAE.decode


class _ScaleAudioVAE:
    """Simple linear-per-tick Audio VAE for exact loudness / normalization tests."""

    def __init__(self, *, hop=800, sample_rate=32000):
        self.upscale_ratio = hop
        self.audio_sample_rate = sample_rate

    def decode(self, z):
        # Channel 0 encodes direct sample amplitude per stereo channel and tick.
        b, _, s, t = z.shape
        vals = z[:, 0, :2, :].float().unsqueeze(-1).expand(b, 2, t, self.upscale_ratio)
        phase = torch.sin(torch.linspace(0.0, 8.0 * math.pi, self.upscale_ratio)).view(1, 1, 1, -1)
        wave = (vals * phase).reshape(b, 2, t * self.upscale_ratio).clamp(-1.0, 1.0)
        return wave.movedim(1, -1)


class AudioHaloDecodeTest(unittest.TestCase):
    def test_chunked_halo_matches_unchunked_31_tick_receptive_field(self):
        from h3_continuity import audio_halo

        self.assertEqual(audio_halo.DEFAULT_CORE_TICKS, 256)
        self.assertEqual(audio_halo.DEFAULT_HALO_TICKS, 40)

        gen = torch.Generator().manual_seed(7)
        z = torch.randn((1, 32, 2, 200), generator=gen, dtype=torch.float32) * 0.6

        for channels_last in (True, False):
            vae = _FiniteRFConvAudioVAE(channels_last=channels_last, half_rf=31)
            ref_raw = vae.decode(z)
            ref = ref_raw.movedim(-1, 1)[0, :2] if channels_last else ref_raw[0, :2]
            vae.calls.clear()

            chunked, sr = audio_halo.decode_audio_halo(vae, z, core_ticks=64, halo_ticks=40, normalize="raw")
            self.assertEqual(sr, 32000)
            self.assertEqual(tuple(chunked.shape), (2, 200 * 800))
            self.assertGreaterEqual(len(vae.calls), 4)
            self.assertLessEqual(max(vae.calls), 64 + 80)
            max_err = float((chunked - ref).abs().max())
            self.assertLess(max_err, 1e-5, f"channels_last={channels_last} max_err={max_err}")

    def test_prepend_and_append_halo_eliminates_boundary_pop(self):
        from h3_continuity import audio_halo

        gen = torch.Generator().manual_seed(11)
        clip1 = torch.randn((1, 32, 2, 80), generator=gen) * 0.7
        clip2 = torch.randn((1, 32, 2, 80), generator=gen) * 0.7
        clip3 = torch.randn((1, 32, 2, 80), generator=gen) * 0.7
        full = torch.cat([clip1, clip2, clip3], dim=-1)

        vae = _FiniteRFConvAudioVAE(channels_last=True, half_rf=31)
        ref_full, _ = audio_halo.decode_audio_halo(vae, full, core_ticks=300, halo_ticks=40, normalize="raw")
        ref_clip2 = ref_full[:, 80 * 800 : 160 * 800]

        cold_clip2, _ = audio_halo.decode_audio_halo(vae, clip2, core_ticks=80, halo_ticks=40, normalize="raw")
        warm_clip2, _ = audio_halo.decode_audio_halo(
            vae, clip2, core_ticks=64, halo_ticks=40, prepend_latent=clip1, append_latent=clip3, normalize="raw"
        )

        # Cold decode diverges near tick 0 due to zero padding; warm decode matches continuous stream < 1e-5
        self.assertGreater(float((cold_clip2[:, :800] - ref_clip2[:, :800]).abs().max()), 1e-2)
        self.assertLess(float((warm_clip2 - ref_clip2).abs().max()), 1e-5)

    def test_loudness_step_raw_and_film_std5_vs_per_clip_std5(self):
        from h3_continuity import audio_halo

        vae = _ScaleAudioVAE()
        # Quiet clip (0.08 amp) ending with steady 0.25 tone; loud clip starting with identical 0.25 tone then 0.90 peak
        quiet = torch.zeros((1, 32, 2, 80))
        quiet[:, 0, :, :60] = 0.08
        quiet[:, 0, :, 60:] = 0.25

        loud = torch.zeros((1, 32, 2, 80))
        loud[:, 0, :, :20] = 0.25
        loud[:, 0, :, 20:] = 0.90

        def rms_db(w):
            return 20.0 * math.log10(max(1e-9, float(w.pow(2).mean().sqrt())))

        # Per-clip std5 creates artificial loudness jump across the identical 0.25 region
        q_std5, _ = audio_halo.decode_audio_halo(vae, quiet, normalize="std5")
        l_std5, _ = audio_halo.decode_audio_halo(vae, loud, normalize="std5")
        per_clip_step = abs(rms_db(q_std5[:, 60 * 800 :]) - rms_db(l_std5[:, : 20 * 800]))
        self.assertGreater(per_clip_step, 2.0)

        # Raw gain has 0.0 dB step across the identical 0.25 region
        q_raw, _ = audio_halo.decode_audio_halo(vae, quiet, normalize="raw")
        l_raw, _ = audio_halo.decode_audio_halo(vae, loud, normalize="raw")
        raw_step = abs(rms_db(q_raw[:, 60 * 800 :]) - rms_db(l_raw[:, : 20 * 800]))
        self.assertLess(raw_step, 1e-4)

        # Film-wide std5 scales once across both clips -> also 0.0 dB step across the identical region
        film_std5 = audio_halo.apply_std5_normalization(torch.cat([q_raw, l_raw], dim=-1))
        film_step = abs(rms_db(film_std5[:, 60 * 800 : 80 * 800]) - rms_db(film_std5[:, 80 * 800 : 100 * 800]))
        self.assertLess(film_step, 1e-4)

    def test_edge_shapes_single_tick_zero_halo_short_prepend_mono(self):
        from h3_continuity import audio_halo

        vae_cl = _FiniteRFConvAudioVAE(channels_last=True, stereo=True, half_rf=31)
        z1 = torch.randn((1, 32, 2, 1))
        w1, sr1 = audio_halo.decode_audio_halo(vae_cl, z1, core_ticks=256, halo_ticks=0)
        self.assertEqual(sr1, 32000)
        self.assertEqual(tuple(w1.shape), (2, 800))

        # Short prepend (< halo_ticks) and T < core_ticks
        z_short = torch.randn((1, 32, 2, 12))
        z_pre = torch.randn((1, 32, 2, 5))
        w_short, _ = audio_halo.decode_audio_halo(vae_cl, z_short, core_ticks=256, halo_ticks=40, prepend_latent=z_pre)
        self.assertEqual(tuple(w_short.shape), (2, 12 * 800))

        # Mono VAE output in both [B, L, 1] and [B, 1, L]
        for cl in (True, False):
            vae_mono = _FiniteRFConvAudioVAE(channels_last=cl, stereo=False, half_rf=7)
            w_mono, _ = audio_halo.decode_audio_halo(vae_mono, z_short, core_ticks=8, halo_ticks=8)
            self.assertEqual(tuple(w_mono.shape), (1, 12 * 800))

        with self.assertRaises(ValueError):
            audio_halo.decode_audio_halo(vae_cl, z1, core_ticks=0)
        with self.assertRaises(ValueError):
            audio_halo.decode_audio_halo(vae_cl, z1, halo_ticks=-1)
        with self.assertRaises(ValueError):
            audio_halo.decode_audio_halo(vae_cl, z1, normalize="bogus")

    def test_fit_audio_samples_exact_within_one_tick_and_sinc_rate_match(self):
        from h3_continuity import audio_halo

        sr = 32000
        # Within 1 tick (<= 800 samples): exact trim
        src = torch.ones((2, 10000), dtype=torch.float32) * 0.5
        trimmed = audio_halo.fit_audio_samples(src, 9600, sr, tolerance_samples=800)
        self.assertEqual(tuple(trimmed.shape), (2, 9600))
        self.assertTrue(torch.equal(trimmed, src[:, :9600]))

        # Within 1 tick (<= 800 samples): zero-pad with 2 ms tail taper
        padded = audio_halo.fit_audio_samples(src, 10400, sr, tolerance_samples=800)
        self.assertEqual(tuple(padded.shape), (2, 10400))
        self.assertEqual(float(padded[:, -1].abs().max()), 0.0)
        self.assertLess(float(padded[:, 9999].abs().max()), 0.5)  # tapered right before zero pad

        # > 1 tick (12-clip 85f cadence drift: 1,415,200 -> 1,412,000, ~0.226% rate match)
        # Test at 10x smaller scale with same ratio (141,520 -> 141,200) for fast high-precision SNR check
        n_in, n_out = 141520, 141200
        t_in = torch.arange(n_in, dtype=torch.float64) / sr
        sig_l = 0.5 * torch.sin(2.0 * math.pi * 440.0 * t_in) + 0.3 * torch.sin(2.0 * math.pi * 1200.0 * t_in)
        sig_r = 0.4 * torch.cos(2.0 * math.pi * 660.0 * t_in)
        wave_in = torch.stack([sig_l, sig_r], dim=0).float()

        matched = audio_halo.fit_audio_samples(wave_in, n_out, sr, tolerance_samples=200)
        self.assertEqual(tuple(matched.shape), (2, n_out))

        # Analytical expected waveform at resampled time coordinates (interior away from edge transient)
        t_out = torch.arange(n_out, dtype=torch.float64) * ((n_in - 1) / (n_out - 1)) / sr
        exp_l = (0.5 * torch.sin(2.0 * math.pi * 440.0 * t_out) + 0.3 * torch.sin(2.0 * math.pi * 1200.0 * t_out)).float()
        exp_r = (0.4 * torch.cos(2.0 * math.pi * 660.0 * t_out)).float()
        expected = torch.stack([exp_l, exp_r], dim=0)

        err = matched[:, 64:-64] - expected[:, 64:-64]
        snr_db = 10.0 * math.log10(float(expected[:, 64:-64].pow(2).mean()) / max(1e-12, float(err.pow(2).mean())))
        self.assertGreater(snr_db, 85.0, f"sinc rate-match SNR too low: {snr_db:.2f} dB")

    def test_fit_audio_samples_rate_matches_safe_deficits_without_silence_gap(self):
        from h3_continuity import audio_halo

        sr = 32000
        # Realistic clip deficit within tolerance_samples=800 (600 / 64000 = 0.94% <= 2% safe pitch bound)
        n_in, n_out = 64000, 64600
        t_in = torch.arange(n_in, dtype=torch.float64) / sr
        sig_l = 0.5 * torch.sin(2.0 * math.pi * 440.0 * t_in) + 0.25 * torch.sin(2.0 * math.pi * 1000.0 * t_in)
        sig_r = 0.4 * torch.cos(2.0 * math.pi * 660.0 * t_in)
        wave_in = torch.stack([sig_l, sig_r], dim=0).float()

        matched = audio_halo.fit_audio_samples(wave_in, n_out, sr, tolerance_samples=800)
        self.assertEqual(tuple(matched.shape), (2, n_out))

        # Tail must remain continuous audio (no silence notch before scene cuts)
        tail_rms = float(matched[:, -600:].pow(2).mean().sqrt())
        body_rms = float(matched[:, 1000:-1000].pow(2).mean().sqrt())
        self.assertGreater(tail_rms, 0.5 * body_rms)

        t_out = torch.arange(n_out, dtype=torch.float64) * ((n_in - 1) / (n_out - 1)) / sr
        exp_l = (0.5 * torch.sin(2.0 * math.pi * 440.0 * t_out) + 0.25 * torch.sin(2.0 * math.pi * 1000.0 * t_out)).float()
        exp_r = (0.4 * torch.cos(2.0 * math.pi * 660.0 * t_out)).float()
        expected = torch.stack([exp_l, exp_r], dim=0)

        err = matched[:, 64:-64] - expected[:, 64:-64]
        snr_db = 10.0 * math.log10(float(expected[:, 64:-64].pow(2).mean()) / max(1e-12, float(err.pow(2).mean())))
        self.assertGreater(snr_db, 85.0, f"deficit sinc rate-match SNR too low: {snr_db:.2f} dB")

        # Degenerate ultra-short inputs keep tapered zero-padding fallback instead of distorting pitch
        single = torch.full((2, 1), 0.5, dtype=torch.float32)
        padded_single = audio_halo.fit_audio_samples(single, 100, sr, tolerance_samples=800)
        self.assertEqual(tuple(padded_single.shape), (2, 100))
        self.assertEqual(float(padded_single[:, 1:].abs().max()), 0.0)

        short_clip = torch.full((2, 2000), 0.5, dtype=torch.float32)
        padded_short = audio_halo.fit_audio_samples(short_clip, 2600, sr, tolerance_samples=800)  # 30% stretch > 2%
        self.assertEqual(tuple(padded_short.shape), (2, 2600))
        self.assertEqual(float(padded_short[:, -1].abs().max()), 0.0)
        self.assertLess(float(padded_short[:, 1999].abs().max()), 0.5)

    def test_decode_raw_audio_latent_delegates_to_halo(self):
        from h3_continuity import nodes

        gen = torch.Generator().manual_seed(99)
        z = torch.randn((1, 32, 2, 320), generator=gen) * 0.5
        vae = _FiniteRFConvAudioVAE(channels_last=True, half_rf=31)
        ref = vae.decode(z).movedim(-1, 1)[0, :2]
        vae.calls.clear()

        wave, sr = nodes.decode_raw_audio_latent(vae, z)
        self.assertEqual(sr, 32000)
        self.assertEqual(tuple(wave.shape), (2, 320 * 800))
        self.assertEqual(len(vae.calls), 2)  # 320 ticks with DEFAULT_CORE_TICKS=256 -> 2 halo chunks
        self.assertLess(float((wave - ref).abs().max()), 1e-5)


if __name__ == "__main__":
    unittest.main()
