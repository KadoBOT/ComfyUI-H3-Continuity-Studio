"""Project store submodule: legacy_extract."""

import copy
import hashlib
import json
import os
import re
from .. import store
import unicodedata
from .paths import (
    _compute_disk_sig,
    _encode_json,
    _legacy_widget_values,
    _normalize_timeline,
    _normalize_title,
    _project_metrics,
    read_json,
)
from .index import (
    _sync_take_refs_in_tx,
    _upsert_meta_and_fts_in_tx,
)

def _legacy_key(kind: str, graph: str, node: str) -> str:
    return hashlib.sha256(json.dumps([kind, graph, node]).encode()).hexdigest()


def _legacy_overlay(workflow: dict, fields: dict) -> dict:
    if not fields:
        return workflow
    wf = copy.deepcopy(workflow)
    for node in wf.get("nodes", []):
        if not isinstance(node, dict) or node.get("type") not in ("H3C_Story", "H3C_Timeline"):
            continue
        ports = [port for port in node.get("inputs", []) if isinstance(port, dict) and port.get("widget")]
        values = node.get("widgets_values") if isinstance(node.get("widgets_values"), list) else []
        for index, port in enumerate(ports):
            wname = port.get("widget", {}).get("name")
            key = f"{node.get('id')}/{node.get('type')}/{wname}"
            if key in fields and index < len(values):
                values[index] = fields[key]
                if isinstance(node.get("widgets_values_named"), dict):
                    node["widgets_values_named"][wname] = fields[key]
    return wf


_LEGACY_REVISION_TAG_RE = re.compile(r"(?:\s*[·•]\s*r\d+)+$", re.IGNORECASE)


def _legacy_story_group_keys(title: str) -> list[str]:
    raw = str(title or "").strip()
    if not raw:
        return []
    basic = re.sub(r"\s+", " ", raw).lower()
    keys = [basic]
    norm = " ".join(unicodedata.normalize("NFKC", raw).split())
    stripped = (_LEGACY_REVISION_TAG_RE.sub("", norm).strip() or norm).lower()
    if stripped not in keys:
        keys.append(stripped)
    return keys


def _extract_legacy_project_fields(
    value: dict,
    *,
    overlay_fields: dict | None = None,
    timeline_node_id: str = "",
) -> tuple[str, str, dict, dict, dict | None]:
    """Extract (title, sequence, timeline, story_settings, workflow) from an h3-library value dict."""
    workflow = value.get("workflow") if isinstance(value.get("workflow"), dict) else None
    graph = value.get("graph")
    if workflow and overlay_fields and not value.get("checkpoint_name"):
        workflow = _legacy_overlay(workflow, overlay_fields)

    story_id = str(value.get("story") or "")
    story_widgets, tl_widgets = {}, {}
    if workflow and isinstance(workflow.get("nodes"), list):
        story_node = next(
            (n for n in workflow["nodes"] if isinstance(n, dict) and n.get("type") == "H3C_Story" and str(n.get("id")) == story_id),
            None,
        ) or next((n for n in workflow["nodes"] if isinstance(n, dict) and n.get("type") == "H3C_Story"), None)
        if story_node:
            story_widgets = _legacy_widget_values(story_node)

        story_state_raw = story_widgets.get("state")
        try:
            story_state = json.loads(story_state_raw) if isinstance(story_state_raw, str) else (story_state_raw or {})
        except ValueError:
            story_state = {}
        if not isinstance(story_state, dict):
            story_state = {}

        tl_id = str(story_state.get("timeline") or timeline_node_id or "")
        tl_node = next(
            (n for n in workflow["nodes"] if isinstance(n, dict) and n.get("type") == "H3C_Timeline" and str(n.get("id")) == tl_id),
            None,
        ) or next((n for n in workflow["nodes"] if isinstance(n, dict) and n.get("type") == "H3C_Timeline"), None)
        if tl_node:
            tl_widgets = _legacy_widget_values(tl_node)
    else:
        story_state = {}

    raw_tl = tl_widgets.get("timeline") or value.get("timeline") or {}
    try:
        timeline = _normalize_timeline(raw_tl)
    except ValueError:
        timeline = {}

    raw_seq = value.get("sequence") or tl_widgets.get("name") or "timeline"
    try:
        sequence = store.validate_name(str(raw_seq))
    except ValueError:
        sequence = "timeline"

    job_result = ((value.get("job") or {}).get("view") or {}).get("result") or {}
    tl_story_title = (
        (timeline.get("story") or {}).get("title")
        if isinstance(timeline.get("story"), dict)
        else None
    )
    title = _normalize_title(
        story_state.get("title")
        or (job_result.get("title") if isinstance(job_result, dict) else None)
        or value.get("title")
        or tl_story_title
        or sequence,
        default="Untitled project",
    )

    # Preserve Story metadata inside timeline["story"] without clobbering existing keys.
    story_block = dict(timeline["story"]) if isinstance(timeline.get("story"), dict) else {}
    if title and not story_block.get("title"):
        story_block["title"] = title
    idea = story_widgets.get("idea")
    if isinstance(idea, str) and idea.strip() and not story_block.get("premise"):
        story_block["premise"] = idea
    guide = story_widgets.get("guide")
    if isinstance(guide, str) and guide.strip() and not story_block.get("rules"):
        story_block["rules"] = guide
    template = story_widgets.get("template")
    if isinstance(template, str) and template.strip() and not story_block.get("template"):
        story_block["template"] = template
    raw_idea_images = story_widgets.get("idea_images")
    parsed_idea_images = None
    if isinstance(raw_idea_images, list):
        parsed_idea_images = raw_idea_images
    elif isinstance(raw_idea_images, str) and raw_idea_images.strip():
        try:
            decoded_images = json.loads(raw_idea_images)
            if isinstance(decoded_images, list):
                parsed_idea_images = decoded_images
        except ValueError:
            parsed_idea_images = None
    if parsed_idea_images and not story_block.get("idea_images"):
        story_block["idea_images"] = copy.deepcopy(parsed_idea_images)
    sheet = story_state.get("sheet")
    if isinstance(sheet, str) and sheet.strip() and not story_block.get("continuity_notes"):
        story_block["continuity_notes"] = sheet
    if story_block:
        timeline["story"] = story_block

    # Carry per-box beat from story_state["outline"] into matching timeline["boxes"] when box lacks beat.
    outline = story_state.get("outline")
    boxes = timeline.get("boxes")
    if isinstance(outline, list) and isinstance(boxes, list):
        beats_by_id: dict[str, str] = {}
        for item in outline:
            if not isinstance(item, dict):
                continue
            bid = item.get("box") or item.get("id")
            beat = item.get("beat")
            if isinstance(bid, str) and bid and isinstance(beat, str) and beat.strip():
                beats_by_id[bid] = beat
        if beats_by_id:
            for box_item in boxes:
                if not isinstance(box_item, dict):
                    continue
                bid = box_item.get("id")
                if isinstance(bid, str) and bid in beats_by_id and not box_item.get("beat"):
                    box_item["beat"] = beats_by_id[bid]

    story_settings = {}
    for field in ("idea", "guide", "idea_images", "template", "base_url", "model", "descriptions"):
        if field in story_widgets and story_widgets[field] not in (None, ""):
            story_settings[field] = story_widgets[field]
    if graph:
        story_settings["legacy_graph"] = str(graph)

    return title, sequence, timeline, story_settings, workflow


def _extract_legacy_project(value: dict, legacy_dir: str) -> tuple[str, str, dict, dict, dict | None]:
    """Extract (title, sequence, timeline, story_settings, workflow) from an on-disk h3c_state record."""
    overlay_fields = None
    graph = value.get("graph")
    if graph and not value.get("checkpoint_name"):
        overlay_path = os.path.join(legacy_dir, _legacy_key("workflow", str(graph), "workflow") + ".json")
        overlay_doc = read_json(overlay_path)
        if isinstance(overlay_doc, dict) and isinstance(overlay_doc.get("value"), dict):
            overlay_fields = overlay_doc["value"]
    return _extract_legacy_project_fields(value, overlay_fields=overlay_fields)


def _insert_migrated_project_in_tx(
    db,
    *,
    pid: str,
    title: str,
    sequence: str,
    revision: int,
    timeline: dict,
    story_settings: dict,
    workflow_snapshot: dict | None,
    created: float,
    updated: float,
    default_origin: str = "studio",
    force_archived: bool | None = None,
    default_custom_title: str = "",
) -> bool:
    tl_json = _encode_json(timeline)
    ss_json = _encode_json(story_settings)
    box_count, duration_s = _project_metrics(timeline)
    checkpoint_name = (
        str(story_settings.get("legacy_checkpoint_name") or "")
        if isinstance(story_settings, dict)
        else ""
    )
    disk_sig = _compute_disk_sig(pid, title, sequence, revision, tl_json, ss_json)
    snap_json = _encode_json(workflow_snapshot) if isinstance(workflow_snapshot, dict) else None
    cur = db.execute(
        """
        INSERT OR IGNORE INTO projects
            (id, title, sequence, revision, disk_sig, box_count, duration_s, checkpoint_name,
             timeline_json, story_settings_json, workflow_snapshot_json, created, updated)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            pid,
            title,
            sequence,
            revision,
            disk_sig,
            box_count,
            duration_s,
            checkpoint_name,
            tl_json,
            ss_json,
            snap_json,
            created,
            updated,
        ),
    )
    if cur.rowcount == 0:
        return False
    _sync_take_refs_in_tx(
        db,
        owner_kind="project",
        owner_id=pid,
        sequence=sequence,
        timeline=timeline,
    )
    _upsert_meta_and_fts_in_tx(
        db,
        project_id=pid,
        title=title,
        sequence=sequence,
        timeline=timeline,
        story_settings=story_settings,
        updated=updated,
        created=created,
        default_origin=default_origin,
        force_archived=force_archived,
        default_custom_title=default_custom_title,
    )
    return True

