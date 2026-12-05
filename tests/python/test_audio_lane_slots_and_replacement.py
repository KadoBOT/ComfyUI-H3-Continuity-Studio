import tempfile
import unittest
from unittest import mock

import torch

from h3_continuity import audio_tracks, audio_windows, dialogue, reference_replacements, timed_text, timeline as rules
from h3_continuity.timeline_api import artifacts as api_artifacts, contracts
from .helpers import box, clip, cue, document, parse, wav


class AudioLaneSlotsAndReplacementTest(unittest.TestCase):
    def test_uploaded_audio_lane_on_audio4_and_higher_parses_and_maps_to_audio1_tag(self):
        parsed = parse(
            [box("a", 107, prompt="Dance to @audio4.")],
            audio_clips=[
                clip(slot="audio4", start=0.0, source_start=0.0, duration=10.0, file=wav("song.wav")),
                clip(slot="audio10", start=20.0, source_start=0.0, duration=5.0, file=wav("extra.wav")),
            ],
        )
        slots = rules.box_slots(parsed, 0)
        self.assertEqual(slots.audios, ["audio4"])
        self.assertEqual(slots.tags["audio4"], "<Audio 1>")

        # Legacy uploaded and connected clips on audio1..3 remain valid.
        legacy = parse(
            [box("a", 107, prompt="Music @audio1 and @audio2.")],
            audio_clips=[
                clip(slot="audio1", start=0.0, source_start=0.0, duration=10.0, file=wav("legacy.wav")),
                {"slot": "audio2", "start": 0.0, "source_start": 0.0, "duration": 10.0},
            ],
        )
        self.assertEqual([c["slot"] for c in legacy.audio_clips], ["audio1", "audio2"])

    def test_audio4_lane_requires_uploaded_file_and_cannot_collide_with_voice_clip(self):
        with self.assertRaisesRegex(ValueError, "file"):
            parse(
                [box("a", 107)],
                audio_clips=[{"slot": "audio4", "start": 0.0, "source_start": 0.0, "duration": 10.0}],
            )

        with self.assertRaisesRegex(ValueError, "audio4"):
            parse(
                [box("a", 107)],
                audio_clips=[clip(slot="audio4", file=wav("song.wav"))],
                voice_clips=[{"slot": "audio4", "file": wav("voice.wav")}],
            )

        # Connected lane on audio1..3 without a file remains valid.
        connected = parse(
            [box("a", 107)],
            audio_clips=[{"slot": "audio1", "start": 0.0, "source_start": 0.0, "duration": 10.0}],
        )
        self.assertEqual(connected.audio_clips[0]["slot"], "audio1")

    def test_dialogue_timed_text_and_contracts_accept_audio4(self):
        validated_dialogue = dialogue.validate({"version": 1, "cues": [cue(slot="audio4")], "observed": []})
        self.assertEqual(validated_dialogue["cues"][0]["recording"]["slot"], "audio4")
        with self.assertRaisesRegex(ValueError, "audio slot"):
            dialogue.validate({"version": 1, "cues": [cue(slot="audio0")], "observed": []})
        with self.assertRaisesRegex(ValueError, "audio slot"):
            dialogue.validate({"version": 1, "cues": [cue(slot="video1")], "observed": []})

        tt = {
            "version": 1,
            "source_name": "lyrics.json",
            "source_sha256": "a" * 64,
            "enabled": True,
            "audio_slot": "audio4",
            "sync_audio": True,
            "start": 0.0,
            "source_start": 0.0,
            "duration": 10.0,
            "direction": "",
            "cues": [{"id": "c1", "start": 0.0, "end": 2.0, "text": "Hello"}],
        }
        self.assertEqual(timed_text.validate(tt)["audio_slot"], "audio4")
        with self.assertRaisesRegex(ValueError, "audio_slot"):
            timed_text.validate({**tt, "audio_slot": "audio0"})

        contracts.validate("binding", {"kind": "audio_clip", "slot": "audio4"})
        contracts.validate(
            "timeline",
            document(
                [box("a", 107)],
                audio_clips=[
                    clip(slot="audio4"),
                    clip(slot="audio5"),
                    clip(slot="audio6"),
                    clip(slot="audio10"),
                ],
            ),
        )
        with self.assertRaises(contracts.APIError):
            contracts.validate("binding", {"kind": "audio_clip", "slot": "audio0"})

    def test_marked_soundtrack_sorts_numerically(self):
        parsed = parse(
            [box("a", 107)],
            audio_clips=[
                clip(slot="audio10", in_full_video=True, file=wav("ten.wav")),
                clip(slot="audio4", in_full_video=True, file=wav("four.wav")),
            ],
        )
        marked = audio_tracks.marked(parsed)
        self.assertEqual([item["slot"] for item in marked], ["audio4", "audio10"])

    def test_audio4_replaced_by_wired_audio1_slices_reactive_waveform_with_box_windows(self):
        rate = 2400
        # Distinct ramp representing H3StereoStemPacker output wired to audios.audio1 (10 s stereo).
        ramp = torch.arange(10 * rate, dtype=torch.float32).reshape(1, 1, -1).repeat(1, 2, 1) / (10 * rate)
        wired = {"audio1": {"waveform": ramp, "sample_rate": rate}}

        lane = clip(slot="audio4", start=0.0, source_start=2.0, duration=6.0, file=wav("song.wav"))
        spans = [{"id": "a", "start": 0.0, "duration": 2.0}, {"id": "b", "start": 2.0, "duration": 4.0}]
        lane["box_windows"] = audio_windows.capture(lane, spans, {"source": "audio1"})

        parsed = parse(
            [box("a", 48, exact=True, prompt="Beat one @audio4."), box("b", 96, exact=True, cut=True, prompt="Beat two @audio4.")],
            audio_clips=[lane],
            reference_replacements={"audio4": {"source": "audio1"}},
            requires=[audio_windows.FEATURE],
        )

        # load_sources must skip reading audio4's file because audio4 is replaced.
        sources = audio_tracks.load_sources(parsed, wired)
        self.assertIn("audio1", sources)
        self.assertNotIn("audio4", sources)

        _, resolved_audios = reference_replacements.media(parsed, {}, sources, {})
        self.assertIn("audio4", resolved_audios)

        box0_audios = audio_tracks.for_box(parsed, 0, 0, resolved_audios)
        box1_audios = audio_tracks.for_box(parsed, 1, 0, resolved_audios)
        # Box 0 covers source [2s, 4s); Box 1 covers source [4s, 8s) of audio1's ramp.
        self.assertTrue(torch.equal(box0_audios["audio4"]["waveform"], ramp[..., 2 * rate : 4 * rate]))
        self.assertTrue(torch.equal(box1_audios["audio4"]["waveform"], ramp[..., 4 * rate : 8 * rate]))

        # Mentioning raw @audio1 alongside box-bound @audio4 backed by audio1 must still be rejected.
        with self.assertRaisesRegex(ValueError, "raw alias"):
            parse(
                [box("a", 48, exact=True, prompt="Raw @audio1 and @audio4."), box("b", 96, exact=True, cut=True)],
                audio_clips=[lane],
                reference_replacements={"audio4": {"source": "audio1"}},
                requires=[audio_windows.FEATURE],
            )

    def test_audio4_replaced_by_voice_clip_parses_when_box_windows_source_uses_voice_file(self):
        voice_file = wav("mara.wav")
        lane = clip(slot="audio4", start=0.0, source_start=0.0, duration=4.0, file=wav("song.wav"))
        lane["box_windows"] = audio_windows.capture(lane, [{"id": "a", "start": 0.0, "duration": 4.0}], {"file": voice_file})
        parsed = parse(
            [box("a", 96, exact=True, prompt="Hear @audio4.")],
            audio_clips=[lane],
            voice_clips=[{"slot": "audio5", "file": voice_file}],
            reference_replacements={"audio4": {"source": "audio5"}},
            requires=[audio_windows.FEATURE],
        )
        self.assertEqual(reference_replacements.file_for(parsed, "audio4"), voice_file)

    def test_artifacts_finalize_uses_replacement_sample_rate_for_replaced_soundtrack(self):
        orig_file = wav("song_44k.wav")
        snap_file = {"type": "output", "subfolder": "h3_sequences/seq", "filename": "reference_audio_abc.flac"}
        timeline_doc = document(
            [box("a", 96, exact=True)],
            audio_clips=[clip(slot="audio4", start=0.0, source_start=0.0, duration=4.0, file=orig_file, in_full_video=True)],
            reference_replacements={"audio4": {"source": "audio1"}},
        )
        project = {
            "id": "p1",
            "revision": 1,
            "sequence": "seq",
            "profile_sha256": "p" * 64,
            "owner_token": "tok",
            "profile_snapshot": {"output_fps": 24},
            "prepared": {"timeline": timeline_doc, "settings": {"width": 512, "height": 512}},
            "assets": [{"asset_id": "asset_orig", "bindings": [{"kind": "audio_clip", "slot": "audio4"}]}],
        }
        job = {
            "id": "j1", "revision": 1, "profile_sha256": "p" * 64, "owner_token": "tok",
            "selection": {}, "plan": {"units": [], "total_frames": 96},
        }
        captured = {}

        class FakeRecords:
            def __init__(self, root):
                self.root = root

            def get_blob_record(self, kind, key):
                if kind == "asset" and key == "asset_orig":
                    return {"media": {"sample_rate": 44100}}
                raise AssertionError(f"unexpected lookup {kind}:{key}")

        class FakeNative:
            def status(self, *args, **kwargs):
                return {"ok": True, "full_video": {"type": "output", "subfolder": "h3_sequences/seq", "filename": "full.mp4"}}

        with tempfile.TemporaryDirectory() as tmp:
            from pathlib import Path

            arts = api_artifacts.Artifacts(FakeRecords(Path(tmp)), Path(tmp))

            def fake_snapshot(_project, _job, descriptor, expected_frames, kind):
                captured["descriptor"] = descriptor
                return {"id": "art1", "kind": kind}

            manifest = {
                "segments": [],
                "reference_audio": {"audio4": {"replacement": {"source": "audio1"}, "file": snap_file}},
            }
            with mock.patch.object(api_artifacts, "native_status", return_value={"unit_evidence": {}}), \
                 mock.patch.object(api_artifacts.store, "sequence_dir", return_value=tmp), \
                 mock.patch.object(api_artifacts.store, "load_manifest", return_value=manifest), \
                 mock.patch.object(audio_tracks, "metadata", return_value={"sample_rate": 32000, "duration": 4.0, "peaks": []}), \
                 mock.patch.object(arts, "snapshot", side_effect=fake_snapshot):
                arts.finalize(project, job, FakeNative())

        self.assertEqual(captured["descriptor"]["audio_sample_rate"], 32000)
