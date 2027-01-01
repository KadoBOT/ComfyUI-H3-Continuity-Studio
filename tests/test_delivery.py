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


def _load_module(name, rel_path, *, reuse=False):
    if reuse and name in sys.modules:
        return sys.modules[name]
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

delivery = _load_module("h3_continuity.delivery", "h3_continuity/delivery.py", reuse=True)
timing = _load_module("h3_continuity.timing", "h3_continuity/timing.py", reuse=True)
timeline = _load_module("h3_continuity.timeline", "h3_continuity/timeline.py", reuse=True)
tracks = _load_module("h3_continuity.tracks", "h3_continuity/tracks.py", reuse=True)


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

    def test_resolve_delivery_spec_audio_clip_protection(self):
        default_spec = delivery.resolve_delivery_spec({"quality": "master"}, check_available=False)
        self.assertTrue(default_spec["audio_clip_protection"])
        self.assertTrue(default_spec["is_default_mp4"])
        self.assertIsNone(delivery.delivery_fingerprint_key(default_spec))

        unprotected = delivery.resolve_delivery_spec({"quality": "master", "audio_clip_protection": False}, check_available=False)
        self.assertFalse(unprotected["audio_clip_protection"])
        self.assertFalse(unprotected["is_default_mp4"])
        fp_unprotected = delivery.delivery_fingerprint_key(unprotected)
        self.assertIsNotNone(fp_unprotected)
        self.assertFalse(fp_unprotected["audio_clip_protection"])

        mix_protected = delivery.resolve_delivery_spec({"audio_routing": "mix", "audio_clip_protection": True}, check_available=False)
        mix_unprotected = delivery.resolve_delivery_spec({"audio_routing": "mix", "audio_clip_protection": False}, check_available=False)
        self.assertNotEqual(
            delivery.delivery_fingerprint_key(mix_protected),
            delivery.delivery_fingerprint_key(mix_unprotected),
        )

    def test_resolve_delivery_spec_in_out_range_validation_and_fingerprint(self):
        default_spec = delivery.resolve_delivery_spec({"quality": "master"}, check_available=False)
        self.assertIsNone(default_spec["in_frame"])
        self.assertIsNone(default_spec["out_frame"])
        self.assertTrue(default_spec["is_default_mp4"])
        self.assertIsNone(delivery.delivery_fingerprint_key(default_spec))

        ranged = delivery.resolve_delivery_spec(
            {"quality": "master", "in_frame": 12, "out_frame": 60}, check_available=False
        )
        self.assertEqual(ranged["in_frame"], 12)
        self.assertEqual(ranged["out_frame"], 60)
        self.assertFalse(ranged["is_default_mp4"])
        fp1 = delivery.delivery_fingerprint_key(ranged)
        self.assertIsNotNone(fp1)
        self.assertEqual(fp1["in_frame"], 12)
        self.assertEqual(fp1["out_frame"], 60)

        ranged2 = delivery.resolve_delivery_spec(
            {"quality": "master", "in_frame": 12, "out_frame": 72}, check_available=False
        )
        self.assertNotEqual(fp1, delivery.delivery_fingerprint_key(ranged2))

        # Non-ranged custom delivery omits in_frame/out_frame from fingerprint key (backward compatible)
        prores = delivery.resolve_delivery_spec({"profile": "prores_422_hq_mov"}, check_available=False)
        fp_prores = delivery.delivery_fingerprint_key(prores)
        self.assertNotIn("in_frame", fp_prores)
        self.assertNotIn("out_frame", fp_prores)

        # Invalid range bounds must be rejected
        for bad in (
            {"in_frame": 10},
            {"out_frame": 20},
            {"in_frame": -1, "out_frame": 10},
            {"in_frame": 20, "out_frame": 20},
            {"in_frame": 30, "out_frame": 10},
            {"in_frame": True, "out_frame": 10},
            {"in_frame": 0, "out_frame": 10.5},
            {"in_frame": "abc", "out_frame": 10},
        ):
            with self.assertRaises(ValueError, msg=f"Expected ValueError for {bad}"):
                delivery.resolve_delivery_spec(bad, check_available=False)

        for bad in ("false", "true", 0, 1):
            with self.assertRaises(ValueError):
                delivery.resolve_delivery_spec({"audio_clip_protection": bad}, check_available=False)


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
    def _make_artifacts(self, tmp, *, owner=None):
        import types
        saved = {}
        saved_attrs = {}

        def _sync_parent(name, mod):
            if "." not in name:
                return
            parent_name, attr = name.rsplit(".", 1)
            parent = sys.modules.get(parent_name)
            if parent is not None:
                if (parent_name, attr) not in saved_attrs:
                    saved_attrs[(parent_name, attr)] = getattr(parent, attr, _MISSING)
                setattr(parent, attr, mod)

        def _set_if_missing(name, factory):
            if name in sys.modules:
                return sys.modules[name]
            saved[name] = None
            mod = factory()
            sys.modules[name] = mod
            _sync_parent(name, mod)
            return mod

        def _restore():
            for name, prev in saved.items():
                if prev is None:
                    sys.modules.pop(name, None)
                else:
                    sys.modules[name] = prev
            for (parent_name, attr), prev in saved_attrs.items():
                parent = sys.modules.get(parent_name)
                if parent is None:
                    continue
                if prev is _MISSING:
                    if hasattr(parent, attr):
                        delattr(parent, attr)
                else:
                    setattr(parent, attr, prev)

        _MISSING = object()
        (owner or self).addCleanup(_restore)

        # Stub nodes/audio_tracks/store to avoid importing torch when loading artifacts.py
        for mod_name in ("h3_continuity.audio_tracks", "h3_continuity.nodes", "h3_continuity.store"):
            _set_if_missing(mod_name, lambda n=mod_name: types.ModuleType(n))

        def _mk_tpkg():
            tpkg = types.ModuleType("h3_continuity.timeline_api")
            tpkg.__path__ = [str(REPO_ROOT / "h3_continuity/timeline_api")]
            return tpkg

        _set_if_missing("h3_continuity.timeline_api", _mk_tpkg)

        def _mk_contracts():
            import hashlib
            c = types.ModuleType("h3_continuity.timeline_api.contracts")

            class APIError(Exception):
                def __init__(self, code, message, status=400, **details):
                    super().__init__(message)
                    self.code, self.message, self.status, self.details = code, message, status, details

            def digest(value):
                return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()[:16]

            c.APIError = APIError
            c.digest = digest
            c.canonical = lambda value: json.dumps(value, sort_keys=True, separators=(",", ":"))
            return c

        contracts = _set_if_missing("h3_continuity.timeline_api.contracts", _mk_contracts)
        _set_if_missing("h3_continuity.timeline_api.assets", lambda: _load_module("h3_continuity.timeline_api.assets", "h3_continuity/timeline_api/assets.py", reuse=True))

        def _mk_planning():
            pl = types.ModuleType("h3_continuity.timeline_api.planning")
            pl.media_units = lambda *a, **kw: []
            pl.native_status = lambda *a, **kw: {}
            return pl

        _set_if_missing("h3_continuity.timeline_api.planning", _mk_planning)
        artifacts_mod = _set_if_missing(
            "h3_continuity.timeline_api.artifacts",
            lambda: _load_module("h3_continuity.timeline_api.artifacts", "h3_continuity/timeline_api/artifacts.py", reuse=True),
        )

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
            stubbed = []
            for mod_name, cls_name in (
                ("h3_continuity.timeline_api.records", "Records"),
                ("h3_continuity.timeline_api.profiles", "Profiles"),
                ("h3_continuity.timeline_api.jobs", "Jobs"),
            ):
                if mod_name not in sys.modules:
                    m = types.ModuleType(mod_name)
                    setattr(m, cls_name, object)
                    sys.modules[mod_name] = m
                    stubbed.append(mod_name)
            if "h3_continuity.timeline_api.service" not in sys.modules:
                stubbed.append("h3_continuity.timeline_api.service")
            if stubbed:
                def _cleanup_stubs():
                    tpkg = sys.modules.get("h3_continuity.timeline_api")
                    for name in stubbed:
                        sys.modules.pop(name, None)
                        attr = name.rsplit(".", 1)[-1]
                        if tpkg is not None and hasattr(tpkg, attr):
                            delattr(tpkg, attr)
                self.addCleanup(_cleanup_stubs)
            service_mod = _load_module("h3_continuity.timeline_api.service", "h3_continuity/timeline_api/service.py", reuse=True)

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


def _count_distinct_10bit_luma_levels(rgb_float):
    """Count distinct 10-bit luma steps in a float32 [H, W, 3] RGB image in [0, 1]."""
    import numpy as np
    luma = 0.2126 * rgb_float[..., 0] + 0.7152 * rgb_float[..., 1] + 0.0722 * rgb_float[..., 2]
    quantized_10bit = np.rint(np.clip(luma, 0.0, 1.0) * 1023.0).astype(np.int32)
    return int(np.unique(quantized_10bit).size)


class TenBitSdrPrecisionTest(unittest.TestCase):
    def _load_video_modules(self):
        """Load media, color, and continuous_decode, restoring any temporary sys.modules stubs on cleanup."""
        try:
            import numpy as np
            import torch
        except ImportError as exc:
            self.skipTest(f"numpy/torch required for 10-bit precision tests: {exc}")

        import contextlib
        import types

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

        # Provide minimal ComfyUI stubs only when running outside a full ComfyUI checkout.
        if "comfy.model_management" not in sys.modules:
            comfy_pkg = types.ModuleType("comfy")
            comfy_pkg.__path__ = []
            mm = types.ModuleType("comfy.model_management")
            mm.throw_exception_if_processing_interrupted = lambda: None
            mm.soft_empty_cache = lambda *a, **kw: None
            comfy_pkg.model_management = mm
            nt = types.ModuleType("comfy.nested_tensor")

            class _NestedTensor:
                is_nested = True

                def __init__(self, tensors):
                    self.tensors = tuple(tensors)

            nt.NestedTensor = _NestedTensor
            comfy_pkg.nested_tensor = nt
            _set_mod("comfy", comfy_pkg)
            _set_mod("comfy.model_management", mm)
            _set_mod("comfy.nested_tensor", nt)
        if "comfy_api.latest" not in sys.modules:
            capi = types.ModuleType("comfy_api")
            capi.__path__ = []
            latest = types.ModuleType("comfy_api.latest")
            latest.__path__ = []
            latest.io = types.SimpleNamespace(
                ComfyNode=object,
                Custom=lambda name: types.SimpleNamespace(Input=lambda *a, **kw: None, Output=lambda *a, **kw: None),
                String=types.SimpleNamespace(Input=lambda *a, **kw: None, Output=lambda *a, **kw: None),
                Int=types.SimpleNamespace(Input=lambda *a, **kw: None, Output=lambda *a, **kw: None),
                Boolean=types.SimpleNamespace(Input=lambda *a, **kw: None, Output=lambda *a, **kw: None),
                Combo=types.SimpleNamespace(Input=lambda *a, **kw: None, Output=lambda *a, **kw: None),
                Vae=types.SimpleNamespace(Input=lambda *a, **kw: None, Output=lambda *a, **kw: None),
                Image=types.SimpleNamespace(Input=lambda *a, **kw: None, Output=lambda *a, **kw: None),
                Audio=types.SimpleNamespace(Input=lambda *a, **kw: None, Output=lambda *a, **kw: None),
                NodeOutput=lambda *a, **kw: a,
                Schema=lambda **kw: kw,
            )
            latest.ui = types.SimpleNamespace()
            input_impl = types.ModuleType("comfy_api.latest._input_impl")
            input_impl.__path__ = []
            video_types = types.ModuleType("comfy_api.latest._input_impl.video_types")

            def _set_color_props(target, color_space="sRGB"):
                if hasattr(target, "colorspace"):
                    target.colorspace = 9 if color_space in ("HDR", "HDR PQ") else 1

            video_types.set_video_color_properties = _set_color_props
            video_types.video_stream_color_space = lambda *_a, **_kw: None
            _set_mod("comfy_api", capi)
            _set_mod("comfy_api.latest", latest)
            _set_mod("comfy_api.latest._input_impl", input_impl)
            _set_mod("comfy_api.latest._input_impl.video_types", video_types)

        media_mod = _load_saved("h3_continuity.media", "h3_continuity/media.py")
        color_mod = _load_saved("h3_continuity.color", "h3_continuity/color.py")

        if (
            "h3_continuity.nodes" not in sys.modules
            or not hasattr(sys.modules["h3_continuity.nodes"], "sequence_read_lock")
            or not hasattr(sys.modules["h3_continuity.nodes"], "CATEGORY")
        ):
            nodes_stub = types.ModuleType("h3_continuity.nodes")
            nodes_stub.CATEGORY = "H3 Continuity"
            nodes_stub.SegmentType = types.SimpleNamespace(Input=lambda *a, **kw: None, Output=lambda *a, **kw: None)
            nodes_stub.sequence_read_lock = lambda _folder: contextlib.nullcontext()
            nodes_stub.sequences_root = lambda: tempfile.gettempdir()
            _set_mod("h3_continuity.nodes", nodes_stub)

        if "h3_continuity.store" not in sys.modules or not hasattr(sys.modules["h3_continuity.store"], "save_segment"):
            _load_saved("h3_continuity.store", "h3_continuity/store.py")
        for mod_name, rel_path in (
            ("h3_continuity.interrupt", "h3_continuity/interrupt.py"),
            ("h3_continuity.latents", "h3_continuity/latents.py"),
            ("h3_continuity.audio_halo", "h3_continuity/audio_halo.py"),
            ("h3_continuity.validation", "h3_continuity/validation.py"),
        ):
            if mod_name not in sys.modules:
                _load_saved(mod_name, rel_path)

        cont_mod = _load_saved("h3_continuity.continuous_decode", "h3_continuity/continuous_decode.py")
        return np, torch, media_mod, color_mod, cont_mod

    def test_is_high_bit_depth_pix_fmt(self):
        _np, _torch, media_mod, _color_mod, _cont_mod = self._load_video_modules()
        for fmt in ("yuv422p10le", "yuv420p10le", "rgb48le", av.VideoFormat("yuv422p10le")):
            self.assertTrue(media_mod._is_high_bit_depth_pix_fmt(fmt), msg=f"Expected >8-bit for {fmt!r}")
        for fmt in ("yuv420p", "yuv422p", "rgb24", av.VideoFormat("yuv420p"), None, "", "not_a_real_pix_fmt"):
            self.assertFalse(media_mod._is_high_bit_depth_pix_fmt(fmt), msg=f"Expected 8-bit/False for {fmt!r}")

    def test_write_segment_video_and_frame_helpers_preserve_10bit_sdr_gradient(self):
        np, torch, media_mod, color_mod, _cont_mod = self._load_video_modules()
        width, height = 512, 64
        ramp = np.linspace(0.0, 1.0, width, dtype=np.float32)
        gradient = np.broadcast_to(ramp[None, :, None], (height, width, 3)).copy()
        tensor_frames = torch.from_numpy(np.stack([gradient, gradient], axis=0))

        with tempfile.TemporaryDirectory() as tmp:
            for codec, ext in (("FFV1", ".mkv"), ("ProRes 422 HQ", ".mov")):
                with self.subTest(path="write_segment_video", codec=codec):
                    out_path = os.path.join(tmp, f"seg_{codec.replace(' ', '_')}{ext}")
                    media_mod.write_segment_video(out_path, tensor_frames, fps=24, crf=16, color_space="sRGB", codec=codec)
                    with av.open(out_path) as container:
                        frame = next(container.decode(video=0))
                        self.assertTrue(media_mod._is_high_bit_depth_pix_fmt(frame.format))
                        decoded = media_mod._frame_to_rgb(frame, "sRGB", "sRGB", width, height, color_mod)
                        self.assertGreater(_count_distinct_10bit_luma_levels(decoded), 256)
                        # Resizing a 10-bit SDR frame in _frame_to_rgb must also keep >8-bit precision.
                        resized = media_mod._frame_to_rgb(frame, "sRGB", "sRGB", width, height // 2, color_mod)
                        self.assertEqual(resized.shape, (height // 2, width, 3))
                        self.assertGreater(_count_distinct_10bit_luma_levels(resized), 256)

                with self.subTest(path="_rgb_to_frame", codec=codec):
                    out_path = os.path.join(tmp, f"rgb_{codec.replace(' ', '_')}{ext}")
                    with av.open(out_path, mode="w") as container:
                        stream = media_mod._add_video_stream(container, 24, width, height, 16, color_space="sRGB", codec=codec)
                        vframe = media_mod._rgb_to_frame(gradient, stream, "sRGB", hdr=False)
                        vframe.pts = 0
                        container.mux(stream.encode(vframe))
                        container.mux(stream.encode(None))
                    with av.open(out_path) as container:
                        frame = next(container.decode(video=0))
                        decoded = media_mod._frame_to_rgb(frame, "sRGB", "sRGB", width, height, color_mod)
                        self.assertGreater(_count_distinct_10bit_luma_levels(decoded), 256)

            # Verify 10-bit SDR decoding keeps itu709 colorspace (no shift toward bt2020).
            pure_green = np.zeros((32, 32, 3), dtype=np.float32)
            pure_green[..., 1] = 0.8
            green_path = os.path.join(tmp, "green_ffv1.mkv")
            with av.open(green_path, mode="w") as container:
                stream = media_mod._add_video_stream(container, 24, 32, 32, 16, color_space="sRGB", codec="FFV1")
                vframe = media_mod._rgb_to_frame(pure_green, stream, "sRGB", hdr=False)
                vframe.pts = 0
                container.mux(stream.encode(vframe))
                container.mux(stream.encode(None))
            with av.open(green_path) as container:
                frame = next(container.decode(video=0))
                frame.colorspace = 2  # unspecified colorspace on stream
                decoded_green = media_mod._frame_to_rgb(frame, "sRGB", "sRGB", 32, 32, color_mod)
                mean_rgb = decoded_green.mean(axis=(0, 1))
                self.assertLess(float(mean_rgb[0]), 0.02)
                self.assertAlmostEqual(float(mean_rgb[1]), 0.8, delta=0.02)
                self.assertLess(float(mean_rgb[2]), 0.02)

    def test_export_continuous_latent_preserves_10bit_sdr_gradient(self):
        np, torch, media_mod, color_mod, cont_mod = self._load_video_modules()
        store_mod = sys.modules["h3_continuity.store"]
        width, height = 512, 64
        n_frames = 22  # 17*1 + 5
        ramp = np.linspace(0.0, 1.0, width, dtype=np.float32)
        gradient = np.broadcast_to(ramp[None, :, None], (height, width, 3)).copy()
        gradient_batch = torch.from_numpy(np.broadcast_to(gradient[None], (n_frames, height, width, 3)).copy())

        class _GradientVAE:
            def decode(self, z):
                t_frames = int(z.shape[2])
                expected_frames = timing.frames_for_tokens(t_frames)
                if expected_frames == gradient_batch.shape[0]:
                    return gradient_batch.clone()
                return gradient_batch[:1].expand(expected_frames, -1, -1, -1).clone()

        with tempfile.TemporaryDirectory() as tmp:
            folder = os.path.join(tmp, "seq")
            os.makedirs(folder, exist_ok=True)
            v_lat = torch.zeros((1, 24, timing.tokens_for_frames(n_frames), height // 16, width // 16), dtype=torch.float32)
            a_lat = torch.zeros((1, 32, 2, timing.ticks_for_frames(n_frames)), dtype=torch.float32)
            entry = {
                "index": 1,
                "stem": "seg_0001",
                "frames": n_frames,
                "context_frames": 0,
                "carried_audio": False,
                "latent_width": width,
                "latent_height": height,
                "created": "2026-12-27T00:00:00",
            }
            store_mod.save_segment(folder, entry, v_lat, a_lat, None)
            store_mod.write_manifest(folder, {"segments": [entry]})

            vae = _GradientVAE()
            for codec, container_name in (("FFV1", "mkv"), ("ProRes 422 HQ", "mov")):
                with self.subTest(codec=codec):
                    out_path, _info = cont_mod.export_continuous_latent(
                        folder,
                        "demo",
                        vae,
                        codec=codec,
                        container=container_name,
                        output_suffix=f"_10bit_{container_name}",
                    )
                    self.assertTrue(os.path.isfile(out_path))
                    with av.open(out_path) as container:
                        frame = next(container.decode(video=0))
                        self.assertTrue(media_mod._is_high_bit_depth_pix_fmt(frame.format))
                        decoded = media_mod._frame_to_rgb(frame, "sRGB", "sRGB", width, height, color_mod)
                        self.assertGreater(_count_distinct_10bit_luma_levels(decoded), 256)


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


class StemPipelineAndCleanupTest(unittest.TestCase):
    """Tests for shared multi-track/single-track stem export, validation errors, and superseded stem cleanup."""

    def _load_isolated_module(self, mod_name, rel_path, stubs):
        from unittest import mock

        fq_name = mod_name if "." in mod_name else f"h3_continuity.{mod_name}"
        saved_attrs = {}
        _missing = object()
        with mock.patch.dict(sys.modules, stubs, clear=False):
            for sname, smod in stubs.items():
                if "." in sname:
                    parent_name, attr = sname.rsplit(".", 1)
                    parent = sys.modules.get(parent_name)
                    if parent is not None:
                        if (parent_name, attr) not in saved_attrs:
                            saved_attrs[(parent_name, attr)] = getattr(parent, attr, _missing)
                        setattr(parent, attr, smod)
            spec = importlib.util.spec_from_file_location(fq_name, REPO_ROOT / rel_path)
            mod = importlib.util.module_from_spec(spec)
            mod.__package__ = "h3_continuity"
            sys.modules[fq_name] = mod
            try:
                spec.loader.exec_module(mod)
            finally:
                sys.modules.pop(fq_name, None)
                for (parent_name, attr), prev in saved_attrs.items():
                    parent = sys.modules.get(parent_name)
                    if parent is not None:
                        if prev is _missing:
                            if hasattr(parent, attr):
                                delattr(parent, attr)
                        else:
                            setattr(parent, attr, prev)
            return mod

    def _base_stubs(self):
        import types

        stubs = {}
        for name in (
            "torch", "numpy", "folder_paths", "comfy_api", "comfy_api.latest",
            "comfy_execution", "comfy_execution.graph_utils", "safetensors",
        ):
            if name not in sys.modules:
                stubs[name] = types.ModuleType(name)
        if "torch" in stubs:
            stubs["torch"].Tensor = object
            stubs["torch"].no_grad = lambda: (lambda fn: fn)
        if "comfy_api.latest" in stubs:
            io_ns = types.SimpleNamespace(
                Custom=lambda x: x,
                ComfyNode=object,
                NodeOutput=lambda *a, **kw: (a, kw),
                Schema=lambda **kw: kw,
            )
            stubs["comfy_api.latest"].io = io_ns
            stubs["comfy_api.latest"].ui = types.SimpleNamespace()
        if "safetensors" in stubs:
            stubs["safetensors"].SafetensorError = Exception
        if "comfy_execution.graph_utils" in stubs:
            stubs["comfy_execution.graph_utils"].ExecutionBlocker = lambda x=None: x
        return stubs

    def test_track_output_discard_superseded_prunes_stale_stems_only(self):
        import types
        from unittest import mock

        stubs = self._base_stubs()
        for sub in ("media", "store", "stacks", "audio_tracks", "bridges", "color", "cut_transitions"):
            fq = f"h3_continuity.{sub}"
            if fq not in sys.modules:
                stubs[fq] = types.ModuleType(fq)
        to_mod = self._load_isolated_module("_test_track_output_cleanup", "h3_continuity/track_output.py", stubs)

        with tempfile.TemporaryDirectory() as folder:
            files = [
                "tracks@old12345.mp4",
                "tracks@cur12345.mp4",
                "demo_tracks_deadbeef_stem_mix.wav",
                "demo_tracks_deadbeef_stem_generated.flac",
                "demo_tracks_12345678_stem_mix.wav",
                "demo_tracks_aabbccdd_stem_audio1.flac",
                "demo_stem_mix.wav",
                "other.wav",
            ]
            for f in files:
                Path(folder, f).write_bytes(b"x")
            manifest = {
                "track_full": {
                    "file": "tracks@cur12345.mp4",
                    "stems": [{"file": "demo_tracks_12345678_stem_mix.wav"}],
                },
                "track_delivery": {
                    "file": "tracks@cur12345.mp4",
                    "stems": [{"file": "demo_tracks_aabbccdd_stem_audio1.flac"}],
                },
                "segments": [],
            }
            to_mod.discard_superseded(folder, manifest)
            self.assertEqual(
                sorted(os.listdir(folder)),
                [
                    "demo_stem_mix.wav",
                    "demo_tracks_12345678_stem_mix.wav",
                    "demo_tracks_aabbccdd_stem_audio1.flac",
                    "other.wav",
                    "tracks@cur12345.mp4",
                ],
            )

            # OSError during os.remove is ignored (Windows file lock safety)
            Path(folder, "demo_tracks_cafebabe_stem_mix.wav").write_bytes(b"x")
            with mock.patch("os.remove", side_effect=PermissionError("locked")):
                to_mod.discard_superseded(folder, manifest)
            self.assertTrue(Path(folder, "demo_tracks_cafebabe_stem_mix.wav").is_file())

    def test_track_output_assemble_audio_uses_shared_path_without_video_decode(self):
        import types
        from unittest import mock

        stubs = self._base_stubs()
        media_stub = types.ModuleType("h3_continuity.media")
        media_stub.resolve_delivery_spec = delivery.resolve_delivery_spec
        media_stub.mix_audio_buses = delivery.mix_audio_buses
        media_stub.entry_audio_window = lambda entry, first, count, wave, rate: (wave, rate) if wave is not None else None
        captured_items = []

        def fake_assemble_entry_audio(sound_items, *, loop_wrap=False, cut_audio=None, joins=None):
            captured_items.append((sound_items, loop_wrap, cut_audio, joins))
            return ([[0.25] * 480, [0.25] * 480], 48000)

        media_stub.assemble_entry_audio = fake_assemble_entry_audio
        media_stub._signature = mock.Mock(side_effect=AssertionError("video signature must not be probed"))

        store_stub = types.ModuleType("h3_continuity.store")
        store_stub.box_of = lambda e: (e.get("timeline") or {}).get("box")
        store_stub.played_frames = lambda e: int(e.get("played") or e.get("frames") or 0)
        store_stub.load_waveform = lambda folder, entry: [[0.25] * 480, [0.25] * 480]

        stacks_stub = types.ModuleType("h3_continuity.stacks")
        stacks_stub.has_clip_edits = lambda parsed, idx: False

        at_stub = types.ModuleType("h3_continuity.audio_tracks")
        at_stub.marked = lambda parsed, ref: []

        bridges_stub = types.ModuleType("h3_continuity.bridges")
        color_stub = types.ModuleType("h3_continuity.color")
        ct_stub = types.ModuleType("h3_continuity.cut_transitions")
        ct_stub.by_before = lambda trs: {}
        ct_stub.is_audio_active = lambda tr: False

        stubs.update({
            "h3_continuity.media": media_stub,
            "h3_continuity.store": store_stub,
            "h3_continuity.stacks": stacks_stub,
            "h3_continuity.audio_tracks": at_stub,
            "h3_continuity.bridges": bridges_stub,
            "h3_continuity.color": color_stub,
            "h3_continuity.cut_transitions": ct_stub,
        })
        to_mod = self._load_isolated_module("_test_track_output_audio", "h3_continuity/track_output.py", stubs)
        to_mod._track_frames = mock.Mock(side_effect=AssertionError("video frames must not be decoded"))

        parsed_mt = timeline.parse(json.dumps({
            "version": 1,
            "requires": [tracks.FEATURE],
            "tracks": [
                {"id": "v1", "type": "video", "name": "Video 1"},
                {"id": "v2", "type": "video", "name": "Video 2"},
            ],
            "boxes": [
                {"id": "A", "track": "v1", "start": 6, "frames": 48, "exact": True, "cut": True, "prompt": "A."},
                {"id": "B", "track": "v2", "start": 20, "frames": 24, "exact": True, "cut": True, "prompt": "B."},
            ],
            "overlap_switches": [
                {"id": "sw", "from": "A", "to": "B", "at": 30, "fade": 4, "sound": "screen"},
            ],
        }))

        with tempfile.TemporaryDirectory() as folder:
            Path(folder, "A.mp4").write_bytes(b"placeholder")
            Path(folder, "B.mp4").write_bytes(b"placeholder")
            manifest = {
                "segments": [
                    {"index": 1, "stem": "A", "frames": 48, "context_frames": 0, "audio_sample_rate": 48000,
                     "timeline": {"box": "A"}, "video": {"file": "A.mp4", "fps": 24, "frames": 48}},
                    {"index": 2, "stem": "B", "frames": 24, "context_frames": 0, "audio_sample_rate": 48000,
                     "timeline": {"box": "B"}, "video": {"file": "B.mp4", "fps": 24, "frames": 24}},
                ],
            }
            spec = delivery.resolve_delivery_spec({"export_stems": True, "stem_format": "wav"}, check_available=False)
            with mock.patch.object(timeline.layers, "weight", lambda sw, _at, frame: 1.0 if frame >= sw["at"] else 0.0, create=True):
                sound, gen, slots = to_mod.assemble_audio(folder, "demo", parsed_mt, manifest, 16, mode="full", delivery=spec)
            self.assertIsNotNone(sound)
            self.assertIsNotNone(gen)
            self.assertEqual(slots, {})
            self.assertEqual(len(captured_items), 1)
            # First row is the 6-frame leading gap (entry=None), followed by A, switch to B, return to A
            items, _, _, joins = captured_items[0]
            self.assertIsNone(items[0][0])
            self.assertEqual(items[0][2], 6)
            self.assertEqual(len(joins), len(items))
            self.assertEqual(joins[0], "new_scene")
            media_stub._signature.assert_not_called()
            to_mod._track_frames.assert_not_called()

            # Missing footage raises clear ValueError
            os.remove(Path(folder, "B.mp4"))
            with mock.patch.object(timeline.layers, "weight", lambda sw, _at, frame: 1.0 if frame >= sw["at"] else 0.0, create=True):
                with self.assertRaises(ValueError) as ctx:
                    to_mod.assemble_audio(folder, "demo", parsed_mt, manifest, 16, mode="full", delivery=spec)
            self.assertIn("B", str(ctx.exception))

    def test_nodes_prune_video_stem_files_keeps_manifest_and_standalone_stems(self):
        import types
        from unittest import mock

        stubs = self._base_stubs()
        for sub in ("atomic_io", "audio_tracks", "bridges", "latents", "media", "run_record", "store", "validation", "interrupt"):
            fq = f"h3_continuity.{sub}"
            if fq not in sys.modules:
                stubs[fq] = types.ModuleType(fq)
        if "h3_continuity.interrupt" in stubs:
            stubs["h3_continuity.interrupt"].check_interrupted = lambda: None
        nodes_mod = self._load_isolated_module("_test_nodes_stem_cleanup", "h3_continuity/nodes.py", stubs)

        with tempfile.TemporaryDirectory() as folder:
            for fname in (
                "demo_deadbeef_stem_mix.wav",
                "demo_deadbeef_stem_generated.flac",
                "demo_12345678_stem_mix.wav",
                "demo_aabbccdd_stem_audio1.flac",
                "demo_stem_mix.wav",
                "demo_tracks_deadbeef_stem_mix.wav",
                "other_deadbeef_stem_mix.wav",
            ):
                Path(folder, fname).write_bytes(b"x")
            manifest = {
                "full_video": {"file": "demo_full.mp4", "stems": [{"file": "demo_12345678_stem_mix.wav"}]},
                "delivery_video": {"file": "demo_prores_aabbccdd.mov", "stems": [{"file": "demo_aabbccdd_stem_audio1.flac"}]},
            }
            kept = nodes_mod._kept_manifest_stems(manifest)
            nodes_mod._prune_video_stem_files(folder, "demo", keep_files=kept)
            self.assertEqual(
                sorted(os.listdir(folder)),
                [
                    "demo_12345678_stem_mix.wav",
                    "demo_aabbccdd_stem_audio1.flac",
                    "demo_stem_mix.wav",
                    "demo_tracks_deadbeef_stem_mix.wav",
                    "other_deadbeef_stem_mix.wav",
                ],
            )

            # OSError ignored on locked files
            Path(folder, "demo_cafebabe_stem_mix.wav").write_bytes(b"x")
            with mock.patch("os.remove", side_effect=PermissionError("locked")):
                nodes_mod._prune_video_stem_files(folder, "demo", keep_files=kept)
            self.assertTrue(Path(folder, "demo_cafebabe_stem_mix.wav").is_file())

    def test_request_export_stems_multitrack_stacks_replacements_errors_and_pruning(self):
        import contextlib
        import copy
        import types
        from unittest import mock

        stubs = self._base_stubs()
        sub_names = (
            "atomic_io", "audio_tracks", "box_checks", "bridges", "conditioning", "cut_transitions",
            "dialogue", "disk_cache", "frame_extraction", "imported_videos", "interrupt", "latents", "media", "nodes",
            "partial_video", "patches", "reference_replacements", "refmods", "regeneration", "replacement",
            "replacement_candidates", "run_record", "shot_preview", "stacks", "stills", "store", "studio_pictures",
            "track_output", "trajectory_carry", "validation", "visual_memory", "voice_clips",
        )
        always_stub = {
            "audio_tracks", "bridges", "nodes", "replacement_candidates", "stacks", "store", "track_output",
        }
        for sub in sub_names:
            fq = f"h3_continuity.{sub}"
            if sub in always_stub or fq not in sys.modules:
                stubs[fq] = types.ModuleType(fq)
        if "h3_continuity.interrupt" in stubs:
            stubs["h3_continuity.interrupt"].check_interrupted = lambda: None
        if "h3_continuity.nodes" in stubs:
            stubs["h3_continuity.nodes"].SequenceType = "H3C_SEQUENCE"
            stubs["h3_continuity.nodes"].SegmentType = "H3C_SEGMENT"
            stubs["h3_continuity.nodes"].FULL_VIDEO_CRF = 16
        if "h3_continuity.store" in stubs:
            stubs["h3_continuity.store"].validate_name = lambda x: x
        if "h3_continuity.story_node" not in sys.modules:
            sn_stub = types.ModuleType("h3_continuity.story_node")
            sn_stub.StoryType = "H3C_STORY"
            stubs["h3_continuity.story_node"] = sn_stub
        if "h3_continuity.still_nodes" not in sys.modules:
            stn_stub = types.ModuleType("h3_continuity.still_nodes")
            stn_stub.StillRecipeType = "H3C_STILL_RECIPE"
            stubs["h3_continuity.still_nodes"] = stn_stub
        if "h3_continuity.timeline_api" not in sys.modules:
            tpkg = types.ModuleType("h3_continuity.timeline_api")
            tpkg.__path__ = [str(REPO_ROOT / "h3_continuity/timeline_api")]
            stubs["h3_continuity.timeline_api"] = tpkg
        service_stub = types.ModuleType("h3_continuity.timeline_api.service")
        service_stub.authorize_sequence = lambda *a, **kw: None
        stubs["h3_continuity.timeline_api.service"] = service_stub

        tn = self._load_isolated_module("_test_timeline_node_stems", "h3_continuity/timeline_node.py", stubs)

        sr = 48000
        wave = ([[0.2 * math.sin(2.0 * math.pi * 440.0 * i / sr) for i in range(2400)]] * 2, sr)
        lock_state = {"held": False}

        @contextlib.contextmanager
        def fake_read_lock(_folder):
            lock_state["held"] = True
            try:
                yield
            finally:
                lock_state["held"] = False

        with tempfile.TemporaryDirectory() as tmp:
            folder = os.path.join(tmp, "demo_seq")
            os.makedirs(folder, exist_ok=True)
            manifest = {"segments": [{"index": 1, "stem": "seg1", "timeline": {"box": "b1"}, "video": {"file": "s1.mp4"}}]}

            tn.continuity.sequence_read_lock = fake_read_lock
            tn.store.load_manifest = lambda _f: copy.deepcopy(manifest)
            tn.store.align = lambda _m, _ids: False
            tn.store.placed = lambda m, c: list(m["segments"][:c])
            tn.store.has_segment_latents = lambda _f, _e: False
            tn.status_test = lambda *a, **kw: (lambda i, e: True, {})
            tn.bridges.settings = lambda *a, **kw: {}
            tn.bridges.splice = lambda *a, **kw: ["b2"]
            tn.bridges.spliced = lambda *a, **kw: [{"box": "b2"}]
            tn.audio_tracks.marked = lambda *a, **kw: []
            tn.stacks._box_source_take = lambda *a, **kw: None
            tn.stacks._box_freeze = lambda *a, **kw: None
            tn.replacement_candidates.takes = lambda *a, **kw: {}

            # 1. Multi-track delegates to track_output.assemble_audio outside lock and prunes old WAV on FLAC re-export
            mt_parsed = types.SimpleNamespace(
                boxes=[types.SimpleNamespace(id="b1")],
                tracks=[{"id": "v1", "type": "video"}],
                layers={},
                replacements=[],
            )
            tn.read_request = lambda _b: (mt_parsed, folder, {}, 5)
            tn.stacks.has_clip_edits = lambda *a, **kw: False
            tn.replacement_states = lambda *a, **kw: ([], [], "")

            mt_calls = []

            def fake_assemble_audio(fld, nm, p, m, crf, mode="full", *, active_bridges=None, delivery=None, loudness_report=None):
                self.assertFalse(lock_state["held"], "track_output.assemble_audio must run outside sequence lock")
                mt_calls.append((fld, nm, mode, active_bridges, delivery["stem_format"]))
                return wave, wave, {"audio1": wave}

            tn.track_output.assemble_audio = fake_assemble_audio

            # Pre-existing video fingerprint stem must NOT be pruned by standalone export
            Path(folder, "demo_seq_a1b2c3d4_stem_mix.wav").write_bytes(b"keep-video-stem")
            Path(folder, "demo_seq_tracks_a1b2c3d4_stem_mix.wav").write_bytes(b"keep-track-stem")

            with (
                mock.patch.dict(sys.modules, {"h3_continuity.timeline_api.service": service_stub}),
                mock.patch.object(tn.rules, "is_loop_trim_active", lambda _p: False),
            ):
                res_wav = tn.request_export_stems({"name": "demo_seq", "stem_format": "wav"})
                self.assertTrue(res_wav["ok"], res_wav)
                self.assertEqual(res_wav["format"], "wav")
                self.assertEqual(len(res_wav["stems"]), 3)
                self.assertEqual(mt_calls[-1][3], {"b2"})
                self.assertTrue(Path(folder, "demo_seq_stem_mix.wav").is_file())
                self.assertTrue(Path(folder, "demo_seq_stem_generated.wav").is_file())
                self.assertTrue(Path(folder, "demo_seq_stem_audio1.wav").is_file())

                res_flac = tn.request_export_stems({"name": "demo_seq", "stem_format": "flac"})
                self.assertTrue(res_flac["ok"], res_flac)
                self.assertEqual(res_flac["format"], "flac")
                files_after = sorted(os.listdir(folder))
                self.assertIn("demo_seq_stem_mix.flac", files_after)
                self.assertIn("demo_seq_stem_generated.flac", files_after)
                self.assertIn("demo_seq_stem_audio1.flac", files_after)
                self.assertNotIn("demo_seq_stem_mix.wav", files_after)
                self.assertNotIn("demo_seq_stem_generated.wav", files_after)
                self.assertNotIn("demo_seq_stem_audio1.wav", files_after)
                # Video/track stems untouched
                self.assertIn("demo_seq_a1b2c3d4_stem_mix.wav", files_after)
                self.assertIn("demo_seq_tracks_a1b2c3d4_stem_mix.wav", files_after)

                # 2. Single-track with layers/clip edits + replaced candidates runs substitute(make=True) outside lock
                st_parsed = types.SimpleNamespace(
                    boxes=[types.SimpleNamespace(id="b1")],
                    tracks=None,
                    layers={"b1": [{"id": "l1"}]},
                    replacements=[{"box": "b1", "selected": "c1"}],
                )
                tn.read_request = lambda _b: (st_parsed, folder, {}, 5)
                replaced_entry = [{"box": "b1", "candidate": "c1"}]
                tn.replacement_states = lambda *a, **kw: ([], replaced_entry, "")
                sub_calls = []

                def fake_substitute(fld, p, m, cnt, crf=16, partial=False, make=True):
                    sub_calls.append((make, lock_state["held"]))
                    if make:
                        self.assertFalse(lock_state["held"], "stacks.substitute(make=True) must run outside lock")
                    return {**m, "segments": [{**m["segments"][0], "stack": "s1"}]}, []

                tn.stacks.substitute = fake_substitute
                ordered_args = []

                def fake_ordered_parts(joined, spliced, replaced, *, timeline=None, loop_trim=False):
                    ordered_args.append((joined["segments"][0].get("stack"), spliced, replaced))
                    return [("part", 0, 24, False)]

                tn.continuity.ordered_parts = fake_ordered_parts
                tn.continuity.audio_parts = lambda *a, **kw: None
                tn.continuity._assemble_routed_audio = lambda *a, **kw: (wave, wave, {})

                res_st = tn.request_export_stems({"name": "demo_seq", "stem_format": "wav"})
                self.assertTrue(res_st["ok"], res_st)
                self.assertEqual(sub_calls, [(False, True), (True, False)])
                self.assertEqual(ordered_args[-1][0], "s1")
                self.assertEqual(ordered_args[-1][2], replaced_entry)

                # 3. Unchecked replacement candidate returns clear validation error
                tn.replacement_states = lambda *a, **kw: (None, [], "context_frames is unknown")
                res_unchecked = tn.request_export_stems({"name": "demo_seq", "stem_format": "wav"})
                self.assertFalse(res_unchecked["ok"])
                self.assertIn("context_frames is unknown", res_unchecked["error"])

                # 4. Waiting clip stack returns clear validation error without running make=True
                tn.replacement_states = lambda *a, **kw: ([], [], "")
                make_true_called = []

                def fake_waiting_sub(fld, p, m, cnt, crf=16, partial=False, make=True):
                    if make:
                        make_true_called.append(True)
                    return m, ["Clip 1 is waiting for layer L1."]

                tn.stacks.substitute = fake_waiting_sub
                res_waiting = tn.request_export_stems({"name": "demo_seq", "stem_format": "wav"})
                self.assertFalse(res_waiting["ok"])
                self.assertIn("waiting for layer L1", res_waiting["error"])
                self.assertEqual(make_true_called, [])


class ManagedExportWorkflowTest(unittest.TestCase):
    def _build_harness(self, tmp, *, project, manifest_data, build_fn=None, full_video_states=None,
                       track_states=None, expected_export_fn=None):
        import contextlib
        import time
        import types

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

        arts, out_root, APIError = ArtifactsMultiFormatTest()._make_artifacts(tmp, owner=self)
        seq_dir = out_root / "h3_sequences" / project["sequence"]
        seq_dir.mkdir(parents=True, exist_ok=True)

        # Ensure prompt_spec stub/real module exists for service.py import
        if "h3_continuity.prompt_spec" not in sys.modules:
            _set_mod("h3_continuity.prompt_spec", types.ModuleType("h3_continuity.prompt_spec"))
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
        for mod_name, attr_name in (
            ("h3_continuity.timeline_api.records", "Records"),
            ("h3_continuity.timeline_api.profiles", "Profiles"),
            ("h3_continuity.timeline_api.jobs", "Jobs"),
        ):
            if mod_name not in sys.modules:
                m = types.ModuleType(mod_name)
                setattr(m, attr_name, object)
                _set_mod(mod_name, m)

        # Provide pure-Python store stub with authentic full_video_fingerprint (no numpy/torch required)
        import hashlib as _hashlib

        store_mod = types.ModuleType("h3_continuity.store")
        manifest_box = {"data": manifest_data}
        store_mod.sequence_dir = lambda root, name: os.path.join(root, name)
        store_mod.load_manifest = lambda folder: manifest_box["data"]
        store_mod.validate_name = lambda name: name

        def _full_video_fingerprint(folder, manifest, bridges=(), soundtrack_sources=(), *, blend_seams=True,
                                    loop_trim=False, cut_transitions=(), delivery_key=None):
            sources = []
            for entry in [*manifest.get("segments", []), *bridges]:
                if not entry.get("video"):
                    return None
                vfile = entry["video"]["file"]
                try:
                    st = os.stat(os.path.join(folder, vfile))
                except FileNotFoundError:
                    return None
                sources.append([entry, [[vfile, st.st_mtime_ns, st.st_size]]])
            if sources and soundtrack_sources:
                sources.append(["soundtrack", list(soundtrack_sources)])
            if sources and loop_trim:
                sources.append(["loop_trim", True])
            if sources and cut_transitions:
                sources.append(["cut_transitions", list(cut_transitions)])
            if sources and delivery_key:
                sources.append(["delivery", delivery_key])
            prefix = "smallest-clip-size-1" if blend_seams else "fast-draft-1"
            return _hashlib.sha1(json.dumps([prefix, sources], sort_keys=True).encode("utf-8")).hexdigest() if sources else None

        store_mod.full_video_fingerprint = _full_video_fingerprint
        _set_mod("h3_continuity.store", store_mod)

        wait_calls = []
        fv_states = full_video_states if full_video_states is not None else {}
        tr_states = track_states if track_states is not None else {}

        nodes_mod = types.ModuleType("h3_continuity.nodes")
        nodes_mod.sequences_root = lambda: str(out_root / "h3_sequences")

        @contextlib.contextmanager
        def _read_lock(_folder):
            yield

        def _wait_full_video(folder, timeout=None):
            # Mirror real nodes.wait_full_video: adding timeout to time.monotonic() raises TypeError on strings.
            if timeout is not None:
                _ = time.monotonic() + timeout
            wait_calls.append((folder, timeout))

        nodes_mod.sequence_read_lock = _read_lock
        nodes_mod.wait_full_video = _wait_full_video
        nodes_mod.full_video_state = lambda folder, kind="full": dict(
            fv_states.get(kind, {"building": False, "fingerprint": None, "error": None})
        )
        _set_mod("h3_continuity.nodes", nodes_mod)

        track_mod = types.ModuleType("h3_continuity.track_output")
        track_mod.state = lambda folder, mode, quality="master": dict(
            tr_states.get((mode, quality), {"building": False, "key": None, "error": None})
        )
        track_mod.delivery_state = lambda folder: dict(
            tr_states.get(("delivery", "any"), {"building": False, "error": None})
        )
        track_mod.fingerprint = lambda folder, parsed, manifest, mode, crf=16, quality="master", **kw: (
            f"track_fp_{mode}_{quality}_{(delivery.delivery_fingerprint_key(kw.get('delivery')) or {}).get('container', 'mp4')}"
        )
        _set_mod("h3_continuity.track_output", track_mod)

        build_requests = []
        stem_requests = []
        tn_mod = types.ModuleType("h3_continuity.timeline_node")
        tn_mod.FULL_VIDEO_CRF = 16

        def _request_video_build(req):
            build_requests.append(dict(req))
            if build_fn is not None:
                return build_fn(req, seq_dir, manifest_box)
            return {"ok": True}

        def _request_export_stems(req):
            stem_requests.append(dict(req))
            return {"ok": True, "format": req.get("stem_format", "wav"), "audio_routing": req.get("audio_routing", "mix"), "stems": []}

        tn_mod.request_video_build = _request_video_build
        tn_mod.request_export_stems = _request_export_stems
        if expected_export_fn is not None:
            tn_mod.expected_video_export = expected_export_fn
        _set_mod("h3_continuity.timeline_node", tn_mod)

        def _load_saved(name, rel_path):
            if name not in saved:
                saved[name] = sys.modules.get(name)
            mod = _load_module(name, rel_path)
            _sync_parent(name, mod)
            return mod

        service_mod = _load_saved("h3_continuity.timeline_api.service", "h3_continuity/timeline_api/service.py")

        class StubRecords:
            def get_project(self, project_id):
                return dict(project, id=project_id)

        api = object.__new__(service_mod.TimelineAPI)
        api.artifacts = arts
        api.records = StubRecords()
        return api, seq_dir, store_mod, APIError, wait_calls, build_requests, stem_requests, manifest_box

    def _base_project(self, *, fps=24, boxes=None, extra_timeline=None):
        tl = {"boxes": boxes or [{"id": "b1", "prompt": "a cat", "frames": 12, "exact": True}]}
        if extra_timeline:
            tl.update(extra_timeline)
        return {
            "id": "proj_1",
            "sequence": "demo",
            "revision": 2,
            "lease": None,
            "profile_sha256": "prof_sha",
            "profile_snapshot": {"output_fps": fps},
            "prepared": {"timeline": tl, "settings": {"width": 256, "height": 144}},
        }

    def test_export_project_video_default_mp4_and_custom_delivery_waits_with_numeric_timeout(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = self._base_project(fps=24)
            manifest = {"segments": [{"index": 1, "stem": "seg1", "frames": 12, "video": {"file": "seg1.mp4", "fps": 24}}]}

            def _on_build(req, seq_dir, mbox):
                spec = delivery.resolve_delivery_spec(req, default_crf=16, check_available=False)
                dkey = delivery.delivery_fingerprint_key(spec)
                if spec["is_default_mp4"]:
                    fname = "demo_full.mp4"
                    _encode_synthetic_video(seq_dir / fname, container_name="mp4", video_codec_key="H.264", audio_format_key="aac", num_frames=12)
                    fp = store_mod.full_video_fingerprint(str(seq_dir), mbox["data"], (), (), blend_seams=True)
                    mbox["data"]["full_video"] = {"file": fname, "sources": fp, "output_frames": 12}
                else:
                    fname = "demo_prores.mov"
                    _encode_synthetic_video(seq_dir / fname, container_name="mov", video_codec_key="ProRes 422 HQ", audio_format_key="pcm_s24le", num_frames=12)
                    fp = store_mod.full_video_fingerprint(str(seq_dir), mbox["data"], (), (), blend_seams=True, delivery_key=dkey)
                    mbox["data"]["delivery_video"] = {
                        "file": fname, "sources": fp, "output_frames": 12,
                        "delivery": {k: v for k, v in spec.items() if k != "is_default_mp4"},
                    }
                return {"ok": True}

            api, seq_dir, store_mod, _APIError, wait_calls, _reqs, _sreqs, _mbox = self._build_harness(
                tmp, project=project, manifest_data=manifest, build_fn=_on_build,
            )
            _encode_synthetic_video(seq_dir / "seg1.mp4", container_name="mp4", video_codec_key="H.264", audio_format_key="aac", num_frames=12)

            # 1. Default master MP4 export
            res_mp4 = api.export_project("proj_1", {"kind": "video", "expected_revision": 2, "quality": "master"})
            self.assertEqual(res_mp4["kind"], "video")
            self.assertEqual(res_mp4["artifact"]["extension"], ".mp4")
            self.assertEqual(res_mp4["artifact"]["frames"], 12)
            self.assertEqual(len(wait_calls), 1)
            self.assertIsInstance(wait_calls[0][1], (int, float))
            self.assertGreater(wait_calls[0][1], 0)

            # 2. Custom ProRes 422 HQ MOV export
            res_mov = api.export_project(
                "proj_1",
                {"kind": "video", "expected_revision": 2, "quality": "master", "profile": "prores_422_hq_mov"},
            )
            self.assertEqual(res_mov["artifact"]["extension"], ".mov")
            self.assertEqual(res_mov["artifact"]["video_codec"], "prores")
            self.assertEqual(res_mov["artifact"]["frames"], 12)
            self.assertEqual(len(wait_calls), 2)
            self.assertIsInstance(wait_calls[1][1], (int, float))

    def test_export_project_custom_delivery_failure_and_timeout_never_fall_back_to_default_mp4(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = self._base_project(fps=24)
            manifest = {"segments": [{"index": 1, "stem": "seg1", "frames": 12, "video": {"file": "seg1.mp4", "fps": 24}}]}
            fv_states = {}
            api, seq_dir, store_mod, APIError, _waits, _reqs, _sreqs, mbox = self._build_harness(
                tmp, project=project, manifest_data=manifest, full_video_states=fv_states,
            )
            _encode_synthetic_video(seq_dir / "seg1.mp4", container_name="mp4", video_codec_key="H.264", audio_format_key="aac", num_frames=12)
            _encode_synthetic_video(seq_dir / "demo_full.mp4", container_name="mp4", video_codec_key="H.264", audio_format_key="aac", num_frames=12)
            master_fp = store_mod.full_video_fingerprint(str(seq_dir), mbox["data"], (), (), blend_seams=True)
            mbox["data"]["full_video"] = {"file": "demo_full.mp4", "sources": master_fp, "output_frames": 12}
            mbox["data"]["draft_video"] = {"file": "demo_full.mp4", "sources": master_fp, "output_frames": 12}

            spec = delivery.resolve_delivery_spec({"profile": "prores_422_hq_mov", "quality": "master"}, default_crf=16, check_available=False)
            custom_fp = store_mod.full_video_fingerprint(
                str(seq_dir), mbox["data"], (), (), blend_seams=True, delivery_key=delivery.delivery_fingerprint_key(spec),
            )

            # 1. Background delivery build error -> 422 export_failed, no fallback to full_video
            fv_states["delivery"] = {"building": False, "fingerprint": custom_fp, "error": "ProRes encoder failed"}
            with self.assertRaises(APIError) as ctx:
                api.export_project("proj_1", {"kind": "video", "expected_revision": 2, "quality": "master", "profile": "prores_422_hq_mov"})
            self.assertEqual(ctx.exception.status, 422)
            self.assertEqual(ctx.exception.code, "export_failed")
            self.assertIn("ProRes encoder failed", getattr(ctx.exception, "message", str(ctx.exception)))

            # 2. Background delivery build still running after wait timeout -> 422 export_failed
            fv_states["delivery"] = {"building": True, "fingerprint": custom_fp, "error": None}
            with self.assertRaises(APIError) as ctx:
                api.export_project("proj_1", {"kind": "video", "expected_revision": 2, "quality": "master", "profile": "prores_422_hq_mov"})
            self.assertEqual(ctx.exception.status, 422)
            self.assertEqual(ctx.exception.code, "export_failed")
            self.assertIn("timed out", getattr(ctx.exception, "message", str(ctx.exception)))

            # 3. Stale delivery_video with mismatched fingerprint -> 422 export_failed, no fallback
            fv_states["delivery"] = {"building": False, "fingerprint": None, "error": None}
            mbox["data"]["delivery_video"] = {"file": "demo_full.mp4", "sources": "stale_fingerprint", "output_frames": 12}
            with self.assertRaises(APIError) as ctx:
                api.export_project("proj_1", {"kind": "video", "expected_revision": 2, "quality": "master", "profile": "prores_422_hq_mov"})
            self.assertEqual(ctx.exception.status, 422)
            self.assertEqual(ctx.exception.code, "export_failed")

            # 4. Multi-track custom delivery failure never falls back to track_full
            track_project = self._base_project(
                fps=24,
                boxes=[{"id": "b1", "prompt": "a cat", "frames": 12, "exact": True, "track": "t1", "start": 0}],
                extra_timeline={
                    "requires": ["timeline-tracks-1"],
                    "tracks": [{"id": "t1", "type": "video", "name": "V1"}],
                },
            )
            tr_manifest = {
                "segments": [{"index": 1, "stem": "seg1", "frames": 12, "video": {"file": "seg1.mp4", "fps": 24}}],
                "track_full": {"file": "demo_full.mp4", "sources": "track_fp_full_master_mp4", "frames": 12, "output_frames": 12},
            }
            tr_states = {("full", "delivery:track_fp_ful"): {"building": False, "key": "track_fp_full_master_mov", "error": "Track encode failed"}}
            tr_api, tr_dir, _s, tr_APIError, _w, _r, _sr, _mb = self._build_harness(
                tmp, project=track_project, manifest_data=tr_manifest, track_states=tr_states,
            )
            _encode_synthetic_video(tr_dir / "demo_full.mp4", container_name="mp4", video_codec_key="H.264", audio_format_key="aac", num_frames=12)
            with self.assertRaises(tr_APIError) as ctx:
                tr_api.export_project("proj_1", {"kind": "video", "expected_revision": 2, "quality": "master", "profile": "prores_422_hq_mov"})
            self.assertEqual(ctx.exception.status, 422)
            self.assertEqual(ctx.exception.code, "export_failed")
            self.assertIn("Track encode failed", getattr(ctx.exception, "message", str(ctx.exception)))

    def test_export_project_verifies_non_24fps_and_edited_timelines(self):
        with tempfile.TemporaryDirectory() as tmp:
            # 1. 48fps export with authoritative persisted output_frames
            project_48 = self._base_project(fps=48)
            manifest_48 = {"segments": [{"index": 1, "stem": "seg1", "frames": 12, "video": {"file": "seg1.mp4", "fps": 48}}]}
            api, seq_dir, store_mod, _APIError, _w, _r, _sr, mbox = self._build_harness(
                tmp, project=project_48, manifest_data=manifest_48,
            )
            _encode_synthetic_video(seq_dir / "seg1.mp4", container_name="mp4", video_codec_key="H.264", audio_format_key="aac", fps=48, num_frames=24)
            _encode_synthetic_video(seq_dir / "demo_full.mp4", container_name="mp4", video_codec_key="H.264", audio_format_key="aac", fps=48, num_frames=24)
            fp_48 = store_mod.full_video_fingerprint(str(seq_dir), mbox["data"], (), (), blend_seams=True)
            mbox["data"]["full_video"] = {"file": "demo_full.mp4", "sources": fp_48, "output_frames": 24}

            res = api.export_project("proj_1", {"kind": "video", "expected_revision": 2, "quality": "master"})
            self.assertEqual(res["artifact"]["frames"], 24)
            self.assertEqual(res["artifact"]["fps"], 48)

            # 2. Legacy single-track manifest (no output_frames) with 48fps + trim + insert bridge + freeze hold + loop_trim
            # Box 1: raw 39 frames, trim_in=2, trim_out=12 -> 10 visible frames
            # Insert bridge before b2: 12 frames (valid bridge length)
            # Box 2: raw 39 frames, freeze hold 8 frames -> 8 visible frames
            # Box 3: 10 frames with loop_to_start=True -> loop_trim trims 1 frame (10 -> 9)
            # Timeline units [10, 12, 8, 9] -> at 48fps = 20 + 24 + 16 + 18 = 78 output frames
            # (Raw box sum would have been 39 + 39 + 10 = 88, which previously triggered 422 media_invalid.)
            edited_project = self._base_project(
                fps=48,
                boxes=[
                    {"id": "b1", "prompt": "shot 1", "frames": 39, "exact": True, "trim_in": 2, "trim_out": 12},
                    {"id": "b2", "prompt": "shot 2", "frames": 39, "exact": True, "cut": True,
                     "freeze": {"source_take": "take_1", "source_frame": 0, "frames": 8}},
                    {"id": "b3", "prompt": "shot 3", "frames": 10, "exact": True, "cut": True, "loop_to_start": True},
                ],
                extra_timeline={
                    "bridges": [{"before": "b2", "frames": 12, "mode": "insert"}],
                },
            )
            edited_manifest = {"segments": [{"index": 1, "stem": "seg1", "frames": 39, "video": {"file": "seg1.mp4", "fps": 48}}]}
            ed_api, ed_dir, ed_store, _ed_err, _w2, _r2, _sr2, ed_mbox = self._build_harness(
                tmp, project=edited_project, manifest_data=edited_manifest,
            )
            _encode_synthetic_video(ed_dir / "seg1.mp4", container_name="mp4", video_codec_key="H.264", audio_format_key="aac", fps=48, num_frames=24)
            _encode_synthetic_video(ed_dir / "edited_full.mp4", container_name="mp4", video_codec_key="H.264", audio_format_key="aac", fps=48, num_frames=78)
            ed_fp = ed_store.full_video_fingerprint(str(ed_dir), ed_mbox["data"], (), (), blend_seams=True, loop_trim=True)
            # Legacy record intentionally omits output_frames
            ed_mbox["data"]["full_video"] = {"file": "edited_full.mp4", "sources": ed_fp}

            res_ed = ed_api.export_project("proj_1", {"kind": "video", "expected_revision": 2, "quality": "master"})
            self.assertEqual(res_ed["artifact"]["frames"], 78)
            self.assertEqual(res_ed["artifact"]["fps"], 48)

    def test_audio_clip_protection_propagates_to_mix_audio_buses(self):
        # 1. Verify export_project forwards audio_clip_protection=False for both stems and video
        with tempfile.TemporaryDirectory() as tmp:
            project = self._base_project(fps=24)
            manifest = {"segments": [{"index": 1, "stem": "seg1", "frames": 12, "video": {"file": "seg1.mp4", "fps": 24}}]}

            def _on_build(req, seq_dir, mbox):
                spec = delivery.resolve_delivery_spec(req, default_crf=16, check_available=False)
                _encode_synthetic_video(seq_dir / "unprot.mp4", container_name="mp4", video_codec_key="H.264", audio_format_key="aac", num_frames=12)
                fp = store_mod.full_video_fingerprint(
                    str(seq_dir), mbox["data"], (), (), blend_seams=True,
                    delivery_key=delivery.delivery_fingerprint_key(spec),
                )
                mbox["data"]["delivery_video"] = {"file": "unprot.mp4", "sources": fp, "output_frames": 12, "delivery": spec}
                return {"ok": True}

            api, seq_dir, store_mod, _APIError, _waits, build_reqs, stem_reqs, _mbox = self._build_harness(
                tmp, project=project, manifest_data=manifest, build_fn=_on_build,
            )
            _encode_synthetic_video(seq_dir / "seg1.mp4", container_name="mp4", video_codec_key="H.264", audio_format_key="aac", num_frames=12)

            api.export_project(
                "proj_1",
                {"kind": "stems", "expected_revision": 2, "audio_routing": "mix", "audio_clip_protection": False},
            )
            self.assertFalse(stem_reqs[-1]["audio_clip_protection"])

            res = api.export_project(
                "proj_1",
                {"kind": "video", "expected_revision": 2, "quality": "master", "audio_routing": "mix", "audio_clip_protection": False},
            )
            self.assertFalse(build_reqs[-1]["audio_clip_protection"])
            self.assertFalse(res["delivery"]["audio_clip_protection"])

        # 2. Verify mix_audio_buses honors clip_protect=False (allows peak > 1.0) vs clip_protect=True (<= 1.0)
        sr = 48000
        gen = ([[0.8] * 64, [0.8] * 64], sr)
        st = ([[0.8] * 64, [0.8] * 64], sr)
        limited, _ = delivery.mix_audio_buses(gen, st, mode="mix", clip_protect=True)
        unlimited, _ = delivery.mix_audio_buses(gen, st, mode="mix", clip_protect=False)
        self.assertLessEqual(max(abs(x) for ch in limited for x in ch), 1.0)
        self.assertGreater(max(abs(x) for ch in unlimited for x in ch), 1.5)

        # 3. Verify nodes._assemble_routed_audio and track_output.build wire clip_protect from spec
        nodes_src = (REPO_ROOT / "h3_continuity/nodes.py").read_text(encoding="utf-8")
        track_src = (REPO_ROOT / "h3_continuity/track_output.py").read_text(encoding="utf-8")
        self.assertIn('clip_protect=clip_protect', nodes_src)
        self.assertIn('spec.get("audio_clip_protection", True)', nodes_src)
        self.assertIn("clip_protect=bool(spec.get('audio_clip_protection', True))", track_src)

    def test_zero_gain_replace_and_generated_only_enforce_effective_clip_protect(self):
        sr = 48000
        hot = ([[1.6] * 64, [-1.6] * 64], sr)
        gen = ([[0.2] * 64, [0.2] * 64], sr)

        # replace with soundtrack_gain_db=0.0 must still apply tanh protection when clip_protect=True
        rep_lim, _ = delivery.mix_audio_buses(gen, hot, mode="replace", soundtrack_gain_db=0.0, clip_protect=True)
        rep_raw, _ = delivery.mix_audio_buses(gen, hot, mode="replace", soundtrack_gain_db=0.0, clip_protect=False)
        self.assertLessEqual(max(abs(x) for ch in rep_lim for x in ch), 1.0)
        self.assertGreater(max(abs(x) for ch in rep_lim for x in ch), 0.98)
        self.assertAlmostEqual(max(abs(x) for ch in rep_raw for x in ch), 1.6, places=5)

        # generated_only with generated_gain_db=0.0 must also honor clip_protect
        go_lim, _ = delivery.mix_audio_buses(hot, None, mode="generated_only", generated_gain_db=0.0, clip_protect=True)
        go_raw, _ = delivery.mix_audio_buses(hot, None, mode="generated_only", generated_gain_db=0.0, clip_protect=False)
        self.assertLessEqual(max(abs(x) for ch in go_lim for x in ch), 1.0)
        self.assertAlmostEqual(max(abs(x) for ch in go_raw for x in ch), 1.6, places=5)

        # replace fallback to generated (soundtrack=None) with generated_gain_db=0.0 must also honor clip_protect
        fb_lim, _ = delivery.mix_audio_buses(hot, None, mode="replace", generated_gain_db=0.0, clip_protect=True)
        fb_raw, _ = delivery.mix_audio_buses(hot, None, mode="replace", generated_gain_db=0.0, clip_protect=False)
        self.assertLessEqual(max(abs(x) for ch in fb_lim for x in ch), 1.0)
        self.assertAlmostEqual(max(abs(x) for ch in fb_raw for x in ch), 1.6, places=5)

    def test_lufs_normalization_hot_soundtrack_bus_skips_pre_tanh_limiting(self):
        sr = 48000
        n = int(sr * 1.2)
        # Hot stereo 1 kHz sine with peak 2.0 (exceeds 1.0 by +6 dB)
        ch = [2.0 * math.sin(2.0 * math.pi * 1000.0 * i / sr) for i in range(n)]
        hot_sine = [ch, list(ch)]

        # Reference: normalizing the un-shaped sine directly without any prior tanh distortion
        expected_norm, expected_rep = delivery.normalize_audio_loudness(hot_sine, sr, -24.0, preset="broadcast_24")

        report = {}
        out, out_sr = delivery.mix_audio_buses(
            None,
            (hot_sine, sr),
            mode="replace",
            soundtrack_gain_db=0.0,
            clip_protect=True,
            loudness_target_lufs=-24.0,
            loudness_preset="broadcast_24",
            loudness_report=report,
        )
        self.assertEqual(out_sr, sr)
        self.assertTrue(report["applied"])
        self.assertAlmostEqual(report["input_lufs"], expected_rep["input_lufs"], places=4)
        self.assertAlmostEqual(report["output_lufs"], expected_rep["output_lufs"], places=4)
        # Sample-identical to clean LUFS normalization (proving tanh did not pre-shape the peaks)
        for idx in (0, 12, 100, 1234, n // 2, n - 1):
            self.assertAlmostEqual(out[0][idx], expected_norm[0][idx], places=6)

    def test_apply_clip_mix_envelope_partial_fades_across_range_boundaries(self):
        sr = 100
        # Full 4.0s clip [0.0, 4.0] with 1.5s fade-in and 1.5s fade-out
        full = delivery.apply_clip_mix_envelope(
            [[1.0] * (4 * sr)],
            sr,
            window_start_sec=0.0,
            clip_start_sec=0.0,
            clip_end_sec=4.0,
            fade_in_sec=1.5,
            fade_out_sec=1.5,
        )
        # Marked range [1.0, 3.0] -> clip_start_sec=-1.0, clip_end_sec=3.0
        sliced = delivery.apply_clip_mix_envelope(
            [[1.0] * (2 * sr)],
            sr,
            window_start_sec=0.0,
            clip_start_sec=-1.0,
            clip_end_sec=3.0,
            fade_in_sec=1.5,
            fade_out_sec=1.5,
        )
        for i in range(2 * sr):
            self.assertAlmostEqual(sliced[0][i], full[0][sr + i], places=6)


class LoudnessNormalizationTest(unittest.TestCase):
    def _stereo_sine(self, amplitude, *, freq=1000.0, sr=48000, duration_sec=1.2):
        n = int(round(sr * duration_sec))
        ch = [amplitude * math.sin(2.0 * math.pi * freq * i / sr) for i in range(n)]
        return [ch, list(ch)]

    def test_probe_capabilities_and_resolve_loudness_presets(self):
        caps = delivery.probe_capabilities()
        preset_ids = [p["id"] for p in caps["loudness_presets"]]
        self.assertEqual(preset_ids, ["off", "streaming_14", "podcast_16", "broadcast_24"])

        default_spec = delivery.resolve_delivery_spec({"quality": "master"}, check_available=False)
        self.assertTrue(default_spec["is_default_mp4"])
        self.assertEqual(default_spec["loudness_preset"], "off")
        self.assertIsNone(default_spec["loudness_target_lufs"])
        self.assertIsNone(delivery.delivery_fingerprint_key(default_spec))

        for preset, expected_lufs in (("streaming_14", -14.0), ("podcast_16", -16.0), ("broadcast_24", -24.0)):
            spec = delivery.resolve_delivery_spec({"loudness_preset": preset}, check_available=False)
            self.assertFalse(spec["is_default_mp4"])
            self.assertEqual(spec["loudness_preset"], preset)
            self.assertEqual(spec["loudness_target_lufs"], expected_lufs)
            fp_key = delivery.delivery_fingerprint_key(spec)
            self.assertEqual(fp_key["loudness_preset"], preset)
            self.assertEqual(fp_key["loudness_target_lufs"], expected_lufs)

        custom = delivery.resolve_delivery_spec({"loudness_target_lufs": -18.5}, check_available=False)
        self.assertEqual(custom["loudness_preset"], "custom")
        self.assertEqual(custom["loudness_target_lufs"], -18.5)

        with self.assertRaises(ValueError):
            delivery.resolve_delivery_spec({"loudness_preset": "unknown_preset"}, check_available=False)
        with self.assertRaises(ValueError):
            delivery.resolve_delivery_spec({"loudness_target_lufs": -2.0}, check_available=False)

    def test_lufs_normalization_hits_targets_within_1lu_and_stays_in_bounds(self):
        sr = 48000
        # Quiet stereo 1 kHz sine (~ -27 LUFS input)
        wave = self._stereo_sine(0.05, freq=1000.0, sr=sr, duration_sec=1.2)
        for preset, target in (("streaming_14", -14.0), ("podcast_16", -16.0), ("broadcast_24", -24.0)):
            report = {}
            out, out_sr = delivery.mix_audio_buses(
                (wave, sr),
                None,
                mode="generated_only",
                loudness_target_lufs=target,
                loudness_preset=preset,
                loudness_report=report,
            )
            self.assertEqual(out_sr, sr)
            self.assertTrue(report["applied"])
            self.assertEqual(report["preset"], preset)
            self.assertEqual(report["target_lufs"], target)
            measured = delivery.measure_integrated_lufs(out, sr)
            self.assertIsNotNone(measured)
            self.assertLessEqual(abs(measured - target), 1.0, f"{preset}: measured {measured} vs target {target}")
            self.assertLessEqual(abs(report["output_lufs"] - target), 1.0)
            peak = max(abs(s) for ch in out for s in ch)
            self.assertLessEqual(peak, 1.0)

    def test_lufs_normalization_numpy_path_and_true_peak_ceiling(self):
        np = delivery._get_numpy()
        if np is None:
            self.skipTest("numpy not installed")
        sr = 48000
        n = int(sr * 1.2)
        t = np.arange(n, dtype=np.float32) / float(sr)
        # Mix a quiet body with a sharp high-crest transient to exercise -1.0 dBTP limiting
        sig = (0.04 * np.sin(2.0 * np.pi * 1000.0 * t)).astype(np.float32)
        sig[10000:10020] = 0.85
        arr = np.stack([sig, sig], axis=0)
        report = {}
        out, _ = delivery.mix_audio_buses(
            (arr, sr),
            None,
            mode="generated_only",
            loudness_target_lufs=-14.0,
            loudness_preset="streaming_14",
            loudness_report=report,
        )
        self.assertIsInstance(out, np.ndarray)
        self.assertTrue(report["applied"])
        self.assertLessEqual(float(np.max(np.abs(out))), 1.0)
        self.assertLessEqual(float(np.max(np.abs(out))), delivery.LOUDNESS_TRUE_PEAK_CEILING + 1e-4)
        self.assertLessEqual(abs(report["output_lufs"] - (-14.0)), 1.0)

    def test_lufs_normalization_skips_silent_audio_with_zero_boost(self):
        sr = 48000
        silent = [[0.0] * sr, [0.0] * sr]
        report = {}
        out, _ = delivery.mix_audio_buses(
            (silent, sr),
            None,
            mode="generated_only",
            loudness_target_lufs=-14.0,
            loudness_preset="streaming_14",
            loudness_report=report,
        )
        self.assertFalse(report["applied"])
        self.assertEqual(report["gain_db"], 0.0)
        self.assertEqual(report.get("skipped_reason"), "below_gate")
        self.assertEqual(max(abs(s) for ch in out for s in ch), 0.0)

        # Near-silent noise floor below -70 LUFS also receives zero boost
        tiny = [[1e-5] * sr, [1e-5] * sr]
        report2 = {}
        out2, _ = delivery.mix_audio_buses(
            (tiny, sr),
            None,
            mode="generated_only",
            loudness_target_lufs=-14.0,
            loudness_preset="streaming_14",
            loudness_report=report2,
        )
        self.assertFalse(report2["applied"])
        self.assertEqual(report2["gain_db"], 0.0)
        self.assertAlmostEqual(max(abs(s) for ch in out2 for s in ch), 1e-5, places=8)

    def test_bs1770_997hz_calibration_and_sample_rates(self):
        # ITU-R BS.1770-4 calibration: 997 Hz 0 dBFS sine -> 0.00 LUFS stereo, -3.01 LUFS mono at 48 kHz.
        sr = 48000
        stereo = self._stereo_sine(1.0, freq=997.0, sr=sr, duration_sec=1.5)
        mono = [stereo[0]]
        stereo_lufs = delivery.measure_integrated_lufs(stereo, sr)
        mono_lufs = delivery.measure_integrated_lufs(mono, sr)
        self.assertIsNotNone(stereo_lufs)
        self.assertIsNotNone(mono_lufs)
        self.assertAlmostEqual(stereo_lufs, 0.0, delta=0.05)
        self.assertAlmostEqual(mono_lufs, -3.0103, delta=0.05)

        # Verify multi-rate consistency (44.1 kHz, 24 kHz, 16 kHz)
        for rate in (44100, 24000, 16000):
            s_wave = self._stereo_sine(0.5, freq=997.0, sr=rate, duration_sec=1.2)
            lufs = delivery.measure_integrated_lufs(s_wave, rate)
            self.assertIsNotNone(lufs, f"rate={rate}")
            # -6.02 dBFS stereo 997 Hz sine -> ~ -6.02 LUFS
            self.assertAlmostEqual(lufs, -6.0206, delta=0.15, msg=f"rate={rate}")

    def test_short_clip_below_400ms_and_mono_normalization(self):
        sr = 48000
        # 200 ms mono clip (< 400 ms BS.1770 block)
        n = int(sr * 0.2)
        mono = [[0.08 * math.sin(2.0 * math.pi * 997.0 * i / sr) for i in range(n)]]
        lufs = delivery.measure_integrated_lufs(mono, sr)
        self.assertIsNotNone(lufs)
        norm, report = delivery.normalize_audio_loudness(mono, sr, -16.0, preset="podcast_16")
        self.assertTrue(report["applied"])
        self.assertEqual(len(norm), 1)
        self.assertEqual(len(norm[0]), n)
        self.assertAlmostEqual(report["output_lufs"], -16.0, delta=0.5)

    def test_intersample_true_peak_4x_detection_and_limiting(self):
        sr = 48000
        n = int(sr * 1.0)
        # fs/4 (12 kHz) sine shifted by pi/4: sample peak is 0.7071 * amp (-3.01 dB below true peak!)
        amp = 1.25  # sample peak ~0.884 (-1.07 dBFS), true peak 1.25 (+1.94 dBTP)
        ch = [amp * math.sin(2.0 * math.pi * (sr / 4.0) * i / sr + math.pi / 4.0) for i in range(n)]
        wave = [ch, list(ch)]
        sp = delivery._waveform_peak_linear(wave)
        tp = delivery.measure_true_peak_linear(wave, sr)
        self.assertLess(sp, 0.90)
        self.assertGreater(tp, 1.15, "4x oversampled true peak must detect inter-sample overshoot")

        # Quiet 997 Hz body with a short fs/4 pi/4 inter-sample burst whose sample peak is < -1 dBFS
        # but whose 4x true peak exceeds -1 dBTP once gained toward -14 LUFS.
        body = [0.08 * math.sin(2.0 * math.pi * 997.0 * i / sr) for i in range(n)]
        for i in range(4000, 5000):
            body[i] = 0.70 * math.sin(2.0 * math.pi * (sr / 4.0) * i / sr + math.pi / 4.0)
        burst_wave = [body, list(body)]
        norm, report = delivery.normalize_audio_loudness(burst_wave, sr, -14.0, preset="streaming_14")
        self.assertTrue(report["applied"])
        self.assertTrue(report["peak_limited"])
        tp_after = delivery.measure_true_peak_linear(norm, sr)
        self.assertLessEqual(tp_after, delivery.LOUDNESS_TRUE_PEAK_CEILING + 1e-3)
        self.assertLessEqual(report["true_peak_dbtp"], delivery.LOUDNESS_TRUE_PEAK_DBTP + 0.05)

    def test_gain_only_fast_path_skips_redundant_remeasurement(self):
        from unittest import mock

        sr = 48000
        wave = self._stereo_sine(0.05, freq=997.0, sr=sr, duration_sec=1.0)
        orig_measure = delivery.measure_integrated_lufs
        calls = 0

        def counting_measure(w, rate):
            nonlocal calls
            calls += 1
            return orig_measure(w, rate)

        with mock.patch.object(delivery, "measure_integrated_lufs", side_effect=counting_measure):
            norm, report = delivery.normalize_audio_loudness(wave, sr, -24.0, preset="broadcast_24")
        self.assertEqual(calls, 1, "Gain-only path strictly below true-peak ceiling should measure LUFS only once")
        self.assertFalse(report["peak_limited"])
        self.assertAlmostEqual(report["output_lufs"], -24.0, delta=0.05)
        self.assertAlmostEqual(orig_measure(norm, sr), -24.0, delta=0.05)

    def test_no_double_soft_clipping_in_generated_only_and_replace_modes(self):
        sr = 48000
        # Hot input with positive bus gain that would soft-clip if clip_protect ran before LUFS normalization
        wave = self._stereo_sine(0.8, freq=997.0, sr=sr, duration_sec=1.0)
        for mode in ("generated_only", "replace"):
            report = {}
            out, _ = delivery.mix_audio_buses(
                (wave, sr) if mode == "generated_only" else None,
                (wave, sr) if mode == "replace" else None,
                mode=mode,
                generated_gain_db=6.0 if mode == "generated_only" else 0.0,
                soundtrack_gain_db=6.0 if mode == "replace" else 0.0,
                clip_protect=True,
                loudness_target_lufs=-24.0,
                loudness_preset="broadcast_24",
                loudness_report=report,
            )
            self.assertTrue(report["applied"])
            self.assertFalse(report["peak_limited"])
            # Output should be pure sine at -24 LUFS (no prior tanh distortion), so peak ~ 0.089
            self.assertAlmostEqual(report["output_lufs"], -24.0, delta=0.05)
            self.assertLess(delivery._waveform_peak_linear(out), 0.15)

    def test_mix_audio_buses_below_gate_lufs_fallback_applies_clip_protection(self):
        sr = 48000
        # 2.0s smooth Hann-windowed subsonic pulse peaking at 2.0: K-weighting high-pass rejects subsonic energy
        # below the -70 LUFS gate (measure_integrated_lufs -> None), while raw sample peaks exceed 1.0.
        n = 2 * sr
        hann_hot = [2.0 * 0.5 * (1.0 - math.cos(2.0 * math.pi * i / n)) for i in range(n)]
        hot_subsonic = [hann_hot, list(hann_hot)]
        rep_prot = {}
        out_prot, out_sr = delivery.mix_audio_buses(
            None,
            (hot_subsonic, sr),
            mode="replace",
            soundtrack_gain_db=0.0,
            clip_protect=True,
            loudness_target_lufs=-14.0,
            loudness_preset="web_14",
            loudness_report=rep_prot,
        )
        self.assertEqual(out_sr, sr)
        self.assertFalse(rep_prot["applied"])
        self.assertEqual(rep_prot["skipped_reason"], "below_gate")
        self.assertTrue(rep_prot["peak_limited"])
        self.assertLessEqual(delivery._waveform_peak_linear(out_prot), 1.0)
        self.assertIsNotNone(rep_prot["peak_dbfs"])
        self.assertLessEqual(rep_prot["peak_dbfs"], 0.0)

        # clip_protect=False preserves > 1.0 peaks untouched when LUFS skips
        rep_raw = {}
        out_raw, _ = delivery.mix_audio_buses(
            None,
            (hot_subsonic, sr),
            mode="replace",
            soundtrack_gain_db=0.0,
            clip_protect=False,
            loudness_target_lufs=-14.0,
            loudness_preset="web_14",
            loudness_report=rep_raw,
        )
        self.assertFalse(rep_raw["applied"])
        self.assertFalse(rep_raw["peak_limited"])
        self.assertGreater(delivery._waveform_peak_linear(out_raw), 1.9)

        # Quiet below-gate signal stays un-limited (peak_limited=False)
        hann_quiet = [0.001 * 0.5 * (1.0 - math.cos(2.0 * math.pi * i / n)) for i in range(n)]
        quiet_subsonic = [hann_quiet, list(hann_quiet)]
        rep_quiet = {}
        delivery.mix_audio_buses(
            None,
            (quiet_subsonic, sr),
            mode="replace",
            clip_protect=True,
            loudness_target_lufs=-14.0,
            loudness_report=rep_quiet,
        )
        self.assertFalse(rep_quiet["applied"])
        self.assertFalse(rep_quiet["peak_limited"])

    def test_3d_batch_waveform_squeeze_in_to_channel_lists_and_lufs(self):
        sr = 48000
        stereo = self._stereo_sine(0.1, freq=997.0, sr=sr, duration_sec=0.5)
        batch_list = [stereo]  # [1, 2, S]
        chs, _ = delivery._to_channel_lists(batch_list)
        self.assertEqual(len(chs), 2)
        self.assertEqual(len(chs[0]), len(stereo[0]))
        lufs_2d = delivery.measure_integrated_lufs(stereo, sr)
        lufs_3d = delivery.measure_integrated_lufs(batch_list, sr)
        self.assertAlmostEqual(lufs_2d, lufs_3d, places=4)

        np = delivery._get_numpy()
        if np is not None:
            arr_3d = np.asarray(batch_list, dtype=np.float32)
            chs_np, _ = delivery._to_channel_lists(arr_3d)
            self.assertEqual(len(chs_np), 2)
            norm, rep = delivery.normalize_audio_loudness(arr_3d, sr, -16.0, preset="podcast_16")
            self.assertEqual(norm.ndim, 2)
            self.assertAlmostEqual(rep["output_lufs"], -16.0, delta=0.1)

        try:
            import torch
        except ImportError:
            return
        t_2d = torch.tensor(stereo, dtype=torch.float32)
        t_3d = t_2d.unsqueeze(0)  # [1, 2, S]
        chs_t, was_t = delivery._to_channel_lists(t_3d)
        self.assertTrue(was_t)
        self.assertEqual(len(chs_t), 2)
        norm_t, rep_t = delivery.normalize_audio_loudness(t_3d, sr, -16.0, preset="podcast_16")
        self.assertTrue(isinstance(norm_t, torch.Tensor))
        self.assertEqual(norm_t.ndim, 2)
        self.assertAlmostEqual(rep_t["output_lufs"], -16.0, delta=0.1)

        # mode="mix" must also squeeze 3D [1, C, S] tensors
        mixed_t, _ = delivery.mix_audio_buses((t_3d, sr), (t_3d, sr), mode="mix")
        self.assertTrue(isinstance(mixed_t, torch.Tensor))
        self.assertEqual(mixed_t.ndim, 2)
        self.assertEqual(mixed_t.shape[0], 2)

    def test_true_peak_limiter_zero_latency_onset_alignment_and_short_clip_preservation(self):
        # Verify :latency=1 eliminates the +5 ms alimiter delay across sample rates
        # and preserves sub-5 ms hot clips instead of zeroing them.
        for sr in (16000, 24000, 44100, 48000, 96000):
            n = int(sr * 0.5)
            onset = int(sr * 0.1)
            ch = [0.0] * n
            for i in range(onset, min(n, onset + int(sr * 0.05))):
                ch[i] = 1.4 * math.sin(2.0 * math.pi * 1000.0 * (i - onset) / sr)
            wave = [ch, list(ch)]
            limited, tp_after = delivery._apply_true_peak_limiter(wave, sr, delivery.LOUDNESS_TRUE_PEAK_CEILING)
            self.assertEqual(len(limited[0]), n)
            self.assertLessEqual(tp_after, delivery.LOUDNESS_TRUE_PEAK_CEILING + 1e-3)
            # Find first sample exceeding 0.05 amplitude; onset shift must be <= 2 samples
            first_idx = next((idx for idx, s in enumerate(limited[0]) if abs(s) > 0.05), None)
            self.assertIsNotNone(first_idx, f"sr={sr}: limited waveform unexpectedly silent")
            self.assertLessEqual(abs(first_idx - onset), 2, f"sr={sr}: onset shifted from {onset} to {first_idx}")

        # Sub-5 ms hot clip (3 ms at 48 kHz = 144 samples) must be preserved, not zeroed
        sr = 48000
        short_n = int(sr * 0.003)
        short_ch = [1.5 * math.sin(2.0 * math.pi * 1000.0 * i / sr) for i in range(short_n)]
        short_wave = [short_ch, list(short_ch)]
        short_lim, short_tp = delivery._apply_true_peak_limiter(short_wave, sr, delivery.LOUDNESS_TRUE_PEAK_CEILING)
        self.assertEqual(len(short_lim[0]), short_n)
        self.assertGreater(delivery._waveform_peak_linear(short_lim), 0.3, "Sub-5 ms hot clip must not be zeroed")
        self.assertLessEqual(short_tp, delivery.LOUDNESS_TRUE_PEAK_CEILING + 1e-3)

    def test_3d_batch_mix_audio_buses_numpy_mode_mix(self):
        np = delivery._get_numpy()
        if np is None:
            self.skipTest("numpy not installed")
        sr = 48000
        stereo = self._stereo_sine(0.1, freq=997.0, sr=sr, duration_sec=0.2)
        arr_3d = np.asarray([stereo], dtype=np.float32)  # [1, 2, S]
        mixed, out_sr = delivery.mix_audio_buses((arr_3d, sr), (arr_3d, sr), mode="mix")
        self.assertEqual(out_sr, sr)
        self.assertIsInstance(mixed, np.ndarray)
        self.assertEqual(mixed.ndim, 2)
        self.assertEqual(mixed.shape[0], 2)


class NonTrackVideoDeliveryTest(unittest.TestCase):
    """Regression tests invoking real timeline_node.expected_video_export and request_video_build."""

    def _load_real_timeline_node(self):
        import types
        from unittest import mock

        stubs = {}
        for name in (
            "torch", "numpy", "folder_paths", "comfy_api", "comfy_api.latest",
            "comfy_execution", "comfy_execution.graph_utils", "safetensors",
        ):
            if name not in sys.modules:
                stubs[name] = types.ModuleType(name)
        if "torch" in stubs:
            stubs["torch"].Tensor = object
            stubs["torch"].no_grad = lambda: (lambda fn: fn)
        if "comfy_api.latest" in stubs:
            stubs["comfy_api.latest"].io = types.SimpleNamespace(
                Custom=lambda x: x,
                ComfyNode=object,
                NodeOutput=lambda *a, **kw: (a, kw),
                Schema=lambda **kw: kw,
            )
        if "comfy_execution.graph_utils" in stubs:
            stubs["comfy_execution.graph_utils"].ExecutionBlocker = type("ExecutionBlocker", (), {})

        pkg = types.ModuleType("h3_continuity")
        pkg.__path__ = [str(REPO_ROOT / "h3_continuity")]
        stubs["h3_continuity"] = pkg

        sub_names = (
            "atomic_io", "audio_tracks", "box_checks", "bridges", "conditioning", "cut_transitions",
            "dialogue", "disk_cache", "frame_extraction", "imported_videos", "interrupt", "latents",
            "layers", "media", "nodes", "partial_video", "patches", "reference_replacements", "refmods",
            "regeneration", "replacement", "replacement_candidates", "run_record", "shot_preview",
            "stacks", "stills", "store", "studio_pictures", "timeline", "timing", "track_output",
            "tracks", "validation", "visual_memory", "voice_clips",
        )
        for sub in sub_names:
            fq = f"h3_continuity.{sub}"
            sub_mod = types.ModuleType(fq)
            stubs[fq] = sub_mod
            setattr(pkg, sub, sub_mod)

        stubs["h3_continuity.delivery"] = delivery
        pkg.delivery = delivery

        stubs["h3_continuity.timeline"].IMAGE_SLOTS = list(timeline.IMAGE_SLOTS)
        stubs["h3_continuity.timeline"].MAX_REF_AUDIOS = timeline.MAX_REF_AUDIOS
        stubs["h3_continuity.timing"].FPS = timing.FPS
        stubs["h3_continuity.interrupt"].check_interrupted = lambda: None
        stubs["h3_continuity.nodes"].SequenceType = "H3C_SEQUENCE"
        stubs["h3_continuity.nodes"].SegmentType = "H3C_SEGMENT"
        stubs["h3_continuity.nodes"].FULL_VIDEO_CRF = 16
        stubs["h3_continuity.nodes"].BUILDING = "building"
        stubs["h3_continuity.store"].validate_name = lambda x: x
        stubs["h3_continuity.media"].delivery_fingerprint_key = delivery.delivery_fingerprint_key
        stubs["h3_continuity.cut_transitions"].fingerprint_payload = lambda ct: ct or None

        sn_stub = types.ModuleType("h3_continuity.story_node")
        sn_stub.StoryType = "H3C_STORY"
        stubs["h3_continuity.story_node"] = sn_stub
        pkg.story_node = sn_stub

        stn_stub = types.ModuleType("h3_continuity.still_nodes")
        stn_stub.StillRecipeType = "H3C_STILL_RECIPE"
        stubs["h3_continuity.still_nodes"] = stn_stub
        pkg.still_nodes = stn_stub

        tpkg = types.ModuleType("h3_continuity.timeline_api")
        tpkg.__path__ = [str(REPO_ROOT / "h3_continuity/timeline_api")]
        stubs["h3_continuity.timeline_api"] = tpkg
        pkg.timeline_api = tpkg
        service_stub = types.ModuleType("h3_continuity.timeline_api.service")
        service_stub.authorize_sequence = lambda *a, **kw: None
        stubs["h3_continuity.timeline_api.service"] = service_stub
        tpkg.service = service_stub

        fq_name = "h3_continuity._test_real_timeline_node_delivery"
        with mock.patch.dict(sys.modules, stubs, clear=False):
            spec = importlib.util.spec_from_file_location(fq_name, REPO_ROOT / "h3_continuity/timeline_node.py")
            mod = importlib.util.module_from_spec(spec)
            mod.__package__ = "h3_continuity"
            sys.modules[fq_name] = mod
            try:
                spec.loader.exec_module(mod)
            finally:
                sys.modules.pop(fq_name, None)
        return mod, stubs

    def _wire_non_track_deps(self, tn, folder, manifest, parsed):
        import contextlib
        import copy

        @contextlib.contextmanager
        def fake_lock(_folder):
            yield

        tn.read_request = lambda body: (parsed, folder, {"width": 256, "height": 144}, 0)
        tn.continuity.sequence_lock = fake_lock
        tn.continuity.sequence_read_lock = fake_lock
        tn.continuity._begin_video_build_request = lambda _folder: _folder
        tn.continuity._end_video_build_request = lambda _key: None
        tn.store.load_manifest = lambda _f: copy.deepcopy(manifest)
        tn.store.align = lambda _m, _ids: False
        tn.store.placed = lambda m, c: list(m["segments"][:c])
        tn.store.has_segment_latents = lambda _f, _e: False
        tn.status_test = lambda *a, **kw: (lambda i, e: True, {})
        tn.bridges.settings = lambda *a, **kw: {}
        tn.bridges.splice = lambda *a, **kw: []
        tn.bridges.spliced = lambda *a, **kw: []
        tn.audio_tracks.marked = lambda *a, **kw: []
        tn.audio_tracks.soundtrack_sources = lambda _st: ()
        tn.stacks.has_clip_edits = lambda *a, **kw: False
        tn.stacks._box_source_take = lambda *a, **kw: None
        tn.stacks._box_freeze = lambda *a, **kw: None
        tn.replacement_candidates.takes = lambda *a, **kw: {}
        tn.replacement_states = lambda *a, **kw: ([], [], "")
        tn.rules.is_imported = lambda *a, **kw: False
        tn.rules.render_order = lambda p: list(range(len(p.boxes)))
        tn.rules.is_loop_trim_active = lambda _p: False
        tn.rules.has_disabled_clips = lambda _p: False
        tn.rules.clip_disabled = lambda _p, _i: False

    def test_expected_video_export_non_track_default_and_custom_delivery(self):
        import types
        from unittest import mock

        tn, stubs = self._load_real_timeline_node()
        parsed = types.SimpleNamespace(
            boxes=[types.SimpleNamespace(id="b1")],
            tracks=None,
            layers=None,
            replacements=None,
            cut_transitions=None,
            video_slices=None,
        )
        manifest = {"segments": [{"index": 1, "stem": "seg1", "timeline": {"box": "b1"}, "video": {"file": "s1.mp4"}}]}

        with tempfile.TemporaryDirectory() as tmp:
            folder = os.path.join(tmp, "demo_seq")
            os.makedirs(folder, exist_ok=True)
            self._wire_non_track_deps(tn, folder, manifest, parsed)

            fp_calls = []

            def fake_full_video_fp(_folder, _joined, _extras, _sources, **kw):
                fp_calls.append(dict(kw))
                return f"fp_blend={kw.get('blend_seams')}_dkey={json.dumps(kw.get('delivery_key'), sort_keys=True)}"

            tn.store.full_video_fingerprint = fake_full_video_fp

            with mock.patch.dict(sys.modules, stubs, clear=False):
                default_spec = delivery.resolve_delivery_spec({"quality": "master"}, default_crf=16, check_available=False)
                self.assertTrue(default_spec["is_default_mp4"])
                self.assertIsNone(delivery.delivery_fingerprint_key(default_spec))

                is_track, targets_master = tn.expected_video_export({"name": "demo_seq", "quality": "master"}, manifest, default_spec)
                self.assertFalse(is_track)
                self.assertEqual(len(targets_master), 1)
                self.assertEqual(targets_master[0][0], "full_video")

                is_track_draft, targets_draft = tn.expected_video_export({"name": "demo_seq", "quality": "draft"}, manifest, default_spec)
                self.assertFalse(is_track_draft)
                self.assertEqual([k for k, _ in targets_draft], ["full_video", "draft_video"])

                custom_spec = delivery.resolve_delivery_spec(
                    {"profile": "prores_422_hq_mov", "quality": "master"}, default_crf=16, check_available=False
                )
                expected_dkey = delivery.delivery_fingerprint_key(custom_spec)
                self.assertIsInstance(expected_dkey, dict)

                is_track_custom, targets_custom = tn.expected_video_export({"name": "demo_seq", "quality": "master"}, manifest, custom_spec)
                self.assertFalse(is_track_custom)
                self.assertEqual(len(targets_custom), 1)
                self.assertEqual(targets_custom[0][0], "delivery_video")
                self.assertEqual(fp_calls[-1]["delivery_key"], expected_dkey)
                self.assertTrue(fp_calls[-1]["blend_seams"])

    def test_request_video_build_non_track_default_and_custom_delivery(self):
        import types
        from unittest import mock

        tn, stubs = self._load_real_timeline_node()
        parsed = types.SimpleNamespace(
            boxes=[types.SimpleNamespace(id="b1")],
            tracks=None,
            layers=None,
            replacements=None,
            cut_transitions=None,
            video_slices=None,
        )
        manifest = {"segments": [{"index": 1, "stem": "seg1", "timeline": {"box": "b1"}, "video": {"file": "s1.mp4"}}]}

        with tempfile.TemporaryDirectory() as tmp:
            folder = os.path.join(tmp, "demo_seq")
            os.makedirs(folder, exist_ok=True)
            self._wire_non_track_deps(tn, folder, manifest, parsed)

            current_calls = []
            rebuild_calls = []

            def fake_current_full_video(_folder, _joined, _extras, _sources, **kw):
                current_calls.append(dict(kw))
                return None

            def fake_rebuild_full_video(_folder, _name, _joined, _crf, _spliced, _soundtrack, **kw):
                rebuild_calls.append(dict(kw))
                return tn.continuity.BUILDING

            tn.store.current_full_video = fake_current_full_video
            tn.continuity.rebuild_full_video = fake_rebuild_full_video
            tn.continuity.full_video_state = lambda _folder, _kind: {"building": True, "error": None}
            tn._status = lambda *a, **kw: {"ok": True}
            tn._finish_status_timed_text = lambda status, _parsed, _context: status

            with mock.patch.dict(sys.modules, stubs, clear=False):
                # 1. Default MP4 master build (is_default_mp4=True, delivery_fingerprint_key -> None)
                res_default = tn.request_video_build({"name": "demo_seq", "quality": "master"})
                self.assertTrue(res_default.get("ok"), res_default)
                self.assertEqual(current_calls[-1]["key"], "full_video")
                self.assertNotIn("delivery_key", current_calls[-1])
                self.assertTrue(rebuild_calls[-1]["delivery"]["is_default_mp4"])

                # 2. Custom delivery profile build (is_default_mp4=False, delivery_fingerprint_key -> dict)
                res_custom = tn.request_video_build(
                    {"name": "demo_seq", "quality": "master", "profile": "prores_422_hq_mov"}
                )
                self.assertTrue(res_custom.get("ok"), res_custom)
                expected_spec = delivery.resolve_delivery_spec(
                    {"quality": "master", "profile": "prores_422_hq_mov"}, default_crf=16, check_available=False
                )
                self.assertEqual(current_calls[-1]["key"], "delivery_video")
                self.assertEqual(current_calls[-1]["delivery_key"], delivery.delivery_fingerprint_key(expected_spec))
                self.assertFalse(rebuild_calls[-1]["delivery"]["is_default_mp4"])
                self.assertEqual(rebuild_calls[-1]["delivery"]["profile"], "prores_422_hq_mov")


if __name__ == "__main__":
    unittest.main()
