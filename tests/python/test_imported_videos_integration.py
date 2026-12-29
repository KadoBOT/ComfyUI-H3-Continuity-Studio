"""Integration tests for Task 5: Stacks, Track Export, Takes, Flatten & Project Store with imported videos."""

import datetime
import json
import math
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import av
import numpy as np
import torch

from tests.continuity_support import enable_comfy_cpu

enable_comfy_cpu()

import folder_paths  # noqa: E402
from h3_continuity import (  # noqa: E402
    flatten,
    imported_videos,
    media,
    nodes,
    patches,
    project_store,
    stacks,
    store,
    takes,
    timeline as rules,
    timing,
    track_output,
)


def _make_sine_waveform(frames_24fps: int, sample_rate: int = 48000, channels: int = 2, freq: float = 440.0) -> torch.Tensor:
    total = round(frames_24fps * sample_rate / 24)
    t = torch.arange(total, dtype=torch.float32) / float(sample_rate)
    tone = 0.25 * torch.sin(2.0 * math.pi * freq * t)
    if channels == 1:
        return tone.unsqueeze(0)
    return torch.stack([tone, -tone], dim=0)


def _write_clean_mp4(
    path: str,
    width: int,
    height: int,
    frames: int,
    fps: int = 24,
    *,
    with_audio: bool = False,
    sample_rate: int = 48000,
    rgb: tuple[int, int, int] = (40, 90, 180),
) -> None:
    waveform = _make_sine_waveform(round(frames * 24 / fps), sample_rate=sample_rate) if with_audio else None
    with av.open(path, mode="w") as container:
        vstream = media._add_video_stream(container, fps, width, height, crf=18, codec="H.264", preset="veryfast")
        astream = media._add_audio_stream(container, waveform, sample_rate) if waveform is not None else None
        for idx in range(frames):
            arr = np.zeros((height, width, 3), dtype=np.uint8)
            arr[:, :, 0] = min(255, rgb[0] + (idx % 40))
            arr[:, :, 1] = rgb[1]
            arr[:, :, 2] = rgb[2]
            frame = av.VideoFrame.from_ndarray(arr, format="rgb24")
            frame = frame.reformat(
                width=width,
                height=height,
                format=vstream.pix_fmt,
                dst_colorspace=vstream.codec_context.colorspace,
            )
            container.mux(vstream.encode(frame))
        container.mux(vstream.encode(None))
        if astream is not None:
            media._mux_audio(container, astream, waveform, sample_rate)


class ImportedVideosIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="h3c-import-int-")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.output_dir = self.root / "output"
        self.sequences_dir = self.output_dir / "h3_sequences"
        self.user_dir = self.root / "user"
        self.system_dir = self.user_dir / "__system"
        self.src_dir = self.root / "src"
        self.sequences_dir.mkdir(parents=True, exist_ok=True)
        self.system_dir.mkdir(parents=True, exist_ok=True)
        self.src_dir.mkdir(parents=True, exist_ok=True)

        self.addCleanup(mock.patch.stopall)
        mock.patch.object(
            folder_paths,
            "get_system_user_directory",
            side_effect=lambda name="system": str(self.system_dir / name),
        ).start()
        mock.patch.object(folder_paths, "get_user_directory", return_value=str(self.user_dir)).start()
        mock.patch.object(folder_paths, "get_output_directory", return_value=str(self.output_dir)).start()
        mock.patch.object(nodes, "sequences_root", return_value=str(self.sequences_dir)).start()
        mock.patch("h3_continuity.takes.busy", return_value=False).start()
        mock.patch("h3_continuity.timeline_api.service.authorize_sequence", return_value=None).start()
        takes.clear_takes_cache()

    def _seq_folder(self, name: str) -> str:
        folder = str(self.sequences_dir / name)
        os.makedirs(folder, exist_ok=True)
        return folder

    def test_stacks_scales_mismatched_resolution_patch_back_to_imported_base_size(self):
        folder = self._seq_folder("seq_stack_res")
        src_mp4 = str(self.src_dir / "hd_clip.mp4")
        _write_clean_mp4(src_mp4, 640, 360, 48, fps=24, with_audio=False, rgb=(20, 40, 200))
        ingested = imported_videos.ingest_video(folder, src_mp4, "imp1", "hd_clip.mp4", seed=101)
        base_entry = ingested["entry"]

        # Create a 320x192 single-pass unfaded full-clip AI patch targeting [12, 36) of the 48f imported clip.
        patch_id = "p_ai_1"
        patch_stem = f"patch@{patch_id}"
        patch_mp4 = os.path.join(folder, f"{patch_stem}.mp4")
        _write_clean_mp4(patch_mp4, 320, 192, 48, fps=24, with_audio=False, rgb=(210, 40, 30))
        patch_entry = {
            "patch": patch_id,
            "stem": patch_stem,
            "frames": 48,
            "played": 48,
            "context_frames": 0,
            "patch_origin_frame": 0,
            "base_take": base_entry["created"],
            "created": "2026-12-05T10:00:00.000001",
            "video": {
                "file": f"{patch_stem}.mp4",
                "fps": 24,
                "width": 320,
                "height": 192,
                "frames": 48,
                "color_space": "sRGB",
                "codec": "H.264",
            },
            "timeline": {
                "box": "imp1",
                "patch": patch_id,
                "source_take": base_entry["created"],
                "patch_window": {"is_full_clip": True},
            },
        }
        store.save_segment(
            folder,
            patch_entry,
            torch.zeros((1, 24, timing.tokens_for_frames(56), 12, 20)),
            torch.zeros((1, 32, 2, timing.ticks_for_frames(56))),
            None,
        )
        manifest = store.load_manifest(folder)
        manifest["patches"] = [patch_entry]
        store.write_manifest(folder, manifest)

        tl_doc = {
            "version": 1,
            "requires": ["clip-edits-1", "imported-videos-1"],
            "boxes": [
                {
                    "id": "imp1",
                    "frames": 48,
                    "exact": True,
                    "cut": True,
                    "imported": True,
                    "import_name": "hd_clip.mp4",
                    "prompt": "",
                    "seed": 101,
                    "patches": [
                        {
                            "id": patch_id,
                            "kind": "ai_chunk",
                            "in_frame": 12,
                            "out_frame": 36,
                            "fade_in": 0,
                            "fade_out": 0,
                            "audio_mode": "keep_original",
                        }
                    ],
                }
            ],
        }
        parsed = rules.parse(json.dumps(tl_doc))
        stack_entry = stacks.ensure_clip_stack(folder, parsed, manifest, 0, crf=18)
        self.assertIsNotNone(stack_entry)
        self.assertEqual(stack_entry.get("stack"), "imp1")
        self.assertEqual((stack_entry["video"]["width"], stack_entry["video"]["height"]), (640, 360))
        stack_path = os.path.join(folder, stack_entry["video"]["file"])
        _, _, probe_w, probe_h, _, _ = media._signature(stack_path)
        self.assertEqual((probe_w, probe_h), (640, 360))
        # Verify unpatched frame 4 keeps blue base pixels and patched frame 20 carries red patch pixels.
        frames = media.read_frames(stack_path, [4, 20])
        self.assertGreater(int(frames[4][180, 320, 2]), int(frames[4][180, 320, 0]))
        self.assertGreater(int(frames[20][180, 320, 0]), int(frames[20][180, 320, 2]))

    def test_track_output_mixed_orientation_uses_smallest_area_tuple(self):
        folder = self._seq_folder("seq_tracks_mix")
        land_mp4 = str(self.src_dir / "land.mp4")
        port_mp4 = str(self.src_dir / "port.mp4")
        _write_clean_mp4(land_mp4, 640, 360, 24, fps=24, with_audio=False, rgb=(30, 120, 200))
        _write_clean_mp4(port_mp4, 360, 640, 24, fps=24, with_audio=False, rgb=(200, 120, 30))
        imported_videos.ingest_video(folder, land_mp4, "land1", "land.mp4", seed=11)
        imported_videos.ingest_video(folder, port_mp4, "port2", "port.mp4", seed=22)

        tl_doc = {
            "version": 1,
            "requires": ["timeline-tracks-1", "imported-videos-1"],
            "tracks": [{"id": "v1", "type": "video", "name": "V1"}],
            "boxes": [
                {
                    "id": "land1",
                    "frames": 24,
                    "exact": True,
                    "cut": True,
                    "imported": True,
                    "import_name": "land.mp4",
                    "prompt": "",
                    "seed": 11,
                    "track": "v1",
                    "start": 0,
                },
                {
                    "id": "port2",
                    "frames": 24,
                    "exact": True,
                    "cut": True,
                    "imported": True,
                    "import_name": "port.mp4",
                    "prompt": "",
                    "seed": 22,
                    "track": "v1",
                    "start": 24,
                },
            ],
        }
        parsed = rules.parse(json.dumps(tl_doc))
        manifest = store.load_manifest(folder)
        record, note = track_output.build(folder, "seq_tracks_mix", parsed, manifest, crf=18, mode="full")
        self.assertIsNotNone(record, note)
        out_path = os.path.join(folder, record["file"])
        _, _, out_w, out_h, _, _ = media._signature(out_path)
        self.assertIn((out_w, out_h), {(640, 360), (360, 640)})
        self.assertNotEqual((out_w, out_h), (360, 360))

        # Also check strictly smaller portrait area (288x512 = 147,456 < 640x360 = 230,400) picks exact (288, 512).
        folder2 = self._seq_folder("seq_tracks_mix_small")
        small_port_mp4 = str(self.src_dir / "small_port.mp4")
        _write_clean_mp4(small_port_mp4, 288, 512, 24, fps=24, with_audio=False, rgb=(180, 90, 40))
        imported_videos.ingest_video(folder2, land_mp4, "land1", "land.mp4", seed=11)
        imported_videos.ingest_video(folder2, small_port_mp4, "port2", "small_port.mp4", seed=22)
        manifest2 = store.load_manifest(folder2)
        record2, note2 = track_output.build(folder2, "seq_tracks_mix_small", parsed, manifest2, crf=18, mode="full")
        self.assertIsNotNone(record2, note2)
        _, _, out_w2, out_h2, _, _ = media._signature(os.path.join(folder2, record2["file"]))
        self.assertEqual((out_w2, out_h2), (288, 512))

    def test_takes_switch_between_native_and_imported_returns_box_patch(self):
        seq_name = "seq_takes_imp"
        folder = self._seq_folder(seq_name)
        src_mp4 = str(self.src_dir / "beach.mov")
        _write_clean_mp4(src_mp4, 320, 192, 120, fps=24, with_audio=False)
        ingested = imported_videos.ingest_video(folder, src_mp4, "b1", "beach.mov", seed=111)
        imp_entry = ingested["entry"]

        # Archive the imported take into takes/ (simulating user clicking "Regenerate with H3").
        manifest = store.load_manifest(folder)
        store.archive_box(folder, manifest, "b1", datetime.datetime(2026, 12, 5, 10, 0, 0))
        imp_take_folder = manifest["takes"][-1]["folder"]

        # Save a native 90f take for b1 (seed=777) and a continuing native box 2 (b2, context_frames=39).
        native_tl_doc = {
            "version": 1,
            "boxes": [
                {"id": "b1", "frames": 90, "cut": True, "prompt": "Beach scene", "seed": 777},
                {"id": "b2", "frames": 68, "cut": False, "prompt": "Wave crashes", "seed": 888},
            ],
        }
        parsed_native = rules.parse(json.dumps(native_tl_doc))
        known = dict(width=320, height=192, context_frames=39, carry_audio=False, ref_image_size="match", audio_context_frames=0)
        b1_layout = rules.layout_key(parsed_native, 0, 39)
        b1_settings = rules.box_settings(True, "t2va", 320, 192, 39, False, "match", audio_context_frames=0)

        b1_stem = store.free_stem(folder, manifest, 1)
        b1_mp4 = os.path.join(folder, f"{b1_stem}.mp4")
        _write_clean_mp4(b1_mp4, 320, 192, 90, fps=24, with_audio=False)
        b1_entry = {
            "index": 1,
            "stem": b1_stem,
            "frames": 90,
            "played": 90,
            "context_frames": 0,
            "carried_audio": False,
            "latent_width": 320,
            "latent_height": 192,
            "created": "2026-12-05T10:01:00.000001",
            "video": {"file": f"{b1_stem}.mp4", "fps": 24, "width": 320, "height": 192, "frames": 90},
            "timeline": {"box": "b1", "seed": 777, "layout": b1_layout, "settings": b1_settings, "mode": "t2va"},
        }
        b1_vid = torch.ones((1, 24, timing.tokens_for_frames(90), 12, 20))
        b1_aud = torch.zeros((1, 32, 2, timing.ticks_for_frames(90)))
        store.save_segment(folder, b1_entry, b1_vid, b1_aud, None)

        b2_layout = rules.layout_key(parsed_native, 1, 39)
        b2_settings = rules.box_settings(False, "t2va", 320, 192, 39, False, "match", audio_context_frames=0)
        b2_stem = store.free_stem(folder, manifest, 2)
        b2_mp4 = os.path.join(folder, f"{b2_stem}.mp4")
        _write_clean_mp4(b2_mp4, 320, 192, 68, fps=24, with_audio=False)
        b2_entry = {
            "index": 2,
            "stem": b2_stem,
            "frames": 107,
            "played": 68,
            "context_frames": 39,
            "carried_audio": False,
            "carried_from": b1_entry["created"],
            "latent_width": 320,
            "latent_height": 192,
            "created": "2026-12-05T10:02:00.000001",
            "video": {"file": f"{b2_stem}.mp4", "fps": 24, "width": 320, "height": 192, "frames": 68},
            "timeline": {"box": "b2", "seed": 888, "layout": b2_layout, "settings": b2_settings, "mode": "t2va"},
        }
        b2_vid = torch.ones((1, 24, timing.tokens_for_frames(107), 12, 20))
        b2_aud = torch.zeros((1, 32, 2, timing.ticks_for_frames(107)))
        store.save_segment(folder, b2_entry, b2_vid, b2_aud, None)

        manifest["segments"] = [b1_entry, b2_entry]
        store.write_manifest(folder, manifest)

        base_req = {
            "name": seq_name,
            "timeline": json.dumps(native_tl_doc),
            "box": "b1",
            **known,
        }
        listed = takes.listing(base_req)
        self.assertTrue(listed["ok"], listed)
        box_takes = listed["box"]["takes"]
        self.assertEqual(len(box_takes), 1)
        self.assertTrue(box_takes[0]["usable"], box_takes[0])
        self.assertEqual(box_takes[0]["why"], "")
        self.assertIs(box_takes[0].get("imported"), True)
        self.assertEqual(box_takes[0].get("source_name"), "beach.mov")

        # Switch from native take to imported take (Timeline still has seed=777 != imported seed=111).
        used = takes.use({**base_req, "take": imp_take_folder, "created": imp_entry["created"]})
        self.assertTrue(used["ok"], used)
        self.assertEqual(
            used.get("box_patch"),
            {"imported": True, "import_name": "beach.mov", "frames": 120, "exact": True},
        )

        # Now apply box_patch onto the Timeline and list again: in_use is imported, archived native take is usable.
        imported_tl_doc = {
            "version": 1,
            "requires": ["imported-videos-1"],
            "boxes": [
                {
                    "id": "b1",
                    "frames": 120,
                    "exact": True,
                    "cut": True,
                    "imported": True,
                    "import_name": "beach.mov",
                    "prompt": "Beach scene",
                    "seed": 777,
                },
                {"id": "b2", "frames": 68, "cut": False, "prompt": "Wave crashes", "seed": 888},
            ],
        }
        imp_req = {"name": seq_name, "timeline": json.dumps(imported_tl_doc), "box": "b1", **known}
        listed2 = takes.listing(imp_req)
        self.assertTrue(listed2["ok"], listed2)
        self.assertIs(listed2["box"]["in_use"].get("imported"), True)
        self.assertEqual(listed2["box"]["in_use"].get("source_name"), "beach.mov")
        native_take = listed2["box"]["takes"][0]
        self.assertTrue(native_take["usable"], native_take)

        # Switch back from imported take to native take -> box_patch clears imported.
        used_back = takes.use({**imp_req, "take": native_take["folder"], "created": b1_entry["created"]})
        self.assertTrue(used_back["ok"], used_back)
        self.assertEqual(
            used_back.get("box_patch"),
            {"imported": False, "import_name": None, "frames": 90, "exact": None},
        )

    def test_flatten_eligibility_and_state_clearing_for_imported_clips(self):
        folder = self._seq_folder("seq_flatten_imp")
        src_audio = str(self.src_dir / "imp_120_audio.mp4")
        _write_clean_mp4(src_audio, 320, 192, 120, fps=24, with_audio=True)
        ingested = imported_videos.ingest_video(folder, src_audio, "imp1", "imp_120_audio.mp4", seed=1)
        imp_entry = ingested["entry"]
        manifest = store.load_manifest(folder)

        tl_120 = rules.parse(json.dumps({
            "version": 1,
            "requires": ["imported-videos-1", "clip-edits-1"],
            "boxes": [
                {
                    "id": "imp1",
                    "frames": 120,
                    "exact": True,
                    "cut": True,
                    "imported": True,
                    "import_name": "imp_120_audio.mp4",
                    "prompt": "",
                    "patches": [
                        {
                            "id": "p_duck",
                            "kind": "audio_patch",
                            "in_frame": 10,
                            "out_frame": 50,
                            "audio_mode": "duck",
                            "gain_db": -12,
                        }
                    ],
                }
            ],
        }))
        elig_120 = patches.check_flatten_eligibility(tl_120, 0, folder, manifest)
        self.assertEqual(elig_120.mode, "gpu")
        self.assertFalse(elig_120.blocked)
        self.assertTrue(elig_120.needs_audio_vae)

        # Silent imported clip with no audio edit needs_audio_vae == False.
        folder_silent = self._seq_folder("seq_flatten_silent")
        src_silent = str(self.src_dir / "imp_120_silent.mp4")
        _write_clean_mp4(src_silent, 320, 192, 120, fps=24, with_audio=False)
        imported_videos.ingest_video(folder_silent, src_silent, "imp1", "imp_120_silent.mp4", seed=2)
        manifest_silent = store.load_manifest(folder_silent)
        tl_silent = rules.parse(json.dumps({
            "version": 1,
            "requires": ["imported-videos-1"],
            "boxes": [
                {
                    "id": "imp1",
                    "frames": 120,
                    "exact": True,
                    "cut": True,
                    "imported": True,
                    "import_name": "imp_120_silent.mp4",
                    "prompt": "",
                }
            ],
        }))
        elig_silent = patches.check_flatten_eligibility(tl_silent, 0, folder_silent, manifest_silent)
        self.assertEqual(elig_silent.mode, "gpu")
        self.assertFalse(elig_silent.blocked)
        self.assertFalse(elig_silent.needs_audio_vae)

        # _apply_flattened_box_state clears imported & import_name.
        flatten._apply_flattened_box_state(tl_120, 0, 120)
        self.assertFalse(tl_120.imported[0])
        self.assertEqual(tl_120.import_name[0], "")
        self.assertEqual(tl_120.patches[0], [])

        # 600f imported clip (363..991 grid frames) is eligible for GPU Flatten on a standard 362f timeline.
        manifest_600 = {
            "name": "seq_600",
            "segments": [{**imp_entry, "frames": 600, "played": 600}],
        }
        tl_600 = rules.parse(json.dumps({
            "version": 1,
            "requires": ["imported-videos-1"],
            "boxes": [
                {
                    "id": "imp1",
                    "frames": 600,
                    "exact": True,
                    "cut": True,
                    "imported": True,
                    "import_name": "long.mov",
                    "prompt": "",
                }
            ],
        }))
        self.assertEqual(tl_600.max_frames, 362)
        elig_600 = patches.check_flatten_eligibility(tl_600, 0, "", manifest_600)
        self.assertFalse(elig_600.blocked)
        self.assertEqual(elig_600.mode, "gpu")
        plan_600 = flatten.build_gpu_flatten_plan("", tl_600, manifest_600, 0)
        self.assertEqual(plan_600["mode"], "gpu")
        self.assertEqual(plan_600["visible_frames"], 600)
        self.assertEqual(plan_600["grid_frames"], 600)

        # 1200f imported clip exceeds the unified 991-frame GPU Flatten cap -> blocked with clear message.
        manifest_1200 = {
            "name": "seq_1200",
            "segments": [{**imp_entry, "frames": 1200, "played": 1200}],
        }
        tl_1200 = rules.parse(json.dumps({
            "version": 1,
            "requires": ["imported-videos-1"],
            "boxes": [
                {
                    "id": "imp1",
                    "frames": 1200,
                    "exact": True,
                    "cut": True,
                    "imported": True,
                    "import_name": "very_long.mov",
                    "prompt": "",
                }
            ],
        }))
        elig_1200 = patches.check_flatten_eligibility(tl_1200, 0, "", manifest_1200)
        self.assertTrue(elig_1200.blocked)
        self.assertEqual(elig_1200.mode, "gpu")
        self.assertIn("991", elig_1200.reason)
        self.assertTrue("split" in elig_1200.reason.lower() or "trim" in elig_1200.reason.lower())
        with self.assertRaises(ValueError) as ctx_1200:
            flatten.build_gpu_flatten_plan("", tl_1200, manifest_1200, 0)
        self.assertIn("991", str(ctx_1200.exception))

        # Trimming the 1200f clip down to 600 visible frames (<= 991) unblocks Tier 2 GPU flatten.
        tl_1200_trimmed = rules.parse(json.dumps({
            "version": 1,
            "requires": ["imported-videos-1", "clip-edits-1"],
            "boxes": [
                {
                    "id": "imp1",
                    "frames": 1200,
                    "exact": True,
                    "cut": True,
                    "imported": True,
                    "import_name": "very_long.mov",
                    "prompt": "",
                    "trim_in": 100,
                    "trim_out": 700,
                }
            ],
        }))
        elig_trimmed = patches.check_flatten_eligibility(tl_1200_trimmed, 0, "", manifest_1200)
        self.assertFalse(elig_trimmed.blocked)
        self.assertEqual(elig_trimmed.mode, "gpu")

    def test_project_store_checkpoint_restore_and_duplicate_skip_latent_cache(self):
        seq_name = "seq_proj_imp"
        folder = self._seq_folder(seq_name)
        src_mp4 = str(self.src_dir / "scene_a.mp4")
        _write_clean_mp4(src_mp4, 320, 192, 48, fps=24, with_audio=False)
        ingested = imported_videos.ingest_video(folder, src_mp4, "imp1", "scene_a.mp4", seed=10)
        imp_entry = ingested["entry"]

        # Populate disposable .latent_cache/ sidecar for the imported clip.
        cache_path = imported_videos.save_cached_latents(
            folder,
            imp_entry,
            320,
            192,
            torch.zeros((1, 24, 17, 12, 20)),
            torch.zeros((1, 32, 2, 80)),
            56,
        )
        self.assertTrue(os.path.isfile(cache_path))
        self.assertTrue(project_store._entry_files_present(folder, imp_entry))

        tl_doc = {
            "version": 1,
            "requires": ["imported-videos-1"],
            "boxes": [
                {
                    "id": "imp1",
                    "frames": 48,
                    "exact": True,
                    "cut": True,
                    "imported": True,
                    "import_name": "scene_a.mp4",
                    "prompt": "",
                    "seed": 10,
                }
            ],
        }
        project_store.save_current("proj-imp", title="Imported Film", sequence=seq_name, timeline=tl_doc)
        cp1 = project_store.save_checkpoint("proj-imp", "Original Import", timeline=tl_doc, sequence=seq_name)

        # Replace imp1 with a second imported clip (archives scene_a into takes/).
        src_mp4_2 = str(self.src_dir / "scene_b.mp4")
        _write_clean_mp4(src_mp4_2, 320, 192, 36, fps=24, with_audio=False, rgb=(200, 30, 30))
        ingested2 = imported_videos.ingest_video(folder, src_mp4_2, "imp1", "scene_b.mp4", seed=20)
        self.assertNotEqual(ingested2["entry"]["created"], imp_entry["created"])

        # Restore checkpoint 1 -> brings scene_a back as the active segment.
        restored = project_store.restore_checkpoint("proj-imp", cp1["id"])
        self.assertEqual(restored["project"]["sequence"], seq_name)
        live_manifest = store.load_manifest(folder)
        self.assertEqual(live_manifest["segments"][0]["created"], imp_entry["created"])
        self.assertTrue(project_store._entry_files_present(folder, live_manifest["segments"][0]))

        # Duplicate project -> copies imported media files, skips .latent_cache/.
        dup = project_store.duplicate_project("proj-imp", "Imported Film Copy")
        dup_folder = Path(self.sequences_dir) / dup["sequence"]
        self.assertTrue((dup_folder / imp_entry["video"]["file"]).is_file())
        self.assertTrue((dup_folder / f"{imp_entry['stem']}.safetensors").is_file())
        self.assertTrue((dup_folder / f"{imp_entry['stem']}_last.png").is_file())
        self.assertFalse((dup_folder / ".latent_cache").exists())


if __name__ == "__main__":
    unittest.main()
