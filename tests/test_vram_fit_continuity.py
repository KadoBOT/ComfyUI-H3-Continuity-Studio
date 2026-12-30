"""Lightweight stdlib-only unit tests for vram_fit bundled seam LoRA and lora_stack accounting."""

from __future__ import annotations

import json
import os
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from h3_continuity import vram_fit  # noqa: E402

GIB = 1024 ** 3
MIB = 1024 ** 2
BUNDLED_SEAM_LORA_PATH = ROOT / "h3_continuity" / "weights" / "h3_seam_continuity_lora_v1.safetensors"


def _patch_fake_loras(sizes_by_name: dict[str, int]):
    fake_fp = types.ModuleType("folder_paths")

    def fake_get_full_path(folder, filename):
        if (folder, filename) in sizes_by_name:
            return f"/fake/{folder}/{filename}"
        if filename in sizes_by_name:
            return f"/fake/{folder}/{filename}"
        return None

    fake_fp.get_full_path = fake_get_full_path
    real_getsize = os.path.getsize

    def fake_getsize(path):
        path_str = str(path)
        if path_str.startswith("/fake/"):
            parts = path_str.split("/")
            folder, filename = parts[-2], parts[-1]
            if (folder, filename) in sizes_by_name:
                return sizes_by_name[(folder, filename)]
            if filename in sizes_by_name:
                return sizes_by_name[filename]
            raise FileNotFoundError(path)
        return real_getsize(path)

    return (
        mock.patch.dict(sys.modules, {"folder_paths": fake_fp}),
        mock.patch("os.path.getsize", side_effect=fake_getsize),
    )


class VramFitContinuityWeightsTest(unittest.TestCase):
    def test_clip_lora_router_counts_bundled_seam_lora_inline_stack_linked_stack_and_overrides(self):
        seam_size = BUNDLED_SEAM_LORA_PATH.stat().st_size
        self.assertGreater(seam_size, 0)
        sizes = {
            "vid_unet.safetensors": 10 * GIB,
            "stack_a.safetensors": 120 * MIB,
            "stack_b.safetensors": 80 * MIB,
            "clip_override.safetensors": 50 * MIB,
        }
        p_fp, p_size = _patch_fake_loras(sizes)
        timeline_json = json.dumps({
            "version": 1,
            "boxes": [{
                "id": "b1",
                "frames": 48,
                "seed": 1,
                "prompt": "Scene.",
                "lora_overrides": [
                    {"name": "clip_override.safetensors", "strength_model": 0.6, "enabled": True},
                ],
            }],
        })
        with p_fp, p_size:
            # 1. seam_lora_strength == 0 omits bundled seam LoRA.
            graph_off = {
                "1": {"class_type": "UNETLoader", "inputs": {"unet_name": "vid_unet.safetensors"}},
                "2": {"class_type": "H3C_Timeline", "inputs": {"timeline": timeline_json}},
                "3": {
                    "class_type": "H3C_ClipLoraRouter",
                    "inputs": {
                        "model": ["1", 0],
                        "segment": ["2", 3],
                        "seam_lora_strength": 0.0,
                    },
                },
            }
            est_off = vram_fit.estimate_prompt_vram(graph_off)
            self.assertFalse(est_off.unknown)
            self.assertTrue(est_off.is_video)
            self.assertEqual(est_off.peak_stage_bytes, 10 * GIB + 50 * MIB)

            # 2. seam_lora_strength > 0 adds bundled seam LoRA bytes.
            graph_seam = {
                **graph_off,
                "3": {
                    "class_type": "H3C_ClipLoraRouter",
                    "inputs": {
                        "model": ["1", 0],
                        "segment": ["2", 3],
                        "seam_lora_strength": 0.5,
                    },
                },
            }
            est_seam = vram_fit.estimate_prompt_vram(graph_seam)
            self.assertFalse(est_seam.unknown)
            self.assertEqual(est_seam.peak_stage_bytes, 10 * GIB + 50 * MIB + seam_size)

            # 3. Inline lora_stack + per-clip overrides + bundled seam LoRA.
            graph_inline = {
                **graph_off,
                "3": {
                    "class_type": "H3C_ClipLoraRouter",
                    "inputs": {
                        "model": ["1", 0],
                        "segment": ["2", 3],
                        "lora_stack": [
                            ["stack_a.safetensors", 0.8, 0.0],
                            ["stack_b.safetensors", 0.0, 0.0],
                            {"name": "stack_b.safetensors", "strength_model": 0.4, "enabled": True},
                        ],
                        "seam_lora_strength": 0.75,
                    },
                },
            }
            est_inline = vram_fit.estimate_prompt_vram(graph_inline)
            self.assertFalse(est_inline.unknown)
            self.assertEqual(est_inline.peak_stage_bytes, 10 * GIB + 120 * MIB + 80 * MIB + 50 * MIB + seam_size)

            # 4. Linked lora_stack node + per-clip overrides + bundled seam LoRA.
            graph_linked = {
                **graph_off,
                "9": {
                    "class_type": "CR LoRA Stack",
                    "inputs": {
                        "switch_1": "On",
                        "lora_name_1": "stack_a.safetensors",
                        "model_weight_1": 0.7,
                        "clip_weight_1": 0.0,
                    },
                },
                "3": {
                    "class_type": "H3C_ClipLoraRouter",
                    "inputs": {
                        "model": ["1", 0],
                        "segment": ["2", 3],
                        "lora_stack": ["9", 0],
                        "seam_lora_strength": 0.4,
                    },
                },
            }
            est_linked = vram_fit.estimate_prompt_vram(graph_linked)
            self.assertFalse(est_linked.unknown)
            self.assertEqual(est_linked.peak_stage_bytes, 10 * GIB + 120 * MIB + 50 * MIB + seam_size)

    def test_continuation_model_counts_bundled_seam_lora_when_enabled(self):
        seam_size = BUNDLED_SEAM_LORA_PATH.stat().st_size
        sizes = {"vid_unet.safetensors": 10 * GIB}
        p_fp, p_size = _patch_fake_loras(sizes)
        with p_fp, p_size:
            graph_off = {
                "1": {"class_type": "UNETLoader", "inputs": {"unet_name": "vid_unet.safetensors"}},
                "2": {
                    "class_type": "H3C_ContinuationModel",
                    "inputs": {
                        "model": ["1", 0],
                        "seam_lora_strength": 0.0,
                    },
                },
            }
            est_off = vram_fit.estimate_prompt_vram(graph_off)
            self.assertFalse(est_off.unknown)
            self.assertTrue(est_off.is_video)
            self.assertEqual(est_off.peak_stage_bytes, 10 * GIB)

            graph_on = {
                "1": {"class_type": "UNETLoader", "inputs": {"unet_name": "vid_unet.safetensors"}},
                "2": {
                    "class_type": "H3C_ContinuationModel",
                    "inputs": {
                        "model": ["1", 0],
                        "seam_lora_strength": 0.6,
                    },
                },
            }
            est_on = vram_fit.estimate_prompt_vram(graph_on)
            self.assertFalse(est_on.unknown)
            self.assertTrue(est_on.is_video)
            self.assertEqual(est_on.peak_stage_bytes, 10 * GIB + seam_size)

    def test_non_finite_seam_lora_strength_fails_closed(self):
        sizes = {"vid_unet.safetensors": 10 * GIB}
        p_fp, p_size = _patch_fake_loras(sizes)
        with p_fp, p_size:
            for bad_strength in (float("nan"), float("inf"), float("-inf"), "nan", "inf", "-inf"):
                with self.subTest(seam_lora_strength=bad_strength):
                    graph = {
                        "1": {"class_type": "UNETLoader", "inputs": {"unet_name": "vid_unet.safetensors"}},
                        "2": {
                            "class_type": "H3C_ContinuationModel",
                            "inputs": {
                                "model": ["1", 0],
                                "seam_lora_strength": bad_strength,
                            },
                        },
                    }
                    est = vram_fit.estimate_prompt_vram(graph)
                    self.assertTrue(est.unknown)
                    self.assertIn("invalid seam_lora_strength", est.reason or "")

    def test_inline_lora_stack_dict_with_none_name_falls_back_to_lora_key(self):
        sizes = {
            "vid_unet.safetensors": 10 * GIB,
            "fallback_lora.safetensors": 64 * MIB,
        }
        p_fp, p_size = _patch_fake_loras(sizes)
        with p_fp, p_size:
            graph = {
                "1": {"class_type": "UNETLoader", "inputs": {"unet_name": "vid_unet.safetensors"}},
                "2": {
                    "class_type": "H3C_ClipLoraRouter",
                    "inputs": {
                        "model": ["1", 0],
                        "lora_stack": [
                            {"name": None, "lora": "fallback_lora.safetensors", "strength_model": 0.5},
                        ],
                        "seam_lora_strength": 0.0,
                    },
                },
            }
            est = vram_fit.estimate_prompt_vram(graph)
            self.assertFalse(est.unknown)
            self.assertEqual(est.peak_stage_bytes, 10 * GIB + 64 * MIB)

    def test_bundled_seam_lora_resolves_via_manifest_override(self):
        import tempfile
        from h3_continuity import weights_manifest

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            v2_bytes = b"v2-seam-lora-payload" * 1024
            (root / "h3_seam_continuity_lora_v2.safetensors").write_bytes(v2_bytes)
            manifest = {
                "version": 1,
                "artifacts": {
                    "h3_seam_continuity_lora_v2.safetensors": {
                        "filename": "h3_seam_continuity_lora_v2.safetensors",
                        "kind": "dit_lora",
                        "version": "v2",
                        "storage": "bundled",
                    },
                },
            }
            (root / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
            sizes = {"vid_unet.safetensors": 10 * GIB}
            p_fp, p_size = _patch_fake_loras(sizes)
            with p_fp, p_size, mock.patch.object(weights_manifest, "DEFAULT_WEIGHTS_DIR", root):
                weights_manifest.clear_caches()
                graph = {
                    "1": {"class_type": "UNETLoader", "inputs": {"unet_name": "vid_unet.safetensors"}},
                    "2": {
                        "class_type": "H3C_ContinuationModel",
                        "inputs": {
                            "model": ["1", 0],
                            "seam_lora_strength": 0.5,
                        },
                    },
                }
                est = vram_fit.estimate_prompt_vram(graph)
                self.assertFalse(est.unknown)
                self.assertEqual(est.peak_stage_bytes, 10 * GIB + len(v2_bytes))
            weights_manifest.clear_caches()


if __name__ == "__main__":
    unittest.main()
