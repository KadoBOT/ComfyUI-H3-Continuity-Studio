"""Shared ComfyUI processing interruption helper for decode and export pipelines."""

from __future__ import annotations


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
