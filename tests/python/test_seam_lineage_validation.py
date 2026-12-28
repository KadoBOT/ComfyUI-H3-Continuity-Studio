"""Unit tests for centralized seam lineage validation, trim-start overlap gating, and lossless packet copy."""

import json
import os
import tempfile
import unittest
from unittest import mock

import torch

from tests.continuity_support import enable_comfy_cpu

enable_comfy_cpu()

from h3_continuity import (  # noqa: E402
    media,
    nodes,
    partial_video,
    stacks,
    store,
    timeline as rules,
    timing,
    track_output,
    tracks,
)
from tests.python.helpers import box, document  # noqa: E402

SIZE = 64
RATE = 24000


def coded(frames, seed=1, size=SIZE):
    g = torch.Generator().manual_seed(seed)
    return torch.rand((frames, size, size, 3), generator=g, dtype=torch.float32)


def _write_segment(
    folder,
    index,
    box_id,
    *,
    frames,
    context=0,
    played=None,
    trim_start_frames=0,
    created="2026-12-01T10:00:00",
    carried_from=None,
    with_overlap=False,
    seed=1,
    stack_id=None,
    base_created=None,
    base_frames=None,
):
    stem = stacks.stem(stack_id) if stack_id else store.stem(index)
    played_f = played if played is not None else frames - context - trim_start_frames
    mp4 = f"{stem}.mp4"
    media.write_segment_video(os.path.join(folder, mp4), coded(played_f, seed, SIZE), 24, 16, None)
    entry = {
        "index": index,
        "stem": stem,
        "frames": frames,
        "context_frames": context,
        "played": played_f,
        "video": {
            "file": mp4,
            "fps": 24,
            "width": SIZE,
            "height": SIZE,
            "frames": played_f,
            "color_space": "sRGB",
            "codec": "H.264",
        },
        "audio_sample_rate": None,
        "created": created,
        "timeline": {"box": box_id, "cut": index == 1, "frames": played_f},
    }
    if trim_start_frames:
        entry["trim_start_frames"] = trim_start_frames
    if carried_from is not None:
        entry["carried_from"] = carried_from
    if stack_id is not None:
        entry["stack"] = stack_id
    if base_created is not None:
        entry["base_created"] = base_created
    if base_frames is not None:
        entry["base_frames"] = base_frames
    if with_overlap:
        ov_file = stem + store.OVERLAP_SUFFIX
        media.write_segment_video(os.path.join(folder, ov_file), coded(4, seed, SIZE), 24, 10, None)
        entry["video"]["overlap"] = {
            "file": ov_file,
            "frames": 4,
            "fps": 24,
            "color_space": "sRGB",
            "codec": "H.264",
        }
    return entry


class SeamLineageValidationTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.folder = self._tmp.name
        self.source_path = os.path.join(self.folder, "source.mp4")
        media.write_segment_video(self.source_path, coded(90, 2, SIZE), 24, 16, None)
        self.source_rec = {"file": "source.mp4", "frames": 90, "fps": 24, "width": SIZE, "height": SIZE}

    def tearDown(self):
        self._tmp.cleanup()

    def _run_all_three_builders(self, prev_entry, curr_entry, *, prev_frames=56, curr_frames=34):
        """Return (full_seam, partial_seam, track_overlap_calls) for the (prev_entry, curr_entry) pair."""
        # 1. Full-video stitcher: nodes._video_seams
        parts = [
            (prev_entry, 0, store.played_frames(prev_entry), False),
            (curr_entry, 0, store.played_frames(curr_entry), False),
        ]
        full_seams = nodes._video_seams(self.folder, parts)

        # 2. Partial-video stitcher: partial_video._encode_partial
        tl_plain = rules.parse(json.dumps(document([
            box("a", prev_frames, "First.", cut=True, exact=True),
            box("b", curr_frames, "Second.", cut=False, exact=True),
        ])))
        found = [
            (prev_entry, 0, store.played_frames(prev_entry)),
            (curr_entry, 0, store.played_frames(curr_entry)),
        ]
        captured_partial = []
        orig_build = media.build_full_video

        def spy_build(*args, **kwargs):
            captured_partial.append(kwargs.get("seams"))
            return orig_build(*args, **kwargs)

        with mock.patch.object(media, "build_full_video", side_effect=spy_build):
            partial_video._encode_partial(
                self.folder, "seq_lineage", tl_plain, self.source_rec, found, 2, "fp_lineage", (), 16, blend_seams=True
            )
        partial_seams = captured_partial[0]
        partial_seam = partial_seams[1] if partial_seams is not None else None

        # 3. Multi-track stitcher: track_output.build (_continuing_pair)
        manifest = store.empty_manifest("seq_lineage")
        manifest["segments"] = [prev_entry, curr_entry]
        b1 = box("a", prev_frames, "First.", cut=True, exact=True, track="v1", start=0)
        b2 = box("b", curr_frames, "Second.", cut=False, exact=True, track="v1", start=prev_frames)
        tl_tracks = rules.parse(json.dumps(document(
            [b1, b2],
            requires=[tracks.FEATURE],
            tracks=[{"id": "v1", "type": "video", "name": "Video 1"}],
        )))
        with mock.patch.object(media, "_decode_overlap", wraps=media._decode_overlap) as spy_overlap:
            track_output.build(self.folder, "seq_lineage", tl_tracks, manifest, 16, quality="master")

        return full_seams[1], partial_seam, spy_overlap.call_count

    def test_mismatched_carried_from_against_raw_predecessor_rejected_by_all_three(self):
        seg1 = _write_segment(self.folder, 1, "a", frames=56, context=0, created="2026-12-01T10:00:00", seed=1)
        seg2 = _write_segment(
            self.folder, 2, "b", frames=56, context=22, played=34,
            created="2026-12-01T10:01:00", carried_from="2026-12-01T09:00:00", with_overlap=True, seed=2,
        )
        full_seam, partial_seam, track_calls = self._run_all_three_builders(seg1, seg2)
        self.assertIsNone(full_seam)
        self.assertIsNone(partial_seam)
        self.assertEqual(track_calls, 0)

    def test_mismatched_carried_from_against_stack_base_created_rejected_by_all_three(self):
        stack1 = _write_segment(
            self.folder, 1, "a", frames=56, context=0, created="2026-12-01T10:05:00",
            stack_id="a", base_created="2026-12-01T10:00:00", base_frames=56, seed=1,
        )
        seg2 = _write_segment(
            self.folder, 2, "b", frames=56, context=22, played=34,
            created="2026-12-01T10:06:00", carried_from="2026-12-01T09:00:00", with_overlap=True, seed=2,
        )
        full_seam, partial_seam, track_calls = self._run_all_three_builders(stack1, seg2)
        self.assertIsNone(full_seam)
        self.assertIsNone(partial_seam)
        self.assertEqual(track_calls, 0)

    def test_matching_carried_from_against_raw_and_tail_intact_stack_accepted_by_all_three(self):
        # Raw predecessor with matching created
        seg1 = _write_segment(self.folder, 1, "a", frames=56, context=0, created="2026-12-01T10:00:00", seed=1)
        seg2 = _write_segment(
            self.folder, 2, "b", frames=56, context=22, played=34,
            created="2026-12-01T10:01:00", carried_from="2026-12-01T10:00:00", with_overlap=True, seed=2,
        )
        full_seam, partial_seam, track_calls = self._run_all_three_builders(seg1, seg2)
        self.assertIsNotNone(full_seam)
        self.assertIsNotNone(partial_seam)
        self.assertEqual(track_calls, 1)

        # Tail-intact stack predecessor with matching base_created
        stack1 = _write_segment(
            self.folder, 1, "a", frames=56, context=0, created="2026-12-01T10:05:00",
            stack_id="a", base_created="2026-12-01T10:00:00", base_frames=56, seed=1,
        )
        full_seam_s, partial_seam_s, track_calls_s = self._run_all_three_builders(stack1, seg2)
        self.assertIsNotNone(full_seam_s)
        self.assertIsNotNone(partial_seam_s)
        self.assertEqual(track_calls_s, 1)

    def test_predecessor_stack_missing_base_created_rejected_by_all_three(self):
        # tail_intact is False -> base_created omitted on stack predecessor.
        stack_broken_tail = _write_segment(
            self.folder, 1, "a", frames=56, context=0, created="2026-12-01T10:05:00",
            stack_id="a", base_created=None, seed=1,
        )
        seg2_with_lineage = _write_segment(
            self.folder, 2, "b", frames=56, context=22, played=34,
            created="2026-12-01T10:06:00", carried_from="2026-12-01T10:00:00", with_overlap=True, seed=2,
        )
        full_seam, partial_seam, track_calls = self._run_all_three_builders(stack_broken_tail, seg2_with_lineage)
        self.assertIsNone(full_seam)
        self.assertIsNone(partial_seam)
        self.assertEqual(track_calls, 0)

        # Even legacy entries without carried_from must reject a stack predecessor missing base_created.
        seg2_legacy = _write_segment(
            self.folder, 2, "b", frames=56, context=22, played=34,
            created="2026-12-01T10:06:00", carried_from=None, with_overlap=True, seed=2,
        )
        full_seam_l, partial_seam_l, track_calls_l = self._run_all_three_builders(stack_broken_tail, seg2_legacy)
        self.assertIsNone(full_seam_l)
        self.assertIsNone(partial_seam_l)
        self.assertEqual(track_calls_l, 0)

    def test_legacy_entry_without_carried_from_allowed_after_raw_predecessor(self):
        seg1 = _write_segment(self.folder, 1, "a", frames=56, context=0, created="2026-12-01T10:00:00", seed=1)
        seg2_legacy = _write_segment(
            self.folder, 2, "b", frames=56, context=22, played=34,
            created="2026-12-01T10:01:00", carried_from=None, with_overlap=True, seed=2,
        )
        full_seam, partial_seam, track_calls = self._run_all_three_builders(seg1, seg2_legacy)
        self.assertIsNotNone(full_seam)
        self.assertIsNotNone(partial_seam)
        self.assertEqual(track_calls, 1)

    def test_apply_continuity_metadata_preserves_carried_from_when_incoming_audio_not_intact(self):
        seg2 = _write_segment(
            self.folder, 2, "b", frames=56, context=22, played=34,
            created="2026-12-01T10:01:00", carried_from="2026-12-01T10:00:00", with_overlap=True, seed=2,
        )
        seg2["carried_audio"] = True
        seg2["audio_pin"] = {"start_tick": 1, "ticks": 4}

        out_entry = {"video": {"file": "stack@b.mp4", "fps": 24, "color_space": "sRGB", "codec": "H.264"}}
        stacks._apply_continuity_metadata(
            out_entry,
            self.folder,
            self.folder,
            seg2,
            visible=34,
            trim_in=0,
            out_ctx=22,
            incoming_audio_intact=False,
            tail_intact=True,
        )
        self.assertEqual(out_entry.get("carried_from"), "2026-12-01T10:00:00")
        self.assertNotIn("carried_audio", out_entry)
        self.assertNotIn("audio_pin", out_entry)
        self.assertIn("overlap", out_entry["video"])

        # When out_ctx == 0, carried_from must NOT be copied.
        out_no_ctx = {"video": {"file": "stack@b.mp4", "fps": 24, "color_space": "sRGB", "codec": "H.264"}}
        stacks._apply_continuity_metadata(
            out_no_ctx,
            self.folder,
            self.folder,
            seg2,
            visible=30,
            trim_in=4,
            out_ctx=0,
            incoming_audio_intact=False,
            tail_intact=True,
        )
        self.assertNotIn("carried_from", out_no_ctx)
        self.assertNotIn("overlap", out_no_ctx["video"])

    def test_write_video_skips_overlap_when_trim_start_positive_and_writes_when_zero(self):
        # 1. trim_start_frames > 0 with context_frames > 0 -> must skip _overlap.mp4 and omit entry["video"]["overlap"]
        entry_trimmed = {
            "stem": "seg_trim",
            "frames": 40,
            "context_frames": 5,
            "trim_start_frames": 2,
            "played": 33,
            "audio_sample_rate": RATE,
        }
        images = coded(40, 3, SIZE)
        nodes._write_video(self.folder, entry_trimmed, images, 24, 16, None, None, [])
        self.assertNotIn("overlap", entry_trimmed["video"])
        self.assertFalse(os.path.exists(os.path.join(self.folder, "seg_trim" + store.OVERLAP_SUFFIX)))
        self.assertFalse(store.has_overlap_video(self.folder, entry_trimmed))

        # 2. trim_start_frames == 0 with context_frames > 0 -> must still write _overlap.mp4 and populate metadata
        entry_untrimmed = {
            "stem": "seg_untrim",
            "frames": 40,
            "context_frames": 5,
            "trim_start_frames": 0,
            "played": 35,
            "audio_sample_rate": RATE,
        }
        nodes._write_video(self.folder, entry_untrimmed, images, 24, 16, None, None, [])
        self.assertIn("overlap", entry_untrimmed["video"])
        self.assertTrue(os.path.isfile(os.path.join(self.folder, "seg_untrim" + store.OVERLAP_SUFFIX)))
        self.assertTrue(store.has_overlap_video(self.folder, entry_untrimmed))

    def test_trim_start_frames_positive_rejected_by_all_three_builders_even_with_existing_overlap(self):
        seg1 = _write_segment(self.folder, 1, "a", frames=56, context=0, created="2026-12-01T10:00:00", seed=1)
        seg2 = _write_segment(
            self.folder, 2, "b", frames=58, context=22, trim_start_frames=2, played=34,
            created="2026-12-01T10:01:00", carried_from="2026-12-01T10:00:00", with_overlap=True, seed=2,
        )
        full_seam, partial_seam, track_calls = self._run_all_three_builders(seg1, seg2)
        self.assertIsNone(full_seam)
        self.assertIsNone(partial_seam)
        self.assertEqual(track_calls, 0)

    def test_build_full_video_preserves_lossless_packet_copy_when_seam_rejected_by_lineage(self):
        seg1 = _write_segment(self.folder, 1, "a", frames=56, context=0, created="2026-12-01T10:00:00", seed=1)
        seg2 = _write_segment(
            self.folder, 2, "b", frames=56, context=22, played=34,
            created="2026-12-01T10:01:00", carried_from="2026-12-01T09:00:00", with_overlap=True, seed=2,
        )
        parts = [
            (seg1, 0, store.played_frames(seg1), False),
            (seg2, 0, store.played_frames(seg2), False),
        ]
        seams = nodes._video_seams(self.folder, parts)
        self.assertEqual(seams, [None, None])

        windows = [
            (os.path.join(self.folder, seg1["video"]["file"]), 0, store.played_frames(seg1)),
            (os.path.join(self.folder, seg2["video"]["file"]), 0, store.played_frames(seg2)),
        ]
        out_path = os.path.join(self.folder, "full_lossless.mp4")
        with mock.patch.object(media, "_add_video_stream", side_effect=AssertionError("must use lossless packet copy")):
            written, note = media.build_full_video(out_path, windows, None, 16, seams=seams)
        self.assertEqual(written, out_path)
        self.assertTrue(os.path.isfile(out_path))
        self.assertEqual(note, "")


if __name__ == "__main__":
    unittest.main()
