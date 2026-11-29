"""Unified dual AI backend: wired ComfyUI text_generator node + single OpenAI-compatible HTTP endpoint."""

import asyncio
import copy
import hashlib
import json
import os
import secrets
from pathlib import Path
from typing import Literal

import folder_paths

from . import llm, project_store, story_inputs, story_keys, story_vram, studio_pictures

AI_SETTINGS_FILE = "_ai_settings.json"
DEFAULT_MAX_LENGTH = 512
MAX_TEXTGEN_IMAGES = 50
ALLOWED_BACKENDS = ("auto", "comfy_node", "http")
SYSTEM_PROMPT_CLASSES = frozenset({
    "TextGenerateV2",
    "TextGenerate",
    "GeminiNode",
    "GeminiNodeV2",
    "AnthropicNode",
    "ClaudeNode",
})
TEXTGEN_AUTOGROW_IMAGE_CLASSES = frozenset({"TextGenerateV2"})
TEXTGEN_SINGLE_IMAGE_CLASSES = frozenset({"TextGenerate"})
PROMPT_INPUT_CANDIDATES = ("prompt", "text", "user_prompt")
UNREADABLE_IMAGE = "Story AI couldn't read the picture for {label}, so the model didn't see it."


def _settings_path() -> str:
    return os.path.join(project_store.projects_root(), AI_SETTINGS_FILE)


def _default_settings() -> dict:
    return {
        "base_url": "",
        "model": "",
        "pictures": True,
        "thinking": "off",
        "preferred_backend": "auto",
    }


def _normalize_thinking(value) -> str:
    if value is None or value == "":
        return "off"
    if isinstance(value, bool):
        return "on" if value else "off"
    if not isinstance(value, str):
        raise ValueError("AI thinking setting must be a string or boolean.")
    cleaned = value.strip().lower()
    if not cleaned:
        return "off"
    if cleaned not in llm.EFFORTS:
        raise ValueError(f"Unknown AI thinking level: {value!r}")
    return cleaned


def _normalize_settings(data: dict, base: dict | None = None) -> dict:
    if not isinstance(data, dict):
        raise ValueError("AI settings must be a JSON object.")
    merged = copy.deepcopy(base if base is not None else _default_settings())

    if "base_url" in data:
        raw_url = data["base_url"]
        if raw_url is None:
            merged["base_url"] = ""
        elif isinstance(raw_url, str):
            cleaned_url = raw_url.strip()
            if cleaned_url:
                story_keys.host_of(cleaned_url)
            merged["base_url"] = cleaned_url
        else:
            raise ValueError("AI base_url must be a string.")

    if "model" in data:
        raw_model = data["model"]
        if raw_model is None:
            merged["model"] = ""
        elif isinstance(raw_model, str):
            merged["model"] = raw_model.strip()
        else:
            raise ValueError("AI model must be a string.")

    if "pictures" in data:
        if not isinstance(data["pictures"], bool):
            raise ValueError("AI pictures setting must be a boolean.")
        merged["pictures"] = data["pictures"]

    if "thinking" in data:
        merged["thinking"] = _normalize_thinking(data["thinking"])

    if "preferred_backend" in data:
        raw_pref = data["preferred_backend"]
        if raw_pref is None or raw_pref == "":
            merged["preferred_backend"] = "auto"
        elif isinstance(raw_pref, str) and raw_pref.strip().lower() in ALLOWED_BACKENDS:
            merged["preferred_backend"] = raw_pref.strip().lower()
        else:
            raise ValueError(f"AI preferred_backend must be one of {', '.join(ALLOWED_BACKENDS)}.")

    return {
        "base_url": merged["base_url"],
        "model": merged["model"],
        "pictures": bool(merged["pictures"]),
        "thinking": merged["thinking"],
        "preferred_backend": merged["preferred_backend"],
    }


def load_ai_settings() -> dict:
    """Load persisted Studio AI settings from user/__system/h3c_projects/_ai_settings.json."""
    with project_store.LOCK:
        try:
            stored = project_store.read_json(_settings_path())
            if not isinstance(stored, dict):
                return _default_settings()
            return _normalize_settings(stored)
        except (OSError, ValueError):
            return _default_settings()


def save_ai_settings(data: dict) -> dict:
    """Validate and atomically persist Studio AI settings (API keys stay in story_keys.py)."""
    if not isinstance(data, dict):
        raise ValueError("AI settings must be a JSON object.")
    with project_store.LOCK:
        current = load_ai_settings()
        updated = _normalize_settings(data, base=current)
        project_store.write_json(_settings_path(), updated)
        return updated


def _is_link(value) -> bool:
    return (
        isinstance(value, (list, tuple))
        and len(value) == 2
        and isinstance(value[1], int)
        and not isinstance(value[1], bool)
    )


def _schema_input_names(class_type: str) -> set[str] | None:
    """Best-effort ComfyUI node input names from NODE_CLASS_MAPPINGS (V3 schema or V1 INPUT_TYPES)."""
    if not class_type:
        return None
    try:
        import nodes as comfy_nodes
    except ImportError:
        return None
    cls = getattr(comfy_nodes, "NODE_CLASS_MAPPINGS", {}).get(class_type)
    if cls is None:
        return None
    try:
        define_schema = getattr(cls, "define_schema", None)
        if callable(define_schema):
            schema = define_schema()
            names = set()
            for inp in getattr(schema, "inputs", ()) or ():
                inp_id = getattr(inp, "id", None)
                if inp_id:
                    names.add(str(inp_id))
            return names
        input_types = getattr(cls, "INPUT_TYPES", None)
        if callable(input_types):
            spec = input_types() or {}
            names = set()
            for section in ("required", "optional"):
                section_dict = spec.get(section)
                if isinstance(section_dict, dict):
                    names.update(str(k) for k in section_dict)
            return names
    except Exception:
        return None
    return None


def _find_timeline_node(snapshot: dict, timeline_id: str | None) -> dict | None:
    if not isinstance(snapshot, dict):
        return None
    if timeline_id is not None and str(timeline_id).strip():
        node = snapshot.get(str(timeline_id))
        return node if isinstance(node, dict) else None
    matches = [
        node for node in snapshot.values()
        if isinstance(node, dict) and node.get("class_type") == "H3C_Timeline"
    ]
    return matches[0] if len(matches) == 1 else None


def detect_text_generator(snapshot: dict | None, timeline_id: str | None) -> dict | None:
    """Resolve H3C_Timeline.text_generator raw link to node capability metadata, or None if unwired."""
    tl_node = _find_timeline_node(snapshot, timeline_id)
    if not isinstance(tl_node, dict):
        return None
    link = (tl_node.get("inputs") or {}).get("text_generator")
    if not _is_link(link):
        return None
    node_id = str(link[0])
    output_slot = int(link[1])
    target = snapshot.get(node_id)
    if not isinstance(target, dict):
        return None

    class_type = str(target.get("class_type") or "")
    target_inputs = target.get("inputs") if isinstance(target.get("inputs"), dict) else {}
    schema_inputs = _schema_input_names(class_type)

    if schema_inputs is not None:
        supports_system_prompt = "system_prompt" in schema_inputs
    else:
        supports_system_prompt = class_type in SYSTEM_PROMPT_CLASSES or "system_prompt" in target_inputs

    supports_images = class_type in TEXTGEN_AUTOGROW_IMAGE_CLASSES or class_type in TEXTGEN_SINGLE_IMAGE_CLASSES

    raw_max = target_inputs.get("max_length")
    if isinstance(raw_max, int) and not isinstance(raw_max, bool):
        max_length = raw_max
    elif class_type in ("TextGenerateV2", "TextGenerate"):
        max_length = DEFAULT_MAX_LENGTH
    else:
        max_length = None

    return {
        "node_id": node_id,
        "output_slot": output_slot,
        "class_type": class_type,
        "supports_system_prompt": supports_system_prompt,
        "supports_images": supports_images,
        "max_length": max_length,
    }


def resolve_backend(snapshot, timeline_id, settings) -> Literal["comfy_node", "http"]:
    """Auto-select 'comfy_node' when wired unless preferred_backend=='http' and HTTP base_url/model are set."""
    effective = settings if isinstance(settings, dict) else load_ai_settings()
    wired = detect_text_generator(snapshot, timeline_id) is not None
    http_configured = bool(
        str(effective.get("base_url") or "").strip()
        and str(effective.get("model") or "").strip()
    )
    preferred = str(effective.get("preferred_backend") or "auto").strip().lower()
    if wired:
        if preferred == "http" and http_configured:
            return "http"
        return "comfy_node"
    return "http"


def _file_descriptor_for_path(path_str: str) -> dict | None:
    """Map an existing local file inside ComfyUI's input/output/temp directory to a ComfyUI file dict."""
    real = os.path.realpath(path_str)
    if not os.path.isfile(real):
        return None
    for kind in ("input", "output", "temp"):
        try:
            root = os.path.realpath(folder_paths.get_directory_by_type(kind))
        except Exception:
            continue
        if not root:
            continue
        try:
            if not folder_paths.is_within_directory(root, real):
                continue
        except Exception:
            continue
        rel = os.path.relpath(real, root).replace("\\", "/")
        parts = rel.rsplit("/", 1)
        if len(parts) == 2:
            subfolder, filename = parts
        else:
            subfolder, filename = "", parts[0]
        return {"filename": filename, "subfolder": subfolder, "type": kind}
    return None


def _sha256_file(path_str: str) -> str | None:
    try:
        if os.path.isfile(path_str):
            return hashlib.sha256(Path(path_str).read_bytes()).hexdigest()
    except OSError:
        return None
    return None


def _extract_file_dict(item: dict) -> dict | None:
    """Accept canonical {file: {filename, subfolder, type}} or bare {filename, subfolder, type}."""
    if not isinstance(item, dict):
        return None
    if isinstance(item.get("file"), dict):
        return item["file"]
    filename = item.get("filename")
    if isinstance(filename, str) and filename.strip():
        return {
            "filename": filename.strip(),
            "subfolder": str(item.get("subfolder") or ""),
            "type": str(item.get("type") or "input"),
        }
    return None


def _to_still_image_source(item: dict) -> dict | None:
    """Build a valid H3C_StillImageSource payload satisfying stills.load_pixel_source, or None if invalid/unreadable."""
    if not isinstance(item, dict):
        return None
    if isinstance(item.get("pin"), dict):
        sha = item.get("sha256")
        if not isinstance(item.get("body"), dict) or not isinstance(sha, str) or not sha.strip():
            return None
        source = {
            "pin": copy.deepcopy(item["pin"]),
            "body": copy.deepcopy(item["body"]),
            "sha256": sha.strip(),
        }
        if isinstance(item.get("size"), dict):
            source["size"] = copy.deepcopy(item["size"])
        return source
    file_dict = _extract_file_dict(item)
    if file_dict is not None:
        try:
            resolved = studio_pictures.path(file_dict)
        except ValueError:
            return None
        if not resolved:
            return None
        sha = item.get("sha256")
        digest = sha.strip() if isinstance(sha, str) and sha.strip() else _sha256_file(resolved)
        if not digest:
            return None
        source = {"file": copy.deepcopy(file_dict), "sha256": digest}
        if isinstance(item.get("size"), dict):
            source["size"] = copy.deepcopy(item["size"])
        return source
    raw_path = item.get("path")
    if isinstance(raw_path, str) and raw_path.strip():
        cleaned_path = raw_path.strip()
        descriptor = _file_descriptor_for_path(cleaned_path)
        if descriptor is None:
            return None
        digest = _sha256_file(cleaned_path)
        if not digest:
            return None
        return {"file": descriptor, "sha256": digest}
    return None


def _select_prompt_key(class_type: str, target_inputs: dict) -> str:
    schema_inputs = _schema_input_names(class_type) or set()
    for candidate in PROMPT_INPUT_CANDIDATES:
        if candidate in schema_inputs or candidate in target_inputs:
            return candidate
    return "prompt"


def _bump_seed(inputs: dict, seed_offset: int) -> None:
    if not seed_offset:
        return
    offset = int(seed_offset)
    mask = 1 << 64
    sampling = inputs.get("sampling_mode")
    if sampling == "on":
        if "sampling_mode.seed" in inputs and isinstance(inputs["sampling_mode.seed"], int) and not isinstance(inputs["sampling_mode.seed"], bool):
            inputs["sampling_mode.seed"] = (int(inputs["sampling_mode.seed"]) + offset) % mask
        elif "seed" in inputs and isinstance(inputs["seed"], int) and not isinstance(inputs["seed"], bool):
            inputs["seed"] = (int(inputs["seed"]) + offset) % mask
        else:
            inputs["sampling_mode.seed"] = offset % mask
        return
    if isinstance(sampling, dict):
        if sampling.get("sampling_mode") == "on":
            current = sampling.get("seed", 0)
            if isinstance(current, int) and not isinstance(current, bool):
                sampling["seed"] = (int(current) + offset) % mask
        return
    if sampling == "off":
        return
    if "seed" in inputs and isinstance(inputs["seed"], int) and not isinstance(inputs["seed"], bool):
        inputs["seed"] = (int(inputs["seed"]) + offset) % mask


def _allocate_node_id(prompt: dict, prefix: str) -> str:
    index = 1
    while f"{prefix}_{index}" in prompt:
        index += 1
    return f"{prefix}_{index}"


def build_comfy_prompt(
    snapshot: dict,
    timeline_id: str | None,
    system: str,
    user: str,
    images: list[dict] | tuple[dict, ...] = (),
    *,
    min_max_length: int | None = None,
    seed_offset: int = 0,
) -> tuple[dict, str, int]:
    """Clone the wired text_generator ancestry without mutating `snapshot`, inject prompts/images/guards, and attach PreviewAny."""
    info = detect_text_generator(snapshot, timeline_id)
    if info is None:
        raise ValueError("No text_generator node is wired to H3C_Timeline.")

    node_id = info["node_id"]
    output_slot = info["output_slot"]
    class_type = info["class_type"]

    needed = story_inputs._needed(snapshot, [(node_id, output_slot)])
    prompt = {nid: copy.deepcopy(node) for nid, node in snapshot.items() if nid in needed}
    target = prompt[node_id]
    inputs = target.setdefault("inputs", {})

    prompt_key = _select_prompt_key(class_type, inputs)
    can_use_system = bool(info["supports_system_prompt"])
    if class_type in ("TextGenerateV2", "TextGenerate") and inputs.get("use_default_template") is False:
        can_use_system = False

    system_text = str(system or "")
    user_text = str(user or "")
    if can_use_system:
        if system_text:
            inputs["system_prompt"] = system_text
        else:
            inputs.pop("system_prompt", None)
        inputs[prompt_key] = user_text
    else:
        if class_type in ("TextGenerateV2", "TextGenerate"):
            inputs.pop("system_prompt", None)
        combined = f"{system_text.strip()}\n\n{user_text}" if system_text.strip() else user_text
        inputs[prompt_key] = combined

    if min_max_length is not None and int(min_max_length) > DEFAULT_MAX_LENGTH:
        if class_type in ("TextGenerateV2", "TextGenerate") or "max_length" in inputs:
            current_max = inputs.get("max_length")
            if current_max is None or (
                isinstance(current_max, int)
                and not isinstance(current_max, bool)
                and current_max == DEFAULT_MAX_LENGTH
            ):
                inputs["max_length"] = int(min_max_length)

    _bump_seed(inputs, seed_offset)

    if info["supports_images"]:
        if class_type in TEXTGEN_AUTOGROW_IMAGE_CLASSES:
            for existing_key in [k for k in list(inputs) if k.startswith("images.image")]:
                inputs.pop(existing_key, None)
            slot = 1
            for item in images or ():
                if slot > MAX_TEXTGEN_IMAGES:
                    break
                if isinstance(item, dict) and _is_link(item.get("output")):
                    ref_id, ref_slot = str(item["output"][0]), int(item["output"][1])
                    if ref_id in snapshot:
                        for extra_id in story_inputs._needed(snapshot, [(ref_id, ref_slot)]):
                            prompt.setdefault(extra_id, copy.deepcopy(snapshot[extra_id]))
                        inputs[f"images.image{slot}"] = [ref_id, ref_slot]
                        slot += 1
                    continue
                source_payload = _to_still_image_source(item)
                if source_payload is None:
                    continue
                src_id = _allocate_node_id(prompt, "h3c_story_image")
                prompt[src_id] = {
                    "class_type": "H3C_StillImageSource",
                    "inputs": {"source": json.dumps(source_payload)},
                }
                inputs[f"images.image{slot}"] = [src_id, 0]
                slot += 1
        elif class_type in TEXTGEN_SINGLE_IMAGE_CLASSES:
            inputs.pop("image", None)
            for item in images or ():
                if isinstance(item, dict) and _is_link(item.get("output")):
                    ref_id, ref_slot = str(item["output"][0]), int(item["output"][1])
                    if ref_id in snapshot:
                        for extra_id in story_inputs._needed(snapshot, [(ref_id, ref_slot)]):
                            prompt.setdefault(extra_id, copy.deepcopy(snapshot[extra_id]))
                        inputs["image"] = [ref_id, ref_slot]
                        break
                    continue
                source_payload = _to_still_image_source(item)
                if source_payload is None:
                    continue
                src_id = _allocate_node_id(prompt, "h3c_story_image")
                prompt[src_id] = {
                    "class_type": "H3C_StillImageSource",
                    "inputs": {"source": json.dumps(source_payload)},
                }
                inputs["image"] = [src_id, 0]
                break

    # Prune any upstream nodes orphaned by overwritten inputs, then attach PreviewAny.
    final_needed = story_inputs._needed(prompt, [(node_id, output_slot)])
    pruned = {nid: node for nid, node in prompt.items() if nid in final_needed}
    pruned["h3c_text_1"] = {
        "class_type": story_inputs.PREVIEW,
        "inputs": {"source": [node_id, output_slot]},
    }
    return pruned, node_id, output_slot


async def _prepare_http_pictures(images, job=None) -> list[dict]:
    items = []
    for image in images or ():
        if not isinstance(image, dict):
            continue
        label = str(image.get("label") or image.get("name") or "Image")
        url = image.get("url")
        if isinstance(url, str) and url.strip():
            items.append({"label": label, "url": url.strip()})
            continue
        path = None
        if isinstance(image.get("path"), str) and image["path"].strip():
            path = image["path"].strip()
        else:
            file_dict = _extract_file_dict(image)
            if file_dict is not None:
                try:
                    path = studio_pictures.path(file_dict)
                except ValueError:
                    path = None
        if not path:
            continue
        try:
            data_url = await asyncio.to_thread(llm.picture_url, path)
        except (OSError, ValueError):
            if job is not None and isinstance(getattr(job, "notes", None), list):
                job.notes.append(UNREADABLE_IMAGE.format(label=label))
            continue
        items.append({"label": label, "url": data_url})
    return items


async def _generate_via_http(
    system: str,
    user: str,
    images,
    *,
    effective_settings: dict,
    comfy=None,
    job=None,
    response_format=None,
    require_vision: bool = False,
) -> str:
    base_url = str(effective_settings.get("base_url") or "").strip()
    model = str(effective_settings.get("model") or "").strip()
    if not base_url or not model:
        raise ValueError(
            "Configure an AI API URL and model in Studio Settings, "
            "or wire a Generate Text node to H3C_Timeline.text_generator."
        )

    key = story_keys.key_for(base_url)
    use_pictures = bool(effective_settings.get("pictures", True))
    picture_items = await _prepare_http_pictures(images, job=job) if use_pictures and images else []

    messages = []
    if system:
        messages.append({"role": "system", "content": str(system)})
    user_message = {"role": "user", "content": str(user)}
    if picture_items:
        user_message["pictures"] = picture_items
    messages.append(user_message)

    raw_thinking = effective_settings.get("thinking")
    if isinstance(raw_thinking, bool):
        thinking = "on" if raw_thinking else "off"
    elif isinstance(raw_thinking, str) and raw_thinking.strip().lower() in llm.EFFORTS:
        thinking = raw_thinking.strip().lower()
    else:
        thinking = None

    reply_format = response_format
    stream = True

    already_has_turn = job is not None and getattr(job, "turn", None) is not None
    local_gpu = not already_has_turn and await asyncio.to_thread(story_vram.on_this_pc, base_url)
    comfy_client = comfy or (story_vram.Comfy() if local_gpu else None)
    turn_id = (getattr(job, "id", None) or f"h3c_ai_{secrets.token_urlsafe(8)}") if local_gpu else None
    report = (getattr(job, "report", None) or (lambda _msg: None)) if local_gpu else None
    reached = False

    if local_gpu:
        await story_vram.take_turn(comfy_client, turn_id, report)

    try:
        while True:
            prev_reached = reached
            reached = True
            try:
                reply = await llm.complete(
                    base_url,
                    model,
                    messages,
                    key=key,
                    pictures=use_pictures,
                    reply_format=reply_format,
                    thinking=thinking,
                    stream=stream,
                )
                return llm.scrub(reply, key)
            except llm.ChatError as error:
                reached = prev_reached or bool(error.reached)
                changed = False
                if error.refuses_format and reply_format is not None:
                    reply_format = None
                    changed = True
                if error.refuses_thinking and thinking is not None:
                    thinking = None
                    changed = True
                if error.refuses_stream and stream:
                    stream = False
                    changed = True
                if error.refuses_pictures and use_pictures and not require_vision:
                    use_pictures = False
                    changed = True
                if not changed:
                    raise
    finally:
        if local_gpu:
            try:
                if reached:
                    await story_vram.unload(base_url, model, key)
            finally:
                story_vram.end_turn(comfy_client, turn_id)


async def generate_text(
    system: str,
    user: str,
    images: list[dict] = (),
    *,
    snapshot=None,
    timeline_id=None,
    settings=None,
    comfy=None,
    job=None,
    response_format=None,
    min_max_length: int | None = None,
    seed_offset: int = 0,
    require_vision: bool = False,
) -> str:
    """Generate text via the wired ComfyUI text_generator node or the Studio OpenAI-compatible HTTP endpoint."""
    base_settings = load_ai_settings()
    effective_settings = _normalize_settings(settings, base=base_settings) if isinstance(settings, dict) else base_settings
    backend = resolve_backend(snapshot, timeline_id, effective_settings)

    if backend == "comfy_node":
        if require_vision:
            info = detect_text_generator(snapshot, timeline_id)
            if info is None or not info.get("supports_images"):
                ctype = info.get("class_type") if isinstance(info, dict) else "unknown"
                raise ValueError(f"Wired text_generator node ({ctype}) does not support image inputs.")
        comfy_images = images if effective_settings.get("pictures", True) else ()
        built_prompt, node_id, output_slot = build_comfy_prompt(
            snapshot,
            timeline_id,
            system,
            user,
            comfy_images,
            min_max_length=min_max_length,
            seed_offset=seed_offset,
        )
        comfy_client = comfy or story_vram.Comfy()
        report = getattr(job, "report", None)
        texts = await story_inputs.resolve(
            comfy_client,
            built_prompt,
            {"text_generator": [node_id, output_slot]},
            report=report,
            front=True,
        )
        return texts["text_generator"]

    return await _generate_via_http(
        system,
        user,
        images,
        effective_settings=effective_settings,
        comfy=comfy,
        job=job,
        response_format=response_format,
        require_vision=require_vision,
    )
