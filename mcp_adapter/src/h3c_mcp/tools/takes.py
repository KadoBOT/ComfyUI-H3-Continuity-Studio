"""Take listing, switching, clearing, rating, and safe preview/apply deletion."""
from typing import Any, Literal
from urllib.parse import urlencode

from pydantic import Field, StrictInt

from ..context import Target, managed_project_path, managed_revision
from ..transport import StudioError
from .registry import ToolGroup, studio_tool


class TakesTools(ToolGroup):
    category = 'takes'

    @studio_tool(
        'h3_takes_list',
        read_only=True,
        destructive=False,
        idempotent=True,
        open_world=False,
        routes=('GET /h3c/api/v1/projects/{project_id}/takes', 'POST /h3c/timeline/takes'),
    )
    def h3_takes_list(
        self,
        target: Target,
        box: str | None = None,
        patch: str | None = None,
        expected_revision: dict[str, StrictInt] | None = None,
    ) -> dict[str, Any]:
        """List saved takes and active take compatibility for a box, bridge, or patch."""
        if target.kind == 'managed':
            params = {'box': box} if box is not None else {}
            suffix = '/takes' + (('?' + urlencode(params)) if params else '')
            return self.client.json(managed_project_path(target, suffix))
        payload: dict[str, Any] = {}
        if box is not None:
            payload['box'] = box
        if patch is not None:
            payload['patch'] = patch
        _, body = self.ctx.domain(target, expected_revision, payload)
        return self.post('/h3c/timeline/takes', body)

    @studio_tool(
        'h3_takes_use',
        read_only=False,
        destructive=False,
        idempotent=True,
        open_world=False,
        routes=('POST /h3c/api/v1/projects/{project_id}/takes/use', 'POST /h3c/timeline/takes/use'),
    )
    def h3_takes_use(
        self,
        target: Target,
        expected_revision: dict[str, StrictInt],
        box: str | None = None,
        take: str | None = None,
        take_id: str | None = None,
        kind: Literal['box', 'bridge'] = 'box',
        bridge: bool = False,
        patch: str | None = None,
    ) -> dict[str, Any]:
        """Switch the active take for a box, bridge, or patch under the current project revision."""
        if target.kind == 'managed':
            if not take_id or not box:
                raise StudioError('Managed take switching requires take_id and box.', code='invalid_arguments')
            return self.post(
                managed_project_path(target, '/takes/use'),
                dict(take_id=take_id, box=box, kind=kind, expected_revision=managed_revision(expected_revision)),
            )
        if not take:
            raise StudioError('Native take switching requires a listed take folder path.', code='invalid_arguments')
        payload: dict[str, Any] = {'take': take}
        if box is not None:
            payload['box'] = box
        if bridge:
            payload['bridge'] = True
        if patch is not None:
            payload['patch'] = patch
        _, body = self.ctx.domain(target, expected_revision, payload)
        return self.post('/h3c/timeline/takes/use', body)

    @studio_tool(
        'h3_takes_clear',
        read_only=False,
        destructive=False,
        idempotent=True,
        open_world=False,
        routes=('POST /h3c/timeline/takes/clear',),
    )
    def h3_takes_clear(
        self,
        target: Target,
        expected_revision: dict[str, StrictInt],
        box: str,
    ) -> dict[str, Any]:
        """Archive the active take of a native box into takes/ and vacate the clip so a fresh render can start."""
        _, body = self.ctx.domain(target, expected_revision, {'box': box})
        return self.post('/h3c/timeline/takes/clear', body)

    @studio_tool(
        'h3_takes_rate',
        read_only=False,
        destructive=False,
        idempotent=True,
        open_world=False,
        routes=('POST /h3c/timeline/takes/rate',),
    )
    def h3_takes_rate(
        self,
        target: Target,
        expected_revision: dict[str, StrictInt],
        created: str,
        rating: StrictInt = Field(ge=0, le=5),
        tag: str = '',
    ) -> dict[str, Any]:
        """Rate (0..5) and optionally tag a listed native render using its immutable `created` timestamp."""
        if target.kind != 'native':
            raise StudioError('Managed take ratings are unavailable; fork to native first.', code='unsupported_target_operation')
        if not created.strip():
            raise StudioError('Provide the listed render created timestamp.', code='invalid_arguments')
        _, body = self.ctx.domain(target, expected_revision, {'created': created, 'rating': rating, 'tag': tag})
        return self.post('/h3c/timeline/takes/rate', body)

    @studio_tool(
        'h3_takes_delete',
        read_only=False,
        destructive=True,
        idempotent=False,
        open_world=False,
        routes=('POST /h3c/timeline/takes/delete',),
    )
    def h3_takes_delete(
        self,
        target: Target,
        expected_revision: dict[str, StrictInt],
        scope: Literal['take', 'other', 'unusable', 'unused', 'current'],
        dry_run: bool = True,
        take: str | None = None,
        box: str | None = None,
        bridge: bool | None = None,
        patch: str | None = None,
    ) -> dict[str, Any]:
        """Preview (dry_run=True default) or delete native takes (scope: take|other|unusable|unused|current), skipping checkpoint-referenced takes."""
        if target.kind != 'native':
            raise StudioError('Managed take cleanup is unavailable; fork to native first.', code='unsupported_target_operation')
        payload: dict[str, Any] = {'scope': scope, 'apply': not dry_run}
        if take is not None:
            payload['take'] = take
        if box is not None:
            payload['box'] = box
        if bridge is not None:
            payload['bridge'] = bridge
        if patch is not None:
            payload['patch'] = patch
        _, body = self.ctx.domain(target, expected_revision, payload)
        return self.post('/h3c/timeline/takes/delete', body)

    @studio_tool(
        'h3_generations_history',
        read_only=True,
        destructive=False,
        idempotent=True,
        open_world=False,
        routes=('GET /h3c/timeline/generations/history',),
    )
    def h3_generations_history(
        self,
        q: str | None = None,
        project_id: str | None = None,
        sequence: str | None = None,
        box_id: str | None = None,
        min_rating: StrictInt = Field(default=0, ge=0, le=5),
        model: str | None = None,
        limit: StrictInt = Field(default=50, ge=1, le=200),
        cursor: str | None = None,
    ) -> dict[str, Any]:
        """Search and paginate saved generation history across clips and projects by prompt text, seed, rating, model, or scope."""
        params: dict[str, Any] = {'limit': limit}
        if q is not None and q.strip():
            params['q'] = q.strip()
        if project_id is not None and project_id.strip():
            params['project_id'] = project_id.strip()
        if sequence is not None and sequence.strip():
            params['sequence'] = sequence.strip()
        if box_id is not None and box_id.strip():
            params['box_id'] = box_id.strip()
        if min_rating > 0:
            params['min_rating'] = min_rating
        if model is not None and model.strip():
            params['model'] = model.strip()
        if cursor is not None and cursor.strip():
            params['cursor'] = cursor.strip()
        suffix = '?' + urlencode(params) if params else ''
        return self.client.json('/h3c/timeline/generations/history' + suffix)
