"""Workspace Cast asset library tools: list, save (create/update), delete, and import reusable Cast assets."""
from typing import Any, Literal
from urllib.parse import quote, urlencode

from pydantic import StrictInt

from ..context import Target, managed_project_path, managed_revision, managed_view, parse_json_object
from ..transport import StudioError
from .registry import ToolGroup, studio_tool


class CastLibraryTools(ToolGroup):
    category = 'cast_library'

    @studio_tool(
        'h3_list_cast_assets',
        read_only=True,
        destructive=False,
        idempotent=True,
        open_world=False,
        routes=('GET /h3c/cast-assets',),
    )
    def h3_list_cast_assets(
        self,
        q: str = '',
        kind: Literal['', 'character', 'place', 'prop'] = '',
        tag: str = '',
    ) -> dict[str, Any]:
        """List workspace-saved Cast assets (characters, places, props) with optional search, kind, and tag filters."""
        params: dict[str, str] = {}
        if q.strip():
            params['q'] = q.strip()
        if kind.strip():
            params['kind'] = kind.strip()
        if tag.strip():
            params['tag'] = tag.strip()
        suffix = ('?' + urlencode(params)) if params else ''
        return self.client.json('/h3c/cast-assets' + suffix)

    @studio_tool(
        'h3_save_cast_asset',
        read_only=False,
        destructive=False,
        idempotent=False,
        open_world=False,
        routes=(
            'POST /h3c/cast-assets',
            'PUT /h3c/cast-assets/{id}',
        ),
    )
    def h3_save_cast_asset(
        self,
        name: str | None = None,
        kind: Literal['character', 'place', 'prop'] | None = None,
        description: str | None = None,
        voice: str | None = None,
        tags: list[str] | None = None,
        asset_id: str | None = None,
        target: Target | None = None,
        expected_revision: dict[str, StrictInt] | None = None,
        entity_id: str | None = None,
        pictures: list[dict[str, Any]] | None = None,
        voice_clip: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Create a workspace Cast asset (directly or by copying an entity_id from a saved project target with its reference pictures and voice clip) or update an existing workspace asset's metadata when asset_id is supplied."""
        is_update = asset_id is not None and bool(asset_id.strip())
        if is_update:
            aid = asset_id.strip()
            body: dict[str, Any] = {}
            if name is not None:
                body['name'] = name.strip()
            if kind is not None:
                body['kind'] = kind
            if description is not None:
                body['description'] = description
            if voice is not None:
                body['voice'] = voice
            if tags is not None:
                body['tags'] = list(tags)
            if not body:
                raise StudioError('Provide at least one metadata field (name, kind, description, voice, or tags) to update.', code='invalid_arguments')
            return self.client.json(
                '/h3c/cast-assets/' + quote(aid, safe=''),
                method='PUT',
                body=body,
            )

        body = {}
        if target is not None or entity_id is not None:
            if target is None or not entity_id or not entity_id.strip():
                raise StudioError('Saving from a project requires both target and entity_id.', code='invalid_arguments')
            if target.kind == 'managed':
                project = self.client.json(managed_project_path(target))
                if expected_revision is not None:
                    expected_num = managed_revision(expected_revision)
                    if project.get('revision') != expected_num:
                        raise StudioError(
                            'Saved managed project revision changed; reread before retrying.',
                            code='revision_conflict',
                            status=409,
                            details={'current_revision': {'project': project.get('revision')}},
                        )
                body['timeline'] = project.get('timeline') or {}
                body['source_project_id'] = str(target.id or '')
            else:
                view = self.post('/h3c/agent/projects/read', {'target': target.wire()})
                if expected_revision is not None and view.get('revision') != expected_revision:
                    raise StudioError(
                        'Saved native project revision changed; reread before retrying.',
                        code='revision_conflict',
                        status=409,
                        details={'current_revision': view.get('revision')},
                    )
                doc = parse_json_object(view['document_json'])
                body['timeline'] = doc.get('timeline') or {}
                body['source_project_id'] = str(target.project_id or '')
            body['entity_id'] = entity_id.strip()
        else:
            clean_name = name.strip() if isinstance(name, str) else ''
            if not clean_name:
                raise StudioError('name is required when creating a workspace Cast asset directly.', code='invalid_arguments')
            body['name'] = clean_name
            body['kind'] = kind or 'character'

        if name is not None and 'name' not in body:
            body['name'] = name.strip()
        if kind is not None and 'kind' not in body:
            body['kind'] = kind
        if description is not None:
            body['description'] = description
        if voice is not None:
            body['voice'] = voice
        if tags is not None:
            body['tags'] = list(tags)
        if pictures is not None:
            body['pictures'] = list(pictures)
        if voice_clip is not None:
            body['voice_clip'] = dict(voice_clip)
        return self.post('/h3c/cast-assets', body)

    @studio_tool(
        'h3_delete_cast_asset',
        read_only=False,
        destructive=True,
        idempotent=False,
        open_world=False,
        routes=('DELETE /h3c/cast-assets/{id}',),
    )
    def h3_delete_cast_asset(self, asset_id: str) -> dict[str, Any]:
        """Delete a workspace Cast asset and its stored workspace media by id without affecting projects that previously imported it."""
        clean_id = asset_id.strip() if isinstance(asset_id, str) else ''
        if not clean_id:
            raise StudioError('asset_id must be a non-empty string.', code='invalid_arguments')
        return self.client.json('/h3c/cast-assets/' + quote(clean_id, safe=''), method='DELETE')

    @studio_tool(
        'h3_import_cast_assets',
        read_only=False,
        destructive=False,
        idempotent=False,
        open_world=False,
        routes=('POST /h3c/cast-assets/import',),
    )
    def h3_import_cast_assets(
        self,
        asset_ids: list[str],
        target: Target,
        expected_revision: dict[str, StrictInt],
    ) -> dict[str, Any]:
        """Import one or more workspace Cast assets into a saved project as independent copies with fresh entity IDs and unused image17+/audio4+ slots, preserving all existing clip prompts."""
        if not isinstance(asset_ids, list) or not asset_ids or not all(isinstance(a, str) and a.strip() for a in asset_ids):
            raise StudioError('asset_ids must be a non-empty list of Cast asset IDs.', code='invalid_arguments')
        clean_ids = [a.strip() for a in asset_ids]

        if target.kind == 'managed':
            project = self.client.json(managed_project_path(target))
            expected_num = managed_revision(expected_revision)
            if project.get('revision') != expected_num:
                raise StudioError(
                    'Saved managed project revision changed; reread before retrying.',
                    code='revision_conflict',
                    status=409,
                    details={'current_revision': {'project': project.get('revision')}},
                )
            doc = {
                key: project[key]
                for key in ('name', 'timeline', 'settings', 'assets', 'consumer', 'semantic_boxes')
                if key in project
            }
            imported_res = self.post('/h3c/cast-assets/import', {
                'asset_ids': clean_ids,
                'timeline': doc.get('timeline') or {},
            })
            timeline = dict(doc.get('timeline') or {})
            timeline['bible'] = imported_res['bible']
            timeline['pictures'] = imported_res['pictures']
            timeline['voice_clips'] = imported_res['voice_clips']
            doc['timeline'] = timeline
            saved = self.client.json(
                managed_project_path(target),
                method='PUT',
                body={**doc, 'expected_revision': expected_num},
            )
            return {
                **managed_view(saved),
                'ok': True,
                'imported': imported_res.get('imported', []),
            }

        view = self.post('/h3c/agent/projects/read', {'target': target.wire()})
        if view.get('revision') != expected_revision:
            raise StudioError(
                'Saved native project revision changed; reread before retrying.',
                code='revision_conflict',
                status=409,
                details={'current_revision': view.get('revision')},
            )
        doc = parse_json_object(view['document_json'])
        timeline = dict(doc.get('timeline') or {})
        imported_res = self.post('/h3c/cast-assets/import', {
            'asset_ids': clean_ids,
            'timeline': timeline,
        })
        timeline['bible'] = imported_res['bible']
        timeline['pictures'] = imported_res['pictures']
        timeline['voice_clips'] = imported_res['voice_clips']
        doc['timeline'] = timeline
        saved = self.post(
            '/h3c/agent/projects/save',
            dict(target=target.wire(), expected_revision=expected_revision, document=doc),
        )
        return {
            **saved,
            'ok': True,
            'imported': imported_res.get('imported', []),
        }
