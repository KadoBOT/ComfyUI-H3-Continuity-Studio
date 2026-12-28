"""Shared ComfyUI processing interruption and prompt-queue cancellation helpers."""

from __future__ import annotations

from typing import NamedTuple


class CancelResult(NamedTuple):
    """Outcome of cancelling a prompt in ComfyUI's prompt queue."""

    removed: bool
    interrupted: bool


def check_interrupted() -> None:
    """Raise ComfyUI's InterruptProcessingException if processing was interrupted.

    No-ops in standalone environments where ComfyUI is not installed.
    """
    try:
        from comfy import model_management
    except ImportError:
        return
    throw_fn = getattr(model_management, "throw_exception_if_processing_interrupted", None)
    if callable(throw_fn):
        throw_fn()


def cancel_prompt(prompt_queue, prompt_id: str) -> CancelResult:
    """Remove `prompt_id` from pending queue, or interrupt it ONLY if it is running.

    Returns ``CancelResult(removed, interrupted)``:
    - ``removed`` is ``True`` when the prompt was synchronously deleted from the pending queue.
    - ``interrupted`` is ``True`` when an interrupt signal was sent for a running prompt.

    On older ComfyUI builds without ``PromptQueue.interrupt_if_running``, falls back to
    locking ``prompt_queue.mutex`` (if present), verifying ``prompt_id`` is the sole
    running prompt via ``get_current_queue_volatile()``, and calling
    ``nodes.interrupt_processing()`` if importable and callable.
    """
    if prompt_queue is None or not isinstance(prompt_id, str) or not prompt_id:
        return CancelResult(False, False)

    delete_fn = getattr(prompt_queue, "delete_queue_item", None)
    removed = bool(
        delete_fn(
            lambda row: isinstance(row, (list, tuple)) and len(row) > 1 and row[1] == prompt_id
        )
    ) if callable(delete_fn) else False
    if removed:
        return CancelResult(True, False)

    interrupt_if_running = getattr(prompt_queue, "interrupt_if_running", None)
    if callable(interrupt_if_running):
        return CancelResult(False, bool(interrupt_if_running(prompt_id)))

    def _interrupt_if_sole_owner() -> bool:
        get_queue = getattr(prompt_queue, "get_current_queue_volatile", None)
        if not callable(get_queue):
            return False
        running, _ = get_queue()
        if (
            len(running) == 1
            and isinstance(running[0], (list, tuple))
            and len(running[0]) > 1
            and running[0][1] == prompt_id
        ):
            try:
                import nodes as comfy_nodes
            except ImportError:
                return False
            interrupt_fn = getattr(comfy_nodes, "interrupt_processing", None)
            if callable(interrupt_fn):
                interrupt_fn()
                return True
        return False

    lock = getattr(prompt_queue, "mutex", None)
    if lock is not None:
        with lock:
            interrupted = _interrupt_if_sole_owner()
    else:
        interrupted = _interrupt_if_sole_owner()
    return CancelResult(False, interrupted)
