from __future__ import annotations

from .context import ExtensionContext
from .installer import (
    DEFAULT_REGISTRY_URL,
    fetch_registry,
    get_registry_url,
    install_extension,
    uninstall_extension,
)
from .loader import LoadedExtension, load_extension, sanitize_package_id
from .pipeline import (
    ExtensionHookError,
    call_tool,
    call_tool_async,
    run_hook,
    run_hook_async,
)
from .registry import (
    EXTENSION_ID_RE,
    VALID_HOOKS,
    VALID_UI_SLOTS,
    ExtensionRecord,
    discover_extensions,
    get_extensions_dir,
    load_manifest,
    resolve_active_stack,
)

__all__ = [
    "DEFAULT_REGISTRY_URL",
    "EXTENSION_ID_RE",
    "VALID_HOOKS",
    "VALID_UI_SLOTS",
    "ExtensionContext",
    "ExtensionHookError",
    "ExtensionRecord",
    "LoadedExtension",
    "call_tool",
    "call_tool_async",
    "discover_extensions",
    "fetch_registry",
    "get_extensions_dir",
    "get_registry_url",
    "install_extension",
    "load_extension",
    "load_manifest",
    "resolve_active_stack",
    "run_hook",
    "run_hook_async",
    "sanitize_package_id",
    "uninstall_extension",
]
