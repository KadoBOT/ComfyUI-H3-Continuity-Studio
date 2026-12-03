"""Focused regression tests for backend, sync, partial video, and agent API fixes."""

import asyncio
import json
import os
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

from tests.continuity_support import enable_comfy_cpu

enable_comfy_cpu()

import folder_paths  # noqa: E402
from h3_continuity import (  # noqa: E402
    llm,
    nodes,
    partial_video,
    project_store,
    stacks,
    store,
    story_backend,
    story_check,
    story_keys,
    story_templates,
    story_writer,
    timeline as rules,
    timeline_node,
)
from h3_continuity.agent_api import projects as agent_projects  # noqa: E402
from h3_continuity.timeline_api.contracts import APIError  # noqa: E402


class BackendSyncRegressionsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="h3c-backend-regressions-")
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

    def test_story_check_ask_passes_require_vision_true(self):
        seen = {}

        async def fake_generate_text(system, user, pictures, **kwargs):
            seen["kwargs"] = kwargs
            return '{"problems": []}'

        ctx = story_check.CheckContext(
            timeline_id="1",
            name="seq",
            folder=str(self.output_dir / "h3_sequences" / "seq"),
            timeline=rules.parse('{"version":1,"prompt":"","boxes":[]}'),
            raw=[],
            bible=None,
            rendered={},
            boxes=[],
            pictures={},
            vision_model="text-only-model",
            snapshot={},
            settings={"base_url": "https://api.example.com/v1", "model": "text-only-model"},
        )
        job = story_check.CheckJob(ctx, "", "")
        messages = [
            {"role": "system", "content": "sys"},
            {"role": "user", "content": "usr", "pictures": [{"label": "Frame", "url": "data:image/png;base64,AA=="}]},
        ]
        with mock.patch.object(story_backend, "generate_text", side_effect=fake_generate_text):
            reply = asyncio.run(story_check._ask(job, messages, {"type": "json_object"}))

        self.assertEqual(reply, '{"problems": []}')
        self.assertTrue(seen["kwargs"].get("require_vision"))

    def test_story_check_ask_refuses_silent_picture_drop_on_http_text_only_model(self):
        calls = []

        async def fake_complete(base_url, model, messages, **kwargs):
            calls.append(kwargs)
            raise llm.ChatError("Model does not support image inputs", refuses_pictures=True)

        ctx = story_check.CheckContext(
            timeline_id="1",
            name="seq",
            folder=str(self.output_dir / "h3_sequences" / "seq"),
            timeline=rules.parse('{"version":1,"prompt":"","boxes":[]}'),
            raw=[],
            bible=None,
            rendered={},
            boxes=[],
            pictures={},
            vision_model="text-only-model",
            snapshot={},
            settings={"base_url": "https://api.example.com/v1", "model": "text-only-model", "pictures": True},
        )
        job = story_check.CheckJob(ctx, "", "")
        messages = [
            {"role": "system", "content": "sys"},
            {"role": "user", "content": "usr", "pictures": [{"label": "Frame", "url": "data:image/png;base64,AA=="}]},
        ]
        with mock.patch.object(llm, "complete", side_effect=fake_complete):
            with self.assertRaises(ValueError):
                asyncio.run(story_check._ask(job, messages, None))
        self.assertEqual(len(calls), 1, "Must not retry text-only after refuses_pictures when require_vision=True")

    def test_story_check_run_scrubs_saved_api_key_when_job_key_is_none(self):
        secret = "sk-super-secret-vision-key-9999"
        story_keys.save("https://vision.example.test/v1", secret)
        ctx = story_check.CheckContext(
            timeline_id="1",
            name="seq",
            folder=str(self.output_dir / "h3_sequences" / "seq"),
            timeline=rules.parse('{"version":1,"prompt":"","boxes":[]}'),
            raw=[],
            bible=None,
            rendered={},
            boxes=[],
            pictures={},
            vision_model="vlm",
            snapshot={},
            settings={"base_url": "https://vision.example.test/v1", "model": "vlm"},
        )
        job = story_check.CheckJob(ctx, "", "")
        self.assertIsNone(job.key)

        async def fail_value(_job, _tally):
            raise ValueError(f"Auth rejected for {secret}")

        jobs = types.SimpleNamespace(comfy=None, watch=None)
        with mock.patch.object(story_check, "_check", side_effect=fail_value):
            asyncio.run(story_check.run(jobs, job))

        self.assertEqual(job.state, "failed")
        self.assertNotIn(secret, job.error)
        self.assertIn("[key]", job.error)

    def test_start_ripple_threads_all_later_across_new_scene(self):
        tl = {
            "version": 1,
            "prompt": "",
            "story": {"title": "Test", "premise": "Premise", "rules": "", "template": "", "idea_images": [], "continuity_notes": ""},
            "boxes": [
                {"id": "b1", "frames": 107, "prompt": "Clip 1", "seed": 1, "cut": False, "first": "", "last": "", "beat": "Beat 1"},
                {"id": "b2", "frames": 107, "prompt": "Clip 2", "seed": 2, "cut": False, "first": "", "last": "", "beat": "Beat 2", "story_outdated": True, "prompt_origin": "ai"},
                {"id": "b3", "frames": 107, "prompt": "Clip 3", "seed": 3, "cut": True, "new_scene": True, "first": "", "last": "", "beat": "Beat 3", "story_outdated": True, "prompt_origin": "ai"},
            ],
        }

        async def fake_generate_text(system, user, images=(), **kwargs):
            return json.dumps({
                "prompt": "Rewritten clip prompt",
                "ending_summary": "Done",
                "cast": [],
                "place": "",
                "sound_note": "",
            })

        async def run_both():
            with mock.patch.object(story_backend, "generate_text", side_effect=fake_generate_text):
                # Default (all_later=False) stops before b3 (new_scene)
                s1 = story_writer.WRITER_JOBS.start_ripple({"timeline": tl, "from_box_id": "b1"})
                self.assertTrue(s1["ok"])
                await story_writer.WRITER_JOBS.jobs[s1["job"]].task
                v1 = story_writer.WRITER_JOBS.poll(s1["job"])
                self.assertEqual(v1["result"]["updated"], ["b2"])

                # all_later=True crosses new_scene and updates b2 and b3
                s2 = story_writer.WRITER_JOBS.start_ripple({"timeline": tl, "from_box_id": "b1", "all_later": True})
                self.assertTrue(s2["ok"])
                await story_writer.WRITER_JOBS.jobs[s2["job"]].task
                v2 = story_writer.WRITER_JOBS.poll(s2["job"])
                self.assertEqual(v2["result"]["updated"], ["b2", "b3"])

        asyncio.run(run_both())

    def test_story_writer_resolves_sequence_from_snapshot_and_linked_name(self):
        seq = "linked_seq_demo"
        folder = store.sequence_dir(nodes.sequences_root(), seq)
        os.makedirs(folder, exist_ok=True)
        last_png = os.path.join(folder, "seg_0001_last.png")
        with open(last_png, "wb") as f:
            f.write(b"\x89PNG\r\n\x1a\n")
        store.write_manifest(folder, {
            "version": 1,
            "segments": [
                {"index": 1, "stem": "seg_0001", "timeline": {"box": "b1"}},
                {"index": 2, "stem": "seg_0002", "timeline": {"box": "b2"}},
            ],
        })

        tl = {
            "version": 1,
            "prompt": "",
            "story": {"title": "Linked", "premise": "Test", "rules": "", "template": "", "idea_images": [], "continuity_notes": ""},
            "boxes": [
                {"id": "b1", "frames": 107, "prompt": "Clip 1", "seed": 1, "cut": False, "first": "", "last": "", "beat": "Beat 1"},
                {"id": "b2", "frames": 107, "prompt": "Clip 2", "seed": 2, "cut": False, "first": "", "last": "", "beat": "Beat 2", "story_outdated": True, "prompt_origin": "ai"},
            ],
        }
        snapshot = {
            "9": {"class_type": "PrimitiveString", "inputs": {"value": seq}},
            "10": {"class_type": "H3C_Timeline", "inputs": {"name": ["9", 0], "timeline": json.dumps(tl)}},
        }

        seen_images = []

        async def fake_generate_text(system, user, images=(), **kwargs):
            seen_images.append(list(images))
            return json.dumps({"prompt": "Next shot", "ending_summary": "End", "cast": [], "place": "", "sound_note": ""})

        async def run_cases():
            with mock.patch.object(story_backend, "generate_text", side_effect=fake_generate_text):
                # 1. Ripple with missing sequence protects rendered b2 resolved from snapshot linked name
                sr = story_writer.WRITER_JOBS.start_ripple({
                    "timeline": tl,
                    "from_box_id": "b1",
                    "sequence": None,
                    "snapshot": snapshot,
                    "timeline_id": "10",
                })
                self.assertTrue(sr["ok"])
                await story_writer.WRITER_JOBS.jobs[sr["job"]].task
                vr = story_writer.WRITER_JOBS.poll(sr["job"])
                self.assertEqual(vr["result"]["updated"], [])
                self.assertEqual([item["box_id"] for item in vr["result"]["skipped"]], ["b2"])
                self.assertTrue(vr["result"]["skipped"][0]["rendered"])

                # 2. Expand with missing sequence loads previous clip's _last.png resolved from snapshot linked name
                se = story_writer.WRITER_JOBS.start_expand({
                    "timeline": tl,
                    "box_id": "b2",
                    "force": True,
                    "sequence": None,
                    "snapshot": snapshot,
                    "timeline_id": "10",
                })
                self.assertTrue(se["ok"])
                await story_writer.WRITER_JOBS.jobs[se["job"]].task
                ve = story_writer.WRITER_JOBS.poll(se["job"])
                self.assertEqual(ve["state"], "done")
                self.assertTrue(any(img.get("path") == last_png for img in seen_images[0]))

        asyncio.run(run_cases())

    def test_story_format_included_separately_from_template_file(self):
        tl = {
            "version": 1,
            "prompt": "",
            "story": {
                "title": "Neon Night",
                "premise": "A courier crosses a flooded city.",
                "rules": "Keep camera handheld.",
                "format": "Short dramatic scene",
                "template": "",
                "idea_images": [],
                "continuity_notes": "",
            },
            "boxes": [
                {"id": "b1", "frames": 107, "prompt": "", "seed": 1, "cut": False, "first": "", "last": "", "beat": "Courier launches boat."},
            ],
        }
        seen = []

        async def fake_generate_text(system, user, images=(), **kwargs):
            seen.append((system, user))
            if len(seen) == 1:
                return json.dumps({
                    "title": "Neon Night",
                    "continuity_notes": "Wet neon streets.",
                    "new_cast": [],
                    "beats": [{"beat": "Courier pushes off.", "seconds": 5, "join": "new_scene", "cast": [], "place": ""}],
                })
            return json.dumps({"prompt": "Handheld tracking shot.", "ending_summary": "Boat glides out.", "cast": [], "place": "", "sound_note": ""})

        template_calls = []
        real_load = story_templates.load_prompt_block

        def spy_load(template_id, *args, **kwargs):
            template_calls.append(template_id)
            return real_load(template_id, *args, **kwargs)

        with mock.patch.object(story_backend, "generate_text", side_effect=fake_generate_text), \
             mock.patch.object(story_templates, "load_prompt_block", side_effect=spy_load):
            out = asyncio.run(story_writer.outline(tl, backend_ctx={}))
            exp = asyncio.run(story_writer.expand_clip(out["timeline"], "b1", backend_ctx={}))

        self.assertEqual(template_calls, ["", ""])
        self.assertEqual(out["timeline"]["story"]["format"], "Short dramatic scene")
        self.assertEqual(exp["timeline"]["story"]["format"], "Short dramatic scene")
        parsed = rules.parse(json.dumps(out["timeline"]))
        self.assertEqual(parsed.story_data["format"], "Short dramatic scene")
        for system, user in seen:
            self.assertIn("Short dramatic scene", system)
            self.assertIn("Short dramatic scene", user)

    def test_timeline_parse_preserves_and_validates_story_format(self):
        tl = {
            "version": 1,
            "prompt": "",
            "story": {
                "title": "Noir Run",
                "premise": "Rainy dock.",
                "rules": "",
                "format": "Noir",
                "template": "",
                "idea_images": [],
                "continuity_notes": "",
            },
            "boxes": [
                {"id": "b1", "frames": 107, "prompt": "Clip 1", "seed": 1, "cut": False, "first": "", "last": ""},
            ],
        }
        parsed = rules.parse(json.dumps(tl))
        self.assertEqual(parsed.story_data["format"], "Noir")

        # Default empty string when omitted
        tl_missing = {**tl, "story": {k: v for k, v in tl["story"].items() if k != "format"}}
        self.assertEqual(rules.parse(json.dumps(tl_missing)).story_data["format"], "")

        # Reject non-string story format
        tl_bad = {**tl, "story": {**tl["story"], "format": 123}}
        with self.assertRaises(ValueError):
            rules.parse(json.dumps(tl_bad))

    def test_status_partial_video_uses_done_or_kept_and_view_and_falls_back_on_partial_note(self):
        seq = "partial_fallback_seq"
        folder = store.sequence_dir(nodes.sequences_root(), seq)
        os.makedirs(folder, exist_ok=True)
        tl = {
            "version": 1,
            "requires": ["video-layers-1"],
            "prompt": "",
            "video_slices": ["video1"],
            "boxes": [
                {
                    "id": "b1", "frames": 107, "prompt": "Clip 1", "seed": 1, "cut": False, "first": "", "last": "",
                    "layers": [{"id": "l1", "prompt": "Alt", "seed": 2, "first": "", "last": ""}],
                    "switch": {"fade": 0, "sound": "screen", "cuts": [{"at": 40, "to": "l1"}]},
                },
                {"id": "b2", "frames": 107, "prompt": "Clip 2", "seed": 3, "cut": True, "first": "", "last": ""},
            ],
        }
        parsed = rules.parse(json.dumps(tl))
        manifest = {
            "version": 1,
            "source": {"file": "src.mp4", "slot": "video1", "frames": 20},
            "segments": [
                {"index": 1, "stem": "seg_0001", "frames": 107, "created": "t1", "timeline": {"box": "b1"},
                 "video": {"file": "seg_0001.mp4", "frames": 107, "fps": 24}},
            ],
        }
        substituted_view = {**manifest, "segments": [{**manifest["segments"][0], "stack": True}]}
        seen_prepare = {}
        seen_so_far = {}

        def fake_prepare(f, p, m, done_set, soundtrack, *, blend_seams=True):
            seen_prepare["manifest"] = m
            seen_prepare["done"] = set(done_set)
            return None, None, 0, None, "Partial video skipped: video1 has 20 frames, but the Timeline needs 214."

        def fake_so_far(n, f, p, v, done_set, spliced, replaced, soundtrack, managed_owner, restack, *, make=True):
            seen_so_far["called"] = True
            return {"record": {"file": "so_far.mp4", "sources": "abc"}, "boxes": 1, "clock": [[0, 107, 0, 1]]}, False, ""

        with mock.patch.object(store, "has_segment_latents", return_value=True), \
             mock.patch.object(stacks, "substitute", return_value=(substituted_view, [])), \
             mock.patch.object(partial_video, "_prepare", side_effect=fake_prepare), \
             mock.patch.object(timeline_node, "video_so_far", side_effect=fake_so_far):
            # is_done returns False so clip 0 is in `kept`, not `done`
            status = timeline_node._status(seq, folder, parsed, manifest, lambda i, e: False, materialize=True)

        self.assertEqual(seen_prepare["done"], {0}, "partial_video._prepare must receive done | kept")
        self.assertIs(seen_prepare["manifest"], substituted_view, "partial_video._prepare must receive stack-substituted view")
        self.assertTrue(seen_so_far.get("called"), "video_so_far fallback must run even when partial_video returns a note")
        self.assertIn("preview_video", status)

    def test_restore_checkpoint_clears_partial_video_from_manifest(self):
        pid = "proj_partial_cp"
        seq = "seq_partial_cp"
        tl = {"version": 1, "prompt": "", "boxes": [{"id": "b1", "frames": 107, "prompt": "Clip 1", "seed": 1, "cut": False, "first": "", "last": ""}]}
        project_store.save_current(pid, title="Partial CP", sequence=seq, timeline=tl)
        folder = store.sequence_dir(nodes.sequences_root(), seq)
        os.makedirs(folder, exist_ok=True)
        store.write_manifest(folder, {"version": 1, "segments": []})
        cp = project_store.save_checkpoint(pid, "v1", timeline=tl, sequence=seq)
        # Simulate a new active take + partial_video written after checkpoint v1, then restore v1
        with open(os.path.join(folder, "seg_0001.safetensors"), "wb") as f:
            f.write(b"latent")
        store.write_manifest(folder, {
            "version": 1,
            "segments": [{"index": 1, "stem": "seg_0001", "frames": 107, "created": "take_after_cp", "timeline": {"box": "b1"}}],
            "full_video": {"file": "full.mp4", "sources": "1"},
            "preview_video": {"file": "prev.mp4", "sources": "1"},
            "partial_video": {"file": "part.mp4", "sources": "1", "rendered": 1, "boxes": 1},
        })
        manifest_before = store.load_manifest(folder)
        self.assertIn("partial_video", manifest_before)

        project_store.restore_checkpoint(pid, cp["id"])
        manifest_after = store.load_manifest(folder)
        self.assertNotIn("full_video", manifest_after)
        self.assertNotIn("preview_video", manifest_after)
        self.assertNotIn("partial_video", manifest_after)

    def test_agent_list_projects_skips_malformed_project_api_error(self):
        project_store.save_current("good_proj", title="Good", sequence="seq_good", timeline={"version": 1, "prompt": "", "boxes": []})
        project_store.save_current("bad_proj", title="Bad", sequence="seq_bad", timeline={"version": 1, "prompt": "", "boxes": []})

        def fake_read(target):
            if target["project_id"] == "bad_proj":
                raise APIError("invalid_snapshot", "Malformed workflow_snapshot.json", status=422)
            return {"revision": 1, "execution_ready": True}

        with mock.patch.object(agent_projects, "read", side_effect=fake_read):
            result = agent_projects.list_projects()

        ids = [row["target"]["project_id"] for row in result["projects"]]
        self.assertEqual(ids, ["good_proj"])

    def test_project_updated_ws_payload_includes_title_on_save_and_restore(self):
        import sys

        emitted = []

        class FakeServer:
            prompt_queue = types.SimpleNamespace(get_current_queue_volatile=lambda: ([], []))

            def send_sync(self, event, data):
                emitted.append((event, data))

        fake_server_mod = types.SimpleNamespace(PromptServer=types.SimpleNamespace(instance=FakeServer()))
        tl = {"version": 1, "prompt": "", "boxes": [{"id": "b1", "frames": 107, "prompt": "Opening", "seed": 1, "cut": False, "first": "", "last": ""}]}

        with mock.patch.dict(sys.modules, {"server": fake_server_mod}):
            project_store.save_current(
                "proj_title_ws",
                title="Midnight Courier",
                sequence="seq_title_ws",
                timeline=tl,
                client_id="mcp-client",
            )
            cp = project_store.save_checkpoint("proj_title_ws", "Draft 1", timeline=tl, sequence="seq_title_ws")
            project_store.save_current(
                "proj_title_ws",
                title="Midnight Courier v2",
                sequence="seq_title_ws",
                timeline=tl,
                client_id="mcp-client",
            )
            project_store.restore_checkpoint("proj_title_ws", cp["id"], client_id="mcp-restore")

        self.assertEqual(len(emitted), 3)
        self.assertEqual(emitted[0], ("h3c-project-updated", {
            "project_id": "proj_title_ws",
            "revision": 1,
            "sequence": "seq_title_ws",
            "title": "Midnight Courier",
            "client_id": "mcp-client",
        }))
        self.assertEqual(emitted[1], ("h3c-project-updated", {
            "project_id": "proj_title_ws",
            "revision": 2,
            "sequence": "seq_title_ws",
            "title": "Midnight Courier v2",
            "client_id": "mcp-client",
        }))
        self.assertEqual(emitted[2], ("h3c-project-updated", {
            "project_id": "proj_title_ws",
            "revision": 3,
            "sequence": "seq_title_ws",
            "title": "Midnight Courier v2",
            "client_id": "mcp-restore",
        }))


if __name__ == "__main__":
    unittest.main()
