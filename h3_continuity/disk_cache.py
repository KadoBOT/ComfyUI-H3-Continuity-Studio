"""H3 Disk Cache: keeps a sampler's result on disk, keyed by what it was made from.

The node sits after a sampler. Its `result` input is lazy: when a result made from the same inputs is on disk, the node
loads it and never asks for the sampler's output, so the sampler and everything only it needs do not run.

The key is built from two parts:

- **The keys:** the values that change from run to run (for H3 Timeline: positive, latent and seed). They are hashed
  by content, tensor bytes included, so the same box rendered into another sequence finds its result again.
- **The rest of the graph above `result`:** each node's class, its widget values and its fingerprint (`is_changed`).
  Node ids are not part of it, so rearranging a workflow keeps its results. A link from a node that already ran for
  one of the keys (a settings node that also feeds the Timeline, say) is hashed by the value it carries, so its
  other outputs (the second-pass size) do not change the first pass's key.

ComfyUI's own cache can't do this: it lives in RAM, keeps results only while their exact node signatures repeat, and
the Timeline's signature changes with every saved box. A link from a key source that is not itself a key makes the
result uncacheable rather than risk returning a result made from different inputs.
"""

import contextlib
import datetime
import hashlib
import json
import math
import os
import re
import struct
import tempfile
import threading
import time
from collections import OrderedDict
from dataclasses import fields, is_dataclass

from . import atomic_io

import torch
from safetensors import SafetensorError, safe_open
from safetensors.torch import save_file

import folder_paths
from comfy_api.latest import io, ui
from comfy_execution.graph_utils import ExecutionBlocker, is_link

from . import validation

CATEGORY = "H3 Continuity"
VERSION = "h3c-disk-cache-v1"
FOLDER = "h3c_cache"
MODES = ("use", "refresh", "off")
NAMESPACE = re.compile(r"[A-Za-z0-9_-]{1,64}\Z")
KEY_GROUP = "keys"
# Parts of each key recorded beside a result, to say which part changed when a later run finds no result.
PART_DEPTH = 6
MAX_PARTS = 256

WEIGHT_FOLDERS = ("diffusion_models", "unet", "checkpoints", "loras", "vae", "text_encoders", "clip")
_WEIGHT_INPUT_FOLDERS = {
    "unet_name": ("diffusion_models", "unet"),
    "ckpt_name": ("checkpoints",),
    "vae_name": ("vae",),
}
_CLIP_INPUT = re.compile(r"clip_name(?:_?\d+)?")
_LORA_INPUT = re.compile(r"lora(?:_name)?(_?\d+)?")

# Per-namespace storage caps and miss-diagnostic scan budget (overridable via environment variables).
DEFAULT_MAX_BYTES = 16 * 1024 * 1024 * 1024
DEFAULT_MAX_ENTRIES = 256
DEFAULT_MISS_SCAN_LIMIT = 64
DEFAULT_STALE_TMP_SECONDS = 3600.0

ENV_MAX_BYTES = "H3C_DISK_CACHE_MAX_BYTES"
ENV_MAX_ENTRIES = "H3C_DISK_CACHE_MAX_ENTRIES"
ENV_MISS_SCAN_LIMIT = "H3C_DISK_CACHE_MISS_SCAN_LIMIT"
ENV_STALE_TMP_SECONDS = "H3C_DISK_CACHE_STALE_TMP_SECONDS"


class Uncacheable(ValueError):
    """The result can't be cached: something it depends on can't be identified."""


# --- content hashing -------------------------------------------------------------------------------------------------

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


# --- graph hashing ---------------------------------------------------------------------------------------------------

def node_class(class_type):
    import nodes
    return nodes.NODE_CLASS_MAPPINGS.get(class_type)


def _has_fingerprint(cls):
    if cls is None:
        return False
    try:
        from comfy_api.internal import _ComfyNodeInternal, first_real_override
        if issubclass(cls, _ComfyNodeInternal) and first_real_override(cls, "fingerprint_inputs") is not None:
            return True
    except (ImportError, TypeError, ValueError):
        pass
    return hasattr(cls, "IS_CHANGED")


def _is_nan(value):
    if isinstance(value, float):
        return math.isnan(value)
    if isinstance(value, (list, tuple)):
        return any(_is_nan(item) for item in value)
    return False


def _literal(value):
    return json.dumps(value, sort_keys=True, default=repr)


def _resolve_weight_path(filename, folders=WEIGHT_FOLDERS):
    if not isinstance(filename, str):
        return None
    cleaned = filename.strip()
    if not cleaned or cleaned == "None":
        return None
    for folder in folders:
        try:
            path = folder_paths.get_full_path(folder, filename)
        except Exception:
            path = None
        if path and os.path.isfile(path):
            return path
    return None


def weight_fingerprint_for_path(path):
    """Short fingerprint of a weight file at `path` on disk (stat + header/tail SHA-256), or None if missing/unreadable."""
    from . import continuity_resolution

    return continuity_resolution.weight_fingerprint_for_path(path)


def weight_fingerprint(filename, folders=WEIGHT_FOLDERS):
    """Short fingerprint of a resolved weight file on disk (stat + header/tail SHA-256), or None if unresolved."""
    path = _resolve_weight_path(filename, folders)
    if path is None:
        return None
    return weight_fingerprint_for_path(path)


def bundled_weight_fingerprint(
    tag: str,
    path_or_fn,
    filename_or_fn,
    strength=0.0,
    *,
    enabled=True,
):
    """Return a deterministic off-sentinel when inactive, stamp the bundled weight when active/linked, or NaN on invalid input."""
    from . import continuity_resolution

    def _compute():
        if enabled is not None and not continuity_resolution.is_link(enabled):
            if not isinstance(enabled, bool):
                raise TypeError("enabled must be a boolean")
            if not enabled:
                return (tag, "off")
        if strength is None or continuity_resolution.is_link(strength):
            resolved_path = path_or_fn() if callable(path_or_fn) else path_or_fn
            resolved_name = filename_or_fn() if callable(filename_or_fn) else filename_or_fn
            fp = weight_fingerprint_for_path(resolved_path)
            return (tag, resolved_name, fp)
        if isinstance(strength, bool):
            raise TypeError("strength must be a number")
        val = float(strength)
        if not math.isfinite(val):
            return float("nan")
        if val <= 0.0:
            return (tag, "off")
        resolved_path = path_or_fn() if callable(path_or_fn) else path_or_fn
        resolved_name = filename_or_fn() if callable(filename_or_fn) else filename_or_fn
        fp = weight_fingerprint_for_path(resolved_path)
        return (tag, resolved_name, fp)

    return validation.safe_fingerprint(_compute)


def node_weights_fingerprint(class_type: str, inputs: dict):
    """Compute a deterministic cache fingerprint for a node registered in ``continuity_resolution.NODE_WEIGHT_SPECS``."""
    from . import continuity_resolution

    return continuity_resolution.node_weights_fingerprint(class_type, inputs)


def _combine_lora_fingerprints(lora_items, single_value=False):
    fps = []
    seen = set()
    for item in lora_items:
        lora_name = item.get("name") if isinstance(item, dict) else None
        if not isinstance(lora_name, str) or lora_name in seen:
            continue
        seen.add(lora_name)
        fp = weight_fingerprint(lora_name, ("loras",))
        if fp is not None:
            fps.append((lora_name, fp))
    if not fps:
        return None
    if single_value and len(fps) == 1:
        return fps[0][1]
    return hashlib.sha256("\0".join(f"{name}={fp}" for name, fp in fps).encode("utf-8", "surrogatepass")).hexdigest()[:16]


def _input_weight_fingerprint(name, value, class_type="", has_lora_list=False):
    if isinstance(value, str):
        if name in _WEIGHT_INPUT_FOLDERS:
            return weight_fingerprint(value, _WEIGHT_INPUT_FOLDERS[name])
        if _CLIP_INPUT.fullmatch(name):
            return weight_fingerprint(value, ("text_encoders", "clip"))
        if _LORA_INPUT.fullmatch(name):
            return weight_fingerprint(value, ("loras",))
        if not has_lora_list:
            from . import run_record
            if run_record._is_lora_node(class_type) or run_record._is_lora_input(name):
                return _combine_lora_fingerprints(run_record._inline_loras(value))
    elif isinstance(value, (dict, list, tuple)):
        from . import run_record
        is_single_dict = isinstance(value, dict) and not isinstance(value.get("__value__"), (list, tuple))
        return _combine_lora_fingerprints(
            run_record._loras({name: value}, class_type),
            single_value=is_single_dict,
        )
    return None


def _extract_lora_stack_names(value, *, clip_linked=True):
    """Extract ordered, deduplicated active LoRA filenames from a literal or evaluated LORA_STACK."""
    names = []
    seen = set()

    def _walk(item):
        if not isinstance(item, (list, tuple)):
            return
        if len(item) >= 2 and isinstance(item[0], str):
            name = item[0].strip()
            if not name or name == "None":
                return
            try:
                sm = float(item[1])
            except (TypeError, ValueError):
                sm = None
            if len(item) >= 3 and item[2] is not None:
                try:
                    sc = float(item[2])
                except (TypeError, ValueError):
                    sc = None
            else:
                sc = 0.0
            eff_sc = sc if clip_linked else 0.0
            if sm == 0.0 and eff_sc == 0.0:
                return
            if name not in seen:
                seen.add(name)
                names.append(name)
            return
        for sub in item:
            _walk(sub)

    _walk(value)
    return tuple(names)


def _links(node):
    for name, value in node.get("inputs", {}).items():
        if is_link(value):
            yield name, str(value[0]), int(value[1])


def _ancestors(dynprompt, start):
    seen, stack = set(), list(start)
    while stack:
        node_id = stack.pop()
        if node_id in seen or not dynprompt.has_node(node_id):
            continue
        seen.add(node_id)
        stack.extend(source for _, source, _ in _links(dynprompt.get_node(node_id)))
    return seen


_SEGMENT_UNAVAILABLE = object()
_STACK_UNAVAILABLE = object()


def _protection_module():
    import importlib
    return importlib.import_module(f"{__package__}.protection")


class GraphHasher:
    """Hashes the graph above a link. `keys` maps (source id, slot) to the key name it stands for; `outputs(id)`
    returns a node's outputs from this run, or None; `key_values` maps key names to their evaluated values."""

    def __init__(self, dynprompt, keys, outputs, key_values=None):
        self.dynprompt, self.keys, self.outputs = dynprompt, keys, outputs
        self.key_values = key_values if key_values is not None else {}
        self.key_sources = {source for source, _ in keys}
        self.ran = _ancestors(dynprompt, self.key_sources)
        self.memo = {}

    def label(self, node_id):
        node = self.dynprompt.get_node(node_id)
        return f"{node.get('class_type', '?')} (node {node_id})"

    def link(self, consumer, name, source, slot):
        if (source, slot) in self.keys:
            return f"key:{self.keys[(source, slot)]}"
        if source in self.key_sources:
            raise Uncacheable(f"{self.label(consumer)} input '{name}' reads output {slot} of {self.label(source)}, which "
                              "is not one of the cache keys; connect that output to a key as well")
        if source in self.ran:
            # Already computed for a key, so its value is known: hash what the link carries, not the node's inputs.
            outputs = self.outputs(source)
            if outputs is not None and slot < len(outputs):
                try:
                    return "value:" + content_digest(outputs[slot]).hex()
                except Uncacheable:
                    pass
        return f"node:{self.node(source)}:{slot}"

    def _resolve_segment(self, segment_link):
        """Resolve an `H3C_SEGMENT` link from evaluated `outputs`, transparently traversing unevaluated
        `H3C_ContinuityProtection` (`slot == 2`) nodes during `check_lazy_status`.

        Returns ``_SEGMENT_UNAVAILABLE`` when the output is not yet evaluated or cannot be traversed.
        """
        seen = set()
        cur = segment_link
        while is_link(cur):
            src_id, slot = str(cur[0]), int(cur[1])
            if (src_id, slot) in seen:
                return _SEGMENT_UNAVAILABLE
            seen.add((src_id, slot))
            values = self.outputs(src_id)
            if values is not None and 0 <= slot < len(values):
                segment = values[slot]
                if isinstance(segment, (tuple, list)) and len(segment) == 1:
                    segment = segment[0]
                return segment
            if not self.dynprompt.has_node(src_id):
                return _SEGMENT_UNAVAILABLE
            src_node = self.dynprompt.get_node(src_id)
            if src_node.get("class_type") == "H3C_ContinuityProtection" and slot == 2:
                src_inputs = src_node.get("inputs") or {}
                enabled_in = src_inputs.get("enabled")
                if is_link(enabled_in) and str(enabled_in[0]) not in self.ran:
                    return _SEGMENT_UNAVAILABLE
                cur = src_inputs.get("segment")
                continue
            return _SEGMENT_UNAVAILABLE
        return _SEGMENT_UNAVAILABLE

    def _resolve_scalar_input(self, inputs, name, default=None, *, label="node"):
        """Resolve a literal or pre-evaluated (key-ancestor) link input value; raise Uncacheable otherwise."""
        if name not in inputs:
            return default
        raw = inputs[name]
        if not is_link(raw):
            return default if raw is None else raw
        src_id, slot = str(raw[0]), int(raw[1])
        if src_id not in self.ran:
            raise Uncacheable(f"{label} dynamic link input '{name}' cannot be pre-hashed")
        values = self.outputs(src_id)
        if values is None or not (0 <= slot < len(values)):
            raise Uncacheable(f"{label} dynamic link input '{name}' is not available")
        val = values[slot]
        if isinstance(val, (tuple, list)) and len(val) == 1:
            val = val[0]
        return default if val is None else val

    def _resolve_segment_input(self, node_id, inputs):
        segment_link = inputs.get("segment")
        if not is_link(segment_link):
            raise Uncacheable(f"{self.label(node_id)} requires a linked segment output")
        segment = self._resolve_segment(segment_link)
        if segment is _SEGMENT_UNAVAILABLE:
            raise Uncacheable(f"{self.label(node_id)} segment output is not available")
        if segment is None or not hasattr(segment, "carried_video"):
            raise Uncacheable(f"{self.label(node_id)} segment is missing carried_video")
        return segment

    def _resolve_ran_inputs(self, inputs, keys):
        resolved_values = {}
        for key in keys:
            raw = inputs.get(key)
            if is_link(raw) and str(raw[0]) in self.ran:
                src_values = self.outputs(str(raw[0]))
                src_slot = int(raw[1])
                if src_values is not None and 0 <= src_slot < len(src_values):
                    val = src_values[src_slot]
                    if isinstance(val, (tuple, list)) and len(val) == 1:
                        val = val[0]
                    resolved_values[key] = val
        return resolved_values

    def _resolve_protection_context_windows(self, start_node_id, start_inputs, segment, policy, *, strength=0.0):
        """Determine whether upstream Context Windows affect an active H3C_ContinuityProtection node."""
        from . import continuity_resolution
        protection = _protection_module()
        cur_link = start_inputs.get("model")
        seen = {str(start_node_id)}
        has_windowed_work = continuity_resolution.segment_has_windowed_protection_work(segment, strength=strength)
        while is_link(cur_link):
            nid, slot = str(cur_link[0]), int(cur_link[1])
            if nid in seen:
                break
            seen.add(nid)
            if nid in self.ran:
                values = self.outputs(nid)
                if values is not None and 0 <= slot < len(values):
                    model_obj = values[slot]
                    if isinstance(model_obj, (tuple, list)) and len(model_obj) == 1:
                        model_obj = model_obj[0]
                    opts = getattr(model_obj, "model_options", None)
                    if isinstance(opts, dict):
                        if opts.get("context_handler") is not None:
                            if policy == "error":
                                raise Uncacheable("continuity protection rejects Context Windows when on_context_windows='error'")
                            fits_one, _, _ = protection._context_windows_fit(model_obj, segment)
                            if fits_one:
                                return "stripped_single_window"
                            return "windowed_multi_window" if has_windowed_work else "passthrough_multi_window"
                        return "none"
            if not self.dynprompt.has_node(nid):
                break
            node = self.dynprompt.get_node(nid)
            ctype = node.get("class_type", "")
            ninputs = node.get("inputs", {})
            if ctype == "H3C_ContextWindows":
                seg_link = ninputs.get("segment")
                has_segment = is_link(seg_link)
                cw_frames = None
                if has_segment:
                    cw_seg = self._resolve_segment(seg_link)
                    if cw_seg is _SEGMENT_UNAVAILABLE:
                        raise Uncacheable("context windows segment output is not available")
                    cw_frames = getattr(cw_seg, "frames", None)
                c_len = self._resolve_scalar_input(
                    ninputs, "context_length", continuity_resolution.DEFAULT_CONTEXT_WINDOW_FRAMES,
                    label="context windows",
                )
                c_ov = self._resolve_scalar_input(
                    ninputs, "context_overlap", continuity_resolution.DEFAULT_CONTEXT_WINDOW_OVERLAP,
                    label="context windows",
                )
                min_f = self._resolve_scalar_input(ninputs, "min_frames", 0, label="context windows")
                cw_settings = continuity_resolution.active_context_windows_settings(
                    ninputs,
                    cw_frames,
                    has_segment=has_segment,
                    resolved_values={
                        "context_length": c_len,
                        "context_overlap": c_ov,
                        "min_frames": min_f,
                    },
                )
                if cw_settings is None:
                    cur_link = ninputs.get("model")
                    continue
                if policy == "error":
                    raise Uncacheable("continuity protection rejects Context Windows when on_context_windows='error'")
                length, overlap = cw_settings
                fits_one, _, _ = continuity_resolution.context_windows_fit(
                    getattr(segment, "frames", None), length, overlap
                )
                if fits_one:
                    return "stripped_single_window"
                return "windowed_multi_window" if has_windowed_work else "passthrough_multi_window"
            if ctype == "H3C_ContinuityProtection":
                break
            if ctype in ("MiniMaxH3ContextWindows", "MiniMaxH3ContextWindowsNode") or "ContextWindows" in ctype:
                raise Uncacheable(f"upstream {ctype} requires live Context Windows resolution")
            if ctype in continuity_resolution.MODEL_BRANCH_NODES:
                try:
                    branch_seg = self._resolve_segment_input(nid, ninputs)
                except Uncacheable:
                    break
                active_key = continuity_resolution.active_model_input(
                    ninputs, branch_seg.carried_video is not None
                )
                cur_link = ninputs.get(active_key)
                continue
            cur_link = ninputs.get("model")
        return "none"

    def _upstream_active_protection_windowed_stabilization(self, start_node_id, start_inputs):
        """Return bool(strength > 0.0) if an active upstream H3C_ContinuityProtection feeds this Context Windows node, else None."""
        from . import continuity_resolution
        protection = _protection_module()
        cur_link = start_inputs.get("model")
        seen = {str(start_node_id)}
        while is_link(cur_link):
            nid = str(cur_link[0])
            if nid in seen:
                break
            seen.add(nid)
            if not self.dynprompt.has_node(nid):
                break
            node = self.dynprompt.get_node(nid)
            ctype = node.get("class_type", "")
            ninputs = node.get("inputs", {})
            if ctype == "H3C_ContinuityProtection":
                try:
                    enabled_val = self._resolve_scalar_input(ninputs, "enabled", True, label="continuity protection")
                except Uncacheable:
                    return None
                if enabled_val is False or not isinstance(enabled_val, bool):
                    return None
                segment_link = ninputs.get("segment")
                if not is_link(segment_link):
                    return None
                segment = self._resolve_segment(segment_link)
                if segment is _SEGMENT_UNAVAILABLE or segment is None:
                    return None
                if protection.passthrough_reason(segment):
                    return None
                try:
                    strength = self._resolve_scalar_input(
                        ninputs,
                        "strength",
                        getattr(protection, "DEFAULT_STRENGTH", 0.70),
                        label="continuity protection",
                    )
                except Uncacheable:
                    return None
                if isinstance(strength, bool):
                    return None
                try:
                    strength_f = float(strength)
                except (TypeError, ValueError):
                    return None
                if not math.isfinite(strength_f) or not 0.0 <= strength_f <= 1.0:
                    return None
                return bool(strength_f > 0.0)
            if ctype in continuity_resolution.MODEL_BRANCH_NODES:
                try:
                    branch_seg = self._resolve_segment_input(nid, ninputs)
                except Uncacheable:
                    break
                active_key = continuity_resolution.active_model_input(
                    ninputs, branch_seg.carried_video is not None
                )
                cur_link = ninputs.get(active_key)
                continue
            cur_link = ninputs.get("model")
        return None

    def node(self, node_id):
        if node_id in self.memo:
            return self.memo[node_id]
        if not self.dynprompt.has_node(node_id):
            raise Uncacheable(f"node {node_id} is missing from the queued prompt")
        node = self.dynprompt.get_node(node_id)
        class_type = node.get("class_type", "")
        inputs = node.get("inputs", {})
        resolved = None
        scene_lora_desc = None
        extra_desc = None
        skip_is_changed = False
        lora_stack_names = ()
        from . import continuity_resolution
        if class_type == 'H3C_ContinuityProtection':
            enabled_val = self._resolve_scalar_input(inputs, "enabled", True, label="continuity protection")
            if not isinstance(enabled_val, bool):
                raise Uncacheable("continuity protection enabled input must be boolean")
            skip_is_changed = True
            if enabled_val is False:
                # A disabled protection node returns model/latent unchanged; its segment is not sampled.
                inputs = continuity_resolution.filter_protection_passthrough_inputs(inputs)
            else:
                protection = _protection_module()
                segment_link = inputs.get('segment')
                if not is_link(segment_link):
                    raise Uncacheable(f"{self.label(node_id)} requires a linked segment output")
                segment = self._resolve_segment(segment_link)
                if segment is _SEGMENT_UNAVAILABLE or segment is None:
                    raise Uncacheable(f"{self.label(node_id)} segment output is not available")
                if protection.passthrough_reason(segment):
                    # A fresh/passthrough protection node returns model/latent unchanged; ignore protection-only widgets.
                    inputs = continuity_resolution.filter_protection_passthrough_inputs(inputs)
                else:
                    cw_policies = getattr(protection, "CONTEXT_WINDOWS_POLICIES", ("auto", "error"))
                    policy = self._resolve_scalar_input(
                        inputs, "on_context_windows", "auto", label="continuity protection"
                    )
                    if policy not in cw_policies:
                        raise Uncacheable(f"continuity protection unsupported on_context_windows policy {policy!r}")
                    strength = self._resolve_scalar_input(
                        inputs, "strength", getattr(protection, "DEFAULT_STRENGTH", 0.70), label="continuity protection"
                    )
                    if isinstance(strength, bool):
                        raise Uncacheable("continuity protection strength must be a number, not bool")
                    try:
                        strength_f = float(strength)
                    except (TypeError, ValueError):
                        raise Uncacheable("continuity protection strength must be numeric") from None
                    if not math.isfinite(strength_f) or not 0.0 <= strength_f <= 1.0:
                        raise Uncacheable("continuity protection strength must be between 0 and 1")
                    cw_state = self._resolve_protection_context_windows(
                        node_id, inputs, segment, policy, strength=strength_f
                    )
                    if cw_state == "passthrough_multi_window":
                        inputs = continuity_resolution.filter_protection_passthrough_inputs(inputs)
                    else:
                        if not hasattr(protection, "cache_descriptor"):
                            raise Uncacheable("continuity protection cache descriptor is unavailable")
                        prot_mode = self._resolve_scalar_input(
                            inputs, "mode", "full", label="continuity protection"
                        )
                        attn_bal = self._resolve_scalar_input(
                            inputs, "attention_balance", 1.0, label="continuity protection"
                        )
                        attn_blk = self._resolve_scalar_input(
                            inputs, "attention_blocks", protection.LIGHTING_BLOCKS, label="continuity protection"
                        )
                        feat_grd = self._resolve_scalar_input(
                            inputs, "feature_guard", protection.DEFAULT_FEATURE_GUARD, label="continuity protection"
                        )
                        tail_aug = self._resolve_scalar_input(
                            inputs, "tail_noise_aug", protection.DEFAULT_TAIL_NOISE_AUG, label="continuity protection"
                        )
                        seam_str = self._resolve_scalar_input(
                            inputs, "seam_adapter_strength", 0.0, label="continuity protection"
                        )
                        try:
                            extra_desc = protection.cache_descriptor(
                                segment,
                                strength=strength,
                                mode=str(prot_mode),
                                attention_balance=attn_bal,
                                attention_blocks=str(attn_blk),
                                feature_guard=feat_grd,
                                tail_noise_aug=tail_aug,
                                seam_adapter_strength=seam_str,
                                on_context_windows=policy,
                                context_windows_state=cw_state,
                            )
                        except (TypeError, ValueError, OSError) as err:
                            raise Uncacheable(f"continuity protection uncacheable: {err}") from None
                        inputs = continuity_resolution.filter_protection_active_inputs(inputs)
        elif class_type == 'H3C_SceneMemoryLoRA':
            from . import scene_lora
            for dyn_k in ('enabled', 'strength', 'rank', 'steps', 'lr', 'blocks', 'targets', 'spatial_crop', 'lora_path'):
                if is_link(inputs.get(dyn_k)):
                    raise Uncacheable('scene memory LoRA dynamic link inputs cannot be pre-hashed')
            enabled_raw = inputs.get('enabled', True)
            if not isinstance(enabled_raw, bool):
                raise Uncacheable(f'scene memory LoRA enabled is invalid: {enabled_raw!r}')
            enabled_flag = enabled_raw is not False
            if enabled_flag:
                strength_raw = inputs.get('strength', scene_lora.DEFAULT_STRENGTH)
                try:
                    if isinstance(strength_raw, bool):
                        raise TypeError('boolean strength is invalid')
                    strength_val = float(strength_raw)
                    if not math.isfinite(strength_val):
                        raise ValueError('non-finite strength is invalid')
                except (TypeError, ValueError) as err:
                    raise Uncacheable(f'scene memory LoRA uncacheable: {err}') from None
                lora_path_raw = inputs.get('lora_path', '')
                if lora_path_raw is not None and not isinstance(lora_path_raw, str):
                    raise Uncacheable(f'scene memory LoRA lora_path is invalid: {lora_path_raw!r}')
                lora_path_str = (lora_path_raw or '').strip()
                segment = None
                segment_link = inputs.get('segment')
                if strength_val != 0.0 and not lora_path_str and is_link(segment_link):
                    segment = self._resolve_segment(segment_link)
                    if segment is _SEGMENT_UNAVAILABLE or segment is None:
                        raise Uncacheable('scene memory LoRA requires evaluated Timeline segment')
                try:
                    scene_lora_desc = scene_lora.cache_descriptor(
                        segment,
                        strength=strength_val,
                        rank=int(inputs.get('rank', scene_lora.DEFAULT_RANK)),
                        steps=int(inputs.get('steps', scene_lora.DEFAULT_STEPS)),
                        lr=float(inputs.get('lr', scene_lora.DEFAULT_LR)),
                        blocks=str(inputs.get('blocks', scene_lora.DEFAULT_BLOCKS)),
                        targets=str(inputs.get('targets', 'attn')),
                        spatial_crop=int(inputs.get('spatial_crop', scene_lora.DEFAULT_SPATIAL_CROP)),
                        lora_path=lora_path_str,
                    )
                except (TypeError, ValueError, OSError) as err:
                    raise Uncacheable(f'scene memory LoRA uncacheable: {err}') from None
            inputs = {key: value for key, value in inputs.items()
                      if key not in ('segment', 'enabled', 'strength', 'rank', 'steps', 'lr',
                                     'blocks', 'targets', 'spatial_crop', 'lora_path')}
            skip_is_changed = True
        elif class_type == "H3C_ContinuationModel":
            segment = self._resolve_segment_input(node_id, inputs)
            continues = segment.carried_video is not None
            fn_win = int(getattr(segment, 'freenoise_window', 0) or 0)
            stg_raw = inputs.get('stg_scale', 0.0)
            stg_active = is_link(stg_raw) or (isinstance(stg_raw, (int, float)) and float(stg_raw) > 0.0)
            if fn_win > 0 or stg_active:
                extra_desc = {'continues': continues, 'freenoise_window': fn_win}
            resolved = continuity_resolution.resolve_continuation_model(inputs, continues)
            if resolved is None:
                raise Uncacheable(f"{self.label(node_id)} seam_lora_strength is invalid")
            inputs = resolved.inputs
            skip_is_changed = True
        elif class_type == "H3C_ClipLoraRouter":
            segment = self._resolve_segment_input(node_id, inputs)
            continues = segment.carried_video is not None
            fn_win = int(getattr(segment, 'freenoise_window', 0) or 0)
            stg_raw = inputs.get('stg_scale', 0.0)
            stg_active = is_link(stg_raw) or (
                isinstance(stg_raw, (int, float)) and not isinstance(stg_raw, bool) and float(stg_raw) > 0.0
            )
            if fn_win > 0 or stg_active:
                extra_desc = {'continues': continues, 'freenoise_window': fn_win}
            resolved = continuity_resolution.resolve_clip_lora_router(
                inputs, continues, getattr(segment, "lora_overrides", None)
            )
            if resolved is None:
                raise Uncacheable(f"{self.label(node_id)} seam_lora_strength is invalid")
            inputs = resolved.inputs
            skip_is_changed = True
            stack_input = inputs.get("lora_stack")
            if is_link(stack_input):
                src_id, src_slot = str(stack_input[0]), int(stack_input[1])
                src_label = self.label(src_id) if self.dynprompt.has_node(src_id) else f"node {src_id}"
                if src_id in self.ran:
                    stack_val = _STACK_UNAVAILABLE
                    src_outputs = self.outputs(src_id)
                    if src_outputs is not None and 0 <= src_slot < len(src_outputs):
                        stack_val = src_outputs[src_slot]
                    elif (src_id, src_slot) in self.keys:
                        key_name = self.keys[(src_id, src_slot)]
                        if key_name in self.key_values:
                            stack_val = self.key_values[key_name]
                    if stack_val is not _STACK_UNAVAILABLE:
                        lora_stack_names = _extract_lora_stack_names(
                            stack_val, clip_linked=resolved.clip_linked
                        )
                    else:
                        static_names = continuity_resolution.resolve_static_lora_stack_names(
                            self.dynprompt, src_id
                        )
                        if static_names is None:
                            raise Uncacheable(
                                f"{self.label(node_id)} lora_stack output from {src_label} is not available; "
                                "connect the lora_stack output to a cache key instead"
                            )
                        lora_stack_names = tuple(static_names)
                else:
                    static_names = continuity_resolution.resolve_static_lora_stack_names(
                        self.dynprompt, src_id
                    )
                    if static_names is None:
                        raise Uncacheable(
                            f"{self.label(node_id)} dynamic lora_stack from {src_label} cannot be statically "
                            "fingerprinted; connect the lora_stack output to a cache key instead"
                        )
                    lora_stack_names = tuple(static_names)
            elif stack_input is not None:
                lora_stack_names = _extract_lora_stack_names(
                    stack_input, clip_linked=resolved.clip_linked
                )
        elif class_type == "H3C_Timeline":
            segment_overrides = None
            values = self.outputs(node_id)
            if values is not None and len(values) > 3:
                segment = values[3]
                if isinstance(segment, (tuple, list)) and len(segment) == 1:
                    segment = segment[0]
                if segment is not None and hasattr(segment, "lora_overrides"):
                    segment_overrides = getattr(segment, "lora_overrides", None)
            resolved = continuity_resolution.resolve_timeline_clip_loras(inputs, segment_overrides)
        elif class_type == 'H3C_LearnedContinuity':
            from . import learned_continuity
            for dyn_k in ('enable_vae_calibrator', 'calibrator_weights', 'calibrator_blend',
                          'enable_seam_lora', 'lora_weights', 'seam_lora_strength', 'seam_scoped'):
                if is_link(inputs.get(dyn_k)):
                    raise Uncacheable('learned continuity dynamic link inputs cannot be pre-hashed')
            enable_seam_lora = inputs.get('enable_seam_lora', True) is not False
            continues = None
            segment_link = inputs.get('segment')
            if enable_seam_lora and is_link(segment_link):
                segment = self._resolve_segment(segment_link)
                if segment is _SEGMENT_UNAVAILABLE or segment is None:
                    raise Uncacheable('learned continuity requires evaluated Timeline segment')
                continues = getattr(segment, 'carried_video', None) is not None
            try:
                extra_desc = learned_continuity.learned_continuity_cache_descriptor(
                    enable_vae_calibrator=inputs.get('enable_vae_calibrator', True) is not False,
                    calibrator_weights=str(inputs.get('calibrator_weights', learned_continuity.VAE_CALIBRATOR_FILENAME)),
                    calibrator_blend=float(inputs.get('calibrator_blend', 1.0)),
                    enable_seam_lora=enable_seam_lora,
                    lora_weights=str(inputs.get('lora_weights', learned_continuity.SEAM_LORA_FILENAME)),
                    seam_lora_strength=float(inputs.get('seam_lora_strength', 0.65)),
                    seam_scoped=inputs.get('seam_scoped', True) is not False,
                    continues=continues,
                )
            except (TypeError, ValueError, OSError) as err:
                raise Uncacheable(f'learned continuity uncacheable: {err}') from None
            inputs = {key: value for key, value in inputs.items()
                      if key not in ('segment', 'enable_vae_calibrator', 'calibrator_weights',
                                     'calibrator_blend', 'enable_seam_lora', 'lora_weights',
                                     'seam_lora_strength', 'seam_scoped')}
            skip_is_changed = True
        elif class_type == 'H3C_SeamLatentPolish':
            from . import learned_continuity
            for dyn_k in ('enable_seam_adapter', 'adapter_weights', 'seam_adapter_strength',
                          'enable_phase_deflicker', 'deflicker_strength',
                          'enable_audio_stabilizer', 'audio_stabilizer_strength'):
                if is_link(inputs.get(dyn_k)):
                    raise Uncacheable('seam latent polish dynamic link inputs cannot be pre-hashed')
            segment = None
            segment_link = inputs.get('segment')
            if is_link(segment_link):
                segment = self._resolve_segment(segment_link)
                if segment is _SEGMENT_UNAVAILABLE or segment is None:
                    raise Uncacheable('seam latent polish requires evaluated Timeline segment')
            try:
                extra_desc = learned_continuity.seam_polish_cache_descriptor(
                    segment,
                    enable_seam_adapter=inputs.get('enable_seam_adapter', True) is not False,
                    adapter_weights=str(inputs.get('adapter_weights', learned_continuity.SEAM_ADAPTER_FILENAME)),
                    seam_adapter_strength=float(inputs.get('seam_adapter_strength', 0.60)),
                    enable_phase_deflicker=inputs.get('enable_phase_deflicker', True) is not False,
                    deflicker_strength=float(inputs.get('deflicker_strength', 0.35)),
                    enable_audio_stabilizer=inputs.get('enable_audio_stabilizer', True) is not False,
                    audio_stabilizer_strength=float(inputs.get('audio_stabilizer_strength', 0.50)),
                )
            except (TypeError, ValueError, OSError) as err:
                raise Uncacheable(f'seam latent polish uncacheable: {err}') from None
            inputs = {key: value for key, value in inputs.items()
                      if key not in ('segment', 'enable_seam_adapter', 'adapter_weights', 'seam_adapter_strength',
                                     'enable_phase_deflicker', 'deflicker_strength',
                                     'enable_audio_stabilizer', 'audio_stabilizer_strength')}
            skip_is_changed = True
        elif class_type == "H3C_ContextWindows":
            orig_inputs = inputs
            segment_link = inputs.get("segment")
            resolved_values = self._resolve_ran_inputs(
                inputs, ("context_length", "context_overlap", "min_frames", "riflex_extrapolation")
            )
            if is_link(segment_link):
                segment = self._resolve_segment(segment_link)
                if segment is _SEGMENT_UNAVAILABLE:
                    raise Uncacheable(f"{self.label(node_id)} segment output is not available")
                segment_frames = getattr(segment, "frames", None)
            else:
                segment_frames = None
            inputs = continuity_resolution.resolve_context_windows(
                inputs,
                segment_frames,
                resolved_values=resolved_values,
            )
            if not inputs.get("__context_windows_skipped__"):
                win_stab = self._upstream_active_protection_windowed_stabilization(node_id, orig_inputs)
                if win_stab is not None:
                    extra_desc = {"windowed_x0_stabilization": win_stab}
        elif class_type in ("MiniMaxH3ContextWindows", "MiniMaxH3ContextWindowsNode") or "ContextWindows" in class_type:
            win_stab = self._upstream_active_protection_windowed_stabilization(node_id, inputs)
            if win_stab is not None:
                extra_desc = {"windowed_x0_stabilization": win_stab}
        elif class_type == "H3C_SigmasTail":
            segment_link = inputs.get("segment")
            if is_link(segment_link):
                segment = self._resolve_segment_input(node_id, inputs)
                continues = segment.carried_video is not None
            else:
                continues = True
            sigmas_resolved = self._resolve_ran_inputs(inputs, ("strength", "tail_steps"))
            resolved_inputs = continuity_resolution.resolve_sigmas_tail(
                inputs,
                continues,
                resolved_values=sigmas_resolved,
            )
            if resolved_inputs is None:
                raise Uncacheable(f"{self.label(node_id)} strength or tail_steps is not available")
            inputs = resolved_inputs
        elif class_type in continuity_resolution.BUNDLED_WEIGHT_NODES:
            kinds = continuity_resolution.BUNDLED_WEIGHT_NODES[class_type]
            needs_continues = any(
                continuity_resolution.BUNDLED_WEIGHT_SPECS[k].requires_continues for k in kinds
            )
            continues = (
                self._resolve_segment_input(node_id, inputs).carried_video is not None
                if needs_continues
                else False
            )
            bundled_weights = continuity_resolution.resolve_node_bundled_weights(
                class_type, inputs, continues=continues, include_invalid=True
            )
            for bw in bundled_weights:
                if bw.invalid_input is not None or getattr(bw, "path_is_link", False):
                    raise Uncacheable(
                        f"{self.label(node_id)} has invalid or linked weight input {bw.invalid_input or bw.name!r}"
                    )
            resolved = continuity_resolution.ResolvedContinuityNode(
                inputs=inputs,
                bundled_weights=bundled_weights,
            )
        elif class_type in ("H3C_ContextAVDecode", "H3C_ExportContinuousLatent"):
            inputs = {k: v for k, v in inputs.items() if k != "vae_calibrator_strength"}
        h = hashlib.sha256(b"class" + class_type.encode())
        if scene_lora_desc is not None:
            h.update(b"scene_lora" + _literal(scene_lora_desc).encode())
        if not skip_is_changed and _has_fingerprint(node_class(class_type)):
            changed = node.get("is_changed")
            if changed is None or _is_nan(changed):
                raise Uncacheable(f"{self.label(node_id)} can change from run to run, so its result can't be "
                                  "identified; connect its output to a cache key instead")
            h.update(b"is_changed" + _literal(changed).encode())
        from . import run_record
        has_lora_list = any(
            run_record._is_lora_input(key) and run_record._unwrap_list(val) is not None
            for key, val in inputs.items()
        )
        for name in sorted(inputs):
            value = inputs[name]
            if is_link(value):
                part = self.link(node_id, name, str(value[0]), int(value[1]))
            else:
                part = "literal:" + _literal(value)
                fp = _input_weight_fingerprint(name, value, class_type=class_type, has_lora_list=has_lora_list)
                if fp is not None:
                    part += f":weight={fp}"
            h.update(f"\0{name}={part}".encode())
        if resolved is not None:
            bundled = resolved.bundled_weights
            if not bundled and resolved.seam_lora is not None:
                bundled = (resolved.seam_lora,)
            for bw in bundled:
                if getattr(bw, "invalid_input", None) is not None or getattr(bw, "path_is_link", False):
                    raise Uncacheable(
                        f"{self.label(node_id)} has invalid or linked weight input {getattr(bw, 'invalid_input', None) or bw.name!r}"
                    )
                fp = weight_fingerprint_for_path(bw.path)
                kind = getattr(bw, "kind", "seam_lora")
                if kind == "seam_lora":
                    h.update(f"\0__seam_lora_weight__:{bw.name}={fp or 'missing'}".encode())
                else:
                    h.update(f"\0__bundled_weight__:{kind}:{bw.name}={fp or 'missing'}".encode())
            if resolved.lora_overrides:
                overrides_payload = [
                    (
                        {
                            "name": item.name,
                            "strength_model": item.strength_model,
                            "strength_clip": item.strength_clip,
                            "weight": weight_fingerprint(item.name, ("loras",)),
                        }
                        if resolved.clip_linked
                        else {
                            "name": item.name,
                            "strength_model": item.strength_model,
                            "weight": weight_fingerprint(item.name, ("loras",)),
                        }
                    )
                    for item in resolved.lora_overrides
                ]
                h.update(f"\0__lora_overrides__={_literal(overrides_payload)}".encode())
            if resolved.clip_lora_overrides:
                clip_overrides_payload = [
                    {
                        "name": item.name,
                        "strength_clip": item.strength_clip,
                        "weight": weight_fingerprint(item.name, ("loras",)),
                    }
                    for item in resolved.clip_lora_overrides
                ]
                h.update(f"\0__clip_lora_overrides__={_literal(clip_overrides_payload)}".encode())
        if lora_stack_names:
            stack_weights_payload = [
                {
                    "name": lora_name,
                    "weight": weight_fingerprint(lora_name, ("loras",)),
                }
                for lora_name in lora_stack_names
            ]
            h.update(f"\0__lora_stack_weights__={_literal(stack_weights_payload)}".encode())
        if extra_desc is not None:
            h.update(b"extra_desc" + _literal(extra_desc).encode())
        self.memo[node_id] = h.hexdigest()
        return self.memo[node_id]


def _run_outputs(execution_list):
    def outputs(node_id):
        if execution_list is None:
            return None
        entry = None
        try:
            entry = execution_list.output_cache.get_local(node_id)
        except Exception:
            entry = None
        if entry is None:
            for sources in getattr(execution_list, "execution_cache", {}).values():
                entry = sources.get(node_id)
                if entry is not None:
                    break
        return getattr(entry, "outputs", None)
    return outputs


# --- storage ---------------------------------------------------------------------------------------------------------

def cache_root():
    return os.path.join(folder_paths.get_output_directory(), FOLDER)


def entry_paths(namespace, key):
    folder = os.path.join(cache_root(), namespace, key[:2])
    return os.path.join(folder, key + ".safetensors"), os.path.join(folder, key + ".json")


def _pack(value, tensors):
    if isinstance(value, torch.Tensor):
        name = f"t{len(tensors)}"
        tensors[name] = value.detach().cpu().contiguous().clone()
        return {"tensor": name}
    if getattr(value, "is_nested", False) and isinstance(getattr(value, "tensors", None), (list, tuple)):
        return {"nested": [_pack(item, tensors) for item in value.tensors]}
    if isinstance(value, dict):
        if not all(isinstance(key, str) for key in value):
            raise Uncacheable("the result has a dictionary with non-text keys")
        from . import protection
        has_receipt = protection.RECEIPT_KEY in value
        if has_receipt and "samples" not in value:
            raise Uncacheable("continuity protection receipt has no latent samples")
        packed_dict = {}
        for key, item in value.items():
            if key == protection.RECEIPT_KEY:
                packed_dict[key] = {
                    "protection_receipt": protection.serialize_receipt(item, value["samples"]),
                }
            else:
                packed_dict[key] = _pack(item, tensors)
        return {"dict": packed_dict}
    if isinstance(value, (list, tuple)):
        return {"list" if isinstance(value, list) else "tuple": [_pack(item, tensors) for item in value]}
    if value is None or isinstance(value, (bool, int, float, str)):
        return {"value": value}
    raise Uncacheable(f"the result holds a {type(value).__qualname__}, which the cache can't save")


def _unpack(spec, reader):
    if "tensor" in spec:
        return reader.get_tensor(spec["tensor"])
    if "nested" in spec:
        from comfy.nested_tensor import NestedTensor
        return NestedTensor([_unpack(item, reader) for item in spec["nested"]])
    if "protection_receipt" in spec:
        from . import protection
        return protection.deserialize_receipt(spec["protection_receipt"])
    if "dict" in spec:
        out = {key: _unpack(item, reader) for key, item in spec["dict"].items()}
        from . import protection
        if protection.RECEIPT_KEY in out:
            rec = out[protection.RECEIPT_KEY]
            if (
                "samples" not in out
                or not isinstance(rec, protection.ProtectionReceipt)
                or not rec.complete
                or content_digest(out["samples"]) not in rec.accepted
            ):
                raise ValueError("cached protection receipt does not match cached latent samples")
        return out
    if "list" in spec:
        return [_unpack(item, reader) for item in spec["list"]]
    if "tuple" in spec:
        return tuple(_unpack(item, reader) for item in spec["tuple"])
    return spec["value"]


def _env_int(name, default):
    raw = os.environ.get(name)
    if raw is None or raw == "":
        return default
    try:
        return int(raw)
    except ValueError:
        return default


def _env_float(name, default):
    raw = os.environ.get(name)
    if raw is None or raw == "":
        return default
    try:
        return float(raw)
    except ValueError:
        return default


def max_cache_bytes():
    return _env_int(ENV_MAX_BYTES, DEFAULT_MAX_BYTES)


def max_cache_entries():
    return _env_int(ENV_MAX_ENTRIES, DEFAULT_MAX_ENTRIES)


def miss_scan_limit():
    return _env_int(ENV_MISS_SCAN_LIMIT, DEFAULT_MISS_SCAN_LIMIT)


def stale_tmp_age_seconds():
    return _env_float(ENV_STALE_TMP_SECONDS, DEFAULT_STALE_TMP_SECONDS)


class _NamespaceState:
    __slots__ = ("entries", "total_bytes", "initialized", "last_tmp_sweep")

    def __init__(self):
        self.entries = {}
        self.total_bytes = 0
        self.initialized = False
        self.last_tmp_sweep = 0.0


_ACTIVE_TMP_PATHS = set()
_ACTIVE_TMP_LOCK = threading.Lock()
_NAMESPACE_REGISTRY_LOCK = threading.Lock()
_NAMESPACE_LOCKS = {}
_NAMESPACE_STATES = {}
_TOUCH_LOCK = threading.Lock()
_LAST_TOUCH_NS = 0
_RECENT_KEYS = {}
_RECENT_KEYS_LOCK = threading.Lock()
_RECENT_KEYS_MAX = 512


def _norm_path(path):
    return os.path.normcase(os.path.abspath(path))


def _namespace_scope(namespace, base_root=None):
    root = cache_root() if base_root is None else base_root
    return (_norm_path(root), os.path.normcase(namespace))


def _namespace_lock_for_scope(scope):
    with _NAMESPACE_REGISTRY_LOCK:
        lock = _NAMESPACE_LOCKS.get(scope)
        if lock is None:
            lock = threading.Lock()
            _NAMESPACE_LOCKS[scope] = lock
        return lock


def _namespace_state(scope):
    with _NAMESPACE_REGISTRY_LOCK:
        state = _NAMESPACE_STATES.get(scope)
        if state is None:
            state = _NamespaceState()
            _NAMESPACE_STATES[scope] = state
        return state


def _entry_disk_size(path, sidecar):
    size = 0
    exists = False
    for target in (path, sidecar):
        try:
            size += os.path.getsize(target)
            exists = True
        except OSError:
            pass
    return size, exists


def _reconcile_namespace_entry_locked(state, key, path, sidecar):
    size, exists = _entry_disk_size(path, sidecar)
    prev = state.entries.get(key)
    if not exists:
        if prev is not None:
            state.entries.pop(key, None)
            state.total_bytes = max(0, state.total_bytes - prev)
    else:
        if prev is not None:
            state.total_bytes = max(0, state.total_bytes - prev)
        state.entries[key] = size
        state.total_bytes += size


def _record_namespace_entry(namespace, key, path, sidecar, *, only_if_missing=False):
    scope = _namespace_scope(namespace)
    if only_if_missing:
        state = _NAMESPACE_STATES.get(scope)
        if state is not None and key in state.entries:
            return len(state.entries), state.total_bytes, state.initialized, state.last_tmp_sweep
    with _namespace_lock_for_scope(scope):
        state = _namespace_state(scope)
        if only_if_missing and key in state.entries:
            return len(state.entries), state.total_bytes, state.initialized, state.last_tmp_sweep
        _reconcile_namespace_entry_locked(state, key, path, sidecar)
        return len(state.entries), state.total_bytes, state.initialized, state.last_tmp_sweep


def _forget_namespace_entry(namespace, key, path=None, sidecar=None):
    scope = _namespace_scope(namespace)
    if path is None or sidecar is None:
        path, sidecar = entry_paths(namespace, key)
    with _namespace_lock_for_scope(scope):
        with _NAMESPACE_REGISTRY_LOCK:
            state = _NAMESPACE_STATES.get(scope)
        if state is not None:
            _reconcile_namespace_entry_locked(state, key, path, sidecar)


def _record_recent(namespace, key):
    scope = _namespace_scope(namespace)
    with _RECENT_KEYS_LOCK:
        recent = _RECENT_KEYS.get(scope)
        if recent is None:
            recent = OrderedDict()
            _RECENT_KEYS[scope] = recent
        recent[key] = None
        recent.move_to_end(key)
        cap = max(_RECENT_KEYS_MAX, miss_scan_limit())
        while len(recent) > cap:
            recent.popitem(last=False)


def _forget_recent(namespace, key):
    scope = _namespace_scope(namespace)
    with _RECENT_KEYS_LOCK:
        recent = _RECENT_KEYS.get(scope)
        if recent is not None:
            recent.pop(key, None)


def _touch_path(path):
    global _LAST_TOUCH_NS
    now_ns = time.time_ns()
    with _TOUCH_LOCK:
        if now_ns <= _LAST_TOUCH_NS:
            now_ns = _LAST_TOUCH_NS + 1_000
        _LAST_TOUCH_NS = now_ns
    try:
        os.utime(path, ns=(now_ns, now_ns))
    except OSError:
        pass


@contextlib.contextmanager
def _active_tmp_guard(tmp_path):
    norm_tmp = _norm_path(tmp_path)
    with _ACTIVE_TMP_LOCK:
        _ACTIVE_TMP_PATHS.add(norm_tmp)
    try:
        yield
    finally:
        with _ACTIVE_TMP_LOCK:
            _ACTIVE_TMP_PATHS.discard(norm_tmp)


def _write_safetensors_atomic(path, tensors, metadata, prefix):
    with atomic_io.atomic_write_path(
        path,
        prefix=prefix,
        suffix=".tmp",
        track_tmp=_active_tmp_guard,
    ) as tmp_path:
        save_file(tensors, tmp_path, metadata=metadata)


def _write_json_atomic(path, payload, prefix):
    atomic_io.atomic_write_json(
        path,
        payload,
        indent=1,
        prefix=prefix,
        suffix=".tmp",
        track_tmp=_active_tmp_guard,
    )


def _validate_spec(spec, available_keys):
    if not isinstance(spec, dict):
        raise ValueError("disk cache spec must be a JSON object")
    if "tensor" in spec:
        name = spec["tensor"]
        if not isinstance(name, str) or name not in available_keys:
            raise ValueError(f"missing cached tensor {name!r}")
        return
    if "nested" in spec:
        items = spec["nested"]
        if not isinstance(items, list):
            raise ValueError("invalid nested tensor spec")
        for item in items:
            _validate_spec(item, available_keys)
        return
    if "dict" in spec:
        items = spec["dict"]
        if not isinstance(items, dict) or not all(isinstance(k, str) for k in items):
            raise ValueError("invalid dict spec")
        protection = _protection_module()
        if protection.RECEIPT_KEY in items:
            receipt_item = items[protection.RECEIPT_KEY]
            if (
                "samples" not in items
                or not isinstance(receipt_item, dict)
                or "protection_receipt" not in receipt_item
            ):
                raise ValueError("invalid protection receipt dict spec")
        for item in items.values():
            _validate_spec(item, available_keys)
        return
    if "list" in spec:
        items = spec["list"]
        if not isinstance(items, list):
            raise ValueError("invalid list spec")
        for item in items:
            _validate_spec(item, available_keys)
        return
    if "tuple" in spec:
        items = spec["tuple"]
        if not isinstance(items, list):
            raise ValueError("invalid tuple spec")
        for item in items:
            _validate_spec(item, available_keys)
        return
    if "value" in spec:
        return
    if "protection_receipt" in spec:
        from . import protection
        rec = protection.deserialize_receipt(spec["protection_receipt"])
        if bool(rec.descriptor.get("windowed_protection", False)):
            desc_strength = rec.descriptor.get("strength")
            prep_strength = rec.prepared.get("strength")
            if (
                desc_strength is None
                or prep_strength is None
                or isinstance(desc_strength, bool)
                or isinstance(prep_strength, bool)
            ):
                raise ValueError("legacy or invalid windowed protection receipt strength")
            try:
                desc_val = float(desc_strength)
                prep_val = float(prep_strength)
            except (TypeError, ValueError) as err:
                raise ValueError(f"invalid windowed protection receipt strength: {err}") from None
            if not math.isfinite(desc_val) or not math.isfinite(prep_val) or round(desc_val, 6) != round(prep_val, 6):
                raise ValueError("legacy windowed protection receipt strength mismatch")
        return
    raise ValueError("unknown disk cache spec entry")


def _read_spec(reader):
    meta = reader.metadata()
    if not isinstance(meta, dict) or "h3c_disk_cache" not in meta:
        raise ValueError("missing h3c_disk_cache metadata")
    spec = json.loads(meta["h3c_disk_cache"])
    _validate_spec(spec, set(reader.keys()))
    return spec


def remove(namespace, key):
    """Best-effort removal of a cached entry's `.safetensors` and `.json` files."""
    path, sidecar = entry_paths(namespace, key)
    _forget_recent(namespace, key)
    for target in (path, sidecar):
        try:
            os.remove(target)
        except OSError:
            pass
    _forget_namespace_entry(namespace, key, path, sidecar)
    folder = os.path.dirname(path)
    try:
        os.rmdir(folder)
    except OSError:
        pass


def validate_entry(namespace, key):
    """Header-only integrity check for a cached `.safetensors` entry (does not load tensor payloads)."""
    path, _ = entry_paths(namespace, key)
    with safe_open(path, framework="pt") as reader:
        _read_spec(reader)


def evict_namespace(namespace, *, keep_key=None, max_bytes=None, max_entries=None, stale_tmp_seconds=None):
    """Enforce per-namespace byte and entry caps by evicting the least recently used entries and stale `.tmp` files."""
    byte_cap = max_cache_bytes() if max_bytes is None else max_bytes
    entry_cap = max_cache_entries() if max_entries is None else max_entries
    tmp_age = stale_tmp_age_seconds() if stale_tmp_seconds is None else stale_tmp_seconds
    base_root = cache_root()
    scope = _namespace_scope(namespace, base_root=base_root)
    root = os.path.join(base_root, namespace)
    norm_root = _norm_path(root)
    evicted = 0
    with _namespace_lock_for_scope(scope):
        now = time.time()
        now_mono = time.monotonic()
        if not os.path.isdir(root):
            state = _namespace_state(scope)
            state.entries = {}
            state.total_bytes = 0
            state.initialized = True
            state.last_tmp_sweep = now_mono
            return 0
        entries = {}
        dirty_dirs = set()
        stack = [root]
        while stack:
            folder = stack.pop()
            try:
                it = os.scandir(folder)
            except OSError:
                continue
            with it:
                for item in it:
                    try:
                        if item.is_dir(follow_symlinks=False):
                            stack.append(item.path)
                            continue
                        if not item.is_file(follow_symlinks=False):
                            continue
                        name = item.name
                        st = item.stat(follow_symlinks=False)
                        if name.endswith(".tmp"):
                            with _ACTIVE_TMP_LOCK:
                                active = _norm_path(item.path) in _ACTIVE_TMP_PATHS
                            if not active and (tmp_age <= 0 or (now - st.st_mtime) >= tmp_age):
                                try:
                                    os.remove(item.path)
                                except OSError:
                                    pass
                                else:
                                    parent = os.path.dirname(item.path)
                                    if _norm_path(parent) != norm_root:
                                        dirty_dirs.add(parent)
                            continue
                        if name.endswith(".safetensors"):
                            stem = name[:-len(".safetensors")]
                            rec = entries.setdefault(stem, {"size": 0, "mtime_ns": None, "sidecar_mtime_ns": None, "paths": []})
                            rec["size"] += st.st_size
                            rec["mtime_ns"] = st.st_mtime_ns
                            rec["paths"].append((item.path, st.st_size))
                        elif name.endswith(".json"):
                            stem = name[:-len(".json")]
                            rec = entries.setdefault(stem, {"size": 0, "mtime_ns": None, "sidecar_mtime_ns": None, "paths": []})
                            rec["size"] += st.st_size
                            rec["sidecar_mtime_ns"] = st.st_mtime_ns
                            rec["paths"].append((item.path, st.st_size))
                    except OSError:
                        continue

        total_bytes = sum(rec["size"] for rec in entries.values())
        total_count = len(entries)
        over_entries = entry_cap > 0 and total_count > entry_cap
        over_bytes = byte_cap > 0 and total_bytes > byte_cap
        if over_entries or over_bytes:
            candidates = sorted(
                (
                    (rec["mtime_ns"] if rec["mtime_ns"] is not None else (rec["sidecar_mtime_ns"] or 0), stem, rec)
                    for stem, rec in entries.items()
                    if stem != keep_key
                ),
                key=lambda item: (item[0], item[1]),
            )
            for _, stem, rec in candidates:
                if not ((entry_cap > 0 and total_count > entry_cap) or (byte_cap > 0 and total_bytes > byte_cap)):
                    break
                remaining_paths = []
                removed_bytes = 0
                for p, p_size in rec["paths"]:
                    try:
                        os.remove(p)
                    except FileNotFoundError:
                        removed_bytes += p_size
                    except OSError:
                        remaining_paths.append((p, p_size))
                    else:
                        removed_bytes += p_size
                        parent = os.path.dirname(p)
                        if _norm_path(parent) != norm_root:
                            dirty_dirs.add(parent)
                if removed_bytes:
                    rec["size"] = max(0, rec["size"] - removed_bytes)
                    total_bytes = max(0, total_bytes - removed_bytes)
                if not remaining_paths:
                    _forget_recent(namespace, stem)
                    entries.pop(stem, None)
                    total_count -= 1
                    evicted += 1
                else:
                    rec["paths"] = remaining_paths

        for folder in dirty_dirs:
            try:
                os.rmdir(folder)
            except OSError:
                pass

        state = _namespace_state(scope)
        state.entries = {stem: rec["size"] for stem, rec in entries.items()}
        state.total_bytes = max(0, total_bytes)
        state.initialized = True
        state.last_tmp_sweep = now_mono
    return evicted


def save(namespace, key, value, record):
    path, sidecar = entry_paths(namespace, key)
    tensors = {}
    spec = _pack(value, tensors)
    prefix = f".{key[:12]}."
    _write_safetensors_atomic(path, tensors, {"h3c_disk_cache": json.dumps(spec)}, prefix=prefix)
    _write_json_atomic(sidecar, record, prefix=prefix)
    _touch_path(path)
    _record_recent(namespace, key)
    entry_count, total_bytes, initialized, last_tmp_sweep = _record_namespace_entry(namespace, key, path, sidecar)
    byte_cap = max_cache_bytes()
    entry_cap = max_cache_entries()
    tmp_age = stale_tmp_age_seconds()
    over_entries = entry_cap > 0 and entry_count > entry_cap
    over_bytes = byte_cap > 0 and total_bytes > byte_cap
    sweep_due = (not initialized) or (tmp_age <= 0) or ((time.monotonic() - last_tmp_sweep) >= tmp_age)
    if over_entries or over_bytes or sweep_due:
        evict_namespace(namespace, keep_key=key)


def load(namespace, key):
    path, sidecar = entry_paths(namespace, key)
    with safe_open(path, framework="pt") as reader:
        spec = _read_spec(reader)
        result = _unpack(spec, reader)
    _touch_path(path)
    _record_recent(namespace, key)
    _record_namespace_entry(namespace, key, path, sidecar, only_if_missing=True)
    return result


def has(namespace, key):
    path, _ = entry_paths(namespace, key)
    if not os.path.isfile(path):
        return False
    try:
        validate_entry(namespace, key)
    except (OSError, ValueError, KeyError, TypeError, SafetensorError):
        remove(namespace, key)
        return False
    return True


_SIDECAR_CACHE = OrderedDict()
_SIDECAR_CACHE_LOCK = threading.Lock()
_SIDECAR_CACHE_MAX = 4096


def _read_sidecar(path, st):
    key = (os.path.normcase(os.path.abspath(path)), st.st_mtime_ns, st.st_size, st.st_ctime_ns, st.st_ino)
    with _SIDECAR_CACHE_LOCK:
        cached = _SIDECAR_CACHE.get(key)
        if cached is not None:
            _SIDECAR_CACHE.move_to_end(key)
            return cached
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    with _SIDECAR_CACHE_LOCK:
        _SIDECAR_CACHE[key] = data
        _SIDECAR_CACHE.move_to_end(key)
        if len(_SIDECAR_CACHE) > _SIDECAR_CACHE_MAX:
            _SIDECAR_CACHE.popitem(last=False)
    return data


def records(namespace, limit=None):
    root = os.path.join(cache_root(), namespace)
    if limit is not None:
        if limit <= 0:
            return
        yielded = 0
        seen = set()
        scope = _namespace_scope(namespace)
        with _RECENT_KEYS_LOCK:
            recent_keys = list(reversed(_RECENT_KEYS.get(scope, ())))
        for key in recent_keys:
            _, sidecar = entry_paths(namespace, key)
            norm = _norm_path(sidecar)
            if norm in seen:
                continue
            try:
                st = os.stat(sidecar)
                data = _read_sidecar(sidecar, st)
            except (OSError, ValueError):
                _forget_recent(namespace, key)
                continue
            seen.add(norm)
            yield data
            yielded += 1
            if yielded >= limit:
                return

        try:
            top_entries = list(os.scandir(root))
        except OSError:
            return
        subdirs = []
        direct_files = []
        for entry in top_entries:
            try:
                if entry.is_dir(follow_symlinks=False):
                    subdirs.append((entry.stat(follow_symlinks=False).st_mtime_ns, entry.path))
                elif entry.name.endswith(".json") and entry.is_file(follow_symlinks=True):
                    st = entry.stat(follow_symlinks=True)
                    direct_files.append((st.st_mtime_ns, entry.path, st))
            except OSError:
                continue
        direct_files.sort(key=lambda item: item[0], reverse=True)
        for _, path, st in direct_files:
            norm = _norm_path(path)
            if norm in seen:
                continue
            try:
                data = _read_sidecar(path, st)
            except (OSError, ValueError):
                continue
            seen.add(norm)
            yield data
            yielded += 1
            if yielded >= limit:
                return
        subdirs.sort(key=lambda item: item[0], reverse=True)
        for _, folder in subdirs:
            try:
                it = os.scandir(folder)
            except OSError:
                continue
            with it:
                for entry in it:
                    if not entry.name.endswith(".json"):
                        continue
                    try:
                        if not entry.is_file(follow_symlinks=True):
                            continue
                        norm = _norm_path(entry.path)
                        if norm in seen:
                            continue
                        data = _read_sidecar(entry.path, entry.stat(follow_symlinks=True))
                    except (OSError, ValueError):
                        continue
                    seen.add(norm)
                    yield data
                    yielded += 1
                    if yielded >= limit:
                        return
        return

    stack = [root]
    while stack:
        folder = stack.pop()
        try:
            it = os.scandir(folder)
        except OSError:
            continue
        with it:
            for entry in it:
                try:
                    if entry.is_dir(follow_symlinks=False):
                        stack.append(entry.path)
                    elif entry.name.endswith(".json") and entry.is_file(follow_symlinks=True):
                        yield _read_sidecar(entry.path, entry.stat(follow_symlinks=True))
                except (OSError, ValueError):
                    continue


def closest_difference(namespace, record, limit=None):
    """Why `record` found no saved result: the parts that differ from the saved result closest to it, or ""."""
    scan_limit = miss_scan_limit() if limit is None else limit
    if scan_limit <= 0:
        return ""
    best, best_score = None, -1
    for other in records(namespace, limit=scan_limit):
        if other.get("version") != VERSION:
            continue
        same = sum(other.get("keys", {}).get(name, {}).get("digest") == item["digest"]
                   for name, item in record["keys"].items())
        score = same * 2 + (other.get("graph") == record["graph"])
        if score > best_score:
            best, best_score = other, score
    if best is None or best_score <= 0:
        return ""
    changed = []
    if best.get("graph") != record["graph"]:
        changed.append("the settings above the sampler")
    for name, item in record["keys"].items():
        saved = best.get("keys", {}).get(name, {})
        if saved.get("digest") == item["digest"]:
            continue
        paths = [path for path, digest in item.get("parts", {}).items() if saved.get("parts", {}).get(path) != digest]
        # Report the deepest differing parts only; their containers differ by consequence.
        leaves = [path for path in paths
                  if not any(other.startswith((path + ".", path + "[")) for other in paths)]
        where = f" at {', '.join(leaves[:3])}" + (" and more" if len(leaves) > 3 else "") if leaves else ""
        changed.append(f"{name} ({item.get('source', '?')}){where}")
    return "The closest saved result differs in " + "; ".join(changed) + "." if changed else ""


# --- node ------------------------------------------------------------------------------------------------------------

def _key_links(dynprompt, unique_id):
    node = dynprompt.get_node(unique_id)
    links = {}
    for name, value in node.get("inputs", {}).items():
        if name.startswith(KEY_GROUP + ".") and is_link(value):
            links[(str(value[0]), int(value[1]))] = name.split(".", 1)[1]
    result = node.get("inputs", {}).get("result")
    return links, (str(result[0]), int(result[1])) if is_link(result) else None


def _source_label(dynprompt, source, slot):
    node = dynprompt.get_node(source)
    class_type = node.get("class_type", "?")
    name = None
    cls = node_class(class_type)
    try:
        names = getattr(cls, "RETURN_NAMES", None) or getattr(cls, "RETURN_TYPES", None)
        name = names[slot] if names and slot < len(names) else None
    except Exception:
        name = None
    return f"{class_type} {name}" if name else f"{class_type} output {slot}"


def describe_key(dynprompt, unique_id, namespace, values, execution_list=None):
    """(key, record) of this run. `values` maps key names to their values."""
    links, result = _key_links(dynprompt, unique_id)
    if result is None:
        raise Uncacheable("connect the sampler's output to result")
    if not links:
        raise Uncacheable("connect at least one key")
    hasher = GraphHasher(dynprompt, links, _run_outputs(execution_list), key_values=values)
    graph = hasher.link(unique_id, "result", *result)
    keys = {}
    for (source, slot), name in sorted(links.items(), key=lambda item: item[1]):
        parts = {}
        digest = content_digest(values.get(name), parts)
        keys[name] = {"digest": digest.hex(), "source": _source_label(dynprompt, source, slot), "parts": parts}
    material = {"version": VERSION, "namespace": namespace, "graph": graph,
                "keys": {name: item["digest"] for name, item in keys.items()}}
    key = hashlib.sha256(json.dumps(material, sort_keys=True).encode()).hexdigest()
    return key, {"version": VERSION, "namespace": namespace, "key": key, "graph": graph, "keys": keys}


def _unwrap(group, lazy):
    """Key values by name. check_lazy_status receives each dynamic input as (value, path)."""
    if not isinstance(group, dict):
        return {}
    return {
        name: (
            value[0]
            if (
                lazy
                and isinstance(value, tuple)
                and len(value) == 2
                and isinstance(value[1], str)
                and value[1] == f"{KEY_GROUP}.{name}"
            )
            else value
        )
        for name, value in group.items()
    }


class H3C_DiskCache(io.ComfyNode):
    @classmethod
    def define_schema(cls):
        return io.Schema(
            node_id="H3C_DiskCache",
            display_name="H3 Disk Cache",
            category=CATEGORY,
            description="Keeps the sampler's result on disk. When a result made from the same keys and the same "
                        "settings is saved, loads it and the sampler does not run. Put it after the first-pass "
                        "sampler, connect everything that read the sampler to it, and connect the H3 Timeline's "
                        "positive, latent and seed as keys.",
            inputs=[
                io.Latent.Input("result", lazy=True,
                                tooltip="The sampler's output. Asked for only when no saved result matches."),
                io.Autogrow.Input(KEY_GROUP, template=io.Autogrow.TemplatePrefix(
                    io.AnyType.Input("key", tooltip="A value that changes from run to run, compared by content."),
                    prefix="key", min=1, max=16),
                    tooltip="Every output of a node that changes from run to run (H3 Timeline: positive, latent, "
                            "seed) that the sampler reads. The rest of the graph above the sampler is compared by "
                            "its settings."),
                io.Combo.Input("mode", options=list(MODES), default="use",
                               tooltip="use: load a matching saved result, else sample and save. refresh: sample and "
                                       "replace the saved result. off: sample, never load or save."),
                io.String.Input("namespace", default="first_pass",
                                tooltip=f"Folder under output/{FOLDER}/ for these results: letters, digits, _ and -."),
            ],
            outputs=[io.Latent.Output(display_name="result"), io.String.Output(display_name="info")],
            hidden=[io.Hidden.dynprompt, io.Hidden.unique_id, io.Hidden.execution_list],
        )

    @classmethod
    def fingerprint_inputs(cls, mode="use", **kwargs):
        if mode is None or mode == "refresh":
            return float("nan")
        return mode

    @classmethod
    def _key(cls, namespace, values):
        if not isinstance(namespace, str) or not NAMESPACE.match(namespace):
            raise ValueError("H3 Disk Cache: namespace must be 1-64 letters, digits, _ or -")
        hidden = getattr(cls, "hidden", None)
        if hidden is None or getattr(hidden, "dynprompt", None) is None:
            raise Uncacheable("missing prompt graph context")
        return describe_key(hidden.dynprompt, hidden.unique_id, namespace, values, hidden.execution_list)

    @classmethod
    def validate_inputs(cls, mode=None, namespace=None, **kwargs):
        checks = [
            validation.validate_choice(mode, MODES, label="mode", node="H3 Disk Cache"),
        ]
        if namespace is not None:
            if not isinstance(namespace, str) or not NAMESPACE.match(namespace):
                checks.append("H3 Disk Cache: namespace must be 1-64 letters, digits, _ or -")
        return validation.first_error(*checks)

    @classmethod
    def check_lazy_status(cls, result=None, keys=None, mode="use", namespace="first_pass", **kwargs):
        if result is not None:
            return []
        values = _unwrap(keys, lazy=True)
        if any(isinstance(value, ExecutionBlocker) for value in values.values()):
            return []
        if mode != "use" or not isinstance(namespace, str):
            return ["result"]
        try:
            key, _ = cls._key(namespace, values)
        except Uncacheable:
            return ["result"]
        return [] if has(namespace, key) else ["result"]

    @classmethod
    def execute(cls, result=None, keys=None, mode="use", namespace="first_pass") -> io.NodeOutput:
        values = _unwrap(keys, lazy=False)
        if mode == "off":
            return cls._done(result, "Disk cache off: passed the sampler's result through.")
        try:
            key, record = cls._key(namespace, values)
        except Uncacheable as reason:
            return cls._done(result, f"Not cached: {reason}.")
        short = key[:12]
        if result is None:
            path, _ = entry_paths(namespace, key)
            if not os.path.isfile(path):
                raise ValueError(f"H3 Disk Cache: saved result {short} disappeared during this run; queue it again")
            try:
                loaded = load(namespace, key)
            except FileNotFoundError:
                raise ValueError(f"H3 Disk Cache: saved result {short} disappeared during this run; queue it again")
            except (OSError, ValueError, KeyError, TypeError, SafetensorError) as exc:
                remove(namespace, key)
                raise ValueError(
                    f"H3 Disk Cache: saved result {short} in {namespace} could not be loaded ({exc}); "
                    "the corrupt cache entry was removed, please queue the run again"
                ) from exc
            return cls._done(loaded, f"Loaded saved result {short} from {namespace}; the sampler did not run.")
        why = closest_difference(namespace, record) if mode == "use" else ""
        record["created"] = datetime.datetime.now().isoformat(timespec="seconds")
        try:
            save(namespace, key, result, record)
        except Uncacheable as reason:
            return cls._done(result, f"Sampled; not cached: {reason}.")
        info = (f"Sampled and saved result {short} to {namespace}" + (" (replaced the saved one)." if mode == "refresh"
                                                                       else ".") + (" " + why if why else ""))
        return cls._done(result, info)

    @classmethod
    def _done(cls, result, info):
        return io.NodeOutput(result, info, ui=ui.PreviewText(info))
