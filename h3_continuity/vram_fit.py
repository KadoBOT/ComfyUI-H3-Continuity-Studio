"""GPU headroom telemetry and prompt-graph VRAM estimator for local AI retention."""

from dataclasses import dataclass
import json
import logging
import math
import os
import re

from . import continuity_resolution

_log = logging.getLogger(__name__)

GIB = 1024 ** 3
_DEFAULT_FREE_VRAM_BYTES = 16 * GIB
IMAGE_SAFETY_MARGIN_BYTES = 4 * GIB
VIDEO_SAFETY_MARGIN_BYTES = 6 * GIB
DEFAULT_MIN_INFERENCE_BYTES = int(1.5 * GIB)
_DEFAULT_MIN_INFERENCE_BYTES = DEFAULT_MIN_INFERENCE_BYTES

INTERNAL_CONTROL_TYPES = frozenset({"H3C_StoryTurn", "H3C_ReleaseLocalAI"})

VIDEO_CLASS_TYPES = frozenset({
    "H3C_Timeline",
    "H3C_Sequence",
    "H3C_Continue",
    "H3C_ContinuationModel",
    "H3C_ClipLoraRouter",
    "H3C_LearnedContinuity",
    "H3C_SeamLatentPolish",
    "H3C_SceneMemoryLoRA",
    "H3C_ContextWindows",
    "H3C_SaveSegment",
    "MiniMaxH3ImageToVideo",
    "MiniMaxH3ReferenceToVideo",
    "MiniMaxH3AddGuide",
    "EmptyLatentVideo",
    "EmptyHunyuanLatentVideo",
    "EmptyLTXVLatentVideo",
    "EmptyMochiLatentVideo",
    "LTXVImgToVideo",
    "WanImageToVideo",
    "WanFirstLastFrameToVideo",
    "SaveVideo",
    "CreateVideo",
    "VHS_VideoCombine",
})

VIDEO_SUBSTRINGS = ("latentvideo", "tovideo", "video2video", "i2v", "t2v", "v2v")

CPU_DATA_LOADERS = frozenset({
    "LoadImage",
    "LoadImageMask",
    "LoadAudio",
    "LoadVideo",
    "VHS_LoadVideo",
    "H3C_StillImageSource",
    "H3C_ChunkMediaSource",
})

CUSTOM_UNKNOWN_SUBSTRINGS = (
    "gguf",
    "nf4",
    "nunchaku",
    "bnb",
    "bitsandbytes",
    "tensorrt",
    "diffusers",
    "pulid",
    "instantid",
    "ipadapter",
)

_QUANT_UNET_SUBSTRINGS = ("int4", "w4a8", "gptq", "awq", "nvfp4")

_KNOWN_LOADERS = frozenset({
    "UNETLoader",
    "CheckpointLoaderSimple",
    "CheckpointLoader",
    "CLIPLoader",
    "DualCLIPLoader",
    "TripleCLIPLoader",
    "QuadrupleCLIPLoader",
    "VAELoader",
    "LoraLoader",
    "LoraLoaderModelOnly",
    "ControlNetLoader",
    "CLIPVisionLoader",
    "UpscaleModelLoader",
    "H3C_PH3ImageStill",
    "H3C_MiniMaxH3ImageStill",
    "H3C_ClipLoraRouter",
    "H3C_ContinuationModel",
    "H3C_LearnedContinuity",
    "H3C_SeamLatentPolish",
    "H3C_SceneMemoryLoRA",
})

_GPU_EXPLICIT_TYPES = _KNOWN_LOADERS | frozenset({
    "H3C_Timeline",
    "H3C_TimelineImage",
    "H3C_StillConditioning",
    "H3C_Sequence",
    "H3C_Continue",
    "H3C_ContinuationModel",
    "H3C_ContextWindows",
    "KSampler",
    "KSamplerAdvanced",
    "SamplerCustom",
    "SamplerCustomAdvanced",
    "VAEDecode",
    "VAEEncode",
    "VAEDecodeTiled",
    "VAEEncodeTiled",
    "CLIPTextEncode",
    "TextGenerate",
    "TextGenerateV2",
    "PH3ImageConditioning",
    "MiniMaxH3ImageConditioning",
    "MiniMaxH3ImageToVideo",
    "MiniMaxH3ReferenceToVideo",
    "MiniMaxH3AddGuide",
    "EmptyLatentVideo",
    "EmptyHunyuanLatentVideo",
    "EmptyLTXVLatentVideo",
    "EmptyMochiLatentVideo",
    "LTXVImgToVideo",
    "WanImageToVideo",
    "WanFirstLastFrameToVideo",
})

_GPU_SUBSTRINGS = (
    "loader",
    "sampler",
    "vae",
    "clip",
    "unet",
    "checkpoint",
    "lora",
    "controlnet",
    "upscale",
    "ipadapter",
    "textgenerate",
    "conditioning",
    "model",
) + CUSTOM_UNKNOWN_SUBSTRINGS

_CLIP_MULTI_KEYS = {
    "DualCLIPLoader": ("clip_name1", "clip_name2"),
    "TripleCLIPLoader": ("clip_name1", "clip_name2", "clip_name3"),
    "QuadrupleCLIPLoader": ("clip_name1", "clip_name2", "clip_name3", "clip_name4"),
}


@dataclass(frozen=True)
class PromptVramEstimate:
    needs_gpu: bool
    is_video: bool
    peak_stage_bytes: int
    unknown: bool
    reason: str


def _is_link(value) -> bool:
    return (
        isinstance(value, (list, tuple))
        and len(value) == 2
        and isinstance(value[0], str)
        and isinstance(value[1], int)
        and not isinstance(value[1], bool)
    )


def _is_zero(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and value == 0


def _default_cuda_index() -> int:
    try:
        import torch

        if torch.cuda.is_available():
            idx = torch.cuda.current_device()
            if isinstance(idx, int) and not isinstance(idx, bool) and idx >= 0:
                return idx
    except (ImportError, RuntimeError, AttributeError, AssertionError, TypeError, ValueError):
        pass
    return 0


def normalize_device(dev):
    """Normalize device strings and unindexed CUDA devices to a concrete device object."""
    if dev is None:
        return None
    if isinstance(dev, str):
        try:
            import torch

            dev = torch.device(dev)
        except (ImportError, RuntimeError, TypeError, ValueError):
            return None
    dev_type = getattr(dev, "type", None)
    if not isinstance(dev_type, str):
        return dev
    if dev_type == "cuda" and getattr(dev, "index", None) is None:
        try:
            import torch

            return torch.device("cuda", _default_cuda_index())
        except (ImportError, RuntimeError, TypeError, ValueError):
            return dev
    return dev


def normalize_device_key(dev) -> tuple[str, int | None] | None:
    """Return a canonical `(type, index)` key for device comparisons (unindexed `cuda` -> current CUDA device or 0)."""
    norm = normalize_device(dev)
    dev_type = getattr(norm, "type", None)
    if not isinstance(dev_type, str):
        return None
    dev_index = getattr(norm, "index", None)
    if dev_type == "cuda" and dev_index is None:
        dev_index = _default_cuda_index()
    return (dev_type, dev_index)


def devices_match(dev_a, dev_b) -> bool:
    """Compare two devices after normalizing strings and unindexed CUDA devices."""
    if dev_a is None or dev_b is None:
        return True
    key_a = normalize_device_key(dev_a)
    key_b = normalize_device_key(dev_b)
    if key_a is not None and key_b is not None:
        return key_a == key_b
    return dev_a == dev_b


def _resolve_gpu_device(model_management, dev=None):
    if model_management.cpu_mode() or model_management.mps_mode():
        return None
    raw_target = model_management.get_torch_device() if dev is None else dev
    target = normalize_device(raw_target)
    if getattr(target, "type", None) in (None, "cpu", "mps"):
        return None
    return target


def _comfy_reclaimable_bytes(dev, *, raise_on_error: bool = False) -> int:
    reclaimable = 0
    dev = normalize_device(dev)
    try:
        import comfy.memory_management as memory_management

        if getattr(memory_management, "aimdo_enabled", False):
            import comfy_aimdo.model_vbar as model_vbar

            dev_key = normalize_device_key(dev)
            aimdo_dev = dev_key[1] if dev_key is not None and dev_key[0] == "cuda" else None
            reclaimable += max(0, int(model_vbar.vbars_analyze(aimdo_dev) or 0))
    except (ImportError, AttributeError, RuntimeError, TypeError, ValueError, OSError) as exc:
        if raise_on_error:
            raise
        _log.debug("[H3C VRAM] Aimdo VBAR probe failed: %s", exc)

    try:
        import comfy.model_management as model_management

        for lm in list(getattr(model_management, "current_loaded_models", None) or ()):
            lm_dev = getattr(lm, "device", None)
            if dev is not None and lm_dev is not None and not devices_match(dev, lm_dev):
                continue
            patcher = getattr(lm, "model", None)
            if patcher is None:
                continue
            is_dyn = getattr(patcher, "is_dynamic", None)
            if callable(is_dyn) and is_dyn():
                continue
            reclaimable += max(0, int(lm.model_loaded_memory() or 0))
    except (ImportError, AttributeError, RuntimeError, TypeError, ValueError, OSError) as exc:
        if raise_on_error:
            raise
        _log.debug("[H3C VRAM] ComfyUI current_loaded_models probe failed: %s", exc)

    return reclaimable


def effective_free_vram(dev=None) -> tuple[int, int] | None:
    """Return (effective_free_bytes, total_bytes) usable by ComfyUI, or None on CPU/MPS/error."""
    try:
        import comfy.model_management as model_management

        target = _resolve_gpu_device(model_management, dev)
        if target is None:
            return None
        total = int(model_management.get_total_memory(target))
        if total <= 0:
            return None
        comfy_free = int(model_management.get_free_memory(target))
        reclaimable = _comfy_reclaimable_bytes(target)
        return (min(total, max(0, comfy_free + reclaimable)), total)
    except (ImportError, AttributeError, RuntimeError, TypeError, ValueError, OSError) as exc:
        _log.warning("[H3C VRAM] Failed to query effective free VRAM: %s", exc)
        return None


def _coerce_nonneg_bytes(value) -> int | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if not math.isfinite(value):
        return None
    try:
        num = int(value)
    except (ValueError, OverflowError):
        return None
    return num if num >= 0 else None


def _coerce_positive_bytes(value) -> int | None:
    num = _coerce_nonneg_bytes(value)
    return num if num is not None and num > 0 else None


def vae_vram_deduction_bytes(vae, device) -> int:
    """Return `(vae_in_reclaimable + vae_still_to_load)` bytes to deduct from `effective_free_vram`.

    - `vae_in_reclaimable`: bytes of `vae.patcher` that `_comfy_reclaimable_bytes` actually added
      (`lm.model_loaded_memory()` on `device` when not `is_dynamic()`, or `loaded_size()` when Aimdo VBARs
      are enabled for a dynamic patcher). Untracked or non-Aimdo `is_dynamic()` patchers are excluded by
      `_comfy_reclaimable_bytes`, so they contribute 0 and are not double-subtracted.
    - `vae_still_to_load`: `max(0, model_size - loaded_size)` for VAE weights not yet resident on `device`
      that `load_models_gpu` will allocate in addition to encode/decode activations.
    """
    patcher = getattr(vae, "patcher", None)
    if patcher is None:
        return 0

    try:
        import comfy.model_management as model_management
    except ImportError:
        model_management = None

    if device is None:
        if model_management is not None:
            try:
                device = _resolve_gpu_device(model_management, None)
            except Exception:
                device = None
    else:
        device = normalize_device(device)

    is_dynamic = False
    is_dyn_fn = getattr(patcher, "is_dynamic", None)
    if callable(is_dyn_fn):
        try:
            is_dynamic = bool(is_dyn_fn())
        except Exception:
            is_dynamic = False

    aimdo_enabled = False
    if is_dynamic:
        try:
            import comfy.memory_management as memory_management

            aimdo_enabled = bool(getattr(memory_management, "aimdo_enabled", False))
        except Exception:
            aimdo_enabled = False

    clm_loaded = 0
    if model_management is not None:
        try:
            for lm in list(getattr(model_management, "current_loaded_models", None) or ()):
                if not devices_match(device, getattr(lm, "device", None)):
                    continue
                if getattr(lm, "model", None) is not patcher:
                    continue
                mem = _coerce_positive_bytes(lm.model_loaded_memory())
                if mem is not None:
                    clm_loaded += mem
        except Exception:
            clm_loaded = 0

    loaded_on_device: int | None = None
    loaded_size_fn = getattr(patcher, "loaded_size", None)
    if callable(loaded_size_fn):
        if devices_match(device, getattr(patcher, "load_device", None)):
            try:
                loaded_on_device = _coerce_nonneg_bytes(loaded_size_fn())
            except Exception:
                loaded_on_device = None
        else:
            loaded_on_device = 0

    effective_loaded = loaded_on_device if loaded_on_device is not None else clm_loaded

    if not is_dynamic:
        vae_in_reclaimable = clm_loaded
    elif aimdo_enabled:
        vae_in_reclaimable = effective_loaded
    else:
        vae_in_reclaimable = 0

    model_size = 0
    model_size_fn = getattr(patcher, "model_size", None)
    if callable(model_size_fn):
        try:
            ms = _coerce_positive_bytes(model_size_fn())
            if ms is not None:
                model_size = ms
        except Exception:
            model_size = 0

    vae_still_to_load = max(0, model_size - effective_loaded)
    return vae_in_reclaimable + vae_still_to_load


def vae_free_vram_bytes(
    device,
    *,
    vae=None,
    default_bytes: int = _DEFAULT_FREE_VRAM_BYTES,
) -> int:
    """Query reclaimable-aware free VRAM in bytes, reserving VAE weight headroom and falling back cleanly."""
    try:
        eff_info = effective_free_vram(device)
    except Exception:
        eff_info = None
    if isinstance(eff_info, (tuple, list)) and len(eff_info) >= 1:
        eff_bytes = _coerce_positive_bytes(eff_info[0])
        if eff_bytes is not None:
            vae_deduction = vae_vram_deduction_bytes(vae, device) if vae is not None else 0
            return max(1, eff_bytes - vae_deduction)

    try:
        import comfy.model_management as model_management
    except ImportError:
        return default_bytes
    get_free_memory = getattr(model_management, "get_free_memory", None)
    if not callable(get_free_memory):
        return default_bytes
    try:
        free = get_free_memory(device)
    except Exception:
        return default_bytes
    free_bytes = _coerce_positive_bytes(free)
    return free_bytes if free_bytes is not None else default_bytes


def raw_free_vram(dev=None) -> int | None:
    """Return true driver-level free VRAM allocatable by external processes, or None."""
    try:
        import torch
        import comfy.model_management as model_management

        target = _resolve_gpu_device(model_management, dev)
        if target is None:
            return None
        dev_type = getattr(target, "type", None)
        if dev_type == "cuda":
            return max(0, int(torch.cuda.mem_get_info(target)[0]))
        if model_management.is_ascend_npu():
            return max(0, int(torch.npu.mem_get_info(target)[0]))
        if model_management.is_mlu():
            return max(0, int(torch.mlu.mem_get_info(target)[0]))
        if model_management.is_intel_xpu():
            total = int(torch.xpu.get_device_properties(target).total_memory)
            reserved = int(torch.xpu.memory_stats(target)["reserved_bytes.all.current"])
            return max(0, total - reserved)
        return None
    except (ImportError, RuntimeError, AttributeError, OSError, TypeError, ValueError, KeyError) as exc:
        _log.debug("[H3C VRAM] Failed to query raw free VRAM: %s", exc)
        return None


def comfy_has_loaded_models(dev=None) -> bool:
    """Return whether ComfyUI currently holds any Aimdo VBAR or loaded GPU model memory."""
    try:
        import comfy.model_management as model_management

        target = _resolve_gpu_device(model_management, dev)
        if target is None:
            return False
        if _comfy_reclaimable_bytes(target, raise_on_error=True) > 0:
            return True
        for lm in list(getattr(model_management, "current_loaded_models", None) or ()):
            lm_dev = getattr(lm, "device", None)
            if lm_dev is not None and not devices_match(target, lm_dev):
                continue
            if getattr(lm, "model", None) is None:
                continue
            if int(lm.model_loaded_memory() or 0) > 0:
                return True
        return False
    except (ImportError, AttributeError, RuntimeError, TypeError, ValueError, OSError) as exc:
        _log.warning("[H3C VRAM] Failed to inspect ComfyUI loaded models; assuming models are loaded: %s", exc)
        return True


def _reachable_nodes(prompt: dict, partial_execution_targets=None) -> list[dict]:
    seeds = None
    if partial_execution_targets and not isinstance(partial_execution_targets, (str, bytes)):
        seeds = [tid for tid in partial_execution_targets if isinstance(tid, str) and tid in prompt]
    else:
        try:
            import nodes

            mappings = getattr(nodes, "NODE_CLASS_MAPPINGS", None) or {}
            out_seeds = []
            for nid, node in prompt.items():
                if not isinstance(node, dict):
                    continue
                cls = mappings.get(node.get("class_type"))
                if cls is not None and getattr(cls, "OUTPUT_NODE", False) is True:
                    out_seeds.append(nid)
            if out_seeds:
                seeds = out_seeds
        except (ImportError, AttributeError, TypeError, RuntimeError) as exc:
            _log.debug("[H3C VRAM] Unable to inspect nodes.NODE_CLASS_MAPPINGS for reachability: %s", exc)

    if seeds is None:
        seeds = list(prompt.keys())

    visited = set()
    stack = list(seeds)
    result = []
    while stack:
        nid = stack.pop()
        if nid in visited:
            continue
        node = prompt.get(nid)
        if not isinstance(node, dict):
            continue
        visited.add(nid)
        result.append(node)
        inputs = node.get("inputs")
        if not isinstance(inputs, dict):
            continue
        for val in inputs.values():
            if _is_link(val):
                target_id = val[0]
                if target_id in prompt and target_id not in visited:
                    stack.append(target_id)
            elif isinstance(val, dict):
                for nested in val.values():
                    if _is_link(nested):
                        target_id = nested[0]
                        if target_id in prompt and target_id not in visited:
                            stack.append(target_id)
    return result


def _is_video_node(class_type: str) -> bool:
    if class_type in VIDEO_CLASS_TYPES:
        return True
    lower = class_type.lower()
    return any(sub in lower for sub in VIDEO_SUBSTRINGS)


def _is_gpu_node(class_type: str) -> bool:
    if class_type in CPU_DATA_LOADERS or class_type in INTERNAL_CONTROL_TYPES:
        return False
    if class_type in _GPU_EXPLICIT_TYPES:
        return True
    lower = class_type.lower()
    return any(sub in lower for sub in _GPU_SUBSTRINGS)


def _is_unknown_loader(class_type: str) -> bool:
    if class_type in _KNOWN_LOADERS or class_type in CPU_DATA_LOADERS or class_type in INTERNAL_CONTROL_TYPES:
        return False
    lower = class_type.lower()
    return "loader" in lower or any(sub in lower for sub in CUSTOM_UNKNOWN_SUBSTRINGS)


def _resolve_model_size(filename: str, folders: tuple[str, ...]) -> int | None:
    if not isinstance(filename, str) or not filename.strip():
        return None
    try:
        import folder_paths
    except ImportError as exc:
        _log.debug("[H3C VRAM] folder_paths unavailable when resolving %s: %s", filename, exc)
        return None
    for folder in folders:
        try:
            path = folder_paths.get_full_path(folder, filename)
        except (AttributeError, OSError, TypeError, ValueError, RuntimeError, KeyError) as exc:
            _log.debug("[H3C VRAM] Failed to resolve model path %s in %s: %s", filename, folder, exc)
            path = None
        if not path:
            continue
        try:
            size = os.path.getsize(path)
        except OSError:
            continue
        if size >= 0:
            return int(size)
    return None


def _resolve_filename_input(inputs: dict, key: str, folders: tuple[str, ...], class_type: str):
    """Return (size_bytes, error_reason). error_reason is None on success."""
    val = inputs.get(key)
    if isinstance(val, (list, tuple)):
        return 0, f"linked model input {class_type}.{key}"
    if not isinstance(val, str) or not val.strip():
        return 0, f"missing model input {class_type}.{key}"
    size = _resolve_model_size(val, folders)
    if size is None:
        return 0, f"unresolved model file {val}"
    return size, None


def _minimax_enhancers() -> list[str]:
    try:
        from . import minimax_image_nodes

        return list(minimax_image_nodes.enhancers() or ())
    except (ImportError, AttributeError, OSError, RuntimeError, TypeError, ValueError) as exc:
        _log.debug("[H3C VRAM] Failed to enumerate MiniMax enhancers: %s", exc)
        return []


_LORA_STACK_INPUT_RE = re.compile(r"lora(?:_name)?(_?\d+)?$")
_LORA_STACK_LINK_KEYS = ("lora_stack", "optional_lora_stack")
_LORA_MODEL_STRENGTH_KEYS = ("strength_model", "model_weight", "lora_wt", "strength", "lora_strength")
_LORA_CLIP_STRENGTH_KEYS = ("strength_clip", "clip_weight", "strengthTwo")


def _extract_lora_stack_entries(inputs: dict, class_type: str):
    """Extract static LoRA entries from a LoRA stack node's inputs.
    Returns (entries, upstream_links, error_reason, recognized_any).
    Each entry is (lora_name, strength_model, strength_clip)."""
    entries = []
    upstream_links = []
    recognized_any = False

    if inputs.get("toggle") is False or inputs.get("enabled") is False:
        return [], [], None, True

    num_loras = inputs.get("num_loras")
    if isinstance(num_loras, (list, tuple)):
        return [], [], f"linked num_loras on {class_type}", True
    max_index = int(num_loras) if isinstance(num_loras, int) and not isinstance(num_loras, bool) and num_loras >= 0 else None

    for key, val in inputs.items():
        if key in _LORA_STACK_LINK_KEYS:
            if _is_link(val):
                upstream_links.append(val)
                recognized_any = True
            elif val is not None:
                recognized_any = True
            continue

        if isinstance(val, dict) and "lora" in val:
            recognized_any = True
            if not val.get("on", True):
                continue
            lora_name = val.get("lora")
            if isinstance(lora_name, (list, tuple)):
                return [], [], f"linked lora input {class_type}.{key}", True
            if not isinstance(lora_name, str) or lora_name.strip() in ("", "None"):
                continue
            sm = val.get("strength", val.get("strength_model", 1.0))
            sc = val.get("strengthTwo", val.get("strength_clip", sm))
            if isinstance(sm, (list, tuple)) or isinstance(sc, (list, tuple)):
                return [], [], f"linked lora strength {class_type}.{key}", True
            if _is_zero(sm) and _is_zero(sc):
                continue
            entries.append((lora_name.strip(), sm, sc))
            continue

        match = _LORA_STACK_INPUT_RE.fullmatch(key)
        if not match:
            continue
        recognized_any = True
        suffix = match.group(1) or ""
        if max_index is not None and suffix:
            digits = suffix.lstrip("_")
            if digits.isdigit() and int(digits) > max_index:
                continue
        if isinstance(val, (list, tuple)):
            return [], [], f"linked lora input {class_type}.{key}", True
        if not isinstance(val, str) or val.strip() in ("", "None"):
            continue
        switch_val = inputs.get("switch" + suffix)
        if isinstance(switch_val, (list, tuple)):
            return [], [], f"linked lora switch {class_type}.switch{suffix}", True
        if switch_val in ("Off", "off", False):
            continue
        sm = next((inputs[k + suffix] for k in _LORA_MODEL_STRENGTH_KEYS if (k + suffix) in inputs), 1.0)
        sc = next((inputs[k + suffix] for k in _LORA_CLIP_STRENGTH_KEYS if (k + suffix) in inputs), 0.0)
        if isinstance(sm, (list, tuple)) or isinstance(sc, (list, tuple)):
            return [], [], f"linked lora strength {class_type}.{key}", True
        if _is_zero(sm) and _is_zero(sc):
            continue
        entries.append((val.strip(), sm, sc))

    return entries, upstream_links, None, recognized_any


def _resolve_lora_stack(prompt: dict, link_val, visited=None) -> tuple[int, str | None, set[str]]:
    """Trace an upstream LORA_STACK link chain and sum resolved models/loras file sizes.
    Returns (total_bytes, error_reason, visited_node_ids)."""
    if visited is None:
        visited = set()
    if not _is_link(link_val):
        return 0, "invalid lora_stack link", visited
    nid = link_val[0]
    if nid in visited:
        return 0, None, visited
    node = prompt.get(nid)
    if not isinstance(node, dict):
        return 0, f"missing lora_stack node {nid}", visited
    ct = node.get("class_type")
    if not isinstance(ct, str):
        return 0, f"invalid lora_stack node {nid}", visited
    lower = ct.lower()
    if any(sub in lower for sub in CUSTOM_UNKNOWN_SUBSTRINGS):
        return 0, f"unrecognized loader: {ct}", visited
    visited.add(nid)
    inputs = node.get("inputs")
    if not isinstance(inputs, dict):
        return 0, f"unresolvable lora_stack node: {ct}", visited
    entries, upstream_links, err, recognized = _extract_lora_stack_entries(inputs, ct)
    if err:
        return 0, err, visited
    if not recognized:
        return 0, f"unresolvable lora_stack node: {ct}", visited
    total = 0
    for up_link in upstream_links:
        up_bytes, up_err, _ = _resolve_lora_stack(prompt, up_link, visited)
        if up_err:
            return 0, up_err, visited
        total += up_bytes
    for lora_name, _, _ in entries:
        size = _resolve_model_size(lora_name, ("loras",))
        if size is None:
            return 0, f"unresolved lora file {lora_name}", visited
        total += size
    return total, None, visited


_SCENE_LORA_MIB = 1024 ** 2
_SCENE_LORA_TARGET_FACTORS = {
    "qkv_only": 4,
    "attn": 6,
    "attn_mlp": 14,
}
_SCENE_LORA_DEFAULT_BLOCKS = "24-44"
_SCENE_LORA_DEFAULT_RANK = 4
_SCENE_LORA_DEFAULT_SPATIAL_CROP = 24
_SCENE_LORA_HIDDEN_DIM = 3072
_SCENE_LORA_OPT_BYTES_PER_PARAM = 16  # FP32 params + grads + AdamW exp_avg + exp_avg_sq


def _parse_block_count(text) -> int | None:
    if isinstance(text, (list, tuple, set, frozenset)) and not isinstance(text, (str, bytes)):
        try:
            blocks = {int(b) for b in text}
        except (TypeError, ValueError):
            return None
        return len(blocks) if blocks and all(b >= 0 for b in blocks) else None
    if not isinstance(text, str):
        return None
    blocks: set[int] = set()
    for part in text.replace(";", ",").split(","):
        ends = [end.strip() for end in part.split("-")]
        if ends == [""]:
            continue
        if len(ends) > 2 or not all(end.isdigit() for end in ends):
            return None
        lo, hi = min(map(int, ends)), max(map(int, ends))
        blocks.update(range(lo, hi + 1))
    return len(blocks) if blocks else None


def _estimate_scene_lora_online_vram(inputs: dict) -> tuple[int, str | None]:
    """Conservatively estimate online TTT adaptation headroom for H3C_SceneMemoryLoRA when lora_path is blank."""
    for key in ("rank", "steps", "blocks", "targets", "spatial_crop"):
        val = inputs.get(key)
        if _is_link(val) or isinstance(val, (list, tuple)):
            return 0, f"linked online adaptation parameter H3C_SceneMemoryLoRA.{key}"

    raw_rank = inputs.get("rank", _SCENE_LORA_DEFAULT_RANK)
    if isinstance(raw_rank, bool) or not isinstance(raw_rank, (int, float)) or not math.isfinite(raw_rank) or int(raw_rank) <= 0:
        return 0, "invalid rank on H3C_SceneMemoryLoRA"
    rank = int(raw_rank)

    raw_blocks = inputs.get("blocks", _SCENE_LORA_DEFAULT_BLOCKS)
    n_blocks = _parse_block_count(raw_blocks)
    if n_blocks is None:
        return 0, "invalid blocks on H3C_SceneMemoryLoRA"

    raw_targets = inputs.get("targets", "attn")
    target_factor = _SCENE_LORA_TARGET_FACTORS.get(raw_targets) if isinstance(raw_targets, str) else None
    if target_factor is None:
        return 0, "invalid targets on H3C_SceneMemoryLoRA"

    raw_crop = inputs.get("spatial_crop", _SCENE_LORA_DEFAULT_SPATIAL_CROP)
    if isinstance(raw_crop, bool) or not isinstance(raw_crop, (int, float)) or not math.isfinite(raw_crop) or int(raw_crop) < 0:
        return 0, "invalid spatial_crop on H3C_SceneMemoryLoRA"
    spatial_crop = int(raw_crop)

    adapter_opt_bytes = n_blocks * target_factor * rank * _SCENE_LORA_HIDDEN_DIM * _SCENE_LORA_OPT_BYTES_PER_PARAM
    if spatial_crop == 0:
        activation_bytes = 512 * _SCENE_LORA_MIB
    else:
        scaled = int(64 * _SCENE_LORA_MIB * ((spatial_crop / 24.0) ** 2))
        activation_bytes = max(64 * _SCENE_LORA_MIB, min(512 * _SCENE_LORA_MIB, scaled))
    return int(adapter_opt_bytes + activation_bytes), None


def _resolve_registered_node_weights_vram(inputs: dict, class_type: str) -> tuple[int, int, int, str | None]:
    """Resolve active weights from ``continuity_resolution.NODE_WEIGHT_SPECS`` into ``(lora_bytes, vae_bytes, other_bytes, err)``."""
    lora_bytes = 0
    vae_bytes = 0
    other_bytes = 0
    active_weights = continuity_resolution.resolve_node_bundled_weights(
        class_type,
        inputs,
        continues=True,
        include_invalid=True,
    )
    for bw in active_weights:
        if bw.invalid_input is not None:
            return 0, 0, 0, f"invalid {bw.invalid_input} on {class_type}"
        if bw.path_is_link:
            return 0, 0, 0, f"linked weight input on {class_type}"
        if bw.online_adaptation:
            online_bytes, online_err = _estimate_scene_lora_online_vram(inputs)
            if online_err:
                return 0, 0, 0, online_err
            lora_bytes += online_bytes
            continue
        size: int | None = None
        if bw.path is not None and not os.path.isdir(bw.path):
            try:
                cand_size = os.path.getsize(bw.path)
                if cand_size >= 0:
                    size = int(cand_size)
            except OSError:
                size = None
        if size is None and (bw.is_external or bw.kind == "seam_lora") and bw.name:
            size = _resolve_model_size(bw.name, ("loras",))
        if size is None:
            label = "external lora" if bw.is_external else f"bundled {bw.kind}"
            return 0, 0, 0, f"unresolved {label} {bw.name}"
        if bw.vram_stage == "vae":
            vae_bytes += size
        elif bw.vram_stage == "other":
            other_bytes += size
        else:
            lora_bytes += size
    return lora_bytes, vae_bytes, other_bytes, None


def _resolve_seam_lora_bytes(inputs: dict, class_type: str) -> tuple[int, str | None]:
    lora_bytes, _vae_bytes, _other_bytes, err = _resolve_registered_node_weights_vram(inputs, class_type)
    return lora_bytes, err


def _resolve_inline_lora_stack(raw_stack) -> tuple[int, str | None]:
    """Sum models/loras file sizes for inline LORA_STACK list/tuple entries."""
    total = 0
    for item in raw_stack:
        if isinstance(item, (list, tuple)):
            if len(item) < 2:
                return 0, "invalid inline lora_stack entry"
            name = item[0]
            if isinstance(name, (list, tuple)):
                return 0, "linked lora name in inline lora_stack"
            if not isinstance(name, str) or name.strip() in ("", "None"):
                continue
            sm = item[1]
            sc = item[2] if len(item) >= 3 and item[2] is not None else 0.0
            if isinstance(sm, (list, tuple)) or isinstance(sc, (list, tuple)):
                return 0, "linked lora strength in inline lora_stack"
            if _is_zero(sm) and _is_zero(sc):
                continue
            size = _resolve_model_size(name.strip(), ("loras",))
            if size is None:
                return 0, f"unresolved lora file {name.strip()}"
            total += size
        elif isinstance(item, dict):
            if item.get("enabled", True) is False or item.get("on", True) is False:
                continue
            name = item.get("name") if item.get("name") is not None else item.get("lora")
            if isinstance(name, (list, tuple)):
                return 0, "linked lora name in inline lora_stack"
            if not isinstance(name, str) or name.strip() in ("", "None"):
                continue
            sm = item.get("strength_model", item.get("strength", 1.0))
            sc = item.get("strength_clip", item.get("strengthTwo", 0.0))
            if isinstance(sm, (list, tuple)) or isinstance(sc, (list, tuple)):
                return 0, "linked lora strength in inline lora_stack"
            if _is_zero(sm) and (sc is None or _is_zero(sc)):
                continue
            size = _resolve_model_size(name.strip(), ("loras",))
            if size is None:
                return 0, f"unresolved lora file {name.strip()}"
            total += size
        else:
            return 0, "invalid inline lora_stack entry"
    return total, None


def _resolve_timeline_lora_overrides(prompt: dict, router_inputs: dict) -> tuple[int, str | None]:
    """Resolve active per-clip lora_overrides from a connected H3C_Timeline segment into bytes."""
    seg_link = router_inputs.get("segment")
    if not _is_link(seg_link):
        return 0, None
    seg_node = prompt.get(seg_link[0])
    if not isinstance(seg_node, dict) or seg_node.get("class_type") != "H3C_Timeline":
        return 0, None
    tl_inputs = seg_node.get("inputs")
    if not isinstance(tl_inputs, dict):
        return 0, None
    raw_tl = tl_inputs.get("timeline")
    if isinstance(raw_tl, (list, tuple)):
        return 0, "linked timeline input on H3C_Timeline"
    if not isinstance(raw_tl, str) or not raw_tl.strip():
        return 0, None
    try:
        data = json.loads(raw_tl)
    except ValueError:
        return 0, "invalid timeline JSON on H3C_Timeline"
    if not isinstance(data, dict):
        return 0, None
    boxes = data.get("boxes")
    if not isinstance(boxes, list) or not boxes:
        return 0, None
    render_box = tl_inputs.get("render_box")
    if isinstance(render_box, (list, tuple)):
        render_box = None
    elif render_box is None or render_box == 0:
        render_box = data.get("render_box")
    if isinstance(render_box, int) and not isinstance(render_box, bool) and 1 <= render_box <= len(boxes):
        target_boxes = [boxes[render_box - 1]]
    else:
        target_boxes = boxes

    peak_box_bytes = 0
    for box in target_boxes:
        if not isinstance(box, dict):
            continue
        overrides = box.get("lora_overrides")
        if not isinstance(overrides, list) or not overrides:
            continue
        box_bytes = 0
        for item in overrides:
            if not isinstance(item, dict) or not item.get("enabled", True):
                continue
            name = item.get("name")
            if not isinstance(name, str) or name.strip() in ("", "None"):
                continue
            sm = item.get("strength_model", 1.0)
            sc = item.get("strength_clip")
            if _is_zero(sm) and (sc is None or _is_zero(sc)):
                continue
            size = _resolve_model_size(name.strip(), ("loras",))
            if size is None:
                return 0, f"unresolved lora file {name.strip()}"
            box_bytes += size
        peak_box_bytes = max(peak_box_bytes, box_bytes)
    return peak_box_bytes, None


def estimate_prompt_vram(prompt, partial_execution_targets=None) -> PromptVramEstimate:
    """Statically estimate peak GPU weight stage and video/unknown flags for a ComfyUI prompt."""
    if not isinstance(prompt, dict) or not prompt:
        return PromptVramEstimate(False, False, 0, False, "empty prompt")

    node_dicts = [n for n in prompt.values() if isinstance(n, dict)]
    if not node_dicts:
        return PromptVramEstimate(False, False, 0, False, "empty prompt")
    if all(n.get("class_type") in INTERNAL_CONTROL_TYPES for n in node_dicts):
        return PromptVramEstimate(False, False, 0, False, "internal vram control")

    reachable = _reachable_nodes(prompt, partial_execution_targets=partial_execution_targets)
    types = [
        (node, node.get("class_type"))
        for node in reachable
        if isinstance(node.get("class_type"), str)
    ]

    if not any(_is_gpu_node(ct) for _, ct in types):
        return PromptVramEstimate(False, False, 0, False, "no GPU nodes")

    is_video = any(_is_video_node(ct) for _, ct in types)

    # Pre-resolve linked lora_stack upstream nodes consumed by known H3C nodes so static stack
    # providers are accounted for in lora_stage and not misflagged as unknown loaders.
    resolved_stack_nodes: set[str] = set()
    pre_lora_bytes = 0
    for node, ct in types:
        if ct not in ("H3C_PH3ImageStill", "H3C_MiniMaxH3ImageStill", "H3C_ClipLoraRouter"):
            continue
        node_inputs = node.get("inputs") if isinstance(node.get("inputs"), dict) else {}
        raw_stack = node_inputs.get("lora_stack")
        if _is_link(raw_stack):
            stack_bytes, stack_err, stack_ids = _resolve_lora_stack(prompt, raw_stack)
            if stack_err:
                return PromptVramEstimate(True, is_video, 0, True, stack_err)
            pre_lora_bytes += stack_bytes
            resolved_stack_nodes.update(stack_ids)
        elif isinstance(raw_stack, (list, tuple)):
            inline_bytes, inline_err = _resolve_inline_lora_stack(raw_stack)
            if inline_err:
                return PromptVramEstimate(True, is_video, 0, True, inline_err)
            pre_lora_bytes += inline_bytes

    node_id_by_obj = {id(n): nid for nid, n in prompt.items() if isinstance(n, dict)}

    clip_stage = 0
    unet_stage = 0
    lora_stage = pre_lora_bytes
    controlnet_stage = 0
    vae_stage = 0
    vae_addon_stage = 0
    checkpoint_stage = 0
    other_stage = 0
    other_addon_stage = 0

    for node, ct in types:
        nid = node_id_by_obj.get(id(node))
        if nid is not None and nid in resolved_stack_nodes:
            continue

        if _is_unknown_loader(ct):
            return PromptVramEstimate(True, is_video, 0, True, f"unrecognized loader: {ct}")

        inputs = node.get("inputs")
        if not isinstance(inputs, dict):
            inputs = {}

        if ct not in _KNOWN_LOADERS:
            if ct in continuity_resolution.NODE_WEIGHT_SPECS:
                w_lora, w_vae, w_other, w_err = _resolve_registered_node_weights_vram(inputs, ct)
                if w_err:
                    return PromptVramEstimate(True, is_video, 0, True, w_err)
                lora_stage += w_lora
                vae_addon_stage += w_vae
                other_addon_stage += w_other
            continue

        if ct == "UNETLoader":
            size, err = _resolve_filename_input(inputs, "unet_name", ("diffusion_models", "unet"), ct)
            if err:
                return PromptVramEstimate(True, is_video, 0, True, err)
            weight_dtype = inputs.get("weight_dtype")
            fname_lower = str(inputs.get("unet_name", "")).lower()
            if weight_dtype == "fp32":
                factor = 2.0
            elif any(q in fname_lower for q in _QUANT_UNET_SUBSTRINGS):
                factor = 1.25
            else:
                factor = 1.0
            unet_stage = max(unet_stage, int(size * factor))

        elif ct in ("CheckpointLoaderSimple", "CheckpointLoader"):
            size, err = _resolve_filename_input(inputs, "ckpt_name", ("checkpoints",), ct)
            if err:
                return PromptVramEstimate(True, is_video, 0, True, err)
            checkpoint_stage = max(checkpoint_stage, size)

        elif ct == "CLIPLoader":
            if inputs.get("device") == "cpu":
                continue
            size, err = _resolve_filename_input(inputs, "clip_name", ("text_encoders", "clip"), ct)
            if err:
                return PromptVramEstimate(True, is_video, 0, True, err)
            clip_stage = max(clip_stage, size)

        elif ct in _CLIP_MULTI_KEYS:
            if inputs.get("device") == "cpu":
                continue
            node_clip_total = 0
            for key in _CLIP_MULTI_KEYS[ct]:
                size, err = _resolve_filename_input(inputs, key, ("text_encoders", "clip"), ct)
                if err:
                    return PromptVramEstimate(True, is_video, 0, True, err)
                node_clip_total += size
            clip_stage = max(clip_stage, node_clip_total)

        elif ct == "VAELoader":
            size, err = _resolve_filename_input(inputs, "vae_name", ("vae",), ct)
            if err:
                return PromptVramEstimate(True, is_video, 0, True, err)
            vae_stage = max(vae_stage, size)

        elif ct in ("LoraLoader", "LoraLoaderModelOnly"):
            lora_name = inputs.get("lora_name")
            if isinstance(lora_name, (list, tuple)):
                return PromptVramEstimate(True, is_video, 0, True, f"linked model input {ct}.lora_name")
            if lora_name in (None, "", "None"):
                continue
            sm = inputs.get("strength_model", 1.0)
            if ct == "LoraLoaderModelOnly":
                if _is_zero(sm):
                    continue
            else:
                sc = inputs.get("strength_clip", 1.0)
                if _is_zero(sm) and _is_zero(sc):
                    continue
            size, err = _resolve_filename_input(inputs, "lora_name", ("loras",), ct)
            if err:
                return PromptVramEstimate(True, is_video, 0, True, err)
            lora_stage += size

        elif ct == "ControlNetLoader":
            size, err = _resolve_filename_input(inputs, "control_net_name", ("controlnet",), ct)
            if err:
                return PromptVramEstimate(True, is_video, 0, True, err)
            controlnet_stage += size

        elif ct == "CLIPVisionLoader":
            size, err = _resolve_filename_input(inputs, "clip_name", ("clip_vision",), ct)
            if err:
                return PromptVramEstimate(True, is_video, 0, True, err)
            clip_stage = max(clip_stage, size)

        elif ct == "UpscaleModelLoader":
            size, err = _resolve_filename_input(inputs, "model_name", ("upscale_models",), ct)
            if err:
                return PromptVramEstimate(True, is_video, 0, True, err)
            other_stage = max(other_stage, size)

        elif ct == "H3C_ClipLoraRouter":
            tl_bytes, tl_err = _resolve_timeline_lora_overrides(prompt, inputs)
            if tl_err:
                return PromptVramEstimate(True, is_video, 0, True, tl_err)
            w_lora, w_vae, w_other, w_err = _resolve_registered_node_weights_vram(inputs, ct)
            if w_err:
                return PromptVramEstimate(True, is_video, 0, True, w_err)
            lora_stage += tl_bytes + w_lora
            vae_addon_stage += w_vae
            other_addon_stage += w_other

        elif ct in ("H3C_ContinuationModel", "H3C_LearnedContinuity", "H3C_SeamLatentPolish", "H3C_SceneMemoryLoRA"):
            w_lora, w_vae, w_other, w_err = _resolve_registered_node_weights_vram(inputs, ct)
            if w_err:
                return PromptVramEstimate(True, is_video, 0, True, w_err)
            lora_stage += w_lora
            vae_addon_stage += w_vae
            other_addon_stage += w_other

        elif ct in ("H3C_PH3ImageStill", "H3C_MiniMaxH3ImageStill"):
            diff_sz, err = _resolve_filename_input(inputs, "diffusion_model", ("diffusion_models",), ct)
            if err:
                return PromptVramEstimate(True, is_video, 0, True, err)
            te_sz, err = _resolve_filename_input(inputs, "text_encoder", ("text_encoders",), ct)
            if err:
                return PromptVramEstimate(True, is_video, 0, True, err)
            vae_sz, err = _resolve_filename_input(inputs, "vae", ("vae",), ct)
            if err:
                return PromptVramEstimate(True, is_video, 0, True, err)

            unet_stage = max(unet_stage, diff_sz)
            clip_stage = max(clip_stage, te_sz)
            vae_stage = max(vae_stage, vae_sz)

            if ct == "H3C_PH3ImageStill":
                up = inputs.get("prompt_upsampler", "off")
                if isinstance(up, (list, tuple)):
                    return PromptVramEstimate(True, is_video, 0, True, f"linked model input {ct}.prompt_upsampler")
                if up not in (None, "", "off"):
                    up_sz = _resolve_model_size(up, ("text_encoders",))
                    if up_sz is None:
                        return PromptVramEstimate(True, is_video, 0, True, f"unresolved model file {up}")
                    clip_stage = max(clip_stage, up_sz)
            else:
                enh = inputs.get("prompt_enhancer", "off")
                if isinstance(enh, (list, tuple)):
                    return PromptVramEstimate(True, is_video, 0, True, f"linked model input {ct}.prompt_enhancer")
                if enh == "auto":
                    installed = _minimax_enhancers()
                    if installed:
                        enh_sz = _resolve_model_size(installed[0], ("text_encoders",))
                        if enh_sz is None:
                            return PromptVramEstimate(True, is_video, 0, True, f"unresolved model file {installed[0]}")
                        clip_stage = max(clip_stage, enh_sz)
                elif enh not in (None, "", "off"):
                    enh_sz = _resolve_model_size(enh, ("text_encoders",))
                    if enh_sz is None:
                        return PromptVramEstimate(True, is_video, 0, True, f"unresolved model file {enh}")
                    clip_stage = max(clip_stage, enh_sz)

    peak_stage_bytes = max(
        clip_stage,
        unet_stage + lora_stage + controlnet_stage,
        vae_stage + vae_addon_stage,
        checkpoint_stage,
        other_stage + other_addon_stage,
    )
    if peak_stage_bytes <= 0:
        return PromptVramEstimate(True, is_video, 0, True, "no known loader weights found")

    kind = "video" if is_video else "image"
    return PromptVramEstimate(True, is_video, peak_stage_bytes, False, f"known {kind} loaders")


def _is_cpu_or_mps_mode() -> bool:
    try:
        import comfy.model_management as model_management

        return bool(model_management.cpu_mode() or model_management.mps_mode())
    except (ImportError, AttributeError, RuntimeError, TypeError) as exc:
        _log.debug("[H3C VRAM] Failed to query ComfyUI CPU/MPS mode: %s", exc)
        return False


def _minimum_inference_bytes() -> int:
    try:
        import comfy.model_management as model_management

        return int(model_management.minimum_inference_memory())
    except (ImportError, AttributeError, RuntimeError, TypeError, ValueError) as exc:
        _log.debug("[H3C VRAM] Failed to query minimum inference memory; using default: %s", exc)
        return _DEFAULT_MIN_INFERENCE_BYTES


def should_unload_local_llm(
    prompt,
    *,
    partial_execution_targets=None,
    estimate: PromptVramEstimate | None = None,
    effective_free: int | None = None,
    min_inference: int | None = None,
) -> tuple[bool, str]:
    """Decide conservatively whether to unload a resident local LLM before running a prompt."""
    est = (
        estimate
        if estimate is not None
        else estimate_prompt_vram(prompt, partial_execution_targets=partial_execution_targets)
    )
    if not est.needs_gpu:
        return (False, f"skip ({est.reason})")
    if est.unknown:
        return (True, f"unload (conservative: {est.reason})")

    if effective_free is not None:
        free_bytes = int(effective_free)
    else:
        free_info = effective_free_vram()
        if free_info is None:
            if _is_cpu_or_mps_mode():
                return (False, "skip (CPU/MPS mode)")
            return (True, "unload (VRAM telemetry unavailable)")
        free_bytes = free_info[0]

    min_inf = int(min_inference) if min_inference is not None else _minimum_inference_bytes()
    margin = VIDEO_SAFETY_MARGIN_BYTES if est.is_video else IMAGE_SAFETY_MARGIN_BYTES
    required = est.peak_stage_bytes + min_inf + margin
    if free_bytes >= required:
        return (False, f"fit ({free_bytes / GIB:.1f} GiB free >= {required / GIB:.1f} GiB needed)")
    return (True, f"unload ({free_bytes / GIB:.1f} GiB free < {required / GIB:.1f} GiB needed)")


_VAE_CHUNKING_MARGIN_SAVINGS_BYTES = 2 * GIB
_EXTRA_FRAME_ACTIVATION_BYTES = 16 * (1024 ** 2)
_BASELINE_VIDEO_FRAMES = 81


def _coerce_positive_float(value) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    val = float(value)
    if not math.isfinite(val) or val <= 0:
        return None
    return val


def _coerce_positive_int(value) -> int | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    val = float(value)
    if not math.isfinite(val) or val <= 0:
        return None
    return int(round(val))


def _estimate_duration_ms(workload: dict | None, timing: dict | None) -> int | None:
    """Compute pre-render duration estimate in milliseconds from recent step timings."""
    if not isinstance(timing, dict):
        return None
    wl = workload if isinstance(workload, dict) else {}

    ms_per_step = _coerce_positive_float(
        timing.get("ms_per_step") if "ms_per_step" in timing else timing.get("msPerStep")
    )
    total_steps = _coerce_positive_int(
        timing.get("total_steps")
        if "total_steps" in timing
        else (timing.get("totalSteps") if "totalSteps" in timing else wl.get("total_steps"))
    )
    if ms_per_step is not None and total_steps is not None:
        product = ms_per_step * total_steps
        if math.isfinite(product):
            return int(round(product))

    steps_per_clip = _coerce_positive_int(
        timing.get("steps_per_clip") if "steps_per_clip" in timing else timing.get("stepsPerClip")
    )
    clip_count = _coerce_positive_int(
        wl.get("step_count")
        if "step_count" in wl
        else (wl.get("stepCount") if "stepCount" in wl else wl.get("clip_count"))
    )
    if ms_per_step is not None and steps_per_clip is not None and clip_count is not None:
        product = ms_per_step * steps_per_clip * clip_count
        if math.isfinite(product):
            return int(round(product))

    ms_per_frame = _coerce_positive_float(
        timing.get("ms_per_frame") if "ms_per_frame" in timing else timing.get("msPerFrame")
    )
    total_frames = _coerce_positive_int(
        wl.get("total_frames") if "total_frames" in wl else wl.get("totalFrames")
    )
    if ms_per_frame is not None and total_frames is not None:
        product = ms_per_frame * total_frames
        if math.isfinite(product):
            return int(round(product))

    return None


def estimate_render_vram(
    prompt=None,
    *,
    partial_execution_targets=None,
    workload: dict | None = None,
    timing: dict | None = None,
    resident_llm=None,
    effective_free_info: tuple[int, int] | None = None,
    raw_free_bytes: int | None = None,
    min_inference_bytes: int | None = None,
    probe_telemetry: bool = True,
) -> dict:
    """Estimate pre-render VRAM headroom, OOM risk tier, local LLM residency, and render duration.

    Degrades gracefully on CPU, MPS, or headless environments without raising.
    """
    wl = workload if isinstance(workload, dict) else {}
    has_prompt = isinstance(prompt, dict) and bool(prompt)
    est = (
        estimate_prompt_vram(prompt, partial_execution_targets=partial_execution_targets)
        if has_prompt
        else None
    )

    eff_info = effective_free_info
    raw_free = raw_free_bytes
    if probe_telemetry:
        if eff_info is None:
            try:
                eff_info = effective_free_vram()
            except Exception as exc:
                _log.debug("[H3C VRAM] effective_free_vram probe failed: %s", exc)
                eff_info = None
        if raw_free is None:
            try:
                raw_free = raw_free_vram()
            except Exception as exc:
                _log.debug("[H3C VRAM] raw_free_vram probe failed: %s", exc)
                raw_free = None

    free_vram_bytes: int | None = None
    total_vram_bytes: int | None = None
    if isinstance(eff_info, (tuple, list)) and len(eff_info) == 2:
        free_vram_bytes = _coerce_nonneg_bytes(eff_info[0])
        total_vram_bytes = _coerce_positive_bytes(eff_info[1])
    raw_free_clean = _coerce_nonneg_bytes(raw_free)
    if free_vram_bytes is None and raw_free_clean is not None:
        free_vram_bytes = raw_free_clean

    telemetry_available = free_vram_bytes is not None

    if est is not None:
        is_video = bool(est.is_video)
    else:
        raw_is_video = wl.get("is_video")
        is_video = True if raw_is_video is None else bool(raw_is_video)

    vae_chunking = bool(wl.get("vae_chunking") or wl.get("vaeChunking"))
    max_clip_frames = _coerce_positive_int(
        wl.get("max_clip_frames")
        if "max_clip_frames" in wl
        else (wl.get("maxClipFrames") if "maxClipFrames" in wl else wl.get("total_frames"))
    )
    total_frames = _coerce_positive_int(
        wl.get("total_frames") if "total_frames" in wl else wl.get("totalFrames")
    )

    base_safety_margin = VIDEO_SAFETY_MARGIN_BYTES if is_video else IMAGE_SAFETY_MARGIN_BYTES
    safety_margin_bytes = (
        max(IMAGE_SAFETY_MARGIN_BYTES, base_safety_margin - _VAE_CHUNKING_MARGIN_SAVINGS_BYTES)
        if (is_video and vae_chunking)
        else base_safety_margin
    )
    min_inf = (
        _coerce_nonneg_bytes(min_inference_bytes)
        if min_inference_bytes is not None
        else _minimum_inference_bytes()
    )
    if min_inf is None:
        min_inf = _DEFAULT_MIN_INFERENCE_BYTES

    activation_overhead_bytes = 0
    if is_video and max_clip_frames is not None and max_clip_frames > _BASELINE_VIDEO_FRAMES:
        extra_frames = max_clip_frames - _BASELINE_VIDEO_FRAMES
        per_frame = _EXTRA_FRAME_ACTIVATION_BYTES // 2 if vae_chunking else _EXTRA_FRAME_ACTIVATION_BYTES
        activation_overhead_bytes = extra_frames * per_frame

    estimated_peak_bytes: int | None = None
    estimate_unknown = False
    estimate_reason = ""
    needs_gpu = True

    if est is not None:
        needs_gpu = bool(est.needs_gpu)
        estimate_unknown = bool(est.unknown)
        estimate_reason = str(est.reason or "")
        if not est.needs_gpu:
            estimated_peak_bytes = 0
        elif not est.unknown:
            estimated_peak_bytes = int(est.peak_stage_bytes) + activation_overhead_bytes
    else:
        estimate_unknown = True
        estimate_reason = "no workflow prompt provided"

    required_bytes: int | None = None
    headroom_bytes: int | None = None
    if estimated_peak_bytes is not None:
        if not needs_gpu:
            required_bytes = 0
        else:
            required_bytes = estimated_peak_bytes + min_inf + safety_margin_bytes
        if free_vram_bytes is not None:
            headroom_bytes = free_vram_bytes - required_bytes

    if not telemetry_available:
        risk = "unknown"
        risk_reason = "GPU VRAM telemetry unavailable"
    elif not needs_gpu:
        risk = "safe"
        risk_reason = estimate_reason or "no GPU nodes"
    elif estimate_unknown or estimated_peak_bytes is None:
        risk = "unknown"
        risk_reason = estimate_reason or "unknown model memory footprint"
    else:
        bare_required = estimated_peak_bytes + min_inf
        if free_vram_bytes < bare_required:
            risk = "high_risk"
            risk_reason = (
                f"Free VRAM ({free_vram_bytes / GIB:.1f} GiB) is below estimated peak + inference "
                f"({bare_required / GIB:.1f} GiB)"
            )
        elif free_vram_bytes < required_bytes:
            risk = "tight"
            risk_reason = (
                f"Free VRAM ({free_vram_bytes / GIB:.1f} GiB) is below recommended safety margin "
                f"({required_bytes / GIB:.1f} GiB)"
            )
        else:
            risk = "safe"
            risk_reason = (
                f"Free VRAM ({free_vram_bytes / GIB:.1f} GiB) meets estimated requirement "
                f"({required_bytes / GIB:.1f} GiB)"
            )

    local_llm_resident = resident_llm is not None
    local_llm_model = str(getattr(resident_llm, "model", "") or "") or None if local_llm_resident else None
    local_llm_host = str(getattr(resident_llm, "host", "") or "") or None if local_llm_resident else None

    estimated_duration_ms = _estimate_duration_ms(wl, timing)
    estimated_duration_seconds = (
        round(estimated_duration_ms / 1000.0, 2) if estimated_duration_ms is not None else None
    )

    mitigations: list[dict] = []
    if risk in ("tight", "high_risk"):
        if local_llm_resident:
            mitigations.append({
                "id": "unload_local_llm",
                "label": "Unload local LLM",
                "reason": (
                    f"Release resident local story model ({local_llm_model}) to reclaim GPU VRAM."
                    if local_llm_model
                    else "Release resident local story model to reclaim GPU VRAM."
                ),
            })
        if is_video and not vae_chunking:
            mitigations.append({
                "id": "enable_vae_chunking",
                "label": "Tip: Enable VAE chunking / tiled decode in workflow",
                "reason": "Set vae_streaming to 'overlap_add' on your H3 decode node or use tiled VAE decode to reduce peak video decode memory.",
                "actionable": False,
            })
        can_lower_duration = (
            max_clip_frames > 22
            if max_clip_frames is not None
            else (total_frames is not None and total_frames > 22)
        )
        if can_lower_duration:
            mitigations.append({
                "id": "lower_clip_duration",
                "label": "Lower clip duration",
                "reason": "Shorten selected clips by one 17-frame grid step to reduce activation memory.",
                "actionable": True,
            })

    return {
        "ok": True,
        "telemetry_available": telemetry_available,
        "free_vram_bytes": free_vram_bytes,
        "raw_free_vram_bytes": raw_free_clean,
        "total_vram_bytes": total_vram_bytes,
        "estimated_peak_vram_bytes": estimated_peak_bytes,
        "minimum_inference_bytes": min_inf,
        "safety_margin_bytes": safety_margin_bytes,
        "required_vram_bytes": required_bytes,
        "headroom_bytes": headroom_bytes,
        "is_video": is_video,
        "needs_gpu": needs_gpu,
        "estimate_unknown": estimate_unknown,
        "estimate_reason": estimate_reason,
        "risk": risk,
        "risk_reason": risk_reason,
        "local_llm_resident": local_llm_resident,
        "local_llm_model": local_llm_model,
        "local_llm_host": local_llm_host,
        "vae_chunking": vae_chunking,
        "estimated_duration_ms": estimated_duration_ms,
        "estimated_duration_seconds": estimated_duration_seconds,
        "mitigations": mitigations,
    }

