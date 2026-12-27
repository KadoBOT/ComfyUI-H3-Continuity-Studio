"""Leaf sequence-ownership authorization guard shared by native nodes and timeline_api.

Lives below ``nodes_core``, ``takes``, ``timeline_node``, and ``timeline_api.service`` so none
of them need to import ``timeline_api.service`` at runtime.
"""

from __future__ import annotations

import json
import os
import re
import secrets
import sys

from . import store
from .node_contracts import APIError

_records_provider = None


def set_records_provider(provider):
    global _records_provider
    _records_provider = provider


def get_records_provider():
    service_mod = sys.modules.get("h3_continuity.timeline_api.service")
    if service_mod is not None:
        provider = getattr(service_mod, "_records_provider", None)
        if provider is not None:
            return provider
    return _records_provider


def sequence_owner(cls):
    hidden = getattr(cls, "hidden", None)
    info = getattr(hidden, "extra_pnginfo", None)
    return info.get("h3c_api") if isinstance(info, dict) else None


def sequence_identity(name):
    """Match native storage's stripped name and the host filesystem's case rules."""
    if not isinstance(name, str):
        return None
    try:
        return os.path.normcase(store.validate_name(name))
    except ValueError:
        return None


def authorize_sequence(name, owner, operation):
    """Native pre-write guard; the runtime supplies the authoritative records."""
    name = sequence_identity(name)
    provider = get_records_provider()
    if name is None or not re.fullmatch(r"api_[a-f0-9]{32}", name) or provider is None:
        return
    records = provider()
    lease = records.owner_for_sequence(name)
    if lease is None:
        return
    rejected = APIError("project_busy", "Managed Timeline changes must use the project API and its current owner.", status=409)
    if not isinstance(owner, dict) or owner.get("project_id") != lease["project_id"] or lease["id"] is None:
        raise rejected
    if lease["kind"] == "job" and owner.get("job_id") == lease["id"]:
        job = records.get_job(lease["id"])
        if job["state"] in ("succeeded", "failed"):
            raise rejected
        if owner.get("revision") != job["revision"] or owner.get("profile_sha256") != job["profile_sha256"]:
            raise rejected
        supplied = owner.get("owner_token")
        if not isinstance(supplied, str):
            raise rejected
        if operation == "full_video" and secrets.compare_digest(supplied, job["owner_token"]):
            return
        attempt = next(
            (item for item in job["attempts"] if item["id"] == owner.get("attempt_id") and item["unit_id"] == owner.get("unit_id")),
            None,
        )
        if (
            attempt
            and attempt["state"] in ("submitting", "acknowledged")
            and secrets.compare_digest(supplied, attempt.get("owner_token", ""))
        ):
            return job
    elif lease["kind"] == "mutation" and owner.get("operation_id") == lease["id"]:
        with records.read_transaction() as db:
            row = db.execute("SELECT data,state FROM mutations WHERE id=?", (lease["id"],)).fetchone()
        if row and row["state"] == "pending":
            mutation = json.loads(row["data"])
            supplied = owner.get("owner_token")
            if (
                operation in ("take_use", "full_video")
                and isinstance(supplied, str)
                and secrets.compare_digest(supplied, mutation["intent"].get("owner_token", ""))
            ):
                return
    raise rejected
