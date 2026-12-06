"""Declarative tool registry and shared service container for h3c-mcp."""
from dataclasses import dataclass
import inspect
import threading
from typing import Any, Callable

from mcp_types import ToolAnnotations

from ..context import NativeContextHelper
from ..jobs import NativeJobs


@dataclass(frozen=True)
class ToolDefinition:
    name: str
    method_name: str
    annotations: ToolAnnotations
    routes: tuple[str, ...]
    category: str
    structured_output: bool
    func: Callable[..., Any]

    def summary(self) -> dict[str, Any]:
        return {
            'name': self.name,
            'category': self.category,
            'routes': list(self.routes),
            'structured_output': self.structured_output,
            'read_only': bool(self.annotations.read_only_hint),
            'destructive': bool(self.annotations.destructive_hint),
            'idempotent': bool(self.annotations.idempotent_hint),
            'open_world': bool(self.annotations.open_world_hint),
            'parameters': [
                p for p in inspect.signature(self.func).parameters
                if p not in ('self', 'ctx')
            ],
        }


@dataclass(frozen=True)
class BoundToolSpec:
    definition: ToolDefinition
    fn: Callable[..., Any]

    @property
    def name(self) -> str:
        return self.definition.name

    @property
    def annotations(self) -> ToolAnnotations:
        return self.definition.annotations

    @property
    def routes(self) -> tuple[str, ...]:
        return self.definition.routes

    @property
    def structured_output(self) -> bool:
        return self.definition.structured_output


def studio_tool(
    name: str,
    *,
    read_only: bool = False,
    destructive: bool = False,
    idempotent: bool = False,
    open_world: bool = False,
    routes: tuple[str, ...] | list[str] = (),
    category: str = '',
    structured_output: bool = True,
):
    """Attach declarative MCP tool metadata (annotations + HTTP route mapping) to a ToolGroup method."""
    annotations = ToolAnnotations(
        readOnlyHint=read_only,
        destructiveHint=destructive,
        idempotentHint=idempotent,
        openWorldHint=open_world,
    )
    route_tuple = tuple(routes)

    def decorate(func: Callable[..., Any]) -> Callable[..., Any]:
        func._h3c_tool_meta = {
            'name': name,
            'annotations': annotations,
            'routes': route_tuple,
            'category': category,
            'structured_output': structured_output,
        }
        return func

    return decorate


class ToolServices:
    """Shared dependencies injected into every domain ToolGroup."""

    def __init__(self, client, guidance, state_dir=None):
        self.client = client
        self.guidance = guidance
        self.state_dir = state_dir
        self.ctx = NativeContextHelper(client)
        self._jobs = None
        self._jobs_lock = threading.Lock()

    @property
    def native_jobs(self) -> NativeJobs:
        with self._jobs_lock:
            if self._jobs is None:
                self._jobs = NativeJobs(self.client, self.state_dir, context_helper=self.ctx)
            return self._jobs

    def post(self, path: str, body: dict[str, Any], *, key: str | None = None, timeout: float | None = None) -> dict[str, Any]:
        return self.client.json(path, method='POST', body=body, key=key, timeout=timeout)


class ToolGroup:
    """Base class for a cohesive domain module of studio tools."""

    category: str = ''

    def __init__(self, services: ToolServices):
        self.services = services
        self.client = services.client
        self.guidance = services.guidance
        self.ctx = services.ctx

    def post(self, path: str, body: dict[str, Any], *, key: str | None = None, timeout: float | None = None) -> dict[str, Any]:
        return self.services.post(path, body, key=key, timeout=timeout)

    @property
    def native_jobs(self) -> NativeJobs:
        return self.services.native_jobs


def extract_group_definitions(group_cls: type[ToolGroup]) -> list[ToolDefinition]:
    found: list[ToolDefinition] = []
    for attr_name, value in group_cls.__dict__.items():
        meta = getattr(value, '_h3c_tool_meta', None)
        if meta is None:
            continue
        found.append(ToolDefinition(
            name=meta['name'],
            method_name=attr_name,
            annotations=meta['annotations'],
            routes=meta['routes'],
            category=meta['category'] or group_cls.category,
            structured_output=meta['structured_output'],
            func=value,
        ))
    return found
