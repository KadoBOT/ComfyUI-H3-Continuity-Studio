from __future__ import annotations

import asyncio
import logging
import types
from pathlib import Path
from typing import Any, Callable

import pytest

from h3_continuity.extensions.loader import LoadedExtension
from h3_continuity.extensions.pipeline import (
    ExtensionHookError,
    call_tool,
    call_tool_async,
    run_hook,
    run_hook_async,
)
from h3_continuity.extensions.registry import ExtensionContext, ExtensionRecord


def _make_loaded(
    ext_id: str,
    *,
    hooks: dict[str, Callable[..., Any]] | None = None,
    tools: dict[str, Callable[..., Any]] | None = None,
) -> LoadedExtension:
    hooks = hooks or {}
    tools = tools or {}
    rec = ExtensionRecord(
        id=ext_id,
        name=ext_id,
        version="0.1.0",
        description="",
        root=Path("."),
        entry=Path("harness.py"),
        hooks=tuple(hooks.keys()),
        tools={k: {"name": k} for k in tools},
        ui={},
        requirements={"python": [], "optional_python": [], "system": []},
        default_config={},
        missing_requirements={"python": [], "optional_python": [], "system": []},
        manifest={},
    )
    return LoadedExtension(
        record=rec,
        package_name=f"h3c_ext.{ext_id.replace('-', '_')}",
        module=types.ModuleType(f"h3c_ext.{ext_id.replace('-', '_')}.harness"),
        hooks=hooks,
        tools=tools,
    )


def _make_ctx() -> ExtensionContext:
    return ExtensionContext(
        project_id="proj-1",
        project_dir=None,
        output_dir=None,
        timeline={},
        config={"original": True},
        generate_text=None,
        queue_render=None,
        logger=logging.getLogger("test_pipeline"),
    )


def test_run_hook_chains_in_stack_order_and_handles_none_noop() -> None:
    seen_configs: list[dict[str, Any]] = []

    def hook_a(payload: dict[str, Any], ctx: ExtensionContext) -> dict[str, Any]:
        seen_configs.append(dict(ctx.config))
        trace = list(payload.get("trace", []))
        trace.append("a")
        return {**payload, "trace": trace, "prompt": payload["prompt"] + " [a]"}

    def hook_b(payload: dict[str, Any], ctx: ExtensionContext) -> None:
        seen_configs.append(dict(ctx.config))
        return None

    def hook_c(payload: dict[str, Any], ctx: ExtensionContext) -> dict[str, Any]:
        seen_configs.append(dict(ctx.config))
        trace = list(payload.get("trace", []))
        trace.append("c")
        return {**payload, "trace": trace, "prompt": payload["prompt"] + " [c]"}

    stack = [
        (_make_loaded("ext-a", hooks={"transform_prompt": hook_a}), {"k": "a"}),
        (_make_loaded("ext-b", hooks={"transform_prompt": hook_b}), {"k": "b"}),
        (_make_loaded("ext-c", hooks={"transform_prompt": hook_c}), {"k": "c"}),
    ]
    ctx = _make_ctx()
    result = run_hook("transform_prompt", {"prompt": "base"}, stack, ctx)

    assert result["trace"] == ["a", "c"]
    assert result["prompt"] == "base [a] [c]"
    assert seen_configs == [{"k": "a"}, {"k": "b"}, {"k": "c"}]
    assert ctx.config == {"original": True}


def test_post_assemble_short_circuits_on_handled_true() -> None:
    ext2_ran = False

    def asm_1(payload: dict[str, Any], ctx: ExtensionContext) -> dict[str, Any]:
        return {**payload, "handled": True, "output_path": "/out/final.mp4"}

    def asm_2(payload: dict[str, Any], ctx: ExtensionContext) -> dict[str, Any]:
        nonlocal ext2_ran
        ext2_ran = True
        return {**payload, "output_path": "/out/other.mp4"}

    stack = [
        (_make_loaded("ext-1", hooks={"post_assemble": asm_1}), {}),
        (_make_loaded("ext-2", hooks={"post_assemble": asm_2}), {}),
    ]
    ctx = _make_ctx()
    result = run_hook("post_assemble", {"segments": [], "output_path": "/out/default.mp4"}, stack, ctx)

    assert result["handled"] is True
    assert result["output_path"] == "/out/final.mp4"
    assert ext2_ran is False

    # Fallback when no extension intercepts
    def asm_noop(payload: dict[str, Any], ctx: ExtensionContext) -> dict[str, Any]:
        return {**payload, "touched": True}

    fallback = run_hook(
        "post_assemble",
        {"segments": [], "output_path": "/out/default.mp4"},
        [(_make_loaded("ext-noop", hooks={"post_assemble": asm_noop}), {})],
        ctx,
    )
    assert not fallback.get("handled")
    assert fallback["touched"] is True


def test_sync_runner_rejects_async_hook_with_clear_error() -> None:
    async def async_plan(payload: dict[str, Any], ctx: ExtensionContext) -> dict[str, Any]:
        return {**payload, "ran": True}

    async def async_tool(payload: dict[str, Any], ctx: ExtensionContext) -> dict[str, Any]:
        return {"ok": True}

    loaded = _make_loaded("async-ext", hooks={"plan": async_plan}, tools={"scan": async_tool})
    ctx = _make_ctx()

    with pytest.raises(ExtensionHookError) as hook_exc:
        run_hook("plan", {}, [(loaded, {})], ctx)
    assert hook_exc.value.ext_id == "async-ext"
    assert hook_exc.value.hook_name == "plan"

    with pytest.raises(ExtensionHookError) as tool_exc:
        call_tool(loaded, "scan", {}, ctx)
    assert tool_exc.value.ext_id == "async-ext"
    assert tool_exc.value.hook_name == "tool:scan"


def test_async_runner_supports_mixed_sync_and_async_hooks_and_tools() -> None:
    def sync_hook(payload: dict[str, Any], ctx: ExtensionContext) -> dict[str, Any]:
        return {**payload, "steps": [*payload.get("steps", []), "sync"]}

    async def async_hook(payload: dict[str, Any], ctx: ExtensionContext) -> dict[str, Any]:
        await asyncio.sleep(0)
        return {**payload, "steps": [*payload.get("steps", []), "async"]}

    def sync_tool(payload: dict[str, Any], ctx: ExtensionContext) -> dict[str, Any]:
        return {"mode": "sync", "x": payload["x"], "cfg": ctx.config.get("fps")}

    async def async_tool(payload: dict[str, Any], ctx: ExtensionContext) -> dict[str, Any]:
        await asyncio.sleep(0)
        return {"mode": "async", "x": payload["x"], "cfg": ctx.config.get("fps")}

    ext_sync = _make_loaded("sync-ext", hooks={"before_plan": sync_hook}, tools={"t": sync_tool})
    ext_async = _make_loaded("async-ext", hooks={"before_plan": async_hook}, tools={"t": async_tool})
    ctx = _make_ctx()

    async def _run() -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
        hook_res = await run_hook_async("before_plan", {}, [(ext_sync, {}), (ext_async, {})], ctx)
        sync_res = await call_tool_async(ext_sync, "t", {"x": 1}, ctx, config={"fps": 24})
        async_res = await call_tool_async(ext_async, "t", {"x": 2}, ctx, config={"fps": 30})
        return hook_res, sync_res, async_res

    hook_res, sync_res, async_res = asyncio.run(_run())
    assert hook_res["steps"] == ["sync", "async"]
    assert sync_res == {"mode": "sync", "x": 1, "cfg": 24}
    assert async_res == {"mode": "async", "x": 2, "cfg": 30}


def test_hook_exception_wrapped_with_attribution() -> None:
    def boom(payload: dict[str, Any], ctx: ExtensionContext) -> dict[str, Any]:
        raise ValueError("boom")

    loaded = _make_loaded("ext-b", hooks={"plan": boom})
    ctx = _make_ctx()

    with pytest.raises(ExtensionHookError) as exc_info:
        run_hook("plan", {"boxes": []}, [(loaded, {})], ctx)

    err = exc_info.value
    assert err.ext_id == "ext-b"
    assert err.hook_name == "plan"
    assert isinstance(err.cause, ValueError)
    assert "boom" in str(err)

    with pytest.raises(ValueError, match="Unknown hook"):
        run_hook("invalid_hook_name", {}, [], ctx)
