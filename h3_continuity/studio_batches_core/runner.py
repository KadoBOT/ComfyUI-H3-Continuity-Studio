"""StudioBatchRunner lifecycle controller and singleton accessor."""

from .runner_exec import (
    _handle_interrupted as _runner_handle_interrupted,
    _run_draft_video_build as _runner_run_draft_video_build,
    _schedule_draft_video_build as _runner_schedule_draft_video_build,
    _submit_current_step as _runner_submit_current_step,
    _tick_running as _runner_tick_running,
)
from typing import Any
import asyncio
from .. import batch_plan
import copy
from .. import project_store
from .. import story_vram
import sys
import uuid
from .store import (
    ACTIVE_STATES,
    BatchError,
    TERMINAL_STATES,
    _decode_json,
    _encode_json,
    _normalize_request_key,
    find_by_request_key,
    insert_batch,
    logger,
    public_summary,
    update_batch,
)
from .step_prep import (
    prepare_batch_step,
)
from .queue_helpers import (
    _SETTING_KEYS,
    _TRANSIENT_REQUEST_KEYS,
    _canonical_request_digest,
    _extract_validation_error,
    _find_active_batch_for_sequence,
    _get_next_queued_batch,
    _get_running_batch,
    _inspect_prompt_unlocked,
    _list_unfinished_batches,
    _normalize_create_payload,
    active_sequence_prompts,
    cancel_prompt,
)

class StudioBatchRunner:
    def __init__(self, instance, *, poll_interval: float = 1.0, validator=None) -> None:
        self.instance = instance
        self._poll_interval = float(poll_interval)
        self._validator = validator
        self._lock = asyncio.Lock()
        self._wake = asyncio.Event()
        self._task: asyncio.Task | None = None
        self._closing = False
        self._missing_strikes: dict[str, int] = {}
        self._bg_tasks: set[asyncio.Task] = set()

    def _emit_updated(self, summary: dict[str, Any], *, step_completed: bool = False) -> None:
        send = getattr(self.instance, "send_sync", None)
        if not callable(send):
            return
        payload = {
            "batch_id": summary["id"],
            "sequence": summary["sequence"],
            "project_id": summary["project_id"],
            "state": summary["state"],
            "mode": summary["mode"],
            "current_index": summary["current_index"],
            "completed_steps": summary["completed_steps"],
            "total_steps": summary["total_steps"],
            "current_prompt_id": summary["current_prompt_id"],
            "current_label": summary["current_label"],
            "current_step": summary.get("current_step"),
            "pause_requested": summary["pause_requested"],
            "pause_reason": summary["pause_reason"],
            "step_completed": bool(step_completed),
            "error": summary["error"],
        }
        try:
            send("h3c-batch-updated", payload, None)
        except TypeError:
            send("h3c-batch-updated", payload)
        except Exception:
            logger.debug("studio_batches: failed to broadcast h3c-batch-updated", exc_info=True)

    def _inspect_prompt(self, prompt_id: str) -> tuple[str, dict[str, Any] | None]:
        queue = self.instance.prompt_queue
        lock = getattr(queue, "mutex", None)
        if lock is not None:
            with lock:
                return _inspect_prompt_unlocked(queue, prompt_id)
        return _inspect_prompt_unlocked(queue, prompt_id)

    def _resolve_unrendered_items(
        self,
        graph: dict[str, Any],
        base_timeline: dict[str, Any],
        sequence: str,
        timeline_node: str,
        context_frames: int,
    ) -> list[dict[str, Any]]:
        settings = {key: None for key in _SETTING_KEYS}
        target_node = (graph.get("prompt") or {}).get(timeline_node)
        target_inputs = target_node.get("inputs") if isinstance(target_node, dict) else None
        ctx_input = target_inputs.get("context_frames") if isinstance(target_inputs, dict) else None
        settings["context_frames"] = None if isinstance(ctx_input, list) else context_frames
        plan_body = {
            "name": sequence,
            "timeline": _encode_json(base_timeline),
            "settings": settings,
            "workflow": graph.get("prompt") or {},
            "timeline_node": timeline_node,
            "selected_outdated": [],
        }
        plan = batch_plan.request(plan_body)
        if not isinstance(plan, dict) or not plan.get("ok"):
            message = plan.get("error") if isinstance(plan, dict) else None
            raise BatchError(
                "batch_plan_failed",
                str(message or "Could not inspect unrendered items."),
                status=400,
            )
        steps = plan.get("steps") or []
        return [s for s in steps if isinstance(s, dict) and s.get("role") == "unrendered"]

    async def _validate_step_prompt(
        self,
        *,
        batch_id: str,
        sequence: str,
        step_index: int,
        graph: dict[str, Any],
        timeline_node: str,
        prepared: dict[str, Any],
    ) -> dict[str, Any]:
        prompt = copy.deepcopy(graph.get("prompt") or {})
        outputs = list(graph.get("outputs") or [])
        workflow_meta = copy.deepcopy(graph.get("workflow"))

        target = prompt.get(timeline_node)
        if not isinstance(target, dict) or target.get("class_type") != "H3C_Timeline":
            raise BatchError(
                "invalid_batch",
                f"Prompt node {timeline_node!r} must be an H3C_Timeline node.",
                status=422,
            )
        inputs = target.setdefault("inputs", {})
        if not isinstance(inputs.get("timeline"), str):
            raise BatchError(
                "invalid_batch",
                f"Prompt node {timeline_node!r} must have a JSON string 'timeline' input.",
                status=422,
            )

        effective_tl = copy.deepcopy(prepared["timeline"])
        for key in _TRANSIENT_REQUEST_KEYS:
            effective_tl.pop(key, None)
        effective_tl.update(prepared["request"])
        inputs["timeline"] = _encode_json(effective_tl)

        prompt_id = str(uuid.uuid4())
        extra_data: dict[str, Any] = {
            "h3c_batch": {
                "batch_id": batch_id,
                "sequence": sequence,
                "step_index": step_index,
            },
        }
        if workflow_meta is not None:
            extra_data["extra_pnginfo"] = {"workflow": workflow_meta}

        payload = {
            "prompt_id": prompt_id,
            "prompt": prompt,
            "partial_execution_targets": outputs,
            "extra_data": extra_data,
        }
        trigger = getattr(self.instance, "trigger_on_prompt", None)
        if callable(trigger):
            # Suppress story_vram's release-gate hook during validation without touching
            # native_queue._internal_validation so Managed API admission() still runs.
            with story_vram.suppress_prompt_hook():
                data = trigger(payload)
            if not isinstance(data, dict) or not isinstance(data.get("prompt"), dict) or not data["prompt"]:
                raise BatchError(
                    "prompt_rejected",
                    "ComfyUI prompt hooks rejected this batch step.",
                    status=422,
                )
            effective_prompt = data["prompt"]
            effective_outputs = list(data.get("partial_execution_targets") or outputs)
            effective_extra = copy.deepcopy(data.get("extra_data") or extra_data)
            prompt_id = str(data.get("prompt_id") or prompt_id)
        else:
            effective_prompt = prompt
            effective_outputs = outputs
            effective_extra = extra_data

        # Never bind server-side batch prompts to a browser tab client_id.
        effective_extra.pop("client_id", None)

        replace_mgr = getattr(self.instance, "node_replace_manager", None)
        if replace_mgr is not None and callable(getattr(replace_mgr, "apply_replacements", None)):
            replace_mgr.apply_replacements(effective_prompt)

        sensitive: dict[str, Any] = {}
        if self._validator is not None:
            valid = await self._validator(prompt_id, effective_prompt, effective_outputs)
        else:
            import execution

            for key in getattr(execution, "SENSITIVE_EXTRA_DATA_KEYS", ()):
                if key in effective_extra:
                    sensitive[key] = effective_extra.pop(key)
            valid = await execution.validate_prompt(prompt_id, effective_prompt, effective_outputs)

        if not valid or not valid[0]:
            err_obj = _extract_validation_error(
                valid[1] if valid and len(valid) > 1 else None,
                valid[3] if valid and len(valid) > 3 else None,
                step_index=step_index,
            )
            raise BatchError(
                "validation_failed",
                err_obj["message"],
                status=422,
                details={"diagnostics": err_obj},
            )

        outputs_to_execute = list(valid[2]) if len(valid) > 2 and valid[2] is not None else effective_outputs
        return {
            "prompt_id": prompt_id,
            "prompt": effective_prompt,
            "extra_data": effective_extra,
            "outputs_to_execute": outputs_to_execute,
            "sensitive": sensitive,
        }

    async def start(self) -> None:
        if self._task is not None and not self._task.done():
            return
        self._closing = False
        await self.recover_on_startup()
        self._task = asyncio.create_task(self._run(), name="h3c-studio-batches")

    async def _run(self) -> None:
        while not self._closing:
            try:
                progressed = await self.tick()
            except Exception:
                logger.exception("studio_batches: tick failed")
                progressed = False
            if not progressed:
                self._wake.clear()
                if self._closing:
                    break
                try:
                    await asyncio.wait_for(self._wake.wait(), timeout=self._poll_interval)
                except asyncio.TimeoutError:
                    pass

    async def close(self) -> None:
        self._closing = True
        self._wake.set()
        task = self._task
        self._task = None
        if task is not None and task is not asyncio.current_task():
            try:
                await task
            except asyncio.CancelledError:
                pass
        bg_tasks = [bg for bg in list(self._bg_tasks) if not bg.done()]
        for bg in bg_tasks:
            bg.cancel()
        if bg_tasks:
            await asyncio.gather(*bg_tasks, return_exceptions=True)

    async def recover_on_startup(self) -> list[dict[str, Any]]:
        """Pause all unfinished running/queued batches on boot without submitting any prompts."""
        recovered: list[dict[str, Any]] = []
        async with self._lock:
            rows = await asyncio.to_thread(_list_unfinished_batches)
            for row in rows:
                steps = copy.deepcopy(row["steps"])
                idx = int(row["current_index"])
                if 0 <= idx < len(steps) and steps[idx].get("state") in ("running", "queued"):
                    steps[idx]["state"] = "pending"
                    steps[idx]["prompt_id"] = None
                    steps[idx]["error"] = None
                summary = await asyncio.to_thread(
                    update_batch,
                    row["id"],
                    {
                        "state": "paused",
                        "current_prompt_id": None,
                        "pause_requested": False,
                        "cancel_requested": False,
                        "pause_reason": "server_restarted",
                        "steps": steps,
                    },
                )
                self._missing_strikes.pop(row["id"], None)
                self._emit_updated(summary, step_completed=False)
                recovered.append(summary)
        return recovered

    async def create_batch(
        self,
        body: dict[str, Any],
        *,
        request_key: str | None = None,
    ) -> tuple[dict[str, Any], bool]:
        """Validate Step 0 synchronously, persist a new batch, and kick the coordinator."""
        if not isinstance(body, dict):
            raise BatchError("invalid_batch", "Batch request must be a JSON object.", status=400)

        eff_key = _normalize_request_key(request_key) or _normalize_request_key(body.get("request_key"))
        request_digest = _canonical_request_digest(body) if eff_key is not None else None

        # Fast-path idempotency check BEFORE Step 0 validation (atomic check still runs inside insert_batch).
        if eff_key is not None:
            existing = await asyncio.to_thread(find_by_request_key, eff_key)
            if existing is not None:
                if existing["request_digest"] == request_digest:
                    return public_summary(existing, include_steps=True), False
                raise BatchError(
                    "idempotency_conflict",
                    f"Request key {eff_key!r} was already used with a different batch payload.",
                    status=409,
                )

        normalized = _normalize_create_payload(body)

        # Reject duplicate active batch before spending time validating Step 0.
        existing_active = await asyncio.to_thread(_find_active_batch_for_sequence, normalized["sequence"])
        if existing_active is not None:
            raise BatchError(
                "sequence_batch_active",
                f"Sequence {normalized['sequence']!r} already has an active batch ({existing_active['id']}).",
                status=409,
                details={"batch": existing_active},
            )

        # Synchronous Step 0 preparation & validation without committing any mutations.
        if normalized["mode"] == "unrendered":
            remaining = await asyncio.to_thread(
                self._resolve_unrendered_items,
                normalized["graph"],
                normalized["base_timeline"],
                normalized["sequence"],
                normalized["timeline_node"],
                normalized["context_frames"],
            )
            if not remaining:
                raise BatchError("nothing_to_render", "No unrendered items remain to render.", status=400)
            step0 = {k: v for k, v in remaining[0].items() if k != "unfreeze_ending"}
            defer0 = len(remaining) > 1 and len(normalized["steps"]) > 1
            prepared0 = prepare_batch_step(
                normalized["base_timeline"],
                step0,
                context_frames=normalized["context_frames"],
                defer_full_video=defer0,
            )
        else:
            prepared0 = prepare_batch_step(
                normalized["base_timeline"],
                normalized["steps"][0],
                context_frames=normalized["context_frames"],
            )

        batch_id = uuid.uuid4().hex[:16]
        await self._validate_step_prompt(
            batch_id=batch_id,
            sequence=normalized["sequence"],
            step_index=0,
            graph=normalized["graph"],
            timeline_node=normalized["timeline_node"],
            prepared=prepared0,
        )

        record = {
            "id": batch_id,
            "sequence": normalized["sequence"],
            "project_id": normalized["project_id"],
            "title": normalized["title"],
            "state": "queued",
            "mode": normalized["mode"],
            "timeline_node": normalized["timeline_node"],
            "context_frames": normalized["context_frames"],
            "total_steps": len(normalized["steps"]),
            "request_key": eff_key,
            "request_digest": request_digest,
            "steps": normalized["steps"],
            "graph": normalized["graph"],
            "base_timeline": normalized["base_timeline"],
        }
        summary, created = await asyncio.to_thread(insert_batch, record)
        if not created:
            return summary, False

        self._emit_updated(summary, step_completed=False)
        self._wake.set()
        await self.tick()
        fresh = await asyncio.to_thread(get_batch, summary["id"], include_graph=False)
        return (fresh if fresh is not None else summary), True

    async def list_batches(
        self,
        *,
        sequence: str | None = None,
        include_finished: bool = False,
    ) -> dict[str, Any]:
        batches = await asyncio.to_thread(
            list_batches,
            sequence=sequence,
            include_finished=include_finished,
        )
        active_batch_id = next((b["id"] for b in batches if b["state"] in ACTIVE_STATES), None)
        result: dict[str, Any] = {
            "ok": True,
            "batches": batches,
            "active_batch_id": active_batch_id,
        }
        if sequence:
            all_active = await asyncio.to_thread(list_batches, include_finished=False)
            exclude_ids = {b["current_prompt_id"] for b in all_active if b.get("current_prompt_id")}
            result["sequence_prompts"] = active_sequence_prompts(
                self.instance,
                sequence,
                exclude_ids=exclude_ids,
            )
        return result

    async def get_batch(self, batch_id: str) -> dict[str, Any]:
        summary = await asyncio.to_thread(get_batch, batch_id, include_graph=False)
        if summary is None:
            raise BatchError("batch_not_found", f"Batch {batch_id!r} not found.", status=404)
        return summary

    async def pause_batch(self, batch_id: str, *, immediate: bool = False) -> dict[str, Any]:
        async with self._lock:
            batch = await asyncio.to_thread(get_batch, batch_id, include_graph=False)
            if batch is None:
                raise BatchError("batch_not_found", f"Batch {batch_id!r} not found.", status=404)
            state = batch["state"]
            if state == "paused":
                return batch
            if state in TERMINAL_STATES:
                raise BatchError(
                    "batch_not_active",
                    f"Batch {batch_id!r} cannot be paused from state {state!r}.",
                    status=409,
                )
            if state == "queued":
                summary = await asyncio.to_thread(
                    update_batch,
                    batch_id,
                    {
                        "state": "paused",
                        "pause_requested": False,
                        "pause_reason": "user_paused",
                        "current_prompt_id": None,
                    },
                )
                self._emit_updated(summary, step_completed=False)
                self._wake.set()
                return summary

            # state == "running"
            prompt_id = batch.get("current_prompt_id")
            if not prompt_id:
                summary = await asyncio.to_thread(
                    update_batch,
                    batch_id,
                    {
                        "state": "paused",
                        "pause_requested": False,
                        "pause_reason": "user_paused",
                        "current_prompt_id": None,
                    },
                )
                self._emit_updated(summary, step_completed=False)
                self._wake.set()
                return summary

            queue_state, _ = self._inspect_prompt(prompt_id)
            if queue_state == "pending":
                self.instance.prompt_queue.delete_queue_item(
                    lambda row: isinstance(row, (list, tuple)) and len(row) > 1 and row[1] == prompt_id
                )
                after_state, _ = self._inspect_prompt(prompt_id)
                if after_state == "missing":
                    steps = copy.deepcopy(batch["steps"])
                    idx = int(batch["current_index"])
                    if 0 <= idx < len(steps):
                        steps[idx]["state"] = "pending"
                        steps[idx]["prompt_id"] = None
                        steps[idx]["error"] = None
                    summary = await asyncio.to_thread(
                        update_batch,
                        batch_id,
                        {
                            "state": "paused",
                            "pause_requested": False,
                            "pause_reason": "user_paused",
                            "current_prompt_id": None,
                            "steps": steps,
                        },
                    )
                    self._missing_strikes.pop(batch_id, None)
                    self._emit_updated(summary, step_completed=False)
                    self._wake.set()
                    return summary

            summary = await asyncio.to_thread(update_batch, batch_id, {"pause_requested": True})
            if immediate:
                cancel_prompt(self.instance, prompt_id)
            self._emit_updated(summary, step_completed=False)
            self._wake.set()
            return summary

    async def resume_batch(self, batch_id: str, *, skip_failed: bool = False) -> dict[str, Any]:
        async with self._lock:
            batch = await asyncio.to_thread(get_batch, batch_id, include_graph=True)
            if batch is None:
                raise BatchError("batch_not_found", f"Batch {batch_id!r} not found.", status=404)
            if batch["state"] != "paused":
                raise BatchError(
                    "batch_not_paused",
                    f"Batch {batch_id!r} cannot be resumed from state {batch['state']!r}.",
                    status=409,
                )

            base_timeline = _decode_json(batch["base_timeline_json"], {})
            project_id = batch.get("project_id") or ""
            if project_id:
                latest = await asyncio.to_thread(project_store.load_current, project_id)
                if (
                    latest is not None
                    and (latest.get("sequence") or "") == batch["sequence"]
                    and isinstance(latest.get("timeline"), dict)
                ):
                    base_timeline = copy.deepcopy(latest["timeline"])

            steps = copy.deepcopy(batch["steps"])
            idx = int(batch["current_index"])
            total = int(batch["total_steps"])

            if skip_failed:
                step_failed = (
                    0 <= idx < len(steps)
                    and (
                        steps[idx].get("state") == "failed"
                        or batch.get("pause_reason") in ("step_failed", "step_interrupted")
                    )
                )
                if not step_failed:
                    raise BatchError(
                        "step_not_failed",
                        f"Batch {batch_id!r} has no failed or interrupted step to skip.",
                        status=409,
                    )
                steps[idx]["state"] = "skipped"
                steps[idx]["prompt_id"] = None
                idx += 1
                if idx >= total or idx >= len(steps):
                    summary = await asyncio.to_thread(
                        update_batch,
                        batch_id,
                        {
                            "state": "succeeded",
                            "current_index": idx,
                            "current_prompt_id": None,
                            "pause_requested": False,
                            "cancel_requested": False,
                            "pause_reason": "",
                            "error": None,
                            "steps": steps,
                        },
                        prune_terminal=True,
                    )
                    self._missing_strikes.pop(batch_id, None)
                    self._emit_updated(summary, step_completed=False)
                    self._wake.set()
                    return summary
            elif 0 <= idx < len(steps) and steps[idx].get("state") in ("failed", "cancelled"):
                steps[idx]["state"] = "pending"
                steps[idx]["prompt_id"] = None
                steps[idx]["error"] = None

            if batch["mode"] == "steps":
                if 0 <= idx < len(steps):
                    try:
                        prepare_batch_step(
                            base_timeline,
                            steps[idx],
                            context_frames=int(batch["context_frames"]),
                        )
                    except BatchError as err:
                        raise BatchError(
                            "step_unavailable",
                            str(err),
                            status=409,
                            details=err.details,
                        ) from err

            summary = await asyncio.to_thread(
                update_batch,
                batch_id,
                {
                    "state": "queued",
                    "current_index": idx,
                    "pause_requested": False,
                    "cancel_requested": False,
                    "pause_reason": "",
                    "current_prompt_id": None,
                    "error": None,
                    "steps": steps,
                    "base_timeline_json": _encode_json(base_timeline),
                },
            )
            self._missing_strikes.pop(batch_id, None)
            self._emit_updated(summary, step_completed=False)
            self._wake.set()
            return summary

    async def cancel_batch(self, batch_id: str) -> dict[str, Any]:
        async with self._lock:
            batch = await asyncio.to_thread(get_batch, batch_id, include_graph=True)
            if batch is None:
                raise BatchError("batch_not_found", f"Batch {batch_id!r} not found.", status=404)
            if batch["state"] in TERMINAL_STATES:
                return await asyncio.to_thread(get_batch, batch_id, include_graph=False) or batch

            prompt_id = batch.get("current_prompt_id")
            if batch["state"] == "running" and prompt_id:
                cancel_prompt(self.instance, prompt_id)
                after_state, _ = self._inspect_prompt(prompt_id)
                if after_state == "running":
                    summary = await asyncio.to_thread(
                        update_batch,
                        batch_id,
                        {"cancel_requested": True, "pause_requested": False},
                    )
                    self._emit_updated(summary, step_completed=False)
                    self._wake.set()
                    return summary

            steps = copy.deepcopy(batch["steps"])
            idx = int(batch["current_index"])
            if 0 <= idx < len(steps) and steps[idx].get("state") in ("pending", "queued", "running"):
                steps[idx]["state"] = "cancelled"
            error_obj = {"code": "cancelled", "message": "Batch cancelled.", "step_index": idx}
            summary = await asyncio.to_thread(
                update_batch,
                batch_id,
                {
                    "state": "cancelled",
                    "current_prompt_id": None,
                    "pause_requested": False,
                    "cancel_requested": False,
                    "pause_reason": "",
                    "error": error_obj,
                    "steps": steps,
                },
                prune_terminal=True,
            )
            self._missing_strikes.pop(batch_id, None)
            self._emit_updated(summary, step_completed=False)
            self._schedule_draft_video_build(batch)
            self._wake.set()
            return summary

    async def tick(self) -> bool:
        """Advance the FIFO batch runner by one transition; returns True when state progressed."""
        async with self._lock:
            running = await asyncio.to_thread(_get_running_batch)
            if running is not None:
                return await self._tick_running(running)

            nxt = await asyncio.to_thread(_get_next_queued_batch)
            if nxt is None:
                return False
            batch_id = nxt["id"]
            if nxt["cancel_requested"]:
                steps = copy.deepcopy(nxt["steps"])
                idx = int(nxt["current_index"])
                if 0 <= idx < len(steps) and steps[idx].get("state") in ("pending", "queued", "running"):
                    steps[idx]["state"] = "cancelled"
                summary = await asyncio.to_thread(
                    update_batch,
                    batch_id,
                    {
                        "state": "cancelled",
                        "current_prompt_id": None,
                        "pause_requested": False,
                        "cancel_requested": False,
                        "pause_reason": "",
                        "error": {"code": "cancelled", "message": "Batch cancelled.", "step_index": idx},
                        "steps": steps,
                    },
                    prune_terminal=True,
                )
                self._emit_updated(summary, step_completed=False)
                self._schedule_draft_video_build(nxt)
                return True
            if nxt["pause_requested"]:
                summary = await asyncio.to_thread(
                    update_batch,
                    batch_id,
                    {
                        "state": "paused",
                        "current_prompt_id": None,
                        "pause_requested": False,
                        "pause_reason": "user_paused",
                    },
                )
                self._emit_updated(summary, step_completed=False)
                return True

            return await self._submit_current_step(nxt)

    def _schedule_draft_video_build(self, *args, **kwargs):
        return _runner_schedule_draft_video_build(self, *args, **kwargs)

    def _run_draft_video_build(self, *args, **kwargs):
        return _runner_run_draft_video_build(self, *args, **kwargs)

    def _tick_running(self, *args, **kwargs):
        return _runner_tick_running(self, *args, **kwargs)

    def _handle_interrupted(self, *args, **kwargs):
        return _runner_handle_interrupted(self, *args, **kwargs)

    def _submit_current_step(self, *args, **kwargs):
        return _runner_submit_current_step(self, *args, **kwargs)


def get_runner(instance=None) -> StudioBatchRunner:
    """Return the singleton StudioBatchRunner attached to `PromptServer.instance`."""
    if instance is None:
        server_mod = sys.modules.get("server")
        prompt_server = getattr(server_mod, "PromptServer", None) if server_mod is not None else None
        instance = getattr(prompt_server, "instance", None) if prompt_server is not None else None
        if instance is None:
            from server import PromptServer

            instance = getattr(PromptServer, "instance", None)
    if instance is None:
        raise RuntimeError("PromptServer instance is not available.")
    runner = getattr(instance, "_h3c_studio_batches", None)
    if runner is None:
        runner = StudioBatchRunner(instance)
        instance._h3c_studio_batches = runner
    return runner

