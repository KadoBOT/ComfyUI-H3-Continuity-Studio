"""MCP transport/negotiation belongs to the SDK; this module binds Studio operations."""
import functools
import inspect
import json
from typing import Any

import anyio
from mcp.server import MCPServer
from mcp.server.mcpserver.resources import Resource
from mcp.shared.exceptions import MCPError
from mcp_types import CallToolResult, TextContent
from pydantic import PrivateAttr

from .guidance import Guidance
from .skills import SkillsExtension
from .tools import StudioTools
from .transport import StudioError


class HostResource(Resource):
    _guidance: Any = PrivateAttr()

    def __init__(self, guidance, **kwargs):
        super().__init__(**kwargs)
        self._guidance = guidance

    async def read(self):
        try:
            raw, mime = await anyio.to_thread.run_sync(self._guidance.read, str(self.uri))
            return raw.decode('utf-8') if mime.startswith('text/') or mime == 'application/json' else raw
        except StudioError as error:
            raise MCPError(-32602 if error.code == 'unknown_resource' else -32603, str(error)) from error


class H3MCPServer(MCPServer):
    """MCPServer subclass that lazily syncs host catalog resources so offline ComfyUI never blocks startup."""

    def __init__(self, guidance: Guidance, **kwargs):
        super().__init__(**kwargs)
        self._guidance = guidance
        self._registered_resource_uris: set[str] = set()

    def sync_resources(self) -> bool:
        """Fetch host catalog and register any newly discovered resources. Returns False if Studio is offline."""
        try:
            catalog = self._guidance.catalog()
        except StudioError:
            return False
        for entry in catalog.get('resources', []):
            uri = entry['uri']
            if uri not in self._registered_resource_uris:
                self.add_resource(
                    HostResource(self._guidance, uri=uri, mime_type=entry.get('mime_type', 'application/octet-stream'))
                )
                self._registered_resource_uris.add(uri)
        return True

    async def list_resources(self):
        if self._guidance.current is None or not self._registered_resource_uris:
            await anyio.to_thread.run_sync(self.sync_resources)
        return await super().list_resources()


def _error_result(error: Exception) -> CallToolResult:
    if isinstance(error, StudioError):
        detail = error.result()
    elif isinstance(error, OSError):
        detail = dict(code='local_io', message=str(error))
    else:
        detail = dict(code='invalid_arguments', message=str(error))
    return CallToolResult(
        is_error=True,
        content=[TextContent(type='text', text=json.dumps({'error': detail}))],
        structured_content={'error': detail},
    )


def _safe(function):
    is_async = inspect.iscoroutinefunction(function)

    @functools.wraps(function)
    async def call(*args, **kwargs):
        try:
            if is_async:
                return await function(*args, **kwargs)
            return await anyio.to_thread.run_sync(lambda: function(*args, **kwargs))
        except (StudioError, OSError, ValueError, KeyError, TypeError) as error:
            return _error_result(error)

    return call


def _register_prompts(server: MCPServer) -> None:
    @server.prompt(
        name='author_story',
        title='Author H3 Story, Cast & Timeline',
        description='Guide an agent through reading H3 authoring skills, configuring Cast and Story brief, and writing or expanding a full story timeline.',
    )
    def author_story(premise: str, target_seconds: int = 30, project_id: str = '') -> str:
        target_note = (
            f'Inspect existing native project `{project_id}` with `h3_get_project` first.'
            if project_id else
            'List existing projects via `h3_list_projects` or `h3_library_search`, or pick/create the target project.'
        )
        return (
            'Follow this workflow for H3 Continuity Studio story and Cast authoring:\n'
            '1. Call `h3_capabilities` and read `skill://h3-continuity-video/SKILL.md` + `skill://h3-continuity-story/SKILL.md` via `h3_read_guidance`.\n'
            f'2. {target_note}\n'
            '3. Check AI writer settings with `h3_story_settings_get` and templates with `h3_story_templates`.\n'
            f'4. Set the creative brief on `timeline.story` (premise: "{premise}", `total_seconds: {target_seconds}`, `pacing`, `format`, `dialogue_mode`, `audio_mood`, and `prompt_detail: "advanced"` when authoring in advanced mode) and optional visual style / Cast entities directly via `h3_timeline_edit` (`set_story`, `set_bible_style`, `upsert_cast_entity`, `remove_cast_entity`, `set_box_cast`, `set_box_schedule`).\n'
            '5. Author clips as structured `prompt_spec` v1 JSON (never raw `prompt` strings for new or advanced-mode clips): generate via `h3_story_run` passing `advanced=True` for advanced mode (`action="write"` with `scope="full"|"empty_prompts"|"unrendered"`, `total_seconds`, `pacing`, `clip_count`, `update_cast=True`; `action="outline"` then `action="expand"`; `action="cast"` `mode="sync"|"generate"|"extract"`; or `action="ripple"`), OR author/update clips directly via `h3_timeline_edit` (`set_prompt_spec` / `patch_prompt_spec` with `advanced: true`). Strict camera isolation: put ALL framing, shot size, angle, lens, 1- or 2-axis camera movement, focus, bokeh, and depth-of-field wording ONLY inside `shots[].composition` and `shots[].camera_chain` — NEVER spill camera/lens/focus/bokeh phrasing into `summary`, `style`, `subject_definitions`, `retention_analysis`, `shots[].style`, `subject_state`, `action_chain`, `environment_feedback`, `lighting`, `continuity`, or `overall_soundscape`.\n'
            '6. Poll async Story/Cast jobs with `h3_job_status(wait_seconds=15)`. Job outputs are proposals until explicitly persisted via `h3_save_project` or `h3_timeline_edit`; inspect any returned `prompt_warnings` on save immediately and fix flagged fields. Use `h3_story_bible_status` / `h3_story_bible_update` (`apply` with optional `links`, or `assign`) when syncing `<Subject N>` prompt bindings.\n'
            '7. Run `h3_prompt_fields` on every clip before rendering to confirm zero `summary_camera_leak`, `non_camera_field_camera_leak`, `camera_height_clash`, `camera_axis_clash`, `dof_focus_clash`, `static_camera_motion_clash`, `unbound_subject_ref`, or `unsolicited_screen_fx` warnings.'
        )

    @server.prompt(
        name='render_and_review',
        title='Plan, Render & Visually Review Video',
        description='Safely plan one unit, submit render under a durable request_key, poll progress, and visually inspect output.',
    )
    def render_and_review(project_id: str, timeline_node: str = '1', selection_kind: str = 'all') -> str:
        return (
            f'Plan and render project `{project_id}` (timeline_node `{timeline_node}`, selection `{selection_kind}`):\n'
            '1. Read the project with `h3_get_project` and verify `execution_ready` is true and check `revision`.\n'
            '2. Call `h3_plan_video` first (read-only). If `plan.blocked` is true, inspect `plan.preflight` and confirm continuity rebuild before passing `rebuild_continuity`.\n'
            '3. Submit with `h3_render_video` using a unique durable `request_key` and the returned `plan_sha256`.\n'
            '4. Wait for completion with `h3_job_status(job=..., wait_seconds=30)` (repeat if still running; never resubmit with a new key on uncertainty).\n'
            '5. Inspect status via `h3_timeline_status`, extract a frame (`h3_extract_frame`) or view thumbnails (`h3_view_image`), and build preview/master video via `h3_timeline_build_video`.'
        )

    @server.prompt(
        name='continuity_audit',
        title='Audit Project Continuity & Prompt Structure',
        description='Inspect rendered takes, Cast/Bible consistency, prompt fields, and continuity check proposals.',
    )
    def continuity_audit(project_id: str, timeline_node: str = '1') -> str:
        return (
            f'Audit continuity for native project `{project_id}` (timeline_node `{timeline_node}`):\n'
            '1. Read `h3_get_project` and `h3_timeline_status` to inspect all boxes, layers, patches, and rendered takes.\n'
            '2. Call `h3_story_bible_status` to review Cast entity assignments and `h3_references_catalog` to inspect Cast reference readiness.\n'
            '3. Run `h3_prompt_fields` on each clip to spot unstructured text or malformed cues.\n'
            '4. Optionally run `h3_story_run(action="check", ...)` and poll with `h3_job_status(wait_seconds=20)` for visual continuity feedback.\n'
            '5. Inspect frames with `h3_extract_frame` + `h3_view_image` and report concrete fixes before saving changes.'
        )


def create_server(client, guidance=None, state_dir=None):
    guidance = guidance or Guidance(client)
    server = H3MCPServer(
        guidance,
        name='h3-continuity',
        version='0.2.0',
        extensions=[SkillsExtension(guidance)],
        instructions=(
            'Read skill://h3-continuity-video/SKILL.md first (or h3_read_guidance). Use saved target identities. '
            'Editable whole authored documents use document_json strings to preserve exact uint64 seeds; use h3_timeline_edit for typed NLE edits. '
            'No browser synchronization. Async Story/still results are proposals until explicitly saved; retain request keys and job handles.'
        ),
    )
    # Best-effort initial resource registration; never fail startup if ComfyUI is offline.
    server.sync_resources()

    @server.resource('skill://{skill}/{+path}')
    async def skill_file(skill: str, path: str) -> str | bytes:
        try:
            raw, mime = await anyio.to_thread.run_sync(guidance.read, f'skill://{skill}/{path}')
            return raw.decode('utf-8') if mime.startswith('text/') or mime == 'application/json' else raw
        except StudioError as error:
            raise MCPError(-32602 if error.code == 'unknown_resource' else -32603, str(error)) from error

    @server.resource('h3c://{section}/{+path}')
    async def guide_file(section: str, path: str) -> str | bytes:
        try:
            raw, mime = await anyio.to_thread.run_sync(guidance.read, f'h3c://{section}/{path}')
            return raw.decode('utf-8') if mime.startswith('text/') or mime == 'application/json' else raw
        except StudioError as error:
            raise MCPError(-32602 if error.code == 'unknown_resource' else -32603, str(error)) from error

    tools = StudioTools(client, guidance, state_dir)
    for name, spec in sorted(tools.tool_specs().items()):
        server.add_tool(
            _safe(spec.fn),
            name=name,
            structured_output=spec.structured_output,
            annotations=spec.annotations,
        )

    _register_prompts(server)
    return server
