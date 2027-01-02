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


class _FramePackEditFakeVAE:
    """Deterministic fake VAE that encodes mean RGB into channels 0..2 and decodes channel 2 back to luma."""

    def __init__(self):
        self.encode_calls = 0
        self.decode_calls = 0
        self.encoded_batches: list[torch.Tensor] = []

    def encode(self, frames_t: torch.Tensor) -> torch.Tensor:
        self.encode_calls += 1
        self.encoded_batches.append(frames_t.detach().clone())
        n = int(frames_t.shape[0])
        h = max(2, int(frames_t.shape[1]) // 16)
        w = max(2, int(frames_t.shape[2]) // 16)
        tokens = timing.tokens_for_frames(n)
        out = torch.zeros((1, 24, tokens, h, w), dtype=torch.float32)
        mean_rgb = frames_t.mean(dim=(0, 1, 2))
        out[:, 0] = mean_rgb[0]
        out[:, 1] = mean_rgb[1]
        out[:, 2] = mean_rgb[2]
        out[:, 3] = float(frames_t[0].mean())
        out[:, 4] = float(frames_t[-1].mean())
        return out

    def decode(self, latents: torch.Tensor) -> torch.Tensor:
        self.decode_calls += 1
        tokens = int(latents.shape[2])
        n_frames = timing.frames_for_tokens(tokens)
        h = int(latents.shape[3]) * 16
        w = int(latents.shape[4]) * 16
        out = torch.zeros((n_frames, h, w, 3), dtype=torch.float32)
        for i in range(n_frames):
            t_idx = min(tokens - 1, i * tokens // max(1, n_frames))
            out[i] = float(latents[0, 2, t_idx, 0, 0])
        return out


class TestFramePackEditLoadingParity(unittest.TestCase):
    """Verify FramePack visual memory honors patches, speed, reverse, and trim with full visual_memory parity."""

    @staticmethod
    def _write_seg(
        folder: str,
        index: int,
        box_id: str,
        frames: int,
        latent: torch.Tensor,
        *,
        rgb: tuple[int, int, int] = (200, 20, 20),
        context_frames: int = 0,
        px_w: int = 64,
        px_h: int = 64,
        write_video: bool = True,
        write_mem_zip: bool = True,
        created: str | None = None,
        layout: str | None = None,
    ) -> dict:
        from h3_continuity import media

        stem = store.stem(index)
        played = max(1, frames - context_frames)
        entry = {
            "index": index,
            "stem": stem,
            "frames": frames,
            "context_frames": context_frames,
            "played": played,
            "latent_width": px_w,
            "latent_height": px_h,
            "created": created or f"2026-12-20T10:00:{index:02d}",
            "timeline": {"box": box_id, "layout": layout or f"lay_{box_id}"},
        }
        save_file(
            {"video": latent, "audio": torch.zeros(1, 32, 2, timing.ticks_for_frames(frames))},
            os.path.join(folder, f"{stem}.safetensors"),
        )
        if write_video:
            vid_frames = torch.zeros((played, px_h, px_w, 3), dtype=torch.float32)
            vid_frames[..., 0] = rgb[0] / 255.0
            vid_frames[..., 1] = rgb[1] / 255.0
            vid_frames[..., 2] = rgb[2] / 255.0
            media.write_segment_video(os.path.join(folder, f"{stem}.mp4"), vid_frames, fps=24.0, crf=0)
            entry["video"] = {
                "file": f"{stem}.mp4",
                "fps": 24.0,
                "width": px_w,
                "height": px_h,
                "frames": played,
                "color_space": "sRGB",
            }
        if write_mem_zip:
            buf = io.BytesIO()
            Image.new("RGB", (px_w, px_h), rgb).save(buf, format="JPEG", quality=95)
            jpg = buf.getvalue()
            with zipfile.ZipFile(os.path.join(folder, f"{stem}_mem.zip"), "w") as zf:
                for f_idx in range(frames):
                    zf.writestr(f"{f_idx:06d}.jpg", jpg)
        return entry

    @staticmethod
    def _write_patch(
        folder: str,
        patch_id: str,
        box_id: str,
        frames: int,
        latent: torch.Tensor,
        *,
        rgb: tuple[int, int, int] = (20, 220, 30),
        origin: int = 0,
        is_full_clip: bool = True,
        latent_is_full_clip: bool = True,
        output_start_l: int = 0,
        base_take: str = "2026-12-20T10:00:02",
        created: str = "2026-12-20T10:05:00",
        px_w: int = 64,
        px_h: int = 64,
    ) -> dict:
        from h3_continuity import media

        stem = f"patch@{patch_id}"
        entry = {
            "patch": patch_id,
            "box": box_id,
            "stem": stem,
            "frames": frames,
            "context_frames": 0,
            "played": frames,
            "base_take": base_take,
            "latent_width": px_w,
            "latent_height": px_h,
            "created": created,
            "video": {
                "file": f"{stem}.mp4",
                "fps": 24.0,
                "width": px_w,
                "height": px_h,
                "frames": frames,
                "color_space": "sRGB",
            },
            "timeline": {"box": box_id, "patch": patch_id},
            "patch_window": {
                "is_full_clip": is_full_clip,
                "output_start_l": output_start_l,
                "context_frames": 0,
            },
        }
        if origin:
            entry["patch_origin_frame"] = origin
        if latent_is_full_clip:
            entry["latent_is_full_clip"] = True
        save_file(
            {"video": latent, "audio": torch.zeros(1, 32, 2, timing.ticks_for_frames(frames))},
            os.path.join(folder, f"{stem}.safetensors"),
        )
        vid_frames = torch.zeros((frames, px_h, px_w, 3), dtype=torch.float32)
        vid_frames[..., 0] = rgb[0] / 255.0
        vid_frames[..., 1] = rgb[1] / 255.0
        vid_frames[..., 2] = rgb[2] / 255.0
        media.write_segment_video(os.path.join(folder, f"{stem}.mp4"), vid_frames, fps=24.0, crf=0)
        return entry

    def test_unedited_framepack_records_omit_edit_metadata_and_remain_backward_compatible(self):
        px_w, px_h = 64, 64
        lat_h, lat_w = px_h // 16, px_w // 16
        tl = parse(
            [
                box("b1", 39, prompt="Root.", cut=True, new_scene=True, memory="off"),
                box("b2", 39, prompt="Mid.", cut=True, new_scene=False, memory="framepack"),
                box("b3", 39, prompt="Prev.", cut=True, new_scene=False, memory="framepack"),
                box("b4", 22, prompt="Target.", cut=True, new_scene=False, memory="framepack"),
            ]
        )
        with tempfile.TemporaryDirectory() as folder:
            entries = {}
            for i in range(3):
                lat = _structured_latent(timing.tokens_for_frames(39), lat_h, lat_w, seed=10 + i)
                entries[i + 1] = self._write_seg(folder, i + 1, f"b{i + 1}", 39, lat, px_w=px_w, px_h=px_h)

            # Callers omitting optional manifest, take_index, timeline must continue to work identically.
            recs = visual_memory.records(tl, 3, folder, entries, lambda _i, _e: True, width=px_w, height=px_h)
            self.assertEqual([r["framepack_tier"] for r in recs], [0, 1, 2])
            for rec in recs:
                for key in ("patches", "speed", "reverse", "trim_in", "trim_end"):
                    self.assertNotIn(key, rec)
                self.assertIn("framepack_tier", rec)
                self.assertIn("spatial_scale", rec)
                self.assertIn("stabilize_to_root", rec)

            windows = visual_memory.load(folder, entries, recs, width=px_w, height=px_h)
            self.assertEqual(len(windows), 3)
            self.assertEqual(tuple(windows[0].shape), (1, 24, 1, 4, 4))
            self.assertEqual(tuple(windows[1].shape), (1, 24, 1, 2, 2))
            self.assertEqual(tuple(windows[2].shape), (1, 24, 2, 4, 4))

    def test_single_unfaded_ai_patch_uses_zero_vae_fast_path_and_updates_phase0_and_pixels(self):
        from h3_continuity import stacks

        px_w, px_h = 64, 64
        lat_h, lat_w = px_h // 16, px_w // 16
        tok_39 = timing.tokens_for_frames(39)
        patch_spec = {
            "id": "p_mid",
            "kind": "ai_chunk",
            "in_frame": 17,
            "out_frame": 39,
            "prompt": "Fixed jacket.",
            "seed": 42,
        }
        b2_dict = box("b2", 39, prompt="Mid.", cut=True, new_scene=False, memory="framepack")
        b2_dict["patches"] = [patch_spec]
        tl = parse(
            [
                box("b1", 39, prompt="Root.", cut=True, new_scene=True, memory="off"),
                b2_dict,
                box("b3", 39, prompt="Prev.", cut=True, new_scene=False, memory="framepack"),
                box("b4", 22, prompt="Target.", cut=True, new_scene=False, memory="framepack"),
            ],
            requires=["clip-edits-1"],
        )

        with tempfile.TemporaryDirectory() as folder:
            fp._PHASE0_TOKEN_CACHE.clear()
            base_lat = torch.full((1, 24, tok_39, lat_h, lat_w), 1.0, dtype=torch.float32)
            entries = {
                1: self._write_seg(folder, 1, "b1", 39, base_lat.clone(), rgb=(220, 20, 20), px_w=px_w, px_h=px_h),
                2: self._write_seg(folder, 2, "b2", 39, base_lat.clone(), rgb=(220, 20, 20), px_w=px_w, px_h=px_h),
                3: self._write_seg(folder, 3, "b3", 39, base_lat.clone(), rgb=(220, 20, 20), px_w=px_w, px_h=px_h),
            }
            # Windowed ai_chunk patch starting at frame 17 (output_start_l=17, origin=17), length 22f (7 tokens).
            patch_lat = torch.full((1, 24, timing.tokens_for_frames(22), lat_h, lat_w), 6.5, dtype=torch.float32)
            p_entry = self._write_patch(
                folder,
                "p_mid",
                "b2",
                22,
                patch_lat,
                rgb=(15, 235, 25),
                origin=17,
                is_full_clip=False,
                latent_is_full_clip=False,
                output_start_l=17,
                base_take=entries[2]["created"],
                px_w=px_w,
                px_h=px_h,
            )
            manifest = {"name": "fp_patch", "segments": list(entries.values()), "patches": [p_entry]}
            store.write_manifest(folder, manifest)

            recs = visual_memory.records(
                tl, 3, folder, entries, lambda _i, _e: True, width=px_w, height=px_h, manifest=manifest
            )
            tier1 = [r for r in recs if r["framepack_tier"] == 1]
            self.assertEqual(len(tier1), 1)
            self.assertEqual(tier1[0]["box"], "b2")
            self.assertIn("patches", tier1[0])
            self.assertEqual(len(tier1[0]["patches"]), 1)
            self.assertEqual(tier1[0]["patches"][0]["id"], "p_mid")
            self.assertIn("file_stamp", tier1[0]["patches"][0])

            # Verify _try_load_phase0_disk_token reads the patch's 6.5 raw latent (not stale base 1.0).
            mb = [manifest]
            tb = [None]
            res_b2 = fp._resolve_source_entry(
                tl, 3, 1, 19, "earlier scene landmark view", folder, entries, lambda _i, _e: True,
                px_w, px_h, None, mb, tb,
            )
            disk_tok = fp._try_load_phase0_disk_token(
                folder, tl, res_b2, width=px_w, height=px_h, manifest_box=mb, take_index_box=tb
            )
            self.assertIsNotNone(disk_tok)
            assert disk_tok is not None
            self.assertTrue(torch.allclose(disk_tok, torch.full_like(disk_tok, 6.5)))

            # Zero-VAE fast path: neither vae.encode nor stacks.ensure_clip_stack may be called!
            fake_vae = _FramePackEditFakeVAE()
            with mock.patch.object(stacks, "ensure_clip_stack", side_effect=AssertionError("must not build stack@")):
                windows = visual_memory.load(
                    folder, entries, recs, vae=fake_vae, width=px_w, height=px_h, manifest=manifest, timeline=tl
                )
                pixels = visual_memory.load_pixels(folder, entries, recs, manifest=manifest, timeline=tl)

            self.assertEqual(fake_vae.encode_calls, 0)
            self.assertEqual(tuple(windows[1].shape), (1, 24, 1, 2, 2))  # Tier-1 H/2 x W/2 pooled!
            # Tier-1 pixels come from the GREEN patch video and are downsampled 2x to 32x32!
            self.assertIsNotNone(pixels[1])
            assert pixels[1] is not None
            rgb_t1, _ = pixels[1]
            self.assertEqual(tuple(rgb_t1.shape), (1, px_h // 2, px_w // 2, 3))
            self.assertGreater(float(rgb_t1[..., 1].mean()), 0.7)
            self.assertLess(float(rgb_t1[..., 0].mean()), 0.3)

    def test_faded_patch_skips_stale_phase0_and_composites_via_clip_stack(self):
        from h3_continuity import media, stacks

        px_w, px_h = 64, 64
        lat_h, lat_w = px_h // 16, px_w // 16
        tok_39 = timing.tokens_for_frames(39)
        faded_patch = {
            "id": "p_fade",
            "kind": "ai_chunk",
            "in_frame": 17,
            "out_frame": 39,
            "fade_in": 6,
            "prompt": "Blended fix.",
            "seed": 9,
        }
        b2_dict = box("b2", 39, prompt="Mid.", cut=True, new_scene=False, memory="framepack")
        b2_dict["patches"] = [faded_patch]
        tl = parse(
            [
                box("b1", 39, prompt="Root.", cut=True, new_scene=True, memory="off"),
                b2_dict,
                box("b3", 39, prompt="Prev.", cut=True, new_scene=False, memory="framepack"),
                box("b4", 22, prompt="Target.", cut=True, new_scene=False, memory="framepack"),
            ],
            requires=["clip-edits-1"],
        )

        with tempfile.TemporaryDirectory() as folder:
            fp._PHASE0_TOKEN_CACHE.clear()
            base_lat = torch.full((1, 24, tok_39, lat_h, lat_w), 1.0, dtype=torch.float32)
            entries = {
                1: self._write_seg(folder, 1, "b1", 39, base_lat.clone(), rgb=(220, 20, 20), px_w=px_w, px_h=px_h),
                2: self._write_seg(folder, 2, "b2", 39, base_lat.clone(), rgb=(220, 20, 20), px_w=px_w, px_h=px_h),
                3: self._write_seg(folder, 3, "b3", 39, base_lat.clone(), rgb=(220, 20, 20), px_w=px_w, px_h=px_h),
            }
            p_entry = self._write_patch(
                folder, "p_fade", "b2", 39, torch.full_like(base_lat, 5.0),
                rgb=(15, 235, 25), base_take=entries[2]["created"], px_w=px_w, px_h=px_h,
            )
            # Pre-create a blue stack@b2.mp4 to verify composited stack fallback is used.
            stack_frames = torch.zeros((39, px_h, px_w, 3), dtype=torch.float32)
            stack_frames[..., 0] = 10 / 255.0
            stack_frames[..., 1] = 20 / 255.0
            stack_frames[..., 2] = 235 / 255.0
            media.write_segment_video(os.path.join(folder, "stack@b2.mp4"), stack_frames, fps=24.0, crf=0)
            stack_entry = {
                "stack": "b2",
                "stem": "stack@b2",
                "frames": 39,
                "context_frames": 0,
                "played": 39,
                "video": {"file": "stack@b2.mp4", "fps": 24.0, "width": px_w, "height": px_h, "frames": 39, "color_space": "sRGB"},
                "timeline": {"box": "b2"},
            }
            manifest = {"name": "fp_fade", "segments": list(entries.values()), "patches": [p_entry]}
            store.write_manifest(folder, manifest)

            # _try_load_phase0_disk_token MUST return None so novelty scoring never inspects stale pre-edit latents.
            mb = [manifest]
            tb = [None]
            res_b2 = fp._resolve_source_entry(
                tl, 3, 1, 19, "earlier scene landmark view", folder, entries, lambda _i, _e: True,
                px_w, px_h, None, mb, tb,
            )
            self.assertIsNone(
                fp._try_load_phase0_disk_token(
                    folder, tl, res_b2, width=px_w, height=px_h, manifest_box=mb, take_index_box=tb
                )
            )

            recs = visual_memory.records(
                tl, 3, folder, entries, lambda _i, _e: True, width=px_w, height=px_h, manifest=manifest
            )
            fake_vae = _FramePackEditFakeVAE()
            with mock.patch.object(stacks, "ensure_clip_stack", return_value=stack_entry) as mock_stack:
                windows = visual_memory.load(
                    folder, entries, recs, vae=fake_vae, width=px_w, height=px_h, manifest=manifest, timeline=tl
                )
                pixels = visual_memory.load_pixels(folder, entries, recs, manifest=manifest, timeline=tl)

            self.assertEqual(mock_stack.call_count, 2)
            self.assertEqual(fake_vae.encode_calls, 1)
            self.assertEqual(tuple(windows[1].shape), (1, 24, 1, 2, 2))
            self.assertIsNotNone(pixels[1])
            assert pixels[1] is not None
            rgb_t1, _ = pixels[1]
            self.assertEqual(tuple(rgb_t1.shape), (1, px_h // 2, px_w // 2, 3))
            self.assertGreater(float(rgb_t1[..., 2].mean()), 0.7)
            self.assertLess(float(rgb_t1[..., 0].mean()), 0.3)

    def test_retimed_and_reversed_framepack_sources_emit_metadata_retime_in_pixel_space_and_pool(self):
        px_w, px_h = 64, 64
        lat_h, lat_w = px_h // 16, px_w // 16
        tok_56 = timing.tokens_for_frames(56)
        tl = parse(
            [
                box("b1", 56, prompt="Root.", cut=True, new_scene=True, memory="off"),
                box("b2", 56, prompt="Mid.", cut=True, new_scene=False, memory="framepack", speed=2.0),
                box("b3", 56, prompt="Prev.", cut=True, new_scene=False, memory="framepack", reverse=True, trim_in=5, trim_out=51),
                box("b4", 22, prompt="Target.", cut=True, new_scene=False, memory="framepack"),
            ],
            requires=["clip-edits-1"],
        )

        with tempfile.TemporaryDirectory() as folder:
            fp._PHASE0_TOKEN_CACHE.clear()
            # Latent-only segments (write_video=False) with strictly increasing channel 2 ramp across tokens.
            ramp_lat = torch.zeros((1, 24, tok_56, lat_h, lat_w), dtype=torch.float32)
            for t in range(tok_56):
                ramp_lat[:, 2, t] = (t + 1) / float(tok_56)
            entries = {
                1: self._write_seg(folder, 1, "b1", 56, ramp_lat.clone(), write_video=False, write_mem_zip=False, px_w=px_w, px_h=px_h),
                2: self._write_seg(folder, 2, "b2", 56, ramp_lat.clone(), write_video=False, write_mem_zip=False, px_w=px_w, px_h=px_h),
                3: self._write_seg(folder, 3, "b3", 56, ramp_lat.clone(), write_video=False, write_mem_zip=False, px_w=px_w, px_h=px_h),
            }
            # Write distinct luma per frame into _mem.zip for b3 so load_pixels can verify reversed frame selection.
            with zipfile.ZipFile(os.path.join(folder, f"{entries[3]['stem']}_mem.zip"), "w") as zf:
                for f_idx in range(56):
                    lvl = int(round(20 + (215 * f_idx) / 55.0))
                    buf = io.BytesIO()
                    Image.new("RGB", (px_w, px_h), (lvl, lvl, lvl)).save(buf, format="JPEG", quality=95)
                    zf.writestr(f"{f_idx:06d}.jpg", buf.getvalue())

            recs = visual_memory.records(tl, 3, folder, entries, lambda _i, _e: True, width=px_w, height=px_h)
            self.assertEqual([r["framepack_tier"] for r in recs], [0, 1, 2])
            r0, r1, r2 = recs

            # Tier 0 (unedited b1): no edit metadata.
            self.assertNotIn("speed", r0)
            self.assertNotIn("reverse", r0)

            # Tier 1 (sped-up 2.0x b2): speed/reverse/trim metadata present and _try_load_phase0_disk_token returns None.
            # 56 source frames at 2.0x -> 28 visible frames -> effective midpoint is visible frame 14 (source frame 28).
            self.assertEqual(r1["box"], "b2")
            self.assertEqual(r1["speed"], 2.0)
            self.assertFalse(r1["reverse"])
            self.assertEqual(r1["trim_in"], 0)
            self.assertEqual(r1["trim_end"], 56)
            expected_b2_frame = visual_memory._map_retimed_moment(
                14, 0, 56, 56, 2.0, False, r1["label"], is_selected=False, is_tail=False
            )
            self.assertEqual(r1["frame"], expected_b2_frame)
            mb = [None]
            tb = [None]
            res_b2 = fp._resolve_source_entry(
                tl, 3, 1, 14, r1["label"], folder, entries, lambda _i, _e: True, px_w, px_h, None, mb, tb,
                is_tail=False,
            )
            self.assertIsNone(fp._try_load_phase0_disk_token(folder, tl, res_b2, manifest_box=mb, take_index_box=tb))

            # Tier 2 (reversed b3 with trim [5, 51)): "the moment before this cut" maps to trim_in=5 (visible tail of reversed clip!).
            self.assertEqual(r2["box"], "b3")
            self.assertEqual(r2["speed"], 1.0)
            self.assertTrue(r2["reverse"])
            self.assertEqual(r2["trim_in"], 5)
            self.assertEqual(r2["trim_end"], 51)
            self.assertEqual(r2["frame"], 5)

            # load_packed_latents must decode -> reorder in pixel space -> VAE encode -> stabilize & pool!
            fake_vae = _FramePackEditFakeVAE()
            windows = visual_memory.load(
                folder, entries, recs, vae=fake_vae, width=px_w, height=px_h, timeline=tl
            )
            self.assertEqual(len(windows), 3)
            self.assertEqual(tuple(windows[0].shape), (1, 24, 1, 4, 4))
            self.assertEqual(tuple(windows[1].shape), (1, 24, 1, 2, 2))  # Pooled to H/2 x W/2 after VAE re-encode!
            self.assertEqual(tuple(windows[2].shape), (1, 24, 2, 4, 4))
            self.assertEqual(fake_vae.decode_calls, 2)  # b2 (speed 2.0x) and b3 (reversed)
            self.assertEqual(fake_vae.encode_calls, 2)
            # For reversed b3 window [9, 8, 7, 6, 5], encoded pixels must be monotonically non-increasing!
            b3_pixels = fake_vae.encoded_batches[1]
            self.assertEqual(b3_pixels.shape[0], 5)
            b3_means = [float(b3_pixels[i].mean()) for i in range(5)]
            self.assertGreaterEqual(b3_means[0], b3_means[-1])

            # load_pixels for reversed b3 Tier 2 must pick visible first frame of [9, 8, 7, 6, 5] -> raw frame 9!
            pixels = visual_memory.load_pixels(folder, entries, recs, timeline=tl)
            self.assertIsNotNone(pixels[2])
            assert pixels[2] is not None
            expected_lvl_9 = round(20 + (215 * 9) / 55.0)
            self.assertAlmostEqual(float(pixels[2][0][0].mean()) * 255.0, expected_lvl_9, delta=2.0)

    def test_patch_and_retime_edits_invalidate_downstream_framepack_clip(self):
        from h3_continuity import timeline_node

        px_w, px_h = 64, 64
        lat_h, lat_w = px_h // 16, px_w // 16
        tok_39 = timing.tokens_for_frames(39)
        tok_22 = timing.tokens_for_frames(22)

        tl_plain = parse(
            [
                box("b1", 39, prompt="Root.", cut=True, new_scene=True, memory="off"),
                box("b2", 39, prompt="Mid.", cut=True, new_scene=False, memory="framepack"),
                box("b3", 39, prompt="Prev.", cut=True, new_scene=False, memory="framepack"),
                box("b4", 22, prompt="Target.", cut=True, new_scene=False, memory="framepack"),
            ]
        )
        with tempfile.TemporaryDirectory() as folder:
            fp._PHASE0_TOKEN_CACHE.clear()
            base_lat = torch.full((1, 24, tok_39, lat_h, lat_w), 1.0, dtype=torch.float32)
            entries = {
                1: self._write_seg(folder, 1, "b1", 39, base_lat.clone(), px_w=px_w, px_h=px_h),
                2: self._write_seg(folder, 2, "b2", 39, base_lat.clone(), px_w=px_w, px_h=px_h),
                3: self._write_seg(folder, 3, "b3", 39, base_lat.clone(), px_w=px_w, px_h=px_h),
            }
            slots_b4 = rules.box_slots(tl_plain, 3, 39)
            settings_b4 = rules.box_settings(True, slots_b4.mode, px_w, px_h, 39, True, "match")
            layout_b4 = rules.layout_key(tl_plain, 3, 39)
            saved_mems = visual_memory.records(tl_plain, 3, folder, entries, lambda _i, _e: True, px_w, px_h)
            e4 = self._write_seg(
                folder, 4, "b4", 22, torch.full((1, 24, tok_22, lat_h, lat_w), 2.0),
                px_w=px_w, px_h=px_h, layout=layout_b4,
            )
            e4["timeline"]["memories"] = saved_mems
            e4["timeline"]["settings"] = settings_b4
            entries[4] = e4
            manifest = {"name": "fp_stale", "segments": list(entries.values()), "patches": []}
            store.write_manifest(folder, manifest)
            known = {"width": px_w, "height": px_h, "context_frames": 39, "carry_audio": True, "ref_image_size": "match"}

            self.assertIsNone(
                timeline_node.box_problem(tl_plain, 3, e4, folder, entries, known, 39, lambda _i, _e: True, manifest=manifest)
            )

            # Adding an overlapping visual patch on b2 invalidates b4 ("remembered").
            patch_spec = {"id": "p1", "kind": "ai_chunk", "in_frame": 17, "out_frame": 39, "prompt": "Fix.", "seed": 1}
            p_entry = self._write_patch(
                folder, "p1", "b2", 39, torch.full_like(base_lat, 4.0),
                base_take=entries[2]["created"], px_w=px_w, px_h=px_h,
            )
            manifest["patches"] = [p_entry]
            store.write_manifest(folder, manifest)
            b2_patched = box("b2", 39, prompt="Mid.", cut=True, new_scene=False, memory="framepack")
            b2_patched["patches"] = [patch_spec]
            tl_patched = parse(
                [
                    box("b1", 39, prompt="Root.", cut=True, new_scene=True, memory="off"),
                    b2_patched,
                    box("b3", 39, prompt="Prev.", cut=True, new_scene=False, memory="framepack"),
                    box("b4", 22, prompt="Target.", cut=True, new_scene=False, memory="framepack"),
                ],
                requires=["clip-edits-1"],
            )
            prob_patch = timeline_node.box_problem(
                tl_patched, 3, e4, folder, entries, known, 39, lambda _i, _e: True, manifest=manifest
            )
            self.assertIsNotNone(prob_patch)
            self.assertEqual(prob_patch[0], "remembered")

            # Reversing b3 invalidates b4 ("sources").
            tl_reversed = parse(
                [
                    box("b1", 39, prompt="Root.", cut=True, new_scene=True, memory="off"),
                    box("b2", 39, prompt="Mid.", cut=True, new_scene=False, memory="framepack"),
                    box("b3", 39, prompt="Prev.", cut=True, new_scene=False, memory="framepack", reverse=True),
                    box("b4", 22, prompt="Target.", cut=True, new_scene=False, memory="framepack"),
                ],
                requires=["clip-edits-1"],
            )
            prob_rev = timeline_node.box_problem(
                tl_reversed, 3, e4, folder, entries, known, 39, lambda _i, _e: True, manifest=manifest
            )
            self.assertIsNotNone(prob_rev)
            self.assertEqual(prob_rev[0], "sources")

    def test_slow_motion_explicit_and_bible_entity_pins_in_visible_range_map_without_tail_hijack(self):
        px_w, px_h = 64, 64
        lat_h, lat_w = px_h // 16, px_w // 16
        tok_41 = timing.tokens_for_frames(56)

        # 0.5x on 41 source frames -> 82 visible frames.
        # Explicit pin at visible frame 60 must be accepted and map to source frame 30 (60 * 0.5).
        tl_explicit = parse(
            [
                box("b1", 41, exact=True, prompt="Slow hall.", cut=True, new_scene=True, memory="off", speed=0.5),
                box(
                    "b2", 22, prompt="Target.", cut=True, new_scene=True, memory="framepack",
                    memories=[{"box": "b1", "frame": 60, "label": "late slow pin"}],
                ),
            ],
            requires=["clip-edits-1"],
        )
        self.assertEqual(rules.visible_frames(tl_explicit, 0), 82)
        plan_explicit = fp.plan_sources(tl_explicit, 1)
        self.assertEqual(plan_explicit, [(0, 60, "late slow pin")])

        # Visible frame 81 is valid; visible frame 82 is rejected.
        tl_edge = parse(
            [
                box("b1", 41, exact=True, prompt="Slow hall.", cut=True, new_scene=True, memory="off", speed=0.5),
                box(
                    "b2", 22, prompt="Target.", cut=True, new_scene=True, memory="framepack",
                    memories=[{"box": "b1", "frame": 81, "label": "edge slow pin"}],
                ),
            ],
            requires=["clip-edits-1"],
        )
        self.assertEqual(fp.plan_sources(tl_edge, 1), [(0, 81, "edge slow pin")])
        with self.assertRaisesRegex(ValueError, "plays 82 frames"):
            parse(
                [
                    box("b1", 41, exact=True, prompt="Slow hall.", cut=True, new_scene=True, memory="off", speed=0.5),
                    box(
                        "b2", 22, prompt="Target.", cut=True, new_scene=True, memory="framepack",
                        memories=[{"box": "b1", "frame": 82, "label": "past visible end"}],
                    ),
                ],
                requires=["clip-edits-1"],
            )

        # Bible entity pin at visible frame 60 on slow-motion 0.5x 41f clip (82 visible frames):
        # Must NOT be discarded by played_frames (41) and must NOT be hijacked as a tail moment (upper=38).
        bible = {
            "version": 1,
            "entities": [
                {
                    "id": "e1",
                    "kind": "character",
                    "name": "Kira",
                    "pictures": [],
                    "description": "Coat.",
                    "looks": [],
                    "pins": [{"box": "b1", "frame": 60}],
                },
                {"id": "e2", "kind": "place", "name": "Hall", "pictures": [], "description": "Marble.", "looks": []},
                {"id": "e3", "kind": "place", "name": "Street", "pictures": [], "description": "Rain.", "looks": []},
            ],
        }
        tl_entity_pin = parse(
            [
                box(
                    "b1", 41, exact=True, prompt="Kira in hall.", cut=True, new_scene=True, memory="off",
                    speed=0.5, schedule={"entities": ["e1"], "place": "e2"},
                ),
                box(
                    "b2", 22, prompt="Kira on street.", cut=True, new_scene=True, memory="framepack",
                    schedule={"entities": ["e1"], "place": "e3"},
                ),
            ],
            requires=["clip-edits-1"],
            bible=bible,
        )
        self.assertEqual(fp.plan_sources(tl_entity_pin, 1), [(0, 60, "earlier landmark showing Kira")])

        with tempfile.TemporaryDirectory() as folder:
            base_lat = torch.full((1, 24, tok_41, lat_h, lat_w), 1.0, dtype=torch.float32)
            entries = {
                1: self._write_seg(folder, 1, "b1", 41, base_lat, write_video=False, write_mem_zip=False, px_w=px_w, px_h=px_h),
            }
            recs_explicit = visual_memory.records(tl_explicit, 1, folder, entries, lambda _i, _e: True, width=px_w, height=px_h)
            self.assertEqual(len(recs_explicit), 1)
            self.assertEqual(recs_explicit[0]["frame"], 30)  # 60 * 0.5 = 30 (NOT upper=38!)

            recs_entity = visual_memory.records(tl_entity_pin, 1, folder, entries, lambda _i, _e: True, width=px_w, height=px_h)
            self.assertEqual(len(recs_entity), 1)
            self.assertEqual(recs_entity[0]["label"], "earlier landmark showing Kira")
            self.assertEqual(recs_entity[0]["frame"], 30)  # Mapped as pin (60 * 0.5 = 30), NOT tail upper=38!

    def test_sped_up_clip_rejects_out_of_range_pins_and_places_distinct_midpoints_and_pre_carry(self):
        px_w, px_h = 64, 64
        lat_h, lat_w = px_h // 16, px_w // 16
        tok_121 = timing.tokens_for_frames(124)

        # 2.0x on 121 source frames -> 61 visible frames. Out-of-range pin >= 61 must raise ValueError.
        with self.assertRaisesRegex(ValueError, "plays 61 frames"):
            parse(
                [
                    box("b1", 121, exact=True, prompt="Fast hall.", cut=True, new_scene=True, memory="off", speed=2.0),
                    box(
                        "b2", 22, prompt="Target.", cut=True, new_scene=True, memory="framepack",
                        memories=[{"box": "b1", "frame": 61, "label": "too late"}],
                    ),
                ],
                requires=["clip-edits-1"],
            )

        # Same-scene cut with sped-up Tier-1 midpoint (b2) and continuation pre-carry horizon (b1 -> b2_cont).
        tl_cut = parse(
            [
                box("b1", 121, exact=True, prompt="Root.", cut=True, new_scene=True, memory="off", speed=2.0),
                box("b2", 121, exact=True, prompt="Mid.", cut=True, new_scene=False, memory="framepack", speed=2.0),
                box("b3", 121, exact=True, prompt="Prev.", cut=True, new_scene=False, memory="framepack", speed=2.0),
                box("b4", 22, prompt="Target.", cut=True, new_scene=False, memory="framepack"),
            ],
            requires=["clip-edits-1"],
        )
        self.assertEqual(rules.visible_frames(tl_cut, 1), 61)
        plan_cut = fp.plan_sources(tl_cut, 3)
        # Tier 0: (0, 0), Tier 1 midpoint: (1, 30), Tier 2 cut tail: (2, 56).
        self.assertEqual([(s, f) for s, f, _ in plan_cut], [(0, 0), (1, 30), (2, 56)])

        tl_cont = parse(
            [
                box("b1", 121, exact=True, prompt="Fast root.", cut=True, new_scene=True, memory="off", speed=2.0),
                box("b2", 22, prompt="Continue.", cut=False, memory="framepack"),
            ],
            requires=["clip-edits-1"],
        )
        plan_cont = fp.plan_sources(tl_cont, 1)
        # 61 visible frames - 39 carry = 22 >= 17 -> pre-carry Tier-2 at visible frame 17!
        self.assertEqual([(s, f) for s, f, _ in plan_cont], [(0, 0), (0, 17)])

        with tempfile.TemporaryDirectory() as folder:
            base_lat = torch.full((1, 24, tok_121, lat_h, lat_w), 1.0, dtype=torch.float32)
            entries = {
                1: self._write_seg(folder, 1, "b1", 121, base_lat.clone(), write_video=False, write_mem_zip=False, px_w=px_w, px_h=px_h),
                2: self._write_seg(folder, 2, "b2", 121, base_lat.clone(), write_video=False, write_mem_zip=False, px_w=px_w, px_h=px_h),
                3: self._write_seg(folder, 3, "b3", 121, base_lat.clone(), write_video=False, write_mem_zip=False, px_w=px_w, px_h=px_h),
            }
            recs_cut = visual_memory.records(tl_cut, 3, folder, entries, lambda _i, _e: True, width=px_w, height=px_h)
            # Closing frame upper = 121 - _retimed_window_span(5, 2.0) = 121 - 9 = 112.
            self.assertEqual(recs_cut[0]["frame"], 0)
            self.assertEqual(recs_cut[1]["frame"], 60)   # Midpoint: 30 * 2.0 = 60 (interior, NOT 112!)
            self.assertEqual(recs_cut[2]["frame"], 112)  # Cut tail: exact upper = 112

            recs_cont = visual_memory.records(tl_cont, 1, folder, entries, lambda _i, _e: True, width=px_w, height=px_h)
            self.assertEqual(len(recs_cont), 2)
            self.assertEqual(recs_cont[0]["frame"], 0)
            self.assertEqual(recs_cont[1]["frame"], 34)  # Pre-carry: 17 * 2.0 = 34 (interior, NOT 112!)

    def test_recurring_cast_tail_resolves_to_exact_tail_on_reversed_and_forward_retimed_clips(self):
        px_w, px_h = 64, 64
        lat_h, lat_w = px_h // 16, px_w // 16
        tok_90 = timing.tokens_for_frames(90)
        bible = {
            "version": 1,
            "entities": [
                {"id": "e1", "kind": "character", "name": "Kira", "pictures": [], "description": "Coat.", "looks": []},
                {"id": "e2", "kind": "place", "name": "Hall", "pictures": [], "description": "Marble.", "looks": []},
                {"id": "e3", "kind": "place", "name": "Street", "pictures": [], "description": "Rain.", "looks": []},
            ],
        }
        tl_rev = parse(
            [
                box(
                    "b1", 90, prompt="Kira in hall.", cut=True, new_scene=True, memory="off",
                    reverse=True, trim_in=12, trim_out=82,
                    schedule={"entities": ["e1"], "place": "e2"},
                ),
                box(
                    "b2", 22, prompt="Kira on street.", cut=True, new_scene=True, memory="framepack",
                    schedule={"entities": ["e1"], "place": "e3"},
                ),
            ],
            requires=["clip-edits-1"],
            bible=bible,
        )
        tl_fwd_fast = parse(
            [
                box(
                    "b1", 90, prompt="Kira in hall.", cut=True, new_scene=True, memory="off",
                    speed=2.0, trim_in=10, trim_out=80,
                    schedule={"entities": ["e1"], "place": "e2"},
                ),
                box(
                    "b2", 22, prompt="Kira on street.", cut=True, new_scene=True, memory="framepack",
                    schedule={"entities": ["e1"], "place": "e3"},
                ),
            ],
            requires=["clip-edits-1"],
            bible=bible,
        )
        # Reversed trimmed [12, 82) -> 70 visible frames -> planned tail at visible frame 65.
        self.assertEqual(fp.plan_sources(tl_rev, 1), [(0, 65, "earlier landmark showing Kira")])
        # Forward 2.0x trimmed [10, 80) -> 35 visible frames -> planned tail at visible frame 30.
        self.assertEqual(fp.plan_sources(tl_fwd_fast, 1), [(0, 30, "earlier landmark showing Kira")])

        with tempfile.TemporaryDirectory() as folder:
            base_lat = torch.full((1, 24, tok_90, lat_h, lat_w), 1.0, dtype=torch.float32)
            entries = {
                1: self._write_seg(folder, 1, "b1", 90, base_lat, write_video=False, write_mem_zip=False, px_w=px_w, px_h=px_h),
            }
            recs_rev = visual_memory.records(tl_rev, 1, folder, entries, lambda _i, _e: True, width=px_w, height=px_h)
            self.assertEqual(len(recs_rev), 1)
            self.assertEqual(recs_rev[0]["label"], "earlier landmark showing Kira")
            self.assertEqual(recs_rev[0]["frame"], 12)  # trim_in on reversed clip

            recs_fwd = visual_memory.records(tl_fwd_fast, 1, folder, entries, lambda _i, _e: True, width=px_w, height=px_h)
            self.assertEqual(len(recs_fwd), 1)
            self.assertEqual(recs_fwd[0]["label"], "earlier landmark showing Kira")
            # upper = trim_end(80) - _retimed_window_span(5, 2.0) = 80 - 9 = 71
            self.assertEqual(recs_fwd[0]["frame"], 71)

    def test_plan_sources_proximity_deduplication_uses_effective_visible_coordinates(self):
        # 0.5x on 41 frames -> 82 visible frames.
        # Tier 0 is (0, 0), Tier 2 cut tail is (0, 77).
        # Pin at visible frame 72 is within GRID_STEP (17) of Tier 2 (77) -> deduplicated.
        # Pin at visible frame 50 is >= 17 away from both 0 and 77 -> kept.
        tl = parse(
            [
                box("b1", 41, exact=True, prompt="Slow root.", cut=True, new_scene=True, memory="off", speed=0.5),
                box(
                    "b2", 22, prompt="Next cut.", cut=True, new_scene=False, memory="framepack",
                    memories=[
                        {"box": "b1", "frame": 50, "label": "distinct mid pin"},
                        {"box": "b1", "frame": 72, "label": "near tail pin"},
                    ],
                ),
            ],
            requires=["clip-edits-1"],
        )
        plan = fp.plan_sources(tl, 1)
        self.assertEqual(
            plan,
            [
                (0, 0, "scene establishing environment and lighting anchor"),
                (0, 50, "distinct mid pin"),
                (0, 77, "the moment before this cut"),
            ],
        )

    def test_freeze_clip_with_residual_speed_and_reverse_uses_played_frames(self):
        # A freeze clip (freeze.frames=30, played=56) with residual speed=2.0 and reverse=True
        # must NOT be treated as retimed: clip_speed -> 1.0 and clip_reverse -> False,
        # so _effective_source_frames returns played_frames (56), not visible_frames (30).
        tl = parse(
            [
                box(
                    "b1", 56, exact=True, prompt="Frozen shot.", cut=True, new_scene=True, memory="off",
                    freeze={"source_frame": 0, "frames": 30, "source_take": "2026-12-20T10:00:00"}, speed=2.0, reverse=True,
                ),
                box(
                    "b2", 22, prompt="Next cut.", cut=True, new_scene=False, memory="framepack",
                    memories=[{"box": "b1", "frame": 32, "label": "pin within played"}],
                ),
            ],
            requires=["clip-edits-1"],
        )
        self.assertEqual(fp._effective_source_frames(tl, 0), 56)
        plan = fp.plan_sources(tl, 1)
        self.assertIn((0, 32, "pin within played"), plan)
        self.assertIn((0, 51, "the moment before this cut"), plan)

    def test_reversed_trimmed_continuation_pre_carry_horizon(self):
        # Reversed + trimmed clip (121f, reverse=True, trim_in=10, trim_out=72 -> visible=62):
        # pre_carry_end = 62 - 39 = 23 >= 17 -> Tier-2 pre-carry landmark at 23 - 5 = 18 (>= GRID from tier0=0).
        tl_long = parse(
            [
                box(
                    "b1", 121, exact=True, prompt="Reversed trimmed.", cut=True, new_scene=True, memory="off",
                    reverse=True, trim_in=10, trim_out=72,
                ),
                box("b2", 34, prompt="Continue.", cut=False, new_scene=False, memory="framepack"),
            ],
            requires=["clip-edits-1"],
        )
        self.assertEqual(fp._effective_source_frames(tl_long, 0), 62)
        plan_long = fp.plan_sources(tl_long, 1)
        self.assertEqual(
            [(src, frame) for src, frame, _lbl in plan_long],
            [(0, 0), (0, 18)],
        )

        # Tighter trim (trim_in=10, trim_out=55 -> visible=45):
        # pre_carry_end = 45 - 39 = 6 < 17 -> Tier-2 pre-carry landmark omitted.
        tl_short = parse(
            [
                box(
                    "b1", 121, exact=True, prompt="Reversed shorter.", cut=True, new_scene=True, memory="off",
                    reverse=True, trim_in=10, trim_out=55,
                ),
                box("b2", 34, prompt="Continue.", cut=False, new_scene=False, memory="framepack"),
            ],
            requires=["clip-edits-1"],
        )
        self.assertEqual(fp._effective_source_frames(tl_short, 0), 45)
        plan_short = fp.plan_sources(tl_short, 1)
        self.assertEqual(
            [(src, frame) for src, frame, _lbl in plan_short],
            [(0, 0)],
        )


class TestFramePackMultiTrackLookScope(unittest.TestCase):
    """Multi-track chronological ordering, look-window isolation, and track-scoped picture checks."""

    _TRACKS = [
        {"id": "v1", "type": "video", "name": "V1"},
        {"id": "v2", "type": "video", "name": "V2"},
    ]

    def test_plan_sources_sorts_tier1_landmarks_chronologically_on_out_of_order_multitrack(self):
        # boxes[] is intentionally out of chronological order on V1:
        #   idx 3 (start=0)   -> root (Tier 0)
        #   idx 2 (start=56)  -> mid1 (Tier 1, earlier)
        #   idx 1 (start=168) -> mid2 (Tier 1, later)
        #   idx 4 (start=224) -> prev (Tier 2)
        #   idx 0 (start=280) -> target
        #   idx 5 (v2, start=112) -> unrelated V2 clip
        tl = parse(
            [
                box("v1_target", 56, track="v1", start=280, exact=True, prompt="Target.", cut=True, new_scene=False, memory="framepack"),
                box("v1_mid2", 56, track="v1", start=168, exact=True, prompt="Mid 2.", cut=True, new_scene=False, memory="framepack"),
                box("v1_mid1", 56, track="v1", start=56, exact=True, prompt="Mid 1.", cut=True, new_scene=False, memory="framepack"),
                box("v1_root", 56, track="v1", start=0, exact=True, prompt="Root.", cut=True, new_scene=True, memory="off"),
                box("v1_prev", 56, track="v1", start=224, exact=True, prompt="Prev.", cut=True, new_scene=False, memory="framepack"),
                box("v2_other", 56, track="v2", start=112, exact=True, prompt="V2 cutaway.", cut=True, new_scene=True, memory="off"),
            ],
            requires=["timeline-tracks-1"],
            tracks=self._TRACKS,
        )

        plan = fp.plan_sources(tl, 0)
        source_indices = [src for src, _frame, _label in plan]
        # Tier-0 (3), Tier-1 chronologically (2 before 1, NOT raw clip_index 1 before 2), Tier-2 (4).
        self.assertEqual(source_indices, [3, 2, 1, 4])
        self.assertNotIn(5, source_indices)

    def test_plan_sources_late_v2_at_box0_preserves_v1_returned_place_and_character_lookup(self):
        bible = {
            "next": 5,
            "entities": [
                {
                    "id": "e1",
                    "kind": "character",
                    "name": "Alice",
                    "pictures": [],
                    "description": "Alice in red jacket",
                    "looks": [{"from": "v2_late", "description": "V2 coat", "pictures": ["image9"]}],
                    "pins": [{"box": "v2_late", "frame": 5}],
                },
                {
                    "id": "e2",
                    "kind": "character",
                    "name": "Bob",
                    "pictures": [],
                    "description": "Bob in blue shirt",
                    "looks": [],
                    "pins": [{"box": "v2_late", "frame": 5}, {"box": "v1_bob_pin", "frame": 10}],
                },
                {
                    "id": "e3",
                    "kind": "place",
                    "name": "Cafe",
                    "pictures": [],
                    "description": "Warm cafe",
                    "looks": [{"from": "v2_late", "description": "V2 night cafe", "pictures": []}],
                    "pins": [],
                },
                {
                    "id": "e4",
                    "kind": "place",
                    "name": "Street",
                    "pictures": [],
                    "description": "City street",
                    "looks": [],
                    "pins": [],
                },
            ],
        }
        tl = parse(
            [
                # boxes[0] sits on V2 at start=500 with V2-only looks and pins.
                box(
                    "v2_late", 56, track="v2", start=500, exact=True, prompt="V2 alternate.", cut=True, new_scene=True,
                    schedule={"entities": ["e1", "e2"], "place": "e3"},
                ),
                box(
                    "v1_cafe", 56, track="v1", start=0, exact=True, prompt="Alice at Cafe.", cut=True, new_scene=True,
                    schedule={"entities": ["e1"], "place": "e3"},
                ),
                box(
                    "v1_bob_pin", 56, track="v1", start=56, exact=True, prompt="Bob on Street.", cut=True, new_scene=True,
                    schedule={"entities": ["e2"], "place": "e4"},
                ),
                box(
                    "v1_return", 56, track="v1", start=112, exact=True, prompt="Alice and Bob return to Cafe.",
                    cut=True, new_scene=True, memory="framepack",
                    schedule={"entities": ["e1", "e2"], "place": "e3"},
                ),
            ],
            requires=["timeline-tracks-1"],
            tracks=self._TRACKS,
            bible=bible,
        )

        plan = fp.plan_sources(tl, 3)
        # Returned-place Tier-0 root is v1_cafe (idx 1, frame 0); Bob's V1 pin is v1_bob_pin (idx 2, frame 10).
        self.assertEqual([(src, frame) for src, frame, _lbl in plan], [(1, 0), (2, 10)])
        self.assertNotIn(0, [src for src, _frame, _lbl in plan])

    def test_shown_by_picture_is_track_scoped(self):
        bible = {
            "next": 2,
            "entities": [
                {
                    "id": "e1",
                    "kind": "character",
                    "name": "Alice",
                    "pictures": [],
                    "description": "Alice",
                    "looks": [
                        {"from": "v2_look", "description": "V2 look", "pictures": ["image1"]},
                        {"from": "v1_look", "description": "V1 look", "pictures": ["image2"]},
                    ],
                },
            ],
        }
        tl = parse(
            [
                box("v2_look", 56, track="v2", start=0, exact=True, prompt="Alice @image1.", cut=True, new_scene=True),
                box("v1_before", 56, track="v1", start=0, exact=True, prompt="Alice @image1 @image2.", cut=True, new_scene=True),
                box("v1_look", 56, track="v1", start=56, exact=True, prompt="Alice @image2.", cut=True, new_scene=False),
            ],
            requires=["timeline-tracks-1"],
            tracks=self._TRACKS,
            bible=bible,
        )
        ent = bible["entities"][0]
        box_ids = [b.id for b in tl.boxes]
        # At v1_before (idx 1, start=0): V2's image1 look does not apply to V1, and V1's image2 look starts later.
        self.assertFalse(fp._shown_by_picture(tl, 1, ent, box_ids))
        # At v1_look (idx 2, start=56): V1's image2 look is active and referenced in the prompt.
        self.assertTrue(fp._shown_by_picture(tl, 2, ent, box_ids))

    def test_multitrack_retimed_explicit_and_bible_pins_use_effective_visible_bounds(self):
        bible = {
            "next": 3,
            "entities": [
                {
                    "id": "e1",
                    "kind": "character",
                    "name": "Alice",
                    "pictures": [],
                    "description": "Alice",
                    "looks": [],
                    # v1_slow: 41f @ 0.5x -> visible=82 (frame 60 valid);
                    # v1_fast: 121f @ 2.0x -> visible=61 (frame 80 out-of-range, must fall back to v1_slow@60).
                    "pins": [
                        {"box": "v1_slow", "frame": 60},
                        {"box": "v1_fast", "frame": 80},
                    ],
                },
                {
                    "id": "e2",
                    "kind": "place",
                    "name": "Studio",
                    "pictures": [],
                    "description": "Studio",
                    "looks": [],
                    "pins": [],
                },
            ],
        }
        tl = parse(
            [
                box(
                    "v1_slow", 41, track="v1", start=0, exact=True, speed=0.5,
                    prompt="Alice slow-mo.", cut=True, new_scene=True,
                    schedule={"entities": ["e1"], "place": "e2"},
                ),
                box(
                    "v1_fast", 121, track="v1", start=82, exact=True, speed=2.0,
                    prompt="Alice fast.", cut=True, new_scene=True,
                    schedule={"entities": ["e1"], "place": "e2"},
                ),
                box(
                    "v1_target", 56, track="v1", start=143, exact=True,
                    prompt="Alice returns.", cut=True, new_scene=True, memory="framepack",
                    memories=[
                        {"box": "v1_slow", "frame": 70, "label": "slow explicit pin"},
                    ],
                    schedule={"entities": ["e1"], "place": "e2"},
                ),
            ],
            requires=["timeline-tracks-1", "clip-edits-1"],
            tracks=self._TRACKS,
            bible=bible,
        )
        plan = fp.plan_sources(tl, 2)
        # v1_slow@70 (explicit pin in [41, 82)) is valid; v1_fast@80 (bible pin >= 61) is rejected.
        self.assertIn((0, 70, "slow explicit pin"), plan)
        self.assertNotIn((1, 80), [(src, frame) for src, frame, _lbl in plan])

        # Out-of-range explicit pin on sped-up multi-track clip (frame 75 >= visible 61) must raise.
        with self.assertRaises(ValueError):
            parse(
                [
                    box(
                        "v1_slow", 41, track="v1", start=0, exact=True, speed=0.5,
                        prompt="Alice slow-mo.", cut=True, new_scene=True,
                    ),
                    box(
                        "v1_fast", 121, track="v1", start=82, exact=True, speed=2.0,
                        prompt="Alice fast.", cut=True, new_scene=True,
                    ),
                    box(
                        "v1_target", 56, track="v1", start=143, exact=True,
                        prompt="Alice returns.", cut=True, new_scene=True, memory="framepack",
                        memories=[
                            {"box": "v1_fast", "frame": 75, "label": "fast out-of-range pin"},
                        ],
                    ),
                ],
                requires=["timeline-tracks-1", "clip-edits-1"],
                tracks=self._TRACKS,
            )


if __name__ == "__main__":
    unittest.main()
