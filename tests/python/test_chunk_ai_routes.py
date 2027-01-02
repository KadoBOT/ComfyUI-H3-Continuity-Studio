"""Tests for Task 6: Multi-turn AI Assist (/h3c/story/chunk-edit) and AI Draft Bridge (/h3c/story/bridge-draft)."""

import asyncio
import copy
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np
import torch
from PIL import Image
from safetensors.torch import save_file

from tests.continuity_support import enable_comfy_cpu

enable_comfy_cpu()

import folder_paths  # noqa: E402
from h3_continuity import (  # noqa: E402
    chunk_media_nodes,
    llm,
    media,
    nodes,
    routes,
    stacks,
    store,
    story_backend,
    story_writer,
    timing,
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


class _FakeComfy:
    def __init__(self, reply_text=""):
        self.reply_text = reply_text
        self.queued = []
        self._history = {}

    async def queue(self, prompt, outputs=None, front=False):
        prompt_id = f"p_{len(self.queued) + 1}"
        self.queued.append(
            {"prompt_id": prompt_id, "prompt": copy.deepcopy(prompt), "outputs": outputs, "front": front}
        )
        self._history[prompt_id] = {
            "status": {"messages": []},
            "outputs": {"h3c_text_1": {"text": [self.reply_text]}},
        }
        return prompt_id

    def where(self, prompt_id):
        return "done" if prompt_id in self._history else "gone"

    def history(self, prompt_id):
        return self._history.get(prompt_id, {})

    def forget(self, prompt_id):
        self._history.pop(prompt_id, None)

    def cancel(self, prompt_id):
        pass


class _FakeRequest:
    def __init__(self, body=None, query=None):
        self._body = body
        self.query = query or {}

    async def json(self):
        if self._body is None:
            raise ValueError("no json")
        return self._body


def _write_color_ramp_video(
    path: Path,
    frame_count: int = 56,
    *,
    fps: int = 24,
    offset: int = 0,
    solid_rgb: tuple[int, int, int] | None = None,
    audio=None,
) -> list[tuple[int, int, int]]:
    """Write a small PyAV video where each frame has a distinct solid RGB color (or uniform `solid_rgb`)."""
    colors = []
    frames = []
    for i in range(frame_count):
        if solid_rgb is not None:
            r, g, b = solid_rgb
        else:
            r = (25 + (i + offset) * 4) % 230
            g = (225 - (i + offset) * 3) % 230
            b = (40 + (i + offset) * 5) % 230
        colors.append((r, g, b))
        arr = np.zeros((16, 16, 3), dtype=np.float32)
        arr[..., 0] = r / 255.0
        arr[..., 1] = g / 255.0
        arr[..., 2] = b / 255.0
        frames.append(arr)
    tensor = torch.from_numpy(np.stack(frames, axis=0))
    media.write_segment_video(str(path), tensor, fps, 10, audio=audio)
    return colors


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


def _mean_rgb(png_path: str) -> tuple[float, float, float]:
    with Image.open(png_path) as img:
        arr = np.asarray(img.convert("RGB"), dtype=np.float32)
    return tuple(float(arr[..., c].mean()) for c in range(3))


def _assert_rgb_close(test_case: unittest.TestCase, actual: tuple[float, float, float], expected: tuple[int, int, int], tol: float = 18.0):
    for ch, (a, e) in enumerate(zip(actual, expected)):
        test_case.assertLessEqual(
            abs(a - e),
            tol,
            f"Channel {ch} mismatch: actual={actual} expected={expected} (tol={tol})",
        )


class ChunkAiRoutesTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="h3c-chunk-ai-")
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

    def _base_timeline_with_patch(self):
        return {
            "version": 1,
            "requires": ["clip-edits-1"],
            "prompt": "35mm rain-slicked neon noir.",
            "story": {
                "title": "Rain Alley",
                "premise": "Elena spots a courier dropping a brass key in the alley.",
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
                        "name": "Elena",
                        "description": "Woman in a charcoal trench coat",
                        "pictures": ["image1"],
                        "looks": [],
                    }
                ],
                "next": 2,
            },
            "boxes": [
                {
                    "id": "b1",
                    "frames": 56,
                    "prompt": "Medium shot of Elena (@image1) walking steadily under the neon awning.",
                    "seed": 42,
                    "cut": False,
                    "first": "",
                    "last": "",
                    "beat": "Elena walks under the glowing neon awning.",
                    "patches": [
                        {
                            "id": "p1",
                            "kind": "ai_chunk",
                            "in_frame": 12,
                            "out_frame": 36,
                            "exit_mode": "keep_ending",
                            "audio_mode": "keep_original",
                            "ref_mode": "video_ref",
                            "prompt": "In @chunk, Elena glances left.",
                            "fade_in": 0,
                            "fade_out": 4,
                            "bypass": False,
                        }
                    ],
                }
            ],
        }

    def test_draft_chunk_edit_builds_chunk_media_includes_context_and_parses_lenient_json(self):
        video_path = self.seq_dir / "seg_0001.mp4"
        _write_color_ramp_video(video_path, frame_count=56, fps=24)
        seg_entry = {
            "index": 1,
            "stem": "seg_0001",
            "frames": 56,
            "context_frames": 0,
            "played": 56,
            "created": "2026-04-01T10:00:00",
            "audio_sample_rate": 32000,
            "video": {"file": "seg_0001.mp4", "fps": 24, "width": 16, "height": 16, "frames": 56},
            "timeline": {"box": "b1"},
        }
        _save_dummy_segment_safetensors(self.seq_dir, seg_entry)
        store.write_manifest(str(self.seq_dir), {"version": 1, "name": self.seq_name, "segments": [seg_entry], "takes": []})

        seen_calls = []

        async def fake_generate_text(system, user, images=(), **kwargs):
            seen_calls.append({"system": system, "user": user, "images": list(images), "kwargs": kwargs})
            return (
                "<think>The user wants Elena to turn around completely and speak a new line, "
                "which is a major blocking and dialogue change.</think>\n"
                "```json\n"
                + json.dumps({
                    "prompt": (
                        "In @chunk, Elena (@image1) stops sharply under the neon awning, turns toward the doorway, "
                        "and says <d>[English] Leave the key on the sill.</d>"
                    ),
                    "exit_mode": "continue_to_end",
                    "audio_mode": "regenerate",
                    "loosen_ref": True,
                    "note": "Recommended continue_to_end for the blocking change and loosen_ref for new dialogue.",
                })
                + "\n```"
            )

        tl = self._base_timeline_with_patch()
        history = [
            {"role": "user", "content": "Have her glance left briefly."},
            {"role": "assistant", "content": "In @chunk, Elena glances left."},
        ]
        snap = _snapshot_for_clip("qwen3.5_9b_int8_convrot.safetensors")

        with mock.patch.object(story_backend, "generate_text", side_effect=fake_generate_text):
            result = asyncio.run(
                story_writer.draft_chunk_edit(
                    tl,
                    "b1",
                    "p1",
                    instruction="Make her turn around completely and say 'Leave the key on the sill.'",
                    history=history,
                    backend_ctx={"sequence": self.seq_name, "snapshot": snap, "timeline_id": "3"},
                )
            )

        self.assertEqual(len(seen_calls), 1)
        call = seen_calls[0]
        # Chunk media targets exact [in_frame, out_frame)
        cm = call["kwargs"].get("chunk_media")
        self.assertIsNotNone(cm)
        self.assertEqual(cm["sequence"], self.seq_name)
        self.assertEqual(cm["video_file"], "seg_0001.mp4")
        self.assertEqual(cm["audio_file"], "seg_0001.safetensors")
        self.assertEqual(cm["start_frame"], 12)
        self.assertEqual(cm["end_frame"], 36)
        self.assertEqual(cm["fps"], 24)

        # System instructions require @chunk (not @video1), continue_to_end for blocking, loosen_ref for dialogue
        sys_text = call["system"]
        self.assertIn("@chunk", sys_text)
        self.assertIn("@video1", sys_text)
        self.assertIn("continue_to_end", sys_text)
        self.assertIn("loosen_ref", sys_text)

        # User context includes beat, prompt, Cast, duration, snapped window, and history
        user_text = call["user"]
        self.assertIn("Elena walks under the glowing neon awning.", user_text)
        self.assertIn("walking steadily under the neon awning", user_text)
        self.assertIn("charcoal trench coat", user_text)
        self.assertIn("Have her glance left briefly.", user_text)
        self.assertIn("Leave the key on the sill.", user_text)
        self.assertIn("12", user_text)
        self.assertIn("36", user_text)

        # Parsed leniently despite <think> + ```json fences, preserving @chunk
        self.assertTrue(result["ok"])
        self.assertIn("@chunk", result["prompt"])
        self.assertIn("<d>[English] Leave the key on the sill.</d>", result["prompt"])
        self.assertEqual(result["exit_mode"], "continue_to_end")
        self.assertEqual(result["audio_mode"], "regenerate")
        self.assertTrue(result["loosen_ref"])
        self.assertIn("blocking", result["note"].lower())
        self.assertEqual(result["media_route"]["mode"], "video")
        self.assertIn("Qwen 3.5", result["media_route"]["reason"])

    def test_draft_chunk_edit_resolves_split_source_take_and_never_queues_gpu_video(self):
        # Archive original take into takes/ (as happens after razor split + left-half re-render)
        take_folder = self.seq_dir / "takes" / "seg_0001_20260401-120000"
        take_folder.mkdir(parents=True, exist_ok=True)
        take_colors = _write_color_ramp_video(take_folder / "seg_0001.mp4", frame_count=56, fps=24, offset=7)
        take_entry = {
            "index": 1,
            "stem": "seg_0001",
            "frames": 56,
            "context_frames": 0,
            "played": 56,
            "created": "2026-04-01T12:00:00",
            "audio_sample_rate": 32000,
            "video": {"file": "seg_0001.mp4", "fps": 24, "width": 16, "height": 16, "frames": 56},
            "timeline": {"box": "b1"},
        }
        _save_dummy_segment_safetensors(take_folder, take_entry)
        # Manifest has NO segment for b2 (right half of split uses source_take only)
        store.write_manifest(str(self.seq_dir), {"version": 1, "name": self.seq_name, "segments": [], "takes": []})

        tl = {
            "version": 1,
            "requires": ["clip-edits-1"],
            "prompt": "Noir street.",
            "boxes": [
                {
                    "id": "b2",
                    "frames": 56,
                    "prompt": "Elena keeps walking past the shop window.",
                    "seed": 99,
                    "cut": True,
                    "first": "",
                    "last": "",
                    "beat": "Right half of split shot.",
                    "source_take": "2026-04-01T12:00:00",
                    "trim_in": 20,
                    "trim_out": 56,
                    "patches": [
                        {
                            "id": "p_split",
                            "kind": "ai_chunk",
                            "in_frame": 24,
                            "out_frame": 44,
                            "exit_mode": "keep_ending",
                            "audio_mode": "keep_original",
                            "ref_mode": "video_ref",
                            "prompt": "",
                            "fade_in": 0,
                            "fade_out": 4,
                            "bypass": False,
                        }
                    ],
                }
            ],
        }

        reply_json = json.dumps({
            "prompt": "In @chunk, neon blue reflection shimmers across the wet coat as Elena passes.",
            "exit_mode": "keep_ending",
            "audio_mode": "keep_original",
            "loosen_ref": False,
            "note": "Localized lighting polish keeping original audio and ending.",
        })
        fake_comfy = _FakeComfy(reply_text=reply_json)
        snap = _snapshot_for_clip("qwen3.5_9b_int8_convrot.safetensors")

        result = asyncio.run(
            story_writer.draft_chunk_edit(
                tl,
                "b2",
                "p_split",
                instruction="Add a subtle neon blue reflection on her coat.",
                backend_ctx={"sequence": self.seq_name, "snapshot": snap, "timeline_id": "3", "comfy": fake_comfy},
            )
        )

        self.assertTrue(result["ok"])
        self.assertEqual(result["media_route"]["mode"], "video")
        self.assertEqual(len(fake_comfy.queued), 1)
        queued_prompt = fake_comfy.queued[0]["prompt"]
        class_types = {node["class_type"] for node in queued_prompt.values()}
        # Only text-gen nodes queued — NEVER any GPU video render node!
        self.assertIn("TextGenerateV2", class_types)
        self.assertIn("H3C_ChunkMediaSource", class_types)
        self.assertIn("PreviewAny", class_types)
        for forbidden in ("H3C_Timeline", "H3C_SaveSegment", "KSampler", "VAEDecode", "MiniMaxH3ReferenceToVideo"):
            self.assertNotIn(forbidden, class_types)

        # Verify H3C_ChunkMediaSource points at the archived source_take video and decodes exact frames [24, 44)
        src_node = next(n for n in queued_prompt.values() if n["class_type"] == "H3C_ChunkMediaSource")
        self.assertEqual(src_node["inputs"]["video_file"], "takes/seg_0001_20260401-120000/seg_0001.mp4")
        self.assertEqual(src_node["inputs"]["start_frame"], 24)
        self.assertEqual(src_node["inputs"]["end_frame"], 44)
        out = chunk_media_nodes.H3C_ChunkMediaSource.execute(**src_node["inputs"])
        images_tensor = out.args[0]
        self.assertEqual(images_tensor.shape[0], 20)
        first_rgb = tuple(float(images_tensor[0, ..., c].mean() * 255.0) for c in range(3))
        last_rgb = tuple(float(images_tensor[-1, ..., c].mean() * 255.0) for c in range(3))
        _assert_rgb_close(self, first_rgb, take_colors[24])
        _assert_rgb_close(self, last_rgb, take_colors[43])

    def test_draft_chunk_edit_retries_once_and_falls_back_to_plain_prose_without_queuing_gpu(self):
        tl = self._base_timeline_with_patch()
        fake_comfy = _FakeComfy()

        # 1. Plain prose twice -> retries exactly once (seed_offset=1) and accepts clean prose as prompt
        attempts = []

        async def fake_prose(system, user, images=(), **kwargs):
            attempts.append(kwargs)
            return "<think>hmm</think>\n```\nIn @chunk, steady rain falls harder on Elena's trench coat.\n```"

        with mock.patch.object(story_backend, "generate_text", side_effect=fake_prose):
            res = asyncio.run(
                story_writer.draft_chunk_edit(
                    tl,
                    "b1",
                    "p1",
                    instruction="Make the rain heavier.",
                    backend_ctx={"comfy": fake_comfy},
                )
            )

        self.assertEqual(len(attempts), 2)
        self.assertEqual(attempts[0].get("seed_offset"), 0)
        self.assertEqual(attempts[1].get("seed_offset"), 1)
        self.assertEqual(len(fake_comfy.queued), 0, "Plain HTTP/mocked draft must never queue ComfyUI")
        self.assertTrue(res["ok"])
        self.assertEqual(res["prompt"], "In @chunk, steady rain falls harder on Elena's trench coat.")
        self.assertEqual(res["exit_mode"], "keep_ending")
        self.assertEqual(res["audio_mode"], "keep_original")
        self.assertFalse(res["loosen_ref"])
        self.assertTrue(res.get("used_prose_fallback"))
        self.assertIn("prose", res["note"].lower())

        # 2. Malformed first reply, valid JSON on retry -> returns parsed JSON
        retry_calls = []

        async def fake_retry_ok(system, user, images=(), **kwargs):
            retry_calls.append(kwargs)
            if len(retry_calls) == 1:
                return "Not JSON at all"
            return json.dumps({
                "prompt": "In @chunk, Elena pulls up her collar against heavy rain.",
                "exit_mode": "keep_ending",
                "audio_mode": "regenerate",
                "loosen_ref": False,
                "note": "Heavy rain sound added.",
            })

        with mock.patch.object(story_backend, "generate_text", side_effect=fake_retry_ok):
            res2 = asyncio.run(
                story_writer.draft_chunk_edit(
                    tl,
                    "b1",
                    "p1",
                    instruction="Make rain heavier with louder rain audio.",
                    backend_ctx={},
                )
            )
        self.assertEqual(len(retry_calls), 2)
        self.assertEqual(res2["audio_mode"], "regenerate")
        self.assertFalse(res2.get("used_prose_fallback"))

        # 3. Empty JSON object twice -> raises ValueError
        async def fake_empty(system, user, images=(), **kwargs):
            return "{}"

        with mock.patch.object(story_backend, "generate_text", side_effect=fake_empty):
            with self.assertRaises(ValueError):
                asyncio.run(story_writer.draft_chunk_edit(tl, "b1", "p1", instruction="Fix it.", backend_ctx={}))

    def test_draft_bridge_prompt_respects_trim_source_take_and_stack_via_pyav(self):
        # Before clip (b1): 56-frame video, trimmed to trim_out=30 -> visible closing frame is 29 (NOT 55!)
        before_colors = _write_color_ramp_video(self.seq_dir / "seg_0001.mp4", frame_count=56, fps=24, offset=0)
        before_entry = {
            "index": 1,
            "stem": "seg_0001",
            "frames": 56,
            "context_frames": 0,
            "played": 56,
            "created": "2026-04-01T10:00:00",
            "video": {"file": "seg_0001.mp4", "fps": 24, "width": 16, "height": 16, "frames": 56},
            "timeline": {"box": "b1"},
        }
        _save_dummy_segment_safetensors(self.seq_dir, before_entry)

        # After clip (b2): archived split source_take in takes/, trimmed trim_in=20 -> visible opening frame is 20 (NOT 0!)
        take_dir = self.seq_dir / "takes" / "seg_0002_20260401-120001"
        take_dir.mkdir(parents=True, exist_ok=True)
        after_colors = _write_color_ramp_video(take_dir / "seg_0002.mp4", frame_count=56, fps=24, offset=25)
        after_entry = {
            "index": 2,
            "stem": "seg_0002",
            "frames": 56,
            "context_frames": 0,
            "played": 56,
            "created": "2026-04-01T12:00:01",
            "video": {"file": "seg_0002.mp4", "fps": 24, "width": 16, "height": 16, "frames": 56},
            "timeline": {"box": "b2"},
        }
        _save_dummy_segment_safetensors(take_dir, after_entry)

        store.write_manifest(
            str(self.seq_dir),
            {"version": 1, "name": self.seq_name, "segments": [before_entry], "takes": []},
        )

        tl = {
            "version": 1,
            "requires": ["clip-edits-1"],
            "prompt": "Cinematic neon noir.",
            "boxes": [
                {
                    "id": "b1",
                    "frames": 56,
                    "prompt": "Elena turns at the alley corner.",
                    "seed": 1,
                    "cut": False,
                    "first": "",
                    "last": "",
                    "beat": "Elena approaches the alley corner.",
                    "trim_out": 30,
                },
                {
                    "id": "b2",
                    "frames": 56,
                    "prompt": "Close-up of Elena unlocking the iron door.",
                    "seed": 2,
                    "cut": True,
                    "first": "",
                    "last": "",
                    "beat": "Elena unlocks the heavy iron door.",
                    "source_take": "2026-04-01T12:00:01",
                    "trim_in": 20,
                    "trim_out": 56,
                },
            ],
            "bridges": [{"before": "b2", "frames": 29, "seed": 7, "prompt": ""}],
        }

        captured = []

        async def fake_bridge_gen(system, user, images=(), **kwargs):
            captured.append({"system": system, "user": user, "images": list(images), "kwargs": kwargs})
            return json.dumps({
                "prompt": "The camera glides smoothly from the wet alley corner into a tight push-in on Elena's hand turning the brass key in the iron door.",
                "note": "Bridges the wide alley turn into the close-up door unlock with steady rain ambience.",
            })

        with mock.patch.object(story_backend, "generate_text", side_effect=fake_bridge_gen):
            res = asyncio.run(
                story_writer.draft_bridge_prompt(
                    tl,
                    "b1",
                    "b2",
                    backend_ctx={"sequence": self.seq_name},
                )
            )

        self.assertTrue(res["ok"])
        self.assertIn("brass key", res["prompt"])
        self.assertIn("Bridges", res["note"])
        self.assertEqual(len(captured), 1)
        imgs = captured[0]["images"]
        before_imgs = [im for im in imgs if im.get("side") == "before"]
        after_imgs = [im for im in imgs if im.get("side") == "after"]
        self.assertGreaterEqual(len(before_imgs), 1)
        self.assertGreaterEqual(len(after_imgs), 1)
        # Closing frame of `before` MUST be trim_out - 1 == 29 (NOT 55)
        self.assertEqual(before_imgs[-1]["frame"], 29)
        _assert_rgb_close(self, _mean_rgb(before_imgs[-1]["path"]), before_colors[29])
        # Opening frame of `after` MUST be trim_in == 20 (NOT 0)
        self.assertEqual(after_imgs[0]["frame"], 20)
        _assert_rgb_close(self, _mean_rgb(after_imgs[0]["path"]), after_colors[20])

        # User context includes both clips' beats and prompts
        user_text = captured[0]["user"]
        self.assertIn("Elena approaches the alley corner.", user_text)
        self.assertIn("Elena turns at the alley corner.", user_text)
        self.assertIn("Elena unlocks the heavy iron door.", user_text)
        self.assertIn("Close-up of Elena unlocking the iron door.", user_text)

        # Part 2: Active rendered patch on `before`'s closing edge -> stack@b1.mp4 pixels are extracted!
        patch_rgb = (235, 20, 235)
        _write_color_ramp_video(self.seq_dir / "patch@p_end.mp4", frame_count=56, fps=24, solid_rgb=patch_rgb)
        patch_entry = {
            "patch": "p_end",
            "box": "b1",
            "stem": "patch@p_end",
            "frames": 56,
            "context_frames": 0,
            "played": 56,
            "base_take": "2026-04-01T10:00:00",
            "created": "2026-04-01T13:00:00",
            "patch_origin_frame": 0,
            "patch_window": {"is_full_clip": True, "output_start_l": 0, "context_frames": 0},
            "video": {"file": "patch@p_end.mp4", "fps": 24, "width": 16, "height": 16, "frames": 56},
            "timeline": {"box": "b1", "patch": "p_end"},
        }
        _save_dummy_segment_safetensors(self.seq_dir, patch_entry)
        store.write_manifest(
            str(self.seq_dir),
            {"version": 1, "name": self.seq_name, "segments": [before_entry], "patches": [patch_entry], "takes": []},
        )
        tl_patched = copy.deepcopy(tl)
        tl_patched["boxes"][0]["patches"] = [
            {
                "id": "p_end",
                "kind": "ai_chunk",
                "in_frame": 20,
                "out_frame": 30,
                "exit_mode": "keep_ending",
                "audio_mode": "keep_original",
                "ref_mode": "video_ref",
                "prompt": "Magenta neon flash.",
                "fade_in": 0,
                "fade_out": 0,
                "bypass": False,
            }
        ]
        captured.clear()
        with mock.patch.object(story_backend, "generate_text", side_effect=fake_bridge_gen):
            asyncio.run(
                story_writer.draft_bridge_prompt(
                    tl_patched,
                    "b1",
                    "b2",
                    backend_ctx={"sequence": self.seq_name},
                )
            )
        before_patched_imgs = [im for im in captured[0]["images"] if im.get("side") == "before"]
        self.assertGreaterEqual(len(before_patched_imgs), 1)
        _assert_rgb_close(self, _mean_rgb(before_patched_imgs[-1]["path"]), patch_rgb)
        self.assertTrue((self.seq_dir / f"{stacks.stem('b1')}.mp4").is_file())

        # Part 3: Shrinking trim_out to 15 (before patch [20, 30) and making old stack@b1 stale) must NOT read stale stack@
        tl_retrimmed = copy.deepcopy(tl)
        tl_retrimmed["boxes"][0]["trim_out"] = 15
        captured.clear()
        with mock.patch.object(story_backend, "generate_text", side_effect=fake_bridge_gen):
            asyncio.run(
                story_writer.draft_bridge_prompt(
                    tl_retrimmed,
                    "b1",
                    "b2",
                    backend_ctx={"sequence": self.seq_name},
                )
            )
        before_retrimmed_imgs = [im for im in captured[0]["images"] if im.get("side") == "before"]
        self.assertEqual(before_retrimmed_imgs[-1]["frame"], 14)
        _assert_rgb_close(self, _mean_rgb(before_retrimmed_imgs[-1]["path"]), before_colors[14])

    def test_http_routes_register_and_handle_chunk_edit_and_bridge_draft(self):
        # 1. Verify route constants & registration
        self.assertEqual(routes.CHUNK_EDIT_ROUTE, "/h3c/story/chunk-edit")
        self.assertEqual(routes.BRIDGE_DRAFT_ROUTE, "/h3c/story/bridge-draft")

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
        self.assertIn(routes.CHUNK_EDIT_ROUTE, registered_posts)
        self.assertIn(routes.BRIDGE_DRAFT_ROUTE, registered_posts)

        # 2. POST /h3c/story/chunk-edit returns media_route + parsed edit fields
        _write_color_ramp_video(self.seq_dir / "seg_0001.mp4", frame_count=56, fps=24)
        seg_entry = {
            "index": 1,
            "stem": "seg_0001",
            "frames": 56,
            "context_frames": 0,
            "played": 56,
            "created": "2026-04-01T10:00:00",
            "video": {"file": "seg_0001.mp4", "fps": 24, "width": 16, "height": 16, "frames": 56},
            "timeline": {"box": "b1"},
        }
        store.write_manifest(str(self.seq_dir), {"version": 1, "name": self.seq_name, "segments": [seg_entry], "takes": []})

        tl = self._base_timeline_with_patch()
        snap = _snapshot_for_clip("qwen3.5_9b_int8_convrot.safetensors")

        async def run_routes():
            fake_comfy = _FakeComfy(
                reply_text=json.dumps({
                    "prompt": "In @chunk, amber streetlamp glints off her coat.",
                    "exit_mode": "keep_ending",
                    "audio_mode": "keep_original",
                    "loosen_ref": False,
                    "note": "Subtle warm highlight.",
                })
            )
            with mock.patch.object(story_writer.WRITER_JOBS, "comfy", fake_comfy):
                resp = await routes.story_chunk_edit(
                    _FakeRequest({
                        "timeline": tl,
                        "sequence": self.seq_name,
                        "box_id": "b1",
                        "patch_id": "p1",
                        "instruction": "Add warm amber glint on her coat.",
                        "history": [],
                        "snapshot": snap,
                        "timeline_id": "3",
                        "chunk_media_mode": "auto",
                    })
                )
            self.assertEqual(resp.status, 200)
            payload = json.loads(resp.text)
            self.assertTrue(payload["ok"])
            self.assertIn("@chunk", payload["prompt"])
            self.assertEqual(payload["exit_mode"], "keep_ending")
            self.assertEqual(payload["audio_mode"], "keep_original")
            self.assertFalse(payload["loosen_ref"])
            self.assertEqual(payload["note"], "Subtle warm highlight.")
            self.assertEqual(payload["media_route"]["mode"], "video")
            self.assertIn("Qwen 3.5", payload["media_route"]["reason"])

            # Invalid chunk_media_mode -> 400
            bad_resp = await routes.story_chunk_edit(
                _FakeRequest({
                    "timeline": tl,
                    "sequence": self.seq_name,
                    "box_id": "b1",
                    "patch_id": "p1",
                    "instruction": "Test",
                    "chunk_media_mode": "invalid_mode",
                })
            )
            self.assertEqual(bad_resp.status, 400)
            self.assertFalse(json.loads(bad_resp.text)["ok"])

            # Non-JSON body -> 400
            empty_resp = await routes.story_chunk_edit(_FakeRequest(None))
            self.assertEqual(empty_resp.status, 400)

            # POST /h3c/story/bridge-draft (with plain prose fallback after 1 retry)
            tl2 = {
                "version": 1,
                "prompt": "Noir",
                "boxes": [
                    {"id": "b1", "frames": 56, "prompt": "Clip 1", "seed": 1, "cut": False, "first": "", "last": "", "beat": "Beat 1"},
                    {"id": "b2", "frames": 56, "prompt": "Clip 2", "seed": 2, "cut": True, "first": "", "last": "", "beat": "Beat 2"},
                ],
            }
            calls = []

            async def fake_bridge_prose(system, user, images=(), **kwargs):
                calls.append(kwargs)
                return "<think>plan</think>Smooth dolly transition through drifting rain mist into the doorway."

            with mock.patch.object(story_backend, "generate_text", side_effect=fake_bridge_prose):
                b_resp = await routes.story_bridge_draft(
                    _FakeRequest({
                        "timeline": tl2,
                        "sequence": self.seq_name,
                        "before_box_id": "b1",
                        "after_box_id": "b2",
                    })
                )
            self.assertEqual(b_resp.status, 200)
            self.assertEqual(len(calls), 2)
            b_data = json.loads(b_resp.text)
            self.assertTrue(b_data["ok"])
            self.assertEqual(b_data["prompt"], "Smooth dolly transition through drifting rain mist into the doorway.")
            self.assertIn("prose", b_data["note"].lower())

            # Identical before/after box IDs -> 400
            b_bad = await routes.story_bridge_draft(
                _FakeRequest({"timeline": tl2, "before_box_id": "b1", "after_box_id": "b1"})
            )
            self.assertEqual(b_bad.status, 400)
            self.assertFalse(json.loads(b_bad.text)["ok"])

            # Gemma 4 snapshot -> video_audio route; manual keyframes override on Qwen 3.5 -> keyframes route
            gemma_snap = _snapshot_for_clip("gemma4_12b_it.safetensors")
            fake_gemma = _FakeComfy(
                reply_text=json.dumps({
                    "prompt": "In @chunk, footsteps echo louder.",
                    "exit_mode": "keep_ending",
                    "audio_mode": "regenerate",
                    "loosen_ref": False,
                    "note": "Audio footsteps boosted.",
                })
            )
            with mock.patch.object(story_writer.WRITER_JOBS, "comfy", fake_gemma):
                g_resp = await routes.story_chunk_edit(
                    _FakeRequest({
                        "timeline": tl,
                        "sequence": self.seq_name,
                        "box_id": "b1",
                        "patch_id": "p1",
                        "instruction": "Boost footstep echoes.",
                        "snapshot": gemma_snap,
                        "timeline_id": "3",
                        "chunk_media_mode": "auto",
                    })
                )
            self.assertEqual(g_resp.status, 200)
            g_data = json.loads(g_resp.text)
            self.assertEqual(g_data["media_route"]["mode"], "video_audio")
            self.assertIn("Gemma 4", g_data["media_route"]["reason"])

            fake_kf = _FakeComfy(
                reply_text=json.dumps({
                    "prompt": "In @chunk, softer amber glow.",
                    "exit_mode": "keep_ending",
                    "audio_mode": "keep_original",
                    "loosen_ref": False,
                    "note": "Keyframes mode.",
                })
            )
            with mock.patch.object(story_writer.WRITER_JOBS, "comfy", fake_kf):
                kf_resp = await routes.story_chunk_edit(
                    _FakeRequest({
                        "timeline": tl,
                        "sequence": self.seq_name,
                        "box_id": "b1",
                        "patch_id": "p1",
                        "instruction": "Soften amber glow.",
                        "snapshot": snap,
                        "timeline_id": "3",
                        "chunk_media_mode": "keyframes",
                    })
                )
            self.assertEqual(kf_resp.status, 200)
            self.assertEqual(json.loads(kf_resp.text)["media_route"]["mode"], "keyframes")

        asyncio.run(run_routes())

    def test_draft_chunk_edit_uses_patch_ai_history_and_bridge_infers_before_and_handles_freeze(self):
        # 1. patch.ai_history is automatically read when history=None
        tl = self._base_timeline_with_patch()
        tl["boxes"][0]["patches"][0]["ai_history"] = [
            {"instruction": "Try warmer streetlights.", "prompt": "In @chunk, warm amber streetlights.", "note": "Warm pass"}
        ]
        seen_users = []

        async def fake_gen(system, user, images=(), **kwargs):
            seen_users.append(user)
            return json.dumps({
                "prompt": "In @chunk, deepen the amber glow on the wet cobblestones.",
                "exit_mode": "keep_ending",
                "audio_mode": "keep_original",
                "loosen_ref": False,
                "note": "Deepened amber glow.",
            })

        with mock.patch.object(story_backend, "generate_text", side_effect=fake_gen):
            res = asyncio.run(
                story_writer.draft_chunk_edit(
                    tl,
                    "b1",
                    "p1",
                    instruction="Make it a touch deeper.",
                    history=None,
                    backend_ctx={},
                )
            )
        self.assertTrue(res["ok"])
        self.assertIn("Try warmer streetlights.", seen_users[0])

        # 2. draft_bridge_prompt infers before_box_id when omitted, handles freeze clip, and strips stray @chunk
        freeze_colors = _write_color_ramp_video(self.seq_dir / "seg_0001.mp4", frame_count=56, fps=24, offset=3)
        base_entry = {
            "index": 1,
            "stem": "seg_0001",
            "frames": 56,
            "context_frames": 0,
            "played": 56,
            "created": "2026-04-01T10:00:00",
            "video": {"file": "seg_0001.mp4", "fps": 24, "width": 16, "height": 16, "frames": 56},
            "timeline": {"box": "b1"},
        }
        store.write_manifest(str(self.seq_dir), {"version": 1, "name": self.seq_name, "segments": [base_entry], "takes": []})

        tl_freeze = {
            "version": 1,
            "requires": ["clip-edits-1"],
            "prompt": "Noir",
            "boxes": [
                {
                    "id": "b_hold",
                    "frames": 56,
                    "prompt": "Held frame on Elena.",
                    "seed": 1,
                    "cut": False,
                    "first": "",
                    "last": "",
                    "beat": "Freeze hold before cut.",
                    "freeze": {"source_take": "2026-04-01T10:00:00", "source_frame": 18, "frames": 24},
                },
                {
                    "id": "b_next",
                    "frames": 56,
                    "prompt": "Elena steps inside.",
                    "seed": 2,
                    "cut": True,
                    "first": "",
                    "last": "",
                    "beat": "Steps into hallway.",
                },
            ],
        }
        bridge_imgs = []

        async def fake_bridge(system, user, images=(), **kwargs):
            bridge_imgs.extend(images)
            return json.dumps({
                "prompt": "From @chunk the frozen frame thaws as Elena steps smoothly into the warm hallway.",
                "note": "Thaws the hold into movement.",
            })

        with mock.patch.object(story_backend, "generate_text", side_effect=fake_bridge):
            bres = asyncio.run(
                story_writer.draft_bridge_prompt(
                    tl_freeze,
                    None,
                    "b_next",
                    backend_ctx={"sequence": self.seq_name},
                )
            )
        self.assertTrue(bres["ok"])
        self.assertEqual(bres["before_box_id"], "b_hold")
        self.assertNotIn("@chunk", bres["prompt"])
        before_hold = [im for im in bridge_imgs if im.get("side") == "before"]
        self.assertEqual(len(before_hold), 1)
        self.assertEqual(before_hold[0]["frame"], 18)
        _assert_rgb_close(self, _mean_rgb(before_hold[0]["path"]), freeze_colors[18])

        # Materializing stack@b_hold.mp4 must still produce 1 frame at source_frame=18 (consistent freeze extraction)
        from h3_continuity import timeline as rules
        parsed_freeze = rules.parse(json.dumps(tl_freeze))
        manifest = store.load_manifest(str(self.seq_dir))
        built_freeze_stack = stacks.ensure_clip_stack(str(self.seq_dir), parsed_freeze, manifest, 0)
        self.assertIsNotNone(built_freeze_stack)
        bridge_imgs.clear()
        with mock.patch.object(story_backend, "generate_text", side_effect=fake_bridge):
            asyncio.run(
                story_writer.draft_bridge_prompt(
                    tl_freeze,
                    "b_hold",
                    "b_next",
                    backend_ctx={"sequence": self.seq_name},
                )
            )
        before_hold_after_stack = [im for im in bridge_imgs if im.get("side") == "before"]
        self.assertEqual(len(before_hold_after_stack), 1)
        self.assertEqual(before_hold_after_stack[0]["frame"], 18)

        # Missing pinned source_take must NOT fall back to an unvalidated stale stack@ on disk
        tl_missing_take = copy.deepcopy(tl_freeze)
        tl_missing_take["boxes"][0]["freeze"]["source_take"] = "2099-01-01T00:00:00"
        bridge_imgs.clear()
        with mock.patch.object(story_backend, "generate_text", side_effect=fake_bridge):
            asyncio.run(
                story_writer.draft_bridge_prompt(
                    tl_missing_take,
                    "b_hold",
                    "b_next",
                    backend_ctx={"sequence": self.seq_name},
                )
            )
        self.assertEqual([im for im in bridge_imgs if im.get("side") == "before"], [])

    def test_bridge_edge_extraction_holds_sequence_lock_around_ensure_clip_stack(self):
        import threading

        _write_color_ramp_video(self.seq_dir / "seg_0001.mp4", frame_count=56, fps=24)
        base_entry = {
            "index": 1,
            "stem": "seg_0001",
            "frames": 56,
            "context_frames": 0,
            "played": 56,
            "created": "2026-04-01T10:00:00",
            "video": {"file": "seg_0001.mp4", "fps": 24, "width": 16, "height": 16, "frames": 56},
            "timeline": {"box": "b1"},
        }
        _save_dummy_segment_safetensors(self.seq_dir, base_entry)
        _write_color_ramp_video(self.seq_dir / "patch@p_lock.mp4", frame_count=56, fps=24, solid_rgb=(20, 220, 180))
        patch_entry = {
            "patch": "p_lock",
            "box": "b1",
            "stem": "patch@p_lock",
            "frames": 56,
            "context_frames": 0,
            "played": 56,
            "base_take": "2026-04-01T10:00:00",
            "created": "2026-04-01T11:00:00",
            "patch_origin_frame": 0,
            "patch_window": {"is_full_clip": True, "output_start_l": 0, "context_frames": 0},
            "video": {"file": "patch@p_lock.mp4", "fps": 24, "width": 16, "height": 16, "frames": 56},
            "timeline": {"box": "b1", "patch": "p_lock"},
        }
        _save_dummy_segment_safetensors(self.seq_dir, patch_entry)
        store.write_manifest(
            str(self.seq_dir),
            {"version": 1, "name": self.seq_name, "segments": [base_entry], "patches": [patch_entry], "takes": []},
        )

        tl = {
            "version": 1,
            "requires": ["clip-edits-1"],
            "prompt": "Noir",
            "boxes": [
                {
                    "id": "b1",
                    "frames": 56,
                    "prompt": "Clip 1",
                    "seed": 1,
                    "cut": False,
                    "first": "",
                    "last": "",
                    "patches": [
                        {
                            "id": "p_lock",
                            "kind": "ai_chunk",
                            "in_frame": 30,
                            "out_frame": 56,
                            "exit_mode": "keep_ending",
                            "audio_mode": "keep_original",
                            "ref_mode": "video_ref",
                            "prompt": "Teal light.",
                            "fade_in": 0,
                            "fade_out": 0,
                            "bypass": False,
                        }
                    ],
                },
                {"id": "b2", "frames": 56, "prompt": "Clip 2", "seed": 2, "cut": True, "first": "", "last": ""},
            ],
        }

        class _TrackedLock:
            def __init__(self):
                self._lock = threading.RLock()
                self.depth = 0
                self.entries = 0

            def __enter__(self):
                self._lock.acquire()
                self.depth += 1
                self.entries += 1
                return self

            def __exit__(self, *exc):
                self.depth -= 1
                self._lock.release()
                return False

        tracked = _TrackedLock()
        real_ensure = stacks.ensure_clip_stack
        lock_depths_seen = []

        def spy_ensure(*args, **kwargs):
            lock_depths_seen.append(tracked.depth)
            return real_ensure(*args, **kwargs)

        async def fake_gen(system, user, images=(), **kwargs):
            return json.dumps({"prompt": "Smooth teal bridge.", "note": "Locked cleanly."})

        locked_folders = []

        def tracked_read_lock(folder):
            locked_folders.append(folder)
            return tracked

        with mock.patch.object(nodes, "sequence_read_lock", side_effect=tracked_read_lock), \
             mock.patch.object(stacks, "ensure_clip_stack", side_effect=spy_ensure), \
             mock.patch.object(story_backend, "generate_text", side_effect=fake_gen):
            res = asyncio.run(
                story_writer.draft_bridge_prompt(tl, "b1", "b2", backend_ctx={"sequence": self.seq_name})
            )
        self.assertTrue(res["ok"])
        self.assertEqual(lock_depths_seen, [1], "stacks.ensure_clip_stack must run while holding nodes.sequence_read_lock")
        self.assertEqual(tracked.depth, 0)
        self.assertEqual(len(locked_folders), 1)
        self.assertTrue(locked_folders[0].endswith(self.seq_name))

    def test_routes_reject_traversal_and_non_string_sequence_and_corrupt_video_with_400(self):
        tl = self._base_timeline_with_patch()
        tl_bridge = {
            "version": 1,
            "prompt": "Noir",
            "boxes": [
                {"id": "b1", "frames": 56, "prompt": "Clip 1", "seed": 1, "cut": False, "first": "", "last": ""},
                {"id": "b2", "frames": 56, "prompt": "Clip 2", "seed": 2, "cut": True, "first": "", "last": ""},
            ],
        }

        async def run_security_and_error_checks():
            llm_calls = []

            async def fake_gen(system, user, images=(), **kwargs):
                llm_calls.append(user)
                return json.dumps({
                    "prompt": "In @chunk, subtle rain.",
                    "exit_mode": "keep_ending",
                    "audio_mode": "keep_original",
                    "loosen_ref": False,
                    "note": "OK.",
                })

            with mock.patch.object(story_backend, "generate_text", side_effect=fake_gen):
                for bad_seq in ("../escape", "/etc/passwd", "..\\windows", 123, ["bad"]):
                    c_resp = await routes.story_chunk_edit(
                        _FakeRequest({
                            "timeline": tl,
                            "sequence": bad_seq,
                            "box_id": "b1",
                            "patch_id": "p1",
                            "instruction": "Test traversal.",
                        })
                    )
                    self.assertEqual(c_resp.status, 400, f"chunk-edit must reject sequence={bad_seq!r}")
                    self.assertFalse(json.loads(c_resp.text)["ok"])

                    b_resp = await routes.story_bridge_draft(
                        _FakeRequest({
                            "timeline": tl_bridge,
                            "sequence": bad_seq,
                            "before_box_id": "b1",
                            "after_box_id": "b2",
                        })
                    )
                    self.assertEqual(b_resp.status, 400, f"bridge-draft must reject sequence={bad_seq!r}")
                    self.assertFalse(json.loads(b_resp.text)["ok"])

                self.assertEqual(len(llm_calls), 0, "Invalid/traversal sequence must never reach the LLM")

                # Direct Python calls also raise ValueError on invalid sequence
                with self.assertRaises(ValueError):
                    await story_writer.draft_chunk_edit(
                        tl, "b1", "p1", instruction="Direct check.", backend_ctx={"sequence": "../escape"}
                    )
                with self.assertRaises(ValueError):
                    await story_writer.draft_bridge_prompt(
                        tl_bridge, "b1", "b2", backend_ctx={"sequence": "../escape"}
                    )

                # Valid non-existent sequence name still succeeds gracefully as text-only (HTTP 200)
                ok_new_seq = await routes.story_chunk_edit(
                    _FakeRequest({
                        "timeline": tl,
                        "sequence": "brand_new_seq",
                        "box_id": "b1",
                        "patch_id": "p1",
                        "instruction": "Text-only draft for valid new sequence.",
                    })
                )
                self.assertEqual(ok_new_seq.status, 200)
                ok_data = json.loads(ok_new_seq.text)
                self.assertTrue(ok_data["ok"])
                self.assertEqual(ok_data["media_route"]["mode"], "none")

            # Corrupt .mp4 file must return HTTP 400 (NOT unhandled 500 av.error.FFmpegError) on BOTH routes
            corrupt_path = self.seq_dir / "seg_0001.mp4"
            corrupt_path.write_bytes(b"not a valid mp4 container")
            corrupt_entry = {
                "index": 1,
                "stem": "seg_0001",
                "frames": 56,
                "context_frames": 0,
                "played": 56,
                "created": "2026-04-01T10:00:00",
                "video": {"file": "seg_0001.mp4", "fps": 24, "width": 16, "height": 16, "frames": 56},
                "timeline": {"box": "b1"},
            }
            store.write_manifest(
                str(self.seq_dir),
                {"version": 1, "name": self.seq_name, "segments": [corrupt_entry], "takes": []},
            )

            corrupt_bridge = await routes.story_bridge_draft(
                _FakeRequest({
                    "timeline": tl_bridge,
                    "sequence": self.seq_name,
                    "before_box_id": "b1",
                    "after_box_id": "b2",
                })
            )
            self.assertEqual(corrupt_bridge.status, 400)
            self.assertFalse(json.loads(corrupt_bridge.text)["ok"])

            # Chunk edit with keyframes route exercises PyAV sample_chunk_keyframes on corrupt .mp4 -> HTTP 400
            qwen3vl_snap = _snapshot_for_clip("qwen3vl_8b_bf16.safetensors")
            corrupt_chunk = await routes.story_chunk_edit(
                _FakeRequest({
                    "timeline": tl,
                    "sequence": self.seq_name,
                    "box_id": "b1",
                    "patch_id": "p1",
                    "instruction": "Edit corrupt clip.",
                    "snapshot": qwen3vl_snap,
                    "timeline_id": "3",
                    "chunk_media_mode": "keyframes",
                })
            )
            self.assertEqual(corrupt_chunk.status, 400)
            self.assertFalse(json.loads(corrupt_chunk.text)["ok"])

        asyncio.run(run_security_and_error_checks())

    def test_chunk_edit_video_slot_cap_and_bridge_ref_sanitization(self):
        tl = self._base_timeline_with_patch()

        # 1. loosen_ref=False: @chunk occupies <Video 1>, capping external @videoN slots to MAX_REF_VIDEOS - 1 == 2
        async def fake_three_videos_keep_chunk(system, user, images=(), **kwargs):
            return json.dumps({
                "prompt": "In @chunk, blend motion from @video1, @video2, and @video3 cleanly.",
                "exit_mode": "keep_ending",
                "audio_mode": "keep_original",
                "loosen_ref": False,
                "note": "Blended references.",
            })

        with mock.patch.object(story_backend, "generate_text", side_effect=fake_three_videos_keep_chunk):
            res_capped = asyncio.run(
                story_writer.draft_chunk_edit(tl, "b1", "p1", instruction="Blend videos.", backend_ctx={})
            )
        self.assertIn("@chunk", res_capped["prompt"])
        self.assertIn("@video1", res_capped["prompt"])
        self.assertIn("@video2", res_capped["prompt"])
        self.assertNotIn("@video3", res_capped["prompt"])
        self.assertIn("@video3", res_capped["note"])

        # 2. loosen_ref=True: all 3 external @videoN slots allowed
        async def fake_three_videos_loosen(system, user, images=(), **kwargs):
            return json.dumps({
                "prompt": "Blend fresh motion from @video1, @video2, and @video3.",
                "exit_mode": "keep_ending",
                "audio_mode": "regenerate",
                "loosen_ref": True,
                "note": "Loosened.",
            })

        with mock.patch.object(story_backend, "generate_text", side_effect=fake_three_videos_loosen):
            res_full = asyncio.run(
                story_writer.draft_chunk_edit(tl, "b1", "p1", instruction="Fresh blend.", backend_ctx={})
            )
        self.assertIn("@video1", res_full["prompt"])
        self.assertIn("@video2", res_full["prompt"])
        self.assertIn("@video3", res_full["prompt"])

        # 3. draft_bridge_prompt omits @imageN/@audioN refs from Cast block and strips hallucinated @image1/@chunk
        tl_bridge = copy.deepcopy(tl)
        tl_bridge["boxes"].append(
            {"id": "b2", "frames": 56, "prompt": "Elena enters doorway.", "seed": 2, "cut": True, "first": "", "last": "", "beat": "Enters."}
        )
        seen_bridge_users = []

        async def fake_bridge_hallucinated_refs(system, user, images=(), **kwargs):
            seen_bridge_users.append(user)
            return json.dumps({
                "prompt": "Elena (@image1) glides from @chunk under the awning into the doorway with @audio1 rain.",
                "note": "Smooth glide.",
            })

        with mock.patch.object(story_backend, "generate_text", side_effect=fake_bridge_hallucinated_refs):
            bres = asyncio.run(story_writer.draft_bridge_prompt(tl_bridge, "b1", "b2", backend_ctx={}))
        self.assertNotIn("refs: @image1", seen_bridge_users[0])
        self.assertIn("charcoal trench coat", seen_bridge_users[0])
        self.assertNotIn("@image1", bres["prompt"])
        self.assertNotIn("@audio1", bres["prompt"])
        self.assertNotIn("@chunk", bres["prompt"])
        self.assertEqual(bres["note"], "Smooth glide.")

    def test_final_review_m4_audio_patch_kind_guidance_and_route_forwarding(self):
        tl = {
            "version": 1,
            "requires": ["clip-edits-1"],
            "prompt": "Noir alley.",
            "boxes": [{
                "id": "b1",
                "frames": 90,
                "prompt": "Elena walks past a dripping awning.",
                "seed": 1,
                "cut": True,
                "first": "",
                "last": "",
                "patches": [{
                    "id": "pa1",
                    "kind": "audio_patch",
                    "in_frame": 10,
                    "out_frame": 50,
                    "audio_mode": "ai_audio_only",
                    "prompt": "",
                }],
            }],
        }
        seen = []

        async def fake_audio_gen(system, user, images=(), **kwargs):
            seen.append((system, user))
            return json.dumps({
                "prompt": "Heavy rain drumming on canvas, distant siren, soft footsteps.",
                "exit_mode": "keep_ending",
                "audio_mode": "regenerate",
                "loosen_ref": True,
                "note": "Audio-only rain and siren.",
            })

        with mock.patch.object(story_backend, "generate_text", side_effect=fake_audio_gen):
            res = asyncio.run(
                story_writer.draft_chunk_edit(
                    tl,
                    "b1",
                    "pa1",
                    patch_kind="audio_patch",
                    audio_mode="ai_audio_only",
                    instruction="Add heavier rain and a distant siren.",
                    backend_ctx={},
                )
            )
        self.assertTrue(res["ok"])
        self.assertEqual(len(seen), 1)
        sys_prompt, user_prompt = seen[0]
        self.assertIn("AUDIO-ONLY", sys_prompt)
        self.assertIn("NEVER write `@chunk`, `@imageN`, or `@videoN`", sys_prompt)
        self.assertIn("audio_patch", user_prompt)

        # Verify POST /h3c/story/chunk-edit forwards patch_kind through routes.story_chunk_edit
        class FakeReq:
            async def json(self):
                return {
                    "timeline": tl,
                    "box_id": "b1",
                    "patch_id": "pa1",
                    "patch_kind": "audio_patch",
                    "audio_mode": "ai_audio_only",
                    "instruction": "Softer footsteps.",
                }

        with mock.patch.object(story_writer, "draft_chunk_edit", new=mock.AsyncMock(return_value={"ok": True, "prompt": "Soft footsteps."})) as spy_draft:
            resp = asyncio.run(routes.story_chunk_edit(FakeReq()))
        self.assertEqual(resp.status, 200)
        self.assertEqual(spy_draft.call_args.kwargs.get("patch_kind"), "audio_patch")


if __name__ == "__main__":
    unittest.main()
