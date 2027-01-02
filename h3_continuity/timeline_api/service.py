"""Public facade: creative inputs in, owned native preparation and durable DTOs out."""

import copy
import datetime
import json
import logging
import os
import re
import secrets
import uuid

from .. import delivery, prompt_spec, timeline as rules, timing, tracks
from .contracts import APIError, digest, schemas, validate
from .assets import cached_file_hash, contained

_records_provider = None
LOGGER = logging.getLogger(__name__)
EXPORT_WAIT_TIMEOUT = 600.0

_cached_file_hash = cached_file_hash


def _fallback_output_frames(project, rec, parsed):
    """Timeline-aware output frame count fallback for legacy cached manifest records lacking `output_frames`."""
    fps = project.get("profile_snapshot", {}).get("output_fps", 24)
    if isinstance(rec, dict) and isinstance(rec.get("frames"), int) and rec["frames"] > 0:
        return round(int(rec["frames"]) * fps / 24)
    if parsed.tracks is not None or rules.has_disabled_clips(parsed):
        total_tl = rules.total_timeline_frames(parsed)
        if rules.is_loop_trim_active(parsed) and total_tl > 1:
            total_tl -= 1
        return round(total_tl * fps / 24)
    by_before = {}
    for bridge in parsed.bridges:
        if bridge.get("mode", "insert") != "edit" and bridge.get("bypass") is not True:
            by_before.setdefault(bridge["before"], []).append(int(bridge["frames"]))
    unit_counts = []
    for idx, box in enumerate(parsed.boxes):
        for br_frames in by_before.get(box.id, ()):
            if br_frames > 0:
                unit_counts.append(br_frames)
        vis = rules.visible_frames(parsed, idx)
        if vis > 0:
            unit_counts.append(vis)
    if rules.is_loop_trim_active(parsed) and unit_counts:
        if unit_counts[-1] > 1:
            unit_counts[-1] -= 1
        elif len(unit_counts) > 1 and unit_counts[-1] == 1:
            unit_counts.pop()
    rec_delivery = rec.get("delivery") if isinstance(rec, dict) else None
    if isinstance(rec_delivery, dict) and rec_delivery.get("in_frame") is not None and rec_delivery.get("out_frame") is not None:
        return round((int(rec_delivery["out_frame"]) - int(rec_delivery["in_frame"])) * fps / 24)
    return sum(round(count * fps / 24) for count in unit_counts)


def _expected_export_candidates(seq_folder, req, manifest, spec, quality, *, parsed, store, timeline_node, track_output):
    if hasattr(timeline_node, "expected_video_export"):
        return timeline_node.expected_video_export(req, manifest, spec)
    spec = delivery.attach_reframing_digest(spec, parsed)
    is_default_mp4 = bool(spec.get("is_default_mp4", True))
    effective_crf = spec["crf"] if spec.get("crf") is not None else getattr(timeline_node, "FULL_VIDEO_CRF", 16)
    track_mode = parsed.tracks is not None or rules.has_disabled_clips(parsed)
    if track_mode:
        if not is_default_mp4:
            fp = track_output.fingerprint(
                seq_folder, parsed, manifest, "full", effective_crf, quality=quality, delivery=spec
            )
            return True, [("track_delivery", fp)]
        master_fp = track_output.fingerprint(
            seq_folder, parsed, manifest, "full", effective_crf, quality="master", delivery=spec
        )
        if quality == "master":
            return True, [("track_full", master_fp)]
        draft_fp = track_output.fingerprint(
            seq_folder, parsed, manifest, "full", effective_crf, quality="draft", delivery=spec
        )
        return True, [("track_full", master_fp), ("track_draft", draft_fp)]
    loop_trim = rules.is_loop_trim_active(parsed)
    dkey = delivery.delivery_fingerprint_key(spec)
    from .. import sequence_mastering
    cg_fp = sequence_mastering.grade_fingerprint(parsed)
    if not is_default_mp4:
        fp = store.full_video_fingerprint(
            seq_folder, manifest, (), (), blend_seams=(quality == "master"), loop_trim=loop_trim,
            delivery_key=dkey, color_grade_hash=cg_fp,
        )
        return False, [("delivery_video", fp)]
    master_fp = store.full_video_fingerprint(
        seq_folder, manifest, (), (), blend_seams=True, loop_trim=loop_trim, color_grade_hash=cg_fp,
    )
    if quality == "master":
        return False, [("full_video", master_fp)]
    draft_fp = store.full_video_fingerprint(
        seq_folder, manifest, (), (), blend_seams=False, loop_trim=loop_trim, color_grade_hash=cg_fp,
    )
    return False, [("full_video", master_fp), ("draft_video", draft_fp)]


def _native_body(project, box=None):
    return {"name": project["sequence"], "timeline": json.dumps(project["prepared"]["timeline"]),
            "settings": project["prepared"]["settings"], **({"box":box} if box else {})}


def _take_identity(folder, entry):
    filenames = [entry["stem"]+".safetensors",entry["stem"]+"_last.png",entry["video"]["file"]]
    return {"entry":entry,"files":{name:_cached_file_hash(contained(folder,folder/name)) for name in filenames}}


def sequence_owner(cls):
    hidden = getattr(cls, "hidden", None)
    info = getattr(hidden, "extra_pnginfo", None)
    return info.get("h3c_api") if isinstance(info, dict) else None


def sequence_identity(name):
    """Match native storage's stripped name and the host filesystem's case rules."""
    if not isinstance(name, str): return None
    from ..store import validate_name
    try: return os.path.normcase(validate_name(name))
    except ValueError: return None


def authorize_sequence(name, owner, operation):
    """Native pre-write guard; the runtime supplies the authoritative records."""
    name = sequence_identity(name)
    if name is None or not re.fullmatch(r"api_[a-f0-9]{32}", name) or _records_provider is None:
        return
    records = _records_provider()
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
        if not isinstance(supplied, str): raise rejected
        if operation == "full_video" and secrets.compare_digest(supplied, job["owner_token"]):
            return
        attempt = next((item for item in job["attempts"] if item["id"] == owner.get("attempt_id")
                        and item["unit_id"] == owner.get("unit_id")), None)
        if (attempt and attempt["state"] in ("submitting", "acknowledged")
                and secrets.compare_digest(supplied, attempt.get("owner_token", ""))):
            return job
    elif lease["kind"] == "mutation" and owner.get("operation_id") == lease["id"]:
        with records.read_transaction() as db:
            row = db.execute("SELECT data,state FROM mutations WHERE id=?", (lease["id"],)).fetchone()
        if row and row["state"] == "pending":
            mutation = json.loads(row["data"])
            supplied = owner.get("owner_token")
            if (operation in ("take_use", "full_video") and isinstance(supplied, str)
                    and secrets.compare_digest(supplied, mutation["intent"].get("owner_token", ""))):
                return
    raise rejected


class TimelineAPI:
    def __init__(self, records, profiles, assets, planner=None, jobs=None, artifacts=None):
        self.records, self.profiles, self.assets = records, profiles, assets
        self.planner, self.jobs, self.artifacts = planner, jobs, artifacts

    def capabilities(self):
        operations = ["assets", "projects", "workflow"]
        if self.planner: operations.append("plan")
        if self.jobs: operations.extend(["jobs", "resume", "cancel", "abandon"])
        if self.artifacts: operations.extend(["artifacts", "export"])
        if self.planner: operations.append("takes")
        return {"api_version": 1, "timeline_version": 1, "schemas": schemas(), "profiles": self.profiles.list(),
                "instructions_url": "/h3c/timeline/instructions", "operations": operations,
                "readiness": {"render": self.jobs is not None and self.artifacts is not None, "plan": self.planner is not None},
                "delivery": delivery.probe_capabilities(),
                "limits": {"fps": 24, "geometry_multiple": 32, "context_frames": [int(c) for c in timing.CONTEXT_OPTIONS],
                           "bridge_frames": [12, 29, 46], "bridge_modes": ["insert", "flf2va", "edit"],
                           "flf2va_bridge_presets": list(rules.FLF2VA_BRIDGE_PRESETS),
                           "edit_bridge_presets": list(rules.EDIT_BRIDGE_PRESETS),
                           "generative_extend_directions": ["head", "tail"],
                           "generative_extend_snap_modes": ["grid", "exact"],
                           "reference_images_per_box": 9, "reference_audios_per_box": 3,
                           "reference_videos_per_box": 3, "reference_video_audios_per_box": 3,
                           "max_upload_bytes": 2 * 1024**3, "project_page_size": {"default": 50, "max": 100}},
                "jobs": self.jobs.queue_status() if self.jobs else None}

    def _project_dto(self, project):
        result = {key: copy.deepcopy(project[key]) for key in (
            "api_version", "id", "revision", "name", "profile", "profile_sha256", "sequence", "created", "active_job", "timeline")}
        for key in ("settings", "assets", "consumer", "semantic_boxes"):
            result[key] = copy.deepcopy(project.get(key, {} if key != "assets" else []))
        result["active_operation"] = project["lease"]["id"] if project.get("lease",{} ) and project["lease"]["kind"] == "mutation" else None
        prepared = project["prepared"]
        result["inspection"] = {key: copy.deepcopy(prepared[key]) for key in ("timeline", "settings", "boxes", "fingerprint")}
        if prepared.get("production_size"):
            result["inspection"]["production_size"] = copy.deepcopy(prepared["production_size"])
        return result

    def _prepare(self, profile, sequence, body):
        resolved = self.assets.resolve(body.get("assets", []), body["timeline"], profile)
        verified_files = {(file["type"], file.get("subfolder", ""), file["filename"])
                          for asset in resolved if any(binding["kind"] != "candidate" for binding in asset["bindings"])
                          for file in [asset["file"]]}
        line = body["timeline"]
        pointers = [item.get(field) for collection, field in (("pictures", "file"), ("voice_clips", "file"),
                    ("audio_clips", "file"), ("plates", "image")) for item in line.get(collection, [])]
        pointers += [item.get("guide") for box in line.get("boxes", []) for item in box.get("previews", [])]
        pointers += [item.get('file') for item in line.get('reference_replacements', {}).values()]
        for file in pointers:
            if file is not None and (file.get("type"), file.get("subfolder", ""), file.get("filename")) not in verified_files:
                raise APIError("unregistered_asset", "File-backed Timeline media needs a verified uploaded asset binding.", status=422)
        return self.profiles.prepare(profile, sequence, body, resolved)

    def _check_prompt_spec_write_conflicts(self, current_tl, incoming_tl):
        if not (isinstance(current_tl, dict) and isinstance(incoming_tl, dict)):
            return
        cur_boxes = {b["id"]: b for b in (current_tl.get("boxes") or ()) if isinstance(b, dict) and b.get("id")}
        for box in (incoming_tl.get("boxes") or ()):
            if not isinstance(box, dict) or not box.get("id"):
                continue
            existing = cur_boxes.get(box["id"])
            if not existing:
                continue
            self._check_video_prompt_conflict(existing, box, f"Box {box['id']!r}")
            cur_layers = {l["id"]: l for l in (existing.get("layers") or ()) if isinstance(l, dict) and l.get("id")}
            for layer in (box.get("layers") or ()):
                if not isinstance(layer, dict) or not layer.get("id"):
                    continue
                ex_layer = cur_layers.get(layer["id"])
                if ex_layer:
                    self._check_video_prompt_conflict(ex_layer, layer, f"Layer {layer['id']!r} of box {box['id']!r}")

    def _check_video_prompt_conflict(self, existing, incoming, label):
        ex_spec = existing.get("prompt_spec")
        if ex_spec is None:
            return
        inc_spec = incoming.get("prompt_spec")
        if inc_spec is None:
            # Explicit detach (prompt_spec omitted) is allowed.
            return
        norm_ex = prompt_spec.normalize_prompt_spec(ex_spec)
        norm_inc = prompt_spec.normalize_prompt_spec(inc_spec)
        if norm_ex != norm_inc:
            # Caller updated prompt_spec; sync will recompile prompt authoritatively.
            return
        raw_prompt = incoming.get("prompt")
        if isinstance(raw_prompt, str) and raw_prompt.strip():
            compiled = prompt_spec.compile_prompt_spec(norm_inc)
            if raw_prompt != compiled:
                raise APIError(
                    "invalid_arguments",
                    f"{label} is governed by prompt_spec; update prompt_spec or detach it instead of writing raw prompt directly.",
                    status=400,
                )

    def create_project(self, body, key):
        existing = self.records.lookup_key("project_create", key, digest(body))
        if existing is not None:
            return self._project_dto(existing)
        body = validate("project_create", body)
        self._normalize_track_locks(body.get("timeline"))
        try:
            prompt_spec.sync_timeline_prompts(body["timeline"])
        except ValueError as err:
            raise APIError("invalid_request", str(err), status=400) from err
        profile = self.profiles.get(body["profile"])
        sequence = "api_" + uuid.uuid4().hex
        prepared = self._prepare(profile, sequence, body)
        return self._project_dto(self.records.create_project(body, prepared, profile, key))

    def get_project(self, project_id):
        project = self.records.get_project(project_id)
        result = self._project_dto(project)
        if self.planner:
            st = dict(self.planner.native_status(_native_body(project)))
            st["full_video"] = None
            for key in ("preview_video", "partial_video", "video_export", "full_video_clock"):
                st.pop(key, None)
            result["status"] = st
            completed = self.records.latest_completed_job(project_id)
            if completed and completed["revision"] == project["revision"]:
                full = next((artifact for artifact in completed["artifacts"] if artifact["kind"] == "full_video"),None)
                if full: result["status"]["full_video"] = full
        return result

    def list_projects(self, cursor=None, limit=50):
        return self.records.list_projects(cursor, limit)

    @staticmethod
    def _strip_audio_audition_fields(clip):
        return tracks.strip_audio_audition_fields(clip)

    def _check_locked_track_mutations(self, current_timeline, incoming_timeline):
        violation = tracks.find_locked_track_violation(current_timeline, incoming_timeline)
        if violation is not None:
            raise APIError(
                violation["code"],
                violation["message"],
                status=409,
                path=violation["path"],
                details=violation["details"],
            )

    @staticmethod
    def _normalize_track_locks(timeline):
        tracks.normalize_track_locks(timeline)

    def update_project(self, project_id, body):
        body = validate("project_update", body)
        current = self.records.get_project(project_id)
        self.records._check_edit(current, body["expected_revision"])
        self._check_locked_track_mutations(current.get("timeline"), body.get("timeline"))
        self._normalize_track_locks(body.get("timeline"))
        self._check_prompt_spec_write_conflicts(current.get("timeline"), body.get("timeline"))
        try:
            prompt_spec.sync_timeline_prompts(body["timeline"])
        except ValueError as err:
            raise APIError("invalid_request", str(err), status=400) from err
        profile = self.profiles.get(current["profile"], current["profile_sha256"])
        prepared = self._prepare(profile, current["sequence"], body)
        updated = self.records.update_project(project_id, body, prepared, body["expected_revision"])
        result = self._project_dto(updated)
        if self.planner: result["invalidation"] = self.planner.invalidation(current, updated)
        return result

    def _rendered_extend_done(self, project, box_id):
        if not isinstance(box_id, str) or not box_id:
            return None
        if self.planner is not None:
            try:
                st = self.planner.native_status(_native_body(project))
            except APIError:
                st = None
            if isinstance(st, dict):
                for item in st.get("boxes") or ():
                    if isinstance(item, dict) and item.get("id") == box_id:
                        ge_done = item.get("generative_extend_done")
                        if isinstance(ge_done, str) and ge_done:
                            return ge_done
                        return None
                return None
        seq = project.get("sequence")
        if not isinstance(seq, str) or not seq:
            return None
        try:
            from .. import nodes, store
            folder = os.path.abspath(store.sequence_dir(nodes.sequences_root(), seq))
            with nodes.sequence_read_lock(folder):
                manifest = store.load_manifest(folder)
        except Exception:
            return None
        return store.rendered_extend_done_map(manifest, box_ids=(box_id,)).get(box_id)

    def extend_clip(self, project_id, body):
        from . import operations

        if not isinstance(body, dict):
            raise APIError("invalid_request", "Request must be a JSON object.", status=400)
        expected_revision = body.get("expected_revision")
        if type(expected_revision) is not int or expected_revision < 1:
            raise APIError("invalid_request", "expected_revision must be a positive integer.", status=400, path="/expected_revision")
        current = self.records.get_project(project_id)
        self.records._check_edit(current, expected_revision)
        doc = {
            key: copy.deepcopy(current[key])
            for key in ("name", "timeline", "settings", "assets", "consumer", "semantic_boxes")
            if key in current
        }
        boxes = (doc.get("timeline") or {}).get("boxes") or []
        req_box_id = body.get("box_id")
        req_box_index = body.get("box_index", body.get("index"))
        resolved_box_id = None
        if isinstance(req_box_id, str) and req_box_id.strip():
            resolved_box_id = req_box_id
        elif type(req_box_index) is int and 0 <= req_box_index < len(boxes) and isinstance(boxes[req_box_index], dict):
            resolved_box_id = boxes[req_box_index].get("id")
        rendered_done = self._rendered_extend_done(current, resolved_box_id)
        plan = operations.extend_clip(
            doc,
            box_id=req_box_id,
            box_index=req_box_index,
            direction=body.get("direction"),
            delta_frames=body.get("delta_frames"),
            snap_mode=body.get("snap_mode", "grid"),
            context_frames=body.get("context_frames"),
            ripple=body.get("ripple", True),
            carry_audio=body.get("carry_audio"),
            audio_continuation=body.get("audio_continuation"),
            audio_feather=body.get("audio_feather"),
            halo_ticks=body.get("halo_ticks", 40),
            extend_prompt=body.get("extend_prompt", body.get("prompt") or ""),
            seed=body.get("seed"),
            rendered_extend_done=rendered_done,
        )
        updated = self.update_project(project_id, {**doc, "expected_revision": expected_revision})
        return {**updated, "extend_plan": plan.to_dict()}

    def list_luts(self):
        from .. import lut as lut_mod

        lut_dir = getattr(self, "lut_dir", None)
        return {
            "api_version": 1,
            "luts": lut_mod.list_luts(lut_dir),
        }

    def get_lut_text(self, lut_name):
        from .. import lut as lut_mod

        lut_dir = lut_mod.resolve_lut_directory(getattr(self, "lut_dir", None))
        try:
            text, _, _ = lut_mod.read_lut_text(lut_dir, lut_name)
            # Validate syntax before returning to client
            lut_mod.parse_cube_lut(text, name=lut_name)
            return text
        except FileNotFoundError:
            raise APIError("not_found", f"LUT {lut_name!r} was not found.", status=404) from None
        except ValueError as err:
            raise APIError("invalid_request", str(err), status=400, path="/lut_name") from None

    def upload_lut(self, raw_bytes, filename):
        from .. import lut as lut_mod

        if not isinstance(raw_bytes, (bytes, bytearray)) or len(raw_bytes) == 0:
            raise APIError("invalid_request", "Upload requires non-empty .cube file bytes.", status=400, path="/file")
        if len(raw_bytes) > lut_mod.MAX_LUT_FILE_BYTES:
            limit_mib = lut_mod.MAX_LUT_FILE_BYTES // (1024 * 1024)
            raise APIError(
                "payload_too_large",
                f"LUT file exceeds the {limit_mib} MiB upload limit.",
                status=413,
                path="/file",
            )
        if not isinstance(filename, str) or not filename.strip():
            raise APIError("invalid_request", "LUT filename is required.", status=400, path="/filename")

        lut_dir = lut_mod.resolve_lut_directory(getattr(self, "lut_dir", None))
        try:
            lut_mod.validate_lut_path(lut_dir, filename)
        except ValueError as err:
            raise APIError("invalid_request", str(err), status=400, path="/filename") from None

        try:
            parsed, _, size_bytes = lut_mod.save_lut_to_dir(lut_dir, filename, bytes(raw_bytes))
        except UnicodeDecodeError:
            raise APIError("invalid_lut", "LUT file must be valid UTF-8 text.", status=422, path="/file") from None
        except ValueError as err:
            raise APIError("invalid_lut", str(err), status=422, path="/file") from None

        return {
            "api_version": 1,
            "lut": parsed.metadata(size_bytes=size_bytes),
        }

    def set_clip_color_grade(self, project_id, clip_id, body):
        from .. import clip_edits

        if not isinstance(body, dict):
            raise APIError("invalid_request", "Request must be a JSON object.", status=400)
        expected_revision = body.get("expected_revision")
        if type(expected_revision) is not int or expected_revision < 1:
            raise APIError("invalid_request", "expected_revision must be a positive integer.", status=400, path="/expected_revision")
        current = self.records.get_project(project_id)
        self.records._check_edit(current, expected_revision)
        doc = {
            key: copy.deepcopy(current[key])
            for key in ("name", "timeline", "settings", "assets", "consumer", "semantic_boxes")
            if key in current
        }
        tl = doc.setdefault("timeline", {"version": 1, "boxes": []})
        boxes = tl.get("boxes") or []
        target_box = next((b for b in boxes if isinstance(b, dict) and b.get("id") == clip_id), None)
        if target_box is None:
            raise APIError("not_found", f"Clip {clip_id!r} was not found in project.", status=404, path="/clip_id")
        reset = bool(body.get("reset", False))
        if reset:
            raw_grade = None
        else:
            incoming = body.get("color_grade")
            if incoming is None:
                raw_grade = None
            elif isinstance(incoming, dict) and not bool(body.get("replace", False)):
                existing = target_box.get("color_grade")
                raw_grade = dict(existing) if isinstance(existing, dict) else {}
                raw_grade.update(incoming)
            else:
                raw_grade = incoming
        try:
            normalized = clip_edits.normalize_color_grade(raw_grade, label="color_grade")
        except ValueError as err:
            raise APIError("invalid_request", str(err), status=422, path="/color_grade") from None
        if normalized is None or not clip_edits.is_color_grade_active(normalized) and normalized.get("enabled", True):
            target_box.pop("color_grade", None)
            effective_grade = None
        else:
            target_box["color_grade"] = normalized
            effective_grade = normalized
            reqs = tl.setdefault("requires", [])
            if "clip-edits-1" not in reqs:
                reqs.append("clip-edits-1")
                reqs.sort()
        updated = self.update_project(project_id, {**doc, "expected_revision": expected_revision})
        return {**updated, "clip_id": clip_id, "color_grade": effective_grade}

    def set_look_lut(self, project_id, body):
        from .. import clip_edits

        if not isinstance(body, dict):
            raise APIError("invalid_request", "Request must be a JSON object.", status=400)
        expected_revision = body.get("expected_revision")
        if type(expected_revision) is not int or expected_revision < 1:
            raise APIError("invalid_request", "expected_revision must be a positive integer.", status=400, path="/expected_revision")
        current = self.records.get_project(project_id)
        self.records._check_edit(current, expected_revision)
        doc = {
            key: copy.deepcopy(current[key])
            for key in ("name", "timeline", "settings", "assets", "consumer", "semantic_boxes")
            if key in current
        }
        tl = doc.setdefault("timeline", {"version": 1, "boxes": []})
        reset = bool(body.get("reset", False))
        if reset:
            raw_lut = None
        else:
            incoming = body.get("look_lut")
            if incoming is None:
                raw_lut = None
            elif isinstance(incoming, dict):
                if "lut_name" not in incoming:
                    existing_look = tl.get("look_lut")
                    if isinstance(existing_look, str):
                        raw_lut = {"lut_name": existing_look, **incoming}
                    elif isinstance(existing_look, dict):
                        raw_lut = dict(existing_look)
                        raw_lut.update(incoming)
                    else:
                        raw_lut = incoming
                elif incoming["lut_name"] is None or (isinstance(incoming["lut_name"], str) and not incoming["lut_name"].strip()):
                    raw_lut = None
                else:
                    existing_look = tl.get("look_lut")
                    raw_lut = dict(existing_look) if isinstance(existing_look, dict) else {}
                    raw_lut.update(incoming)
            else:
                raw_lut = incoming
        try:
            normalized = clip_edits.normalize_look_lut(raw_lut, label="look_lut")
        except ValueError as err:
            raise APIError("invalid_request", str(err), status=422, path="/look_lut") from None
        if normalized is None:
            tl.pop("look_lut", None)
        else:
            tl["look_lut"] = normalized
            reqs = tl.setdefault("requires", [])
            if "clip-edits-1" not in reqs:
                reqs.append("clip-edits-1")
                reqs.sort()
        updated = self.update_project(project_id, {**doc, "expected_revision": expected_revision})
        return {**updated, "look_lut": normalized}

    def plan_project(self, project_id, body):
        body = validate("plan_create", body)
        project = self.records.get_project(project_id)
        if project["revision"] != body["expected_revision"]:
            raise APIError("revision_conflict", "Project revision has changed.", status=409,
                           details={"current_revision": project["revision"]})
        if self.planner is None:
            raise APIError("planner_unavailable", "Timeline planner is unavailable.", status=503)
        return self.planner.plan(project, body["selection"])

    def workflow(self, project_id, mode="fork"):
        project = self.records.get_project(project_id)
        # Export remains available when a pinned model has gone offline.
        return self.profiles.workflow(project["profile_snapshot"], project, mode=mode)

    def create_job(self, project_id, body, key):
        if self.jobs is None: raise APIError("renderer_unavailable", "Timeline job worker is unavailable.", status=503)
        return self.jobs.accept(project_id, body, key)

    def get_job(self, job_id):
        if self.jobs is None: raise APIError("renderer_unavailable", "Timeline job worker is unavailable.", status=503)
        return self.jobs.get(job_id)

    async def resume_job(self, job_id):
        if self.jobs is None: raise APIError("renderer_unavailable", "Timeline job worker is unavailable.", status=503)
        return await self.jobs.resume(job_id)

    async def cancel_job(self, job_id):
        if self.jobs is None: raise APIError("renderer_unavailable", "Timeline job worker is unavailable.", status=503)
        return await self.jobs.cancel(job_id)

    async def abandon_job(self, job_id, body):
        if self.jobs is None: raise APIError("renderer_unavailable", "Timeline job worker is unavailable.", status=503)
        return await self.jobs.abandon(job_id, body)

    def list_takes(self, project_id, box_id):
        from .. import nodes, takes, timeline_node
        project = self.records.get_project(project_id)
        if not isinstance(box_id,str) or box_id not in {box["id"] for box in project["timeline"]["boxes"]}:
            raise APIError("invalid_selection","Specify an existing box ID.",path="/box")
        body = _native_body(project, box_id)
        try:
            parsed, seq_folder, known, context = timeline_node.read_request(body)
        except takes.ERRORS:
            raise APIError("invalid_selection","Native takes cannot be listed for this box.",status=409) from None
        with nodes.sequence_read_lock(seq_folder):
            sequence = takes._Sequence(body, parsed=parsed, folder=seq_folder, known=known, context=context)
            folder = contained(self.assets.roots["output"],sequence.folder)
            try:
                listing = takes.listing_for_sequence(sequence, box_id)
            except takes.ERRORS:
                listing = {"ok": False}
            if not listing.get("ok"): raise APIError("invalid_selection","Native takes cannot be listed for this box.",status=409)
            saved_by_folder = {take["folder"]: take for take in sequence.saved}
            result = {"api_version":1,"project_id":project_id,"revision":project["revision"],"busy":bool(project["lease"]) or listing["busy"],"box":None,"bridge":None}
            pending_takes = []
            pending_videos = []
            for kind in ("box","bridge"):
                group = listing.get(kind)
                if group is None: continue
                items = []
                for item in group["takes"]:
                    native = saved_by_folder[item["folder"]]
                    directory = contained(folder,folder/item["folder"])
                    try: proof = _take_identity(directory,native["entry"])
                    except (OSError,KeyError,TypeError): continue
                    identity = {"project_id":project_id,"box_id":box_id,"kind":kind,"folder":item["folder"],"proof":proof}
                    identifier = "take_"+digest(identity)
                    pending_takes.append({**identity,"id":identifier,"seed":item["seed"],"created":item["created"]})
                    entry_dto = {key:copy.deepcopy(item[key]) for key in ("seed","created","usable","why","bytes")}
                    entry_dto["id"] = identifier
                    items.append(entry_dto)
                    if self.artifacts:
                        pending_videos.append((entry_dto, proof["files"][native["entry"]["video"]["file"]]))
                result[kind] = {"in_use":group["in_use"],"takes":items,"warnings":group.get("warnings",[])}
        if pending_takes:
            batch_put = getattr(self.records, "put_immutable_blob_records", None)
            if callable(batch_put):
                batch_put("take", pending_takes)
            else:
                for take_record in pending_takes:
                    self.records.put_immutable_blob_record("take", take_record)
        if self.artifacts and pending_videos:
            batch_finder = getattr(self.records, "find_artifacts", None)
            if callable(batch_finder):
                artifacts_by_sha = batch_finder(project_id, [sha for _, sha in pending_videos])
                for entry_dto, video_sha in pending_videos:
                    artifact = artifacts_by_sha.get(video_sha)
                    if artifact:
                        entry_dto["video"] = {key: copy.deepcopy(value) for key, value in artifact.items() if key != "blob"}
            else:
                for entry_dto, video_sha in pending_videos:
                    artifact = self.records.find_artifact(project_id, video_sha)
                    if artifact:
                        entry_dto["video"] = self.artifacts.get(artifact["id"])
        return result

    def _take_fault(self, point):
        """Crash-window seam; ownership persists until native state reconciles."""

    def use_take(self, project_id, body):
        from .. import nodes, takes
        from .artifacts import Artifacts
        from .planning import native_status
        body = validate("take_use",body)
        project = self.records.get_project(project_id)
        if project.get("lease") and project["lease"]["kind"] == "mutation":
            operation = self.records.get_mutation(project["lease"]["id"])
            if operation["intent"]["request"] == body: return self._reconcile_take(operation)
        self.records._check_edit(project,body["expected_revision"])
        chosen = self.records.get_blob_record("take",body["take_id"])
        if (chosen["project_id"],chosen["box_id"],chosen["kind"]) != (project_id,body["box"],body["kind"]):
            raise APIError("invalid_selection","Take belongs to another project or unit.",status=409)
        authored = copy.deepcopy(project["authored"])
        targets = authored["timeline"]["boxes"] if body["kind"] == "box" else authored["timeline"].get("bridges",[])
        field = "id" if body["kind"] == "box" else "before"
        target = next((item for item in targets if item[field] == body["box"]),None)
        if target is None: raise APIError("invalid_selection","Selected unit no longer exists.",status=409)
        box_for_lock = next(
            (b for b in authored["timeline"].get("boxes", []) if isinstance(b, dict) and b.get("id") == body["box"]),
            None,
        )
        if isinstance(box_for_lock, dict) and tracks.is_track_locked(authored["timeline"], box_for_lock.get("track")):
            tid = box_for_lock.get("track")
            track_obj = next(
                (t for t in (authored["timeline"].get("tracks") or ()) if isinstance(t, dict) and t.get("id") == tid),
                None,
            )
            track_name = (track_obj.get("name") if isinstance(track_obj, dict) else None) or tid
            raise APIError(
                "track_locked",
                f"Track '{track_name}' ({tid}) is locked and its takes cannot be switched. Unlock it first.",
                status=409,
                path="/timeline/boxes" if body["kind"] == "box" else "/timeline/bridges",
                details={"track_id": tid, "track_name": track_name},
            )
        target["seed"] = chosen["seed"]
        profile = self.profiles.get(project["profile"],project["profile_sha256"])
        prepared = self._prepare(profile,project["sequence"],authored)
        updated = {**project,"authored":authored,"prepared":prepared}
        from .. import store
        seq_folder = store.sequence_dir(nodes.sequences_root(), project["sequence"])
        with nodes.sequence_lock(seq_folder):
            sequence = takes._Sequence(_native_body(updated,body["box"]))
            folder = contained(self.assets.roots["output"],sequence.folder)
            try: proof = _take_identity(contained(folder,folder/chosen["folder"]),chosen["proof"]["entry"])
            except (OSError,KeyError,TypeError):
                raise APIError("take_changed","Saved take is unavailable or changed.",status=409) from None
            if proof != chosen["proof"]: raise APIError("take_changed","Saved take bytes have changed.",status=409)
            native = next((take for take in sequence.saved if take["folder"] == chosen["folder"]),None)
            if native is None or sequence.why(native): raise APIError("take_incompatible","Take no longer fits this Timeline and its saved neighbours.",status=409)
            unit_id = body["kind"]+":"+body["box"]
            include_kw = {"include_box_ids": (body["box"],)} if body["kind"] == "box" else {"include_bridge_ids": (body["box"],)}
            unit = next(item for item in self.planner._units(updated, **include_kw) if item["id"] == unit_id)
            inspector = self.artifacts or Artifacts(self.records,self.assets.roots["output"])
            inspector._inspect(folder/chosen["folder"]/native["entry"]["video"]["file"],updated,
                {"audio_sample_rate":native["entry"].get("audio_sample_rate")},unit["frames"])
            before = native_status(_native_body(project))
        intent = {"request":body,"body":authored,"prepared":prepared,"chosen":chosen,"before":before,
                  "before_body":_native_body(project),"owner_token":secrets.token_hex(32),"unit_id":unit_id}
        operation = self.records.reserve_mutation(project_id,body["expected_revision"],intent)
        return self._reconcile_take(operation)

    def _reconcile_take(self, operation):
        from .. import nodes, takes, store
        from .planning import native_status
        intent = operation["intent"]
        project = self.records.get_project(operation["project_id"])
        if operation["state"] == "completed": return self._project_dto(project)
        updated = {**project,"prepared":intent["prepared"],"authored":intent["body"]}
        chosen = intent["chosen"]
        uncertain = APIError("take_needs_reconciliation","Take files and project revision need reconciliation; the project remains reserved.",status=409,
                             details={"operation_id":operation["id"]})
        seq_folder = store.sequence_dir(nodes.sequences_root(), project["sequence"])
        with nodes.sequence_lock(seq_folder):
            folder = contained(self.assets.roots["output"],seq_folder)
            def matches():
                sequence = takes._Sequence(_native_body(updated,chosen["box_id"]))
                entry = sequence.in_use(chosen["kind"],chosen["box_id"])
                if entry is None: return False
                return _take_identity(folder,entry) == chosen["proof"]
            try:
                current = native_status(intent["before_body"])
                if not matches():
                    if current["manifest_sha256"] != intent["before"]["manifest_sha256"]: raise uncertain
                    owner = {"project_id":project["id"],"operation_id":operation["id"],"owner_token":intent["owner_token"]}
                    result = takes.use({**_native_body(updated,chosen["box_id"]),"take":chosen["folder"],"created":chosen["created"],
                                        "bridge":chosen["kind"] == "bridge"},managed_owner=owner)
                    if not result.get("ok"):
                        if native_status(intent["before_body"])["manifest_sha256"] == intent["before"]["manifest_sha256"]:
                            self.records.abort_mutation(operation["id"])
                            raise APIError("take_incompatible","Native take selection was refused; the revision is unchanged.",status=409)
                        raise uncertain
                    self._take_fault("after_take_switch")
                after = native_status(_native_body(updated))
                if not matches() or any(after["unit_evidence"].get(key) != value for key,value in intent["before"]["unit_evidence"].items()
                                        if key != intent["unit_id"]): raise uncertain
            except (OSError,KeyError,TypeError,ValueError) as error:
                if isinstance(error,APIError): raise
                raise uncertain from None
        # The native lock is released; the durable lease excludes other writers.
        include_kw = (
            {"include_box_ids": (chosen["box_id"],)}
            if chosen["kind"] == "box"
            else {"include_bridge_ids": (chosen["box_id"],)}
        )
        unit = next(item for item in self.planner._units(updated, **include_kw) if item["id"] == intent["unit_id"])
        self.records.put_blob_record("unit",{"id":project["id"]+":"+unit["id"],"verified":True,
            "input_sha256":unit["input_sha256"],"native_sha256":after["unit_evidence"][unit["id"]],"take_id":chosen["id"]})
        return self._project_dto(self.records.finish_mutation(operation["id"],intent["body"],intent["prepared"]))

    def reconcile_mutations(self):
        for operation in self.records.pending_mutations():
            try: self._reconcile_take(operation)
            except APIError:
                LOGGER.warning("Timeline take mutation remains reserved: %s",operation["id"])

    def export_project(self, project_id, body):
        """Export a managed project as a delivery video, lossless audio stems, or NLE interchange artifact."""
        if self.artifacts is None:
            raise APIError("artifacts_unavailable", "Artifacts are unavailable.", status=503)
        if not isinstance(body, dict):
            raise APIError("invalid_request", "Export request must be a JSON object.", status=400)
        kind = str(body.get("kind") or "video").lower()
        if kind not in ("video", "stems", "interchange", "subtitles"):
            raise APIError(
                "invalid_request",
                f"Unsupported export kind {kind!r}; choose 'video', 'stems', 'interchange', or 'subtitles'.",
                status=400,
            )
        expected_revision = body.get("expected_revision")
        if type(expected_revision) is not int or expected_revision < 1:
            raise APIError("invalid_request", "expected_revision must be a positive integer.", status=400)
        project = self.records.get_project(project_id)
        if project.get("lease"):
            raise APIError("project_busy", "Project has an active render job or take mutation; wait for it to finish before exporting.", status=409)
        if project["revision"] != expected_revision:
            raise APIError("revision_conflict", "Project revision has changed.", status=409,
                           details={"current_revision": project["revision"]})

        from .. import nodes, store, timeline_node, track_output
        export_job = {
            "id": f"export_{project_id}_{project['revision']}_{uuid.uuid4().hex[:8]}",
            "created": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        }
        native = _native_body(project)

        if kind == "subtitles":
            subtitle_fields = ("format", "source", "include_speakers", "in_frame", "out_frame")
            req = {**native, **{k: body[k] for k in subtitle_fields if k in body and body[k] is not None}}
            res = timeline_node.request_export_subtitles(req)
            if not res.get("ok"):
                raise APIError("export_failed", res.get("error", "Subtitle export failed."), status=422)
            artifact = self.artifacts.snapshot(
                project,
                export_job,
                res["view"],
                expected_frames=0,
                kind=f"subtitles_{res['format']}",
            )
            return {
                "api_version": 1,
                "project_id": project_id,
                "revision": project["revision"],
                "kind": "subtitles",
                "format": res["format"],
                "source": res["source"],
                "cues": res["cues"],
                "include_speakers": res.get("include_speakers", False),
                "in_frame": res.get("in_frame"),
                "out_frame": res.get("out_frame"),
                "artifact": artifact,
            }

        if kind == "interchange":
            interchange_fields = (
                "format", "output_fps", "include_stems", "include_media", "start_tc_frames", "media_path_mode",
                "in_frame", "out_frame",
            )
            req = {**native, **{k: body[k] for k in interchange_fields if k in body and body[k] is not None}}
            if req.get("include_stems"):
                stem_opt_fields = (
                    "stem_format", "audio_routing", "generated_gain_db", "soundtrack_gain_db",
                    "audio_clip_protection", "room_tone_matching", "loudness_preset", "loudness_target_lufs",
                )
                for k in stem_opt_fields:
                    if k in body and body[k] is not None:
                        req[k] = body[k]
            if "output_fps" not in req:
                profile_fps = (project.get("profile_snapshot") or {}).get("output_fps")
                if profile_fps:
                    req["output_fps"] = profile_fps
            res = timeline_node.request_export_interchange(req)
            if not res.get("ok"):
                raise APIError("export_failed", res.get("error", "Timeline interchange export failed."), status=422)
            artifact = self.artifacts.snapshot(
                project,
                export_job,
                res["view"],
                expected_frames=0,
                kind=f"interchange_{res['format']}",
            )
            return {
                "api_version": 1,
                "project_id": project_id,
                "revision": project["revision"],
                "kind": "interchange",
                "format": res["format"],
                "fps": res.get("fps"),
                "clips": res.get("clips"),
                "tracks": res.get("tracks"),
                "transitions": res.get("transitions"),
                "in_frame": res.get("in_frame"),
                "out_frame": res.get("out_frame"),
                "artifact": artifact,
            }

        if kind == "stems":
            stem_fields = (
                "stem_format", "audio_routing", "generated_gain_db", "soundtrack_gain_db",
                "audio_clip_protection", "room_tone_matching", "loudness_preset", "loudness_target_lufs",
                "in_frame", "out_frame",
            )
            req = {**native, **{k: body[k] for k in stem_fields if k in body and body[k] is not None}}
            res = timeline_node.request_export_stems(req)
            if not res.get("ok"):
                raise APIError("export_failed", res.get("error", "Audio stem export failed."), status=422)
            stem_artifacts = []
            for item in res.get("stems", ()):
                desc = {**item["view"], "audio_sample_rate": item.get("sample_rate")}
                stem_artifacts.append({
                    "role": item["role"],
                    "format": item["format"],
                    "artifact": self.artifacts.snapshot(
                        project, export_job, desc, expected_frames=0, kind=f"audio_stem_{item['role']}"
                    ),
                })
            stem_out = {
                "api_version": 1,
                "project_id": project_id,
                "revision": project["revision"],
                "kind": "stems",
                "format": res["format"],
                "audio_routing": res["audio_routing"],
                "in_frame": res.get("in_frame"),
                "out_frame": res.get("out_frame"),
                "stems": stem_artifacts,
            }
            if res.get("loudness"):
                stem_out["loudness"] = res["loudness"]
            return stem_out

        # kind == "video"
        video_fields = (
            "quality", "profile", "container", "video_codec", "crf", "video_bitrate",
            "aspect_preset", "framing_mode",
            "audio_format", "audio_bitrate", "audio_routing", "generated_gain_db",
            "soundtrack_gain_db", "audio_clip_protection", "room_tone_matching", "loudness_preset",
            "loudness_target_lufs", "export_stems", "stem_format",
            "export_subtitles", "subtitle_format", "subtitle_source",
            "subtitle_include_speakers", "burn_in_captions",
            "color_match", "declick_seams", "balance_clips",
            "in_frame", "out_frame",
        )
        req = {**native, **{k: body[k] for k in video_fields if k in body and body[k] is not None}}
        res = timeline_node.request_video_build(req)
        if not res.get("ok"):
            raise APIError("export_failed", res.get("error", "Video export failed."), status=422)

        seq_folder = store.sequence_dir(nodes.sequences_root(), project["sequence"])
        # Wait for any background export thread to finish before snapshotting.
        nodes.wait_full_video(seq_folder, timeout=EXPORT_WAIT_TIMEOUT)

        # Re-read manifest, verify build state, and select only the fingerprint-matched record.
        with nodes.sequence_read_lock(seq_folder):
            manifest = store.load_manifest(seq_folder)
        spec = delivery.resolve_delivery_spec(req, default_crf=timeline_node.FULL_VIDEO_CRF, check_available=False)
        is_default_mp4 = bool(spec.get("is_default_mp4", True))
        quality = req.get("quality", "draft")
        parsed = rules.parse(req["timeline"])
        from .. import sequence_mastering
        requested_mastering = sequence_mastering.normalize_options(req)
        track_mode, candidates = _expected_export_candidates(
            seq_folder, req, manifest, spec, quality,
            parsed=parsed, store=store, timeline_node=timeline_node, track_output=track_output,
        )
        expected_fps = {
            tag
            for _, fp in candidates
            if fp is not None
            for tag in (fp, sequence_mastering.cache_tag(fp, requested_mastering, timeline=parsed))
        }

        if track_mode:
            if not is_default_mp4:
                delivery_fp = candidates[0][1] if candidates else None
                if delivery_fp:
                    build_states = [track_output.state(seq_folder, "full", f"delivery:{delivery_fp[:12]}")]
                else:
                    build_states = [track_output.delivery_state(seq_folder)]
            elif quality == "master":
                build_states = [track_output.state(seq_folder, "full", "master")]
            else:
                build_states = [
                    track_output.state(seq_folder, "full", "draft"),
                    track_output.state(seq_folder, "full", "master"),
                ]
        else:
            if not is_default_mp4:
                build_states = [nodes.full_video_state(seq_folder, "delivery")]
            elif quality == "master":
                build_states = [nodes.full_video_state(seq_folder, "full")]
            else:
                build_states = [
                    nodes.full_video_state(seq_folder, "draft"),
                    nodes.full_video_state(seq_folder, "full"),
                ]

        state_error = None
        for st in build_states:
            if not isinstance(st, dict):
                continue
            if st.get("building"):
                raise APIError("export_failed", "Video export timed out while building.", status=422)
            err = st.get("error")
            if err:
                st_fp = st.get("fingerprint") if "fingerprint" in st else st.get("key")
                if not expected_fps or st_fp is None or st_fp in expected_fps:
                    raise APIError("export_failed", err, status=422)
                if state_error is None:
                    state_error = err

        rec = None
        for key, expected_fp in candidates:
            cand = manifest.get(key)
            if (
                isinstance(cand, dict)
                and cand.get("file")
                and expected_fp is not None
                and cand.get("sources") == expected_fp
                and sequence_mastering.options_match(cand.get("mastering"), requested_mastering)
            ):
                rec = cand
                break
        if rec is None:
            err = (
                state_error
                or res.get("export_error")
                or ((res.get("delivery_video") or {}).get("error") if not is_default_mp4 else None)
                or (res.get("video_export") or {}).get("error")
                or "Exported video file was not produced."
            )
            raise APIError("export_failed", err, status=422)

        if isinstance(rec.get("output_frames"), int) and rec["output_frames"] > 0:
            expected_frames = int(rec["output_frames"])
        else:
            expected_frames = _fallback_output_frames(project, rec, parsed)
        descriptor = {
            "filename": rec["file"],
            "subfolder": f"h3_sequences/{project['sequence']}",
            "type": "output",
            "output_frames": expected_frames,
        }
        video_artifact = self.artifacts.snapshot(
            project, export_job, descriptor, expected_frames=expected_frames,
            kind="delivery_video" if not is_default_mp4 else "full_video",
        )
        stem_artifacts = []
        for item in rec.get("stems") or ():
            s_desc = {
                "filename": item["file"],
                "subfolder": f"h3_sequences/{project['sequence']}",
                "type": "output",
                "audio_sample_rate": item.get("sample_rate"),
            }
            stem_artifacts.append({
                "role": item["role"],
                "format": item["format"],
                "artifact": self.artifacts.snapshot(
                    project, export_job, s_desc, expected_frames=0, kind=f"audio_stem_{item['role']}"
                ),
            })
        subtitle_artifacts = []
        for item in rec.get("subtitles") or ():
            sub_desc = {
                "filename": item["file"],
                "subfolder": f"h3_sequences/{project['sequence']}",
                "type": "output",
            }
            subtitle_artifacts.append({
                "format": item["format"],
                "source": item.get("source"),
                "cues": item.get("cues"),
                "artifact": self.artifacts.snapshot(
                    project, export_job, sub_desc, expected_frames=0, kind=f"subtitles_{item['format']}"
                ),
            })
        video_out = {
            "api_version": 1,
            "project_id": project_id,
            "revision": project["revision"],
            "kind": "video",
            "delivery": rec.get("delivery") or spec,
            "artifact": video_artifact,
            "stems": stem_artifacts,
            "subtitles": subtitle_artifacts,
        }
        if rec.get("loudness"):
            video_out["loudness"] = rec["loudness"]
        if rec.get("mastering"):
            video_out["mastering"] = rec["mastering"]
        return video_out

# static-configuration-interop-v1

# captured-api-delivery-v2

# configured-production-size-v1
