"""Workspace prompt preset & visual style moodboard tools: list, save, delete, and apply."""
from typing import Any, Literal
from urllib.parse import quote, urlencode

from pydantic import StrictInt

from ..context import Target, managed_project_path, managed_revision, managed_view, parse_json_object
from ..transport import StudioError
from .registry import ToolGroup, studio_tool


class PresetTools(ToolGroup):
    category = 'presets'

    @studio_tool(
        'h3_list_prompt_presets',
        read_only=True,
        destructive=False,
        idempotent=True,
        open_world=False,
        routes=('GET /h3c/prompt-presets',),
    )
    def h3_list_prompt_presets(
        self,
        q: str = '',
        category: str = '',
        scope: Literal['all', 'workspace', 'builtin'] = 'all',
    ) -> dict[str, Any]:
        """List workspace-saved and built-in read-only prompt presets / visual style moodboards with optional search, category, and scope filters."""
        params = {'scope': scope}
        if q.strip():
            params['q'] = q.strip()
        if category.strip():
            params['category'] = category.strip()
        return self.client.json('/h3c/prompt-presets?' + urlencode(params))

    @studio_tool(
        'h3_save_prompt_preset',
        read_only=False,
        destructive=False,
        idempotent=False,
        open_world=False,
        routes=(
            'POST /h3c/prompt-presets',
            'PUT /h3c/prompt-presets/{id}',
        ),
    )
    def h3_save_prompt_preset(
        self,
        title: str,
        fields: dict[str, Any] | None = None,
        style_images: list[dict[str, Any]] | None = None,
        clip_loras: list[dict[str, Any]] | None = None,
        category: str | None = None,
        description: str | None = None,
        preset_id: str | None = None,
    ) -> dict[str, Any]:
        """Create a new workspace prompt preset / visual style moodboard (when preset_id is omitted) or update an existing workspace preset with partial prompt_spec shot fields (style, composition, camera_chain, lighting), optional style_images (up to 16), and optional clip_loras."""
        clean_title = title.strip() if isinstance(title, str) else ''
        if not clean_title:
            raise StudioError('title must be a non-empty string.', code='invalid_arguments')
        is_update = preset_id is not None and bool(preset_id.strip())
        has_fields = isinstance(fields, dict) and bool(fields)
        has_images = isinstance(style_images, list) and bool(style_images)
        has_loras = isinstance(clip_loras, list) and bool(clip_loras)
        if not is_update and not (has_fields or has_images or has_loras):
            raise StudioError(
                'Provide at least one non-empty fields object, style_images list, or clip_loras list.',
                code='invalid_arguments',
            )
        if fields is not None and not isinstance(fields, dict):
            raise StudioError('fields must be a JSON object of partial prompt_spec shot fields.', code='invalid_arguments')
        body: dict[str, Any] = {'title': clean_title}
        if fields is not None:
            body['fields'] = fields
        elif not is_update:
            body['fields'] = {}
        if style_images is not None:
            body['style_images'] = list(style_images)
        if clip_loras is not None:
            body['clip_loras'] = list(clip_loras)
        if category is not None:
            body['category'] = category.strip() or 'look'
        elif not is_update:
            body['category'] = 'look'
        if description is not None:
            body['description'] = description.strip()
        elif not is_update:
            body['description'] = ''
        if is_update:
            pid = preset_id.strip()
            return self.client.json(
                '/h3c/prompt-presets/' + quote(pid, safe=''),
                method='PUT',
                body=body,
            )
        return self.post('/h3c/prompt-presets', body)

    @studio_tool(
        'h3_delete_prompt_preset',
        read_only=False,
        destructive=True,
        idempotent=False,
        open_world=False,
        routes=('DELETE /h3c/prompt-presets/{id}',),
    )
    def h3_delete_prompt_preset(self, preset_id: str) -> dict[str, Any]:
        """Delete a user-created workspace prompt preset / moodboard and its stored workspace media by id (built-in presets are read-only and cannot be deleted)."""
        clean_id = preset_id.strip() if isinstance(preset_id, str) else ''
        if not clean_id:
            raise StudioError('preset_id must be a non-empty string.', code='invalid_arguments')
        return self.client.json('/h3c/prompt-presets/' + quote(clean_id, safe=''), method='DELETE')

    @studio_tool(
        'h3_apply_prompt_preset',
        read_only=False,
        destructive=False,
        idempotent=False,
        open_world=False,
        routes=('POST /h3c/prompt-presets/apply',),
    )
    def h3_apply_prompt_preset(
        self,
        preset_id: str,
        target: Target,
        expected_revision: dict[str, StrictInt],
        box_ids: list[str] | None = None,
    ) -> dict[str, Any]:
        """Apply a workspace or built-in prompt preset / visual style moodboard to one or more clips in a saved project: imports style reference images into unused image17+ Studio picture slots, merges look text fields and clip_loras onto targeted clips (or all clips when box_ids is omitted), preserves subject_state/action_chain/dialogue, and reports any missing local LoRAs."""
        clean_id = preset_id.strip() if isinstance(preset_id, str) else ''
        if not clean_id:
            raise StudioError('preset_id must be a non-empty string.', code='invalid_arguments')
        if box_ids is not None:
            if not isinstance(box_ids, list) or not box_ids or not all(isinstance(b, str) and b.strip() for b in box_ids):
                raise StudioError('box_ids must be a non-empty list of clip IDs when provided.', code='invalid_arguments')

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
            timeline = dict(doc.get('timeline') or {})
            target_boxes = [b.strip() for b in box_ids] if box_ids is not None else [
                str(box['id']) for box in (timeline.get('boxes') or []) if isinstance(box, dict) and box.get('id')
            ]
            applied_res = self.post('/h3c/prompt-presets/apply', {
                'preset_id': clean_id,
                'timeline': timeline,
                'box_ids': target_boxes,
            })
            doc['timeline'] = applied_res.get('timeline') or {**timeline, 'pictures': applied_res.get('pictures', [])}
            saved = self.client.json(
                managed_project_path(target),
                method='PUT',
                body={**doc, 'expected_revision': expected_num},
            )
            return {
                **managed_view(saved),
                'ok': True,
                'preset_id': clean_id,
                'applied_box_ids': applied_res.get('applied_box_ids', []),
                'assigned_slots': applied_res.get('assigned_slots', []),
                'imported_pictures': applied_res.get('imported_pictures', []),
                'missing_loras': applied_res.get('missing_loras', []),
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
        target_boxes = [b.strip() for b in box_ids] if box_ids is not None else [
            str(box['id']) for box in (timeline.get('boxes') or []) if isinstance(box, dict) and box.get('id')
        ]
        applied_res = self.post('/h3c/prompt-presets/apply', {
            'preset_id': clean_id,
            'timeline': timeline,
            'box_ids': target_boxes,
        })
        doc['timeline'] = applied_res.get('timeline') or {**timeline, 'pictures': applied_res.get('pictures', [])}
        saved = self.post(
            '/h3c/agent/projects/save',
            dict(target=target.wire(), expected_revision=expected_revision, document=doc),
        )
        return {
            **saved,
            'ok': True,
            'preset_id': clean_id,
            'applied_box_ids': applied_res.get('applied_box_ids', []),
            'assigned_slots': applied_res.get('assigned_slots', []),
            'imported_pictures': applied_res.get('imported_pictures', []),
            'missing_loras': applied_res.get('missing_loras', []),
        }
