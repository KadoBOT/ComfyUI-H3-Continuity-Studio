"""Tests for multi-track track_output.py parity: trim-handle cut transitions, cancellation, and cache fingerprints."""

import hashlib
import importlib.util
import json
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from types import SimpleNamespace

REPO_ROOT = Path(__file__).resolve().parents[1]


def _load_module(name, rel_path):
    spec = importlib.util.spec_from_file_location(name, REPO_ROOT / rel_path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def _write_colored_mp4(path: Path, frame_colors_rgb: list[tuple[int, int, int]], width=64, height=64, fps=24):
    import av
    import numpy as np

    with av.open(str(path), mode="w", format="mp4") as container:
        stream = container.add_stream("libx264", rate=fps)
        stream.width = width
        stream.height = height
        stream.pix_fmt = "yuv420p"
        stream.codec_context.colorspace = 1
        stream.codec_context.color_primaries = 1
        stream.codec_context.color_trc = 1
        stream.codec_context.color_range = 1
        stream.options = {"crf": "0", "preset": "ultrafast"}
        for idx, rgb in enumerate(frame_colors_rgb):
            arr = np.empty((height, width, 3), dtype=np.uint8)
            arr[:, :, 0] = rgb[0]
            arr[:, :, 1] = rgb[1]
            arr[:, :, 2] = rgb[2]
            frame = av.VideoFrame.from_ndarray(arr, format="rgb24").reformat(
                format="yuv420p", dst_colorspace="itu709"
            )
            frame.pts = idx
            for pkt in stream.encode(frame):
                container.mux(pkt)
        for pkt in stream.encode(None):
            container.mux(pkt)


def _decode_mean_rgb(path: Path) -> list[tuple[float, float, float]]:
    import av
    import numpy as np

    means = []
    with av.open(str(path)) as container:
        for frame in container.decode(video=0):
            arr = frame.to_ndarray(format="rgb24").astype(np.float32) / 255.0
            means.append((float(arr[:, :, 0].mean()), float(arr[:, :, 1].mean()), float(arr[:, :, 2].mean())))
    return means


class TrackOutputParityTests(unittest.TestCase):
    def _load_track_output(self):
        try:
            import av  # noqa: F401
            import numpy as np  # noqa: F401
        except ImportError as exc:
            self.skipTest(f"av and numpy required for track_output tests: {exc}")

        saved = {}

        def _set_mod(name, mod):
            if name not in saved:
                saved[name] = sys.modules.get(name)
            sys.modules[name] = mod

        def _load_saved(name, rel_path):
            if name not in saved:
                saved[name] = sys.modules.get(name)
            return _load_module(name, rel_path)

        def _restore():
            for name, prev in saved.items():
                if prev is None:
                    sys.modules.pop(name, None)
                else:
                    sys.modules[name] = prev

        self.addCleanup(_restore)

        if "torch" not in sys.modules:
            torch_stub = types.ModuleType("torch")
            torch_stub.Tensor = object
            torch_stub.from_numpy = lambda arr: arr
            _set_mod("torch", torch_stub)

        if "h3_continuity" not in sys.modules:
            pkg = types.ModuleType("h3_continuity")
            pkg.__path__ = [str(REPO_ROOT / "h3_continuity")]
            _set_mod("h3_continuity", pkg)

        _load_saved("h3_continuity.timing", "h3_continuity/timing.py")
        _load_saved("h3_continuity.delivery", "h3_continuity/delivery.py")
        _load_saved("h3_continuity.tracks", "h3_continuity/tracks.py")
        _load_saved("h3_continuity.cut_transitions", "h3_continuity/cut_transitions.py")
        color_mod = types.ModuleType("h3_continuity.color")
        color_mod.HDR_SPACES = ("HDR", "HDR PQ")
        color_mod.target_space = lambda spaces: "sRGB"
        color_mod.convert = lambda x, src, dst: x
        _set_mod("h3_continuity.color", color_mod)

        rules_mod = types.ModuleType("h3_continuity.timeline")
        rules_mod.previous_index = lambda parsed, idx: idx - 1 if idx > 0 else None
        rules_mod.is_loop_trim_active = lambda parsed: False
        rules_mod._digest = lambda payload: hashlib.sha256(
            json.dumps(payload, sort_keys=True, default=str).encode()
        ).hexdigest()[:16]
        rules_mod.layers = SimpleNamespace(weight=lambda sw, meta, frame: 1.0)
        _set_mod("h3_continuity.timeline", rules_mod)

        store_mod = types.ModuleType("h3_continuity.store")
        store_mod.BRIDGE_SOUND = 1
        store_mod.box_of = lambda entry: (entry.get("timeline") or {}).get("box")
        store_mod.played_frames = lambda entry: int(entry.get("frames") or 0) - int(entry.get("context_frames") or 0)
        store_mod.has_overlap_video = lambda folder, entry: False
        store_mod.load_waveform = lambda folder, entry: None
        _set_mod("h3_continuity.store", store_mod)

        stacks_mod = types.ModuleType("h3_continuity.stacks")
        stacks_mod.has_clip_edits = lambda parsed, idx: False
        stacks_mod.substitute = lambda *a, **kw: (a[2], [])
        _set_mod("h3_continuity.stacks", stacks_mod)

        audio_tracks_mod = types.ModuleType("h3_continuity.audio_tracks")
        audio_tracks_mod.marked = lambda parsed, ref: []
        audio_tracks_mod.soundtrack_sources = lambda st: []
        _set_mod("h3_continuity.audio_tracks", audio_tracks_mod)

        bridges_mod = types.ModuleType("h3_continuity.bridges")
        bridges_mod.layout = lambda parsed, br: None
        _set_mod("h3_continuity.bridges", bridges_mod)

        export_seams_mod = types.ModuleType("h3_continuity.export_seams")
        export_seams_mod.boundaries_from_track_rows = lambda *a, **kw: []
        export_seams_mod.verify_and_save = lambda *a, **kw: None
        _set_mod("h3_continuity.export_seams", export_seams_mod)

        media_mod = _load_saved("h3_continuity.media", "h3_continuity/media.py")
        track_output_mod = _load_saved("h3_continuity.track_output", "h3_continuity/track_output.py")
        return track_output_mod, media_mod

    def _make_two_clip_multitrack(self, tmp: Path, *, with_handles: bool, with_transition: bool):
        # Clip A: 12 visible red frames; if with_handles, 6 extra BLUE post-roll frames at the end
        a_frames = [(255, 0, 0)] * 12 + ([(0, 0, 255)] * 6 if with_handles else [])
        # Clip B: if with_handles, 6 GREEN pre-roll frames at start; 12 visible WHITE frames
        b_frames = ([(0, 255, 0)] * 6 if with_handles else []) + [(255, 255, 255)] * 12

        _write_colored_mp4(tmp / "clip_a.mp4", a_frames)
        _write_colored_mp4(tmp / "clip_b.mp4", b_frames)

        parsed = SimpleNamespace(
            boxes=[
                SimpleNamespace(id="a", frames=12, cut=True),
                SimpleNamespace(id="b", frames=12, cut=True),
            ],
            tracks=[{"id": "v1", "type": "video", "name": "Video 1"}],
            placements={
                "a": {"id": "a", "track": "v1", "start": 0, "end": 12},
                "b": {"id": "b", "track": "v1", "start": 12, "end": 24},
            },
            all_bridges=[],
            bridges=[],
            overlap_switches=[],
            layers=[],
            switches=[],
            trim_in=[0, 6 if with_handles else 0],
            trim_out=[12 if with_handles else None, None],
            source_take=[None, None],
            freeze=[None, None],
            patches=[],
            cut_transitions=(
                [{"before": "b", "type": "cross_dissolve", "frames": 8, "audio_offset": 0, "audio_crossfade": 0}]
                if with_transition
                else []
            ),
        )
        manifest = {
            "segments": [
                {
                    "timeline": {"box": "a"},
                    "frames": len(a_frames),
                    "context_frames": 0,
                    "video": {"file": "clip_a.mp4", "fps": 24, "frames": len(a_frames)},
                    "audio_sample_rate": None,
                },
                {
                    "timeline": {"box": "b"},
                    "frames": len(b_frames),
                    "context_frames": 0,
                    "video": {"file": "clip_b.mp4", "fps": 24, "frames": len(b_frames)},
                    "audio_sample_rate": None,
                },
            ],
            "bridges": [],
        }
        return parsed, manifest

    def test_cut_transition_blends_real_trim_handles_matching_single_track(self):
        track_output, media = self._load_track_output()
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            parsed, manifest = self._make_two_clip_multitrack(tmp, with_handles=True, with_transition=True)
            record, note = track_output.build(str(tmp), "demo", parsed, manifest, crf=0, mode="full", quality="master")
            self.assertIsNotNone(record, msg=note)
            self.assertEqual(record["frames"], 24)
            track_rgb = _decode_mean_rgb(tmp / record["file"])
            self.assertEqual(len(track_rgb), 24)

            # Compare against single-track media.build_full_video reference
            ref_path = tmp / "ref_single.mp4"
            written, ref_note = media.build_full_video(
                str(ref_path),
                [(str(tmp / "clip_a.mp4"), 0, 12), (str(tmp / "clip_b.mp4"), 6, 12)],
                None,
                crf=0,
                transitions=[None, {"type": "cross_dissolve", "frames": 8}],
            )
            self.assertIsNotNone(written, msg=ref_note)
            ref_rgb = _decode_mean_rgb(ref_path)
            self.assertEqual(len(ref_rgb), 24)

            # Frame 10 is inside A-side dissolve (frames 8..11): Red blended with GREEN pre-roll handle -> blue channel stays near 0!
            # (If B's edge frame White had been frozen, blue channel would be > 0.3!)
            r10, g10, b10 = track_rgb[10]
            self.assertGreater(g10, 0.35, "Expected GREEN pre-roll handle to contribute to A-side dissolve")
            self.assertLess(b10, 0.12, "Expected real pre-roll handle (not frozen white B edge)")

            # Frame 13 is inside B-side dissolve (frames 12..15): BLUE post-roll handle blended with White -> blue > red!
            # (If A's edge frame Red had been frozen, red would be much larger than blue!)
            r13, g13, b13 = track_rgb[13]
            self.assertGreater(b13, r13 + 0.10, "Expected BLUE post-roll handle (not frozen red A edge)")

            # Every transition frame (frames 8..15) matches single-track media.build_full_video within tight codec tolerance
            for idx in range(8, 16):
                for ch in range(3):
                    self.assertAlmostEqual(
                        track_rgb[idx][ch], ref_rgb[idx][ch], delta=0.02, msg=f"Transition mismatch at frame {idx} ch {ch}"
                    )
            # Non-transition frames stay pure red (A) and pure white (B)
            self.assertGreater(track_rgb[0][0], 0.90)
            self.assertLess(track_rgb[0][1], 0.05)
            self.assertGreater(min(track_rgb[23]), 0.90)

    def test_cut_transition_falls_back_to_edge_frames_when_no_handles(self):
        track_output, _ = self._load_track_output()
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            parsed, manifest = self._make_two_clip_multitrack(tmp, with_handles=False, with_transition=True)
            record, note = track_output.build(str(tmp), "demo", parsed, manifest, crf=0, mode="full", quality="master")
            self.assertIsNotNone(record, msg=note)
            track_rgb = _decode_mean_rgb(tmp / record["file"])
            # Without handles, frame 10 blends Red (A) with White (B edge) -> both G and B rise together
            _, g10, b10 = track_rgb[10]
            self.assertGreater(g10, 0.30)
            self.assertGreater(b10, 0.30)

    def test_check_cancel_aborts_during_decode_and_encode_and_cleans_tmp(self):
        track_output, media = self._load_track_output()

        class CustomCancelError(RuntimeError):
            pass

        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            parsed, manifest = self._make_two_clip_multitrack(tmp, with_handles=False, with_transition=False)
            # Trigger cancellation after a few polls (during decode/encode)
            calls = {"n": 0}

            def cancel_on_third():
                calls["n"] += 1
                if calls["n"] >= 3:
                    raise CustomCancelError("cancelled mid-encode")

            with self.assertRaises(CustomCancelError):
                track_output.build(
                    str(tmp), "demo", parsed, manifest, crf=18, mode="full", quality="master",
                    check_cancel=cancel_on_third,
                )
            self.assertGreaterEqual(calls["n"], 3)
            # Verify no .tmp files left behind
            leftovers = [f for f in os.listdir(tmp) if ".tmp" in f]
            self.assertEqual(leftovers, [])
            # Verify final tracks@ output was not written
            outputs = [f for f in os.listdir(tmp) if f.startswith("tracks@")]
            self.assertEqual(outputs, [])

            # Also verify immediate cancellation before decode
            def cancel_immediately():
                raise CustomCancelError("cancelled immediately")

            with self.assertRaises(CustomCancelError):
                track_output.build(
                    str(tmp), "demo", parsed, manifest, crf=18, mode="full", quality="master",
                    check_cancel=cancel_immediately,
                )

    def test_fingerprint_preserved_without_active_cut_transitions(self):
        track_output, _ = self._load_track_output()
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            parsed_none, manifest = self._make_two_clip_multitrack(tmp, with_handles=False, with_transition=False)
            parsed_bypassed, _ = self._make_two_clip_multitrack(tmp, with_handles=False, with_transition=False)
            parsed_bypassed.cut_transitions = [
                {"before": "b", "type": "cross_dissolve", "frames": 8, "bypass": True}
            ]
            fp1 = track_output.fingerprint(str(tmp), parsed_none, manifest, "full", 16)
            fp2 = track_output.fingerprint(str(tmp), parsed_bypassed, manifest, "full", 16)
            self.assertEqual(fp1, fp2)

    def _load_track_output_with_real_stacks(self, mask_root: Path, saved_takes_fn):
        track_output, _ = self._load_track_output()
        saved_extra = {}

        def _set_extra(name, mod):
            if name not in saved_extra:
                saved_extra[name] = sys.modules.get(name)
            sys.modules[name] = mod

        def _restore_extra():
            for name, prev in saved_extra.items():
                if prev is None:
                    sys.modules.pop(name, None)
                else:
                    sys.modules[name] = prev

        self.addCleanup(_restore_extra)

        # Stub optional ComfyUI/safetensors imports required by stacks.py at import time
        for pkg_name in ("comfy_api", "comfy_api.latest", "comfy_api.latest._input_impl", "comfy_api.latest._input_impl.video_types"):
            mod = types.ModuleType(pkg_name)
            if pkg_name.endswith("video_types"):
                mod.set_video_color_properties = lambda *a, **kw: None
            _set_extra(pkg_name, mod)
        safetensors_mod = types.ModuleType("safetensors")
        safetensors_mod.safe_open = lambda *a, **kw: None
        _set_extra("safetensors", safetensors_mod)

        # Wire minimal helpers expected by stacks.py
        rules_mod = sys.modules["h3_continuity.timeline"]
        rules_mod.played_frames = lambda timeline, idx: int(timeline.boxes[idx].frames)

        store_mod = sys.modules["h3_continuity.store"]
        store_mod.has_segment_latents = lambda folder, entry: bool(
            isinstance(entry, dict)
            and entry.get("stem")
            and os.path.isfile(os.path.join(folder, entry["stem"] + ".safetensors"))
        )

        def _latent_stamp(folder, entry):
            st = os.stat(os.path.join(folder, entry["stem"] + ".safetensors"))
            return [st.st_mtime_ns, st.st_size]

        store_mod.latent_stamp = _latent_stamp

        _set_extra("h3_continuity.layers", types.ModuleType("h3_continuity.layers"))
        _set_extra("h3_continuity.patches", types.ModuleType("h3_continuity.patches"))

        shot_preview_mod = types.ModuleType("h3_continuity.shot_preview")

        def _resolve_mask(file_desc):
            if not isinstance(file_desc, dict) or not file_desc.get("filename"):
                raise ValueError("missing filename")
            return str(mask_root / file_desc["filename"])

        shot_preview_mod.resolve_patch_mask_path = _resolve_mask
        _set_extra("h3_continuity.shot_preview", shot_preview_mod)

        takes_mod = types.ModuleType("h3_continuity.takes")
        takes_mod.saved_takes = saved_takes_fn
        _set_extra("h3_continuity.takes", takes_mod)

        real_stacks = _load_module("h3_continuity.stacks", "h3_continuity/stacks.py")
        track_output.stacks = real_stacks
        return track_output, real_stacks

    def test_fingerprint_unchanged_without_audio_takes_or_spatial_masks(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            mask_root = tmp / "masks"
            mask_root.mkdir()
            calls = []
            track_output, _ = self._load_track_output_with_real_stacks(mask_root, lambda folder, **kw: calls.append(folder) or [])

            parsed_base, manifest = self._make_two_clip_multitrack(tmp, with_handles=False, with_transition=False)
            parsed_base.trim_in = [2, 0]
            parsed_base.patches = [[], []]

            parsed_empty_audio, _ = self._make_two_clip_multitrack(tmp, with_handles=False, with_transition=False)
            parsed_empty_audio.trim_in = [2, 0]
            parsed_empty_audio.patches = [[], []]
            parsed_empty_audio.audio_source_take = [None, None]

            fp_base = track_output.fingerprint(str(tmp), parsed_base, manifest, "full", 16)
            fp_empty = track_output.fingerprint(str(tmp), parsed_empty_audio, manifest, "full", 16)
            self.assertEqual(fp_base, fp_empty)
            self.assertEqual(calls, [])

    def test_fingerprint_invalidates_on_audio_source_take_swap_and_take_file_change(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            mask_root = tmp / "masks"
            mask_root.mkdir()

            # Create two archived takes under takes/
            t1_dir = tmp / "takes" / "20260101_t1"
            t2_dir = tmp / "takes" / "20260102_t2"
            t1_dir.mkdir(parents=True)
            t2_dir.mkdir(parents=True)
            t1_mp4 = t1_dir / "t1.mp4"
            t1_lat = t1_dir / "t1.safetensors"
            t2_lat = t2_dir / "t2.safetensors"
            t1_mp4.write_bytes(b"video-take-1-v1")
            t1_lat.write_bytes(b"audio-take-1-v1")
            t2_lat.write_bytes(b"audio-take-2-v1")

            archived = [
                {
                    "folder": os.path.join("takes", "20260101_t1"),
                    "entry": {
                        "stem": "t1",
                        "created": "2026-01-01T00:00:00Z",
                        "context_frames": 0,
                        "video": {"file": "t1.mp4", "fps": 24},
                    },
                },
                {
                    "folder": os.path.join("takes", "20260102_t2"),
                    "entry": {
                        "stem": "t2",
                        "created": "2026-01-02T00:00:00Z",
                        "context_frames": 0,
                    },
                },
            ]
            scan_calls = []

            def fake_saved_takes(folder, **kw):
                scan_calls.append(folder)
                return archived

            track_output, _ = self._load_track_output_with_real_stacks(mask_root, fake_saved_takes)
            parsed, manifest = self._make_two_clip_multitrack(tmp, with_handles=False, with_transition=False)
            parsed.patches = [[], []]
            parsed.audio_source_take = [None, None]
            fp_none = track_output.fingerprint(str(tmp), parsed, manifest, "full", 16)

            # Swapping audio_source_take to t1 invalidates fingerprint
            parsed.audio_source_take = ["2026-01-01T00:00:00Z", None]
            fp_t1 = track_output.fingerprint(str(tmp), parsed, manifest, "full", 16)
            self.assertNotEqual(fp_none, fp_t1)

            # Swapping audio_source_take to t2 invalidates fingerprint
            parsed.audio_source_take = ["2026-01-02T00:00:00Z", None]
            fp_t2 = track_output.fingerprint(str(tmp), parsed, manifest, "full", 16)
            self.assertNotEqual(fp_t1, fp_t2)

            # Modifying resolved audio-only take file on disk in place invalidates fingerprint
            t2_lat.write_bytes(b"audio-take-2-v2-longer")
            fp_t2_edited = track_output.fingerprint(str(tmp), parsed, manifest, "full", 16)
            self.assertNotEqual(fp_t2, fp_t2_edited)

            # Modifying resolved video+audio take file on disk in place invalidates fingerprint
            parsed.audio_source_take = ["2026-01-01T00:00:00Z", None]
            fp_t1_before = track_output.fingerprint(str(tmp), parsed, manifest, "full", 16)
            t1_mp4.write_bytes(b"video-take-1-v2-longer")
            fp_t1_after = track_output.fingerprint(str(tmp), parsed, manifest, "full", 16)
            self.assertNotEqual(fp_t1_before, fp_t1_after)

            # Multiple clips referencing archived takes reuse a single TakeIndex (at most 1 scan per fingerprint call)
            scan_calls.clear()
            parsed.audio_source_take = ["2026-01-01T00:00:00Z", "2026-01-02T00:00:00Z"]
            fp_both = track_output.fingerprint(str(tmp), parsed, manifest, "full", 16)
            self.assertEqual(len(scan_calls), 1)

            # Missing or deleted archived takes record None cleanly without raising OSError
            t2_lat.unlink()
            fp_deleted_file = track_output.fingerprint(str(tmp), parsed, manifest, "full", 16)
            self.assertNotEqual(fp_both, fp_deleted_file)

            parsed.audio_source_take = ["missing-take-id", None]
            fp_missing = track_output.fingerprint(str(tmp), parsed, manifest, "full", 16)
            self.assertIsInstance(fp_missing, str)

    def test_fingerprint_invalidates_on_spatial_mask_and_keyframe_mask_png_edits(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            mask_root = tmp / "masks"
            mask_root.mkdir()
            base_mask = mask_root / "base_mask.png"
            kf_mask = mask_root / "kf_mask.png"
            base_mask.write_bytes(b"png-base-v1")
            kf_mask.write_bytes(b"png-kf-v1")

            track_output, _ = self._load_track_output_with_real_stacks(mask_root, lambda folder, **kw: [])
            parsed, manifest = self._make_two_clip_multitrack(tmp, with_handles=False, with_transition=False)
            patch = {
                "id": "p1",
                "kind": "ai_chunk",
                "in_frame": 0,
                "out_frame": 8,
                "bypass": False,
                "spatial_mask": {
                    "file": {"filename": "base_mask.png"},
                    "feather_px": 4,
                    "invert": False,
                    "keyframes": [
                        {"frame": 0, "file": {"filename": "kf_mask.png"}},
                    ],
                },
            }
            parsed.patches = [[patch], []]

            fp_initial = track_output.fingerprint(str(tmp), parsed, manifest, "full", 16)

            # In-place base mask PNG edit invalidates fingerprint
            base_mask.write_bytes(b"png-base-v2-updated")
            fp_base_edited = track_output.fingerprint(str(tmp), parsed, manifest, "full", 16)
            self.assertNotEqual(fp_initial, fp_base_edited)

            # In-place keyframe mask PNG edit invalidates fingerprint
            kf_mask.write_bytes(b"png-kf-v2-updated")
            fp_kf_edited = track_output.fingerprint(str(tmp), parsed, manifest, "full", 16)
            self.assertNotEqual(fp_base_edited, fp_kf_edited)

            # Bypassed patch mask edits do NOT cause fingerprint churn even when clip_edits is active
            parsed.trim_in = [2, 0]
            patch["bypass"] = True
            fp_bypassed_before = track_output.fingerprint(str(tmp), parsed, manifest, "full", 16)
            base_mask.write_bytes(b"png-base-v3-ignored-when-bypassed")
            kf_mask.write_bytes(b"png-kf-v3-ignored-when-bypassed")
            fp_bypassed_after = track_output.fingerprint(str(tmp), parsed, manifest, "full", 16)
            self.assertEqual(fp_bypassed_before, fp_bypassed_after)

    def test_ensure_pre_spawn_cancel_and_background_isolation(self):
        import contextlib
        import threading

        track_output, _ = self._load_track_output()

        class RequestCancelled(Exception):
            pass

        # Stub nodes module for sequence_lock and _notify used by ensure()'s background thread
        nodes_stub = types.ModuleType("h3_continuity.nodes")
        nodes_stub.sequence_lock = lambda _folder: contextlib.nullcontext()
        nodes_stub._notify = lambda _name: None
        prev_nodes = sys.modules.get("h3_continuity.nodes")
        sys.modules["h3_continuity.nodes"] = nodes_stub
        self.addCleanup(
            lambda: sys.modules.pop("h3_continuity.nodes", None)
            if prev_nodes is None
            else sys.modules.__setitem__("h3_continuity.nodes", prev_nodes)
        )
        # Stub store.load_manifest / write_manifest for ensure() completion
        store_mod = sys.modules["h3_continuity.store"]

        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            parsed, manifest = self._make_two_clip_multitrack(tmp, with_handles=False, with_transition=False)
            saved_manifests = []
            store_mod.load_manifest = lambda _folder: dict(manifest)
            store_mod.write_manifest = lambda _folder, latest: saved_manifests.append(dict(latest))

            # 1) Pre-spawn check_cancel raises before spawning any thread or recording a job
            def pre_cancel():
                raise RequestCancelled("pre-spawn")

            with self.assertRaises(RequestCancelled):
                track_output.ensure(
                    str(tmp), "demo", parsed, manifest, crf=18, mode="full", make=True, quality="master",
                    check_cancel=pre_cancel,
                )
            st = track_output.state(str(tmp), "full", "master")
            self.assertFalse(st["building"])
            self.assertIsNone(st["error"])

            # 2) Once spawned, caller setting its cancel flag MUST NOT abort the detached background build
            caller_cancelled = threading.Event()
            started = threading.Event()
            proceed = threading.Event()
            real_build = track_output.build
            seen_check_cancel = []

            def wrapped_build(*args, **kwargs):
                seen_check_cancel.append(kwargs.get("check_cancel"))
                started.set()
                proceed.wait(timeout=5.0)
                return real_build(*args, **kwargs)

            track_output.build = wrapped_build
            try:
                rec, building, note = track_output.ensure(
                    str(tmp), "demo", parsed, manifest, crf=18, mode="full", make=True, quality="master",
                    check_cancel=lambda: (_ for _ in ()).throw(RequestCancelled()) if caller_cancelled.is_set() else None,
                )
                self.assertIsNone(rec)
                self.assertTrue(building)
                self.assertEqual(note, "")
                self.assertTrue(started.wait(timeout=5.0))
                # Caller disconnects / cancels while background build is in flight
                caller_cancelled.set()
                proceed.set()
                with track_output._LOCK:
                    job = track_output._JOBS.get((os.path.normcase(str(tmp)), "full", "master")) or {}
                    worker = job.get("thread")
                if worker is not None:
                    worker.join(timeout=15.0)
                self.assertEqual(seen_check_cancel, [None])
                st_after = track_output.state(str(tmp), "full", "master")
                self.assertFalse(st_after["building"])
                self.assertEqual(st_after["error"], "")
                self.assertTrue(saved_manifests, "Detached build should finish and persist manifest")
            finally:
                track_output.build = real_build
                with track_output._LOCK:
                    track_output._JOBS.pop((os.path.normcase(str(tmp)), "full", "master"), None)

            # 3) If RequestCancelled is ever raised inside ensure()'s worker, it must NOT stick in _JOBS
            def raise_cancelled(*args, **kwargs):
                raise RequestCancelled("aborted")

            track_output.build = raise_cancelled
            try:
                rec, building, note = track_output.ensure(
                    str(tmp), "demo", parsed, manifest, crf=18, mode="full", make=True, quality="draft",
                )
                self.assertTrue(building)
                with track_output._LOCK:
                    job = track_output._JOBS.get((os.path.normcase(str(tmp)), "full", "draft")) or {}
                    worker = job.get("thread")
                if worker is not None:
                    worker.join(timeout=5.0)
                st_cancelled = track_output.state(str(tmp), "full", "draft")
                self.assertFalse(st_cancelled["building"])
                self.assertIsNone(st_cancelled["error"])
                # Subsequent ensure() is NOT blocked by a cached error
                rec2, building2, note2 = track_output.ensure(
                    str(tmp), "demo", parsed, manifest, crf=18, mode="full", make=False, quality="draft",
                )
                self.assertIsNone(rec2)
                self.assertFalse(building2)
                self.assertEqual(note2, "")
            finally:
                track_output.build = real_build
                with track_output._LOCK:
                    track_output._JOBS.pop((os.path.normcase(str(tmp)), "full", "draft"), None)


def _real_layer_weight(switch, cut, frame):
    """Exact copy of h3_continuity.layers.weight for isolated unit tests."""
    fade = switch["fade"]
    if not fade:
        return 1 if frame >= cut["at"] else 0
    return min(1, max(0, (frame - (cut["at"] - fade // 2)) / fade))


def _reference_edit_list(tracks_mod, rules_mod, store_mod, bridges_mod, trim_offset_fn, entries_fn,
                         parsed, manifest, *, loop_trim=False, active_bridges=None, in_frame=None, out_frame=None):
    """Reference per-frame implementation matching the original track_output.edit_list behavior."""
    data = tracks_mod.document(parsed)
    placements = tracks_mod.placements(data)
    placement_by_id = {p["id"]: p for p in placements}
    box_idx_by_id = {b.id: i for i, b in enumerate(parsed.boxes)}
    entries = entries_fn(manifest) if isinstance(manifest, dict) and "segments" in manifest else {}
    priority = {t["id"]: i for i, t in enumerate(parsed.tracks)}
    edit_bridges = []
    for br in parsed.bridges:
        if br.get("mode", "insert") != "edit" or br.get("bypass") is True:
            continue
        bid = br["before"]
        if active_bridges is not None and bid not in active_bridges:
            continue
        b_entry = entries.get("bridge:" + bid)
        if b_entry is None:
            continue
        b_rec = b_entry.get("timeline") or {}
        left_n, right_n = int(br["left"]), int(br["right"])
        if b_rec.get("mode") != "edit":
            continue
        if store_mod.played_frames(b_entry) != left_n + right_n:
            continue
        if int(b_rec.get("left") or 0) != left_n or int(b_rec.get("right") or 0) != right_n:
            continue
        if b_rec.get("layout") is not None and b_rec.get("layout") != bridges_mod.layout(parsed, br):
            continue
        after_p = placement_by_id.get(bid)
        after_idx = box_idx_by_id.get(bid)
        before_idx = rules_mod.previous_index(parsed, after_idx) if after_idx is not None else None
        if after_p is None or before_idx is None:
            continue
        before_id = parsed.boxes[before_idx].id
        cut = after_p["start"]
        edit_bridges.append((
            after_p["track"],
            before_id,
            bid,
            cut - left_n,
            cut + right_n,
            br.get("audio_mode", "keep_original"),
        ))
    result = []

    def append(start, end, output, sources, sound=None, bridge=None):
        row = dict(start=start, end=end, outputStart=output, outputEnd=output + end - start,
                   sources=sources, sound=sound, bridgeId=bridge)
        if result:
            last = result[-1]
            n = last["outputEnd"] - last["outputStart"]
            same = (
                last["outputEnd"] == output and last["sound"] == sound and last["bridgeId"] == bridge
                and len(last["sources"]) == len(sources)
                and all(
                    a["id"] == b["id"] and a["weight"] == b["weight"] and a["first"] + n == b["first"]
                    for a, b in zip(last["sources"], sources)
                )
            )
            if same:
                last["end"] = end
                last["outputEnd"] = row["outputEnd"]
                return
        result.append(row)

    for span in tracks_mod.output_spans(data):
        if span["bridgeId"]:
            count = span["outputEnd"] - span["outputStart"]
            append(
                span["start"],
                span["start"] + count,
                span["outputStart"],
                [dict(id="bridge:" + span["bridgeId"], first=0, weight=1)],
                "bridge:" + span["bridgeId"],
                span["bridgeId"],
            )
            continue
        for frame in range(span["start"], span["end"]):
            active = sorted(
                (p for p in placements if p["start"] <= frame < p["end"]),
                key=lambda p: priority[p["track"]],
            )
            sources, sound, frame_bridge = [], None, None
            if active:
                top = active[-1]
                sources = [dict(id=top["id"], first=trim_offset_fn(parsed, entries, top["id"]) + frame - top["start"], weight=1)]
                sound = top["id"]
                switched = False
                for switch in parsed.overlap_switches:
                    a = next((p for p in active if p["id"] == switch["from"]), None)
                    b = next((p for p in active if p["id"] == switch["to"]), None)
                    if not a or not b or top["id"] not in (a["id"], b["id"]):
                        continue
                    weight = rules_mod.layers.weight(switch, dict(at=switch["at"]), frame)
                    sources = [
                        dict(id=a["id"], first=trim_offset_fn(parsed, entries, a["id"]) + frame - a["start"], weight=1 - weight),
                        dict(id=b["id"], first=trim_offset_fn(parsed, entries, b["id"]) + frame - b["start"], weight=weight),
                    ]
                    sources = [s for s in sources if s["weight"] > 0]
                    sound = switch["sound"] if switch["sound"] != "screen" else (b["id"] if frame >= switch["at"] else a["id"])
                    switched = True
                    break
                if not switched and edit_bridges:
                    for eb_track, eb_before, eb_after, eb_start, eb_end, eb_audio_mode in edit_bridges:
                        if top["track"] == eb_track and top["id"] in (eb_before, eb_after) and eb_start <= frame < eb_end:
                            sources = [dict(id="bridge:" + eb_after, first=frame - eb_start, weight=1)]
                            sound = ("bridge:" + eb_after) if eb_audio_mode == "regenerate" else top["id"]
                            frame_bridge = eb_after
                            break
            append(frame, frame + 1, span["outputStart"] + frame - span["start"], sources, sound, frame_bridge)

    has_range = in_frame is not None and out_frame is not None
    if has_range:
        total_frames = result[-1]["outputEnd"] if result else 0
        if out_frame > total_frames:
            raise ValueError(
                f"Export range out_frame ({out_frame}) exceeds timeline length ({total_frames} frames)."
            )
        sliced = []
        for row in result:
            lo = max(in_frame, row["outputStart"])
            hi = min(out_frame, row["outputEnd"])
            if hi <= lo:
                continue
            delta = lo - row["outputStart"]
            new_len = hi - lo
            sliced.append(dict(
                start=row["start"] + delta,
                end=row["start"] + delta + new_len,
                outputStart=lo - in_frame,
                outputEnd=hi - in_frame,
                sources=[{**s, "first": s["first"] + delta} for s in row["sources"]],
                sound=row["sound"],
                bridgeId=row["bridgeId"],
            ))
        return sliced
    if loop_trim and result:
        last = result[-1]
        span_len = last["outputEnd"] - last["outputStart"]
        if span_len > 1:
            last["end"] -= 1
            last["outputEnd"] -= 1
        elif len(result) > 1 and span_len == 1:
            result.pop()
    return result


class EditListIntervalSweepParityTests(unittest.TestCase):
    def _load_edit_list_env(self):
        track_output, _ = TrackOutputParityTests._load_track_output(self)
        rules_mod = sys.modules["h3_continuity.timeline"]
        rules_mod.layers = SimpleNamespace(weight=_real_layer_weight)
        tracks_mod = sys.modules["h3_continuity.tracks"]
        store_mod = sys.modules["h3_continuity.store"]
        bridges_mod = sys.modules["h3_continuity.bridges"]
        return track_output, tracks_mod, rules_mod, store_mod, bridges_mod

    def _assert_matches_reference(self, env, parsed, manifest, **kwargs):
        track_output, tracks_mod, rules_mod, store_mod, bridges_mod = env
        actual = track_output.edit_list(parsed, manifest, **kwargs)
        expected = _reference_edit_list(
            tracks_mod,
            rules_mod,
            store_mod,
            bridges_mod,
            track_output._trim_offset,
            track_output._entries,
            parsed,
            manifest,
            **kwargs,
        )
        self.assertEqual(actual, expected)
        return actual

    def test_trim_offset_indexed_lookup_matches_linear_scan_and_respects_stacks(self):
        track_output, _, _, _, _ = self._load_edit_list_env()
        parsed = SimpleNamespace(
            boxes=[
                SimpleNamespace(id="b0"),
                SimpleNamespace(id="b1"),
                SimpleNamespace(id="b2"),
                SimpleNamespace(id="b3"),
            ],
            trim_in=[0, 7, None, 11],
        )
        entries = {
            "b1": {"timeline": {"box": "b1"}, "frames": 48, "context_frames": 0},
            "b3": {"timeline": {"box": "b3"}, "frames": 48, "context_frames": 0, "stack": True},
        }
        box_idx_by_id = {b.id: i for i, b in enumerate(parsed.boxes)}
        for bid in ("b0", "b1", "b2", "b3", "missing"):
            self.assertEqual(
                track_output._trim_offset(parsed, entries, bid, box_idx_by_id),
                track_output._trim_offset(parsed, entries, bid),
                msg=f"Mismatch for box_id={bid}",
            )
        self.assertEqual(track_output._trim_offset(parsed, entries, "b1", box_idx_by_id), 7)
        self.assertEqual(track_output._trim_offset(parsed, entries, "b3", box_idx_by_id), 0)
        self.assertEqual(track_output._trim_offset(parsed, entries, "missing", box_idx_by_id), 0)

    def test_parity_multitrack_switches_bridges_trims_slicing_and_loop_trim(self):
        env = self._load_edit_list_env()
        # Layout:
        # - Leading gap [0, 8)
        # - v1: a1 [8, 56) (trim_in=5), a2 [56, 104) (trim_in=3, stacked->0), gap [104, 116), a3 [116, 164) (trim_in=4)
        # - v2: b1 [24, 72) (trim_in=2), b2 [120, 152) (trim_in=6)
        # - v3: c1 [40, 48) (overrides v1/v2 switch during [40, 48))
        # - Overlap switches:
        #   - sw1: a1 -> b1 at 36, fade=6, sound='screen' (crossfade across [33, 39), sound flips at 36)
        #   - sw2: a3 -> b2 at 136, fade=0, sound='a3' (hard cut with pinned sound)
        # - Edit bridges:
        #   - before a2 (cut at 56, left=6, right=6 -> [50, 62), keep_original)
        # - Inserting bridge:
        #   - before a3 (at 116, 10 frames)
        parsed = SimpleNamespace(
            boxes=[
                SimpleNamespace(id="a1", frames=48, cut=True),
                SimpleNamespace(id="a2", frames=48, cut=True),
                SimpleNamespace(id="a3", frames=48, cut=True),
                SimpleNamespace(id="b1", frames=48, cut=True),
                SimpleNamespace(id="b2", frames=32, cut=True),
                SimpleNamespace(id="c1", frames=8, cut=True),
            ],
            tracks=[
                {"id": "v1", "type": "video", "name": "Video 1"},
                {"id": "v2", "type": "video", "name": "Video 2"},
                {"id": "v3", "type": "video", "name": "Video 3"},
            ],
            placements={
                "a1": {"id": "a1", "track": "v1", "start": 8, "end": 56},
                "a2": {"id": "a2", "track": "v1", "start": 56, "end": 104},
                "a3": {"id": "a3", "track": "v1", "start": 116, "end": 164},
                "b1": {"id": "b1", "track": "v2", "start": 24, "end": 72},
                "b2": {"id": "b2", "track": "v2", "start": 120, "end": 152},
                "c1": {"id": "c1", "track": "v3", "start": 40, "end": 48},
            },
            all_bridges=[
                {"before": "a2", "mode": "edit", "left": 6, "right": 6, "audio_mode": "keep_original"},
                {"before": "a3", "mode": "insert", "frames": 10},
            ],
            bridges=[
                {"before": "a2", "mode": "edit", "left": 6, "right": 6, "audio_mode": "keep_original"},
                {"before": "a3", "mode": "insert", "frames": 10},
            ],
            overlap_switches=[
                {"id": "sw1", "from": "a1", "to": "b1", "at": 36, "fade": 6, "sound": "screen"},
                {"id": "sw2", "from": "a3", "to": "b2", "at": 136, "fade": 0, "sound": "a3"},
            ],
            trim_in=[5, 3, 4, 2, 6, 0],
        )
        manifest = {
            "segments": [
                {"timeline": {"box": "a2"}, "frames": 48, "context_frames": 0, "stack": True},
            ],
            "bridges": [
                {"box": "a2", "frames": 12, "context_frames": 0, "timeline": {"mode": "edit", "left": 6, "right": 6}},
            ],
        }

        rows = self._assert_matches_reference(env, parsed, manifest)
        # Empty leading gap preserved
        self.assertEqual(rows[0]["sources"], [])
        self.assertEqual((rows[0]["outputStart"], rows[0]["outputEnd"]), (0, 8))
        # Stacked entry a2 uses trim offset 0 while unstacked a1 uses trim offset 5
        a1_row = next(r for r in rows if r["sources"] and r["sources"][0]["id"] == "a1" and len(r["sources"]) == 1)
        self.assertEqual(a1_row["sources"][0]["first"], 5)
        a2_row = next(r for r in rows if r["sources"] and r["sources"][0]["id"] == "a2" and r["bridgeId"] is None)
        self.assertEqual(a2_row["sources"][0]["first"], a2_row["start"] - 56)

        # Regenerate audio mode on edit bridge
        parsed.bridges[0]["audio_mode"] = "regenerate"
        parsed.all_bridges[0]["audio_mode"] = "regenerate"
        self._assert_matches_reference(env, parsed, manifest)

        # Odd and boundary crossfade widths (1, 5, 12) + sound='from'/'to'/'screen'
        for fade in (1, 5, 12):
            for sound_mode in ("screen", "a1", "b1"):
                parsed.overlap_switches[0] = {
                    "id": "sw1", "from": "a1", "to": "b1", "at": 36, "fade": fade, "sound": sound_mode
                }
                self._assert_matches_reference(env, parsed, manifest)

        # Range slicing across gaps, crossfades, edit bridges, and inserting bridges
        for in_f, out_f in ((0, 40), (30, 75), (90, 150), (110, 174)):
            self._assert_matches_reference(env, parsed, manifest, in_frame=in_f, out_frame=out_f)

        # loop_trim on multi-frame trailing row
        self._assert_matches_reference(env, parsed, manifest, loop_trim=True)

        # loop_trim when trailing row has length 1 (pops last row)
        parsed_tail1 = SimpleNamespace(
            boxes=[
                SimpleNamespace(id="x1", frames=10, cut=True),
                SimpleNamespace(id="x2", frames=1, cut=True),
            ],
            tracks=[{"id": "v1", "type": "video", "name": "Video 1"}],
            placements={
                "x1": {"id": "x1", "track": "v1", "start": 0, "end": 10},
                "x2": {"id": "x2", "track": "v1", "start": 10, "end": 11},
            },
            all_bridges=[],
            bridges=[],
            overlap_switches=[],
            trim_in=[0, 0],
        )
        self._assert_matches_reference(env, parsed_tail1, {"segments": [], "bridges": []}, loop_trim=True)

    def test_scaling_regression_120_box_multitrack_timeline(self):
        import time

        env = self._load_edit_list_env()
        track_output = env[0]
        tracks = [{"id": f"v{i}", "type": "video", "name": f"Video {i}"} for i in range(1, 4)]
        boxes, placements, trim_in, switches, bridges = [], {}, [], [], []
        bridge_entries = []
        cursors = {"v1": 0, "v2": 12, "v3": 24}
        prev_on_track = {}
        for i in range(120):
            tid = f"v{(i % 3) + 1}"
            bid = f"b{i}"
            start = cursors[tid]
            frames = 48
            has_gap = (i % 5 == 0)
            cursors[tid] = start + frames + (4 if has_gap else 0)
            boxes.append(SimpleNamespace(id=bid, frames=frames, cut=True))
            placements[bid] = {"id": bid, "track": tid, "start": start, "end": start + frames}
            trim_in.append(i % 6)
            if i >= 1 and i % 3 == 1:
                a, b = placements[f"b{i - 1}"], placements[bid]
                lo, hi = max(a["start"], b["start"]), min(a["end"], b["end"])
                if hi - lo >= 16:
                    switches.append({
                        "id": f"sw{i}",
                        "from": f"b{i - 1}",
                        "to": bid,
                        "at": (lo + hi) // 2,
                        "fade": 6 if i % 2 else 0,
                        "sound": "screen",
                    })
            if tid == "v1" and prev_on_track.get(tid) is not None and placements[prev_on_track[tid]]["end"] == start:
                if i % 12 == 3:
                    bridges.append({"before": bid, "mode": "edit", "left": 4, "right": 4, "audio_mode": "keep_original"})
                    bridge_entries.append({"box": bid, "frames": 8, "context_frames": 0, "timeline": {"mode": "edit", "left": 4, "right": 4}})
                elif i % 12 == 9:
                    bridges.append({"before": bid, "mode": "insert", "frames": 6})
            prev_on_track[tid] = bid

        parsed = SimpleNamespace(
            boxes=boxes,
            tracks=tracks,
            placements=placements,
            all_bridges=bridges,
            bridges=bridges,
            overlap_switches=switches,
            trim_in=trim_in,
        )
        manifest = {"segments": [], "bridges": bridge_entries}

        # Exact row-for-row parity with per-frame reference
        self._assert_matches_reference(env, parsed, manifest)

        # Timing regression guard: interval sweep should run in a few ms (vs 146.91 ms baseline)
        times_ms = []
        for _ in range(5):
            t0 = time.perf_counter()
            track_output.edit_list(parsed, manifest)
            times_ms.append((time.perf_counter() - t0) * 1000.0)
        median_ms = sorted(times_ms)[len(times_ms) // 2]
        self.assertLess(
            median_ms,
            50.0,
            f"120-box edit_list median {median_ms:.2f} ms regressed (expected well below 146.91 ms baseline)",
        )


if __name__ == "__main__":
    unittest.main()
