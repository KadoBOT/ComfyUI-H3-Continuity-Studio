"""Leaf weight-file fingerprinting helper shared by disk_cache and run_record."""

from __future__ import annotations

import hashlib
import os
import threading
from collections import OrderedDict

WEIGHT_FOLDERS = ("diffusion_models", "unet", "checkpoints", "loras", "vae", "text_encoders", "clip")
_WEIGHT_FINGERPRINT_BYTES = 65536
_WEIGHT_FINGERPRINT_CACHE: OrderedDict = OrderedDict()
_WEIGHT_FINGERPRINT_LOCK = threading.Lock()
_WEIGHT_FINGERPRINT_MAX = 2048


def _resolve_weight_path(filename, folders=WEIGHT_FOLDERS):
    if not isinstance(filename, str):
        return None
    cleaned = filename.strip()
    if not cleaned or cleaned == "None":
        return None
    try:
        import folder_paths
    except ImportError:
        return None
    for folder in folders:
        try:
            path = folder_paths.get_full_path(folder, filename)
        except Exception:
            path = None
        if path and os.path.isfile(path):
            return path
    return None


def weight_fingerprint(filename, folders=WEIGHT_FOLDERS):
    """Short fingerprint of a resolved weight file on disk (stat + header/tail SHA-256), or None if unresolved."""
    path = _resolve_weight_path(filename, folders)
    if path is None:
        return None
    try:
        st = os.stat(path)
    except OSError:
        return None
    key = (os.path.normcase(os.path.abspath(path)), st.st_size, st.st_mtime_ns, st.st_ctime_ns, st.st_ino)
    with _WEIGHT_FINGERPRINT_LOCK:
        cached = _WEIGHT_FINGERPRINT_CACHE.get(key)
        if cached is not None:
            _WEIGHT_FINGERPRINT_CACHE.move_to_end(key)
            return cached
    h = hashlib.sha256(f"{st.st_size}:{st.st_mtime_ns}\0".encode())
    try:
        with open(path, "rb") as handle:
            h.update(handle.read(_WEIGHT_FINGERPRINT_BYTES))
            if st.st_size > _WEIGHT_FINGERPRINT_BYTES:
                tail_offset = max(_WEIGHT_FINGERPRINT_BYTES, st.st_size - _WEIGHT_FINGERPRINT_BYTES)
                handle.seek(tail_offset)
                h.update(handle.read(_WEIGHT_FINGERPRINT_BYTES))
    except OSError:
        return None
    digest = h.hexdigest()[:16]
    with _WEIGHT_FINGERPRINT_LOCK:
        _WEIGHT_FINGERPRINT_CACHE[key] = digest
        _WEIGHT_FINGERPRINT_CACHE.move_to_end(key)
        if len(_WEIGHT_FINGERPRINT_CACHE) > _WEIGHT_FINGERPRINT_MAX:
            _WEIGHT_FINGERPRINT_CACHE.popitem(last=False)
    return digest
