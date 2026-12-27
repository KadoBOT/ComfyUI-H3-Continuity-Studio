"""ComfyUI queue inspection, error extraction, and payload normalization."""

from typing import Any
from .. import nodes as continuity
import copy
import hashlib
import json
import os
from .. import store
from .. import studio_db
from .store import (
    BatchError,
    VALID_MODES,
    _is_int,
    public_summary,
)

_SEQUENCE_NODES = ("H3C_Timeline", "H3C_Sequence")


_PRIMITIVE_STRING_NODES = ("PrimitiveString", "PrimitiveStringMultiline")


_TRANSIENT_REQUEST_KEYS = (
    "render_box",
    "render_layer",
    "render_bridge",
    "render_patch",
    "render_flatten",
    "unfreeze_ending",
    "defer_full_video",
    "rebuild_continuity",
    "flatten_box",
)


_MISSING_STRIKE_LIMIT = 2


_SETTING_KEYS = (
    "width",
    "height",
    "context_frames",
    "carry_audio",
    "ref_image_size",
    "audio_context_frames",
    "pin_target_audio",
)


def _resolve_node_sequence_name(node: dict[str, Any], graph: dict[str, Any]) -> str | None:
    name = (node.get("inputs") or {}).get("name")
    if isinstance(name, list):
        if len(name) != 2 or type(name[1]) is not int or name[1] != 0:
            return None
        source = graph.get(str(name[0]))
        if not isinstance(source, dict) or source.get("class_type") not in _PRIMITIVE_STRING_NODES:
            return None
        name = (source.get("inputs") or {}).get("value")
    return name if isinstance(name, str) and name.strip() else None


def _get_queue_snapshot(queue) -> tuple[list[Any], list[Any]]:
    lock = getattr(queue, "mutex", None)
    if lock is not None:
        with lock:
            return queue.get_current_queue_volatile()
    return queue.get_current_queue_volatile()


def _inspect_prompt_unlocked(queue, prompt_id: str) -> tuple[str, dict[str, Any] | None]:
    running, pending = queue.get_current_queue_volatile()
    if any(isinstance(row, (list, tuple)) and len(row) > 1 and row[1] == prompt_id for row in running):
        return "running", None
    if any(isinstance(row, (list, tuple)) and len(row) > 1 and row[1] == prompt_id for row in pending):
        return "pending", None
    history = queue.get_history(prompt_id=prompt_id)
    if isinstance(history, dict) and prompt_id in history:
        return "history", history[prompt_id]
    return "missing", None


def active_sequence_prompts(instance, sequence: str, *, exclude_ids=()) -> list[str]:
    """Return prompt_ids running or queued that target `sequence`, excluding `exclude_ids`."""
    if instance is None or not isinstance(sequence, str) or not sequence.strip():
        return []
    queue = getattr(instance, "prompt_queue", None)
    if queue is None:
        return []
    seq_root = continuity.sequences_root()
    try:
        target_dir = os.path.normcase(os.path.normpath(store.sequence_dir(seq_root, sequence)))
    except ValueError:
        return []

    excluded = {pid for pid in (exclude_ids or ()) if isinstance(pid, str) and pid}
    running, pending = _get_queue_snapshot(queue)
    found: list[str] = []
    seen: set[str] = set()
    for row in [*running, *pending]:
        if not isinstance(row, (list, tuple)) or len(row) <= 2:
            continue
        prompt_id, graph = row[1], row[2]
        if not isinstance(prompt_id, str) or not prompt_id or prompt_id in excluded or prompt_id in seen:
            continue
        if not isinstance(graph, dict):
            continue
        for node in graph.values():
            if not isinstance(node, dict) or node.get("class_type") not in _SEQUENCE_NODES:
                continue
            name = _resolve_node_sequence_name(node, graph)
            if name is None:
                continue
            try:
                node_dir = os.path.normcase(os.path.normpath(store.sequence_dir(seq_root, name)))
            except ValueError:
                continue
            if node_dir == target_dir:
                found.append(prompt_id)
                seen.add(prompt_id)
                break
    return found


def cancel_prompt(instance, prompt_id: str) -> bool:
    """Remove `prompt_id` from pending queue and interrupt it ONLY if it is the running prompt."""
    if instance is None or not isinstance(prompt_id, str) or not prompt_id:
        return False
    queue = getattr(instance, "prompt_queue", None)
    if queue is None:
        return False
    removed = bool(
        queue.delete_queue_item(
            lambda row: isinstance(row, (list, tuple)) and len(row) > 1 and row[1] == prompt_id
        )
    )
    interrupted = False
    if hasattr(queue, "interrupt_if_running"):
        interrupted = bool(queue.interrupt_if_running(prompt_id))
    else:
        def _interrupt_if_sole_owner() -> bool:
            running, _ = queue.get_current_queue_volatile()
            if (
                len(running) == 1
                and isinstance(running[0], (list, tuple))
                and len(running[0]) > 1
                and running[0][1] == prompt_id
            ):
                try:
                    import nodes as comfy_nodes

                    interrupt_fn = getattr(comfy_nodes, "interrupt_processing", None)
                    if callable(interrupt_fn):
                        interrupt_fn()
                        return True
                except ImportError:
                    return False
            return False

        lock = getattr(queue, "mutex", None)
        if lock is not None:
            with lock:
                interrupted = _interrupt_if_sole_owner()
        else:
            interrupted = _interrupt_if_sole_owner()
    return removed or interrupted


def _canonical_request_digest(body: dict[str, Any]) -> str:
    payload = {
        "sequence": body.get("sequence"),
        "project_id": body.get("project_id") or "",
        "title": body.get("title") or "",
        "mode": body.get("mode"),
        "timeline_node": body.get("timeline_node"),
        "context_frames": body.get("context_frames", 39),
        "steps": body.get("steps"),
        "prompt": body.get("prompt"),
        "outputs": body.get("outputs"),
        "workflow": body.get("workflow"),
        "base_timeline": body.get("base_timeline"),
    }
    if body.get("keep_seeds"):
        payload["keep_seeds"] = True
    try:
        canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise BatchError("invalid_batch", f"Batch request payload is not valid JSON: {exc}", status=400) from exc
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _format_error_reason(reason: Any) -> str:
    if isinstance(reason, dict):
        message = str(reason.get("message") or "").strip()
        details = str(reason.get("details") or "").strip()
        if message and details:
            return f"{message}: {details}"
        return message or details
    return str(reason or "").strip()


def _extract_validation_error(error: Any, node_errors: Any, *, step_index: int) -> dict[str, Any]:
    node_id = None
    node_type = None
    message = ""
    if isinstance(node_errors, dict):
        for nid, entry in node_errors.items():
            if not isinstance(entry, dict):
                continue
            errors = entry.get("errors") or []
            if not errors:
                continue
            node_id = str(nid)
            raw_type = entry.get("class_type")
            node_type = str(raw_type) if raw_type else None
            message = _format_error_reason(errors[0])
            break
    if not message:
        message = _format_error_reason(error) or "Prompt validation failed."
    result: dict[str, Any] = {
        "code": "validation_failed",
        "message": message,
        "step_index": step_index,
    }
    if node_id is not None:
        result["node_id"] = node_id
    if node_type is not None:
        result["node_type"] = node_type
    return result


def _extract_execution_error(exec_error: Any, status_info: dict[str, Any], *, step_index: int) -> dict[str, Any]:
    node_id = None
    node_type = None
    message = ""
    if isinstance(exec_error, (list, tuple)) and len(exec_error) > 1 and isinstance(exec_error[1], dict):
        info = exec_error[1]
        if info.get("node_id") is not None:
            node_id = str(info["node_id"])
        if info.get("node_type"):
            node_type = str(info["node_type"])
        message = str(info.get("exception_message") or info.get("message") or "").strip()
    if not message:
        message = str(status_info.get("exception_message") or "Execution failed.").strip()
    result: dict[str, Any] = {
        "code": "execution_error",
        "message": message,
        "step_index": step_index,
    }
    if node_id is not None:
        result["node_id"] = node_id
    if node_type is not None:
        result["node_type"] = node_type
    return result


def _resolve_context_frames(prompt: dict[str, Any], timeline_node: str) -> int:
    from .. import timeline_prepare

    target_node = prompt.get(timeline_node)
    inputs = target_node.get("inputs") if isinstance(target_node, dict) else None
    raw = inputs.get("context_frames") if isinstance(inputs, dict) else None
    if raw is None or raw == "":
        return 39
    try:
        resolved, _ = timeline_prepare.scalar(raw, prompt, "settings.context_frames")
    except ValueError:
        return 39
    if isinstance(resolved, str) and resolved.strip().isdigit():
        resolved = int(resolved.strip())
    if _is_int(resolved) and resolved >= 0:
        return resolved
    return 39


def _normalize_create_payload(body: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(body, dict):
        raise BatchError("invalid_batch", "Batch request must be a JSON object.", status=400)

    raw_sequence = body.get("sequence")
    if not isinstance(raw_sequence, str) or not raw_sequence.strip():
        raise BatchError("invalid_batch", "Batch sequence is required.", status=400)
    try:
        sequence = store.validate_name(raw_sequence.strip())
    except ValueError as exc:
        raise BatchError("invalid_batch", str(exc), status=400) from exc

    project_id = body.get("project_id")
    if project_id is None:
        project_id = ""
    elif not isinstance(project_id, str):
        raise BatchError("invalid_batch", "Batch project_id must be a string.", status=400)
    project_id = project_id.strip()

    title = body.get("title")
    if title is None:
        title = ""
    elif not isinstance(title, str):
        raise BatchError("invalid_batch", "Batch title must be a string.", status=400)

    mode = body.get("mode")
    if mode not in VALID_MODES:
        raise BatchError("invalid_batch", f"Batch mode must be one of {sorted(VALID_MODES)}.", status=400)

    timeline_node = body.get("timeline_node")
    if not isinstance(timeline_node, str) or not timeline_node.strip():
        raise BatchError("invalid_batch", "Batch timeline_node is required.", status=400)
    timeline_node = timeline_node.strip()

    prompt = body.get("prompt")
    if not isinstance(prompt, dict) or not prompt:
        raise BatchError("invalid_batch", "Batch prompt must be a non-empty JSON object.", status=400)
    target_node = prompt.get(timeline_node)
    if not isinstance(target_node, dict) or target_node.get("class_type") != "H3C_Timeline":
        raise BatchError(
            "invalid_batch",
            f"Prompt node {timeline_node!r} must be an H3C_Timeline node.",
            status=400,
        )
    target_inputs = target_node.get("inputs")
    if not isinstance(target_inputs, dict) or not isinstance(target_inputs.get("timeline"), str):
        raise BatchError(
            "invalid_batch",
            f"Prompt node {timeline_node!r} must have a JSON string 'timeline' input.",
            status=400,
        )

    raw_context_frames = body.get("context_frames")
    if raw_context_frames is None:
        context_frames = _resolve_context_frames(prompt, timeline_node)
    elif _is_int(raw_context_frames) and raw_context_frames >= 0:
        context_frames = raw_context_frames
    else:
        raise BatchError("invalid_batch", "Batch context_frames must be a nonnegative integer.", status=400)

    outputs = body.get("outputs")
    if not isinstance(outputs, list) or not outputs or not all(isinstance(o, str) and o.strip() for o in outputs):
        raise BatchError("invalid_batch", "Batch outputs must be a non-empty list of node IDs.", status=400)
    outputs = [o.strip() for o in outputs]

    workflow = body.get("workflow")
    if workflow is not None and not isinstance(workflow, dict):
        raise BatchError("invalid_batch", "Batch workflow metadata must be a JSON object or null.", status=400)

    raw_base = body.get("base_timeline")
    if raw_base is None:
        try:
            base_timeline = json.loads(target_inputs["timeline"])
        except (TypeError, ValueError) as exc:
            raise BatchError("invalid_batch", "Prompt timeline input is not valid JSON.", status=400) from exc
    elif isinstance(raw_base, str):
        try:
            base_timeline = json.loads(raw_base)
        except (TypeError, ValueError) as exc:
            raise BatchError("invalid_batch", "Batch base_timeline is not valid JSON.", status=400) from exc
    elif isinstance(raw_base, dict):
        base_timeline = copy.deepcopy(raw_base)
    else:
        raise BatchError("invalid_batch", "Batch base_timeline must be a JSON object or string.", status=400)
    if not isinstance(base_timeline, dict) or not isinstance(base_timeline.get("boxes"), list):
        raise BatchError("invalid_batch", "Batch base_timeline must contain a 'boxes' list.", status=400)

    raw_keep_seeds = body.get("keep_seeds", False)
    if type(raw_keep_seeds) is not bool:
        raise BatchError("invalid_batch", "Batch keep_seeds must be a boolean.", status=400)

    raw_steps = body.get("steps")
    if not isinstance(raw_steps, list) or not raw_steps:
        raise BatchError("invalid_batch", "Batch steps must be a non-empty list.", status=400)

    last_idx = len(raw_steps) - 1
    steps: list[dict[str, Any]] = []
    for idx, raw in enumerate(raw_steps):
        if not isinstance(raw, dict):
            raise BatchError("invalid_batch", f"Batch step {idx + 1} must be a JSON object.", status=400)
        if mode == "unrendered":
            kind = raw.get("kind", "next")
            if kind != "next":
                raise BatchError(
                    "invalid_batch",
                    f"Unrendered batch step {idx + 1} must have kind 'next', got {kind!r}.",
                    status=400,
                )
            steps.append(
                {
                    "index": idx,
                    "kind": "next",
                    "id": None,
                    "number": None,
                    "box_id": None,
                    "box_number": None,
                    "label": str(raw.get("label") or f"Run {idx + 1}"),
                    "role": "unrendered",
                    "reason": "",
                    "unfreeze_ending": False,
                    "defer_full_video": idx < last_idx,
                    "state": "pending",
                    "prompt_id": None,
                    "error": None,
                }
            )
            continue

        kind = raw.get("kind")
        if kind not in ("box", "layer", "bridge"):
            raise BatchError(
                "invalid_batch",
                f"Batch step {idx + 1} has unsupported kind {kind!r}.",
                status=400,
            )
        step_id = raw.get("id")
        if not isinstance(step_id, str) or not step_id.strip():
            raise BatchError("invalid_batch", f"Batch step {idx + 1} requires a non-empty 'id'.", status=400)
        step_id = step_id.strip()
        box_id = raw.get("box_id")
        if kind == "layer":
            if not isinstance(box_id, str) or not box_id.strip():
                raise BatchError("invalid_batch", f"Layer batch step {idx + 1} requires 'box_id'.", status=400)
            box_id = box_id.strip()
        else:
            box_id = box_id.strip() if isinstance(box_id, str) and box_id.strip() else None

        number = raw.get("number")
        box_number = raw.get("box_number")
        if kind == "box":
            default_label = f"Clip {number or step_id}"
        elif kind == "layer":
            default_label = f"Clip {box_number or box_id} · {step_id}"
        else:
            default_label = f"Bridge before Clip {number or step_id}"

        raw_step_keep_seed = raw.get("keep_seed")
        if raw_step_keep_seed is not None and type(raw_step_keep_seed) is not bool:
            raise BatchError(
                "invalid_batch",
                f"Batch step {idx + 1} keep_seed must be a boolean.",
                status=400,
            )
        step_keep_seed = raw_keep_seeds if raw_step_keep_seed is None else raw_step_keep_seed

        step_entry = {
            "index": idx,
            "kind": kind,
            "id": step_id,
            "number": number,
            "box_id": box_id,
            "box_number": box_number,
            "label": str(raw.get("label") or default_label),
            "role": str(raw.get("role") or ""),
            "reason": str(raw.get("reason") or ""),
            "unfreeze_ending": bool(raw.get("unfreeze_ending", False)) if kind == "box" else False,
            "defer_full_video": bool(raw.get("defer_full_video", idx < last_idx)),
            "state": "pending",
            "prompt_id": None,
            "error": None,
        }
        if step_keep_seed:
            step_entry["keep_seed"] = True
        steps.append(step_entry)

    return {
        "sequence": sequence,
        "project_id": project_id,
        "title": title,
        "mode": mode,
        "timeline_node": timeline_node,
        "context_frames": context_frames,
        "graph": {
            "prompt": copy.deepcopy(prompt),
            "outputs": outputs,
            "workflow": copy.deepcopy(workflow) if workflow is not None else None,
        },
        "base_timeline": base_timeline,
        "steps": steps,
    }


def _find_active_batch_for_sequence(sequence: str) -> dict[str, Any] | None:
    with studio_db.connect() as db:
        row = db.execute(
            """
            SELECT * FROM studio_batches
            WHERE sequence = ? AND state IN ('queued', 'running', 'paused')
            LIMIT 1
            """,
            (sequence,),
        ).fetchone()
    return public_summary(dict(row), include_steps=True) if row is not None else None


def _get_running_batch() -> dict[str, Any] | None:
    with studio_db.connect() as db:
        row = db.execute(
            "SELECT * FROM studio_batches WHERE state = 'running' ORDER BY created ASC LIMIT 1"
        ).fetchone()
    if row is None:
        return None
    data = dict(row)
    summary = public_summary(data, include_steps=True)
    summary["graph_json"] = data["graph_json"]
    summary["base_timeline_json"] = data["base_timeline_json"]
    return summary


def _get_next_queued_batch() -> dict[str, Any] | None:
    with studio_db.connect() as db:
        row = db.execute(
            "SELECT * FROM studio_batches WHERE state = 'queued' ORDER BY created ASC LIMIT 1"
        ).fetchone()
    if row is None:
        return None
    data = dict(row)
    summary = public_summary(data, include_steps=True)
    summary["graph_json"] = data["graph_json"]
    summary["base_timeline_json"] = data["base_timeline_json"]
    return summary


def _list_unfinished_batches() -> list[dict[str, Any]]:
    with studio_db.connect() as db:
        rows = db.execute(
            "SELECT * FROM studio_batches WHERE state IN ('queued', 'running') ORDER BY created ASC"
        ).fetchall()
    return [public_summary(dict(row), include_steps=True) for row in rows]

