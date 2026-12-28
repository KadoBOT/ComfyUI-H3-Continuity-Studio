import asyncio
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image

try:
    import folder_paths
except ImportError:
    folder_paths = None

try:
    from h3_continuity import (
        reference_assets,
        scene_map,
        still_prompt_preparation,
        stills,
        story_check,
        studio_pictures,
    )
except Exception:
    reference_assets = None
    scene_map = None
    still_prompt_preparation = None
    stills = None
    story_check = None
    studio_pictures = None

try:
    from aiohttp import web
    from aiohttp.test_utils import TestClient, TestServer
except ImportError:
    web = None
    TestClient = None
    TestServer = None

try:
    from h3_continuity import routes as h3_routes
except Exception:
    h3_routes = None


def _make_png_bytes(color=(12, 34, 56)):
    buf = io.BytesIO()
    Image.new("RGB", (4, 4), color).save(buf, format="PNG")
    return buf.getvalue()


def _make_annotated_filepath_fn(input_dir: str, output_dir: str, temp_dir: str):
    def _annotated_filepath(name: str):
        if name.endswith("[output]"):
            return name[:-9], output_dir
        if name.endswith("[input]"):
            return name[:-8], input_dir
        if name.endswith("[temp]"):
            return name[:-7], temp_dir
        return name, None

    def _get_annotated_filepath(name: str, default_dir: str | None = None):
        rel, base_dir = _annotated_filepath(name)
        if base_dir is None:
            base_dir = default_dir if default_dir is not None else input_dir
        return os.path.join(base_dir, rel)

    return _get_annotated_filepath


def _is_within_directory(base_dir: str, target_path: str) -> bool:
    try:
        return os.path.commonpath([os.path.realpath(base_dir), os.path.realpath(target_path)]) == os.path.realpath(base_dir)
    except ValueError:
        return False


@unittest.skipIf(
    folder_paths is None or studio_pictures is None,
    "ComfyUI folder_paths and h3_continuity runtime dependencies are required",
)
class AnnotatedImagePathContainmentTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.comfy_root = self.root / "comfy"
        self.input_dir = self.comfy_root / "input"
        self.output_dir = self.comfy_root / "output"
        self.temp_dir = self.comfy_root / "temp"
        self.outside_dir = self.root / "outside"
        for d in (self.input_dir, self.output_dir, self.temp_dir, self.outside_dir):
            d.mkdir(parents=True)

        self.nested_input = self.input_dir / "nested"
        self.nested_input.mkdir()

        self.input_png = self.input_dir / "hero.png"
        self.nested_png = self.nested_input / "map.png"
        self.output_png = self.output_dir / "render.png"
        self.temp_png = self.temp_dir / "scratch.png"
        self.canary_png = self.outside_dir / "canary_outside.png"

        self.input_png.write_bytes(_make_png_bytes((200, 10, 20)))
        self.nested_png.write_bytes(_make_png_bytes((150, 50, 20)))
        self.output_png.write_bytes(_make_png_bytes((10, 200, 20)))
        self.temp_png.write_bytes(_make_png_bytes((20, 10, 200)))
        self.canary_png.write_bytes(_make_png_bytes((255, 0, 255)))

        self.dir_map = {
            "input": str(self.input_dir),
            "output": str(self.output_dir),
            "temp": str(self.temp_dir),
        }
        get_annotated = _make_annotated_filepath_fn(
            str(self.input_dir), str(self.output_dir), str(self.temp_dir)
        )

        self._patches = [
            mock.patch.object(folder_paths, "get_input_directory", lambda: str(self.input_dir)),
            mock.patch.object(folder_paths, "get_output_directory", lambda: str(self.output_dir)),
            mock.patch.object(folder_paths, "get_temp_directory", lambda: str(self.temp_dir)),
            mock.patch.object(
                folder_paths,
                "get_directory_by_type",
                lambda kind: self.dir_map[kind],
            ),
            mock.patch.object(folder_paths, "is_within_directory", _is_within_directory),
            mock.patch.object(folder_paths, "get_annotated_filepath", get_annotated),
        ]
        for p in self._patches:
            p.start()
            self.addCleanup(p.stop)

    def tearDown(self):
        self.tmp.cleanup()

    def _create_symlink(self, target: Path, link: Path):
        try:
            os.symlink(target, link)
        except OSError as exc:
            self.skipTest(f"symlinks unavailable: {exc}")

    def test_resolve_annotated_image_path_accepts_valid_input_output_temp_and_nested(self):
        self.assertEqual(
            studio_pictures.resolve_annotated_image_path("hero.png"),
            os.path.realpath(str(self.input_png)),
        )
        self.assertEqual(
            studio_pictures.resolve_annotated_image_path("hero.png [input]"),
            os.path.realpath(str(self.input_png)),
        )
        self.assertEqual(
            studio_pictures.resolve_annotated_image_path("nested/map.png"),
            os.path.realpath(str(self.nested_png)),
        )
        self.assertEqual(
            studio_pictures.resolve_annotated_image_path("render.png [output]"),
            os.path.realpath(str(self.output_png)),
        )
        self.assertEqual(
            studio_pictures.resolve_annotated_image_path("scratch.png [temp]"),
            os.path.realpath(str(self.temp_png)),
        )

    def test_resolve_annotated_image_path_rejects_invalid_traversal_and_absolute_inputs(self):
        canary_rel = os.path.relpath(str(self.canary_png), str(self.input_dir))
        bad_inputs = [
            None,
            123,
            "",
            "   ",
            "[input]",
            "[output]",
            "[temp]",
            "hero.png\x00",
            "hero.png\x00 [input]",
            canary_rel,
            f"{canary_rel} [input]",
            os.path.relpath(str(self.canary_png), str(self.output_dir)) + " [output]",
            os.path.relpath(str(self.canary_png), str(self.temp_dir)) + " [temp]",
            "../output/render.png",
            "nested/../../outside/canary_outside.png",
            str(self.canary_png),
            f"{self.canary_png} [input]",
            f"{self.canary_png} [output]",
            "/tmp/outside.png",
            "\\tmp\\outside.png",
            "\\\\server\\share\\outside.png",
            "C:\\outside.png",
            "C:/outside.png",
            "C:outside.png",
            ".",
            "nested",
            "missing.png",
        ]
        for bad in bad_inputs:
            with self.subTest(annotated=bad):
                self.assertIsNone(studio_pictures.resolve_annotated_image_path(bad))

    def test_resolve_annotated_image_path_does_not_probe_isfile_for_out_of_bounds(self):
        canary_rel = os.path.relpath(str(self.canary_png), str(self.input_dir))
        with mock.patch.object(studio_pictures.os.path, "isfile", wraps=os.path.isfile) as spy_isfile:
            for bad in ("", None, "bad\x00.png", str(self.canary_png), canary_rel, "../output/render.png"):
                self.assertIsNone(studio_pictures.resolve_annotated_image_path(bad))
            spy_isfile.assert_not_called()

    def test_resolve_annotated_image_path_rejects_symlinks_escaping_allowed_root(self):
        outside_link = self.input_dir / "escape_outside.png"
        cross_dir_link = self.input_dir / "escape_to_output.png"
        inside_link = self.nested_input / "valid_inside.png"
        self._create_symlink(self.canary_png, outside_link)
        self._create_symlink(self.output_png, cross_dir_link)
        self._create_symlink(self.input_png, inside_link)

        self.assertIsNone(studio_pictures.resolve_annotated_image_path("escape_outside.png"))
        self.assertIsNone(studio_pictures.resolve_annotated_image_path("escape_to_output.png"))
        self.assertEqual(
            studio_pictures.resolve_annotated_image_path("nested/valid_inside.png"),
            os.path.realpath(str(self.input_png)),
        )

    def test_resolve_annotated_image_path_handles_commonpath_value_error(self):
        with mock.patch.object(studio_pictures.os.path, "commonpath", side_effect=ValueError("different drives")):
            self.assertIsNone(studio_pictures.resolve_annotated_image_path("hero.png"))

    def test_stills_pixel_link_rejects_out_of_bounds_with_uniform_error_and_no_preview_write(self):
        canary_rel = os.path.relpath(str(self.canary_png), str(self.input_dir))
        outside_link = self.input_dir / "sym_escape.png"
        self._create_symlink(self.canary_png, outside_link)

        errors = []
        for bad in (canary_rel, str(self.canary_png), "sym_escape.png", "missing.png", "bad\x00.png"):
            owner = {"slot": "image1"}
            graph = {"1": {"class_type": "LoadImage", "inputs": {"image": bad}}}
            with self.subTest(image=bad):
                with self.assertRaises(ValueError) as ctx:
                    stills._pixel_link(owner, ["1", 0], graph)
                errors.append(str(ctx.exception))

        # Uniform error message across traversal, absolute, symlink, and missing files.
        self.assertEqual(len(set(errors)), 1)
        previews_dir = self.output_dir / "h3_previews"
        self.assertFalse(previews_dir.exists() and any(previews_dir.iterdir()))

    def test_stills_pixel_link_accepts_valid_annotated_images(self):
        for annotated in ("hero.png", "render.png [output]", "scratch.png [temp]"):
            owner = {"slot": "image1"}
            graph = {"1": {"class_type": "LoadImage", "inputs": {"image": annotated}}}
            with self.subTest(annotated=annotated):
                stills._pixel_link(owner, ["1", 0], graph)
                self.assertIn("sha256", owner)
                self.assertIn("file", owner)

    def test_story_check_and_still_prompt_preparation_wired_image_path(self):
        canary_rel = os.path.relpath(str(self.canary_png), str(self.input_dir))
        outside_link = self.input_dir / "sym_wired_escape.png"
        self._create_symlink(self.canary_png, outside_link)

        for class_type in ("LoadImage", "LoadImageMask"):
            for bad in (canary_rel, str(self.canary_png), "sym_wired_escape.png", "../output/render.png", "missing.png"):
                workflow = {"1": {"class_type": class_type, "inputs": {"image": bad}}}
                with self.subTest(class_type=class_type, image=bad):
                    self.assertIsNone(story_check._wired_image_path(workflow, ["1", 0]))
                    self.assertIsNone(still_prompt_preparation._wired_image_path(workflow, ["1", 0]))

            for good, expected in (
                ("hero.png", self.input_png),
                ("render.png [output]", self.output_png),
                ("scratch.png [temp]", self.temp_png),
            ):
                workflow = {"1": {"class_type": class_type, "inputs": {"image": good}}}
                with self.subTest(class_type=class_type, image=good):
                    self.assertEqual(
                        story_check._wired_image_path(workflow, ["1", 0]),
                        os.path.realpath(str(expected)),
                    )
                    self.assertEqual(
                        still_prompt_preparation._wired_image_path(workflow, ["1", 0]),
                        os.path.realpath(str(expected)),
                    )

    def test_scene_map_image_path_enforces_input_only_containment(self):
        canary_rel = os.path.relpath(str(self.canary_png), str(self.input_dir))
        self.assertEqual(scene_map.image_path("nested/map.png"), os.path.realpath(str(self.nested_png)))
        for bad in (canary_rel, str(self.canary_png), "render.png [output]", "scratch.png [temp]", "missing.png"):
            with self.subTest(name=bad):
                with self.assertRaises(ValueError):
                    scene_map.image_path(bad)

    @unittest.skipIf(web is None or h3_routes is None, "aiohttp and route runtime dependencies are required")
    def test_reference_catalog_route_rejects_outside_canary_without_writing_preview(self):
        canary_rel = os.path.relpath(str(self.canary_png), str(self.input_dir))
        outside_link = self.input_dir / "sym_route_escape.png"
        self._create_symlink(self.canary_png, outside_link)

        timeline_doc = {
            "prompt": "",
            "boxes": [{"id": "b1", "frames": 22, "prompt": "Hero @image1 stands in the doorway."}],
            "bible": {
                "entities": [
                    {
                        "id": "e1",
                        "kind": "character",
                        "name": "Hero",
                        "description": "A traveler in a wool coat.",
                        "looks": [],
                        "pictures": ["image1"],
                        "slot": "image1",
                    }
                ]
            },
        }

        def _make_payload(image_name: str):
            workflow_api = {
                "1": {"class_type": "LoadImage", "inputs": {"image": image_name}},
                "2": {
                    "class_type": "H3C_Timeline",
                    "inputs": {
                        "name": "seq1",
                        "timeline": json.dumps(timeline_doc),
                        "images.image1": ["1", 0],
                    },
                },
            }
            return workflow_api, {
                "name": "seq1",
                "timeline": json.dumps(timeline_doc),
                "workflow": {"api": workflow_api},
            }

        async def _exercise():
            app = web.Application()
            app.router.add_post("/h3c/reference-assets/catalog", h3_routes.reference_catalog)
            async with TestClient(TestServer(app)) as client:
                unavailable_msgs = []
                for bad_image in (canary_rel, str(self.canary_png), "sym_route_escape.png"):
                    workflow_api, payload = _make_payload(bad_image)
                    resp = await client.post("/h3c/reference-assets/catalog", json=payload)
                    self.assertEqual(resp.status, 200)
                    data = await resp.json()
                    self.assertTrue(data.get("ok"))
                    assets = data.get("assets") or []
                    self.assertTrue(assets)
                    self.assertEqual(assets[0].get("existing_images"), [])
                    source_entry = (assets[0].get("input_sources") or {}).get("image1")
                    self.assertIsInstance(source_entry, dict)
                    self.assertIn("unavailable", source_entry)
                    self.assertIn("input, output, or temp folder", source_entry["unavailable"])
                    unavailable_msgs.append(source_entry["unavailable"])
                    self.assertIsNone(story_check._wired_image_path(workflow_api, ["1", 0]))
                    self.assertIsNone(still_prompt_preparation._wired_image_path(workflow_api, ["1", 0]))

                self.assertEqual(len(set(unavailable_msgs)), 1)
                previews_dir = self.output_dir / "h3_previews"
                self.assertFalse(previews_dir.exists() and any(previews_dir.iterdir()))

                # Control check: a valid in-bounds image succeeds and pins into output/h3_previews.
                _, valid_payload = _make_payload("hero.png")
                ok_resp = await client.post("/h3c/reference-assets/catalog", json=valid_payload)
                self.assertEqual(ok_resp.status, 200)
                ok_data = await ok_resp.json()
                self.assertTrue(ok_data.get("ok"))
                self.assertEqual(len(ok_data["assets"][0].get("existing_images") or []), 1)
                self.assertTrue(previews_dir.exists() and any(previews_dir.iterdir()))

        asyncio.run(_exercise())


if __name__ == "__main__":
    unittest.main()
