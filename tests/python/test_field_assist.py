"""Unit tests for h3_continuity.field_assist and POST /h3c/prompt/field-assist."""

import asyncio
import json
import sys
import unittest
from unittest import mock

from tests.continuity_support import enable_comfy_cpu

enable_comfy_cpu()

from h3_continuity import (  # noqa: E402
    camera_catalog,
    field_assist,
    llm,
    prompt_fields,
    routes,
    story_backend,
    story_keys,
    story_writer,
)


class _FakeRequest:
    def __init__(self, body=None):
        self._body = body

    async def json(self):
        if self._body is None:
            raise ValueError("no json")
        return self._body


def _base_payload(**overrides):
    payload = {
        "field_key": "lighting",
        "mode": "generate",
        "current_value": "",
        "feedback": "warmer sunset rim light",
        "attempt": 2,
        "shot_number": 2,
        "item_index": None,
        "item_label": "",
        "context": {
            "prompt": (
                "integrated_multimodal_description:\n"
                "[Shot 1] Wide view of an empty workshop.\n"
                "[Shot 2] <Subject 1> pauses by the tall window."
            ),
            "shared_prompt": "35mm natural drama",
            "clip_duration": 5.0,
            "carry_frames": 0,
            "shot_timing": {
                "number": 2,
                "seconds": 2.25,
                "duration": 2.75,
                "cut": True,
            },
            "cast": [
                {
                    "label": "<Subject 1>",
                    "name": "Elena",
                    "kind": "character",
                    "description": "Woman in a worn olive jacket.",
                    "look": "Jacket rain-soaked, hair damp.",
                }
            ],
        },
        "snapshot": None,
        "timeline_id": "12",
    }
    payload.update(overrides)
    return payload


class FieldAssistCatalogAndPromptsTest(unittest.TestCase):
    def test_catalog_covers_all_48_canonical_fields(self):
        expected_keys = (
            {f["key"] for f in prompt_fields.SHOT_FIELDS if f["key"] != "dialogue"}
            | {
                "dialogue_words",
                "dialogue_delivery",
                "shot_description",
                "subject_description",
                "summary",
                "retention_details",
                "overall_soundscape",
                "non_diegetic_music",
                "cast_description",
                "cast_voice",
                "cast_style",
                "cast_look",
            }
        )
        self.assertEqual(len(field_assist.FIELD_INSTRUCTIONS), 48)
        self.assertEqual(set(field_assist.FIELD_INSTRUCTIONS), expected_keys)

        for key, entry in field_assist.FIELD_INSTRUCTIONS.items():
            self.assertIsInstance(entry.get("label"), str, key)
            self.assertTrue(entry["label"].strip(), key)
            self.assertIsInstance(entry.get("guidance"), str, key)
            self.assertTrue(entry["guidance"].strip(), key)
            self.assertIn("prefix", entry, key)

        expected_suggestions = {
            "style": (
                "Live-action",
                "Modern digital",
                "2D animation",
                "3D CG",
                "Claymation",
                "Watercolor",
                "Vintage film (stylized FX)",
            ),
            "composition": camera_catalog.framing_composition_suggestions(),
            "shot_size": camera_catalog.framing_shot_size_suggestions(),
            "camera_movement": camera_catalog.camera_movement_suggestions(),
            "camera_speed": ("Slow", "Normal", "Fast"),
            "camera_amplitude": ("Small", "Normal", "Large"),
            "effect": ("Sparks", "Smoke", "Dust", "Debris", "Water", "Energy", "Explosion", "Lightning"),
            "lighting": (
                "Natural daylight",
                "Warm tungsten",
                "Cool overcast",
                "Side light",
                "Backlight",
                "Soft even key",
            ),
            "dialogue_delivery": ("Quietly", "Whispering", "Shouting", "Breathless", "Measured"),
        }
        actual_suggestions = {
            k: v["suggestions"]
            for k, v in field_assist.FIELD_INSTRUCTIONS.items()
            if v.get("suggestions")
        }
        self.assertEqual(set(actual_suggestions), set(expected_suggestions))
        for key, expected_tuple in expected_suggestions.items():
            self.assertIsInstance(actual_suggestions[key], tuple, key)
            self.assertEqual(actual_suggestions[key], expected_tuple, key)
        for key in ("composition", "shot_size", "camera_movement"):
            self.assertEqual(field_assist.FIELD_INSTRUCTIONS[key]["scale"], "token", key)

    def test_build_prompts_generate_enhance_and_context(self):
        ctx = {
            "prompt": "[Shot 1] Wide hallway.\n[Shot 2] <Subject 1> pauses at the door.",
            "shared_prompt": "35mm drama",
            "clip_duration": 5.0,
            "carry_frames": 24,
            "shot_timing": {"number": 2, "seconds": 2.25, "duration": 2.75, "cut": True},
            "cast": [
                {
                    "label": "<Subject 1>",
                    "name": "Elena",
                    "kind": "character",
                    "description": "Olive jacket",
                    "look": "Rain-soaked",
                }
            ],
        }
        sys_gen, user_gen = field_assist.build_prompts(
            "lighting",
            "generate",
            feedback="sunset rim",
            shot_number=2,
            context=ctx,
        )
        self.assertIn("Natural daylight", sys_gen)
        self.assertIn("Warm tungsten", sys_gen)
        self.assertIn("<<< TARGET: Shot 2 — Lighting >>>", user_gen)
        self.assertIn("35mm drama", user_gen)
        self.assertIn("Rain-soaked", user_gen)
        self.assertIn("Elena", user_gen)
        self.assertIn("5.0", user_gen)
        self.assertIn("24", user_gen)
        self.assertIn("2.25", user_gen)
        self.assertIn("2.75", user_gen)
        self.assertIn("sunset rim", user_gen)
        self.assertNotIn("Current Field Value", user_gen)

        _sys_enh, user_enh = field_assist.build_prompts(
            "lighting",
            "enhance",
            current_value="Soft light",
            feedback="more dramatic",
            shot_number=2,
            context=ctx,
        )
        self.assertIn("Current Field Value", user_enh)
        self.assertIn("Soft light", user_enh)
        self.assertIn("Enhance", user_enh)

        sys_eff, user_eff = field_assist.build_prompts(
            "effect_motion",
            "generate",
            shot_number=1,
            item_index=2,
            context={"prompt": "[Shot 1] Sparks fly."},
        )
        self.assertIn("Effect 2 motion", user_eff)
        self.assertIn("Effect 2", sys_eff + "\n" + user_eff)

        _sys_act, user_act = field_assist.build_prompts(
            "action",
            "generate",
            shot_number=1,
            item_index=2,
            context={"prompt": "[Shot 1] Action 1: She steps forward."},
        )
        self.assertIn("Action 2", user_act)

        _sys_dlg, user_dlg = field_assist.build_prompts(
            "dialogue_words",
            "generate",
            shot_number=2,
            context={
                "prompt": "[Shot 2] Elena turns.",
                "dialogue_meta": {
                    "speakers": ["S1"],
                    "identity": "<Subject 1>",
                    "language": "English",
                    "voiceover": False,
                    "singing": False,
                },
            },
        )
        self.assertIn("S1", user_dlg)
        self.assertIn("<Subject 1>", user_dlg)
        self.assertIn("English", user_dlg)

    def test_clean_field_output_edge_cases(self):
        self.assertEqual(
            field_assist.clean_field_output("<think>reasoning</think>Warm rim light", "lighting"),
            "Warm rim light",
        )
        self.assertEqual(
            field_assist.clean_field_output("reasoning</think>Warm rim light", "lighting"),
            "Warm rim light",
        )
        self.assertEqual(
            field_assist.clean_field_output("```text\nSlow push in\n```", "camera_movement"),
            "Slow push in",
        )
        self.assertEqual(
            field_assist.clean_field_output('"Warm rim light"', "lighting"),
            "Warm rim light",
        )
        self.assertEqual(
            field_assist.clean_field_output("“Warm rim light”", "lighting"),
            "Warm rim light",
        )
        self.assertEqual(
            field_assist.clean_field_output("'Warm rim light'", "lighting"),
            "Warm rim light",
        )
        # Preserve internal quotes
        self.assertEqual(
            field_assist.clean_field_output('She says "stay here" and turns', "shot_description"),
            'She says "stay here" and turns',
        )
        self.assertEqual(
            field_assist.clean_field_output('"Wait," he whispers, "not yet."', "dialogue_words"),
            '"Wait," he whispers, "not yet."',
        )
        # Echoed prefixes
        self.assertEqual(
            field_assist.clean_field_output("Lighting: Warm sun", "lighting"),
            "Warm sun",
        )
        self.assertEqual(
            field_assist.clean_field_output("lighting: Warm sun", "lighting"),
            "Warm sun",
        )
        self.assertEqual(
            field_assist.clean_field_output("Effect 2 motion: Drifts upward", "effect_motion", item_index=2),
            "Drifts upward",
        )
        self.assertEqual(
            field_assist.clean_field_output("Action 1: Steps back", "action", item_index=1),
            "Steps back",
        )
        self.assertEqual(
            field_assist.clean_field_output("Shot 2 description: She turns", "shot_description"),
            "She turns",
        )
        self.assertEqual(
            field_assist.clean_field_output(
                "<Subject 1> is Woman in olive coat",
                "subject_description",
                item_label="<Subject 1>",
            ),
            "Woman in olive coat",
        )
        self.assertEqual(
            field_assist.clean_field_output("Summary: A quiet pause.", "summary"),
            "A quiet pause.",
        )
        # dialogue_words <d> and [Lang] cleanup + literal </d> rejection
        self.assertEqual(
            field_assist.clean_field_output("<d>[English] Hold still.</d>", "dialogue_words"),
            "Hold still.",
        )
        with self.assertRaises(field_assist.FieldAssistError):
            field_assist.clean_field_output("Hold </d> still", "dialogue_words")

        # Single-line normalization for suggestion-backed fields
        self.assertEqual(
            field_assist.clean_field_output("Warm\ntungsten\r\nkey", "lighting"),
            "Warm tungsten key",
        )
        self.assertEqual(
            field_assist.clean_field_output("Push\nIn", "camera_movement"),
            "Push In",
        )

        # Empty output rejection
        with self.assertRaises(field_assist.FieldAssistError) as ctx:
            field_assist.clean_field_output("<think>only thought</think>", "lighting")
        self.assertEqual(str(ctx.exception), "The AI returned an empty suggestion. Try again.")

    def test_catalog_scales_cover_all_48_fields(self):
        self.assertEqual(field_assist.WRITING_STYLES, ("short", "detailed", "elaborate"))
        self.assertEqual(field_assist.DEFAULT_WRITING_STYLE, "short")
        self.assertEqual(field_assist.FIELD_SCALES, ("token", "cue", "narrative"))

        by_scale = {s: set() for s in field_assist.FIELD_SCALES}
        for key, entry in field_assist.FIELD_INSTRUCTIONS.items():
            scale = entry.get("scale")
            self.assertIn(scale, by_scale, key)
            by_scale[scale].add(key)

        expected_tokens = {
            "style", "composition", "camera_movement", "camera_speed",
            "camera_amplitude", "shot_size", "effect", "lighting", "dialogue_delivery",
        }
        expected_narratives = {
            "shot_description", "subject_description", "summary",
            "cast_description", "cast_look",
        }
        self.assertEqual(by_scale["token"], expected_tokens)
        self.assertEqual(by_scale["narrative"], expected_narratives)
        self.assertEqual(len(by_scale["cue"]), 34)
        self.assertEqual(sum(len(v) for v in by_scale.values()), 48)

    def test_cast_field_assist_prompts_context_and_prefix_stripping(self):
        ctx = {
            "story": {
                "title": "Flooded Cavern",
                "premise": "A cavern diver encounters a bioluminescent stalker.",
                "format": "35mm sci-fi thriller",
                "rules": "Keep lighting grounded in headlamp beams.",
                "style": "Wet realistic limestone cinematography",
            },
            "entity": {
                "name": "Hanna",
                "kind": "character",
                "description": "Diver in scuffed yellow neoprene.",
                "voice": "Low, calm alto.",
                "look_from": "b2",
            },
        }
        for key, raw_reply, expected in (
            ("cast_description", "Visual description: Diver in torn yellow neoprene with brass headlamp.", "Diver in torn yellow neoprene with brass headlamp."),
            ("cast_voice", "Voice: Steady, quiet alto with slight rasp.", "Steady, quiet alto with slight rasp."),
            ("cast_style", "Visual style: Clean full-frame wet tungsten realism.", "Clean full-frame wet tungsten realism."),
            ("cast_look", "Look: Headlamp cracked, neoprene mud-streaked at the knees.", "Headlamp cracked, neoprene mud-streaked at the knees."),
        ):
            sys_p, user_p = field_assist.build_prompts(key, "generate", context=ctx)
            self.assertIn("## Story Context", user_p, key)
            self.assertIn("Flooded Cavern", user_p, key)
            self.assertIn("## Target Cast Entity", user_p, key)
            self.assertIn("Name: Hanna", user_p, key)
            self.assertTrue(sys_p.strip(), key)
            self.assertEqual(field_assist.clean_field_output(raw_reply, key), expected)

        # Fallback visual style (top-level `style` and `bible.style.look`) + `clip_beat` context resilience
        _, user_top_style = field_assist.build_prompts(
            "cast_look",
            "generate",
            context={
                "style": "Top-level overcast realism",
                "clip_beat": "Hanna crawls out of the mud trench.",
                "entity": {"name": "Hanna", "kind": "character", "look": "Mud-caked knees."},
            },
        )
        self.assertIn("- Visual style: Top-level overcast realism", user_top_style)
        self.assertIn("## Target Clip Beat\nHanna crawls out of the mud trench.", user_top_style)
        self.assertIn("- Current look: Mud-caked knees.", user_top_style)

        _, user_bible_style = field_assist.build_prompts(
            "cast_description",
            "generate",
            context={
                "bible": {"style": {"look": "Bible fallback tungsten noir"}},
                "entity": {"name": "Hanna", "kind": "character"},
            },
        )
        self.assertIn("- Visual style: Bible fallback tungsten noir", user_bible_style)

    def test_build_prompts_writing_styles_and_field_scale_boundaries(self):
        # Short uses compact H3 rules (not the full 400-word H3_WRITING_RULES) and proportional bounds per tier
        sys_short_tok, _ = field_assist.build_prompts(
            "camera_movement", "generate", style="short", shot_number=1, context={"prompt": "[Shot 1] Hall."}
        )
        sys_short_cue, _ = field_assist.build_prompts(
            "overall_soundscape", "generate", style="short", context={"prompt": "[Shot 1] Hall."}
        )
        sys_short_nar, _ = field_assist.build_prompts(
            "shot_description", "generate", style="short", shot_number=1, context={"prompt": "[Shot 1] Hall."}
        )
        for sys_p in (sys_short_tok, sys_short_cue, sys_short_nar):
            self.assertNotIn("Intended effects have a trigger, source, form, motion/decay", sys_p)
            self.assertIn("Short", sys_p)
        self.assertIn("1–3 words", sys_short_tok)
        self.assertIn("8–20 words", sys_short_cue)
        self.assertIn("20–45 words", sys_short_nar)
        self.assertNotIn("20–45 words", sys_short_tok)

        # Detailed uses full H3_WRITING_RULES + faithful framing
        sys_det_nar, user_det_nar = field_assist.build_prompts(
            "shot_description", "enhance", style="detailed", current_value="Elena waits.",
            shot_number=1, context={"prompt": "[Shot 1] Elena waits."}
        )
        self.assertIn("Intended effects have a trigger, source, form, motion/decay", sys_det_nar)
        self.assertIn("45–90 words", sys_det_nar)
        self.assertIn("faithful", (sys_det_nar + user_det_nar).lower())
        self.assertIn("Enhance", user_det_nar)

        # Elaborate allows creative expansion + contradiction repair; token fields stay single-line & compact
        sys_elab_tok, user_elab_tok = field_assist.build_prompts(
            "camera_movement", "enhance", style="elaborate", current_value="Zoom In",
            shot_number=1, context={"prompt": "[Shot 1] Elena stands still."}
        )
        self.assertIn("12–18 words", sys_elab_tok)
        self.assertIn("single-line", sys_elab_tok.lower())
        self.assertNotIn("70–130 words", sys_elab_tok)
        self.assertIn("Enhance", user_elab_tok)

        sys_elab_nar, user_elab_nar = field_assist.build_prompts(
            "shot_description", "enhance", style="elaborate", current_value="She sits still while sprinting.",
            shot_number=1, context={"prompt": "[Shot 1] She sits still while sprinting."}
        )
        self.assertIn("70–130 words", sys_elab_nar)
        self.assertIn("contradict", (sys_elab_nar + user_elab_nar).lower())

        # dialogue_words always includes playable duration guard across styles
        for st in field_assist.WRITING_STYLES:
            sys_dlg, _ = field_assist.build_prompts(
                "dialogue_words", "generate", style=st, shot_number=1,
                context={"prompt": "[Shot 1] Mara turns.", "shot_timing": {"number": 1, "duration": 2.5}},
            )
            self.assertIn("playable duration", sys_dlg.lower(), st)

        # Unknown style raises ValueError
        with self.assertRaises(ValueError):
            field_assist.build_prompts("lighting", "generate", style="dense")

    def test_detailed_and_elaborate_have_no_competing_short_length_instructions(self):
        # summary must not hardcode 1-2 sentences when Detailed/Elaborate requests more
        for st in ("detailed", "elaborate"):
            sys_sum, _ = field_assist.build_prompts("summary", "generate", style=st, context={"prompt": "[Shot 1] Hall."})
            self.assertNotIn("1–2 concise self-contained sentences", sys_sum, st)

        # dialogue_delivery must not hardcode (1-4 words) when Detailed/Elaborate requests longer phrases
        for st in ("detailed", "elaborate"):
            sys_del, _ = field_assist.build_prompts(
                "dialogue_delivery", "generate", style=st, shot_number=1, context={"prompt": "[Shot 1] Hall."}
            )
            self.assertNotIn("1–4 words", sys_del, st)

        # Canonical H3 options says "prefer one verbatim" only in short, not detailed/elaborate
        sys_short_cam, _ = field_assist.build_prompts(
            "camera_movement", "generate", style="short", shot_number=1, context={"prompt": "[Shot 1] Hall."}
        )
        self.assertIn("prefer one verbatim", sys_short_cam)
        for st in ("detailed", "elaborate"):
            sys_cam, _ = field_assist.build_prompts(
                "camera_movement", "generate", style=st, shot_number=1, context={"prompt": "[Shot 1] Hall."}
            )
            self.assertNotIn("prefer one verbatim", sys_cam, st)
            self.assertIn("never prose sentences", sys_cam.lower(), st)

        # dialogue_words explicitly states playable duration overrides/caps the writing style length target
        for st in field_assist.WRITING_STYLES:
            sys_dlg, _ = field_assist.build_prompts(
                "dialogue_words", "generate", style=st, shot_number=1,
                context={"prompt": "[Shot 1] Mara turns.", "shot_timing": {"number": 1, "duration": 2.5}},
            )
            self.assertIn("overrides", sys_dlg.lower(), st)


class FieldAssistRouteTest(unittest.TestCase):
    def test_route_registered(self):
        self.assertEqual(routes.FIELD_ASSIST_ROUTE, "/h3c/prompt/field-assist")
        registered_posts = {}

        class _FakeRoutes:
            def post(self, path):
                def _dec(fn):
                    registered_posts[path] = fn
                    return fn
                return _dec

            def get(self, path):
                return lambda fn: fn

            def put(self, path):
                return lambda fn: fn

            def delete(self, path):
                return lambda fn: fn

            def put(self, path):
                return lambda fn: fn

        fake_instance = mock.MagicMock()
        fake_instance.routes = _FakeRoutes()
        fake_server_mod = mock.MagicMock()
        fake_server_mod.PromptServer.instance = fake_instance
        with mock.patch.dict("sys.modules", {"server": fake_server_mod}):
            with mock.patch("h3_continuity.scene_map.register"), \
                 mock.patch("h3_continuity.timeline_api.routes.runtime"), \
                 mock.patch("h3_continuity.timeline_api.routes.register"), \
                 mock.patch("h3_continuity.agent_api.routes.register"):
                self.assertTrue(routes.register())
        self.assertIn(routes.FIELD_ASSIST_ROUTE, registered_posts)
        self.assertIs(registered_posts[routes.FIELD_ASSIST_ROUTE], routes.prompt_field_assist)

    def test_route_success_comfy_node_and_http(self):
        for backend_name in ("comfy_node", "http"):
            seen = []

            async def fake_gen(system, user, images=(), **kwargs):
                seen.append({"system": system, "user": user, "images": images, "kwargs": kwargs})
                return "<think>x</think>Lighting: Warm golden rim light"

            payload = _base_payload(attempt=3)
            with mock.patch.object(story_writer.WRITER_JOBS, "busy", return_value=None), \
                 mock.patch.object(story_writer, "_resolve_snapshot_from_body", return_value=None), \
                 mock.patch.object(story_backend, "load_ai_settings", return_value={"base_url": "https://api.example/v1", "model": "gpt"}), \
                 mock.patch.object(story_backend, "resolve_backend", return_value=backend_name), \
                 mock.patch.object(story_backend, "generate_text", side_effect=fake_gen):
                resp = asyncio.run(routes.prompt_field_assist(_FakeRequest(payload)))

            self.assertEqual(resp.status, 200)
            body = json.loads(resp.text)
            self.assertEqual(body, {"ok": True, "text": "Warm golden rim light", "backend": backend_name})
            self.assertEqual(len(seen), 1)
            call = seen[0]
            self.assertEqual(call["images"], ())
            self.assertIsNone(call["kwargs"]["response_format"])
            self.assertEqual(call["kwargs"]["min_max_length"], 1024)
            self.assertEqual(call["kwargs"]["seed_offset"], 3)
            self.assertFalse(call["kwargs"]["require_vision"])
            self.assertIsNone(call["kwargs"]["chunk_media"])
            self.assertIsNone(call["kwargs"]["job"])

    def test_route_validation_400_and_unconfigured_backend(self):
        async def run_cases():
            # Non-JSON
            r = await routes.prompt_field_assist(_FakeRequest(None))
            self.assertEqual(r.status, 400)
            self.assertFalse(json.loads(r.text)["ok"])

            # Unknown field_key
            r = await routes.prompt_field_assist(_FakeRequest(_base_payload(field_key="foo")))
            self.assertEqual(r.status, 400)
            self.assertEqual(json.loads(r.text), {"ok": False, "error": "Unknown prompt field 'foo'."})

            # Invalid mode
            r = await routes.prompt_field_assist(_FakeRequest(_base_payload(mode="rewrite")))
            self.assertEqual(r.status, 400)

            # Enhance with blank current_value
            r = await routes.prompt_field_assist(_FakeRequest(_base_payload(mode="enhance", current_value="   ")))
            self.assertEqual(r.status, 400)

            # Invalid attempt (bool / negative)
            for bad_attempt in (True, -1, "2"):
                r = await routes.prompt_field_assist(_FakeRequest(_base_payload(attempt=bad_attempt)))
                self.assertEqual(r.status, 400, f"attempt={bad_attempt!r}")

            # Missing or non-dict context
            for bad_ctx in (None, "raw string", []):
                r = await routes.prompt_field_assist(_FakeRequest(_base_payload(context=bad_ctx)))
                self.assertEqual(r.status, 400, f"context={bad_ctx!r}")

        asyncio.run(run_cases())

    def test_route_unconfigured_backend_returns_400(self):
        with mock.patch.object(story_writer.WRITER_JOBS, "busy", return_value=None), \
             mock.patch.object(story_writer, "_resolve_snapshot_from_body", return_value=None), \
             mock.patch.object(story_backend, "load_ai_settings", return_value=story_backend._default_settings()):
            resp = asyncio.run(routes.prompt_field_assist(_FakeRequest(_base_payload())))
        self.assertEqual(resp.status, 400)
        body = json.loads(resp.text)
        self.assertFalse(body["ok"])
        self.assertTrue(body["error"])

    def test_route_busy_returns_409(self):
        expected_msg = "Another AI prompt request is already running. Wait or cancel it first."

        with mock.patch.object(story_writer.WRITER_JOBS, "busy", return_value={"ok": False, "error": "busy"}):
            resp = asyncio.run(routes.prompt_field_assist(_FakeRequest(_base_payload())))
        self.assertEqual(resp.status, 409)
        self.assertEqual(json.loads(resp.text), {"ok": False, "error": expected_msg})

        async def test_lock_held():
            async with field_assist.FIELD_ASSIST_LOCK:
                with mock.patch.object(story_writer.WRITER_JOBS, "busy", return_value=None):
                    return await routes.prompt_field_assist(_FakeRequest(_base_payload()))

        resp2 = asyncio.run(test_lock_held())
        self.assertEqual(resp2.status, 409)
        self.assertEqual(json.loads(resp2.text), {"ok": False, "error": expected_msg})

    def test_writer_jobs_busy_and_story_routes_respect_field_assist_lock(self):
        jobs = story_writer.WriterJobs()
        module_key = f"{story_writer.__package__}.field_assist"

        # When field_assist is not yet loaded in sys.modules, busy() returns None without importing it.
        saved_mod = sys.modules.pop(module_key, None)
        try:
            self.assertIsNone(jobs.busy())
            self.assertNotIn(module_key, sys.modules)
        finally:
            if saved_mod is not None:
                sys.modules[module_key] = saved_mod

        async def run_check():
            expected_refused = {"ok": False, "error": field_assist.BUSY_MESSAGE}
            self.assertIsNone(jobs.busy())

            # Hold FIELD_ASSIST_LOCK and verify WRITER_JOBS.busy() and Story Writer routes refuse to start.
            async with field_assist.FIELD_ASSIST_LOCK:
                self.assertEqual(jobs.busy(), expected_refused)
                self.assertEqual(story_writer.WRITER_JOBS.busy(), expected_refused)

                with mock.patch.object(story_writer, "_resolve_timeline_from_body") as resolve_tl:
                    ripple_resp = await routes.story_ripple(_FakeRequest({"from_box_id": "b1"}))
                self.assertEqual(ripple_resp.status, 200)
                self.assertEqual(json.loads(ripple_resp.text), expected_refused)
                resolve_tl.assert_not_called()

                with mock.patch.object(story_writer.story_check, "read") as check_read:
                    check_resp = await routes.story_check_start(_FakeRequest({"timeline_id": "tl1"}))
                self.assertEqual(check_resp.status, 200)
                self.assertEqual(json.loads(check_resp.text), expected_refused)
                check_read.assert_not_called()

            # Once FIELD_ASSIST_LOCK is released, WRITER_JOBS.busy() clears and routes resume past the busy gate.
            self.assertIsNone(jobs.busy())
            self.assertIsNone(story_writer.WRITER_JOBS.busy())

            with mock.patch.object(
                story_writer,
                "_resolve_timeline_from_body",
                side_effect=ValueError("timeline missing"),
            ) as resolve_tl:
                ripple_after = await routes.story_ripple(_FakeRequest({"from_box_id": "b1"}))
            self.assertEqual(json.loads(ripple_after.text), {"ok": False, "error": "timeline missing"})
            resolve_tl.assert_called_once()

            with mock.patch.object(story_writer.WRITER_JOBS.comfy, "busy", return_value=False), \
                 mock.patch.object(
                     story_writer.story_check,
                     "read",
                     side_effect=ValueError("story missing"),
                 ) as check_read:
                check_after = await routes.story_check_start(_FakeRequest({"timeline_id": "tl1"}))
            self.assertEqual(json.loads(check_after.text), {"ok": False, "error": "story missing"})
            check_read.assert_called_once()

        asyncio.run(run_check())

    def test_route_chat_error_returns_500_scrubbed(self):
        async def fail_chat(*_args, **_kwargs):
            raise llm.ChatError("Auth failed for sk-secret-123")

        with mock.patch.object(story_writer.WRITER_JOBS, "busy", return_value=None), \
             mock.patch.object(story_writer, "_resolve_snapshot_from_body", return_value=None), \
             mock.patch.object(story_backend, "load_ai_settings", return_value={"base_url": "https://api.example/v1", "model": "gpt"}), \
             mock.patch.object(story_backend, "resolve_backend", return_value="http"), \
             mock.patch.object(story_keys, "key_for", return_value="sk-secret-123"), \
             mock.patch.object(story_backend, "generate_text", side_effect=fail_chat):
            resp = asyncio.run(routes.prompt_field_assist(_FakeRequest(_base_payload())))

        self.assertEqual(resp.status, 500)
        body = json.loads(resp.text)
        self.assertFalse(body["ok"])
        self.assertNotIn("sk-secret-123", body["error"])
        self.assertIn("[key]", body["error"])

        # Empty reply also returns 500
        async def empty_reply(*_args, **_kwargs):
            return "<think>hmm</think>   "

        with mock.patch.object(story_writer.WRITER_JOBS, "busy", return_value=None), \
             mock.patch.object(story_writer, "_resolve_snapshot_from_body", return_value=None), \
             mock.patch.object(story_backend, "load_ai_settings", return_value={"base_url": "https://api.example/v1", "model": "gpt"}), \
             mock.patch.object(story_backend, "resolve_backend", return_value="http"), \
             mock.patch.object(story_backend, "generate_text", side_effect=empty_reply):
            resp_empty = asyncio.run(routes.prompt_field_assist(_FakeRequest(_base_payload())))

        self.assertEqual(resp_empty.status, 500)
        body_empty = json.loads(resp_empty.text)
        self.assertFalse(body_empty["ok"])

        # ComfyUI node execution failure (ValueError on comfy_node backend) returns 500
        async def fail_comfy(*_args, **_kwargs):
            raise ValueError("ComfyUI TextGenerateV2 failed on node 2")

        with mock.patch.object(story_writer.WRITER_JOBS, "busy", return_value=None), \
             mock.patch.object(story_writer, "_resolve_snapshot_from_body", return_value={"1": {}}), \
             mock.patch.object(story_backend, "load_ai_settings", return_value=story_backend._default_settings()), \
             mock.patch.object(story_backend, "resolve_backend", return_value="comfy_node"), \
             mock.patch.object(story_backend, "generate_text", side_effect=fail_comfy):
            resp_comfy = asyncio.run(routes.prompt_field_assist(_FakeRequest(_base_payload())))

        self.assertEqual(resp_comfy.status, 500)
        body_comfy = json.loads(resp_comfy.text)
        self.assertFalse(body_comfy["ok"])
        self.assertIn("TextGenerateV2", body_comfy["error"])

    def test_cancellation_releases_lock(self):
        async def cancel_gen(*_args, **_kwargs):
            raise asyncio.CancelledError()

        async def run_cancel():
            with mock.patch.object(story_writer.WRITER_JOBS, "busy", return_value=None), \
                 mock.patch.object(story_writer, "_resolve_snapshot_from_body", return_value=None), \
                 mock.patch.object(story_backend, "load_ai_settings", return_value={"base_url": "https://api.example/v1", "model": "gpt"}), \
                 mock.patch.object(story_backend, "resolve_backend", return_value="http"), \
                 mock.patch.object(story_backend, "generate_text", side_effect=cancel_gen):
                with self.assertRaises(asyncio.CancelledError):
                    await routes.prompt_field_assist(_FakeRequest(_base_payload()))
            self.assertFalse(field_assist.FIELD_ASSIST_LOCK.locked())

        asyncio.run(run_cancel())

    def test_route_style_defaulting_forwarding_and_validation(self):
        seen = []

        async def fake_gen(system, user, images=(), **kwargs):
            seen.append({"system": system, "user": user, "kwargs": kwargs})
            return "Slow push in toward hands"

        # Omitted style and style=None both default to "short"; explicit style="elaborate" forwards cleanly
        for override in ({}, {"style": None}, {"style": "elaborate"}):
            payload = _base_payload(field_key="shot_description", **override)
            with mock.patch.object(story_writer.WRITER_JOBS, "busy", return_value=None), \
                 mock.patch.object(story_writer, "_resolve_snapshot_from_body", return_value=None), \
                 mock.patch.object(story_backend, "load_ai_settings", return_value={"base_url": "https://api.example/v1", "model": "gpt"}), \
                 mock.patch.object(story_backend, "resolve_backend", return_value="http"), \
                 mock.patch.object(story_backend, "generate_text", side_effect=fake_gen):
                resp = asyncio.run(routes.prompt_field_assist(_FakeRequest(payload)))
            self.assertEqual(resp.status, 200, override)

        self.assertIn("20–45 words", seen[0]["system"])
        self.assertIn("20–45 words", seen[1]["system"])
        self.assertIn("70–130 words", seen[2]["system"])
        self.assertEqual(seen[0]["kwargs"]["min_max_length"], 1024)

        # Invalid style returns 400 even while FIELD_ASSIST_LOCK is held (validated before lock/busy check)
        async def run_invalid():
            async with field_assist.FIELD_ASSIST_LOCK:
                for bad_style in ("", "dense", "SHORT", 123, True, []):
                    r = await routes.prompt_field_assist(_FakeRequest(_base_payload(style=bad_style)))
                    self.assertEqual(r.status, 400, f"style={bad_style!r}")

        asyncio.run(run_invalid())


def _base_block_payload(**overrides):
    payload = {
        "block_key": "detail_camera",
        "scope": "shot",
        "shot_number": 1,
        "mode": "enhance",
        "style": "short",
        "feedback": "low handheld push-in starting wide and ending tight on her hands",
        "attempt": 1,
        "fields": [
            {
                "id": "a:detail_camera:shot-1:0:composition",
                "field_key": "composition",
                "label": "Shot 1 Composition",
                "shot_number": 1,
                "item_index": None,
                "item_label": "",
                "current_value": "",
                "clearable": True,
            },
            {
                "id": "a:detail_camera:shot-1:0:camera_movement",
                "field_key": "camera_movement",
                "label": "Shot 1 Camera movement",
                "shot_number": 1,
                "item_index": None,
                "item_label": "",
                "current_value": "Static Shot",
                "clearable": True,
            },
            {
                "id": "a:detail_camera:shot-1:0:camera_speed",
                "field_key": "camera_speed",
                "label": "Shot 1 Camera speed",
                "shot_number": 1,
                "item_index": None,
                "item_label": "",
                "current_value": "Fast",
                "clearable": True,
            },
        ],
        "context": {
            "prompt": (
                "detailed_description:\n"
                "[Shot 1] <Subject 1> opens the door.\n"
                "Camera movement: Static Shot\n"
                "Camera speed: Fast"
            ),
            "shared_prompt": "Naturalistic thriller",
            "clip_duration": 5.0,
            "carry_frames": 0,
            "shot_timing": {"number": 1, "seconds": 0, "duration": 5.0},
            "shots_timing": [{"number": 1, "seconds": 0, "duration": 5.0}],
            "cast": [
                {
                    "label": "<Subject 1>",
                    "name": "Elena",
                    "kind": "character",
                    "description": "Woman in olive jacket.",
                    "look": "",
                }
            ],
        },
        "snapshot": None,
        "timeline_id": "12",
    }
    payload.update(overrides)
    return payload


class BlockAssistCatalogAndPromptsTest(unittest.TestCase):
    def test_block_catalog_has_all_10_blocks(self):
        expected = {
            "subject_definitions",
            "retention_analysis",
            "shots",
            "detail_action",
            "detail_camera",
            "detail_effects",
            "detail_lighting",
            "detail_acting",
            "detail_continuity",
            "overall_soundscape",
        }
        self.assertEqual(set(field_assist.BLOCK_INSTRUCTIONS), expected)
        for key, spec in field_assist.BLOCK_INSTRUCTIONS.items():
            self.assertTrue(spec.get("label", "").strip(), key)
            self.assertTrue(spec.get("guidance", "").strip(), key)

    def test_build_block_prompts_schema_and_slot_uniqueness(self):
        fields = [
            {
                "id": "s1a",
                "field_key": "action",
                "label": "Shot 1 Action 1",
                "shot_number": 1,
                "item_index": 1,
                "item_label": "",
                "current_value": "",
                "clearable": True,
            },
            {
                "id": "s1b",
                "field_key": "action",
                "label": "Shot 1 Action 2",
                "shot_number": 1,
                "item_index": 2,
                "item_label": "",
                "current_value": "",
                "clearable": True,
            },
            {
                "id": "s2a",
                "field_key": "action",
                "label": "Shot 2 Action",
                "shot_number": 2,
                "item_index": None,
                "item_label": "",
                "current_value": "",
                "clearable": True,
            },
        ]
        sys_p, user_p, slots, fmt = field_assist.build_block_prompts(
            "detail_action",
            "tab",
            "generate",
            fields,
            style="detailed",
            feedback="tighter pacing",
            context={
                "prompt": "detailed_description:\n[Shot 1] A\n[Shot 2] B",
                "shots_timing": [
                    {"number": 1, "seconds": 0, "duration": 2.5},
                    {"number": 2, "seconds": 2.5, "duration": 2.5, "cut": True},
                ],
            },
        )
        slot_keys = [k for k, _ in slots]
        self.assertEqual(len(slot_keys), len(set(slot_keys)))
        self.assertIn("Detailed", sys_p)
        self.assertIn("<<< TARGET BLOCK: Action (All shots) >>>", user_p)
        self.assertIn("tighter pacing", user_p)
        schema = fmt["json_schema"]["schema"]
        self.assertEqual(schema["required"], ["fields"])
        self.assertEqual(set(schema["properties"]["fields"]["required"]), set(slot_keys))
        self.assertFalse(schema["properties"]["fields"]["additionalProperties"])

    def test_dialogue_words_duration_guard_included_in_shots_block(self):
        fields = [
            {
                "id": "d1w",
                "field_key": "dialogue_words",
                "label": "Shot 1 dialogue 1 words",
                "shot_number": 1,
                "item_index": 1,
                "item_label": "",
                "current_value": "Hello",
                "clearable": False,
                "dialogue_meta": {
                    "speakers": ["S1"],
                    "identity": "<Subject 1>",
                    "language": "English",
                    "voiceover": False,
                    "singing": False,
                },
            },
            {
                "id": "d1d",
                "field_key": "dialogue_delivery",
                "label": "Shot 1 dialogue 1 delivery",
                "shot_number": 1,
                "item_index": 1,
                "item_label": "",
                "current_value": "",
                "clearable": True,
            },
        ]
        sys_p, user_p, _, _ = field_assist.build_block_prompts(
            "shots",
            "shot",
            "enhance",
            fields,
            shot_number=1,
            context={"prompt": "[Shot 1] Test"},
        )
        self.assertIn("Duration limit", sys_p)
        self.assertIn("English", user_p)


class BlockAssistSanitizerTest(unittest.TestCase):
    def test_parses_think_wrapped_and_flat_json_and_sanitizes_fields(self):
        slots = [
            ("composition", {"id": "c1", "field_key": "composition", "item_index": None, "item_label": "", "current_value": "", "clearable": True}),
            ("camera_movement", {"id": "c2", "field_key": "camera_movement", "item_index": None, "item_label": "", "current_value": "Static Shot", "clearable": True}),
            ("camera_speed", {"id": "c3", "field_key": "camera_speed", "item_index": None, "item_label": "", "current_value": "Fast", "clearable": True}),
        ]
        raw = '<think>plan</think>\n```json\n{"fields": {"composition": "Composition: Close-up", "camera_movement": "Push In", "camera_speed": ""}}\n```'
        out = field_assist.clean_block_output(raw, slots, mode="enhance")
        self.assertEqual(out, {"c1": "Close-up", "c2": "Push In", "c3": ""})

        flat = '<think>ok</think> {"composition": "Wide shot"}'
        out_flat = field_assist.clean_block_output(flat, slots, mode="enhance")
        self.assertEqual(out_flat, {"c1": "Wide shot", "c2": "Static Shot", "c3": "Fast"})

    def test_non_clearable_field_never_blanked_and_noop_rejected(self):
        slots = [
            ("subject_1", {"id": "sub1", "field_key": "subject_description", "item_index": None, "item_label": "<Subject 1>", "current_value": "Woman in olive coat", "clearable": False}),
            ("subject_2", {"id": "sub2", "field_key": "subject_description", "item_index": None, "item_label": "<Subject 2>", "current_value": "Tall man", "clearable": False}),
        ]
        out = field_assist.clean_block_output(
            '{"fields": {"subject_1": "", "subject_2": "<Subject 2> is Tall man in rain"}}',
            slots,
            mode="enhance",
        )
        self.assertEqual(out["sub1"], "Woman in olive coat")
        self.assertEqual(out["sub2"], "Tall man in rain")

        with self.assertRaises(field_assist.FieldAssistError):
            field_assist.clean_block_output('{"fields": {"subject_1": "", "subject_2": "Tall man"}}', slots, mode="enhance")
        with self.assertRaises(field_assist.FieldAssistError):
            field_assist.clean_block_output('{"fields": {"unknown_key": "x"}}', slots, mode="enhance")
        with self.assertRaises(field_assist.FieldAssistError):
            field_assist.clean_block_output("not json at all", slots, mode="enhance")

        gen_slots = [
            ("composition", {"id": "g1", "field_key": "composition", "item_index": None, "item_label": "", "current_value": "", "clearable": True}),
        ]
        with self.assertRaises(field_assist.FieldAssistError):
            field_assist.clean_block_output('{"fields": {"composition": ""}}', gen_slots, mode="generate")


class BlockAssistRouteTest(unittest.TestCase):
    def _run(self, coro):
        return asyncio.run(coro)

    def test_route_200_http_and_comfy_with_scaled_min_max_length(self):
        captured = {}

        async def fake_gen(system, user, **kwargs):
            captured.update(kwargs)
            return json.dumps({"fields": {"composition": "Wide shot", "camera_movement": "Push In", "camera_speed": ""}})

        with mock.patch.object(story_writer.WRITER_JOBS, "busy", return_value=False), \
             mock.patch.object(story_writer, "_resolve_snapshot_from_body", return_value=None), \
             mock.patch.object(story_backend, "load_ai_settings", return_value={"base_url": "http://localhost:11434/v1", "model": "qwen"}), \
             mock.patch.object(story_backend, "resolve_backend", return_value="http"), \
             mock.patch.object(story_backend, "generate_text", side_effect=fake_gen):
            resp = self._run(routes.prompt_block_assist(_FakeRequest(_base_block_payload())))
        self.assertEqual(resp.status, 200)
        body = json.loads(resp.text)
        self.assertTrue(body["ok"])
        self.assertEqual(body["backend"], "http")
        self.assertEqual(body["fields"]["a:detail_camera:shot-1:0:camera_movement"], "Push In")
        self.assertEqual(body["fields"]["a:detail_camera:shot-1:0:camera_speed"], "")
        self.assertIsNotNone(captured["response_format"])
        self.assertEqual(captured["min_max_length"], 1536)
        self.assertEqual(captured["seed_offset"], 1)
        self.assertFalse(captured["require_vision"])

        # Server enforces NON_CLEARABLE_FIELDS even when client passes clearable=True
        sub_payload = _base_block_payload(
            block_key="subject_definitions",
            scope="tab",
            shot_number=None,
            fields=[
                {"id": "sub1", "field_key": "subject_description", "label": "<Subject 1> description", "item_label": "<Subject 1>", "current_value": "Original Elena", "clearable": True},
                {"id": "sub2", "field_key": "subject_description", "label": "<Subject 2> description", "item_label": "<Subject 2>", "current_value": "Original Marcus", "clearable": True},
            ],
        )
        async def fake_comfy(system, user, **kwargs):
            return '<think>hmm</think> {"subject_1": "", "subject_2": "Updated Marcus"}'

        with mock.patch.object(story_writer.WRITER_JOBS, "busy", return_value=False), \
             mock.patch.object(story_writer, "_resolve_snapshot_from_body", return_value={"1": {}}), \
             mock.patch.object(story_backend, "load_ai_settings", return_value=story_backend._default_settings()), \
             mock.patch.object(story_backend, "resolve_backend", return_value="comfy_node"), \
             mock.patch.object(story_backend, "generate_text", side_effect=fake_comfy):
            resp2 = self._run(routes.prompt_block_assist(_FakeRequest(sub_payload)))
        self.assertEqual(resp2.status, 200)
        body2 = json.loads(resp2.text)
        self.assertEqual(body2["backend"], "comfy_node")
        self.assertEqual(body2["fields"]["sub1"], "Original Elena")
        self.assertEqual(body2["fields"]["sub2"], "Updated Marcus")

    def test_route_400_409_500_and_cancel_releases_lock(self):
        self.assertEqual(self._run(routes.prompt_block_assist(_FakeRequest(None))).status, 400)
        self.assertEqual(self._run(routes.prompt_block_assist(_FakeRequest(_base_block_payload(block_key="bogus")))).status, 400)
        self.assertEqual(self._run(routes.prompt_block_assist(_FakeRequest(_base_block_payload(fields=[])))).status, 400)
        self.assertEqual(self._run(routes.prompt_block_assist(_FakeRequest(_base_block_payload(scope="shot", shot_number=None)))).status, 400)
        self.assertEqual(self._run(routes.prompt_block_assist(_FakeRequest(_base_block_payload(mode="enhance", fields=[{"id": "x", "field_key": "composition", "current_value": ""}])))).status, 400)

        with mock.patch.object(story_writer.WRITER_JOBS, "busy", return_value=True):
            self.assertEqual(self._run(routes.prompt_block_assist(_FakeRequest(_base_block_payload()))).status, 409)

        async def cancel_gen(*_args, **_kwargs):
            raise asyncio.CancelledError()

        async def run_cancel():
            with mock.patch.object(story_writer.WRITER_JOBS, "busy", return_value=False), \
                 mock.patch.object(story_writer, "_resolve_snapshot_from_body", return_value=None), \
                 mock.patch.object(story_backend, "load_ai_settings", return_value={"base_url": "http://localhost:11434/v1", "model": "qwen"}), \
                 mock.patch.object(story_backend, "resolve_backend", return_value="http"), \
                 mock.patch.object(story_backend, "generate_text", side_effect=cancel_gen):
                with self.assertRaises(asyncio.CancelledError):
                    await routes.prompt_block_assist(_FakeRequest(_base_block_payload()))
            self.assertFalse(field_assist.FIELD_ASSIST_LOCK.locked())

        self._run(run_cancel())

        with mock.patch.object(story_writer.WRITER_JOBS, "busy", return_value=False), \
             mock.patch.object(story_writer, "_resolve_snapshot_from_body", return_value=None), \
             mock.patch.object(story_backend, "load_ai_settings", return_value={"base_url": "http://localhost:11434/v1", "model": "qwen"}), \
             mock.patch.object(story_backend, "resolve_backend", return_value="http"), \
             mock.patch.object(story_keys, "key_for", return_value="sk-secret-999"), \
             mock.patch.object(story_backend, "generate_text", side_effect=llm.ChatError("failed sk-secret-999")):
            resp_err = self._run(routes.prompt_block_assist(_FakeRequest(_base_block_payload())))
        self.assertEqual(resp_err.status, 500)
        self.assertNotIn("sk-secret-999", resp_err.text)

    def test_camera_isolation_guidance_for_non_camera_fields_and_blocks(self):
        # Single-field assist: non-camera fields get explicit camera-isolation rule
        for fk, fp in (
            ("lighting", "shots[0].lighting.lighting"),
            ("displacement", "shots[0].action_chain.displacement"),
            ("style", "style"),
            ("subject_description", "subject_definitions[0].description"),
            ("retention_details", "retention_analysis[0].detail"),
            ("subject_state_summary", "shots[0].subject_state.summary"),
            ("continuity", "shots[0].continuity.continuity"),
            ("overall_soundscape", "overall_soundscape"),
        ):
            with self.subTest(field_key=fk):
                sys_p, _ = field_assist.build_prompts(
                    fk,
                    "generate",
                    shot_number=1 if fp.startswith("shots[") else None,
                    context={"prompt": "[Shot 1] Elena waits."},
                    field_path=fp,
                )
                self.assertIn("Camera-isolation rule", sys_p)
                self.assertIn("bokeh", sys_p)
                self.assertIn("shots[].composition", sys_p)
                self.assertIn("shots[].camera_chain", sys_p)

        # summary gets strengthened camera-free summary rule naming lenses/focus/bokeh/depth-of-field
        sys_sum, _ = field_assist.build_prompts("summary", "generate", context={"prompt": "[Shot 1] Elena waits."})
        self.assertIn("camera-free", sys_sum.lower())
        self.assertIn("bokeh", sys_sum.lower())

        # Camera fields and spoken dialogue must NOT receive the non-camera isolation rule
        for fk in (
            "shot_size",
            "composition",
            "camera_position",
            "camera_movement",
            "camera_direction",
            "camera_secondary_movement",
            "camera_secondary_direction",
            "focus",
            "depth_of_field",
            "dialogue_words",
        ):
            with self.subTest(camera_or_dialogue_key=fk):
                sys_p, _ = field_assist.build_prompts(
                    fk,
                    "generate",
                    shot_number=1,
                    context={"prompt": "[Shot 1] Elena waits."},
                )
                self.assertNotIn("Camera-isolation rule", sys_p)

        # Block assist: non-camera blocks get Camera-isolation rule; detail_camera block does NOT
        non_cam_blocks = (
            ("detail_action", "shot", 1, [{"id": "a1", "field_key": "primary_action", "field_path": "shots[0].action_chain.primary_action", "current_value": ""}]),
            ("detail_lighting", "shot", 1, [{"id": "l1", "field_key": "lighting", "field_path": "shots[0].lighting.lighting", "current_value": ""}]),
            ("detail_acting", "shot", 1, [{"id": "g1", "field_key": "gaze", "field_path": "shots[0].subject_state.gaze", "current_value": ""}]),
            ("detail_continuity", "shot", 1, [{"id": "c1", "field_key": "continuity", "field_path": "shots[0].continuity.continuity", "current_value": ""}]),
            ("subject_definitions", "tab", None, [{"id": "s1", "field_key": "subject_description", "item_label": "<Subject 1>", "current_value": "Elena"}]),
            ("overall_soundscape", "tab", None, [{"id": "o1", "field_key": "overall_soundscape", "current_value": ""}]),
        )
        for bkey, scope, snum, flds in non_cam_blocks:
            with self.subTest(block_key=bkey):
                sys_b, _, _, _ = field_assist.build_block_prompts(
                    bkey, scope, "generate", flds, shot_number=snum, context={"prompt": "[Shot 1] Elena waits."}
                )
                self.assertIn("Camera-isolation rule", sys_b)
                self.assertIn("shots[].composition", sys_b)
                self.assertIn("shots[].camera_chain", sys_b)

        sys_cam_b, _, _, _ = field_assist.build_block_prompts(
            "detail_camera",
            "shot",
            "generate",
            [
                {"id": "cm1", "field_key": "camera_movement", "field_path": "shots[0].camera_chain.movement", "current_value": ""},
                {"id": "cm2", "field_key": "focus", "field_path": "shots[0].camera_chain.focus", "current_value": ""},
            ],
            shot_number=1,
            context={"prompt": "[Shot 1] Elena waits."},
        )
        self.assertNotIn("Camera-isolation rule", sys_cam_b)


if __name__ == "__main__":
    unittest.main()
