import os
import tempfile
import unittest
from unittest import mock

import torch

from h3_continuity import audio_tracks, dialogue, replacement, timeline as rules, timeline_node
from h3_continuity.timeline_api import contracts
from .helpers import box, clip, document, parse, wav


class MasterAudioDecouplingTest(unittest.TestCase):
    def test_master_audio_clip_is_excluded_from_h3_active_clips_and_slots_but_included_in_soundtrack(self):
        stem = {"slot": "audio1", "start": 0.0, "source_start": 0.0, "duration": 10.0, "in_full_video": False}
        master = clip(slot="audio4", start=0.0, source_start=0.0, duration=10.0, file=wav("master.wav"), master_audio=True)
        parsed = parse([box("a", 73, cut=True, prompt="Singing in rain.")], audio_clips=[master, stem])

        # active_audio_clips and box_slots must see only the control stem (audio1), never master_audio (audio4).
        active = rules.active_audio_clips(parsed, 0, context=39)
        self.assertEqual([item["slot"] for item in active], ["audio1"])
        slots = rules.box_slots(parsed, 0, context=39)
        self.assertEqual(slots.audios, ["audio1"])

        # load_sources must not try to read master_audio's file on disk for H3 conditioning.
        stem_wave = {"waveform": torch.full((1, 2, 32000), 0.25), "sample_rate": 32000}
        with mock.patch.object(audio_tracks, "read", side_effect=AssertionError("master_audio must not be read by load_sources")):
            sources = audio_tracks.load_sources(parsed, {"audio1": stem_wave})
        self.assertEqual(list(sources.keys()), ["audio1"])

        # for_box must slice only audio1, never audio4.
        box_audios = audio_tracks.for_box(parsed, 0, 0, sources)
        self.assertEqual(list(box_audios.keys()), ["audio1"])

        # audio_tracks.marked must pick ONLY audio4 (the master WAV), never the stem packer on audio1.
        marked = audio_tracks.marked(parsed)
        self.assertEqual([item["slot"] for item in marked], ["audio4"])
        self.assertEqual(marked[0]["file"], wav("master.wav"))

        # Placing soundtrack uses only master audio waveform (no stem bleed).
        master_wave = {"waveform": torch.full((1, 2, 10 * 16000), -0.5), "sample_rate": 16000}
        parts = [{"frames": 73, "coverage": [{"box": "a", "first": 0, "frames": 73}]}]
        out, rate = audio_tracks.place(marked, {"audio4": master_wave}, parts)
        self.assertEqual(rate, 16000)
        self.assertTrue(torch.allclose(out, torch.full_like(out, -0.5)))

    def test_master_audio_validation_and_lock_conflicts_and_contracts(self):
        with self.assertRaisesRegex(ValueError, "master_audio"):
            parse([box("a", 73)], audio_clips=[clip(slot="audio4", master_audio="yes")])
        with self.assertRaisesRegex(ValueError, "in_full_video"):
            parse([box("a", 73)], audio_clips=[clip(slot="audio4", master_audio=True, in_full_video=False)])

        # Locked master_audio clip counts as being in the full video.
        locked_master = parse([box("a", 73)], audio_clips=[clip(slot="audio4", locked=True, master_audio=True)])
        self.assertEqual(dialogue.lock_conflicts(locked_master), [])

        # Replacement static_key tracks changes on master_audio clips.
        bridge_a = parse(
            [box("a", 107), box("b", 107, cut=True)],
            audio_clips=[clip(slot="audio4", start=0.0, master_audio=True)],
            bridges=[{"before": "b", "mode": "replace", "left": 14, "right": 15}],
        )
        bridge_b = parse(
            [box("a", 107), box("b", 107, cut=True)],
            audio_clips=[clip(slot="audio4", start=0.5, master_audio=True)],
            bridges=[{"before": "b", "mode": "replace", "left": 14, "right": 15}],
        )
        self.assertNotEqual(
            replacement.static_key(bridge_a, bridge_a.replacements[0], 39),
            replacement.static_key(bridge_b, bridge_b.replacements[0], 39),
        )

        # timeline_api contract schema accepts master_audio on audio_clips and vocals_on_screen on boxes.
        contracts.validate(
            "timeline",
            document(
                [box("a", 73, vocals_on_screen=True)],
                audio_clips=[clip(slot="audio4", master_audio=True)],
            ),
        )

    def test_wired_master_audio_snapshot_and_marked_fallback(self):
        # H3C_Timeline schema exposes optional master_audio input.
        schema = timeline_node.H3C_Timeline.define_schema()
        master_input = next((inp for inp in schema.inputs if inp.id == "master_audio"), None)
        self.assertIsNotNone(master_input)
        self.assertTrue(master_input.optional)

        with tempfile.TemporaryDirectory() as tmp:
            fake_path = os.path.join(tmp, "master.flac")
            with open(fake_path, "wb") as handle:
                handle.write(b"fLaC")
            saved_file = {"filename": "master.flac", "subfolder": "h3_sequences/mv", "type": "output"}
            audio = {"waveform": torch.zeros((1, 2, 48000)), "sample_rate": 48000}
            records = {}

            with mock.patch.object(audio_tracks.ui.AudioSaveHelper, "save_audio", return_value=[saved_file]) as save_mock, \
                 mock.patch.object(audio_tracks, "file_path", return_value=fake_path), \
                 mock.patch("h3_continuity.studio_pictures.path", return_value=fake_path):
                changed = audio_tracks.snapshot_master_audio(audio, "mv", records)
                self.assertTrue(changed)
                self.assertEqual(save_mock.call_count, 1)
                self.assertIn("master_audio", records)
                self.assertAlmostEqual(records["master_audio"]["duration"], 1.0, places=5)

                # Calling again with identical audio is a deduplicated no-op.
                self.assertFalse(audio_tracks.snapshot_master_audio(audio, "mv", records))
                self.assertEqual(save_mock.call_count, 1)

            # When no audio_clips are marked in_full_video/master_audio, marked() falls back to wired master_audio.
            stem_only = parse(
                [box("a", 73, cut=True)],
                audio_clips=[{"slot": "audio1", "start": 0.0, "source_start": 0.0, "duration": 1.0, "in_full_video": False}],
            )
            marked = audio_tracks.marked(stem_only, records)
            self.assertEqual(len(marked), 1)
            self.assertEqual(marked[0]["slot"], "master_audio")
            self.assertEqual(marked[0]["file"], saved_file)
            self.assertEqual(audio_tracks.named(marked), "master audio")

            # Explicit master_audio clip overrides wired master_audio fallback.
            with_explicit = parse(
                [box("a", 73, cut=True)],
                audio_clips=[clip(slot="audio4", file=wav("override.wav"), master_audio=True)],
            )
            explicit_marked = audio_tracks.marked(with_explicit, records)
            self.assertEqual([item["slot"] for item in explicit_marked], ["audio4"])

            # Disconnecting master_audio clears its snapshot.
            self.assertTrue(audio_tracks.snapshot_master_audio(None, "mv", records))
            self.assertNotIn("master_audio", records)
            self.assertFalse(audio_tracks.snapshot_master_audio(None, "mv", records))


if __name__ == "__main__":
    unittest.main()
