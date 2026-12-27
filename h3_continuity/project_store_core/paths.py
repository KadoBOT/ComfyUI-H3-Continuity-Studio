"""Project store submodule: paths."""

import copy
import datetime
import folder_paths
import hashlib
import json
import os
import re
from .. import store
from .. import studio_db
import tempfile
import threading
from .. import timing

LOCK = threading.RLock()


_ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}")


_CURRENT_FILE = "current.json"


_SNAPSHOT_FILE = "workflow_snapshot.json"


_CHECKPOINTS_DIR = "checkpoints"


_AI_SETTINGS_FILE = "_ai_settings.json"


_IMAGE_DESCRIPTIONS_FILE = "_image_descriptions.json"


_MAX_TITLE = 120


def projects_root() -> str:
    """Root directory for unified Studio projects (user/__system/h3c_projects)."""
    return folder_paths.get_system_user_directory("h3c_projects")


def read_json(path: str, default=None):
    """Read a UTF-8 JSON file, returning `default` if the file does not exist."""
    try:
        with open(path, encoding="utf-8-sig") as handle:
            return json.load(handle)
    except FileNotFoundError:
        return default


def write_json(path: str, data) -> None:
    """Atomically write `data` as UTF-8 JSON via mkstemp + fsync + os.replace."""
    parent = os.path.dirname(os.path.abspath(path))
    os.makedirs(parent, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(dir=parent, suffix=".tmp")
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            json.dump(data, handle, ensure_ascii=False, allow_nan=False, indent=2)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def _validate_id(value: str, label: str = "project_id") -> str:
    if (
        not isinstance(value, str)
        or not _ID_RE.fullmatch(value)
        or value in (".", "..")
        or value.endswith(".")
    ):
        raise ValueError(f"Invalid {label}: {value!r}")
    return value


def _validate_sequence(sequence) -> str:
    if not isinstance(sequence, str):
        raise ValueError("Sequence name must be a non-empty string.")
    return store.validate_name(sequence)


def _normalize_timeline(timeline) -> dict:
    if timeline is None:
        return {}
    if isinstance(timeline, str):
        parsed = json.loads(timeline or "{}")
    elif isinstance(timeline, dict):
        parsed = timeline
    else:
        raise ValueError("Project timeline must be a JSON object or JSON string.")
    if not isinstance(parsed, dict):
        raise ValueError("Project timeline must be a JSON object.")
    return copy.deepcopy(parsed)


def _normalize_title(title, default: str = "Untitled project") -> str:
    if title is None:
        return default
    if not isinstance(title, str):
        raise ValueError("Project title must be a string.")
    cleaned = title.strip()
    if len(cleaned) > _MAX_TITLE:
        raise ValueError("Project title must be at most 120 characters.")
    return cleaned or default


def _encode_json(value) -> str:
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def _canonical_json(value) -> str:
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"), sort_keys=True)


def _compute_disk_sig(
    project_id: str,
    title: str,
    sequence: str,
    revision: int,
    timeline_json: str,
    story_settings_json: str,
) -> str:
    payload = json.dumps(
        [project_id, title, sequence, int(revision), timeline_json, story_settings_json],
        ensure_ascii=False,
        separators=(",", ":"),
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def _project_metrics(timeline: dict) -> tuple[int, float]:
    boxes = timeline.get("boxes") if isinstance(timeline, dict) and isinstance(timeline.get("boxes"), list) else []
    total_frames = sum(
        int(b.get("frames") or 0)
        for b in boxes
        if isinstance(b, dict) and isinstance(b.get("frames"), (int, float))
    )
    duration_s = round(total_frames / timing.FPS, 2) if total_frames > 0 else 0.0
    return len(boxes), duration_s


_extract_fts_body = studio_db._extract_fts_body


def _format_checkpoint_ts(value) -> str:
    if isinstance(value, (int, float)):
        return datetime.datetime.fromtimestamp(float(value), tz=datetime.timezone.utc).isoformat(
            timespec="microseconds"
        )
    if isinstance(value, str):
        return value
    return ""


def _parse_checkpoint_ts(value, fallback: float) -> float:
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str) and value.strip():
        try:
            dt = datetime.datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=datetime.timezone.utc)
            return dt.timestamp()
        except ValueError:
            pass
    return float(fallback)


def _row_to_current_dict(row) -> dict:
    tl_raw = row["timeline_json"] or "{}"
    ss_raw = row["story_settings_json"] or "{}"
    try:
        timeline = json.loads(tl_raw)
        if not isinstance(timeline, dict):
            timeline = {}
    except ValueError:
        timeline = {}
    try:
        story_settings = json.loads(ss_raw)
        if not isinstance(story_settings, dict):
            story_settings = {}
    except ValueError:
        story_settings = {}
    sig = _compute_disk_sig(
        row["id"],
        row["title"],
        row["sequence"],
        int(row["revision"]),
        tl_raw,
        ss_raw,
    )
    return {
        "version": 1,
        "id": row["id"],
        "title": row["title"],
        "sequence": row["sequence"],
        "updated": float(row["updated"]),
        "revision": int(row["revision"]),
        "timeline": timeline,
        "story_settings": story_settings,
        "disk_sig": sig,
    }


def _collect_timeline_source_takes(timeline, out: set[str]) -> None:
    """Collect immutable `created` IDs referenced via box.source_take, box.audio_source_take, box.freeze.source_take, and patch.source_take."""
    if not isinstance(timeline, dict):
        return
    boxes = timeline.get("boxes")
    if not isinstance(boxes, list):
        return
    for box in boxes:
        if not isinstance(box, dict):
            continue
        source_take = box.get("source_take")
        if isinstance(source_take, str) and source_take.strip():
            out.add(source_take.strip())
        audio_source_take = box.get("audio_source_take")
        if isinstance(audio_source_take, str) and audio_source_take.strip():
            out.add(audio_source_take.strip())
        freeze = box.get("freeze")
        if isinstance(freeze, dict):
            f_take = freeze.get("source_take")
            if isinstance(f_take, str) and f_take.strip():
                out.add(f_take.strip())
        box_patches = box.get("patches")
        if isinstance(box_patches, list):
            for patch in box_patches:
                if not isinstance(patch, dict):
                    continue
                p_take = patch.get("source_take")
                if isinstance(p_take, str) and p_take.strip():
                    out.add(p_take.strip())


def referenced_takes(sequence) -> set[str]:
    """Return immutable entry['created'] IDs referenced by any project or checkpoint for `sequence` via O(log N) index."""
    if not isinstance(sequence, str) or not sequence.strip():
        return set()
    try:
        target = os.path.normcase(store.validate_name(sequence))
    except ValueError:
        return set()
    with LOCK, studio_db.connect() as db:
        rows = db.execute(
            "SELECT DISTINCT entry_created FROM project_take_refs WHERE sequence = ?",
            (target,),
        ).fetchall()
        return {row["entry_created"] for row in rows if row["entry_created"]}


def _legacy_widget_values(node: dict) -> dict:
    found = {}
    named = node.get("widgets_values_named")
    if isinstance(named, dict):
        found.update(named)
    ports = [port for port in node.get("inputs", []) if isinstance(port, dict) and port.get("widget")]
    values = node.get("widgets_values") if isinstance(node.get("widgets_values"), list) else []
    for index, port in enumerate(ports):
        wname = port.get("widget", {}).get("name")
        if wname and index < len(values) and wname not in found:
            found[wname] = values[index]
    return found

