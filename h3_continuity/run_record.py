"""What a run was made with, read from the prompt ComfyUI ran: the workflow goes into the take's video, where
ComfyUI reads it when the file is dropped on the canvas, and the models and LoRAs stay with the take for its row."""
import logging
import math
import re
from collections import namedtuple

from . import continuity_resolution

_log = logging.getLogger(__name__)

# metadata: the tags for the video file, or None. generation: {"models", "loras"}, or None when the prompt is unknown.
Run = namedtuple("Run", "metadata generation")

MODEL_INPUTS = ("unet_name", "ckpt_name")
_MODEL_INPUT_FOLDERS = {
    "unet_name": ("diffusion_models", "unet"),
    "ckpt_name": ("checkpoints",),
}
_CLIP_INPUT = re.compile(r"clip_name(?:_?\d+)?")
# lora_name on the core loaders; lora_name_2 or lora_2 on the loaders that stack several.
_LORA_INPUT = re.compile(r"lora(?:_name)?(_?\d+)?")
_STRENGTH_INPUTS = ("strength_model", "strength", "model_weight", "lora_wt")
_LORA_EXPLICIT_NAME_KEYS = ("lora", "lora_name")
_LORA_NAME_KEYS = ("lora", "lora_name", "name")
_LORA_SWITCH_KEYS = ("active", "on", "enabled")
_NUMBER = r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)"
_INLINE_LORA = re.compile(rf"<lora:([^:<>]+):\s*({_NUMBER})\s*(?::\s*{_NUMBER}\s*)?>", re.IGNORECASE)


def _weight_fingerprint(filename, folders):
    try:
        from . import disk_cache
    except ImportError:
        return None
    return disk_cache.weight_fingerprint(filename, folders)


def _weight_fingerprint_for_path(path):
    try:
        from . import disk_cache
    except ImportError:
        return continuity_resolution.weight_fingerprint_for_path(path)
    return disk_cache.weight_fingerprint_for_path(path)


def of(node, segment=None):
    """The `Run` of the H3 Save Segment `node` that is executing, for `segment`."""
    hidden = getattr(node, "hidden", None)
    prompt = getattr(hidden, "prompt", None)
    prompt = prompt if isinstance(prompt, dict) else None
    info = getattr(hidden, "extra_pnginfo", None)
    metadata = None
    if not _metadata_disabled():
        found = {}
        if isinstance(info, dict) and info.get("workflow") is not None:
            found["workflow"] = info["workflow"]
        if prompt is not None:
            found["prompt"] = prompt
        metadata = found or None
    continues = getattr(segment, "carried_video", None) is not None
    lora_overrides = getattr(segment, "lora_overrides", None)
    if segment is None:
        protection_active = None
    else:
        seg_timeline = getattr(segment, "timeline", None)
        protection_active = bool(
            getattr(segment, "protection_receipt", None) is not None
            or (isinstance(seg_timeline, dict) and isinstance(seg_timeline.get("degradation_protection"), dict))
        )
    return Run(
        metadata,
        None if prompt is None else generation(
            prompt,
            getattr(hidden, "unique_id", None),
            continues,
            lora_overrides=lora_overrides,
            protection_active=protection_active,
        ),
    )


def _metadata_disabled():
    """Whether ComfyUI was started with --disable-metadata."""
    try:
        from comfy.cli_args import args
    except ImportError:
        return False
    return bool(getattr(args, "disable_metadata", False))


def _record_fingerprint(fingerprints, filename, folders):
    if filename in fingerprints:
        return
    fp = _weight_fingerprint(filename, folders)
    if fp is not None:
        fingerprints[filename] = fp


def _record_path_fingerprint(fingerprints, name, path):
    if name in fingerprints:
        return
    fp = _weight_fingerprint_for_path(path)
    if fp is not None:
        fingerprints[name] = fp


def generation(prompt, node_id=None, continues=False, lora_overrides=None, protection_active=None):
    """{"models": [name], "loras": [{"name", "strength"?}], ...}: what the nodes that node `node_id` of `prompt` reads
    from loaded, from the farthest loader to the nearest. A LoRA switched off or at strength 0 is left out, and so is
    the model H3 Continuation Model / H3 Clip LoRA Router did not pass on: `continues` says whether this run continued
    the clip before. Active per-clip `lora_overrides` are appended in order. When `protection_active` is `False`,
    bundled `seam_adapter` provenance from `H3C_ContinuityProtection` is skipped because protection passed through.
    Without `node_id` every node of the prompt counts. Optional keys `vaes`, `clips`, `weight_dtypes`,
    `bundled_weights`, and `fingerprints` are included only when present or resolved."""
    models, loras, vaes, clips, weight_dtypes, bundled_weights = [], [], [], [], [], []
    fingerprints = {}
    upstream = _upstream(prompt, node_id, continues)
    has_lora_router = any(node.get("class_type") == "H3C_ClipLoraRouter" for node in upstream)
    has_clip_lora_applier = any(
        node.get("class_type") in ("H3C_Timeline", "H3C_ClipLoraRouter")
        and _is_link((node.get("inputs") or {}).get("clip"))
        for node in upstream
    )
    for node in reversed(upstream):
        inputs = node.get("inputs")
        if not isinstance(inputs, dict):
            continue
        for name in MODEL_INPUTS:
            val = inputs.get(name)
            if isinstance(val, str):
                if val not in models:
                    models.append(val)
                _record_fingerprint(fingerprints, val, _MODEL_INPUT_FOLDERS[name])
        vae_name = inputs.get("vae_name")
        if isinstance(vae_name, str) and vae_name not in ("", "None"):
            if vae_name not in vaes:
                vaes.append(vae_name)
            _record_fingerprint(fingerprints, vae_name, ("vae",))
        for key in sorted(inputs):
            if _CLIP_INPUT.fullmatch(key):
                clip_name = inputs[key]
                if isinstance(clip_name, str) and clip_name not in ("", "None"):
                    if clip_name not in clips:
                        clips.append(clip_name)
                    _record_fingerprint(fingerprints, clip_name, ("text_encoders", "clip"))
        weight_dtype = inputs.get("weight_dtype")
        if isinstance(weight_dtype, str) and weight_dtype not in ("", "None") and weight_dtype not in weight_dtypes:
            weight_dtypes.append(weight_dtype)
        for lora in _loras(inputs, node.get("class_type")):
            if lora not in loras:
                loras.append(lora)
            _record_fingerprint(fingerprints, lora["name"], ("loras",))
        for bw in continuity_resolution.resolve_node_bundled_weights(
            node.get("class_type"), inputs, continues=continues
        ):
            if (
                bw.kind == "seam_adapter"
                and node.get("class_type") == "H3C_ContinuityProtection"
                and protection_active is False
            ):
                continue
            entry = bw.run_record_entry()
            if entry is None:
                continue
            spec = continuity_resolution.BUNDLED_WEIGHT_SPECS.get(bw.kind)
            bucket = bw.provenance_bucket or (spec.provenance_bucket if spec is not None else "bundled_weights")
            if bucket == "loras":
                if entry not in loras:
                    loras.append(entry)
            else:
                if entry not in bundled_weights:
                    bundled_weights.append(entry)
            _record_path_fingerprint(fingerprints, bw.name, bw.path)
    active_overrides = continuity_resolution.normalize_lora_overrides(lora_overrides)
    if active_overrides:
        skipped_model = 0
        for override in active_overrides:
            if not has_lora_router and override.strength_model is not None and override.strength_model != 0.0:
                skipped_model += 1
            entry = override.run_record_entry(
                include_model=has_lora_router,
                include_clip=has_clip_lora_applier,
            )
            if entry is not None:
                if entry not in loras:
                    loras.append(entry)
                _record_fingerprint(fingerprints, override.name, ("loras",))
        if skipped_model:
            _log.warning(
                "Skipping model weights for %d active per-clip LoRA override(s) in take metadata because no H3C_ClipLoraRouter ran upstream of node %s.",
                skipped_model,
                node_id,
            )
    result = {"models": models, "loras": loras}
    if vaes:
        result["vaes"] = vaes
    if clips:
        result["clips"] = clips
    if weight_dtypes:
        result["weight_dtypes"] = weight_dtypes
    if bundled_weights:
        result["bundled_weights"] = bundled_weights
    if fingerprints:
        result["fingerprints"] = fingerprints
    return result


def _is_link(value):
    return continuity_resolution.is_link(value)


def _upstream(prompt, node_id, continues):
    """The nodes node `node_id` reads from, itself included, nearest first; every node when it isn't in `prompt`."""
    if node_id is None or str(node_id) not in prompt:
        return [node for node in prompt.values() if isinstance(node, dict)]
    seen, found, queue = set(), [], [str(node_id)]
    while queue:
        current = queue.pop(0)
        node = prompt.get(current)
        if current in seen or not isinstance(node, dict):
            continue
        seen.add(current)
        found.append(node)
        inputs = node.get("inputs") if isinstance(node.get("inputs"), dict) else {}
        unused = continuity_resolution.inactive_model_input(node.get("class_type"), inputs, continues)
        queue.extend(str(value[0]) for name, value in inputs.items() if name != unused and _is_link(value))
    return found


def _is_lora_node(class_type):
    return isinstance(class_type, str) and "lora" in class_type.lower()


def _is_lora_input(name):
    return isinstance(name, str) and "lora" in name.lower()


def _loras(inputs, class_type=None):
    is_lora_node = _is_lora_node(class_type)
    has_lora_list = any(
        _is_lora_input(name) and _unwrap_list(value) is not None
        for name, value in inputs.items()
    )
    for name, value in inputs.items():
        if _is_link(value):
            continue
        is_lora_input = _is_lora_input(name)
        if isinstance(value, dict):
            if isinstance(value.get("__value__"), (list, tuple)):
                if is_lora_input or is_lora_node:
                    yield from _lora_list(value["__value__"], allow_generic_name=is_lora_input)
            elif isinstance(value.get("lora"), str) or isinstance(value.get("lora_name"), str):
                # a row of a loader that lists its LoRAs, each with its own switch
                found = _lora_row(value, allow_generic_name=False)
                if found is not None:
                    yield found
            elif is_lora_input:
                found = _lora_row(value, allow_generic_name=True)
                if found is not None:
                    yield found
        elif isinstance(value, (list, tuple)):
            if is_lora_input or is_lora_node:
                yield from _lora_list(value, allow_generic_name=is_lora_input)
        elif isinstance(value, str):
            match = _LORA_INPUT.fullmatch(name)
            if match:
                suffix = match.group(1) or ""
                strength = next((inputs[key + suffix] for key in _STRENGTH_INPUTS if key + suffix in inputs), None)
                found = None if inputs.get("switch" + suffix) == "Off" else _lora(value, strength)
                if found is not None:
                    yield found
            elif not has_lora_list and (is_lora_node or is_lora_input):
                yield from _inline_loras(value)


def _unwrap_list(value):
    if isinstance(value, dict) and isinstance(value.get("__value__"), (list, tuple)):
        return value["__value__"]
    if isinstance(value, (list, tuple)) and not _is_link(value):
        return value
    return None


def _lora_row(row, allow_generic_name=False):
    if any(not row.get(flag, True) or row.get(flag) == "Off" for flag in _LORA_SWITCH_KEYS):
        return None
    keys = _LORA_NAME_KEYS if allow_generic_name else _LORA_EXPLICIT_NAME_KEYS
    name = next((row[key] for key in keys if isinstance(row.get(key), str)), None)
    if name is None:
        return None
    strength = next((row[key] for key in _STRENGTH_INPUTS if key in row), None)
    return _lora(name, strength)


def _lora_list(value, allow_generic_name=False):
    if isinstance(value, dict):
        if isinstance(value.get("__value__"), (list, tuple)):
            yield from _lora_list(value["__value__"], allow_generic_name=allow_generic_name)
        else:
            found = _lora_row(value, allow_generic_name=allow_generic_name)
            if found is not None:
                yield found
        return
    if not isinstance(value, (list, tuple)):
        return
    if len(value) >= 2 and isinstance(value[0], str) and _number(value[1]) is not None:
        found = _lora(value[0], value[1])
        if found is not None:
            yield found
        return
    for item in value:
        yield from _lora_list(item, allow_generic_name=allow_generic_name)


def _inline_loras(text):
    for match in _INLINE_LORA.finditer(text):
        found = _lora(match.group(1), match.group(2))
        if found is not None:
            yield found


def _number(value):
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return value if math.isfinite(value) else None
    if isinstance(value, str):
        try:
            parsed = float(value)
        except ValueError:
            return None
        return parsed if math.isfinite(parsed) else None
    return None


def _lora(name, strength):
    if not isinstance(name, str):
        return None
    name = name.strip()
    if name in ("", "None"):
        return None
    value = _number(strength)
    if value is None:
        return {"name": name}  # a strength that comes from another node isn't in the prompt
    return {"name": name, "strength": value} if value else None
