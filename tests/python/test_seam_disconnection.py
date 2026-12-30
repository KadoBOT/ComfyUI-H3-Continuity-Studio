"""Unit tests for delayed post-guide camera-reset detection (`orbit_29->30`) and
motion-compensated 16x9 spatial cell localized pop-in detection (`seam_checks`, `check_frames`, `story_check`)."""

from __future__ import annotations

import asyncio
import json
import shutil
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest import mock

import numpy as np

from tests.continuity_support import enable_comfy_cpu

enable_comfy_cpu()

from h3_continuity import (  # noqa: E402
    box_checks,
    check_frames,
    media,
    nodes,
    seam_checks,
    store,
    story_check,
    timeline as rules,
)


def _make_textured_room_canvas(height: int = 720, width: int = 1400, seed: int = 42) -> np.ndarray:
    """Deterministic multi-scale textured room background `[H, W, 3]` uint8 for camera pan simulations."""
    rng = np.random.default_rng(seed)
    yy, xx = np.mgrid[0:height, 0:width].astype(np.float32)
    wall_r = 105.0 + 35.0 * np.sin(xx / 55.0) + 22.0 * np.cos(yy / 42.0)
    wall_g = 98.0 + 30.0 * np.sin(xx / 55.0 + 0.4) + 25.0 * np.cos(yy / 48.0)
    wall_b = 92.0 + 28.0 * np.cos(xx / 62.0) + 20.0 * np.sin(yy / 36.0)

    # Architectural pillars / shelves every 180 px so global translation has realistic spatial structure
    pillars = ((xx.astype(np.int32) % 180) < 24).astype(np.float32) * (-38.0)
    fine = rng.normal(0.0, 4.0, (height, width, 1)).astype(np.float32)
    rgb = np.stack([wall_r + pillars, wall_g + pillars, wall_b + pillars], axis=-1) + fine
    return np.clip(rgb, 10.0, 245.0).astype(np.uint8)


def _pan_sequence(
    canvas: np.ndarray,
    count: int,
    *,
    view_h: int = 640,
    view_w: int = 1152,
    start_x: int = 40,
    start_y: int = 30,
    step_x: int = 12,
    step_y: int = 3,
) -> list[np.ndarray]:
    """Crop `count` panning frames from `canvas` (camera moves right/down -> image content shifts `(-step_x, -step_y)`)."""
    frames = []
    for i in range(count):
        x0 = start_x + i * step_x
        y0 = start_y + i * step_y
        frames.append(canvas[y0 : y0 + view_h, x0 : x0 + view_w].copy())
    return frames


class DelayedPostGuideResetTest(unittest.TestCase):
    def _build_orbit_29_30_fixture(self, h: int = 180, w: int = 320):
        """Synthetic `orbit_29 -> orbit_30` reproduction (`docs/research/2026-11-15-orbit29-30.md`):
        - Clip 29 (`before`, 8 frames): dark close telescope right-side view moving slowly (~5.4 MAE/frame).
        - Clip 30 frame 0 (`after[0]`): pinned to `before[-1]` by `continuation_guide` (~6.2 MAE seam step).
        - Clip 30 frame 1+ (`after[1..10]`): violent reset (~82+ MAE at frame 0->1) to bright frontal arched window,
          followed by slow ~5.4 MAE/frame interior drift.
        """
        yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
        before = []
        for i in range(8):
            shift = i * 2.2
            dark_scope = 42.0 + 28.0 * np.sin((xx + shift) / 14.0) + 18.0 * np.cos(yy / 18.0)
            rgb = np.stack([dark_scope * 0.9, dark_scope, dark_scope * 1.1], axis=-1)
            before.append(np.clip(rgb, 0, 255).astype(np.uint8))

        # Guided frame 0 closely matches before[-1] (MAE ~ 6)
        rng = np.random.default_rng(7)
        after_0 = np.clip(before[-1].astype(np.float32) + rng.uniform(-6.2, 6.2, before[-1].shape), 0, 255).astype(
            np.uint8
        )

        # Frames 1..10 reset violently to bright frontal arched-window composition, then move slowly
        after = [after_0]
        for k in range(10):
            drift = k * 2.1
            arch = ((np.hypot(xx - w * 0.5, yy - h * 0.45) < min(h, w) * 0.34).astype(np.float32)) * 95.0
            frontal = 118.0 + arch + 26.0 * np.cos((xx - drift) / 15.0) + 15.0 * np.sin(yy / 16.0)
            rgb = np.stack([frontal * 1.05, frontal * 0.98, frontal * 0.88], axis=-1)
            after.append(np.clip(rgb, 0, 255).astype(np.uint8))
        return before, after

    def test_catches_orbit_29_30_frame1_post_guide_reset_where_join_step_is_fooled(self):
        before, after = self._build_orbit_29_30_fixture()
        res = seam_checks.video_join(before, after, fps=24.0)
        self.assertEqual(res["status"], "ok")
        # Legacy boundary join_pop_ratio is fooled by continuation_guide at frame 0!
        self.assertLess(res["boundary_frame_mae"], 8.0)
        self.assertLess(res["join_pop_ratio"], 1.5)

        # New delayed post-guide reset detector catches the frame +1 reset cleanly:
        self.assertTrue(res["post_guide_reset"])
        self.assertEqual(res["post_reset_frame"], 1)
        self.assertGreater(res["post_seam_jump_ratio"], 10.0)

        # Float [0..1] inputs yield identical flag and jump ratio
        before_f = [f.astype(np.float32) / 255.0 for f in before]
        after_f = [f.astype(np.float32) / 255.0 for f in after]
        res_f = seam_checks.video_join(before_f, after_f, fps=24.0)
        self.assertTrue(res_f["post_guide_reset"])
        self.assertEqual(res_f["post_reset_frame"], 1)
        self.assertAlmostEqual(res_f["post_seam_jump_ratio"], res["post_seam_jump_ratio"], places=2)

    def test_catches_delayed_frame3_reset_and_48fps_scaled_window_and_mixed_res_fallback(self):
        before, after = self._build_orbit_29_30_fixture()
        # Delay the reset until frame +3 (guide holds for 3 frames at 24fps, or frame +6 at 48fps)
        after_f3 = [after[0], after[0].copy(), after[0].copy(), *after[1:]]
        res_24 = seam_checks.video_join(before, after_f3, fps=24.0)
        self.assertTrue(res_24["post_guide_reset"])
        self.assertEqual(res_24["post_reset_frame"], 3)

        after_48 = [after[0].copy() for _ in range(6)] + list(after[1:]) + list(after[-4:])
        res_48 = seam_checks.video_join(before, after_48, fps=48.0)
        self.assertTrue(res_48["post_guide_reset"])
        self.assertEqual(res_48["post_reset_frame"], 6)

        # Mixed Pass-2 (360x640) -> Pass-1 (180x320) resolution fallback in `check_frames.post_guide_reset`
        before_2x = [f.repeat(2, axis=0).repeat(2, axis=1) for f in before]
        self.assertEqual(seam_checks.video_join(before_2x, after)["status"], "unavailable")
        fb = check_frames.post_guide_reset(before_2x, after, before_fps=24, after_fps=24)
        self.assertTrue(fb["post_guide_reset"])
        self.assertEqual(fb["post_reset_frame"], 1)
        self.assertGreater(fb["post_seam_jump_ratio"], 8.0)

    def test_smooth_pan_and_smooth_deceleration_do_not_false_positive_post_guide_reset(self):
        canvas = _make_textured_room_canvas(320, 900)
        # 1. Steady fast camera pan across seam
        steady = _pan_sequence(canvas, 20, view_h=180, view_w=320, step_x=14, step_y=2)
        res_steady = seam_checks.video_join(steady[:10], steady[10:], fps=24.0)
        self.assertFalse(res_steady["post_guide_reset"])

        # 2. Fast camera pan smoothly decelerating to rest in `after[4:]`
        # (after_steps[0] >> after_steps[4:], yet after_steps[0] <= join_step / med_before -> NOT a reset!)
        xs = [20 + 16 * i for i in range(8)]  # before: 16 px/frame
        cur_x = xs[-1]
        for step in (15, 11, 7, 3, 1, 0, 0, 0, 0, 0):
            cur_x += step
            xs.append(cur_x)
        decel_frames = [canvas[30:210, x : x + 320].copy() for x in xs]
        res_decel = seam_checks.video_join(decel_frames[:8], decel_frames[8:], fps=24.0)
        self.assertFalse(res_decel["post_guide_reset"])


class LocalizedSpatialPopDetectorTest(unittest.TestCase):
    def test_catches_doorway_person_pop_during_camera_pan_while_passing_clean_pan_under_10ms(self):
        canvas = _make_textured_room_canvas(height=760, width=1500, seed=19)
        full_pan = _pan_sequence(canvas, 12, view_h=640, view_w=1152, start_x=40, start_y=24, step_x=14, step_y=4)
        before = full_pan[:6]
        after_clean = full_pan[6:]

        # 1. Clean camera pan (with newly revealed right/bottom border strips!) must NOT flag localized_pop
        clean_res = seam_checks.video_join(before, after_clean, fps=24.0)
        self.assertFalse(clean_res["localized_pop"])
        self.assertIsNone(clean_res["pop_cell"])
        self.assertLess(clean_res["localized_pop_ratio"], 3.5)

        # 2. Same camera pan, but a person (100x180 silhouette in doorway around 16x9 cell (11, 4)) pops in from nowhere!
        # Cell (11, 4) on 1152x640 corresponds to x ~ [792..864], y ~ [284..355].
        after_pop = [f.copy() for f in after_clean]
        for idx, frame in enumerate(after_pop):
            # Person tracks with the panning room once spawned at after[0]
            px0 = 780 - idx * 14
            py0 = 240 - idx * 4
            frame[py0 : py0 + 180, px0 : px0 + 100, 0] = 28
            frame[py0 : py0 + 180, px0 : px0 + 100, 1] = 32
            frame[py0 : py0 + 180, px0 : px0 + 100, 2] = 45

        pop_res = seam_checks.video_join(before, after_pop, fps=24.0)
        # Whole-frame join_pop_ratio barely budges because the 100x180 doorway is only 2.4% of 1152x640!
        self.assertLess(pop_res["join_pop_ratio"], 1.35)

        # Motion-compensated 16x9 spatial cell detector pinpoints the pop-in!
        self.assertTrue(pop_res["localized_pop"])
        self.assertFalse(pop_res["post_guide_reset"])
        self.assertGreater(pop_res["localized_pop_ratio"], 4.5)
        self.assertIsNotNone(pop_res["pop_cell"])
        cx, cy = pop_res["pop_cell"]
        self.assertLessEqual(abs(cx - 11), 1, f"expected pop_cell x near 11, got {(cx, cy)}")
        self.assertLessEqual(abs(cy - 4), 1, f"expected pop_cell y near 4, got {(cx, cy)}")

        # 3. CPU speed budget check on 1152x640 frames (< 10 ms target)
        seam_checks.detect_localized_pop(before[-4:], after_pop[:4])  # warm-up
        timings_ms = []
        for _ in range(5):
            t0 = time.perf_counter()
            seam_checks.detect_localized_pop(before[-4:], after_pop[:4])
            timings_ms.append((time.perf_counter() - t0) * 1000.0)
        median_ms = float(np.median(timings_ms))
        self.assertLess(median_ms, 10.0, f"expected <10ms CPU localized pop detection, got {median_ms:.2f}ms")

    def test_catches_delayed_frame1_post_guide_pop_and_ignores_already_walking_subject(self):
        canvas = _make_textured_room_canvas(height=420, width=760, seed=99)
        pan = _pan_sequence(canvas, 10, view_h=360, view_w=640, start_x=20, start_y=20, step_x=8, step_y=2)

        # A. Post-guide frame-1 pop-in: after[0] is clean (pinned to before[-1]), person pops into cell (3, 5) on after[1]!
        before_a = pan[:5]
        after_a = [before_a[-1].copy(), *[f.copy() for f in pan[5:]]]
        for k in range(1, len(after_a)):
            x0 = max(10, 125 - (k - 1) * 8)
            y0 = max(10, 195 - (k - 1) * 2)
            after_a[k][y0 : y0 + 70, x0 : x0 + 50] = np.array([235, 220, 40], dtype=np.uint8)
        res_delayed_pop = seam_checks.video_join(before_a, after_a, fps=24.0)
        self.assertTrue(res_delayed_pop["localized_pop"])
        self.assertIsNotNone(res_delayed_pop["pop_cell"])
        self.assertLessEqual(abs(res_delayed_pop["pop_cell"][0] - 3), 1)
        self.assertLessEqual(abs(res_delayed_pop["pop_cell"][1] - 5), 1)

        # B. Already-walking subject across static room must NOT false-positive as a sudden pop-in
        bg = canvas[:360, :640].copy()
        walking = []
        for i in range(10):
            frame = bg.copy()
            wx = 200 + i * 6
            frame[150:250, wx : wx + 48] = np.array([30, 35, 190], dtype=np.uint8)
            walking.append(frame)
        res_walk = seam_checks.video_join(walking[:5], walking[5:], fps=24.0)
        self.assertFalse(res_walk["localized_pop"])


class StoryCheckSeamDiagnosticsIntegrationTest(unittest.TestCase):
    def setUp(self):
        self.seq_root = tempfile.mkdtemp(prefix="h3c-seam-qc-")

    def tearDown(self):
        shutil.rmtree(self.seq_root, ignore_errors=True)

    def test_story_check_surfaces_post_guide_reset_and_localized_pop_in_checks_json_without_vision_llm(self):
        seq_name = "orbit-seq"
        folder = store.sequence_dir(self.seq_root, seq_name)

        # Build 3 rendered boxes: b1 -> b2 (post-guide camera reset), b2_pan -> b3 (localized doorway pop-in)
        reset_test = DelayedPostGuideResetTest()
        b1_frames, b2_frames = reset_test._build_orbit_29_30_fixture(h=180, w=320)

        # Make b3 continue from b2's settled frontal composition with a localized pop-in at cell (12, 3)
        b3_frames = [b2_frames[-1].copy() for _ in range(12)]
        for k in range(len(b3_frames)):
            b3_frames[k][55:105, 235:270] = np.array([15, 240, 220], dtype=np.uint8)

        tl_doc = {
            "version": 1,
            "prompt": "",
            "boxes": [
                {"id": "b1", "frames": 22, "prompt": "Dark telescope view.", "cut": True, "new_scene": True, "seed": 1},
                {"id": "b2", "frames": 22, "prompt": "Continue camera orbit.", "cut": False, "new_scene": False, "seed": 2},
                {"id": "b3", "frames": 22, "prompt": "Hold room.", "cut": False, "new_scene": False, "seed": 3},
            ],
        }
        parsed = rules.parse(json.dumps(tl_doc))
        segments = []
        video_bank = {"seg_0001.mp4": b1_frames * 3, "seg_0002.mp4": b2_frames * 2, "seg_0003.mp4": b3_frames * 2}
        for idx, (bid, fname) in enumerate([("b1", "seg_0001.mp4"), ("b2", "seg_0002.mp4"), ("b3", "seg_0003.mp4")], 1):
            vframes = video_bank[fname]
            segments.append({
                "index": idx,
                "stem": f"seg_{idx:04d}",
                "frames": len(vframes),
                "played": len(vframes),
                "context_frames": 0 if idx == 1 else 5,
                "created": f"2026-12-25T20:0{idx}:00",
                "video": {"file": fname, "fps": 24, "frames": len(vframes), "width": 320, "height": 180},
                "timeline": {"box": bid, "layout": rules.layout_key(parsed, idx - 1, 5)},
            })
        store.write_manifest(folder, {"version": 1, "name": seq_name, "segments": segments, "takes": []})

        snapshot = {
            "1": {
                "class_type": "H3C_Timeline",
                "inputs": {"name": seq_name, "timeline": json.dumps(tl_doc)},
            }
        }

        def fake_read_frames(path, indices):
            fname = path.replace("\\", "/").split("/")[-1]
            clip = video_bank[fname]
            return {i: clip[min(i, len(clip) - 1)] for i in indices}

        async def fake_watch(_job):
            await asyncio.sleep(3600)

        fake_jobs = SimpleNamespace(
            comfy=SimpleNamespace(busy=lambda: False, ahead=lambda _pid: None),
            watch=fake_watch,
        )

        with mock.patch.object(nodes, "sequences_root", return_value=self.seq_root), \
             mock.patch.object(media, "read_frames", side_effect=fake_read_frames), \
             mock.patch.object(story_check.story_backend, "load_ai_settings", return_value={"base_url": "", "model": ""}):
            ctx = story_check.read(snapshot, boxes=["b2", "b3"], timeline_id="1")
            self.assertEqual(ctx.vision_model, "")
            job = story_check.CheckJob(ctx)
            asyncio.run(story_check.run(fake_jobs, job))

        self.assertEqual(job.state, "done", job.error)
        saved = box_checks.load(folder)

        # Box 2: post-guide camera reset flagged in continuity metrics, seam_warnings, AND problems!
        b2_rec = saved["b2"]
        self.assertTrue(b2_rec["continuity"]["post_guide_reset"])
        self.assertGreater(b2_rec["continuity"]["post_seam_jump_ratio"], 10.0)
        self.assertTrue(any("delayed post-guide camera reset" in w for w in b2_rec["continuity"]["warnings"]))
        self.assertTrue(any(w["kind"] == "post_guide_reset" for w in b2_rec["continuity"]["seam_warnings"]))
        self.assertTrue(any(p["about"] == "join" and "resets abruptly" in p["what"] for p in b2_rec["problems"]))

        # Box 3: localized subject/object pop-in flagged with 16x9 pop_cell in continuity, seam_warnings, AND problems!
        b3_rec = saved["b3"]
        self.assertTrue(b3_rec["continuity"]["localized_pop"])
        self.assertGreater(b3_rec["continuity"]["localized_pop_ratio"], 4.5)
        self.assertEqual(len(b3_rec["continuity"]["pop_cell"]), 2)
        self.assertTrue(any("localized subject/object pop-in" in w for w in b3_rec["continuity"]["warnings"]))
        self.assertTrue(any(w["kind"] == "localized_pop" for w in b3_rec["continuity"]["seam_warnings"]))
        self.assertTrue(any(p["about"] == "join" and "pops into view" in p["what"] for p in b3_rec["problems"]))


if __name__ == "__main__":
    unittest.main()
