"""Unit tests for loader-agnostic trigger_words parsing, prompt injection, and staleness rules."""

from __future__ import annotations

import json
import os
import sys
import tempfile
import types
import unittest

import torch
from safetensors.torch import save_file

from h3_continuity import (
    bridges,
    layers,
    replacement,
    replacement_candidates,
    timeline as rules,
    visual_memory,
)

_SAVED_MODULES: dict[str, types.ModuleType | None] = {}
_INSTALLED_STUBS: list[str] = []


def setUpModule() -> None:
    try:
        import comfy_api.latest  # noqa: F401
        import folder_paths  # noqa: F401
        return
    except ModuleNotFoundError:
        pass
    if os.environ.get("COMFY_ROOT"):
        from tests.continuity_support import enable_comfy_cpu
        enable_comfy_cpu()
        return

    def _register(name: str, mod: types.ModuleType) -> None:
        if name not in sys.modules:
            _SAVED_MODULES[name] = None
            sys.modules[name] = mod
            _INSTALLED_STUBS.append(name)

    def _missing(name: str) -> bool:
        try:
            __import__(name)
            return False
        except ImportError:
            return True

    if _missing("av"):
        av_mod = types.ModuleType("av")
        av_mod.error = types.SimpleNamespace(FFmpegError=RuntimeError)
        _register("av", av_mod)

    if _missing("aiohttp"):
        aio_mod = types.ModuleType("aiohttp")
        aio_mod.ClientError = type("ClientError", (Exception,), {})
        aio_mod.web = types.SimpleNamespace(json_response=lambda *a, **kw: None)
        _register("aiohttp", aio_mod)

    fp = types.ModuleType("folder_paths")
    fp.get_input_directory = lambda: tempfile.gettempdir()
    fp.get_output_directory = lambda: tempfile.gettempdir()
    fp.get_temp_directory = lambda: tempfile.gettempdir()
    fp.get_filename_list = lambda folder: []
    fp.get_annotated_filepath = lambda name: os.path.join(tempfile.gettempdir(), name)
    fp.is_within_directory = lambda root, path: True
    _register("folder_paths", fp)

    nodes_mod = types.ModuleType("nodes")
    nodes_mod.NODE_CLASS_MAPPINGS = {}
    nodes_mod.LoadImage = types.SimpleNamespace(IS_CHANGED=lambda path: path)
    _register("nodes", nodes_mod)

    class _StubInput:
        def __init__(self, kind, id=None, **kwargs):
            self.kind = kind
            self.io_type = kind
            self.id = id
            for k, v in kwargs.items():
                setattr(self, k, v)

    class _StubType:
        def __init__(self, kind):
            self.kind = kind

        def Input(self, id, **kwargs):
            return _StubInput(self.kind, id=id, **kwargs)

        def Output(self, id=None, **kwargs):
            return _StubInput(self.kind, id=id, **kwargs)

    io_mod = types.SimpleNamespace(
        ComfyNode=object,
        Schema=lambda **kwargs: types.SimpleNamespace(**kwargs),
        NodeOutput=lambda *args, **kwargs: args,
        String=_StubType("STRING"),
        Int=_StubType("INT"),
        Float=_StubType("FLOAT"),
        Boolean=_StubType("BOOLEAN"),
        Combo=_StubType("COMBO"),
        Image=_StubType("IMAGE"),
        Audio=_StubType("AUDIO"),
        Latent=_StubType("LATENT"),
        Conditioning=_StubType("CONDITIONING"),
        Model=_StubType("MODEL"),
        Vae=_StubType("VAE"),
        Clip=_StubType("CLIP"),
        Custom=lambda name: _StubType(name),
        Autogrow=types.SimpleNamespace(
            Input=lambda id, **kwargs: _StubInput("AUTOGROW", id=id, **kwargs),
            TemplatePrefix=lambda *a, **kw: None,
            TemplateNames=lambda *a, **kw: None,
        ),
        DynamicCombo=types.SimpleNamespace(
            Input=lambda id, **kwargs: _StubInput("DYNAMIC_COMBO", id=id, **kwargs),
            Option=lambda *a, **kw: None,
        ),
        Hidden=types.SimpleNamespace(unique_id="UNIQUE_ID", prompt="PROMPT", extra_pnginfo="EXTRA_PNGINFO"),
    )
    comfy_api = types.ModuleType("comfy_api")
    comfy_api.__path__ = []
    comfy_api_latest = types.ModuleType("comfy_api.latest")
    comfy_api_latest.__path__ = []
    comfy_api_latest.io = io_mod
    comfy_api_latest.ui = types.SimpleNamespace()
    comfy_api_latest.InputImpl = types.SimpleNamespace(VideoFromFile=lambda *a, **kw: None)
    comfy_api.latest = comfy_api_latest
    input_impl_pkg = types.ModuleType("comfy_api.latest._input_impl")
    input_impl_pkg.__path__ = []
    video_types_mod = types.ModuleType("comfy_api.latest._input_impl.video_types")
    video_types_mod.set_video_color_properties = lambda *a, **kw: None
    video_types_mod.video_stream_color_space = lambda *a, **kw: None
    input_impl_pkg.video_types = video_types_mod
    comfy_api_latest._input_impl = input_impl_pkg
    _register("comfy_api", comfy_api)
    _register("comfy_api.latest", comfy_api_latest)
    _register("comfy_api.latest._input_impl", input_impl_pkg)
    _register("comfy_api.latest._input_impl.video_types", video_types_mod)

    comfy_mod = types.ModuleType("comfy")
    comfy_mod.__path__ = []
    comfy_mm = types.ModuleType("comfy.model_management")
    comfy_mm.throw_exception_if_processing_interrupted = lambda: None
    comfy_mm.get_torch_device = lambda: torch.device("cpu")
    comfy_mod.model_management = comfy_mm
    comfy_utils = types.ModuleType("comfy.utils")
    comfy_nested = types.ModuleType("comfy.nested_tensor")
    comfy_nested.NestedTensor = type("NestedTensor", (), {})
    comfy_mod.utils = comfy_utils
    comfy_mod.nested_tensor = comfy_nested
    _register("comfy", comfy_mod)
    _register("comfy.model_management", comfy_mm)
    _register("comfy.utils", comfy_utils)
    _register("comfy.nested_tensor", comfy_nested)

    comfy_extras = types.ModuleType("comfy_extras")
    comfy_extras.__path__ = []
    na_mod = types.ModuleType("comfy_extras.nodes_audio")
    na_mod.load = lambda *a, **kw: None
    comfy_extras.nodes_audio = na_mod
    _register("comfy_extras", comfy_extras)
    _register("comfy_extras.nodes_audio", na_mod)

    ce_mod = types.ModuleType("comfy_execution")
    ce_mod.__path__ = []
    gu_mod = types.ModuleType("comfy_execution.graph_utils")
    gu_mod.GraphBuilder = type("GraphBuilder", (), {})
    gu_mod.ExecutionBlocker = type("ExecutionBlocker", (), {"__init__": lambda self, v=None: None})
    gu_mod.is_link = lambda v: isinstance(v, list) and len(v) == 2
    ce_mod.graph_utils = gu_mod
    _register("comfy_execution", ce_mod)
    _register("comfy_execution.graph_utils", gu_mod)

    server_mod = types.ModuleType("server")
    server_mod.PromptServer = types.SimpleNamespace(instance=None)
    _register("server", server_mod)


def tearDownModule() -> None:
    if _INSTALLED_STUBS:
        for name in list(sys.modules):
            if name in ("h3_continuity.scene_map", "h3_continuity.stills", "h3_continuity.reference_assets",
                        "h3_continuity.image_recipe", "h3_continuity.timeline_prepare", "h3_continuity.nodes",
                        "h3_continuity.audio_tracks", "h3_continuity.media", "h3_continuity.timeline_node",
                        "h3_continuity.takes", "h3_continuity.refmods", "h3_continuity.story_bible",
                        "h3_continuity.image_descriptions", "h3_continuity.reference_replacements"):
                sys.modules.pop(name, None)
        for name in reversed(_INSTALLED_STUBS):
            prev = _SAVED_MODULES.pop(name, None)
            if prev is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = prev
        _INSTALLED_STUBS.clear()
        _SAVED_MODULES.clear()


def _touch_segment_files(folder: str, stem: str, video_file: str) -> None:
    with open(os.path.join(folder, video_file), "wb") as handle:
        handle.write(b"dummy-mp4")
    save_file({"video": torch.zeros(1)}, os.path.join(folder, stem + ".safetensors"))


class TriggerWordsNormalizationAndInjectionTest(unittest.TestCase):
    def test_normalize_trigger_words_groups_parens_and_dedup(self):
        self.assertEqual(
            rules.normalize_trigger_words("(watercolor_fx:1.20),, ink_outline, , (watercolor_fx:1.20), INK_OUTLINE"),
            "(watercolor_fx:1.20), ink_outline",
        )
        self.assertEqual(
            rules.split_trigger_words("(a, b:1.1), c"),
            ["(a, b:1.1)", "c"],
        )
        self.assertEqual(rules.normalize_trigger_words("  , ,, \n "), "")
        self.assertEqual(rules.normalize_trigger_words(None), "")

    def test_inject_style_line_before_shot_one(self):
        full_ref = (
            "subject_definitions:\n"
            "<Picture 1> is a lantern.\n\n"
            "detailed_description:\n"
            "Warm hand-painted animation.\n"
            "[Shot 1] Medium shot of the lantern.\n\n"
            "overall_soundscape:\nSoft rain.\n\n"
            "non_diegetic_music:\nNone."
        )
        self.assertEqual(
            rules.inject_trigger_words(full_ref, "watercolor_fx, ink_outline"),
            (
                "subject_definitions:\n"
                "<Picture 1> is a lantern.\n\n"
                "detailed_description:\n"
                "watercolor_fx, ink_outline, Warm hand-painted animation.\n"
                "[Shot 1] Medium shot of the lantern.\n\n"
                "overall_soundscape:\nSoft rain.\n\n"
                "non_diegetic_music:\nNone."
            ),
        )

        base_with_style = (
            "integrated_multimodal_description:\n"
            "Warm hand-painted animation.\n"
            "[Shot 1] Medium shot.\n\n"
            "overall_soundscape:\nQuiet room.\n\n"
            "non_diegetic_music:\nNone."
        )
        self.assertEqual(
            rules.inject_trigger_words(base_with_style, "watercolor_fx, ink_outline"),
            (
                "integrated_multimodal_description:\n"
                "watercolor_fx, ink_outline, Warm hand-painted animation.\n"
                "[Shot 1] Medium shot.\n\n"
                "overall_soundscape:\nQuiet room.\n\n"
                "non_diegetic_music:\nNone."
            ),
        )

        # Deduplicate against trigger words already on the target style line (case-insensitive)
        partial_dup = (
            "integrated_multimodal_description:\n"
            "watercolor_fx, Warm hand-painted animation.\n"
            "[Shot 1] Medium shot."
        )
        self.assertEqual(
            rules.inject_trigger_words(partial_dup, "watercolor_fx, ink_outline"),
            (
                "integrated_multimodal_description:\n"
                "ink_outline, watercolor_fx, Warm hand-painted animation.\n"
                "[Shot 1] Medium shot."
            ),
        )

        all_dup = (
            "integrated_multimodal_description:\n"
            "Watercolor_FX, INK_OUTLINE, Warm hand-painted animation.\n"
            "[Shot 1] Medium shot."
        )
        self.assertEqual(rules.inject_trigger_words(all_dup, "watercolor_fx, ink_outline"), all_dup)

        # Word boundary check: "cat" must not be skipped just because "caterpillar" is on the line
        boundary = (
            "integrated_multimodal_description:\n"
            "A caterpillar crawls across a leaf.\n"
            "[Shot 1] Macro close-up."
        )
        self.assertEqual(
            rules.inject_trigger_words(boundary, "cat"),
            (
                "integrated_multimodal_description:\n"
                "cat, A caterpillar crawls across a leaf.\n"
                "[Shot 1] Macro close-up."
            ),
        )

    def test_inject_after_shot_one_when_no_separate_style_line(self):
        prompt = (
            "integrated_multimodal_description:\n"
            "[Shot 1] Medium shot of a lantern.\n\n"
            "overall_soundscape:\nSoft rain.\n\n"
            "non_diegetic_music:\nNone."
        )
        self.assertEqual(
            rules.inject_trigger_words(prompt, "watercolor_fx, ink_outline"),
            (
                "integrated_multimodal_description:\n"
                "[Shot 1] watercolor_fx, ink_outline, Medium shot of a lantern.\n\n"
                "overall_soundscape:\nSoft rain.\n\n"
                "non_diegetic_music:\nNone."
            ),
        )

        bare = "[Shot 1] Medium shot."
        self.assertEqual(
            rules.inject_trigger_words(bare, "watercolor_fx, ink_outline"),
            "[Shot 1] watercolor_fx, ink_outline, Medium shot.",
        )

    def test_inject_ignores_alignment_and_dialogue_shot_mentions(self):
        aligned_no_style = (
            "For the target video, at 0.00 seconds into the target video, "
            "<Picture 1> (from [Shot 1]) is fully referenced.\n\n"
            "integrated_multimodal_description:\n"
            "[Shot 1] Medium shot."
        )
        self.assertEqual(
            rules.inject_trigger_words(aligned_no_style, "watercolor_fx, ink_outline"),
            (
                "For the target video, at 0.00 seconds into the target video, "
                "<Picture 1> (from [Shot 1]) is fully referenced.\n\n"
                "integrated_multimodal_description:\n"
                "[Shot 1] watercolor_fx, ink_outline, Medium shot."
            ),
        )

        aligned_with_style = (
            "For the target video, at 0.00 seconds into the target video, "
            "<Picture 1> (from [Shot 1]) is fully referenced.\n\n"
            "integrated_multimodal_description:\n"
            "Warm hand-painted animation.\n"
            "[Shot 1] Medium shot."
        )
        self.assertEqual(
            rules.inject_trigger_words(aligned_with_style, "watercolor_fx, ink_outline"),
            (
                "For the target video, at 0.00 seconds into the target video, "
                "<Picture 1> (from [Shot 1]) is fully referenced.\n\n"
                "integrated_multimodal_description:\n"
                "watercolor_fx, ink_outline, Warm hand-painted animation.\n"
                "[Shot 1] Medium shot."
            ),
        )

        # Alignment line directly before [Shot 1] without a section header must not be treated as a style line
        aligned_bare = (
            "For the target video, at 0.00 seconds into the target video, "
            "<Picture 1> (from [Shot 1]) is fully referenced.\n\n"
            "[Shot 1] Medium shot."
        )
        self.assertEqual(
            rules.inject_trigger_words(aligned_bare, "watercolor_fx, ink_outline"),
            (
                "For the target video, at 0.00 seconds into the target video, "
                "<Picture 1> (from [Shot 1]) is fully referenced.\n\n"
                "[Shot 1] watercolor_fx, ink_outline, Medium shot."
            ),
        )

        # [Shot 1] inside <d>...</d> dialogue must never trigger a false shot match
        dialogue_mention = (
            "She says <d>[English] Remember\n"
            "[Shot 1] from earlier</d> in the hallway."
        )
        self.assertEqual(
            rules.inject_trigger_words(dialogue_mention, "watercolor_fx"),
            (
                "watercolor_fx, She says <d>[English] Remember\n"
                "[Shot 1] from earlier</d> in the hallway."
            ),
        )

    def test_inject_plain_and_bridge_prompts_without_shot_one(self):
        self.assertEqual(
            rules.inject_trigger_words("A lantern sways in the rain.", "watercolor_fx, ink_outline"),
            "watercolor_fx, ink_outline, A lantern sways in the rain.",
        )

        flf2va_bridge = (
            "How the reference pictures align with the target video — "
            "Picture 1 (from Shot 1) aligns with the 0.00-second mark of the target video; "
            "Picture 2 (from Shot 1) aligns with the 0.92-second mark of the target video.\n\n"
            "Slow dolly forward."
        )
        self.assertEqual(
            rules.inject_trigger_words(flf2va_bridge, "watercolor_fx, ink_outline"),
            (
                "How the reference pictures align with the target video — "
                "Picture 1 (from Shot 1) aligns with the 0.00-second mark of the target video; "
                "Picture 2 (from Shot 1) aligns with the 0.92-second mark of the target video.\n\n"
                "watercolor_fx, ink_outline, Slow dolly forward."
            ),
        )

        edit_bridge = (
            "subject_definitions:\n"
            "<Video 1> shows the outgoing shot.\n"
            "<Video 2> shows the incoming shot.\n\n"
            "Generate one continuous, unbroken single-take camera shot."
        )
        self.assertEqual(
            rules.inject_trigger_words(edit_bridge, "watercolor_fx, ink_outline"),
            (
                "subject_definitions:\n"
                "<Video 1> shows the outgoing shot.\n"
                "<Video 2> shows the incoming shot.\n\n"
                "watercolor_fx, ink_outline, Generate one continuous, unbroken single-take camera shot."
            ),
        )

    def test_inject_handles_newline_after_shot_one_and_empty_triggers(self):
        cue_style = (
            "detailed_description:\n"
            "[Shot 1]\n"
            "Style: Warm look\n"
            "Composition: Wide"
        )
        self.assertEqual(
            rules.inject_trigger_words(cue_style, "watercolor_fx, ink_outline"),
            (
                "detailed_description:\n"
                "[Shot 1] watercolor_fx, ink_outline\n"
                "Style: Warm look\n"
                "Composition: Wide"
            ),
        )

        for empty in ("", "   ", "  , ,, \n ", None):
            self.assertEqual(rules.inject_trigger_words(cue_style, empty), cue_style)


class TriggerWordsPlanningAndStalenessTest(unittest.TestCase):
    def test_visual_memory_box_prompt_injects_before_memory_note(self):
        doc = {
            "version": 1,
            "boxes": [
                {
                    "id": "a",
                    "frames": 124,
                    "seed": 1,
                    "prompt": (
                        "integrated_multimodal_description:\n"
                        "[Shot 1] Wide shot of a street.\n\n"
                        "overall_soundscape:\nWind.\n\n"
                        "non_diegetic_music:\nNone."
                    ),
                },
                {
                    "id": "b",
                    "frames": 124,
                    "seed": 2,
                    "cut": True,
                    "memory": "scene",
                    "prompt": (
                        "integrated_multimodal_description:\n"
                        "[Shot 1] Medium shot of a lantern.\n\n"
                        "overall_soundscape:\nWind.\n\n"
                        "non_diegetic_music:\nNone."
                    ),
                },
            ],
        }
        tl = rules.parse(json.dumps(doc))
        plan = rules.plan_box(tl, 1, 39, True, 960, 544, 720, [], [], trigger_words="watercolor_fx, ink_outline")
        records = [{"label": "the preceding shot", "whole": True, "new_scene": False}]
        compiled = visual_memory.box_prompt(tl, 1, 39, plan, records, trigger_words="watercolor_fx, ink_outline")

        self.assertIn("[Shot 1] watercolor_fx, ink_outline, Medium shot of a lantern.", compiled)
        self.assertIn("<Video 1> is an earlier moment of this film (the preceding shot).", compiled)
        self.assertNotIn("watercolor_fx, ink_outline, <Video 1>", compiled)
        self.assertLess(
            compiled.index("<Video 1> is an earlier moment"),
            compiled.index("[Shot 1] watercolor_fx, ink_outline, Medium shot of a lantern."),
        )

    def test_plan_box_layers_bridges_replacements_inject_trigger_words(self):
        doc = {
            "version": 1,
            "requires": ["video-layers-1"],
            "prompt": "",
            "boxes": [
                {
                    "id": "a",
                    "frames": 124,
                    "seed": 1,
                    "prompt": (
                        "integrated_multimodal_description:\n"
                        "Warm hand-painted animation.\n"
                        "[Shot 1] Wide shot.\n\n"
                        "overall_soundscape:\nWind.\n\n"
                        "non_diegetic_music:\nNone."
                    ),
                    "layers": [
                        {
                            "id": "la",
                            "seed": 11,
                            "prompt": (
                                "integrated_multimodal_description:\n"
                                "[Shot 1] Alternate angle.\n\n"
                                "overall_soundscape:\nWind.\n\n"
                                "non_diegetic_music:\nNone."
                            ),
                        }
                    ],
                    "switch": {"fade": 0, "cuts": [{"at": 60, "to": "la"}]},
                },
                {
                    "id": "b",
                    "frames": 124,
                    "seed": 2,
                    "cut": True,
                    "prompt": (
                        "integrated_multimodal_description:\n"
                        "[Shot 1] Close-up.\n\n"
                        "overall_soundscape:\nWind.\n\n"
                        "non_diegetic_music:\nNone."
                    ),
                },
            ],
            "bridges": [
                {"before": "b", "frames": 29, "seed": 3, "prompt": "Smooth camera pan across the hall."}
            ],
        }
        tl = rules.parse(json.dumps(doc))

        # Box plan
        box_with = rules.plan_box(tl, 0, 39, True, 960, 544, 720, [], [], trigger_words="watercolor_fx,, ink_outline")
        self.assertIn("watercolor_fx, ink_outline, Warm hand-painted animation.", box_with.prompt)
        self.assertEqual(box_with.settings.get("trigger_words"), "watercolor_fx, ink_outline")

        box_empty = rules.plan_box(tl, 0, 39, True, 960, 544, 720, [], [], trigger_words="")
        self.assertNotIn("trigger_words", box_empty.settings)

        # Layer plan
        layer_spec = tl.layers["a"][0]
        layer_with = layers.plan(tl, 0, layer_spec, 39, True, 960, 544, 720, [], [], trigger_words="watercolor_fx")
        self.assertIn("[Shot 1] watercolor_fx, Alternate angle.", layer_with.prompt)
        self.assertEqual(layer_with.settings.get("trigger_words"), "watercolor_fx")

        # Bridges: insert, flf2va, edit
        before_seg = {"frames": 124}
        after_seg = {"frames": 124}
        insert_br = tl.bridges[0]
        insert_plan = bridges.plan(tl, insert_br, 39, True, 960, 544, before_seg, after_seg, trigger_words="watercolor_fx")
        self.assertTrue(insert_plan.prompt.startswith("watercolor_fx, Smooth camera pan across the hall."))
        self.assertEqual(insert_plan.settings.get("trigger_words"), "watercolor_fx")
        insert_empty = bridges.plan(tl, insert_br, 39, True, 960, 544, before_seg, after_seg, trigger_words="")
        self.assertNotIn("trigger_words", insert_empty.settings)

        flf_doc = json.loads(json.dumps(doc))
        flf_doc["bridges"] = [{"before": "b", "mode": "flf2va", "frames": 20, "seed": 4, "prompt": "Slow dolly forward."}]
        flf_tl = rules.parse(json.dumps(flf_doc))
        flf_plan = bridges.plan(flf_tl, flf_tl.bridges[0], 39, True, 960, 544, before_seg, after_seg, trigger_words="watercolor_fx")
        self.assertIn("\n\nwatercolor_fx, Slow dolly forward.", flf_plan.prompt)
        self.assertEqual(flf_plan.settings.get("trigger_words"), "watercolor_fx")

        edit_doc = json.loads(json.dumps(doc))
        edit_doc["bridges"] = [{"before": "b", "mode": "edit", "left": 14, "right": 15, "seed": 5, "prompt": "Glide left."}]
        edit_tl = rules.parse(json.dumps(edit_doc))
        edit_plan = bridges.plan(edit_tl, edit_tl.bridges[0], 39, True, 960, 544, before_seg, after_seg, trigger_words="watercolor_fx")
        self.assertIn("\n\nwatercolor_fx, Generate one continuous", edit_plan.prompt)
        self.assertEqual(edit_plan.settings.get("trigger_words"), "watercolor_fx")

        # Replacement candidate plan
        rep_doc = json.loads(json.dumps(doc))
        rep_doc["boxes"][0].pop("layers", None)
        rep_doc["boxes"][0].pop("switch", None)
        rep_doc["bridges"] = [{"before": "b", "mode": "replace", "left": 14, "right": 15, "seed": 6, "prompt": "Smooth turn."}]
        rep_tl = rules.parse(json.dumps(rep_doc))
        rep_bridge = rep_tl.replacements[0]
        shape = replacement.geometry(rep_tl, rep_bridge, 39)
        state = replacement_candidates.State(rep_bridge, 1, "next", "", shape, "reg", "rec")
        rep_with = replacement_candidates.plan(rep_tl, state, 960, 544, 39, True, trigger_words="watercolor_fx")
        self.assertIn("\n\nwatercolor_fx, Smooth turn.", rep_with.prompt)
        self.assertEqual(rep_with.settings.get("trigger_words"), "watercolor_fx")
        rep_empty = replacement_candidates.plan(rep_tl, state, 960, 544, 39, True, trigger_words="")
        self.assertNotIn("trigger_words", rep_empty.settings)

    def test_settings_match_and_bridge_reason_trigger_words_compat(self):
        legacy_saved = rules.box_settings(True, "t2va", 960, 544, 39, True, 720)
        self.assertNotIn("trigger_words", legacy_saved)

        # Legacy take matches empty and None (unknown linked status poll), fails non-empty
        self.assertTrue(rules.settings_match(legacy_saved, rules.box_settings(True, "t2va", 960, 544, 39, True, 720, trigger_words="")))
        self.assertTrue(rules.settings_match(legacy_saved, rules.box_settings(True, "t2va", 960, 544, 39, True, 720, trigger_words=None)))
        self.assertFalse(rules.settings_match(legacy_saved, rules.box_settings(True, "t2va", 960, 544, 39, True, 720, trigger_words="watercolor_fx")))

        # Saved with trigger_words matches same value and None, fails empty or different value
        tagged_saved = rules.box_settings(True, "t2va", 960, 544, 39, True, 720, trigger_words="watercolor_fx")
        self.assertEqual(tagged_saved["trigger_words"], "watercolor_fx")
        self.assertTrue(rules.settings_match(tagged_saved, rules.box_settings(True, "t2va", 960, 544, 39, True, 720, trigger_words="WATERCOLOR_FX")))
        self.assertTrue(rules.settings_match(tagged_saved, rules.box_settings(True, "t2va", 960, 544, 39, True, 720, trigger_words=None)))
        self.assertFalse(rules.settings_match(tagged_saved, rules.box_settings(True, "t2va", 960, 544, 39, True, 720, trigger_words="")))
        self.assertFalse(rules.settings_match(tagged_saved, rules.box_settings(True, "t2va", 960, 544, 39, True, 720, trigger_words="oil_paint")))

        # layers.settings preserves None when omitted from known (status poll) and checks exact value when present
        layer_doc = {
            "version": 1,
            "requires": ["video-layers-1"],
            "boxes": [{
                "id": "a", "frames": 124, "seed": 1, "prompt": "p",
                "layers": [{"id": "la", "seed": 2, "prompt": "q"}],
                "switch": {"fade": 0, "cuts": [{"at": 60, "to": "la"}]},
            }],
        }
        layer_tl = rules.parse(json.dumps(layer_doc))
        layer_spec = layer_tl.layers["a"][0]
        known_poll = {"width": 960, "height": 544, "carry_audio": True, "ref_image_size": 720}
        self.assertIsNone(layers.settings(layer_tl, 0, layer_spec, known_poll, 39).get("trigger_words"))
        self.assertTrue(rules.settings_match(tagged_saved, layers.settings(layer_tl, 0, layer_spec, known_poll, 39)))
        known_exec_empty = {**known_poll, "trigger_words": ""}
        self.assertFalse(rules.settings_match(tagged_saved, layers.settings(layer_tl, 0, layer_spec, known_exec_empty, 39)))

        # bridges.reason across insert, flf2va, and edit modes
        with tempfile.TemporaryDirectory() as folder:
            _touch_segment_files(folder, "seg_a", "seg_a.mp4")
            _touch_segment_files(folder, "seg_b", "seg_b.mp4")
            _touch_segment_files(folder, "br_b", "br_b.mp4")

            before_entry = {"index": 1, "stem": "seg_a", "frames": 124, "video": {"file": "seg_a.mp4"}, "timeline": {"box": "a"}}
            after_entry = {"index": 2, "stem": "seg_b", "frames": 124, "video": {"file": "seg_b.mp4"}, "timeline": {"box": "b"}}

            for mode, br_cfg in (
                ("insert", {"before": "b", "frames": 29, "seed": 3, "prompt": "Smooth pan."}),
                ("flf2va", {"before": "b", "mode": "flf2va", "frames": 20, "seed": 4, "prompt": "Slow dolly."}),
                ("edit", {"before": "b", "mode": "edit", "left": 14, "right": 15, "seed": 5, "prompt": "Glide left."}),
            ):
                doc = {
                    "version": 1,
                    "boxes": [
                        {"id": "a", "frames": 124, "seed": 1, "prompt": "p"},
                        {"id": "b", "frames": 124, "seed": 2, "cut": True, "prompt": "q"},
                    ],
                    "bridges": [br_cfg],
                }
                tl = rules.parse(json.dumps(doc))
                br = tl.bridges[0]
                br_layout = bridges.layout(tl, br)

                legacy_entry = {
                    "box": "b",
                    "stem": "br_b",
                    "video": {"file": "br_b.mp4"},
                    "timeline": {
                        "bridge": "b",
                        "mode": mode,
                        "layout": br_layout,
                        "settings": bridges.settings(960, 544, 39, True),
                        "from": bridges.link(folder, before_entry),
                        "to": bridges.link(folder, after_entry),
                    },
                }

                # Legacy bridge stays current when trigger_words is "" or None (status poll)
                wanted_empty = bridges.key(tl, br, bridges.settings(960, 544, 39, True, trigger_words=""))
                wanted_poll = bridges.key(tl, br, bridges.settings(960, 544, 39, True, trigger_words=None))
                wanted_set = bridges.key(tl, br, bridges.settings(960, 544, 39, True, trigger_words="watercolor_fx"))

                self.assertEqual(bridges.reason(folder, legacy_entry, wanted_empty, before_entry, after_entry), "", f"mode={mode}")
                self.assertEqual(bridges.reason(folder, legacy_entry, wanted_poll, before_entry, after_entry), "", f"mode={mode}")
                self.assertNotEqual(bridges.reason(folder, legacy_entry, wanted_set, before_entry, after_entry), "", f"mode={mode}")

                # Bridge saved with watercolor_fx stays current on None poll & matching trigger, stale on "" or "oil_paint"
                tagged_entry = json.loads(json.dumps(legacy_entry))
                tagged_entry["timeline"]["settings"] = bridges.settings(960, 544, 39, True, trigger_words="watercolor_fx")
                wanted_other = bridges.key(tl, br, bridges.settings(960, 544, 39, True, trigger_words="oil_paint"))

                self.assertIn("trigger_words", wanted_poll["settings"])
                self.assertIsNone(wanted_poll["settings"]["trigger_words"])
                self.assertEqual(bridges.reason(folder, tagged_entry, wanted_set, before_entry, after_entry), "", f"mode={mode}")
                self.assertEqual(bridges.reason(folder, tagged_entry, wanted_poll, before_entry, after_entry), "", f"mode={mode}")
                self.assertNotEqual(bridges.reason(folder, tagged_entry, wanted_empty, before_entry, after_entry), "", f"mode={mode}")
                self.assertNotEqual(bridges.reason(folder, tagged_entry, wanted_other, before_entry, after_entry), "", f"mode={mode}")


if __name__ == "__main__":
    unittest.main()
