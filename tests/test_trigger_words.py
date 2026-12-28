"""Unit tests for loader-agnostic trigger_words parsing, prompt injection, and staleness rules."""

from __future__ import annotations

import json
import os
import sys
import tempfile
import types
import unittest

from unittest import mock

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

    if _missing("jsonschema"):
        js_mod = types.ModuleType("jsonschema")
        js_mod.validate = lambda *a, **kw: None
        js_mod.Draft202012Validator = type("Draft202012Validator", (), {"__init__": lambda self, *a, **kw: None})
        _register("jsonschema", js_mod)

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
        NodeOutput=lambda *args, **kwargs: types.SimpleNamespace(args=args, ui=kwargs.get("ui")),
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
    nv_mod = types.ModuleType("comfy_extras.nodes_video")
    nv_mod.LoadVideo = type("LoadVideo", (), {})
    nv_mod.GetVideoComponents = type("GetVideoComponents", (), {})
    nm_mod = types.ModuleType("comfy_extras.nodes_minimax_h3")
    comfy_extras.nodes_audio = na_mod
    comfy_extras.nodes_video = nv_mod
    comfy_extras.nodes_minimax_h3 = nm_mod
    _register("comfy_extras", comfy_extras)
    _register("comfy_extras.nodes_audio", na_mod)
    _register("comfy_extras.nodes_video", nv_mod)
    _register("comfy_extras.nodes_minimax_h3", nm_mod)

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

    def test_inject_preserves_single_line_visual_and_preamble_headers(self):
        # 1. Single-line integrated_multimodal_description: [Shot 1] ...
        single_shot = (
            "integrated_multimodal_description: [Shot 1] Wide shot on Mara.\n\n"
            "overall_soundscape: Quiet.\n\n"
            "non_diegetic_music: None."
        )
        self.assertEqual(
            rules.inject_trigger_words(single_shot, "watercolor_fx, ink_outline"),
            (
                "integrated_multimodal_description: [Shot 1] watercolor_fx, ink_outline, Wide shot on Mara.\n\n"
                "overall_soundscape: Quiet.\n\n"
                "non_diegetic_music: None."
            ),
        )

        # 2. join_prompts output on a single-line integrated_multimodal_description
        joined = rules.join_prompts("Warm style.", single_shot)
        self.assertEqual(
            rules.inject_trigger_words(joined, "watercolor_fx, ink_outline"),
            (
                "integrated_multimodal_description: watercolor_fx, ink_outline, Warm style.\n"
                "[Shot 1] Wide shot on Mara.\n\n"
                "overall_soundscape: Quiet.\n\n"
                "non_diegetic_music: None."
            ),
        )

        # 3. Single-line detailed_description: Warm style.\n[Shot 1] ...
        detailed_inline = "detailed_description: Warm style.\n[Shot 1] Wide shot."
        self.assertEqual(
            rules.inject_trigger_words(detailed_inline, "watercolor_fx, ink_outline"),
            "detailed_description: watercolor_fx, ink_outline, Warm style.\n[Shot 1] Wide shot.",
        )

        # 4. Alignment line + single-line integrated_multimodal_description: [Shot 1] ...
        aligned_inline = (
            "For the target video, at 0.00 seconds into the target video, "
            "<Picture 1> (from [Shot 1]) is fully referenced.\n\n"
            "integrated_multimodal_description: [Shot 1] Wide shot."
        )
        self.assertEqual(
            rules.inject_trigger_words(aligned_inline, "watercolor_fx, ink_outline"),
            (
                "For the target video, at 0.00 seconds into the target video, "
                "<Picture 1> (from [Shot 1]) is fully referenced.\n\n"
                "integrated_multimodal_description: [Shot 1] watercolor_fx, ink_outline, Wide shot."
            ),
        )

        # 5. Single-line subject_definitions: <Video 1> ... before plain prose (no [Shot 1])
        subj_inline = "subject_definitions: <Video 1> outgoing shot.\n\nGenerate one continuous shot."
        self.assertEqual(
            rules.inject_trigger_words(subj_inline, "watercolor_fx"),
            "subject_definitions: <Video 1> outgoing shot.\n\nwatercolor_fx, Generate one continuous shot.",
        )

        # 6. Single-line detailed_description: plain prose (no [Shot 1])
        self.assertEqual(
            rules.inject_trigger_words("detailed_description: A lantern sways.", "watercolor_fx"),
            "detailed_description: watercolor_fx, A lantern sways.",
        )

        # Arbitrary colon in prose must NOT falsely match [Shot 1]
        prose_colon = "Note: [Shot 1] is mentioned here."
        self.assertEqual(
            rules.inject_trigger_words(prose_colon, "watercolor_fx"),
            "watercolor_fx, Note: [Shot 1] is mentioned here.",
        )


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


class H3CTimelineTriggerWordsWiringTest(unittest.TestCase):
    def _dummy_segment(self, name: str, folder: str, index: int, frames: int):
        from h3_continuity import nodes as continuity
        seq = continuity.SequenceRef(name, folder, index, None, None, None)
        return continuity.SegmentPlan(
            sequence=seq,
            context_frames=0,
            carried_ticks=0,
            frames=frames,
            latent_size=(34, 60),
            carried_video=None,
            carried_audio=None,
            description="",
            preserve_following=True,
        )

    def _dummy_latent(self, frames: int = 124):
        from h3_continuity import timing
        tokens = timing.tokens_for_frames(frames)
        ticks = timing.ticks_for_frames(frames)
        v = torch.zeros((1, 24, tokens, 34, 60), dtype=torch.float32)
        a = torch.zeros((1, 32, 2, ticks), dtype=torch.float32)
        return v, a

    def test_h3c_timeline_schema_declares_optional_force_input_trigger_words(self):
        from h3_continuity import timeline_node
        schema = timeline_node.H3C_Timeline.define_schema()
        self.assertTrue(schema.inputs)
        port = schema.inputs[-1]
        self.assertEqual(port.id, "trigger_words")
        self.assertEqual(getattr(port, "io_type", None), "STRING")
        self.assertTrue(getattr(port, "optional", False))
        self.assertTrue(getattr(port, "force_input", False))
        self.assertEqual(getattr(port, "default", None), "")

    def test_h3c_timeline_execute_box_injects_trigger_words_and_records_settings(self):
        from h3_continuity import conditioning, nodes as continuity, timeline_node
        from h3_continuity.timeline_api import service as tl_service

        style_doc = {
            "version": 1,
            "boxes": [{
                "id": "b1",
                "frames": 124,
                "seed": 7,
                "prompt": (
                    "integrated_multimodal_description:\n"
                    "Warm hand-painted animation.\n"
                    "[Shot 1] Wide shot of a harbor.\n\n"
                    "overall_soundscape:\nWaves.\n\n"
                    "non_diegetic_music:\nNone."
                ),
            }],
        }
        no_style_doc = {
            "version": 1,
            "boxes": [{
                "id": "b1",
                "frames": 124,
                "seed": 7,
                "prompt": (
                    "integrated_multimodal_description:\n"
                    "[Shot 1] Wide shot of a harbor.\n\n"
                    "overall_soundscape:\nWaves.\n\n"
                    "non_diegetic_music:\nNone."
                ),
            }],
        }

        with tempfile.TemporaryDirectory() as seq_root:
            encoded_prompts: list[str] = []

            def fake_encode(box, *args, **kwargs):
                encoded_prompts.append(box.prompt)
                return ([["emb", {}]], {"samples": None})

            def fake_prepare(sequence, latent, context, carry_audio, positive, negative, **kwargs):
                seg = self._dummy_segment(sequence.name, sequence.folder, sequence.index, 124)
                return latent, positive, negative, seg, {}

            with (
                mock.patch.object(continuity, "sequences_root", return_value=seq_root),
                mock.patch.object(tl_service, "authorize_sequence", return_value=None),
                mock.patch.object(conditioning, "encode", side_effect=fake_encode),
                mock.patch.object(continuity, "prepare_segment", side_effect=fake_prepare),
            ):
                # 1. With style line before [Shot 1]
                out = timeline_node.H3C_Timeline.execute(
                    clip=object(), vae=object(), name="seq_style", width=960, height=544,
                    context_frames="39", carry_audio=True, ref_image_size="match",
                    timeline=json.dumps(style_doc), trigger_words="watercolor_fx,, ink_outline",
                )
                segment = out.args[3]
                final_prompt = out.args[5]
                expected_style = (
                    "integrated_multimodal_description:\n"
                    "watercolor_fx, ink_outline, Warm hand-painted animation.\n"
                    "[Shot 1] Wide shot of a harbor.\n\n"
                    "overall_soundscape:\nWaves.\n\n"
                    "non_diegetic_music:\nNone."
                )
                self.assertEqual(final_prompt, expected_style)
                self.assertEqual(segment.description, expected_style)
                self.assertEqual(encoded_prompts[-1], expected_style)
                self.assertEqual(segment.timeline["settings"]["trigger_words"], "watercolor_fx, ink_outline")

                # 2. Without separate style line before [Shot 1]
                out2 = timeline_node.H3C_Timeline.execute(
                    clip=object(), vae=object(), name="seq_nostyle", width=960, height=544,
                    context_frames="39", carry_audio=True, ref_image_size="match",
                    timeline=json.dumps(no_style_doc), trigger_words="watercolor_fx, ink_outline",
                )
                expected_no_style = (
                    "integrated_multimodal_description:\n"
                    "[Shot 1] watercolor_fx, ink_outline, Wide shot of a harbor.\n\n"
                    "overall_soundscape:\nWaves.\n\n"
                    "non_diegetic_music:\nNone."
                )
                self.assertEqual(out2.args[5], expected_no_style)
                self.assertEqual(out2.args[3].description, expected_no_style)
                self.assertEqual(encoded_prompts[-1], expected_no_style)
                self.assertEqual(out2.args[3].timeline["settings"]["trigger_words"], "watercolor_fx, ink_outline")

                # 3. Empty trigger_words leaves prompt untouched and omits "trigger_words" key
                out3 = timeline_node.H3C_Timeline.execute(
                    clip=object(), vae=object(), name="seq_empty", width=960, height=544,
                    context_frames="39", carry_audio=True, ref_image_size="match",
                    timeline=json.dumps(no_style_doc), trigger_words="",
                )
                self.assertEqual(out3.args[5], no_style_doc["boxes"][0]["prompt"])
                self.assertNotIn("trigger_words", out3.args[3].timeline["settings"])

    def test_h3c_timeline_visual_patch_injects_and_audio_patch_skips_trigger_words(self):
        from h3_continuity import conditioning, latents, shot_preview, store, timeline_node

        with tempfile.TemporaryDirectory() as folder:
            v, a = self._dummy_latent(124)
            base_entry = {
                "index": 1,
                "stem": "seg_001",
                "frames": 124,
                "context_frames": 0,
                "created": "2026-12-27T00:00:00",
                "video": {"file": "seg_001.mp4"},
                "timeline": {"box": "b1", "settings": {"width": 960, "height": 544}},
            }
            with open(os.path.join(folder, "seg_001.mp4"), "wb") as handle:
                handle.write(b"dummy-mp4")
            save_file({"video": v, "audio": a}, os.path.join(folder, "seg_001.safetensors"))

            manifest = {"segments": [base_entry], "bridges": [], "layers": [], "patches": []}
            doc = {
                "version": 1,
                "boxes": [{
                    "id": "b1",
                    "frames": 124,
                    "seed": 7,
                    "prompt": "Base shot.",
                    "patches": [
                        {
                            "id": "p_vis",
                            "kind": "ai_chunk",
                            "in_frame": 20,
                            "out_frame": 50,
                            "prompt": "Swap the lantern to glowing blue glass.",
                            "seed": 19,
                            "exit_mode": "keep_ending",
                            "ref_mode": "no_video_ref",
                        },
                        {
                            "id": "p_kf",
                            "kind": "keyframe_chunk",
                            "in_frame": 60,
                            "out_frame": 100,
                            "guide_frame": 80,
                            "keyframe_image": {"filename": "guide.png", "type": "input", "subfolder": ""},
                            "prompt": "Turn the lantern toward the doorway.",
                            "seed": 23,
                            "exit_mode": "keep_ending",
                            "ref_mode": "no_video_ref",
                        },
                        {
                            "id": "p_aud",
                            "kind": "audio_patch",
                            "in_frame": 102,
                            "out_frame": 122,
                            "audio_mode": "ai_audio_only",
                            "prompt": "Soft distant thunder and rain on roof.",
                            "seed": 29,
                        },
                    ],
                }],
            }
            parsed = rules.parse(json.dumps(doc))
            by_index = {1: base_entry}
            known = bridges.settings(960, 544, 39, True, trigger_words="watercolor_fx")
            captured_chunk_prompts: list[str] = []
            captured_audio_prompts: list[str] = []

            def fake_encode_chunk(prompt, *args, **kwargs):
                captured_chunk_prompts.append(prompt)
                return ([["emb", {}]], {"samples": (v.clone(), a.clone())})

            fake_core = types.SimpleNamespace(
                MiniMaxH3AddGuide=types.SimpleNamespace(
                    execute=lambda positive, latent, frame_idx, **kwargs: types.SimpleNamespace(args=(positive,))
                ),
                MiniMaxH3ImageToVideo=types.SimpleNamespace(
                    execute=lambda clip, vae, prompt, w, h, f: (
                        captured_audio_prompts.append(prompt)
                        or types.SimpleNamespace(args=([["emb", {}]], {"samples": (v.clone(), a.clone())}))
                    )
                ),
            )

            with (
                mock.patch.object(conditioning, "encode_chunk", side_effect=fake_encode_chunk),
                mock.patch.object(conditioning, "_core", return_value=fake_core),
                mock.patch.object(latents, "split_h3_latent", side_effect=lambda lat, *a, **kw: lat["samples"]),
                mock.patch.object(latents, "build_continuation", side_effect=lambda lat, pv, pa, pf, ca, **kw: (lat, pv, pa, 0)),
                mock.patch.object(latents, "build_ending", side_effect=lambda lat, sv, sa, sf, ca, **kw: (lat, sv, sa)),
                mock.patch.object(latents, "drop_guides_before", side_effect=lambda cond, *a, **kw: (cond, 0)),
                mock.patch.object(latents, "build_audio_patch", side_effect=lambda rv, ra, *a, **kw: {"samples": (rv, ra)}),
                mock.patch.object(shot_preview, "load_patch_guide_image", return_value=torch.zeros((1, 64, 64, 3))),
                mock.patch.object(timeline_node, "_status", return_value={}),
            ):
                # 1. Visual ai_chunk patch injects trigger_words
                vis_out = timeline_node.H3C_Timeline.patch(
                    parsed, "p_vis",
                    name="demo", folder=folder, manifest=manifest, by_index=by_index,
                    is_done=lambda i, e: True, known=known, ref_image_size="match", complete=True,
                    media=lambda t, i: ({}, {}), clip=object(), vae=object(), audio_vae=None,
                    negative=[], trigger_words="watercolor_fx",
                )
                self.assertEqual(vis_out.args[5], "watercolor_fx, Swap the lantern to glowing blue glass.")
                self.assertEqual(captured_chunk_prompts[-1], "watercolor_fx, Swap the lantern to glowing blue glass.")
                self.assertEqual(vis_out.args[3].timeline["trigger_words"], "watercolor_fx")

                # 2. Keyframe visual patch injects trigger_words
                kf_out = timeline_node.H3C_Timeline.patch(
                    parsed, "p_kf",
                    name="demo", folder=folder, manifest=manifest, by_index=by_index,
                    is_done=lambda i, e: True, known=known, ref_image_size="match", complete=True,
                    media=lambda t, i: ({}, {}), clip=object(), vae=object(), audio_vae=None,
                    negative=[], trigger_words="watercolor_fx",
                )
                self.assertEqual(kf_out.args[5], "watercolor_fx, Turn the lantern toward the doorway.")
                self.assertEqual(captured_chunk_prompts[-1], "watercolor_fx, Turn the lantern toward the doorway.")
                self.assertEqual(kf_out.args[3].timeline["trigger_words"], "watercolor_fx")

                # 3. Audio-only patch skips trigger_words completely
                aud_out = timeline_node.H3C_Timeline.patch(
                    parsed, "p_aud",
                    name="demo", folder=folder, manifest=manifest, by_index=by_index,
                    is_done=lambda i, e: True, known=known, ref_image_size="match", complete=True,
                    media=lambda t, i: ({}, {}), clip=object(), vae=object(), audio_vae=None,
                    negative=[], trigger_words="watercolor_fx",
                )
                self.assertEqual(aud_out.args[5], "Soft distant thunder and rain on roof.")
                self.assertEqual(captured_audio_prompts[-1], "Soft distant thunder and rain on roof.")
                self.assertNotIn("trigger_words", aud_out.args[3].timeline)

    def test_h3c_timeline_layer_bridge_replace_inject_trigger_words(self):
        from h3_continuity import conditioning, latents, nodes as continuity, timeline_node

        with tempfile.TemporaryDirectory() as folder:
            v, a = self._dummy_latent(124)
            seg_a = {"index": 1, "stem": "seg_a", "frames": 124, "context_frames": 0, "video": {"file": "seg_a.mp4", "frames": 124, "fps": 24}, "timeline": {"box": "a"}}
            seg_b = {"index": 2, "stem": "seg_b", "frames": 124, "context_frames": 0, "video": {"file": "seg_b.mp4", "frames": 124, "fps": 24}, "timeline": {"box": "b"}}
            for seg in (seg_a, seg_b):
                with open(os.path.join(folder, seg["video"]["file"]), "wb") as handle:
                    handle.write(b"dummy-mp4")
                save_file({"video": v, "audio": a}, os.path.join(folder, seg["stem"] + ".safetensors"))
            manifest = {"segments": [seg_a, seg_b], "bridges": [], "layers": []}
            by_index = {1: seg_a, 2: seg_b}

            encoded_prompts: list[str] = []

            def fake_encode(plan, *args, **kwargs):
                encoded_prompts.append(plan.prompt)
                return ([["emb", {}]], {"samples": (v.clone(), a.clone())})

            def fake_prepare(sequence, latent, context, carry_audio, positive, negative, **kwargs):
                seg = self._dummy_segment(sequence.name, sequence.folder, sequence.index, 124)
                return latent, positive, negative, seg, {}

            # 1. Layer render
            layer_doc = {
                "version": 1,
                "requires": ["video-layers-1"],
                "boxes": [{
                    "id": "a",
                    "frames": 124,
                    "seed": 1,
                    "prompt": "integrated_multimodal_description:\n[Shot 1] Main view.",
                    "layers": [{
                        "id": "la",
                        "seed": 11,
                        "prompt": "integrated_multimodal_description:\n[Shot 1] Alternate camera angle.",
                    }],
                    "switch": {"fade": 0, "cuts": [{"at": 60, "to": "la"}]},
                }],
            }
            layer_tl = rules.parse(json.dumps(layer_doc))
            layer_state = layers.State(layer_tl.layers["a"][0], 0, "next")
            box_known = dict(width=960, height=544, context_frames=39, carry_audio=True,
                             ref_image_size="match", audio_context_frames=0, trigger_words="watercolor_fx")
            bridge_known = bridges.settings(960, 544, 39, True, trigger_words="watercolor_fx")

            # 2. Insert bridge render
            br_doc = {
                "version": 1,
                "boxes": [
                    {"id": "a", "frames": 124, "seed": 1, "prompt": "p"},
                    {"id": "b", "frames": 124, "seed": 2, "cut": True, "prompt": "q"},
                ],
                "bridges": [{"before": "b", "frames": 29, "seed": 3, "prompt": "Glide down the hallway."}],
            }
            br_tl = rules.parse(json.dumps(br_doc))
            br_state = bridges.State(br_tl.bridges[0], 1, "next")

            # 3. Replacement candidate render
            rep_doc = {
                "version": 1,
                "boxes": [
                    {"id": "a", "frames": 124, "seed": 1, "prompt": "p"},
                    {"id": "b", "frames": 124, "seed": 2, "cut": True, "prompt": "q"},
                ],
                "bridges": [{"before": "b", "mode": "replace", "left": 14, "right": 15, "seed": 6, "prompt": "Turn smoothly."}],
            }
            rep_tl = rules.parse(json.dumps(rep_doc))
            rep_bridge = rep_tl.replacements[0]
            rep_shape = replacement.geometry(rep_tl, rep_bridge, 39)
            rep_state = replacement_candidates.State(rep_bridge, 1, "next", "", rep_shape, "reg", "rec")

            with (
                mock.patch.object(conditioning, "encode", side_effect=fake_encode),
                mock.patch.object(continuity, "prepare_segment", side_effect=fake_prepare),
                mock.patch.object(latents, "build_ending", side_effect=lambda lat, sv, sa, sf, ca, *a, **kw: (lat, sv, sa)),
                mock.patch.object(timeline_node, "_resolve_bridge_edge", return_value=(v, a, False)),
                mock.patch.object(replacement_candidates, "prepare", side_effect=lambda st, lat, pos, neg, seq, *a, **kw: (
                    lat, pos, neg, self._dummy_segment(seq[0], seq[1], seq[2], st.geometry.generated)
                )),
                mock.patch.object(timeline_node, "_status", return_value={}),
            ):
                layer_out = timeline_node.H3C_Timeline.layer(
                    layer_state, layer_tl, "demo", folder, manifest, by_index, lambda i, e: True,
                    box_known, bridge_known, True, lambda t, i: ({}, {}), object(), object(), None, [],
                    trigger_words="watercolor_fx",
                )
                self.assertEqual(layer_out.args[5], "integrated_multimodal_description:\n[Shot 1] watercolor_fx, Alternate camera angle.")
                self.assertEqual(encoded_prompts[-1], layer_out.args[5])
                self.assertEqual(layer_out.args[3].timeline["settings"]["trigger_words"], "watercolor_fx")

                br_out = timeline_node.H3C_Timeline.bridge(
                    br_state, br_tl, "demo", folder, manifest, by_index, lambda i, e: True,
                    bridge_known, True, object(), object(), None, "match", [],
                    trigger_words="watercolor_fx",
                )
                self.assertEqual(br_out.args[5], "watercolor_fx, Glide down the hallway.")
                self.assertEqual(encoded_prompts[-1], br_out.args[5])
                self.assertEqual(br_out.args[3].timeline["settings"]["trigger_words"], "watercolor_fx")

                rep_out = timeline_node.H3C_Timeline.replace(
                    rep_state, rep_tl, "demo", folder, manifest, by_index, lambda i, e: True,
                    bridge_known, object(), object(), None, "match", [],
                    trigger_words="watercolor_fx",
                )
                self.assertIn("\n\nwatercolor_fx, Turn smoothly.", rep_out.args[5])
                self.assertEqual(encoded_prompts[-1], rep_out.args[5])
                self.assertEqual(rep_out.args[3].timeline["settings"]["trigger_words"], "watercolor_fx")

    def test_status_poll_with_unknown_trigger_words_keeps_rendered_clips_done(self):
        from h3_continuity import timeline_node

        doc = {
            "version": 1,
            "boxes": [{"id": "b1", "frames": 124, "seed": 7, "prompt": "[Shot 1] Wide shot."}],
        }
        parsed = rules.parse(json.dumps(doc))
        layout = rules.layout_key(parsed, 0, 39)
        saved_settings = rules.box_settings(True, "t2va", 960, 544, 39, True, 720, trigger_words="watercolor_fx")

        with tempfile.TemporaryDirectory() as folder:
            _touch_segment_files(folder, "seg_1", "seg_1.mp4")
            entry = {
                "index": 1,
                "stem": "seg_1",
                "frames": 124,
                "context_frames": 0,
                "video": {"file": "seg_1.mp4"},
                "timeline": {"box": "b1", "layout": layout, "settings": saved_settings, "memories": []},
            }
            entries = {1: entry}
            manifest = {"segments": [entry], "bridges": [], "layers": []}

            # Browser status poll omits "trigger_words" (wired force_input socket is unknown at poll time)
            known_poll = {"width": 960, "height": 544, "carry_audio": True, "ref_image_size": 720}
            self.assertIsNone(
                timeline_node.box_problem(parsed, 0, entry, folder, entries, known_poll, 39, lambda i, e: True, manifest=manifest)
            )

            # Known empty string (e.g. trigger_words disconnected at execute time) marks it stale
            known_empty = {**known_poll, "trigger_words": ""}
            prob_empty = timeline_node.box_problem(parsed, 0, entry, folder, entries, known_empty, 39, lambda i, e: True, manifest=manifest)
            self.assertIsNotNone(prob_empty)
            self.assertEqual(prob_empty[0], "settings")

            # Known different trigger_words marks it stale
            known_other = {**known_poll, "trigger_words": "oil_paint"}
            prob_other = timeline_node.box_problem(parsed, 0, entry, folder, entries, known_other, 39, lambda i, e: True, manifest=manifest)
            self.assertIsNotNone(prob_other)
            self.assertEqual(prob_other[0], "settings")

            # Known matching trigger_words keeps it done
            known_same = {**known_poll, "trigger_words": "WATERCOLOR_FX"}
            self.assertIsNone(
                timeline_node.box_problem(parsed, 0, entry, folder, entries, known_same, 39, lambda i, e: True, manifest=manifest)
            )

    def test_execute_none_triggers_is_done_invalidation_and_regeneration_receipt(self):
        from h3_continuity import conditioning, latents, nodes as continuity, regeneration, store, timeline_node
        from h3_continuity.timeline_api import service as tl_service

        doc = {
            "version": 1,
            "boxes": [
                {"id": "a", "frames": 124, "seed": 1, "prompt": "[Shot 1] First clip."},
                {"id": "b", "frames": 124, "seed": 2, "cut": False, "prompt": "[Shot 1] Continuing clip."},
            ],
        }
        parsed = rules.parse(json.dumps(doc))
        with tempfile.TemporaryDirectory() as seq_root:
            folder = os.path.join(seq_root, "regen_seq")
            os.makedirs(folder, exist_ok=True)
            v, a = self._dummy_latent(124)
            # Save box 1 with watercolor_fx and box 2 with incompatible resolution to require rebuild consent
            seg_a = {
                "index": 1, "stem": "seg_a", "frames": 124, "context_frames": 0,
                "latent_width": 960, "latent_height": 544,
                "video": {"file": "seg_a.mp4"},
                "timeline": {
                    "box": "a",
                    "layout": rules.layout_key(parsed, 0, 39),
                    "settings": rules.box_settings(True, "t2va", 960, 544, 39, True, "match", trigger_words="watercolor_fx"),
                    "media": {},
                    "memories": [],
                },
            }
            seg_b = {
                "index": 2, "stem": "seg_b", "frames": 124, "context_frames": 39,
                "latent_width": 640, "latent_height": 384,
                "video": {"file": "seg_b.mp4"},
                "timeline": {
                    "box": "b",
                    "layout": rules.layout_key(parsed, 1, 39),
                    "settings": rules.box_settings(False, "t2va", 640, 384, 39, True, "match"),
                    "media": {},
                    "memories": [],
                },
            }
            for seg in (seg_a, seg_b):
                with open(os.path.join(folder, seg["video"]["file"]), "wb") as handle:
                    handle.write(b"dummy-mp4")
                save_file({"video": v, "audio": a}, os.path.join(folder, seg["stem"] + ".safetensors"))
            store.write_manifest(folder, {"segments": [seg_a, seg_b], "bridges": [], "layers": []})

            # 1. Browser-style regeneration.inspect (omits trigger_words) produces receipt that validates
            # inside H3C_Timeline.execute even when trigger_words="watercolor_fx" is wired!
            browser_known = dict(width=960, height=544, context_frames=39, carry_audio=True,
                                 ref_image_size="match", audio_context_frames=0)
            check = regeneration.inspect(folder, parsed, browser_known, "a")
            self.assertTrue(check["needs_rebuild"])
            regen_doc = {**doc, "render_box": 1, "rebuild_continuity": check["receipt"]}

            encoded_prompts: list[str] = []

            def fake_encode(box, *args, **kwargs):
                encoded_prompts.append(box.prompt)
                return ([["emb", {}]], {"samples": (v.clone(), a.clone())})

            def fake_prepare(sequence, latent, context, carry_audio, positive, negative, **kwargs):
                seg = self._dummy_segment(sequence.name, sequence.folder, sequence.index, 124)
                return latent, positive, negative, seg, {}

            with (
                mock.patch.object(continuity, "sequences_root", return_value=seq_root),
                mock.patch.object(tl_service, "authorize_sequence", return_value=None),
                mock.patch.object(conditioning, "encode", side_effect=fake_encode),
                mock.patch.object(continuity, "prepare_segment", side_effect=fake_prepare),
                mock.patch.object(timeline_node, "_status", return_value={}),
            ):
                out = timeline_node.H3C_Timeline.execute(
                    clip=object(), vae=object(), name="regen_seq", width=960, height=544,
                    context_frames="39", carry_audio=True, ref_image_size="match",
                    timeline=json.dumps(regen_doc), trigger_words="watercolor_fx",
                )
                self.assertEqual(out.args[5], "[Shot 1] watercolor_fx, First clip.")
                self.assertEqual(out.args[3].regeneration["receipt"], check["receipt"])

                # 2. execute(..., trigger_words=None) behaves cleanly as empty trigger_words
                single_doc = {"version": 1, "boxes": [{"id": "c1", "frames": 124, "seed": 9, "prompt": "[Shot 1] Calm sea."}]}
                out_none = timeline_node.H3C_Timeline.execute(
                    clip=object(), vae=object(), name="none_seq", width=960, height=544,
                    context_frames="39", carry_audio=True, ref_image_size="match",
                    timeline=json.dumps(single_doc), trigger_words=None,
                )
                self.assertEqual(out_none.args[5], "[Shot 1] Calm sea.")
                self.assertNotIn("trigger_words", out_none.args[3].timeline["settings"])

                # 3. execute() is_done invalidation: a bridge saved with watercolor_fx is re-rendered when trigger_words
                # changes to "" or "oil_paint", and skipped (finish) when trigger_words matches "watercolor_fx"
                br_folder = os.path.join(seq_root, "br_inval_seq")
                os.makedirs(br_folder, exist_ok=True)
                br_doc = {
                    "version": 1,
                    "boxes": [
                        {"id": "a", "frames": 124, "seed": 1, "prompt": "[Shot 1] A."},
                        {"id": "b", "frames": 124, "seed": 2, "cut": True, "prompt": "[Shot 1] B."},
                    ],
                    "bridges": [{"before": "b", "frames": 29, "seed": 3, "prompt": "Pan right."}],
                }
                br_tl = rules.parse(json.dumps(br_doc))
                s1 = {
                    "index": 1, "stem": "s1", "frames": 124, "context_frames": 0, "video": {"file": "s1.mp4"},
                    "timeline": {
                        "box": "a", "layout": rules.layout_key(br_tl, 0, 39),
                        "settings": rules.box_settings(True, "t2va", 960, 544, 39, True, "match", trigger_words="watercolor_fx"),
                        "media": {}, "memories": [],
                    },
                }
                s2 = {
                    "index": 2, "stem": "s2", "frames": 124, "context_frames": 0, "video": {"file": "s2.mp4"},
                    "timeline": {
                        "box": "b", "layout": rules.layout_key(br_tl, 1, 39),
                        "settings": rules.box_settings(True, "t2va", 960, 544, 39, True, "match", trigger_words="watercolor_fx"),
                        "media": {}, "memories": [],
                    },
                }
                for seg in (s1, s2):
                    with open(os.path.join(br_folder, seg["video"]["file"]), "wb") as handle:
                        handle.write(b"dummy-mp4")
                    save_file({"video": v, "audio": a}, os.path.join(br_folder, seg["stem"] + ".safetensors"))
                br_entry = {
                    "box": "b", "stem": "br_b", "frames": 29, "video": {"file": "br_b.mp4"},
                    "timeline": {
                        "bridge": "b", "mode": "insert", "layout": bridges.layout(br_tl, br_tl.bridges[0]),
                        "settings": bridges.settings(960, 544, 39, True, trigger_words="watercolor_fx"),
                        "from": bridges.link(br_folder, s1), "to": bridges.link(br_folder, s2),
                    },
                }
                with open(os.path.join(br_folder, "br_b.mp4"), "wb") as handle:
                    handle.write(b"dummy-mp4")
                save_file({"video": v, "audio": a}, os.path.join(br_folder, "br_b.safetensors"))
                store.write_manifest(br_folder, {"segments": [s1, s2], "bridges": [br_entry], "layers": []})

                with (
                    mock.patch.object(timeline_node, "_resolve_bridge_edge", return_value=(v, a, False)),
                    mock.patch.object(latents, "build_ending", side_effect=lambda lat, sv, sa, sf, ca, *a, **kw: (lat, sv, sa)),
                ):
                    # Same trigger_words -> bridge is current, execute reaches finish (ExecutionBlocker)
                    out_match = timeline_node.H3C_Timeline.execute(
                        clip=object(), vae=object(), name="br_inval_seq", width=960, height=544,
                        context_frames="39", carry_audio=True, ref_image_size="match",
                        timeline=json.dumps(br_doc), trigger_words="watercolor_fx",
                    )
                    self.assertIn("Nothing to generate", out_match.args[6])

                    # Changed trigger_words -> bridge is invalidated and re-rendered with new trigger_words
                    out_diff = timeline_node.H3C_Timeline.execute(
                        clip=object(), vae=object(), name="br_inval_seq", width=960, height=544,
                        context_frames="39", carry_audio=True, ref_image_size="match",
                        timeline=json.dumps(br_doc), trigger_words="oil_paint",
                    )
                    self.assertEqual(out_diff.args[5], "oil_paint, Pan right.")

                    # Empty trigger_words -> bridge saved with watercolor_fx is invalidated and re-rendered without triggers
                    out_cleared = timeline_node.H3C_Timeline.execute(
                        clip=object(), vae=object(), name="br_inval_seq", width=960, height=544,
                        context_frames="39", carry_audio=True, ref_image_size="match",
                        timeline=json.dumps(br_doc), trigger_words="",
                    )
                    self.assertEqual(out_cleared.args[5], "Pan right.")

    def test_flf2va_edit_bridges_and_status_takes_batch_plan_forward_unknown_triggers(self):
        from h3_continuity import batch_plan, conditioning, latents, store, takes, timeline_node

        with tempfile.TemporaryDirectory() as folder:
            v, a = self._dummy_latent(124)
            seg_a = {"index": 1, "stem": "seg_a", "frames": 124, "context_frames": 0, "video": {"file": "seg_a.mp4", "frames": 124, "fps": 24}, "timeline": {"box": "a"}}
            seg_b = {"index": 2, "stem": "seg_b", "frames": 124, "context_frames": 0, "video": {"file": "seg_b.mp4", "frames": 124, "fps": 24}, "timeline": {"box": "b"}}
            for seg in (seg_a, seg_b):
                with open(os.path.join(folder, seg["video"]["file"]), "wb") as handle:
                    handle.write(b"dummy-mp4")
                save_file({"video": v, "audio": a}, os.path.join(folder, seg["stem"] + ".safetensors"))
            by_index = {1: seg_a, 2: seg_b}
            manifest = {"segments": [seg_a, seg_b], "bridges": [], "layers": []}
            bridge_known = bridges.settings(960, 544, 39, True, trigger_words="watercolor_fx")

            encoded_prompts: list[str] = []

            def fake_encode(plan, *args, **kwargs):
                encoded_prompts.append(plan.prompt)
                return ([["emb", {}]], {"samples": (v.clone(), a.clone())})

            # 1. H3C_Timeline.bridge in flf2va and edit modes
            flf_doc = {
                "version": 1,
                "boxes": [
                    {"id": "a", "frames": 124, "seed": 1, "prompt": "p"},
                    {"id": "b", "frames": 124, "seed": 2, "cut": True, "prompt": "q"},
                ],
                "bridges": [{"before": "b", "mode": "flf2va", "frames": 20, "seed": 4, "prompt": "Slow dolly forward."}],
            }
            flf_tl = rules.parse(json.dumps(flf_doc))
            flf_state = bridges.State(flf_tl.bridges[0], 1, "next")

            edit_doc = json.loads(json.dumps(flf_doc))
            edit_doc["bridges"] = [{"before": "b", "mode": "edit", "left": 14, "right": 15, "seed": 5, "prompt": "Glide left."}]
            edit_tl = rules.parse(json.dumps(edit_doc))
            edit_state = bridges.State(edit_tl.bridges[0], 1, "next")

            dummy_rgb = torch.zeros((5, 544, 960, 3), dtype=torch.float32)
            with (
                mock.patch.object(conditioning, "encode", side_effect=fake_encode),
                mock.patch.object(latents, "split_h3_latent", side_effect=lambda lat, *a, **kw: lat["samples"]),
                mock.patch.object(latents, "build_continuation", side_effect=lambda lat, pv, pa, pf, ca, **kw: (lat, pv, pa, 0)),
                mock.patch.object(latents, "build_ending", side_effect=lambda lat, sv, sa, sf, ca, **kw: (lat, sv, sa)),
                mock.patch.object(timeline_node, "_extract_visible_frame_srgb", return_value=dummy_rgb[:1]),
                mock.patch.object(timeline_node, "_extract_edit_carry_clip", return_value=(dummy_rgb, v[:, :, :2])),
                mock.patch.object(timeline_node, "_resolve_edit_audio_pin", return_value=(None, None)),
                mock.patch.object(timeline_node, "_status", return_value={}),
            ):
                flf_out = timeline_node.H3C_Timeline.bridge(
                    flf_state, flf_tl, "demo", folder, manifest, by_index, lambda i, e: True,
                    bridge_known, True, object(), object(), None, "match", [], trigger_words="watercolor_fx",
                )
                self.assertIn("\n\nwatercolor_fx, Slow dolly forward.", flf_out.args[5])
                self.assertEqual(encoded_prompts[-1], flf_out.args[5])
                self.assertEqual(flf_out.args[3].timeline["settings"]["trigger_words"], "watercolor_fx")

                edit_out = timeline_node.H3C_Timeline.bridge(
                    edit_state, edit_tl, "demo", folder, manifest, by_index, lambda i, e: True,
                    bridge_known, True, object(), object(), None, "match", [], trigger_words="watercolor_fx",
                )
                self.assertIn("\n\nwatercolor_fx, Generate one continuous", edit_out.args[5])
                self.assertEqual(encoded_prompts[-1], edit_out.args[5])
                self.assertEqual(edit_out.args[3].timeline["settings"]["trigger_words"], "watercolor_fx")

            # 2. _request_status_prepared, takes._Sequence, and batch_plan keep trigger_words clips/bridges current
            # when browser poll `known` omits "trigger_words"
            seg_a["timeline"] = {
                "box": "a", "layout": rules.layout_key(flf_tl, 0, 39),
                "settings": rules.box_settings(True, "t2va", 960, 544, 39, True, "match", trigger_words="watercolor_fx"),
                "memories": [],
            }
            seg_b["timeline"] = {
                "box": "b", "layout": rules.layout_key(flf_tl, 1, 39),
                "settings": rules.box_settings(True, "t2va", 960, 544, 39, True, "match", trigger_words="watercolor_fx"),
                "memories": [],
            }
            br_entry = {
                "box": "b", "stem": "br_b", "frames": 20, "video": {"file": "br_b.mp4", "frames": 20, "fps": 24},
                "timeline": {
                    "bridge": "b", "mode": "flf2va", "layout": bridges.layout(flf_tl, flf_tl.bridges[0]),
                    "settings": bridges.settings(960, 544, 39, True, trigger_words="watercolor_fx"),
                    "from": bridges.link(folder, seg_a), "to": bridges.link(folder, seg_b),
                    "before_edge_digest": bridges.edge_digest(folder, flf_tl, 0, seg_a, "before", manifest, window=1),
                    "after_edge_digest": bridges.edge_digest(folder, flf_tl, 1, seg_b, "after", manifest, window=1),
                },
            }
            with open(os.path.join(folder, "br_b.mp4"), "wb") as handle:
                handle.write(b"dummy-mp4")
            save_file({"video": v, "audio": a}, os.path.join(folder, "br_b.safetensors"))
            store.write_manifest(folder, {"segments": [seg_a, seg_b], "bridges": [br_entry], "layers": []})

            poll_known = {"width": 960, "height": 544, "carry_audio": True, "ref_image_size": "match", "audio_context_frames": 0}
            seq_obj = takes._Sequence({}, parsed=flf_tl, folder=folder, known=poll_known, context=39)
            self.assertIn("trigger_words", seq_obj.bridge_known)
            self.assertIsNone(seq_obj.bridge_known["trigger_words"])

            status = timeline_node._request_status_prepared(
                "demo", flf_tl, folder, poll_known, 39, materialize=False, materialize_video=False,
            )
            self.assertEqual([b["status"] for b in status["boxes"]], ["done", "done"])
            self.assertEqual([b["status"] for b in status["bridges"]], ["done"])

            bp = batch_plan.inspect(folder, flf_tl, {**poll_known, "context_frames": 39})
            self.assertEqual(bp["outdated_items"], [])
            self.assertEqual([b["status"] for b in bp["bridges_meta"]], ["done"])
            # _status exposes last-rendered trigger_words on box items for read-only Studio visibility
            self.assertEqual(status["boxes"][0].get("trigger_words"), "watercolor_fx")

    def test_stale_take_reasons_name_trigger_words_for_boxes_layers_and_insert_bridges(self):
        from h3_continuity import timeline_node

        saved = rules.box_settings(True, "t2va", 960, 544, 39, True, "match", trigger_words="watercolor_fx")
        wanted_tw = rules.box_settings(True, "t2va", 960, 544, 39, True, "match", trigger_words="oil_paint")
        wanted_both = rules.box_settings(True, "t2va", 1024, 544, 39, True, "match", trigger_words="oil_paint")
        self.assertTrue(rules.trigger_words_mismatch_only(saved, wanted_tw))
        self.assertFalse(rules.trigger_words_mismatch_only(saved, saved))
        self.assertFalse(rules.trigger_words_mismatch_only(saved, wanted_both))

        with tempfile.TemporaryDirectory() as folder:
            _touch_segment_files(folder, "seg_a", "seg_a.mp4")
            _touch_segment_files(folder, "seg_b", "seg_b.mp4")
            _touch_segment_files(folder, "layer_la", "layer_la.mp4")
            _touch_segment_files(folder, "br_b", "br_b.mp4")

            doc = {
                "version": 1,
                "requires": ["video-layers-1"],
                "boxes": [
                    {
                        "id": "a", "frames": 124, "seed": 1, "prompt": "p",
                        "layers": [{"id": "la", "seed": 11, "prompt": "q"}],
                        "switch": {"fade": 0, "cuts": [{"at": 60, "to": "la"}]},
                    },
                    {"id": "b", "frames": 124, "seed": 2, "cut": True, "prompt": "r"},
                ],
                "bridges": [
                    {"before": "b", "frames": 29, "seed": 3, "prompt": "Smooth pan."},
                ],
            }
            tl = rules.parse(json.dumps(doc))
            box_entry = {
                "index": 1, "stem": "seg_a", "frames": 124,
                "video": {"file": "seg_a.mp4", "frames": 124, "fps": 24},
                "timeline": {
                    "box": "a",
                    "layout": rules.layout_key(tl, 0, 39),
                    "settings": saved,
                    "memories": [],
                },
            }
            entries = {1: box_entry}
            manifest = {"segments": [box_entry], "layers": [], "bridges": []}

            # Box: trigger-words-only mismatch names trigger words; width mismatch keeps generic message
            known_tw = {
                "width": 960, "height": 544, "carry_audio": True,
                "ref_image_size": "match", "audio_context_frames": 0, "trigger_words": "oil_paint",
            }
            kind, msg = timeline_node.box_problem(
                tl, 0, box_entry, folder, entries, known_tw, 39, lambda i, e: True, manifest=manifest,
            )
            self.assertEqual(kind, "settings")
            self.assertEqual(msg, "The node's trigger words changed since it was rendered.")

            known_width = {**known_tw, "width": 1024}
            _, width_msg = timeline_node.box_problem(
                tl, 0, box_entry, folder, entries, known_width, 39, lambda i, e: True, manifest=manifest,
            )
            self.assertIn("width, height", width_msg)

            # Layer: trigger-words-only mismatch names trigger words; width mismatch keeps generic message
            layer_spec = tl.layers["a"][0]
            layer_layout = rules._digest({"layer": rules.layout_key(layers.view(tl, 0, layer_spec), 0, 39)})
            layer_entry = {
                "stem": "layer_la",
                "video": {"file": "layer_la.mp4"},
                "timeline": {
                    "layer": "la",
                    "layout": layer_layout,
                    "settings": layers.settings(tl, 0, layer_spec, {**known_tw, "trigger_words": "watercolor_fx"}, 39),
                },
            }
            self.assertEqual(
                layers.reason(folder, tl, 0, layer_spec, layer_entry, known_tw, 39),
                "The node's trigger words changed since it was rendered.",
            )
            self.assertIn(
                "width, height",
                layers.reason(folder, tl, 0, layer_spec, layer_entry, known_width, 39),
            )

            # Insert bridge: trigger-words-only mismatch names trigger words; width mismatch keeps generic message
            br = tl.bridges[0]
            before_entry = {"index": 1, "stem": "seg_a", "frames": 124, "video": {"file": "seg_a.mp4"}, "timeline": {"box": "a"}}
            after_entry = {"index": 2, "stem": "seg_b", "frames": 124, "video": {"file": "seg_b.mp4"}, "timeline": {"box": "b"}}
            br_entry = {
                "box": "b", "stem": "br_b", "video": {"file": "br_b.mp4"},
                "timeline": {
                    "bridge": "b", "mode": "insert", "layout": bridges.layout(tl, br),
                    "settings": bridges.settings(960, 544, 39, True, trigger_words="watercolor_fx"),
                    "from": bridges.link(folder, before_entry),
                    "to": bridges.link(folder, after_entry),
                },
            }
            wanted_br_tw = bridges.key(tl, br, bridges.settings(960, 544, 39, True, trigger_words="oil_paint"))
            self.assertEqual(
                bridges.reason(folder, br_entry, wanted_br_tw, before_entry, after_entry),
                "the node's trigger words changed",
            )
            wanted_br_width = bridges.key(tl, br, bridges.settings(1024, 544, 39, True, trigger_words="oil_paint"))
            self.assertEqual(
                bridges.reason(folder, br_entry, wanted_br_width, before_entry, after_entry),
                "the node's width, height, context or audio changed",
            )


if __name__ == "__main__":
    unittest.main()
