"""Tests for MCP color grading and 3D LUT tools."""
from __future__ import annotations

import types
import unittest

from h3c_mcp.tools.media import MediaTools


class _StubClient:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str, dict | None]] = []
        self.uploaded_luts: list[str] = []

    def json(self, path: str, *, method: str = "GET", body: dict | None = None, **_kwargs):
        self.calls.append((method, path, body))
        if path == "/h3c/api/v1/luts":
            return {"luts": [{"name": "film.cube", "title": "Film", "kind": "3D", "size": 33}]}
        if path.endswith("/look-lut"):
            return {"ok": True, "look_lut": body}
        return {"ok": True, "color_grade": body}

    def upload_lut(self, path: str):
        self.uploaded_luts.append(path)
        return {"api_version": 1, "lut": {"name": "film.cube", "title": "Film", "kind": "3D", "size": 33}}


def _make_tools():
    client = _StubClient()
    services = types.SimpleNamespace(
        client=client,
        guidance=None,
        ctx=None,
        workflows=None,
        resolver=None,
        store=None,
        config=types.SimpleNamespace(),
    )
    return MediaTools(services), client


class TestMcpColorGradingTools(unittest.TestCase):
    def test_h3_list_luts_calls_api(self):
        tools, client = _make_tools()
        res = tools.h3_list_luts()
        self.assertEqual(res["luts"][0]["name"], "film.cube")
        self.assertEqual(client.calls[0][1], "/h3c/api/v1/luts")

    def test_h3_upload_media_lut_calls_api_and_declares_route(self):
        tools, client = _make_tools()
        meta = getattr(MediaTools.h3_upload_media, "_h3c_tool_meta", None)
        self.assertIsNotNone(meta)
        self.assertIn("POST /h3c/api/v1/luts", meta["routes"])
        res = tools.h3_upload_media(path="/tmp/film.cube", kind="lut")
        self.assertEqual(res["lut"]["name"], "film.cube")
        self.assertEqual(client.uploaded_luts, ["/tmp/film.cube"])

    def test_h3_set_color_grade_managed_clip_and_look_lut(self):
        tools, client = _make_tools()
        target = types.SimpleNamespace(kind="managed", project_id="proj-1")
        clip_res = tools.h3_set_color_grade(
            target=target,
            expected_revision={"revision": 1},
            scope="clip",
            clip_id="clip-1",
            exposure=0.5,
            contrast=1.1,
            lut_name="film.cube",
            lut_intensity=0.8,
        )
        self.assertTrue(clip_res["ok"])
        self.assertEqual(client.calls[0][0], "PUT")
        self.assertEqual(client.calls[0][1], "/h3c/api/v1/projects/proj-1/clips/clip-1/color-grade")
        self.assertEqual(client.calls[0][2]["color_grade"]["exposure"], 0.5)

        look_res = tools.h3_set_color_grade(
            target=target,
            expected_revision={"revision": 2},
            scope="sequence",
            lut_name="film.cube",
            lut_intensity=0.6,
            enabled=True,
        )
        self.assertTrue(look_res["ok"])
        self.assertEqual(client.calls[1][0], "PUT")
        self.assertEqual(client.calls[1][1], "/h3c/api/v1/projects/proj-1/look-lut")

        # Updating only lut_intensity on managed sequence must NOT send reset=True or wipe lut_name
        look_patch_res = tools.h3_set_color_grade(
            target=target,
            expected_revision={"revision": 3},
            scope="sequence",
            lut_intensity=0.35,
        )
        self.assertTrue(look_patch_res["ok"])
        self.assertEqual(client.calls[2][2]["reset"], False)
        self.assertEqual(client.calls[2][2]["look_lut"], {"lut_intensity": 0.35})

    def test_h3_set_color_grade_native_partial_sequence_and_routes(self):
        tools, client = _make_tools()
        meta = getattr(MediaTools.h3_set_color_grade, "_h3c_tool_meta", None)
        self.assertIsNotNone(meta)
        self.assertIn("POST /h3c/agent/projects/read", meta["routes"])
        self.assertIn("POST /h3c/agent/projects/save", meta["routes"])

        import json
        saved_docs = []

        def _fake_post(path, payload):
            if path == "/h3c/agent/projects/read":
                return {
                    "document_json": json.dumps({
                        "timeline": {
                            "version": 1,
                            "boxes": [{"id": "c1", "frames": 39, "prompt": "Shot"}],
                            "look_lut": {"lut_name": "film.cube", "lut_intensity": 0.8, "enabled": True},
                        }
                    })
                }
            saved_docs.append(payload["document"])
            return {"ok": True}

        tools.post = _fake_post
        native_target = types.SimpleNamespace(kind="native", wire=lambda: {"kind": "native", "workflow": "wf"})
        tools.h3_set_color_grade(
            target=native_target,
            expected_revision={"revision": 1},
            scope="sequence",
            lut_intensity=0.4,
        )
        self.assertEqual(saved_docs[0]["timeline"]["look_lut"]["lut_name"], "film.cube")
        self.assertAlmostEqual(saved_docs[0]["timeline"]["look_lut"]["lut_intensity"], 0.4)
        self.assertEqual(saved_docs[0]["timeline"]["look_lut"]["enabled"], True)


if __name__ == "__main__":
    unittest.main()
