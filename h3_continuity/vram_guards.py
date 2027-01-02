"""Shared DynamicVRAM allocation-graph guards for DiT forward hooks.

Kept intentionally stdlib-only at import time (no ``torch`` or ComfyUI imports)
so offline unit tests, static guardrails, and tooling remain lightweight.
"""

from __future__ import annotations

import contextlib


def pause_malloc_graph():
    """Pause ComfyUI's aimdo allocation graph around hook-owned CUDA allocations.

    Falls back cleanly to ``contextlib.nullcontext()`` when ``comfy.model_prefetch``
    is unavailable or does not expose a callable ``pause_malloc_graph``.
    """
    try:
        import comfy.model_prefetch as cmp  # type: ignore[import-not-found]
        pause_fn = getattr(cmp, "pause_malloc_graph", None)
        if callable(pause_fn):
            return pause_fn()
    except Exception:
        pass
    return contextlib.nullcontext()
