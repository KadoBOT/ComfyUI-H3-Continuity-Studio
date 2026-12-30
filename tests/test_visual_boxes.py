"""Unit tests for h3_continuity.visual_boxes and patches.py visual_boxes integration."""

from __future__ import annotations

import ast
import copy
import io
import os
import tempfile
import tracemalloc
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image

from h3_continuity import patches, stacks, visual_boxes

WORKTREE_ROOT = Path(__file__).resolve().parents[1]


def _box(
    box_id: int = 1,
    intent: str = "change",
    note: str = "",
    keyframes: list[dict] | None = None,
) -> dict:
    if keyframes is None:
        keyframes = [{"frame": 10, "bbox": [0.1, 0.2, 0.3, 0.4], "visible": True}]
    return {
        "id": box_id,
        "intent": intent,
        "note": note,
        "keyframes": keyframes,
    }


def _white_centroid(img: Image.Image, threshold: int = 128) -> tuple[float, float, int]:
    """Return `(mean_x, mean_y, count)` for pixels with luma >= `threshold`."""
    luma = img.convert("L")
    w, h = luma.size
    data = luma.tobytes()
    sx = 0.0
    sy = 0.0
    count = 0
    for y in range(h):
        row_off = y * w
        for x in range(w):
            if data[row_off + x] >= threshold:
                sx += x
                sy += y
                count += 1
    if count == 0:
        return (0.0, 0.0, 0)
    return (sx / count, sy / count, count)


class VisualBoxesTests(unittest.TestCase):
    def test_validate_visual_boxes_bounds_and_rejections(self):
        # Accepts 1..8 valid boxes with trimmed notes up to 200 chars and ascending integer keyframes.
        valid_8 = [
            _box(
                i,
                intent="change" if i % 2 else "keep",
                note=f"  note {i} " if i < 8 else ("x" * 200),
                keyframes=[
                    {"frame": 10, "bbox": [0.0, 0.0, 0.01, 0.01], "visible": True},
                    {"frame": 20, "bbox": [0.5, 0.5, 0.5, 0.5], "visible": True},
                    {"frame": 30, "bbox": None, "visible": False},
                ],
            )
            for i in range(1, 9)
        ]
        normalized = visual_boxes.validate_visual_boxes(valid_8, min_frame=0, max_frame=100)
        self.assertEqual(len(normalized), 8)
        self.assertEqual(normalized[0]["note"], "note 1")
        self.assertEqual(normalized[7]["note"], "x" * 200)
        self.assertEqual(normalized[0]["intent"], "change")
        self.assertEqual(normalized[1]["intent"], "keep")
        self.assertEqual(visual_boxes.MAX_VISUAL_BOXES, 8)
        self.assertEqual(visual_boxes.MAX_VISUAL_BOX_KEYFRAMES, 512)
        self.assertEqual(visual_boxes.MAX_BOX_NOTE_CHARS, 200)
        self.assertEqual(visual_boxes.MIN_BOX_SIZE, 0.01)
        self.assertEqual(visual_boxes.VISUAL_BOX_INTENTS, ("change", "keep"))
        self.assertEqual(visual_boxes.MAX_COMPILED_MASK_KEYFRAMES, 24)
        self.assertEqual(visual_boxes.MAX_MASK_DIMENSION, 8192)
        self.assertEqual(visual_boxes.MAX_MASK_PIXELS, 33_554_432)
        self.assertEqual(visual_boxes.MAX_MASK_FRAME_SPAN, 144_000)

        # Accepts MAX_VISUAL_BOX_KEYFRAMES keyframes and rejects MAX_VISUAL_BOX_KEYFRAMES + 1
        max_kfs = [
            {"frame": f, "bbox": [0.1, 0.1, 0.2, 0.2], "visible": True}
            for f in range(visual_boxes.MAX_VISUAL_BOX_KEYFRAMES)
        ]
        norm_max_kfs = visual_boxes.validate_visual_boxes(
            [_box(1, keyframes=max_kfs)],
            min_frame=0,
            max_frame=visual_boxes.MAX_VISUAL_BOX_KEYFRAMES + 10,
        )
        self.assertEqual(len(norm_max_kfs[0]["keyframes"]), visual_boxes.MAX_VISUAL_BOX_KEYFRAMES)
        too_many_kfs = max_kfs + [
            {"frame": visual_boxes.MAX_VISUAL_BOX_KEYFRAMES, "bbox": [0.1, 0.1, 0.2, 0.2], "visible": True}
        ]
        with self.assertRaises(ValueError):
            visual_boxes.validate_visual_boxes(
                [_box(1, keyframes=too_many_kfs)],
                min_frame=0,
                max_frame=visual_boxes.MAX_VISUAL_BOX_KEYFRAMES + 10,
            )

        # Rejects > 8 boxes
        with self.assertRaises(ValueError):
            visual_boxes.validate_visual_boxes(valid_8 + [_box(1)], min_frame=0, max_frame=100)

        # Rejects duplicate id
        with self.assertRaises(ValueError):
            visual_boxes.validate_visual_boxes([_box(2), _box(2)], min_frame=0, max_frame=100)

        # Rejects id outside 1..8 (including bool)
        for bad_id in (0, 9, -1, True, "1", 1.5):
            with self.subTest(bad_id=bad_id):
                with self.assertRaises(ValueError):
                    visual_boxes.validate_visual_boxes([_box(bad_id)], min_frame=0, max_frame=100)

        # Rejects invalid intent
        for bad_intent in ("remove", "edit", "", 123):
            with self.subTest(bad_intent=bad_intent):
                with self.assertRaises(ValueError):
                    visual_boxes.validate_visual_boxes([_box(1, intent=bad_intent)], min_frame=0, max_frame=100)

        # Rejects note > 200 chars
        with self.assertRaises(ValueError):
            visual_boxes.validate_visual_boxes([_box(1, note="a" * 201)], min_frame=0, max_frame=100)

        # Rejects duplicate frames and unsorted frames
        with self.assertRaises(ValueError):
            visual_boxes.validate_visual_boxes(
                [_box(1, keyframes=[
                    {"frame": 10, "bbox": [0.1, 0.1, 0.2, 0.2], "visible": True},
                    {"frame": 10, "bbox": [0.2, 0.2, 0.2, 0.2], "visible": True},
                ])],
                min_frame=0,
                max_frame=100,
            )
        with self.assertRaises(ValueError):
            visual_boxes.validate_visual_boxes(
                [_box(1, keyframes=[
                    {"frame": 30, "bbox": [0.1, 0.1, 0.2, 0.2], "visible": True},
                    {"frame": 10, "bbox": [0.2, 0.2, 0.2, 0.2], "visible": True},
                ])],
                min_frame=0,
                max_frame=100,
            )

        # Rejects frames outside [min_frame, max_frame)
        with self.assertRaises(ValueError):
            visual_boxes.validate_visual_boxes(
                [_box(1, keyframes=[{"frame": 9, "bbox": [0.1, 0.1, 0.2, 0.2], "visible": True}])],
                min_frame=10,
                max_frame=50,
            )
        with self.assertRaises(ValueError):
            visual_boxes.validate_visual_boxes(
                [_box(1, keyframes=[{"frame": 50, "bbox": [0.1, 0.1, 0.2, 0.2], "visible": True}])],
                min_frame=10,
                max_frame=50,
            )

        # Rejects w < 0.01, h < 0.01, x + w > 1.0001, y + h > 1.0001, negative coords
        for bad_bbox in (
            [0.1, 0.1, 0.009, 0.2],
            [0.1, 0.1, 0.2, 0.009],
            [0.9, 0.1, 0.1002, 0.2],
            [0.1, 0.9, 0.2, 0.1002],
            [-0.01, 0.1, 0.2, 0.2],
            [0.1, -0.01, 0.2, 0.2],
        ):
            with self.subTest(bad_bbox=bad_bbox):
                with self.assertRaises(ValueError):
                    visual_boxes.validate_visual_boxes(
                        [_box(1, keyframes=[{"frame": 10, "bbox": bad_bbox, "visible": True}])],
                        min_frame=0,
                        max_frame=100,
                    )

        # Rejects a box whose keyframes are all visible: False
        with self.assertRaises(ValueError):
            visual_boxes.validate_visual_boxes(
                [_box(1, keyframes=[
                    {"frame": 10, "bbox": [0.1, 0.1, 0.2, 0.2], "visible": False},
                    {"frame": 20, "bbox": None, "visible": False},
                ])],
                min_frame=0,
                max_frame=100,
            )

    def test_evaluate_box_at_frame_interpolation_clamp_and_occlusion(self):
        moving = _box(
            1,
            keyframes=[
                {"frame": 136, "bbox": [0.22, 0.20, 0.15, 0.56], "visible": True},
                {"frame": 191, "bbox": [0.11, 0.20, 0.17, 0.60], "visible": True},
            ],
        )

        # Clamps before first.frame and after last.frame
        before = visual_boxes.evaluate_box_at_frame(moving, 100)
        self.assertTrue(before["visible"])
        self.assertFalse(before["is_keyframe"])
        self.assertEqual(before["bbox"], [0.22, 0.20, 0.15, 0.56])

        after = visual_boxes.evaluate_box_at_frame(moving, 220)
        self.assertTrue(after["visible"])
        self.assertFalse(after["is_keyframe"])
        self.assertEqual(after["bbox"], [0.11, 0.20, 0.17, 0.60])

        # Exact keyframe flags
        at_start = visual_boxes.evaluate_box_at_frame(moving, 136)
        self.assertTrue(at_start["is_keyframe"])
        self.assertEqual(at_start["bbox"], [0.22, 0.20, 0.15, 0.56])

        at_end = visual_boxes.evaluate_box_at_frame(moving, 191)
        self.assertTrue(at_end["is_keyframe"])
        self.assertEqual(at_end["bbox"], [0.11, 0.20, 0.17, 0.60])

        # Linear midpoint at f163.5
        mid = visual_boxes.evaluate_box_at_frame(moving, 163.5)
        self.assertTrue(mid["visible"])
        self.assertFalse(mid["is_keyframe"])
        for got, exp in zip(mid["bbox"], [0.165, 0.20, 0.16, 0.58]):
            self.assertAlmostEqual(got, exp, places=6)

        # Occlusion semantics: hold k0 across [k0, k1), hide across [k1, k2), resume at k2
        occluded = _box(
            2,
            keyframes=[
                {"frame": 10, "bbox": [0.10, 0.20, 0.20, 0.30], "visible": True},
                {"frame": 30, "bbox": [0.10, 0.20, 0.20, 0.30], "visible": False},
                {"frame": 50, "bbox": [0.40, 0.25, 0.20, 0.30], "visible": True},
            ],
        )
        hold = visual_boxes.evaluate_box_at_frame(occluded, 29)
        self.assertTrue(hold["visible"])
        self.assertFalse(hold["is_keyframe"])
        self.assertEqual(hold["bbox"], [0.10, 0.20, 0.20, 0.30])

        at_hide = visual_boxes.evaluate_box_at_frame(occluded, 30)
        self.assertFalse(at_hide["visible"])
        self.assertTrue(at_hide["is_keyframe"])
        self.assertIsNone(at_hide["bbox"])

        during_hide = visual_boxes.evaluate_box_at_frame(occluded, 40)
        self.assertFalse(during_hide["visible"])
        self.assertFalse(during_hide["is_keyframe"])
        self.assertIsNone(during_hide["bbox"])

        resumed = visual_boxes.evaluate_box_at_frame(occluded, 50)
        self.assertTrue(resumed["visible"])
        self.assertTrue(resumed["is_keyframe"])
        self.assertEqual(resumed["bbox"], [0.40, 0.25, 0.20, 0.30])

    def test_rebase_drops_fully_hidden_boxes_and_clamps_single_keyframe(self):
        # Single-keyframe visible box at f10 rebased into [20, 60) clamps to frame=20
        single = [_box(1, keyframes=[{"frame": 10, "bbox": [0.2, 0.2, 0.3, 0.3], "visible": True}])]
        rebased = visual_boxes.rebase_visual_boxes_for_range(single, 20, 60)
        self.assertIsNotNone(rebased)
        self.assertEqual(len(rebased), 1)
        self.assertEqual(len(rebased[0]["keyframes"]), 1)
        self.assertEqual(rebased[0]["keyframes"][0]["frame"], 20)
        self.assertTrue(rebased[0]["keyframes"][0]["visible"])

        # With shift=20, frame=20 shifts to frame=0
        rebased_shifted = visual_boxes.rebase_visual_boxes_for_range(single, 20, 60, shift=20)
        self.assertEqual(rebased_shifted[0]["keyframes"][0]["frame"], 0)

        # Multi-keyframe box where only a visible: False keyframe survives inside [20, 60) is dropped
        hidden_only = [
            _box(
                1,
                keyframes=[
                    {"frame": 5, "bbox": [0.1, 0.1, 0.2, 0.2], "visible": True},
                    {"frame": 15, "bbox": None, "visible": False},
                    {"frame": 35, "bbox": None, "visible": False},
                    {"frame": 70, "bbox": [0.4, 0.4, 0.2, 0.2], "visible": True},
                ],
            )
        ]
        self.assertIsNone(visual_boxes.rebase_visual_boxes_for_range(hidden_only, 20, 60))

        # Patch-level rebasing helper updates patch_copy in place and drops when empty
        patch_copy = {"id": "p1", "visual_boxes": copy.deepcopy(hidden_only)}
        patches.rebase_visual_boxes(patch_copy, 20, 60)
        self.assertIsNone(patch_copy["visual_boxes"])

        patch_copy2 = {"id": "p2", "visual_boxes": copy.deepcopy(single)}
        patches.rebase_visual_boxes(patch_copy2, 20, 60, shift=20)
        self.assertEqual(patch_copy2["visual_boxes"][0]["keyframes"][0]["frame"], 0)

        # Clearing lock_to_boxes when zero "change" boxes survive (visual_boxes -> None) preserves spatial_mask
        mask_stub = {"file": {"filename": "mask_a.png", "subfolder": "h3_previews", "type": "output"}, "feather_px": 16, "invert": False}
        patch_none_survive = {
            "id": "p_none",
            "visual_boxes": copy.deepcopy(hidden_only),
            "lock_to_boxes": True,
            "spatial_mask": copy.deepcopy(mask_stub),
        }
        patches.rebase_visual_boxes(patch_none_survive, 20, 60)
        self.assertIsNone(patch_none_survive["visual_boxes"])
        self.assertFalse(patch_none_survive["lock_to_boxes"])
        self.assertEqual(patch_none_survive["spatial_mask"], mask_stub)

        # Clearing lock_to_boxes when only "keep" boxes survive preserves visual_boxes (keep) and spatial_mask
        keep_survives = [
            copy.deepcopy(hidden_only[0]),
            _box(2, intent="keep", keyframes=[{"frame": 30, "bbox": [0.5, 0.5, 0.2, 0.2], "visible": True}]),
        ]
        patch_keep_only = {
            "id": "p_keep",
            "visual_boxes": keep_survives,
            "lock_to_boxes": True,
            "spatial_mask": copy.deepcopy(mask_stub),
        }
        patches.rebase_visual_boxes(patch_keep_only, 20, 60)
        self.assertEqual([b["id"] for b in patch_keep_only["visual_boxes"]], [2])
        self.assertEqual(patch_keep_only["visual_boxes"][0]["intent"], "keep")
        self.assertFalse(patch_keep_only["lock_to_boxes"])
        self.assertEqual(patch_keep_only["spatial_mask"], mask_stub)

        # When a "change" box survives, lock_to_boxes stays True
        patch_change_survives = {
            "id": "p_change",
            "visual_boxes": copy.deepcopy(single),
            "lock_to_boxes": True,
            "spatial_mask": copy.deepcopy(mask_stub),
        }
        patches.rebase_visual_boxes(patch_change_survives, 20, 60)
        self.assertTrue(patch_change_survives["lock_to_boxes"])

    def test_boundary_sliver_bbox_clamps_strictly_within_unit_bounds(self):
        # Within 1e-4 tolerance: x=0.99005, w=0.01 -> x+w=1.00005; must clamp x so x+w <= 1.0 strictly
        sliver = [
            _box(
                1,
                intent="change",
                note="edge sliver",
                keyframes=[{"frame": 10, "bbox": [0.99005, 0.99005, 0.01, 0.01], "visible": True}],
            )
        ]
        validated = visual_boxes.validate_visual_boxes(sliver, min_frame=0, max_frame=50)
        bx, by, bw, bh = validated[0]["keyframes"][0]["bbox"]
        self.assertGreaterEqual(bx, 0.0)
        self.assertGreaterEqual(by, 0.0)
        self.assertGreaterEqual(bw, visual_boxes.MIN_BOX_SIZE)
        self.assertGreaterEqual(bh, visual_boxes.MIN_BOX_SIZE)
        self.assertLessEqual(bx + bw, 1.0)
        self.assertLessEqual(by + bh, 1.0)

        # _union_bbox also guarantees strict [0, 1] closure even on raw sliver coordinates
        ubx, uby, ubw, ubh = visual_boxes._union_bbox(sliver)
        self.assertLessEqual(ubx + ubw, 1.0)
        self.assertLessEqual(uby + ubh, 1.0)

        # Compiling to spatial_mask passes patches.parse_patches' strict 1e-6 bbox validator
        compiled = visual_boxes.compile_visual_boxes_to_spatial_mask(
            sliver,
            width=160,
            height=90,
            in_frame=0,
            out_frame=50,
            save_png_fn=lambda _b: {"filename": "sliver.png", "subfolder": "h3_previews", "type": "output"},
        )
        cbx, cby, cbw, cbh = compiled["bbox"]
        self.assertLessEqual(cbx + cbw, 1.0)
        self.assertLessEqual(cby + cbh, 1.0)
        parsed = patches.parse_patches({
            "frames": 50,
            "patches": [{
                "id": "p_sliver",
                "kind": "ai_chunk",
                "in_frame": 0,
                "out_frame": 50,
                "spatial_mask": compiled,
            }],
        })
        self.assertIsNotNone(parsed[0]["spatial_mask"])

    def test_render_boxes_clamps_edge_badges_and_preserves_source(self):
        boxes = [
            _box(
                1,
                intent="change",
                note="top-left edge",
                keyframes=[{"frame": 5, "bbox": [0.0, 0.0, 0.02, 0.02], "visible": True}],
            ),
            _box(
                2,
                intent="keep",
                note="top-right edge",
                keyframes=[{"frame": 5, "bbox": [0.98, 0.0, 0.02, 0.02], "visible": True}],
            ),
            _box(
                3,
                intent="change",
                note="occluded at f5",
                keyframes=[
                    {"frame": 0, "bbox": [0.4, 0.4, 0.2, 0.2], "visible": True},
                    {"frame": 5, "bbox": None, "visible": False},
                ],
            ),
        ]

        for size in ((640, 360), (3840, 2160)):
            with self.subTest(size=size):
                src = Image.new("RGB", size, (16, 20, 28))
                before_bytes = src.tobytes()

                rendered = visual_boxes.render_boxes_on_pil_image(src, boxes, frame=5)

                # Source image is never mutated
                self.assertEqual(src.tobytes(), before_bytes)
                self.assertEqual(rendered.size, size)
                self.assertEqual(rendered.mode, "RGB")

                # Exact #FF3B30 red and #22C55E green pixels drawn inside bounds
                color_counts = rendered.getcolors(maxcolors=65536)
                self.assertIsNotNone(color_counts)
                colors = {rgb for _, rgb in color_counts}
                self.assertIn((255, 59, 48), colors)
                self.assertIn((34, 197, 94), colors)

                # Box #3 is occluded at f5, so center of image stays untouched background
                cx, cy = size[0] // 2, size[1] // 2
                self.assertEqual(rendered.getpixel((cx, cy)), (16, 20, 28))

        # Prompt block formatting includes box metadata and hidden marker
        block = visual_boxes.format_visual_boxes_prompt_block(boxes, fps=24)
        self.assertIn("#1", block)
        self.assertIn("CHANGE", block)
        self.assertIn("#2", block)
        self.assertIn("KEEP", block)
        self.assertIn("top-left edge", block)
        self.assertIn("hidden", block.lower())

    def test_strip_leaked_box_references_variants(self):
        leaked_samples = [
            "remove the man inside Box #1",
            "keep box 2",
            "keep the streetlamp steady outside the bounding box",
            "remove the figure at [x=0.13, y=0.21, w=0.14, h=0.57] on the left",
        ]
        for sample in leaked_samples:
            with self.subTest(sample=sample):
                self.assertTrue(visual_boxes.has_leaked_box_reference(sample))
                cleaned = visual_boxes.strip_leaked_box_references(sample)
                self.assertFalse(visual_boxes.has_leaked_box_reference(cleaned))

        clean_prose = "she carries a cardboard box across the street"
        self.assertFalse(visual_boxes.has_leaked_box_reference(clean_prose))
        self.assertEqual(visual_boxes.strip_leaked_box_references(clean_prose), clean_prose)

    def test_compile_single_change_box_affine_matches_stacks_luma(self):
        width, height = 640, 360
        boxes = [
            _box(
                1,
                intent="change",
                note="remove duplicate",
                keyframes=[
                    {"frame": 136, "bbox": [0.22, 0.20, 0.15, 0.56], "visible": True},
                    {"frame": 191, "bbox": [0.11, 0.20, 0.17, 0.60], "visible": True},
                ],
            ),
            _box(
                2,
                intent="keep",
                note="keep distant silhouette",
                keyframes=[
                    {"frame": 136, "bbox": [0.70, 0.30, 0.08, 0.25], "visible": True},
                ],
            ),
        ]

        saved_payloads: list[bytes] = []
        saved_paths: dict[str, str] = {}

        with tempfile.TemporaryDirectory(prefix="h3c_vb_affine_") as tmpdir:
            def save_png(png_bytes: bytes) -> dict:
                idx = len(saved_payloads)
                saved_payloads.append(png_bytes)
                fname = f"mask_{idx}.png"
                fpath = os.path.join(tmpdir, fname)
                with open(fpath, "wb") as fh:
                    fh.write(png_bytes)
                saved_paths[fname] = fpath
                return {"filename": fname, "subfolder": "h3_previews", "type": "output"}

            compiled = visual_boxes.compile_visual_boxes_to_spatial_mask(
                boxes,
                width=width,
                height=height,
                in_frame=100,
                out_frame=200,
                feather_px=0.0,
                invert=False,
                save_png_fn=save_png,
            )

            # Single "change" box calls save_png_fn ONCE (ignoring "keep" box)
            self.assertEqual(len(saved_payloads), 1)
            self.assertIn("keyframes", compiled)
            self.assertEqual(len(compiled["keyframes"]), 2)
            for kf in compiled["keyframes"]:
                self.assertEqual(kf["rot_deg"], 0.0)
                self.assertNotIn("file", kf)

            # Validate compiled mask matches patches schema
            parsed = patches.parse_patches({
                "frames": 200,
                "patches": [{
                    "id": "p_affine",
                    "kind": "ai_chunk",
                    "in_frame": 100,
                    "out_frame": 200,
                    "spatial_mask": compiled,
                }],
            })
            self.assertIsNotNone(parsed[0]["spatial_mask"])

            # Verify pixel white centers via stacks._affine_mask_coefficients and stacks.evaluate_spatial_mask_luma
            base_img = Image.open(io.BytesIO(saved_payloads[0])).convert("L")
            for frame, target_bbox in (
                (136, [0.22, 0.20, 0.15, 0.56]),
                (191, [0.11, 0.20, 0.17, 0.60]),
            ):
                resolved = patches.resolve_spatial_mask_at_frame(compiled, frame)
                coeffs = stacks._affine_mask_coefficients(
                    width,
                    height,
                    resolved["tx"],
                    resolved["ty"],
                    resolved["sx"],
                    resolved["sy"],
                    resolved["rot_deg"],
                )
                warped = base_img.transform(
                    (width, height),
                    Image.Transform.AFFINE,
                    coeffs,
                    resample=Image.Resampling.BILINEAR,
                    fillcolor=0,
                )
                cx, cy, count = _white_centroid(warped)
                self.assertGreater(count, 0)
                exp_cx = (target_bbox[0] + target_bbox[2] / 2.0) * width
                exp_cy = (target_bbox[1] + target_bbox[3] / 2.0) * height
                self.assertLessEqual(abs(cx - exp_cx), 2.0)
                self.assertLessEqual(abs(cy - exp_cy), 2.0)

                with mock.patch(
                    "h3_continuity.shot_preview.resolve_patch_mask_path",
                    side_effect=lambda desc: saved_paths[desc["filename"]],
                ):
                    luma = stacks.evaluate_spatial_mask_luma(compiled, width, height, frame=frame, apply_feather=False)
                lcx, lcy, lcount = _white_centroid(luma)
                self.assertGreater(lcount, 0)
                self.assertLessEqual(abs(lcx - exp_cx), 2.0)
                self.assertLessEqual(abs(lcy - exp_cy), 2.0)

    def test_compile_multi_change_and_occluded_boxes_uses_file_overrides(self):
        width, height = 320, 180

        # Case 1: Two independently moving "change" boxes over a 120-frame span -> capped <= 24 PNGs
        two_moving = [
            _box(
                1,
                intent="change",
                keyframes=[
                    {"frame": 0, "bbox": [0.05, 0.10, 0.15, 0.30], "visible": True},
                    {"frame": 119, "bbox": [0.35, 0.10, 0.15, 0.30], "visible": True},
                ],
            ),
            _box(
                2,
                intent="change",
                keyframes=[
                    {"frame": 0, "bbox": [0.60, 0.50, 0.15, 0.30], "visible": True},
                    {"frame": 119, "bbox": [0.80, 0.50, 0.15, 0.30], "visible": True},
                ],
            ),
        ]
        uploads: list[bytes] = []

        def save_png(png_bytes: bytes) -> dict:
            idx = len(uploads)
            uploads.append(png_bytes)
            return {"filename": f"u_{idx}.png", "subfolder": "h3_previews", "type": "output"}

        compiled_multi = visual_boxes.compile_visual_boxes_to_spatial_mask(
            two_moving,
            width=width,
            height=height,
            in_frame=0,
            out_frame=120,
            feather_px=8,
            invert=False,
            save_png_fn=save_png,
        )
        self.assertIn("keyframes", compiled_multi)
        self.assertLessEqual(len(compiled_multi["keyframes"]), visual_boxes.MAX_COMPILED_MASK_KEYFRAMES)
        self.assertLessEqual(len(uploads), visual_boxes.MAX_COMPILED_MASK_KEYFRAMES)
        kf_frames = [kf["frame"] for kf in compiled_multi["keyframes"]]
        self.assertIn(0, kf_frames)
        self.assertIn(119, kf_frames)
        self.assertGreater(len(kf_frames), 2)
        for kf in compiled_multi["keyframes"]:
            self.assertIn("file", kf)
            self.assertEqual((kf["tx"], kf["ty"], kf["sx"], kf["sy"], kf["rot_deg"]), (0.0, 0.0, 1.0, 1.0, 0.0))

        # Case 2: Occluded "change" box emits an all-black mask on the occluded keyframe & deduplicates identical PNGs
        occluded_uploads: dict[str, bytes] = {}
        upload_count = 0

        def save_occ(png_bytes: bytes) -> dict:
            nonlocal upload_count
            fname = f"occ_{upload_count}.png"
            upload_count += 1
            occluded_uploads[fname] = png_bytes
            return {"filename": fname, "subfolder": "h3_previews", "type": "output"}

        occluded_box = [
            _box(
                1,
                intent="change",
                keyframes=[
                    {"frame": 10, "bbox": [0.20, 0.20, 0.20, 0.20], "visible": True},
                    {"frame": 20, "bbox": None, "visible": False},
                    {"frame": 30, "bbox": None, "visible": False},
                    {"frame": 40, "bbox": [0.20, 0.20, 0.20, 0.20], "visible": True},
                ],
            )
        ]
        compiled_occ = visual_boxes.compile_visual_boxes_to_spatial_mask(
            occluded_box,
            width=width,
            height=height,
            in_frame=0,
            out_frame=50,
            feather_px=0,
            invert=False,
            save_png_fn=save_occ,
        )
        # Frames 10 and 40 produce identical white-rect PNG; frames 20 and 30 produce identical all-black PNG -> 2 uploads total
        self.assertEqual(upload_count, 2)
        resolved_occ = patches.resolve_spatial_mask_at_frame(compiled_occ, 20)
        occ_img = Image.open(io.BytesIO(occluded_uploads[resolved_occ["file"]["filename"]])).convert("L")
        self.assertEqual(occ_img.getextrema(), (0, 0))

        resolved_vis = patches.resolve_spatial_mask_at_frame(compiled_occ, 10)
        vis_img = Image.open(io.BytesIO(occluded_uploads[resolved_vis["file"]["filename"]])).convert("L")
        self.assertEqual(vis_img.getextrema(), (0, 255))

        # Case 3: Raises ValueError when only "keep" boxes exist
        keep_only = [_box(1, intent="keep", keyframes=[{"frame": 10, "bbox": [0.1, 0.1, 0.2, 0.2], "visible": True}])]
        with self.assertRaises(ValueError):
            visual_boxes.compile_visual_boxes_to_spatial_mask(
                keep_only,
                width=width,
                height=height,
                in_frame=0,
                out_frame=50,
                save_png_fn=save_occ,
            )

    def test_compile_rejects_oversized_dimensions_pixels_span_and_keyframes_before_rasterizing(self):
        save_called = False

        def probe_save(_png_bytes: bytes) -> dict:
            nonlocal save_called
            save_called = True
            return {"filename": "probe.png", "subfolder": "h3_previews", "type": "output"}

        simple_box = [_box(1, intent="change", keyframes=[{"frame": 0, "bbox": [0.1, 0.1, 0.2, 0.2], "visible": True}])]

        # Oversized width, height, total pixels (including 8192x8192 = 67 MP and 14000x14000), and frame span
        bad_params = [
            (visual_boxes.MAX_MASK_DIMENSION + 1, 64, 0, 24),
            (64, visual_boxes.MAX_MASK_DIMENSION + 1, 0, 24),
            (visual_boxes.MAX_MASK_DIMENSION, visual_boxes.MAX_MASK_DIMENSION, 0, 24),
            (14000, 14000, 0, 24),
            (64, 64, 0, visual_boxes.MAX_MASK_FRAME_SPAN + 1),
        ]
        for w, h, in_f, out_f in bad_params:
            with self.subTest(width=w, height=h, in_frame=in_f, out_frame=out_f):
                save_called = False
                with self.assertRaises(ValueError):
                    visual_boxes.compile_visual_boxes_to_spatial_mask(
                        simple_box,
                        width=w,
                        height=h,
                        in_frame=in_f,
                        out_frame=out_f,
                        save_png_fn=probe_save,
                    )
                self.assertFalse(save_called)

        # Defense in depth: _rasterize_boxes_png directly rejects oversized dimensions/pixels
        for w, h in (
            (visual_boxes.MAX_MASK_DIMENSION + 1, 16),
            (16, visual_boxes.MAX_MASK_DIMENSION + 1),
            (visual_boxes.MAX_MASK_DIMENSION, visual_boxes.MAX_MASK_DIMENSION),
            (14000, 14000),
        ):
            with self.subTest(raster_width=w, raster_height=h):
                with self.assertRaises(ValueError):
                    visual_boxes._rasterize_boxes_png([[0.1, 0.1, 0.2, 0.2]], w, h)

        # Excessive keyframes per box raises ValueError before save_png_fn runs
        too_many_kfs = [
            {"frame": f, "bbox": [0.1, 0.1, 0.2, 0.2], "visible": True}
            for f in range(visual_boxes.MAX_VISUAL_BOX_KEYFRAMES + 1)
        ]
        save_called = False
        with self.assertRaises(ValueError):
            visual_boxes.compile_visual_boxes_to_spatial_mask(
                [_box(1, intent="change", keyframes=too_many_kfs)],
                width=64,
                height=64,
                in_frame=0,
                out_frame=visual_boxes.MAX_VISUAL_BOX_KEYFRAMES + 10,
                save_png_fn=probe_save,
            )
        self.assertFalse(save_called)

    def test_evenly_subsample_ranges_matches_list_implementation_and_uses_low_heap(self):
        # Verify exact equivalence with _evenly_subsample across edge cases
        range_sets = [
            [],
            [range(4, 20, 4)],
            [range(4, 100, 4), range(104, 250, 4), range(304, 500, 4)],
            [range(4, 12, 4), range(24, 32, 4)],
        ]
        for ranges in range_sets:
            flat = [frame for r in ranges for frame in r]
            for budget in (0, 1, 2, 3, 5, 10, 22, 24, 50):
                with self.subTest(ranges=ranges, budget=budget):
                    self.assertEqual(
                        visual_boxes._evenly_subsample_ranges(ranges, budget),
                        visual_boxes._evenly_subsample(flat, budget),
                    )

        # Large valid moving span samples identically with negligible peak Python heap
        span = 100_000
        moving_boxes = [
            _box(
                1,
                intent="change",
                keyframes=[
                    {"frame": 0, "bbox": [0.1, 0.1, 0.2, 0.2], "visible": True},
                    {"frame": span - 1, "bbox": [0.5, 0.5, 0.2, 0.2], "visible": True},
                ],
            ),
            _box(
                2,
                intent="change",
                keyframes=[{"frame": 0, "bbox": [0.6, 0.1, 0.2, 0.2], "visible": True}],
            ),
        ]
        tracemalloc.start()
        try:
            compiled = visual_boxes.compile_visual_boxes_to_spatial_mask(
                moving_boxes,
                width=16,
                height=16,
                in_frame=0,
                out_frame=span,
                save_png_fn=lambda _b: {"filename": "m.png", "subfolder": "h3_previews", "type": "output"},
            )
            _, peak_bytes = tracemalloc.get_traced_memory()
        finally:
            tracemalloc.stop()

        self.assertLess(peak_bytes, 10 * 1024 * 1024)
        self.assertEqual(len(compiled["keyframes"]), visual_boxes.MAX_COMPILED_MASK_KEYFRAMES)
        expected_intermediates = visual_boxes._evenly_subsample(
            list(range(4, span - 1, 4)),
            visual_boxes.MAX_COMPILED_MASK_KEYFRAMES - 2,
        )
        expected_frames = sorted({0, span - 1, *expected_intermediates})
        self.assertEqual([kf["frame"] for kf in compiled["keyframes"]], expected_frames)

    def test_patches_preserves_visual_boxes_and_strips_on_audio(self):
        vb = [_box(1, intent="change", note="fix left", keyframes=[{"frame": 30, "bbox": [0.1, 0.2, 0.3, 0.4], "visible": True}])]
        parsed = patches.parse_patches({
            "frames": 124,
            "patches": [
                {
                    "id": "p_ai",
                    "kind": "ai_chunk",
                    "in_frame": 20,
                    "out_frame": 60,
                    "visual_boxes": vb,
                    "lock_to_boxes": True,
                },
                {
                    "id": "p_kf",
                    "kind": "keyframe_chunk",
                    "in_frame": 60,
                    "out_frame": 90,
                    "visual_boxes": [_box(2, intent="keep", keyframes=[{"frame": 70, "bbox": [0.2, 0.2, 0.2, 0.2], "visible": True}])],
                    "lock_to_boxes": False,
                },
                {
                    "id": "p_aud",
                    "kind": "audio_patch",
                    "in_frame": 20,
                    "out_frame": 60,
                    "audio_mode": "mute",
                    "visual_boxes": vb,
                    "lock_to_boxes": True,
                },
            ],
        })
        self.assertEqual(len(parsed), 3)
        self.assertEqual(parsed[0]["visual_boxes"][0]["id"], 1)
        self.assertTrue(parsed[0]["lock_to_boxes"])
        self.assertEqual(parsed[1]["visual_boxes"][0]["id"], 2)
        self.assertFalse(parsed[1]["lock_to_boxes"])
        # Stripped on audio_patch
        self.assertIsNone(parsed[2]["visual_boxes"])
        self.assertFalse(parsed[2]["lock_to_boxes"])

        # Rejects out-of-range keyframe frames on ai_chunk
        with self.assertRaises(ValueError):
            patches.parse_patches({
                "frames": 124,
                "patches": [{
                    "id": "p_oob",
                    "kind": "ai_chunk",
                    "in_frame": 20,
                    "out_frame": 60,
                    "visual_boxes": [_box(1, keyframes=[{"frame": 60, "bbox": [0.1, 0.1, 0.2, 0.2], "visible": True}])],
                }],
            })

        # Rejects non-bool lock_to_boxes
        with self.assertRaises(ValueError):
            patches.parse_patches({
                "frames": 124,
                "patches": [{
                    "id": "p_bad_lock",
                    "kind": "ai_chunk",
                    "in_frame": 20,
                    "out_frame": 60,
                    "lock_to_boxes": "yes",
                }],
            })

        # stacks._spatial_mask_stamp and patch_digest_record are unchanged when only visual_boxes changes with spatial_mask=None
        p_a = copy.deepcopy(parsed[0])
        p_b = copy.deepcopy(parsed[0])
        p_b["visual_boxes"] = None
        p_b["lock_to_boxes"] = False
        self.assertEqual(stacks._spatial_mask_stamp(p_a["spatial_mask"]), stacks._spatial_mask_stamp(p_b["spatial_mask"]))
        entry = {"created": "2026-12-29T00:00:00"}
        self.assertEqual(stacks.patch_digest_record(p_a, entry), stacks.patch_digest_record(p_b, entry))

    def test_visual_boxes_module_has_no_comfy_or_torch_imports(self):
        source = (WORKTREE_ROOT / "h3_continuity" / "visual_boxes.py").read_text(encoding="utf-8")
        tree = ast.parse(source)
        forbidden = {"torch", "folder_paths", "av", "comfy", "comfy_api", "comfy_extras", "comfy_execution"}
        imported: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    imported.add(alias.name.split(".")[0])
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module.split(".")[0])
        self.assertTrue(imported.isdisjoint(forbidden), f"Forbidden imports found: {imported & forbidden}")


if __name__ == "__main__":
    unittest.main()
