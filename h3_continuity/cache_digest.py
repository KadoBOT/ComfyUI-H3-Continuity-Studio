"""Leaf Merkle content-digest helper shared by disk_cache and protection."""

from __future__ import annotations

import hashlib
import math
import struct
from dataclasses import fields, is_dataclass

import torch

PART_DEPTH = 6
MAX_PARTS = 256


class Uncacheable(ValueError):
    """The result can't be cached: something it depends on can't be identified."""


def _tensor_digest(tensor):
    data = tensor.detach()
    if data.device.type != "cpu":
        data = data.cpu()
    data = data.contiguous().reshape(-1)
    h = hashlib.sha256(f"T{data.dtype}{tuple(tensor.shape)}".encode())
    if data.numel():
        h.update(memoryview(data.view(torch.uint8).numpy()))
    return h.digest()


def content_digest(value, parts=None, path="", depth=0):
    """A Merkle SHA-256 of `value`: tensors by dtype, shape and bytes, containers by their items. Records the hex
    digest of each part down to PART_DEPTH in `parts` (path -> digest). Raises Uncacheable for any other object."""

    def child(item, name):
        return content_digest(item, parts, f"{path}{name}", depth + 1)

    if value is None:
        result = hashlib.sha256(b"none").digest()
    elif isinstance(value, bool):
        result = hashlib.sha256(b"bool" + bytes([value])).digest()
    elif isinstance(value, int):
        result = hashlib.sha256(b"int" + str(value).encode()).digest()
    elif isinstance(value, float):
        result = hashlib.sha256(b"float" + (b"nan" if math.isnan(value) else struct.pack("<d", value))).digest()
    elif isinstance(value, str):
        result = hashlib.sha256(b"str" + value.encode("utf-8", "surrogatepass")).digest()
    elif isinstance(value, bytes):
        result = hashlib.sha256(b"bytes" + value).digest()
    elif isinstance(value, torch.Tensor):
        result = _tensor_digest(value)
    elif getattr(value, "is_nested", False) and isinstance(getattr(value, "tensors", None), (list, tuple)):
        h = hashlib.sha256(b"nested%d" % len(value.tensors))
        for index, item in enumerate(value.tensors):
            h.update(child(item, f".tensors[{index}]"))
        result = h.digest()
    elif isinstance(value, (list, tuple)):
        h = hashlib.sha256(b"%s%d" % (b"list" if isinstance(value, list) else b"tuple", len(value)))
        for index, item in enumerate(value):
            h.update(child(item, f"[{index}]"))
        result = h.digest()
    elif isinstance(value, dict):
        h = hashlib.sha256(b"dict%d" % len(value))
        for key in sorted(value, key=lambda item: (type(item).__name__, repr(item))):
            if not isinstance(key, (str, int, float, bool)) and key is not None:
                raise Uncacheable(f"{path or 'the value'} has a {type(key).__qualname__} key")
            h.update(content_digest(key))
            h.update(child(value[key], f"[{key!r}]" if not isinstance(key, str) else f".{key}"))
        result = h.digest()
    elif is_dataclass(value) and not isinstance(value, type):
        h = hashlib.sha256(f"dataclass {type(value).__module__}.{type(value).__qualname__}".encode())
        for field in fields(value):
            h.update(field.name.encode())
            h.update(child(getattr(value, field.name), f".{field.name}"))
        result = h.digest()
    else:
        raise Uncacheable(f"{path or 'the value'} is a {type(value).__qualname__}, which the cache can't compare")
    if parts is not None and path and depth <= PART_DEPTH and len(parts) < MAX_PARTS:
        parts[path] = result.hex()
    return result
