"""Unified project library query, organization, duplicate/empty detection, and bulk actions (RC)."""

from __future__ import annotations

import json
import time
from typing import Any

from . import nodes, project_store, store, studio_db
from .timeline_api.contracts import APIError

VALID_VIEWS = ("active", "pinned", "archived", "trash", "duplicates", "empty", "all")
VALID_SORTS = ("updated", "created", "title", "clips")
VALID_BULK_ACTIONS = ("archive", "unarchive", "trash", "restore", "delete", "move")
MAX_TITLE = 120


def _norm_title(title: str) -> str:
    return " ".join(str(title or "").strip().lower().split())


def _is_empty(item: dict[str, Any]) -> bool:
    return item["trashed_at"] is None and item["boxes"] == 0 and (item["rendered"] or 0) == 0


def _rendered(sequence: str, cache: dict[str, int | None]) -> int | None:
    if not sequence:
        return 0
    if sequence not in cache:
        try:
            manifest = store.load_manifest(store.sequence_dir(nodes.sequences_root(), sequence))
            cache[sequence] = sum(
                1 for entry in manifest.get("segments", []) if isinstance(entry, dict) and entry.get("video")
            )
        except (OSError, ValueError, TypeError, AttributeError):
            cache[sequence] = None
    return cache[sequence]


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
            group_key = (
                f"hash:{min(hashes)[:16]}"
                if hashes
                else f"group:{min(items[i]['id'] for i in members)[:12]}"
            )
        for i in members:
            items[i]["is_duplicate"] = True
            items[i]["duplicate_group"] = group_key


def _load_all_items() -> list[dict[str, Any]]:
    with project_store.LOCK:
        with studio_db.connect() as db:
            rows = db.execute(
                """
                SELECT id, title, sequence, revision, box_count, duration_s,
                       timeline_json, story_settings_json, created, updated
                FROM projects
                WHERE revision > 0
                ORDER BY updated DESC, id ASC
                """
            ).fetchall()
        project_ids = [row["id"] for row in rows]
        meta_map = studio_db.meta_get_many(project_ids)
        rendered_counts: dict[str, int | None] = {}
        items: list[dict[str, Any]] = []

        for row in rows:
            pid = row["id"]
            title = row["title"] or "Untitled project"
            sequence = row["sequence"] or ""
            try:
                ss = json.loads(row["story_settings_json"] or "{}")
                if not isinstance(ss, dict):
                    ss = {}
            except ValueError:
                ss = {}
            meta = meta_map.get(pid)
            if meta is None:
                project_store.sync_project_index(pid)
                meta = studio_db.meta_get(pid) or {}

            custom_title = meta.get("custom_title") or ""
            display_title = custom_title or title
            checkpoint_name = str(ss.get("legacy_checkpoint_name") or "")
            updated = float(row["updated"] or meta.get("updated") or 0.0)
            created = float(meta.get("created") or row["created"] or updated)
            rendered = _rendered(sequence, rendered_counts)
            content_hash = meta.get("content_hash") or ""
            if not content_hash:
                try:
                    tl = json.loads(row["timeline_json"] or "{}")
                    boxes = tl.get("boxes") if isinstance(tl, dict) and isinstance(tl.get("boxes"), list) else []
                except ValueError:
                    boxes = []
                content_hash = studio_db.compute_content_hash(title, sequence, boxes)

            items.append(
                {
                    "id": pid,
                    "title": title,
                    "display_title": display_title,
                    "sequence": sequence,
                    "boxes": int(row["box_count"] or 0),
                    "rendered": rendered,
                    "duration_s": float(row["duration_s"] or 0.0),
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
                    "origin": meta.get("origin") or ("legacy" if checkpoint_name else "studio"),
                    "status": "saved",
                    "_content_hash": content_hash,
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
    raise ValueError(f"Project {project_id!r} not found.")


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
    client_id: str = "",
) -> dict[str, Any]:
    pid = project_store._validate_id(project_id, "project_id")
    custom_title: str | None = None
    if title is not None:
        if not isinstance(title, str):
            raise ValueError("A project title must be text.")
        cleaned = " ".join(title.split())
        if len(cleaned) > MAX_TITLE:
            raise ValueError(f"A project title can have at most {MAX_TITLE} characters.")
        custom_title = cleaned

    notify_payload: dict[str, Any] | None = None
    with project_store.LOCK:
        current = project_store.load_current(pid)
        if current is None:
            raise ValueError(f"Project {pid!r} not found.")

        if custom_title:
            # Bidirectional rename on RC: sync projects.title + timeline.story.title + custom_title + revision.
            tl = dict(current.get("timeline") or {})
            story = dict(tl.get("story")) if isinstance(tl.get("story"), dict) else {}
            story["title"] = custom_title
            tl["story"] = story
            settings = current.get("story_settings") or {}
            seq = current.get("sequence") or "timeline"
            new_rev = int(current.get("revision") or 0) + 1
            now = time.time()
            tl_json = project_store._encode_json(tl)
            ss_json = project_store._encode_json(settings)
            box_count, duration_s = project_store._project_metrics(tl)
            disk_sig = project_store._compute_disk_sig(pid, custom_title, seq, new_rev, tl_json, ss_json)

            with studio_db.transaction() as db:
                db.execute(
                    """
                    UPDATE projects
                    SET title = ?, revision = ?, disk_sig = ?, box_count = ?, duration_s = ?,
                        timeline_json = ?, updated = ?
                    WHERE id = ?
                    """,
                    (custom_title, new_rev, disk_sig, box_count, duration_s, tl_json, now, pid),
                )
            studio_db.meta_upsert(
                pid,
                custom_title=custom_title,
                folder=folder,
                pinned=pinned,
                archived=archived,
                updated=now,
            )
            project_store.sync_project_index(pid)
            notify_payload = {
                "project_id": pid,
                "revision": new_rev,
                "sequence": seq,
                "title": custom_title,
            }
        else:
            studio_db.meta_upsert(
                pid,
                custom_title=custom_title,
                folder=folder,
                pinned=pinned,
                archived=archived,
            )
            project_store.sync_project_index(pid)

    if notify_payload is not None:
        project_store._notify_project_updated(
            notify_payload["project_id"],
            revision=notify_payload["revision"],
            sequence=notify_payload["sequence"],
            title=notify_payload["title"],
            client_id=str(client_id or ""),
        )
    return {"ok": True, "project": _get_item(pid)}


def trash_project(project_id: str) -> dict[str, Any]:
    pid = project_store._validate_id(project_id, "project_id")
    if project_store.load_current(pid) is None:
        raise ValueError(f"Project {pid!r} not found.")
    studio_db.meta_upsert(pid, trashed_at=time.time())
    return {"ok": True, "project": _get_item(pid)}


def restore_project(project_id: str) -> dict[str, Any]:
    pid = project_store._validate_id(project_id, "project_id")
    if project_store.load_current(pid) is None:
        raise ValueError(f"Project {pid!r} not found.")
    studio_db.meta_upsert(pid, trashed_at=None, archived=False)
    return {"ok": True, "project": _get_item(pid)}


def delete_project(project_id: str, *, delete_media: bool = False) -> dict[str, Any]:
    return project_store.delete_project(project_id, delete_media=bool(delete_media))


def duplicate_project(project_id: str) -> dict[str, Any]:
    pid = project_store._validate_id(project_id, "project_id")
    source = project_store.load_current(pid)
    if source is None:
        raise ValueError(f"Project {pid!r} not found.")
    source_meta = studio_db.meta_get(pid) or {}
    base_title = (source_meta.get("custom_title") or source.get("title") or "Untitled project").strip()
    suffix = " (Copy)"
    copy_title = (
        base_title[: MAX_TITLE - len(suffix)].rstrip() + suffix
        if len(base_title) + len(suffix) > MAX_TITLE
        else (base_title + suffix)
    )
    created = project_store.duplicate_project(pid, copy_title)
    new_id = created["id"]
    if source_meta.get("folder"):
        studio_db.meta_upsert(new_id, folder=source_meta["folder"])
        project_store.sync_project_index(new_id)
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
        project_store.sync_all_fts()
        return {"ok": True, "folder": renamed, "folders": _folders_summary()}
    if action == "delete":
        studio_db.folder_delete(name)
        project_store.sync_all_fts()
        return {"ok": True, "folders": _folders_summary()}
    raise ValueError(f"Unknown folder action: {action}")
