"""Project Media Pool tools: list/search/filter project assets, manage nested bins, and index/move/remove assets."""
from typing import Any, Literal
from urllib.parse import quote, urlencode

from ..transport import StudioError
from .registry import ToolGroup, studio_tool


class MediaPoolTools(ToolGroup):
    category = 'library'

    @studio_tool(
        'h3_media_pool_list',
        read_only=True,
        destructive=False,
        idempotent=True,
        open_world=False,
        routes=('GET /h3c/projects/{id}/media-pool',),
    )
    def h3_media_pool_list(
        self,
        project_id: str,
        q: str = '',
        kind: Literal['all', 'video', 'audio', 'still', 'cast', 'unused'] = 'all',
        bin_id: str = '',
        unused_only: bool = False,
        sync: bool = True,
    ) -> dict[str, Any]:
        """List a project's Media Pool bins and unified assets (imported video, audio, stills, linked Cast) with search, type/bin filters, and live timeline usage counts."""
        pid = project_id.strip()
        if not pid:
            raise StudioError('project_id must be non-empty.', code='invalid_arguments')
        params: dict[str, str] = {'kind': kind, 'sync': '1' if sync else '0'}
        if q:
            params['q'] = q
        if bin_id.strip():
            params['bin_id'] = bin_id.strip()
        if unused_only:
            params['unused_only'] = '1'
        return self.client.json('/h3c/projects/' + quote(pid, safe='') + '/media-pool?' + urlencode(params))

    @studio_tool(
        'h3_media_pool_bins',
        read_only=False,
        destructive=True,
        idempotent=False,
        open_world=False,
        routes=('POST /h3c/projects/{id}/media-pool/bins',),
    )
    def h3_media_pool_bins(
        self,
        project_id: str,
        action: Literal['create', 'rename', 'nest', 'delete'],
        bin_id: str = '',
        name: str = '',
        new_name: str = '',
        parent_id: str | None = None,
    ) -> dict[str, Any]:
        """Create, rename, nest, or delete a project Media Pool bin ('Master' is protected; deleting a bin moves its child assets to 'Master' without deleting media on disk)."""
        pid = project_id.strip()
        if not pid:
            raise StudioError('project_id must be non-empty.', code='invalid_arguments')
        if action == 'create' and not name.strip():
            raise StudioError('Creating a bin requires a non-empty name.', code='invalid_arguments')
        if action in ('rename', 'nest', 'delete') and not bin_id.strip():
            raise StudioError(f'Action {action!r} requires a non-empty bin_id.', code='invalid_arguments')
        if action == 'rename' and not new_name.strip():
            raise StudioError('Renaming a bin requires a non-empty new_name.', code='invalid_arguments')
        body: dict[str, Any] = {'action': action}
        if bin_id.strip():
            body['bin_id'] = bin_id.strip()
        if name.strip():
            body['name'] = name.strip()
        if new_name.strip():
            body['new_name'] = new_name.strip()
        if parent_id is not None:
            body['parent_id'] = parent_id.strip() or None
        return self.post('/h3c/projects/' + quote(pid, safe='') + '/media-pool/bins', body)

    @studio_tool(
        'h3_media_pool_assets',
        read_only=False,
        destructive=True,
        idempotent=False,
        open_world=False,
        routes=(
            'POST /h3c/projects/{id}/media-pool/assets',
            'POST /h3c/projects/{id}/media-pool/assets/move',
            'DELETE /h3c/projects/{id}/media-pool/assets/{asset_id}',
        ),
    )
    def h3_media_pool_assets(
        self,
        project_id: str,
        action: Literal['index', 'sync', 'move', 'remove'],
        bin_id: str = '',
        asset_ids: list[str] | None = None,
        asset_id: str = '',
        assets: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Index staged assets into a bin, sync timeline/Cast media, move assets between bins, or remove an asset entry from the project Media Pool."""
        pid = project_id.strip()
        if not pid:
            raise StudioError('project_id must be non-empty.', code='invalid_arguments')
        base = '/h3c/projects/' + quote(pid, safe='') + '/media-pool/assets'
        if action == 'index':
            if not assets:
                raise StudioError('Indexing requires a non-empty assets list.', code='invalid_arguments')
            body: dict[str, Any] = {'assets': assets, 'sync': False}
            if bin_id.strip():
                body['bin_id'] = bin_id.strip()
            return self.post(base, body)
        if action == 'sync':
            return self.post(base, {'sync': True})
        if action == 'move':
            cleaned = [aid.strip() for aid in (asset_ids or []) if isinstance(aid, str) and aid.strip()]
            if not cleaned:
                raise StudioError('Moving assets requires at least one non-empty asset_id.', code='invalid_arguments')
            if not bin_id.strip():
                raise StudioError('Moving assets requires a non-empty target bin_id.', code='invalid_arguments')
            return self.post(base + '/move', {'asset_ids': cleaned, 'bin_id': bin_id.strip()})
        aid = asset_id.strip()
        if not aid:
            raise StudioError('Removing an asset requires a non-empty asset_id.', code='invalid_arguments')
        return self.client.json(base + '/' + quote(aid, safe=''), method='DELETE')
