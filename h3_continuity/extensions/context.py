from __future__ import annotations

import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable


@dataclass
class ExtensionContext:
    """Lightweight runtime handle passed to every extension hook and tool call."""

    project_id: str | None
    project_dir: Path | None
    output_dir: Path | None
    timeline: dict[str, Any]
    config: dict[str, Any]
    generate_text: Callable[..., Any] | None
    queue_render: Callable[..., Any] | None
    logger: logging.Logger
    extra: dict[str, Any] = field(default_factory=dict)
