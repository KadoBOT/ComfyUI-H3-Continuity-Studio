"""Backend unit tests for bridge/layer/take preview metadata and live-rendering target signals."""

import json
import os
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

import av
import numpy as np
import torch

from tests.continuity_support import enable_comfy_cpu

enable_comfy_cpu()

from h3_continuity import (  # noqa: E402
    bridges,
    layers,
    nodes,
    store,
    studio_batches,
    takes,
    timeline_node,
    timing,
)
from tests.python.helpers import box, document, parse  # noqa: E402


KNOWN = {
    "width": 64,
    "height": 32,
    "context_frames": 22,
    "carry_audio": True,
    "ref_image_size": "match",
    "audio_context_frames": 0,
}


def _write_mp4(path, num_frames=50, width=64, height=32, fps=24):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with av.open(path, mode="w") as container:
        stream = container.add_stream("libx264", rate=fps)
        stream.width = width
        stream.height = height
        stream.pix_fmt = "yuv420p"
        for i in range(num_frames):
            rgb = np.full((height, width, 3), (i * 5) % 256, dtype=np.uint8)
            frame = av.VideoFrame.from_ndarray(rgb, format="rgb24")
            for packet in stream.encode(frame):
                container.mux(packet)
        for packet in stream.encode():
            container.mux(packet)


def _touch(path, data=b"png"):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as handle:
        handle.write(data)


def _fake_nested_latent(frames=39, lh=2, lw=4):
    import comfy.nested_tensor
    tokens = timing.tokens_for_frames(frames)
    ticks = timing.ticks_for_frames(frames)
    v = torch.zeros((1, 24, tokens, lh, lw), dtype=torch.float32)
    a = torch.zeros((1, 32, 2, ticks), dtype=torch.float32)
    return {"samples": comfy.nested_tensor.NestedTensor((v, a))}


def _save_stub_segment(folder, entry, frames=50, sr=8000):
    grid_frames = ((max(5, frames) - 5 + 16) // 17) * 17 + 5
    tokens = timing.tokens_for_frames(grid_frames)
    ticks = timing.ticks_for_frames(grid_frames)
    store.save_segment(
        folder,
        entry,
        torch.zeros(1, 24, tokens, 2, 4),
        torch.zeros(1, 32, 2, ticks),
        torch.zeros(2, timing.sample_at_frame(frames, sr)),
    )


class BridgePreviewMetadataTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="h3c-bridge-preview-")
        self.addCleanup(self._tmp.cleanup)
        self.root = self._tmp.name
        self.seq = "seq_preview"
        self.folder = os.path.join(self.root, self.seq)
        os.makedirs(self.folder, exist_ok=True)
        for patcher in (
            mock.patch("h3_continuity.nodes.sequences_root", return_value=self.root),
            mock.patch("h3_continuity.timeline_api.service.authorize_sequence", lambda *a, **kw: None),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def _make_two_clip_manifest(self):
        sr = 8000
        _write_mp4(os.path.join(self.folder, "seg_0001.mp4"), 50)
        _write_mp4(os.path.join(self.folder, "seg_0002.mp4"), 50)
        seg_a = {
            "index": 1,
            "stem": "seg_0001",
            "frames": 50,
            "context_frames": 0,
            "played": 50,
            "audio_sample_rate": sr,
            "created": "2026-12-25T10:00:00",
            "timeline": {"box": "a", "seed": 11},
            "video": {"file": "seg_0001.mp4", "fps": 24, "width": 64, "height": 32, "frames": 50, "color_space": "sRGB"},
        }
        seg_b = {
            "index": 2,
            "stem": "seg_0002",
            "frames": 50,
            "context_frames": 0,
            "played": 50,
            "audio_sample_rate": sr,
            "created": "2026-12-25T10:01:00",
            "timeline": {"box": "b", "seed": 22},
            "video": {"file": "seg_0002.mp4", "fps": 24, "width": 64, "height": 32, "frames": 50, "color_space": "sRGB"},
        }
        _save_stub_segment(self.folder, seg_a, frames=50, sr=sr)
        _save_stub_segment(self.folder, seg_b, frames=50, sr=sr)
        manifest = {"version": 1, "sequence": self.seq, "segments": [seg_a, seg_b], "bridges": [], "layers": [], "takes": []}
        store.write_manifest(self.folder, manifest)
        return manifest, seg_a, seg_b

    def test_bridge_status_emits_thumb_and_first_thumb_when_present_and_omits_when_missing(self):
        manifest, seg_a, seg_b = self._make_two_clip_manifest()

        for mode, extra in (
            ("insert", {"frames": 29}),
            ("flf2va", {"frames": 37}),
            ("edit", {"left": 18, "right": 19, "audio_mode": "keep_original"}),
        ):
            with self.subTest(mode=mode):
                br_spec = {"before": "b", "mode": mode, "seed": 9, "prompt": "Whip pan.", **extra}
                parsed = parse(
                    [box("a", 50, exact=True), box("b", 50, cut=True, exact=True)],
                    requires=["join-bridges-1"],
                    bridges=[br_spec],
                )
                plan = bridges.plan(
                    parsed, br_spec, KNOWN["context_frames"], KNOWN["carry_audio"],
                    KNOWN["width"], KNOWN["height"], seg_a, seg_b,
                    audio_context_frames=KNOWN["audio_context_frames"],
                )
                rec = bridges.record(
                    self.folder, parsed, br_spec, plan, seg_a, seg_b, KNOWN,
                    manifest=manifest, before_index=0, after_index=1,
                )
                stem = bridges.stem("b")
                created = f"2026-12-25T10:05:00_{mode}"
                br_entry = {
                    "box": "b",
                    "stem": stem,
                    "frames": plan.generated,
                    "context_frames": 0 if mode != "insert" else plan.carried,
                    "played": rec["played"],
                    "created": created,
                    "timeline": rec,
                    "video": {"file": f"{stem}.mp4", "fps": 24, "width": 64, "height": 32, "frames": rec["played"]},
                }
                _touch(os.path.join(self.folder, f"{stem}.mp4"), b"mp4")
                manifest["bridges"] = [br_entry]
                store.write_manifest(self.folder, manifest)

                # Without PNG files on disk: thumb and first_thumb must be omitted.
                for suffix in ("_last.png", "_first.png"):
                    p = os.path.join(self.folder, stem + suffix)
                    if os.path.exists(p):
                        os.remove(p)

                status_no_png = timeline_node._status(
                    self.seq, self.folder, parsed, manifest, lambda i, e: True, known=KNOWN, materialize=False,
                )
                self.assertNotIn("rendering", status_no_png)
                br_item = status_no_png["bridges"][0]
                self.assertEqual(br_item["mode"], mode)
                self.assertIn("video", br_item)
                self.assertNotIn("thumb", br_item)
                self.assertNotIn("first_thumb", br_item)

                # With PNG files on disk: both thumb and first_thumb are emitted.
                _touch(os.path.join(self.folder, f"{stem}_last.png"))
                _touch(os.path.join(self.folder, f"{stem}_first.png"))

                status_with_png = timeline_node._status(
                    self.seq, self.folder, parsed, manifest, lambda i, e: True, known=KNOWN, materialize=False,
                )
                br_item = status_with_png["bridges"][0]
                self.assertEqual(
                    br_item["thumb"],
                    {
                        "filename": f"{stem}_last.png",
                        "subfolder": f"h3_sequences/{self.seq}",
                        "type": "output",
                        "v": created,
                    },
                )
                self.assertEqual(
                    br_item["first_thumb"],
                    {
                        "filename": f"{stem}_first.png",
                        "subfolder": f"h3_sequences/{self.seq}",
                        "type": "output",
                        "v": created,
                    },
                )

                # Backwards compatibility: 2-arg _bridge_item(name, state) omits thumbs.
                st = bridges.states(self.folder, parsed, manifest, {0, 1}, KNOWN)[0]
                legacy_item = timeline_node._bridge_item(self.seq, st)
                self.assertNotIn("thumb", legacy_item)
                self.assertNotIn("first_thumb", legacy_item)

    def test_layer_status_emits_thumb_and_first_thumb_when_present_and_omits_when_missing(self):
        manifest, _, _ = self._make_two_clip_manifest()
        layer_id = "v2"
        parsed = parse(
            [
                box(
                    "a", 50, exact=True,
                    layers=[{"id": layer_id, "seed": 7, "prompt": "Wide shot."}],
                    switch={"cuts": [{"at": 20, "to": "v2"}], "fade": 0, "sound": "a"},
                ),
                box("b", 50, cut=True, exact=True),
            ],
            requires=["video-layers-1"],
        )
        stem = layers.stem(layer_id)
        created = "2026-12-25T10:10:00"
        layer_entry = {
            "layer": layer_id,
            "box": "a",
            "stem": stem,
            "frames": 50,
            "context_frames": 0,
            "played": 50,
            "created": created,
            "timeline": {
                "layer": layer_id,
                "box": "a",
                "layout": layers.layer_key(parsed, 0, parsed.layers["a"][0], KNOWN["context_frames"]),
                "settings": {"width": 64, "height": 32, "carry_audio": True, "ref_image_size": "match", "audio_context_frames": 0},
                "seed": 7,
            },
            "video": {"file": f"{stem}.mp4", "fps": 24, "width": 64, "height": 32, "frames": 50},
        }
        _touch(os.path.join(self.folder, f"{stem}.mp4"), b"mp4")
        manifest["layers"] = [layer_entry]
        store.write_manifest(self.folder, manifest)

        status_missing = timeline_node._status(
            self.seq, self.folder, parsed, manifest, lambda i, e: True, known=KNOWN, materialize=False,
        )
        v_item = status_missing["boxes"][0]["videos"][0]
        self.assertEqual(v_item["id"], layer_id)
        self.assertIn("video", v_item)
        self.assertNotIn("thumb", v_item)
        self.assertNotIn("first_thumb", v_item)

        _touch(os.path.join(self.folder, f"{stem}_last.png"))
        _touch(os.path.join(self.folder, f"{stem}_first.png"))
        status_present = timeline_node._status(
            self.seq, self.folder, parsed, manifest, lambda i, e: True, known=KNOWN, materialize=False,
        )
        v_item = status_present["boxes"][0]["videos"][0]
        self.assertEqual(
            v_item["thumb"],
            {
                "filename": f"{stem}_last.png",
                "subfolder": f"h3_sequences/{self.seq}",
                "type": "output",
                "v": created,
            },
        )
        self.assertEqual(
            v_item["first_thumb"],
            {
                "filename": f"{stem}_first.png",
                "subfolder": f"h3_sequences/{self.seq}",
                "type": "output",
                "v": created,
            },
        )

    def test_takes_listing_emits_in_use_video_and_thumbs_for_box_and_bridge_and_archived_takes(self):
        manifest, seg_a, seg_b = self._make_two_clip_manifest()
        br_spec = {"before": "b", "mode": "flf2va", "frames": 37, "seed": 9, "prompt": "Whip pan."}
        doc = document(
            [box("a", 50, exact=True, seed=11), box("b", 50, cut=True, exact=True, seed=22)],
            requires=["join-bridges-1"],
            bridges=[br_spec],
        )
        parsed = parse(
            [box("a", 50, exact=True, seed=11), box("b", 50, cut=True, exact=True, seed=22)],
            requires=["join-bridges-1"],
            bridges=[br_spec],
        )
        plan = bridges.plan(
            parsed, br_spec, KNOWN["context_frames"], KNOWN["carry_audio"],
            KNOWN["width"], KNOWN["height"], seg_a, seg_b,
            audio_context_frames=KNOWN["audio_context_frames"],
        )
        rec = bridges.record(
            self.folder, parsed, br_spec, plan, seg_a, seg_b, KNOWN,
            manifest=manifest, before_index=0, after_index=1,
        )
        br_stem = bridges.stem("b")
        br_created = "2026-12-25T10:15:00"
        br_entry = {
            "box": "b",
            "stem": br_stem,
            "frames": plan.generated,
            "context_frames": 0,
            "played": rec["played"],
            "created": br_created,
            "timeline": rec,
            "video": {"file": f"{br_stem}.mp4", "fps": 24, "width": 64, "height": 32, "frames": rec["played"]},
        }
        _save_stub_segment(self.folder, br_entry, frames=plan.generated)
        _touch(os.path.join(self.folder, f"{br_stem}.mp4"), b"mp4")
        _touch(os.path.join(self.folder, f"{br_stem}_last.png"))
        _touch(os.path.join(self.folder, "seg_0002_last.png"))
        manifest["bridges"] = [br_entry]

        # Archived box take (with _last.png) and archived bridge take (one with _last.png, one without).
        box_take_rel = "takes/seg_0002_20261225_090000"
        box_take_dir = os.path.join(self.folder, box_take_rel)
        os.makedirs(box_take_dir, exist_ok=True)
        old_box = {
            **seg_b,
            "created": "2026-12-25T09:00:00",
            "timeline": {"box": "b", "seed": 21},
        }
        _save_stub_segment(box_take_dir, old_box, frames=50)
        _touch(os.path.join(box_take_dir, "seg_0002.mp4"), b"mp4")
        _touch(os.path.join(box_take_dir, "seg_0002_last.png"))

        br_take_rel_with_png = "takes/bridge@b_20261225_091000"
        br_take_dir_1 = os.path.join(self.folder, br_take_rel_with_png)
        os.makedirs(br_take_dir_1, exist_ok=True)
        old_br_1 = {**br_entry, "created": "2026-12-25T09:10:00", "timeline": {**rec, "seed": 8}}
        _save_stub_segment(br_take_dir_1, old_br_1, frames=plan.generated)
        _touch(os.path.join(br_take_dir_1, f"{br_stem}.mp4"), b"mp4")
        _touch(os.path.join(br_take_dir_1, f"{br_stem}_last.png"))

        br_take_rel_no_png = "takes/bridge@b_20261225_090500"
        br_take_dir_2 = os.path.join(self.folder, br_take_rel_no_png)
        os.makedirs(br_take_dir_2, exist_ok=True)
        old_br_2 = {**br_entry, "created": "2026-12-25T09:05:00", "timeline": {**rec, "seed": 7}}
        _save_stub_segment(br_take_dir_2, old_br_2, frames=plan.generated)
        _touch(os.path.join(br_take_dir_2, f"{br_stem}.mp4"), b"mp4")

        store.write_manifest(self.folder, manifest)

        listed = takes.listing({"name": self.seq, "timeline": json.dumps(doc), "settings": KNOWN, "box": "b"})
        self.assertTrue(listed["ok"], listed)

        # Box in_use video + thumb
        box_in_use = listed["box"]["in_use"]
        self.assertEqual(
            box_in_use["video"],
            {"filename": "seg_0002.mp4", "type": "output", "v": "2026-12-25T10:01:00", "subfolder": f"h3_sequences/{self.seq}"},
        )
        self.assertEqual(
            box_in_use["thumb"],
            {"filename": "seg_0002_last.png", "type": "output", "v": "2026-12-25T10:01:00", "subfolder": f"h3_sequences/{self.seq}"},
        )
        # Archived box take thumb
        self.assertEqual(len(listed["box"]["takes"]), 1)
        self.assertEqual(
            listed["box"]["takes"][0]["thumb"],
            {
                "filename": "seg_0002_last.png",
                "type": "output",
                "v": "2026-12-25T09:00:00",
                "subfolder": f"h3_sequences/{self.seq}/{box_take_rel}",
            },
        )

        # Bridge in_use video + thumb
        br_in_use = listed["bridge"]["in_use"]
        self.assertEqual(
            br_in_use["video"],
            {"filename": f"{br_stem}.mp4", "type": "output", "v": br_created, "subfolder": f"h3_sequences/{self.seq}"},
        )
        self.assertEqual(
            br_in_use["thumb"],
            {"filename": f"{br_stem}_last.png", "type": "output", "v": br_created, "subfolder": f"h3_sequences/{self.seq}"},
        )
        # Archived bridge takes: one has thumb, one omits thumb cleanly
        by_folder = {t["folder"]: t for t in listed["bridge"]["takes"]}
        self.assertEqual(
            by_folder[br_take_rel_with_png]["thumb"],
            {
                "filename": f"{br_stem}_last.png",
                "type": "output",
                "v": "2026-12-25T09:10:00",
                "subfolder": f"h3_sequences/{self.seq}/{br_take_rel_with_png}",
            },
        )
        self.assertNotIn("thumb", by_folder[br_take_rel_no_png])

        # Backwards compatibility: 2-arg _in_use omits video/thumb.
        legacy_in_use = takes._in_use(br_entry, {})
        self.assertNotIn("video", legacy_in_use)
        self.assertNotIn("thumb", legacy_in_use)

    def test_timeline_node_ui_status_emits_rendering_metadata_for_bridges_layers_and_not_finish(self):
        manifest, seg_a, seg_b = self._make_two_clip_manifest()
        by_index = {1: seg_a, 2: seg_b}
        fake_audio_vae = SimpleNamespace(audio_sample_rate=8000)

        # 1) flf2va and edit bridges via H3C_Timeline.bridge -> _render_flf2va_bridge
        for mode, extra in (
            ("flf2va", {"frames": 37}),
            ("edit", {"left": 18, "right": 19, "audio_mode": "keep_original"}),
        ):
            with self.subTest(bridge_mode=mode):
                br_spec = {"before": "b", "mode": mode, "seed": 9, "prompt": "Whip pan.", **extra}
                parsed = parse(
                    [box("a", 50, exact=True), box("b", 50, cut=True, exact=True)],
                    requires=["join-bridges-1"],
                    bridges=[br_spec],
                )
                state = bridges.states(self.folder, parsed, manifest, {0, 1}, KNOWN)[0]
                with mock.patch("h3_continuity.conditioning.encode", side_effect=lambda p, *a, **kw: ([["pos", {}]], _fake_nested_latent(p.generated))), \
                     mock.patch("h3_continuity.timeline_node._status", return_value={}):
                    out = timeline_node.H3C_Timeline.bridge(
                        state, parsed, self.seq, self.folder, manifest, by_index, lambda i, e: True,
                        KNOWN, True, object(), object(), fake_audio_vae, "match", None,
                    )
                self.assertEqual(
                    out.ui["h3c_timeline"][0]["rendering"],
                    {"kind": "bridge", "id": "b", "index": 2, "mode": mode},
                )

        # 2) insert bridge via H3C_Timeline.bridge
        br_insert = {"before": "b", "mode": "insert", "frames": 29, "seed": 9, "prompt": "Pan."}
        parsed_insert = parse(
            [box("a", 50, exact=True), box("b", 50, cut=True, exact=True)],
            requires=["join-bridges-1"],
            bridges=[br_insert],
        )
        state_insert = bridges.states(self.folder, parsed_insert, manifest, {0, 1}, KNOWN)[0]
        fake_seg = SimpleNamespace(context_frames=22, carried_ticks=0, carried_audio_start=0)
        with mock.patch("h3_continuity.timeline_node._resolve_bridge_edge", return_value=(torch.zeros(1, 24, 3, 2, 4), torch.zeros(1, 32, 2, 10), False)), \
             mock.patch("h3_continuity.conditioning.encode", side_effect=lambda p, *a, **kw: ([["pos", {}]], _fake_nested_latent(p.generated))), \
             mock.patch("h3_continuity.nodes.prepare_segment", return_value=(_fake_nested_latent(), [["pos", {}]], None, fake_seg, None)), \
             mock.patch("h3_continuity.latents.build_ending", return_value=(_fake_nested_latent(), None, None)), \
             mock.patch("h3_continuity.timeline_node._status", return_value={}):
            out_ins = timeline_node.H3C_Timeline.bridge(
                state_insert, parsed_insert, self.seq, self.folder, manifest, by_index, lambda i, e: True,
                KNOWN, True, object(), object(), fake_audio_vae, "match", None,
            )
        self.assertEqual(
            out_ins.ui["h3c_timeline"][0]["rendering"],
            {"kind": "bridge", "id": "b", "index": 2, "mode": "insert"},
        )

        # 3) layer via H3C_Timeline.layer
        parsed_layer = parse(
            [
                box(
                    "a", 50, exact=True,
                    layers=[{"id": "v2", "seed": 7, "prompt": "Wide shot."}],
                    switch={"cuts": [{"at": 20, "to": "v2"}], "fade": 0, "sound": "a"},
                ),
                box("b", 50, cut=True, exact=True),
            ],
            requires=["video-layers-1"],
        )
        layer_state = layers.states(self.folder, parsed_layer, manifest, {0, 1}, KNOWN, KNOWN["context_frames"], None)[0]
        with mock.patch("h3_continuity.conditioning.encode", side_effect=lambda p, *a, **kw: ([["pos", {}]], _fake_nested_latent(p.generated))), \
             mock.patch("h3_continuity.nodes.prepare_segment", return_value=(_fake_nested_latent(), [["pos", {}]], None, SimpleNamespace(context_frames=22), None)), \
             mock.patch("h3_continuity.timeline_node._status", return_value={}):
            out_layer = timeline_node.H3C_Timeline.layer(
                layer_state, parsed_layer, self.seq, self.folder, manifest, by_index, lambda i, e: True,
                KNOWN, KNOWN, True, lambda view, idx: ({}, {}), object(), object(), fake_audio_vae, None,
            )
        self.assertEqual(
            out_layer.ui["h3c_timeline"][0]["rendering"],
            {"kind": "layer", "id": "v2", "box_id": "a", "index": 1},
        )

        # 4) box clip render via H3C_Timeline.execute
        box_doc = document([box("c", 22, seed=5, prompt="Opening shot.")])
        empty_seq = "seq_empty_box"
        os.makedirs(os.path.join(self.root, empty_seq), exist_ok=True)
        with mock.patch("h3_continuity.conditioning.encode", side_effect=lambda p, *a, **kw: ([["pos", {}]], _fake_nested_latent(p.generated))), \
             mock.patch("h3_continuity.nodes.prepare_segment", return_value=(_fake_nested_latent(22), [["pos", {}]], None, SimpleNamespace(context_frames=0), None)), \
             mock.patch("h3_continuity.timeline_node._status", return_value={}):
            out_box = timeline_node.H3C_Timeline.execute(
                clip=object(), vae=object(), audio_vae=fake_audio_vae, name=empty_seq,
                width=64, height=32, context_frames="22", carry_audio=True,
                ref_image_size="match", timeline=json.dumps(box_doc),
            )
        self.assertEqual(
            out_box.ui["h3c_timeline"][0]["rendering"],
            {"kind": "box", "id": "c", "index": 1},
        )

        # 5) finish() blocks execution -> must NOT emit rendering key
        parsed_done = parse([box("a", 50, exact=True), box("b", 50, cut=True, exact=True)])
        out_finish = timeline_node.H3C_Timeline.finish(
            self.seq, self.folder, parsed_done, manifest, lambda i, e: True, known=KNOWN,
        )
        self.assertNotIn("rendering", out_finish.ui["h3c_timeline"][0])

    def test_studio_batches_public_summary_and_ws_event_emit_current_step(self):
        base_row = {
            "id": "batch_1",
            "sequence": self.seq,
            "project_id": "proj_1",
            "title": "Test batch",
            "state": "running",
            "mode": "steps",
            "timeline_node": "10",
            "context_frames": 39,
            "total_steps": 3,
            "current_index": 2,
            "completed_steps": 2,
            "current_prompt_id": "prompt_bridge_1",
            "pause_requested": 0,
            "cancel_requested": 0,
            "pause_reason": "",
            "request_key": None,
            "error_json": None,
            "created": 1000.0,
            "updated": 1001.0,
            "finished": None,
        }
        steps = [
            {"kind": "box", "id": "a", "number": 1, "label": "Clip 1", "state": "succeeded"},
            {"kind": "layer", "id": "v2", "box_id": "a", "box_number": 1, "label": "Clip 1 · V2", "state": "succeeded"},
            {"kind": "bridge", "id": "b", "number": 2, "label": "Bridge before Clip 2", "state": "running"},
        ]
        row = {**base_row, "steps_json": json.dumps(steps)}

        # Active bridge step in mode="steps" (even with include_steps=False)
        summary = studio_batches.public_summary(row, include_steps=False)
        self.assertNotIn("steps", summary)
        self.assertEqual(
            summary["current_step"],
            {
                "kind": "bridge",
                "id": "b",
                "number": 2,
                "box_id": None,
                "box_number": None,
                "label": "Bridge before Clip 2",
            },
        )

        # Active layer step
        layer_summary = studio_batches.public_summary({**row, "current_index": 1}, include_steps=False)
        self.assertEqual(
            layer_summary["current_step"],
            {
                "kind": "layer",
                "id": "v2",
                "number": None,
                "box_id": "a",
                "box_number": 1,
                "label": "Clip 1 · V2",
            },
        )

        # Active unrendered step resolved to bridge (resolved_kind overrides kind="next")
        unrendered_steps = [
            {
                "kind": "next",
                "resolved_kind": "bridge",
                "id": "b",
                "number": 2,
                "box_id": None,
                "box_number": None,
                "label": "Bridge before Clip 2",
                "state": "running",
            }
        ]
        unrendered_summary = studio_batches.public_summary(
            {**base_row, "mode": "unrendered", "total_steps": 1, "current_index": 0, "steps_json": json.dumps(unrendered_steps)},
            include_steps=False,
        )
        self.assertEqual(unrendered_summary["current_step"]["kind"], "bridge")
        self.assertEqual(unrendered_summary["current_step"]["id"], "b")
        self.assertEqual(unrendered_summary["current_step"]["number"], 2)

        # Failed batches preserve current_step metadata for recovery actions
        failed_summary = studio_batches.public_summary({**row, "state": "failed"}, include_steps=False)
        self.assertEqual(failed_summary["current_step"], summary["current_step"])

        # Succeeded and cancelled terminal states emit current_step=None
        for terminal in ("succeeded", "cancelled"):
            term_summary = studio_batches.public_summary({**row, "state": terminal}, include_steps=False)
            self.assertIsNone(term_summary["current_step"])

        # _emit_updated broadcasts current_step over h3c-batch-updated
        emitted = []
        fake_instance = SimpleNamespace(send_sync=lambda ev, payload, sid=None: emitted.append((ev, payload, sid)))
        runner = studio_batches.StudioBatchRunner(fake_instance)
        runner._emit_updated(summary, step_completed=False)
        self.assertEqual(len(emitted), 1)
        ev, payload, _ = emitted[0]
        self.assertEqual(ev, "h3c-batch-updated")
        self.assertEqual(payload["current_step"], summary["current_step"])

if __name__ == "__main__":
    unittest.main()
