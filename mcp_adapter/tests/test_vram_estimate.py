"""Unit tests for the read-only h3_vram_estimate MCP tool."""

from __future__ import annotations

import unittest

from h3c_mcp.tools import StudioTools, get_tool_definitions


class _StubClient:
    def __init__(self, response):
        self.response = response
        self.calls = []
        self.long_timeout = 180.0

    def json(self, path, *, method="GET", body=None, **kwargs):
        self.calls.append({"method": method, "path": path, "body": body})
        return self.response


class VramEstimateToolTest(unittest.TestCase):
    def test_tool_is_registered_read_only_and_posts_to_vram_estimate(self):
        defs = get_tool_definitions()
        self.assertIn("h3_vram_estimate", defs)
        defn = defs["h3_vram_estimate"]
        self.assertTrue(defn.annotations.read_only_hint)
        self.assertFalse(defn.annotations.destructive_hint)
        self.assertTrue(defn.annotations.idempotent_hint)
        self.assertIn("POST /h3c/timeline/vram/estimate", defn.routes)

        expected = {
            "ok": True,
            "telemetry_available": True,
            "free_vram_bytes": 16 * (1024 ** 3),
            "total_vram_bytes": 24 * (1024 ** 3),
            "risk": "safe",
            "local_llm_resident": False,
        }
        client = _StubClient(expected)
        tools = StudioTools(client, None)
        res = tools.h3_vram_estimate(
            prompt={"1": {"class_type": "H3C_Timeline", "inputs": {}}},
            workload={"step_count": 2, "total_frames": 90},
            timing={"ms_per_step": 1200, "steps_per_clip": 20},
        )
        self.assertEqual(res, expected)
        self.assertEqual(len(client.calls), 1)
        self.assertEqual(client.calls[0]["method"], "POST")
        self.assertEqual(client.calls[0]["path"], "/h3c/timeline/vram/estimate")
        self.assertEqual(client.calls[0]["body"]["workload"]["step_count"], 2)


if __name__ == "__main__":
    unittest.main()
