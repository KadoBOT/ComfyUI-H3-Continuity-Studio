"""Milestone 1 Task 7 tests: Unblocked insertion bridges, edge-digest staleness,
H3C_Timeline.bridge() zero-VAE fast path & stack/VAE fallback, and replacement.UNAVAILABLE lock."""

import copy
import datetime
import json
import os
import shutil
import tempfile
import unittest
from unittest import mock

import numpy as np
import torch

from tests.continuity_support import enable_comfy_cpu

enable_comfy_cpu()

import comfy.nested_tensor  # noqa: E402
from h3_continuity import (  # noqa: E402
    bridges,
    latents,
    media,
    nodes,
    patches,
    replacement,
    stacks,
    store,
    timeline as rules,
    timeline_node,
    timing,
)

from .helpers import box, document  # noqa: E402
from .test_partial_video import coded  # noqa: E402

RATE = 8000
SIZE = 64


def _make_latents(frames, fill_v=0.25, fill_a=0.1, h=4, w=4, pattern=False, seed_offset=0.0):
    tokens = timing.tokens_for_frames(frames)
    ticks = timing.ticks_for_frames(frames)
    if pattern:
        video = (
            torch.arange(1 * 24 * tokens * h * w, dtype=torch.float32).reshape(1, 24, tokens, h, w) / 1000.0
            + float(seed_offset)
        )
        audio = (
            torch.arange(1 * 32 * 2 * ticks, dtype=torch.float32).reshape(1, 32, 2, ticks) / 1000.0
            + float(seed_offset)
        )
    else:
        video = torch.full((1, 24, tokens, h, w), float(fill_v), dtype=torch.float32)
        audio = torch.full((1, 32, 2, ticks), float(fill_a), dtype=torch.float32)
    return video, audio


def _write_segment(
    folder,
    stem,
    images,
    audio_level,
    *,
    created,
    index=None,
    box_id=None,
    patch_id=None,
    layer_id=None,
    base_take=None,
    context_frames=0,
    played=None,
    video_latent=None,
    audio_latent=None,
    extra=None,
    timeline_extra=None,
    seed_offset=0.0,
):
    frame_count = images.shape[0]
    total_frames = context_frames + (frame_count if played is None else max(frame_count, played))
    grid_total = total_frames
    if grid_total < 5 or (grid_total - 5) % 17 != 0:
        grid_total = 5 + 17 * max(0, (grid_total - 5 + 16) // 17)
    if video_latent is None or audio_latent is None:
        v_lat, a_lat = _make_latents(
            grid_total, fill_v=0.2, fill_a=audio_level, pattern=True, seed_offset=seed_offset
        )
        if video_latent is None:
            video_latent = v_lat
        if audio_latent is None:
            audio_latent = a_lat
    waveform = torch.full((2, timing.sample_at_frame(grid_total, RATE)), float(audio_level), dtype=torch.float32)
    tl = dict(timeline_extra or {})
    if box_id is not None:
        tl["box"] = box_id
    if patch_id is not None:
        tl["patch"] = patch_id
    if layer_id is not None:
        tl["layer"] = layer_id
    if base_take is not None:
        tl["base_take"] = base_take
    entry = {
        "stem": stem,
        "frames": grid_total,
        "context_frames": context_frames,
        "latent_width": video_latent.shape[4] * 16,
        "latent_height": video_latent.shape[3] * 16,
        "audio_sample_rate": RATE,
        "created": created,
        "video": {
            "file": stem + ".mp4",
            "frames": frame_count,
            "fps": 24,
            "width": images.shape[2],
            "height": images.shape[1],
            "color_space": "sRGB",
            "codec": "H.264",
        },
        "timeline": tl,
    }
    if index is not None:
        entry["index"] = index
    if patch_id is not None:
        entry["patch"] = patch_id
        entry["box"] = box_id
    if layer_id is not None:
        entry["layer"] = layer_id
        entry["box"] = box_id
    if base_take is not None:
        entry["base_take"] = base_take
    if played is not None or grid_total > context_frames + frame_count:
        entry["played"] = frame_count if played is None else played
    if extra:
        entry.update(extra)
    media.write_segment_video(os.path.join(folder, entry["video"]["file"]), images, 24, 16)
    store.save_last_frame(folder, entry, images[-1])
    store.save_segment(folder, entry, video_latent, audio_latent, waveform)
    return entry


def _write_bridge_entry(folder, parsed, bridge, plan, before_entry, after_entry, known, manifest, *, created="2026-11-30T03:00:00"):
    stem = bridges.stem(bridge["before"])
    images = coded(plan.frames, 2, SIZE)
    v_lat, a_lat = _make_latents(plan.generated, fill_v=0.45, fill_a=0.35)
    rec = bridges.record(folder, parsed, bridge, plan, before_entry, after_entry, known, manifest=manifest)
    entry = {
        "box": bridge["before"],
        "stem": stem,
        "frames": plan.generated,
        "context_frames": plan.carried,
        "carried_audio": True,
        "latent_width": SIZE,
        "latent_height": SIZE,
        "audio_sample_rate": RATE,
        "description": plan.prompt,
        "created": created,
        "video": {
            "file": stem + ".mp4",
            "frames": plan.frames,
            "fps": 24,
            "width": SIZE,
            "height": SIZE,
            "color_space": "sRGB",
            "codec": "H.264",
        },
        "timeline": rec,
        "played": plan.frames,
    }
    waveform = torch.full((2, timing.sample_at_frame(plan.generated, RATE)), 0.35, dtype=torch.float32)
    media.write_segment_video(os.path.join(folder, entry["video"]["file"]), images, 24, 16)
    store.save_segment(folder, entry, v_lat, a_lat, waveform)
    return entry


class FakeVideoVAE:
    def __init__(self, fill=0.77):
        self.fill = fill
        self.encode_calls = 0
        self.decode_calls = 0
        self.encoded_frame_counts = []

    def encode(self, pixels):
        self.encode_calls += 1
        frames = int(pixels.shape[0])
        self.encoded_frame_counts.append(frames)
        tokens = 1 if frames == 1 else timing.tokens_for_frames(frames)
        h = pixels.shape[1] // 16
        w = pixels.shape[2] // 16
        return torch.full((1, 24, tokens, h, w), self.fill, dtype=torch.float32)

    def decode(self, video_latent):
        self.decode_calls += 1
        frames = timing.frames_for_tokens(video_latent.shape[2])
        h = video_latent.shape[3] * 16
        w = video_latent.shape[4] * 16
        return torch.full((1, frames, h, w, 3), 0.5, dtype=torch.float32)


class FakeAudioVAE:
    audio_sample_rate = RATE

    def __init__(self, fill=0.66):
        self.fill = fill
        self.encode_calls = 0
        self.encoded_sample_counts = []

    def encode(self, wave_blc):
        self.encode_calls += 1
        samples = int(wave_blc.shape[1])
        self.encoded_sample_counts.append(samples)
        ticks = max(1, round(samples * timing.AUDIO_TICKS_PER_SECOND / self.audio_sample_rate))
        return torch.full((1, 32, 2, ticks), self.fill, dtype=torch.float32)


class RecordingClip:
    def __init__(self):
        self.calls = []

    def tokenize(self, prompt, minimax_ref_items=None, images=None):
        self.calls.append({"prompt": prompt, "ref_items": list(minimax_ref_items or []), "images": list(images or [])})
        return {"prompt": prompt}

    def encode_from_tokens_scheduled(self, tokens):
        return [[torch.zeros(1, 4, 8), {"minimax_token_tags": torch.ones(4, dtype=torch.long)}]]


def _layer_item(layer_id="a_v2"):
    return {
        "id": layer_id,
        "seed": 5101,
        "prompt": "Alternate angle.",
        "first": "",
        "last": "",
        "previews": [],
        "memory": "off",
        "memories": [],
        "dialogue": "cues",
    }


def _stacked_box(box_id="a", frames=90, cut=True, layer_id="a_v2", **extra):
    return box(
        box_id,
        frames,
        "Main angle.",
        cut=cut,
        layers=[_layer_item(layer_id)],
        switch={"cuts": [{"at": 30, "to": layer_id}], "fade": 6, "sound": "screen"},
        **extra,
    )


class InsertionBridgeUnblockingTest(unittest.TestCase):
    def test_replacement_unavailable_remains_truthy(self):
        self.assertTrue(replacement.UNAVAILABLE)
        self.assertIsInstance(replacement.UNAVAILABLE, str)
        self.assertTrue(len(replacement.UNAVAILABLE) > 0)

    def test_problem_allows_dropped_frames_trim_patches_and_layers_when_visible_at_least_5(self):
        bridge_spec = {"before": "b", "frames": 29, "seed": 11, "prompt": "Smooth camera pan."}

        # 1. dropped_frames > 0 (exact=True, frames=30 -> generated 39, dropped 9)
        tl_exact = rules.parse(json.dumps(document(
            [box("a", 30, "First.", exact=True, cut=True), box("b", 56, "Second.", cut=True)],
            bridges=[bridge_spec],
        )))
        self.assertGreater(rules.dropped_frames(tl_exact, 0), 0)
        self.assertEqual(bridges.problem(tl_exact, tl_exact.bridges[0]), "")

        # 2. trim_out on before (visible=30 >= 5) and trim_in on after (visible=20 >= 5)
        tl_trimmed = rules.parse(json.dumps(document(
            [
                box("a", 90, "First.", cut=True, trim_out=30),
                box("b", 90, "Second.", cut=True, trim_in=70, trim_out=90),
            ],
            bridges=[bridge_spec],
            requires=[patches.FEATURE],
        )))
        self.assertEqual(bridges.problem(tl_trimmed, tl_trimmed.bridges[0]), "")

        # 3. patches[] on before
        tl_patched = rules.parse(json.dumps(document(
            [
                box(
                    "a",
                    90,
                    "First.",
                    cut=True,
                    patches=[{"id": "p1", "kind": "ai_chunk", "in_frame": 60, "out_frame": 90, "prompt": "Glow."}],
                ),
                box("b", 90, "Second.", cut=True),
            ],
            bridges=[bridge_spec],
            requires=[patches.FEATURE],
        )))
        self.assertEqual(bridges.problem(tl_patched, tl_patched.bridges[0]), "")

        # 4. layers[] on before AND on after (video-layers-1)
        tl_layers_before = rules.parse(json.dumps(document(
            [_stacked_box("a", 90, cut=True, layer_id="av2"), box("b", 90, "Second.", cut=True)],
            bridges=[bridge_spec],
            requires=["video-layers-1"],
        )))
        self.assertEqual(bridges.problem(tl_layers_before, tl_layers_before.bridges[0]), "")

        tl_layers_after = rules.parse(json.dumps(document(
            [box("a", 90, "First.", cut=True), _stacked_box("b", 90, cut=True, layer_id="bv2")],
            bridges=[bridge_spec],
            requires=["video-layers-1"],
        )))
        self.assertEqual(bridges.problem(tl_layers_after, tl_layers_after.bridges[0]), "")

        # Replacement bridge on stacked clip is still refused by parse()
        with self.assertRaises(rules.BridgeError):
            rules.parse(json.dumps(document(
                [_stacked_box("a", 90, cut=True, layer_id="av2"), box("b", 90, "Second.", cut=True)],
                bridges=[{"before": "b", "mode": "replace", "left": 14, "right": 15, "seed": 11, "prompt": "Turn."}],
                requires=["video-layers-1", "replacement-bridges-1"],
            )))

    def test_problem_blocks_when_visible_frames_below_5_on_either_side(self):
        bridge_spec = {"before": "b", "frames": 29, "seed": 11, "prompt": "Smooth pan."}

        tl_short_before = rules.parse(json.dumps(document(
            [box("a", 90, "First.", cut=True, trim_out=4), box("b", 90, "Second.", cut=True)],
            bridges=[bridge_spec],
            requires=[patches.FEATURE],
        )))
        prob_before = bridges.problem(tl_short_before, tl_short_before.bridges[0])
        self.assertIn("5", prob_before)

        tl_short_after = rules.parse(json.dumps(document(
            [box("a", 90, "First.", cut=True), box("b", 90, "Second.", cut=True, trim_in=86, trim_out=90)],
            bridges=[bridge_spec],
            requires=[patches.FEATURE],
        )))
        prob_after = bridges.problem(tl_short_after, tl_short_after.bridges[0])
        self.assertIn("5", prob_after)

        tl_exact_short = rules.parse(json.dumps(document(
            [box("a", 4, "First.", exact=True, cut=True), box("b", 90, "Second.", cut=True)],
            bridges=[bridge_spec],
        )))
        self.assertIn("5", bridges.problem(tl_exact_short, tl_exact_short.bridges[0]))


class BridgeStatesAndEdgeDigestTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="h3c_t7_bridges_")
        self.folder = os.path.join(self.tmp, "seq")
        os.makedirs(self.folder, exist_ok=True)
        self.known = bridges.settings(SIZE, SIZE, 39, True)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_states_allows_kept_outdated_and_split_source_take_clips(self):
        seg_a = _write_segment(self.folder, "seg_001", coded(90, 0, SIZE), 0.1, created="2026-11-30T01:00:00", index=1, box_id="a")
        seg_b = _write_segment(self.folder, "seg_002", coded(90, 1, SIZE), 0.2, created="2026-11-30T01:01:00", index=2, box_id="b")
        manifest = {"version": 1, "segments": [seg_a, seg_b], "bridges": []}
        store.write_manifest(self.folder, manifest)

        tl = rules.parse(json.dumps(document(
            [box("a", 90, "First.", cut=True), box("b", 90, "Second.", cut=True)],
            bridges=[{"before": "b", "frames": 29, "seed": 7, "prompt": "Drift across."}],
        )))
        # Neither box 0 nor box 1 is in `done` (both are outdated / `kept`), yet both have resolvable footage!
        found = bridges.states(self.folder, tl, manifest, set(), self.known)
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0].status, "next")

        # Split right-half `b_right` pointing to archived take in `takes/` with NO native manifest segment entry
        take_rel = os.path.join("takes", "seg_001_split")
        take_dir = os.path.join(self.folder, take_rel)
        os.makedirs(take_dir, exist_ok=True)
        _write_segment(take_dir, "seg_001", coded(90, 2, SIZE), 0.15, created="2026-11-30T00:50:00", index=1, box_id="a")
        manifest_split = {"version": 1, "segments": [seg_a], "bridges": []}
        store.write_manifest(self.folder, manifest_split)
        tl_split = rules.parse(json.dumps(document(
            [
                box("a", 90, "Left.", cut=True, trim_out=45),
                box("b_right", 90, "Right.", cut=True, trim_in=45, trim_out=90, source_take="2026-11-30T00:50:00", source_box="a"),
            ],
            bridges=[{"before": "b_right", "frames": 29, "seed": 7, "prompt": "Bridge split."}],
            requires=[patches.FEATURE],
        )))
        found_split = bridges.states(self.folder, tl_split, manifest_split, {0}, self.known)
        self.assertEqual(found_split[0].status, "next")
        # Direct bridges.record() and bridges.reason() resolve pinned `source_take` in takes/ without explicit dirs
        plan_split = bridges.plan(tl_split, tl_split.bridges[0], 39, True, SIZE, SIZE, seg_a, seg_a)
        b_split = _write_bridge_entry(
            self.folder, tl_split, tl_split.bridges[0], plan_split, seg_a, None, self.known, manifest_split
        )
        self.assertIsNotNone(b_split["timeline"]["to"])
        wanted_split = bridges.key(tl_split, tl_split.bridges[0], self.known, folder=self.folder, manifest=manifest_split)
        self.assertEqual(
            bridges.reason(self.folder, b_split, wanted_split, seg_a, None, timeline=tl_split, manifest=manifest_split),
            "",
        )

    def test_edge_digest_and_reason_mark_bridge_stale_on_trim_or_edge_patch(self):
        seg_a = _write_segment(self.folder, "seg_001", coded(90, 0, SIZE), 0.1, created="2026-11-30T01:00:00", index=1, box_id="a")
        seg_b = _write_segment(self.folder, "seg_002", coded(90, 1, SIZE), 0.2, created="2026-11-30T01:01:00", index=2, box_id="b")
        manifest = {"version": 1, "segments": [seg_a, seg_b], "bridges": [], "patches": []}
        store.write_manifest(self.folder, manifest)

        doc_base = document(
            [box("a", 90, "First.", cut=True), box("b", 90, "Second.", cut=True)],
            bridges=[{"before": "b", "frames": 29, "seed": 7, "prompt": "Bridge."}],
            requires=[patches.FEATURE],
        )
        tl_base = rules.parse(json.dumps(doc_base))
        plan = bridges.plan(tl_base, tl_base.bridges[0], 39, True, SIZE, SIZE, seg_a, seg_b)
        b_entry = _write_bridge_entry(self.folder, tl_base, tl_base.bridges[0], plan, seg_a, seg_b, self.known, manifest)
        manifest["bridges"] = [b_entry]
        store.write_manifest(self.folder, manifest)

        self.assertIn("before_edge_digest", b_entry["timeline"])
        self.assertIn("after_edge_digest", b_entry["timeline"])
        d_before_0 = bridges.edge_digest(self.folder, tl_base, 0, seg_a, "before", manifest)
        d_after_0 = bridges.edge_digest(self.folder, tl_base, 1, seg_b, "after", manifest)
        self.assertEqual(b_entry["timeline"]["before_edge_digest"], d_before_0)
        self.assertEqual(b_entry["timeline"]["after_edge_digest"], d_after_0)

        # Unchanged -> current
        found_ok = bridges.states(self.folder, tl_base, manifest, {0, 1}, self.known)
        self.assertEqual(found_ok[0].status, "done")
        self.assertFalse(found_ok[0].edge_stale)

        # Move trim_out on box A -> before_edge_digest changes -> reason() marks stale!
        doc_trimmed = copy.deepcopy(doc_base)
        doc_trimmed["boxes"][0]["trim_out"] = 73
        tl_trimmed = rules.parse(json.dumps(doc_trimmed))
        d_before_trim = bridges.edge_digest(self.folder, tl_trimmed, 0, seg_a, "before", manifest)
        self.assertNotEqual(d_before_trim, d_before_0)
        wanted_trim = bridges.key(tl_trimmed, tl_trimmed.bridges[0], self.known, folder=self.folder, manifest=manifest)
        why_trim = bridges.reason(
            self.folder, b_entry, wanted_trim, seg_a, seg_b, timeline=tl_trimmed, manifest=manifest,
        )
        self.assertTrue(why_trim, "moving trim_out must mark saved bridge stale")
        found_trim = bridges.states(self.folder, tl_trimmed, manifest, {0, 1}, self.known)
        self.assertEqual(found_trim[0].status, "next")
        self.assertTrue(found_trim[0].edge_stale)

        # Render an edge-touching patch on box A -> before_edge_digest changes -> reason() marks stale!
        p_entry = _write_segment(
            self.folder,
            nodes.patch_stem("p1"),
            coded(90, 2, SIZE),
            0.3,
            created="2026-11-30T02:00:00",
            box_id="a",
            patch_id="p1",
            base_take=seg_a["created"],
        )
        manifest_patched = copy.deepcopy(manifest)
        manifest_patched["patches"] = [p_entry]
        doc_patched = copy.deepcopy(doc_base)
        doc_patched["boxes"][0]["patches"] = [
            {"id": "p1", "kind": "ai_chunk", "in_frame": 60, "out_frame": 90, "prompt": "Warm glow."}
        ]
        tl_patched = rules.parse(json.dumps(doc_patched))
        d_before_patch = bridges.edge_digest(self.folder, tl_patched, 0, seg_a, "before", manifest_patched)
        self.assertNotEqual(d_before_patch, d_before_0)
        wanted_patch = bridges.key(tl_patched, tl_patched.bridges[0], self.known, folder=self.folder, manifest=manifest_patched)
        why_patch = bridges.reason(
            self.folder, b_entry, wanted_patch, seg_a, seg_b, timeline=tl_patched, manifest=manifest_patched,
        )
        self.assertTrue(why_patch, "rendering an edge-touching patch must mark saved bridge stale")

        # Bypassing that patch restores the original digest (reversible!)
        doc_bypassed = copy.deepcopy(doc_patched)
        doc_bypassed["boxes"][0]["patches"][0]["bypass"] = True
        tl_bypassed = rules.parse(json.dumps(doc_bypassed))
        self.assertEqual(bridges.edge_digest(self.folder, tl_bypassed, 0, seg_a, "before", manifest_patched), d_before_0)


class BridgeRenderExtractionTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="h3c_t7_render_")
        self.folder = os.path.join(self.tmp, "seq")
        os.makedirs(self.folder, exist_ok=True)
        self.known = bridges.settings(SIZE, SIZE, 39, True)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _run_bridge(self, parsed, manifest, vae, audio_vae=None, known=None):
        known = known or self.known
        by_index = {e["index"]: e for e in manifest["segments"] if "index" in e}
        found = bridges.states(self.folder, parsed, manifest, set(), known)
        self.assertEqual(len(found), 1)
        state = found[0]
        self.assertIn(state.status, ("next", "pending", "done"))
        clip = RecordingClip()
        out = timeline_node.H3C_Timeline.bridge(
            state,
            parsed,
            "seq",
            self.folder,
            manifest,
            by_index,
            lambda i, e: True,
            known,
            True,
            clip,
            vae,
            audio_vae,
            "match",
            None,
        )
        return out

    def test_on_grid_unpatched_edges_zero_vae_reencode(self):
        # Box A: 124f trimmed on-grid to trim_out=90 -> closing 39f starts at 51 (51 % 17 == 0!)
        # Box B: split source_take in takes/ trimmed on-grid trim_in=34, trim_out=90 -> opening 39f starts at 34 (34 % 17 == 0!)
        seg_a = _write_segment(
            self.folder, "seg_001", coded(124, 0, SIZE), 0.1,
            created="2026-11-30T01:00:00", index=1, box_id="a", seed_offset=1.0,
        )
        take_dir = os.path.join(self.folder, "takes", "seg_002_split")
        os.makedirs(take_dir, exist_ok=True)
        seg_b_src = _write_segment(
            take_dir, "seg_002", coded(90, 1, SIZE), 0.2,
            created="2026-11-30T01:01:00", index=2, box_id="b_orig", seed_offset=5.0,
        )
        manifest = {"version": 1, "segments": [seg_a], "bridges": []}
        store.write_manifest(self.folder, manifest)

        tl = rules.parse(json.dumps(document(
            [
                box("a", 124, "First.", cut=True, trim_out=90),
                box("b", 90, "Second.", cut=True, trim_in=34, trim_out=90, source_take="2026-11-30T01:01:00", source_box="b_orig"),
            ],
            bridges=[{"before": "b", "frames": 29, "seed": 77, "prompt": "Whip pan."}],
            requires=[patches.FEATURE],
        )))
        vae = FakeVideoVAE()
        out = self._run_bridge(tl, manifest, vae=vae, audio_vae=None)
        self.assertEqual(vae.encode_calls, 0, "on-grid unpatched bridge edges must perform ZERO VAE encodes")
        self.assertEqual(vae.decode_calls, 0, "on-grid unpatched bridge edges must perform ZERO VAE decodes")

        _, _, latent, segment, seed, _, _ = out.args
        self.assertEqual(seed, 77)
        self.assertEqual(segment.context_frames, 39)
        self.assertEqual(segment.frames, 39 + 29 + 39)
        # Exact token match with sliced base latents (zero re-encode!)
        v_a, _ = store.load_segment_latents(self.folder, seg_a)
        v_b, _ = store.load_segment_latents(take_dir, seg_b_src)
        exp_carried, _ = latents.window(v_a, torch.zeros(1, 32, 2, timing.ticks_for_frames(124)), 51, 39)
        exp_ending, _ = latents.window(v_b, torch.zeros(1, 32, 2, timing.ticks_for_frames(90)), 34, 39)
        self.assertTrue(torch.allclose(segment.carried_video, exp_carried))
        self.assertTrue(torch.allclose(segment.ending_video, exp_ending))
        self.assertEqual(
            segment.timeline["before_edge_digest"],
            bridges.edge_digest(self.folder, tl, 0, seg_a, "before", manifest),
        )
        self.assertEqual(
            segment.timeline["after_edge_digest"],
            bridges.edge_digest(self.folder, tl, 1, seg_b_src, "after", manifest),
        )

        # Also works when vae is literally None on exact on-grid unpatched edges!
        out_no_vae = self._run_bridge(tl, manifest, vae=None, audio_vae=None)
        self.assertEqual(out_no_vae.args[3].frames, 107)

    def test_off_grid_and_patched_stacked_edges_use_stack_and_vae_and_raise_when_vae_none(self):
        # Box A: 90f trimmed OFF-GRID to trim_out=30 -> visible=30 -> c_frames=canon_floor(30)=22, start_l=8 (% 17 != 0!)
        # Box B: 90f with faded edge patch [0, 30) and audio_mode="regenerate" -> e_frames=39, composited stack@b.mp4
        seg_a = _write_segment(
            self.folder, "seg_001", coded(90, 0, SIZE), 0.1,
            created="2026-11-30T01:00:00", index=1, box_id="a",
        )
        seg_b = _write_segment(
            self.folder, "seg_002", coded(90, 1, SIZE), 0.2,
            created="2026-11-30T01:01:00", index=2, box_id="b",
        )
        p_entry = _write_segment(
            self.folder,
            nodes.patch_stem("p_edge"),
            coded(90, 2, SIZE),
            0.4,
            created="2026-11-30T01:05:00",
            box_id="b",
            patch_id="p_edge",
            base_take=seg_b["created"],
        )
        manifest = {"version": 1, "segments": [seg_a, seg_b], "bridges": [], "patches": [p_entry]}
        store.write_manifest(self.folder, manifest)

        tl = rules.parse(json.dumps(document(
            [
                box("a", 90, "First.", cut=True, trim_out=30),
                box(
                    "b",
                    90,
                    "Second.",
                    cut=True,
                    patches=[{
                        "id": "p_edge",
                        "kind": "ai_chunk",
                        "in_frame": 0,
                        "out_frame": 30,
                        "fade_out": 6,
                        "audio_mode": "regenerate",
                        "prompt": "Warm lighting.",
                    }],
                ),
            ],
            bridges=[{"before": "b", "frames": 29, "seed": 88, "prompt": "Smooth dissolve."}],
            requires=[patches.FEATURE],
        )))

        # With vae=None, off-grid / composited edge MUST raise a clear message mentioning vae
        with self.assertRaises(ValueError) as caught:
            self._run_bridge(tl, manifest, vae=None, audio_vae=None)
        self.assertIn("vae", str(caught.exception).lower())

        # With vae wired, carry_audio=True on composited audio without audio_vae raises a clear message
        with self.assertRaises(ValueError) as caught_audio:
            self._run_bridge(tl, manifest, vae=FakeVideoVAE(), audio_vae=None)
        self.assertIn("audio_vae", str(caught_audio.exception).lower())

        # With both vae and audio_vae wired: decodes stack@a.mp4 (22f) and stack@b.mp4 (39f) and encodes!
        vae = FakeVideoVAE(fill=0.77)
        audio_vae = FakeAudioVAE(fill=0.66)
        out = self._run_bridge(tl, manifest, vae=vae, audio_vae=audio_vae)
        _, _, _, segment, _, _, _ = out.args
        self.assertEqual(segment.context_frames, 22)
        self.assertEqual(segment.frames, 22 + 29 + 39)
        self.assertEqual(vae.encode_calls, 2)
        self.assertEqual(vae.encoded_frame_counts, [22, 39])
        self.assertEqual(audio_vae.encode_calls, 1)  # only box B has composited audio; box A reuses base audio ticks!
        self.assertTrue(os.path.isfile(os.path.join(self.folder, stacks.stem("a") + ".mp4")))
        self.assertTrue(os.path.isfile(os.path.join(self.folder, stacks.stem("b") + ".mp4")))
        self.assertTrue(torch.allclose(segment.carried_video, torch.full_like(segment.carried_video, 0.77)))
        self.assertTrue(torch.allclose(segment.ending_video, torch.full_like(segment.ending_video, 0.77)))
        self.assertTrue(torch.allclose(segment.ending_audio, torch.full_like(segment.ending_audio, 0.66)))

        # With carry_audio=False, audio_vae is NOT needed even on composited audio edges
        known_no_audio = bridges.settings(SIZE, SIZE, 39, False)
        vae2 = FakeVideoVAE(fill=0.77)
        out_no_audio = self._run_bridge(tl, manifest, vae=vae2, audio_vae=None, known=known_no_audio)
        self.assertEqual(out_no_audio.args[3].frames, 22 + 29 + 39)

    def test_layered_clip_edge_uses_ensure_clip_stack_and_vae(self):
        seg_a = _write_segment(
            self.folder, "seg_001", coded(90, 0, SIZE), 0.1,
            created="2026-11-30T01:00:00", index=1, box_id="a",
        )
        layer_a2 = _write_segment(
            self.folder, "layer@av2", coded(90, 2, SIZE), 0.25,
            created="2026-11-30T01:02:00", box_id="a", layer_id="av2",
        )
        seg_b = _write_segment(
            self.folder, "seg_002", coded(90, 1, SIZE), 0.2,
            created="2026-11-30T01:01:00", index=2, box_id="b",
        )
        manifest = {"version": 1, "segments": [seg_a, seg_b], "layers": [layer_a2], "bridges": []}
        store.write_manifest(self.folder, manifest)

        tl = rules.parse(json.dumps(document(
            [_stacked_box("a", 90, cut=True, layer_id="av2"), box("b", 90, "Second.", cut=True)],
            bridges=[{"before": "b", "frames": 29, "seed": 91, "prompt": "Cut bridge."}],
            requires=["video-layers-1"],
        )))
        vae = FakeVideoVAE(fill=0.81)
        audio_vae = FakeAudioVAE(fill=0.55)
        out = self._run_bridge(tl, manifest, vae=vae, audio_vae=audio_vae)
        _, _, _, segment, _, _, _ = out.args
        self.assertEqual(vae.encode_calls, 1)  # box A is stacked (uses stack@a.mp4); box B is on-grid unpatched!
        self.assertEqual(audio_vae.encode_calls, 1)
        self.assertTrue(os.path.isfile(os.path.join(self.folder, stacks.stem("a") + ".mp4")))
        self.assertTrue(torch.allclose(segment.carried_video, torch.full_like(segment.carried_video, 0.81)))

    def test_unfaded_on_grid_ai_patch_uses_zero_vae_fast_path_and_spliced_tracks_edge_staleness(self):
        seg_a = _write_segment(
            self.folder, "seg_001", coded(90, 0, SIZE), 0.1,
            created="2026-11-30T01:00:00", index=1, box_id="a", seed_offset=1.0,
        )
        seg_b = _write_segment(
            self.folder, "seg_002", coded(90, 1, SIZE), 0.2,
            created="2026-11-30T01:01:00", index=2, box_id="b", seed_offset=2.0,
        )
        p_entry = _write_segment(
            self.folder,
            nodes.patch_stem("p_clean"),
            coded(90, 2, SIZE),
            0.4,
            created="2026-11-30T01:06:00",
            box_id="a",
            patch_id="p_clean",
            base_take=seg_a["created"],
            seed_offset=9.0,
        )
        manifest = {"version": 1, "segments": [seg_a, seg_b], "bridges": [], "patches": [p_entry]}
        store.write_manifest(self.folder, manifest)

        doc_patched = document(
            [
                box(
                    "a",
                    90,
                    "First.",
                    cut=True,
                    patches=[{
                        "id": "p_clean",
                        "kind": "ai_chunk",
                        "in_frame": 34,
                        "out_frame": 90,
                        "fade_in": 0,
                        "fade_out": 0,
                        "audio_mode": "keep_original",
                        "prompt": "Brighter sky.",
                    }],
                ),
                box("b", 90, "Second.", cut=True),
            ],
            bridges=[{"before": "b", "frames": 29, "seed": 55, "prompt": "Bridge."}],
            requires=[patches.FEATURE],
        )
        tl = rules.parse(json.dumps(doc_patched))
        vae = FakeVideoVAE()
        out = self._run_bridge(tl, manifest, vae=vae, audio_vae=None)
        self.assertEqual(vae.encode_calls, 0, "unfaded on-grid AI patch covering full edge must avoid VAE re-encode")
        _, _, _, segment, _, _, _ = out.args
        pv, _ = store.load_segment_latents(self.folder, p_entry)
        _, base_a = store.load_segment_latents(self.folder, seg_a)
        exp_pv, _ = latents.window(pv, base_a, 51, 39)
        self.assertTrue(torch.allclose(segment.carried_video, exp_pv))
        # keep_original audio_mode preserves base segment's audio ticks!
        exp_base_a = timeline_node._slice_audio_ticks(base_a, 51, 39)
        self.assertTrue(torch.allclose(segment.carried_audio, exp_base_a))

        # Save the bridge, verify bridges.spliced() includes it when current and drops it once trim_out shifts
        plan = bridges.plan(tl, tl.bridges[0], 39, True, SIZE, SIZE, seg_a, seg_b)
        b_entry = _write_bridge_entry(self.folder, tl, tl.bridges[0], plan, seg_a, seg_b, self.known, manifest)
        manifest["bridges"] = [b_entry]
        store.write_manifest(self.folder, manifest)

        keys_cur = bridges.splice(tl, self.known, folder=self.folder, manifest=manifest)
        self.assertEqual(len(bridges.spliced(self.folder, manifest, keys_cur, timeline=tl)), 1)

        doc_shifted = copy.deepcopy(doc_patched)
        doc_shifted["boxes"][0]["trim_out"] = 73
        tl_shifted = rules.parse(json.dumps(doc_shifted))
        keys_stale = bridges.splice(tl_shifted, self.known, folder=self.folder, manifest=manifest)
        self.assertEqual(bridges.spliced(self.folder, manifest, keys_stale, timeline=tl_shifted), [])

        # _status() exposes edited_edges and edge_stale flags on bridge item
        st = timeline_node._status("seq", self.folder, tl_shifted, manifest, lambda i, e: True, known=self.known)
        self.assertEqual(len(st["bridges"]), 1)
        self.assertTrue(st["bridges"][0].get("edited_edges"))
        self.assertTrue(st["bridges"][0].get("edge_stale"))


if __name__ == "__main__":
    unittest.main()
