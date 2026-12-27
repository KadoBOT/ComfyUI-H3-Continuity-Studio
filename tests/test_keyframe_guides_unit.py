"""Pure-Python unit tests for multi-anchor keyframe_guides validation, rebasing,
and renderer injection (runnable without ComfyUI/torch/numpy)."""

import copy
import importlib.util
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]


def _load_module_direct(mod_name: str, rel_path: str):
    spec = importlib.util.spec_from_file_location(mod_name, ROOT / rel_path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = mod
    spec.loader.exec_module(mod)
    return mod


def _make_stub_rules():
    """Minimal pure-Python stand-in for h3_continuity.timeline's preview_file / picture_file."""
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

    rules.preview_file = preview_file
    rules.picture_file = picture_file
    return rules


class MultiAnchorKeyframeGuidesUnitTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Load h3_continuity.patches with lightweight package stubs so it runs without numpy/torch.
        cls._saved_modules = {}
        for name in ("h3_continuity", "h3_continuity.timing", "h3_continuity.timeline", "h3_continuity.patches"):
            if name in sys.modules:
                cls._saved_modules[name] = sys.modules[name]
        pkg = types.ModuleType("h3_continuity")
        pkg.__path__ = [str(ROOT / "h3_continuity")]
        sys.modules["h3_continuity"] = pkg
        cls.timing = _load_module_direct("h3_continuity.timing", "h3_continuity/timing.py")
        cls.rules = _make_stub_rules()
        sys.modules["h3_continuity.timeline"] = cls.rules
        pkg.timeline = cls.rules
        pkg.timing = cls.timing
        cls.patches = _load_module_direct("h3_continuity.patches", "h3_continuity/patches.py")
        pkg.patches = cls.patches

    @classmethod
    def tearDownClass(cls):
        for name in ("h3_continuity.patches", "h3_continuity.timeline", "h3_continuity.timing", "h3_continuity"):
            if name in cls._saved_modules:
                sys.modules[name] = cls._saved_modules[name]
            else:
                sys.modules.pop(name, None)

    def test_parse_patches_multi_anchor_ordering_and_legacy_migration(self):
        img1 = {"filename": "a.png", "subfolder": "h3_previews", "type": "output"}
        img2 = {"filename": "b.png", "subfolder": "pictures", "type": "input"}
        parsed = self.patches.parse_patches({
            "frames": 124,
            "patches": [
                {
                    "id": "p_multi",
                    "kind": "keyframe_chunk",
                    "in_frame": 20,
                    "out_frame": 90,
                    "keyframe_guides": [
                        {"frame": 70, "image": img2, "retouch_prompt": "Fix pose B"},
                        {"frame": 30, "image": img1, "retouch_prompt": "Fix pose A"},
                    ],
                },
                {
                    "id": "p_legacy",
                    "kind": "keyframe_chunk",
                    "in_frame": 90,
                    "out_frame": 120,
                    "guide_frame": 100,
                    "keyframe_image": img1,
                },
            ],
        })
        p0, p1 = parsed
        self.assertEqual([g["frame"] for g in p0["keyframe_guides"]], [30, 70])
        self.assertEqual(p0["keyframe_guides"][0]["retouch_prompt"], "Fix pose A")
        self.assertEqual(p0["keyframe_guides"][1]["retouch_prompt"], "Fix pose B")
        self.assertEqual(p0["guide_frame"], 30)
        self.assertEqual(p0["keyframe_image"], img1)

        self.assertEqual(p1["keyframe_guides"], [{"frame": 100, "image": img1, "retouch_prompt": ""}])
        self.assertEqual(p1["guide_frame"], 100)
        self.assertEqual(p1["keyframe_image"], img1)

    def test_parse_patches_rejects_duplicates_oob_and_unsafe_images(self):
        for bad in (
            {
                "id": "dup",
                "kind": "keyframe_chunk",
                "in_frame": 20,
                "out_frame": 80,
                "keyframe_guides": [{"frame": 40, "image": None}, {"frame": 40, "image": None}],
            },
            {
                "id": "oob_lo",
                "kind": "keyframe_chunk",
                "in_frame": 20,
                "out_frame": 80,
                "keyframe_guides": [{"frame": 19, "image": None}],
            },
            {
                "id": "oob_hi",
                "kind": "keyframe_chunk",
                "in_frame": 20,
                "out_frame": 80,
                "keyframe_guides": [{"frame": 80, "image": None}],
            },
            {
                "id": "bad_bool",
                "kind": "keyframe_chunk",
                "in_frame": 0,
                "out_frame": 20,
                "keyframe_guides": [{"frame": True, "image": None}],
            },
            {
                "id": "bad_traversal",
                "kind": "keyframe_chunk",
                "in_frame": 20,
                "out_frame": 80,
                "keyframe_guides": [
                    {"frame": 40, "image": {"filename": "ok.png", "subfolder": "../etc", "type": "input"}},
                ],
            },
            {
                "id": "bad_prompt_type",
                "kind": "keyframe_chunk",
                "in_frame": 20,
                "out_frame": 80,
                "keyframe_guides": [{"frame": 40, "image": None, "retouch_prompt": 123}],
            },
        ):
            with self.subTest(bad=bad["id"]):
                with self.assertRaises(ValueError):
                    self.patches.parse_patches({"frames": 124, "patches": [bad]})

    def test_rebase_after_length_change_shifts_and_prunes_keyframe_guides(self):
        # Extract _rebase_after_length_change directly from studio_batches.py source AST/namespace
        # so we verify the exact production function without needing ComfyUI/av/torch imports.
        src = (ROOT / "h3_continuity" / "studio_batches_core" / "step_prep.py").read_text(encoding="utf-8")
        start = src.index("def _rebase_after_length_change(")
        end = src.index("\n\ndef ", start + 1)
        fn_src = src[start:end]
        ns = {
            "Any": object,
            "copy": copy,
            "_is_int": lambda v: type(v) is int,
            "_is_finite_number": lambda v: isinstance(v, (int, float)) and type(v) is not bool,
        }
        exec(fn_src, ns)
        rebase = ns["_rebase_after_length_change"]

        img_a = {"filename": "a.png", "subfolder": "h3_previews", "type": "output"}
        img_b = {"filename": "b.png", "subfolder": "h3_previews", "type": "output"}
        img_c = {"filename": "c.png", "subfolder": "h3_previews", "type": "output"}
        box = {
            "patches": [{
                "id": "p1",
                "kind": "keyframe_chunk",
                "in_frame": 10,
                "out_frame": 90,
                "guide_frame": 15,
                "keyframe_image": img_a,
                "keyframe_guides": [
                    {"frame": 15, "image": img_a, "retouch_prompt": "Dropped before trim"},
                    {"frame": 40, "image": img_b, "retouch_prompt": "Kept middle"},
                    {"frame": 85, "image": img_c, "retouch_prompt": "Dropped after new_frames"},
                ],
            }],
        }
        rebase(box, t_in=20, new_frames=60, fresh=True)
        rebased = box["patches"][0]
        self.assertEqual((rebased["in_frame"], rebased["out_frame"]), (0, 60))
        self.assertEqual(rebased["keyframe_guides"], [
            {"frame": 20, "image": img_b, "retouch_prompt": "Kept middle"},
        ])
        self.assertEqual(rebased["guide_frame"], 20)
        self.assertEqual(rebased["keyframe_image"], img_b)

    def test_render_keyframe_chunk_patch_injects_multiple_guides_and_strips_collisions(self):
        # Execute the real _render_keyframe_chunk_patch method extracted from timeline_node.py
        # against lightweight mocks to verify ordering, collision stripping, metadata, and empty-image guard.
        src = (ROOT / "h3_continuity" / "timeline_node_core" / "patch_runner.py").read_text(encoding="utf-8")
        start = src.index("def _render_keyframe_chunk_patch(")
        end = src.index("\n\ndef _render_audio_patch(", start + 1)
        fn_src = src[start:end]
        indented = "\n".join(("    " + line if line else "") for line in fn_src.splitlines())
        method_src = "class _Harness:\n    @classmethod\n" + indented + "\n"

        guide_calls = []

        class _FakeNodeOutput:
            def __init__(self, *args, ui=None):
                self.args = args
                self.ui = ui

        class _FakeAddGuide:
            @staticmethod
            def execute(positive, latent, frame_idx, vae=None, image=None):
                guide_calls.append((frame_idx, image))
                updated = [
                    [
                        emb,
                        {
                            **meta,
                            "minimax_keyframes": [
                                *meta.get("minimax_keyframes", []),
                                {"resolved_frame_index": frame_idx, "image": image},
                            ],
                        },
                    ]
                    for emb, meta in positive
                ]
                return _FakeNodeOutput(updated)

        fake_core = types.SimpleNamespace(MiniMaxH3AddGuide=_FakeAddGuide)
        fake_conditioning = types.SimpleNamespace(_core=lambda: fake_core)
        fake_shot_preview = types.SimpleNamespace(load_patch_guide_image=lambda desc: [f"PIX:{desc['filename']}"])
        fake_io = types.SimpleNamespace(NodeOutput=_FakeNodeOutput)

        ns = {
            "patches": self.patches,
            "shot_preview": fake_shot_preview,
            "conditioning": fake_conditioning,
            "io": fake_io,
        }
        exec(method_src, ns)
        Harness = ns["_Harness"]

        window = self.patches.compute_window(124, 39, 20, 80, "keep_ending")

        def fake_render_ai(cls, *args, **kwargs):
            seg = types.SimpleNamespace(
                timeline={"patch_window": window.__dict__},
                patch_meta={},
                protection_source={"status": "ready"},
            )
            positive = [[
                "EMB",
                {
                    "minimax_keyframes": [
                        {"resolved_frame_index": 10, "image": "KEEP_ME"},
                        {"resolved_frame_index": 39 + 30, "image": "STALE_30"},
                        {"resolved_frame_index": 39 + 65, "image": "STALE_65"},
                    ],
                },
            ]]
            return _FakeNodeOutput(positive, "NEG", "LAT", seg, 42, "prompt", "Base info.", ui={"ok": True})

        Harness._render_ai_chunk_patch = classmethod(fake_render_ai)

        # 1. Requires at least one anchor with an image
        with self.assertRaisesRegex(ValueError, "generate or upload a guide still"):
            Harness._render_keyframe_chunk_patch(
                0,
                {
                    "id": "p_empty",
                    "in_frame": 20,
                    "out_frame": 80,
                    "keyframe_guides": [{"frame": 30, "image": None, "retouch_prompt": ""}],
                },
                None,
                name="s", folder="f", manifest={}, by_index={}, is_done=set(), known={},
                ref_image_size=512, complete=False, media={}, clip=None, vae=None, audio_vae=None, negative=None,
            )

        # 2. Injects all anchors with images in ascending order, stripping colliding minimax_keyframes first
        out = Harness._render_keyframe_chunk_patch(
            0,
            {
                "id": "p_multi",
                "in_frame": 20,
                "out_frame": 80,
                "keyframe_guides": [
                    {"frame": 65, "image": {"filename": "g65.png"}, "retouch_prompt": "B"},
                    {"frame": 45, "image": None, "retouch_prompt": "Skip empty"},
                    {"frame": 30, "image": {"filename": "g30.png"}, "retouch_prompt": "A"},
                ],
            },
            None,
            name="s", folder="f", manifest={}, by_index={}, is_done=set(), known={},
            ref_image_size=512, complete=False, media={}, clip=None, vae=None, audio_vae=None, negative=None,
        )
        pos, _, _, seg, _, _, info = out.args
        self.assertEqual(guide_calls, [(69, ["PIX:g30.png"]), (104, ["PIX:g65.png"])])
        self.assertEqual(
            pos[0][1]["minimax_keyframes"],
            [
                {"resolved_frame_index": 10, "image": "KEEP_ME"},
                {"resolved_frame_index": 69, "image": ["PIX:g30.png"]},
                {"resolved_frame_index": 104, "image": ["PIX:g65.png"]},
            ],
        )
        self.assertEqual(seg.timeline["guide_frame"], 30)
        self.assertEqual(seg.timeline["guide_frames"], [30, 65])
        self.assertEqual(seg.patch_meta["guide_frames"], [30, 65])
        self.assertIn("30 (index 69)", info)
        self.assertIn("65 (index 104)", info)


if __name__ == "__main__":
    unittest.main()
