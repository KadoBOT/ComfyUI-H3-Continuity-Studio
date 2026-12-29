"""Host discovery, guidance reading, node schema inspection, RefMods, and audio metadata tools."""
import base64
from typing import Any
from urllib.parse import quote

from pydantic import Field

from ..transport import StudioError
from .registry import ToolGroup, studio_tool


class HostTools(ToolGroup):
    category = 'host'

    @studio_tool(
        'h3_capabilities',
        read_only=True,
        destructive=False,
        idempotent=True,
        open_world=False,
        routes=('GET /h3c/api/v1/capabilities', 'GET /h3c/agent/catalog', 'GET /h3c/story/keys'),
    )
    def h3_capabilities(self) -> dict[str, Any]:
        """Inspect host readiness, managed profiles, capability coverage, and configured LLM key hosts."""
        capabilities = self.client.json('/h3c/api/v1/capabilities')
        coverage = {}
        if self.guidance is not None:
            try:
                coverage = self.guidance.catalog().get('coverage', {})
            except StudioError:
                coverage = {}
        configured_llm_hosts: list[str] = []
        try:
            keys_resp = self.client.json('/h3c/story/keys')
            hosts = keys_resp.get('hosts')
            if isinstance(hosts, list):
                configured_llm_hosts = [str(h) for h in hosts]
        except StudioError:
            pass
        return {
            **capabilities,
            'agent_api_version': 1,
            'coverage': coverage,
            'configured_llm_hosts': configured_llm_hosts,
        }

    @studio_tool(
        'h3_read_guidance',
        read_only=True,
        destructive=False,
        idempotent=True,
        open_world=False,
        routes=('GET /h3c/agent/resource',),
    )
    def h3_read_guidance(self, uri: str = 'skill://h3-continuity-video/SKILL.md') -> dict[str, Any]:
        """Read current host skill or documentation guidance by URI (e.g. skill://..., h3c://docs/MCP.md)."""
        raw, mime = self.guidance.read(uri)
        if mime.startswith('text/') or mime == 'application/json':
            return dict(uri=uri, mime_type=mime, text=raw.decode('utf-8'))
        return dict(uri=uri, mime_type=mime, encoding='base64', data=base64.b64encode(raw).decode('ascii'))

    @studio_tool(
        'h3_inspect_nodes',
        read_only=True,
        destructive=False,
        idempotent=True,
        open_world=False,
        routes=('GET /object_info',),
    )
    def h3_inspect_nodes(
        self,
        node: str | None = None,
        prefix: str | None = 'H3C_',
        search: str | None = None,
        names_only: bool = True,
        limit: int = Field(50, ge=1, le=200),
        cursor: str | None = None,
    ) -> dict[str, Any]:
        """Inspect ComfyUI node schemas safely with filtering and pagination. Pass `node` for one full schema."""
        if node:
            data = self.client.json('/object_info/' + quote(node, safe=''))
            return dict(node=node, schema=data.get(node, data))
        offset = 0
        if cursor is not None:
            try:
                offset = int(cursor)
            except ValueError as error:
                raise StudioError('Invalid pagination cursor.', code='invalid_arguments') from error
            if offset < 0:
                raise StudioError('Pagination cursor must be non-negative.', code='invalid_arguments')
        all_nodes = self.client.json('/object_info')
        names = sorted(all_nodes.keys())
        if prefix:
            names = [n for n in names if n.startswith(prefix)]
        if search:
            needle = search.lower()
            names = [n for n in names if needle in n.lower()]
        total = len(names)
        page = names[offset:offset + limit]
        next_cursor = str(offset + limit) if offset + limit < total else None
        if names_only:
            return dict(nodes=page, total=total, next_cursor=next_cursor)
        return dict(nodes={n: all_nodes[n] for n in page}, total=total, next_cursor=next_cursor)

    @studio_tool(
        'h3_list_refmods',
        read_only=True,
        destructive=False,
        idempotent=True,
        open_world=False,
        routes=('GET /h3c/refmods',),
    )
    def h3_list_refmods(self) -> dict[str, Any]:
        """List installed H3 RefMod entries available on the Studio host."""
        return self.client.json('/h3c/refmods')

    @studio_tool(
        'h3_list_loras',
        read_only=True,
        destructive=False,
        idempotent=True,
        open_world=False,
        routes=('GET /h3c/loras',),
    )
    def h3_list_loras(self) -> dict[str, Any]:
        """List installed LoRA files under models/loras and H3 continuity weight manifest status (`continuity_weights`)."""
        return self.client.json('/h3c/loras')

    @studio_tool(
        'h3_inspect_audio',
        read_only=True,
        destructive=False,
        idempotent=True,
        open_world=False,
        routes=('POST /h3c/audio/info',),
    )
    def h3_inspect_audio(self, file: dict[str, Any]) -> dict[str, Any]:
        """Inspect sample rate, duration, and channels of a host audio file descriptor."""
        if not isinstance(file, dict) or not file:
            raise StudioError('Provide a ComfyUI audio file descriptor object.', code='invalid_arguments')
        return self.post('/h3c/audio/info', {'file': file})
