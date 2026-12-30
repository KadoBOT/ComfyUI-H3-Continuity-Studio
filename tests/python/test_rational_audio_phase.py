import os
import sys
import tempfile
import types
import unittest
from unittest import mock

import torch

if os.environ.get("COMFY_ROOT"):
    from tests.continuity_support import enable_comfy_cpu
    enable_comfy_cpu()
elif "comfy" not in sys.modules:
    # Minimal CPU-only stub so this unit/integration suite also runs without a full ComfyUI checkout.
    class _NestedTensor:
        is_nested = True

        def __init__(self, tensors):
            self.tensors = tuple(tensors)

    comfy_mod = types.ModuleType("comfy")
    nested_mod = types.ModuleType("comfy.nested_tensor")
    nested_mod.NestedTensor = _NestedTensor
    mm_mod = types.ModuleType("comfy.model_management")
    mm_mod.cuda_device_context = lambda *a, **kw: mock.MagicMock(__enter__=lambda s: None, __exit__=lambda s, *e: False)
    comfy_mod.nested_tensor = nested_mod
    comfy_mod.model_management = mm_mod
    sys.modules["comfy"] = comfy_mod
    sys.modules["comfy.nested_tensor"] = nested_mod
    sys.modules["comfy.model_management"] = mm_mod

    folder_paths_mod = types.ModuleType("folder_paths")
    folder_paths_mod.get_output_directory = lambda: tempfile.gettempdir()
    sys.modules.setdefault("folder_paths", folder_paths_mod)

    comfy_api_mod = types.ModuleType("comfy_api")
    latest_mod = types.ModuleType("comfy_api.latest")
    io_mod = types.SimpleNamespace(
        ComfyNode=type("ComfyNode", (), {}),
        Schema=lambda **kw: kw,
        NodeOutput=lambda *a, **kw: a,
        Custom=lambda name: types.SimpleNamespace(Input=lambda *a, **kw: None, Output=lambda *a, **kw: None),
        Latent=types.SimpleNamespace(Input=lambda *a, **kw: None, Output=lambda *a, **kw: None),
        Vae=types.SimpleNamespace(Input=lambda *a, **kw: None, Output=lambda *a, **kw: None),
        Image=types.SimpleNamespace(Input=lambda *a, **kw: None, Output=lambda *a, **kw: None),
        Audio=types.SimpleNamespace(Input=lambda *a, **kw: None, Output=lambda *a, **kw: None),
        Conditioning=types.SimpleNamespace(Input=lambda *a, **kw: None, Output=lambda *a, **kw: None),
        String=types.SimpleNamespace(Input=lambda *a, **kw: None, Output=lambda *a, **kw: None),
        Int=types.SimpleNamespace(Input=lambda *a, **kw: None, Output=lambda *a, **kw: None),
        Float=types.SimpleNamespace(Input=lambda *a, **kw: None, Output=lambda *a, **kw: None),
        Boolean=types.SimpleNamespace(Input=lambda *a, **kw: None, Output=lambda *a, **kw: None),
        Combo=types.SimpleNamespace(Input=lambda *a, **kw: None, Output=lambda *a, **kw: None),
        Autogrow=types.SimpleNamespace(Input=lambda *a, **kw: None, TemplatePrefix=lambda *a, **kw: None),
        AnyType=types.SimpleNamespace(Input=lambda *a, **kw: None),
        Hidden=types.SimpleNamespace(extra_pnginfo="extra_pnginfo", dynprompt="dynprompt", unique_id="unique_id", execution_list="execution_list"),
        Model=types.SimpleNamespace(Input=lambda *a, **kw: None, Output=lambda *a, **kw: None),
        Clip=types.SimpleNamespace(Input=lambda *a, **kw: None, Output=lambda *a, **kw: None),
    )
    latest_mod.io = io_mod
    latest_mod.ui = types.SimpleNamespace(PreviewText=lambda *a, **kw: None)
    latest_mod.__path__ = []
    comfy_api_mod.latest = latest_mod
    comfy_api_mod.__path__ = []
    input_impl_mod = types.ModuleType("comfy_api.latest._input_impl")
    input_impl_mod.__path__ = []
    video_types_mod = types.ModuleType("comfy_api.latest._input_impl.video_types")
    video_types_mod.set_video_color_properties = lambda *a, **kw: None
    sys.modules.setdefault("comfy_api", comfy_api_mod)
    sys.modules.setdefault("comfy_api.latest", latest_mod)
    sys.modules.setdefault("comfy_api.latest._input_impl", input_impl_mod)
    sys.modules.setdefault("comfy_api.latest._input_impl.video_types", video_types_mod)

    comfy_extras_mod = types.ModuleType("comfy_extras")
    comfy_extras_mod.__path__ = []
    nodes_audio_mod = types.ModuleType("comfy_extras.nodes_audio")
    nodes_audio_mod.load = lambda *a, **kw: None
    sys.modules.setdefault("comfy_extras", comfy_extras_mod)
    sys.modules.setdefault("comfy_extras.nodes_audio", nodes_audio_mod)

    server_mod = types.ModuleType("server")
    server_mod.PromptServer = types.SimpleNamespace(instance=None)
    sys.modules.setdefault("server", server_mod)

    execution_mod = types.ModuleType("comfy_execution")
    graph_utils_mod = types.ModuleType("comfy_execution.graph_utils")
    graph_utils_mod.ExecutionBlocker = type("ExecutionBlocker", (), {})
    graph_utils_mod.is_link = lambda v: isinstance(v, list) and len(v) == 2
    execution_mod.graph_utils = graph_utils_mod
    sys.modules.setdefault("comfy_execution", execution_mod)
    sys.modules.setdefault("comfy_execution.graph_utils", graph_utils_mod)

import comfy.nested_tensor
from h3_continuity import audio_halo, latents, media, store, timing


def _make_av_latent(frames: int, seed: int):
    gen = torch.Generator().manual_seed(seed)
    tokens = timing.tokens_for_frames(frames)
    ticks = timing.ticks_for_frames(frames)
    v = torch.randn((1, 24, tokens, 2, 2), generator=gen)
    a = torch.randn((1, 32, 2, ticks), generator=gen)
    return {"samples": comfy.nested_tensor.NestedTensor((v.clone(), a.clone()))}, v, a


def _render_chain(specs, *, phase_aligned: bool, seed_base: int = 1000):
    """Build a synthetic multi-segment frozen-carry chain.

    `specs` is a list of `(frames, context_frames)` where `specs[0][1] == 0`.
    When `phase_aligned=True`, passes cumulative scene frames into `build_continuation`
    (new behavior). When `phase_aligned=False`, omits `cumulative_frames` (legacy renders).
    """
    parts = []
    manifest_segments = []
    cum_frames = 0
    prev_v = prev_a = None
    for idx, (frames, ctx) in enumerate(specs):
        lat, v_raw, a_raw = _make_av_latent(frames, seed_base + idx)
        if idx == 0:
            v, a = v_raw, a_raw
            cum_frames = frames
            entry = {
                "index": 1,
                "stem": "seg_0001",
                "frames": frames,
                "context_frames": 0,
                "carried_audio": False,
                "latent_width": 32,
                "latent_height": 32,
                "created": f"2026-12-29T10:00:{idx:02d}",
            }
        else:
            out, carried_v, carried_a, ticks = latents.build_continuation(
                lat,
                prev_v,
                prev_a,
                ctx,
                carry_audio=True,
                cumulative_frames=cum_frames if phase_aligned else None,
            )
            v, a = latents.split_h3_latent(out, "test")
            # Verify carried_difference is 0.0 on the frozen prefix
            self_diff = latents.carried_difference(v, a, carried_v, carried_a, audio_start=0)
            assert self_diff == 0.0, f"unexpected carried_difference={self_diff}"
            entry = {
                "index": idx + 1,
                "stem": f"seg_{idx + 1:04d}",
                "frames": frames,
                "context_frames": ctx,
                "carried_audio": True,
                "carried_from": manifest_segments[-1]["created"],
                "latent_width": 32,
                "latent_height": 32,
                "created": f"2026-12-29T10:00:{idx:02d}",
            }
            if phase_aligned:
                src_start, tgt_start, _ = timing.audio_context_window(
                    timing.frames_for_tokens(prev_v.shape[2]),
                    int(prev_a.shape[-1]),
                    ctx,
                    cumulative_frames=cum_frames,
                    target_frames=frames,
                    target_ticks=int(a.shape[-1]),
                )
                entry["audio_pin"] = {
                    "start_tick": tgt_start,
                    "ticks": ticks,
                    "source_start_tick": src_start,
                }
            cum_frames += frames - ctx
        parts.append((v, a, ctx))
        manifest_segments.append(entry)
        prev_v, prev_a = v, a
    return parts, {"segments": manifest_segments}


class _LinearAudioVAE:
    """Minimal deterministic AudioVAE mock with configurable sample rate and hop length."""

    def __init__(self, sample_rate: int = 44100, hop: int = 1103):
        self.audio_sample_rate = sample_rate
        self.upscale_ratio = hop

    def decode(self, z: torch.Tensor) -> torch.Tensor:
        # [B, C, S, T] -> [B, T * hop, 2]
        b, _, _, ticks = z.shape
        n = ticks * self.upscale_ratio
        base = z[:, 0, 0, :].float().repeat_interleave(self.upscale_ratio, dim=-1)
        out = torch.stack([base, base * 0.5], dim=-1) * 0.2
        return out[:, :n, :]


class _LinearVideoVAE:
    """Minimal deterministic VideoVAE mock for fast continuous export integration tests."""

    def decode(self, z: torch.Tensor) -> torch.Tensor:
        frames = timing.frames_for_tokens(int(z.shape[2]))
        h, w = int(z.shape[3]) * 16, int(z.shape[4]) * 16
        return torch.full((1, frames, h, w, 3), 0.25, dtype=torch.float32)


class RationalAudioTickPhaseTest(unittest.TestCase):
    def test_single_clip_ticks_for_frames_unchanged(self):
        self.assertEqual(timing.ticks_for_frames(22), 37)
        self.assertEqual(timing.ticks_for_frames(39), 65)
        self.assertEqual(timing.ticks_for_frames(56), 93)
        self.assertEqual(timing.ticks_for_frames(73), 122)
        self.assertEqual(timing.ticks_for_frames(107), 178)
        self.assertEqual(timing.ticks_for_frames(124), 207)
        self.assertEqual(timing.cumulative_ticks_for_frames(702), 1170)
        self.assertEqual(timing.cumulative_ticks_for_frames(719), 1198)

    def test_20_segment_56f_22f_phase_aligned_exact_1170_ticks_zero_crossfades(self):
        specs = [(56, 0)] + [(56, 22)] * 19
        parts, manifest = _render_chain(specs, phase_aligned=True, seed_base=100)
        # Verify intermediate boundaries stay within 0.5 tick
        for end in range(1, len(parts) + 1):
            sv, sa, stats = latents.stitch_scene_latents(parts[:end])
            total_frames = timing.frames_for_tokens(sv.shape[2])
            exact_ticks = total_frames * timing.AUDIO_TICKS_PER_SECOND / timing.FPS
            self.assertLessEqual(abs(sa.shape[-1] - exact_ticks), 0.5)
            self.assertEqual(stats["crossfaded_seams"], 0)
            self.assertEqual(stats["exact_seams"], end - 1)
        self.assertEqual(sa.shape[-1], 1170)
        self.assertEqual(store.scene_cumulative_frames(manifest, manifest["segments"][-1]), 702)

    def test_20_segment_73f_39f_phase_aligned_exact_1198_ticks_zero_crossfades(self):
        specs = [(73, 0)] + [(73, 39)] * 19
        parts, manifest = _render_chain(specs, phase_aligned=True, seed_base=200)
        for end in range(1, len(parts) + 1):
            sv, sa, stats = latents.stitch_scene_latents(parts[:end])
            total_frames = timing.frames_for_tokens(sv.shape[2])
            exact_ticks = total_frames * timing.AUDIO_TICKS_PER_SECOND / timing.FPS
            self.assertLessEqual(abs(sa.shape[-1] - exact_ticks), 0.5)
            self.assertEqual(stats["crossfaded_seams"], 0)
            self.assertEqual(stats["exact_seams"], end - 1)
        self.assertEqual(sa.shape[-1], 1198)
        self.assertEqual(store.scene_cumulative_frames(manifest, manifest["segments"][-1]), 719)

    def test_mixed_length_56_22_and_73_39_chain_bounded_within_half_tick_every_seam(self):
        specs = [(56, 0)] + [(73, 39) if i % 2 else (56, 22) for i in range(1, 20)]
        parts, _ = _render_chain(specs, phase_aligned=True, seed_base=300)
        for end in range(1, len(parts) + 1):
            sv, sa, stats = latents.stitch_scene_latents(parts[:end])
            total_frames = timing.frames_for_tokens(sv.shape[2])
            exact_ticks = total_frames * timing.AUDIO_TICKS_PER_SECOND / timing.FPS
            self.assertLessEqual(abs(sa.shape[-1] - exact_ticks), 0.5)
            self.assertEqual(stats["crossfaded_seams"], 0)
            self.assertEqual(stats["exact_seams"], end - 1)
        self.assertEqual(sa.shape[-1], 1170)

    def test_legacy_chains_stitch_within_half_tick_with_adaptive_crossfade(self):
        for specs, expected_ticks, seed_base in (
            ([(56, 0)] + [(56, 22)] * 19, 1170, 400),
            ([(73, 0)] + [(73, 39)] * 19, 1198, 500),
            ([(56, 0)] + [(73, 39) if i % 2 else (56, 22) for i in range(1, 20)], 1170, 600),
        ):
            parts, _ = _render_chain(specs, phase_aligned=False, seed_base=seed_base)
            sv, sa, stats = latents.stitch_scene_latents(parts)
            total_frames = timing.frames_for_tokens(sv.shape[2])
            exact_ticks = total_frames * timing.AUDIO_TICKS_PER_SECOND / timing.FPS
            self.assertEqual(sa.shape[-1], expected_ticks)
            self.assertLessEqual(abs(sa.shape[-1] - exact_ticks), 0.5)
            self.assertGreater(stats["crossfaded_seams"], 0)
            self.assertEqual(stats["crossfaded_seams"] + stats["exact_seams"], len(parts) - 1)

    def test_export_continuous_latent_20_segments_avoids_sinc_resample(self):
        from h3_continuity import continuous_decode

        # Test both 20x 56f/22f and 20x 73f/39f at MiniMax H3's 44.1 kHz (hop=1103) audio VAE,
        # and 20x 56f/22f at 32 kHz (hop=800).
        cases = [
            ([(56, 0)] + [(56, 22)] * 19, 44100, 1103),
            ([(73, 0)] + [(73, 39)] * 19, 44100, 1103),
            ([(56, 0)] + [(56, 22)] * 19, 32000, 800),
        ]
        for specs, sr, hop in cases:
            parts, manifest = _render_chain(specs, phase_aligned=True, seed_base=700)
            with tempfile.TemporaryDirectory() as tmp:
                folder = os.path.join(tmp, "seq20")
                os.makedirs(folder, exist_ok=True)
                for (v, a, _), entry in zip(parts, manifest["segments"]):
                    store.save_segment(folder, entry, v, a, None)
                store.write_manifest(folder, manifest)

                vae = _LinearVideoVAE()
                audio_vae = _LinearAudioVAE(sample_rate=sr, hop=hop)
                with mock.patch.object(audio_halo, "_sinc_resample", wraps=audio_halo._sinc_resample) as spy_sinc:
                    written_path, info = continuous_decode.export_continuous_latent(
                        folder,
                        "seq20",
                        vae,
                        audio_vae=audio_vae,
                        audio_normalize="raw",
                        audio_core_ticks=256,
                        audio_halo_ticks=40,
                    )
                self.assertEqual(
                    spy_sinc.call_count,
                    0,
                    f"expected zero _sinc_resample calls for {specs[1]} at {sr}Hz/hop={hop}",
                )
                self.assertTrue(os.path.isfile(written_path))
                self.assertIn("seams=(19 exact, 0 crossfaded)", info)

    def test_carried_local_sample_and_context_av_decode_honor_source_start_tick(self):
        from h3_continuity import continuous_decode, nodes

        # 56f -> 56f/22f: cumulative_frames=56 => full=36, source_start=57 (vs legacy audio_tail_start=56)
        _, v1, a1 = _make_av_latent(56, seed=801)
        lat2, _, _ = _make_av_latent(56, seed=802)
        prev_entry = {
            "index": 1,
            "stem": "seg_0001",
            "frames": 56,
            "context_frames": 0,
            "carried_audio": False,
            "created": "2026-12-29T10:00:00",
        }
        seq = nodes.SequenceRef("seq", "/tmp/seq", 2, prev_entry, v1, a1, cumulative_frames=56)
        out_lat, _, _, plan, _ = nodes.prepare_segment(seq, lat2, 22, carry_audio=True)
        self.assertEqual(plan.carried_ticks, 36)
        self.assertEqual(plan.carried_audio_start, 0)
        self.assertEqual(plan.carried_audio_source_start, 57)

        v2, a2 = latents.split_h3_latent(out_lat, "test")
        self.assertEqual(
            latents.carried_difference(v2, a2, plan.carried_video, plan.carried_audio, audio_start=plan.carried_audio_start),
            0.0,
        )

        # carried_local_sample with recorded source_start_tick=57
        cur_entry = {
            "index": 2,
            "frames": 56,
            "context_frames": 22,
            "carried_audio": True,
            "carried_from": prev_entry["created"],
            "audio_pin": {
                "start_tick": plan.carried_audio_start,
                "ticks": plan.carried_ticks,
                "source_start_tick": plan.carried_audio_source_start,
            },
        }
        sr = 32000
        prev_end_sample = timing.sample_at_frame(56, sr)
        local_sample = media.carried_local_sample(prev_entry, prev_end_sample, cur_entry, 0, sr)
        expected_local = prev_end_sample - round(57 * sr / timing.AUDIO_TICKS_PER_SECOND)
        self.assertEqual(local_sample, expected_local)

        # Legacy entry without source_start_tick still falls back to audio_tail_start=56
        legacy_entry = {k: v for k, v in cur_entry.items() if k != "audio_pin"}
        legacy_local = media.carried_local_sample(prev_entry, prev_end_sample, legacy_entry, 0, sr)
        self.assertEqual(legacy_local, prev_end_sample - round(56 * sr / timing.AUDIO_TICKS_PER_SECOND))

        # H3C_ContextAVDecode lookback uses carried_audio_source_start=57
        from h3_continuity import vae_streaming_fusion

        vae = _LinearVideoVAE()
        audio_vae = _LinearAudioVAE(sample_rate=32000, hop=800)
        with mock.patch.object(
            vae_streaming_fusion,
            "decode_audio_halo_streaming",
            wraps=vae_streaming_fusion.decode_audio_halo_streaming,
        ) as spy_decode:
            continuous_decode.decode_context_av(
                out_lat, vae, audio_vae=audio_vae, segment=plan, halo_ticks=40, video_output="full_clip"
            )
        prepend_latent = spy_decode.call_args.kwargs["prepend_latent"]
        self.assertIsNotNone(prepend_latent)
        self.assertTrue(torch.equal(prepend_latent, a1[:1, ..., 57 - 40 : 57]))

    def test_partial_audio_context_frames_with_cumulative_phase(self):
        from h3_continuity import nodes

        # 73f -> 73f/39f with audio_context_frames=22:
        # cumulative_frames=73 => full=66, ticks=min(66, 37)=37, target_start=29, source_start=122-37=85
        _, v1, a1 = _make_av_latent(73, seed=901)
        lat2, _, _ = _make_av_latent(73, seed=902)
        seq = nodes.SequenceRef("seq", "/tmp/seq", 2, {"index": 1, "frames": 73}, v1, a1, cumulative_frames=73)
        out_lat, _, _, plan, _ = nodes.prepare_segment(seq, lat2, 39, carry_audio=True, audio_context_frames=22)
        self.assertEqual(plan.carried_ticks, 37)
        self.assertEqual(plan.carried_audio_start, 29)
        self.assertEqual(plan.carried_audio_source_start, 85)
        v2, a2 = latents.split_h3_latent(out_lat, "test")
        self.assertTrue(torch.equal(a2[..., 29 : 29 + 37], a1[..., 85 : 85 + 37]))
        self.assertEqual(
            latents.carried_difference(v2, a2, plan.carried_video, plan.carried_audio, audio_start=plan.carried_audio_start),
            0.0,
        )

    def test_scene_cumulative_frames_resets_at_cuts_and_breaks(self):
        manifest = {
            "segments": [
                {"index": 1, "frames": 56, "context_frames": 0, "created": "t1", "latent_width": 64, "latent_height": 64},
                {"index": 2, "frames": 56, "context_frames": 22, "carried_from": "t1", "created": "t2", "latent_width": 64, "latent_height": 64},
                {"index": 3, "frames": 73, "context_frames": 0, "created": "t3", "latent_width": 64, "latent_height": 64},
                {"index": 4, "frames": 73, "context_frames": 39, "carried_from": "t3", "created": "t4", "latent_width": 64, "latent_height": 64},
                # Lineage break on seg 5
                {"index": 5, "frames": 56, "context_frames": 22, "carried_from": "stale", "created": "t5", "latent_width": 64, "latent_height": 64},
            ]
        }
        segs = manifest["segments"]
        self.assertEqual(store.scene_cumulative_frames(manifest, None), 0)
        self.assertEqual(store.scene_cumulative_frames(manifest, segs[0]), 56)
        self.assertEqual(store.scene_cumulative_frames(manifest, segs[1]), 90)
        self.assertEqual(store.scene_cumulative_frames(manifest, segs[2]), 73)
        self.assertEqual(store.scene_cumulative_frames(manifest, segs[3]), 107)
        self.assertEqual(store.scene_cumulative_frames(manifest, segs[4]), 56)


if __name__ == "__main__":
    unittest.main()
