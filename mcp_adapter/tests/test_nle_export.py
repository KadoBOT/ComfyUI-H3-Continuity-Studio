"""Standalone MCP adapter tests for `h3_timeline_export_nle` (offline-safe, zero ComfyUI/PyTorch imports)."""

from __future__ import annotations

import hashlib
import io
import json
import tempfile
import unittest
import zipfile
from pathlib import Path

import anyio
from pydantic import ValidationError

from h3c_mcp.server import create_server
from h3c_mcp.tools import StudioTools, Target, get_tool_definitions
from h3c_mcp.transport import StudioClient, StudioError
from tests.support import FixtureStudio


def _build_sample_zip() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("demo.fcpxml", b'<?xml version="1.0" encoding="UTF-8"?><fcpxml version="1.10"/>')
        zf.writestr("demo.otio", b'{"OTIO_SCHEMA": "Timeline.1"}')
        zf.writestr("demo.edl", b"TITLE: Demo\nFCM: NON-DROP FRAME\n")
        zf.writestr("demo.srt", b"1\n00:00:00,000 --> 00:00:01,000\nHi\n")
        zf.writestr(
            "media/manifest.json",
            json.dumps({
                "version": 1,
                "title": "Demo",
                "fps": 24,
                "width": 1280,
                "height": 720,
                "total_frames": 48,
                "bundled_media_files": 1,
            }).encode("utf-8"),
        )
        zf.writestr("media/seg_0001.mp4", b"MP4_DATA")
    return buf.getvalue()


class McpNleExportTest(unittest.TestCase):
    def setUp(self) -> None:
        self.host = FixtureStudio()
        self.addCleanup(self.host.close)
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.client = StudioClient(self.host.url, roots=[self.root])
        self.addCleanup(self.client.close)
        self.tools = StudioTools(self.client, None, self.root)
        self.native_target = Target(kind="native", project_id="p1", timeline_node="2")
        self.native_rev = {"project": 1, "snapshot": 1}
        self.managed_target = Target(kind="managed", id="m-123")
        self.managed_rev = {"project": 4}

    def test_offline_registry_annotations_and_literal_enum_validation(self) -> None:
        defs = get_tool_definitions()
        self.assertIn("h3_timeline_export_nle", defs)
        defn = defs["h3_timeline_export_nle"]
        self.assertEqual(defn.routes, ("POST /h3c/timeline/export-nle",))
        self.assertFalse(defn.annotations.read_only_hint)
        self.assertFalse(defn.annotations.destructive_hint)
        self.assertTrue(defn.annotations.idempotent_hint)
        self.assertFalse(defn.annotations.open_world_hint)

        # Offline server schema includes all 4 Literal format values
        offline_client = StudioClient("http://127.0.0.1:19999", timeout=0.2, roots=[self.root])
        self.addCleanup(offline_client.close)
        server = create_server(offline_client, state_dir=self.root)
        listed = anyio.run(server.list_tools)
        tool_obj = next(t for t in listed if t.name == "h3_timeline_export_nle")
        tool_schema = getattr(tool_obj, "input_schema", None) or getattr(tool_obj, "inputSchema", None)
        schema_str = json.dumps(tool_schema)
        for fmt in ("fcpxml", "otio", "edl", "zip"):
            self.assertIn(fmt, schema_str)

    def test_text_formats_native_and_managed_with_atomic_local_output_path(self) -> None:
        fcpxml_body = '<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE fcpxml>\n<fcpxml version="1.10"/>\n'
        sha = hashlib.sha256(fcpxml_body.encode("utf-8")).hexdigest()

        self.host.routes[("POST", "/h3c/timeline/export-nle")] = (
            200,
            {
                "ok": True,
                "format": "fcpxml",
                "filename": "p1.fcpxml",
                "mime_type": "application/xml",
                "size": len(fcpxml_body.encode("utf-8")),
                "sha256": sha,
                "summary": {"total_frames": 60, "fps": 24},
                "content": fcpxml_body,
            },
        )

        dest = self.root / "exports" / "cut.fcpxml"
        res = self.tools.h3_timeline_export_nle(
            self.native_target,
            expected_revision=self.native_rev,
            format="fcpxml",
            output_path=str(dest),
        )
        self.assertTrue(res["ok"])
        self.assertEqual(res["saved_path"], str(dest))
        self.assertEqual(dest.read_text(encoding="utf-8"), fcpxml_body)

        posted = json.loads(self.host.requests[-1]["body"].decode("utf-8"))
        self.assertEqual(posted["target"], {"kind": "native", "project_id": "p1", "timeline_node": "2"})
        self.assertEqual(posted["expected_revision"], {"project": 1, "snapshot": 1})
        self.assertEqual(posted["format"], "fcpxml")
        self.assertEqual(posted["include_media"], False)

        # Managed target with OTIO format
        otio_body = '{"OTIO_SCHEMA": "Timeline.1", "name": "Managed"}\n'
        self.host.routes[("POST", "/h3c/timeline/export-nle")] = (
            200,
            {
                "ok": True,
                "format": "otio",
                "filename": "managed.otio",
                "mime_type": "application/json",
                "size": len(otio_body),
                "sha256": hashlib.sha256(otio_body.encode("utf-8")).hexdigest(),
                "content": otio_body,
            },
        )
        m_res = self.tools.h3_timeline_export_nle(
            self.managed_target,
            expected_revision=self.managed_rev,
            format="otio",
        )
        self.assertEqual(m_res["format"], "otio")
        m_posted = json.loads(self.host.requests[-1]["body"].decode("utf-8"))
        self.assertEqual(m_posted["target"], {"kind": "managed", "id": "m-123"})
        self.assertEqual(m_posted["expected_revision"], {"project": 4})

    def test_streaming_zip_bundle_download_and_sha256_verification(self) -> None:
        zip_bytes = _build_sample_zip()
        zip_sha = hashlib.sha256(zip_bytes).hexdigest()

        self.host.routes[("POST", "/h3c/timeline/export-nle")] = (
            200,
            zip_bytes,
            {
                "Content-Type": "application/zip",
                "X-H3C-Export-Filename": "demo_nle_bundle.zip",
                "X-H3C-Export-SHA256": zip_sha,
            },
        )

        zip_dest = self.root / "bundles" / "demo_nle_bundle.zip"
        res = self.tools.h3_timeline_export_nle(
            self.native_target,
            format="zip",
            include_media=True,
            output_path=str(zip_dest),
        )
        self.assertTrue(res["ok"])
        self.assertEqual(res["format"], "zip")
        self.assertEqual(res["sha256"], zip_sha)
        self.assertEqual(res["saved_path"], str(zip_dest))
        self.assertIn("demo.fcpxml", res["archive_files"])
        self.assertIn("media/seg_0001.mp4", res["archive_files"])
        self.assertEqual(res["summary"]["bundled_media_files"], 1)
        self.assertEqual(zip_dest.read_bytes(), zip_bytes)

        # Corrupted SHA-256 header raises artifact_integrity and never overwrites/leaves corrupt file
        bad_dest = self.root / "bundles" / "corrupt.zip"
        self.host.routes[("POST", "/h3c/timeline/export-nle")] = (
            200,
            zip_bytes,
            {
                "Content-Type": "application/zip",
                "X-H3C-Export-Filename": "corrupt.zip",
                "X-H3C-Export-SHA256": "0" * 64,
            },
        )
        with self.assertRaises(StudioError) as err_ctx:
            self.tools.h3_timeline_export_nle(
                self.native_target,
                format="zip",
                output_path=str(bad_dest),
            )
        self.assertEqual(err_ctx.exception.code, "artifact_integrity")
        self.assertFalse(bad_dest.exists())

    def test_offline_guards_reject_outside_roots_and_malformed_revisions_before_network(self) -> None:
        req_before = len(self.host.requests)

        with tempfile.TemporaryDirectory() as other_tmp:
            outside = Path(other_tmp) / "escaped.fcpxml"
            with self.assertRaises(StudioError) as path_err:
                self.tools.h3_timeline_export_nle(
                    self.native_target,
                    format="fcpxml",
                    output_path=str(outside),
                )
            self.assertEqual(path_err.exception.code, "path_outside_roots")

        with self.assertRaises(StudioError) as rev_err:
            self.tools.h3_timeline_export_nle(
                self.native_target,
                expected_revision={"project": 1},  # missing snapshot key for native target
                format="edl",
            )
        self.assertEqual(rev_err.exception.code, "revision_conflict")

        with self.assertRaises(StudioError) as m_rev_err:
            self.tools.h3_timeline_export_nle(
                self.managed_target,
                expected_revision={"project": 1, "snapshot": 0},  # extra snapshot key for managed target
                format="edl",
            )
        self.assertEqual(m_rev_err.exception.code, "revision_conflict")

        self.assertEqual(len(self.host.requests), req_before)


if __name__ == "__main__":
    unittest.main()
