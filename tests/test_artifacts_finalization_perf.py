"""Regression, concurrency, lock-scope, and single-pass verification tests for Artifacts finalization."""

import copy
import hashlib
import importlib.util
import json
import os
import shutil
import sys
import tempfile
import threading
import time
import types
import unittest
from pathlib import Path
from unittest import mock

_REPO_ROOT = str(Path(__file__).resolve().parent.parent)
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

if os.environ.get("COMFY_ROOT"):
    from tests.continuity_support import enable_comfy_cpu

    enable_comfy_cpu()
else:
    def _stub_if_missing(name, **attrs):
        if name not in sys.modules and importlib.util.find_spec(name.split(".")[0]) is None:
            mod = types.ModuleType(name)
            mod.__path__ = []
            for key, value in attrs.items():
                setattr(mod, key, value)
            sys.modules[name] = mod
            return mod
        return sys.modules.get(name)

    _stub_if_missing(
        "torch",
        nn=_stub_if_missing("torch.nn", functional=_stub_if_missing("torch.nn.functional")),
        Tensor=object,
        tensor=lambda *a, **k: None,
        float32=float,
    )
    _stub_if_missing(
        "safetensors",
        safe_open=None,
        SafetensorError=Exception,
        torch=_stub_if_missing("safetensors.torch", load_file=None, save_file=None),
    )
    _stub_if_missing(
        "folder_paths",
        get_output_directory=lambda: "/tmp",
        get_input_directory=lambda: "/tmp",
        get_user_directory=lambda: "/tmp",
    )
    _io_ns = types.SimpleNamespace(
        Custom=lambda name: name,
        ComfyNode=object,
        Schema=object,
        String=object,
        Int=object,
        Float=object,
        Boolean=object,
        Image=object,
        Audio=object,
        Latent=object,
        Model=object,
        Conditioning=object,
        Combo=object,
        DynamicCombo=object,
        Autogrow=object,
        MultiType=object,
        Hidden=types.SimpleNamespace(unique_id="u", prompt="p", extra_pnginfo="e", dynprompt="d"),
        NodeOutput=object,
    )
    _vt = _stub_if_missing(
        "comfy_api.latest._input_impl.video_types",
        set_video_color_properties=None,
        video_stream_color_space=None,
    )
    _ii = _stub_if_missing("comfy_api.latest._input_impl", video_types=_vt)
    _stub_if_missing(
        "comfy_api",
        latest=_stub_if_missing("comfy_api.latest", io=_io_ns, ui=types.SimpleNamespace(), _input_impl=_ii),
    )
    _stub_if_missing("comfy_extras", nodes_audio=_stub_if_missing("comfy_extras.nodes_audio", load=lambda *a, **k: None))
    _stub_if_missing(
        "comfy_execution",
        graph_utils=_stub_if_missing("comfy_execution.graph_utils", ExecutionBlocker=object),
    )
    _stub_if_missing(
        "comfy",
        model_management=_stub_if_missing("comfy.model_management"),
        utils=_stub_if_missing("comfy.utils"),
        nested_tensor=_stub_if_missing("comfy.nested_tensor"),
    )
    _stub_if_missing("aiohttp", web=_stub_if_missing("aiohttp.web"))
    _stub_if_missing("server")
    _stub_if_missing("numpy", array=lambda *a, **k: None, float32=float, ndarray=object)
    _stub_if_missing(
        "jsonschema",
        Draft202012Validator=type("Draft202012Validator", (), {"__init__": lambda self, *a, **k: None}),
    )
    _stub_if_missing("yaml", safe_load=lambda *a, **k: {})

import av  # noqa: E402

from h3_continuity import audio_tracks, nodes, store, timeline_node  # noqa: E402
from h3_continuity.timeline_api import artifacts, assets, contracts, planning  # noqa: E402


def _write_mp4(path, *, frames=24, fps=24, width=32, height=32, audio_rate=32000, audio_channels="stereo",
               audio_duration_scale=1.0):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with av.open(str(path), "w") as out:
        vs = out.add_stream("libx264", rate=fps)
        vs.width = width
        vs.height = height
        vs.pix_fmt = "yuv420p"
        aus = None
        if audio_rate is not None:
            aus = out.add_stream("aac", rate=audio_rate)
        for i in range(frames):
            vf = av.VideoFrame(width, height, "yuv420p")
            vf.pts = i
            for pkt in vs.encode(vf):
                out.mux(pkt)
        if aus is not None:
            target_samples = int(round((frames / fps) * audio_rate * audio_duration_scale))
            chunk = 1024
            emitted = 0
            zero_plane = bytes(chunk * 4)
            while emitted < target_samples:
                af = av.AudioFrame(format="fltp", layout=audio_channels, samples=chunk)
                for plane in af.planes:
                    plane.update(zero_plane)
                af.sample_rate = audio_rate
                af.pts = emitted
                for pkt in aus.encode(af):
                    out.mux(pkt)
                emitted += chunk
        for pkt in vs.encode():
            out.mux(pkt)
        if aus is not None:
            for pkt in aus.encode():
                out.mux(pkt)
    return path


class _MemRecords:
    def __init__(self, root):
        self.root = Path(root).resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.blobs = {}

    def get_blob_record(self, kind, key):
        try:
            return copy.deepcopy(self.blobs[(kind, key)])
        except KeyError:
            raise contracts.APIError("not_found", f"Missing {kind}:{key}", status=404) from None

    def put_blob_record(self, kind, record):
        self.blobs[(kind, record["id"])] = copy.deepcopy(record)

    def put_immutable_blob_record(self, kind, record):
        self.blobs[(kind, record["id"])] = copy.deepcopy(record)


def _is_sequence_rw_locked(folder):
    rw = nodes.sequence_lock(folder)
    with rw._cond:
        return rw._writer is not None or bool(rw._readers)


def _can_acquire_global_lock_from_other_thread():
    acquired = []

    def worker():
        ok = nodes.SEQUENCE_LOCK.acquire(blocking=False)
        if ok:
            nodes.SEQUENCE_LOCK.release()
        acquired.append(ok)

    t = threading.Thread(target=worker)
    t.start()
    t.join(timeout=2.0)
    return bool(acquired and acquired[0])


class ArtifactsFinalizationPerfTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="h3c-art-perf-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.out_root = self.tmp / "output"
        self.seq_root = self.out_root / "h3_sequences"
        self.seq_root.mkdir(parents=True, exist_ok=True)
        self.records = _MemRecords(self.tmp / "records")
        self.arts = artifacts.Artifacts(self.records, self.out_root)
        patcher = mock.patch.object(nodes, "sequences_root", return_value=str(self.seq_root))
        patcher.start()
        self.addCleanup(patcher.stop)

    def _setup_sequence(self, seq_name="seq_a", box_ids=("a", "b", "c"), bridge_boxes=("b",),
                        frames=24, fps=24, audio_rate=32000, extra_timeline=None):
        folder = self.seq_root / seq_name
        folder.mkdir(parents=True, exist_ok=True)
        rel_subfolder = f"h3_sequences/{seq_name}"

        manifest_segments = []
        manifest_bridges = []
        status_boxes = []
        status_bridges = []
        plan_units = []
        timeline_boxes = []
        timeline_bridges = []

        for idx, box_id in enumerate(box_ids, start=1):
            stem = f"seg_{idx:04d}"
            mp4_name = f"{stem}.mp4"
            _write_mp4(folder / mp4_name, frames=frames, fps=fps, width=32, height=32, audio_rate=audio_rate)
            (folder / f"{stem}.safetensors").write_bytes(b"latent")
            (folder / f"{stem}_last.png").write_bytes(b"png")
            seg_entry = {
                "index": idx,
                "stem": stem,
                "frames": frames,
                "audio_sample_rate": audio_rate,
                "video": {"file": mp4_name, "frames": frames, "fps": fps},
                "timeline": {"box": box_id},
            }
            manifest_segments.append(seg_entry)
            status_boxes.append({
                "id": box_id,
                "status": "done",
                "video": {
                    "file": {"type": "output", "subfolder": rel_subfolder, "filename": mp4_name},
                    "frames": frames,
                    "fps": fps,
                },
            })
            timeline_boxes.append({
                "id": box_id, "frames": frames, "prompt": f"box {box_id}", "seed": idx,
                "cut": idx == 1 or box_id in bridge_boxes,
                "first": "", "last": "", "previews": [], "memory": "off", "memories": [], "dialogue": "cues",
            })
            plan_units.append({
                "id": f"box:{box_id}",
                "kind": "box",
                "box_id": box_id,
                "frames": frames,
                "delta_frames": frames,
                "input_sha256": f"in_box_{box_id}",
            })

        bridge_frames = 12
        for b_idx, box_id in enumerate(bridge_boxes, start=1):
            stem = f"bridge_{b_idx:04d}"
            mp4_name = f"{stem}.mp4"
            _write_mp4(folder / mp4_name, frames=bridge_frames, fps=fps, width=32, height=32, audio_rate=audio_rate)
            (folder / f"{stem}.safetensors").write_bytes(b"latent")
            (folder / f"{stem}_last.png").write_bytes(b"png")
            br_entry = {
                "box": box_id,
                "stem": stem,
                "frames": bridge_frames,
                "audio_sample_rate": audio_rate,
                "video": {"file": mp4_name, "frames": bridge_frames, "fps": fps},
            }
            manifest_bridges.append(br_entry)
            status_bridges.append({
                "box": box_id,
                "status": "done",
                "video": {
                    "file": {"type": "output", "subfolder": rel_subfolder, "filename": mp4_name},
                    "frames": bridge_frames,
                    "fps": fps,
                },
            })
            timeline_bridges.append({"before": box_id, "mode": "insert", "frames": bridge_frames})
            plan_units.append({
                "id": f"bridge:{box_id}",
                "kind": "bridge",
                "box_id": box_id,
                "frames": bridge_frames,
                "delta_frames": bridge_frames,
                "input_sha256": f"in_bridge_{box_id}",
            })

        manifest = {
            "version": 1,
            "name": seq_name,
            "segments": manifest_segments,
            "bridges": manifest_bridges,
            "takes": [],
        }
        store.write_manifest(str(folder), manifest)

        total_frames = frames * len(box_ids) + bridge_frames * len(bridge_boxes)
        full_name = f"{seq_name}_full.mp4"
        _write_mp4(folder / full_name, frames=total_frames, fps=fps, width=32, height=32, audio_rate=audio_rate)

        tl_doc = {"version": 1, "prompt": "", "boxes": timeline_boxes}
        if timeline_bridges:
            tl_doc["bridges"] = timeline_bridges
        if extra_timeline:
            tl_doc.update(extra_timeline)

        project = {
            "id": f"proj_{seq_name}",
            "revision": 1,
            "sequence": seq_name,
            "profile_sha256": "p" * 64,
            "profile_snapshot": {"output_fps": fps},
            "assets": [],
            "prepared": {
                "timeline": tl_doc,
                "settings": {"width": 32, "height": 32, "context_frames": 5, "carry_audio": True},
            },
        }
        job = {
            "id": f"job_{seq_name}",
            "created": "2026-12-26T12:00:00Z",
            "revision": 1,
            "profile_sha256": "p" * 64,
            "owner_token": "tok",
            "selection": {"kind": "all"},
            "plan": {"units": plan_units, "total_frames": total_frames},
        }
        base_status = {
            "ok": True,
            "boxes": status_boxes,
            "bridges": status_bridges,
            "full_video": None,
        }
        full_descriptor = {"type": "output", "subfolder": rel_subfolder, "filename": full_name}

        with mock.patch.object(timeline_node, "request_status", return_value=base_status):
            ns = planning.native_status(self.arts._body(project))

        for unit in plan_units:
            self.records.put_blob_record("unit", {
                "id": f"{project['id']}:{unit['id']}",
                "verified": True,
                "input_sha256": unit["input_sha256"],
                "native_sha256": ns["unit_evidence"][unit["id"]],
                "artifact_id": f"art_{unit['id']}",
                "job_id": job["id"],
            })

        return folder, project, job, base_status, full_descriptor

    def test_sequence_lock_remains_exported(self):
        self.assertTrue(hasattr(nodes, "SEQUENCE_LOCK"))
        with nodes.SEQUENCE_LOCK:
            pass

    def test_other_sequence_or_global_lock_does_not_block_finalize_or_verify_unit(self):
        folder_a, project_a, job_a, status_a, full_desc_a = self._setup_sequence("seq_a", box_ids=("a", "b"), bridge_boxes=())
        folder_b = self.seq_root / "seq_b"
        folder_b.mkdir(parents=True, exist_ok=True)

        class _Native:
            def status(self, proj, **kwargs):
                with nodes.sequence_lock(folder_a):
                    return {"ok": True, "full_video": full_desc_a}

        for lock_label, lock_factory in (
            ("global SEQUENCE_LOCK", lambda: nodes.SEQUENCE_LOCK),
            ("other sequence write lock", lambda: nodes.sequence_lock(folder_b)),
        ):
            with self.subTest(blocker=lock_label):
                held = threading.Event()
                release = threading.Event()

                def hold_blocker():
                    with lock_factory():
                        held.set()
                        release.wait(timeout=5.0)

                blocker_thread = threading.Thread(target=hold_blocker)
                blocker_thread.start()
                self.assertTrue(held.wait(timeout=2.0))
                try:
                    errors = []

                    def run_work():
                        try:
                            with mock.patch.object(timeline_node, "request_status", return_value=status_a):
                                attempt = {
                                    "state": "succeeded",
                                    "evidence": {"state": "succeeded"},
                                    "unit_id": "box:a",
                                    "unit": job_a["plan"]["units"][0],
                                }
                                art = self.arts.verify_unit(project_a, job_a, attempt)
                                self.assertEqual(art["kind"], "box")
                                finalized = self.arts.finalize(project_a, job_a, _Native())
                                self.assertEqual(len(finalized), 3)
                        except BaseException as exc:
                            errors.append(exc)

                    worker = threading.Thread(target=run_work)
                    worker.start()
                    worker.join(timeout=5.0)
                    self.assertFalse(worker.is_alive(), f"Blocked while another thread held {lock_label}")
                    self.assertEqual(errors, [])
                finally:
                    release.set()
                    blocker_thread.join(timeout=2.0)

    def test_snapshot_inspect_and_materialize_run_without_holding_locks(self):
        folder, project, job, status_a, full_desc = self._setup_sequence("seq_scope", box_ids=("a", "b"), bridge_boxes=())
        observations = []

        real_snapshot = self.arts.snapshot
        real_inspect = self.arts._inspect

        def wrapped_snapshot(*args, **kwargs):
            observations.append((
                "snapshot",
                _is_sequence_rw_locked(folder),
                not _can_acquire_global_lock_from_other_thread(),
            ))
            return real_snapshot(*args, **kwargs)

        def wrapped_inspect(*args, **kwargs):
            observations.append((
                "inspect",
                _is_sequence_rw_locked(folder),
                not _can_acquire_global_lock_from_other_thread(),
            ))
            return real_inspect(*args, **kwargs)

        class _Native:
            def status(self, proj, **kwargs):
                observations.append((
                    "before_materialize",
                    _is_sequence_rw_locked(folder),
                    not _can_acquire_global_lock_from_other_thread(),
                ))
                # Acquiring exclusive sequence_lock(folder) must succeed without read-to-write upgrade deadlock.
                with nodes.sequence_lock(folder):
                    return {"ok": True, "full_video": full_desc}

        with mock.patch.object(timeline_node, "request_status", return_value=status_a), \
             mock.patch.object(self.arts, "snapshot", side_effect=wrapped_snapshot), \
             mock.patch.object(self.arts, "_inspect", side_effect=wrapped_inspect):
            attempt = {
                "state": "succeeded",
                "evidence": {"state": "succeeded"},
                "unit_id": "box:a",
                "unit": job["plan"]["units"][0],
            }
            self.arts.verify_unit(project, job, attempt)
            self.arts.finalize(project, job, _Native())

        self.assertTrue(any(stage == "snapshot" for stage, _, _ in observations))
        self.assertTrue(any(stage == "inspect" for stage, _, _ in observations))
        self.assertTrue(any(stage == "before_materialize" for stage, _, _ in observations))
        for stage, seq_locked, global_locked in observations:
            self.assertFalse(seq_locked, f"sequence RW lock was held during {stage}")
            self.assertFalse(global_locked, f"SEQUENCE_LOCK was held during {stage}")

    def test_finalize_loads_manifest_once_for_multi_unit_sequence(self):
        folder, project, job, status_a, full_desc = self._setup_sequence(
            "seq_multi",
            box_ids=("a", "b", "c", "d", "e"),
            bridge_boxes=("b", "d"),
        )
        with mock.patch.object(timeline_node, "request_status", return_value=status_a):
            precomputed_ns = planning.native_status(self.arts._body(project))

        class _Native:
            def status(self, proj, **kwargs):
                return {"ok": True, "full_video": full_desc}

        real_load = store.load_manifest
        with mock.patch.object(artifacts, "native_status", return_value=precomputed_ns), \
             mock.patch.object(store, "load_manifest", wraps=real_load) as load_spy:
            result = self.arts.finalize(project, job, _Native())

        self.assertEqual(len(result), 8)  # 5 boxes + 2 bridges + 1 full_video
        self.assertEqual(load_spy.call_count, 1)

    def test_finalize_reuses_manifest_for_replaced_soundtrack_fallback(self):
        folder, project, job, status_a, full_desc = self._setup_sequence(
            "seq_soundtrack",
            box_ids=("a", "b"),
            bridge_boxes=(),
            extra_timeline={
                "audio_clips": [{
                    "slot": "audio4",
                    "file": {"filename": "orig.wav", "subfolder": "", "type": "input"},
                    "start": 0.0,
                    "source_start": 0.0,
                    "duration": 1.0,
                    "in_full_video": True,
                }],
                "reference_replacements": {"audio4": {"source": "audio1"}},
            },
        )
        manifest = store.load_manifest(str(folder))
        manifest["reference_audio"] = {"audio4": {"replacement": {"source": "audio1"}, "file": "/tmp/replaced.wav"}}
        store.write_manifest(str(folder), manifest)

        with mock.patch.object(timeline_node, "request_status", return_value=status_a):
            precomputed_ns = planning.native_status(self.arts._body(project))
        for unit in job["plan"]["units"]:
            self.records.put_blob_record("unit", {
                "id": f"{project['id']}:{unit['id']}",
                "verified": True,
                "input_sha256": unit["input_sha256"],
                "native_sha256": precomputed_ns["unit_evidence"][unit["id"]],
                "artifact_id": f"art_{unit['id']}",
                "job_id": job["id"],
            })

        class _Native:
            def status(self, proj, **kwargs):
                return {"ok": True, "full_video": full_desc}

        real_load = store.load_manifest
        with mock.patch.object(artifacts, "native_status", return_value=precomputed_ns), \
             mock.patch.object(store, "load_manifest", wraps=real_load) as load_spy, \
             mock.patch.object(audio_tracks, "marked", return_value=[{"file": "/tmp/replaced.wav"}]), \
             mock.patch.object(audio_tracks, "metadata", return_value={"sample_rate": 32000}):
            result = self.arts.finalize(project, job, _Native())

        self.assertEqual(len(result), 3)
        self.assertEqual(load_spy.call_count, 1)

    def test_snapshot_detects_mutation_between_metadata_and_copy_and_during_copy(self):
        folder, project, job, status_a, full_desc = self._setup_sequence("seq_mutate", box_ids=("a",), bridge_boxes=())
        source_mp4 = folder / "seg_0001.mp4"

        # Case 1: Source MP4 modified between read-lock metadata collection and snapshot start.
        real_snapshot = self.arts.snapshot

        def mutate_before_snapshot(*args, **kwargs):
            with source_mp4.open("ab") as handle:
                handle.write(b"tampered")
            return real_snapshot(*args, **kwargs)

        with mock.patch.object(timeline_node, "request_status", return_value=status_a), \
             mock.patch.object(self.arts, "snapshot", side_effect=mutate_before_snapshot):
            with self.assertRaises(contracts.APIError) as ctx:
                self.arts.finalize(project, job, mock.Mock())
            self.assertEqual(ctx.exception.status, 409)
            self.assertEqual(ctx.exception.code, "artifact_changed")

        # Case 2: Source MP4 modified during copy (after initial stat, before post-fsync verify).
        _write_mp4(source_mp4, frames=24, fps=24, width=32, height=32, audio_rate=32000)
        descriptor = {"type": "output", "subfolder": "h3_sequences/seq_mutate", "filename": "seg_0001.mp4",
                      "unit_id": "box:a", "audio_sample_rate": 32000}
        real_fsync = os.fsync

        def mutate_on_fsync(fd):
            real_fsync(fd)
            with source_mp4.open("ab") as handle:
                handle.write(b"changed-mid-copy")

        with mock.patch.object(os, "fsync", side_effect=mutate_on_fsync):
            with self.assertRaises(contracts.APIError) as ctx:
                self.arts.snapshot(project, job, descriptor, expected_frames=24, kind="box")
            self.assertEqual(ctx.exception.status, 409)
            self.assertEqual(ctx.exception.code, "artifact_changed")

    def test_snapshot_single_pass_hash_and_single_open_inspect(self):
        folder, project, job, _, _ = self._setup_sequence("seq_single_pass", box_ids=("a",), bridge_boxes=())
        source_mp4 = folder / "seg_0001.mp4"
        expected_sha = hashlib.sha256(source_mp4.read_bytes()).hexdigest()
        descriptor = {"type": "output", "subfolder": "h3_sequences/seq_single_pass", "filename": "seg_0001.mp4",
                      "unit_id": "box:a", "audio_sample_rate": 32000}

        real_file_hash = artifacts.file_hash
        real_av_open = av.open
        with mock.patch.object(artifacts, "file_hash", wraps=real_file_hash) as hash_spy, \
             mock.patch.object(av, "open", wraps=real_av_open) as open_spy:
            record = self.arts.snapshot(project, job, descriptor, expected_frames=24, kind="box")

        self.assertEqual(record["sha256"], expected_sha)
        self.assertEqual(record["frames"], 24)
        self.assertEqual(record["fps"], 24)
        self.assertEqual(record["width"], 32)
        self.assertEqual(record["height"], 32)
        self.assertEqual(record["audio"]["sample_rate"], 32000)
        self.assertEqual(record["audio"]["channels"], 2)
        self.assertGreater(record["audio"]["samples"], 0)
        # Single post-fsync re-hash of source (streaming copy hashes inline without calling file_hash).
        self.assertEqual(hash_spy.call_count, 1)
        # Single av.open call per MP4 (demuxes video + audio in one pass).
        self.assertEqual(open_spy.call_count, 1)

    def test_inspect_video_only_and_validation_errors(self):
        project = {
            "profile_snapshot": {"output_fps": 24},
            "prepared": {"settings": {"width": 32, "height": 32}},
        }
        video_only = _write_mp4(self.tmp / "video_only.mp4", frames=24, fps=24, width=32, height=32, audio_rate=None)
        with mock.patch.object(av, "open", wraps=av.open) as open_spy:
            meta = self.arts._inspect(video_only, project, {}, expected_frames=24)
        self.assertEqual(open_spy.call_count, 1)
        self.assertEqual(meta["frames"], 24)
        self.assertIsNone(meta["audio"])

        # Expected audio rate on video-only file -> 422 media_invalid
        with self.assertRaises(contracts.APIError) as ctx:
            self.arts._inspect(video_only, project, {"audio_sample_rate": 32000}, expected_frames=24)
        self.assertEqual((ctx.exception.status, ctx.exception.code), (422, "media_invalid"))

        # Wrong frame count -> 422 media_invalid
        with self.assertRaises(contracts.APIError) as ctx:
            self.arts._inspect(video_only, project, {}, expected_frames=25)
        self.assertEqual((ctx.exception.status, ctx.exception.code), (422, "media_invalid"))

        # Wrong geometry -> 422 media_invalid
        wrong_geom = _write_mp4(self.tmp / "wrong_geom.mp4", frames=24, fps=24, width=48, height=32, audio_rate=None)
        with self.assertRaises(contracts.APIError) as ctx:
            self.arts._inspect(wrong_geom, project, {}, expected_frames=24)
        self.assertEqual((ctx.exception.status, ctx.exception.code), (422, "media_invalid"))

        # Wrong sample rate -> 422 media_invalid
        av_mp4 = _write_mp4(self.tmp / "av_44k.mp4", frames=24, fps=24, width=32, height=32, audio_rate=44100)
        with self.assertRaises(contracts.APIError) as ctx:
            self.arts._inspect(av_mp4, project, {"audio_sample_rate": 32000}, expected_frames=24)
        self.assertEqual((ctx.exception.status, ctx.exception.code), (422, "media_invalid"))

        # Audio/video duration mismatch -> 422 media_invalid
        bad_dur = _write_mp4(self.tmp / "bad_dur.mp4", frames=24, fps=24, width=32, height=32,
                             audio_rate=32000, audio_duration_scale=0.5)
        with self.assertRaises(contracts.APIError) as ctx:
            self.arts._inspect(bad_dur, project, {"audio_sample_rate": 32000}, expected_frames=24)
        self.assertEqual((ctx.exception.status, ctx.exception.code), (422, "media_invalid"))

    def test_existing_unit_test_mock_patterns_remain_compatible(self):
        # Pattern from test_regeneration.py: object.__new__(Artifacts), no 'sequence' key, lambda *_: ...
        svc = object.__new__(artifacts.Artifacts)
        unit = dict(id="box:a", kind="box", frames=24, input_sha256="inputs")
        svc.records = types.SimpleNamespace(get_blob_record=lambda *_: dict(
            verified=True, input_sha256="inputs", native_sha256="media"))
        svc._body = lambda *_: {}
        svc._unit = lambda *_: {"filename": "new.mp4"}
        svc.snapshot = lambda *_, **__: {"id": "new-clip"}
        native = mock.Mock()
        with mock.patch.object(artifacts, "native_status", return_value={"unit_evidence": {"box:a": "media"}}):
            out = svc.finalize({"id": "p"}, {"plan": {"units": [unit]},
                                             "selection": {"rebuild_continuity": {"box": "a"}}}, native)
        self.assertEqual(out, [{"id": "new-clip"}])
        native.status.assert_not_called()

        # Pattern from test_join_bridges_schema.py: mocked _unit returning {"file": "u.mp4"} and strict fake_snapshot signature.
        captured = []

        def strict_fake_snapshot(project_arg, job_arg, descriptor, *, expected_frames, kind):
            captured.append((kind, expected_frames))
            return {"id": f"a_{len(captured)}", "kind": kind}

        project = {
            "id": "p2", "revision": 1, "sequence": "seq_compat", "profile_sha256": "0" * 64, "assets": [],
            "prepared": {"timeline": {"version": 1, "prompt": "", "boxes": [
                {"id": "a", "frames": 24, "prompt": "p", "seed": 1, "cut": True,
                 "first": "", "last": "", "previews": [], "memory": "off", "memories": [], "dialogue": "cues"}
            ]}, "settings": {"width": 32, "height": 32, "context_frames": 5}},
        }
        self.records.put_blob_record("unit", {"id": "p2:box:a", "verified": True, "input_sha256": "in_a", "native_sha256": "ev_a"})
        job = {"id": "j2", "revision": 1, "profile_sha256": "0" * 64, "owner_token": "tok",
               "selection": {"kind": "all"}, "plan": {"units": [{"id": "box:a", "kind": "box", "box_id": "a", "frames": 24, "input_sha256": "in_a"}], "total_frames": 24}}
        native_facade = types.SimpleNamespace(status=lambda *a, **k: {"ok": True, "full_video": {"file": "full.mp4"}})
        with mock.patch.object(artifacts, "native_status", return_value={"unit_evidence": {"box:a": "ev_a"}}), \
             mock.patch.object(self.arts, "_unit", return_value={"file": "u.mp4"}), \
             mock.patch.object(self.arts, "snapshot", side_effect=strict_fake_snapshot):
            self.arts.finalize(project, job, native_facade)
        self.assertEqual(captured, [("box", 24), ("full_video", 24)])


if __name__ == "__main__":
    unittest.main()
