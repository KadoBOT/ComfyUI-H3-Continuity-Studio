import asyncio
import io
import ntpath
import os
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image

from h3_continuity import refmods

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


class RefmodNameAndThumbnailSecurityTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.refmods_dir = self.root / "refmods"
        self.outside_dir = self.root / "outside"
        self.refmods_dir.mkdir()
        self.outside_dir.mkdir()

        self.hero_png = _make_png_bytes((200, 10, 20))
        self.canary_png = _make_png_bytes((10, 200, 20))
        self.other_png = _make_png_bytes((20, 10, 200))

        (self.refmods_dir / "hero.safetensors").write_bytes(b"weights")
        (self.refmods_dir / "hero.png").write_bytes(self.hero_png)
        (self.refmods_dir / "other.png").write_bytes(self.other_png)
        (self.outside_dir / "canary.png").write_bytes(self.canary_png)

        self.pack = types.SimpleNamespace(
            _list_mod_names=lambda: ["hero"],
            _find_mod_path=lambda name: os.path.join(str(self.refmods_dir), name),
            read_refmod_meta=lambda path: {"kind": "image", "name": "Hero"},
        )

    def tearDown(self):
        self.tmp.cleanup()

    def test_find_mod_path_accepts_listed_name(self):
        path = refmods.find_mod_path("hero", self.pack)
        self.assertEqual(path, os.path.join(str(self.refmods_dir), "hero"))

    def test_find_mod_path_accepts_listed_nested_name(self):
        nested_dir = self.refmods_dir / "cast"
        nested_dir.mkdir()
        (nested_dir / "hero.safetensors").write_bytes(b"weights")
        (nested_dir / "hero.png").write_bytes(self.hero_png)
        pack = types.SimpleNamespace(
            _list_mod_names=lambda: ["cast/hero"],
            _find_mod_path=lambda name: os.path.join(str(self.refmods_dir), *name.split("/")),
        )
        path = refmods.find_mod_path("cast/hero", pack)
        self.assertEqual(refmods.thumbnail(path), os.path.realpath(str(nested_dir / "hero.png")))

    def test_find_mod_path_accepts_listed_windows_nested_name(self):
        nested_dir = self.refmods_dir / "cast"
        nested_dir.mkdir()
        (nested_dir / "hero.safetensors").write_bytes(b"weights")
        (nested_dir / "hero.png").write_bytes(self.hero_png)
        pack = types.SimpleNamespace(
            _list_mod_names=lambda: ["cast\\hero"],
            _find_mod_path=lambda name: os.path.join(str(self.refmods_dir), *name.replace("\\", "/").split("/")),
            read_refmod_meta=lambda path: {"kind": "image", "name": "Cast Hero"},
        )
        path = refmods.find_mod_path("cast\\hero", pack)
        self.assertEqual(refmods.thumbnail(path), os.path.realpath(str(nested_dir / "hero.png")))
        meta_path, meta = refmods.metadata({"name": "cast\\hero"}, pack)
        self.assertEqual(meta_path, path)
        self.assertEqual(meta["name"], "Cast Hero")
        # Exact allowlist membership still rejects mismatched separator forms.
        with self.assertRaises(ValueError):
            refmods.find_mod_path("cast/hero", pack)

    def test_find_mod_path_rejects_traversal_absolute_unlisted_and_invalid_names(self):
        bad_names = [
            "",
            None,
            "../outside/canary",
            "..\\outside\\canary",
            "/abs/path",
            "\\abs\\path",
            "\\\\server\\share\\hero",
            "C:hero",
            "C:/hero",
            "C:\\hero",
            "hero\x00.png",
            "sub/../hero",
            "sub\\..\\hero",
            "sub/./hero",
            "sub\\.\\hero",
            "sub//hero",
            "sub\\\\hero",
            "sub/\\hero",
            "hero/",
            "hero\\",
            "/hero",
            "\\hero",
            "unlisted",
            "cast/hero",
            "cast\\hero",
        ]
        for bad in bad_names:
            with self.subTest(name=bad):
                with self.assertRaises(ValueError):
                    refmods.find_mod_path(bad, self.pack)

    def test_find_mod_path_fails_closed_when_list_mod_names_missing(self):
        pack_without_list = types.SimpleNamespace(
            _find_mod_path=lambda name: os.path.join(str(self.refmods_dir), name),
        )
        with self.assertRaises(ValueError):
            refmods.find_mod_path("hero", pack_without_list)

    def test_metadata_rejects_unlisted_and_traversal_names(self):
        with self.assertRaises(ValueError):
            refmods.metadata({"name": "../outside/canary"}, self.pack)
        with self.assertRaises(ValueError):
            refmods.metadata({"name": "unlisted"}, self.pack)
        path, meta = refmods.metadata({"name": "hero"}, self.pack)
        self.assertEqual(path, os.path.join(str(self.refmods_dir), "hero"))
        self.assertEqual(meta["kind"], "image")

    def test_thumbnail_returns_valid_preview_when_safetensors_exists(self):
        result = refmods.thumbnail(str(self.refmods_dir / "hero"))
        self.assertEqual(result, os.path.realpath(str(self.refmods_dir / "hero.png")))

    def test_thumbnail_rejects_missing_backing_safetensors(self):
        (self.refmods_dir / "orphan.png").write_bytes(self.hero_png)
        self.assertIsNone(refmods.thumbnail(str(self.refmods_dir / "orphan")))
        self.assertIsNone(refmods.thumbnail(str(self.outside_dir / "canary")))

    def test_thumbnail_rejects_symlink_pointing_outside_refmod_dir(self):
        (self.refmods_dir / "sym_out.safetensors").write_bytes(b"weights")
        link = self.refmods_dir / "sym_out.png"
        try:
            os.symlink(self.outside_dir / "canary.png", link)
        except OSError as exc:
            self.skipTest(f"symlinks unavailable: {exc}")
        self.assertIsNone(refmods.thumbnail(str(self.refmods_dir / "sym_out")))

    def test_thumbnail_rejects_symlink_to_different_stem_in_same_dir(self):
        (self.refmods_dir / "sym_same.safetensors").write_bytes(b"weights")
        link = self.refmods_dir / "sym_same.png"
        try:
            os.symlink(self.refmods_dir / "other.png", link)
        except OSError as exc:
            self.skipTest(f"symlinks unavailable: {exc}")
        self.assertIsNone(refmods.thumbnail(str(self.refmods_dir / "sym_same")))

    def test_thumbnail_matches_case_insensitively_via_normcase(self):
        (self.refmods_dir / "HeroCase.safetensors").write_bytes(b"weights")
        cased_preview = self.refmods_dir / "herocase.PNG"
        cased_preview.write_bytes(self.hero_png)
        other_preview = self.refmods_dir / "othercase.PNG"
        other_preview.write_bytes(self.other_png)
        mod_path = str(self.refmods_dir / "HeroCase")
        real_realpath = os.path.realpath

        def _fake_realpath(p):
            if p == mod_path + ".png":
                return real_realpath(str(cased_preview))
            return real_realpath(p)

        with (
            mock.patch.object(refmods.os.path, "normcase", side_effect=ntpath.normcase),
            mock.patch.object(refmods.os.path, "realpath", side_effect=_fake_realpath),
        ):
            self.assertEqual(refmods.thumbnail(mod_path), real_realpath(str(cased_preview)))

        def _fake_realpath_other(p):
            if p == mod_path + ".png":
                return real_realpath(str(other_preview))
            return real_realpath(p)

        with (
            mock.patch.object(refmods.os.path, "normcase", side_effect=ntpath.normcase),
            mock.patch.object(refmods.os.path, "realpath", side_effect=_fake_realpath_other),
        ):
            self.assertIsNone(refmods.thumbnail(mod_path))


@unittest.skipIf(web is None or h3_routes is None, "aiohttp and route runtime dependencies are required")
class RefmodThumbnailRouteTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.refmods_dir = self.root / "refmods"
        self.outside_dir = self.root / "outside"
        self.refmods_dir.mkdir()
        self.outside_dir.mkdir()

        self.hero_png = _make_png_bytes((200, 10, 20))
        self.canary_png = _make_png_bytes((10, 200, 20))

        (self.refmods_dir / "hero.safetensors").write_bytes(b"weights")
        (self.refmods_dir / "hero.png").write_bytes(self.hero_png)
        (self.outside_dir / "canary.png").write_bytes(self.canary_png)

        self.pack = types.SimpleNamespace(
            _list_mod_names=lambda: ["hero", "sym_out"],
            _find_mod_path=lambda name: os.path.join(str(self.refmods_dir), name),
        )

    def tearDown(self):
        self.tmp.cleanup()

    def test_http_route_serves_valid_and_rejects_traversal_unlisted_and_symlinks(self):
        (self.refmods_dir / "sym_out.safetensors").write_bytes(b"weights")
        symlink_created = True
        try:
            os.symlink(self.outside_dir / "canary.png", self.refmods_dir / "sym_out.png")
        except OSError:
            symlink_created = False

        async def _exercise():
            app = web.Application()
            app.router.add_get("/h3c/refmods/thumbnail", h3_routes.refmod_thumbnail)
            async with TestClient(TestServer(app)) as client:
                with mock.patch.object(refmods, "backend", return_value=(self.pack, None)):
                    resp = await client.get("/h3c/refmods/thumbnail?name=hero")
                    self.assertEqual(resp.status, 200)
                    self.assertEqual(await resp.read(), self.hero_png)

                    for bad_query in (
                        "name=..%2Foutside%2Fcanary",
                        "name=%2Fabs%2Fpath",
                        "name=unlisted",
                        "name=",
                    ):
                        resp = await client.get(f"/h3c/refmods/thumbnail?{bad_query}")
                        self.assertEqual(resp.status, 404, f"Expected 404 for {bad_query}")

                    if symlink_created:
                        resp = await client.get("/h3c/refmods/thumbnail?name=sym_out")
                        self.assertEqual(resp.status, 404)

        asyncio.run(_exercise())


if __name__ == "__main__":
    unittest.main()
