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
        saved_attrs = {}
        _missing = object()

        def _sync_parent(name, mod):
            if "." in name:
                parent_name, attr = name.rsplit(".", 1)
                parent = sys.modules.get(parent_name)
                if parent is not None:
                    if (parent_name, attr) not in saved_attrs:
                        saved_attrs[(parent_name, attr)] = getattr(parent, attr, _missing)
                    setattr(parent, attr, mod)

        def _set_mod(name, mod):
            if name not in saved:
                saved[name] = sys.modules.get(name)
            sys.modules[name] = mod
            _sync_parent(name, mod)

        def _load_saved(name, rel_path):
            if name not in saved:
                saved[name] = sys.modules.get(name)
            mod = _load_module(name, rel_path)
            _sync_parent(name, mod)
            return mod

        def _restore():
            for (parent_name, attr), prev in saved_attrs.items():
                parent = sys.modules.get(parent_name)
                if parent is not None:
                    if prev is _missing:
                        if hasattr(parent, attr):
                            delattr(parent, attr)
                    else:
                        setattr(parent, attr, prev)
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


if __name__ == "__main__":
    unittest.main()
