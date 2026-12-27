"""Pure-Python unit tests for leaf ``node_contracts`` and ``still_generator_helpers``."""

from __future__ import annotations

import importlib.util
import pathlib
import sys
import types
import unittest
from types import SimpleNamespace

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
PKG_ROOT = REPO_ROOT / "h3_continuity"


def _load_leaf(name: str, filename: str):
    spec = importlib.util.spec_from_file_location(name, PKG_ROOT / filename)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


class TestNodeContracts(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.contracts = _load_leaf("h3_continuity_test_node_contracts", "node_contracts.py")

    def test_canonical_socket_types(self) -> None:
        self.assertEqual(self.contracts.StillRecipeType.io_type, "H3C_STILL_RECIPE")
        self.assertEqual(self.contracts.StoryType.io_type, "H3C_STORY")
        self.assertEqual(self.contracts.SequenceType.io_type, "H3C_SEQUENCE")
        self.assertEqual(self.contracts.SegmentType.io_type, "H3C_SEGMENT")
        self.assertEqual(self.contracts.ReferenceSizingType.io_type, "H3C_REFERENCE_SIZING")

    def test_make_reference_sizing(self) -> None:
        self.assertEqual(
            self.contracts.make_reference_sizing(1.0, source="scene_map"),
            {"version": 1, "megapixels": 1.0, "source": "scene_map"},
        )
        self.assertEqual(
            self.contracts.make_reference_sizing(2),
            {"version": 1, "megapixels": 2.0},
        )
        self.assertIsNone(self.contracts.make_reference_sizing(None))
        self.assertIsNone(self.contracts.make_reference_sizing(0))
        self.assertIsNone(self.contracts.make_reference_sizing(-1.5))
        self.assertIsNone(self.contracts.make_reference_sizing("invalid"))

    def test_resolve_reference_megapixels_survives_intermediate_transforms(self) -> None:
        # Simulate an intermediate PyTorch op producing a brand-new tensor/object without dynamic attributes.
        transformed_image = object()
        sizing = {
            "image_1": self.contracts.make_reference_sizing(1.0, source="scene_map"),
            "image_2": self.contracts.make_reference_sizing(2.5, source="still_source"),
        }
        self.assertEqual(
            self.contracts.resolve_reference_megapixels("image_1", transformed_image, sizing),
            1.0,
        )
        self.assertEqual(
            self.contracts.resolve_reference_megapixels("image_2", transformed_image, sizing),
            2.5,
        )
        self.assertEqual(
            self.contracts.resolve_reference_megapixels("image_3", transformed_image, sizing),
            self.contracts.DEFAULT_REFERENCE_MEGAPIXELS,
        )

    def test_resolve_reference_megapixels_precedence_and_legacy_fallback(self) -> None:
        legacy_tensor = SimpleNamespace(h3c_reference_megapixels=1.25)
        # Legacy attribute fallback when explicit contract is absent.
        self.assertEqual(
            self.contracts.resolve_reference_megapixels("image_1", legacy_tensor, None),
            1.25,
        )
        # Explicit contract overrides legacy attribute.
        explicit = {"image_1": self.contracts.make_reference_sizing(0.75, source="scene_map")}
        self.assertEqual(
            self.contracts.resolve_reference_megapixels("image_1", legacy_tensor, explicit),
            0.75,
        )
        # APIError structure.
        err = self.contracts.APIError("bad_req", "Invalid input", status=422, path="boxes[0]")
        self.assertEqual(err.status, 422)
        self.assertEqual(err.response()["error"]["code"], "bad_req")


class TestStillGeneratorHelpers(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._prev_fp = sys.modules.get("folder_paths")
        fake_fp = types.ModuleType("folder_paths")
        fake_fp._store = {
            "diffusion_models": ["sub/model_a.safetensors", "model_b.safetensors"],
            "loras": ["style/look1.safetensors", "look2.safetensors"],
        }
        fake_fp.get_filename_list = lambda folder: list(fake_fp._store.get(folder, []))
        sys.modules["folder_paths"] = fake_fp
        cls.helpers = _load_leaf("h3_continuity_test_still_helpers", "still_generator_helpers.py")

    @classmethod
    def tearDownClass(cls) -> None:
        if cls._prev_fp is None:
            sys.modules.pop("folder_paths", None)
        else:
            sys.modules["folder_paths"] = cls._prev_fp

    def test_list_and_choose_installed_model(self) -> None:
        self.assertEqual(
            self.helpers.normalize_model_basename(r"sub\dir\Model_A.safetensors"),
            "model_a.safetensors",
        )
        self.assertEqual(
            self.helpers.list_installed_models("diffusion_models"),
            ["sub/model_a.safetensors", "model_b.safetensors"],
        )
        self.assertEqual(
            self.helpers.list_installed_models("diffusion_models", contains="model_a"),
            ["sub/model_a.safetensors"],
        )
        self.assertEqual(
            self.helpers.list_installed_models("diffusion_models", excludes=("model_a",)),
            ["model_b.safetensors"],
        )
        found = self.helpers.list_installed_models("diffusion_models")
        self.assertEqual(
            self.helpers.choose_installed_model(
                "sub/model_a.safetensors",
                found,
                missing_message="none installed",
                invalid_message=lambda items: f"not in {items}",
            ),
            "sub/model_a.safetensors",
        )
        with self.assertRaisesRegex(ValueError, "none installed"):
            self.helpers.choose_installed_model(
                "(none installed)",
                found,
                missing_message="none installed",
                invalid_message=lambda items: f"not in {items}",
            )
        with self.assertRaisesRegex(ValueError, "not in"):
            self.helpers.choose_installed_model(
                "missing.safetensors",
                found,
                missing_message="none installed",
                invalid_message=lambda items: f"not in {items}",
            )

    def test_apply_lora_stack(self) -> None:
        created = []

        class FakeNode:
            def __init__(self, idx):
                self.idx = idx

            def out(self, slot):
                return (self.idx, slot)

        class FakeGraph:
            def node(self, class_type, **kwargs):
                n = FakeNode(len(created))
                created.append((class_type, kwargs))
                return n

        graph = FakeGraph()
        model_out, clip_out = self.helpers.apply_lora_stack(
            graph,
            "MODEL_IN",
            "CLIP_IN",
            [
                ("", 1.0, 1.0),
                ("None", 1.0, 1.0),
                ("look1.safetensors", 0.0, 0.0),
                ("style/look1.safetensors", 0.8, 0.5),
                ("look2.safetensors", 0.4, 0.0),
            ],
        )
        self.assertEqual(len(created), 2)
        self.assertEqual(created[0][0], "LoraLoader")
        self.assertEqual(created[0][1]["lora_name"], "style/look1.safetensors")
        self.assertEqual(created[0][1]["model"], "MODEL_IN")
        self.assertEqual(created[0][1]["clip"], "CLIP_IN")
        self.assertEqual(created[1][0], "LoraLoader")
        self.assertEqual(created[1][1]["lora_name"], "look2.safetensors")
        self.assertEqual(created[1][1]["model"], (0, 0))
        self.assertEqual(created[1][1]["clip"], (0, 1))
        self.assertEqual(model_out, (1, 0))
        self.assertEqual(clip_out, (1, 1))

    def test_sorted_reference_images(self) -> None:
        ordered = self.helpers.sorted_reference_images(
            {"image_10": "t10", "image_2": "t2", "image_1": "t1", "image_3": None}
        )
        self.assertEqual(
            list(ordered.items()),
            [("image_1", "t1"), ("image_2", "t2"), ("image_10", "t10")],
        )


if __name__ == "__main__":
    unittest.main()
