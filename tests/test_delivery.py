"""Unit tests for unified PyAV delivery profiles, audio routing/stems, and multi-format artifacts."""

import importlib.util
import json
import math
import os
import sys
import tempfile
import unittest
from pathlib import Path

import av

REPO_ROOT = Path(__file__).resolve().parents[1]


def _load_module(name, rel_path):
    spec = importlib.util.spec_from_file_location(name, REPO_ROOT / rel_path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


# Load pure-Python / PyAV modules directly (without importing ComfyUI or torch).
if "h3_continuity" not in sys.modules:
    import types
    pkg = types.ModuleType("h3_continuity")
    pkg.__path__ = [str(REPO_ROOT / "h3_continuity")]
    sys.modules["h3_continuity"] = pkg

if "h3_continuity.layers" not in sys.modules:
    import types as _types
    _layers = _types.ModuleType("h3_continuity.layers")
    _layers.FEATURE = "video-layers-1"
    _layers.ids = lambda parsed: []
    _layers.clip_layers = lambda parsed, idx: []
    _layers.validate = lambda parsed, boxes, requires: ({}, {})
    _layers.check_memory = lambda parsed: None
    _layers.layer_of = lambda parsed, target: None
    _layers.stacked = lambda parsed, index: False
    sys.modules["h3_continuity.layers"] = _layers
    _still_scene = _types.ModuleType("h3_continuity.still_scene")
    _still_scene.validate = lambda *a, **kw: None
    sys.modules["h3_continuity.still_scene"] = _still_scene
    _ref_assets = _types.ModuleType("h3_continuity.reference_assets")
    _ref_assets.validate = lambda *a, **kw: None
    sys.modules["h3_continuity.reference_assets"] = _ref_assets

delivery = _load_module("h3_continuity.delivery", "h3_continuity/delivery.py")
timing = _load_module("h3_continuity.timing", "h3_continuity/timing.py")
timeline = _load_module("h3_continuity.timeline", "h3_continuity/timeline.py")
tracks = _load_module("h3_continuity.tracks", "h3_continuity/tracks.py")


def _encode_synthetic_video(path, *, container_name, video_codec_key, audio_format_key, width=256, height=144, fps=24, num_frames=12):
    """Encode a real synthetic video+audio file via PyAV using the delivery registry."""
    v_spec = delivery.VIDEO_CODECS[video_codec_key]
    a_spec = delivery.AUDIO_FORMATS[audio_format_key]
    av_fmt = {"mp4": "mp4", "mov": "mov", "mkv": "matroska"}[container_name]
    pix_fmt = v_spec["sdr_pix_fmt"]
    with av.open(str(path), mode="w", format=av_fmt) as out:
        vstream = out.add_stream(v_spec["encoder"], rate=fps)
        vstream.width = width
        vstream.height = height
        vstream.pix_fmt = pix_fmt
        opts = dict(v_spec.get("options") or {})
        if v_spec.get("supports_crf"):
            opts["crf"] = "23"
        if opts:
            vstream.options = opts

        # Generate synthetic stereo sine wave matching video duration (0.5s at 24fps for 12 frames)
        sample_rate = 48000
        total_samples = int(round(num_frames / fps * sample_rate))
        left = [0.2 * math.sin(2.0 * math.pi * 440.0 * i / sample_rate) for i in range(total_samples)]
        right = [0.2 * math.sin(2.0 * math.pi * 660.0 * i / sample_rate) for i in range(total_samples)]

        astream = out.add_stream(a_spec["encoder"], rate=sample_rate)
        astream.layout = "stereo"
        if a_spec.get("default_bitrate"):
            astream.bit_rate = a_spec["default_bitrate"]
        if audio_format_key == "flac":
            astream.codec_context.format = "s32"

        for i in range(num_frames):
            frame = av.VideoFrame(width, height, pix_fmt)
            for pl in frame.planes:
                pl.update(bytes(pl.buffer_size))
            frame.pts = i
            for pkt in vstream.encode(frame):
                out.mux(pkt)
        for pkt in vstream.encode():
            out.mux(pkt)

        delivery.encode_audio_to_stream(out, astream, [left, right], sample_rate, audio_format_key)


class DeliveryRegistryAndProbingTest(unittest.TestCase):
    def test_probe_capabilities_exposes_all_profiles_and_codecs(self):
        caps = delivery.probe_capabilities()
        self.assertIn("containers", caps)
        self.assertIn("video_codecs", caps)
        self.assertIn("audio_formats", caps)
        self.assertIn("profiles", caps)
        self.assertIn("audio_routing_modes", caps)
        self.assertEqual(caps["audio_routing_modes"], ["replace", "mix", "generated_only"])
        self.assertEqual([s["id"] for s in caps["stem_formats"]], ["wav", "flac"])
        profile_ids = {p["id"] for p in caps["profiles"]}
        for profile_key in ("h264_mp4", "hevc_mp4", "prores_422_mov", "prores_422_hq_mov", "dnxhr_mov", "ffv1_mkv"):
            self.assertIn(profile_key, profile_ids)
        self.assertTrue(caps["video_codecs"]["H.264"]["available"])
        self.assertTrue(caps["video_codecs"]["ProRes 422 HQ"]["available"])
        self.assertTrue(caps["audio_formats"]["pcm_s24le"]["available"])
        self.assertTrue(caps["audio_formats"]["flac"]["available"])

    def test_resolve_delivery_spec_backward_compatible_default(self):
        spec = delivery.resolve_delivery_spec({"quality": "master"}, default_crf=18, check_available=True)
        self.assertTrue(spec["is_default_mp4"])
        self.assertEqual(spec["container"], "mp4")
        self.assertEqual(spec["extension"], ".mp4")
        self.assertEqual(spec["video_codec"], "H.264")
        self.assertEqual(spec["audio_format"], "aac")
        self.assertEqual(spec["audio_routing"], "replace")
        self.assertEqual(spec["crf"], 18)

    def test_resolve_delivery_spec_mezzanine_profiles(self):
        prores = delivery.resolve_delivery_spec({"profile": "prores_422_hq_mov"}, check_available=True)
        self.assertFalse(prores["is_default_mp4"])
        self.assertEqual(prores["container"], "mov")
        self.assertEqual(prores["extension"], ".mov")
        self.assertEqual(prores["video_codec"], "ProRes 422 HQ")
        self.assertEqual(prores["audio_format"], "pcm_s24le")
        self.assertIsNone(prores["crf"])

        dnxhr = delivery.resolve_delivery_spec({"profile": "dnxhr_hq_mov"}, check_available=True)
        self.assertEqual(dnxhr["video_codec"], "DNxHR")
        self.assertEqual(dnxhr["container"], "mov")

        ffv1 = delivery.resolve_delivery_spec({"profile": "ffv1_mkv"}, check_available=True)
        self.assertEqual(ffv1["container"], "mkv")
        self.assertEqual(ffv1["extension"], ".mkv")
        self.assertEqual(ffv1["video_codec"], "FFV1")
        self.assertEqual(ffv1["audio_format"], "flac")

    def test_resolve_delivery_spec_rejects_incompatible_container_codec(self):
        with self.assertRaises(ValueError):
            delivery.resolve_delivery_spec({"container": "mp4", "video_codec": "prores_422_hq"}, check_available=False)
        with self.assertRaises(ValueError):
            delivery.resolve_delivery_spec({"container": "mp4", "audio_format": "pcm_s24le"}, check_available=False)
        with self.assertRaises(ValueError):
            delivery.resolve_delivery_spec({"audio_routing": "invalid_mode"}, check_available=False)

    def test_delivery_fingerprint_key_changes_with_options(self):
        base = delivery.resolve_delivery_spec({"quality": "master"}, check_available=False)
        prores = delivery.resolve_delivery_spec({"profile": "prores_422_hq_mov"}, check_available=False)
        mixed = delivery.resolve_delivery_spec({"quality": "master", "audio_routing": "mix", "soundtrack_gain_db": -3.0}, check_available=False)
        self.assertNotEqual(delivery.delivery_fingerprint_key(base), delivery.delivery_fingerprint_key(prores))
        self.assertNotEqual(delivery.delivery_fingerprint_key(base), delivery.delivery_fingerprint_key(mixed))


class RealPyAVEncodingAndStemsTest(unittest.TestCase):
    def test_encode_and_decode_mezzanine_formats(self):
        cases = [
            ("mp4", "H.264", "aac", "h264"),
            ("mov", "ProRes 422 HQ", "pcm_s24le", "prores"),
            ("mov", "DNxHR", "pcm_s24le", "dnxhd"),
            ("mkv", "FFV1", "flac", "ffv1"),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            for container_name, vcodec, afmt, expected_vname in cases:
                with self.subTest(container=container_name, vcodec=vcodec, afmt=afmt):
                    ext = delivery.CONTAINERS[container_name]["extension"]
                    out_path = Path(tmp) / f"test_{expected_vname}{ext}"
                    _encode_synthetic_video(
                        out_path,
                        container_name=container_name,
                        video_codec_key=vcodec,
                        audio_format_key=afmt,
                        width=256,
                        height=144,
                        fps=24,
                        num_frames=12,
                    )
                    self.assertTrue(out_path.is_file())
                    with av.open(str(out_path)) as inp:
                        self.assertEqual(len(inp.streams.video), 1)
                        self.assertEqual(len(inp.streams.audio), 1)
                        vs = inp.streams.video[0]
                        self.assertEqual(vs.codec_context.name, expected_vname)
                        self.assertEqual((vs.width, vs.height), (256, 144))
                        frames = sum(1 for _ in inp.decode(vs))
                        self.assertEqual(frames, 12)

    def test_audio_bus_mixing_gain_and_clipping_protection(self):
        sr = 48000
        n = 4800
        gen = ([[0.5] * n, [0.5] * n], sr)
        st = ([[0.8] * n, [0.8] * n], sr)

        # replace: soundtrack wins
        rep_ch, rep_sr = delivery.mix_audio_buses(gen, st, mode="replace")
        self.assertEqual(rep_sr, sr)
        self.assertAlmostEqual(rep_ch[0][100], 0.8, places=4)

        # generated_only: generated wins even when soundtrack present
        go_ch, _ = delivery.mix_audio_buses(gen, st, mode="generated_only")
        self.assertAlmostEqual(go_ch[0][100], 0.5, places=4)

        # mix with hot gain (+6 dB each) triggers soft-knee clipping protection and stays <= 1.0
        mix_ch, _ = delivery.mix_audio_buses(
            gen, st, mode="mix", generated_gain_db=6.0, soundtrack_gain_db=6.0
        )
        peak = max(abs(x) for ch in mix_ch for x in ch)
        self.assertLessEqual(peak, 1.0)
        self.assertGreater(peak, 0.9)

        # mix with -6 dB attenuation
        att_ch, _ = delivery.mix_audio_buses(
            gen, None, mode="mix", generated_gain_db=-6.0206
        )
        self.assertAlmostEqual(att_ch[0][100], 0.25, places=2)

    def test_export_lossless_audio_stems_wav_and_flac(self):
        sr = 48000
        n = 9600  # 0.2s
        gen = ([[0.3 * math.sin(2 * math.pi * 220 * i / sr) for i in range(n)]] * 2, sr)
        slot0 = ([[0.25 * math.sin(2 * math.pi * 440 * i / sr) for i in range(n)]] * 2, sr)
        mixed = delivery.mix_audio_buses(gen, slot0, mode="mix")

        with tempfile.TemporaryDirectory() as tmp:
            for stem_fmt, expected_codec in (("wav", "pcm_s24le"), ("flac", "flac")):
                with self.subTest(stem_format=stem_fmt):
                    stems = delivery.export_audio_stems(
                        tmp,
                        "demo_seq",
                        generated=gen,
                        soundtrack_slots={"audio1": slot0},
                        mixed=mixed,
                        stem_format=stem_fmt,
                    )
                    roles = [s["role"] for s in stems]
                    self.assertEqual(roles, ["generated", "soundtrack_audio1", "mix"])
                    for item in stems:
                        p = Path(item["path"])
                        self.assertTrue(p.is_file())
                        self.assertTrue(item["file"].endswith(f".{stem_fmt}"))
                        with av.open(str(p)) as inp:
                            self.assertEqual(len(inp.streams.audio), 1)
                            astream = inp.streams.audio[0]
                            self.assertEqual(astream.codec_context.name, expected_codec)
                            self.assertEqual(astream.sample_rate, sr)
                            decoded_samples = sum(f.samples for f in inp.decode(astream))
                            self.assertEqual(decoded_samples, n)


class ArtifactsMultiFormatTest(unittest.TestCase):
    def _make_artifacts(self, tmp):
        import types
        # Stub nodes/audio_tracks/store to avoid importing torch when loading artifacts.py
        for mod_name in ("h3_continuity.audio_tracks", "h3_continuity.nodes", "h3_continuity.store"):
            if mod_name not in sys.modules:
                sys.modules[mod_name] = types.ModuleType(mod_name)
        if "h3_continuity.timeline_api" not in sys.modules:
            tpkg = types.ModuleType("h3_continuity.timeline_api")
            tpkg.__path__ = [str(REPO_ROOT / "h3_continuity/timeline_api")]
            sys.modules["h3_continuity.timeline_api"] = tpkg
        if "h3_continuity.timeline_api.contracts" not in sys.modules:
            import hashlib
            contracts = types.ModuleType("h3_continuity.timeline_api.contracts")

            class APIError(Exception):
                def __init__(self, code, message, status=400, **details):
                    super().__init__(message)
                    self.code, self.message, self.status, self.details = code, message, status, details

            def digest(value):
                return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()[:16]

            contracts.APIError = APIError
            contracts.digest = digest
            contracts.canonical = lambda value: json.dumps(value, sort_keys=True, separators=(",", ":"))
            sys.modules["h3_continuity.timeline_api.contracts"] = contracts
        else:
            contracts = sys.modules["h3_continuity.timeline_api.contracts"]
        assets = _load_module("h3_continuity.timeline_api.assets", "h3_continuity/timeline_api/assets.py")
        if "h3_continuity.timeline_api.planning" not in sys.modules:
            pl = types.ModuleType("h3_continuity.timeline_api.planning")
            pl.media_units = lambda *a, **kw: []
            pl.native_status = lambda *a, **kw: {}
            sys.modules["h3_continuity.timeline_api.planning"] = pl
        artifacts_mod = _load_module("h3_continuity.timeline_api.artifacts", "h3_continuity/timeline_api/artifacts.py")

        class FakeRecords:
            def __init__(self, root):
                self.root = Path(root)
                self.blobs = {}

            def put_immutable_blob_record(self, kind, record):
                self.blobs[(kind, record["id"])] = dict(record)

            def get_blob_record(self, kind, identifier):
                return self.blobs[(kind, identifier)]

        rec_root = Path(tmp) / "records"
        out_root = Path(tmp) / "output"
        rec_root.mkdir(parents=True, exist_ok=True)
        out_root.mkdir(parents=True, exist_ok=True)
        return artifacts_mod.Artifacts(FakeRecords(rec_root), out_root), out_root, contracts.APIError

    def test_snapshot_supports_video_and_audio_and_rejects_invalid(self):
        with tempfile.TemporaryDirectory() as tmp:
            arts, out_root, APIError = self._make_artifacts(tmp)
            seq_dir = out_root / "h3_sequences" / "demo"
            seq_dir.mkdir(parents=True, exist_ok=True)
            project = {
                "id": "proj_1",
                "revision": 1,
                "profile_sha256": "abc123",
                "profile_snapshot": {"output_fps": 24},
                "prepared": {"settings": {"width": 256, "height": 144}},
            }
            job = {"id": "export_1", "created": "2026-12-26T00:00:00Z"}

            # 1. ProRes MOV + FFV1 MKV + H.264 MP4
            for cname, vcodec, afmt, fname in (
                ("mp4", "H.264", "aac", "demo_full.mp4"),
                ("mov", "ProRes 422 HQ", "pcm_s24le", "demo_prores.mov"),
                ("mkv", "FFV1", "flac", "demo_ffv1.mkv"),
            ):
                _encode_synthetic_video(seq_dir / fname, container_name=cname, video_codec_key=vcodec, audio_format_key=afmt, num_frames=12)
                rec = arts.snapshot(
                    project,
                    job,
                    {"type": "output", "subfolder": "h3_sequences/demo", "filename": fname, "output_frames": 12},
                    expected_frames=12,
                    kind="delivery_video",
                )
                self.assertEqual(rec["frames"], 12)
                self.assertEqual(rec["extension"], Path(fname).suffix)
                self.assertTrue(arts.path(rec["id"]).name.endswith(Path(fname).suffix))

            # 2. 24-bit WAV and FLAC stems
            sr = 48000
            samples = [[0.2 * math.sin(2 * math.pi * 440 * i / sr) for i in range(4800)]] * 2
            for stem_fmt, afmt in (("wav", "pcm_s24le"), ("flac", "flac")):
                fname = f"demo_stem.{stem_fmt}"
                delivery.write_audio_file(seq_dir / fname, samples, sr, audio_format=afmt)
                rec = arts.snapshot(
                    project,
                    job,
                    {"type": "output", "subfolder": "h3_sequences/demo", "filename": fname, "audio_sample_rate": sr},
                    expected_frames=0,
                    kind="audio_stem_mix",
                )
                self.assertEqual(rec["extension"], f".{stem_fmt}")
                self.assertEqual(rec["audio"]["sample_rate"], sr)

            # 3. Reject unsupported extension and path traversal
            (seq_dir / "bad.txt").write_text("nope", encoding="utf-8")
            with self.assertRaises(APIError):
                arts._source({"type": "output", "subfolder": "h3_sequences/demo", "filename": "bad.txt"})
            with self.assertRaises(APIError):
                arts._source({"type": "output", "subfolder": "h3_sequences/demo", "filename": "../escape.mp4"})
            with self.assertRaises(APIError):
                arts._source({"type": "output", "subfolder": "../../etc", "filename": "passwd.mp4"})

    def test_export_project_verifies_expected_revision(self):
        import types
        with tempfile.TemporaryDirectory() as tmp:
            arts, _, APIError = self._make_artifacts(tmp)
            # Load TimelineAPI.export_project directly without importing full ComfyUI runtime
            contracts = sys.modules["h3_continuity.timeline_api.contracts"]
            if not hasattr(contracts, "API_VERSION"):
                contracts.API_VERSION = 1
            if not hasattr(contracts, "LIMITS"):
                contracts.LIMITS = {}
            if not hasattr(contracts, "SCHEMAS"):
                contracts.SCHEMAS = {}
            if not hasattr(contracts, "schemas"):
                contracts.schemas = lambda: {}
            if not hasattr(contracts, "validate"):
                contracts.validate = lambda _name, body: body
            if "h3_continuity.timeline_api.records" not in sys.modules:
                rec_mod = types.ModuleType("h3_continuity.timeline_api.records")
                rec_mod.Records = object
                sys.modules["h3_continuity.timeline_api.records"] = rec_mod
            if "h3_continuity.timeline_api.profiles" not in sys.modules:
                prof_mod = types.ModuleType("h3_continuity.timeline_api.profiles")
                prof_mod.Profiles = object
                sys.modules["h3_continuity.timeline_api.profiles"] = prof_mod
            if "h3_continuity.timeline_api.jobs" not in sys.modules:
                jobs_mod = types.ModuleType("h3_continuity.timeline_api.jobs")
                jobs_mod.Jobs = object
                sys.modules["h3_continuity.timeline_api.jobs"] = jobs_mod
            service_mod = _load_module("h3_continuity.timeline_api.service", "h3_continuity/timeline_api/service.py")

            class StubRecords:
                def get_project(self, project_id):
                    return {"id": project_id, "revision": 4, "lease": None}

            api = object.__new__(service_mod.TimelineAPI)
            api.artifacts = arts
            api.records = StubRecords()

            # Missing or non-int expected_revision -> 400 invalid_request
            for bad in ({}, {"expected_revision": None}, {"expected_revision": "4"}, {"expected_revision": True}, {"expected_revision": 0}):
                with self.assertRaises(APIError) as ctx:
                    api.export_project("proj_1", {"kind": "video", **bad})
                self.assertEqual(ctx.exception.status, 400)
                self.assertEqual(ctx.exception.code, "invalid_request")

            # Mismatched expected_revision -> 409 revision_conflict
            with self.assertRaises(APIError) as ctx:
                api.export_project("proj_1", {"kind": "video", "expected_revision": 3})
            self.assertEqual(ctx.exception.status, 409)
            self.assertEqual(ctx.exception.code, "revision_conflict")
            self.assertEqual(ctx.exception.details.get("details", ctx.exception.details).get("current_revision"), 4)


class VectorizedAudioParityAndRegressionTest(unittest.TestCase):
    @staticmethod
    def _make_test_waveforms():
        """Return (mono_list, stereo_list) containing quiet, full-scale, negative, and clipping samples."""
        base = [
            -1.75, -1.0, -0.99, -0.98, -0.75, -0.5, -0.123456, -1e-5,
            0.0, 1e-5, 0.123456, 0.5, 0.75, 0.98, 0.99, 1.0, 1.75,
        ]
        # Add a short sine sweep with occasional clipping peaks
        for i in range(128):
            base.append(1.25 * math.sin(2.0 * math.pi * i / 37.0))
        right = [(-0.85 * v) + (0.25 if idx % 11 == 0 else 0.0) for idx, v in enumerate(base)]
        return [base], [base, right]

    def test_pack_audio_planes_numpy_matches_python_reference(self):
        np = delivery._get_numpy()
        if np is None:
            self.skipTest("numpy not installed")
        import array

        mono_list, stereo_list = self._make_test_waveforms()
        for layout_name, ch_list in (("mono", mono_list), ("stereo", stereo_list)):
            arr = np.asarray(ch_list, dtype=np.float32)
            # Round-trip through float32 so both paths see identical float32 inputs
            ch_list_f32 = arr.tolist()

            for fmt in ("fltp", "s16", "s32"):
                with self.subTest(layout=layout_name, sample_format=fmt):
                    py_planes = delivery._pack_audio_planes_python(ch_list_f32, fmt)
                    np_planes = delivery._pack_audio_planes(arr, fmt)
                    self.assertEqual(len(np_planes), len(py_planes))
                    for py_raw, np_raw in zip(py_planes, np_planes):
                        self.assertEqual(len(np_raw), len(py_raw))
                        if fmt == "fltp":
                            py_vals = array.array("f")
                            py_vals.frombytes(py_raw)
                            np_vals = array.array("f")
                            np_vals.frombytes(np_raw)
                            for a, b in zip(py_vals, np_vals):
                                self.assertAlmostEqual(a, b, delta=1e-6)
                        elif fmt == "s16":
                            py_vals = array.array("h")
                            py_vals.frombytes(py_raw)
                            np_vals = array.array("h")
                            np_vals.frombytes(np_raw)
                            for a, b in zip(py_vals, np_vals):
                                self.assertLessEqual(abs(a - b), 1)
                        elif fmt == "s32":
                            py_vals = array.array("i")
                            py_vals.frombytes(py_raw)
                            np_vals = array.array("i")
                            np_vals.frombytes(np_raw)
                            for a, b in zip(py_vals, np_vals):
                                # Exact 24-bit alignment in upper 24 bits of s32
                                self.assertEqual(b & 0xFF, 0)
                                self.assertLessEqual(abs(a - b), 1)

    def test_clip_protection_vectorized_matches_python_reference(self):
        np = delivery._get_numpy()
        if np is None:
            self.skipTest("numpy not installed")
        mono_list, stereo_list = self._make_test_waveforms()
        for layout_name, ch_list in (("mono", mono_list), ("stereo", stereo_list)):
            arr = np.asarray(ch_list, dtype=np.float32)
            ch_list_f32 = arr.tolist()
            py_out = delivery._apply_clip_protection(ch_list_f32)
            np_out = delivery._apply_clip_protection_numpy(arr)
            with self.subTest(backend="numpy", layout=layout_name):
                self.assertLessEqual(float(np.max(np.abs(np_out))), 1.0)
                for c in range(len(py_out)):
                    for a, b in zip(py_out[c], np_out[c].tolist()):
                        self.assertAlmostEqual(a, b, delta=1e-6)

            try:
                import torch
            except ImportError:
                torch = None
            if torch is not None:
                with self.subTest(backend="torch", layout=layout_name):
                    t_out = delivery._apply_clip_protection_tensor(torch.from_numpy(arr.copy()))
                    self.assertLessEqual(float(t_out.abs().max().item()), 1.0)
                    for c in range(len(py_out)):
                        for a, b in zip(py_out[c], t_out[c].tolist()):
                            self.assertAlmostEqual(a, b, delta=1e-6)

    def test_write_audio_file_no_redundant_to_channel_lists(self):
        from unittest import mock

        sr = 48000
        _, stereo_list = self._make_test_waveforms()
        with tempfile.TemporaryDirectory() as tmp:
            # 1. Plain list input: _to_channel_lists called once (not twice)
            with mock.patch.object(delivery, "_to_channel_lists", wraps=delivery._to_channel_lists) as spy:
                info = delivery.write_audio_file(
                    os.path.join(tmp, "list.wav"), stereo_list, sr, audio_format="pcm_s24le"
                )
                self.assertEqual(spy.call_count, 1)
                self.assertEqual(info["channels"], 2)
                self.assertEqual(info["samples"], len(stereo_list[0]))

            # 2. NumPy array input: _to_channel_lists never called
            np = delivery._get_numpy()
            if np is not None:
                arr = np.asarray(stereo_list, dtype=np.float32)
                with mock.patch.object(delivery, "_to_channel_lists", wraps=delivery._to_channel_lists) as spy:
                    info = delivery.write_audio_file(
                        os.path.join(tmp, "numpy.wav"), arr, sr, audio_format="pcm_s24le"
                    )
                    self.assertEqual(spy.call_count, 0)
                    self.assertEqual(info["channels"], 2)
                    self.assertEqual(info["samples"], arr.shape[1])

                # 3. PyTorch tensor input: _to_channel_lists never called
                try:
                    import torch
                except ImportError:
                    torch = None
                if torch is not None:
                    tensor = torch.from_numpy(arr.copy())
                    with mock.patch.object(delivery, "_to_channel_lists", wraps=delivery._to_channel_lists) as spy:
                        info = delivery.write_audio_file(
                            os.path.join(tmp, "torch.flac"), tensor, sr, audio_format="flac"
                        )
                        self.assertEqual(spy.call_count, 0)
                        self.assertEqual(info["channels"], 2)
                        self.assertEqual(info["samples"], tensor.shape[1])

            # 4. Simulated no-NumPy environment still falls back cleanly and calls _to_channel_lists once
            with mock.patch.object(delivery, "_get_numpy", return_value=None):
                with mock.patch.object(delivery, "_to_channel_lists", wraps=delivery._to_channel_lists) as spy:
                    info = delivery.write_audio_file(
                        os.path.join(tmp, "fallback.wav"), stereo_list, sr, audio_format="pcm_s16le"
                    )
                    self.assertEqual(spy.call_count, 1)
                    self.assertEqual(info["samples"], len(stereo_list[0]))

    def test_mix_audio_buses_vectorized_gain_in_generated_only_and_replace(self):
        from unittest import mock

        sr = 48000
        _, stereo_list = self._make_test_waveforms()
        np = delivery._get_numpy()

        # Reference pure-Python output for +6 dB gain with clip protection
        ref_go, ref_sr = delivery.mix_audio_buses(
            (stereo_list, sr), None, mode="generated_only", generated_gain_db=6.0
        )
        ref_rep, _ = delivery.mix_audio_buses(
            (stereo_list, sr), (stereo_list, sr), mode="replace", soundtrack_gain_db=6.0
        )
        self.assertEqual(ref_sr, sr)

        if np is not None:
            arr = np.asarray(stereo_list, dtype=np.float32)
            with mock.patch.object(delivery, "_to_channel_lists", wraps=delivery._to_channel_lists) as spy:
                out_go, out_sr = delivery.mix_audio_buses(
                    (arr, sr), None, mode="generated_only", generated_gain_db=6.0
                )
                out_rep_st, _ = delivery.mix_audio_buses(
                    (arr, sr), (arr, sr), mode="replace", soundtrack_gain_db=6.0
                )
                out_rep_gen, _ = delivery.mix_audio_buses(
                    (arr, sr), None, mode="replace", generated_gain_db=6.0
                )
                self.assertEqual(spy.call_count, 0)
                self.assertEqual(out_sr, sr)
                self.assertIsInstance(out_go, np.ndarray)
                self.assertIsInstance(out_rep_st, np.ndarray)
                self.assertIsInstance(out_rep_gen, np.ndarray)
                for c in range(2):
                    for a, b in zip(ref_go[c], out_go[c].tolist()):
                        self.assertAlmostEqual(a, b, delta=1e-5)
                    for a, b in zip(ref_rep[c], out_rep_st[c].tolist()):
                        self.assertAlmostEqual(a, b, delta=1e-5)

        try:
            import torch
        except ImportError:
            torch = None
        if torch is not None:
            t = torch.tensor(stereo_list, dtype=torch.float32)
            with mock.patch.object(delivery, "_to_channel_lists", wraps=delivery._to_channel_lists) as spy:
                out_go, out_sr = delivery.mix_audio_buses(
                    (t, sr), None, mode="generated_only", generated_gain_db=6.0
                )
                out_rep_st, _ = delivery.mix_audio_buses(
                    (t, sr), (t, sr), mode="replace", soundtrack_gain_db=6.0
                )
                out_rep_gen, _ = delivery.mix_audio_buses(
                    (t, sr), None, mode="replace", generated_gain_db=6.0
                )
                self.assertEqual(spy.call_count, 0)
                self.assertEqual(out_sr, sr)
                self.assertIsInstance(out_go, torch.Tensor)
                self.assertIsInstance(out_rep_st, torch.Tensor)
                self.assertIsInstance(out_rep_gen, torch.Tensor)
                for c in range(2):
                    for a, b in zip(ref_go[c], out_go[c].tolist()):
                        self.assertAlmostEqual(a, b, delta=1e-5)
                    for a, b in zip(ref_rep[c], out_rep_st[c].tolist()):
                        self.assertAlmostEqual(a, b, delta=1e-5)


if __name__ == "__main__":
    unittest.main()
