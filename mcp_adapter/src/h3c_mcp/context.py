"""Shared target/job models and revision-checked native context resolution."""
from typing import Any, Literal
from urllib.parse import quote

from pydantic import BaseModel, ConfigDict, Field, StrictInt, model_validator

from .transport import StudioError, encoded, parse

PREFIX = '/h3c/api/v1'
_DOMAIN_RESERVED = {'name', 'timeline', 'settings', 'workflow', 'project_id', 'client', 'timeline_node', 'prompt_id'}


class Target(BaseModel):
    model_config = ConfigDict(extra='forbid')

    kind: Literal['managed', 'native']
    id: str | None = None
    project_id: str | None = None
    timeline_node: str | None = None

    @model_validator(mode='after')
    def identity(self):
        if self.kind == 'managed' and not self.id:
            raise ValueError('Managed target needs its project id')
        if self.kind == 'native' and (not self.project_id or not self.timeline_node):
            raise ValueError('Native target needs project_id and timeline_node')
        return self

    def wire(self) -> dict[str, Any]:
        return self.model_dump(exclude_none=True)


class JobHandle(BaseModel):
    model_config = ConfigDict(extra='forbid')

    kind: Literal['managed', 'video', 'story', 'still', 'reference', 'batch']
    id: str
    target: Target | None = None
    request_key: str | None = None


class VideoSelection(BaseModel):
    model_config = ConfigDict(extra='forbid')

    kind: Literal['all', 'boxes', 'bridges', 'layers', 'patches', 'flatten'] = 'all'
    ids: list[str] = Field(default_factory=list)
    rerender: bool = False
    rebuild_continuity: dict[str, Any] | None = None
    defer_full_video: bool = False
    include_outdated: bool = False
    unfreeze_ending: bool = False
    keep_seeds: bool = False

    def wire_managed(self) -> dict[str, Any]:
        if self.unfreeze_ending:
            raise StudioError(
                'Managed projects do not support unfreeze_ending; fork to native first.',
                code='unsupported_target_operation',
            )
        if self.keep_seeds:
            raise StudioError(
                'Managed projects do not support keep_seeds; fork to native first.',
                code='unsupported_target_operation',
            )
        data: dict[str, Any] = {'kind': self.kind}
        if self.ids:
            data['ids'] = list(self.ids)
        if self.rerender:
            data['rerender'] = True
        if self.rebuild_continuity is not None:
            data['rebuild_continuity'] = self.rebuild_continuity
        return data

    def wire_native(self) -> dict[str, Any]:
        data: dict[str, Any] = {'kind': self.kind}
        if self.ids:
            data['ids'] = list(self.ids)
        if self.rerender:
            data['rerender'] = True
        if self.rebuild_continuity is not None:
            data['rebuild_continuity'] = self.rebuild_continuity
        if self.defer_full_video:
            data['defer_full_video'] = True
        if self.include_outdated:
            data['include_outdated'] = True
        if self.unfreeze_ending:
            data['unfreeze_ending'] = True
        if self.keep_seeds:
            data['keep_seeds'] = True
        return data


def parse_json_object(text: str) -> dict[str, Any]:
    try:
        value = parse(text)
        if not isinstance(value, dict):
            raise ValueError()
        return value
    except (ValueError, UnicodeError) as error:
        raise StudioError('Supply a finite JSON object string.', code='invalid_document') from error


def parse_uint64_seed(value: int | str) -> int:
    if isinstance(value, bool):
        raise StudioError('Seed must be an integer between 0 and 2^64-1.', code='invalid_arguments')
    if isinstance(value, str):
        stripped = value.strip()
        if not stripped.isdigit():
            raise StudioError('Seed string must contain decimal digits only.', code='invalid_arguments')
        parsed = int(stripped)
    elif isinstance(value, int):
        parsed = value
    else:
        raise StudioError('Seed must be an integer or decimal string.', code='invalid_arguments')
    if not 0 <= parsed <= (2**64 - 1):
        raise StudioError('Seed must be in [0, 2^64 - 1].', code='invalid_arguments')
    return parsed


def managed_project_path(target: Target, suffix: str = '') -> str:
    if target.kind != 'managed':
        raise StudioError('Use the native saved-workflow operation for this target.', code='unsupported_target_operation')
    return PREFIX + '/projects/' + quote(target.id, safe='') + suffix


def managed_revision(revision: dict[str, Any] | None) -> int:
    if not isinstance(revision, dict) or set(revision) != {'project'} or type(revision['project']) is not int:
        raise StudioError('Use the current managed project revision.', code='revision_conflict')
    return revision['project']


def managed_view(project: dict[str, Any]) -> dict[str, Any]:
    fields = {key: project[key] for key in ('name', 'timeline', 'settings', 'assets', 'consumer', 'semantic_boxes') if key in project}
    return dict(
        target={'kind': 'managed', 'id': project['id']},
        revision={'project': project['revision']},
        document_json=encoded(fields).decode(),
        inspection=project.get('inspection', {}),
        status=project.get('status', {}),
        execution_ready=True,
        profile=project.get('profile'),
        profile_sha256=project.get('profile_sha256'),
        sequence=project.get('sequence'),
        active_job=project.get('active_job'),
    )


class NativeContextHelper:
    """Shared revision-checked native project context loader used by tools and NativeJobs."""

    def __init__(self, client):
        self.client = client

    def context(self, target: Target, revision: dict[str, StrictInt] | None, operation: str) -> dict[str, Any]:
        if target.kind != 'native':
            raise StudioError('This operation is native-only; deliberately export/fork first if needed.',
                              code='unsupported_target_operation')
        if revision is None:
            raise StudioError('Read the current project revision first.', code='revision_conflict')
        return self.client.json('/h3c/agent/projects/context', method='POST',
                                body=dict(target=target.wire(), expected_revision=revision, operation=operation))

    def domain(self, target: Target, revision: dict[str, StrictInt] | None, arguments: dict[str, Any] | None = None,
               *, execution: bool = False) -> tuple[dict[str, Any], dict[str, Any]]:
        args = arguments or {}
        if _DOMAIN_RESERVED & args.keys():
            raise StudioError('Project identity and saved context cannot be overridden.', code='invalid_arguments')
        ctx = self.context(target, revision, 'domain' if execution else 'saved')
        body = dict(
            name=ctx['name'],
            timeline=encoded(ctx['timeline']).decode(),
            settings=ctx['settings'],
            project_id=target.project_id,
            timeline_node=target.timeline_node,
            workflow=ctx['workflow'],
        )
        return ctx, {**body, **args}
