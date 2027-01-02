"""MCP adapter unit tests for h3_generations_history."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from h3c_mcp.tools import StudioTools
from h3c_mcp.transport import StudioClient
from tests.support import FixtureStudio


class GenerationHistoryToolTest(unittest.TestCase):
    def setUp(self):
        self.host = FixtureStudio()
        self.addCleanup(self.host.close)
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.client = StudioClient(self.host.url, roots=[self.root])
        self.addCleanup(self.client.close)
        self.tools = StudioTools(self.client, None, self.root)

    def test_h3_generations_history_forwards_filters_and_pagination(self):
        payload = {
            "ok": True,
            "items": [
                {
                    "id": "neon::2026-06-01T10:00:00",
                    "sequence": "neon",
                    "project_id": "p1",
                    "box_id": "box_a",
                    "created": "2026-06-01T10:00:00",
                    "description": "Neon rain alley",
                    "seed": 42,
                    "rating": 5,
                    "tag": "hero",
                }
            ],
            "next_cursor": "abc123",
            "total": 10,
        }
        expected_path = (
            "/h3c/timeline/generations/history"
            "?limit=20&q=neon+rain&project_id=p1&sequence=neon&box_id=box_a"
            "&min_rating=4&model=minimax&cursor=prev_cur"
        )
        self.host.routes[("GET", expected_path)] = (200, payload)

        res = self.tools.h3_generations_history(
            q="neon rain",
            project_id="p1",
            sequence="neon",
            box_id="box_a",
            min_rating=4,
            model="minimax",
            limit=20,
            cursor="prev_cur",
        )
        self.assertTrue(res["ok"])
        self.assertEqual(res["total"], 10)
        self.assertEqual(res["next_cursor"], "abc123")
        self.assertEqual(res["items"][0]["description"], "Neon rain alley")

        recorded = self.host.requests[-1]
        self.assertEqual(recorded["method"], "GET")
        parsed = urlparse(recorded["path"])
        self.assertEqual(parsed.path, "/h3c/timeline/generations/history")
        qs = parse_qs(parsed.query)
        self.assertEqual(qs["q"], ["neon rain"])
        self.assertEqual(qs["min_rating"], ["4"])
        self.assertEqual(qs["limit"], ["20"])


if __name__ == "__main__":
    unittest.main()
