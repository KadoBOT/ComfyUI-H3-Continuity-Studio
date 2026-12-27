"""Media upload, external video import, clip frame extraction, verified download, and multimodal image viewing."""
import base64
import json
from typing import Any, Literal
from urllib.parse import quote, urlencode

from mcp_types import CallToolResult, ImageContent, TextContent
from pydantic import Field, StrictInt

from ..context import PREFIX, Target, parse_json_object, parse_uint64_seed
from ..transport import MAX_IMAGE_BYTES, StudioError
from .registry import ToolGroup, studio_tool


def _detect_image_mime(raw: bytes, header_mime: str = '') -> str:
    if raw.startswith(b'\x89PNG\r\n\x1a\n'):
        return 'image/png'
    if raw.startswith(b'\xff\xd8\xff'):
        return 'image/jpeg'
    if len(raw) >= 12 and raw[:4] == b'RIFF' and raw[8:12] == b'WEBP':
        return 'image/webp'
    if raw.startswith((b'GIF87a', b'GIF89a')):
        return 'image/gif'
    if raw.startswith(b'BM'):
        return 'image/bmp'
    if header_mime.startswith('image/'):
        return header_mime
    raise StudioError('Fetched resource is not a supported image format.', code='invalid_media')


class MediaTools(ToolGroup):
    category = 'media'

    @studio_tool(
        'h3_upload_media',
        read_only=False,
        destructive=False,
        idempotent=False,
        open_world=False,
        routes=('POST /h3c/api/v1/assets', 'POST /h3c/stills/import', 'POST /h3c/patches/mask-upload', 'POST /upload/image'),
    )
    def h3_upload_media(
        self,
        path: str,
        kind: Literal['picture', 'guide', 'audio', 'video', 'whisper', 'still', 'mask'],
        scope: Literal['managed', 'native'] = 'native',
        subfolder: str = '',
        overwrite: bool = True,
    ) -> dict[str, Any]:
        """Upload local media bytes to managed Timeline API assets, native still/mask importers, or ComfyUI /upload/image."""
        if scope == 'managed':
            if kind in ('still', 'mask'):
                raise StudioError("Use kind='picture' or kind='guide' when uploading to managed scope.", code='invalid_arguments')
            return self.client.upload(path, kind)
        if kind == 'still':
            return self.client.import_still(path)
        if kind == 'mask':
            return self.client.upload_patch_mask(path)
        if kind == 'video':
            raise StudioError('Use h3_import_video to import external videos onto a native timeline.', code='invalid_arguments')
        return self.client.upload_comfy_image(path, subfolder=subfolder, overwrite=overwrite)

    @studio_tool(
        'h3_import_video',
        read_only=False,
        destructive=False,
        idempotent=False,
        open_world=False,
        routes=('POST /h3c/timeline/import-video',),
    )
    def h3_import_video(
        self,
        path: str,
        target: Target,
        expected_revision: dict[str, StrictInt],
        box_id: str,
        seed: int | str = 0,
        filename: str | None = None,
        add_to_timeline: bool = False,
        relink: bool = False,
    ) -> dict[str, Any]:
        """Stream-ingest a local external video onto a native sequence (CPU-only), optionally adding/relinking the clip on the timeline."""
        if target.kind != 'native':
            raise StudioError('External video import requires a native target.', code='unsupported_target_operation')
        parsed_seed = parse_uint64_seed(seed)
        context = self.ctx.context(target, expected_revision, 'saved')
        ingested = self.client.import_video(
            path,
            sequence=context['name'],
            box_id=box_id,
            seed=parsed_seed,
            filename=filename,
        )
        if not add_to_timeline and not relink:
            return ingested

        view = self.post('/h3c/agent/projects/read', {'target': target.wire()})
        doc = parse_json_object(view['document_json'])
        tl = doc.setdefault('timeline', {'version': 1, 'boxes': []})
        boxes = tl.setdefault('boxes', [])
        entry = ingested.get('entry') or {}
        frames = int(entry.get('played_frames') or entry.get('frames') or 22)
        import_name = str(entry.get('import_name') or filename or path.rsplit('/', 1)[-1].rsplit('\\', 1)[-1])
        existing = next((b for b in boxes if isinstance(b, dict) and b.get('id') == box_id), None)
        if existing is not None:
            existing['imported'] = True
            existing['import_name'] = import_name
            existing['frames'] = frames
        elif add_to_timeline:
            boxes.append({
                'id': box_id,
                'frames': frames,
                'seed': parsed_seed,
                'prompt': '',
                'cut': True,
                'imported': True,
                'import_name': import_name,
            })
        else:
            raise StudioError(f'Box {box_id!r} not found to relink; pass add_to_timeline=True to create it.', code='invalid_arguments')
        reqs = tl.setdefault('requires', [])
        if 'imported-videos-1' not in reqs:
            reqs.append('imported-videos-1')
        saved = self.post(
            '/h3c/agent/projects/save',
            dict(target=target.wire(), expected_revision=expected_revision, document=doc),
        )
        return {**ingested, 'saved_project': saved}

    @studio_tool(
        'h3_extract_frame',
        read_only=False,
        destructive=False,
        idempotent=True,
        open_world=False,
        routes=('POST /h3c/patches/extract-frame',),
    )
    def h3_extract_frame(
        self,
        target: Target,
        expected_revision: dict[str, StrictInt],
        box: str,
        frame: StrictInt = Field(ge=0),
    ) -> dict[str, Any]:
        """Extract a clip-local 24fps frame from a native clip's active take as a reusable PNG image descriptor."""
        _, body = self.ctx.domain(target, expected_revision, {'box': box, 'frame': frame})
        return self.post('/h3c/patches/extract-frame', body)

    @studio_tool(
        'h3_download_media',
        read_only=False,
        destructive=False,
        idempotent=True,
        open_world=False,
        routes=(
            'GET /h3c/api/v1/artifacts/{artifact_id}',
            'GET /h3c/api/v1/artifacts/{artifact_id}/download',
            'GET /h3c/api/v1/assets/{asset_id}',
            'GET /view',
        ),
    )
    def h3_download_media(
        self,
        destination: str,
        artifact_id: str | None = None,
        asset_id: str | None = None,
        filename: str | None = None,
        subfolder: str = '',
        file_type: Literal['output', 'input', 'temp'] = 'output',
    ) -> dict[str, Any]:
        """Download a managed artifact (hash/size verified), managed asset, or native ComfyUI /view file into an allowed local path."""
        choices = sum(x is not None for x in (artifact_id, asset_id, filename))
        if choices != 1:
            raise StudioError('Specify exactly one of artifact_id, asset_id, or filename.', code='invalid_arguments')
        self.client.local_path(destination)
        if artifact_id is not None:
            descriptor = self.client.json(PREFIX + '/artifacts/' + quote(artifact_id, safe=''))
            return self.client.download(descriptor, destination)
        if asset_id is not None:
            return self.client.download_raw(PREFIX + '/assets/' + quote(asset_id, safe='') + '?download=1', destination)
        query = urlencode({'filename': filename, 'subfolder': subfolder, 'type': file_type})
        return self.client.download_raw('/view?' + query, destination)

    @studio_tool(
        'h3_view_image',
        read_only=True,
        destructive=False,
        idempotent=True,
        open_world=False,
        structured_output=False,
        routes=(
            'GET /view',
            'GET /h3c/refmods/thumbnail',
            'GET /h3c/api/v1/artifacts/{artifact_id}',
            'GET /h3c/api/v1/artifacts/{artifact_id}/download',
            'GET /h3c/api/v1/assets/{asset_id}',
        ),
    )
    def h3_view_image(
        self,
        filename: str | None = None,
        subfolder: str = '',
        file_type: Literal['output', 'input', 'temp'] = 'output',
        refmod_name: str | None = None,
        artifact_id: str | None = None,
        asset_id: str | None = None,
    ) -> CallToolResult:
        """Fetch an image from ComfyUI /view, RefMod thumbnail, or managed asset/artifact and return MCP ImageContent + metadata."""
        choices = sum(x is not None for x in (filename, refmod_name, artifact_id, asset_id))
        if choices != 1:
            raise StudioError('Specify exactly one of filename, refmod_name, artifact_id, or asset_id.', code='invalid_arguments')
        if refmod_name is not None:
            path = '/h3c/refmods/thumbnail?' + urlencode({'name': refmod_name})
            source = {'kind': 'refmod_thumbnail', 'name': refmod_name}
        elif artifact_id is not None:
            descriptor = self.client.json(PREFIX + '/artifacts/' + quote(artifact_id, safe=''))
            path = descriptor.get('download_url') or (PREFIX + '/artifacts/' + quote(artifact_id, safe='') + '/download')
            source = {'kind': 'artifact', 'artifact_id': artifact_id}
        elif asset_id is not None:
            path = PREFIX + '/assets/' + quote(asset_id, safe='') + '?download=1'
            source = {'kind': 'asset', 'asset_id': asset_id}
        else:
            path = '/view?' + urlencode({'filename': filename, 'subfolder': subfolder, 'type': file_type})
            source = {'kind': 'view', 'filename': filename, 'subfolder': subfolder, 'type': file_type}

        raw, header_mime = self.client.fetch_bytes(path, max_bytes=MAX_IMAGE_BYTES)
        mime = _detect_image_mime(raw, header_mime)
        meta = {'source': source, 'mime_type': mime, 'size': len(raw)}
        b64 = base64.b64encode(raw).decode('ascii')
        return CallToolResult(
            content=[
                TextContent(type='text', text=json.dumps(meta)),
                ImageContent(type='image', data=b64, mimeType=mime),
            ],
            structured_content=meta,
        )
