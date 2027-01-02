"""Smoke test one scenario: render each arm through render_scene, then a side-by-side and a JSON summary.

python tools/smoke.py --spec examples/prefixstream_scenes/smoke/s2_baseline.json
    [--graph examples/prefixstream_scenes/smoke/graphs/canonical_h3_api.json]
    [--server http://127.0.0.1:8188] [--output $COMFY_ROOT/output]
    [--out .tmp/smoke/s2] [--cap 600] [--arm base]

A spec is {"scene": "<path relative to the repository>" or an inline scene, "arms": {name: patch}} and may also
include a declarative "matrix" (or "sweep") block for checkpoint/LoRA/strength sweeps. A patch may hold "settings"
(Timeline node inputs), "timeline" (Timeline keys), "boxes" ({box id: fields}), "graph" (new nodes or semantic
"$select:..." patches), "graph_patches" (structured ops), "checkpoint", and "lora". Projects are named
ps-<scenario>-<arm>; run the batch inside one shared GPU-queue turn."""

import argparse
import copy
import itertools
import json
import os
import re
import shutil
import subprocess
import sys
import urllib.error
import urllib.request
import warnings
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MANIFEST_PATH = ROOT / "h3_continuity" / "weights" / "manifest.json"
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

if __package__:
    from . import render_scene, side_by_side  # noqa: E402
else:
    import render_scene  # noqa: E402
    import side_by_side  # noqa: E402

DEFAULT_GRAPH = ROOT / "examples" / "prefixstream_scenes" / "smoke" / "graphs" / "canonical_h3_api.json"


_MODEL_LOADER_CLASSES = ("UNETLoader", "CheckpointLoaderSimple", "CheckpointLoader", "DiffusionModelLoader")
_BASE_CHECKPOINT_LOADER_CLASSES = _MODEL_LOADER_CLASSES + (
    "VAELoader",
    "CLIPLoader",
    "DualCLIPLoader",
    "TripleCLIPLoader",
    "CLIPVisionLoader",
)
_BASE_CHECKPOINT_ROLES = ("model_loader", "checkpoint", "clip", "video_vae", "audio_vae")
_BASE_CHECKPOINT_INPUT_KEYS = (
    "unet_name",
    "ckpt_name",
    "vae_name",
    "clip_name",
    "clip_name1",
    "clip_name2",
    "clip_name3",
)
_BASELINE_RELATIVE_PREFIXES = ("max_delta:", "min_delta:", "max_regression:")


def _is_base_checkpoint_input_key(key):
    return key in _BASE_CHECKPOINT_INPUT_KEYS or (isinstance(key, str) and key.startswith("clip_name"))


def _selector_targets_base_checkpoint_loader(selector):
    if isinstance(selector, str):
        if not selector.startswith("$select:"):
            return False
        try:
            selector = _parse_selector_string(selector)
        except GraphPatchError:
            return False
    if not isinstance(selector, dict):
        return False
    if selector.get("role") in _BASE_CHECKPOINT_ROLES:
        return True
    class_type = selector.get("class_type")
    if isinstance(class_type, str):
        return class_type in _BASE_CHECKPOINT_LOADER_CLASSES
    if isinstance(class_type, (list, tuple, set)) and class_type:
        return all(ct in _BASE_CHECKPOINT_LOADER_CLASSES for ct in class_type)
    return False


_ROLE_TO_CLASS_TYPES = {
    "timeline": ("H3C_Timeline",),
}


def _selector_class_types(selector):
    """Return statically determinable ComfyUI ``class_type`` names from a selector string or dict."""
    if isinstance(selector, str):
        if not selector.startswith("$select:"):
            return ()
        try:
            selector = _parse_selector_string(selector)
        except GraphPatchError:
            return ()
    if not isinstance(selector, dict):
        return ()

    role = selector.get("role")
    role_types = _ROLE_TO_CLASS_TYPES.get(role, ()) if isinstance(role, str) else ()

    raw_ct = selector.get("class_type")
    if isinstance(raw_ct, str):
        ct_list = [raw_ct]
    elif isinstance(raw_ct, (list, tuple, set)):
        ct_list = [ct for ct in raw_ct if isinstance(ct, str)]
    else:
        ct_list = []

    if ct_list:
        if role_types:
            ct_list = [ct for ct in ct_list if ct in role_types]
        return tuple(dict.fromkeys(ct_list))
    return role_types


def _is_smoke_selector_link(value):
    """Return True for unresolved smoke-spec link markers (``$link`` / ``$select``)."""
    if isinstance(value, dict):
        return ("$link" in value and len(value) == 1) or ("$select" in value and len(value) == 1)
    if (
        isinstance(value, list)
        and len(value) == 2
        and isinstance(value[0], dict)
        and "$select" in value[0]
        and len(value[0]) == 1
        and isinstance(value[1], int)
        and not isinstance(value[1], bool)
    ):
        return True
    return False


def _normalize_continuity_inputs(inputs, node_specs):
    """Normalize static smoke-spec node inputs for ``resolve_node_bundled_weights``."""
    normalized = dict(inputs) if isinstance(inputs, dict) else {}
    timeline_fields = {}
    for spec in node_specs:
        link_keys = [
            spec.enabled_input,
            spec.strength_input,
            spec.scoped_input,
            spec.filename_input,
            spec.path_input,
        ]
        if spec.timeline_json:
            link_keys.append("timeline")
        for key in link_keys:
            if key and key in normalized and _is_smoke_selector_link(normalized.get(key)):
                normalized[key] = ["__smoke_placeholder__", 0]
        if spec.timeline_json:
            raw_tl = normalized.get("timeline")
            if isinstance(raw_tl, dict):
                tl_copy = dict(raw_tl)
                if spec.strength_input and _is_smoke_selector_link(tl_copy.get(spec.strength_input)):
                    tl_copy[spec.strength_input] = ["__smoke_placeholder__", 0]
                normalized["timeline"] = json.dumps(tl_copy, default=str)
            elif "timeline" not in normalized and spec.strength_input in normalized:
                timeline_fields[spec.strength_input] = normalized[spec.strength_input]
        if spec.requires_linked_input:
            req = spec.requires_linked_input
            if req not in normalized or _is_smoke_selector_link(normalized.get(req)):
                normalized[req] = ["__smoke_placeholder__", 0]
    if timeline_fields and "timeline" not in normalized:
        normalized["timeline"] = json.dumps(timeline_fields, default=str)
    return normalized


def extract_typed_weight_references(spec, *, arms=None, root=ROOT):
    """Return sorted unique ``.safetensors`` filenames partitioned into ``managed`` and ``base_checkpoint``."""
    from h3_continuity.continuity_resolution import NODE_WEIGHT_SPECS, resolve_node_bundled_weights

    managed = set()
    base_checkpoint = set()
    selected_arms = set(arms) if arms else None

    def _add_weight(value, *, is_base_checkpoint=False):
        if isinstance(value, str):
            cleaned = value.strip()
            if cleaned.lower().endswith(".safetensors"):
                target = base_checkpoint if is_base_checkpoint else managed
                target.add(Path(cleaned.replace("\\", "/")).name)

    def _scan_continuity_node(class_type, inputs):
        node_specs = NODE_WEIGHT_SPECS.get(class_type or "")
        if not node_specs:
            return set()
        normalized = _normalize_continuity_inputs(inputs, node_specs)
        for resolved in resolve_node_bundled_weights(
            class_type,
            normalized,
            continues=True,
            include_invalid=True,
            allow_host_only_relative=True,
        ):
            if resolved.invalid_input is not None:
                is_timeline_json_field = any(
                    spec_item.timeline_json
                    and spec_item.kind == resolved.kind
                    and spec_item.strength_input == resolved.invalid_input
                    for spec_item in node_specs
                )
                offending = normalized.get(resolved.invalid_input)
                if (is_timeline_json_field or resolved.invalid_input not in normalized) and isinstance(
                    normalized.get("timeline"), str
                ):
                    try:
                        parsed_tl = json.loads(normalized["timeline"])
                        if isinstance(parsed_tl, dict) and resolved.invalid_input in parsed_tl:
                            offending = parsed_tl[resolved.invalid_input]
                    except ValueError:
                        pass
                raise ValueError(
                    f"Invalid continuity weight input {resolved.invalid_input!r} "
                    f"on {class_type}: {offending!r}"
                )
            if resolved.name:
                _add_weight(resolved.name, is_base_checkpoint=False)
        handled = set()
        for spec_item in node_specs:
            if spec_item.filename_input:
                handled.add(spec_item.filename_input)
            if spec_item.path_input:
                handled.add(spec_item.path_input)
        return handled

    def _scan_timeline_config(timeline_cfg, settings_cfg):
        timeline_dict = timeline_cfg if isinstance(timeline_cfg, dict) else {}
        settings_dict = settings_cfg if isinstance(settings_cfg, dict) else {}
        if not timeline_dict and not settings_dict:
            return
        effective_timeline = {}
        raw_settings_tl = settings_dict.get("timeline")
        if isinstance(raw_settings_tl, str) and raw_settings_tl.strip():
            try:
                parsed = json.loads(raw_settings_tl)
                if isinstance(parsed, dict):
                    effective_timeline.update(parsed)
            except ValueError:
                pass
        elif isinstance(raw_settings_tl, dict):
            effective_timeline.update(raw_settings_tl)
        for key, val in settings_dict.items():
            if key != "timeline":
                effective_timeline[key] = val
        effective_timeline = merge(effective_timeline, timeline_dict)
        timeline_inputs = {k: v for k, v in settings_dict.items() if k != "timeline"}
        timeline_inputs["timeline"] = json.dumps(effective_timeline, default=str)
        _scan_continuity_node("H3C_Timeline", timeline_inputs)

    def _scan_lora_overrides(overrides):
        if not isinstance(overrides, (list, tuple)):
            return
        for override in overrides:
            if isinstance(override, str):
                _add_weight(override, is_base_checkpoint=False)
            elif isinstance(override, dict):
                if not override.get("enabled", True):
                    continue
                _add_weight(override.get("name"), is_base_checkpoint=False)
                _add_weight(override.get("lora_name"), is_base_checkpoint=False)

    scene = spec.get("scene") if isinstance(spec, dict) else None
    if isinstance(scene, str):
        scene = load_scene(spec, root=root)
    scene_timeline = scene.get("timeline") if isinstance(scene, dict) and isinstance(scene.get("timeline"), dict) else {}
    scene_settings = scene.get("settings") if isinstance(scene, dict) and isinstance(scene.get("settings"), dict) else {}
    if isinstance(scene_timeline.get("boxes"), list):
        for box in scene_timeline["boxes"]:
            if isinstance(box, dict):
                _scan_lora_overrides(box.get("lora_overrides"))

    expanded_arms = expand_arms(spec)
    if not expanded_arms and selected_arms is None:
        _scan_timeline_config(scene_timeline, scene_settings)

    for arm_name, arm in expanded_arms.items():
        if selected_arms is not None and arm_name not in selected_arms:
            continue
        if not isinstance(arm, dict):
            continue
        for node_key, node in (arm.get("graph") or {}).items():
            if not isinstance(node, dict):
                continue
            inputs = node.get("inputs")
            node_ct = node.get("class_type")
            class_types = (node_ct,) if isinstance(node_ct, str) else _selector_class_types(node_key)
            handled_filename_inputs = set()
            if isinstance(inputs, dict) or isinstance(node_ct, str):
                for ct in class_types:
                    handled_filename_inputs.update(_scan_continuity_node(ct, inputs if isinstance(inputs, dict) else {}))
            if isinstance(inputs, dict):
                node_is_loader = (
                    node_ct in _BASE_CHECKPOINT_LOADER_CLASSES
                    or _selector_targets_base_checkpoint_loader(node_key)
                )
                for inp_name, value in inputs.items():
                    if inp_name in handled_filename_inputs:
                        continue
                    is_base = (
                        inp_name != "lora_name"
                        and (node_is_loader or _is_base_checkpoint_input_key(inp_name))
                    )
                    _add_weight(value, is_base_checkpoint=is_base)
        for op in arm.get("graph_patches") or ():
            if not isinstance(op, dict):
                continue
            op_kind = op.get("op")
            inputs = op.get("inputs")
            op_ct = op.get("class_type")
            handled_filename_inputs = set()
            if op_kind not in ("delete_node", "rewire_output"):
                class_types = (op_ct,) if isinstance(op_ct, str) else _selector_class_types(op.get("select"))
                if isinstance(inputs, dict) or op_kind == "add_node":
                    for ct in class_types:
                        handled_filename_inputs.update(
                            _scan_continuity_node(ct, inputs if isinstance(inputs, dict) else {})
                        )
            if isinstance(inputs, dict):
                op_is_loader = (
                    op_ct in _BASE_CHECKPOINT_LOADER_CLASSES
                    or _selector_targets_base_checkpoint_loader(op.get("select"))
                )
                for inp_name, value in inputs.items():
                    if inp_name in handled_filename_inputs:
                        continue
                    is_base = (
                        inp_name != "lora_name"
                        and (op_is_loader or _is_base_checkpoint_input_key(inp_name))
                    )
                    _add_weight(value, is_base_checkpoint=is_base)
        for field in ("checkpoint", "unet"):
            _add_weight(arm.get(field), is_base_checkpoint=True)
        lora = arm.get("lora")
        if isinstance(lora, str):
            _add_weight(lora, is_base_checkpoint=False)
        elif isinstance(lora, dict):
            _add_weight(lora.get("lora_name"), is_base_checkpoint=False)
        boxes = arm.get("boxes")
        if isinstance(boxes, dict):
            for box_patch in boxes.values():
                if isinstance(box_patch, dict):
                    _scan_lora_overrides(box_patch.get("lora_overrides"))
        arm_timeline = arm.get("timeline")
        if isinstance(arm_timeline, dict) and isinstance(arm_timeline.get("boxes"), list):
            for box in arm_timeline["boxes"]:
                if isinstance(box, dict):
                    _scan_lora_overrides(box.get("lora_overrides"))
        merged_timeline = merge(scene_timeline, arm_timeline if isinstance(arm_timeline, dict) else {})
        arm_settings = arm.get("settings")
        merged_settings = merge(scene_settings, arm_settings if isinstance(arm_settings, dict) else {})
        _scan_timeline_config(merged_timeline, merged_settings)
    return {
        "managed": sorted(managed),
        "base_checkpoint": sorted(base_checkpoint),
    }


def extract_weight_references(spec, *, arms=None, root=ROOT):
    """Return sorted unique ``.safetensors`` filenames referenced across expanded arms."""
    typed = extract_typed_weight_references(spec, arms=arms, root=root)
    return sorted(set(typed["managed"]) | set(typed["base_checkpoint"]))


def _find_local_external_weight(filename, *, manifest_path, external_dir=None):
    if external_dir is not None:
        candidate = Path(external_dir) / filename
        return candidate if candidate.is_file() else None
    candidates = []
    comfy_root = os.environ.get("COMFY_ROOT")
    if comfy_root:
        candidates.append(Path(comfy_root) / "models" / "loras" / filename)
    candidates.append(Path(manifest_path).parent / filename)
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None


def validate_spec_weights(
    spec, *, manifest_path=None, root=ROOT, external_dir=None, allow_unpublished=False, arms=None
):
    """Verify managed ``.safetensors`` weights against ``manifest.json`` and report base checkpoints."""
    from h3_continuity.weights_manifest import (
        verify_bundled_weight_entry,
        verify_external_weight_entry,
    )

    typed = extract_typed_weight_references(spec, arms=arms, root=root)
    managed_refs = typed["managed"]
    base_refs = typed["base_checkpoint"]
    if not managed_refs and not base_refs:
        return {"ok": True, "weights": []}

    checked = []
    errors = []
    all_ok = True

    if managed_refs:
        mpath = Path(MANIFEST_PATH if manifest_path is None else manifest_path)
        if not mpath.is_file():
            raise FileNotFoundError(f"Weight manifest not found: {mpath}")
        manifest = json.loads(mpath.read_text(encoding="utf-8"))
        artifacts = manifest.get("artifacts") or {}
        root_path = Path(root)
        weights_dir = mpath.parent
        resolved_weights_dir = weights_dir.resolve() if weights_dir.exists() else None
        for filename in managed_refs:
            entry = artifacts.get(filename)
            if not entry:
                raise ValueError(f"Smoke spec references weight {filename!r} not listed in {mpath}")
            recipe_rel = entry.get("recipe")
            if not recipe_rel or not (root_path / recipe_rel).is_file():
                raise FileNotFoundError(f"Manifest entry for {filename!r} points to missing recipe {recipe_rel!r}")
            storage = entry.get("storage")
            if storage == "bundled":
                bundled_result = verify_bundled_weight_entry(
                    filename,
                    entry,
                    weights_dir=weights_dir,
                    resolved_weights_dir=resolved_weights_dir,
                )
                checked.append({
                    "filename": filename,
                    "recipe": recipe_rel,
                    "storage": storage,
                    "status": bundled_result["status"],
                })
            elif storage == "external":
                local_path = _find_local_external_weight(filename, manifest_path=mpath, external_dir=external_dir)
                ext_result = verify_external_weight_entry(
                    filename,
                    entry,
                    local_path=local_path,
                    external_dir=external_dir,
                    recipe_rel=recipe_rel,
                    allow_unpublished=allow_unpublished,
                    strict_external=False,
                    default_unpublished=True,
                    require_manifest_hash_for_local=False,
                    raise_on_missing_published=False,
                )
                item = {
                    "filename": filename,
                    "recipe": recipe_rel,
                    "storage": storage,
                    "external_status": ext_result["external_status"],
                    "local_verified": ext_result["local_verified"],
                    "status": ext_result["status"],
                }
                if "download_url" in ext_result:
                    item["download_url"] = ext_result["download_url"]
                if "local_path" in ext_result:
                    item["local_path"] = ext_result["local_path"]
                if "remediation" in ext_result:
                    item["remediation"] = ext_result["remediation"]
                if not ext_result["ok"]:
                    all_ok = False
                    errors.append(ext_result["remediation"])
                checked.append(item)
            else:
                raise ValueError(f"Unknown storage {storage!r} for weight {filename!r} in {mpath}")

    for filename in base_refs:
        checked.append({
            "filename": filename,
            "kind": "base_checkpoint",
            "storage": "base_checkpoint",
            "status": "base_checkpoint",
        })

    report = {"ok": all_ok, "weights": checked}
    if errors:
        report["errors"] = errors
    return report


_GUIDER_CLASSES = ("BasicGuider", "CFGGuider", "DualCFGGuider")
_SCHEDULER_CLASSES = ("BasicScheduler", "KarrasScheduler", "AlignYourStepsScheduler")
_LORA_CLASSES = ("LoraLoaderModelOnly", "LoraLoader")


class GraphPatchError(ValueError):
    """Raised when a semantic graph selector, patch operation, or patched graph validation fails."""


def _is_link(value):
    return (isinstance(value, list) and len(value) == 2 and isinstance(value[0], str)
            and isinstance(value[1], int) and not isinstance(value[1], bool))


def _parse_selector_string(text):
    if not text.startswith("$select:"):
        raise GraphPatchError(f"Invalid selector string {text!r}: expected '$select:' prefix")
    body = text[len("$select:"):].strip()
    if not body:
        raise GraphPatchError(f"Empty selector string {text!r}")
    selector = {}
    for part in body.split(","):
        if "=" not in part:
            raise GraphPatchError(f"Invalid selector clause {part!r} in {text!r}: expected key=value")
        key, value = part.split("=", 1)
        selector[key.strip()] = value.strip()
    return selector


def _unique_linked_node(graph, role_or_class_matches, input_name):
    if len(role_or_class_matches) != 1:
        return None
    node = graph.get(role_or_class_matches[0], {})
    val = (node.get("inputs") or {}).get(input_name)
    if _is_link(val) and val[0] in graph:
        return [val[0]]
    return None


def _match_role(graph, role):
    by_class = lambda classes: [nid for nid, node in graph.items()
                                if isinstance(node, dict) and node.get("class_type") in classes]
    if role == "timeline":
        return by_class(("H3C_Timeline",))
    if role == "save_segment":
        return by_class(("H3C_SaveSegment",))
    if role == "sampler":
        return by_class(("SamplerCustomAdvanced",))
    if role == "guider":
        linked = _unique_linked_node(graph, by_class(("SamplerCustomAdvanced",)), "guider")
        return linked if linked is not None else by_class(_GUIDER_CLASSES)
    if role == "scheduler":
        linked = _unique_linked_node(graph, by_class(("SamplerCustomAdvanced",)), "sigmas")
        return linked if linked is not None else by_class(_SCHEDULER_CLASSES)
    if role == "sampler_select":
        linked = _unique_linked_node(graph, by_class(("SamplerCustomAdvanced",)), "sampler")
        return linked if linked is not None else by_class(("KSamplerSelect",))
    if role == "noise":
        linked = _unique_linked_node(graph, by_class(("SamplerCustomAdvanced",)), "noise")
        return linked if linked is not None else by_class(("RandomNoise",))
    if role == "guider_model":
        guiders = _match_role(graph, "guider")
        linked = _unique_linked_node(graph, guiders, "model")
        return linked if linked is not None else []
    if role in ("model_loader", "checkpoint"):
        return by_class(_MODEL_LOADER_CLASSES)
    if role == "lora":
        return by_class(_LORA_CLASSES)
    if role == "video_decode":
        return by_class(("VAEDecode",))
    if role == "audio_decode":
        return by_class(("VAEDecodeAudio",))
    if role == "clip":
        linked = _unique_linked_node(graph, by_class(("H3C_Timeline",)), "clip")
        return linked if linked is not None else by_class(("CLIPLoader",))
    if role == "video_vae":
        linked = _unique_linked_node(graph, by_class(("H3C_Timeline",)), "vae")
        return linked if linked is not None else []
    if role == "audio_vae":
        linked = _unique_linked_node(graph, by_class(("H3C_Timeline",)), "audio_vae")
        return linked if linked is not None else []
    raise GraphPatchError(f"Unknown semantic node role {role!r}")


def match_selector(graph, selector):
    """Return all node IDs in graph matching a semantic selector (dict or '$select:...' string)."""
    if isinstance(selector, str):
        selector = _parse_selector_string(selector)
    if not isinstance(selector, dict) or not selector:
        raise GraphPatchError(f"Selector must be a non-empty dict or '$select:...' string, got {selector!r}")

    candidates = list(graph.keys())

    if "role" in selector:
        role_matches = set(_match_role(graph, selector["role"]))
        candidates = [nid for nid in candidates if nid in role_matches]

    if "class_type" in selector:
        wanted = selector["class_type"]
        allowed = {wanted} if isinstance(wanted, str) else set(wanted)
        candidates = [nid for nid in candidates
                      if isinstance(graph[nid], dict) and graph[nid].get("class_type") in allowed]

    if "title" in selector:
        wanted_title = selector["title"]
        candidates = [nid for nid in candidates
                      if isinstance(graph[nid], dict)
                      and (graph[nid].get("_meta") or {}).get("title") == wanted_title]

    if "input_of" in selector:
        input_name = selector.get("input")
        if not input_name:
            raise GraphPatchError(f"Selector with 'input_of' requires 'input': {selector!r}")
        target_id = resolve_selector(graph, selector["input_of"])
        val = (graph[target_id].get("inputs") or {}).get(input_name)
        if not _is_link(val) or val[0] not in graph:
            return []
        candidates = [nid for nid in candidates if nid == val[0]]

    if "input_link" in selector:
        spec = selector["input_link"]
        if not isinstance(spec, dict):
            raise GraphPatchError(f"'input_link' must be a dict, got {spec!r}")
        if "of" in spec:
            input_name = spec.get("input")
            if not input_name:
                raise GraphPatchError(f"'input_link' with 'of' requires 'input': {selector!r}")
            target_id = resolve_selector(graph, spec["of"])
            val = (graph[target_id].get("inputs") or {}).get(input_name)
            if not _is_link(val) or val[0] not in graph:
                return []
            candidates = [nid for nid in candidates if nid == val[0]]
        elif "from" in spec:
            src_id = resolve_selector(graph, spec["from"])
            req_input = spec.get("input")
            req_slot = spec.get("slot")
            matched = []
            for nid in candidates:
                inputs = (graph[nid].get("inputs") or {}) if isinstance(graph[nid], dict) else {}
                items = [(req_input, inputs.get(req_input))] if req_input is not None else list(inputs.items())
                if any(_is_link(v) and v[0] == src_id and (req_slot is None or v[1] == req_slot) for _, v in items):
                    matched.append(nid)
            candidates = matched
        else:
            raise GraphPatchError(f"'input_link' requires 'of' or 'from': {selector!r}")

    if "consumes" in selector:
        src_id = resolve_selector(graph, selector["consumes"])
        req_input = selector.get("input")
        req_slot = selector.get("slot")
        matched = []
        for nid in candidates:
            inputs = (graph[nid].get("inputs") or {}) if isinstance(graph[nid], dict) else {}
            items = [(req_input, inputs.get(req_input))] if req_input is not None else list(inputs.items())
            if any(_is_link(v) and v[0] == src_id and (req_slot is None or v[1] == req_slot) for _, v in items):
                matched.append(nid)
        candidates = matched

    return candidates


def resolve_selector(graph, selector):
    """Resolve a semantic selector to a single node ID, failing fast on 0 or >1 matches."""
    matches = match_selector(graph, selector)
    if not matches:
        available = sorted({node.get("class_type", "<unknown>") for node in graph.values() if isinstance(node, dict)})
        raise GraphPatchError(f"Selector {selector!r} matched 0 nodes (available class_types: {available})")
    if len(matches) > 1:
        details = [f"{nid} ({graph[nid].get('class_type')})" for nid in matches]
        raise GraphPatchError(f"Selector {selector!r} is ambiguous: matched {len(matches)} nodes: {details}")
    return matches[0]


def resolve_link(graph, link_spec):
    """Resolve a {'role'|'select'|..., 'input': '<name>'} spec to the [node_id, slot] link currently wired there."""
    if not isinstance(link_spec, dict) or "input" not in link_spec:
        raise GraphPatchError(f"$link spec must be a dict containing 'input', got {link_spec!r}")
    input_name = link_spec["input"]
    target_selector = link_spec["select"] if "select" in link_spec else {k: v for k, v in link_spec.items() if k != "input"}
    target_id = resolve_selector(graph, target_selector)
    val = (graph[target_id].get("inputs") or {}).get(input_name)
    if not _is_link(val):
        raise GraphPatchError(f"Node {target_id!r} input {input_name!r} is not a link: {val!r}")
    if val[0] not in graph:
        raise GraphPatchError(f"Node {target_id!r} input {input_name!r} links to missing node {val[0]!r}")
    return [val[0], val[1]]


def _resolve_value(base_graph, value):
    if isinstance(value, dict):
        if "$link" in value and len(value) == 1:
            return resolve_link(base_graph, value["$link"])
        if "$select" in value and len(value) == 1:
            return resolve_selector(base_graph, value["$select"])
        return {k: _resolve_value(base_graph, v) for k, v in value.items()}
    if isinstance(value, list):
        if (len(value) == 2 and isinstance(value[0], dict) and "$select" in value[0] and len(value[0]) == 1
                and isinstance(value[1], int) and not isinstance(value[1], bool)):
            return [resolve_selector(base_graph, value[0]["$select"]), value[1]]
        return [_resolve_value(base_graph, item) for item in value]
    return copy.deepcopy(value)


def _find_unresolved_markers(value):
    if isinstance(value, dict):
        if "$select" in value or "$link" in value:
            return value
        for v in value.values():
            found = _find_unresolved_markers(v)
            if found is not None:
                return found
    elif isinstance(value, list):
        for item in value:
            found = _find_unresolved_markers(item)
            if found is not None:
                return found
    return None


def validate_graph(graph):
    """Validate a ComfyUI API prompt graph; raise GraphPatchError on malformed nodes, unresolved refs, or dangling links."""
    if not isinstance(graph, dict) or not graph:
        raise GraphPatchError("Graph must be a non-empty dict of nodes")
    for node_id, node in graph.items():
        if not isinstance(node, dict):
            raise GraphPatchError(f"Node {node_id!r} must be a dict, got {type(node).__name__}")
        class_type = node.get("class_type")
        if not isinstance(class_type, str) or not class_type.strip():
            raise GraphPatchError(f"Node {node_id!r} is missing a valid 'class_type'")
        inputs = node.get("inputs")
        if not isinstance(inputs, dict):
            raise GraphPatchError(f"Node {node_id!r} ({class_type}) must have a dict 'inputs'")
        unresolved = _find_unresolved_markers(inputs)
        if unresolved is not None:
            raise GraphPatchError(f"Node {node_id!r} ({class_type}) contains unresolved selector {unresolved!r}")
        for inp_name, inp_val in inputs.items():
            if _is_link(inp_val) and inp_val[0] not in graph:
                raise GraphPatchError(
                    f"Dangling link in node {node_id!r} ({class_type}) input {inp_name!r}: "
                    f"target node {inp_val[0]!r} does not exist"
                )
    for node_id, node in graph.items():
        if node.get("class_type") != "SplitSigmas":
            continue
        inputs = node["inputs"]
        sigmas_link = inputs.get("sigmas")
        if not _is_link(sigmas_link):
            continue
        sched_id = sigmas_link[0]
        sched_node = graph[sched_id]
        if sched_node.get("class_type") not in _SCHEDULER_CLASSES:
            continue
        steps = sched_node["inputs"].get("steps")
        if not isinstance(steps, int) or isinstance(steps, bool):
            continue
        step = inputs.get("step")
        if isinstance(step, int) and not isinstance(step, bool) and not (1 <= step < steps):
            raise GraphPatchError(
                f"SplitSigmas node {node_id!r} has step={step} outside valid range 1 <= step < {steps} "
                f"for linked {sched_node['class_type']} node {sched_id!r}"
            )
    return graph


def merge(base, patch):
    """Recursive dict merge: None deletes a key, anything else replaces it."""
    out = dict(base)
    for key, value in patch.items():
        if value is None:
            out.pop(key, None)
        elif isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = merge(out[key], value)
        else:
            out[key] = copy.deepcopy(value)
    return out


def arm_scene(scene, arm):
    scene = copy.deepcopy(scene)
    scene["settings"] = merge(scene.get("settings", {}), arm.get("settings", {}))
    scene["timeline"] = merge(scene["timeline"], arm.get("timeline", {}))
    patches = dict(arm.get("boxes", {}))
    scene["timeline"]["boxes"] = [merge(box, patches.pop(box["id"], {})) for box in scene["timeline"]["boxes"]]
    if patches:
        raise ValueError(f"arm patches unknown boxes {sorted(patches)}")
    return scene


def _apply_graph_patch_op(base_graph, out, op):
    if not isinstance(op, dict) or "op" not in op:
        raise GraphPatchError(f"Each graph_patches entry must be a dict with 'op', got {op!r}")
    kind = op["op"]
    if kind == "add_node":
        node_id = op.get("id")
        if not isinstance(node_id, str) or not node_id:
            raise GraphPatchError(f"add_node requires a non-empty string 'id': {op!r}")
        node = {"class_type": op["class_type"], "inputs": _resolve_value(base_graph, op.get("inputs", {}))}
        if "_meta" in op:
            node["_meta"] = copy.deepcopy(op["_meta"])
        out[node_id] = node
    elif kind == "set_inputs":
        target_id = resolve_selector(base_graph, op["select"])
        out[target_id] = merge(out[target_id], {"inputs": _resolve_value(base_graph, op.get("inputs", {}))})
    elif kind == "delete_node":
        target_id = resolve_selector(base_graph, op["select"])
        out.pop(target_id, None)
    elif kind == "rewire_output":
        from_spec = op.get("from")
        if not isinstance(from_spec, dict):
            raise GraphPatchError(f"rewire_output requires a dict 'from': {op!r}")
        src_slot = int(from_spec.get("slot", 0))
        src_selector = (from_spec["select"] if "select" in from_spec
                        else {k: v for k, v in from_spec.items() if k != "slot"})
        src_id = resolve_selector(base_graph, src_selector)
        to_link = _resolve_value(base_graph, op["to"])
        if not _is_link(to_link):
            raise GraphPatchError(f"rewire_output 'to' must resolve to a [node_id, slot] link, got {to_link!r}")
        exclude = set(op.get("exclude", ()))
        rewired = 0
        for nid, node in out.items():
            if nid in exclude or not isinstance(node, dict):
                continue
            inputs = node.get("inputs")
            if not isinstance(inputs, dict):
                continue
            for inp_name, inp_val in list(inputs.items()):
                if _is_link(inp_val) and inp_val[0] == src_id and inp_val[1] == src_slot:
                    inputs[inp_name] = copy.deepcopy(to_link)
                    rewired += 1
        if rewired == 0:
            raise GraphPatchError(f"rewire_output matched 0 consumers of [{src_id!r}, {src_slot}]")
    else:
        raise GraphPatchError(f"Unknown graph_patches op {kind!r}")


def _apply_declarative_model_patches(base_graph, out, arm):
    checkpoint = arm.get("checkpoint") or arm.get("unet")
    if checkpoint:
        loader_id = resolve_selector(base_graph, arm.get("checkpoint_selector") or {"role": "model_loader"})
        loader = out[loader_id]
        inputs = loader.setdefault("inputs", {})
        if "unet_name" in inputs or loader.get("class_type") in ("UNETLoader", "DiffusionModelLoader"):
            inputs["unet_name"] = checkpoint
        else:
            inputs["ckpt_name"] = checkpoint

    lora_cfg = arm.get("lora")
    if lora_cfg:
        if isinstance(lora_cfg, str):
            lora_cfg = {"lora_name": lora_cfg, "strength_model": 1.0}
        if not isinstance(lora_cfg, dict):
            raise GraphPatchError(f"arm 'lora' must be a dict or string, got {lora_cfg!r}")
        lora_name = lora_cfg.get("lora_name")
        strength = lora_cfg.get("strength_model")
        selector = lora_cfg.get("selector")
        continuation_only = bool(lora_cfg.get("continuation_only", False))

        if selector is not None:
            lora_id = resolve_selector(base_graph, selector)
            inputs = out[lora_id].setdefault("inputs", {})
            if lora_name is not None:
                inputs["lora_name"] = lora_name
            if strength is not None:
                inputs["strength_model"] = strength
        elif lora_name is not None:
            guider_id = resolve_selector(base_graph, {"role": "guider"})
            guider_node = out.get(guider_id)
            if not isinstance(guider_node, dict):
                raise GraphPatchError(f"Guider node {guider_id!r} was removed from patched graph")
            guider_inputs = guider_node.get("inputs")
            if not isinstance(guider_inputs, dict):
                raise GraphPatchError(f"Guider node {guider_id!r} must have a dict 'inputs'")
            upstream_model = guider_inputs.get("model")
            if not _is_link(upstream_model):
                raise GraphPatchError(f"Node {guider_id!r} input 'model' is not a link: {upstream_model!r}")
            if upstream_model[0] not in out:
                raise GraphPatchError(
                    f"Node {guider_id!r} input 'model' links to missing node {upstream_model[0]!r}"
                )
            upstream_model = copy.deepcopy(upstream_model)
            lora_node_id = lora_cfg.get("node_id") or "ps_sweep_lora"
            out[lora_node_id] = {
                "class_type": "LoraLoaderModelOnly",
                "inputs": {
                    "model": copy.deepcopy(upstream_model),
                    "lora_name": lora_name,
                    "strength_model": 1.0 if strength is None else strength,
                },
            }
            if continuation_only:
                timeline_id = resolve_selector(base_graph, {"class_type": "H3C_Timeline"})
                cm_node_id = lora_cfg.get("continuation_node_id") or "ps_sweep_cm"
                out[cm_node_id] = {
                    "class_type": "H3C_ContinuationModel",
                    "inputs": {
                        "model": copy.deepcopy(upstream_model),
                        "segment": [timeline_id, 3],
                        "continuation_model": [lora_node_id, 0],
                    },
                }
                guider_inputs["model"] = [cm_node_id, 0]
            else:
                guider_inputs["model"] = [lora_node_id, 0]
        elif strength is not None:
            lora_id = resolve_selector(base_graph, {"role": "lora"})
            out[lora_id].setdefault("inputs", {})["strength_model"] = strength


def arm_graph(graph, arm):
    base_graph = copy.deepcopy(graph)
    out = copy.deepcopy(graph)
    raw_graph_patch = arm.get("graph") or {}
    for key, value in raw_graph_patch.items():
        if isinstance(key, str) and key.startswith("$select:"):
            target_id = resolve_selector(base_graph, key)
            if value is None:
                out.pop(target_id, None)
            else:
                resolved = _resolve_value(base_graph, value)
                out[target_id] = merge(out[target_id], resolved) if isinstance(resolved, dict) else resolved
        else:
            is_existing_patch = key in base_graph and (
                value is None or not (isinstance(value, dict) and "class_type" in value)
            )
            if is_existing_patch:
                warnings.warn(
                    f"Patching or deleting graph node by literal ID {key!r} is deprecated; "
                    "use semantic selectors ('$select:...' or 'graph_patches') instead.",
                    DeprecationWarning,
                    stacklevel=2,
                )
            if value is None:
                out.pop(key, None)
            else:
                resolved = _resolve_value(base_graph, value)
                if key in out and isinstance(out[key], dict) and isinstance(resolved, dict):
                    out[key] = merge(out[key], resolved)
                else:
                    out[key] = resolved

    for op in arm.get("graph_patches") or ():
        _apply_graph_patch_op(base_graph, out, op)

    _apply_declarative_model_patches(base_graph, out, arm)
    validate_graph(out)
    return out


def _slug(value):
    text = Path(str(value)).stem if ("/" in str(value) or "\\" in str(value) or str(value).endswith(".safetensors")) else str(value)
    text = text.replace(".", "p")
    text = re.sub(r"[^A-Za-z0-9_-]+", "_", text).strip("_")
    return text or "arm"


def _strength_slug(value):
    formatted = f"{float(value):g}" if isinstance(value, (int, float)) else str(value)
    return f"s{formatted.replace('-', 'm').replace('.', 'p')}"


def expand_arms(spec):
    """Return the full ordered mapping of arm_name -> arm_patch, expanding any declarative matrix/sweep."""
    arms = copy.deepcopy(spec.get("arms") or {})
    matrix = spec.get("matrix") or spec.get("sweep")
    if not matrix:
        return arms
    if not isinstance(matrix, dict):
        raise ValueError(f"Spec 'matrix'/'sweep' must be a dict, got {type(matrix).__name__}")

    if matrix.get("include_base") and "base" not in arms:
        arms["base"] = {}

    checkpoints = matrix.get("checkpoints")
    if checkpoints is None and "checkpoint" in matrix:
        checkpoints = [matrix["checkpoint"]]
    loras = matrix.get("loras")
    if loras is None and ("lora" in matrix or "lora_name" in matrix):
        loras = [matrix.get("lora") or matrix.get("lora_name")]
    strengths = matrix.get("lora_strengths")
    if strengths is None and "strength_model" in matrix:
        strengths = [matrix["strength_model"]]

    if not checkpoints and not loras and not strengths:
        raise ValueError("Spec 'matrix'/'sweep' must declare at least one of checkpoints, loras, or lora_strengths")

    ckpt_axis = list(checkpoints) if checkpoints else [None]
    lora_axis = list(loras) if loras else [None]
    strength_axis = list(strengths) if strengths else [None]
    base_arm = copy.deepcopy(matrix.get("base_arm") or {})
    continuation_only = bool(matrix.get("continuation_only", False))
    checkpoint_selector = matrix.get("checkpoint_selector")
    lora_selector = matrix.get("lora_selector")

    for ckpt, lora_name, strength in itertools.product(ckpt_axis, lora_axis, strength_axis):
        parts = []
        arm = copy.deepcopy(base_arm)
        if ckpt is not None:
            arm["checkpoint"] = ckpt
            if checkpoint_selector is not None:
                arm["checkpoint_selector"] = copy.deepcopy(checkpoint_selector)
            parts.append(_slug(ckpt))
        if lora_name is not None or strength is not None:
            lora_patch = {}
            if lora_name is not None:
                lora_patch["lora_name"] = lora_name
                parts.append(_slug(lora_name))
            if strength is not None:
                lora_patch["strength_model"] = strength
                parts.append(_strength_slug(strength))
            if continuation_only:
                lora_patch["continuation_only"] = True
            if lora_selector is not None:
                lora_patch["selector"] = copy.deepcopy(lora_selector)
            arm["lora"] = lora_patch
        name = "_".join(parts)
        if name in arms:
            raise ValueError(f"Duplicate arm name {name!r} generated by matrix expansion")
        arms[name] = arm
    return arms


def load_scene(spec, root=ROOT):
    scene = spec["scene"]
    return json.loads((Path(root) / scene).read_text(encoding="utf-8")) if isinstance(scene, str) else scene


def full_video(output_root, records):
    views = [item["full_video"] for record in records for item in record.get("timeline", []) if item.get("full_video")]
    if not views:
        return None
    path = Path(output_root) / views[-1].get("subfolder", "") / views[-1]["filename"]
    return path if path.is_file() else None


def probe(path):
    result = subprocess.run(["ffprobe", "-v", "error", "-count_packets", "-show_entries",
                             "stream=codec_type,nb_read_packets:format=duration", "-of", "json", str(path)],
                            capture_output=True, text=True, check=True)
    data = json.loads(result.stdout)
    video = next((s for s in data["streams"] if s["codec_type"] == "video"), {})
    return {"duration": float(data["format"]["duration"]), "frames": int(video.get("nb_read_packets", 0)),
            "audio": any(s["codec_type"] == "audio" for s in data["streams"])}


def compose(clips, labels, output):
    subprocess.run(side_by_side.command([str(clip) for clip in clips], labels, str(output)), check=True)


def build_master(server, project, scene, timeout=120):
    """Explicitly trigger master full-video export via POST /h3c/timeline/video/build and poll until ready."""
    import time
    base = server.rstrip("/")
    body = {"name": project, "timeline": json.dumps(scene["timeline"]), "settings": scene.get("settings") or {}}

    def post(path, payload):
        req = urllib.request.Request(f"{base}{path}", data=json.dumps(payload).encode("utf-8"),
                                     headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(req, timeout=30) as resp:
            return json.loads(resp.read().decode("utf-8"))

    res = post("/h3c/timeline/video/build", {**body, "quality": "master"})
    if not res.get("ok"):
        return None
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        ve = res.get("video_export") or {}
        is_master = ve.get("master_ready", True) or ve.get("quality") == "master"
        if res.get("full_video") and is_master and not res.get("full_video_building") and not ve.get("building"):
            return res["full_video"]
        if not res.get("full_video_building") and not ve.get("building"):
            return res.get("full_video") if is_master else None
        time.sleep(0.5)
        res = post("/h3c/timeline/status", body)
        if not res.get("ok"):
            return None
    ve = res.get("video_export") or {}
    return res.get("full_video") if (ve.get("master_ready", True) or ve.get("quality") == "master") else None


def _load_benchmark_module():
    try:
        from h3_continuity import benchmark
        return benchmark
    except ImportError:
        return None


def _arm_sequence_folder(output_root, project, video):
    if video is not None:
        candidate = Path(video).parent
        if (candidate / "manifest.json").is_file():
            return candidate
    candidate = Path(output_root) / "h3_sequences" / project
    if (candidate / "manifest.json").is_file():
        return candidate
    return None


def _fallback_arms_markdown(arm_reports, scenario=None, arm_meta=None):
    title = f"# Smoke Benchmark Comparison — `{scenario}`" if scenario else "# Smoke Benchmark Comparison"
    lines = [title, "", "| Arm | Runs | Total Sec | Duration | Frames | Audio |", "|---|---:|---:|---:|---:|---|"]
    for name in arm_reports:
        meta = (arm_meta or {}).get(name) or {}
        runs = meta.get("runs") or []
        total_sec = sum(float(r.get("seconds") or 0.0) for r in runs)
        pr = meta.get("probe") or {}
        dur = f"{float(pr['duration']):.2f}s" if pr.get("duration") is not None else "—"
        audio = "yes" if pr.get("audio") else ("no" if "audio" in pr else "—")
        lines.append(f"| `{name}` | {len(runs)} | {total_sec:.1f}s | {dur} | {pr.get('frames', '—')} | {audio} |")
    return "\n".join(lines) + "\n"


def _partition_thresholds(thresholds):
    """Split gate thresholds into absolute keys and baseline-relative keys."""
    absolute = {}
    baseline_relative = {}
    for key, value in thresholds.items():
        if str(key).strip().startswith(_BASELINE_RELATIVE_PREFIXES):
            baseline_relative[key] = value
        else:
            absolute[key] = value
    return absolute, baseline_relative


def _baseline_skipped_checks(bench, rel_thresholds, active_regressions, arm_name):
    checks = []
    failures = []
    notes = []

    gate_items = []
    for key, raw_limit in rel_thresholds.items():
        gate_key = str(key)
        gate_items.append((gate_key, raw_limit, bench._resolve_gate_spec(gate_key), False))
    for key, raw_limit in active_regressions.items():
        raw_key = str(key)
        gate_key = (
            raw_key
            if raw_key.strip().startswith(_BASELINE_RELATIVE_PREFIXES)
            else f"regression:{key}"
        )
        spec = bench._resolve_gate_spec(raw_key)
        if spec is None:
            target = bench._resolve_metric_target(raw_key)
            if target is not None:
                src, field, label, higher = target
                op = ">=" if higher else "<="
                spec = ("regression", src, field, op, f"Regression {label}")
        elif spec[0] == "absolute":
            _mode, src, field, op, label = spec
            spec = ("regression", src, field, op, f"Regression {label}")
        gate_items.append((gate_key, raw_limit, spec, True))

    for gate_key, raw_limit, spec, is_regression_arg in gate_items:
        limit = bench._finite_float(raw_limit)
        if limit is None:
            label = spec[4] if spec is not None else gate_key
            reason = f"Gate limit for {gate_key!r} must be a finite number, got {raw_limit!r}."
            checks.append({
                "gate": gate_key,
                "label": label,
                "limit": None,
                "actual": None,
                "passed": False,
                "reason": reason,
            })
            failures.append(reason)
            continue
        if spec is None:
            reason = f"Unknown gate threshold key: {gate_key!r}"
            checks.append({
                "gate": gate_key,
                "label": gate_key,
                "limit": limit,
                "actual": None,
                "passed": False,
                "reason": reason,
            })
            failures.append(reason)
            continue
        mode, _source, _field, op, label = spec
        if mode == "regression" and limit < 0.0:
            reason = (
                f"Regression gate limit for {gate_key!r} must be >= 0 "
                f"(got {limit!r}); use max_delta: or min_delta: for signed deltas."
            )
            checks.append({
                "gate": gate_key,
                "label": label,
                "op": op,
                "limit": limit,
                "actual": None,
                "passed": False,
                "reason": reason,
            })
            failures.append(reason)
            continue
        kind = "regression gate" if is_regression_arg else "gate"
        reason = f"Baseline-relative {kind} {gate_key!r} is skipped on baseline arm {arm_name!r}."
        checks.append({
            "gate": gate_key,
            "label": label,
            "limit": limit,
            "actual": None,
            "passed": True,
            "skipped": True,
            "reason": reason,
        })
        notes.append(reason)
    return checks, failures, notes


def _evaluate_arm(seq_folder, default_folder, evaluate, plugins):
    if evaluate is not None:
        target = seq_folder or default_folder
        if plugins:
            return evaluate(target, plugins=plugins)
        return evaluate(target)
    if seq_folder is None:
        return None
    bench = _load_benchmark_module()
    if bench is None:
        return None
    return bench.evaluate_sequence(seq_folder, plugins=plugins)


def run(spec, graph, scenario, out, output_root, server, cap, arms=None,
        render=render_scene.render, probe=probe, compose=compose, build_master=build_master,
        evaluate=None, measure=True, plugins=None, thresholds=None,
        regression_thresholds=None, baseline_arm=None, gate_scope="candidates",
        gate_arms=None, allow_missing_metrics=False):
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    scene = load_scene(spec)
    expanded = expand_arms(spec)
    summary = {"scenario": scenario, "arms": {}}
    for name, arm in expanded.items():
        if arms and name not in arms:
            continue
        records, info = [], []
        arm_sc = arm_scene(scene, arm)
        patched_graph = arm_graph(graph, arm)
        project = f"ps-{scenario}-{name}"
        try:
            for record in render(server, patched_graph, arm_sc, project, cap):
                records.append(record)
                info += record["info"]
        except SystemExit as stopped:  # render_scene stops a run that exceeds its cap
            info.append(str(stopped))
        except urllib.error.HTTPError as rejected:  # ComfyUI refused the prompt, e.g. a missing node
            info.append(f"HTTP {rejected.code}: {rejected.read().decode('utf-8', 'replace')[:500]}")
        video = full_video(output_root, records)
        if video is None and records and records[-1].get("status") == "success":
            try:
                view = build_master(server, project, arm_sc)
            except (urllib.error.URLError, OSError, ValueError):
                view = None
            if view:
                candidate = Path(output_root) / view.get("subfolder", "") / view["filename"]
                if candidate.is_file():
                    video = candidate
        copied = None
        if video is not None:
            copied = out / f"{name}.mp4"
            shutil.copyfile(video, copied)
        arm_entry = {
            "runs": [{"seconds": r["seconds"], "status": r["status"]} for r in records],
            "info": info,
            "video": str(copied) if copied else None,
            "probe": probe(copied) if copied else None,
        }
        if measure and (video is not None or (records and records[-1].get("status") == "success")):
            seq_folder = _arm_sequence_folder(output_root, project, video)
            default_folder = Path(output_root) / "h3_sequences" / project
            try:
                arm_entry["benchmark"] = _evaluate_arm(seq_folder, default_folder, evaluate, plugins)
            except (OSError, ValueError, KeyError) as exc:
                arm_entry["benchmark"] = None
                arm_entry["info"].append(f"benchmark error: {exc}")
        summary["arms"][name] = arm_entry

    arm_names = list(summary["arms"].keys())
    if baseline_arm is not None:
        resolved_baseline = baseline_arm
    elif len(arm_names) >= 2:
        resolved_baseline = "base" if "base" in summary["arms"] else arm_names[0]
    else:
        resolved_baseline = None

    done = [(name, arm["video"]) for name, arm in summary["arms"].items() if arm["video"]]
    if len(done) >= 2 and len(done) == len(summary["arms"]):
        compose([video for _, video in done], [name for name, _ in done], out / "side_by_side.mp4")
        summary["side_by_side"] = str(out / "side_by_side.mp4")

    finished_arms = [name for name, arm in summary["arms"].items() if arm.get("video") or arm.get("benchmark")]
    if measure and len(finished_arms) >= 2:
        arm_reports = {name: summary["arms"][name].get("benchmark") for name in finished_arms}
        bench = _load_benchmark_module()
        if bench is not None:
            report_md = bench.format_arms_markdown(
                arm_reports, scenario=scenario, baseline=resolved_baseline, arm_meta=summary["arms"],
            )
        else:
            report_md = _fallback_arms_markdown(arm_reports, scenario=scenario, arm_meta=summary["arms"])
        report_path = out / "report.md"
        report_path.write_text(report_md, encoding="utf-8")
        summary["report"] = str(report_path)

    active_thresholds = {k: v for k, v in (thresholds or {}).items() if v is not None}
    active_regressions = {k: v for k, v in (regression_thresholds or {}).items() if v is not None}
    gates_configured = bool(active_thresholds or active_regressions or (not measure and gate_arms))
    if gates_configured:
        if gate_arms:
            gated_arms = list(dict.fromkeys(gate_arms))
            effective_scope = "explicit"
        elif gate_scope == "all":
            gated_arms = list(arm_names)
            effective_scope = "all"
        else:
            effective_scope = "candidates"
            candidates = (
                [n for n in arm_names if n != resolved_baseline]
                if resolved_baseline is not None
                else list(arm_names)
            )
            gated_arms = candidates if candidates else list(arm_names)

        per_arm_gates = {}
        top_failures = []
        all_passed = True
        bench = None

        if not measure:
            all_passed = False
            top_failures.append(
                "Cannot evaluate configured gates when measurement is disabled (measure=False)."
            )
        else:
            bench = _load_benchmark_module()
            if bench is None:
                all_passed = False
                top_failures.append("Benchmark module is unavailable; cannot evaluate configured gates.")
            else:
                if baseline_arm is not None and baseline_arm not in summary["arms"]:
                    all_passed = False
                    top_failures.append(f"Configured baseline arm {baseline_arm!r} was not rendered.")
                baseline_report = (
                    summary["arms"][resolved_baseline].get("benchmark")
                    if resolved_baseline is not None and resolved_baseline in summary["arms"]
                    else None
                )
                if not gated_arms:
                    all_passed = False
                    top_failures.append("No gated arms were evaluated.")
                abs_thresholds, rel_thresholds = _partition_thresholds(active_thresholds)
                if (rel_thresholds or active_regressions) and gated_arms and not any(
                    n != resolved_baseline for n in gated_arms
                ):
                    all_passed = False
                    top_failures.append(
                        "Baseline-relative or regression gates require at least one non-baseline gated arm to evaluate."
                    )
                for name in gated_arms:
                    if name not in summary["arms"]:
                        per_arm_gates[name] = {
                            "passed": False,
                            "checks": [],
                            "failures": [f"Configured gated arm {name!r} was not rendered."],
                        }
                        all_passed = False
                        continue
                    arm = summary["arms"][name]
                    if arm.get("benchmark") is None:
                        per_arm_gates[name] = {
                            "passed": False,
                            "checks": [],
                            "failures": [f"Arm {name!r} has no benchmark report (render failed or benchmark error)."],
                        }
                        all_passed = False
                        continue
                    if name == resolved_baseline:
                        rel_checks, rel_failures, rel_notes = _baseline_skipped_checks(
                            bench, rel_thresholds, active_regressions, name
                        )
                        if abs_thresholds:
                            res = bench.evaluate_gates(
                                arm["benchmark"],
                                abs_thresholds,
                                baseline=None,
                                regression_thresholds=None,
                                allow_missing=allow_missing_metrics,
                            )
                            if rel_checks:
                                res["checks"] = list(res.get("checks") or []) + rel_checks
                            if rel_failures:
                                res["failures"] = list(res.get("failures") or []) + rel_failures
                                res["passed"] = False
                            if rel_notes:
                                res["notes"] = rel_notes
                        else:
                            res = {
                                "passed": not rel_failures,
                                "checks": rel_checks,
                                "failures": rel_failures,
                            }
                            if rel_notes:
                                res["notes"] = rel_notes
                    else:
                        res = bench.evaluate_gates(
                            arm["benchmark"],
                            active_thresholds,
                            baseline=baseline_report,
                            regression_thresholds=active_regressions,
                            allow_missing=allow_missing_metrics,
                        )
                    per_arm_gates[name] = res
                    if not res["passed"]:
                        all_passed = False

        sanitize = getattr(bench, "sanitize_gate_limits", None)
        if sanitize is None:
            try:
                from h3_continuity.benchmark_gates import sanitize_gate_limits as sanitize
            except ImportError:
                sanitize = None
        gates_payload = {
            "passed": all_passed,
            "baseline_arm": resolved_baseline,
            "gate_scope": effective_scope,
            "gated_arms": gated_arms,
            "thresholds": sanitize(active_thresholds) if sanitize is not None else active_thresholds,
            "arms": per_arm_gates,
        }
        if active_regressions:
            gates_payload["regression_thresholds"] = (
                sanitize(active_regressions) if sanitize is not None else active_regressions
            )
        if top_failures:
            gates_payload["failures"] = top_failures
        summary["gates"] = gates_payload

    (out / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    return summary


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--spec", required=True)
    parser.add_argument("--graph", default=str(DEFAULT_GRAPH),
                        help="ComfyUI API prompt graph; defaults to the canonical H3 smoke graph")
    parser.add_argument("--server", default="http://127.0.0.1:8188")
    comfy = os.environ.get("COMFY_ROOT")
    parser.add_argument("--output", default=comfy and str(Path(comfy) / "output"),
                        help="ComfyUI's output folder; defaults to $COMFY_ROOT/output")
    parser.add_argument("--out")
    parser.add_argument("--cap", type=float, default=600)
    parser.add_argument("--arm", action="append", help="render only these arms")
    parser.add_argument("--baseline-arm", default=None,
                        help="designate baseline arm for comparison and candidate-scoped gating")
    parser.add_argument("--gate-scope", choices=("candidates", "all"), default="candidates",
                        help="apply gates to candidate arms only (default) or all arms")
    parser.add_argument("--gate-arm", action="append",
                        help="explicit arm name(s) to gate (overrides --gate-scope)")
    parser.add_argument("--check-weights", action="store_true",
                        help="Validate referenced .safetensors weights against manifest and configs/training/ then exit")
    parser.add_argument("--external-dir", default=None,
                        help="Optional local directory containing external .safetensors weights to verify")
    parser.add_argument("--allow-unpublished-external", action="store_true",
                        help="Allow unpublished external weights without local files (for metadata-only CI checks)")
    parser.add_argument("--no-measure", action="store_true", help="skip temporal stability benchmarking and report.md")
    parser.add_argument("--plugin", action="append", help="optional benchmark metric plugin(s): ssim, lpips, face_similarity, all")
    from h3_continuity import benchmark_gates

    benchmark_gates.add_gate_arguments(parser)
    args = parser.parse_args(argv)
    try:
        thresholds, regression_thresholds, allow_missing = benchmark_gates.parse_gate_arguments(args)
    except ValueError as exc:
        parser.error(str(exc))
    has_thresholds = any(v is not None for v in (thresholds or {}).values())
    has_regressions = any(v is not None for v in (regression_thresholds or {}).values())
    if args.no_measure and (has_thresholds or has_regressions or args.gate_arm):
        parser.error("--no-measure cannot be combined with gate thresholds, regression gates, or --gate-arm")
    spec_path = Path(args.spec)
    spec = json.loads(spec_path.read_text(encoding="utf-8"))
    weight_report = validate_spec_weights(
        spec,
        external_dir=args.external_dir,
        allow_unpublished=args.allow_unpublished_external,
        arms=args.arm,
    )
    if args.check_weights:
        print(json.dumps({"spec": str(spec_path), **weight_report}, indent=2))
        return 0 if weight_report["ok"] else 1
    if not weight_report["ok"]:
        print(json.dumps({"spec": str(spec_path), **weight_report}, indent=2), file=sys.stderr)
        return 1
    if not args.graph:
        parser.error("--graph is required unless --check-weights is set")
    if not args.output:
        parser.error("--output (or COMFY_ROOT) is required unless --check-weights is set")
    scenario = spec_path.stem.split("_")[0]
    graph = json.loads(Path(args.graph).read_text(encoding="utf-8"))
    out = args.out or ROOT / ".tmp" / "smoke" / spec_path.stem
    summary = run(
        spec, graph, scenario, out, args.output, args.server, args.cap, args.arm,
        measure=not args.no_measure, plugins=args.plugin, thresholds=thresholds,
        regression_thresholds=regression_thresholds, baseline_arm=args.baseline_arm,
        gate_scope=args.gate_scope, gate_arms=args.gate_arm,
        allow_missing_metrics=allow_missing,
    )
    print(json.dumps(summary, indent=2))
    if summary.get("gates") and not summary["gates"]["passed"]:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
