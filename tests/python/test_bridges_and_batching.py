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
    batch_plan,
    bridges,
    latents,
    media,
    nodes,
    patches,
    replacement,
    stacks,
    store,
    takes,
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
        self.encoded_waves = []

    def encode(self, wave_blc):
        self.encode_calls += 1
        samples = int(wave_blc.shape[1])
        self.encoded_sample_counts.append(samples)
        self.encoded_waves.append(wave_blc.detach().clone())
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


class FixRound1RegressionsTest(unittest.TestCase):
    """Regressions for Task 7 review #92/#93: Critical #1, Important #2-#4, and Minor #7."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="h3c_t7_r1_")
        self.seq_name = "seq_r1"
        self.folder = os.path.join(self.tmp, self.seq_name)
        os.makedirs(self.folder, exist_ok=True)
        self.known = bridges.settings(SIZE, SIZE, 39, True)
        self._seq_root_patch = mock.patch.object(nodes, "sequences_root", return_value=self.tmp)
        self._seq_root_patch.start()
        self._notify_patch = mock.patch.object(nodes, "_notify")
        self._notify_patch.start()

    def tearDown(self):
        self._notify_patch.stop()
        self._seq_root_patch.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _save(self, segment, latent, images, audio_level):
        return nodes.H3C_SaveSegment.execute(
            segment=segment,
            latent=latent,
            fps=24.0,
            write_full_video=False,
            crf=16,
            images=images,
            audio={"waveform": torch.full((1, 2, timing.sample_at_frame(segment.frames, RATE)), float(audio_level)), "sample_rate": RATE},
        )

    def _sequence_for(self, doc, *, audio_context_frames=0):
        return takes._Sequence({
            "name": self.seq_name,
            "timeline": json.dumps(doc),
            "settings": {
                "width": SIZE,
                "height": SIZE,
                "context_frames": 39,
                "carry_audio": True,
                "ref_image_size": "match",
                "audio_context_frames": audio_context_frames,
            },
        })

    def test_critical_1_render_seed_layout_fits_takes_for_box_layer_and_bridge(self):
        doc = document(
            [
                _stacked_box("a", 90, cut=True, layer_id="av2", seed=1111),
                box("b", 90, "Second.", cut=True, seed=2222),
            ],
            bridges=[{"before": "b", "frames": 29, "seed": 3333, "prompt": "Bridge transition."}],
            requires=["video-layers-1"],
        )
        parsed = rules.parse(json.dumps(doc))
        clip = RecordingClip()

        # 1) Box rendered via H3C_Timeline.execute() with render_seed != saved box.seed (1111 -> 9999)
        doc_run_box = copy.deepcopy(doc)
        doc_run_box["render_box"] = 1
        doc_run_box["render_seed"] = 9999
        out_box = timeline_node.H3C_Timeline.execute(
            clip=clip, vae=FakeVideoVAE(), audio_vae=None, name=self.seq_name,
            width=SIZE, height=SIZE, context_frames="39", carry_audio=True,
            ref_image_size="match", timeline=json.dumps(doc_run_box),
        )
        _, _, latent_box, seg_box, seed_box, _, _ = out_box.args
        self.assertEqual(seed_box, 9999)
        self.assertEqual(seg_box.timeline["seed"], 9999)
        v_box, a_box = _make_latents(seg_box.frames, fill_v=0.3, fill_a=0.1)
        latent_box_filled = {"samples": comfy.nested_tensor.NestedTensor((v_box, a_box))}
        self._save(seg_box, latent_box_filled, coded(seg_box.frames, 0, SIZE), 0.1)
        # Save a second take (saved seed) so the render_seed=9999 take moves into takes/
        doc_run_box0 = copy.deepcopy(doc)
        doc_run_box0["render_box"] = 1
        out_box0 = timeline_node.H3C_Timeline.execute(
            clip=clip, vae=FakeVideoVAE(), audio_vae=None, name=self.seq_name,
            width=SIZE, height=SIZE, context_frames="39", carry_audio=True,
            ref_image_size="match", timeline=json.dumps(doc_run_box0),
        )
        seg_box0 = out_box0.args[3]
        self._save(seg_box0, latent_box_filled, coded(seg_box0.frames, 0, SIZE), 0.1)
        # Seed box B so bridge tests also have both endpoints
        seg_b = _write_segment(self.folder, "seg_002", coded(90, 1, SIZE), 0.2, created="2026-11-30T01:01:00", index=2, box_id="b")
        manifest = store.load_manifest(self.folder)
        manifest["segments"].append(seg_b)
        store.write_manifest(self.folder, manifest)

        seq = self._sequence_for(doc)
        box_takes = seq.takes_of("box", "a")
        self.assertEqual(len(box_takes), 1)
        self.assertEqual(takes._seed(box_takes[0]), 9999)
        self.assertEqual(takes.box_fit(seq, 0, box_takes[0]), "")

        # 2) Layer rendered via H3C_Timeline.layer() with render_seed != saved layer.seed (5101 -> 8888)
        doc_run_layer = copy.deepcopy(doc)
        doc_run_layer["render_layer"] = "av2"
        doc_run_layer["render_seed"] = 8888
        out_layer = timeline_node.H3C_Timeline.execute(
            clip=clip, vae=FakeVideoVAE(), audio_vae=None, name=self.seq_name,
            width=SIZE, height=SIZE, context_frames="39", carry_audio=True,
            ref_image_size="match", timeline=json.dumps(doc_run_layer),
        )
        seg_layer = out_layer.args[3]
        self.assertEqual(out_layer.args[4], 8888)
        self.assertEqual(seg_layer.timeline["seed"], 8888)
        v_l, a_l = _make_latents(seg_layer.frames, fill_v=0.4, fill_a=0.15)
        self._save(seg_layer, {"samples": comfy.nested_tensor.NestedTensor((v_l, a_l))}, coded(seg_layer.frames, 2, SIZE), 0.15)
        # Render layer again with saved seed so the 8888 take moves into takes/
        doc_run_layer0 = copy.deepcopy(doc)
        doc_run_layer0["render_layer"] = "av2"
        out_layer0 = timeline_node.H3C_Timeline.execute(
            clip=clip, vae=FakeVideoVAE(), audio_vae=None, name=self.seq_name,
            width=SIZE, height=SIZE, context_frames="39", carry_audio=True,
            ref_image_size="match", timeline=json.dumps(doc_run_layer0),
        )
        seg_layer0 = out_layer0.args[3]
        self._save(seg_layer0, {"samples": comfy.nested_tensor.NestedTensor((v_l, a_l))}, coded(seg_layer0.frames, 2, SIZE), 0.15)
        seq.reload()
        layer_takes = seq.takes_of("layer", "av2")
        self.assertEqual(len(layer_takes), 1)
        self.assertEqual(takes._seed(layer_takes[0]), 8888)
        self.assertEqual(takes.layer_fit(seq, "av2", layer_takes[0]), "")

        # 3) Bridge rendered via H3C_Timeline.bridge() with render_seed != saved bridge.seed (3333 -> 7777)
        doc_run_bridge = copy.deepcopy(doc)
        doc_run_bridge["render_bridge"] = "b"
        doc_run_bridge["render_seed"] = 7777
        out_bridge = timeline_node.H3C_Timeline.execute(
            clip=clip, vae=FakeVideoVAE(), audio_vae=FakeAudioVAE(), name=self.seq_name,
            width=SIZE, height=SIZE, context_frames="39", carry_audio=True,
            ref_image_size="match", timeline=json.dumps(doc_run_bridge),
        )
        seg_bridge = out_bridge.args[3]
        self.assertEqual(out_bridge.args[4], 7777)
        self.assertEqual(seg_bridge.timeline["seed"], 7777)
        v_br, a_br = _make_latents(seg_bridge.frames, fill_v=0.5, fill_a=0.2)
        self._save(seg_bridge, {"samples": comfy.nested_tensor.NestedTensor((v_br, a_br))}, coded(seg_bridge.frames, 1, SIZE), 0.2)
        # Render bridge again with saved seed so the 7777 take moves into takes/
        doc_run_bridge0 = copy.deepcopy(doc)
        doc_run_bridge0["render_bridge"] = "b"
        out_bridge0 = timeline_node.H3C_Timeline.execute(
            clip=clip, vae=FakeVideoVAE(), audio_vae=FakeAudioVAE(), name=self.seq_name,
            width=SIZE, height=SIZE, context_frames="39", carry_audio=True,
            ref_image_size="match", timeline=json.dumps(doc_run_bridge0),
        )
        seg_bridge0 = out_bridge0.args[3]
        self._save(seg_bridge0, {"samples": comfy.nested_tensor.NestedTensor((v_br, a_br))}, coded(seg_bridge0.frames, 1, SIZE), 0.2)
        seq.reload()
        bridge_takes = seq.takes_of("bridge", "b")
        self.assertEqual(len(bridge_takes), 1)
        self.assertEqual(takes._seed(bridge_takes[0]), 7777)
        self.assertEqual(takes.bridge_fit(seq, seq.parsed.bridges[0], bridge_takes[0]), "")

    def test_important_2_post_save_splice_invalidation_pinned_source_take_and_source_settings(self):
        # Sub-case C: bridges._source_settings() pops audio_context_frames when >= context even when before is None
        s_none = bridges._source_settings(
            {"width": SIZE, "height": SIZE, "context_frames": 39, "carry_audio": True, "audio_context_frames": 39},
            None,
        )
        self.assertNotIn("audio_context_frames", s_none)

        # Sub-case A1: save_patch invalidates edge-touching bridge immediately during rebuild_full_video
        seg_a = _write_segment(self.folder, "seg_001", coded(90, 0, SIZE), 0.1, created="2026-11-30T01:00:00", index=1, box_id="a")
        seg_b = _write_segment(self.folder, "seg_002", coded(90, 1, SIZE), 0.2, created="2026-11-30T01:01:00", index=2, box_id="b")
        manifest = {"version": 1, "segments": [seg_a, seg_b], "bridges": [], "patches": []}
        store.write_manifest(self.folder, manifest)

        doc_patch = document(
            [
                box("a", 90, "First.", cut=True, patches=[
                    {"id": "p_edge", "kind": "ai_chunk", "in_frame": 60, "out_frame": 90, "prompt": "Warm glow."}
                ]),
                box("b", 90, "Second.", cut=True),
            ],
            bridges=[{"before": "b", "frames": 29, "seed": 7, "prompt": "Bridge."}],
            requires=[patches.FEATURE],
        )
        tl_patch = rules.parse(json.dumps(doc_patch))
        plan = bridges.plan(tl_patch, tl_patch.bridges[0], 39, True, SIZE, SIZE, seg_a, seg_b)
        b_entry = _write_bridge_entry(self.folder, tl_patch, tl_patch.bridges[0], plan, seg_a, seg_b, self.known, manifest)
        manifest["bridges"] = [b_entry]
        store.write_manifest(self.folder, manifest)

        # Render patch via H3C_Timeline.execute(render_patch) and save via H3C_SaveSegment
        doc_run_patch = copy.deepcopy(doc_patch)
        doc_run_patch["render_patch"] = "p_edge"
        clip = RecordingClip()
        out_p = timeline_node.H3C_Timeline.execute(
            clip=clip, vae=FakeVideoVAE(), audio_vae=None, name=self.seq_name,
            width=SIZE, height=SIZE, context_frames="39", carry_audio=True,
            ref_image_size="match", timeline=json.dumps(doc_run_patch),
        )
        seg_p = out_p.args[3]
        vp, ap = _make_latents(seg_p.frames, fill_v=0.6, fill_a=0.3)
        rebuilt_patch_spliced = []
        with mock.patch.object(nodes, "rebuild_full_video", side_effect=lambda *a, **kw: (rebuilt_patch_spliced.append(a[4]), "rebuilt")[1]):
            self._save(seg_p, {"samples": comfy.nested_tensor.NestedTensor((vp, ap))}, coded(seg_p.frames, 2, SIZE), 0.3)
        self.assertEqual(len(rebuilt_patch_spliced), 1)
        self.assertEqual(rebuilt_patch_spliced[0], [], "saving an edge-touching patch must NOT splice the now-stale bridge")

        # Sub-case A2: save_layer invalidates adjacent bridge immediately during rebuild_full_video
        doc_layer = document(
            [_stacked_box("a", 90, cut=True, layer_id="av2"), box("b", 90, "Second.", cut=True)],
            bridges=[{"before": "b", "frames": 29, "seed": 7, "prompt": "Bridge."}],
            requires=["video-layers-1"],
        )
        tl_layer = rules.parse(json.dumps(doc_layer))
        manifest_l = {"version": 1, "segments": [seg_a, seg_b], "bridges": [], "layers": []}
        store.write_manifest(self.folder, manifest_l)
        plan_l = bridges.plan(tl_layer, tl_layer.bridges[0], 39, True, SIZE, SIZE, seg_a, seg_b)
        b_entry_l = _write_bridge_entry(self.folder, tl_layer, tl_layer.bridges[0], plan_l, seg_a, seg_b, self.known, manifest_l)
        manifest_l["bridges"] = [b_entry_l]
        store.write_manifest(self.folder, manifest_l)

        doc_run_layer = copy.deepcopy(doc_layer)
        doc_run_layer["render_layer"] = "av2"
        out_l = timeline_node.H3C_Timeline.execute(
            clip=clip, vae=FakeVideoVAE(), audio_vae=None, name=self.seq_name,
            width=SIZE, height=SIZE, context_frames="39", carry_audio=True,
            ref_image_size="match", timeline=json.dumps(doc_run_layer),
        )
        seg_l = out_l.args[3]
        vl, al = _make_latents(seg_l.frames, fill_v=0.4, fill_a=0.15)
        rebuilt_layer_spliced = []
        with mock.patch.object(nodes, "rebuild_full_video", side_effect=lambda *a, **kw: (rebuilt_layer_spliced.append(a[4]), "rebuilt")[1]):
            self._save(seg_l, {"samples": comfy.nested_tensor.NestedTensor((vl, al))}, coded(seg_l.frames, 2, SIZE), 0.15)
        self.assertEqual(rebuilt_layer_spliced, [], "v1.9.0 on-demand full video: save_layer must not auto-join full video")
        post_layer_spliced = nodes._spliced_bridges(
            self.folder, store.load_manifest(self.folder), seg_l, (seg_l.timeline or {}).get("splice", {})
        )
        self.assertEqual(post_layer_spliced, [], "saving a new layer take must invalidate the now-stale bridge")

        # Sub-case B: Pinned source_take in takes/ WHILE native manifest segment also exists + audio_context_frames=39
        take_dir = os.path.join(self.folder, "takes", "seg_001_pinned")
        os.makedirs(take_dir, exist_ok=True)
        _write_segment(take_dir, "seg_001", coded(90, 2, SIZE), 0.18, created="2026-11-30T00:40:00", index=1, box_id="a", seed_offset=4.0)
        manifest_pin = {"version": 1, "segments": [seg_a, seg_b], "bridges": []}
        store.write_manifest(self.folder, manifest_pin)
        doc_pin = document(
            [
                box("a", 90, "Pinned.", cut=True, source_take="2026-11-30T00:40:00", source_box="a"),
                box("b", 90, "Second.", cut=True),
            ],
            bridges=[{"before": "b", "frames": 29, "seed": 42, "prompt": "Pinned bridge."}],
            requires=[patches.FEATURE],
        )
        doc_run_br = copy.deepcopy(doc_pin)
        doc_run_br["render_bridge"] = "b"
        out_br = timeline_node.H3C_Timeline.execute(
            clip=clip, vae=FakeVideoVAE(), audio_vae=None, name=self.seq_name,
            width=SIZE, height=SIZE, context_frames="39", carry_audio=True,
            ref_image_size="match", timeline=json.dumps(doc_run_br), audio_context_frames=39,
        )
        seg_br = out_br.args[3]
        vbr, abr = _make_latents(seg_br.frames, fill_v=0.5, fill_a=0.2)
        rebuilt_br_spliced = []
        with mock.patch.object(nodes, "rebuild_full_video", side_effect=lambda *a, **kw: (rebuilt_br_spliced.append(a[4]), "rebuilt")[1]):
            self._save(seg_br, {"samples": comfy.nested_tensor.NestedTensor((vbr, abr))}, coded(seg_br.frames, 1, SIZE), 0.2)
        self.assertEqual(rebuilt_br_spliced, [], "v1.9.0 on-demand full video: save_bridge must not auto-join full video")
        post_br_spliced = nodes._spliced_bridges(
            self.folder, store.load_manifest(self.folder), seg_br, (seg_br.timeline or {}).get("splice", {})
        )
        self.assertEqual(len(post_br_spliced), 1, "save_bridge must NOT drop valid bridge on pinned source_take clip")
        # Also verify direct bridges.spliced(folder, manifest, keys) with timeline=None preserves it!
        manifest_after_br = store.load_manifest(self.folder)
        tl_pin = rules.parse(json.dumps(doc_pin))
        known_39 = bridges.settings(SIZE, SIZE, 39, True, audio_context_frames=39)
        keys_pin = bridges.splice(tl_pin, known_39, folder=self.folder, manifest=manifest_after_br)
        self.assertEqual(len(bridges.spliced(self.folder, manifest_after_br, keys_pin)), 1)

    def test_important_3_unstacked_dropped_frames_audio_tail_excludes_dropped_samples(self):
        # Exact fresh clip: played=30, generated=39 (dropped_frames=9), context_frames=0.
        # Put audio level 0.1 in visible [0..30) and 0.9 in dropped [30..39).
        # Give box A an UNRENDERED layer so has_layers=True -> audio_changed=True while ensure_clip_stack
        # falls back to unstacked seg_a (no `stack` key, context_frames == 0).
        seg_a = _write_segment(
            self.folder, "seg_001", coded(30, 0, SIZE), 0.1,
            created="2026-11-30T01:00:00", index=1, box_id="a", context_frames=0, played=30,
        )
        v_a, a_a = store.load_segment_latents(self.folder, seg_a)
        vis_samples = timing.sample_at_frame(30, RATE)
        tot_samples = timing.sample_at_frame(39, RATE)
        wave = torch.full((2, tot_samples), 0.9, dtype=torch.float32)
        wave[:, :vis_samples] = 0.1
        store.save_segment(self.folder, seg_a, v_a, a_a, wave)

        seg_b = _write_segment(self.folder, "seg_002", coded(90, 1, SIZE), 0.2, created="2026-11-30T01:01:00", index=2, box_id="b")
        manifest = {"version": 1, "segments": [seg_a, seg_b], "layers": [], "bridges": []}
        store.write_manifest(self.folder, manifest)

        tl = rules.parse(json.dumps(document(
            [
                box(
                    "a", 30, "Exact clip.", exact=True, cut=True,
                    layers=[_layer_item("av2")],
                    switch={"cuts": [{"at": 15, "to": "av2"}], "fade": 4, "sound": "screen"},
                ),
                box("b", 90, "Second.", cut=True),
            ],
            bridges=[{"before": "b", "frames": 29, "seed": 11, "prompt": "Bridge."}],
            requires=["video-layers-1"],
        )))
        vae = FakeVideoVAE()
        audio_vae = FakeAudioVAE()
        timeline_node._resolve_bridge_edge(
            self.folder, tl, manifest, 0, 22, "before", SIZE, SIZE, True, vae, audio_vae
        )
        self.assertEqual(audio_vae.encode_calls, 1)
        encoded_wave = audio_vae.encoded_waves[0]
        self.assertLess(
            float(encoded_wave.max()),
            0.5,
            "unstacked dropped_frames > 0 bridge edge must slice visible audio and NEVER include dropped 0.9 tail",
        )

    def test_important_4_takes_bridge_fit_allows_kept_source_take_and_detects_edge_staleness(self):
        seg_a = _write_segment(self.folder, "seg_001", coded(90, 0, SIZE), 0.1, created="2026-11-30T01:00:00", index=1, box_id="a")
        take_dir = os.path.join(self.folder, "takes", "seg_002_split")
        os.makedirs(take_dir, exist_ok=True)
        seg_b_src = _write_segment(take_dir, "seg_002", coded(90, 1, SIZE), 0.2, created="2026-11-30T00:50:00", index=2, box_id="b_orig")
        manifest = {"version": 1, "segments": [seg_a], "bridges": [], "patches": []}
        store.write_manifest(self.folder, manifest)

        doc = document(
            [
                box("a", 90, "Outdated prompt.", cut=True),
                box("b", 90, "Split right.", cut=True, source_take="2026-11-30T00:50:00", source_box="b_orig"),
            ],
            bridges=[{"before": "b", "frames": 29, "seed": 17, "prompt": "Bridge."}],
            requires=[patches.FEATURE],
        )
        tl = rules.parse(json.dumps(doc))
        plan = bridges.plan(tl, tl.bridges[0], 39, True, SIZE, SIZE, seg_a, seg_b_src)
        b_entry = _write_bridge_entry(self.folder, tl, tl.bridges[0], plan, seg_a, seg_b_src, self.known, manifest)
        rel = store.move_take(self.folder, b_entry["stem"], datetime.datetime(2026, 11, 30, 3, 5, 0))
        manifest["takes"] = [{"bridge": "b", "archived": "2026-11-30T03:05:00", "folder": rel}]
        store.write_manifest(self.folder, manifest)

        # Box A is kept/outdated (not done) and Box B is archived source_take -> bridge_fit MUST allow it!
        seq = self._sequence_for(doc)
        self.assertFalse(seq.done(0))
        br_takes = seq.takes_of("bridge", "b")
        self.assertEqual(len(br_takes), 1)
        self.assertEqual(takes.bridge_fit(seq, seq.parsed.bridges[0], br_takes[0]), "")

        # Now trim Box A -> archived pre-trim bridge take MUST report edge staleness (usable: False)!
        doc_trimmed = copy.deepcopy(doc)
        doc_trimmed["boxes"][0]["trim_out"] = 73
        seq_trim = self._sequence_for(doc_trimmed)
        why_trim = takes.bridge_fit(seq_trim, seq_trim.parsed.bridges[0], seq_trim.takes_of("bridge", "b")[0])
        self.assertIn("edge changed", why_trim)

        # Render an edge-touching patch on Box A -> archived pre-patch bridge take MUST report edge staleness!
        p_entry = _write_segment(
            self.folder, nodes.patch_stem("p1"), coded(90, 2, SIZE), 0.3,
            created="2026-11-30T02:00:00", box_id="a", patch_id="p1", base_take=seg_a["created"],
        )
        manifest["patches"] = [p_entry]
        store.write_manifest(self.folder, manifest)
        doc_patched = copy.deepcopy(doc)
        doc_patched["boxes"][0]["patches"] = [
            {"id": "p1", "kind": "ai_chunk", "in_frame": 60, "out_frame": 90, "prompt": "Glow."}
        ]
        seq_patch = self._sequence_for(doc_patched)
        why_patch = takes.bridge_fit(seq_patch, seq_patch.parsed.bridges[0], seq_patch.takes_of("bridge", "b")[0])
        self.assertIn("edge changed", why_patch)

    def test_minor_7_fast_path_2_audio_mode_gate_and_nested_patch_window_fallback(self):
        seg_a = _write_segment(self.folder, "seg_001", coded(90, 0, SIZE), 0.1, created="2026-11-30T01:00:00", index=1, box_id="a")
        seg_b = _write_segment(self.folder, "seg_002", coded(90, 1, SIZE), 0.2, created="2026-11-30T01:01:00", index=2, box_id="b")
        # Windowed patch whose patch_window lives ONLY under entry["timeline"]["patch_window"] (not top level)
        p_entry = _write_segment(
            self.folder,
            nodes.patch_stem("p_win"),
            coded(39, 2, SIZE),
            0.35,
            created="2026-11-30T01:06:00",
            box_id="a",
            patch_id="p_win",
            base_take=seg_a["created"],
            timeline_extra={"patch_window": {"is_full_clip": False, "output_start_l": 51}},
            seed_offset=7.0,
        )
        manifest = {"version": 1, "segments": [seg_a, seg_b], "bridges": [], "patches": [p_entry]}
        store.write_manifest(self.folder, manifest)

        doc = document(
            [
                box("a", 90, "First.", cut=True, patches=[{
                    "id": "p_win", "kind": "ai_chunk", "in_frame": 51, "out_frame": 90,
                    "fade_in": 0, "fade_out": 0, "audio_mode": "regenerate", "prompt": "Bright.",
                }]),
                box("b", 90, "Second.", cut=True),
            ],
            bridges=[{"before": "b", "frames": 29, "seed": 55, "prompt": "Bridge."}],
            requires=[patches.FEATURE],
        )
        tl = rules.parse(json.dumps(doc))
        # Nested timeline.patch_window should allow zero-VAE Fast Path 2
        vae = FakeVideoVAE()
        edge_v, _, _ = timeline_node._resolve_bridge_edge(
            self.folder, tl, manifest, 0, 39, "before", SIZE, SIZE, True, vae, None
        )
        self.assertEqual(vae.encode_calls, 0)
        pv, _ = store.load_segment_latents(self.folder, p_entry)
        self.assertTrue(torch.allclose(edge_v, pv))

        # Non-keep_original/regenerate audio_mode (e.g. future "mute") MUST fall through Fast Path 2 to stack/VAE!
        with mock.patch.object(stacks, "normalize_audio_mode", return_value="mute"):
            vae_fb = FakeVideoVAE(fill=0.88)
            audio_vae_fb = FakeAudioVAE(fill=0.44)
            edge_v_fb, _, _ = timeline_node._resolve_bridge_edge(
                self.folder, tl, manifest, 0, 39, "before", SIZE, SIZE, True, vae_fb, audio_vae_fb
            )
            self.assertEqual(vae_fb.encode_calls, 1)
            self.assertTrue(torch.allclose(edge_v_fb, torch.full_like(edge_v_fb, 0.88)))

    def test_spatial_mask_edge_patch_skips_fast_path_2_and_invalidates_edge_digest(self):
        from PIL import Image
        import folder_paths

        seg_a = _write_segment(
            self.folder, "seg_001", coded(90, 0, SIZE), 0.1,
            created="2026-11-30T01:00:00", index=1, box_id="a", seed_offset=1.0,
        )
        seg_b = _write_segment(
            self.folder, "seg_002", coded(90, 1, SIZE), 0.2,
            created="2026-11-30T01:01:00", index=2, box_id="b", seed_offset=2.0,
        )
        p_before_entry = _write_segment(
            self.folder,
            nodes.patch_stem("p_before"),
            coded(90, 2, SIZE),
            0.4,
            created="2026-11-30T01:06:00",
            box_id="a",
            patch_id="p_before",
            base_take=seg_a["created"],
            seed_offset=9.0,
        )
        p_after_entry = _write_segment(
            self.folder,
            nodes.patch_stem("p_after"),
            coded(90, 2, SIZE),
            0.45,
            created="2026-11-30T01:07:00",
            box_id="b",
            patch_id="p_after",
            base_take=seg_b["created"],
            seed_offset=10.0,
        )
        manifest = {
            "version": 1,
            "segments": [seg_a, seg_b],
            "bridges": [],
            "patches": [p_before_entry, p_after_entry],
        }
        store.write_manifest(self.folder, manifest)

        mask_out = os.path.join(self.folder, "_mask_out")
        mask_dir = os.path.join(mask_out, "h3_previews")
        os.makedirs(mask_dir, exist_ok=True)
        base_mask_path = os.path.join(mask_dir, "edge_mask_base.png")
        kf_mask_path = os.path.join(mask_dir, "edge_mask_kf.png")
        Image.new("L", (SIZE, SIZE), 255).save(base_mask_path)
        Image.new("L", (SIZE, SIZE), 128).save(kf_mask_path)
        base_file = {"filename": "edge_mask_base.png", "subfolder": "h3_previews", "type": "output"}
        kf_file = {"filename": "edge_mask_kf.png", "subfolder": "h3_previews", "type": "output"}

        sm_before = {
            "file": base_file,
            "feather_px": 4,
            "dilation_px": 2,
            "invert": False,
            "keyframes": [
                {"frame": 51, "tx": 0, "ty": 0, "sx": 1, "sy": 1, "rot_deg": 0, "file": kf_file},
            ],
        }
        sm_after = {
            "file": base_file,
            "feather_px": 4,
            "dilation_px": 2,
            "invert": False,
            "keyframes": [
                {"frame": 10, "tx": 0, "ty": 0, "sx": 1, "sy": 1, "rot_deg": 0, "file": kf_file},
            ],
        }
        patch_before_unmasked = {
            "id": "p_before",
            "kind": "ai_chunk",
            "in_frame": 34,
            "out_frame": 90,
            "fade_in": 0,
            "fade_out": 0,
            "audio_mode": "keep_original",
            "prompt": "Brighter sky.",
        }
        patch_after_unmasked = {
            "id": "p_after",
            "kind": "ai_chunk",
            "in_frame": 0,
            "out_frame": 51,
            "fade_in": 0,
            "fade_out": 0,
            "audio_mode": "keep_original",
            "prompt": "Brighter intro.",
        }

        with mock.patch.object(folder_paths, "get_directory_by_type", side_effect=lambda t: mask_out), \
                mock.patch.object(folder_paths, "get_output_directory", return_value=mask_out):
            # 1. Both "before" and "after" edges with ai_chunk and keyframe_chunk spatial_mask skip Fast Path 2
            for kind in ("ai_chunk", "keyframe_chunk"):
                p_b = {**patch_before_unmasked, "kind": kind, "spatial_mask": copy.deepcopy(sm_before)}
                p_a = {**patch_after_unmasked, "kind": kind, "spatial_mask": copy.deepcopy(sm_after)}
                if kind == "keyframe_chunk":
                    p_b["guide_frame"] = 51
                    p_a["guide_frame"] = 10
                tl = rules.parse(json.dumps(document(
                    [
                        box("a", 90, "First.", cut=True, patches=[p_b]),
                        box("b", 90, "Second.", cut=True, patches=[p_a]),
                    ],
                    bridges=[{"before": "b", "frames": 29, "seed": 55, "prompt": "Bridge."}],
                    requires=[patches.FEATURE],
                )))
                for idx, side in ((0, "before"), (1, "after")):
                    with self.assertRaisesRegex(
                        ValueError,
                        f"connect vae to extract off-grid or composited bridge edge from clip {idx + 1}",
                    ):
                        timeline_node._resolve_bridge_edge(
                            self.folder, tl, manifest, idx, 39, side, SIZE, SIZE, True, None, None
                        )
                    vae = FakeVideoVAE(fill=0.73)
                    with mock.patch.object(stacks, "ensure_clip_stack", wraps=stacks.ensure_clip_stack) as spy_stack:
                        edge_v, _, used_edited = timeline_node._resolve_bridge_edge(
                            self.folder, tl, manifest, idx, 39, side, SIZE, SIZE, True, vae, None
                        )
                    self.assertEqual(spy_stack.call_count, 1)
                    self.assertEqual(vae.encode_calls, 1)
                    self.assertTrue(used_edited)
                    self.assertTrue(torch.allclose(edge_v, torch.full_like(edge_v, 0.73)))

            # 2. bridges.edge_digest preserves exact legacy digest when spatial_mask is None
            tl_unmasked = rules.parse(json.dumps(document(
                [
                    box("a", 90, "First.", cut=True, patches=[patch_before_unmasked]),
                    box("b", 90, "Second.", cut=True),
                ],
                bridges=[{"before": "b", "frames": 29, "seed": 55, "prompt": "Bridge."}],
                requires=[patches.FEATURE],
            )))
            d_unmasked = bridges.edge_digest(self.folder, tl_unmasked, 0, seg_a, "before", manifest)
            legacy_payload = {
                "side": "before",
                "box": "a",
                "base_created": seg_a["created"],
                "base_stem": seg_a["stem"],
                "base_latent": store.latent_stamp(self.folder, seg_a),
                "base_video": None,
                "trim_in": 0,
                "trim_end": 90,
                "base_frames": 90,
                "visible": 90,
                "freeze": None,
                "source_take": None,
                "patches": [{
                    "id": "p_before",
                    "kind": "ai_chunk",
                    "in_frame": 34,
                    "out_frame": 90,
                    "fade_in": 0,
                    "fade_out": 0,
                    "audio_mode": "keep_original",
                    "gain_db": None,
                    "source_take": None,
                    "created": p_before_entry["created"],
                }],
                "layers": None,
            }
            self.assertEqual(d_unmasked, rules._digest(legacy_payload))

            # 3. Editing mask settings or overwriting base/keyframe PNG files invalidates bridges.edge_digest
            def _edge_digest_for(sm):
                tl_m = rules.parse(json.dumps(document(
                    [
                        box("a", 90, "First.", cut=True, patches=[{**patch_before_unmasked, "spatial_mask": sm}]),
                        box("b", 90, "Second.", cut=True),
                    ],
                    bridges=[{"before": "b", "frames": 29, "seed": 55, "prompt": "Bridge."}],
                    requires=[patches.FEATURE],
                )))
                return bridges.edge_digest(self.folder, tl_m, 0, seg_a, "before", manifest)

            d_masked = _edge_digest_for(copy.deepcopy(sm_before))
            self.assertNotEqual(d_masked, d_unmasked)
            self.assertNotEqual(_edge_digest_for({**copy.deepcopy(sm_before), "feather_px": 10}), d_masked)
            self.assertNotEqual(_edge_digest_for({**copy.deepcopy(sm_before), "dilation_px": 6}), d_masked)
            self.assertNotEqual(_edge_digest_for({**copy.deepcopy(sm_before), "invert": True}), d_masked)
            sm_kf_changed = copy.deepcopy(sm_before)
            sm_kf_changed["keyframes"][0]["tx"] = 8.0
            self.assertNotEqual(_edge_digest_for(sm_kf_changed), d_masked)

            st_before = os.stat(base_mask_path)
            Image.new("L", (SIZE, SIZE), 64).save(base_mask_path)
            os.utime(base_mask_path, ns=(st_before.st_atime_ns, st_before.st_mtime_ns + 1_000_000_000))
            d_after_base_png = _edge_digest_for(copy.deepcopy(sm_before))
            self.assertNotEqual(d_after_base_png, d_masked)

            st_kf_before = os.stat(kf_mask_path)
            Image.new("L", (SIZE, SIZE), 32).save(kf_mask_path)
            os.utime(kf_mask_path, ns=(st_kf_before.st_atime_ns, st_kf_before.st_mtime_ns + 1_000_000_000))
            d_after_kf_png = _edge_digest_for(copy.deepcopy(sm_before))
            self.assertNotEqual(d_after_kf_png, d_after_base_png)


class SharedTakeIndexTests(unittest.TestCase):
    """Verify bridges.* and batch_plan.inspect share one lazy TakeIndex per request."""

    def setUp(self):
        self.folder = tempfile.mkdtemp(prefix="h3c_shared_take_idx_")
        self.known = {
            "width": SIZE,
            "height": SIZE,
            "context_frames": 39,
            "carry_audio": True,
            "audio_context_frames": 0,
            "trigger_words": "",
        }
        self.bridge_known = bridges.settings(SIZE, SIZE, 39, True, audio_context_frames=0, trigger_words="")

    def tearDown(self):
        shutil.rmtree(self.folder, ignore_errors=True)

    def _build_pinned_multi_bridge_sequence(self):
        seg_a = _write_segment(
            self.folder, "seg_001", coded(90, 0, SIZE), 0.1, created="2026-11-30T01:00:00", index=1, box_id="a"
        )
        # Create archived takes in takes/ for pinned source_take and freeze clips
        take_b_dir = os.path.join(self.folder, "takes", "seg_002_archived")
        os.makedirs(take_b_dir, exist_ok=True)
        take_b = _write_segment(
            take_b_dir, "seg_002", coded(90, 1, SIZE), 0.15, created="2026-11-30T00:50:00", index=2, box_id="b_orig"
        )
        take_c_dir = os.path.join(self.folder, "takes", "seg_003_archived")
        os.makedirs(take_c_dir, exist_ok=True)
        take_c = _write_segment(
            take_c_dir, "seg_003", coded(90, 2, SIZE), 0.2, created="2026-11-30T00:51:00", index=3, box_id="c_orig"
        )
        take_d_dir = os.path.join(self.folder, "takes", "seg_004_archived")
        os.makedirs(take_d_dir, exist_ok=True)
        _write_segment(
            take_d_dir, "seg_004", coded(90, 0, SIZE), 0.25, created="2026-11-30T00:52:00", index=4, box_id="d_orig"
        )

        manifest = {"version": 1, "segments": [seg_a], "bridges": [], "patches": []}
        store.write_manifest(self.folder, manifest)

        tl = rules.parse(json.dumps(document(
            [
                box("a", 90, "First.", cut=True),
                box("b", 90, "Pinned split.", cut=True, trim_in=17, trim_out=90,
                    source_take="2026-11-30T00:50:00", source_box="b_orig"),
                box("c", 90, "Freeze clip.", cut=True,
                    freeze={"source_take": "2026-11-30T00:51:00", "source_frame": 10, "frames": 90}),
                box("d", 90, "Second pinned.", cut=True,
                    source_take="2026-11-30T00:52:00", source_box="d_orig"),
            ],
            bridges=[
                {"before": "b", "frames": 29, "seed": 11, "prompt": "Bridge A->B."},
                {"before": "c", "frames": 29, "seed": 12, "prompt": "Bridge B->C."},
                {"before": "d", "frames": 29, "seed": 13, "prompt": "Bridge C->D."},
            ],
            requires=[patches.FEATURE],
        )))

        # Render and save the first bridge so we exercise both done and pending/next bridge paths
        plan_b = bridges.plan(tl, tl.bridges[0], 39, True, SIZE, SIZE, seg_a, take_b)
        br_b = _write_bridge_entry(self.folder, tl, tl.bridges[0], plan_b, seg_a, None, self.bridge_known, manifest)
        manifest["bridges"] = [br_b]
        store.write_manifest(self.folder, manifest)
        return tl, manifest, seg_a, take_b, take_c

    def test_bridges_states_scans_takes_at_most_once(self):
        tl, manifest, *_ = self._build_pinned_multi_bridge_sequence()

        with mock.patch.object(takes, "saved_takes", wraps=takes.saved_takes) as spy_scan:
            found = bridges.states(self.folder, tl, manifest, {0}, self.bridge_known)

        self.assertEqual(spy_scan.call_count, 1, "bridges.states must scan takes/ at most once per call")
        self.assertEqual([st.bridge["before"] for st in found], ["b", "c", "d"])
        self.assertEqual([st.status for st in found], ["done", "next", "pending"])
        self.assertEqual([st.note for st in found], ["", "", ""])
        self.assertTrue(all(st.edited_edges for st in found))

    def test_batch_plan_inspect_scans_takes_at_most_once(self):
        tl, _manifest, *_ = self._build_pinned_multi_bridge_sequence()

        with mock.patch.object(takes, "saved_takes", wraps=takes.saved_takes) as spy_scan:
            plan = batch_plan.inspect(self.folder, tl, self.known)

        self.assertEqual(spy_scan.call_count, 1, "batch_plan.inspect must share one TakeIndex across clips and bridges")
        bridge_statuses = {b["id"]: b["status"] for b in plan["bridges_meta"]}
        self.assertEqual(bridge_statuses, {"b": "done", "c": "next", "d": "pending"})
        self.assertEqual(plan["order"], ["a"])

    def test_bridges_splice_spliced_and_splicer_share_take_index(self):
        tl, manifest, *_ = self._build_pinned_multi_bridge_sequence()

        with mock.patch.object(takes, "saved_takes", wraps=takes.saved_takes) as spy_scan:
            keys = bridges.splice(tl, self.bridge_known, folder=self.folder, manifest=manifest)
        self.assertEqual(spy_scan.call_count, 1, "bridges.splice must scan takes/ at most once")
        self.assertEqual(set(keys.keys()), {"b", "c", "d"})

        with mock.patch.object(takes, "saved_takes", wraps=takes.saved_takes) as spy_scan:
            kept = bridges.spliced(self.folder, manifest, keys, timeline=tl)
        self.assertEqual(spy_scan.call_count, 1, "bridges.spliced must scan takes/ at most once")
        self.assertEqual([entry["box"] for entry in kept], ["b"])

        resolve_fn = bridges.splicer(tl, self.bridge_known)
        with mock.patch.object(takes, "saved_takes", wraps=takes.saved_takes) as spy_scan:
            resolved = resolve_fn(self.folder, manifest)
        self.assertEqual(spy_scan.call_count, 1, "bridges.splicer must share one TakeIndex across splice and spliced")
        self.assertEqual([entry["box"] for entry in resolved], ["b"])

    def test_take_index_is_lazy_when_no_archived_takes_referenced(self):
        seg_a = _write_segment(
            self.folder, "seg_001", coded(90, 0, SIZE), 0.1, created="2026-11-30T01:00:00", index=1, box_id="a"
        )
        seg_b = _write_segment(
            self.folder, "seg_002", coded(90, 1, SIZE), 0.2, created="2026-11-30T01:01:00", index=2, box_id="b"
        )
        manifest = {"version": 1, "segments": [seg_a, seg_b], "bridges": []}
        store.write_manifest(self.folder, manifest)
        tl = rules.parse(json.dumps(document(
            [box("a", 90, "First.", cut=True), box("b", 90, "Second.", cut=True)],
            bridges=[{"before": "b", "frames": 29, "seed": 7, "prompt": "Bridge."}],
        )))

        with mock.patch.object(takes, "saved_takes", wraps=takes.saved_takes) as spy_scan:
            found = bridges.states(self.folder, tl, manifest, {0, 1}, self.bridge_known)
            plan = batch_plan.inspect(self.folder, tl, self.known)

        self.assertEqual(spy_scan.call_count, 0, "TakeIndex must remain lazy with zero disk scans when unpinned")
        self.assertEqual(found[0].status, "next")
        self.assertEqual(plan["bridges_meta"][0]["status"], "next")

    def test_batch_plan_inspect_shares_take_index_across_status_test_pinned_clips_and_bridges(self):
        # Clip 1 ("a") is a pinned source_take archived in takes/, Clip 2 ("b") is a pinned freeze clip,
        # Clip 3 ("c") is a rendered segment with loop_to_start=True so status_test -> box_problem ->
        # _resolve_loop_source resolves Clip 1's archived take via take_index.
        take_a_dir = os.path.join(self.folder, "takes", "seg_001_archived")
        os.makedirs(take_a_dir, exist_ok=True)
        _write_segment(
            take_a_dir, "seg_001", coded(90, 0, SIZE), 0.1,
            created="2026-11-30T00:45:00", index=1, box_id="a_orig",
        )
        take_b_dir = os.path.join(self.folder, "takes", "seg_002_archived")
        os.makedirs(take_b_dir, exist_ok=True)
        _write_segment(
            take_b_dir, "seg_002", coded(90, 1, SIZE), 0.15,
            created="2026-11-30T00:46:00", index=2, box_id="b_orig",
        )

        tl = rules.parse(json.dumps(document(
            [
                box("a", 90, "Pinned Clip 1.", cut=True,
                    source_take="2026-11-30T00:45:00", source_box="a_orig"),
                box("b", 90, "Freeze Clip 2.", cut=True,
                    freeze={"source_take": "2026-11-30T00:46:00", "source_frame": 10, "frames": 90}),
                box("c", 90, "Looped Clip 3.", cut=True, loop_to_start=True),
            ],
            bridges=[
                {"before": "b", "frames": 29, "seed": 21, "prompt": "Bridge A->B."},
                {"before": "c", "frames": 29, "seed": 22, "prompt": "Bridge B->C."},
            ],
            requires=[patches.FEATURE],
        )))

        slots_c = rules.box_slots(tl, 2, 39)
        settings_c = rules.box_settings(
            True, slots_c.mode, SIZE, SIZE, 39, True, None,
            audio_context_frames=0, trigger_words="",
        )
        layout_c = next(iter(rules.layout_keys(tl, 2, 39)))
        seg_c = _write_segment(
            self.folder, "seg_003", coded(90, 2, SIZE), 0.2,
            created="2026-11-30T01:02:00", index=3, box_id="c",
            timeline_extra={"layout": layout_c, "settings": settings_c, "memories": []},
        )
        manifest = {"version": 1, "segments": [seg_c], "bridges": [], "patches": []}
        store.write_manifest(self.folder, manifest)

        with mock.patch.object(takes, "saved_takes", wraps=takes.saved_takes) as spy_scan:
            plan = batch_plan.inspect(self.folder, tl, self.known)

        self.assertEqual(
            spy_scan.call_count, 1,
            "batch_plan.inspect must scan takes/ at most once across status_test, pinned clips, and bridges",
        )
        bridge_statuses = {b["id"]: b["status"] for b in plan["bridges_meta"]}
        self.assertEqual(bridge_statuses, {"b": "next", "c": "pending"})

    def test_bridges_record_scans_takes_at_most_once(self):
        tl, manifest, _seg_a, take_b, take_c = self._build_pinned_multi_bridge_sequence()
        plan_c = bridges.plan(tl, tl.bridges[1], 39, True, SIZE, SIZE, take_b, take_c)

        with mock.patch.object(takes, "saved_takes", wraps=takes.saved_takes) as spy_scan:
            rec = bridges.record(
                self.folder, tl, tl.bridges[1], plan_c, None, None,
                self.bridge_known, manifest=manifest,
            )

        self.assertEqual(spy_scan.call_count, 1, "bridges.record must scan takes/ at most once per call")
        self.assertEqual(rec["bridge"], "c")
        self.assertTrue(rec["before_edge_digest"])
        self.assertTrue(rec["after_edge_digest"])
        self.assertEqual(set(rec["splice"].keys()), {"b", "c", "d"})

    def test_bridges_splicer_picks_up_newly_archived_takes_across_calls(self):
        seg_a = _write_segment(
            self.folder, "seg_001", coded(90, 0, SIZE), 0.1,
            created="2026-11-30T01:00:00", index=1, box_id="a",
        )
        manifest = {"version": 1, "segments": [seg_a], "bridges": [], "patches": []}
        store.write_manifest(self.folder, manifest)

        tl = rules.parse(json.dumps(document(
            [
                box("a", 90, "First.", cut=True),
                box("b", 90, "Pinned split.", cut=True,
                    source_take="2026-11-30T00:55:00", source_box="b_orig"),
            ],
            bridges=[{"before": "b", "frames": 29, "seed": 31, "prompt": "Bridge A->B."}],
            requires=[patches.FEATURE],
        )))

        resolve_fn = bridges.splicer(tl, self.bridge_known)

        # Call 1: archived take does not exist yet -> scans once, bridge cannot be spliced.
        with mock.patch.object(takes, "saved_takes", wraps=takes.saved_takes) as spy_scan:
            first_result = resolve_fn(self.folder, manifest)
        self.assertEqual(spy_scan.call_count, 1)
        self.assertEqual(first_result, [])

        # Archive the referenced take and save a matching bridge into manifest.
        take_b_dir = os.path.join(self.folder, "takes", "seg_002_newly_archived")
        os.makedirs(take_b_dir, exist_ok=True)
        take_b = _write_segment(
            take_b_dir, "seg_002", coded(90, 1, SIZE), 0.15,
            created="2026-11-30T00:55:00", index=2, box_id="b_orig",
        )
        plan_b = bridges.plan(tl, tl.bridges[0], 39, True, SIZE, SIZE, seg_a, take_b)
        br_b = _write_bridge_entry(self.folder, tl, tl.bridges[0], plan_b, seg_a, None, self.bridge_known, manifest)
        manifest["bridges"] = [br_b]
        store.write_manifest(self.folder, manifest)

        # Call 2 on the same closure must allocate a fresh TakeIndex and see the newly archived take.
        with mock.patch.object(takes, "saved_takes", wraps=takes.saved_takes) as spy_scan:
            second_result = resolve_fn(self.folder, manifest)
        self.assertEqual(spy_scan.call_count, 1)
        self.assertEqual([entry["box"] for entry in second_result], ["b"])

    def test_early_returns_do_not_instantiate_take_index(self):
        tl, manifest, seg_a, take_b, _take_c = self._build_pinned_multi_bridge_sequence()
        tl_no_bridges = rules.parse(json.dumps(document(
            [box("a", 90, "First.", cut=True)],
        )))
        br_entry = manifest["bridges"][0]
        wanted_mismatch = {**bridges.key(tl, tl.bridges[0], self.bridge_known), "layout": "mismatch"}

        with mock.patch.object(stacks, "TakeIndex", wraps=stacks.TakeIndex) as spy_ctor:
            bridges.splice(tl, self.bridge_known, folder=self.folder, manifest=None)
            bridges.splice(tl_no_bridges, self.bridge_known, folder=self.folder, manifest=manifest)
            bridges.spliced(self.folder, manifest, {}, timeline=None)
            why = bridges.reason(
                self.folder, br_entry, wanted_mismatch, seg_a, take_b,
                timeline=tl, manifest=manifest,
            )

        self.assertEqual(spy_ctor.call_count, 0, "early returns must not instantiate TakeIndex")
        self.assertEqual(why, "its prompt, length or seed changed")

    def test_empty_folder_keeps_take_index_none(self):
        tl = rules.parse(json.dumps(document(
            [box("a", 90, "First.", cut=True), box("b", 90, "Second.", cut=True)],
            bridges=[{"before": "b", "frames": 29, "seed": 7, "prompt": "Bridge."}],
        )))
        keys = bridges.splice(tl, self.bridge_known, folder=None, manifest=None)
        self.assertIn("b", keys)
        found = bridges.states("", tl, {"segments": [], "bridges": []}, set(), self.bridge_known)
        self.assertEqual(found[0].status, "waiting")


if __name__ == "__main__":
    unittest.main()
