"""Tests for H3C_ChunkMediaSource, model-family chunk media routing, and standalone Generate Text example."""

import asyncio
import base64
import copy
import io
import json
import math
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import numpy as np
import torch
from PIL import Image
from safetensors.torch import save_file

from tests.continuity_support import enable_comfy_cpu

enable_comfy_cpu()

import folder_paths  # noqa: E402
from h3_continuity import (  # noqa: E402
    llm,
    media,
    nodes,
    routes,
    still_nodes,
    stills,
    store,
    story_backend,
    story_writer,
    timeline_node,
    timing,
)


def _snapshot_for_clip(
    clip_name: str,
    *,
    class_type: str = "TextGenerateV2",
    loader_type: str = "CLIPLoader",
    extra_tg_inputs: dict | None = None,
) -> dict:
    if loader_type == "DualCLIPLoader":
        loader_inputs = {"clip_name1": "t5xxl_fp16.safetensors", "clip_name2": clip_name, "type": "flux"}
    else:
        loader_inputs = {"clip_name": clip_name, "type": "qwen_image"}
    tg_inputs = {
        "clip": ["1", 0],
        "prompt": "old prompt",
        "max_length": 512,
        "sampling_mode": "on",
        "sampling_mode.seed": 7,
        "use_default_template": True,
    }
    if extra_tg_inputs:
        tg_inputs.update(extra_tg_inputs)
    return {
        "1": {"class_type": loader_type, "inputs": loader_inputs},
        "2": {"class_type": class_type, "inputs": tg_inputs, "_meta": {"title": "Generate Text"}},
        "3": {
            "class_type": "H3C_Timeline",
            "inputs": {
                "name": "demo",
                "timeline": "{}",
                "text_generator": ["2", 0],
            },
        },
    }


def _resolve_mode(clip_name: str, requested_mode: str = "auto", *, class_type: str = "TextGenerateV2") -> dict:
    snap = _snapshot_for_clip(clip_name, class_type=class_type)
    return story_backend.resolve_chunk_media_mode(snap, "3", requested_mode=requested_mode)


class _FakeComfy:
    def __init__(self, reply_text="Chunk edit suggestion"):
        self.reply_text = reply_text
        self.queued = []
        self._history = {}

    async def queue(self, prompt, outputs=None, front=False):
        prompt_id = f"p_{len(self.queued) + 1}"
        self.queued.append({"prompt_id": prompt_id, "prompt": copy.deepcopy(prompt), "outputs": outputs, "front": front})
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
    frame_count: int = 24,
    *,
    fps: int = 24,
    audio=None,
    size: int = 16,
) -> list[tuple[int, int, int]]:
    """Write a small video where frame i has a distinct solid RGB color so frame slicing can be verified."""
    colors = []
    frames = []
    for i in range(frame_count):
        r = (20 + i * 9) % 240
        g = (220 - i * 7) % 240
        b = (50 + i * 11) % 240
        colors.append((r, g, b))
        arr = np.zeros((size, size, 3), dtype=np.float32)
        arr[..., 0] = r / 255.0
        arr[..., 1] = g / 255.0
        arr[..., 2] = b / 255.0
        frames.append(arr)
    tensor = torch.from_numpy(np.stack(frames, axis=0))
    media.write_segment_video(str(path), tensor, fps, 10, audio=audio)
    return colors


def _has_box_red_pixels(rgb_u8: np.ndarray, *, tolerance: int = 25) -> bool:
    """Return True if any pixel in `rgb_u8` (`[H, W, 3]`) matches Change-box red `#FF3B30` within `tolerance`."""
    target = np.array([255, 59, 48], dtype=np.int16)
    diff = np.abs(rgb_u8.astype(np.int16) - target).max(axis=-1)
    return bool((diff <= tolerance).any())


class ChunkMediaRoutingTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="h3c-chunk-media-")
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
            side_effect=lambda kind: str({"input": self.input_dir, "output": self.output_dir, "temp": self.temp_dir}[kind]),
        ).start()

        self.seq_name = "demo_seq"
        self.seq_dir = Path(store.sequence_dir(nodes.sequences_root(), self.seq_name))
        self.seq_dir.mkdir(parents=True, exist_ok=True)

    def test_detect_clip_family_and_auto_routes(self):
        # Qwen 3.5 / 3.8 -> video (no audio)
        self.assertEqual(_resolve_mode("qwen3.5_9b_int8_convrot.safetensors", "auto")["mode"], "video")
        self.assertEqual(_resolve_mode("qwen3.8_27b_minimax_h3_image_pe_w4a8_gptq.safetensors", "auto")["mode"], "video")
        self.assertEqual(
            story_backend.detect_clip_family(_snapshot_for_clip("subdir\\qwen35_9b.safetensors"), "2"),
            {"family": "qwen35", "clip_name": "subdir\\qwen35_9b.safetensors", "auto_mode": "video"},
        )

        # Gemma 4 non-31B -> video_audio
        self.assertEqual(_resolve_mode("gemma4_12b_it.safetensors", "auto")["mode"], "video_audio")
        self.assertEqual(_resolve_mode("gemma-4-e4b-it.safetensors", "auto")["mode"], "video_audio")
        self.assertEqual(
            story_backend.detect_clip_family(_snapshot_for_clip("gemma4_12b_it.safetensors"), "2")["family"],
            "gemma4",
        )

        # Review Focus #4: Qwen3-VL, Gemma 4 31B, and unknown CLIPs NEVER get raw videos/audios in Auto
        self.assertEqual(_resolve_mode("qwen3vl_8b_bf16.safetensors", "auto")["mode"], "keyframes")
        self.assertEqual(_resolve_mode("qwen3_vl_4b.safetensors", "auto")["mode"], "keyframes")
        self.assertEqual(_resolve_mode("qwen3-vl-8b.safetensors", "auto")["mode"], "keyframes")
        self.assertEqual(_resolve_mode("gemma-4-31b-it.safetensors", "auto")["mode"], "keyframes")
        self.assertEqual(_resolve_mode("gemma4_31b_bf16.safetensors", "auto")["mode"], "keyframes")
        self.assertEqual(_resolve_mode("unknown_clip.safetensors", "auto")["mode"], "keyframes")
        # qwen3_8b (Qwen 3 8B) must NOT falsely match Qwen 3.8!
        self.assertEqual(_resolve_mode("qwen3_8b.safetensors", "auto")["mode"], "keyframes")

        self.assertEqual(
            story_backend.detect_clip_family(_snapshot_for_clip("qwen3vl_8b_bf16.safetensors"), "2")["family"],
            "qwen3vl",
        )
        self.assertEqual(
            story_backend.detect_clip_family(_snapshot_for_clip("gemma-4-31b-it.safetensors"), "2")["family"],
            "gemma4_31b",
        )
        self.assertEqual(
            story_backend.detect_clip_family(_snapshot_for_clip("unknown_clip.safetensors"), "2")["family"],
            "unknown",
        )

        # Upstream walk handles DualCLIPLoader and intermediate nodes (e.g., LoraLoader / Reroute)
        dual_snap = _snapshot_for_clip("gemma4_12b_it.safetensors", loader_type="DualCLIPLoader")
        self.assertEqual(story_backend.detect_clip_family(dual_snap, "2")["family"], "gemma4")
        chained_snap = _snapshot_for_clip("qwen3.5_9b_int8_convrot.safetensors")
        chained_snap["15"] = {"class_type": "CLIPSetLastLayer", "inputs": {"clip": ["1", 0], "stop_at_clip_layer": -1}}
        chained_snap["2"]["inputs"]["clip"] = ["15", 0]
        self.assertEqual(story_backend.detect_clip_family(chained_snap, "2")["family"], "qwen35")

        # Manual override wins
        self.assertEqual(_resolve_mode("qwen3vl_8b_bf16.safetensors", "video_audio")["mode"], "video_audio")
        self.assertEqual(_resolve_mode("qwen3.5_9b_int8_convrot.safetensors", "keyframes")["mode"], "keyframes")
        self.assertEqual(_resolve_mode("gemma4_12b_it.safetensors", "video")["mode"], "video")

        # API LLM nodes without video/image support report honest `none` route (even on manual overrides);
        # unwired HTTP backend resolves to keyframes in auto.
        api_snap = {
            "10": {"class_type": "OpenAIChatNode", "inputs": {"prompt": "", "model": "gpt-4o"}},
            "3": {"class_type": "H3C_Timeline", "inputs": {"name": "demo", "timeline": "{}", "text_generator": ["10", 0]}},
        }
        api_auto = story_backend.resolve_chunk_media_mode(api_snap, "3", "auto")
        self.assertEqual(api_auto["mode"], "none")
        self.assertNotIn("sending keyframes", api_auto["reason"])
        api_override = story_backend.resolve_chunk_media_mode(api_snap, "3", "video_audio")
        self.assertEqual(api_override["mode"], "none")
        self.assertIn("requested video_audio", api_override["reason"])
        self.assertEqual(story_backend.resolve_chunk_media_mode(None, None, "auto")["mode"], "keyframes")

        with self.assertRaises(ValueError):
            _resolve_mode("qwen3.5_9b.safetensors", "bogus_mode")

    def test_build_comfy_prompt_wires_chunk_media_by_route(self):
        video_path = self.seq_dir / "seg_0001.mp4"
        colors = _write_color_ramp_video(video_path, frame_count=24, fps=24)
        chunk_media = {
            "sequence": self.seq_name,
            "video_file": "seg_0001.mp4",
            "start_frame": 4,
            "end_frame": 20,
            "audio_file": "seg_0001.safetensors",
            "fps": 24,
        }

        # 1. Video route (Qwen 3.5): injects H3C_ChunkMediaSource -> videos.video1 ONLY
        qwen35_snap = _snapshot_for_clip("qwen3.5_9b_int8_convrot.safetensors")
        qwen35_orig = copy.deepcopy(qwen35_snap)
        route_v = {}
        prompt_v, nid_v, _ = story_backend.build_comfy_prompt(
            qwen35_snap,
            "3",
            "sys",
            "edit chunk",
            chunk_media=chunk_media,
            chunk_media_mode="auto",
            media_route_out=route_v,
        )
        self.assertEqual(qwen35_snap, qwen35_orig)
        self.assertEqual(route_v["mode"], "video")
        tg_v = prompt_v[nid_v]["inputs"]
        self.assertIn("videos.video1", tg_v)
        self.assertFalse(any(k.startswith("audios.") for k in tg_v))
        src_v_id = tg_v["videos.video1"][0]
        self.assertEqual(tg_v["videos.video1"][1], 0)
        self.assertEqual(prompt_v[src_v_id]["class_type"], "H3C_ChunkMediaSource")
        self.assertEqual(prompt_v[src_v_id]["inputs"]["start_frame"], 4)
        self.assertEqual(prompt_v[src_v_id]["inputs"]["end_frame"], 20)

        # 2. Video+Audio route (Gemma 4 non-31B): wires both videos.video1 and audios.audio1 + 30s audio cap
        gemma_snap = _snapshot_for_clip("gemma4_12b_it.safetensors")
        long_chunk = {**chunk_media, "start_frame": 0, "end_frame": 800}  # 33.3s > 30s Gemma 4 cap
        route_va = {}
        prompt_va, nid_va, _ = story_backend.build_comfy_prompt(
            gemma_snap,
            "3",
            "sys",
            "edit chunk",
            chunk_media=long_chunk,
            chunk_media_mode="auto",
            media_route_out=route_va,
        )
        self.assertEqual(route_va["mode"], "video_audio")
        self.assertIn("30s", route_va["reason"])
        tg_va = prompt_va[nid_va]["inputs"]
        self.assertIn("videos.video1", tg_va)
        self.assertIn("audios.audio1", tg_va)
        src_va_id = tg_va["videos.video1"][0]
        self.assertEqual(tg_va["videos.video1"], [src_va_id, 0])
        self.assertEqual(tg_va["audios.audio1"], [src_va_id, 1])
        self.assertEqual(prompt_va[src_va_id]["class_type"], "H3C_ChunkMediaSource")
        self.assertEqual(prompt_va[src_va_id]["inputs"]["max_audio_seconds"], 30.0)

        # 3. Keyframes route (Review Focus #4: Qwen3-VL + Gemma 4 31B):
        #    wires sampled PNGs via H3C_StillImageSource into images.image1..K,
        #    includes boundary frames start_frame and end_frame-1, and sets NO videos/audios keys
        #    (even if stale videos/audios links existed on the canvas!).
        for clip_name in ("qwen3vl_8b_bf16.safetensors", "gemma-4-31b-it.safetensors", "unknown_clip.safetensors"):
            stale_snap = _snapshot_for_clip(
                clip_name,
                extra_tg_inputs={
                    "videos.video1": ["88", 0],
                    "audios.audio1": ["89", 0],
                },
            )
            stale_snap["88"] = {"class_type": "LoadImage", "inputs": {"image": "stale.png"}}
            stale_snap["89"] = {"class_type": "LoadAudio", "inputs": {"audio": "stale.wav"}}
            route_kf = {}
            prompt_kf, nid_kf, _ = story_backend.build_comfy_prompt(
                stale_snap,
                "3",
                "sys",
                "edit chunk",
                chunk_media=chunk_media,
                chunk_media_mode="auto",
                media_route_out=route_kf,
            )
            self.assertEqual(route_kf["mode"], "keyframes", clip_name)
            tg_kf = prompt_kf[nid_kf]["inputs"]
            self.assertFalse(any(k.startswith("videos.") or k == "video" for k in tg_kf), clip_name)
            self.assertFalse(any(k.startswith("audios.") or k == "audio" for k in tg_kf), clip_name)
            self.assertNotIn("88", prompt_kf)
            self.assertNotIn("89", prompt_kf)
            self.assertFalse(any(n.get("class_type") == "H3C_ChunkMediaSource" for n in prompt_kf.values()))

            image_keys = sorted(
                (k for k in tg_kf if k.startswith("images.image")),
                key=lambda k: int(k.replace("images.image", "")),
            )
            self.assertGreaterEqual(len(image_keys), 2)
            first_src = json.loads(prompt_kf[tg_kf[image_keys[0]][0]]["inputs"]["source"])
            last_src = json.loads(prompt_kf[tg_kf[image_keys[-1]][0]]["inputs"]["source"])
            self.assertEqual(prompt_kf[tg_kf[image_keys[0]][0]]["class_type"], "H3C_StillImageSource")
            # Execute H3C_StillImageSource on first & last keyframes to confirm boundary frames 4 and 19!
            px_first = stills.load_pixel_source(first_src)[0].mean(dim=(0, 1)).numpy() * 255.0
            px_last = stills.load_pixel_source(last_src)[0].mean(dim=(0, 1)).numpy() * 255.0
            self.assertLess(np.abs(px_first - np.array(colors[4])).max(), 12.0)
            self.assertLess(np.abs(px_last - np.array(colors[19])).max(), 12.0)

        # 4. Legacy TextGenerate mirrors singular video / audio / image
        legacy_va = _snapshot_for_clip("gemma4_12b_it.safetensors", class_type="TextGenerate")
        prompt_lva, nid_lva, _ = story_backend.build_comfy_prompt(
            legacy_va, "3", "sys", "usr", chunk_media=chunk_media, chunk_media_mode="auto"
        )
        tg_lva = prompt_lva[nid_lva]["inputs"]
        self.assertIn("video", tg_lva)
        self.assertIn("audio", tg_lva)
        self.assertNotIn("videos.video1", tg_lva)
        self.assertNotIn("audios.audio1", tg_lva)

        legacy_v = _snapshot_for_clip("qwen3.5_9b_int8_convrot.safetensors", class_type="TextGenerate")
        prompt_lv, nid_lv, _ = story_backend.build_comfy_prompt(
            legacy_v, "3", "sys", "usr", chunk_media=chunk_media, chunk_media_mode="auto"
        )
        tg_lv = prompt_lv[nid_lv]["inputs"]
        self.assertIn("video", tg_lv)
        self.assertNotIn("audio", tg_lv)

        legacy_kf = _snapshot_for_clip("qwen3vl_8b_bf16.safetensors", class_type="TextGenerate")
        kf_cache_dir = self.temp_dir / "h3c_chunk_keyframes"
        if kf_cache_dir.exists():
            for existing in kf_cache_dir.iterdir():
                existing.unlink()
        route_lkf = {}
        prompt_lkf, nid_lkf, _ = story_backend.build_comfy_prompt(
            legacy_kf, "3", "sys", "usr", chunk_media=chunk_media, chunk_media_mode="auto", media_route_out=route_lkf
        )
        tg_lkf = prompt_lkf[nid_lkf]["inputs"]
        self.assertIn("image", tg_lkf)
        self.assertNotIn("video", tg_lkf)
        self.assertNotIn("audio", tg_lkf)
        self.assertEqual(route_lkf["mode"], "keyframes")
        self.assertIn("1 keyframe", route_lkf["reason"])
        self.assertEqual(len(list(kf_cache_dir.glob("*.png"))), 1)

        # Legacy TextGenerate with caller image already occupying the single `image` slot skips chunk keyframes honestly
        caller_png = self.input_dir / "caller.png"
        Image.new("RGB", (8, 8), (10, 200, 30)).save(caller_png, format="PNG")
        for existing in kf_cache_dir.iterdir():
            existing.unlink()
        route_lkf_busy = {}
        prompt_lkf_busy, nid_lkf_busy, _ = story_backend.build_comfy_prompt(
            legacy_kf,
            "3",
            "sys",
            "usr",
            images=[{"file": {"filename": "caller.png", "subfolder": "", "type": "input"}}],
            chunk_media=chunk_media,
            chunk_media_mode="auto",
            media_route_out=route_lkf_busy,
        )
        self.assertEqual(route_lkf_busy["mode"], "none")
        self.assertIn("0 chunk keyframes", route_lkf_busy["reason"])
        self.assertEqual(len(list(kf_cache_dir.glob("*.png"))), 0)
        busy_src = json.loads(prompt_lkf_busy[prompt_lkf_busy[nid_lkf_busy]["inputs"]["image"][0]]["inputs"]["source"])
        self.assertEqual(busy_src["file"]["filename"], "caller.png")

        # 5. Non-TextGenerate API node (OpenAIChatNode) never wires media or misreports route
        api_snap = {
            "10": {"class_type": "OpenAIChatNode", "inputs": {"prompt": "", "model": "gpt-4o"}},
            "3": {"class_type": "H3C_Timeline", "inputs": {"name": "demo", "timeline": "{}", "text_generator": ["10", 0]}},
        }
        for req_mode in ("auto", "video_audio"):
            route_api = {}
            prompt_api, nid_api, _ = story_backend.build_comfy_prompt(
                api_snap, "3", "sys", "usr", chunk_media=chunk_media, chunk_media_mode=req_mode, media_route_out=route_api
            )
            self.assertEqual(route_api["mode"], "none", req_mode)
            self.assertNotIn("sending keyframes", route_api["reason"])
            self.assertFalse(any(n.get("class_type") == "H3C_ChunkMediaSource" for n in prompt_api.values()))
            self.assertFalse(any(n.get("class_type") == "H3C_StillImageSource" for n in prompt_api.values()))
            self.assertNotIn("videos.video1", prompt_api[nid_api]["inputs"])
            self.assertNotIn("audios.audio1", prompt_api[nid_api]["inputs"])

    def test_generate_text_threads_chunk_media_for_comfy_and_http_and_persists_setting(self):
        video_path = self.seq_dir / "seg_0001.mp4"
        colors = _write_color_ramp_video(video_path, frame_count=20, fps=24)
        chunk_media = {
            "sequence": self.seq_name,
            "video_file": "seg_0001.mp4",
            "start_frame": 2,
            "end_frame": 16,
            "audio_file": "",
            "fps": 24,
        }

        # 1. ComfyUI backend via generate_text & story_writer._call_backend
        comfy = _FakeComfy(reply_text='{"prompt": "revised"}')
        snap = _snapshot_for_clip("qwen3.5_9b_int8_convrot.safetensors")
        route_comfy = {}
        job = SimpleNamespace(notes=[])
        reply = asyncio.run(
            story_writer._call_backend(
                "sys",
                "usr",
                ctx={"snapshot": snap, "timeline_id": "3", "comfy": comfy, "job": job},
                chunk_media=chunk_media,
                chunk_media_mode="auto",
                media_route_out=route_comfy,
            )
        )
        self.assertEqual(reply, '{"prompt": "revised"}')
        self.assertEqual(route_comfy["mode"], "video")
        self.assertEqual(job.media_route["mode"], "video")
        queued_prompt = comfy.queued[0]["prompt"]
        self.assertIn("videos.video1", queued_prompt["2"]["inputs"])

        # 2. HTTP vision backend samples keyframes as PNG data URLs & surfaces media_route
        seen_messages = []

        async def fake_complete(base_url, model, messages, **kwargs):
            seen_messages.append(messages)
            return "http chunk edit reply"

        http_settings = {
            "base_url": "https://api.example.com/v1",
            "model": "gpt-4o",
            "pictures": True,
            "thinking": "off",
            "preferred_backend": "http",
        }
        route_http = {}
        with mock.patch.object(llm, "complete", side_effect=fake_complete):
            http_reply = asyncio.run(
                story_backend.generate_text(
                    "sys",
                    "usr",
                    settings=http_settings,
                    chunk_media=chunk_media,
                    chunk_media_mode="auto",
                    media_route_out=route_http,
                )
            )
        self.assertEqual(http_reply, "http chunk edit reply")
        self.assertEqual(route_http["mode"], "keyframes")
        self.assertEqual(len(seen_messages), 1)
        user_msg = seen_messages[0][-1]
        pics = user_msg.get("pictures") or []
        self.assertGreaterEqual(len(pics), 2)
        self.assertTrue(all(p["url"].startswith("data:image/png;base64,") for p in pics))
        # Verify first & last decoded PNG data URLs match boundary frames 2 and 15
        for pic, expected_idx in ((pics[0], 2), (pics[-1], 15)):
            raw_b64 = pic["url"].split(",", 1)[1]
            with Image.open(io.BytesIO(base64.b64decode(raw_b64))) as im:
                rgb = np.asarray(im.convert("RGB"), dtype=np.float32).mean(axis=(0, 1))
            self.assertLess(np.abs(rgb - np.array(colors[expected_idx])).max(), 12.0)

        # HTTP backend with pictures=False must NOT leak caller `images` when `chunk_media` forces vision for keyframes
        seen_no_pic = []

        async def fake_complete_no_pic(base_url, model, messages, **kwargs):
            seen_no_pic.append(messages)
            return "ok"

        with mock.patch.object(llm, "complete", side_effect=fake_complete_no_pic):
            asyncio.run(
                story_backend.generate_text(
                    "sys",
                    "usr",
                    images=[{"label": "DisabledCallerImage", "url": "data:image/jpeg;base64,CALLER"}],
                    settings={**http_settings, "pictures": False},
                    chunk_media=chunk_media,
                    chunk_media_mode="auto",
                )
            )
        sent_pics = seen_no_pic[0][-1].get("pictures") or []
        self.assertGreaterEqual(len(sent_pics), 2)
        self.assertFalse(any(p.get("label") == "DisabledCallerImage" for p in sent_pics))
        self.assertTrue(all(p["url"].startswith("data:image/png;base64,") for p in sent_pics))

        # 3. chunk_media_mode persistence in story_settings & /h3c/story/settings route
        self.assertEqual(story_backend.load_ai_settings()["chunk_media_mode"], "auto")
        saved = story_backend.save_ai_settings({"chunk_media_mode": "video_audio"})
        self.assertEqual(saved["chunk_media_mode"], "video_audio")
        self.assertEqual(story_backend.load_ai_settings()["chunk_media_mode"], "video_audio")

        post_resp = asyncio.run(
            routes.story_settings_save(
                _FakeRequest({
                    "chunk_media_mode": "keyframes",
                    "snapshot": snap,
                    "timeline_id": "3",
                })
            )
        )
        post_data = json.loads(post_resp.text)
        self.assertTrue(post_data["ok"])
        self.assertEqual(post_data["settings"]["chunk_media_mode"], "keyframes")
        self.assertEqual(post_data["chunk_media_route"]["mode"], "keyframes")

        # Saved chunk_media_mode ("keyframes") is honored when chunk_media_mode is omitted,
        # and explicit chunk_media_mode="auto" overrides the saved setting back to "video" for Qwen 3.5.
        comfy_saved = _FakeComfy(reply_text="ok")
        route_saved = {}
        asyncio.run(
            story_backend.generate_text(
                "sys", "usr", snapshot=snap, timeline_id="3", comfy=comfy_saved,
                chunk_media=chunk_media, media_route_out=route_saved,
            )
        )
        self.assertEqual(route_saved["mode"], "keyframes")
        self.assertFalse(any(k.startswith("videos.") for k in comfy_saved.queued[0]["prompt"]["2"]["inputs"]))

        comfy_override = _FakeComfy(reply_text="ok")
        route_override = {}
        asyncio.run(
            story_backend.generate_text(
                "sys", "usr", snapshot=snap, timeline_id="3", comfy=comfy_override,
                chunk_media=chunk_media, chunk_media_mode="auto", media_route_out=route_override,
            )
        )
        self.assertEqual(route_override["mode"], "video")
        self.assertIn("videos.video1", comfy_override.queued[0]["prompt"]["2"]["inputs"])

        with self.assertRaises(ValueError):
            story_backend.save_ai_settings({"chunk_media_mode": "invalid"})

    def test_chunk_media_source_rejects_path_traversal_and_slices_exact_frames(self):
        from h3_continuity import chunk_media_nodes, extension

        # Registered in extension
        ext = asyncio.run(extension.comfy_entrypoint())
        node_list = asyncio.run(ext.get_node_list())
        self.assertIn(chunk_media_nodes.H3C_ChunkMediaSource, node_list)

        # Create video + aligned safetensors waveform (context_frames=0 and context_frames=4)
        video_path = self.seq_dir / "seg_0001.mp4"
        sr = 32000
        total_frames = 24
        colors = _write_color_ramp_video(video_path, frame_count=total_frames, fps=24)

        total_samples = timing.sample_at_frame(total_frames, sr)
        t = torch.arange(total_samples, dtype=torch.float32) / float(total_samples)
        wave = torch.stack([t, -t], dim=0)  # [2, L]
        save_file(
            {"video": torch.zeros(1, 1, 1, 1, 1), "audio": torch.zeros(1, 1, 1, 1), "waveform": wave},
            str(self.seq_dir / "seg_0001.safetensors"),
            metadata={"h3c": json.dumps({"stem": "seg_0001", "context_frames": 0, "audio_sample_rate": sr})},
        )

        # Path traversal & bad sequence rejections
        for bad_seq in ("../escape", ".hidden", "", "bad/seq"):
            with self.assertRaises(ValueError, msg=bad_seq):
                chunk_media_nodes.H3C_ChunkMediaSource.execute(bad_seq, "seg_0001.mp4", 0, 4)

        for bad_path in (
            "../escape.mp4",
            "sub/../../escape.mp4",
            "/etc/passwd",
            "C:\\Windows\\win.ini",
            "",
            ".. /escape.mp4",
            ". /a.mp4",
            ".../a.mp4",
            "seg_0001.mp4.",
            "seg_0001.mp4 ",
        ):
            with self.assertRaises(ValueError, msg=bad_path):
                chunk_media_nodes.H3C_ChunkMediaSource.execute(self.seq_name, bad_path, 0, 4)

        for bad_audio in (
            "../escape.safetensors",
            "takes/../../escape.safetensors",
            "/abs.safetensors",
            "C:\\a.safetensors",
            ".. /a.safetensors",
            "seg_0001.safetensors.",
        ):
            with self.assertRaises(ValueError, msg=bad_audio):
                chunk_media_nodes.H3C_ChunkMediaSource.execute(
                    self.seq_name, "seg_0001.mp4", 0, 4, audio_file=bad_audio
                )

        with self.assertRaises(ValueError):
            chunk_media_nodes.H3C_ChunkMediaSource.execute(self.seq_name, "seg_0001.mp4", 5, 5)
        with self.assertRaises(ValueError):
            chunk_media_nodes.H3C_ChunkMediaSource.execute(self.seq_name, "seg_0001.mp4", -1, 4)

        # Exact frame + audio slice [6, 14)
        out = chunk_media_nodes.H3C_ChunkMediaSource.execute(
            self.seq_name, "seg_0001.mp4", 6, 14, audio_file="seg_0001.safetensors", fps=24
        )
        images_t, audio_d = out.args
        self.assertEqual(tuple(images_t.shape), (8, 16, 16, 3))
        self.assertEqual(images_t.dtype, torch.float32)
        self.assertGreaterEqual(float(images_t.min()), 0.0)
        self.assertLessEqual(float(images_t.max()), 1.0)
        for offset, frame_idx in enumerate(range(6, 14)):
            mean_rgb = images_t[offset].mean(dim=(0, 1)).numpy() * 255.0
            self.assertLess(np.abs(mean_rgb - np.array(colors[frame_idx])).max(), 12.0)

        s0 = timing.sample_at_frame(6, sr)
        s1 = timing.sample_at_frame(14, sr)
        self.assertEqual(audio_d["sample_rate"], sr)
        self.assertEqual(tuple(audio_d["waveform"].shape), (1, 2, s1 - s0))
        self.assertTrue(torch.allclose(audio_d["waveform"][0], wave[:, s0:s1], atol=1e-6))

        # Audio clamp (max_audio_seconds)
        out_clamped = chunk_media_nodes.H3C_ChunkMediaSource.execute(
            self.seq_name, "seg_0001.mp4", 0, 24, audio_file="seg_0001.safetensors", fps=24, max_audio_seconds=0.25
        )
        self.assertEqual(tuple(out_clamped.args[0].shape), (24, 16, 16, 3))
        self.assertEqual(tuple(out_clamped.args[1]["waveform"].shape), (1, 2, int(round(0.25 * sr))))

        # Continuing segment with context_frames=4 aligns audio offset cleanly
        cont_samples = timing.sample_at_frame(4 + total_frames, sr)
        cont_wave = torch.arange(cont_samples, dtype=torch.float32).unsqueeze(0).repeat(2, 1) / float(cont_samples)
        save_file(
            {"video": torch.zeros(1, 1, 1, 1, 1), "audio": torch.zeros(1, 1, 1, 1), "waveform": cont_wave},
            str(self.seq_dir / "seg_0002.safetensors"),
            metadata={"h3c": json.dumps({"stem": "seg_0002", "context_frames": 4, "audio_sample_rate": sr})},
        )
        out_cont = chunk_media_nodes.H3C_ChunkMediaSource.execute(
            self.seq_name, "seg_0001.mp4", 6, 14, audio_file="seg_0002.safetensors", fps=24
        )
        c0 = timing.sample_at_frame(4 + 6, sr)
        c1 = timing.sample_at_frame(4 + 14, sr)
        self.assertTrue(torch.allclose(out_cont.args[1]["waveform"][0], cont_wave[:, c0:c1], atol=1e-6))

        # Silent stereo fallback when audio_file=""
        out_silent = chunk_media_nodes.H3C_ChunkMediaSource.execute(
            self.seq_name, "seg_0001.mp4", 6, 14, audio_file="", fps=24
        )
        silent_audio = out_silent.args[1]
        self.assertEqual(silent_audio["sample_rate"], 32000)
        self.assertEqual(tuple(silent_audio["waveform"].shape), (1, 2, s1 - s0))
        self.assertEqual(float(silent_audio["waveform"].abs().max()), 0.0)

        # MP4 audio_file decoded via PyAV (zero FFmpeg subprocesses)
        mp4_with_audio = self.seq_dir / "seg_audio.mp4"
        tone_t = torch.arange(total_samples, dtype=torch.float32) / float(sr)
        tone = torch.sin(2.0 * np.pi * 440.0 * tone_t).unsqueeze(0).repeat(2, 1) * 0.5
        _write_color_ramp_video(mp4_with_audio, frame_count=total_frames, fps=24, audio=(tone, sr))
        out_mp4 = chunk_media_nodes.H3C_ChunkMediaSource.execute(
            self.seq_name, "seg_audio.mp4", 6, 14, audio_file="seg_audio.mp4", fps=24
        )
        mp4_audio = out_mp4.args[1]
        self.assertEqual(mp4_audio["sample_rate"], sr)
        self.assertEqual(tuple(mp4_audio["waveform"].shape), (1, 2, s1 - s0))
        self.assertGreater(float(mp4_audio["waveform"].abs().max()), 0.1)

        # Interpolated 48fps video normalizes back to 24fps frame count (end_frame - start_frame)
        vid_48 = self.seq_dir / "seg_48fps.mp4"
        colors_48 = _write_color_ramp_video(vid_48, frame_count=48, fps=48)
        out_48 = chunk_media_nodes.H3C_ChunkMediaSource.execute(
            self.seq_name, "seg_48fps.mp4", 3, 9, audio_file="", fps=48
        )
        self.assertEqual(tuple(out_48.args[0].shape), (6, 16, 16, 3))
        first_48_rgb = out_48.args[0][0].mean(dim=(0, 1)).numpy() * 255.0
        self.assertLess(np.abs(first_48_rgb - np.array(colors_48[6])).max(), 12.0)

        # fingerprint_inputs tracks video + audio file stamps and busts cache when files change on disk
        fp_before = chunk_media_nodes.H3C_ChunkMediaSource.fingerprint_inputs(
            self.seq_name, "seg_0001.mp4", 6, 14, audio_file="seg_0001.safetensors", fps=24
        )
        fp_same = chunk_media_nodes.H3C_ChunkMediaSource.fingerprint_inputs(
            self.seq_name, "seg_0001.mp4", 6, 14, audio_file="seg_0001.safetensors", fps=24
        )
        self.assertEqual(fp_before, fp_same)

        # Re-render video in place with different length/mtime -> fingerprint changes
        _write_color_ramp_video(video_path, frame_count=30, fps=24)
        st = os.stat(video_path)
        os.utime(video_path, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000))
        fp_after_vid = chunk_media_nodes.H3C_ChunkMediaSource.fingerprint_inputs(
            self.seq_name, "seg_0001.mp4", 6, 14, audio_file="seg_0001.safetensors", fps=24
        )
        self.assertNotEqual(fp_before, fp_after_vid)

        # Update audio safetensors in place -> fingerprint changes again
        audio_st_path = self.seq_dir / "seg_0001.safetensors"
        ast = os.stat(audio_st_path)
        os.utime(audio_st_path, ns=(ast.st_atime_ns, ast.st_mtime_ns + 2_000_000))
        fp_after_aud = chunk_media_nodes.H3C_ChunkMediaSource.fingerprint_inputs(
            self.seq_name, "seg_0001.mp4", 6, 14, audio_file="seg_0001.safetensors", fps=24
        )
        self.assertNotEqual(fp_after_vid, fp_after_aud)

        # Missing or invalid file returns NaN so ComfyUI never reuses stale cache
        fp_missing = chunk_media_nodes.H3C_ChunkMediaSource.fingerprint_inputs(
            self.seq_name, "missing.mp4", 0, 4
        )
        self.assertTrue(math.isnan(fp_missing))

    def test_chunk_media_source_container_audio_decode_errors_and_fallbacks(self):
        import av
        from h3_continuity import chunk_media_nodes

        sr = chunk_media_nodes.DEFAULT_AUDIO_SAMPLE_RATE
        video_path = self.seq_dir / "seg_video_only.mp4"
        _write_color_ramp_video(video_path, frame_count=24, fps=24)

        s0 = timing.sample_at_frame(4, sr)
        s1 = timing.sample_at_frame(12, sr)
        expected_len = s1 - s0

        # Omitted audio_file preserves zeroed stereo waveform fallback
        out_omitted = chunk_media_nodes.H3C_ChunkMediaSource.execute(
            self.seq_name, "seg_video_only.mp4", 4, 12, audio_file="", fps=24
        )
        omitted_audio = out_omitted.args[1]
        self.assertEqual(omitted_audio["sample_rate"], sr)
        self.assertEqual(tuple(omitted_audio["waveform"].shape), (1, 2, expected_len))
        self.assertEqual(float(omitted_audio["waveform"].abs().max()), 0.0)

        # Readable video-only container preserves zeroed stereo waveform fallback
        self.assertEqual(
            chunk_media_nodes._decode_container_audio(str(video_path)),
            (None, sr),
        )
        out_video_only = chunk_media_nodes.H3C_ChunkMediaSource.execute(
            self.seq_name, "seg_video_only.mp4", 4, 12, audio_file="seg_video_only.mp4", fps=24
        )
        video_only_audio = out_video_only.args[1]
        self.assertEqual(video_only_audio["sample_rate"], sr)
        self.assertEqual(tuple(video_only_audio["waveform"].shape), (1, 2, expected_len))
        self.assertEqual(float(video_only_audio["waveform"].abs().max()), 0.0)

        # Corrupt container audio file raises a clear ValueError instead of silent fallback
        corrupt_path = self.seq_dir / "corrupt_audio.mp4"
        corrupt_path.write_bytes(b"not a valid media container payload")
        with self.assertRaises(ValueError) as corrupt_ctx:
            chunk_media_nodes.H3C_ChunkMediaSource.execute(
                self.seq_name, "seg_video_only.mp4", 4, 12, audio_file="corrupt_audio.mp4", fps=24
            )
        self.assertIn("H3 Chunk Media Source: failed to decode audio from corrupt_audio.mp4:", str(corrupt_ctx.exception))
        self.assertIsInstance(corrupt_ctx.exception.__cause__, (OSError, ValueError, av.error.FFmpegError))

        # Unreadable / decode-time OSError and ValueError also raise actionable ValueError
        unreadable_path = self.seq_dir / "unreadable_audio.mp4"
        unreadable_path.write_bytes(b"placeholder")
        real_av_open = av.open
        for err_cls, err_msg in ((OSError, "permission denied"), (ValueError, "invalid audio frame")):
            def _open_audio_fails(path, *args, _err_cls=err_cls, _err_msg=err_msg, **kwargs):
                if os.path.realpath(str(path)) == os.path.realpath(str(unreadable_path)):
                    raise _err_cls(_err_msg)
                return real_av_open(path, *args, **kwargs)

            with mock.patch.object(av, "open", side_effect=_open_audio_fails):
                with self.assertRaises(ValueError) as err_ctx:
                    chunk_media_nodes.H3C_ChunkMediaSource.execute(
                        self.seq_name, "seg_video_only.mp4", 4, 12, audio_file="unreadable_audio.mp4", fps=24
                    )
            self.assertIn(
                "H3 Chunk Media Source: failed to decode audio from unreadable_audio.mp4:",
                str(err_ctx.exception),
            )
            self.assertIn(err_msg, str(err_ctx.exception))
            self.assertIsInstance(err_ctx.exception.__cause__, err_cls)

    def test_standalone_example_workflow_has_generate_text_and_zero_h3c_story(self):
        wf_path = Path("examples/h3c_timeline_generate_text_editing.json")
        wf = json.loads(wf_path.read_text(encoding="utf-8"))
        nodes_by_id = {n["id"]: n for n in wf["nodes"]}
        types = [n["type"] for n in wf["nodes"]]
        self.assertIn("TextGenerateV2", types)
        self.assertIn("H3C_Timeline", types)
        self.assertIn("H3C_ContinuityProtection", types)
        self.assertNotIn("H3C_Story", types)

        # Verify Note explains MiniMax H3's layer-50 CLIP limitation
        notes = [n for n in wf["nodes"] if n["type"] == "Note"]
        self.assertGreaterEqual(len(notes), 1)
        note_text = "\n".join(str(v) for n in notes for v in (n.get("widgets_values") or []))
        self.assertIn("layer 50", note_text.lower())
        self.assertIn("lm_head", note_text.lower())

        # Verify CLIPLoader (generative) -> TextGenerateV2 -> H3C_Timeline.text_generator link chain
        tg_node = next(n for n in wf["nodes"] if n["type"] == "TextGenerateV2")
        tl_node = next(n for n in wf["nodes"] if n["type"] == "H3C_Timeline")
        links_by_id = {lnk[0]: lnk for lnk in wf["links"]}

        tg_clip_inp = next(inp for inp in tg_node["inputs"] if inp["name"] == "clip")
        clip_link = links_by_id[tg_clip_inp["link"]]
        self.assertEqual(nodes_by_id[clip_link[1]]["type"], "CLIPLoader")
        self.assertEqual(clip_link[3], tg_node["id"])
        self.assertEqual(len(tg_node["widgets_values"]), len(tg_node["widgets_values_named"]))
        self.assertIn("sampling_mode.seed", tg_node["widgets_values_named"])
        self.assertTrue(tg_node["widgets_values_named"]["use_default_template"])

        tl_tg_inp = next(inp for inp in tl_node["inputs"] if inp["name"] == "text_generator")
        tg_link = links_by_id[tl_tg_inp["link"]]
        self.assertEqual(tg_link[1], tg_node["id"])
        self.assertEqual(tg_link[2], 0)
        self.assertEqual(tg_link[3], tl_node["id"])

        # Verify every link's endpoints match node inputs/outputs cleanly
        for link_id, from_id, from_slot, to_id, to_slot, _ltype in wf["links"]:
            self.assertIn(from_id, nodes_by_id, f"Missing from_node for link {link_id}")
            self.assertIn(to_id, nodes_by_id, f"Missing to_node for link {link_id}")
            self.assertIn(link_id, nodes_by_id[from_id]["outputs"][from_slot]["links"])
            self.assertEqual(nodes_by_id[to_id]["inputs"][to_slot]["link"], link_id)

        # Confirm H3C_Timeline.text_generator remains force_input=True, rawLink=True, lazy=True
        schema = timeline_node.H3C_Timeline.define_schema()
        tg_schema = {inp.id: inp for inp in schema.inputs}["text_generator"]
        self.assertTrue(tg_schema.force_input)
        self.assertTrue(tg_schema.rawLink)
        self.assertTrue(tg_schema.lazy)

    def test_chunk_media_source_annotations_json_burns_boxes_and_busts_fingerprint(self):
        from h3_continuity import chunk_media_nodes

        # Trailing optional annotations_json input on H3C_ChunkMediaSource schema
        schema = chunk_media_nodes.H3C_ChunkMediaSource.define_schema()
        self.assertEqual(schema.inputs[-1].id, "annotations_json")
        self.assertTrue(getattr(schema.inputs[-1], "optional", False))

        video_path = self.seq_dir / "seg_boxes.mp4"
        _write_color_ramp_video(video_path, frame_count=24, fps=24, size=64)

        boxes_a = [
            {
                "id": 1,
                "intent": "change",
                "note": "remove duplicate",
                "keyframes": [
                    {"frame": 4, "bbox": [0.15, 0.15, 0.45, 0.45], "visible": True},
                    {"frame": 8, "bbox": None, "visible": False},
                    {"frame": 11, "bbox": [0.25, 0.20, 0.40, 0.40], "visible": True},
                ],
            }
        ]
        boxes_b = [
            {
                "id": 1,
                "intent": "change",
                "note": "shifted box",
                "keyframes": [
                    {"frame": 4, "bbox": [0.30, 0.30, 0.40, 0.40], "visible": True},
                ],
            }
        ]
        ann_a = json.dumps(boxes_a)
        ann_b = json.dumps(boxes_b)

        # validate_inputs rejects malformed JSON and out-of-range frames, accepts empty / valid JSON
        self.assertIs(
            chunk_media_nodes.H3C_ChunkMediaSource.validate_inputs(
                sequence=self.seq_name, video_file="seg_boxes.mp4", start_frame=4, end_frame=12, annotations_json=""
            ),
            True,
        )
        self.assertIs(
            chunk_media_nodes.H3C_ChunkMediaSource.validate_inputs(
                sequence=self.seq_name, video_file="seg_boxes.mp4", start_frame=4, end_frame=12, annotations_json=ann_a
            ),
            True,
        )
        bad_json = chunk_media_nodes.H3C_ChunkMediaSource.validate_inputs(
            sequence=self.seq_name, video_file="seg_boxes.mp4", start_frame=4, end_frame=12, annotations_json="{not json"
        )
        self.assertIsInstance(bad_json, str)
        out_of_range = json.dumps([
            {"id": 1, "intent": "change", "keyframes": [{"frame": 20, "bbox": [0.1, 0.1, 0.2, 0.2], "visible": True}]}
        ])
        bad_range = chunk_media_nodes.H3C_ChunkMediaSource.validate_inputs(
            sequence=self.seq_name, video_file="seg_boxes.mp4", start_frame=4, end_frame=12, annotations_json=out_of_range
        )
        self.assertIsInstance(bad_range, str)

        # fingerprint_inputs changes when annotations_json changes and returns NaN on malformed JSON
        fp_clean = chunk_media_nodes.H3C_ChunkMediaSource.fingerprint_inputs(
            self.seq_name, "seg_boxes.mp4", 4, 12, annotations_json=""
        )
        fp_omitted = chunk_media_nodes.H3C_ChunkMediaSource.fingerprint_inputs(
            self.seq_name, "seg_boxes.mp4", 4, 12
        )
        fp_a = chunk_media_nodes.H3C_ChunkMediaSource.fingerprint_inputs(
            self.seq_name, "seg_boxes.mp4", 4, 12, annotations_json=ann_a
        )
        fp_b = chunk_media_nodes.H3C_ChunkMediaSource.fingerprint_inputs(
            self.seq_name, "seg_boxes.mp4", 4, 12, annotations_json=ann_b
        )
        fp_malformed = chunk_media_nodes.H3C_ChunkMediaSource.fingerprint_inputs(
            self.seq_name, "seg_boxes.mp4", 4, 12, annotations_json="{bad"
        )
        self.assertEqual(fp_clean, fp_omitted)
        self.assertNotEqual(fp_clean, fp_a)
        self.assertNotEqual(fp_a, fp_b)
        self.assertTrue(math.isnan(fp_malformed))

        # execute burns red #FF3B30 on visible frames (f4..f7, f11) and leaves occluded frames (f8..f10) identical
        plain_imgs = chunk_media_nodes.H3C_ChunkMediaSource.execute(
            self.seq_name, "seg_boxes.mp4", 4, 12, fps=24
        ).args[0]
        ann_imgs = chunk_media_nodes.H3C_ChunkMediaSource.execute(
            self.seq_name, "seg_boxes.mp4", 4, 12, fps=24, annotations_json=ann_a
        ).args[0]
        self.assertEqual(plain_imgs.shape, ann_imgs.shape)

        for offset, timeline_frame in enumerate(range(4, 12)):
            frame_u8 = np.round(ann_imgs[offset].numpy() * 255.0).astype(np.uint8)
            if timeline_frame in (8, 9, 10):
                self.assertTrue(
                    torch.equal(plain_imgs[offset], ann_imgs[offset]),
                    f"Occluded frame f{timeline_frame} must stay identical to unannotated execution",
                )
            else:
                self.assertFalse(torch.equal(plain_imgs[offset], ann_imgs[offset]))
                self.assertTrue(
                    _has_box_red_pixels(frame_u8, tolerance=2),
                    f"Visible frame f{timeline_frame} must contain #FF3B30 box pixels",
                )

    def test_sample_chunk_keyframes_uses_authored_frames_and_isolates_cache(self):
        video_path = self.seq_dir / "seg_kf.mp4"
        _write_color_ramp_video(video_path, frame_count=24, fps=24, size=64)

        two_kf_boxes = [
            {
                "id": 1,
                "intent": "change",
                "note": "fix foreground",
                "keyframes": [
                    {"frame": 5, "bbox": [0.15, 0.15, 0.45, 0.45], "visible": True},
                    {"frame": 18, "bbox": [0.25, 0.20, 0.40, 0.40], "visible": True},
                ],
            }
        ]
        base_media = {
            "sequence": self.seq_name,
            "video_file": "seg_kf.mp4",
            "start_frame": 0,
            "end_frame": 24,
            "fps": 24,
        }
        annotated_media = {**base_media, "visual_boxes": two_kf_boxes}

        # With >= 2 authored visible frames (f5, f18), extracts exactly [5, 18]
        ann_disk = story_backend.sample_chunk_keyframes(annotated_media, as_data_urls=False)
        self.assertEqual([item["frame"] for item in ann_disk], [5, 18])

        # Verify boxes are burned onto disk PNGs and cache filenames differ from unannotated calls
        for item in ann_disk:
            with Image.open(item["path"]) as im:
                arr = np.asarray(im.convert("RGB"), dtype=np.uint8)
            self.assertTrue(_has_box_red_pixels(arr, tolerance=2), f"Missing red box on f{item['frame']}")

        plain_disk = story_backend.sample_chunk_keyframes(base_media, as_data_urls=False)
        ann_names = {item["file"]["filename"] for item in ann_disk}
        plain_names = {item["file"]["filename"] for item in plain_disk}
        self.assertTrue(ann_names.isdisjoint(plain_names))

        # Even on identical single-frame range [5, 6), cache filenames stay isolated between annotated and clean
        single_clean = story_backend.sample_chunk_keyframes(
            {**base_media, "start_frame": 5, "end_frame": 6}, as_data_urls=False
        )
        single_ann = story_backend.sample_chunk_keyframes(
            {
                **base_media,
                "start_frame": 5,
                "end_frame": 6,
                "visual_boxes": [
                    {"id": 1, "intent": "change", "keyframes": [{"frame": 5, "bbox": [0.1, 0.1, 0.5, 0.5], "visible": True}]}
                ],
            },
            as_data_urls=False,
        )
        self.assertNotEqual(single_clean[0]["file"]["filename"], single_ann[0]["file"]["filename"])

        # Data URL mode also samples [5, 18] and burns boxes before thumbnailing
        ann_urls = story_backend.sample_chunk_keyframes(annotated_media, as_data_urls=True)
        self.assertEqual([item["frame"] for item in ann_urls], [5, 18])
        for item in ann_urls:
            raw_b64 = item["url"].split(",", 1)[1]
            with Image.open(io.BytesIO(base64.b64decode(raw_b64))) as im:
                arr = np.asarray(im.convert("RGB"), dtype=np.uint8)
            self.assertTrue(_has_box_red_pixels(arr, tolerance=2))

        # When < 2 authored frames (e.g., single keyframe at f10), boundaries start_frame & end_frame-1 are included
        one_kf_media = {
            **base_media,
            "visual_boxes": [
                {"id": 1, "intent": "change", "keyframes": [{"frame": 10, "bbox": [0.2, 0.2, 0.4, 0.4], "visible": True}]}
            ],
        }
        one_kf_items = story_backend.sample_chunk_keyframes(one_kf_media, as_data_urls=False)
        self.assertEqual([item["frame"] for item in one_kf_items], [0, 10, 23])

    def test_single_image_textgen_prioritizes_annotated_keyframe_over_caller_images(self):
        video_path = self.seq_dir / "seg_single.mp4"
        _write_color_ramp_video(video_path, frame_count=24, fps=24, size=64)

        caller_png = self.input_dir / "cast_ref.png"
        Image.new("RGB", (32, 32), (10, 200, 30)).save(caller_png, format="PNG")

        legacy_kf_snap = _snapshot_for_clip("qwen3vl_8b_bf16.safetensors", class_type="TextGenerate")
        chunk_media = {
            "sequence": self.seq_name,
            "video_file": "seg_single.mp4",
            "start_frame": 0,
            "end_frame": 24,
            "fps": 24,
            "visual_boxes": [
                {
                    "id": 1,
                    "intent": "change",
                    "note": "remove clone",
                    "keyframes": [{"frame": 9, "bbox": [0.15, 0.15, 0.5, 0.5], "visible": True}],
                }
            ],
        }
        route = {}
        built, nid, _ = story_backend.build_comfy_prompt(
            legacy_kf_snap,
            "3",
            "sys",
            "revise",
            images=[{"file": {"filename": "cast_ref.png", "subfolder": "", "type": "input"}}],
            chunk_media=chunk_media,
            chunk_media_mode="auto",
            media_route_out=route,
        )
        self.assertEqual(route["mode"], "keyframes")
        self.assertIn("1 keyframe", route["reason"])
        img_link = built[nid]["inputs"]["image"]
        src_node = built[img_link[0]]
        self.assertEqual(src_node["class_type"], "H3C_StillImageSource")
        src_payload = json.loads(src_node["inputs"]["source"])
        self.assertEqual(src_payload["file"]["subfolder"], "h3c_chunk_keyframes")
        self.assertIn("_f9_", src_payload["file"]["filename"])
        px = np.round(stills.load_pixel_source(src_payload)[0].numpy() * 255.0).astype(np.uint8)
        self.assertTrue(_has_box_red_pixels(px, tolerance=2))

    def test_textgen_video_route_passes_annotations_json_to_chunk_media_source(self):
        video_path = self.seq_dir / "seg_vid_ann.mp4"
        _write_color_ramp_video(video_path, frame_count=24, fps=24, size=64)
        boxes = [
            {
                "id": 2,
                "intent": "keep",
                "note": "distant silhouette",
                "keyframes": [{"frame": 6, "bbox": [0.4, 0.3, 0.2, 0.3], "visible": True}],
            }
        ]
        chunk_media = {
            "sequence": self.seq_name,
            "video_file": "seg_vid_ann.mp4",
            "start_frame": 4,
            "end_frame": 16,
            "audio_file": "",
            "fps": 24,
            "visual_boxes": boxes,
        }

        for clip_name, expected_mode in (
            ("qwen3.5_9b_int8_convrot.safetensors", "video"),
            ("gemma4_12b_it.safetensors", "video_audio"),
        ):
            snap = _snapshot_for_clip(clip_name)
            route = {}
            built, nid, _ = story_backend.build_comfy_prompt(
                snap,
                "3",
                "sys",
                "edit",
                chunk_media=chunk_media,
                chunk_media_mode="auto",
                media_route_out=route,
            )
            self.assertEqual(route["mode"], expected_mode, clip_name)
            media_id = built[nid]["inputs"]["videos.video1"][0]
            media_inputs = built[media_id]["inputs"]
            self.assertEqual(built[media_id]["class_type"], "H3C_ChunkMediaSource")
            self.assertIn("annotations_json", media_inputs)
            parsed = json.loads(media_inputs["annotations_json"])
            self.assertEqual(len(parsed), 1)
            self.assertEqual(parsed[0]["id"], 2)
            self.assertEqual(parsed[0]["intent"], "keep")

    def test_http_explicit_video_mode_attempts_video_url_and_falls_back_to_keyframes_on_4xx(self):
        import av

        video_path = self.seq_dir / "seg_http_vid.mp4"
        _write_color_ramp_video(video_path, frame_count=24, fps=24, size=64)
        chunk_media = {
            "sequence": self.seq_name,
            "video_file": "seg_http_vid.mp4",
            "start_frame": 0,
            "end_frame": 24,
            "fps": 24,
            "visual_boxes": [
                {
                    "id": 1,
                    "intent": "change",
                    "note": "remove duplicate",
                    "keyframes": [
                        {"frame": 4, "bbox": [0.15, 0.15, 0.45, 0.45], "visible": True},
                        {"frame": 18, "bbox": [0.20, 0.20, 0.45, 0.45], "visible": True},
                    ],
                }
            ],
        }

        # 1. Auto mode on HTTP backend stays keyframes
        self.assertEqual(story_backend.resolve_chunk_media_mode(None, None, "auto")["mode"], "keyframes")

        # 2. _encode_chunk_video_data_url produces silent H.264 MP4 with burned boxes
        video_data_url = story_backend._encode_chunk_video_data_url(chunk_media, fps=8, max_side=768)
        self.assertTrue(video_data_url.startswith("data:video/mp4;base64,"))
        mp4_bytes = base64.b64decode(video_data_url.split(",", 1)[1])
        with av.open(io.BytesIO(mp4_bytes), mode="r", format="mp4") as container:
            self.assertEqual(len(container.streams.video), 1)
            self.assertEqual(len(container.streams.audio), 0)
            decoded_frames = [f.to_ndarray(format="rgb24") for f in container.decode(video=0)]
        self.assertGreaterEqual(len(decoded_frames), 2)
        self.assertTrue(any(_has_box_red_pixels(f, tolerance=35) for f in decoded_frames))

        # 3. llm._openai emits video_url for kind="video" and image_url for images
        openai_msgs = llm._openai(
            [
                {
                    "role": "user",
                    "content": "inspect clip",
                    "pictures": [
                        {"kind": "video", "label": "Clip video", "url": video_data_url},
                        {"label": "Still ref", "url": "data:image/png;base64,AAAA"},
                    ],
                }
            ],
            pictures=True,
        )
        parts = openai_msgs[0]["content"]
        self.assertEqual(parts[2], {"type": "video_url", "video_url": {"url": video_data_url}})
        self.assertEqual(parts[4], {"type": "image_url", "image_url": {"url": "data:image/png;base64,AAAA"}})

        # 4. llm.complete sets refuses_video=True (and refuses_pictures=False) on HTTP 4xx video rejection
        class _FakeResp:
            status = 400
            content_type = "application/json"

            def __init__(self, body_bytes):
                self._body = body_bytes
                self.content = SimpleNamespace(read=self._read)

            async def _read(self, _limit):
                return self._body

            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return False

        class _FakeSession:
            def __init__(self, body_bytes):
                self._body = body_bytes

            def post(self, *args, **kwargs):
                return _FakeResp(self._body)

            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return False

        class _FakeConnectorCtx:
            async def __aenter__(self):
                return object()

            async def __aexit__(self, *args):
                return False

        basalt_err = json.dumps({"error": {"message": "Failed to load avformat-61.dll for video_url input"}}).encode()
        with mock.patch("h3_continuity.llm.story_keys.outbound_connector", return_value=_FakeConnectorCtx()), \
             mock.patch("h3_continuity.llm.aiohttp.ClientSession", return_value=_FakeSession(basalt_err)):
            with self.assertRaises(llm.ChatError) as err_ctx:
                asyncio.run(
                    llm.complete(
                        "https://api.example.com/v1",
                        "qwen3.8",
                        [{"role": "user", "content": "hi", "pictures": [{"kind": "video", "label": "Clip", "url": video_data_url}]}],
                        pictures=True,
                        reply_format={"type": "json_object"},
                    )
                )
        self.assertEqual(err_ctx.exception.refuses_video, True)
        self.assertFalse(err_ctx.exception.refuses_pictures)
        self.assertFalse(err_ctx.exception.refuses_format)

        # 4b. Verbose HTTP 400 where avformat/video_url appears past 200-char sanitization limit
        verbose_err = json.dumps({
            "error": {
                "message": ("Request validation failed: " + ("x" * 260) + " Failed to load avformat-61.dll for video_url input")
            }
        }).encode()
        with mock.patch("h3_continuity.llm.story_keys.outbound_connector", return_value=_FakeConnectorCtx()), \
             mock.patch("h3_continuity.llm.aiohttp.ClientSession", return_value=_FakeSession(verbose_err)):
            with self.assertRaises(llm.ChatError) as verbose_ctx:
                asyncio.run(
                    llm.complete(
                        "https://api.example.com/v1",
                        "qwen3.8",
                        [{"role": "user", "content": "hi", "pictures": [{"kind": "video", "label": "Clip", "url": video_data_url}]}],
                        pictures=True,
                        reply_format={"type": "json_object"},
                    )
                )
        self.assertTrue(verbose_ctx.exception.refuses_video)
        self.assertFalse(verbose_ctx.exception.refuses_pictures)
        self.assertFalse(verbose_ctx.exception.refuses_format)
        self.assertLessEqual(len(verbose_ctx.exception.reason), llm.MAX_PROVIDER_ERROR_CHARS + 3)

        # 5. generate_text on HTTP with chunk_media_mode="video" tries video_url then falls back once to PNG keyframes
        http_settings = {
            "base_url": "https://api.example.com/v1",
            "model": "qwen3.8-flash",
            "pictures": True,
            "thinking": "off",
            "preferred_backend": "http",
        }
        calls = []

        async def fake_generate_via_http(system, user, images, **kwargs):
            calls.append(copy.deepcopy(images))
            if len(calls) == 1:
                raise llm.ChatError(
                    "Basalt answered 400: avformat-61.dll missing",
                    refuses_video=True,
                    reason="avformat-61.dll missing",
                )
            return "fallback reply ok"

        route_out = {}
        job = SimpleNamespace(notes=[])
        with mock.patch.object(story_backend, "_generate_via_http", side_effect=fake_generate_via_http):
            reply = asyncio.run(
                story_backend.generate_text(
                    "sys",
                    "fix clip",
                    settings=http_settings,
                    job=job,
                    chunk_media=chunk_media,
                    chunk_media_mode="video",
                    media_route_out=route_out,
                )
            )
        self.assertEqual(reply, "fallback reply ok")
        self.assertEqual(len(calls), 2)
        self.assertEqual(len(calls[0]), 1)
        self.assertEqual(calls[0][0].get("kind"), "video")
        self.assertTrue(calls[0][0]["url"].startswith("data:video/mp4;base64,"))
        self.assertEqual([item["frame"] for item in calls[1]], [4, 18])
        self.assertTrue(all(item["url"].startswith("data:image/png;base64,") for item in calls[1]))
        self.assertEqual(route_out["mode"], "keyframes")
        self.assertIn("fallback to keyframes", route_out["reason"].lower())
        self.assertEqual(job.media_route, route_out)


if __name__ == "__main__":
    unittest.main()
