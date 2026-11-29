import os
import shutil
import tempfile
import threading
import unittest
from unittest import mock

import av
import torch

from tests.continuity_support import enable_comfy_cpu

enable_comfy_cpu()

from h3_continuity import audio_tracks, media, nodes, partial_video, store, timeline_node  # noqa: E402

from .helpers import box, parse  # noqa: E402

RATE = 8000
SEGMENT_SIZE = 64
SOURCE_SIZE = 32


def coded(count, channel, size, start=0):
    """Frame i shows number start + i in `channel`: a marker bar, then seven bars for its bits, so the source and the
    number survive H.264 and scaling."""
    images = torch.zeros(count, size, size, 3)
    bar = size // 8
    for index in range(count):
        number = start + index
        images[index, :, :bar, channel] = 1
        for bit in range(7):
            if number >> bit & 1:
                images[index, :, (bit + 1) * bar:(bit + 2) * bar, channel] = 1
    return images


def label(array):
    """(channel, number) of a frame written by `coded`."""
    bar = array.shape[1] / 8

    def column(index):
        return array[:, int((index + 0.5) * bar)].mean(axis=0)

    channel = int(column(0).argmax())
    return channel, sum(1 << bit for bit in range(7) if column(bit + 1)[channel] > 127)


def decoded(path):
    with av.open(path) as container:
        stream = container.streams.video[0]
        size = (stream.codec_context.width, stream.codec_context.height)
        count = sum(1 for _ in container.decode(stream))
    found = media.read_frames(path, range(count))
    return size, [label(found[index]) for index in range(count)]


class PartialVideoTest(unittest.TestCase):
    """Box a (22 frames) and box c (17 new frames after 5 carried) are rendered; box b (17 frames) is not."""

    def setUp(self):
        self.folder = tempfile.mkdtemp(prefix="h3c-partial-")
        self.parsed = parse([box("a", 22), box("b", 17), box("c", 17)], video_slices=["video1"])
        self.manifest = {"segments": [self.segment(1, "a", 22, 0, 0, 0.1), self.segment(3, "c", 22, 5, 2, 0.3)]}
        store.write_manifest(self.folder, self.manifest)

    def tearDown(self):
        nodes.wait_full_video(self.folder, 30)
        shutil.rmtree(self.folder, ignore_errors=True)

    def segment(self, index, box_id, frames, context, channel, level):
        entry = {"index": index, "stem": store.stem(index), "frames": frames, "context_frames": context,
                 "audio_sample_rate": RATE, "timeline": {"box": box_id},
                 "video": {"file": f"{store.stem(index)}.mp4", "frames": frames - context, "fps": 24,
                           "width": SEGMENT_SIZE, "height": SEGMENT_SIZE}}
        media.write_segment_video(os.path.join(self.folder, entry["video"]["file"]),
                                  coded(frames - context, channel, SEGMENT_SIZE), 24, 16)
        store.save_segment(self.folder, entry, torch.zeros(1, 1, 1, 1, 1), torch.zeros(1, 1, 1, 1),
                           torch.full((1, frames * RATE // 24), level))
        return entry

    def keep(self, frames=60, sound=0.2, digest=lambda name: name):
        audios = {} if sound is None else {"video_audio1": {"waveform": torch.full((1, 1, frames * RATE // 24), sound),
                                                            "sample_rate": RATE}}
        written = partial_video.keep_source(self.folder, "seq", "video1", {"video1": coded(frames, 1, SOURCE_SIZE)},
                                            audios, SOURCE_SIZE, SOURCE_SIZE, digest)
        self.manifest["source"] = store.load_manifest(self.folder)["source"]
        return written

    def build(self, done=frozenset({0, 2}), soundtrack=()):
        return partial_video.build(self.folder, "seq", self.parsed, self.manifest, set(done), list(soundtrack), 16)

    def heard(self, **keep):
        self.keep(**keep)
        captured = []
        with mock.patch.object(media, "build_full_video",
                               side_effect=lambda path, videos, audio, crf, size=None: (captured.append(audio), (path, ""))[1]):
            self.build()
        return captured[0]

    def test_unrendered_boxes_play_the_source_at_their_timeline_time(self):
        self.keep()
        record, note = self.build()
        self.assertEqual(note, "")
        self.assertEqual((record["rendered"], record["boxes"]), (2, 3))
        size, labels = decoded(os.path.join(self.folder, record["file"]))
        self.assertEqual(size, (SOURCE_SIZE, SOURCE_SIZE), "rendered boxes are scaled to the smaller source")
        self.assertEqual(labels, [(0, i) for i in range(22)] + [(1, 22 + i) for i in range(17)]
                         + [(2, i) for i in range(17)])
        self.assertEqual(store.load_manifest(self.folder)["partial_video"], record)

    def test_source_soundtrack_fills_the_unrendered_boxes(self):
        waveform, rate = self.heard()
        self.assertEqual(rate, RATE)
        self.assertEqual(waveform.shape[-1], round(56 * RATE / 24))
        for frame, level in ((11, 0.1), (30, 0.2), (50, 0.3)):
            self.assertAlmostEqual(waveform[0, frame * RATE // 24].item(), level, places=5)

    def test_without_a_source_soundtrack_the_gap_is_silent(self):
        waveform, _ = self.heard(sound=None)
        for frame, level in ((11, 0.1), (30, 0.0), (50, 0.3)):
            self.assertAlmostEqual(waveform[0, frame * RATE // 24].item(), level, places=5)

    def test_a_marked_soundtrack_plays_instead(self):
        self.keep()
        ramp = (torch.zeros(1, round(56 * RATE / 24)), RATE)
        with mock.patch.object(audio_tracks, "soundtrack_sources", return_value=[["clip"]]), \
                mock.patch.object(audio_tracks, "soundtrack_audio", return_value=ramp) as placed:
            record, _ = self.build(soundtrack=[{"slot": "audio1"}])
        self.assertEqual(placed.call_args.args[1], [dict(frames=count,coverage=[dict(box=box_id,first=0,frames=count)])
                                                  for box_id,count in [('a',22),('b',17),('c',17)]])
        self.assertIsNotNone(record)

    def test_reused_until_a_source_changes(self):
        self.keep()
        first, _ = self.build()
        with mock.patch.object(media, "build_full_video") as rebuilt:
            self.assertEqual(self.build()[0], first)
        rebuilt.assert_not_called()
        self.manifest["segments"].insert(1, self.segment(2, "b", 22, 5, 0, 0.5))
        record, _ = self.build(done={0, 1})
        self.assertNotEqual(record["sources"], first["sources"])
        self.assertEqual(record["rendered"], 2, "box c is no longer current, so the source fills it")
        _, labels = decoded(os.path.join(self.folder, record["file"]))
        self.assertEqual(labels[22:], [(0, i) for i in range(17)] + [(1, 39 + i) for i in range(17)])

    def test_a_short_source_says_how_many_frames_it_needs(self):
        self.keep(frames=30)
        self.assertEqual(self.build(), (None, "Partial video skipped: video1 has 30 frames, but the Timeline needs 39."))

    def test_nothing_without_a_rendered_box_or_a_source(self):
        self.assertEqual(self.build(), (None, ""))
        self.keep()
        self.assertEqual(self.build(done=set()), (None, ""))
        self.parsed = parse([box("a", 22), box("b", 17), box("c", 17)])
        self.assertEqual(self.build(), (None, ""), "the split was removed")

    def test_the_source_is_saved_once_per_media_and_size(self):
        self.assertTrue(self.keep())
        source = self.manifest["source"]
        self.assertEqual({key: source[key] for key in ("file", "audio", "slot", "frames", "width", "height")},
                         {"file": "seq_source.mp4", "audio": "seq_source.safetensors", "slot": "video1", "frames": 60,
                          "width": SOURCE_SIZE, "height": SOURCE_SIZE})
        self.assertFalse(self.keep())
        self.assertTrue(self.keep(digest=lambda name: name + " changed"))

    def test_status_returns_the_partial_video(self):
        self.keep()
        first = timeline_node._status("seq", self.folder, self.parsed, self.manifest,
                                      lambda index, entry: True, materialize=True)
        self.assertTrue(first.get("partial_video_building") or "partial_video" in first, first)
        nodes.wait_full_video(self.folder, 30)
        status = timeline_node._status("seq", self.folder, self.parsed, store.load_manifest(self.folder),
                                       lambda index, entry: True, materialize=True)
        self.assertEqual(status["partial_video"]["rendered"], 2)
        self.assertEqual(status["partial_video"]["boxes"], 3)
        self.assertEqual(status["partial_video"]["file"]["filename"], "seq_partial.mp4")
        self.assertFalse(status.get("partial_video_building"))
        self.assertNotIn("export_error", status)
        unbuilt = timeline_node._status("seq", self.folder, self.parsed, store.load_manifest(self.folder),
                                        lambda index, entry: True)
        self.assertNotIn("partial_video", unbuilt, "only a materializing status builds it")

    def test_status_builds_partial_video_in_background_without_holding_lock(self):
        self.keep()
        started = threading.Event()
        release = threading.Event()
        real_build = media.build_full_video

        def slow_build(*args, **kwargs):
            started.set()
            release.wait(10)
            return real_build(*args, **kwargs)

        notified = []
        with mock.patch.object(media, "build_full_video", side_effect=slow_build), \
                mock.patch.object(nodes, "_notify", side_effect=notified.append):
            first = timeline_node._status("seq", self.folder, self.parsed, self.manifest,
                                          lambda index, entry: True, materialize=True)
            self.assertEqual(first["boxes"][0]["status"], "done")
            self.assertIn("video", first["boxes"][0])
            self.assertTrue(first.get("partial_video_building"))
            self.assertNotIn("partial_video", first)
            self.assertFalse(first.get("preview_video_building"))
            self.assertTrue(started.wait(5), "background partial video build should start")

            # SEQUENCE_LOCK is an RLock, so acquire from a separate thread to prove it is free during encode.
            lock_free = []

            def probe_lock():
                acquired = nodes.SEQUENCE_LOCK.acquire(blocking=False)
                if acquired:
                    nodes.SEQUENCE_LOCK.release()
                lock_free.append(acquired)

            probe = threading.Thread(target=probe_lock)
            probe.start()
            probe.join(5)
            self.assertEqual(lock_free, [True], "SEQUENCE_LOCK must not be held during partial video encode")

            release.set()
            nodes.wait_full_video(self.folder, 30)

        self.assertEqual(notified, ["seq"])
        after = timeline_node._status("seq", self.folder, self.parsed, store.load_manifest(self.folder),
                                      lambda index, entry: True, materialize=True)
        self.assertFalse(after.get("partial_video_building"))
        self.assertEqual(after["partial_video"]["file"]["filename"], "seq_partial.mp4")
        self.assertEqual(after["partial_video"]["rendered"], 2)

    def test_concurrent_status_calls_deduplicate_and_errors_clear_inflight(self):
        self.keep()
        started = threading.Event()
        release = threading.Event()
        calls = []
        real_build = media.build_full_video

        def slow_build(*args, **kwargs):
            calls.append(args)
            started.set()
            release.wait(10)
            return real_build(*args, **kwargs)

        with mock.patch.object(media, "build_full_video", side_effect=slow_build):
            s1 = timeline_node._status("seq", self.folder, self.parsed, self.manifest,
                                       lambda index, entry: True, materialize=True)
            self.assertTrue(started.wait(5))
            results = []
            threads = [
                threading.Thread(
                    target=lambda: results.append(
                        timeline_node._status("seq", self.folder, self.parsed, self.manifest,
                                              lambda index, entry: True, materialize=True)
                    )
                )
                for _ in range(3)
            ]
            for t in threads:
                t.start()
            for t in threads:
                t.join(5)
            self.assertTrue(s1.get("partial_video_building"))
            self.assertEqual(len(results), 3)
            for item in results:
                self.assertTrue(item.get("partial_video_building"))
                self.assertEqual(item["boxes"][0]["status"], "done")
            self.assertEqual(len(calls), 1, "concurrent status calls must deduplicate into one build")
            release.set()
            nodes.wait_full_video(self.folder, 30)

        # Now force a failure on a fresh folder and verify in-flight state clears and does not deadlock.
        bad_folder = tempfile.mkdtemp(prefix="h3c-partial-err-")
        self.addCleanup(lambda: (nodes.wait_full_video(bad_folder, 30), shutil.rmtree(bad_folder, ignore_errors=True)))
        seg = {"index": 1, "stem": store.stem(1), "frames": 22, "context_frames": 0,
               "audio_sample_rate": RATE, "timeline": {"box": "a"},
               "video": {"file": f"{store.stem(1)}.mp4", "frames": 22, "fps": 24,
                         "width": SEGMENT_SIZE, "height": SEGMENT_SIZE}}
        media.write_segment_video(os.path.join(bad_folder, seg["video"]["file"]),
                                  coded(22, 0, SEGMENT_SIZE), 24, 16)
        store.save_segment(bad_folder, seg, torch.zeros(1, 1, 1, 1, 1), torch.zeros(1, 1, 1, 1),
                           torch.full((1, 22 * RATE // 24), 0.1))
        bad_manifest = {"segments": [seg]}
        store.write_manifest(bad_folder, bad_manifest)
        partial_video.keep_source(bad_folder, "seq", "video1", {"video1": coded(60, 1, SOURCE_SIZE)},
                                  {}, SOURCE_SIZE, SOURCE_SIZE, lambda n: n)
        bad_manifest = store.load_manifest(bad_folder)

        fail_calls = []
        with mock.patch.object(media, "build_full_video", side_effect=lambda *a, **kw: (fail_calls.append(a), (_ for _ in ()).throw(RuntimeError("encoder boom")))[1]):
            first = timeline_node._status("seq", bad_folder, self.parsed, bad_manifest,
                                          lambda index, entry: True, materialize=True)
            self.assertTrue(first.get("partial_video_building"))
            nodes.wait_full_video(bad_folder, 30)
            self.assertFalse(partial_video.state(bad_folder)["building"])
            after = timeline_node._status("seq", bad_folder, self.parsed, store.load_manifest(bad_folder),
                                          lambda index, entry: True, materialize=True)
            self.assertFalse(after.get("partial_video_building"))
            self.assertIn("encoder boom", after.get("export_error", ""))
            partial_fail_calls = [args for args in fail_calls if "_partial" in os.path.basename(str(args[0]))]
            self.assertEqual(len(partial_fail_calls), 1, "same failing fingerprint must not loop forever")
            nodes.wait_full_video(bad_folder, 30)

    def test_contiguous_unrendered_source_windows_coalesce_with_exact_frames_and_audio(self):
        # 34 boxes: b001 rendered (22 frames), b002..b034 unrendered (17 frames each = 561 frames, total 583).
        boxes = [box("b001", 22)] + [box(f"b{i:03d}", 17) for i in range(2, 35)]
        parsed = parse(boxes, video_slices=["video1"])
        folder = tempfile.mkdtemp(prefix="h3c-partial-coalesce-")
        self.addCleanup(lambda: (nodes.wait_full_video(folder, 30), shutil.rmtree(folder, ignore_errors=True)))
        seg1 = {"index": 1, "stem": store.stem(1), "frames": 22, "context_frames": 0,
                "audio_sample_rate": RATE, "timeline": {"box": "b001"},
                "video": {"file": f"{store.stem(1)}.mp4", "frames": 22, "fps": 24,
                          "width": SEGMENT_SIZE, "height": SEGMENT_SIZE}}
        media.write_segment_video(os.path.join(folder, seg1["video"]["file"]),
                                  coded(22, 0, SEGMENT_SIZE), 24, 16)
        store.save_segment(folder, seg1, torch.zeros(1, 1, 1, 1, 1), torch.zeros(1, 1, 1, 1),
                           torch.full((1, 22 * RATE // 24), 0.1))
        manifest = {"segments": [seg1]}
        store.write_manifest(folder, manifest)
        total_frames = 22 + 33 * 17
        source_samples = total_frames * RATE // 24
        source_wave = torch.linspace(0.15, 0.85, source_samples).unsqueeze(0).unsqueeze(0)
        partial_video.keep_source(folder, "seq", "video1", {"video1": coded(total_frames, 1, SOURCE_SIZE)},
                                  {"video_audio1": {"waveform": source_wave, "sample_rate": RATE}},
                                  SOURCE_SIZE, SOURCE_SIZE, lambda n: n)
        manifest = store.load_manifest(folder)

        captured_windows = []
        captured_audio = []
        real_build = media.build_full_video

        def spy_build(path, videos, audio, crf, size=None, **kw):
            captured_windows.append(list(videos))
            captured_audio.append(audio)
            return real_build(path, videos, audio, crf, size=size, **kw)

        with mock.patch.object(media, "build_full_video", side_effect=spy_build):
            record, note = partial_video.build(folder, "seq", parsed, manifest, {0}, [], 16)

        self.assertEqual(note, "")
        self.assertIsNotNone(record)
        self.assertEqual(len(captured_windows), 1)
        windows = captured_windows[0]
        self.assertEqual(len(windows), 2, f"expected 1 rendered + 1 coalesced source window, got {len(windows)}")
        self.assertEqual(os.path.basename(windows[0][0]), "seg_0001.mp4")
        self.assertEqual(windows[0][1:], (0, 22))
        self.assertEqual(os.path.basename(windows[1][0]), "seq_source.mp4")
        self.assertEqual(windows[1][1:], (22, 561))

        size, labels = decoded(os.path.join(folder, record["file"]))
        self.assertEqual(size, (SOURCE_SIZE, SOURCE_SIZE))
        self.assertEqual(len(labels), total_frames)
        self.assertEqual(labels, [(0, i) for i in range(22)] + [(1, (22 + i) % 128) for i in range(561)])

        # Verify audio alignment and sample count match source frames exactly.
        out_wave, out_rate = captured_audio[0]
        self.assertEqual(out_rate, RATE)
        self.assertEqual(out_wave.shape[-1], round(total_frames * RATE / 24))
        for frame in (30, 200, 500):
            sample = frame * RATE // 24
            self.assertAlmostEqual(out_wave[0, sample].item(), source_wave[0, 0, sample].item(), places=5)

    def test_coalescing_keeps_seams_aligned_after_unrendered_gaps(self):
        # [unrendered, unrendered, rendered_c, rendered_d_with_overlap, unrendered, unrendered]
        parsed = parse([box("a", 22), box("b", 17), box("c", 22, cut=True), box("d", 17), box("e", 17), box("f", 17)],
                       video_slices=["video1"])
        self.keep(frames=120)
        c = self.segment(3, "c", 22, 0, 0, 0.1)
        d = self.segment(4, "d", 22, 5, 2, 0.3)
        ov_file = "seg_0004_overlap.mp4"
        media.write_segment_video(os.path.join(self.folder, ov_file), coded(5, 0, SEGMENT_SIZE), 24, 16)
        d["video"]["overlap"] = {"file": ov_file, "frames": 5, "fps": 24, "color_space": "sRGB"}
        manifest = {"segments": [c, d], "source": self.manifest["source"]}
        captured = []
        with mock.patch.object(media, "build_full_video",
                               side_effect=lambda path, videos, audio, crf, size=None, **kw: (captured.append((videos, kw)), (path, ""))[1]):
            record, note = partial_video.build(self.folder, "seq", parsed, manifest, {2, 3}, [], 16)
        self.assertEqual(note, "")
        self.assertIsNotNone(record)
        videos, kw = captured[0]
        self.assertEqual([(os.path.basename(p), s, n) for p, s, n in videos], [
            ("seq_source.mp4", 0, 39),
            ("seg_0003.mp4", 0, 22),
            ("seg_0004.mp4", 0, 17),
            ("seq_source.mp4", 78, 34),
        ])
        self.assertEqual(len(kw["seams"]), len(videos))
        self.assertIsNone(kw["seams"][0])
        self.assertIsNone(kw["seams"][1])
        self.assertEqual(os.path.basename(kw["seams"][2]["overlap"]), ov_file)
        self.assertIsNone(kw["seams"][3])

    def test_stale_build_does_not_overwrite_existing_partial_video_or_leave_staged_files(self):
        # Start with only box a rendered and build fp0 into seq_partial.mp4.
        self.keep()
        seg_a = self.manifest["segments"][0]
        seg_c = self.manifest["segments"][1]
        self.manifest["segments"] = [seg_a]
        store.write_manifest(self.folder, self.manifest)
        fp0_record, note = partial_video.build(self.folder, "seq", self.parsed, self.manifest, {0}, [], 16)
        self.assertEqual(note, "")
        partial_path = os.path.join(self.folder, fp0_record["file"])
        with open(partial_path, "rb") as f:
            orig_bytes = f.read()

        # Add box c (fp1) and start a background build that pauses before returning.
        manifest_fp1 = store.load_manifest(self.folder)
        manifest_fp1["segments"] = [seg_a, seg_c]
        store.write_manifest(self.folder, manifest_fp1)
        started = threading.Event()
        release = threading.Event()
        real_build = media.build_full_video

        def slow_build(*args, **kwargs):
            started.set()
            release.wait(10)
            return real_build(*args, **kwargs)

        with mock.patch.object(media, "build_full_video", side_effect=slow_build):
            status = timeline_node._status("seq", self.folder, self.parsed, manifest_fp1,
                                           lambda index, entry: True, materialize=True)
            self.assertTrue(status.get("partial_video_building"))
            self.assertTrue(started.wait(5))

            # Revert manifest on disk back to fp0 while fp1 is encoding, so fp1 is stale on commit.
            reverted = store.load_manifest(self.folder)
            reverted["segments"] = [seg_a]
            store.write_manifest(self.folder, reverted)

            release.set()
            nodes.wait_full_video(self.folder, 30)

        with open(partial_path, "rb") as f:
            after_bytes = f.read()
        self.assertEqual(after_bytes, orig_bytes, "stale build must not overwrite existing seq_partial.mp4")
        self.assertEqual(store.load_manifest(self.folder)["partial_video"], fp0_record)
        leftovers = [f for f in os.listdir(self.folder) if "_partial_stage_" in f or f.endswith(".tmp.mp4")]
        self.assertEqual(leftovers, [], f"unexpected leftover staged/tmp files: {leftovers}")

    def test_newer_signature_chains_automatically_while_stale_build_is_inflight(self):
        # Box a rendered (fp1); while fp1 encodes, box b renders (fp2) and a status call arrives.
        self.keep()
        seg_a = self.manifest["segments"][0]
        self.manifest["segments"] = [seg_a]
        store.write_manifest(self.folder, self.manifest)

        started_first = threading.Event()
        release_first = threading.Event()
        call_count = 0
        real_build = media.build_full_video

        def gated_build(*args, **kwargs):
            nonlocal call_count
            call_count += 1
            if call_count == 1:
                started_first.set()
                release_first.wait(10)
            return real_build(*args, **kwargs)

        with mock.patch.object(media, "build_full_video", side_effect=gated_build):
            s1 = timeline_node._status("seq", self.folder, self.parsed, store.load_manifest(self.folder),
                                       lambda index, entry: True, materialize=True)
            self.assertTrue(s1.get("partial_video_building"))
            self.assertTrue(started_first.wait(5))

            # Save box b (fp2) while fp1 is still encoding, then issue a status call for fp2.
            seg_b = self.segment(2, "b", 22, 5, 2, 0.4)
            latest = store.load_manifest(self.folder)
            latest["segments"] = [seg_a, seg_b]
            store.write_manifest(self.folder, latest)
            s2 = timeline_node._status("seq", self.folder, self.parsed, latest,
                                       lambda index, entry: True, materialize=True)
            self.assertTrue(s2.get("partial_video_building"))

            # Release fp1; worker must discard fp1 and automatically chain fp2 before wait_full_video returns.
            release_first.set()
            nodes.wait_full_video(self.folder, 30)

        self.assertEqual(call_count, 2, "fp2 should automatically run after fp1 finishes")
        self.assertFalse(partial_video.state(self.folder)["building"])
        saved = store.load_manifest(self.folder).get("partial_video")
        self.assertIsNotNone(saved)
        self.assertEqual((saved["rendered"], saved["boxes"]), (2, 3))
        self.assertEqual(saved["file"], "seq_partial.mp4")
        _, labels = decoded(os.path.join(self.folder, saved["file"]))
        self.assertEqual(labels, [(0, i) for i in range(22)] + [(2, i) for i in range(17)]
                         + [(1, 39 + i) for i in range(17)])
        leftovers = [f for f in os.listdir(self.folder) if "_partial_stage_" in f or f.endswith(".tmp.mp4")]
        self.assertEqual(leftovers, [], f"unexpected leftover staged/tmp files: {leftovers}")

    def test_partial_video_stamps_and_passes_adjacent_overlap_seams(self):
        self.keep()
        parsed = parse([box("a", 22), box("b", 17), box("c", 17)], video_slices=["video1"])
        a = self.segment(1, "a", 22, 0, 0, 0.1)
        b = self.segment(2, "b", 22, 5, 0, 0.1)
        ov_file = "seg_0002_overlap.mp4"
        media.write_segment_video(os.path.join(self.folder, ov_file), coded(5, 0, SEGMENT_SIZE), 24, 16)
        b["video"]["overlap"] = {"file": ov_file, "frames": 5, "fps": 24, "color_space": "sRGB"}
        manifest = {"segments": [a, b], "source": self.manifest["source"]}
        captured = []
        with mock.patch.object(media, "build_full_video",
                               side_effect=lambda path, videos, audio, crf, size=None, **kw: (captured.append(kw), (path, ""))[1]):
            record, note = partial_video.build(self.folder, "seq", parsed, manifest, {0, 1}, [], 16)
        self.assertEqual(note, "")
        self.assertIsNotNone(record)
        self.assertEqual(len(captured), 1)
        self.assertIn("seams", captured[0])
        self.assertIsNone(captured[0]["seams"][0])
        self.assertEqual(os.path.basename(captured[0]["seams"][1]["overlap"]), ov_file)


if __name__ == "__main__":
    unittest.main()
