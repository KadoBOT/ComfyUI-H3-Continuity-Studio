"""Project listing, reading, saving, workflow snapshots, export/import JSON, duplication, and checkpoints."""
from typing import Annotated, Any, Literal
from urllib.parse import quote, urlencode

from pydantic import Field, StrictInt

from ..context import (
    PREFIX,
    Target,
    managed_project_path,
    managed_revision,
    managed_view,
    parse_json_object,
)
from ..transport import StudioError, encoded
from .registry import ToolGroup, studio_tool


class ProjectTools(ToolGroup):
    category = 'projects'

    @studio_tool(
        'h3_list_projects',
        read_only=True,
        destructive=False,
        idempotent=True,
        open_world=False,
        routes=(
            'GET /h3c/api/v1/projects',
            'GET /h3c/agent/projects',
            'GET /h3c/projects',
            'GET /h3c/projects/by-sequence/{sequence}',
        ),
    )
    def h3_list_projects(
        self,
        kind: Literal['managed', 'native'] = 'native',
        sequence: str | None = None,
        cursor: str | None = None,
        limit: int = Field(50, ge=1, le=100),
    ) -> dict[str, Any]:
        """List saved native or managed projects with pagination, or resolve a native project by sequence name."""
        if sequence is not None:
            if kind != 'native':
                raise StudioError('Sequence lookup is supported for native projects only.', code='unsupported_target_operation')
            resolved = self.client.json('/h3c/projects/by-sequence/' + quote(sequence, safe=''))
            matches = self.client.json('/h3c/projects?' + urlencode({'sequence': sequence}))
            return dict(
                sequence=sequence,
                project_id=resolved.get('project_id') or matches.get('project_id'),
                projects=matches.get('projects', []),
            )
        query = urlencode({'limit': limit, **({'cursor': cursor} if cursor is not None else {})})
        base = PREFIX + '/projects' if kind == 'managed' else '/h3c/agent/projects'
        return self.client.json(base + '?' + query)

    @studio_tool(
        'h3_get_project',
        read_only=True,
        destructive=False,
        idempotent=True,
        open_world=False,
        routes=('GET /h3c/api/v1/projects/{project_id}', 'POST /h3c/agent/projects/read', 'GET /h3c/projects/{id}'),
    )
    def h3_get_project(self, target: Target, include_checkpoints: bool = True) -> dict[str, Any]:
        """Read saved authored document_json (preserves uint64 seeds), revision, readiness, and native checkpoints."""
        if target.kind == 'managed':
            return managed_view(self.client.json(managed_project_path(target)))
        view = self.post('/h3c/agent/projects/read', {'target': target.wire()})
        if include_checkpoints and 'checkpoints' not in view:
            try:
                loaded = self.client.json('/h3c/projects/' + quote(target.project_id, safe=''))
                if isinstance(loaded.get('checkpoints'), list):
                    view = {**view, 'checkpoints': loaded['checkpoints']}
            except StudioError:
                pass
        return view

    @studio_tool(
        'h3_create_project',
        read_only=False,
        destructive=False,
        idempotent=True,
        open_world=False,
        routes=('POST /h3c/api/v1/projects',),
    )
    def h3_create_project(self, document_json: str, request_key: str) -> dict[str, Any]:
        """Create a managed project with a ready profile and durable idempotency request_key."""
        return managed_view(self.post(PREFIX + '/projects', parse_json_object(document_json), key=request_key))

    @studio_tool(
        'h3_save_project',
        read_only=False,
        destructive=False,
        idempotent=True,
        open_world=False,
        routes=('PUT /h3c/api/v1/projects/{project_id}', 'POST /h3c/agent/projects/save'),
    )
    def h3_save_project(
        self,
        target: Target,
        expected_revision: dict[str, StrictInt],
        document_json: str,
        folder: str | None = None,
    ) -> dict[str, Any]:
        """Replace saved authored data under its current revision (native targets accept optional non-empty folder). Conflicts require rereading; no automatic merge."""
        document = parse_json_object(document_json)
        if target.kind == 'managed':
            if folder is not None:
                raise StudioError('Library folders are supported for native projects only.', code='unsupported_target_operation')
            project = self.client.json(
                managed_project_path(target),
                method='PUT',
                body={**document, 'expected_revision': managed_revision(expected_revision)},
            )
            return managed_view(project)
        body: dict[str, Any] = dict(target=target.wire(), expected_revision=expected_revision, document=document)
        if folder is not None:
            if not folder.strip():
                raise StudioError('Folder name must be non-empty when specified.', code='invalid_arguments')
            body['folder'] = folder
        return self.post('/h3c/agent/projects/save', body)

    @studio_tool(
        'h3_register_workflow',
        read_only=False,
        destructive=False,
        idempotent=True,
        open_world=False,
        routes=('POST /h3c/agent/projects/register',),
    )
    def h3_register_workflow(
        self,
        target: Target,
        workflow_json: str,
        expected_revision: dict[str, StrictInt] | None = None,
    ) -> dict[str, Any]:
        """Register an explicit native {ui, api} workflow snapshot; existing saved targets require their revision."""
        if target.kind != 'native':
            raise StudioError('Managed profiles cannot be replaced with native snapshots.', code='unsupported_target_operation')
        workflow = parse_json_object(workflow_json)
        return self.post(
            '/h3c/agent/projects/register',
            dict(
                target=target.wire(),
                workflow_ui=workflow.get('ui'),
                workflow_api=workflow.get('api'),
                expected_revision=expected_revision,
            ),
        )

    @studio_tool(
        'h3_export_workflow',
        read_only=True,
        destructive=False,
        idempotent=True,
        open_world=False,
        routes=('GET /h3c/api/v1/projects/{project_id}/workflow',),
    )
    def h3_export_workflow(self, target: Target, mode: Literal['fork', 'attached'] = 'fork') -> dict[str, Any]:
        """Export an editable managed workflow JSON string (`fork` isolates native edits; `attached` shares state)."""
        workflow = self.client.json(managed_project_path(target, '/workflow?' + urlencode({'mode': mode})))
        return dict(workflow_json=encoded(workflow).decode())

    @studio_tool(
        'h3_project_export_json',
        read_only=True,
        destructive=False,
        idempotent=True,
        open_world=False,
        routes=('GET /h3c/projects/{id}/export',),
    )
    def h3_project_export_json(self, project_id: str) -> dict[str, Any]:
        """Export a lightweight native project JSON archive (metadata, timeline, bible, story_settings; zero media)."""
        if not project_id.strip():
            raise StudioError('project_id must be non-empty.', code='invalid_arguments')
        archive = self.client.json('/h3c/projects/' + quote(project_id, safe='') + '/export')
        return dict(project_id=project_id, archive_json=encoded(archive).decode())

    @studio_tool(
        'h3_project_export_archive',
        read_only=False,
        destructive=False,
        idempotent=True,
        open_world=False,
        routes=('GET /h3c/projects/{id}/export-archive',),
    )
    def h3_project_export_archive(
        self,
        project_id: str,
        destination: str,
        include_archived_takes: bool = False,
    ) -> dict[str, Any]:
        """Stream a self-contained `.h3c-archive.zip` project backup (JSON state, sequence media, audio, stills, scene maps) to a workspace path."""
        if not project_id.strip():
            raise StudioError('project_id must be non-empty.', code='invalid_arguments')
        if not destination.strip():
            raise StudioError('destination must be non-empty.', code='invalid_arguments')
        query = urlencode({'include_archived_takes': '1' if include_archived_takes else '0'})
        path = '/h3c/projects/' + quote(project_id, safe='') + '/export-archive?' + query
        saved = self.client.download_raw(path, destination)
        return dict(project_id=project_id, include_archived_takes=include_archived_takes, **saved)

    @studio_tool(
        'h3_export_dataset',
        read_only=False,
        destructive=True,
        idempotent=False,
        open_world=False,
        routes=(
            'POST /h3c/projects/{id}/export-dataset',
            'POST /h3c/datasets/export',
        ),
    )
    def h3_export_dataset(
        self,
        project_id: str | None = None,
        output_dir: str | None = None,
        min_rating: Annotated[int, Field(ge=0, le=5)] = 0,
        required_tags: list[str] | None = None,
        excluded_tags: list[str] | None = None,
        active_only: bool = False,
        continuation_only: bool = False,
        include_lineage_parents: bool = True,
        include_kinds: list[Literal['box', 'bridge', 'layer', 'patch']] | None = None,
        include_partial_patches: bool = False,
        include_video: bool = True,
        include_overlap: bool = True,
        link_mode: Literal['hardlink', 'copy'] = 'hardlink',
        overwrite: bool = False,
        dry_run: bool = False,
        project_ids: list[str] | None = None,
        folder: str | None = None,
        test_fraction: Annotated[float, Field(ge=0.0, le=0.5)] = 0.25,
        split_seed: int = 42,
    ) -> dict[str, Any]:
        """Export a curated training dataset bundle for one project (`project_id`) or a multi-project corpus (`project_ids` or `folder`). Automatically includes missing immediate `carried_from` parent clips as context-only `lineage_parent` records when `include_lineage_parents=True` (default). Set `dry_run=True` to preview counts, splits, and skip reasons without writing files."""
        provided = sum(
            1 for flag in (project_id is not None, project_ids is not None, folder is not None) if flag
        )
        if provided != 1:
            raise StudioError(
                'Provide exactly one of project_id, project_ids, or folder.',
                code='invalid_arguments',
            )
        body: dict[str, Any] = {
            'min_rating': min_rating,
            'active_only': active_only,
            'continuation_only': continuation_only,
            'include_lineage_parents': include_lineage_parents,
            'include_partial_patches': include_partial_patches,
            'include_video': include_video,
            'include_overlap': include_overlap,
            'link_mode': link_mode,
            'overwrite': overwrite,
            'dry_run': dry_run,
        }
        if output_dir is not None:
            body['output_dir'] = output_dir
        if required_tags is not None:
            body['required_tags'] = required_tags
        if excluded_tags is not None:
            body['excluded_tags'] = excluded_tags
        if include_kinds is not None:
            body['include_kinds'] = include_kinds

        if project_id is not None:
            if not project_id.strip():
                raise StudioError('project_id must be non-empty.', code='invalid_arguments')
            return self.post(
                '/h3c/projects/' + quote(project_id, safe='') + '/export-dataset',
                body,
                timeout=self.client.long_timeout,
            )

        body['test_fraction'] = test_fraction
        body['split_seed'] = split_seed
        if project_ids is not None:
            cleaned_ids = [pid.strip() for pid in project_ids if isinstance(pid, str) and pid.strip()]
            if not cleaned_ids or len(cleaned_ids) != len(project_ids):
                raise StudioError('project_ids must be a non-empty list of non-empty project IDs.', code='invalid_arguments')
            body['project_ids'] = cleaned_ids
        else:
            if not folder or not folder.strip():
                raise StudioError('folder must be non-empty.', code='invalid_arguments')
            body['folder'] = folder.strip()
        return self.post(
            '/h3c/datasets/export',
            body,
            timeout=self.client.long_timeout,
        )

    @studio_tool(
        'h3_project_import_json',
        read_only=False,
        destructive=False,
        idempotent=False,
        open_world=False,
        routes=('POST /h3c/projects/import',),
    )
    def h3_project_import_json(
        self,
        archive_json: str,
        timeline_node: str = '1',
        folder: str | None = None,
    ) -> dict[str, Any]:
        """Import a lightweight `h3c-project-json` archive into a new independent native project (defaults to folder 'General')."""
        payload = parse_json_object(archive_json)
        if isinstance(payload.get('archive'), dict):
            payload = payload['archive']
        if folder is not None:
            if not folder.strip():
                raise StudioError('Folder name must be non-empty when specified.', code='invalid_arguments')
            payload = {**payload, 'folder': folder}
        data = self.post('/h3c/projects/import', payload)
        new_id = (data.get('project') or {}).get('id')
        result = dict(data)
        if isinstance(new_id, str) and new_id:
            result['target'] = Target(kind='native', project_id=new_id, timeline_node=timeline_node).wire()
        return result

    @studio_tool(
        'h3_project_import_archive',
        read_only=False,
        destructive=False,
        idempotent=False,
        open_world=False,
        routes=('POST /h3c/projects/import-archive',),
    )
    def h3_project_import_archive(
        self,
        archive_path: str,
        timeline_node: str = '1',
        folder: str | None = None,
    ) -> dict[str, Any]:
        """Upload and restore a self-contained `.h3c-archive.zip` backup into a new independent native project."""
        if not archive_path.strip():
            raise StudioError('archive_path must be non-empty.', code='invalid_arguments')
        resolved_folder = None
        if folder is not None:
            if not folder.strip():
                raise StudioError('Folder name must be non-empty when specified.', code='invalid_arguments')
            resolved_folder = folder.strip()
        data = self.client.import_project_archive(archive_path, folder=resolved_folder)
        new_id = (data.get('project') or {}).get('id')
        result = dict(data)
        if isinstance(new_id, str) and new_id:
            result['target'] = Target(kind='native', project_id=new_id, timeline_node=timeline_node).wire()
        return result

    @studio_tool(
        'h3_project_manage',
        read_only=False,
        destructive=True,
        idempotent=False,
        open_world=False,
        routes=('POST /h3c/projects/{id}/duplicate', 'DELETE /h3c/projects/{id}'),
    )
    def h3_project_manage(
        self,
        action: Literal['duplicate', 'delete'],
        project_id: str,
        title: str | None = None,
        delete_media: bool = False,
        timeline_node: str = '1',
        expected_revision: dict[str, StrictInt] | None = None,
    ) -> dict[str, Any]:
        """Duplicate a native project (and its sequence folder) or permanently delete a native project."""
        if not project_id.strip():
            raise StudioError('project_id must be non-empty.', code='invalid_arguments')
        if action == 'duplicate':
            if expected_revision is not None:
                self.ctx.context(Target(kind='native', project_id=project_id, timeline_node=timeline_node),
                                 expected_revision, 'saved')
            body = {'title': title} if title is not None else {}
            data = self.post('/h3c/projects/' + quote(project_id, safe='') + '/duplicate', body,
                             timeout=self.client.long_timeout)
            new_id = (data.get('project') or {}).get('id')
            result = dict(data)
            if isinstance(new_id, str) and new_id:
                result['target'] = Target(kind='native', project_id=new_id, timeline_node=timeline_node).wire()
            return result
        suffix = '?delete_media=1' if delete_media else ''
        return self.client.json(
            '/h3c/projects/' + quote(project_id, safe='') + suffix,
            method='DELETE',
            timeout=self.client.long_timeout if delete_media else None,
        )

    @studio_tool(
        'h3_checkpoints',
        read_only=False,
        destructive=True,
        idempotent=False,
        open_world=False,
        routes=(
            'POST /h3c/projects/{id}/checkpoints',
            'POST /h3c/projects/{id}/checkpoints/{cid}/restore',
            'POST /h3c/projects/{id}/checkpoints/{cid}/diff',
            'POST /h3c/projects/{id}/checkpoints/{cid}/cherry-pick',
            'DELETE /h3c/projects/{id}/checkpoints/{cid}',
        ),
    )
    def h3_checkpoints(
        self,
        action: Literal['save', 'restore', 'diff', 'cherry_pick', 'delete'],
        project_id: str,
        name: str | None = None,
        kind: Literal['manual', 'auto', 'pre_destructive'] = 'manual',
        checkpoint_id: str | None = None,
        target: Target | None = None,
        expected_revision: dict[str, StrictInt] | StrictInt | None = None,
        selection: dict[str, Any] | None = None,
        current_timeline: dict[str, Any] | str | None = None,
        current_active_takes: dict[str, Any] | None = None,
        snapshot_active_takes: dict[str, Any] | None = None,
        context_frames: Annotated[int | None, Field(ge=5)] = None,
        save: bool = True,
        client_id: str | None = None,
    ) -> dict[str, Any]:
        """Save, atomically restore in-place (auto-saving a 'Before restore' pre_destructive safety checkpoint), diff against current state, selectively cherry-pick restore (clips/story/cast/bridges), or delete a checkpoint."""
        if not project_id.strip():
            raise StudioError('project_id must be non-empty.', code='invalid_arguments')
        if action == 'save':
            if not isinstance(name, str) or not name.strip():
                raise StudioError('Saving a checkpoint requires a non-empty name.', code='invalid_arguments')
            if target is not None and expected_revision is not None:
                if not isinstance(expected_revision, dict):
                    raise StudioError(
                        'Saving a checkpoint with target requires a native expected_revision dict.',
                        code='invalid_arguments',
                    )
                context = self.ctx.context(target, expected_revision, 'saved')
                tl, seq = context['timeline'], context['name']
            else:
                loaded = self.client.json('/h3c/projects/' + quote(project_id, safe=''))
                proj = loaded.get('project') or {}
                tl, seq = proj.get('timeline') or {}, proj.get('sequence') or ''
            return self.post(
                '/h3c/projects/' + quote(project_id, safe='') + '/checkpoints',
                dict(name=name, kind=kind, timeline=tl, sequence=seq),
            )
        if not isinstance(checkpoint_id, str) or not checkpoint_id.strip():
            raise StudioError(f'Checkpoint {action} requires a non-empty checkpoint_id.', code='invalid_arguments')
        cp_path = '/h3c/projects/' + quote(project_id, safe='') + '/checkpoints/' + quote(checkpoint_id, safe='')
        if action == 'restore':
            return self.post(cp_path + '/restore', {})
        if action == 'diff':
            body: dict[str, Any] = {}
            if current_timeline is not None:
                body['current_timeline'] = current_timeline
            if current_active_takes is not None:
                body['current_active_takes'] = current_active_takes
            if snapshot_active_takes is not None:
                body['snapshot_active_takes'] = snapshot_active_takes
            return self.post(cp_path + '/diff', body)
        if action == 'cherry_pick':
            if not isinstance(selection, dict):
                raise StudioError(
                    'Checkpoint cherry_pick requires a selection object (clips, clip_modes, story, cast, cast_style, bridges).',
                    code='invalid_arguments',
                )
            body = {
                'selection': selection,
                'save': save,
            }
            if current_timeline is not None:
                body['current_timeline'] = current_timeline
            if context_frames is not None:
                body['context_frames'] = context_frames
            if expected_revision is not None:
                if isinstance(expected_revision, dict):
                    if 'project' not in expected_revision or type(expected_revision['project']) is not int:
                        raise StudioError(
                            'expected_revision must be an integer project revision or {"project": int, ...}.',
                            code='invalid_arguments',
                        )
                    body['expected_revision'] = expected_revision['project']
                else:
                    body['expected_revision'] = expected_revision
            if client_id is not None:
                body['client_id'] = client_id
            return self.post(cp_path + '/cherry-pick', body)
        return self.client.json(cp_path, method='DELETE')

    @studio_tool(
        'h3_backup_settings',
        read_only=False,
        destructive=False,
        idempotent=True,
        open_world=False,
        routes=(
            'GET /h3c/projects/backup-settings',
            'POST /h3c/projects/backup-settings',
        ),
    )
    def h3_backup_settings(
        self,
        action: Literal['get', 'update'] = 'get',
        enabled: bool | None = None,
        interval_minutes: Annotated[int | None, Field(ge=1, le=120)] = None,
        max_auto_backups: Annotated[int | None, Field(ge=1, le=100)] = None,
        pre_destructive_enabled: bool | None = None,
    ) -> dict[str, Any]:
        """Read or update global automatic project backup preferences (`enabled`, `interval_minutes`, `max_auto_backups`, `pre_destructive_enabled`)."""
        if action == 'get':
            return self.client.json('/h3c/projects/backup-settings')
        updates: dict[str, Any] = {}
        if enabled is not None:
            updates['enabled'] = enabled
        if interval_minutes is not None:
            updates['interval_minutes'] = interval_minutes
        if max_auto_backups is not None:
            updates['max_auto_backups'] = max_auto_backups
        if pre_destructive_enabled is not None:
            updates['pre_destructive_enabled'] = pre_destructive_enabled
        return self.post('/h3c/projects/backup-settings', updates)
