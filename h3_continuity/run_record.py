"""What a run was made with, read from the prompt ComfyUI ran: the workflow goes into the take's video, where
ComfyUI reads it when the file is dropped on the canvas, and the models and LoRAs stay with the take for its row."""
import re
from collections import namedtuple

# metadata: the tags for the video file, or None. generation: {"models", "loras"}, or None when the prompt is unknown.
Run = namedtuple("Run", "metadata generation")

MODEL_INPUTS = ("unet_name", "ckpt_name")
# lora_name on the core loaders; lora_name_2 or lora_2 on the loaders that stack several.
_LORA_INPUT = re.compile(r"lora(?:_name)?(_?\d+)?")
_STRENGTH_INPUTS = ("strength_model", "strength", "model_weight", "lora_wt")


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
    return Run(metadata, None if prompt is None else generation(prompt, getattr(hidden, "unique_id", None), continues))


def _metadata_disabled():
    """Whether ComfyUI was started with --disable-metadata."""
    try:
        from comfy.cli_args import args
    except ImportError:
        return False
    return bool(getattr(args, "disable_metadata", False))


def generation(prompt, node_id=None, continues=False):
    """{"models": [name], "loras": [{"name", "strength"?}]}: what the nodes that node `node_id` of `prompt` reads from
    loaded, from the farthest loader to the nearest. A LoRA switched off or at strength 0 is left out, and so is the
    model H3 Continuation Model did not pass on: `continues` says whether this run continued the clip before. Without
    `node_id` every node of the prompt counts."""
    models, loras = [], []
    for node in reversed(_upstream(prompt, node_id, continues)):
        inputs = node.get("inputs")
        if not isinstance(inputs, dict):
            continue
        for name in MODEL_INPUTS:
            if isinstance(inputs.get(name), str) and inputs[name] not in models:
                models.append(inputs[name])
        for lora in _loras(inputs):
            if lora not in loras:
                loras.append(lora)
    return {"models": models, "loras": loras}


def _is_link(value):
    return (isinstance(value, (list, tuple)) and len(value) == 2 and isinstance(value[0], (str, int))
            and not isinstance(value[0], bool) and isinstance(value[1], int))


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
        unused = None
        if node.get("class_type") == "H3C_ContinuationModel":
            unused = "model" if continues and _is_link(inputs.get("continuation_model")) else "continuation_model"
        queue.extend(str(value[0]) for name, value in inputs.items() if name != unused and _is_link(value))
    return found


def _loras(inputs):
    for name, value in inputs.items():
        if isinstance(value, dict) and isinstance(value.get("lora"), str):
            # a row of a loader that lists its LoRAs, each with its own switch
            found = _lora(value["lora"], value.get("strength")) if value.get("on", True) else None
        elif isinstance(value, str) and _LORA_INPUT.fullmatch(name):
            suffix = _LORA_INPUT.fullmatch(name).group(1) or ""
            strength = next((inputs[key + suffix] for key in _STRENGTH_INPUTS if key + suffix in inputs), None)
            found = None if inputs.get("switch" + suffix) == "Off" else _lora(value, strength)
        else:
            continue
        if found is not None:
            yield found


def _lora(name, strength):
    if name in ("", "None"):
        return None
    if isinstance(strength, bool) or not isinstance(strength, (int, float)):
        return {"name": name}  # a strength that comes from another node isn't in the prompt
    return {"name": name, "strength": strength} if strength else None
