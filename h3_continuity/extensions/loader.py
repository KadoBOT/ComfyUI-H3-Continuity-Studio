from __future__ import annotations

import importlib.util
import sys
import types
from dataclasses import dataclass
from typing import Any, Callable

from .registry import ExtensionRecord

_NAMESPACE_ROOT = "h3c_ext"
_CACHE: dict[tuple[str, str], LoadedExtension] = {}


@dataclass
class LoadedExtension:
    """Loaded Python module and validated HOOKS/TOOLS maps for an extension."""

    record: ExtensionRecord
    package_name: str
    module: types.ModuleType
    hooks: dict[str, Callable[..., Any]]
    tools: dict[str, Callable[..., Any]]


def sanitize_package_id(ext_id: str) -> str:
    """Convert a kebab-case extension ID into a valid Python package identifier."""
    return ext_id.replace("-", "_")


def _ensure_namespace_root() -> types.ModuleType:
    root_mod = sys.modules.get(_NAMESPACE_ROOT)
    if root_mod is None:
        root_mod = types.ModuleType(_NAMESPACE_ROOT)
        root_mod.__path__ = []  # type: ignore[attr-defined]
        root_mod.__package__ = _NAMESPACE_ROOT
        sys.modules[_NAMESPACE_ROOT] = root_mod
    return root_mod


def _evict_package(package_name: str) -> None:
    prefix = f"{package_name}."
    for mod_name in [k for k in sys.modules if k == package_name or k.startswith(prefix)]:
        sys.modules.pop(mod_name, None)


def invalidate_extension(ext_id: str) -> None:
    """Evict cached LoadedExtension entries and synthetic sys.modules entries for `ext_id`."""
    for key in [k for k in _CACHE if k[0] == ext_id]:
        _CACHE.pop(key, None)
    package_name = f"{_NAMESPACE_ROOT}.{sanitize_package_id(ext_id)}"
    _evict_package(package_name)


def load_extension(record: ExtensionRecord, *, reload: bool = False) -> LoadedExtension:
    """Load an extension's entrypoint inside synthetic package h3c_ext.<sanitized_id>."""
    cache_key = (record.id, str(record.entry))
    if not reload and cache_key in _CACHE:
        return _CACHE[cache_key]

    _ensure_namespace_root()
    package_name = f"{_NAMESPACE_ROOT}.{sanitize_package_id(record.id)}"
    if reload:
        _evict_package(package_name)

    pkg_mod = sys.modules.get(package_name)
    if pkg_mod is None:
        pkg_mod = types.ModuleType(package_name)
        pkg_mod.__path__ = [str(record.root)]  # type: ignore[attr-defined]
        pkg_mod.__package__ = package_name
        sys.modules[package_name] = pkg_mod

    mod_name = f"{package_name}.{record.entry.stem}"
    spec = importlib.util.spec_from_file_location(mod_name, record.entry)
    if spec is None or spec.loader is None:
        raise ImportError(f"Could not load module spec for {record.entry}")

    module = importlib.util.module_from_spec(spec)
    module.__package__ = package_name
    sys.modules[mod_name] = module
    try:
        spec.loader.exec_module(module)
    except Exception:
        sys.modules.pop(mod_name, None)
        raise

    raw_hooks = getattr(module, "HOOKS", {})
    raw_tools = getattr(module, "TOOLS", {})
    if not isinstance(raw_hooks, dict):
        raise ValueError(f"Extension {record.id!r} HOOKS must be a dict")
    if not isinstance(raw_tools, dict):
        raise ValueError(f"Extension {record.id!r} TOOLS must be a dict")

    for hook_name in record.hooks:
        fn = raw_hooks.get(hook_name)
        if not callable(fn):
            raise ValueError(f"Extension {record.id!r} declares hook {hook_name!r} but HOOKS[{hook_name!r}] is missing or not callable")

    for tool_name in record.tools:
        fn = raw_tools.get(tool_name)
        if not callable(fn):
            raise ValueError(f"Extension {record.id!r} declares tool {tool_name!r} but TOOLS[{tool_name!r}] is missing or not callable")

    loaded = LoadedExtension(
        record=record,
        package_name=package_name,
        module=module,
        hooks=dict(raw_hooks),
        tools=dict(raw_tools),
    )
    _CACHE[cache_key] = loaded
    return loaded


__all__ = [
    "LoadedExtension",
    "invalidate_extension",
    "load_extension",
    "sanitize_package_id",
]
