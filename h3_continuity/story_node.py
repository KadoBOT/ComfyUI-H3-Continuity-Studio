"""Deprecated H3C_Story compatibility shim & one-way legacy extractor.

Story authoring, provider settings, and persistence now live inside H3C_Timeline / Studio.
`H3C_Story` stays registered as a no-op pass-through node solely so saved workflows still load
without missing-node errors, and `extract_legacy_story()` migrates legacy inputs into Studio once.
`H3C_StoryTurn` remains active for localhost HTTP GPU turn-taking (`story_vram.py`)."""

import copy
import json

from comfy_api.latest import io

from . import nodes as continuity
from . import story_vram, story_writer, validation
from . import timeline as rules

from .node_contracts import StoryType
SCOPES = ["empty boxes", "every unrendered box"]
LINKS = "Text, Custom Combo or any other nodes."
THINKING = ["off", "minimal", "low", "medium", "high", "xhigh", "max"]
WRITING_MODES = ["fast", "reviewed (slow)", "guide checked (fast)", "guide enforced (experimental)"]
LEGACY_DESCRIPTION_SLOTS = tuple(rules.AUDIO_SLOTS) + tuple(rules.VIDEO_SLOTS) + tuple(rules.VIDEO_AUDIO_SLOTS)
_TEXT_NODE_TYPES = frozenset({
    "PrimitiveString",
    "PrimitiveStringMultiline",
    "String",
    "Text",
    "Note",
})


def _is_api_link(value) -> bool:
    return (
        isinstance(value, (list, tuple))
        and len(value) == 2
        and isinstance(value[1], int)
        and not isinstance(value[1], bool)
    )


def _ui_links_by_id(workflow: dict) -> dict:
    links = {}
    raw = workflow.get("links")
    if isinstance(raw, dict):
        for lid, item in raw.items():
            if isinstance(item, dict):
                links[str(lid)] = item
            elif isinstance(item, list) and len(item) >= 5:
                links[str(lid)] = {
                    "id": item[0],
                    "origin_id": item[1],
                    "origin_slot": item[2],
                    "target_id": item[3],
                    "target_slot": item[4],
                }
    elif isinstance(raw, list):
        for item in raw:
            if isinstance(item, list) and len(item) >= 5:
                links[str(item[0])] = {
                    "id": item[0],
                    "origin_id": item[1],
                    "origin_slot": item[2],
                    "target_id": item[3],
                    "target_slot": item[4],
                }
            elif isinstance(item, dict) and item.get("id") is not None:
                links[str(item["id"])] = item
    return links


def _ui_resolve_text(node_id, nodes_by_id: dict, links_by_id: dict, depth: int = 0) -> str:
    if depth > 8:
        return ""
    node = nodes_by_id.get(str(node_id))
    if not isinstance(node, dict):
        return ""
    named = node.get("widgets_values_named")
    if isinstance(named, dict):
        for key in ("value", "text", "string"):
            if isinstance(named.get(key), str):
                return named[key]
    values = node.get("widgets_values")
    if isinstance(values, list) and values and isinstance(values[0], str):
        return values[0]
    for port in node.get("inputs") or ():
        if isinstance(port, dict) and port.get("link") is not None:
            wire = links_by_id.get(str(port["link"]))
            if wire:
                resolved = _ui_resolve_text(wire.get("origin_id"), nodes_by_id, links_by_id, depth + 1)
                if resolved:
                    return resolved
    return ""


def _api_resolve_text(prompt: dict, value, depth: int = 0) -> str:
    if depth > 8 or value is None:
        return ""
    if isinstance(value, str):
        return value
    if _is_api_link(value):
        origin = prompt.get(str(value[0]))
        if not isinstance(origin, dict):
            return ""
        inputs = origin.get("inputs") if isinstance(origin.get("inputs"), dict) else {}
        for key in ("value", "text", "string"):
            if key in inputs:
                return _api_resolve_text(prompt, inputs[key], depth + 1)
    return ""


_SCHEMA_WIDGET_ORDER = (
    "idea",
    "base_url",
    "model",
    "pictures",
    "scope",
    "state",
    "free_vram",
    "total_seconds",
    "thinking",
    "writing_mode",
    "vision_base_url",
    "vision_model",
    "template",
    "story_thinking",
    "idea_images",
    "story_model",
    "story_base_url",
)


def _ui_widget_map(node: dict, nodes_by_id: dict, links_by_id: dict) -> dict:
    values = {}
    named = node.get("widgets_values_named")
    if isinstance(named, dict):
        values.update(named)
    ports = [p for p in (node.get("inputs") or ()) if isinstance(p, dict) and p.get("widget")]
    raw_list = node.get("widgets_values") if isinstance(node.get("widgets_values"), list) else []
    for index, port in enumerate(ports):
        wname = (port.get("widget") or {}).get("name")
        if wname and index < len(raw_list) and wname not in values:
            values[wname] = raw_list[index]
    if not ports and raw_list:
        for index, wname in enumerate(_SCHEMA_WIDGET_ORDER):
            if index < len(raw_list) and wname not in values:
                values[wname] = raw_list[index]
    for port in node.get("inputs") or ():
        if not isinstance(port, dict) or port.get("link") is None:
            continue
        pname = (port.get("widget") or {}).get("name") or port.get("name")
        if not pname:
            continue
        wire = links_by_id.get(str(port["link"]))
        if not wire:
            continue
        resolved = _ui_resolve_text(wire.get("origin_id"), nodes_by_id, links_by_id)
        if resolved:
            values[pname] = resolved
    return values


def _parse_json_safe(value, expected_type):
    if isinstance(value, expected_type):
        return copy.deepcopy(value)
    if isinstance(value, str) and value.strip():
        try:
            parsed = json.loads(value)
        except ValueError:
            return expected_type()
        if isinstance(parsed, expected_type):
            return parsed
    return expected_type()


def _normalize_descriptions(raw_values: dict, *, api_prompt: dict | None = None) -> dict:
    descriptions = {}
    nested = raw_values.get("descriptions")
    if isinstance(nested, dict):
        for slot, val in nested.items():
            if slot in LEGACY_DESCRIPTION_SLOTS:
                text = _api_resolve_text(api_prompt, val) if api_prompt is not None else (val if isinstance(val, str) else "")
                text = text.strip()
                if text:
                    descriptions[slot] = {"text": text, "source": "legacy_h3c_story", "format": "manual"}
    for key, val in raw_values.items():
        if not isinstance(key, str):
            continue
        slot = key[len("descriptions."):] if key.startswith("descriptions.") else key
        if slot in LEGACY_DESCRIPTION_SLOTS and slot not in descriptions:
            text = _api_resolve_text(api_prompt, val) if api_prompt is not None else (val if isinstance(val, str) else "")
            text = text.strip()
            if text:
                descriptions[slot] = {"text": text, "source": "legacy_h3c_story", "format": "manual"}
    return descriptions


def _build_extracted(story_node_id: str, values: dict, *, api_prompt: dict | None = None) -> dict:
    def _text(key: str) -> str:
        val = values.get(key)
        if api_prompt is not None:
            return _api_resolve_text(api_prompt, val).strip()
        return val.strip() if isinstance(val, str) else ""

    state = _parse_json_safe(values.get("state"), dict)
    raw_idea_images = _parse_json_safe(values.get("idea_images"), list)
    idea_images = [item for item in raw_idea_images if isinstance(item, dict)]

    outline = []
    beats = {}
    for row in state.get("outline") or ():
        if not isinstance(row, dict):
            continue
        box_id = str(row.get("box") or "").strip()
        beat = str(row.get("beat") or "").strip()
        if box_id and beat:
            outline.append({"box": box_id, "beat": beat})
            beats[box_id] = beat

    story = {
        "title": str(state.get("title") or "").strip(),
        "premise": _text("idea"),
        "rules": _text("guide"),
        "template": _text("template"),
        "idea_images": idea_images,
        "continuity_notes": str(state.get("sheet") or "").strip(),
    }

    reference_descriptions = _normalize_descriptions(values, api_prompt=api_prompt)

    ai_settings = {}
    base_url = _text("base_url")
    model = _text("model")
    if base_url:
        ai_settings["base_url"] = base_url
    if model:
        ai_settings["model"] = model
    if isinstance(values.get("pictures"), bool):
        ai_settings["pictures"] = values["pictures"]
    thinking = _text("thinking").lower()
    if thinking in THINKING:
        ai_settings["thinking"] = thinking

    return {
        "story_node_id": str(story_node_id),
        "story": story,
        "reference_descriptions": reference_descriptions,
        "outline": outline,
        "beats": beats,
        "ai_settings": ai_settings,
    }


def extract_legacy_story(workflow, timeline_id=None) -> dict:
    """One-way best-effort extractor from a legacy H3C_Story node (UI workflow or API prompt dict).

    Migrates `idea`, `guide`, `idea_images`, `descriptions` (`@audioN`/`@videoN`/`@video_audioN`),
    `base_url`, `model`, `template`, and `state.outline` into Studio once. Returns `{}` if no
    matching `H3C_Story` node exists in `workflow`.
    """
    if not isinstance(workflow, dict) or not workflow:
        return {}

    target_tl = str(timeline_id).strip() if timeline_id is not None and str(timeline_id).strip() else None

    # UI workflow format: {"nodes": [...], "links": [...]}
    if isinstance(workflow.get("nodes"), list):
        nodes_list = [n for n in workflow["nodes"] if isinstance(n, dict)]
        nodes_by_id = {str(n.get("id")): n for n in nodes_list if n.get("id") is not None}
        links_by_id = _ui_links_by_id(workflow)
        story_nodes = [n for n in nodes_list if n.get("type") == "H3C_Story"]
        if not story_nodes:
            return {}

        chosen = None
        if target_tl is not None:
            tl_node = nodes_by_id.get(target_tl)
            if isinstance(tl_node, dict):
                story_port = next((p for p in (tl_node.get("inputs") or ()) if isinstance(p, dict) and p.get("name") == "story"), None)
                if story_port and story_port.get("link") is not None:
                    wire = links_by_id.get(str(story_port["link"]))
                    if wire:
                        candidate = nodes_by_id.get(str(wire.get("origin_id")))
                        if isinstance(candidate, dict) and candidate.get("type") == "H3C_Story":
                            chosen = candidate
            if chosen is None:
                for node in story_nodes:
                    wmap = _ui_widget_map(node, nodes_by_id, links_by_id)
                    state = _parse_json_safe(wmap.get("state"), dict)
                    if str(state.get("timeline") or "") == target_tl:
                        chosen = node
                        break
        if chosen is None and len(story_nodes) == 1:
            chosen = story_nodes[0]
        if chosen is None:
            return {}
        wmap = _ui_widget_map(chosen, nodes_by_id, links_by_id)
        return _build_extracted(str(chosen.get("id")), wmap)

    # API prompt format: {"1": {"class_type": "H3C_Story", "inputs": {...}}, ...}
    story_entries = [
        (str(nid), node)
        for nid, node in workflow.items()
        if isinstance(node, dict) and node.get("class_type") == "H3C_Story"
    ]
    if not story_entries:
        return {}

    chosen_entry = None
    if target_tl is not None:
        tl_node = workflow.get(target_tl)
        if isinstance(tl_node, dict):
            link = (tl_node.get("inputs") or {}).get("story")
            if _is_api_link(link):
                linked = workflow.get(str(link[0]))
                if isinstance(linked, dict) and linked.get("class_type") == "H3C_Story":
                    chosen_entry = (str(link[0]), linked)
        if chosen_entry is None:
            for nid, node in story_entries:
                state = _parse_json_safe((node.get("inputs") or {}).get("state"), dict)
                if str(state.get("timeline") or "") == target_tl:
                    chosen_entry = (nid, node)
                    break
    if chosen_entry is None and len(story_entries) == 1:
        chosen_entry = story_entries[0]
    if chosen_entry is None:
        return {}

    nid, node = chosen_entry
    return _build_extracted(nid, node.get("inputs") or {}, api_prompt=workflow)


def apply_legacy_story(timeline_dict: dict, extracted: dict) -> bool:
    """Merge `extracted` legacy story data into `timeline_dict` without overwriting existing Studio edits."""
    if not isinstance(timeline_dict, dict) or not isinstance(extracted, dict) or not extracted:
        return False
    changed = False
    src_story = extracted.get("story")
    if isinstance(src_story, dict):
        target_story = timeline_dict.get("story")
        if not isinstance(target_story, dict):
            target_story = {}
            timeline_dict["story"] = target_story
        for key in ("title", "premise", "rules", "template", "continuity_notes"):
            val = src_story.get(key)
            if isinstance(val, str) and val.strip() and not str(target_story.get(key) or "").strip():
                target_story[key] = val.strip()
                changed = True
        if src_story.get("idea_images") and not target_story.get("idea_images"):
            target_story["idea_images"] = copy.deepcopy(src_story["idea_images"])
            changed = True

    src_refs = extracted.get("reference_descriptions")
    if isinstance(src_refs, dict) and src_refs:
        target_refs = timeline_dict.setdefault("reference_descriptions", {})
        for slot, entry in src_refs.items():
            if slot not in target_refs and isinstance(entry, dict) and entry.get("text"):
                target_refs[slot] = copy.deepcopy(entry)
                changed = True

    beats = extracted.get("beats")
    if isinstance(beats, dict) and beats and isinstance(timeline_dict.get("boxes"), list):
        for box in timeline_dict["boxes"]:
            if isinstance(box, dict):
                bid = str(box.get("id") or "")
                if bid in beats and not str(box.get("beat") or "").strip():
                    box["beat"] = beats[bid]
                    changed = True

    return changed


class H3C_Story(io.ComfyNode):
    @classmethod
    def define_schema(cls):
        return io.Schema(
            node_id="H3C_Story",
            display_name="H3 Story (Deprecated)",
            category=continuity.CATEGORY,
            description="Deprecated: Story now lives in Studio; settings are migrated automatically. "
                        "Kept as a no-op compatibility shim so saved workflows continue to load.",
            is_deprecated=True,
            inputs=[
                io.String.Input("idea", default="", multiline=True, tooltip="Legacy idea (migrated into Studio Story)."),
                io.String.Input("guide", optional=True, force_input=True,
                                tooltip="Legacy guide (migrated into Studio Story Rules)."),
                io.Autogrow.Input("descriptions", optional=True,
                                  template=io.Autogrow.TemplateNames(io.String.Input("description"),
                                                                     names=rules.AUDIO_SLOTS + rules.VIDEO_SLOTS + rules.VIDEO_AUDIO_SLOTS, min=0),
                                  tooltip="Legacy audio/video descriptions (migrated into Timeline reference descriptions)."),
                io.String.Input("base_url", default="https://api.openai.com/v1", advanced=True, display_name="Box API URL",
                                tooltip="Legacy API URL (migrated into Studio AI Settings)."),
                io.String.Input("model", default="", advanced=True, display_name="Box writing model",
                                tooltip="Legacy model ID (migrated into Studio AI Settings)."),
                io.Boolean.Input("pictures", default=True,
                                 tooltip="Legacy Send pictures flag (migrated into Studio AI Settings)."),
                io.Combo.Input("scope", options=SCOPES, default=SCOPES[0],
                               tooltip="Legacy scope setting (retired)."),
                io.String.Input("state", default="{}", multiline=True, tooltip="Legacy story state (migrated once into Studio)."),
                io.Boolean.Input("free_vram", default=True, advanced=True,
                                 tooltip="Legacy local GPU turn-taking flag."),
                io.Int.Input("total_seconds", default=0, min=0, max=story_writer.MAX_TOTAL_SECONDS, step=1,
                             tooltip="Legacy target duration setting."),
                io.Combo.Input("thinking", options=THINKING, default="medium", advanced=True,
                               tooltip="Legacy reasoning effort setting."),
                io.Combo.Input("writing_mode", options=WRITING_MODES, default=WRITING_MODES[0],
                               tooltip="Retired setting kept for saved-workflow compatibility."),
                io.String.Input("vision_base_url", default="", advanced=True,
                                tooltip="Legacy Vision API URL (retired)."),
                io.String.Input("vision_model", default="", advanced=True,
                                tooltip="Legacy Vision model (retired)."),
                io.String.Input("template", default="", advanced=True,
                                tooltip="Legacy template ID (migrated into Studio Story)."),
                io.Combo.Input("story_thinking", options=["same as boxes", *THINKING], default="same as boxes",
                               advanced=True, tooltip="Legacy initial story thinking setting."),
                io.String.Input("idea_images", default="[]", optional=True, advanced=True,
                                tooltip="Legacy idea images (migrated into Studio Story)."),
                io.String.Input("story_model", default="", optional=True, advanced=True,
                                display_name="Initial story model",
                                tooltip="Legacy initial story model (retired)."),
                io.String.Input("story_base_url", default="", optional=True, advanced=True,
                                display_name="Story API URL",
                                tooltip="Legacy Story API URL (retired)."),
            ],
            outputs=[StoryType.Output(display_name="story")],
        )

    @classmethod
    def execute(cls, idea, base_url, model, pictures, scope, state, free_vram=True, total_seconds=0,
                thinking="medium", guide=None, descriptions=None, writing_mode=WRITING_MODES[0],
                vision_base_url="", vision_model="", template="", story_thinking="same as boxes",
                idea_images="[]", story_model="", story_base_url="") -> io.NodeOutput:
        return io.NodeOutput(None)


class H3C_StoryTurn(io.ComfyNode):
    @classmethod
    def define_schema(cls):
        return io.Schema(
            node_id=story_vram.TURN,
            display_name="H3 Story turn",
            category=continuity.CATEGORY,
            description="Holds ComfyUI's queue while H3 Story writes with a model on this PC. Write queues it; cancel "
                        "it to stop that Write.",
            inputs=[io.String.Input("write")],
            is_output_node=True,
            is_dev_only=True,
            not_idempotent=True,
        )

    @classmethod
    def validate_inputs(cls, write=None, **kwargs):
        return validation.first_error(
            validation.validate_non_empty_text(write, label="write", node="H3 Story turn"),
        )

    @classmethod
    async def execute(cls, write) -> io.NodeOutput:
        await story_vram.hold(write)
        return io.NodeOutput()


class H3C_ReleaseLocalAI(io.ComfyNode):
    @classmethod
    def define_schema(cls):
        return io.Schema(
            node_id=story_vram.RELEASE,
            display_name="H3 Release local AI",
            category=continuity.CATEGORY,
            description="Frees VRAM held by a local AI server before an upcoming GPU job when headroom is tight.",
            inputs=[io.String.Input("release_id")],
            is_output_node=True,
            is_dev_only=True,
            not_idempotent=True,
        )

    @classmethod
    def validate_inputs(cls, release_id=None, **kwargs):
        return validation.first_error(
            validation.validate_non_empty_text(release_id, label="release_id", node="H3 Release local AI"),
        )

    @classmethod
    async def execute(cls, release_id) -> io.NodeOutput:
        await story_vram.release_for_gate(release_id)
        return io.NodeOutput()
