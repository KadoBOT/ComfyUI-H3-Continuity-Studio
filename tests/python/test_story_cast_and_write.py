"""Comprehensive unit tests for AI Cast mutations, retention deduplication, expanded Story authoring,
POST /h3c/story/write, POST /h3c/story/cast, upgraded /h3c/story/outline and /h3c/story/ripple.
"""

import asyncio
import json
import unittest
from unittest import mock

from tests.continuity_support import enable_comfy_cpu

enable_comfy_cpu()

from h3_continuity import (  # noqa: E402
    routes,
    story_backend,
    story_bible,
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


class _FakeRouteTable:
    def __init__(self):
        self.registered = []

    def get(self, path):
        def _dec(fn):
            self.registered.append(("GET", path, fn))
            return fn
        return _dec

    def post(self, path):
        def _dec(fn):
            self.registered.append(("POST", path, fn))
            return fn
        return _dec

    def put(self, path):
        def _dec(fn):
            self.registered.append(("PUT", path, fn))
            return fn
        return _dec

    def delete(self, path):
        def _dec(fn):
            self.registered.append(("DELETE", path, fn))
            return fn
        return _dec


class StoryCastAndWriteTest(unittest.TestCase):
    def setUp(self):
        story_writer.WRITER_JOBS.jobs.clear()

    def tearDown(self):
        story_writer.WRITER_JOBS.jobs.clear()

    def test_expand_clip_cast_crud_text_only_binding_hallucinated_ref_strip_and_memory_promotion(self):
        async def scenario():
            tl = {
                "version": 1,
                "prompt": "35mm natural thriller",
                "pictures": [],
                "story": {"premise": "A diver meets a cavern stalker."},
                "boxes": [
                    {
                        "id": "b1",
                        "frames": 100,
                        "exact": True,
                        "seed": 1,
                        "memory": "scene",
                        "beat": "Hanna enters the flooded cavern and spots the Mire Stalker.",
                        "prompt": "",
                    },
                    {
                        "id": "b2",
                        "frames": 100,
                        "exact": True,
                        "seed": 2,
                        "memory": "off",
                        "beat": "Hanna backs toward the exit.",
                        "prompt": "",
                    },
                ],
            }

            async def fake_create(system, user, images, **kwargs):
                self.assertEqual(kwargs.get("response_format"), story_writer.CLIP_STRUCTURED_RESPONSE_FORMAT)
                self.assertIn("cast_updates", system)
                self.assertIn("Available reference picture slots: NONE", user)
                return json.dumps({
                    "subject_definitions": [
                        {
                            "label": "<Subject 1>",
                            "description": "Mire Stalker, tall bioluminescent swamp predator; appearance reference: @image1",
                        },
                        {
                            "label": "<Subject 2>",
                            "description": "Hanna, cave diver in yellow neoprene; appearance reference: @image2",
                        },
                    ],
                    "summary": {"task_types": ["reference generation"], "text": "Hanna faces the Mire Stalker."},
                    "retention_analysis": [
                        {"target": "<Subject 1>", "shots": [1], "scope": "", "relationship": "fully_preserved", "detail": "Consistent scales."},
                        {"target": "<Subject 2>", "shots": [1], "scope": "", "relationship": "fully_preserved", "detail": "Consistent neoprene."},
                    ],
                    "style": "Wet tungsten cave realism",
                    "shots": [
                        {
                            "number": 1,
                            "start_seconds": 0,
                            "transition": "",
                            "description": "<Subject 2> sweeps her headlamp across the flooded cavern and reveals <Subject 1>.",
                            "style": "",
                            "dialogue": [],
                            "scene_sound": "Dripping water and tense breathing.",
                        }
                    ],
                    "overall_soundscape": "Cavern echoes and lapping water.",
                    "non_diegetic_music": "N/A",
                    "cast_updates": {
                        "upsert": [
                            {
                                "id": "",
                                "name": "Mire Stalker",
                                "kind": "character",
                                "description": "Tall pale bioluminescent swamp predator with dripping tendrils.",
                                "voice": "Low wet clicking rasp.",
                                "pictures": ["image1"],
                                "looks": [],
                            },
                            {
                                "id": "",
                                "name": "Hanna",
                                "kind": "character",
                                "description": "Cave diver in scuffed yellow neoprene with brass headlamp.",
                                "voice": "Calm, steady alto.",
                                "pictures": [],
                                "looks": [],
                            },
                            {
                                "id": "",
                                "name": "Flooded Cavern",
                                "kind": "place",
                                "description": "Submerged limestone chamber slick with wet mineral veins.",
                                "voice": "",
                                "pictures": [],
                                "looks": [],
                            },
                        ],
                        "remove": [],
                        "style": "Wet tungsten cave realism",
                    },
                    "ending_summary": "Hanna freezes as the Mire Stalker raises its head.",
                    "cast": ["Mire Stalker", "Hanna"],
                    "place": "Flooded Cavern",
                    "sound_note": "Cavern echoes.",
                })

            res = await story_writer.expand_clip(tl, "b1", backend_ctx={"generate_text": fake_create})
            tl1 = res["timeline"]

            # 1. Cast entities & style created; hallucinated @image1 rejected
            entities = tl1["bible"]["entities"]
            self.assertEqual(len(entities), 3)
            by_name = {e["name"]: e for e in entities}
            self.assertEqual(by_name["Mire Stalker"]["pictures"], [])
            self.assertEqual(by_name["Mire Stalker"]["voice"], "Low wet clicking rasp.")
            self.assertEqual(by_name["Flooded Cavern"]["kind"], "place")
            self.assertEqual(tl1["bible"]["style"]["look"], "Wet tungsten cave realism")
            self.assertEqual(res["cast_changes"]["created"], ["Mire Stalker", "Hanna", "Flooded Cavern"])
            self.assertTrue(res["cast_changes"]["style_updated"])

            # 2. Hallucinated @image1/@image2 & dangling clauses stripped from prompt
            box1 = tl1["boxes"][0]
            self.assertNotIn("@image1", box1["prompt"])
            self.assertNotIn("@image2", box1["prompt"])
            self.assertNotIn("appearance reference:", box1["prompt"])

            # 3. Text-only entities STILL bound to box.cast + box.schedule + memory promoted to "cast"
            self.assertEqual(
                box1["cast"],
                {"<Subject 1>": by_name["Mire Stalker"]["id"], "<Subject 2>": by_name["Hanna"]["id"]},
            )
            self.assertEqual(box1["schedule"]["place"], by_name["Flooded Cavern"]["id"])
            self.assertEqual(
                set(box1["schedule"]["entities"]),
                {by_name["Mire Stalker"]["id"], by_name["Hanna"]["id"]},
            )
            self.assertEqual(box1["memory"], "cast")

            # 4. Follow-up: user adds a real picture slot image17 to Mire Stalker; AI updates Mire Stalker & removes Hanna
            tl1["pictures"] = [{"slot": "image17", "enabled": True, "label": "Stalker Ref"}]
            stalker_id = by_name["Mire Stalker"]["id"]
            hanna_id = by_name["Hanna"]["id"]
            by_name["Mire Stalker"]["pictures"] = ["image17"]

            async def fake_update_and_remove(system, user, images, **kwargs):
                self.assertIn("@image17", user)
                return json.dumps({
                    "subject_definitions": [
                        {"label": "<Subject 1>", "description": "Mire Stalker looming in shallow water; appearance reference: @image17"},
                    ],
                    "summary": {"task_types": ["reference generation"], "text": "Mire Stalker alone."},
                    "retention_analysis": [
                        {"target": "<Subject 1>", "shots": [1], "scope": "", "relationship": "fully_preserved", "detail": "Matches @image17."},
                    ],
                    "style": "",
                    "shots": [
                        {
                            "number": 1,
                            "start_seconds": 0,
                            "transition": "",
                            "description": "<Subject 1> glides through the dark chamber.",
                            "style": "",
                            "dialogue": [],
                            "scene_sound": "Water ripples.",
                        }
                    ],
                    "overall_soundscape": "Slow cavern water.",
                    "non_diegetic_music": "N/A",
                    "cast_updates": {
                        "upsert": [
                            {
                                "id": stalker_id,
                                "name": "Mire Stalker",
                                "kind": "character",
                                "description": "Tall pale bioluminescent swamp predator with glowing dorsal spines.",
                                "voice": "",
                                "pictures": [],
                                "looks": [{"from": "b2", "description": "Spines flaring bright cyan in darkness.", "pictures": ["image17", "image99"]}],
                            }
                        ],
                        "remove": [hanna_id],
                        "style": "",
                    },
                    "beat": "Mire Stalker stalks alone through the chamber.",
                    "ending_summary": "The stalker vanishes beneath the surface.",
                    "cast": ["Mire Stalker"],
                    "place": "Flooded Cavern",
                    "sound_note": "Water ripples.",
                })

            res2 = await story_writer.expand_clip(
                tl1, "b2", instruction="Focus only on Mire Stalker and remove Hanna from cast",
                backend_ctx={"generate_text": fake_update_and_remove},
            )
            tl2 = res2["timeline"]
            rem_ids = {e["id"] for e in tl2["bible"]["entities"]}
            self.assertNotIn(hanna_id, rem_ids)
            stalker_after = next(e for e in tl2["bible"]["entities"] if e["id"] == stalker_id)
            # Existing user picture image17 preserved even though AI passed pictures=[]
            self.assertEqual(stalker_after["pictures"], ["image17"])
            self.assertEqual(stalker_after["looks"], [{"from": "b2", "description": "Spines flaring bright cyan in darkness.", "pictures": ["image17"]}])
            # Stale Hanna link pruned from box 1's cast and schedule!
            self.assertNotIn(hanna_id, tl2["boxes"][0].get("cast", {}).values())
            self.assertNotIn(hanna_id, tl2["boxes"][0].get("schedule", {}).get("entities", []))
            # Explicit memory="off" on box 2 was preserved (NOT overwritten to "cast")!
            self.assertEqual(tl2["boxes"][1]["memory"], "off")
            self.assertEqual(res2["cast_changes"]["updated"], ["Mire Stalker"])
            self.assertEqual(res2["cast_changes"]["removed"], ["Hanna"])

            # 5. update_cast=False uses NO_CAST schema and ignores any cast_updates returned
            async def fake_no_cast(system, user, images, **kwargs):
                self.assertEqual(kwargs.get("response_format"), story_writer.CLIP_STRUCTURED_NO_CAST_RESPONSE_FORMAT)
                return json.dumps({
                    "subject_definitions": [],
                    "summary": {"task_types": [], "text": ""},
                    "retention_analysis": [],
                    "style": "",
                    "shots": [{"number": 1, "start_seconds": 0, "transition": "", "description": "Quiet water.", "style": "", "dialogue": [], "scene_sound": ""}],
                    "overall_soundscape": "Water.",
                    "non_diegetic_music": "N/A",
                    "cast_updates": {"upsert": [{"id": "", "name": "Ignored Ghost", "kind": "character", "description": "Nope", "voice": "", "pictures": [], "looks": []}], "remove": [], "style": "Ignored"},
                    "ending_summary": "Still water.",
                    "cast": [],
                    "place": "",
                    "sound_note": "",
                })

            res3 = await story_writer.expand_clip(
                tl2, "b2", force=True, update_cast=False, backend_ctx={"generate_text": fake_no_cast}
            )
            self.assertNotIn("Ignored Ghost", [e["name"] for e in res3["timeline"]["bible"]["entities"]])
            self.assertEqual(res3["cast_changes"], story_writer._empty_cast_changes())

        asyncio.run(scenario())

    def test_retention_deduplication_prevents_poc_monster_duplicate_lines(self):
        # Exact reproduction of the `poc monster` bug: bare "Subject 1" + repeated boilerplate lines
        messy_prompt = (
            "subject_definitions:\n"
            "<Subject 1> is a shadowy swamp creature.\n"
            "<Subject 2> is a frightened hiker.\n\n"
            "summary:\n"
            "[reference generation] Hiker meets creature.\n\n"
            "retention_analysis:\n"
            "Subject 1 maintains consistent silhouette across shots 1, 2.\n"
            "<Subject 1> maintains consistent appearance and identity across shots 1, 2.\n"
            "<Subject 1> maintains consistent appearance and identity across shots 1, 2.\n"
            "Subject 2 maintains consistent raincoat across shots 1.\n"
            "<Subject 2> maintains consistent appearance and identity across shots 1.\n\n"
            "detailed_description:\n"
            "[Shot 1] <Subject 2> steps back from <Subject 1>.\n"
            "[Shot 2] At 00:02.000, <Subject 1> lunges forward.\n\n"
            "overall_soundscape:\n"
            "Swamp crickets.\n\n"
            "non_diegetic_music:\n"
            "N/A"
        )
        once = story_writer._ensure_canonical_h3_structure(messy_prompt)
        twice = story_writer._ensure_canonical_h3_structure(once)
        self.assertEqual(once, twice)

        ret_block = once.split("retention_analysis:\n", 1)[1].split("\n\ndetailed_description:", 1)[0]
        ret_lines = [ln.strip() for ln in ret_block.splitlines() if ln.strip()]
        # Exactly one normalized line per subject — bare Subject 1 normalized to <Subject 1> and boilerplate dropped!
        self.assertEqual(len(ret_lines), 2)
        self.assertTrue(ret_lines[0].startswith("<Subject 1> maintains consistent silhouette"))
        self.assertTrue(ret_lines[1].startswith("<Subject 2> maintains consistent raincoat"))

    def test_outline_starter_blank_clip_pacing_backfill_place_and_replace_existing(self):
        async def scenario():
            # 1. Starter 1-clip untouched blank timeline must be treated as creating=True!
            starter_tl = {
                "version": 1,
                "prompt": "",
                "pictures": [],
                "story": {
                    "premise": "A courier races a train across an abandoned pier.",
                    "total_seconds": 15,
                    "pacing": "fast",
                    "clip_count": 3,
                    "dialogue_mode": "minimal",
                    "dialogue_language": "English",
                    "audio_mood": "driving percussion and coastal wind",
                    "prompt_detail": "advanced",
                },
                "audio_clips": [
                    {"slot": "audio1", "description": "Pulse Theme", "start": 0.0, "source_start": 0.0, "duration": 15.0}
                ],
                "timed_text": {
                    "version": 1,
                    "source_name": "titles.srt",
                    "direction": "On-screen chapter title",
                    "source_sha256": "a" * 64,
                    "enabled": True,
                    "sync_audio": False,
                    "audio_slot": "audio1",
                    "start": 0.0,
                    "source_start": 0.0,
                    "duration": 15.0,
                    "cues": [{"id": "c1", "text": "CHAPTER ONE", "start": 0.0, "end": 2.0}],
                },
                "boxes": [
                    {"id": "starter1", "frames": 100, "exact": True, "seed": 1, "prompt": "", "beat": ""}
                ],
            }
            captured_user = {}

            async def fake_outline(system, user, images, **kwargs):
                captured_user["system"] = system
                captured_user["user"] = user
                return json.dumps({
                    "title": "Pier Run",
                    "continuity_notes": "Wet wood planks, sunset glare.",
                    "style": "Crisp handheld anamorphic dusk realism",
                    "cast_updates": {
                        "upsert": [
                            {
                                "id": "",
                                "name": "Mara",
                                "kind": "character",
                                "description": "Courier in red windbreaker carrying a steel satchel.",
                                "voice": "Breathless urgent mezzo.",
                                "pictures": [],
                                "looks": [],
                            }
                        ],
                        "remove": [],
                        "style": "Crisp handheld anamorphic dusk realism",
                    },
                    "suggestions": [
                        {"kind": "character", "name": "Mara", "reason": "Add a portrait ref for consistent red windbreaker."}
                    ],
                    "beats": [
                        {"beat": "Mara sprints onto the pier.", "seconds": 4.0, "join": "new_scene", "cast": ["Mara"], "place": "Abandoned Pier"},
                        {"beat": "A cargo train horn roars beside her.", "seconds": 5.0, "join": "continue", "cast": ["Mara"], "place": "Abandoned Pier"},
                        {"beat": "Mara leaps onto the caboose ladder.", "seconds": 6.0, "join": "cut", "cast": ["Mara"], "place": "Abandoned Pier"},
                    ],
                })

            res = await story_writer.outline(starter_tl, backend_ctx={"generate_text": fake_outline})
            out_tl = res["timeline"]
            # Starter blank clip replaced with 3 newly planned clips
            self.assertEqual(len(out_tl["boxes"]), 3)
            self.assertNotEqual(out_tl["boxes"][0]["id"], "starter1")
            # Prompt injected pacing, duration, clip_count, audio_mood, dialogue_mode, audio_clips, timed_text
            self.assertIn("15", captured_user["user"])
            self.assertIn("Fast pacing:", captured_user["user"])
            self.assertIn("3 beat(s)", captured_user["user"])
            self.assertIn("driving percussion and coastal wind", captured_user["user"])
            self.assertIn("Pulse Theme", captured_user["user"])
            self.assertIn("CHAPTER ONE", captured_user["user"])
            # Missing place "Abandoned Pier" auto-created instead of silently dropped!
            ent_by_name = {e["name"]: e for e in out_tl["bible"]["entities"]}
            self.assertIn("Mara", ent_by_name)
            self.assertIn("Abandoned Pier", ent_by_name)
            self.assertEqual(ent_by_name["Abandoned Pier"]["kind"], "place")
            self.assertEqual(out_tl["bible"]["style"]["look"], "Crisp handheld anamorphic dusk realism")
            self.assertEqual(out_tl["boxes"][0]["schedule"]["place"], ent_by_name["Abandoned Pier"]["id"])
            self.assertEqual(len(res["suggestions"]), 1)

            # Persisted timeline.story fields survive timeline.parse() round-trip!
            parsed = rules.parse(json.dumps(out_tl))
            self.assertEqual(parsed.story_data["total_seconds"], 15)
            self.assertEqual(parsed.story_data["pacing"], "fast")
            self.assertEqual(parsed.story_data["clip_count"], 3)
            self.assertEqual(parsed.story_data["dialogue_mode"], "minimal")
            self.assertEqual(parsed.story_data["dialogue_language"], "English")
            self.assertEqual(parsed.story_data["audio_mood"], "driving percussion and coastal wind")
            self.assertEqual(parsed.story_data["prompt_detail"], "advanced")

            # 2. replace_existing=True protects rendered clips while replacing unrendered clips!
            out_tl["boxes"][0]["prompt"] = "Rendered clip 1 prompt"
            out_tl["boxes"][1]["prompt"] = "Draft clip 2"
            out_tl["boxes"][2]["prompt"] = "Draft clip 3"
            rendered_id = out_tl["boxes"][0]["id"]

            async def fake_replace(system, user, images, **kwargs):
                return json.dumps({
                    "title": "Pier Run Revised",
                    "continuity_notes": "Storm hits mid-run.",
                    "style": "",
                    "cast_updates": {"upsert": [], "remove": [], "style": ""},
                    "suggestions": [],
                    "beats": [
                        {"beat": "Rain bursts over the tracks.", "seconds": 5.0, "join": "continue", "cast": ["Mara"], "place": "Abandoned Pier"},
                    ],
                })

            rep = await story_writer.outline(
                out_tl,
                replace_existing=True,
                rendered_ids={rendered_id},
                backend_ctx={"generate_text": fake_replace},
            )
            rep_boxes = rep["timeline"]["boxes"]
            self.assertEqual(len(rep_boxes), 2)
            self.assertEqual(rep_boxes[0]["id"], rendered_id)
            self.assertEqual(rep_boxes[0]["prompt"], "Rendered clip 1 prompt")
            self.assertEqual(rep_boxes[1]["beat"], "Rain bursts over the tracks.")

        asyncio.run(scenario())

    def test_write_story_full_empty_prompts_unrendered_and_route_with_cancel(self):
        async def scenario():
            starter_tl = {
                "version": 1,
                "prompt": "",
                "pictures": [],
                "story": {"premise": "A clockmaker fixes a frozen tower clock."},
                "boxes": [{"id": "blank0", "frames": 100, "exact": True, "seed": 1, "prompt": "", "beat": ""}],
            }
            call_count = {"n": 0}
            progress_events = []

            class _FakeJob:
                stage = ""

                def report(self, msg, *, stage=None, current=None, total=None):
                    if stage is not None:
                        self.stage = stage
                    progress_events.append((stage, current, total, msg))

            async def fake_gen(system, user, images, **kwargs):
                call_count["n"] += 1
                if kwargs.get("response_format") == story_writer.OUTLINE_RESPONSE_FORMAT:
                    return json.dumps({
                        "title": "Frozen Clock",
                        "continuity_notes": "Brass gears, snow outside.",
                        "style": "Warm brass workshop realism",
                        "cast_updates": {
                            "upsert": [{"id": "", "name": "Otto", "kind": "character", "description": "Elderly clockmaker with magnifying loupe.", "voice": "", "pictures": [], "looks": []}],
                            "remove": [],
                            "style": "Warm brass workshop realism",
                        },
                        "suggestions": [{"kind": "character", "name": "Otto", "reason": "Portrait ref helpful."}],
                        "beats": [
                            {"beat": "Otto inspects the jammed pendulum.", "seconds": 4.0, "join": "new_scene", "cast": ["Otto"], "place": "Clock Tower"},
                            {"beat": "The gears groan and resume ticking.", "seconds": 4.0, "join": "continue", "cast": ["Otto"], "place": "Clock Tower"},
                        ],
                    })
                return json.dumps({
                    "subject_definitions": [{"label": "<Subject 1>", "description": "Otto with brass loupe."}],
                    "summary": {"task_types": ["reference generation"], "text": "Otto works the gears."},
                    "retention_analysis": [{"target": "<Subject 1>", "shots": [1], "scope": "", "relationship": "fully_preserved", "detail": "Consistent loupe."}],
                    "style": "",
                    "shots": [{"number": 1, "start_seconds": 0, "transition": "", "description": "<Subject 1> nudges the brass gear.", "style": "", "dialogue": [], "scene_sound": "Click."}],
                    "overall_soundscape": "Clockwork ticks.",
                    "non_diegetic_music": "N/A",
                    "cast_updates": {"upsert": [], "remove": [], "style": ""},
                    "ending_summary": "Gears begin to move.",
                    "cast": ["Otto"],
                    "place": "Clock Tower",
                    "sound_note": "Tick.",
                })

            job = _FakeJob()
            res = await story_writer.write_story(
                starter_tl,
                scope="full",
                total_seconds=8,
                clip_count=2,
                backend_ctx={"generate_text": fake_gen, "job": job},
            )
            self.assertEqual(len(res["expanded_box_ids"]), 2)
            self.assertEqual(len(res["timeline"]["boxes"]), 2)
            self.assertTrue(all(b["prompt"].strip() for b in res["timeline"]["boxes"]))
            self.assertEqual(res["failed"], [])
            self.assertIn("Otto", res["cast_changes"]["created"])
            self.assertIn("Clock Tower", res["cast_changes"]["created"])
            self.assertEqual(len(res["suggestions"]), 1)
            stages = [ev[0] for ev in progress_events]
            self.assertIn("outline", stages)
            self.assertIn("expand", stages)

            # scope="empty_prompts" skips clips that already have prompts and skips outline
            tl_partial = res["timeline"]
            tl_partial["boxes"][1]["prompt"] = ""
            res_empty = await story_writer.write_story(
                tl_partial,
                scope="empty_prompts",
                backend_ctx={"generate_text": fake_gen},
            )
            self.assertEqual(res_empty["expanded_box_ids"], [tl_partial["boxes"][1]["id"]])

            # scope="unrendered" skips rendered clips
            rendered_id = tl_partial["boxes"][0]["id"]
            res_unrend = await story_writer.write_story(
                tl_partial,
                scope="unrendered",
                rendered_ids={rendered_id},
                backend_ctx={"generate_text": fake_gen},
            )
            self.assertEqual(res_unrend["expanded_box_ids"], [tl_partial["boxes"][1]["id"]])

            # Route POST /h3c/story/write + polling + cancel
            gate = asyncio.Event()

            async def slow_write(*args, **kwargs):
                await gate.wait()
                return {"timeline": starter_tl, "notes": [], "suggestions": [], "cast_changes": story_writer._empty_cast_changes(), "expanded_box_ids": []}

            with mock.patch.object(story_writer, "write_story", side_effect=slow_write):
                start_resp = await routes.story_write(_FakeRequest({"timeline": starter_tl, "scope": "full"}))
                started = json.loads(start_resp.text)
                self.assertTrue(started["ok"])
                self.assertEqual(started["kind"], "write")
                job_id = started["job"]
                self.assertEqual(started["job_id"], job_id)
                poll_resp = await routes.story_job_view(_FakeRequest(query={"id": job_id}))
                polled = json.loads(poll_resp.text)
                self.assertEqual(polled["state"], "running")
                cancel_resp = await routes.story_cancel(_FakeRequest({"job": job_id}))
                self.assertTrue(json.loads(cancel_resp.text)["ok"])
                await asyncio.sleep(0.05)
                polled_after = json.loads((await routes.story_job_view(_FakeRequest(query={"id": job_id}))).text)
                self.assertEqual(polled_after["state"], "cancelled")

        asyncio.run(scenario())

    def test_generate_cast_poc_monster_extraction_binding_and_route(self):
        async def scenario():
            # Reproduces the exact user-reported `poc monster` project state!
            poc_tl = {
                "version": 1,
                "prompt": "Moody rainy alley horror",
                "pictures": [],
                "bible": None,
                "story": {"premise": "A stray hound confronts a rain-slicked shadow monster in an alley."},
                "boxes": [
                    {
                        "id": "c1",
                        "frames": 100,
                        "exact": True,
                        "seed": 1,
                        "memory": "scene",
                        "beat": "Shadow Monster emerges beneath a flickering streetlamp.",
                        "prompt": (
                            "subject_definitions:\n"
                            "<Subject 1> is a towering rain-slicked shadow monster with amber eyes; appearance reference: @image1\n"
                            "<Subject 2> is a wiry stray hound with a torn collar; appearance reference: @image2\n\n"
                            "summary:\n"
                            "[reference generation] Hound faces the monster.\n\n"
                            "retention_analysis:\n"
                            "Subject 1 keeps towering wet silhouette across shots 1.\n"
                            "<Subject 1> maintains consistent appearance and identity across shots 1.\n\n"
                            "detailed_description:\n"
                            "[Shot 1] <Subject 2> snarls at <Subject 1> under the streetlamp.\n\n"
                            "overall_soundscape:\n"
                            "Heavy rain.\n\n"
                            "non_diegetic_music:\n"
                            "N/A"
                        ),
                    }
                ],
            }

            async def fake_cast_llm(system, user, images, **kwargs):
                self.assertEqual(kwargs.get("response_format"), story_writer.CAST_RESPONSE_FORMAT)
                self.assertIn("Mode: EXTRACT", system)
                return json.dumps({
                    "cast_updates": {
                        "upsert": [
                            {
                                "id": "",
                                "name": "Shadow Monster",
                                "kind": "character",
                                "description": "Towering rain-slicked dark creature with glowing amber eyes.",
                                "voice": "Deep guttural wet hiss.",
                                "pictures": ["image1"],  # hallucinated -> must be stripped!
                                "looks": [],
                            },
                            {
                                "id": "",
                                "name": "Stray Hound",
                                "kind": "character",
                                "description": "Wiry dark-furred stray hound wearing a torn leather collar.",
                                "voice": "",
                                "pictures": [],
                                "looks": [],
                            },
                            {
                                "id": "",
                                "name": "Rainy Alley",
                                "kind": "place",
                                "description": "Narrow brick alley slick with puddles under a flickering sodium lamp.",
                                "voice": "",
                                "pictures": [],
                                "looks": [],
                            },
                        ],
                        "remove": [],
                        "style": "Gritty wet sodium-lit noir realism",
                    },
                    "clip_bindings": [
                        {
                            "box_id": "c1",
                            "cast": ["Shadow Monster", "Stray Hound"],
                            "place": "Rainy Alley",
                            "subject_links": [
                                {"label": "<Subject 1>", "entity": "Shadow Monster"},
                                {"label": "<Subject 2>", "entity": "Stray Hound"},
                            ],
                        }
                    ],
                    "notes": ["Extracted 3 entities from Clip 1."],
                })

            res = await story_writer.generate_cast(
                poc_tl, mode="extract", bind_clips=True, backend_ctx={"generate_text": fake_cast_llm}
            )
            tl_out = res["timeline"]
            self.assertEqual(res["bound_box_ids"], ["c1"])
            self.assertEqual(len(tl_out["bible"]["entities"]), 3)
            self.assertEqual(tl_out["bible"]["style"]["look"], "Gritty wet sodium-lit noir realism")
            by_name = {e["name"]: e for e in tl_out["bible"]["entities"]}
            self.assertEqual(by_name["Shadow Monster"]["pictures"], [])

            box = tl_out["boxes"][0]
            self.assertNotIn("@image1", box["prompt"])
            self.assertNotIn("@image2", box["prompt"])
            self.assertNotIn("appearance reference:", box["prompt"])
            self.assertEqual(
                box["cast"],
                {"<Subject 1>": by_name["Shadow Monster"]["id"], "<Subject 2>": by_name["Stray Hound"]["id"]},
            )
            self.assertEqual(box["schedule"]["place"], by_name["Rainy Alley"]["id"])
            self.assertEqual(box["memory"], "cast")

            # Check retention deduplication ran cleanly AND story_bible.status() now reports 0 unlinked subjects!
            ret_block = box["prompt"].split("retention_analysis:\n", 1)[1].split("\n\ndetailed_description:", 1)[0]
            ret_lines = [ln.strip() for ln in ret_block.splitlines() if ln.strip()]
            self.assertEqual(len(ret_lines), 2)
            status = story_bible.handle({"action": "status", "timeline": tl_out})
            self.assertTrue(status["ok"])
            self.assertTrue(all(s["state"] == "linked" for s in status["subjects"]))

            # Route POST /h3c/story/cast round-trip
            with mock.patch.object(story_writer, "generate_cast", return_value=res):
                resp = await routes.story_cast(_FakeRequest({"timeline": poc_tl, "mode": "extract"}))
                started = json.loads(resp.text)
                self.assertTrue(started["ok"])
                self.assertEqual(started["kind"], "cast")
                await asyncio.sleep(0.05)
                done = json.loads((await routes.story_job_view(_FakeRequest(query={"id": started["job"]}))).text)
                self.assertEqual(done["state"], "done")
                self.assertEqual(done["result"]["bound_box_ids"], ["c1"])

        asyncio.run(scenario())

    def test_ripple_all_unexpanded_sync_outline_granular_thinking_and_route_registration(self):
        async def scenario():
            tl = {
                "version": 1,
                "prompt": "",
                "pictures": [],
                "story": {"premise": "Two siblings cross a frozen lake.", "prompt_detail": "standard"},
                "boxes": [
                    {"id": "b1", "frames": 60, "exact": True, "seed": 1, "beat": "Step onto ice", "prompt": "Manual clip", "prompt_origin": "manual"},
                    {"id": "b2", "frames": 60, "exact": True, "seed": 2, "beat": "Ice cracks", "prompt": ""},
                    {"id": "b3", "frames": 60, "exact": True, "seed": 3, "beat": "Reach shore", "prompt": "Old AI prompt", "story_outdated": True},
                ],
            }

            async def fake_expand_reply(system, user, images, **kwargs):
                return json.dumps({
                    "subject_definitions": [],
                    "summary": {"task_types": [], "text": ""},
                    "retention_analysis": [],
                    "style": "",
                    "shots": [{"number": 1, "start_seconds": 0, "transition": "", "description": "Wide shot of frozen lake.", "style": "", "dialogue": [], "scene_sound": "Creaking ice."}],
                    "overall_soundscape": "Wind and creaking ice.",
                    "non_diegetic_music": "N/A",
                    "cast_updates": {"upsert": [], "remove": [], "style": ""},
                    "ending_summary": "Crossed safely.",
                    "cast": [],
                    "place": "",
                    "sound_note": "Wind.",
                })

            # ripple_downstream with all_unexpanded=True and from_box_id=None
            rip = await story_writer.ripple_downstream(
                tl,
                None,
                all_unexpanded=True,
                update_cast=True,
                backend_ctx={"generate_text": fake_expand_reply},
            )
            self.assertEqual(rip["expanded_box_ids"], ["b2", "b3"])
            self.assertEqual(rip["updated"], ["b2", "b3"])
            self.assertEqual(rip["timeline"]["boxes"][0]["prompt"], "Manual clip")
            self.assertTrue(rip["timeline"]["boxes"][1]["prompt"].strip())
            self.assertFalse(rip["timeline"]["boxes"][2]["story_outdated"])

            # POST /h3c/story/ripple accepts all_unexpanded=True without from_box_id
            with mock.patch.object(story_writer, "ripple_downstream", return_value=rip) as mock_rip:
                resp = await routes.story_ripple(
                    _FakeRequest({"timeline": tl, "all_unexpanded": True, "advanced": True, "update_cast": False})
                )
                started = json.loads(resp.text)
                self.assertTrue(started["ok"])
                await asyncio.sleep(0.05)
                _, kwargs = mock_rip.call_args
                self.assertTrue(kwargs["all_unexpanded"])
                self.assertTrue(kwargs["advanced"])
                self.assertFalse(kwargs["update_cast"])

            # POST /h3c/story/outline supports sync=True
            with mock.patch.object(
                story_writer,
                "outline",
                return_value={"timeline": tl, "title": "Frozen Lake", "beats": [], "notes": [], "suggestions": [], "cast_changes": story_writer._empty_cast_changes()},
            ):
                sync_resp = await routes.story_outline(_FakeRequest({"timeline": tl, "sync": True}))
                self.assertEqual(sync_resp.status, 200)
                sync_data = json.loads(sync_resp.text)
                self.assertTrue(sync_data["ok"])
                self.assertEqual(sync_data["title"], "Frozen Lake")

            # Granular thinking levels validated cleanly by story_backend
            for effort in ("off", "on", "minimal", "low", "medium", "high", "xhigh", "max"):
                normalized = story_backend._normalize_settings({"thinking": effort})
                self.assertEqual(normalized["thinking"], effort)

            # Route registration includes POST /h3c/story/write and POST /h3c/story/cast
            fake_routes = _FakeRouteTable()
            fake_instance = mock.MagicMock()
            fake_instance.routes = fake_routes
            fake_server = mock.MagicMock()
            fake_server.PromptServer = mock.MagicMock(instance=fake_instance)
            with mock.patch.dict("sys.modules", {"server": fake_server}), \
                 mock.patch("h3_continuity.scene_map.register"), \
                 mock.patch("h3_continuity.timeline_api.routes.runtime", return_value=mock.MagicMock()), \
                 mock.patch("h3_continuity.timeline_api.routes.register"):
                self.assertTrue(routes.register())
            registered_post = {path for method, path, _ in fake_routes.registered if method == "POST"}
            self.assertIn("/h3c/story/write", registered_post)
            self.assertIn("/h3c/story/cast", registered_post)

        asyncio.run(scenario())

    def test_outline_and_write_story_preserve_tracks_mode_and_prune_stale_overlap_switches(self):
        async def scenario():
            # 1. Tracks-mode starter-blank timeline (1 untouched blank unrendered clip)
            tracks_starter = {
                "version": 1,
                "requires": ["timeline-tracks-1"],
                "tracks": [
                    {"id": "v1", "type": "video", "name": "Video 1"},
                    {"id": "v2", "type": "video", "name": "Video 2"},
                ],
                "prompt": "",
                "pictures": [],
                "story": {"premise": "A messenger runs through a sunlit market."},
                "boxes": [
                    {"id": "starter1", "track": "v1", "start": 0, "frames": 100, "exact": True, "seed": 1, "prompt": "", "beat": ""}
                ],
            }

            async def fake_tracks_outline(system, user, images, **kwargs):
                return json.dumps({
                    "title": "Market Sprint",
                    "continuity_notes": "Warm sun, spice stalls.",
                    "style": "Warm handheld daylight realism",
                    "cast_updates": {
                        "upsert": [{"id": "", "name": "Nadia", "kind": "character", "description": "Courier in linen tunic.", "voice": "", "pictures": [], "looks": []}],
                        "remove": [],
                        "style": "Warm handheld daylight realism",
                    },
                    "suggestions": [],
                    "beats": [
                        {"beat": "Nadia weaves past spice stalls.", "seconds": 4.0, "join": "new_scene", "cast": ["Nadia"], "place": "Market Square"},
                        {"beat": "She vaults over a wooden cart.", "seconds": 4.0, "join": "continue", "cast": ["Nadia"], "place": "Market Square"},
                    ],
                })

            out_res = await story_writer.outline(tracks_starter, backend_ctx={"generate_text": fake_tracks_outline})
            out_tl = out_res["timeline"]
            # Must parse cleanly through timeline.parse() / tracks.validate_data()!
            parsed = rules.parse(json.dumps(out_tl))
            self.assertEqual(len(parsed.boxes), 2)
            self.assertEqual(out_tl["boxes"][0]["track"], "v1")
            self.assertEqual(out_tl["boxes"][0]["start"], 0)
            self.assertEqual(out_tl["boxes"][1]["track"], "v1")
            self.assertEqual(out_tl["boxes"][1]["start"], out_tl["boxes"][0]["frames"])

            # 2. replace_existing=True on tracks-mode with 1 rendered box on v1 + 1 unrendered overlap box on v2 + overlap_switch
            rendered_id = out_tl["boxes"][0]["id"]
            out_tl["boxes"][0]["prompt"] = "Rendered opener"
            out_tl["boxes"][1]["track"] = "v2"
            out_tl["boxes"][1]["start"] = 20
            out_tl["boxes"][1]["prompt"] = "Unrendered B-roll"
            out_tl["overlap_switches"] = [
                {"id": "sw1", "from": rendered_id, "to": out_tl["boxes"][1]["id"], "at": 40, "fade": 4, "sound": "screen"}
            ]
            # Sanity-check input is valid tracks-mode before replacing
            rules.parse(json.dumps(out_tl))

            rep_res = await story_writer.outline(
                out_tl,
                replace_existing=True,
                rendered_ids={rendered_id},
                backend_ctx={"generate_text": fake_tracks_outline},
            )
            rep_tl = rep_res["timeline"]
            # Stale overlap_switch referencing replaced box must be pruned, new boxes placed after rendered box on v1!
            self.assertEqual(rep_tl["overlap_switches"], [])
            parsed_rep = rules.parse(json.dumps(rep_tl))
            self.assertEqual(len(parsed_rep.boxes), 3)
            self.assertEqual(rep_tl["boxes"][0]["id"], rendered_id)
            self.assertEqual(rep_tl["boxes"][0]["start"], 0)
            self.assertEqual(rep_tl["boxes"][1]["track"], "v1")
            self.assertEqual(rep_tl["boxes"][1]["start"], rep_tl["boxes"][0]["frames"])
            self.assertEqual(rep_tl["boxes"][2]["track"], "v1")
            self.assertEqual(rep_tl["boxes"][2]["start"], rep_tl["boxes"][0]["frames"] + rep_tl["boxes"][1]["frames"])

        asyncio.run(scenario())

    def test_auto_replace_existing_adapts_duration_while_protecting_rendered_clips(self):
        async def scenario():
            def _make_rendered_8s_tl(*, tracks_mode: bool = False):
                rendered_box = {
                    "id": "l6uk9w",
                    "frames": 192,
                    "prompt": "Original rendered 8s Character 1 prompt",
                    "seed": 42,
                    "cut": True,
                    "first": "",
                    "last": "",
                    "memory": "cast",
                    "beat": "Original rendered 8s orbit around the monster.",
                    "ending_summary": "At 8.0 seconds, the monster turns toward the hex-seal hatch.",
                    "schedule": {"entities": ["e1"], "place": "e2"},
                    "prompt_origin": "ai",
                }
                if tracks_mode:
                    rendered_box["track"] = "v1"
                    rendered_box["start"] = 0
                tl = {
                    "version": 1,
                    "prompt": "Anime sci-fi containment hall",
                    "pictures": [],
                    "bible": {
                        "entities": [
                            {"id": "e1", "kind": "character", "name": "VEX-9", "description": "Armored biomech monster.", "voice": "", "pictures": [], "looks": []},
                            {"id": "e2", "kind": "place", "name": "Containment Hall", "description": "Flooded concrete chamber.", "voice": "", "pictures": [], "looks": []},
                        ],
                        "next": 3,
                    },
                    "story": {
                        "title": "poc monster",
                        "premise": "Showcasing a futuristic monster.",
                        "rules": "Slow orbit around a monster. Heavy usage of camera cuts and macro shots.",
                        "format": "Anime",
                        "total_seconds": 15,
                        "pacing": "auto",
                        "clip_count": 0,
                        "dialogue_mode": "none",
                        "prompt_detail": "standard",
                    },
                    "boxes": [rendered_box],
                }
                if tracks_mode:
                    tl["requires"] = ["timeline-tracks-1"]
                    tl["tracks"] = [
                        {"id": "v1", "type": "video", "name": "Video 1"},
                        {"id": "v2", "type": "video", "name": "Video 2"},
                    ]
                return tl

            # (a) 1 rendered 8s clip + total_seconds=15 + replace_existing=None (flat AND tracks modes)
            for tracks_mode in (False, True):
                tl_in = _make_rendered_8s_tl(tracks_mode=tracks_mode)
                orig_rendered = json.loads(json.dumps(tl_in["boxes"][0]))
                seen_outline_users = []
                expanded_prompt_users = []

                async def fake_write_llm(system, user, images, **kwargs):
                    if kwargs.get("response_format") == story_writer.OUTLINE_RESPONSE_FORMAT:
                        seen_outline_users.append(user)
                        return json.dumps({
                            "title": "poc monster",
                            "continuity_notes": "Continuous orbit into macro claw reveal.",
                            "style": "",
                            "cast_updates": {"upsert": [], "remove": [], "style": ""},
                            "suggestions": [],
                            "beats": [
                                {"beat": "Orbit continues as VEX-9 shifts its talons toward the hatch.", "seconds": 3.5, "join": "continue", "cast": ["VEX-9"], "place": "Containment Hall"},
                                {"beat": "Macro cut to sparks erupting from the hex-seal lock.", "seconds": 3.5, "join": "cut", "cast": ["VEX-9"], "place": "Containment Hall"},
                            ],
                        })
                    expanded_prompt_users.append(user)
                    return json.dumps({
                        "subject_definitions": [{"label": "<Subject 1>", "description": "VEX-9 armored biomech monster."}],
                        "summary": {"task_types": ["reference generation"], "text": "VEX-9 continues toward the hatch."},
                        "retention_analysis": [{"target": "<Subject 1>", "shots": [1], "scope": "", "relationship": "fully_preserved", "detail": "Consistent armor."}],
                        "style": "Crisp anime cel shading",
                        "shots": [{"number": 1, "start_seconds": 0, "transition": "", "description": "<Subject 1> shifts weight across the flooded hall.", "style": "", "dialogue": [], "scene_sound": "Metal groan."}],
                        "overall_soundscape": "Low hum and dripping water.",
                        "non_diegetic_music": "N/A",
                        "cast_updates": {"upsert": [], "remove": [], "style": ""},
                        "ending_summary": "VEX-9 looms right in front of the hatch.",
                        "cast": ["VEX-9"],
                        "place": "Containment Hall",
                        "sound_note": "Metal groan.",
                    })

                res = await story_writer.write_story(
                    tl_in,
                    scope="full",
                    replace_existing=None,
                    rendered_ids={"l6uk9w"},
                    backend_ctx={"generate_text": fake_write_llm},
                )
                out_tl = res["timeline"]
                self.assertEqual(len(seen_outline_users), 1)
                # Prompt asked for remaining ~7.0s (not 15s) and included rendered clip read-only context
                self.assertIn("7.0 seconds", seen_outline_users[0])
                self.assertIn("8.0s", seen_outline_users[0])
                self.assertIn("Original rendered 8s orbit around the monster.", seen_outline_users[0])
                self.assertIn("At 8.0 seconds, the monster turns toward the hex-seal hatch.", seen_outline_users[0])

                # Rendered clip 0 is completely untouched
                self.assertEqual(out_tl["boxes"][0], orig_rendered)
                # New unrendered clips were added to reach ~15s total
                self.assertEqual(len(out_tl["boxes"]), 3)
                total_s = sum(story_writer._box_visible_frames(b) for b in out_tl["boxes"]) / story_writer.FPS
                self.assertAlmostEqual(total_s, 15.0, delta=0.6)
                # First new clip continues smoothly from rendered clip (cut=False)
                self.assertFalse(out_tl["boxes"][1]["cut"])
                self.assertTrue(out_tl["boxes"][2]["cut"])
                # write_story expanded ONLY the newly created clips (never l6uk9w)
                new_ids = [out_tl["boxes"][1]["id"], out_tl["boxes"][2]["id"]]
                self.assertEqual(res["expanded_box_ids"], new_ids)
                self.assertNotIn("l6uk9w", res["expanded_box_ids"])
                self.assertTrue(all(b["prompt"].strip() for b in out_tl["boxes"][1:]))
                self.assertTrue(any("Preserved 1 already-rendered clip(s)" in n for n in res["notes"]))

                # Must pass timeline.parse() AND plan_box() cleanly in both flat and tracks modes!
                parsed = rules.parse(json.dumps(out_tl))
                self.assertEqual(len(parsed.boxes), 3)
                for idx in range(len(parsed.boxes)):
                    rules.plan_box(parsed, idx, 39, True, 768, 512, 768, [], [])
                if tracks_mode:
                    self.assertEqual(out_tl["boxes"][1]["track"], "v1")
                    self.assertEqual(out_tl["boxes"][1]["start"], 192)
                    self.assertEqual(out_tl["boxes"][2]["track"], "v1")
                    self.assertEqual(out_tl["boxes"][2]["start"], 192 + out_tl["boxes"][1]["frames"])

            # Verify clip_count remaining cap when protected_rendered is present
            tl_cc = _make_rendered_8s_tl(tracks_mode=False)
            tl_cc["story"]["clip_count"] = 2
            cc_prompts = []

            async def fake_many_beats(system, user, images, **kwargs):
                cc_prompts.append(user)
                return json.dumps({
                    "title": "poc monster",
                    "continuity_notes": "",
                    "style": "",
                    "cast_updates": {"upsert": [], "remove": [], "style": ""},
                    "suggestions": [],
                    "beats": [
                        {"beat": "New beat 1", "seconds": 7.0, "join": "continue", "cast": ["VEX-9"], "place": "Containment Hall"},
                        {"beat": "Extra beat 2 should be capped", "seconds": 4.0, "join": "cut", "cast": [], "place": ""},
                        {"beat": "Extra beat 3 should be capped", "seconds": 4.0, "join": "cut", "cast": [], "place": ""},
                    ],
                })

            cc_res = await story_writer.outline(
                tl_cc,
                replace_existing=None,
                rendered_ids={"l6uk9w"},
                backend_ctx={"generate_text": fake_many_beats},
            )
            self.assertIn("EXACTLY 1 new beat(s)", cc_prompts[0])
            self.assertEqual(len(cc_res["timeline"]["boxes"]), 2)
            self.assertEqual(cc_res["timeline"]["boxes"][1]["beat"], "New beat 1")

            # (b) 1 unrendered non-blank 8s clip + total_seconds=15 + replace_existing=None -> replans to ~15s
            tl_unrend = _make_rendered_8s_tl(tracks_mode=False)
            unrend_prompts = []

            async def fake_replan_15s(system, user, images, **kwargs):
                unrend_prompts.append(user)
                return json.dumps({
                    "title": "poc monster",
                    "continuity_notes": "Full 15s replan.",
                    "style": "",
                    "cast_updates": {"upsert": [], "remove": [], "style": ""},
                    "suggestions": [],
                    "beats": [
                        {"beat": "Opening wide reveal of VEX-9.", "seconds": 5.0, "join": "new_scene", "cast": ["VEX-9"], "place": "Containment Hall"},
                        {"beat": "Slow orbit into armored torso.", "seconds": 5.0, "join": "continue", "cast": ["VEX-9"], "place": "Containment Hall"},
                        {"beat": "Macro cut to glowing optic sensor.", "seconds": 5.0, "join": "cut", "cast": ["VEX-9"], "place": "Containment Hall"},
                    ],
                })

            res_b = await story_writer.outline(
                tl_unrend,
                replace_existing=None,
                rendered_ids=set(),
                backend_ctx={"generate_text": fake_replan_15s},
            )
            self.assertIn("15 seconds", unrend_prompts[0])
            self.assertEqual(len(res_b["timeline"]["boxes"]), 3)
            self.assertNotEqual(res_b["timeline"]["boxes"][0]["id"], "l6uk9w")
            total_b_s = sum(story_writer._box_visible_frames(b) for b in res_b["timeline"]["boxes"]) / story_writer.FPS
            self.assertAlmostEqual(total_b_s, 15.0, delta=0.6)

            # (c) replace_existing=False with 1 rendered 8s clip + total_seconds=15 -> keeps 8s clip,
            #     does NOT stomp rendered metadata, and emits an explanatory notes warning
            tl_keep = _make_rendered_8s_tl(tracks_mode=False)
            orig_keep_box = json.loads(json.dumps(tl_keep["boxes"][0]))
            keep_llm_called = {"n": 0}

            async def fake_should_not_run(*args, **kwargs):
                keep_llm_called["n"] += 1
                raise AssertionError("LLM should not be called when all existing clips are rendered and creating=False")

            res_c = await story_writer.outline(
                tl_keep,
                replace_existing=False,
                rendered_ids={"l6uk9w"},
                backend_ctx={"generate_text": fake_should_not_run},
            )
            self.assertEqual(keep_llm_called["n"], 0)
            self.assertEqual(len(res_c["timeline"]["boxes"]), 1)
            self.assertEqual(res_c["timeline"]["boxes"][0], orig_keep_box)
            joined_c = " ".join(res_c["notes"]).lower()
            self.assertIn("replace_existing=false", joined_c)
            self.assertIn("auto", joined_c)
            self.assertIn("rendered", joined_c)

            # Also verify creating=False on a MIXED timeline (1 rendered + 1 unrendered) never stomps the rendered clip
            tl_mixed = _make_rendered_8s_tl(tracks_mode=False)
            tl_mixed["boxes"].append({
                "id": "unr2",
                "frames": 170,
                "prompt": "",
                "seed": 99,
                "cut": False,
                "first": "",
                "last": "",
                "memory": "scene",
                "beat": "",
                "ending_summary": "",
                "prompt_origin": "ai",
            })
            orig_mixed_r = json.loads(json.dumps(tl_mixed["boxes"][0]))
            mixed_prompts = []

            async def fake_mixed_outline(system, user, images, **kwargs):
                mixed_prompts.append(user)
                return json.dumps({
                    "title": "poc monster",
                    "continuity_notes": "",
                    "style": "",
                    "cast_updates": {"upsert": [], "remove": [], "style": ""},
                    "suggestions": [],
                    "beats": [
                        {"beat": "Updated beat for unrendered clip 2.", "seconds": 7.0, "join": "continue", "cast": ["VEX-9"], "place": "Containment Hall"},
                    ],
                })

            res_mixed = await story_writer.outline(
                tl_mixed,
                replace_existing=False,
                rendered_ids={"l6uk9w"},
                backend_ctx={"generate_text": fake_mixed_outline},
            )
            self.assertIn("[RENDERED - LOCKED]", mixed_prompts[0])
            self.assertIn("[UNRENDERED - NEEDS BEAT]", mixed_prompts[0])
            self.assertEqual(res_mixed["timeline"]["boxes"][0], orig_mixed_r)
            self.assertEqual(res_mixed["timeline"]["boxes"][1]["beat"], "Updated beat for unrendered clip 2.")

            # (d) 1 rendered 15s (or 16s / 17s / with trailing unrendered clip) + total_seconds=15 + replace_existing=None
            #     -> never falls back to _fit_frames(..., 0), keeps rendered clip untouched, emits explanatory note
            for frames_d, extra_unrendered, rep_flag in (
                (362, False, None),   # 15.08s rendered alone, auto
                (384, False, None),   # 16.00s rendered alone, auto
                (408, False, None),   # 17.00s rendered alone, auto (creating=True -> early-exit guard!)
                (362, True, None),    # 15.08s rendered + 4s unrendered on v2 w/ overlap_switch -> early-exit drops unrendered!
                (362, False, True),   # 15.08s rendered alone, replace_existing=True -> early-exit guard!
            ):
                tl_d = _make_rendered_8s_tl(tracks_mode=extra_unrendered)
                tl_d["boxes"][0]["frames"] = frames_d
                if frames_d > rules.MAX_FRAMES:
                    tl_d["boxes"][0]["imported"] = True
                orig_d_box = json.loads(json.dumps(tl_d["boxes"][0]))
                if extra_unrendered:
                    tl_d["boxes"].append({
                        "id": "u_drop",
                        "track": "v2",
                        "start": 20,
                        "frames": 107,
                        "prompt": "Unrendered B-roll to drop",
                        "seed": 7,
                        "cut": True,
                        "first": "",
                        "last": "",
                        "beat": "Temp B-roll",
                    })
                    tl_d["overlap_switches"] = [
                        {"id": "sw_drop", "from": "l6uk9w", "to": "u_drop", "at": 40, "fade": 4, "sound": "screen"}
                    ]
                d_llm_called = {"n": 0}

                async def fake_no_llm(*args, **kwargs):
                    d_llm_called["n"] += 1
                    raise AssertionError("LLM must not be called when rendered clip(s) already cover target")

                res_d = await story_writer.outline(
                    tl_d,
                    total_seconds=15,
                    replace_existing=rep_flag,
                    rendered_ids={"l6uk9w"},
                    backend_ctx={"generate_text": fake_no_llm},
                )
                self.assertEqual(d_llm_called["n"], 0)
                self.assertEqual(len(res_d["timeline"]["boxes"]), 1)
                self.assertEqual(res_d["timeline"]["boxes"][0], orig_d_box)
                self.assertTrue(len(res_d["notes"]) >= 1)
                if extra_unrendered:
                    self.assertEqual(res_d["timeline"]["overlap_switches"], [])
                    rules.parse(json.dumps(res_d["timeline"]))

            # Route & WriterJobs tri-state forwarding: omitted replace_existing stays None (NOT collapsed to False!)
            sample_tl = _make_rendered_8s_tl(tracks_mode=False)
            stub_outline_res = {
                "timeline": sample_tl,
                "title": "poc monster",
                "beats": [],
                "notes": [],
                "suggestions": [],
                "cast_changes": story_writer._empty_cast_changes(),
            }
            stub_write_res = {
                "timeline": sample_tl,
                "title": "poc monster",
                "notes": [],
                "suggestions": [],
                "cast_changes": story_writer._empty_cast_changes(),
                "expanded_box_ids": [],
                "failed": [],
            }

            with mock.patch.object(story_writer, "outline", return_value=stub_outline_res) as mock_outline:
                # Sync POST /h3c/story/outline
                await routes.story_outline(_FakeRequest({"timeline": sample_tl, "sync": True}))
                self.assertIsNone(mock_outline.call_args.kwargs["replace_existing"])
                await routes.story_outline(_FakeRequest({"timeline": sample_tl, "sync": True, "replace_existing": False}))
                self.assertIs(mock_outline.call_args.kwargs["replace_existing"], False)
                await routes.story_outline(_FakeRequest({"timeline": sample_tl, "sync": True, "replace_existing": True}))
                self.assertIs(mock_outline.call_args.kwargs["replace_existing"], True)

                # Async POST /h3c/story/outline -> WriterJobs.start_outline
                story_writer.WRITER_JOBS.jobs.clear()
                resp_async_out = await routes.story_outline(_FakeRequest({"timeline": sample_tl}))
                self.assertTrue(json.loads(resp_async_out.text)["ok"])
                await asyncio.sleep(0.05)
                self.assertIsNone(mock_outline.call_args.kwargs["replace_existing"])

            with mock.patch.object(story_writer, "write_story", return_value=stub_write_res) as mock_write:
                # POST /h3c/story/write
                story_writer.WRITER_JOBS.jobs.clear()
                resp_w_auto = await routes.story_write(_FakeRequest({"timeline": sample_tl}))
                self.assertTrue(json.loads(resp_w_auto.text)["ok"])
                await asyncio.sleep(0.05)
                self.assertIsNone(mock_write.call_args.kwargs["replace_existing"])

                story_writer.WRITER_JOBS.jobs.clear()
                resp_w_false = await routes.story_write(_FakeRequest({"timeline": sample_tl, "replace_existing": False}))
                self.assertTrue(json.loads(resp_w_false.text)["ok"])
                await asyncio.sleep(0.05)
                self.assertIs(mock_write.call_args.kwargs["replace_existing"], False)

                # WriterJobs.start_write directly
                story_writer.WRITER_JOBS.jobs.clear()
                started_w = story_writer.WRITER_JOBS.start_write({"timeline": sample_tl})
                self.assertTrue(started_w["ok"])
                await asyncio.sleep(0.05)
                self.assertIsNone(mock_write.call_args.kwargs["replace_existing"])

            # Continuation safety guards: stacked rendered clip (layers) and short/trimmed rendered clip (< context_frames)
            # must force cut=True on the first new clip so timeline.parse() and rules.carry_conflict() both stay clean!
            async def fake_continue_beat(system, user, images, **kwargs):
                return json.dumps({
                    "title": "poc monster",
                    "continuity_notes": "",
                    "style": "",
                    "cast_updates": {"upsert": [], "remove": [], "style": ""},
                    "suggestions": [],
                    "beats": [
                        {"beat": "Follow-up beat requesting continue.", "seconds": 7.0, "join": "continue", "cast": ["VEX-9"], "place": "Containment Hall"},
                    ],
                })

            # 1. Stacked rendered clip with extra video layer
            tl_stacked = _make_rendered_8s_tl(tracks_mode=False)
            tl_stacked["requires"] = ["video-layers-1"]
            tl_stacked["boxes"][0]["layers"] = [
                {"id": "lyr001", "prompt": "Alternate angle", "seed": 77, "first": "", "last": ""}
            ]
            tl_stacked["boxes"][0]["switch"] = {
                "fade": 4,
                "sound": "screen",
                "cuts": [{"at": 96, "to": "lyr001"}],
            }
            res_stacked = await story_writer.outline(
                tl_stacked,
                total_seconds=15,
                replace_existing=None,
                context_frames=39,
                rendered_ids={"l6uk9w"},
                backend_ctx={"generate_text": fake_continue_beat},
            )
            self.assertTrue(res_stacked["timeline"]["boxes"][1]["cut"])
            parsed_stacked = rules.parse(json.dumps(res_stacked["timeline"]))
            self.assertEqual(len(parsed_stacked.boxes), 2)
            self.assertEqual(rules.carry_conflict(parsed_stacked, 1, 39), "")

            # 2. Short fresh clip (22f < 39f), short imported clip (20f < 39f), and trimmed clip (192f with trim_in=160 -> 32f < 39f)
            for short_case in (
                {"frames": 22},
                {"frames": 20, "imported": True},
                {"frames": 192, "trim_in": 160},
            ):
                tl_short = _make_rendered_8s_tl(tracks_mode=False)
                if short_case.get("imported"):
                    tl_short["requires"] = ["imported-videos-1"]
                if short_case.get("trim_in"):
                    tl_short["requires"] = ["clip-edits-1"]
                tl_short["boxes"][0].update(short_case)
                res_short = await story_writer.outline(
                    tl_short,
                    total_seconds=8,
                    replace_existing=None,
                    context_frames=39,
                    rendered_ids={"l6uk9w"},
                    backend_ctx={"generate_text": fake_continue_beat},
                )
                self.assertTrue(
                    res_short["timeline"]["boxes"][1]["cut"],
                    f"Expected cut=True after short rendered clip {short_case!r}",
                )
                parsed_short = rules.parse(json.dumps(res_short["timeline"]))
                self.assertEqual(rules.carry_conflict(parsed_short, 1, 39), "")

        asyncio.run(scenario())


if __name__ == "__main__":
    unittest.main()
