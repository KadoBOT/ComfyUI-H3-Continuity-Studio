"""Unit tests for bounded chunked multipart reads on image upload routes."""

import asyncio
import importlib.util
import io
import json
import os
import sys
import tempfile
import types
import unittest
from unittest import mock

import aiohttp
from aiohttp import web
from PIL import Image


def _ensure_optional_comfy_stubs():
    """Install minimal stubs for ComfyUI-only runtime deps when running outside a ComfyUI checkout."""
    if os.environ.get("COMFY_ROOT"):
        from tests.continuity_support import enable_comfy_cpu

        enable_comfy_cpu()
        return

    missing_roots = set()
    stub_names = (
        "folder_paths",
        "torch",
        "torch.nn",
        "torch.nn.functional",
        "numpy",
        "av",
        "comfy",
        "comfy.model_management",
        "comfy.nested_tensor",
        "comfy.utils",
        "comfy_api",
        "comfy_api.latest",
        "comfy_api.latest._input_impl",
        "comfy_api.latest._input_impl.video_types",
        "comfy_extras",
        "comfy_extras.nodes_audio",
        "comfy_execution",
        "comfy_execution.graph_utils",
        "safetensors",
        "safetensors.torch",
    )
    for mod_name in stub_names:
        root = mod_name.split(".")[0]
        if root not in sys.modules and root not in missing_roots:
            if importlib.util.find_spec(root) is None:
                missing_roots.add(root)
        if root in missing_roots and mod_name not in sys.modules:
            mod = types.ModuleType(mod_name)
            if mod_name in (
                "torch",
                "torch.nn",
                "comfy",
                "comfy_api",
                "comfy_api.latest",
                "comfy_api.latest._input_impl",
                "comfy_extras",
                "comfy_execution",
                "safetensors",
            ):
                mod.__path__ = []
            if mod_name == "torch":
                mod.Tensor = object
                mod.tensor = lambda *args, **kwargs: args[0] if args else []
                mod.float32 = float
            elif mod_name == "numpy":
                mod.array = lambda *args, **kwargs: args[0] if args else []
                mod.float32 = float
                mod.float64 = float
                mod.int64 = int
                mod.uint8 = int
                mod.ndarray = object
                mod.linalg = types.SimpleNamespace(inv=lambda x: x)
            elif mod_name == "comfy_execution.graph_utils":
                mod.ExecutionBlocker = object
                mod.is_link = lambda *args, **kwargs: False
            elif mod_name == "comfy_api.latest._input_impl.video_types":
                mod.set_video_color_properties = lambda *args, **kwargs: None
                mod.video_stream_color_space = lambda *args, **kwargs: None
            elif mod_name == "safetensors":
                mod.safe_open = lambda *args, **kwargs: None
                mod.SafetensorError = Exception
            elif mod_name == "safetensors.torch":
                mod.save_file = lambda *args, **kwargs: None
                mod.load_file = lambda *args, **kwargs: {}
            elif mod_name == "comfy_extras.nodes_audio":
                mod.load = lambda *args, **kwargs: None
            elif mod_name == "folder_paths":
                tmp_dir = tempfile.gettempdir()
                mod.get_system_user_directory = lambda name, _tmp=tmp_dir: os.path.join(_tmp, name)
                mod.get_temp_directory = lambda _tmp=tmp_dir: _tmp
                mod.get_input_directory = lambda _tmp=tmp_dir: _tmp
                mod.get_output_directory = lambda _tmp=tmp_dir: _tmp
                mod.get_filename_list = lambda name: []
                mod.get_folder_paths = lambda name: []
                mod.is_within_directory = (
                    lambda base, target: os.path.commonpath(
                        [os.path.realpath(base), os.path.realpath(target)]
                    )
                    == os.path.realpath(base)
                )
            elif mod_name == "comfy_api.latest":

                class _DummySlot:
                    @staticmethod
                    def Input(*args, **kwargs):
                        return None

                    @staticmethod
                    def Output(*args, **kwargs):
                        return None

                class _DummyIO:
                    ComfyNode = object
                    String = Int = Float = Boolean = Combo = Image = Audio = Latent = Video = AnyType = _DummySlot
                    Schema = staticmethod(lambda **kwargs: kwargs)
                    NodeOutput = staticmethod(lambda *args, **kwargs: args)
                    Custom = staticmethod(lambda *args, **kwargs: _DummySlot)
                    Autogrow = types.SimpleNamespace(
                        Input=lambda *args, **kwargs: None,
                        TemplateNames=lambda *args, **kwargs: None,
                        TemplatePrefix=lambda *args, **kwargs: None,
                    )
                    DynamicCombo = types.SimpleNamespace(
                        Input=lambda *args, **kwargs: None,
                        Option=lambda *args, **kwargs: None,
                    )
                    MultiType = types.SimpleNamespace(Input=lambda *args, **kwargs: None)

                    def __getattr__(self, _name):
                        return _DummySlot

                mod.io = _DummyIO()
                mod.IO = mod.io
                mod.ui = types.SimpleNamespace(
                    PreviewImage=lambda *args, **kwargs: None,
                    SavedResult=lambda *args, **kwargs: None,
                )
            sys.modules[mod_name] = mod


_ensure_optional_comfy_stubs()

import folder_paths  # noqa: E402
from h3_continuity import routes, stills  # noqa: E402


def _make_png_bytes(size=(8, 8), color=(128, 64, 32)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, format="PNG")
    return buf.getvalue()


class _StubBytesPartReader:
    """Multipart BodyPartReader stub backed by an in-memory bytes buffer."""

    def __init__(self, name: str, payload: bytes, *, max_chunk: int | None = None, ignore_size: bool = False):
        self.name = name
        self._payload = payload
        self._offset = 0
        self._max_chunk = max_chunk
        self._ignore_size = ignore_size
        self.used_unbounded_read = False
        self.bytes_read = 0
        self.read_chunk_calls = 0

    async def read(self) -> bytes:
        self.used_unbounded_read = True
        self.bytes_read = len(self._payload)
        self._offset = len(self._payload)
        return self._payload

    async def read_chunk(self, size: int = 8192) -> bytes:
        self.read_chunk_calls += 1
        if self._offset >= len(self._payload):
            return b""
        if self._ignore_size:
            step = self._max_chunk if self._max_chunk is not None else len(self._payload) - self._offset
        else:
            step = size if self._max_chunk is None else min(size, self._max_chunk)
        chunk = self._payload[self._offset : self._offset + step]
        self._offset += len(chunk)
        self.bytes_read += len(chunk)
        return chunk


class _StubZeroStreamPartReader:
    """Multipart BodyPartReader stub that streams ``total_bytes`` inert zero bytes without pre-allocating."""

    def __init__(self, name: str, total_bytes: int):
        self.name = name
        self._total_bytes = total_bytes
        self.used_unbounded_read = False
        self.bytes_read = 0
        self.read_chunk_calls = 0

    async def read(self) -> bytes:
        self.used_unbounded_read = True
        self.bytes_read = self._total_bytes
        return b"\x00" * self._total_bytes

    async def read_chunk(self, size: int = 8192) -> bytes:
        self.read_chunk_calls += 1
        remaining = self._total_bytes - self.bytes_read
        if remaining <= 0:
            return b""
        n = min(size, remaining)
        self.bytes_read += n
        return b"\x00" * n


class _StubMultipartReader:
    def __init__(self, part):
        self._parts = [part] if part is not None else []
        self._index = 0

    async def next(self):
        if self._index >= len(self._parts):
            return None
        part = self._parts[self._index]
        self._index += 1
        return part


class _StubRequest:
    def __init__(self, part, *, content_type: str = "multipart/form-data"):
        self.content_type = content_type
        self._reader = _StubMultipartReader(part)

    async def multipart(self):
        return self._reader


class BoundedImageUploadRoutesTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="h3c-upload-bounds-")
        self.addCleanup(self._tmp.cleanup)
        self._patch_out = mock.patch.object(
            folder_paths, "get_output_directory", return_value=self._tmp.name
        )
        self._patch_out.start()
        self.addCleanup(self._patch_out.stop)
        stills._imports.clear()
        stills._mask_imports.clear()

    async def test_valid_small_png_uploads_succeed_via_chunked_reads(self):
        png = _make_png_bytes()

        for handler, field_name, prefix in (
            (routes.patch_mask_upload, "mask", "mask_"),
            (routes.patch_mask_upload, "image", "mask_"),
            (routes.still_import, "image", "import_"),
        ):
            with self.subTest(handler=handler.__name__, field=field_name):
                part = _StubBytesPartReader(field_name, png, max_chunk=32)
                resp = await handler(_StubRequest(part))
                self.assertEqual(resp.status, 200)
                self.assertFalse(part.used_unbounded_read)
                self.assertGreater(part.read_chunk_calls, 1)
                self.assertEqual(part.bytes_read, len(png))
                body = json.loads(resp.text)
                self.assertTrue(body["ok"])
                self.assertTrue(body["file"]["filename"].startswith(prefix))
                self.assertEqual(body["file"]["subfolder"], "h3_previews")

    async def test_exact_byte_cap_succeeds(self):
        png = _make_png_bytes()

        for handler, field_name in (
            (routes.patch_mask_upload, "mask"),
            (routes.still_import, "image"),
        ):
            with self.subTest(handler=handler.__name__):
                with mock.patch.object(routes, "_IMAGE_UPLOAD_MAX_BYTES", len(png)):
                    part = _StubBytesPartReader(field_name, png, max_chunk=64)
                    resp = await handler(_StubRequest(part))
                self.assertEqual(resp.status, 200)
                self.assertFalse(part.used_unbounded_read)
                self.assertEqual(part.bytes_read, len(png))
                body = json.loads(resp.text)
                self.assertTrue(body["ok"])

    async def test_one_byte_over_cap_returns_413_without_calling_stills(self):
        png = _make_png_bytes()
        cap = len(png) - 1

        for handler, field_name, import_attr in (
            (routes.patch_mask_upload, "mask", "import_mask"),
            (routes.still_import, "image", "import_image"),
        ):
            with self.subTest(handler=handler.__name__):
                with (
                    mock.patch.object(routes, "_IMAGE_UPLOAD_MAX_BYTES", cap),
                    mock.patch.object(stills, import_attr) as mock_import,
                ):
                    part = _StubBytesPartReader(field_name, png, max_chunk=64)
                    resp = await handler(_StubRequest(part))
                self.assertEqual(resp.status, 413)
                self.assertFalse(part.used_unbounded_read)
                self.assertGreater(part.bytes_read, cap)
                self.assertLessEqual(part.bytes_read, cap + routes._IMAGE_UPLOAD_CHUNK_BYTES)
                mock_import.assert_not_called()
                body = json.loads(resp.text)
                self.assertFalse(body["ok"])
                self.assertIn("exceeds maximum size", body["error"])

    async def test_oversized_70mib_stream_aborts_early(self):
        stream_size = 70 * 1024 * 1024
        cap = routes._IMAGE_UPLOAD_MAX_BYTES

        for handler, field_name, import_attr in (
            (routes.patch_mask_upload, "mask", "import_mask"),
            (routes.still_import, "image", "import_image"),
        ):
            with self.subTest(handler=handler.__name__):
                part = _StubZeroStreamPartReader(field_name, stream_size)
                with mock.patch.object(stills, import_attr) as mock_import:
                    resp = await handler(_StubRequest(part))
                self.assertFalse(part.used_unbounded_read)
                self.assertLess(part.bytes_read, stream_size)
                self.assertLessEqual(part.bytes_read, cap + routes._IMAGE_UPLOAD_CHUNK_BYTES)
                self.assertEqual(resp.status, 413)
                mock_import.assert_not_called()
                body = json.loads(resp.text)
                self.assertFalse(body["ok"])
                self.assertIn("exceeds maximum size", body["error"])

    async def test_chunk_larger_than_remaining_budget_aborts_immediately(self):
        # Simulate a reader that ignores read_chunk's size hint and yields a large chunk.
        payload = b"A" * 512
        part = _StubBytesPartReader("image", payload, max_chunk=300, ignore_size=True)
        with (
            mock.patch.object(routes, "_IMAGE_UPLOAD_MAX_BYTES", 200),
            mock.patch.object(stills, "import_image") as mock_import,
        ):
            resp = await routes.still_import(_StubRequest(part))
        self.assertEqual(resp.status, 413)
        self.assertFalse(part.used_unbounded_read)
        self.assertEqual(part.read_chunk_calls, 1)
        self.assertEqual(part.bytes_read, 300)
        mock_import.assert_not_called()

    async def test_empty_upload_rejected_cleanly(self):
        for handler, field_name, import_attr in (
            (routes.patch_mask_upload, "mask", "import_mask"),
            (routes.still_import, "image", "import_image"),
        ):
            with self.subTest(handler=handler.__name__):
                part = _StubBytesPartReader(field_name, b"")
                with mock.patch.object(stills, import_attr) as mock_import:
                    resp = await handler(_StubRequest(part))
                self.assertEqual(resp.status, 400)
                self.assertFalse(part.used_unbounded_read)
                mock_import.assert_not_called()
                body = json.loads(resp.text)
                self.assertFalse(body["ok"])
                self.assertIn("empty", body["error"].lower())

    async def test_helper_validates_arguments(self):
        part = _StubBytesPartReader("image", b"abc")
        with self.assertRaises(ValueError):
            await routes._read_multipart_field_bounded(part, 0)
        with self.assertRaises(ValueError):
            await routes._read_multipart_field_bounded(part, 10, chunk_size=0)

    async def test_real_aiohttp_multipart_loopback_enforces_cap(self):
        app = web.Application()
        app.router.add_post("/h3c/patches/mask-upload", routes.patch_mask_upload)
        app.router.add_post("/h3c/stills/import", routes.still_import)
        runner = web.AppRunner(app)
        await runner.setup()
        try:
            site = web.TCPSite(runner, "127.0.0.1", 0)
            await site.start()
            port = site._server.sockets[0].getsockname()[1]
            base = f"http://127.0.0.1:{port}"
            png = _make_png_bytes()
            async with aiohttp.ClientSession() as session:
                for path, field_name in (
                    ("/h3c/patches/mask-upload", "mask"),
                    ("/h3c/stills/import", "image"),
                ):
                    with self.subTest(path=path, case="valid"):
                        form = aiohttp.FormData()
                        form.add_field(field_name, png, filename="ok.png", content_type="image/png")
                        async with session.post(f"{base}{path}", data=form) as resp:
                            self.assertEqual(resp.status, 200)
                            body = await resp.json()
                            self.assertTrue(body["ok"])
                            self.assertIn("filename", body["file"])

                    with self.subTest(path=path, case="oversized"):
                        with mock.patch.object(routes, "_IMAGE_UPLOAD_MAX_BYTES", 4096):
                            form = aiohttp.FormData()
                            form.add_field(
                                field_name,
                                b"\x00" * 16384,
                                filename="huge.png",
                                content_type="image/png",
                            )
                            async with session.post(f"{base}{path}", data=form) as resp:
                                self.assertEqual(resp.status, 413)
                                body = await resp.json()
                                self.assertFalse(body["ok"])
                                self.assertIn("exceeds maximum size", body["error"])
        finally:
            await runner.cleanup()

    async def test_real_aiohttp_streamed_multipart_without_part_content_length(self):
        app = web.Application()
        app.router.add_post("/h3c/patches/mask-upload", routes.patch_mask_upload)
        app.router.add_post("/h3c/stills/import", routes.still_import)
        runner = web.AppRunner(app)
        await runner.setup()
        try:
            site = web.TCPSite(runner, "127.0.0.1", 0)
            await site.start()
            port = site._server.sockets[0].getsockname()[1]
            base = f"http://127.0.0.1:{port}"
            png = _make_png_bytes(size=(32, 32))
            cap = len(png)
            boundary = "----h3c-stream-no-content-length-boundary-9876543210"
            # Leave fewer remaining bytes than len(b"--" + boundary) after the first streamed chunk
            # so aiohttp's BodyPartReader._read_chunk_from_stream would hit AssertionError if read_chunk
            # shrunk its size argument below self._boundary_len.
            first_split = cap - 4
            self.assertGreater(first_split, 0)
            self.assertLess(cap - first_split, len(boundary) + 2)

            def _make_stream(field_name: str, payload: bytes):
                header = (
                    f"--{boundary}\r\n"
                    f'Content-Disposition: form-data; name="{field_name}"; filename="stream.png"\r\n'
                    f"Content-Type: image/png\r\n"
                    f"\r\n"
                ).encode("utf-8")
                trailer = f"\r\n--{boundary}--\r\n".encode("utf-8")

                async def _gen():
                    yield header + payload[:first_split]
                    await asyncio.sleep(0.02)
                    yield payload[first_split:] + trailer

                return _gen()

            headers = {"Content-Type": f"multipart/form-data; boundary={boundary}"}
            async with aiohttp.ClientSession() as session:
                for path, field_name in (
                    ("/h3c/patches/mask-upload", "mask"),
                    ("/h3c/stills/import", "image"),
                ):
                    with self.subTest(path=path, case="exact_cap"):
                        with mock.patch.object(routes, "_IMAGE_UPLOAD_MAX_BYTES", cap):
                            async with session.post(
                                f"{base}{path}",
                                data=_make_stream(field_name, png),
                                headers=headers,
                            ) as resp:
                                self.assertEqual(resp.status, 200)
                                body = await resp.json()
                                self.assertTrue(body["ok"])
                                self.assertIn("filename", body["file"])

                    with self.subTest(path=path, case="cap_plus_one"):
                        with mock.patch.object(routes, "_IMAGE_UPLOAD_MAX_BYTES", cap):
                            async with session.post(
                                f"{base}{path}",
                                data=_make_stream(field_name, png + b"X"),
                                headers=headers,
                            ) as resp:
                                self.assertEqual(resp.status, 413)
                                body = await resp.json()
                                self.assertFalse(body["ok"])
                                self.assertIn("exceeds maximum size", body["error"])
        finally:
            await runner.cleanup()


if __name__ == "__main__":
    unittest.main()
