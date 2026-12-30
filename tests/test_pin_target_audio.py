"""Unit tests for H3C_Timeline target-audio pinning (`pin_target_audio`, audio_noise_mask = 0.0)."""

from __future__ import annotations

import types
import pytest
import torch

import comfy.nested_tensor
from h3_continuity import conditioning, latents, timeline as rules, timing


class _FakeAudioVAE:
    audio_sample_rate = 32000

    def __init__(self):
        self.last_input = None

    def encode(self, wave_b_t_c):
        # Expects [B, N_samples, 2]; returns [B, 32, 2, T_40] encoding mean L/R channel energy per channel
        self.last_input = wave_b_t_c.clone()
        b, n, c = wave_b_t_c.shape
        assert c == 2
        ticks = max(1, n // 800)
        out = torch.zeros((b, 32, 2, ticks), dtype=torch.float32)
        out[:, :, 0, :] = wave_b_t_c[:, :, 0].mean(dim=-1, keepdim=True).unsqueeze(1)
        out[:, :, 1, :] = wave_b_t_c[:, :, 1].mean(dim=-1, keepdim=True).unsqueeze(1)
        return out


def _make_av_latent(frames: int = 73, with_continuation_mask: bool = False):
    v_tok = timing.tokens_for_frames(frames)
    a_ticks = timing.ticks_for_frames(frames)
    video = torch.randn((1, 24, v_tok, 8, 12))
    audio = torch.zeros((1, 32, 2, a_ticks))
    latent = {"samples": comfy.nested_tensor.NestedTensor((video, audio))}
    if with_continuation_mask:
        v_mask = torch.ones((1, 1, v_tok, 8, 12))
        v_mask[:, :, :5] = 0.0
        a_mask = torch.ones((1, 1, 2, a_ticks))
        latent["noise_mask"] = comfy.nested_tensor.NestedTensor((v_mask, a_mask))
    return latent, v_tok, a_ticks


def test_pin_target_audio_locks_audio_mask_zero_and_preserves_stereo_channels():
    latent, v_tok, a_ticks = _make_av_latent(73, with_continuation_mask=True)
    vae = _FakeAudioVAE()
    # Channel L = 0.25 (vocals), Channel R = -0.50 (rhythm) — must stay strictly unmixed!
    n_samples = a_ticks * 800
    wave = torch.stack([torch.full((n_samples,), 0.25), torch.full((n_samples,), -0.50)], dim=0).unsqueeze(0)
    audio = {"waveform": wave, "sample_rate": 32000}

    pinned = latents.pin_target_audio(latent, audio, vae)
    v_out, a_out = latents.split_h3_latent(pinned, "test")
    v_mask, a_mask = pinned["noise_mask"].tensors

    assert v_out.shape[2] == v_tok
    assert a_out.shape == (1, 32, 2, a_ticks)
    # Video continuation mask preserved verbatim
    assert torch.all(v_mask[:, :, :5] == 0.0)
    assert torch.all(v_mask[:, :, 5:] == 1.0)
    # Entire target audio latent locked at noise_mask = 0.0
    assert a_mask.shape == (1, 1, 2, a_ticks)
    assert torch.all(a_mask == 0.0)
    # Stereo L/R channels preserved without mixing
    assert torch.allclose(a_out[:, :, 0, :], torch.full((1, 32, a_ticks), 0.25), atol=1e-5)
    assert torch.allclose(a_out[:, :, 1, :], torch.full((1, 32, a_ticks), -0.50), atol=1e-5)


def test_pin_target_audio_fresh_clip_keeps_video_mask_ones():
    latent, v_tok, a_ticks = _make_av_latent(73, with_continuation_mask=False)
    vae = _FakeAudioVAE()
    audio = {"waveform": torch.zeros((1, 2, 16000)), "sample_rate": 32000}

    pinned = latents.pin_target_audio(latent, audio, vae)
    v_mask, a_mask = pinned["noise_mask"].tensors
    assert torch.all(v_mask == 1.0)
    assert torch.all(a_mask == 0.0)
    assert pinned["samples"].tensors[1].shape[-1] == a_ticks


def test_pin_target_audio_requires_audio_vae():
    latent, _, _ = _make_av_latent(73)
    audio = {"waveform": torch.zeros((1, 2, 16000)), "sample_rate": 32000}
    with pytest.raises(ValueError, match="connect audio_vae"):
        latents.pin_target_audio(latent, audio, None)


def test_conditioning_encode_skip_ref_audios_omits_pinned_slot(monkeypatch):
    captured = {}

    class _FakeRef2VA:
        @staticmethod
        def execute(*args, **kwargs):
            captured["ref_audios"] = kwargs.get("ref_audios")
            return types.SimpleNamespace(args=([[torch.zeros(1), {}]], {"samples": None}))

    monkeypatch.setattr(conditioning, "_core", lambda: types.SimpleNamespace(MiniMaxH3ReferenceToVideo=_FakeRef2VA))

    slots = rules.Slots("ref2va", ["image1"], ["audio1", "audio2"], "", "", {"image1": "<Picture 1>", "audio1": "<Audio 1>", "audio2": "<Audio 2>"})
    box = rules.Box(id="b1", frames=73, prompt="test", seed=1, cut=True, first="", last="")
    plan = rules.BoxPlan(
        index=0, box=box, fresh=True, frames=73, carried=0, generated=73,
        slots=slots, prompt="test", layout="abc", settings={}, notes=[],
    )
    images = {"image1": torch.zeros((1, 16, 16, 3))}
    audios = {"audio1": {"waveform": torch.zeros((1, 2, 100)), "sample_rate": 32000},
              "audio2": {"waveform": torch.ones((1, 2, 100)), "sample_rate": 32000}}

    conditioning.encode(plan, None, None, None, 640, 384, "match", images, audios, skip_ref_audios=("audio1",))
    assert captured["ref_audios"] == {"ref_audio_1": audios["audio2"]}

    conditioning.encode(plan, None, None, None, 640, 384, "match", images, audios, skip_ref_audios=("audio1", "audio2"))
    assert captured["ref_audios"] is None


def test_continuing_box_status_matches_when_pin_target_audio_and_carry_audio_both_true():
    """Clip 2 rendered with pin_target_audio=True (and carry_audio=True on the node) must NOT look stale."""
    import json
    import tempfile
    from pathlib import Path
    from safetensors.torch import save_file
    from h3_continuity import timeline_node as tl_node

    with tempfile.TemporaryDirectory() as folder:
        tmp_path = Path(folder)
        tl_dict = {
            "version": 1,
            "boxes": [
                {"id": "b001", "frames": 22, "prompt": "clip one", "seed": 1, "cut": True},
                {"id": "b002", "frames": 17, "prompt": "clip two", "seed": 2, "cut": False},
            ],
        }
        parsed = rules.parse(json.dumps(tl_dict))
        context = 5
        width, height = 640, 384

        # Save dummy segment latents whose overlap tokens match cleanly
        v1 = torch.zeros((1, 24, timing.tokens_for_frames(22), height // 16, width // 16))
        a1 = torch.zeros((1, 32, 2, timing.ticks_for_frames(22)))
        v2 = torch.zeros((1, 24, timing.tokens_for_frames(17 + context), height // 16, width // 16))
        a2 = torch.zeros((1, 32, 2, timing.ticks_for_frames(17 + context)))
        save_file({"video": v1, "audio": a1}, str(tmp_path / "seg_0001.safetensors"))
        save_file({"video": v2, "audio": a2}, str(tmp_path / "seg_0002.safetensors"))

        # Settings saved by H3C_Timeline.execute when carry_audio=True and pin_target_audio=True:
        # effective_carry_audio is False, and pin_target_audio=True is recorded in timeline.settings.
        e1 = {
            "index": 1,
            "stem": "seg_0001",
            "frames": 22,
            "context_frames": 0,
            "carried_audio": False,
            "latent_width": width,
            "latent_height": height,
            "created": "2026-12-22T13:10:00",
            "timeline": {
                "box": "b001",
                "layout": rules.layout_key(parsed, 0, context),
                "mode": "t2va",
                "settings": {
                    "width": width,
                    "height": height,
                    "context_frames": 0,
                    "carry_audio": False,
                    "ref_image_size": None,
                    "pin_target_audio": True,
                },
            },
        }
        e2 = {
            "index": 2,
            "stem": "seg_0002",
            "frames": 17 + context,
            "context_frames": context,
            "carried_audio": False,
            "latent_width": width,
            "latent_height": height,
            "created": "2026-12-22T13:15:00",
            "carried_from": "2026-12-22T13:10:00",
            "timeline": {
                "box": "b002",
                "layout": rules.layout_key(parsed, 1, context),
                "mode": "t2va",
                "settings": {
                    "width": width,
                    "height": height,
                    "context_frames": context,
                    "carry_audio": False,
                    "ref_image_size": None,
                    "pin_target_audio": True,
                },
            },
        }
        manifest = {"version": 1, "name": "test_seq", "segments": [e1, e2]}
        entries = {1: e1, 2: e2}

        # 1) Same node settings (carry_audio=True, pin_target_audio=True): BOTH clips must be done, no re-render!
        known_pinned = {
            "width": width,
            "height": height,
            "context_frames": context,
            "carry_audio": True,
            "ref_image_size": "match",
            "audio_context_frames": 0,
            "pin_target_audio": True,
        }
        is_done, reasons = tl_node.status_test(parsed, folder, entries, known_pinned, context, manifest=manifest)
        assert is_done(0, e1) is True
        assert is_done(1, e2) is True
        assert reasons == {}

        # 2) Turning pin_target_audio OFF must mark BOTH clip 1 and clip 2 stale ("settings").
        known_unpinned = {**known_pinned, "pin_target_audio": False, "carry_audio": False}
        is_done2, reasons2 = tl_node.status_test(parsed, folder, entries, known_unpinned, context, manifest=manifest)
        assert is_done2(0, e1) is False
        assert is_done2(1, e2) is False
        assert 0 in reasons2 and 1 in reasons2

        # 3) Legacy clip rendered without pin_target_audio (key omitted) matches pin_target_audio=False,
        #    and becomes stale when pin_target_audio is turned ON.
        e1_legacy = {**e1, "timeline": {**e1["timeline"], "settings": {k: v for k, v in e1["timeline"]["settings"].items() if k != "pin_target_audio"}}}
        e2_legacy = {**e2, "timeline": {**e2["timeline"], "settings": {**{k: v for k, v in e2["timeline"]["settings"].items() if k != "pin_target_audio"}, "carry_audio": True}}}
        entries_legacy = {1: e1_legacy, 2: e2_legacy}
        manifest_legacy = {"version": 1, "name": "test_seq", "segments": [e1_legacy, e2_legacy]}
        known_legacy_off = {**known_pinned, "pin_target_audio": False, "carry_audio": True}
        is_done3, reasons3 = tl_node.status_test(parsed, folder, entries_legacy, known_legacy_off, context, manifest=manifest_legacy)
        assert is_done3(0, e1_legacy) is True
        assert is_done3(1, e2_legacy) is True
        assert reasons3 == {}

        is_done4, reasons4 = tl_node.status_test(parsed, folder, entries_legacy, known_pinned, context, manifest=manifest_legacy)
        assert is_done4(0, e1_legacy) is False
        assert is_done4(1, e2_legacy) is False
        assert 0 in reasons4 and 1 in reasons4


def test_pin_target_audio_asymmetric_and_non_divisible_sample_rates():
    """pin_target_audio must resolve encoder hop via encode_audio_chunked (not floor division)."""
    latent, _, a_ticks = _make_av_latent(73, with_continuation_mask=False)

    # 1. Asymmetric Audio VAE: 32 kHz input (hop=800) / 44.1 kHz output (upscale_ratio=1102).
    class _AsymmetricAudioVAE:
        audio_sample_rate = 32000
        audio_sample_rate_output = 44100
        upscale_ratio = 1102

        def __init__(self):
            self.input_shapes = []

        def encode(self, wave_b_t_c):
            self.input_shapes.append(tuple(int(x) for x in wave_b_t_c.shape))
            b, n, c = wave_b_t_c.shape
            hop = 800
            ticks = max(1, n // hop)
            trimmed = wave_b_t_c[:, : ticks * hop, :].reshape(b, ticks, hop, c)
            per_tick = trimmed.mean(dim=2).permute(0, 2, 1)
            return per_tick.unsqueeze(1).expand(b, 32, c, ticks).contiguous()

    asym_vae = _AsymmetricAudioVAE()
    wave_asym = torch.stack([
        torch.full((a_ticks * 800,), 0.30, dtype=torch.float32),
        torch.full((a_ticks * 800,), -0.45, dtype=torch.float32),
    ], dim=0).unsqueeze(0)
    pinned_asym = latents.pin_target_audio(latent, {"waveform": wave_asym, "sample_rate": 32000}, asym_vae)
    _, a_asym = latents.split_h3_latent(pinned_asym, "test")
    assert asym_vae.input_shapes == [(1, a_ticks * 800, 2)]
    assert a_asym.shape == (1, 32, 2, a_ticks)
    assert torch.allclose(a_asym[:, :, 0, :], torch.full((1, 32, a_ticks), 0.30), atol=1e-5)
    assert torch.allclose(a_asym[:, :, 1, :], torch.full((1, 32, a_ticks), -0.45), atol=1e-5)

    # 2. Non-divisible sample rate: 22070 / 40 = 551.75 -> round=552 (floor division would wrongly give 551).
    class _NonDivisibleAudioVAE:
        audio_sample_rate = 22070

        def __init__(self):
            self.input_shapes = []

        def encode(self, wave_b_t_c):
            self.input_shapes.append(tuple(int(x) for x in wave_b_t_c.shape))
            b, n, c = wave_b_t_c.shape
            hop = 552
            ticks = max(1, n // hop)
            trimmed = wave_b_t_c[:, : ticks * hop, :].reshape(b, ticks, hop, c)
            per_tick = trimmed.mean(dim=2).permute(0, 2, 1)
            return per_tick.unsqueeze(1).expand(b, 32, c, ticks).contiguous()

    nd_vae = _NonDivisibleAudioVAE()
    wave_nd = torch.stack([
        torch.full((a_ticks * 552,), 0.20, dtype=torch.float32),
        torch.full((a_ticks * 552,), -0.60, dtype=torch.float32),
    ], dim=0).unsqueeze(0)
    pinned_nd = latents.pin_target_audio(latent, {"waveform": wave_nd, "sample_rate": 22070}, nd_vae)
    _, a_nd = latents.split_h3_latent(pinned_nd, "test")
    assert nd_vae.input_shapes == [(1, a_ticks * 552, 2)]
    assert a_nd.shape == (1, 32, 2, a_ticks)
    assert torch.allclose(a_nd[:, :, 0, :], torch.full((1, 32, a_ticks), 0.20), atol=1e-5)
    assert torch.allclose(a_nd[:, :, 1, :], torch.full((1, 32, a_ticks), -0.60), atol=1e-5)


def test_pin_target_audio_long_multi_chunk_waveform_preserves_channels():
    """Long waveforms (> DEFAULT_CORE_TICKS = 256) encode in multiple overlap-discard chunks with L/R intact."""
    # 209 frames -> ticks_for_frames(209) = 348 ticks (> 256 DEFAULT_CORE_TICKS)
    latent, v_tok, a_ticks = _make_av_latent(209, with_continuation_mask=True)
    assert a_ticks == 348

    class _CountingAudioVAE:
        audio_sample_rate = 32000

        def __init__(self):
            self.encode_calls = []

        def encode(self, wave_b_t_c):
            self.encode_calls.append(tuple(int(x) for x in wave_b_t_c.shape))
            b, n, c = wave_b_t_c.shape
            hop = 800
            ticks = max(1, n // hop)
            trimmed = wave_b_t_c[:, : ticks * hop, :].reshape(b, ticks, hop, c)
            per_tick = trimmed.mean(dim=2).permute(0, 2, 1)
            return per_tick.unsqueeze(1).expand(b, 32, c, ticks).contiguous()

    vae = _CountingAudioVAE()
    # Per-tick ramp on L (+0.01..+0.99) and distinct negative ramp on R (-0.99..-0.01) to verify chunk assembly.
    tick_l = torch.linspace(0.05, 0.95, a_ticks, dtype=torch.float32)
    tick_r = torch.linspace(-0.95, -0.05, a_ticks, dtype=torch.float32)
    wave = torch.stack([
        tick_l.repeat_interleave(800),
        tick_r.repeat_interleave(800),
    ], dim=0).unsqueeze(0)

    pinned = latents.pin_target_audio(latent, {"waveform": wave, "sample_rate": 32000}, vae)
    v_out, a_out = latents.split_h3_latent(pinned, "test")
    v_mask, a_mask = pinned["noise_mask"].tensors

    assert len(vae.encode_calls) >= 2
    assert v_out.shape[2] == v_tok
    assert a_out.shape == (1, 32, 2, a_ticks)
    assert torch.all(v_mask[:, :, :5] == 0.0)
    assert torch.all(v_mask[:, :, 5:] == 1.0)
    assert torch.all(a_mask == 0.0)
    assert torch.allclose(a_out[0, 0, 0, :], tick_l, atol=1e-5)
    assert torch.allclose(a_out[0, 0, 1, :], tick_r, atol=1e-5)

