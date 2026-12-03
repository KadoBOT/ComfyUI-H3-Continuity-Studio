"""Unified project library query, organization, duplicate/empty detection, and bulk actions."""

from __future__ import annotations

import time
from typing import Any

from . import saved_state, story_library, story_names, studio_db
from .timeline_api.contracts import APIError

VALID_VIEWS = ("active", "pinned", "archived", "trash", "duplicates", "empty", "all")
VALID_SORTS = ("updated", "created", "title", "clips")
VALID_BULK_ACTIONS = ("archive", "unarchive", "trash", "restore", "delete", "move")
MAX_TITLE = 120


def _norm_title(title: str) -> str:
    return " ".join(str(title or "").strip().lower().split())


def _is_empty(item: dict[str, Any]) -> bool:
    return item["trashed_at"] is None and item["boxes"] == 0 and (item["rendered"] or 0) == 0


def _annotate_duplicates(items: list[dict[str, Any]]) -> None:
    """Mark non-trashed projects that share content_hash OR normalized (title, boxes > 0)."""
    active_indices = [i for i, item in enumerate(items) if item["trashed_at"] is None]
    for item in items:
        item["is_duplicate"] = False
        item["duplicate_group"] = ""
    if len(active_indices) < 2:
        return

    parent = {i: i for i in active_indices}

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a: int, b: int) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[max(ra, rb)] = min(ra, rb)

    by_hash: dict[str, int] = {}
    by_title_boxes: dict[tuple[str, int], int] = {}
    for i in active_indices:
        item = items[i]
        chash = item.get("_content_hash") or ""
        if chash:
            if chash in by_hash:
                union(by_hash[chash], i)
            else:
                by_hash[chash] = i
        if item["boxes"] > 0:
            tkey = (_norm_title(item["title"]), int(item["boxes"]))
            if tkey[0]:
                if tkey in by_title_boxes:
                    union(by_title_boxes[tkey], i)
                else:
                    by_title_boxes[tkey] = i

    groups: dict[int, list[int]] = {}
    for i in active_indices:
        groups.setdefault(find(i), []).append(i)

    for members in groups.values():
        if len(members) < 2:
            continue
        # Stable deterministic group key across calls.
        nonzero = [
            (_norm_title(items[i]["title"]), int(items[i]["boxes"]))
            for i in members
            if items[i]["boxes"] > 0 and _norm_title(items[i]["title"])
        ]
        if nonzero:
            nt, nb = min(nonzero)
            group_key = f"title:{nt}:{nb}"
        else:
            hashes = [items[i].get("_content_hash") or "" for i in members if items[i].get("_content_hash")]
            group_key = f"hash:{min(hashes)[:16]}" if hashes else f"group:{min(items[i]['id'] for i in members)[:12]}"
        for i in members:
            items[i]["is_duplicate"] = True
            items[i]["duplicate_group"] = group_key


def _load_all_items() -> list[dict[str, Any]]:
    with saved_state.LOCK:
        story_library._legacy()
        entries = studio_db.kv_list_kind("library")
        names = story_names.read()
        meta_map = studio_db.meta_get_many([e["key_hash"] for e in entries])
        rendered_counts: dict[str, int | None] = {}
        items: list[dict[str, Any]] = []
        for entry in entries:
            raw = entry.get("value")
            if not isinstance(raw, dict) or raw.get("format") != "h3-library":
                continue
            identity = entry["key_hash"]
            try:
                value = story_library.load(identity, deleting=True)
                details = story_library._extract_details(value)
            except (OSError, ValueError, KeyError, TypeError, AttributeError):
                continue

            meta = meta_map.get(identity)
            if meta is None:
                meta = story_library.sync_index(identity, value, names=names)
                meta_map[identity] = meta

            title = details["title"]
            alias = names.get(story_library.group_key(title), "") if isinstance(names, dict) else ""
            custom_title = meta.get("custom_title") or ""
            display_title = custom_title or alias or title
            view = details["view"]
            status = (
                "Deletion incomplete — retry"
                if saved_state.deleted(value["graph"])
                else view.get("state", "saved")
            )
            updated = float(value.get("updated") or meta.get("updated") or 0.0)
            created = float(meta.get("created") or updated)
            checkpoint_name = details["checkpoint_name"]
            rendered = story_library._rendered(value["sequence"], rendered_counts)
            items.append(
                {
                    "id": identity,
                    "title": title,
                    "display_title": display_title,
                    "sequence": value["sequence"],
                    "boxes": details["box_count"],
                    "rendered": rendered,
                    "duration_s": details["duration_s"],
                    "updated": updated,
                    "created": created,
                    "folder": meta.get("folder") or "",
                    "pinned": bool(meta.get("pinned")),
                    "archived": bool(meta.get("archived")),
                    "trashed_at": meta.get("trashed_at"),
                    "is_checkpoint": bool(checkpoint_name),
                    "checkpoint_name": checkpoint_name,
                    "is_duplicate": False,
                    "duplicate_group": "",
                    "origin": meta.get("origin") or ("checkpoint" if checkpoint_name else "studio"),
                    "status": status,
                    "_content_hash": meta.get("content_hash") or details["content_hash"],
                }
            )
        _annotate_duplicates(items)
        for item in items:
            item.pop("_content_hash", None)
        return items


def _folders_summary(items: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    if items is None:
        items = _load_all_items()
    counts: dict[str, int] = {}
    for item in items:
        if item["trashed_at"] is None and item["folder"]:
            counts[item["folder"]] = counts.get(item["folder"], 0) + 1
    return [{"name": name, "count": counts.get(name, 0)} for name in studio_db.folders_list()]


def _counts(items: list[dict[str, Any]]) -> dict[str, int]:
    return {
        "active": sum(1 for p in items if p["trashed_at"] is None and not p["archived"]),
        "pinned": sum(1 for p in items if p["trashed_at"] is None and not p["archived"] and p["pinned"]),
        "archived": sum(1 for p in items if p["trashed_at"] is None and p["archived"]),
        "trash": sum(1 for p in items if p["trashed_at"] is not None),
        "duplicates": sum(1 for p in items if p["trashed_at"] is None and p["is_duplicate"]),
        "empty": sum(1 for p in items if _is_empty(p)),
        "all": len(items),
    }


def _substring_match(item: dict[str, Any], query: str) -> bool:
    needle = " ".join(query.strip().lower().split())
    if not needle:
        return True
    haystack = " ".join(
        str(part).lower()
        for part in (
            item.get("display_title", ""),
            item.get("title", ""),
            item.get("sequence", ""),
            item.get("folder", ""),
            item.get("checkpoint_name", ""),
        )
        if part
    )
    return needle in haystack


def _sort_items(
    items: list[dict[str, Any]], *, view: str, sort: str, direction: str
) -> list[dict[str, Any]]:
    reverse = direction != "asc"

    def field_key(item: dict[str, Any]):
        if sort == "title":
            return (item["display_title"].lower(), item["id"])
        if sort == "clips":
            return (item["boxes"], item["updated"], item["id"])
        if sort == "created":
            return (item["created"], item["id"])
        return (item["updated"], item["id"])

    if view == "duplicates":
        grouped: dict[str, list[dict[str, Any]]] = {}
        for item in items:
            grouped.setdefault(item["duplicate_group"], []).append(item)
        for members in grouped.values():
            members.sort(key=lambda p: (p["updated"], p["id"]), reverse=True)
        ordered_groups = sorted(
            grouped.values(),
            key=lambda members: (max(p["updated"] for p in members), members[0]["duplicate_group"]),
            reverse=True,
        )
        return [item for members in ordered_groups for item in members]

    if view == "active":
        pinned = sorted((p for p in items if p["pinned"]), key=field_key, reverse=reverse)
        regular = sorted((p for p in items if not p["pinned"]), key=field_key, reverse=reverse)
        return pinned + regular

    return sorted(items, key=field_key, reverse=reverse)


def _get_item(project_id: str) -> dict[str, Any]:
    for item in _load_all_items():
        if item["id"] == project_id:
            return item
    raise ValueError("This saved story is no longer available.")


def list_projects(
    *,
    q: str = "",
    view: str = "active",
    folder: str = "",
    sort: str = "updated",
    direction: str = "desc",
) -> dict[str, Any]:
    view_norm = (view or "active").strip().lower()
    if view_norm not in VALID_VIEWS:
        view_norm = "active"
    sort_norm = (sort or "updated").strip().lower()
    if sort_norm not in VALID_SORTS:
        sort_norm = "updated"
    dir_norm = (direction or "desc").strip().lower()
    if dir_norm not in ("asc", "desc"):
        dir_norm = "desc"
    folder_norm = " ".join((folder or "").split())

    all_items = _load_all_items()
    counts = _counts(all_items)
    folders = _folders_summary(all_items)

    if view_norm == "active":
        filtered = [p for p in all_items if p["trashed_at"] is None and not p["archived"]]
    elif view_norm == "pinned":
        filtered = [p for p in all_items if p["trashed_at"] is None and not p["archived"] and p["pinned"]]
    elif view_norm == "archived":
        filtered = [p for p in all_items if p["trashed_at"] is None and p["archived"]]
    elif view_norm == "trash":
        filtered = [p for p in all_items if p["trashed_at"] is not None]
    elif view_norm == "duplicates":
        filtered = [p for p in all_items if p["trashed_at"] is None and p["is_duplicate"]]
    elif view_norm == "empty":
        filtered = [p for p in all_items if _is_empty(p)]
    else:
        filtered = list(all_items)

    if folder_norm:
        filtered = [p for p in filtered if p["folder"] == folder_norm]

    q_text = (q or "").strip()
    if q_text:
        fts_hits = set(studio_db.fts_search(q_text))
        filtered = [p for p in filtered if p["id"] in fts_hits or _substring_match(p, q_text)]

    ordered = _sort_items(filtered, view=view_norm, sort=sort_norm, direction=dir_norm)
    return {
        "ok": True,
        "projects": ordered,
        "folders": folders,
        "counts": counts,
    }


def update_meta(
    project_id: str,
    *,
    title: str | None = None,
    folder: str | None = None,
    pinned: bool | None = None,
    archived: bool | None = None,
) -> dict[str, Any]:
    value = story_library.load(project_id, deleting=True)
    custom_title: str | None = None
    if title is not None:
        if not isinstance(title, str):
            raise ValueError("A project title must be text.")
        cleaned = " ".join(title.split())
        if len(cleaned) > MAX_TITLE:
            raise ValueError(f"A project title can have at most {MAX_TITLE} characters.")
        custom_title = cleaned

    studio_db.meta_upsert(
        project_id,
        custom_title=custom_title,
        folder=folder,
        pinned=pinned,
        archived=archived,
    )
    story_library.sync_index(project_id, value)
    return {"ok": True, "project": _get_item(project_id)}


def trash_project(project_id: str) -> dict[str, Any]:
    story_library.load(project_id, deleting=True)
    studio_db.meta_upsert(project_id, trashed_at=time.time())
    return {"ok": True, "project": _get_item(project_id)}


def restore_project(project_id: str) -> dict[str, Any]:
    story_library.load(project_id, deleting=True)
    studio_db.meta_upsert(project_id, trashed_at=None, archived=False)
    return {"ok": True, "project": _get_item(project_id)}


def delete_project(project_id: str, *, delete_media: bool = False) -> dict[str, Any]:
    _ = delete_media  # main always delegates to story_library.delete's safe media cleanup
    story_library.delete(project_id)
    return {"ok": True, "id": project_id}


def duplicate_project(project_id: str) -> dict[str, Any]:
    source = story_library.load(project_id)
    source_meta = studio_db.meta_get(project_id) or {}
    details = story_library._extract_details(source)
    base_title = (source_meta.get("custom_title") or details["title"] or "Untitled story").strip()
    suffix = " (Copy)"
    copy_title = (base_title[: MAX_TITLE - len(suffix)].rstrip() + suffix) if len(base_title) + len(suffix) > MAX_TITLE else (base_title + suffix)
    created = story_library.duplicate(
        source["graph"],
        source["story"],
        source["workflow"],
        source["sequence"],
        title=copy_title,
    )
    new_id = created["id"]
    if source_meta.get("folder"):
        studio_db.meta_upsert(new_id, folder=source_meta["folder"])
        story_library.sync_index(new_id)
    return {"ok": True, "project": _get_item(new_id)}


def bulk_action(
    ids: list[str],
    action: str,
    *,
    folder: str = "",
    delete_media: bool = False,
) -> dict[str, Any]:
    if action not in VALID_BULK_ACTIONS:
        raise ValueError(f"Unknown bulk action: {action}")
    if not isinstance(ids, list):
        raise ValueError("Bulk action requires a list of project IDs.")

    seen: set[str] = set()
    ordered_ids: list[str] = []
    for raw_id in ids:
        pid = str(raw_id)
        if pid not in seen:
            seen.add(pid)
            ordered_ids.append(pid)

    succeeded: list[str] = []
    failed: list[dict[str, str]] = []
    for pid in ordered_ids:
        try:
            if action == "archive":
                update_meta(pid, archived=True)
            elif action == "unarchive":
                update_meta(pid, archived=False)
            elif action == "trash":
                trash_project(pid)
            elif action == "restore":
                restore_project(pid)
            elif action == "move":
                update_meta(pid, folder=folder)
            elif action == "delete":
                delete_project(pid, delete_media=delete_media)
            succeeded.append(pid)
        except (ValueError, OSError, KeyError, TypeError, APIError) as error:
            failed.append({"id": pid, "error": str(error)})

    return {"ok": True, "succeeded": succeeded, "failed": failed}


def manage_folder(action: str, name: str, new_name: str = "") -> dict[str, Any]:
    if action == "create":
        created = studio_db.folder_create(name)
        return {"ok": True, "folder": created, "folders": _folders_summary()}
    if action == "rename":
        renamed = studio_db.folder_rename(name, new_name)
        story_library.sync_all_fts()
        return {"ok": True, "folder": renamed, "folders": _folders_summary()}
    if action == "delete":
        studio_db.folder_delete(name)
        story_library.sync_all_fts()
        return {"ok": True, "folders": _folders_summary()}
    raise ValueError(f"Unknown folder action: {action}")
