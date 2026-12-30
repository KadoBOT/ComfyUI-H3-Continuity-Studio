"""Unit and integration tests for SRT/WebVTT subtitle export and caption burn-in."""

import os
import sys
import tempfile
import types
from types import SimpleNamespace
import unittest
from fractions import Fraction
from unittest import mock


def _mock_timeline(
    *,
    dialogue_obj=None,
    timed_text_obj=None,
    text_lanes=None,
    audio_clips=None,
    disabled_refs=None,
    boxes=None,
    bridges=None,
    tracks_list=None,
    placements=None,
):
    return types.SimpleNamespace(
        dialogue=dialogue_obj,
        timed_text=timed_text_obj,
        text_lanes=text_lanes or [],
        audio_clips=audio_clips or [],
        boxes=boxes or [],
        bridges=bridges or [],
        all_bridges=bridges or [],
        tracks=tracks_list,
        placements=placements or {},
        overlap_switches=[],
        pictures=[],
        voice_clips=[],
        disabled_refs=set(disabled_refs or ()),
        reference_replacements={},
    )


class PurePythonSubtitlesTest(unittest.TestCase):
    def test_module_has_no_heavy_imports(self):
        # Ensure subtitles.py imports cleanly without torch/av/PIL/ComfyUI at module import time.
        import h3_continuity.subtitles as subtitles

        self.assertIn("srt", subtitles.SUBTITLE_FORMATS)
        self.assertIn("vtt", subtitles.SUBTITLE_FORMATS)
        self.assertEqual(subtitles.SUBTITLE_SOURCES, ("dialogue", "timed_text", "both"))

    def test_timestamp_formatting(self):
        from h3_continuity.subtitles import format_srt_timestamp, format_vtt_timestamp

        self.assertEqual(format_srt_timestamp(0), "00:00:00,000")
        self.assertEqual(format_srt_timestamp(3723456), "01:02:03,456")
        self.assertEqual(format_vtt_timestamp(0), "00:00:00.000")
        self.assertEqual(format_vtt_timestamp(3723456), "01:02:03.456")

    def test_collect_and_serialize_dialogue_and_timed_text_srt_and_vtt(self):
        from h3_continuity import subtitles

        audio_file = {"type": "input", "subfolder": "", "filename": "line.wav"}
        audio_clips = [
            {"slot": "audio1", "file": audio_file, "start": 1.0, "source_start": 0.5, "duration": 4.0},
        ]
        dialogue_obj = {
            "version": 1,
            "cues": [
                {
                    "id": "d1",
                    "recording": {"slot": "audio1", "file": audio_file},
                    "start": 0.5,
                    "end": 2.0,
                    "text": "Hello world!",
                    "speaker": "Elena",
                    "portrayal": "on_screen",
                },
                {
                    "id": "d2",
                    "recording": {"slot": "audio1", "file": audio_file},
                    "start": 2.5,
                    "end": 4.0,
                    "text": "Welcome back.",
                    "speaker": "Marcus",
                    "portrayal": "voiceover",
                },
            ],
            "observed": [],
        }
        timed_text_obj = {
            "version": 1,
            "source_name": "whisper.json",
            "source_sha256": "a" * 64,
            "enabled": True,
            "audio_slot": "audio1",
            "sync_audio": False,
            "start": 0.0,
            "source_start": 0.0,
            "duration": 5.0,
            "direction": "",
            "cues": [
                {"id": "t1", "start": 0.25, "end": 0.9, "text": "TITLE CARD"},
            ],
        }
        tl = _mock_timeline(dialogue_obj=dialogue_obj, timed_text_obj=timed_text_obj, audio_clips=audio_clips)

        # Both sources
        counts = subtitles.count_cues(tl)
        self.assertEqual(counts, {"dialogue": 2, "timed_text": 1, "total": 3})

        both_cues = subtitles.collect_cues(tl, source="both", include_speakers=True)
        self.assertEqual(len(both_cues), 3)
        self.assertEqual([c["id"] for c in both_cues], ["t1", "d1", "d2"])
        # d1 source [0.5, 2.0] mapped through clip start=1.0, source_start=0.5 => sequence [1.0, 2.5]
        self.assertEqual(both_cues[1]["start_ms"], 1000)
        self.assertEqual(both_cues[1]["end_ms"], 2500)
        self.assertEqual(both_cues[1]["display_text"], "Elena: Hello world!")

        srt = subtitles.serialize_srt(both_cues, include_speakers=True)
        self.assertIn("1\n00:00:00,250 --> 00:00:00,900\nTITLE CARD", srt)
        self.assertIn("2\n00:00:01,000 --> 00:00:02,500\nElena: Hello world!", srt)
        self.assertIn("3\n00:00:03,000 --> 00:00:04,500\nMarcus: Welcome back.", srt)

        vtt_no_spk = subtitles.serialize_vtt(both_cues, include_speakers=False)
        self.assertTrue(vtt_no_spk.startswith("WEBVTT\n\n"))
        self.assertIn("00:00:01.000 --> 00:00:02.500\nHello world!", vtt_no_spk)
        self.assertNotIn("Elena: Hello world!", vtt_no_spk)

        srt_no_spk = subtitles.serialize_srt(both_cues, include_speakers=False)
        self.assertIn("2\n00:00:01,000 --> 00:00:02,500\nHello world!", srt_no_spk)
        self.assertNotIn("Elena: Hello world!", srt_no_spk)

        self.assertEqual(
            subtitles.active_captions_at(both_cues, 1.5, include_speakers=False),
            ["Hello world!"],
        )
        self.assertEqual(
            subtitles.active_captions_at(both_cues, 1.5, include_speakers=True),
            ["Elena: Hello world!"],
        )

        # Dialogue-only without speakers
        dlg_only = subtitles.collect_cues(tl, source="dialogue", include_speakers=False)
        self.assertEqual([c["id"] for c in dlg_only], ["d1", "d2"])
        self.assertEqual(dlg_only[0]["display_text"], "Hello world!")

        # Timed-text-only
        tt_only = subtitles.collect_cues(tl, source="timed_text")
        self.assertEqual([c["id"] for c in tt_only], ["t1"])

    def test_in_out_range_clipping_and_zero_shift(self):
        from h3_continuity import subtitles

        timed_text_obj = {
            "version": 1,
            "source_name": "w.json",
            "source_sha256": "b" * 64,
            "enabled": True,
            "audio_slot": "audio1",
            "sync_audio": False,
            "start": 0.0,
            "source_start": 0.0,
            "duration": 10.0,
            "direction": "",
            "cues": [
                {"id": "c1", "start": 0.0, "end": 0.5, "text": "Before range"},
                {"id": "c2", "start": 0.75, "end": 2.0, "text": "Starts before, ends inside"},
                {"id": "c3", "start": 2.5, "end": 4.0, "text": "Starts inside, ends after"},
                {"id": "c4", "start": 5.0, "end": 6.0, "text": "After range"},
            ],
        }
        tl = _mock_timeline(timed_text_obj=timed_text_obj)
        # Range [24, 72) frames at 24 fps => [1.0s, 3.0s)
        clipped = subtitles.collect_cues(tl, source="timed_text", in_frame=24, out_frame=72)
        self.assertEqual([c["id"] for c in clipped], ["c2", "c3"])
        # c2 clipped to [1.0, 2.0] shifted by -1.0 => [0.0, 1.0]
        self.assertEqual(clipped[0]["start_ms"], 0)
        self.assertEqual(clipped[0]["end_ms"], 1000)
        # c3 clipped to [2.5, 3.0] shifted by -1.0 => [1.5, 2.0]
        self.assertEqual(clipped[1]["start_ms"], 1500)
        self.assertEqual(clipped[1]["end_ms"], 2000)

        with self.assertRaises(ValueError):
            subtitles.collect_cues(tl, in_frame=24, out_frame=None)
        with self.assertRaises(ValueError):
            subtitles.collect_cues(tl, in_frame=24, out_frame=24)

    def test_export_subtitles_writes_utf8_files_and_rejects_empty(self):
        from h3_continuity import subtitles

        timed_text_obj = {
            "version": 1,
            "source_name": "w.json",
            "source_sha256": "c" * 64,
            "enabled": True,
            "audio_slot": "audio1",
            "sync_audio": False,
            "start": 0.0,
            "source_start": 0.0,
            "duration": 4.0,
            "direction": "",
            "cues": [{"id": "c1", "start": 0.5, "end": 1.5, "text": "Café — résumé"}],
        }
        tl = _mock_timeline(timed_text_obj=timed_text_obj)
        with tempfile.TemporaryDirectory() as tmp:
            res_srt = subtitles.export_subtitles(tmp, "demo", tl, fmt="srt", source="timed_text")
            self.assertEqual(res_srt["filename"], "demo.srt")
            self.assertEqual(res_srt["cues"], 1)
            with open(res_srt["path"], "r", encoding="utf-8") as fh:
                content = fh.read()
            self.assertIn("00:00:00,500 --> 00:00:01,500\nCafé — résumé", content)

            res_vtt = subtitles.export_subtitles(tmp, "demo", tl, fmt="vtt", source="timed_text")
            self.assertEqual(res_vtt["filename"], "demo.vtt")
            with open(res_vtt["path"], "r", encoding="utf-8") as fh:
                vtt_content = fh.read()
            self.assertTrue(vtt_content.startswith("WEBVTT\n\n"))
            self.assertIn("00:00:00.500 --> 00:00:01.500\nCafé — résumé", vtt_content)

            empty_tl = _mock_timeline()
            with self.assertRaises(ValueError):
                subtitles.export_subtitles(tmp, "empty", empty_tl, fmt="srt")

            # Equal byte-size text edit produces a different cue digest for cache busting
            tl_same_len = _mock_timeline(timed_text_obj={
                **timed_text_obj,
                "cues": [{"id": "c1", "start": 0.5, "end": 1.5, "text": "Café — résumè"}],
            })
            res_srt_2 = subtitles.export_subtitles(tmp, "demo2", tl_same_len, fmt="srt", source="timed_text")
            self.assertEqual(res_srt["size"], res_srt_2["size"])
            self.assertNotEqual(res_srt["digest"], res_srt_2["digest"])

    def test_vtt_escaping_and_srt_sequential_numbering(self):
        from h3_continuity import subtitles

        cues = [
            {"start_ms": 0, "end_ms": 1000, "text": "A & B <sigh> a --> b", "speaker": ""},
            {"start_ms": 1000, "end_ms": 2000, "text": "   \n  \n  ", "speaker": ""},
            {"start_ms": 2000, "end_ms": 3000, "text": "Third cue", "speaker": ""},
        ]
        vtt = subtitles.serialize_vtt(cues)
        self.assertIn("A &amp; B &lt;sigh&gt; a --&gt; b", vtt)
        self.assertNotIn("\u200b", vtt)
        self.assertIn("00:00:02.000 --> 00:00:03.000\nThird cue", vtt)

        srt = subtitles.serialize_srt(cues)
        self.assertIn("1\n00:00:00,000 --> 00:00:01,000\nA & B <sigh> a --> b", srt)
        self.assertIn("2\n00:00:02,000 --> 00:00:03,000\nThird cue", srt)
        self.assertNotIn("\n3\n", srt)

    def test_insert_bridges_and_in_out_range_output_projection(self):
        from h3_continuity import subtitles

        audio_file = {"type": "input", "subfolder": "", "filename": "dlg.wav"}
        boxes = [
            types.SimpleNamespace(id="b1", frames=48),  # Timeline [0, 48) = [0s, 2s)
            types.SimpleNamespace(id="b2", frames=48),  # Timeline [48, 96) = [2s, 4s)
        ]
        # Active 24-frame (1.0s) insert bridge before b2 => Output: b1 [0, 2s), bridge [2s, 3s), b2 [3s, 5s)
        bridges = [
            {"before": "b2", "frames": 24, "mode": "insert", "bypass": False},
        ]
        audio_clips = [
            {"slot": "audio1", "file": audio_file, "start": 0.0, "source_start": 0.0, "duration": 4.0},
        ]
        dialogue_obj = {
            "version": 1,
            "cues": [
                {
                    "id": "before_br",
                    "recording": {"slot": "audio1", "file": audio_file},
                    "start": 0.5,
                    "end": 1.5,
                    "text": "Before bridge",
                    "speaker": "Elena",
                    "portrayal": "on_screen",
                },
                {
                    "id": "after_br",
                    "recording": {"slot": "audio1", "file": audio_file},
                    "start": 2.5,
                    "end": 3.5,
                    "text": "After bridge",
                    "speaker": "Marcus",
                    "portrayal": "on_screen",
                },
            ],
            "observed": [],
        }
        timed_text_obj = {
            "version": 1,
            "source_name": "tt.json",
            "source_sha256": "d" * 64,
            "enabled": True,
            "audio_slot": "audio1",
            "sync_audio": False,
            "start": 0.0,
            "source_start": 0.0,
            "duration": 4.0,
            "direction": "",
            "cues": [
                {"id": "tt_after", "start": 2.25, "end": 3.25, "text": "Title after bridge"},
            ],
        }
        tl = _mock_timeline(
            dialogue_obj=dialogue_obj,
            timed_text_obj=timed_text_obj,
            audio_clips=audio_clips,
            boxes=boxes,
            bridges=bridges,
        )

        full_cues = subtitles.collect_cues(tl, source="both")
        by_id = {c["id"]: c for c in full_cues}
        # Before bridge: unchanged [0.5, 1.5]
        self.assertEqual((by_id["before_br"]["start_ms"], by_id["before_br"]["end_ms"]), (500, 1500))
        # After 1.0s inserted bridge: shifted by +1.0s => [3.5, 4.5] and [3.25, 4.25]
        self.assertEqual((by_id["after_br"]["start_ms"], by_id["after_br"]["end_ms"]), (3500, 4500))
        self.assertEqual((by_id["tt_after"]["start_ms"], by_id["tt_after"]["end_ms"]), (3250, 4250))

        # In/Out range in OUTPUT frames: [72, 120) = [3.0s, 5.0s) (all of b2 after the 1.0s bridge)
        ranged = subtitles.collect_cues(tl, source="both", in_frame=72, out_frame=120)
        r_by_id = {c["id"]: c for c in ranged}
        self.assertNotIn("before_br", r_by_id)
        # Shifted to zero relative to 3.0s => tt_after [0.25s, 1.25s], after_br [0.5s, 1.5s]
        self.assertEqual((r_by_id["tt_after"]["start_ms"], r_by_id["tt_after"]["end_ms"]), (250, 1250))
        self.assertEqual((r_by_id["after_br"]["start_ms"], r_by_id["after_br"]["end_ms"]), (500, 1500))

        # Bypassed bridge does not shift
        tl_bypass = _mock_timeline(
            dialogue_obj=dialogue_obj,
            audio_clips=audio_clips,
            boxes=boxes,
            bridges=[{"before": "b2", "frames": 24, "mode": "insert", "bypass": True}],
        )
        bypass_by_id = {c["id"]: c for c in subtitles.collect_cues(tl_bypass, source="dialogue")}
        self.assertEqual((bypass_by_id["after_br"]["start_ms"], bypass_by_id["after_br"]["end_ms"]), (2500, 3500))

        # Track timeline with through_bridges=True audio clip keeps cue during inserted bridge continuous
        tl_through = _mock_timeline(
            dialogue_obj={
                "version": 1,
                "cues": [
                    {
                        "id": "during_br",
                        "recording": {"slot": "audio1", "file": audio_file},
                        "start": 2.2,
                        "end": 2.8,
                        "text": "Spoken over bridge",
                        "speaker": "Elena",
                        "portrayal": "voiceover",
                    },
                ],
                "observed": [],
            },
            audio_clips=[
                {"slot": "audio1", "file": audio_file, "start": 0.0, "source_start": 0.0, "duration": 5.0, "through_bridges": True},
            ],
            boxes=boxes,
            bridges=bridges,
            tracks_list=[{"id": "v1", "type": "video", "name": "V1"}],
            placements={
                "b1": {"id": "b1", "track": "v1", "start": 0, "end": 48},
                "b2": {"id": "b2", "track": "v1", "start": 48, "end": 96},
            },
        )
        through_cues = subtitles.collect_cues(tl_through, source="dialogue")
        self.assertEqual(len(through_cues), 1)
        self.assertEqual((through_cues[0]["start_ms"], through_cues[0]["end_ms"]), (2200, 2800))

    def test_missing_pillow_probed_and_rejected_upfront(self):
        from h3_continuity import subtitles

        orig_find_spec = subtitles.importlib.util.find_spec

        def _no_pil(name, *args, **kwargs):
            if name == "PIL":
                return None
            return orig_find_spec(name, *args, **kwargs)

        tl = _mock_timeline(timed_text_obj={
            "version": 1, "source_name": "a.json", "source_sha256": "a" * 64, "enabled": True,
            "audio_slot": "audio1", "sync_audio": False, "start": 0.0, "source_start": 0.0, "duration": 2.0,
            "direction": "", "cues": [{"id": "c1", "start": 0.0, "end": 1.0, "text": "Hello"}],
        })
        with mock.patch("h3_continuity.subtitles.importlib.util.find_spec", side_effect=_no_pil):
            self.assertFalse(subtitles.pillow_available())
            with self.assertRaises(ValueError):
                subtitles.make_burn_in_renderer(tl, {"burn_in_captions": True})
            try:
                from h3_continuity import delivery
            except ImportError:
                delivery = None
            if delivery is not None:
                try:
                    caps = delivery.probe_capabilities(force=True)
                    self.assertFalse(caps["caption_burn_in"])
                    with self.assertRaises(ValueError):
                        delivery.resolve_delivery_spec({"burn_in_captions": True}, check_available=True)
                finally:
                    delivery.probe_capabilities(force=True)

    def test_cjk_detection_font_candidates_and_long_token_wrapping(self):
        from h3_continuity import subtitles

        self.assertTrue(subtitles._has_cjk("こんにちは世界"))
        self.assertFalse(subtitles._has_cjk("Hello world"))
        with mock.patch.dict(os.environ, {"WINDIR": "D:/CustomWin"}, clear=False):
            cjk_fonts = subtitles._font_candidates(cjk=True)
            latin_fonts = subtitles._font_candidates(cjk=False)
        self.assertTrue(any("meiryo.ttc" in p and "CustomWin" in p for p in cjk_fonts))
        self.assertTrue(any("PingFang.ttc" in p for p in cjk_fonts))
        self.assertTrue(any("arialbd.ttf" in p and "CustomWin" in p for p in latin_fonts))

        # Mock draw where every character is 10px wide + 2 * stroke_width
        class _FakeDraw:
            def __init__(self):
                self.seen_strokes = []

            def textbbox(self, xy, text, font=None, stroke_width=0):
                self.seen_strokes.append(stroke_width)
                w = len(text) * 10 + (2 * stroke_width if text else 0)
                return (0, 0, w, 16)

        draw = _FakeDraw()
        # Space-free CJK string (10 chars * 10px + 4px stroke = 104px > 54px max_width => 5 chars per line)
        wrapped_cjk = subtitles._wrap_text(draw, "日本語の字幕テスト文字列", None, 54, stroke_width=2)
        self.assertTrue(len(wrapped_cjk) >= 2)
        self.assertEqual("".join(wrapped_cjk), "日本語の字幕テスト文字列")
        self.assertTrue(all(s == 2 for s in draw.seen_strokes))

        # Space-free long URL token
        wrapped_url = subtitles._wrap_text(draw, "https://example.com/very/long/path", None, 100, stroke_width=0)
        self.assertTrue(len(wrapped_url) >= 3)
        self.assertEqual("".join(wrapped_url), "https://example.com/very/long/path")


class DeliverySubtitlesSpecTest(unittest.TestCase):
    def test_delivery_capabilities_spec_and_fingerprint_for_subtitles_and_burn_in(self):
        try:
            from h3_continuity import delivery, subtitles
        except ImportError:
            self.skipTest("PyAV (av) not available in this Python environment")

        caps = delivery.probe_capabilities(force=True)
        self.assertTrue(caps.get("caption_burn_in"))
        self.assertEqual([f["id"] for f in caps["subtitle_formats"]], ["srt", "vtt"])
        self.assertEqual(caps["subtitle_sources"], ["dialogue", "timed_text", "both"])

        # Default spec remains is_default_mp4=True when subtitles & burn-in are disabled.
        default_spec = delivery.resolve_delivery_spec({}, check_available=False)
        self.assertTrue(default_spec["is_default_mp4"])
        self.assertFalse(default_spec["export_subtitles"])
        self.assertFalse(default_spec["burn_in_captions"])
        self.assertIsNone(delivery.delivery_fingerprint_key(default_spec))

        # Enabling burn_in_captions flips is_default_mp4=False and updates fingerprint.
        burn_spec = delivery.resolve_delivery_spec(
            {"burn_in_captions": True, "subtitle_source": "dialogue", "subtitle_include_speakers": True},
            check_available=False,
        )
        self.assertFalse(burn_spec["is_default_mp4"])
        burn_key = delivery.delivery_fingerprint_key(burn_spec)
        self.assertIsNotNone(burn_key)
        self.assertTrue(burn_key["burn_in_captions"])
        self.assertEqual(burn_key["subtitle_source"], "dialogue")
        self.assertTrue(burn_key["subtitle_include_speakers"])

        # Sidecar-only export also flips is_default_mp4=False and includes subtitle_format.
        sidecar_spec = delivery.resolve_delivery_spec(
            {"export_subtitles": True, "subtitle_format": "vtt"},
            check_available=False,
        )
        self.assertFalse(sidecar_spec["is_default_mp4"])
        sidecar_key = delivery.delivery_fingerprint_key(sidecar_spec)
        self.assertNotEqual(burn_key, sidecar_key)
        self.assertEqual(sidecar_key["subtitle_format"], "vtt")

        # Subtitle digest invalidation when cue text changes.
        tl_a = _mock_timeline(timed_text_obj={
            "version": 1, "source_name": "a.json", "source_sha256": "a" * 64, "enabled": True,
            "audio_slot": "audio1", "sync_audio": False, "start": 0.0, "source_start": 0.0, "duration": 2.0,
            "direction": "", "cues": [{"id": "c1", "start": 0.0, "end": 1.0, "text": "Line A"}],
        })
        tl_b = _mock_timeline(timed_text_obj={
            "version": 1, "source_name": "a.json", "source_sha256": "a" * 64, "enabled": True,
            "audio_slot": "audio1", "sync_audio": False, "start": 0.0, "source_start": 0.0, "duration": 2.0,
            "direction": "", "cues": [{"id": "c1", "start": 0.0, "end": 1.0, "text": "Line B"}],
        })
        digest_spec = delivery.resolve_delivery_spec(
            {"burn_in_captions": True, "subtitle_source": "timed_text"},
            check_available=False,
        )
        key_a = delivery.delivery_fingerprint_key(subtitles.attach_subtitle_digest(digest_spec, tl_a))
        key_b = delivery.delivery_fingerprint_key(subtitles.attach_subtitle_digest(digest_spec, tl_b))
        self.assertNotEqual(key_a, key_b)


class CaptionBurnInRenderTest(unittest.TestCase):
    def test_caption_burn_in_renderer_modifies_active_frames_only(self):
        try:
            import numpy as np
            from PIL import Image
        except ImportError:
            self.skipTest("numpy or Pillow not available in this Python environment")

        from h3_continuity.subtitles import CaptionBurnInRenderer

        cues = [
            {
                "id": "c1",
                "source": "dialogue",
                "start": 0.5,
                "end": 1.5,
                "start_ms": 500,
                "end_ms": 1500,
                "text": "A long caption line that should wrap cleanly inside the lower safe area.",
                "speaker": "Elena",
                "display_text": "Elena: A long caption line that should wrap cleanly inside the lower safe area.",
            }
        ]
        renderer = CaptionBurnInRenderer(cues, include_speakers=True)
        blank = np.full((180, 320, 3), 0.15, dtype=np.float32)

        # Before cue starts: frame untouched
        before = renderer.apply(blank, 0.25)
        self.assertTrue(np.allclose(before, blank))

        # During cue: lower half has bright white caption pixels + dark backdrop
        during = renderer.apply(blank, 1.0)
        self.assertFalse(np.allclose(during, blank))
        lower_half = during[90:, :, :]
        self.assertGreater(float(lower_half.max()), 0.85)
        self.assertLess(float(lower_half.min()), 0.10)

        # After cue ends: frame untouched again
        after = renderer.apply(blank, 1.75)
        self.assertTrue(np.allclose(after, blank))

    def test_pyav_caption_burn_in_roundtrip_without_torch(self):
        try:
            import av
            import numpy as np
            from PIL import Image  # noqa: F401
        except ImportError:
            self.skipTest("av, numpy, or Pillow not available in this Python environment")

        from h3_continuity.subtitles import CaptionBurnInRenderer

        cues = [
            {
                "id": "c1",
                "source": "timed_text",
                "start": 0.5,
                "end": 1.0,
                "start_ms": 500,
                "end_ms": 1000,
                "text": "BURNED IN CAPTION",
                "speaker": "",
                "display_text": "BURNED IN CAPTION",
            }
        ]
        renderer = CaptionBurnInRenderer(cues)
        with tempfile.TemporaryDirectory() as tmp:
            out_path = os.path.join(tmp, "captioned.mp4")
            width, height, fps = 320, 180, 24
            base = np.zeros((height, width, 3), dtype=np.uint8)
            base[:, :, 0] = 30
            base[:, :, 1] = 60
            base[:, :, 2] = 80
            with av.open(out_path, mode="w") as container:
                stream = container.add_stream("libx264", rate=Fraction(fps))
                stream.width, stream.height, stream.pix_fmt = width, height, "yuv420p"
                for idx in range(24):
                    rgb = renderer.apply(base, idx / fps)
                    frame = av.VideoFrame.from_ndarray(rgb, format="rgb24")
                    frame.pts = idx
                    frame.time_base = Fraction(1, fps)
                    container.mux(stream.encode(frame))
                container.mux(stream.encode(None))

            decoded = []
            with av.open(out_path) as container:
                for frame in container.decode(video=0):
                    decoded.append(frame.to_ndarray(format="rgb24"))
            self.assertEqual(len(decoded), 24)
            self.assertLess(int(decoded[2][height // 2 :, :, :].max()), 110)
            self.assertGreater(int(decoded[16][height // 2 :, :, :].max()), 200)

    def test_build_full_video_burns_captions_into_encoded_frames(self):
        try:
            import av
            import numpy as np
            import torch  # noqa: F401
            from PIL import Image  # noqa: F401
        except ImportError:
            self.skipTest("av, numpy, torch, or Pillow not available in this Python environment")

        from h3_continuity import media
        from h3_continuity.subtitles import CaptionBurnInRenderer

        with tempfile.TemporaryDirectory() as tmp:
            src_path = os.path.join(tmp, "seg.mp4")
            out_path = os.path.join(tmp, "captioned.mp4")
            width, height, fps = 320, 180, 24

            # Write a 24-frame (1.0s) uniform dark-teal source MP4
            with av.open(src_path, mode="w") as container:
                stream = container.add_stream("libx264", rate=Fraction(fps))
                stream.width, stream.height, stream.pix_fmt = width, height, "yuv420p"
                base = np.zeros((height, width, 3), dtype=np.uint8)
                base[:, :, 0] = 30
                base[:, :, 1] = 60
                base[:, :, 2] = 80
                for idx in range(24):
                    frame = av.VideoFrame.from_ndarray(base, format="rgb24")
                    frame.pts = idx
                    frame.time_base = Fraction(1, fps)
                    container.mux(stream.encode(frame))
                container.mux(stream.encode(None))

            cues = [
                {
                    "id": "c1",
                    "source": "timed_text",
                    "start": 0.5,
                    "end": 1.0,
                    "start_ms": 500,
                    "end_ms": 1000,
                    "text": "BURNED IN CAPTION",
                    "speaker": "",
                    "display_text": "BURNED IN CAPTION",
                }
            ]
            renderer = CaptionBurnInRenderer(cues)
            report = {}
            written, _note = media.build_full_video(
                out_path,
                [src_path],
                None,
                16,
                report=report,
                caption_burn_in=renderer,
            )
            self.assertEqual(written, out_path)
            self.assertFalse(report.get("copy"))
            self.assertEqual(report.get("frames"), 24)

            decoded = []
            with av.open(out_path) as container:
                for frame in container.decode(video=0):
                    decoded.append(frame.to_ndarray(format="rgb24"))
            self.assertEqual(len(decoded), 24)
            # Frame 2 (t = 2/24 = 0.083s) is before caption => uniform dark teal (max < 110)
            self.assertLess(int(decoded[2][height // 2 :, :, :].max()), 110)
            # Frame 16 (t = 16/24 = 0.667s) has burned-in white caption text in lower half (max > 200)
            self.assertGreater(int(decoded[16][height // 2 :, :, :].max()), 200)

    def test_multitrack_overlapping_cutaway_and_overlap_switch_with_insert_bridge(self):
        from h3_continuity import subtitles

        rec_file = {"type": "input", "subfolder": "", "filename": "vo.wav"}
        # V1: b1 [0, 96) (4s), b3 [96, 144) (2s); V2 (top track): b2 [24, 48) (1s cutaway over b1).
        # Active insert bridge of 24 frames (1s) before b3 at frame 96.
        timeline = SimpleNamespace(
            tracks=[
                {"id": "v1", "type": "video", "name": "V1"},
                {"id": "v2", "type": "video", "name": "V2"},
            ],
            placements={
                "b1": {"id": "b1", "track": "v1", "start": 0, "end": 96},
                "b2": {"id": "b2", "track": "v2", "start": 24, "end": 48},
                "b3": {"id": "b3", "track": "v1", "start": 96, "end": 144},
            },
            boxes=[
                SimpleNamespace(id="b1", frames=96),
                SimpleNamespace(id="b2", frames=24),
                SimpleNamespace(id="b3", frames=48),
            ],
            trim_in=[0, 0, 0],
            trim_out=[None, None, None],
            all_bridges=[{"before": "b3", "mode": "insert", "frames": 24, "bypass": False}],
            bridges=[{"before": "b3", "mode": "insert", "frames": 24, "bypass": False}],
            overlap_switches=[],
            audio_clips=[
                {
                    "slot": "audio1",
                    "file": rec_file,
                    "start": 0.0,
                    "source_start": 0.0,
                    "duration": 7.0,
                    "through_bridges": True,
                }
            ],
            disabled_refs=set(),
            reference_replacements={},
            pictures=[],
            voice_clips=[],
            dialogue={
                "version": 1,
                "cues": [
                    {
                        "id": "d_cutaway",
                        "recording": {"slot": "audio1", "file": rec_file},
                        "start": 1.25,
                        "end": 1.75,
                        "text": "During V2 cutaway",
                        "speaker": "",
                        "portrayal": "voiceover",
                    },
                    {
                        "id": "d_after_cutaway",
                        "recording": {"slot": "audio1", "file": rec_file},
                        "start": 2.5,
                        "end": 3.0,
                        "text": "Back on V1",
                        "speaker": "",
                        "portrayal": "voiceover",
                    },
                    {
                        "id": "d_after_bridge",
                        "recording": {"slot": "audio1", "file": rec_file},
                        "start": 5.25,
                        "end": 5.75,
                        "text": "After insert bridge",
                        "speaker": "",
                        "portrayal": "voiceover",
                    },
                ],
                "observed": [],
            },
            timed_text=None,
            text_lanes=[],
        )

        # Verify _output_parts emits a single winning owner per interval (sum(cov.frames) == part.frames).
        bp = subtitles._box_placements(timeline)
        spans = subtitles._output_spans(timeline, active_bridges={"b3"})
        parts = subtitles._output_parts(timeline, bp, spans)
        for part in parts:
            if part["coverage"]:
                self.assertEqual(len(part["coverage"]), 1)
                self.assertEqual(sum(c["frames"] for c in part["coverage"]), part["frames"])
        owners = [(p["coverage"][0]["box"] if p["coverage"] else None, p["frames"], p["inserted"]) for p in parts]
        self.assertEqual(
            owners,
            [
                ("b1", 24, False),
                ("b2", 24, False),
                ("b1", 48, False),
                (None, 24, True),
                ("b3", 48, False),
            ],
        )

        # Cues must align to exact output timestamps without being shifted late by the V1/V2 overlap.
        cues = subtitles.collect_cues(timeline, source="dialogue", active_bridges={"b3"})
        by_id = {c["id"]: c for c in cues}
        self.assertEqual((by_id["d_cutaway"]["start_ms"], by_id["d_cutaway"]["end_ms"]), (1250, 1750))
        self.assertEqual((by_id["d_after_cutaway"]["start_ms"], by_id["d_after_cutaway"]["end_ms"]), (2500, 3000))
        self.assertEqual((by_id["d_after_bridge"]["start_ms"], by_id["d_after_bridge"]["end_ms"]), (5250, 5750))

        # With an overlap_switch switching from b1 to b2 at frame 36, b1 owns [24, 36) and b2 owns [36, 48).
        timeline.overlap_switches = [
            {"id": "sw1", "from": "b1", "to": "b2", "at": 36, "fade": 0, "sound": "screen"}
        ]
        parts_sw = subtitles._output_parts(timeline, bp, spans)
        owners_sw = [(p["coverage"][0]["box"] if p["coverage"] else None, p["frames"]) for p in parts_sw]
        self.assertEqual(
            owners_sw,
            [("b1", 24), ("b1", 12), ("b2", 12), ("b1", 48), (None, 24), ("b3", 48)],
        )

    def test_trimmed_box_windows_offsets_with_insert_bridge(self):
        from h3_continuity import subtitles

        rec_file = {"type": "input", "subfolder": "", "filename": "trimmed.wav"}
        # Tracks mode: b1 has played=72f (3.0s) with trim_in=24f (1.0s) => visible [24, 72) (2.0s), base_start=0.0s.
        # b2 has played=48f (2.0s) at [72, 120), with a 24f (1.0s) active insert bridge before b2.
        # Note: output starts at timeline frame 0, so [0, 24) is gap (1.0s), [24, 72) is b1 (2.0s),
        # [72, 96) output is bridge (1.0s), [96, 144) output is b2 (2.0s).
        timeline = SimpleNamespace(
            tracks=[{"id": "v1", "type": "video", "name": "V1"}],
            placements={
                "b1": {"id": "b1", "track": "v1", "start": 24, "end": 72},
                "b2": {"id": "b2", "track": "v1", "start": 72, "end": 120},
            },
            boxes=[
                SimpleNamespace(id="b1", frames=72),
                SimpleNamespace(id="b2", frames=48),
            ],
            trim_in=[24, 0],
            trim_out=[None, None],
            all_bridges=[{"before": "b2", "mode": "insert", "frames": 24, "bypass": False}],
            bridges=[{"before": "b2", "mode": "insert", "frames": 24, "bypass": False}],
            overlap_switches=[],
            audio_clips=[
                {
                    "slot": "audio1",
                    "file": rec_file,
                    "start": 0.0,
                    "source_start": 0.0,
                    "duration": 5.0,
                    "box_windows": {
                        "version": 1,
                        "source": rec_file,
                        "placement": {"start": 0.0, "source_start": 0.0, "duration": 5.0},
                        "by_box": {
                            # offset is relative to b1's base_start (0.0s); visible part starts at offset=1.0s
                            "b1": {"offset": 1.0, "source_start": 1.0, "duration": 2.0},
                            "b2": {"offset": 0.0, "source_start": 3.0, "duration": 2.0},
                        },
                    },
                }
            ],
            disabled_refs=set(),
            reference_replacements={},
            pictures=[],
            voice_clips=[],
            dialogue={
                "version": 1,
                "cues": [
                    {
                        "id": "d_b1",
                        "recording": {"slot": "audio1", "file": rec_file},
                        "start": 1.5,
                        "end": 2.0,
                        "text": "Inside trimmed b1",
                        "speaker": "",
                        "portrayal": "on_screen",
                    },
                    {
                        "id": "d_b2",
                        "recording": {"slot": "audio1", "file": rec_file},
                        "start": 3.5,
                        "end": 4.0,
                        "text": "Inside b2 after bridge",
                        "speaker": "",
                        "portrayal": "on_screen",
                    },
                ],
                "observed": [],
            },
            timed_text=None,
            text_lanes=[],
        )

        cues = subtitles.collect_cues(timeline, source="dialogue", active_bridges={"b2"})
        by_id = {c["id"]: c for c in cues}
        # [0, 24) is 1.0s leading gap; b1 plays at output [1.0, 3.0) with first=trim_in=24f (1.0s).
        # Source 1.5..2.0 is 0.5s into visible b1 => output 1.5..2.0s (NOT shifted by trim_in to 2.5..3.0s).
        self.assertEqual((by_id["d_b1"]["start_ms"], by_id["d_b1"]["end_ms"]), (1500, 2000))
        # Bridge plays at output [3.0, 4.0); b2 plays at output [4.0, 6.0) with source 3.0..5.0.
        # Source 3.5..4.0 is 0.5s into b2 => output 4.5..5.0s.
        self.assertEqual((by_id["d_b2"]["start_ms"], by_id["d_b2"]["end_ms"]), (4500, 5000))

    def test_unrendered_bridge_active_bridges_empty_does_not_shift_through_bridges(self):
        from h3_continuity import subtitles

        rec_file = {"type": "input", "subfolder": "", "filename": "through.wav"}
        timeline = SimpleNamespace(
            tracks=None,
            placements=None,
            boxes=[
                SimpleNamespace(id="b1", frames=48),
                SimpleNamespace(id="b2", frames=48),
            ],
            trim_in=[0, 0],
            trim_out=[None, None],
            all_bridges=[{"before": "b2", "mode": "insert", "frames": 24, "bypass": False}],
            bridges=[{"before": "b2", "mode": "insert", "frames": 24, "bypass": False}],
            overlap_switches=[],
            audio_clips=[
                {
                    "slot": "audio1",
                    "file": rec_file,
                    "start": 0.0,
                    "source_start": 0.0,
                    "duration": 5.0,
                    "through_bridges": True,
                }
            ],
            disabled_refs=set(),
            reference_replacements={},
            pictures=[],
            voice_clips=[],
            dialogue={
                "version": 1,
                "cues": [
                    {
                        "id": "d_b2",
                        "recording": {"slot": "audio1", "file": rec_file},
                        "start": 2.5,
                        "end": 3.0,
                        "text": "Spoken on box 2",
                        "speaker": "",
                        "portrayal": "voiceover",
                    }
                ],
                "observed": [],
            },
            timed_text={
                "enabled": True,
                "sync_audio": True,
                "audio_slot": "audio1",
                "cues": [
                    {"id": "t_b2", "start": 2.5, "end": 3.0, "text": "Synced timed text"},
                ],
            },
            text_lanes=[],
        )

        # Unrendered bridge (active_bridges=set()): neither dialogue nor synced timed_text should shift.
        cues_unrendered = subtitles.collect_cues(timeline, source="both", active_bridges=set())
        by_id_unrendered = {c["id"]: c for c in cues_unrendered}
        self.assertEqual((by_id_unrendered["d_b2"]["start_ms"], by_id_unrendered["d_b2"]["end_ms"]), (2500, 3000))
        self.assertEqual((by_id_unrendered["t_b2"]["start_ms"], by_id_unrendered["t_b2"]["end_ms"]), (2500, 3000))

        # Now test a cue that lies after the bridge on box 2 (source 3.5..4.0):
        # With active_bridges=set(), b2 hears source 2.0..4.0 at timeline 2.0..4.0 => cue is at 3.5..4.0s.
        # With active_bridges={"b2"}, b2 hears source 3.0..5.0 at output 3.0..5.0 => cue is ALSO at 3.5..4.0s,
        # while a non-through-bridges cue at source 2.5..3.0 shifts from 2.5..3.0s to 3.5..4.0s!
        timeline.audio_clips[0]["through_bridges"] = False
        spec = {"export_subtitles": True, "subtitle_format": "srt", "subtitle_source": "both"}
        spec_unrendered = subtitles.attach_subtitle_digest(spec, timeline, active_bridges=set())
        spec_rendered = subtitles.attach_subtitle_digest(spec, timeline, active_bridges={"b2"})
        self.assertNotEqual(spec_unrendered["subtitle_digest"], spec_rendered["subtitle_digest"])

    def test_trimmed_box_windows_and_multitrack_cutaway_without_insert_bridge(self):
        from h3_continuity import subtitles

        rec_file = {"type": "input", "subfolder": "", "filename": "trim_no_bridge.wav"}
        # Legacy mode (no tracks, no insert bridge):
        # b1 has played=96f (4.0s), trim_in=24f (1.0s), trim_out=72f (3.0s) => visible 48f (2.0s) at output [0.0, 2.0).
        # Source 0.0..4.0 is locked to b1 starting at offset 0.0:
        # - head cue [0.25, 0.75) is trimmed off by trim_in=1.0s -> must NOT leak
        # - visible cue [1.5, 2.0) is 0.5s into visible b1 -> output [0.5, 1.0) (NOT shifted to [1.5, 2.0))
        # - tail cue [3.25, 3.75) is trimmed off by trim_out=3.0s -> must NOT leak
        legacy_tl = SimpleNamespace(
            tracks=None,
            placements=None,
            boxes=[SimpleNamespace(id="b1", frames=96)],
            trim_in=[24],
            trim_out=[72],
            all_bridges=[],
            bridges=[],
            overlap_switches=[],
            audio_clips=[
                {
                    "slot": "audio1",
                    "file": rec_file,
                    "start": 0.0,
                    "source_start": 0.0,
                    "duration": 4.0,
                    "box_windows": {
                        "version": 1,
                        "source": rec_file,
                        "placement": {"start": 0.0, "source_start": 0.0, "duration": 4.0},
                        "by_box": {
                            "b1": {"offset": 0.0, "source_start": 0.0, "duration": 4.0},
                        },
                    },
                }
            ],
            disabled_refs=set(),
            reference_replacements={},
            pictures=[],
            voice_clips=[],
            dialogue={
                "version": 1,
                "cues": [
                    {
                        "id": "d_head",
                        "recording": {"slot": "audio1", "file": rec_file},
                        "start": 0.25,
                        "end": 0.75,
                        "text": "Trimmed head",
                        "speaker": "",
                        "portrayal": "on_screen",
                    },
                    {
                        "id": "d_vis",
                        "recording": {"slot": "audio1", "file": rec_file},
                        "start": 1.5,
                        "end": 2.0,
                        "text": "Visible middle",
                        "speaker": "",
                        "portrayal": "on_screen",
                    },
                    {
                        "id": "d_tail",
                        "recording": {"slot": "audio1", "file": rec_file},
                        "start": 3.25,
                        "end": 3.75,
                        "text": "Trimmed tail",
                        "speaker": "",
                        "portrayal": "on_screen",
                    },
                ],
                "observed": [],
            },
            timed_text={
                "enabled": True,
                "sync_audio": True,
                "audio_slot": "audio1",
                "cues": [
                    {"id": "t_head", "start": 0.25, "end": 0.75, "text": "Trimmed head text"},
                    {"id": "t_vis", "start": 1.5, "end": 2.0, "text": "Visible middle text"},
                    {"id": "t_tail", "start": 3.25, "end": 3.75, "text": "Trimmed tail text"},
                ],
            },
            text_lanes=[],
        )

        cues = subtitles.collect_cues(legacy_tl, source="both")
        by_id = {c["id"]: c for c in cues}
        self.assertEqual(set(by_id.keys()), {"d_vis", "t_vis"})
        self.assertEqual((by_id["d_vis"]["start_ms"], by_id["d_vis"]["end_ms"]), (500, 1000))
        self.assertEqual((by_id["t_vis"]["start_ms"], by_id["t_vis"]["end_ms"]), (500, 1000))

        # Disabled audio slot must be honored in timed_text on_output branch too.
        legacy_tl.disabled_refs = {"audio1"}
        self.assertEqual(subtitles.collect_cues(legacy_tl, source="both"), [])

        # Multi-track cutaway WITHOUT any insert bridge:
        # V1: b1 [0, 96) (4.0s) with box_windows audio covering 0.0..4.0.
        # V2 (top track): b2 [24, 48) (1.0s cutaway occluding b1 from 1.0..2.0s).
        # Cue inside [1.25, 1.75) on b1 is occluded by V2 and must NOT leak; cue [2.5, 3.0) survives at 2.5..3.0s.
        cutaway_tl = SimpleNamespace(
            tracks=[
                {"id": "v1", "type": "video", "name": "V1"},
                {"id": "v2", "type": "video", "name": "V2"},
            ],
            placements={
                "b1": {"id": "b1", "track": "v1", "start": 0, "end": 96},
                "b2": {"id": "b2", "track": "v2", "start": 24, "end": 48},
            },
            boxes=[
                SimpleNamespace(id="b1", frames=96),
                SimpleNamespace(id="b2", frames=24),
            ],
            trim_in=[0, 0],
            trim_out=[None, None],
            all_bridges=[],
            bridges=[],
            overlap_switches=[],
            audio_clips=[
                {
                    "slot": "audio1",
                    "file": rec_file,
                    "start": 0.0,
                    "source_start": 0.0,
                    "duration": 4.0,
                    "box_windows": {
                        "version": 1,
                        "source": rec_file,
                        "placement": {"start": 0.0, "source_start": 0.0, "duration": 4.0},
                        "by_box": {
                            "b1": {"offset": 0.0, "source_start": 0.0, "duration": 4.0},
                        },
                    },
                }
            ],
            disabled_refs=set(),
            reference_replacements={},
            pictures=[],
            voice_clips=[],
            dialogue={
                "version": 1,
                "cues": [
                    {
                        "id": "d_occluded",
                        "recording": {"slot": "audio1", "file": rec_file},
                        "start": 1.25,
                        "end": 1.75,
                        "text": "Occluded by V2",
                        "speaker": "",
                        "portrayal": "on_screen",
                    },
                    {
                        "id": "d_after",
                        "recording": {"slot": "audio1", "file": rec_file},
                        "start": 2.5,
                        "end": 3.0,
                        "text": "After V2 cutaway",
                        "speaker": "",
                        "portrayal": "on_screen",
                    },
                ],
                "observed": [],
            },
            timed_text={
                "enabled": True,
                "sync_audio": True,
                "audio_slot": "audio1",
                "cues": [
                    {"id": "t_occluded", "start": 1.25, "end": 1.75, "text": "Occluded text"},
                    {"id": "t_after", "start": 2.5, "end": 3.0, "text": "After cutaway text"},
                ],
            },
            text_lanes=[],
        )
        cutaway_cues = subtitles.collect_cues(cutaway_tl, source="both")
        cutaway_by_id = {c["id"]: c for c in cutaway_cues}
        self.assertEqual(set(cutaway_by_id.keys()), {"d_after", "t_after"})
        self.assertEqual((cutaway_by_id["d_after"]["start_ms"], cutaway_by_id["d_after"]["end_ms"]), (2500, 3000))
        self.assertEqual((cutaway_by_id["t_after"]["start_ms"], cutaway_by_id["t_after"]["end_ms"]), (2500, 3000))

    def test_track_mode_range_export_with_unrendered_insert_bridge_before_in_frame(self):
        from h3_continuity import subtitles

        rec_file = {"type": "input", "subfolder": "", "filename": "track_range.wav"}
        # Track mode: b1 [0, 48) (2.0s), unrendered insert bridge 24f (1.0s) before b2, b2 [48, 96) (2.0s).
        # tracks.output_spans allocates output frames [0, 48) for b1, [48, 72) for bridge, [72, 120) for b2
        # regardless of active_bridges (matching track_output.py and _range_scope()).
        timeline = SimpleNamespace(
            tracks=[{"id": "v1", "type": "video", "name": "V1"}],
            placements={
                "b1": {"id": "b1", "track": "v1", "start": 0, "end": 48},
                "b2": {"id": "b2", "track": "v1", "start": 48, "end": 96},
            },
            boxes=[
                SimpleNamespace(id="b1", frames=48),
                SimpleNamespace(id="b2", frames=48),
            ],
            trim_in=[0, 0],
            trim_out=[None, None],
            all_bridges=[{"before": "b2", "mode": "insert", "frames": 24, "bypass": False}],
            bridges=[{"before": "b2", "mode": "insert", "frames": 24, "bypass": False}],
            overlap_switches=[],
            audio_clips=[
                {
                    "slot": "audio1",
                    "file": rec_file,
                    "start": 0.0,
                    "source_start": 0.0,
                    "duration": 4.0,
                    "through_bridges": False,
                }
            ],
            disabled_refs=set(),
            reference_replacements={},
            pictures=[],
            voice_clips=[],
            dialogue={
                "version": 1,
                "cues": [
                    {
                        "id": "d_b2",
                        "recording": {"slot": "audio1", "file": rec_file},
                        "start": 2.5,
                        "end": 3.0,
                        "text": "Dialogue on b2",
                        "speaker": "",
                        "portrayal": "on_screen",
                    }
                ],
                "observed": [],
            },
            timed_text=None,
            text_lanes=[],
        )

        # Even with active_bridges=set() (bridge unrendered), track mode allocates [48, 72) for the bridge,
        # so d_b2 sits at output [3.5, 4.0) (frames 84..96).
        # Exporting range [in_frame=72, out_frame=120) (output [3.0, 5.0)) zero-shifts d_b2 to [0.5, 1.0).
        cues = subtitles.collect_cues(
            timeline,
            source="dialogue",
            in_frame=72,
            out_frame=120,
            active_bridges=set(),
        )
        self.assertEqual(len(cues), 1)
        self.assertEqual(cues[0]["id"], "d_b2")
        self.assertEqual((cues[0]["start_ms"], cues[0]["end_ms"]), (500, 1000))

    def test_caption_burn_in_hdr_pq_and_hlg_luminance_mapping_and_cache(self):
        try:
            import numpy as np
            from PIL import Image  # noqa: F401
        except ImportError:
            self.skipTest("numpy or Pillow not available in this Python environment")

        from h3_continuity import subtitles
        from h3_continuity.subtitles import CaptionBurnInRenderer

        # Direct transfer-function checks on black, mid-gray, white, and saturated primaries.
        swatches = np.array(
            [[
                [0.0, 0.0, 0.0],
                [0.5, 0.5, 0.5],
                [1.0, 1.0, 1.0],
                [1.0, 0.0, 0.0],
                [0.0, 1.0, 0.0],
                [0.0, 0.0, 1.0],
            ]],
            dtype=np.float32,
        )
        pq_swatches = subtitles._srgb_overlay_to_target_space(swatches, "HDR PQ")
        hlg_swatches = subtitles._srgb_overlay_to_target_space(swatches, "HDR")

        # Expected BT.2408 values (BT.709 sRGB -> BT.2020 linear -> PQ 203 nits / HLG inverse OOTF + OETF).
        expected_pq = np.array(
            [
                [0.0, 0.0, 0.0],
                [0.427019, 0.427019, 0.427019],
                [0.580689, 0.580689, 0.580689],
                [0.532546, 0.327023, 0.220070],
                [0.468230, 0.571939, 0.347333],
                [0.289649, 0.196805, 0.569194],
            ],
            dtype=np.float32,
        )
        expected_hlg = np.array(
            [
                [0.0, 0.0, 0.0],
                [0.468876, 0.468875, 0.468876],
                [0.749877, 0.749877, 0.749877],
                [0.708537, 0.266549, 0.129825],
                [0.524807, 0.744368, 0.271909],
                [0.230917, 0.118265, 0.813352],
            ],
            dtype=np.float32,
        )
        self.assertTrue(np.allclose(pq_swatches[0], expected_pq, atol=1e-4))
        self.assertTrue(np.allclose(hlg_swatches[0], expected_hlg, atol=1e-4))

        # Optional parity check against torch-based h3_continuity.color.convert when torch is installed.
        try:
            import torch
            from h3_continuity import color as h3_color
        except ImportError:
            torch = None
            h3_color = None
        if torch is not None and h3_color is not None:
            t_swatches = torch.from_numpy(swatches)
            pq_ref = h3_color.convert(t_swatches, "sRGB", "HDR PQ").numpy()
            hlg_ref = h3_color.convert(t_swatches, "sRGB", "HDR").numpy()
            self.assertTrue(np.allclose(pq_swatches, pq_ref, atol=1e-5))
            self.assertTrue(np.allclose(hlg_swatches, hlg_ref, atol=1e-5))

        cues = [
            {
                "id": "c1",
                "source": "timed_text",
                "start": 0.0,
                "end": 2.0,
                "start_ms": 0,
                "end_ms": 2000,
                "text": "BRIGHT WHITE CAPTION",
                "speaker": "",
                "display_text": "BRIGHT WHITE CAPTION",
            }
        ]
        renderer = CaptionBurnInRenderer(cues)
        base_f32 = np.full((180, 320, 3), 0.05, dtype=np.float32)
        base_u8 = np.full((180, 320, 3), 13, dtype=np.uint8)

        # Default sRGB behavior preserved for both float32 and uint8; non-HDR spaces normalize to "sRGB".
        out_srgb_default = renderer.apply(base_f32, 0.5)
        out_srgb_explicit = renderer.apply(base_f32, 0.5, target_space="sRGB")
        out_non_hdr = renderer.apply(base_f32, 0.5, target_space="Rec.709")
        self.assertTrue(np.array_equal(out_srgb_default, out_srgb_explicit))
        self.assertTrue(np.array_equal(out_srgb_default, out_non_hdr))
        self.assertGreater(float(out_srgb_default[90:, :, :].max()), 0.95)

        out_u8 = renderer.apply(base_u8, 0.5)
        self.assertEqual(out_u8.dtype, np.uint8)
        self.assertGreaterEqual(int(out_u8[90:, :, :].max()), 245)

        # HDR PQ maps white caption text near 0.5807 (203 nits), well below 1.0 peak white.
        out_pq = renderer.apply(base_f32, 0.5, target_space="HDR PQ")
        pq_peak = float(out_pq[90:, :, :].max())
        self.assertAlmostEqual(pq_peak, 0.5807, delta=0.015)
        self.assertLess(pq_peak, 0.65)

        # HDR (HLG) maps white caption text near 0.75 reference white, well below 1.0 peak signal.
        out_hlg = renderer.apply(base_f32, 0.5, target_space="HDR")
        hlg_peak = float(out_hlg[90:, :, :].max())
        self.assertAlmostEqual(hlg_peak, 0.75, delta=0.015)
        self.assertLess(hlg_peak, 0.80)

        # Cache keys normalize non-HDR spaces to "sRGB" and distinguish HDR PQ / HDR cleanly.
        self.assertEqual(len(renderer._cache), 3)
        cached_spaces = {key[3] for key in renderer._cache}
        self.assertEqual(cached_spaces, {"sRGB", "HDR PQ", "HDR"})
        # HDR cache entries must not pin the discarded 4-channel sRGB rgba buffer via alpha_ov.base.
        for key, (_rgb_ov, alpha_ov) in renderer._cache.items():
            if key[3] in ("HDR", "HDR PQ"):
                self.assertIsNone(alpha_ov.base)

    def test_subtitles_has_no_torch_imports_and_callers_pass_target_space(self):
        import ast

        repo_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        subtitles_path = os.path.join(repo_root, "h3_continuity", "subtitles.py")
        with open(subtitles_path, "r", encoding="utf-8") as fh:
            subtitles_tree = ast.parse(fh.read(), filename=subtitles_path)
        for node in ast.walk(subtitles_tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    self.assertNotEqual(alias.name.split(".")[0], "torch")
            elif isinstance(node, ast.ImportFrom) and node.module:
                self.assertNotEqual(node.module.split(".")[0], "torch")

        # Verify media.py and track_output.py pass target_space into every caption burn-in .apply() call.
        expected_callers = [
            (os.path.join(repo_root, "h3_continuity", "media.py"), "caption_burn_in", "space"),
            (os.path.join(repo_root, "h3_continuity", "track_output.py"), "caption_renderer", "target_space"),
        ]
        for path, obj_name, arg_var in expected_callers:
            with open(path, "r", encoding="utf-8") as fh:
                tree = ast.parse(fh.read(), filename=path)
            apply_calls = [
                node
                for node in ast.walk(tree)
                if isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "apply"
                and isinstance(node.func.value, ast.Name)
                and node.func.value.id == obj_name
            ]
            self.assertGreaterEqual(len(apply_calls), 1, f"Expected {obj_name}.apply call in {path}")
            for call in apply_calls:
                kw = {k.arg: k.value for k in call.keywords if k.arg is not None}
                self.assertIn("target_space", kw, f"{obj_name}.apply in {path} must pass target_space")
                self.assertIsInstance(kw["target_space"], ast.Name)
                self.assertEqual(kw["target_space"].id, arg_var)

    def test_retimed_slow_fast_and_reversed_subtitles_and_audio_windows(self):
        from h3_continuity import audio_windows, subtitles

        rec_file = {"type": "input", "subfolder": "", "filename": "retime.wav"}

        # 1. Slowed (0.5x: 48f -> 96f = 4.0s) + inserted bridge (24f = 1.0s) + Sped-up (2.0x: 96f -> 48f = 2.0s)
        #    with through_bridges=True soundtrack spanning all 7.0s.
        tl_speed = SimpleNamespace(
            tracks=None,
            placements=None,
            boxes=[
                SimpleNamespace(id="b_slow", frames=48),
                SimpleNamespace(id="b_fast", frames=96),
            ],
            trim_in=[0, 0],
            trim_out=[None, None],
            speed=[0.5, 2.0],
            reverse=[False, False],
            freeze=[None, None],
            all_bridges=[{"before": "b_fast", "mode": "insert", "frames": 24, "bypass": False}],
            bridges=[{"before": "b_fast", "mode": "insert", "frames": 24, "bypass": False}],
            overlap_switches=[],
            audio_clips=[
                {
                    "slot": "audio1",
                    "file": rec_file,
                    "start": 0.0,
                    "source_start": 0.0,
                    "duration": 7.0,
                    "through_bridges": True,
                }
            ],
            disabled_refs=set(),
            reference_replacements={},
            pictures=[],
            voice_clips=[],
            dialogue={
                "version": 1,
                "cues": [
                    {
                        "id": "d_slow_tail",
                        "recording": {"slot": "audio1", "file": rec_file},
                        "start": 3.0,
                        "end": 3.5,
                        "text": "Late inside slowed clip",
                        "speaker": "",
                        "portrayal": "voiceover",
                    },
                    {
                        "id": "d_fast",
                        "recording": {"slot": "audio1", "file": rec_file},
                        "start": 5.5,
                        "end": 6.0,
                        "text": "Inside sped-up clip after bridge",
                        "speaker": "",
                        "portrayal": "voiceover",
                    },
                ],
                "observed": [],
            },
            timed_text={
                "enabled": True,
                "sync_audio": True,
                "audio_slot": "audio1",
                "cues": [
                    {"id": "t_slow_tail", "start": 3.0, "end": 3.5, "text": "Slow tail text"},
                    {"id": "t_fast", "start": 5.5, "end": 6.0, "text": "Fast post-bridge text"},
                ],
            },
            text_lanes=[],
        )

        bp = subtitles._box_placements(tl_speed)
        spans = subtitles._output_spans(tl_speed, active_bridges={"b_fast"})
        audio_boxes = subtitles._audio_box_spans_from_spans(bp, spans)
        self.assertEqual(
            audio_boxes,
            [
                {"id": "b_slow", "start": 0.0, "duration": 4.0},
                {"id": "b_fast", "start": 4.0, "duration": 2.0, "inserted": 1.0},
            ],
        )
        parts = subtitles._output_parts(tl_speed, bp, spans)
        self.assertEqual(parts[0]["coverage"][0]["speed"], 0.5)
        self.assertEqual(parts[2]["coverage"][0]["speed"], 2.0)

        # through_bridges output spans the full 7.0s without truncating slowed b_slow or overlapping b_fast
        resolved = audio_windows.resolve(tl_speed.audio_clips[0], audio_boxes)
        out_wins = audio_windows.coalesce(audio_windows.on_output(tl_speed.audio_clips[0], resolved, parts))
        self.assertEqual(len(out_wins), 1)
        self.assertAlmostEqual(out_wins[0]["start"], 0.0, places=6)
        self.assertAlmostEqual(out_wins[0]["source_start"], 0.0, places=6)
        self.assertAlmostEqual(out_wins[0]["duration"], 7.0, places=6)

        cues = subtitles.collect_cues(tl_speed, source="both", active_bridges={"b_fast"})
        by_id = {c["id"]: c for c in cues}
        self.assertEqual((by_id["d_slow_tail"]["start_ms"], by_id["d_slow_tail"]["end_ms"]), (3000, 3500))
        self.assertEqual((by_id["t_slow_tail"]["start_ms"], by_id["t_slow_tail"]["end_ms"]), (3000, 3500))
        self.assertEqual((by_id["d_fast"]["start_ms"], by_id["d_fast"]["end_ms"]), (5500, 6000))
        self.assertEqual((by_id["t_fast"]["start_ms"], by_id["t_fast"]["end_ms"]), (5500, 6000))

        # 2. Locked audio on a reversed clip before an inserted bridge + forward clip after bridge:
        #    cues inside the reversed clip play in reversed order; post-bridge cue shifts by bridge duration.
        tl_rev = SimpleNamespace(
            tracks=None,
            placements=None,
            boxes=[
                SimpleNamespace(id="b_rev", frames=96),
                SimpleNamespace(id="b_fwd", frames=48),
            ],
            trim_in=[0, 0],
            trim_out=[None, None],
            speed=[1.0, 1.0],
            reverse=[True, False],
            freeze=[None, None],
            all_bridges=[{"before": "b_fwd", "mode": "insert", "frames": 24, "bypass": False}],
            bridges=[{"before": "b_fwd", "mode": "insert", "frames": 24, "bypass": False}],
            overlap_switches=[],
            audio_clips=[
                {
                    "slot": "audio1",
                    "file": rec_file,
                    "start": 0.0,
                    "source_start": 0.0,
                    "duration": 6.0,
                    "box_windows": {
                        "version": 1,
                        "source": rec_file,
                        "placement": {"start": 0.0, "source_start": 0.0, "duration": 6.0},
                        "by_box": {
                            "b_rev": {"offset": 0.0, "source_start": 0.0, "duration": 4.0},
                            "b_fwd": {"offset": 0.0, "source_start": 4.0, "duration": 2.0},
                        },
                    },
                }
            ],
            disabled_refs=set(),
            reference_replacements={},
            pictures=[],
            voice_clips=[],
            dialogue={
                "version": 1,
                "cues": [
                    {
                        "id": "d_first",
                        "recording": {"slot": "audio1", "file": rec_file},
                        "start": 0.5,
                        "end": 1.5,
                        "text": "First spoken",
                        "speaker": "",
                        "portrayal": "on_screen",
                    },
                    {
                        "id": "d_second",
                        "recording": {"slot": "audio1", "file": rec_file},
                        "start": 2.5,
                        "end": 3.5,
                        "text": "Second spoken",
                        "speaker": "",
                        "portrayal": "on_screen",
                    },
                    {
                        "id": "d_after",
                        "recording": {"slot": "audio1", "file": rec_file},
                        "start": 4.5,
                        "end": 5.0,
                        "text": "After bridge",
                        "speaker": "",
                        "portrayal": "on_screen",
                    },
                ],
                "observed": [],
            },
            timed_text={
                "enabled": True,
                "sync_audio": True,
                "audio_slot": "audio1",
                "cues": [
                    {"id": "t_first", "start": 0.5, "end": 1.5, "text": "First title"},
                    {"id": "t_second", "start": 2.5, "end": 3.5, "text": "Second title"},
                ],
            },
            text_lanes=[],
        )

        rev_cues = subtitles.collect_cues(tl_rev, source="both", active_bridges={"b_fwd"})
        rev_by_id = {c["id"]: c for c in rev_cues}
        # Reversed 4.0s clip: [2.5, 3.5) plays first at [0.5, 1.5); [0.5, 1.5) plays second at [2.5, 3.5).
        self.assertEqual((rev_by_id["d_second"]["start_ms"], rev_by_id["d_second"]["end_ms"]), (500, 1500))
        self.assertEqual((rev_by_id["d_first"]["start_ms"], rev_by_id["d_first"]["end_ms"]), (2500, 3500))
        self.assertEqual((rev_by_id["t_second"]["start_ms"], rev_by_id["t_second"]["end_ms"]), (500, 1500))
        self.assertEqual((rev_by_id["t_first"]["start_ms"], rev_by_id["t_first"]["end_ms"]), (2500, 3500))
        # Bridge occupies [4.0, 5.0); b_fwd occupies [5.0, 7.0) with source [4.0, 6.0) => [4.5, 5.0) at [5.5, 6.0).
        self.assertEqual((rev_by_id["d_after"]["start_ms"], rev_by_id["d_after"]["end_ms"]), (5500, 6000))

        # 3. Multi-track cutaway occluding the first half [0, 2.0s) of a reversed 4.0s clip:
        #    [2.5, 3.5) (which plays during [0.5, 1.5)) is occluded; [0.5, 1.5) (at [2.5, 3.5)) survives.
        tl_rev_cutaway = SimpleNamespace(
            tracks=[
                {"id": "v1", "type": "video", "name": "V1"},
                {"id": "v2", "type": "video", "name": "V2"},
            ],
            placements={
                "b_rev": {"id": "b_rev", "track": "v1", "start": 0, "end": 96},
                "b_cut": {"id": "b_cut", "track": "v2", "start": 0, "end": 48},
            },
            boxes=[
                SimpleNamespace(id="b_rev", frames=96),
                SimpleNamespace(id="b_cut", frames=48),
            ],
            trim_in=[0, 0],
            trim_out=[None, None],
            speed=[1.0, 1.0],
            reverse=[True, False],
            freeze=[None, None],
            all_bridges=[],
            bridges=[],
            overlap_switches=[],
            audio_clips=[
                {
                    "slot": "audio1",
                    "file": rec_file,
                    "start": 0.0,
                    "source_start": 0.0,
                    "duration": 4.0,
                    "box_windows": {
                        "version": 1,
                        "source": rec_file,
                        "placement": {"start": 0.0, "source_start": 0.0, "duration": 4.0},
                        "by_box": {
                            "b_rev": {"offset": 0.0, "source_start": 0.0, "duration": 4.0},
                        },
                    },
                }
            ],
            disabled_refs=set(),
            reference_replacements={},
            pictures=[],
            voice_clips=[],
            dialogue={
                "version": 1,
                "cues": [
                    {
                        "id": "d_survives",
                        "recording": {"slot": "audio1", "file": rec_file},
                        "start": 0.5,
                        "end": 1.5,
                        "text": "Visible in second half of reversed clip",
                        "speaker": "",
                        "portrayal": "on_screen",
                    },
                    {
                        "id": "d_occluded",
                        "recording": {"slot": "audio1", "file": rec_file},
                        "start": 2.5,
                        "end": 3.5,
                        "text": "Occluded by V2 cutaway",
                        "speaker": "",
                        "portrayal": "on_screen",
                    },
                ],
                "observed": [],
            },
            timed_text=None,
            text_lanes=[],
        )
        cutaway_cues = subtitles.collect_cues(tl_rev_cutaway, source="dialogue")
        self.assertEqual([c["id"] for c in cutaway_cues], ["d_survives"])
        self.assertEqual((cutaway_cues[0]["start_ms"], cutaway_cues[0]["end_ms"]), (2500, 3500))


if __name__ == "__main__":
    unittest.main()
