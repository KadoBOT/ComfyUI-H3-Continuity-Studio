"""Shared atomic file staging helpers: unique temp files, fsync, retryable replace, and cleanup."""

import contextlib
import json
import os
import tempfile
import time


_RETRYABLE_WINERRORS = frozenset({5, 32, 33})  # ERROR_ACCESS_DENIED, ERROR_SHARING_VIOLATION, ERROR_LOCK_VIOLATION


def _is_retryable_replace_error(exc):
    if isinstance(exc, PermissionError):
        return True
    return getattr(exc, "winerror", None) in _RETRYABLE_WINERRORS


def replace_with_retry(src, dst, *, attempts=6, base_delay=0.015):
    """Atomically replace `dst` with `src`, retrying transient Windows `PermissionError` and sharing-violation locks."""
    for attempt in range(attempts):
        try:
            os.replace(src, dst)
            return
        except OSError as exc:
            if not _is_retryable_replace_error(exc) or attempt + 1 >= attempts:
                raise
            time.sleep(base_delay * (2 ** attempt))


def fsync_path(path):
    """Flush file data at `path` to disk after an external writer closes it."""
    try:
        with open(path, "r+b") as handle:
            os.fsync(handle.fileno())
    except OSError:
        try:
            with open(path, "rb") as handle:
                os.fsync(handle.fileno())
        except OSError:
            pass


def _remove_quiet(path):
    if path and os.path.exists(path):
        try:
            os.remove(path)
        except OSError:
            pass


@contextlib.contextmanager
def atomic_write_path(dst, *, prefix=None, suffix=None, fsync=True, replace_fn=None, track_tmp=None):
    """Stage a file write through a unique temporary file in `dst`'s directory, then atomically replace `dst`.

    Closes the allocated descriptor before yielding `tmp_path` so external writers (`av.open`, `PIL.Image.save`,
    `safetensors.torch.save_file`) can open the path on Windows. Removes the temporary file on any error.
    """
    dst_abs = os.path.abspath(os.fspath(dst))
    parent = os.path.dirname(dst_abs)
    os.makedirs(parent, exist_ok=True)
    if prefix is None:
        prefix = f".{os.path.basename(dst_abs)}."
    if suffix is None:
        ext = os.path.splitext(dst_abs)[1]
        suffix = f".tmp{ext}" if ext else ".tmp"
    fd, tmp_path = tempfile.mkstemp(dir=parent, prefix=prefix, suffix=suffix)
    with (track_tmp(tmp_path) if track_tmp is not None else contextlib.nullcontext()):
        os.close(fd)
        try:
            yield tmp_path
            if fsync and os.path.exists(tmp_path):
                fsync_path(tmp_path)
            if replace_fn is not None:
                replace_fn(tmp_path, dst_abs)
            else:
                replace_with_retry(tmp_path, dst_abs)
            tmp_path = None
        finally:
            _remove_quiet(tmp_path)


def atomic_write_json(dst, data, *, indent=2, ensure_ascii=True, prefix=None, suffix=".tmp", mode=None, track_tmp=None):
    """Write JSON `data` to a unique temporary file in `dst`'s directory, fsync it, and atomically replace `dst`."""
    dst_abs = os.path.abspath(os.fspath(dst))
    parent = os.path.dirname(dst_abs)
    os.makedirs(parent, exist_ok=True)
    if prefix is None:
        prefix = f".{os.path.basename(dst_abs)}."
    fd, tmp_path = tempfile.mkstemp(dir=parent, prefix=prefix, suffix=suffix)
    with (track_tmp(tmp_path) if track_tmp is not None else contextlib.nullcontext()):
        try:
            if mode is not None and os.name == "posix":
                if hasattr(os, "fchmod"):
                    os.fchmod(fd, mode)
                else:
                    os.chmod(tmp_path, mode)
            handle = os.fdopen(fd, "w", encoding="utf-8")
            fd = None
            with handle:
                json.dump(data, handle, indent=indent, ensure_ascii=ensure_ascii)
                handle.flush()
                os.fsync(handle.fileno())
            if mode is not None and os.name == "posix":
                os.chmod(tmp_path, mode)
            replace_with_retry(tmp_path, dst_abs)
            tmp_path = None
        finally:
            if fd is not None:
                try:
                    os.close(fd)
                except OSError:
                    pass
            _remove_quiet(tmp_path)
