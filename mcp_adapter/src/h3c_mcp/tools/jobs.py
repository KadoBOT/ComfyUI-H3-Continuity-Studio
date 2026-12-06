"""Async job status polling (with optional bounded wait + MCP progress), cancel, resume, and abandon."""
import time
from typing import Any
from urllib.parse import quote

import anyio
from mcp.server.mcpserver import Context
from pydantic import Field

from ..context import PREFIX, JobHandle
from ..transport import StudioError
from .registry import ToolGroup, studio_tool

_ACTIVE_STATES = frozenset({'accepted', 'queued', 'running', 'submitting'})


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
        """Poll job status once (or wait up to 60s with MCP progress notifications). Never submits new work."""
        started = time.monotonic()
        result = await anyio.to_thread.run_sync(lambda: self._poll_once(job, include_history=include_history))
        if wait_seconds <= 0 or result.get('state') not in _ACTIVE_STATES:
            return result

        deadline = started + float(wait_seconds)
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
            await anyio.sleep(min(0.5, remaining))
            result = await anyio.to_thread.run_sync(lambda: self._poll_once(job, include_history=include_history))
        return result

    @studio_tool(
        'h3_cancel_job',
        read_only=False,
        destructive=False,
        idempotent=True,
        open_world=False,
        routes=('POST /h3c/api/v1/jobs/{job_id}/cancel', 'POST /h3c/story/cancel'),
    )
    def h3_cancel_job(self, job: JobHandle) -> dict[str, Any]:
        """Request scoped cancellation of a managed or Story job. Never clears the global ComfyUI queue."""
        if job.kind != 'managed':
            return self.native_jobs.cancel(job)
        return self.post(PREFIX + '/jobs/' + quote(job.id, safe='') + '/cancel', {})

    @studio_tool(
        'h3_resume_job',
        read_only=False,
        destructive=False,
        idempotent=True,
        open_world=False,
        routes=('POST /h3c/api/v1/jobs/{job_id}/resume',),
    )
    def h3_resume_job(self, job: JobHandle) -> dict[str, Any]:
        """Reconcile retained evidence for a held job without rerunning failed or uncertain work."""
        if job.kind != 'managed':
            return self.native_jobs.status(job)
        return self.post(PREFIX + '/jobs/' + quote(job.id, safe='') + '/resume', {})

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
