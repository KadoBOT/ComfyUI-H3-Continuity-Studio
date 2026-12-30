"""Pure-Python + Node parity tests for h3_continuity/clip_edits.py and web/h3c_timeline_model.mjs.

Verifies that Python clip-annotation rebasing (`clip_edits.rebase_clip_annotations` and
`studio_batches._commit_clip_edits_for_render`) and JavaScript (`rebaseAfterLengthChange` and
`commitClipEditsForRender` in `web/h3c_timeline_model.mjs`) produce identical JSON outputs across
trim-only, 2x speed, 0.5x speed, reverse, combined trim+retime, and freeze scenarios for all six
frame-indexed annotation types, and that every rebased patch passes `patches.parse_patches`
(including `visual_boxes.validate_visual_boxes`).

Runs without ComfyUI, torch, numpy, av, or aiohttp.
"""

from __future__ import annotations

import copy
import importlib.util
import json
import math
import shutil
import subprocess
import sys
import types
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _load_module_direct(mod_name: str, rel_path: str):
    spec = importlib.util.spec_from_file_location(mod_name, ROOT / rel_path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = mod
    spec.loader.exec_module(mod)
    return mod


def _make_stub_rules():
    """Minimal pure-Python stand-in for h3_continuity.timeline used by patches.py and studio_batches.py."""
    rules = types.ModuleType("h3_continuity.timeline")
    valid_exts = (".png", ".jpg", ".jpeg", ".webp", ".bmp")

    def _check_name(image):
        fn = image.get("filename")
        if not isinstance(fn, str) or not fn or "/" in fn or "\\" in fn or ".." in fn:
            raise ValueError("invalid filename")
        if not fn.lower().endswith(valid_exts):
            raise ValueError("invalid extension")

    def preview_file(image):
        _check_name(image)
        if image.get("type") != "output" or image.get("subfolder") != "h3_previews":
            raise ValueError("invalid preview descriptor")

    def picture_file(image):
        _check_name(image)
        if image.get("type") not in ("input", "output", "temp"):
            raise ValueError("invalid picture type")
        sub = image.get("subfolder", "")
        if not isinstance(sub, str):
            raise ValueError("invalid subfolder")

    rules.GRID = 17
    rules.GRID_BASE = 5
    rules.MAX_FRAMES = 362
    rules.LONG_MAX_FRAMES = 991
    rules.MIN_CLIP_SPEED = 0.25
    rules.MAX_CLIP_SPEED = 4.0
    rules.DEFAULT_CLIP_SPEED = 1.0
    rules.preview_file = preview_file
    rules.picture_file = picture_file

    def retimed_frames(trimmed_frames, speed):
        if trimmed_frames <= 0:
            return 0
        rate = float(speed)
        if rate == 1.0:
            return int(trimmed_frames)
        return max(1, math.floor(trimmed_frames / rate + 0.5))

    def frame_limits(fresh, context, max_frames=362):
        low = 22 if fresh else 17
        return low, max(low, max_frames)

    rules.retimed_frames = retimed_frames
    rules.frame_limits = frame_limits
    return rules


def _make_rich_box(
    *,
    frames: int = 90,
    trim_in: int | None = None,
    trim_out: int | None = None,
    speed: float | None = None,
    reverse: bool | None = None,
    freeze: dict | None = None,
    cut: bool = True,
) -> dict:
    base_file = {"filename": "mask_base.png", "subfolder": "h3_previews", "type": "output"}
    override_file = {"filename": "mask_override.png", "subfolder": "h3_previews", "type": "output"}
    img_a = {"filename": "guide_a.png", "subfolder": "h3_previews", "type": "output"}
    img_b = {"filename": "guide_b.png", "subfolder": "h3_previews", "type": "output"}
    img_c = {"filename": "guide_c.png", "subfolder": "h3_previews", "type": "output"}
    img_d = {"filename": "guide_d.png", "subfolder": "h3_previews", "type": "output"}

    box: dict = {
        "id": "b1",
        "frames": frames,
        "cut": cut,
        "prompt": "A cinematic tracking shot",
        "seed": 42,
        "seed_mode": "fixed",
        "patches": [
            {
                "id": "p_full",
                "kind": "keyframe_chunk",
                "in_frame": 10,
                "out_frame": 70,
                "prompt": "Fix jacket and lantern",
                "seed": 7,
                "lock_to_boxes": True,
                "guide_frame": 14,
                "keyframe_image": img_a,
                "keyframe_guides": [
                    {"frame": 14, "image": img_a, "retouch_prompt": "Early guide"},
                    {"frame": 30, "image": img_b, "retouch_prompt": "Mid guide A"},
                    {"frame": 31, "image": img_c, "retouch_prompt": "Mid guide B (collides at 2x)"},
                    {"frame": 62, "image": img_d, "retouch_prompt": "Late guide"},
                ],
                "spatial_mask": {
                    "file": base_file,
                    "feather_px": 8,
                    "dilation_px": 4,
                    "invert": False,
                    "keyframes": [
                        {"frame": 10, "tx": 0, "ty": 0, "sx": 1, "sy": 1, "rot_deg": 0, "file": override_file},
                        {"frame": 30, "tx": 12, "ty": -4, "sx": 1.2, "sy": 0.9, "rot_deg": 10},
                        {"frame": 31, "tx": 14, "ty": -5, "sx": 1.25, "sy": 0.88, "rot_deg": 12},
                        {"frame": 65, "tx": 30, "ty": -10, "sx": 1.5, "sy": 0.8, "rot_deg": 24},
                    ],
                },
                "visual_boxes": [
                    {
                        "id": 1,
                        "intent": "change",
                        "note": "Red lantern",
                        "keyframes": [
                            {"frame": 10, "bbox": [0.1, 0.2, 0.2, 0.3], "visible": True},
                            {"frame": 30, "bbox": [0.2, 0.25, 0.2, 0.3], "visible": True},
                            {"frame": 31, "bbox": [0.22, 0.26, 0.2, 0.3], "visible": True},
                            {"frame": 65, "bbox": [0.4, 0.35, 0.2, 0.3], "visible": True},
                        ],
                    },
                    {
                        "id": 2,
                        "intent": "keep",
                        "note": "Face region",
                        "keyframes": [
                            {"frame": 12, "bbox": [0.5, 0.1, 0.15, 0.2], "visible": True},
                            {"frame": 40, "bbox": None, "visible": False},
                            {"frame": 50, "bbox": [0.55, 0.12, 0.15, 0.2], "visible": True},
                        ],
                    },
                ],
            },
            {
                "id": "p_tail_only",
                "kind": "ai_chunk",
                "in_frame": 72,
                "out_frame": 88,
                "prompt": "Tail edit",
                "seed": 8,
                "lock_to_boxes": True,
                "visual_boxes": [
                    {
                        "id": 1,
                        "intent": "change",
                        "note": "Tail object",
                        "keyframes": [
                            {"frame": 75, "bbox": [0.2, 0.2, 0.2, 0.2], "visible": True},
                        ],
                    }
                ],
            },
            {
                "id": "p_take_dropped",
                "kind": "take",
                "in_frame": 0,
                "out_frame": 90,
            },
        ],
        "previews": [
            {"frame": 5, "image": {"filename": "prev_5.png", "subfolder": "h3_previews", "type": "output"}},
            {"frame": 20, "image": {"filename": "prev_20.png", "subfolder": "h3_previews", "type": "output"}},
            {"frame": 45, "image": {"filename": "prev_45.png", "subfolder": "h3_previews", "type": "output"}},
            {"frame": 80, "image": {"filename": "prev_80.png", "subfolder": "h3_previews", "type": "output"}},
            {"label": "non-numeric-preview"},
        ],
        "plate_changes": [
            {"frame": 4, "slot": "image1", "revision": "rev_a"},
            {"frame": 16, "slot": "image1", "revision": "rev_b"},
            {"frame": 30, "slot": "image2", "revision": "rev_c"},
            {"frame": 31, "slot": "image2", "revision": "rev_d"},
            {"frame": 60, "slot": "image1", "revision": "rev_e"},
            {"frame": 82, "slot": "image2", "revision": "rev_f"},
        ],
        "switch": {
            "fade": 6,
            "cuts": [
                {"at": 8, "to": "l2"},
                {"at": 24, "to": "b1"},
                {"at": 32, "to": "l2"},
                {"at": 50, "to": "b1"},
                {"at": 78, "to": "l2"},
            ],
        },
    }
    if trim_in is not None:
        box["trim_in"] = trim_in
    if trim_out is not None:
        box["trim_out"] = trim_out
    if speed is not None:
        box["speed"] = speed
    if reverse is not None:
        box["reverse"] = reverse
    if freeze is not None:
        box["freeze"] = freeze
    return box


class ClipEditsParityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        saved_modules = {}
        managed = (
            "h3_continuity",
            "h3_continuity.timing",
            "h3_continuity.timeline",
            "h3_continuity.visual_boxes",
            "h3_continuity.patches",
            "h3_continuity.clip_edits",
        )
        for name in managed:
            if name in sys.modules:
                saved_modules[name] = sys.modules[name]

        def _restore_modules():
            for name in reversed(managed):
                if name in saved_modules:
                    sys.modules[name] = saved_modules[name]
                else:
                    sys.modules.pop(name, None)

        cls.addClassCleanup(_restore_modules)

        pkg = types.ModuleType("h3_continuity")
        pkg.__path__ = [str(ROOT / "h3_continuity")]
        sys.modules["h3_continuity"] = pkg
        cls.timing = _load_module_direct("h3_continuity.timing", "h3_continuity/timing.py")
        cls.rules = _make_stub_rules()
        sys.modules["h3_continuity.timeline"] = cls.rules
        pkg.timing = cls.timing
        pkg.timeline = cls.rules
        cls.visual_boxes = _load_module_direct("h3_continuity.visual_boxes", "h3_continuity/visual_boxes.py")
        pkg.visual_boxes = cls.visual_boxes
        cls.patches = _load_module_direct("h3_continuity.patches", "h3_continuity/patches.py")
        pkg.patches = cls.patches
        cls.clip_edits = _load_module_direct("h3_continuity.clip_edits", "h3_continuity/clip_edits.py")
        pkg.clip_edits = cls.clip_edits

    def _run_js_rebase_scenarios(self, scenarios: list[dict]) -> list[dict]:
        node = shutil.which("node")
        if not node:
            self.skipTest("node is required for JS/Python parity test")
        js_script = (
            "import { readFileSync } from 'node:fs';\n"
            "import { rebaseAfterLengthChange } from './web/h3c_timeline_model.mjs';\n"
            "const scenarios = JSON.parse(readFileSync(0, 'utf8'));\n"
            "const out = scenarios.map((sc) => {\n"
            "  const box = structuredClone(sc.box);\n"
            "  rebaseAfterLengthChange(box, sc.trim_in, sc.new_frames, sc.fresh, {\n"
            "    trimOut: sc.trim_out,\n"
            "    speed: sc.speed,\n"
            "    reverse: sc.reverse,\n"
            "    isFreeze: sc.is_freeze,\n"
            "  });\n"
            "  return box;\n"
            "});\n"
            "console.log(JSON.stringify(out));\n"
        )
        proc = subprocess.run(
            [node, "--input-type=module", "-e", js_script],
            input=json.dumps(scenarios),
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=True,
        )
        return json.loads(proc.stdout)

    def _run_js_commit_scenarios(self, timelines: list[dict]) -> list[dict]:
        node = shutil.which("node")
        if not node:
            self.skipTest("node is required for JS/Python parity test")
        js_script = (
            "import { readFileSync } from 'node:fs';\n"
            "import { commitClipEditsForRender } from './web/h3c_timeline_model.mjs';\n"
            "const timelines = JSON.parse(readFileSync(0, 'utf8'));\n"
            "const out = timelines.map((tl) => {\n"
            "  const state = structuredClone(tl);\n"
            "  commitClipEditsForRender(state, 0, 39);\n"
            "  return state.boxes[0];\n"
            "});\n"
            "console.log(JSON.stringify(out));\n"
        )
        proc = subprocess.run(
            [node, "--input-type=module", "-e", js_script],
            input=json.dumps(timelines),
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=True,
        )
        return json.loads(proc.stdout)

    def _load_studio_batches_commit(self):
        """Extract `_rebase_after_length_change` and `_commit_clip_edits_for_render` from studio_batches.py."""
        src = (ROOT / "h3_continuity" / "studio_batches.py").read_text(encoding="utf-8")
        # Load helper functions from _is_int through _commit_clip_edits_for_render
        start = src.index("def _is_int(")
        end = src.index("\n\ndef _kept_bridges(", start + 1)
        snippet = src[start:end]
        ns = {
            "Any": object,
            "copy": copy,
            "math": math,
            "patches": self.patches,
            "rules": self.rules,
            "tracks": types.SimpleNamespace(reconcile_overlap_switches=lambda *a, **k: None),
        }
        exec(snippet, ns)
        return ns["_commit_clip_edits_for_render"]

    def test_clip_edits_module_has_zero_heavy_dependencies(self):
        source = (ROOT / "h3_continuity" / "clip_edits.py").read_text(encoding="utf-8")
        for forbidden in ("import torch", "import av", "import numpy", "import folder_paths", "from . import timeline"):
            self.assertNotIn(forbidden, source)

    def test_rebase_clip_annotations_matches_js_across_all_scenarios(self):
        scenarios = [
            {
                "name": "trim_only",
                "box": _make_rich_box(frames=90),
                "trim_in": 15,
                "trim_out": 60,
                "new_frames": 45,
                "fresh": True,
                "speed": 1.0,
                "reverse": False,
                "is_freeze": False,
            },
            {
                "name": "speed_2x",
                "box": _make_rich_box(frames=90),
                "trim_in": 0,
                "trim_out": 90,
                "new_frames": 45,
                "fresh": True,
                "speed": 2.0,
                "reverse": False,
                "is_freeze": False,
            },
            {
                "name": "speed_0_5x",
                "box": _make_rich_box(frames=90),
                "trim_in": 0,
                "trim_out": 90,
                "new_frames": 180,
                "fresh": True,
                "speed": 0.5,
                "reverse": False,
                "is_freeze": False,
            },
            {
                "name": "reverse_only",
                "box": _make_rich_box(frames=90),
                "trim_in": 0,
                "trim_out": 90,
                "new_frames": 90,
                "fresh": True,
                "speed": 1.0,
                "reverse": True,
                "is_freeze": False,
            },
            {
                "name": "trim_plus_2x_plus_reverse",
                "box": _make_rich_box(frames=90),
                "trim_in": 12,
                "trim_out": 72,
                "new_frames": 30,
                "fresh": True,
                "speed": 2.0,
                "reverse": True,
                "is_freeze": False,
            },
            {
                "name": "trim_plus_0_5x_plus_reverse",
                "box": _make_rich_box(frames=90),
                "trim_in": 20,
                "trim_out": 60,
                "new_frames": 80,
                "fresh": True,
                "speed": 0.5,
                "reverse": True,
                "is_freeze": False,
            },
            {
                "name": "freeze_ignores_speed_and_reverse",
                "box": _make_rich_box(frames=90),
                "trim_in": 10,
                "trim_out": 50,
                "new_frames": 40,
                "fresh": True,
                "speed": 2.0,
                "reverse": True,
                "is_freeze": True,
            },
            {
                "name": "continuing_clip_trim_and_2x",
                "box": _make_rich_box(frames=90, cut=False),
                "trim_in": 10,
                "trim_out": 70,
                "new_frames": 30,
                "fresh": False,
                "speed": 2.0,
                "reverse": False,
                "is_freeze": False,
            },
            {
                "name": "truncated_new_frames_smaller_than_visible",
                "box": _make_rich_box(frames=90),
                "trim_in": 10,
                "trim_out": 70,
                "new_frames": 22,
                "fresh": True,
                "speed": 2.0,
                "reverse": True,
                "is_freeze": False,
            },
        ]

        js_results = self._run_js_rebase_scenarios(scenarios)

        for sc, js_box in zip(scenarios, js_results):
            with self.subTest(scenario=sc["name"]):
                py_box = copy.deepcopy(sc["box"])
                self.clip_edits.rebase_clip_annotations(
                    py_box,
                    trim_in=sc["trim_in"],
                    trim_out=sc["trim_out"],
                    new_frames=sc["new_frames"],
                    fresh=sc["fresh"],
                    speed=sc["speed"],
                    reverse=sc["reverse"],
                    is_freeze=sc["is_freeze"],
                )
                self.assertEqual(py_box, js_box)

                # Every surviving patch must pass strict parse_patches + validate_visual_boxes
                py_box["frames"] = sc["new_frames"]
                parsed = self.patches.parse_patches(py_box, rendered_frames=sc["new_frames"])
                self.assertTrue(len(parsed) >= 1)
                for p in parsed:
                    self.assertGreaterEqual(p["in_frame"], 0)
                    self.assertLessEqual(p["out_frame"], sc["new_frames"])
                    self.assertLess(p["in_frame"], p["out_frame"])
                    if p.get("visual_boxes"):
                        for vb in p["visual_boxes"]:
                            frames_list = [kf["frame"] for kf in vb["keyframes"]]
                            self.assertEqual(frames_list, sorted(set(frames_list)))
                            for f in frames_list:
                                self.assertGreaterEqual(f, p["in_frame"])
                                self.assertLess(f, p["out_frame"])

    def test_commit_clip_edits_for_render_matches_js_exact_json(self):
        commit_py = self._load_studio_batches_commit()
        timelines = [
            {"version": 1, "prompt": "global", "boxes": [_make_rich_box(frames=90, trim_in=15, trim_out=60)]},
            {"version": 1, "prompt": "global", "boxes": [_make_rich_box(frames=90, speed=2.0)]},
            {"version": 1, "prompt": "global", "boxes": [_make_rich_box(frames=90, speed=0.5)]},
            {"version": 1, "prompt": "global", "boxes": [_make_rich_box(frames=90, reverse=True)]},
            {"version": 1, "prompt": "global", "boxes": [_make_rich_box(frames=90, trim_in=12, trim_out=72, speed=2.0, reverse=True)]},
            {"version": 1, "prompt": "global", "boxes": [_make_rich_box(frames=90, trim_in=10, trim_out=50, freeze={"source_frame": 12, "frames": 90})]},
        ]
        js_boxes = self._run_js_commit_scenarios(timelines)

        for idx, (tl, js_box) in enumerate(zip(timelines, js_boxes)):
            with self.subTest(case=idx):
                py_state = copy.deepcopy(tl)
                committed = commit_py(py_state, 0, 39)
                self.assertTrue(committed)
                py_box = py_state["boxes"][0]
                self.assertEqual(py_box, js_box)

                # Must pass patches.parse_patches with zero ValueError
                self.patches.parse_patches(py_box, rendered_frames=py_box["frames"])

    def test_trimmed_visual_boxes_clear_lock_to_boxes_when_no_change_box_survives(self):
        box = {
            "id": "b_lock",
            "frames": 90,
            "patches": [
                {
                    "id": "p1",
                    "kind": "ai_chunk",
                    "in_frame": 10,
                    "out_frame": 70,
                    "prompt": "edit",
                    "seed": 1,
                    "lock_to_boxes": True,
                    "visual_boxes": [
                        {
                            "id": 1,
                            "intent": "change",
                            "note": "Hidden in kept range",
                            "keyframes": [
                                {"frame": 10, "bbox": [0.1, 0.1, 0.2, 0.2], "visible": True},
                                {"frame": 25, "bbox": None, "visible": False},
                            ],
                        },
                        {
                            "id": 2,
                            "intent": "keep",
                            "note": "Always visible keep box",
                            "keyframes": [
                                {"frame": 10, "bbox": [0.5, 0.5, 0.2, 0.2], "visible": True},
                            ],
                        },
                    ],
                }
            ],
        }
        sc = {
            "name": "lock_cleared",
            "box": box,
            "trim_in": 30,
            "trim_out": 70,
            "new_frames": 40,
            "fresh": True,
            "speed": 1.0,
            "reverse": False,
            "is_freeze": False,
        }
        js_box = self._run_js_rebase_scenarios([sc])[0]
        py_box = copy.deepcopy(box)
        self.clip_edits.rebase_clip_annotations(
            py_box,
            trim_in=30,
            trim_out=70,
            new_frames=40,
            fresh=True,
        )
        self.assertEqual(py_box, js_box)
        patch = py_box["patches"][0]
        self.assertFalse(patch["lock_to_boxes"])
        self.assertEqual(len(patch["visual_boxes"]), 1)
        self.assertEqual(patch["visual_boxes"][0]["intent"], "keep")
        py_box["frames"] = 40
        self.patches.parse_patches(py_box, rendered_frames=40)

    def test_reverse_visual_boxes_frame_by_frame_semantic_parity(self):
        """Reversing visual_boxes must preserve frame-by-frame visibility & bbox across every frame."""
        src_box = _make_rich_box(frames=90)
        # Also add a box with trailing hidden interval + has_after keyframe outside [10, 70).
        src_box["patches"][0]["visual_boxes"].append(
            {
                "id": 3,
                "intent": "keep",
                "note": "Trailing hidden with has_after",
                "keyframes": [
                    {"frame": 12, "bbox": [0.2, 0.2, 0.1, 0.1], "visible": True},
                    {"frame": 35, "bbox": [0.3, 0.2, 0.1, 0.1], "visible": True},
                    {"frame": 45, "bbox": None, "visible": False},
                    {"frame": 80, "bbox": [0.4, 0.2, 0.1, 0.1], "visible": True},
                ],
            }
        )
        sc = {
            "name": "reverse_vb_semantics",
            "box": src_box,
            "trim_in": 0,
            "trim_out": 90,
            "new_frames": 90,
            "fresh": True,
            "speed": 1.0,
            "reverse": True,
            "is_freeze": False,
        }
        js_box = self._run_js_rebase_scenarios([sc])[0]
        py_box = copy.deepcopy(src_box)
        self.clip_edits.rebase_clip_annotations(
            py_box,
            trim_in=0,
            trim_out=90,
            new_frames=90,
            fresh=True,
            speed=1.0,
            reverse=True,
        )
        self.assertEqual(py_box, js_box)

        # Non-overlapping patches are sorted ascending under reverse=True: p_tail_only [2,18), p_full [20,80).
        self.assertEqual([p["id"] for p in py_box["patches"]], ["p_tail_only", "p_full"])
        orig_patch = src_box["patches"][0]
        rev_patch = next(p for p in py_box["patches"] if p["id"] == "p_full")
        self.assertEqual((rev_patch["in_frame"], rev_patch["out_frame"]), (20, 80))

        for orig_vb, rev_vb in zip(orig_patch["visual_boxes"], rev_patch["visual_boxes"]):
            for out_f in range(rev_patch["in_frame"], rev_patch["out_frame"]):
                src_f = 89 - out_f
                ev_orig = self.visual_boxes.evaluate_box_at_frame(orig_vb, src_f)
                ev_rev = self.visual_boxes.evaluate_box_at_frame(rev_vb, out_f)
                self.assertEqual(
                    ev_rev["visible"],
                    ev_orig["visible"],
                    f"box #{orig_vb['id']} visibility mismatch at out_f={out_f} (src_f={src_f})",
                )
                if ev_orig["visible"]:
                    for j in range(4):
                        self.assertAlmostEqual(
                            ev_rev["bbox"][j],
                            ev_orig["bbox"][j],
                            places=6,
                            msg=f"box #{orig_vb['id']} bbox[{j}] mismatch at out_f={out_f} (src_f={src_f})",
                        )

    def test_reverse_spatial_mask_file_frame_by_frame_semantic_parity(self):
        """Reversing spatial_mask.keyframes preserves hold-forward override files & reverts to base_file."""
        base_file = {"filename": "mask_base.png", "subfolder": "h3_previews", "type": "output"}
        file_a = {"filename": "mask_a.png", "subfolder": "h3_previews", "type": "output"}
        file_b = {"filename": "mask_b.png", "subfolder": "h3_previews", "type": "output"}

        src_box = _make_rich_box(frames=90)
        # Add an alternating-file spatial mask patch to test base -> file_a -> file_b reversal.
        src_box["patches"].append(
            {
                "id": "p_alt_mask",
                "kind": "ai_chunk",
                "in_frame": 10,
                "out_frame": 70,
                "prompt": "Alternating mask files",
                "seed": 9,
                "spatial_mask": {
                    "file": base_file,
                    "feather_px": 4,
                    "dilation_px": 0,
                    "invert": False,
                    "keyframes": [
                        {"frame": 10, "tx": 0, "ty": 0, "sx": 1, "sy": 1, "rot_deg": 0},
                        {"frame": 30, "tx": 20, "ty": 0, "sx": 1, "sy": 1, "rot_deg": 0, "file": file_a},
                        {"frame": 50, "tx": 40, "ty": 0, "sx": 1, "sy": 1, "rot_deg": 0, "file": file_b},
                    ],
                },
            }
        )
        sc = {
            "name": "reverse_mask_semantics",
            "box": src_box,
            "trim_in": 0,
            "trim_out": 90,
            "new_frames": 90,
            "fresh": True,
            "speed": 1.0,
            "reverse": True,
            "is_freeze": False,
        }
        js_box = self._run_js_rebase_scenarios([sc])[0]
        py_box = copy.deepcopy(src_box)
        self.clip_edits.rebase_clip_annotations(
            py_box,
            trim_in=0,
            trim_out=90,
            new_frames=90,
            fresh=True,
            speed=1.0,
            reverse=True,
        )
        self.assertEqual(py_box, js_box)
        # Overlapping patches (p_full & p_alt_mask both [20, 80)) must preserve original z-order.
        self.assertEqual([p["id"] for p in py_box["patches"]], ["p_full", "p_tail_only", "p_alt_mask"])

        for patch_id in ("p_full", "p_alt_mask"):
            orig_patch = next(p for p in src_box["patches"] if p["id"] == patch_id)
            rev_patch = next(p for p in py_box["patches"] if p["id"] == patch_id)
            for out_f in range(rev_patch["in_frame"], rev_patch["out_frame"]):
                src_f = 89 - out_f
                res_orig = self.patches.resolve_spatial_mask_at_frame(orig_patch["spatial_mask"], src_f)
                res_rev = self.patches.resolve_spatial_mask_at_frame(rev_patch["spatial_mask"], out_f)
                self.assertEqual(
                    res_rev["file"],
                    res_orig["file"],
                    f"{patch_id} mask file mismatch at out_f={out_f} (src_f={src_f})",
                )
                self.assertAlmostEqual(
                    res_rev["tx"],
                    res_orig["tx"],
                    places=6,
                    msg=f"{patch_id} mask tx mismatch at out_f={out_f} (src_f={src_f})",
                )

    def test_switch_cuts_and_plate_changes_reverse_and_speed_semantics(self):
        """Verify switch.cuts schema validity (fade room/spacing, no redundant target) and plate_changes reversal."""
        rev_box = {
            "id": "b1",
            "frames": 90,
            "cut": True,
            "plate_changes": [
                {"frame": 4, "slot": "image1", "revision": "rev_a"},
                {"frame": 16, "slot": "image1", "revision": "rev_b"},
                {"frame": 60, "slot": "image1", "revision": "rev_e"},
                {"frame": 30, "slot": "image2", "revision": "rev_c"},
                {"frame": 31, "slot": "image2", "revision": "rev_d"},
                {"frame": 82, "slot": "image2", "revision": "rev_f"},
            ],
            "switch": {
                "fade": 6,
                "cuts": [
                    {"at": 20, "to": "l2"},
                    {"at": 60, "to": "b1"},
                ],
            },
        }
        speed_box = {
            "id": "b1",
            "frames": 90,
            "cut": True,
            "switch": {
                "fade": 6,
                "cuts": [
                    {"at": 20, "to": "l2"},
                    {"at": 28, "to": "b1"},
                    {"at": 60, "to": "l2"},
                ],
            },
        }
        scenarios = [
            {
                "name": "reverse_switch_and_plates",
                "box": rev_box,
                "trim_in": 0,
                "trim_out": 90,
                "new_frames": 90,
                "fresh": True,
                "speed": 1.0,
                "reverse": True,
                "is_freeze": False,
            },
            {
                "name": "trim_reverse_plates",
                "box": rev_box,
                "trim_in": 12,
                "trim_out": 72,
                "new_frames": 60,
                "fresh": True,
                "speed": 1.0,
                "reverse": True,
                "is_freeze": False,
            },
            {
                "name": "speed_2x_switch_fade_pruning",
                "box": speed_box,
                "trim_in": 0,
                "trim_out": 90,
                "new_frames": 45,
                "fresh": True,
                "speed": 2.0,
                "reverse": False,
                "is_freeze": False,
            },
        ]
        js_results = self._run_js_rebase_scenarios(scenarios)
        py_results = []
        for sc, js_out in zip(scenarios, js_results):
            py_out = copy.deepcopy(sc["box"])
            self.clip_edits.rebase_clip_annotations(
                py_out,
                trim_in=sc["trim_in"],
                trim_out=sc["trim_out"],
                new_frames=sc["new_frames"],
                fresh=sc["fresh"],
                speed=sc["speed"],
                reverse=sc["reverse"],
                is_freeze=sc["is_freeze"],
            )
            self.assertEqual(py_out, js_out, f"Python/JS mismatch in {sc['name']}")
            py_results.append(py_out)

        # 1. Reversed b1 -> l2 (20) -> b1 (60) must emit [{"at": 30, "to": "l2"}, {"at": 70, "to": "b1"}].
        self.assertEqual(
            py_results[0]["switch"]["cuts"],
            [{"at": 30, "to": "l2"}, {"at": 70, "to": "b1"}],
        )

        # 2. Trimmed [12, 72) reversed plate_changes:
        #    image1 active on [12,16)=rev_a, [16,60)=rev_b, [60,72)=rev_e
        #    reversed [0,12)=rev_e, [12,56)=rev_b, [56,60)=rev_a
        img1_changes = [c for c in py_results[1]["plate_changes"] if c["slot"] == "image1"]
        self.assertEqual(
            [(c["frame"], c["revision"]) for c in img1_changes],
            [(0, "rev_e"), (12, "rev_b"), (56, "rev_a")],
        )
        #    image2 active on [30,31)=rev_c, [31,72)=rev_d
        #    reversed [0,41)=rev_d, [41,..)=rev_c
        img2_changes = [c for c in py_results[1]["plate_changes"] if c["slot"] == "image2"]
        self.assertEqual(
            [(c["frame"], c["revision"]) for c in img2_changes],
            [(0, "rev_d"), (41, "rev_c")],
        )

        # 3. 2x speedup on cuts at 20, 28, 60 with fade=6 -> mapped 10, 14 (pruned < fade), 30 (skipped: to==l2 already on screen!).
        self.assertEqual(
            py_results[2]["switch"]["cuts"],
            [{"at": 10, "to": "l2"}],
        )


if __name__ == "__main__":
    unittest.main()
