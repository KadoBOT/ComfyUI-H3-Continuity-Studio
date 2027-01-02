import importlib
import os
import sys
import tempfile
import types
import unittest
from unittest import mock

import torch


def _build_comfy_stubs():
    """Minimal CPU-only stubs used only when real ComfyUI is not importable."""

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

    folder_paths_mod = types.ModuleType("folder_paths")
    folder_paths_mod.get_output_directory = lambda: tempfile.gettempdir()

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
        Hidden=types.SimpleNamespace(
            extra_pnginfo="extra_pnginfo",
            dynprompt="dynprompt",
            unique_id="unique_id",
            execution_list="execution_list",
        ),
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
    video_types_mod.video_stream_color_space = lambda *a, **kw: None

    comfy_extras_mod = types.ModuleType("comfy_extras")
    comfy_extras_mod.__path__ = []
    nodes_audio_mod = types.ModuleType("comfy_extras.nodes_audio")
    nodes_audio_mod.load = lambda *a, **kw: None
    nodes_video_mod = types.ModuleType("comfy_extras.nodes_video")
    nodes_video_mod.LoadVideo = type("LoadVideo", (), {})
    nodes_video_mod.GetVideoComponents = type("GetVideoComponents", (), {})
    nodes_h3_mod = types.ModuleType("comfy_extras.nodes_minimax_h3")
    comfy_extras_mod.nodes_minimax_h3 = nodes_h3_mod

    server_mod = types.ModuleType("server")
    server_mod.PromptServer = types.SimpleNamespace(instance=None)

    nodes_mod = types.ModuleType("nodes")
    nodes_mod.LoadImage = type("LoadImage", (), {})
    nodes_mod.SaveImage = type("SaveImage", (), {})
    nodes_mod.NODE_CLASS_MAPPINGS = {}

    execution_mod = types.ModuleType("comfy_execution")
    graph_utils_mod = types.ModuleType("comfy_execution.graph_utils")
    graph_utils_mod.ExecutionBlocker = type("ExecutionBlocker", (), {})
    graph_utils_mod.is_link = lambda v: isinstance(v, list) and len(v) == 2
    execution_mod.graph_utils = graph_utils_mod

    return {
        "comfy": comfy_mod,
        "comfy.nested_tensor": nested_mod,
        "comfy.model_management": mm_mod,
        "folder_paths": folder_paths_mod,
        "comfy_api": comfy_api_mod,
        "comfy_api.latest": latest_mod,
        "comfy_api.latest._input_impl": input_impl_mod,
        "comfy_api.latest._input_impl.video_types": video_types_mod,
        "comfy_extras": comfy_extras_mod,
        "comfy_extras.nodes_audio": nodes_audio_mod,
        "comfy_extras.nodes_video": nodes_video_mod,
        "comfy_extras.nodes_minimax_h3": nodes_h3_mod,
        "nodes": nodes_mod,
        "server": server_mod,
        "comfy_execution": execution_mod,
        "comfy_execution.graph_utils": graph_utils_mod,
    }


comfy_nested_tensor = None
audio_halo = None
latents = None
media = None
store = None
timing = None


def _make_av_latent(frames: int, seed: int):
    gen = torch.Generator().manual_seed(seed)
    tokens = timing.tokens_for_frames(frames)
    ticks = timing.ticks_for_frames(frames)
    v = torch.randn((1, 24, tokens, 2, 2), generator=gen)
    a = torch.randn((1, 32, 2, ticks), generator=gen)
    return {"samples": comfy_nested_tensor.NestedTensor((v.clone(), a.clone()))}, v, a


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
    @classmethod
    def setUpClass(cls):
        global comfy_nested_tensor, audio_halo, latents, media, store, timing
        cls._sys_modules_patcher = None
        cls._before_modules = None
        cls._h3_pkg = None
        cls._before_h3_attrs = None
        if os.environ.get("COMFY_ROOT"):
            from tests.continuity_support import enable_comfy_cpu
            enable_comfy_cpu()
        try:
            comfy_nested_tensor = importlib.import_module("comfy.nested_tensor")
        except ImportError:
            cls._before_modules = set(sys.modules)
            cls._h3_pkg = sys.modules.get("h3_continuity")
            cls._before_h3_attrs = dict(cls._h3_pkg.__dict__) if cls._h3_pkg is not None else None
            stubs = {k: v for k, v in _build_comfy_stubs().items() if k not in sys.modules}
            cls._sys_modules_patcher = mock.patch.dict(sys.modules, stubs)
            cls._sys_modules_patcher.start()
            comfy_nested_tensor = importlib.import_module("comfy.nested_tensor")
        audio_halo = importlib.import_module("h3_continuity.audio_halo")
        latents = importlib.import_module("h3_continuity.latents")
        media = importlib.import_module("h3_continuity.media")
        store = importlib.import_module("h3_continuity.store")
        timing = importlib.import_module("h3_continuity.timing")

    @classmethod
    def tearDownClass(cls):
        global comfy_nested_tensor, audio_halo, latents, media, store, timing
        if cls._sys_modules_patcher is not None:
            cls._sys_modules_patcher.stop()
            cls._sys_modules_patcher = None
            for mod_name in list(set(sys.modules) - cls._before_modules):
                if mod_name == "h3_continuity" or mod_name.startswith("h3_continuity."):
                    sys.modules.pop(mod_name, None)
            if cls._h3_pkg is not None and cls._before_h3_attrs is not None:
                for attr in set(cls._h3_pkg.__dict__) - set(cls._before_h3_attrs):
                    delattr(cls._h3_pkg, attr)
                for attr, val in cls._before_h3_attrs.items():
                    if cls._h3_pkg.__dict__.get(attr) is not val:
                        setattr(cls._h3_pkg, attr, val)
            comfy_nested_tensor = None
            audio_halo = None
            latents = None
            media = None
            store = None
            timing = None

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

    def test_scene_cumulative_frames_trimmed_base_no_latents_and_multitrack(self):
        # Trimmed base_entry returns 0 (matching continuous_decode.partition_scenes trim_break)
        trimmed_base = {
            "index": 1,
            "frames": 56,
            "context_frames": 0,
            "played": 40,
            "created": "t1",
            "latent_width": 64,
            "latent_height": 64,
        }
        self.assertEqual(store.scene_cumulative_frames({"segments": [trimmed_base]}, trimmed_base), 0)

        # Imported / has_latents=False on base_entry returns 0, and breaks walk on prev
        imported_seg = {
            "index": 1,
            "frames": 56,
            "context_frames": 0,
            "has_latents": False,
            "created": "imp1",
            "latent_width": 64,
            "latent_height": 64,
        }
        cont_from_imported = {
            "index": 2,
            "frames": 56,
            "context_frames": 22,
            "carried_from": "imp1",
            "created": "t2",
            "latent_width": 64,
            "latent_height": 64,
        }
        self.assertEqual(store.scene_cumulative_frames({"segments": [imported_seg]}, imported_seg), 0)
        self.assertEqual(
            store.scene_cumulative_frames({"segments": [imported_seg, cont_from_imported]}, cont_from_imported),
            56,
        )

        # Multi-track chain across interleaved cutaway index follows carried_from == seg["created"]
        mt_manifest = {
            "segments": [
                {"index": 1, "frames": 56, "context_frames": 0, "created": "a1", "latent_width": 64, "latent_height": 64},
                # Interleaved cutaway on another track at index 2
                {"index": 2, "frames": 39, "context_frames": 0, "created": "b1", "latent_width": 64, "latent_height": 64},
                # Continues from a1 across index 2
                {"index": 3, "frames": 56, "context_frames": 22, "carried_from": "a1", "created": "a2", "latent_width": 64, "latent_height": 64},
                # Continues from a2
                {"index": 4, "frames": 56, "context_frames": 22, "carried_from": "a2", "created": "a3", "latent_width": 64, "latent_height": 64},
            ]
        }
        mt_segs = mt_manifest["segments"]
        self.assertEqual(store.scene_cumulative_frames(mt_manifest, mt_segs[2]), 90)
        self.assertEqual(store.scene_cumulative_frames(mt_manifest, mt_segs[3]), 124)

    def test_cropped_tail_carry_does_not_poison_source_start_tick_or_media_sample(self):
        from h3_continuity import nodes

        # Previous base segment is 56f, but _resolve_tail_carry returned a cropped 22f tail.
        prev_entry = {
            "index": 1,
            "stem": "seg_0001",
            "frames": 56,
            "context_frames": 0,
            "carried_audio": False,
            "created": "2026-12-29T10:00:00",
        }
        _, cropped_v, cropped_a = _make_av_latent(22, seed=950)
        lat2, _, _ = _make_av_latent(56, seed=951)

        # Even if a caller passes cumulative_frames=56 with a cropped 22f tail, prepare_segment
        # must NOT set carried_audio_source_start in cropped-tail coordinates.
        seq = nodes.SequenceRef("seq", "/tmp/seq", 2, prev_entry, cropped_v, cropped_a, cumulative_frames=56)
        _, _, _, plan, _ = nodes.prepare_segment(seq, lat2, 22, carry_audio=True)
        self.assertIsNone(plan.carried_audio_source_start)

        # Defense-in-depth in media.carried_local_sample: a poisoned cropped-tail source_start_tick=1
        # on a 56f base clip must be rejected in favor of audio_tail_start(56, 93, 22) = 56.
        sr = 32000
        prev_end_sample = timing.sample_at_frame(56, sr)
        poisoned_entry = {
            "index": 2,
            "frames": 56,
            "context_frames": 22,
            "carried_audio": True,
            "carried_from": prev_entry["created"],
            "audio_pin": {
                "start_tick": 0,
                "ticks": 36,
                "source_start_tick": 1,
            },
        }
        fallback_sample = media.carried_local_sample(prev_entry, prev_end_sample, poisoned_entry, 0, sr)
        expected_fallback = prev_end_sample - round(56 * sr / timing.AUDIO_TICKS_PER_SECOND)
        self.assertEqual(fallback_sample, expected_fallback)

        # Out-of-bounds negative / > source_ticks source_start_tick also falls back safely.
        for bad_tick in (-5, 120):
            bad_entry = {**poisoned_entry, "audio_pin": {"start_tick": 0, "ticks": 36, "source_start_tick": bad_tick}}
            self.assertEqual(
                media.carried_local_sample(prev_entry, prev_end_sample, bad_entry, 0, sr),
                expected_fallback,
            )

    def test_audio_context_window_full_exceeds_source_ticks_and_validation(self):
        # Legal H3 chain 56f -> 39f/22f -> 73f/39f:
        # After 56f + 17f = 73f, prev clip is 39f (65 ticks), next clip is 73f/39f (122 ticks).
        # seam_overlap_ticks(73, 73, 39, cur_ticks=122) = 122 + 122 - 178 = 66 > source_ticks=65.
        # Must preserve seam_end=66 so target_start = 66 - 65 = 1 (not 0).
        src_start, tgt_start, ticks = timing.audio_context_window(
            39,
            65,
            39,
            0,
            cumulative_frames=73,
            target_frames=73,
            target_ticks=122,
        )
        self.assertEqual((src_start, tgt_start, ticks), (0, 1, 65))

        # Partial audio_context_frames=22 on the same seam keeps end aligned at seam_end=66.
        p_src, p_tgt, p_ticks = timing.audio_context_window(
            39,
            65,
            39,
            22,
            cumulative_frames=73,
            target_frames=73,
            target_ticks=122,
        )
        self.assertEqual((p_src, p_tgt, p_ticks), (65 - 37, 66 - 37, 37))

        # Short target_ticks where seam_overlap_ticks <= 0 must raise ValueError (not return ticks=0).
        with self.assertRaises(ValueError):
            timing.audio_context_window(
                56,
                93,
                22,
                0,
                cumulative_frames=56,
                target_frames=56,
                target_ticks=10,
            )

        # target_ticks < full must also raise ValueError.
        with self.assertRaises(ValueError):
            timing.audio_context_window(
                56,
                93,
                22,
                0,
                cumulative_frames=56,
                target_frames=None,
                target_ticks=20,
            )

    def test_stitch_scene_latents_tracks_audio_from_first_non_none_audio_part(self):
        # Leading video-only part followed by two phase-aligned audio+video continuations
        _, v0, _ = _make_av_latent(56, seed=960)
        parts, _ = _render_chain([(56, 0), (56, 22)], phase_aligned=True, seed_base=961)
        v1, a1, _ = parts[0]
        v2, a2, _ = parts[1]
        sv, sa, stats = latents.stitch_scene_latents([(v0, None, 0), (v1, a1, 22), (v2, a2, 22)])
        self.assertIsNotNone(sa)
        # Total cumulative video frames: 56 + (56-22) + (56-22) = 124f => cumulative_ticks_for_frames(124)
        self.assertEqual(timing.frames_for_tokens(sv.shape[2]), 124)
        self.assertEqual(sa.shape[-1], timing.cumulative_ticks_for_frames(124))
        prefix_ticks = timing.cumulative_ticks_for_frames(56)
        self.assertEqual(float(sa[..., :prefix_ticks].abs().max()), 0.0)
        self.assertGreater(float(sa[..., prefix_ticks:].abs().max()), 0.0)
        self.assertEqual(stats["crossfaded_seams"], 0)
        self.assertEqual(stats["exact_seams"], 1)
        self.assertEqual(stats["silent_frame_spans"], [(0, 56)])

    def test_stitch_scene_latents_pads_middle_and_trailing_audio_none_parts(self):
        _, v0, a0 = _make_av_latent(56, seed=970)
        _, v1, _ = _make_av_latent(56, seed=971)
        _, v2, a2 = _make_av_latent(56, seed=972)
        _, v3, _ = _make_av_latent(56, seed=973)

        # Middle silent part + trailing silent part: 56 + 34 + 34 + 34 = 158 frames
        sv, sa, stats = latents.stitch_scene_latents(
            [(v0, a0, 0), (v1, None, 22), (v2, a2, 22), (v3, None, 22)]
        )
        self.assertIsNotNone(sa)
        self.assertEqual(timing.frames_for_tokens(sv.shape[2]), 158)
        self.assertEqual(sa.shape[-1], timing.cumulative_ticks_for_frames(158))
        t0 = timing.cumulative_ticks_for_frames(56)
        t1 = timing.cumulative_ticks_for_frames(90)
        t2 = timing.cumulative_ticks_for_frames(124)
        self.assertGreater(float(sa[..., :t0].abs().max()), 0.0)
        self.assertEqual(float(sa[..., t0:t1].abs().max()), 0.0)
        self.assertGreater(float(sa[..., t1:t2].abs().max()), 0.0)
        self.assertEqual(float(sa[..., t2:].abs().max()), 0.0)
        self.assertEqual(stats["silent_frame_spans"], [(56, 90), (124, 158)])

    def test_clip_edits_preserve_audio_tail_helper(self):
        import json
        from h3_continuity import patches, stacks
        from h3_continuity import timeline as rules

        def _parse_doc(box0_extra=None):
            b0 = {"id": "b1", "frames": 141, "prompt": "Scene 1.", "cut": True}
            if box0_extra:
                b0.update(box0_extra)
            doc = {
                "version": 1,
                "prompt": "",
                "requires": [patches.FEATURE],
                "boxes": [
                    b0,
                    {"id": "b2", "frames": 119, "prompt": "Scene 2.", "cut": False},
                ],
            }
            return rules.parse(json.dumps(doc))

        def _patch(
            in_f,
            out_f,
            *,
            kind="ai_chunk",
            bypass=False,
            audio_mode="keep_original",
            exit_mode="keep_ending",
            snapped_start=None,
            snapped_end=None,
        ):
            p = {
                "id": f"p_{in_f}_{out_f}",
                "kind": kind,
                "in_frame": in_f,
                "out_frame": out_f,
                "bypass": bypass,
                "audio_mode": audio_mode,
            }
            if kind in ("ai_chunk", "keyframe_chunk"):
                p["exit_mode"] = exit_mode
                if snapped_start is not None:
                    p["snapped_start"] = snapped_start
                if snapped_end is not None:
                    p["snapped_end"] = snapped_end
            if kind == "keyframe_chunk":
                p["keyframe_image"] = {"filename": "kf.png", "subfolder": "", "type": "input"}
            return p

        # Unedited clip preserves tail
        tl_plain = _parse_doc()
        self.assertTrue(stacks.clip_edits_preserve_audio_tail(tl_plain, 0, 22, expected_played_frames=141))
        self.assertFalse(stacks.has_clip_edits(tl_plain, 0))

        # Interior patch [20, 60) and exact non-overlapping boundary [0, 119) preserve tail while has_clip_edits stays True
        for p in (_patch(20, 60), _patch(0, 119), _patch(10, 50, kind="audio_patch", audio_mode="mute")):
            tl_int = _parse_doc({"patches": [p]})
            self.assertTrue(stacks.has_clip_edits(tl_int, 0))
            self.assertTrue(stacks.clip_edits_preserve_audio_tail(tl_int, 0, 22, expected_played_frames=141))

        # Bypassed patch covering the tail preserves tail
        tl_bypass = _parse_doc({"patches": [_patch(119, 141, bypass=True)]})
        self.assertFalse(stacks.has_clip_edits(tl_bypass, 0))
        self.assertTrue(stacks.clip_edits_preserve_audio_tail(tl_bypass, 0, 22, expected_played_frames=141))

        # audio_pitch_preserve=False at default speed 1.0 preserves tail while has_clip_edits stays True
        tl_pitch = _parse_doc({"audio_pitch_preserve": False})
        self.assertTrue(stacks.has_clip_edits(tl_pitch, 0))
        self.assertTrue(stacks.clip_edits_preserve_audio_tail(tl_pitch, 0, 22, expected_played_frames=141))

        # Reset cases: trim_in, trim_out, speed, reverse, freeze, source_take, audio_source_take, overlapping patches
        reset_cases = [
            ("trim_in", {"trim_in": 1}),
            ("trim_out", {"trim_out": 140}),
            ("speed", {"speed": 1.25}),
            ("reverse", {"reverse": True}),
            ("freeze", {"freeze": {"source_take": "t0", "source_frame": 10, "frames": 141}}),
            ("source_take", {"source_take": "t_alt"}),
            ("audio_source_take", {"audio_source_take": "t_aud"}),
            ("tail_patch_1f_overlap", {"patches": [_patch(118, 120)]}),
            ("tail_patch_full", {"patches": [_patch(119, 141)]}),
            ("tail_audio_patch", {"patches": [_patch(120, 130, kind="audio_patch", audio_mode="duck")]}),
            ("continue_to_end_ai_chunk", {"patches": [_patch(20, 60, exit_mode="continue_to_end")]}),
            (
                "continue_to_end_keyframe_chunk",
                {"patches": [_patch(20, 60, kind="keyframe_chunk", exit_mode="continue_to_end")]},
            ),
            ("snapped_end_crosses_tail", {"patches": [_patch(20, 118, snapped_end=124)]}),
            ("snapped_end_crosses_tail_boundary", {"patches": [_patch(20, 119, snapped_end=124)]}),
        ]
        for label, extra in reset_cases:
            with self.subTest(case=label):
                tl = _parse_doc(extra)
                self.assertFalse(stacks.clip_edits_preserve_audio_tail(tl, 0, 22, expected_played_frames=141))

        # Suffix smaller than patches.GRID_BASE regenerates through tail even when raw out_frame == tail_start_clip
        tl_short_suffix = _parse_doc({"patches": [_patch(20, 141 - (patches.GRID_BASE - 1))]})
        self.assertFalse(
            stacks.clip_edits_preserve_audio_tail(
                tl_short_suffix, 0, patches.GRID_BASE - 1, expected_played_frames=141
            )
        )

        # Bypassed continue_to_end patch still preserves tail
        tl_bypass_cte = _parse_doc({"patches": [_patch(20, 60, exit_mode="continue_to_end", bypass=True)]})
        self.assertTrue(stacks.clip_edits_preserve_audio_tail(tl_bypass_cte, 0, 22, expected_played_frames=141))

        # Expected played frames mismatch returns False
        self.assertFalse(stacks.clip_edits_preserve_audio_tail(tl_plain, 0, 22, expected_played_frames=124))
        # Out-of-range index returns False
        self.assertFalse(stacks.clip_edits_preserve_audio_tail(tl_plain, 99, 22))

    def _run_timeline_execute_continuation(
        self,
        folder,
        name,
        manifest,
        doc,
        *,
        context_frames=22,
        target_frames=141,
        tail_carry_override=None,
    ):
        import json
        from h3_continuity import conditioning, timeline_node

        target_lat, _, _ = _make_av_latent(target_frames, seed=4242)

        def _fake_encode(box, *_a, **_kw):
            return [], target_lat

        patchers = [
            mock.patch.object(store, "sequence_dir", return_value=folder),
            mock.patch.object(conditioning, "encode", side_effect=_fake_encode),
            mock.patch.object(timeline_node, "resolve_continuation_guide", return_value=(False, None)),
        ]
        if tail_carry_override is not None:
            patchers.append(mock.patch.object(timeline_node, "_resolve_tail_carry", return_value=tail_carry_override))
        store.write_manifest(folder, manifest)
        with patchers[0], patchers[1], patchers[2]:
            if len(patchers) == 4:
                with patchers[3]:
                    out = timeline_node.H3C_Timeline.execute(
                        clip=object(),
                        vae=object(),
                        name=name,
                        width=32,
                        height=32,
                        context_frames=context_frames,
                        carry_audio=True,
                        timeline=json.dumps(doc),
                    )
            else:
                out = timeline_node.H3C_Timeline.execute(
                    clip=object(),
                    vae=object(),
                    name=name,
                    width=32,
                    height=32,
                    context_frames=context_frames,
                    carry_audio=True,
                    timeline=json.dumps(doc),
                )
        # NodeOutput returns tuple: (positive, negative, latent, segment, seed, prompt, info)
        args = out.args if hasattr(out, "args") else out
        return args[2], args[3]

    def _save_base_segment(self, folder, *, index, box_id, frames, context_frames, created, carried_from=None, seed=100):
        stem = f"seg_{index:04d}"
        _, v, a = _make_av_latent(frames, seed=seed)
        entry = {
            "index": index,
            "stem": stem,
            "frames": frames,
            "context_frames": context_frames,
            "carried_audio": context_frames > 0,
            "latent_width": 32,
            "latent_height": 32,
            "created": created,
            "timeline": {"box": box_id},
        }
        if carried_from is not None:
            entry["carried_from"] = carried_from
        store.save_segment(folder, entry, v, a, None)
        return entry, v, a

    def test_timeline_execute_preserves_and_resets_cumulative_frames(self):
        from h3_continuity import patches

        with tempfile.TemporaryDirectory() as folder:
            seg1, v1, a1 = self._save_base_segment(
                folder, index=1, box_id="b1", frames=141, context_frames=0, created="2026-12-29T10:00:01", seed=101
            )
            manifest = {"version": 1, "name": "seq_edit_clock", "segments": [seg1], "takes": []}

            def _doc_for(box0_extra=None):
                b0 = {"id": "b1", "frames": 141, "prompt": "Shot 1.", "cut": True}
                if box0_extra:
                    b0.update(box0_extra)
                return {
                    "version": 1,
                    "prompt": "",
                    "requires": [patches.FEATURE],
                    "boxes": [
                        b0,
                        {"id": "b2", "frames": 119, "prompt": "Shot 2.", "cut": False},
                    ],
                }

            # Preserved cases: interior patch, bypassed tail patch, audio_pitch_preserve=False at speed 1.0
            preserved_cases = [
                ("interior_patch", {
                    "patches": [{
                        "id": "p_int",
                        "kind": "ai_chunk",
                        "in_frame": 20,
                        "out_frame": 60,
                        "exit_mode": "keep_ending",
                        "audio_mode": "keep_original",
                        "bypass": False,
                    }],
                }),
                ("bypassed_tail_patch", {
                    "patches": [{
                        "id": "p_byp",
                        "kind": "ai_chunk",
                        "in_frame": 119,
                        "out_frame": 141,
                        "exit_mode": "keep_ending",
                        "audio_mode": "keep_original",
                        "bypass": True,
                    }],
                }),
                ("pitch_preserve_false_default_speed", {"audio_pitch_preserve": False}),
            ]
            for label, extra in preserved_cases:
                with self.subTest(preserved=label):
                    with mock.patch.object(timing, "seam_overlap_ticks", wraps=timing.seam_overlap_ticks) as seam_spy:
                        _, plan = self._run_timeline_execute_continuation(
                            folder, "seq_edit_clock", manifest, _doc_for(extra), context_frames=22, target_frames=141
                        )
                    self.assertEqual(plan.sequence.cumulative_frames, 141)
                    self.assertIsNotNone(plan.carried_audio_source_start)
                    self.assertGreater(seam_spy.call_count, 0)

            # Reset cases: trim_in, trim_out, speed, reverse, freeze, audio_source_take, active tail patch
            _, cropped_v, cropped_a = _make_av_latent(22, seed=202)
            reset_cases = [
                ("trim_in", {"trim_in": 4}, (v1, a1, None)),
                ("trim_out", {"trim_out": 124}, (cropped_v, cropped_a, None)),
                ("speed", {"speed": 1.25}, (cropped_v, cropped_a, None)),
                ("reverse", {"reverse": True}, (cropped_v, cropped_a, None)),
                ("freeze", {"freeze": {"source_take": seg1["created"], "source_frame": 10, "frames": 141}}, (cropped_v, cropped_a, None)),
                ("source_take", {"source_take": seg1["created"]}, (v1, a1, None)),
                ("audio_source_take", {"audio_source_take": seg1["created"]}, (v1, a1, None)),
                ("active_tail_patch", {
                    "patches": [{
                        "id": "p_tail",
                        "kind": "audio_patch",
                        "in_frame": 118,
                        "out_frame": 135,
                        "audio_mode": "mute",
                        "bypass": False,
                    }],
                }, (v1, a1, None)),
                ("continue_to_end_patch", {
                    "patches": [{
                        "id": "p_cte",
                        "kind": "ai_chunk",
                        "in_frame": 20,
                        "out_frame": 60,
                        "exit_mode": "continue_to_end",
                        "audio_mode": "keep_original",
                        "bypass": False,
                    }],
                }, (v1, a1, None)),
                ("snapped_end_tail_patch", {
                    "patches": [{
                        "id": "p_snap",
                        "kind": "ai_chunk",
                        "in_frame": 20,
                        "out_frame": 118,
                        "snapped_end": 124,
                        "exit_mode": "keep_ending",
                        "audio_mode": "keep_original",
                        "bypass": False,
                    }],
                }, (v1, a1, None)),
                ("cropped_tail_carry", {
                    "patches": [{
                        "id": "p_int_cropped",
                        "kind": "ai_chunk",
                        "in_frame": 20,
                        "out_frame": 60,
                        "exit_mode": "keep_ending",
                        "audio_mode": "keep_original",
                        "bypass": False,
                    }],
                }, (cropped_v, cropped_a, None)),
            ]
            for label, extra, carry_override in reset_cases:
                with self.subTest(reset=label):
                    with mock.patch.object(timing, "seam_overlap_ticks", wraps=timing.seam_overlap_ticks) as seam_spy:
                        _, plan = self._run_timeline_execute_continuation(
                            folder,
                            "seq_edit_clock",
                            manifest,
                            _doc_for(extra),
                            context_frames=22,
                            target_frames=141,
                            tail_carry_override=carry_override,
                        )
                    self.assertEqual(plan.sequence.cumulative_frames, 0)
                    self.assertIsNone(plan.carried_audio_source_start)
                    self.assertEqual(seam_spy.call_count, 0)

            # Existing _layers_affect_tail guard still resets cumulative_frames even with an interior patch
            from h3_continuity import timeline_node
            with (
                mock.patch.object(timeline_node, "_layers_affect_tail", return_value=True),
                mock.patch.object(timing, "seam_overlap_ticks", wraps=timing.seam_overlap_ticks) as seam_spy,
            ):
                _, plan = self._run_timeline_execute_continuation(
                    folder,
                    "seq_edit_clock",
                    manifest,
                    _doc_for(preserved_cases[0][1]),
                    context_frames=22,
                    target_frames=141,
                    tail_carry_override=(v1, a1, None),
                )
            self.assertEqual(plan.sequence.cumulative_frames, 0)
            self.assertIsNone(plan.carried_audio_source_start)
            self.assertEqual(seam_spy.call_count, 0)

    def test_12_clip_141f_chain_with_interior_patches_stays_within_8_3ms_drift(self):
        from h3_continuity import patches

        context_frames = 22
        clip_frames = 141
        new_frames = clip_frames - context_frames  # 119
        num_clips = 12

        with tempfile.TemporaryDirectory() as folder:
            seg1, v1, a1 = self._save_base_segment(
                folder,
                index=1,
                box_id="b1",
                frames=clip_frames,
                context_frames=0,
                created="2026-12-29T10:00:01",
                seed=3001,
            )
            manifest = {"version": 1, "name": "seq_12_patched", "segments": [seg1], "takes": []}
            boxes = [{
                "id": "b1",
                "frames": clip_frames,
                "prompt": "Clip 1.",
                "cut": True,
                "patches": [{
                    "id": "p_b1",
                    "kind": "ai_chunk",
                    "in_frame": 20,
                    "out_frame": 60,
                    "exit_mode": "keep_ending",
                    "audio_mode": "keep_original",
                    "bypass": False,
                }],
            }]
            parts = [(v1, a1, 0)]
            seam_calls = 0

            for clip_num in range(2, num_clips + 1):
                prev_box = boxes[-1]
                # Every predecessor clip carries an interior patch well before [tail_start_clip, trim_end)
                if "patches" not in prev_box:
                    prev_box["patches"] = [{
                        "id": f"p_b{clip_num - 1}",
                        "kind": "ai_chunk",
                        "in_frame": 17,
                        "out_frame": 51,
                        "exit_mode": "keep_ending",
                        "audio_mode": "keep_original",
                        "bypass": False,
                    }]
                boxes.append({
                    "id": f"b{clip_num}",
                    "frames": new_frames,
                    "prompt": f"Clip {clip_num}.",
                    "cut": False,
                })
                doc = {
                    "version": 1,
                    "prompt": "",
                    "requires": [patches.FEATURE],
                    "boxes": boxes,
                }
                expected_cum = clip_frames + (clip_num - 2) * new_frames
                with mock.patch.object(timing, "seam_overlap_ticks", wraps=timing.seam_overlap_ticks) as seam_spy:
                    out_lat, plan = self._run_timeline_execute_continuation(
                        folder,
                        "seq_12_patched",
                        manifest,
                        doc,
                        context_frames=context_frames,
                        target_frames=clip_frames,
                    )
                self.assertEqual(plan.sequence.cumulative_frames, expected_cum)
                self.assertGreater(seam_spy.call_count, 0)
                seam_calls += seam_spy.call_count

                v_out, a_out = latents.split_h3_latent(out_lat, "test")
                stem = f"seg_{clip_num:04d}"
                created = f"2026-12-29T10:00:{clip_num:02d}"
                entry = {
                    "index": clip_num,
                    "stem": stem,
                    "frames": clip_frames,
                    "context_frames": context_frames,
                    "carried_audio": True,
                    "carried_from": manifest["segments"][-1]["created"],
                    "latent_width": 32,
                    "latent_height": 32,
                    "created": created,
                    "timeline": {"box": f"b{clip_num}"},
                }
                store.save_segment(folder, entry, v_out, a_out, None)
                manifest["segments"].append(entry)
                parts.append((v_out, a_out, context_frames))

                # Check cumulative audio drift at every step of the chain
                sv, sa, _ = latents.stitch_scene_latents(parts)
                total_frames = timing.frames_for_tokens(int(sv.shape[2]))
                video_sec = total_frames / timing.FPS
                audio_sec = int(sa.shape[-1]) / timing.AUDIO_TICKS_PER_SECOND
                drift_ms = abs(audio_sec - video_sec) * 1000.0
                self.assertLessEqual(drift_ms, 8.34, f"clip {clip_num}: drift_ms={drift_ms:.3f}")

            self.assertGreaterEqual(seam_calls, num_clips - 1)
            sv_final, sa_final, stats = latents.stitch_scene_latents(parts)
            total_frames = timing.frames_for_tokens(int(sv_final.shape[2]))
            self.assertEqual(total_frames, clip_frames + (num_clips - 1) * new_frames)  # 1450 frames
            self.assertEqual(int(sa_final.shape[-1]), timing.cumulative_ticks_for_frames(total_frames))
            self.assertEqual(stats["exact_seams"], num_clips - 1)
            self.assertEqual(stats["crossfaded_seams"], 0)


if __name__ == "__main__":
    unittest.main()
