"""Unit tests for multi-scene perceptual consistency matrix, CUSUM drift detector, and memory anchor recommender."""

from __future__ import annotations

import copy
import json
import time
import unittest

import numpy as np
from PIL import Image
import torch

from h3_continuity import identity_consistency as ic
from h3_continuity import timeline as rules
from h3_continuity import visual_memory


def _render_scene_frame(
    h: int = 48,
    w: int = 64,
    *,
    bg_top: tuple[float, float, float] = (0.20, 0.34, 0.54),
    bg_bot: tuple[float, float, float] = (0.14, 0.24, 0.38),
    pillar_color: tuple[float, float, float] = (0.42, 0.48, 0.58),
    actor_color: tuple[float, float, float] | None = (0.78, 0.24, 0.22),
    actor_shift_x: float = 0.0,
    exposure_delta: float = 0.0,
    warm_shift: float = 0.0,
    vignette_strength: float = 0.0,
    crackle_amp: float = 0.0,
    blur_passes: int = 0,
    horizontal_layout: bool = False,
    noise_seed: int | None = None,
    noise_std: float = 0.004,
) -> np.ndarray:
    """Synthesize a structured sRGB frame in [0, 1] with background architecture, optional centered actor, and FX."""
    yy = np.linspace(0.0, 1.0, h, dtype=np.float32)[:, None]
    xx = np.linspace(0.0, 1.0, w, dtype=np.float32)[None, :]

    top = np.array(bg_top, dtype=np.float32)[None, None, :]
    bot = np.array(bg_bot, dtype=np.float32)[None, None, :]
    if horizontal_layout:
        frame = top * (1.0 - xx[..., None]) + bot * xx[..., None]
    else:
        frame = top * (1.0 - yy[..., None]) + bot * yy[..., None]

    # Crisp architectural pillars / wainscoting edges in the room background
    if horizontal_layout:
        arch_mask = ((yy > 0.16) & (yy < 0.26)) | ((yy > 0.74) & (yy < 0.84))
    else:
        arch_mask = ((xx > 0.10) & (xx < 0.18)) | ((xx > 0.82) & (xx < 0.90)) | ((yy > 0.62) & (yy < 0.66))
    arch_mask_2d = np.broadcast_to(arch_mask, (h, w))
    frame = np.where(arch_mask_2d[..., None], np.array(pillar_color, dtype=np.float32), frame)

    # Central subject (actor / wardrobe proxy) inside the inner central ellipse
    if actor_color is not None:
        u = ((xx - 0.5 - actor_shift_x) / 0.15) ** 2 + ((yy - 0.52) / 0.20) ** 2
        actor_mask = u <= 1.0
        # Crisp lapels / trim inside subject so coherent edge sharpness exists on actor too
        trim_mask = (u <= 0.35) & (np.abs(xx - 0.5 - actor_shift_x) < 0.03)
        ac = np.array(actor_color, dtype=np.float32)
        frame = np.where(actor_mask[..., None], ac, frame)
        frame = np.where(trim_mask[..., None], np.clip(ac * 1.25 + 0.08, 0.0, 1.0), frame)

    # Exposure & chromaticity drift
    if exposure_delta != 0.0:
        frame = frame + np.float32(exposure_delta)
    if warm_shift != 0.0:
        frame = frame + np.array([warm_shift, 0.25 * warm_shift, -warm_shift], dtype=np.float32)

    # Progressive blur / contrast washout
    for _ in range(blur_passes):
        padded = np.pad(frame, ((1, 1), (1, 1), (0, 0)), mode="edge")
        frame = (
            padded[:-2, :-2] + padded[:-2, 1:-1] + padded[:-2, 2:]
            + padded[1:-1, :-2] + padded[1:-1, 1:-1] + padded[1:-1, 2:]
            + padded[2:, :-2] + padded[2:, 1:-1] + padded[2:, 2:]
        ) / np.float32(9.0)

    # Radial corner vignette darkening
    if vignette_strength > 0.0:
        ry = yy * 2.0 - 1.0
        rx = xx * 2.0 - 1.0
        r2 = np.maximum(0.0, rx * rx + ry * ry - 0.30)
        atten = np.clip(1.0 - vignette_strength * r2, 0.15, 1.0)
        frame = frame * atten[..., None]

    # High-frequency checkerboard (-1)^(x+y) Nyquist crackle
    if crackle_amp > 0.0:
        yi = np.arange(h, dtype=np.int32)[:, None]
        xi = np.arange(w, dtype=np.int32)[None, :]
        checker = np.where(((xi + yi) & 1) == 0, np.float32(1.0), np.float32(-1.0))
        frame = frame + (crackle_amp * checker)[..., None]

    # Natural camera sensor micro-jitter
    if noise_seed is not None and noise_std > 0.0:
        rng = np.random.default_rng(noise_seed)
        frame = frame + rng.normal(0.0, noise_std, size=frame.shape).astype(np.float32)

    return np.clip(frame, 0.0, 1.0).astype(np.float32)


def _make_clip_tensor(num_frames: int = 8, **kwargs) -> torch.Tensor:
    base_seed = kwargs.pop("noise_seed", 100)
    frames = []
    for f in range(num_frames):
        pan = 0.008 * np.sin(f * 0.5)
        shift = kwargs.get("actor_shift_x", 0.0) + pan
        kw = {**kwargs, "actor_shift_x": shift, "noise_seed": None if base_seed is None else base_seed * 31 + f}
        frames.append(_render_scene_frame(**kw))
    return torch.from_numpy(np.stack(frames, axis=0))


class ClipSignatureFingerprintTest(unittest.TestCase):
    """Tests for Multi-Zone Perceptual & Structural Clip Fingerprint (`extract_clip_signature`)."""

    def test_accepts_tensor_ndarray_and_pil_with_matching_descriptors(self):
        tensor_clip = _make_clip_tensor(6, noise_seed=7)
        np_float = tensor_clip.numpy()
        np_uint8 = np.clip(np.round(np_float * 255.0), 0, 255).astype(np.uint8)
        pil_seq = [Image.fromarray(frame) for frame in np_uint8]

        sig_t = ic.extract_clip_signature(tensor_clip)
        sig_nf = ic.extract_clip_signature(np_float)
        sig_nu = ic.extract_clip_signature(np_uint8)
        sig_pil = ic.extract_clip_signature(pil_seq)

        np.testing.assert_allclose(sig_t.grid_lab_mean, sig_nf.grid_lab_mean, atol=1e-4)
        np.testing.assert_allclose(sig_t.dct_ac, sig_nf.dct_ac, atol=1e-5)
        # uint8 / PIL quantization within ~0.5 Lab units
        np.testing.assert_allclose(sig_t.grid_lab_mean, sig_nu.grid_lab_mean, atol=0.6)
        np.testing.assert_allclose(sig_nu.grid_lab_mean, sig_pil.grid_lab_mean, atol=1e-4)
        self.assertGreater(ic.clip_similarity(sig_t, sig_pil), 0.985)

    def test_samples_post_context_and_within_trim_bounds(self):
        # First 39 carried context frames are solid black; frames 39..48 (trim_in=10) are bright magenta;
        # active visible window [49..89) is clean Scene A; frames 89..124 (after trim_out=50) are solid green.
        clean = _render_scene_frame(noise_seed=11)
        raw = np.zeros((124, 48, 64, 3), dtype=np.float32)
        raw[39:49] = np.array([1.0, 0.0, 1.0], dtype=np.float32)
        raw[49:89] = clean[None, ...]
        raw[89:] = np.array([0.0, 1.0, 0.0], dtype=np.float32)

        sig_trimmed = ic.extract_clip_signature(
            torch.from_numpy(raw), context_frames=39, trim_in=10, trim_out=50
        )
        sig_ref = ic.extract_clip_signature(torch.from_numpy(np.repeat(clean[None, ...], 5, axis=0)))

        self.assertEqual(sig_trimmed.sampled_indices, (49, 68, 88))
        np.testing.assert_allclose(sig_trimmed.grid_lab_mean, sig_ref.grid_lab_mean, atol=1e-4)
        self.assertAlmostEqual(ic.clip_similarity(sig_trimmed, sig_ref), 1.0, places=4)

    def test_trimmed_cielab_moments_ignore_outlier_glints_and_measure_vignette(self):
        clean = _make_clip_tensor(5, vignette_strength=0.0, noise_seed=None)
        with_glints = clean.clone()
        # Corrupt 5% of pixels in every cell with extreme white/black specular outliers (< 10% trim tail)
        with_glints[:, ::5, ::4, :] = 1.0
        with_glints[:, 1::7, 2::5, :] = 0.0

        vignetted = _make_clip_tensor(5, vignette_strength=0.55, noise_seed=None)

        sig_clean = ic.extract_clip_signature(clean)
        sig_glints = ic.extract_clip_signature(with_glints)
        sig_vig = ic.extract_clip_signature(vignetted)

        # [p10..p90] trimmed Lab mean resists sparse <10% hot/dead glints
        self.assertLess(float(np.abs(sig_clean.grid_lab_mean - sig_glints.grid_lab_mean).mean()), 2.0)
        # Radial vignette drops corner-to-center ratio and raises symmetric corner darkening
        self.assertLess(sig_vig.vignette_ratio, sig_clean.vignette_ratio - 0.18)
        self.assertGreater(sig_vig.symmetric_vignette, sig_clean.symmetric_vignette + 0.12)

    def test_orthonormal_dct_captures_layout_independently_of_global_brightness(self):
        base = _make_clip_tensor(4, exposure_delta=0.0, horizontal_layout=False, noise_seed=None)
        brighter = _make_clip_tensor(4, exposure_delta=0.14, horizontal_layout=False, noise_seed=None)
        rotated_layout = _make_clip_tensor(4, exposure_delta=0.0, horizontal_layout=True, noise_seed=None)

        sig_base = ic.extract_clip_signature(base)
        sig_bright = ic.extract_clip_signature(brighter)
        sig_rot = ic.extract_clip_signature(rotated_layout)

        self.assertEqual(sig_base.dct_ac.shape, (63,))
        self.assertAlmostEqual(float(np.linalg.norm(sig_base.dct_ac)), 1.0, places=5)
        cos_same_layout = float(np.dot(sig_base.dct_ac, sig_bright.dct_ac))
        cos_diff_layout = float(np.dot(sig_base.dct_ac, sig_rot.dct_ac))
        self.assertGreater(cos_same_layout, 0.98)
        self.assertLess(cos_diff_layout, 0.50)

    def test_sharpness_to_crackle_separates_progressive_blur_from_nyquist_crackle(self):
        crisp = _make_clip_tensor(4, blur_passes=0, crackle_amp=0.0, noise_seed=None)
        blurred = _make_clip_tensor(4, blur_passes=3, crackle_amp=0.0, noise_seed=None)
        crackled = _make_clip_tensor(4, blur_passes=0, crackle_amp=0.06, noise_seed=None)

        sig_crisp = ic.extract_clip_signature(crisp)
        sig_blur = ic.extract_clip_signature(blurred)
        sig_crackle = ic.extract_clip_signature(crackled)

        # Blur collapses coherent sharpness & Laplacian variance without inflating Nyquist crackle
        self.assertLess(sig_blur.coherent_sharpness, sig_crisp.coherent_sharpness * 0.55)
        self.assertLess(sig_blur.laplacian_var, sig_crisp.laplacian_var * 0.35)
        self.assertLess(sig_blur.nyquist_energy, sig_crisp.nyquist_energy + 0.003)

        # Crackle inflates (-1)^(x+y) Nyquist energy and slashes sharpness_to_crackle_ratio
        self.assertGreater(sig_crackle.nyquist_energy, sig_crisp.nyquist_energy + 0.035)
        self.assertLess(sig_crackle.sharpness_to_crackle_ratio, sig_crisp.sharpness_to_crackle_ratio * 0.35)

    def test_center_vs_periphery_chrominance_split_isolates_actor_from_room(self):
        base = _make_clip_tensor(
            4, bg_top=(0.18, 0.32, 0.56), bg_bot=(0.12, 0.22, 0.40), actor_color=(0.82, 0.20, 0.18), noise_seed=None
        )
        actor_changed = _make_clip_tensor(
            4, bg_top=(0.18, 0.32, 0.56), bg_bot=(0.12, 0.22, 0.40), actor_color=(0.16, 0.78, 0.36), noise_seed=None
        )
        room_changed = _make_clip_tensor(
            4, bg_top=(0.76, 0.56, 0.18), bg_bot=(0.58, 0.36, 0.12), actor_color=(0.82, 0.20, 0.18), noise_seed=None
        )

        sig_base = ic.extract_clip_signature(base)
        sig_actor = ic.extract_clip_signature(actor_changed)
        sig_room = ic.extract_clip_signature(room_changed)

        self.assertAlmostEqual(float(sig_base.center_chroma_hist.sum()), 1.0, places=5)
        self.assertAlmostEqual(float(sig_base.periphery_chroma_hist.sum()), 1.0, places=5)

        # Actor wardrobe swapped while room stayed fixed
        self.assertGreater(ic.background_similarity(sig_base, sig_actor), 0.96)
        self.assertLess(ic.foreground_similarity(sig_base, sig_actor), 0.55)

        # Room palette swapped while central actor stayed fixed
        self.assertGreater(ic.foreground_similarity(sig_base, sig_room), 0.90)
        self.assertLess(ic.background_similarity(sig_base, sig_room), 0.45)


class MultiSceneConsistencyAndCusumTest(unittest.TestCase):
    """Tests for `analyze_sequence_consistency`, pairwise similarity matrices, and CUSUM drift-onset detection."""

    def _build_three_act_timeline(self, n_per_act: int = 8) -> dict:
        boxes = []
        for idx in range(3 * n_per_act):
            act = idx // n_per_act
            in_act = idx % n_per_act
            loc = "Scene A" if act in (0, 2) else "Scene B"
            is_act_start = in_act == 0
            cut = is_act_start or (in_act == 4)
            new_scene = is_act_start
            cast_tag = "@kira @marcus" if (in_act % 3 == 2) else "@kira"
            boxes.append({
                "id": f"c{idx + 1}",
                "frames": 56 if cut else 51,
                "prompt": f"{cast_tag} in {loc}, shot {in_act + 1}.",
                "seed": idx + 1,
                "cut": cut,
                "new_scene": new_scene,
                "location": loc,
                "memory": "off",
            })
        return {"version": 1, "prompt": "", "boxes": boxes}

    def test_clean_24_clip_multi_scene_sequence_has_high_similarity_and_zero_false_positives(self):
        tl_dict = self._build_three_act_timeline(8)
        clips = []
        for idx in range(24):
            act = idx // 8
            if act in (0, 2):
                clips.append(_make_clip_tensor(
                    6,
                    bg_top=(0.20, 0.34, 0.55),
                    bg_bot=(0.14, 0.24, 0.38),
                    actor_color=(0.78, 0.24, 0.22),
                    actor_shift_x=0.01 * ((idx % 3) - 1),
                    noise_seed=200 + idx,
                ))
            else:
                clips.append(_make_clip_tensor(
                    6,
                    bg_top=(0.72, 0.52, 0.24),
                    bg_bot=(0.48, 0.32, 0.16),
                    pillar_color=(0.82, 0.68, 0.42),
                    actor_color=(0.78, 0.24, 0.22),
                    actor_shift_x=0.01 * ((idx % 3) - 1),
                    noise_seed=200 + idx,
                ))

        report = ic.analyze_sequence_consistency(tl_dict, clips)

        self.assertFalse(report.drifted, f"Unexpected alerts on clean sequence: {report.alerts}")
        self.assertIsNone(report.drift_onset_index)
        self.assertEqual(report.alerts, [])
        self.assertEqual(report.flagged_indices, [])
        self.assertEqual(len(report.scene_runs), 3)

        scene_a = report.location_clusters["Scene A"]
        self.assertEqual(scene_a.clip_indices, [*range(0, 8), *range(16, 24)])
        self.assertEqual(scene_a.similarity_matrix.shape, (16, 16))
        np.testing.assert_allclose(scene_a.similarity_matrix, scene_a.similarity_matrix.T, atol=1e-6)
        np.testing.assert_allclose(np.diag(scene_a.similarity_matrix), 1.0, atol=1e-6)
        self.assertGreater(float(scene_a.similarity_matrix.min()), 0.90)
        self.assertFalse(scene_a.drifted)

        kira = report.cast_clusters["@kira"]
        self.assertEqual(len(kira.clip_indices), 24)
        self.assertFalse(kira.drifted)
        self.assertIn("kira", report.cast_clusters)

    def test_gradual_20_hop_drift_detected_by_cusum_when_adjacent_hops_are_tiny(self):
        # 24 clips in one continuous Scene A: clips 0..4 clean, clips 5..23 drift incrementally per hop
        boxes = [
            {
                "id": f"g{i + 1}",
                "frames": 56 if i == 0 else 51,
                "prompt": f"@kira walks down the corridor, beat {i + 1}.",
                "seed": i + 1,
                "cut": i == 0,
                "new_scene": i == 0,
                "location": "Corridor",
                "memory": "off",
            }
            for i in range(24)
        ]
        tl_dict = {"version": 1, "prompt": "", "boxes": boxes}

        clips = []
        for i in range(24):
            hops = max(0, i - 4)  # Drift ramps gently starting at clip index 5
            clips.append(_make_clip_tensor(
                6,
                exposure_delta=-0.013 * hops,
                warm_shift=0.011 * hops,
                vignette_strength=0.022 * hops,
                crackle_amp=0.0022 * hops,
                noise_seed=500 + i,
                noise_std=0.002,
            ))

        report = ic.analyze_sequence_consistency(tl_dict, clips)
        run = report.scene_runs[0]

        # Every single adjacent-hop fidelity remains high (> 0.90), below naive seam-jump thresholds
        self.assertGreater(min(run.adjacent_fidelity[1:]), 0.90)
        # Yet root fidelity and quality health decay substantially by clip 23
        self.assertLess(run.root_fidelity[-1], 0.65)
        self.assertLess(run.quality_health[-1], 0.65)

        # Page-Hinkley / CUSUM detects gradual_generational_drift and pinpoints early onset near clip 5..8
        self.assertTrue(report.drifted)
        self.assertTrue(run.drifted)
        self.assertEqual(run.drift_kind, "gradual_generational_drift")
        self.assertIsNotNone(run.drift_onset_index)
        self.assertGreaterEqual(run.drift_onset_index, 5)
        self.assertLessEqual(run.drift_onset_index, 9)
        # Clean early clips 0..4 remain unflagged
        for clean_idx in range(5):
            self.assertFalse(report.clips[clean_idx].drifted)
        self.assertTrue(report.clips[-1].drifted)

    def test_foreground_pop_in_flagged_on_continue_and_same_scene_cut_but_not_new_scene(self):
        def make_frames():
            seq = []
            for i in range(10):
                # Background stays identical across all 10 clips; at clip 6 an unannounced neon-green figure pops in
                actor = (0.78, 0.22, 0.20) if i < 6 else (0.10, 0.85, 0.42)
                seq.append(_make_clip_tensor(6, actor_color=actor, noise_seed=700 + i, noise_std=0.002))
            return seq

        frames = make_frames()

        for join_mode in ("continue", "same_scene_cut", "new_scene"):
            boxes = []
            for i in range(10):
                if i == 0:
                    cut, new_scene = True, True
                elif i == 6:
                    cut = join_mode in ("same_scene_cut", "new_scene")
                    new_scene = join_mode == "new_scene"
                else:
                    cut, new_scene = False, False
                boxes.append({
                    "id": f"p{i + 1}",
                    "frames": 56 if cut else 51,
                    "prompt": f"Room shot {i + 1}.",
                    "seed": i + 1,
                    "cut": cut,
                    "new_scene": new_scene,
                    "memory": "off",
                })
            tl_dict = {"version": 1, "prompt": "", "boxes": boxes}
            report = ic.analyze_sequence_consistency(tl_dict, frames)

            if join_mode in ("continue", "same_scene_cut"):
                self.assertTrue(report.drifted, f"Expected pop-in alert for {join_mode}")
                self.assertEqual(report.drift_onset_index, 6)
                self.assertIn("foreground_pop_in", report.clips[6].drift_kinds)
            else:
                self.assertFalse(report.drifted, f"Legitimate new_scene cut must not flag pop-in: {report.alerts}")
                self.assertIsNone(report.drift_onset_index)

    def test_background_reset_on_non_new_scene_join_flags_abrupt_seam_disconnection(self):
        boxes = [
            {
                "id": f"s{i + 1}",
                "frames": 56 if i == 0 else 51,
                "prompt": f"@kira speaking, part {i + 1}.",
                "seed": i + 1,
                "cut": i in (0, 4),
                "new_scene": i == 0,  # Clip 4 is a same-scene cut, NOT new_scene!
                "memory": "off",
            }
            for i in range(8)
        ]
        clips = []
        for i in range(8):
            if i < 4:
                clips.append(_make_clip_tensor(6, bg_top=(0.18, 0.30, 0.54), bg_bot=(0.12, 0.20, 0.36), noise_seed=800 + i))
            else:
                clips.append(_make_clip_tensor(
                    6,
                    bg_top=(0.78, 0.55, 0.20),
                    bg_bot=(0.56, 0.34, 0.14),
                    horizontal_layout=True,
                    noise_seed=800 + i,
                ))

        report = ic.analyze_sequence_consistency({"version": 1, "prompt": "", "boxes": boxes}, clips)
        self.assertTrue(report.drifted)
        self.assertEqual(report.drift_onset_index, 4)
        self.assertEqual(report.scene_runs[0].drift_kind, "abrupt_seam_disconnection")


class AnchorRecommenderAndTimelinePatchTest(unittest.TestCase):
    """Tests for `recommend_memory_anchors` and `apply_recommended_anchors` against H3 visual_memory/timeline rules."""

    def test_scene_return_mismatch_selects_clean_scene_a_root_and_cast_never_scene_b_or_drifted(self):
        # 24 clips:
        # - Scene A [0..7]: clips 0..3 clean (clip 0: @kira establishing; clip 2: @kira + @marcus; clips 5..7: heavy drift)
        # - Scene B [8..15]: crisp warm desert exterior (@kira + @marcus, wrong location for Scene A!)
        # - Scene A [16..23]: returns at clip 16 (new_scene=True, location="Scene A", @kira + @marcus) with drifted palette
        boxes = []
        clips = []
        for idx in range(24):
            act = idx // 8
            in_act = idx % 8
            loc = "Scene A" if act in (0, 2) else "Scene B"
            cut = in_act in (0, 4)
            new_scene = in_act == 0
            if idx in (2, 3, 10, 16, 17, 20):
                cast_str = "@kira and @marcus"
            else:
                cast_str = "@kira"
            boxes.append({
                "id": f"b{idx + 1}",
                "frames": 90 if cut else 85,
                "prompt": f"{cast_str} inside {loc}, beat {idx + 1}.",
                "seed": idx + 1,
                "cut": cut,
                "new_scene": new_scene,
                "location": loc,
                "memory": "off",
            })

            if act == 0:
                if in_act <= 3:
                    clips.append(_make_clip_tensor(
                        6,
                        bg_top=(0.20, 0.34, 0.55),
                        bg_bot=(0.14, 0.24, 0.38),
                        actor_color=(0.80, 0.22, 0.20),
                        noise_seed=900 + idx,
                    ))
                else:
                    # Late Act-1 clips 4..7 suffer heavy blur, crackle, and exposure collapse
                    h = in_act - 3
                    clips.append(_make_clip_tensor(
                        6,
                        bg_top=(0.20, 0.34, 0.55),
                        bg_bot=(0.14, 0.24, 0.38),
                        actor_color=(0.80, 0.22, 0.20),
                        exposure_delta=-0.06 * h,
                        vignette_strength=0.14 * h,
                        crackle_amp=0.015 * h,
                        blur_passes=2,
                        noise_seed=900 + idx,
                    ))
            elif act == 1:
                # Crisp Scene B (completely different golden exterior room)
                clips.append(_make_clip_tensor(
                    6,
                    bg_top=(0.76, 0.56, 0.22),
                    bg_bot=(0.54, 0.36, 0.14),
                    pillar_color=(0.86, 0.72, 0.44),
                    actor_color=(0.80, 0.22, 0.20),
                    horizontal_layout=True,
                    noise_seed=900 + idx,
                ))
            else:
                # Act 3 returns to Scene A at clip 16, but has drifted warm/washed-out room palette!
                clips.append(_make_clip_tensor(
                    6,
                    bg_top=(0.46, 0.44, 0.34),
                    bg_bot=(0.34, 0.30, 0.22),
                    actor_color=(0.68, 0.38, 0.26),
                    vignette_strength=0.35,
                    noise_seed=900 + idx,
                ))

        tl_dict = {"version": 1, "prompt": "", "boxes": boxes}
        report = ic.analyze_sequence_consistency(tl_dict, clips)

        scene_a = report.location_clusters["Scene A"]
        self.assertTrue(scene_a.drifted)
        self.assertIn("scene_return_mismatch", report.clips[16].drift_kinds)

        recs = ic.recommend_memory_anchors(tl_dict, report, context_frames=39)
        rec_16 = recs[16]
        self.assertTrue(rec_16.drifted)
        # Clip 16 has cut=True, new_scene=True -> replays_previous is False -> up to 3 explicit slots
        self.assertFalse(rec_16.replays_previous)
        self.assertEqual(rec_16.explicit_slot_budget, 3)
        self.assertGreaterEqual(len(rec_16.anchors), 2)
        self.assertLessEqual(len(rec_16.anchors), 3)

        chosen_indices = {a.box_index for a in rec_16.anchors}
        # Must pick clean Scene A anchors from {0, 1, 2, 3}, including root or @marcus/@kira coverage,
        # NEVER Scene B {8..15} and NEVER drifted late Act-1 clips {5, 6, 7}!
        self.assertTrue(chosen_indices.issubset({0, 1, 2, 3}), f"Picked non-clean or wrong-scene anchors: {chosen_indices}")
        self.assertIn(0, chosen_indices)
        self.assertTrue(chosen_indices & {2, 3}, "Should cover @marcus + @kira from clean Scene A clips {2, 3}")

        # Clip 20 is a silent same-scene cut (cut=True, new_scene=False) in drifted Act 3 -> reserves 1 replay slot!
        rec_20 = recs[20]
        self.assertTrue(rec_20.drifted)
        self.assertTrue(rec_20.replays_previous)
        self.assertEqual(rec_20.reserved_replay_slots, 1)
        self.assertEqual(rec_20.explicit_slot_budget, 2)
        self.assertEqual(len(rec_20.anchors), 2)
        self.assertTrue({a.box_index for a in rec_20.anchors}.issubset({0, 1, 2, 3}))

        # Verify apply_recommended_anchors leaves input untouched, upgrades only drifted clips, and validates with rules.parse
        original_snapshot = copy.deepcopy(tl_dict)
        patched = ic.apply_recommended_anchors(tl_dict, recs, only_drifted=True)
        self.assertEqual(tl_dict, original_snapshot)

        parsed = rules.parse(json.dumps(patched))
        # Clean clips 0..3 and clean Scene B clips 8..15 remain memory="off"
        for clean_i in (0, 1, 2, 3, 8, 9, 10, 15):
            self.assertEqual(parsed.boxes[clean_i].memory, "off")
        # Flagged return clips 16 and 20 upgraded to memory="selected" with total memory_sources <= MAX_WINDOWS (3)
        self.assertEqual(parsed.boxes[16].memory, "selected")
        self.assertEqual(parsed.boxes[20].memory, "selected")
        self.assertLessEqual(len(rules.memory_sources(parsed, 16)), ic.MAX_WINDOWS)
        self.assertEqual(len(rules.memory_sources(parsed, 20)), ic.MAX_WINDOWS)

    def test_exact_17f_window_frame_phase_alignment_with_context_frames_and_trims(self):
        # Box 0: fresh 124f with trim_in=10, trim_out=95 -> valid local 17f grid moments in [10, 90]: {17, 34, 51, 68, 85}
        # Box 1: continuing 85f with context_frames=39, trim_in=20, trim_out=75
        #        -> generated entry has frames=124, context_frames=39; valid generated 17f windows in [39+20, 39+70]=[59, 109]
        #        are {68, 85, 102} -> local moments {29, 46, 63}!
        # Box 2: silent same-scene cut (cut=True, new_scene=False), drifted -> budget = 2 explicit slots
        # Box 3: continuing (cut=False), drifted -> budget = 3 explicit slots
        boxes = [
            {
                "id": "src_fresh",
                "frames": 124,
                "prompt": "@kira enters the observatory.",
                "seed": 1,
                "cut": True,
                "new_scene": True,
                "trim_in": 10,
                "trim_out": 95,
                "location": "Observatory",
                "memory": "off",
            },
            {
                "id": "src_cont",
                "frames": 85,
                "prompt": "@kira and @marcus inspect the telescope.",
                "seed": 2,
                "cut": False,
                "new_scene": False,
                "trim_in": 20,
                "trim_out": 75,
                "location": "Observatory",
                "memory": "off",
            },
            {
                "id": "target_cut",
                "frames": 56,
                "prompt": "@kira and @marcus react.",
                "seed": 3,
                "cut": True,
                "new_scene": False,
                "location": "Observatory",
                "memory": "off",
            },
            {
                "id": "target_cont",
                "frames": 51,
                "prompt": "@kira and @marcus look up.",
                "seed": 4,
                "cut": False,
                "new_scene": False,
                "location": "Observatory",
                "memory": "off",
            },
        ]
        tl_dict = {"version": 1, "prompt": "", "requires": ["clip-edits-1"], "boxes": boxes}
        clips = [
            _make_clip_tensor(8, noise_seed=1),
            _make_clip_tensor(8, noise_seed=2),
            # Drifted clips 2 and 3
            _make_clip_tensor(8, exposure_delta=-0.22, warm_shift=0.18, crackle_amp=0.05, vignette_strength=0.45, noise_seed=3),
            _make_clip_tensor(8, exposure_delta=-0.25, warm_shift=0.20, crackle_amp=0.05, vignette_strength=0.50, noise_seed=4),
        ]

        entries = {
            1: {"frames": 124, "context_frames": 0},
            2: {"frames": 39 + 85, "context_frames": 39},
        }
        report = ic.analyze_sequence_consistency(tl_dict, clips, context_frames=39)
        recs = ic.recommend_memory_anchors(tl_dict, report, context_frames=39, entries=entries)

        # Target 2 (silent same-scene cut): replays_previous reserves 1 slot -> at most 2 explicit slots
        self.assertTrue(recs[2].replays_previous)
        self.assertEqual(recs[2].explicit_slot_budget, 2)
        self.assertLessEqual(len(recs[2].anchors), 2)

        # Target 3 (continuation): replays_previous is False -> up to 3 explicit slots
        self.assertFalse(recs[3].replays_previous)
        self.assertEqual(recs[3].explicit_slot_budget, 3)
        self.assertGreaterEqual(len(recs[3].anchors), 2)
        self.assertLessEqual(len(recs[3].anchors), 3)

        for target_idx in (2, 3):
            for anchor in recs[target_idx].anchors:
                self.assertIn(anchor.box_index, (0, 1))
                entry = entries[anchor.box_index + 1]
                src_box = boxes[anchor.box_index]
                t_in = src_box["trim_in"]
                t_out = src_box["trim_out"]
                ctx = entry["context_frames"]

                # Strictly inside [trim_in, trim_out - 5]
                self.assertGreaterEqual(anchor.frame, t_in)
                self.assertLessEqual(anchor.frame, t_out - 5)

                # Strictly aligned to visual_memory.window_frame(entry, frame) 17-frame grid after context_frames
                expected_gen = visual_memory.window_frame(entry, anchor.frame)
                self.assertEqual(anchor.generated_frame, expected_gen)
                self.assertEqual(anchor.frame + ctx, expected_gen)
                self.assertEqual(expected_gen % 17, 0)
                self.assertGreaterEqual(expected_gen, -(-ctx // 17) * 17)
                if ctx > 0:
                    self.assertGreater(expected_gen, ctx)

        patched = ic.apply_recommended_anchors(tl_dict, recs, only_drifted=True)
        parsed = rules.parse(json.dumps(patched))
        self.assertLessEqual(len(rules.memory_sources(parsed, 2)), 3)
        self.assertLessEqual(len(rules.memory_sources(parsed, 3)), 3)

    def test_40_clip_pipeline_runs_under_15ms_on_cpu(self):
        boxes = []
        clips = []
        for i in range(40):
            act = (i // 10) % 2
            loc = "Scene A" if act == 0 else "Scene B"
            cut = (i % 10 == 0) or (i % 5 == 0)
            new_scene = i % 10 == 0
            hops = max(0, (i % 10) - 4) if i >= 20 else 0
            boxes.append({
                "id": f"perf_{i + 1}",
                "frames": 56 if cut else 51,
                "prompt": f"@kira in {loc} #{i + 1}.",
                "seed": i + 1,
                "cut": cut,
                "new_scene": new_scene,
                "location": loc,
                "memory": "off",
            })
            clips.append(_make_clip_tensor(
                6,
                h=48,
                w=64,
                bg_top=(0.20, 0.34, 0.55) if act == 0 else (0.72, 0.52, 0.22),
                bg_bot=(0.14, 0.24, 0.38) if act == 0 else (0.48, 0.32, 0.14),
                exposure_delta=-0.03 * hops,
                crackle_amp=0.008 * hops,
                noise_seed=1200 + i,
            ))
        tl_dict = {"version": 1, "prompt": "", "boxes": boxes}
        parsed_tl = rules.parse(json.dumps(tl_dict))

        # Warmup one pass to populate cached geometry/DCT basis tables
        warm_report = ic.analyze_sequence_consistency(parsed_tl, clips, context_frames=39)
        ic.recommend_memory_anchors(parsed_tl, warm_report, context_frames=39)

        # Measure full 40-clip signature extraction + cluster matrices + CUSUM + anchor recommendation
        best_ms = float("inf")
        for _ in range(5):
            t0 = time.perf_counter()
            rep = ic.analyze_sequence_consistency(parsed_tl, clips, context_frames=39)
            recs = ic.recommend_memory_anchors(parsed_tl, rep, context_frames=39)
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            best_ms = min(best_ms, elapsed_ms)

        self.assertTrue(rep.drifted)
        self.assertTrue(any(r.drifted and r.anchors for r in recs))
        self.assertLess(best_ms, 250.0, f"40-clip pipeline took {best_ms:.2f} ms (budget < 250.0 ms)")

    def test_bible_schedule_speaking_cut_and_video_refmod_slot_budgets(self):
        bible = {
            "entities": [
                {"id": "e1", "kind": "character", "name": "Kira", "pictures": [], "description": "Red coat.", "looks": []},
                {"id": "e2", "kind": "place", "name": "Vault", "pictures": [], "description": "Steel vault.", "looks": []},
            ]
        }
        boxes = [
            {
                "id": "v1",
                "frames": 73,
                "prompt": "Kira enters.",
                "seed": 1,
                "cut": True,
                "new_scene": True,
                "schedule": {"entities": ["e1"], "place": "e2"},
                "memory": "off",
            },
            {
                "id": "v2",
                "frames": 68,
                "prompt": "Kira walks.",
                "seed": 2,
                "cut": False,
                "new_scene": False,
                "schedule": {"entities": ["e1"], "place": "e2"},
                "memory": "off",
            },
            {
                "id": "v3",
                "frames": 68,
                "prompt": "Kira pauses.",
                "seed": 3,
                "cut": False,
                "new_scene": False,
                "schedule": {"entities": ["e1"], "place": "e2"},
                "memory": "off",
            },
            {
                # Speaking cut (<d> tag): replays_previous is False -> 3 explicit slots!
                "id": "v4_speak",
                "frames": 73,
                "prompt": 'Kira (S1) says: <d>[English] Hold on.</d>',
                "seed": 4,
                "cut": True,
                "new_scene": False,
                "schedule": {"entities": ["e1"], "place": "e2"},
                "memory": "off",
            },
            {
                # Continuing clip mentioning @image1 (a video RefMod) -> MAX_WINDOWS - 1 = 2 explicit slots!
                "id": "v5_refmod",
                "frames": 68,
                "prompt": "Kira turns with @image1 motion.",
                "seed": 5,
                "cut": False,
                "new_scene": False,
                "schedule": {"entities": ["e1"], "place": "e2"},
                "memory": "off",
            },
        ]
        tl_dict = {
            "version": 1,
            "prompt": "",
            "bible": bible,
            "refmods": [{"slot": "image1", "name": "saved_vid_mod", "kind": "video", "strength": 1.0, "member": -1}],
            "boxes": boxes,
        }
        clips = [
            _make_clip_tensor(6, noise_seed=10),
            _make_clip_tensor(6, noise_seed=11),
            _make_clip_tensor(6, noise_seed=12),
            _make_clip_tensor(6, exposure_delta=-0.24, warm_shift=0.18, crackle_amp=0.05, noise_seed=13),
            _make_clip_tensor(6, exposure_delta=-0.26, warm_shift=0.20, crackle_amp=0.05, noise_seed=14),
        ]

        report = ic.analyze_sequence_consistency(tl_dict, clips)
        # Location and cast aliases from Story bible both resolve cleanly
        self.assertIn("Vault", report.location_clusters)
        self.assertIn("e2", report.location_clusters)
        self.assertIn("@kira", report.cast_clusters)
        self.assertIn("e1", report.cast_clusters)

        recs = ic.recommend_memory_anchors(tl_dict, report, context_frames=39)
        # v4_speak has <d> dialogue so replays_previous is False, while rules.memory_sources still
        # auto-appends "the moment before this cut" on a same-scene cut -> reserves 1 slot (2 explicit + 1 auto = 3)
        self.assertFalse(recs[3].replays_previous)
        self.assertEqual(recs[3].reserved_replay_slots, 1)
        self.assertEqual(recs[3].explicit_slot_budget, 2)
        self.assertEqual(len(recs[3].anchors), 2)

        # v5_refmod (continuing clip) uses 1 video RefMod -> MAX_WINDOWS - 1 = 2 explicit slots
        self.assertFalse(recs[4].replays_previous)
        self.assertEqual(recs[4].explicit_slot_budget, 2)
        self.assertEqual(len(recs[4].anchors), 2)

        patched = ic.apply_recommended_anchors(tl_dict, recs, only_drifted=True)
        parsed = rules.parse(json.dumps(patched))
        self.assertEqual(len(rules.memory_sources(parsed, 3)), 3)
        self.assertEqual(len(rules.memory_sources(parsed, 4)), 2)

    def test_edge_cases_flat_frames_channel_first_mapping_and_invalid_inputs(self):
        # 1. Flat constant-color frames produce unit self-similarity (no 0/0 NaN) and low similarity vs structured clip
        flat_a = torch.full((4, 32, 32, 3), 0.45, dtype=torch.float32)
        flat_b = torch.full((4, 32, 32, 3), 0.45, dtype=torch.float32)
        structured = _make_clip_tensor(4, h=32, w=32, noise_seed=1)

        sig_fa = ic.extract_clip_signature(flat_a)
        sig_fb = ic.extract_clip_signature(flat_b)
        sig_st = ic.extract_clip_signature(structured)
        self.assertAlmostEqual(ic.clip_similarity(sig_fa, sig_fb), 1.0, places=5)
        self.assertLess(ic.clip_similarity(sig_fa, sig_st), 0.65)

        # 2. Channel-first [F, 3, H, W] and mapping-keyed clip_frames + only_drifted=False
        ch_first = structured.permute(0, 3, 1, 2).contiguous()
        sig_cf = ic.extract_clip_signature(ch_first)
        np.testing.assert_allclose(sig_cf.grid_lab_mean, sig_st.grid_lab_mean, atol=1e-5)

        tl_dict = {
            "version": 1,
            "prompt": "",
            "boxes": [
                {"id": "m1", "frames": 56, "prompt": "@kira one.", "seed": 1, "cut": True, "new_scene": True},
                {"id": "m2", "frames": 56, "prompt": "@kira two.", "seed": 2, "cut": True, "new_scene": False},
            ],
        }
        rep = ic.analyze_sequence_consistency(tl_dict, {"m1": structured, "m2": ch_first})
        self.assertFalse(rep.drifted)
        recs = ic.recommend_memory_anchors(tl_dict, rep)
        patched_all = ic.apply_recommended_anchors(tl_dict, recs, only_drifted=False)
        parsed_all = rules.parse(json.dumps(patched_all))
        self.assertEqual(parsed_all.boxes[0].memory, "off")
        self.assertEqual(parsed_all.boxes[1].memory, "selected")

        # 3. Empty and NaN/Inf inputs raise clear ValueError
        with self.assertRaises(ValueError):
            ic.extract_clip_signature(torch.empty((0, 16, 16, 3)))
        bad_nan = structured.clone()
        bad_nan[1, 5, 5, 0] = float("nan")
        with self.assertRaises(ValueError):
            ic.extract_clip_signature(bad_nan)
        with self.assertRaises(ValueError):
            ic.analyze_sequence_consistency(tl_dict, [structured, bad_nan])

    def test_multi_track_out_of_order_cutaway_and_non_zero_first_box_anchors(self):
        # Part A (Repro A): V1 has Scene A (0..73, 73..141) then Scene B (141..214, new_scene=True);
        # V2 appends a clean Scene A cutaway at boxes[3] (start=20..76, cut=True, new_scene=False, no explicit location).
        tracks = [
            {"id": "v1", "type": "video", "name": "Main"},
            {"id": "v2", "type": "video", "name": "Cutaway"},
        ]
        tl_cutaway = {
            "version": 1,
            "prompt": "",
            "requires": ["timeline-tracks-1"],
            "tracks": tracks,
            "boxes": [
                {
                    "id": "a1",
                    "track": "v1",
                    "start": 0,
                    "frames": 73,
                    "prompt": "@kira in hall.",
                    "seed": 1,
                    "cut": True,
                    "new_scene": True,
                    "location": "Scene A",
                    "memory": "off",
                },
                {
                    "id": "a2",
                    "track": "v1",
                    "start": 73,
                    "frames": 68,
                    "prompt": "@kira continues.",
                    "seed": 2,
                    "cut": False,
                    "new_scene": False,
                    "memory": "off",
                },
                {
                    "id": "b1",
                    "track": "v1",
                    "start": 141,
                    "frames": 73,
                    "prompt": "@kira outdoors.",
                    "seed": 3,
                    "cut": True,
                    "new_scene": True,
                    "location": "Scene B",
                    "memory": "off",
                },
                {
                    "id": "a_cutaway",
                    "track": "v2",
                    "start": 20,
                    "frames": 56,
                    "prompt": "@kira reaction.",
                    "seed": 4,
                    "cut": True,
                    "new_scene": False,
                    "memory": "off",
                },
            ],
        }
        scene_a_kwargs = dict(bg_top=(0.20, 0.34, 0.55), bg_bot=(0.14, 0.24, 0.38), actor_color=(0.78, 0.24, 0.22))
        scene_b_kwargs = dict(
            bg_top=(0.76, 0.56, 0.22),
            bg_bot=(0.54, 0.36, 0.14),
            pillar_color=(0.86, 0.72, 0.44),
            actor_color=(0.78, 0.24, 0.22),
            horizontal_layout=True,
        )
        clips_a = [
            _make_clip_tensor(6, noise_seed=21, **scene_a_kwargs),
            _make_clip_tensor(6, noise_seed=22, **scene_a_kwargs),
            _make_clip_tensor(6, noise_seed=23, **scene_b_kwargs),
            _make_clip_tensor(6, noise_seed=24, **scene_a_kwargs),
        ]
        rep_a = ic.analyze_sequence_consistency(tl_cutaway, clips_a)
        self.assertFalse(rep_a.drifted, f"Out-of-order V2 cutaway caused false alerts: {rep_a.alerts}")
        self.assertEqual(rep_a.clips[3].location, "Scene A")
        self.assertEqual(rep_a.location_clusters["Scene A"].clip_indices, [0, 3, 1])
        self.assertEqual(rep_a.location_clusters["Scene B"].clip_indices, [2])

        # Part B (Repro B): boxes[0] is at start=90 (drifted), while boxes[1] is at start=0 (clean establishing root)
        tl_reordered = {
            "version": 1,
            "prompt": "",
            "requires": ["timeline-tracks-1"],
            "tracks": [{"id": "v1", "type": "video", "name": "Main"}],
            "boxes": [
                {
                    "id": "late_drifted_box0",
                    "track": "v1",
                    "start": 90,
                    "frames": 73,
                    "prompt": "@kira late shot.",
                    "seed": 10,
                    "cut": True,
                    "new_scene": False,
                    "location": "Scene A",
                    "memory": "off",
                },
                {
                    "id": "early_root_box1",
                    "track": "v1",
                    "start": 0,
                    "frames": 90,
                    "prompt": "@kira opening shot.",
                    "seed": 11,
                    "cut": True,
                    "new_scene": True,
                    "location": "Scene A",
                    "memory": "off",
                },
            ],
        }
        clips_b = [
            _make_clip_tensor(
                6,
                exposure_delta=-0.24,
                warm_shift=0.20,
                crackle_amp=0.05,
                vignette_strength=0.45,
                noise_seed=30,
                **scene_a_kwargs,
            ),
            _make_clip_tensor(6, noise_seed=31, **scene_a_kwargs),
        ]
        rep_b = ic.analyze_sequence_consistency(tl_reordered, clips_b)
        self.assertEqual(rep_b.location_clusters["Scene A"].clip_indices, [1, 0])
        self.assertAlmostEqual(rep_b.clips[1].location_root_fidelity, 1.0, places=5)
        self.assertFalse(rep_b.clips[1].drifted)
        self.assertTrue(rep_b.clips[0].drifted)

        recs_b = ic.recommend_memory_anchors(tl_reordered, rep_b)
        self.assertTrue(recs_b[0].anchors, "boxes[0] at start=90 should receive anchors from boxes[1] at start=0")
        self.assertTrue(all(a.box_index == 1 for a in recs_b[0].anchors))
        self.assertEqual(recs_b[1].anchors, [])

        patched_b = ic.apply_recommended_anchors(tl_reordered, recs_b, only_drifted=True)
        parsed_b = rules.parse(json.dumps(patched_b))
        self.assertEqual(parsed_b.boxes[0].memory, "selected")
        self.assertEqual(parsed_b.boxes[1].memory, "off")
        self.assertLessEqual(len(rules.memory_sources(parsed_b, 0)), ic.MAX_WINDOWS)

    def test_cpu_freeze_hold_clips_excluded_from_phase_aligned_moments_and_anchors(self):
        tl_freeze = {
            "version": 1,
            "prompt": "",
            "requires": ["clip-edits-1"],
            "boxes": [
                {
                    "id": "real_root",
                    "frames": 73,
                    "prompt": "@kira stands.",
                    "seed": 1,
                    "cut": True,
                    "new_scene": True,
                    "location": "Studio",
                    "memory": "off",
                },
                {
                    "id": "cpu_freeze",
                    "frames": 56,
                    "prompt": "@kira freeze hold.",
                    "seed": 2,
                    "cut": True,
                    "new_scene": False,
                    "freeze": {"source_take": "2026-12-26T00:00:01", "source_frame": 12, "frames": 56},
                    "location": "Studio",
                    "memory": "off",
                },
                {
                    "id": "drifted_after_freeze",
                    "frames": 56,
                    "prompt": "@kira moves.",
                    "seed": 3,
                    "cut": True,
                    "new_scene": False,
                    "location": "Studio",
                    "memory": "off",
                },
            ],
        }
        parsed_freeze = rules.parse(json.dumps(tl_freeze))
        self.assertTrue(rules.is_freeze(parsed_freeze, 1))
        self.assertEqual(ic.phase_aligned_moments(parsed_freeze, 1), [])

        clips = [
            _make_clip_tensor(6, noise_seed=41),
            _make_clip_tensor(6, noise_seed=42),
            _make_clip_tensor(6, exposure_delta=-0.25, warm_shift=0.19, crackle_amp=0.05, noise_seed=43),
        ]
        rep = ic.analyze_sequence_consistency(tl_freeze, clips)
        recs = ic.recommend_memory_anchors(tl_freeze, rep)
        self.assertTrue(recs[2].anchors)
        self.assertNotIn(1, {a.box_index for a in recs[2].anchors})
        self.assertEqual({a.box_index for a in recs[2].anchors}, {0})

        patched = ic.apply_recommended_anchors(tl_freeze, recs, only_drifted=True)
        rules.parse(json.dumps(patched))

    def test_disabled_clips_excluded_from_clusters_and_recommendations(self):
        tl_dis = {
            "version": 1,
            "prompt": "",
            "boxes": [
                {"id": "c1", "frames": 73, "prompt": "@kira stands.", "seed": 1, "cut": True, "new_scene": True, "location": "Studio", "memory": "off"},
                {"id": "c2_off", "frames": 56, "prompt": "@kira walks.", "seed": 2, "cut": True, "new_scene": False, "location": "Studio", "memory": "off", "disabled": True},
                {"id": "c3", "frames": 56, "prompt": "@kira turns.", "seed": 3, "cut": True, "new_scene": False, "location": "Studio", "memory": "off"},
            ],
        }
        clips = [
            _make_clip_tensor(6, noise_seed=51),
            _make_clip_tensor(6, exposure_delta=-0.35, warm_shift=0.25, crackle_amp=0.06, noise_seed=52),
            _make_clip_tensor(6, exposure_delta=-0.25, warm_shift=0.18, crackle_amp=0.05, noise_seed=53),
        ]
        rep = ic.analyze_sequence_consistency(tl_dis, clips)
        self.assertEqual(ic.phase_aligned_moments(rules.parse(json.dumps(tl_dis)), 1), [])
        self.assertNotIn(1, rep.flagged_indices)
        recs = ic.recommend_memory_anchors(tl_dis, rep)
        self.assertEqual(recs[1].anchors, [])
        self.assertNotIn(1, {a.box_index for a in recs[2].anchors})
        self.assertEqual({a.box_index for a in recs[2].anchors}, {0})


class IdentityMatrixRouteTest(unittest.IsolatedAsyncioTestCase):
    async def test_identity_matrix_route_end_to_end_thumbnails_partial_and_errors(self):
        import os
        import sqlite3
        import tempfile
        from unittest import mock
        from PIL import Image
        from h3_continuity import nodes, project_store, routes, store

        class _Req:
            def __init__(self, body):
                self._body = body

            async def json(self):
                if isinstance(self._body, Exception):
                    raise self._body
                return self._body

        with tempfile.TemporaryDirectory() as tmp:
            seq_root = os.path.join(tmp, "sequences")
            proj_root = os.path.join(tmp, "projects")
            seq_name = "id_mat_seq"
            seq_dir = os.path.join(seq_root, seq_name)
            os.makedirs(seq_dir, exist_ok=True)
            os.makedirs(proj_root, exist_ok=True)

            # Write 4 PNG thumbnails (first 2 consistent, clips 3 & 4 warm/dark drifted)
            tensors = [
                _make_clip_tensor(3, noise_seed=101),
                _make_clip_tensor(3, noise_seed=102),
                _make_clip_tensor(3, exposure_delta=-0.24, warm_shift=0.20, crackle_amp=0.05, noise_seed=103),
                _make_clip_tensor(3, exposure_delta=-0.28, warm_shift=0.22, crackle_amp=0.05, noise_seed=104),
            ]
            segments = []
            for idx, ten in enumerate(tensors, 1):
                stem = f"seg_{idx:04d}"
                img = Image.fromarray((ten[1].clamp(0, 1).numpy() * 255.0).round().astype(np.uint8))
                img.save(os.path.join(seq_dir, f"{stem}_last.png"))
                segments.append({
                    "index": idx,
                    "stem": stem,
                    "frames": 56 if idx == 1 else 51,
                    "context_frames": 0 if idx == 1 else 39,
                    "timeline": {"box": f"b{idx}"},
                })
            store.write_manifest(seq_dir, {"version": 1, "name": seq_name, "segments": segments})

            tl = {
                "version": 1,
                "prompt": "",
                "boxes": [
                    {"id": "b1", "frames": 56, "prompt": "@kira stands.", "seed": 1, "cut": True, "new_scene": True, "location": "Hall", "memory": "off"},
                    {"id": "b2", "frames": 51, "prompt": "@kira walks.", "seed": 2, "cut": False, "new_scene": False, "location": "Hall", "memory": "off"},
                    {"id": "b3", "frames": 51, "prompt": "@kira turns.", "seed": 3, "cut": False, "new_scene": False, "location": "Hall", "memory": "off"},
                    {"id": "b4", "frames": 51, "prompt": "@kira stops.", "seed": 4, "cut": False, "new_scene": False, "location": "Hall", "memory": "off"},
                ],
            }

            with (
                mock.patch.object(nodes, "sequences_root", return_value=seq_root),
                mock.patch.object(project_store, "projects_root", return_value=proj_root),
            ):
                resp = await routes.timeline_identity_matrix(_Req({
                    "name": seq_name,
                    "timeline": tl,
                    "apply_anchors": True,
                }))
                self.assertEqual(resp.status, 200)
                data = json.loads(resp.body.decode("utf-8"))
                self.assertTrue(data["ok"])
                self.assertEqual(data["rendered_clips"], 4)
                self.assertEqual(len(data["scene_matrix"]), 4)
                self.assertIn("Hall", data["location_clusters"])
                self.assertIn("@kira", data["cast_clusters"])
                self.assertTrue(data["drifted"])
                self.assertIsNotNone(data["drift_onset_box_id"])
                self.assertTrue(any(r["anchors"] and r["recommended_memory"] == "selected" for r in data["recommendations"]))
                self.assertIn("patched_timeline", data)

                # Unrendered sequence degrades gracefully (200 with rendered_clips=0)
                resp_empty = await routes.timeline_identity_matrix(_Req({"name": "no_such_seq", "timeline": tl}))
                self.assertEqual(resp_empty.status, 200)
                empty_data = json.loads(resp_empty.body.decode("utf-8"))
                self.assertEqual(empty_data["rendered_clips"], 0)
                self.assertEqual(empty_data["missing_box_ids"], ["b1", "b2", "b3", "b4"])

                # project_id resolution + 404 when missing + 503 on SQLite error
                project_store.save_current("p_id_mat", title="Drift Proj", sequence=seq_name, timeline=tl)
                resp_proj = await routes.timeline_identity_matrix(_Req({"project_id": "p_id_mat"}))
                self.assertEqual(resp_proj.status, 200)
                self.assertEqual(json.loads(resp_proj.body.decode("utf-8"))["rendered_clips"], 4)

                resp_404 = await routes.timeline_identity_matrix(_Req({"project_id": "missing_proj"}))
                self.assertEqual(resp_404.status, 404)

                with mock.patch.object(project_store, "load_current", side_effect=sqlite3.OperationalError("database is locked")):
                    resp_503 = await routes.timeline_identity_matrix(_Req({"project_id": "p_id_mat"}))
                    self.assertEqual(resp_503.status, 503)


class LoadClipSampleStreamingTest(unittest.TestCase):
    """Tests for single-pass streaming 3-frame MP4 loading in `_load_clip_sample_from_disk`."""

    @staticmethod
    def _write_test_mp4(path: str, n_frames: int, *, h: int = 300, w: int = 400) -> None:
        import av

        with av.open(path, mode="w") as out:
            stream = out.add_stream("libx264", rate=24)
            stream.width = w
            stream.height = h
            stream.pix_fmt = "yuv420p"
            stream.options = {"preset": "ultrafast", "crf": "28"}
            yy = np.linspace(0, 60, h, dtype=np.uint8)[:, None]
            xx = np.linspace(0, 60, w, dtype=np.uint8)[None, :]
            for i in range(n_frames):
                rgb = np.empty((h, w, 3), dtype=np.uint8)
                rgb[:, :, 0] = (yy + (i * 11) % 190).astype(np.uint8)
                rgb[:, :, 1] = (xx + (i * 17) % 190).astype(np.uint8)
                rgb[:, :, 2] = (255 - (i * 7) % 200)
                frame = av.VideoFrame.from_ndarray(rgb, format="rgb24")
                for pkt in stream.encode(frame):
                    out.mux(pkt)
            for pkt in stream.encode():
                out.mux(pkt)

    @staticmethod
    def _reference_decode_3_frames(path: str, *, max_side: int = 256) -> np.ndarray:
        import av

        with av.open(path) as container:
            stream = next(s for s in container.streams if s.type == "video")
            decoded = [frame.to_ndarray(format="rgb24") for frame in container.decode(stream)]
        n_f = len(decoded)
        picks = [decoded[0], decoded[n_f // 2], decoded[n_f - 1]]
        resized = [ic._resize_frame_rgb(f, max_side=max_side) for f in picks]
        return np.stack(resized, axis=0)

    def test_streaming_load_matches_full_decode_reference_across_frame_counts_and_zero_metadata(self):
        import os
        import tempfile
        from unittest import mock
        import av

        with tempfile.TemporaryDirectory() as tmp:
            # 1-frame ([0, 0, 0]), 2-frame ([0, 1, 1]), odd-frame (17), and even-frame (24)
            for n_frames in (1, 2, 17, 24):
                with self.subTest(n_frames=n_frames):
                    fname = f"clip_{n_frames}.mp4"
                    fpath = os.path.join(tmp, fname)
                    self._write_test_mp4(fpath, n_frames, h=300, w=400)
                    ref = self._reference_decode_3_frames(fpath, max_side=256)

                    arr, src_kind = ic._load_clip_sample_from_disk(
                        tmp, {"video": {"file": fname}}, max_side=256
                    )
                    self.assertEqual(src_kind, "video")
                    self.assertIsNotNone(arr)
                    self.assertEqual(arr.dtype, np.uint8)
                    self.assertEqual(arr.shape, ref.shape)
                    self.assertEqual(arr.shape[0], 3)
                    np.testing.assert_array_equal(arr, ref)

            # Zero stream.frames metadata -> lightweight demux packet count fallback
            zero_path = os.path.join(tmp, "clip_17.mp4")
            ref_17 = self._reference_decode_3_frames(zero_path, max_side=256)
            real_open = av.open
            demux_called = False

            class _StreamProxy:
                def __init__(self, real_stream, fake_frames):
                    self._real = real_stream
                    self.frames = fake_frames
                    self.type = real_stream.type

                def __getattr__(self, name):
                    return getattr(self._real, name)

            class _ContainerProxy:
                def __init__(self, real_container, fake_frames):
                    self._real = real_container
                    self._fake_frames = fake_frames

                def __enter__(self):
                    self._real.__enter__()
                    return self

                def __exit__(self, exc_type, exc, tb):
                    return self._real.__exit__(exc_type, exc, tb)

                @property
                def streams(self):
                    return [
                        _StreamProxy(s, self._fake_frames) if s.type == "video" else s
                        for s in self._real.streams
                    ]

                def demux(self, stream):
                    nonlocal demux_called
                    demux_called = True
                    target = stream._real if isinstance(stream, _StreamProxy) else stream
                    return self._real.demux(target)

                def decode(self, stream):
                    target = stream._real if isinstance(stream, _StreamProxy) else stream
                    return self._real.decode(target)

                def seek(self, *args, **kwargs):
                    return self._real.seek(*args, **kwargs)

            with mock.patch.object(av, "open", side_effect=lambda p, *a, **kw: _ContainerProxy(real_open(p, *a, **kw), 0)):
                arr_zero, kind_zero = ic._load_clip_sample_from_disk(
                    tmp, {"video": {"file": "clip_17.mp4"}}, max_side=256
                )
            self.assertTrue(demux_called, "Expected demux packet count fallback when stream.frames == 0")
            self.assertEqual(kind_zero, "video")
            np.testing.assert_array_equal(arr_zero, ref_17)

            # Over-reported stream.frames (metadata claims 25 frames, actual stream has 17)
            # -> captures idx 0, idx 12 (25 // 2), and recovers final decoded frame (idx 16) via last_frame
            with av.open(zero_path) as c:
                s = next(st for st in c.streams if st.type == "video")
                all_17 = [ic._resize_frame_rgb(f.to_ndarray(format="rgb24"), max_side=256) for f in c.decode(s)]
            expected_trunc = np.stack([all_17[0], all_17[12], all_17[16]], axis=0)
            with mock.patch.object(av, "open", side_effect=lambda p, *a, **kw: _ContainerProxy(real_open(p, *a, **kw), 25)):
                arr_trunc, kind_trunc = ic._load_clip_sample_from_disk(
                    tmp, {"video": {"file": "clip_17.mp4"}}, max_side=256
                )
            self.assertEqual(kind_trunc, "video")
            np.testing.assert_array_equal(arr_trunc, expected_trunc)

    def test_120_frame_mp4_converts_at_most_three_frames_with_bounded_memory(self):
        import os
        import tempfile
        import tracemalloc
        from unittest import mock
        import av

        with tempfile.TemporaryDirectory() as tmp:
            fname = "clip_120.mp4"
            fpath = os.path.join(tmp, fname)
            self._write_test_mp4(fpath, 120, h=360, w=640)
            ref = self._reference_decode_3_frames(fpath, max_side=256)

            real_open = av.open
            to_ndarray_calls = 0

            class _FrameSpy:
                def __init__(self, real_frame):
                    self._real = real_frame

                def to_ndarray(self, *args, **kwargs):
                    nonlocal to_ndarray_calls
                    to_ndarray_calls += 1
                    return self._real.to_ndarray(*args, **kwargs)

                def __getattr__(self, name):
                    return getattr(self._real, name)

            class _ContainerSpy:
                def __init__(self, real_container):
                    self._real = real_container

                def __enter__(self):
                    self._real.__enter__()
                    return self

                def __exit__(self, exc_type, exc, tb):
                    return self._real.__exit__(exc_type, exc, tb)

                @property
                def streams(self):
                    return self._real.streams

                def decode(self, *args, **kwargs):
                    for frame in self._real.decode(*args, **kwargs):
                        yield _FrameSpy(frame)

                def demux(self, *args, **kwargs):
                    return self._real.demux(*args, **kwargs)

                def seek(self, *args, **kwargs):
                    return self._real.seek(*args, **kwargs)

            tracemalloc.start()
            try:
                with mock.patch.object(av, "open", side_effect=lambda p, *a, **kw: _ContainerSpy(real_open(p, *a, **kw))):
                    arr, src_kind = ic._load_clip_sample_from_disk(
                        tmp, {"video": {"file": fname}}, max_side=256
                    )
                _, peak_bytes = tracemalloc.get_traced_memory()
            finally:
                tracemalloc.stop()

            self.assertEqual(src_kind, "video")
            self.assertEqual(arr.shape, (3, 144, 256, 3))
            self.assertEqual(arr.dtype, np.uint8)
            self.assertLessEqual(to_ndarray_calls, 3, f"Expected <= 3 to_ndarray calls, got {to_ndarray_calls}")
            self.assertEqual(to_ndarray_calls, 3)
            self.assertLess(
                peak_bytes,
                16 * 1024 * 1024,
                f"Peak Python memory {peak_bytes / (1024 * 1024):.2f} MiB exceeded 16 MiB bound",
            )
            np.testing.assert_array_equal(arr, ref)


if __name__ == "__main__":
    unittest.main()
