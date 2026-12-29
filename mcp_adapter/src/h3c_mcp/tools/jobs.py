"""Async job status polling (with optional bounded wait + MCP progress), cancel, resume, abandon, and server batch control."""
import time
from typing import Any, Literal
from urllib.parse import quote, urlencode

import anyio
from mcp.server.mcpserver import Context
from pydantic import Field

from ..context import PREFIX, JobHandle
from ..transport import StudioError
from .registry import ToolGroup, studio_tool

_ACTIVE_STATES = frozenset({'accepted', 'queued', 'running', 'submitting'})
_POLL_INITIAL_INTERVAL = 0.5
_POLL_MAX_INTERVAL = 5.0
_POLL_BACKOFF_FACTOR = 2.0


def _require_batch_id(batch_id: str | None, action: str) -> str:
    cleaned = batch_id.strip() if isinstance(batch_id, str) else ''
    if not cleaned:
        raise StudioError(f'action="{action}" requires a non-empty batch_id.', code='invalid_arguments')
    return cleaned


class JobTools(ToolGroup):
    category = 'jobs'

    def _poll_once(self, job: JobHandle, *, include_history: bool = False) -> dict[str, Any]:
        if job.kind != 'managed':
            return self.native_jobs.status(job, include_history=include_history)
        data = self.client.json(PREFIX + '/jobs/' + quote(job.id, safe=''))
        return dict(
            job=job.model_dump(exclude_none=True),
            state=data['state'],
            data=data,
            blocked_by=data.get('blocked_by'),
            artifacts=data.get('artifacts', []),
        )

    @studio_tool(
        'h3_job_status',
        read_only=True,
        destructive=False,
        idempotent=True,
        open_world=False,
        routes=(
            'GET /h3c/api/v1/jobs/{job_id}',
            'GET /h3c/story/job',
            'GET /h3c/timeline/batches/{id}',
            'POST /h3c/stills/result',
            'POST /h3c/reference-assets/result',
            'GET /history/{id}',
            'GET /queue',
        ),
    )
    async def h3_job_status(
        self,
        job: JobHandle,
        wait_seconds: int = Field(0, ge=0, le=60),
        include_history: bool = False,
        ctx: Context | None = None,
    ) -> dict[str, Any]:
        """Poll job status once (or wait up to 60s with MCP progress notifications). Server batch handles (`kind='batch'`) poll `/h3c/timeline/batches/{id}` directly without a local receipt and stop waiting once paused or terminal. Never submits new work."""
        started = time.monotonic()
        result = await anyio.to_thread.run_sync(lambda: self._poll_once(job, include_history=include_history))
        if wait_seconds <= 0 or result.get('state') not in _ACTIVE_STATES:
            return result

        deadline = started + float(wait_seconds)
        interval = _POLL_INITIAL_INTERVAL
        while result.get('state') in _ACTIVE_STATES:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            elapsed = min(float(wait_seconds), time.monotonic() - started)
            if ctx is not None:
                try:
                    await ctx.report_progress(elapsed, float(wait_seconds), f"Job {job.id}: {result.get('state')}")
                except Exception:
                    pass
            await anyio.sleep(min(interval, remaining))
            interval = min(_POLL_MAX_INTERVAL, interval * _POLL_BACKOFF_FACTOR)
            result = await anyio.to_thread.run_sync(lambda: self._poll_once(job, include_history=include_history))
        return result

    @studio_tool(
        'h3_cancel_job',
        read_only=False,
        destructive=False,
        idempotent=True,
        open_world=False,
        routes=(
            'POST /h3c/api/v1/jobs/{job_id}/cancel',
            'POST /h3c/story/cancel',
            'POST /h3c/timeline/batches/{id}/cancel',
        ),
    )
    def h3_cancel_job(self, job: JobHandle) -> dict[str, Any]:
        """Request scoped cancellation of a managed, Story, or server batch job. Never clears the global ComfyUI queue."""
        if job.kind != 'managed':
            return self.native_jobs.cancel(job)
        return self.post(PREFIX + '/jobs/' + quote(job.id, safe='') + '/cancel', {})

    @studio_tool(
        'h3_resume_job',
        read_only=False,
        destructive=False,
        idempotent=True,
        open_world=False,
        routes=(
            'POST /h3c/api/v1/jobs/{job_id}/resume',
            'POST /h3c/timeline/batches/{id}/resume',
        ),
    )
    def h3_resume_job(self, job: JobHandle, skip_failed: bool = False) -> dict[str, Any]:
        """Resume a paused server batch job (retrying or with skip_failed=True skipping a failed/interrupted step) or reconcile retained evidence for a held job without rerunning failed or uncertain work."""
        if skip_failed and job.kind != 'batch':
            raise StudioError(
                'skip_failed=True is only supported for batch job handles (kind="batch").',
                code='invalid_arguments',
            )
        if job.kind != 'managed':
            return self.native_jobs.resume(job, skip_failed=skip_failed)
        return self.post(PREFIX + '/jobs/' + quote(job.id, safe='') + '/resume', {})

    @studio_tool(
        'h3_batch_jobs',
        read_only=False,
        destructive=False,
        idempotent=True,
        open_world=False,
        routes=(
            'GET /h3c/timeline/batches',
            'GET /h3c/timeline/batches/{id}',
            'POST /h3c/timeline/batches/{id}/pause',
            'POST /h3c/timeline/batches/{id}/resume',
            'POST /h3c/timeline/batches/{id}/cancel',
        ),
    )
    def h3_batch_jobs(
        self,
        action: Literal['list', 'get', 'pause', 'resume', 'cancel'],
        batch_id: str | None = None,
        sequence: str | None = None,
        immediate: bool = False,
        include_finished: bool = False,
        skip_failed: bool = False,
    ) -> dict[str, Any]:
        """List, inspect, pause (graceful after current clip or immediate=True), resume (retrying or with skip_failed=True skipping a failed/interrupted step), or cancel server-side Studio batch renders without requiring a target or local receipt."""
        if action == 'list':
            params: dict[str, str] = {}
            if sequence:
                params['sequence'] = sequence
            if include_finished:
                params['include_finished'] = '1'
            path = '/h3c/timeline/batches' + (('?' + urlencode(params)) if params else '')
            return self.client.json(path)
        ident = _require_batch_id(batch_id, action)
        base = '/h3c/timeline/batches/' + quote(ident, safe='')
        if action == 'get':
            return self.client.json(base)
        if action == 'pause':
            return self.post(base + '/pause', {'immediate': bool(immediate)})
        if action == 'resume':
            payload = {'skip_failed': True} if skip_failed else {}
            return self.post(base + '/resume', payload)
        if action == 'cancel':
            return self.post(base + '/cancel', {})
        raise StudioError(f'Unsupported batch job action: {action!r}.', code='invalid_arguments')

    @studio_tool(
        'h3_abandon_job',
        read_only=False,
        destructive=True,
        idempotent=True,
        open_world=False,
        routes=('POST /h3c/api/v1/jobs/{job_id}/abandon',),
    )
    def h3_abandon_job(
        self,
        job: JobHandle,
        reason: str,
        confirm_prompt_id: str | None = None,
    ) -> dict[str, Any]:
        """Human-attested close of a held managed job. Requires explicit reason and matching held prompt id."""
        if job.kind != 'managed':
            raise StudioError('Native uncertain submissions require retained evidence; do not automatically abandon them.',
                              code='unsupported_target_operation')
        return self.post(
            PREFIX + '/jobs/' + quote(job.id, safe='') + '/abandon',
            dict(reason=reason, confirm_prompt_id=confirm_prompt_id),
        )
