"""GPU headroom telemetry and prompt-graph VRAM estimator for local AI retention."""

from dataclasses import dataclass
import os

GIB = 1024 ** 3
IMAGE_SAFETY_MARGIN_BYTES = 4 * GIB
VIDEO_SAFETY_MARGIN_BYTES = 6 * GIB
_DEFAULT_MIN_INFERENCE_BYTES = int(1.5 * GIB)

INTERNAL_CONTROL_TYPES = frozenset({"H3C_StoryTurn", "H3C_ReleaseLocalAI"})

VIDEO_CLASS_TYPES = frozenset({
    "H3C_Timeline",
    "H3C_Sequence",
    "H3C_Continue",
    "H3C_ContinuationModel",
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


def _resolve_gpu_device(model_management, dev=None):
    if model_management.cpu_mode() or model_management.mps_mode():
        return None
    target = model_management.get_torch_device() if dev is None else dev
    if getattr(target, "type", None) in (None, "cpu", "mps"):
        return None
    return target


def _comfy_reclaimable_bytes(dev) -> int:
    reclaimable = 0
    try:
        import comfy.memory_management as memory_management

        if getattr(memory_management, "aimdo_enabled", False):
            import comfy_aimdo.model_vbar as model_vbar

            aimdo_dev = dev.index if getattr(dev, "type", None) == "cuda" else None
            reclaimable += max(0, int(model_vbar.vbars_analyze(aimdo_dev) or 0))
    except Exception:
        pass

    try:
        import comfy.model_management as model_management

        for lm in list(getattr(model_management, "current_loaded_models", None) or ()):
            lm_dev = getattr(lm, "device", None)
            if dev is not None and lm_dev is not None and lm_dev != dev:
                continue
            patcher = getattr(lm, "model", None)
            if patcher is None:
                continue
            is_dyn = getattr(patcher, "is_dynamic", None)
            if callable(is_dyn) and is_dyn():
                continue
            reclaimable += max(0, int(lm.model_loaded_memory() or 0))
    except Exception:
        pass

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
    except Exception:
        return None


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
    except (ImportError, RuntimeError, AttributeError, OSError, TypeError, ValueError, KeyError):
        return None


def comfy_has_loaded_models(dev=None) -> bool:
    """Return whether ComfyUI currently holds any Aimdo VBAR or loaded GPU model memory."""
    try:
        import comfy.model_management as model_management

        target = _resolve_gpu_device(model_management, dev)
        if target is None:
            return False
        if _comfy_reclaimable_bytes(target) > 0:
            return True
        for lm in list(getattr(model_management, "current_loaded_models", None) or ()):
            lm_dev = getattr(lm, "device", None)
            if lm_dev is not None and lm_dev != target:
                continue
            if getattr(lm, "model", None) is None:
                continue
            if int(lm.model_loaded_memory() or 0) > 0:
                return True
        return False
    except Exception:
        return False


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
        except Exception:
            pass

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
    except Exception:
        return None
    for folder in folders:
        try:
            path = folder_paths.get_full_path(folder, filename)
        except Exception:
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
    except Exception:
        return []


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

    clip_stage = 0
    unet_stage = 0
    lora_stage = 0
    controlnet_stage = 0
    vae_stage = 0
    checkpoint_stage = 0
    other_stage = 0

    for node, ct in types:
        if _is_unknown_loader(ct):
            return PromptVramEstimate(True, is_video, 0, True, f"unrecognized loader: {ct}")

        if ct not in _KNOWN_LOADERS:
            continue

        inputs = node.get("inputs")
        if not isinstance(inputs, dict):
            inputs = {}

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

        elif ct in ("H3C_PH3ImageStill", "H3C_MiniMaxH3ImageStill"):
            if isinstance(inputs.get("lora_stack"), (list, tuple)):
                return PromptVramEstimate(True, is_video, 0, True, f"linked lora_stack on {ct}")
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
        vae_stage,
        checkpoint_stage,
        other_stage,
    )
    if peak_stage_bytes <= 0:
        return PromptVramEstimate(True, is_video, 0, True, "no known loader weights found")

    kind = "video" if is_video else "image"
    return PromptVramEstimate(True, is_video, peak_stage_bytes, False, f"known {kind} loaders")


def _is_cpu_or_mps_mode() -> bool:
    try:
        import comfy.model_management as model_management

        return bool(model_management.cpu_mode() or model_management.mps_mode())
    except Exception:
        return False


def _minimum_inference_bytes() -> int:
    try:
        import comfy.model_management as model_management

        return int(model_management.minimum_inference_memory())
    except Exception:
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
