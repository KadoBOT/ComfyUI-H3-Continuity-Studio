"""Unit and integration tests for persisted scene-boundary metadata (`cut`, `new_scene`, `join`).

Covers:
1. Pure-Python `h3_continuity.scene_join` normalization and resolution precedence.
2. Manifest persistence in `H3C_Timeline` / `H3C_SaveSegment` and `flatten.py`,
   without altering `layout_key()`.
3. Timeline-free `continuous_decode.export_continuous_latent` passing `"new_scene"` to
   `audio_halo.crossbed_cut_audio_waveforms` (preventing Scene 1 room-tone bleed into Scene 2).
4. Timeline-free `nodes._generated_audio` passing `joins` with `"new_scene"` to
   `media.assemble_entry_audio`.
5. `export_seams.py`, `track_output.py`, and `benchmark._is_new_scene` classifying saved
   scene cuts accurately without a live timeline.
6. Legacy manifests missing `cut`/`new_scene`/`join`: `"cut"` fallback and transparency note
   emitted by `export_continuous_latent` / `_collect_transparency_notes`.
"""

from __future__ import annotations

import importlib
import json
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


def _deps_available() -> bool:
    for mod in ("av", "numpy", "torch", "PIL", "safetensors"):
        try:
            __import__(mod)
        except Exception:
            return False
    return True


_SAVED_MODULES: dict[str, types.ModuleType | None] = {}
_SAVED_H3C: dict[str, types.ModuleType] = {}
_INSTALLED_STUBS: list[str] = []
_STUB_TMPDIR: tempfile.TemporaryDirectory | None = None


def _is_real_module(name: str) -> bool:
    mod = sys.modules.get(name)
    return mod is not None and getattr(mod, "__file__", None) is not None


def _install_comfy_stubs_if_needed() -> None:
    """Install minimal ComfyUI module stubs if running outside a full ComfyUI checkout."""
    global _STUB_TMPDIR
    try:
        import comfy_api.latest as _cal

        if getattr(_cal, "__file__", None) is not None:
            return
    except ImportError:
        pass

    for name in list(sys.modules):
        if name == "h3_continuity" or name.startswith("h3_continuity."):
            _SAVED_H3C[name] = sys.modules.pop(name)

    def _register(mod_name: str, mod: types.ModuleType) -> None:
        if not _is_real_module(mod_name):
            _SAVED_MODULES[mod_name] = sys.modules.get(mod_name)
            sys.modules[mod_name] = mod
            _INSTALLED_STUBS.append(mod_name)

    if not _is_real_module("folder_paths"):
        fp = types.ModuleType("folder_paths")
        _STUB_TMPDIR = tempfile.TemporaryDirectory(prefix="h3c_scene_join_")
        _out = _STUB_TMPDIR.name
        fp.get_output_directory = lambda: _out
        fp.get_input_directory = lambda: _out
        fp.get_temp_directory = lambda: _out
        fp.get_folder_paths = lambda name: [_out]
        _register("folder_paths", fp)

    if not _is_real_module("comfy"):
        comfy = types.ModuleType("comfy")
        comfy.__path__ = []
        mm = types.ModuleType("comfy.model_management")
        mm.get_torch_device = lambda: "cpu"
        mm.soft_empty_cache = lambda: None
        mm.throw_exception_if_processing_interrupted = lambda: None
        mm.processing_interrupted = lambda: False
        comfy.model_management = mm
        utils = types.ModuleType("comfy.utils")
        utils.ProgressBar = lambda total: types.SimpleNamespace(update=lambda n=1: None)
        comfy.utils = utils
        nt = types.ModuleType("comfy.nested_tensor")

        class _NestedTensor:
            def __init__(self, tensors):
                self.tensors = list(tensors)

            def unbind(self):
                return list(self.tensors)

        nt.NestedTensor = _NestedTensor
        comfy.nested_tensor = nt
        _register("comfy", comfy)
        _register("comfy.model_management", mm)
        _register("comfy.utils", utils)
        _register("comfy.nested_tensor", nt)

    if not _is_real_module("server"):
        srv = types.ModuleType("server")
        srv.PromptServer = types.SimpleNamespace(instance=None)
        _register("server", srv)

    if not _is_real_module("comfy_extras"):
        ce_ext = types.ModuleType("comfy_extras")
        ce_ext.__path__ = []
        na = types.ModuleType("comfy_extras.nodes_audio")
        na.load = lambda path: (None, 32000)
        ce_ext.nodes_audio = na
        _register("comfy_extras", ce_ext)
        _register("comfy_extras.nodes_audio", na)

    if not _is_real_module("comfy_api"):
        comfy_api = types.ModuleType("comfy_api")
        latest = types.ModuleType("comfy_api.latest")
        io_mod = types.ModuleType("comfy_api.latest.io")
        ui_mod = types.ModuleType("comfy_api.latest.ui")

        class _Input:
            def __init__(self, id, **kwargs):
                self.id = id
                for k, v in kwargs.items():
                    setattr(self, k, v)

        class _InputFactory:
            def __init__(self, kind):
                self.kind = kind

            def Input(self, id, **kwargs):
                return _Input(id, kind=self.kind, **kwargs)

            def Output(self, **kwargs):
                return types.SimpleNamespace(kind=self.kind, **kwargs)

        class _Schema:
            def __init__(self, **kwargs):
                for k, v in kwargs.items():
                    setattr(self, k, v)

        class _ComfyNode:
            pass

        class _NodeOutput:
            def __init__(self, *args, ui=None):
                self.result = args
                self.ui = ui

        for name in (
            "String", "Int", "Float", "Boolean", "Combo", "Vae",
            "Image", "Audio", "Latent", "Clip", "Conditioning", "Model",
        ):
            setattr(io_mod, name, _InputFactory(name))
        io_mod.Custom = lambda name: _InputFactory(name)
        io_mod.Schema = _Schema
        io_mod.ComfyNode = _ComfyNode
        io_mod.NodeOutput = _NodeOutput
        io_mod.Hidden = types.SimpleNamespace(unique_id="UNIQUE_ID", prompt="PROMPT", extra_pnginfo="EXTRA_PNGINFO")
        ui_mod.PreviewText = lambda text: {"text": [text]}

        vtypes = types.ModuleType("comfy_api.latest._input_impl.video_types")
        vtypes.set_video_color_properties = lambda frame, space: None
        vtypes.video_stream_color_space = lambda stream: "sRGB"
        input_impl = types.ModuleType("comfy_api.latest._input_impl")
        input_impl.video_types = vtypes

        latest.io = io_mod
        latest.ui = ui_mod
        latest._input_impl = input_impl
        comfy_api.latest = latest
        _register("comfy_api", comfy_api)
        _register("comfy_api.latest", latest)
        _register("comfy_api.latest.io", io_mod)
        _register("comfy_api.latest.ui", ui_mod)
        _register("comfy_api.latest._input_impl", input_impl)
        _register("comfy_api.latest._input_impl.video_types", vtypes)

    if not _is_real_module("comfy_execution"):
        ce = types.ModuleType("comfy_execution")
        gu = types.ModuleType("comfy_execution.graph_utils")

        class _ExecutionBlocker:
            def __init__(self, value):
                self.value = value

        gu.ExecutionBlocker = _ExecutionBlocker
        gu.is_link = lambda v: isinstance(v, list) and len(v) == 2
        ce.graph_utils = gu
        _register("comfy_execution", ce)
        _register("comfy_execution.graph_utils", gu)

    if not _is_real_module("aiohttp"):
        aio = types.ModuleType("aiohttp")
        aio.ClientError = Exception
        aio.web = types.SimpleNamespace(Request=object, Response=object, StreamResponse=object)
        _register("aiohttp", aio)


def _restore_comfy_stubs() -> None:
    global _STUB_TMPDIR
    if _INSTALLED_STUBS or _SAVED_H3C:
        for name in list(sys.modules):
            if name == "h3_continuity" or name.startswith("h3_continuity."):
                sys.modules.pop(name, None)
        for name in reversed(_INSTALLED_STUBS):
            prev = _SAVED_MODULES.pop(name, None)
            if prev is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = prev
        _INSTALLED_STUBS.clear()
        _SAVED_MODULES.clear()
        sys.modules.update(_SAVED_H3C)
        _SAVED_H3C.clear()
    if _STUB_TMPDIR is not None:
        _STUB_TMPDIR.cleanup()
        _STUB_TMPDIR = None


def tearDownModule() -> None:
    _restore_comfy_stubs()


class SceneJoinUnitTest(unittest.TestCase):
    """Pure-Python tests for `h3_continuity.scene_join` (no ComfyUI or torch required)."""

    def setUp(self):
        spec = importlib.util.spec_from_file_location(
            "h3_continuity_scene_join_standalone",
            REPO_ROOT / "h3_continuity" / "scene_join.py",
        )
        assert spec is not None and spec.loader is not None
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        self.sj = mod

    def test_normalize_join_follows_studio_rules(self):
        self.assertEqual(self.sj.normalize_join(True, True), "new_scene")
        self.assertEqual(self.sj.normalize_join(True, False), "cut")
        self.assertEqual(self.sj.normalize_join(False, False), "continue")
        # Continuing clips never carry a scene cut under Studio rules.
        self.assertEqual(self.sj.normalize_join(False, True), "continue")

    def test_box_boundary_metadata_normalizes_all_three_fields(self):
        b_scene = types.SimpleNamespace(id="b2", cut=True, new_scene=True)
        b_cut = types.SimpleNamespace(id="b3", cut=True, new_scene=False)
        b_cont = types.SimpleNamespace(id="b4", cut=False, new_scene=False)
        b_cont_stale_flag = types.SimpleNamespace(id="b5", cut=False, new_scene=True)

        self.assertEqual(
            self.sj.box_boundary_metadata(b_scene),
            {"cut": True, "new_scene": True, "join": "new_scene"},
        )
        self.assertEqual(
            self.sj.box_boundary_metadata(b_cut),
            {"cut": True, "new_scene": False, "join": "cut"},
        )
        self.assertEqual(
            self.sj.box_boundary_metadata(b_cont),
            {"cut": False, "new_scene": False, "join": "continue"},
        )
        self.assertEqual(
            self.sj.box_boundary_metadata(b_cont_stale_flag),
            {"cut": False, "new_scene": False, "join": "continue"},
        )

    def test_resolve_entry_join_precedence(self):
        b_live_scene = types.SimpleNamespace(id="b2", cut=True, new_scene=True)
        b_live_cont = types.SimpleNamespace(id="b2", cut=False, new_scene=False)
        tl_scene = types.SimpleNamespace(boxes=[types.SimpleNamespace(id="b1", cut=False, new_scene=False), b_live_scene])
        tl_cont = types.SimpleNamespace(boxes=[types.SimpleNamespace(id="b1", cut=False, new_scene=False), b_live_cont])

        # 1. Live timeline box overrides stale manifest metadata.
        entry_cut = {"index": 2, "timeline": {"box": "b2", "cut": True, "new_scene": False, "join": "cut"}}
        self.assertEqual(self.sj.resolve_entry_join(entry_cut, timeline=tl_scene), "new_scene")
        self.assertEqual(self.sj.resolve_entry_join(entry_cut, timeline=tl_cont), "continue")
        self.assertEqual(self.sj.resolve_entry_join(entry_cut, box=b_live_scene), "new_scene")

        # 2. entry["timeline"] keys take precedence over top-level entry keys.
        entry_tl_wins = {
            "new_scene": False,
            "timeline": {"box": "b2", "cut": True, "new_scene": True, "join": "new_scene"},
        }
        self.assertEqual(self.sj.resolve_entry_join(entry_tl_wins), "new_scene")

        entry_tl_cut_wins = {
            "new_scene": True,
            "timeline": {"box": "b2", "cut": True, "new_scene": False, "join": "cut"},
        }
        self.assertEqual(self.sj.resolve_entry_join(entry_tl_cut_wins), "cut")

        # 3. Persisted new_scene without cut (e.g. benchmark fixtures) resolves to new_scene.
        self.assertEqual(self.sj.resolve_entry_join({"timeline": {"box": "b2", "new_scene": True}}), "new_scene")
        self.assertEqual(self.sj.resolve_entry_join({"timeline": {"box": "b2", "new_scene": False}}), "cut")

        # 4. Top-level entry keys used when entry["timeline"] has no boundary keys.
        self.assertEqual(self.sj.resolve_entry_join({"timeline": {"box": "b2"}, "join": "new_scene"}), "new_scene")
        self.assertEqual(self.sj.resolve_entry_join({"timeline": {"box": "b2"}, "new_scene": True}), "new_scene")
        self.assertEqual(self.sj.resolve_entry_join({"timeline": {"box": "b2"}, "cut": False}), "continue")

        # 5. Legacy manifest with no metadata defaults to "cut".
        self.assertEqual(self.sj.resolve_entry_join({"index": 2, "timeline": {"box": "b2"}}), "cut")
        self.assertEqual(self.sj.resolve_entry_join({}), "cut")
        self.assertEqual(self.sj.resolve_entry_join(None), "cut")

    def test_has_explicit_join_metadata(self):
        self.assertFalse(self.sj.has_explicit_join_metadata({"index": 1, "timeline": {"box": "b1"}}))
        self.assertFalse(self.sj.has_explicit_join_metadata({"index": 1, "timeline": {"box": "b1", "join": "bogus"}}))
        self.assertTrue(self.sj.has_explicit_join_metadata({"timeline": {"cut": False}}))
        self.assertTrue(self.sj.has_explicit_join_metadata({"timeline": {"new_scene": False}}))
        self.assertTrue(self.sj.has_explicit_join_metadata({"timeline": {"join": "continue"}}))
        self.assertTrue(self.sj.has_explicit_join_metadata({"new_scene": True}))


@unittest.skipUnless(_deps_available(), "av, numpy, torch, PIL, and safetensors required")
class SceneBoundaryIntegrationTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        _install_comfy_stubs_if_needed()
        cls.torch = importlib.import_module("torch")
        cls.audio_halo = importlib.import_module("h3_continuity.audio_halo")
        cls.benchmark = importlib.import_module("h3_continuity.benchmark")
        cls.continuous_decode = importlib.import_module("h3_continuity.continuous_decode")
        cls.export_seams = importlib.import_module("h3_continuity.export_seams")
        cls.nodes = importlib.import_module("h3_continuity.nodes")
        cls.scene_join = importlib.import_module("h3_continuity.scene_join")
        cls.store = importlib.import_module("h3_continuity.store")
        cls.timeline = importlib.import_module("h3_continuity.timeline")
        cls.timing = importlib.import_module("h3_continuity.timing")

    def _make_fake_vaes(self, *, sr: int = 16000, scene_tones: dict[int, float] | None = None):
        torch = self.torch
        tones = scene_tones or {1: 0.08, 2: 0.0}

        class _FakeVideoVAE:
            def decode(self, samples):
                t_tok = int(samples.shape[2])
                frames = self.timing_frames(t_tok)
                h = int(samples.shape[3]) * 8
                w = int(samples.shape[4]) * 8
                val = float(samples[0, 0, 0, 0, 0].item())
                return torch.full((1, frames, h, w, 3), max(0.0, min(1.0, 0.2 + 0.2 * val)), dtype=torch.float32)

            @staticmethod
            def timing_frames(tokens: int) -> int:
                from h3_continuity import timing as _timing
                return _timing.frames_for_tokens(tokens)

        class _FakeAudioVAE:
            output_sample_rate = sr

            def decode(self, samples):
                ticks = int(samples.shape[2])
                n_samples = round(ticks * sr / 40)
                tag = round(float(samples[0, 0, 0, 0].item()))
                amp = float(tones.get(tag, 0.0))
                t = torch.arange(n_samples, dtype=torch.float32) / float(sr)
                if amp > 0.0:
                    # Distinct low-frequency room-tone hum for Scene 1.
                    wave = amp * torch.sin(2.0 * 3.14159265 * 180.0 * t)
                else:
                    # Quiet digital room for Scene 2 so any room-tone bleed is obvious.
                    wave = torch.zeros(n_samples, dtype=torch.float32)
                return wave.unsqueeze(0).unsqueeze(0).repeat(1, 2, 1)

        return _FakeVideoVAE(), _FakeAudioVAE()

    def _write_two_scene_sequence(self, folder: str, *, persist_metadata: bool) -> dict:
        torch = self.torch
        os.makedirs(folder, exist_ok=True)
        frames = 22
        v_tokens = self.timing.tokens_for_frames(frames)
        a_ticks = self.timing.ticks_for_frames(frames)
        sr = 16000
        n_samples = self.timing.sample_at_frame(frames, sr)

        entries = []
        for idx, (box_id, cut, new_scene, tag) in enumerate(
            [("b1", False, False, 1.0), ("b2", True, True, 2.0)], start=1
        ):
            stem = f"seg_{idx:03d}"
            tl_meta = {"box": box_id, "layout": f"lay_{idx}", "mode": "t2v", "seed": idx}
            if persist_metadata:
                tl_meta.update(
                    self.scene_join.box_boundary_metadata(
                        types.SimpleNamespace(cut=cut, new_scene=new_scene)
                    )
                )
            entry = {
                "index": idx,
                "stem": stem,
                "frames": frames,
                "context_frames": 0,
                "carried_audio": False,
                "latent_width": 32,
                "latent_height": 32,
                "video": None,
                "audio_sample_rate": sr,
                "description": f"Scene {idx}",
                "created": "2027-01-01T00:00:00",
                "timeline": tl_meta,
            }
            v_lat = torch.full((1, 4, v_tokens, 4, 4), tag, dtype=torch.float32)
            a_lat = torch.full((1, 4, a_ticks, 4), tag, dtype=torch.float32)
            t = torch.arange(n_samples, dtype=torch.float32) / float(sr)
            wave = (0.08 * torch.sin(2.0 * 3.14159265 * 180.0 * t) if idx == 1 else torch.zeros(n_samples))
            wave = wave.unsqueeze(0).repeat(2, 1)
            self.store.save_segment(folder, entry, v_lat, a_lat, wave)
            entries.append(entry)

        manifest = {"name": "multi_scene", "segments": entries}
        self.store.write_manifest(folder, manifest)
        return manifest

    def test_save_segment_persists_scene_boundary_metadata_without_changing_layout_key(self):
        b1 = self.timeline.Box(id="b1", frames=22, prompt="Scene 1", seed=1, cut=False, first="", last="", new_scene=False)
        b2 = self.timeline.Box(id="b2", frames=17, prompt="Scene 1 cont", seed=2, cut=False, first="", last="", new_scene=False)
        b3 = self.timeline.Box(id="b3", frames=22, prompt="Same scene cut", seed=3, cut=True, first="", last="", new_scene=False)
        b4 = self.timeline.Box(id="b4", frames=22, prompt="Scene 2", seed=4, cut=True, first="", last="", new_scene=True)
        tl = self.timeline.Timeline(prompt="Film", boxes=[b1, b2, b3, b4])

        # layout_key() depends only on Timeline/Box fields and is stable across metadata serialization.
        keys_before = [self.timeline.layout_key(tl, i, 22) for i in range(4)]

        # Verify H3C_SaveSegment persists cut/new_scene/join from segment.timeline into manifest.json.
        expected = [
            {"cut": False, "new_scene": False, "join": "continue"},
            {"cut": False, "new_scene": False, "join": "continue"},
            {"cut": True, "new_scene": False, "join": "cut"},
            {"cut": True, "new_scene": True, "join": "new_scene"},
        ]
        for box, exp in zip(tl.boxes, expected):
            meta = self.scene_join.box_boundary_metadata(box)
            self.assertEqual(meta, exp)
            # Ensure UNSAVED does not strip any of the three canonical fields.
            filtered = {k: v for k, v in meta.items() if k not in self.nodes.UNSAVED}
            self.assertEqual(filtered, exp)

        keys_after = [self.timeline.layout_key(tl, i, 22) for i in range(4)]
        self.assertEqual(keys_before, keys_after)

    def test_continuous_export_without_timeline_isolates_scene_room_tone(self):
        with tempfile.TemporaryDirectory(prefix="h3c_cont_scene_") as tmpdir:
            seq_name = "multi_scene_persisted"
            folder = os.path.join(tmpdir, seq_name)
            self._write_two_scene_sequence(folder, persist_metadata=True)
            v_vae, a_vae = self._make_fake_vaes(sr=16000)

            captured_joins = []
            captured_out_waves = []
            orig_crossbed = self.audio_halo.crossbed_cut_audio_waveforms

            def _spy_crossbed(waveforms, sample_rate, **kwargs):
                captured_joins.append(list(kwargs.get("joins") or []))
                out = orig_crossbed(waveforms, sample_rate, **kwargs)
                captured_out_waves.append((out.clone(), [int(w.shape[-1]) for w in waveforms]))
                return out

            with mock.patch.object(self.audio_halo, "crossbed_cut_audio_waveforms", side_effect=_spy_crossbed):
                _written_path, info = self.continuous_decode.export_continuous_latent(
                    folder,
                    seq_name,
                    v_vae,
                    audio_vae=a_vae,
                    timeline=None,
                    room_tone_matching=True,
                )

            self.assertEqual(len(captured_joins), 1)
            self.assertEqual(captured_joins[0], ["continue", "new_scene"])
            # Verify Scene 1's 180 Hz room tone does NOT bleed into Scene 2's interior!
            out_wave, lengths = captured_out_waves[0]
            s1_len = lengths[0]
            scene2_interior = out_wave[:, s1_len + 256 :]
            self.assertLess(
                float(scene2_interior.abs().max().item()),
                1e-4,
                "Scene 1 room tone bled into Scene 2 across new_scene boundary!",
            )
            # No legacy-manifest transparency warning when entries carry explicit metadata.
            self.assertNotIn("scene-boundary metadata", info)

    def test_legacy_manifest_without_timeline_emits_transparency_note_and_defaults_to_cut(self):
        with tempfile.TemporaryDirectory(prefix="h3c_cont_legacy_") as tmpdir:
            seq_name = "multi_scene_legacy"
            folder = os.path.join(tmpdir, seq_name)
            manifest = self._write_two_scene_sequence(folder, persist_metadata=False)
            v_vae, a_vae = self._make_fake_vaes(sr=16000)

            captured_joins = []
            orig_crossbed = self.audio_halo.crossbed_cut_audio_waveforms

            def _spy_crossbed(waveforms, sample_rate, **kwargs):
                captured_joins.append(list(kwargs.get("joins") or []))
                return orig_crossbed(waveforms, sample_rate, **kwargs)

            with mock.patch.object(self.audio_halo, "crossbed_cut_audio_waveforms", side_effect=_spy_crossbed):
                _written_path, info = self.continuous_decode.export_continuous_latent(
                    folder,
                    seq_name,
                    v_vae,
                    audio_vae=a_vae,
                    timeline=None,
                    room_tone_matching=True,
                )

            self.assertEqual(len(captured_joins), 1)
            self.assertEqual(captured_joins[0], ["cut", "cut"])
            self.assertIn("scene-boundary metadata", info)

            # With a live timeline, no legacy transparency note is emitted.
            b1 = self.timeline.Box(id="b1", frames=22, prompt="", seed=1, cut=False, first="", last="", new_scene=False)
            b2 = self.timeline.Box(id="b2", frames=22, prompt="", seed=2, cut=True, first="", last="", new_scene=True)
            tl = self.timeline.Timeline(prompt="", boxes=[b1, b2])
            scenes = self.continuous_decode.partition_scenes(manifest["segments"], folder=folder)
            notes_with_tl = self.continuous_decode._collect_transparency_notes(
                manifest, manifest["segments"], scenes=scenes, parsed_timeline=tl
            )
            self.assertFalse(any("scene-boundary metadata" in n for n in notes_with_tl))

            # With a single scene run, no legacy transparency note is emitted.
            notes_single = self.continuous_decode._collect_transparency_notes(
                manifest, manifest["segments"][:1], scenes=scenes[:1], parsed_timeline=None
            )
            self.assertFalse(any("scene-boundary metadata" in n for n in notes_single))

    def test_generated_audio_without_timeline_passes_new_scene_joins(self):
        with tempfile.TemporaryDirectory(prefix="h3c_gen_audio_") as tmpdir:
            folder = os.path.join(tmpdir, "seq")
            manifest = self._write_two_scene_sequence(folder, persist_metadata=True)
            parts = [(e, 0, 22, False) for e in manifest["segments"]]

            captured = {}

            def _fake_assemble(items, **kwargs):
                captured["kwargs"] = kwargs
                return (self.torch.zeros((2, 16000), dtype=self.torch.float32), 16000)

            with mock.patch.object(self.nodes.media, "assemble_entry_audio", side_effect=_fake_assemble):
                self.nodes._generated_audio(folder, parts, manifest=manifest, timeline=None, room_tone_matching=True)

            self.assertIn("joins", captured["kwargs"])
            self.assertEqual(captured["kwargs"]["joins"], ["continue", "new_scene"])

    def test_export_seams_and_benchmark_classify_saved_scene_cuts_without_timeline(self):
        e1 = {
            "index": 1,
            "frames": 22,
            "context_frames": 0,
            "timeline": {"box": "b1", "cut": False, "new_scene": False, "join": "continue"},
        }
        e2 = {
            "index": 2,
            "frames": 22,
            "context_frames": 0,
            "timeline": {"box": "b2", "cut": True, "new_scene": False, "join": "cut"},
        }
        e3 = {
            "index": 3,
            "frames": 22,
            "context_frames": 0,
            "timeline": {"box": "b3", "cut": True, "new_scene": True, "join": "new_scene"},
        }
        e_legacy = {
            "index": 4,
            "frames": 22,
            "context_frames": 0,
            "timeline": {"box": "b4"},
        }

        ordered = [(e1, 0, 22, 22), (e2, 0, 22, 22), (e3, 0, 22, 22)]
        ordered_bounds = self.export_seams.boundaries_from_ordered_parts(ordered, timeline=None)
        self.assertEqual(len(ordered_bounds), 2)
        self.assertTrue(ordered_bounds[0]["same_scene"])
        self.assertFalse(ordered_bounds[1]["same_scene"])
        self.assertFalse(ordered_bounds[1]["continuous"])

        cont_bounds = self.export_seams.boundaries_from_continuous_entries([e1, e2, e3])
        self.assertEqual(len(cont_bounds), 2)
        self.assertTrue(cont_bounds[0]["same_scene"])
        self.assertFalse(cont_bounds[1]["same_scene"])
        self.assertFalse(cont_bounds[1]["continuous"])

        self.assertFalse(self.benchmark._is_new_scene(e1))
        self.assertFalse(self.benchmark._is_new_scene(e2))
        self.assertTrue(self.benchmark._is_new_scene(e3))
        self.assertFalse(self.benchmark._is_new_scene(e_legacy))
        self.assertTrue(self.benchmark._is_new_scene({"timeline": {"box": "b5", "join": "new_scene"}}))

        # Verify track_output imports and uses the shared scene_join helper.
        track_output = importlib.import_module("h3_continuity.track_output")
        self.assertIs(track_output.scene_join, self.scene_join)
        self.assertEqual(track_output.scene_join.resolve_entry_join(e3), "new_scene")


if __name__ == "__main__":
    unittest.main()
