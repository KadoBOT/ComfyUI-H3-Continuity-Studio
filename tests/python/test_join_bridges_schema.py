"""Task 1 TDD tests for Join Bridges schema, validation, prompt compiler, dialogue warnings,
edge/pinned-audio digests, and Managed API v1 contracts/planning/artifacts."""

import copy
import json
import os
from pathlib import Path
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

from tests.continuity_support import enable_comfy_cpu

enable_comfy_cpu()

from h3_continuity import (  # noqa: E402
    bridges,
    dialogue,
    h3_prompt_validate,
    timeline as rules,
    timeline_prepare,
)
from h3_continuity.timeline_api import artifacts, contracts, planning, service  # noqa: E402
from h3_continuity.timeline_api.contracts import APIError  # noqa: E402

from .helpers import box, clip, cue, document, parse  # noqa: E402


def _length(index, frames=90):
    return {
        "frames": frames,
        "generated": frames,
        "carried": 0,
        "delivered_range": [index * frames, (index + 1) * frames],
        "generated_range": [0, frames],
    }


def _project(timeline, box_frames=90):
    return {
        "id": "p_jb",
        "revision": 1,
        "profile": "native",
        "profile_sha256": "0" * 64,
        "sequence": "seq_jb",
        "authored": {"timeline": copy.deepcopy(timeline)},
        "assets": [],
        "profile_snapshot": {"output_fps": 24},
        "prepared": {
            "timeline": copy.deepcopy(timeline),
            "settings": {"context_frames": 22, "width": 832, "height": 480},
            "boxes": [_length(i, b["frames"]) for i, b in enumerate(timeline["boxes"])],
            "assets": [],
            "fingerprint": "f_jb",
        },
    }


def _missing(*_):
    raise APIError("missing", "No record.", status=404)


def _planner(native, record_fn=_missing):
    profiles = SimpleNamespace(get=lambda *_: {}, prepare=lambda *_: {"fingerprint": "f_jb"})
    assets = SimpleNamespace(resolve=lambda *_: [], records=SimpleNamespace(get_blob_record=record_fn))
    return planning.Planner(profiles, assets, lambda body: native)


class JoinBridgesSchemaTest(unittest.TestCase):
    def test_parse_flf2va_and_edit_bridges_and_requires(self):
        # 1. Legacy insert bridge stays 100% backward-compatible without join-bridges-1
        legacy = parse(
            [box("a", 56), box("b", 56, cut=True)],
            bridges=[{"before": "b", "frames": 29, "seed": 7, "prompt": "Slow pan."}],
        )
        self.assertEqual(len(legacy.bridges), 1)
        self.assertEqual(legacy.bridges[0].get("mode", "insert"), "insert")
        self.assertFalse(legacy.bridges[0].get("bypass", False))
        self.assertEqual(legacy.replacements, [])

        # 2. flf2va + edit + legacy replace parse cleanly
        tl = parse(
            [box("a", 90), box("b", 90, cut=True), box("c", 90, cut=True), box("d", 90, cut=True)],
            requires=["join-bridges-1", "replacement-bridges-1"],
            bridges=[
                {
                    "before": "b",
                    "mode": "flf2va",
                    "frames": 37,
                    "seed": 11,
                    "prompt": "Sweep right into the warm room.",
                    "camera": {
                        "movement_id": "move-whip-pan",
                        "variant_id": "whip-right",
                        "speed": "fast",
                        "amplitude": "large",
                    },
                    "seam_mode": "motion_blur",
                    "bypass": False,
                },
                {
                    "before": "c",
                    "mode": "edit",
                    "left": 18,
                    "right": 19,
                    "seed": 12,
                    "prompt": "Continuous whip pan.",
                    "camera": {"movement": "dolly in", "direction": "forward", "speed": "slow", "amplitude": "small"},
                    "seam_mode": "rack_focus",
                    "audio_mode": "keep_original",
                    "bypass": True,
                },
                {
                    "before": "d",
                    "mode": "replace",
                    "left": 14,
                    "right": 15,
                    "seed": 13,
                    "prompt": "Legacy replace.",
                },
            ],
        )
        self.assertIn("join-bridges-1", rules.REQUIRES)
        self.assertEqual(rules.FLF2VA_BRIDGE_PRESETS, (20, 37, 54, 71, 88))
        self.assertEqual(rules.EDIT_BRIDGE_PRESETS, (12, 29, 46, 63, 80, 97, 114))
        self.assertEqual([b["before"] for b in tl.bridges], ["b", "c"])
        self.assertEqual([b["before"] for b in tl.replacements], ["d"])
        # movement_id/variant_id hydrated movement & direction from camera_catalog
        self.assertEqual(tl.bridges[0]["camera"]["movement_id"], "move-whip-pan")
        self.assertEqual(tl.bridges[0]["camera"]["variant_id"], "whip-right")
        self.assertTrue(tl.bridges[0]["camera"]["movement"])
        self.assertEqual(tl.bridges[0]["seam_mode"], "motion_blur")
        self.assertEqual(tl.bridges[1]["mode"], "edit")
        self.assertEqual(tl.bridges[1]["left"], 18)
        self.assertEqual(tl.bridges[1]["right"], 19)
        self.assertEqual(tl.bridges[1]["audio_mode"], "keep_original")
        self.assertTrue(tl.bridges[1]["bypass"])

        # 3. Reject invalid bridge definitions
        bad_bridges = [
            {"before": "b", "mode": "edit", "frames": 37, "left": 18, "right": 19},
            {"before": "b", "mode": "flf2va", "frames": 37, "left": 18},
            {"before": "b", "mode": "insert", "frames": 29, "seam_mode": "motion_blur"},
            {"before": "b", "mode": "edit", "left": 0, "right": 20},
            {"before": "b", "mode": "edit", "left": 4, "right": 5},       # total 9 < 10
            {"before": "b", "mode": "edit", "left": 61, "right": 60},     # total 121 > 120
            {"before": "b", "mode": "flf2va", "frames": 9},
            {"before": "b", "mode": "flf2va", "frames": 121},
            {"before": "b", "mode": "flf2va", "frames": 37, "seam_mode": "lens_flare"},
            {"before": "b", "mode": "edit", "left": 18, "right": 19, "audio_mode": "mute"},
            {"before": "b", "mode": "flf2va", "frames": 37, "camera": {"movement": "pan", "bogus": 1}},
            {"before": "b", "mode": "flf2va", "frames": 37, "camera": {"movement_id": "nonexistent-move"}},
            {"before": "b", "mode": "flf2va", "frames": 37, "bypass": "yes"},
        ]
        for bad in bad_bridges:
            with self.subTest(bad=bad):
                with self.assertRaises(rules.BridgeError):
                    parse([box("a", 90), box("b", 90, cut=True)], bridges=[bad])

    def test_auto_compiled_bridge_prompt_header_and_zero_lint_warnings(self):
        """Review Focus #4: empty user prompt with camera + seam_mode auto-compiles cleanly with 0 lint_screen_fx hits."""
        for mode in ("flf2va", "edit"):
            for seam_mode in ("auto", "motion_blur", "rack_focus", "foreground_pass"):
                with self.subTest(mode=mode, seam_mode=seam_mode):
                    br = (
                        {"before": "b", "mode": "flf2va", "frames": 37, "prompt": ""}
                        if mode == "flf2va"
                        else {"before": "b", "mode": "edit", "left": 18, "right": 19, "prompt": ""}
                    )
                    br["camera"] = {
                        "movement_id": "move-whip-pan",
                        "variant_id": "whip-right",
                        "speed": "fast",
                        "amplitude": "large",
                    }
                    br["seam_mode"] = seam_mode
                    tl = parse(
                        [box("a", 90), box("b", 90, cut=True)],
                        prompt="Warm cinematic daylight @image1 @video1",
                        bridges=[br],
                    )
                    bridge = tl.bridges[0]
                    self.assertEqual(bridges.problem(tl, bridge), "")
                    compiled = bridges.compile_bridge_prompt(tl, bridge)
                    if mode == "flf2va":
                        expected_header = (
                            "How the reference pictures align with the target video — "
                            "Picture 1 (from Shot 1) aligns with the 0.00-second mark of the target video; "
                            "Picture 2 (from Shot 1) aligns with the 1.62-second mark of the target video."
                        )
                        self.assertTrue(compiled.startswith(expected_header), compiled)
                        self.assertNotIn("<Video 1>", compiled)
                    else:
                        self.assertTrue(
                            compiled.startswith(
                                "subject_definitions:\n<Video 1> shows the outgoing shot leading directly into"
                            ),
                            compiled,
                        )
                        self.assertIn("<Video 2> shows the incoming shot immediately following", compiled)
                        self.assertIn("with zero hard cuts or abrupt scene switches", compiled)
                        self.assertNotIn("Picture 2", compiled)
                    self.assertNotIn("@image", compiled)
                    self.assertNotIn("@video", compiled)
                    self.assertEqual(h3_prompt_validate.lint_screen_fx(compiled), [])

        # Grid helper sanity: 17k+3 presets land natively on 17k+5 with generated == N + 2
        for n in (20, 37, 54, 71, 88, 105):
            self.assertEqual(bridges.flf2va_generated_frames(n), n + 2)
        self.assertEqual(bridges.flf2va_generated_frames(29), 39)
        self.assertEqual(bridges.flf2va_generated_frames(10), 22)

    def test_insert_layout_backward_compatibility(self):
        tl = parse(
            [box("a", 56), box("b", 56, cut=True)],
            prompt="Moody neon street.",
            bridges=[{"before": "b", "frames": 29, "seed": 42, "prompt": "Slow push forward."}],
        )
        br = tl.bridges[0]
        expected_legacy = rules._digest({
            "prompt": bridges.prompt(tl, br),
            "frames": 29,
            "seed": 42,
        })
        self.assertEqual(bridges.layout(tl, br), expected_legacy)

    def test_loop_to_start_last_clip_edit_requires_two_surviving_frames(self):
        """Review Focus #2: loop_to_start last clip trims 1 wrap frame so edit needs V_B - right >= 2."""
        # V_B = 20 (exact), right = 19 -> surviving == 1 -> blocked
        tl_bad = parse(
            [box("a", 56), box("b", 20, cut=True, exact=True, loop_to_start=True)],
            bridges=[{"before": "b", "mode": "edit", "left": 18, "right": 19, "prompt": "Whip pan."}],
        )
        problem = bridges.problem(tl_bad, tl_bad.bridges[0])
        self.assertTrue(problem)
        self.assertIn("loop", problem.lower())

        # V_B = 20 (exact), right = 18 -> surviving == 2 -> allowed
        tl_ok = parse(
            [box("a", 56), box("b", 20, cut=True, exact=True, loop_to_start=True)],
            bridges=[{"before": "b", "mode": "edit", "left": 19, "right": 18, "prompt": "Whip pan."}],
        )
        self.assertEqual(bridges.problem(tl_ok, tl_ok.bridges[0]), "")

    def test_cross_bridge_non_overlap_and_insert_carry_cap(self):
        # edit + edit on shared Clip B (V_B = 30 exact): right_1=15 + left_2=15 -> 0 surviving -> blocked
        tl_overlap = parse(
            [box("a", 56), box("b", 30, cut=True, exact=True), box("c", 56, cut=True)],
            bridges=[
                {"before": "b", "mode": "edit", "left": 15, "right": 15, "prompt": "Move 1."},
                {"before": "c", "mode": "edit", "left": 15, "right": 15, "prompt": "Move 2."},
            ],
        )
        self.assertTrue(bridges.problem(tl_overlap, tl_overlap.bridges[0]))
        self.assertTrue(bridges.problem(tl_overlap, tl_overlap.bridges[1]))

        # edit before B (right=15) + insert after B on V_B=25 exact -> surviving 10 >= 5 -> ok, insert C capped to 5
        tl_cap = parse(
            [box("a", 56), box("b", 25, cut=True, exact=True), box("c", 56, cut=True)],
            bridges=[
                {"before": "b", "mode": "edit", "left": 15, "right": 15, "prompt": "Edit move."},
                {"before": "c", "mode": "insert", "frames": 29, "prompt": "Latent blend."},
            ],
        )
        self.assertEqual(bridges.problem(tl_cap, tl_cap.bridges[1]), "")
        self.assertEqual(bridges.adjacent_edit_margins(tl_cap, 1), (15, 0))
        plan_ins = bridges.plan(tl_cap, tl_cap.bridges[1], 22, True, 832, 480, {"frames": 25}, {"frames": 56})
        self.assertEqual(plan_ins.carried, 5)
        self.assertEqual(plan_ins.generated, 5 + 29 + 22)

        # edit before B (right=22) + insert after B on V_B=25 exact -> surviving 3 < 5 -> blocked
        tl_ins_blocked = parse(
            [box("a", 56), box("b", 25, cut=True, exact=True), box("c", 56, cut=True)],
            bridges=[
                {"before": "b", "mode": "edit", "left": 15, "right": 22, "prompt": "Edit move."},
                {"before": "c", "mode": "insert", "frames": 29, "prompt": "Latent blend."},
            ],
        )
        self.assertTrue(bridges.problem(tl_ins_blocked, tl_ins_blocked.bridges[1]))

        # edit before B (right=24) + flf2va after B on V_B=25 exact -> surviving 1 >= 1 -> ok
        tl_flf_ok = parse(
            [box("a", 56), box("b", 25, cut=True, exact=True), box("c", 56, cut=True)],
            bridges=[
                {"before": "b", "mode": "edit", "left": 13, "right": 24, "prompt": "Edit move."},
                {"before": "c", "mode": "flf2va", "frames": 20, "prompt": "FLF2VA move."},
            ],
        )
        self.assertEqual(bridges.problem(tl_flf_ok, tl_flf_ok.bridges[1]), "")

    def test_lock_conflicts_and_dialogue_warnings(self):
        # Locked in_full_video clip spans 0..10s; cut between box a (48f = 2s) and box b (48f) sits at 2.0s.
        locked = clip(slot="audio1", start=0.0, source_start=0.0, duration=10.0, locked=True, in_full_video=True)

        # Active flf2va inside locked audio -> blocked
        tl_flf = parse(
            [box("a", 48), box("b", 48, cut=True)],
            audio_clips=[locked],
            bridges=[{"before": "b", "mode": "flf2va", "frames": 37, "prompt": "Move."}],
        )
        conflicts = dialogue.lock_conflicts(tl_flf)
        self.assertEqual(len(conflicts), 1)
        self.assertIn("In-Place Replace (0s)", conflicts[0])

        # Bypassed flf2va inside locked audio -> no conflict
        tl_flf_bypass = parse(
            [box("a", 48), box("b", 48, cut=True)],
            audio_clips=[locked],
            bridges=[{"before": "b", "mode": "flf2va", "frames": 37, "prompt": "Move.", "bypass": True}],
        )
        self.assertEqual(dialogue.lock_conflicts(tl_flf_bypass), [])

        # Active edit inside locked audio -> zero lock conflicts, AND emits dialogue warning when on_screen cue overlaps [30, 67)
        tl_edit_keep = parse(
            [box("a", 48), box("b", 48, cut=True)],
            audio_clips=[locked],
            dialogue={"version": 1, "cues": [cue("c1", start=1.5, end=2.5, portrayal="on_screen")]},
            bridges=[{"before": "b", "mode": "edit", "left": 18, "right": 19, "audio_mode": "keep_original", "prompt": "Move."}],
        )
        self.assertEqual(dialogue.lock_conflicts(tl_edit_keep), [])
        warns_keep = bridges.dialogue_warnings(tl_edit_keep, tl_edit_keep.bridges[0])
        self.assertEqual(len(warns_keep), 1)
        self.assertEqual(warns_keep[0]["kind"], "dialogue_keep_original")

        # Regenerate audio overlapping speech -> stronger regenerate warning
        tl_edit_regen = parse(
            [box("a", 48), box("b", 48, cut=True)],
            audio_clips=[locked],
            dialogue={"version": 1, "cues": [cue("c1", start=1.5, end=2.5, portrayal="unknown")]},
            bridges=[{"before": "b", "mode": "edit", "left": 18, "right": 19, "audio_mode": "regenerate", "prompt": "Move."}],
        )
        warns_regen = bridges.dialogue_warnings(tl_edit_regen, tl_edit_regen.bridges[0])
        self.assertEqual(len(warns_regen), 1)
        self.assertEqual(warns_regen[0]["kind"], "dialogue_regenerate")

    def test_edge_digest_windows_and_pinned_audio_isolation(self):
        with tempfile.TemporaryDirectory() as tmp:
            # Create dummy video files so edge_digest stats them
            for fname in ("seg_0001.mp4", "seg_0002.mp4"):
                with open(os.path.join(tmp, fname), "wb") as fh:
                    fh.write(b"fake-mp4")
            manifest = {
                "segments": [
                    {"index": 1, "stem": "seg_0001", "frames": 90, "created": "2026-12-21T00:00:01",
                     "timeline": {"box": "a"}, "video": {"file": "seg_0001.mp4", "frames": 90}},
                    {"index": 2, "stem": "seg_0002", "frames": 90, "created": "2026-12-21T00:00:02",
                     "timeline": {"box": "b"}, "video": {"file": "seg_0002.mp4", "frames": 90}},
                ],
                "bridges": [],
                "patches": [
                    {"patch": "p_mid", "box": "a", "stem": "patch_p_mid", "created": "2026-12-21T00:00:03",
                     "base_take": "2026-12-21T00:00:01",
                     "timeline": {"patch": "p_mid", "base_take": "2026-12-21T00:00:01"},
                     "video": {"file": "seg_0001.mp4", "frames": 10}},
                ],
            }
            # Patch at frames [20, 30) of 90-frame clip A:
            # - Outside flf2va window=1 ([89, 90)) -> flf2va digest unchanged!
            # - Inside edit window=max(EDGE_WINDOW, left+1)=61 ([29, 90)) -> edit digest changes!
            tl_no_patch = parse([box("a", 90), box("b", 90, cut=True)])
            tl_with_patch = parse(
                [box("a", 90, patches=[{"id": "p_mid", "kind": "ai_chunk", "in_frame": 20, "out_frame": 30, "prompt": "x"}]),
                 box("b", 90, cut=True)],
                requires=["clip-edits-1"],
            )
            d_flf_0 = bridges.edge_digest(tmp, tl_no_patch, 0, manifest["segments"][0], "before", manifest, window=1)
            d_flf_1 = bridges.edge_digest(tmp, tl_with_patch, 0, manifest["segments"][0], "before", manifest, window=1)
            self.assertEqual(d_flf_0, d_flf_1)

            d_edit_0 = bridges.edge_digest(tmp, tl_no_patch, 0, manifest["segments"][0], "before", manifest, window=61)
            d_edit_1 = bridges.edge_digest(tmp, tl_with_patch, 0, manifest["segments"][0], "before", manifest, window=61)
            self.assertNotEqual(d_edit_0, d_edit_1)

        # Pinned audio digest isolation: non-locked BGM -> None; locked in_full_video -> non-None digest
        bgm = clip(slot="audio1", start=0.0, source_start=0.0, duration=10.0, locked=False, in_full_video=True)
        locked = clip(slot="audio1", start=0.0, source_start=0.0, duration=10.0, locked=True, in_full_video=True)
        tl_bgm = parse(
            [box("a", 48), box("b", 48, cut=True)],
            audio_clips=[bgm],
            bridges=[{"before": "b", "mode": "edit", "left": 18, "right": 19, "audio_mode": "keep_original", "prompt": "Pan."}],
        )
        self.assertIsNone(bridges.pinned_audio_digest(tl_bgm, tl_bgm.bridges[0]))

        tl_locked = parse(
            [box("a", 48), box("b", 48, cut=True)],
            audio_clips=[locked],
            bridges=[{"before": "b", "mode": "edit", "left": 18, "right": 19, "audio_mode": "keep_original", "prompt": "Pan."}],
        )
        d_locked = bridges.pinned_audio_digest(tl_locked, tl_locked.bridges[0])
        self.assertIsNotNone(d_locked)
        # Moving locked clip's source_start changes pinned_audio_digest
        locked_shifted = clip(slot="audio1", start=0.0, source_start=1.5, duration=10.0, locked=True, in_full_video=True)
        tl_locked2 = parse(
            [box("a", 48), box("b", 48, cut=True)],
            audio_clips=[locked_shifted],
            bridges=[{"before": "b", "mode": "edit", "left": 18, "right": 19, "audio_mode": "keep_original", "prompt": "Pan."}],
        )
        self.assertNotEqual(d_locked, bridges.pinned_audio_digest(tl_locked2, tl_locked2.bridges[0]))
        # pin_target_audio=True even on non-locked audio1 pins it
        self.assertIsNotNone(bridges.pinned_audio_digest(tl_bgm, tl_bgm.bridges[0], pin_target_audio=True))

    def test_adjacent_edit_bypass_decoupling_and_managed_finalize(self):
        """Review Focus #3: sibling bypass decoupling + Managed API v1 overlay/bypassed/selection.bridges/finalize."""
        doc_both_active = document(
            [box("a", 90), box("b", 90, cut=True), box("c", 90, cut=True)],
            requires=["join-bridges-1"],
            bridges=[
                {"before": "b", "mode": "edit", "left": 18, "right": 19, "seed": 1, "prompt": "Move 1.", "audio_mode": "keep_original", "bypass": False},
                {"before": "c", "mode": "edit", "left": 18, "right": 19, "seed": 2, "prompt": "Move 2.", "audio_mode": "keep_original", "bypass": False},
            ],
        )
        doc_second_bypassed = copy.deepcopy(doc_both_active)
        doc_second_bypassed["bridges"][1]["bypass"] = True

        # Contracts validate both documents AND selection.kind == "bridges"
        self.assertEqual(contracts.validate("timeline", doc_both_active), doc_both_active)
        self.assertEqual(contracts.validate("timeline", doc_second_bypassed), doc_second_bypassed)
        sel = contracts.validate("selection", {"kind": "bridges", "ids": ["b"], "rerender": True})
        self.assertEqual(sel["kind"], "bridges")

        # Sibling bypass decoupling: bridge:b layout, key, and Managed API input_sha256 do NOT change!
        tl_1 = rules.parse(json.dumps(doc_both_active))
        tl_2 = rules.parse(json.dumps(doc_second_bypassed))
        known = bridges.settings(832, 480, 22, True)
        self.assertEqual(bridges.layout(tl_1, tl_1.bridges[0]), bridges.layout(tl_2, tl_2.bridges[0]))
        self.assertEqual(bridges.key(tl_1, tl_1.bridges[0], known), bridges.key(tl_2, tl_2.bridges[0], known))

        native = {
            "ok": True,
            "boxes": [{"id": bid, "status": "done"} for bid in ("a", "b", "c")],
            "bridges": [
                {"box": "b", "mode": "edit", "status": "done", "bypass": False},
                {"box": "c", "mode": "edit", "status": "pending", "bypass": True},
            ],
            "unit_evidence": {
                "box:a": "ea", "box:b": "eb", "box:c": "ec", "bridge:b": "ebr_b",
            },
            "manifest_sha256": "1" * 64,
        }
        p1 = _planner(native)._units(_project(doc_both_active))
        p2 = _planner(native)._units(_project(doc_second_bypassed))
        u_b_1 = next(u for u in p1 if u["id"] == "bridge:b")
        u_b_2 = next(u for u in p2 if u["id"] == "bridge:b")
        self.assertEqual(u_b_1["input_sha256"], u_b_2["input_sha256"])

        # Plan with bridge:c bypassed -> action="bypassed", excluded from media_units & splice_ranges;
        # bridge:b active edit -> included in media_units, overlay=True & delta_frames=0 in splice_ranges, total_frames == 270
        plan = _planner(native).plan(_project(doc_second_bypassed), {"kind": "all"})
        by_id = {u["id"]: u for u in plan["units"]}
        self.assertEqual(by_id["bridge:c"]["action"], "bypassed")
        self.assertEqual(by_id["bridge:b"]["delta_frames"], 0)
        self.assertEqual(plan["total_frames"], 270)
        m_ids = [u["id"] for u in planning.media_units(plan["units"])]
        self.assertIn("bridge:b", m_ids)
        self.assertNotIn("bridge:c", m_ids)
        br_ranges = [r for r in plan["splice_ranges"] if r["unit_id"].startswith("bridge:")]
        self.assertEqual(br_ranges, [{"unit_id": "bridge:b", "range": [72, 109], "overlay": True, "delta_frames": 0}])

        # selection.kind == "bridges" forces rerender on bridge:b
        plan_sel = _planner(native).plan(_project(doc_second_bypassed), {"kind": "bridges", "ids": ["b"], "rerender": True})
        by_id_sel = {u["id"]: u for u in plan_sel["units"]}
        self.assertEqual(by_id_sel["bridge:b"]["action"], "render")

        # Verify artifacts.finalize() skips bypassed bridge:c (no 409) and excludes edit bridge:b from full_video output_frames (270, not 307!)
        proj = _project(doc_second_bypassed)
        verified_records = {
            f"p_jb:{u['id']}": {"verified": True, "input_sha256": u["input_sha256"], "native_sha256": native["unit_evidence"][u["id"]]}
            for u in planning.media_units(plan["units"])
        }
        with tempfile.TemporaryDirectory() as tmp_art:
            records_stub = SimpleNamespace(
                root=Path(tmp_art),
                get_blob_record=lambda kind, key: verified_records[key],
            )
            art_mgr = artifacts.Artifacts(records_stub, tmp_art)
            captured_snapshots = []

            def fake_snapshot(project_arg, job_arg, descriptor, *, expected_frames, kind):
                captured_snapshots.append((kind, expected_frames, descriptor.get("output_frames")))
                return {"id": f"art_{kind}_{len(captured_snapshots)}", "kind": kind, "audio": {"sample_rate": 32000}}

            job = {
                "id": "job1", "revision": 1, "profile_sha256": "0" * 64, "owner_token": "tok",
                "selection": {"kind": "all"}, "plan": plan,
            }
            native_facade = SimpleNamespace(status=lambda *a, **k: {"ok": True, "full_video": {"file": "full.mp4", "frames": 270}})
            with mock.patch.object(artifacts, "native_status", return_value=native), \
                 mock.patch.object(art_mgr, "_unit", return_value={"file": "u.mp4"}), \
                 mock.patch.object(art_mgr, "snapshot", side_effect=fake_snapshot):
                art_mgr.finalize(proj, job, native_facade)

        # Should snapshot 3 boxes + 1 active edit bridge (37f) + 1 full_video (270f, output_frames=270 — NOT 307!)
        self.assertEqual([k for k, _, _ in captured_snapshots], ["box", "box", "box", "bridge", "full_video"])
        self.assertEqual(captured_snapshots[3][1], 37)
        self.assertEqual(captured_snapshots[4], ("full_video", 270, 270))

        # Verify capabilities() and timeline_prepare.instructions() advertise new limits
        api = service.TimelineAPI(None, SimpleNamespace(list=lambda: []), None)
        caps = api.capabilities()["limits"]
        self.assertEqual(caps["bridge_modes"], ["insert", "flf2va", "edit"])
        self.assertEqual(caps["flf2va_bridge_presets"], [20, 37, 54, 71, 88])
        self.assertEqual(caps["edit_bridge_presets"], [12, 29, 46, 63, 80, 97, 114])
        prep_limits = timeline_prepare.instructions()["limits"]
        self.assertEqual(prep_limits["bridge_modes"], ["insert", "flf2va", "edit"])
        self.assertEqual(prep_limits["flf2va_bridge_presets"], [20, 37, 54, 71, 88])
        self.assertEqual(prep_limits["edit_bridge_presets"], [12, 29, 46, 63, 80, 97, 114])

    def test_review_fixes_shared_prompt_pin_settings_forced_bypass_and_delta_frames(self):
        # Fix #6: non-empty shared timeline.prompt satisfies flf2va/edit prompt requirement even when
        # bridge.prompt == "", camera is absent, and seam_mode == "auto"
        for mode in ("flf2va", "edit"):
            br_spec = (
                {"before": "b", "mode": "flf2va", "frames": 37, "prompt": ""}
                if mode == "flf2va"
                else {"before": "b", "mode": "edit", "left": 18, "right": 19, "prompt": ""}
            )
            tl_shared = parse(
                [box("a", 90), box("b", 90, cut=True)],
                prompt="Soft golden-hour dusk over wet cobblestones @image1",
                bridges=[br_spec],
            )
            self.assertEqual(bridges.problem(tl_shared, tl_shared.bridges[0]), "")
            compiled = bridges.compile_bridge_prompt(tl_shared, tl_shared.bridges[0])
            if mode == "flf2va":
                self.assertIn("aligns with the 0.00-second mark", compiled)
            else:
                self.assertIn("<Video 1> shows the outgoing shot leading directly into", compiled)
                self.assertIn("<Video 2> shows the incoming shot immediately following", compiled)
            self.assertIn("Soft golden-hour dusk over wet cobblestones", compiled)
            self.assertNotIn("@image1", compiled)

            # Still rejected when shared prompt, bridge prompt, camera, and seam_mode are all empty/auto
            tl_empty = parse([box("a", 90), box("b", 90, cut=True)], prompt="", bridges=[br_spec])
            self.assertIn("no prompt", bridges.problem(tl_empty, tl_empty.bridges[0]))

        # Fix #2 guard: pin_target_audio inside `known` is NEVER included in bridges.key()["settings"]
        tl_ins = parse(
            [box("a", 56), box("b", 56, cut=True)],
            bridges=[{"before": "b", "frames": 29, "seed": 5, "prompt": "Slow move."}],
        )
        known_base = bridges.settings(832, 480, 22, True)
        known_with_pin = {**known_base, "pin_target_audio": True}
        k1 = bridges.key(tl_ins, tl_ins.bridges[0], known_base)
        k2 = bridges.key(tl_ins, tl_ins.bridges[0], known_with_pin)
        self.assertNotIn("pin_target_audio", k2["settings"])
        self.assertEqual(k1["settings"], k2["settings"])

        # Fix #7 & #11b:
        # - Explicitly rendering a bypassed bridge (`selection.kind == "bridges"`) keeps it in media_units()
        #   and snapshots its artifact in finalize() without inflating full_video output_frames (delta_frames == 0).
        # - Inserting (`insert`/`flf2va`) splice_ranges items include "delta_frames": bridge["frames"].
        doc = document(
            [box("a", 90), box("b", 90, cut=True), box("c", 90, cut=True)],
            requires=["join-bridges-1"],
            bridges=[
                {"before": "b", "mode": "flf2va", "frames": 37, "seed": 1, "prompt": "Sweep right."},
                {"before": "c", "mode": "edit", "left": 18, "right": 19, "seed": 2, "prompt": "Whip pan.", "bypass": True},
            ],
        )
        native = {
            "ok": True,
            "boxes": [{"id": bid, "status": "done"} for bid in ("a", "b", "c")],
            "bridges": [
                {"box": "b", "mode": "flf2va", "status": "done", "bypass": False},
                {"box": "c", "mode": "edit", "status": "done", "bypass": True},
            ],
            "unit_evidence": {
                "box:a": "ea", "box:b": "eb", "box:c": "ec", "bridge:b": "ebr_b", "bridge:c": "ebr_c",
            },
            "manifest_sha256": "2" * 64,
        }
        plan_forced = _planner(native).plan(_project(doc), {"kind": "bridges", "ids": ["c"], "rerender": True})
        by_id = {u["id"]: u for u in plan_forced["units"]}
        self.assertEqual(by_id["bridge:c"]["action"], "render")
        self.assertEqual(by_id["bridge:c"]["delta_frames"], 0)
        # Fix #7: forced bypassed bridge IS included in media_units()
        m_ids = [u["id"] for u in planning.media_units(plan_forced["units"])]
        self.assertIn("bridge:c", m_ids)
        # Fix #11b: inserting flf2va splice_range includes delta_frames == 37; bypassed bridge:c omitted from splice_ranges
        br_ranges = [r for r in plan_forced["splice_ranges"] if r["unit_id"].startswith("bridge:")]
        self.assertEqual(br_ranges, [{"unit_id": "bridge:b", "range": [90, 127], "delta_frames": 37}])
        self.assertEqual(plan_forced["total_frames"], 307)

        # Verify finalize() snapshots forced bypassed bridge:c (37f) AND keeps full_video output_frames == 307 (not 344!)
        proj = _project(doc)
        verified_records = {
            f"p_jb:{u['id']}": {"verified": True, "input_sha256": u["input_sha256"], "native_sha256": native["unit_evidence"][u["id"]]}
            for u in planning.media_units(plan_forced["units"])
        }
        with tempfile.TemporaryDirectory() as tmp_art:
            records_stub = SimpleNamespace(
                root=Path(tmp_art),
                get_blob_record=lambda kind, key: verified_records[key],
            )
            art_mgr = artifacts.Artifacts(records_stub, tmp_art)
            snaps = []

            def fake_snap(project_arg, job_arg, descriptor, *, expected_frames, kind):
                snaps.append((kind, expected_frames, descriptor.get("output_frames")))
                return {"id": f"a_{len(snaps)}", "kind": kind, "audio": {"sample_rate": 32000}}

            job = {
                "id": "job2", "revision": 1, "profile_sha256": "0" * 64, "owner_token": "tok",
                "selection": {"kind": "bridges", "ids": ["c"], "rerender": True}, "plan": plan_forced,
            }
            native_facade = SimpleNamespace(status=lambda *a, **k: {"ok": True, "full_video": {"file": "full.mp4", "frames": 307}})
            with mock.patch.object(artifacts, "native_status", return_value=native), \
                 mock.patch.object(art_mgr, "_unit", return_value={"file": "u.mp4"}), \
                 mock.patch.object(art_mgr, "snapshot", side_effect=fake_snap):
                art_mgr.finalize(proj, job, native_facade)

        # 3 boxes + bridge:b (37f) + forced bypassed bridge:c (37f) + full_video (307f, output_frames=307)
        self.assertEqual([k for k, _, _ in snaps], ["box", "box", "box", "bridge", "bridge", "full_video"])
        self.assertEqual(snaps[4][1], 37)
        self.assertEqual(snaps[5], ("full_video", 307, 307))

    def test_single_move_bridge_prompt_and_layout_digest_unchanged(self):
        """Review Focus #1: single-move bridges keep exact _camera_clause prose and identical layout() digests."""
        tl_plain = parse(
            [box("a", 90), box("b", 90, cut=True)],
            requires=["join-bridges-1"],
            bridges=[{
                "before": "b",
                "mode": "flf2va",
                "frames": 37,
                "seed": 11,
                "prompt": "Sweep right into the warm room.",
                "camera": {
                    "movement_id": "move-whip-pan",
                    "variant_id": "whip-right",
                    "speed": "fast",
                    "amplitude": "large",
                },
                "seam_mode": "motion_blur",
            }],
        )
        tl_empty_sec = parse(
            [box("a", 90), box("b", 90, cut=True)],
            requires=["join-bridges-1"],
            bridges=[{
                "before": "b",
                "mode": "flf2va",
                "frames": 37,
                "seed": 11,
                "prompt": "Sweep right into the warm room.",
                "camera": {
                    "movement_id": "move-whip-pan",
                    "variant_id": "whip-right",
                    "speed": "fast",
                    "amplitude": "large",
                    "secondary_movement_id": "",
                    "secondary_variant_id": "",
                    "secondary_movement": "",
                    "secondary_direction": "",
                },
                "seam_mode": "motion_blur",
            }],
        )
        cam_plain = tl_plain.bridges[0]["camera"]
        cam_empty_sec = tl_empty_sec.bridges[0]["camera"]
        self.assertFalse(any(k.startswith("secondary_") for k in cam_plain))
        self.assertEqual(cam_plain, cam_empty_sec)
        self.assertEqual(bridges.layout(tl_plain, tl_plain.bridges[0]), bridges.layout(tl_empty_sec, tl_empty_sec.bridges[0]))

        self.assertEqual(
            bridges._camera_clause({"movement": "dolly in", "direction": "forward", "speed": "slow", "amplitude": "small"}),
            "Execute a slow, small-amplitude dolly in moving forward across the transition.",
        )
        self.assertEqual(
            bridges._camera_clause(cam_plain),
            "Execute a fast, large-amplitude whip-pan moving rapid blurred horizontal whip-pan right across the transition."
            if "whip-pan" not in cam_plain["direction"].lower()
            else f"Execute a fast, large-amplitude {cam_plain['direction'].lower()} across the transition.",
        )

    def test_bridge_compound_camera_validation_backfill_and_prompt_clause(self):
        doc_up = document(
            [box("a", 90), box("b", 90, cut=True)],
            requires=["join-bridges-1"],
            bridges=[{
                "before": "b",
                "mode": "flf2va",
                "frames": 37,
                "seed": 21,
                "prompt": "",
                "camera": {
                    "movement_id": "move-orbit-360",
                    "variant_id": "orbit-cw",
                    "secondary_movement_id": "move-crane",
                    "secondary_variant_id": "crane-up",
                    "speed": "slow",
                    "amplitude": "large",
                },
                "seam_mode": "auto",
            }],
        )
        self.assertEqual(contracts.validate("timeline", doc_up), doc_up)
        tl_up = rules.parse(json.dumps(doc_up))
        br_up = tl_up.bridges[0]
        cam = br_up["camera"]
        self.assertEqual(cam["movement"], "Orbit")
        self.assertEqual(cam["direction"], "Full 360-degree clockwise rotation circling the subject")
        self.assertEqual(cam["secondary_movement_id"], "move-crane")
        self.assertEqual(cam["secondary_variant_id"], "crane-up")
        self.assertEqual(cam["secondary_movement"], "Crane Up")
        self.assertEqual(cam["secondary_direction"], "Sweeping ascent lifting away from subject to reveal scale")

        expected_clause = (
            "Execute a slow, large-amplitude orbit moving full 360-degree clockwise rotation circling the subject "
            "while craning up, sweeping ascent lifting away from subject to reveal scale across the transition."
        )
        self.assertEqual(bridges._camera_clause(cam), expected_clause)
        compiled = bridges.compile_bridge_prompt(tl_up, br_up)
        self.assertIn(expected_clause, compiled)
        self.assertEqual(h3_prompt_validate.lint_screen_fx(compiled), [])

        # Compound bridge with concise empty secondary_direction has no stray comma before "across the transition"
        self.assertEqual(
            bridges._camera_clause({
                "movement": "Pull Out",
                "secondary_movement": "Pan Left",
                "speed": "slow",
                "amplitude": "small",
            }),
            "Execute a slow, small-amplitude pull out while panning left across the transition.",
        )

        # Changing secondary variant changes bridges.layout() digest
        doc_down = copy.deepcopy(doc_up)
        doc_down["bridges"][0]["camera"]["secondary_variant_id"] = "crane-down"
        tl_down = rules.parse(json.dumps(doc_down))
        self.assertNotEqual(bridges.layout(tl_up, br_up), bridges.layout(tl_down, tl_down.bridges[0]))

    def test_bridge_compound_feel_canonicalization_and_orphan_secondary_rejected(self):
        """Review Focus #2: Feel-as-Primary canonicalizes identically to Feel-as-Secondary; orphan & conflicting secondaries fail."""
        expected_gritty = (
            "Execute a fast, large-amplitude low-angle chase moving low aggressive chase sweeping tightly past "
            "and around the moving subject across the transition, with subtle handheld micro-tremor."
        )
        tl_std_first = parse(
            [box("a", 90), box("b", 90, cut=True)],
            requires=["join-bridges-1"],
            bridges=[{
                "before": "b",
                "mode": "edit",
                "left": 18,
                "right": 19,
                "prompt": "",
                "camera": {
                    "movement_id": "move-low-chase",
                    "variant_id": "low-chase",
                    "secondary_movement_id": "move-handheld",
                    "secondary_variant_id": "shake-slight",
                    "speed": "fast",
                    "amplitude": "large",
                },
            }],
        )
        tl_feel_first = parse(
            [box("a", 90), box("b", 90, cut=True)],
            requires=["join-bridges-1"],
            bridges=[{
                "before": "b",
                "mode": "edit",
                "left": 18,
                "right": 19,
                "prompt": "",
                "camera": {
                    "movement_id": "move-handheld",
                    "variant_id": "shake-slight",
                    "secondary_movement_id": "move-low-chase",
                    "secondary_variant_id": "low-chase",
                    "speed": "fast",
                    "amplitude": "large",
                },
            }],
        )
        self.assertEqual(bridges._camera_clause(tl_std_first.bridges[0]["camera"]), expected_gritty)
        self.assertEqual(bridges._camera_clause(tl_feel_first.bridges[0]["camera"]), expected_gritty)

        # Every catalog combo recipe parses, validates against contracts, compiles, and has 0 lint_screen_fx warnings
        from h3_continuity import camera_catalog
        for recipe in camera_catalog.combo_recipes():
            with self.subTest(recipe=recipe["id"]):
                doc_r = document(
                    [box("a", 90), box("b", 90, cut=True)],
                    requires=["join-bridges-1"],
                    bridges=[{
                        "before": "b",
                        "mode": "flf2va",
                        "frames": 37,
                        "prompt": "",
                        "camera": {
                            "movement_id": recipe["primary"]["movementId"],
                            "variant_id": recipe["primary"]["variantId"],
                            "secondary_movement_id": recipe["secondary"]["movementId"],
                            "secondary_variant_id": recipe["secondary"]["variantId"],
                            "speed": recipe.get("speed") or "",
                            "amplitude": recipe.get("amplitude") or "",
                        },
                    }],
                )
                self.assertEqual(contracts.validate("timeline", doc_r), doc_r)
                tl_r = rules.parse(json.dumps(doc_r))
                compiled_r = bridges.compile_bridge_prompt(tl_r, tl_r.bridges[0])
                self.assertTrue(compiled_r)
                self.assertEqual(h3_prompt_validate.lint_screen_fx(compiled_r), [])

        # Feel secondary with empty secondary_direction strips leading "with " from CAMERA_PARTICIPLE_MAP
        self.assertEqual(
            bridges._camera_clause({
                "movement": "Low-Angle Chase",
                "secondary_movement": "Shake Slightly",
                "speed": "fast",
                "amplitude": "large",
            }),
            "Execute a fast, large-amplitude low-angle chase across the transition, with subtle handheld shake.",
        )

        # Orphan secondary fields & invalid catalog refs must raise BridgeError
        invalid_cameras = [
            ({"movement": "Orbit", "secondary_direction": "rising upward"}, "secondary_direction"),
            ({"movement": "Orbit", "secondary_variant_id": "crane-up"}, "secondary_variant_id"),
            ({"secondary_movement": "Crane Up"}, "primary"),
            ({"movement": "Orbit", "secondary_movement": 42}, "text"),
            ({"movement": "Orbit", "secondary_movement_id": "move-nonexistent"}, "catalog"),
            ({"movement": "Orbit", "secondary_movement_id": "move-crane", "secondary_variant_id": "orbit-cw"}, "does not belong"),
            (
                {"movement_id": "move-orbit-360", "secondary_movement_id": "move-side-track"},
                "Both moves slide or orbit laterally",
            ),
            (
                {"movement": "Orbit", "secondary_movement": "Side tracking"},
                "Both moves slide or orbit laterally",
            ),
            (
                {"movement_id": "move-static", "secondary_movement_id": "move-crane"},
                "Static lock cannot combine with motion",
            ),
            (
                {"movement_id": "move-crane", "secondary_movement_id": "move-static"},
                "Static lock cannot combine with motion",
            ),
            (
                {"movement_id": "move-orbit-360", "secondary_movement_id": "move-orbit-360"},
                "Already selected as primary move",
            ),
        ]
        for cam_obj, expected_substr in invalid_cameras:
            with self.subTest(camera=cam_obj):
                with self.assertRaises(rules.BridgeError) as ctx:
                    parse(
                        [box("a", 90), box("b", 90, cut=True)],
                        requires=["join-bridges-1"],
                        bridges=[{"before": "b", "mode": "flf2va", "frames": 37, "camera": cam_obj}],
                    )
                self.assertIn(expected_substr, str(ctx.exception))

    def test_edit_latent_carry_grid_and_layout_digest(self):
        """17k+12 edit bridges with >=5f surviving per side enable 5f latent carry; off-grid or <5f fall back."""
        for n in rules.EDIT_BRIDGE_PRESETS:
            left = n // 2
            right = n - left
            self.assertTrue(bridges.can_use_edit_latent_carry(n, 5, 5))
            self.assertFalse(bridges.can_use_edit_latent_carry(n, 4, 5))
            self.assertFalse(bridges.can_use_edit_latent_carry(n, 5, 4))
            tl = parse(
                [box("a", left + 5, exact=True), box("b", right + 5, cut=True, exact=True)],
                requires=["join-bridges-1"],
                bridges=[{"before": "b", "mode": "edit", "left": left, "right": right, "seed": 7, "prompt": "Whip pan."}],
            )
            br = tl.bridges[0]
            self.assertTrue(bridges.edit_carry_enabled(tl, br))
            self.assertEqual(bridges.edit_generated_frames(tl, br), (5, 5, n + 10))
            pl = bridges.plan(tl, br, 22, True, 832, 480, {"frames": left + 5}, {"frames": right + 5})
            self.assertEqual((pl.fresh, pl.frames, pl.carried, pl.generated), (False, n, 5, n + 10))
            self.assertEqual(pl.slots.mode, "ref2va")
            self.assertEqual(pl.slots.video_inputs, ["video1", "video2"])

        # Off-grid (18+19=37) and tight (<5f surviving) fall back cleanly to 0 carry + flf2va_generated_frames
        tl_off = parse(
            [box("a", 56, exact=True), box("b", 56, cut=True, exact=True)],
            requires=["join-bridges-1"],
            bridges=[{"before": "b", "mode": "edit", "left": 18, "right": 19, "seed": 7, "prompt": "Whip pan."}],
        )
        self.assertFalse(bridges.edit_carry_enabled(tl_off, tl_off.bridges[0]))
        self.assertEqual(bridges.edit_generated_frames(tl_off, tl_off.bridges[0]), (0, 0, 39))

        tl_tight = parse(
            [box("a", 18, exact=True), box("b", 56, cut=True, exact=True)],
            requires=["join-bridges-1"],
            bridges=[{"before": "b", "mode": "edit", "left": 14, "right": 15, "seed": 7, "prompt": "Whip pan."}],
        )
        tl_roomy = parse(
            [box("a", 19, exact=True), box("b", 56, cut=True, exact=True)],
            requires=["join-bridges-1"],
            bridges=[{"before": "b", "mode": "edit", "left": 14, "right": 15, "seed": 7, "prompt": "Whip pan."}],
        )
        self.assertFalse(bridges.edit_carry_enabled(tl_tight, tl_tight.bridges[0]))
        self.assertTrue(bridges.edit_carry_enabled(tl_roomy, tl_roomy.bridges[0]))
        # Carry mode change alters layout() digest so an old AddGuide take is automatically invalidated
        self.assertNotEqual(
            bridges.layout(tl_tight, tl_tight.bridges[0]),
            bridges.layout(tl_roomy, tl_roomy.bridges[0]),
        )

    def test_sequential_edit_bridges_adjacent_margins_carry_and_cache(self):
        """Sequential edit bridges subtract adjacent_edit_margins in carry eligibility, planning, and layout/cache keys."""
        known = bridges.settings(832, 480, 22, True)
        native = {
            "ok": True,
            "boxes": [{"id": bid, "status": "done"} for bid in ("a", "b", "c")],
            "bridges": [],
            "unit_evidence": {"box:a": "ea", "box:b": "eb", "box:c": "ec"},
            "manifest_sha256": "3" * 64,
        }

        def _seq_doc(v_b: int, *, left1=14, right1=15, left2=14, right2=15, bypass2=False):
            return document(
                [box("a", 56, exact=True), box("b", v_b, cut=True, exact=True), box("c", 56, cut=True, exact=True)],
                requires=["join-bridges-1"],
                bridges=[
                    {"before": "b", "mode": "edit", "left": left1, "right": right1, "seed": 7, "prompt": "Move 1."},
                    {"before": "c", "mode": "edit", "left": left2, "right": right2, "seed": 8, "prompt": "Move 2.", "bypass": bypass2},
                ],
            )

        # 1..4 surviving frames on shared clip B: valid, but carry disabled on BOTH bridges
        layouts_by_surv = {}
        keys_by_surv = {}
        shas_by_surv = {}
        for surv in (1, 2, 3, 4, 5, 6):
            # V_B = 35, right1 = 15 => left2 = 20 - surv leaves `surv` surviving frames on B
            left2 = 20 - surv
            right2 = 29 - left2  # keeps Bridge 2 on 17k+12 = 29 grid
            doc = _seq_doc(35, left1=14, right1=15, left2=left2, right2=right2)
            tl = rules.parse(json.dumps(doc))
            b1, b2 = tl.bridges[0], tl.bridges[1]
            self.assertEqual(bridges.problem(tl, b1), "")
            self.assertEqual(bridges.problem(tl, b2), "")

            bounds1 = bridges.edit_surviving_bounds(tl, b1)
            bounds2 = bridges.edit_surviving_bounds(tl, b2)
            self.assertEqual((bounds1.right_taken_b, bounds1.b_min, bounds1.b_max, bounds1.after_surviving),
                             (left2, 15, 35 - left2 - 1, surv))
            self.assertEqual((bounds2.left_taken_a, bounds2.a_min, bounds2.a_max, bounds2.before_surviving),
                             (15, 15, 35 - left2 - 1, surv))

            units = _planner(native)._units(_project(doc))
            u1 = next(u for u in units if u["id"] == "bridge:b")
            u2 = next(u for u in units if u["id"] == "bridge:c")
            # Bridges must remain independently renderable from their two parent boxes
            self.assertEqual(u1["dependencies"], ["box:a", "box:b"])
            self.assertEqual(u2["dependencies"], ["box:b", "box:c"])

            if surv < 5:
                self.assertFalse(bridges.edit_carry_enabled(tl, b1))
                self.assertFalse(bridges.edit_carry_enabled(tl, b2))
                self.assertEqual(bridges.edit_generated_frames(tl, b1), (0, 0, bridges.flf2va_generated_frames(29)))
                self.assertEqual(bridges.edit_generated_frames(tl, b2), (0, 0, bridges.flf2va_generated_frames(29)))
                pl1 = bridges.plan(tl, b1, 22, True, 832, 480, {"frames": 56}, {"frames": 35})
                pl2 = bridges.plan(tl, b2, 22, True, 832, 480, {"frames": 35}, {"frames": 56})
                self.assertEqual((pl1.carried, pl1.generated), (0, 39))
                self.assertEqual((pl2.carried, pl2.generated), (0, 39))
                self.assertEqual((u1["carried_frames"], u1["frozen_frames"], u1["generated_frames"]), (0, 0, 39))
                self.assertEqual((u2["carried_frames"], u2["frozen_frames"], u2["generated_frames"]), (0, 0, 39))
            else:
                self.assertTrue(bridges.edit_carry_enabled(tl, b1))
                self.assertTrue(bridges.edit_carry_enabled(tl, b2))
                self.assertEqual(bridges.edit_generated_frames(tl, b1), (5, 5, 39))
                self.assertEqual(bridges.edit_generated_frames(tl, b2), (5, 5, 39))
                self.assertEqual((u1["carried_frames"], u1["frozen_frames"], u1["generated_frames"]), (5, 5, 39))
                self.assertEqual((u2["carried_frames"], u2["frozen_frames"], u2["generated_frames"]), (5, 5, 39))

            layouts_by_surv[surv] = bridges.layout(tl, b1)
            keys_by_surv[surv] = bridges.key(tl, b1, known)
            shas_by_surv[surv] = u1["input_sha256"]

        # Shifting surviving frames within 1..4 or crossing the 5-frame threshold invalidates Bridge 1's layout/key/sha
        for s_a, s_b in [(1, 2), (2, 3), (3, 4), (4, 5)]:
            self.assertNotEqual(layouts_by_surv[s_a], layouts_by_surv[s_b])
            self.assertNotEqual(keys_by_surv[s_a], keys_by_surv[s_b])
            self.assertNotEqual(shas_by_surv[s_a], shas_by_surv[s_b])

        # Resizing neighbor while >= 5 surviving frames remain preserves Bridge 1's layout, key, and planning input_sha256
        self.assertEqual(layouts_by_surv[5], layouts_by_surv[6])
        self.assertEqual(keys_by_surv[5], keys_by_surv[6])
        self.assertEqual(shas_by_surv[5], shas_by_surv[6])

        # Bypassing an intruding neighbor (surv=3) invalidates Bridge 1 and re-enables carry
        doc_intrude = _seq_doc(35, left1=14, right1=15, left2=17, right2=12, bypass2=False)
        doc_bypassed = _seq_doc(35, left1=14, right1=15, left2=17, right2=12, bypass2=True)
        tl_intrude = rules.parse(json.dumps(doc_intrude))
        tl_bypassed = rules.parse(json.dumps(doc_bypassed))
        self.assertFalse(bridges.edit_carry_enabled(tl_intrude, tl_intrude.bridges[0]))
        self.assertTrue(bridges.edit_carry_enabled(tl_bypassed, tl_bypassed.bridges[0]))
        self.assertNotEqual(
            bridges.layout(tl_intrude, tl_intrude.bridges[0]),
            bridges.layout(tl_bypassed, tl_bypassed.bridges[0]),
        )
        self.assertNotEqual(
            bridges.key(tl_intrude, tl_intrude.bridges[0], known),
            bridges.key(tl_bypassed, tl_bypassed.bridges[0], known),
        )

        # Off-grid edit bridges (18+19=37): resizing neighbor within 1..4 surviving frames still invalidates cache,
        # while resizing with >=5 surviving frames preserves cache.
        off_layouts = {}
        off_shas = {}
        for surv in (3, 4, 5, 7):
            left2 = 25 - surv  # V_B=44, right1=19 => surviving = 44 - 19 - left2 = surv
            doc_off = _seq_doc(44, left1=18, right1=19, left2=left2, right2=12)
            tl_off = rules.parse(json.dumps(doc_off))
            b1_off = tl_off.bridges[0]
            self.assertFalse(bridges.edit_carry_enabled(tl_off, b1_off))
            off_layouts[surv] = bridges.layout(tl_off, b1_off)
            u1_off = next(u for u in _planner(native)._units(_project(doc_off)) if u["id"] == "bridge:b")
            off_shas[surv] = u1_off["input_sha256"]
        self.assertNotEqual(off_layouts[3], off_layouts[4])
        self.assertNotEqual(off_layouts[4], off_layouts[5])
        self.assertNotEqual(off_shas[3], off_shas[4])
        self.assertNotEqual(off_shas[4], off_shas[5])
        self.assertEqual(off_layouts[5], off_layouts[7])
        self.assertEqual(off_shas[5], off_shas[7])


if __name__ == "__main__":
    unittest.main()
