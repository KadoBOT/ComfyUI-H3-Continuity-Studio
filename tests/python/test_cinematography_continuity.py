import json
import math
import unittest

from h3_continuity import cinematography_continuity as cc
from h3_continuity import timeline as rules


def make_layout(
    *,
    width=1600,
    height=900,
    ax=0.30,
    ay=0.50,
    bx=0.70,
    by=0.50,
    camera=None,
    extra_markers=(),
    a_meta=None,
    b_meta=None,
):
    m_a = {"id": "m1", "x": ax, "y": ay, "label": "STRAY", "icon": "person", "entity": "e1", **(a_meta or {})}
    m_b = {"id": "m2", "x": bx, "y": by, "label": "OUTCAST", "icon": "paw", "entity": "e2", **(b_meta or {})}
    return {
        "version": 1,
        "width": width,
        "height": height,
        "scale": 1,
        "legend": {"show": True, "position": "bottom-left"},
        "camera": camera,
        "markers": [m_a, m_b, *extra_markers],
    }


def make_timeline_json(boxes, *, bridges=None, bible=True):
    doc = {
        "version": 1,
        "requires": ["scene-map-1", *(["join-bridges-1"] if bridges else [])],
        "prompt": "",
        "boxes": boxes,
    }
    if bible:
        doc["bible"] = {
            "entities": [
                {"id": "e1", "kind": "character", "name": "STRAY", "pictures": [], "description": "", "looks": []},
                {"id": "e2", "kind": "character", "name": "OUTCAST", "pictures": [], "description": "", "looks": []},
                {"id": "e3", "kind": "place", "name": "OVERPASS", "pictures": [], "description": "", "looks": []},
            ]
        }
    if bridges:
        doc["bridges"] = bridges
    return json.dumps(doc)


def box_with_map(
    box_id,
    *,
    cut=True,
    new_scene=False,
    ax=0.30,
    ay=0.50,
    bx=0.70,
    by=0.50,
    camera=None,
    end_camera=None,
    cast=None,
    prompt="[Shot 1] Wide standoff under the concrete overpass.",
    reverse_marker_order=False,
):
    markers = [
        {"id": "m1", "label": "STRAY", "icon": "person", "entity": "e1"},
        {"id": "m2", "label": "OUTCAST", "icon": "paw", "entity": "e2"},
    ]
    if reverse_marker_order:
        markers = list(reversed(markers))
    scene_map = {
        "on": True,
        "picture": {"type": "input", "subfolder": "maps", "filename": "yard.png"},
        "width": 1600,
        "height": 900,
        "markers": markers,
        "camera": {"fov": 55, "height": 1.5, "label": "CAMERA", "color": "#ffffff"},
        "opening": {
            "camera": camera,
            "markers": {"m1": [ax, ay], "m2": [bx, by]},
        },
        "end": {
            "camera": end_camera,
            "markers": {},
        },
    }
    entry = {
        "id": box_id,
        "frames": 39,
        "prompt": prompt,
        "cut": cut,
        "new_scene": new_scene,
        "scene_map": scene_map,
    }
    if cast is not None:
        entry["cast"] = cast
    return entry


class AxisGeometryTest(unittest.TestCase):
    def test_signed_cross_product_sides_and_on_axis_threshold(self):
        a = {"x": 0.30, "y": 0.50}
        b = {"x": 0.70, "y": 0.50}
        south = cc.compute_axis_side(a, b, {"x": 0.50, "y": 0.80}, 1600, 900)
        north = cc.compute_axis_side(a, b, {"x": 0.50, "y": 0.20}, 1600, 900)
        on_line = cc.compute_axis_side(a, b, {"x": 0.50, "y": 0.505}, 1600, 900)
        degenerate = cc.compute_axis_side(a, a, {"x": 0.50, "y": 0.80}, 1600, 900)

        self.assertEqual(south["side"], 1)
        self.assertGreater(south["cross"], 0.0)
        self.assertFalse(south["degenerate"])

        self.assertEqual(north["side"], -1)
        self.assertLess(north["cross"], 0.0)

        self.assertEqual(on_line["side"], 0)
        self.assertTrue(degenerate["degenerate"])
        self.assertEqual(degenerate["side"], 0)

    def test_two_shot_azimuth_frustum_and_reciprocal_eyelines(self):
        layout = make_layout(ax=0.40, bx=0.60, camera={"x": 0.50, "y": 0.86, "tx": 0.50, "ty": 0.50, "fov": 55})
        cast = {"<Subject 1>": "e1", "<Subject 2>": "e2"}
        prompt = "<Subject 1> and <Subject 2> face off."
        got = cc.analyze_layout(layout, cast=cast, prompt=prompt)

        self.assertTrue(got["has_pair"])
        self.assertTrue(got["has_camera"])
        self.assertEqual(got["axis"]["side"], 1)
        self.assertEqual(got["framing_kind"], "two_shot")
        self.assertTrue(got["eyelines_reciprocal"])

        sub_a, sub_b = got["subjects"]
        self.assertEqual(sub_a["name"], "<Subject 1>")
        self.assertEqual(sub_b["name"], "<Subject 2>")
        self.assertTrue(sub_a["in_frustum"])
        self.assertTrue(sub_b["in_frustum"])
        self.assertEqual(sub_a["screen_position"], "screen-left")
        self.assertEqual(sub_b["screen_position"], "screen-right")
        self.assertEqual(sub_a["eyeline"], "looking screen-right")
        self.assertEqual(sub_b["eyeline"], "looking screen-left")
        self.assertEqual(
            sub_a["clause"],
            "<Subject 1> positioned screen-left facing screen-right toward <Subject 2>",
        )
        self.assertIn("<Subject 1> positioned screen-left facing screen-right toward <Subject 2>", got["clause"])
        self.assertIn("<Subject 2> stands screen-right facing screen-left toward <Subject 1>", got["clause"])

    def test_crossing_180_line_flips_both_eyelines(self):
        safe_layout = make_layout(camera={"x": 0.80, "y": 0.65, "tx": 0.30, "ty": 0.50, "fov": 55})
        crossed_layout = make_layout(camera={"x": 0.80, "y": 0.35, "tx": 0.30, "ty": 0.50, "fov": 55})

        safe = cc.analyze_layout(safe_layout)
        crossed = cc.analyze_layout(crossed_layout)
        self.assertEqual(safe["axis"]["side"], 1)
        self.assertEqual(crossed["axis"]["side"], -1)
        self.assertEqual(safe["subjects"][0]["eyeline"], "looking screen-right")
        self.assertEqual(crossed["subjects"][0]["eyeline"], "looking screen-left")

    def test_single_closeup_keeps_offscreen_partner_out_of_cfg1_clause(self):
        # Tight 28-degree lens aimed directly at Subject A from the safe side; Subject B is well outside frustum.
        layout = make_layout(camera={"x": 0.42, "y": 0.62, "tx": 0.30, "ty": 0.50, "fov": 28})
        cast = {"<Subject 1>": "e1", "<Subject 2>": "e2"}
        got = cc.analyze_layout(layout, cast=cast, prompt="<Subject 1> speaks.")

        self.assertEqual(got["framing_kind"], "single_a")
        sub_a, sub_b = got["subjects"]
        self.assertTrue(sub_a["in_frustum"])
        self.assertFalse(sub_b["in_frustum"])
        self.assertEqual(sub_a["eyeline"], "looking screen-right")
        self.assertIn("<Subject 1>", got["clause"])
        self.assertNotIn("<Subject 2>", got["clause"])

    def test_primary_subject_selection_prioritizes_characters_and_supports_override(self):
        layout = make_layout(
            a_meta={"id": "prop1", "label": "CRATE", "icon": "flag", "entity": ""},
            b_meta={"id": "char1", "label": "STRAY", "icon": "person", "entity": "e1"},
            extra_markers=[{"id": "char2", "x": 0.8, "y": 0.4, "label": "OUTCAST", "icon": "paw", "entity": "e2"}],
        )
        bible = {
            "entities": [
                {"id": "e1", "kind": "character", "name": "STRAY"},
                {"id": "e2", "kind": "character", "name": "OUTCAST"},
            ]
        }
        a, b = cc.select_primary_subjects(layout, bible=bible)
        self.assertEqual((a["id"], b["id"]), ("char1", "char2"))

        oa, ob = cc.select_primary_subjects(layout, subject_a_id="prop1", subject_b_id="char2", bible=bible)
        self.assertEqual((oa["id"], ob["id"]), ("prop1", "char2"))


class CameraRigPresetsTest(unittest.TestCase):
    def test_reverse_ots_pair_stays_on_safe_side_with_35_deg_angle_and_reciprocal_eyelines(self):
        base = make_layout(camera={"x": 0.50, "y": 0.80, "tx": 0.50, "ty": 0.50, "fov": 55})
        ots_ab = cc.build_camera_preset(base, "ots_a_to_b", safe_side=1)
        ots_ba = cc.build_camera_preset(ots_ab["layout"], "reverse_ots", safe_side=1)

        self.assertTrue(ots_ab["changed"])
        self.assertEqual(ots_ab["preset"], "ots_a_to_b")
        self.assertTrue(ots_ba["changed"])
        self.assertEqual(ots_ba["preset"], "ots_b_to_a")

        shot_ab = cc.analyze_layout(ots_ab["layout"])
        shot_ba = cc.analyze_layout(ots_ba["layout"])
        self.assertEqual(shot_ab["axis"]["side"], 1)
        self.assertEqual(shot_ba["axis"]["side"], 1)
        self.assertEqual(shot_ab["framing_kind"], "ots_a_to_b")
        self.assertEqual(shot_ba["framing_kind"], "ots_b_to_a")

        # Verify classic 30-45 degree OTS camera placement behind shoulder A in pixel space.
        w, h = 1600, 900
        ax, ay = 0.30 * w, 0.50 * h
        cx, cy = ots_ab["camera"]["x"] * w, ots_ab["camera"]["y"] * h
        # Back-axis from B->A is (-1, 0); angle off (-1, 0) into +y safe side should be ~35 degrees.
        angle_deg = math.degrees(math.atan2(cy - ay, -(cx - ax)))
        self.assertGreaterEqual(angle_deg, 30.0 - 1e-3)
        self.assertLessEqual(angle_deg, 45.0 + 1e-3)
        self.assertAlmostEqual(angle_deg, 35.0, places=2)

        # Across Shot A->B (looking at B) and Reverse Shot B->A (looking at A), B looks screen-left and A looks screen-right!
        self.assertEqual(shot_ab["subjects"][1]["eyeline"], "looking screen-left")
        self.assertEqual(shot_ba["subjects"][0]["eyeline"], "looking screen-right")

    def test_reverse_ots_uses_previous_layout_tiebreaker_after_two_shot(self):
        base = make_layout()
        prev_ots = cc.build_camera_preset(base, "ots_a_to_b", safe_side=1)["layout"]
        curr_master = cc.build_camera_preset(base, "two_shot_master", safe_side=1)["layout"]
        rev = cc.build_camera_preset(curr_master, "reverse_ots", safe_side=1, previous_layout=prev_ots)
        self.assertEqual(rev["preset"], "ots_b_to_a")

    def test_two_shot_master_is_perpendicular_on_safe_side_and_frames_both_actors(self):
        # Tilted diagonal axis to test true aspect-aware 2D perpendicularity on 1600x900.
        layout = make_layout(ax=0.32, ay=0.38, bx=0.66, by=0.58, camera=None)
        built = cc.build_camera_preset(layout, "two_shot_master", safe_side=-1)
        self.assertTrue(built["changed"])
        cam = built["camera"]
        w, h = 1600, 900
        abx, aby = (0.66 - 0.32) * w, (0.58 - 0.38) * h
        vx, vy = (cam["tx"] - cam["x"]) * w, (cam["ty"] - cam["y"]) * h
        dot = (abx * vx + aby * vy) / (math.hypot(abx, aby) * math.hypot(vx, vy))
        self.assertAlmostEqual(dot, 0.0, places=4)

        shot = cc.analyze_layout(built["layout"])
        self.assertEqual(shot["axis"]["side"], -1)
        self.assertTrue(shot["subjects"][0]["in_frustum"])
        self.assertTrue(shot["subjects"][1]["in_frustum"])
        self.assertAlmostEqual(abs(shot["subjects"][0]["frustum_offset"]), abs(shot["subjects"][1]["frustum_offset"]), places=3)

    def test_keep_safe_side_reflects_crossed_camera_preserving_distances_and_framing(self):
        crossed = make_layout(camera={"x": 0.65, "y": 0.25, "tx": 0.35, "ty": 0.48, "fov": 50})
        before = cc.analyze_layout(crossed)
        self.assertEqual(before["axis"]["side"], -1)

        fixed = cc.build_camera_preset(crossed, "keep_safe_side", safe_side=1)
        self.assertTrue(fixed["changed"])
        after = cc.analyze_layout(fixed["layout"])
        self.assertEqual(after["axis"]["side"], 1)

        # Exact distance and frustum magnitude preservation across Euclidean reflection.
        self.assertAlmostEqual(before["subjects"][0]["distance"], after["subjects"][0]["distance"], places=2)
        self.assertAlmostEqual(before["subjects"][1]["distance"], after["subjects"][1]["distance"], places=2)
        self.assertAlmostEqual(abs(before["subjects"][0]["frustum_offset"]), abs(after["subjects"][0]["frustum_offset"]), places=3)
        self.assertAlmostEqual(abs(before["subjects"][1]["frustum_offset"]), abs(after["subjects"][1]["frustum_offset"]), places=3)

        # Already on safe side -> no-op.
        noop = cc.build_camera_preset(fixed["layout"], "keep_safe_side", safe_side=1)
        self.assertFalse(noop["changed"])


class TimelineContinuityTest(unittest.TestCase):
    def test_same_scene_cut_flags_180_crossing_even_when_markers_reordered_and_new_scene_resets(self):
        raw = make_timeline_json([
            box_with_map("c1", cut=False, camera={"x": 0.50, "y": 0.80, "tx": 0.50, "ty": 0.50}),
            box_with_map("c2", cut=True, new_scene=False, camera={"x": 0.78, "y": 0.64, "tx": 0.32, "ty": 0.50}),
            box_with_map(
                "c3",
                cut=True,
                new_scene=False,
                camera={"x": 0.78, "y": 0.30, "tx": 0.32, "ty": 0.50},
                reverse_marker_order=True,
            ),
            box_with_map("c4", cut=True, new_scene=True, camera={"x": 0.50, "y": 0.22, "tx": 0.50, "ty": 0.50}),
        ])
        parsed = rules.parse(raw)
        results = cc.analyze_timeline_continuity(parsed)

        self.assertEqual(results[0]["status"], "established")
        self.assertFalse(results[0]["axis_crossed"])

        self.assertEqual(results[1]["status"], "safe")
        self.assertFalse(results[1]["axis_crossed"])
        self.assertEqual(results[1]["safe_side"], 1)

        self.assertEqual(results[2]["status"], "crossed")
        self.assertTrue(results[2]["axis_crossed"])
        self.assertEqual(results[2]["reference_clip_index"], 1)
        self.assertEqual(results[2]["safe_side"], 1)
        self.assertIn("180° axis crossed from Clip 2", results[2]["warning"])

        self.assertEqual(results[3]["join"], "new_scene")
        self.assertEqual(results[3]["status"], "established")
        self.assertFalse(results[3]["axis_crossed"])

    def test_neutral_on_axis_bridge_shot_and_within_shot_move_and_arc_bridge_excuse_crossing(self):
        # 1. Neutral on-axis shot in Clip 2 allows Clip 3 to establish -1 cleanly.
        neutral_bridge_tl = make_timeline_json([
            box_with_map("c1", cut=False, camera={"x": 0.50, "y": 0.80, "tx": 0.50, "ty": 0.50}),
            box_with_map("c2", cut=True, new_scene=False, camera={"x": 0.10, "y": 0.50, "tx": 0.70, "ty": 0.50}),
            box_with_map("c3", cut=True, new_scene=False, camera={"x": 0.50, "y": 0.20, "tx": 0.50, "ty": 0.50}),
        ])
        res = cc.analyze_timeline_continuity(neutral_bridge_tl)
        self.assertEqual(res[1]["status"], "on_axis")
        self.assertFalse(res[1]["axis_crossed"])
        self.assertEqual(res[2]["status"], "established")
        self.assertEqual(res[2]["motivated_by"], "neutral_on_axis_bridge")
        self.assertFalse(res[2]["axis_crossed"])

        # 2. Within-shot camera move (`opening` +1 -> `end` -1) is a motivated move.
        arc_clip_tl = rules.parse(make_timeline_json([
            box_with_map(
                "c1",
                cut=False,
                camera={"x": 0.50, "y": 0.80, "tx": 0.50, "ty": 0.50},
                end_camera={"x": 0.50, "y": 0.20, "tx": 0.50, "ty": 0.50},
            )
        ]))
        end_res = cc.analyze_clip_continuity(arc_clip_tl, 0, phase="end")
        self.assertEqual(end_res["status"], "motivated_crossing")
        self.assertEqual(end_res["motivated_by"], "within_shot_camera_move")
        self.assertFalse(end_res["axis_crossed"])

        # 3. Active non-bypassed 180-degree arc join bridge motivates a cut across the axis; bypassed bridge does not.
        bridged_tl = make_timeline_json(
            [
                box_with_map("c1", cut=False, camera={"x": 0.50, "y": 0.80, "tx": 0.50, "ty": 0.50}),
                box_with_map("c2", cut=True, new_scene=False, camera={"x": 0.50, "y": 0.20, "tx": 0.50, "ty": 0.50}),
            ],
            bridges=[{"before": "c2", "mode": "flf2va", "frames": 37, "seed": 7, "prompt": "Arc.", "camera": {"movement": "180° arc"}}],
        )
        bridged_res = cc.analyze_clip_continuity(bridged_tl, 1)
        self.assertEqual(bridged_res["status"], "motivated_crossing")
        self.assertEqual(bridged_res["motivated_by"], "bridge_camera_move")
        self.assertFalse(bridged_res["axis_crossed"])

    def test_multitrack_timeline_isolates_per_track_180_axis(self):
        c1 = {**box_with_map("v1_a", cut=False, camera={"x": 0.50, "y": 0.80, "tx": 0.50, "ty": 0.50}), "track": "v1", "start": 0}
        broll = {**box_with_map("v2_a", cut=True, camera={"x": 0.50, "y": 0.20, "tx": 0.50, "ty": 0.50}), "track": "v2", "start": 10}
        c2 = {**box_with_map("v1_b", cut=True, camera={"x": 0.50, "y": 0.20, "tx": 0.50, "ty": 0.50}), "track": "v1", "start": 39}
        doc = json.dumps({
            "version": 1,
            "requires": ["scene-map-1", "timeline-tracks-1"],
            "prompt": "",
            "tracks": [
                {"id": "v1", "type": "video", "name": "Video 1"},
                {"id": "v2", "type": "video", "name": "Video 2"},
            ],
            "boxes": [c1, broll, c2],
        })
        res = cc.analyze_timeline_continuity(doc)
        # v2_a is the first clip on cutaway track v2 -> establishes its own axis without crossing v1
        self.assertEqual(res[1]["join"], "first")
        self.assertFalse(res[1]["axis_crossed"])
        # v1_b follows v1_a on track v1 and crosses v1_a's 180-degree axis
        self.assertEqual(res[2]["reference_clip_index"], 0)
        self.assertTrue(res[2]["axis_crossed"])


class InsertClauseTest(unittest.TestCase):
    def test_inserts_into_structured_sections_and_replaces_prior_eyeline_clause_without_duplication(self):
        prompt = (
            "subject_definitions:\n<Subject 1> is a woman in @image17.\n\n"
            "summary:\nA diner conversation.\n\n"
            "detailed_description:\n[Shot 1] Medium over-the-shoulder shot at the booth.\n[Shot 2] Close reaction.\n\n"
            "overall_soundscape:\nRoom tone.\n\nnon_diegetic_music:\nN/A"
        )
        clause_ab = (
            "Over <Subject 1> in the screen-left foreground, "
            "<Subject 2> positioned screen-right facing screen-left toward <Subject 1>."
        )
        clause_ba = (
            "Over <Subject 2> in the screen-right foreground, "
            "<Subject 1> positioned screen-left facing screen-right toward <Subject 2>."
        )
        once = cc.insert_eyeline_clause(prompt, clause_ab)
        self.assertIn(f"[Shot 1] Medium over-the-shoulder shot at the booth. {clause_ab}\n[Shot 2]", once)
        # Idempotent when identical
        self.assertEqual(cc.insert_eyeline_clause(once, clause_ab), once)
        # Replaces prior eyeline clause when switching camera angle
        flipped = cc.insert_eyeline_clause(once, clause_ba)
        self.assertIn(clause_ba, flipped)
        self.assertNotIn(clause_ab, flipped)


if __name__ == "__main__":
    unittest.main()
