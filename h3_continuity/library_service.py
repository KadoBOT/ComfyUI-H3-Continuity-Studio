"""Unified project library query, organization, duplicate/empty detection, and bulk actions (RC)."""

from __future__ import annotations

from collections import OrderedDict
import json
import os
import threading
import time
from typing import Any

from . import nodes, project_store, store, studio_db
from .timeline_api.contracts import APIError

VALID_VIEWS = ("active", "pinned", "archived", "trash", "duplicates", "empty", "all")
VALID_SORTS = ("updated", "created", "title", "clips", "size")
VALID_BULK_ACTIONS = ("archive", "unarchive", "trash", "restore", "delete", "move")
MAX_TITLE = 120

_RENDERED_CACHE_LOCK = threading.Lock()
_RENDERED_CACHE: dict[str, tuple[int, int, int | None]] = {}
_DISK_BYTES_CACHE_LOCK = threading.Lock()
_DISK_BYTES_CACHE_TTL_S = 20.0
_DISK_BYTES_CACHE_MAX_ENTRIES = 512
_DISK_BYTES_CACHE: OrderedDict[str, tuple[tuple[Any, ...], int, float]] = OrderedDict()

_SCALAR_SELECT_SQL = """
    SELECT p.id, p.title, p.sequence, p.box_count, p.duration_s,
           p.checkpoint_name, p.created AS p_created, p.updated AS p_updated,
           m.project_key AS has_meta,
           m.folder, m.pinned, m.archived, m.trashed_at,
           m.custom_title, m.origin, m.content_hash,
           m.created AS m_created, m.updated AS m_updated
    FROM projects p
    LEFT JOIN library_meta m ON m.project_key = p.id
"""


def _norm_title(title: str) -> str:
    return " ".join(str(title or "").strip().lower().split())


def _is_empty(item: dict[str, Any]) -> bool:
    return item["trashed_at"] is None and item["boxes"] == 0 and (item["rendered"] or 0) == 0


def _rendered(sequence: str, cache: dict[str, int | None] | None = None) -> int | None:
    if not sequence:
        return 0
    if cache is not None and sequence in cache:
        return cache[sequence]
    cache_key: str | None = None
    try:
        seq_dir = store.sequence_dir(nodes.sequences_root(), sequence)
        cache_key = os.path.normcase(os.path.abspath(seq_dir))
        manifest_path = os.path.join(seq_dir, store.MANIFEST)
        try:
            st = os.stat(manifest_path)
        except FileNotFoundError:
            with _RENDERED_CACHE_LOCK:
                _RENDERED_CACHE.pop(cache_key, None)
            if cache is not None:
                cache[sequence] = 0
            return 0
        mtime_ns = st.st_mtime_ns
        size = st.st_size
        with _RENDERED_CACHE_LOCK:
            cached = _RENDERED_CACHE.get(cache_key)
        if cached is not None and cached[0] == mtime_ns and cached[1] == size:
            count = cached[2]
        else:
            manifest = store.load_manifest(seq_dir)
            count = sum(
                1 for entry in manifest.get("segments", []) if isinstance(entry, dict) and entry.get("video")
            )
            with _RENDERED_CACHE_LOCK:
                _RENDERED_CACHE[cache_key] = (mtime_ns, size, count)
    except (OSError, ValueError, TypeError, AttributeError):
        if cache_key is not None:
            with _RENDERED_CACHE_LOCK:
                _RENDERED_CACHE.pop(cache_key, None)
        count = None
    if cache is not None:
        cache[sequence] = count
    return count


def _dir_disk_bytes(root_dir: str) -> int:
    total = 0
    stack = [root_dir]
    while stack:
        current = stack.pop()
        try:
            with os.scandir(current) as entries:
                for entry in entries:
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            stack.append(entry.path)
                        elif entry.is_file(follow_symlinks=False):
                            total += entry.stat(follow_symlinks=False).st_size
                    except OSError:
                        continue
        except OSError:
            continue
    return total


def invalidate_disk_bytes_cache(seq_dir: str | None = None) -> None:
    """Invalidate cached sequence disk usage for `seq_dir`, or clear the entire cache when `seq_dir` is None."""
    with _DISK_BYTES_CACHE_LOCK:
        if seq_dir is None:
            _DISK_BYTES_CACHE.clear()
            return
        cache_key = os.path.normcase(os.path.abspath(seq_dir))
        _DISK_BYTES_CACHE.pop(cache_key, None)


def _disk_bytes_stamp(seq_dir: str) -> tuple[int, int, int, tuple[tuple[str, int], ...]] | None:
    try:
        dir_st = os.stat(seq_dir)
    except OSError:
        return None
    manifest_mtime_ns = 0
    manifest_size = 0
    try:
        man_st = os.stat(os.path.join(seq_dir, store.MANIFEST))
        manifest_mtime_ns = man_st.st_mtime_ns
        manifest_size = man_st.st_size
    except OSError:
        pass
    child_dirs: list[tuple[str, int]] = []
    try:
        with os.scandir(seq_dir) as entries:
            for entry in entries:
                try:
                    if entry.is_dir(follow_symlinks=False):
                        child_dirs.append((entry.name, entry.stat(follow_symlinks=False).st_mtime_ns))
                except OSError:
                    continue
    except OSError:
        pass
    child_dirs.sort()
    return (dir_st.st_mtime_ns, manifest_mtime_ns, manifest_size, tuple(child_dirs))


def _sequence_cache_key(sequence: str) -> tuple[str, str] | None:
    if not sequence:
        return None
    try:
        seq_dir = store.sequence_dir(nodes.sequences_root(), sequence)
        return seq_dir, os.path.normcase(os.path.abspath(seq_dir))
    except (OSError, ValueError, TypeError, AttributeError):
        return None


def _disk_bytes(sequence: str, cache: dict[str, int] | None = None) -> int:
    if not sequence:
        return 0
    if cache is not None and sequence in cache:
        return cache[sequence]
    resolved = _sequence_cache_key(sequence)
    if resolved is None:
        if cache is not None:
            cache[sequence] = 0
        return 0
    seq_dir, cache_key = resolved
    stamp = _disk_bytes_stamp(seq_dir)
    if stamp is None:
        with _DISK_BYTES_CACHE_LOCK:
            _DISK_BYTES_CACHE.pop(cache_key, None)
        if cache is not None:
            cache[sequence] = 0
        return 0
    now = time.monotonic()
    with _DISK_BYTES_CACHE_LOCK:
        cached = _DISK_BYTES_CACHE.get(cache_key)
        if cached is not None and cached[0] == stamp and (now - cached[2]) < _DISK_BYTES_CACHE_TTL_S:
            _DISK_BYTES_CACHE.move_to_end(cache_key)
            total = cached[1]
            hit = True
        else:
            hit = False
    if not hit:
        total = _dir_disk_bytes(seq_dir)
        with _DISK_BYTES_CACHE_LOCK:
            _DISK_BYTES_CACHE[cache_key] = (stamp, total, now)
            _DISK_BYTES_CACHE.move_to_end(cache_key)
            while len(_DISK_BYTES_CACHE) > _DISK_BYTES_CACHE_MAX_ENTRIES:
                _DISK_BYTES_CACHE.popitem(last=False)
    if cache is not None:
        cache[sequence] = total
    return total


def _cached_total_disk_bytes(items: list[dict[str, Any]]) -> int | None:
    """Return deduplicated workspace disk_bytes using only warm, fresh cache entries (never walks disk)."""
    seen_seq_keys: set[str] = set()
    total = 0
    now = time.monotonic()
    for item in items:
        seq = item.get("sequence") or ""
        if not seq:
            continue
        resolved = _sequence_cache_key(seq)
        if resolved is None:
            continue
        seq_dir, norm_key = resolved
        if norm_key in seen_seq_keys:
            continue
        seen_seq_keys.add(norm_key)
        with _DISK_BYTES_CACHE_LOCK:
            cached = _DISK_BYTES_CACHE.get(norm_key)
        if cached is None:
            try:
                os.stat(seq_dir)
            except OSError:
                continue
            return None
        if (now - cached[2]) >= _DISK_BYTES_CACHE_TTL_S:
            return None
        stamp = _disk_bytes_stamp(seq_dir)
        if stamp is None:
            with _DISK_BYTES_CACHE_LOCK:
                _DISK_BYTES_CACHE.pop(norm_key, None)
            continue
        with _DISK_BYTES_CACHE_LOCK:
            cached = _DISK_BYTES_CACHE.get(norm_key)
            if cached is None or cached[0] != stamp or (now - cached[2]) >= _DISK_BYTES_CACHE_TTL_S:
                return None
            _DISK_BYTES_CACHE.move_to_end(norm_key)
            total += cached[1]
    return total


def _populate_disk_bytes(items: list[dict[str, Any]]) -> int:
    disk_cache: dict[str, int] = {}
    seen_seq_keys: set[str] = set()
    total_disk_bytes = 0
    for item in items:
        seq = item.get("sequence") or ""
        size = _disk_bytes(seq, disk_cache)
        item["disk_bytes"] = size
        resolved = _sequence_cache_key(seq)
        if resolved is not None:
            _, norm_key = resolved
            if norm_key not in seen_seq_keys:
                seen_seq_keys.add(norm_key)
                total_disk_bytes += size
    return total_disk_bytes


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


def _scalar_row_to_item(row: Any) -> dict[str, Any]:
    pid = row["id"]
    title = row["title"] or "Untitled project"
    sequence = row["sequence"] or ""
    checkpoint_name = str(row["checkpoint_name"] or "")
    if row["has_meta"] is None:
        project_store.sync_project_index(pid)
        meta = studio_db.meta_get(pid) or {}
        folder = (meta.get("folder") or "").strip() or studio_db.DEFAULT_FOLDER
        pinned = bool(meta.get("pinned"))
        archived = bool(meta.get("archived"))
        trashed_at = meta.get("trashed_at")
        custom_title = meta.get("custom_title") or ""
        origin = meta.get("origin") or ("legacy" if checkpoint_name else "studio")
        content_hash = meta.get("content_hash") or ""
        m_updated = meta.get("updated")
        m_created = meta.get("created")
    else:
        folder = (row["folder"] or "").strip() or studio_db.DEFAULT_FOLDER
        pinned = bool(row["pinned"])
        archived = bool(row["archived"])
        trashed_at = float(row["trashed_at"]) if row["trashed_at"] is not None else None
        custom_title = row["custom_title"] or ""
        origin = row["origin"] or ("legacy" if checkpoint_name else "studio")
        content_hash = row["content_hash"] or ""
        m_updated = row["m_updated"]
        m_created = row["m_created"]

    display_title = custom_title or title
    updated = float(row["p_updated"] or m_updated or 0.0)
    created = float(m_created or row["p_created"] or updated)

    return {
        "id": pid,
        "title": title,
        "display_title": display_title,
        "sequence": sequence,
        "boxes": int(row["box_count"] or 0),
        "rendered": None,
        "disk_bytes": 0,
        "duration_s": float(row["duration_s"] or 0.0),
        "updated": updated,
        "created": created,
        "folder": folder,
        "pinned": pinned,
        "archived": archived,
        "trashed_at": trashed_at,
        "is_checkpoint": bool(checkpoint_name),
        "checkpoint_name": checkpoint_name,
        "is_duplicate": False,
        "duplicate_group": "",
        "origin": origin,
        "status": "saved",
        "_content_hash": content_hash,
    }


def _load_scalar_rows() -> list[dict[str, Any]]:
    with project_store.LOCK:
        with studio_db.connect() as db:
            rows = db.execute(
                _SCALAR_SELECT_SQL
                + " WHERE p.revision > 0 ORDER BY p.updated DESC, p.id ASC"
            ).fetchall()
        return [_scalar_row_to_item(row) for row in rows]


def _filter_by_view(items: list[dict[str, Any]], view_norm: str) -> list[dict[str, Any]]:
    if view_norm == "active":
        return [p for p in items if p["trashed_at"] is None and not p["archived"]]
    if view_norm == "pinned":
        return [p for p in items if p["trashed_at"] is None and not p["archived"] and p["pinned"]]
    if view_norm == "archived":
        return [p for p in items if p["trashed_at"] is None and p["archived"]]
    if view_norm == "trash":
        return [p for p in items if p["trashed_at"] is not None]
    if view_norm == "duplicates":
        return [p for p in items if p["trashed_at"] is None and p["is_duplicate"]]
    if view_norm == "empty":
        return [p for p in items if _is_empty(p)]
    return list(items)


def _folders_summary(
    items: list[dict[str, Any]] | None = None, *, view: str = "active"
) -> list[dict[str, Any]]:
    if items is not None:
        view_items = _filter_by_view(items, view)
        view_counts: dict[str, int] = {}
        for item in view_items:
            if item["folder"]:
                view_counts[item["folder"]] = view_counts.get(item["folder"], 0) + 1
        total_counts: dict[str, int] = {}
        for item in items:
            if item["trashed_at"] is None and item["folder"]:
                total_counts[item["folder"]] = total_counts.get(item["folder"], 0) + 1
        return [
            {
                "name": name,
                "count": view_counts.get(name, 0),
                "total": total_counts.get(name, 0),
            }
            for name in studio_db.folders_list()
        ]

    with studio_db.connect() as db:
        rows = db.execute(
            """
            SELECT COALESCE(NULLIF(TRIM(m.folder, ' ' || char(9) || char(10) || char(13)), ''), ?) AS folder,
                   SUM(CASE WHEN m.trashed_at IS NULL AND COALESCE(m.archived, 0) = 0 THEN 1 ELSE 0 END) AS active_count,
                   SUM(CASE WHEN m.trashed_at IS NULL THEN 1 ELSE 0 END) AS total_count
            FROM projects p
            LEFT JOIN library_meta m ON m.project_key = p.id
            WHERE p.revision > 0
            GROUP BY COALESCE(NULLIF(TRIM(m.folder, ' ' || char(9) || char(10) || char(13)), ''), ?)
            """,
            (studio_db.DEFAULT_FOLDER, studio_db.DEFAULT_FOLDER),
        ).fetchall()
    active_counts = {row["folder"]: int(row["active_count"] or 0) for row in rows}
    total_counts = {row["folder"]: int(row["total_count"] or 0) for row in rows}
    return [
        {
            "name": name,
            "count": active_counts.get(name, 0),
            "total": total_counts.get(name, 0),
        }
        for name in studio_db.folders_list()
    ]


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
        if sort == "size":
            return (int(item.get("disk_bytes") or 0), item["updated"], item["id"])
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


def _project_exists(project_id: str) -> bool:
    with studio_db.connect() as db:
        row = db.execute(
            "SELECT 1 FROM projects WHERE id = ? AND revision > 0",
            (project_id,),
        ).fetchone()
        return row is not None


def _get_item(project_id: str) -> dict[str, Any]:
    with project_store.LOCK:
        with studio_db.connect() as db:
            row = db.execute(
                _SCALAR_SELECT_SQL + " WHERE p.id = ? AND p.revision > 0",
                (project_id,),
            ).fetchone()
        if row is None:
            raise ValueError(f"Project {project_id!r} not found.")
        item = _scalar_row_to_item(row)
        chash = item.get("_content_hash") or ""
        boxes = int(item["boxes"])
        norm_title = _norm_title(item["title"])

        if item["trashed_at"] is None:
            clauses: list[str] = []
            params: list[Any] = []
            if chash:
                clauses.append("m.content_hash = ?")
                params.append(chash)
            if boxes > 0 and norm_title:
                clauses.append("(p.box_count > 0 AND p.box_count = ? AND LOWER(TRIM(p.title)) = ?)")
                params.extend([boxes, norm_title])
            if clauses:
                with studio_db.connect() as db:
                    peer_rows = db.execute(
                        f"""
                        SELECT p.id, p.title, p.box_count, m.trashed_at, m.content_hash
                        FROM projects p
                        LEFT JOIN library_meta m ON m.project_key = p.id
                        WHERE p.revision > 0
                          AND m.trashed_at IS NULL
                          AND ({' OR '.join(clauses)})
                        """,
                        params,
                    ).fetchall()
                candidates: list[dict[str, Any]] = []
                seen_self = False
                for peer in peer_rows:
                    if peer["id"] == item["id"]:
                        candidates.append(item)
                        seen_self = True
                    else:
                        candidates.append(
                            {
                                "id": peer["id"],
                                "title": peer["title"] or "Untitled project",
                                "boxes": int(peer["box_count"] or 0),
                                "trashed_at": None,
                                "_content_hash": peer["content_hash"] or "",
                                "is_duplicate": False,
                                "duplicate_group": "",
                            }
                        )
                if not seen_self:
                    candidates.append(item)
                if len(candidates) >= 2:
                    _annotate_duplicates(candidates)

        item.pop("_content_hash", None)
        item["rendered"] = _rendered(item["sequence"], {})
        item["disk_bytes"] = _disk_bytes(item["sequence"], {})
        return item


def list_projects(
    *,
    q: str = "",
    view: str = "active",
    folder: str = "",
    sort: str = "updated",
    direction: str = "desc",
    include_projects: bool = True,
    compute_total: bool = False,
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

    all_items = _load_scalar_rows()
    _annotate_duplicates(all_items)
    for item in all_items:
        item.pop("_content_hash", None)

    rendered_cache: dict[str, int | None] = {}
    for item in all_items:
        if item["trashed_at"] is None and item["boxes"] == 0:
            item["rendered"] = _rendered(item["sequence"], rendered_cache)

    counts = _counts(all_items)
    folders = _folders_summary(all_items, view=view_norm)

    if not include_projects:
        summary_total = (
            _populate_disk_bytes(all_items)
            if compute_total
            else _cached_total_disk_bytes(all_items)
        )
        return {
            "ok": True,
            "projects": [],
            "folders": folders,
            "counts": counts,
            "default_folder": studio_db.DEFAULT_FOLDER,
            "total_disk_bytes": summary_total,
        }

    filtered = _filter_by_view(all_items, view_norm)
    if folder_norm:
        filtered = [p for p in filtered if p["folder"] == folder_norm]

    q_text = (q or "").strip()
    if q_text:
        fts_hits = set(studio_db.fts_search(q_text))
        filtered = [p for p in filtered if p["id"] in fts_hits or _substring_match(p, q_text)]

    filtered_disk_bytes = _populate_disk_bytes(filtered)
    ordered = _sort_items(filtered, view=view_norm, sort=sort_norm, direction=dir_norm)
    for item in ordered:
        if item["rendered"] is None:
            item["rendered"] = _rendered(item["sequence"], rendered_cache)

    if compute_total:
        total_disk_bytes: int | None = _populate_disk_bytes(all_items)
    else:
        cached_workspace_total = _cached_total_disk_bytes(all_items)
        if cached_workspace_total is not None:
            total_disk_bytes = cached_workspace_total
        elif view_norm == "all" and not folder_norm and not q_text:
            total_disk_bytes = filtered_disk_bytes
        else:
            total_disk_bytes = None

    return {
        "ok": True,
        "projects": ordered,
        "folders": folders,
        "counts": counts,
        "default_folder": studio_db.DEFAULT_FOLDER,
        "total_disk_bytes": total_disk_bytes,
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
    norm_folder: str | None = None
    if folder is not None:
        norm_folder = studio_db._validate_mandatory_folder(folder)

    notify_payload: dict[str, Any] | None = None
    with project_store.LOCK:
        if custom_title:
            current = project_store.load_current(pid)
            if current is None:
                raise ValueError(f"Project {pid!r} not found.")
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
                folder=norm_folder,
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
            if not _project_exists(pid):
                raise ValueError(f"Project {pid!r} not found.")
            had_meta = studio_db.meta_get(pid) is not None
            studio_db.meta_upsert(
                pid,
                custom_title=custom_title,
                folder=norm_folder,
                pinned=pinned,
                archived=archived,
            )
            if title is not None or not had_meta:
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
    if not _project_exists(pid):
        raise ValueError(f"Project {pid!r} not found.")
    studio_db.meta_upsert(pid, trashed_at=time.time())
    return {"ok": True, "project": _get_item(pid)}


def restore_project(project_id: str) -> dict[str, Any]:
    pid = project_store._validate_id(project_id, "project_id")
    if not _project_exists(pid):
        raise ValueError(f"Project {pid!r} not found.")
    studio_db.meta_upsert(pid, trashed_at=None, archived=False)
    return {"ok": True, "project": _get_item(pid)}


def delete_project(project_id: str, *, delete_media: bool = False) -> dict[str, Any]:
    return project_store.delete_project(project_id, delete_media=bool(delete_media))


def duplicate_project(project_id: str) -> dict[str, Any]:
    pid = project_store._validate_id(project_id, "project_id")
    with project_store.LOCK, studio_db.connect() as db:
        row = db.execute(
            "SELECT title FROM projects WHERE id = ? AND revision > 0",
            (pid,),
        ).fetchone()
    if row is None:
        raise ValueError(f"Project {pid!r} not found.")
    source_meta = studio_db.meta_get(pid) or {}
    base_title = (source_meta.get("custom_title") or row["title"] or "Untitled project").strip()
    suffix = " (Copy)"
    copy_title = (
        base_title[: MAX_TITLE - len(suffix)].rstrip() + suffix
        if len(base_title) + len(suffix) > MAX_TITLE
        else (base_title + suffix)
    )
    created = project_store.duplicate_project(pid, copy_title)
    return {"ok": True, "project": _get_item(created["id"])}


def _existing_project_ids_in_tx(db: Any, project_ids: list[str]) -> set[str]:
    if not project_ids:
        return set()
    existing: set[str] = set()
    chunk_size = 400
    for idx in range(0, len(project_ids), chunk_size):
        chunk = project_ids[idx : idx + chunk_size]
        placeholders = ",".join("?" for _ in chunk)
        rows = db.execute(
            f"SELECT id FROM projects WHERE revision > 0 AND id IN ({placeholders})",
            chunk,
        ).fetchall()
        for row in rows:
            existing.add(row["id"])
    return existing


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

    if not ordered_ids:
        return {"ok": True, "succeeded": [], "failed": []}

    if action == "delete":
        return project_store.delete_projects(ordered_ids, delete_media=bool(delete_media))

    norm_folder: str | None = None
    if action == "move":
        if not isinstance(folder, str) or not folder.strip():
            err_msg = "Every project must belong to a folder."
            return {
                "ok": True,
                "succeeded": [],
                "failed": [{"id": pid, "error": err_msg} for pid in ordered_ids],
            }
        try:
            norm_folder = studio_db._validate_mandatory_folder(folder)
        except ValueError as folder_error:
            failed = []
            for pid in ordered_ids:
                try:
                    project_store._validate_id(pid, "project_id")
                except ValueError as id_error:
                    failed.append({"id": pid, "error": str(id_error)})
                else:
                    failed.append({"id": pid, "error": str(folder_error)})
            return {"ok": True, "succeeded": [], "failed": failed}

    error_by_id: dict[str, str] = {}
    valid_ids: list[str] = []
    for pid in ordered_ids:
        try:
            project_store._validate_id(pid, "project_id")
        except ValueError as error:
            error_by_id[pid] = str(error)
        else:
            valid_ids.append(pid)

    if valid_ids:
        with project_store.LOCK, studio_db.transaction() as db:
            existing_ids = _existing_project_ids_in_tx(db, valid_ids)
            target_ids: list[str] = []
            for pid in valid_ids:
                if pid in existing_ids:
                    target_ids.append(pid)
                else:
                    error_by_id[pid] = f"Project {pid!r} not found."

            if target_ids:
                upsert_kwargs: dict[str, Any] = {}
                if action == "archive":
                    upsert_kwargs["archived"] = True
                elif action == "unarchive":
                    upsert_kwargs["archived"] = False
                elif action == "trash":
                    upsert_kwargs["trashed_at"] = time.time()
                elif action == "restore":
                    upsert_kwargs["trashed_at"] = None
                    upsert_kwargs["archived"] = False
                elif action == "move":
                    upsert_kwargs["folder"] = norm_folder

                created_keys = studio_db.meta_upsert_many(
                    target_ids, **upsert_kwargs, db=db
                )
                for pid in target_ids:
                    if pid in created_keys:
                        project_store.sync_project_index(pid, db=db)

    succeeded = [pid for pid in ordered_ids if pid not in error_by_id]
    failed = [{"id": pid, "error": error_by_id[pid]} for pid in ordered_ids if pid in error_by_id]
    return {"ok": True, "succeeded": succeeded, "failed": failed}


def manage_folder(
    action: str, name: str, new_name: str = "", move_to: str = ""
) -> dict[str, Any]:
    if action == "create":
        created = studio_db.folder_create(name)
        return {"ok": True, "folder": created, "folders": _folders_summary()}
    if action == "rename":
        renamed = studio_db.folder_rename(name, new_name)
        return {"ok": True, "folder": renamed, "folders": _folders_summary()}
    if action == "delete":
        dest = studio_db.folder_delete(name, move_to=move_to)
        return {"ok": True, "moved_to": dest, "folders": _folders_summary()}
    raise ValueError(f"Unknown folder action: {action}")


# ---------------------------------------------------------------------------
# Project Media Pool service (per-project bins, unified asset indexing, usage)
# ---------------------------------------------------------------------------

VALID_MEDIA_POOL_BIN_ACTIONS = ("create", "rename", "nest", "delete")
VALID_MEDIA_POOL_FILTERS = ("all", "video", "audio", "still", "cast", "unused")


def _file_ref_key(file_obj: Any) -> str:
    if not isinstance(file_obj, dict):
        return ""
    filename = str(file_obj.get("filename") or "").strip()
    if not filename:
        return ""
    ftype = str(file_obj.get("type") or "input").strip().lower()
    subfolder = str(file_obj.get("subfolder") or "").strip().strip("/\\")
    return f"{ftype}/{subfolder}/{filename}"


def _clean_file_ref(file_obj: Any) -> dict[str, str]:
    try:
        return studio_db.validate_media_pool_file_ref(file_obj)
    except ValueError:
        return {}


def _ref_slot_media_kind(slot: str) -> str:
    s = str(slot or "").strip().lower()
    if s.startswith("audio") or s.startswith("voice") or s.startswith("video_audio"):
        return "audio"
    if s.startswith("video"):
        return "video"
    return "still"


def _load_project_timeline_and_cast(project_id: str, *, db_path: str | None = None) -> tuple[dict[str, Any], dict[str, Any], list[dict[str, Any]]]:
    pid = str(project_id or "").strip()
    if not pid:
        raise ValueError("project_id is required.")
    with studio_db.connect(db_path) as db:
        row = db.execute(
            "SELECT id, timeline_json, story_settings_json FROM projects WHERE id = ?",
            (pid,),
        ).fetchone()
        if row is None:
            raise LookupError(f"Project {pid!r} not found.")
        cast_rows = db.execute(
            """
            SELECT id, name, kind, description, voice, tags_json, pictures_json,
                   voice_clip_json, source_project_id, source_entity_id, created, updated
            FROM cast_assets
            ORDER BY updated DESC, name ASC
            """
        ).fetchall()
    try:
        timeline = json.loads(row["timeline_json"]) if row["timeline_json"] else {}
        if not isinstance(timeline, dict):
            timeline = {}
    except (ValueError, TypeError):
        timeline = {}
    try:
        story_settings = json.loads(row["story_settings_json"]) if row["story_settings_json"] else {}
        if not isinstance(story_settings, dict):
            story_settings = {}
    except (ValueError, TypeError):
        story_settings = {}
    cast_assets = [studio_db._cast_asset_row(r) for r in cast_rows]
    return timeline, story_settings, cast_assets


def _extract_project_media_assets(
    project_id: str,
    timeline: dict[str, Any],
    story_settings: dict[str, Any],
    cast_assets: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    extracted: list[dict[str, Any]] = []
    seen_keys: set[str] = set()

    def _add(item: dict[str, Any]) -> None:
        sk = str(item.get("source_key") or "").strip()
        if sk and sk in seen_keys:
            return
        if sk:
            seen_keys.add(sk)
        extracted.append(item)

    # 1. Imported videos on the timeline
    for box in timeline.get("boxes") or []:
        if not isinstance(box, dict):
            continue
        is_imported = bool(box.get("imported")) or bool(str(box.get("import_name") or "").strip())
        if is_imported:
            box_id = str(box.get("id") or "").strip()
            import_name = str(box.get("import_name") or "").strip()
            label = import_name or str(box.get("label") or box_id or "Imported video").strip()
            source_key = f"video:{import_name.lower()}" if import_name else f"video_id:{box_id}"
            meta: dict[str, Any] = {
                "box_id": box_id,
                "frames": int(box.get("frames") or 0),
                "imported": True,
            }
            if import_name:
                meta["source_name"] = import_name
            _add(
                {
                    "kind": "video",
                    "label": label,
                    "filename": import_name or label,
                    "source_key": source_key,
                    "file": {},
                    "meta": meta,
                }
            )
        # Guides and candidate previews attached to boxes
        for preview in box.get("previews") or []:
            if not isinstance(preview, dict):
                continue
            guide = _clean_file_ref(preview.get("guide"))
            if guide:
                fkey = _file_ref_key(guide)
                _add(
                    {
                        "kind": "still",
                        "label": guide["filename"],
                        "filename": guide["filename"],
                        "source_key": f"file:{fkey}",
                        "file": guide,
                        "meta": {"role": "guide", "box_id": str(box.get("id") or "")},
                    }
                )
            for img in preview.get("images") or []:
                fref = _clean_file_ref(img.get("file") if isinstance(img, dict) else None)
                if fref:
                    fkey = _file_ref_key(fref)
                    _add(
                        {
                            "kind": "still",
                            "label": fref["filename"],
                            "filename": fref["filename"],
                            "source_key": f"file:{fkey}",
                            "file": fref,
                            "meta": {"role": "candidate", "box_id": str(box.get("id") or "")},
                        }
                    )

    # 2. Audio clips & voice clips
    for clip in timeline.get("audio_clips") or []:
        if not isinstance(clip, dict):
            continue
        fref = _clean_file_ref(clip.get("file"))
        if not fref:
            continue
        fkey = _file_ref_key(fref)
        meta = {"role": "audio_clip", "slot": str(clip.get("slot") or "")}
        if clip.get("duration") is not None:
            meta["duration"] = clip.get("duration")
        _add(
            {
                "kind": "audio",
                "label": str(clip.get("title") or clip.get("label") or fref["filename"]).strip(),
                "filename": fref["filename"],
                "source_key": f"file:{fkey}",
                "file": fref,
                "meta": meta,
            }
        )

    for clip in timeline.get("voice_clips") or []:
        if not isinstance(clip, dict):
            continue
        fref = _clean_file_ref(clip.get("file"))
        if not fref:
            continue
        fkey = _file_ref_key(fref)
        _add(
            {
                "kind": "audio",
                "label": str(clip.get("title") or fref["filename"]).strip(),
                "filename": fref["filename"],
                "source_key": f"file:{fkey}",
                "file": fref,
                "meta": {"role": "voice_clip", "slot": str(clip.get("slot") or "")},
            }
        )

    # 3. Reference stills, plates, still requests, reference_preparation candidates, and reference_replacements
    for pic in timeline.get("pictures") or []:
        if not isinstance(pic, dict):
            continue
        fref = _clean_file_ref(pic.get("file"))
        if not fref:
            continue
        fkey = _file_ref_key(fref)
        _add(
            {
                "kind": "still",
                "label": str(pic.get("title") or fref["filename"]).strip(),
                "filename": fref["filename"],
                "source_key": f"file:{fkey}",
                "file": fref,
                "meta": {"role": "picture", "slot": str(pic.get("slot") or "")},
            }
        )

    for plate in timeline.get("plates") or []:
        if not isinstance(plate, dict):
            continue
        fref = _clean_file_ref(plate.get("image"))
        if not fref:
            continue
        fkey = _file_ref_key(fref)
        _add(
            {
                "kind": "still",
                "label": str(plate.get("name") or plate.get("label") or fref["filename"]).strip(),
                "filename": fref["filename"],
                "source_key": f"file:{fkey}",
                "file": fref,
                "meta": {"role": "plate", "plate_id": str(plate.get("id") or "")},
            }
        )

    for req in timeline.get("still_requests") or []:
        if not isinstance(req, dict):
            continue
        for img in req.get("images") or []:
            fref = _clean_file_ref(img.get("file") if isinstance(img, dict) else None)
            if not fref:
                continue
            fkey = _file_ref_key(fref)
            _add(
                {
                    "kind": "still",
                    "label": fref["filename"],
                    "filename": fref["filename"],
                    "source_key": f"file:{fkey}",
                    "file": fref,
                    "meta": {"role": "candidate"},
                }
            )

    ref_prep = timeline.get("reference_preparation")
    if isinstance(ref_prep, dict):
        for asset in ref_prep.get("assets") or []:
            if not isinstance(asset, dict):
                continue
            for cand in asset.get("candidates") or []:
                fref = _clean_file_ref(cand.get("file") if isinstance(cand, dict) else None)
                if not fref:
                    continue
                fkey = _file_ref_key(fref)
                _add(
                    {
                        "kind": "still",
                        "label": fref["filename"],
                        "filename": fref["filename"],
                        "source_key": f"file:{fkey}",
                        "file": fref,
                        "meta": {"role": "candidate"},
                    }
                )

    ref_repl = timeline.get("reference_replacements")
    if isinstance(ref_repl, dict):
        for slot, item in ref_repl.items():
            if not isinstance(item, dict):
                continue
            fref = _clean_file_ref(item.get("file"))
            if not fref:
                continue
            fkey = _file_ref_key(fref)
            kind = _ref_slot_media_kind(slot)
            _add(
                {
                    "kind": kind,
                    "label": str(item.get("title") or fref["filename"]).strip(),
                    "filename": fref["filename"],
                    "source_key": f"file:{fkey}",
                    "file": fref,
                    "meta": {"role": "reference_replacement", "slot": str(slot)},
                }
            )

    # 4. Linked workspace Cast assets
    linked_cast_ids: set[str] = set()
    for cast_entry in timeline.get("cast") or []:
        if isinstance(cast_entry, dict):
            for key in ("cast_asset_id", "asset_id", "id"):
                val = str(cast_entry.get(key) or "").strip()
                if val:
                    linked_cast_ids.add(val)
    for story_cast in story_settings.get("cast") or []:
        if isinstance(story_cast, dict):
            for key in ("cast_asset_id", "asset_id", "id"):
                val = str(story_cast.get(key) or "").strip()
                if val:
                    linked_cast_ids.add(val)

    for ca in cast_assets:
        cid = str(ca.get("id") or "").strip()
        if not cid:
            continue
        is_linked = (
            str(ca.get("source_project_id") or "").strip() == project_id
            or cid in linked_cast_ids
        )
        if not is_linked:
            continue
        pics = ca.get("pictures") if isinstance(ca.get("pictures"), list) else []
        primary_file: dict[str, str] = {}
        for p in pics:
            if isinstance(p, dict):
                primary_file = _clean_file_ref(p.get("file") or p)
                if primary_file:
                    break
        _add(
            {
                "kind": "cast",
                "label": str(ca.get("name") or cid).strip(),
                "filename": primary_file.get("filename", "") or str(ca.get("name") or cid),
                "source_key": f"cast:{cid}",
                "file": primary_file,
                "meta": {
                    "cast_id": cid,
                    "cast_kind": str(ca.get("kind") or "character"),
                    "description": str(ca.get("description") or ""),
                    "picture_count": len(pics),
                },
            }
        )

    return extracted


def _compute_timeline_usage_counts(timeline: dict[str, Any]) -> dict[str, int]:
    counts: dict[str, int] = {}

    def _bump(key: str) -> None:
        if not key:
            return
        counts[key] = counts.get(key, 0) + 1

    for box in timeline.get("boxes") or []:
        if not isinstance(box, dict):
            continue
        box_id = str(box.get("id") or "").strip()
        import_name = str(box.get("import_name") or "").strip()
        if bool(box.get("imported")) or import_name:
            if import_name:
                _bump(f"video:{import_name.lower()}")
            if box_id:
                _bump(f"video_id:{box_id}")
        for preview in box.get("previews") or []:
            if not isinstance(preview, dict):
                continue
            gkey = _file_ref_key(preview.get("guide"))
            if gkey:
                _bump(f"file:{gkey}")

    for clip in timeline.get("audio_clips") or []:
        if isinstance(clip, dict):
            fkey = _file_ref_key(clip.get("file"))
            if fkey:
                _bump(f"file:{fkey}")

    for clip in timeline.get("voice_clips") or []:
        if isinstance(clip, dict):
            fkey = _file_ref_key(clip.get("file"))
            if fkey:
                _bump(f"file:{fkey}")

    for pic in timeline.get("pictures") or []:
        if isinstance(pic, dict):
            fkey = _file_ref_key(pic.get("file"))
            if fkey:
                _bump(f"file:{fkey}")
            cid = str(pic.get("cast_asset_id") or "").strip()
            if cid:
                _bump(f"cast:{cid}")

    for plate in timeline.get("plates") or []:
        if isinstance(plate, dict):
            fkey = _file_ref_key(plate.get("image"))
            if fkey:
                _bump(f"file:{fkey}")

    ref_repl = timeline.get("reference_replacements")
    if isinstance(ref_repl, dict):
        for item in ref_repl.values():
            if isinstance(item, dict):
                fkey = _file_ref_key(item.get("file"))
                if fkey:
                    _bump(f"file:{fkey}")

    for cast_entry in timeline.get("cast") or []:
        if isinstance(cast_entry, dict):
            for key in ("cast_asset_id", "asset_id", "id"):
                cid = str(cast_entry.get(key) or "").strip()
                if cid:
                    _bump(f"cast:{cid}")

    return counts


def _asset_usage_count(asset: dict[str, Any], usage_map: dict[str, int]) -> int:
    sk = str(asset.get("source_key") or "").strip()
    best = usage_map.get(sk, 0) if sk else 0
    fref_key = _file_ref_key(asset.get("file"))
    if fref_key:
        best = max(best, usage_map.get(f"file:{fref_key}", 0))
    meta = asset.get("meta") if isinstance(asset.get("meta"), dict) else {}
    if asset.get("kind") == "video":
        box_id = str(meta.get("box_id") or "").strip()
        if box_id:
            best = max(best, usage_map.get(f"video_id:{box_id}", 0))
        src_name = str(meta.get("source_name") or asset.get("filename") or "").strip()
        if src_name:
            best = max(best, usage_map.get(f"video:{src_name.lower()}", 0))
    elif asset.get("kind") == "cast":
        cid = str(meta.get("cast_id") or "").strip()
        if cid:
            best = max(best, usage_map.get(f"cast:{cid}", 0))
    return int(best)


def _descendant_bin_ids(bins: list[dict[str, Any]], root_bin_id: str) -> set[str]:
    children_by_parent: dict[str, list[str]] = {}
    for b in bins:
        pid = b.get("parent_id")
        if pid:
            children_by_parent.setdefault(pid, []).append(b["id"])
    result: set[str] = {root_bin_id}
    stack = [root_bin_id]
    while stack:
        cur = stack.pop()
        for child in children_by_parent.get(cur, ()):
            if child not in result:
                result.add(child)
                stack.append(child)
    return result


def get_project_media_pool(
    project_id: str,
    *,
    q: str = "",
    kind: str = "all",
    bin_id: str = "",
    unused_only: bool = False,
    sync: bool = True,
    db_path: str | None = None,
) -> dict[str, Any]:
    timeline, story_settings, cast_assets = _load_project_timeline_and_cast(
        project_id, db_path=db_path
    )
    has_bins = studio_db.media_pool_has_bins(project_id, path=db_path)
    master = studio_db.media_pool_ensure_master_bin(project_id, path=db_path)
    if not has_bins or sync:
        extracted = _extract_project_media_assets(
            project_id, timeline, story_settings, cast_assets
        )
        if extracted:
            studio_db.media_pool_upsert_assets(
                project_id,
                extracted,
                bin_id=master["id"],
                overwrite_bin=False,
                path=db_path,
            )

    raw_pool = studio_db.media_pool_list(project_id, path=db_path)
    bins = raw_pool["bins"]
    all_assets = raw_pool["assets"]
    usage_map = _compute_timeline_usage_counts(timeline)

    counts = {
        "all": 0,
        "video": 0,
        "audio": 0,
        "still": 0,
        "cast": 0,
        "unused": 0,
    }
    bin_counts: dict[str, int] = {b["id"]: 0 for b in bins}
    annotated: list[dict[str, Any]] = []
    for asset in all_assets:
        usage = _asset_usage_count(asset, usage_map)
        item = {**asset, "usage_count": usage}
        annotated.append(item)
        counts["all"] += 1
        k = item["kind"]
        if k in counts:
            counts[k] += 1
        if usage == 0:
            counts["unused"] += 1
        abid = item.get("bin_id") or master["id"]
        if abid in bin_counts:
            bin_counts[abid] += 1

    bins_out = [{**b, "asset_count": bin_counts.get(b["id"], 0)} for b in bins]

    # Filter results if query params were specified
    kind_norm = str(kind or "all").strip().lower()
    if kind_norm not in VALID_MEDIA_POOL_FILTERS:
        raise ValueError(f"Unsupported media pool filter: {kind!r}")
    query_norm = str(q or "").strip().lower()
    bin_filter = str(bin_id or "").strip()
    allowed_bins: set[str] | None = None
    if bin_filter:
        if not any(b["id"] == bin_filter for b in bins):
            raise LookupError(f"Bin {bin_filter!r} not found.")
        allowed_bins = _descendant_bin_ids(bins, bin_filter)

    filtered: list[dict[str, Any]] = []
    for item in annotated:
        if allowed_bins is not None and (item.get("bin_id") or master["id"]) not in allowed_bins:
            continue
        if kind_norm == "unused":
            if item["usage_count"] > 0:
                continue
        elif kind_norm != "all":
            if item["kind"] != kind_norm:
                continue
        if unused_only and item["usage_count"] > 0:
            continue
        if query_norm:
            hay = f"{item.get('label', '')} {item.get('filename', '')}".lower()
            if query_norm not in hay:
                continue
        filtered.append(item)

    return {
        "ok": True,
        "project_id": project_id,
        "master_bin_id": master["id"],
        "bins": bins_out,
        "assets": filtered,
        "counts": counts,
    }


def manage_project_media_bin(
    project_id: str,
    action: str,
    *,
    bin_id: str = "",
    name: str = "",
    new_name: str = "",
    parent_id: str | None = None,
    db_path: str | None = None,
) -> dict[str, Any]:
    act = str(action or "").strip().lower()
    if act not in VALID_MEDIA_POOL_BIN_ACTIONS:
        raise ValueError(f"Unknown media pool bin action: {action!r}")
    extra: dict[str, Any] = {}
    if act == "create":
        extra["bin"] = studio_db.media_pool_create_bin(
            project_id, name, parent_id=parent_id, path=db_path
        )
    elif act == "rename":
        extra["bin"] = studio_db.media_pool_rename_bin(
            project_id, bin_id, new_name, path=db_path
        )
    elif act == "nest":
        extra["bin"] = studio_db.media_pool_nest_bin(
            project_id, bin_id, parent_id=parent_id, path=db_path
        )
    elif act == "delete":
        extra.update(studio_db.media_pool_delete_bin(project_id, bin_id, path=db_path))
    pool = get_project_media_pool(project_id, sync=False, db_path=db_path)
    return {**pool, **extra}


def index_project_media_assets(
    project_id: str,
    assets: list[dict[str, Any]] | None = None,
    *,
    bin_id: str | None = None,
    sync: bool = False,
    db_path: str | None = None,
) -> dict[str, Any]:
    indexed: list[dict[str, Any]] = []
    if assets:
        validated_assets: list[dict[str, Any]] = []
        for raw in assets:
            if not isinstance(raw, dict):
                raise ValueError("Each media pool asset entry must be an object.")
            cleaned = dict(raw)
            if "file" in cleaned:
                cleaned["file"] = studio_db.validate_media_pool_file_ref(cleaned.get("file"))
            validated_assets.append(cleaned)
        indexed = studio_db.media_pool_upsert_assets(
            project_id,
            validated_assets,
            bin_id=bin_id,
            overwrite_bin=bool(bin_id),
            path=db_path,
        )
    pool = get_project_media_pool(project_id, sync=bool(sync), db_path=db_path)
    return {**pool, "indexed": indexed}


def move_project_media_assets(
    project_id: str,
    asset_ids: list[str],
    bin_id: str,
    *,
    db_path: str | None = None,
) -> dict[str, Any]:
    moved = studio_db.media_pool_move_assets(project_id, asset_ids, bin_id, path=db_path)
    pool = get_project_media_pool(project_id, sync=False, db_path=db_path)
    return {**pool, **moved}


def delete_project_media_asset(
    project_id: str,
    asset_id: str,
    *,
    db_path: str | None = None,
) -> dict[str, Any]:
    deleted = studio_db.media_pool_delete_asset(project_id, asset_id, path=db_path)
    pool = get_project_media_pool(project_id, sync=False, db_path=db_path)
    return {**pool, "deleted": deleted, "asset_id": asset_id}
