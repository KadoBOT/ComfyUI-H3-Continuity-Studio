import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tools"))
import side_by_side  # noqa: E402


class SideBySideFontTest(unittest.TestCase):
    def test_no_hardcoded_windows_font_path(self):
        source = (Path(__file__).resolve().parents[1] / "tools" / "side_by_side.py").read_text(encoding="utf-8")
        self.assertNotIn("C\\\\:/Windows/Fonts/arial.ttf", source)
        self.assertNotIn("C:/Windows/Fonts/arial.ttf", source)

    def test_explicit_font_and_fontconfig_fallback(self):
        with mock.patch.object(side_by_side, "_has_audio", return_value=False):
            cmd_explicit = side_by_side.command(["a.mp4", "b.mp4"], ["OFF", "ON"], "out.mp4",
                                                font="/usr/share/fonts/custom.ttf")
            fc_explicit = cmd_explicit[cmd_explicit.index("-filter_complex") + 1]
            self.assertIn("fontfile='/usr/share/fonts/custom.ttf':text='OFF'", fc_explicit)

            with mock.patch.object(side_by_side, "detect_font", return_value=None):
                cmd_fallback = side_by_side.command(["a.mp4", "b.mp4"], ["OFF", "ON"], "out.mp4")
            fc_fallback = cmd_fallback[cmd_fallback.index("-filter_complex") + 1]
            self.assertNotIn("fontfile=", fc_fallback)
            self.assertIn("drawtext=text='OFF':", fc_fallback)

    def test_windows_font_detection_and_escaping(self):
        with tempfile.TemporaryDirectory() as tmp:
            fonts_dir = Path(tmp) / "Fonts"
            fonts_dir.mkdir()
            arial = fonts_dir / "arial.ttf"
            arial.write_bytes(b"")
            detected = side_by_side.detect_font(platform_name="win32", env={"WINDIR": tmp})
            self.assertEqual(detected, str(arial))
            self.assertEqual(side_by_side._escape_drawtext_path("C:\\Windows\\Fonts\\arial.ttf"),
                             "C\\:/Windows/Fonts/arial.ttf")

    def test_cli_accepts_optional_font_flag(self):
        captured = {}

        def fake_cmd(clips, labels, output, height=544, ffmpeg="ffmpeg", font=None):
            captured.update(clips=clips, labels=labels, output=output, height=height, font=font)
            return ["ffmpeg", "-version"]

        with mock.patch.object(side_by_side, "command", side_effect=fake_cmd), \
             mock.patch.object(side_by_side.subprocess, "run"):
            side_by_side.main(["--font", "/tmp/my.ttf", "--height", "360", "out.mp4", "A=a.mp4", "B=b.mp4"])
        self.assertEqual(captured, {
            "clips": ["a.mp4", "b.mp4"],
            "labels": ["A", "B"],
            "output": "out.mp4",
            "height": 360,
            "font": "/tmp/my.ttf",
        })


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "needs ffmpeg")
class SideBySideTest(unittest.TestCase):
    def test_two_labeled_clips_with_own_audio(self):
        folder = tempfile.mkdtemp()
        clips = []
        for name, tone in (("a", 440), ("b", 660)):
            path = os.path.join(folder, name + ".mp4")
            subprocess.run(["ffmpeg", "-y", "-f", "lavfi", "-i", "testsrc=size=320x180:rate=24:duration=1",
                            "-f", "lavfi", "-i", f"sine=frequency={tone}:duration=1", "-shortest", path],
                           check=True, capture_output=True)
            clips.append(path)
        out = os.path.join(folder, "out.mp4")
        subprocess.run(side_by_side.command(clips, ["OFF", "ON"], out, height=180), check=True, capture_output=True)
        probe = json.loads(subprocess.run(["ffprobe", "-v", "error", "-show_streams", "-of", "json", out],
                                          check=True, capture_output=True).stdout)
        video = [s for s in probe["streams"] if s["codec_type"] == "video"]
        audio = [s for s in probe["streams"] if s["codec_type"] == "audio"]
        self.assertEqual((video[0]["width"], video[0]["height"]), (640, 180))
        self.assertEqual([s["tags"]["handler_name"] for s in audio], ["OFF", "ON"])


if __name__ == "__main__":
    unittest.main()
