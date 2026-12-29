"""Tests for non-destructive constant speed & reverse in clip-edits-1:
- timeline.py parsing, validation, freeze precedence, layout_key() invariance, and JS visibleFrames parity
- audio_retime.py PyAV libavfilter atempo / areverse / varispeed duration & pitch preservation
- nle_interchange.py FCPXML 1.11 <timeMap> and CMX 3600 EDL M2 speed statements
"""

import json
import math
import subprocess
import sys
import tempfile
import types
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

for _mod_name in (
    "numpy",
    "torch",
    "torch.nn",
    "torch.nn.functional",
    "safetensors",
    "safetensors.torch",
    "folder_paths",
    "comfy",
    "comfy.nested_tensor",
    "comfy_extras",
    "comfy_extras.nodes_audio",
    "comfy_execution",
    "comfy_execution.graph_utils",
    "comfy_api",
    "comfy_api.latest",
    "comfy_api.latest._input_impl",
    "comfy_api.latest._input_impl.video_types",
    "aiohttp",
    "jsonschema",
    "yaml",
):
    if _mod_name not in sys.modules:
        try:
            __import__(_mod_name)
        except ImportError:
            sys.modules[_mod_name] = types.ModuleType(_mod_name)
if "comfy_extras" in sys.modules and "comfy_extras.nodes_audio" in sys.modules:
    sys.modules["comfy_extras"].nodes_audio = sys.modules["comfy_extras.nodes_audio"]
    if not hasattr(sys.modules["comfy_extras.nodes_audio"], "load"):
        sys.modules["comfy_extras.nodes_audio"].load = None
if "comfy_execution" in sys.modules and "comfy_execution.graph_utils" in sys.modules:
    sys.modules["comfy_execution"].graph_utils = sys.modules["comfy_execution.graph_utils"]
    if not hasattr(sys.modules["comfy_execution.graph_utils"], "ExecutionBlocker"):
        sys.modules["comfy_execution.graph_utils"].ExecutionBlocker = object
    if not hasattr(sys.modules["comfy_execution.graph_utils"], "is_link"):
        sys.modules["comfy_execution.graph_utils"].is_link = lambda *a, **kw: False
if "aiohttp" in sys.modules and not hasattr(sys.modules["aiohttp"], "web"):
    sys.modules["aiohttp"].web = types.SimpleNamespace(Response=object, json_response=lambda *a, **kw: None)
    sys.modules["aiohttp"].ClientError = Exception
if "comfy" in sys.modules and "comfy.nested_tensor" in sys.modules:
    sys.modules["comfy"].nested_tensor = sys.modules["comfy.nested_tensor"]
if "comfy_api" in sys.modules and "comfy_api.latest" in sys.modules:
    sys.modules["comfy_api"].latest = sys.modules["comfy_api.latest"]

    class _AnyStub:
        def __call__(self, *a, **kw):
            return _AnyStub()

        def __getattr__(self, _name):
            return _AnyStub()

    if not hasattr(sys.modules["comfy_api.latest"], "io"):
        _io_stub = _AnyStub()
        _io_stub.ComfyNode = object
        _io_stub.NodeOutput = object
        _io_stub.Schema = object
        sys.modules["comfy_api.latest"].io = _io_stub
    if not hasattr(sys.modules["comfy_api.latest"], "ui"):
        sys.modules["comfy_api.latest"].ui = _AnyStub()
    if "comfy_api.latest._input_impl.video_types" in sys.modules:
        sys.modules["comfy_api.latest._input_impl.video_types"].set_video_color_properties = lambda *a, **kw: None
        sys.modules["comfy_api.latest._input_impl.video_types"].video_stream_color_space = lambda *a, **kw: None
if "server" not in sys.modules:
    _srv = types.ModuleType("server")
    _srv.PromptServer = types.SimpleNamespace(instance=None)
    sys.modules["server"] = _srv
if "numpy" in sys.modules and not hasattr(sys.modules["numpy"], "array"):
    sys.modules["numpy"].array = lambda *a, **kw: None
    sys.modules["numpy"].float32 = float
    sys.modules["numpy"].ndarray = object
if "torch" in sys.modules and not hasattr(sys.modules["torch"], "Tensor"):
    sys.modules["torch"].Tensor = object
    sys.modules["torch"].tensor = lambda *a, **kw: None
    sys.modules["torch"].float32 = float
    sys.modules["torch"].nn = sys.modules["torch.nn"]
if "torch.nn" in sys.modules and "torch.nn.functional" in sys.modules and not hasattr(sys.modules["torch.nn"], "functional"):
    sys.modules["torch.nn"].functional = sys.modules["torch.nn.functional"]
if "safetensors" in sys.modules and not hasattr(sys.modules["safetensors"], "safe_open"):
    sys.modules["safetensors"].safe_open = None
    sys.modules["safetensors"].SafetensorError = Exception
if "safetensors.torch" in sys.modules and not hasattr(sys.modules["safetensors.torch"], "save_file"):
    sys.modules["safetensors.torch"].save_file = None

from h3_continuity import audio_retime, nle_interchange, timeline

ROOT = Path(__file__).resolve().parent.parent


def _estimate_dominant_freq_hz(samples: list[float], sample_rate: int) -> float:
    """Zero-crossing frequency estimator for a clean sine wave."""
    crossings = 0
    for a, b in zip(samples, samples[1:]):
        if a <= 0.0 < b:
            crossings += 1
    duration = len(samples) / float(sample_rate)
    return crossings / duration if duration > 0 else 0.0


class ClipRetimingTimelineTest(unittest.TestCase):
    def test_layout_key_unchanged_when_speed_reverse_or_pitch_change(self):
        base_doc = {
            "version": 1,
            "prompt": "Shared",
            "boxes": [
                {"id": "b1", "frames": 90, "prompt": "First shot", "seed": 42},
                {"id": "b2", "frames": 68, "prompt": "Second shot", "seed": 43},
            ],
        }
        retimed_doc = {
            "version": 1,
            "prompt": "Shared",
            "requires": ["clip-edits-1"],
            "boxes": [
                {
                    "id": "b1",
                    "frames": 90,
                    "prompt": "First shot",
                    "seed": 42,
                    "speed": 0.5,
                    "reverse": True,
                    "audio_pitch_preserve": False,
                },
                {
                    "id": "b2",
                    "frames": 68,
                    "prompt": "Second shot",
                    "seed": 43,
                    "speed": 2.0,
                },
            ],
        }
        t_base = timeline.parse(json.dumps(base_doc))
        t_retime = timeline.parse(json.dumps(retimed_doc))

        # layout_key() and played_frames() MUST stay identical
        for idx in (0, 1):
            self.assertEqual(timeline.layout_key(t_base, idx), timeline.layout_key(t_retime, idx))
            self.assertEqual(timeline.played_frames(t_base, idx), timeline.played_frames(t_retime, idx))

        # visible_frames reflects retiming
        self.assertEqual(timeline.visible_frames(t_retime, 0), 180)
        self.assertEqual(timeline.visible_frames(t_retime, 1), 34)

    def test_freeze_precedence_ignores_speed_and_reverse(self):
        doc = {
            "version": 1,
            "requires": ["clip-edits-1"],
            "boxes": [
                {
                    "id": "b1",
                    "frames": 90,
                    "prompt": "Freeze clip",
                    "freeze": {"source_take": "2026-01-01T00:00:00", "source_frame": 12, "frames": 48},
                    "speed": 0.5,
                    "reverse": True,
                }
            ],
        }
        parsed = timeline.parse(json.dumps(doc))
        self.assertEqual(timeline.clip_speed(parsed, 0), 1.0)
        self.assertIs(timeline.clip_reverse(parsed, 0), False)
        self.assertEqual(timeline.visible_frames(parsed, 0), 48)

    def test_validation_rejects_invalid_speed_and_types(self):
        for bad in (0.1, 0.24, 4.01, -1.0, True, "2.0"):
            doc = {"version": 1, "boxes": [{"id": "b1", "frames": 73, "prompt": "x", "speed": bad}]}
            with self.assertRaises(ValueError):
                timeline.parse(json.dumps(doc))
        with self.assertRaises(ValueError):
            timeline.parse(json.dumps({"version": 1, "boxes": [{"id": "b1", "frames": 73, "prompt": "x", "reverse": "yes"}]}))
        with self.assertRaises(ValueError):
            timeline.parse(json.dumps({"version": 1, "boxes": [{"id": "b1", "frames": 73, "prompt": "x", "audio_pitch_preserve": 1}]}))

    def test_python_and_js_visible_frames_exact_parity(self):
        cases = [
            {"frames": 90, "trim_in": 0, "trim_out": None, "speed": 0.25},
            {"frames": 90, "trim_in": 0, "trim_out": None, "speed": 0.5},
            {"frames": 90, "trim_in": 10, "trim_out": 15, "speed": 2.0},   # 5 / 2.0 = 2.5 -> 3
            {"frames": 90, "trim_in": 0, "trim_out": 7, "speed": 2.0},     # 7 / 2.0 = 3.5 -> 4
            {"frames": 73, "trim_in": 5, "trim_out": 60, "speed": 1.5},    # 55 / 1.5 = 36.67 -> 37
            {"frames": 73, "trim_in": 0, "trim_out": None, "speed": 0.75},
            {"frames": 73, "trim_in": 0, "trim_out": None, "speed": 1.25},
            {"frames": 73, "trim_in": 0, "trim_out": None, "speed": 4.0},
            {"frames": 22, "trim_in": 20, "trim_out": 21, "speed": 4.0},   # clamped to min 1
        ]
        script = (
            "import * as m from './web/h3c_timeline_model.mjs';"
            "const cases = JSON.parse(process.argv[1]);"
            "const out = cases.map(c => {"
            "  const box = { id: 'b1', frames: c.frames, prompt: 'p', speed: c.speed };"
            "  if (c.trim_in) box.trim_in = c.trim_in;"
            "  if (c.trim_out !== null) box.trim_out = c.trim_out;"
            "  const st = m.parseState(JSON.stringify({ version: 1, boxes: [box] }));"
            "  return m.visibleFrames(st, 0);"
            "});"
            "console.log(JSON.stringify(out));"
        )
        proc = subprocess.run(
            ["node", "--input-type=module", "-e", script, json.dumps(cases)],
            cwd=str(ROOT),
            check=True,
            capture_output=True,
            text=True,
        )
        js_results = json.loads(proc.stdout.strip())
        for case, js_vis in zip(cases, js_results):
            box = {"id": "b1", "frames": case["frames"], "prompt": "p", "speed": case["speed"]}
            if case["trim_in"]:
                box["trim_in"] = case["trim_in"]
            if case["trim_out"] is not None:
                box["trim_out"] = case["trim_out"]
            parsed = timeline.parse(json.dumps({"version": 1, "boxes": [box]}))
            py_vis = timeline.visible_frames(parsed, 0)
            self.assertEqual(py_vis, js_vis, f"Mismatch for {case}: py={py_vis} vs js={js_vis}")


class ClipRetimingAudioTest(unittest.TestCase):
    def test_atempo_chain_factors_stay_within_ffmpeg_bounds(self):
        self.assertEqual(audio_retime.atempo_chain(1.0), [])
        self.assertEqual(audio_retime.atempo_chain(0.25), [0.5, 0.5])
        self.assertEqual(audio_retime.atempo_chain(4.0), [2.0, 2.0])
        for spd in (0.25, 0.33, 0.5, 0.75, 1.25, 1.5, 2.0, 3.0, 4.0):
            factors = audio_retime.atempo_chain(spd)
            self.assertTrue(all(0.5 <= f <= 2.0 for f in factors))
            prod = math.prod(factors)
            self.assertAlmostEqual(prod, spd, places=4)

    def test_pitch_preserve_vs_varispeed_and_duration_accuracy(self):
        sr = 48000
        one_frame_samples = sr // 24
        # 1.0s of 440 Hz stereo sine wave
        tone = [math.sin(2.0 * math.pi * 440.0 * i / sr) for i in range(sr)]

        # 0.5x pitch-preserved: duration ~2.0s (within 1 video frame), pitch stays ~440 Hz
        slow_pp = audio_retime.retime_float_channels([tone, tone], sr, speed=0.5, pitch_preserve=True)
        self.assertLessEqual(abs(len(slow_pp[0]) - 2 * sr), one_frame_samples)
        mid = slow_pp[0][sr // 2 : sr + sr // 2]
        self.assertAlmostEqual(_estimate_dominant_freq_hz(mid, sr), 440.0, delta=15.0)

        # 0.5x varispeed (pitch_preserve=False): duration ~2.0s, pitch drops to ~220 Hz
        slow_vari = audio_retime.retime_float_channels([tone], sr, speed=0.5, pitch_preserve=False)
        self.assertLessEqual(abs(len(slow_vari[0]) - 2 * sr), one_frame_samples)
        mid_vari = slow_vari[0][sr // 2 : sr + sr // 2]
        self.assertAlmostEqual(_estimate_dominant_freq_hz(mid_vari, sr), 220.0, delta=10.0)

        # 2.0x reversed + target_samples exact fit
        target = sr // 2
        fast_rev = audio_retime.retime_float_channels(
            [tone], sr, speed=2.0, reverse=True, pitch_preserve=True, target_samples=target
        )
        self.assertEqual(len(fast_rev[0]), target)


class ClipRetimingInterchangeTest(unittest.TestCase):
    def test_fcpxml_timemap_and_edl_m2_for_retimed_and_reversed_clips(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            for fname in ("seg_001.mp4", "seg_002.mp4", "seg_003.mp4"):
                (folder / fname).write_bytes(b"fake-mp4")

            doc = {
                "version": 1,
                "requires": ["clip-edits-1"],
                "boxes": [
                    {"id": "b1", "frames": 48, "prompt": "Slow", "speed": 0.5},
                    {"id": "b2", "frames": 48, "prompt": "Fast rev", "speed": 2.0, "reverse": True},
                    {"id": "b3", "frames": 48, "prompt": "Normal"},
                ],
            }
            parsed = timeline.parse(json.dumps(doc))
            manifest = {
                "segments": [
                    {"timeline": {"box": "b1"}, "played": 48, "audio_sample_rate": 48000, "video": {"file": "seg_001.mp4", "fps": 24, "width": 1280, "height": 720}},
                    {"timeline": {"box": "b2"}, "played": 48, "audio_sample_rate": 48000, "video": {"file": "seg_002.mp4", "fps": 24, "width": 1280, "height": 720}},
                    {"timeline": {"box": "b3"}, "played": 48, "audio_sample_rate": 48000, "video": {"file": "seg_003.mp4", "fps": 24, "width": 1280, "height": 720}},
                ]
            }

            xml_text, xml_stats = nle_interchange.build_fcpxml(str(folder), "retime_seq", parsed, manifest)
            # Total duration: 96 + 24 + 48 = 168 frames
            self.assertEqual(xml_stats["duration_frames"], 168)
            root = ET.fromstring(xml_text.split("<!DOCTYPE fcpxml>\n", 1)[1])
            clips = root.findall(".//spine/asset-clip")
            self.assertEqual(len(clips), 3)

            # Clip 1: 0.5x slow -> duration 96 frames (9600/2400s), timeMap 0s->0s to 9600/2400s->4800/2400s
            tm1 = clips[0].find("timeMap")
            self.assertIsNotNone(tm1)
            pts1 = tm1.findall("timept")
            self.assertEqual(len(pts1), 2)
            self.assertEqual(pts1[0].attrib["time"], "0s")
            self.assertEqual(pts1[0].attrib["value"], "0s")
            self.assertEqual(pts1[1].attrib["time"], "9600/2400s")
            self.assertEqual(pts1[1].attrib["value"], "4800/2400s")

            # Clip 2: 2.0x reversed -> duration 24 frames (2400/2400s), timeMap 0s->4800/2400s to 2400/2400s->0s
            tm2 = clips[1].find("timeMap")
            self.assertIsNotNone(tm2)
            pts2 = tm2.findall("timept")
            self.assertEqual(len(pts2), 2)
            self.assertEqual(pts2[0].attrib["time"], "0s")
            self.assertEqual(pts2[0].attrib["value"], "4800/2400s")
            self.assertEqual(pts2[1].attrib["time"], "2400/2400s")
            self.assertEqual(pts2[1].attrib["value"], "0s")

            # Clip 3: normal 1.0x -> no timeMap
            self.assertIsNone(clips[2].find("timeMap"))

            # EDL: M2 speed statements for clips 1 and 2, none for clip 3
            edl_text, edl_stats = nle_interchange.build_edl(str(folder), "retime_seq", parsed, manifest)
            self.assertEqual(edl_stats["duration_frames"], 168)
            m2_lines = [line for line in edl_text.splitlines() if line.startswith("M2   ")]
            self.assertEqual(len(m2_lines), 2)
            self.assertIn("012.0", m2_lines[0])   # 24 * 0.5 = 12.0 fps
            self.assertIn("-48.0", m2_lines[1])   # -24 * 2.0 = -48.0 fps


if __name__ == "__main__":
    unittest.main()
