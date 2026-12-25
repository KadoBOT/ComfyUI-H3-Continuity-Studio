from __future__ import annotations

import asyncio
import inspect
from collections.abc import Sequence
from typing import Any

from .context import ExtensionContext
from .loader import LoadedExtension
from .registry import VALID_HOOKS


class ExtensionHookError(RuntimeError):
    """Error raised when an extension hook or tool fails or violates the sync/async contract."""

    def __init__(self, ext_id: str, hook_name: str, cause: BaseException) -> None:
        self.ext_id = ext_id
        self.hook_name = hook_name
        self.cause = cause
        super().__init__(f"Extension '{ext_id}' failed in '{hook_name}': {cause}")


def _validate_hook_name(hook_name: str) -> None:
    if hook_name not in VALID_HOOKS:
        raise ValueError(f"Unknown hook: {hook_name!r} (expected one of {VALID_HOOKS})")


def _close_if_coroutine(value: Any) -> None:
    if inspect.iscoroutine(value):
        value.close()


def _merge_hook_result(ext_id: str, hook_name: str, current: dict[str, Any], result: Any) -> dict[str, Any]:
    if result is None:
        return current
    if not isinstance(result, dict):
        raise ExtensionHookError(
            ext_id,
            hook_name,
            TypeError(f"Hook must return dict or None, got {type(result).__name__}"),
        )
    return {**current, **result}


def run_hook(
    hook_name: str,
    payload: dict[str, Any],
    stack: Sequence[tuple[LoadedExtension, dict[str, Any]]],
    ctx: ExtensionContext,
) -> dict[str, Any]:
    """Run a hook synchronously across the active extension stack in order."""
    _validate_hook_name(hook_name)
    current = dict(payload)
    prev_config = ctx.config
    try:
        for loaded, merged_config in stack:
            fn = loaded.hooks.get(hook_name)
            if fn is None:
                continue
            ext_id = loaded.record.id
            if inspect.iscoroutinefunction(fn):
                raise ExtensionHookError(
                    ext_id,
                    hook_name,
                    TypeError("Async hook cannot be called from sync run_hook(); use run_hook_async()"),
                )
            ctx.config = dict(merged_config)
            try:
                res = fn(current, ctx)
            except ExtensionHookError:
                raise
            except Exception as exc:
                raise ExtensionHookError(ext_id, hook_name, exc) from exc

            if inspect.isawaitable(res):
                _close_if_coroutine(res)
                raise ExtensionHookError(
                    ext_id,
                    hook_name,
                    TypeError("Hook returned an awaitable in sync run_hook(); use run_hook_async()"),
                )
            current = _merge_hook_result(ext_id, hook_name, current, res)
            if hook_name == "post_assemble" and current.get("handled") is True:
                break
        return current
    finally:
        ctx.config = prev_config


async def run_hook_async(
    hook_name: str,
    payload: dict[str, Any],
    stack: Sequence[tuple[LoadedExtension, dict[str, Any]]],
    ctx: ExtensionContext,
) -> dict[str, Any]:
    """Run a hook asynchronously, awaiting async def hooks and offloading sync hooks to a thread."""
    _validate_hook_name(hook_name)
    current = dict(payload)
    prev_config = ctx.config
    try:
        for loaded, merged_config in stack:
            fn = loaded.hooks.get(hook_name)
            if fn is None:
                continue
            ext_id = loaded.record.id
            ctx.config = dict(merged_config)
            try:
                if inspect.iscoroutinefunction(fn):
                    res = await fn(current, ctx)
                else:
                    res = await asyncio.to_thread(fn, current, ctx)
                    if inspect.isawaitable(res):
                        res = await res
            except ExtensionHookError:
                raise
            except Exception as exc:
                raise ExtensionHookError(ext_id, hook_name, exc) from exc

            current = _merge_hook_result(ext_id, hook_name, current, res)
            if hook_name == "post_assemble" and current.get("handled") is True:
                break
        return current
    finally:
        ctx.config = prev_config


def call_tool(
    ext: LoadedExtension,
    tool_name: str,
    payload: dict[str, Any],
    ctx: ExtensionContext,
    *,
    config: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Invoke a named reach-back tool synchronously on a loaded extension."""
    fn = ext.tools.get(tool_name)
    if fn is None:
        raise KeyError(f"Extension {ext.record.id!r} does not export tool {tool_name!r}")

    label = f"tool:{tool_name}"
    if inspect.iscoroutinefunction(fn):
        raise ExtensionHookError(
            ext.record.id,
            label,
            TypeError("Async tool cannot be called from sync call_tool(); use call_tool_async()"),
        )

    prev_config = ctx.config
    try:
        if config is not None:
            ctx.config = dict(config)
        try:
            res = fn(dict(payload), ctx)
        except ExtensionHookError:
            raise
        except Exception as exc:
            raise ExtensionHookError(ext.record.id, label, exc) from exc

        if inspect.isawaitable(res):
            _close_if_coroutine(res)
            raise ExtensionHookError(
                ext.record.id,
                label,
                TypeError("Tool returned an awaitable in sync call_tool(); use call_tool_async()"),
            )
        if not isinstance(res, dict):
            raise ExtensionHookError(
                ext.record.id,
                label,
                TypeError(f"Tool must return a dict, got {type(res).__name__}"),
            )
        return res
    finally:
        ctx.config = prev_config


async def call_tool_async(
    ext: LoadedExtension,
    tool_name: str,
    payload: dict[str, Any],
    ctx: ExtensionContext,
    *,
    config: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Invoke a named reach-back tool asynchronously (supports both sync and async def tools)."""
    fn = ext.tools.get(tool_name)
    if fn is None:
        raise KeyError(f"Extension {ext.record.id!r} does not export tool {tool_name!r}")

    label = f"tool:{tool_name}"
    prev_config = ctx.config
    try:
        if config is not None:
            ctx.config = dict(config)
        try:
            if inspect.iscoroutinefunction(fn):
                res = await fn(dict(payload), ctx)
            else:
                res = await asyncio.to_thread(fn, dict(payload), ctx)
                if inspect.isawaitable(res):
                    res = await res
        except ExtensionHookError:
            raise
        except Exception as exc:
            raise ExtensionHookError(ext.record.id, label, exc) from exc

        if not isinstance(res, dict):
            raise ExtensionHookError(
                ext.record.id,
                label,
                TypeError(f"Tool must return a dict, got {type(res).__name__}"),
            )
        return res
    finally:
        ctx.config = prev_config


__all__ = [
    "ExtensionContext",
    "ExtensionHookError",
    "call_tool",
    "call_tool_async",
    "run_hook",
    "run_hook_async",
]
