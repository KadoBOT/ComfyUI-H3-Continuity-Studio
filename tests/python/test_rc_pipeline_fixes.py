"""Regression tests for RC pipeline fixes:
1. H3C_Timeline.execute() skips split right-halves (source_take) and freeze clips on normal render (render_box=None).
2. Disjoint locking (nodes.sequence_lock(folder)) in flatten.py + atomic mkstemp temp filenames in stacks.py and media.py.
3. partial_video.start_build / timeline_node.request_video_build commits cleanly on edited & layered video_slices projects.
4. routes.py offloads blocking calls onto _FAST_EXECUTOR, removes dead _STORY_DELETING, and forwards client_id to library_service.update_meta.
5. protection.py active patch/layer source_take fallback & nodes.py save_patch lock release + stale draft cache invalidation.
"""

import asyncio
import inspect
import json
import os
import shutil
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest import mock

import av
import torch

from tests.continuity_support import enable_comfy_cpu

enable_comfy_cpu()

import comfy.nested_tensor  # noqa: E402
from h3_continuity import (  # noqa: E402
    conditioning,
    flatten,
    library_service,
    media,
    nodes,
    partial_video,
    project_store,
    protection,
    routes,
    stacks,
    store,
    story_backend,
    story_check,
    story_keys,
    story_writer,
    timeline as rules,
    timeline_node,
    timing,
    track_output,
)

from .helpers import box, document, parse  # noqa: E402
from .test_partial_video import coded  # noqa: E402
from .test_patch_render_and_carry import FakeAudioVAE, FakeVideoVAE, _av_latent, _make_latents, _write_segment  # noqa: E402

RATE = 8000
SIZE = 64


class _FakeRequest:
    def __init__(self, body=None, *, query=None, match_info=None):
        self._body = body
        self.query = dict(query or {})
        self.match_info = dict(match_info or {})

    async def json(self):
        if isinstance(self._body, Exception):
            raise self._body
        return self._body


class _FakeClip:
    def encode_from_tokens_scheduled(self, tokens):
        return [[torch.zeros(1, 4, 8), {}]]

    def tokenize(self, text):
        return text


class TimelineSkipVirtualClipsTest(unittest.TestCase):
    """Fix 1: Normal render (render_box=None) must NOT overwrite split right-halves or freeze clips."""

    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="h3c-rc-skip-")
        self.folder = os.path.join(self.root, "seq")
        os.makedirs(self.folder, exist_ok=True)
        self.addCleanup(lambda: (nodes.wait_full_video(self.folder, 30), shutil.rmtree(self.root, ignore_errors=True)))

    def _seed_base_a(self):
        entry_a = _write_segment(
            self.folder,
            "seg_0001",
            coded(39, 0, SIZE),
            0.1,
            created="2026-12-03T10:00:00",
            index=1,
            box_id="a",
            context_frames=0,
        )
        manifest = {"version": 1, "name": "seq", "segments": [entry_a], "takes": []}
        store.write_manifest(self.folder, manifest)
        return entry_a

    def test_normal_render_skips_split_right_half_and_renders_next_unrendered_box(self):
        entry_a = self._seed_base_a()
        doc = document(
            [
                {**box("a", 39, cut=True), "trim_out": 22},
                {**box("b_right", 39, cut=True), "trim_in": 22, "source_take": entry_a["created"], "source_box": "a"},
                box("c", 22, cut=True),
            ]
        )

        def fake_encode(plan_box, *a, **k):
            v, au = _make_latents(plan_box.generated)
            return [[torch.zeros(1, 2, 4), {}]], _av_latent(v, au)

        with (
            mock.patch.object(nodes, "sequences_root", lambda: self.root),
            mock.patch("h3_continuity.timeline_api.service.authorize_sequence", lambda *a, **k: None),
            mock.patch.object(conditioning, "encode", side_effect=fake_encode),
        ):
            out = timeline_node.H3C_Timeline.execute(
                clip=_FakeClip(),
                vae=FakeVideoVAE(),
                audio_vae=FakeAudioVAE(),
                name="seq",
                width=SIZE,
                height=SIZE,
                context_frames="22",
                carry_audio=True,
                timeline=json.dumps(doc),
            )
        segment = out.args[3]
        self.assertEqual(segment.timeline["box"], "c")
        self.assertEqual(segment.sequence.index, 3)

    def test_normal_render_skips_freeze_clip_and_finishes(self):
        entry_a = self._seed_base_a()
        doc = document(
            [
                box("a", 39, cut=True),
                {
                    **box("f", 22, cut=True),
                    "freeze": {"source_box": "a", "source_take": entry_a["created"], "source_frame": 10},
                },
            ]
        )

        finish_calls = []

        def fake_finish(name, folder, parsed, manifest, is_done, known):
            finish_calls.append(name)
            return "FINISHED"

        with (
            mock.patch.object(nodes, "sequences_root", lambda: self.root),
            mock.patch("h3_continuity.timeline_api.service.authorize_sequence", lambda *a, **k: None),
            mock.patch.object(timeline_node.H3C_Timeline, "finish", side_effect=fake_finish),
        ):
            res = timeline_node.H3C_Timeline.execute(
                clip=_FakeClip(),
                vae=FakeVideoVAE(),
                audio_vae=FakeAudioVAE(),
                name="seq",
                width=SIZE,
                height=SIZE,
                context_frames="22",
                carry_audio=True,
                timeline=json.dumps(doc),
            )
        self.assertEqual(res, "FINISHED")
        self.assertEqual(finish_calls, ["seq"])

    def test_explicit_render_box_still_targets_split_right_half(self):
        entry_a = self._seed_base_a()
        doc = document(
            [
                {**box("a", 39, cut=True), "trim_out": 22},
                {**box("b_right", 39, cut=True), "trim_in": 22, "source_take": entry_a["created"], "source_box": "a"},
                box("c", 22, cut=True),
            ],
            render_box=2,
        )

        def fake_encode(plan_box, *a, **k):
            v, au = _make_latents(plan_box.generated)
            return [[torch.zeros(1, 2, 4), {}]], _av_latent(v, au)

        with (
            mock.patch.object(nodes, "sequences_root", lambda: self.root),
            mock.patch("h3_continuity.timeline_api.service.authorize_sequence", lambda *a, **k: None),
            mock.patch.object(conditioning, "encode", side_effect=fake_encode),
        ):
            out = timeline_node.H3C_Timeline.execute(
                clip=_FakeClip(),
                vae=FakeVideoVAE(),
                audio_vae=FakeAudioVAE(),
                name="seq",
                width=SIZE,
                height=SIZE,
                context_frames="22",
                carry_audio=True,
                timeline=json.dumps(doc),
            )
        segment = out.args[3]
        self.assertEqual(segment.timeline["box"], "b_right")
        self.assertEqual(segment.sequence.index, 2)


class LockingAndAtomicTempFilesTest(unittest.TestCase):
    """Fix 2: Per-sequence locking in flatten.py & track_output.py, plus unique mkstemp temp filenames in stacks.py and media.py."""

    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="h3c-rc-lock-")
        self.folder = os.path.join(self.root, "seq")
        os.makedirs(self.folder, exist_ok=True)
        self.addCleanup(lambda: (nodes.wait_full_video(self.folder, 30), shutil.rmtree(self.root, ignore_errors=True)))

    def test_flatten_and_track_output_do_not_use_global_sequence_lock(self):
        self.assertNotIn("SEQUENCE_LOCK", inspect.getsource(flatten))
        self.assertNotIn("SEQUENCE_LOCK", inspect.getsource(track_output))

    def test_flatten_request_uses_per_sequence_lock_not_global_lock(self):
        entry_a = _write_segment(
            self.folder,
            "seg_0001",
            coded(39, 0, SIZE),
            0.1,
            created="2026-12-03T10:00:00",
            index=1,
            box_id="a",
            context_frames=0,
        )
        manifest = {
            "version": 1,
            "name": "seq",
            "segments": [entry_a],
            "takes": [],
            "full_video": {"file": "seq_full.mp4", "sources": "old"},
            "draft_video": {"file": "seq_draft.mp4", "sources": "old"},
            "preview_video": {"file": "seq_preview.mp4", "sources": "old"},
            "partial_video": {"file": "seq_partial.mp4", "sources": "old"},
        }
        store.write_manifest(self.folder, manifest)
        doc = document([{**box("a", 39, cut=True), "trim_out": 22}])

        # Hold legacy global SEQUENCE_LOCK on another thread; flatten.request must NOT deadlock.
        held = threading.Event()
        release = threading.Event()

        def hold_global():
            with nodes.SEQUENCE_LOCK:
                held.set()
                release.wait(10)

        holder = threading.Thread(target=hold_global, daemon=True)
        holder.start()
        self.assertTrue(held.wait(5))
        try:
            with (
                mock.patch.object(nodes, "sequences_root", lambda: self.root),
                mock.patch("h3_continuity.timeline_api.service.authorize_sequence", lambda *a, **k: None),
                mock.patch("h3_continuity.takes.busy", lambda folder: False),
            ):
                res = flatten.request({"name": "seq", "box": "a", "timeline": json.dumps(doc)})
        finally:
            release.set()
            holder.join(5)

        self.assertTrue(res["ok"], res)
        self.assertEqual(res["mode"], "instant")
        saved = store.load_manifest(self.folder)
        for key in ("full_video", "draft_video", "preview_video", "partial_video"):
            self.assertNotIn(key, saved)

    def test_concurrent_media_and_stack_builds_use_unique_temp_files_and_clean_up_on_error(self):
        src_mp4 = os.path.join(self.folder, "seg_0001.mp4")
        entry_a = _write_segment(
            self.folder,
            "seg_0001",
            coded(22, 0, SIZE),
            0.1,
            created="2026-12-03T10:00:00",
            index=1,
            box_id="a",
            context_frames=0,
        )
        manifest = {"version": 1, "name": "seq", "segments": [entry_a], "takes": []}
        store.write_manifest(self.folder, manifest)

        # 1. Concurrent stream_copy_video_with_audio calls use unique temp filenames.
        seen_temps = []
        temp_lock = threading.Lock()
        real_av_open = av.open

        def spy_av_open(path, mode="r", *args, **kwargs):
            if mode == "w":
                with temp_lock:
                    seen_temps.append(os.path.basename(str(path)))
            return real_av_open(path, mode=mode, *args, **kwargs)

        out_copy = os.path.join(self.folder, "copied.mp4")
        with mock.patch.object(av, "open", side_effect=spy_av_open):
            with ThreadPoolExecutor(max_workers=2) as pool:
                futs = [pool.submit(media.stream_copy_video_with_audio, src_mp4, out_copy, None) for _ in range(2)]
                for fut in futs:
                    meta = fut.result()
                    self.assertEqual(meta["frames"], 22)
        self.assertEqual(len(seen_temps), 2)
        self.assertNotEqual(seen_temps[0], seen_temps[1])
        self.assertEqual([f for f in os.listdir(self.folder) if f.endswith(".tmp.mp4")], [])

        # 2. Concurrent media.build_full_video calls with temporary=None use unique temp filenames.
        seen_temps.clear()
        out_full = os.path.join(self.folder, "full.mp4")
        with mock.patch.object(av, "open", side_effect=spy_av_open):
            with ThreadPoolExecutor(max_workers=2) as pool:
                futs = [pool.submit(media.build_full_video, out_full, [src_mp4], None, 16) for _ in range(2)]
                for fut in futs:
                    written, _ = fut.result()
                    self.assertTrue(os.path.isfile(written))
        self.assertEqual(len(seen_temps), 2)
        self.assertNotEqual(seen_temps[0], seen_temps[1])
        self.assertEqual([f for f in os.listdir(self.folder) if f.endswith(".tmp.mp4")], [])

        # 3. Concurrent stacks.build calls use unique temp filenames and clean up on failure.
        parsed_trim = parse([{**box("a", 22, cut=True), "trim_out": 12}])
        seen_temps.clear()
        with mock.patch.object(av, "open", side_effect=spy_av_open):
            with ThreadPoolExecutor(max_workers=2) as pool:
                futs = [
                    pool.submit(stacks.build, self.folder, parsed_trim, 0, entry_a, manifest=manifest)
                    for _ in range(2)
                ]
                for fut in futs:
                    res = fut.result()
                    self.assertEqual(res["video"]["frames"], 12)
        self.assertEqual(len(seen_temps), 2)
        self.assertNotEqual(seen_temps[0], seen_temps[1])
        self.assertEqual([f for f in os.listdir(self.folder) if f.endswith(".tmp.mp4")], [])

        # 4. Mid-encode failure cleans up mkstemp file.
        def fail_write(path, mode="r", *args, **kwargs):
            if mode == "w":
                raise RuntimeError("boom")
            return real_av_open(path, mode=mode, *args, **kwargs)

        with mock.patch.object(av, "open", side_effect=fail_write):
            with self.assertRaisesRegex(RuntimeError, "boom"):
                stacks.build(self.folder, parsed_trim, 0, entry_a, manifest=manifest)
            with self.assertRaisesRegex(RuntimeError, "boom"):
                media.stream_copy_video_with_audio(src_mp4, out_copy, None)
            with self.assertRaisesRegex(RuntimeError, "boom"):
                media.build_full_video(out_full, [src_mp4], None, 16)
        self.assertEqual([f for f in os.listdir(self.folder) if f.endswith(".tmp.mp4")], [])


class PartialVideoRestackCommitTest(unittest.TestCase):
    """Fix 3: partial_video.start_build / request_video_build commits cleanly on edited and layered video_slices projects."""

    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="h3c-rc-partial-")
        self.folder = os.path.join(self.root, "seq")
        os.makedirs(self.folder, exist_ok=True)
        self.addCleanup(lambda: (nodes.wait_full_video(self.folder, 30), shutil.rmtree(self.root, ignore_errors=True)))

    def _seed_source(self, frames=60):
        audios = {"video_audio1": {"waveform": torch.full((1, 1, frames * RATE // 24), 0.2), "sample_rate": RATE}}
        partial_video.keep_source(
            self.folder, "seq", "video1", {"video1": coded(frames, 1, 32)}, audios, 32, 32, lambda name: name
        )

    def test_request_video_build_commits_partial_video_on_trimmed_video_slices_project(self):
        entry_a = _write_segment(
            self.folder,
            "seg_0001",
            coded(22, 0, SIZE),
            0.1,
            created="2026-12-03T10:00:00",
            index=1,
            box_id="a",
            context_frames=0,
        )
        store.write_manifest(self.folder, {"version": 1, "name": "seq", "segments": [entry_a], "takes": []})
        self._seed_source(60)
        doc = document(
            [
                {**box("a", 22, cut=True), "trim_in": 4, "trim_out": 18},
                box("b", 17, cut=True),
            ],
            video_slices=["video1"],
        )

        with (
            mock.patch.object(nodes, "sequences_root", lambda: self.root),
            mock.patch("h3_continuity.timeline_api.service.authorize_sequence", lambda *a, **k: None),
        ):
            res = timeline_node.request_video_build(
                {"name": "seq", "timeline": json.dumps(doc), "settings": {"width": SIZE, "height": SIZE, "context_frames": 22}}
            )
            self.assertTrue(res["ok"], res)
            partial_video.wait(self.folder, 15)

        pstate = partial_video.state(self.folder)
        self.assertIsNone(pstate["error"], f"partial_video failed: {pstate}")
        saved = store.load_manifest(self.folder)
        self.assertIn("partial_video", saved)
        self.assertTrue(os.path.isfile(os.path.join(self.folder, saved["partial_video"]["file"])))

        # Follow-up request_video_build must reuse the committed partial_video without discarding or looping.
        with (
            mock.patch.object(nodes, "sequences_root", lambda: self.root),
            mock.patch("h3_continuity.timeline_api.service.authorize_sequence", lambda *a, **k: None),
            mock.patch.object(partial_video, "_encode_partial", side_effect=AssertionError("must reuse committed partial_video")),
        ):
            res2 = timeline_node.request_video_build(
                {"name": "seq", "timeline": json.dumps(doc), "settings": {"width": SIZE, "height": SIZE, "context_frames": 22}}
            )
        self.assertTrue(res2["ok"], res2)
        self.assertEqual(res2["partial_video"]["file"]["filename"], saved["partial_video"]["file"])

    def test_request_video_build_commits_partial_video_on_layered_video_slices_project(self):
        entry_a = _write_segment(
            self.folder,
            "seg_0001",
            coded(22, 0, SIZE),
            0.1,
            created="2026-12-03T10:00:00",
            index=1,
            box_id="a",
            context_frames=0,
        )
        layer_entry = _write_segment(
            self.folder,
            "layer@l1",
            coded(22, 2, SIZE),
            0.3,
            created="2026-12-03T10:01:00",
            box_id="a",
            context_frames=0,
            extra={"layer": "l1", "box": "a"},
        )
        store.write_manifest(
            self.folder,
            {"version": 1, "name": "seq", "segments": [entry_a], "layers": [layer_entry], "takes": []},
        )
        self._seed_source(60)
        doc = document(
            [box("a", 22, cut=True), box("b", 17, cut=True)],
            video_slices=["video1"],
            layers={"a": [{"id": "l1", "name": "Alt", "prompt": "Alt", "seed": 2, "first": "", "last": ""}]},
            switches={"a": {"cuts": [{"at": 10, "to": "l1", "fade": 0}], "sound": "screen"}},
        )

        with (
            mock.patch.object(nodes, "sequences_root", lambda: self.root),
            mock.patch("h3_continuity.timeline_api.service.authorize_sequence", lambda *a, **k: None),
        ):
            res = timeline_node.request_video_build(
                {"name": "seq", "timeline": json.dumps(doc), "settings": {"width": SIZE, "height": SIZE, "context_frames": 22}}
            )
            self.assertTrue(res["ok"], res)
            partial_video.wait(self.folder, 15)

        pstate = partial_video.state(self.folder)
        self.assertIsNone(pstate["error"], f"partial_video failed on layered project: {pstate}")
        saved = store.load_manifest(self.folder)
        self.assertIn("partial_video", saved)
        self.assertTrue(os.path.isfile(os.path.join(self.folder, saved["partial_video"]["file"])))


class RoutesOffloadAndClientIdTest(unittest.TestCase):
    """Fix 4: routes.py offloads onto _FAST_EXECUTOR, drops dead _STORY_DELETING, and forwards client_id."""

    def test_dead_story_deleting_and_asyncio_to_thread_removed(self):
        self.assertFalse(hasattr(routes, "_STORY_DELETING"))
        src = inspect.getsource(routes)
        self.assertNotIn("_STORY_DELETING", src)
        self.assertNotIn("asyncio.to_thread", src)

    def test_story_settings_check_and_ripple_prechecks_run_on_fast_executor(self):
        async def scenario():
            loop_tid = threading.get_ident()
            seen_threads = {}

            def fake_hosts():
                seen_threads["hosts"] = (threading.get_ident(), threading.current_thread().name)
                return ["api.example.com"]

            def fake_load_settings():
                seen_threads["load_settings"] = (threading.get_ident(), threading.current_thread().name)
                return {
                    "base_url": "https://api.example.com/v1",
                    "model": "test-model",
                    "pictures": "auto",
                    "thinking": "auto",
                    "preferred_backend": "auto",
                    "chunk_media_mode": "auto",
                }

            with (
                mock.patch.object(story_backend, "load_ai_settings", side_effect=fake_load_settings),
                mock.patch.object(story_keys, "hosts", side_effect=fake_hosts),
            ):
                resp = await routes.story_settings_view(_FakeRequest())
                self.assertEqual(resp.status, 200)
                data = json.loads(resp.text)
                self.assertTrue(data["ok"])
                self.assertTrue(data["has_key"])

            # story_check_start offloads comfy.busy() onto _FAST_EXECUTOR
            def fake_comfy_busy():
                seen_threads["comfy_busy"] = (threading.get_ident(), threading.current_thread().name)
                return True

            with mock.patch.object(story_writer.WRITER_JOBS.comfy, "busy", side_effect=fake_comfy_busy):
                check_resp = await routes.story_check_start(_FakeRequest({"prompt": {}}))
                self.assertEqual(json.loads(check_resp.text), {"ok": False, "error": story_check.RENDERING})

            # story_ripple offloads _resolve_timeline_from_body & _rendered_box_ids_from_sequence onto _FAST_EXECUTOR
            def fake_resolve(body):
                seen_threads["ripple_resolve"] = (threading.get_ident(), threading.current_thread().name)
                return {"version": 1, "boxes": [{"id": "b1", "prompt": "p", "frames": 22}]}, "seq_demo"

            def fake_rendered(seq):
                seen_threads["ripple_rendered"] = (threading.get_ident(), threading.current_thread().name)
                return set()

            async def fake_ripple_coro(*args, **kwargs):
                return {"updated": [], "skipped": [], "timeline": args[0]}

            with (
                mock.patch.object(story_writer, "_resolve_timeline_from_body", side_effect=fake_resolve),
                mock.patch.object(story_writer, "_rendered_box_ids_from_sequence", side_effect=fake_rendered),
                mock.patch.object(story_writer, "ripple_downstream", side_effect=fake_ripple_coro),
            ):
                ripple_resp = await routes.story_ripple(_FakeRequest({"from_box_id": "b1"}))
                started = json.loads(ripple_resp.text)
                self.assertTrue(started["ok"])
                await asyncio.sleep(0.05)

            for label, (tid, tname) in seen_threads.items():
                self.assertNotEqual(tid, loop_tid, f"{label} ran on event loop thread!")
                self.assertTrue(tname.startswith("h3c-fast"), f"{label} ran on {tname!r}, expected h3c-fast")

        asyncio.run(scenario())

    def test_library_project_meta_forwards_client_id_when_supported(self):
        async def scenario():
            captured = []

            def fake_update_meta(project_id, *, title=None, folder=None, pinned=None, archived=None, client_id=""):
                captured.append((project_id, title, client_id))
                return {"ok": True, "project": {"id": project_id, "title": title}}

            with mock.patch.object(library_service, "update_meta", side_effect=fake_update_meta):
                resp = await routes.library_project_meta(
                    _FakeRequest({"title": "Renamed", "client_id": "tab-42"}, match_info={"id": "proj1"})
                )
            self.assertEqual(resp.status, 200)
            self.assertEqual(captured, [("proj1", "Renamed", "tab-42")])

            # Also verify clean fallback when update_meta does NOT accept client_id yet.
            captured_legacy = []

            def legacy_update_meta(project_id, *, title=None, folder=None, pinned=None, archived=None):
                captured_legacy.append((project_id, title))
                return {"ok": True, "project": {"id": project_id, "title": title}}

            with mock.patch.object(library_service, "update_meta", side_effect=legacy_update_meta):
                resp2 = await routes.library_project_meta(
                    _FakeRequest({"title": "Legacy", "client_id": "tab-42"}, match_info={"id": "proj1"})
                )
            self.assertEqual(resp2.status, 200)
            self.assertEqual(captured_legacy, [("proj1", "Legacy")])

        asyncio.run(scenario())


class ProtectionAndSaveCleanupTest(unittest.TestCase):
    """Fix 5: protection.py active patch/layer source_take fallback & nodes.py save_patch / save_flatten cleanups."""

    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="h3c-rc-clean-")
        self.folder = os.path.join(self.root, "seq")
        os.makedirs(self.folder, exist_ok=True)
        self.addCleanup(lambda: (nodes.wait_full_video(self.folder, 30), shutil.rmtree(self.root, ignore_errors=True)))

    def test_protection_loads_active_patch_and_layer_source_take_without_source_dir(self):
        video, audio = _make_latents(39, fill_v=0.4, fill_a=0.1, pattern=True)
        patch_entry = _write_segment(
            self.folder,
            "patch@p1",
            coded(39, 0, SIZE),
            0.1,
            created="2026-12-03T10:05:00",
            box_id="a",
            patch_id="p1",
            video_latent=video,
            audio_latent=audio,
        )
        layer_entry = _write_segment(
            self.folder,
            "layer@l1",
            coded(39, 1, SIZE),
            0.2,
            created="2026-12-03T10:06:00",
            box_id="a",
            video_latent=video,
            audio_latent=audio,
            extra={"layer": "l1", "box": "a"},
        )
        store.write_manifest(
            self.folder,
            {"version": 1, "name": "seq", "segments": [], "patches": [patch_entry], "layers": [layer_entry], "takes": []},
        )
        parsed = parse([box("a", 39, cut=True)])
        for entry in (patch_entry, layer_entry):
            info = protection.patch_source_info(parsed, 0, entry, base_dir=self.folder, folder=self.folder)
            self.assertNotIn("source_dir", info)
            seq = nodes.SequenceRef("seq", self.folder, 1, entry, None, None)
            seg = nodes.SegmentPlan(
                seq, 0, 0, 39, (4, 4), torch.zeros(1, 24, 5, 4, 4), None, protection_source=info
            )
            front, back, desc = protection.load_anchors(seg)
            self.assertTrue(torch.equal(front, video[:, :, :1]))
            self.assertIsNotNone(back)
            self.assertEqual(desc["source_created"], entry["created"])

    def test_save_patch_releases_lock_before_notify_and_invalidates_cached_videos(self):
        base_entry = _write_segment(
            self.folder,
            "seg_0001",
            coded(39, 0, SIZE),
            0.1,
            created="2026-12-03T10:00:00",
            index=1,
            box_id="a",
            context_frames=0,
        )
        manifest = {
            "version": 1,
            "name": "seq",
            "segments": [base_entry],
            "takes": [],
            "full_video": {"file": "seq_full.mp4", "sources": "old"},
            "draft_video": {"file": "seq_draft.mp4", "sources": "old"},
            "preview_video": {"file": "seq_preview.mp4", "sources": "old"},
            "partial_video": {"file": "seq_partial.mp4", "sources": "old"},
        }
        store.write_manifest(self.folder, manifest)

        video, audio_lat = _make_latents(39, fill_v=0.3, fill_a=0.1)
        latent = _av_latent(video, audio_lat)
        seq = nodes.SequenceRef("seq", self.folder, 1, base_entry, None, None)
        seg = nodes.SegmentPlan(
            seq,
            0,
            0,
            39,
            (4, 4),
            None,
            None,
            timeline={"box": "a", "patch": "p1", "base_take": base_entry["created"], "defer_full_video": True},
        )

        lock_owner_during_notify = []

        def spy_notify(name):
            lock_owner_during_notify.append(nodes.sequence_lock(self.folder)._writer)

        with (
            mock.patch.object(nodes, "_notify", side_effect=spy_notify),
            mock.patch("h3_continuity.timeline_api.service.authorize_sequence", lambda *a, **k: None),
        ):
            nodes.H3C_SaveSegment.execute(
                seg,
                latent,
                24.0,
                False,
                16,
                images=coded(39, 1, SIZE),
                audio={"waveform": torch.zeros(1, 2, timing.sample_at_frame(39, RATE)), "sample_rate": RATE},
            )

        self.assertEqual(lock_owner_during_notify, [None], "_notify must run outside sequence_lock(folder)")
        saved = store.load_manifest(self.folder)
        for key in ("full_video", "draft_video", "preview_video", "partial_video"):
            self.assertNotIn(key, saved)

    def test_save_flatten_invalidates_cached_videos(self):
        base_entry = _write_segment(
            self.folder,
            "seg_0001",
            coded(39, 0, SIZE),
            0.1,
            created="2026-12-03T10:00:00",
            index=1,
            box_id="a",
            context_frames=0,
        )
        manifest = {
            "version": 1,
            "name": "seq",
            "segments": [base_entry],
            "takes": [],
            "full_video": {"file": "seq_full.mp4", "sources": "old"},
            "draft_video": {"file": "seq_draft.mp4", "sources": "old"},
            "preview_video": {"file": "seq_preview.mp4", "sources": "old"},
            "partial_video": {"file": "seq_partial.mp4", "sources": "old"},
        }
        store.write_manifest(self.folder, manifest)

        video, audio_lat = _make_latents(39, fill_v=0.3, fill_a=0.1)
        latent = _av_latent(video, audio_lat)
        seq = nodes.SequenceRef("seq", self.folder, 1, base_entry, None, None)
        seg = nodes.SegmentPlan(
            seq,
            0,
            0,
            39,
            (4, 4),
            None,
            None,
            timeline={"box": "a", "flatten": "a", "played": 39, "defer_full_video": True},
        )

        with (
            mock.patch.object(nodes, "_notify", lambda name: None),
            mock.patch("h3_continuity.timeline_api.service.authorize_sequence", lambda *a, **k: None),
        ):
            nodes.H3C_SaveSegment.execute(
                seg,
                latent,
                24.0,
                False,
                16,
                images=coded(39, 2, SIZE),
                audio={"waveform": torch.zeros(1, 2, timing.sample_at_frame(39, RATE)), "sample_rate": RATE},
            )

        saved = store.load_manifest(self.folder)
        for key in ("full_video", "draft_video", "preview_video", "partial_video"):
            self.assertNotIn(key, saved)


if __name__ == "__main__":
    unittest.main()
