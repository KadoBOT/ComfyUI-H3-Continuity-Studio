"""Tests for MCP color grading and 3D LUT tools."""
from __future__ import annotations

import types
import unittest

from h3c_mcp.tools.media import MediaTools


class _StubClient:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str, dict | None]] = []

    def json(self, path: str, *, method: str = "GET", body: dict | None = None, **_kwargs):
        self.calls.append((method, path, body))
        if path == "/h3c/api/v1/luts":
            return {"luts": [{"name": "film.cube", "title": "Film", "kind": "3D", "size": 33}]}
        if path.endswith("/look-lut"):
            return {"ok": True, "look_lut": body}
        return {"ok": True, "color_grade": body}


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


if __name__ == "__main__":
    unittest.main()
