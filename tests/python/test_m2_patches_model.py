"""Tests for M2 patch schema (audio_patch, keyframe_chunk), 40 Hz tick math,
keyframe guide index, staleness, and flatten eligibility."""

import copy
import json
import unittest

from h3_continuity import patches, timeline as rules, timing


def _doc(boxes, **extra):
    return json.dumps({"version": 1, "prompt": "", "boxes": boxes, **extra})


class M2PatchesModelTests(unittest.TestCase):
    def test_parse_audio_patch_and_keyframe_chunk_validation(self):
        parsed = patches.parse_patches({
            "frames": 124,
            "patches": [
                {
                    "id": "p_duck",
                    "kind": "audio_patch",
                    "in_frame": 10,
                    "out_frame": 30,
                    "audio_mode": "duck",
                    "gain_db": -12.0,
                    "bypass": False,
                    "active_take": "2026-11-30T00:00:00",
                    # Extraneous visual/keyframe fields must be cleared on audio_patch
                    "snapped_start": 0,
                    "snapped_end": 34,
                    "exit_mode": "keep_ending",
                    "ref_mode": "video_ref",
                    "guide_frame": 15,
                    "keyframe_image": {"filename": "import_abc.png", "subfolder": "h3_previews", "type": "output"},
                },
                {
                    "id": "p_kf",
                    "kind": "keyframe_chunk",
                    "in_frame": 39,
                    "out_frame": 85,
                    "exit_mode": "keep_ending",
                    "audio_mode": "keep_original",
                    "guide_frame": 60,
                    "guide_image": {"filename": "import_abc.png", "subfolder": "h3_previews", "type": "output"},
                },
            ],
        })
        self.assertEqual(parsed[0]["gain_db"], -12.0)
        self.assertNotIn("active_take", parsed[0])
        for cleared in ("snapped_start", "snapped_end", "exit_mode", "ref_mode", "keyframe_image", "guide_frame"):
            self.assertIsNone(parsed[0][cleared], f"audio_patch must clear {cleared}")

        self.assertEqual((parsed[1]["guide_frame"], parsed[1]["keyframe_image"]["filename"]), (60, "import_abc.png"))
        self.assertNotIn("guide_image", parsed[1])
        self.assertIsNone(parsed[1]["gain_db"])

        # Mute and ai_audio_only clear gain_db; duck defaults gain_db to -12.0 and accepts boundaries
        parsed_audio = patches.parse_patches({
            "frames": 124,
            "patches": [
                {"id": "p_mute", "kind": "audio_patch", "in_frame": 0, "out_frame": 20, "audio_mode": "mute", "gain_db": -6.0},
                {"id": "p_ai_aud", "kind": "audio_patch", "in_frame": 20, "out_frame": 40, "audio_mode": "ai_audio_only", "gain_db": 3.0},
                {"id": "p_duck_def", "kind": "audio_patch", "in_frame": 40, "out_frame": 60, "audio_mode": "duck"},
                {"id": "p_duck_min", "kind": "audio_patch", "in_frame": 60, "out_frame": 80, "audio_mode": "duck", "gain_db": -60},
                {"id": "p_duck_max", "kind": "audio_patch", "in_frame": 80, "out_frame": 100, "audio_mode": "duck", "gain_db": 12.0},
            ],
        })
        self.assertIsNone(parsed_audio[0]["gain_db"])
        self.assertIsNone(parsed_audio[1]["gain_db"])
        self.assertEqual(parsed_audio[2]["gain_db"], -12.0)
        self.assertEqual(parsed_audio[3]["gain_db"], -60.0)
        self.assertEqual(parsed_audio[4]["gain_db"], 12.0)

        # Draft keyframe_chunk defaults guide_frame to in_frame, accepts Studio picture_file descriptors, normalizes preserve_source
        parsed_kf = patches.parse_patches({
            "frames": 124,
            "patches": [
                {"id": "kf_draft", "kind": "keyframe_chunk", "in_frame": 39, "out_frame": 85, "audio_mode": "preserve_source"},
                {
                    "id": "kf_pic",
                    "kind": "keyframe_chunk",
                    "in_frame": 0,
                    "out_frame": 30,
                    "guide_frame": 0,
                    "keyframe_image": {"filename": "retouched.png", "subfolder": "pictures", "type": "input"},
                },
            ],
        })
        self.assertEqual(parsed_kf[0]["guide_frame"], 39)
        self.assertIsNone(parsed_kf[0]["keyframe_image"])
        self.assertEqual(parsed_kf[0]["audio_mode"], "keep_original")
        self.assertEqual(parsed_kf[1]["guide_frame"], 0)
        self.assertEqual(parsed_kf[1]["keyframe_image"]["subfolder"], "pictures")

        # Invalid audio_patch gain_db / audio_mode
        for bad_patch in (
            {"id": "bad_db_low", "kind": "audio_patch", "in_frame": 0, "out_frame": 20, "audio_mode": "duck", "gain_db": -99.0},
            {"id": "bad_db_high", "kind": "audio_patch", "in_frame": 0, "out_frame": 20, "audio_mode": "duck", "gain_db": 12.5},
            {"id": "bad_db_nan", "kind": "audio_patch", "in_frame": 0, "out_frame": 20, "audio_mode": "duck", "gain_db": float("nan")},
            {"id": "bad_db_inf", "kind": "audio_patch", "in_frame": 0, "out_frame": 20, "audio_mode": "duck", "gain_db": float("inf")},
            {"id": "bad_db_bool", "kind": "audio_patch", "in_frame": 0, "out_frame": 20, "audio_mode": "duck", "gain_db": True},
            {"id": "bad_aud_mode", "kind": "audio_patch", "in_frame": 0, "out_frame": 20, "audio_mode": "keep_original"},
            {"id": "bad_aud_legacy", "kind": "audio_patch", "in_frame": 0, "out_frame": 20, "audio_mode": "preserve_source"},
        ):
            with self.subTest(bad_patch=bad_patch["id"]):
                with self.assertRaises(ValueError):
                    patches.parse_patches({"frames": 124, "patches": [bad_patch]})

        # Invalid keyframe_chunk guide_frame / descriptor
        for bad_kf in (
            {"id": "bad_kf_eq_out", "kind": "keyframe_chunk", "in_frame": 39, "out_frame": 85, "guide_frame": 85},
            {"id": "bad_kf_lt_in", "kind": "keyframe_chunk", "in_frame": 39, "out_frame": 85, "guide_frame": 38},
            {"id": "bad_kf_bool", "kind": "keyframe_chunk", "in_frame": 0, "out_frame": 20, "guide_frame": True},
            {"id": "bad_kf_float", "kind": "keyframe_chunk", "in_frame": 39, "out_frame": 85, "guide_frame": 50.0},
            {
                "id": "bad_kf_trav_name",
                "kind": "keyframe_chunk",
                "in_frame": 39,
                "out_frame": 85,
                "guide_image": {"filename": "../secret.png", "subfolder": "h3_previews", "type": "output"},
            },
            {
                "id": "bad_kf_trav_sub",
                "kind": "keyframe_chunk",
                "in_frame": 39,
                "out_frame": 85,
                "keyframe_image": {"filename": "secret.png", "subfolder": "../etc", "type": "input"},
            },
            {
                "id": "bad_kf_preview_ext",
                "kind": "keyframe_chunk",
                "in_frame": 39,
                "out_frame": 85,
                "keyframe_image": {"filename": "evil.exe", "subfolder": "h3_previews", "type": "output"},
            },
            {
                "id": "bad_kf_type",
                "kind": "keyframe_chunk",
                "in_frame": 39,
                "out_frame": 85,
                "keyframe_image": {"filename": "ok.png", "subfolder": "", "type": "unknown"},
            },
            {
                "id": "bad_kf_not_dict",
                "kind": "keyframe_chunk",
                "in_frame": 39,
                "out_frame": 85,
                "guide_image": "import_abc.png",
            },
        ):
            with self.subTest(bad_kf=bad_kf["id"]):
                with self.assertRaises(ValueError):
                    patches.parse_patches({"frames": 124, "patches": [bad_kf]})

    def test_audio_tick_bounds_floor_ceil_and_clamp_on_continuing_clip(self):
        # Spike baseline: 124f fresh, [39, 85), T_a=207 -> exact [65:142]
        w0 = patches.compute_audio_tick_window(124, 0, 39, 85, 207)
        self.assertEqual((w0.in_tick, w0.out_tick, w0.output_start_l, w0.is_full_clip), (65, 142, 0, True))
        self.assertEqual((w0.rel_in_tick, w0.rel_out_tick, w0.output_end_l, w0.run_frames), (65, 142, 124, 124))

        # Review Focus #2: continuing clip ctx=39, rendered=119, T_a=263, [10, 25) -> floor(49*40/24)=81, ceil(64*40/24)=107
        w1 = patches.compute_audio_tick_window(119, 39, 10, 25, 263)
        self.assertEqual((w1.in_tick, w1.out_tick), (81, 107))
        self.assertEqual((w1.rel_in_tick, w1.rel_out_tick, w1.output_start_l, w1.output_end_l, w1.run_frames, w1.is_full_clip),
                         (81, 107, 0, 158, 158, True))

        # End clamp & >362f 17f-aligned window
        w_end = patches.compute_audio_tick_window(119, 39, 118, 119, 263)
        self.assertTrue(0 <= w_end.in_tick < w_end.out_tick <= 263)
        self.assertEqual((w_end.in_tick, w_end.out_tick), (261, 263))

        w_long = patches.compute_audio_tick_window(498, 0, 200, 240, 830, max_frames=362)
        self.assertEqual((w_long.is_full_clip, w_long.output_start_l % 17), (False, 0))
        self.assertEqual((w_long.run_frames - 5) % 17, 0)
        self.assertLessEqual(w_long.run_frames, 362)
        self.assertEqual(w_long.rel_out_tick - w_long.rel_in_tick, w_long.out_tick - w_long.in_tick)
        self.assertTrue(0 <= w_long.rel_in_tick < w_long.rel_out_tick <= timing.ticks_for_frames(w_long.run_frames))

        # Mod-3 boundary alignment checks on >362f clips: rel_out - rel_in must match out_tick - in_tick
        # and align identically with latents.window's clamped base_tick
        for rendered, ctx, in_f, out_f in (
            (498, 0, 34, 51),      # in_l = 17*2 (round > floor)
            (481, 0, 477, 481),    # tail chunk where A%3==1 and K%3==1
            (464, 0, 443, 464),    # tail chunk where round(start*40/24)+win_ticks > total_audio_ticks
            (459, 39, 161, 201),   # continuing >362f clip (total_l=498)
            (498, 0, 497, 498),    # final single frame
        ):
            total_l = rendered + ctx
            total_ticks = timing.ticks_for_frames(total_l)
            with self.subTest(total_l=total_l, ctx=ctx, span=(in_f, out_f)):
                w = patches.compute_audio_tick_window(rendered, ctx, in_f, out_f, total_ticks, max_frames=362)
                self.assertFalse(w.is_full_clip)
                self.assertEqual(w.output_start_l % 17, 0)
                self.assertEqual((w.run_frames - 5) % 17, 0)
                self.assertLessEqual(w.run_frames, 362)
                win_ticks = timing.ticks_for_frames(w.run_frames)
                # Matches latents.window tick slicing formula verbatim
                base_tick = max(0, min(round(w.output_start_l * 40 / 24), total_ticks - win_ticks))
                self.assertEqual(base_tick + w.rel_in_tick, w.in_tick)
                self.assertEqual(base_tick + w.rel_out_tick, w.out_tick)
                self.assertTrue(0 <= w.rel_in_tick < w.rel_out_tick <= win_ticks)

        # Span exceeding max_frames raises ValueError
        with self.assertRaises(ValueError):
            patches.compute_audio_tick_window(498, 0, 10, 420, 830, max_frames=362)

        # Invalid arguments rejected
        for bad_args in (
            (0, 0, 0, 1, 10),
            (124, -1, 0, 10, 207),
            (124, 0, -1, 10, 207),
            (124, 0, 10, 10, 207),
            (124, 0, 10, 125, 207),
            (124, 0, 10, 20, 0),
            (124, 0, True, 20, 207),
        ):
            with self.assertRaises(ValueError):
                patches.compute_audio_tick_window(*bad_args)

    def test_compute_keyframe_guide_index_continuing_near_edge_and_windowed(self):
        # Review Focus #4: continuing (39+5)-0=44; near-start (0+2)-0=2; windowed >362f (39+215)-output_start_l
        w_cont = patches.compute_window(119, 39, 0, 20, "keep_ending", max_frames=362)
        self.assertEqual(patches.compute_keyframe_guide_index(39, 5, w_cont), 44)
        self.assertEqual(patches.compute_keyframe_guide_index(39, 0, w_cont), 39)

        w_near = patches.compute_window(124, 0, 0, 20, "keep_ending", max_frames=362)
        self.assertEqual(patches.compute_keyframe_guide_index(0, 2, w_near), 2)
        self.assertEqual(patches.compute_keyframe_guide_index(0, 0, w_near), 0)

        w_win = patches.compute_window(498, 39, 200, 240, "keep_ending", max_frames=362)
        self.assertFalse(w_win.is_full_clip)
        self.assertEqual(patches.compute_keyframe_guide_index(39, 215, w_win), (39 + 215) - w_win.output_start_l)

        # Out-of-editable-span guide_frame (in frozen prefix or frozen suffix) raises ValueError
        w_mid = patches.compute_window(124, 0, 42, 82, "keep_ending", max_frames=362)  # edit [39, 85)
        with self.assertRaises(ValueError):
            patches.compute_keyframe_guide_index(0, 38, w_mid)
        with self.assertRaises(ValueError):
            patches.compute_keyframe_guide_index(0, 85, w_mid)
        # Mismatched context_frames, bool guide_frame, or non-PatchWindow rejected
        with self.assertRaises(ValueError):
            patches.compute_keyframe_guide_index(0, 5, w_cont)
        with self.assertRaises(ValueError):
            patches.compute_keyframe_guide_index(0, True, w_near)
        with self.assertRaises(ValueError):
            patches.compute_keyframe_guide_index(0, 2, {})

    def test_stale_base_take_bypasses_ai_audio_and_keyframe_keeps_cpu_duck_active(self):
        # Review Focus #5
        self.assertTrue(patches.is_stale_ai_patch({"kind": "audio_patch", "audio_mode": "ai_audio_only"}, {"base_take": "T1"}, "T2"))
        self.assertFalse(patches.is_stale_ai_patch({"kind": "audio_patch", "audio_mode": "ai_audio_only"}, {"base_take": "T2"}, "T2"))
        self.assertFalse(patches.is_stale_ai_patch({"kind": "audio_patch", "audio_mode": "ai_audio_only"}, None, "T2"))

        self.assertTrue(patches.is_stale_ai_patch({"kind": "keyframe_chunk"}, {"base_take": "T1"}, "T2"))
        self.assertFalse(patches.is_stale_ai_patch({"kind": "keyframe_chunk"}, {"base_take": "T2"}, "T2"))
        self.assertFalse(patches.is_stale_ai_patch({"kind": "keyframe_chunk"}, None, "T2"))

        self.assertFalse(patches.is_stale_ai_patch({"kind": "audio_patch", "audio_mode": "mute"}, None, "T2"))
        self.assertFalse(patches.is_stale_ai_patch({"kind": "audio_patch", "audio_mode": "mute"}, {"base_take": "T1"}, "T2"))
        self.assertFalse(patches.is_stale_ai_patch({"kind": "audio_patch", "audio_mode": "duck", "gain_db": -12.0}, None, "T2"))
        self.assertFalse(patches.is_stale_ai_patch({"kind": "audio_patch", "audio_mode": "duck", "gain_db": -12.0}, {"base_take": "T1"}, "T2"))

    def test_flatten_eligibility_requires_gpu_for_cpu_duck_allows_instant_for_keyframe(self):
        base_manifest = {
            "segments": [
                {"index": 1, "stem": "seg_0001", "created": "T1", "frames": 124, "context_frames": 0, "timeline": {"box": "b1"}}
            ],
            "patches": [
                {"patch": "p_kf", "stem": "patch@p_kf", "base_take": "T1", "frames": 124, "context_frames": 0},
                {"patch": "p_aud", "stem": "patch@p_aud", "base_take": "T1", "frames": 124, "context_frames": 0},
            ],
        }

        # Active CPU mute -> FlattenEligibility(mode="gpu", needs_audio_vae=True)
        tl_mute = rules.parse(_doc([{
            "id": "b1", "frames": 124, "prompt": "Scene.",
            "patches": [{"id": "p_mute", "kind": "audio_patch", "in_frame": 10, "out_frame": 30, "audio_mode": "mute"}],
        }], requires=[rules.CLIP_EDITS_FEATURE]))
        res_mute = patches.check_flatten_eligibility(tl_mute, 0, "", base_manifest)
        self.assertEqual((res_mute.mode, res_mute.needs_audio_vae), ("gpu", True))

        # Active CPU duck -> FlattenEligibility(mode="gpu", needs_audio_vae=True), even after base take T1 -> T2
        tl_duck = rules.parse(_doc([{
            "id": "b1", "frames": 124, "prompt": "Scene.",
            "patches": [{"id": "p_duck", "kind": "audio_patch", "in_frame": 10, "out_frame": 30, "audio_mode": "duck", "gain_db": -12.0}],
        }], requires=[rules.CLIP_EDITS_FEATURE]))
        res_duck = patches.check_flatten_eligibility(tl_duck, 0, "", base_manifest)
        self.assertEqual((res_duck.mode, res_duck.needs_audio_vae), ("gpu", True))
        t2_manifest = copy.deepcopy(base_manifest)
        t2_manifest["segments"][0]["created"] = "T2"
        res_duck_t2 = patches.check_flatten_eligibility(tl_duck, 0, "", t2_manifest)
        self.assertEqual((res_duck_t2.mode, res_duck_t2.needs_audio_vae), ("gpu", True))

        # Bypassed CPU duck does not force GPU
        tl_duck_byp = rules.parse(_doc([{
            "id": "b1", "frames": 124, "prompt": "Scene.",
            "patches": [{"id": "p_duck", "kind": "audio_patch", "in_frame": 10, "out_frame": 30, "audio_mode": "duck", "bypass": True}],
        }], requires=[rules.CLIP_EDITS_FEATURE]))
        self.assertEqual(patches.check_flatten_eligibility(tl_duck_byp, 0, "", base_manifest).mode, "instant")

        # Single active full-clip unfaded keyframe_chunk -> FlattenEligibility(mode="instant", needs_audio_vae=False)
        tl_kf = rules.parse(_doc([{
            "id": "b1", "frames": 124, "prompt": "Scene.",
            "patches": [{
                "id": "p_kf", "kind": "keyframe_chunk", "in_frame": 39, "out_frame": 85,
                "guide_frame": 60, "fade_in": 0, "fade_out": 0,
                "keyframe_image": {"filename": "import_abc.png", "subfolder": "h3_previews", "type": "output"},
            }],
        }], requires=[rules.CLIP_EDITS_FEATURE]))
        res_kf = patches.check_flatten_eligibility(tl_kf, 0, "", base_manifest)
        self.assertEqual((res_kf.mode, res_kf.needs_audio_vae), ("instant", False))

        # Single active full-clip ai_audio_only -> FlattenEligibility(mode="instant", needs_audio_vae=False)
        tl_ai_aud = rules.parse(_doc([{
            "id": "b1", "frames": 124, "prompt": "Scene.",
            "patches": [{"id": "p_aud", "kind": "audio_patch", "in_frame": 39, "out_frame": 85, "audio_mode": "ai_audio_only"}],
        }], requires=[rules.CLIP_EDITS_FEATURE]))
        res_ai_aud = patches.check_flatten_eligibility(tl_ai_aud, 0, "", base_manifest)
        self.assertEqual((res_ai_aud.mode, res_ai_aud.needs_audio_vae), ("instant", False))

        # Faded keyframe_chunk -> gpu (needs_audio_vae follows audio_mode); stale faded keyframe_chunk -> instant
        tl_kf_fade = rules.parse(_doc([{
            "id": "b1", "frames": 124, "prompt": "Scene.",
            "patches": [{
                "id": "p_kf", "kind": "keyframe_chunk", "in_frame": 39, "out_frame": 85,
                "guide_frame": 60, "fade_out": 4, "audio_mode": "keep_original",
            }],
        }], requires=[rules.CLIP_EDITS_FEATURE]))
        res_kf_fade = patches.check_flatten_eligibility(tl_kf_fade, 0, "", base_manifest)
        self.assertEqual((res_kf_fade.mode, res_kf_fade.needs_audio_vae), ("gpu", False))
        self.assertEqual(patches.check_flatten_eligibility(tl_kf_fade, 0, "", t2_manifest).mode, "instant")

        # Keyframe_chunk + overlapping active CPU duck -> gpu, needs_audio_vae=True
        tl_kf_and_duck = rules.parse(_doc([{
            "id": "b1", "frames": 124, "prompt": "Scene.",
            "patches": [
                {"id": "p_duck", "kind": "audio_patch", "in_frame": 39, "out_frame": 85, "audio_mode": "duck", "gain_db": -12.0},
                {"id": "p_kf", "kind": "keyframe_chunk", "in_frame": 39, "out_frame": 85, "guide_frame": 60},
            ],
        }], requires=[rules.CLIP_EDITS_FEATURE]))
        res_combo = patches.check_flatten_eligibility(tl_kf_and_duck, 0, "", base_manifest)
        self.assertEqual((res_combo.mode, res_combo.needs_audio_vae), ("gpu", True))

        # Coexisting full-clip unfaded keyframe_chunk (keep_original) + overlapping full-clip ai_audio_only -> instant!
        tl_kf_and_ai_aud = rules.parse(_doc([{
            "id": "b1", "frames": 124, "prompt": "Scene.",
            "patches": [
                {"id": "p_kf", "kind": "keyframe_chunk", "in_frame": 39, "out_frame": 85, "guide_frame": 60, "fade_in": 0, "fade_out": 0},
                {"id": "p_aud", "kind": "audio_patch", "in_frame": 39, "out_frame": 85, "audio_mode": "ai_audio_only", "fade_in": 0, "fade_out": 0},
            ],
        }], requires=[rules.CLIP_EDITS_FEATURE]))
        res_kf_aud = patches.check_flatten_eligibility(tl_kf_and_ai_aud, 0, "", base_manifest)
        self.assertEqual((res_kf_aud.mode, res_kf_aud.needs_audio_vae), ("instant", False))

        # Full-clip unfaded keyframe_chunk (off-grid [39, 85)) + two on-grid ai_audio_only patches -> instant!
        multi_aud_manifest = copy.deepcopy(base_manifest)
        multi_aud_manifest["patches"].append(
            {"patch": "p_aud2", "stem": "patch@p_aud2", "base_take": "T1", "frames": 124, "context_frames": 0}
        )
        tl_kf_two_aud = rules.parse(_doc([{
            "id": "b1", "frames": 124, "prompt": "Scene.",
            "patches": [
                {"id": "p_kf", "kind": "keyframe_chunk", "in_frame": 39, "out_frame": 85, "guide_frame": 60, "fade_in": 0, "fade_out": 0},
                {"id": "p_aud", "kind": "audio_patch", "in_frame": 17, "out_frame": 34, "audio_mode": "ai_audio_only"},
                {"id": "p_aud2", "kind": "audio_patch", "in_frame": 51, "out_frame": 68, "audio_mode": "ai_audio_only"},
            ],
        }], requires=[rules.CLIP_EDITS_FEATURE]))
        res_two_aud = patches.check_flatten_eligibility(tl_kf_two_aud, 0, "", multi_aud_manifest)
        self.assertEqual((res_two_aud.mode, res_two_aud.needs_audio_vae), ("instant", False))

        # Off-grid ai_audio_only combined with on-grid trim -> gpu, needs_audio_vae=True
        tl_aud_trim = rules.parse(_doc([{
            "id": "b1", "frames": 124, "trim_out": 90, "prompt": "Scene.",
            "patches": [{"id": "p_aud", "kind": "audio_patch", "in_frame": 39, "out_frame": 85, "audio_mode": "ai_audio_only"}],
        }], requires=[rules.CLIP_EDITS_FEATURE]))
        res_aud_trim = patches.check_flatten_eligibility(tl_aud_trim, 0, "", base_manifest)
        self.assertEqual((res_aud_trim.mode, res_aud_trim.needs_audio_vae), ("gpu", True))

    def test_final_review_m6_and_i1_audio_ticks_error_trailing_slash_and_faded_windowed_eligibility(self):
        # M6a: non-canonical total_audio_ticks where run_frames + GRID_STEP <= max_frames reports tick-coverage failure,
        # NOT a misleading "exceeds max_frames" message!
        with self.assertRaises(ValueError) as ctx:
            patches.compute_audio_tick_window(
                rendered_frames=380,
                context_frames=0,
                in_frame=379,
                out_frame=380,
                total_audio_ticks=640,
                max_frames=362,
            )
        self.assertNotIn("exceeds max_frames", str(ctx.exception))
        self.assertIn("total_audio_ticks", str(ctx.exception))

        # M6b: h3_previews/ trailing slash normalizes cleanly to "h3_previews"
        parsed = patches.parse_patches({
            "frames": 124,
            "patches": [{
                "id": "p_slash",
                "kind": "keyframe_chunk",
                "in_frame": 10,
                "out_frame": 40,
                "guide_frame": 20,
                "keyframe_image": {"filename": "import_1.png", "subfolder": "h3_previews/", "type": "output"},
            }],
        })
        self.assertEqual(parsed[0]["keyframe_image"]["subfolder"], "h3_previews")

        # I1 / Triage #6: faded ai_audio_only -> gpu (needs_audio_vae=True); windowed >362f patch on-grid vs off-grid
        manifest_long = {
            "segments": [{"index": 1, "stem": "seg_0001", "created": "T1", "frames": 498, "context_frames": 0, "timeline": {"box": "b1"}}],
            "patches": [
                {
                    "patch": "p_win", "stem": "patch@p_win", "base_take": "T1", "frames": 124,
                    "context_frames": 0, "patch_origin_frame": 102, "latent_is_full_clip": True,
                    "patch_window": {"is_full_clip": False, "output_start_l": 102, "output_end_l": 226},
                },
                {
                    "patch": "p_aud_fade", "stem": "patch@p_aud_fade", "base_take": "T1", "frames": 498,
                    "context_frames": 0,
                },
            ],
        }
        # Windowed patch with on-grid span [102, 170) and latent_is_full_clip=True -> instant!
        tl_win_on = rules.parse(_doc([{
            "id": "b1", "frames": 498, "prompt": "Long.",
            "patches": [{"id": "p_win", "kind": "ai_chunk", "in_frame": 102, "out_frame": 170}],
        }], max_frames=498, requires=[rules.CLIP_EDITS_FEATURE]))
        self.assertEqual(patches.check_flatten_eligibility(tl_win_on, 0, "", manifest_long).mode, "instant")

        # Windowed patch with off-grid span [105, 170) -> gpu!
        tl_win_off = rules.parse(_doc([{
            "id": "b1", "frames": 498, "prompt": "Long.",
            "patches": [{"id": "p_win", "kind": "ai_chunk", "in_frame": 105, "out_frame": 170}],
        }], max_frames=498, requires=[rules.CLIP_EDITS_FEATURE]))
        self.assertEqual(patches.check_flatten_eligibility(tl_win_off, 0, "", manifest_long).mode, "gpu")

        # Faded ai_audio_only -> gpu with needs_audio_vae=True
        tl_aud_fade = rules.parse(_doc([{
            "id": "b1", "frames": 498, "prompt": "Long.",
            "patches": [{"id": "p_aud_fade", "kind": "audio_patch", "in_frame": 34, "out_frame": 68, "audio_mode": "ai_audio_only", "fade_in": 4}],
        }], max_frames=498, requires=[rules.CLIP_EDITS_FEATURE]))
        elig_af = patches.check_flatten_eligibility(tl_aud_fade, 0, "", manifest_long)
        self.assertEqual((elig_af.mode, elig_af.needs_audio_vae), ("gpu", True))

    def test_parse_keyframe_guides_multi_anchor_and_legacy_migration(self):
        img_a = {"filename": "a.png", "subfolder": "h3_previews", "type": "output"}
        img_b = {"filename": "b.png", "subfolder": "pictures", "type": "input"}
        parsed = patches.parse_patches({
            "frames": 124,
            "patches": [
                {
                    "id": "p_multi",
                    "kind": "keyframe_chunk",
                    "in_frame": 20,
                    "out_frame": 80,
                    "keyframe_guides": [
                        {"frame": 65, "image": img_b, "retouch_prompt": "Raise hand"},
                        {"frame": 35, "image": img_a, "retouch_prompt": "Fix face"},
                    ],
                },
                {
                    "id": "p_legacy",
                    "kind": "keyframe_chunk",
                    "in_frame": 80,
                    "out_frame": 110,
                    "guide_frame": 92,
                    "keyframe_image": img_a,
                },
            ],
        })
        self.assertEqual([g["frame"] for g in parsed[0]["keyframe_guides"]], [35, 65])
        self.assertEqual(parsed[0]["keyframe_guides"][0]["retouch_prompt"], "Fix face")
        self.assertEqual(parsed[0]["keyframe_guides"][1]["retouch_prompt"], "Raise hand")
        self.assertEqual(parsed[0]["guide_frame"], 35)
        self.assertEqual(parsed[0]["keyframe_image"]["filename"], "a.png")

        self.assertEqual(parsed[1]["keyframe_guides"], [
            {"frame": 92, "image": img_a, "retouch_prompt": ""},
        ])

        for bad in (
            {
                "id": "dup",
                "kind": "keyframe_chunk",
                "in_frame": 20,
                "out_frame": 80,
                "keyframe_guides": [{"frame": 35, "image": None}, {"frame": 35, "image": None}],
            },
            {
                "id": "oob_hi",
                "kind": "keyframe_chunk",
                "in_frame": 20,
                "out_frame": 80,
                "keyframe_guides": [{"frame": 80, "image": None}],
            },
            {
                "id": "oob_lo",
                "kind": "keyframe_chunk",
                "in_frame": 20,
                "out_frame": 80,
                "keyframe_guides": [{"frame": 19, "image": None}],
            },
            {
                "id": "bad_img_trav",
                "kind": "keyframe_chunk",
                "in_frame": 20,
                "out_frame": 80,
                "keyframe_guides": [{"frame": 30, "image": {"filename": "../x.png", "subfolder": "h3_previews", "type": "output"}}],
            },
        ):
            with self.subTest(bad=bad["id"]):
                with self.assertRaises(ValueError):
                    patches.parse_patches({"frames": 124, "patches": [bad]})


if __name__ == "__main__":
    unittest.main()
