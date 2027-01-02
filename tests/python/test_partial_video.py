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
        with mock.patch.object(media, "build_full_video", wraps=media.build_full_video) as encode:
            self.build()
        encode.assert_called_once()
        return encode.call_args.args[2]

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
        unbuilt = timeline_node._status("seq", self.folder, self.parsed, self.manifest, lambda index, entry: True)
        self.assertNotIn("partial_video", unbuilt, "only a materializing status builds it")
        self.assertTrue(unbuilt["video_export"]["can_build"])
        self.assertFalse(unbuilt["video_export"]["ready"])
        status = timeline_node._status("seq", self.folder, self.parsed, self.manifest,
                                       lambda index, entry: True, materialize=True)
        self.assertEqual(status["partial_video"]["rendered"], 2)
        self.assertEqual(status["partial_video"]["boxes"], 3)
        self.assertEqual(status["partial_video"]["file"]["filename"], "seq_partial.mp4")
        self.assertFalse(status.get("partial_video_building"))
        self.assertNotIn("export_error", status)
        cached = timeline_node._status("seq", self.folder, self.parsed, self.manifest, lambda index, entry: True)
        self.assertEqual(cached["partial_video"]["file"]["filename"], "seq_partial.mp4")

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
        with mock.patch.object(media, "build_full_video", wraps=media.build_full_video) as encode:
            record, note = partial_video.build(self.folder, "seq", parsed, manifest, {2, 3}, [], 16)
        self.assertEqual(note, "")
        self.assertIsNotNone(record)
        encode.assert_called_once()
        videos, kw = encode.call_args.args[1], encode.call_args.kwargs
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

    def test_partial_video_stamps_and_passes_adjacent_overlap_seams(self):
        self.keep()
        parsed = parse([box("a", 22), box("b", 17), box("c", 17)], video_slices=["video1"])
        a = self.segment(1, "a", 22, 0, 0, 0.1)
        b = self.segment(2, "b", 22, 5, 0, 0.1)
        ov_file = "seg_0002_overlap.mp4"
        media.write_segment_video(os.path.join(self.folder, ov_file), coded(5, 0, SEGMENT_SIZE), 24, 16)
        b["video"]["overlap"] = {"file": ov_file, "frames": 5, "fps": 24, "color_space": "sRGB"}
        manifest = {"segments": [a, b], "source": self.manifest["source"]}
        with mock.patch.object(media, "build_full_video", wraps=media.build_full_video) as encode:
            record, note = partial_video.build(self.folder, "seq", parsed, manifest, {0, 1}, [], 16)
        self.assertEqual(note, "")
        self.assertIsNotNone(record)
        encode.assert_called_once()
        seams = encode.call_args.kwargs["seams"]
        self.assertIsNone(seams[0])
        self.assertEqual(os.path.basename(seams[1]["overlap"]), ov_file)

    def test_start_build_runs_asynchronously_without_holding_sequence_lock(self):
        from h3_continuity import nodes
        self.keep()
        captured = []
        orig_build = media.build_full_video

        def spy_build(*args, **kwargs):
            captured.append({"seams": kwargs.get("seams"), "preset": kwargs.get("preset")})
            return orig_build(*args, **kwargs)

        with mock.patch.object(media, "build_full_video", side_effect=spy_build):
            record, building, note = partial_video.start_build(
                self.folder, "seq", self.parsed, self.manifest, {0, 2}, [], 16,
                blend_seams=False, preset="veryfast",
            )
            self.assertEqual(note, "")
            self.assertTrue(building or record is not None)
            nodes.wait_full_video(self.folder, 30)

        self.assertEqual(len(captured), 1)
        self.assertIsNone(captured[0]["seams"])
        self.assertEqual(captured[0]["preset"], "veryfast")
        current = partial_video.current(self.folder, self.parsed, store.load_manifest(self.folder), {0, 2}, [], blend_seams=False)
        self.assertIsNotNone(current)
        self.assertEqual(current["file"], "seq_partial.mp4")

    def test_start_build_discards_result_when_manifest_changes_mid_build(self):
        from h3_continuity import nodes
        self.keep()
        orig_build = media.build_full_video

        def mutate_then_build(*args, **kwargs):
            latest = store.load_manifest(self.folder)
            latest["segments"][0]["description"] = "mutated during partial build"
            store.write_manifest(self.folder, latest)
            return orig_build(*args, **kwargs)

        with mock.patch.object(media, "build_full_video", side_effect=mutate_then_build):
            partial_video.start_build(self.folder, "seq", self.parsed, self.manifest, {0, 2}, [], 16,
                                      blend_seams=False, preset="veryfast")
            nodes.wait_full_video(self.folder, 30)

        self.assertNotIn("partial_video", store.load_manifest(self.folder))

    def test_cut_transitions_invalidate_partial_video_cache(self):
        self.keep(frames=70)
        boxes = [box("a", 22), box("b", 22, cut=True), box("c", 22, cut=True)]
        self.parsed = parse(boxes, video_slices=["video1"])
        base, note = self.build()
        self.assertEqual(note, "")
        self.assertIsNotNone(base)

        # A bypassed transition must keep the exact same fingerprint and reuse the cached partial video.
        self.parsed = parse(
            boxes,
            video_slices=["video1"],
            requires=["cut-transitions-1"],
            cut_transitions=[{"before": "b", "type": "cross_dissolve", "frames": 8, "bypass": True}],
        )
        with mock.patch.object(media, "build_full_video") as rebuilt:
            reused, note = self.build()
        self.assertEqual(note, "")
        self.assertEqual(reused, base)
        rebuilt.assert_not_called()

        # Activating a transition invalidates `current` and triggers a rebuild with a new fingerprint.
        self.parsed = parse(
            boxes,
            video_slices=["video1"],
            requires=["cut-transitions-1"],
            cut_transitions=[{"before": "b", "type": "cross_dissolve", "frames": 8}],
        )
        self.assertIsNone(partial_video.current(self.folder, self.parsed, self.manifest, {0, 2}, [], blend_seams=True))
        active, note = self.build()
        self.assertEqual(note, "")
        self.assertNotEqual(active["sources"], base["sources"])
        self.assertEqual(
            partial_video.current(self.folder, self.parsed, self.manifest, {0, 2}, [], blend_seams=True),
            active,
        )

        # Editing the transition parameters invalidates again.
        self.parsed = parse(
            boxes,
            video_slices=["video1"],
            requires=["cut-transitions-1"],
            cut_transitions=[{"before": "b", "type": "cross_dissolve", "frames": 12, "audio_offset": -4}],
        )
        edited, note = self.build()
        self.assertEqual(note, "")
        self.assertNotEqual(edited["sources"], active["sources"])
        self.assertNotEqual(edited["sources"], base["sources"])

        # Bypassing the transition restores the baseline fingerprint.
        self.parsed = parse(
            boxes,
            video_slices=["video1"],
            requires=["cut-transitions-1"],
            cut_transitions=[{"before": "b", "type": "cross_dissolve", "frames": 12, "audio_offset": -4, "bypass": True}],
        )
        _, _, _, bypassed_fp, _ = partial_video._prepare(self.folder, self.parsed, self.manifest, {0, 2}, [], blend_seams=True)
        self.assertEqual(bypassed_fp, base["sources"])

    def test_visual_cut_transitions_split_unrendered_windows_and_pass_transitions(self):
        boxes = [
            box("a", 22),
            box("b", 22, cut=True),
            box("c", 22, cut=True),
            box("d", 22, cut=True),
            box("e", 22, cut=True),
            box("f", 22, cut=True),
            box("g", 22, cut=True),
        ]
        self.parsed = parse(
            boxes,
            video_slices=["video1"],
            requires=["cut-transitions-1"],
            cut_transitions=[
                {"before": "c", "type": "dip_to_black", "frames": 6},
                {"before": "e", "type": "wipe", "frames": 6, "direction": "right"},
            ],
        )
        self.keep(frames=156)
        with mock.patch.object(media, "build_full_video", wraps=media.build_full_video) as encode:
            record, note = self.build(done={0})
        self.assertEqual(note, "")
        self.assertIsNotNone(record)
        encode.assert_called_once()
        videos = encode.call_args.args[1]
        kw = encode.call_args.kwargs
        # Clips immediately before/after active transitions (b, c, d, e) stay unmerged; non-adjacent f + g coalesce.
        self.assertEqual([(os.path.basename(p), s, n) for p, s, n in videos], [
            ("seg_0001.mp4", 0, 22),
            ("seq_source.mp4", 22, 22),
            ("seq_source.mp4", 44, 22),
            ("seq_source.mp4", 66, 22),
            ("seq_source.mp4", 88, 22),
            ("seq_source.mp4", 110, 44),
        ])
        self.assertEqual(kw["transitions"], [
            None,
            None,
            {"type": "dip_to_black", "frames": 6, "direction": "left"},
            None,
            {"type": "wipe", "frames": 6, "direction": "right"},
            None,
        ])
        out_path = os.path.join(self.folder, record["file"])
        with av.open(out_path) as container:
            total_out = sum(1 for _ in container.decode(container.streams.video[0]))
        self.assertEqual(total_out, 22 * 7)
        # Midpoint of dip_to_black between b (22..43) and c (44..65) is noticeably darker than unblended source frames.
        frames = media.read_frames(out_path, [30, 43, 44])
        self.assertLess(frames[43].mean(), frames[30].mean() * 0.6)
        self.assertLess(frames[44].mean(), frames[30].mean() * 0.6)

    def test_bypassed_cut_transitions_preserve_unrendered_coalescing(self):
        boxes = [box("a", 22), box("b", 22, cut=True), box("c", 22, cut=True)]
        self.parsed = parse(
            boxes,
            video_slices=["video1"],
            requires=["cut-transitions-1"],
            cut_transitions=[{
                "before": "c",
                "type": "cross_dissolve",
                "frames": 8,
                "audio_offset": -4,
                "audio_crossfade": 4,
                "bypass": True,
            }],
        )
        self.keep(frames=70)
        with mock.patch.object(media, "build_full_video", wraps=media.build_full_video) as encode, \
                mock.patch.object(media, "assemble_entry_audio", wraps=media.assemble_entry_audio) as assemble:
            record, note = self.build(done={0})
        self.assertEqual(note, "")
        self.assertIsNotNone(record)
        encode.assert_called_once()
        videos, kw = encode.call_args.args[1], encode.call_args.kwargs
        self.assertEqual([(os.path.basename(p), s, n) for p, s, n in videos], [
            ("seg_0001.mp4", 0, 22),
            ("seq_source.mp4", 22, 44),
        ])
        self.assertNotIn("transitions", kw)
        assemble.assert_called_once()
        self.assertNotIn("cut_audio", assemble.call_args.kwargs)
        self.assertEqual(len(assemble.call_args.args[0]), 2)

    def test_audio_cut_transitions_preserve_source_handles_for_j_and_l_cuts(self):
        boxes = [box("a", 22), box("b", 22, cut=True), box("c", 22, cut=True)]
        self.parsed = parse(
            boxes,
            video_slices=["video1"],
            requires=["cut-transitions-1"],
            cut_transitions=[
                {"before": "b", "type": "none", "frames": 0, "audio_offset": -6, "audio_crossfade": 0},
                {"before": "c", "type": "none", "frames": 0, "audio_offset": 6, "audio_crossfade": 0},
            ],
        )
        # Rendered segment c is 22 frames (context=0) to match box("c", 22, cut=True).
        self.manifest["segments"][1] = self.segment(3, "c", 22, 0, 2, 0.3)
        store.write_manifest(self.folder, self.manifest)
        # Distinct source audio levels: head handle (0..22)=0.8, b (22..44)=0.2, tail handle (44..70)=0.7.
        total_samples = 70 * RATE // 24
        source_wave = torch.zeros(1, 1, total_samples)
        s22 = 22 * RATE // 24
        s44 = 44 * RATE // 24
        source_wave[:, :, :s22] = 0.8
        source_wave[:, :, s22:s44] = 0.2
        source_wave[:, :, s44:] = 0.7
        partial_video.keep_source(
            self.folder, "seq", "video1", {"video1": coded(70, 1, SOURCE_SIZE)},
            {"video_audio1": {"waveform": source_wave, "sample_rate": RATE}},
            SOURCE_SIZE, SOURCE_SIZE, lambda n: n,
        )
        self.manifest["source"] = store.load_manifest(self.folder)["source"]

        with mock.patch.object(media, "assemble_entry_audio", wraps=media.assemble_entry_audio) as assemble, \
                mock.patch.object(media, "build_full_video", wraps=media.build_full_video) as encode:
            record, note = self.build(done={0, 2})
        self.assertEqual(note, "")
        self.assertIsNotNone(record)
        assemble.assert_called_once()
        pieces = assemble.call_args.args[0]
        self.assertEqual(assemble.call_args.kwargs.get("cut_audio"), [
            None,
            {"offset_frames": -6, "crossfade_frames": 0},
            {"offset_frames": 6, "crossfade_frames": 0},
        ])
        # Unrendered piece b must carry unsliced source waveform with first=22, count=22.
        self.assertIsNone(pieces[1][0])
        self.assertEqual((pieces[1][1], pieces[1][2]), (22, 22))
        self.assertEqual(pieces[1][4].shape[-1], total_samples)
        # Visual transitions were not active, so `transitions` is omitted.
        self.assertNotIn("transitions", encode.call_args.kwargs)

        out_wave, out_rate = encode.call_args.args[2]
        self.assertEqual(out_rate, RATE)
        self.assertEqual(out_wave.shape[-1], round(66 * RATE / 24))
        # Frame 10: a's own audio (0.1)
        self.assertAlmostEqual(out_wave[0, 10 * RATE // 24].item(), 0.1, places=4)
        # Frame 19: inside J-cut window (16..22), plays b's real head handle from source (0.8)
        self.assertAlmostEqual(out_wave[0, 19 * RATE // 24].item(), 0.8, places=4)
        # Frame 30: b's own audio (0.2)
        self.assertAlmostEqual(out_wave[0, 30 * RATE // 24].item(), 0.2, places=4)
        # Frame 47: inside L-cut window (44..50), plays b's real tail handle from source (0.7)
        self.assertAlmostEqual(out_wave[0, 47 * RATE // 24].item(), 0.7, places=4)
        # Frame 58: c's own audio (0.3)
        self.assertAlmostEqual(out_wave[0, 58 * RATE // 24].item(), 0.3, places=4)

    def test_audio_cut_transitions_split_unrendered_audio_runs_only_at_active_cuts(self):
        boxes = [
            box("a", 22),
            box("b", 22, cut=True),
            box("c", 22, cut=True),
            box("d", 22, cut=True),
            box("e", 22, cut=True),
        ]
        self.parsed = parse(
            boxes,
            video_slices=["video1"],
            requires=["cut-transitions-1"],
            cut_transitions=[
                {"before": "c", "type": "none", "frames": 0, "audio_offset": 0, "audio_crossfade": 4},
            ],
        )
        # Use a loud source level (0.9) vs rendered clip a (0.1) to detect any spurious 100 ms pre-roll bleed.
        self.keep(frames=112, sound=0.9)
        with mock.patch.object(media, "assemble_entry_audio", wraps=media.assemble_entry_audio) as assemble, \
                mock.patch.object(media, "build_full_video", wraps=media.build_full_video) as encode:
            record, note = self.build(done={0})
        self.assertEqual(note, "")
        self.assertIsNotNone(record)
        assemble.assert_called_once()
        pieces = assemble.call_args.args[0]
        # Clips immediately before/after the active audio cut (b and c) stay unmerged; non-adjacent d + e coalesce.
        # Non-cut unrendered runs (b and d+e) slice off pre-roll head (first=0) while incoming cut run c keeps first=44.
        self.assertEqual([(p[0] is not None, p[1], p[2]) for p in pieces], [
            (True, 0, 22),
            (False, 0, 22),
            (False, 44, 22),
            (False, 0, 44),
        ])
        self.assertEqual(assemble.call_args.kwargs.get("cut_audio"), [
            None,
            None,
            {"offset_frames": 0, "crossfade_frames": 4},
            None,
        ])
        # Tail of rendered clip a (frames 20..21) must stay at 0.1 with no source pre-roll bleed from b (0.9).
        out_wave, out_rate = encode.call_args.args[2]
        self.assertEqual(out_rate, RATE)
        for frame in (20, 21):
            self.assertAlmostEqual(out_wave[0, frame * RATE // 24].item(), 0.1, places=4)
        # Video has no active visual transitions, so b + c + d + e still coalesce into one window.
        videos = encode.call_args.args[1]
        self.assertEqual([(os.path.basename(p), s, n) for p, s, n in videos], [
            ("seg_0001.mp4", 0, 22),
            ("seq_source.mp4", 22, 88),
        ])
        self.assertNotIn("transitions", encode.call_args.kwargs)

    def test_active_bridge_suppresses_audio_only_cut_transition(self):
        boxes = [box("a", 22), box("b", 22, cut=True), box("c", 22, cut=True)]
        self.keep(frames=70)
        # Active AI bridge on cut into b suppresses audio-only cut_audio on b.
        self.parsed = parse(
            boxes,
            video_slices=["video1"],
            requires=["cut-transitions-1"],
            bridges=[{"before": "b", "frames": 12, "prompt": "smooth bridge"}],
            cut_transitions=[
                {"before": "b", "type": "none", "frames": 0, "audio_offset": -4, "audio_crossfade": 2},
            ],
        )
        with mock.patch.object(media, "assemble_entry_audio", wraps=media.assemble_entry_audio) as assemble:
            record, note = self.build(done={0})
        self.assertEqual(note, "")
        self.assertIsNotNone(record)
        assemble.assert_called_once()
        self.assertNotIn("cut_audio", assemble.call_args.kwargs)

        # Bypassing the bridge invalidates the cache and re-enables cut_audio on b.
        self.parsed = parse(
            boxes,
            video_slices=["video1"],
            requires=["cut-transitions-1"],
            bridges=[{"before": "b", "frames": 12, "prompt": "smooth bridge", "bypass": True}],
            cut_transitions=[
                {"before": "b", "type": "none", "frames": 0, "audio_offset": -4, "audio_crossfade": 2},
            ],
        )
        with mock.patch.object(media, "assemble_entry_audio", wraps=media.assemble_entry_audio) as assemble:
            record2, note = self.build(done={0})
        self.assertEqual(note, "")
        self.assertIsNotNone(record2)
        self.assertNotEqual(record2["sources"], record["sources"])
        assemble.assert_called_once()
        self.assertEqual(assemble.call_args.kwargs.get("cut_audio"), [
            None,
            {"offset_frames": -4, "crossfade_frames": 2},
            None,
        ])

    def test_stacked_clip_with_trim_head_handle_and_mixed_fps_with_cut_transitions(self):
        # Box a (unrendered 24fps source, 22f) -> Box b (rendered stacked clip at 48fps with 8f baked head handle, 22f played).
        boxes = [box("a", 22), box("b", 22, cut=True)]
        self.parsed = parse(
            boxes,
            video_slices=["video1"],
            requires=["cut-transitions-1"],
            cut_transitions=[
                {"before": "b", "type": "dip_to_black", "frames": 6, "audio_offset": -6, "audio_crossfade": 0},
            ],
        )
        head_handle = 8
        played = 22
        tail_handle = 4
        total_baked = head_handle + played + tail_handle
        stack_fps = 48
        stack_entry = {
            "index": 2,
            "stem": store.stem(2),
            "stack": True,
            "frames": played,
            "context_frames": 0,
            "played": played,
            "trim_head_handle": head_handle,
            "trim_tail_handle": tail_handle,
            "audio_sample_rate": RATE,
            "timeline": {"box": "b"},
            "video": {
                "file": f"{store.stem(2)}.mp4",
                "frames": total_baked * 2,
                "fps": stack_fps,
                "width": SEGMENT_SIZE,
                "height": SEGMENT_SIZE,
            },
        }
        media.write_segment_video(
            os.path.join(self.folder, stack_entry["video"]["file"]),
            coded(total_baked * 2, 2, SEGMENT_SIZE),
            stack_fps,
            16,
        )
        stack_wave = torch.zeros(1, total_baked * RATE // 24)
        s_head = head_handle * RATE // 24
        s_body_end = (head_handle + played) * RATE // 24
        stack_wave[:, :s_head] = 0.85
        stack_wave[:, s_head:s_body_end] = 0.35
        stack_wave[:, s_body_end:] = 0.65
        store.save_segment(
            self.folder, stack_entry, torch.zeros(1, 1, 1, 1, 1), torch.zeros(1, 1, 1, 1), stack_wave
        )
        self.manifest = {"segments": [stack_entry]}
        store.write_manifest(self.folder, self.manifest)
        self.keep(frames=50, sound=0.2)

        with mock.patch.object(media, "build_full_video", wraps=media.build_full_video) as encode:
            record, note = self.build(done={1})
        self.assertEqual(note, "")
        self.assertIsNotNone(record)
        encode.assert_called_once()
        videos = encode.call_args.args[1]
        self.assertEqual([(os.path.basename(p), s, n) for p, s, n in videos], [
            ("seq_source.mp4", 0, 22),
            ("seg_0002.mp4", head_handle * 2, played * 2),
        ])
        self.assertEqual(encode.call_args.kwargs["transitions"], [
            None,
            {"type": "dip_to_black", "frames": 6, "direction": "left"},
        ])
        out_path = os.path.join(self.folder, record["file"])
        with av.open(out_path) as container:
            stream = container.streams.video[0]
            out_fps = float(stream.average_rate)
            total_out = sum(1 for _ in container.decode(stream))
        # Mixed 24fps source + 48fps stacked clip exports at 48fps (88 frames for 44 timeline frames).
        self.assertAlmostEqual(out_fps, 48.0, places=1)
        self.assertEqual(total_out, 44 * 2)
        frames = media.read_frames(out_path, [10, 43, 44])
        self.assertLess(frames[43].mean(), frames[10].mean() * 0.6)
        self.assertLess(frames[44].mean(), frames[10].mean() * 0.6)

        # J-cut (-6f) pulls stacked clip b's baked trim_head_handle audio (0.85) over a's tail (frames 16..22).
        out_wave, out_rate = encode.call_args.args[2]
        self.assertEqual(out_rate, RATE)
        self.assertEqual(out_wave.shape[-1], round(44 * RATE / 24))
        self.assertAlmostEqual(out_wave[0, 10 * RATE // 24].item(), 0.2, places=4)
        self.assertAlmostEqual(out_wave[0, 19 * RATE // 24].item(), 0.85, places=4)
        self.assertAlmostEqual(out_wave[0, 30 * RATE // 24].item(), 0.35, places=4)

    def test_marked_soundtrack_keeps_visual_transitions_without_cut_audio(self):
        boxes = [box("a", 22), box("b", 22, cut=True), box("c", 22, cut=True)]
        self.parsed = parse(
            boxes,
            video_slices=["video1"],
            requires=["cut-transitions-1"],
            cut_transitions=[
                {"before": "b", "type": "cross_dissolve", "frames": 6, "audio_offset": -4},
            ],
        )
        self.keep(frames=70)
        ramp = (torch.zeros(1, round(66 * RATE / 24)), RATE)
        with mock.patch.object(audio_tracks, "soundtrack_sources", return_value=[["clip"]]), \
                mock.patch.object(audio_tracks, "soundtrack_audio", return_value=ramp), \
                mock.patch.object(media, "assemble_entry_audio") as assemble, \
                mock.patch.object(media, "build_full_video", wraps=media.build_full_video) as encode:
            record, note = self.build(soundtrack=[{"slot": "audio1"}])
        self.assertEqual(note, "")
        self.assertIsNotNone(record)
        assemble.assert_not_called()
        self.assertEqual(encode.call_args.kwargs["transitions"], [
            None,
            {"type": "cross_dissolve", "frames": 6, "direction": "left"},
            None,
        ])


if __name__ == "__main__":
    unittest.main()
