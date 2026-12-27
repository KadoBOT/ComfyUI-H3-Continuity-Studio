"""Tests for HS3: living per-clip beats, non-destructive ripple, simplified AI Story writer, and HTTP routes."""

import asyncio
import copy
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests.continuity_support import enable_comfy_cpu

enable_comfy_cpu()

import folder_paths  # noqa: E402
from h3_continuity import (  # noqa: E402
    llm,
    nodes,
    project_store,
    routes,
    store,
    story_backend,
    story_templates,
    story_writer,
    timeline as rules,
)


class _FakeRequest:
    def __init__(self, body=None, query=None):
        self._body = body
        self.query = query or {}

    async def json(self):
        if self._body is None:
            raise ValueError("no json")
        return self._body


def _base_timeline(boxes, *, story=None, bible=None, prompt=""):
    tl = {
        "version": 1,
        "prompt": prompt,
        "boxes": boxes,
    }
    if story is not None:
        tl["story"] = story
    if bible is not None:
        tl["bible"] = bible
    return tl


class StoryWriterTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="h3c-story-writer-")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.user_dir = self.root / "user"
        self.system_dir = self.user_dir / "__system"
        self.output_dir = self.root / "output"
        for d in (self.system_dir, self.output_dir):
            d.mkdir(parents=True, exist_ok=True)
        self.addCleanup(mock.patch.stopall)
        mock.patch.object(
            folder_paths,
            "get_system_user_directory",
            side_effect=lambda name="system": str(self.system_dir / name),
        ).start()
        mock.patch.object(folder_paths, "get_user_directory", return_value=str(self.user_dir)).start()
        mock.patch.object(folder_paths, "get_output_directory", return_value=str(self.output_dir)).start()
        story_writer.WRITER_JOBS.jobs.clear()

    def test_writer_falls_back_on_provider_refusal_and_prose_retry(self):
        # Part 1: Prose retry fallback — malformed non-JSON twice -> retries exactly once with seed_offset=1
        # and accepts the clean prose directly as prompt without raising.
        calls = []

        async def fake_generate_text(system, user, images=(), **kwargs):
            calls.append({"system": system, "user": user, "kwargs": kwargs})
            return "<think>reasoning</think>\nWide shot of Elena on the porch, warm lamp light."

        tl = _base_timeline(
            [{"id": "b1", "frames": 107, "prompt": "", "seed": 1, "cut": False, "first": "", "last": "",
              "beat": "Elena steps out onto the porch at dusk."}],
            story={"title": "Porch Light", "premise": "Elena waits for news.", "rules": "Keep it quiet.",
                   "template": "", "idea_images": [], "continuity_notes": ""},
        )

        with mock.patch.object(story_backend, "generate_text", side_effect=fake_generate_text):
            result = asyncio.run(story_writer.expand_clip(tl, "b1", backend_ctx={}))

        self.assertEqual(len(calls), 2, "Must retry exactly once on non-JSON reply")
        self.assertEqual(calls[0]["kwargs"].get("seed_offset", 0), 0)
        self.assertEqual(calls[1]["kwargs"].get("seed_offset"), 1)
        self.assertFalse(result["skipped"])
        self.assertTrue(result["used_prose_fallback"])
        self.assertEqual(result["prompt"], "Wide shot of Elena on the porch, warm lamp light.")
        self.assertEqual(result["timeline"]["boxes"][0]["prompt"], "Wide shot of Elena on the porch, warm lamp light.")
        self.assertEqual(result["timeline"]["boxes"][0]["prompt_origin"], "ai")
        self.assertFalse(result["timeline"]["boxes"][0]["story_outdated"])

        # Part 2: HTTP provider refuses json_schema & reasoning_effort -> story_backend drops refused params
        # and returns clean JSON which expand_clip parses cleanly.
        http_calls = []

        async def fake_complete(base_url, model, messages, **kwargs):
            http_calls.append(kwargs)
            if len(http_calls) == 1:
                raise llm.ChatError("json_schema unsupported", refuses_format=True)
            if len(http_calls) == 2:
                raise llm.ChatError("reasoning_effort unsupported", refuses_thinking=True)
            return json.dumps({
                "prompt": "Medium shot of Elena leaning on the wooden rail in warm porch light.",
                "ending_summary": "Elena faces the dark road from the porch rail.",
                "cast": ["Elena"],
                "place": "Porch",
                "sound_note": "Crickets in the yard.",
            })

        http_settings = {
            "base_url": "https://api.example.com/v1",
            "model": "test-model",
            "pictures": False,
            "thinking": "medium",
            "preferred_backend": "http",
        }
        with mock.patch.object(llm, "complete", side_effect=fake_complete):
            res2 = asyncio.run(story_writer.expand_clip(tl, "b1", backend_ctx={"settings": http_settings}))

        self.assertEqual(len(http_calls), 3)
        self.assertIsNotNone(http_calls[0]["reply_format"])
        self.assertIsNone(http_calls[1]["reply_format"])
        self.assertIsNone(http_calls[2]["thinking"])
        self.assertIn("Elena leaning on the wooden rail", res2["prompt"])
        self.assertEqual(res2["ending_summary"], "Elena faces the dark road from the porch rail.")

    def test_writer_strips_unknown_mentions_and_caps_ref_slots_without_failing(self):
        # Reply mentions unknown @image99 AND 11 valid image slots (@image1..@image11) plus dialogue <d>.
        raw_prompt = (
            "Elena (@image1, @image99) walks past props "
            "@image2 @image3 @image4 @image5 @image6 @image7 @image8 @image9 @image10 @image11 "
            "and says <d>[English] Everything is ready.</d>"
        )

        async def fake_generate_text(system, user, images=(), **kwargs):
            return json.dumps({
                "prompt": raw_prompt,
                "ending_summary": "Elena stands by the door.",
                "cast": ["Elena"],
                "place": "Hallway",
                "sound_note": "",
            })

        tl = _base_timeline(
            [{"id": "b1", "frames": 107, "prompt": "", "seed": 2, "cut": False, "first": "", "last": "",
              "beat": "Elena checks the hallway."}],
            bible={
                "entities": [
                    {"id": "e1", "kind": "character", "name": "Elena", "description": "Woman in a dark wool coat",
                     "pictures": ["image1"], "looks": []},
                ],
                "next": 2,
            },
        )

        with mock.patch.object(story_backend, "generate_text", side_effect=fake_generate_text):
            res = asyncio.run(story_writer.expand_clip(tl, "b1", backend_ctx={}))

        prompt = res["prompt"]
        self.assertNotIn("@image99", prompt)
        self.assertIn("<d>[English] Everything is ready.</d>", prompt)
        mentioned_images = [name for kind, name in rules.mentions(prompt) if kind == "image"]
        self.assertLessEqual(len(mentioned_images), rules.MAX_REF_IMAGES)
        self.assertIn("image1", mentioned_images)
        self.assertNotIn("image10", mentioned_images)
        self.assertNotIn("image11", mentioned_images)
        # Compact Ref2VA subject_definitions injected for Cast entity @image1 binding
        self.assertIn("subject_definitions:", prompt)
        self.assertIn("<Subject 1>", prompt)
        self.assertEqual(res["timeline"]["boxes"][0].get("cast"), {"<Subject 1>": "e1"})
        # Notes report both the stripped unknown mention and the trimmed over-limit refs
        joined_notes = " ".join(res["notes"]).lower()
        self.assertIn("image99", joined_notes)
        self.assertTrue("limit" in joined_notes or "trim" in joined_notes)

    def test_ripple_protects_manual_and_rendered_clips(self):
        tl = _base_timeline([
            {"id": "c1", "frames": 107, "prompt": "Clip 1 updated prompt", "seed": 1, "cut": False,
             "first": "", "last": "", "beat": "Edited beat 1", "ending_summary": "Hero grabs the key.",
             "prompt_origin": "ai", "story_outdated": False},
            {"id": "c2", "frames": 102, "prompt": "Hand-crafted clip 2 prompt", "seed": 2, "cut": False,
             "first": "", "last": "", "beat": "Beat 2", "ending_summary": "Hero opens door.",
             "prompt_origin": "manual", "story_outdated": False},
            {"id": "c3", "frames": 102, "prompt": "Rendered clip 3 prompt", "seed": 3, "cut": False,
             "first": "", "last": "", "beat": "Beat 3", "ending_summary": "Hero enters hall.",
             "prompt_origin": "ai", "story_outdated": False},
            {"id": "c4", "frames": 102, "prompt": "Old AI clip 4 prompt", "seed": 4, "cut": False,
             "first": "", "last": "", "beat": "Beat 4", "ending_summary": "",
             "prompt_origin": "ai", "story_outdated": False},
            {"id": "c5", "frames": 107, "prompt": "Next scene clip 5 prompt", "seed": 5, "cut": True,
             "new_scene": True, "first": "", "last": "", "beat": "New scene beat 5",
             "prompt_origin": "ai", "story_outdated": False},
        ])

        flagged = story_writer.mark_downstream_outdated(tl, "c1")
        self.assertEqual(flagged, ["c2", "c3", "c4"])
        self.assertFalse(tl["boxes"][0]["story_outdated"])
        self.assertTrue(tl["boxes"][1]["story_outdated"])
        self.assertTrue(tl["boxes"][2]["story_outdated"])
        self.assertTrue(tl["boxes"][3]["story_outdated"])
        self.assertFalse(tl["boxes"][4]["story_outdated"], "Must stop before next new_scene")

        rewritten_calls = []

        async def fake_generate_text(system, user, images=(), **kwargs):
            rewritten_calls.append(user)
            return json.dumps({
                "prompt": f"Fresh AI prompt #{len(rewritten_calls)}",
                "ending_summary": f"Ending #{len(rewritten_calls)}",
                "cast": [],
                "place": "",
                "sound_note": "",
            })

        with mock.patch.object(story_backend, "generate_text", side_effect=fake_generate_text):
            res = asyncio.run(
                story_writer.ripple_downstream(
                    tl,
                    "c1",
                    rendered_ids={"c3"},
                    include_protected=False,
                    backend_ctx={},
                )
            )

        self.assertEqual(res["updated"], ["c4"])
        self.assertEqual(len(rewritten_calls), 1)
        skipped_by_id = {item["box_id"]: item for item in res["skipped"]}
        self.assertEqual(set(skipped_by_id), {"c2", "c3"})
        self.assertEqual(skipped_by_id["c2"]["reason"], "manual")
        self.assertEqual(skipped_by_id["c3"]["reason"], "rendered")
        # Protected clips remain completely untouched
        boxes_by_id = {b["id"]: b for b in res["timeline"]["boxes"]}
        self.assertEqual(boxes_by_id["c2"]["prompt"], "Hand-crafted clip 2 prompt")
        self.assertEqual(boxes_by_id["c3"]["prompt"], "Rendered clip 3 prompt")
        self.assertEqual(boxes_by_id["c4"]["prompt"], "Fresh AI prompt #1")
        self.assertFalse(boxes_by_id["c4"]["story_outdated"])
        self.assertEqual(boxes_by_id["c5"]["prompt"], "Next scene clip 5 prompt")

        # Now verify include_protected=True rewrites remaining flagged protected clips too
        with mock.patch.object(story_backend, "generate_text", side_effect=fake_generate_text):
            res_all = asyncio.run(
                story_writer.ripple_downstream(
                    res["timeline"],
                    "c1",
                    rendered_ids={"c3"},
                    include_protected=True,
                    backend_ctx={},
                )
            )
        self.assertEqual(res_all["updated"], ["c2", "c3"])
        self.assertEqual(res_all["skipped"], [])

    def test_single_box_failure_never_cascade_blocks_following_clips(self):
        tl = _base_timeline([
            {"id": "c1", "frames": 107, "prompt": "Clip 1 prompt", "seed": 1, "cut": False,
             "first": "", "last": "", "beat": "Beat 1", "ending_summary": "Clip 1 ends."},
            {"id": "c2", "frames": 102, "prompt": "Old clip 2 prompt", "seed": 2, "cut": False,
             "first": "", "last": "", "beat": "Beat 2: hero crosses bridge", "story_outdated": True},
            {"id": "c3", "frames": 102, "prompt": "Old clip 3 prompt", "seed": 3, "cut": False,
             "first": "", "last": "", "beat": "Beat 3: hero reaches gate", "story_outdated": True},
        ])

        attempt = 0

        async def fake_generate_text(system, user, images=(), **kwargs):
            nonlocal attempt
            attempt += 1
            if "Beat to expand: Beat 2: hero crosses bridge" in user:
                raise RuntimeError("Provider 503 overloaded")
            return json.dumps({
                "prompt": "Wide shot as hero reaches the iron gate in mist.",
                "ending_summary": "Hero stands at the iron gate.",
                "cast": [],
                "place": "Gate",
                "sound_note": "",
            })

        with mock.patch.object(story_backend, "generate_text", side_effect=fake_generate_text):
            res = asyncio.run(story_writer.ripple_downstream(tl, "c1", backend_ctx={}))

        self.assertEqual(res["updated"], ["c3"])
        self.assertEqual(len(res["failed"]), 1)
        self.assertEqual(res["failed"][0]["box_id"], "c2")
        self.assertIn("503", res["failed"][0]["error"])
        self.assertTrue(any("c2" in note or "Clip 2" in note for note in res["notes"]))
        boxes_by_id = {b["id"]: b for b in res["timeline"]["boxes"]}
        self.assertEqual(boxes_by_id["c2"]["prompt"], "Old clip 2 prompt")
        self.assertEqual(boxes_by_id["c3"]["prompt"], "Wide shot as hero reaches the iron gate in mist.")

    def test_outline_populates_same_beat_model_and_survives_box_reorder(self):
        empty_tl = _base_timeline(
            [],
            story={
                "title": "",
                "premise": "A courier delivers a glowing lantern across a snowy roof.",
                "rules": "No dialogue; painterly dusk light.",
                "template": "example:music-video.md",
                "idea_images": [],
                "continuity_notes": "",
            },
        )
        outline_calls = []

        async def fake_outline_gen(system, user, images=(), **kwargs):
            outline_calls.append({"system": system, "user": user, "kwargs": kwargs})
            return json.dumps({
                "title": "Lantern Run",
                "continuity_notes": "Snow falls steadily; brass lantern glows amber.",
                "beats": [
                    {"beat": "Courier climbs onto the snowy roof with the lantern.", "seconds": 5, "join": "new_scene", "cast": ["Courier"], "place": "Rooftop"},
                    {"beat": "Courier leaps over the alley gap holding the lantern high.", "seconds": 4, "join": "continue", "cast": ["Courier"], "place": "Rooftop"},
                    {"beat": "Courier hands the lantern to a waiting figure at the chimney.", "seconds": 5, "join": "cut", "cast": ["Courier"], "place": "Chimney"},
                ],
            })

        with mock.patch.object(story_backend, "generate_text", side_effect=fake_outline_gen):
            outlined = asyncio.run(story_writer.outline(empty_tl, total_seconds=14, context_frames=39, backend_ctx={}))

        self.assertEqual(len(outline_calls), 1)
        self.assertEqual(outline_calls[0]["kwargs"].get("min_max_length"), 2048)
        # Verify template block and story.rules were injected into the system prompt
        self.assertIn("No dialogue; painterly dusk light.", outline_calls[0]["system"])
        self.assertIn("Template:", outline_calls[0]["system"])

        tl_after = outlined["timeline"]
        self.assertEqual(tl_after["story"]["title"], "Lantern Run")
        self.assertEqual(len(tl_after["boxes"]), 3)
        # All created boxes are valid on the 17k+5 / 17k grid and parse cleanly via timeline.parse
        parsed = rules.parse(json.dumps(tl_after))
        self.assertEqual(len(parsed.boxes), 3)
        self.assertEqual(parsed.boxes[0].frames % rules.GRID, 5)
        self.assertFalse(parsed.boxes[1].cut)
        self.assertEqual(parsed.boxes[1].frames % rules.GRID, 0)
        self.assertTrue(parsed.boxes[2].cut)
        self.assertEqual(parsed.boxes[2].frames % rules.GRID, 5)

        # Now reorder boxes and insert a manual box in the middle — ZERO plan invalidation!
        reordered = copy.deepcopy(tl_after)
        b0, b1, b2 = reordered["boxes"]
        manual_box = {
            "id": "man1",
            "frames": 102,
            "prompt": "Close-up of frost cracking on the lantern glass.",
            "seed": 99,
            "cut": False,
            "first": "",
            "last": "",
            "beat": "Frost cracks across the glass.",
            "ending_summary": "Lantern glass glows brighter through the crack.",
            "prompt_origin": "manual",
            "story_outdated": False,
        }
        reordered["boxes"] = [b0, manual_box, b2, b1]

        expand_prompts = []

        async def fake_expand_gen(system, user, images=(), **kwargs):
            expand_prompts.append(user)
            return json.dumps({
                "prompt": "Courier lands softly near the chimney, lantern glowing through cracked glass.",
                "ending_summary": "Courier kneels beside the chimney.",
                "cast": ["Courier"],
                "place": "Chimney",
                "sound_note": "",
            })

        with mock.patch.object(story_backend, "generate_text", side_effect=fake_expand_gen):
            expanded = asyncio.run(story_writer.expand_clip(reordered, b2["id"], backend_ctx={}))

        self.assertEqual(len(expand_prompts), 1)
        # Confirm live preceding manual box context was fed into expand_clip!
        self.assertIn("Frost cracks across the glass.", expand_prompts[0])
        self.assertIn("Lantern glass glows brighter", expand_prompts[0])
        self.assertEqual(expanded["prompt"], "Courier lands softly near the chimney, lantern glowing through cracked glass.")

    def test_timeline_story_fields_and_templates_load_prompt_block(self):
        tl = _base_timeline(
            [
                {
                    "id": "b1",
                    "frames": 107,
                    "prompt": "A quiet room.",
                    "seed": 11,
                    "cut": False,
                    "first": "",
                    "last": "",
                    "beat": "Opening beat",
                    "ending_summary": "Room stays still.",
                    "story_outdated": True,
                    "prompt_origin": "manual",
                }
            ],
            story={
                "title": "Quiet Room",
                "premise": "Silence before dawn.",
                "rules": "Hold steady shots.",
                "template": "example:music-video.md",
                "idea_images": [{"label": "Mood", "file": {"filename": "a.png", "subfolder": "", "type": "input"}}],
                "continuity_notes": "Blue dawn light.",
            },
        )
        parsed = rules.parse(json.dumps(tl))
        self.assertEqual(parsed.boxes[0].beat, "Opening beat")
        self.assertEqual(parsed.boxes[0].ending_summary, "Room stays still.")
        self.assertTrue(parsed.boxes[0].story_outdated)
        self.assertEqual(parsed.boxes[0].prompt_origin, "manual")
        self.assertEqual(parsed.story_data["title"], "Quiet Room")
        self.assertEqual(parsed.story_data["premise"], "Silence before dawn.")
        self.assertEqual(len(parsed.story_data["idea_images"]), 1)

        # Changing beat/story_outdated must NOT alter layout_key (renders stay valid)
        key_before = rules.layout_key(parsed, 0)
        tl_edited = copy.deepcopy(tl)
        tl_edited["boxes"][0]["beat"] = "Revised opening beat"
        tl_edited["boxes"][0]["story_outdated"] = False
        parsed_edited = rules.parse(json.dumps(tl_edited))
        self.assertEqual(rules.layout_key(parsed_edited, 0), key_before)

        # Invalid prompt_origin raises ValueError
        bad_tl = copy.deepcopy(tl)
        bad_tl["boxes"][0]["prompt_origin"] = "unknown"
        with self.assertRaises(ValueError):
            rules.parse(json.dumps(bad_tl))

        # story_templates.load_prompt_block loads example template and returns "" for unknown
        block = story_templates.load_prompt_block("example:music-video.md")
        self.assertTrue(block.startswith("Template:"))
        self.assertEqual(story_templates.load_prompt_block("does-not-exist.md"), "")
        self.assertEqual(story_templates.load_prompt_block(""), "")

    def test_story_writer_routes_outline_expand_ripple_and_cancel(self):
        async def scenario():
            async def fake_gen(system, user, images=(), **kwargs):
                if kwargs.get("response_format") == story_writer.OUTLINE_RESPONSE_FORMAT:
                    return json.dumps({
                        "title": "Route Story",
                        "beats": [
                            {"beat": "Beat one", "seconds": 4, "join": "new_scene"},
                            {"beat": "Beat two", "seconds": 4, "join": "continue"},
                        ],
                    })
                return json.dumps({
                    "prompt": "Generated prompt for clip.",
                    "ending_summary": "Clip ends cleanly.",
                    "cast": [],
                    "place": "",
                    "sound_note": "",
                })

            with mock.patch.object(story_backend, "generate_text", side_effect=fake_gen):
                # 1. POST /h3c/story/outline -> GET /h3c/story/job
                outline_resp = await routes.story_outline(_FakeRequest({
                    "timeline": _base_timeline([], story={"premise": "Two friends meet."}),
                    "total_seconds": 8,
                }))
                outline_start = json.loads(outline_resp.text)
                self.assertTrue(outline_start["ok"])
                job_id = outline_start["job"]

                for _ in range(50):
                    poll_resp = await routes.story_job_view(_FakeRequest(query={"id": job_id}))
                    view = json.loads(poll_resp.text)
                    if view["state"] != "running":
                        break
                    await asyncio.sleep(0.01)

                self.assertEqual(view["state"], "done")
                outlined_tl = view["result"]["timeline"]
                self.assertEqual(len(outlined_tl["boxes"]), 2)
                b1_id = outlined_tl["boxes"][0]["id"]
                b2_id = outlined_tl["boxes"][1]["id"]

                # 2. POST /h3c/story/expand
                expand_resp = await routes.story_expand(_FakeRequest({
                    "timeline": outlined_tl,
                    "box_id": b1_id,
                }))
                expand_start = json.loads(expand_resp.text)
                self.assertTrue(expand_start["ok"])
                for _ in range(50):
                    view2 = json.loads((await routes.story_job_view(_FakeRequest(query={"id": expand_start["job"]}))).text)
                    if view2["state"] != "running":
                        break
                    await asyncio.sleep(0.01)
                self.assertEqual(view2["state"], "done")
                expanded_tl = view2["result"]["timeline"]
                self.assertEqual(expanded_tl["boxes"][0]["prompt"], "Generated prompt for clip.")

                # 3. Mark b2 outdated and run POST /h3c/story/ripple
                story_writer.mark_downstream_outdated(expanded_tl, b1_id)
                ripple_resp = await routes.story_ripple(_FakeRequest({
                    "timeline": expanded_tl,
                    "from_box_id": b1_id,
                }))
                ripple_start = json.loads(ripple_resp.text)
                self.assertTrue(ripple_start["ok"])
                for _ in range(50):
                    view3 = json.loads((await routes.story_job_view(_FakeRequest(query={"id": ripple_start["job"]}))).text)
                    if view3["state"] != "running":
                        break
                    await asyncio.sleep(0.01)
                self.assertEqual(view3["state"], "done")
                self.assertEqual(view3["result"]["updated"], [b2_id])

            # 4. POST /h3c/story/cancel cancels a running writer job cleanly
            gate = asyncio.Event()

            async def slow_gen(*args, **kwargs):
                await gate.wait()
                return "{}"

            with mock.patch.object(story_backend, "generate_text", side_effect=slow_gen):
                start_resp = await routes.story_expand(_FakeRequest({
                    "timeline": expanded_tl,
                    "box_id": b1_id,
                    "force": True,
                }))
                slow_job_id = json.loads(start_resp.text)["job"]
                await asyncio.sleep(0.01)
                cancel_resp = await routes.story_cancel(_FakeRequest({"job": slow_job_id}))
                self.assertTrue(json.loads(cancel_resp.text)["ok"])
                for _ in range(50):
                    cview = json.loads((await routes.story_job_view(_FakeRequest(query={"id": slow_job_id}))).text)
                    if cview["state"] != "running":
                        break
                    await asyncio.sleep(0.01)
                self.assertEqual(cview["state"], "cancelled")

        asyncio.run(scenario())

    def test_real_manifest_protects_rendered_clips_on_ripple_route_and_attaches_previous_last_frame(self):
        from PIL import Image

        seq_name = "demo_seq"
        seq_dir = Path(store.sequence_dir(nodes.sequences_root(), seq_name))
        seq_dir.mkdir(parents=True, exist_ok=True)
        last_png = seq_dir / "seg_0001_last.png"
        Image.new("RGB", (8, 8), (30, 60, 90)).save(last_png, format="PNG")
        store.write_manifest(
            str(seq_dir),
            {
                "version": 1,
                "name": seq_name,
                "segments": [
                    {"index": 1, "stem": "seg_0001", "timeline": {"box": "c1"}},
                    {"index": 2, "stem": "seg_0002", "timeline": {"box": "c2"}},
                ],
                "takes": [],
            },
        )

        tl = _base_timeline([
            {"id": "c1", "frames": 107, "prompt": "Clip 1 prompt", "seed": 1, "cut": False,
             "first": "", "last": "", "beat": "Beat 1", "ending_summary": "End 1"},
            {"id": "c2", "frames": 102, "prompt": "Rendered clip 2 prompt", "seed": 2, "cut": False,
             "first": "", "last": "", "beat": "Beat 2", "ending_summary": "End 2",
             "prompt_origin": "ai", "story_outdated": True},
            {"id": "c3", "frames": 102, "prompt": "Old clip 3 prompt", "seed": 3, "cut": False,
             "first": "", "last": "", "beat": "Beat 3", "ending_summary": "",
             "prompt_origin": "ai", "story_outdated": True},
        ])
        project_store.save_current("proj_manifest", title="Manifest Test", sequence=seq_name, timeline=tl)

        # 1. expand_clip on c2 with sequence="demo_seq" attaches seg_0001_last.png from c1
        seen_images = []

        async def fake_expand(system, user, images=(), **kwargs):
            seen_images.append(list(images))
            return json.dumps({
                "prompt": "Clip 2 expanded with visual continuity.",
                "ending_summary": "End 2 updated.",
                "cast": [],
                "place": "",
                "sound_note": "",
            })

        with mock.patch.object(story_backend, "generate_text", side_effect=fake_expand):
            asyncio.run(story_writer.expand_clip(tl, "c2", backend_ctx={"sequence": seq_name}, force=True))

        self.assertEqual(len(seen_images), 1)
        self.assertTrue(
            any(img.get("path") == str(last_png) for img in seen_images[0]),
            f"Expected seg_0001_last.png in images, got {seen_images[0]!r}",
        )

        # 2. POST /h3c/story/ripple with project_id (NO explicit rendered_ids) protects c2 via manifest.json
        async def ripple_scenario():
            async def fake_ripple(system, user, images=(), **kwargs):
                return json.dumps({
                    "prompt": "Updated clip 3 prompt.",
                    "ending_summary": "End 3 updated.",
                    "cast": [],
                    "place": "",
                    "sound_note": "",
                })

            with mock.patch.object(story_backend, "generate_text", side_effect=fake_ripple):
                resp = await routes.story_ripple(_FakeRequest({
                    "project_id": "proj_manifest",
                    "from_box_id": "c1",
                }))
                started = json.loads(resp.text)
                self.assertTrue(started["ok"])
                for _ in range(50):
                    view = json.loads((await routes.story_job_view(_FakeRequest(query={"id": started["job"]}))).text)
                    if view["state"] != "running":
                        break
                    await asyncio.sleep(0.01)

            self.assertEqual(view["state"], "done")
            result = view["result"]
            self.assertEqual(result["updated"], ["c3"])
            self.assertEqual(len(result["skipped"]), 1)
            self.assertEqual(result["skipped"][0]["box_id"], "c2")
            self.assertEqual(result["skipped"][0]["reason"], "rendered")
            boxes_by_id = {b["id"]: b for b in result["timeline"]["boxes"]}
            self.assertEqual(boxes_by_id["c2"]["prompt"], "Rendered clip 2 prompt")
            self.assertEqual(boxes_by_id["c3"]["prompt"], "Updated clip 3 prompt.")

        asyncio.run(ripple_scenario())

    def test_expand_clears_stale_cast_when_rewritten_without_subject_definitions(self):
        tl = _base_timeline(
            [{
                "id": "b1",
                "frames": 107,
                "prompt": "subject_definitions:\n<Subject 1> is Elena (@image1).\n\nOld prompt.",
                "seed": 1,
                "cut": False,
                "first": "",
                "last": "",
                "beat": "Empty hallway in moonlight.",
                "cast": {"<Subject 1>": "e1"},
                "prompt_origin": "ai",
            }],
            bible={
                "entities": [
                    {"id": "e1", "kind": "character", "name": "Elena", "description": "Coat",
                     "pictures": ["image1"], "looks": []},
                ],
                "next": 2,
            },
        )

        async def fake_gen(system, user, images=(), **kwargs):
            return json.dumps({
                "prompt": "Wide static shot of an empty moonlit hallway.",
                "ending_summary": "The hallway stays empty.",
                "cast": [],
                "place": "Hallway",
                "sound_note": "",
            })

        with mock.patch.object(story_backend, "generate_text", side_effect=fake_gen):
            res = asyncio.run(story_writer.expand_clip(tl, "b1", backend_ctx={}))

        rewritten_box = res["timeline"]["boxes"][0]
        self.assertNotIn("subject_definitions:", rewritten_box["prompt"])
        self.assertNotIn("cast", rewritten_box, "Stale box['cast'] must be cleared when no subject_definitions exist")

        # Empty JSON object returned twice must raise ValueError rather than storing "{}" as a video prompt
        async def fake_empty_json(system, user, images=(), **kwargs):
            return "{}"

        with mock.patch.object(story_backend, "generate_text", side_effect=fake_empty_json):
            with self.assertRaises(ValueError):
                asyncio.run(story_writer.expand_clip(tl, "b1", backend_ctx={}))

    def test_plan_box_renders_cleanly_with_legacy_mismatched_stage_schedule(self):
        tl_json = json.dumps({
            "version": 1,
            "prompt": "35mm twilight drama.",
            "boxes": [
                {
                    "id": "b1",
                    "frames": 141,
                    "prompt": "Elena opens the porch door in the rain.",
                    "seed": 42,
                    "cut": False,
                    "first": "",
                    "last": "",
                    "source": {
                        "frame": {
                            "frames": 71,
                            "carried": 0,
                            "stages": [{"frames": 71, "text": "legacy stage"}],
                        }
                    },
                }
            ],
        })
        parsed = rules.parse(tl_json)
        plan = rules.plan_box(parsed, 0, 39, True, 768, 512, 768, [], [])
        self.assertEqual(plan.frames, 141)
        self.assertIn("Elena opens the porch door", plan.prompt)

    def test_expand_clip_in_place_revision_overrides_premise_and_updates_story_premise(self):
        calls = []

        async def fake_gen(system, user, images=(), **kwargs):
            calls.append({"system": system, "user": user, "kwargs": kwargs})
            return json.dumps({
                "prompt": "Close-up of Elena slamming the wooden door in pouring night rain, eyes furious.",
                "beat": "Elena furiously slams the door in night rain.",
                "premise": "A furious Elena confronts a midnight storm on her porch.",
                "ending_summary": "The porch door shakes shut in heavy night rain.",
                "cast": ["Elena"],
                "place": "Porch",
                "sound_note": "Thunder and hard rain on timber.",
            })

        tl = _base_timeline(
            [{
                "id": "b1",
                "frames": 107,
                "prompt": "Warm sunny morning shot of Elena smiling calmly on the porch.",
                "seed": 7,
                "cut": False,
                "first": "",
                "last": "",
                "beat": "Elena greets the sunny morning calmly.",
                "prompt_origin": "manual",
            }],
            story={
                "title": "Porch Light",
                "premise": "Elena enjoys a peaceful sunny morning on her porch.",
                "rules": "35mm cinematic lighting.",
                "template": "",
                "idea_images": [],
                "continuity_notes": "Calm daytime mood.",
            },
        )

        with mock.patch.object(story_backend, "generate_text", side_effect=fake_gen):
            res = asyncio.run(
                story_writer.expand_clip(
                    tl,
                    "b1",
                    backend_ctx={},
                    instruction="make her angry, switch to night rain",
                    update_premise=True,
                )
            )

        self.assertEqual(len(calls), 1)
        self.assertIn("ALWAYS override the original Story Premise", calls[0]["system"])
        self.assertIn("Never refuse", calls[0]["system"])
        self.assertIn("Current clip prompt:\nWarm sunny morning shot", calls[0]["user"])
        self.assertIn("make her angry, switch to night rain", calls[0]["user"])
        self.assertFalse(res["skipped"])
        self.assertIn("slamming the wooden door in pouring night rain", res["prompt"])
        updated_tl = res["timeline"]
        self.assertEqual(updated_tl["boxes"][0]["beat"], "Elena furiously slams the door in night rain.")
        self.assertEqual(updated_tl["story"]["premise"], "A furious Elena confronts a midnight storm on her porch.")
        self.assertEqual(res["premise"], "A furious Elena confronts a midnight storm on her porch.")

        # Verify POST /h3c/story/expand forwards instruction & update_premise through WriterJobs.start_expand
        async def route_scenario():
            with mock.patch.object(story_backend, "generate_text", side_effect=fake_gen):
                started_resp = await routes.story_expand(_FakeRequest({
                    "timeline": tl,
                    "box_id": "b1",
                    "instruction": "make her angry, switch to night rain",
                    "update_premise": True,
                }))
                started = json.loads(started_resp.text)
                self.assertTrue(started["ok"])
                job_id = started["job"]
                for _ in range(50):
                    view = story_writer.WRITER_JOBS.poll(job_id)
                    if view and view["state"] != "running":
                        break
                    await asyncio.sleep(0.01)
                self.assertEqual(view["state"], "done")
                self.assertEqual(
                    view["result"]["timeline"]["story"]["premise"],
                    "A furious Elena confronts a midnight storm on her porch.",
                )

        asyncio.run(route_scenario())

    def test_expand_clip_uses_structured_json_schema_and_compiles_canonical_h3(self):
        from h3_continuity import prompt_fields

        calls = []
        structured_payload = {
            "subject_definitions": [
                {"label": "<Subject 1>", "description": "Woman in an olive-green trench coat (@image1)."},
                {"label": "<Subject 2>", "description": "Man in a rumpled charcoal-grey suit (@image2)."},
                {"label": "<Subject 3>", "description": "Brass Elevator Interior (@image3, brushed-brass office elevator car)."},
            ],
            "summary": {
                "task_types": ["reference generation"],
                "text": "<Subject 1> waits inside <Subject 3> while <Subject 2> runs down the corridor toward the closing doors.",
            },
            "retention_analysis": [
                {
                    "target": "<Subject 1>",
                    "shots": [1],
                    "scope": "",
                    "relationship": "fully_preserved",
                    "detail": "Olive trench coat and curly auburn hair stay consistent.",
                },
            ],
            "style": "Live-action cinema photography with practical lighting and shallow depth of field.",
            "shots": [
                {
                    "number": 1,
                    "start_seconds": 0,
                    "transition": "",
                    "description": "Inside <Subject 3>, <Subject 1> stands at frame left beside the button panel while <Subject 2> runs toward the closing brass doors.",
                    "style": "",
                    "action": {
                        "initial_state": "Only <Subject 1> is inside the car; <Subject 2> is mid-stride down the corridor.",
                        "trigger": "The brass front doors begin sliding inward.",
                        "actions": [
                            "<Subject 2> sprints toward the doorway with his laptop bag swinging.",
                            "The brass doors close inward before he reaches the threshold.",
                        ],
                        "contact": "",
                        "reaction": "<Subject 1> keeps her eyes fixed on the narrowing gap.",
                        "physical_response": "Tie lifts with each stride.",
                    },
                    "camera": {
                        "composition": "Medium shot",
                        "shot_size": "Medium",
                        "camera_position": "Centered at the interior back wall at chest height facing out through the doors.",
                        "camera_movement": "Static Shot",
                        "camera_direction": "",
                        "camera_speed": "",
                        "camera_amplitude": "",
                        "camera_subject": "<Subject 1> and <Subject 2>",
                        "focus": "Sharp on <Subject 1>, softly blurred corridor beyond.",
                        "depth_of_field": "Shallow",
                    },
                    "effects": [],
                    "lighting": {
                        "lighting": "Warm tungsten",
                        "light_direction": "Warm recessed ceiling light inside car, cooler dim marble corridor beyond.",
                        "colour_contrast": "",
                        "reflections": "Soft highlights on brushed brass walls.",
                        "atmosphere": "",
                        "materials": "Brushed brass, wool coat, marble corridor.",
                    },
                    "acting": {
                        "gaze": "Fixed toward the gap between the closing doors.",
                        "expression": "Composed, lips closed.",
                        "breathing": "Lips remain closed throughout.",
                        "posture": "Still beside the button panel.",
                        "hands": "Holding a white-lidded paper coffee cup at chest height.",
                    },
                    "continuity": {
                        "continuity": "Keep <Subject 2> well short of the doorway.",
                        "recovery": "",
                        "end_state": "Doors nearly shut with <Subject 2> still down the corridor.",
                    },
                    "dialogue": [],
                    "scene_sound": "Soft pneumatic hush of brass doors closing and faint footsteps on marble.",
                }
            ],
            "overall_soundscape": "Quiet mechanical elevator hum and distant marble corridor ambience.",
            "non_diegetic_music": "N/A",
            "beat": "The man sprints for the closing brass elevator doors as the woman watches.",
            "ending_summary": "Brass doors nearly closed; man still midway down the corridor.",
            "cast": ["Woman", "Man"],
            "place": "Brass Elevator Interior",
            "sound_note": "Quiet elevator hum and footsteps.",
        }

        async def fake_gen(system, user, images=(), **kwargs):
            calls.append({"system": system, "user": user, "kwargs": kwargs})
            return json.dumps(structured_payload)

        tl = _base_timeline(
            [{
                "id": "b1",
                "frames": 107,
                "prompt": "Old prompt.",
                "seed": 7,
                "cut": False,
                "first": "",
                "last": "",
                "beat": "Man runs for elevator.",
                "prompt_origin": "manual",
            }],
            story={
                "title": "Elevator",
                "premise": "Two strangers miss an elevator.",
                "rules": "Clean full-frame image.",
                "template": "",
                "idea_images": [],
                "continuity_notes": "",
            },
        )

        # Advanced mode sends strict structured advanced JSON schema and compiles canonical H3 with zero unstructured text
        with mock.patch.object(story_backend, "generate_text", side_effect=fake_gen):
            res = asyncio.run(
                story_writer.expand_clip(
                    tl,
                    "b1",
                    backend_ctx={"references": ["image1", "image2", "image3"]},
                    instruction="keep man farther from the doors",
                    advanced=True,
                )
            )
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0]["kwargs"].get("response_format"), story_writer.CLIP_ADVANCED_REVISION_FORMAT)
        self.assertEqual(calls[0]["kwargs"].get("min_max_length"), story_writer.ADVANCED_CLIP_MIN_MAX_LENGTH)
        self.assertIn("Advanced prompt mode is ON", calls[0]["system"])
        prompt = res["prompt"]
        # Verify exact MiniMax H3 Full-Reference section order
        order = [
            prompt.index("subject_definitions:"),
            prompt.index("summary:"),
            prompt.index("retention_analysis:"),
            prompt.index("detailed_description:"),
            prompt.index("overall_soundscape:"),
            prompt.index("non_diegetic_music:"),
        ]
        self.assertEqual(order, sorted(order))
        self.assertIsInstance(res.get("prompt_spec"), dict)
        self.assertNotIn("Action 1:", prompt)
        self.assertNotIn("Action 2:", prompt)
        self.assertIn("<Subject 2> sprints toward the doorway with his laptop bag swinging.", prompt)
        self.assertIn("The brass doors close inward before he reaches the threshold.", prompt)
        self.assertNotIn("\nSound:", prompt)
        inspected = prompt_fields.inspect_prompt_spec(res["prompt_spec"])
        self.assertEqual(inspected["mode"], "structured")
        self.assertTrue(inspected["structured"])
        self.assertTrue(inspected["summary"]["advanced"])
        self.assertEqual(inspected["summary"]["shots"], 1)
        self.assertGreaterEqual(inspected["summary"]["populated_fields"], 15)
        self.assertEqual(inspected["summary"]["advanced_cues"], 0)
        self.assertEqual(inspected["summary"]["unstructured_text"], 0)

        # Basic mode (advanced=False) also uses structured schema (without advanced cue objects)
        calls.clear()
        with mock.patch.object(story_backend, "generate_text", side_effect=fake_gen):
            asyncio.run(
                story_writer.expand_clip(
                    tl,
                    "b1",
                    backend_ctx={"references": ["image1", "image2", "image3"]},
                    instruction="keep man farther from the doors",
                    advanced=False,
                )
            )
        self.assertEqual(calls[0]["kwargs"].get("response_format"), story_writer.CLIP_STRUCTURED_REVISION_FORMAT)
        self.assertEqual(calls[0]["kwargs"].get("min_max_length"), story_writer.STRUCTURED_CLIP_MIN_MAX_LENGTH)

        # Verify POST /h3c/story/expand forwards advanced=True through WriterJobs.start_expand
        calls.clear()

        async def route_scenario():
            with mock.patch.object(story_backend, "generate_text", side_effect=fake_gen):
                started_resp = await routes.story_expand(_FakeRequest({
                    "timeline": tl,
                    "box_id": "b1",
                    "instruction": "keep man farther from the doors",
                    "advanced": True,
                }))
                started = json.loads(started_resp.text)
                self.assertTrue(started["ok"])
                job_id = started["job"]
                for _ in range(50):
                    view = story_writer.WRITER_JOBS.poll(job_id)
                    if view and view["state"] != "running":
                        break
                    await asyncio.sleep(0.01)
                self.assertEqual(view["state"], "done")
                self.assertEqual(len(calls), 1)
                self.assertEqual(calls[0]["kwargs"].get("response_format"), story_writer.CLIP_ADVANCED_REVISION_FORMAT)

        asyncio.run(route_scenario())

    def test_cast_binding_and_fallback_repair_never_swallow_shots_into_subject_definitions(self):
        from h3_continuity import prompt_fields

        # Case 1: Legacy flat prompt with Cast binding must insert detailed_description: (never leak prose into Subject 1)
        tl = _base_timeline(
            [{"id": "b1", "frames": 107, "prompt": "", "seed": 1, "cut": False, "first": "", "last": "",
              "beat": "Elena enters the elevator."}],
            bible={
                "entities": [
                    {"id": "e1", "kind": "character", "name": "Elena", "description": "Olive coat",
                     "pictures": ["image1"], "looks": []},
                ],
                "next": 2,
            },
        )

        async def fake_legacy_gen(system, user, images=(), **kwargs):
            return json.dumps({
                "prompt": "[Shot 1] Elena steps into the brass elevator car.",
                "ending_summary": "Elena stands inside.",
                "cast": ["Elena"],
                "place": "",
                "sound_note": "Soft elevator hum.",
            })

        with mock.patch.object(story_backend, "generate_text", side_effect=fake_legacy_gen):
            res = asyncio.run(story_writer.expand_clip(tl, "b1", backend_ctx={"references": ["image1"]}))

        prompt = res["prompt"]
        self.assertIn("subject_definitions:\n<Subject 1> is Elena", prompt)
        self.assertIn("\n\ndetailed_description:\n[Shot 1]", prompt)
        self.assertIn("\n\noverall_soundscape:\nSoft elevator hum.", prompt)
        self.assertNotIn("\nSound:", prompt)
        inspected = prompt_fields.inspect(prompt)
        self.assertEqual(inspected["summary"]["shots"], 1)
        self.assertEqual(inspected["summary"]["unstructured_text"], 0)

        # Case 2: Malformed fallback reply where subject_definitions has no detailed_description header + bare Sound:
        broken_reply = (
            "subject_definitions:\n"
            "<Subject 1> is Brass Elevator Interior (@image1, brushed-brass car).\n\n"
            "Live-action cinema photography.\n"
            "[Shot 1] Inside the elevator car, the doors begin to close.\n\n"
            "Sound: Soft pneumatic hush of the brass doors."
        )

        async def fake_broken_gen(system, user, images=(), **kwargs):
            return json.dumps({
                "prompt": broken_reply,
                "ending_summary": "Doors closing.",
                "cast": [],
                "place": "",
                "sound_note": "",
            })

        with mock.patch.object(story_backend, "generate_text", side_effect=fake_broken_gen):
            repaired = asyncio.run(story_writer.expand_clip(tl, "b1", backend_ctx={"references": ["image1"]}))["prompt"]

        self.assertIn("\n\ndetailed_description:\nLive-action cinema photography.\n[Shot 1]", repaired)
        self.assertIn("\n\noverall_soundscape:\nSoft pneumatic hush of the brass doors.", repaired)
        self.assertNotIn("\nSound:", repaired)
        repaired_inspected = prompt_fields.inspect(repaired)
        self.assertEqual(repaired_inspected["summary"]["shots"], 1)
        sub_entries = next(s["entries"] for s in repaired_inspected["sections"] if s["key"] == "subject_definitions")
        self.assertEqual(len(sub_entries), 1)
        self.assertNotIn("[Shot 1]", sub_entries[0]["value"]["description"])

    def test_advanced_revise_retries_flat_or_empty_replies_and_repairs_broken_elevator_output(self):
        from h3_continuity import prompt_fields

        tl = _base_timeline(
            [{
                "id": "b1",
                "frames": 107,
                "prompt": (
                    "subject_definitions:\n"
                    "<Subject 1> is The Woman in the Green Trench (@image1, olive trench coat).\n"
                    "<Subject 2> is The Man in the Grey Suit (@image2, charcoal-grey suit).\n\n"
                    "detailed_description:\n"
                    "[Shot 1] Inside the elevator car."
                ),
                "seed": 7,
                "cut": False,
                "first": "",
                "last": "",
                "beat": "The man sprints toward the closing elevator doors as the woman watches.",
                "prompt_origin": "manual",
            }],
            story={
                "title": "Elevator",
                "premise": "Two strangers miss an elevator.",
                "rules": "Clean full-frame image.",
                "template": "",
                "idea_images": [],
                "continuity_notes": "",
            },
        )

        # Case 1: Attempt 1 returns legacy flat {"prompt": "..."} (0 advanced cues) -> MUST retry once with corrective
        # prompt and compile full 6-section Full-Reference H3 + advanced cues on attempt 2.
        calls = []

        async def retry_then_succeed(system, user, images=(), **kwargs):
            calls.append({"system": system, "user": user, "kwargs": kwargs})
            if len(calls) == 1:
                return json.dumps({
                    "prompt": "Plain prose rewrite without structured shots or advanced fields.",
                    "beat": "Man misses the elevator.",
                    "ending_summary": "Doors close.",
                    "cast": [],
                    "place": "",
                    "sound_note": "Elevator hum.",
                })
            # Attempt 2 returns structured JSON with advanced fields, omitting summary/retention/music to verify backfill
            return json.dumps({
                "subject_definitions": [
                    {"label": "<Subject 1>", "description": "The Woman in the Green Trench @image1, olive trench coat)."},
                    {"label": "<Subject 2>", "description": "The Man in the Grey Suit @image2, rumpled charcoal suit)."},
                ],
                "summary": {"task_types": [], "text": ""},
                "retention_analysis": [],
                "style": "Live-action cinema photography with practical lighting.",
                "shots": [{
                    "number": 1,
                    "start_seconds": 0,
                    "transition": "",
                    "description": "<Subject 2> sprints toward the closing brass doors while <Subject 1> watches.",
                    "style": "",
                    "action": {
                        "initial_state": "<Subject 1> stands beside the panel; <Subject 2> is down the hall.",
                        "trigger": "The brass doors begin sliding inward.",
                        "actions": ["<Subject 2> runs down the corridor with his bag swinging."],
                        "contact": "",
                        "reaction": "<Subject 1> holds her gaze on the narrowing gap.",
                        "physical_response": "His tie lifts with each stride.",
                    },
                    "camera": {
                        "composition": "Medium shot",
                        "shot_size": "Medium",
                        "camera_position": "Inside the brass threshold looking down the corridor.",
                        "camera_movement": "Static Shot",
                        "camera_direction": "",
                        "camera_speed": "",
                        "camera_amplitude": "",
                        "camera_subject": "<Subject 2>",
                        "focus": "Sharp on the doorway edges.",
                        "depth_of_field": "Shallow",
                    },
                    "effects": [],
                    "lighting": {
                        "lighting": "Warm tungsten",
                        "light_direction": "Warm ceiling light inside, dimmer cool corridor outside.",
                        "colour_contrast": "",
                        "reflections": "Soft brass wall highlights.",
                        "atmosphere": "",
                        "materials": "Brushed brass and marble.",
                    },
                    "acting": {
                        "gaze": "Locked on the narrowing doorway.",
                        "expression": "Composed, lips closed.",
                        "breathing": "Lips remain closed.",
                        "posture": "Still beside the button panel.",
                        "hands": "Holding a paper coffee cup.",
                    },
                    "continuity": {
                        "continuity": "Keep <Subject 2> well short of the threshold.",
                        "recovery": "",
                        "end_state": "Doors nearly shut with <Subject 2> still down the corridor.",
                    },
                    "dialogue": [],
                    "scene_sound": "Soft pneumatic hush of brass doors closing.",
                }],
                "overall_soundscape": "Faint elevator hum and distant footsteps on marble.",
                "non_diegetic_music": "",
                "beat": "The man sprints for the closing doors as the woman watches.",
                "ending_summary": "Doors nearly shut; man far down corridor.",
                "cast": [],
                "place": "",
                "sound_note": "Faint elevator hum.",
            })

        with mock.patch.object(story_backend, "generate_text", side_effect=retry_then_succeed):
            res = asyncio.run(
                story_writer.expand_clip(
                    tl,
                    "b1",
                    backend_ctx={"references": ["image1", "image2"]},
                    instruction="keep man farther from doors",
                    advanced=True,
                )
            )

        self.assertEqual(len(calls), 2, "Advanced mode must retry when attempt 1 returns flat unstructured prompt")
        self.assertNotIn("{...}", calls[0]["system"], "JSON example must list explicit advanced keys without ellipses")
        self.assertIn("Singularity enhanced writing structure", calls[0]["system"])
        self.assertIn("observable micro-actions", calls[0]["system"])
        self.assertIn("Singularity enhanced structure", calls[0]["user"])
        self.assertIn("Full-Reference mode", calls[0]["user"])
        self.assertIn("flat 'prompt' string", calls[1]["user"])
        prompt = res["prompt"]
        # All 6 official MiniMax H3 Full-Reference sections exist in canonical order
        section_order = [
            prompt.index("subject_definitions:"),
            prompt.index("summary:"),
            prompt.index("retention_analysis:"),
            prompt.index("detailed_description:"),
            prompt.index("overall_soundscape:"),
            prompt.index("non_diegetic_music:"),
        ]
        self.assertEqual(section_order, sorted(section_order))
        # Unbalanced ')' before @imageN is repaired and both subjects appear in synthesized retention_analysis
        self.assertIn("<Subject 1> is The Woman in the Green Trench (@image1, olive trench coat).", prompt)
        self.assertIn("<Subject 2> is The Man in the Grey Suit (@image2, rumpled charcoal suit).", prompt)
        self.assertIn("[reference generation]", prompt)
        self.assertIn("<Subject 1> (appears in [Shot 1]): fully_preserved", prompt)
        self.assertIn("<Subject 2> (appears in [Shot 1]): fully_preserved", prompt)
        self.assertIn("non_diegetic_music:\nN/A", prompt)
        self.assertIsInstance(res.get("prompt_spec"), dict)
        self.assertNotIn("Camera movement:", prompt)
        inspected = prompt_fields.inspect_prompt_spec(res["prompt_spec"])
        self.assertEqual(inspected["mode"], "structured")
        self.assertTrue(inspected["structured"])
        self.assertTrue(inspected["summary"]["advanced"])
        self.assertGreaterEqual(inspected["summary"]["populated_fields"], 15)
        self.assertEqual(inspected["summary"]["advanced_cues"], 0)
        self.assertEqual(inspected["summary"]["unstructured_text"], 0)

        # Case 2: Worst-case malformed fallback with missing headers, unbalanced parens, inline Breathing:, and TWO Sound: blocks
        malformed_reply = (
            "subject_definitions:\n"
            "<Subject 1> is The Woman in the Green Trench @image1, olive trench coat).\n"
            "<Subject 2> is The Man in the Grey Suit @image2, charcoal suit).\n\n"
            "Live-action cinema photography.\n"
            "[Shot 1] Inside the elevator car, the doors start to shut. Breathing: visible characters keep their lips closed.\n\n"
            "Sound: the corridor and car are nearly silent; faint mechanical hum and soft pneumatic hush of doors closing.\n\n"
            "Sound: Faint elevator hum, pneumatic hush of doors closing."
        )

        async def always_malformed(system, user, images=(), **kwargs):
            return malformed_reply

        with mock.patch.object(story_backend, "generate_text", side_effect=always_malformed):
            repaired = asyncio.run(
                story_writer.expand_clip(
                    tl,
                    "b1",
                    backend_ctx={"references": ["image1", "image2"]},
                    instruction="keep man farther from doors",
                    advanced=True,
                )
            )["prompt"]

        self.assertNotIn("Sound:", repaired)
        self.assertIn("<Subject 1> is The Woman in the Green Trench (@image1, olive trench coat).", repaired)
        self.assertIn("summary:\n[reference generation]", repaired)
        self.assertIn("retention_analysis:\n<Subject 1> (appears in [Shot 1]): fully_preserved", repaired)
        self.assertIn("detailed_description:\nLive-action cinema photography.\n[Shot 1]", repaired)
        self.assertIn("\nBreathing: visible characters keep their lips closed.", repaired)
        self.assertIn("overall_soundscape:\nthe corridor and car are nearly silent", repaired)
        self.assertIn("non_diegetic_music:\nN/A", repaired)
        rep_ins = prompt_fields.inspect(repaired)
        self.assertEqual([s["key"] for s in rep_ins["sections"]], [
            "subject_definitions", "summary", "retention_analysis",
            "detailed_description", "overall_soundscape", "non_diegetic_music",
        ])
        self.assertEqual(rep_ins["summary"]["shots"], 1)
        self.assertEqual(rep_ins["summary"]["advanced_cues"], 1)
        self.assertEqual(rep_ins["summary"]["unstructured_text"], 0)

    def test_camera_isolation_prompt_rules_in_story_writer_and_ai_converter(self):
        # 1. STRUCTURED_PROMPT_INSTRUCTIONS enforces blanket camera isolation across all non-camera fields
        struct_inst = story_writer.STRUCTURED_PROMPT_INSTRUCTIONS
        for required_term in (
            "shots[].composition",
            "shots[].camera_chain",
            "bokeh",
            "depth-of-field",
            "focus",
            "subject_definitions",
            "retention_analysis",
            "shots[].style",
            "subject_state",
            "action_chain",
            "environment_feedback",
            "lighting",
            "continuity",
            "scene_sound",
            "overall_soundscape",
        ):
            self.assertIn(required_term, struct_inst, f"STRUCTURED_PROMPT_INSTRUCTIONS missing {required_term!r}")
        self.assertIn("camera isolation", struct_inst.lower())

        # 2. ADVANCED_PROMPT_INSTRUCTIONS reinforces strict camera isolation across non-camera Singularity groups
        adv_inst = story_writer.ADVANCED_PROMPT_INSTRUCTIONS
        self.assertIn("camera-isolation", adv_inst.lower())
        for required_term in (
            "bokeh",
            "depth-of-field",
            "retention_analysis",
            "environment_feedback",
            "subject_state",
            "action_chain",
            "lighting",
            "continuity",
        ):
            self.assertIn(required_term, adv_inst, f"ADVANCED_PROMPT_INSTRUCTIONS missing {required_term!r}")

        # 3. convert_prompt_with_ai instructs the LLM to strip camera/lens/focus/bokeh from non-camera fields
        captured_systems = []

        async def fake_convert(system, user, images=(), **kwargs):
            captured_systems.append(system)
            return json.dumps({
                "version": 1,
                "advanced": True,
                "mode": "auto",
                "task_types": [],
                "subject_definitions": [],
                "summary": "",
                "retention_analysis": [],
                "alignment": [],
                "style": "Live-action realism",
                "shots": [{
                    "number": 1,
                    "start_ms": 0,
                    "transition": "",
                    "style": "",
                    "composition": {"framing_id": "", "shot_size": "Medium shot", "framing": "Eye-level"},
                    "subject_state": {"summary": "Woman stands at the doorway", "gaze": "", "expression": "", "breathing": "", "posture": "", "hands": ""},
                    "action_chain": {
                        "initial_state": "",
                        "trigger": "",
                        "primary_action": "She opens the door",
                        "additional_actions": [],
                        "displacement": "",
                        "contact_or_reaction": "",
                        "final_state": "",
                    },
                    "camera_chain": {
                        "movement_id": "",
                        "variant_id": "",
                        "position": "",
                        "movement": "Push In",
                        "direction": "",
                        "secondary_movement_id": "",
                        "secondary_variant_id": "",
                        "secondary_movement": "",
                        "secondary_direction": "",
                        "speed": "slow",
                        "amplitude": "small",
                        "subject_followed": "",
                        "focus": "",
                        "depth_of_field": "Shallow bokeh background",
                    },
                    "environment_feedback": {"physical_response": "", "effects": []},
                    "lighting": {"lighting": "Warm tungsten", "light_direction": "", "colour_contrast": "", "reflections": "", "atmosphere": "", "materials": ""},
                    "continuity": {"continuity": "", "recovery": ""},
                    "dialogue": [],
                    "scene_sound": "",
                }],
                "overall_soundscape": "Quiet hallway.",
                "non_diegetic_music": "N/A",
            })

        asyncio.run(
            story_writer.convert_prompt_with_ai(
                "[Shot 1] Slow push-in medium shot with shallow bokeh as she opens the door.",
                advanced=True,
                backend_ctx={"generate_text": fake_convert},
            )
        )
        self.assertEqual(len(captured_systems), 1)
        conv_sys = captured_systems[0]
        self.assertIn("camera isolation", conv_sys.lower())
        for required_term in (
            "bokeh",
            "depth-of-field",
            "shots[].composition",
            "shots[].camera_chain",
            "subject_definitions",
            "retention_analysis",
            "subject_state",
            "action_chain",
            "lighting",
            "environment_feedback",
            "continuity",
        ):
            self.assertIn(required_term, conv_sys, f"convert_prompt_with_ai system prompt missing {required_term!r}")

    def test_idea_images_strip_raw_paths_and_non_data_urls(self):
        valid_data_url = "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
        tl = _base_timeline(
            [{"id": "b1", "frames": 107, "prompt": "", "seed": 1, "cut": False, "first": "", "last": ""}],
            story={
                "title": "Containment",
                "premise": "Test premise.",
                "rules": "",
                "template": "",
                "idea_images": [
                    {"label": "canary", "path": "/tmp/outside/canary.png"},
                    {"label": "ssrf", "url": "http://127.0.0.1:8080/internal.png"},
                    {"label": "https-ssrf", "url": "https://example.com/x.png"},
                    {"label": "file-ssrf", "url": "file:///etc/passwd"},
                    {"label": "valid-file", "file": {"filename": "mood.png", "subfolder": "", "type": "input"}, "path": "/etc/shadow"},
                    {"label": "valid-data", "url": valid_data_url},
                ],
                "continuity_notes": "",
            },
        )

        parsed = rules.parse(json.dumps(tl))
        for item in parsed.story_data["idea_images"]:
            self.assertNotIn("path", item)
            if "url" in item:
                self.assertEqual(item["url"], valid_data_url)

        collected = story_writer._collect_prompt_images(tl)
        self.assertEqual(len(collected), 2)
        self.assertEqual(collected[0]["label"], "valid-file")
        self.assertNotIn("path", collected[0])
        self.assertEqual(collected[0]["file"]["filename"], "mood.png")
        self.assertEqual(collected[1], {"label": "valid-data", "url": valid_data_url})

    def test_story_outline_blocks_out_of_root_canary_symlink_and_http_url(self):
        import os
        from PIL import Image

        input_dir = self.root / "input"
        temp_dir = self.root / "temp"
        outside_dir = self.root / "outside"
        for d in (input_dir, temp_dir, outside_dir):
            d.mkdir(parents=True, exist_ok=True)
        mock.patch.object(folder_paths, "get_input_directory", return_value=str(input_dir)).start()
        mock.patch.object(folder_paths, "get_temp_directory", return_value=str(temp_dir)).start()
        mock.patch.object(
            folder_paths,
            "get_directory_by_type",
            side_effect=lambda kind: str({"input": input_dir, "output": self.output_dir, "temp": temp_dir}[kind]),
        ).start()

        canary_path = outside_dir / "canary.png"
        Image.new("RGB", (64, 64), (17, 193, 97)).save(canary_path, format="PNG")

        idea_images = [
            {"label": "canary-outside-root", "path": str(canary_path)},
            {"label": "ssrf", "url": "http://127.0.0.1:8080/internal.png"},
        ]
        symlink_path = input_dir / "canary_link.png"
        try:
            os.symlink(canary_path, symlink_path)
            idea_images.append({
                "label": "canary-symlink",
                "file": {"filename": "canary_link.png", "subfolder": "", "type": "input"},
            })
        except (OSError, NotImplementedError):
            pass

        captured_messages = []

        async def fake_complete(base_url, model, messages, **kwargs):
            captured_messages.append(copy.deepcopy(messages))
            return json.dumps({
                "title": "Safe Outline",
                "continuity_notes": "Clean.",
                "beats": [{"beat": "Opening shot.", "seconds": 4, "join": "new_scene"}],
            })

        body = {
            "sync": True,
            "settings": {"base_url": "http://127.0.0.1:11434/v1", "model": "stub-vision", "pictures": True},
            "timeline": _base_timeline(
                [],
                story={
                    "title": "Canary Check",
                    "premise": "A quiet room at dawn.",
                    "rules": "",
                    "template": "",
                    "idea_images": idea_images,
                    "continuity_notes": "",
                },
            ),
        }

        with (
            mock.patch.object(story_backend.story_vram, "take_turn", new=mock.AsyncMock()),
            mock.patch.object(llm, "complete", side_effect=fake_complete),
            mock.patch.object(llm, "picture_url", wraps=llm.picture_url) as spy_pic,
        ):
            resp = asyncio.run(routes.story_outline(_FakeRequest(body)))
            self.assertEqual(resp.status, 200)
            spy_pic.assert_not_called()

        self.assertEqual(len(captured_messages), 1)
        openai_payload = llm._openai(captured_messages[0], pictures=True)
        for msg in openai_payload:
            content = msg.get("content")
            if isinstance(content, list):
                image_parts = [part for part in content if isinstance(part, dict) and part.get("type") == "image_url"]
                self.assertEqual(image_parts, [])


if __name__ == "__main__":
    unittest.main()
