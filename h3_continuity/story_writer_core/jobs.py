"""WriterJob / WriterJobs background job manager and request resolvers."""

import asyncio
import copy
import json
import logging
from .. import project_store
import secrets
from .. import still_prompt_preparation
from .. import story_check
from .. import story_vram
import time
import traceback
from .schemas import (
    BUSY,
    KEEP_SECONDS,
    MAX_PLANNED_BOXES,
    MAX_TOTAL_SECONDS,
    VALID_CAST_MODES,
    VALID_PACINGS,
    VALID_WRITE_SCOPES,
)
from .prompt_blocks import (
    _rendered_box_ids_from_sequence,
    _resolve_sequence_from_snapshot,
)
from .outline import (
    outline,
)
from .clip_expand import (
    expand_clip,
    ripple_downstream,
)
from .cast_convert import (
    generate_cast,
    write_story,
)

def _resolve_timeline_from_body(body: dict) -> tuple[dict, str | None]:
    project_id = str(body.get("project_id") or "").strip()
    raw_timeline = body.get("timeline")
    raw_seq = body.get("sequence")
    sequence = raw_seq.strip() if isinstance(raw_seq, str) and raw_seq.strip() else None

    if raw_timeline is None and project_id:
        current = project_store.load_current(project_id)
        if current is None:
            raise ValueError(f"Project {project_id!r} not found.")
        raw_timeline = current.get("timeline")
        if sequence is None:
            cur_seq = current.get("sequence")
            sequence = cur_seq.strip() if isinstance(cur_seq, str) and cur_seq.strip() else None
    elif sequence is None and project_id:
        current = project_store.load_current(project_id)
        if isinstance(current, dict):
            cur_seq = current.get("sequence")
            sequence = cur_seq.strip() if isinstance(cur_seq, str) and cur_seq.strip() else None

    if sequence is None:
        snapshot = _resolve_snapshot_from_body(body)
        sequence = _resolve_sequence_from_snapshot(snapshot, body.get("timeline_id"))

    if isinstance(raw_timeline, str):
        try:
            raw_timeline = json.loads(raw_timeline)
        except json.JSONDecodeError as err:
            raise ValueError(f"timeline JSON could not be parsed: {err.msg}") from None
    if not isinstance(raw_timeline, dict):
        raise ValueError("Request needs a timeline JSON object (or a valid project_id).")
    return raw_timeline, sequence


def _resolve_snapshot_from_body(body: dict) -> dict | None:
    for key in ("snapshot", "prompt"):
        val = body.get(key)
        if isinstance(val, dict):
            return val
    workflow = body.get("workflow")
    if isinstance(workflow, dict):
        if isinstance(workflow.get("workflow_api"), dict):
            return workflow["workflow_api"]
        if any(isinstance(v, dict) and "class_type" in v for v in workflow.values()):
            return workflow
    project_id = str(body.get("project_id") or "").strip()
    if project_id:
        snap = project_store.load_workflow_snapshot(project_id)
        if isinstance(snap, dict) and isinstance(snap.get("workflow_api"), dict):
            return snap["workflow_api"]
    return None


class WriterJob:
    """One background Story job (`outline`, `expand`, `ripple`, `write`, `cast`, or `still_prompts`)."""

    def __init__(self, kind: str, project_id: str = "", request_id: str | None = None, client: str = ""):
        self.id = secrets.token_urlsafe(12)
        self.kind = kind
        self.project_id = project_id
        self.request_id = str(request_id).strip() if request_id else ""
        self.client = str(client or "")
        self.state = "running"
        self.progress = f"Starting {kind}..."
        self.stage = ""
        self.current = 0
        self.total = 0
        self.message = self.progress
        self.notes = []
        self.result = None
        self.error = None
        self.task = None
        self.ended = None
        self.ctx = None
        self.comfy = None
        self.still_plan = None

    def report(
        self,
        message: str,
        *,
        stage: str | None = None,
        current: int | None = None,
        total: int | None = None,
    ):
        text = str(message)
        self.progress = text
        self.message = text
        if stage is not None:
            self.stage = str(stage)
        if current is not None:
            self.current = int(current)
        if total is not None:
            self.total = int(total)

    def view(self) -> dict:
        payload = {
            "id": self.id,
            "kind": self.kind,
            "state": self.state,
            "progress": self.progress,
            "stage": self.stage,
            "current": self.current,
            "total": self.total,
            "message": self.message,
            "notes": list(self.notes),
        }
        if self.project_id:
            payload["project_id"] = self.project_id
        if self.request_id:
            payload["request_id"] = self.request_id
        if self.kind == "still_prompts" and isinstance(self.still_plan, dict) and "source" in self.still_plan:
            payload["source"] = copy.deepcopy(self.still_plan["source"])
        if self.result is not None:
            payload["result"] = self.result
        if self.error is not None:
            payload["error"] = self.error
        return payload


class WriterJobs:
    """Manages active & recent Story jobs (`outline`, `expand`, `ripple`, `write`, `cast`, `check`, `still_prompts`)."""

    def __init__(self, keep: int = KEEP_SECONDS, comfy=None):
        self.keep = keep
        self.comfy = comfy or story_vram.Comfy()
        self.jobs: dict[str, object] = {}
        self.updated = lambda job: None

    def forget(self):
        now = time.monotonic()
        self.jobs = {
            jid: job for jid, job in self.jobs.items()
            if job.ended is None or now - job.ended < self.keep
        }

    def busy(self):
        running = next((job for job in self.jobs.values() if job.state == "running"), None)
        if running is not None:
            return {"ok": False, "error": BUSY}
        return None

    def _build_ctx(self, body: dict, job: WriterJob, sequence: str | None) -> dict:
        return {
            "snapshot": _resolve_snapshot_from_body(body),
            "timeline_id": body.get("timeline_id"),
            "settings": body.get("settings") if isinstance(body.get("settings"), dict) else None,
            "comfy": self.comfy,
            "job": job,
            "sequence": sequence,
            "connected_images": body.get("connected_images"),
            "connected_audios": body.get("connected_audios"),
            "connected_videos": body.get("connected_videos"),
        }

    def _launch(self, kind: str, project_id: str, coro_factory, *, request_id=None, client="", extra_setup=None):
        job = WriterJob(kind, project_id=project_id, request_id=request_id, client=client)
        job.comfy = self.comfy
        if callable(extra_setup):
            extra_setup(job)
        self.jobs[job.id] = job

        async def _runner():
            try:
                result = await coro_factory(job)
                if isinstance(result, dict):
                    for note in result.get("notes") or ():
                        if note not in job.notes:
                            job.notes.append(note)
                job.result = result
                partial = bool(isinstance(result, dict) and result.get("failed"))
                job.state = "partial" if partial else "done"
                done_msg = "Done with warnings." if partial else "Done."
                job.progress = done_msg
                job.message = done_msg
            except asyncio.CancelledError:
                job.state = "cancelled"
                job.progress = "Cancelled."
                job.message = "Cancelled."
            except ValueError as err:
                job.state = "failed"
                job.error = str(err)
                job.progress = "Failed."
                job.message = "Failed."
            except Exception:
                logging.error("H3 Story writer (%s) failed.\n%s", kind, traceback.format_exc())
                job.state = "failed"
                job.error = "Story writer failed unexpectedly; check the ComfyUI console for details."
                job.progress = "Failed."
                job.message = "Failed."
            finally:
                job.ended = time.monotonic()
                self.updated(job)

        job.task = asyncio.get_running_loop().create_task(_runner())

        def _on_done(task):
            if task.cancelled() and job.state == "running":
                job.state = "cancelled"
                job.progress = "Cancelled."
                job.message = "Cancelled."
                job.ended = time.monotonic()
                self.updated(job)

        job.task.add_done_callback(_on_done)
        return {"ok": True, "job": job.id, "job_id": job.id, "kind": kind, "status": "running"}

    def start_outline(self, body: dict) -> dict:
        self.forget()
        refused = self.busy()
        if refused is not None:
            return refused
        try:
            if not isinstance(body, dict):
                raise ValueError("The outline request must be a JSON object.")
            tl, sequence = _resolve_timeline_from_body(body)
            raw_total = body.get("total_seconds")
            total_seconds = None if raw_total is None else float(raw_total)
            if total_seconds is not None and (total_seconds < 0 or total_seconds > MAX_TOTAL_SECONDS):
                raise ValueError(f"total_seconds must be between 0 and {MAX_TOTAL_SECONDS}.")
            raw_pacing = body.get("pacing")
            pacing = None if raw_pacing is None or raw_pacing == "" else str(raw_pacing).strip().lower()
            if pacing is not None and pacing not in VALID_PACINGS:
                raise ValueError(f"pacing must be one of {', '.join(VALID_PACINGS)}.")
            raw_cc = body.get("clip_count")
            if raw_cc is None or raw_cc == "":
                clip_count = None
            elif isinstance(raw_cc, bool):
                raise ValueError(f"clip_count must be an integer between 0 and {MAX_PLANNED_BOXES}.")
            else:
                clip_count = int(raw_cc)
                if not 0 <= clip_count <= MAX_PLANNED_BOXES:
                    raise ValueError(f"clip_count must be an integer between 0 and {MAX_PLANNED_BOXES}.")
            raw_replace = body.get("replace_existing")
            replace_existing = None if raw_replace is None else bool(raw_replace)
            update_cast = bool(True if body.get("update_cast") is None else body.get("update_cast"))
            context_frames = int(39 if body.get("context_frames") is None else body.get("context_frames"))
            if context_frames < 0:
                raise ValueError("context_frames must be non-negative.")
            raw_rendered = body.get("rendered_ids")
            rendered_ids = set(str(r) for r in raw_rendered) if isinstance(raw_rendered, (list, tuple, set)) else set()
            rendered_ids |= _rendered_box_ids_from_sequence(sequence)
        except (ValueError, TypeError) as err:
            return {"ok": False, "error": str(err)}
        project_id = str(body.get("project_id") or "").strip()
        return self._launch(
            "outline",
            project_id,
            lambda job: outline(
                tl,
                total_seconds=total_seconds,
                pacing=pacing,
                clip_count=clip_count,
                replace_existing=replace_existing,
                update_cast=update_cast,
                context_frames=context_frames,
                rendered_ids=rendered_ids,
                backend_ctx=self._build_ctx(body, job, sequence),
            ),
            request_id=body.get("request_id"),
            client=str(body.get("client") or ""),
        )

    def start_expand(self, body: dict) -> dict:
        self.forget()
        refused = self.busy()
        if refused is not None:
            return refused
        try:
            if not isinstance(body, dict):
                raise ValueError("The expand request must be a JSON object.")
            tl, sequence = _resolve_timeline_from_body(body)
            box_id = str(body.get("box_id") or "").strip()
            if not box_id:
                raise ValueError("box_id is required.")
            force = bool(body.get("force", False))
            instruction = str(body.get("instruction") or "").strip()
            update_premise = bool(body.get("update_premise", False))
            update_cast = bool(True if body.get("update_cast") is None else body.get("update_cast"))
            advanced = bool(body.get("advanced", False))
        except (ValueError, TypeError) as err:
            return {"ok": False, "error": str(err)}
        project_id = str(body.get("project_id") or "").strip()
        return self._launch(
            "expand",
            project_id,
            lambda job: expand_clip(
                tl,
                box_id,
                backend_ctx=self._build_ctx(body, job, sequence),
                force=force,
                instruction=instruction,
                update_premise=update_premise,
                update_cast=update_cast,
                advanced=advanced,
            ),
            request_id=body.get("request_id"),
            client=str(body.get("client") or ""),
        )

    def start_ripple(self, body: dict) -> dict:
        self.forget()
        refused = self.busy()
        if refused is not None:
            return refused
        try:
            if not isinstance(body, dict):
                raise ValueError("The ripple request must be a JSON object.")
            tl, sequence = _resolve_timeline_from_body(body)
            all_unexpanded = bool(body.get("all_unexpanded", False))
            from_box_id = str(body.get("from_box_id") or "").strip() or None
            if not from_box_id and not all_unexpanded:
                raise ValueError("from_box_id is required.")
            include_protected = bool(body.get("include_protected", False))
            all_later = bool(body.get("all_later", False))
            raw_adv = body.get("advanced")
            advanced = None if raw_adv is None else bool(raw_adv)
            update_cast = bool(True if body.get("update_cast") is None else body.get("update_cast"))
            raw_rendered = body.get("rendered_ids")
            rendered_ids = set(str(r) for r in raw_rendered) if isinstance(raw_rendered, (list, tuple, set)) else set()
            rendered_ids |= _rendered_box_ids_from_sequence(sequence)
        except (ValueError, TypeError) as err:
            return {"ok": False, "error": str(err)}
        project_id = str(body.get("project_id") or "").strip()
        return self._launch(
            "ripple",
            project_id,
            lambda job: ripple_downstream(
                tl,
                from_box_id,
                rendered_ids=rendered_ids,
                include_protected=include_protected,
                all_later=all_later,
                advanced=advanced,
                update_cast=update_cast,
                all_unexpanded=all_unexpanded,
                backend_ctx=self._build_ctx(body, job, sequence),
            ),
            request_id=body.get("request_id"),
            client=str(body.get("client") or ""),
        )

    def start_write(self, body: dict) -> dict:
        self.forget()
        refused = self.busy()
        if refused is not None:
            return refused
        try:
            if not isinstance(body, dict):
                raise ValueError("The write story request must be a JSON object.")
            tl, sequence = _resolve_timeline_from_body(body)
            scope = str(body.get("scope") or "full").strip().lower()
            if scope not in VALID_WRITE_SCOPES:
                raise ValueError(f"scope must be one of {', '.join(VALID_WRITE_SCOPES)}.")
            raw_total = body.get("total_seconds")
            total_seconds = None if raw_total is None else float(raw_total)
            if total_seconds is not None and (total_seconds < 0 or total_seconds > MAX_TOTAL_SECONDS):
                raise ValueError(f"total_seconds must be between 0 and {MAX_TOTAL_SECONDS}.")
            raw_pacing = body.get("pacing")
            pacing = None if raw_pacing is None or raw_pacing == "" else str(raw_pacing).strip().lower()
            if pacing is not None and pacing not in VALID_PACINGS:
                raise ValueError(f"pacing must be one of {', '.join(VALID_PACINGS)}.")
            raw_cc = body.get("clip_count")
            if raw_cc is None or raw_cc == "":
                clip_count = None
            elif isinstance(raw_cc, bool):
                raise ValueError(f"clip_count must be an integer between 0 and {MAX_PLANNED_BOXES}.")
            else:
                clip_count = int(raw_cc)
                if not 0 <= clip_count <= MAX_PLANNED_BOXES:
                    raise ValueError(f"clip_count must be an integer between 0 and {MAX_PLANNED_BOXES}.")
            raw_replace = body.get("replace_existing")
            replace_existing = None if raw_replace is None else bool(raw_replace)
            raw_adv = body.get("advanced")
            advanced = None if raw_adv is None else bool(raw_adv)
            update_cast = bool(True if body.get("update_cast") is None else body.get("update_cast"))
            context_frames = int(39 if body.get("context_frames") is None else body.get("context_frames"))
            if context_frames < 0:
                raise ValueError("context_frames must be non-negative.")
            raw_rendered = body.get("rendered_ids")
            rendered_ids = set(str(r) for r in raw_rendered) if isinstance(raw_rendered, (list, tuple, set)) else set()
            rendered_ids |= _rendered_box_ids_from_sequence(sequence)
        except (ValueError, TypeError) as err:
            return {"ok": False, "error": str(err)}
        project_id = str(body.get("project_id") or "").strip()
        return self._launch(
            "write",
            project_id,
            lambda job: write_story(
                tl,
                scope=scope,
                total_seconds=total_seconds,
                pacing=pacing,
                clip_count=clip_count,
                replace_existing=replace_existing,
                advanced=advanced,
                update_cast=update_cast,
                context_frames=context_frames,
                rendered_ids=rendered_ids,
                backend_ctx=self._build_ctx(body, job, sequence),
            ),
            request_id=body.get("request_id"),
            client=str(body.get("client") or ""),
        )

    def start_cast(self, body: dict) -> dict:
        self.forget()
        refused = self.busy()
        if refused is not None:
            return refused
        try:
            if not isinstance(body, dict):
                raise ValueError("The cast request must be a JSON object.")
            tl, sequence = _resolve_timeline_from_body(body)
            instruction = str(body.get("instruction") or "").strip()
            mode = str(body.get("mode") or "sync").strip().lower()
            if mode not in VALID_CAST_MODES:
                raise ValueError(f"mode must be one of {', '.join(VALID_CAST_MODES)}.")
            bind_clips = bool(True if body.get("bind_clips") is None else body.get("bind_clips"))
        except (ValueError, TypeError) as err:
            return {"ok": False, "error": str(err)}
        project_id = str(body.get("project_id") or "").strip()
        return self._launch(
            "cast",
            project_id,
            lambda job: generate_cast(
                tl,
                instruction=instruction,
                mode=mode,
                bind_clips=bind_clips,
                backend_ctx=self._build_ctx(body, job, sequence),
            ),
            request_id=body.get("request_id"),
            client=str(body.get("client") or ""),
        )

    def start_check(self, body: dict) -> dict:
        self.forget()
        refused = self.busy()
        if refused is not None:
            return refused
        if self.comfy.busy():
            return {"ok": False, "error": story_check.RENDERING}
        try:
            if not isinstance(body, dict):
                raise ValueError("The check request must be a JSON object.")
            ctx = story_check.read(
                body.get("prompt"),
                body.get("story"),
                body.get("boxes"),
                timeline_id=body.get("timeline_id") or body.get("timeline"),
                settings=body.get("settings"),
                sequence=body.get("sequence"),
            )
        except ValueError as err:
            return {"ok": False, "error": str(err)}
        job = story_check.CheckJob(ctx, str(body.get("client") or ""), str(body.get("project_id") or body.get("graph") or ""))
        job.agent_request_id = str(body.get("request_id") or "").strip() or None
        job.updated = lambda item: self.updated(item)
        self.jobs[job.id] = job
        job.task = asyncio.get_running_loop().create_task(story_check.run(self, job))
        return {"ok": True, "job": job.id, "timeline": ctx.timeline_id, "kind": "check"}

    def start_still_prompts(self, body: dict) -> dict:
        self.forget()
        refused = self.busy()
        if refused is not None:
            return refused
        try:
            if not isinstance(body, dict):
                raise ValueError("The still prompt request must be a JSON object.")
            ctx, prepared = still_prompt_preparation.read(body)
        except ValueError as err:
            return {"ok": False, "error": str(err)}
        project_id = str(body.get("project_id") or "").strip()

        def _setup(job):
            job.ctx = ctx
            job.still_plan = prepared
            job.report("Preparing still prompts...")

        started = self._launch(
            "still_prompts",
            project_id,
            lambda job: still_prompt_preparation.convert(job, ctx),
            request_id=body.get("request_id"),
            client=str(body.get("client") or ""),
            extra_setup=_setup,
        )
        started["timeline"] = ctx.timeline_id
        return started

    def poll(self, job_id: str, *, request_id: str | None = None) -> dict | None:
        self.forget()
        job = self.jobs.get(job_id) if job_id else None
        if job is None and request_id:
            target_req = str(request_id).strip()
            for candidate in reversed(list(self.jobs.values())):
                cand_req = getattr(candidate, "request_id", None) or getattr(candidate, "agent_request_id", None)
                if cand_req and cand_req == target_req:
                    job = candidate
                    break
        return job.view() if job is not None else None

    def cancel(self, job_id: str) -> dict | None:
        job = self.jobs.get(job_id)
        if job is None:
            return None
        if job.state != "running" or job.task is None or getattr(job, "releasing", False):
            return {"ok": False}
        job.task.cancel()
        return {"ok": True}


WRITER_JOBS = WriterJobs()

from .. import image_descriptions as _image_descriptions  # noqa: E402
_image_descriptions.register_writer_busy_check(WRITER_JOBS.busy)

