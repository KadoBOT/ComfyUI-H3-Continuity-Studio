"""Workspace prompt preset tools: list, save (create/update), and delete reusable look presets."""
from typing import Any, Literal
from urllib.parse import quote, urlencode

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
        """List workspace-saved and built-in read-only prompt presets with optional search, category, and scope filters."""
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
        fields: dict[str, Any],
        category: str | None = None,
        description: str | None = None,
        preset_id: str | None = None,
    ) -> dict[str, Any]:
        """Create a new workspace prompt preset (when preset_id is omitted) or update an existing workspace preset with partial prompt_spec shot fields (style, composition, camera_chain, lighting)."""
        clean_title = title.strip() if isinstance(title, str) else ''
        if not clean_title:
            raise StudioError('title must be a non-empty string.', code='invalid_arguments')
        if not isinstance(fields, dict) or not fields:
            raise StudioError('fields must be a non-empty object of partial prompt_spec shot fields.', code='invalid_arguments')
        is_update = preset_id is not None and bool(preset_id.strip())
        body: dict[str, Any] = {
            'title': clean_title,
            'fields': fields,
        }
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
        """Delete a user-created workspace prompt preset by id (built-in presets are read-only and cannot be deleted)."""
        clean_id = preset_id.strip() if isinstance(preset_id, str) else ''
        if not clean_id:
            raise StudioError('preset_id must be a non-empty string.', code='invalid_arguments')
        return self.client.json('/h3c/prompt-presets/' + quote(clean_id, safe=''), method='DELETE')
