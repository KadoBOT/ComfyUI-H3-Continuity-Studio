"""Task 2 TDD tests for the shared FLF2VA bridge engine, trim_start_frames audio sync,
trimmed/imported edit boundary & audio_parts, multi-track edit_list, 3-tier audio pinning,
status item fields, and story bridge-draft extensions."""

import asyncio
import json
import os
import tempfile
import unittest
from fractions import Fraction
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import av
import numpy as np
import torch

from tests.continuity_support import enable_comfy_cpu

enable_comfy_cpu()

from h3_continuity import (  # noqa: E402
    bridges,
    media,
    nodes,
    routes,
    store,
    story_writer,
    timeline as rules,
    timeline_node,
    timing,
    track_output,
    tracks,
)
from .helpers import box, clip, cue, document, parse  # noqa: E402


def _write_indexed_mp4(path: str, count: int, width: int, height: int, *, fps: int = 24,
                       channel_fn=None) -> list[tuple[int, int, int]]:
    """Write an MP4 where frame `i` has a unique, identifiable RGB color (plus optional left/right corner pattern)."""
    frames = torch.zeros((count, height, width, 3), dtype=torch.float32)
    colors = []
    for i in range(count):
        if channel_fn is not None:
            r, g, b = channel_fn(i)
        else:
            r = ((i * 5 + 15) % 240) / 255.0
            g = ((i * 3 + 40) % 240) / 255.0
            b = ((220 - i * 3) % 240) / 255.0
        frames[i, :, :, 0] = r
        frames[i, :, :, 1] = g
        frames[i, :, :, 2] = b
        colors.append((round(r * 255), round(g * 255), round(b * 255)))
    media.write_segment_video(path, frames, fps, 10)
    return colors


def _write_border_marker_mp4(path: str, count: int, width: int, height: int, *, fps: int = 30):
    """Write a non-16:9 clip where top/bottom edges carry bright green (stretch preserves them; center-crop drops them)
    and the center carries a frame-index red ramp."""
    frames = torch.zeros((count, height, width, 3), dtype=torch.float32)
    for i in range(count):
        red = min(1.0, (i * 5 + 20) / 255.0)
        frames[i, :, :, 0] = red
        frames[i, :, :, 2] = 0.25
        # Top & bottom 12% strips bright green — would be cropped out by aspect-preserving center crop to 16:9!
        strip = max(2, height // 8)
        frames[i, :strip, :, 0] = 0.05
        frames[i, :strip, :, 1] = 0.92
        frames[i, :strip, :, 2] = 0.05
        frames[i, -strip:, :, 0] = 0.05
        frames[i, -strip:, :, 1] = 0.92
        frames[i, -strip:, :, 2] = 0.05
    media.write_segment_video(path, frames, fps, 10)


def _decode_mp4_rgb(path: str) -> list[np.ndarray]:
    with av.open(path) as container:
        return [f.to_ndarray(format="rgb24") for f in container.decode(video=0)]


def _decode_mp4_audio(path: str, sr: int = 8000) -> np.ndarray:
    resampler = av.AudioResampler(format="fltp", layout="stereo", rate=sr)
    chunks = []
    with av.open(path) as container:
        for frame in container.decode(audio=0):
            for out in resampler.resample(frame):
                chunks.append(out.to_ndarray())
        for out in resampler.resample(None):
            chunks.append(out.to_ndarray())
    return np.concatenate(chunks, axis=1)


def _make_fake_nested_latent(frames: int, h_lat: int = 4, w_lat: int = 6):
    import comfy.nested_tensor
    toks = timing.tokens_for_frames(frames)
    ticks = timing.ticks_for_frames(frames)
    v = torch.zeros((1, 24, toks, h_lat, w_lat), dtype=torch.float32)
    a = torch.zeros((1, 32, 2, ticks), dtype=torch.float32)
    return {"samples": comfy.nested_tensor.NestedTensor((v, a))}


class _FakeRequest:
    def __init__(self, body):
        self._body = body

    async def json(self):
        return self._body


class JoinBridgesEngineTest(unittest.TestCase):
    def test_write_video_and_assemble_audio_trim_start_frames_24_48_72fps(self):
        sr = 24000
        for fps in (24, 48, 72):
            with self.subTest(fps=fps), tempfile.TemporaryDirectory() as folder:
                mult = fps // 24
                gen_24 = 39
                played_24 = 37
                total_img = gen_24 * mult
                images = torch.zeros((total_img, 32, 48, 3), dtype=torch.float32)
                for f24 in range(gen_24):
                    s0, s1 = f24 * mult, (f24 + 1) * mult
                    if f24 == 0:
                        images[s0:s1, :, :, 0] = 0.95  # red duplicate start frame (must be trimmed)
                    elif f24 == gen_24 - 1:
                        images[s0:s1, :, :, 2] = 0.95  # blue duplicate end frame (must be trimmed)
                    else:
                        # Unique green ramp on interior frames 1..37
                        images[s0:s1, :, :, 1] = (f24 * 5 + 30) / 255.0

                total_samples = timing.sample_at_frame(gen_24, sr)
                wave = torch.full((2, total_samples), 0.35, dtype=torch.float32)
                s_f1 = timing.sample_at_frame(1, sr)
                s_f38 = timing.sample_at_frame(38, sr)
                wave[:, :s_f1] = -0.85  # marker on trimmed frame 0
                wave[:, s_f38:] = -0.85  # marker on trimmed frame 38

                entry = {
                    "box": "b",
                    "stem": "bridge@b",
                    "frames": gen_24,
                    "context_frames": 0,
                    "trim_start_frames": 1,
                    "played": played_24,
                    "audio_sample_rate": sr,
                    "timeline": {"bridge": "b", "mode": "flf2va", "played": played_24, "trim_start_frames": 1},
                }
                notes = []
                nodes._write_video(folder, entry, images, fps, 10, wave, sr, notes)

                written_frames = _decode_mp4_rgb(os.path.join(folder, entry["video"]["file"]))
                self.assertEqual(len(written_frames), played_24 * mult)
                self.assertEqual(entry["video"]["frames"], played_24 * mult)
                # First written frame must be frame 1 (green ~35, NOT red frame 0)
                first_rgb = written_frames[0].mean(axis=(0, 1))
                self.assertLess(first_rgb[0], 15)
                self.assertAlmostEqual(float(first_rgb[1]), 35.0, delta=6.0)
                # Last written frame must be frame 37 (green ~215, NOT blue frame 38)
                last_rgb = written_frames[-1].mean(axis=(0, 1))
                self.assertLess(last_rgb[2], 15)
                self.assertAlmostEqual(float(last_rgb[1]), 37 * 5 + 30, delta=8.0)

                # _first.png and _last.png must also reflect trimmed interior endpoints
                from PIL import Image
                first_png = np.asarray(Image.open(os.path.join(folder, "bridge@b_first.png")).convert("RGB"))
                last_png = np.asarray(Image.open(os.path.join(folder, "bridge@b_last.png")).convert("RGB"))
                self.assertLess(first_png.mean(axis=(0, 1))[0], 15)
                self.assertLess(last_png.mean(axis=(0, 1))[2], 15)

                # assemble_entry_audio must slice [sample_at_frame(1, sr) : sample_at_frame(38, sr)]
                assembled, out_sr = media.assemble_entry_audio(
                    [(entry, 0, played_24, played_24, wave, sr, True)]
                )
                self.assertEqual(out_sr, sr)
                self.assertEqual(assembled.shape[1], s_f38 - s_f1)
                self.assertAlmostEqual(float(assembled.mean()), 0.35, delta=0.01)
                self.assertGreater(float(assembled.min()), 0.25)

    def test_trimmed_imported_edit_boundary_and_audio_parts(self):
        """Review Focus #1: trimmed Clip A + trimmed mismatched-aspect 30fps imported Clip B."""
        with tempfile.TemporaryDirectory() as folder:
            # Clip A: 60 frames @ 24fps, trimmed to [6, 56) -> V_A = 50
            a_colors = _write_indexed_mp4(os.path.join(folder, "seg_a.mp4"), 60, 64, 36, fps=24)
            # Clip B: imported 5:4 aspect (80x64) @ 30fps, 60 timeline-24fps frames (=75 frames @ 30fps), trimmed [4, 44) -> V_B = 40
            _write_border_marker_mp4(os.path.join(folder, "imp_b.mp4"), 75, 80, 64, fps=30)

            tl_doc = document(
                [
                    box("a", 60, trim_in=6, trim_out=56),
                    box("b", 60, cut=True, imported=True, trim_in=4, trim_out=44),
                ],
                requires=["join-bridges-1"],
                bridges=[{
                    "before": "b",
                    "mode": "edit",
                    "left": 18,
                    "right": 19,
                    "seed": 7,
                    "prompt": "Whip pan across the cut.",
                    "audio_mode": "keep_original",
                }],
            )
            parsed = rules.parse(json.dumps(tl_doc))
            seg_a = {
                "index": 1, "stem": "seg_a", "frames": 60, "context_frames": 0, "played": 60,
                "timeline": {"box": "a"},
                "video": {"file": "seg_a.mp4", "fps": 24, "width": 64, "height": 36, "frames": 60, "color_space": "sRGB"},
            }
            seg_b = {
                "index": 2, "stem": "imp_b", "frames": 60, "context_frames": 0, "played": 60, "imported": True,
                "timeline": {"box": "b", "imported": True},
                "video": {"file": "imp_b.mp4", "fps": 30, "width": 80, "height": 64, "frames": 75, "color_space": "sRGB"},
            }
            br_entry = {
                "box": "b", "stem": "bridge@b", "frames": 39, "context_frames": 0,
                "trim_start_frames": 1, "played": 37,
                "timeline": {"bridge": "b", "mode": "edit", "left": 18, "right": 19,
                             "audio_mode": "keep_original", "played": 37, "trim_start_frames": 1},
                "video": {"file": "bridge@b.mp4", "fps": 24, "width": 64, "height": 32, "frames": 37, "color_space": "sRGB"},
            }
            manifest = {"segments": [seg_a, seg_b], "bridges": [br_entry]}

            # Anchor A: A[trim_in + V_A - left - 1] = A[6 + 50 - 18 - 1] = A[37]
            vis_idx_a = 50 - 18 - 1  # 31
            frame_a = timeline_node._extract_visible_frame_srgb(folder, parsed, manifest, 0, vis_idx_a, 64, 32)
            self.assertEqual(tuple(frame_a.shape), (1, 32, 64, 3))
            got_a = (frame_a[0].mean(dim=(0, 1)) * 255.0).tolist()
            exp_a = a_colors[6 + vis_idx_a]
            for c in range(3):
                self.assertAlmostEqual(got_a[c], exp_a[c], delta=5.0)

            # Anchor B: B[trim_in + right] = B[4 + 19] = B[23] stretched (crop="disabled") to 64x32
            vis_idx_b = 19
            frame_b = timeline_node._extract_visible_frame_srgb(folder, parsed, manifest, 1, vis_idx_b, 64, 32)
            self.assertEqual(tuple(frame_b.shape), (1, 32, 64, 3))
            # Top strip MUST still be bright green (proves crop="disabled" stretch, NOT center-crop!)
            top_rgb = (frame_b[0, :3, :, :].mean(dim=(0, 1)) * 255.0).tolist()
            self.assertGreater(top_rgb[1], 180.0, f"expected stretched green border strip, got {top_rgb}")
            # Center red channel corresponds to 30fps source pick for 24fps frame 23 (pick ~= 28 or 29 -> red ~ 160-170)
            mid_r = float(frame_b[0, 12:20, 20:44, 0].mean() * 255.0)
            src_pick_23 = int((Fraction(23) + Fraction(1, 2)) * Fraction(30) / Fraction(24))
            exp_mid_r = min(255, src_pick_23 * 5 + 20)
            self.assertAlmostEqual(mid_r, exp_mid_r, delta=8.0)

            # ordered_parts + audio_parts(timeline=parsed) exact trim ownership
            ordered = nodes.ordered_parts(manifest, spliced=[br_entry], timeline=parsed)
            self.assertEqual(
                [(e.get("box") or e["timeline"]["box"], first, count, ins) for e, first, count, ins in ordered],
                [("a", 6, 32, False), ("b", 0, 37, False), ("b", 23, 21, False)],
            )
            ap = nodes.audio_parts(manifest, ordered, timeline=parsed)
            self.assertEqual(ap, [
                {"frames": 32, "coverage": [{"box": "a", "first": 6, "frames": 32}]},
                {"frames": 37, "coverage": [
                    {"box": "a", "first": 38, "frames": 18},
                    {"box": "b", "first": 4, "frames": 19},
                ]},
                {"frames": 21, "coverage": [{"box": "b", "first": 23, "frames": 21}]},
            ])

    def test_ordered_parts_edit_with_loop_trim(self):
        """Review Focus #2: zero-time edit before loop_to_start last clip keeps delta=0 minus 1 wrap frame; bypass restores A|B."""
        tl_doc = document(
            [box("a", 50), box("b", 40, cut=True, loop_to_start=True)],
            requires=["join-bridges-1"],
            bridges=[{
                "before": "b",
                "mode": "edit",
                "left": 18,
                "right": 19,
                "seed": 3,
                "prompt": "Pan right.",
                "audio_mode": "keep_original",
            }],
        )
        parsed = rules.parse(json.dumps(tl_doc))
        seg_a = {"index": 1, "stem": "a", "frames": 50, "context_frames": 0, "played": 50, "timeline": {"box": "a"}}
        seg_b = {"index": 2, "stem": "b", "frames": 40, "context_frames": 0, "played": 40, "timeline": {"box": "b"}}
        br = {
            "box": "b", "stem": "bridge@b", "frames": 39, "context_frames": 0,
            "trim_start_frames": 1, "played": 37,
            "timeline": {"bridge": "b", "mode": "edit", "left": 18, "right": 19, "audio_mode": "keep_original", "played": 37},
        }
        manifest = {"segments": [seg_a, seg_b], "bridges": [br]}

        ordered = nodes.ordered_parts(manifest, spliced=[br], timeline=parsed, loop_trim=True)
        total = sum(count for _, _, count, _ in ordered)
        self.assertEqual(total, 50 + 40 - 1)
        # Last part (Clip B surviving tail) loses 1 wrap frame: 40 - 19 - 1 = 20
        self.assertEqual(ordered[-1][2], 20)

        # Bypassed: spliced=[] restores untouched A|B with total 89 frames
        ordered_bypass = nodes.ordered_parts(manifest, spliced=[], timeline=parsed, loop_trim=True)
        self.assertEqual(sum(count for _, _, count, _ in ordered_bypass), 89)
        self.assertEqual(len(ordered_bypass), 2)

    def test_generated_audio_keep_original_vs_regenerate(self):
        sr = 8000
        with tempfile.TemporaryDirectory() as folder:
            seg_a = {"index": 1, "stem": "a", "frames": 50, "context_frames": 0, "played": 50,
                     "audio_sample_rate": sr, "timeline": {"box": "a"}}
            seg_b = {"index": 2, "stem": "b", "frames": 40, "context_frames": 0, "played": 40,
                     "audio_sample_rate": sr, "timeline": {"box": "b"}}
            store.save_segment(folder, seg_a, torch.zeros(1, 24, 1, 1, 1), torch.zeros(1, 1),
                               torch.full((2, timing.sample_at_frame(50, sr)), 0.2))
            store.save_segment(folder, seg_b, torch.zeros(1, 24, 1, 1, 1), torch.zeros(1, 1),
                               torch.full((2, timing.sample_at_frame(40, sr)), 0.6))

            br_wave = torch.full((2, timing.sample_at_frame(39, sr)), -0.5)
            br_wave[:, :timing.sample_at_frame(1, sr)] = -0.95  # trimmed start frame
            br_wave[:, timing.sample_at_frame(38, sr):] = -0.95  # trimmed end frame

            for audio_mode in ("keep_original", "regenerate"):
                with self.subTest(audio_mode=audio_mode):
                    br = {
                        "box": "b", "stem": f"bridge_{audio_mode}", "frames": 39, "context_frames": 0,
                        "trim_start_frames": 1, "played": 37, "audio_sample_rate": sr,
                        "timeline": {"bridge": "b", "mode": "edit", "left": 18, "right": 19,
                                     "audio_mode": audio_mode, "played": 37, "trim_start_frames": 1},
                    }
                    store.save_segment(folder, br, torch.zeros(1, 24, 1, 1, 1), torch.zeros(1, 1), br_wave)
                    manifest = {"segments": [seg_a, seg_b], "bridges": [br]}
                    ordered = nodes.ordered_parts(manifest, spliced=[br])
                    wave, out_sr = nodes._generated_audio(folder, ordered)
                    self.assertEqual(out_sr, sr)
                    self.assertEqual(wave.shape[1], timing.sample_at_frame(90, sr))

                    # Sample strictly inside A's replaced tail (frame 40) and B's replaced head (frame 60)
                    s_a_tail = timing.sample_at_frame(40, sr)
                    s_b_head = timing.sample_at_frame(60, sr)
                    if audio_mode == "keep_original":
                        self.assertAlmostEqual(float(wave[:, s_a_tail:s_a_tail + 200].mean()), 0.2, delta=0.02)
                        self.assertAlmostEqual(float(wave[:, s_b_head:s_b_head + 200].mean()), 0.6, delta=0.02)
                    else:
                        s_br0 = timing.sample_at_frame(32, sr)
                        s_br_end = timing.sample_at_frame(69, sr)
                        self.assertAlmostEqual(float(wave[:, s_br0:s_br0 + 200].mean()), -0.5, delta=0.02)
                        self.assertAlmostEqual(float(wave[:, s_a_tail:s_a_tail + 200].mean()), -0.5, delta=0.02)
                        self.assertAlmostEqual(float(wave[:, s_b_head:s_b_head + 200].mean()), -0.5, delta=0.02)
                        # Interior delivered bridge [s_br0 : s_br_end - fade] must never contain -0.95 from frame 0 or frame 38
                        self.assertGreater(float(wave[:, s_br0:s_br_end - 200].min()), -0.60)

    def test_track_output_edit_list_keep_original_vs_regenerate(self):
        """Review Focus #5: multi-track edit bridge splicing, output_spans=0 delta, keep_original vs regenerate audio."""
        sr = 8000
        for audio_mode in ("keep_original", "regenerate"):
            with self.subTest(audio_mode=audio_mode), tempfile.TemporaryDirectory() as folder:
                tl_raw = {
                    "version": 1,
                    "requires": [tracks.FEATURE, "join-bridges-1"],
                    "tracks": [
                        {"id": "v1", "type": "video", "name": "Video 1"},
                        {"id": "v2", "type": "video", "name": "Video 2"},
                    ],
                    "boxes": [
                        {"id": "A", "track": "v1", "start": 0, "frames": 60, "exact": True, "cut": True, "prompt": "A."},
                        {"id": "B", "track": "v1", "start": 60, "frames": 60, "exact": True, "cut": True, "prompt": "B."},
                        {"id": "C", "track": "v2", "start": 0, "frames": 15, "exact": True, "cut": True, "prompt": "C."},
                    ],
                    "bridges": [
                        {
                            "before": "B", "mode": "edit", "left": 18, "right": 19, "seed": 5,
                            "prompt": "Pan right.", "audio_mode": audio_mode,
                        },
                    ],
                }
                parsed = rules.parse(json.dumps(tl_raw))
                # output_spans must add 0 frames for zero-time edit (and also 0 for bypassed flf2va)
                spans_doc = tracks.document(parsed)
                spans_with_bypass = {
                    **spans_doc,
                    "bridges": [*spans_doc["bridges"], {"before": "B", "mode": "flf2va", "frames": 37, "bypass": True}],
                }
                out_spans = tracks.output_spans(spans_with_bypass)
                self.assertEqual(out_spans, [{"start": 0, "end": 120, "outputStart": 0, "outputEnd": 120, "bridgeId": None}])

                entries = []
                for idx, (cid, cnt, ch, aval) in enumerate([("A", 60, 0, 0.2), ("B", 60, 2, 0.6), ("C", 15, 1, 0.1)], 1):
                    img = torch.zeros(cnt, 32, 48, 3)
                    img[:, :, :, ch] = 0.7
                    media.write_segment_video(os.path.join(folder, f"{cid}.mp4"), img, 24, 16)
                    e = {
                        "index": idx, "stem": cid, "frames": cnt, "context_frames": 0, "played": cnt,
                        "audio_sample_rate": sr, "timeline": {"box": cid},
                        "video": {"file": f"{cid}.mp4", "fps": 24, "frames": cnt},
                    }
                    store.save_segment(folder, e, torch.zeros(1, 24, 1, 1, 1), torch.zeros(1, 1),
                                       torch.full((2, timing.sample_at_frame(cnt, sr)), aval))
                    entries.append(e)

                br_img = torch.zeros(37, 32, 48, 3)
                br_img[:, :, :, 0] = 0.8
                br_img[:, :, :, 1] = 0.8  # bright yellow bridge frames
                media.write_segment_video(os.path.join(folder, "bridge@B.mp4"), br_img, 24, 16)
                br_wave = torch.full((2, timing.sample_at_frame(39, sr)), -0.5)
                br_wave[:, :timing.sample_at_frame(1, sr)] = -0.95
                br_wave[:, timing.sample_at_frame(38, sr):] = -0.95
                br_entry = {
                    "box": "B", "stem": "bridge@B", "frames": 39, "context_frames": 0,
                    "trim_start_frames": 1, "played": 37, "audio_sample_rate": sr,
                    "timeline": {"bridge": "B", "mode": "edit", "left": 18, "right": 19,
                                 "audio_mode": audio_mode, "played": 37, "trim_start_frames": 1},
                    "video": {"file": "bridge@B.mp4", "fps": 24, "frames": 37},
                }
                store.save_segment(folder, br_entry, torch.zeros(1, 24, 1, 1, 1), torch.zeros(1, 1), br_wave)
                manifest = {"segments": entries, "bridges": [br_entry]}

                el = track_output.edit_list(parsed, manifest)
                self.assertEqual(el[-1]["outputEnd"], 120)
                br_rows = [r for r in el if r["bridgeId"] == "B"]
                self.assertEqual(br_rows[0]["start"], 42)
                self.assertEqual(br_rows[-1]["end"], 79)
                self.assertEqual(br_rows[0]["sources"], [{"id": "bridge:B", "first": 0, "weight": 1}])
                if audio_mode == "keep_original":
                    self.assertEqual([(r["start"], r["end"], r["sound"]) for r in br_rows],
                                     [(42, 60, "A"), (60, 79, "B")])
                else:
                    self.assertEqual([(r["start"], r["end"], r["sound"]) for r in br_rows],
                                     [(42, 79, "bridge:B")])

                rec, note = track_output.build(folder, "trk", parsed, manifest, 16, "full")
                self.assertIsNotNone(rec, note)
                self.assertEqual(rec["frames"], 120)
                dec_wave = _decode_mp4_audio(os.path.join(folder, rec["file"]), sr=sr)
                # Check midpoint of A's replaced tail (~frame 50 -> 2.08s) and B's replaced head (~frame 70 -> 2.92s)
                s50 = timing.sample_at_frame(50, sr)
                s70 = timing.sample_at_frame(70, sr)
                if audio_mode == "keep_original":
                    self.assertAlmostEqual(float(dec_wave[:, s50:s50 + 300].mean()), 0.2, delta=0.05)
                    self.assertAlmostEqual(float(dec_wave[:, s70:s70 + 300].mean()), 0.6, delta=0.05)
                else:
                    s_br0 = timing.sample_at_frame(42, sr)
                    s_br_end = timing.sample_at_frame(79, sr)
                    self.assertAlmostEqual(float(dec_wave[:, s_br0:s_br0 + 250].mean()), -0.5, delta=0.06)
                    self.assertAlmostEqual(float(dec_wave[:, s50:s50 + 300].mean()), -0.5, delta=0.05)
                    self.assertAlmostEqual(float(dec_wave[:, s70:s70 + 300].mean()), -0.5, delta=0.05)
                    self.assertGreater(float(dec_wave[:, s_br0 + 60:s_br_end - 250].min()), -0.65)

    def test_resolve_edit_audio_pin_three_tier_precedence(self):
        sr = 8000
        with tempfile.TemporaryDirectory() as folder:
            seg_a = {"index": 1, "stem": "a", "frames": 50, "context_frames": 0, "played": 50,
                     "audio_sample_rate": sr, "timeline": {"box": "a"}}
            seg_b = {"index": 2, "stem": "b", "frames": 50, "context_frames": 0, "played": 50,
                     "audio_sample_rate": sr, "timeline": {"box": "b"}}
            store.save_segment(folder, seg_a, torch.zeros(1, 24, 1, 1, 1), torch.zeros(1, 1),
                               torch.full((2, timing.sample_at_frame(50, sr)), 0.15))
            store.save_segment(folder, seg_b, torch.zeros(1, 24, 1, 1, 1), torch.zeros(1, 1),
                               torch.full((2, timing.sample_at_frame(50, sr)), 0.55))
            manifest = {"segments": [seg_a, seg_b], "bridges": []}

            bgm_file = {"type": "input", "subfolder": "", "filename": "bgm.wav"}
            locked_file = {"type": "input", "subfolder": "", "filename": "locked.wav"}
            pin_file = {"type": "input", "subfolder": "", "filename": "pin.wav"}
            fake_files = {
                "bgm.wav": {"waveform": torch.full((1, 2, sr * 5), 0.9), "sample_rate": sr},
                "locked.wav": {"waveform": torch.full((1, 2, sr * 5), -0.4), "sample_rate": sr},
                "pin.wav": {"waveform": torch.full((1, 2, sr * 5), 0.75), "sample_rate": sr},
            }

            br_dict = {"before": "b", "mode": "edit", "left": 18, "right": 19, "seed": 1,
                       "prompt": "Pan.", "audio_mode": "keep_original"}

            def _fake_read(f):
                return fake_files[f["filename"]]

            def _fake_path(f):
                p = os.path.join(folder, f["filename"])
                if not os.path.exists(p):
                    Path(p).write_bytes(b"RIFF")
                return p

            with mock.patch("h3_continuity.audio_tracks.read", side_effect=_fake_read), \
                 mock.patch("h3_continuity.audio_tracks.file_path", side_effect=_fake_path):
                # Without overlapping dialogue or locked/pinned track, do NOT freeze discontinuous A|B clip audio
                tl_bgm_nodlg = parse(
                    [box("a", 50), box("b", 50, cut=True)],
                    requires=["join-bridges-1"],
                    bridges=[br_dict],
                    audio_clips=[clip("audio1", start=0.0, duration=4.0, file=bgm_file, in_full_video=True, locked=False)],
                )
                pin_none, dig_none = timeline_node._resolve_edit_audio_pin(
                    folder, tl_bgm_nodlg, manifest, tl_bgm_nodlg.bridges[0], 0, 1, 39, {}, pin_target_audio=False
                )
                self.assertIsNone(pin_none)
                self.assertIsNone(dig_none)

                # Tier 3 fallback WITH inline speech (<d>...</d>) or overlapping dialogue cue: pins spliced A/B waveforms with digest=None
                tl_bgm = parse(
                    [box("a", 50, prompt="She says <d>Wait right here.</d>"), box("b", 50, cut=True)],
                    requires=["join-bridges-1"],
                    bridges=[br_dict],
                    audio_clips=[clip("audio1", start=0.0, duration=4.0, file=bgm_file, in_full_video=True, locked=False)],
                )
                pin3, dig3 = timeline_node._resolve_edit_audio_pin(
                    folder, tl_bgm, manifest, tl_bgm.bridges[0], 0, 1, 39, {}, pin_target_audio=False
                )
                self.assertIsNotNone(pin3)
                self.assertIsNone(dig3)
                w3 = pin3["waveform"][0]
                self.assertAlmostEqual(float(w3[:, :timing.sample_at_frame(10, sr)].mean()), 0.15, delta=0.03)
                self.assertAlmostEqual(float(w3[:, timing.sample_at_frame(26, sr):timing.sample_at_frame(36, sr)].mean()), 0.55, delta=0.03)

                # Tier 2: locked in_full_video track overrides Tier 3 and produces non-None digest
                tl_locked = parse(
                    [box("a", 50), box("b", 50, cut=True)],
                    requires=["join-bridges-1"],
                    bridges=[br_dict],
                    audio_clips=[clip("audio1", start=0.0, duration=4.0, file=locked_file, in_full_video=True, locked=True)],
                )
                pin2, dig2 = timeline_node._resolve_edit_audio_pin(
                    folder, tl_locked, manifest, tl_locked.bridges[0], 0, 1, 39, {}, pin_target_audio=False
                )
                self.assertIsNotNone(pin2)
                self.assertIsNotNone(dig2)
                self.assertAlmostEqual(float(pin2["waveform"].mean()), -0.4, delta=0.02)

                # Tier 1: pin_target_audio=True lane overrides Tier 2 locked track
                tl_p1 = parse(
                    [box("a", 50), box("b", 50, cut=True)],
                    requires=["join-bridges-1"],
                    bridges=[br_dict],
                    audio_clips=[
                        clip("audio1", start=0.0, duration=4.0, file=pin_file, in_full_video=False, locked=False),
                        clip("audio2", start=0.0, duration=4.0, file=locked_file, in_full_video=True, locked=True),
                    ],
                )
                pin1, dig1 = timeline_node._resolve_edit_audio_pin(
                    folder, tl_p1, manifest, tl_p1.bridges[0], 0, 1, 39, {}, pin_target_audio=True
                )
                self.assertIsNotNone(pin1)
                self.assertIsNotNone(dig1)
                self.assertAlmostEqual(float(pin1["waveform"].mean()), 0.75, delta=0.02)

    def test_render_flf2va_bridge_dispatch_and_status_fields(self):
        sr = 8000
        with tempfile.TemporaryDirectory() as folder:
            a_cols = _write_indexed_mp4(os.path.join(folder, "a.mp4"), 50, 64, 32, fps=24)
            b_cols = _write_indexed_mp4(os.path.join(folder, "b.mp4"), 50, 64, 32, fps=24)
            seg_a = {"index": 1, "stem": "a", "frames": 50, "context_frames": 0, "played": 50,
                     "audio_sample_rate": sr, "timeline": {"box": "a"},
                     "video": {"file": "a.mp4", "fps": 24, "width": 64, "height": 32, "frames": 50, "color_space": "sRGB"}}
            seg_b = {"index": 2, "stem": "b", "frames": 50, "context_frames": 0, "played": 50,
                     "audio_sample_rate": sr, "timeline": {"box": "b"},
                     "video": {"file": "b.mp4", "fps": 24, "width": 64, "height": 32, "frames": 50, "color_space": "sRGB"}}
            store.save_segment(folder, seg_a, torch.zeros(1, 24, 1, 2, 4), torch.zeros(1, 32, 2, 10),
                               torch.full((2, timing.sample_at_frame(50, sr)), 0.2))
            store.save_segment(folder, seg_b, torch.zeros(1, 24, 1, 2, 4), torch.zeros(1, 32, 2, 10),
                               torch.full((2, timing.sample_at_frame(50, sr)), 0.6))
            manifest = {"segments": [seg_a, seg_b], "bridges": []}
            by_index = {1: seg_a, 2: seg_b}
            known = {"width": 64, "height": 32, "context_frames": 22, "carry_audio": True, "audio_context_frames": 0}
            fake_audio_vae = SimpleNamespace(audio_sample_rate=sr)

            for mode, extra, a_prompt, exp_a_idx, exp_b_idx, exp_pin in [
                ("flf2va", {"frames": 37}, "", 49, 0, False),
                ("edit", {"left": 18, "right": 19, "audio_mode": "keep_original"}, "", 50 - 18 - 1, 19, False),
                ("edit", {"left": 18, "right": 19, "audio_mode": "keep_original"}, "She speaks <d>Stay.</d>", 50 - 18 - 1, 19, True),
                ("edit", {"left": 18, "right": 19, "audio_mode": "regenerate"}, "She speaks <d>Stay.</d>", 50 - 18 - 1, 19, False),
            ]:
                with self.subTest(mode=mode, extra=extra, has_speech=bool(a_prompt)):
                    br_spec = {"before": "b", "mode": mode, "seed": 9, "prompt": "Whip pan.", **extra}
                    parsed = parse(
                        [box("a", 50, prompt=a_prompt, exact=True), box("b", 50, cut=True, exact=True)],
                        requires=["join-bridges-1"],
                        bridges=[br_spec],
                    )
                    state = bridges.states(folder, parsed, manifest, {0, 1}, known)[0]
                    captured = {}

                    def _fake_encode(plan_arg, *args, **kwargs):
                        captured["plan"] = plan_arg
                        captured["images"] = args[6] if len(args) > 6 else kwargs.get("images")
                        captured["endpoints"] = kwargs.get("endpoint_images")
                        return ([["pos", {}]], _make_fake_nested_latent(plan_arg.generated, 2, 4))

                    pin_mock = mock.Mock(side_effect=lambda lat, aud, avae, **kw: {**lat, "_pinned": True})
                    with mock.patch("h3_continuity.conditioning.encode", side_effect=_fake_encode), \
                         mock.patch("h3_continuity.latents.pin_target_audio", pin_mock), \
                         mock.patch("h3_continuity.timeline_node._status", return_value={}):
                        out = timeline_node.H3C_Timeline.bridge(
                            state, parsed, "seq", folder, manifest, by_index, lambda i, e: True,
                            known, True, object(), object(), fake_audio_vae, "match", None,
                        )
                    _, _, latent, segment, seed, prompt_out, info = out.args
                    self.assertEqual(captured["plan"].frames, 39)
                    self.assertEqual(captured["plan"].generated, 39)
                    self.assertEqual(captured["plan"].carried, 0)
                    self.assertEqual(segment.context_frames, 0)
                    self.assertEqual(segment.timeline["played"], 37)
                    self.assertEqual(segment.timeline["trim_start_frames"], 1)
                    self.assertEqual(segment.timeline["mode"], mode)
                    self.assertEqual(pin_mock.called, exp_pin)

                    if mode == "edit":
                        self.assertEqual(captured["plan"].slots.mode, "ref2va")
                        self.assertEqual(captured["plan"].slots.video_inputs, ["video1", "video2"])
                        self.assertIn("Ref2VA", info)
                        v1 = captured["images"]["video1"]
                        v2 = captured["images"]["video2"]
                        self.assertEqual(tuple(v1.shape), (5, 32, 64, 3))
                        self.assertEqual(tuple(v2.shape), (5, 32, 64, 3))
                        # <Video 1> holds surviving 5f A[27..31] ending at anchor A[31]; <Video 2> holds surviving 5f B[19..23] starting at anchor B[19]
                        for idx_in_vid, exp_rgb in [(0, a_cols[27]), (4, a_cols[31])]:
                            got_rgb = (v1[idx_in_vid].mean(dim=(0, 1)) * 255.0).tolist()
                            for c in range(3):
                                self.assertAlmostEqual(got_rgb[c], exp_rgb[c], delta=5.0)
                        for idx_in_vid, exp_rgb in [(0, b_cols[19]), (4, b_cols[23])]:
                            got_rgb = (v2[idx_in_vid].mean(dim=(0, 1)) * 255.0).tolist()
                            for c in range(3):
                                self.assertAlmostEqual(got_rgb[c], exp_rgb[c], delta=5.0)
                    else:
                        self.assertEqual(captured["plan"].slots.mode, "flf2va")
                        self.assertEqual(captured["plan"].slots.video_inputs, [])
                        self.assertEqual(captured["images"], {})

                    first_ep = (captured["endpoints"]["first"][0].mean(dim=(0, 1)) * 255.0).tolist()
                    last_ep = (captured["endpoints"]["last"][0].mean(dim=(0, 1)) * 255.0).tolist()
                    for c in range(3):
                        self.assertAlmostEqual(first_ep[c], a_cols[exp_a_idx][c], delta=5.0)
                        self.assertAlmostEqual(last_ep[c], b_cols[exp_b_idx][c], delta=5.0)

            # _bridge_item must expose mode, bypass, left/right, audio_mode, dialogue_warnings
            parsed_warn = parse(
                [box("a", 50, exact=True), box("b", 50, cut=True, exact=True)],
                requires=["join-bridges-1"],
                audio_clips=[clip("audio1", start=0.0, source_start=0.0, duration=5.0, locked=True, in_full_video=True)],
                bridges=[{"before": "b", "mode": "edit", "left": 18, "right": 19, "seed": 2,
                          "prompt": "Pan.", "audio_mode": "keep_original", "bypass": True}],
                dialogue={"version": 1, "cues": [cue("c1", start=1.5, end=2.5, portrayal="on_screen")]},
            )
            st_warn = bridges.states(folder, parsed_warn, manifest, {0, 1}, known)[0]
            item = timeline_node._bridge_item("seq", st_warn)
            self.assertEqual(item["mode"], "edit")
            self.assertTrue(item["bypass"])
            self.assertEqual(item["left"], 18)
            self.assertEqual(item["right"], 19)
            self.assertEqual(item["audio_mode"], "keep_original")
            self.assertEqual(len(item["dialogue_warnings"]), 1)
            self.assertEqual(item["dialogue_warnings"][0]["kind"], "dialogue_keep_original")

    def test_story_bridge_draft_mode_and_camera_params(self):
        with tempfile.TemporaryDirectory() as folder:
            _write_indexed_mp4(os.path.join(folder, "a.mp4"), 50, 64, 36, fps=24)
            _write_indexed_mp4(os.path.join(folder, "b.mp4"), 50, 64, 36, fps=24)
            seg_a = {"index": 1, "stem": "a", "frames": 50, "context_frames": 0, "played": 50,
                     "timeline": {"box": "a"},
                     "video": {"file": "a.mp4", "fps": 24, "width": 64, "height": 36, "frames": 50}}
            seg_b = {"index": 2, "stem": "b", "frames": 50, "context_frames": 0, "played": 50,
                     "timeline": {"box": "b"},
                     "video": {"file": "b.mp4", "fps": 24, "width": 64, "height": 36, "frames": 50}}
            manifest = {"segments": [seg_a, seg_b], "bridges": []}
            tl_doc = document(
                [box("a", 50, prompt="Dark bar."), box("b", 50, cut=True, prompt="Bright kitchen.")],
                requires=["join-bridges-1"],
                bridges=[{"before": "b", "mode": "edit", "left": 18, "right": 19, "seed": 5, "prompt": ""}],
            )

            seen_calls = []

            async def _fake_backend(system, user, images, **kwargs):
                seen_calls.append({"system": system, "user": user, "images": images})
                return json.dumps({
                    "prompt": "Edit <Video 1> and @image1 sweeping cleanly right into the warm kitchen.",
                    "note": "Fast whip pan right across the cut.",
                })

            with mock.patch("h3_continuity.story_writer._resolve_sequence_folder", return_value=("seq", folder, manifest)), \
                 mock.patch("h3_continuity.story_writer._call_backend", side_effect=_fake_backend), \
                 mock.patch("h3_continuity.story_writer.folder_paths.is_within_directory", return_value=True):
                res = asyncio.run(story_writer.draft_bridge_prompt(
                    tl_doc,
                    "a",
                    "b",
                    bridge_mode="edit",
                    left_frames=18,
                    right_frames=19,
                    camera={"movement_id": "move-whip-pan", "variant_id": "whip-right",
                            "movement": "Whip Pan", "direction": "right", "speed": "fast", "amplitude": "large"},
                    seam_mode="motion_blur",
                    audio_mode="keep_original",
                ))
                self.assertTrue(res["ok"])
                # Keyframes for edit MUST anchor on A[V_A - left - 1] = 31 and B[right] = 19
                self.assertIn(31, res["keyframes"]["before"])
                self.assertIn(19, res["keyframes"]["after"])
                # Output must strip <Video 1> and @image1
                self.assertNotIn("<Video 1>", res["prompt"])
                self.assertNotIn("@image1", res["prompt"])
                # System/user instructions for edit must describe Ref2VA cut removal, forbid <Video 1> & screen-FX, and include camera/seam/audio
                sys_prompt = seen_calls[-1]["system"]
                usr_prompt = seen_calls[-1]["user"]
                self.assertIn("Ref2VA", sys_prompt)
                self.assertIn("hard cut", sys_prompt.lower())
                self.assertIn("<Video 1>", sys_prompt)
                self.assertIn("lens flare", sys_prompt.lower())
                self.assertIn("whip pan", usr_prompt.lower())
                self.assertIn("motion_blur", usr_prompt)
                self.assertIn("keep_original", usr_prompt)

                # Route handler forwards all new params and rejects invalid bridge_mode with 400
                body = {
                    "timeline": tl_doc,
                    "before_box_id": "a",
                    "after_box_id": "b",
                    "bridge_mode": "flf2va",
                    "bridge_frames": 37,
                    "camera": {"movement": "Dolly In", "speed": "slow"},
                    "seam_mode": "rack_focus",
                    "audio_mode": "regenerate",
                }
                resp = asyncio.run(routes.story_bridge_draft(_FakeRequest(body)))
                self.assertEqual(resp.status, 200)
                data = json.loads(resp.text)
                self.assertTrue(data["ok"])
                # For flf2va, system prompt still references Picture 1 / Picture 2 and keyframes include A[49] and B[0]
                self.assertIn("Picture 1", seen_calls[-1]["system"])
                self.assertIn("Picture 2", seen_calls[-1]["system"])
                self.assertIn(49, data["keyframes"]["before"])
                self.assertIn(0, data["keyframes"]["after"])

                bad_resp = asyncio.run(routes.story_bridge_draft(_FakeRequest({**body, "bridge_mode": "invalid"})))
                self.assertEqual(bad_resp.status, 400)

    def test_sequence_seconds_excludes_zero_time_edit_bridges(self):
        """Fix #3: store.sequence_seconds() must NOT add zero-time edit bridge frames."""
        manifest = {
            "segments": [
                {"index": 1, "frames": 50, "context_frames": 0, "played": 50},
                {"index": 2, "frames": 50, "context_frames": 0, "played": 50},
                {"index": 3, "frames": 50, "context_frames": 0, "played": 50},
            ],
        }
        edit_br = {"box": "b", "frames": 39, "context_frames": 0, "played": 37, "timeline": {"mode": "edit", "left": 18, "right": 19}}
        flf_br = {"box": "c", "frames": 22, "context_frames": 0, "played": 20, "timeline": {"mode": "flf2va"}}
        self.assertAlmostEqual(store.sequence_seconds(manifest, [edit_br]), 150 / 24.0, places=6)
        self.assertAlmostEqual(store.sequence_seconds(manifest, [edit_br, flf_br]), (150 + 20) / 24.0, places=6)

    def test_track_output_edit_list_rejects_stale_widened_and_mode_switched_takes(self):
        """Fix #4: stale, widened, or mode-switched takes must fall back cleanly to the original cut."""
        with tempfile.TemporaryDirectory() as folder:
            tl_raw = {
                "version": 1,
                "requires": [tracks.FEATURE, "join-bridges-1"],
                "tracks": [{"id": "v1", "type": "video", "name": "Video 1"}],
                "boxes": [
                    {"id": "A", "track": "v1", "start": 0, "frames": 60, "exact": True, "cut": True, "prompt": "A."},
                    {"id": "B", "track": "v1", "start": 60, "frames": 60, "exact": True, "cut": True, "prompt": "B."},
                ],
                "bridges": [
                    {"before": "B", "mode": "edit", "left": 18, "right": 19, "seed": 5, "prompt": "Pan right."},
                ],
            }
            parsed = rules.parse(json.dumps(tl_raw))
            entries = []
            for idx, (cid, ch) in enumerate([("A", 0), ("B", 2)], 1):
                img = torch.zeros(60, 32, 48, 3)
                img[:, :, :, ch] = 0.7
                media.write_segment_video(os.path.join(folder, f"{cid}.mp4"), img, 24, 16)
                entries.append({
                    "index": idx, "stem": cid, "frames": 60, "context_frames": 0, "played": 60,
                    "timeline": {"box": cid}, "video": {"file": f"{cid}.mp4", "fps": 24, "frames": 60},
                })
            # 1) Widened bridge: timeline wants 18+19=37f, manifest has older 10+10=20f take
            media.write_segment_video(os.path.join(folder, "bridge@B.mp4"), torch.zeros(20, 32, 48, 3), 24, 16)
            widened_br = {
                "box": "B", "stem": "bridge@B", "frames": 22, "context_frames": 0, "trim_start_frames": 1, "played": 20,
                "timeline": {"bridge": "B", "mode": "edit", "left": 10, "right": 10, "played": 20},
                "video": {"file": "bridge@B.mp4", "fps": 24, "frames": 20},
            }
            m_widened = {"segments": entries, "bridges": [widened_br]}
            el_widened = track_output.edit_list(parsed, m_widened)
            self.assertEqual([r["bridgeId"] for r in el_widened], [None, None])
            rec, note = track_output.build(folder, "trk", parsed, m_widened, 16, "full")
            self.assertIsNotNone(rec, note)
            self.assertEqual(rec["frames"], 120)

            # 2) Mode-switched stale flf2va take with equal length (37f)
            flf_br = {
                "box": "B", "stem": "bridge@B", "frames": 39, "context_frames": 0, "trim_start_frames": 1, "played": 37,
                "timeline": {"bridge": "B", "mode": "flf2va", "played": 37},
                "video": {"file": "bridge@B.mp4", "fps": 24, "frames": 37},
            }
            el_flf = track_output.edit_list(parsed, {"segments": entries, "bridges": [flf_br]})
            self.assertEqual([r["bridgeId"] for r in el_flf], [None, None])

            # 3) Stale layout hash on matching-length edit take
            stale_br = {
                "box": "B", "stem": "bridge@B", "frames": 39, "context_frames": 0, "trim_start_frames": 1, "played": 37,
                "timeline": {"bridge": "B", "mode": "edit", "left": 18, "right": 19, "layout": "outdated-digest", "played": 37},
                "video": {"file": "bridge@B.mp4", "fps": 24, "frames": 37},
            }
            el_stale = track_output.edit_list(parsed, {"segments": entries, "bridges": [stale_br]})
            self.assertEqual([r["bridgeId"] for r in el_stale], [None, None])

            # 4) Explicit active_bridges exclusion (e.g. stale edge_digest computed by caller)
            current_br = {
                "box": "B", "stem": "bridge@B", "frames": 39, "context_frames": 0, "trim_start_frames": 1, "played": 37,
                "timeline": {
                    "bridge": "B", "mode": "edit", "left": 18, "right": 19,
                    "layout": bridges.layout(parsed, parsed.bridges[0]), "played": 37,
                },
                "video": {"file": "bridge@B.mp4", "fps": 24, "frames": 37},
            }
            el_excl = track_output.edit_list(parsed, {"segments": entries, "bridges": [current_br]}, active_bridges=set())
            self.assertEqual([r["bridgeId"] for r in el_excl], [None, None])

    def test_defer_audio_background_threads_manifest_and_timeline(self):
        """Fix #10: defer_audio=True background full-video path matches sync _generated_audio with manifest+timeline."""
        sr = 8000
        with tempfile.TemporaryDirectory() as folder:
            _write_indexed_mp4(os.path.join(folder, "a.mp4"), 60, 48, 32, fps=24)
            _write_indexed_mp4(os.path.join(folder, "b.mp4"), 60, 48, 32, fps=24)
            _write_indexed_mp4(os.path.join(folder, "bridge@b.mp4"), 37, 48, 32, fps=24)
            seg_a = {"index": 1, "stem": "a", "frames": 60, "context_frames": 0, "played": 60,
                     "audio_sample_rate": sr, "timeline": {"box": "a"},
                     "video": {"file": "a.mp4", "fps": 24, "width": 48, "height": 32, "frames": 60}}
            seg_b = {"index": 2, "stem": "b", "frames": 60, "context_frames": 0, "played": 60,
                     "audio_sample_rate": sr, "timeline": {"box": "b"},
                     "video": {"file": "b.mp4", "fps": 24, "width": 48, "height": 32, "frames": 60}}
            br = {"box": "b", "stem": "bridge@b", "frames": 39, "context_frames": 0, "trim_start_frames": 1,
                  "played": 37, "audio_sample_rate": sr,
                  "timeline": {"bridge": "b", "mode": "edit", "left": 18, "right": 19,
                               "audio_mode": "keep_original", "played": 37, "trim_start_frames": 1},
                  "video": {"file": "bridge@b.mp4", "fps": 24, "width": 48, "height": 32, "frames": 37}}
            store.save_segment(folder, seg_a, torch.zeros(1, 24, 1, 1, 1), torch.zeros(1, 1),
                               torch.full((2, timing.sample_at_frame(60, sr)), 0.25))
            store.save_segment(folder, seg_b, torch.zeros(1, 24, 1, 1, 1), torch.zeros(1, 1),
                               torch.full((2, timing.sample_at_frame(60, sr)), 0.65))
            store.save_segment(folder, br, torch.zeros(1, 24, 1, 1, 1), torch.zeros(1, 1),
                               torch.full((2, timing.sample_at_frame(39, sr)), -0.75))
            manifest = {"segments": [seg_a, seg_b], "bridges": [br]}
            tl_doc = document(
                [box("a", 60, trim_in=6, trim_out=56), box("b", 60, cut=True, trim_in=4, trim_out=44)],
                requires=["join-bridges-1"],
                bridges=[{"before": "b", "mode": "edit", "left": 18, "right": 19, "seed": 4,
                          "prompt": "Pan.", "audio_mode": "keep_original"}],
            )
            parsed = rules.parse(json.dumps(tl_doc))
            plan, err = nodes._plan_full_video(folder, "seq", manifest, 16, [br], (), (),
                                               defer_audio=True, blend_seams=False, timeline=parsed)
            self.assertIsNotNone(plan, err)
            self.assertEqual(len(plan["_deferred_audio"]), 9)
            self.assertIs(plan["_deferred_audio"][4], parsed)
            self.assertIsNone(plan["_deferred_audio"][7])
            self.assertIsNone(plan["_deferred_audio"][8])

    def test_pin_target_audio_priority1_edit_stays_done_across_status_takes_and_build(self):
        """Fix #2: Priority 1 edit bridge rendered with pin_target_audio=True stays done across status, takes, and splice."""
        from h3_continuity import takes
        sr = 24000
        with tempfile.TemporaryDirectory() as root_dir:
            seq_name = "seq_pin_p1"
            folder = os.path.join(root_dir, seq_name)
            os.makedirs(folder, exist_ok=True)
            _write_indexed_mp4(os.path.join(folder, "a.mp4"), 50, 64, 32, fps=24)
            _write_indexed_mp4(os.path.join(folder, "b.mp4"), 50, 64, 32, fps=24)
            _write_indexed_mp4(os.path.join(folder, "bridge@b.mp4"), 37, 64, 32, fps=24)
            pin_path = os.path.join(folder, "pin.wav")
            Path(pin_path).write_bytes(b"RIFF")

            seg_a = {"index": 1, "stem": "a", "frames": 50, "context_frames": 0, "played": 50,
                     "audio_sample_rate": sr, "timeline": {"box": "a"},
                     "video": {"file": "a.mp4", "fps": 24, "width": 64, "height": 32, "frames": 50, "color_space": "sRGB"}}
            seg_b = {"index": 2, "stem": "b", "frames": 50, "context_frames": 0, "played": 50,
                     "audio_sample_rate": sr, "timeline": {"box": "b"},
                     "video": {"file": "b.mp4", "fps": 24, "width": 64, "height": 32, "frames": 50, "color_space": "sRGB"}}
            store.save_segment(folder, seg_a, torch.zeros(1, 24, 1, 2, 4), torch.zeros(1, 32, 2, 10),
                               torch.full((2, timing.sample_at_frame(50, sr)), 0.2))
            store.save_segment(folder, seg_b, torch.zeros(1, 24, 1, 2, 4), torch.zeros(1, 32, 2, 10),
                               torch.full((2, timing.sample_at_frame(50, sr)), 0.6))

            pin_file = {"type": "input", "subfolder": "", "filename": "pin.wav"}
            tl_doc = document(
                [box("a", 50, exact=True), box("b", 50, cut=True, exact=True)],
                requires=["join-bridges-1"],
                audio_clips=[clip("audio1", start=0.0, source_start=0.0, duration=4.5, file=pin_file,
                                  in_full_video=False, locked=False)],
                bridges=[{"before": "b", "mode": "edit", "left": 18, "right": 19, "seed": 9,
                          "prompt": "Pan.", "audio_mode": "keep_original"}],
            )
            parsed = rules.parse(json.dumps(tl_doc))
            known_node = {"width": 64, "height": 32, "context_frames": 22, "carry_audio": True, "audio_context_frames": 0}
            manifest = {"segments": [seg_a, seg_b], "bridges": []}

            with mock.patch("h3_continuity.audio_tracks.file_path", return_value=pin_path), \
                 mock.patch("h3_continuity.audio_tracks.read",
                            return_value={"waveform": torch.full((1, 2, sr * 5), 0.7), "sample_rate": sr}), \
                 mock.patch("h3_continuity.nodes.sequences_root", return_value=root_dir), \
                 mock.patch("h3_continuity.timeline_api.service.authorize_sequence", lambda *a, **k: None):
                plan = bridges.plan(parsed, parsed.bridges[0], 22, True, 64, 32, seg_a, seg_b)
                rec = bridges.record(
                    folder, parsed, parsed.bridges[0], plan, seg_a, seg_b, known_node, manifest=manifest,
                    before_index=0, after_index=1, trim_start_frames=1, pin_target_audio=True,
                )
                self.assertIsNotNone(rec.get("pinned_audio_digest"))
                br_entry = {
                    "box": "b", "stem": "bridge@b", "frames": 39, "context_frames": 0, "trim_start_frames": 1,
                    "played": 37, "audio_sample_rate": sr, "timeline": rec,
                    "video": {"file": "bridge@b.mp4", "fps": 24, "width": 64, "height": 32, "frames": 37},
                }
                store.save_segment(folder, br_entry, torch.zeros(1, 24, 1, 2, 4), torch.zeros(1, 32, 2, 10),
                                   torch.full((2, timing.sample_at_frame(39, sr)), 0.7))
                manifest["bridges"] = [br_entry]
                store.write_manifest(folder, manifest)

                body_pin = {
                    "name": seq_name,
                    "timeline": json.dumps(tl_doc),
                    "settings": {**known_node, "pin_target_audio": True},
                }
                status_pin = timeline_node.request_status(body_pin, materialize=False, include_cached_videos=False)
                self.assertTrue(status_pin.get("ok"), status_pin)
                self.assertEqual(status_pin["bridges"][0]["status"], "done")
                # Fix #3 check via live status payload too: 50 + 50 = 100f (4.17s, NOT 137f / 5.71s!)
                self.assertEqual(status_pin["seconds"], round(store.seconds(100), 2))

                # request_video_build must also thread pin_target_audio=True into bridges.splice AND final _status
                build_res = timeline_node.request_video_build({**body_pin, "quality": "master"})
                self.assertTrue(build_res.get("ok"), build_res)
                self.assertEqual(build_res["bridges"][0]["status"], "done")
                self.assertEqual(build_res["seconds"], round(store.seconds(100), 2))
                nodes.wait_full_video(folder, timeout=10)
                rebuilt_manifest = store.load_manifest(folder)
                self.assertIsNotNone(rebuilt_manifest.get("full_video"))
                with av.open(os.path.join(folder, rebuilt_manifest["full_video"]["file"])) as container:
                    self.assertEqual(sum(1 for _ in container.decode(video=0)), 100)
                expected_with_bridge = store.full_video_fingerprint(
                    folder, {"segments": [seg_a, seg_b]}, [br_entry], (), blend_seams=True, loop_trim=False,
                )
                expected_without_bridge = store.full_video_fingerprint(
                    folder, {"segments": [seg_a, seg_b]}, [], (), blend_seams=True, loop_trim=False,
                )
                self.assertNotEqual(expected_with_bridge, expected_without_bridge)
                self.assertEqual(rebuilt_manifest["full_video"]["sources"], expected_with_bridge)

                # takes.bridge_fit and takes.warnings must also see the Priority 1 bridge as current
                seq_obj = takes._Sequence(body_pin)
                self.assertEqual(takes.bridge_fit(seq_obj, parsed.bridges[0], {"folder": ".", "entry": br_entry}), "")
                self.assertTrue(any("bridge before box 2" in w for w in takes.warnings(seq_obj, 0)))

                # Turning pin_target_audio OFF marks the Priority 1 bridge stale as expected
                body_nopin = {
                    "name": seq_name,
                    "timeline": json.dumps(tl_doc),
                    "settings": {**known_node, "pin_target_audio": False},
                }
                status_nopin = timeline_node.request_status(body_nopin, materialize=False, include_cached_videos=False)
                self.assertEqual(status_nopin["bridges"][0]["status"], "next")
                self.assertIn("pinned audio", status_nopin["bridges"][0].get("note", ""))

    def test_extract_visible_frames_prefers_raw_latent_over_graded_mp4(self):
        """Unedited native clips decode minimal covering 17f latent chunks (or raw guide PNGs), never the graded MP4."""
        with tempfile.TemporaryDirectory() as folder:
            # Graded MP4 is solid bright red — would fail assertions if decoded instead of raw latent!
            _write_indexed_mp4(os.path.join(folder, "a.mp4"), 39, 64, 32, fps=24, channel_fn=lambda i: (0.95, 0.05, 0.05))
            # Save a 12-token (39-frame) latent where token index `k` is encoded in channel 0 so our fake VAE
            # decodes each frame `f` to unique blue/green `(0.05, chunk_marker, f / 40.0)`.
            vid_lat = torch.zeros(1, 24, 12, 2, 4, dtype=torch.float32)
            for t in range(12):
                vid_lat[:, 0, t, :, :] = float(t)
            seg_a = {
                "index": 1, "stem": "a", "frames": 39, "context_frames": 0, "played": 39,
                "timeline": {"box": "a"},
                "video": {"file": "a.mp4", "fps": 24, "width": 64, "height": 32, "frames": 39, "color_space": "HDR"},
            }
            store.save_segment(folder, seg_a, vid_lat, torch.zeros(1, 32, 2, 65), None)
            manifest = {"segments": [seg_a], "bridges": []}
            parsed = parse([box("a", 39, exact=True)])

            decode_calls = []

            class _FakeVAE:
                def decode(self, z):
                    t0 = int(round(float(z[0, 0, 0, 0, 0])))
                    ntok = int(z.shape[2])
                    decode_calls.append((t0, ntok))
                    nframes = timing.frames_for_tokens(ntok)
                    base_frame = (t0 // 5) * timing.GRID_STEP
                    out = torch.zeros(nframes, 32, 64, 3, dtype=torch.float32)
                    for i in range(nframes):
                        out[i, :, :, 0] = 0.05
                        out[i, :, :, 1] = 0.70
                        out[i, :, :, 2] = (base_frame + i) / 40.0
                    return out

            fake_vae = _FakeVAE()
            # Request visible frames 20..38 (all inside chunk 1: start_tok=5, num_tok=7 -> 22 frames covering [17..38]).
            frames = timeline_node._extract_visible_frames_srgb(
                folder, parsed, manifest, 0, list(range(20, 39)), 64, 32, vae=fake_vae,
            )
            self.assertEqual(tuple(frames.shape), (19, 32, 64, 3))
            self.assertEqual(decode_calls, [(5, 7)])
            # Every decoded frame must come from the raw latent (green ~0.70, NOT red 0.95 from MP4)
            self.assertLess(float(frames[:, :, :, 0].mean()), 0.1)
            self.assertAlmostEqual(float(frames[:, :, :, 1].mean()), 0.70, delta=0.01)
            self.assertAlmostEqual(float(frames[0, :, :, 2].mean()), 20 / 40.0, delta=0.01)
            self.assertAlmostEqual(float(frames[-1, :, :, 2].mean()), 38 / 40.0, delta=0.01)

            # Single-frame fast path uses raw _first_guide.png / _guide.png with ZERO VAE decodes
            first_raw = torch.full((32, 64, 3), 0.0)
            first_raw[:, :, 1] = 0.85
            last_raw = torch.full((32, 64, 3), 0.0)
            last_raw[:, :, 2] = 0.85
            store.save_first_guide_frame(folder, seg_a, first_raw)
            store.save_guide_frame(folder, seg_a, last_raw)
            decode_calls.clear()
            f0 = timeline_node._extract_visible_frame_srgb(folder, parsed, manifest, 0, 0, 64, 32, vae=fake_vae)
            f_last = timeline_node._extract_visible_frame_srgb(folder, parsed, manifest, 0, 38, 64, 32, vae=fake_vae)
            self.assertEqual(decode_calls, [])
            self.assertAlmostEqual(float(f0[0, :, :, 1].mean()), 0.85, delta=0.01)
            self.assertAlmostEqual(float(f_last[0, :, :, 2].mean()), 0.85, delta=0.01)

    def test_edit_bridge_off_grid_passes_two_5f_surviving_refs_and_calls_ref2va_with_guides(self):
        """Off-grid edit bridge (`left=15, right=15`, target=30 -> gen=39) passes two cut-free 5f surviving clips
        (`<Video 1>` = A[30..34], `<Video 2>` = B[15..19]) to MiniMaxH3ReferenceToVideo and pins outer anchors
        at frame 0 (`A[34]`) and frame 31 (`plan.frames - 1`, `B[15]`) via AddGuide."""
        with tempfile.TemporaryDirectory() as folder:
            a_cols = _write_indexed_mp4(os.path.join(folder, "a.mp4"), 50, 64, 32, fps=24)
            b_cols = _write_indexed_mp4(os.path.join(folder, "b.mp4"), 50, 64, 32, fps=24)
            seg_a = {"index": 1, "stem": "a", "frames": 50, "context_frames": 0, "played": 50,
                     "timeline": {"box": "a"},
                     "video": {"file": "a.mp4", "fps": 24, "width": 64, "height": 32, "frames": 50, "color_space": "sRGB"}}
            seg_b = {"index": 2, "stem": "b", "frames": 50, "context_frames": 0, "played": 50,
                     "timeline": {"box": "b"},
                     "video": {"file": "b.mp4", "fps": 24, "width": 64, "height": 32, "frames": 50, "color_space": "sRGB"}}
            store.save_segment(folder, seg_a, torch.zeros(1, 24, 1, 2, 4), torch.zeros(1, 32, 2, 10), None)
            store.save_segment(folder, seg_b, torch.zeros(1, 24, 1, 2, 4), torch.zeros(1, 32, 2, 10), None)
            manifest = {"segments": [seg_a, seg_b], "bridges": []}
            by_index = {1: seg_a, 2: seg_b}
            known = {"width": 64, "height": 32, "context_frames": 22, "carry_audio": True, "audio_context_frames": 0}
            parsed = parse(
                [box("a", 50, exact=True), box("b", 50, cut=True, exact=True)],
                requires=["join-bridges-1"],
                bridges=[{
                    "before": "b", "mode": "edit", "left": 15, "right": 15, "seed": 17,
                    "prompt": "Smooth whip pan.", "audio_mode": "regenerate",
                }],
            )
            state = bridges.states(folder, parsed, manifest, {0, 1}, known)[0]

            ref2va_calls = []
            guide_calls = []

            class _FakeCore:
                class MiniMaxH3ReferenceToVideo:
                    @staticmethod
                    def execute(clip, prompt, width, height, length, **kwargs):
                        ref2va_calls.append({"prompt": prompt, "length": length, "ref_videos": kwargs.get("ref_videos")})
                        return SimpleNamespace(args=([["pos", {}]], _make_fake_nested_latent(length, 2, 4)))

                class MiniMaxH3AddGuide:
                    @staticmethod
                    def execute(positive, latent, frame_idx, vae=None, image=None):
                        guide_calls.append({"frame_idx": frame_idx, "image": image})
                        return SimpleNamespace(args=(positive,))

            with mock.patch("h3_continuity.conditioning._core", return_value=_FakeCore), \
                 mock.patch("h3_continuity.timeline_node._status", return_value={}):
                out = timeline_node.H3C_Timeline.bridge(
                    state, parsed, "seq", folder, manifest, by_index, lambda i, e: True,
                    known, True, object(), object(), None, "match", None,
                )
            _, _, _, segment, _, prompt_out, _ = out.args
            self.assertEqual(len(ref2va_calls), 1)
            self.assertEqual(ref2va_calls[0]["length"], 39)
            self.assertIn("<Video 1>", ref2va_calls[0]["prompt"])
            self.assertIn("<Video 2>", ref2va_calls[0]["prompt"])
            v1 = ref2va_calls[0]["ref_videos"]["ref_video_1"]
            v2 = ref2va_calls[0]["ref_videos"]["ref_video_2"]
            self.assertEqual(tuple(v1.shape), (5, 32, 64, 3))
            self.assertEqual(tuple(v2.shape), (5, 32, 64, 3))
            # v1 = A[30..34] (5 surviving frames ending at anchor A[34]); v2 = B[15..19] (5 surviving frames starting at anchor B[15])
            for idx_in_vid, exp_rgb in [(0, a_cols[30]), (4, a_cols[34])]:
                got_rgb = (v1[idx_in_vid].mean(dim=(0, 1)) * 255.0).tolist()
                for c in range(3):
                    self.assertAlmostEqual(got_rgb[c], exp_rgb[c], delta=5.0)
            for idx_in_vid, exp_rgb in [(0, b_cols[15]), (4, b_cols[19])]:
                got_rgb = (v2[idx_in_vid].mean(dim=(0, 1)) * 255.0).tolist()
                for c in range(3):
                    self.assertAlmostEqual(got_rgb[c], exp_rgb[c], delta=5.0)
            # AddGuide pins A[34] at frame 0 and B[15] at frame 31 (plan.frames - 1)
            self.assertEqual([g["frame_idx"] for g in guide_calls], [0, 31])
            for g, exp_rgb in zip(guide_calls, (a_cols[34], b_cols[15])):
                got_rgb = (g["image"][0].mean(dim=(0, 1)) * 255.0).tolist()
                for c in range(3):
                    self.assertAlmostEqual(got_rgb[c], exp_rgb[c], delta=5.0)
            self.assertEqual(segment.timeline["played"], 30)
            self.assertEqual(segment.timeline["trim_start_frames"], 1)

    def test_edit_bridge_17k_plus_12_uses_zero_vae_5f_latent_carry_without_add_guide(self):
        """17k+12 edit bridges (`29f = 17+12` or `14+15`) freeze 5f (`2` tokens) prefix/suffix latents with
        noise_mask=0.0 + 2x5f Ref2VA and NEVER call MiniMaxH3AddGuide. Exact 17-frame boundaries slice directly
        from `.safetensors` with zero `vae.encode` calls; off-boundary edges encode once; <5f surviving falls back."""
        import comfy.nested_tensor
        sr = 24000
        with tempfile.TemporaryDirectory() as folder:
            _write_indexed_mp4(os.path.join(folder, "a.mp4"), 56, 64, 32, fps=24)
            _write_indexed_mp4(os.path.join(folder, "b.mp4"), 51, 64, 32, fps=24)
            # Clip A: 56f (17 tokens), context_frames=0; Clip B: 73f (22 tokens), context_frames=22, played=51
            lat_a = torch.zeros(1, 24, 17, 2, 4, dtype=torch.float32)
            for t in range(17):
                lat_a[:, 0, t, :, :] = 10.0 + float(t)
            lat_b = torch.zeros(1, 24, 22, 2, 4, dtype=torch.float32)
            for t in range(22):
                lat_b[:, 0, t, :, :] = 100.0 + float(t)
            seg_a = {"index": 1, "stem": "a", "frames": 56, "context_frames": 0, "played": 56,
                     "audio_sample_rate": sr, "timeline": {"box": "a"},
                     "video": {"file": "a.mp4", "fps": 24, "width": 64, "height": 32, "frames": 56, "color_space": "sRGB"}}
            seg_b = {"index": 2, "stem": "b", "frames": 73, "context_frames": 22, "played": 51,
                     "audio_sample_rate": sr, "timeline": {"box": "b"},
                     "video": {"file": "b.mp4", "fps": 24, "width": 64, "height": 32, "frames": 51, "color_space": "sRGB"}}
            store.save_segment(folder, seg_a, lat_a, torch.zeros(1, 32, 2, 94),
                               torch.full((2, timing.sample_at_frame(56, sr)), 0.2))
            store.save_segment(folder, seg_b, lat_b, torch.zeros(1, 32, 2, 122),
                               torch.full((2, timing.sample_at_frame(73, sr)), 0.6))
            manifest = {"segments": [seg_a, seg_b], "bridges": []}
            by_index = {1: seg_a, 2: seg_b}
            known = {"width": 64, "height": 32, "context_frames": 22, "carry_audio": True, "audio_context_frames": 0}
            fake_audio_vae = SimpleNamespace(audio_sample_rate=sr)

            encode_calls = []
            decode_calls = []

            class _FakeVAE:
                def decode(self, z):
                    t0 = float(z[0, 0, 0, 0, 0])
                    ntok = int(z.shape[2])
                    decode_calls.append((t0, ntok))
                    nf = timing.frames_for_tokens(ntok)
                    out = torch.zeros(nf, 32, 64, 3, dtype=torch.float32)
                    out[..., 1] = 0.5
                    return out

                def encode(self, imgs):
                    encode_calls.append(tuple(imgs.shape))
                    ntok = timing.tokens_for_frames(int(imgs.shape[0]))
                    z = torch.full((1, 24, ntok, 2, 4), 77.0, dtype=torch.float32)
                    return z

            ref2va_calls = []
            guide_calls = []

            class _FakeCore:
                class MiniMaxH3ReferenceToVideo:
                    @staticmethod
                    def execute(clip, prompt, width, height, length, **kwargs):
                        ref2va_calls.append({"prompt": prompt, "length": length, "ref_videos": kwargs.get("ref_videos")})
                        return SimpleNamespace(args=([["pos", {}]], _make_fake_nested_latent(length, 2, 4)))

                class MiniMaxH3AddGuide:
                    @staticmethod
                    def execute(positive, latent, frame_idx, vae=None, image=None):
                        guide_calls.append({"frame_idx": frame_idx, "image": image})
                        return SimpleNamespace(args=(positive,))

            fake_vae = _FakeVAE()

            # Case 1: Exact 17-frame boundaries on BOTH sides (left=17 -> A start_l=34=2*17, tok 10..11;
            # right=12 -> B start_l=22+12=34=2*17, tok 10..11) => ZERO vae.encode calls, ZERO AddGuide calls!
            parsed_aligned = parse(
                [box("a", 56, exact=True), box("b", 51, cut=True, exact=True)],
                requires=["join-bridges-1"],
                bridges=[{"before": "b", "mode": "edit", "left": 17, "right": 12, "seed": 21,
                          "prompt": "Seamless tilt.", "audio_mode": "regenerate"}],
            )
            state_aligned = bridges.states(folder, parsed_aligned, manifest, {0, 1}, known)[0]
            with mock.patch("h3_continuity.conditioning._core", return_value=_FakeCore), \
                 mock.patch("h3_continuity.timeline_node._status", return_value={}):
                out = timeline_node.H3C_Timeline.bridge(
                    state_aligned, parsed_aligned, "seq", folder, manifest, by_index, lambda i, e: True,
                    known, True, object(), fake_vae, fake_audio_vae, "match", None,
                )
            _, _, latent, segment, _, _, info = out.args
            self.assertEqual(len(ref2va_calls), 1)
            self.assertEqual(ref2va_calls[0]["length"], 39)
            self.assertEqual(guide_calls, [], "5f latent-carry edit bridge must NEVER invoke AddGuide")
            self.assertEqual(encode_calls, [], "17f-aligned native edges must slice latents with ZERO vae.encode calls")
            self.assertEqual(tuple(ref2va_calls[0]["ref_videos"]["ref_video_1"].shape), (5, 32, 64, 3))
            self.assertEqual(tuple(ref2va_calls[0]["ref_videos"]["ref_video_2"].shape), (5, 32, 64, 3))
            self.assertEqual(segment.context_frames, 5)
            self.assertEqual(segment.frames, 39)
            self.assertEqual(segment.timeline["played"], 29)
            self.assertNotIn("trim_start_frames", segment.timeline)
            self.assertIsNotNone(segment.carried_video)
            self.assertIsNotNone(segment.ending_video)
            self.assertIn("no AddGuide", info)

            # Verify latent samples & noise_mask: first 2 tokens frozen from A[10:12], last 2 from B[10:12], middle free
            v_lat, _ = latent["samples"].unbind()
            v_mask, _ = latent["noise_mask"].unbind()
            self.assertEqual(int(v_lat.shape[2]), 12)  # 39f -> 12 tokens
            self.assertTrue(torch.allclose(v_lat[:, :, :2], lat_a[:, :, 10:12]))
            self.assertTrue(torch.allclose(v_lat[:, :, -2:], lat_b[:, :, 10:12]))
            self.assertTrue(torch.all(v_mask[:, :, :2] == 0.0))
            self.assertTrue(torch.all(v_mask[:, :, 2:-2] == 1.0))
            self.assertTrue(torch.all(v_mask[:, :, -2:] == 0.0))

            # Verify _write_video + assemble_entry_audio slice [5 : 5 + 29] and emit _overlap.mp4 for context_frames=5
            imgs = torch.zeros((39, 32, 64, 3), dtype=torch.float32)
            imgs[:5, :, :, 0] = 0.95        # carried prefix (must be trimmed out of bridge MP4)
            imgs[5:34, :, :, 1] = 0.65      # 29 played bridge frames
            imgs[34:, :, :, 2] = 0.95       # frozen suffix (must be trimmed out of bridge MP4)
            wave = torch.full((2, timing.sample_at_frame(39, sr)), 0.4, dtype=torch.float32)
            wave[:, :timing.sample_at_frame(5, sr)] = -0.9
            wave[:, timing.sample_at_frame(34, sr):] = -0.9
            entry = {
                "box": "b", "stem": "bridge@b", "frames": 39, "context_frames": 5, "played": 29,
                "audio_sample_rate": sr, "timeline": dict(segment.timeline),
            }
            notes = []
            nodes._write_video(folder, entry, imgs, 24, 10, wave, sr, notes)
            written = _decode_mp4_rgb(os.path.join(folder, entry["video"]["file"]))
            self.assertEqual(len(written), 29)
            self.assertLess(float(written[0].mean(axis=(0, 1))[0]), 15.0)
            self.assertLess(float(written[-1].mean(axis=(0, 1))[2]), 15.0)
            self.assertIn("overlap", entry["video"])
            assembled, out_sr = media.assemble_entry_audio([(entry, 0, 29, 29, wave, sr, True)])
            self.assertEqual(out_sr, sr)
            self.assertEqual(assembled.shape[1], timing.sample_at_frame(34, sr) - timing.sample_at_frame(5, sr))
            self.assertAlmostEqual(float(assembled.mean()), 0.4, delta=0.01)

            # Case 2: Off-17-boundary 17k+12 split (left=14, right=15 -> total=29) encodes both 5f clips once, NO AddGuide,
            # and passes lead_frames=5 to _resolve_edit_audio_pin!
            encode_calls.clear()
            ref2va_calls.clear()
            guide_calls.clear()
            parsed_unaligned = parse(
                [box("a", 56, exact=True, prompt="He says <d>Go.</d>"), box("b", 51, cut=True, exact=True)],
                requires=["join-bridges-1"],
                bridges=[{"before": "b", "mode": "edit", "left": 14, "right": 15, "seed": 22,
                          "prompt": "Seamless tilt.", "audio_mode": "keep_original"}],
            )
            state_unaligned = bridges.states(folder, parsed_unaligned, manifest, {0, 1}, known)[0]
            pin_leads = []
            orig_resolve = timeline_node._resolve_edit_audio_pin

            def _spy_resolve(*args, **kwargs):
                pin_leads.append(kwargs.get("lead_frames", 1))
                return orig_resolve(*args, **kwargs)

            with mock.patch("h3_continuity.conditioning._core", return_value=_FakeCore), \
                 mock.patch("h3_continuity.timeline_node._resolve_edit_audio_pin", side_effect=_spy_resolve), \
                 mock.patch("h3_continuity.latents.pin_target_audio", side_effect=lambda lat, aud, avae, **kw: lat), \
                 mock.patch("h3_continuity.timeline_node._status", return_value={}):
                out2 = timeline_node.H3C_Timeline.bridge(
                    state_unaligned, parsed_unaligned, "seq", folder, manifest, by_index, lambda i, e: True,
                    known, True, object(), fake_vae, fake_audio_vae, "match", None,
                )
            _, _, lat2, seg2, _, _, _ = out2.args
            self.assertEqual(guide_calls, [])
            self.assertEqual(encode_calls, [(5, 32, 64, 3), (5, 32, 64, 3)])
            self.assertEqual(pin_leads, [5])
            self.assertEqual(seg2.context_frames, 5)
            v_lat2, _ = lat2["samples"].unbind()
            self.assertTrue(torch.allclose(v_lat2[:, :, :2], torch.full((1, 24, 2, 2, 4), 77.0)))
            self.assertTrue(torch.allclose(v_lat2[:, :, -2:], torch.full((1, 24, 2, 2, 4), 77.0)))

            # Case 3: <5f surviving on Clip B (V_B=18, right=15 -> 3f surviving) falls back cleanly to AddGuide
            encode_calls.clear()
            guide_calls.clear()
            parsed_tight = parse(
                [box("a", 56, exact=True), box("b", 18, cut=True, exact=True)],
                requires=["join-bridges-1"],
                bridges=[{"before": "b", "mode": "edit", "left": 14, "right": 15, "seed": 23,
                          "prompt": "Seamless tilt.", "audio_mode": "regenerate"}],
            )
            state_tight = bridges.states(folder, parsed_tight, manifest, {0, 1}, known)[0]
            with mock.patch("h3_continuity.conditioning._core", return_value=_FakeCore), \
                 mock.patch("h3_continuity.timeline_node._status", return_value={}):
                out3 = timeline_node.H3C_Timeline.bridge(
                    state_tight, parsed_tight, "seq", folder, manifest, by_index, lambda i, e: True,
                    known, True, object(), fake_vae, fake_audio_vae, "match", None,
                )
            _, _, _, seg3, _, _, _ = out3.args
            self.assertEqual(len(guide_calls), 2)
            self.assertEqual(seg3.context_frames, 0)
            self.assertEqual(seg3.timeline["trim_start_frames"], 1)

    def test_sequential_edit_bridges_clamped_fallback_extraction_and_cache_invalidation(self):
        """Sequential edit bridges leaving 1-4 surviving frames on a shared clip fall back to AddGuide,
        clamp <Video 1>/<Video 2> indices strictly to [left_taken_a, v_a - left - 1] / [right, v_b - right_taken_b - 1],
        and invalidate cached takes when a neighbor shifts inside the 5-frame window (while reusing cache at >=5f)."""
        sr = 24000
        with tempfile.TemporaryDirectory() as folder:
            a_cols = _write_indexed_mp4(os.path.join(folder, "a.mp4"), 56, 64, 32, fps=24)
            b_cols = _write_indexed_mp4(os.path.join(folder, "b.mp4"), 32, 64, 32, fps=24)
            c_cols = _write_indexed_mp4(os.path.join(folder, "c.mp4"), 56, 64, 32, fps=24)
            seg_a = {"index": 1, "stem": "a", "frames": 56, "context_frames": 0, "played": 56,
                     "audio_sample_rate": sr, "timeline": {"box": "a"},
                     "video": {"file": "a.mp4", "fps": 24, "width": 64, "height": 32, "frames": 56, "color_space": "sRGB"}}
            seg_b = {"index": 2, "stem": "b", "frames": 32, "context_frames": 0, "played": 32,
                     "audio_sample_rate": sr, "timeline": {"box": "b"},
                     "video": {"file": "b.mp4", "fps": 24, "width": 64, "height": 32, "frames": 32, "color_space": "sRGB"}}
            seg_c = {"index": 3, "stem": "c", "frames": 56, "context_frames": 0, "played": 56,
                     "audio_sample_rate": sr, "timeline": {"box": "c"},
                     "video": {"file": "c.mp4", "fps": 24, "width": 64, "height": 32, "frames": 56, "color_space": "sRGB"}}
            for seg in (seg_a, seg_b, seg_c):
                store.save_segment(folder, seg, torch.zeros(1, 24, 1, 2, 4), torch.zeros(1, 32, 2, 10), None)
            manifest = {"segments": [seg_a, seg_b, seg_c], "bridges": []}
            by_index = {1: seg_a, 2: seg_b, 3: seg_c}
            known = {"width": 64, "height": 32, "context_frames": 22, "carry_audio": True, "audio_context_frames": 0}

            # Shared clip B (32f): Bridge 1 consumes right=15 (0..14), Bridge 2 consumes left=14 (18..31)
            # => surviving frames on B are strictly [15, 16, 17] (3 frames < 5).
            parsed = parse(
                [box("a", 56, exact=True), box("b", 32, cut=True, exact=True), box("c", 56, cut=True, exact=True)],
                requires=["join-bridges-1"],
                bridges=[
                    {"before": "b", "mode": "edit", "left": 14, "right": 15, "seed": 31,
                     "prompt": "Pan across A-B.", "audio_mode": "regenerate"},
                    {"before": "c", "mode": "edit", "left": 14, "right": 15, "seed": 32,
                     "prompt": "Pan across B-C.", "audio_mode": "regenerate"},
                ],
            )
            states = bridges.states(folder, parsed, manifest, {0, 1, 2}, known)

            ref2va_calls = []
            guide_calls = []

            class _FakeCore:
                class MiniMaxH3ReferenceToVideo:
                    @staticmethod
                    def execute(clip, prompt, width, height, length, **kwargs):
                        ref2va_calls.append({"length": length, "ref_videos": kwargs.get("ref_videos")})
                        return SimpleNamespace(args=([["pos", {}]], _make_fake_nested_latent(length, 2, 4)))

                class MiniMaxH3AddGuide:
                    @staticmethod
                    def execute(positive, latent, frame_idx, vae=None, image=None):
                        guide_calls.append({"frame_idx": frame_idx, "image": image})
                        return SimpleNamespace(args=(positive,))

            # 1) Render Bridge 1 (A -> B): <Video 2> must clamp upper bound to 17 => B[15, 16, 17, 17, 17]
            extracted_calls = []
            orig_extract = timeline_node._extract_visible_frames_srgb

            def _spy_extract(f_dir, tl_arg, man_arg, clip_idx, frame_indices, w, h, **kw):
                extracted_calls.append((clip_idx, list(frame_indices)))
                return orig_extract(f_dir, tl_arg, man_arg, clip_idx, frame_indices, w, h, **kw)

            with mock.patch("h3_continuity.conditioning._core", return_value=_FakeCore), \
                 mock.patch("h3_continuity.timeline_node._extract_visible_frames_srgb", side_effect=_spy_extract), \
                 mock.patch("h3_continuity.timeline_node._status", return_value={}):
                out1 = timeline_node.H3C_Timeline.bridge(
                    states[0], parsed, "seq", folder, manifest, by_index, lambda i, e: True,
                    known, True, object(), None, None, "match", None,
                )
            _, _, _, seg1, _, _, _ = out1.args
            self.assertEqual(seg1.context_frames, 0)
            self.assertEqual(seg1.timeline["trim_start_frames"], 1)
            self.assertEqual(len(guide_calls), 2)
            self.assertEqual(extracted_calls, [(0, [37, 38, 39, 40, 41]), (1, [15, 16, 17, 17, 17])])
            v1_b1 = ref2va_calls[-1]["ref_videos"]["ref_video_1"]
            v2_b1 = ref2va_calls[-1]["ref_videos"]["ref_video_2"]
            for i, exp_idx in enumerate([37, 38, 39, 40, 41]):
                got = (v1_b1[i].mean(dim=(0, 1)) * 255.0).tolist()
                for c in range(3):
                    self.assertAlmostEqual(got[c], a_cols[exp_idx][c], delta=6.0)
            for i, exp_idx in enumerate([15, 16, 17, 17, 17]):
                got = (v2_b1[i].mean(dim=(0, 1)) * 255.0).tolist()
                for c in range(3):
                    self.assertAlmostEqual(got[c], b_cols[exp_idx][c], delta=6.0)

            # 2) Render Bridge 2 (B -> C): <Video 1> must clamp lower bound to 15 => B[15, 15, 15, 16, 17]
            guide_calls.clear()
            extracted_calls.clear()
            with mock.patch("h3_continuity.conditioning._core", return_value=_FakeCore), \
                 mock.patch("h3_continuity.timeline_node._extract_visible_frames_srgb", side_effect=_spy_extract), \
                 mock.patch("h3_continuity.timeline_node._status", return_value={}):
                out2 = timeline_node.H3C_Timeline.bridge(
                    states[1], parsed, "seq", folder, manifest, by_index, lambda i, e: True,
                    known, True, object(), None, None, "match", None,
                )
            _, _, _, seg2, _, _, _ = out2.args
            self.assertEqual(seg2.context_frames, 0)
            self.assertEqual(seg2.timeline["trim_start_frames"], 1)
            self.assertEqual(len(guide_calls), 2)
            self.assertEqual(extracted_calls, [(1, [15, 15, 15, 16, 17]), (2, [15, 16, 17, 18, 19])])
            v1_b2 = ref2va_calls[-1]["ref_videos"]["ref_video_1"]
            v2_b2 = ref2va_calls[-1]["ref_videos"]["ref_video_2"]
            for i, exp_idx in enumerate([15, 15, 15, 16, 17]):
                got = (v1_b2[i].mean(dim=(0, 1)) * 255.0).tolist()
                for c in range(3):
                    self.assertAlmostEqual(got[c], b_cols[exp_idx][c], delta=6.0)
            for i, exp_idx in enumerate([15, 16, 17, 18, 19]):
                got = (v2_b2[i].mean(dim=(0, 1)) * 255.0).tolist()
                for c in range(3):
                    self.assertAlmostEqual(got[c], c_cols[exp_idx][c], delta=6.0)

            # 3) Save Bridge 1 take and verify cache invalidation via bridges.states() when Bridge 2 shifts
            _write_indexed_mp4(os.path.join(folder, "bridge@b.mp4"), 29, 64, 32, fps=24)
            br1_entry = {
                "box": "b", "stem": "bridge@b", "frames": 39, "context_frames": 0, "trim_start_frames": 1,
                "played": 29, "timeline": dict(seg1.timeline),
                "video": {"file": "bridge@b.mp4", "fps": 24, "width": 64, "height": 32, "frames": 29},
            }
            store.save_segment(folder, br1_entry, torch.zeros(1, 24, 1, 2, 4), torch.zeros(1, 32, 2, 10), None)
            manifest["bridges"] = [br1_entry]

            # Unchanged timeline -> Bridge 1 is done
            st_same = bridges.states(folder, parsed, manifest, {0, 1, 2}, known)
            self.assertEqual(st_same[0].status, "done")

            # Bridge 2 grows left 14 -> 15 (surviving on B drops 3 -> 2) -> Bridge 1 invalidated!
            parsed_tighter = parse(
                [box("a", 56, exact=True), box("b", 32, cut=True, exact=True), box("c", 56, cut=True, exact=True)],
                requires=["join-bridges-1"],
                bridges=[
                    {"before": "b", "mode": "edit", "left": 14, "right": 15, "seed": 31,
                     "prompt": "Pan across A-B.", "audio_mode": "regenerate"},
                    {"before": "c", "mode": "edit", "left": 15, "right": 14, "seed": 32,
                     "prompt": "Pan across B-C.", "audio_mode": "regenerate"},
                ],
            )
            st_tighter = bridges.states(folder, parsed_tighter, manifest, {0, 1, 2}, known)
            self.assertEqual(st_tighter[0].status, "next")

            # Bridge 2 shrinks left 14 -> 12 (surviving on B grows 3 -> 5, enabling carry) -> Bridge 1 invalidated!
            parsed_carry = parse(
                [box("a", 56, exact=True), box("b", 32, cut=True, exact=True), box("c", 56, cut=True, exact=True)],
                requires=["join-bridges-1"],
                bridges=[
                    {"before": "b", "mode": "edit", "left": 14, "right": 15, "seed": 31,
                     "prompt": "Pan across A-B.", "audio_mode": "regenerate"},
                    {"before": "c", "mode": "edit", "left": 12, "right": 17, "seed": 32,
                     "prompt": "Pan across B-C.", "audio_mode": "regenerate"},
                ],
            )
            st_carry = bridges.states(folder, parsed_carry, manifest, {0, 1, 2}, known)
            self.assertEqual(st_carry[0].status, "next")

            # When >=5 surviving frames remain on B (left2: 12 -> 10, surviving: 5 -> 7), Bridge 1 stays done!
            plan_carry = bridges.plan(parsed_carry, parsed_carry.bridges[0], 22, True, 64, 32, seg_a, seg_b)
            rec_carry = bridges.record(
                folder, parsed_carry, parsed_carry.bridges[0], plan_carry, seg_a, seg_b, known, manifest=manifest,
                before_index=0, after_index=1, trim_start_frames=0,
            )
            br1_carry_entry = {
                "box": "b", "stem": "bridge@b", "frames": 39, "context_frames": 5, "played": 29,
                "timeline": rec_carry,
                "video": {"file": "bridge@b.mp4", "fps": 24, "width": 64, "height": 32, "frames": 29},
            }
            manifest["bridges"] = [br1_carry_entry]
            parsed_roomier = parse(
                [box("a", 56, exact=True), box("b", 32, cut=True, exact=True), box("c", 56, cut=True, exact=True)],
                requires=["join-bridges-1"],
                bridges=[
                    {"before": "b", "mode": "edit", "left": 14, "right": 15, "seed": 31,
                     "prompt": "Pan across A-B.", "audio_mode": "regenerate"},
                    {"before": "c", "mode": "edit", "left": 10, "right": 19, "seed": 32,
                     "prompt": "Pan across B-C.", "audio_mode": "regenerate"},
                ],
            )
            st_roomier = bridges.states(folder, parsed_roomier, manifest, {0, 1, 2}, known)
            self.assertEqual(st_roomier[0].status, "done")


if __name__ == "__main__":
    unittest.main()
