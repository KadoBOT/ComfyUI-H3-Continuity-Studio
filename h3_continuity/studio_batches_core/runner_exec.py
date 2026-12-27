"""Execution helpers for StudioBatchRunner (_tick_running, _handle_interrupted, _submit_current_step)."""

from typing import Any
import asyncio
import copy
from .. import story_vram
import time
from .store import (
    BatchError,
    _decode_json,
    _encode_json,
    get_batch,
    logger,
    update_batch,
)
from .step_prep import (
    merge_step_mutation_to_project,
    prepare_batch_step,
)
from .queue_helpers import (
    _MISSING_STRIKE_LIMIT,
    _extract_execution_error,
    cancel_prompt,
)

async def _tick_running(self, batch: dict[str, Any]) -> bool:
    batch_id = batch["id"]
    prompt_id = batch.get("current_prompt_id")
    if not prompt_id:
        return await self._submit_current_step(batch)

    status, entry = self._inspect_prompt(prompt_id)
    idx = int(batch["current_index"])
    steps = copy.deepcopy(batch["steps"])

    if status in ("running", "pending"):
        self._missing_strikes.pop(batch_id, None)
        if batch["cancel_requested"]:
            cancel_prompt(self.instance, prompt_id)
            after_state, _ = self._inspect_prompt(prompt_id)
            if after_state == "missing":
                if 0 <= idx < len(steps):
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
                return True
            return False

        if batch["pause_requested"] and status == "pending":
            self.instance.prompt_queue.delete_queue_item(
                lambda row: isinstance(row, (list, tuple)) and len(row) > 1 and row[1] == prompt_id
            )
            after_state, _ = self._inspect_prompt(prompt_id)
            if after_state == "missing":
                if 0 <= idx < len(steps):
                    steps[idx]["state"] = "pending"
                    steps[idx]["prompt_id"] = None
                    steps[idx]["error"] = None
                summary = await asyncio.to_thread(
                    update_batch,
                    batch_id,
                    {
                        "state": "paused",
                        "current_prompt_id": None,
                        "pause_requested": False,
                        "pause_reason": "user_paused",
                        "steps": steps,
                    },
                )
                self._emit_updated(summary, step_completed=False)
                return True
            return False

        if status == "running" and 0 <= idx < len(steps) and steps[idx].get("state") != "running":
            steps[idx]["state"] = "running"
            summary = await asyncio.to_thread(update_batch, batch_id, {"steps": steps})
            self._emit_updated(summary, step_completed=False)
        return False

    if status == "history":
        self._missing_strikes.pop(batch_id, None)
        status_info = (entry or {}).get("status") or {}
        messages = status_info.get("messages") or []
        exec_error = next(
            (m for m in messages if isinstance(m, (list, tuple)) and m and m[0] == "execution_error"),
            None,
        )
        exec_interrupted = next(
            (m for m in messages if isinstance(m, (list, tuple)) and m and m[0] == "execution_interrupted"),
            None,
        )

        if exec_error is not None or status_info.get("status_str") == "error":
            # Keep execution_interrupted distinct from execution_error when status_str is "error".
            if exec_error is None and exec_interrupted is not None:
                return await self._handle_interrupted(batch, steps, idx)
            error_obj = _extract_execution_error(exec_error, status_info, step_index=idx)
            if 0 <= idx < len(steps):
                steps[idx]["state"] = "failed"
                steps[idx]["error"] = error_obj
            summary = await asyncio.to_thread(
                update_batch,
                batch_id,
                {
                    "state": "failed",
                    "current_prompt_id": None,
                    "pause_requested": False,
                    "cancel_requested": False,
                    "pause_reason": "",
                    "error": error_obj,
                    "steps": steps,
                },
                prune_terminal=True,
            )
            self._emit_updated(summary, step_completed=False)
            return True

        if exec_interrupted is not None:
            return await self._handle_interrupted(batch, steps, idx)

        if status_info.get("status_str") == "success" and status_info.get("completed") is True:
            if 0 <= idx < len(steps):
                steps[idx]["state"] = "succeeded"
                steps[idx]["error"] = None
            completed_steps = int(batch["completed_steps"]) + 1
            next_index = idx + 1

            if batch["cancel_requested"]:
                summary = await asyncio.to_thread(
                    update_batch,
                    batch_id,
                    {
                        "state": "cancelled",
                        "completed_steps": completed_steps,
                        "current_index": next_index,
                        "current_prompt_id": None,
                        "pause_requested": False,
                        "cancel_requested": False,
                        "pause_reason": "",
                        "error": {"code": "cancelled", "message": "Batch cancelled.", "step_index": idx},
                        "steps": steps,
                    },
                    prune_terminal=True,
                )
                self._emit_updated(summary, step_completed=True)
                return True

            if next_index >= int(batch["total_steps"]):
                summary = await asyncio.to_thread(
                    update_batch,
                    batch_id,
                    {
                        "state": "succeeded",
                        "completed_steps": completed_steps,
                        "current_index": next_index,
                        "current_prompt_id": None,
                        "pause_requested": False,
                        "cancel_requested": False,
                        "pause_reason": "",
                        "steps": steps,
                    },
                    prune_terminal=True,
                )
                self._emit_updated(summary, step_completed=True)
                return True

            if batch["pause_requested"]:
                summary = await asyncio.to_thread(
                    update_batch,
                    batch_id,
                    {
                        "state": "paused",
                        "completed_steps": completed_steps,
                        "current_index": next_index,
                        "current_prompt_id": None,
                        "pause_requested": False,
                        "cancel_requested": False,
                        "pause_reason": "user_paused",
                        "steps": steps,
                    },
                )
                self._emit_updated(summary, step_completed=True)
                return True

            summary = await asyncio.to_thread(
                update_batch,
                batch_id,
                {
                    "completed_steps": completed_steps,
                    "current_index": next_index,
                    "current_prompt_id": None,
                    "steps": steps,
                },
            )
            self._emit_updated(summary, step_completed=True)
            updated_row = await asyncio.to_thread(get_batch, batch_id, include_graph=True)
            if updated_row is not None:
                await self._submit_current_step(updated_row)
            return True

        return False

    # status == "missing"
    strikes = self._missing_strikes.get(batch_id, 0) + 1
    self._missing_strikes[batch_id] = strikes
    if strikes < _MISSING_STRIKE_LIMIT:
        return False

    self._missing_strikes.pop(batch_id, None)
    if batch["pause_requested"] and not batch["cancel_requested"]:
        if 0 <= idx < len(steps):
            steps[idx]["state"] = "pending"
            steps[idx]["prompt_id"] = None
            steps[idx]["error"] = None
        summary = await asyncio.to_thread(
            update_batch,
            batch_id,
            {
                "state": "paused",
                "current_prompt_id": None,
                "pause_requested": False,
                "pause_reason": "user_paused",
                "steps": steps,
            },
        )
        self._emit_updated(summary, step_completed=False)
        return True

    code = "cancelled" if batch["cancel_requested"] else "removed_from_queue"
    message = (
        "Batch cancelled."
        if code == "cancelled"
        else "Stopped: the queued run was removed from ComfyUI's queue."
    )
    error_obj = {"code": code, "message": message, "step_index": idx}
    if 0 <= idx < len(steps):
        steps[idx]["state"] = "cancelled"
        steps[idx]["error"] = error_obj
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
    self._emit_updated(summary, step_completed=False)
    return True


async def _handle_interrupted(
    self,
    batch: dict[str, Any],
    steps: list[dict[str, Any]],
    idx: int,
) -> bool:
    batch_id = batch["id"]
    if batch["pause_requested"] and not batch["cancel_requested"]:
        if 0 <= idx < len(steps):
            steps[idx]["state"] = "pending"
            steps[idx]["prompt_id"] = None
            steps[idx]["error"] = None
        summary = await asyncio.to_thread(
            update_batch,
            batch_id,
            {
                "state": "paused",
                "current_prompt_id": None,
                "pause_requested": False,
                "cancel_requested": False,
                "pause_reason": "user_paused",
                "steps": steps,
            },
        )
        self._emit_updated(summary, step_completed=False)
        return True

    code = "cancelled" if batch["cancel_requested"] else "interrupted"
    message = "Batch cancelled." if code == "cancelled" else "Stopped: the running prompt was interrupted."
    error_obj = {"code": code, "message": message, "step_index": idx}
    if 0 <= idx < len(steps):
        steps[idx]["state"] = "cancelled"
        steps[idx]["error"] = error_obj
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
    self._emit_updated(summary, step_completed=False)
    return True


async def _submit_current_step(self, batch: dict[str, Any]) -> bool:
    batch_id = batch["id"]
    graph = _decode_json(batch.get("graph_json"), {})
    base_timeline = _decode_json(batch.get("base_timeline_json"), {})
    steps = copy.deepcopy(batch["steps"])
    idx = int(batch["current_index"])
    total = int(batch["total_steps"])
    context_frames = int(batch["context_frames"])

    if idx >= total or idx >= len(steps):
        summary = await asyncio.to_thread(
            update_batch,
            batch_id,
            {
                "state": "succeeded",
                "current_prompt_id": None,
                "pause_requested": False,
                "cancel_requested": False,
                "pause_reason": "",
                "steps": steps,
            },
            prune_terminal=True,
        )
        self._emit_updated(summary, step_completed=False)
        return True

    step = copy.deepcopy(steps[idx])
    try:
        if batch["mode"] == "unrendered" or step.get("kind") == "next":
            remaining = await asyncio.to_thread(
                self._resolve_unrendered_items,
                graph,
                base_timeline,
                batch["sequence"],
                batch["timeline_node"],
                context_frames,
            )
            if not remaining:
                for j in range(idx, len(steps)):
                    if steps[j].get("state") in ("pending", "queued", "running"):
                        steps[j]["state"] = "skipped"
                        steps[j]["prompt_id"] = None
                summary = await asyncio.to_thread(
                    update_batch,
                    batch_id,
                    {
                        "state": "succeeded",
                        "current_prompt_id": None,
                        "pause_requested": False,
                        "cancel_requested": False,
                        "pause_reason": "",
                        "steps": steps,
                    },
                    prune_terminal=True,
                )
                self._missing_strikes.pop(batch_id, None)
                self._emit_updated(summary, step_completed=False)
                return True

            next_item = {k: v for k, v in remaining[0].items() if k != "unfreeze_ending"}
            defer_flag = len(remaining) > 1 and idx < total - 1
            prepared = prepare_batch_step(
                base_timeline,
                next_item,
                context_frames=context_frames,
                defer_full_video=defer_flag,
            )
            step["label"] = prepared["display_label"]
            step["resolved_kind"] = next_item.get("kind")
            step["id"] = next_item.get("id")
            step["number"] = next_item.get("number")
            step["box_id"] = next_item.get("box_id")
            step["box_number"] = next_item.get("box_number")
            step["defer_full_video"] = defer_flag
        else:
            prepared = prepare_batch_step(
                base_timeline,
                step,
                context_frames=context_frames,
            )
            step["label"] = prepared["display_label"]

        validated = await self._validate_step_prompt(
            batch_id=batch_id,
            sequence=batch["sequence"],
            step_index=idx,
            graph=graph,
            timeline_node=batch["timeline_node"],
            prepared=prepared,
        )

        number = getattr(self.instance, "number", 0)
        self.instance.number = number + 1
        story_vram.enqueue_release_gate_if_needed(
            self.instance,
            validated["prompt_id"],
            validated["prompt"],
            outputs_to_execute=validated["outputs_to_execute"],
            assigned_number=number,
        )
        validated["extra_data"]["create_time"] = int(time.time() * 1000)
        self.instance.prompt_queue.put(
            (
                number,
                validated["prompt_id"],
                validated["prompt"],
                validated["extra_data"],
                validated["outputs_to_execute"],
                validated["sensitive"],
            )
        )

        # Commit mutated timeline only AFTER validation and enqueue succeeded.
        step["state"] = "queued"
        step["prompt_id"] = validated["prompt_id"]
        step["error"] = None
        steps[idx] = step
        updates: dict[str, Any] = {
            "state": "running",
            "current_prompt_id": validated["prompt_id"],
            "steps": steps,
        }
        if prepared["changed"]:
            updates["base_timeline_json"] = _encode_json(prepared["timeline"])
        summary = await asyncio.to_thread(update_batch, batch_id, updates)
        self._missing_strikes.pop(batch_id, None)

        if prepared["changed"] and prepared["mutation"] and batch.get("project_id"):
            try:
                await asyncio.to_thread(
                    merge_step_mutation_to_project,
                    batch["project_id"],
                    batch["sequence"],
                    prepared["mutation"],
                )
            except Exception:
                logger.exception(
                    "studio_batches: write-back failed for %s (sequence %r)",
                    batch["project_id"],
                    batch["sequence"],
                )

        self._emit_updated(summary, step_completed=False)
        return True
    except Exception as err:
        if isinstance(err, BatchError) and isinstance(err.details, dict) and isinstance(err.details.get("diagnostics"), dict):
            error_obj = {**err.details["diagnostics"], "step_index": idx}
        elif isinstance(err, BatchError):
            error_obj = {"code": err.code, "message": str(err), "step_index": idx}
        else:
            error_obj = {"code": "submit_failed", "message": str(err), "step_index": idx}
        step["state"] = "failed"
        step["prompt_id"] = None
        step["error"] = error_obj
        steps[idx] = step
        summary = await asyncio.to_thread(
            update_batch,
            batch_id,
            {
                "state": "failed",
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
        return True

