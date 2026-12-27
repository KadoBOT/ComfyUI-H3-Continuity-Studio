"""Leaf take-index, entry-cache, and sequence busy-check helpers.

Extracted from ``takes.py`` so lower-level modules (``nodes_core.locks``,
``patches``, ``stacks``, ``project_store_core``, ``stills``) can inspect
saved takes and sequence busy state without importing ``takes.py`` or
``timeline_node``.
"""

import json
import os
import sys
import threading
from collections import OrderedDict

import folder_paths
from safetensors import SafetensorError, safe_open

from . import store
from .node_contracts import RequestCancelled

BUSY = "Wait until this sequence's runs finish."
SEQUENCE_NODES = ("H3C_Timeline", "H3C_Sequence")

_ENTRY_CACHE = OrderedDict()
_ENTRY_CACHE_LOCK = threading.Lock()
_ENTRY_CACHE_MAX = 4096

_batch_busy_check = None


def register_batch_busy_check(fn):
    """Register the active-batch check callback (typically ``studio_batches_core.store.has_active_batch``)."""
    global _batch_busy_check
    _batch_busy_check = fn


def _check_cancelled(cancelled):
    if cancelled is not None and cancelled.is_set():
        raise RequestCancelled()


def clear_takes_cache():
    with _ENTRY_CACHE_LOCK:
        _ENTRY_CACHE.clear()


def _entry_cache_get(key):
    with _ENTRY_CACHE_LOCK:
        if key in _ENTRY_CACHE:
            _ENTRY_CACHE.move_to_end(key)
            return True, _ENTRY_CACHE[key]
        return False, None


def _entry_cache_put(key, value):
    with _ENTRY_CACHE_LOCK:
        _ENTRY_CACHE[key] = value
        _ENTRY_CACHE.move_to_end(key)
        if len(_ENTRY_CACHE) > _ENTRY_CACHE_MAX:
            _ENTRY_CACHE.popitem(last=False)


def _queue():
    """ComfyUI's running and waiting prompts; none outside a running ComfyUI. Its server module is looked up, not
    imported: importing it elsewhere loads all of ComfyUI."""
    instance = getattr(getattr(sys.modules.get("server"), "PromptServer", None), "instance", None)
    if instance is None:
        return [], []
    return instance.prompt_queue.get_current_queue_volatile()


def _sequences_root():
    locks_mod = sys.modules.get("h3_continuity.nodes_core.locks")
    if locks_mod is not None and hasattr(locks_mod, "sequences_root"):
        return locks_mod.sequences_root()
    return os.path.join(folder_paths.get_output_directory(), "h3_sequences")


def busy(folder):
    """Whether a running or waiting prompt may render into sequence `folder`: it has an H3 Timeline or H3 Sequence
    node named for the folder, or whose name is linked."""
    running, waiting = _queue()
    for item in [*running, *waiting]:
        for node in item[2].values():
            if not isinstance(node, dict) or node.get("class_type") not in SEQUENCE_NODES:
                continue
            name = (node.get("inputs") or {}).get("name")
            if not isinstance(name, str):
                return True
            try:
                if os.path.normcase(store.sequence_dir(_sequences_root(), name)) == os.path.normcase(folder):
                    return True
            except ValueError:
                continue
    if _batch_busy_check is not None:
        return _batch_busy_check(folder)
    batch_store = sys.modules.get("h3_continuity.studio_batches_core.store")
    if batch_store is not None and hasattr(batch_store, "has_active_batch"):
        return batch_store.has_active_batch(folder)
    return False


def read_entry(path, *, _stat=None):
    """The entry saved in latent file `path`'s metadata, or None when it can't be read.
    Cached by (normalized path, st_mtime_ns, st_size, st_ctime_ns, st_ino) so external edits
    and mtime-preserving os.replace() updates invalidate immediately."""
    try:
        st = _stat if _stat is not None else os.stat(path)
    except OSError:
        return None
    key = (os.path.normcase(os.path.abspath(path)), st.st_mtime_ns, st.st_size, st.st_ctime_ns, st.st_ino)
    hit, cached = _entry_cache_get(key)
    if hit:
        return cached
    try:
        with safe_open(path, framework="pt") as f:
            entry = json.loads((f.metadata() or {})["h3c"])
    except (OSError, KeyError, ValueError, SafetensorError):
        entry = None
    result = entry if isinstance(entry, dict) else None
    _entry_cache_put(key, result)
    return result


def _take_sort_key(take):
    return (str((take["entry"] or {}).get("created") or ""), take["folder"])


def _scan_take_folder(folder, relative):
    """Scan one `takes/<name>` folder and return {"folder", "entry", "bytes"}; raises OSError if unreadable."""
    subdir_path = os.path.join(folder, relative)
    total_bytes = 0
    latents = []
    with os.scandir(subdir_path) as items:
        for item in items:
            try:
                if item.is_file(follow_symlinks=True):
                    st = item.stat(follow_symlinks=True)
                    total_bytes += st.st_size
                    if item.name.endswith(".safetensors"):
                        latents.append((item.path, st))
            except OSError:
                continue
    entry = read_entry(latents[0][0], _stat=latents[0][1]) if len(latents) == 1 else None
    return {"folder": relative, "entry": entry, "bytes": total_bytes}


def saved_takes(folder, *, cancelled=None):
    """The folders under takes/, newest first: {"folder": "takes/<name>", "entry": its saved entry or None,
    "bytes": the size of its files}. Takes saved in the same second come in reverse order of their folders' names,
    which end in a count when they share a second."""
    root = os.path.join(folder, "takes")
    found = []
    try:
        root_it = os.scandir(root)
    except OSError:
        return found
    with root_it:
        subdirs = [entry for entry in root_it if entry.is_dir(follow_symlinks=True)]
    subdirs.sort(key=lambda e: e.name)
    for subdir in subdirs:
        _check_cancelled(cancelled)
        try:
            found.append(_scan_take_folder(folder, f"takes/{subdir.name}"))
        except OSError:
            continue
    return sorted(found, key=_take_sort_key, reverse=True)


def _active_manifest_items(manifest):
    """Return `(kind, key, target_id, entry)` tuples across active segments, bridges, layers, and patches."""
    found = []
    for entry in manifest.get("segments", []):
        if not isinstance(entry, dict):
            continue
        box_id = store.box_of(entry)
        if box_id:
            found.append(("box", box_id, box_id, entry))
    for entry in manifest.get("bridges", []):
        if not isinstance(entry, dict):
            continue
        box_id = entry.get("box") or (entry.get("timeline") or {}).get("bridge")
        if box_id:
            found.append(("bridge", f"bridge:{box_id}", box_id, entry))
    for entry in manifest.get("layers", []):
        if not isinstance(entry, dict):
            continue
        layer_id = entry.get("layer") or (entry.get("timeline") or {}).get("layer")
        if layer_id:
            found.append(("layer", f"layer:{layer_id}", layer_id, entry))
    for entry in manifest.get("patches", []):
        if not isinstance(entry, dict):
            continue
        patch_id = entry.get("patch") or (entry.get("timeline") or {}).get("patch")
        if patch_id:
            found.append(("patch", f"patch:{patch_id}", patch_id, entry))
    return found


def active_takes_map(manifest, parsed=None):
    """Map each box, bridge, and non-take patch target to its active immutable `created` ID or None when vacated."""
    from . import bridge_prompt
    result = {}
    if parsed is not None:
        for box in getattr(parsed, "boxes", ()):
            result[box.id] = None
        for bridge in getattr(parsed, "all_bridges", ()):
            if isinstance(bridge, dict) and bridge.get("before") and bridge_prompt.bridge_mode(bridge) != "replace":
                result[f"bridge:{bridge['before']}"] = None
        for box_patches in getattr(parsed, "patches", ()):
            for patch in box_patches or ():
                if isinstance(patch, dict) and patch.get("kind") != "take" and patch.get("id"):
                    result[f"patch:{patch['id']}"] = None
    for _kind, key, _target_id, entry in _active_manifest_items(manifest or {}):
        created = entry.get("created")
        if isinstance(created, str) and created:
            result[key] = created
    for box_id in (manifest or {}).get("vacated") or ():
        if isinstance(box_id, str) and box_id and box_id not in result:
            result[box_id] = None
    return result
