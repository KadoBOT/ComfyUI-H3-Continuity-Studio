"""Regression tests for all backend consumers of stacked clips with baked trim handles."""

import copy
import json
import os
import tempfile
import types
import unittest
from unittest import mock

import numpy as np
import torch

from tests.continuity_support import enable_comfy_cpu

enable_comfy_cpu()

from h3_continuity import (  # noqa: E402
    flatten,
    media,
    nle_interchange,
    partial_video,
    stacks,
    still_continuity,
    stills,
    store,
    story_check,
    story_writer,
    timeline as rules,
    timeline_node,
    timing,
    track_output,
    visual_memory,
)

from .helpers import box, document  # noqa: E402

SIZE = 32
RATE = 32000


def _color_frames(colors_rgb):
    """Create a (N, SIZE, SIZE, 3) float32 tensor with distinct solid RGB per frame."""
    frames = []
    for r, g, b in colors_rgb:
        arr = np.zeros((SIZE, SIZE, 3), dtype=np.float32)
        arr[..., 0] = r
        arr[..., 1] = g
        arr[..., 2] = b
        frames.append(arr)
    return torch.from_numpy(np.stack(frames, axis=0))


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


def _write_padded_stack_fixture(folder, *, head_h=6, vis=18, tail_h=6, ctx=0, clip_id="a"):
    """Write a real stack MP4 + waveform with distinct head/visible/tail colors and amplitudes."""
    total = head_h + vis + tail_h
    colors = (
        [(0.95, 0.05, 0.05)] * head_h  # red = head handle
        + [(0.05, 0.90, 0.05)] * (vis // 2)  # green = first half of visible
        + [(0.05, 0.10, 0.95)] * (vis - vis // 2)  # blue = second half of visible
        + [(0.95, 0.90, 0.05)] * tail_h  # yellow = tail handle
    )
    images = _color_frames(colors)
    # Distinct amplitudes per region: ctx=0.05, head=0.15, visible=0.55, tail=0.90
    s_ctx = timing.sample_at_frame(ctx, RATE)
    s_head = timing.sample_at_frame(head_h, RATE)
    s_vis = timing.sample_at_frame(vis, RATE)
    s_tail = timing.sample_at_frame(tail_h, RATE)
    wave = torch.cat(
        [
            torch.full((2, s_ctx), 0.05, dtype=torch.float32),
            torch.full((2, s_head), 0.15, dtype=torch.float32),
            torch.full((2, s_vis), 0.55, dtype=torch.float32),
            torch.full((2, s_tail), 0.90, dtype=torch.float32),
        ],
        dim=1,
    )
    stem = stacks.stem(clip_id)
    mp4_file = stem + ".mp4"
    mp4_path = os.path.join(folder, mp4_file)
    media.write_segment_video(mp4_path, images, 24, 16, audio=(wave[:, s_ctx:], RATE))
    entry = {
        "stack": clip_id,
        "stem": stem,
        "frames": ctx + vis,
        "played": vis,
        "context_frames": ctx,
        "trim_in": head_h,
        "trim_head_handle": head_h,
        "trim_tail_handle": tail_h,
        "audio_sample_rate": RATE,
        "latent_width": SIZE,
        "latent_height": SIZE,
        "video": {
            "file": mp4_file,
            "fps": 24,
            "width": SIZE,
            "height": SIZE,
            "frames": total,
            "color_space": "sRGB",
            "codec": "H.264",
        },
    }
    v_lat, a_lat = _make_latents(ctx + vis)
    store.save_segment(folder, entry, v_lat, a_lat, wave)
    return entry, wave, images


class StackTrimHandleConsumersTests(unittest.TestCase):
    def test_stack_handle_helpers(self):
        self.assertEqual(stacks.head_handle_frames(None), 0)
        self.assertEqual(stacks.tail_handle_frames(None), 0)
        self.assertEqual(stacks.head_handle_frames({"trim_head_handle": 12}), 0)  # not a stack
        self.assertEqual(stacks.head_handle_frames({"stack": "a"}), 0)  # legacy stack
        self.assertEqual(stacks.head_handle_frames({"stack": "a", "trim_head_handle": 9}), 9)
        self.assertEqual(stacks.tail_handle_frames({"stack": "a", "trim_tail_handle": 7}), 7)

    def test_flatten_waveform_and_instant_cpu_slice_baked_handles(self):
        with tempfile.TemporaryDirectory() as folder:
            head_h, vis, tail_h = 17, 22, 17
            stack_entry, _, _ = _write_padded_stack_fixture(folder, head_h=head_h, vis=vis, tail_h=tail_h, ctx=0)

            # 1. _build_flattened_waveform must start at s_ctx + s_head (amplitude ~0.55, not 0.15)
            out_wave, out_sr = flatten._build_flattened_waveform(
                folder, folder, stack_entry, folder, stack_entry, out_ctx=0, out_played=vis
            )
            self.assertEqual(out_sr, RATE)
            self.assertEqual(out_wave.shape[1], timing.sample_at_frame(vis, RATE))
            self.assertAlmostEqual(float(out_wave.mean()), 0.55, places=3)

            # 2. flatten_instant_cpu must slice [head_h, head_h + vis) out of stack MP4
            base_frames = head_h + vis + tail_h
            base_images = _color_frames([(0.2, 0.2, 0.2)] * base_frames)
            base_wave = torch.full((2, timing.sample_at_frame(base_frames, RATE)), 0.3, dtype=torch.float32)
            base_entry = {
                "index": 1,
                "stem": "001_a",
                "frames": base_frames,
                "context_frames": 0,
                "carried_audio": False,
                "audio_sample_rate": RATE,
                "created": "2027-01-01T00:00:00Z",
                "latent_width": SIZE,
                "latent_height": SIZE,
                "video": {
                    "file": "001_a.mp4",
                    "fps": 24,
                    "width": SIZE,
                    "height": SIZE,
                    "frames": base_frames,
                    "color_space": "sRGB",
                    "codec": "H.264",
                },
                "timeline": {"box": "a"},
            }
            media.write_segment_video(os.path.join(folder, "001_a.mp4"), base_images, 24, 16, audio=(base_wave, RATE))
            v_lat, a_lat = _make_latents(base_frames)
            store.save_segment(folder, base_entry, v_lat, a_lat, base_wave)
            manifest = {"segments": [base_entry], "stacks": [stack_entry], "takes": []}
            store.write_manifest(folder, manifest)

            raw_doc = document([box("a", frames=base_frames, trim_in=head_h, trim_out=head_h + vis)])
            parsed = rules.parse(json.dumps(raw_doc))

            with mock.patch.object(flatten.stacks, "ensure_clip_stack", return_value=stack_entry):
                result = flatten.flatten_instant_cpu(folder, parsed, manifest, 0, crf=16)

            self.assertEqual(result["mode"], "instant")
            flat_entry = result["entry"]
            flat_mp4 = os.path.join(folder, flat_entry["video"]["file"])
            self.assertEqual(flat_entry["video"]["frames"], vis)
            self.assertEqual(media._source_frames(flat_mp4, 0, None), vis)

            # First frame should be green (visible start), last frame should be blue (visible end),
            # NOT red (head handle) or yellow (tail handle).
            edges = media.read_frames(flat_mp4, [0, vis - 1])
            first_rgb = edges[0].mean(axis=(0, 1))
            last_rgb = edges[vis - 1].mean(axis=(0, 1))
            self.assertGreater(first_rgb[1], first_rgb[0] + 100)  # green, not red
            self.assertGreater(last_rgb[2], last_rgb[0] + 100)  # blue, not yellow

            flat_wave = store.load_waveform(folder, flat_entry)
            self.assertIsNotNone(flat_wave)
            self.assertAlmostEqual(float(flat_wave.mean()), 0.55, places=3)

    def test_gpu_flatten_passes_trim_head_handle_as_start_frame(self):
        with tempfile.TemporaryDirectory() as folder:
            head_h, vis, tail_h = 6, 27, 6
            stack_entry, _, _ = _write_padded_stack_fixture(folder, head_h=head_h, vis=vis, tail_h=tail_h, ctx=0)
            base_frames = head_h + vis + tail_h
            base_entry = {
                "index": 1,
                "stem": "001_a",
                "frames": base_frames,
                "context_frames": 0,
                "carried_audio": False,
                "audio_sample_rate": RATE,
                "created": "2027-01-01T00:00:00Z",
                "latent_width": SIZE,
                "latent_height": SIZE,
                "video": {
                    "file": "001_a.mp4",
                    "fps": 24,
                    "width": SIZE,
                    "height": SIZE,
                    "frames": base_frames,
                    "color_space": "sRGB",
                    "codec": "H.264",
                },
                "timeline": {"box": "a"},
            }
            v_lat, a_lat = _make_latents(base_frames)
            store.save_segment(folder, base_entry, v_lat, a_lat, None)
            manifest = {"segments": [base_entry], "stacks": [stack_entry], "takes": []}
            store.write_manifest(folder, manifest)
            raw_doc = document([box("a", frames=base_frames, trim_in=head_h, trim_out=head_h + vis)])
            parsed = rules.parse(json.dumps(raw_doc))

            captured = {}

            def _fake_encode(video_path, *, start_frame=0, frame_count=0, grid_frames=0, **kwargs):
                captured["start_frame"] = start_frame
                captured["frame_count"] = frame_count
                raise RuntimeError("stop_after_capture")

            fake_vae = mock.MagicMock()
            fake_audio_vae = mock.MagicMock()
            fake_audio_vae.audio_sample_rate = RATE
            with (
                mock.patch.object(timeline_node.stacks, "ensure_clip_stack", return_value=stack_entry),
                mock.patch("h3_continuity.chunked_encode.encode_video_file", side_effect=_fake_encode),
            ):
                with self.assertRaisesRegex(RuntimeError, "stop_after_capture"):
                    timeline_node.H3C_Timeline.flatten(
                        0,
                        parsed,
                        "seq",
                        folder,
                        manifest,
                        SIZE,
                        SIZE,
                        0,
                        False,
                        "auto",
                        0,
                        None,
                        fake_vae,
                        fake_audio_vae,
                        None,
                    )
            self.assertEqual(captured.get("start_frame"), head_h)
            self.assertEqual(captured.get("frame_count"), vis)

    def test_track_output_continuing_pair_handles_head_trimmed_stack(self):
        with tempfile.TemporaryDirectory() as folder:
            head_h, vis = 6, 33
            # Clip A is a head-trimmed stack (tail intact); Clip B continues from A with an overlap sidecar.
            stack_a, _, _ = _write_padded_stack_fixture(folder, head_h=head_h, vis=vis, tail_h=0, ctx=0, clip_id="a")
            stack_a["created"] = "2027-01-01T00:00:01Z"
            stack_a["base_created"] = "2027-01-01T00:00:01Z"

            b_images = _color_frames([(0.4, 0.4, 0.4)] * 22)
            b_mp4 = os.path.join(folder, "002_b.mp4")
            b_ov = os.path.join(folder, "002_b" + store.OVERLAP_SUFFIX)
            media.write_segment_video(b_mp4, b_images, 24, 16)
            media.write_segment_video(b_ov, _color_frames([(0.4, 0.4, 0.4)] * 5), 24, 16)
            entry_b = {
                "index": 2,
                "stem": "002_b",
                "frames": 27,
                "context_frames": 5,
                "carried_audio": False,
                "carried_from": stack_a["base_created"],
                "created": "2027-01-01T00:00:02Z",
                "latent_width": SIZE,
                "latent_height": SIZE,
                "video": {
                    "file": "002_b.mp4",
                    "fps": 24,
                    "width": SIZE,
                    "height": SIZE,
                    "frames": 22,
                    "color_space": "sRGB",
                    "codec": "H.264",
                    "overlap": {"file": "002_b" + store.OVERLAP_SUFFIX, "fps": 24},
                },
                "timeline": {"box": "b"},
            }
            raw_doc = document(
                [
                    box("a", frames=head_h + vis, trim_in=head_h, track="v1", start=0),
                    box("b", frames=22, cut=False, track="v1", start=vis),
                ],
                requires=["timeline-tracks-1", "clip-edits-1"],
                tracks=[{"id": "v1", "type": "video", "name": "V1"}],
            )
            stack_a["timeline"] = {"box": "a"}
            parsed = rules.parse(json.dumps(raw_doc))
            manifest = {"segments": [stack_a, entry_b], "stacks": [stack_a]}

            with (
                mock.patch.object(track_output.stacks, "substitute", return_value=(manifest, False)),
                mock.patch.object(media, "_blend_continuation_seam", wraps=media._blend_continuation_seam) as blend_spy,
            ):
                record, _ = track_output.build(folder, "seq", parsed, manifest, 16, quality="final")
                self.assertTrue(os.path.isfile(os.path.join(folder, record["file"])))
                self.assertGreaterEqual(blend_spy.call_count, 1)

    def test_nle_interchange_sets_stack_trim_in_and_full_source_frames(self):
        with tempfile.TemporaryDirectory() as folder:
            head_h, vis, tail_h = 6, 27, 6
            stack_entry, _, _ = _write_padded_stack_fixture(folder, head_h=head_h, vis=vis, tail_h=tail_h, ctx=0)
            stack_entry["timeline"] = {"box": "a"}
            raw_doc = document([box("a", frames=head_h + vis + tail_h, trim_in=head_h, trim_out=head_h + vis)])
            parsed = rules.parse(json.dumps(raw_doc))
            manifest = {"segments": [stack_entry], "stacks": [stack_entry]}
            ir = nle_interchange._collect_interchange_model(
                folder, "seq", parsed, manifest, allow_offline_media=False
            )
            clips = [c for c in ir.get("spine", []) if c.get("kind") == "clip"]
            self.assertEqual(len(clips), 1)
            clip = clips[0]
            self.assertEqual(clip["source_start"], head_h)
            self.assertEqual(clip["duration"], vis)
            self.assertEqual(clip["source_frames"], head_h + vis + tail_h)
            assets_list = ir["assets"].values() if isinstance(ir["assets"], dict) else ir["assets"]
            asset = next(a for a in assets_list if a["id"] == clip["asset_id"])
            self.assertEqual(asset["duration_frames"], head_h + vis + tail_h)

    def test_story_check_visible_range_and_native_edge_frames_for_padded_stack(self):
        with tempfile.TemporaryDirectory() as folder:
            head_h, vis, tail_h = 6, 27, 6
            stack_entry, _, _ = _write_padded_stack_fixture(folder, head_h=head_h, vis=vis, tail_h=tail_h, ctx=0)
            raw_doc = document([box("a", frames=head_h + vis + tail_h, trim_in=head_h, trim_out=head_h + vis)])
            parsed = rules.parse(json.dumps(raw_doc))
            ctx = types.SimpleNamespace(folder=folder, timeline=parsed, raw=raw_doc["boxes"])

            self.assertEqual(story_check._visible_range(ctx, 0, stack_entry), (head_h, head_h + vis))

            head_edges = story_check._native_edge_frames(ctx, stack_entry, tail=False, count=2, index=0)
            tail_edges = story_check._native_edge_frames(ctx, stack_entry, tail=True, count=2, index=0)
            self.assertEqual(len(head_edges), 2)
            self.assertEqual(len(tail_edges), 2)
            # Head visible edge is green (not red handle); tail visible edge is blue (not yellow handle).
            self.assertGreater(head_edges[0].mean(axis=(0, 1))[1], head_edges[0].mean(axis=(0, 1))[0] + 100)
            self.assertGreater(tail_edges[-1].mean(axis=(0, 1))[2], tail_edges[-1].mean(axis=(0, 1))[0] + 100)

    def test_visual_memory_stills_and_story_writer_offset_by_head_handle(self):
        with tempfile.TemporaryDirectory() as folder:
            head_h, vis, tail_h = 6, 27, 6
            stack_entry, _, _ = _write_padded_stack_fixture(folder, head_h=head_h, vis=vis, tail_h=tail_h, ctx=0)
            raw_doc = document([box("a", frames=head_h + vis + tail_h, trim_in=head_h, trim_out=head_h + vis)])
            parsed = rules.parse(json.dumps(raw_doc))
            manifest = {"segments": [], "stacks": [stack_entry]}

            # 1. stills.resolve_pixel_source
            resolved = {
                "folder": folder,
                "sequence_folder": folder,
                "entry": stack_entry,
                "patch_mode": "stack",
                "parsed": parsed,
                "manifest": manifest,
                "box_index": 0,
                "video_frame": 2,
            }
            with mock.patch.object(stacks, "ensure_clip_stack", return_value=stack_entry):
                _, _, _, _, vf = stills.resolve_pixel_source(resolved, {"box": "a", "moment": 2})
            self.assertEqual(vf, head_h + 2)

            # 2. still_continuity stack frame read
            src = {"kind": "video_frame", "patch_mode": "stack", "_folder": folder, "_stack_args": (parsed, manifest, 0, 0)}
            with mock.patch.object(stacks, "ensure_clip_stack", return_value=stack_entry):
                img = still_continuity.extract_frame_image(src, folder=folder)
            self.assertIsNotNone(img)
            arr = np.asarray(img, dtype=np.float32)
            # Frame 0 of visible is green, not red head handle.
            self.assertGreater(arr[..., 1].mean(), arr[..., 0].mean() + 100)

            # 3. visual_memory encode_clip_window receives stack_start = head_h + (win_start_clip - trim_in)
            captured_start = {}

            def _fake_encode_window(f, se, start, want, tw, th, vae, carry_audio=False):
                captured_start["start"] = start
                return torch.zeros((1, 24, 2, 2, 2)), None, None

            record = {
                "index": 1,
                "box": "a",
                "frame": head_h + 3,
                "trim_in": head_h,
                "trim_end": head_h + vis,
                "whole": False,
                "tokens": 2,
                "label": "a",
                "patches": [{"kind": "ai_chunk", "in": 0, "out": head_h + vis}],
            }
            with (
                mock.patch.object(stacks, "ensure_clip_stack", return_value=stack_entry),
                mock.patch.object(visual_memory, "_resolve_single_patch_latent_slice", return_value=None),
                mock.patch("h3_continuity.imported_videos.encode_clip_window", side_effect=_fake_encode_window),
            ):
                visual_memory.load_record_latent(
                    folder,
                    {1: stack_entry},
                    record,
                    vae=mock.MagicMock(),
                    width=SIZE,
                    height=SIZE,
                    manifest_box=[manifest],
                    timeline=parsed,
                )
            self.assertEqual(captured_start.get("start"), head_h + 3)

            # 4. story_writer._resolve_clip_active_display_media passes (head_h, head_h + vis)
            stack_entry["index"] = 1
            stack_entry["timeline"] = {"box": "a"}
            manifest["segments"] = [stack_entry]
            with (
                mock.patch.object(stacks, "_compose_clip", return_value=stack_entry),
                mock.patch.object(story_writer, "_build_chunk_media_spec", side_effect=lambda *a: a) as spec_spy,
            ):
                cm, _, _, _ = story_writer._resolve_clip_active_display_media(
                    "seq", folder, parsed, raw_doc, manifest, 0
                )
            self.assertIsNotNone(cm)
            self.assertEqual(spec_spy.call_args[0][3], head_h)
            self.assertEqual(spec_spy.call_args[0][4], head_h + vis)

    def test_timeline_node_loop_tail_bridge_visible_and_audio_pin_offset_by_head_handle(self):
        with tempfile.TemporaryDirectory() as folder:
            head_h, vis, tail_h = 6, 27, 6
            stack_entry, _, _ = _write_padded_stack_fixture(folder, head_h=head_h, vis=vis, tail_h=tail_h, ctx=0)
            stack_entry["timeline"] = {"box": "a"}
            raw_doc = document([box("a", frames=head_h + vis + tail_h, trim_in=head_h, trim_out=head_h + vis)])
            parsed = rules.parse(json.dumps(raw_doc))
            manifest = {"segments": [stack_entry], "stacks": [stack_entry]}

            # 1. _extract_visible_frames_srgb reads visible start (green) and visible end (blue), skipping handles
            with (
                mock.patch.object(timeline_node.stacks, "ensure_clip_stack", return_value=stack_entry),
                mock.patch.object(timeline_node.stacks, "_box_trim", return_value=(head_h, head_h + vis, head_h + vis + tail_h)),
                mock.patch.object(timeline_node.stacks, "_box_freeze", return_value=None),
                mock.patch.object(timeline_node.stacks, "_is_retimed", return_value=False),
                mock.patch.object(timeline_node.stacks, "_switch", return_value=None),
                mock.patch.object(timeline_node.stacks, "_active_patches", return_value=[({"kind": "ai_chunk"}, folder, stack_entry)]),
            ):
                frames = timeline_node._extract_visible_frames_srgb(
                    folder, parsed, manifest, 0, [0, vis - 1], SIZE, SIZE
                )
            self.assertEqual(frames.shape[0], 2)
            self.assertGreater(float(frames[0, ..., 1].mean()), float(frames[0, ..., 0].mean()) + 0.4)
            self.assertGreater(float(frames[1, ..., 2].mean()), float(frames[1, ..., 0].mean()) + 0.4)

            # 2. _resolve_edit_audio_pin offsets stacked clip waveforms by head_h (reads 0.55 visible audio, not 0.15 head handle)
            stack_entry["index"] = 1
            stack_b, _, _ = _write_padded_stack_fixture(folder, head_h=head_h, vis=vis, tail_h=tail_h, ctx=0, clip_id="b")
            stack_b["index"] = 2
            stack_b["timeline"] = {"box": "b"}
            raw_pair = document([
                box("a", prompt="<d>hello</d>", frames=head_h + vis + tail_h, trim_in=head_h, trim_out=head_h + vis),
                box("b", prompt="<d>world</d>", frames=head_h + vis + tail_h, trim_in=head_h, trim_out=head_h + vis),
            ])
            parsed_pair = rules.parse(json.dumps(raw_pair))
            manifest_pair = {"segments": [stack_entry, stack_b], "stacks": [stack_entry, stack_b]}
            bridge = {"box": "b", "mode": "edit", "left": 4, "right": 4, "lead": 0, "trail": 0, "frames": 8}

            def _ensure_side(f, p, m, idx, **kw):
                return stack_entry if idx == 0 else stack_b

            with (
                mock.patch.object(timeline_node.bridges, "_resolve_side", side_effect=lambda f, p, m, idx, **kw: (folder, stack_entry if idx == 0 else stack_b)),
                mock.patch.object(timeline_node.stacks, "ensure_clip_stack", side_effect=_ensure_side),
                mock.patch.object(timeline_node.stacks, "_box_freeze", return_value={"frame": 0, "frames": 1}),
            ):
                pinned, _ = timeline_node._resolve_edit_audio_pin(
                    folder, parsed_pair, manifest_pair, bridge, 0, 1, 8
                )
            self.assertIsNotNone(pinned)
            self.assertEqual(pinned["sample_rate"], RATE)
            # Both A's tail (first quarter) and B's visible head (last quarter) have amplitude 0.55
            # (not 0.15 head handle or 0.90 tail handle).
            w = pinned["waveform"][0, 0]
            self.assertAlmostEqual(float(w[: len(w) // 4].mean()), 0.55, places=3)
            self.assertAlmostEqual(float(w[3 * len(w) // 4 :].mean()), 0.55, places=3)

    def test_flatten_instant_cpu_48fps_interpolated_stack_scales_handles_and_checks_errors(self):
        with tempfile.TemporaryDirectory() as folder:
            head_h, vis, tail_h = 17, 22, 17  # on-grid 24 fps timeline frames
            fps = 48
            # At 48 fps (2x), head=34 red, visible=22 green + 22 blue = 44, tail=34 yellow => 112 frames
            colors = (
                [(0.95, 0.05, 0.05)] * (head_h * 2)
                + [(0.05, 0.90, 0.05)] * vis
                + [(0.05, 0.10, 0.95)] * vis
                + [(0.95, 0.90, 0.05)] * (tail_h * 2)
            )
            images = _color_frames(colors)
            s_head = timing.sample_at_frame(head_h, RATE)
            s_vis = timing.sample_at_frame(vis, RATE)
            s_tail = timing.sample_at_frame(tail_h, RATE)
            wave = torch.cat(
                [
                    torch.full((2, s_head), 0.15, dtype=torch.float32),
                    torch.full((2, s_vis), 0.55, dtype=torch.float32),
                    torch.full((2, s_tail), 0.90, dtype=torch.float32),
                ],
                dim=1,
            )
            stem = stacks.stem("a")
            mp4_file = stem + ".mp4"
            media.write_segment_video(os.path.join(folder, mp4_file), images, fps, 16, audio=(wave, RATE))
            stack_entry = {
                "stack": "a",
                "stem": stem,
                "frames": vis,
                "played": vis,
                "context_frames": 0,
                "trim_in": head_h,
                "trim_head_handle": head_h,
                "trim_tail_handle": tail_h,
                "audio_sample_rate": RATE,
                "latent_width": SIZE,
                "latent_height": SIZE,
                "video": {
                    "file": mp4_file,
                    "fps": fps,
                    "width": SIZE,
                    "height": SIZE,
                    "frames": len(colors),
                    "color_space": "sRGB",
                    "codec": "H.264",
                },
            }
            v_lat, a_lat = _make_latents(vis)
            store.save_segment(folder, stack_entry, v_lat, a_lat, wave)

            base_frames = head_h + vis + tail_h
            base_images = _color_frames([(0.2, 0.2, 0.2)] * base_frames)
            base_wave = torch.full((2, timing.sample_at_frame(base_frames, RATE)), 0.3, dtype=torch.float32)
            base_entry = {
                "index": 1,
                "stem": "001_a",
                "frames": base_frames,
                "context_frames": 0,
                "carried_audio": False,
                "audio_sample_rate": RATE,
                "created": "2027-01-01T00:00:00Z",
                "latent_width": SIZE,
                "latent_height": SIZE,
                "video": {
                    "file": "001_a.mp4",
                    "fps": 24,
                    "width": SIZE,
                    "height": SIZE,
                    "frames": base_frames,
                    "color_space": "sRGB",
                    "codec": "H.264",
                },
                "timeline": {"box": "a"},
            }
            media.write_segment_video(os.path.join(folder, "001_a.mp4"), base_images, 24, 16, audio=(base_wave, RATE))
            bv_lat, ba_lat = _make_latents(base_frames)
            store.save_segment(folder, base_entry, bv_lat, ba_lat, base_wave)
            manifest = {"segments": [base_entry], "stacks": [stack_entry], "takes": []}
            store.write_manifest(folder, manifest)

            raw_doc = document([box("a", frames=base_frames, trim_in=head_h, trim_out=head_h + vis)])
            parsed = rules.parse(json.dumps(raw_doc))

            # Verify build_full_video failure raises ValueError instead of silently continuing.
            with (
                mock.patch.object(flatten.stacks, "ensure_clip_stack", return_value=stack_entry),
                mock.patch.object(flatten.media, "build_full_video", return_value=(None, "simulated mux error")),
            ):
                with self.assertRaisesRegex(ValueError, "simulated mux error"):
                    flatten.flatten_instant_cpu(folder, copy.deepcopy(parsed), copy.deepcopy(manifest), 0, crf=16)

            # Verify 48 fps scaling slices [12, 12+54) native frames cleanly.
            with mock.patch.object(flatten.stacks, "ensure_clip_stack", return_value=stack_entry):
                result = flatten.flatten_instant_cpu(folder, parsed, manifest, 0, crf=16)

            flat_entry = result["entry"]
            flat_mp4 = os.path.join(folder, flat_entry["video"]["file"])
            self.assertEqual(flat_entry["video"]["fps"], fps)
            self.assertEqual(flat_entry["video"]["frames"], vis * 2)
            self.assertEqual(media._source_frames(flat_mp4, 0, None), vis * 2)

            edges = media.read_frames(flat_mp4, [0, vis * 2 - 1])
            first_rgb = edges[0].mean(axis=(0, 1))
            last_rgb = edges[vis * 2 - 1].mean(axis=(0, 1))
            self.assertGreater(first_rgb[1], first_rgb[0] + 100)  # green (visible start), not red
            self.assertGreater(last_rgb[2], last_rgb[0] + 100)  # blue (visible end), not yellow

    def test_partial_video_parts_and_encode_partial_honor_stack_head_handle(self):
        with tempfile.TemporaryDirectory() as folder:
            head_h, vis = 6, 33
            # Clip A is a head-trimmed stack (tail intact); Clip B continues from A with overlap; Clip C unrendered.
            stack_a, _, _ = _write_padded_stack_fixture(folder, head_h=head_h, vis=vis, tail_h=0, ctx=0, clip_id="a")
            stack_a["index"] = 1
            stack_a["created"] = "2027-01-01T00:00:01Z"
            stack_a["base_created"] = "2027-01-01T00:00:01Z"
            stack_a["timeline"] = {"box": "a"}

            b_vis = 17
            b_mp4 = os.path.join(folder, "002_b.mp4")
            b_ov = os.path.join(folder, "002_b" + store.OVERLAP_SUFFIX)
            media.write_segment_video(b_mp4, _color_frames([(0.4, 0.4, 0.4)] * b_vis), 24, 16)
            media.write_segment_video(b_ov, _color_frames([(0.4, 0.4, 0.4)] * 5), 24, 16)
            entry_b = {
                "index": 2,
                "stem": "002_b",
                "frames": b_vis + 5,
                "context_frames": 5,
                "carried_audio": False,
                "carried_from": stack_a["base_created"],
                "created": "2027-01-01T00:00:02Z",
                "latent_width": SIZE,
                "latent_height": SIZE,
                "video": {
                    "file": "002_b.mp4",
                    "fps": 24,
                    "width": SIZE,
                    "height": SIZE,
                    "frames": b_vis,
                    "color_space": "sRGB",
                    "codec": "H.264",
                    "overlap": {"file": "002_b" + store.OVERLAP_SUFFIX, "fps": 24},
                },
                "timeline": {"box": "b"},
            }

            c_vis = 22
            total_src = vis + b_vis + c_vis
            src_mp4 = "seq_source.mp4"
            media.write_segment_video(
                os.path.join(folder, src_mp4),
                _color_frames([(0.8, 0.2, 0.8)] * total_src),
                24,
                16,
            )
            source = {"slot": "video_1", "file": src_mp4, "frames": total_src}
            manifest = {"segments": [stack_a, entry_b], "stacks": [stack_a], "source": source}
            raw_doc = document(
                [
                    box("a", frames=head_h + vis, trim_in=head_h),
                    box("b", frames=b_vis, cut=False),
                    box("c", frames=c_vis, cut=True),
                ],
                requires=["clip-edits-1"],
            )
            parsed = rules.parse(json.dumps(raw_doc))

            found = partial_video.parts(parsed, manifest, done={0, 1})
            self.assertEqual(found[0], (stack_a, head_h, vis))
            self.assertEqual(found[1], (entry_b, 0, b_vis))
            self.assertEqual(found[2], (None, vis + b_vis, c_vis))

            captured = {}
            orig_build = media.build_full_video

            def _spy_build(path, windows, audio, crf, **kwargs):
                captured["windows"] = windows
                captured["seams"] = kwargs.get("seams")
                return orig_build(path, windows, audio, crf, **kwargs)

            with mock.patch.object(partial_video.media, "build_full_video", side_effect=_spy_build):
                record, _ = partial_video._encode_partial(
                    folder,
                    "seq",
                    parsed,
                    source,
                    found,
                    2,
                    "fp-test",
                    None,
                    16,
                    blend_seams=True,
                    stage_only=True,
                )
            self.assertIsNotNone(record)
            self.assertEqual(captured["windows"][0][1:], (head_h, vis))
            self.assertIsNotNone(captured["seams"][1])
            # Frame 0 of the partial video should be green (visible start of A), not red (baked head handle).
            out_path = os.path.join(folder, record["file"])
            edges = media.read_frames(out_path, [0])
            rgb0 = edges[0].mean(axis=(0, 1))
            self.assertGreater(rgb0[1], rgb0[0] + 100)

    def test_story_check_audio_seam_overlap_lag_uses_before_played_not_tail_handle(self):
        with tempfile.TemporaryDirectory() as folder:
            head_h, vis, tail_h, curr_ctx = 6, 27, 12, 5
            s_head = timing.sample_at_frame(head_h, RATE)
            s_vis = timing.sample_at_frame(vis, RATE)
            s_tail = timing.sample_at_frame(tail_h, RATE)
            s_ov = timing.sample_at_frame(curr_ctx, RATE)

            # Visible region carries a deterministic non-periodic broadband signal; baked tail handle is silence.
            gen = torch.Generator().manual_seed(42)
            vis_sig = (0.3 * torch.randn((1, s_vis), generator=gen, dtype=torch.float32)).repeat(2, 1)
            prev_wave = torch.cat(
                [
                    torch.zeros((2, s_head), dtype=torch.float32),
                    vis_sig,
                    torch.zeros((2, s_tail), dtype=torch.float32),
                ],
                dim=1,
            )
            # Next clip carries exact overlap from the end of before's visible region.
            curr_wave = torch.cat(
                [
                    vis_sig[:, -s_ov:],
                    vis_sig[:, :s_vis],
                ],
                dim=1,
            )

            before = {
                "stack": "a",
                "stem": stacks.stem("a"),
                "frames": vis,
                "played": vis,
                "context_frames": 0,
                "trim_in": head_h,
                "trim_head_handle": head_h,
                "trim_tail_handle": tail_h,
                "audio_sample_rate": RATE,
            }
            entry = {
                "index": 2,
                "stem": "002_b",
                "frames": curr_ctx + vis,
                "played": vis,
                "context_frames": curr_ctx,
                "carried_audio": True,
                "audio_sample_rate": RATE,
            }
            v_lat_a, a_lat_a = _make_latents(vis)
            v_lat_b, a_lat_b = _make_latents(curr_ctx + vis)
            store.save_segment(folder, before, v_lat_a, a_lat_a, prev_wave)
            store.save_segment(folder, entry, v_lat_b, a_lat_b, curr_wave)

            raw_doc = document(
                [
                    box("a", frames=head_h + vis + tail_h, trim_in=head_h, trim_out=head_h + vis),
                    box("b", frames=vis, cut=False),
                ]
            )
            parsed = rules.parse(json.dumps(raw_doc))
            ctx = types.SimpleNamespace(folder=folder, timeline=parsed, raw=raw_doc["boxes"])

            _, ol = story_check._evaluate_audio_seams(ctx, 0, before, 1, entry, continuous=True)
            self.assertEqual(ol["status"], "ok")
            self.assertAlmostEqual(float(ol["delay_ms"]), 0.0, delta=2.0)
            self.assertGreater(float(ol["correlation"]), 0.95)

    def test_timeline_node_loop_target_tail_carry_and_bridge_edge_offset_by_head_handle(self):
        with tempfile.TemporaryDirectory() as folder:
            head_h, vis, tail_h = 6, 22, 6
            stack_entry, _, _ = _write_padded_stack_fixture(folder, head_h=head_h, vis=vis, tail_h=tail_h, ctx=0)
            stack_entry["index"] = 1
            stack_entry["timeline"] = {"box": "a"}
            raw_doc = document([box("a", frames=head_h + vis + tail_h, trim_in=head_h, trim_out=head_h + vis)])
            parsed = rules.parse(json.dumps(raw_doc))
            manifest = {"segments": [stack_entry], "stacks": [stack_entry]}
            store.write_manifest(folder, manifest)

            # 1. _load_loop_target_image: stack fallback reads head_h (green), not 0 (red head handle).
            loop_info = {
                "source_kind": "segment",
                "source_box_index": 0,
                "base_dir": folder,
                "base_entry": stack_entry,
                "trim_in": head_h,
                "freeze": None,
                "patches_at_start": True,
                "has_layers": False,
            }
            with mock.patch.object(timeline_node.stacks, "ensure_clip_stack", return_value=stack_entry):
                loop_img = timeline_node._load_loop_target_image(
                    folder, parsed, manifest, loop_info, {}, {}, SIZE, SIZE
                )
            self.assertEqual(loop_img.shape[0], 1)
            self.assertGreater(float(loop_img[0, ..., 1].mean()), float(loop_img[0, ..., 0].mean()) + 0.4)

            # 2. _resolve_tail_carry: stack fallback encodes visible tail (blue, not yellow tail handle)
            # and visible audio (0.55, not 0.90 tail handle).
            ctx_frames = 5
            captured_tail = {}

            class _FakeVae:
                def encode(self, frames_t):
                    captured_tail["frames"] = frames_t.clone()
                    return torch.zeros((1, 24, timing.tokens_for_frames(frames_t.shape[0]), 2, 2))

            class _FakeAudioVae:
                audio_sample_rate = RATE

            def _fake_audio_chunked(audio_vae, wave, sr, frames, align="end"):
                captured_tail["wave"] = wave.clone()
                return torch.zeros((1, 32, 2, timing.ticks_for_frames(frames)))

            fake_patch = {
                "id": "p1",
                "kind": "ai_chunk",
                "in_frame": 0,
                "out_frame": head_h + vis,
                "audio_mode": "regenerate",
                "fade_in": 2,
                "fade_out": 2,
            }
            with (
                mock.patch.object(timeline_node.stacks, "_active_patches", return_value=[(fake_patch, folder, None)]),
                mock.patch.object(timeline_node.stacks, "ensure_clip_stack", return_value=stack_entry),
                mock.patch("h3_continuity.chunked_encode.encode_audio_chunked", side_effect=_fake_audio_chunked),
            ):
                tail_v, tail_a, guide = timeline_node._resolve_tail_carry(
                    folder, parsed, 0, stack_entry, ctx_frames, True, _FakeVae(), _FakeAudioVae(), width=SIZE, height=SIZE
                )
            self.assertEqual(tail_v.shape[2], timing.tokens_for_frames(ctx_frames))
            self.assertEqual(tail_a.shape[-1], timing.ticks_for_frames(ctx_frames))
            # Last frame of visible tail is blue (not yellow tail handle); audio mean is ~0.55 (not 0.90).
            self.assertGreater(float(guide[0, ..., 2].mean()), float(guide[0, ..., 0].mean()) + 0.4)
            self.assertAlmostEqual(float(captured_tail["wave"].mean()), 0.55, places=3)

            # 3. _resolve_bridge_edge: "after" reads visible head (green), "before" reads visible tail (blue).
            edge_frames = 5
            bridge_frames = {}

            class _BridgeVae:
                def __init__(self, key):
                    self.key = key

                def encode(self, frames_t):
                    bridge_frames[self.key] = frames_t.clone()
                    return torch.zeros((1, 24, timing.tokens_for_frames(frames_t.shape[0]), 2, 2))

            with (
                mock.patch.object(timeline_node.stacks, "_resolve_base_entry", return_value=(folder, stack_entry)),
                mock.patch.object(timeline_node.stacks, "_active_patches", return_value=[(fake_patch, folder, None)]),
                mock.patch.object(timeline_node.stacks, "ensure_clip_stack", return_value=stack_entry),
            ):
                timeline_node._resolve_bridge_edge(
                    folder, parsed, manifest, 0, edge_frames, "after", SIZE, SIZE, False, _BridgeVae("after"), None
                )
                timeline_node._resolve_bridge_edge(
                    folder, parsed, manifest, 0, edge_frames, "before", SIZE, SIZE, False, _BridgeVae("before"), None
                )
            # "after" starts at visible head (green, not red head handle).
            self.assertGreater(
                float(bridge_frames["after"][0, ..., 1].mean()),
                float(bridge_frames["after"][0, ..., 0].mean()) + 0.4,
            )
            # "before" ends at visible tail (blue, not yellow tail handle).
            self.assertGreater(
                float(bridge_frames["before"][-1, ..., 2].mean()),
                float(bridge_frames["before"][-1, ..., 0].mean()) + 0.4,
            )


if __name__ == "__main__":
    unittest.main()
