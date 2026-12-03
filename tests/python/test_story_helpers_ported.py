"""Phase A Task 5 (HS5): Thin H3C_Story shim, ported coupled AI helpers, and timeline.py source guard."""

import asyncio
import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import numpy as np
from PIL import Image

from tests.continuity_support import enable_comfy_cpu

enable_comfy_cpu()

from h3_continuity import (  # noqa: E402
    box_checks,
    image_descriptions,
    llm,
    nodes,
    project_store,
    still_prompt_preparation,
    store,
    story_backend,
    story_check,
    story_node,
    story_templates,
    timeline as rules,
)


def _write_png(path: str, color=(120, 140, 160), size=(32, 32)) -> str:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    Image.new("RGB", size, color).save(path, "PNG")
    return path


class LegacyStoryShimTest(unittest.TestCase):
    def test_legacy_h3c_story_shim_extracts_inputs_and_descriptions(self):
        # UI workflow format with H3C_Story linked to H3C_Timeline
        idea_images = [{"file": {"filename": "mood.png", "subfolder": "h3_ideas", "type": "input"}}]
        legacy_state = {
            "title": "Harbor Nocturne",
            "timeline": "2",
            "sheet": "Keep the raincoat wet and navy blue.",
            "outline": [
                {"box": "b1", "beat": "Elena steps onto the pier in drizzle."},
                {"box": "b2", "beat": "She spots the lantern bobbing near the boat."},
            ],
        }
        ui_workflow = {
            "nodes": [
                {
                    "id": 1,
                    "type": "H3C_Story",
                    "inputs": [
                        {"name": "idea", "widget": {"name": "idea"}},
                        {"name": "guide", "link": 10},
                        {"name": "descriptions.audio1", "widget": {"name": "descriptions.audio1"}},
                        {"name": "descriptions.video1", "widget": {"name": "descriptions.video1"}},
                        {"name": "descriptions.video_audio1", "widget": {"name": "descriptions.video_audio1"}},
                        {"name": "base_url", "widget": {"name": "base_url"}},
                        {"name": "model", "widget": {"name": "model"}},
                        {"name": "pictures", "widget": {"name": "pictures"}},
                        {"name": "scope", "widget": {"name": "scope"}},
                        {"name": "state", "widget": {"name": "state"}},
                        {"name": "template", "widget": {"name": "template"}},
                        {"name": "idea_images", "widget": {"name": "idea_images"}},
                    ],
                    "widgets_values_named": {
                        "idea": "A lighthouse keeper tracks a phantom vessel.",
                        "descriptions.audio1": "Low foghorn and distant harbor bells.",
                        "descriptions.video1": "Gentle ocean swell rolling against wooden pilings.",
                        "descriptions.video_audio1": "Creaking ropes and water slapping the hull.",
                        "base_url": "http://localhost:1234/v1",
                        "model": "qwen3-vl-8b",
                        "pictures": True,
                        "scope": "empty boxes",
                        "state": json.dumps(legacy_state),
                        "template": "example:music-video.md",
                        "idea_images": json.dumps(idea_images),
                    },
                },
                {
                    "id": 2,
                    "type": "H3C_Timeline",
                    "inputs": [
                        {"name": "story", "link": 11},
                    ],
                },
                {
                    "id": 3,
                    "type": "PrimitiveStringMultiline",
                    "widgets_values": ["Keep camera handheld and natural overcast light."],
                },
            ],
            "links": [
                [10, 3, 0, 1, 1, "STRING"],
                [11, 1, 0, 2, 0, "H3C_STORY"],
            ],
        }

        extracted = story_node.extract_legacy_story(ui_workflow, timeline_id="2")
        self.assertEqual(extracted["story"]["title"], "Harbor Nocturne")
        self.assertEqual(extracted["story"]["premise"], "A lighthouse keeper tracks a phantom vessel.")
        self.assertEqual(extracted["story"]["rules"], "Keep camera handheld and natural overcast light.")
        self.assertEqual(extracted["story"]["template"], "example:music-video.md")
        self.assertEqual(extracted["story"]["idea_images"], idea_images)
        self.assertEqual(extracted["story"]["continuity_notes"], "Keep the raincoat wet and navy blue.")
        self.assertEqual(extracted["reference_descriptions"]["audio1"]["text"], "Low foghorn and distant harbor bells.")
        self.assertEqual(
            extracted["reference_descriptions"]["video1"]["text"],
            "Gentle ocean swell rolling against wooden pilings.",
        )
        self.assertEqual(
            extracted["reference_descriptions"]["video_audio1"]["text"],
            "Creaking ropes and water slapping the hull.",
        )
        self.assertEqual(extracted["beats"]["b1"], "Elena steps onto the pier in drizzle.")
        self.assertEqual(extracted["beats"]["b2"], "She spots the lantern bobbing near the boat.")
        self.assertEqual(extracted["ai_settings"]["base_url"], "http://localhost:1234/v1")
        self.assertEqual(extracted["ai_settings"]["model"], "qwen3-vl-8b")

        # API prompt format also works identically
        api_workflow = {
            "1": {
                "class_type": "H3C_Story",
                "inputs": {
                    "idea": "API premise",
                    "guide": "API rules",
                    "idea_images": json.dumps(idea_images),
                    "descriptions": {"audio1": "Warm cello drone"},
                    "base_url": "https://api.example.com/v1",
                    "model": "gpt-4o",
                    "template": "example:music-video.md",
                    "state": json.dumps(legacy_state),
                },
            },
            "2": {
                "class_type": "H3C_Timeline",
                "inputs": {"story": ["1", 0]},
            },
        }
        api_extracted = story_node.extract_legacy_story(api_workflow, timeline_id="2")
        self.assertEqual(api_extracted["story"]["premise"], "API premise")
        self.assertEqual(api_extracted["story"]["rules"], "API rules")
        self.assertEqual(api_extracted["reference_descriptions"]["audio1"]["text"], "Warm cello drone")

        # Migrated audio/video reference_descriptions must parse cleanly in timeline.parse()
        tl_doc = {
            "version": 1,
            "prompt": "",
            "story": extracted["story"],
            "reference_descriptions": extracted["reference_descriptions"],
            "boxes": [{"id": "b1", "frames": 48, "prompt": "Elena on the pier.", "seed": 1}],
        }
        parsed = rules.parse(json.dumps(tl_doc))
        self.assertEqual(parsed.reference_descriptions["audio1"]["text"], "Low foghorn and distant harbor bells.")

        # Deprecated pass-through node schema & execute remain intact
        schema = story_node.H3C_Story.define_schema()
        self.assertIn("deprecated", schema.description.lower())
        out = story_node.H3C_Story.execute("", "", "", True, "empty boxes", "{}")
        self.assertEqual(out.result, (None,))

    def test_story_templates_load_prompt_block_single_block_without_bible_branching(self):
        block = story_templates.load_prompt_block("example:music-video.md")
        self.assertTrue(block.startswith("Template:"))
        self.assertEqual(story_templates.plan_rule(True), story_templates.plan_rule(False))
        self.assertEqual(story_templates.write_rule(True), story_templates.write_rule(False))

    def test_extract_legacy_story_positional_widgets_values_fallback(self):
        legacy_state = {"title": "Positional Film", "outline": [{"box": "b1", "beat": "Walk through fog."}]}
        ui_workflow = {
            "nodes": [
                {
                    "id": 7,
                    "type": "H3C_Story",
                    "inputs": [],
                    "widgets_values": [
                        "Positional premise",        # idea
                        "http://localhost:8080/v1",  # base_url
                        "local-vl",                  # model
                        True,                        # pictures
                        "empty boxes",               # scope
                        json.dumps(legacy_state),    # state
                        True,                        # free_vram
                        0,                           # total_seconds
                        "low",                       # thinking
                        "fast",                      # writing_mode
                        "",                          # vision_base_url
                        "",                          # vision_model
                        "example:music-video.md",    # template
                        "same as boxes",             # story_thinking
                        json.dumps([{"file": {"filename": "ref.png", "subfolder": "", "type": "input"}}]),
                    ],
                },
                {"id": 8, "type": "H3C_Timeline", "inputs": [{"name": "story", "link": 1}]},
            ],
            "links": [[1, 7, 0, 8, 0, "H3C_STORY"]],
        }
        extracted = story_node.extract_legacy_story(ui_workflow, timeline_id="8")
        self.assertEqual(extracted["story"]["premise"], "Positional premise")
        self.assertEqual(extracted["story"]["title"], "Positional Film")
        self.assertEqual(extracted["story"]["template"], "example:music-video.md")
        self.assertEqual(extracted["beats"]["b1"], "Walk through fog.")
        self.assertEqual(extracted["ai_settings"]["model"], "local-vl")


class StillPromptPreparationPortedTest(unittest.TestCase):
    def test_still_prompt_preparation_works_via_generate_text_without_story_node_or_box_source(self):
        document = {
            "version": 1,
            "prompt": "Naturalistic 35mm cinematography.",
            "bible": {
                "entities": [
                    {
                        "id": "e1",
                        "kind": "character",
                        "name": "Elena",
                        "description": "Woman in a weathered navy raincoat",
                        "pictures": ["image1"],
                        "looks": [],
                    }
                ]
            },
            "boxes": [
                {
                    "id": "b1",
                    "frames": 48,
                    "prompt": "Elena steps onto the wooden pier holding a brass lantern.",
                    "beat": "Elena arrives at the pier looking for the boat.",
                    "ending_summary": "Elena stands at the pier edge holding the lantern high.",
                    "schedule": {"entities": ["e1"], "place": None},
                    "seed": 11,
                }
            ],
        }
        # Snapshot has ONLY H3C_Timeline + TextGenerateV2 — NO H3C_Story node at all!
        snapshot = {
            "10": {
                "class_type": "TextGenerateV2",
                "inputs": {"prompt": "", "max_length": 512},
            },
            "20": {
                "class_type": "H3C_Timeline",
                "inputs": {
                    "name": "pier-seq",
                    "context_frames": 39,
                    "timeline": json.dumps(document),
                    "text_generator": ["10", 0],
                },
            },
        }
        ctx, prepared = still_prompt_preparation.read({"prompt": snapshot, "timeline_id": "20"})
        self.assertEqual(ctx.timeline_id, "20")
        self.assertGreaterEqual(len(prepared["prompts"]), 1)
        # Ensure beat flows into prepared context without requiring box.source
        first_ctx = prepared["prompts"][0]["contexts"][0]
        self.assertEqual(first_ctx["beat"], "Elena arrives at the pier looking for the boat.")
        self.assertEqual([e["name"] for e in first_ctx["entities"]], ["Elena"])

        rows = [
            {
                "id": row["id"],
                "members": row["members"],
                "prompt": "Elena in a navy raincoat stands on a wet wooden pier holding a brass lantern (@image1).",
                "components": {key: "Concrete visible detail." for key in still_prompt_preparation.COMPONENTS},
                "issues": [],
            }
            for row in prepared["prompts"]
        ]
        # Return fenced JSON with an extra key to also confirm lenient parsing
        fake_reply = "```json\n" + json.dumps({"prompts": rows, "extra_note": "ignored"}) + "\n```"

        mock_gen = mock.AsyncMock(return_value=fake_reply)
        job = SimpleNamespace(still_plan=prepared, report=mock.Mock(), ctx=ctx, notes=[])
        with mock.patch.object(story_backend, "generate_text", mock_gen):
            result = asyncio.run(still_prompt_preparation.convert(job, ctx))

        self.assertEqual(mock_gen.await_count, 1)
        call_kwargs = mock_gen.call_args.kwargs
        self.assertEqual(call_kwargs["timeline_id"], "20")
        self.assertEqual(call_kwargs["snapshot"], snapshot)
        self.assertGreaterEqual(call_kwargs["min_max_length"], 2048)
        self.assertEqual(len(result["prompts"]), len(prepared["prompts"]))
        self.assertIn("brass lantern", result["prompts"][0]["prompt"])

    def test_still_prompt_preparation_handles_linked_context_frames_and_min_max_length(self):
        document = {
            "version": 1,
            "prompt": "Rainy city night.",
            "boxes": [
                {"id": f"b{i}", "frames": 48, "prompt": f"Shot {i} in the rain.", "seed": i}
                for i in range(1, 5)
            ],
        }
        # context_frames is linked (["99", 0]) instead of an int literal
        snapshot = {
            "10": {"class_type": "TextGenerateV2", "inputs": {"prompt": "", "max_length": 512}},
            "20": {
                "class_type": "H3C_Timeline",
                "inputs": {
                    "name": "rain-seq",
                    "context_frames": ["99", 0],
                    "timeline": json.dumps(document),
                    "text_generator": ["10", 0],
                },
            },
        }
        ctx, prepared = still_prompt_preparation.read({"prompt": snapshot, "timeline_id": "20", "context_frames": 39})
        self.assertEqual(ctx.context_frames, 39)
        rows = [
            {
                "id": row["id"],
                "members": row["members"],
                "prompt": "Rainy city night scene.",
                "components": {key: "Detail." for key in still_prompt_preparation.COMPONENTS},
                "issues": [],
            }
            for row in prepared["prompts"]
        ]
        mock_gen = mock.AsyncMock(return_value=json.dumps({"prompts": rows}))
        job = SimpleNamespace(still_plan=prepared, report=mock.Mock(), ctx=ctx, notes=[])
        with mock.patch.object(story_backend, "generate_text", mock_gen):
            asyncio.run(still_prompt_preparation.convert(job, ctx))
        expected_min = max(2048, len(prepared["prompts"]) * 350)
        self.assertEqual(mock_gen.call_args.kwargs["min_max_length"], expected_min)


class ImageDescriptionsPortedTest(unittest.TestCase):
    def test_image_descriptions_uses_dual_backend_and_h3c_projects_cache(self):
        with tempfile.TemporaryDirectory() as tmp:
            input_dir = os.path.join(tmp, "input")
            projects_dir = os.path.join(tmp, "h3c_projects")
            os.makedirs(projects_dir, exist_ok=True)
            img_path = _write_png(os.path.join(input_dir, "portrait.png"), color=(200, 120, 80))

            snapshot = {
                "10": {"class_type": "TextGenerateV2", "inputs": {"prompt": ""}},
                "20": {"class_type": "H3C_Timeline", "inputs": {"text_generator": ["10", 0]}},
            }
            body = {
                "action": "resolve",
                "file": {"filename": "portrait.png", "subfolder": "", "type": "input"},
                "prompt": snapshot,
                "timeline_id": "20",
            }
            mock_gen = mock.AsyncMock(return_value="<think>analyzing face</think>Young woman, auburn hair, green eyes, freckles.")

            with mock.patch.object(project_store, "projects_root", return_value=projects_dir), \
                 mock.patch("folder_paths.get_directory_by_type", side_effect=lambda kind: input_dir if kind == "input" else tmp), \
                 mock.patch.object(story_backend, "generate_text", mock_gen):
                first = asyncio.run(image_descriptions.handle(body))
                self.assertTrue(first["ok"])
                self.assertEqual(first["description"]["text"], "Young woman, auburn hair, green eyes, freckles.")
                self.assertEqual(mock_gen.await_count, 1)

                # Cache must live inside studio.sqlite3 studio_settings['image_descriptions']
                from h3_continuity import studio_db
                cached_json = studio_db.setting_get("image_descriptions")
                self.assertIsInstance(cached_json, dict)
                self.assertTrue(any(
                    v.get("text") == "Young woman, auburn hair, green eyes, freckles."
                    for v in (cached_json.get("items") or {}).values()
                ))
                self.assertFalse((Path(projects_dir) / "_image_descriptions.json").exists())

                # Second resolve must hit cache without calling generate_text again
                second = asyncio.run(image_descriptions.handle(body))
                self.assertTrue(second["ok"])
                self.assertEqual(second["description"]["text"], "Young woman, auburn hair, green eyes, freckles.")
                self.assertEqual(mock_gen.await_count, 1)

    def test_image_descriptions_refuses_non_vision_backend_without_poisoning_cache(self):
        with tempfile.TemporaryDirectory() as tmp:
            input_dir = os.path.join(tmp, "input")
            projects_dir = os.path.join(tmp, "h3c_projects")
            os.makedirs(projects_dir, exist_ok=True)
            _write_png(os.path.join(input_dir, "char.png"), color=(80, 160, 200))

            # 1) Text-only wired ComfyUI node (supports_images=False) must NOT call generate_text or cache
            text_only_snapshot = {
                "10": {"class_type": "CustomTextOnlyNode", "inputs": {"prompt": ""}},
                "20": {"class_type": "H3C_Timeline", "inputs": {"text_generator": ["10", 0]}},
            }
            body_comfy = {
                "action": "resolve",
                "file": {"filename": "char.png", "subfolder": "", "type": "input"},
                "prompt": text_only_snapshot,
                "timeline_id": "20",
            }
            mock_gen = mock.AsyncMock(return_value="Hallucinated description")
            with mock.patch.object(project_store, "projects_root", return_value=projects_dir), \
                 mock.patch("folder_paths.get_directory_by_type", side_effect=lambda kind: input_dir if kind == "input" else tmp), \
                 mock.patch.object(story_backend, "generate_text", mock_gen):
                res = asyncio.run(image_descriptions.handle(body_comfy))
                self.assertTrue(res["ok"])
                self.assertEqual(res["description"]["format"], "binding")
                self.assertEqual(res["description"]["text"], "")
                self.assertEqual(mock_gen.await_count, 0)
                from h3_continuity import studio_db
                self.assertIsNone(studio_db.setting_get("image_descriptions"))
                self.assertFalse((Path(projects_dir) / "_image_descriptions.json").exists())

            # 2) HTTP text-only model returning refuses_pictures=True must NOT retry text-only or cache
            body_http = {
                "action": "resolve",
                "file": {"filename": "char.png", "subfolder": "", "type": "input"},
                "settings": {"base_url": "https://api.example.com/v1", "model": "text-only-llm", "preferred_backend": "http"},
            }
            complete_mock = mock.AsyncMock(
                side_effect=llm.ChatError("Model does not support image inputs.", refuses_pictures=True, reached=True)
            )
            with mock.patch.object(project_store, "projects_root", return_value=projects_dir), \
                 mock.patch("folder_paths.get_directory_by_type", side_effect=lambda kind: input_dir if kind == "input" else tmp), \
                 mock.patch("h3_continuity.story_keys.key_for", return_value="sk-test"), \
                 mock.patch("h3_continuity.story_vram.on_this_pc", return_value=False), \
                 mock.patch.object(llm, "complete", complete_mock):
                res_http = asyncio.run(image_descriptions.handle(body_http))
                self.assertTrue(res_http["ok"])
                self.assertEqual(res_http["description"]["format"], "binding")
                self.assertEqual(res_http["description"]["text"], "")
                # Must fail fast on the single vision attempt — never retry without pictures!
                self.assertEqual(complete_mock.await_count, 1)
                from h3_continuity import studio_db
                self.assertIsNone(studio_db.setting_get("image_descriptions"))
                self.assertFalse((Path(projects_dir) / "_image_descriptions.json").exists())


class StoryCheckPortedTest(unittest.TestCase):
    def test_story_check_uses_dual_backend_and_lenient_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            seq_root = os.path.join(tmp, "sequences")
            folder = store.sequence_dir(seq_root, "check-seq")
            os.makedirs(folder, exist_ok=True)
            manifest = store.empty_manifest("check-seq")
            entry = {
                "index": 1,
                "stem": "seg_0001",
                "created": "2026-11-29T00:00:01Z",
                "context_frames": 0,
                "played": 16,
                "video": {"file": "seg_0001.mp4", "fps": 24, "frames": 16},
                "timeline": {"box": "b1"},
            }
            manifest["segments"].append(entry)
            store.write_manifest(folder, manifest)

            tl_doc = {
                "version": 1,
                "prompt": "Warm dusk lighting.",
                "bible": {
                    "entities": [
                        {
                            "id": "e1",
                            "kind": "character",
                            "name": "Elena",
                            "description": "Navy raincoat",
                            "pictures": [],
                            "looks": [],
                        }
                    ]
                },
                "boxes": [
                    {
                        "id": "b1",
                        "frames": 16,
                        "prompt": "Elena walks along the pier.",
                        "ending_summary": "Elena pauses under the pier lamp.",
                        "schedule": {"entities": ["e1"], "place": None},
                        "seed": 5,
                    }
                ],
            }
            # NO H3C_Story node — only H3C_Timeline + TextGenerateV2
            snapshot = {
                "10": {"class_type": "TextGenerateV2", "inputs": {"prompt": ""}},
                "20": {
                    "class_type": "H3C_Timeline",
                    "inputs": {
                        "name": "check-seq",
                        "timeline": json.dumps(tl_doc),
                        "text_generator": ["10", 0],
                    },
                },
            }

            frame = np.full((64, 64, 3), 120, dtype=np.uint8)
            fenced_reply = (
                "<think>Checking coat color</think>\n"
                "```json\n"
                + json.dumps({
                    "problems": [
                        {
                            "about": "e1",
                            "what": "Elena's raincoat changed from navy to bright yellow.",
                            "shot": 0,
                            "severity": "high",
                        }
                    ],
                    "overall_notes": "One clear costume drift.",
                })
                + "\n```"
            )

            async def fake_watch(_job):
                await asyncio.sleep(3600)

            mock_gen = mock.AsyncMock(return_value=fenced_reply)
            fake_jobs = SimpleNamespace(
                comfy=SimpleNamespace(busy=lambda: False, ahead=lambda _pid: None),
                watch=fake_watch,
            )

            with mock.patch.object(nodes, "sequences_root", return_value=seq_root), \
                 mock.patch.object(story_backend, "generate_text", mock_gen), \
                 mock.patch("h3_continuity.check_frames.read", return_value=[frame, frame]), \
                 mock.patch.object(story_check, "_holds", return_value=[]), \
                 mock.patch.object(story_check, "_continuity_metrics", return_value={"vignette": 0.0, "crackle": 0.0, "warnings": []}):
                ctx = story_check.read(snapshot, boxes=["b1"], timeline_id="20")
                self.assertEqual(ctx.timeline_id, "20")
                self.assertTrue(bool(ctx.vision_model))
                job = story_check.CheckJob(ctx)
                asyncio.run(story_check.run(fake_jobs, job))

            self.assertEqual(job.state, "done")
            self.assertEqual(mock_gen.await_count, 1)
            saved_checks = box_checks.load(folder)
            self.assertIn("b1", saved_checks)
            self.assertEqual(len(saved_checks["b1"]["problems"]), 1)
            self.assertEqual(saved_checks["b1"]["problems"][0]["about"], "e1")
            self.assertIn("raincoat", saved_checks["b1"]["problems"][0]["what"])


class TimelinePlanBoxGuardTest(unittest.TestCase):
    def test_plan_box_guards_non_dict_source(self):
        tl = rules.parse(json.dumps({
            "version": 1,
            "prompt": "",
            "boxes": [{"id": "b1", "frames": 48, "prompt": "A quiet street at dawn.", "seed": 1}],
        }))
        # Simulate corrupted/non-dict legacy source field in timeline.story
        tl.story = [{"id": "b1", "source": "unexpected-string"}]
        plan = rules.plan_box(tl, 0, 39, True, 832, 480, 512, {}, {})
        self.assertEqual(plan.box.id, "b1")


if __name__ == "__main__":
    unittest.main()
