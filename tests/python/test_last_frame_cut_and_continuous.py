"""Tests for cut Last-frame end-state accuracy and continuous-clip Last-frame disabling."""

from contextlib import asynccontextmanager
import asyncio
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

from PIL import Image

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from h3_continuity import (  # noqa: E402
    h3_prompt_validate as validate,
    image_descriptions,
    image_recipe,
    protection,
    still_continuity,
    still_prompt_preparation,
    stills,
    story_writer,
    timeline as rules,
)


def _png_bytes(color=(90, 120, 150), size=(32, 32)):
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, format="PNG")
    return buf.getvalue()


def _guide_file(name):
    return {"type": "output", "subfolder": "h3_previews", "filename": name}


def _timeline_doc(boxes, **extra):
    return {"version": 1, "prompt": extra.pop("prompt", ""), "boxes": boxes, **extra}


class ContinuousLastFrameTimelineRulesTest(unittest.TestCase):
    def test_continuing_follower_linear_and_track_mode(self):
        parsed = rules.parse(json.dumps(_timeline_doc([
            {"id": "a", "frames": 73, "prompt": "Clip A.", "cut": True},
            {"id": "b", "frames": 73, "prompt": "Clip B.", "cut": False},
            {"id": "c", "frames": 73, "prompt": "Clip C.", "cut": True},
            {"id": "d", "frames": 73, "prompt": "Clip D.", "cut": True, "new_scene": True},
        ])))
        self.assertEqual(rules.continuing_follower(parsed, 0), 1)
        self.assertIsNone(rules.continuing_follower(parsed, 1))
        self.assertIsNone(rules.continuing_follower(parsed, 2))
        self.assertIsNone(rules.continuing_follower(parsed, 3))

        # Track Mode: gapless continuous follower disables Last; gapped follower does NOT.
        track_doc = _timeline_doc(
            [
                {"id": "a", "frames": 73, "prompt": "A.", "cut": True, "track": "v1", "start": 0},
                {"id": "b", "frames": 73, "prompt": "B.", "cut": False, "track": "v1", "start": 73},
                {"id": "c", "frames": 73, "prompt": "C.", "cut": False, "track": "v1", "start": 160},
            ],
            tracks=[{"id": "v1", "type": "video", "name": "V1"}],
            requires=["timeline-tracks-1"],
        )
        t_parsed = rules.parse(json.dumps(track_doc))
        self.assertEqual(rules.continuing_follower(t_parsed, 0), 1)
        # Gap between b (ends 146) and c (starts 160) makes c fresh -> b is NOT disabled.
        self.assertIsNone(rules.continuing_follower(t_parsed, 1))

    def test_continuous_clip_ignores_own_last_and_resolves_exclusively_from_next_first(self):
        a_last = _guide_file("a_preserved_last.png")
        b_first = _guide_file("b_first.png")

        # Case 1: Clip A has BOTH saved box.last='image1' AND previews[last].guide, while Clip B has NO first guide.
        doc = _timeline_doc([
            {
                "id": "a", "frames": 73, "prompt": "A.", "cut": True, "last": "image1",
                "previews": [{"target": {"kind": "last"}, "frame": 72, "guide": a_last, "still_prompt": "Saved A last"}],
            },
            {"id": "b", "frames": 73, "prompt": "B.", "cut": False},
        ])
        parsed = rules.parse(json.dumps(doc))
        self.assertEqual(rules.accepted_endpoints(parsed, 0, 39), {})
        self.assertEqual(rules.frame_guides(parsed, 0, 39), [])
        slots_a = rules.box_slots(parsed, 0, 39)
        self.assertEqual(slots_a.last, "")
        self.assertEqual(rules.guide_chain(parsed, 0, 39), "")

        # Case 2: Clip B sets a DIFFERENT frame-0 guide -> NO conflict error! Clip A resolves to b_first.
        doc["boxes"][1]["previews"] = [{"target": {"kind": "first"}, "frame": 0, "guide": b_first}]
        parsed2 = rules.parse(json.dumps(doc))
        self.assertEqual(rules.accepted_endpoints(parsed2, 0, 39), {"last": b_first})
        guides_a = rules.frame_guides(parsed2, 0, 39)
        self.assertEqual(guides_a, [(72, b_first)])
        slots_a2 = rules.box_slots(parsed2, 0, 39)
        self.assertEqual(slots_a2.last, "")
        # Clip A's saved box.last and previews[last] are still preserved in the parsed model!
        self.assertEqual(parsed2.boxes[0].last, "image1")
        self.assertEqual(parsed2.boxes[0].previews[0]["guide"], a_last)
        self.assertEqual(parsed2.boxes[0].previews[0]["still_prompt"], "Saved A last")

        # Case 3: Switch Clip B to Cut -> Clip A's preserved last guide immediately reactivates!
        doc["boxes"][1]["cut"] = True
        parsed3 = rules.parse(json.dumps(doc))
        self.assertEqual(rules.accepted_endpoints(parsed3, 0, 39), {"last": a_last})
        self.assertEqual(rules.frame_guides(parsed3, 0, 39), [(72, a_last)])
        # Without the file guide, Clip A's preserved box.last slot ('image1') reactivates as FLF2VA last.
        doc["boxes"][0]["previews"] = []
        parsed4 = rules.parse(json.dumps(doc))
        self.assertEqual(rules.box_slots(parsed4, 0, 39).last, "image1")

    def test_stills_sources_and_prepare_enforce_disabled_continuous_last(self):
        doc = _timeline_doc([
            {"id": "a", "frames": 73, "prompt": "Clip A.", "cut": True, "last": "image1"},
            {"id": "b", "frames": 73, "prompt": "Clip B.", "cut": False},
        ])
        timeline_json = json.dumps(doc)
        src_res = stills.sources({"name": "seq", "timeline": timeline_json, "box": "a", "target": {"kind": "last"}})
        self.assertTrue(src_res["ok"])
        self.assertTrue(src_res["disabled_by_continuous_next"])
        self.assertEqual(src_res["delegated_to"], {"box": "b", "clip": 2, "target": {"kind": "first"}})

        prep_res = stills.prepare({
            "name": "seq", "timeline": timeline_json, "box": "a", "target": {"kind": "last"},
            "prompt": "Clip A.", "workflow": {"api": {}}, "recipe": {"version": 2, "adapter": "pixels"},
        })
        self.assertFalse(prep_res["ok"])
        self.assertIn("Last frame is disabled", prep_res["error"])
        self.assertIn("Clip 2's First frame", prep_res["error"])

        # Switch Clip B to Cut -> sources no longer marks it disabled.
        doc["boxes"][1]["cut"] = True
        src_cut = stills.sources({"name": "seq", "timeline": json.dumps(doc), "box": "a", "target": {"kind": "last"}})
        self.assertTrue(src_cut["ok"])
        self.assertFalse(src_cut["disabled_by_continuous_next"])
        self.assertIsNone(src_cut["delegated_to"])

    def test_protection_ignores_preserved_disabled_box_last_on_continuous_clip(self):
        # Clip 1 (root) -> Clip 2 (continues Clip 1, holds preserved box.last='image1') -> Clip 3 (continues Clip 2, unrendered)
        doc = _timeline_doc([
            {"id": "a", "frames": 73, "prompt": "Clip 1.", "cut": True},
            {"id": "b", "frames": 73, "prompt": "Clip 2.", "cut": False, "last": "image1"},
            {"id": "c", "frames": 73, "prompt": "Clip 3.", "cut": False},
        ])
        parsed = rules.parse(json.dumps(doc))
        entries = {1: {"box": "a", "stem": "seg_0001", "timeline": {"box": "a"}}}
        info = protection.source_info(parsed, 1, entries, lambda idx, e: True, guides=[], ending=None)
        self.assertEqual(info["status"], "ready")
        self.assertEqual(info["capstone_suppressed"], "")

        # Once Clip 3 switches to Cut, Clip 2's preserved box.last reactivates and suppresses capstone protection.
        doc["boxes"][2]["cut"] = True
        parsed_cut = rules.parse(json.dumps(doc))
        info_cut = protection.source_info(parsed_cut, 1, entries, lambda idx, e: True, guides=[], ending=None)
        self.assertEqual(info_cut["status"], "ready")
        self.assertIn("authored frame guide", info_cut["capstone_suppressed"])


class CutLastFramePreparationAndHybridRefTest(unittest.TestCase):
    def _pixel_recipe(self, reference_limit=4):
        return {
            "version": 2,
            "adapter": "pixels",
            "reference_limit": reference_limit,
            "reference_label": "<Picture {index}>",
            "output": ["5", 0],
            "bindings": {
                "prompt": {"node": "5", "input": "prompt"},
                "seed": {"node": "5", "input": "seed"},
                "size": {
                    "width": [{"node": "5", "input": "width"}],
                    "height": [{"node": "5", "input": "height"}],
                },
                "references": [
                    {"node": "5", "input": f"ref_images.image_{i}"}
                    for i in range(reference_limit)
                ],
            },
        }

    def _workflow_api(self):
        return {
            "5": {
                "class_type": "H3C_MiniMaxH3ImageStill",
                "inputs": {"prompt": "", "seed": 1, "width": 1280, "height": 720},
            }
        }

    def test_hybrid_q1_omits_same_clip_opening_when_cast_and_location_sheets_exist(self):
        with tempfile.TemporaryDirectory() as tmp:
            open_path = Path(tmp) / "opening.png"
            loc_path = Path(tmp) / "loc.png"
            char_path = Path(tmp) / "char.png"
            open_path.write_bytes(_png_bytes((20, 40, 60)))
            loc_path.write_bytes(_png_bytes((80, 90, 100)))
            char_path.write_bytes(_png_bytes((150, 120, 110)))

            guide_open = {"type": "output", "subfolder": "h3_previews", "filename": "opening.png"}
            clip_prompt = (
                "subject_definitions:\n<Subject 1> is Mira in a wool coat.\n\n"
                "detailed_description:\nClean cinema.\n"
                "[Shot 1] Wide shot. Initial state: <Subject 1> enters the library doorway.\n"
                "End state: <Subject 1> sits at the oak reading table with an open red ledger.\n\n"
                "overall_soundscape:\nQuiet pages."
            )
            doc = _timeline_doc(
                [
                    {
                        "id": "a", "frames": 96, "exact": True, "prompt": clip_prompt, "cut": True, "memory": "scene_tail",
                        "ending_summary": "Mira sits at the oak reading table studying the open red ledger.",
                        "schedule": {"entities": ["e1"], "place": "e2"},
                        "cast": {"<Subject 1>": "e1"},
                        "previews": [{"target": {"kind": "first"}, "frame": 0, "guide": guide_open}],
                    },
                    {"id": "b", "frames": 73, "prompt": "Outside in rain.", "cut": True},
                ],
                bible={
                    "entities": [
                        {"id": "e1", "kind": "character", "name": "Mira", "description": "Woman in wool coat.", "pictures": [], "looks": []},
                        {"id": "e2", "kind": "place", "name": "Library", "description": "Warm oak library.", "pictures": [], "looks": []},
                    ]
                },
            )
            body = {
                "name": "seq",
                "timeline": json.dumps(doc),
                "box": "a",
                "target": {"kind": "last"},
                "prompt": "",  # blank -> fallback to video prompt -> end-state projection
                "workflow": {"api": self._workflow_api()},
                "recipe": self._pixel_recipe(),
            }

            def fake_file_path(file, kind="image"):
                return str(Path(tmp) / file["filename"])

            approved_sheets = [
                {
                    "slot": "image17", "kind": "image", "roles": ["identity: Mira"], "title": "Mira sheet",
                    "asset_key": "entity:e1:base", "file": {"type": "output", "subfolder": "", "filename": "char.png"},
                    "sha256": "sha_char",
                },
                {
                    "slot": "image18", "kind": "image", "roles": ["location: Library"], "title": "Library sheet",
                    "asset_key": "entity:e2:base", "file": {"type": "output", "subfolder": "", "filename": "loc.png"},
                    "sha256": "sha_loc",
                },
            ]

            with (
                mock.patch("h3_continuity.image_recipe._image_port", return_value=False),
                mock.patch("h3_continuity.reference_replacements.file_path", side_effect=fake_file_path),
                mock.patch("h3_continuity.stills.file_path", side_effect=fake_file_path),
                mock.patch("h3_continuity.reference_assets.require_ready"),
                mock.patch("h3_continuity.reference_assets.references", return_value=approved_sheets),
                mock.patch("h3_continuity.reference_assets.identity_slots", return_value=[]),
                mock.patch("h3_continuity.stills._pixel_references", return_value=[]),
            ):
                res = stills.prepare(body)

            self.assertTrue(res["ok"], res.get("error"))
            prov = res["provenance"]
            # Opening guide X must be omitted from pixel refs because approved Cast + Location sheets exist!
            self.assertEqual(prov["continuity"]["refs"], [])
            self.assertTrue(
                any(s.get("reason") == "omitted_same_clip_opening" for s in prov["continuity"]["skipped"]),
                prov["continuity"]["skipped"],
            )
            # Original prompt is preserved in provenance['prompt'], while effective_prompt projects end state Y!
            self.assertEqual(prov["prompt"], clip_prompt)
            self.assertIn("t = 4 seconds", prov["effective_prompt"])
            self.assertIn("open red ledger", prov["effective_prompt"])
            self.assertNotIn("Initial state:", prov["effective_prompt"])

            # Now test WITHOUT approved sheets -> X is kept as secondary continuity ref with temporal-delta clause!
            with (
                mock.patch("h3_continuity.image_recipe._image_port", return_value=False),
                mock.patch("h3_continuity.reference_replacements.file_path", side_effect=fake_file_path),
                mock.patch("h3_continuity.stills.file_path", side_effect=fake_file_path),
                mock.patch("h3_continuity.reference_assets.require_ready"),
                mock.patch("h3_continuity.reference_assets.references", return_value=[]),
                mock.patch("h3_continuity.reference_assets.identity_slots", return_value=[]),
                mock.patch("h3_continuity.stills._pixel_references", return_value=[]),
            ):
                res_no_sheets = stills.prepare(body)

            self.assertTrue(res_no_sheets["ok"], res_no_sheets.get("error"))
            prov2 = res_no_sheets["provenance"]
            self.assertEqual(len(prov2["continuity"]["refs"]), 1)
            self.assertEqual(prov2["continuity"]["refs"][0]["kind"], "guide")
            self.assertIn("FINAL frame 4 seconds later", prov2["effective_prompt"])
            self.assertIn("do NOT copy the opening pose", prov2["effective_prompt"])

    def test_first_and_manual_still_prompt_stay_verbatim_when_continuity_off(self):
        clip_prompt = "Wide shot of a harbor at dawn.\nEnd state: The fishing boat clears the breakwater."
        doc = _timeline_doc([
            {"id": "a", "frames": 96, "exact": True, "prompt": clip_prompt, "cut": True, "memory": "off"},
            {"id": "b", "frames": 73, "prompt": "Next.", "cut": True},
        ])
        doc_saved_off = _timeline_doc([
            {
                "id": "a", "frames": 96, "exact": True, "prompt": clip_prompt, "cut": True, "memory": "scene_tail",
                "previews": [{"target": {"kind": "last"}, "frame": 95, "still_continuity": "off"}],
            },
            {"id": "b", "frames": 73, "prompt": "Next.", "cut": True},
        ])
        with (
            mock.patch("h3_continuity.image_recipe._image_port", return_value=False),
            mock.patch("h3_continuity.reference_assets.require_ready"),
            mock.patch("h3_continuity.reference_assets.references", return_value=[]),
            mock.patch("h3_continuity.reference_assets.identity_slots", return_value=[]),
            mock.patch("h3_continuity.stills._pixel_references", return_value=[]),
        ):
            res_first = stills.prepare({
                "name": "seq", "timeline": json.dumps(doc), "box": "a", "target": {"kind": "first"},
                "prompt": clip_prompt, "continuity": "off",
                "workflow": {"api": self._workflow_api()}, "recipe": self._pixel_recipe(),
            })
            res_manual_last = stills.prepare({
                "name": "seq", "timeline": json.dumps(doc), "box": "a", "target": {"kind": "last"},
                "prompt": "Custom authored end still.", "continuity": "off",
                "workflow": {"api": self._workflow_api()}, "recipe": self._pixel_recipe(),
            })
            # Clip-fallback Last with explicit request continuity="off" stays strictly clip-verbatim-v1.
            res_fallback_last_off = stills.prepare({
                "name": "seq", "timeline": json.dumps(doc), "box": "a", "target": {"kind": "last"},
                "prompt": "", "continuity": "off",
                "workflow": {"api": self._workflow_api()}, "recipe": self._pixel_recipe(),
            })
            # Clip-fallback Last with saved preview still_continuity="off" also stays strictly clip-verbatim-v1.
            res_saved_last_off = stills.prepare({
                "name": "seq", "timeline": json.dumps(doc_saved_off), "box": "a", "target": {"kind": "last"},
                "prompt": "",
                "workflow": {"api": self._workflow_api()}, "recipe": self._pixel_recipe(),
            })
            # Default/auto cut Last (even with box.memory="off") STILL projects to end state!
            res_default_last_mem_off = stills.prepare({
                "name": "seq", "timeline": json.dumps(doc), "box": "a", "target": {"kind": "last"},
                "prompt": "",
                "workflow": {"api": self._workflow_api()}, "recipe": self._pixel_recipe(),
            })
        self.assertTrue(res_first["ok"], res_first.get("error"))
        self.assertEqual(res_first["provenance"]["effective_prompt"], clip_prompt)
        self.assertTrue(res_manual_last["ok"], res_manual_last.get("error"))
        self.assertEqual(res_manual_last["provenance"]["effective_prompt"], "Custom authored end still.")
        self.assertTrue(res_fallback_last_off["ok"], res_fallback_last_off.get("error"))
        self.assertEqual(res_fallback_last_off["provenance"]["effective_prompt"], clip_prompt)
        self.assertTrue(res_saved_last_off["ok"], res_saved_last_off.get("error"))
        self.assertEqual(res_saved_last_off["provenance"]["effective_prompt"], clip_prompt)
        self.assertTrue(res_default_last_mem_off["ok"], res_default_last_mem_off.get("error"))
        self.assertIn("t = 4 seconds", res_default_last_mem_off["provenance"]["effective_prompt"])
        self.assertIn("fishing boat clears the breakwater", res_default_last_mem_off["provenance"]["effective_prompt"])

    def test_image_recipe_never_promotes_same_clip_continuity_ahead_of_primary_refs(self):
        same_clip_ref = {
            "kind": "image",
            "video_memory": True,
            "roles": ["video continuity: opening frame of this clip (t=0s)"],
            "title": "Clip 1 · opening frame",
            "continuity_source": {"same_clip": True, "same_clip_opening": True, "kind": "guide", "box": 0, "clip": 1, "frame": 0},
            "file": _guide_file("open.png"),
            "sha256": "sha_open",
        }
        cast_ref = {
            "kind": "image",
            "slot": "image17",
            "roles": ["identity: Mira"],
            "title": "Mira sheet",
            "file": _guide_file("mira.png"),
            "sha256": "sha_mira",
        }
        loc_ref = {
            "kind": "image",
            "slot": "image18",
            "roles": ["location: Library"],
            "title": "Library sheet",
            "file": _guide_file("lib.png"),
            "sha256": "sha_lib",
        }
        with mock.patch("h3_continuity.image_recipe._image_port", return_value=False):
            prepared = image_recipe.prepare(
                self._pixel_recipe(),
                {"api": self._workflow_api()},
                {"box": "a", "target": {"kind": "last"}, "prompt": "Mira at the reading table.", "seed": 7},
                [same_clip_ref, cast_ref, loc_ref],
            )
        refs_out = prepared["provenance"]["references"]
        self.assertEqual([r["title"] for r in refs_out], ["Library sheet", "Mira sheet", "Clip 1 · opening frame"])
        self.assertEqual(refs_out[-1]["label"], "<Picture 3>")

        # Defense-in-depth: even if a same_clip continuity source has kind='video_frame', it must NEVER become <Picture 1>.
        same_clip_video_ref = {
            **same_clip_ref,
            "continuity_source": {"same_clip": True, "kind": "video_frame", "scope": "full", "box": 0, "clip": 1, "frame": 0},
        }
        with mock.patch("h3_continuity.image_recipe._image_port", return_value=False):
            prepared2 = image_recipe.prepare(
                self._pixel_recipe(),
                {"api": self._workflow_api()},
                {"box": "a", "target": {"kind": "last"}, "prompt": "Mira at the reading table.", "seed": 8},
                [same_clip_video_ref, cast_ref, loc_ref],
            )
        refs_out2 = prepared2["provenance"]["references"]
        self.assertEqual([r["title"] for r in refs_out2], ["Library sheet", "Mira sheet", "Clip 1 · opening frame"])
        self.assertEqual(refs_out2[-1]["label"], "<Picture 3>")

    def test_vl_continuity_time_invariant_prompt_and_separate_cache_key(self):
        user_last = image_descriptions._continuity_user_prompt(
            "full",
            1,
            target_preamble="Mira reaches the rooftop railing.",
            target_kind="last",
            duration_s=5.0,
            same_clip_opening=True,
        )
        self.assertIn("5-second clip", user_last)
        self.assertIn("FINAL frame", user_last)
        self.assertIn("ONLY TIME-INVARIANT", user_last)
        self.assertIn("STRICTLY OMIT", user_last)

        user_first = image_descriptions._continuity_user_prompt(
            "full",
            1,
            target_preamble="Mira enters.",
            target_kind="first",
        )
        self.assertNotIn("ONLY TIME-INVARIANT", user_first)

        # Verify describe_continuity uses distinct cache keys for First vs Last time-invariant
        wf = {
            "timeline_node": "1",
            "api": {
                "1": {"class_type": "H3C_Timeline", "inputs": {"story": ["2", 0]}},
                "2": {
                    "class_type": "H3C_Story",
                    "inputs": {
                        "base_url": "http://127.0.0.1:1234/v1",
                        "model": "",
                        "vision_base_url": "",
                        "vision_model": "qwen-vl",
                        "pictures": True,
                        "free_vram": True,
                        "thinking": "off",
                    },
                },
            },
        }
        cache_state = {}
        png = _png_bytes()

        @asynccontextmanager
        async def fake_gpu_turn(candidates, free_vram):
            yield True

        async def fake_complete(url, model, messages, **kwargs):
            return '{"continuity_facts": "Green wool coat, warm tungsten lamps.", "conflicting_phrases": []}'

        with (
            mock.patch.object(image_descriptions, "local_vision_models", return_value=[]),
            mock.patch.object(image_descriptions, "gpu_turn", side_effect=fake_gpu_turn),
            mock.patch.object(image_descriptions.llm, "complete", side_effect=fake_complete),
            mock.patch.object(story_writer.WRITER_JOBS, "busy", return_value=None),
        ):
            asyncio.run(image_descriptions.describe_continuity(
                [{"kind": "guide", "scope": "full", "same_clip": True, "same_clip_opening": True}],
                None,
                wf,
                state=cache_state,
                extract_fn=lambda s, f: png,
                target_prompt="Mira sits at desk.",
                target_kind="last",
                duration_s=4.0,
            ))
            asyncio.run(image_descriptions.describe_continuity(
                [{"kind": "guide", "scope": "full"}],
                None,
                wf,
                state=cache_state,
                extract_fn=lambda s, f: png,
                target_prompt="Mira sits at desk.",
                target_kind="first",
            ))
        self.assertEqual(len(cache_state), 2)
        self.assertTrue(any(":last_time_invariant" in k for k in cache_state))
        self.assertTrue(any(":last_time_invariant" not in k for k in cache_state))


class StillPromptPreparationAndStoryWriterTest(unittest.TestCase):
    def test_plan_omits_continuous_last_and_populates_cut_last_end_state(self):
        doc = _timeline_doc([
            {
                "id": "a", "frames": 90, "cut": True,
                "prompt": "Initial state: Mira stands at the door.\nEnd state: Mira crosses to the window.",
                "ending_summary": "Mira looks out through the rain-streaked window.",
            },
            {
                "id": "b", "frames": 96, "exact": True, "cut": False,
                "prompt": "Initial state: Mira turns from the window.\nEnd state: Mira picks up the brass phone.",
                "ending_summary": "Mira holds the brass phone to her ear.",
            },
            {
                "id": "c", "frames": 73, "cut": True,
                "prompt": "Close-up of the deserted street outside.",
            },
        ])
        planned = still_prompt_preparation.plan(doc)
        ids = [row["id"] for row in planned["prompts"]]
        # a:last is NOT emitted because b continues a!
        self.assertNotIn("a:last", ids)
        self.assertIn("a:first", ids)
        self.assertIn("b:first", ids)
        self.assertIn("b:last", ids)
        self.assertIn("c:first", ids)
        self.assertIn("c:last", ids)

        by_id = {row["id"]: row for row in planned["prompts"]}
        # b:first owns the continuous boundary and carries a's predecessor_ending.
        b_first = by_id["b:first"]
        self.assertEqual(b_first["members"], [{"box": "b", "target": {"kind": "first"}}])
        pred = b_first["contexts"][0]["predecessor_ending"]
        self.assertEqual(pred["box"], "a")
        self.assertEqual(pred["duration_seconds"], 3.8)
        self.assertEqual(pred["ending_summary"], "Mira looks out through the rain-streaked window.")
        self.assertIn("crosses to the window", pred["end_state"])

        # b:last precedes a cut -> has next_boundary='cut', duration_seconds, ending_summary, end_state.
        b_last_ctx = by_id["b:last"]["contexts"][0]
        self.assertEqual(b_last_ctx["next_boundary"], "cut")
        self.assertEqual(b_last_ctx["duration_seconds"], 4.0)
        self.assertEqual(b_last_ctx["ending_summary"], "Mira holds the brass phone to her ear.")
        self.assertIn("brass phone", b_last_ctx["end_state"])

        # c:last is final clip -> next_boundary='end'.
        self.assertEqual(by_id["c:last"]["contexts"][0]["next_boundary"], "end")

        # validate() remains backward-compatible with legacy 2-member shared continuous records!
        legacy = {
            "version": 1,
            "instructions": still_prompt_preparation.DEFAULT_INSTRUCTIONS,
            "source": planned["source"],
            "prompts": [
                {
                    "id": "a:last",
                    "members": [{"box": "a", "target": {"kind": "last"}}, {"box": "b", "target": {"kind": "first"}}],
                    "prompt": "Legacy shared boundary still.",
                    "components": {k: "Detail." for k in still_prompt_preparation.COMPONENTS},
                    "issues": [],
                }
            ],
        }
        validated = still_prompt_preparation.validate(legacy)
        self.assertEqual(len(validated["prompts"]), 1)

    def test_instructions_guidance_and_clean_fx_lint(self):
        self.assertEqual(validate.lint_screen_fx(still_prompt_preparation.DEFAULT_INSTRUCTIONS), [])
        self.assertIn("duration_seconds", still_prompt_preparation.DEFAULT_INSTRUCTIONS)
        self.assertIn("ending_summary", still_prompt_preparation.DEFAULT_INSTRUCTIONS)
        self.assertIn("predecessor_ending", still_prompt_preparation.DEFAULT_INSTRUCTIONS)
        self.assertIn("ending_summary", story_writer.STRUCTURED_PROMPT_INSTRUCTIONS)
        self.assertIn("t = duration", story_writer.STRUCTURED_PROMPT_INSTRUCTIONS)


if __name__ == "__main__":
    unittest.main()
