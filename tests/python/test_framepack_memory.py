"""Unit and ComfyUI CPU integration tests for FramePack multi-scale hierarchical visual memory."""

from __future__ import annotations

import io
import json
import os
import tempfile
import unittest
from unittest import mock
import zipfile

import jsonschema
import torch
from PIL import Image
from safetensors.torch import save_file

from h3_continuity import (
    conditioning,
    framepack_memory as fp,
    still_continuity,
    store,
    timeline as rules,
    timing,
    visual_memory,
)
from h3_continuity.timeline_api import contracts
from tests.continuity_support import enable_comfy_cpu
from tests.python.helpers import box, document, parse


def _ensure_comfy_env() -> bool:
    if "COMFY_ROOT" not in os.environ:
        portable = r"D:\Projects\ComfyUI_windows_portable\ComfyUI"
        if os.path.isfile(os.path.join(portable, "main.py")):
            os.environ["COMFY_ROOT"] = portable
    if not os.environ.get("COMFY_ROOT"):
        return False
    enable_comfy_cpu()
    return True


def _structured_latent(
    t: int,
    h: int,
    w: int,
    *,
    angle: str = "frontal",
    seed: int = 0,
    mean_shift: float = 0.0,
    std_scale: float = 1.0,
    dtype: torch.dtype = torch.float32,
) -> torch.Tensor:
    """Create a deterministic 24-ch H3 video latent with distinct spatial-chromatic camera layouts."""
    gen = torch.Generator("cpu").manual_seed(seed)
    base = torch.randn(1, 24, t, h, w, generator=gen, dtype=torch.float32) * 0.15
    yy = torch.linspace(-1.0, 1.0, h, dtype=torch.float32).view(1, 1, 1, h, 1).expand(1, 1, t, h, w)
    xx = torch.linspace(-1.0, 1.0, w, dtype=torch.float32).view(1, 1, 1, 1, w).expand(1, 1, t, h, w)

    pattern = torch.zeros(1, 24, t, h, w, dtype=torch.float32)
    if angle == "frontal":
        pattern[:, 1:2] = 1.4 * xx
        pattern[:, 2:3] = 0.9 * yy
        pattern[:, 9:10] = 0.6 * xx
    elif angle == "reverse_left":
        pattern[:, 1:2] = -1.5 * xx
        pattern[:, 3:4] = 1.8 * xx
        pattern[:, 9:10] = -0.8 * xx
    elif angle == "wide_overhead":
        pattern[:, 2:3] = -1.7 * yy
        pattern[:, 6:7] = 1.6 * (xx * yy)
        pattern[:, 9:10] = 1.1 * yy
    elif angle == "closeup_center":
        radial = 1.0 - 1.5 * (xx.square() + yy.square())
        pattern[:, 3:4] = -1.6 * radial
        pattern[:, 7:8] = 1.4 * radial
        pattern[:, 9:10] = 1.2 * radial
    elif angle == "cutaway_corner":
        quad = ((xx > 0.1) & (yy < -0.1)).float() * 2.0 - 0.5
        pattern[:, 2:3] = 1.9 * quad
        pattern[:, 13:14] = -1.7 * quad
        pattern[:, 19:20] = 1.3 * quad

    z = (base + pattern) * float(std_scale) + float(mean_shift)
    return z.to(dtype=dtype)


class _DummyClip:
    def __init__(self):
        self.last_prompt = None
        self.last_items = None

    def tokenize(self, prompt, minimax_ref_items=None, images=None):
        self.last_prompt = prompt
        self.last_items = list(minimax_ref_items or [])
        return {"tokens": len(self.last_items)}

    def encode_from_tokens_scheduled(self, tokens):
        return [[torch.zeros(1, 16, 64), {"minimax_token_tags": torch.ones(16, dtype=torch.long)}]]


class _DummyVae:
    def decode(self, z: torch.Tensor) -> torch.Tensor:
        # [1, 24, T, H, W] -> [T, H*16, W*16, 3]
        t, h, w = int(z.shape[2]), int(z.shape[3]), int(z.shape[4])
        return torch.full((t, h * 16, w * 16, 3), 0.5, dtype=torch.float32)


class TestFramePackO1TokenBudgetAndPackedLayout(unittest.TestCase):
    """Verify O(1) bounded DiT patch-token count across 5, 15, and 40-clip histories."""

    def test_o1_bounded_dit_tokens_across_5_15_and_40_clip_histories(self):
        angles = ("frontal", "reverse_left", "wide_overhead", "closeup_center", "cutaway_corner")
        lat_h, lat_w = 48, 84  # 768x1344 canvas -> 1008 DiT tokens per full frame
        full_frame = fp.full_frame_patch_tokens(lat_h, lat_w)
        self.assertEqual(full_frame, 24 * 42)

        totals: dict[int, int] = {}
        for history_len in (5, 15, 40):
            history = [
                fp.FramePackCandidate(
                    clip_index=i,
                    latent=_structured_latent(
                        7,
                        lat_h,
                        lat_w,
                        angle=angles[i % len(angles)],
                        seed=100 + i,
                        mean_shift=-0.015 * i,
                        std_scale=1.0 + 0.01 * i,
                    ),
                    entities=frozenset({f"e{(i % 3) + 1}"}),
                )
                for i in range(history_len)
            ]
            pyramid = fp.build_framepack_pyramid(
                history,
                is_cut=True,
                target_entities={"e1", "e2"},
                max_full_frame_tokens=6.0,
                max_tier1_landmarks=6,
            )
            self.assertLessEqual(pyramid.total_dit_tokens, pyramid.budget_dit_tokens)
            self.assertEqual(pyramid.budget_dit_tokens, 6 * full_frame)
            self.assertEqual(pyramid.tier_counts[0], 1)
            self.assertEqual(pyramid.tier_counts[2], 1)
            self.assertLessEqual(pyramid.tier_counts[1], 6)
            totals[history_len] = pyramid.total_dit_tokens

        # Exact O(1) saturation: 40-clip history uses zero extra tokens beyond 15-clip history!
        self.assertEqual(totals[15], totals[40])
        # Tier 0 (1.0 FFE) + 6 Tier-1 landmarks at H/2xW/2 (6 * 0.25 = 1.5 FFE) + Tier 2 (2.0 FFE) = 4.5 FFE
        self.assertEqual(totals[40], int(4.5 * full_frame))

    def test_tight_budget_steps_tier0_down_to_half_res_within_budget(self):
        lat_h, lat_w = 48, 84
        history = [
            _structured_latent(7, lat_h, lat_w, angle="frontal", seed=i)
            for i in range(12)
        ]
        pyramid = fp.build_framepack_pyramid(
            history,
            is_cut=True,
            max_full_frame_tokens=2.5,
            max_tier1_landmarks=4,
        )
        self.assertLessEqual(pyramid.total_dit_tokens, pyramid.budget_dit_tokens)
        # Tier 0 stepped down to H/2 x W/2 (24 x 42) so Tier 0 + Tier 1 + Tier 2 fits inside 2.5 FFE.
        tier0_blk = pyramid.blocks[0]
        self.assertEqual((tier0_blk["latent_h"], tier0_blk["latent_w"]), (24, 42))
        self.assertGreaterEqual(pyramid.tier_counts[1], 1)

    def test_real_comfy_packed_layout_and_patchify_across_5_15_40_clips(self):
        if not _ensure_comfy_env():
            self.skipTest("COMFY_ROOT not available")
        from comfy.ldm.minimax.model import PackedLayout, patchify_video

        text_len, target_t, lat_h, lat_w, audio_t = 128, 22, 48, 84, 125
        target_video_rows = fp.dit_patch_tokens(target_t, lat_h, lat_w)
        base_seq_without_refs = text_len + audio_t * 2 + target_video_rows

        seq_lens: dict[int, int] = {}
        for history_len in (5, 15, 40):
            history = [
                _structured_latent(7, lat_h, lat_w, angle=("frontal" if i % 2 == 0 else "reverse_left"), seed=i)
                for i in range(history_len)
            ]
            pyramid = fp.build_framepack_pyramid(history, is_cut=True, max_full_frame_tokens=6.0)
            layout = PackedLayout(text_len, target_t, lat_h, lat_w, audio_t, refs=pyramid.blocks)

            cond_rows = torch.cat([patchify_video(z.float(), fp.PATCH_SIZE) for z in pyramid.latents], dim=0)
            expected_cond_rows = int((~layout.img_update).sum().item())
            self.assertEqual(cond_rows.shape[0], expected_cond_rows)
            self.assertEqual(cond_rows.shape[0], pyramid.total_dit_tokens)
            self.assertEqual(cond_rows.shape[1], 24 * 1 * 2 * 2)
            self.assertLessEqual(layout.seq_len, base_seq_without_refs + pyramid.budget_dit_tokens)
            seq_lens[history_len] = layout.seq_len

        self.assertEqual(seq_lens[15], seq_lens[40])


class TestPatchSizeEvenSpatialDivisibility(unittest.TestCase):
    """Verify exact patch_size=(1, 2, 2) even (latent_h, latent_w) divisibility across odd/even sizes."""

    def test_odd_and_even_latent_sizes_80x144_45x80_34x60(self):
        cases = [
            # (raw_h, raw_w, expected_1x, expected_2x)
            (80, 144, (80, 144), (40, 72)),
            (45, 80, (46, 80), (22, 40)),   # 45 is odd at 1x!
            (34, 60, (34, 60), (16, 30)),   # 34 // 2 = 17 would be odd without snapping to 16!
            (33, 59, (34, 60), (16, 28)),
            (3, 5, (4, 6), (2, 2)),
        ]
        has_comfy = _ensure_comfy_env()
        if has_comfy:
            from comfy.ldm.minimax.model import PackedLayout, patchify_video

        for raw_h, raw_w, exp_1x, exp_2x in cases:
            with self.subTest(size=f"{raw_h}x{raw_w}"):
                self.assertEqual(fp.even_spatial_dims(raw_h, raw_w, scale=1), exp_1x)
                self.assertEqual(fp.even_spatial_dims(raw_h, raw_w, scale=2), exp_2x)
                h4, w4 = fp.even_spatial_dims(raw_h, raw_w, scale=4)
                self.assertEqual(h4 % 2, 0)
                self.assertEqual(w4 % 2, 0)

                history = [
                    _structured_latent(7, raw_h, raw_w, angle=ang, seed=idx)
                    for idx, ang in enumerate(("frontal", "reverse_left", "wide_overhead", "closeup_center", "frontal"))
                ]
                pyramid = fp.build_framepack_pyramid(history, is_cut=True)
                self.assertLessEqual(pyramid.total_dit_tokens, pyramid.budget_dit_tokens)

                for blk in pyramid.blocks:
                    lh, lw, lt = blk["latent_h"], blk["latent_w"], blk["latent_t"]
                    self.assertEqual(lh % 2, 0)
                    self.assertEqual(lw % 2, 0)
                    self.assertGreaterEqual(lh, 2)
                    self.assertGreaterEqual(lw, 2)
                    self.assertEqual(tuple(blk["latent"].shape), (1, 24, lt, lh, lw))
                    if blk["framepack_tier"] == 1:
                        self.assertEqual((lh, lw), exp_2x)
                        if raw_h >= 4 and raw_w >= 4:
                            self.assertLessEqual(
                                fp.dit_patch_tokens(1, lh, lw),
                                fp.full_frame_patch_tokens(raw_h, raw_w) // 4,
                            )
                    else:
                        self.assertEqual((lh, lw), exp_1x)

                if has_comfy:
                    pad_h, pad_w = exp_1x
                    layout = PackedLayout(64, 12, pad_h, pad_w, 60, refs=pyramid.blocks)
                    rows = [patchify_video(z.float(), fp.PATCH_SIZE) for z in pyramid.latents]
                    self.assertEqual(sum(r.shape[0] for r in rows), int((~layout.img_update).sum().item()))


class TestNoveltyEntityCoverageAndRecencyRanking(unittest.TestCase):
    """Verify Novelty + Entity Diversity + Recency ranking picks distinct angles & cast over duplicates."""

    def test_selects_distinct_angles_and_scheduled_entities_over_near_duplicates(self):
        lat_h, lat_w = 32, 48
        root = _structured_latent(2, lat_h, lat_w, angle="frontal", seed=1)
        pred = _structured_latent(2, lat_h, lat_w, angle="frontal", seed=1)  # identical framing to root

        candidates: list[fp.FramePackCandidate] = []
        distinct_expected = {3, 7, 12, 16}
        for clip_idx in range(1, 20):
            if clip_idx == 3:
                lat = _structured_latent(2, lat_h, lat_w, angle="reverse_left", seed=30)
                ents = frozenset({"e1"})
            elif clip_idx == 7:
                lat = _structured_latent(2, lat_h, lat_w, angle="wide_overhead", seed=70)
                ents = frozenset({"e1"})
            elif clip_idx == 12:
                # Same frontal camera, but introduces target character e2 ("Jett") not seen elsewhere!
                lat = _structured_latent(2, lat_h, lat_w, angle="frontal", seed=1)
                ents = frozenset({"e1", "e2"})
            elif clip_idx == 16:
                lat = _structured_latent(2, lat_h, lat_w, angle="closeup_center", seed=160)
                ents = frozenset({"e3"})
            else:
                # Near-duplicate consecutive frontal shots (with drift that must NOT trick novelty!)
                lat = _structured_latent(
                    2, lat_h, lat_w, angle="frontal", seed=1, mean_shift=-0.25 * (clip_idx / 20.0), std_scale=1.3
                )
                ents = frozenset({"e1"})
            candidates.append(fp.FramePackCandidate(clip_index=clip_idx, latent=lat, entities=ents))

        seed_sigs = [fp.rgb8_signature(root), fp.rgb8_signature(pred, root=root)]
        chosen = fp.select_tier1_landmarks(
            candidates,
            target_index=21,
            max_landmarks=4,
            root_latent=root,
            seed_signatures=seed_sigs,
            covered_entities={"e1"},
            target_entities={"e1", "e2"},
        )
        chosen_indices = [c.clip_index for c in chosen]
        self.assertEqual(chosen_indices, sorted(distinct_expected))

    def test_recency_tiebreaker_prefers_fresher_landmark_among_equal_novelty(self):
        lat_h, lat_w = 24, 36
        root = _structured_latent(1, lat_h, lat_w, angle="frontal", seed=10)
        # Two identical reverse-angle shots at clip 2 (old) and clip 14 (recent)
        rev = _structured_latent(1, lat_h, lat_w, angle="reverse_left", seed=20)
        c_old = fp.FramePackCandidate(clip_index=2, latent=rev.clone(), entities=frozenset({"e1"}))
        c_recent = fp.FramePackCandidate(clip_index=14, latent=rev.clone(), entities=frozenset({"e1"}))

        chosen = fp.select_tier1_landmarks(
            [c_old, c_recent],
            target_index=16,
            max_landmarks=1,
            root_latent=root,
            seed_signatures=[fp.rgb8_signature(root)],
            covered_entities={"e1"},
            target_entities={"e1"},
        )
        self.assertEqual(len(chosen), 1)
        self.assertEqual(chosen[0].clip_index, 14)


class TestPhase0RootStabilization(unittest.TestCase):
    """Verify Tier-1 Phase-0 per-channel mean/std stabilization against Tier-0 root."""

    def test_phase0_stabilization_strips_channel_drift_and_preserves_structure_and_dtype(self):
        gen = torch.Generator("cpu").manual_seed(42)
        # Root has 7 tokens: Phase 0 at t=0, 5 (low std ~0.4) and Phase 1 at t=1..4, 6 (higher std ~1.5).
        root = torch.randn(1, 24, 7, 34, 60, generator=gen, dtype=torch.float32) * 0.4 + 0.15
        for t_idx in (1, 2, 3, 4, 6):
            root[:, :, t_idx] = root[:, :, t_idx] * 3.8 - 0.9  # Phase-1 tokens have very different stats

        # Mid-chain landmark Phase-0 token has severe channel-wise tint burn + 1.65x contrast inflation.
        raw_lm = _structured_latent(1, 34, 60, angle="reverse_left", seed=99)
        channel_tint = torch.linspace(-0.6, 0.7, 24, dtype=torch.float32).view(1, 24, 1, 1, 1)
        drifted_lm = raw_lm * 1.65 + channel_tint

        stabilized = fp.stabilize_phase0_to_root(drifted_lm, root, strength=1.0)
        root_p0 = root[:, :, [0, 5]]
        exp_mean = root_p0.mean(dim=(2, 3, 4), keepdim=True)
        exp_std = (root_p0 - exp_mean).std(dim=(2, 3, 4), unbiased=False, keepdim=True)

        got_mean = stabilized.mean(dim=(2, 3, 4), keepdim=True)
        got_std = (stabilized - got_mean).std(dim=(2, 3, 4), unbiased=False, keepdim=True)
        self.assertLess(float((got_mean - exp_mean).abs().max().item()), 1e-4)
        self.assertLess(float((got_std - exp_std).abs().max().item()), 1e-4)

        # Normalized spatial correlation must remain ~1.0 (zero geometry distortion).
        a = (drifted_lm - drifted_lm.mean(dim=(2, 3, 4), keepdim=True)).flatten()
        b = (stabilized - got_mean).flatten()
        # Check per-channel spatial correlation is 1.0
        for ch in range(24):
            ca = (drifted_lm[0, ch] - drifted_lm[0, ch].mean()).flatten()
            cb = (stabilized[0, ch] - stabilized[0, ch].mean()).flatten()
            cos = float(torch.dot(ca, cb) / (ca.norm() * cb.norm()))
            self.assertGreater(cos, 0.9999)

        # Preserves fp16 and bf16 dtypes.
        for dt in (torch.float16, torch.bfloat16):
            out_dt = fp.stabilize_phase0_to_root(drifted_lm.to(dt), root.to(dt), strength=1.0)
            self.assertEqual(out_dt.dtype, dt)

    def test_extract_phase0_token_snaps_forward_past_carried_context(self):
        # Token index equals its channel value so we can verify exact snapped token selection.
        vid = torch.arange(20, dtype=torch.float32).view(1, 1, 20, 1, 1).expand(1, 24, 20, 4, 4).clone()
        # token_offset=0 -> 0; token_offset=5 -> 5
        self.assertEqual(float(fp.extract_phase0_token(vid, 0)[0, 0, 0, 0, 0].item()), 0.0)
        self.assertEqual(float(fp.extract_phase0_token(vid, 5)[0, 0, 0, 0, 0].item()), 5.0)
        # token_offset=12 (after 39f carry = tokens 0..11) MUST snap forward to 15, never backward to carried token 10!
        self.assertEqual(float(fp.extract_phase0_token(vid, 12)[0, 0, 0, 0, 0].item()), 15.0)
        # token_offset=7 (after 22f carry = tokens 0..6) MUST snap forward to 10, never backward to carried token 5!
        self.assertEqual(float(fp.extract_phase0_token(vid, 7)[0, 0, 0, 0, 0].item()), 10.0)
        # Fallback when clip ends before the next Phase-0 cycle (e.g. total_t=14, token_offset=12 -> last Phase-0=10).
        short_vid = vid[:, :, :14].clone()
        self.assertEqual(float(fp.extract_phase0_token(short_vid, 12)[0, 0, 0, 0, 0].item()), 10.0)


class TestInvertedMilestonePlanner(unittest.TestCase):
    """Verify periodic 1, 1+K, 1+2K... milestone anchoring and bidirectional last_frame guides."""

    def test_periodic_milestones_and_bidirectional_last_frame_guides(self):
        # 10-clip continuous scene (Clips 1..10, stride K=4 -> Box 1 root, Box 5 (1+4), Box 9 (1+8), Box 10 span_end)
        boxes = [
            box("b1", 85, prompt="Opening room.", cut=True, new_scene=True),
            *[box(f"b{i}", 85, prompt=f"Continuation {i}.", cut=False) for i in range(2, 11)],
        ]
        tl = parse(boxes)
        specs = fp.plan_inverted_milestones(tl, stride=4, context=39, include_span_end=True)

        numbers_and_roles = [(s.milestone_box_number, s.role) for s in specs]
        self.assertEqual(
            numbers_and_roles,
            [(1, "scene_root"), (5, "inverted_milestone"), (9, "inverted_milestone"), (10, "span_end")],
        )

        # Milestone at Box 5 (index 4) continues from Box 4 (index 3):
        # Pinning Box 5's `first` still (frame 0) guides Box 4's `last_frame` at `carried_3 + frames_3 - 1`!
        m5 = specs[1]
        self.assertEqual(m5.still_target, {"box": "b5", "target": {"kind": "first"}, "frame": 0})
        self.assertIsNotNone(m5.last_frame_guide)
        assert m5.last_frame_guide is not None
        self.assertEqual(m5.last_frame_guide["guided_box_index"], 3)
        self.assertEqual(m5.last_frame_guide["guided_box_id"], "b4")
        self.assertEqual(m5.last_frame_guide["endpoint"], "last_frame")

        f3, c3 = rules.box_length(tl, 3, 39)
        self.assertEqual(m5.last_frame_guide["resolved_frame_index"], c3 + f3 - 1)
        self.assertFalse(m5.already_guided)

        # Verify exact parity with timeline.frame_guides when Box 5's `first` preview guide is accepted!
        guide_ref = {"type": "output", "subfolder": "h3_previews", "filename": "milestone_b5.png"}
        guided_boxes = [dict(b) for b in boxes]
        guided_boxes[4] = {
            **guided_boxes[4],
            "previews": [{"target": {"kind": "first"}, "frame": 0, "guide": guide_ref, "images": []}],
        }
        tl_guided = parse(guided_boxes)
        fg_box4 = dict(rules.frame_guides(tl_guided, 3, 39))
        self.assertEqual(fg_box4.get(m5.last_frame_guide["resolved_frame_index"]), guide_ref)

        specs_guided = fp.plan_inverted_milestones(tl_guided, stride=4, context=39)
        self.assertTrue(specs_guided[1].already_guided)

    def test_milestone_planner_resets_across_new_scene_boundaries(self):
        boxes = [
            box("s1_1", 73, cut=True, new_scene=True),
            box("s1_2", 73, cut=False),
            box("s1_3", 73, cut=False),
            box("s1_4", 73, cut=False),
            box("s2_1", 73, cut=True, new_scene=True),
            box("s2_2", 73, cut=False),
            box("s2_3", 73, cut=False),
            box("s2_4", 73, cut=False),
        ]
        specs = fp.plan_inverted_milestones(document(boxes), stride=3, context=39, include_span_end=False)
        summary = [(s.milestone_box_id, s.scene_root_box_id, s.role) for s in specs]
        self.assertEqual(
            summary,
            [
                ("s1_1", "s1_1", "scene_root"),
                ("s1_4", "s1_1", "inverted_milestone"),
                ("s2_1", "s2_1", "scene_root"),
                ("s2_4", "s2_1", "inverted_milestone"),
            ],
        )


class TestTimelineVisualMemoryAndConditioningIntegration(unittest.TestCase):
    """End-to-end integration tests for memory='framepack' across Timeline, API, visual_memory & conditioning."""

    def _write_segment(
        self,
        folder: str,
        index_1based: int,
        box_id: str,
        frames: int,
        latent: torch.Tensor,
        *,
        context_frames: int = 0,
        px_w: int = 640,
        px_h: int = 384,
    ) -> dict:
        stem = store.stem(index_1based)
        entry = {
            "index": index_1based,
            "stem": stem,
            "frames": frames,
            "context_frames": context_frames,
            "latent_width": px_w,
            "latent_height": px_h,
            "created": f"2026-12-25T12:00:{index_1based:02d}Z",
            "timeline": {"box": box_id, "layout": f"lay_{box_id}"},
        }
        audio = torch.zeros(1, 32, 2, max(4, round(frames / 24.0 * 40)))
        save_file(
            {"video": latent.contiguous(), "audio": audio},
            os.path.join(folder, f"{stem}.safetensors"),
            metadata={"h3c": json.dumps(entry)},
        )
        # Save cached 17f-grid keyframes via `store.save_memory_frames` to exercise load_pixels 4x area downsampling.
        raw_frames = torch.full((frames, px_h, px_w, 3), 0.5, dtype=torch.float32)
        store.save_memory_frames(folder, entry, raw_frames)
        return entry

    def test_api_contract_and_timeline_parse_accept_framepack_and_preserve_existing_modes(self):
        doc = document([
            box("b1", 73, prompt="Scene root.", cut=True, new_scene=True, memory="off"),
            box("b2", 73, prompt="Shot 2.", cut=True, memory="scene"),
            box("b3", 73, prompt="Shot 3.", cut=True, memory="scene_tail"),
            box("b4", 73, prompt="Shot 4.", cut=True, memory="selected", memories=[{"box": "b1", "frame": 0}]),
            box("b5", 73, prompt="Shot 5.", cut=True, memory="cast"),
            box("b6", 73, prompt="Shot 6.", cut=True, memory="framepack"),
        ])
        contracts.validate("timeline", doc)
        tl = rules.parse(json.dumps(doc))
        self.assertEqual([b.memory for b in tl.boxes], ["off", "scene", "scene_tail", "selected", "cast", "framepack"])
        self.assertFalse(rules.replays_previous(tl, 5))
        # Existing modes keep exact legacy behavior:
        self.assertTrue(rules.replays_previous(tl, 1))
        self.assertFalse(rules.replays_previous(tl, 2))

    def test_end_to_end_records_load_pixels_conditioning_and_multi_scene_return(self):
        px_w, px_h = 640, 384  # latent: 24 x 40 -> Tier 1: 12 x 20
        lat_h, lat_w = px_h // 16, px_w // 16
        angles = ("frontal", "reverse_left", "wide_overhead", "closeup_center", "cutaway_corner")

        bible = {
            "version": 1,
            "entities": [
                {"id": "e1", "name": "Kira", "kind": "character", "description": "Lead.", "pictures": [], "looks": []},
                {"id": "e2", "name": "Jett", "kind": "character", "description": "Pilot.", "pictures": [], "looks": []},
                {"id": "e3", "name": "Bridge Deck", "kind": "place", "description": "Command room.", "pictures": [], "looks": []},
                {"id": "e4", "name": "Engine Bay", "kind": "place", "description": "Reactor.", "pictures": [], "looks": []},
            ],
        }
        boxes = []
        # Scene A (Bridge Deck): 10 clips
        for i in range(10):
            ents = ["e1", "e2"] if i == 4 else ["e1"]
            boxes.append(
                box(
                    f"a{i + 1}",
                    56,  # 17*3 + 5 = 56f -> 17 tokens
                    prompt=f"Bridge shot {i + 1}.",
                    cut=(i == 0 or i % 2 == 1),
                    new_scene=(i == 0),
                    memory="off" if i == 0 else "framepack",
                    schedule={"entities": ents, "place": "e3"},
                )
            )
        # Target Clip 11: Same-scene cut in Scene A with memory='framepack' needing e1 & e2
        boxes.append(
            box(
                "a11",
                56,
                prompt="[Shot 1] Wide two-shot on the bridge.",
                cut=True,
                new_scene=False,
                memory="framepack",
                schedule={"entities": ["e1", "e2"], "place": "e3"},
            )
        )
        # Scene B (Engine Bay): Clip 12
        boxes.append(
            box(
                "b1",
                56,
                prompt="Engine bay sparks.",
                cut=True,
                new_scene=True,
                memory="off",
                schedule={"entities": ["e1"], "place": "e4"},
            )
        )
        # Scene A Return (Bridge Deck): Clip 13 (`cut=True, new_scene=True`, returning to `e3`!)
        boxes.append(
            box(
                "a_return",
                56,
                prompt="[Shot 1] Returning to the bridge deck.",
                cut=True,
                new_scene=True,
                memory="framepack",
                schedule={"entities": ["e1", "e2"], "place": "e3"},
            )
        )

        tl = parse(boxes, bible=bible)

        with tempfile.TemporaryDirectory() as tmp:
            entries = {}
            for i in range(12):
                lat = _structured_latent(
                    17,
                    lat_h,
                    lat_w,
                    angle=angles[i % len(angles)],
                    seed=500 + i,
                    mean_shift=-0.04 * i,
                    std_scale=1.0 + 0.03 * i,
                )
                entries[i + 1] = self._write_segment(
                    tmp, i + 1, tl.boxes[i].id, 56, lat, context_frames=0, px_w=px_w, px_h=px_h
                )

            # 1) Same-scene cut Clip 11 (index 10)
            recs = visual_memory.records(tl, 10, tmp, entries, lambda idx, e: True, width=px_w, height=px_h)
            self.assertGreaterEqual(len(recs), 4)
            tiers = [r["framepack_tier"] for r in recs]
            self.assertEqual(tiers[0], 0)
            self.assertEqual(tiers[-1], 2)
            self.assertTrue(all(t == 1 for t in tiers[1:-1]))
            # Character e2 (only in a5 -> index 5) must be captured in Tier-1 landmarks!
            remembered_boxes = {r["box"] for r in recs}
            self.assertIn("a1", remembered_boxes)
            self.assertIn("a5", remembered_boxes)
            self.assertIn("a10", remembered_boxes)

            windows = visual_memory.load(tmp, entries, recs, width=px_w, height=px_h)
            self.assertEqual(len(windows), len(recs))
            self.assertEqual(tuple(windows[0].shape), (1, 24, 1, 24, 40))   # Tier 0: 1x Phase-0
            self.assertEqual(tuple(windows[1].shape), (1, 24, 1, 12, 20))   # Tier 1: H/2 x W/2 Phase-0
            self.assertEqual(tuple(windows[-1].shape), (1, 24, 2, 24, 40))  # Tier 2: 1x 5f tail

            pixels = visual_memory.load_pixels(tmp, entries, recs)
            self.assertTrue(all(p is not None for p in pixels), "Every Tier 0/1/2 cut record must hit _mem.zip without VAE decode")
            assert pixels[0] is not None and pixels[1] is not None and pixels[-1] is not None
            # Tier 0 & Tier 2 keep full 384x640 (1 keyframe each); Tier 1 is area-downsampled 2x per axis to 192x320!
            self.assertEqual(tuple(pixels[0][0].shape), (1, px_h, px_w, 3))
            self.assertEqual(tuple(pixels[1][0].shape), (1, px_h // 2, px_w // 2, 3))
            self.assertEqual(tuple(pixels[-1][0].shape), (1, px_h, px_w, 3))

            dummy_clip = _DummyClip()
            dummy_vae = _DummyVae()
            wrapped_clip, mem_blocks = conditioning.memory_references(
                dummy_clip, dummy_vae, windows,
                memory_frames=[r.get("frames") for r in recs],
                memory_pixels=pixels,
            )
            self.assertEqual(len(mem_blocks), len(recs))
            self.assertEqual((mem_blocks[0]["latent_t"], mem_blocks[0]["latent_h"], mem_blocks[0]["latent_w"]), (1, 24, 40))
            self.assertEqual((mem_blocks[1]["latent_t"], mem_blocks[1]["latent_h"], mem_blocks[1]["latent_w"]), (1, 12, 20))
            self.assertEqual((mem_blocks[-1]["latent_t"], mem_blocks[-1]["latent_h"], mem_blocks[-1]["latent_w"]), (2, 24, 40))
            self.assertTrue(all(b["h3c_memory"] for b in mem_blocks))

            plan11 = rules.plan_box(tl, 10, 39, True, px_w, px_h, "match", {}, {})
            compiled_prompt = visual_memory.box_prompt(tl, 10, 39, plan11, recs)
            self.assertIn("<Video 1> is an earlier moment of this film", compiled_prompt)
            wrapped_clip.tokenize(compiled_prompt)
            self.assertEqual(len(dummy_clip.last_items), len(recs))

            # 2) Multi-scene return Clip 13 (`a_return`, index 12, new_scene=True returning to `p1`):
            # Must anchor Tier 0 back to `a1` (Scene A canonical root) and NEVER pull `b1` (Scene B Engine Bay)!
            ret_recs = visual_memory.records(tl, 12, tmp, entries, lambda idx, e: True, width=px_w, height=px_h)
            self.assertGreaterEqual(len(ret_recs), 2)
            self.assertEqual(ret_recs[0]["box"], "a1")
            self.assertEqual(ret_recs[0]["framepack_tier"], 0)
            self.assertNotIn("b1", {r["box"] for r in ret_recs})

            # 3) Continuation clip (`a3`, index 2, `cut=False`, predecessor `a2` has 56f > 39f context -> pre-carry Tier 2!)
            cont_recs = visual_memory.records(tl, 2, tmp, entries, lambda idx, e: True, width=px_w, height=px_h)
            self.assertEqual([r["framepack_tier"] for r in cont_recs], [0, 2])
            self.assertNotIn("frames", cont_recs[-1])
            cont_pixels = visual_memory.load_pixels(tmp, entries, cont_recs)
            self.assertTrue(
                all(p is not None for p in cont_pixels),
                "Continuation pre-carry Tier-2 record must hit _mem.zip cache without VAE decode",
            )
            plan3 = rules.plan_box(tl, 2, 39, True, px_w, px_h, "match", {}, {})
            cont_prompt = visual_memory.box_prompt(tl, 2, 39, plan3, cont_recs)
            self.assertIn("without re-introducing exited people or resetting the outgoing camera framing", cont_prompt)

            # 4) Selective / planned render resilience: unrendered or outdated non-dependency clips in `pool_specs`
            # must NOT crash `build_records`, while missing required `plan_sources` dependencies still raise ValueError,
            # and `potential_sources` covers the entire candidate pool for `H3C_Timeline.fingerprint_inputs`!
            pot_10 = fp.potential_sources(tl, 10)
            self.assertEqual(pot_10, list(range(10)))
            req_10 = {src for src, _, _ in fp.plan_sources(tl, 10)}
            non_req = sorted(set(range(10)) - req_10)
            self.assertGreaterEqual(len(non_req), 2)

            partial_entries = {k: v for k, v in entries.items() if (k - 1) not in non_req}
            partial_recs = visual_memory.records(
                tl, 10, tmp, partial_entries, lambda idx, e: idx not in non_req, width=px_w, height=px_h
            )
            self.assertGreaterEqual(len(partial_recs), 4)
            self.assertTrue(all((r["index"] - 1) not in non_req for r in partial_recs))

            # Missing required Tier-0 root still strictly raises ValueError!
            missing_root_entries = {k: v for k, v in entries.items() if k != 1}
            with self.assertRaises(ValueError):
                visual_memory.records(tl, 10, tmp, missing_root_entries, lambda idx, e: True, width=px_w, height=px_h)

            # 5) LRU Phase-0 token cache keeps multi-clip status checks O(N) and invalidates on stamp change
            fp._PHASE0_TOKEN_CACHE.clear()
            with mock.patch.object(store, "load_video_window", wraps=store.load_video_window) as spy_load:
                for check_idx in range(1, 11):
                    visual_memory.records(tl, check_idx, tmp, entries, lambda idx, e: True, width=px_w, height=px_h)
                # Across 10 target clips inspecting up to 10 earlier segments each, each unique (segment, start_tok)
                # is loaded from disk at most once (<= 3 Phase-0 offsets * N, far below O(N^2) uncached reads!).
                self.assertLessEqual(spy_load.call_count, 24)
                before_calls = spy_load.call_count
                # Repeated status poll with unchanged files performs ZERO disk safetensors reads!
                for check_idx in range(1, 11):
                    visual_memory.records(tl, check_idx, tmp, entries, lambda idx, e: True, width=px_w, height=px_h)
                self.assertEqual(spy_load.call_count, before_calls)

            # 6) H3C_Timeline.fingerprint_inputs tracks all `potential_sources` (including opportunistic clips
            # outside `plan_sources`) so rendering/re-rendering a non-required candidate invalidates node cache!
            if _ensure_comfy_env():
                from h3_continuity import nodes as continuity_nodes, timeline_node

                seq_root = os.path.dirname(tmp)
                seq_name = os.path.basename(tmp)
                store.write_manifest(
                    tmp,
                    {"version": 1, "name": seq_name, "segments": list(entries.values()), "takes": []},
                )
                tl_json = json.dumps(document(boxes, bible=bible))
                opp_clip_0based = non_req[0]  # Not in plan_sources(tl, 10), only in potential_sources!
                with mock.patch.object(continuity_nodes, "sequences_root", return_value=seq_root):
                    fp_before = timeline_node.H3C_Timeline.fingerprint_inputs(seq_name, timeline=tl_json)
                    # Re-write opportunistic clip with a different latent size/mtime so its latent_stamp changes
                    extra_lat = _structured_latent(22, lat_h, lat_w, angle="cutaway_corner", seed=999)
                    entries[opp_clip_0based + 1] = self._write_segment(
                        tmp, opp_clip_0based + 1, tl.boxes[opp_clip_0based].id, 73, extra_lat, px_w=px_w, px_h=px_h
                    )
                    fp_after = timeline_node.H3C_Timeline.fingerprint_inputs(seq_name, timeline=tl_json)
                self.assertNotEqual(fp_before, fp_after)

            # 7) Still continuity resolves cleanly for `memory="framepack"`
            still_plan = still_continuity.resolve(tl, 10, {"kind": "first"}, folder=tmp)
            self.assertEqual(still_plan["mode"], "framepack")


if __name__ == "__main__":
    unittest.main()
