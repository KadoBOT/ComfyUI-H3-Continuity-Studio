"""Small, atomic H3 snapshots shared by browsers of this ComfyUI server (SQLite-backed)."""

import json
import os
import threading
import time

import folder_paths

from . import studio_db


LOCK = threading.RLock()


def path(kind, graph, node):
    key = studio_db.key_hash(kind, graph, node)
    return os.path.join(folder_paths.get_system_user_directory("h3c_state"), key + ".json")


def read(kind, graph, node):
    return studio_db.kv_read(kind, graph, node)


def write(kind, graph, node, value, revision=None):
    """Compare and replace under one lock; stale browsers get the current value without changing it. An unreadable
    legacy JSON file is never overwritten: it is kept beside as <name>.<time>.corrupt, and the record says where."""
    with LOCK:
        if kind != "deleted" and deleted(graph):
            raise ValueError("This story was permanently deleted. Start a new project to save new work.")
        target = path(kind, graph, node)
        aside = None
        if os.path.isfile(target):
            try:
                with open(target, encoding="utf-8") as handle:
                    legacy = json.load(handle)
                if not isinstance(legacy, dict) or type(legacy.get("revision")) is not int:
                    raise ValueError("not an H3 saved state")
            except ValueError:
                aside = f"{target}.{time.strftime('%Y%m%d-%H%M%S')}.corrupt"
                os.replace(target, aside)
        record = studio_db.kv_write(kind, graph, node, value, revision)
        if record.get("conflict"):
            return record
        return {**record, "set_aside": aside} if aside else record


def deleted(graph):
    return studio_db.kv_deleted(graph)


def delete_entry(kind, graph, node):
    with LOCK:
        return studio_db.kv_delete(kind, graph, node)


def list_kind(kind):
    return studio_db.kv_list_kind(kind)
