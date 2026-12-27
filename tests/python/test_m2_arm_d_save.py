"""Milestone 2 Task 4 tests: Lazy `H3C_SaveSegment` Arm D save — raw `audio_vae` decode
(bypassing `VAEDecodeAudio`'s global `std * 5.0` limiter), `VAEDecodeAudio` fallback 20ms splice
(Review Focus #1), zero-reencode stream-copy, windowed >362f alignment & `patch_origin_frame=0`,
archived `source_take` base resolution, `defer_full_video`, and post-save `bridge_splicer`."""

import datetime
import json
import os
import shutil
import tempfile
import unittest
from unittest import mock

import av
import torch

from tests.continuity_support import enable_comfy_cpu

enable_comfy_cpu()

import comfy.nested_tensor  # noqa: E402
from comfy_execution.graph_utils import ExecutionBlocker  # noqa: E402
from h3_continuity import (  # noqa: E402
    conditioning,
    media,
    nodes,
    patches,
    stacks,
    store,
    takes,
    timeline as rules,
    timeline_node,
    timing,
)

from .helpers import box, document  # noqa: E402
from .test_partial_video import coded  # noqa: E402
from .test_patch_render_and_carry import (  # noqa: E402
    SIZE,
    FakeCoreNodes,
    FakeVideoVAE,
    RecordingClip,
    _av_latent,
    _make_latents,
)

SR_32K = 32000


def _write_seg_32k(
    folder,
    stem,
    images,
    waveform,
    *,
    created,
    sr=SR_32K,
    fps=24,
    codec="H.264",
    color_space="sRGB",
    index=1,
    box_id="a",
    context_frames=0,
    played=None,
    video_latent=None,
    audio_latent=None,
    extra=None,
):
    frame_count = images.shape[0]
    played_f = frame_count if played is None else played
    total_f = context_frames + played_f
    grid_total = total_f
    if grid_total < 5 or (grid_total - 5) % 17 != 0:
        grid_total = 5 + 17 * max(0, (grid_total - 5 + 16) // 17)
    if video_latent is None or audio_latent is None:
        v_lat, a_lat = _make_latents(grid_total, pattern=True)
        if video_latent is None:
            video_latent = v_lat
        if audio_latent is None:
            audio_latent = a_lat
    entry = {
        "index": index,
        "stem": stem,
        "frames": grid_total,
        "context_frames": context_frames,
        "latent_width": video_latent.shape[4] * 16,
        "latent_height": video_latent.shape[3] * 16,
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
    if played is not None or grid_total > context_frames + frame_count:
        entry["played"] = played_f
    if extra:
        entry.update(extra)
    play_s0 = timing.sample_at_frame(context_frames, sr)
    play_s1 = timing.sample_at_frame(context_frames + played_f, sr)
    played_audio = (waveform[:, play_s0:play_s1], sr) if waveform is not None else None
    media.write_segment_video(
        os.path.join(folder, entry["video"]["file"]),
        images,
        fps,
        16,
        audio=played_audio,
        color_space=color_space,
        codec=codec,
    )
    store.save_last_frame(folder, entry, images[-1])
    store.save_segment(folder, entry, video_latent, audio_latent, waveform)
    return entry


def _inspect_packets(path):
    with av.open(path) as container:
        vs = container.streams.video[0]
        vc = vs.codec_context
        packets = [(p.pts, p.dts, p.duration, str(p.time_base)) for p in container.demux(vs) if p.size]
        return {
            "codec": vc.name,
            "codec_tag": vs.codec_tag,
            "pix_fmt": vc.pix_fmt,
            "average_rate": vs.average_rate,
            "packets": packets,
            "audio_streams": len(container.streams.audio),
        }


class DecodingAudioVAE:
    """Fake AudioVAE returning `[1, S, 2]` with configurable amplitude (never applying `std * 5.0` limiting)."""

    def __init__(self, sr=SR_32K, *, output_sr=None, decode_fn=None):
        self.audio_sample_rate = sr
        if output_sr is not None:
            self.audio_sample_rate_output = output_sr
        self.decode_fn = decode_fn
        self.decode_calls = []

    def decode(self, audio_latent):
        self.decode_calls.append({
            "shape": tuple(audio_latent.shape),
            "grad_enabled": torch.is_grad_enabled(),
        })
        if self.decode_fn is not None:
            return self.decode_fn(audio_latent)
        ticks = int(audio_latent.shape[-1])
        sr = getattr(self, "audio_sample_rate_output", self.audio_sample_rate)
        samples = round(ticks * sr / timing.AUDIO_TICKS_PER_SECOND)
        # Map per-tick channel 0 mean directly to output waveform samples [1, S, 2]
        per_tick = audio_latent[:1, 0, :, :].float().cpu()  # [1, 2, T]
        out = torch.zeros((1, samples, 2), dtype=torch.float32)
        spt = sr / timing.AUDIO_TICKS_PER_SECOND
        for t in range(ticks):
            s0 = round(t * spt)
            s1 = round((t + 1) * spt)
            if s1 > s0:
                out[0, s0:s1, 0] = per_tick[0, 0, t]
                out[0, s0:s1, 1] = per_tick[0, 1, t]
        return out


class M2ArmDSaveTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="h3c-m2-arm-d-save-")
        self.seq_root = os.path.join(self.tmp, "sequences")
        os.makedirs(self.seq_root, exist_ok=True)
        self.folder = os.path.join(self.seq_root, "seq_save_d")
        os.makedirs(self.folder, exist_ok=True)
        self._patches = [
            mock.patch.object(nodes, "sequences_root", return_value=self.seq_root),
            mock.patch("h3_continuity.timeline_api.service.authorize_sequence", lambda *a, **k: None),
        ]
        for p in self._patches:
            p.start()

    def tearDown(self):
        nodes.wait_full_video(self.folder, 15)
        for p in reversed(self._patches):
            p.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    # ------------------------------------------------------------------
    # 1. check_lazy_status matrix (connected None vs omitted _UNCONNECTED)
    # ------------------------------------------------------------------
    def test_check_lazy_status_matrix_for_arm_d_and_visual_runs(self):
        raw_seg = nodes.SegmentPlan(
            None, 0, 0, 124, (4, 6), None, None,
            timeline={"skip_video_decode": True, "use_raw_audio_vae": True},
        )
        # Connected unevaluated lazy sockets (passed as None by ComfyUI) -> Arm D raw skips everything
        self.assertEqual(
            nodes.H3C_SaveSegment.check_lazy_status(
                raw_seg, None, 24.0, True, 16, images=None, audio=None, guide_frames=None
            ),
            [],
        )
        # Omitted optional sockets also return []
        self.assertEqual(nodes.H3C_SaveSegment.check_lazy_status(raw_seg, None, 24.0, True, 16), [])

        fb_seg = nodes.SegmentPlan(
            None, 0, 0, 124, (4, 6), None, None,
            timeline={"skip_video_decode": True, "use_raw_audio_vae": False},
        )
        # Connected unevaluated lazy sockets on Arm D fallback -> requests ONLY ["audio"]
        self.assertEqual(
            nodes.H3C_SaveSegment.check_lazy_status(
                fb_seg, None, 24.0, True, 16, images=None, audio=None, guide_frames=None
            ),
            ["audio"],
        )
        # Once audio is evaluated, requests nothing
        self.assertEqual(
            nodes.H3C_SaveSegment.check_lazy_status(
                fb_seg, None, 24.0, True, 16,
                images=None,
                audio={"waveform": torch.zeros(1, 2, 100), "sample_rate": SR_32K},
                guide_frames=None,
            ),
            [],
        )
        # Unconnected (omitted) audio socket must NOT be requested (_UNCONNECTED sentinel)
        self.assertEqual(
            nodes.H3C_SaveSegment.check_lazy_status(
                fb_seg, None, 24.0, True, 16, images=None, guide_frames=None
            ),
            [],
        )

        vis_seg = nodes.SegmentPlan(None, 0, 0, 124, (4, 6), None, None, timeline={"patch": "p1"})
        self.assertEqual(
            set(nodes.H3C_SaveSegment.check_lazy_status(
                vis_seg, None, 24.0, True, 16, images=None, audio=None, guide_frames=None
            )),
            {"images", "audio", "guide_frames"},
        )
        # Unconnected guide_frames omitted -> only requests connected images + audio
        self.assertEqual(
            set(nodes.H3C_SaveSegment.check_lazy_status(
                vis_seg, None, 24.0, True, 16, images=None, audio=None
            )),
            {"images", "audio"},
        )
        # All optional sockets omitted -> []
        self.assertEqual(nodes.H3C_SaveSegment.check_lazy_status(vis_seg, None, 24.0, True, 16), [])
        # ExecutionBlocker -> []
        self.assertEqual(
            nodes.H3C_SaveSegment.check_lazy_status(
                ExecutionBlocker(None), None, 24.0, True, 16, images=None, audio=None, guide_frames=None
            ),
            [],
        )

    # ------------------------------------------------------------------
    # 2. Review Focus #1 (raw audio_vae): bypass std*5 limiter, stream-copy,
    #    continuing clip context_frames/played/base_take/patch_origin_frame=0
    # ------------------------------------------------------------------
    def test_arm_d_raw_audio_vae_skips_std_limiter_and_workflow_audio(self):
        # Direct decode_raw_audio_latent checks: peak=4.0 preserved (no std*5 division),
        # no_grad active, audio_sample_rate_output precedence & 32000 default.
        total_frames = 124
        ctx = 39
        played = 85  # 39 + 85 == 124
        total_samples = timing.sample_at_frame(total_frames, SR_32K)
        in_frame, out_frame = 10, 56  # clip-local [10, 56) -> saved-run [49, 95)
        in_s = timing.sample_at_frame(ctx + in_frame, SR_32K)
        out_s = timing.sample_at_frame(ctx + out_frame, SR_32K)

        def _decode_peak_4(lat):
            out = torch.full((1, total_samples, 2), 0.15, dtype=torch.float32)
            out[0, in_s:out_s, :] = 4.0
            return out

        raw_vae = DecodingAudioVAE(sr=SR_32K, decode_fn=_decode_peak_4)
        v_base, a_base = _make_latents(total_frames, fill_v=0.25, fill_a=0.10)
        decoded_wave, decoded_sr = nodes.decode_raw_audio_latent(raw_vae, a_base)
        self.assertEqual(decoded_sr, SR_32K)
        self.assertEqual(tuple(decoded_wave.shape), (2, total_samples))
        self.assertAlmostEqual(float(decoded_wave.abs().max()), 4.0, places=5)
        self.assertFalse(raw_vae.decode_calls[-1]["grad_enabled"])

        # Precedence: audio_sample_rate_output > audio_sample_rate > 32000
        vae_out_sr = DecodingAudioVAE(sr=32000, output_sr=48000, decode_fn=lambda l: torch.zeros(1, 16, 2))
        self.assertEqual(nodes.decode_raw_audio_latent(vae_out_sr, a_base)[1], 48000)

        class MinimalAudioVAE:
            def decode(self, l):
                return torch.zeros(1, 16, 2)

        self.assertEqual(nodes.decode_raw_audio_latent(MinimalAudioVAE(), a_base)[1], 32000)

        # Full Arm D save on continuing clip (ctx=39, played=85) with images=None & audio=None
        t_base = "2026-11-30T02:00:01"
        base_wave = torch.linspace(-0.3, 0.3, total_samples, dtype=torch.float32).unsqueeze(0).repeat(2, 1)
        base_entry = _write_seg_32k(
            self.folder, "seg_0002", coded(played, 1, SIZE), base_wave,
            created=t_base, sr=SR_32K, index=1, box_id="b",
            context_frames=ctx, played=played, video_latent=v_base, audio_latent=a_base,
        )
        store.write_manifest(self.folder, {"version": 1, "name": "seq_save_d", "segments": [base_entry], "takes": []})

        win = patches.compute_audio_tick_window(played, ctx, in_frame, out_frame, int(a_base.shape[-1]))
        sampled_audio = a_base.clone()
        sampled_audio[..., win.in_tick:win.out_tick] = 0.91
        sampled_latent = _av_latent(v_base.clone(), sampled_audio)

        seq_ref = nodes.SequenceRef("seq_save_d", self.folder, 1, base_entry, None, None)
        seg = nodes.SegmentPlan(
            sequence=seq_ref,
            context_frames=ctx,
            carried_ticks=0,
            frames=total_frames,
            latent_size=tuple(v_base.shape[3:]),
            carried_video=v_base.clone(),
            carried_audio=None,
            description="Loud thunderclap.",
            timeline={
                "patch": "p1",
                "box": "b",
                "patch_kind": "audio_patch",
                "audio_mode": "ai_audio_only",
                "base_take": t_base,
                "in_frame": in_frame,
                "out_frame": out_frame,
                "in_tick": win.in_tick,
                "out_tick": win.out_tick,
                "rel_in_tick": win.rel_in_tick,
                "rel_out_tick": win.rel_out_tick,
                "output_start_l": 0,
                "audio_window": {
                    "in_tick": win.in_tick,
                    "out_tick": win.out_tick,
                    "rel_in_tick": win.rel_in_tick,
                    "rel_out_tick": win.rel_out_tick,
                    "output_start_l": 0,
                    "output_end_l": total_frames,
                    "run_frames": total_frames,
                    "is_full_clip": True,
                    "context_frames": ctx,
                },
                "skip_video_decode": True,
                "use_raw_audio_vae": True,
                "audio_only": True,
                "defer_full_video": True,
                "played": played,
                "seed": 77,
            },
            timeline_complete=True,
            audio_vae=raw_vae,
        )

        with mock.patch.object(
            media, "stream_copy_video_with_audio", wraps=media.stream_copy_video_with_audio
        ) as spy_copy, mock.patch.object(
            av.VideoFrame, "from_ndarray", side_effect=AssertionError("Arm D save must NOT re-encode video")
        ), mock.patch.object(
            nodes, "rebuild_full_video", side_effect=AssertionError("must respect defer_full_video=True")
        ):
            nodes.H3C_SaveSegment.execute(seg, sampled_latent, 24.0, True, 16, images=None, audio=None)

        self.assertEqual(spy_copy.call_count, 1)
        manifest = store.load_manifest(self.folder)
        self.assertEqual(len(manifest.get("patches", [])), 1)
        p_entry = manifest["patches"][0]
        self.assertEqual(p_entry["patch"], "p1")
        self.assertEqual(p_entry["stem"], "patch@p1")
        self.assertEqual(p_entry["base_take"], t_base)
        self.assertEqual(p_entry["context_frames"], ctx)
        self.assertEqual(p_entry["played"], played)
        self.assertEqual(p_entry["frames"], total_frames)
        self.assertEqual(p_entry["patch_origin_frame"], 0)
        self.assertTrue(p_entry["latent_is_full_clip"])
        self.assertEqual(p_entry["audio_sample_rate"], SR_32K)
        self.assertEqual(p_entry["video"]["file"], "patch@p1.mp4")
        self.assertEqual(p_entry["video"]["frames"], played)
        for transient in ("skip_video_decode", "use_raw_audio_vae", "audio_only", "defer_full_video"):
            self.assertNotIn(transient, p_entry["timeline"])

        # Stream-copied video matches base video packets & has muxed audio; _last.png copied.
        base_mp4 = os.path.join(self.folder, base_entry["video"]["file"])
        patch_mp4 = os.path.join(self.folder, "patch@p1.mp4")
        self.assertTrue(os.path.isfile(patch_mp4))
        self.assertTrue(os.path.isfile(os.path.join(self.folder, "patch@p1_last.png")))
        p_info = _inspect_packets(patch_mp4)
        self.assertEqual(p_info["packets"], _inspect_packets(base_mp4)["packets"])
        self.assertEqual(p_info["audio_streams"], 1)

        # Saved latents: video untouched, audio spliced strictly on [in_tick:out_tick]
        pv, pa = store.load_segment_latents(self.folder, p_entry)
        self.assertTrue(torch.equal(pv, v_base))
        self.assertTrue(torch.equal(pa[..., :win.in_tick], a_base[..., :win.in_tick]))
        self.assertTrue(torch.equal(pa[..., win.out_tick:], a_base[..., win.out_tick:]))
        self.assertTrue(torch.allclose(pa[..., win.in_tick:win.out_tick], torch.full_like(pa[..., win.in_tick:win.out_tick], 0.91)))

        # Saved waveform: outside [in_s:out_s] bit-identical to base_wave; interior preserves peak == 4.0!
        saved_wave = store.load_waveform(self.folder, p_entry)
        xf = round(0.020 * SR_32K)  # 640 samples
        self.assertTrue(torch.equal(saved_wave[:, :in_s], base_wave[:, :in_s]))
        self.assertTrue(torch.equal(saved_wave[:, out_s:], base_wave[:, out_s:]))
        self.assertAlmostEqual(float(saved_wave[:, in_s + xf : out_s - xf].max()), 4.0, places=5)
        self.assertAlmostEqual(float(saved_wave[:, in_s + xf : out_s - xf].min()), 4.0, places=5)

        # Re-saving archives prior patch@p1 into takes/patch@p1_<ts>/ with unique created ID
        first_created = p_entry["created"]
        nodes.H3C_SaveSegment.execute(seg, sampled_latent, 24.0, True, 16, images=None, audio=None)
        manifest2 = store.load_manifest(self.folder)
        self.assertEqual(len(manifest2["patches"]), 1)
        self.assertNotEqual(manifest2["patches"][0]["created"], first_created)
        archived = takes.saved_takes(self.folder)
        self.assertEqual(len(archived), 1)
        self.assertTrue(archived[0]["folder"].startswith("takes/patch@p1_"))

    # ------------------------------------------------------------------
    # 3. Review Focus #1 (VAEDecodeAudio fallback): global std*5 attenuation
    #    NEVER alters outside audio; smooth 20ms cosine crossfade inside
    # ------------------------------------------------------------------
    def test_arm_d_fallback_splice_preserves_outside_audio_bit_identically(self):
        total_frames = 124
        in_frame, out_frame = 39, 85
        total_samples = timing.sample_at_frame(total_frames, SR_32K)
        in_s = timing.sample_at_frame(in_frame, SR_32K)
        out_s = timing.sample_at_frame(out_frame, SR_32K)

        t_base = "2026-11-30T03:00:01"
        v_base, a_base = _make_latents(total_frames, fill_v=0.2, fill_a=0.1)
        # Non-trivial base waveform so bit-identity checks catch any scaling/drift
        t_axis = torch.arange(total_samples, dtype=torch.float32)
        base_wave = torch.stack([
            0.4 * torch.sin(t_axis * 0.01) + 0.1,
            0.35 * torch.cos(t_axis * 0.013) - 0.05,
        ], dim=0)
        base_entry = _write_seg_32k(
            self.folder, "seg_0001", coded(total_frames, 0, SIZE), base_wave,
            created=t_base, sr=SR_32K, index=1, box_id="a",
            context_frames=0, video_latent=v_base, audio_latent=a_base,
        )
        store.write_manifest(self.folder, {"version": 1, "name": "seq_save_d", "segments": [base_entry], "takes": []})

        # Simulate ComfyUI VAEDecodeAudio's global std*5.0 limiter triggered by a loud transient inside [39, 85)
        raw_decoded = base_wave.clone().unsqueeze(0)  # [1, 2, S]
        raw_decoded[:, :, in_s:out_s] = 3.5
        std_factor = torch.std(raw_decoded, dim=[1, 2], keepdim=True) * 5.0
        std_factor[std_factor < 1.0] = 1.0
        self.assertGreater(float(std_factor.item()), 3.0)  # verify strong global attenuation occurred!
        attenuated = raw_decoded / std_factor
        expected_inner_level = float(3.5 / std_factor.item())
        # Confirm outside audio WAS attenuated in the workflow waveform
        self.assertFalse(torch.allclose(attenuated[0, :, :in_s], base_wave[:, :in_s]))

        win = patches.compute_audio_tick_window(total_frames, 0, in_frame, out_frame, int(a_base.shape[-1]))
        sampled_audio = a_base.clone()
        sampled_audio[..., win.in_tick:win.out_tick] = 0.77
        sampled_latent = _av_latent(v_base.clone(), sampled_audio)

        seq_ref = nodes.SequenceRef("seq_save_d", self.folder, 1, base_entry, None, None)
        seg_fb = nodes.SegmentPlan(
            sequence=seq_ref,
            context_frames=0,
            carried_ticks=0,
            frames=total_frames,
            latent_size=tuple(v_base.shape[3:]),
            carried_video=v_base.clone(),
            carried_audio=None,
            timeline={
                "patch": "p1",
                "box": "a",
                "patch_kind": "audio_patch",
                "audio_mode": "ai_audio_only",
                "base_take": t_base,
                "in_frame": in_frame,
                "out_frame": out_frame,
                "in_tick": win.in_tick,
                "out_tick": win.out_tick,
                "rel_in_tick": win.rel_in_tick,
                "rel_out_tick": win.rel_out_tick,
                "output_start_l": 0,
                "skip_video_decode": True,
                "use_raw_audio_vae": False,
                "audio_only": True,
                "defer_full_video": True,
            },
            timeline_complete=True,
            audio_vae=None,
        )

        # Missing BOTH audio_vae and workflow audio raises ValueError cleanly
        with self.assertRaisesRegex(ValueError, r"audio_vae|audio"):
            nodes.H3C_SaveSegment.execute(seg_fb, sampled_latent, 24.0, True, 16, images=None, audio=None)
        self.assertEqual(store.load_manifest(self.folder).get("patches", []), [])

        # Execute with lazy workflow `audio` and `images=None`
        with mock.patch.object(
            av.VideoFrame, "from_ndarray", side_effect=AssertionError("Arm D fallback must NOT re-encode video")
        ):
            nodes.H3C_SaveSegment.execute(
                seg_fb,
                sampled_latent,
                24.0,
                True,
                16,
                images=None,
                audio={"waveform": attenuated, "sample_rate": SR_32K},
            )

        p_entry = store.load_manifest(self.folder)["patches"][0]
        saved_wave = store.load_waveform(self.folder, p_entry)
        xf = round(0.020 * SR_32K)  # 640 samples
        # Outside [in_s : out_s]: BIT-IDENTICAL to original base_wave despite std*5 attenuation!
        self.assertTrue(torch.equal(saved_wave[:, :in_s], base_wave[:, :in_s]))
        self.assertTrue(torch.equal(saved_wave[:, out_s:], base_wave[:, out_s:]))
        # Interior [in_s + 640 : out_s - 640]: regenerated audio
        self.assertTrue(torch.allclose(
            saved_wave[:, in_s + xf : out_s - xf],
            torch.full((2, out_s - in_s - 2 * xf), expected_inner_level),
            atol=1e-5,
        ))
        # Smooth 20ms cosine crossfades at both boundaries (no step click)
        self.assertLess(float(saved_wave[0, in_s - 1 : in_s + xf + 1].diff().abs().max()), 0.02)
        self.assertLess(float(saved_wave[0, out_s - xf - 1 : out_s + 1].diff().abs().max()), 0.02)

        # Failed re-save (missing both audio_vae and audio) MUST NOT archive existing patch@p1 or mutate manifest
        existing_created = p_entry["created"]
        with self.assertRaisesRegex(ValueError, r"audio_vae|audio"):
            nodes.H3C_SaveSegment.execute(seg_fb, sampled_latent, 24.0, True, 16, images=None, audio=None)
        after_fail = store.load_manifest(self.folder)
        self.assertEqual(len(after_fail["patches"]), 1)
        self.assertEqual(after_fail["patches"][0]["created"], existing_created)
        self.assertEqual(takes.saved_takes(self.folder), [])
        self.assertTrue(os.path.isfile(os.path.join(self.folder, "patch@p1.mp4")))

    # ------------------------------------------------------------------
    # 4. Windowed >362f E2E (Handoff Notes #2 & #3): tick-exact left-pad,
    #    patch_origin_frame=0, and clean stacks.substitute compositing
    # ------------------------------------------------------------------
    def test_arm_d_windowed_over_362f_e2e_sets_patch_origin_zero_and_composites_cleanly(self):
        sr = 8000  # 200 samples/tick, fast for 498f clip
        ctx = 39
        played = 459
        total_l = ctx + played  # 498 (>362)
        in_frame, out_frame = 161, 201  # saved-run [200, 240)
        t_long = "2026-11-30T04:00:01"

        v_long, a_long = _make_latents(total_l, fill_v=0.2, fill_a=0.1)
        base_wave = torch.cat([
            torch.full((2, timing.sample_at_frame(ctx, sr)), 0.1, dtype=torch.float32),
            torch.full((2, timing.sample_at_frame(played, sr)), 0.4, dtype=torch.float32),
        ], dim=1)
        seg_long = _write_seg_32k(
            self.folder, "seg_0001", coded(played, 0, SIZE), base_wave,
            created=t_long, sr=sr, index=1, box_id="a",
            context_frames=ctx, played=played, video_latent=v_long, audio_latent=a_long,
        )
        store.write_manifest(self.folder, {"version": 1, "name": "seq_save_d", "segments": [seg_long], "takes": []})

        p_long = {
            "id": "p_long",
            "kind": "audio_patch",
            "in_frame": in_frame,
            "out_frame": out_frame,
            "audio_mode": "ai_audio_only",
            "prompt": "Distant siren wailing.",
            "bypass": False,
        }
        doc = document(
            [box("a", played, "Long clip.", cut=True, exact=True, patches=[p_long])],
            requires=[patches.FEATURE],
            max_frames=total_l,
        )
        doc["render_patch"] = "p_long"
        doc["defer_full_video"] = True

        # Fake AudioVAE that maps tick value directly to waveform samples at 40Hz (200 samples/tick at 8kHz)
        avae = DecodingAudioVAE(sr=sr)
        with mock.patch.object(conditioning, "_core", return_value=FakeCoreNodes()):
            tl_out = timeline_node.H3C_Timeline.execute(
                clip=RecordingClip(),
                vae=FakeVideoVAE(),
                audio_vae=avae,
                name="seq_save_d",
                width=SIZE,
                height=SIZE,
                context_frames=ctx,
                carry_audio=True,
                timeline=json.dumps(doc),
            )
        _, _, prep_latent, seg_w, _, _, _ = tl_out.args
        aw = seg_w.timeline["audio_window"]
        self.assertFalse(aw["is_full_clip"])
        self.assertGreater(aw["output_start_l"], 0)

        # Simulate sampler writing -0.65 strictly inside unmasked [rel_in_tick:rel_out_tick]
        sv, sa = prep_latent["samples"].tensors
        _, am = prep_latent["noise_mask"].tensors
        sampled_a = sa.clone()
        sampled_a = torch.where(am.expand_as(sampled_a) > 0.5, torch.full_like(sampled_a, -0.65), sampled_a)
        sampled_latent = _av_latent(sv.clone(), sampled_a)

        with mock.patch.object(
            av.VideoFrame, "from_ndarray", side_effect=AssertionError("windowed Arm D must not re-encode video")
        ):
            nodes.H3C_SaveSegment.execute(seg_w, sampled_latent, 24.0, True, 16, images=None, audio=None)

        saved_manifest = store.load_manifest(self.folder)
        p_entry = saved_manifest["patches"][0]
        # Handoff Note #2: patch_origin_frame MUST be explicitly 0 so stacks never double-offsets!
        self.assertIn("patch_origin_frame", p_entry)
        self.assertEqual(p_entry["patch_origin_frame"], 0)
        self.assertEqual(stacks._patch_origin_frame(p_entry, base_context_frames=ctx), 0)
        self.assertEqual(p_entry["frames"], total_l)
        self.assertEqual(p_entry["context_frames"], ctx)
        self.assertEqual(p_entry["played"], played)

        # Verify full-clip latent & waveform splice
        pv, pa = store.load_segment_latents(self.folder, p_entry)
        self.assertTrue(torch.equal(pv, v_long))
        self.assertTrue(torch.equal(pa[..., :aw["in_tick"]], a_long[..., :aw["in_tick"]]))
        self.assertTrue(torch.equal(pa[..., aw["out_tick"]:], a_long[..., aw["out_tick"]:]))
        self.assertTrue(torch.allclose(
            pa[..., aw["in_tick"]:aw["out_tick"]],
            torch.full_like(pa[..., aw["in_tick"]:aw["out_tick"]], -0.65),
        ))

        spliced_wave = store.load_waveform(self.folder, p_entry)
        in_s = timing.sample_at_frame(ctx + in_frame, sr)
        out_s = timing.sample_at_frame(ctx + out_frame, sr)
        xf = round(0.020 * sr)
        self.assertTrue(torch.equal(spliced_wave[:, :in_s], base_wave[:, :in_s]))
        self.assertTrue(torch.equal(spliced_wave[:, out_s:], base_wave[:, out_s:]))
        self.assertTrue(torch.allclose(
            spliced_wave[:, in_s + xf : out_s - xf],
            torch.full((2, out_s - in_s - 2 * xf), -0.65),
            atol=1e-4,
        ))

        # End-to-end stacks.substitute MUST composite without double-offsetting!
        parsed = rules.parse(json.dumps(doc))
        with mock.patch.object(
            av.VideoFrame, "from_ndarray", side_effect=AssertionError("stack must stream-copy")
        ):
            view, _ = stacks.substitute(self.folder, parsed, saved_manifest, 1, 16)
        stack_entry = view["segments"][0]
        stack_wave = store.load_waveform(self.folder, stack_entry)
        stack_ctx = int(stack_entry.get("context_frames") or 0)
        ctx_s = timing.sample_at_frame(stack_ctx, sr)
        if ctx_s > 0:
            self.assertTrue(torch.allclose(stack_wave[:, :ctx_s], torch.full((2, ctx_s), 0.1), atol=1e-5))
        played_wave = stack_wave[:, ctx_s:]
        c0 = timing.sample_at_frame(in_frame, sr)
        c1 = timing.sample_at_frame(out_frame, sr)
        self.assertTrue(torch.allclose(played_wave[:, :c0], torch.full((2, c0), 0.4), atol=1e-5))
        self.assertTrue(torch.allclose(played_wave[:, c1:], torch.full((2, played_wave.shape[1] - c1), 0.4), atol=1e-5))
        self.assertTrue(torch.allclose(
            played_wave[:, c0 + xf : c1 - xf],
            torch.full((2, c1 - c0 - 2 * xf), -0.65),
            atol=1e-4,
        ))

        # Windowed >362f VAEDecodeAudio fallback (audio_vae=None, workflow window audio attenuated by std*5)
        seg_w_fb = nodes.SegmentPlan(
            sequence=seg_w.sequence,
            context_frames=seg_w.context_frames,
            carried_ticks=0,
            frames=seg_w.frames,
            latent_size=seg_w.latent_size,
            carried_video=seg_w.carried_video,
            carried_audio=None,
            timeline={**seg_w.timeline, "use_raw_audio_vae": False},
            timeline_complete=True,
            audio_vae=None,
        )
        win_ticks = int(sampled_a.shape[-1])
        win_samples = round(win_ticks * sr / timing.AUDIO_TICKS_PER_SECOND)
        win_wave_fb = torch.full((1, 2, win_samples), 0.05, dtype=torch.float32)  # simulated attenuated outside
        r0_s = round(aw["rel_in_tick"] * sr / timing.AUDIO_TICKS_PER_SECOND)
        r1_s = round(aw["rel_out_tick"] * sr / timing.AUDIO_TICKS_PER_SECOND)
        win_wave_fb[:, :, r0_s:r1_s] = 0.72
        nodes.H3C_SaveSegment.execute(
            seg_w_fb, sampled_latent, 24.0, True, 16, images=None,
            audio={"waveform": win_wave_fb, "sample_rate": sr},
        )
        fb_entry = store.load_manifest(self.folder)["patches"][0]
        self.assertEqual(fb_entry["patch_origin_frame"], 0)
        fb_wave = store.load_waveform(self.folder, fb_entry)
        self.assertTrue(torch.equal(fb_wave[:, :in_s], base_wave[:, :in_s]))
        self.assertTrue(torch.equal(fb_wave[:, out_s:], base_wave[:, out_s:]))
        self.assertTrue(torch.allclose(
            fb_wave[:, in_s + xf : out_s - xf],
            torch.full((2, out_s - in_s - 2 * xf), 0.72),
            atol=1e-4,
        ))

    # ------------------------------------------------------------------
    # 5. Archived source_take (HEVC 10-bit HDR 48fps), defer_full_video=False,
    #    restack (stacks.substitute), & post-save bridge_splicer
    # ------------------------------------------------------------------
    def test_arm_d_archived_source_take_hevc_hdr_48fps_and_bridge_splicer(self):
        sr = 8000
        n_frames = 22
        t_arch = "2026-11-30T05:00:01"
        t_new = "2026-11-30T05:10:00"

        arch_v, arch_a = _make_latents(n_frames, fill_v=0.11, fill_a=0.22)
        arch_wave = torch.full((2, timing.sample_at_frame(n_frames, sr)), 0.25, dtype=torch.float32)
        # Write archived take as HEVC 10-bit HDR 48fps (44 frames at 48fps for 22 timeline frames)
        arch_entry = _write_seg_32k(
            self.folder, "seg_0001", torch.rand((44, SIZE, SIZE, 3), dtype=torch.float32), arch_wave,
            created=t_arch, sr=sr, fps=48, codec="HEVC", color_space="HDR",
            index=1, box_id="a", played=n_frames, video_latent=arch_v, audio_latent=arch_a,
        )
        now = datetime.datetime(2026, 11, 30, 5, 5, 0)
        rel_arch = store.move_take(self.folder, "seg_0001", now)

        # Active seg_0001 is a DIFFERENT take (H.264 24fps, audio 0.85)
        new_v, new_a = _make_latents(n_frames, fill_v=0.88, fill_a=0.99)
        new_wave = torch.full((2, timing.sample_at_frame(n_frames, sr)), 0.85, dtype=torch.float32)
        seg_new = _write_seg_32k(
            self.folder, "seg_0001", coded(n_frames, 1, SIZE), new_wave,
            created=t_new, sr=sr, fps=24, codec="H.264", color_space="sRGB",
            index=1, box_id="a", played=n_frames, video_latent=new_v, audio_latent=new_a,
        )
        store.write_manifest(
            self.folder,
            {
                "version": 1,
                "name": "seq_save_d",
                "segments": [seg_new],
                "takes": [{"index": 1, "archived": now.isoformat(timespec="seconds"), "folder": rel_arch}],
            },
        )

        p_arch = {
            "id": "p_arch",
            "kind": "audio_patch",
            "in_frame": 4,
            "out_frame": 18,
            "audio_mode": "ai_audio_only",
            "prompt": "Soft wind chimes.",
            "bypass": False,
        }
        doc = document(
            [
                box("a", n_frames, "Left.", cut=True, exact=True, trim_out=10),
                box("a_r", n_frames, "Right.", cut=True, exact=True, trim_in=10, trim_out=n_frames,
                    source_take=t_arch, source_box="a", patches=[p_arch]),
            ],
            requires=[patches.FEATURE],
            bridges=[{"before": "a_r", "frames": 12, "prompt": "Bridge."}],
        )
        doc["render_patch"] = "p_arch"
        doc["defer_full_video"] = False

        avae = DecodingAudioVAE(sr=sr)
        with mock.patch.object(conditioning, "_core", return_value=FakeCoreNodes()):
            tl_out = timeline_node.H3C_Timeline.execute(
                clip=RecordingClip(),
                vae=FakeVideoVAE(),
                audio_vae=avae,
                name="seq_save_d",
                width=SIZE,
                height=SIZE,
                context_frames=39,
                carry_audio=True,
                timeline=json.dumps(doc),
            )
        _, _, prep_latent, seg_arch, _, _, _ = tl_out.args
        self.assertEqual(seg_arch.get("base_take"), t_arch)
        self.assertTrue(callable(seg_arch.bridge_splicer))

        sv, sa = prep_latent["samples"].tensors
        _, am = prep_latent["noise_mask"].tensors
        sampled_a = torch.where(am.expand_as(sa) > 0.5, torch.full_like(sa, -0.5), sa)
        sampled_latent = _av_latent(sv.clone(), sampled_a)

        # Spy on bridge_splicer & rebuild_full_video to confirm post-save hooks fire when defer_full_video=False
        orig_splicer = seg_arch.bridge_splicer
        splicer_calls = []

        def _spy_splicer(folder, manifest):
            splicer_calls.append(len(manifest.get("patches", [])))
            return orig_splicer(folder, manifest)

        seg_arch.bridge_splicer = _spy_splicer
        seg_arch.timeline_complete = True

        with mock.patch.object(
            av.VideoFrame, "from_ndarray", side_effect=AssertionError("archived HEVC HDR must stream-copy")
        ), mock.patch.object(
            nodes, "rebuild_full_video", return_value="Full video: mocked."
        ) as spy_rebuild:
            nodes.H3C_SaveSegment.execute(seg_arch, sampled_latent, 24.0, True, 16, images=None, audio=None)

        # bridge_splicer was called AFTER manifest["patches"] had the new patch entry!
        self.assertEqual(splicer_calls, [1])
        self.assertEqual(spy_rebuild.call_count, 1)
        self.assertIs(spy_rebuild.call_args.kwargs.get("restack"), seg_arch.restack)

        p_entry = store.load_manifest(self.folder)["patches"][0]
        self.assertEqual(p_entry["base_take"], t_arch)
        self.assertEqual(p_entry["patch_origin_frame"], 0)
        # Stream-copied archived HEVC 10-bit HDR 48fps video (NOT active H.264 24fps seg_new!)
        arch_mp4 = os.path.join(self.folder, rel_arch, arch_entry["video"]["file"])
        patch_mp4 = os.path.join(self.folder, p_entry["video"]["file"])
        p_info = _inspect_packets(patch_mp4)
        self.assertEqual(p_info["codec"], "hevc")
        self.assertEqual(p_info["codec_tag"], "hvc1")
        self.assertEqual(p_info["pix_fmt"], "yuv420p10le")
        self.assertEqual(p_info["average_rate"], 48)
        self.assertEqual(p_info["packets"], _inspect_packets(arch_mp4)["packets"])
        self.assertEqual(p_info["audio_streams"], 1)

        # Outside audio matches archived take's 0.25 (NOT active seg_new's 0.85!)
        saved_wave = store.load_waveform(self.folder, p_entry)
        s0 = timing.sample_at_frame(4, sr)
        s1 = timing.sample_at_frame(18, sr)
        xf = round(0.020 * sr)
        self.assertTrue(torch.equal(saved_wave[:, :s0], arch_wave[:, :s0]))
        self.assertTrue(torch.equal(saved_wave[:, s1:], arch_wave[:, s1:]))
        self.assertTrue(torch.allclose(saved_wave[:, s0 + xf : s1 - xf], torch.full((2, s1 - s0 - 2 * xf), -0.5), atol=1e-4))

    def test_arm_d_triggers_real_restack_and_full_video_rebuild_when_not_deferred(self):
        sr = 8000
        n_frames = 22
        t1 = "2026-11-30T06:00:01"
        v1, a1 = _make_latents(n_frames, fill_v=0.2, fill_a=0.1)
        base_wave = torch.full((2, timing.sample_at_frame(n_frames, sr)), 0.3, dtype=torch.float32)
        seg1 = _write_seg_32k(
            self.folder, "seg_0001", coded(n_frames, 0, SIZE), base_wave,
            created=t1, sr=sr, index=1, box_id="a", video_latent=v1, audio_latent=a1,
        )
        store.write_manifest(self.folder, {"version": 1, "name": "seq_save_d", "segments": [seg1], "takes": []})

        p1 = {
            "id": "pfull",
            "kind": "audio_patch",
            "in_frame": 4,
            "out_frame": 18,
            "audio_mode": "ai_audio_only",
            "prompt": "Bright bell chime.",
            "bypass": False,
        }
        doc = document([box("a", n_frames, "Clip.", cut=True, exact=True, patches=[p1])], requires=[patches.FEATURE])
        doc["render_patch"] = "pfull"
        doc["defer_full_video"] = False

        avae = DecodingAudioVAE(sr=sr)
        with mock.patch.object(conditioning, "_core", return_value=FakeCoreNodes()):
            tl_out = timeline_node.H3C_Timeline.execute(
                clip=RecordingClip(),
                vae=FakeVideoVAE(),
                audio_vae=avae,
                name="seq_save_d",
                width=SIZE,
                height=SIZE,
                context_frames=39,
                carry_audio=True,
                timeline=json.dumps(doc),
            )
        _, _, prep_latent, seg, _, _, _ = tl_out.args
        sv, sa = prep_latent["samples"].tensors
        _, am = prep_latent["noise_mask"].tensors
        sampled_a = torch.where(am.expand_as(sa) > 0.5, torch.full_like(sa, -0.45), sa)
        sampled_latent = _av_latent(sv.clone(), sampled_a)

        with mock.patch.object(
            av.VideoFrame, "from_ndarray", side_effect=AssertionError("full Arm D + stack + full_video must zero-reencode")
        ):
            nodes.H3C_SaveSegment.execute(seg, sampled_latent, 24.0, True, 16, images=None, audio=None)
            nodes.wait_full_video(self.folder, 15)

        final_manifest = store.load_manifest(self.folder)
        self.assertIsNotNone(final_manifest.get("full_video"))
        self.assertTrue(os.path.isfile(os.path.join(self.folder, final_manifest["full_video"]["file"])))
        self.assertTrue(os.path.isfile(os.path.join(self.folder, "stack@a.mp4")))
        stack_entry = stacks.saved(self.folder, "a")
        self.assertIsNotNone(stack_entry)
        sw = store.load_waveform(self.folder, stack_entry)
        s0, s1 = timing.sample_at_frame(4, sr), timing.sample_at_frame(18, sr)
        xf = round(0.020 * sr)
        self.assertTrue(torch.allclose(sw[:, :s0], torch.full((2, s0), 0.3), atol=1e-5))
        self.assertTrue(torch.allclose(sw[:, s0 + xf : s1 - xf], torch.full((2, s1 - s0 - 2 * xf), -0.45), atol=1e-4))
        self.assertTrue(torch.allclose(sw[:, s1:], torch.full((2, sw.shape[1] - s1), 0.3), atol=1e-5))

    # ------------------------------------------------------------------
    # Final Review I5: Safe temp staging before move_take, 1D mono tuple unsqueeze,
    #                  new_sr != sr resampling, and base_wave is None
    # ------------------------------------------------------------------
    def test_final_review_i5_arm_d_safe_staging_1d_tuple_resample_and_missing_base_wave(self):
        sr = SR_32K
        n_frames = 22
        total_samples = timing.sample_at_frame(n_frames, sr)
        t_base = "2026-11-30T07:00:01"
        v_base, a_base = _make_latents(n_frames, fill_v=0.2, fill_a=0.1)
        base_wave = torch.full((2, total_samples), 0.25, dtype=torch.float32)
        base_entry = _write_seg_32k(
            self.folder, "seg_0001", coded(n_frames, 0, SIZE), base_wave,
            created=t_base, sr=sr, index=1, box_id="a", video_latent=v_base, audio_latent=a_base,
        )
        store.write_manifest(self.folder, {"version": 1, "name": "seq_save_d", "segments": [base_entry], "takes": []})

        win = patches.compute_audio_tick_window(n_frames, 0, 4, 18, int(a_base.shape[-1]))
        sampled_a = a_base.clone()
        sampled_a[..., win.in_tick:win.out_tick] = 0.7
        sampled_latent = _av_latent(v_base.clone(), sampled_a)

        def _make_seg(raw_vae=None, use_raw=True):
            seq_ref = nodes.SequenceRef("seq_save_d", self.folder, 1, base_entry, None, None)
            return nodes.SegmentPlan(
                sequence=seq_ref,
                context_frames=0,
                carried_ticks=0,
                frames=n_frames,
                latent_size=tuple(v_base.shape[3:]),
                carried_video=v_base.clone(),
                carried_audio=None,
                description="Audio fix.",
                timeline={
                    "patch": "p1",
                    "box": "a",
                    "patch_kind": "audio_patch",
                    "audio_mode": "ai_audio_only",
                    "base_take": t_base,
                    "in_frame": 4,
                    "out_frame": 18,
                    "in_tick": win.in_tick,
                    "out_tick": win.out_tick,
                    "rel_in_tick": win.rel_in_tick,
                    "rel_out_tick": win.rel_out_tick,
                    "output_start_l": 0,
                    "audio_window": {
                        "in_tick": win.in_tick, "out_tick": win.out_tick,
                        "rel_in_tick": win.rel_in_tick, "rel_out_tick": win.rel_out_tick,
                        "output_start_l": 0, "output_end_l": n_frames, "run_frames": n_frames,
                        "is_full_clip": True, "context_frames": 0,
                    },
                    "skip_video_decode": True,
                    "use_raw_audio_vae": use_raw,
                    "audio_only": True,
                    "defer_full_video": True,
                    "played": n_frames,
                },
                audio_vae=raw_vae,
            )

        # 1. Save initial take, then fail stream_copy_video_with_audio on re-save:
        #    earlier patch@p1 MUST stay untouched in folder & manifest, zero temp files left!
        vae_ok = DecodingAudioVAE(sr=sr, decode_fn=lambda l: torch.full((1, total_samples, 2), 0.6))
        nodes.H3C_SaveSegment.execute(_make_seg(vae_ok, True), sampled_latent, 24.0, True, 16, images=None, audio=None)
        m_before = store.load_manifest(self.folder)
        first_created = m_before["patches"][0]["created"]
        self.assertTrue(os.path.isfile(os.path.join(self.folder, "patch@p1.mp4")))
        self.assertTrue(os.path.isfile(os.path.join(self.folder, "patch@p1.safetensors")))

        with mock.patch.object(media, "stream_copy_video_with_audio", side_effect=OSError("disk full")):
            with self.assertRaisesRegex(OSError, "disk full"):
                nodes.H3C_SaveSegment.execute(_make_seg(vae_ok, True), sampled_latent, 24.0, True, 16, images=None, audio=None)
        self.assertTrue(os.path.isfile(os.path.join(self.folder, "patch@p1.mp4")))
        self.assertTrue(os.path.isfile(os.path.join(self.folder, "patch@p1.safetensors")))
        self.assertEqual(store.load_manifest(self.folder)["patches"][0]["created"], first_created)
        self.assertEqual(takes.saved_takes(self.folder), [])
        self.assertEqual([n for n in os.listdir(self.folder) if ".h3c_audio_patch_" in n], [])

        # 2. 1D mono tuple waveform passed to save_patch -> unsqueezed to (1, L), NOT truncated to 2 samples!
        mono_1d = torch.full((total_samples,), 0.42, dtype=torch.float32)
        nodes.H3C_SaveSegment.save_patch(
            self.folder,
            store.load_manifest(self.folder),
            _make_seg(None, False),
            sampled_latent,
            None,
            (mono_1d, sr),
            24.0,
        )
        m_mono = store.load_manifest(self.folder)
        mono_saved = store.load_waveform(self.folder, m_mono["patches"][0])
        self.assertEqual(tuple(mono_saved.shape), (2, total_samples))
        s0, s1 = timing.sample_at_frame(4, sr), timing.sample_at_frame(18, sr)
        xf = round(0.020 * sr)
        self.assertTrue(torch.allclose(mono_saved[:, s0 + xf:s1 - xf], torch.full((2, s1 - s0 - 2 * xf), 0.42), atol=1e-4))

        # 3. new_sr != sr (48kHz audio_vae decoded onto 32kHz base clip) -> resamples cleanly to base sr (32kHz)
        sr_48k = 48000
        samples_48k = timing.sample_at_frame(n_frames, sr_48k)
        vae_48k = DecodingAudioVAE(sr=sr_48k, decode_fn=lambda l: torch.full((1, samples_48k, 2), -0.35))
        nodes.H3C_SaveSegment.execute(_make_seg(vae_48k, True), sampled_latent, 24.0, True, 16, images=None, audio=None)
        p_resamp = store.load_manifest(self.folder)["patches"][0]
        self.assertEqual(p_resamp["audio_sample_rate"], sr)
        w_resamp = store.load_waveform(self.folder, p_resamp)
        self.assertEqual(tuple(w_resamp.shape), (2, total_samples))
        self.assertTrue(torch.allclose(w_resamp[:, :s0], base_wave[:, :s0]))
        self.assertTrue(torch.allclose(w_resamp[:, s0 + xf:s1 - xf], torch.full((2, s1 - s0 - 2 * xf), -0.35), atol=1e-2))

        # 4. base_wave is None (silent base clip with no saved waveform) -> builds silent base buffer & splices cleanly
        t_silent = "2026-11-30T07:10:01"
        seg_silent = {
            "index": 1,
            "stem": "seg_0002",
            "frames": n_frames,
            "context_frames": 0,
            "audio_sample_rate": None,
            "created": t_silent,
            "video": {"file": "seg_0002.mp4", "frames": n_frames, "fps": 24, "width": SIZE, "height": SIZE, "color_space": "sRGB", "codec": "H.264"},
            "timeline": {"box": "a"},
        }
        media.write_segment_video(os.path.join(self.folder, "seg_0002.mp4"), coded(n_frames, 1, SIZE), 24, 16, audio=None)
        store.save_segment(self.folder, seg_silent, v_base, a_base, None)
        store.write_manifest(self.folder, {"version": 1, "name": "seq_save_d", "segments": [seg_silent], "takes": []})
        seg_for_silent = _make_seg(vae_ok, True)
        seg_for_silent.timeline["base_take"] = t_silent
        nodes.H3C_SaveSegment.execute(seg_for_silent, sampled_latent, 24.0, True, 16, images=None, audio=None)
        p_silent = store.load_manifest(self.folder)["patches"][0]
        self.assertEqual(p_silent["audio_sample_rate"], sr)
        w_silent = store.load_waveform(self.folder, p_silent)
        self.assertEqual(tuple(w_silent.shape), (2, total_samples))
        self.assertEqual(float(w_silent[:, :s0].abs().max()), 0.0)
        self.assertTrue(torch.allclose(w_silent[:, s0 + xf:s1 - xf], torch.full((2, s1 - s0 - 2 * xf), 0.6), atol=1e-4))


if __name__ == "__main__":
    unittest.main()
