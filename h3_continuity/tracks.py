"""Pure typed track placement and validation. No torch or timeline import."""
import copy

FEATURE = "timeline-tracks-1"
TYPES = ("video", "audio", "text")


def _error(message):
    raise ValueError(f"H3 Timeline tracks: {message}")


def placements(data, duration=None):
    duration = duration or (lambda box, index: box["frames"])
    cursor, result = 0, []
    for index, box in enumerate(data["boxes"]):
        start = box.get("start") if "tracks" in data else cursor
        cursor = start + duration(box, index)
        result.append(dict(id=box["id"], track=box.get("track", "legacy"), start=start, end=cursor))
    return result


def duration_frames(data, duration=None):
    return max((p["end"] for p in placements(data, duration)), default=0)


def start_frame(data, box_id):
    return next((p["start"] for p in placements(data) if p["id"] == box_id), 0)


def visible_clip_at(data, frame, *, spans=None, disabled_ids=None, priority=None):
    """Return the visible clip ID at timeline `frame`, accounting for disabled clips, track priority, and overlap switches."""
    if frame < 0:
        return None
    if spans is None:
        spans = placements(data)
    if disabled_ids is None:
        disabled_ids = {b["id"] for b in data.get("boxes", []) if b.get("disabled") is True}
    if priority is None:
        priority = {t["id"]: i for i, t in enumerate(data.get("tracks") or [{"id": "legacy"}])}
    active = [p for p in spans if p["id"] not in disabled_ids and p["start"] <= frame < p["end"]]
    if not active:
        return None
    active.sort(key=lambda p: priority.get(p["track"], -1))
    top = active[-1]
    switches = data.get("overlap_switches") or ()
    if switches:
        active_by_id = {p["id"]: p for p in active}
        for sw in switches:
            sw_from = sw.get("from")
            sw_to = sw.get("to")
            if top["id"] in (sw_from, sw_to) and sw_from in active_by_id and sw_to in active_by_id:
                top = active_by_id[sw_from if frame < sw["at"] else sw_to]
                break
    return top["id"]


def bridge_occluded(data, box_id, *, spans=None, placement_by_id=None, disabled_ids=None, priority=None):
    """Return True if an inserting bridge before `box_id` is occluded by disabled clips, track priority, or overlap switches."""
    if spans is None:
        spans = placements(data)
    if placement_by_id is None:
        placement_by_id = {p["id"]: p for p in spans}
    after_p = placement_by_id.get(box_id)
    if after_p is None:
        return True
    if disabled_ids is None:
        disabled_ids = {b["id"] for b in data.get("boxes", []) if b.get("disabled") is True}
    if priority is None:
        priority = {t["id"]: i for i, t in enumerate(data.get("tracks") or [{"id": "legacy"}])}
    cut = after_p["start"]
    if visible_clip_at(data, cut, spans=spans, disabled_ids=disabled_ids, priority=priority) != box_id:
        return True
    pred = next(
        (p["id"] for p in spans if p["id"] != box_id and p["track"] == after_p["track"] and p["end"] == cut),
        None,
    )
    if pred is not None and cut > 0:
        if visible_clip_at(data, cut - 1, spans=spans, disabled_ids=disabled_ids, priority=priority) != pred:
            return True
    return False


def output_spans(data, active_bridges=None):
    active = set(active_bridges) if active_bridges is not None else None
    spans = placements(data)
    placement_by_id = {p["id"]: p for p in spans}
    disabled_ids = {b["id"] for b in data.get("boxes", []) if b.get("disabled") is True}
    priority = {t["id"]: i for i, t in enumerate(data.get("tracks") or [{"id": "legacy"}])}

    def _bridge_adjacent_disabled(b):
        if not disabled_ids:
            return False
        bid = b.get("before")
        if bid in disabled_ids:
            return True
        pred = predecessor(data, bid)
        return pred in disabled_ids

    events = sorted(
        (
            dict(at=placement_by_id[b["before"]]["start"], frames=b["frames"], id=b["before"])
            for b in data.get("bridges", [])
            if b.get("mode", "insert") in ("insert", "flf2va")
            and not b.get("bypass")
            and not _bridge_adjacent_disabled(b)
            and (active is None or b["before"] in active)
            and not bridge_occluded(
                data,
                b["before"],
                spans=spans,
                placement_by_id=placement_by_id,
                disabled_ids=disabled_ids,
                priority=priority,
            )
        ),
        key=lambda b: b["at"],
    )
    result, frame, output = [], 0, 0
    for event in events:
        at = event["at"]
        if at > frame:
            result.append(dict(start=frame, end=at, outputStart=output, outputEnd=output+at-frame, bridgeId=None))
            output += at-frame
        result.append(dict(start=at, end=at, outputStart=output, outputEnd=output+event["frames"], bridgeId=event["id"]))
        output += event["frames"]
        frame = at
    end = max((p["end"] for p in spans), default=0)
    if end > frame:
        result.append(dict(start=frame, end=end, outputStart=output, outputEnd=output+end-frame, bridgeId=None))
    return result


def output_frame(data, frame, active_bridges=None):
    return frame + sum(p["outputEnd"]-p["outputStart"] for p in output_spans(data, active_bridges=active_bridges)
                       if p["bridgeId"] and p["start"] <= frame)


def timeline_frame(data, frame, active_bridges=None):
    span = next((p for p in output_spans(data, active_bridges=active_bridges) if p["outputStart"] <= frame < p["outputEnd"]), None)
    return (dict(frame=span["start"]+(0 if span["bridgeId"] else frame-span["outputStart"]), bridgeId=span["bridgeId"])
            if span else dict(frame=duration_frames(data), bridgeId=None))


def _clip_disabled(parsed, index):
    flags = getattr(parsed, "disabled", None) or ()
    return bool(flags[index]) if 0 <= index < len(flags) else False


def document(parsed):
    """Validated frame layout for consumers that own a parsed Timeline rather than its raw JSON."""
    if parsed.tracks is not None:
        boxes = [
            dict(
                id=b.id,
                track=parsed.placements[b.id]["track"],
                start=parsed.placements[b.id]["start"],
                frames=parsed.placements[b.id]["end"] - parsed.placements[b.id]["start"],
                **({"disabled": True} if _clip_disabled(parsed, i) else {}),
            )
            for i, b in enumerate(parsed.boxes)
        ]
        return dict(tracks=parsed.tracks, boxes=boxes, bridges=parsed.all_bridges, overlap_switches=parsed.overlap_switches)
    from . import timeline as rules
    cursor = 0
    boxes = []
    for i, b in enumerate(parsed.boxes):
        vis = rules.visible_frames(parsed, i)
        boxes.append(
            dict(
                id=b.id,
                track="legacy",
                start=cursor,
                frames=vis,
                **({"disabled": True} if _clip_disabled(parsed, i) else {}),
            )
        )
        cursor += vis
    return dict(
        tracks=[dict(id="legacy", type="video")],
        boxes=boxes,
        bridges=parsed.all_bridges,
        overlap_switches=parsed.overlap_switches,
    )


def previous_entry(parsed, index, entries):
    from . import timeline as rules
    previous = rules.previous_index(parsed, index)
    return entries.get(previous + 1) if previous is not None else None


def predecessor(data, box_id, duration=None):
    spans = placements(data, duration)
    at = next((p for p in spans if p["id"] == box_id), None)
    return next((p["id"] for p in spans if at and p["id"] != box_id and p["track"] == at["track"]
                 and p["end"] == at["start"]), None)


def reconcile_overlap_switches(data, duration=None):
    """Clamp or drop overlap switches to match current clip placements (parity with h3c_tracks.mjs)."""
    if (
        not isinstance(data, dict)
        or not isinstance(data.get("tracks"), list)
        or not isinstance(data.get("overlap_switches"), list)
        or not data["overlap_switches"]
    ):
        return {"clamped": 0, "removed": 0, "changed": False}

    by_id = {p["id"]: p for p in placements(data, duration)}
    used_ids = set()
    for track in data.get("tracks") or []:
        if isinstance(track, dict) and isinstance(track.get("id"), str) and track["id"]:
            used_ids.add(track["id"])
    for box in data.get("boxes") or []:
        if isinstance(box, dict):
            if isinstance(box.get("id"), str) and box["id"]:
                used_ids.add(box["id"])
            for layer in box.get("layers") or []:
                if isinstance(layer, dict) and isinstance(layer.get("id"), str) and layer["id"]:
                    used_ids.add(layer["id"])

    windows = []
    kept = []
    clamped = 0
    removed = 0
    for sw in data["overlap_switches"]:
        if not isinstance(sw, dict) or not isinstance(sw.get("id"), str) or not sw["id"] or sw["id"] in used_ids:
            removed += 1
            continue
        sw_from = sw.get("from")
        sw_to = sw.get("to")
        a = by_id.get(sw_from) if isinstance(sw_from, str) else None
        b = by_id.get(sw_to) if isinstance(sw_to, str) else None
        if not a or not b or a["track"] == b["track"]:
            removed += 1
            continue
        start, end = max(a["start"], b["start"]), min(a["end"], b["end"])
        if end - start < 2:
            removed += 1
            continue
        pair = {sw_from, sw_to}
        if any(s < end and start < e and (pair & existing) for s, e, existing in windows):
            removed += 1
            continue

        prev_fade = sw.get("fade")
        prev_at = sw.get("at")
        prev_sound = sw.get("sound")
        fade = max(0, min(12, prev_fade if type(prev_fade) is int else 0))
        min_at, max_at = start + 1, end - 1
        while fade >= 0:
            min_at = max(start + 1, start + fade // 2)
            max_at = min(end - 1, end - (fade + 1) // 2)
            if min_at <= max_at:
                break
            fade -= 1
        if fade < 0 or min_at > max_at:
            removed += 1
            continue
        base_at = prev_at if type(prev_at) is int else (start + end) // 2
        next_at = max(min_at, min(max_at, base_at))
        next_sound = prev_sound if prev_sound in ("screen", sw_from, sw_to) else "screen"
        if (
            type(prev_fade) is not int or fade != prev_fade
            or type(prev_at) is not int or next_at != prev_at
            or next_sound != prev_sound
        ):
            sw["fade"] = fade
            sw["at"] = next_at
            sw["sound"] = next_sound
            clamped += 1
        used_ids.add(sw["id"])
        windows.append((start, end, pair))
        kept.append(sw)

    data["overlap_switches"] = kept
    return {"clamped": clamped, "removed": removed, "changed": clamped > 0 or removed > 0}


def validate_data(data, duration=None):
    if "tracks" not in data:
        if any("track" in b or "start" in b for b in data.get("boxes", []) or []) or "text_lanes" in data or "overlap_switches" in data:
            _error("placement needs tracks")
        return
    if FEATURE not in data.get("requires", []):
        _error(f"tracks require {FEATURE}")
    if not isinstance(data["tracks"], list):
        _error("tracks must be a list")
    ids, kinds = set(), {}

    def identity(value):
        if not isinstance(value, str) or not value or value in ids:
            _error("IDs must be nonempty and unique")
        ids.add(value)

    def kind(value, expected):
        if kinds.get(value) != expected:
            _error(f"unknown or wrong-type {expected} track {value}")

    for track in data["tracks"]:
        if not isinstance(track, dict) or track.get("type") not in TYPES or not isinstance(track.get("name"), str):
            _error("invalid track")
        if "locked" in track and type(track["locked"]) is not bool:
            _error("track locked must be a boolean")
        identity(track.get("id")); kinds[track["id"]] = track["type"]
    for box in data["boxes"]:
        identity(box.get("id")); kind(box.get("track"), "video")
        if type(box.get("start")) is not int or not 0 <= box["start"] <= 9007199254740991:
            _error(f"clip {box['id']} start must be a nonnegative integer")
        for layer in box.get("layers", []):
            identity(layer.get("id"))
    spans = placements(data, duration)
    indexed_spans = [{**p, "num": idx + 1} for idx, p in enumerate(spans)]
    for track in data["tracks"]:
        rows = sorted((p for p in indexed_spans if p["track"] == track["id"]), key=lambda p: (p["start"], p["num"]))
        for left, right in zip(rows, rows[1:]):
            if right["start"] < left["end"]:
                overlap = left["end"] - right["start"]
                unit = "frame" if overlap == 1 else "frames"
                _error(
                    f"clips overlap on {track['name']} "
                    f"(Clip {left['num']} and Clip {right['num']} overlap by {overlap} {unit})"
                )
    occupied = set()
    for field, expected in (("audio_clips", "audio"), ("text_lanes", "text")):
        if not isinstance(data.get(field, []), list):
            _error(f"{field} must be a list")
        for item in data.get(field, []):
            if not isinstance(item, dict):
                _error(f"invalid {field} item")
            kind(item.get("track"), expected)
            if item["track"] in occupied:
                _error(f"{expected} track already has a source")
            occupied.add(item["track"])
    windows = []
    if not isinstance(data.get("overlap_switches", []), list):
        _error("overlap switches must be a list")
    for switch in data.get("overlap_switches", []):
        if not isinstance(switch, dict):
            _error("invalid overlap switch")
        identity(switch.get("id"))
        a = next((p for p in spans if p["id"] == switch.get("from")), None)
        b = next((p for p in spans if p["id"] == switch.get("to")), None)
        if not a or not b or a["track"] == b["track"]:
            _error("switch needs clips on different video tracks")
        start, end = max(a["start"], b["start"]), min(a["end"], b["end"])
        at, fade = switch.get("at"), switch.get("fade")
        if (type(at) is not int or type(fade) is not int or not 0 <= fade <= 12 or not start < at < end
                or at - fade // 2 < start or at + (fade + 1) // 2 > end):
            _error("switch fade must fit its overlap")
        if switch.get("sound") not in ("screen", a["id"], b["id"]):
            _error("invalid switch sound")
        pair = {a["id"], b["id"]}
        if any(s < end and start < e and pair & existing for s, e, existing in windows):
            _error("conflicting overlap switches")
        windows.append((start, end, pair))


def is_track_locked(data, track_id):
    if not isinstance(data, dict) or not track_id:
        return False
    for track in data.get("tracks") or ():
        if isinstance(track, dict) and track.get("id") == track_id:
            return track.get("locked") is True
    return False


def locked_track_ids(data):
    if not isinstance(data, dict):
        return set()
    return {
        track["id"]
        for track in (data.get("tracks") or ())
        if isinstance(track, dict) and track.get("locked") is True and isinstance(track.get("id"), str)
    }


def strip_audio_audition_fields(clip):
    if not isinstance(clip, dict):
        return clip
    return {k: v for k, v in clip.items() if k not in ("muted", "solo")}


def _overlap_switches_violate_locked_track(cur_switches, inc_switches, locked_box_ids, cur_boxes_by_id, inc_boxes_by_id):
    """Return True if overlap_switches referencing locked_box_ids changed without an unlocked-side clip edit.

    Allows automatic reconciliation/retarget/removal when the unlocked partner clip of a cross-track
    switch was moved, trimmed, split, or deleted, while rejecting direct edits/deletions when the
    unlocked partner is unchanged, any switch retargeting the locked side, or any newly added switch.
    """
    if cur_switches == inc_switches:
        return False
    cur_by_id = {}
    for sw in cur_switches:
        sid = sw.get("id")
        if not isinstance(sid, str) or not sid or sid in cur_by_id:
            return True
        cur_by_id[sid] = sw
    inc_by_id = {}
    for sw in inc_switches:
        sid = sw.get("id")
        if not isinstance(sid, str) or not sid or sid in inc_by_id:
            return True
        inc_by_id[sid] = sw

    # Any newly created switch referencing a locked clip is blocked.
    for sid in inc_by_id:
        if sid not in cur_by_id:
            return True

    for sid, cur_sw in cur_by_id.items():
        inc_sw = inc_by_id.get(sid)
        if inc_sw == cur_sw:
            continue
        cur_from = cur_sw.get("from")
        cur_to = cur_sw.get("to")
        from_locked = cur_from in locked_box_ids
        to_locked = cur_to in locked_box_ids
        if from_locked and to_locked:
            return True
        other_id = cur_to if from_locked else cur_from
        # Only permit modification/removal if the unlocked partner clip changed or was deleted.
        if not isinstance(other_id, str) or other_id not in cur_boxes_by_id:
            return True
        if other_id in inc_boxes_by_id and cur_boxes_by_id[other_id] == inc_boxes_by_id[other_id]:
            return True
        # If the switch still exists (clamped or retargeted on split), the locked endpoint must stay intact.
        if inc_sw is not None:
            if from_locked and inc_sw.get("from") != cur_from:
                return True
            if to_locked and inc_sw.get("to") != cur_to:
                return True
    return False


def find_locked_track_violation(current_timeline, incoming_timeline):
    """Compare incoming_timeline against locked tracks in current_timeline.

    Preserves canonical unlock semantics: omitting `locked` or setting `locked: false`
    on a track in incoming_timeline unlocks that track and permits mutations in the same save.
    Returns None if valid, or a dict describing the first track_locked violation.
    """
    if not isinstance(current_timeline, dict) or not isinstance(incoming_timeline, dict):
        return None
    cur_tracks_raw = current_timeline.get("tracks")
    if not isinstance(cur_tracks_raw, list) or not cur_tracks_raw:
        return None
    cur_locked = {
        t["id"]: t
        for t in cur_tracks_raw
        if isinstance(t, dict) and t.get("locked") is True and isinstance(t.get("id"), str)
    }
    if not cur_locked:
        return None
    inc_tracks_raw = incoming_timeline.get("tracks")
    inc_tracks_list = inc_tracks_raw if isinstance(inc_tracks_raw, list) else []
    inc_tracks = {
        t["id"]: t
        for t in inc_tracks_list
        if isinstance(t, dict) and isinstance(t.get("id"), str)
    }
    cur_boxes_by_id = {
        b["id"]: b
        for b in (current_timeline.get("boxes") or ())
        if isinstance(b, dict) and isinstance(b.get("id"), str) and b["id"]
    }
    inc_boxes_by_id = {
        b["id"]: b
        for b in (incoming_timeline.get("boxes") or ())
        if isinstance(b, dict) and isinstance(b.get("id"), str) and b["id"]
    }

    for tid, cur_track in cur_locked.items():
        track_name = cur_track.get("name") or tid
        inc_track = inc_tracks.get(tid)
        if inc_track is None:
            return {
                "code": "track_locked",
                "message": f"Track '{track_name}' ({tid}) is locked and cannot be deleted. Unlock it first.",
                "path": "/timeline/tracks",
                "track_id": tid,
                "track_name": track_name,
                "details": {"track_id": tid, "track_name": track_name},
            }
        # Canonical unlocked representation omits `locked` (produced by Studio UI,
        # MCP set_track_lock, and normalize_track_locks). Both explicit `locked: false`
        # and an omitted `locked` key therefore unlock the track in this update.
        if inc_track.get("locked") is not True:
            continue

        if inc_track.get("name") != cur_track.get("name") or inc_track.get("type") != cur_track.get("type"):
            return {
                "code": "track_locked",
                "message": f"Track '{track_name}' ({tid}) is locked and cannot be renamed or modified. Unlock it first.",
                "path": "/timeline/tracks",
                "track_id": tid,
                "track_name": track_name,
                "details": {"track_id": tid, "track_name": track_name},
            }

        track_type = cur_track.get("type")
        cur_same_type = [
            t["id"] for t in cur_tracks_raw
            if isinstance(t, dict) and t.get("type") == track_type and isinstance(t.get("id"), str)
        ]
        inc_same_type = [
            t["id"] for t in inc_tracks_list
            if isinstance(t, dict) and t.get("type") == track_type and isinstance(t.get("id"), str)
        ]
        common_same_type = set(cur_same_type) & set(inc_same_type)
        cur_before = {x for x in cur_same_type[:cur_same_type.index(tid)] if x in common_same_type}
        inc_before = {x for x in inc_same_type[:inc_same_type.index(tid)] if x in common_same_type}
        if cur_before != inc_before:
            return {
                "code": "track_locked",
                "message": f"Track '{track_name}' ({tid}) is locked and cannot be reordered. Unlock it first.",
                "path": "/timeline/tracks",
                "track_id": tid,
                "track_name": track_name,
                "details": {"track_id": tid, "track_name": track_name},
            }

        if track_type == "video":
            cur_boxes = [
                b for b in (current_timeline.get("boxes") or ())
                if isinstance(b, dict) and b.get("track") == tid
            ]
            inc_boxes = [
                b for b in (incoming_timeline.get("boxes") or ())
                if isinstance(b, dict) and b.get("track") == tid
            ]
            if cur_boxes != inc_boxes:
                return {
                    "code": "track_locked",
                    "message": f"Track '{track_name}' ({tid}) is locked and its clips cannot be modified. Unlock it first.",
                    "path": "/timeline/boxes",
                    "track_id": tid,
                    "track_name": track_name,
                    "details": {"track_id": tid, "track_name": track_name},
                }
            locked_box_ids = {
                b["id"] for b in cur_boxes
                if isinstance(b.get("id"), str) and b["id"]
            }
            if locked_box_ids:
                cur_bridges = [
                    br for br in (current_timeline.get("bridges") or ())
                    if isinstance(br, dict) and br.get("before") in locked_box_ids
                ]
                inc_bridges = [
                    br for br in (incoming_timeline.get("bridges") or ())
                    if isinstance(br, dict) and br.get("before") in locked_box_ids
                ]
                if cur_bridges != inc_bridges:
                    return {
                        "code": "track_locked",
                        "message": f"Track '{track_name}' ({tid}) is locked and its bridges cannot be modified. Unlock it first.",
                        "path": "/timeline/bridges",
                        "track_id": tid,
                        "track_name": track_name,
                        "details": {"track_id": tid, "track_name": track_name},
                    }
                cur_transitions = [
                    ct for ct in (current_timeline.get("cut_transitions") or ())
                    if isinstance(ct, dict) and ct.get("before") in locked_box_ids
                ]
                inc_transitions = [
                    ct for ct in (incoming_timeline.get("cut_transitions") or ())
                    if isinstance(ct, dict) and ct.get("before") in locked_box_ids
                ]
                if cur_transitions != inc_transitions:
                    return {
                        "code": "track_locked",
                        "message": f"Track '{track_name}' ({tid}) is locked and its cut transitions cannot be modified. Unlock it first.",
                        "path": "/timeline/cut_transitions",
                        "track_id": tid,
                        "track_name": track_name,
                        "details": {"track_id": tid, "track_name": track_name},
                    }
                cur_switches = [
                    sw for sw in (current_timeline.get("overlap_switches") or ())
                    if isinstance(sw, dict) and (sw.get("from") in locked_box_ids or sw.get("to") in locked_box_ids)
                ]
                inc_switches = [
                    sw for sw in (incoming_timeline.get("overlap_switches") or ())
                    if isinstance(sw, dict) and (sw.get("from") in locked_box_ids or sw.get("to") in locked_box_ids)
                ]
                if _overlap_switches_violate_locked_track(
                    cur_switches,
                    inc_switches,
                    locked_box_ids,
                    cur_boxes_by_id,
                    inc_boxes_by_id,
                ):
                    return {
                        "code": "track_locked",
                        "message": f"Track '{track_name}' ({tid}) is locked and its overlap switches cannot be modified. Unlock it first.",
                        "path": "/timeline/overlap_switches",
                        "track_id": tid,
                        "track_name": track_name,
                        "details": {"track_id": tid, "track_name": track_name},
                    }
        elif track_type == "audio":
            cur_audio = [
                strip_audio_audition_fields(c)
                for c in (current_timeline.get("audio_clips") or ())
                if isinstance(c, dict) and c.get("track") == tid
            ]
            inc_audio = [
                strip_audio_audition_fields(c)
                for c in (incoming_timeline.get("audio_clips") or ())
                if isinstance(c, dict) and c.get("track") == tid
            ]
            if cur_audio != inc_audio:
                return {
                    "code": "track_locked",
                    "message": f"Track '{track_name}' ({tid}) is locked and its audio clips cannot be modified. Unlock it first.",
                    "path": "/timeline/audio_clips",
                    "track_id": tid,
                    "track_name": track_name,
                    "details": {"track_id": tid, "track_name": track_name},
                }
            locked_audio_slots = {
                c["slot"] for c in cur_audio
                if isinstance(c.get("slot"), str) and c["slot"]
            }
            if locked_audio_slots:
                cur_repls = current_timeline.get("reference_replacements")
                inc_repls = incoming_timeline.get("reference_replacements")
                cur_slot_repls = {
                    slot: cur_repls[slot]
                    for slot in locked_audio_slots
                    if isinstance(cur_repls, dict) and slot in cur_repls
                }
                inc_slot_repls = {
                    slot: inc_repls[slot]
                    for slot in locked_audio_slots
                    if isinstance(inc_repls, dict) and slot in inc_repls
                }
                if cur_slot_repls != inc_slot_repls:
                    return {
                        "code": "track_locked",
                        "message": f"Track '{track_name}' ({tid}) is locked and its reference replacements cannot be modified. Unlock it first.",
                        "path": "/timeline/reference_replacements",
                        "track_id": tid,
                        "track_name": track_name,
                        "details": {"track_id": tid, "track_name": track_name},
                    }
        elif track_type == "text":
            cur_text = [
                t for t in (current_timeline.get("text_lanes") or ())
                if isinstance(t, dict) and t.get("track") == tid
            ]
            inc_text = [
                t for t in (incoming_timeline.get("text_lanes") or ())
                if isinstance(t, dict) and t.get("track") == tid
            ]
            if cur_text != inc_text:
                return {
                    "code": "track_locked",
                    "message": f"Track '{track_name}' ({tid}) is locked and its text lane cannot be modified. Unlock it first.",
                    "path": "/timeline/text_lanes",
                    "track_id": tid,
                    "track_name": track_name,
                    "details": {"track_id": tid, "track_name": track_name},
                }
    return None


def normalize_track_locks(timeline):
    if not isinstance(timeline, dict):
        return
    for track in timeline.get("tracks") or ():
        if isinstance(track, dict) and track.get("locked") is False:
            track.pop("locked", None)


def validate(parsed, data, duration=None):
    parsed.tracks = copy.deepcopy(data.get("tracks"))
    parsed.placements = {b.id: dict(id=b.id, track=raw.get('track'), start=raw.get('start',0), end=raw.get('start',0)+b.frames)
                         for b,raw in zip(parsed.boxes,data.get('boxes',[])) if type(raw.get('start',0)) is int} if "tracks" in data else {}
    validate_data(data, duration)
    parsed.placements = {p["id"]: p for p in placements(data, duration)} if "tracks" in data else {}
    parsed.overlap_switches = copy.deepcopy(data.get("overlap_switches", []))
    parsed.text_lanes = copy.deepcopy(data.get("text_lanes", []))
