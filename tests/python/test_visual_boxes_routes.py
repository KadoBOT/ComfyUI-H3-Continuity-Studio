"""Unit and route tests for Stage bounding-box integration in expand_clip, draft_chunk_edit, and /h3c/patches/mask-from-boxes."""

import asyncio
import copy
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np
import torch
from safetensors.torch import save_file

from tests.continuity_support import enable_comfy_cpu

enable_comfy_cpu()

import folder_paths  # noqa: E402
from h3_continuity import (  # noqa: E402
    media,
    nodes,
    routes,
    stacks,
    stills,
    store,
    story_backend,
    story_writer,
    timing,
    visual_boxes,
)


def _snapshot_for_clip(clip_name: str, *, class_type: str = "TextGenerateV2") -> dict:
    return {
        "1": {"class_type": "CLIPLoader", "inputs": {"clip_name": clip_name, "type": "qwen_image"}},
        "2": {
            "class_type": class_type,
            "inputs": {
                "clip": ["1", 0],
                "prompt": "old prompt",
                "max_length": 512,
                "sampling_mode": "on",
                "sampling_mode.seed": 11,
                "use_default_template": True,
            },
            "_meta": {"title": "Generate Text"},
        },
        "3": {
            "class_type": "H3C_Timeline",
            "inputs": {
                "name": "demo_seq",
                "timeline": "{}",
                "text_generator": ["2", 0],
            },
        },
    }


class _FakeRequest:
    def __init__(self, body=None, query=None):
        self._body = body
        self.query = query or {}

    async def json(self):
        if self._body is None:
            raise ValueError("no json")
        return self._body


def _write_color_video(
    path: Path,
    frame_count: int = 56,
    *,
    fps: int = 24,
    solid_rgb: tuple[int, int, int] = (40, 80, 120),
) -> None:
    arr = np.zeros((frame_count, 32, 32, 3), dtype=np.float32)
    arr[..., 0] = solid_rgb[0] / 255.0
    arr[..., 1] = solid_rgb[1] / 255.0
    arr[..., 2] = solid_rgb[2] / 255.0
    media.write_segment_video(str(path), torch.from_numpy(arr), fps, 10)


def _save_dummy_segment_safetensors(folder: Path, entry: dict, *, sample_rate: int = 32000) -> Path:
    total_frames = int(entry.get("frames") or 56)
    samples = timing.sample_at_frame(total_frames, sample_rate)
    tensors = {
        "video": torch.zeros((1, 16, 2, 2, 2), dtype=torch.float32),
        "audio": torch.zeros((1, 8, 2), dtype=torch.float32),
        "waveform": torch.zeros((2, samples), dtype=torch.float32),
    }
    dest = folder / f"{entry['stem']}.safetensors"
    save_file(tensors, str(dest), metadata={"h3c": json.dumps(entry)})
    return dest


def _structured_clip_reply(action_text: str, *, summary_text: str = "Street scene at night.") -> str:
    return json.dumps({
        "beat": "Distant silhouette stands beneath the far streetlamp.",
        "summary": summary_text,
        "style": "35mm rain-slicked noir.",
        "shots": [
            {
                "number": 1,
                "start_ms": 0,
                "transition": "",
                "style": "",
                "composition": {"shot_size": "Wide shot", "framing": "Wide street view down wet cobblestones."},
                "subject_state": {"summary": "Empty foreground sidewalk; tiny figure far down the block."},
                "action_chain": {"primary_action": action_text, "additional_actions": []},
                "camera_chain": {"movement": "Static Shot"},
                "lighting": {"lighting": "Dim amber streetlamp glow on wet asphalt."},
                "dialogue": [],
                "scene_sound": "Soft steady rain on pavement.",
            }
        ],
        "overall_soundscape": "Soft steady rain on empty street.",
        "non_diegetic_music": "N/A",
        "ending_summary": "Empty near sidewalk with a tiny lone silhouette two blocks down.",
        "cast": [],
        "place": "Rain Alley",
        "cast_updates": {"upsert": [], "remove": [], "style": ""},
    })


class VisualBoxesRoutesTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="h3c-vbox-routes-")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.user_dir = self.root / "user"
        self.system_dir = self.user_dir / "__system"
        self.input_dir = self.root / "input"
        self.output_dir = self.root / "output"
        self.temp_dir = self.root / "temp"
        for d in (self.system_dir, self.input_dir, self.output_dir, self.temp_dir):
            d.mkdir(parents=True, exist_ok=True)

        self.addCleanup(mock.patch.stopall)
        mock.patch.object(
            folder_paths,
            "get_system_user_directory",
            side_effect=lambda name="system": str(self.system_dir / name),
        ).start()
        mock.patch.object(folder_paths, "get_user_directory", return_value=str(self.user_dir)).start()
        mock.patch.object(folder_paths, "get_input_directory", return_value=str(self.input_dir)).start()
        mock.patch.object(folder_paths, "get_output_directory", return_value=str(self.output_dir)).start()
        mock.patch.object(folder_paths, "get_temp_directory", return_value=str(self.temp_dir)).start()
        mock.patch.object(
            folder_paths,
            "get_directory_by_type",
            side_effect=lambda kind: str(
                {"input": self.input_dir, "output": self.output_dir, "temp": self.temp_dir}[kind]
            ),
        ).start()

        self.seq_name = "demo_seq"
        self.seq_dir = Path(store.sequence_dir(nodes.sequences_root(), self.seq_name))
        self.seq_dir.mkdir(parents=True, exist_ok=True)

    def _base_timeline(self, *, trim_in: int | None = None, trim_out: int | None = None, patches_list=None) -> dict:
        box = {
            "id": "b1",
            "frames": 56,
            "prompt": "Wide shot of a lone hooded figure two blocks down under a streetlamp.",
            "seed": 42,
            "cut": False,
            "first": "",
            "last": "",
            "beat": "A lone distant silhouette stands under a far streetlamp.",
        }
        if trim_in is not None:
            box["trim_in"] = trim_in
        if trim_out is not None:
            box["trim_out"] = trim_out
        if patches_list is not None:
            box["patches"] = patches_list
        return {
            "version": 1,
            "requires": ["clip-edits-1"],
            "prompt": "35mm rain-slicked neon noir.",
            "story": {
                "title": "Rain Alley",
                "premise": "Elena watches a lone hooded figure two blocks down.",
                "rules": "Keep natural rain lighting.",
                "template": "",
                "idea_images": [],
                "continuity_notes": "Wet cobblestones, amber streetlamp.",
            },
            "bible": {
                "entities": [
                    {
                        "id": "e1",
                        "kind": "character",
                        "name": "Stranger",
                        "description": "Hooded man in dark raincoat",
                        "pictures": ["image1"],
                        "looks": [],
                    }
                ],
                "next": 2,
            },
            "boxes": [box],
        }

    def _write_rendered_base_segment(self, *, frames: int = 56) -> dict:
        _write_color_video(self.seq_dir / "seg_0001.mp4", frame_count=frames, fps=24, solid_rgb=(30, 60, 90))
        seg_entry = {
            "index": 1,
            "stem": "seg_0001",
            "frames": frames,
            "context_frames": 0,
            "played": frames,
            "created": "2026-04-01T10:00:00",
            "audio_sample_rate": 32000,
            "video": {"file": "seg_0001.mp4", "fps": 24, "width": 32, "height": 32, "frames": frames},
            "timeline": {"box": "b1"},
        }
        _save_dummy_segment_safetensors(self.seq_dir, seg_entry)
        store.write_manifest(
            str(self.seq_dir),
            {"version": 1, "name": self.seq_name, "segments": [seg_entry], "takes": []},
        )
        return seg_entry

    def _add_rendered_patch_to_manifest(self, seg_entry: dict, *, frames: int = 56) -> dict:
        _write_color_video(self.seq_dir / "patch@p_vis.mp4", frame_count=frames, fps=24, solid_rgb=(210, 40, 210))
        patch_entry = {
            "patch": "p_vis",
            "box": "b1",
            "stem": "patch@p_vis",
            "frames": frames,
            "context_frames": 0,
            "played": frames,
            "base_take": "2026-04-01T10:00:00",
            "created": "2026-04-01T12:00:00",
            "patch_origin_frame": 0,
            "patch_window": {"is_full_clip": True, "output_start_l": 0, "context_frames": 0},
            "video": {"file": "patch@p_vis.mp4", "fps": 24, "width": 32, "height": 32, "frames": frames},
            "timeline": {"box": "b1", "patch": "p_vis"},
        }
        _save_dummy_segment_safetensors(self.seq_dir, patch_entry)
        store.write_manifest(
            str(self.seq_dir),
            {"version": 1, "name": self.seq_name, "segments": [seg_entry], "patches": [patch_entry], "takes": []},
        )
        return patch_entry

    def test_mask_from_boxes_route_compiles_single_and_rejects_keep_only(self):
        self.assertEqual(routes.MASK_FROM_BOXES_ROUTE, "/h3c/patches/mask-from-boxes")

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
        self.assertIn(routes.MASK_FROM_BOXES_ROUTE, registered_posts)

        boxes_payload = [
            {
                "id": 1,
                "intent": "change",
                "note": "remove foreground duplicate",
                "keyframes": [
                    {"frame": 12, "bbox": [0.20, 0.25, 0.15, 0.45], "visible": True},
                    {"frame": 30, "bbox": [0.10, 0.20, 0.20, 0.50], "visible": True},
                ],
            },
            {
                "id": 2,
                "intent": "keep",
                "note": "keep distant silhouette",
                "keyframes": [
                    {"frame": 12, "bbox": [0.60, 0.35, 0.08, 0.20], "visible": True},
                ],
            },
        ]

        async def run_requests():
            with mock.patch.object(stills, "import_mask", wraps=stills.import_mask) as spy_import:
                resp = await routes.patch_mask_from_boxes(
                    _FakeRequest({
                        "visual_boxes": boxes_payload,
                        "width": 160,
                        "height": 90,
                        "in_frame": 10,
                        "out_frame": 40,
                    })
                )
            self.assertEqual(resp.status, 200)
            payload = json.loads(resp.text)
            self.assertTrue(payload["ok"])
            self.assertEqual(spy_import.call_count, 1)
            sm = payload["spatial_mask"]
            self.assertEqual(sm["feather_px"], 16)
            self.assertIs(sm["invert"], False)
            self.assertIn("file", sm)
            self.assertTrue(sm["file"]["filename"].startswith("mask_"))
            self.assertTrue(Path(stills.file_path(sm["file"])).is_file())
            self.assertEqual(len(sm["bbox"]), 4)
            self.assertEqual(len(sm["keyframes"]), 2)
            self.assertEqual(sm["keyframes"][0]["frame"], 12)
            self.assertEqual(sm["keyframes"][1]["frame"], 30)

            # Keep-only boxes -> 400
            resp_keep = await routes.patch_mask_from_boxes(
                _FakeRequest({
                    "visual_boxes": [boxes_payload[1]],
                    "width": 160,
                    "height": 90,
                    "in_frame": 10,
                    "out_frame": 40,
                })
            )
            self.assertEqual(resp_keep.status, 400)
            keep_data = json.loads(resp_keep.text)
            self.assertFalse(keep_data["ok"])
            self.assertIn("change", keep_data["error"].lower())

            # Out-of-range keyframe -> 400
            resp_oob = await routes.patch_mask_from_boxes(
                _FakeRequest({
                    "visual_boxes": [
                        {
                            "id": 1,
                            "intent": "change",
                            "keyframes": [{"frame": 45, "bbox": [0.1, 0.1, 0.2, 0.2], "visible": True}],
                        }
                    ],
                    "width": 160,
                    "height": 90,
                    "in_frame": 10,
                    "out_frame": 40,
                })
            )
            self.assertEqual(resp_oob.status, 400)
            self.assertFalse(json.loads(resp_oob.text)["ok"])

            # Non-JSON body -> 400
            resp_bad = await routes.patch_mask_from_boxes(_FakeRequest(None))
            self.assertEqual(resp_bad.status, 400)
            self.assertFalse(json.loads(resp_bad.text)["ok"])

            # Oversized width, pixel count, frame span, and keyframes -> 400 without calling stills.import_mask
            oversized_requests = [
                {
                    "visual_boxes": [boxes_payload[0]],
                    "width": visual_boxes.MAX_MASK_DIMENSION + 1,
                    "height": 90,
                    "in_frame": 10,
                    "out_frame": 40,
                },
                {
                    "visual_boxes": [boxes_payload[0]],
                    "width": visual_boxes.MAX_MASK_DIMENSION,
                    "height": visual_boxes.MAX_MASK_DIMENSION,
                    "in_frame": 10,
                    "out_frame": 40,
                },
                {
                    "visual_boxes": [boxes_payload[0]],
                    "width": 160,
                    "height": 90,
                    "in_frame": 0,
                    "out_frame": visual_boxes.MAX_MASK_FRAME_SPAN + 1,
                },
                {
                    "visual_boxes": [
                        {
                            "id": 1,
                            "intent": "change",
                            "keyframes": [
                                {"frame": f, "bbox": [0.1, 0.1, 0.2, 0.2], "visible": True}
                                for f in range(visual_boxes.MAX_VISUAL_BOX_KEYFRAMES + 1)
                            ],
                        }
                    ],
                    "width": 160,
                    "height": 90,
                    "in_frame": 0,
                    "out_frame": visual_boxes.MAX_VISUAL_BOX_KEYFRAMES + 10,
                },
            ]
            for req_body in oversized_requests:
                with mock.patch.object(stills, "import_mask", wraps=stills.import_mask) as spy_reject:
                    resp_reject = await routes.patch_mask_from_boxes(_FakeRequest(req_body))
                self.assertEqual(resp_reject.status, 400)
                self.assertFalse(json.loads(resp_reject.text)["ok"])
                self.assertEqual(spy_reject.call_count, 0)

        asyncio.run(run_requests())

    def test_expand_clip_attaches_rendered_media_only_when_visual_boxes_non_empty(self):
        seg_entry = self._write_rendered_base_segment(frames=56)
        snap = _snapshot_for_clip("qwen3.5_9b_int8_convrot.safetensors")
        seen_calls = []

        async def fake_generate_text(system, user, images=(), **kwargs):
            seen_calls.append({"system": system, "user": user, "images": list(images), "kwargs": kwargs})
            route_out = kwargs.get("media_route_out")
            if isinstance(route_out, dict) and kwargs.get("chunk_media") is not None:
                route_out.update({"mode": "video", "reason": "Qwen 3.5 native video", "clip_name": "qwen3.5"})
            return _structured_clip_reply("The empty near sidewalk stays clear while the tiny distant silhouette lingers.")

        # 1. visual_boxes=None and visual_boxes=[] -> chunk_media is NOT attached
        tl = self._base_timeline()
        with mock.patch.object(story_backend, "generate_text", side_effect=fake_generate_text):
            for empty_val in (None, []):
                seen_calls.clear()
                res = asyncio.run(
                    story_writer.expand_clip(
                        tl,
                        "b1",
                        instruction="Tighten the atmosphere.",
                        visual_boxes=empty_val,
                        backend_ctx={"sequence": self.seq_name, "snapshot": snap, "timeline_id": "3"},
                    )
                )
                self.assertEqual(len(seen_calls), 1)
                self.assertIsNone(seen_calls[0]["kwargs"].get("chunk_media"))
                self.assertNotIn("media_route", res)

        # 2. Non-empty visual_boxes on a patched clip -> prefers active stacked composite,
        #    accepts blank instruction when a box has a note, injects box block & @imageN unbind rule
        self._add_rendered_patch_to_manifest(seg_entry, frames=56)
        tl_patched = self._base_timeline(
            patches_list=[
                {
                    "id": "p_vis",
                    "kind": "ai_chunk",
                    "in_frame": 10,
                    "out_frame": 40,
                    "exit_mode": "keep_ending",
                    "audio_mode": "keep_original",
                    "ref_mode": "video_ref",
                    "prompt": "Magenta glow on wet road.",
                    "fade_in": 0,
                    "fade_out": 0,
                    "bypass": False,
                }
            ]
        )
        vboxes = [
            {
                "id": 1,
                "intent": "change",
                "note": "remove giant foreground clone",
                "keyframes": [{"frame": 20, "bbox": [0.1, 0.2, 0.2, 0.5], "visible": True}],
            },
            {
                "id": 2,
                "intent": "keep",
                "note": "keep distant silhouette",
                "keyframes": [{"frame": 20, "bbox": [0.65, 0.35, 0.08, 0.2], "visible": True}],
            },
        ]
        seen_calls.clear()
        with mock.patch.object(story_backend, "generate_text", side_effect=fake_generate_text):
            res_patched = asyncio.run(
                story_writer.expand_clip(
                    tl_patched,
                    "b1",
                    instruction="",
                    visual_boxes=vboxes,
                    chunk_media_mode="keyframes",
                    backend_ctx={"sequence": self.seq_name, "snapshot": snap, "timeline_id": "3"},
                )
            )
        self.assertEqual(len(seen_calls), 1)
        call = seen_calls[0]
        cm = call["kwargs"].get("chunk_media")
        self.assertIsNotNone(cm)
        self.assertEqual(cm["video_file"], f"{stacks.stem('b1')}.mp4")
        self.assertEqual(cm["start_frame"], 0)
        self.assertEqual(cm["end_frame"], 56)
        self.assertEqual(len(cm["visual_boxes"]), 2)
        self.assertEqual(call["kwargs"].get("chunk_media_mode"), "keyframes")
        self.assertIn("Apply the visual feedback indicated in the drawn boxes.", call["user"])
        self.assertIn("#1 [CHANGE]", call["user"])
        self.assertIn("remove giant foreground clone", call["user"])
        self.assertIn("@imageN", call["system"])
        self.assertIn("subject_definitions", call["system"])
        self.assertEqual(res_patched["media_route"]["mode"], "video")

        # 3. Trimmed clip [trim_in=10, trim_out=40) validates box frames against [10, 40)
        store.write_manifest(
            str(self.seq_dir),
            {"version": 1, "name": self.seq_name, "segments": [seg_entry], "takes": []},
        )
        tl_trimmed = self._base_timeline(trim_in=10, trim_out=40)
        with mock.patch.object(story_backend, "generate_text", side_effect=fake_generate_text):
            with self.assertRaises(ValueError):
                asyncio.run(
                    story_writer.expand_clip(
                        tl_trimmed,
                        "b1",
                        instruction="Fix",
                        visual_boxes=[
                            {"id": 1, "intent": "change", "keyframes": [{"frame": 5, "bbox": [0.1, 0.1, 0.2, 0.2], "visible": True}]}
                        ],
                        backend_ctx={"sequence": self.seq_name, "snapshot": snap, "timeline_id": "3"},
                    )
                )
            with self.assertRaises(ValueError):
                asyncio.run(
                    story_writer.expand_clip(
                        tl_trimmed,
                        "b1",
                        instruction="Fix",
                        visual_boxes=[
                            {"id": 1, "intent": "change", "keyframes": [{"frame": 40, "bbox": [0.1, 0.1, 0.2, 0.2], "visible": True}]}
                        ],
                        backend_ctx={"sequence": self.seq_name, "snapshot": snap, "timeline_id": "3"},
                    )
                )

            seen_calls.clear()
            res_trimmed = asyncio.run(
                story_writer.expand_clip(
                    tl_trimmed,
                    "b1",
                    instruction="",
                    visual_boxes=[
                        {
                            "id": 1,
                            "intent": "change",
                            "note": "remove lamp glare",
                            "keyframes": [{"frame": 25, "bbox": [0.2, 0.2, 0.2, 0.2], "visible": True}],
                        }
                    ],
                    backend_ctx={"sequence": self.seq_name, "snapshot": snap, "timeline_id": "3"},
                )
            )
            self.assertEqual(len(seen_calls), 1)
            cm_trim = seen_calls[0]["kwargs"].get("chunk_media")
            self.assertIsNotNone(cm_trim)
            self.assertEqual(cm_trim["video_file"], "seg_0001.mp4")
            self.assertEqual(cm_trim["start_frame"], 10)
            self.assertEqual(cm_trim["end_frame"], 40)
            self.assertEqual(cm_trim["visual_boxes"][0]["keyframes"][0]["frame"], 25)
            self.assertIn("media_route", res_trimmed)

        # 4. Unrendered clip (no media on disk) with visual_boxes -> appends text box block & reports media_route.mode == "none"
        store.write_manifest(str(self.seq_dir), {"version": 1, "name": self.seq_name, "segments": [], "takes": []})
        seen_calls.clear()
        with mock.patch.object(story_backend, "generate_text", side_effect=fake_generate_text):
            res_unrendered = asyncio.run(
                story_writer.expand_clip(
                    tl,
                    "b1",
                    instruction="",
                    visual_boxes=vboxes,
                    backend_ctx={"sequence": self.seq_name, "snapshot": snap, "timeline_id": "3"},
                )
            )
        self.assertEqual(len(seen_calls), 1)
        self.assertIsNone(seen_calls[0]["kwargs"].get("chunk_media"))
        self.assertIn("#1 [CHANGE]", seen_calls[0]["user"])
        self.assertEqual(res_unrendered["media_route"]["mode"], "none")

        # 5. WRITER_JOBS.start_expand forwards visual_boxes and chunk_media_mode
        captured_launch = {}

        def fake_launch(kind, project_id, coro_fn, **kwargs):
            captured_launch["kind"] = kind
            captured_launch["coro_fn"] = coro_fn
            return {"ok": True, "job": "job_test"}

        with mock.patch.object(story_writer.WRITER_JOBS, "busy", return_value=None), \
             mock.patch.object(story_writer.WRITER_JOBS, "_launch", side_effect=fake_launch), \
             mock.patch.object(story_writer, "expand_clip", new=mock.AsyncMock(return_value={"ok": True})) as mock_expand:
            out = story_writer.WRITER_JOBS.start_expand({
                "timeline": tl,
                "box_id": "b1",
                "visual_boxes": vboxes,
                "chunk_media_mode": "keyframes",
            })
            self.assertTrue(out["ok"])
            asyncio.run(captured_launch["coro_fn"](None))
            self.assertEqual(mock_expand.call_args.kwargs["visual_boxes"], vboxes)
            self.assertEqual(mock_expand.call_args.kwargs["chunk_media_mode"], "keyframes")

    def test_expand_and_chunk_edit_retry_and_strip_leaked_box_labels(self):
        self._write_rendered_base_segment(frames=56)
        tl = self._base_timeline(
            patches_list=[
                {
                    "id": "p1",
                    "kind": "ai_chunk",
                    "in_frame": 10,
                    "out_frame": 36,
                    "exit_mode": "keep_ending",
                    "audio_mode": "keep_original",
                    "ref_mode": "video_ref",
                    "prompt": "",
                    "fade_in": 0,
                    "fade_out": 4,
                    "bypass": False,
                }
            ]
        )
        vboxes = [
            {
                "id": 1,
                "intent": "change",
                "note": "remove foreground man",
                "keyframes": [{"frame": 16, "bbox": [0.1, 0.2, 0.2, 0.5], "visible": True}],
            }
        ]

        # A. expand_clip: first reply leaks "Box #1", retry ALSO leaks "in Box #1" -> retry triggers AND fallback strips both prompt_spec and prompt
        expand_calls = []

        async def fake_expand_both_leak(system, user, images=(), **kwargs):
            expand_calls.append({"user": user, "seed_offset": kwargs.get("seed_offset")})
            if len(expand_calls) == 1:
                return _structured_clip_reply(
                    "Remove the man inside Box #1 while keeping the street quiet.",
                    summary_text="Clear out the man inside Box #1.",
                )
            return _structured_clip_reply(
                "Keep the sidewalk clear of the man in Box #1 under the rain.",
                summary_text="Rainy street without the man in Box #1.",
            )

        with mock.patch.object(story_backend, "generate_text", side_effect=fake_expand_both_leak):
            res_expand = asyncio.run(
                story_writer.expand_clip(
                    tl,
                    "b1",
                    instruction="",
                    visual_boxes=vboxes,
                    backend_ctx={"sequence": self.seq_name},
                )
            )
        self.assertEqual(len(expand_calls), 2)
        self.assertEqual(expand_calls[0]["seed_offset"], 0)
        self.assertEqual(expand_calls[1]["seed_offset"], 1)
        self.assertIn("Box #1", expand_calls[1]["user"])
        self.assertFalse(visual_boxes.has_leaked_box_reference(res_expand["prompt"]))
        self.assertIn("prompt_spec", res_expand)
        self.assertFalse(visual_boxes.has_leaked_box_reference(json.dumps(res_expand["prompt_spec"])))

        # B. expand_clip: first reply leaks "Box #1", retry succeeds cleanly -> clean retry is chosen
        expand_clean_calls = []

        async def fake_expand_retry_clean(system, user, images=(), **kwargs):
            expand_clean_calls.append(kwargs.get("seed_offset"))
            if len(expand_clean_calls) == 1:
                return _structured_clip_reply("Remove the man inside Box #1 on the left.")
            return _structured_clip_reply("The near-left foreground sidewalk remains completely empty in the rain.")

        with mock.patch.object(story_backend, "generate_text", side_effect=fake_expand_retry_clean):
            res_clean = asyncio.run(
                story_writer.expand_clip(
                    tl,
                    "b1",
                    instruction="",
                    visual_boxes=vboxes,
                    backend_ctx={"sequence": self.seq_name},
                )
            )
        self.assertEqual(expand_clean_calls, [0, 1])
        self.assertIn("near-left foreground sidewalk remains completely empty", res_clean["prompt"])
        self.assertFalse(visual_boxes.has_leaked_box_reference(res_clean["prompt"]))

        # B2. expand_clip prose fallback also strips leaked box labels
        prose_calls = []

        async def fake_expand_prose_leak(system, user, images=(), **kwargs):
            prose_calls.append(kwargs.get("seed_offset"))
            return "Wide shot of the wet street without the man inside Box #1 on the left."

        with mock.patch.object(story_backend, "generate_text", side_effect=fake_expand_prose_leak):
            res_prose = asyncio.run(
                story_writer.expand_clip(
                    tl,
                    "b1",
                    instruction="",
                    visual_boxes=vboxes,
                    backend_ctx={"sequence": self.seq_name},
                )
            )
        self.assertEqual(prose_calls, [0, 1])
        self.assertTrue(res_prose["used_prose_fallback"])
        self.assertFalse(visual_boxes.has_leaked_box_reference(res_prose["prompt"]))

        # C. draft_chunk_edit: first reply leaks "Box #1", retry ALSO leaks "in Box #1" -> triggers 1-shot retry and strips
        chunk_calls = []

        async def fake_chunk_both_leak(system, user, images=(), **kwargs):
            chunk_calls.append({"user": user, "seed_offset": kwargs.get("seed_offset")})
            if len(chunk_calls) == 1:
                return json.dumps({
                    "prompt": "In @chunk, remove the man inside Box #1 from the wet sidewalk.",
                    "exit_mode": "keep_ending",
                    "audio_mode": "keep_original",
                    "loosen_ref": True,
                    "note": "Removed foreground figure.",
                })
            return json.dumps({
                "prompt": "In @chunk, clear the hooded figure in Box #1 from the wet sidewalk.",
                "exit_mode": "keep_ending",
                "audio_mode": "keep_original",
                "loosen_ref": True,
                "note": "Cleared foreground figure.",
            })

        with mock.patch.object(story_backend, "generate_text", side_effect=fake_chunk_both_leak):
            res_chunk = asyncio.run(
                story_writer.draft_chunk_edit(
                    tl,
                    "b1",
                    "p1",
                    instruction="",
                    visual_boxes=vboxes,
                    backend_ctx={"sequence": self.seq_name},
                )
            )
        self.assertEqual(len(chunk_calls), 2)
        self.assertEqual(chunk_calls[0]["seed_offset"], 0)
        self.assertEqual(chunk_calls[1]["seed_offset"], 1)
        self.assertFalse(visual_boxes.has_leaked_box_reference(res_chunk["prompt"]))
        self.assertIn("wet sidewalk", res_chunk["prompt"])

    def test_draft_chunk_edit_defaults_to_patch_visual_boxes_and_allows_note_only(self):
        seg_entry = self._write_rendered_base_segment(frames=56)
        # Also create an active stacked composite on disk to verify draft_chunk_edit STILL targets raw base_entry!
        self._add_rendered_patch_to_manifest(seg_entry, frames=56)

        patch_boxes = [
            {
                "id": 1,
                "intent": "change",
                "note": "erase stray umbrella on left",
                "keyframes": [
                    {"frame": 14, "bbox": [0.15, 0.30, 0.18, 0.35], "visible": True},
                    {"frame": 28, "bbox": [0.12, 0.30, 0.18, 0.35], "visible": True},
                ],
            }
        ]
        tl = self._base_timeline(
            patches_list=[
                {
                    "id": "p_vis",
                    "kind": "ai_chunk",
                    "in_frame": 12,
                    "out_frame": 36,
                    "exit_mode": "keep_ending",
                    "audio_mode": "keep_original",
                    "ref_mode": "video_ref",
                    "prompt": "",
                    "fade_in": 0,
                    "fade_out": 4,
                    "bypass": False,
                    "visual_boxes": patch_boxes,
                }
            ]
        )

        seen_calls = []

        async def fake_generate_text(system, user, images=(), **kwargs):
            seen_calls.append({"system": system, "user": user, "kwargs": kwargs})
            return json.dumps({
                "prompt": "In @chunk, remove the stray umbrella on the left sidewalk while keeping the rain steady.",
                "exit_mode": "keep_ending",
                "audio_mode": "keep_original",
                "loosen_ref": True,
                "note": "Removed stray umbrella; consider locking pixels outside Change boxes.",
            })

        with mock.patch.object(story_backend, "generate_text", side_effect=fake_generate_text):
            res = asyncio.run(
                story_writer.draft_chunk_edit(
                    tl,
                    "b1",
                    "p_vis",
                    instruction="",
                    backend_ctx={"sequence": self.seq_name},
                )
            )

        self.assertTrue(res["ok"])
        self.assertEqual(len(seen_calls), 1)
        cm = seen_calls[0]["kwargs"].get("chunk_media")
        self.assertIsNotNone(cm)
        # draft_chunk_edit must always annotate raw base_entry, NOT stacked composite
        self.assertEqual(cm["video_file"], "seg_0001.mp4")
        self.assertEqual(cm["start_frame"], 12)
        self.assertEqual(cm["end_frame"], 36)
        self.assertEqual(len(cm["visual_boxes"]), 1)
        self.assertEqual(cm["visual_boxes"][0]["note"], "erase stray umbrella on left")
        self.assertIn("#1 [CHANGE]", seen_calls[0]["user"])
        self.assertIn("erase stray umbrella on left", seen_calls[0]["user"])

        # Out-of-range box frame relative to [in_frame=12, out_frame=36) -> ValueError
        bad_boxes = [
            {
                "id": 1,
                "intent": "change",
                "note": "out of range",
                "keyframes": [{"frame": 40, "bbox": [0.1, 0.1, 0.2, 0.2], "visible": True}],
            }
        ]
        with mock.patch.object(story_backend, "generate_text", side_effect=fake_generate_text):
            with self.assertRaises(ValueError):
                asyncio.run(
                    story_writer.draft_chunk_edit(
                        tl,
                        "b1",
                        "p_vis",
                        instruction="",
                        visual_boxes=bad_boxes,
                        backend_ctx={"sequence": self.seq_name},
                    )
                )

        # POST /h3c/story/chunk-edit forwards visual_boxes
        seen_calls.clear()
        explicit_boxes = [
            {
                "id": 2,
                "intent": "change",
                "note": "brighten doorway lamp",
                "keyframes": [{"frame": 20, "bbox": [0.5, 0.2, 0.15, 0.25], "visible": True}],
            }
        ]

        async def run_chunk_route():
            with mock.patch.object(story_backend, "generate_text", side_effect=fake_generate_text):
                resp = await routes.story_chunk_edit(
                    _FakeRequest({
                        "timeline": tl,
                        "sequence": self.seq_name,
                        "box_id": "b1",
                        "patch_id": "p_vis",
                        "instruction": "",
                        "visual_boxes": explicit_boxes,
                    })
                )
            self.assertEqual(resp.status, 200)
            self.assertTrue(json.loads(resp.text)["ok"])
            self.assertEqual(len(seen_calls), 1)
            self.assertEqual(seen_calls[0]["kwargs"]["chunk_media"]["visual_boxes"][0]["id"], 2)

        asyncio.run(run_chunk_route())

    def test_expand_clip_trimmed_and_patched_aligns_prompt_and_keyframe_labels(self):
        seg_entry = self._write_rendered_base_segment(frames=56)
        self._add_rendered_patch_to_manifest(seg_entry, frames=56)
        tl = self._base_timeline(
            trim_in=10,
            trim_out=40,
            patches_list=[
                {
                    "id": "p_vis",
                    "kind": "ai_chunk",
                    "in_frame": 10,
                    "out_frame": 40,
                    "exit_mode": "keep_ending",
                    "audio_mode": "keep_original",
                    "ref_mode": "video_ref",
                    "prompt": "Magenta glow on wet road.",
                    "fade_in": 0,
                    "fade_out": 0,
                    "bypass": False,
                }
            ],
        )
        vboxes = [
            {
                "id": 1,
                "intent": "change",
                "note": "remove foreground reflection",
                "keyframes": [
                    {"frame": 16, "bbox": [0.15, 0.20, 0.25, 0.40], "visible": True},
                    {"frame": 28, "bbox": [0.20, 0.20, 0.25, 0.40], "visible": True},
                ],
            }
        ]
        seen_calls = []

        async def fake_generate_text(system, user, images=(), **kwargs):
            seen_calls.append({"system": system, "user": user, "kwargs": kwargs})
            return _structured_clip_reply("Wet asphalt stays clean without the foreground reflection.")

        with mock.patch.object(story_backend, "generate_text", side_effect=fake_generate_text):
            asyncio.run(
                story_writer.expand_clip(
                    tl,
                    "b1",
                    instruction="",
                    visual_boxes=vboxes,
                    chunk_media_mode="keyframes",
                    backend_ctx={"sequence": self.seq_name},
                )
            )

        self.assertEqual(len(seen_calls), 1)
        cm = seen_calls[0]["kwargs"].get("chunk_media")
        self.assertIsNotNone(cm)
        self.assertEqual(cm["video_file"], f"{stacks.stem('b1')}.mp4")
        self.assertEqual(cm["start_frame"], 0)
        self.assertEqual(cm["end_frame"], 30)

        sampled = story_backend.sample_chunk_keyframes(cm, as_data_urls=False)
        sampled_frames = [item["frame"] for item in sampled]
        self.assertEqual(sampled_frames, [6, 18])

        user_prompt = seen_calls[0]["user"]
        self.assertIn("f6 (0.25s)", user_prompt)
        self.assertIn("f18 (0.75s)", user_prompt)
        self.assertNotIn("f16 (", user_prompt)
        self.assertNotIn("f28 (", user_prompt)


if __name__ == "__main__":
    unittest.main()
