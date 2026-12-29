"""Tests for draft/master full-video tiers, zero-seam promotion, concurrency/stale safety, and no save auto-joins."""

import json
import os
import shutil
import tempfile
import threading
import time
import unittest
from types import SimpleNamespace
from unittest import mock

import av
import torch

from tests.continuity_support import enable_comfy_cpu

enable_comfy_cpu()

from h3_continuity import media, nodes, stacks, store, timeline as timeline_model, timeline_node  # noqa: E402
from tests.python.helpers import box, document  # noqa: E402
from tests.python.test_seam_transitions import moving_bar_frames  # noqa: E402

RATE = 8000


def _write_continuing_pair(folder, *, with_overlap=True, context=5):
    """Create two 24fps segments in `folder`: clip 1 (22 frames) and clip 2 (22 frames with `context` carried)."""
    frames = moving_bar_frames(39 if context else 44, size=32, speed=1.2)
    entry_a = {
        "index": 1, "stem": store.stem(1), "frames": 22, "context_frames": 0,
        "audio_sample_rate": RATE, "timeline": {"box": "a"},
    }
    entry_b = {
        "index": 2, "stem": store.stem(2), "frames": 22, "context_frames": context,
        "audio_sample_rate": RATE, "timeline": {"box": "b"},
    }
    wave_a = torch.full((1, 22 * RATE // 24), 0.1)
    wave_b = torch.full((1, 22 * RATE // 24), 0.2)
    nodes._write_video(folder, entry_a, frames[:22], 24, 16, wave_a, RATE, [])
    store.save_segment(folder, entry_a, torch.zeros(1, 1, 1, 1, 1), torch.zeros(1, 1, 1, 1), wave_a)
    b_imgs = frames[22 - context:44 - context] if context else frames[22:44]
    nodes._write_video(folder, entry_b, b_imgs, 24, 16, wave_b, RATE, [])
    if not with_overlap and entry_b["video"].get("overlap"):
        overlap_path = os.path.join(folder, entry_b["video"]["overlap"]["file"])
        if os.path.exists(overlap_path):
            os.remove(overlap_path)
        entry_b["video"].pop("overlap", None)
    store.save_segment(folder, entry_b, torch.zeros(1, 1, 1, 1, 1), torch.zeros(1, 1, 1, 1), wave_b)
    manifest = {"segments": [entry_a, entry_b]}
    store.write_manifest(folder, manifest)
    return manifest


class OnDemandVideoCoreTest(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.mkdtemp(prefix="h3c-ondemand-core-")
        patcher = mock.patch("h3_continuity.timeline_api.service.authorize_sequence", lambda *a, **kw: None)
        patcher.start()
        self.addCleanup(patcher.stop)

    def tearDown(self):
        nodes.wait_full_video(self.folder, 30)
        shutil.rmtree(self.folder, ignore_errors=True)

    def test_draft_fingerprint_distinct_from_master_and_ignores_overlap(self):
        manifest = _write_continuing_pair(self.folder, with_overlap=True, context=5)
        master_fp_1 = store.full_video_fingerprint(self.folder, manifest, blend_seams=True)
        draft_fp_1 = store.full_video_fingerprint(self.folder, manifest, blend_seams=False)
        self.assertIsNotNone(master_fp_1)
        self.assertIsNotNone(draft_fp_1)
        self.assertNotEqual(master_fp_1, draft_fp_1)

        overlap_path = store.overlap_video_path(self.folder, manifest["segments"][1])
        st = os.stat(overlap_path)
        os.utime(overlap_path, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000_000))

        master_fp_2 = store.full_video_fingerprint(self.folder, manifest, blend_seams=True)
        draft_fp_2 = store.full_video_fingerprint(self.folder, manifest, blend_seams=False)
        self.assertNotEqual(master_fp_1, master_fp_2, "master fingerprint must track overlap sidecar mtime")
        self.assertEqual(draft_fp_1, draft_fp_2, "draft fingerprint must ignore overlap sidecar changes")

    def test_draft_build_uses_packet_copy_even_with_overlap_sidecar(self):
        manifest = _write_continuing_pair(self.folder, with_overlap=True, context=5)
        captured = []
        orig_build = media.build_full_video

        def spy_build(*args, **kwargs):
            report = kwargs.get("report")
            res = orig_build(*args, **kwargs)
            captured.append({"seams": kwargs.get("seams"), "preset": kwargs.get("preset"), "report": dict(report or {})})
            return res

        with mock.patch.object(media, "build_full_video", side_effect=spy_build):
            note = nodes.rebuild_full_video(self.folder, "seq", manifest, 16, kind="draft")

        self.assertTrue(note.startswith("Full video:"), note)
        self.assertEqual(len(captured), 1)
        self.assertIsNone(captured[0]["seams"])
        self.assertEqual(captured[0]["preset"], "veryfast")
        self.assertTrue(captured[0]["report"].get("copy"))

        saved = store.load_manifest(self.folder)
        self.assertIn("draft_video", saved)
        self.assertEqual(saved["draft_video"]["file"], "seq_draft.mp4")
        self.assertTrue(os.path.isfile(os.path.join(self.folder, "seq_draft.mp4")))
        self.assertNotIn("full_video", saved, "must not promote draft when active seams exist")

    def test_zero_seam_draft_promotes_directly_to_master(self):
        manifest = _write_continuing_pair(self.folder, with_overlap=False, context=0)
        # Seed a stale draft file to confirm promotion cleans it up.
        stale_draft = os.path.join(self.folder, "seq_draft.mp4")
        open(stale_draft, "wb").close()
        manifest["draft_video"] = {"file": "seq_draft.mp4", "sources": "old"}
        store.write_manifest(self.folder, manifest)

        note = nodes.rebuild_full_video(self.folder, "seq", manifest, 16, kind="draft")
        self.assertTrue(note.startswith("Full video:"), note)

        saved = store.load_manifest(self.folder)
        self.assertIn("full_video", saved)
        self.assertEqual(saved["full_video"]["file"], "seq_full.mp4")
        self.assertEqual(
            saved["full_video"]["sources"],
            store.full_video_fingerprint(self.folder, manifest, blend_seams=True),
        )
        self.assertNotIn("draft_video", saved)
        self.assertTrue(os.path.isfile(os.path.join(self.folder, "seq_full.mp4")))
        self.assertFalse(os.path.exists(stale_draft))

    def test_extradata_mismatch_does_not_promote_zero_seam_draft(self):
        manifest = _write_continuing_pair(self.folder, with_overlap=False, context=0)
        orig_build = media.build_full_video

        def fake_reencode(path, videos, audio, crf, size=None, temporary=None, *, seams=None, preset="medium", report=None, **extra):
            written, note = orig_build(path, videos, audio, crf, size=size, temporary=temporary, seams=seams, preset=preset, **extra)
            if isinstance(report, dict):
                report["copy"] = False
                report["blended_seams"] = 0
            return written, note

        with mock.patch.object(media, "build_full_video", side_effect=fake_reencode):
            nodes.rebuild_full_video(self.folder, "seq", manifest, 16, kind="draft")

        saved = store.load_manifest(self.folder)
        self.assertIn("draft_video", saved)
        self.assertNotIn("full_video", saved)

    def test_master_build_supersedes_draft_and_is_never_downgraded(self):
        manifest = _write_continuing_pair(self.folder, with_overlap=True, context=5)
        nodes.rebuild_full_video(self.folder, "seq", manifest, 16, kind="draft")
        self.assertTrue(os.path.isfile(os.path.join(self.folder, "seq_draft.mp4")))

        note = nodes.rebuild_full_video(self.folder, "seq", store.load_manifest(self.folder), 16, kind="full")
        self.assertTrue(note.startswith("Full video:"), note)

        saved = store.load_manifest(self.folder)
        self.assertIn("full_video", saved)
        self.assertEqual(saved["full_video"]["file"], "seq_full.mp4")
        self.assertNotIn("draft_video", saved)
        self.assertFalse(os.path.exists(os.path.join(self.folder, "seq_draft.mp4")))

        # Subsequent draft request must be a no-op returning current master.
        with mock.patch.object(media, "build_full_video") as spy:
            draft_note = nodes.rebuild_full_video(self.folder, "seq", saved, 16, kind="draft")
        spy.assert_not_called()
        self.assertIn("seq_full.mp4", draft_note)
        self.assertNotIn("draft_video", store.load_manifest(self.folder))

    def test_concurrent_draft_cannot_overwrite_newer_master_and_stale_edit_discarded(self):
        manifest = _write_continuing_pair(self.folder, with_overlap=True, context=5)
        plan, err = nodes._plan_full_video(self.folder, "seq", manifest, 16, (), (), (), blend_seams=False, preset="veryfast")
        self.assertEqual(err, "")
        plan["kind"] = "draft"

        # Master finishes before draft finishes: draft must NOT record draft_video or overwrite master.
        nodes.rebuild_full_video(self.folder, "seq", store.load_manifest(self.folder), 16, kind="full")
        nodes._finish_full_video(plan)
        saved = store.load_manifest(self.folder)
        self.assertIn("full_video", saved)
        self.assertNotIn("draft_video", saved)

        # Stale edit mid-build: mutate segment in manifest before _finish_full_video commits.
        manifest2 = store.load_manifest(self.folder)
        manifest2.pop("full_video", None)
        store.write_manifest(self.folder, manifest2)
        plan2, _ = nodes._plan_full_video(self.folder, "seq", manifest2, 16, (), (), (), blend_seams=False, preset="veryfast")
        plan2["kind"] = "draft"
        mutated = store.load_manifest(self.folder)
        mutated["segments"][1]["description"] = "edited mid build"
        store.write_manifest(self.folder, mutated)
        stale_note = nodes._finish_full_video(plan2)
        self.assertIn("not recorded", stale_note)
        self.assertNotIn("draft_video", store.load_manifest(self.folder))

    def test_promoted_zero_seam_draft_does_not_overwrite_full_video_before_lock_check(self):
        manifest = _write_continuing_pair(self.folder, with_overlap=False, context=0)
        plan, err = nodes._plan_full_video(self.folder, "seq", manifest, 16, (), (), (), blend_seams=False, preset="veryfast")
        self.assertEqual(err, "")
        plan["kind"] = "draft"

        # Simulate an existing seq_full.mp4 and a mid-build manifest edit before _finish_full_video commits.
        sentinel_path = os.path.join(self.folder, "seq_full.mp4")
        with open(sentinel_path, "wb") as f:
            f.write(b"EXISTING_FULL_VIDEO_BYTES")
        mutated = store.load_manifest(self.folder)
        mutated["segments"][1]["description"] = "edited mid build"
        store.write_manifest(self.folder, mutated)

        stale_note = nodes._finish_full_video(plan)
        self.assertIn("not recorded", stale_note)
        self.assertTrue(os.path.isfile(sentinel_path), "stale promoted draft must not delete existing seq_full.mp4")
        with open(sentinel_path, "rb") as f:
            self.assertEqual(f.read(), b"EXISTING_FULL_VIDEO_BYTES", "stale promoted draft must not overwrite seq_full.mp4")

    def test_windows_permission_error_writes_dated_draft_and_prunes_later(self):
        manifest = _write_continuing_pair(self.folder, with_overlap=True, context=5)
        real_replace = os.replace
        calls = {"n": 0}

        def locked_once(src, dst):
            if dst.endswith("seq_draft.mp4") and calls["n"] == 0:
                calls["n"] += 1
                raise PermissionError("file held open by browser")
            return real_replace(src, dst)

        with mock.patch("h3_continuity.media.os.replace", side_effect=locked_once):
            nodes.rebuild_full_video(self.folder, "seq", manifest, 16, kind="draft")

        saved = store.load_manifest(self.folder)
        dated_file = saved["draft_video"]["file"]
        self.assertTrue(dated_file.startswith("seq_draft_") and dated_file.endswith(".mp4"), dated_file)
        self.assertTrue(os.path.isfile(os.path.join(self.folder, dated_file)))

        # Next draft build succeeds on canonical name and prunes the old dated file.
        nodes.rebuild_full_video(self.folder, "seq", store.load_manifest(self.folder), 16, kind="draft")
        saved2 = store.load_manifest(self.folder)
        self.assertEqual(saved2["draft_video"]["file"], "seq_draft.mp4")
        self.assertFalse(os.path.exists(os.path.join(self.folder, dated_file)))

    def test_timeline_saves_never_auto_join_while_legacy_chain_still_does(self):
        seq_folder = tempfile.mkdtemp(prefix="h3c-save-nojoin-")
        self.addCleanup(lambda: shutil.rmtree(seq_folder, ignore_errors=True))
        frames = moving_bar_frames(22, size=32)
        video_latent = torch.zeros(1, 16, 6, 4, 4)
        audio_latent = torch.zeros(1, 8, 10, 1)
        latent = {"samples": video_latent, "nested_samples": {"video": video_latent, "audio": audio_latent}}
        audio = {"waveform": torch.zeros(1, 1, 22 * RATE // 24), "sample_rate": RATE}

        seq = SimpleNamespace(name="seq", folder=seq_folder, index=1, base=None)
        tl_segment = SimpleNamespace(
            sequence=seq, frames=22, latent_size=(4, 4), protection_receipt=None,
            carried_video=None, carried_audio=None, ending_video=None, ending_audio=None,
            context_frames=0, carried_ticks=0, carried_audio_start=0,
            description="", timeline={"box": "a", "splice": {}}, timeline_complete=True,
            box_order=["a"], regeneration=None, restack=None, preserve_following=False,
        )
        with mock.patch.object(nodes, "rebuild_full_video") as spy_rebuild, \
                mock.patch("h3_continuity.nodes.latents.split_h3_latent", return_value=(video_latent, audio_latent)), \
                mock.patch("h3_continuity.nodes.latents.pixel_size", return_value=(32, 32)), \
                mock.patch("h3_continuity.nodes.timing.frames_for_tokens", return_value=22):
            nodes.H3C_SaveSegment.execute(tl_segment, latent, 24.0, True, 16, images=frames, audio=audio)
            spy_rebuild.assert_not_called()

        # Legacy non-Timeline chain (timeline=None) with write_full_video=True STILL calls rebuild_full_video.
        legacy_folder = tempfile.mkdtemp(prefix="h3c-legacy-join-")
        self.addCleanup(lambda: shutil.rmtree(legacy_folder, ignore_errors=True))
        legacy_seq = SimpleNamespace(name="legacy", folder=legacy_folder, index=1, base=None)
        legacy_segment = SimpleNamespace(
            sequence=legacy_seq, frames=22, latent_size=(4, 4), protection_receipt=None,
            carried_video=None, carried_audio=None, ending_video=None, ending_audio=None,
            context_frames=0, carried_ticks=0, carried_audio_start=0,
            description="", timeline=None, timeline_complete=False,
            box_order=None, regeneration=None, restack=None, preserve_following=False,
        )
        with mock.patch.object(nodes, "rebuild_full_video", return_value="Full video: legacy_full.mp4.") as spy_rebuild, \
                mock.patch("h3_continuity.nodes.latents.split_h3_latent", return_value=(video_latent, audio_latent)), \
                mock.patch("h3_continuity.nodes.latents.pixel_size", return_value=(32, 32)), \
                mock.patch("h3_continuity.nodes.timing.frames_for_tokens", return_value=22):
            nodes.H3C_SaveSegment.execute(legacy_segment, latent, 24.0, True, 16, images=frames, audio=audio)
            spy_rebuild.assert_called_once()

    def test_status_exposes_soundtrack_files_for_uploaded_and_wired_audio(self):
        seq_folder = tempfile.mkdtemp(prefix="h3c-soundtrack-status-")
        self.addCleanup(lambda: shutil.rmtree(seq_folder, ignore_errors=True))
        seq_name = os.path.basename(seq_folder)
        manifest = _write_continuing_pair(seq_folder, with_overlap=False, context=5)

        orig_file = {
            "filename": "orig_placeholder.wav",
            "subfolder": "",
            "type": "input",
        }
        wired_file = {
            "filename": "reference_audio_wired.flac",
            "subfolder": f"h3_sequences/{seq_name}",
            "type": "output",
        }
        uploaded_file = {
            "filename": "uploaded_score.wav",
            "subfolder": "",
            "type": "input",
        }
        non_full_file = {
            "filename": "reference_only.wav",
            "subfolder": "",
            "type": "input",
        }
        manifest["reference_audio"] = {
            "audio4": {
                "replacement": {"source": "audio1"},
                "digest": "abc123",
                "file": wired_file,
                "stamp": [1, 1],
            }
        }
        store.write_manifest(seq_folder, manifest)

        doc = document(
            [box("a", 22), box("b", 17)],
            audio_clips=[
                {"slot": "audio4", "start": 0.0, "source_start": 0.0, "duration": 2.0, "in_full_video": True, "file": orig_file},
                {"slot": "audio5", "start": 0.0, "source_start": 0.0, "duration": 2.0, "in_full_video": True, "file": uploaded_file},
                {"slot": "audio6", "start": 0.0, "source_start": 0.0, "duration": 2.0, "in_full_video": False, "file": non_full_file},
            ],
            reference_replacements={"audio4": {"source": "audio1"}},
        )
        body = {
            "name": seq_name,
            "timeline": json.dumps(doc),
            "settings": {"width": 32, "height": 32, "context_frames": 5, "carry_audio": True, "audio_context_frames": 0},
        }
        with mock.patch("h3_continuity.nodes.sequences_root", return_value=os.path.dirname(seq_folder)):
            st = timeline_node.request_status(body, materialize=False, include_cached_videos=False)

        self.assertTrue(st["ok"], st)
        self.assertIn("soundtrack_files", st)
        self.assertEqual(st["soundtrack_files"].get("audio4"), wired_file)
        self.assertEqual(st["soundtrack_files"].get("audio5"), uploaded_file)
        self.assertNotIn("audio6", st["soundtrack_files"])

        # Without any in_full_video soundtrack, soundtrack_files stays absent (strictly additive).
        plain_body = {
            "name": seq_name,
            "timeline": json.dumps(document([box("a", 22), box("b", 17)])),
            "settings": {"width": 32, "height": 32, "context_frames": 5, "carry_audio": True, "audio_context_frames": 0},
        }
        with mock.patch("h3_continuity.nodes.sequences_root", return_value=os.path.dirname(seq_folder)):
            plain_st = timeline_node.request_status(plain_body, materialize=False, include_cached_videos=False)
        self.assertTrue(plain_st["ok"], plain_st)
        self.assertNotIn("soundtrack_files", plain_st)

    def test_dump_manifest_uses_unique_tmp_and_retries_windows_permission_error(self):
        real_replace = os.replace
        seen_srcs = []
        attempts = {"n": 0}

        def flaky_replace(src, dst):
            seen_srcs.append(os.path.basename(src))
            attempts["n"] += 1
            if attempts["n"] <= 2:
                raise PermissionError("manifest locked by reader")
            return real_replace(src, dst)

        manifest = {"version": 1, "name": "seq", "segments": [], "takes": []}
        with mock.patch("h3_continuity.store.os.replace", side_effect=flaky_replace), \
                mock.patch("h3_continuity.store.time.sleep", lambda _s: None):
            store.write_manifest(self.folder, manifest)

        self.assertEqual(attempts["n"], 3)
        self.assertTrue(
            seen_srcs[0].startswith(".manifest_") and seen_srcs[0].endswith(".tmp"),
            f"expected unique .manifest_*.tmp filename, got {seen_srcs[0]!r}",
        )
        leftover_tmp = [name for name in os.listdir(self.folder) if name.endswith(".tmp")]
        self.assertEqual(leftover_tmp, [], f"unexpected leftover temp files: {leftover_tmp}")
        self.assertEqual(store.load_manifest(self.folder), manifest)

        # Permanent failure cleans up its temp file in finally.
        with mock.patch("h3_continuity.store.os.replace", side_effect=PermissionError("always locked")), \
                mock.patch("h3_continuity.store.time.sleep", lambda _s: None):
            with self.assertRaises(PermissionError):
                store.write_manifest(self.folder, manifest)
        leftover_after_err = [name for name in os.listdir(self.folder) if name.endswith(".tmp")]
        self.assertEqual(leftover_after_err, [], f"temp file leaked on error: {leftover_after_err}")

    def test_export_encoder_threads_bounded(self):
        self.assertTrue(hasattr(media, "_export_encoder_threads"), "media._export_encoder_threads must exist")
        threads = media._export_encoder_threads()
        self.assertGreaterEqual(threads, 1)
        self.assertLessEqual(threads, 4)

        for cpu_count, expected in [(None, 2), (1, 1), (2, 1), (4, 2), (8, 4), (32, 4)]:
            with mock.patch("h3_continuity.media.os.cpu_count", return_value=cpu_count):
                self.assertEqual(media._export_encoder_threads(), expected)

        out_h264 = os.path.join(self.folder, "threads_h264.mp4")
        with av.open(out_h264, mode="w") as container:
            stream = media._add_video_stream(container, 24, 32, 32, 16, codec="H.264", threads=2)
            self.assertEqual(stream.options.get("threads"), "2")

        out_hevc = os.path.join(self.folder, "threads_hevc.mp4")
        with av.open(out_hevc, mode="w") as container:
            stream = media._add_video_stream(container, 24, 32, 32, 16, codec="HEVC", threads=3)
            self.assertEqual(stream.options.get("threads"), "3")
            self.assertIn("pools=3", stream.options.get("x265-params", ""))

    def test_request_video_build_does_not_call_stacks_make_under_sequence_lock(self):
        _write_continuing_pair(self.folder, with_overlap=False, context=0)
        seq_name = os.path.basename(self.folder)
        doc = document([
            {**box("a", 22, cut=True), "trim_in": 4, "trim_out": 18},
            box("b", 22, cut=True),
        ])
        body = {
            "name": seq_name,
            "timeline": json.dumps(doc),
            "settings": {"width": 32, "height": 32, "context_frames": 0, "carry_audio": True, "audio_context_frames": 0},
            "quality": "draft",
        }
        orig_sub = stacks.substitute
        calls = []

        def spy_substitute(*args, **kwargs):
            make = kwargs.get("make", args[6] if len(args) > 6 else True)
            lock = nodes.sequence_lock(self.folder)
            lock_held = (getattr(lock, "_writer", None) == threading.get_ident())
            calls.append((bool(make), bool(lock_held)))
            return orig_sub(*args, **kwargs)

        with mock.patch("h3_continuity.nodes.sequences_root", return_value=os.path.dirname(self.folder)), \
                mock.patch.object(stacks, "substitute", side_effect=spy_substitute):
            res = timeline_node.request_video_build(body)
            nodes.wait_full_video(self.folder, 30)

        self.assertTrue(res["ok"], res)
        make_under_lock = [c for c in calls if c == (True, True)]
        self.assertEqual(
            make_under_lock,
            [],
            f"stacks.substitute(make=True) must never be called under sequence_lock; observed calls: {calls}",
        )
        self.assertIn((False, True), calls, f"expected make=False validation under sequence_lock; calls: {calls}")
        self.assertIn((True, False), calls, f"expected make=True build outside sequence_lock; calls: {calls}")

    def test_stacks_build_passes_bounded_export_encoder_threads(self):
        manifest = _write_continuing_pair(self.folder, with_overlap=False, context=0)
        doc = document([
            {**box("a", 22, cut=True), "trim_in": 4, "trim_out": 18},
            box("b", 22, cut=True),
        ])
        parsed = timeline_model.parse(json.dumps(doc))
        orig_add = media._add_video_stream
        seen_threads = []

        def spy_add_video_stream(*args, **kwargs):
            seen_threads.append(kwargs.get("threads"))
            return orig_add(*args, **kwargs)

        expected = media._export_encoder_threads()
        with mock.patch.object(media, "_add_video_stream", side_effect=spy_add_video_stream):
            stacks.substitute(self.folder, parsed, manifest, len(parsed.boxes), 16, False, make=True)

        self.assertEqual(len(seen_threads), 1, f"expected 1 stack encode call, observed: {seen_threads}")
        self.assertEqual(seen_threads[0], expected)
        self.assertGreaterEqual(seen_threads[0], 1)
        self.assertLessEqual(seen_threads[0], 4)


if __name__ == "__main__":
    unittest.main()
