"""Pinned host-configured render graphs and flat editable workflow exports."""

import copy
import json
import os
import re
import uuid
from pathlib import Path

from .. import timeline as timeline_rules, timeline_prepare
from .contracts import APIError, canonical, digest


# Production size: a configured workflow at another aspect ratio.
"""A saved configured workflow at another aspect ratio, keeping its saved pixel count.

Pure arithmetic over a native profile's API graph; no ComfyUI or H3 imports.
Only width and height change: the first pass takes the requested size, the second pass follows its
aspect at its own saved pixel count, and every other technical value stays as saved.
"""

import copy as production_copy
import math as production_math

# Both passes may differ from their saved pixel counts by at most 5%.
PRODUCTION_SIZE_TOLERANCE = 0.05
# H3 Timeline and the configuration node's size widgets use multiples of 32.
PRODUCTION_SIZE_MULTIPLE = 32
PRODUCTION_SIZE_LIMITS = (32, 16384)
# The configuration node's authoring rule for the two passes.
PRODUCTION_PASS_ASPECT_TOLERANCE = 0.01
PRODUCTION_SIZE_ASPECTS = ("16:9", "9:16", "1:1", "4:3", "3:4", "21:9")
# ComfyUI's core Resolution Selector (comfy_extras/nodes_resolution.py).
# Inputs that mark a node as the one carrying a workflow's configured size.
PRODUCTION_SECOND_PASS_INPUTS = ("second_pass_width", "second_pass_height", "second_pass_multiplier")
PRODUCTION_SELECTOR_RATIOS = {
    "1:1 (Square)": (1, 1), "2:3 (Portrait Photo)": (2, 3), "3:2 (Photo)": (3, 2),
    "3:4 (Portrait Standard)": (3, 4), "4:3 (Standard)": (4, 3),
    "9:16 (Portrait Widescreen)": (9, 16), "16:9 (Widescreen)": (16, 9), "21:9 (Ultrawide)": (21, 9),
}


class ProductionSizeError(ValueError):
    def __init__(self, code, message, *, status=422, path="/settings", details=None):
        super().__init__(message)
        self.code, self.status, self.path, self.details = code, status, path, details or {}


def production_size_at_pixels(pixels, aspect_width, aspect_height, *, larger_than=None, aspect_tolerance=None):
    """The multiple-of-32 size nearest the aspect and pixel count, or None.

    Candidates keep the pixel count within the tolerance. The smallest sum of
    aspect and pixel-count deviation wins, then the smaller aspect deviation.
    """
    step, (low, high) = PRODUCTION_SIZE_MULTIPLE, PRODUCTION_SIZE_LIMITS
    ratio = aspect_width / aspect_height
    ideal_width, ideal_height = production_math.sqrt(pixels * ratio), production_math.sqrt(pixels / ratio)
    best = None
    for width in range((int(ideal_width) // step - 3) * step, (int(ideal_width) // step + 5) * step, step):
        for height in range((int(ideal_height) // step - 3) * step, (int(ideal_height) // step + 5) * step, step):
            if not (low <= width <= high and low <= height <= high):
                continue
            if abs(width * height / pixels - 1) > PRODUCTION_SIZE_TOLERANCE:
                continue
            if larger_than and (width <= larger_than[0] or height <= larger_than[1]):
                continue
            if aspect_tolerance is not None and not production_math.isclose(width / height, ratio, rel_tol=aspect_tolerance):
                continue
            aspect = abs(production_math.log(width / height / ratio))
            score = (aspect + abs(production_math.log(width * height / pixels)), aspect)
            if best is None or score < best[0]:
                best = (score, (width, height))
    return best and best[1]


def nearest_production_size(saved_width, saved_height, aspect_width, aspect_height):
    """For 960x544 at 3:4 this returns (640, 832)."""
    return production_size_at_pixels(saved_width * saved_height, aspect_width, aspect_height)


def _production_scalar(api, value):
    if type(value) is int:
        return value
    if not (isinstance(value, list) and len(value) == 2 and isinstance(value[0], str)
            and type(value[1]) is int and value[0] in api):
        return None
    node = api[value[0]]
    kind, inputs = node.get("class_type"), node.get("inputs", {})
    if kind == "PrimitiveInt" and value[1] == 0 and type(inputs.get("value")) is int:
        return inputs["value"]
    if kind == "ResolutionSelector" and value[1] in (0, 1):
        ratio = PRODUCTION_SELECTOR_RATIOS.get(inputs.get("aspect_ratio"))
        megapixels, multiple = inputs.get("megapixels"), inputs.get("multiple", 8)
        if ratio and type(megapixels) in (int, float) and type(multiple) is int and multiple > 0:
            scale = production_math.sqrt(megapixels * 1024 * 1024 / (ratio[0] * ratio[1]))
            return round(ratio[value[1]] * scale / multiple) * multiple
    return None


def production_saved_size(profile):
    """The saved first-pass, second-pass and output sizes, or ProductionSizeError."""
    workflow = profile.get("workflow") if isinstance(profile, dict) else None
    api = workflow.get("api") if isinstance(workflow, dict) else None
    if not isinstance(api, dict):
        raise ProductionSizeError("immutable_profile", "This saved workflow has no API graph to carry a production size.", status=409)
    timeline = api.get(workflow.get("timeline_node"), {})
    # The configuration node is the one node besides the Timeline that sets width, height and a second pass.
    configs = [key for key, node in api.items() if key != workflow.get("timeline_node") and isinstance(node, dict)
               and isinstance(node.get("inputs"), dict) and {"width", "height"} <= set(node["inputs"])
               and any(name in node["inputs"] for name in PRODUCTION_SECOND_PASS_INPUTS)]
    if len(configs) != 1 or timeline.get("class_type") != "H3C_Timeline":
        raise ProductionSizeError("immutable_profile", "This saved workflow has no single configuration node (width, height and second-pass inputs) to carry a production size; upload a new revision.", status=409)
    config = configs[0]
    inputs = api[config].get("inputs", {})
    first = tuple(_production_scalar(api, inputs.get(key)) for key in ("width", "height"))
    timeline_size = []
    for key, index in (("width", 2), ("height", 3)):
        value = timeline.get("inputs", {}).get(key)
        timeline_size.append(first[index - 2] if value == [config, index] else _production_scalar(api, value))
    if None in first or tuple(timeline_size) != first:
        raise ProductionSizeError("immutable_profile", "The saved size is not a literal or Resolution Selector value that also drives the Timeline; upload a new revision.", status=409)
    if "second_pass_width" in inputs or "second_pass_height" in inputs:
        second = tuple(_production_scalar(api, inputs.get(key)) for key in ("second_pass_width", "second_pass_height"))
        if None in second:
            raise ProductionSizeError("immutable_profile", "The saved second-pass size cannot be read without running its node; upload a new revision.", status=409)
    elif inputs.get("second_pass_multiplier", 1) == 1:
        second = first  # The historic multiplier 1 made both passes the base size.
    else:
        raise ProductionSizeError("immutable_profile", "The captured second-pass multiplier needs its original size; upload a new revision.", status=409)
    output = profile.get("output_geometry")
    output = (output["width"], output["height"]) if isinstance(output, dict) and {"width", "height"} <= set(output) else None
    return {"config_node": config, "first": first, "second": second,
            "second_inputs": "second_pass_width" in inputs or "second_pass_height" in inputs, "output": output,
            "captured": profile.get("captured_api") == 2}


def _production_pass(width, height):
    return {"width": width, "height": height, "pixels": width * height}


def production_size_record(saved, width, height):
    """Derive both passes and the expected output for a requested first pass."""
    (w1, h1), (w2, h2) = saved["first"], saved["second"]
    change = width * height / (w1 * h1) - 1
    if abs(change) > PRODUCTION_SIZE_TOLERANCE:
        nearest = nearest_production_size(w1, h1, width, height)
        hint = f" At {width}:{height} use {nearest[0]}x{nearest[1]}." if nearest else ""
        raise ProductionSizeError(
            "invalid_production_size",
            f"{width}x{height} has {width * height} pixels, {change:+.1%} from this saved workflow's {w1}x{h1} "
            f"({w1 * h1} pixels). Any aspect ratio is allowed within ±{PRODUCTION_SIZE_TOLERANCE:.0%} of the saved pixel count, "
            f"in multiples of {PRODUCTION_SIZE_MULTIPLE}.{hint}",
            details={"saved": _production_pass(w1, h1), "nearest": nearest and _production_pass(*nearest)})
    enabled = w2 > w1 and h2 > h1
    if (width, height) == (w1, h1):
        second = (w2, h2) if enabled else (width, height)  # The saved size renders unchanged.
    elif enabled:
        second = production_size_at_pixels(w2 * h2, width, height, larger_than=(width, height),
                                           aspect_tolerance=PRODUCTION_PASS_ASPECT_TOLERANCE)
        if second is None:
            raise ProductionSizeError("invalid_production_size",
                f"No second-pass size near {w2 * h2} pixels matches {width}x{height} within 1% aspect; choose another size.")
    else:
        second = (width, height)
    record = {
        "tolerance": PRODUCTION_SIZE_TOLERANCE, "multiple": PRODUCTION_SIZE_MULTIPLE, "config_node": saved["config_node"],
        "saved": {**_production_pass(w1, h1), "second_pass": {**_production_pass(w2, h2), "enabled": enabled}},
        "production": {**_production_pass(width, height), "pixel_change": round(change, 4),
                       "second_pass": {**_production_pass(*second), "enabled": enabled,
                                       "pixel_change": round(second[0] * second[1] / (w2 * h2) - 1, 4)}},
    }
    if saved["output"]:
        final_saved, final = ((w2, h2), second) if enabled else ((w1, h1), (width, height))
        record["saved_output_geometry"] = {"width": saved["output"][0], "height": saved["output"][1]}
        record["output_geometry"] = {"width": round(saved["output"][0] * final[0] / final_saved[0]),
                                     "height": round(saved["output"][1] * final[1] / final_saved[1])}
    return record


_IMMUTABLE_ALLOWED_SETTINGS = frozenset({"width", "height", "lora_overrides"})


def _installed_loras():
    """Return the set of installed LoRA filenames from ComfyUI's models/loras folder."""
    import folder_paths
    try:
        items = folder_paths.get_filename_list("loras") or []
    except Exception:
        items = []
    return set(items), folder_paths


def _lora_is_installed(name, installed_set, folder_paths_mod):
    if name in installed_set:
        return True
    normalized = name.replace("\\", "/")
    if any(item.replace("\\", "/") == normalized for item in installed_set):
        return True
    try:
        return bool(folder_paths_mod.get_full_path("loras", name))
    except Exception:
        return False


def validate_lora_overrides(raw, *, path="/settings/lora_overrides"):
    """Validate a list of LoRA override dicts and confirm every filename exists in models/loras."""
    if not isinstance(raw, list):
        raise ProductionSizeError("invalid_lora_overrides", f"{path} must be a list of LoRA override objects.", path=path)
    normalized = []
    for index, item in enumerate(raw):
        item_path = f"{path}/{index}"
        try:
            normalized.append(timeline_rules.normalize_lora_override(item, item_path))
        except ValueError as err:
            raise ProductionSizeError("invalid_lora_overrides", str(err), path=item_path) from None
    if not normalized:
        return normalized
    installed_set, fp = _installed_loras()
    for index, entry in enumerate(normalized):
        if not _lora_is_installed(entry["name"], installed_set, fp):
            raise ProductionSizeError(
                "unknown_lora",
                f"LoRA '{entry['name']}' is not installed in models/loras.",
                status=422,
                path=f"{path}/{index}/name",
                details={"lora": entry["name"]},
            )
    return normalized


def _validate_timeline_lora_overrides(timeline_obj):
    """Validate any per-box lora_overrides in a timeline payload against models/loras.

    Returns (has_model_box_loras, has_clip_box_loras).
    """
    boxes = timeline_obj.get("boxes") if isinstance(timeline_obj, dict) else None
    if not isinstance(boxes, list):
        return False, False
    has_model = False
    has_clip = False
    for index, box in enumerate(boxes):
        if not isinstance(box, dict):
            continue
        raw = box.get("lora_overrides")
        if raw is None or raw == []:
            continue
        validated = validate_lora_overrides(raw, path=f"/timeline/boxes/{index}/lora_overrides")
        for entry in timeline_rules.active_lora_overrides(validated):
            if float(entry.get("strength_model", 1.0)) != 0.0:
                has_model = True
            if float(entry.get("strength_clip") or 0.0) != 0.0:
                has_clip = True
    return has_model, has_clip


def _next_api_node_id(api):
    numeric = [int(k) for k in api if isinstance(k, str) and k.isdigit()]
    return str(max(numeric, default=0) + 1)


_MODEL_CONSUMER_TYPES = (
    "MiniMaxH3SigmaShift",
    "H3C_ContinuityProtection",
    "BasicGuider",
    "CFGGuider",
    "DualCFGGuider",
    "BasicScheduler",
    "KSampler",
    "KSamplerAdvanced",
    "SamplerCustom",
    "SamplerCustomAdvanced",
)

_MODEL_LOADER_TYPES = (
    "UNETLoader",
    "CheckpointLoaderSimple",
    "CheckpointLoader",
    "UnetLoaderGGUF",
    "UNETLoaderGGUF",
)


def _is_valid_link(value, api=None):
    """Return True if value is a well-formed ComfyUI API link [node_id: str, slot: int]."""
    if not (
        isinstance(value, list)
        and len(value) == 2
        and isinstance(value[0], str)
        and isinstance(value[1], int)
        and not isinstance(value[1], bool)
    ):
        return False
    if api is not None and not isinstance(api.get(value[0]), dict):
        return False
    return True


def _timeline_downstream_nodes(api, timeline_node_id):
    """Return node IDs directly or transitively consuming outputs of the H3C_Timeline node."""
    outgoing = {}
    for nid, node in api.items():
        if not isinstance(node, dict):
            continue
        inputs = node.get("inputs")
        if not isinstance(inputs, dict):
            continue
        for val in inputs.values():
            if _is_valid_link(val):
                outgoing.setdefault(val[0], set()).add(nid)
    visited = set()
    queue = [timeline_node_id]
    while queue:
        cur = queue.pop(0)
        for nxt in outgoing.get(cur, ()):
            if nxt not in visited:
                visited.add(nxt)
                queue.append(nxt)
    return visited, outgoing


def _node_id_sort_key(nid):
    """Return a deterministic sort key for ComfyUI API node IDs."""
    text = str(nid)
    return (0, int(text), text) if text.isascii() and text.isdigit() else (1, 0, text)


def _segment_link_reaches_timeline(api, link, timeline_node_id):
    """Return True if link traces to [timeline_node_id, 3] directly or via H3C_ContinuityProtection slot 2."""
    visited = set()
    cur = link
    while _is_valid_link(cur, api):
        if cur == [timeline_node_id, 3]:
            return True
        nid, slot = cur[0], cur[1]
        if slot != 2 or nid in visited:
            return False
        visited.add(nid)
        node = api.get(nid)
        if not isinstance(node, dict) or node.get("class_type") != "H3C_ContinuityProtection":
            return False
        inputs = node.get("inputs")
        if not isinstance(inputs, dict):
            return False
        cur = inputs.get("segment")
    return False


def _active_save_subgraph(workflow, api, timeline_node_id):
    """Return node IDs upstream of the active save/execution output(s), or None if no save node exists."""
    roots = []
    exec_outputs = workflow.get("execution_outputs")
    if isinstance(exec_outputs, list):
        for nid in exec_outputs:
            if isinstance(nid, str) and isinstance(api.get(nid), dict) and nid not in roots:
                roots.append(nid)
    save_node = workflow.get("save_node")
    if isinstance(save_node, str) and isinstance(api.get(save_node), dict) and save_node not in roots:
        roots.append(save_node)
    if not roots:
        timeline_saves = [
            nid
            for nid, node in api.items()
            if isinstance(node, dict)
            and node.get("class_type") == "H3C_SaveSegment"
            and isinstance(node.get("inputs"), dict)
            and _segment_link_reaches_timeline(api, node["inputs"].get("segment"), timeline_node_id)
        ]
        if len(timeline_saves) == 1:
            roots = timeline_saves
    if not roots:
        return None
    active = set()
    stack = list(roots)
    while stack:
        nid = stack.pop()
        if nid in active:
            continue
        node = api.get(nid)
        if not isinstance(node, dict):
            continue
        active.add(nid)
        inputs = node.get("inputs")
        if not isinstance(inputs, dict):
            continue
        for val in inputs.values():
            if _is_valid_link(val, api):
                stack.append(val[0])
    return active


def _nodes_reaching_downstream(downstream, outgoing, timeline_node_id):
    """Return node IDs in downstream or transitively feeding into downstream without crossing H3C_Timeline."""
    incoming = {}
    for src, dsts in outgoing.items():
        for dst in dsts:
            incoming.setdefault(dst, set()).add(src)
    reaching = set(downstream)
    queue = list(downstream)
    while queue:
        cur = queue.pop(0)
        for prev in incoming.get(cur, ()):
            if prev != timeline_node_id and prev not in reaching:
                reaching.add(prev)
                queue.append(prev)
    return reaching


def _upstream_model_nodes(api, link):
    """Return node IDs reachable by walking upstream model/continuation_model links."""
    visited = set()
    stack = [link] if _is_valid_link(link, api) else []
    while stack:
        cur = stack.pop()
        nid, slot = cur[0], cur[1]
        node = api.get(nid)
        if not isinstance(node, dict):
            continue
        if node.get("class_type") == "H3C_ClipLoraRouter" and slot != 0:
            continue
        if nid in visited:
            continue
        visited.add(nid)
        inputs = node.get("inputs")
        if not isinstance(inputs, dict):
            continue
        for key in ("model", "continuation_model"):
            val = inputs.get(key)
            if _is_valid_link(val, api):
                stack.append(val)
    return visited


def _upstream_has_class(api, link, class_types):
    """Return True if walking upstream model/continuation_model links reaches any class in class_types."""
    for nid in _upstream_model_nodes(api, link):
        node = api.get(nid)
        if isinstance(node, dict) and node.get("class_type") in class_types:
            return True
    return False


def _active_continuation_nodes(api, scoped_nodes, timeline_node_id):
    """Return active continuation branch node IDs (H3C_ContinuationModel and 2-branch H3C_ClipLoraRouter)
    whose segment traces to [timeline_node_id, 3] and whose model output is consumed within scoped_nodes."""
    consumed_model_outputs = set()
    for nid in scoped_nodes:
        node = api.get(nid)
        if not isinstance(node, dict):
            continue
        inputs = node.get("inputs")
        if not isinstance(inputs, dict):
            continue
        for val in inputs.values():
            if _is_valid_link(val, api) and val[1] == 0:
                consumed_model_outputs.add(val[0])

    active = set()
    for nid in scoped_nodes:
        if nid not in consumed_model_outputs:
            continue
        node = api.get(nid)
        if not isinstance(node, dict):
            continue
        ct = node.get("class_type")
        inputs = node.get("inputs")
        if not isinstance(inputs, dict):
            continue
        if not _segment_link_reaches_timeline(api, inputs.get("segment"), timeline_node_id):
            continue
        if ct == "H3C_ContinuationModel":
            active.add(nid)
        elif ct == "H3C_ClipLoraRouter" and _is_valid_link(inputs.get("continuation_model"), api):
            active.add(nid)
    return active


def _feeds_single_continuation_branch(api, nid, active_continuation_ids):
    """Return True if nid feeds an active continuation branch node on only one of its model/continuation_model inputs."""
    for cm_id in active_continuation_ids:
        cm_node = api.get(cm_id)
        if not isinstance(cm_node, dict):
            continue
        cm_inputs = cm_node.get("inputs")
        if not isinstance(cm_inputs, dict):
            continue
        model_link = cm_inputs.get("model")
        cont_link = cm_inputs.get("continuation_model")
        if not (_is_valid_link(model_link, api) and _is_valid_link(cont_link, api)):
            continue
        feeds_base = nid in _upstream_model_nodes(api, model_link)
        feeds_cont = nid in _upstream_model_nodes(api, cont_link)
        if feeds_base != feeds_cont:
            return True
    return False


def _upstream_connected_routers(api, link, timeline_node_id, active_continuation_ids=()):
    """Return (full_routers, single_branch_routers) for H3C_ClipLoraRouter nodes upstream of link
    whose segment traces to [timeline_node_id, 3]."""
    full_routers = set()
    single_branch_routers = set()
    upstream_nodes = _upstream_model_nodes(api, link)
    upstream_continuations = set(active_continuation_ids) & upstream_nodes if active_continuation_ids else set()
    for nid in upstream_nodes:
        node = api.get(nid)
        if not isinstance(node, dict) or node.get("class_type") != "H3C_ClipLoraRouter":
            continue
        inputs = node.get("inputs")
        if not isinstance(inputs, dict):
            continue
        if not _segment_link_reaches_timeline(api, inputs.get("segment"), timeline_node_id):
            continue
        if upstream_continuations and _feeds_single_continuation_branch(api, nid, upstream_continuations):
            single_branch_routers.add(nid)
        else:
            full_routers.add(nid)
    return full_routers, single_branch_routers


def _upstream_has_connected_router(api, link, timeline_node_id, active_continuation_ids=()):
    """Return True if an H3C_ClipLoraRouter wired to H3C_Timeline slot 3 sits upstream of link without being bypassed."""
    full_routers, _ = _upstream_connected_routers(api, link, timeline_node_id, active_continuation_ids)
    return bool(full_routers)


def _router_is_safely_bypassable(api, router_id):
    """Return True if an H3C_ClipLoraRouter carries no active side effects and can be safely bypassed."""
    node = api.get(router_id)
    if not isinstance(node, dict):
        return False
    inputs = node.get("inputs")
    if not isinstance(inputs, dict):
        return False
    if not _is_valid_link(inputs.get("model"), api):
        return False
    if inputs.get("continuation_model") is not None:
        return False
    if inputs.get("lora_stack") not in (None, "", [], ()):
        return False
    if inputs.get("clip") is not None:
        return False
    seam = inputs.get("seam_lora_strength")
    if seam is not None:
        if _is_valid_link(seam, api):
            return False
        try:
            if float(seam) != 0.0:
                return False
        except (TypeError, ValueError):
            return False
    stg = inputs.get("stg_scale")
    if stg is not None:
        if _is_valid_link(stg, api):
            return False
        if isinstance(stg, bool):
            return False
        try:
            if float(stg) != 0.0:
                return False
        except (TypeError, ValueError):
            return False
    for other_node in api.values():
        if not isinstance(other_node, dict):
            continue
        other_inputs = other_node.get("inputs")
        if not isinstance(other_inputs, dict):
            continue
        for val in other_inputs.values():
            if _is_valid_link(val) and val[0] == router_id and val[1] == 1:
                return False
    return True


def _bypass_routers_upstream(api, source_link, router_ids):
    """Rewire model/continuation_model inputs in the upstream chain of source_link to bypass router_ids."""
    bypass_ids = set(router_ids)
    if not bypass_ids:
        return source_link

    def _resolve_target(link):
        seen = set()
        cur = link
        while _is_valid_link(cur, api) and cur[0] in bypass_ids and cur[1] == 0 and cur[0] not in seen:
            seen.add(cur[0])
            cur = api[cur[0]]["inputs"].get("model")
        return list(cur) if _is_valid_link(cur, api) else list(link)

    upstream_nodes = _upstream_model_nodes(api, source_link)
    for nid in upstream_nodes:
        if nid in bypass_ids:
            continue
        node = api.get(nid)
        if not isinstance(node, dict):
            continue
        inputs = node.get("inputs")
        if not isinstance(inputs, dict):
            continue
        for key in ("model", "continuation_model"):
            val = inputs.get(key)
            if _is_valid_link(val, api) and val[0] in bypass_ids and val[1] == 0:
                inputs[key] = _resolve_target(val)
    if _is_valid_link(source_link, api) and source_link[0] in bypass_ids and source_link[1] == 0:
        return _resolve_target(source_link)
    return source_link


def _find_upstream_model_link(api, link, forbidden_nodes):
    """Walk upstream model/continuation_model links to find a link whose source node exists and is not in forbidden_nodes."""
    visited = set()
    queue = [link] if _is_valid_link(link) else []
    while queue:
        cur = queue.pop(0)
        nid = cur[0]
        node = api.get(nid)
        if not isinstance(node, dict):
            continue
        if nid not in forbidden_nodes:
            return list(cur)
        if nid in visited:
            continue
        visited.add(nid)
        inputs = node.get("inputs")
        if not isinstance(inputs, dict):
            continue
        for key in ("model", "continuation_model"):
            val = inputs.get(key)
            if _is_valid_link(val):
                queue.append(val)
    return None


def _find_cycle_safe_model_link(api, forbidden_nodes, downstream, outgoing):
    """Find a cycle-safe upstream model link for clip-only LoraLoader injection when no model consumer is matched."""
    prioritized = []
    for nid, node in api.items():
        if not isinstance(node, dict):
            continue
        inputs = node.get("inputs")
        if not isinstance(inputs, dict):
            continue
        for key in ("model", "continuation_model"):
            val = inputs.get(key)
            if _is_valid_link(val):
                candidate = _find_upstream_model_link(api, val, forbidden_nodes)
                if candidate is not None:
                    if nid in downstream:
                        tier = 0
                    elif any(nxt in downstream for nxt in outgoing.get(nid, ())):
                        tier = 1
                    else:
                        tier = 2
                    prioritized.append((tier, candidate))
    if prioritized:
        return min(prioritized, key=lambda item: item[0])[1]
    for nid, node in api.items():
        if nid in forbidden_nodes or not isinstance(node, dict):
            continue
        if node.get("class_type") in _MODEL_LOADER_TYPES:
            return [nid, 0]
    return None


def _inject_lora_overrides(workflow, *, settings_loras=None, has_box_loras=False, has_clip_box_loras=False):
    """Chain settings-level LoraLoader/LoraLoaderModelOnly nodes and/or H3C_ClipLoraRouter into a cloned API graph."""
    active_settings = timeline_rules.active_lora_overrides(settings_loras)
    if not active_settings and not has_box_loras and not has_clip_box_loras:
        return workflow
    api = workflow.get("api")
    target = workflow.get("timeline_node")
    if not isinstance(api, dict) or not target or target not in api:
        return workflow

    # Scope to the active save subgraph when a save/output node exists, and rank candidates by
    # video-chain validity before node class preference so secondary branches and pre-continuation
    # nodes cannot hijack LoRA injection.
    active_nodes = _active_save_subgraph(workflow, api, target)
    scoped_nodes = active_nodes if active_nodes is not None else set(api)
    active_continuation_ids = _active_continuation_nodes(api, scoped_nodes, target)
    downstream, outgoing = _timeline_downstream_nodes(api, target)
    reaches_downstream = _nodes_reaching_downstream(downstream, outgoing, target)
    candidates = []
    for nid, node in api.items():
        if nid not in scoped_nodes or not isinstance(node, dict):
            continue
        ct = node.get("class_type")
        inputs = node.get("inputs") if isinstance(node.get("inputs"), dict) else {}
        model_in = inputs.get("model")
        if ct not in _MODEL_CONSUMER_TYPES or not _is_valid_link(model_in, api):
            continue
        upstream_nodes = _upstream_model_nodes(api, model_in)
        if active_continuation_ids:
            if not (upstream_nodes & active_continuation_ids):
                continue
            if _feeds_single_continuation_branch(api, nid, active_continuation_ids):
                continue
            validity_tier = 0
        else:
            if _upstream_has_connected_router(api, model_in, target):
                validity_tier = 0
            elif nid in reaches_downstream:
                validity_tier = 1
            else:
                validity_tier = 2
        class_rank = _MODEL_CONSUMER_TYPES.index(ct)
        candidates.append((validity_tier, class_rank, _node_id_sort_key(nid), nid, list(model_in)))

    has_model_settings = any(float(entry.get("strength_model", 1.0)) != 0.0 for entry in active_settings)

    tl_inputs = api[target].get("inputs") if isinstance(api[target].get("inputs"), dict) else {}
    tl_clip_link = tl_inputs.get("clip")
    has_tl_clip = _is_valid_link(tl_clip_link)
    if has_clip_box_loras and not has_tl_clip:
        raise APIError(
            "lora_injection_unsupported",
            "Cannot apply per-clip CLIP LoRA overrides because H3C_Timeline has no connected clip input.",
            status=422,
            path="/timeline",
        )
    forbidden_clip_sources = downstream | {target}

    if not candidates:
        has_active_2branch_router_only = bool(active_continuation_ids) and all(
            isinstance(api.get(nid), dict) and api[nid].get("class_type") == "H3C_ClipLoraRouter"
            for nid in active_continuation_ids
        )
        if has_model_settings or (has_box_loras and not has_active_2branch_router_only):
            error_path = "/settings/lora_overrides" if has_model_settings else "/timeline"
            supported = ", ".join(_MODEL_CONSUMER_TYPES)
            if active_continuation_ids:
                branch_label = (
                    "H3C_ClipLoraRouter"
                    if has_active_2branch_router_only
                    else "H3C_ContinuationModel"
                )
                message = (
                    "Cannot inject LoRA overrides because the workflow graph has no recognized model consumer node "
                    f"downstream of {branch_label} on the active video chain ({supported})."
                )
            else:
                message = (
                    "Cannot inject LoRA overrides because the workflow graph has no recognized model consumer node "
                    f"on the active video chain ({supported})."
                )
            raise APIError(
                "lora_injection_unsupported",
                message,
                status=422,
                path=error_path,
                details={"supported_consumers": list(_MODEL_CONSUMER_TYPES)},
            )
        if not active_settings:
            return workflow
        if not has_tl_clip:
            raise APIError(
                "lora_injection_unsupported",
                "Cannot inject clip-only LoRA overrides because H3C_Timeline has no connected clip input.",
                status=422,
                path="/settings/lora_overrides",
            )
        clip_model_link = _find_cycle_safe_model_link(api, forbidden_clip_sources, downstream, outgoing)
        if clip_model_link is None:
            raise APIError(
                "lora_injection_unsupported",
                "Cannot inject clip-only LoRA overrides because no cycle-safe upstream model link was found in the workflow graph.",
                status=422,
                path="/settings/lora_overrides",
            )
        current_clip_link = list(tl_clip_link)
        for entry in active_settings:
            entry_clip = float(entry.get("strength_clip") or 0.0)
            if entry_clip == 0.0:
                continue
            clip_loader_id = _next_api_node_id(api)
            api[clip_loader_id] = {
                "class_type": "LoraLoader",
                "inputs": {
                    "model": clip_model_link,
                    "clip": current_clip_link,
                    "lora_name": entry["name"],
                    "strength_model": 0.0,
                    "strength_clip": entry_clip,
                },
            }
            current_clip_link = [clip_loader_id, 1]
        if current_clip_link != tl_clip_link:
            api[target]["inputs"]["clip"] = list(current_clip_link)
        return workflow

    best_validity_tier, _, _, _, source_link = min(candidates, key=lambda item: item[:3])
    consumers = [
        nid
        for validity_tier, _, _, nid, model_in in candidates
        if model_in == source_link and validity_tier == best_validity_tier
    ]
    full_routers, single_branch_routers = _upstream_connected_routers(
        api, source_link, target, active_continuation_ids
    )
    has_connected_router = bool(full_routers)
    needs_router = has_box_loras and not has_connected_router
    if needs_router and single_branch_routers:
        non_bypassable = [
            rid
            for rid in sorted(single_branch_routers, key=_node_id_sort_key)
            if not _router_is_safely_bypassable(api, rid)
        ]
        if non_bypassable:
            raise APIError(
                "lora_injection_unsupported",
                "Cannot inject a post-continuation H3C_ClipLoraRouter because an upstream single-branch "
                f"H3C_ClipLoraRouter ({', '.join(non_bypassable)}) has active side effects "
                "(lora_stack, seam_lora_strength, clip, or continuation_model) and cannot be safely bypassed "
                "without double-applying per-clip LoRAs.",
                status=422,
                path="/timeline",
                details={"conflicting_routers": non_bypassable},
            )
    if not active_settings and not needs_router:
        return workflow

    source_is_cycle_safe = source_link[0] not in forbidden_clip_sources
    clip_model_link = None
    if not source_is_cycle_safe:
        clip_model_link = _find_upstream_model_link(api, source_link, forbidden_clip_sources)
        if clip_model_link is None:
            clip_model_link = _find_cycle_safe_model_link(api, forbidden_clip_sources, downstream, outgoing)

    for entry in active_settings:
        entry_clip = float(entry.get("strength_clip") or 0.0)
        if entry_clip != 0.0 and not (has_tl_clip and (source_is_cycle_safe or clip_model_link is not None)):
            reason = (
                "H3C_Timeline has no connected clip input"
                if not has_tl_clip
                else "no cycle-safe upstream model link was found for H3C_Timeline.clip"
            )
            raise APIError(
                "lora_injection_unsupported",
                f"Cannot inject CLIP LoRA override '{entry['name']}' because {reason}.",
                status=422,
                path="/settings/lora_overrides",
            )

    if needs_router and single_branch_routers:
        source_link = _bypass_routers_upstream(api, source_link, single_branch_routers)
        source_is_cycle_safe = source_link[0] not in forbidden_clip_sources

    current_link = source_link
    current_clip_link = list(tl_clip_link) if has_tl_clip else None
    for entry in active_settings:
        entry_clip = float(entry.get("strength_clip") or 0.0)
        entry_model = float(entry.get("strength_model", 1.0))
        if entry_clip != 0.0:
            if has_tl_clip and source_is_cycle_safe:
                new_id = _next_api_node_id(api)
                api[new_id] = {
                    "class_type": "LoraLoader",
                    "inputs": {
                        "model": current_link,
                        "clip": current_clip_link,
                        "lora_name": entry["name"],
                        "strength_model": entry_model,
                        "strength_clip": entry_clip,
                    },
                }
                current_link = [new_id, 0]
                current_clip_link = [new_id, 1]
                continue
            clip_loader_id = _next_api_node_id(api)
            api[clip_loader_id] = {
                "class_type": "LoraLoader",
                "inputs": {
                    "model": clip_model_link,
                    "clip": current_clip_link,
                    "lora_name": entry["name"],
                    "strength_model": 0.0,
                    "strength_clip": entry_clip,
                },
            }
            current_clip_link = [clip_loader_id, 1]
            if entry_model == 0.0:
                continue
        new_id = _next_api_node_id(api)
        api[new_id] = {
            "class_type": "LoraLoaderModelOnly",
            "inputs": {
                "model": current_link,
                "lora_name": entry["name"],
                "strength_model": entry_model,
            },
        }
        current_link = [new_id, 0]

    if has_tl_clip and current_clip_link != tl_clip_link:
        api[target]["inputs"]["clip"] = list(current_clip_link)

    if needs_router:
        router_id = _next_api_node_id(api)
        # Omit `clip` because the injected router's output slot 1 (`clip`) has no downstream consumer
        # (H3C_Timeline runs upstream and patches per-clip CLIP weights directly), avoiding redundant CLIP patching.
        router_inputs = {
            "model": current_link,
            "segment": [target, 3],
        }
        api[router_id] = {
            "class_type": "H3C_ClipLoraRouter",
            "inputs": router_inputs,
        }
        current_link = [router_id, 0]

    for nid in consumers:
        api[nid]["inputs"]["model"] = list(current_link)
    return workflow


def production_size(profile, settings):
    """None without a size change, else the rewritten workflow and its record.
    On immutable profiles, only width, height (together), and lora_overrides are allowlisted."""
    if not settings:
        return None
    if not isinstance(settings, dict):
        raise ProductionSizeError(
            "immutable_profile",
            "Technical settings belong to this saved workflow; upload a new revision. Only width, height (together), "
            "and lora_overrides may change.", status=409)
    keys = set(settings)
    if not keys <= _IMMUTABLE_ALLOWED_SETTINGS or (("width" in keys) != ("height" in keys)):
        raise ProductionSizeError(
            "immutable_profile",
            "Technical settings belong to this saved workflow; upload a new revision. Only width and height (together) "
            "and lora_overrides may change.", status=409)
    if "lora_overrides" in settings:
        validate_lora_overrides(settings["lora_overrides"], path="/settings/lora_overrides")
    if "width" not in settings:
        return None
    width, height = settings["width"], settings["height"]
    for key, value in (("width", width), ("height", height)):
        if (type(value) is not int or value % PRODUCTION_SIZE_MULTIPLE
                or not PRODUCTION_SIZE_LIMITS[0] <= value <= PRODUCTION_SIZE_LIMITS[1]):
            raise ProductionSizeError("invalid_production_size",
                f"settings.{key} must be a multiple of {PRODUCTION_SIZE_MULTIPLE} between 32 and 16384.", path="/settings/" + key)
    try:
        saved = production_saved_size(profile)
    except ProductionSizeError:
        workflow = profile.get("workflow") if isinstance(profile, dict) else None
        api = workflow.get("api") if isinstance(workflow, dict) else None
        tl_inputs = api.get(workflow.get("timeline_node"), {}).get("inputs", {}) if isinstance(api, dict) else {}
        if (tl_inputs.get("width"), tl_inputs.get("height")) == (width, height):
            return None
        raise
    if (width, height) == saved["first"]:
        return None
    record = production_size_record(saved, width, height)
    workflow = production_copy.deepcopy(profile["workflow"])
    inputs = workflow["api"][saved["config_node"]]["inputs"]
    inputs["width"], inputs["height"] = width, height
    if saved["second_inputs"]:
        second = record["production"]["second_pass"]
        inputs["second_pass_width"], inputs["second_pass_height"] = second["width"], second["height"]
    return {"workflow": workflow, "record": record}


def production_size_summary(profile):
    """Read-only discovery: the saved size and the size for each common aspect ratio."""
    try:
        if not isinstance(profile, dict) or profile.get("immutable_settings") is not True:
            return {}
        saved = production_saved_size(profile)
        (w1, h1), (w2, h2) = saved["first"], saved["second"]
        by_aspect = {}
        for aspect in PRODUCTION_SIZE_ASPECTS:
            a, b = (int(part) for part in aspect.split(":"))
            nearest = nearest_production_size(w1, h1, a, b)
            try:
                if nearest is None:
                    raise ProductionSizeError("invalid_production_size", "No size at this aspect keeps the saved pixel count.")
                record = production_size_record(saved, *nearest)
                by_aspect[aspect] = {"width": nearest[0], "height": nearest[1],
                                     "second_pass": {key: record["production"]["second_pass"][key] for key in ("width", "height", "enabled")},
                                     **({"output_geometry": record["output_geometry"]} if "output_geometry" in record else {})}
            except ProductionSizeError as error:
                by_aspect[aspect] = {"unavailable": str(error)}
        return {"configured_size": {
            "tolerance": PRODUCTION_SIZE_TOLERANCE, "multiple": PRODUCTION_SIZE_MULTIPLE,
            "saved": {**_production_pass(w1, h1), "second_pass": {**_production_pass(w2, h2), "enabled": w2 > w1 and h2 > h1},
                      **({"output_geometry": {"width": saved["output"][0], "height": saved["output"][1]}} if saved["output"] else {})},
            "by_aspect": by_aspect}}
    except (ProductionSizeError, KeyError, TypeError, ValueError, ZeroDivisionError):
        return {}


class Profiles:
    def __init__(self, root, node_info):
        self.root = Path(root).resolve()
        self.node_info = node_info
        self.shipped = Path(__file__).with_suffix("")
        (self.root / "snapshots").mkdir(parents=True, exist_ok=True)

    def _configured(self):
        files = {p.stem: p for p in self.shipped.glob("*.json")}
        files.update({p.stem: p for p in (self.root / "configured").glob("*.json")})
        return files

    def _read(self, path):
        try:
            value = json.loads(path.read_text(encoding="utf-8"))
            value.pop("sha256", None)
            canonical(value)
            return value
        except (OSError, ValueError, TypeError):
            raise APIError("profile_unavailable", "Configured profile cannot be read.", status=503) from None

    def _probe(self, profile):
        reasons = []
        workflow = profile.get("workflow", {})
        api, ui = workflow.get("api", {}), workflow.get("ui", {})
        info = self.node_info({node["class_type"] for node in api.values()})
        target = workflow.get("timeline_node")
        saves = [key for key, node in api.items() if node.get("class_type") == "H3C_SaveSegment"]
        captured = profile.get("captured_api") == 2
        selected = workflow.get("save_node") if captured else (saves[0] if len(saves) == 1 else None)
        if target not in api or api[target].get("class_type") != "H3C_Timeline" or selected not in saves:
            return [{"code": "profile_graph", "message": "Profile needs one Timeline and one native Save Segment."}]
        save = api[selected]["inputs"]
        fps = profile.get("output_fps", 24) if captured else 24
        if (type(fps) not in (int, float) or not 1 <= fps <= 240
                or (captured and (not isinstance(workflow.get("execution_outputs"), list)
                    or not 1 <= len(workflow["execution_outputs"]) <= 2
                    or workflow["execution_outputs"][0] != selected
                    or (len(workflow["execution_outputs"]) == 2 and api.get(workflow["execution_outputs"][1], {}).get("class_type") != "SaveVideo")))):
            return [{"code": "profile_graph", "message": "Invalid captured delivery contract."}]
        if save.get("segment") != [target, 3] or save.get("fps") != fps or save.get("write_full_video") is not True:
            reasons.append({"code": "profile_graph", "message": "Save Segment must consume the Timeline and write native 24 fps full video."})
        noise = [node for node in api.values() if node.get("class_type") == "RandomNoise"]
        if (not any(n["inputs"].get("noise_seed") == [target, 4] for n in noise)
                or (not captured and len(noise) != 1)):
            reasons.append({"code": "profile_graph", "message": "RandomNoise must use the Timeline seed."})
        ui_nodes = {str(node["id"]): node for node in ui.get("nodes", [])}
        if set(ui_nodes) != set(api):
            reasons.append({"code": "profile_ui", "message": "Profile UI and API node identities differ."})
        active = set()
        def visit(node_id):
            if node_id in active or node_id not in api: return
            active.add(node_id)
            for value in api[node_id].get("inputs", {}).values():
                if isinstance(value, list) and len(value) == 2 and isinstance(value[0], str): visit(value[0])
        if captured:
            for output in workflow["execution_outputs"]: visit(output)
        for node_id, node in api.items():
            if captured and node_id not in active: continue
            kind = node.get("class_type")
            schema = info.get(kind)
            if schema is None:
                reasons.append({"code": "missing_node", "node": node_id, "class_type": kind})
                continue
            fields = {**schema.get("input", {}).get("required", {}), **schema.get("input", {}).get("optional", {})}
            for name, value in node.get("inputs", {}).items():
                specification = fields.get(name, fields.get(name.split(".")[0]))
                if specification is None and captured and kind == "CustomCombo":
                    values = node["inputs"]
                    index = values.get("index")
                    bound = type(index) is int and index >= 0 and isinstance(values.get("choice"), str) and values.get("choice") == values.get("option" + str(index + 1))
                    if bound and ((name == "index" and type(value) is int) or (re.fullmatch(r"option[1-9]\d*", name) and isinstance(value, str))):
                        specification = ["INT" if name == "index" else "STRING"]
                if specification is None:
                    reasons.append({"code": "input_schema", "node": node_id, "input": name})
                elif not isinstance(value, list) and isinstance(specification[0], list) and value not in specification[0]:
                    reasons.append({"code": "missing_choice", "node": node_id, "input": name,
                                    "message": "Configured choice is not installed."})
            if node_id in ui_nodes:
                outputs = ui_nodes[node_id].get('outputs', [])
                native = list(schema.get('output', []))
                images = outputs[len(native):] if kind == 'H3C_Timeline' else []
                if ([o.get('type') for o in outputs[:len(native)]] != native
                        or (len(outputs) != len(native) and not images)
                        or any(o.get('type') != 'IMAGE' or not re.fullmatch(r'image_[1-9]\d*', o.get('name', '')) for o in images)):
                    reasons.append({"code": "output_schema", "node": node_id, "class_type": kind})
                try:
                    timeline_prepare.ui_connections(ui, ui_nodes[node_id], api, list(node["inputs"]))
                except (ValueError, KeyError, TypeError):
                    reasons.append({"code": "profile_ui", "node": node_id, "message": "UI edges do not match native graph."})
        return reasons

    def _snapshot(self, profile):
        checksum = digest(profile)
        destination = self.root / "snapshots" / (checksum + ".json")
        content = canonical(profile)
        if destination.exists():
            if destination.read_bytes() != content:
                raise APIError("profile_unavailable", "Pinned profile snapshot is damaged.", status=503)
        else:
            temporary = destination.with_suffix("." + uuid.uuid4().hex + ".tmp")
            try:
                with temporary.open("xb") as stream:
                    stream.write(content); stream.flush(); os.fsync(stream.fileno())
                os.replace(temporary, destination)
            finally:
                temporary.unlink(missing_ok=True)
        return {**profile, "sha256": checksum}

    def list(self):
        result = []
        for profile_id, path in sorted(self._configured().items()):
            try:
                profile = self._snapshot(self._read(path))
                reasons = self._probe(profile)
                result.append({"id": profile_id, "title": profile.get("title", profile_id),
                               "sha256": profile["sha256"], "ready": not reasons, "reasons": reasons,
                               **production_size_summary(profile)})
            except APIError as error:
                result.append({"id": profile_id, "ready": False, "reasons": [{"code": error.code, "message": str(error)}]})
        return result

    def get(self, profile_id, sha256=None):
        if not isinstance(profile_id, str) or not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,63}", profile_id):
            raise APIError("not_found", "Render profile was not found.", status=404)
        if sha256 is not None:
            if not re.fullmatch(r"[a-f0-9]{64}", sha256):
                raise APIError("invalid_request", "Profile digest is invalid.")
            path = self.root / "snapshots" / (sha256 + ".json")
        else:
            path = self._configured().get(profile_id)
        if path is None or not path.is_file():
            raise APIError("not_found", "Render profile was not found.", status=404)
        profile = self._read(path)
        if profile.get("id") != profile_id or (sha256 is not None and digest(profile) != sha256):
            raise APIError("profile_unavailable", "Pinned profile identity does not match its snapshot.", status=503)
        reasons = self._probe(profile)
        if reasons:
            raise APIError("profile_unavailable", "Configured render profile is unavailable on this host.", status=503,
                           details={"profile": profile_id, "reasons": reasons})
        return self._snapshot(profile)

    def prepare(self, profile, sequence, body, resolved_assets):
        production = None
        raw_settings = copy.deepcopy(body.get("settings", {}))
        validated_settings_loras = None
        has_model_box_loras = False
        has_clip_box_loras = False
        try:
            if profile.get("immutable_settings") is True and raw_settings:
                production = production_size(profile, raw_settings)
            if isinstance(raw_settings, dict) and "lora_overrides" in raw_settings:
                validated_settings_loras = validate_lora_overrides(
                    raw_settings.pop("lora_overrides"), path="/settings/lora_overrides"
                )
            has_model_box_loras, has_clip_box_loras = _validate_timeline_lora_overrides(body.get("timeline"))
        except ProductionSizeError as error:
            raise APIError(error.code, str(error), status=error.status, path=error.path, details=error.details) from None
        workflow = production["workflow"] if production else copy.deepcopy(profile["workflow"])
        workflow = _inject_lora_overrides(
            workflow,
            settings_loras=validated_settings_loras,
            has_box_loras=has_model_box_loras,
            has_clip_box_loras=has_clip_box_loras,
        )
        request = {"version": 1, "name": sequence, "timeline": copy.deepcopy(body["timeline"]),
                   "settings": raw_settings, "workflow": workflow,
                   "assets": copy.deepcopy(resolved_assets), "semantic_boxes": copy.deepcopy(body.get("semantic_boxes", {}))}
        prepared = timeline_prepare.prepare(request)
        if not prepared.get("ok"):
            error = prepared["errors"][0]
            pointer = "/" + "/".join(error["path"].split(".")) if error["path"] != "$" else ""
            raise APIError("invalid_timeline", error["message"], path=pointer)
        if production:
            prepared["production_size"] = production["record"]
        if validated_settings_loras is not None:
            prepared["lora_overrides"] = validated_settings_loras
        return prepared

    def workflow(self, profile, project, *, mode="fork"):
        if mode not in ("fork", "attached"):
            raise APIError("invalid_request", "Workflow mode must be fork or attached.", path="/mode")
        prepared = project["prepared"]
        ui = copy.deepcopy(prepared["workflow"]["ui"])
        target = prepared["workflow"]["timeline_node"]
        node = next(node for node in ui["nodes"] if str(node["id"]) == target)
        node.setdefault("properties", {})["h3c_project"] = {
            "id": project["id"], "revision": project["revision"], "profile_sha256": project["profile_sha256"], "mode": mode}
        # The native widget is already a string, retaining uint64 seed digits.
        node["properties"]["h3c_asset_bindings"] = copy.deepcopy(project.get("assets", []))
        return ui

# static-configuration-interop-v1

# captured-api-delivery-v2

# captured-api-choice-v1

# captured-api-active-outputs-v1

# configured-production-size-v1
