import hashlib
import math
import os
import shutil
import tempfile
import unittest
from fractions import Fraction

import av
import numpy as np
import torch
from PIL import Image

from h3_continuity import imported_videos, media, store, takes


def _make_sine_waveform(frames_24fps: int, sample_rate: int = 48000, channels: int = 2, freq: float = 440.0) -> torch.Tensor:
    total = round(frames_24fps * sample_rate / 24)
    t = torch.arange(total, dtype=torch.float32) / float(sample_rate)
    tone = 0.25 * torch.sin(2.0 * math.pi * freq * t)
    if channels == 1:
        return tone.unsqueeze(0)
    return torch.stack([tone, -tone], dim=0)


def _write_clean_mp4(path: str, width: int, height: int, frames: int, fps: int = 24, *, with_audio: bool = False,
                     sample_rate: int = 48000, channels: int = 2):
    """Write a clean CFR H.264 MP4 with max_b_frames=0 and optional stereo/mono AAC audio."""
    waveform = _make_sine_waveform(round(frames * 24 / fps), sample_rate=sample_rate, channels=channels) if with_audio else None
    with av.open(path, mode="w") as container:
        vstream = media._add_video_stream(container, fps, width, height, crf=18, codec="H.264", preset="veryfast")
        astream = media._add_audio_stream(container, waveform, sample_rate) if waveform is not None else None
        for idx in range(frames):
            arr = np.zeros((height, width, 3), dtype=np.uint8)
            arr[:, :, 0] = min(255, 20 + idx * 4)
            arr[:, :, 1] = 60
            arr[:, :, 2] = 140
            frame = av.VideoFrame.from_ndarray(arr, format="rgb24")
            frame = frame.reformat(width=width, height=height, format=vstream.pix_fmt,
                                   dst_colorspace=vstream.codec_context.colorspace)
            container.mux(vstream.encode(frame))
        container.mux(vstream.encode(None))
        if astream is not None:
            media._mux_audio(container, astream, waveform, sample_rate)


def _write_rotated_vfr_bframe_mp4(path: str, raw_width: int = 160, raw_height: int = 120, rotation: int = 90):
    """Write a VFR MP4 with B-frames (max_b_frames=2) and display rotation metadata.

    Paints a bright red square in the raw top-right corner; after 90-degree CCW rotation
    (upright dimensions raw_height x raw_width), that marker must land in the top-left corner.
    Returns expected duration in seconds.
    """
    pts_ms = [
        0, 20, 70, 150, 175, 220, 300, 340, 410, 480, 500, 560, 640,
        700, 750, 820, 900, 940, 1000, 1060, 1140, 1200, 1270, 1340, 1400, 1460,
    ]
    with av.open(path, mode="w") as container:
        vstream = container.add_stream("libx264", rate=30)
        vstream.width = raw_width
        vstream.height = raw_height
        vstream.pix_fmt = "yuv420p"
        vstream.codec_context.time_base = Fraction(1, 1000)
        vstream.time_base = Fraction(1, 1000)
        vstream.codec_context.max_b_frames = 2
        vstream.options = {"crf": "18", "preset": "veryfast"}
        if rotation:
            vstream.set_display_rotation(rotation)
        for ms in pts_ms:
            arr = np.full((raw_height, raw_width, 3), 20, dtype=np.uint8)
            arr[:40, -40:, 0] = 240
            arr[:40, -40:, 1] = 10
            arr[:40, -40:, 2] = 10
            frame = av.VideoFrame.from_ndarray(arr, format="rgb24")
            frame.pts = ms
            frame.time_base = Fraction(1, 1000)
            container.mux(vstream.encode(frame))
        container.mux(vstream.encode(None))
    # Approximate duration from pts_ms (1.5s)
    return 1.5


def _write_odd_dim_mkv(path: str, width: int = 121, height: int = 81, frames: int = 15, fps: int = 30):
    """Write a non-MP4 (MKV) 30fps video with odd dimensions using yuv444p."""
    with av.open(path, mode="w") as container:
        vstream = container.add_stream("libx264", rate=fps)
        vstream.width = width
        vstream.height = height
        vstream.pix_fmt = "yuv444p"
        vstream.options = {"crf": "18", "preset": "veryfast"}
        for idx in range(frames):
            arr = np.full((height, width, 3), (idx * 12) % 250, dtype=np.uint8)
            frame = av.VideoFrame.from_ndarray(arr, format="rgb24")
            container.mux(vstream.encode(frame))
        container.mux(vstream.encode(None))


class ImportedVideosIngestTests(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="h3c-import-ingest-")
        self.folder = os.path.join(self.root, "seq")
        self.src_dir = os.path.join(self.root, "src")
        os.makedirs(self.folder, exist_ok=True)
        os.makedirs(self.src_dir, exist_ok=True)

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def test_recommended_timeline_size_aspect_ratios(self):
        cases = [
            ((1920, 1080), (1344, 768)),
            ((1080, 1920), (768, 1344)),
            ((1024, 1024), (1024, 1024)),
            ((720, 1280), (736, 1280)),
        ]
        for (w, h), expected in cases:
            got = imported_videos.recommended_timeline_size(w, h)
            self.assertEqual(got, expected, f"size mismatch for {(w, h)}")
            self.assertEqual(got[0] % 32, 0)
            self.assertEqual(got[1] % 32, 0)
            self.assertGreaterEqual(got[0], 32)
            self.assertGreaterEqual(got[1], 32)

    def test_ingest_clean_24fps_mp4_fast_copy_with_audio(self):
        src = os.path.join(self.src_dir, "clean_24fps.mp4")
        _write_clean_mp4(src, 160, 96, frames=48, fps=24, with_audio=True, sample_rate=48000, channels=2)

        res = imported_videos.ingest_video(self.folder, src, box_id="box_clean", source_name="clean_24fps.mp4", seed=424242)
        self.assertTrue(res["ok"])
        self.assertFalse(res["normalized"])
        self.assertEqual(res["frames"], 48)
        self.assertEqual(res["width"], 160)
        self.assertEqual(res["height"], 96)
        self.assertEqual(res["fps"], 24)
        self.assertTrue(res["has_audio"])

        entry = res["entry"]
        self.assertTrue(entry["imported"])
        self.assertFalse(entry["has_latents"])
        self.assertEqual(entry["frames"], 48)
        self.assertEqual(entry["played"], 48)
        self.assertEqual(entry["timeline"]["box"], "box_clean")
        self.assertEqual(entry["timeline"]["seed"], 424242)
        self.assertTrue(entry["timeline"]["imported"])
        self.assertEqual(entry["timeline"]["source_name"], "clean_24fps.mp4")

        self.assertFalse(store.has_segment_latents(self.folder, entry))
        self.assertTrue(store.has_segment_media(self.folder, entry))
        # Missing video file or non-dict must report False
        missing_video_entry = {**entry, "video": {"file": "nonexistent.mp4"}}
        self.assertFalse(store.has_segment_media(self.folder, missing_video_entry))
        self.assertFalse(store.has_segment_media(self.folder, None))
        # Native (non-imported) entry with .mp4 + .safetensors has both latents and media
        native_like = {k: v for k, v in entry.items() if k != "imported"}
        self.assertTrue(store.has_segment_latents(self.folder, native_like))
        self.assertTrue(store.has_segment_media(self.folder, native_like))

        thumb_path = os.path.join(self.folder, f"{entry['stem']}_last.png")
        self.assertTrue(os.path.isfile(thumb_path))
        with Image.open(thumb_path) as img:
            self.assertEqual(img.size, (160, 96))

        wave = store.load_waveform(self.folder, entry)
        self.assertIsNotNone(wave)
        self.assertEqual(wave.dtype, torch.float32)
        self.assertEqual(wave.shape[0], 2)
        self.assertAlmostEqual(wave.shape[1], 96000, delta=64)
        self.assertGreater(float(wave.abs().max()), 0.05)

        manifest = store.load_manifest(self.folder)
        self.assertEqual(len(manifest["segments"]), 1)
        self.assertEqual(manifest["segments"][0]["stem"], entry["stem"])
        safetensors_files = [f for f in os.listdir(self.folder) if f.endswith(".safetensors")]
        self.assertEqual(safetensors_files, [f"{entry['stem']}.safetensors"])

    def test_ingest_rotated_vfr_bframe_video(self):
        src = os.path.join(self.src_dir, "phone_vfr_rot90.mp4")
        expected_dur = _write_rotated_vfr_bframe_mp4(src, raw_width=160, raw_height=120, rotation=90)

        res = imported_videos.ingest_video(self.folder, src, box_id="box_vfr", source_name="phone_vfr_rot90.mp4", seed=77)
        self.assertTrue(res["ok"])
        self.assertTrue(res["normalized"])
        # 160x120 rotated 90 degrees upright -> 120x160 (portrait)
        self.assertEqual(res["width"], 120)
        self.assertEqual(res["height"], 160)
        self.assertEqual(res["width"] % 2, 0)
        self.assertEqual(res["height"] % 2, 0)
        self.assertEqual(res["fps"], 24)
        self.assertAlmostEqual(res["frames"], round(expected_dur * 24), delta=2)

        entry = res["entry"]
        self.assertEqual(entry["video"]["fps"], 24)
        self.assertEqual(entry["video"]["width"], 120)
        self.assertEqual(entry["video"]["height"], 160)
        self.assertEqual(entry["video"]["frames"], res["frames"])
        # Portrait recommended_size must also be portrait (height > width)
        rec_w, rec_h = res["recommended_size"]
        self.assertLess(rec_w, rec_h)

        out_mp4 = os.path.join(self.folder, entry["video"]["file"])
        out_probe = imported_videos.probe_video(out_mp4)
        self.assertTrue(out_probe["fast_copy_eligible"])
        self.assertEqual(out_probe["rotation_ccw"], 0)
        self.assertFalse(out_probe["has_b_frames"])
        self.assertFalse(out_probe["is_vfr"])
        with av.open(out_mp4) as container:
            vstream = container.streams.video[0]
            self.assertFalse(vstream.codec_context.has_b_frames)
            pkts = [(p.pts, p.dts) for p in container.demux(vstream) if p.size]
            self.assertEqual(len(pkts), res["frames"])
            self.assertEqual([pts for pts, _ in pkts], sorted(pts for pts, _ in pkts))
            self.assertTrue(all(pts == dts for pts, dts in pkts))

        with av.open(out_mp4) as container:
            first_frame = next(container.decode(video=0))
            self.assertEqual(first_frame.rotation, 0)
            rgb = first_frame.to_ndarray(format="rgb24")
            self.assertEqual(rgb.shape[:2], (160, 120))
            # Red marker from raw top-right must now be in upright top-left
            top_left = rgb[5:30, 5:30].mean(axis=(0, 1))
            bottom_right = rgb[-30:-5, -30:-5].mean(axis=(0, 1))
            self.assertGreater(top_left[0], 180)
            self.assertLess(top_left[1], 60)
            self.assertLess(bottom_right[0], 60)

        # Also verify non-MP4 30fps odd-dimension video pads to even dimensions & normalizes to 24fps
        odd_src = os.path.join(self.src_dir, "odd_30fps.mkv")
        _write_odd_dim_mkv(odd_src, width=121, height=81, frames=15, fps=30)
        odd_res = imported_videos.ingest_video(self.folder, odd_src, box_id="box_odd", source_name="odd_30fps.mkv", seed=88)
        self.assertTrue(odd_res["normalized"])
        self.assertEqual(odd_res["width"], 122)
        self.assertEqual(odd_res["height"], 82)
        self.assertEqual(odd_res["fps"], 24)
        self.assertEqual(odd_res["frames"], 12)

    def test_ingest_silent_video(self):
        src = os.path.join(self.src_dir, "silent.mp4")
        _write_clean_mp4(src, 128, 96, frames=24, fps=24, with_audio=False)

        res = imported_videos.ingest_video(self.folder, src, box_id="box_silent", source_name="silent.mp4", seed=123)
        self.assertTrue(res["ok"])
        self.assertFalse(res["has_audio"])
        self.assertIsNone(res.get("audio_sample_rate"))

        entry = res["entry"]
        self.assertIsNone(entry.get("audio_sample_rate"))
        self.assertNotIn("audio_sample_rate", entry)

        st_path = os.path.join(self.folder, f"{entry['stem']}.safetensors")
        self.assertTrue(os.path.isfile(st_path))
        self.assertFalse(store.has_segment_latents(self.folder, entry))
        self.assertTrue(store.has_segment_media(self.folder, entry))
        # Missing video file or non-dict must report False
        missing_video_entry = {**entry, "video": {"file": "nonexistent.mp4"}}
        self.assertFalse(store.has_segment_media(self.folder, missing_video_entry))
        self.assertFalse(store.has_segment_media(self.folder, None))
        # Native (non-imported) entry with .mp4 + .safetensors has both latents and media
        native_like = {k: v for k, v in entry.items() if k != "imported"}
        self.assertTrue(store.has_segment_latents(self.folder, native_like))
        self.assertTrue(store.has_segment_media(self.folder, native_like))
        self.assertIsNone(store.load_waveform(self.folder, entry))

        parsed_meta = takes.read_entry(st_path)
        self.assertIsInstance(parsed_meta, dict)
        self.assertEqual(parsed_meta["stem"], entry["stem"])
        self.assertTrue(parsed_meta["imported"])
        self.assertEqual(parsed_meta["timeline"]["seed"], 123)

    def test_ingest_rejects_corrupt_or_non_video_file(self):
        bad_txt = os.path.join(self.src_dir, "not_a_video.mp4")
        with open(bad_txt, "wb") as f:
            f.write(b"definitely not a valid mp4 video file content")

        with self.assertRaises(ValueError):
            imported_videos.ingest_video(self.folder, bad_txt, box_id="box_bad", source_name="not_a_video.mp4", seed=1)

        empty_file = os.path.join(self.src_dir, "empty.mp4")
        with open(empty_file, "wb"):
            pass
        with self.assertRaises(ValueError):
            imported_videos.ingest_video(self.folder, empty_file, box_id="box_empty", source_name="empty.mp4", seed=2)

        self.assertEqual(os.listdir(self.folder), [])

    def test_ingest_unique_created_timestamps_and_relink_replaces_box_id(self):
        src1 = os.path.join(self.src_dir, "clip1.mp4")
        src2 = os.path.join(self.src_dir, "clip2.mp4")
        src3 = os.path.join(self.src_dir, "clip1_relinked.mp4")
        _write_clean_mp4(src1, 96, 64, frames=24, fps=24, with_audio=False)
        _write_clean_mp4(src2, 96, 64, frames=24, fps=24, with_audio=False)
        _write_clean_mp4(src3, 128, 96, frames=36, fps=24, with_audio=False)

        r1 = imported_videos.ingest_video(self.folder, src1, box_id="boxA", source_name="clip1.mp4", seed=10)
        r2 = imported_videos.ingest_video(self.folder, src2, box_id="boxB", source_name="clip2.mp4", seed=20)
        self.assertNotEqual(r1["entry"]["created"], r2["entry"]["created"])
        self.assertGreater(r2["entry"]["created"], r1["entry"]["created"])

        r3 = imported_videos.ingest_video(self.folder, src3, box_id="boxA", source_name="clip1_relinked.mp4", seed=30)
        self.assertGreater(r3["entry"]["created"], r2["entry"]["created"])

        manifest = store.load_manifest(self.folder)
        self.assertEqual(len(manifest["segments"]), 2)
        by_box = {store.box_of(seg): seg for seg in manifest["segments"]}
        self.assertEqual(set(by_box.keys()), {"boxA", "boxB"})
        self.assertEqual(by_box["boxA"]["frames"], 36)
        self.assertEqual(by_box["boxA"]["source_name"], "clip1_relinked.mp4")

        archived = takes.saved_takes(self.folder)
        self.assertEqual(len(archived), 1)
        self.assertIsNotNone(archived[0]["entry"])
        self.assertEqual(archived[0]["entry"]["created"], r1["entry"]["created"])
        self.assertEqual(archived[0]["entry"]["source_name"], "clip1.mp4")

    def test_latent_cache_roundtrip_keeps_segment_safetensors_immutable(self):
        src = os.path.join(self.src_dir, "short.mp4")
        _write_clean_mp4(src, 128, 96, frames=24, fps=24, with_audio=True)

        res = imported_videos.ingest_video(self.folder, src, box_id="box_cache", source_name="short.mp4", seed=99)
        entry = res["entry"]
        st_path = os.path.join(self.folder, f"{entry['stem']}.safetensors")
        stat_before = os.stat(st_path)
        with open(st_path, "rb") as f:
            hash_before = hashlib.sha256(f.read()).hexdigest()

        v_lat = torch.randn(1, 24, 12, 6, 8, dtype=torch.float32)
        a_lat = torch.randn(1, 32, 2, 65, dtype=torch.float32)

        expected_cache = os.path.join(
            self.folder,
            ".latent_cache",
            f"{hashlib.sha1(entry['created'].encode('utf-8')).hexdigest()[:16]}_640x384.safetensors",
        )
        self.assertEqual(imported_videos.latent_cache_path(self.folder, entry["created"], 640, 384), expected_cache)
        self.assertIsNone(imported_videos.load_cached_latents(self.folder, entry, 640, 384))

        saved_path = imported_videos.save_cached_latents(self.folder, entry, 640, 384, v_lat, a_lat, padded_frames=39)
        self.assertEqual(saved_path, expected_cache)
        self.assertTrue(os.path.isfile(saved_path))

        loaded = imported_videos.load_cached_latents(self.folder, entry, 640, 384)
        self.assertIsNotNone(loaded)
        loaded_v, loaded_a, padded = loaded
        self.assertEqual(padded, 39)
        self.assertTrue(torch.equal(loaded_v, v_lat))
        self.assertTrue(torch.equal(loaded_a, a_lat))

        # Different resolution is an independent cache entry (miss)
        self.assertIsNone(imported_videos.load_cached_latents(self.folder, entry, 512, 288))

        # Original <stem>.safetensors is 100% immutable
        stat_after = os.stat(st_path)
        with open(st_path, "rb") as f:
            hash_after = hashlib.sha256(f.read()).hexdigest()
        self.assertEqual(stat_before.st_mtime_ns, stat_after.st_mtime_ns)
        self.assertEqual(stat_before.st_size, stat_after.st_size)
        self.assertEqual(hash_before, hash_after)

        # Strictly one .safetensors file directly inside sequence folder
        top_safetensors = [f for f in os.listdir(self.folder) if f.endswith(".safetensors")]
        self.assertEqual(top_safetensors, [f"{entry['stem']}.safetensors"])


if __name__ == "__main__":
    unittest.main()
