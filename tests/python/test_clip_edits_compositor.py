"""Milestone 1 Task 4 tests: whole-clip compositor (stacks.py), Review Focus #2 (stale base_take),
Review Focus #3 (split/freeze/patch GC safety & checkpoint restore), lazy H3C_SaveSegment + save_patch,
two-tier Flatten (instant CPU + GPU render_flatten E2E), and trimmed ordered_parts/track_output."""

import copy
import datetime
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import av
import numpy as np
import torch

from tests.continuity_support import enable_comfy_cpu

enable_comfy_cpu()

import comfy.nested_tensor  # noqa: E402
from h3_continuity import (  # noqa: E402
    media,
    nodes,
    patches,
    project_store,
    routes,
    stacks,
    store,
    takes,
    timeline as rules,
    timeline_node,
    timing,
    track_output,
    tracks,
)

from .helpers import box, document  # noqa: E402
from .test_partial_video import coded, label  # noqa: E402

RATE = 8000
SIZE = 64
KNOWN = {
    "width": SIZE,
    "height": SIZE,
    "context_frames": 39,
    "carry_audio": True,
    "ref_image_size": "match",
}


def _make_latents(frames, fill_v=0.25, fill_a=0.1, h=4, w=4):
    tokens = timing.tokens_for_frames(frames)
    ticks = timing.ticks_for_frames(frames)
    video = torch.full((1, 24, tokens, h, w), float(fill_v), dtype=torch.float32)
    audio = torch.full((1, 32, 2, ticks), float(fill_a), dtype=torch.float32)
    return video, audio


def _av_latent(video, audio):
    return {"samples": comfy.nested_tensor.NestedTensor((video, audio))}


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
    video_latent=None,
    audio_latent=None,
    extra=None,
):
    frame_count = images.shape[0]
    total_frames = context_frames + (frame_count if played is None else max(frame_count, played))
    # Snap latent total to H3 17k+5 grid if needed for synthetic latents.
    grid_total = total_frames
    if grid_total < 5 or (grid_total - 5) % 17 != 0:
        grid_total = 5 + 17 * max(0, (grid_total - 5 + 16) // 17)
    if video_latent is None or audio_latent is None:
        v_lat, a_lat = _make_latents(grid_total, fill_v=0.2, fill_a=audio_level)
        if video_latent is None:
            video_latent = v_lat
        if audio_latent is None:
            audio_latent = a_lat
    wave_frames = grid_total
    waveform = torch.full((2, timing.sample_at_frame(wave_frames, RATE)), float(audio_level), dtype=torch.float32)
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
        "latent_width": video_latent.shape[4] * 16,
        "latent_height": video_latent.shape[3] * 16,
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
    if played is not None or grid_total > context_frames + frame_count:
        entry["played"] = frame_count if played is None else played
    if extra:
        entry.update(extra)
    media.write_segment_video(os.path.join(folder, entry["video"]["file"]), images, 24, 16)
    store.save_last_frame(folder, entry, images[-1])
    store.save_segment(folder, entry, video_latent, audio_latent, waveform)
    return entry


class FakeVideoVAE:
    def __init__(self, fill=0.77):
        self.fill = fill
        self.calls = 0

    def encode(self, pixels):
        self.calls += 1
        frames = int(pixels.shape[0])
        tokens = timing.tokens_for_frames(frames)
        h = pixels.shape[1] // 16
        w = pixels.shape[2] // 16
        return torch.full((1, 24, tokens, h, w), self.fill, dtype=torch.float32)


class FakeAudioVAE:
    audio_sample_rate = RATE

    def __init__(self, fill=0.66):
        self.fill = fill
        self.calls = 0

    def encode(self, wave_blc):
        self.calls += 1
        samples = int(wave_blc.shape[1])
        ticks = max(1, round(samples * timing.AUDIO_TICKS_PER_SECOND / self.audio_sample_rate))
        return torch.full((1, 32, 2, ticks), self.fill, dtype=torch.float32)


class ClipEditsCompositorTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="h3c-clip-edits-")
        self.seq_root = os.path.join(self.tmp, "sequences")
        self.proj_root = os.path.join(self.tmp, "projects")
        os.makedirs(self.seq_root, exist_ok=True)
        os.makedirs(self.proj_root, exist_ok=True)
        self.folder = os.path.join(self.seq_root, "seq_comp")
        os.makedirs(self.folder, exist_ok=True)
        self._patches = [
            mock.patch.object(nodes, "sequences_root", return_value=self.seq_root),
            mock.patch.object(project_store, "projects_root", return_value=self.proj_root),
            mock.patch("h3_continuity.timeline_api.service.authorize_sequence", lambda *a, **k: None),
            mock.patch.object(takes, "busy", return_value=False),
        ]
        for p in self._patches:
            p.start()

    def tearDown(self):
        nodes.wait_full_video(self.folder, 15)
        for p in reversed(self._patches):
            p.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _read_labels(self, entry):
        path = os.path.join(self.folder, entry["video"]["file"])
        found = media.read_frames(path, range(entry["video"]["frames"]))
        return [label(found[i]) for i in range(entry["video"]["frames"])]

    # ------------------------------------------------------------------
    # Test 1: Split right-half via box.source_take after left re-render / delete
    # ------------------------------------------------------------------
    def test_split_right_half_resolves_source_take_after_left_rerender_and_delete(self):
        t1_id = "2026-11-30T01:00:01"
        t2_id = "2026-11-30T01:05:00"
        t1 = _write_segment(self.folder, "seg_0001", coded(39, 0, SIZE), 0.2, created=t1_id, index=1, box_id="a")
        # Archive T1 into takes/ and replace A's active take with T2 (channel 1).
        now = datetime.datetime(2026, 11, 30, 1, 5, 0)
        rel_t1 = store.move_take(self.folder, "seg_0001", now)
        t2 = _write_segment(self.folder, "seg_0001", coded(39, 1, SIZE), 0.4, created=t2_id, index=1, box_id="a")
        manifest = {
            "version": 1,
            "name": "seq_comp",
            "segments": [t2],
            "takes": [{"index": 1, "archived": now.isoformat(timespec="seconds"), "folder": rel_t1}],
        }
        store.write_manifest(self.folder, manifest)

        tl_split = rules.parse(
            json.dumps(
                document(
                    [
                        box("a", 39, "Left.", cut=True, exact=True, trim_out=17),
                        box("b", 39, "Right.", cut=True, exact=True, trim_in=17, trim_out=39, source_take=t1_id, source_box="a"),
                    ],
                    requires=[patches.FEATURE],
                )
            )
        )
        self.assertTrue(stacks.has_clip_edits(tl_split, 0))
        self.assertTrue(stacks.has_clip_edits(tl_split, 1))

        # Count takes before substitute to verify zero disk duplication of T1.
        takes_before = len(takes.saved_takes(self.folder))
        view, notes = stacks.substitute(self.folder, tl_split, manifest, 2, 16)
        self.assertEqual(notes, [])
        self.assertEqual(len(view["segments"]), 2)
        self.assertEqual(len(takes.saved_takes(self.folder)), takes_before)
        # Left half plays T2 [0..17), right half resolves T1 from takes/ [17..39).
        self.assertEqual(self._read_labels(view["segments"][0]), [(1, f) for f in range(0, 17)])
        self.assertEqual(self._read_labels(view["segments"][1]), [(0, f) for f in range(17, 39)])

        # Delete left half A entirely; right half B alone still resolves T1 from takes/.
        tl_only_b = rules.parse(
            json.dumps(
                document(
                    [box("b", 39, "Right.", cut=True, exact=True, trim_in=17, trim_out=39, source_take=t1_id, source_box="a")],
                    requires=[patches.FEATURE],
                )
            )
        )
        manifest_no_a = {**manifest, "segments": []}
        view_b, notes_b = stacks.substitute(self.folder, tl_only_b, manifest_no_a, 1, 16)
        self.assertEqual(notes_b, [])
        self.assertEqual(len(view_b["segments"]), 1)
        self.assertEqual(view_b["segments"][0]["index"], 1)
        self.assertEqual(self._read_labels(view_b["segments"][0]), [(0, f) for f in range(17, 39)])

    # ------------------------------------------------------------------
    # Test 2: Review Focus #2 — stale base_take auto-bypass vs kind="take"
    # ------------------------------------------------------------------
    def test_review_focus_2_stale_ai_patch_auto_bypassed_while_take_comp_lane_stays_active(self):
        t1_id = "2026-11-30T02:00:01"
        t2_id = "2026-11-30T02:05:01"
        t3_id = "2026-11-30T02:03:01"
        # Archive T3 (comp lane take, channel 2) into takes/.
        _write_segment(self.folder, "seg_0001", coded(22, 2, SIZE), 0.6, created=t3_id, index=1, box_id="a")
        rel_t3 = store.move_take(self.folder, "seg_0001", datetime.datetime(2026, 11, 30, 2, 3, 1))
        # Active base take is now T2 (channel 1).
        t2 = _write_segment(self.folder, "seg_0001", coded(22, 1, SIZE), 0.3, created=t2_id, index=1, box_id="a")
        # Rendered ai_chunk patch was produced against OLD base_take T1 (channel 0).
        p_ai_entry = _write_segment(
            self.folder,
            "patch@pai",
            coded(22, 0, SIZE),
            0.8,
            created="2026-11-30T02:01:00",
            box_id="a",
            patch_id="pai",
            base_take=t1_id,
            extra={"patch_window": {"is_full_clip": True, "output_start_l": 0}},
        )
        manifest = {
            "version": 1,
            "name": "seq_comp",
            "segments": [t2],
            "patches": [p_ai_entry],
            "takes": [{"index": 1, "archived": "2026-11-30T02:03:01", "folder": rel_t3}],
        }
        store.write_manifest(self.folder, manifest)

        # Subcase A: Only stale ai_chunk (fade_in=0, fade_out=0) — single-pass fast path must NOT hide T2!
        tl_stale_only = rules.parse(
            json.dumps(
                document(
                    [
                        box(
                            "a",
                            22,
                            "Base.",
                            cut=True,
                            exact=True,
                            patches=[
                                {
                                    "id": "pai",
                                    "kind": "ai_chunk",
                                    "in_frame": 0,
                                    "out_frame": 22,
                                    "fade_in": 0,
                                    "fade_out": 0,
                                    "audio_mode": "keep_original",
                                }
                            ],
                        )
                    ],
                    requires=[patches.FEATURE],
                )
            )
        )
        view_a, _ = stacks.substitute(self.folder, tl_stale_only, manifest, 1, 16)
        self.assertEqual(self._read_labels(view_a["segments"][0]), [(1, f) for f in range(22)])

        # Subcase B: Stale ai_chunk on [0, 8) + active kind="take" comp lane on [10, 18) ->
        # stale ai_chunk skipped (frames 0..9 stay T2 channel 1), comp lane applied (frames 10..17 show T3 channel 2)!
        tl_mixed = rules.parse(
            json.dumps(
                document(
                    [
                        box(
                            "a",
                            22,
                            "Base.",
                            cut=True,
                            exact=True,
                            patches=[
                                {
                                    "id": "pai",
                                    "kind": "ai_chunk",
                                    "in_frame": 0,
                                    "out_frame": 8,
                                    "fade_in": 0,
                                    "fade_out": 0,
                                    "audio_mode": "keep_original",
                                },
                                {
                                    "id": "ptake",
                                    "kind": "take",
                                    "in_frame": 10,
                                    "out_frame": 18,
                                    "fade_in": 0,
                                    "fade_out": 0,
                                    "audio_mode": "keep_original",
                                    "source_take": t3_id,
                                },
                            ],
                        )
                    ],
                    requires=[patches.FEATURE],
                )
            )
        )
        view_b, _ = stacks.substitute(self.folder, tl_mixed, manifest, 1, 16)
        got = self._read_labels(view_b["segments"][0])
        self.assertEqual(got[:10], [(1, f) for f in range(10)])
        self.assertEqual(got[10:18], [(2, f) for f in range(10, 18)])
        self.assertEqual(got[18:], [(1, f) for f in range(18, 22)])

    # ------------------------------------------------------------------
    # Test 3: Single-pass fast path + _sound keep_original / preserve_source / regenerate
    # ------------------------------------------------------------------
    def test_single_pass_fast_path_copies_patch_video_and_preserves_base_audio_by_mode(self):
        t1_id = "2026-11-30T03:00:01"
        t1 = _write_segment(self.folder, "seg_0001", coded(22, 0, SIZE), 0.2, created=t1_id, index=1, box_id="a")
        p1 = _write_segment(
            self.folder,
            "patch@p1",
            coded(22, 2, SIZE),
            0.75,
            created="2026-11-30T03:01:00",
            box_id="a",
            patch_id="p1",
            base_take=t1_id,
            extra={"patch_window": {"is_full_clip": True, "output_start_l": 0}},
        )
        manifest = {"version": 1, "name": "seq_comp", "segments": [t1], "patches": [p1], "takes": []}
        store.write_manifest(self.folder, manifest)

        tl_keep = rules.parse(
            json.dumps(
                document(
                    [
                        box(
                            "a",
                            22,
                            "Base.",
                            cut=True,
                            exact=True,
                            patches=[
                                {
                                    "id": "p1",
                                    "kind": "ai_chunk",
                                    "in_frame": 5,
                                    "out_frame": 17,
                                    "fade_in": 0,
                                    "fade_out": 0,
                                    "audio_mode": "keep_original",
                                }
                            ],
                        )
                    ],
                    requires=[patches.FEATURE],
                )
            )
        )
        # Single-pass fast path copies packets directly from patch@p1.mp4 without re-encoding video frames.
        with mock.patch.object(av.VideoFrame, "from_ndarray", side_effect=AssertionError("fast path must not re-encode")):
            view, notes = stacks.substitute(self.folder, tl_keep, manifest, 1, 16)
        self.assertEqual(notes, [])
        stack_entry = view["segments"][0]
        self.assertEqual(self._read_labels(stack_entry), [(2, f) for f in range(22)])
        wave = store.load_waveform(self.folder, stack_entry)
        self.assertTrue(torch.allclose(wave, torch.full_like(wave, 0.2), atol=1e-4))

        # Direct _sound check: "preserve_source" normalizes to "keep_original".
        preserved = stacks._sound(
            self.folder,
            "a",
            None,
            {"a": t1},
            22,
            patch_spans=[{"patch": {"in_frame": 5, "out_frame": 17, "audio_mode": "preserve_source"}, "entry": p1}],
        )
        self.assertIsNotNone(preserved)
        self.assertTrue(torch.allclose(preserved[0], torch.full_like(preserved[0], 0.2), atol=1e-4))

        # Direct _sound check: "regenerate" splices with 20ms cosine overlap inside [s0, s1) and leaves outside untouched.
        regen = stacks._sound(
            self.folder,
            "a",
            None,
            {"a": t1},
            22,
            patch_spans=[{"patch": {"in_frame": 6, "out_frame": 16, "audio_mode": "regenerate"}, "entry": p1}],
        )
        self.assertIsNotNone(regen)
        r_wave, r_sr = regen
        s0 = timing.sample_at_frame(6, r_sr)
        s1 = timing.sample_at_frame(16, r_sr)
        xf = round(0.020 * r_sr)
        self.assertTrue(torch.allclose(r_wave[:, :s0], torch.full((2, s0), 0.2)))
        self.assertTrue(torch.allclose(r_wave[:, s1:], torch.full((2, r_wave.shape[1] - s1), 0.2)))
        self.assertTrue(torch.allclose(r_wave[:, s0 + xf : s1 - xf], torch.full((2, s1 - s0 - 2 * xf), 0.75)))
        # Smooth ramp at entry boundary (no 0.55 step jump).
        self.assertLess(float(r_wave[0, s0 - 1 : s0 + xf + 1].diff().abs().max()), 0.05)

    # ------------------------------------------------------------------
    # Test 4: YUV 4:2:0 patch fades + Freeze hold clip
    # ------------------------------------------------------------------
    def test_yuv420_fade_blending_and_freeze_frame_hold(self):
        t1_id = "2026-11-30T03:30:01"
        base_img = torch.full((22, SIZE, SIZE, 3), 0.1, dtype=torch.float32)
        patch_img = torch.full((22, SIZE, SIZE, 3), 0.9, dtype=torch.float32)
        t1 = _write_segment(self.folder, "seg_0001", base_img, 0.2, created=t1_id, index=1, box_id="a")
        p1 = _write_segment(
            self.folder,
            "patch@pfade",
            patch_img,
            0.2,
            created="2026-11-30T03:31:00",
            box_id="a",
            patch_id="pfade",
            base_take=t1_id,
            extra={"patch_window": {"is_full_clip": True, "output_start_l": 0}},
        )
        manifest = {"version": 1, "name": "seq_comp", "segments": [t1], "patches": [p1], "takes": []}
        tl_fade = rules.parse(
            json.dumps(
                document(
                    [
                        box(
                            "a",
                            22,
                            "Base.",
                            cut=True,
                            exact=True,
                            patches=[
                                {
                                    "id": "pfade",
                                    "kind": "ai_chunk",
                                    "in_frame": 4,
                                    "out_frame": 18,
                                    "fade_in": 4,
                                    "fade_out": 4,
                                    "audio_mode": "keep_original",
                                }
                            ],
                        )
                    ],
                    requires=[patches.FEATURE],
                )
            )
        )
        stack_entry = stacks.ensure_clip_stack(self.folder, tl_fade, manifest, 0, crf=16)
        self.assertIsNotNone(stack_entry)
        frames = media.read_frames(os.path.join(self.folder, stack_entry["video"]["file"]), range(22))
        luma = [float(frames[i].mean()) for i in range(22)]
        # Outside [4, 18): dark (~25). Middle [8..13]: bright (~230). Entry [4..7] rises, exit [14..17] falls.
        self.assertLess(luma[2], 35.0)
        self.assertGreater(luma[10], 215.0)
        self.assertLess(luma[20], 35.0)
        self.assertLess(luma[4], luma[7])
        self.assertGreater(luma[14], luma[17])

        # Freeze hold clip repeating coded frame 5 for 12 frames with silence.
        t_coded_id = "2026-11-30T03:40:01"
        t_coded = _write_segment(self.folder, "seg_0002", coded(22, 0, SIZE), 0.3, created=t_coded_id, index=2, box_id="src")
        manifest_f = {"version": 1, "name": "seq_comp", "segments": [t_coded], "takes": []}
        tl_freeze = rules.parse(
            json.dumps(
                document(
                    [
                        box(
                            "frz",
                            12,
                            "Hold.",
                            cut=True,
                            exact=True,
                            freeze={"source_take": t_coded_id, "source_frame": 5, "frames": 12},
                        )
                    ],
                    requires=[patches.FEATURE],
                )
            )
        )
        view_f, _ = stacks.substitute(self.folder, tl_freeze, manifest_f, 1, 16)
        self.assertEqual(self._read_labels(view_f["segments"][0]), [(0, 5)] * 12)
        f_wave = store.load_waveform(self.folder, view_f["segments"][0])
        self.assertIsNotNone(f_wave)
        self.assertEqual(float(f_wave.abs().max()), 0.0)

    # ------------------------------------------------------------------
    # Test 5: SegmentPlan.get, lazy H3C_SaveSegment.check_lazy_status, save_patch
    # ------------------------------------------------------------------
    def test_lazy_save_segment_and_save_patch_base_take_and_defer_full_video(self):
        # SegmentPlan.get checks timeline, patch_meta, and dataclass fields.
        fake_avae = object()
        seg_raw = nodes.SegmentPlan(
            None,
            0,
            0,
            22,
            (4, 4),
            None,
            None,
            timeline={"skip_video_decode": True, "use_raw_audio_vae": True, "defer_full_video": True},
            audio_vae=fake_avae,
            patch_meta={"custom": 123},
        )
        self.assertIs(seg_raw.get("skip_video_decode"), True)
        self.assertIs(seg_raw.get("use_raw_audio_vae"), True)
        self.assertIs(seg_raw.get("audio_vae"), fake_avae)
        self.assertEqual(seg_raw.get("custom"), 123)
        self.assertEqual(seg_raw.get("missing_key", "fallback"), "fallback")

        # UNSAVED contains all transient patch/flatten keys.
        for key in ("defer_full_video", "render_patch", "render_seed", "render_flatten", "flatten"):
            self.assertIn(key, nodes.UNSAVED)

        # check_lazy_status matrix (ComfyUI passes None for connected unevaluated lazy inputs, omits unconnected ones).
        self.assertEqual(
            nodes.H3C_SaveSegment.check_lazy_status(
                seg_raw, None, 24.0, True, 16, images=None, audio=None, guide_frames=None
            ),
            [],
        )
        seg_fb = nodes.SegmentPlan(
            None, 0, 0, 22, (4, 4), None, None, timeline={"skip_video_decode": True, "use_raw_audio_vae": False}
        )
        self.assertEqual(
            nodes.H3C_SaveSegment.check_lazy_status(
                seg_fb, None, 24.0, True, 16, images=None, audio=None, guide_frames=None
            ),
            ["audio"],
        )
        # Unconnected audio on Arm D fallback must NOT be requested (omitted kwarg uses _UNCONNECTED sentinel).
        self.assertEqual(
            nodes.H3C_SaveSegment.check_lazy_status(seg_fb, None, 24.0, True, 16, images=None, guide_frames=None),
            [],
        )
        seg_vis = nodes.SegmentPlan(None, 0, 0, 22, (4, 4), None, None, timeline={"patch": "p1"})
        self.assertEqual(
            set(
                nodes.H3C_SaveSegment.check_lazy_status(
                    seg_vis, None, 24.0, True, 16, images=None, audio=None, guide_frames=None
                )
            ),
            {"images", "audio", "guide_frames"},
        )
        # Standard workflow without guide_frames connected must NEVER request guide_frames!
        self.assertEqual(
            set(nodes.H3C_SaveSegment.check_lazy_status(seg_vis, None, 24.0, True, 16, images=None, audio=None)),
            {"images", "audio"},
        )
        # All optional lazy sockets unconnected -> returns [].
        self.assertEqual(nodes.H3C_SaveSegment.check_lazy_status(seg_vis, None, 24.0, True, 16), [])
        self.assertEqual(
            set(
                nodes.H3C_SaveSegment.check_lazy_status(
                    seg_vis, None, 24.0, True, 16, images=torch.zeros(1), audio=None, guide_frames=None
                )
            ),
            {"audio", "guide_frames"},
        )

        # save_patch writes patch@p1.mp4 + .safetensors + manifest["patches"] with base_take,
        # skips rebuild_full_video when defer_full_video=True, and archives prior take on re-save.
        t1_id = "2026-11-30T04:00:01"
        t1 = _write_segment(self.folder, "seg_0001", coded(22, 0, SIZE), 0.2, created=t1_id, index=1, box_id="a")
        manifest = {"version": 1, "name": "seq_comp", "segments": [t1], "takes": []}
        store.write_manifest(self.folder, manifest)

        seq_ref = nodes.SequenceRef("seq_comp", self.folder, 1, t1, None, None)
        v_lat, a_lat = _make_latents(22, fill_v=0.5, fill_a=0.3)
        lat = _av_latent(v_lat, a_lat)
        audio_in = {"waveform": torch.full((1, 2, timing.sample_at_frame(22, RATE)), 0.5), "sample_rate": RATE}
        patch_seg = nodes.SegmentPlan(
            seq_ref,
            0,
            0,
            22,
            (4, 4),
            None,
            None,
            description="Red sweater.",
            timeline={
                "patch": "p1",
                "box": "a",
                "base_take": t1_id,
                "defer_full_video": True,
                "render_patch": "p1",
                "render_seed": 42,
                "seed": 42,
                "patch_window": {"is_full_clip": True, "output_start_l": 0, "context_frames": 0},
            },
            timeline_complete=True,
        )
        with mock.patch.object(nodes, "rebuild_full_video", side_effect=AssertionError("must defer full video")):
            nodes.H3C_SaveSegment.save_patch(
                self.folder,
                store.load_manifest(self.folder),
                patch_seg,
                lat,
                coded(22, 1, SIZE),
                audio_in,
                24.0,
                crf=16,
            )

        saved_manifest = store.load_manifest(self.folder)
        self.assertEqual(len(saved_manifest.get("patches", [])), 1)
        p_entry = saved_manifest["patches"][0]
        self.assertEqual(p_entry["patch"], "p1")
        self.assertEqual(p_entry["stem"], "patch@p1")
        self.assertEqual(p_entry["base_take"], t1_id)
        self.assertNotIn("defer_full_video", p_entry["timeline"])
        self.assertNotIn("render_patch", p_entry["timeline"])
        self.assertNotIn("render_seed", p_entry["timeline"])
        self.assertTrue(os.path.isfile(os.path.join(self.folder, "patch@p1.mp4")))
        self.assertTrue(os.path.isfile(os.path.join(self.folder, "patch@p1.safetensors")))

        # Second & third rapid saves of p1 archive prior takes with strictly unique immutable created IDs.
        first_created = p_entry["created"]
        v_lat2, a_lat2 = _make_latents(22, fill_v=0.9, fill_a=0.4)
        nodes.H3C_SaveSegment.save_patch(
            self.folder,
            store.load_manifest(self.folder),
            patch_seg,
            _av_latent(v_lat2, a_lat2),
            coded(22, 2, SIZE),
            audio_in,
            24.0,
            crf=16,
        )
        second_created = store.load_manifest(self.folder)["patches"][0]["created"]
        nodes.H3C_SaveSegment.save_patch(
            self.folder,
            store.load_manifest(self.folder),
            patch_seg,
            _av_latent(v_lat2, a_lat2),
            coded(22, 0, SIZE),
            audio_in,
            24.0,
            crf=16,
        )
        third_created = store.load_manifest(self.folder)["patches"][0]["created"]
        archived = takes.saved_takes(self.folder)
        self.assertEqual(len(archived), 2)
        self.assertTrue(all(t["folder"].startswith(("takes/patch@p1_", "takes/patch@p1-2_")) for t in archived))
        self.assertTrue(all(takes._target(t["entry"]) == ("patch", "p1") for t in archived))
        self.assertEqual(len({first_created, second_created, third_created}), 3)

    # ------------------------------------------------------------------
    # Test 6: Review Focus #3 — GC safety + checkpoint patch restore
    # ------------------------------------------------------------------
    def test_review_focus_3_gc_protection_and_checkpoint_patch_restore(self):
        t_split = "2026-11-30T05:00:01"
        t_freeze = "2026-11-30T05:00:02"
        t_comp = "2026-11-30T05:00:03"
        t_unprot = "2026-11-30T05:00:04"
        t_active = "2026-11-30T05:00:05"
        t_patch_v1 = "2026-11-30T05:01:01"
        t_patch_v2 = "2026-11-30T05:02:01"

        # Archive t_split, t_freeze, t_comp, t_unprot into takes/.
        rels = {}
        for idx, (cid, ch) in enumerate([(t_split, 0), (t_freeze, 1), (t_comp, 2), (t_unprot, 0)], 1):
            _write_segment(self.folder, "seg_0001", coded(22, ch, SIZE), 0.2, created=cid, index=1, box_id="a")
            rels[cid] = store.move_take(self.folder, "seg_0001", datetime.datetime(2026, 11, 30, 5, 0, idx))

        # Active segment t_active + active patch p1 (v1).
        active_seg = _write_segment(self.folder, "seg_0001", coded(22, 1, SIZE), 0.2, created=t_active, index=1, box_id="a")
        patch_v1 = _write_segment(
            self.folder,
            "patch@p1",
            coded(22, 2, SIZE),
            0.5,
            created=t_patch_v1,
            box_id="a",
            patch_id="p1",
            base_take=t_active,
        )
        manifest = {
            "version": 1,
            "name": "seq_comp",
            "segments": [active_seg],
            "patches": [patch_v1],
            "takes": [{"index": 1, "archived": "2026-11-30T05:00:01", "folder": rel} for rel in rels.values()],
        }
        store.write_manifest(self.folder, manifest)

        # Save checkpoint C1 whose timeline references patch.source_take=t_comp and snapshots active patch p1 (t_patch_v1).
        tl_c1 = document(
            [
                box(
                    "a",
                    22,
                    "A.",
                    cut=True,
                    exact=True,
                    patches=[
                        {"id": "p1", "kind": "ai_chunk", "in_frame": 0, "out_frame": 10},
                        {"id": "pcomp", "kind": "take", "in_frame": 12, "out_frame": 20, "source_take": t_comp},
                    ],
                )
            ],
            requires=[patches.FEATURE],
        )
        project_store.save_current("proj-gc", title="GC Test", sequence="seq_comp", timeline=tl_c1)
        c1 = project_store.save_checkpoint("proj-gc", "With Patch v1", timeline=tl_c1, sequence="seq_comp")
        self.assertEqual(c1["active_takes"]["patch:p1"], t_patch_v1)

        # Update current.json to reference box.source_take=t_split and box.freeze.source_take=t_freeze
        # (no longer referencing t_comp in current.json, only in checkpoint C1).
        tl_cur = document(
            [
                box("a", 22, "A.", cut=True, exact=True, trim_out=10),
                box("b_split", 22, "Split.", cut=True, exact=True, trim_in=10, trim_out=22, source_take=t_split, source_box="a"),
                box("c_frz", 12, "Frz.", cut=True, exact=True, freeze={"source_take": t_freeze, "source_frame": 3, "frames": 12}),
            ],
            requires=[patches.FEATURE],
        )
        project_store.save_current("proj-gc", title="GC Test", sequence="seq_comp", timeline=tl_cur)

        # Verify referenced_takes includes all four protected IDs (and NOT t_unprot).
        ref = project_store.referenced_takes("seq_comp")
        self.assertTrue({t_split, t_freeze, t_comp, t_patch_v1}.issubset(ref))
        self.assertNotIn(t_unprot, ref)

        # takes.delete(scope="other", box="a", apply=True) deletes ONLY t_unprot and protects the 3 referenced takes.
        res = takes.delete(
            {
                "name": "seq_comp",
                "timeline": json.dumps(tl_cur),
                "settings": KNOWN,
                "scope": "other",
                "box": "a",
                "apply": True,
            }
        )
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["count"], 1)
        self.assertGreaterEqual(res["protected_by_checkpoints"], 3)
        self.assertTrue(os.path.isdir(os.path.join(self.folder, rels[t_split])))
        self.assertTrue(os.path.isdir(os.path.join(self.folder, rels[t_freeze])))
        self.assertTrue(os.path.isdir(os.path.join(self.folder, rels[t_comp])))
        self.assertFalse(os.path.isdir(os.path.join(self.folder, rels[t_unprot])))

        # Re-render patch p1 -> t_patch_v2 (archiving t_patch_v1), then restore C1 cleanly with zero stem collision.
        v1_bytes = Path(self.folder, "patch@p1.mp4").read_bytes()
        now_p2 = datetime.datetime(2026, 11, 30, 5, 2, 1)
        rel_p1 = store.move_take(self.folder, "patch@p1", now_p2)
        patch_v2 = _write_segment(
            self.folder,
            "patch@p1",
            coded(22, 0, SIZE),
            0.9,
            created=t_patch_v2,
            box_id="a",
            patch_id="p1",
            base_take=t_active,
        )
        m = store.load_manifest(self.folder)
        m["patches"] = [patch_v2]
        m.setdefault("takes", []).append({"patch": "p1", "archived": now_p2.isoformat(timespec="seconds"), "folder": rel_p1})
        store.write_manifest(self.folder, m)

        restored = project_store.restore_checkpoint("proj-gc", c1["id"])
        self.assertEqual(restored["safety_checkpoint"]["name"], "Before restore")
        m_after = store.load_manifest(self.folder)
        self.assertEqual(len(m_after.get("patches", [])), 1)
        self.assertEqual(m_after["patches"][0]["created"], t_patch_v1)
        self.assertEqual(Path(self.folder, "patch@p1.mp4").read_bytes(), v1_bytes)

    # ------------------------------------------------------------------
    # Test 7: Two-Tier Flatten (Instant CPU + GPU eligibility & E2E render_flatten)
    # ------------------------------------------------------------------
    def test_two_tier_flatten_instant_cpu_and_gpu_e2e(self):
        from h3_continuity import flatten

        t1_id = "2026-11-30T06:00:01"
        v_base, a_base = _make_latents(22, fill_v=0.15, fill_a=0.25)
        v_patch, a_patch = _make_latents(22, fill_v=0.85, fill_a=0.75)
        t1 = _write_segment(
            self.folder,
            "seg_0001",
            coded(22, 0, SIZE),
            0.2,
            created=t1_id,
            index=1,
            box_id="a",
            video_latent=v_base,
            audio_latent=a_base,
        )
        p1 = _write_segment(
            self.folder,
            "patch@p1",
            coded(22, 2, SIZE),
            0.7,
            created="2026-11-30T06:01:00",
            box_id="a",
            patch_id="p1",
            base_take=t1_id,
            video_latent=v_patch,
            audio_latent=a_patch,
            extra={"patch_window": {"is_full_clip": True, "output_start_l": 0}},
        )
        manifest = {"version": 1, "name": "seq_comp", "segments": [t1], "patches": [p1], "takes": []}
        store.write_manifest(self.folder, manifest)

        # Tier 1: On-grid unfaded full-clip ai_chunk -> flatten_instant_cpu stitches real latents and clears patches[].
        tl_inst = rules.parse(
            json.dumps(
                document(
                    [
                        box(
                            "a",
                            22,
                            "Base.",
                            cut=True,
                            exact=True,
                            patches=[
                                {
                                    "id": "p1",
                                    "kind": "ai_chunk",
                                    "in_frame": 0,
                                    "out_frame": 22,
                                    "fade_in": 0,
                                    "fade_out": 0,
                                    "audio_mode": "keep_original",
                                }
                            ],
                        )
                    ],
                    requires=[patches.FEATURE],
                )
            )
        )
        res = flatten.flatten_instant_cpu(self.folder, tl_inst, manifest, 0)
        self.assertTrue(res["ok"])
        self.assertEqual(res["mode"], "instant")
        self.assertEqual(tl_inst.patches[0], [])
        m_after = store.load_manifest(self.folder)
        self.assertEqual(len(m_after["segments"]), 1)
        flat_entry = m_after["segments"][0]
        self.assertNotEqual(flat_entry["created"], t1_id)
        flat_v, flat_a = store.load_segment_latents(self.folder, flat_entry)
        self.assertTrue(torch.allclose(flat_v, v_patch))
        # audio_mode="keep_original" keeps base audio latents!
        self.assertTrue(torch.allclose(flat_a, a_base))
        self.assertEqual(self._read_labels(flat_entry), [(2, f) for f in range(22)])

        # Tier 2: Comp with fade_out > 0 -> GPU eligibility + GPU render_flatten E2E through H3C_Timeline & H3C_SaveSegment.
        flat_created = flat_entry["created"]
        p2 = _write_segment(
            self.folder,
            "patch@p2",
            coded(22, 1, SIZE),
            0.5,
            created="2026-11-30T06:05:00",
            box_id="a",
            patch_id="p2",
            base_take=flat_created,
            extra={"patch_window": {"is_full_clip": True, "output_start_l": 0}},
        )
        m_after["patches"] = [p2]
        store.write_manifest(self.folder, m_after)

        tl_gpu_doc = document(
            [
                box(
                    "a",
                    22,
                    "Base.",
                    cut=True,
                    exact=True,
                    patches=[
                        {
                            "id": "p2",
                            "kind": "ai_chunk",
                            "in_frame": 4,
                            "out_frame": 18,
                            "fade_in": 0,
                            "fade_out": 4,
                            "audio_mode": "regenerate",
                        }
                    ],
                )
            ],
            requires=[patches.FEATURE],
        )
        tl_gpu = rules.parse(json.dumps(tl_gpu_doc))
        elig = patches.check_flatten_eligibility(tl_gpu, 0, self.folder, m_after)
        self.assertEqual(elig.mode, "gpu")
        self.assertTrue(elig.needs_audio_vae)

        route_res = flatten.request({"name": "seq_comp", "box": "a", "timeline": json.dumps(tl_gpu_doc)})
        self.assertTrue(route_res["ok"], route_res)
        self.assertEqual(route_res["mode"], "gpu")
        self.assertEqual(route_res["plan"]["render_flatten"], "a")
        self.assertEqual(routes.FLATTEN_ROUTE, "/h3c/timeline/flatten")

        # Execute GPU flatten E2E: H3C_Timeline -> H3C_SaveSegment (0 DiT steps, lazy short-circuit, clean layout/settings/restack).
        fake_vae = FakeVideoVAE(fill=0.77)
        fake_avae = FakeAudioVAE(fill=0.66)
        tl_gpu_with_split = document(
            [
                box(
                    "a",
                    22,
                    "Base.",
                    cut=True,
                    exact=True,
                    patches=[
                        {
                            "id": "p2",
                            "kind": "ai_chunk",
                            "in_frame": 4,
                            "out_frame": 18,
                            "fade_in": 0,
                            "fade_out": 4,
                            "audio_mode": "regenerate",
                        }
                    ],
                ),
                box("b_split", 22, "Right.", cut=True, exact=True, trim_in=10, trim_out=22, source_take=t1_id, source_box="a"),
            ],
            requires=[patches.FEATURE],
        )
        tl_exec = json.dumps({**tl_gpu_with_split, "render_flatten": "a"})
        # H3C_Timeline.check_lazy_status short-circuits to [] when render_flatten is set.
        self.assertEqual(
            timeline_node.H3C_Timeline.check_lazy_status(
                timeline=tl_exec,
                images={"image1": (None, "images.image1")},
                audios={"audio1": (None, "audios.audio1")},
            ),
            [],
        )
        out = timeline_node.H3C_Timeline.execute(
            clip=None,
            vae=fake_vae,
            audio_vae=fake_avae,
            name="seq_comp",
            width=SIZE,
            height=SIZE,
            negative=[["wired_neg", {}]],
            timeline=tl_exec,
        )
        # Positive and negative must be empty [] (0 DiT steps) even when `negative` is wired!
        self.assertEqual(out.args[0], [])
        self.assertEqual(out.args[1], [])
        latent_out, seg_out = out.args[2], out.args[3]
        self.assertEqual(fake_vae.calls, 1)
        self.assertEqual(fake_avae.calls, 1)
        vm, am = latent_out["noise_mask"].tensors
        self.assertEqual(float(vm.abs().max()), 0.0)
        self.assertEqual(float(am.abs().max()), 0.0)
        self.assertEqual(
            nodes.H3C_SaveSegment.check_lazy_status(
                seg_out, latent_out, 24.0, True, 16, images=None, audio=None, guide_frames=None
            ),
            [],
        )
        # segment.restack must be populated for other edited clip b_split and cleared for flattened clip a.
        self.assertIsNotNone(seg_out.restack)

        # Missing audio_vae when needs_audio_vae=True raises clear ValueError.
        with self.assertRaises(ValueError):
            timeline_node.H3C_Timeline.execute(
                clip=None, vae=fake_vae, audio_vae=None, name="seq_comp", width=SIZE, height=SIZE, timeline=tl_exec
            )

        save_out = nodes.H3C_SaveSegment.execute(seg_out, latent_out, 24.0, True, 16)
        nodes.wait_full_video(self.folder, 15)
        self.assertIn("Flattened", save_out.args[0])
        m_gpu = store.load_manifest(self.folder)
        gpu_entry = m_gpu["segments"][0]
        gpu_v, gpu_a = store.load_segment_latents(self.folder, gpu_entry)
        self.assertTrue(torch.allclose(gpu_v, torch.full_like(gpu_v, 0.77)))
        self.assertTrue(torch.allclose(gpu_a, torch.full_like(gpu_a, 0.66)))
        self.assertTrue(os.path.isfile(os.path.join(self.folder, gpu_entry["video"]["file"])))
        # Post-GPU-flatten metadata: no leaked "flatten" key, layout & settings match box_problem() cleanly ("done").
        self.assertNotIn("flatten", gpu_entry["timeline"])
        self.assertIn("layout", gpu_entry["timeline"])
        self.assertIn("settings", gpu_entry["timeline"])
        tl_after = rules.parse(
            json.dumps(
                document(
                    [
                        box("a", 22, "Base.", cut=True, exact=True),
                        box("b_split", 22, "Right.", cut=True, exact=True, trim_in=10, trim_out=22, source_take=t1_id, source_box="a"),
                    ],
                    requires=[patches.FEATURE],
                )
            )
        )
        problem = timeline_node.box_problem(
            tl_after, 0, gpu_entry, self.folder, {1: gpu_entry}, KNOWN, 39, lambda i, e: True
        )
        self.assertIsNone(problem)
        # Restacking the post-flatten manifest keeps `a` as native flattened segment (not re-stacked) and synthesizes `b_split`.
        restacked = seg_out.restack(self.folder, m_gpu, 16)
        self.assertEqual(len(restacked["segments"]), 2)
        self.assertNotIn("stack", restacked["segments"][0])
        self.assertEqual(restacked["segments"][1]["stack"], "b_split")

    # ------------------------------------------------------------------
    # Test 8: Trimmed ordered_parts / audio_parts and track_output (no double trim)
    # ------------------------------------------------------------------
    def test_trimmed_ordered_parts_audio_parts_and_track_output(self):
        t1_id = "2026-11-30T07:00:01"
        t1 = _write_segment(self.folder, "seg_0001", coded(39, 0, SIZE), 0.3, created=t1_id, index=1, box_id="a")
        manifest = {"version": 1, "name": "seq_comp", "segments": [t1], "takes": []}
        tl_seq = rules.parse(
            json.dumps(document([box("a", 39, "Trim.", cut=True, exact=True, trim_in=10, trim_out=30)], requires=[patches.FEATURE]))
        )

        # Raw manifest + timeline -> ordered_parts slices [10, 30) (count=20, first=10).
        raw_parts = nodes.ordered_parts(manifest, timeline=tl_seq)
        self.assertEqual(len(raw_parts), 1)
        self.assertEqual((raw_parts[0][1], raw_parts[0][2]), (10, 20))
        raw_audio = nodes.audio_parts(manifest, raw_parts)
        self.assertEqual(raw_audio[0]["coverage"], [{"box": "a", "first": 10, "frames": 20}])

        # Stacked manifest -> ordered_parts does NOT double-trim (first=0, count=20), audio_parts keeps base first=10.
        view, _ = stacks.substitute(self.folder, tl_seq, manifest, 1, 16)
        stacked_parts = nodes.ordered_parts(view, timeline=tl_seq)
        self.assertEqual((stacked_parts[0][1], stacked_parts[0][2]), (0, 20))
        stacked_audio = nodes.audio_parts(view, stacked_parts)
        self.assertEqual(stacked_audio[0]["coverage"], [{"box": "a", "first": 10, "frames": 20}])

        # Tracks mode: edit_list uses trim_in + frame - start on raw manifest; build outputs exact visible frames.
        tl_tracks = rules.parse(
            json.dumps(
                {
                    "version": 1,
                    "requires": [tracks.FEATURE, patches.FEATURE],
                    "tracks": [{"id": "v1", "type": "video", "name": "Video 1"}],
                    "boxes": [
                        {
                            "id": "a",
                            "track": "v1",
                            "start": 5,
                            "frames": 39,
                            "exact": True,
                            "cut": True,
                            "prompt": "Trimmed track.",
                            "trim_in": 10,
                            "trim_out": 30,
                        }
                    ],
                }
            )
        )
        spans = track_output.edit_list(tl_tracks, {"segments": []})
        clip_span = next(s for s in spans if s["sources"])
        self.assertEqual(clip_span["sources"][0]["first"], 10)
        self.assertEqual(clip_span["outputEnd"] - clip_span["outputStart"], 20)

        rec, note = track_output.build(self.folder, "seq_comp", tl_tracks, manifest, 16, "full")
        self.assertTrue(rec, note)
        self.assertEqual(rec["frames"], 25)  # 5 black lead + 20 visible frames
        out_frames = media.read_frames(os.path.join(self.folder, rec["file"]), range(25))
        self.assertEqual([label(out_frames[5 + i]) for i in range(20)], [(0, 10 + i) for i in range(20)])

    # ------------------------------------------------------------------
    # Test 9: Windowed patch save via patches.compute_window (17q+5), compositing & instant CPU flatten
    # ------------------------------------------------------------------
    def test_windowed_patch_save_compositing_and_instant_cpu_flatten(self):
        from dataclasses import asdict
        from h3_continuity import flatten

        t1_id = "2026-11-30T08:00:01"
        v_base, a_base = _make_latents(90, fill_v=0.1, fill_a=0.2)
        t1 = _write_segment(
            self.folder,
            "seg_0001",
            coded(90, 0, SIZE),
            0.2,
            created=t1_id,
            index=1,
            box_id="a",
            video_latent=v_base,
            audio_latent=a_base,
        )
        manifest = {"version": 1, "name": "seq_comp", "segments": [t1], "takes": []}
        store.write_manifest(self.folder, manifest)

        # Compute real windowed PatchWindow via patches.compute_window: edit_start_l = 39 (17*2+5 -> token 12),
        # prefix_start_l = 17 (token 5), edit_end_l = 51 (17*3 -> token 15), suffix_end_l = 73 (56f window).
        win = patches.compute_window(90, 0, 45, 51, "keep_ending", max_frames=60, carry_budget=22)
        self.assertFalse(win.is_full_clip)
        self.assertEqual((win.output_start_l, win.edit_start_l, win.edit_end_l, win.output_end_l), (17, 39, 51, 73))
        win_frames = win.output_end_l - win.output_start_l
        win_v, win_a = _make_latents(win_frames, fill_v=0.9, fill_a=0.8)
        seq_ref = nodes.SequenceRef("seq_comp", self.folder, 1, t1, None, None)
        seg = nodes.SegmentPlan(
            seq_ref,
            0,
            0,
            win_frames,
            (4, 4),
            None,
            None,
            timeline={
                "patch": "pwin",
                "box": "a",
                "base_take": t1_id,
                "defer_full_video": True,
                "patch_window": asdict(win),
            },
        )
        audio_in = {"waveform": torch.full((1, 2, timing.sample_at_frame(win_frames, RATE)), 0.8), "sample_rate": RATE}
        nodes.H3C_SaveSegment.save_patch(
            self.folder,
            store.load_manifest(self.folder),
            seg,
            _av_latent(win_v, win_a),
            coded(win_frames, 2, SIZE, start=win.output_start_l),
            audio_in,
            24.0,
            crf=16,
        )
        m = store.load_manifest(self.folder)
        self.assertEqual(m["patches"][0]["patch_origin_frame"], 17)
        self.assertTrue(m["patches"][0].get("latent_is_full_clip"))

        # Verify save_patch spliced EXACTLY tokens [12:15) (frames 39..51) and left prefix tokens [10:12) untouched!
        saved_pv, _ = store.load_segment_latents(self.folder, m["patches"][0])
        self.assertTrue(torch.allclose(saved_pv[:, :, :12], torch.full((1, 24, 12, 4, 4), 0.1)))
        self.assertTrue(torch.allclose(saved_pv[:, :, 12:15], torch.full((1, 24, 3, 4, 4), 0.9)))
        self.assertTrue(torch.allclose(saved_pv[:, :, 15:], torch.full((1, 24, saved_pv.shape[2] - 15, 4, 4), 0.1)))

        # Verify compositor aligns patch_origin_frame=17 and instant CPU flatten stitches on-grid [34..51).
        tl = rules.parse(
            json.dumps(
                document(
                    [
                        box(
                            "a",
                            90,
                            "Long.",
                            cut=True,
                            exact=True,
                            patches=[
                                {
                                    "id": "pwin",
                                    "kind": "ai_chunk",
                                    "in_frame": 34,
                                    "out_frame": 51,
                                    "fade_in": 0,
                                    "fade_out": 0,
                                    "audio_mode": "keep_original",
                                }
                            ],
                        )
                    ],
                    requires=[patches.FEATURE],
                )
            )
        )
        view, _ = stacks.substitute(self.folder, tl, m, 1, 16)
        got = self._read_labels(view["segments"][0])
        self.assertEqual(got[:34], [(0, f) for f in range(34)])
        self.assertEqual(got[34:51], [(2, f) for f in range(34, 51)])
        self.assertEqual(got[51:], [(0, f) for f in range(51, 90)])

        res = flatten.flatten_instant_cpu(self.folder, tl, m, 0)
        self.assertEqual(res["mode"], "instant")
        flat_v, _ = store.load_segment_latents(self.folder, store.load_manifest(self.folder)["segments"][0])
        self.assertTrue(torch.allclose(flat_v[:, :, :12], torch.full((1, 24, 12, 4, 4), 0.1)))
        self.assertTrue(torch.allclose(flat_v[:, :, 12:15], torch.full((1, 24, 3, 4, 4), 0.9)))
        self.assertTrue(torch.allclose(flat_v[:, :, 15:], torch.full((1, 24, flat_v.shape[2] - 15, 4, 4), 0.1)))

    # ------------------------------------------------------------------
    # Test 11: Critical #2 — flatten on bypassed/unedited clip (ensure_clip_stack returns base_entry)
    # ------------------------------------------------------------------
    def test_flatten_unedited_or_bypassed_clip_stages_before_archive(self):
        from h3_continuity import flatten

        t1_id = "2026-11-30T10:00:01"
        t1 = _write_segment(self.folder, "seg_0001", coded(22, 0, SIZE), 0.35, created=t1_id, index=1, box_id="a")
        manifest = {"version": 1, "name": "seq_comp", "segments": [t1], "takes": []}
        store.write_manifest(self.folder, manifest)

        tl_bypassed = rules.parse(
            json.dumps(
                document(
                    [
                        box(
                            "a",
                            22,
                            "Bypassed only.",
                            cut=True,
                            exact=True,
                            patches=[{"id": "pbyp", "kind": "ai_chunk", "in_frame": 0, "out_frame": 10, "bypass": True}],
                        )
                    ],
                    requires=[patches.FEATURE],
                )
            )
        )
        # ensure_clip_stack returns base_entry (seg_0001) directly; flatten_instant_cpu must stage before archiving!
        self.assertIs(stacks.ensure_clip_stack(self.folder, tl_bypassed, manifest, 0), t1)
        res = flatten.flatten_instant_cpu(self.folder, tl_bypassed, manifest, 0)
        self.assertTrue(res["ok"])
        self.assertEqual(tl_bypassed.patches[0], [])
        m_after = store.load_manifest(self.folder)
        self.assertEqual(len(m_after["segments"]), 1)
        self.assertEqual(self._read_labels(m_after["segments"][0]), [(0, f) for f in range(22)])
        self.assertEqual(len(takes.saved_takes(self.folder)), 1)

        # Also verify save_flatten works when stack_stem is a continuing native base_entry (slicing context audio cleanly).
        t_cont_id = "2026-11-30T10:05:01"
        # Continuing clip: 5f context + 17f played = 22f total; audio has 0.1 in context [0..5), 0.6 in played [5..22).
        v_lat, a_lat = _make_latents(22, fill_v=0.4, fill_a=0.5)
        ctx_s = timing.sample_at_frame(5, RATE)
        play_s = timing.sample_at_frame(17, RATE)
        cont_wave = torch.cat([torch.full((2, ctx_s), 0.1), torch.full((2, play_s), 0.6)], dim=1)
        t_cont = _write_segment(
            self.folder, "seg_0002", coded(17, 1, SIZE), 0.6, created=t_cont_id, index=1, box_id="a", context_frames=5,
            video_latent=v_lat, audio_latent=a_lat,
        )
        store.save_segment(self.folder, t_cont, v_lat, a_lat, cont_wave)
        store.write_manifest(self.folder, {"version": 1, "name": "seq_comp", "segments": [t_cont], "takes": []})
        seq_ref = nodes.SequenceRef("seq_comp", self.folder, 1, None, None, None)
        seg_flat = nodes.SegmentPlan(
            seq_ref,
            0,
            a_lat.shape[-1],
            22,
            (4, 4),
            v_lat,
            a_lat,
            timeline={
                "flatten": "a",
                "box": "a",
                "played": 17,
                "stack_stem": "seg_0002",
                "stack_video": copy.deepcopy(t_cont["video"]),
                "skip_video_decode": True,
                "use_raw_audio_vae": True,
            },
        )
        nodes.H3C_SaveSegment.execute(seg_flat, _av_latent(v_lat, a_lat), 24.0, True, 16)
        m_cont = store.load_manifest(self.folder)
        saved_w = store.load_waveform(self.folder, m_cont["segments"][0])
        self.assertEqual(saved_w.shape[1], play_s)
        self.assertTrue(torch.allclose(saved_w, torch.full_like(saved_w, 0.6)))

    # ------------------------------------------------------------------
    # Test 12: Important #6, #7, #9 + Minor #11 regression coverage
    # ------------------------------------------------------------------
    def test_review_important_fixes_audio_stamp_patch_fit_packet_cap_and_clock(self):
        t1_id = "2026-11-30T11:00:01"
        t1 = _write_segment(self.folder, "seg_0001", coded(22, 0, SIZE), 0.2, created=t1_id, index=1, box_id="a")
        # Important #6: audio-only patch entry with video=None still invalidates stacks.sources() on re-render.
        v_lat, a_lat = _make_latents(22)
        audio_patch_v1 = {
            "patch": "paud",
            "box": "a",
            "stem": "patch@paud",
            "frames": 22,
            "context_frames": 0,
            "base_take": t1_id,
            "video": None,
            "audio_sample_rate": RATE,
            "created": "2026-11-30T11:01:01",
            "timeline": {"patch": "paud", "box": "a"},
        }
        store.save_segment(self.folder, audio_patch_v1, v_lat, a_lat, torch.full((2, timing.sample_at_frame(22, RATE)), 0.4))
        tl_aud = rules.parse(
            json.dumps(
                document(
                    [
                        box(
                            "a",
                            22,
                            "Aud.",
                            cut=True,
                            exact=True,
                            patches=[{"id": "paud", "kind": "audio_patch", "in_frame": 0, "out_frame": 22, "audio_mode": "ai_audio_only"}],
                        )
                    ],
                    requires=[patches.FEATURE],
                )
            )
        )
        m_aud1 = {"version": 1, "name": "seq_comp", "segments": [t1], "patches": [audio_patch_v1], "takes": []}
        sig1 = stacks.sources(self.folder, tl_aud, 0, t1, manifest=m_aud1)
        audio_patch_v2 = {**audio_patch_v1, "created": "2026-11-30T11:02:01"}
        store.save_segment(self.folder, audio_patch_v2, v_lat, a_lat, torch.full((2, timing.sample_at_frame(22, RATE)), 0.8))
        m_aud2 = {"version": 1, "name": "seq_comp", "segments": [t1], "patches": [audio_patch_v2], "takes": []}
        sig2 = stacks.sources(self.folder, tl_aud, 0, t1, manifest=m_aud2)
        self.assertIsNotNone(sig1)
        self.assertIsNotNone(sig2)
        self.assertNotEqual(sig1, sig2)

        # Important #7: takes.patch_fit resolves split right-half box.source_take (never falsely marks patch unusable).
        p_split = _write_segment(
            self.folder, "patch@psplit", coded(22, 2, SIZE), 0.5, created="2026-11-30T11:03:01",
            box_id="b_right", patch_id="psplit", base_take=t1_id,
        )
        rel_ps = store.move_take(self.folder, "patch@psplit", datetime.datetime(2026, 11, 30, 11, 3, 2))
        store.write_manifest(
            self.folder,
            {
                "version": 1,
                "name": "seq_comp",
                "segments": [t1],
                "takes": [{"patch": "psplit", "archived": "2026-11-30T11:03:02", "folder": rel_ps}],
            },
        )
        tl_split_patch = document(
            [
                box("a", 22, "L.", cut=True, exact=True, trim_out=10),
                box(
                    "b_right",
                    22,
                    "R.",
                    cut=True,
                    exact=True,
                    trim_in=10,
                    trim_out=22,
                    source_take=t1_id,
                    source_box="a",
                    patches=[{"id": "psplit", "kind": "ai_chunk", "in_frame": 10, "out_frame": 22}],
                ),
            ],
            requires=[patches.FEATURE],
        )
        seq_obj = takes._Sequence({"name": "seq_comp", "timeline": json.dumps(tl_split_patch), "settings": KNOWN})
        p_take = next(t for t in seq_obj.saved if takes._target(t["entry"]) == ("patch", "psplit"))
        self.assertEqual(seq_obj.why(p_take), "")

        # Important #9a: single-pass fast path caps packet copy at exact visible frame count when patch mp4 is longer.
        p_long = _write_segment(
            self.folder,
            "patch@plong",
            coded(30, 2, SIZE),  # 30f patch mp4 for a 22f exact clip
            0.5,
            created="2026-11-30T11:04:01",
            box_id="a",
            patch_id="plong",
            base_take=t1_id,
            extra={"patch_window": {"is_full_clip": True, "output_start_l": 0}},
        )
        tl_cap = rules.parse(
            json.dumps(
                document(
                    [
                        box(
                            "a",
                            22,
                            "Exact.",
                            cut=True,
                            exact=True,
                            patches=[{"id": "plong", "kind": "ai_chunk", "in_frame": 0, "out_frame": 22, "fade_in": 0, "fade_out": 0}],
                        )
                    ],
                    requires=[patches.FEATURE],
                )
            )
        )
        m_cap = {"version": 1, "name": "seq_comp", "segments": [t1], "patches": [p_long], "takes": []}
        capped_stack = stacks.ensure_clip_stack(self.folder, tl_cap, m_cap, 0)
        self.assertEqual(capped_stack["video"]["frames"], 22)

        # Important #9b: missing video on pinned source_take does not crash substitute when positional segment exists.
        broken_entry = {**t1, "created": "2026-11-30T11:09:99", "video": {"file": "missing.mp4", "frames": 22, "fps": 24}}
        tl_broken = rules.parse(
            json.dumps(
                document(
                    [box("a", 22, "Broken.", cut=True, exact=True, source_take="2026-11-30T11:09:99")],
                    requires=[patches.FEATURE],
                )
            )
        )
        m_broken = {"version": 1, "name": "seq_comp", "segments": [t1, {**broken_entry, "index": 2, "timeline": {"box": "other"}}], "takes": []}
        view_broken, _ = stacks.substitute(self.folder, tl_broken, m_broken, 1, 16)
        self.assertEqual(view_broken["segments"][0]["stem"], t1["stem"])

        # Minor #11: video_clock on raw trimmed ordered_parts starts at timeline frame 0 (not +trim_in).
        tl_trim = rules.parse(
            json.dumps(document([box("a", 22, "T.", cut=True, exact=True, trim_in=6, trim_out=18)], requires=[patches.FEATURE]))
        )
        raw_ord = nodes.ordered_parts({"segments": [t1]}, timeline=tl_trim)
        self.assertEqual(timeline_node.video_clock(tl_trim, raw_ord), [[0, 12, 0, 1]])

    # ------------------------------------------------------------------
    # Test 10: 48fps patch alignment + _status full_video on split clips
    # ------------------------------------------------------------------
    def test_48fps_patch_compositing_and_status_full_video_for_split_clip(self):
        t1_id = "2026-11-30T09:00:01"
        t2_id = "2026-11-30T09:01:01"
        # 22 timeline frames @ 48fps = 44 video frames.
        base_48 = coded(44, 0, SIZE)
        take_48 = coded(44, 2, SIZE)
        e_take = {
            "index": 1,
            "stem": "seg_0001",
            "frames": 22,
            "context_frames": 0,
            "audio_sample_rate": RATE,
            "created": t2_id,
            "video": {"file": "seg_0001.mp4", "frames": 44, "fps": 48, "width": SIZE, "height": SIZE},
            "timeline": {"box": "a"},
        }
        media.write_segment_video(os.path.join(self.folder, "seg_0001.mp4"), take_48, 48, 16)
        v_lat, a_lat = _make_latents(22)
        store.save_segment(self.folder, e_take, v_lat, a_lat, torch.full((2, timing.sample_at_frame(22, RATE)), 0.2))
        rel_t2 = store.move_take(self.folder, "seg_0001", datetime.datetime(2026, 11, 30, 9, 1, 1))

        e_base = {
            "index": 1,
            "stem": "seg_0001",
            "frames": 22,
            "context_frames": 0,
            "audio_sample_rate": RATE,
            "created": t1_id,
            "video": {"file": "seg_0001.mp4", "frames": 44, "fps": 48, "width": SIZE, "height": SIZE},
            "timeline": {"box": "a"},
        }
        media.write_segment_video(os.path.join(self.folder, "seg_0001.mp4"), base_48, 48, 16)
        store.save_segment(self.folder, e_base, v_lat, a_lat, torch.full((2, timing.sample_at_frame(22, RATE)), 0.2))
        manifest = {
            "version": 1,
            "name": "seq_comp",
            "segments": [e_base],
            "takes": [{"index": 1, "archived": "2026-11-30T09:01:01", "folder": rel_t2}],
        }
        store.write_manifest(self.folder, manifest)

        tl_48 = rules.parse(
            json.dumps(
                document(
                    [
                        box(
                            "a",
                            22,
                            "48fps.",
                            cut=True,
                            exact=True,
                            patches=[
                                {
                                    "id": "pt48",
                                    "kind": "take",
                                    "in_frame": 4,
                                    "out_frame": 12,
                                    "fade_in": 0,
                                    "fade_out": 0,
                                    "audio_mode": "keep_original",
                                    "source_take": t2_id,
                                }
                            ],
                        )
                    ],
                    requires=[patches.FEATURE],
                )
            )
        )
        stack_48 = stacks.ensure_clip_stack(self.folder, tl_48, manifest, 0, crf=16)
        self.assertEqual(stack_48["video"]["frames"], 44)
        f48 = media.read_frames(os.path.join(self.folder, stack_48["video"]["file"]), range(44))
        # Timeline frames [4, 12) map to 48fps frames [8..23] with exact 0-offset alignment!
        self.assertEqual([label(f48[i]) for i in range(8, 24)], [(2, i) for i in range(8, 24)])
        self.assertEqual(label(f48[7]), (0, 7))
        self.assertEqual(label(f48[24]), (0, 24))

        # Materializing _status on a split clip [A, B(source_take=T1)] marks both done and builds full_video.
        tl_split = rules.parse(
            json.dumps(
                document(
                    [
                        box("a", 22, "Left.", cut=True, exact=True, trim_out=10),
                        box("b", 22, "Right.", cut=True, exact=True, trim_in=10, trim_out=22, source_take=t1_id, source_box="a"),
                    ],
                    requires=[patches.FEATURE],
                )
            )
        )
        st = timeline_node._status("seq_comp", self.folder, tl_split, manifest, lambda i, e: True, materialize=True)
        nodes.wait_full_video(self.folder, 15)
        st2 = timeline_node._status("seq_comp", self.folder, tl_split, store.load_manifest(self.folder), lambda i, e: True, materialize=True)
        self.assertIsNotNone(st2.get("full_video"), st2)
        self.assertEqual(st2["boxes"][0]["status"], "done")
        self.assertEqual(st2["boxes"][1]["status"], "done")

    # ------------------------------------------------------------------
    # Test 13: _status patch/flatten reporting & takes.listing/use for patch target
    # ------------------------------------------------------------------
    def test_status_reports_patch_staleness_and_flatten_and_takes_lists_and_swaps_patch_takes(self):
        t1_id = "2026-11-30T09:00:01"
        t2_id = "2026-11-30T09:00:02"
        p1_take1 = "2026-11-30T09:05:01"
        p1_take2 = "2026-11-30T09:05:02"
        t1 = _write_segment(self.folder, "seg_0001", coded(39, 0, SIZE), 0.2, created=t1_id, index=1, box_id="a")
        p_active = _write_segment(
            self.folder,
            "patch@p1",
            coded(39, 1, SIZE),
            0.4,
            created=p1_take2,
            index=1,
            box_id="a",
            patch_id="p1",
            base_take=t1_id,
            extra={"latent_is_full_clip": True, "timeline": {"box": "a", "patch": "p1", "base_take": t1_id, "seed": 222}},
        )
        p_old_dir = os.path.join(self.folder, "takes", "patch@p1_old")
        os.makedirs(p_old_dir, exist_ok=True)
        _write_segment(
            p_old_dir,
            "patch@p1",
            coded(39, 2, SIZE),
            0.6,
            created=p1_take1,
            index=1,
            box_id="a",
            patch_id="p1",
            base_take=t1_id,
            extra={"latent_is_full_clip": True, "timeline": {"box": "a", "patch": "p1", "base_take": t1_id, "seed": 111}},
        )
        manifest = {
            "version": 1,
            "name": "seq_comp",
            "segments": [t1],
            "patches": [p_active],
            "takes": [{"patch": "p1", "archived": p1_take2, "folder": "takes/patch@p1_old"}],
        }
        store.write_manifest(self.folder, manifest)

        tl_doc = document(
            [
                box(
                    "a",
                    39,
                    "Base.",
                    cut=True,
                    exact=True,
                    patches=[
                        {
                            "id": "p1",
                            "kind": "ai_chunk",
                            "in_frame": 17,
                            "out_frame": 34,
                            "fade_in": 0,
                            "fade_out": 0,
                            "audio_mode": "keep_original",
                            "seed": 222,
                            "prompt": "In @chunk, fix it.",
                        }
                    ],
                )
            ],
            requires=[patches.FEATURE],
        )
        tl = rules.parse(json.dumps(tl_doc))
        st_fresh = timeline_node._status("seq_comp", self.folder, tl, manifest, lambda i, e: True, materialize=False)
        self.assertEqual(st_fresh["boxes"][0]["patches"][0]["id"], "p1")
        self.assertEqual(st_fresh["boxes"][0]["patches"][0]["status"], "done")
        self.assertFalse(st_fresh["boxes"][0]["patches"][0]["stale"])
        self.assertEqual(st_fresh["boxes"][0]["patches"][0]["created"], p1_take2)
        self.assertEqual(st_fresh["boxes"][0]["flatten"]["mode"], "instant")

        # takes.listing for patch target returns in_use + archived takes
        listed = takes.listing({"name": "seq_comp", "timeline": json.dumps(tl_doc), "box": "a", "patch": "p1"})
        self.assertTrue(listed["ok"], listed)
        self.assertEqual(listed["patch"]["in_use"]["created"], p1_take2)
        self.assertEqual(len(listed["patch"]["takes"]), 1)
        self.assertEqual(listed["patch"]["takes"][0]["created"], p1_take1)
        self.assertTrue(listed["patch"]["takes"][0]["usable"])

        # takes.use swaps patch take to p1_take1 (seed 111) cleanly
        tl_doc_swapped = copy.deepcopy(tl_doc)
        tl_doc_swapped["boxes"][0]["patches"][0]["seed"] = 111
        used = takes.use({
            "name": "seq_comp",
            "timeline": json.dumps(tl_doc_swapped),
            "box": "a",
            "patch": "p1",
            "take": "takes/patch@p1_old",
            "created": p1_take1,
        })
        self.assertTrue(used["ok"], used)
        updated_manifest = store.load_manifest(self.folder)
        self.assertEqual(updated_manifest["patches"][0]["created"], p1_take1)

        # Base take change T1 -> T2 marks patch stale in _status
        t2 = _write_segment(self.folder, "seg_0001", coded(39, 0, SIZE), 0.3, created=t2_id, index=1, box_id="a")
        updated_manifest["segments"] = [t2]
        store.write_manifest(self.folder, updated_manifest)
        st_stale = timeline_node._status("seq_comp", self.folder, tl, updated_manifest, lambda i, e: True, materialize=False)
        self.assertEqual(st_stale["boxes"][0]["patches"][0]["status"], "stale")
        self.assertTrue(st_stale["boxes"][0]["patches"][0]["stale"])
        self.assertEqual(st_stale["boxes"][0]["patches"][0]["base_take"], t1_id)
        self.assertEqual(st_stale["boxes"][0]["patches"][0]["active_base_take"], t2_id)

        # Flattened native segment reports flattened {created, played} in _status for GPU flatten reconciliation
        t_flat = _write_segment(
            self.folder,
            "seg_0002",
            coded(22, 1, SIZE),
            0.4,
            created="2026-11-30T09:10:00",
            index=1,
            box_id="a",
            played=22,
            extra={"timeline": {"box": "a", "flattened": True}},
        )
        updated_manifest["segments"] = [t_flat]
        store.write_manifest(self.folder, updated_manifest)
        st_flat = timeline_node._status("seq_comp", self.folder, tl, updated_manifest, lambda i, e: True, materialize=False)
        self.assertEqual(
            st_flat["boxes"][0].get("flattened"),
            {"created": "2026-11-30T09:10:00", "played": 22},
        )

    # ------------------------------------------------------------------
    # Test 14: Final Review C1 — GPU Flatten passes through H3C_ContinuityProtection
    # ------------------------------------------------------------------
    def test_final_review_c1_gpu_flatten_passes_through_continuity_protection(self):
        from h3_continuity import protection

        t1_id = "2026-11-30T11:00:01"
        t1 = _write_segment(self.folder, "seg_0001", coded(22, 0, SIZE), 0.3, created=t1_id, index=1, box_id="a")
        store.write_manifest(self.folder, {"version": 1, "name": "seq_comp", "segments": [t1], "takes": []})

        tl_doc = document(
            [box("a", 22, "Trimmed.", cut=True, exact=True, trim_out=16)],
            requires=[patches.FEATURE],
        )
        tl_exec = json.dumps({**tl_doc, "render_flatten": "a"})
        out = timeline_node.H3C_Timeline.execute(
            clip=None,
            vae=FakeVideoVAE(fill=0.5),
            audio_vae=FakeAudioVAE(fill=0.4),
            name="seq_comp",
            width=SIZE,
            height=SIZE,
            timeline=tl_exec,
        )
        latent_out, seg_out = out.args[2], out.args[3]
        self.assertEqual(seg_out.protection_source, {"status": "skip", "reason": "GPU flatten"})
        self.assertEqual(protection.passthrough_reason(seg_out), "GPU flatten: latents already encoded.")

        fake_model = object()
        prot_out = protection.H3C_ContinuityProtection.execute(fake_model, latent_out, seg_out)
        self.assertIs(prot_out.args[0], fake_model)
        self.assertIs(prot_out.args[1], latent_out)
        self.assertIn("passed through", prot_out.args[3].lower())

    # ------------------------------------------------------------------
    # Test 15: Final Review C2 — Post-flatten layout & settings match box_problem() == None
    #          on trimmed, split-right-half, and frozen clips (Instant CPU & GPU)
    # ------------------------------------------------------------------
    def test_final_review_c2_flatten_refreshes_layout_and_settings_on_trimmed_split_and_frozen_clips(self):
        from h3_continuity import flatten

        # 1. Instant CPU flatten on an on-grid trimmed clip via flatten.request() forwarding known/context
        t_trim = "2026-11-30T11:10:01"
        v90, a90 = _make_latents(90, fill_v=0.2, fill_a=0.1)
        seg_trim = _write_segment(
            self.folder, "seg_0001", coded(90, 0, SIZE), 0.2, created=t_trim, index=1, box_id="a",
            video_latent=v90, audio_latent=a90,
            extra={"timeline": {"box": "a", "layout": "stale_old_layout", "settings": {"width": SIZE, "height": SIZE, "context_frames": 0, "carry_audio": False, "ref_image_size": None}}},
        )
        store.write_manifest(self.folder, {"version": 1, "name": "seq_comp", "segments": [seg_trim], "takes": []})

        tl_trim_doc = document([box("a", 90, "Trimmed.", cut=True, trim_out=56)], requires=[patches.FEATURE])
        res_trim = flatten.request({"name": "seq_comp", "box": "a", "timeline": json.dumps(tl_trim_doc), "settings": KNOWN})
        self.assertTrue(res_trim["ok"], res_trim)
        self.assertEqual(res_trim["mode"], "instant")
        self.assertEqual(res_trim["frames"], 56)

        m_after_trim = store.load_manifest(self.folder)
        entry_trim = m_after_trim["segments"][0]
        # Mirror JS clearFlattenedClipEdits(): trim_out cleared, frames=56 (on fresh grid 17*3+5 -> exact=False)
        tl_trim_after = rules.parse(json.dumps(document([box("a", 56, "Trimmed.", cut=True)])))
        self.assertIsNone(
            timeline_node.box_problem(tl_trim_after, 0, entry_trim, self.folder, {1: entry_trim}, KNOWN, 39, lambda i, e: True)
        )

        # 2. Instant CPU flatten on a split right-half of a continuing clip (base had context_frames=39, carry_audio=True;
        #    split right-half became cut=True -> fresh=True, context_frames=0, carry_audio=False, frames=107).
        t_cont = "2026-11-30T11:15:01"
        v158, a158 = _make_latents(158, fill_v=0.3, fill_a=0.2)
        seg_cont = _write_segment(
            self.folder, "seg_0001", coded(119, 0, SIZE), 0.25, created=t_cont, index=1, box_id="a",
            context_frames=39, video_latent=v158, audio_latent=a158,
            extra={
                "carried_audio": True,
                "timeline": {
                    "box": "a",
                    "layout": "old_cont_layout",
                    "settings": {"width": SIZE, "height": SIZE, "context_frames": 39, "carry_audio": True, "ref_image_size": None},
                },
            },
        )
        store.write_manifest(self.folder, {"version": 1, "name": "seq_comp", "segments": [seg_cont], "takes": []})

        # trim_in=12 on ctx=39 -> start_l = 51 (0 mod 17), span = 158 - 51 = 107 (17*6+5) -> instant CPU flatten!
        tl_split_doc = document(
            [
                box("a", 119, "Left.", cut=True, trim_out=12),
                box("b_right", 119, "Right.", cut=True, trim_in=12, trim_out=119, source_take=t_cont, source_box="a"),
            ],
            requires=[patches.FEATURE],
        )
        res_split = flatten.request({"name": "seq_comp", "box": "b_right", "timeline": json.dumps(tl_split_doc), "settings": KNOWN})
        self.assertTrue(res_split["ok"], res_split)
        self.assertEqual(res_split["mode"], "instant")
        self.assertEqual(res_split["frames"], 107)

        m_after_split = store.load_manifest(self.folder)
        entry_right = next(e for e in m_after_split["segments"] if store.box_of(e) == "b_right")
        self.assertEqual(entry_right["timeline"]["settings"]["context_frames"], 0)
        self.assertIs(entry_right["timeline"]["settings"]["carry_audio"], False)
        tl_split_after = rules.parse(
            json.dumps(document([box("a", 119, "Left.", cut=True, trim_out=12), box("b_right", 107, "Right.", cut=True)], requires=[patches.FEATURE]))
        )
        by_idx_split = {e["index"]: e for e in m_after_split["segments"]}
        self.assertIsNone(
            timeline_node.box_problem(tl_split_after, 1, entry_right, self.folder, by_idx_split, KNOWN, 39, lambda i, e: True)
        )

        # 3. GPU Flatten on an off-grid trimmed clip (visible=16 -> exact=True after clearFlattenedClipEdits)
        t_gpu_trim = "2026-11-30T11:20:01"
        seg_gt = _write_segment(self.folder, "seg_0001", coded(22, 0, SIZE), 0.3, created=t_gpu_trim, index=1, box_id="g1")
        store.write_manifest(self.folder, {"version": 1, "name": "seq_comp", "segments": [seg_gt], "takes": []})
        tl_gt_doc = document([box("g1", 22, "Off-grid trim.", cut=True, trim_out=16)], requires=[patches.FEATURE])
        out_gt = timeline_node.H3C_Timeline.execute(
            clip=None, vae=FakeVideoVAE(fill=0.5), audio_vae=FakeAudioVAE(fill=0.4),
            name="seq_comp", width=SIZE, height=SIZE, context_frames=39, carry_audio=True,
            timeline=json.dumps({**tl_gt_doc, "render_flatten": "g1"}),
        )
        nodes.H3C_SaveSegment.execute(out_gt.args[3], out_gt.args[2], 24.0, True, 16)
        nodes.wait_full_video(self.folder, 15)
        entry_gt = store.load_manifest(self.folder)["segments"][0]
        tl_gt_after = rules.parse(json.dumps(document([box("g1", 16, "Off-grid trim.", cut=True, exact=True)])))
        self.assertIsNone(
            timeline_node.box_problem(tl_gt_after, 0, entry_gt, self.folder, {1: entry_gt}, KNOWN, 39, lambda i, e: True)
        )

        # 4. GPU Flatten on a frozen clip (box.frames=22, freeze.frames=15 -> visible=15, exact=True after clearFlattenedClipEdits)
        tl_frz_doc = document(
            [box("frz", 22, "Freeze.", cut=True, freeze={"source_take": entry_gt["created"], "source_frame": 4, "frames": 15})],
            requires=[patches.FEATURE],
        )
        out_frz = timeline_node.H3C_Timeline.execute(
            clip=None, vae=FakeVideoVAE(fill=0.6), audio_vae=FakeAudioVAE(fill=0.5),
            name="seq_comp", width=SIZE, height=SIZE, context_frames=39, carry_audio=True,
            timeline=json.dumps({**tl_frz_doc, "render_flatten": "frz"}),
        )
        nodes.H3C_SaveSegment.execute(out_frz.args[3], out_frz.args[2], 24.0, True, 16)
        nodes.wait_full_video(self.folder, 15)
        entry_frz = next(e for e in store.load_manifest(self.folder)["segments"] if store.box_of(e) == "frz")
        tl_frz_after = rules.parse(json.dumps(document([box("frz", 15, "Freeze.", cut=True, exact=True)])))
        self.assertIsNone(
            timeline_node.box_problem(tl_frz_after, 0, entry_frz, self.folder, {1: entry_frz}, KNOWN, 39, lambda i, e: True)
        )

    # ------------------------------------------------------------------
    # Test 16: Final Review I1 — check_flatten_eligibility parity (split-pinned source_take,
    #          mismatched p_ctx / (H,W) -> gpu, unrendered AI draft blocked instead of silently deleted)
    # ------------------------------------------------------------------
    def test_final_review_i1_flatten_eligibility_parity_and_unrendered_draft_protection(self):
        from h3_continuity import flatten

        # 1. Continuing base clip (ctx=39, frames=158) + kind="take" patch rendered fresh (p_ctx=0) at in_frame=12:
        #    start_l = 39 + 12 = 51 (0 mod 17), end_l = 39 + 46 = 85 (0 mod 17), BUT p_start_l = 12 % 17 != 0 -> MUST be "gpu"!
        t_base = "2026-11-30T12:00:01"
        t_fresh_take = "2026-11-30T12:00:02"
        v_base, a_base = _make_latents(158, fill_v=0.1, fill_a=0.1, h=4, w=4)
        v_take, a_take = _make_latents(124, fill_v=0.5, fill_a=0.5, h=4, w=4)
        seg_base = _write_segment(
            self.folder, "seg_0001", coded(119, 0, SIZE), 0.2, created=t_base, index=1, box_id="a",
            context_frames=39, video_latent=v_base, audio_latent=a_base,
        )
        # Archive t_fresh_take in takes/
        seg_take = _write_segment(
            self.folder, "seg_0099", coded(124, 1, SIZE), 0.4, created=t_fresh_take, index=99, box_id="a",
            context_frames=0, video_latent=v_take, audio_latent=a_take,
        )
        now = datetime.datetime(2026, 11, 30, 12, 1, 0)
        rel_take = store.move_take(self.folder, "seg_0099", now)
        manifest = {
            "version": 1, "name": "seq_comp", "segments": [seg_base], "patches": [],
            "takes": [{"index": 99, "archived": now.isoformat(timespec="seconds"), "folder": rel_take}],
        }
        store.write_manifest(self.folder, manifest)

        tl_ctx_mismatch = rules.parse(json.dumps(document([
            box("a", 119, "Cont.", cut=True, patches=[
                {"id": "ptake", "kind": "take", "in_frame": 12, "out_frame": 46, "source_take": t_fresh_take}
            ])
        ], requires=[patches.FEATURE])))
        elig_ctx = patches.check_flatten_eligibility(tl_ctx_mismatch, 0, self.folder, manifest)
        self.assertEqual(elig_ctx.mode, "gpu")
        self.assertFalse(elig_ctx.blocked)
        self.assertIn("offset", elig_ctx.reason.lower())

        # 2. Mismatched latent resolution (H, W) = (2, 2) vs base (4, 4) -> MUST fall back to "gpu" (not crash CPU flatten!)
        t_small = "2026-11-30T12:00:03"
        v_small, a_small = _make_latents(158, fill_v=0.6, fill_a=0.6, h=2, w=2)
        seg_small = _write_segment(
            self.folder, "seg_0098", coded(119, 2, SIZE), 0.5, created=t_small, index=98, box_id="a",
            context_frames=39, video_latent=v_small, audio_latent=a_small,
        )
        rel_small = store.move_take(self.folder, "seg_0098", datetime.datetime(2026, 11, 30, 12, 2, 0))
        manifest["takes"].append({"index": 98, "archived": "2026-11-30T12:02:00", "folder": rel_small})
        store.write_manifest(self.folder, manifest)

        tl_res_mismatch = rules.parse(json.dumps(document([
            box("a", 119, "Cont.", cut=True, patches=[
                {"id": "psmall", "kind": "take", "in_frame": 12, "out_frame": 46, "source_take": t_small}
            ])
        ], requires=[patches.FEATURE])))
        elig_res = patches.check_flatten_eligibility(tl_res_mismatch, 0, self.folder, manifest)
        self.assertEqual(elig_res.mode, "gpu")
        self.assertIn("resolution", elig_res.reason.lower())

        # 3. Split-pinned straddling patch (patch["source_take"] pointing to archived patch@ take with fade/mismatch)
        t_pin_patch = "2026-11-30T12:00:04"
        vp_pin, ap_pin = _make_latents(158, fill_v=0.7, fill_a=0.7, h=4, w=4)
        pin_entry = _write_segment(
            self.folder, "patch@ppin", coded(119, 1, SIZE), 0.6, created=t_pin_patch, index=1, box_id="a",
            context_frames=39, video_latent=vp_pin, audio_latent=ap_pin,
            extra={"patch": "ppin", "base_take": t_base},
        )
        rel_pin = store.move_take(self.folder, "patch@ppin", datetime.datetime(2026, 11, 30, 12, 3, 0))
        manifest["takes"].append({"patch": "ppin", "archived": "2026-11-30T12:03:00", "folder": rel_pin})
        store.write_manifest(self.folder, manifest)

        tl_pinned = rules.parse(json.dumps(document([
            box("a", 119, "Cont.", cut=True, patches=[
                {"id": "ppin_split", "kind": "ai_chunk", "in_frame": 12, "out_frame": 46, "source_take": t_pin_patch}
            ])
        ], requires=[patches.FEATURE])))
        elig_pin = patches.check_flatten_eligibility(tl_pinned, 0, self.folder, manifest)
        self.assertEqual(elig_pin.mode, "instant")
        self.assertFalse(elig_pin.blocked)

        # 4. Unrendered active AI patch draft MUST NOT return "instant" or silently discard the draft on flatten!
        tl_unrendered_doc = document([
            box("a", 119, "Cont.", cut=True, patches=[
                {"id": "pdraft", "kind": "ai_chunk", "in_frame": 12, "out_frame": 46, "prompt": "Unrendered draft."}
            ])
        ], requires=[patches.FEATURE])
        tl_unrendered = rules.parse(json.dumps(tl_unrendered_doc))
        elig_draft = patches.check_flatten_eligibility(tl_unrendered, 0, self.folder, manifest)
        self.assertEqual(elig_draft.mode, "gpu")
        self.assertTrue(elig_draft.blocked)
        self.assertIn("pdraft", elig_draft.reason)
        with self.assertRaisesRegex(ValueError, "pdraft"):
            flatten.flatten_instant_cpu(self.folder, tl_unrendered, manifest, 0)
        with self.assertRaisesRegex(ValueError, "pdraft"):
            flatten.build_gpu_flatten_plan(self.folder, tl_unrendered, manifest, 0)
        route_blocked = flatten.request({"name": "seq_comp", "box": "a", "timeline": json.dumps(tl_unrendered_doc)})
        self.assertFalse(route_blocked["ok"])
        self.assertTrue(route_blocked.get("blocked"))
        # Draft stays untouched in timeline and base segment stays untouched on disk
        self.assertEqual(len(tl_unrendered.patches[0]), 1)
        self.assertEqual(store.load_manifest(self.folder)["segments"][0]["created"], t_base)

        # Bypassing the unrendered draft unblocks flatten cleanly
        tl_byp_doc = copy.deepcopy(tl_unrendered_doc)
        tl_byp_doc["boxes"][0]["patches"][0]["bypass"] = True
        elig_byp = patches.check_flatten_eligibility(rules.parse(json.dumps(tl_byp_doc)), 0, self.folder, manifest)
        self.assertEqual(elig_byp.mode, "instant")
        self.assertFalse(elig_byp.blocked)

    # ------------------------------------------------------------------
    # Test 17: Final Review I3 — Promoting a >362f windowed patch (patch_origin_frame > 0)
    #          to a standalone clip slices both video and audio cleanly from patch_origin_frame
    # ------------------------------------------------------------------
    def test_final_review_i3_promoted_windowed_patch_slices_video_and_audio_from_origin(self):
        patch_created = "2026-11-30T12:30:01"
        origin = 17
        win_frames = 56  # covers clip-local frames [17..73)
        # Distinct per-frame audio amplitude: clip-local frame f has amplitude (f + 1) / 100.0
        parts = [
            torch.full((2, timing.sample_at_frame(f + 1, RATE) - timing.sample_at_frame(f, RATE)), (origin + f + 1) / 100.0)
            for f in range(win_frames)
        ]
        patch_wave = torch.cat(parts, dim=1)
        v_win, a_win = _make_latents(win_frames, fill_v=0.8, fill_a=0.7)
        patch_entry = _write_segment(
            self.folder,
            "patch@pwin",
            coded(win_frames, 2, SIZE, start=origin),
            0.0,
            created=patch_created,
            index=1,
            box_id="a",
            context_frames=0,
            video_latent=v_win,
            audio_latent=a_win,
            extra={"patch": "pwin", "patch_origin_frame": origin, "played": win_frames},
        )
        store.save_segment(self.folder, patch_entry, v_win, a_win, patch_wave)
        manifest = {"version": 1, "name": "seq_comp", "segments": [], "patches": [patch_entry], "takes": []}
        store.write_manifest(self.folder, manifest)

        # Promoted standalone clip referencing patch@pwin with clip-local trim_in=34, trim_out=51 (17 frames)
        tl_promoted = rules.parse(
            json.dumps(
                document(
                    [
                        box(
                            "mid",
                            90,
                            "Promoted patch.",
                            cut=True,
                            exact=True,
                            trim_in=34,
                            trim_out=51,
                            source_take=patch_created,
                            source_box="a",
                        )
                    ],
                    requires=[patches.FEATURE],
                )
            )
        )
        stack_entry = stacks.ensure_clip_stack(self.folder, tl_promoted, manifest, 0)
        self.assertIsNotNone(stack_entry)
        self.assertEqual(stack_entry["video"]["frames"], 17)
        # Video labels must be exact clip-local frames [34..50] from channel 2 (NOT shifted by +17 to [51..67]!)
        self.assertEqual(self._read_labels(stack_entry), [(2, f) for f in range(34, 51)])
        # Audio waveform must match exact slice [34 - 17, 51 - 17) of patch_wave (amplitudes 0.35 .. 0.51, NOT zeros!)
        stack_wave = store.load_waveform(self.folder, stack_entry)
        self.assertIsNotNone(stack_wave)
        for offset, clip_f in enumerate(range(34, 51)):
            s0 = timing.sample_at_frame(offset, RATE) + 20
            s1 = timing.sample_at_frame(offset + 1, RATE) - 20
            expected_amp = (clip_f + 1) / 100.0
            self.assertAlmostEqual(float(stack_wave[0, s0:s1].mean()), expected_amp, places=4)

    # ------------------------------------------------------------------
    # Test 18: Promoted clip with audio_source_take preserves base audio,
    #          falls back cleanly if missing, protects take from pruning,
    #          and clears on flatten/re-render
    # ------------------------------------------------------------------
    def test_promoted_clip_audio_source_take_preserves_base_audio_and_fallback(self):
        base_created = "2026-11-30T13:00:01"
        patch_created = "2026-11-30T13:00:02"
        total_frames = 56
        base_entry = _write_segment(
            self.folder,
            "seg@base",
            coded(total_frames, 0, SIZE),
            0.25,
            created=base_created,
            index=1,
            box_id="a",
            context_frames=0,
        )
        patch_entry = _write_segment(
            self.folder,
            "patch@p1",
            coded(total_frames, 2, SIZE),
            0.85,
            created=patch_created,
            index=1,
            box_id="a",
            context_frames=0,
            extra={"patch": "p1", "played": total_frames},
        )
        manifest = {"version": 1, "name": "seq_comp", "segments": [base_entry], "patches": [patch_entry], "takes": []}
        store.write_manifest(self.folder, manifest)

        doc_keep = document(
            [
                box(
                    "mid",
                    total_frames,
                    "Promoted visual patch.",
                    cut=True,
                    exact=True,
                    trim_in=10,
                    trim_out=30,
                    source_take=patch_created,
                    audio_source_take=base_created,
                    source_box="a",
                )
            ],
            requires=[patches.FEATURE],
        )
        tl_keep = rules.parse(json.dumps(doc_keep))
        self.assertEqual(tl_keep.audio_source_take, [base_created])
        self.assertTrue(stacks.has_clip_edits(tl_keep, 0))

        # Pruning protection collects both source_take and audio_source_take
        collected = set()
        project_store._collect_timeline_source_takes(doc_keep, collected)
        self.assertIn(patch_created, collected)
        self.assertIn(base_created, collected)

        # Stack assembly uses video from patch_created (channel 2) and audio from base_created (0.25, NOT 0.85!)
        stack_keep = stacks.ensure_clip_stack(self.folder, tl_keep, manifest, 0)
        self.assertIsNotNone(stack_keep)
        self.assertEqual(stack_keep["video"]["frames"], 20)
        self.assertEqual(self._read_labels(stack_keep), [(2, f) for f in range(10, 30)])
        wave_keep = store.load_waveform(self.folder, stack_keep)
        self.assertIsNotNone(wave_keep)
        self.assertAlmostEqual(float(wave_keep.mean()), 0.25, places=3)

        # Stack cache fingerprint changes when audio_source_take is removed
        doc_regen = copy.deepcopy(doc_keep)
        del doc_regen["boxes"][0]["audio_source_take"]
        tl_regen = rules.parse(json.dumps(doc_regen))
        src_keep = stacks.sources(self.folder, tl_keep, 0, patch_entry, manifest=manifest)
        src_regen = stacks.sources(self.folder, tl_regen, 0, patch_entry, manifest=manifest)
        self.assertNotEqual(src_keep, src_regen)

        # Missing audio_source_take falls back to main_entry (patch_created -> 0.85) without crashing
        doc_missing = copy.deepcopy(doc_keep)
        doc_missing["boxes"][0]["audio_source_take"] = "2026-11-30T99:99:99"
        tl_missing = rules.parse(json.dumps(doc_missing))
        stack_missing = stacks.ensure_clip_stack(self.folder, tl_missing, manifest, 0)
        self.assertIsNotNone(stack_missing)
        wave_missing = store.load_waveform(self.folder, stack_missing)
        self.assertIsNotNone(wave_missing)
        self.assertAlmostEqual(float(wave_missing.mean()), 0.85, places=3)

        # Flatten state cleanup clears audio_source_take
        from h3_continuity import flatten as flatten_mod, studio_batches

        flatten_mod._apply_flattened_box_state(tl_keep, 0, 20)
        self.assertIsNone(tl_keep.audio_source_take[0])

        # Batch render preparation and clip-edit commit clear audio_source_take
        commit_doc = copy.deepcopy(doc_keep)
        self.assertTrue(studio_batches._commit_clip_edits_for_render(commit_doc, 0, 39))
        self.assertNotIn("source_take", commit_doc["boxes"][0])
        self.assertNotIn("audio_source_take", commit_doc["boxes"][0])

        batch_doc = copy.deepcopy(doc_keep)
        del batch_doc["boxes"][0]["source_take"]
        prepared = studio_batches.prepare_batch_step(
            batch_doc,
            {"kind": "box", "id": "mid", "number": 1},
            context_frames=39,
            next_seed=lambda: 777,
        )
        self.assertNotIn("audio_source_take", prepared["timeline"]["boxes"][0])
        self.assertIn("audio_source_take", prepared["mutation"]["delete"])

    # ------------------------------------------------------------------
    # Test 19: Dual-source audio_source_take flatten (CPU instant,
    #          misaligned/missing GPU fallback, and GPU non-Audio-VAE reuse)
    # ------------------------------------------------------------------
    def test_audio_source_take_flatten_cpu_fallback_and_gpu_reuse(self):
        from h3_continuity import flatten as flatten_mod

        ctx = 39
        played = 51  # 39 + 51 = 90 (5*17 + 5)
        total = ctx + played
        v_created = "2026-11-30T14:00:01"
        a_created = "2026-11-30T14:00:02"
        v_lat, v_aud = _make_latents(total, fill_v=0.72, fill_a=0.91)
        a_lat_v, a_lat_a = _make_latents(total, fill_v=0.11, fill_a=0.33)

        v_entry = _write_segment(
            self.folder,
            "seg_v_promoted",
            coded(played, 2, SIZE),
            0.91,
            created=v_created,
            index=1,
            box_id="a",
            context_frames=ctx,
            played=played,
            video_latent=v_lat,
            audio_latent=v_aud,
            extra={"carried_audio": False},
        )
        a_entry = _write_segment(
            self.folder,
            "seg_a_orig",
            coded(played, 0, SIZE),
            0.33,
            created=a_created,
            index=2,
            box_id="orig_a",
            context_frames=ctx,
            played=played,
            video_latent=a_lat_v,
            audio_latent=a_lat_a,
            extra={"carried_audio": True, "audio_pin": {"source": "orig_pin"}},
        )
        # Write distinct lead-in vs played waveform on audio_source_take to verify lead-in comes from audio_source_take
        ctx_s = timing.sample_at_frame(ctx, RATE)
        play_s = timing.sample_at_frame(played, RATE)
        distinct_wave = torch.cat(
            [
                torch.full((2, ctx_s), 0.14, dtype=torch.float32),
                torch.full((2, play_s), 0.33, dtype=torch.float32),
            ],
            dim=1,
        )
        store.save_segment(self.folder, a_entry, a_lat_v, a_lat_a, distinct_wave)

        # Misaligned / missing-latent / short audio candidates
        a_no_ctx = _write_segment(
            self.folder,
            "seg_a_no_ctx",
            coded(played, 0, SIZE),
            0.25,
            created="2026-11-30T14:00:03",
            index=3,
            box_id="a_no_ctx",
            context_frames=0,
            played=played,
        )
        a_short = _write_segment(
            self.folder,
            "seg_a_short",
            coded(22, 0, SIZE),
            0.25,
            created="2026-11-30T14:00:04",
            index=4,
            box_id="a_short",
            context_frames=0,
            played=22,
        )
        a_no_lat = _write_segment(
            self.folder,
            "seg_a_no_lat",
            coded(played, 0, SIZE),
            0.25,
            created="2026-11-30T14:00:05",
            index=5,
            box_id="a_no_lat",
            context_frames=ctx,
            played=played,
        )
        os.remove(os.path.join(self.folder, "seg_a_no_lat.safetensors"))

        manifest = {
            "version": 1,
            "name": "seq_comp",
            "segments": [v_entry, a_entry, a_no_ctx, a_short, a_no_lat],
            "patches": [],
            "takes": [],
        }
        store.write_manifest(self.folder, manifest)

        # 1. Misaligned / missing / latent-less audio_source_take -> mode="gpu", needs_audio_vae=True
        for bad_id in ("2026-11-30T99:99:99", a_no_ctx["created"], a_short["created"], a_no_lat["created"]):
            tl_bad = rules.parse(
                json.dumps(
                    document(
                        [box("a", played, "Bad audio.", cut=False, exact=True, source_take=v_created, audio_source_take=bad_id)],
                        requires=[patches.FEATURE],
                    )
                )
            )
            elig_bad = patches.check_flatten_eligibility(tl_bad, 0, self.folder, manifest)
            self.assertEqual(elig_bad.mode, "gpu", f"expected gpu for {bad_id}")
            self.assertTrue(elig_bad.needs_audio_vae, f"expected needs_audio_vae=True for {bad_id}")

        # 2. Instant CPU dual-source flatten preserves audio_source_take latents, waveform lead-in, carried_audio, audio_pin
        doc_cpu = document(
            [box("a", played, "Promoted.", cut=False, exact=True, source_take=v_created, audio_source_take=a_created)],
            requires=[patches.FEATURE],
        )
        tl_cpu = rules.parse(json.dumps(doc_cpu))
        elig_cpu = patches.check_flatten_eligibility(tl_cpu, 0, self.folder, manifest)
        self.assertEqual(elig_cpu.mode, "instant")
        res_cpu = flatten_mod.flatten_instant_cpu(self.folder, tl_cpu, manifest, 0)
        self.assertTrue(res_cpu["ok"])
        self.assertEqual(res_cpu["mode"], "instant")
        self.assertIsNone(tl_cpu.audio_source_take[0])
        flat_entry = res_cpu["entry"]
        self.assertTrue(flat_entry["carried_audio"])
        self.assertEqual(flat_entry.get("audio_pin"), {"source": "orig_pin"})
        out_v, out_a = store.load_segment_latents(self.folder, flat_entry)
        self.assertTrue(torch.allclose(out_v, torch.full_like(out_v, 0.72)))
        self.assertTrue(torch.allclose(out_a, torch.full_like(out_a, 0.33)))
        out_wave = store.load_waveform(self.folder, flat_entry)
        self.assertIsNotNone(out_wave)
        self.assertAlmostEqual(float(out_wave[:, :ctx_s].mean()), 0.14, places=3)
        self.assertAlmostEqual(float(out_wave[:, ctx_s:].mean()), 0.33, places=3)

        # 3. GPU flatten with visual-only fade or spatial mask + compatible audio_source_take:
        #    needs_audio_vae=False and H3C_Timeline.flatten reuses audio_source_take latents with audio_vae=None!
        m_gpu_setup = store.load_manifest(self.folder)
        p_gpu_frames = 56
        v_gpu_lat, v_gpu_aud = _make_latents(p_gpu_frames, fill_v=0.61, fill_a=0.88)
        a_gpu_lat_v, a_gpu_lat_a = _make_latents(p_gpu_frames, fill_v=0.12, fill_a=0.27)
        v_gpu_created = "2026-11-30T14:10:01"
        a_gpu_created = "2026-11-30T14:10:02"
        p_gpu_created = "2026-11-30T14:10:03"
        v_gpu_entry = _write_segment(
            self.folder,
            "seg_gpu_v",
            coded(p_gpu_frames, 1, SIZE),
            0.88,
            created=v_gpu_created,
            index=10,
            box_id="gpu_box",
            context_frames=0,
            played=p_gpu_frames,
            video_latent=v_gpu_lat,
            audio_latent=v_gpu_aud,
        )
        a_gpu_entry = _write_segment(
            self.folder,
            "seg_gpu_a",
            coded(p_gpu_frames, 0, SIZE),
            0.27,
            created=a_gpu_created,
            index=11,
            box_id="gpu_orig_a",
            context_frames=0,
            played=p_gpu_frames,
            video_latent=a_gpu_lat_v,
            audio_latent=a_gpu_lat_a,
        )
        p_gpu_entry = _write_segment(
            self.folder,
            "patch@p_vis",
            coded(p_gpu_frames, 2, SIZE),
            0.95,
            created=p_gpu_created,
            box_id="gpu_box",
            patch_id="p_vis",
            base_take=v_gpu_created,
            context_frames=0,
            played=p_gpu_frames,
            extra={"patch_window": {"is_full_clip": True, "output_start_l": 0}},
        )
        m_gpu_setup["segments"] = [v_gpu_entry, a_gpu_entry]
        m_gpu_setup["patches"] = [p_gpu_entry]
        store.write_manifest(self.folder, m_gpu_setup)

        # 3a. Spatial mask + keep_original + audio_source_take -> gpu, needs_audio_vae=False
        doc_mask = document(
            [
                box(
                    "gpu_box",
                    p_gpu_frames,
                    "Masked.",
                    cut=True,
                    exact=True,
                    source_take=v_gpu_created,
                    audio_source_take=a_gpu_created,
                    patches=[
                        {
                            "id": "p_vis",
                            "kind": "ai_chunk",
                            "in_frame": 0,
                            "out_frame": p_gpu_frames,
                            "audio_mode": "keep_original",
                            "spatial_mask": {"file": {"filename": "mask.png", "subfolder": "", "type": "input"}},
                        }
                    ],
                )
            ],
            requires=[patches.FEATURE],
        )
        tl_mask = rules.parse(json.dumps(doc_mask))
        elig_mask = patches.check_flatten_eligibility(tl_mask, 0, self.folder, m_gpu_setup)
        self.assertEqual(elig_mask.mode, "gpu")
        self.assertFalse(elig_mask.needs_audio_vae)

        # 3b. Visual fade + keep_original + audio_source_take -> gpu, needs_audio_vae=False,
        #     and E2E H3C_Timeline.execute + H3C_SaveSegment with audio_vae=None writes audio_source_take (0.27)!
        doc_fade = document(
            [
                box(
                    "gpu_box",
                    p_gpu_frames,
                    "Faded.",
                    cut=True,
                    exact=True,
                    source_take=v_gpu_created,
                    audio_source_take=a_gpu_created,
                    patches=[
                        {
                            "id": "p_vis",
                            "kind": "ai_chunk",
                            "in_frame": 4,
                            "out_frame": 40,
                            "fade_in": 4,
                            "fade_out": 4,
                            "audio_mode": "keep_original",
                        }
                    ],
                )
            ],
            requires=[patches.FEATURE],
        )
        tl_fade = rules.parse(json.dumps(doc_fade))
        elig_fade = patches.check_flatten_eligibility(tl_fade, 0, self.folder, m_gpu_setup)
        self.assertEqual(elig_fade.mode, "gpu")
        self.assertFalse(elig_fade.needs_audio_vae)

        fake_vae = FakeVideoVAE(fill=0.77)
        tl_fade_exec = json.dumps({**doc_fade, "render_flatten": "gpu_box"})
        out = timeline_node.H3C_Timeline.execute(
            clip=None,
            vae=fake_vae,
            audio_vae=None,
            name="seq_comp",
            width=SIZE,
            height=SIZE,
            timeline=tl_fade_exec,
        )
        latent_out, seg_out = out.args[2], out.args[3]
        self.assertEqual(fake_vae.calls, 1)
        nodes.H3C_SaveSegment.execute(seg_out, latent_out, 24.0, True, 16)
        nodes.wait_full_video(self.folder, 15)
        m_after_gpu = store.load_manifest(self.folder)
        saved_gpu = next(s for s in m_after_gpu["segments"] if store.box_of(s) == "gpu_box")
        saved_v, saved_a = store.load_segment_latents(self.folder, saved_gpu)
        self.assertTrue(torch.allclose(saved_v, torch.full_like(saved_v, 0.77)))
        self.assertTrue(torch.allclose(saved_a, torch.full_like(saved_a, 0.27)))


if __name__ == "__main__":
    unittest.main()
