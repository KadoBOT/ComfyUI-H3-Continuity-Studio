"""NLE timeline interchange export tool (`fcpxml`, `otio`, `edl`, `zip`)."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import tempfile
import zipfile
from pathlib import Path
from typing import Any, Literal

import httpx2
from pydantic import StrictInt

from ..context import Target, managed_revision
from ..transport import MAX_JSON, StudioError, encoded, parse
from .registry import ToolGroup, studio_tool


def _validate_target_revision(target: Target, expected_revision: dict[str, StrictInt] | None) -> None:
    if expected_revision is None:
        return
    if target.kind == "managed":
        managed_revision(expected_revision)
        return
    if (
        not isinstance(expected_revision, dict)
        or set(expected_revision.keys()) != {"project", "snapshot"}
        or any(type(v) is not int for v in expected_revision.values())
    ):
        raise StudioError(
            "Native expected_revision must be {'project': int, 'snapshot': int}.",
            code="revision_conflict",
        )


def _atomic_write_bytes(destination: Path, raw: bytes) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(dir=destination.parent, suffix=".nle_export")
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, destination)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


class NleExportTools(ToolGroup):
    category = "timeline"

    @studio_tool(
        "h3_timeline_export_nle",
        read_only=False,
        destructive=False,
        idempotent=True,
        open_world=False,
        routes=("POST /h3c/timeline/export-nle",),
    )
    def h3_timeline_export_nle(
        self,
        target: Target,
        expected_revision: dict[str, StrictInt] | None = None,
        format: Literal["fcpxml", "otio", "edl", "zip"] = "fcpxml",
        include_media: bool = False,
        output_path: str | None = None,
    ) -> dict[str, Any]:
        """Export a native or managed timeline into FCPXML 1.10 (`fcpxml`), OpenTimelineIO `Timeline.1` (`otio`), CMX 3600 EDL (`edl`), or a portable NLE bundle (`zip`), optionally saving into an allowed local `output_path`."""
        _validate_target_revision(target, expected_revision)

        dest: Path | None = None
        if output_path is not None:
            if not output_path.strip():
                raise StudioError("output_path must be non-empty when specified.", code="invalid_arguments")
            dest = self.client.local_path(output_path)

        payload: dict[str, Any] = {
            "target": target.wire(),
            "format": format,
            "include_media": bool(include_media),
        }
        if expected_revision is not None:
            payload["expected_revision"] = expected_revision

        if dest is not None and format == "zip":
            return self._stream_zip_to_path(payload, dest, target)

        result = self.post("/h3c/timeline/export-nle", payload, timeout=self.client.long_timeout)
        if dest is not None:
            if format == "zip":
                b64 = result.get("content_base64")
                if not isinstance(b64, str):
                    raise StudioError("ZIP export response lacked binary payload.", code="invalid_response")
                raw = base64.b64decode(b64.encode("ascii"))
            else:
                content = result.get("content")
                if not isinstance(content, str):
                    raise StudioError("NLE export response lacked text content.", code="invalid_response")
                raw = content.encode("utf-8")
            expected_sha = result.get("sha256")
            if isinstance(expected_sha, str) and hashlib.sha256(raw).hexdigest() != expected_sha:
                raise StudioError("Exported NLE content hash mismatch.", code="artifact_integrity")
            _atomic_write_bytes(dest, raw)
            result = {**result, "saved_path": str(dest)}
        return result

    def _stream_zip_to_path(self, payload: dict[str, Any], destination: Path, target: Target) -> dict[str, Any]:
        url = self.client._url("/h3c/timeline/export-nle")
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/zip, application/json",
        }
        body_bytes = encoded({**payload, "download": True})
        destination.parent.mkdir(parents=True, exist_ok=True)
        fd, temporary = tempfile.mkstemp(dir=destination.parent, suffix=".nle_zip")
        hasher = hashlib.sha256()
        count = 0
        content_type = ""
        header_filename = ""
        header_sha = ""
        try:
            with os.fdopen(fd, "wb") as stream:
                try:
                    with self.client.http.stream(
                        "POST",
                        url,
                        content=body_bytes,
                        headers=headers,
                        timeout=self.client.long_timeout,
                    ) as response:
                        if not 200 <= response.status_code < 300:
                            chunks, err_count = [], 0
                            for chunk in response.iter_bytes():
                                err_count += len(chunk)
                                if err_count > MAX_JSON:
                                    raise StudioError("Studio response exceeds the adapter limit.", code="response_too_large")
                                chunks.append(chunk)
                            self.client._error(response.status_code, b"".join(chunks))

                        for k, v in response.headers.items():
                            kl = k.lower()
                            if kl == "content-type":
                                content_type = v.split(";", 1)[0].strip().lower()
                            elif kl == "x-h3c-export-filename":
                                header_filename = v.strip()
                            elif kl == "x-h3c-export-sha256":
                                header_sha = v.strip().lower()

                        if content_type == "application/json":
                            chunks = []
                            for chunk in response.iter_bytes():
                                count += len(chunk)
                                if count > MAX_JSON:
                                    raise StudioError("Studio response exceeds the adapter limit.", code="response_too_large")
                                chunks.append(chunk)
                            raw_json = b"".join(chunks)
                            self.client._error(response.status_code, raw_json)
                            parsed = parse(raw_json)
                            if not isinstance(parsed, dict):
                                raise StudioError("Studio returned invalid JSON.", code="invalid_response")
                            b64 = parsed.get("content_base64")
                            if not isinstance(b64, str):
                                raise StudioError("ZIP export response lacked binary payload.", code="invalid_response")
                            zip_bytes = base64.b64decode(b64.encode("ascii"))
                            exp_sha = parsed.get("sha256")
                            if isinstance(exp_sha, str) and hashlib.sha256(zip_bytes).hexdigest() != exp_sha:
                                raise StudioError("Exported ZIP hash mismatch.", code="artifact_integrity")
                            stream.write(zip_bytes)
                            stream.flush()
                            os.fsync(stream.fileno())
                        else:
                            for chunk in response.iter_bytes():
                                count += len(chunk)
                                hasher.update(chunk)
                                stream.write(chunk)
                            stream.flush()
                            os.fsync(stream.fileno())
                except httpx2.HTTPError as error:
                    raise StudioError(
                        f"Studio connection failed at {self.client.base_url}; retain any request key and job receipt.",
                        code="connection_error",
                    ) from error

            if content_type == "application/json":
                os.replace(temporary, destination)
                out = dict(parsed)
                out.pop("content_base64", None)
                out["saved_path"] = str(destination)
                return out

            actual_sha = hasher.hexdigest()
            if header_sha and actual_sha != header_sha:
                raise StudioError("Downloaded NLE ZIP failed SHA-256 verification.", code="artifact_integrity")

            archive_files: list[str] = []
            summary: dict[str, Any] = {}
            try:
                with zipfile.ZipFile(temporary, "r") as zf:
                    archive_files = list(zf.namelist())
                    if "media/manifest.json" in archive_files:
                        manifest_obj = json.loads(zf.read("media/manifest.json").decode("utf-8"))
                        summary = {
                            "title": manifest_obj.get("title"),
                            "fps": manifest_obj.get("fps"),
                            "width": manifest_obj.get("width"),
                            "height": manifest_obj.get("height"),
                            "total_frames": manifest_obj.get("total_frames"),
                            "bundled_media_files": manifest_obj.get("bundled_media_files", 0),
                        }
            except (zipfile.BadZipFile, ValueError, KeyError) as error:
                raise StudioError(f"Downloaded NLE archive is invalid: {error}", code="artifact_integrity") from error

            os.replace(temporary, destination)
            return {
                "ok": True,
                "format": "zip",
                "filename": header_filename or destination.name,
                "mime_type": "application/zip",
                "size": count,
                "sha256": actual_sha,
                "archive_files": archive_files,
                "summary": summary,
                "saved_path": str(destination),
                "target": target.wire(),
            }
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)
