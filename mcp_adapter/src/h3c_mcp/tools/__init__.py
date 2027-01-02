"""Modular H3 Continuity Studio MCP tools and declarative registry facade."""
from typing import Any

from ..context import JobHandle, Target, VideoSelection, managed_view
from .cast_library import CastLibraryTools
from .host import HostTools
from .jobs import JobTools
from .library import LibraryTools
from .media import MediaTools
from .media_pool import MediaPoolTools
from .nle_export import NleExportTools
from .presets import PresetTools
from .projects import ProjectTools
from .registry import BoundToolSpec, ToolDefinition, ToolGroup, ToolServices, extract_group_definitions
from .stills import StillsTools
from .story import StoryTools
from .takes import TakesTools
from .timeline import TimelineOperation, TimelineTools

TOOL_GROUPS: tuple[type[ToolGroup], ...] = (
    HostTools,
    ProjectTools,
    LibraryTools,
    MediaPoolTools,
    TimelineTools,
    NleExportTools,
    MediaTools,
    TakesTools,
    StoryTools,
    PresetTools,
    CastLibraryTools,
    StillsTools,
    JobTools,
)


def get_tool_definitions() -> dict[str, ToolDefinition]:
    """Return every registered h3_* ToolDefinition (introspectable without a live Studio)."""
    definitions: dict[str, ToolDefinition] = {}
    for group_cls in TOOL_GROUPS:
        for definition in extract_group_definitions(group_cls):
            if definition.name in definitions:
                raise RuntimeError(f'Duplicate MCP tool registration: {definition.name}')
            definitions[definition.name] = definition
    return definitions


def get_all_mapped_routes() -> set[str]:
    """Return the set of all 'METHOD /path' strings declared across all registered tools."""
    routes: set[str] = set()
    for definition in get_tool_definitions().values():
        routes.update(definition.routes)
    return routes


class StudioTools:
    """Bound tool facade exposing every registered `h3_*` method plus registry metadata."""

    def __init__(self, client, guidance, state_dir=None):
        self.services = ToolServices(client, guidance, state_dir)
        self.client = client
        self.guidance = guidance
        self.state_dir = state_dir
        self._specs: dict[str, BoundToolSpec] = {}
        self._groups: list[ToolGroup] = []
        for group_cls in TOOL_GROUPS:
            group = group_cls(self.services)
            self._groups.append(group)
            for definition in extract_group_definitions(group_cls):
                bound = getattr(group, definition.method_name)
                spec = BoundToolSpec(definition=definition, fn=bound)
                self._specs[definition.name] = spec
                setattr(self, definition.name, bound)

    def tool_specs(self) -> dict[str, BoundToolSpec]:
        return dict(self._specs)

    def tool_names(self) -> list[str]:
        return sorted(self._specs.keys())

    @property
    def jobs(self):
        return self.services.native_jobs


__all__ = [
    'BoundToolSpec',
    'JobHandle',
    'StudioTools',
    'TOOL_GROUPS',
    'Target',
    'TimelineOperation',
    'ToolDefinition',
    'VideoSelection',
    'get_all_mapped_routes',
    'get_tool_definitions',
    'managed_view',
]
