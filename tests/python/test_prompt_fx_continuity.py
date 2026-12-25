"""Tests for camera compiler fixes, clean-frame screen-FX hygiene, and prompt continuity linting."""

import json
from pathlib import Path
import unittest

from h3_continuity import (
    h3_prompt_compile as compiler,
    h3_prompt_ir as prompt_ir,
    h3_prompt_validate as validate,
    prompt_fields,
    still_prompt_preparation,
    timeline as rules,
)


def _context(frames=102, carried=0, mode="T2VA", refs=(), first="", last="", image_guidance=()):
    slots = rules.Slots(
        "ref2va" if mode == "Ref2VA" else "t2va",
        list(refs),
        [],
        first,
        last,
        {name: f"<Picture {i}>" for i, name in enumerate(refs, 1)},
    )
    return prompt_ir.PromptContext(mode, slots, frames, carried, tuple(image_guidance))


class PromptCompilerAndLintTest(unittest.TestCase):
    def test_h3_prompt_compile_continuation_and_camera_not_dropped(self):
        self.assertIn("lighting", compiler.CONTINUATION)
        self.assertIn("exposure", compiler.CONTINUATION)
        self.assertIn("camera speed", compiler.CONTINUATION)
        self.assertIn("clean frame surface", compiler.CONTINUATION)

        ctx_ir = _context(frames=102, carried=39)
        data = {
            "style": "Live-action modern digital cinematography, clean full-frame image.",
            "speakers": [],
            "shots": [
                {
                    "number": 1,
                    "cut": False,
                    "start_ms": 0,
                    "composition": "Medium shot of a woman facing the camera in even daylight.",
                    "actions": ["She glances directly toward the camera while stepping forward."],
                    "references": [],
                    "camera": {"type": "Push In", "amplitude": "small", "speed": "slow"},
                    "dialogue": [],
                    "diegetic_audio": [],
                }
            ],
            "overall_soundscape": "Quiet street.",
            "non_diegetic_music": "N/A",
        }
        prompt = compiler.compile_prompt(data, ctx_ir)
        self.assertIn(compiler.CONTINUATION, prompt)
        self.assertIn("The camera pushes in with small amplitude at slow speed.", prompt)

        data["shots"][0]["actions"] = ["The camera tracks her as she walks past the storefront."]
        data["shots"][0]["camera"] = {"type": "Tracking Shot", "amplitude": "large", "speed": "slow"}
        prompt2 = compiler.compile_prompt(data, ctx_ir)
        self.assertIn("with large amplitude at slow speed.", prompt2)

    def test_still_prep_and_music_video_template_enforce_clean_frame_hygiene(self):
        self.assertIn("Preserve the scene's established lighting, exposure", still_prompt_preparation.DEFAULT_INSTRUCTIONS)
        self.assertIn("no\nvignette", still_prompt_preparation.DEFAULT_INSTRUCTIONS)
        self.assertNotIn("Enrich expression, composition, texture, light and color", still_prompt_preparation.DEFAULT_INSTRUCTIONS)

        template_text = (Path(__file__).resolve().parents[2] / "examples" / "templates" / "music-video.md").read_text(encoding="utf-8")
        self.assertNotIn("A change of texture", template_text)
        self.assertNotIn("brighter light", template_text)
        self.assertNotIn("the light is lower", template_text)
        self.assertIn("Keep lighting and exposure consistent", template_text)

    def test_screen_fx_linter_catches_unsolicited_fx_and_respects_allowlist_and_negation(self):
        htfu_style = "Live-action 35mm anamorphic cinematography with subtle film grain and soft lens flare."
        warnings = validate.lint_screen_fx(htfu_style)
        tokens = {item["token"] for item in warnings}
        self.assertEqual(tokens, {"35mm", "anamorphic", "grain", "lens flare"})

        filtered = validate.lint_screen_fx(
            htfu_style + " Heavy vignette and VHS overlay.",
            allowed_context="Shoot on 35mm anamorphic with film grain.",
        )
        self.assertEqual({item["token"] for item in filtered}, {"lens flare", "vignette", "VHS", "overlay"})

        clean = (
            "Live-action modern digital cinematography, clean full-frame image with even illumination, "
            "no vignette, film grain, crackle, scratches, lens flare, or overlays. Quiet fire crackling."
        )
        self.assertEqual(validate.lint_screen_fx(clean), [])
        compiled_guidance = (
            "<Subject 2> is visual guidance from @image17: Match warm palette. "
            "Do not reproduce the source images, their layouts, depicted people, objects, text, "
            "borders, vignetting, film grain, crackle, lens flares or overlays."
        )
        self.assertEqual(validate.lint_screen_fx(compiled_guidance), [])
        self.assertEqual(validate.lint_screen_fx(still_prompt_preparation.DEFAULT_INSTRUCTIONS), [])

        self.assertEqual(
            {w["token"] for w in validate.lint_screen_fx("No music, 35mm film grain and heavy vignette.")},
            {"35mm", "grain", "vignette"},
        )
        self.assertEqual(
            [w["token"] for w in validate.lint_screen_fx("Subtle vinyl crackle and vintage CRT flicker.")],
            ["crackle", "vintage", "CRT", "flicker"],
        )

    def test_continuation_pair_linter_avoids_lighting_false_positives_on_wardrobe_and_props(self):
        prev_prompt = (
            "subject_definitions:\n<Subject 1> is Mira with dark hair wearing a dark coat.\n\n"
            "detailed_description:\nClean modern digital cinematography, even overcast daylight.\n"
            "[Shot 1] Medium shot of <Subject 1> in her dark coat walking steadily along the sidewalk."
        )
        next_prompt = (
            "subject_definitions:\n<Subject 1> is Mira with dark hair holding a bright red umbrella.\n\n"
            "detailed_description:\nClean modern digital cinematography, even overcast daylight.\n"
            "[Shot 1] Medium shot of <Subject 1> holding a bright red umbrella while walking steadily."
        )
        self.assertEqual(
            validate.lint_continuation_pair(prev_prompt, next_prompt, same_scene=True, continuous=True),
            [],
        )

    def test_prompt_fields_request_uses_track_previous_box_on_multitrack_timeline(self):
        timeline = json.dumps({
            "version": 1,
            "requires": ["timeline-tracks-1"],
            "tracks": [
                {"id": "t1", "kind": "video", "name": "Main"},
                {"id": "t2", "kind": "video", "name": "Cutaway"},
            ],
            "boxes": [
                {"id": "b1", "frames": 48, "exact": True, "seed": 1, "track": "t1", "start": 0,
                 "prompt": "detailed_description:\n[Shot 1] Wide shot walking slowly in warm sunlight."},
                {"id": "b2", "frames": 48, "exact": True, "seed": 2, "track": "t2", "start": 0,
                 "prompt": "detailed_description:\n[Shot 1] Medium shot in even daylight."},
                {"id": "b3", "frames": 48, "exact": True, "seed": 3, "track": "t1", "start": 48,
                 "cut": False, "new_scene": False,
                 "prompt": "detailed_description:\n[Shot 1] Tight close-up sprinting fast in cool fluorescent light."},
            ],
        })
        view = prompt_fields.request({"timeline": timeline, "box": "b3"})
        codes = {item["code"] for item in view["warnings"]}
        self.assertEqual(codes, {"continuation_framing_jump", "continuation_speed_flip", "lighting_drift"})

        out_of_order = json.dumps({
            "version": 1,
            "requires": ["timeline-tracks-1"],
            "tracks": [{"id": "t1", "kind": "video", "name": "Main"}],
            "boxes": [
                {"id": "b_later", "frames": 48, "exact": True, "seed": 2, "track": "t1", "start": 48,
                 "cut": False, "new_scene": False,
                 "prompt": "detailed_description:\n[Shot 1] Tight close-up sprinting fast in cool fluorescent light."},
                {"id": "b_first", "frames": 48, "exact": True, "seed": 1, "track": "t1", "start": 0,
                 "prompt": "detailed_description:\n[Shot 1] Wide shot walking slowly in warm sunlight."},
            ],
        })
        ooo_codes = {item["code"] for item in prompt_fields.request({"timeline": out_of_order, "box": "b_later"})["warnings"]}
        self.assertEqual(ooo_codes, {"continuation_framing_jump", "continuation_speed_flip", "lighting_drift"})

        gapped = json.dumps({
            "version": 1,
            "requires": ["timeline-tracks-1"],
            "tracks": [{"id": "t1", "kind": "video", "name": "Main"}],
            "boxes": [
                {"id": "b1", "frames": 48, "exact": True, "seed": 1, "track": "t1", "start": 0,
                 "prompt": "detailed_description:\n[Shot 1] Wide shot walking slowly in warm sunlight."},
                {"id": "b2", "frames": 48, "exact": True, "seed": 2, "track": "t1", "start": 60,
                 "cut": False, "new_scene": False,
                 "prompt": "detailed_description:\n[Shot 1] Tight close-up sprinting fast in cool fluorescent light."},
            ],
        })
        self.assertEqual(prompt_fields.request({"timeline": gapped, "box": "b2"})["warnings"], [])

    def test_opening_cue_framing_preserves_opening_not_destination_or_pull_out(self):
        cu_prev = "detailed_description:\n[Shot 1] Close-up on Mira's face."
        cu_to_wide = "detailed_description:\n[Shot 1]\nComposition: Close-up on Mira's face as the camera pulls out to a wide shot."
        cu_pull_out = "detailed_description:\n[Shot 1]\nComposition: Close-up on her face as the camera pulls out."
        self.assertEqual(validate.lint_continuation_pair(cu_prev, cu_to_wide, same_scene=True, continuous=True), [])
        self.assertEqual(validate.lint_continuation_pair(cu_prev, cu_pull_out, same_scene=True, continuous=True), [])

        wide_prev = "detailed_description:\n[Shot 1] Wide shot of the courtyard."
        wide_to_cu = "detailed_description:\n[Shot 1]\nComposition: Wide shot of the courtyard pushing in into a close-up."
        self.assertEqual(validate.lint_continuation_pair(wide_prev, wide_to_cu, same_scene=True, continuous=True), [])

    def test_continuation_pair_linter_catches_framing_speed_and_lighting_contradictions(self):
        prev_prompt = (
            "detailed_description:\n"
            "Clean modern digital cinematography, warm golden sunlight.\n"
            "[Shot 1] Wide shot pulling out as Mira walks slowly across the sunlit plaza."
        )
        bad_next = (
            "detailed_description:\n"
            "Clean modern digital cinematography, cool blue fluorescent lighting.\n"
            "[Shot 1] Tight close-up as Mira sprints rapidly past the door."
        )
        warnings = validate.lint_continuation_pair(prev_prompt, bad_next, same_scene=True, continuous=True)
        codes = {item["code"] for item in warnings}
        self.assertEqual(codes, {"continuation_framing_jump", "continuation_speed_flip", "lighting_drift"})

        cut_warnings = validate.lint_continuation_pair(prev_prompt, bad_next, same_scene=True, continuous=False)
        self.assertEqual([w["code"] for w in cut_warnings], ["lighting_drift"])

        self.assertEqual(
            validate.lint_continuation_pair(prev_prompt, bad_next, same_scene=False, continuous=False),
            [],
        )

        b033 = "detailed_description:\n[Shot 1] Wide shot pulling out across the golden street."
        b034 = "detailed_description:\n[Shot 1] Holding a tight golden-lit framing on her face."
        self.assertIn(
            "continuation_framing_jump",
            {w["code"] for w in validate.lint_continuation_pair(b033, b034, same_scene=True, continuous=True)},
        )
        b011 = "detailed_description:\n[Shot 1] The camera pulls out steadily across the room."
        b012 = "detailed_description:\n[Shot 1] The camera pushes in gently into an intimate close-up."
        b013 = "detailed_description:\n[Shot 1] The camera pulls out gently.\nInitial state: Close-up on her hands."
        self.assertNotIn(
            "continuation_framing_jump",
            {w["code"] for w in validate.lint_continuation_pair(b011, b012, same_scene=True, continuous=True)},
        )
        self.assertNotIn(
            "continuation_framing_jump",
            {w["code"] for w in validate.lint_continuation_pair(b012, b013, same_scene=True, continuous=True)},
        )

    def test_prompt_fields_inspect_and_request_surface_lint_warnings_preserving_summary(self):
        timeline = json.dumps({
            "version": 1,
            "boxes": [
                {
                    "id": "b1",
                    "prompt": "detailed_description:\n[Shot 1] Wide shot in warm tungsten light, walking slowly.",
                },
                {
                    "id": "b2",
                    "cut": False,
                    "new_scene": False,
                    "prompt": "detailed_description:\n35mm film grain.\n[Shot 1] Tight close-up in cool overcast light, sprinting fast.",
                },
            ],
        })
        view = prompt_fields.request({"timeline": timeline, "box": "b2"})
        self.assertEqual(
            set(view["summary"]),
            {"shots", "cues", "advanced_cues", "dialogue", "unstructured_text"},
        )
        codes = {item["code"] for item in view["warnings"]}
        self.assertIn("unsolicited_screen_fx", codes)
        self.assertIn("continuation_framing_jump", codes)
        self.assertIn("continuation_speed_flip", codes)
        self.assertIn("lighting_drift", codes)

    def test_all_ten_canonical_shot_sizes_classify_in_framing_tiers(self):
        expected = {
            "Extreme wide shot": 0,
            "Wide shot": 0,
            "Wide environment plate": 0,
            "Full shot": 1,
            "Medium wide shot": 1,
            "Medium shot": 1,
            "Medium close-up": 1,
            "Close-up": 2,
            "Extreme close-up": 2,
            "Macro shot (detail insert)": 2,
        }
        for label, tier in expected.items():
            for first in (True, False):
                got, _ = validate._framing_tier(f"[Shot 1]\nShot size: {label}", first=first)
                self.assertEqual(
                    got, tier, f"Expected tier {tier} for {label!r} (first={first}), got {got!r}"
                )
        mws_prev = "detailed_description:\n[Shot 1] Hallway.\nShot size: Medium wide shot"
        cu_next = "detailed_description:\n[Shot 1] Hallway.\nShot size: Close-up"
        self.assertEqual(
            validate.lint_continuation_pair(mws_prev, cu_next, same_scene=True, continuous=True),
            [],
        )


if __name__ == "__main__":
    unittest.main()
