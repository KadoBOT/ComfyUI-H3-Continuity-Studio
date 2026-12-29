"""Library Manager tools: FTS search, folders, views, metadata, trash/restore/archive, duplicate, and bulk actions."""
from typing import Any, Literal
from urllib.parse import quote, urlencode

from ..transport import StudioError
from .registry import ToolGroup, studio_tool


class LibraryTools(ToolGroup):
    category = 'library'

    @studio_tool(
        'h3_library_search',
        read_only=True,
        destructive=False,
        idempotent=True,
        open_world=False,
        routes=('GET /h3c/library/projects',),
    )
    def h3_library_search(
        self,
        q: str = '',
        view: Literal['active', 'pinned', 'archived', 'trash', 'duplicates', 'empty', 'all'] = 'active',
        folder: str = '',
        sort: Literal['updated', 'created', 'title', 'clips', 'size'] = 'updated',
        direction: Literal['asc', 'desc'] = 'desc',
        include_projects: bool = True,
        compute_total: bool = False,
    ) -> dict[str, Any]:
        """Search and filter saved projects in the Studio Library Manager (FTS query, view, folder, sort including disk size, per-project disk_bytes, deduplicated total_disk_bytes, compute_total warm-up, or folder/count summary with include_projects=False)."""
        params = {
            'q': q,
            'view': view,
            'folder': folder,
            'sort': sort,
            'dir': direction,
            'include_projects': '1' if include_projects else '0',
        }
        if compute_total:
            params['compute_total'] = '1'
        return self.client.json('/h3c/library/projects?' + urlencode(params))

    @studio_tool(
        'h3_library_update_meta',
        read_only=False,
        destructive=False,
        idempotent=True,
        open_world=False,
        routes=('POST /h3c/library/projects/{id}/meta',),
    )
    def h3_library_update_meta(
        self,
        project_id: str,
        title: str | None = None,
        folder: str | None = None,
        pinned: bool | None = None,
        archived: bool | None = None,
    ) -> dict[str, Any]:
        """Update Library metadata (title, non-empty folder, pinned, archived) for a project."""
        if not project_id.strip():
            raise StudioError('project_id must be non-empty.', code='invalid_arguments')
        body: dict[str, Any] = {}
        if title is not None:
            body['title'] = title
        if folder is not None:
            if not folder.strip():
                raise StudioError('folder must be non-empty; every project belongs to a folder (default "General").', code='invalid_arguments')
            body['folder'] = folder
        if pinned is not None:
            body['pinned'] = pinned
        if archived is not None:
            body['archived'] = archived
        if not body:
            raise StudioError('Provide at least one metadata field (title, folder, pinned, archived).', code='invalid_arguments')
        body['client_id'] = 'h3c-mcp'
        return self.post('/h3c/library/projects/' + quote(project_id, safe='') + '/meta', body)

    @studio_tool(
        'h3_library_lifecycle',
        read_only=False,
        destructive=True,
        idempotent=False,
        open_world=False,
        routes=(
            'POST /h3c/library/projects/{id}/trash',
            'POST /h3c/library/projects/{id}/restore',
            'POST /h3c/library/projects/{id}/duplicate',
            'POST /h3c/library/projects/{id}/delete',
            'POST /h3c/library/bulk',
        ),
    )
    def h3_library_lifecycle(
        self,
        action: Literal['archive', 'unarchive', 'trash', 'restore', 'duplicate', 'delete', 'move'],
        project_ids: list[str],
        folder: str = '',
        delete_media: bool = False,
    ) -> dict[str, Any]:
        """Perform single or bulk Library lifecycle actions (archive, unarchive, trash, restore, duplicate, delete, move)."""
        cleaned = [pid.strip() for pid in project_ids if isinstance(pid, str) and pid.strip()]
        if not cleaned:
            raise StudioError('Provide at least one non-empty project_id.', code='invalid_arguments')
        if action == 'duplicate':
            results = [
                self.post('/h3c/library/projects/' + quote(pid, safe='') + '/duplicate', {},
                          timeout=self.client.long_timeout)
                for pid in cleaned
            ]
            return results[0] if len(results) == 1 else dict(ok=True, results=results)
        if len(cleaned) == 1 and action in ('trash', 'restore', 'delete'):
            pid = cleaned[0]
            body = {'delete_media': delete_media} if action == 'delete' else {}
            timeout = self.client.long_timeout if (action == 'delete' and delete_media) else None
            return self.post('/h3c/library/projects/' + quote(pid, safe='') + '/' + action, body, timeout=timeout)
        if action == 'move' and not folder.strip():
            raise StudioError('Moving projects requires a non-empty folder name.', code='invalid_arguments')
        body = {'ids': cleaned, 'action': action, 'folder': folder, 'delete_media': delete_media}
        timeout = self.client.long_timeout if (action == 'delete' and delete_media) else None
        return self.post('/h3c/library/bulk', body, timeout=timeout)

    @studio_tool(
        'h3_library_folders',
        read_only=False,
        destructive=True,
        idempotent=False,
        open_world=False,
        routes=('POST /h3c/library/folders',),
    )
    def h3_library_folders(
        self,
        action: Literal['create', 'rename', 'delete'],
        name: str,
        new_name: str = '',
        move_to: str = '',
    ) -> dict[str, Any]:
        """Create, rename, or delete a Library Manager folder ('General' is protected; delete moves projects to move_to or 'General')."""
        if not name.strip():
            raise StudioError('Folder name must be non-empty.', code='invalid_arguments')
        if action == 'rename' and not new_name.strip():
            raise StudioError('Renaming a folder requires a non-empty new_name.', code='invalid_arguments')
        body: dict[str, Any] = dict(action=action, name=name, new_name=new_name)
        if action == 'delete' and move_to.strip():
            body['move_to'] = move_to
        return self.post('/h3c/library/folders', body)
