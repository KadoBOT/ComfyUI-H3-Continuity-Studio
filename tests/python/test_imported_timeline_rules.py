import json
import os
import tempfile
import unittest
from unittest import mock

from h3_continuity import audio_tracks, store, timeline as rules, timeline_node
from h3_continuity.timeline_api import planning
from h3_continuity.timeline_api.contracts import APIError


class ImportedTimelineRulesTests(unittest.TestCase):
    def test_imported_box_lifts_max_frames_cap_and_drops_zero(self):
        self.assertEqual(rules.IMPORTED_VIDEOS_FEATURE, "imported-videos-1")
        self.assertIn(rules.IMPORTED_VIDEOS_FEATURE, rules.REQUIRES)
        self.assertEqual(rules.IMPORTED_MAX_FRAMES, 144000)

        raw = json.dumps({
            "version": 1,
            "requires": ["imported-videos-1"],
            "boxes": [
                {
                    "id": "imp1",
                    "frames": 600,
                    "exact": True,
                    "cut": True,
                    "imported": True,
                    "import_name": "clip.mov",
                    "prompt": "",
                },
                {"id": "cont2", "frames": 96, "cut": False, "prompt": "Continue cleanly."},
            ],
        })
        parsed = rules.parse(raw)
        self.assertTrue(rules.is_imported(parsed, 0))
        self.assertFalse(rules.is_imported(parsed, 1))
        self.assertFalse(rules.is_imported(parsed, 99))
        self.assertEqual(parsed.import_name[0], "clip.mov")
        self.assertEqual(parsed.import_name[1], "")
        self.assertFalse(hasattr(parsed.boxes[0], "imported"))
        self.assertFalse(hasattr(parsed.boxes[0], "import_name"))
        self.assertEqual(rules.played_frames(parsed, 0), 600)
        self.assertEqual(rules.dropped_frames(parsed, 0), 0)
        self.assertEqual(rules.box_length(parsed, 0, 39), (600, 0))
        # Continuing clip after imported 600f clip must not trigger _drop_conflict
        self.assertEqual(rules.box_length(parsed, 1, 39), (102, 39))

    def test_imported_box_rejects_excessive_length_and_invalid_fields(self):
        # Exact ceiling is allowed
        at_limit = rules.parse(json.dumps({
            "version": 1,
            "boxes": [{"id": "imp1", "frames": rules.IMPORTED_MAX_FRAMES, "exact": True, "cut": True, "imported": True}],
        }))
        self.assertEqual(rules.box_length(at_limit, 0, 39), (rules.IMPORTED_MAX_FRAMES, 0))

        # Past ceiling raises ValueError
        over_limit = rules.parse(json.dumps({
            "version": 1,
            "boxes": [{"id": "imp1", "frames": rules.IMPORTED_MAX_FRAMES + 1, "exact": True, "cut": True, "imported": True}],
        }))
        with self.assertRaises(ValueError):
            rules.box_length(over_limit, 0, 39)

        # Native boxes still enforce max_frames
        native_long = rules.parse(json.dumps({
            "version": 1,
            "boxes": [{"id": "nat1", "frames": 600, "exact": True, "cut": True}],
        }))
        with self.assertRaises(ValueError):
            rules.box_length(native_long, 0, 39)

        # Invalid imported / import_name types or <1 frame
        for bad_box in (
            {"id": "imp1", "frames": 120, "cut": True, "imported": "yes"},
            {"id": "imp1", "frames": 120, "cut": True, "imported": True, "import_name": 42},
            {"id": "imp1", "frames": 0, "cut": True, "imported": True},
        ):
            with self.assertRaises(ValueError):
                rules.parse(json.dumps({"version": 1, "boxes": [bad_box]}))

    def test_status_payload_reports_missing_imported_boxes(self):
        parsed = rules.parse(json.dumps({
            "version": 1,
            "boxes": [{"id": "imp1", "frames": 120, "exact": True, "cut": True, "imported": True}],
        }))
        payload = rules.status_payload(
            "seq", parsed, [], None, lambda e: None, None, 0.0, done_indices=set(), missing_indices={0}
        )
        self.assertEqual(payload["boxes"][0]["status"], "missing")
        self.assertEqual(payload["missing"], 1)
        self.assertIn("missing", payload["message"].lower())

        mixed = rules.parse(json.dumps({
            "version": 1,
            "boxes": [
                {"id": "imp1", "frames": 120, "exact": True, "cut": True, "imported": True},
                {"id": "gen2", "frames": 56, "cut": True, "prompt": "Next."},
            ],
        }))
        mixed_payload = rules.status_payload(
            "seq", mixed, [], 1, lambda e: None, None, 0.0, done_indices=set(), missing_indices={0}
        )
        self.assertEqual([b["status"] for b in mixed_payload["boxes"]], ["missing", "next"])
        self.assertEqual(mixed_payload["next"], 2)
        self.assertEqual(mixed_payload["missing"], 1)

    def test_status_payload_reports_missing_audio_slots(self):
        parsed = rules.parse(json.dumps({
            "version": 1,
            "boxes": [{"id": "b1", "frames": 56, "cut": True, "prompt": "Scene."}],
            "audio_clips": [
                {
                    "slot": "audio4",
                    "title": "missing.wav",
                    "file": {"type": "input", "subfolder": "h3_audio", "filename": "missing.wav"},
                    "start": 0,
                    "source_start": 0,
                    "duration": 2.0,
                    "source_duration": 5.0,
                },
                {
                    "slot": "audio5",
                    "title": "present.wav",
                    "file": {"type": "input", "subfolder": "h3_audio", "filename": "present.wav"},
                    "start": 0,
                    "source_start": 0,
                    "duration": 2.0,
                    "source_duration": 5.0,
                },
            ],
        }))

        # Default call without missing_audio_slots remains backward-compatible.
        ok_payload = rules.status_payload(
            "seq", parsed, [{"index": 1, "stem": "seg_1"}], None, lambda e: None, None, 2.33, done_indices={0}
        )
        self.assertEqual(ok_payload["missing_audio"], 0)
        self.assertEqual(ok_payload["audio_clips"], [{"slot": "audio4", "status": "ok"}, {"slot": "audio5", "status": "ok"}])
        self.assertEqual(ok_payload["message"], "The box is rendered.")

        # Missing audio slot is flagged and surfaced in summary message.
        missing_audio_payload = rules.status_payload(
            "seq", parsed, [{"index": 1, "stem": "seg_1"}], None, lambda e: None, None, 2.33,
            done_indices={0}, missing_audio_slots=["audio4"],
        )
        self.assertEqual(missing_audio_payload["missing_audio"], 1)
        self.assertEqual(
            missing_audio_payload["audio_clips"],
            [
                {"slot": "audio4", "status": "missing", "filename": "missing.wav"},
                {"slot": "audio5", "status": "ok"},
            ],
        )
        self.assertIn("audio clip is missing media", missing_audio_payload["message"].lower())
        self.assertIn("relink", missing_audio_payload["message"].lower())

        # Combined missing video and missing audio updates message for both.
        both_parsed = rules.parse(json.dumps({
            "version": 1,
            "boxes": [{"id": "imp1", "frames": 120, "exact": True, "cut": True, "imported": True}],
            "audio_clips": [
                {
                    "slot": "audio4",
                    "title": "missing.wav",
                    "file": {"type": "input", "subfolder": "h3_audio", "filename": "missing.wav"},
                    "start": 0,
                    "source_start": 0,
                    "duration": 2.0,
                    "source_duration": 5.0,
                },
            ],
        }))
        both_payload = rules.status_payload(
            "seq", both_parsed, [], None, lambda e: None, None, 0.0,
            done_indices=set(), missing_indices={0}, missing_audio_slots={"audio4"},
        )
        self.assertEqual(both_payload["missing"], 1)
        self.assertEqual(both_payload["missing_audio"], 1)
        self.assertIn("missing video", both_payload["message"].lower())
        self.assertIn("audio clip is missing media", both_payload["message"].lower())

        # Plural missing_audio message uses "files".
        plural_payload = rules.status_payload(
            "seq", parsed, [{"index": 1, "stem": "seg_1"}], None, lambda e: None, None, 2.33,
            done_indices={0}, missing_audio_slots=["audio4", "audio5"],
        )
        self.assertEqual(plural_payload["missing_audio"], 2)
        self.assertIn("2 audio clips are missing media", plural_payload["message"])
        self.assertIn("Relink the audio files to continue.", plural_payload["message"])

        # Disabled audio refs are excluded from missing_audio and summary message.
        disabled_parsed = rules.parse(json.dumps({
            "version": 1,
            "boxes": [{"id": "b1", "frames": 56, "cut": True, "prompt": "Scene."}],
            "disabled_refs": ["audio4"],
            "audio_clips": [
                {
                    "slot": "audio4",
                    "title": "missing.wav",
                    "file": {"type": "input", "subfolder": "h3_audio", "filename": "missing.wav"},
                    "start": 0,
                    "source_start": 0,
                    "duration": 2.0,
                    "source_duration": 5.0,
                },
            ],
        }))
        disabled_payload = rules.status_payload(
            "seq", disabled_parsed, [{"index": 1, "stem": "seg_1"}], None, lambda e: None, None, 2.33,
            done_indices={0}, missing_audio_slots=["audio4"],
        )
        self.assertEqual(disabled_payload["missing_audio"], 0)
        self.assertEqual(disabled_payload["audio_clips"], [{"slot": "audio4", "status": "disabled"}])
        self.assertEqual(disabled_payload["message"], "The box is rendered.")

    def test_audio_tracks_missing_slots(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            audio_dir = os.path.join(tmpdir, "h3_audio")
            os.makedirs(audio_dir, exist_ok=True)
            with open(os.path.join(audio_dir, "present.wav"), "wb") as fh:
                fh.write(b"RIFF")

            parsed = rules.parse(json.dumps({
                "version": 1,
                "boxes": [{"id": "b1", "frames": 56, "cut": True, "prompt": "Scene."}],
                "disabled_refs": ["audio8"],
                "reference_replacements": {
                    "audio7": {"file": {"type": "input", "subfolder": "h3_audio", "filename": "missing_repl.wav"}},
                },
                "audio_clips": [
                    {
                        "slot": "audio1",
                        "title": "Wired stem",
                        "start": 0,
                        "source_start": 0,
                        "duration": 2.0,
                        "source_duration": 5.0,
                    },
                    {
                        "slot": "audio4",
                        "title": "present.wav",
                        "file": {"type": "input", "subfolder": "h3_audio", "filename": "present.wav"},
                        "start": 0,
                        "source_start": 0,
                        "duration": 2.0,
                        "source_duration": 5.0,
                    },
                    {
                        "slot": "audio5",
                        "title": "missing.wav",
                        "file": {"type": "input", "subfolder": "h3_audio", "filename": "missing.wav"},
                        "start": 0,
                        "source_start": 0,
                        "duration": 2.0,
                        "source_duration": 5.0,
                    },
                    {
                        "slot": "audio6",
                        "title": "escape.wav",
                        "file": {"type": "input", "subfolder": "..", "filename": "escape.wav"},
                        "start": 0,
                        "source_start": 0,
                        "duration": 2.0,
                        "source_duration": 5.0,
                    },
                    {
                        "slot": "audio7",
                        "title": "replaced.wav",
                        "file": {"type": "input", "subfolder": "h3_audio", "filename": "missing_orig.wav"},
                        "start": 0,
                        "source_start": 0,
                        "duration": 2.0,
                        "source_duration": 5.0,
                    },
                    {
                        "slot": "audio8",
                        "title": "disabled_missing.wav",
                        "file": {"type": "input", "subfolder": "h3_audio", "filename": "disabled_missing.wav"},
                        "start": 0,
                        "source_start": 0,
                        "duration": 2.0,
                        "source_duration": 5.0,
                    },
                ],
            }))

            def fake_within(root, path):
                root_real = os.path.realpath(root)
                path_real = os.path.realpath(path)
                return path_real == root_real or path_real.startswith(root_real + os.sep)

            with (
                mock.patch.object(audio_tracks.folder_paths, "get_directory_by_type", return_value=tmpdir),
                mock.patch.object(audio_tracks.folder_paths, "is_within_directory", side_effect=fake_within),
            ):
                missing = audio_tracks.missing_slots(parsed)

            self.assertEqual(missing, ["audio5", "audio6"])

    def test_status_and_request_status_survive_missing_in_full_video_audio_across_modes(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            input_dir = os.path.join(tmpdir, "input")
            seq_dir = os.path.join(tmpdir, "seq")
            os.makedirs(input_dir, exist_ok=True)
            os.makedirs(seq_dir, exist_ok=True)

            # Dummy files so classic full-video and partial-video paths reach soundtrack_sources().
            seg_video = "seg_001.mp4"
            source_video = "source.mp4"
            for fname in (seg_video, source_video):
                with open(os.path.join(seq_dir, fname), "wb") as fh:
                    fh.write(b"\x00\x00\x00\x18ftypmp42")

            missing_audio_clip = {
                "slot": "audio4",
                "title": "missing.wav",
                "file": {"type": "input", "subfolder": "h3_audio", "filename": "missing.wav"},
                "start": 0,
                "source_start": 0,
                "duration": 2.0,
                "source_duration": 5.0,
                "in_full_video": True,
            }

            def fake_within(root, path):
                root_real = os.path.realpath(root)
                path_real = os.path.realpath(path)
                return path_real == root_real or path_real.startswith(root_real + os.sep)

            classic_raw = json.dumps({
                "version": 1,
                "boxes": [{"id": "b1", "frames": 56, "cut": True, "prompt": "Scene."}],
                "audio_clips": [missing_audio_clip],
            })
            partial_raw = json.dumps({
                "version": 1,
                "boxes": [
                    {"id": "b1", "frames": 56, "cut": True, "prompt": "Scene 1."},
                    {"id": "b2", "frames": 56, "cut": True, "prompt": "Scene 2."},
                ],
                "video_slices": ["video1"],
                "audio_clips": [missing_audio_clip],
            })
            tracks_raw = json.dumps({
                "version": 1,
                "requires": ["timeline-tracks-1"],
                "tracks": [
                    {"id": "v1", "type": "video", "name": "V1"},
                    {"id": "a1", "type": "audio", "name": "A1"},
                ],
                "boxes": [
                    {"id": "b1", "frames": 56, "cut": True, "prompt": "Scene 1.", "track": "v1", "start": 0},
                    {"id": "b2", "frames": 56, "cut": True, "prompt": "Scene 2.", "track": "v1", "start": 56, "disabled": True},
                ],
                "audio_clips": [{**missing_audio_clip, "track": "a1"}],
            })

            with (
                mock.patch.object(audio_tracks.folder_paths, "get_directory_by_type", return_value=input_dir),
                mock.patch.object(audio_tracks.folder_paths, "is_within_directory", side_effect=fake_within),
                mock.patch.object(timeline_node.store, "sequence_dir", return_value=seq_dir),
                mock.patch.object(timeline_node.store, "has_segment_latents", return_value=False),
            ):
                # 1. Classic full-video mode
                classic_manifest = {
                    "segments": [{"index": 1, "stem": "seg_001", "frames": 56, "video": {"file": seg_video, "frames": 56, "fps": 24}}],
                }
                classic_status = timeline_node._status(
                    "seq", seq_dir, rules.parse(classic_raw), classic_manifest,
                    lambda idx, entry: idx == 0, {}, include_cached_videos=True,
                )
                self.assertTrue(classic_status["ok"])
                self.assertEqual(classic_status["missing_audio"], 1)
                self.assertEqual(classic_status["audio_clips"], [{"slot": "audio4", "status": "missing", "filename": "missing.wav"}])
                self.assertEqual(len(classic_status["boxes"]), 1)

                # 2. Classic partial-video mode
                partial_manifest = {
                    "source": {"slot": "video1", "file": source_video, "frames": 112},
                    "segments": [{"index": 1, "stem": "seg_001", "frames": 56, "video": {"file": seg_video, "frames": 56, "fps": 24}}],
                }
                partial_status = timeline_node._status(
                    "seq", seq_dir, rules.parse(partial_raw), partial_manifest,
                    lambda idx, entry: idx == 0, {}, include_cached_videos=True,
                )
                self.assertTrue(partial_status["ok"])
                self.assertEqual(partial_status["missing_audio"], 1)
                self.assertEqual(partial_status["audio_clips"], [{"slot": "audio4", "status": "missing", "filename": "missing.wav"}])
                self.assertEqual(len(partial_status["boxes"]), 2)
                self.assertIn("missing.wav", partial_status.get("export_error", ""))

                # 3. Tracks mode (direct _status and full request_status)
                tracks_manifest = {
                    "segments": [{"index": 1, "stem": "seg_001", "frames": 56, "video": {"file": seg_video, "frames": 56, "fps": 24}}],
                }
                tracks_status = timeline_node._status(
                    "seq", seq_dir, rules.parse(tracks_raw), tracks_manifest,
                    lambda idx, entry: idx == 0, {}, include_cached_videos=True,
                )
                self.assertTrue(tracks_status["ok"])
                self.assertEqual(tracks_status["missing_audio"], 1)
                self.assertEqual(tracks_status["audio_clips"], [{"slot": "audio4", "status": "missing", "filename": "missing.wav"}])
                self.assertEqual(len(tracks_status["boxes"]), 2)
                self.assertIn("missing.wav", tracks_status.get("export_error", ""))

                store.write_manifest(seq_dir, tracks_manifest)
                req_status = timeline_node.request_status(
                    {"name": "seq", "timeline": tracks_raw, "settings": {}},
                    include_cached_videos=True,
                )
                self.assertTrue(req_status["ok"])
                self.assertEqual(req_status["missing_audio"], 1)
                self.assertEqual(req_status["audio_clips"], [{"slot": "audio4", "status": "missing", "filename": "missing.wav"}])
                self.assertEqual(len(req_status["boxes"]), 2)

    def test_timeline_api_rejects_imported_videos_feature(self):
        parsed = rules.parse(json.dumps({
            "version": 1,
            "requires": ["imported-videos-1"],
            "boxes": [{"id": "imp1", "frames": 120, "exact": True, "cut": True, "imported": True}],
        }))
        with self.assertRaises(APIError) as ctx:
            planning.validate_managed_timeline(parsed)
        self.assertEqual(ctx.exception.code, "unsupported_timeline")
        self.assertEqual(ctx.exception.status, 422)
        self.assertIn("imported videos", str(ctx.exception))

        native = rules.parse(json.dumps({
            "version": 1,
            "boxes": [{"id": "b1", "frames": 56, "cut": True, "prompt": "Native."}],
        }))
        planning.validate_managed_timeline(native)


if __name__ == "__main__":
    unittest.main()
